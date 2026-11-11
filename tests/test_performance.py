"""performance.py: 보유 종목 기준 분기 수익률(추정)·기여도·업종 비중, 여러 분기 누적, 벤치마크(N-PORT), 도구와 가정 지표.

손으로 계산한 가상 사례, Akre 2026년 1·2분기 실데이터 표본(tests/fixtures/performance), 개발용 가상 운용사(dev_manager)로 본다.
"""

import json
import math
from datetime import date
from pathlib import Path

import pytest

from diligent import performance as perf
from diligent.analytics import METRIC_SPECS, compare
from diligent.edgar import Filing13F, Position, build_holdings, holdings_from_xml
from diligent.grounding import check_brief_scoped
from diligent.nport import FundClass, FundReturns, FundSeries
from diligent.sectors import SecurityInfo, SecurityMapper, SectorMap, classify
from diligent.sources import FixtureSource
from diligent.tools import METRICS, Investigation, ToolInputError

FX = Path(__file__).parent / "fixtures"
DEV = FX / "dev_manager"
PF = FX / "performance"
CIK, CRD = 9990001, 999001


def H(period: str, rows: list[tuple]):
    """rows: (cusip, 이름, 금액, 주식 수[, put_call[, share_type]])."""
    f = Filing13F(cik=1, form="13F-HR", accession=f"0000000001-26-{period.replace('-', '')[2:8]}",
                  filing_date="2026-11-01", period=period)
    pos = [Position(r[1], "COM", r[0], float(r[2]), float(r[3]), r[5] if len(r) > 5 else "SH", r[4] if len(r) > 4 else "",
                    "SOLE") for r in rows]
    return build_holdings(f, pos, "test://", "2026-11-11T00:00:00+00:00")


def S(**sic_by_cusip) -> SectorMap:
    return SectorMap({c: classify(SecurityInfo(c, ticker=c[:3], sic=s)) for c, s in sic_by_cusip.items()})


OLD = H("2026-03-31", [("AAA000101", "ALPHA INC", 1000, 100), ("BBB000102", "BETA BANK", 1000, 50),
                       ("CCC000103", "GAMMA CO", 500, 25), ("DDD000104", "DELTA CALL", 300, 10, "Call"),
                       ("EEE000105", "EPSILON ZERO", 100, 0)])
NEW = H("2026-06-30", [("AAA000101", "ALPHA INC", 1200, 100), ("BBB000102", "BETA BANK", 450, 25),
                       ("FFF000106", "ZETA NEW", 300, 10), ("DDD000104", "DELTA CALL", 400, 10, "Call")])
SECT = S(AAA000101="7372", BBB000102="6021", FFF000106="3674")  # GAMMA 는 업종 자료 없음


# ---------------------------------------------------------------- 한 분기: 손으로 계산한 값
def test_covered_return_contributions_and_exclusions_match_hand_calculation():
    r = perf.quarter_performance(OLD, NEW, sectors=SECT)
    # 직전 분기 주식 보유액 2,500(옵션·주식 수 0 행 제외): 비중 A 0.4, B 0.4, C 0.2
    # A: 10 → 12 (+20%), 기여 0.08 / B: 20 → 18 (−10%, 절반 매도해도 수익률은 가격으로), 기여 −0.04 / C: 전량 매도(제외)
    assert r["covered_weight"] == pytest.approx(0.8)
    assert r["contribution_total"] == pytest.approx(0.04)
    assert r["covered_return"] == pytest.approx(0.05)
    assert r["check_residual"] == pytest.approx(0.0, abs=1e-12)  # = compare 주가 효과 100 ÷ 2,500
    a = next(x for x in r["rows"] if x["cusip"] == "AAA000101")
    assert (a["status"], a["price_old"], a["price_new"]) == ("covered", 10.0, 12.0)
    assert a["return"] == pytest.approx(0.2) and a["contribution"] == pytest.approx(0.08)
    ex = r["excluded"]
    assert (ex["exited_positions"], ex["new_positions"]) == (1, 1)
    assert ex["exited_weight"] == pytest.approx(0.2) and ex["new_weight"] == pytest.approx(300 / 1950)
    assert ex["option_rows"] == {"old": 1, "new": 1} and ex["zero_share_rows"] == {"old": 1, "new": 0}
    assert [g["issuer"] for g in r["top_contributors"]] == ["ALPHA INC"]
    assert [g["issuer"] for g in r["top_detractors"]] == ["BETA BANK"]


