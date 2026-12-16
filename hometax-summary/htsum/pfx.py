"""PFX(PKCS#12) 인증서를 국내 공동인증서 형식(signCert.der + signPri.key)으로 바꾼다.

hometax-py 는 signCert.der / signPri.key(SEED 로 암호화된 개인키)만 읽는다.
PFX 안의 개인키(PKCS#8)를 그대로 꺼내 본인확인 난수(VID R값) 속성까지 보존한 뒤,
seedCBCWithSHA1(PBKDF1-SHA1, 2048회) 형식으로 다시 암호화해 저장한다.
SEED 암호화는 사용자 PC 의 hometax-py(npki.seed_cbc_encrypt)를 불러 쓴다.
"""
from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.serialization import pkcs12

try:  # cryptography 43+
    from cryptography.hazmat.decrepit.ciphers.algorithms import TripleDES
except ImportError:  # pragma: no cover
    TripleDES = algorithms.TripleDES  # type: ignore[attr-defined]

OID_DATA = "1.2.840.113549.1.7.1"
OID_ENCRYPTED_DATA = "1.2.840.113549.1.7.6"
OID_KEY_BAG = "1.2.840.113549.1.12.10.1.1"
OID_SHROUDED_KEY_BAG = "1.2.840.113549.1.12.10.1.2"
OID_PBE_SHA1_3DES = "1.2.840.113549.1.12.1.3"
OID_PBES2 = "1.2.840.113549.1.5.13"
OID_PBKDF2 = "1.2.840.113549.1.5.12"
OID_HMAC = {"1.2.840.113549.2.7": "sha1", "1.2.840.113549.2.9": "sha256", "1.2.840.113549.2.10": "sha384",
            "1.2.840.113549.2.11": "sha512"}
OID_AES = {"2.16.840.1.101.3.4.1.2": 16, "2.16.840.1.101.3.4.1.22": 24, "2.16.840.1.101.3.4.1.42": 32}
OID_DES_EDE3 = "1.2.840.113549.3.7"
OID_SEED_CBC = "1.2.410.200004.1.4"
OID_SEED_CBC_SHA1 = "1.2.410.200004.1.15"
OID_RANDOM_NUM = "1.2.410.200004.10.1.1.3"   # 본인확인 난수(VID R값)

SeedFn = Callable[[bytes, bytes, bytes], bytes]


class PfxError(Exception):
    pass


# ----------------------------------------------------------------- DER 도우미
def _read_len(data: bytes, pos: int) -> tuple[int, int]:
    first = data[pos]
    pos += 1
    if first < 0x80:
        return first, pos
    n = first & 0x7F
    if n == 0 or n > 4:
        raise PfxError("지원하지 않는 길이 형식")
    return int.from_bytes(data[pos:pos + n], "big"), pos + n


def tlvs(data: bytes) -> list[tuple[int, bytes]]:
    """DER 값을 (태그, 내용) 목록으로."""
    out, pos = [], 0
    while pos < len(data):
        tag = data[pos]
        length, pos = _read_len(data, pos + 1)
        out.append((tag, data[pos:pos + length]))
        pos += length
    return out


def one(data: bytes, tag: int | None = None) -> bytes:
    items = tlvs(data)
    if not items or (tag is not None and items[0][0] != tag):
        raise PfxError("인증서 파일 구조가 예상과 다릅니다")
    return items[0][1]


