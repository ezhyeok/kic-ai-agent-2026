"""펀드 모드(등록 펀드·ETF 한 개): FundSource(N-PORT·N-CEN 가상 데이터), 펀드 도구, 자산 구성(주식이 아닌 자산), as_of,
모드별 지시문, 명령줄·서버의 모드 입력, 실행 결과의 input.mode / input.fund / input.thesis_source.

가상 데이터: tests/fixtures/dev_fund (실존 펀드·운용사와 무관). Sample Innovation ETF(SINV, 시리즈 S000999501, 회계연도 말 6월)는
2024-12-31 ~ 2026-06-30 공시 7건과 2026-03-31 정정(NPORT-P/A, 2026-07-15 접수)이 있고, 2026-06-30 공시에 현금성 자산·비상장 주식·
옵션(매수 풋, 매도 콜)이 있다. Sample Innovation Growth Fund(S000999502)는 클래스가 둘이고 N-CEN 이 없다(투자자문사 미확인).
"""

import asyncio
import json
import time
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path

import pytest

from diligent import agents, analytics, edgar, run, skills
from diligent import fund_performance as fperf
from diligent.evidence import FUND_TYPES
from diligent.fund_review import FUND_METRICS, FUND_ROLE_TOOLS, FundInvestigation, fund_playbooks, group_nport_filings
from diligent.fund_source import FundEntity, FundSource, asset_class, nport_days_late, nport_deadline, series_id_of, series_key
from diligent.sources import FixtureSource
from diligent.tools import METRICS, Investigation, ToolInputError

FX = Path(__file__).parent / "fixtures" / "dev_fund"
MANAGER_FX = Path(__file__).parent / "fixtures" / "dev_manager"
ETF, GROWTH = "S000999501", "S000999502"
KEY = series_key(ETF)
OLD, NEW = "2026-03-31", "2026-06-30"
ARGS = {"series_id": ETF, "period_old": OLD, "period_new": NEW}


def _src(fund="SINV", as_of=None) -> FundSource:
    return FundSource.fixture(FX, fund, as_of)


def _inv(fund="SINV", as_of=None, **kw) -> FundInvestigation:
    src = _src(fund, as_of)
    st = src.strategy()
    return FundInvestigation(source=src, manager_query=src.fund_label(), thesis=st["text"] if st else "투자 논리",
                             thesis_source={k: v for k, v in (st or {"kind": "user"}).items() if k != "text"},
                             as_of=date.fromisoformat(as_of) if as_of else None, **kw)


def _tools(inv, role="investigator"):
    return {t.name: t for t in inv.specs(role)}


def _asm():
    def a(i, label, metric, op, lo, hi, imp, by="public_data"):
        return {"id": i, "label": label, "statement": f"{label} 가정이다.", "metric": metric, "operator": op, "threshold": lo,
                "threshold_high": hi, "importance": imp, "evidence_needed": "N-PORT 공시로 확인한다.",
                "falsifier": f"{label} 기준을 벗어난 관찰이 나온다.", "falsifiable_by": by}

    return [a("A1", "주식 80% 이상", "fund_equity_share", ">=", 0.80, None, 5),
            a("A2", "파생상품 미사용", "fund_derivative_positions", "==", 0, None, 4),
            a("A3", "종목 10~20개", "n_equity_positions", "between", 10, 20, 3),
            a("A4", "혁신 주제 집중", "qualitative", "none", None, None, 4),
            a("A5", "운용역 유지", "qualitative", "none", None, None, 3, "manager_answer")]


# ================================================================ FundSource: 데이터 소스 계약
def test_fund_source_search_returns_series_candidates():
    src = _src()
    hits = src.search_entities("Sample Innovation")
    assert [h.series_id for h in hits] == [ETF, GROWTH]
    etf = hits[0]
    assert isinstance(etf, FundEntity) and etf.cik == KEY and series_id_of(etf.cik) == ETF
    assert etf.tickers == ("SINV",) and etf.registrant_name == "SAMPLE ETF TRUST" and etf.registrant_cik == 9990501
    assert hits[1].tickers == ("SGRAX", "SGRIX")
    assert src.fund_label() == "Sample Innovation ETF(SINV)" and src.synthetic and "가상" in src.name


def test_filing_list_is_filing13f_shaped_with_report_period_and_amendments():
    fs = _src().list_13f_filings(KEY)
    assert all(isinstance(f, edgar.Filing13F) for f in fs)
    assert [f.form for f in fs][:2] == ["NPORT-P", "NPORT-P/A"]  # 접수 시각 최신순: 2026-08-26 원본, 2026-07-15 정정
    assert {f.period for f in fs} == {"2024-12-31", "2025-03-31", "2025-06-30", "2025-09-30", "2025-12-31", OLD, NEW}
    amend = next(f for f in fs if f.is_amendment)
    assert amend.period == OLD and amend.accepted_date == "2026-07-15" and amend.cik == 9990501
    q = group_nport_filings(fs)
    assert list(q)[:2] == [NEW, OLD] and q[OLD]["original"].form == "NPORT-P" and [f.form for f in q[OLD]["amendments"]] == ["NPORT-P/A"]
    # edgar.select_quarter_filings 는 13F 서식만 묶으므로 펀드 모드는 자기 묶음을 쓴다
    assert not any(v["original"] for v in edgar.select_quarter_filings(fs).values())


def test_as_of_hides_later_filings_amendments_and_prospectus():
    src = _src(as_of="2026-06-01")
    fs = src.list_13f_filings(KEY)
    assert max(f.period for f in fs) == OLD and not any(f.is_amendment for f in fs)
    q = group_nport_filings(fs)
    h = src.get_quarter_holdings(q[OLD], "2026-06-01")
    assert [c["role"] for c in h.composition] == ["base"] and h.filing.form == "NPORT-P"
    assert src.strategy()["filing_date"] == "2025-10-28"  # 2025-10-28 투자설명서는 보인다
    early = _src(as_of="2025-06-01")
    assert early.strategy() is None and early.adviser_lookup().identified is False  # N-CEN(2025-09-10)도 아직 없다


def test_quarter_holdings_use_the_latest_report_amendments_replace_whole_report():
    src = _src()
    q = group_nport_filings(src.list_13f_filings(KEY))
    h = src.get_quarter_holdings(q[OLD])
    assert h.filing.form == "NPORT-P/A"
    assert [(c["form"], c["role"], c["applied_as"]) for c in h.composition] == [("NPORT-P", "replaced", None),
                                                                                ("NPORT-P/A", "base", "RESTATEMENT")]
    assert h.composition_label == "정정 1건 반영(원본 대체)" and any("보고서 전체를 다시" in n for n in h.notes)
    before = src.get_quarter_holdings(q[OLD], "2026-07-01")
    assert before.filing.form == "NPORT-P" and sum(p.value_usd for p in h.positions) > sum(p.value_usd for p in before.positions)


def test_non_equity_positions_do_not_break_compare_and_are_counted_in_asset_mix():
    src = _src()
    q = group_nport_filings(src.list_13f_filings(KEY))
    h_old, h_new = src.get_quarter_holdings(q[OLD]), src.get_quarter_holdings(q[NEW])
    classes = {asset_class(p) for p in h_new.positions + h_new.excluded_rows}
    assert classes == {"equity", "cash_like", "derivative"}
    # 매도 콜(평가액 음수)은 분석 행에서 빠지고, 주식 집계에는 보통주·우선주·등록 펀드(주식 수 단위)만 들어간다
    assert [p.put_call for p in h_new.excluded_rows] == ["Call"]
    c = analytics.compare(h_old, h_new)
    assert c["metrics_new"]["n_equity_positions"] == 13 and c["metrics_old"]["n_equity_positions"] == 12
    assert abs(c["identity_residual_usd"]) < 1e-3
    mix = src.asset_mix_for(h_new.filing)
    assert mix["equity_share"] == 0.79 and mix["cash_like_share"] == 0.19 and mix["derivative_positions"] == 2
    assert mix["negative_value_rows"] == 1 and mix["level3_share"] == 0.03 and mix["restricted_share"] == 0.03
    assert src.asset_mix_for(h_old.filing)["derivative_positions"] == 0


