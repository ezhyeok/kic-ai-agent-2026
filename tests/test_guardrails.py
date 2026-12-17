"""판정 안정 장치(diligent/guardrails.py): 경계값 표시·훼손 반려, 권고 기준표와 규칙과 다른 권고의 이유."""

import pytest

from diligent import guardrails as g
from diligent.tools import Investigation, ToolInputError
from diligent.sources import FixtureSource
from tests.test_tools import ARGS, ASSUMPTIONS, FX


def test_near_threshold_rules():
    assert g.near_threshold("<=", 0.205, 0.20, unit="%") and g.near_threshold("<=", 0.195, 0.20, unit="%")
    assert not g.near_threshold("<=", 0.22, 0.20, unit="%") and not g.near_threshold("<=", 0.17, 0.20, unit="%")
    assert g.near_threshold("between", 26, 15, 25, unit="개") and not g.near_threshold("between", 20, 15, 25, unit="개")
    assert g.near_threshold(">=", 0.79, 0.80, unit="%")
    # 좁은 범위: 경계는 범위 너비의 10%까지(490~520개면 ±3개). 한가운데 값(505)은 경계가 아니다(VOO 재점검 2026-12-05)
    assert not g.near_threshold("between", 505, 490, 520, unit="개") and g.near_threshold("between", 518, 490, 520, unit="개")
    assert not g.near_threshold("between", 117, 80, 130, unit="개")
    # 공시 그대로의 값(여부·건수·일수), 같음 비교, 기준 0 은 경계값을 따지지 않는다
    assert not g.near_threshold("<=", 46, 45, unit="일") and not g.near_threshold("==", 0, 0, unit="개")
    assert not g.near_threshold("<=", 0.0, 0, unit="%") and not g.near_threshold("<=", None, 0.2, unit="%")


def test_rule_recommendation_table():
    imp = {"A1": 5, "A2": 3, "A3": 4}
    assert g.rule_recommendation({"A1": "BROKEN", "A2": "HOLDS"}, imp) == "REVIEW"
    assert g.rule_recommendation({"A1": "BROKEN"}, imp, soft={"A1"}) == "WATCH"  # 경계값·운용사 전체 값만의 훼손은 심층 점검 근거 아님
    assert g.rule_recommendation({"A2": "BROKEN", "A1": "HOLDS"}, imp) == "WATCH"
    assert g.rule_recommendation({"A3": "WEAKENED"}, imp) == "WATCH"
    assert g.rule_recommendation({"A1": "UNVERIFIABLE", "A2": "HOLDS"}, imp) == "MAINTAIN"  # 확인 불가는 권고를 올리지 않는다
    assert g.rule_basis({"A1": "BROKEN", "A2": "WEAKENED"}, imp) == ["A1"] and g.steps_apart("MAINTAIN", "REVIEW") == 2


def _ready():
    inv = Investigation(source=FixtureSource(FX), manager_query="x", thesis="t")
    inv.submit_assumptions({"assumptions": [dict(a) for a in ASSUMPTIONS]})
    cmp = inv.compare_quarters(ARGS)
    out = inv.evaluate_assumptions(ARGS)
    inv.screen_signals(ARGS)
    return inv, cmp["evidence_id"], out


def _brief(eid, statuses, rec, **extra):
    return {"overall": {"recommendation": rec, "headline": "결론이다.", "summary": f"요약이다({eid}).", **extra},
            "assumption_status": [{"assumption_id": a, "status": s, "summary": f"설명이다({eid}).", "evidence_ids": [eid]}
                                  for a, s in statuses.items()],
            "top_signals": [], "discarded": [], "ddq_questions": []}


def _discard_all(inv, b):
    b["discarded"] = [{"signal_id": sid, "reason": "선정 논리와 무관하다."} for sid in inv.signals]
    return b