def test_sector_weights_drift_and_sector_contributions():
    r = perf.quarter_performance(OLD, NEW, sectors=SECT)
    sec = {s["sector"]: s for s in r["sectors"]}
    assert set(sec) == {"전자·컴퓨터·소프트웨어", "금융·보험·부동산", "분류 불가"}
    tech, fin, unc = sec["전자·컴퓨터·소프트웨어"], sec["금융·보험·부동산"], sec["분류 불가"]
    assert (tech["weight_old"], fin["weight_old"], unc["weight_old"]) == pytest.approx((0.4, 0.4, 0.2))
    assert (tech["weight_new"], fin["weight_new"], unc["weight_new"]) == pytest.approx((1500 / 1950, 450 / 1950, 0.0))
    # ½ Σ|Δw| = ½(|0.7692−0.4| + |0.2308−0.4| + |0−0.2|)
    assert r["sector_drift"] == pytest.approx(0.5 * (abs(1500 / 1950 - 0.4) + abs(450 / 1950 - 0.4) + 0.2))
    assert (tech["contribution"], tech["return"]) == pytest.approx((0.08, 0.2))
    assert (fin["contribution"], fin["return"]) == pytest.approx((-0.04, -0.1))
    assert unc["covered_weight"] == 0 and unc["return"] is None
    assert r["sectors"][-1]["sector"] == "분류 불가"  # 분류 불가는 맨 뒤


def test_split_flagged_by_compare_is_adjusted():
    old = H("2026-03-31", [("SPL000101", "SPLITCO", 4000, 100), ("AAA000101", "ALPHA INC", 6000, 600)])
    new = H("2026-06-30", [("SPL000101", "SPLITCO", 4400, 400), ("AAA000101", "ALPHA INC", 6000, 600)])
    r = perf.quarter_performance(old, new)
    s = next(x for x in r["rows"] if x["cusip"] == "SPL000101")
    assert s["split_ratio"] == 4 and s["return"] == pytest.approx(11 * 4 / 40 - 1)  # 40 → 11 × 4 = 44: +10%
    assert s["flags"] == ["split"] and r["split_adjusted"] == [{"issuer": "SPLITCO", "cusip": "SPL000101", "ratio": 4}]
    assert r["covered_return"] == pytest.approx(0.4 * 0.10)


def test_split_with_same_quarter_trading_is_detected_and_covered():
    # 실제 사례의 모양(O'Reilly 15:1 분할 + 약 27% 매도): 분할 판별이 가격 비율 중심으로 바뀐 뒤 15:1로 보정된다
    old = H("2025-03-31", [("ORL000101", "SPLIT AND SELL", 150000, 100), ("AAA000101", "ALPHA INC", 50000, 500)])
    new = H("2025-06-30", [("ORL000101", "SPLIT AND SELL", 104500, 1100), ("AAA000101", "ALPHA INC", 55000, 500)])
    assert compare(old, new)["_rows"][1]["split_ratio_guess"] == 15
    r = perf.quarter_performance(old, new)
    o = next(x for x in r["rows"] if x["cusip"] == "ORL000101")
    assert o["status"] == "covered" and "split" in o["flags"]
    assert o["return"] == pytest.approx(104500 / 1100 * 15 / 1500 - 1)  # 분할 보정 가격 기준 약 −5%
    assert r["covered_weight"] == pytest.approx(1.0)
    assert r["covered_return"] == pytest.approx(0.75 * o["return"] + 0.25 * 0.10)
    assert r["excluded"]["split_unresolved_positions"] == 0


