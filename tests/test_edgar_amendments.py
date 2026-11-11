"""분기 보유내역에 정정 공시를 반영하는 규칙(시점 정합 포함) — 실제 공시 표본과 가상 데이터로 확인한다."""

from datetime import date

import pytest
from test_edgar_support import (AKRE_2021_ORIGINAL, AKRE_2021_RESTATEMENT, AKRE_2024_MISLABELLED, AKRE_2024_ORIGINAL,
                                BRK_NEW_HOLDINGS, BRK_ORIGINAL, FX, FileClient, quarter)

from diligent.analytics import equity_book, portfolio_metrics
from diligent.edgar import (CoverPage, Filing13F, Holdings, Position, build_holdings, compose_quarter_holdings,
                            composition_label, get_holdings, get_quarter_holdings, select_quarter_filings)
from diligent.sources import DataSource, FixtureSource, SecSource


def roles(h: Holdings) -> dict[str, str]:
    return {c["accession"]: c["role"] for c in h.composition}


# ------------------------------------------------------------------ 실제 공시: 추가 보유(NEW HOLDINGS)
def test_new_holdings_amendment_is_added_to_the_original():
    h = get_quarter_holdings(FileClient(), quarter(BRK_ORIGINAL, BRK_NEW_HOLDINGS))
    assert h.filing.accession == BRK_ORIGINAL  # 기준 공시는 원본
    assert len(h.positions) == 114  # 원본 110행 + 추가 4행(공시에 적힌 행 단위)
    assert h.n_securities == len(h.aggregated()) == 39  # 같은 CUSIP·옵션 구분끼리 합치면 39종목
    assert h.rows_parsed == h.table_entry_total == 114
    assert h.value_parsed_usd == h.table_value_total_usd == 258_701_144_516 + 1_106_550_356
    assert h.reconciled is True and "2건 모두" in h.reconcile_note
    assert h.composition_label == "원본 + 정정 1건 반영"
    assert roles(h) == {BRK_ORIGINAL: "base", BRK_NEW_HOLDINGS: "added"}
    added = h.composition[1]
    assert added["form"] == "13F-HR/A" and added["amendment_type"] == added["applied_as"] == "NEW HOLDINGS"
    assert added["accepted_date"] == "2025-08-14" and added["accepted"] == "2025-08-14T20:10:02.000Z"
    assert added["amendment_no"] == 1 and added["used"] is True
    assert (added["rows"], added["value_usd"], added["reconciled"]) == (4, 1_106_550_356, True)
    assert h.composition[0]["applied_as"] == "ORIGINAL" and h.composition[0]["amendment_type"] is None
    # 원본 표지의 비공개 처리 표시는 '추가 보유를 반영했다'는 문구로 바뀐다
    assert h.confidential_omitted is True
    assert any("추가 보유 공시 1건을 반영" in n for n in h.notes)
    # 합친 뒤에도 종목 단위 금액은 그대로 더해진다
    book = equity_book(h.positions)
    assert sum(a.value_usd for a in book.values()) == pytest.approx(h.value_parsed_usd)


def test_as_of_before_the_amendment_sees_the_original_only():
    q = quarter(BRK_ORIGINAL, BRK_NEW_HOLDINGS)
    before = get_quarter_holdings(FileClient(), q, date(2025, 8, 13))
    assert len(before.positions) == 110 and before.value_parsed_usd == 258_701_144_516
    assert before.composition_label == "원본" and roles(before) == {BRK_ORIGINAL: "base"}
    assert before.as_of == "2025-08-13"
    # 원본만 보이는 시점의 결과는 원본 공시를 그대로 읽은 것과 같다
    assert before.positions == get_holdings(FileClient(), q["original"]).positions
    on_the_day = get_quarter_holdings(FileClient(), q, "2025-08-14")  # 접수 당일부터 반영(문자열 날짜도 받는다)
    assert len(on_the_day.positions) == 114
    with pytest.raises(ValueError, match="원본 13F-HR이 없음"):
        get_quarter_holdings(FileClient(), q, date(2025, 5, 14))  # 원본 접수 전


