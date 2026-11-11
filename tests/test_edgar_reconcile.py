"""보유내역 읽기의 품질 점검: 표지 합계 대조, 금액 단위 점검, 주식 수 0인 행."""

import pytest
from test_edgar_support import (AKRE_2021_RESTATEMENT, BAUPOST_THOUSANDS, BRK_NEW_HOLDINGS, BRK_ORIGINAL, FileClient,
                                filing)

from diligent.analytics import compare, equity_book
from diligent.edgar import (CoverPage, Filing13F, Holdings, Position, build_holdings, check_value_unit, get_holdings,
                            holdings_from_xml, parse_info_table)


def f13(filing_date="2026-05-14", period="2026-03-31", accession="0000000001-26-000001", form="13F-HR"):
    return Filing13F(cik=1, form=form, accession=accession, filing_date=filing_date, period=period)


def pos(cusip, value, shares, put_call="", share_type="SH"):
    return Position(issuer=f"ISSUER {cusip}", title_class="COM", cusip=cusip, value_usd=value, shares=shares,
                    share_type=share_type, put_call=put_call, discretion="SOLE")


# ------------------------------------------------------------------ 표지 합계 대조
def test_real_filing_reconciles_with_cover_totals():
    h = get_holdings(FileClient(), filing(BRK_ORIGINAL))
    assert h.rows_parsed == h.table_entry_total == 110
    assert h.value_parsed_usd == h.table_value_total_usd == 258_701_144_516
    assert h.reconciled is True
    assert h.reconcile_note == "표지 합계와 일치: 110개 행, $258,701,144,516"
    assert h.cover.confidential_omitted is True and h.confidential_omitted is True
    assert any("비공개 처리" in n for n in h.notes)
    assert h.composition == [] and h.as_of is None  # 한 공시를 그대로 읽은 것(정정 반영 아님)


def test_pre_2023_totals_are_converted_from_thousands():
    h = get_holdings(FileClient(), filing(AKRE_2021_RESTATEMENT))
    assert h.cover.table_value_total == 14_686_334  # 표지에 적힌 값(천 달러)
    assert h.value_parsed_usd == h.table_value_total_usd == 14_686_334_000
    assert (h.rows_parsed, h.table_entry_total, h.reconciled) == (24, 24, True)
    assert h.notes == []


def test_single_amendment_filing_is_still_loadable_as_filed():
    h = get_holdings(FileClient(), filing(BRK_NEW_HOLDINGS))
    assert len(h.positions) == 4 and h.reconciled is True
    assert h.value_parsed_usd == 1_106_550_356


def test_mismatch_is_reported_in_korean():
    cover = CoverPage(table_entry_total=3, table_value_total=3_500_000)
    h = build_holdings(f13(), [pos("AAA", 1_000_000, 10_000), pos("BBB", 2_000_000, 20_000)], "x", "t", cover)
    assert h.reconciled is False
    assert (h.rows_parsed, h.table_entry_total) == (2, 3)
    assert (h.value_parsed_usd, h.table_value_total_usd) == (3_000_000, 3_500_000)
    assert h.reconcile_note == "표지 합계와 불일치: 행 수 2개(표지 3개), 금액 $3,000,000(표지 $3,500,000)"
    assert h.notes == [h.reconcile_note]


def test_rounding_differences_are_tolerated_but_not_real_gaps():
    rows = [pos("AAA", 1_000_000, 10_000), pos("BBB", 2_000_000, 20_000)]
    assert build_holdings(f13(), rows, "x", "t", CoverPage(table_entry_total=2, table_value_total=3_000_002)).reconciled
    off = build_holdings(f13(), rows, "x", "t", CoverPage(table_entry_total=2, table_value_total=3_000_003))
    assert off.reconciled is False and "금액" in off.reconcile_note and "행 수" not in off.reconcile_note


def test_thousandfold_gap_points_at_unit_mismatch():
    cover = CoverPage(table_entry_total=1, table_value_total=1_000)  # 표지만 천 달러로 적은 경우
    h = build_holdings(f13(), [pos("AAA", 1_000_000, 10_000)], "x", "t", cover)
    assert h.reconciled is False and "1,000배" in h.reconcile_note


def test_without_cover_reconciliation_is_skipped_not_failed():
    h = build_holdings(f13(), [pos("AAA", 1_000_000, 10_000)], "x", "t", None)
    assert h.reconciled is None and h.table_entry_total is None and h.table_value_total_usd is None
    assert h.rows_parsed == 1 and h.value_parsed_usd == 1_000_000
    assert h.notes == []
    # 표지에 합계 칸이 빈 경우(13F-NT 등)도 같다
    notice = CoverPage(report_type="13F NOTICE")
    assert build_holdings(f13(), [pos("AAA", 1.0, 1.0)], "x", "t", notice).reconciled is None


