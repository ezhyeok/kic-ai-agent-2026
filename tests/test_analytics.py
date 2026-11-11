import re
from pathlib import Path

import pytest

from diligent.analytics import (breach_title, check_mandate, check_wording, compare, criterion_text, fmt_pct,
                                metric_text, portfolio_metrics, position_detail, screen_flags)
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
    assert q2.positions[0].cusip == "000AAA104"  # 소문자 CUSIP 정규화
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
    beta = position_detail(c, "000BBB109")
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
    # 실데이터 회귀: O'Reilly 15:1 분할과 같은 분기에 약 27% 매도(Akre 2025-03-31 → 2025-06-30)
    sa, sb, va, vb = 863_910, 9_410_714, 1_237_620_188, 848_187_653
    assert _split_guess(sa, sb, va / sa, vb / sb) == 15
    # 주가가 반 토막 나면서 주식 수를 두 배로 늘린 것과 2:1 분할은 13F만으로 구분할 수 없다 → 둘 다 1.8배 미만이면 보지 않음
    assert _split_guess(1_000, 1_700, 100.0, 50.0) is None
    # 분할 없이 대량 매수만(가격 비율 ≈ 1)은 분할이 아니다
    assert _split_guess(1_000, 5_000, 100.0, 98.0) is None


def test_flag_titles_are_plain_korean_with_values(q1, q2):
    import re

    flags = screen_flags(compare(q1, q2), mandate={"max_position_weight": 0.30, "allow_options": False, "min_positions": 5})
    titles = [f["title"] for f in flags]
    assert "가이드라인 한도를 넘는 수준(운용사 전체 기준): 단일 발행인 최대 비중 44.4% (한도 30.0%)" in titles
    assert "가이드라인과 다른 포지션(운용사 전체 기준): 옵션 포지션 1건 (가이드라인은 옵션 미사용)" in titles
    assert "가이드라인 하한에 못 미치는 수준(운용사 전체 기준): 보유 종목 수 3개 (하한 5개)" in titles
    assert "대형 전량 매도: GAMMA LTD (직전 비중 30.0%)" in titles
    for t in titles:  # 지표의 내부 이름(영문 키)이 제목에 나오지 않는다
        assert not re.search(r"[a-z]+_[a-z_]+", t), t
        assert "위반" not in t  # 13F는 운용사 전체 기준이라 위탁 계좌의 위반이라고 쓰지 않는다
    # 같은 사실인지 판별하는 key 는 제목 문구가 아니라 규칙·종목으로 만든다
    keys = [f["key"] for f in flags]
    assert len(set(keys)) == len(keys) and "MANDATE_BREACH|allow_options" in keys


def test_breach_title_is_firm_wide_and_never_says_breach_or_rule_names():
    # 소수 첫째 자리에서 한도와 같아 보이는 근소한 차이는 '한도 수준 도달'
    assert breach_title("max_position_weight", 0.20, 0.2001) == (
        "가이드라인 한도 수준 도달(운용사 전체 기준): 단일 발행인 최대 비중 20.0% (한도 20.0%)")
    assert breach_title("max_position_weight", 0.20, 0.234) == (
        "가이드라인 한도를 넘는 수준(운용사 전체 기준): 단일 발행인 최대 비중 23.4% (한도 20.0%)")
    assert breach_title("max_top10_weight", 0.8, 0.853) == (
        "가이드라인 한도를 넘는 수준(운용사 전체 기준): 상위 10종목 비중 85.3% (한도 80.0%)")
    assert breach_title("max_positions", 60, 71) == "가이드라인 상한을 넘는 수준(운용사 전체 기준): 보유 종목 수 71개 (상한 60개)"
    assert breach_title("max_quarterly_turnover", 0.35, 0.412) == (
        "가이드라인 한도를 넘는 수준(운용사 전체 기준): 분기 회전율 41.2% (한도 35.0%)")
    assert breach_title("some_new_rule", 1, 2) == "가이드라인과 다른 수준(운용사 전체 기준)"
    for rule, limit, actual in (("max_position_weight", 0.2, 0.3), ("min_positions", 5, 3), ("allow_options", False, 2),
                                ("some_new_rule", 1, 2)):
        title = breach_title(rule, limit, actual)
        assert "위반" not in title and "운용사 전체 기준" in title and rule not in title