def oid_text(body: bytes) -> str:
    parts, val = [], 0
    for i, b in enumerate(body):
        val = (val << 7) | (b & 0x7F)
        if not b & 0x80:
            if not parts:
                parts += [min(val // 40, 2), val - 40 * min(val // 40, 2)]
            else:
                parts.append(val)
            val = 0
    return ".".join(map(str, parts))


def enc(tag: int, content: bytes) -> bytes:
    n = len(content)
    if n < 0x80:
        return bytes([tag, n]) + content
    lb = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([tag, 0x80 | len(lb)]) + lb + content


def enc_oid(text: str) -> bytes:
    nums = [int(x) for x in text.split(".")]
    body = bytearray([nums[0] * 40 + nums[1]])
    for n in nums[2:]:
        chunk = [n & 0x7F]
        n >>= 7
        while n:
            chunk.append(0x80 | (n & 0x7F))
            n >>= 7
        body.extend(reversed(chunk))
    return enc(0x06, bytes(body))


def enc_int(n: int) -> bytes:
    b = n.to_bytes(max(1, (n.bit_length() + 8) // 8), "big")
    return enc(0x02, b)


# ----------------------------------------------------------------- 복호화
def _fill(x: bytes, v: int) -> bytes:
    """x 를 반복해 v 의 배수 길이로."""
    if not x:
        return b""
    n = v * ((len(x) + v - 1) // v)
    return (x * (n // len(x) + 1))[:n]


def p12_kdf(password: str, salt: bytes, ident: int, iterations: int, n: int, hash_name: str = "sha1") -> bytes:
    """RFC 7292 부록 B.2 키 유도."""
    h = hashlib.new(hash_name)
    u, v = h.digest_size, h.block_size
    pw = (password.encode("utf-16-be") + b"\x00\x00") if password else b""
    D = bytes([ident]) * v
    I = _fill(salt, v) + _fill(pw, v)
    out = b""
    while len(out) < n:
        A = hashlib.new(hash_name, D + I).digest()
        for _ in range(iterations - 1):
            A = hashlib.new(hash_name, A).digest()
        out += A
        B = int.from_bytes((A * (v // u + 1))[:v], "big")
        I = b"".join(((int.from_bytes(I[j:j + v], "big") + B + 1) % (1 << (v * 8))).to_bytes(v, "big")
                     for j in range(0, len(I), v))
    return out[:n]


def _unpad(data: bytes, block: int) -> bytes:
    p = data[-1] if data else 0
    if p == 0 or p > block or data[-p:] != bytes([p]) * p:
        raise PfxError("복호화 실패 (비밀번호 확인)")
    return data[:-p]


def _cbc_decrypt(algo, iv: bytes, data: bytes, block: int) -> bytes:
    d = Cipher(algo, modes.CBC(iv)).decryptor()
    return _unpad(d.update(data) + d.finalize(), block)


def pbe_decrypt(alg_der: bytes, data: bytes, password: str, seed_decrypt: SeedFn | None = None) -> bytes:
    """AlgorithmIdentifier(내용) 로 암호화된 data 를 푼다."""
    items = tlvs(alg_der)
    oid, params = oid_text(items[0][1]), (items[1][1] if len(items) > 1 else b"")
    if oid == OID_PBE_SHA1_3DES:
        p = tlvs(params)
        salt, iters = p[0][1], int.from_bytes(p[1][1], "big")
        key = p12_kdf(password, salt, 1, iters, 24)
        iv = p12_kdf(password, salt, 2, iters, 8)
        return _cbc_decrypt(TripleDES(key), iv, data, 8)
    if oid == OID_PBES2:
        kdf, scheme = (x[1] for x in tlvs(params))
        k_items = tlvs(kdf)
        if oid_text(k_items[0][1]) != OID_PBKDF2:
            raise PfxError("지원하지 않는 키 유도 방식")
        kp = tlvs(k_items[1][1])
        salt, iters = kp[0][1], int.from_bytes(kp[1][1], "big")
        prf = "sha1"
        for tag, val in kp[2:]:
            if tag == 0x30:
                prf = OID_HMAC.get(oid_text(tlvs(val)[0][1]), "sha1")
        s_items = tlvs(scheme)
        s_oid, iv = oid_text(s_items[0][1]), s_items[1][1]
        pw = password.encode("utf-8")
        if s_oid in OID_AES:
            key = hashlib.pbkdf2_hmac(prf, pw, salt, iters, OID_AES[s_oid])
            return _cbc_decrypt(algorithms.AES(key), iv, data, 16)
        if s_oid == OID_DES_EDE3:
            key = hashlib.pbkdf2_hmac(prf, pw, salt, iters, 24)
            return _cbc_decrypt(TripleDES(key), iv, data, 8)
        if s_oid == OID_SEED_CBC and seed_decrypt:
            key = hashlib.pbkdf2_hmac(prf, pw, salt, iters, 16)
            out = seed_decrypt(key, iv, data)
            if out is None:
                raise PfxError("복호화 실패 (비밀번호 확인)")
            return out
        raise PfxError(f"지원하지 않는 암호화 방식: {s_oid}")
    raise PfxError(f"지원하지 않는 암호화 방식: {oid}")


# ----------------------------------------------------------------- PFX 읽기
def _attrs_random(attrs_der: bytes) -> bytes | None:
    for tag, attr in tlvs(attrs_der):
        if tag != 0x30:
            continue
        items = tlvs(attr)
        if len(items) >= 2 and oid_text(items[0][1]) == OID_RANDOM_NUM:
            vals = tlvs(items[1][1])
            if vals and vals[0][0] == 0x03 and len(vals[0][1]) > 1:
                return vals[0][1][1:]
    return None


def pkcs8_random(pkcs8: bytes) -> bytes | None:
    """PKCS#8 PrivateKeyInfo 의 [0] 속성에서 본인확인 난수를 꺼낸다."""
    items = tlvs(one(pkcs8, 0x30))
    for tag, val in items[3:]:
        if tag == 0xA0:
            return _attrs_random(val)
    return None


def raw_pkcs8_list(pfx: bytes, password: str, seed_decrypt: SeedFn | None = None) -> list[tuple[bytes, bytes | None]]:
    """PFX 안의 개인키(PKCS#8 원본)들과, 가방 속성의 본인확인 난수."""
    pfx_items = tlvs(one(pfx, 0x30))
    auth = tlvs(pfx_items[1][1])               # ContentInfo
    if oid_text(auth[0][1]) != OID_DATA:
        raise PfxError("공개키 서명 방식 PFX 는 지원하지 않습니다")
    safes = one(auth[1][1], 0x04)               # [0] 안의 OCTET STRING → AuthenticatedSafe
    out = []
    for _, ci in tlvs(one(safes, 0x30)):
        c = tlvs(ci)
        ctype = oid_text(c[0][1])
        if ctype == OID_DATA:
            contents = one(c[1][1], 0x04)
        elif ctype == OID_ENCRYPTED_DATA:
            ed = tlvs(one(c[1][1], 0x30))       # EncryptedData: version, EncryptedContentInfo
            eci = tlvs(ed[1][1])
            if len(eci) < 3:
                continue
            try:
                contents = pbe_decrypt(eci[1][1], eci[2][1], password, seed_decrypt)
            except PfxError:
                continue                         # 인증서 가방(RC2 등)은 건너뛴다
        else:
            continue
        for tag, bag in tlvs(one(contents, 0x30)):
            b = tlvs(bag)
            bag_oid = oid_text(b[0][1])
            value = one(b[1][1])
            bag_random = _attrs_random(b[2][1]) if len(b) > 2 and b[2][0] == 0x31 else None
            if bag_oid == OID_KEY_BAG:
                out.append((enc(0x30, value), bag_random))
            elif bag_oid == OID_SHROUDED_KEY_BAG:
                e = tlvs(value)
                out.append((pbe_decrypt(e[0][1], e[1][1], password, seed_decrypt), bag_random))
    return out


@dataclass
class Converted:
    folder: Path
    name: str
    has_random: bool
    expires: str


def _pkcs8_with_random(pkcs8: bytes, random: bytes) -> bytes:
    items = tlvs(one(pkcs8, 0x30))
    body = b"".join(enc(t, v) for t, v in items[:3])
    attr = enc(0x30, enc_oid(OID_RANDOM_NUM) + enc(0x31, enc(0x03, b"\x00" + random)))
    return enc(0x30, body + enc(0xA0, attr))


def npki_key(pkcs8: bytes, password: str, seed_encrypt: SeedFn, iterations: int = 2048) -> bytes:
    """PKCS#8 → seedCBCWithSHA1 로 암호화한 signPri.key(DER)."""
    salt = os.urandom(8)
    dk = hashlib.sha1(password.encode("utf-8") + salt).digest()
    for _ in range(1, iterations):
        dk = hashlib.sha1(dk).digest()
    key, iv = dk[:16], hashlib.sha1(dk[16:20]).digest()[:16]
    alg = enc(0x30, enc_oid(OID_SEED_CBC_SHA1) + enc(0x30, enc(0x04, salt) + enc_int(iterations)))
    return enc(0x30, alg + enc(0x04, seed_encrypt(key, iv, pkcs8)))


def convert_pfx(pfx_path: str | Path, password: str, out_root: str | Path, seed_encrypt: SeedFn,
                seed_decrypt: SeedFn | None = None) -> Converted:
    data = Path(pfx_path).read_bytes()
    try:
        p12 = pkcs12.load_pkcs12(data, password.encode("utf-8"))
    except ValueError:
        raise PfxError("PFX 비밀번호가 틀렸거나 파일을 열 수 없습니다") from None
    if p12.key is None or p12.cert is None:
        raise PfxError("PFX 안에 개인키나 인증서가 없습니다")
    if not isinstance(p12.key, rsa.RSAPrivateKey):
        raise PfxError("RSA 인증서만 지원합니다")
    cert = p12.cert.certificate
    want = p12.key.private_numbers()

    # 원본 PKCS#8 (본인확인 난수 속성 포함)을 찾는다. 못 찾으면 난수 없이 만든다.
    pkcs8, random = None, None
    try:
        for raw, bag_random in raw_pkcs8_list(data, password, seed_decrypt):
            try:
                inner = tlvs(one(raw, 0x30))
                key_obj = serialization.load_der_private_key(enc(0x30, b"".join(enc(t, v) for t, v in inner[:3])), None)
            except Exception:
                continue
            if isinstance(key_obj, rsa.RSAPrivateKey) and key_obj.private_numbers() == want:
                pkcs8 = raw
                random = pkcs8_random(raw) or bag_random
                if random and not pkcs8_random(raw):
                    pkcs8 = _pkcs8_with_random(raw, random)
                break
    except PfxError:
        pass
    if pkcs8 is None:
        pkcs8 = p12.key.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8,
                                      serialization.NoEncryption())

    from cryptography.x509.oid import NameOID
    cns = cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
    name = str(cns[0].value) if cns else Path(pfx_path).stem
    exp = (getattr(cert, "not_valid_after_utc", None) or cert.not_valid_after).strftime("%Y-%m-%d")
    folder = Path(out_root) / re.sub(r'[\\/:*?"<>|]', "_", f"cn={name}")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "signCert.der").write_bytes(cert.public_bytes(serialization.Encoding.DER))
    (folder / "signPri.key").write_bytes(npki_key(pkcs8, password, seed_encrypt))
    return Converted(folder, name, random is not None, exp)