def test_adviser_comes_from_n_cen_only_when_a_crd_is_listed():
    src = _src()
    look = src.adviser_lookup()
    assert look.identified and look.primary.crd == 999501 and look.fund_types == ["Exchange-Traded Fund"]
    assert src.fund_type() == ("ETF", "N-CEN 2025-09-10 제출분의 펀드 유형") and src.is_etf()
    assert [f.crd for f in src.search_firms("anything")] == [999501]
    assert src.get_firm_profile(999501).name == "SAMPLE FUND ADVISERS LLC"
    assert src.get_adv_part1(999501).raum_total_usd == 2650000000
    assert src.get_adv_part1(123456) is None and src.adv_history(123456) == []  # N-CEN 에 없는 회사의 자료는 주지 않는다
    other = _src("SGRIX")
    assert not other.adviser_lookup().identified and other.search_firms("Sample") == []
    assert other.fund_class.ticker == "SGRIX" and other.fund_type()[0] is None


def test_nport_deadline_is_sixty_days_rolled_to_business_day():
    assert nport_deadline("2025-09-30").isoformat() == "2025-12-01"  # 11-29(토) → 12-01(월)
    assert nport_days_late("2025-09-30", "2025-12-03") == 2
    assert nport_days_late("2026-06-30", "2026-08-26") < 0


# ================================================================ 펀드 도구
def test_tool_registry_is_fund_specific_and_uses_series_ids():
    inv = _inv()
    names = {role: [t.name for t in inv.specs(role)] for role in FUND_ROLE_TOOLS}
    assert names["investigator"] == list(FUND_ROLE_TOOLS["investigator"])
    assert names["redteam"] == list(FUND_ROLE_TOOLS["redteam"])
    for role_names in names.values():  # 13F 보유 종목 추정 성과·운용사 검색은 펀드 모드에 없다
        assert not {"search_manager", "performance", "performance_trend"} & set(role_names)
    t = _tools(inv)
    for name in ("list_quarters", "compare_quarters", "trend", "evaluate_assumptions", "screen_signals", "previous_review"):
        props = t[name].schema["properties"]
        assert "series_id" in props and "cik" not in props, name
        assert "13F" not in t[name].description or name == "compare_quarters", name
    assert set(t["form_adv"].schema["properties"]) == {"crd"}  # 13F 포착 비율은 재지 않는다
    with pytest.raises(ToolInputError, match="짐작한 시리즈"):
        t["list_quarters"].handler({"series_id": "S000123456"})
    assert t["list_quarters"].handler({"series_id": "SINV"})["series_id"] == ETF  # 대상 펀드의 티커도 받는다


def test_list_quarters_uses_nport_deadline_and_net_assets():
    rows = {r["period"]: r for r in _tools(_inv())["list_quarters"].handler({"series_id": ETF})["quarters"]}
    assert rows["2025-09-30"]["deadline"] == "2025-12-01" and rows["2025-09-30"]["days_past_deadline"] == 2
    assert rows[OLD]["amendments"] and rows[OLD]["net_assets_usd"] == 1010000000
    assert rows[NEW]["months"] == ["2026-04", "2026-05", "2026-06"]


def test_fund_profile_registers_the_adviser_crd_and_adviser_tools_degrade_gracefully():
    inv = _inv()
    t = _tools(inv)
    with pytest.raises(ToolInputError, match="먼저 펀드 개요"):
        t["adviser_profile"].handler({"crd": 999501})
    prof = t["fund_profile"].handler({"series_id": ETF})
    assert prof["adviser_identified"] and prof["advisers"][0]["crd"] == 999501 and prof["fund_type"] == "ETF(상장지수펀드)"
    assert prof["latest"]["period"] == NEW and prof["latest"]["asset_mix"]["derivative_positions"] == 2
    assert prof["promise_source"]["form"] == "497K" and prof["prospectus"]["portfolio_turnover_stated"] == 0.32
    assert inv.store.get(prof["evidence_id"]).type == "fund_profile"
    out = t["adviser_profile"].handler({"crd": 999501})
    assert out["note"].startswith("펀드 모드: 투자자문사(운용사) 전체 기준")
    assert t["form_adv"].handler({"crd": 999501})["raum_total_usd"] == 2650000000
    with pytest.raises(ToolInputError, match="N-CEN 에 적힌 투자자문사가 아니다"):
        t["adviser_profile"].handler({"crd": 123})
    # 투자자문사를 특정하지 못한 펀드: 이유를 한국어로 돌려준다
    g = _inv("SGRIX")
    gt = _tools(g)
    assert gt["fund_profile"].handler({"series_id": GROWTH})["adviser_identified"] is False
    with pytest.raises(ToolInputError, match="특정하지 못해"):
        gt["adviser_profile"].handler({"crd": 999501})


def test_fund_flows_reuses_the_nport_tool_and_reads_etf_flows_as_creations():
    inv = _inv()
    out = _tools(inv)["fund_flows"].handler({"series": ETF, "quarters": 4})
    assert out["etf_flow_note"].startswith("이 펀드는 ETF 다") and inv.store.get(out["evidence_id"]).type == "nport"
    dec = next(q for q in out["quarters"] if q["period_end"] == "2025-12-31")
    assert any(n.startswith("한 달 설정 또는 환매 총액이") and "합병·대형 고객 이동의 근거로 보지 않는다" in n for n in dec["notes"])
    assert not any("펀드 합병·전환" in n for q in out["quarters"] for n in q["notes"])
    jun = next(q for q in out["quarters"] if q["period_end"] == NEW)
    assert jun["net_flow_ratio"] == pytest.approx(-0.1267, abs=1e-4)


def test_etf_share_class_inside_a_multi_class_fund_reads_flows_as_fund_wide(monkeypatch):
    inv = _inv()
    real = inv.source.series(ETF)
    two = type("S", (), {"series_id": ETF, "name": real.name, "classes": list(real.classes) * 2})()
    monkeypatch.setattr(inv.source, "series", lambda sid: two)
    out = _tools(inv)["fund_flows"].handler({"series": ETF, "quarters": 4})
    assert "ETF 클래스와 일반 펀드 클래스를 함께 둔 펀드" in out["etf_flow_note"] and "클래스 2개" in out["etf_flow_note"]


