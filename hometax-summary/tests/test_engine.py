"""가짜 hometax_cli 로 엔진의 흐름(세션 1회, 결과 해석, 파일 저장, 일시정지)을 확인한다."""
import base64
import importlib
import sys
import textwrap
import threading
from pathlib import Path

import pytest
from openpyxl import load_workbook

from htsum.clients import Client
from htsum.engine import Engine, load_modules
from htsum.exporter import RunExporter
from htsum.periods import build_periods

FAKE = {
    "__init__.py": "",
    "http_client.py": "class Session:\n    pass\n",
    "credentials.py": textwrap.dedent('''
        import os
        class Credentials:
            def __init__(self, ok): self.ok = ok
            @classmethod
            def from_env(cls):
                return cls(bool(os.environ.get("HOMETAX_AGENT_CERT_PASSWORD")))
            def agent_available(self): return self.ok
    '''),
    "summary.py": textwrap.dedent('''
        from dataclasses import dataclass
        from datetime import date
        @dataclass(frozen=True)
        class SummaryAsk:
            document: str
            side: str
            business_no: str
            year: int
            quarters: tuple
            with_pdf: bool
            with_statement: bool
            today: date
    '''),
    "lookups.py": textwrap.dedent('''
        import base64
        CALLS = []
        SESSIONS = []
        class Sessions:
            def __init__(self, creds, connect, now):
                SESSIONS.append(self); self.closed = False
            def close(self): self.closed = True
        PDF = base64.b64encode(b"%PDF-1.4 fake" + b"x" * 2000).decode()
        def summary_side(s, ask):
            CALLS.append((s, ask))
            b = ask.business_no
            if b.endswith("9"):
                return {"document": ask.document, "side": ask.side, "business_name": None, "quarters": [],
                        "error": "수임 관계가 확인되지 않습니다"}
            if b.endswith("0"):
                line = {"summary": None, "pdf_base64": None, "error": "합계표 자료가 없습니다"}
            else:
                n = int(b[-1])
                data = {"totEtxivIsnScnt": str(n), "totSumSplCft": f"{n * 1000000:,}", "totSumAmt": "0",
                        "totSlsCnt": "2", "totPrhCnt": "3",
                        "bsnoIsnBuyeCnt": "2", "bsnoIsnSeprCnt": "3", "bsnoIsnEtxivIsnScnt": str(n),
                        "bsnoIsnSumSplCft": str(n * 1000000), "resnoIsnEtxivIsnScnt": "0"}
                if ask.document == "tax_invoice":
                    data["totSumTxamt"] = str(n * 100000)
                line = {"summary": data, "pdf_base64": PDF if ask.with_pdf else None, "error": None}
            line.update(period_code=1, quarter_name="x", date_from="", date_to="")
            return {"document": ask.document, "side": ask.side, "business_name": "홈택스상호",
                    "quarters": [line], "error": None}
    '''),
}


@pytest.fixture
def fake_dir(tmp_path):
    root = tmp_path / "hometax-py"
    pkg = root / "hometax_cli"
    pkg.mkdir(parents=True)
    for name, src in FAKE.items():
        (pkg / name).write_text(src, encoding="utf-8")
    (root / "hometax.py").write_text("", encoding="utf-8")
    for m in [m for m in sys.modules if m.startswith("hometax_cli")]:
        del sys.modules[m]
    yield root
    for m in [m for m in sys.modules if m.startswith("hometax_cli")]:
        del sys.modules[m]
    sys.path[:] = [p for p in sys.path if p != str(root.resolve())]


def _engine(fake_dir, **kw):
    settings = {"hometax_dir": str(fake_dir), "delay_sec": 0, "save_pdf": True, "pdf_statement": True}
    settings.update(kw)
    return Engine(settings, {"HOMETAX_AGENT_CERT_PATH": "c", "HOMETAX_AGENT_CERT_PASSWORD": "pw"}, log=lambda m: None)


