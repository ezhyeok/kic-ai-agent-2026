"""13F 금액 단위 판단(edgar.check_value_unit): 2023년 이후에도 천 달러로 적은 공시를 찾아 고쳐 읽고, 정상 공시는 건드리지 않는다.

기준값은 SEC 13F 자료 전체(2026년 6~8월 제출 9,900건, 2022년 10~12월 제출 7,206건)로 정했다(edgar.py 머리의 UNIT_* 설명).
여기서는 합성 보유내역 표로 규칙과 안전장치를 확인하고, 이 서버의 SEC 캐시가 있으면 시연 운용사 6곳의 합계가 그대로인지 본다.
"""

from pathlib import Path

import pytest
from test_edgar_support import BAUPOST_THOUSANDS, BRK_ORIGINAL, SEC_FX, FileClient, filing

from diligent import edgar, search
from diligent.analytics import compare, value_unit_text
from diligent.edgar import CoverPage, Filing13F, holdings_from_xml
from diligent.sec_client import Fetched, SecAccessError, SecClient
from diligent.sources import FixtureSource

NS = "http://www.sec.gov/edgar/document/thirteenf/informationtable"
FX = Path(__file__).parent / "fixtures"
CACHE = Path(__file__).resolve().parents[1] / "data" / "cache"

# 실제 주가처럼 퍼진 보통주 6종목: (종목코드, 주가, 주식 수). 달러 합계 6,490,000 = 천 달러 6,490
BOOK = [("AAA000001", 25.0, 40_000), ("BBB000002", 48.0, 10_000), ("CCC000003", 90.0, 12_000),
        ("DDD000004", 150.0, 8_000), ("EEE000005", 310.0, 3_000), ("FFF000006", 72.0, 25_000)]


def xml(rows) -> str:
    """(종목코드, 적힌 금액, 주식 수[, 증권 종류]) 행들 → Information Table XML."""
    body = "".join(
        f"<infoTable><nameOfIssuer>{r[0]} CO</nameOfIssuer><titleOfClass>{r[3] if len(r) > 3 else 'COM'}</titleOfClass>"
        f"<cusip>{r[0]}</cusip><value>{r[1]}</value><shrsOrPrnAmt><sshPrnamt>{r[2]}</sshPrnamt>"
        "<sshPrnamtType>SH</sshPrnamtType></shrsOrPrnAmt><investmentDiscretion>SOLE</investmentDiscretion></infoTable>"
        for r in rows)
    return f'<informationTable xmlns="{NS}">{body}</informationTable>'


def in_dollars(book=BOOK, scale=1.0):
    return [(c, round(p * scale * s), s) for c, p, s in book]


def in_thousands(book=BOOK, scale=1.0):
    return [(c, round(p * scale * s / 1000), s) for c, p, s in book]


def f13(filing_date="2026-05-14", period="2026-03-31", accession="0000000009-26-000001"):
    return Filing13F(cik=9, form="13F-HR", accession=accession, filing_date=filing_date, period=period)


def cover(total, rows=6):
    return CoverPage(table_entry_total=rows, table_value_total=total)


# ------------------------------------------------------------------ 천 달러 공시는 고쳐 읽고, 달러 공시는 그대로
def test_thousands_table_after_2023_is_rescaled_together_with_its_cover():
    h = holdings_from_xml(f13(), xml(in_thousands()), "x", "t", cover(6_490))
    u = h.value_unit_check
    assert (u["assumed"], u["implied"], u["value_unit"], u["applied"]) == ("USD", "USD_THOUSANDS", "thousands_detected", True)
    assert (u["multiplier"], u["cover_multiplier"], u["priceable_rows"]) == (1000.0, 1000.0, 6)
    assert u["median_price_before"] == pytest.approx(0.081) and u["median_price_after"] == pytest.approx(81.0)
    assert h.value_parsed_usd == h.table_value_total_usd == 6_490_000 and h.reconciled is True
    assert [p.value_usd for p in h.positions] == [v for _, v, _ in in_dollars()]
    note = "이 공시는 금액을 천 달러 단위로 적은 것으로 보여 1,000배로 환산했다(주당 가격 중앙값 0.081달러 → 81달러, 보통주 6종목 기준)"
    assert u["note"] == note and h.notes == [note] and value_unit_text(u) == note