def test_fund_returns_compares_same_months_with_the_benchmark():
    inv = _inv()
    out = inv.fund_returns({"series_id": ETF, "n_quarters": 4})  # 내부 근거(지표·신호가 쓴다). 에이전트에게는 성과와 요인 도구로 보인다
    assert inv.store.get(out["evidence_id"]).type == "fund_returns"
    # 벤치마크는 2026-05 까지만 있어 12개월 비교는 그달까지, 펀드만의 최근 12개월은 따로
    assert (out["trailing_12m"]["start_month"], out["trailing_12m"]["end_month"]) == ("2025-06", "2026-05")
    assert out["trailing_12m"]["difference"] == pytest.approx(
        out["trailing_12m"]["fund_return"] - out["trailing_12m"]["benchmark_return"], abs=2e-4)
    assert out["trailing_12m_fund"]["end_month"] == "2026-06" and out["trailing_12m_fund"]["benchmark_return"] is None
    q = {r["period_end"]: r for r in out["fiscal_quarters"]}
    assert q[NEW]["benchmark_return"] is None and q[OLD]["difference"] is not None
    assert "시장 비교용" in out["benchmark"]["note"] and "보수 차감 후" in out["note"]
    g = _inv("SGRIX")
    gout = g.fund_returns({"series_id": GROWTH, "n_quarters": 4})
    assert gout["fund"]["ticker"] == "SGRIX"  # 요청한 클래스
    assert {c["ticker"] for c in gout["classes"]} == {"SGRAX", "SGRIX"}


def test_fund_metrics_are_measured_and_described_for_funds():
    inv = _inv()
    inv.submit_assumptions({"assumptions": _asm(), "thesis_bias_flags": []})
    t = _tools(inv)
    t["fund_profile"].handler({"series_id": ETF})
    checks = {c["assumption_id"]: c for c in t["evaluate_assumptions"].handler({**ARGS, "crd": 999501})["checks"]}
    assert {k: c["status"] for k, c in checks.items()} == {"A1": "FAIL", "A2": "FAIL", "A3": "PASS", "A4": "NOT_MEASURABLE",
                                                           "A5": "NOT_MEASURABLE"}
    assert checks["A1"]["value_text"] == "79.0%" and checks["A1"]["metric_label"] == "주식 비중(순자산 대비)"
    assert checks["A2"]["value_text"] == "2건" and checks["A2"]["criterion_text"] == "0건"
    assert checks["A3"]["metric_definition"].startswith("N-PORT에 보고된 이 펀드의 주식 종목 수")
    assert "13F" not in json.dumps(checks, ensure_ascii=False)
    more = [dict(a) for a in _asm()[:1]]
    more += [{**_asm()[1], "id": "A2", "label": "순유출 10% 이내", "metric": "fund_net_flow_ratio", "operator": ">=", "threshold": -0.10},
             {**_asm()[1], "id": "A3", "label": "벤치마크 대비", "metric": "fund_excess_return_12m", "operator": ">=", "threshold": -0.05},
             {**_asm()[1], "id": "A4", "label": "비상장 2% 이하", "metric": "fund_level3_share", "operator": "<=", "threshold": 0.02},
             {**_asm()[1], "id": "A5", "label": "현금성 10% 이하", "metric": "fund_cash_share", "operator": "<=", "threshold": 0.10}]
    inv2 = _inv()
    inv2.submit_assumptions({"assumptions": more, "thesis_bias_flags": []})
    got = {c["assumption_id"]: (c["value"], c["status"]) for c in _tools(inv2)["evaluate_assumptions"].handler(ARGS)["checks"]}
    assert got["A2"] == (pytest.approx(-0.1267, abs=1e-4), "FAIL")
    assert got["A3"][1] == "FAIL" and got["A3"][0] < -0.10  # 2025-06~2026-05 의 벤치마크 대비 차이
    assert got["A4"] == (0.03, "FAIL") and got["A5"] == (0.19, "FAIL")


def test_metric_catalogs_are_separate_per_mode():
    assert "fund_equity_share" in FUND_METRICS and "fund_equity_share" not in METRICS
    assert not {"coverage_13f_ratio", "option_rows", "filing_days_late", "holdings_return_q", "net_flow_ratio"} & set(FUND_METRICS)
    inv = _inv()
    with pytest.raises(ToolInputError, match="알 수 없는 측정 지표"):
        inv.submit_assumptions({"assumptions": [{**_asm()[0], "metric": "coverage_13f_ratio"}], "thesis_bias_flags": []})
    manager = Investigation(source=FixtureSource(MANAGER_FX), manager_query="x", thesis="t")
    with pytest.raises(ToolInputError, match="알 수 없는 측정 지표"):
        manager.submit_assumptions({"assumptions": [_asm()[0]], "thesis_bias_flags": []})
    enum = _tools(inv, "decomposer")["submit_assumptions"].schema["properties"]["assumptions"]["items"]["properties"]["metric"]["enum"]
    assert enum == list(FUND_METRICS)


def test_screen_signals_add_fund_flags_drop_13f_deadline_and_link_assumptions():
    inv = _inv()
    inv.submit_assumptions({"assumptions": _asm(), "thesis_bias_flags": []})
    t = _tools(inv)
    t["fund_profile"].handler({"series_id": ETF})
    t["evaluate_assumptions"].handler({**ARGS, "crd": 999501})
    out = t["screen_signals"].handler({**ARGS, "crd": 999501})
    sig = {s["code"]: s for s in out["signals"]}
    assert {"FUND_DERIVATIVES", "FUND_LEVEL3", "FUND_CASH_HIGH", "FUND_ASSET_MIX_SHIFT", "FUND_NET_OUTFLOW",
            "FUND_UNDERPERFORMANCE"} <= set(sig)
    assert "LATE_FILING" not in sig and "FUND_LATE_FILING" not in sig
    assert not any("13F" in s["title"] or "운용사 전체" in s["title"] for s in out["signals"])
    # 가정 기준 이탈은 같은 사실을 가리키는 펀드 신호에 잇는다(신호를 두 번 만들지 않는다)
    assert sig["FUND_DERIVATIVES"]["facts"]["breached_assumptions"] == ["A2"]
    assert sig["FUND_ASSET_MIX_SHIFT"]["facts"]["breached_assumptions"] == ["A1"]
    assert "ASSUMPTION_CHECK_FAIL" not in sig
    assert sig["FUND_NET_OUTFLOW"]["title"].startswith(f"{NEW} 공시 분기 설정·환매 순유출")
    assert "벤치마크" not in sig["FUND_UNDERPERFORMANCE"]["title"] or "보수 차감 후" in sig["FUND_UNDERPERFORMANCE"]["title"]
    assert inv.focus == {"cik": KEY, "series_id": ETF, "mode": "fund", "period_old": OLD, "period_new": NEW, "crd": 999501}
    assert "매수·매도 권유가 아닙니다" in out["note"] and out["thresholds"]["fund_level3_share"] == 0.02
    # 2025-09-30 공시는 N-PORT 기한(60일)보다 2일 늦게 냈다
    late = t["screen_signals"].handler({"series_id": ETF, "period_old": "2025-06-30", "period_new": "2025-09-30"})
    assert any(s["code"] == "FUND_LATE_FILING" and s["facts"]["days_late"] == 2 for s in late["signals"])


def test_as_of_investigation_sees_only_filings_public_at_that_time():
    inv = _inv(as_of="2026-08-01")
    rows = _tools(inv)["list_quarters"].handler({"series_id": ETF})["quarters"]
    assert rows[0]["period"] == OLD and rows[0]["amendments"]  # 2026-06-30 공시(08-26)는 아직, 정정(07-15)은 보인다
    with pytest.raises(ToolInputError, match="N-PORT 공시가 없습니다"):
        _tools(inv)["compare_quarters"].handler(ARGS)