def test_split_that_cannot_be_resolved_is_excluded_not_guessed():
    # 주식 수 30배 · 가격 2분의 1: 표준 분할 비율로 설명되지 않는다 → 비율을 짐작하지 않고 계산에서 뺀다
    old = H("2025-03-31", [("ODD000101", "ODD CO", 150000, 100), ("AAA000101", "ALPHA INC", 50000, 500)])
    new = H("2025-06-30", [("ODD000101", "ODD CO", 2250000, 3000), ("AAA000101", "ALPHA INC", 55000, 500)])
    assert compare(old, new)["_rows"][1]["split_ratio_guess"] is None
    r = perf.quarter_performance(old, new)
    o = next(x for x in r["rows"] if x["cusip"] == "ODD000101")
    assert o["status"] == "unresolved" and o["return"] is None and o["flags"] == ["split_unresolved"]
    assert r["covered_weight"] == pytest.approx(0.25) and r["covered_return"] == pytest.approx(0.10)
    assert r["excluded"]["split_unresolved_positions"] == 1
    data, _ = perf.performance_view(r)
    assert data["flagged_positions"][0]["issuer"] == "ODD CO" and data["flagged_positions"][0]["return_pct"] is None
    assert any("분할 비율을 정할 수 없어" in n for n in data["notes"])


def test_reverse_split_pattern_is_kept_but_flagged():
    old = H("2026-03-31", [("RVS000101", "JUMP CO", 3000, 300), ("AAA000101", "ALPHA INC", 7000, 700)])
    new = H("2026-06-30", [("RVS000101", "JUMP CO", 3200, 100), ("AAA000101", "ALPHA INC", 7000, 700)])
    r = perf.quarter_performance(old, new)
    j = next(x for x in r["rows"] if x["cusip"] == "RVS000101")
    assert j["status"] == "covered" and j["return"] == pytest.approx(2.2)
    assert set(j["flags"]) == {"price_jump", "reverse_split_check"}
    assert {f["flag"] for f in r["flagged"]} == {"price_jump", "reverse_split_check"}


def test_share_classes_are_aggregated_by_issuer_and_zero_price_rows_excluded():
    old = H("2026-03-31", [("ABC123104", "ABC CORP CL A", 2000, 100), ("ABC123203", "ABC CORP CL B", 1000, 100),
                           ("ZRO000101", "ZERO VALUE", 0, 1000), ("AAA000101", "ALPHA INC", 7000, 700)])
    new = H("2026-06-30", [("ABC123104", "ABC CORP CL A", 2200, 100), ("ABC123203", "ABC CORP CL B", 900, 100),
                           ("ZRO000101", "ZERO VALUE", 50, 1000), ("AAA000101", "ALPHA INC", 7000, 700)])
    r = perf.quarter_performance(old, new)
    g = next(g for g in r["issuers"] if g["issuer_code"] == "ABC123")
    assert g["issuer"] == "ABC CORP CL A" and sorted(g["cusips"]) == ["ABC123104", "ABC123203"]
    assert g["weight_old"] == pytest.approx(0.3)
    assert g["contribution"] == pytest.approx(0.2 * 0.1 + 0.1 * -0.1)  # = 0.01
    assert g["return"] == pytest.approx(0.01 / 0.3)
    z = next(x for x in r["rows"] if x["cusip"] == "ZRO000101")
    assert z["status"] == "unpriced" and r["excluded"]["zero_price_positions"] == 1


def test_no_sector_data_means_drift_is_not_measurable():
    r = perf.quarter_performance(OLD, NEW)
    assert r["sector_drift"] is None and r["unclassified"]["weight_old"] == pytest.approx(1.0)
    data, display = perf.performance_view(r)
    assert data["sector_drift_pct"] is None and any("업종 비중 변화를 잴 수 없음" in n for n in data["notes"])


# ---------------------------------------------------------------- 여러 분기
def _chain():
    q1 = H("2025-12-31", [("AAA000101", "ALPHA INC", 1000, 100), ("BBB000102", "BETA BANK", 1000, 100)])
    q2 = H("2026-03-31", [("AAA000101", "ALPHA INC", 1100, 100), ("BBB000102", "BETA BANK", 900, 100)])
    q3 = H("2026-06-30", [("AAA000101", "ALPHA INC", 1210, 100), ("BBB000102", "BETA BANK", 990, 100)])
    return [perf.quarter_performance(a, b, sectors=S(AAA000101="7372", BBB000102="6021")) for a, b in ((q1, q2), (q2, q3))]