def test_metric_wording():
    assert fmt_pct(-0.1648) == "−16.5%" and fmt_pct(0.45, signed=True) == "+45.0%" and fmt_pct(-0.0001) == "0.0%"
    assert metric_text("net_flow_ratio", -0.1648) == "−16.5%"
    assert metric_text("n_equity_positions", 19.0) == "19개" and metric_text("filing_lag_days", 51) == "51일"
    # 징계·분쟁 공시는 건수가 아니라 해당 여부
    assert metric_text("adv_disclosures", 0) == "해당 없음" and metric_text("adv_disclosures", 1) == "해당 있음"
    assert criterion_text("adv_disclosures", "==", 0) == "해당 없음"
    assert metric_text("sec_registered", 1) == "등록"
    assert metric_text("top10_weight", None) == "측정 불가"
    assert criterion_text("net_flow_ratio", ">=", -0.05) == "−5.0% 이상"
    assert criterion_text("n_equity_positions", "between", 15, 25) == "15~25개"
    assert criterion_text("top10_weight", "between", 0.5, 0.7) == "50.0~70.0%"
    assert criterion_text("qualitative", "none", None) == ""
    assert check_wording("net_flow_ratio", ">=", -0.1648, -0.05) == ("−16.5%", "−5.0% 이상")
    # 소수 첫째 자리에서 기준과 같아 보이는 값은 둘째 자리까지
    assert check_wording("max_position_weight", "<=", 0.2001, 0.20) == ("20.01%", "20.00% 이하")
    assert check_wording("max_position_weight", "<=", 0.20, 0.20) == ("20.0%", "20.0% 이하")


# ---------------------------------------------------------------- 여러 분기: 손으로 계산한 수치
from diligent.analytics import (METRIC_SPECS, holding_age, issuer_book, trailing_turnover,  # noqa: E402
                                window_summary)
from diligent.edgar import CoverPage, Position, build_holdings  # noqa: E402


def P(cusip, shares, price, issuer=None, title="COM", put_call=""):
    return Position(issuer=issuer or f"ISSUER {cusip[:6]}", title_class=title, cusip=cusip, value_usd=shares * price,
                    shares=shares, share_type="SH", put_call=put_call, discretion="SOLE")


def H(period, positions, **kw):
    f = Filing13F(cik=1, form="13F-HR", accession=f"0000000001-{period}", filing_date=period, period=period)
    return Holdings(filing=f, positions=positions, source_url="x", fetched_at="t", **kw)


A, B, C, D = "AAAAAA101", "BBBBBB101", "CCCCCC101", "DDDDDD101"
FIVE = [  # 다섯 분기말. 주가 10 → 12 → 14, 분기마다 손으로 셀 수 있는 매매
    H("2025-06-30", [P(A, 100, 10), P(B, 100, 10)]),  # 2,000
    H("2025-09-30", [P(A, 100, 12), P(B, 50, 10), P(C, 30, 10)]),  # 2,000: B 50주 매도(500), C 신규(300)
    H("2025-12-31", [P(A, 100, 12), P(B, 50, 10), P(C, 30, 10)]),  # 2,000: 매매 없음
    H("2026-03-31", [P(A, 150, 12), P(C, 30, 10)]),  # 2,100: A 50주 매수(600), B 전량 매도(500)
    H("2026-06-30", [P(A, 150, 14), P(C, 10, 10), P(D, 20, 10)]),  # 2,400: C 20주 매도(200), D 신규(200)
]


def chain(hs):
    return [compare(a, b) for a, b in zip(hs, hs[1:])]