def test_holdings_built_by_hand_still_work():
    h = Holdings(filing=f13(), positions=[pos("AAA", 1_000_000, 10_000)], source_url="x", fetched_at="t")
    assert h.rows_parsed == 1 and h.value_parsed_usd == 1_000_000
    assert h.reconciled is None and h.cover is None and h.confidential_omitted is None
    assert h.composition_label == "" and h.n_securities == 1


def test_combination_report_is_noted():
    cover = CoverPage(report_type="13F COMBINATION REPORT", table_entry_total=1, table_value_total=1_000_000)
    h = build_holdings(f13(), [pos("AAA", 1_000_000, 10_000)], "x", "t", cover)
    assert h.reconciled is True and any("COMBINATION" in n for n in h.notes)


# ------------------------------------------------------------------ 금액 단위 점검
def test_real_filing_in_thousands_after_the_switch_is_rescaled():
    h = get_holdings(FileClient(), filing(BAUPOST_THOUSANDS))  # 2026-08-13 제출, 금액은 천 달러로 적혀 있다
    u = h.value_unit_check
    assert (u["assumed"], u["implied"], u["value_unit"], u["applied"], u["suspect"]) == (
        "USD", "USD_THOUSANDS", "thousands_detected", True, False)
    assert u["share_below_1"] == 1.0 and u["priceable_rows"] >= 5 and u["schema_version"] == "X0202"
    assert u["median_price_before"] < 1 and u["median_price_after"] == pytest.approx(u["median_price_before"] * 1000)
    # 표지도 천 달러로 적혀 있어 함께 ×1000 하고, 그래도 표지와 일치한다(표지의 원래 숫자는 그대로 남는다)
    assert h.cover.table_value_total == 5_415_853
    assert h.value_parsed_usd == h.table_value_total_usd == 5_415_853_000 and h.reconciled is True
    note = next(n for n in h.notes if "환산했다" in n)
    assert note.startswith("이 공시는 금액을 천 달러 단위로 적은 것으로 보여 1,000배로 환산했다(주당 가격 중앙값 0.")
    assert "확인 필요" not in note


def test_real_filings_in_the_expected_unit_are_not_flagged():
    for acc, unit in ((BRK_ORIGINAL, "USD"), (AKRE_2021_RESTATEMENT, "USD_THOUSANDS")):
        u = get_holdings(FileClient(), filing(acc)).value_unit_check
        assert (u["assumed"], u["implied"], u["suspect"], u["note"]) == (unit, unit, False, "")
        assert (u["applied"], u["factor"], u["value_unit"]) == (False, 1.0, {"USD": "dollars"}.get(unit, "thousands"))


def test_pre_2023_filing_written_in_dollars_is_read_as_dollars():
    # 2022년 제출이라 ×1000 으로 읽었는데, 주당 금액(적힌 금액 ÷ 주식 수)이 모두 50 → 달러로 적은 공시(천 달러면 주당 5만 달러)
    rows = [pos(f"C{i}", 50.0 * 1_000 * 1000, 1_000) for i in range(6)]
    u = check_value_unit(rows, "2022-11-14")
    assert (u["assumed"], u["implied"], u["value_unit"], u["applied"], u["suspect"]) == (
        "USD_THOUSANDS", "USD", "dollars_detected", True, False)
    assert (u["multiplier"], u["factor"]) == (1.0, 0.001)
    assert "2023-01-03 이전 제출분이지만 금액을 달러 단위로 적은 것으로 보여" in u["note"]
    assert "(주당 가격 중앙값 50,000달러 → 50달러, 보통주 6종목 기준)" in u["note"]
    # 표지 합계가 어느 단위로도 맞지 않으면(적힌 숫자 합계 300,000 의 1/20) 고쳐 쓰지 않고 알리기만 한다
    odd = check_value_unit(rows, "2022-11-14", cover_total=15_000.0)
    assert (odd["implied"], odd["applied"], odd["suspect"], odd["multiplier"]) == ("USD", False, True, 1000.0)
    assert "금액 단위 확인 필요" in odd["note"] and "고쳐 쓰지 않았음" in odd["note"]