def test_window_chains_quarterly_covered_returns_and_sums_contributions():
    qs = _chain()
    assert [q["covered_return"] for q in qs] == pytest.approx([0.0, 0.1])  # (+10% −10%)/2, (1100·10% + 900·10%)/2000
    w = perf.window_performance(qs)
    assert w["cumulative_return"] == pytest.approx(1.0 * 1.1 - 1)
    alpha = next(s for s in w["issuers"] if s["issuer"] == "ALPHA INC")
    assert alpha["quarters"] == 2 and alpha["contribution"] == pytest.approx(0.05 + 0.055)
    assert w["covered_weight_min"] == 1.0 and w["cumulative_benchmark_return"] is None
    assert [x["period"] for x in w["sector_weights"]] == ["2025-12-31", "2026-03-31", "2026-06-30"]
    assert w["sector_drift_window"] == pytest.approx(0.5 * (abs(1210 / 2200 - 0.5) * 2))
    # 벤치마크가 모든 분기에 있으면 누적 벤치마크와 차이, 웃돈 분기 수
    qs[0]["benchmark"], qs[1]["benchmark"] = {"return": 0.02}, {"return": 0.05}
    w = perf.window_performance(qs)
    assert w["cumulative_benchmark_return"] == pytest.approx(1.02 * 1.05 - 1)
    assert w["cumulative_excess_return"] == pytest.approx((1.1 - 1) - (1.02 * 1.05 - 1))
    assert (w["quarters_with_benchmark"], w["quarters_above_benchmark"]) == (2, 1)


def test_window_refuses_quarters_that_do_not_connect():
    qs = _chain()
    assert perf.window_performance([qs[1], qs[0]]) is None
    assert perf.window_performance([]) is None


# ---------------------------------------------------------------- 벤치마크
def _fund_returns(quarters=(("2026-03-31", -0.0434), ("2026-06-30", 0.1519))):
    series = FundSeries("S000004310", "iShares Core S&P 500 ETF", 1100663, "iSHARES TRUST",
                        classes=(FundClass("C000012040", "iShares Core S&P 500 ETF", "IVV"),))
    return FundReturns(series=series, as_of=None, classes=[{"class_id": "C000012040", "class_name": "x", "ticker": "IVV"}],
                       monthly=[], quarterly=[{"quarter_end": q, "class_id": "C000012040", "ticker": "IVV", "return": r,
                                               "months": [], "accessions": ["0002071691-26-019760"]} for q, r in quarters],
                       notes=["n"], fetched_at="2026-11-10T00:00:00+00:00")


class RealLike:
    synthetic = False
    client = object()


def test_benchmark_present_uses_nport_fund_returns_with_client_and_as_of(monkeypatch):
    calls = []

    def fake(series_or_cik, as_of=None, *, quarters=12, client=None):
        calls.append((series_or_cik, as_of, quarters, client))
        return _fund_returns()

    monkeypatch.setattr(perf, "_nport_fund_returns", lambda: fake)
    src = RealLike()
    b = perf.load_benchmark(src, date(2026, 9, 1))
    assert calls == [("S000004310", date(2026, 9, 1), 13, src.client)]
    assert b["available"] and b["label"] == "iShares Core S&P 500 ETF(IVV)"
    assert b["basis"] == "iShares Core S&P 500 ETF의 N-PORT 공시 수익률(보수 차감 후 총수익)"
    q = perf.benchmark_quarter(b, "2026-03-31", "2026-06-30")
    assert q["return"] == 0.1519 and q["quarter_end"] == "2026-06-30"
    assert perf.benchmark_quarter(b, "2025-12-31", "2026-06-30") is None  # 한 분기가 아니면 견주지 않는다
    r = perf.quarter_performance(OLD, NEW, sectors=SECT)
    data, display = perf.performance_view(r, sector_map=SECT, benchmark=q, bench_meta=b)
    assert data["benchmark"]["return_pct"] == 0.1519 and data["benchmark"]["excess_return_pct"] == round(0.05 - 0.1519, 4)
    assert any("배당만큼 운용사 쪽이 낮게" in n for n in data["notes"])
    assert display["benchmark"]["ticker"] == "IVV"


