"""데이터 도구: 브로셔·핵심 인력(adv_brochure), 등록 펀드 후보(fund_flows_search), 등록 펀드 자금 유출입(fund_flows)과 새 가정 지표."""

from datetime import date
from pathlib import Path

import pytest

from diligent.analytics import METRIC_SPECS, criterion_text, metric_text
from diligent.sources import FixtureSource
from diligent.tools import METRICS, Investigation, ToolInputError

FX = Path(__file__).parent / "fixtures" / "dev_manager"
CIK, CRD = 9990001, 999001
ARGS = {"cik": CIK, "period_old": "2026-03-31", "period_new": "2026-06-30", "crd": CRD}


def _inv(**kw):
    return Investigation(source=FixtureSource(FX), manager_query="Sample Value", thesis="t", **kw)


def _asm(aid, metric, operator, threshold, label=None):
    return {"id": aid, "label": label or f"가정 {aid}", "statement": "s", "metric": metric, "operator": operator,
            "threshold": threshold, "threshold_high": None, "importance": 3, "evidence_needed": "e"}


def test_adv_brochure_evidence_data_and_display():
    inv = _inv()
    r = inv.adv_brochure({"crd": CRD})
    assert (r["brochure_date"], r["filed_date"], r["point_in_time"], r["part2b_included"]) == ("2026-03-28", "2026-03-28", True, True)
    assert [p["name"] for p in r["key_personnel"]] == ["Alex A. Sample", "Casey C. Sample"]
    assert r["personnel_changes"] == {"compared_with": "2025-03-27", "added": [], "removed": ["Riley D. Sample"]}
    assert (r["key_person_departures"], r["strategy_similarity"]) == (1, 1.0)
    assert r["aum"]["total_usd"] == 2_650_000_000 and r["previous"]["aum"]["total_usd"] == 2_445_000_000
    assert "Riley D. Sample" in r["material_changes"] and "display" not in r and "material_changes_full" not in r
    ev = inv.store.get(r["evidence_id"])
    assert (ev.type, ev.kind, ev.title) == ("brochure", "adviser", "운용사 브로셔·핵심 인력: SAMPLE VALUE PARTNERS LLC")
    assert ev.url == "https://adviserinfo.sec.gov/firm/summary/999001"  # 가상 데이터에는 IAPD 브로셔 링크가 없다
    assert ev.display["previous"]["people"][1]["name"] == "Riley D. Sample" and ev.display["documents"][0]["source_url"].startswith("fixture://")
    assert inv.adv_brochure({"crd": CRD})["evidence_id"] == r["evidence_id"]  # 같은 운용사는 근거 하나
    missing = _inv().adv_brochure({"crd": 123})
    assert missing["documents"] == [] and missing["note"].startswith("이 운용사의 브로셔를 찾지 못했다")


def test_brochure_as_of_uses_the_version_public_at_that_time():
    r = _inv(as_of=date(2025, 12, 31)).adv_brochure({"crd": CRD})
    assert (r["filed_date"], r["point_in_time"], r["key_person_departures"]) == ("2025-03-27", True, None)
    assert "Riley D. Sample" in [p["name"] for p in r["key_personnel"]]
    assert any("기준일(2025-12-31) 뒤에 제출된 것은 쓰지 않고" in n for n in r["notes"])