def test_unit_check_stays_silent_without_enough_evidence():
    few = [pos(f"C{i}", 100.0, 1_000) for i in range(4)]  # 4개 행뿐
    assert check_value_unit(few, "2026-05-14")["implied"] is None
    assert check_value_unit(few, "2026-05-14")["suspect"] is False
    mixed = [pos(f"C{i}", 100.0, 1_000) for i in range(5)] + [pos(f"D{i}", 100_000.0, 1_000) for i in range(5)]
    u = check_value_unit(mixed, "2026-05-14")  # 절반만 1달러 미만 → 판단하지 않는다
    assert (u["implied"], u["suspect"], u["share_below_1"]) == ("AMBIGUOUS", False, 0.5)
    # 옵션·원금(PRN) 행은 주당 금액 계산에서 뺀다
    only_options = [pos(f"C{i}", 100.0, 1_000, put_call="Put") for i in range(8)]
    assert check_value_unit(only_options, "2026-05-14")["priceable_rows"] == 0


# ------------------------------------------------------------------ 주식 수 0·금액 없는 행
def table(*rows: str) -> str:
    body = "".join(
        "<infoTable><nameOfIssuer>{0} CO</nameOfIssuer><titleOfClass>COM</titleOfClass><cusip>{0}</cusip>"
        "{1}<shrsOrPrnAmt>{2}<sshPrnamtType>SH</sshPrnamtType></shrsOrPrnAmt>"
        "<investmentDiscretion>SOLE</investmentDiscretion></infoTable>".format(*r.split("|"))
        for r in rows
    )
    ns = "http://www.sec.gov/edgar/document/thirteenf/informationtable"
    return f'<informationTable xmlns="{ns}">{body}</informationTable>'


BAD_TABLE = table(
    "AAA|<value>1000000</value>|<sshPrnamt>10000</sshPrnamt>",
    "BBB|<value>2,000,000</value>|<sshPrnamt>20,000</sshPrnamt>",  # 쉼표가 든 숫자도 읽는다
    "ZERO|<value>500000</value>|<sshPrnamt>0</sshPrnamt>",  # 주식 수 0
    "NOSH|<value>300000</value>|",  # 주식 수 없음
    "NOVAL||<sshPrnamt>100</sshPrnamt>",  # 금액 없음
    "JUNK|<value>n/a</value>|<sshPrnamt>100</sshPrnamt>",  # 금액이 숫자가 아님
    "TINY|<value>0</value>|<sshPrnamt>100</sshPrnamt>",  # 금액 0(반올림된 소액)은 쓸 수 있다
)


def test_unusable_rows_are_left_out_by_default():
    rows = parse_info_table(BAD_TABLE, "2026-05-14")
    assert [p.cusip for p in rows] == ["AAA", "BBB", "TINY"]
    assert rows[1].value_usd == 2_000_000 and rows[1].shares == 20_000
    assert all(p.shares > 0 for p in rows)
    everything = parse_info_table(BAD_TABLE, "2026-05-14", include_unusable=True)
    assert [p.cusip for p in everything] == ["AAA", "BBB", "ZERO", "NOSH", "NOVAL", "JUNK", "TINY"]
    assert [p.shares for p in everything if p.cusip in ("ZERO", "NOSH")] == [0.0, 0.0]


def test_excluded_rows_still_count_towards_reconciliation():
    h = holdings_from_xml(f13(), BAD_TABLE, "x", "t", CoverPage(table_entry_total=7, table_value_total=3_800_000))
    assert [p.cusip for p in h.positions] == ["AAA", "BBB", "TINY"]
    assert [p.cusip for p in h.excluded_rows] == ["ZERO", "NOSH", "NOVAL", "JUNK"]
    assert (h.rows_parsed, h.value_parsed_usd, h.reconciled) == (7, 3_800_000, True)
    assert any("4개" in n and "$800,000" in n and "제외" in n for n in h.notes)


def test_zero_share_row_cannot_break_the_price_trade_identity():
    old = build_holdings(f13("2026-02-13", "2025-12-31"),
                         [pos("AAA", 1_000_000, 10_000), pos("BBB", 2_000_000, 20_000)], "x", "t")
    # 다음 분기 공시에 AAA 가 '주식 수 0, 금액 1,200,000'으로 잘못 적힌 경우
    new = build_holdings(f13(), [pos("AAA", 1_200_000, 0), pos("BBB", 2_200_000, 20_000)], "x", "t")
    assert [p.cusip for p in new.positions] == ["BBB"] and [p.cusip for p in new.excluded_rows] == ["AAA"]
    assert all(a.price is not None for a in equity_book(new.positions).values())
    c = compare(old, new)
    assert c["identity_residual_usd"] == pytest.approx(0, abs=1e-6)
