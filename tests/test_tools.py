from datetime import date
from pathlib import Path

import pytest

from diligent.grounding import check_texts, extract_numbers
from diligent.sources import FixtureSource
from diligent.tools import Investigation, ToolInputError

FX = Path(__file__).parent / "fixtures" / "dev_manager"
CIK, CRD = 9990001, 999001
ASSUMPTIONS = [
    {"id": "A1", "statement": "40~60종목 집중 포트폴리오", "metric": "n_equity_positions", "operator": "between",
     "threshold": 40, "threshold_high": 60, "importance": 4, "evidence_needed": "13F 종목 수"},
    {"id": "A2", "statement": "연 회전율 30% 이하", "metric": "annualized_turnover", "operator": "<=",
     "threshold": 0.30, "threshold_high": None, "importance": 4, "evidence_needed": "회전율"},
    {"id": "A3", "statement": "파생상품 미사용", "metric": "option_rows", "operator": "==",
     "threshold": 0, "threshold_high": None, "importance": 3, "evidence_needed": "옵션 행"},
    {"id": "A4", "statement": "핵심 PM 유지", "metric": "qualitative", "operator": "none",
     "threshold": None, "threshold_high": None, "importance": 5, "evidence_needed": "인력 변동"},
]


@pytest.fixture
def inv():
    return Investigation(source=FixtureSource(FX), manager_query="Sample Value", thesis="t")


def test_search_marks_13f_filer(inv):
    r = inv.search_manager({"name": "Sample Value"})
    filer = [e for e in r["edgar_entities"] if e["filings_13f"] > 0]
    assert [e["cik"] for e in filer] == [CIK]
    assert r["iapd_firms"][0]["crd"] == CRD


def test_as_of_hides_future_filings():
    inv = Investigation(source=FixtureSource(FX), manager_query="x", thesis="t", as_of=date(2026, 6, 1))
    periods = [q["period"] for q in inv.list_quarters({"cik": CIK})["quarters"]]
    assert "2026-06-30" not in periods
    q1 = next(q for q in inv.list_quarters({"cik": CIK})["quarters"] if q["period"] == "2026-03-31")
    assert q1["amendments"] == []  # 정정 공시(6/2 접수)도 아직 보이면 안 됨
    with pytest.raises(ToolInputError):
        inv.compare_quarters({"cik": CIK, "period_old": "2026-03-31", "period_new": "2026-06-30"})


def test_assumption_checks_and_signals(inv):
    inv.submit_assumptions({"assumptions": ASSUMPTIONS})
    args = {"cik": CIK, "period_old": "2026-03-31", "period_new": "2026-06-30", "crd": CRD}
    checks = {c["assumption_id"]: c["status"] for c in inv.evaluate_assumptions(args)["checks"]}
    assert checks == {"A1": "FAIL", "A2": "FAIL", "A3": "FAIL", "A4": "NOT_MEASURABLE"}
    sig = inv.screen_signals(args)["signals"]
    codes = [s["code"] for s in sig]
    # A1(종목 수)은 기존 '보유 종목 수 급변' 신호에 연결되고, A2(회전율)·A3(옵션)은 별도 신호
    assert codes.count("ASSUMPTION_CHECK_FAIL") == 2 and "LATE_FILING" in codes
    # 같은 호출을 반복해도 신호가 중복되지 않음
    assert len(inv.screen_signals(args)["signals"]) == len(sig)


def test_submit_validation(inv):
    with pytest.raises(ToolInputError):
        inv.submit_assumptions({"assumptions": [{**ASSUMPTIONS[0], "metric": "sharpe_ratio"}]})
    inv.submit_assumptions({"assumptions": ASSUMPTIONS})
    args = {"cik": CIK, "period_old": "2026-03-31", "period_new": "2026-06-30", "crd": CRD}
    inv.evaluate_assumptions(args)
    sig = inv.screen_signals(args)["signals"]
    j = [{"signal_id": s["id"], "assumption_ids": ["A1"], "label": "CONTRADICTS", "magnitude": 0.5,
          "confidence": 0.5, "rationale": "r", "evidence_ids": ["E999"]} for s in sig]
    with pytest.raises(ToolInputError, match="존재하지 않는 근거"):
        inv.submit_assessment({"judgments": j, "investigation_summary": ""})
    for x in j:
        x["evidence_ids"] = sig[0]["evidence_ids"]
    with pytest.raises(ToolInputError, match="판정하지 않은 신호"):
        inv.submit_assessment({"judgments": j[:1], "investigation_summary": ""})
    assert inv.submit_assessment({"judgments": j, "investigation_summary": ""})["accepted"]