def test_benchmark_absent_or_failing_leaves_analysis_without_comparison(monkeypatch):
    monkeypatch.setattr(perf, "_nport_fund_returns", lambda: None)
    b = perf.load_benchmark(RealLike())
    assert not b["available"] and "N-PORT 수익률 기능이 없어" in b["notes"][0]
    data, _ = perf.performance_view(perf.quarter_performance(OLD, NEW), bench_meta=b)
    assert data["benchmark"] is None and any(n.startswith("벤치마크 비교 없음") for n in data["notes"])

    def broken(series_or_cik, as_of=None, *, quarters=12, client=None):
        raise RuntimeError("SEC 접속 실패")

    monkeypatch.setattr(perf, "_nport_fund_returns", lambda: broken)
    assert "SEC 접속 실패" in perf.load_benchmark(RealLike())["notes"][0]


def test_benchmark_quarter_not_yet_public_is_explained(monkeypatch):
    monkeypatch.setattr(perf, "_nport_fund_returns", lambda: lambda *a, **k: _fund_returns((("2026-03-31", -0.0434),)))
    b = perf.load_benchmark(RealLike())
    assert perf.benchmark_quarter(b, "2026-03-31", "2026-06-30") is None
    assert "아직 공개되지 않았거나" in perf.benchmark_note(b, "2026-03-31", "2026-06-30")


def test_benchmark_is_configurable(monkeypatch):
    monkeypatch.setenv(perf.BENCHMARK_ENV, "S000002848")
    monkeypatch.setenv(perf.BENCHMARK_CLASS_ENV, "VOO")
    assert perf.benchmark_config() == {"id": "S000002848", "class": "VOO", "label": None}
    monkeypatch.delenv(perf.BENCHMARK_ENV)
    monkeypatch.delenv(perf.BENCHMARK_CLASS_ENV)
    assert perf.benchmark_config() == {"id": "S000004310", "class": "IVV", "label": None}


def test_dict_shaped_monthly_returns_are_compounded_into_calendar_quarters():
    raw = {"series": {"series_id": "S1", "name": "가상 ETF"}, "classes": [{"class_id": "C1", "ticker": "FX"}],
           "monthly": [{"month": m, "class_id": "C1", "ticker": "FX", "return": r}
                       for m, r in (("2026-04", 0.01), ("2026-05", 0.02), ("2026-06", -0.01), ("2026-07", 0.03))]}
    n = perf.normalize_fund_returns(raw)
    assert list(n["quarterly"]) == ["2026-06"]  # 7월만 있는 3분기는 세 달이 안 돼 만들지 않는다
    assert n["quarterly"]["2026-06"]["return"] == pytest.approx(1.01 * 1.02 * 0.99 - 1)


# ---------------------------------------------------------------- 도구·가정 지표(개발용 가상 운용사)
@pytest.fixture
def inv():
    return Investigation(source=FixtureSource(DEV), manager_query="Sample Value", thesis="t")


def test_performance_tool_evidence_shape(inv):
    out = inv.performance({"cik": CIK, "period_old": "2026-03-31", "period_new": "2026-06-30"})
    ev = inv.store.get(out["evidence_id"])
    assert ev.type == "performance" and ev.title == "2026-03-31 → 2026-06-30 보유 종목 기준 수익률(추정)"
    assert len(ev.derived_from) == 2 and "display" not in out
    assert {"covered_return_pct", "covered_weight", "contribution_total_pp", "positions_covered", "n_issuers_covered",
            "excluded", "top_contributors", "top_detractors", "sectors", "sector_drift_pct", "unclassified",
            "split_adjusted_positions", "flagged_positions", "benchmark", "notes", "measure"} <= set(out)
    assert out["measure"] == "보유 종목 기준 분기 수익률(추정)"
    assert out["contribution_total_pp"] == pytest.approx(out["covered_weight"] * out["covered_return_pct"], abs=2e-4)
    assert set(out["top_contributors"][0]) == {"issuer", "ticker", "sector", "weight_old", "return_pct", "contribution_pp"}
    assert set(out["sectors"][0]) == {"sector", "weight_old", "weight_new", "weight_change_pp", "covered_weight",
                                      "return_pct", "contribution_pp"}
    assert out["unclassified"]["positions_new"] == 3  # 가상 업종 자료에서 일부러 뺀 세 종목
    assert set(ev.display) == {"positions_total", "positions", "issuers", "sectors", "securities", "sector_definitions",
                               "sources", "benchmark", "mapping_stats"}
    row = ev.display["positions"][0]
    assert set(row) == {"issuer", "issuer_code", "cusip", "ticker", "sector_key", "sector", "status", "status_label",
                        "weight_old", "weight_new", "value_old_usd", "value_new_usd", "price_old", "price_new",
                        "split_ratio", "return_pct", "contribution_pp", "flags"}
    assert ev.display["positions_total"] == len(ev.display["positions"]) == 71
    # 가상 벤치마크(benchmark.json): 2026년 2분기 = 1.016 × 1.007 × 0.997 − 1
    bench = 1.016 * 1.007 * 0.997 - 1
    assert out["benchmark"]["return_pct"] == round(bench, 4)
    assert out["benchmark"]["excess_return_pct"] == pytest.approx(out["covered_return_pct"] - bench, abs=1e-4)
    assert "가상" in out["benchmark"]["basis"]
    assert "covered_return_pct" in out["note"] and "배당" in out["note"]