def test_brief_rejects_two_step_gap_and_asks_reason_for_one_step(monkeypatch):
    inv, eid, _ = _ready()
    monkeypatch.setattr(inv, "_ground_brief", lambda a: {"pass": True, "numbers_checked": 0, "numbers_unmatched": 0})
    monkeypatch.setattr(inv, "_check_no_vanishing", lambda a, v: None)
    st = {"A1": "HOLDS", "A2": "HOLDS", "A3": "HOLDS", "A4": "HOLDS"}
    with pytest.raises(ToolInputError, match="두 단계"):
        inv.submit_brief(_brief(eid, st, "REVIEW"))
    with pytest.raises(ToolInputError, match="rule_deviation_reason"):
        inv.submit_brief(_brief(eid, st, "WATCH"))
    with pytest.raises(ToolInputError, match="수치와 근거 ID 없이"):
        inv.submit_brief(_brief(eid, st, "WATCH", rule_deviation_reason="회전율이 20% 근처다."))
    reason = "핵심 운용역 확인이 끝나지 않아 한 분기 더 지켜본다."
    assert inv.submit_brief(_brief(eid, st, "WATCH", rule_deviation_reason=reason))["accepted"]
    ov = inv.brief["overall"]
    assert (ov["rule_recommendation"], ov["rule_deviation_reason"], ov["rule_basis"]) == ("MAINTAIN", reason, [])


def test_brief_same_as_rule_drops_stray_reason(monkeypatch):
    inv, eid, _ = _ready()
    monkeypatch.setattr(inv, "_ground_brief", lambda a: {"pass": True, "numbers_checked": 0, "numbers_unmatched": 0})
    monkeypatch.setattr(inv, "_check_no_vanishing", lambda a, v: None)
    st = {"A1": "WEAKENED", "A2": "HOLDS", "A3": "HOLDS", "A4": "HOLDS"}
    inv.submit_brief(_brief(eid, st, "WATCH", rule_deviation_reason="필요 없는 이유다."))
    ov = inv.brief["overall"]
    assert ov["rule_recommendation"] == "WATCH" and "rule_deviation_reason" not in ov and ov["rule_basis"] == ["A1"]


def test_near_threshold_assumption_cannot_be_broken(monkeypatch):
    inv, eid, out = _ready()
    monkeypatch.setattr(inv, "_ground_brief", lambda a: {"pass": True, "numbers_checked": 0, "numbers_unmatched": 0})
    monkeypatch.setattr(inv, "_check_no_vanishing", lambda a, v: None)
    # 가상 데이터의 회전율(A2, 기준 15% 이하)을 경계 안 값으로 만든다
    chk = next(c for c in inv.checks if c["assumption_id"] == "A2")
    chk["near_threshold"] = True
    st = {"A1": "HOLDS", "A2": "BROKEN", "A3": "HOLDS", "A4": "HOLDS"}
    with pytest.raises(ToolInputError, match="경계"):
        inv.submit_brief(_brief(eid, st, "REVIEW"))
    st["A2"] = "WEAKENED"
    inv.submit_brief(_brief(eid, st, "WATCH"))
    assert inv.brief["overall"]["near_threshold"] == ["A2"]


def test_evaluate_assumptions_marks_boundary_values():
    inv, _, out = _ready()
    for c in out["checks"]:
        assert "near_threshold" in c
    flagged = [c["assumption_id"] for c in out["checks"] if c["near_threshold"]]
    assert ("boundary" in out) == bool(flagged)


# ---- 늦은 지표 보완: 운용 규모 가정(Form ADV, 연 1회 갱신)에 13F 최근 4개 분기 누적 순매매 비율을 함께 잰다 ----
AUM = {"id": "A5", "label": "운용 규모 안정", "statement": "운용자산이 안정적으로 유지된다", "metric": "raum_change_pct",
       "operator": ">=", "threshold": -0.2, "threshold_high": None, "importance": 4, "evidence_needed": "Form ADV",
       "falsifier": "규제 기준 운용자산이 1년 새 20% 넘게 줄어든다.", "falsifiable_by": "public_data"}


def _ready_aum(cls=Investigation, **kw):
    inv = cls(source=FixtureSource(FX), manager_query="x", thesis="t", **kw)
    inv.submit_assumptions({"assumptions": [dict(a) for a in ASSUMPTIONS] + [dict(AUM)]})
    cmp = inv.compare_quarters(ARGS)
    out = inv.evaluate_assumptions(ARGS)
    inv.screen_signals(ARGS)
    return inv, cmp["evidence_id"], out


def test_lag_level_rules():
    assert g.lag_level(-0.15) == "watch" and g.lag_level(-0.2499) == "watch" and g.lag_level(-0.25) == "breach"
    assert g.lag_level(-0.1499) is None and g.lag_level(0.3) is None and g.lag_level(None) is None