def test_brief_grounding_rejects_made_up_numbers(inv):
    inv.submit_assumptions({"assumptions": ASSUMPTIONS})
    args = {"cik": CIK, "period_old": "2026-03-31", "period_new": "2026-06-30", "crd": CRD}
    cmp = inv.compare_quarters(args)
    inv.evaluate_assumptions(args)
    inv.screen_signals(args)
    e = cmp["evidence_id"]
    status = [{"assumption_id": a["id"], "status": "WEAKENED", "summary": "s", "evidence_ids": [e]} for a in ASSUMPTIONS]
    n_new = cmp["n_equity_positions"]["new"]
    brief = {"overall": {"recommendation": "REVIEW", "summary": f"보유 종목이 {n_new}개로 늘고 회전율이 87.3%로 급등"},
             "assumption_status": status, "top_signals": [], "discarded": [], "ddq_questions": []}
    with pytest.raises(ToolInputError, match="87.3%"):
        inv.submit_brief(brief)
    ann = round(cmp["annualized_turnover"] * 100, 1)
    brief["overall"]["summary"] = f"보유 종목이 {n_new}개로 늘고 연환산 회전율이 {ann}%로 급등(상위 10종목 비중 하락)"
    r = inv.submit_brief(brief)
    assert r["accepted"] and r["grounding"]["pass"]


def test_extract_numbers_skips_ids_dates_structural():
    nums = [v for _, v, _ in extract_numbers("E3과 S12에 따르면 2026-06-30 분기 상위 10종목 비중은 32.9%, 2분기 연속, 71종목")]
    assert nums == [32.9, 71.0]


def test_check_texts_money_units():
    g = check_texts({"a": "보유액이 24.6억 달러에서 $2.11B로"}, [2_460_000_000.0, 2_113_000_000.0])
    assert g["pass"], g


def test_compare_lists_option_positions(inv):
    v = inv.compare_quarters({"cik": CIK, "period_old": "2026-03-31", "period_new": "2026-06-30"})
    assert v["option_positions_old"] == []
    assert v["option_positions_new"][0]["put_call"] == "Put"


def test_assumption_fail_links_to_existing_signal_instead_of_duplicating(inv):
    inv.mandate = {"allow_options": False}
    inv.submit_assumptions({"assumptions": ASSUMPTIONS})
    args = {"cik": CIK, "period_old": "2026-03-31", "period_new": "2026-06-30", "crd": CRD}
    inv.evaluate_assumptions(args)
    sig = inv.screen_signals(args)["signals"]
    pos = [s for s in sig if s["code"] == "POSITION_COUNT_SHIFT"][0]
    assert pos["facts"]["breached_assumptions"] == ["A1"] and pos["severity_hint"] == "high"
    opt = [s for s in sig if s["code"] == "MANDATE_BREACH" and s["facts"]["rule"] == "allow_options"][0]
    assert opt["facts"]["breached_assumptions"] == ["A3"]
    fails = [s for s in sig if s["code"] == "ASSUMPTION_CHECK_FAIL"]
    assert [s["facts"]["assumption_id"] for s in fails] == ["A2"]  # 회전율은 일반 신호(35%/분기) 미달이라 별도 신호


def test_form_names_are_not_numbers():
    assert extract_numbers("13F-HR과 13(f) 증권, Form ADV Part 2 기준 보유 71종목") == [("71", 71.0, "")]


def test_quoted_evidence_strings_are_not_checked():
    g = check_texts({"a": "FICTIONAL HOLDINGS 48 INC 비중 4.9%"}, [0.049], ["FICTIONAL HOLDINGS 48 INC"])
    assert g["pass"] and g["numbers_checked"] == 1
    assert not check_texts({"a": "FICTIONAL HOLDINGS 48 INC 비중 4.9%"}, [0.049])["pass"]
