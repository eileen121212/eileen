from datetime import date

from openpyxl import load_workbook

from htsum.clients import Client, bizno_valid, export_clients, format_bizno, import_clients
from htsum.exporter import QueryResult, RunExporter
from htsum.periods import PERIOD_NAMES, build_periods, default_period


def test_periods():
    p = build_periods(2026, PERIOD_NAMES[0])
    assert [(x.label, x.start, x.end, x.quarters) for x in p] == [("2026-1기예정", date(2026, 1, 1), date(2026, 3, 31), (1, 1))]
    p = build_periods(2026, "2기 확정 (10~12월)")[0]
    assert p.quarters == (4, 4) and p.range_text() == "2026-10-01 ~ 2026-12-31"
    assert [x.quarters for x in build_periods(2026, "1기·2기 각각")] == [(1, 2), (3, 4)]
    assert len(build_periods(2026, "분기별 4개")) == 4
    # hometax-py 가 받는 분기 조합만 쓴다
    ok = {(1, 1), (2, 2), (3, 3), (4, 4), (1, 2), (3, 4)}
    assert all(x.quarters in ok for n in PERIOD_NAMES for x in build_periods(2026, n))


def test_default_period():
    assert default_period(date(2026, 12, 15)) == (2026, "2기 예정 (7~9월)")
    assert default_period(date(2027, 1, 10)) == (2026, "2기 확정 (10~12월)")


def test_bizno():
    assert bizno_valid("220-81-62517")
    assert not bizno_valid("220-81-62518")
    assert format_bizno("2208162517") == "220-81-62517"


def test_import_clients_with_header(tmp_path):
    f = tmp_path / "c.csv"
    f.write_text("번호,상호명,사업자등록번호,담당\n1,가나상사,220-81-62517,김\n2,중복,2208162517,\n3,잘못,123,\n",
                 encoding="utf-8-sig")
    cs = import_clients(f)
    assert [(c.name, c.bizno, c.memo) for c in cs] == [("가나상사", "2208162517", "김")]


def test_import_export_xlsx_roundtrip(tmp_path):
    f = tmp_path / "c.xlsx"
    export_clients(f, [Client("가", "2208162517"), Client("나", "1048100000", "메모")])
    cs = import_clients(f)
    assert [(c.name, c.bizno, c.memo) for c in cs] == [("가", "2208162517", ""), ("나", "1048100000", "메모")]


def test_import_no_header(tmp_path):
    f = tmp_path / "c.csv"
    f.write_text("가나상사,2208162517\n다라,1048100000\n", encoding="cp949")
    assert [c.name for c in import_clients(f)] == ["가나상사", "다라"]


def test_exporter(tmp_path):
    ex = RunExporter(tmp_path, per_client_folder=True)
    c = Client("가나상사", "2208162517")
    per = build_periods(2026, PERIOD_NAMES[0])[0]
    ex.add(QueryResult(c, "세금계산서 매출", per, "자료있음", 2.0, 3000.0, 300.0, partners=1.0,
                       rows=[{"발급구분": "사업자등록번호 발급분", "공급가액": 1000.0}],
                       raw=[{"항목": "매수(합계)", "홈택스 항목명": "totEtxivIsnScnt", "값": "2"}]))
    ex.add(QueryResult(c, "세금계산서 매입", per, "자료없음"))
    wb = load_workbook(ex.root / "00_전체요약.xlsx")
    assert wb["조회결과"].max_row == 3
    files = list(ex.root.rglob("*_합계표.xlsx"))
    assert len(files) == 1
    cw = load_workbook(files[0])
    assert cw.sheetnames == ["합계", "세금계산서매출_2026-1기예정"]
    sh = cw["세금계산서매출_2026-1기예정"]
    assert sh["B4"].value == 1000 and isinstance(sh["B4"].value, int)
    assert sh["B8"].value == "totEtxivIsnScnt"
    assert cw["합계"]["F5"].value == 3000