def test_trailing_four_quarter_turnover_is_lesser_of_summed_trades_over_average_of_five_values():
    cmps = chain(FIVE)
    assert [(c["buys_usd"], c["sells_usd"]) for c in cmps] == [(300, 500), (0, 0), (600, 500), (200, 200)]
    ttm = trailing_turnover(cmps)
    # 매수 합 1,100, 매도 합 1,200 → 작은 쪽 1,100 ÷ 평균 (2,000+2,000+2,000+2,100+2,400)/5 = 2,100
    assert (ttm["buys_usd"], ttm["sells_usd"], ttm["avg_equity_value_usd"]) == (1100, 1200, 2100)
    assert ttm["turnover"] == pytest.approx(1100 / 2100)
    assert ttm["periods"] == ["2025-06-30", "2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30"]
    # 분기별 '작은 쪽'의 합(300+0+500+200=1,000 기준)은 이보다 작다: Σ min ≤ min Σ
    assert ttm["sum_of_quarterly_turnover"] == pytest.approx(300 / 2000 + 0 + 500 / 2050 + 200 / 2250)
    assert ttm["sum_of_quarterly_turnover"] < ttm["turnover"]
    # 마지막 한 분기 × 4 는 전혀 다른 값이다(참고 수치일 뿐)
    assert cmps[-1]["turnover_estimate"] * 4 == pytest.approx(800 / 2250)
    # 네 분기가 아니거나 이어지지 않으면 잴 수 없다
    assert trailing_turnover(cmps[1:]) is None
    assert trailing_turnover([cmps[0], cmps[1], cmps[1], cmps[3]]) is None
    assert trailing_turnover(chain([FIVE[0], FIVE[2], FIVE[3], FIVE[4]]) + cmps[:1]) is None  # 두 분기를 건너뛴 비교


def test_window_split_of_value_change_into_price_and_trade_effects():
    w = window_summary(chain(FIVE))
    assert (w["equity_value_start_usd"], w["equity_value_end_usd"], w["change_usd"]) == (2000, 2400, 400)
    # 주가 효과: A +200(2025-09-30), A +300(2026-06-30) / 매매 효과: −200, 0, +100, 0
    assert (w["price_effect_usd"], w["trade_effect_usd"]) == (500, -100)
    assert w["identity_residual_usd"] == 0 and w["quarters"] == 4 and w["net_selling_quarters"] == 1
    assert w["price_effect_share"] is None  # 방향이 엇갈리면(보유액은 늘고 순매도) 비중을 내지 않는다
    falling = window_summary(chain([FIVE[4], H("2026-09-30", [P(A, 100, 12), P(C, 10, 10)])]))
    # 2,400 → 1,300: 주가 효과 150×(12−14)=−300, 매매 효과 −50×12 − 200 = −800 → 순매도가 72.7%
    assert (falling["price_effect_usd"], falling["trade_effect_usd"], falling["change_usd"]) == (-300, -800, -1100)
    assert falling["trade_effect_share"] == pytest.approx(800 / 1100)
    assert falling["price_effect_share"] == pytest.approx(300 / 1100)
    assert window_summary([]) is None


def test_holding_age_is_value_weighted_and_counts_issuers():
    age = holding_age(FIVE)
    # 2026-06-30 보유: A 2,100(4개 분기 전부터), C 100(3개 분기), D 200(이번 분기 신규) / 합계 2,400
    assert age["quarter_ends"] == 5 and age["max_measurable_quarters"] == 4
    assert age["value_weighted_quarters"] == pytest.approx((2100 * 4 + 100 * 3) / 2400)
    assert age["held_4q_share"] == pytest.approx(2100 / 2400)
    assert age["held_8q_share"] is None  # 9개 분기말이 있어야 잴 수 있다
    assert age["new_this_quarter_share"] == pytest.approx(200 / 2400)
    assert [(r["issuer_code"], r["quarters_held"], r["whole_window"]) for r in age["positions"]] == [
        ("AAAAAA", 4, True), ("DDDDDD", 0, False), ("CCCCCC", 3, False)]
    # 분기가 끊기면 끊긴 곳까지만 센다
    gap = holding_age([FIVE[0], FIVE[2], FIVE[3], FIVE[4]])
    assert gap["quarter_ends"] == 3 and gap["held_4q_share"] is None
    # 같은 발행인의 종목코드가 바뀌어도(앞 6자리가 같으면) 보유가 이어진다
    moved = holding_age([H("2026-03-31", [P("EEEEEE101", 10, 10)]), H("2026-06-30", [P("EEEEEE200", 10, 10)])])
    assert moved["positions"][0]["quarters_held"] == 1