def test_same_book_written_in_dollars_is_left_alone():
    h = holdings_from_xml(f13(), xml(in_dollars()), "x", "t", cover(6_490_000))
    u = h.value_unit_check
    assert (u["implied"], u["value_unit"], u["applied"], u["factor"], u["note"]) == ("USD", "dollars", False, 1.0, "")
    assert h.value_parsed_usd == 6_490_000 and h.reconciled is True and h.notes == []
    assert value_unit_text(u) == "금액 단위 달러(제출일 기준으로 읽음), 주당 금액 점검과 일치"


def test_cover_written_in_dollars_while_the_table_is_in_thousands():
    h = holdings_from_xml(f13(), xml(in_thousands()), "x", "t", cover(6_490_000))
    u = h.value_unit_check
    assert (u["applied"], u["multiplier"], u["cover_multiplier"]) == (True, 1000.0, 1.0)
    assert h.value_parsed_usd == h.table_value_total_usd == 6_490_000 and h.reconciled is True
    assert u["note"].endswith("표지 합계는 달러 단위로 적혀 있어 그 단위로 대조했다")


def test_cover_that_fits_neither_unit_blocks_the_rescale():
    # 금액과 주식 수 칸을 뒤바꿔 적은 공시: 주당 금액은 1 미만이지만 표지(실제 달러 합계)가 어느 단위로도 맞지 않는다
    swapped = [(c, s, round(p * s)) for c, p, s in BOOK]
    h = holdings_from_xml(f13(), xml(swapped), "x", "t", cover(6_490_000))
    u = h.value_unit_check
    assert (u["implied"], u["applied"], u["suspect"], u["multiplier"]) == ("USD_THOUSANDS", False, True, 1.0)
    assert h.value_parsed_usd == sum(s for _, _, s in BOOK)  # 적힌 숫자 그대로
    assert "다를 수 있음" in value_unit_text(u)  # 화면에서는 '확인할 점'으로 보인다


def test_rescale_without_a_cover_relies_on_prices_alone():
    h = holdings_from_xml(f13(), xml(in_thousands()), "x", "t", None)
    assert h.value_unit_check["applied"] is True and h.value_parsed_usd == 6_490_000 and h.reconciled is None


# ------------------------------------------------------------------ 안전장치: 정상 달러 공시를 뒤집지 않는다
def test_titles_that_are_not_common_stock():
    skip = ["*W EXP 02/25/202", "WARRANT", "WTS", "RIGHT 99/99/9999", "RT", "UNIT 99/99/9999", "NOTE 0.500% 6/0",
            "DBCV 1.000%12/1", "CORPORATE BONDS"]
    keep = ["COM", "CL A", "COM NEW", "SHS", "ORD SHS", "SPONSORED ADR", "COMMON STOCK", "CAP STK CL A"]
    assert all(edgar._NOT_COMMON.search(t) for t in skip)
    assert not any(edgar._NOT_COMMON.search(t) for t in keep)


def test_spac_style_dollar_filer_with_warrants_and_rights_is_left_alone():
    # 보통주 2종목 + 워런트·권리 20종목(주당 0.1~0.5달러). 워런트를 세면 중앙값이 1 미만이 되지만 보통주가 아니라 빼고 본다
    rows = in_dollars(BOOK[:2]) + [(f"W{i:08d}", 10_000 + 1_000 * i, 50_000, "*W EXP 01/01/203") for i in range(10)]
    rows += [(f"R{i:08d}", 5_000, 50_000, "RIGHT 99/99/9999") for i in range(10)]
    h = holdings_from_xml(f13(), xml(rows), "x", "t", None)
    assert (h.value_unit_check["priceable_rows"], h.value_unit_check["applied"]) == (2, False)
    assert h.value_parsed_usd == sum(v for _, v, *_ in rows)


def test_bonds_reported_as_shares_near_par_do_not_count():
    # 채권을 액면(주식 수 칸) 기준으로 적은 행은 주당 0.98 → 보통주가 아니라 뺀다(빼지 않으면 중앙값이 1 미만)
    rows = in_dollars() + [(f"N{i:08d}", 980_000, 1_000_000, "NOTE 2.500% 6/1") for i in range(8)]
    u = holdings_from_xml(f13(), xml(rows), "x", "t", None).value_unit_check
    assert (u["priceable_rows"], u["implied"], u["applied"]) == (6, "USD", False)


