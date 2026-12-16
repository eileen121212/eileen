"""조회 엔진: 정정교 세무사의 hometax-py(hometax_cli)를 불러 합계표를 읽는다.

hometax-py 는 재배포가 금지된 저작물이라 이 프로그램에 포함하지 않는다.
사용자 PC 에 있는 hometax-py 폴더를 설정에서 지정하면 그 폴더의 코드를 불러 쓴다.

한 번 실행하는 동안 홈택스 로그인 세션(lookups.Sessions)을 하나만 만들어
모든 거래처 조회에 재사용한다 (거래처마다 다시 로그인하지 않는다).
"""
from __future__ import annotations

import base64
import importlib
import os
import shutil
import sys
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Callable

from .clients import Client
from .exporter import QueryResult, RunExporter
from .periods import Period

# 조회 대상 → (document, side)
TARGETS = {
    "세금계산서 매출": ("tax_invoice", "sales"),
    "세금계산서 매입": ("tax_invoice", "purchase"),
    "계산서 매출": ("invoice", "sales"),
    "계산서 매입": ("invoice", "purchase"),
}

NO_DATA_MSG = "합계표 자료가 없습니다"

# 홈택스 합계표 항목 이름 → 한글
FIELD_LABELS = {
    "totSlsCnt": "매출처수(합계)",
    "totPrhCnt": "매입처수(합계)",
    "totEtxivIsnScnt": "매수(합계)",
    "totSumSplCft": "공급가액(합계)",
    "totSumTxamt": "세액(합계)",
    "totSumAmt": "합계금액(합계)",
    "bsnoIsnBuyeCnt": "사업자번호 발급분 매출처수",
    "bsnoIsnSeprCnt": "사업자번호 발급분 매입처수",
    "bsnoIsnEtxivIsnScnt": "사업자번호 발급분 매수",
    "bsnoIsnSumSplCft": "사업자번호 발급분 공급가액",
    "bsnoIsnSumTxamt": "사업자번호 발급분 세액",
    "bsnoIsnTotSumAmt": "사업자번호 발급분 합계금액",
    "resnoIsnBuyeCnt": "주민번호 발급분 매출처수",
    "resnoIsnSeprCnt": "주민번호 발급분 매입처수",
    "resnoIsnEtxivIsnScnt": "주민번호 발급분 매수",
    "resnoIsnSumSplCft": "주민번호 발급분 공급가액",
    "resnoIsnSumTxamt": "주민번호 발급분 세액",
    "resnoIsnTotSumAmt": "주민번호 발급분 합계금액",
}

# 로그인 정보 환경변수 (hometax-py README 기준)
ENV_KEYS = [
    "HOMETAX_VAULT", "HOMETAX_VAULT_PASSWORD",
    "HOMETAX_AGENT_CERT_PATH", "HOMETAX_AGENT_CERT_PASSWORD", "HOMETAX_AGENT_USER_ID",
    "HOMETAX_AGENT_PASSWORD", "HOMETAX_AGENT_ADMIN_NO", "HOMETAX_AGENT_ADMIN_PASSWORD",
    "HOMETAX_AGENT_BUSINESS_NO", "HOMETAX_NODE_BIN",
]


class StopRequested(Exception):
    pass


def num(v) -> float:
    try:
        return float(str(v).replace(",", "").strip() or 0)
    except ValueError:
        return 0.0


def check_hometax_dir(folder: str) -> str | None:
    """문제가 있으면 안내 문구, 정상이면 None."""
    if not folder:
        return "hometax-py 폴더를 지정하세요 (설정 탭)."
    p = Path(folder)
    if not (p / "hometax_cli" / "lookups.py").is_file():
        return f"'{folder}' 안에 hometax_cli 폴더가 없습니다. hometax.py 가 들어있는 폴더를 지정하세요."
    return None


def node_bin_ok(node_bin: str) -> bool:
    """node 실행파일 칸 값이 실제 node(.exe) 인지."""
    p = Path(node_bin)
    return p.is_file() and p.name.lower() in ("node", "node.exe")