def test_sector_lookup_failure_does_not_block_the_return():
    class Broken(FixtureSource):
        def security_info(self, cusips):
            raise RuntimeError("업종 조회 실패")

    inv = Investigation(source=Broken(DEV), manager_query="x", thesis="t")
    out = inv.performance({"cik": CIK, "period_old": "2026-03-31", "period_new": "2026-06-30"})
    assert out["covered_return_pct"] is not None and out["sector_drift_pct"] is None
    assert [s["sector"] for s in out["sectors"]] == ["분류 불가"]


def test_performance_tool_rejects_reversed_or_non_consecutive_quarters(inv):
    with pytest.raises(ToolInputError, match="앞서야"):
        inv.performance({"cik": CIK, "period_old": "2026-06-30", "period_new": "2026-03-31"})
    with pytest.raises(ToolInputError, match="바로 이어지는 두 분기"):
        inv.performance({"cik": CIK, "period_old": "2025-12-31", "period_new": "2026-06-30"})


def test_performance_trend_tool_chains_and_explains_short_windows(inv):
    out = inv.performance_trend({"cik": CIK, "n_quarters": 12})
    ev = inv.store.get(out["evidence_id"])
    assert ev.type == "performance_trend" and ev.title == "최근 4개 분기 보유 종목 기준 수익률(추정)"
    assert [r["period"] for r in out["rows"]] == ["2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30"]
    raws = [inv._perf_quarter(CIK, a, b)[0] for a, b in (("2025-06-30", "2025-09-30"), ("2025-09-30", "2025-12-31"),
                                                         ("2025-12-31", "2026-03-31"), ("2026-03-31", "2026-06-30"))]
    assert out["cumulative_return_pct"] == round(math.prod(1 + q["covered_return"] for q in raws) - 1, 4)
    assert out["n_quarters_with_benchmark"] == 4 and out["cumulative_excess_return_pct"] is not None
    assert any("요청한 분기 수보다 적은 4개 분기만" in n for n in out["notes"])
    assert set(ev.display) == {"quarters", "issuers", "sector_weights", "sector_definitions", "benchmark"}
    assert len(ev.display["sector_weights"]) == 5
    assert set(out["top_cumulative_contributors"][0]) == {"issuer", "ticker", "sector", "n_quarters_held",
                                                          "contribution_sum_pp"}


def test_as_of_hides_benchmark_quarters_published_later():
    inv = Investigation(source=FixtureSource(DEV), manager_query="x", thesis="t", as_of=date(2026, 8, 21))
    out = inv.performance({"cik": CIK, "period_old": "2026-03-31", "period_new": "2026-06-30"})
    assert out["benchmark"] is None  # 2분기 가상 벤치마크는 2026-08-25 접수
    assert any("아직 공개되지 않았거나 기준 시점 이후에 접수됨" in n for n in out["notes"])
    assert any("조회일 현재" in n for n in out["notes"])


