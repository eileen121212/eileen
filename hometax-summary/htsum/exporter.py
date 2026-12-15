"""조회 결과를 엑셀(요약 + 거래처별)과 PDF(인쇄본) 파일로 저장."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .clients import Client
from .periods import Period

NUM = "#,##0"
HEAD_FILL = PatternFill("solid", fgColor="1F3864")
HEAD_FONT = Font(bold=True, color="FFFFFF")
WARN_FILL = PatternFill("solid", fgColor="FCE4D6")
THIN = Side(style="thin", color="B4B4B4")
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)


@dataclass
class QueryResult:
    client: Client
    target: str                 # 세금계산서 매출 등
    period: Period
    status: str                 # 자료있음 / 자료없음 / 확인필요 / 오류
    count: float = 0            # 매수
    amount: float = 0           # 공급가액
    tax: float | None = None    # 세액 (계산서는 없음)
    partners: float = 0         # 거래처 수
    rows: list[dict] = field(default_factory=list)   # 발급구분별 내역
    raw: list[dict] = field(default_factory=list)    # 홈택스 원본 항목
    note: str = ""
    pdf: str = ""               # 저장한 인쇄본 파일명
    hometax_name: str = ""      # 홈택스상 상호


def safe_name(s: str, limit: int = 60) -> str:
    s = re.sub(r'[\\/:*?"<>|\[\]\r\n\t]', "_", s).strip(" .")
    return s[:limit] or "_"


def _header(ws, row: int, values: list[str]) -> None:
    for i, v in enumerate(values, 1):
        c = ws.cell(row=row, column=i, value=v)
        c.fill, c.font, c.border = HEAD_FILL, HEAD_FONT, BOX
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)


def _put_row(ws, row: int, values: list, num_cols: set[int] = frozenset(), fill=None) -> None:
    for j, v in enumerate(values, 1):
        cell = ws.cell(row=row, column=j, value=v)
        cell.border = BOX
        if isinstance(v, (int, float)):
            cell.number_format = NUM
        if fill is not None:
            cell.fill = fill


def _autowidth(ws, min_w=8, max_w=40):
    widths: dict[int, int] = {}
    for row in ws.iter_rows():
        for c in row:
            if c.value is None or c.row == 1 and ws.title != "조회결과" and c.column == 1:
                continue
            v = f"{c.value:,.0f}" if isinstance(c.value, (int, float)) else str(c.value)
            w = sum(2 if ord(ch) > 0x2E80 else 1 for ch in v.split("\n")[0]) + 2
            widths[c.column] = max(widths.get(c.column, 0), w)
    for col, w in widths.items():
        ws.column_dimensions[get_column_letter(col)].width = max(min_w, min(max_w, w))


def _n(v):
    """정수로 떨어지는 숫자는 int 로 (엑셀 표시용)."""
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return v


class RunExporter:
    """실행 1회 = 결과 폴더 1개. 결과가 하나 생길 때마다 파일을 다시 저장해 중간에 멈춰도 남는다."""

    def __init__(self, save_dir: str | Path, per_client_folder: bool = True):
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.root = Path(save_dir) / f"홈택스합계표_{stamp}"
        self.root.mkdir(parents=True, exist_ok=True)
        self.per_client_folder = per_client_folder
        self.results: list[QueryResult] = []

    def client_dir(self, c: Client) -> Path:
        d = self.root / safe_name(f"{c.name}_{c.bizno}") if self.per_client_folder else self.root
        d.mkdir(parents=True, exist_ok=True)
        return d

    def pdf_path(self, c: Client, target: str, period: Period) -> Path:
        return self.client_dir(c) / safe_name(f"{c.name}_{target}_{period.label}.pdf", 120)

    def add(self, r: QueryResult) -> None:
        self.results.append(r)
        self.write_client(r.client)
        self.write_summary()

    # ---------------------------------------------------------------- 거래처별
    def write_client(self, c: Client) -> Path:
        mine = [r for r in self.results if r.client.bizno == c.bizno]
        wb = Workbook()
        ws = wb.active
        ws.title = "합계"
        ws["A1"] = f"{c.name} ({c.bizno_fmt}) 전자(세금)계산서 합계표"
        ws["A1"].font = Font(bold=True, size=14)
        ws["A2"] = f"홈택스 조회일시: {datetime.now():%Y-%m-%d %H:%M}"
        cols = ["구분", "기간", "조회기간", "거래처수", "매수", "공급가액", "세액", "결과", "인쇄본", "비고"]
        _header(ws, 4, cols)
        for i, r in enumerate(mine, 5):
            _put_row(ws, i, [r.target, r.period.label, r.period.range_text(), _n(r.partners), _n(r.count),
                             _n(r.amount), _n(r.tax), r.status, r.pdf, r.note],
                     fill=WARN_FILL if r.status in ("오류", "확인필요") else None)
        _autowidth(ws)

        used = {"합계"}
        for r in mine:
            if not (r.rows or r.raw):
                continue
            title = safe_name(f"{r.target.replace(' ', '')}_{r.period.label}", 31)
            base, k = title, 2
            while title in used:
                title = f"{base[:28]}_{k}"
                k += 1
            used.add(title)
            sh = wb.create_sheet(title)
            sh["A1"] = f"{r.target}  {r.period.label}  ({r.period.range_text()})"
            sh["A1"].font = Font(bold=True, size=12)
            row = 3
            if r.rows:
                keys = list(r.rows[0].keys())
                _header(sh, row, keys)
                for item in r.rows:
                    row += 1
                    _put_row(sh, row, [_n(item.get(k)) for k in keys])
                row += 2
            if r.raw:
                sh.cell(row=row, column=1, value="홈택스 원본 항목").font = Font(bold=True)
                row += 1
                _header(sh, row, ["항목", "홈택스 항목명", "값"])
                for item in r.raw:
                    row += 1
                    _put_row(sh, row, [item["항목"], item["홈택스 항목명"], item["값"]])
            _autowidth(sh)
        path = self.client_dir(c) / safe_name(f"{c.name}_{c.bizno}_합계표.xlsx", 120)
        wb.save(path)
        return path

    # ---------------------------------------------------------------- 전체 요약
    def write_summary(self) -> Path:
        wb = Workbook()
        ws = wb.active
        ws.title = "조회결과"
        _header(ws, 1, ["No", "상호", "사업자번호", "구분", "기간", "거래처수", "매수", "공급가액", "세액", "결과", "인쇄본", "비고"])
        for i, r in enumerate(self.results, 2):
            _put_row(ws, i, [i - 1, r.client.name, r.client.bizno_fmt, r.target, r.period.label, _n(r.partners),
                             _n(r.count), _n(r.amount), _n(r.tax), r.status, r.pdf, r.note],
                     fill=WARN_FILL if r.status in ("오류", "확인필요") else None)
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        _autowidth(ws)

        # 거래처 × (구분, 기간) 공급가액 표 — ERP 금액과 맞춰보기용
        pv = wb.create_sheet("거래처별 공급가액")
        keys = list(dict.fromkeys((r.target, r.period.label) for r in self.results))
        _header(pv, 1, ["상호", "사업자번호"] + [f"{t}\n{p}" for t, p in keys])
        pv.row_dimensions[1].height = 32
        index = {(r.client.bizno, r.target, r.period.label): r for r in self.results}
        uniq: dict[str, Client] = {}
        for r in self.results:
            uniq.setdefault(r.client.bizno, r.client)
        clients = list(uniq.items())
        for i, (biz, cl) in enumerate(clients, 2):
            vals = [cl.name, cl.bizno_fmt]
            for t, p in keys:
                hit = index.get((biz, t, p))
                vals.append(None if hit is None else ("오류" if hit.status == "오류" else _n(hit.amount)))
            _put_row(pv, i, vals)
        pv.freeze_panes = "C2"
        _autowidth(pv, max_w=22)

        path = self.root / "00_전체요약.xlsx"
        wb.save(path)
        return path

    def write_log(self, lines: list[str]) -> None:
        (self.root / "작업기록.txt").write_text("\n".join(lines), encoding="utf-8")
