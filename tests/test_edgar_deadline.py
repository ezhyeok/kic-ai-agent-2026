"""13F 제출 기한: 분기말 + 45일, 주말·연방 공휴일이면 다음 영업일(SEC Form 13F FAQ 25)."""

from datetime import date

import pytest

from diligent.edgar import days_past_deadline, filing_deadline, is_business_day, us_federal_holidays

# SEC Form 13F FAQ 25(2026-09-28 갱신본)에 적힌 기한. 요일도 FAQ 표기 그대로.
FAQ_DEADLINES = [
    ("2025-12-31", "2026-02-17", "Tuesday"),  # 2/14 토요일, 2/16 Washington's Birthday
    ("2026-03-31", "2026-05-15", "Friday"),
    ("2026-06-30", "2026-08-14", "Friday"),
    ("2026-09-30", "2026-11-16", "Monday"),
    ("2026-12-31", "2027-02-16", "Tuesday"),  # 2/14 일요일, 2/15 Washington's Birthday
    ("2027-03-31", "2027-05-17", "Monday"),
    ("2027-06-30", "2027-08-16", "Monday"),
    ("2027-09-30", "2027-11-15", "Monday"),
    ("2027-12-31", "2028-02-14", "Monday"),
    ("2028-03-31", "2028-05-15", "Monday"),
    ("2028-06-30", "2028-08-14", "Monday"),
    ("2028-09-30", "2028-11-14", "Tuesday"),
    ("2028-12-31", "2029-02-14", "Wednesday"),
]


@pytest.mark.parametrize("period, due, weekday", FAQ_DEADLINES)
def test_deadlines_match_sec_faq(period, due, weekday):
    d = filing_deadline(period)
    assert d == date.fromisoformat(due)
    assert d.strftime("%A") == weekday


def test_fourth_quarter_2025_filed_on_the_deadline_is_on_time():
    # 분기말 후 48일째지만 기한 당일이다(예전 '47일 초과' 기준으로는 지연으로 잘못 잡혔다)
    assert days_past_deadline("2025-12-31", "2026-02-17") == 0
    assert days_past_deadline("2025-12-31", "2026-02-18") == 1
    assert days_past_deadline("2025-12-31", "2026-02-13") == -4


def test_accepts_date_objects():
    assert filing_deadline(date(2026, 9, 30)) == date(2026, 11, 16)
    assert days_past_deadline(date(2026, 9, 30), date(2026, 11, 17)) == 1


def test_federal_holidays_and_observed_days():
    h2026 = us_federal_holidays(2026)
    assert date(2026, 1, 19) in h2026  # Martin Luther King Jr. Day (1월 셋째 월요일)
    assert date(2026, 2, 16) in h2026  # Washington's Birthday (2월 셋째 월요일)
    assert date(2026, 5, 25) in h2026  # Memorial Day (5월 마지막 월요일)
    assert date(2026, 7, 3) in h2026 and date(2026, 7, 4) not in h2026  # 7/4 토요일 → 금요일에 쉰다
    assert date(2026, 11, 26) in h2026  # Thanksgiving (11월 넷째 목요일)
    assert len(h2026) == 11
    assert date(2021, 12, 31) in us_federal_holidays(2022)  # 2022-01-01 토요일 → 전날
    assert not is_business_day(date(2021, 12, 31))
    assert date(2020, 6, 19) not in us_federal_holidays(2020)  # Juneteenth 는 2021년부터
    assert not is_business_day(date(2026, 2, 14)) and not is_business_day(date(2026, 2, 16))
    assert is_business_day(date(2026, 2, 17))