def test_unneeded_tables_are_not_requested():
    client = FileClient()
    get_quarter_holdings(client, quarter(AKRE_2021_ORIGINAL, AKRE_2021_RESTATEMENT))
    assert not any("000111252021000012/infotable.xml" in u for u in client.requested)  # 대체된 원본의 표는 받지 않는다


# ------------------------------------------------------------------ 실제 공시: 전체 재작성(RESTATEMENT)
def test_restatement_replaces_the_original():
    q = quarter(AKRE_2021_ORIGINAL, AKRE_2021_RESTATEMENT)
    h = get_quarter_holdings(FileClient(), q)
    assert h.filing.accession == AKRE_2021_RESTATEMENT
    assert len(h.positions) == 24 and h.value_parsed_usd == 14_686_334_000  # 천 달러 단위 공시 → 달러
    assert h.reconciled is True and h.table_entry_total == 24
    assert h.composition_label == "정정 1건 반영(원본 대체)"
    assert roles(h) == {AKRE_2021_ORIGINAL: "replaced", AKRE_2021_RESTATEMENT: "base"}
    replaced = h.composition[0]
    assert replaced["used"] is False and AKRE_2021_RESTATEMENT in replaced["reason"]
    assert h.composition[1]["amendment_type"] == h.composition[1]["applied_as"] == "RESTATEMENT"
    # 정정 접수(2021-07-09) 전 시점에는 원본 29행
    earlier = get_quarter_holdings(FileClient(), q, date(2021, 6, 30))
    assert earlier.filing.accession == AKRE_2021_ORIGINAL and len(earlier.positions) == 29
    assert earlier.value_parsed_usd == 14_727_301_000


def test_amendment_labelled_new_holdings_that_refiles_the_whole_table_is_not_double_counted():
    # 실제 사례: 원본 20행($12.09bn) 뒤에 'NEW HOLDINGS'로 표시한 정정이 21행(원본 20행 + 1행)을 통째로 다시 냈다.
    # 표시대로 더하면 41행, $24.2bn 이 된다.
    q = quarter(AKRE_2024_ORIGINAL, AKRE_2024_MISLABELLED)
    h = get_quarter_holdings(FileClient(), q)
    assert len(h.positions) == 21 and h.n_securities == 21
    assert h.value_parsed_usd == h.table_value_total_usd == 12_089_164_350
    assert h.reconciled is True
    assert h.filing.accession == AKRE_2024_MISLABELLED
    assert roles(h) == {AKRE_2024_ORIGINAL: "replaced", AKRE_2024_MISLABELLED: "base"}
    base = h.composition[1]
    assert base["amendment_type"] == "NEW HOLDINGS" and base["applied_as"] == "RESTATEMENT"  # 표시와 처리를 둘 다 남긴다
    assert h.composition_label == "정정 1건 반영(원본 대체)"
    assert any("전체 재작성으로 보고" in n for n in h.notes)
    assert portfolio_metrics(h)["equity_value_usd"] == pytest.approx(12_089_164_350)
    before = get_quarter_holdings(FileClient(), q, date(2024, 5, 22))
    assert len(before.positions) == 20 and before.value_parsed_usd == 12_087_745_994


# ------------------------------------------------------------------ 규칙(가상 공시)
def f13(acc, form, accepted, period="2026-03-31", filing_date=None):
    return Filing13F(cik=1, form=form, accession=acc, filing_date=filing_date or accepted, period=period,
                     accepted=f"{accepted}T21:00:00.000Z")


def pos(cusip, value, shares, put_call=""):
    return Position(issuer=f"ISSUER {cusip}", title_class="COM", cusip=cusip, value_usd=value, shares=shares,
                    share_type="SH", put_call=put_call, discretion="SOLE")