def test_previous_reviews_are_not_mixed_between_modes(tmp_path):
    def doc(rid, mode, thesis):  # 지난 점검은 같은 선정 논리(약속 문구)로 한 점검이어야 견준다(diligent/review_basis.py)
        return {"result": {"run_id": rid, "created_at": "2026-11-01T00:00:00+00:00", "status": "completed",
                           "input": {"as_of": None, "thesis": thesis, **({"mode": mode} if mode else {})},
                           "source": {"synthetic": True}, "focus": {"cik": KEY, "period_old": "2025-12-31", "period_new": OLD},
                           "assumptions": [], "brief": {"overall": {"recommendation": "WATCH"}, "assumption_status": []}}}

    (tmp_path / "m.json").write_text(json.dumps(doc("manager-run", None, "t")), encoding="utf-8")
    assert _inv(runs_dirs=(tmp_path,)).find_previous_review(KEY) is None
    (tmp_path / "f.json").write_text(json.dumps(doc("fund-run", "fund", _inv().thesis)), encoding="utf-8")
    assert _inv(runs_dirs=(tmp_path,)).find_previous_review(KEY)["run_id"] == "fund-run"
    manager = Investigation(source=FixtureSource(MANAGER_FX), manager_query="x", thesis="t", runs_dirs=(tmp_path,))
    assert manager.find_previous_review(KEY)["run_id"] == "manager-run"


def test_fund_playbooks_replace_13f_references():
    inv = _inv()
    spec = _tools(inv)["consult_playbook"]
    topics = set(spec.schema["properties"]["topic"]["enum"])
    assert {"nport-public-data", "etf-creations-and-flows", "benchmark-comparison", "prospectus-promises",
            "fund-adviser-and-n-cen", "reviewer-questions"} <= topics
    assert not {"firm-wide-vs-account", "13f-limits-and-pitfalls"} & topics
    out = spec.handler({"topic": "etf-creations-and-flows"})
    assert out["title"] == "ETF 설정·환매와 자금 흐름 읽기" and inv.playbook_log[-1]["skill"] == "reviewing-registered-funds"
    assert set(fund_playbooks("decomposer")) == {"prospectus-promises", "nport-public-data", "thesis-bias-taxonomy"}
    assert "reasoning-failure-modes" in fund_playbooks("redteam")


# ================================================================ 모드별 지시문
def test_fund_prompts_replace_firm_wide_rules_and_manager_prompts_are_unchanged():
    fund = (agents.FUND_DECOMPOSER, agents.FUND_INVESTIGATOR, agents.FUND_REDTEAM, agents.FUND_BRIEF)
    for text in fund:
        assert "수탁은행" not in text and "13F는 운용사 전체 기준이다" not in text and "13F의 한계를 잊지 않는다" not in text
    shared = agents.FUND_SHARED
    assert "N-PORT는 이 펀드 한 개의 값이다" in shared and "매수·매도·보유 권유로 쓰지 않는다" in shared
    assert "ETF의 구성종목이 투자설명서에 기재된 운용전략에 부합하는지" in shared  # 금융감독원 안내(2025.9.9)
    assert "세 달치 월간 수익률과 자금 흐름" in shared and "분기말 약 60일 뒤" in shared
    assert agents.TOOL_RULES in agents.FUND_INVESTIGATOR and agents.WRITING in agents.FUND_INVESTIGATOR
    assert "# 펀드 공시 조사와 판정" in agents.FUND_INVESTIGATOR and "## 조사 계획을 먼저 말한다" in agents.FUND_INVESTIGATOR
    assert "N-PORT 구조적 한계" in agents.FUND_REDTEAM and "⑧ 조사 판단에 추론 오류" in agents.FUND_REDTEAM
    assert "투자설명서의 홍보성 문구" in agents.FUND_DECOMPOSER
    for metric in FUND_METRICS:
        assert f'"{metric}"' in agents.FUND_DECOMPOSER
    assert '"coverage_13f_ratio"' not in agents.FUND_DECOMPOSER
    assert "보수 차감 후 총수익률 기준" in agents.FUND_BRIEF and "## 추가 질의" in agents.FUND_BRIEF
    # 성과는 벤치마크와 정직한 이름으로 견주어 종합 요약에 늘 들어가고, 조사 단계에서 한 번씩 확인한다
    assert "셋째 문장은 약속 점검과 별개인 참고 정보" in agents.FUND_BRIEF and "셋째 문장은 유지되는 가정" not in agents.FUND_BRIEF
    assert "자금 흐름(순유출입)과 성과·성과 요인" in agents.FUND_INVESTIGATOR
    assert "## 성과 분석" in agents.FUND_INVESTIGATOR and "상위 10종목의 기여" in agents.FUND_INVESTIGATOR
    assert "## 성과 해석" in agents.FUND_BRIEF and "evidence_ids에는 성과와 요인 근거의 ID" in agents.FUND_BRIEF
    # 운용사 모드 지시문은 그대로다
    assert skills.load_skill("investigating-13f-signals").strip() in agents.INVESTIGATOR
    assert "13F의 한계를 잊지 않는다" in agents.INVESTIGATOR and "N-PORT" not in agents.INVESTIGATOR
    assert skills.load_skill("drafting-oversight-brief") == agents.BRIEF
    assert agents.SYSTEMS["manager"]["redteam"] is agents.REDTEAM
    assert agents.skills_used("fund")["investigator"] == ["investigating-13f-signals", "drafting-oversight-brief",
                                                          "reviewing-registered-funds", "writing-oversight-findings"]
    assert agents.skills_used()["investigator"] == ["investigating-13f-signals", "drafting-oversight-brief",
                                                    "writing-oversight-findings"]


def test_fund_stage_prompts_name_the_fund_and_promise_source():
    inv = _inv()
    p = agents.prompt_decompose(inv)
    assert p.startswith("[펀드의 약속] 출처: 펀드 투자설명서의 투자목적·주요 투자전략 원문(497K, 2025-10-28 제출")
    assert "Sample Innovation ETF(SINV) — 시리즈 ID S000999501" in p and "at least 80% of its net assets" in p
    inv.submit_assumptions({"assumptions": _asm(), "thesis_bias_flags": []})
    q = agents.prompt_investigate(inv)
    assert q.startswith("[대상 펀드] Sample Innovation ETF(SINV)") and "[약속의 출처]" in q and "[대상 운용사]" not in q
    manager = Investigation(source=FixtureSource(MANAGER_FX), manager_query="Sample Value", thesis="t")
    assert agents.prompt_decompose(manager).startswith("[선정 논리]")


def _fund_decompose_rules() -> str:
    """펀드 분해 지시문 가운데 가정 분해 규칙과 '약속 문구와 지표'(반증 조건 앞까지)."""
    t = agents.FUND_DECOMPOSER
    return t[t.index("## 가정 분해 규칙"):t.index("## 반증 조건")]


def _label(metric: str) -> str:
    return FUND_METRICS[metric].split(" — ")[0]  # 지표 목록 값의 앞부분이 한국어 지표 이름이다