def test_aum_assumption_carries_13f_net_trade_companion():
    inv, _, out = _ready_aum()
    chk = next(c for c in out["checks"] if c["assumption_id"] == "A5")
    comp = chk["companion"]
    # 가상 데이터: 네 분기 매매 효과 합계 ÷ 네 분기 전 주식 보유액 = −17.1%(Form ADV 값은 +3.3%로 기준 충족)
    assert chk["status"] == "PASS" and comp["value"] == pytest.approx(-0.1713) and comp["level"] == "watch"
    assert (comp["period_start"], comp["period_end"]) == ("2025-06-30", "2026-06-30")
    assert comp["value"] == pytest.approx(comp["trade_effect_usd"] / comp["equity_value_start_usd"], abs=1e-4)
    assert out["lagging_metric"]["assumption_ids"] == ["A5"]
    # 다른 지표의 가정에는 붙지 않고, 보조 지표 값은 가정 수치 점검 근거에 남는다
    assert all("companion" not in c for c in out["checks"] if c["assumption_id"] != "A5")
    stored = inv.store.get(out["evidence_id"]).data["checks"]
    assert next(c for c in stored if c["assumption_id"] == "A5")["companion"]["value_text"] == "−17.1%"


def test_aum_assumption_with_heavy_net_selling_cannot_hold(monkeypatch):
    inv, eid, _ = _ready_aum()
    monkeypatch.setattr(inv, "_ground_brief", lambda a: {"pass": True, "numbers_checked": 0, "numbers_unmatched": 0})
    monkeypatch.setattr(inv, "_check_no_vanishing", lambda a, v: None)
    st = {"A1": "HOLDS", "A2": "HOLDS", "A3": "HOLDS", "A4": "HOLDS", "A5": "HOLDS"}
    with pytest.raises(ToolInputError, match="유지나 확인 불가로 쓸 수 없습니다"):
        inv.submit_brief(_discard_all(inv, _brief(eid, st, "MAINTAIN")))
    st["A5"] = "UNVERIFIABLE"  # 확인 불가로도 피할 수 없다(13F 값은 공개 자료로 잰 값이다)
    with pytest.raises(ToolInputError, match="−17.1%"):
        inv._check_guardrails(_brief(eid, st, "MAINTAIN"), st)
    st["A5"] = "WEAKENED"
    assert inv.submit_brief(_discard_all(inv, _brief(eid, st, "WATCH")))["accepted"]
    assert inv.brief["overall"]["lagging_metric"] == ["A5"]


def test_small_net_selling_leaves_the_verdict_to_the_agent(monkeypatch):
    inv, eid, _ = _ready_aum()
    monkeypatch.setattr(inv, "_ground_brief", lambda a: {"pass": True, "numbers_checked": 0, "numbers_unmatched": 0})
    monkeypatch.setattr(inv, "_check_no_vanishing", lambda a, v: None)
    chk = next(c for c in inv.checks if c["assumption_id"] == "A5")
    chk["companion"] = {**chk["companion"], "value": -0.08, "level": None}
    st = {"A1": "HOLDS", "A2": "HOLDS", "A3": "HOLDS", "A4": "HOLDS", "A5": "HOLDS"}
    assert inv.submit_brief(_discard_all(inv, _brief(eid, st, "MAINTAIN")))["accepted"]
    assert "lagging_metric" not in inv.brief["overall"]


def test_companion_number_is_grounded_in_the_checks_evidence():
    inv, cmp_eid, out = _ready_aum()
    eid = out["evidence_id"]
    st = {"A1": "HOLDS", "A2": "HOLDS", "A3": "HOLDS", "A4": "HOLDS", "A5": "WEAKENED"}
    b = _discard_all(inv, _brief(cmp_eid, st, "WATCH"))
    a5 = next(s for s in b["assumption_status"] if s["assumption_id"] == "A5")
    a5["evidence_ids"] = [eid]
    a5["summary"] = (f"Form ADV 규제 기준 운용자산 1년 변화율은 3.3%로 기준 안이지만, 13F 최근 4개 분기 누적 순매매 비율이 "
                     f"−17.1%여서 약화로 본다({eid}).")
    res = inv._ground_brief(b)
    assert res["pass"], res.get("unmatched")
    a5["summary"] = f"13F 최근 4개 분기 누적 순매매 비율이 −27.1%여서 약화로 본다({eid})."
    assert not inv._ground_brief(b)["pass"]


def test_no_companion_without_five_consecutive_quarters(monkeypatch):
    inv = Investigation(source=FixtureSource(FX), manager_query="x", thesis="t")
    monkeypatch.setattr(inv, "_periods", lambda cik: ["2025-12-31", "2026-03-31", "2026-06-30"])
    assert inv._net_trade_4q(9990001, "2026-06-30") == (None, [])
