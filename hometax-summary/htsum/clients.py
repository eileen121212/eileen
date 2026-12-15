"""거래처(수임처) 목록 관리."""
from __future__ import annotations

import csv
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass
class Client:
    name: str
    bizno: str          # 숫자 10자리
    memo: str = ""
    selected: bool = True

    @property
    def bizno_fmt(self) -> str:
        return format_bizno(self.bizno)


def digits(s) -> str:
    return re.sub(r"\D", "", str(s or ""))


def format_bizno(b: str) -> str:
    d = digits(b)
    return f"{d[:3]}-{d[3:5]}-{d[5:]}" if len(d) == 10 else d


def bizno_valid(b: str) -> bool:
    """사업자등록번호 체크섬 검증."""
    d = digits(b)
    if len(d) != 10:
        return False
    n = [int(c) for c in d]
    w = [1, 3, 7, 1, 3, 7, 1, 3, 5]
    s = sum(n[i] * w[i] for i in range(9)) + (n[8] * 5) // 10
    return (10 - s % 10) % 10 == n[9]


def load_clients(path: Path) -> list[Client]:
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    return [Client(**c) for c in data]


def save_clients(path: Path, clients: list[Client]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps([asdict(c) for c in clients], ensure_ascii=False, indent=1), encoding="utf-8")


_NAME_KEYS = ("상호", "거래처", "업체", "회사", "법인", "name")
_BIZ_KEYS = ("사업자", "등록번호", "bizno")
_MEMO_KEYS = ("비고", "메모", "담당", "memo")


def _rows_from_file(path: Path) -> list[list]:
    suffix = path.suffix.lower()
    if suffix in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook

        wb = load_workbook(path, read_only=True, data_only=True)
        ws = wb.worksheets[0]
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        wb.close()
        return rows
    for enc in ("utf-8-sig", "cp949"):
        try:
            with open(path, encoding=enc, newline="") as f:
                return [row for row in csv.reader(f)]
        except UnicodeDecodeError:
            continue
    raise ValueError("파일 인코딩을 읽을 수 없습니다 (UTF-8 또는 CP949 CSV, 또는 xlsx).")


def import_clients(path: Path) -> list[Client]:
    """엑셀/CSV에서 거래처를 읽는다. 머리글(상호/사업자번호/비고)을 찾고, 없으면 1열=상호, 2열=사업자번호."""
    rows = [r for r in _rows_from_file(Path(path)) if any(c not in (None, "") for c in r)]
    if not rows:
        return []
    header = [str(c or "").strip() for c in rows[0]]

    def find(keys):
        for i, h in enumerate(header):
            if any(k in h.lower() for k in keys):
                return i
        return None

    i_name, i_biz, i_memo = find(_NAME_KEYS), find(_BIZ_KEYS), find(_MEMO_KEYS)
    body = rows[1:]
    if i_biz is None:
        # 머리글이 없으면: 사업자번호(10자리)처럼 보이는 열을 찾는다
        i_name, i_memo, body = 0, None, rows
        i_biz = next((i for i, c in enumerate(rows[0]) if len(digits(c)) == 10), 1)
        if i_biz == 0:
            i_name = 1
    if i_name is None:
        i_name = 0 if i_biz != 0 else 1

    out, seen = [], set()
    for r in body:
        get = lambda i: (str(r[i]).strip() if i is not None and i < len(r) and r[i] is not None else "")
        b = digits(get(i_biz))
        if len(b) != 10 or b in seen:
            continue
        seen.add(b)
        out.append(Client(name=get(i_name) or b, bizno=b, memo=get(i_memo)))
    return out


def export_clients(path: Path, clients: list[Client]) -> None:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "거래처"
    ws.append(["상호", "사업자번호", "비고", "선택"])
    for c in clients:
        ws.append([c.name, c.bizno_fmt, c.memo, "O" if c.selected else ""])
    ws.column_dimensions["A"].width = 28
    ws.column_dimensions["B"].width = 16
    ws.column_dimensions["C"].width = 24
    wb.save(path)