def test_metrics_are_selectable_and_measured_through_performance_evidence(inv):
    for key, label in (("holdings_return_q", "보유 종목 기준 분기 수익률(추정)"), ("sector_drift_q", "업종 비중 변화"),
                       ("excess_return_q", "벤치마크 대비 차이")):
        assert METRIC_SPECS[key]["label"] == label and METRIC_SPECS[key]["unit"] == "%" and key in METRICS
    asms = [{"id": f"A{i}", "label": label, "statement": label, "metric": metric, "operator": op, "threshold": th,
             "threshold_high": None, "importance": 3, "evidence_needed": "13F", "falsifier": f"{label} 기준을 벗어난다.",
             "falsifiable_by": "public_data"}
            for i, (label, metric, op, th) in enumerate((("분기 수익률 0% 이상", "holdings_return_q", ">=", 0.0),
                                                         ("업종 변화 50% 이하", "sector_drift_q", "<=", 0.5),
                                                         ("벤치마크 이상", "excess_return_q", ">=", 0.0)), 1)]
    inv.submit_assumptions({"assumptions": asms})
    checks = {c["metric"]: c for c in inv.evaluate_assumptions(
        {"cik": CIK, "period_old": "2025-12-31", "period_new": "2026-06-30"})["checks"]}
    perf_ev = inv._performance_ev(CIK, "2026-03-31", "2026-06-30")  # period_new 로 끝나는 한 분기를 잰다
    data, eid = perf_ev
    assert checks["holdings_return_q"]["value"] == data["covered_return_pct"]
    assert checks["sector_drift_q"]["value"] == data["sector_drift_pct"]
    assert checks["excess_return_q"]["value"] == data["benchmark"]["excess_return_pct"]
    assert all(eid in c["evidence_ids"] for c in checks.values())
    assert checks["holdings_return_q"]["metric_label"] == "보유 종목 기준 분기 수익률(추정)"
    assert checks["holdings_return_q"]["value_text"].endswith("%")


def test_excess_return_is_not_measurable_without_benchmark():
    class NoBench(FixtureSource):
        def benchmark_returns(self, fund_id, as_of=None):
            return None

    inv = Investigation(source=NoBench(DEV), manager_query="x", thesis="t")
    inv.submit_assumptions({"assumptions": [{
        "id": "A1", "label": "벤치마크 이상", "statement": "s", "metric": "excess_return_q", "operator": ">=", "threshold": 0.0,
        "threshold_high": None, "importance": 3, "evidence_needed": "e", "falsifier": "벤치마크보다 낮다.",
        "falsifiable_by": "public_data"}]})
    chk = inv.evaluate_assumptions({"cik": CIK, "period_old": "2026-03-31", "period_new": "2026-06-30"})["checks"][0]
    assert chk["status"] == "NOT_MEASURABLE" and chk["value"] is None


def test_both_roles_get_the_performance_tools(inv):
    for role in ("investigator", "redteam"):
        names = [t.name for t in inv.specs(role)]
        assert "performance" in names and "performance_trend" in names
    spec = next(t for t in inv.specs("investigator") if t.name == "performance")
    assert spec.schema["required"] == ["cik", "period_old", "period_new"]
    for must in ("보유 종목 기준 분기 수익률(추정)", "배당", "현금", "위탁 계좌의 실제 수익률이 아니다", "분류 불가", "N-PORT"):
        assert must in spec.description


def test_performance_numbers_pass_the_cited_evidence_grounding_check(inv):
    out = inv.performance({"cik": CIK, "period_old": "2026-03-31", "period_new": "2026-06-30"})
    eid, top, b = out["evidence_id"], out["top_contributors"][0], out["benchmark"]
    pct = lambda x: f"{x * 100:.1f}%"  # noqa: E731
    sentence = (f"보유 종목 기준 분기 수익률(추정)은 {pct(out['covered_return_pct'])}이고 포착 비중은 "
                f"{pct(out['covered_weight'])}다({eid}). 가장 크게 기여한 {top['issuer']}의 기여도는 "
                f"+{top['contribution_pp'] * 100:.2f}%p, 수익률은 {pct(top['return_pct'])}다. 업종 비중 변화는 "
                f"{pct(out['sector_drift_pct'])}이고 벤치마크 수익률은 {pct(b['return_pct'])}다.")
    brief = {"overall": {"recommendation": "WATCH", "headline": "결론이다.", "summary": "요약이다."},
             "assumption_status": [{"assumption_id": "A1", "status": "HOLDS", "summary": sentence, "evidence_ids": [eid]}],
             "top_signals": [], "discarded": [], "ddq_questions": []}
    g = check_brief_scoped(brief, inv.store.all(), [{"id": "A1", "metric": "holdings_return_q", "operator": ">=",
                                                     "threshold": 0.0}], {})
    assert g["pass"], g["unmatched"]
    assert g["numbers_checked"] >= 6


