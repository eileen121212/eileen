"""PC 안의 공동인증서(NPKI: signCert.der + signPri.key) 찾기."""
from __future__ import annotations

import os
import re
import string
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

CERT_NAME = "signcert.der"
KEY_NAME = "signpri.key"


@dataclass
class CertInfo:
    folder: Path
    name: str           # 인증서 이름 (CN)
    issuer: str         # 발급기관 폴더 (yessign, CrossCert 등)
    expires: str        # 만료일 YYYY-MM-DD (모르면 "")
    has_key: bool

    @property
    def expired(self) -> bool:
        return bool(self.expires) and self.expires < datetime.now().strftime("%Y-%m-%d")


def has_cert(folder: str | Path) -> bool:
    p = Path(folder)
    try:
        return p.is_dir() and any(e.is_file() and e.name.lower() == CERT_NAME for e in p.iterdir())
    except OSError:
        return False


def default_roots() -> list[Path]:
    """공동인증서가 흔히 저장되는 위치."""
    home = Path.home()
    roots = [home / "AppData" / "LocalLow" / "NPKI", home / "NPKI", home / "Documents" / "NPKI",
             home / "OneDrive" / "Documents" / "NPKI", home / "Library" / "Preferences" / "NPKI"]
    if sys.platform == "win32":
        for env in ("ProgramFiles", "ProgramFiles(x86)"):
            if os.environ.get(env):
                roots.append(Path(os.environ[env]) / "NPKI")
        for d in string.ascii_uppercase[2:]:          # C: ~ Z: (USB 포함)
            roots.append(Path(f"{d}:/NPKI"))
    return roots


def _name_from_folder(folder: Path) -> str:
    m = re.search(r"cn=([^,(]+)", folder.name, re.IGNORECASE)
    return m.group(1).strip() if m else folder.name


def _read_cert(path: Path) -> tuple[str, str]:
    """(CN, 만료일). cryptography 가 없거나 읽지 못하면 빈 값."""
    try:
        from cryptography import x509
        from cryptography.x509.oid import NameOID

        c = x509.load_der_x509_certificate(path.read_bytes())
        cns = c.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
        exp = getattr(c, "not_valid_after_utc", None) or c.not_valid_after
        return (str(cns[0].value) if cns else ""), exp.strftime("%Y-%m-%d")
    except Exception:
        return "", ""


def find_certs(extra_roots: list[str | Path] = (), max_depth: int = 6) -> list[CertInfo]:
    roots = [Path(r) for r in extra_roots if r] + default_roots()
    seen: set[str] = set()
    out: list[CertInfo] = []
    for root in roots:
        try:
            if not root.is_dir():
                continue
        except OSError:
            continue
        base_depth = len(root.parts)
        for dirpath, dirnames, filenames in os.walk(root):
            if len(Path(dirpath).parts) - base_depth >= max_depth:
                dirnames[:] = []
            lower = {f.lower(): f for f in filenames}
            if CERT_NAME not in lower:
                continue
            folder = Path(dirpath)
            key = str(folder.resolve()).lower()
            if key in seen:
                continue
            seen.add(key)
            cn, exp = _read_cert(folder / lower[CERT_NAME])
            parts = [p for p in folder.parts]
            issuer = next((parts[i + 1] for i, p in enumerate(parts[:-1]) if p.upper() == "NPKI"), "")
            out.append(CertInfo(folder, cn or _name_from_folder(folder), issuer, exp, KEY_NAME in lower))
    out.sort(key=lambda c: (c.expired, c.name))
    return out