def test_run(fake_dir, tmp_path):
    eng = _engine(fake_dir)
    clients = [Client("가상사", "1048100003"), Client("나상사", "1048100000"), Client("다상사", "1048100009")]
    targets = ["세금계산서 매출", "계산서 매입"]
    periods = build_periods(2026, "1기·2기 각각")
    ex = RunExporter(tmp_path / "out")
    got = []
    eng.run(clients, targets, periods, ex, lambda r, d, t: got.append((r, d, t)))

    lookups = importlib.import_module("hometax_cli.lookups")
    assert len(lookups.SESSIONS) == 1 and lookups.SESSIONS[0].closed          # 로그인 세션 1개 재사용
    assert len(lookups.CALLS) == 12 and all(s is lookups.SESSIONS[0] for s, _ in lookups.CALLS)
    ask = lookups.CALLS[1][1]
    assert (ask.document, ask.side, ask.business_no, ask.year, ask.quarters, ask.with_pdf) == \
        ("tax_invoice", "sales", "1048100003", 2026, (3, 4), True)
    assert lookups.CALLS[2][1].side == "purchase" and lookups.CALLS[2][1].document == "invoice"

    st = {(r.client.name, r.target, r.period.label): r for r, _, _ in got}
    a = st[("가상사", "세금계산서 매출", "2026-1기")]
    assert (a.status, a.count, a.amount, a.tax, a.partners) == ("자료있음", 3, 3000000, 300000, 2)
    assert a.pdf and (ex.root / "가상사_1048100003" / a.pdf).read_bytes().startswith(b"%PDF")
    b = st[("가상사", "계산서 매입", "2026-2기")]
    assert b.tax is None and b.partners == 3 and "세액" not in b.rows[0]
    assert st[("나상사", "세금계산서 매출", "2026-1기")].status == "자료없음"
    c = st[("다상사", "계산서 매입", "2026-2기")]
    assert c.status == "오류" and "수임" in c.note
    assert got[-1][1:] == (12, 12)

    wb = load_workbook(ex.root / "00_전체요약.xlsx")
    assert wb["조회결과"].max_row == 13
    assert len(list(ex.root.rglob("*_합계표.xlsx"))) == 3
    import os
    assert "HOMETAX_AGENT_CERT_PASSWORD" not in os.environ   # 끝나면 지운다


def test_pdf_missing_is_flagged(fake_dir, tmp_path):
    eng = _engine(fake_dir)
    eng._prepare()
    got = {"business_name": "x", "error": None,
           "quarters": [{"summary": {"totEtxivIsnScnt": "2", "totSumSplCft": "5,000"}, "pdf_base64": None, "error": None}]}
    p = build_periods(2026, "1기 예정 (1~3월)")[0]
    r = eng.to_result(Client("a", "1048100003"), "세금계산서 매출", p, got, RunExporter(tmp_path), with_pdf=True)
    assert r.status == "확인필요" and r.amount == 5000
    eng.close()


def test_pause_after_errors_and_stop(fake_dir, tmp_path):
    eng = _engine(fake_dir)
    clients = [Client(f"오류{i}", f"104810000{9}") for i in range(1)] * 6
    seen = []

    def watcher():  # 사용자가 일시정지 상태를 보고 '정지'를 누르는 상황
        assert eng.pause_flag.wait(10)
        seen.append(len(results))
        eng.stop_flag.set()

    results = []
    t = threading.Thread(target=watcher)
    t.start()
    from htsum.engine import StopRequested
    with pytest.raises(StopRequested):
        eng.run(clients, ["세금계산서 매출"], build_periods(2026, "1기 예정 (1~3월)"), RunExporter(tmp_path),
                lambda r, d, total: results.append(r))
    t.join()
    assert seen == [5] and len(results) == 5


def test_missing_login(fake_dir):
    eng = Engine({"hometax_dir": str(fake_dir)}, {}, log=lambda m: None)
    with pytest.raises(RuntimeError, match="세무대리인 로그인"):
        eng._prepare()


def test_bad_dir(tmp_path):
    with pytest.raises(RuntimeError, match="hometax_cli"):
        load_modules(str(tmp_path))
