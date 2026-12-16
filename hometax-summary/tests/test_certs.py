import datetime as dt

import pytest

from htsum import certs


def _make_cert(folder, cn, days):
    x509 = pytest.importorskip("cryptography.x509")
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    now = dt.datetime.now(dt.timezone.utc)
    c = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
         .serial_number(1).not_valid_before(now - dt.timedelta(days=400)).not_valid_after(now + dt.timedelta(days=days))
         .sign(key, hashes.SHA256()))
    folder.mkdir(parents=True)
    (folder / "signCert.der").write_bytes(c.public_bytes(serialization.Encoding.DER))
    (folder / "signPri.key").write_bytes(b"k")


def test_find_certs(tmp_path, monkeypatch):
    monkeypatch.setattr(certs.Path, "home", classmethod(lambda cls: tmp_path))
    user = tmp_path / "AppData" / "LocalLow" / "NPKI" / "yessign" / "USER"
    _make_cert(user / "cn=린세무회계()0011,ou=세무사,o=yessign,c=kr", "린세무회계()0011", 100)
    _make_cert(user / "cn=옛날인증서()0099,ou=x", "옛날인증서()0099", -5)
    other = tmp_path / "elsewhere" / "NPKI" / "CrossCert" / "USER" / "cn=bad"
    other.mkdir(parents=True)
    (other / "SIGNCERT.DER").write_bytes(b"not a cert")   # 대소문자 무관, 읽지 못해도 폴더 이름으로 표시

    found = certs.find_certs([tmp_path / "elsewhere"])
    assert [(c.name, c.issuer, c.expired, c.has_key) for c in found] == [
        ("bad", "CrossCert", False, False),
        ("린세무회계()0011", "yessign", False, True),
        ("옛날인증서()0099", "yessign", True, True),
    ]
    assert certs.has_cert(found[1].folder) and not certs.has_cert(user)