def test_mixed_unit_table_is_not_rescaled():
    # 7종목은 천 달러, 3종목은 달러로 적힌 공시: 한 배수로 고칠 수 없어 판단을 보류한다
    book = BOOK + [("GGG000007", 60.0, 9_000), ("HHH000008", 33.0, 30_000), ("III000009", 120.0, 4_000),
                   ("JJJ000010", 210.0, 2_000)]
    rows = in_thousands(book[:7]) + in_dollars(book[7:])
    u = holdings_from_xml(f13(), xml(rows), "x", "t", None).value_unit_check
    assert (u["implied"], u["applied"], u["suspect"]) == ("AMBIGUOUS", False, False)


def test_penny_heavy_dollar_filer_with_real_stocks_is_not_rescaled():
    # 실제 사례(2026년 2분기, 종목 41개 가운데 32개가 주당 1달러 미만인 달러 공시)와 같은 모양
    rows = [(f"P{i:08d}", 2_000 + 500 * i, 50_000) for i in range(32)] + in_dollars() + in_dollars(
        [("KKK000011", 169.75, 8), ("LLL000012", 37.3, 7_443), ("MMM000013", 118.5, 11_605)])
    u = holdings_from_xml(f13(), xml(rows), "x", "t", None).value_unit_check
    assert u["median_price_as_filed"] < 1 and (u["implied"], u["applied"]) == ("AMBIGUOUS", False)


def test_few_holdings_are_not_judged():
    h = holdings_from_xml(f13(), xml(in_thousands(BOOK[:4])), "x", "t", None)
    assert (h.value_unit_check["implied"], h.value_unit_check["applied"]) == (None, False)
    assert h.value_parsed_usd == sum(v for _, v, _ in in_thousands(BOOK[:4]))


def test_one_berkshire_class_a_row_does_not_block_a_small_thousands_filing():
    rows = in_thousands(BOOK[:5]) + [("084670108", 74_885, 100)]  # 주당 748,850달러 → 천 달러로 적으면 748.85
    assert holdings_from_xml(f13(), xml(rows), "x", "t", None).value_unit_check["applied"] is True


def test_fixture_sources_written_in_dollars_are_untouched():
    for root in ("dev_manager", "amend_manager"):
        src = FixtureSource(FX / root)
        for f in (Filing13F(**x) for x in src.m["filings"]):
            try:
                u = src.get_holdings(f).value_unit_check
            except edgar.NoInfoTableError:
                continue
            assert u["applied"] is False and u["value_unit"] == "dollars", (root, f.accession)


# ------------------------------------------------------------------ 2023년 이전 공시(제출일 규칙: 천 달러)
def test_pre_2023_thousands_filing_is_scaled_once():
    h = holdings_from_xml(f13("2022-11-14", "2022-09-30"), xml(in_thousands()), "x", "t", cover(6_490))
    u = h.value_unit_check
    assert (u["assumed"], u["implied"], u["value_unit"], u["applied"], u["note"]) == (
        "USD_THOUSANDS", "USD_THOUSANDS", "thousands", False, "")
    assert h.value_parsed_usd == h.table_value_total_usd == 6_490_000 and h.reconciled is True


def test_filer_that_kept_writing_thousands_across_the_switch_shows_no_fake_drop():
    # 2022-09-30 분기(2022년 제출, 규칙상 천 달러)와 2022-12-31 분기(2023년 제출인데 여전히 천 달러). 주가만 5% 올랐다
    old = holdings_from_xml(f13("2022-11-14", "2022-09-30"), xml(in_thousands()), "x", "t", cover(6_490))
    new = holdings_from_xml(f13("2023-02-14", "2022-12-31", "0000000009-23-000001"), xml(in_thousands(scale=1.05)), "x",
                            "t", None)
    assert new.value_unit_check["value_unit"] == "thousands_detected"
    c = compare(old, new)
    assert c["equity_value_change_pct"] == pytest.approx(0.05, abs=0.002)  # 고치기 전에는 −99.9%
    assert c["trade_effect_total_usd"] == pytest.approx(0, abs=1) and c["split_suspects"] == []
    assert c["identity_residual_usd"] == pytest.approx(0, abs=1e-6)


# ------------------------------------------------------------------ 운용사 검색 후보의 13F 보고액(표지 합계)
def test_cover_total_follows_the_unit_judged_from_the_table():
    assert edgar.cover_total_usd(FileClient(), filing(BAUPOST_THOUSANDS)) == 5_415_853_000
    assert edgar.cover_total_usd(FileClient(), filing(BRK_ORIGINAL)) == 258_701_144_516