def test_fund_decomposer_maps_prospectus_language_to_catalog_metrics():
    rules = _fund_decompose_rules()
    mapping = rules[rules.index("### 약속 문구와 지표"):]
    # 투자설명서 문구를 지표 목록의 지표로 옮기는 대응표: 지표 목록에 있는 이름만 쓰고, 측정 지표마다 대응 문구가 있다
    mapped = ("fund_equity_share", "fund_cash_share", "fund_excess_return_12m", "n_equity_positions", "top10_weight",
              "max_position_weight", "fund_derivative_positions", "fund_level3_share", "fund_net_flow_ratio", "turnover_ttm",
              "holding_age_quarters", "held_4q_share", "held_8q_share", "sec_registered", "adv_disclosures",
              "key_person_departures")
    for metric in mapped:
        assert _label(metric) in mapping, metric
    for phrase in ("at least 80% of its net assets", "seeks to track", "attempts to replicate", "substantially all",
                   "diversified", "any one issuer", "may use futures", "illiquid investments"):
        assert phrase in mapping, phrase
    # 일부(지수 구성 종목 등)를 대상으로 한 비율 정책도 주식 비중으로 잰다(필요조건). 측정 불가는 어느 지표로도 못 잴 때만
    assert "대상이 주식의 일부" in mapping and "필요조건" in rules
    assert "어느 지표로도 잴 수 없는 약속에만" in rules and "약속이 말하는 것과 같은 것을 재는 지표를 고른다" not in rules
    # 지수 구성 종목·상장 주식 대상이면 공정가치 3단계 비중도 잰다. 지수 비중 일치는 공개 자료로 볼 수 없어 추가 질의다
    flat = " ".join(rules.split())  # 줄바꿈·들여쓰기와 무관하게 본다
    assert f"대상이 지수 구성 종목이나 상장 주식이면 {_label('fund_level3_share')}" in flat
    assert "보유 종목 목록만으로 확인할 수 없으므로 'manager_answer'다" in flat
    # 지수 추종은 이기겠다는 약속이 아니다: 같은 지수를 따르는 벤치마크일 때만 추적 차이로 잰다(아니면 추가 질의)
    assert "[벤치마크]" in mapping and "추적 차이" in mapping and "between" in mapping
    assert "지수를 따르겠다는" in rules and "추적 차이·추적 오차 자료를 추가" in mapping
    # 지시문은 모델·펀드에 매이지 않는다(Claude·GPT 가 같은 지시문을 쓴다)
    for word in ("GPT", "Claude", "OpenAI", "Codex", "Anthropic", "VOO", "VUG", "IVV", "Vanguard", "iShares", "S&P", "CRSP"):
        assert word not in rules, word
    for word in ("GPT", "Claude", "OpenAI", "Codex", "Anthropic"):
        assert word not in agents.FUND_DECOMPOSER, word
    # 운용사 모드 분해 지시문은 그대로다
    assert "### 약속 문구와 지표" not in agents.DECOMPOSER and "추적 차이" not in agents.DECOMPOSER
    assert "약속이 말하는 것과 같은 것을" not in agents.DECOMPOSER  # 운용사 모드 문구는 '가정이 말하는 것'
    assert "가정이 말하는 것과 같은 것을 재는 지표를 고른다" in agents.DECOMPOSER
    # 12개월 벤치마크 대비 차이의 정의: 벤치마크를 어떻게 고르고 언제 추적 차이인지
    assert "투자설명서가 비교 지수로 적은 지수를 따르는 지수 ETF" in FUND_METRICS["fund_excess_return_12m"]
    assert "추적 차이" in FUND_METRICS["fund_excess_return_12m"]


def test_fund_decompose_prompt_says_whether_the_benchmark_tracks_the_same_index(monkeypatch):
    inv = _inv()
    base = {"id": "S000004310", "class": "IVV", "label": None, "benchmark_index": "S&P 500 Index"}

    def prompt_with(cfg):
        monkeypatch.setattr(inv, "_benchmark_config", lambda: cfg)
        return str(agents.prompt_decompose(inv))

    # 가상 데이터의 액티브 펀드: 따르는 지수가 없어 시장 비교(요청 자료 칸에 들어가고, 고정 지시문은 그대로다)
    p = agents.prompt_decompose(inv)
    line = next(x for x in p.splitlines() if x.startswith("[벤치마크] "))
    assert "iShares Core S&P 500 ETF(IVV)" in line and "시장 비교" in line and "추적 차이" not in line
    assert "[벤치마크]" in p.body and p.lead.startswith("아래 약속을")
    same = prompt_with({**base, "relation": "same_index", "tracked_index": "S&P 500 Index"})
    assert "이 펀드도 같은 지수를 따르므로 최근 12개월 벤치마크 대비 차이는 추적 차이다." in same
    other = prompt_with({**base, "relation": "market", "tracked_index": "Nasdaq-100 Index"})
    assert "Nasdaq-100 Index와 다른 지수라" in other and "추적 차이가 아니다" in other
    itself = prompt_with({**base, "relation": "same_fund", "tracked_index": "S&P 500 Index"})
    assert "이 펀드 자신이라" in itself and "아무것도 잴 수 없다" in itself

    def broken():
        raise RuntimeError("SEC 접근 실패")

    monkeypatch.setattr(inv, "_benchmark_config", broken)  # 벤치마크를 정하지 못하면 줄을 빼고 분해는 그대로 진행한다
    assert "[벤치마크]" not in agents.prompt_decompose(inv)


# ================================================================ 명령줄·서버·실행 결과(모델 없이 정해진 순서로 도구를 부른다)
class ScriptedSession:
    def __init__(self, agent, tools, emit, steps):
        self.agent, self.tools, self.emit, self.steps = agent, {t.name: t for t in tools}, emit, list(steps)

    async def send(self, prompt, done=None, nudge="", max_nudges=2):
        self.steps.pop(0)(self, prompt)

    def say(self, text):
        self.emit(self.agent, "text", text=text)

    def call(self, name, args):
        self.emit(self.agent, "tool_call", tool=name, input=args)
        out = self.tools[name].handler(args)
        self.emit(self.agent, "tool_result", tool=name, ok=True, ms=0, output=out)
        return out


class ScriptedBackend:
    name, model = "scripted", "scripted-model"

    def __init__(self, steps):
        self.steps, self.opened, self.systems = steps, [], {}

    @asynccontextmanager
    async def session(self, *, agent, system, tools, emit, max_turns=40):
        self.opened.append(agent)
        self.systems[agent] = system
        yield ScriptedSession(agent, tools, emit, self.steps[agent])


def _decompose(s, prompt):
    assert "[펀드의 약속]" in prompt
    s.call("submit_assumptions", {"assumptions": _asm(), "thesis_bias_flags": [
        {"bias": "overconfidence", "quote": "these transformative companies will deliver best-in-class growth",
         "why": "관찰로 확인할 수 없는 미래 단정이라 점검 기준이 될 수 없다.", "question": "어떤 공시 수치가 나오면 이 기대를 거두겠는가?"}]})


def _investigate(s, prompt):
    assert "[대상 펀드] Sample Innovation ETF(SINV)" in prompt
    s.say("조사 계획: 주식 80% 이상(A1)과 파생상품 미사용(A2)의 반증 조건부터 최근 두 공시 분기로 확인한다.")
    s.profile = s.call("fund_profile", {"series_id": ETF})
    args = {**ARGS, "crd": 999501}
    s.checks = s.call("evaluate_assumptions", args)
    signals = s.call("screen_signals", args)["signals"]
    s.perf = s.call("fund_performance", ARGS)
    last = signals[-1]["id"]
    js = [{"signal_id": x["id"], "assumption_ids": [] if x["id"] == last else ["A1"],
           "label": "IRRELEVANT" if x["id"] == last else "CONTRADICTS", "magnitude": 0.5, "confidence": 0.6,
           "rationale": "사유", "evidence_ids": x["evidence_ids"]} for x in signals]
    s.call("submit_assessment", {"judgments": js, "investigation_summary": "요약"})
    s.signals = signals


def _redteam(s, prompt):
    assert "[조사 대상] 펀드 Sample Innovation ETF(SINV), 시리즈 ID S000999501" in prompt
    s.say("검증 계획: 버린 신호부터 다시 본다.")
    judged = json.loads(prompt.split("[검증 대상 신호]\n")[1].split("\n\n[")[0])
    last = judged[-1]["id"]
    s.call("submit_verdicts", {"verdicts": [
        {"signal_id": x["id"], "verdict": "UPHOLD", "checks_performed": ["⑨"] if x["id"] == last else ["④", "⑧"],
         "reasoning_flags": [], "assumption_ids": [], "argument": "논거다.", "evidence_ids": x["evidence_ids"]} for x in judged]})


