"""조회 기간 (홈택스 합계표는 부가세 신고기간 단위로 조회된다)."""
from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class Period:
    label: str                  # 예: "2026-1기예정"
    year: int
    quarters: tuple[int, int]   # hometax-py 의 quarter_from, quarter_to

    @property
    def start(self) -> date:
        return date(self.year, self.quarters[0] * 3 - 2, 1)

    @property
    def end(self) -> date:
        m = self.quarters[1] * 3
        return date(self.year, m, calendar.monthrange(self.year, m)[1])

    def range_text(self) -> str:
        return f"{self.start:%Y-%m-%d} ~ {self.end:%Y-%m-%d}"


# (화면 표시명, [(라벨 접미사, 분기범위), ...])
PERIOD_TYPES = [
    ("1기 예정 (1~3월)", [("1기예정", (1, 1))]),
    ("1기 확정 (4~6월)", [("1기확정", (2, 2))]),
    ("1기 전체 (1~6월)", [("1기", (1, 2))]),
    ("2기 예정 (7~9월)", [("2기예정", (3, 3))]),
    ("2기 확정 (10~12월)", [("2기확정", (4, 4))]),
    ("2기 전체 (7~12월)", [("2기", (3, 4))]),
    ("1기·2기 각각", [("1기", (1, 2)), ("2기", (3, 4))]),
    ("분기별 4개", [("1기예정", (1, 1)), ("1기확정", (2, 2)), ("2기예정", (3, 3)), ("2기확정", (4, 4))]),
]
PERIOD_NAMES = [p[0] for p in PERIOD_TYPES]


def build_periods(year: int, period_name: str) -> list[Period]:
    for name, items in PERIOD_TYPES:
        if name == period_name:
            return [Period(f"{year}-{suffix}", year, q) for suffix, q in items]
    raise ValueError(f"알 수 없는 기간 유형: {period_name}")


def default_period(today: date) -> tuple[int, str]:
    """오늘 기준으로 가장 최근에 끝난 신고기간."""
    m = today.month
    if m <= 3:
        return today.year - 1, PERIOD_NAMES[4]   # 작년 2기 확정
    if m <= 6:
        return today.year, PERIOD_NAMES[0]
    if m <= 9:
        return today.year, PERIOD_NAMES[1]
    return today.year, PERIOD_NAMES[3]