def test_largest_position_is_measured_per_issuer_across_share_classes():
    # 한 발행인의 두 주식 종류(종목코드 앞 6자리가 같음) + 다른 두 발행인
    pos = [P("FXMEDA101", 120, 10, "FICTIONAL MEDIA CO", "CL A"), P("FXMEDA309", 100, 10, "FICTIONAL MEDIA CO", "CL C"),
           P("FXRAIL109", 150, 10, "FICTIONAL RAIL CO"), P("FXSOFT102", 630, 1, "FICTIONAL SOFT CO")]
    h = H("2026-06-30", pos)
    m = portfolio_metrics(h)
    assert m["equity_value_usd"] == 4330 and m["n_equity_positions"] == 4 and m["n_issuers"] == 3
    assert m["max_position"]["cusip"] == "FXRAIL109"  # 종목 단위 최대(1,500)는 그대로 남는다
    assert m["max_issuer"]["issuer"] == "FICTIONAL MEDIA CO" and m["max_issuer"]["cusips"] == ["FXMEDA101", "FXMEDA309"]
    assert m["max_issuer"]["weight"] == pytest.approx(2200 / 4330)
    assert set(issuer_book(pos)) == {"FXMEDA", "FXRAIL", "FXSOFT"}
    flags = screen_flags(compare(h, h))
    heavy = next(f for f in flags if f["code"] == "SINGLE_NAME_HEAVY")
    assert heavy["title"] == "단일 발행인 비중 과다: FICTIONAL MEDIA CO 50.8% (주식 종류 2개 합산)"
    assert heavy["facts"]["cusips"] == ["FXMEDA101", "FXMEDA309"]
    # 가이드라인 한도도 발행인 단위로 본다(종목 단위 최대 34.6%는 한도 40% 안이지만 발행인 단위 50.8%는 넘는다)
    assert check_mandate(m, None, {"max_position_weight": 0.40}) == [
        {"rule": "max_position_weight", "limit": 0.40, "actual": pytest.approx(2200 / 4330)}]


def test_zero_or_missing_shares_do_not_break_the_identity():
    old = H("2026-03-31", [P(A, 100, 10), Position("ISSUER B", "COM", B, 500.0, 0.0, "SH", "", "SOLE")])
    new = H("2026-06-30", [P(A, 100, 11), P(B, 50, 12)])
    c = compare(old, new)
    # 주식 수 0인 행은 주가를 알 수 없어 집계에서 빠지고(건수와 금액은 남긴다), 항등식은 그대로 성립한다
    assert c["identity_residual_usd"] == 0
    assert c["metrics_old"]["equity_value_usd"] == 1000 and c["equity_value_change_usd"] == 700
    assert c["excluded_rows"] == {"old": {"rows": 1, "value_usd": 500.0}, "new": {"rows": 0, "value_usd": 0}}
    b = position_detail(c, B)
    assert (b["status"], b["trade_effect_usd"], b["price_effect_usd"]) == ("new", 600, 0)
    # 데이터 계층(build_holdings)이 미리 분리한 행도 같은 방식으로 센다
    f = old.filing
    built = build_holdings(f, [P(A, 100, 10), Position("ISSUER B", "COM", B, 500.0, 0.0, "SH", "", "SOLE")], "x", "t")
    assert len(built.positions) == 1 and compare(built, new)["excluded_rows"]["old"] == {"rows": 1, "value_usd": 500.0}
    assert compare(built, new)["identity_residual_usd"] == 0