def _performance_text(pe: str) -> dict:
    """가상 데이터의 성과 근거(2026-03-31 → 2026-06-30)에 있는 숫자만 쓴 성과 해석."""
    return {"summary": f"최근 12개월(2025-06~2026-05) 수익률은 −3.7%로 벤치마크 24.2%보다 27.9%p 낮았고 12개월 가운데 2개월만 "
                       f"벤치마크보다 높았다(보수 차감 후 총수익률 기준)({pe}).",
            "drivers": f"보유 종목으로 추정한 점검 구간 가격 수익률은 −3.2%로 공시 수익률 −3.1%와 비슷했고, 종목 선택 효과 −3.7%p가 "
                       f"업종 배분 효과 −1.1%p보다 컸다({pe}).",
            "promise_link": f"상위 10종목의 기여도가 −2.8%p로 대부분을 차지해 집중 투자가 성과를 좌우했다({pe}).",
            "evidence_ids": [pe]}


def _brief(s, prompt):
    assert "보수 차감 후 총수익률 기준" in prompt  # 펀드 모드 브리프 지시문
    sig, last = s.signals[0], s.signals[-1]
    ceid = s.checks["evidence_id"]
    status = {"A1": "WEAKENED", "A2": "BROKEN", "A3": "HOLDS", "A4": "UNVERIFIABLE", "A5": "UNVERIFIABLE"}
    s.call("submit_brief", {
        "overall": {"recommendation": "REVIEW", "headline": "주식 비중이 약속 아래로 내려가 심층 점검 상정을 권고한다.",
                    "summary": f"주식 비중이 79.0%로 투자설명서의 80% 기준 아래였다({ceid})."},
        "assumption_status": [{"assumption_id": a, "status": st, "summary": f"설명이다({ceid}).", "evidence_ids": [ceid]}
                              for a, st in status.items()],
        "top_signals": [{"signal_id": sig["id"], "headline": "신호 제목이다", "assumption_ids": ["A1"], "direction": "CONTRADICTS",
                         "why_it_matters": "중요한 이유다.", "evidence_ids": sig["evidence_ids"], "redteam": "UPHOLD",
                         "redteam_note": "반대 측 메모다.", "review_question": "이 변화는 매매와 주가 변동 가운데 어느 쪽 때문인가?",
                         "review_evidence_id": sig["evidence_ids"][0]}],
        "discarded": [{"signal_id": last["id"], "reason": "약속과 무관하다."}],
        "changes_since_last": [],
        "performance": _performance_text(s.perf["evidence_id"]),
        "ddq_questions": [
            {"question": "보유 종목이 혁신 주제와 맞는지 판단한 기준을 설명해 주십시오.", "priority": "must", "assumption_id": "A4",
             "signal_id": "", "reason": "공개 자료로 확인할 수 없다.", "catch_all": False},
            {"question": "운용 인력의 변동이 있었는지 알려 주십시오.", "priority": "should", "assumption_id": "A5",
             "signal_id": "", "reason": "공개 자료로 확인할 수 없다.", "catch_all": False},
            {"question": "이번 질문에서 다루지 않았지만 당사가 알아야 할 변화가 있으면 알려 주십시오.", "priority": "should",
             "assumption_id": "", "signal_id": "", "reason": "묻지 않은 것을 확인한다.", "catch_all": True}]})