class CoverOnlyClient(FileClient):
    cache_dir = "cover-only"  # cover_total_usd 가 공시마다 기억하는 값과 섞이지 않게

    def get(self, url, *, refresh=False):
        if not url.endswith(edgar.PRIMARY_DOC):
            raise SecAccessError(f"캐시에 없음: {url}")
        return super().get(url, refresh=refresh)


def test_cover_total_falls_back_to_the_filing_date_rule_without_the_table():
    assert edgar.cover_total_usd(CoverOnlyClient(), filing(BAUPOST_THOUSANDS)) == 5_415_853


def test_manager_search_shows_the_rescaled_13f_total(tmp_path):
    client = SecClient(cache_dir=tmp_path, offline=True)
    base = "https://www.sec.gov/Archives/edgar/data/1061768/000106176826000010/"
    for name in ("index.json", "primary_doc.xml", "BGLLCQ22026.xml"):
        text = (SEC_FX / "1061768/000106176826000010" / name).read_text(encoding="utf-8")
        client._write_cache(Fetched(url=base + name, fetched_at="2026-11-12T00:00:00+00:00", text=text, from_cache=False))
    src = search.SecSearchSource(client)
    assert src.cover_total(1061768, BAUPOST_THOUSANDS, "2026-08-13") == 5_415_853_000


# ------------------------------------------------------------------ 이 서버의 SEC 캐시(있을 때만)
# 시연 운용사 6곳: 최근 13F 원본과 고치기 전 코드로 읽은 합계(달러). 접수번호의 원문은 바뀌지 않는다.
DEMO_TOTALS = {
    883965: ("0001821268-26-000133", 1_444_222_377),  # Weitz
    1034524: ("0001172661-26-003035", 11_610_786_601),  # Polen
    860643: ("0000860643-26-000005", 8_925_889_600),  # Gardner Russo & Quinn
    1036325: ("0001036325-26-000041", 23_151_870_725),  # Davis Selected Advisers
    200217: ("0001193125-26-349535", 191_008_088_994),  # Dodge & Cox
    1112520: ("0001112520-26-000014", 5_122_536_308),  # Akre
}


def _cached_filings(cik: int):
    if not CACHE.is_dir():
        pytest.skip("SEC 캐시(data/cache)가 없음")
    client = SecClient(cache_dir=CACHE, offline=True)
    try:
        return client, edgar.list_13f_filings(client, cik)
    except SecAccessError:
        pytest.skip(f"SEC 캐시에 CIK {cik} 공시 목록이 없음")


@pytest.mark.parametrize("cik", sorted(DEMO_TOTALS))
def test_demo_managers_are_not_rescaled(cik):
    client, filings = _cached_filings(cik)
    acc, total = DEMO_TOTALS[cik]
    seen = []
    for f in filings:
        if f.form not in ("13F-HR", "13F-HR/A"):
            continue
        try:
            h = edgar.get_holdings(client, f)
        except (SecAccessError, edgar.NoInfoTableError):
            continue
        u = h.value_unit_check
        assert (u["applied"], u["suspect"], u["factor"]) == (False, False, 1.0), f.accession
        if f.accession == acc:
            assert h.value_parsed_usd == total
        seen.append(f.accession)
    if not seen:
        pytest.skip(f"SEC 캐시에 CIK {cik} 보유내역이 없음")


def test_duquesne_cached_filing_reads_in_billions():
    client, filings = _cached_filings(1536411)
    f = next((x for x in filings if x.accession == "0001536411-26-000006"), None)
    try:
        h = edgar.get_holdings(client, f) if f else pytest.skip("SEC 캐시에 2026-06-30 분기 공시가 없음")
    except SecAccessError:
        pytest.skip("SEC 캐시에 2026-06-30 분기 보유내역이 없음")
    u = h.value_unit_check
    assert (u["value_unit"], u["priceable_rows"]) == ("thousands_detected", 86)
    assert u["median_price_before"] == pytest.approx(0.0884, abs=1e-4)
    assert h.value_parsed_usd == 5_210_856_000 and h.reconciled is True  # 고치기 전에는 5,210,856달러('521만 달러')
    assert edgar.cover_total_usd(client, f) == 5_210_860_000