def test_identifier_change_is_flagged_not_silently_counted_as_turnover():
    others = [P(f"Y{i:05d}101", 100, 10) for i in range(9)]  # 9,000
    old = H("2026-03-31", [P("XXXXXX101", 100, 10, "FICTIONAL X CORP")] + others)
    same_code = compare(old, H("2026-06-30", [P("XXXXXX200", 100, 10, "FICTIONAL X CORP")] + others))
    # 같은 발행인 코드의 새 종목코드: 매매가 없어도 전량 매도 + 신규 편입으로 잡혀 분기 회전율 10% → 알리고, 뺀 값도 준다
    assert same_code["turnover_estimate"] == pytest.approx(0.10)
    assert same_code["turnover_ex_identifier_changes"] == 0
    (pair,) = same_code["identifier_changes"]
    assert pair["basis"].startswith("발행인 코드") and pair["shares_unchanged"] and pair["matched_usd"] == 1000
    assert [r["cusip"] for r in pair["exited"]] == ["XXXXXX101"] and [r["cusip"] for r in pair["new"]] == ["XXXXXX200"]
    assert position_detail(same_code, "XXXXXX200")["identifier_change_suspect"] is True
    flags = screen_flags(same_code)
    assert all(f["facts"]["identifier_change_suspect"] for f in flags if f["code"] in ("LARGE_EXIT", "LARGE_NEW_POSITION"))
    # 발행인 코드가 바뀌었어도 이름이 같으면 짝을 짓는다
    renamed = compare(old, H("2026-06-30", [P("ZZZZZZ105", 100, 11, "FICTIONAL X CORP")] + others))
    assert renamed["identifier_changes"][0]["basis"] == "발행인 이름이 같음"
    assert renamed["turnover_ex_identifier_changes"] == pytest.approx(0.0)
    assert compare(FIVE[0], FIVE[1])["identifier_changes"] == []


def test_late_filing_uses_the_exact_deadline():
    def info(period, filed):
        return {period: {"original": Filing13F(1, "13F-HR", "a-1", filed, period), "amendments": [], "notice": None}}

    c = compare(FIVE[3], FIVE[4])
    # 2025-12-31 분기의 기한은 2026-02-17(화): 2/14 토요일, 2/16 연방 공휴일
    assert not [f for f in screen_flags(c, quarter_info=info("2025-12-31", "2026-02-17")) if f["code"] == "LATE_FILING"]
    (late,) = [f for f in screen_flags(c, quarter_info=info("2025-12-31", "2026-02-18")) if f["code"] == "LATE_FILING"]
    assert late["title"] == "2025-12-31 분기 13F 지연 제출: 기한 대비 1일 지연 (제출 기한 2026-02-17)"
    assert (late["facts"]["days_late"], late["facts"]["deadline"]) == (1, "2026-02-17")


def _comp(*items):
    return [{"accession": acc, "form": form, "role": role, "used": role in ("base", "added"), "amendment_type": kind,
             "applied_as": applied, "accepted_date": "2026-08-01"} for acc, form, role, kind, applied in items]