class Book:
    """가상의 공시 묶음: 접수번호 → (행, 정정 유형)."""

    def __init__(self, **tables):
        self.tables = tables
        self.loaded: list[str] = []

    def cover(self, f):
        rows, kind = self.tables[f.accession]
        if kind == "NO COVER":
            return None
        return CoverPage(is_amendment=f.is_amendment, amendment_type=kind, table_entry_total=len(rows),
                         table_value_total=sum(p.value_usd for p in rows), accession=f.accession)

    def holdings(self, f):
        self.loaded.append(f.accession)
        return build_holdings(f, list(self.tables[f.accession][0]), f"mem://{f.accession}", "t", self.cover(f))

    def quarter_holdings(self, filings, as_of=None):
        info = next(iter(select_quarter_filings(filings).values()))
        return compose_quarter_holdings(info, as_of, self.holdings, self.cover)


BASE_ROWS = [pos("AAA", 1_000_000, 10_000), pos("BBB", 2_000_000, 20_000), pos("CCC", 500_000, 5_000)]
ORIG = f13("o-1", "13F-HR", "2026-05-14")


def test_new_holdings_filed_after_a_restatement_are_added():
    book = Book(**{"o-1": (BASE_ROWS, ""), "a-1": ([pos("AAA", 1_100_000, 11_000), *BASE_ROWS[1:]], "RESTATEMENT"),
                   "a-2": ([pos("EEE", 400_000, 4_000)], "NEW HOLDINGS")})
    h = book.quarter_holdings([ORIG, f13("a-1", "13F-HR/A", "2026-06-01"), f13("a-2", "13F-HR/A", "2026-07-10")])
    assert [p.cusip for p in h.positions] == ["AAA", "BBB", "CCC", "EEE"]
    assert h.value_parsed_usd == 4_000_000 and h.reconciled is True
    assert roles(h) == {"o-1": "replaced", "a-1": "base", "a-2": "added"}
    assert h.composition_label == "정정 2건 반영(원본 대체)"
    assert [c["accession"] for c in h.composition] == ["o-1", "a-1", "a-2"]  # 접수 순서


def test_new_holdings_filed_before_a_restatement_are_superseded():
    # 전체 재작성은 그 이전에 낸 공시를 모두 대체한다(FAQ 58: 'your amended filing will supersede')
    restated = [*BASE_ROWS, pos("EEE", 400_000, 4_000)]
    book = Book(**{"o-1": (BASE_ROWS, ""), "a-1": ([pos("EEE", 400_000, 4_000)], "NEW HOLDINGS"),
                   "a-2": (restated, "RESTATEMENT")})
    filings = [ORIG, f13("a-1", "13F-HR/A", "2026-06-01"), f13("a-2", "13F-HR/A", "2026-07-10")]
    h = book.quarter_holdings(filings)
    assert roles(h) == {"o-1": "replaced", "a-1": "replaced", "a-2": "base"}
    assert h.value_parsed_usd == 3_900_000  # EEE 를 두 번 세지 않는다
    assert book.loaded == ["a-2"]
    # 재작성 접수 전 시점에는 원본 + 추가 보유
    mid = book.quarter_holdings(filings, date(2026, 6, 15))
    assert roles(mid) == {"o-1": "base", "a-1": "added"} and mid.value_parsed_usd == 3_900_000


def test_latest_of_several_restatements_wins():
    book = Book(**{"o-1": (BASE_ROWS, ""), "a-1": (BASE_ROWS[:2], "RESTATEMENT"),
                   "a-2": (BASE_ROWS[1:], "RESTATEMENT")})
    h = book.quarter_holdings([f13("a-2", "13F-HR/A", "2026-07-10"), ORIG, f13("a-1", "13F-HR/A", "2026-06-01")])
    assert h.filing.accession == "a-2" and [p.cusip for p in h.positions] == ["BBB", "CCC"]
    assert roles(h) == {"o-1": "replaced", "a-1": "replaced", "a-2": "base"}


def test_same_security_from_original_and_amendment_aggregates():
    book = Book(**{"o-1": (BASE_ROWS, ""), "a-1": ([pos("AAA", 300_000, 3_000), pos("AAA", 50_000, 500, "Put")],
                                                  "NEW HOLDINGS")})
    h = book.quarter_holdings([ORIG, f13("a-1", "13F-HR/A", "2026-06-01")])
    assert len(h.positions) == 5 and h.n_securities == 4
    agg = {(p.cusip, p.put_call): p for p in h.aggregated()}
    assert (agg[("AAA", "")].value_usd, agg[("AAA", "")].shares) == (1_300_000, 13_000)
    assert agg[("AAA", "Put")].value_usd == 50_000  # 옵션은 현물과 합치지 않는다
    assert equity_book(h.positions)["AAA"].shares == 13_000


