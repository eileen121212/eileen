"""PFX → signCert.der / signPri.key 변환 (SEED 대신 가짜 암호화 함수로 구조만 확인)."""
import datetime as dt
import hashlib
import hmac
import os
import subprocess
import shutil

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.ciphers import Cipher, modes
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID

from htsum import pfx as P

PW = "Test!234가나"


def fake_seed(key, iv, data):  # 구조 확인용: 암호화하지 않고 표시만 붙인다
    return b"SEED" + key + iv + data


@pytest.fixture(scope="module")
def keycert():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "바른길세무회계()0012345")])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(7).not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=30))
            .sign(key, hashes.SHA256()))
    return key, cert


def korean_pfx(key, cert, rand: bytes) -> bytes:
    """PKCS#8 에 본인확인 난수가 든 PFX (3DES 키 가방, SHA1 MAC)."""
    base = key.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    pk8 = P._pkcs8_with_random(base, rand)
    salt, it = os.urandom(8), 2048
    k3, iv = P.p12_kdf(PW, salt, 1, it, 24), P.p12_kdf(PW, salt, 2, it, 8)
    pad = 8 - len(pk8) % 8
    e = Cipher(P.TripleDES(k3), modes.CBC(iv)).encryptor()
    ct = e.update(pk8 + bytes([pad]) * pad) + e.finalize()
    alg = P.enc(0x30, P.enc_oid(P.OID_PBE_SHA1_3DES) + P.enc(0x30, P.enc(0x04, salt) + P.enc_int(it)))
    keybag = P.enc(0x30, P.enc_oid(P.OID_SHROUDED_KEY_BAG) + P.enc(0xA0, P.enc(0x30, alg + P.enc(0x04, ct))))
    certbag = P.enc(0x30, P.enc_oid("1.2.840.113549.1.12.10.1.3") + P.enc(0xA0, P.enc(0x30,
              P.enc_oid("1.2.840.113549.1.9.22.1") + P.enc(0xA0, P.enc(0x04, cert.public_bytes(serialization.Encoding.DER))))))

    def data_ci(content):
        return P.enc(0x30, P.enc_oid(P.OID_DATA) + P.enc(0xA0, P.enc(0x04, content)))

    safes = P.enc(0x30, data_ci(P.enc(0x30, keybag)) + data_ci(P.enc(0x30, certbag)))
    msalt = os.urandom(8)
    mac = hmac.new(P.p12_kdf(PW, msalt, 3, it, 20), safes, hashlib.sha1).digest()
    macdata = P.enc(0x30, P.enc(0x30, P.enc(0x30, P.enc_oid("1.3.14.3.2.26") + b"\x05\x00") + P.enc(0x04, mac))
                    + P.enc(0x04, msalt) + P.enc_int(it))
    return P.enc(0x30, P.enc_int(3) + data_ci(safes) + macdata)


def _decode_npki_key(path, password):
    """npki_key 가 만든 파일을 풀어 (알고리즘 OID, PKCS#8) 반환 (fake_seed 기준)."""
    top = P.tlvs(P.one(path.read_bytes(), 0x30))
    alg = P.tlvs(top[0][1])
    params = P.tlvs(alg[1][1])
    salt, iters = params[0][1], int.from_bytes(params[1][1], "big")
    dk = hashlib.sha1(password.encode() + salt).digest()
    for _ in range(1, iters):
        dk = hashlib.sha1(dk).digest()
    blob = top[1][1]
    assert blob[:4] == b"SEED" and blob[4:20] == dk[:16] and blob[20:36] == hashlib.sha1(dk[16:20]).digest()[:16]
    return P.oid_text(alg[0][1]), iters, blob[36:]


def test_korean_pfx_keeps_vid(tmp_path, keycert):
    key, cert = keycert
    rand = os.urandom(20)
    f = tmp_path / "a.pfx"
    f.write_bytes(korean_pfx(key, cert, rand))
    pkcs12.load_pkcs12(f.read_bytes(), PW.encode())          # MAC/구조가 표준대로인지
    out = P.convert_pfx(f, PW, tmp_path / "out", fake_seed)
    assert out.has_random and out.name == "바른길세무회계()0012345"
    assert (out.folder / "signCert.der").read_bytes() == cert.public_bytes(serialization.Encoding.DER)
    oid, iters, pk8 = _decode_npki_key(out.folder / "signPri.key", PW)
    assert (oid, iters) == (P.OID_SEED_CBC_SHA1, 2048)
    assert P.pkcs8_random(pk8) == rand


def test_standard_pfx_without_vid(tmp_path, keycert):
    key, cert = keycert
    f = tmp_path / "b.pfx"
    f.write_bytes(pkcs12.serialize_key_and_certificates(b"x", key, cert, None,
                                                        serialization.BestAvailableEncryption(PW.encode())))
    out = P.convert_pfx(f, PW, tmp_path / "out", fake_seed)
    assert not out.has_random
    _, _, pk8 = _decode_npki_key(out.folder / "signPri.key", PW)
    k = serialization.load_der_private_key(pk8, None)
    assert k.private_numbers() == key.private_numbers()


@pytest.mark.skipif(not shutil.which("openssl"), reason="openssl 없음")
def test_openssl_3des_pfx_parsed(tmp_path, keycert):
    key, cert = keycert
    (tmp_path / "k.pem").write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                       serialization.NoEncryption()))
    (tmp_path / "c.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    subprocess.run(["openssl", "pkcs12", "-export", "-inkey", tmp_path / "k.pem", "-in", tmp_path / "c.pem",
                    "-out", tmp_path / "c.pfx", "-passout", "pass:" + PW, "-keypbe", "PBE-SHA1-3DES",
                    "-certpbe", "PBE-SHA1-3DES", "-macalg", "sha1"], check=True, capture_output=True)
    keys = P.raw_pkcs8_list((tmp_path / "c.pfx").read_bytes(), PW)
    assert len(keys) == 1


def test_wrong_password(tmp_path, keycert):
    key, cert = keycert
    f = tmp_path / "c.pfx"
    f.write_bytes(korean_pfx(key, cert, b"r" * 20))
    with pytest.raises(P.PfxError, match="비밀번호"):
        P.convert_pfx(f, "nope", tmp_path / "out", fake_seed)