def find_node(node_bin: str = "") -> str | None:
    """지정한 node 가 올바르면 그것, 아니면 PATH 의 node."""
    if node_bin and node_bin_ok(node_bin):
        return node_bin
    return shutil.which("node")


@dataclass
class Modules:
    lookups: object
    summary: object
    credentials: object
    http_client: object


def load_modules(folder: str) -> Modules:
    err = check_hometax_dir(folder)
    if err:
        raise RuntimeError(err)
    folder = str(Path(folder).resolve())
    if folder not in sys.path:
        sys.path.insert(0, folder)
    names = ("lookups", "summary", "credentials", "http_client")
    mods = [importlib.import_module(f"hometax_cli.{n}") for n in names]
    loaded_from = Path(mods[0].__file__).resolve().parent.parent
    if loaded_from != Path(folder):
        raise RuntimeError(f"다른 위치의 hometax_cli 가 이미 불러와져 있습니다: {loaded_from}. 프로그램을 다시 시작하세요.")
    return Modules(*mods)


class Engine:
    """조회 실행기. run() 은 작업 스레드 하나에서 호출한다."""

    def __init__(self, settings: dict, login: dict, log: Callable[[str], None] = print,
                 modules: Modules | None = None):
        self.settings = settings
        self.login = {k: v for k, v in login.items() if k in ENV_KEYS and v}
        self.log = log
        self.mods = modules
        self.sessions = None
        self.pause_flag = threading.Event()
        self.stop_flag = threading.Event()

    # ------------------------------------------------------------ 준비
    def _prepare(self) -> None:
        if self.mods is None:
            self.mods = load_modules(self.settings.get("hometax_dir", ""))
        node = find_node(self.login.get("HOMETAX_NODE_BIN") or self.settings.get("node_bin", ""))
        if node:
            self.login["HOMETAX_NODE_BIN"] = node
        else:
            self.login.pop("HOMETAX_NODE_BIN", None)
            self.log("⚠ Node.js(node)를 찾지 못했습니다. 홈택스 보안 스크립트 처리에 필요합니다 (nodejs.org 에서 LTS 설치).")
        # hometax-py 는 로그인 정보를 환경변수로 받는다. 이 프로그램 프로세스 안에서만 설정된다.
        for k in ENV_KEYS:
            os.environ.pop(k, None)
        os.environ.update(self.login)
        creds = self.mods.credentials.Credentials.from_env()
        if not creds.agent_available():
            raise RuntimeError("세무대리인 로그인 정보가 없습니다. 인증서 경로/비밀번호 또는 암호 저장고를 확인하세요.")
        self.sessions = self.mods.lookups.Sessions(creds, self.mods.http_client.Session, datetime.now(timezone.utc))

    def close(self) -> None:
        if self.sessions is not None:
            try:
                self.sessions.close()
            except Exception:
                pass
            self.sessions = None
        for k in ENV_KEYS:
            os.environ.pop(k, None)

    # ------------------------------------------------------------ 조회 1건
    def query(self, c: Client, target: str, p: Period, with_pdf: bool, with_statement: bool) -> dict:
        document, side = TARGETS[target]
        ask = self.mods.summary.SummaryAsk(
            document=document, side=side, business_no=c.bizno, year=p.year,
            quarters=p.quarters, with_pdf=with_pdf, with_statement=with_statement, today=date.today(),
        )
        return self.mods.lookups.summary_side(self.sessions, ask)

    def to_result(self, c: Client, target: str, p: Period, got: dict, exporter: RunExporter,
                  with_pdf: bool) -> QueryResult:
        base = dict(client=c, target=target, period=p)
        if got.get("error"):
            return QueryResult(**base, status="오류", note=str(got["error"])[:200])
        lines = got.get("quarters") or []
        line = lines[0] if lines else {}
        name = got.get("business_name") or ""
        if line.get("error"):
            if NO_DATA_MSG in str(line["error"]):
                return QueryResult(**base, status="자료없음", hometax_name=name)
            return QueryResult(**base, status="오류", note=str(line["error"])[:200], hometax_name=name)
        data = line.get("summary") or {}
        count = num(data.get("totEtxivIsnScnt"))
        amount = num(data.get("totSumSplCft") if data.get("totSumSplCft") not in (None, "") else data.get("totSumAmt"))
        tax = num(data.get("totSumTxamt")) if TARGETS[target][0] == "tax_invoice" else None
        partners = num(data.get("totSlsCnt") if TARGETS[target][1] == "sales" else data.get("totPrhCnt"))
        rows = []
        for prefix, title in (("bsno", "사업자등록번호 발급분"), ("resno", "주민등록번호 발급분")):
            cnt_key = f"{prefix}Isn{'BuyeCnt' if TARGETS[target][1] == 'sales' else 'SeprCnt'}"
            row = {"발급구분": title, "거래처수": num(data.get(cnt_key)),
                   "매수": num(data.get(f"{prefix}IsnEtxivIsnScnt")),
                   "공급가액": num(data.get(f"{prefix}IsnSumSplCft"))}
            if tax is not None:
                row["세액"] = num(data.get(f"{prefix}IsnSumTxamt"))
            rows.append(row)
        raw = [{"항목": FIELD_LABELS.get(k, ""), "홈택스 항목명": k, "값": v} for k, v in data.items()]

        status, note, pdf_name = ("자료있음" if count > 0 else "자료없음"), "", ""
        if line.get("pdf_base64"):
            path = exporter.pdf_path(c, target, p)
            path.write_bytes(base64.b64decode(line["pdf_base64"]))
            pdf_name = path.name
        elif with_pdf and count > 0:
            status, note = "확인필요", "합계 금액은 읽었지만 인쇄본(PDF)을 받지 못했습니다"
        return QueryResult(**base, status=status, count=count, amount=amount, tax=tax, partners=partners,
                           rows=rows, raw=raw, note=note, pdf=pdf_name, hometax_name=name)

    # ------------------------------------------------------------ 일괄 실행
    def _check_stop(self) -> None:
        while self.pause_flag.is_set() and not self.stop_flag.is_set():
            time.sleep(0.3)
        if self.stop_flag.is_set():
            raise StopRequested()

    def _login_failed(self) -> bool:
        """세무대리인 로그인 자체가 실패했는지 (hometax-py 는 같은 실행에서 로그인을 다시 시도하지 않는다)."""
        s = self.sessions
        return (s is not None and getattr(s, "_agent_tried", False) and getattr(s, "_agent", None) is None
                and getattr(s, "_agent_error", None) is not None)

    def run(self, clients: list[Client], targets: list[str], periods: list[Period], exporter: RunExporter,
            on_result: Callable[[QueryResult, int, int], None]) -> None:
        self.stop_flag.clear()
        with_pdf = bool(self.settings.get("save_pdf", True))
        with_statement = bool(self.settings.get("pdf_statement", True))
        delay = float(self.settings.get("delay_sec", 1.0))
        total = len(clients) * len(targets) * len(periods)
        done = errors_in_row = 0
        self.log("홈택스 로그인 준비 중...")
        self._prepare()
        try:
            for c in clients:
                for target in targets:
                    for p in periods:
                        self._check_stop()
                        try:
                            got = self.query(c, target, p, with_pdf, with_statement)
                            r = self.to_result(c, target, p, got, exporter, with_pdf)
                        except StopRequested:
                            raise
                        except Exception as e:  # hometax-py 내부 예외
                            r = QueryResult(client=c, target=target, period=p, status="오류",
                                            note=f"{type(e).__name__}: {e}"[:200])
                        done += 1
                        exporter.add(r)
                        on_result(r, done, total)
                        if self._login_failed():
                            raise RuntimeError(f"홈택스 로그인 실패: {r.note} (인증서 폴더·비밀번호를 확인하세요)")
                        errors_in_row = errors_in_row + 1 if r.status == "오류" else 0
                        if errors_in_row >= 5:
                            self.log("⚠ 연속 5건 오류가 나서 일시정지했습니다. 작업 기록의 오류 내용을 확인하고 '계속' 또는 '정지'를 누르세요.")
                            self.pause_flag.set()
                            errors_in_row = 0
                        if delay > 0 and done < total:
                            time.sleep(delay)
        finally:
            self.close()