def test_amendment_of_unknown_type_is_not_applied_but_recorded():
    book = Book(**{"o-1": (BASE_ROWS, ""), "a-1": ([pos("EEE", 400_000, 4_000)], "NO COVER")})
    h = book.quarter_holdings([ORIG, f13("a-1", "13F-HR/A", "2026-06-01")])
    assert h.positions == BASE_ROWS
    assert roles(h) == {"o-1": "base", "a-1": "skipped"}
    assert h.composition[1]["used"] is False and h.composition[1]["amendment_type"] is None
    assert h.composition_label == "원본, 정정 1건 미반영"
    assert any("a-1" in n and "반영하지 않음" in n for n in h.notes)
    assert book.loaded == ["o-1"]


def test_restatement_much_smaller_than_the_original_is_flagged():
    many = [pos(f"C{i:02d}", 1_000_000, 10_000) for i in range(10)]
    book = Book(**{"o-1": (many, ""), "a-1": (many[:2], "RESTATEMENT")})
    h = book.quarter_holdings([ORIG, f13("a-1", "13F-HR/A", "2026-06-01")])
    assert len(h.positions) == 2  # 표시대로 대체하되
    assert any("절반에 못 미침" in n for n in h.notes)  # 일부만 담은 정정일 수 있다고 알린다


def test_amendment_filed_after_the_unit_switch_for_an_older_quarter():
    # 원본은 2022-11-14 제출(천 달러), 추가 보유 정정은 2023-02-01 제출(달러). 단위는 각 공시의 제출일로 정한다.
    from test_edgar_reconcile import table

    from diligent.edgar import holdings_from_xml

    orig = f13("o-1", "13F-HR", "2022-11-14", period="2022-09-30")
    amend = f13("a-1", "13F-HR/A", "2023-02-01", period="2022-09-30")
    xml = {"o-1": table("AAA|<value>1000</value>|<sshPrnamt>10000</sshPrnamt>"),
           "a-1": table("EEE|<value>400000</value>|<sshPrnamt>4000</sshPrnamt>")}
    covers = {"o-1": CoverPage(table_entry_total=1, table_value_total=1000),
              "a-1": CoverPage(is_amendment=True, amendment_type="NEW HOLDINGS", table_entry_total=1,
                               table_value_total=400_000, schema_version="X0202")}
    h = compose_quarter_holdings(
        {"original": orig, "amendments": [amend], "notice": None}, None,
        lambda f: holdings_from_xml(f, xml[f.accession], "x", "t", covers[f.accession]), lambda f: covers[f.accession])
    assert [(p.cusip, p.value_usd) for p in h.positions] == [("AAA", 1_000_000), ("EEE", 400_000)]
    assert h.value_parsed_usd == h.table_value_total_usd == 1_400_000 and h.reconciled is True


def test_quarter_without_a_base_filing_raises():
    notice = Filing13F(1, "13F-NT", "n-1", "2026-05-14", "2026-03-31")
    with pytest.raises(ValueError, match="13F-NT"):
        compose_quarter_holdings({"original": None, "amendments": [], "notice": notice}, None, lambda f: None)


def test_composition_label_wording():
    def c(form, role):
        return {"form": form, "role": role, "used": role in ("base", "added")}

    assert composition_label([]) == ""
    assert composition_label([c("13F-HR", "base")]) == "원본"
    assert composition_label([c("13F-HR", "base"), c("13F-HR/A", "added")]) == "원본 + 정정 1건 반영"
    assert composition_label([c("13F-HR", "base"), c("13F-HR/A", "added"), c("13F-HR/A", "added")]) == "원본 + 정정 2건 반영"
    assert composition_label([c("13F-HR", "replaced"), c("13F-HR/A", "base")]) == "정정 1건 반영(원본 대체)"


