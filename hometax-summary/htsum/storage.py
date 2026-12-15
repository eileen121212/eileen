"""설정·거래처 저장 위치 (사용자 홈의 '홈택스합계표' 폴더). 비밀번호는 저장하지 않는다."""
from __future__ import annotations

import json
import os
from pathlib import Path

APP_DIR = Path(os.environ.get("HTSUM_HOME") or (Path.home() / "홈택스합계표"))
CLIENTS_FILE = APP_DIR / "clients.json"
SETTINGS_FILE = APP_DIR / "settings.json"

TARGET_NAMES = ["세금계산서 매출", "세금계산서 매입", "계산서 매출", "계산서 매입"]

DEFAULT_SETTINGS = {
    "hometax_dir": "",               # hometax-py 폴더 (hometax.py 가 있는 곳)
    "node_bin": "",                  # node.exe 경로 (PATH 에 있으면 비워둠)
    "login_mode": "cert",            # cert / vault
    "vault_path": "",
    "agent_cert_path": "",           # signCert.der 가 있는 폴더
    "agent_user_id": "",
    "agent_admin_no": "",
    "agent_business_no": "",
    "save_dir": str(Path.home() / "Desktop"),
    "per_client_folder": True,
    "save_pdf": True,                # 인쇄본(PDF) 저장
    "pdf_statement": True,           # PDF 에 거래처별 명세서 포함
    "delay_sec": 1.0,
    "targets": TARGET_NAMES[:],
    "year": None,
    "period": None,
}


def _read(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def load_settings() -> dict:
    s = dict(DEFAULT_SETTINGS)
    s.update(_read(SETTINGS_FILE, {}))
    return s


def save_settings(s: dict) -> None:
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    safe = {k: v for k, v in s.items() if "password" not in k.lower()}
    tmp = SETTINGS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(safe, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(SETTINGS_FILE)