def test_filing_quality_signals_from_cover_page_and_amendments():
    cover = CoverPage(report_type="13F COMBINATION REPORT", confidential_omitted=True, other_managers_count=2)
    new = H("2026-06-30", FIVE[4].positions, cover=cover, reconciled=False,
            reconcile_note="표지 합계와 불일치: 행 수 3개(표지 4개)",
            composition=_comp(("o-1", "13F-HR", "base", None, "ORIGINAL"), ("a-1", "13F-HR/A", "added", "NEW HOLDINGS", "NEW HOLDINGS")))
    old = H("2026-03-31", FIVE[3].positions, cover=CoverPage(report_type="13F HOLDINGS REPORT"), reconciled=True,
            composition=_comp(("o-0", "13F-HR", "replaced", None, None),
                              ("a-0", "13F-HR/A", "base", "NEW HOLDINGS", "RESTATEMENT")))
    flags = {f["code"]: f for f in screen_flags(compare(old, new), holdings={"2026-03-31": old, "2026-06-30": new})}
    assert flags["CONFIDENTIAL_OMITTED"]["title"] == (
        "13F에 비공개 처리로 빠진 보유 종목 있음: 2026-06-30 분기 (이후 공개된 추가 보유 공시 1건 반영)")
    assert flags["TOTALS_MISMATCH"]["title"] == "13F 표지 합계와 보유내역 불일치: 2026-06-30 분기"
    assert flags["COMBINATION_REPORT"]["title"] == "13F 결합 보고서(보유 종목 일부는 다른 운용사 13F에 보고됨): 2026-06-30 분기"
    assert flags["OTHER_MANAGERS_INCLUDED"]["title"] == "13F 보고에 다른 운용사 2곳이 함께 포함됨(투자 재량 공유): 2026-06-30 분기"
    applied = [f for f in screen_flags(compare(old, new), holdings={"2026-03-31": old, "2026-06-30": new})
               if f["code"] == "AMENDMENT_APPLIED"]
    assert [f["title"] for f in applied] == [
        "2026-03-31 분기 13F 정정 공시 반영: 전체 재작성 1건 ('추가 보유'로 표시된 공시가 표 전체를 다시 담아 전체 재작성으로 처리)",
        "2026-06-30 분기 13F 정정 공시 반영: 추가 보유 1건"]
    assert applied[1]["facts"]["composition_label"] == "원본 + 정정 1건 반영"
    assert "AMENDED_FILING" not in flags  # 반영한 정정은 '있음'이 아니라 '반영'으로 알린다
    for f in flags.values():
        assert not re.search(r"[a-z]+_[a-z_]+", f["title"]) and "위반" not in f["title"]


def test_new_metric_wording_and_specs():
    assert metric_text("filing_days_late", 6) == "기한 대비 6일 지연"
    assert metric_text("filing_days_late", 0) == "기한 당일 제출" and metric_text("filing_days_late", -2) == "기한 2일 전 제출"
    assert check_wording("filing_days_late", "<=", 6, 0) == ("기한 대비 6일 지연", "기한 내 제출")
    assert metric_text("adv_sma_borrowings", 1) == "해당 있음" and criterion_text("adv_sma_derivatives", "==", 0) == "해당 없음"
    assert metric_text("turnover_ttm", 0.2049) == "20.5%" and metric_text("raum_change_pct", -0.178) == "−17.8%"
    assert metric_text("holding_age_quarters", 5.25) == "5.25분기"
    assert METRIC_SPECS["turnover_ttm"]["label"] == "최근 4개 분기 회전율(보유내역 기반 추정)"
    assert METRIC_SPECS["annualized_turnover"]["label"] == "분기 회전율(연환산)"
    assert METRIC_SPECS["annualized_turnover"]["selectable"] is False
    assert METRIC_SPECS["max_position_weight"]["label"] == "단일 발행인 최대 비중"
    thirteen_f = ("n_equity_positions", "top10_weight", "max_position_weight", "turnover_ttm", "net_flow_ratio",
                  "equity_value_change_pct", "holding_age_quarters", "held_4q_share", "held_8q_share", "option_rows",
                  "option_value_share", "quarterly_turnover", "annualized_turnover")
    for key, spec in METRIC_SPECS.items():
        assert spec["label"] and spec["definition"] and spec["unit"] in ("%", "개", "건", "일", "분기", "여부", ""), key
        assert ("운용사 전체 기준, 13(f) 증권만" in spec["definition"]) == (key in thirteen_f), key