# ------------------------------------------------------------------ 데이터 소스
def test_existing_grouping_function_is_unchanged():
    q = quarter(BRK_ORIGINAL, BRK_NEW_HOLDINGS)
    assert set(q) == {"original", "amendments", "notice"}
    assert q["original"].accession == BRK_ORIGINAL and [f.accession for f in q["amendments"]] == [BRK_NEW_HOLDINGS]


def test_sec_source_exposes_the_amended_view():
    src = SecSource(client=FileClient())
    h = src.get_quarter_holdings(quarter(BRK_ORIGINAL, BRK_NEW_HOLDINGS), date(2026, 11, 11))
    assert len(h.positions) == 114 and h.as_of == "2026-11-11"
    assert len(src.get_holdings(quarter(BRK_ORIGINAL)["original"]).positions) == 110  # 기존 호출은 그대로


def test_fixture_without_cover_pages_degrades_gracefully():
    src = FixtureSource(FX / "dev_manager")
    quarters = select_quarter_filings(src.list_13f_filings(9990001))
    info = quarters["2026-03-31"]  # 원본 + 표지 없는 정정 1건
    assert src.get_cover_page(info["original"]) is None
    h = src.get_quarter_holdings(info)
    assert h.filing == info["original"]
    assert h.positions == src.get_holdings(info["original"]).positions and len(h.positions) == 45
    assert h.reconciled is None and h.cover is None and h.rows_parsed == 45
    assert h.composition_label == "원본, 정정 1건 미반영"
    assert roles(h) == {info["original"].accession: "base", info["amendments"][0].accession: "skipped"}
    plain = src.get_quarter_holdings(quarters["2026-06-30"])
    assert plain.notes == [] and plain.composition_label == "원본"


def test_fixture_with_cover_pages_applies_both_amendment_types():
    src = FixtureSource(FX / "amend_manager")
    quarters = select_quarter_filings(src.list_13f_filings(9990003))
    info = quarters["2026-03-31"]
    orig, restated, added, unknown = "0009990003-26-000002", "0009990003-26-000003", "0009990003-26-000004", \
        "0009990003-26-000005"

    first = src.get_quarter_holdings(info, date(2026, 5, 20))  # 원본만 보이는 시점
    assert first.composition_label == "원본" and first.reconciled is True
    assert len(first.positions) == 3 and [p.cusip for p in first.excluded_rows] == ["FXD000107"]  # 주식 수 0인 행
    assert (first.rows_parsed, first.table_entry_total, first.value_parsed_usd) == (4, 4, 3_750_000)
    assert first.confidential_omitted is True

    second = src.get_quarter_holdings(info, date(2026, 6, 15))  # 전체 재작성까지
    assert second.filing.accession == restated and second.composition_label == "정정 1건 반영(원본 대체)"
    assert second.value_parsed_usd == 3_600_000 and second.excluded_rows == []

    latest = src.get_quarter_holdings(info)  # 추가 보유까지, 표지 없는 정정은 반영하지 않음
    assert roles(latest) == {orig: "replaced", restated: "base", added: "added", unknown: "skipped"}
    assert latest.composition_label == "정정 2건 반영(원본 대체), 정정 1건 미반영"
    assert len(latest.positions) == 5 and latest.n_securities == 5
    assert latest.value_parsed_usd == latest.table_value_total_usd == 4_300_000 and latest.reconciled is True
    assert latest.as_of is None and second.as_of == "2026-06-15"

    no_cover = src.get_quarter_holdings(quarters["2025-12-31"])
    assert no_cover.reconciled is None and no_cover.reconcile_note == "표지 합계가 없어 대조하지 못함"


def test_data_source_default_implementation_needs_only_get_holdings():
    class Minimal(DataSource):
        name, synthetic = "minimal", True

        def get_holdings(self, filing):
            return Holdings(filing=filing, positions=list(BASE_ROWS), source_url="x", fetched_at="t")

    h = Minimal().get_quarter_holdings({"original": ORIG, "amendments": [f13("a-1", "13F-HR/A", "2026-06-01")]})
    assert h.positions == BASE_ROWS and h.composition_label == "원본, 정정 1건 미반영"
    assert Minimal().get_cover_page(ORIG) is None