def test_cli_fund_mode_runs_the_pipeline_on_fund_source_with_prospectus_thesis(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # demo_runs 가 없는 곳에서(지난 점검이 섞이지 않게)
    backend = ScriptedBackend({"decomposer": [_decompose], "investigator": [_investigate, _brief], "redteam": [_redteam]})
    result = run.main(["--mode", "fund", "--source", "fixture", "--fixture-dir", str(FX), "--fund", "SINV",
                       "--out", str(tmp_path / "runs")], backend=backend)
    assert result["status"] == "completed", result["error"]
    assert backend.opened == ["decomposer", "investigator", "redteam"]
    assert backend.systems["investigator"] == agents.FUND_INVESTIGATOR and backend.systems["redteam"] == agents.FUND_REDTEAM
    inp = result["input"]
    assert inp["mode"] == "fund" and inp["manager"] == "Sample Innovation ETF(SINV)"
    assert inp["fund"] == {"query": "SINV", "label": "Sample Innovation ETF(SINV)", "series_id": ETF, "name": "Sample Innovation ETF",
                           "registrant_name": "SAMPLE ETF TRUST", "registrant_cik": 9990501, "class_id": "C000999501", "ticker": "SINV"}
    assert inp["thesis"].startswith("Investment Objective: The Fund seeks long-term growth of capital.")
    assert inp["thesis_source"]["kind"] == "prospectus" and inp["thesis_source"]["form"] == "497K"
    assert inp["thesis_source"]["filing_date"] == "2025-10-28" and inp["thesis_source"]["source_url"]
    assert result["thesis_bias_flags"][0]["quote"] == "these transformative companies will deliver best-in-class growth"
    assert result["focus"]["series_id"] == ETF and result["source"]["synthetic"] is True
    assert result["grounding"]["pass"] is True and result["brief"]["overall"]["recommendation"] == "REVIEW"
    assert result["skills"] == agents.skills_used("fund")
    types = {e["type"] for e in result["evidence"]}
    assert set(FUND_TYPES) | {"filing", "compare", "checks", "assumptions", "nport"} <= types  # 신호 선별이 자금 흐름·수익률도 읽는다
    filing = next(e for e in result["evidence"] if e["type"] == "filing" and e["data"]["period"] == NEW)
    assert filing["title"] == f"{NEW} 기준 N-PORT 보유내역" and filing["data"]["deadline_rule"] == "보고 기준일 + 60일(N-PORT)"
    assert filing["data"]["asset_mix"]["equity_share"] == 0.79 and "report_type" not in filing["data"]
    # 성과 구획: 코드가 만든 수치(수익률 비교·요인·한계)와 브리프의 성과 해석이 결과에 함께 남는다
    perf = result["performance"]
    assert perf["data"]["returns"]["trailing_12m"]["excess_return_pct"] == -0.2786
    assert perf["data"]["attribution"]["available"] is True and perf["display"]["chart"]
    assert perf["interpretation"]["summary"].startswith("최근 12개월(2025-06~2026-05) 수익률은 −3.7%")
    assert result["brief"]["performance"]["evidence_ids"] == [perf["evidence_id"]]
    assert any(m["field"].startswith("성과 해석") for m in result["grounding"].get("matches") or []) or \
        result["grounding"]["numbers_checked"] >= 9
    saved = json.loads((tmp_path / "runs" / f"{result['run_id']}.json").read_text(encoding="utf-8"))
    assert saved["events"][0]["title"] == "① 펀드의 약속 → 가정 분해"
    assert run.verify_integrity(saved["events"], saved["result"]["integrity"]) is True


def test_cli_fund_mode_input_errors(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)

    class NoModel:
        name, model = "none", None

        @asynccontextmanager
        async def session(self, **kw):
            raise AssertionError("모델 세션을 열면 안 된다")
            yield  # pragma: no cover

    for argv, msg in ((["--mode", "fund"], "대상 펀드(티커 또는 시리즈 ID)가 필요"),
                      (["--mode", "fund", "--fund", "NOPE"], "찾지 못했습니다"),
                      (["--mode", "fund", "--fund", "Sample Innovation"], "약속 문구나 투자 논리를 함께"),
                      (["--thesis", "t"], "운용사명(--manager)이 필요")):
        with pytest.raises(SystemExit):
            run.main(["--source", "fixture", "--fixture-dir", str(FX), *argv, "--out", str(tmp_path / "runs")], backend=NoModel())
        assert msg in capsys.readouterr().err, argv
    # 이름만 주면 투자 논리와 함께일 때만 시작한다(시리즈는 조사 에이전트가 펀드 검색으로 정한다)
    inv = run.build_fund_investigation("Sample Innovation", "혁신 기업에 집중한다는 논리", source="fixture", fixture_dir=FX)
    assert inv.source.fund is None and inv.thesis_source == {"kind": "user"}
    assert "시리즈가 아직 정해지지 않았다" in agents.prompt_decompose(inv)
    assert run.fund_input(inv) == {"query": "Sample Innovation", "label": "Sample Innovation"}


def test_server_run_request_accepts_fund_mode(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    import diligent.server as server

    monkeypatch.setattr(server, "RUNS", tmp_path)
    monkeypatch.setattr(server, "FUND_FIXTURE_DIR", str(FX))
    monkeypatch.delenv("DILIGENT_PUBLIC_PORT", raising=False)
    monkeypatch.delenv("DILIGENT_MAX_ACTIVE_RUNS", raising=False)
    started = []

    async def fake_execute(inv, backend, rec, out_dir, run_id=None):
        started.append((inv, dict(rec.meta)))
        return {}

    monkeypatch.setattr(server, "execute", fake_execute)
    c = TestClient(server.app)
    r = c.post("/api/runs", json={"mode": "fund", "source": "fixture"})
    assert r.status_code == 400 and "대상 펀드" in r.json()["detail"]
    r = c.post("/api/runs", json={"mode": "manager", "thesis": "t"})
    assert r.status_code == 422 and "운용사명(manager)" in r.json()["detail"]
    r = c.post("/api/runs", json={"mode": "fund", "fund": "SINV", "source": "fixture"})
    assert r.status_code == 200 and r.json()["run_id"]
    for _ in range(50):
        if started:
            break
        time.sleep(0.05)
    inv, meta = started[0]
    assert isinstance(inv, FundInvestigation) and inv.thesis_source["form"] == "497K"
    assert meta["mode"] == "fund" and meta["manager"] == "Sample Innovation ETF(SINV)" and meta["fund"]["series_id"] == ETF
    assert meta["thesis_source"]["filing_date"] == "2025-10-28" and meta["synthetic"] is True
    asyncio.run(asyncio.sleep(0))


def test_server_fund_search_finds_series_by_ticker_and_name(monkeypatch):
    from fastapi.testclient import TestClient

    import diligent.server as server

    monkeypatch.setattr(server, "FUND_FIXTURE_DIR", str(FX))
    monkeypatch.setattr(server, "_FUND_FINDERS", {})
    monkeypatch.delenv("DILIGENT_PUBLIC_PORT", raising=False)
    c = TestClient(server.app)
    by_ticker = c.get("/api/funds/search", params={"q": "SGRIX", "source": "fixture"}).json()
    assert [x["series_id"] for x in by_ticker["candidates"]] == [GROWTH] and by_ticker["synthetic"] is True
    assert by_ticker["candidates"][0]["tickers"] == ["SGRAX", "SGRIX"]
    by_name = c.get("/api/funds/search", params={"q": "Sample Innovation", "source": "fixture"}).json()
    assert [x["series_id"] for x in by_name["candidates"]] == [ETF, GROWTH]
    assert c.get("/api/funds/search", params={"q": "S"}).json()["candidates"] == []


# ================================================================ 성과와 요인(fund_performance)
def test_return_window_math_counts_beats_and_uses_common_months_when_benchmark_lags():
    fund = {"2026-01": 0.10, "2026-02": -0.05, "2026-03": 0.02}
    bench = {"2026-01": 0.05, "2026-02": 0.01}
    s = fperf.window_stats(fund, bench, fperf.months_after("2025-12-31", "2026-03-31"))
    assert (s["start_month"], s["end_month"], s["months"]) == ("2026-01", "2026-03", 3)
    assert s["fund_return_pct"] == pytest.approx(1.10 * 0.95 * 1.02 - 1, abs=1e-4) and s["benchmark_return_pct"] is None
    assert s["months_compared"] == 2 and s["months_beat"] == 1 and s["benchmark_missing_months"] == ["2026-03"]
    assert s["common"]["excess_return_pct"] == pytest.approx(1.10 * 0.95 - 1.05 * 1.01, abs=1e-4)
    assert fperf.months_after("2026-01-30", "2026-04-30") == ["2026-02", "2026-03", "2026-04"]  # 회계 분기(1·4·7·10월 말)
    g = fperf.growth_series(fund, bench)
    assert [r["benchmark_index"] is None for r in g] == [False, False, True] and g[-1]["fund_index"] == pytest.approx(1.0659, abs=1e-4)


def test_attribution_identity_and_coverage_gate():
    def raw(ret, sectors):
        return {"covered_return": ret, "sectors": [{"sector_key": k, "sector": k, "covered_weight": w, "return": r} for k, w, r in sectors]}

    f = raw(0.04, [("tech", 0.6, 0.06), ("bank", 0.4, 0.01)])
    b = raw(0.02, [("tech", 0.3, 0.05), ("bank", 0.5, 0.00), ("energy", 0.2, 0.025)])
    a = fperf.attribution_block(f, b)
    assert a["available"] and a["allocation_pp"] + a["selection_pp"] == pytest.approx(0.04 - 0.02, abs=2e-4)
    tech = next(x for x in a["by_sector"] if x["sector_key"] == "tech")
    assert tech["allocation_pp"] == pytest.approx((0.6 - 0.3) * (0.05 - 0.02), abs=1e-4)
    assert tech["selection_pp"] == pytest.approx(0.6 * (0.06 - 0.05), abs=1e-4)
    gated = fperf.attribution_block(raw(0.04, [("unclassified", 0.5, 0.02), ("tech", 0.5, 0.06)]), b)
    assert not gated["available"] and "80%" in gated["reason"]
    assert fperf.attribution_block(f, None, unavailable="기준일이 다름")["reason"] == "기준일이 다름"
    assert fperf.match_period(["2026-03-31", "2026-06-30"], "2026-07-01") == "2026-06-30"
    assert fperf.match_period(["2026-03-31", "2026-06-30"], "2026-07-31") is None


def test_prospectus_benchmark_indexes_map_to_index_etfs():
    text = ("Principal Risks ... uses the S&P 500 Growth Index as a reference. Performance. The table shows how the Fund's average "
            "annual returns compare with those of the S&P 500 Index and the MSCI World Index.")
    assert fperf.prospectus_indexes(text) == ["S&P 500 Index", "MSCI World Index"]  # 성과 구획 앞의 지수 이름은 보지 않는다
    assert fperf.index_etf("Russell 1000 Growth Index") == ("IWF", "Russell 1000 Growth Index")
    assert fperf.index_etf("S&P 500 Index") == ("IVV", "S&P 500 Index") and fperf.index_etf("Nikkei 225") is None
    inv = _inv()
    cfg = inv._benchmark_config()  # 가상 데이터의 투자설명서는 S&P 500 Index 를 비교 지수로 적었다(기본 벤치마크 IVV 와 같음)
    assert cfg["matched_index"] == "S&P 500 Index" and "기본 벤치마크와 같음" in cfg["selection"]


def test_prospectus_indexes_read_the_returns_table_even_after_long_risk_text():
    # 요약 투자설명서: 'performance' 가 앞쪽(보수·회전율 설명)에 먼저 나오고, 성과 표는 긴 위험 설명 뒤에 있다
    text = ("Portfolio turnover may affect the Fund's performance. " + "Principal risk text. " * 600
            + "Average Annual Total Returns as of December 31, 2024 1 Year Returns Before Taxes 8.36 % "
              "S&P 500 Index (reflects no deduction for fees) 25.02 % MSCI World Index (reflects no deduction) 18.67 %")
    assert fperf.prospectus_indexes(text) == ["S&P 500 Index", "MSCI World Index"]
    # 좁은 지수 이름만 두 번 나오면 넓은 지수(S&P 500)로 세지 않는다
    narrow = "Average annual total returns compare with the S&P 500 Growth Index. The S&P 500 Growth Index is ..."
    assert fperf.prospectus_indexes(narrow) == ["S&P 500 Growth Index"]


def test_index_fund_is_not_compared_with_itself(monkeypatch):
    inv = _inv()
    target = inv.target_series_id
    monkeypatch.setattr(inv.source, "prospectus_indexes", lambda: ["CRSP US Large Cap Growth Index"])
    monkeypatch.setattr(inv.source, "resolve_fund_series", lambda key: (inv.source.fund, None))
    cfg = inv._benchmark_config()
    assert inv.source.fund.series_id == target and cfg["id"] != target and cfg["matched_index"] is None
    assert "CRSP US Large Cap Growth Index는 이 펀드가 따르는 지수 자체라" in cfg["selection"]
    assert "추종 차이" in cfg["selection"]


def test_fund_performance_tool_builds_returns_drivers_attribution_and_caveats():
    inv = _inv()
    out = _tools(inv)["fund_performance"].handler(ARGS)
    assert inv.store.get(out["evidence_id"]).type == "fund_performance"
    r = out["returns"]
    assert r["window"]["months"] == 3 and r["window"]["benchmark_missing_months"] == ["2026-06"]
    assert r["window"]["common"]["months"] == 2 and r["trailing_12m"]["months_beat"] == 2
    assert (r["trailing_12m"]["start_month"], r["trailing_12m"]["end_month"]) == ("2025-06", "2026-05")
    assert r["quarters_compared"] == 3 and r["quarters_beat"] == 0
    d = out["drivers"]
    assert d["covered_return_pct"] == pytest.approx(-0.0316, abs=1e-4) and len(d["top_detractors"]) == 5
    assert out["reported_vs_estimate"]["reported_return_pct"] == pytest.approx(-0.0309, abs=1e-4)
    a = out["attribution"]
    assert a["available"] and a["benchmark_holdings"]["period_old"] == OLD
    assert a["allocation_pp"] + a["selection_pp"] == pytest.approx(a["estimated_excess_pp"], abs=2e-4)
    assert out["concentration"]["top_n"] == 10 and out["coverage"]["cash_like_share"] == 0.19
    assert any("보수 차감 후" in c for c in out["caveats"]) and any("현금성 자산" in c for c in out["caveats"])
    assert "매수·매도 판단의 근거가 아니다" in out["note"]
    disp = inv.store.get(out["evidence_id"]).display
    assert disp["chart"][-1]["month"] == "2026-06" and disp["chart"][-1]["benchmark_index"] is None
    with pytest.raises(ToolInputError, match="앞서야"):
        _tools(inv)["fund_performance"].handler({**ARGS, "period_old": NEW, "period_new": OLD})


def test_attribution_is_skipped_with_a_reason_when_benchmark_holdings_dates_differ():
    inv = _inv()
    out = _tools(inv)["fund_performance"].handler({"series_id": ETF, "period_old": "2025-06-30", "period_new": "2025-09-30"})
    a = out["attribution"]
    assert not a["available"] and "공개 보유 종목 기준일" in a["reason"] and "재지 않음" in a["reason"]
    assert any("공개 보유 종목 기준일" in c for c in out["caveats"])


def test_brief_requires_a_grounded_performance_section_in_fund_mode():
    inv = _inv()
    inv.submit_assumptions({"assumptions": _asm(), "thesis_bias_flags": []})
    t = _tools(inv)
    t["fund_profile"].handler({"series_id": ETF})
    ceid = t["evaluate_assumptions"].handler({**ARGS, "crd": 999501})["evidence_id"]
    signals = t["screen_signals"].handler({**ARGS, "crd": 999501})["signals"]
    inv.plans.append({"agent": "investigator", "change": False, "text": "계획"})
    t["submit_assessment"].handler({"judgments": [{"signal_id": s["id"], "assumption_ids": [], "label": "IRRELEVANT", "magnitude": 0.1,
                                                  "confidence": 0.5, "rationale": "r"} for s in signals], "investigation_summary": "s"})
    inv.submit_verdicts({"verdicts": [{"signal_id": s["id"], "verdict": "UPHOLD", "checks_performed": ["⑨"], "argument": "a",
                                       "evidence_ids": s["evidence_ids"]} for s in signals]})
    status = {"A1": "WEAKENED", "A2": "BROKEN", "A3": "HOLDS", "A4": "UNVERIFIABLE", "A5": "UNVERIFIABLE"}
    brief = {"overall": {"recommendation": "REVIEW", "headline": "주식 비중이 약속 아래로 내려가 심층 점검 상정을 권고한다.",
                         "summary": f"요약이다({ceid})."},
             "assumption_status": [{"assumption_id": a, "status": st, "summary": f"설명({ceid}).", "evidence_ids": [ceid]}
                                   for a, st in status.items()],
             "top_signals": [], "discarded": [{"signal_id": s["id"], "reason": "무관하다."} for s in signals], "changes_since_last": [],
             "ddq_questions": [
                 {"question": "주제 판단 기준을 설명해 주십시오.", "priority": "must", "assumption_id": "A4", "signal_id": "", "reason": "r"},
                 {"question": "운용 인력 변동을 알려 주십시오.", "priority": "must", "assumption_id": "A5", "signal_id": "", "reason": "r"},
                 {"question": "알아야 할 변화가 있으면 알려 주십시오.", "priority": "should", "assumption_id": "", "signal_id": "",
                  "reason": "r", "catch_all": True}]}
    assert "performance" in t["submit_brief"].schema["required"]
    with pytest.raises(ToolInputError, match="성과 해석"):
        t["submit_brief"].handler(json.loads(json.dumps(brief)))
    with pytest.raises(ToolInputError, match="성과와 요인 근거"):
        t["submit_brief"].handler({**json.loads(json.dumps(brief)), "performance": {**_performance_text(ceid), "evidence_ids": [ceid]}})
    pe = t["fund_performance"].handler(ARGS)["evidence_id"]
    wrong = _performance_text(pe)
    wrong["summary"] = wrong["summary"].replace("27.9%p", "31.5%p")
    with pytest.raises(ToolInputError, match="성과 해석 성과 요약의 '31.5%p'"):
        t["submit_brief"].handler({**json.loads(json.dumps(brief)), "performance": wrong})
    ok = t["submit_brief"].handler({**json.loads(json.dumps(brief)), "performance": _performance_text(pe)})
    assert ok["accepted"] and ok["grounding"]["pass"] is True and ok["grounding"]["numbers_checked"] >= 9
    assert inv.performance_section()["evidence_id"] == pe and inv.performance_section()["interpretation"]["drivers"]