def test_fund_search_then_flows_and_unknown_series_is_rejected():
    inv = _inv()
    with pytest.raises(ToolInputError, match="펀드 후보 검색이 돌려준 시리즈가 아닙니다"):
        inv.fund_flows({"series": "S000999001"})  # 검색 전에는 기억하거나 짐작한 시리즈를 쓸 수 없다
    s = inv.fund_flows_search({"name": "Sample Value Partners"})
    assert [c["series_id"] for c in s["candidates"]] == ["S000999001", "S000999002"]  # 이름이 다른 남의 ETF 는 나오지 않는다
    assert s["candidates"][0] == {"series_id": "S000999001", "series_name": "Sample Value Fund",
                                  "registrant_name": "SAMPLE VALUE PARTNERS FUNDS TRUST", "tickers": ["SVPFX", "SVPIX"], "classes": 2}
    assert inv.store.get(s["evidence_id"]).type == "fund_search" and "브로셔" in s["hint"]
    f = inv.fund_flows({"series": "svpfx", "quarters": 4})  # 검색 결과의 티커도 받는다
    assert (f["series_id"], f["series_name"], f["tickers"]) == ("S000999001", "Sample Value Fund", ["SVPFX", "SVPIX"])
    assert [q["period_end"] for q in f["quarters"]] == ["2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30"]
    assert [q["net_flow_ratio"] for q in f["quarters"]] == [-0.0248, -0.0289, -0.0857, -0.1192]
    assert f["calendar_quarters"][-1]["quarter_end"] == "2026-06-30" and f["calendar_quarters"][-1]["same_as_fund_quarter"] is True
    assert "별도 운용 계좌" in f["scope"] and "calendar_quarters" in f["note"] and "display" not in f
    ev = inv.store.get(f["evidence_id"])
    assert (ev.type, ev.kind, ev.title) == ("nport", "filing", "등록 펀드 자금 유출입: Sample Value Fund")
    assert len(ev.display["months"]) == 15 and ev.display["replaced"][0]["form"] == "NPORT-P" and ev.url.endswith("0009990002-26-000007")
    assert ev.derived_from == [] and ev.fetched_at == "2026-11-10T00:00:00+00:00"
    with pytest.raises(ToolInputError, match="3개까지"):
        inv.fund_flows({"series": "S000999001,S000999002,SVPFX,SVPIX"})


def test_fund_flows_respects_as_of():
    inv = _inv(as_of=date(2026, 6, 1))
    inv.fund_flows_search({"name": "Sample Value"})
    f = inv.fund_flows({"series": "S000999001", "quarters": 2})
    assert [(q["period_end"], q["form"], q["net_flow_usd"]) for q in f["quarters"]] == [
        ("2025-12-31", "NPORT-P", -41_000_000), ("2026-03-31", "NPORT-P", -117_000_000)]
    assert f["as_of"] == "2026-06-01"


def test_new_metrics_are_selectable_and_measured_from_the_new_evidence():
    for key in ("fund_net_flow_ratio", "key_person_departures"):
        assert key in METRICS and METRIC_SPECS[key]["unit"] in ("%", "건")
    assert "등록 펀드(뮤추얼 펀드·ETF) 한 개" in METRIC_SPECS["fund_net_flow_ratio"]["definition"]
    assert "별도 운용 계좌" in METRIC_SPECS["fund_net_flow_ratio"]["definition"]
    assert metric_text("key_person_departures", 1) == "1건" and criterion_text("key_person_departures", "==", 0) == "0건"
    assert metric_text("fund_net_flow_ratio", -0.1192) == "−11.9%"
    inv = _inv()
    inv.assumptions = [_asm("A1", "fund_net_flow_ratio", ">=", -0.05), _asm("A2", "key_person_departures", "==", 0)]
    before = {c["assumption_id"]: c for c in inv.evaluate_assumptions(ARGS)["checks"]}
    assert before["A1"]["status"] == "NOT_MEASURABLE"  # 펀드를 고르기 전에는 잴 수 없다
    assert (before["A2"]["status"], before["A2"]["value_text"]) == ("FAIL", "1건")
    inv.fund_flows_search({"name": "Sample Value"})
    f = inv.fund_flows({"series": "S000999001"})
    rows = {c["assumption_id"]: c for c in inv.evaluate_assumptions(ARGS)["checks"]}
    assert (rows["A1"]["status"], rows["A1"]["value"], rows["A1"]["value_text"]) == ("FAIL", -0.1192, "−11.9%")
    assert f["evidence_id"] in rows["A1"]["evidence_ids"]
    brochure_ev = next(e["id"] for e in inv.store.all() if e["type"] == "brochure")
    assert brochure_ev in rows["A2"]["evidence_ids"]
    no_crd = {k: v for k, v in ARGS.items() if k != "crd"}
    assert {c["assumption_id"]: c["status"] for c in inv.evaluate_assumptions(no_crd)["checks"]}["A2"] == "NOT_MEASURABLE"


def test_new_tools_are_registered_for_investigator_and_redteam():
    inv = _inv()
    for role in ("investigator", "redteam"):
        names = [t.name for t in inv.specs(role)]
        assert {"adv_brochure", "fund_flows_search", "fund_flows"} <= set(names), role
    spec = next(t for t in inv.specs("investigator") if t.name == "fund_flows")
    assert spec.schema["required"] == ["series"] and "펀드 후보 검색" in spec.description
    assert next(t for t in inv.specs("investigator") if t.name == "adv_brochure").schema["required"] == ["crd"]