# ---------------------------------------------------------------- 실데이터 표본: Akre 2026-03-31 → 2026-06-30
class SampleSec:
    """SecClient.get 대역: 저장해 둔 SEC 회사 목록·SIC 표본을 돌려준다."""

    def __init__(self):
        self.tickers = json.loads((PF / "sec_company_tickers_akre.json").read_text(encoding="utf-8"))
        self.subs = json.loads((PF / "sec_submissions_sic_akre.json").read_text(encoding="utf-8"))["companies"]
        self.cache_dir, self.offline = None, True

    def get(self, url, *, refresh=False):
        from diligent.sec_client import Fetched
        if url.endswith("company_tickers.json"):
            body = self.tickers
        else:
            body = self.subs[str(int(url.rsplit("CIK", 1)[1][:10]))]
        return Fetched(url=url, fetched_at="2026-11-11T00:00:00+00:00", text=json.dumps(body), from_cache=True)


class SampleFigi:
    def __init__(self):
        self.records = json.loads((PF / "openfigi_akre.json").read_text(encoding="utf-8"))["records"]
        self.stats = {}

    def map(self, cusips):
        return {c: self.records[c] for c in cusips}


def _akre():
    meta = json.loads((PF / "akre_filings.json").read_text(encoding="utf-8"))["quarters"]
    hs = []
    for period in ("2026-03-31", "2026-06-30"):
        q = meta[period]
        hs.append(holdings_from_xml(Filing13F(**q["filing"]), (PF / q["infotable"]).read_text(encoding="utf-8"),
                                    q["source_url"], "2026-11-11T00:00:00+00:00"))
    return hs


def test_real_sample_akre_quarter():
    h_old, h_new = _akre()
    from diligent.analytics import equity_book
    cusips = sorted(set(equity_book(h_old.positions)) | set(equity_book(h_new.positions)))
    smap = SecurityMapper(SampleSec(), figi=SampleFigi()).map(cusips)
    assert all(i.classified for i in smap.securities.values())
    r = perf.quarter_performance(h_old, h_new, sectors=smap)
    assert r["covered_weight"] == pytest.approx(1.0) and r["positions_covered"] == 19
    assert round(r["covered_return"], 4) == 0.0002 and abs(r["check_residual"]) < 1e-12
    assert r["excluded"]["option_rows"] == {"old": 1, "new": 1}
    top = [(g["issuer"], g["ticker"], round(g["return"], 4), round(g["contribution"], 4)) for g in r["top_contributors"][:3]]
    assert top == [("VISA INC", "V", 0.1352, 0.0109), ("FAIR ISAAC CORP", "FICO", 0.1192, 0.0076),
                   ("BROOKFIELD CORP", "BN", 0.0524, 0.0059)]
    bottom = [(g["issuer"], round(g["return"], 4)) for g in r["top_detractors"][:3]]
    assert bottom == [("COSTAR GROUP INC", -0.298), ("COPART INC", -0.1509), ("CCC INTELLIGENT SOLUTIONS HL", -0.14)]
    sec = {s["sector"]: s for s in r["sectors"]}
    assert round(sec["기타 서비스"]["weight_old"], 4) == 0.53 and round(r["sector_drift"], 4) == 0.0421
    # 같은 분기 iShares Core S&P 500 ETF 의 N-PORT 공시 수익률(표본)과 견준다
    ivv = json.loads((PF / "ivv_returns_2026h1.json").read_text(encoding="utf-8"))

    class Src:
        synthetic = True

        def benchmark_returns(self, fund_id, as_of=None):
            return ivv

    b = perf.load_benchmark(Src())
    q = perf.benchmark_quarter(b, "2026-03-31", "2026-06-30")
    assert b["label"] == "iShares Core S&P 500 ETF(IVV)" and round(q["return"], 4) == 0.1519
    data, _ = perf.performance_view(r, sector_map=smap, benchmark=q, bench_meta=b)
    assert data["benchmark"]["excess_return_pct"] == -0.1518
