from pathlib import Path

import pytest

from diligent.analytics import check_mandate, compare, portfolio_metrics, position_detail, screen_flags
from diligent.edgar import Filing13F, Holdings, parse_info_table, select_quarter_filings

FX = Path(__file__).parent / "fixtures"


def holdings(name, period, filing_date):
    f = Filing13F(cik=1, form="13F-HR", accession=f"0000000001-26-{period[5:7]}0000",
                  filing_date=filing_date, period=period)
    xml = (FX / name).read_text()
    return Holdings(filing=f, positions=parse_info_table(xml, filing_date), source_url="x", fetched_at="t")


@pytest.fixture
def q1():
    return holdings("infotable_q1.xml", "2026-03-31", "2026-05-14")


@pytest.fixture
def q2():
    return holdings("infotable_q2.xml", "2026-06-30", "2026-08-13")


def test_parse_handles_prefixed_and_default_namespace(q1, q2):
    assert len(q1.positions) == 4 and len(q2.positions) == 4
    assert q2.positions[0].cusip == "000000AA1"  # 소문자 CUSIP 정규화
    assert q2.positions[3].put_call == "Call"


def test_pre_2023_values_are_in_thousands():
    xml = (FX / "infotable_q1.xml").read_text()
    assert parse_info_table(xml, "2022-11-14")[0].value_usd == 1000000 * 1000


def test_metrics_aggregate_rows_and_exclude_options(q1, q2):
    m1 = portfolio_metrics(q1)
    assert m1["n_equity_positions"] == 3
    assert m1["equity_value_usd"] == 5_000_000  # ALPHA 1.0M+0.5M 합산
    m2 = portfolio_metrics(q2)
    assert m2["equity_value_usd"] == 5_400_000  # 옵션 0.3M 제외
    assert m2["option_rows"] == 1
    assert m2["option_value_share"] == pytest.approx(0.3 / 5.7)


def test_price_trade_decomposition_identity(q1, q2):
    c = compare(q1, q2)
    assert c["identity_residual_usd"] == pytest.approx(0, abs=1e-6)
    alpha = position_detail(c, "ALPHA")
    # 15,000주 @100 → 20,000주 @120: 주가효과 15,000×20=300k, 매매효과 5,000×120=600k
    assert alpha["price_effect_usd"] == pytest.approx(300_000)
    assert alpha["trade_effect_usd"] == pytest.approx(600_000)
    assert c["exited_positions"][0]["issuer"] == "GAMMA LTD"
    assert c["new_positions"][0]["issuer"] == "DELTA CO"


def test_split_is_detected_not_treated_as_buy(q1, q2):
    c = compare(q1, q2)
    beta = position_detail(c, "000000BB2")
    # 20,000주 @100 → 40,000주 @52.5 : 2:1 분할 의심
    assert beta["split_ratio_guess"] == 2
    assert [r["issuer"] for r in c["split_suspects"]] == ["BETA INC"]


def test_mandate_and_flags(q1, q2):
    c = compare(q1, q2)
    breaches = check_mandate(c["metrics_new"], c["turnover_estimate"],
                             {"max_position_weight": 0.30, "allow_options": False, "min_positions": 5})
    assert {b["rule"] for b in breaches} == {"max_position_weight", "allow_options", "min_positions"}
    codes_plain = [f["code"] for f in screen_flags(c)]
    assert "OPTIONS_USAGE" in codes_plain and "LARGE_EXIT" in codes_plain
    flags = screen_flags(c, mandate={"allow_options": False})
    codes = [f["code"] for f in flags]
    # 같은 사실(옵션 보유)은 가이드라인 위반 신호 하나로 합친다
    assert "OPTIONS_USAGE" not in codes and "MANDATE_BREACH" in codes and "LARGE_EXIT" in codes
    breach = next(f for f in flags if f["code"] == "MANDATE_BREACH")
    assert breach["facts"]["merged_from"] == "OPTIONS_USAGE"
    assert all(f["id"].startswith("F") for f in flags)


def test_select_quarter_filings_groups_amendments():
    fs = [
        Filing13F(1, "13F-HR/A", "a-3", "2026-09-01", "2026-06-30"),
        Filing13F(1, "13F-HR", "a-2", "2026-08-13", "2026-06-30"),
        Filing13F(1, "13F-HR", "a-1", "2026-05-14", "2026-03-31"),
    ]
    q = select_quarter_filings(fs)
    assert list(q) == ["2026-06-30", "2026-03-31"]
    assert q["2026-06-30"]["original"].accession == "a-2"
    assert [f.accession for f in q["2026-06-30"]["amendments"]] == ["a-3"]


def test_split_adjusted_decomposition_is_not_a_buy(q1, q2):
    c = compare(q1, q2)
    beta = position_detail(c, "BETA INC")
    # 분할 보정: 20,000주@100 → 40,000주@50 기준, 실제 주식 수 변화 0 → 매매효과 0, 가치 변화는 전부 주가효과
    assert beta["split_adjusted"] is True
    assert beta["trade_effect_usd"] == pytest.approx(0)
    assert beta["price_effect_usd"] == pytest.approx(2_100_000 - 2_000_000)
    assert c["identity_residual_usd"] == pytest.approx(0, abs=1e-6)


def test_split_guess_snaps_to_standard_ratio_when_shares_also_traded():
    from diligent.analytics import _split_guess

    # 실제 사례 형태: 25:1 분할과 함께 약 2.4% 추가 매수 → 주식 수 비율 25.6
    assert _split_guess(997_498, 25_536_950, 4210.32, 178.24) == 25
    assert _split_guess(1_000, 2_000, 100.0, 51.0) == 2
    # 같은 CUSIP의 '주식 수 감소 × 가격 상승'은 병합으로 보지 않는다(매도 + 주가 급등)
    assert _split_guess(1_455_291, 548_831, 44.13, 139.63) is None
    assert _split_guess(1_000, 1_500, 100.0, 70.0) is None
