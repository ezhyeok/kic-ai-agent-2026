"""에이전트 설계: 제출 검증(반증 조건, 편향 표시, 검토 질문, 추가 질의, 지난 점검 대비 변화), 에이전트 도구(신호 등록,
지난 점검), 도구 등록부의 공통 검사(법인 번호, 조사 계획), 반대 측 독립성·되살림, 수치 대조 연결, 실행 기록 무결성,
담당자가 확정한 가정으로 다시 점검."""

import asyncio
import json
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path

import pytest

from diligent import agents, grounding, run
from diligent.sources import FixtureSource
from diligent.tools import BIAS_LABELS, Investigation, ToolInputError

FX = Path(__file__).parent / "fixtures" / "dev_manager"
CIK, CRD = 9990001, 999001
ARGS = {"cik": CIK, "period_old": "2026-03-31", "period_new": "2026-06-30", "crd": CRD}
THESIS = ("샘플 밸류 파트너스는 미국 대형 가치주 위탁운용사로 선정되었다. 선정 사유는 다음과 같다.\n"
          "(1) 40~60개 종목에 집중 투자하는 확신형 포트폴리오\n"
          "(3) 운용 규모가 안정적이어서 자금 유출에 따른 강제 매도 위험이 낮음\n"
          "(6) 창업자 겸 CIO가 직접 운용하는 안정적인 운용 인력")


def _asm():
    def a(i, label, metric, op, lo, hi, imp, by="public_data"):
        return {"id": i, "label": label, "statement": f"{label} 가정이다.", "metric": metric, "operator": op,
                "threshold": lo, "threshold_high": hi, "importance": imp, "evidence_needed": "공시로 확인한다.",
                "falsifier": f"{label} 기준을 벗어난 관찰이 나온다.", "falsifiable_by": by}

    return [a("A1", "종목 수 40~60개", "n_equity_positions", "between", 40, 60, 4),
            a("A2", "순매도 10% 이내", "net_flow_ratio", ">=", -0.10, None, 4),
            a("A3", "옵션 미사용", "option_rows", "==", 0, None, 3),
            a("A4", "핵심 운용역 유지", "qualitative", "none", None, None, 5, "manager_answer")]


FLAG = {"bias": "overconfidence", "quote": "강제 매도 위험이 낮음", "why": "기준 없이 단정해 이탈을 판정할 수 없다.",
        "question": "운용 규모가 얼마나 줄면 이 판단을 바꾸겠는가?"}


def _inv(**kw) -> Investigation:
    return Investigation(source=FixtureSource(FX), manager_query="Sample Value", thesis=THESIS, **kw)


def _ready(**kw):
    """가정 제출 → 운용사 검색 → 가정 점검 → 신호 선별까지 마친 조사(도구 등록부를 거쳐 부른다)."""
    inv = _inv(**kw)
    inv.submit_assumptions({"assumptions": _asm(), "thesis_bias_flags": []})
    tools = {t.name: t for t in inv.specs("investigator")}
    tools["search_manager"].handler({"name": "Sample Value"})
    tools["evaluate_assumptions"].handler(ARGS)
    signals = tools["screen_signals"].handler(ARGS)["signals"]
    return inv, tools, signals


def _judge(inv, signals, irrelevant=()):
    js = [{"signal_id": s["id"], "assumption_ids": [] if s["id"] in irrelevant else ["A1"],
           "label": "IRRELEVANT" if s["id"] in irrelevant else "CONTRADICTS", "magnitude": 0.5, "confidence": 0.6,
           "rationale": "판정 사유 원문이다(반대 측에 넘기지 않음).", "evidence_ids": s["evidence_ids"]} for s in signals]
    inv.plans.append({"agent": "investigator", "change": False, "text": "계획"})
    return inv.submit_assessment({"judgments": js, "investigation_summary": "요약"})


def _verdict(sid, verdict, eids, checks=("①", "⑧"), aids=(), flags=()):
    return {"signal_id": sid, "verdict": verdict, "checks_performed": list(checks), "reasoning_flags": list(flags),
            "assumption_ids": list(aids), "argument": "논거다.", "evidence_ids": list(eids)}


def _status(inv, eid, **override):
    st = {"A1": "WEAKENED", "A2": "BROKEN", "A3": "BROKEN", "A4": "UNVERIFIABLE", **override}
    return [{"assumption_id": k, "status": v, "summary": "상태 설명이다.", "evidence_ids": [eid]} for k, v in st.items()]


def _questions(*extra):
    return [*extra,
            {"question": "핵심 운용 인력의 변동이 있었는지 알려 주십시오.", "priority": "must", "assumption_id": "A4",
             "signal_id": "", "reason": "공개 자료로 확인할 수 없다.", "catch_all": False},
            {"question": "이번 질문에서 다루지 않았지만 당사가 알아야 할 변화가 있으면 알려 주십시오.", "priority": "should",
             "assumption_id": "", "signal_id": "", "reason": "묻지 않은 것을 확인한다.", "catch_all": True}]


def _top(sig, verdict="UPHOLD", **kw):
    return {"signal_id": sig["id"], "headline": "신호 제목이다", "assumption_ids": ["A1"], "direction": "CONTRADICTS",
            "why_it_matters": "중요한 이유다.", "evidence_ids": sig["evidence_ids"], "redteam": verdict,
            "redteam_note": "반대 측 메모다.", "review_question": "이 변화는 매수와 주가 변동 가운데 어느 쪽 때문인가?",
            "review_evidence_id": sig["evidence_ids"][0], **kw}


def _brief(inv, eid, top=(), discarded=(), questions=None, changes=None, **status):
    b = {"overall": {"recommendation": "REVIEW", "headline": "집중 포트폴리오 가정이 흔들려 심층 점검 상정을 권고한다.",
                     "summary": "요약이다."},
         "assumption_status": _status(inv, eid, **status), "top_signals": list(top), "discarded": list(discarded),
         "ddq_questions": _questions() if questions is None else questions}
    if changes is not None:
        b["changes_since_last"] = changes
    return b


# ================================================================ 가정: 반증 조건
def test_falsifier_is_required_single_sentence_and_routes_unfalsifiable_to_qualitative():
    inv = _inv()

    def submit(**change):
        items = _asm()
        items[0].update(change)
        return inv.submit_assumptions({"assumptions": items, "thesis_bias_flags": []})

    with pytest.raises(ToolInputError, match=r"반증 조건\(falsifier\)이 필요"):
        submit(falsifier="  ")
    with pytest.raises(ToolInputError, match="한 문장"):
        submit(falsifier="종목 수가 60개를 넘는다. 두 분기 이어진다.")
    with pytest.raises(ToolInputError, match="falsifiable_by"):
        submit(falsifiable_by="news")
    with pytest.raises(ToolInputError, match="측정 불가"):
        submit(falsifiable_by="manager_answer")  # 측정 지표가 있는데 운용사 답변으로만 깨진다고 했다
    assert not inv.assumptions
    assert submit()["accepted"]
    a4 = inv.assumptions[3]
    assert (a4["metric"], a4["falsifiable_by"]) == ("qualitative", "manager_answer")
    assert inv.assumptions[0]["falsifier"] == "종목 수 40~60개 기준을 벗어난 관찰이 나온다."


def test_assumption_shape_is_checked_like_the_schema():
    inv = _inv()
    bad_key = _asm()
    bad_key[0]["note"] = "x"
    with pytest.raises(ToolInputError, match="양식에 없는 항목"):
        inv.submit_assumptions({"assumptions": bad_key, "thesis_bias_flags": []})
    missing = _asm()
    del missing[1]["threshold"]
    with pytest.raises(ToolInputError, match="빠진 항목"):
        inv.submit_assumptions({"assumptions": missing, "thesis_bias_flags": []})
    bad_id = _asm()
    bad_id[0]["id"] = "가정1"
    with pytest.raises(ToolInputError, match="A1, A2"):
        inv.submit_assumptions({"assumptions": bad_id, "thesis_bias_flags": []})
    dup = _asm()
    dup[1]["id"] = "A1"
    with pytest.raises(ToolInputError, match="같은 id"):
        inv.submit_assumptions({"assumptions": dup, "thesis_bias_flags": []})
    bad_imp = _asm()
    bad_imp[0]["importance"] = 9
    with pytest.raises(ToolInputError, match="중요도"):
        inv.submit_assumptions({"assumptions": bad_imp, "thesis_bias_flags": []})


def test_decomposer_schema_requires_falsifier_and_bias_flags():
    spec = next(t for t in _inv().specs("decomposer") if t.name == "submit_assumptions")
    item = spec.schema["properties"]["assumptions"]["items"]
    assert {"falsifier", "falsifiable_by"} <= set(item["required"])
    assert spec.schema["required"] == ["assumptions", "thesis_bias_flags"]
    flag = spec.schema["properties"]["thesis_bias_flags"]["items"]
    assert flag["properties"]["bias"]["enum"] == list(BIAS_LABELS) and flag["required"] == ["bias", "quote", "why", "question"]


# ================================================================ 선정 논리 편향 표시
def test_bias_flags_quote_must_be_verbatim_and_none_is_allowed():
    inv = _inv()
    assert inv.submit_assumptions({"assumptions": _asm(), "thesis_bias_flags": []})["accepted"]
    assert inv.thesis_bias_flags == []  # 하나도 없어도 된다(억지로 찾지 않는다)
    inv = _inv()
    r = inv.submit_assumptions({"assumptions": _asm(), "thesis_bias_flags": [FLAG]})
    assert r["thesis_bias_flags"] == 1
    assert inv.thesis_bias_flags == [{**FLAG, "bias_label": "과신"}]
    # 원문에 없는 인용(말을 바꿈)은 반려되고 아무것도 저장되지 않는다
    inv = _inv()
    with pytest.raises(ToolInputError, match="선정 논리 원문에 없습니다"):
        inv.submit_assumptions({"assumptions": _asm(), "thesis_bias_flags": [{**FLAG, "quote": "강제 매도 위험이 없음"}]})
    assert not inv.assumptions and not inv.thesis_bias_flags
    # 줄바꿈·공백 차이만 있는 인용은 원문의 그 구절로 바로잡아 저장한다
    inv.submit_assumptions({"assumptions": _asm(), "thesis_bias_flags": [
        {**FLAG, "bias": "status_quo", "quote": "“확신형   포트폴리오 (3) 운용 규모가 안정적이어서”"}]})
    assert inv.thesis_bias_flags[0]["quote"] == "확신형 포트폴리오\n(3) 운용 규모가 안정적이어서"
    assert inv.thesis_bias_flags[0]["quote"] in THESIS


@pytest.mark.parametrize("flags, message", [
    ([{**FLAG, "bias": "greed"}], "편향\\(bias\\)은"),
    ([FLAG, {**FLAG, "bias": "framing"}, {**FLAG, "bias": "anchoring"}, {**FLAG, "bias": "hindsight"}], "3건 이내"),
    ([{**FLAG, "question": "이 판단은 맞습니까?"}], "예·아니오"),
    ([{**FLAG, "why": ""}], "why"),
    ([{**FLAG, "quote": "낮음"}], "너무 짧습니다"),
    ([FLAG, FLAG], "두 번"),
])
def test_bias_flag_validation(flags, message):
    with pytest.raises(ToolInputError, match=message):
        _inv().submit_assumptions({"assumptions": _asm(), "thesis_bias_flags": flags})


# ================================================================ 조사 에이전트가 직접 찾은 신호
def test_propose_signal_requires_screening_and_numbers_from_cited_evidence():
    inv = _inv()
    inv.submit_assumptions({"assumptions": _asm(), "thesis_bias_flags": []})
    with pytest.raises(ToolInputError, match="후보 신호 선별을 먼저"):
        inv.propose_signal({"title": "순매도 지속", "assumption_ids": ["A2"], "facts": {"x": 1}, "evidence_ids": ["E1"]})
    inv, tools, signals = _ready()
    cmp_id = signals[0]["evidence_ids"][0]  # 분기 비교 근거
    adviser_id = next(e["id"] for e in inv.store.all() if e["type"] == "adviser")
    flow = inv.store.get(cmp_id).data["net_flow_ratio"]
    propose = tools["propose_signal"].handler
    base = {"title": "두 분기 연속 순매도", "assumption_ids": ["A2"], "facts": {"net_flow_ratio": flow}, "evidence_ids": [cmp_id]}
    with pytest.raises(ToolInputError, match="존재하지 않는 근거"):
        propose({**base, "evidence_ids": ["E999"]})
    with pytest.raises(ToolInputError, match="존재하지 않는 가정"):
        propose({**base, "assumption_ids": ["A9"]})
    with pytest.raises(ToolInputError, match="가정을 assumption_ids"):
        propose({**base, "assumption_ids": []})
    # 근거 저장소 어딘가에 있는 값이라도, 인용한 근거에 없으면 반려
    with pytest.raises(ToolInputError, match="인용한 근거"):
        propose({**base, "evidence_ids": [adviser_id]})
    with pytest.raises(ToolInputError, match="인용한 근거"):
        propose({**base, "facts": {"net_flow_ratio": -0.3}})
    with pytest.raises(ToolInputError, match="신호 제목의 '25.0%'"):
        propose({**base, "title": "순매매 비율 −25.0%로 급감"})
    r = propose({**base, "title": f"순매매 비율 {abs(flow) * 100:.1f}% 순매도",
                 "facts": {"net_flow_pct": round(flow * 100, 2), "구간": "2026-03-31 → 2026-06-30", "확인": True}})
    sig = inv.signals[r["signal_id"]]
    assert (sig["code"], sig["origin"], sig["assumption_ids"], sig["severity_hint"]) == ("AGENT_PROPOSED", "agent", ["A2"], None)
    assert sig["evidence_ids"] == [cmp_id]
    with pytest.raises(ToolInputError, match="같은 제목"):
        propose({**base, "title": sig["title"]})
    # 직접 등록한 신호도 판정해야 한다
    js = [{"signal_id": s["id"], "assumption_ids": ["A1"], "label": "CONTRADICTS", "magnitude": 0.5, "confidence": 0.5,
           "rationale": "r", "evidence_ids": s["evidence_ids"]} for s in signals]
    with pytest.raises(ToolInputError, match=r"판정하지 않은 신호가 있습니다: \['" + r["signal_id"]):
        inv.submit_assessment({"judgments": js, "investigation_summary": ""})


def test_propose_signal_cap_and_closed_after_assessment():
    inv, tools, signals = _ready()
    cmp_id = signals[0]["evidence_ids"][0]
    propose = tools["propose_signal"].handler
    for title in ("순매도 지속", "집중도 상승", "회전율 상승", "옵션 사용", "신규 편입 확대"):
        propose({"title": title, "assumption_ids": ["A1"], "facts": {"설명": "근거에 있는 사실"}, "evidence_ids": [cmp_id]})
    with pytest.raises(ToolInputError, match="이미 5건"):
        propose({"title": "여섯째 신호", "assumption_ids": ["A1"], "facts": {"설명": "x"}, "evidence_ids": [cmp_id]})
    inv2, tools2, signals2 = _ready()
    _judge(inv2, signals2)
    with pytest.raises(ToolInputError, match="판정을 제출한 뒤"):
        tools2["propose_signal"].handler({"title": "늦은 신호", "assumption_ids": ["A1"], "facts": {"설명": "x"},
                                          "evidence_ids": [cmp_id]})


# ================================================================ 판정 제출 조건
def test_assessment_requires_checks_and_screening_and_named_assumptions():
    inv = _inv()
    inv.submit_assumptions({"assumptions": _asm(), "thesis_bias_flags": []})
    with pytest.raises(ToolInputError, match="가정 수치 점검"):
        inv.submit_assessment({"judgments": [], "investigation_summary": ""})
    inv.evaluate_assumptions(ARGS)
    with pytest.raises(ToolInputError, match="후보 신호 선별"):
        inv.submit_assessment({"judgments": [], "investigation_summary": ""})
    inv, tools, signals = _ready()
    js = [{"signal_id": s["id"], "assumption_ids": ["A1"], "label": "CONTRADICTS", "magnitude": 0.5, "confidence": 0.5,
           "rationale": "r", "evidence_ids": s["evidence_ids"]} for s in signals]
    with pytest.raises(ToolInputError, match="어느 가정에 관한 판정"):
        inv.submit_assessment({"judgments": [{**js[0], "assumption_ids": []}, *js[1:]], "investigation_summary": ""})
    with pytest.raises(ToolInputError, match="두 번 판정"):
        inv.submit_assessment({"judgments": [js[0], *js], "investigation_summary": ""})
    with pytest.raises(ToolInputError, match="0~1"):
        inv.submit_assessment({"judgments": [{**js[0], "magnitude": 7}, *js[1:]], "investigation_summary": ""})


# ================================================================ 도구 등록부: 법인 번호·조사 계획·역할
def test_cik_and_crd_must_come_from_a_tool_result():
    inv = _inv()
    tools = {t.name: t for t in inv.specs("investigator")}
    with pytest.raises(ToolInputError, match="CIK 9990001는 이번 실행에서 도구가 돌려준 번호가 아닙니다.*운용사 검색"):
        tools["list_quarters"].handler({"cik": CIK})
    with pytest.raises(ToolInputError, match="CRD 999001"):
        tools["adviser_profile"].handler({"crd": CRD})
    with pytest.raises(ToolInputError, match="CIK"):
        tools["previous_review"].handler({"cik": CIK})
    found = tools["search_manager"].handler({"name": "Sample Value"})
    assert found["edgar_entities"][0]["cik"] == CIK
    assert tools["list_quarters"].handler({"cik": CIK})["quarters"]
    assert tools["adviser_profile"].handler({"crd": CRD})["crd"] == CRD
    # 같은 조사의 반대 측도 이미 확인된 번호만 쓸 수 있다
    red = {t.name: t for t in inv.specs("redteam")}
    assert red["list_quarters"].handler({"cik": CIK})["quarters"]
    with pytest.raises(ToolInputError, match="CIK 1234567"):
        red["list_quarters"].handler({"cik": 1234567})


def test_assessment_needs_a_stated_plan_when_called_by_the_agent():
    inv, tools, signals = _ready()
    js = [{"signal_id": s["id"], "assumption_ids": ["A1"], "label": "CONTRADICTS", "magnitude": 0.5, "confidence": 0.5,
           "rationale": "r", "evidence_ids": s["evidence_ids"]} for s in signals]
    with pytest.raises(ToolInputError, match="조사 계획이 기록되지 않았습니다"):
        tools["submit_assessment"].handler({"judgments": js, "investigation_summary": ""})
    inv.plans.append({"agent": "investigator", "change": False, "text": "옵션부터 본다."})
    assert tools["submit_assessment"].handler({"judgments": js, "investigation_summary": ""})["accepted"]


def test_tool_roles():
    inv = _inv()
    names = {role: [t.name for t in inv.specs(role)] for role in ("decomposer", "investigator", "redteam")}
    assert names["decomposer"] == ["consult_playbook", "submit_assumptions"]
    assert {"consult_playbook", "previous_review", "propose_signal", "submit_assessment", "submit_brief"} <= set(names["investigator"])
    assert not {"search_manager", "evaluate_assumptions", "screen_signals", "propose_signal"} & set(names["redteam"])
    assert {"consult_playbook", "submit_verdicts", "list_quarters"} <= set(names["redteam"])


# ================================================================ 계획 기록
def test_plan_statements_are_captured_as_events():
    inv, events = _inv(), []
    emit = agents.watch_plans(inv, lambda agent, kind, **d: events.append((agent, kind, d)))
    emit("investigator", "text", text="조사 계획: 옵션 미사용(A3)부터 본다. 등록 정보는 마지막에 본다.\n\n먼저 운용사를 찾는다.")
    emit("investigator", "text", text="계획 변경: 순매도가 이어져 추이를 먼저 본다.")
    emit("redteam", "text", text="검증 계획:\n가장 약한 주장부터 확인한다.")
    emit("decomposer", "text", text="조사 계획: 무시된다.")
    assert inv.plans == [
        {"agent": "investigator", "change": False, "text": "옵션 미사용(A3)부터 본다. 등록 정보는 마지막에 본다."},
        {"agent": "investigator", "change": True, "text": "순매도가 이어져 추이를 먼저 본다."},
        {"agent": "redteam", "change": False, "text": "가장 약한 주장부터 확인한다."}]
    plan_events = [(a, d) for a, k, d in events if k == "plan"]
    assert plan_events[1] == ("investigator", {"text": "순매도가 이어져 추이를 먼저 본다.", "change": True})
    assert [k for a, k, d in events].count("text") == 4  # 원래 발화 기록은 그대로 남는다


# ================================================================ 반대 측: 독립성, 버린 신호 재검토, 되살림
def _assessed():
    inv, tools, signals = _ready()
    dropped = signals[1]["id"]
    _judge(inv, signals, irrelevant=(dropped,))
    return inv, signals, dropped


def test_redteam_prompt_has_claims_but_not_rationale_and_includes_discarded():
    inv, signals, dropped = _assessed()
    prompt = agents.prompt_redteam(inv)
    assert "판정 사유 원문이다" not in prompt and "rationale" not in prompt and "investigation_summary" not in prompt
    kept_block = prompt.split("[조사 에이전트의 판정")[1].split("[조사 에이전트가 선정 논리와 무관하다고 버린 신호]")[0]
    dropped_block = prompt.split("[조사 에이전트가 선정 논리와 무관하다고 버린 신호]")[1].split("[인용된 근거 데이터]")[0]
    assert f'"signal_id": "{dropped}"' in dropped_block and f'"signal_id": "{dropped}"' not in kept_block
    for key in ('"magnitude"', '"confidence"', '"assumption_ids"', '"evidence_ids"'):
        assert key in kept_block
    assert "검증 계획:" in prompt


def test_verdicts_cover_discarded_judgments_and_reinstate_rules():
    inv, signals, dropped = _assessed()
    kept = [s for s in signals if s["id"] != dropped]
    ok = [_verdict(s["id"], "UPHOLD", s["evidence_ids"]) for s in kept]
    with pytest.raises(ToolInputError, match=f"검증하지 않은 신호: \\['{dropped}'\\]"):
        inv.submit_verdicts({"verdicts": ok})
    eids = signals[1]["evidence_ids"]
    cases = [
        ([_verdict(dropped, "DOWNGRADE", eids, ("⑨",))], "UPHOLD\\(버린 판단 유지\\)나 REINSTATE"),
        ([_verdict(dropped, "REINSTATE", eids, ("⑨",))], "건드리는 가정"),
        ([_verdict(dropped, "UPHOLD", eids, ("⑥",))], "'⑨'"),
    ]
    for extra, message in cases:
        with pytest.raises(ToolInputError, match=message):
            inv.submit_verdicts({"verdicts": ok + extra})
    with pytest.raises(ToolInputError, match="버린 신호에만"):
        inv.submit_verdicts({"verdicts": [_verdict(kept[0]["id"], "REINSTATE", kept[0]["evidence_ids"], aids=["A1"])]
                             + ok[1:] + [_verdict(dropped, "UPHOLD", eids, ("⑨",))]})
    with pytest.raises(ToolInputError, match="'⑧'"):
        inv.submit_verdicts({"verdicts": [_verdict(kept[0]["id"], "UPHOLD", kept[0]["evidence_ids"], ("①",))]
                             + ok[1:] + [_verdict(dropped, "UPHOLD", eids, ("⑨",))]})
    with pytest.raises(ToolInputError, match="reasoning_flags"):
        inv.submit_verdicts({"verdicts": [_verdict(kept[0]["id"], "DOWNGRADE", kept[0]["evidence_ids"], flags=["HALO"])]
                             + ok[1:] + [_verdict(dropped, "UPHOLD", eids, ("⑨",))]})
    r = inv.submit_verdicts({"verdicts": [_verdict(kept[0]["id"], "DOWNGRADE", kept[0]["evidence_ids"],
                                                   flags=["OVERCONFIDENCE", "ANCHORING"])]
                             + ok[1:] + [_verdict(dropped, "REINSTATE", eids, ("⑥", "⑨"), aids=["A2"])]})
    assert r == {"accepted": True, "reviewed": len(signals), "reinstated": 1}


def test_verdict_schema_keeps_old_codes_and_adds_reinstate():
    spec = next(t for t in _inv().specs("redteam") if t.name == "submit_verdicts")
    item = spec.schema["properties"]["verdicts"]["items"]
    assert item["properties"]["verdict"]["enum"] == ["UPHOLD", "DOWNGRADE", "DISMISS", "NEEDS_MORE", "REINSTATE"]
    assert {"reasoning_flags", "assumption_ids"} <= set(item["properties"])  # 선택 항목: 빠지면 빈 목록으로 채운다
    assert {"signal_id", "verdict", "checks_performed", "argument", "evidence_ids"} <= set(item["required"])
    brief = next(t for t in _inv().specs("investigator") if t.name == "submit_brief").schema
    assert brief["properties"]["top_signals"]["items"]["properties"]["redteam"]["enum"][-2:] == ["REINSTATE", "NOT_REVIEWED"]


# ================================================================ 브리프: 검토 질문, 사라지는 신호, 추가 질의
def _reviewed(reinstate=True):
    inv, signals, dropped = _assessed()
    kept = [s for s in signals if s["id"] != dropped]
    dismissed = kept[-1]
    vs = [_verdict(s["id"], "UPHOLD", s["evidence_ids"]) for s in kept[:-1]]
    vs.append(_verdict(dismissed["id"], "DISMISS", dismissed["evidence_ids"]))
    vs.append(_verdict(dropped, "REINSTATE" if reinstate else "UPHOLD", signals[1]["evidence_ids"], ("⑨",),
                       aids=["A2"] if reinstate else []))
    inv.submit_verdicts({"verdicts": vs})
    by_id = {s["id"]: s for s in signals}
    return inv, by_id, kept[0], dismissed, by_id[dropped]


def test_brief_review_question_and_redteam_code_are_checked():
    inv, by_id, first, dismissed, back = _reviewed()
    eid = first["evidence_ids"][0]
    keep = [_top(back, "REINSTATE", assumption_ids=["A2"])]
    drop = [{"signal_id": dismissed["id"], "reason": "기각됐다."}]

    def submit(top):
        return inv.submit_brief(_brief(inv, eid, top=[top, *keep], discarded=drop))

    with pytest.raises(ToolInputError, match="반대 측 판정\\(redteam\\)은 'UPHOLD'"):
        submit(_top(first, "DOWNGRADE"))
    with pytest.raises(ToolInputError, match="검토 질문\\(review_question\\)이 필요"):
        submit(_top(first, review_question=" "))
    with pytest.raises(ToolInputError, match="예·아니오"):
        submit(_top(first, review_question="이 비중 상승은 매수 때문인가?"))
    with pytest.raises(ToolInputError, match="수치를 쓰지 않습니다\\('20.0%'\\)"):
        submit(_top(first, review_question="비중이 20.0%까지 오른 것은 무엇 때문인가?"))
    with pytest.raises(ToolInputError, match="한 문장"):
        submit(_top(first, review_question="무엇이 바뀌었는가? 왜 바뀌었는가?"))
    with pytest.raises(ToolInputError, match="이 신호의 evidence_ids"):
        submit(_top(first, review_evidence_id="E1"))
    assert inv.brief is None and inv.brief_attempts == 0  # 형식 반려는 수치 대조 횟수에 넣지 않는다
    r = submit(_top(first, review_question="상위 10종목 비중이 오른 것은 어느 종목의 매매 때문인가?"))
    assert r["accepted"]
    t = inv.brief["top_signals"][0]
    assert t["review_question"].startswith("상위 10종목") and t["review_evidence_id"] == first["evidence_ids"][0]


def test_discarded_dismissed_and_reinstated_signals_cannot_vanish():
    inv, by_id, first, dismissed, back = _reviewed()
    eid = first["evidence_ids"][0]
    with pytest.raises(ToolInputError, match=f"\\['{dismissed['id']}', '{back['id']}'\\]|\\['{back['id']}', '{dismissed['id']}'\\]"):
        inv.submit_brief(_brief(inv, eid, top=[_top(first)]))
    with pytest.raises(ToolInputError, match="함께 있습니다"):
        inv.submit_brief(_brief(inv, eid, top=[_top(first), _top(back, "REINSTATE")],
                                discarded=[{"signal_id": back["id"], "reason": "x"},
                                           {"signal_id": dismissed["id"], "reason": "x"}]))
    # 되살린 신호에 동의하지 않으면 버린 신호에 이유와 함께 넣을 수 있다
    r = inv.submit_brief(_brief(inv, eid, top=[_top(first)],
                                discarded=[{"signal_id": back["id"], "reason": "반대 측 논거와 달리 가정과 무관하다."},
                                           {"signal_id": dismissed["id"], "reason": "기각됐다."}]))
    assert r["accepted"]


def test_irrelevant_signal_upheld_by_redteam_must_be_listed_as_discarded():
    inv, by_id, first, dismissed, dropped = _reviewed(reinstate=False)
    eid = first["evidence_ids"][0]
    with pytest.raises(ToolInputError, match=dropped["id"]):
        inv.submit_brief(_brief(inv, eid, discarded=[{"signal_id": dismissed["id"], "reason": "x"}]))


def _plain_brief_inv():
    inv, tools, signals = _ready()
    return inv, signals, signals[0]["evidence_ids"][0]


@pytest.mark.parametrize("questions, message", [
    (_questions(*[{"question": f"질문 {i}을 설명해 주십시오.", "priority": "must", "assumption_id": "A4", "signal_id": "",
                   "reason": "r", "catch_all": False} for i in range(11)]), "13개로 12개를 넘습니다"),
    ([{"question": "배경을 설명해 주십시오.", "priority": "must", "assumption_id": "A4", "signal_id": "", "reason": "r",
       "catch_all": False}], "마무리 질문이어야"),
    (_questions()[::-1], "마지막에 하나만"),
    (_questions({"question": "배경을 설명해 주십시오.", "priority": "must", "assumption_id": "", "signal_id": "",
                 "reason": "r", "catch_all": False}), "하나 이상에 연결"),
    (_questions({"question": "배경을 설명해 주십시오.", "priority": "must", "assumption_id": "A9", "signal_id": "",
                 "reason": "r", "catch_all": False}), "존재하지 않는 가정 A9"),
    (_questions({"question": "배경을 설명해 주십시오.", "priority": "must", "assumption_id": "", "signal_id": "S99",
                 "reason": "r", "catch_all": False}), "존재하지 않는 신호 S99"),
    (_questions({"question": "A2와 관련해 배경을 설명해 주십시오.", "priority": "must", "assumption_id": "A2",
                 "signal_id": "", "reason": "r", "catch_all": False}), "번호를 넣지 않습니다"),
    (_questions({"question": "배경을 설명해 주십시오.", "priority": "urgent", "assumption_id": "A2", "signal_id": "",
                 "reason": "r", "catch_all": False}), "priority"),
    ([_questions()[-1]], "확인 불가인 가정 \\['A4'\\]"),
    ([{**_questions()[0], "catch_all": True}], "연결하지 않습니다"),
])
def test_follow_up_question_rules(questions, message):
    inv, signals, eid = _plain_brief_inv()
    with pytest.raises(ToolInputError, match=message):
        inv.submit_brief(_brief(inv, eid, questions=questions))


def test_follow_up_questions_accepted_with_priority_links_and_closing_question():
    inv, signals, eid = _plain_brief_inv()
    extra = {"question": "2분기에 보유 주식이 줄어든 배경을 설명해 주십시오.", "priority": "must", "assumption_id": "A2",
             "signal_id": signals[0]["id"], "reason": "순매도 신호 때문이다.", "catch_all": False}
    assert inv.submit_brief(_brief(inv, eid, questions=_questions(extra)))["accepted"]
    qs = inv.brief["ddq_questions"]
    assert [q["priority"] for q in qs] == ["must", "must", "should"] and qs[-1]["catch_all"] is True
    assert inv.brief["changes_since_last"] == []  # 지난 점검이 없으면 빈 목록


def test_changes_since_last_must_be_empty_without_previous_review():
    inv, signals, eid = _plain_brief_inv()
    change = {"assumption_id": "A1", "previous_assumption_id": "A1", "previous": "HOLDS", "current": "WEAKENED",
              "note": "종목 수가 기준을 벗어났다."}
    with pytest.raises(ToolInputError, match="빈 목록이어야"):
        inv.submit_brief(_brief(inv, eid, changes=[change]))


# ================================================================ 수치 대조 연결(grounding.check_brief_scoped)
def test_brief_uses_scoped_checker_when_present_and_accepts_third_try_marked(monkeypatch):
    calls = []

    def fake(brief, evidence_items, assumptions, mandate):
        calls.append((brief, evidence_items, assumptions, mandate))
        return {"numbers_checked": 3, "numbers_unmatched": 1, "pass": False, "scope": "cited-evidence", "matches": [],
                "unmatched": [{"field": "종합 요약", "text": "25.5%", "value": 25.5, "unit": "%", "reason": "uncited",
                               "hint": "E7:rows[2].turnover"}]}

    monkeypatch.setattr(grounding, "check_brief_scoped", fake, raising=False)
    inv, signals, eid = _plain_brief_inv()
    for n in (1, 2):
        with pytest.raises(ToolInputError, match=f"종합 요약의 '25.5%'\\(인용하지 않은 근거 E7에 있는 값.*반려 2회 중 {n}회째"):
            inv.submit_brief(_brief(inv, eid))
    r = inv.submit_brief(_brief(inv, eid))  # 세 번째는 접수하되 표시한다
    assert r["accepted"] and r["grounding"]["pass"] is False and "근거 미확인 수치" in r["grounding"]["note"]
    assert r["grounding"]["unmatched"] == ["종합 요약의 '25.5%'(인용하지 않은 근거 E7에 있는 값. 그 근거 ID도 인용)"]
    assert inv.grounding["pass"] is False and inv.grounding["unmatched"][0]["text"] == "25.5%"
    assert inv.grounding["scope"] == "cited-evidence"  # 검사 결과를 그대로 저장한다
    brief, items, assumptions, mandate = calls[0]
    assert isinstance(items, list) and items[0]["id"] == "E1" and assumptions == inv.assumptions and mandate == {}


def test_brief_falls_back_to_pool_check_without_scoped_checker(monkeypatch):
    monkeypatch.delattr(grounding, "check_brief_scoped", raising=False)
    inv, signals, eid = _plain_brief_inv()
    with pytest.raises(ToolInputError, match="종합 요약의 '87.3%'\\(?"):
        inv.submit_brief(_brief(inv, eid) | {"overall": {"recommendation": "REVIEW", "headline": "가정이 흔들렸다.",
                                                         "summary": "회전율이 87.3%다."}})
    assert inv.submit_brief(_brief(inv, eid))["accepted"]
    assert "scope" not in inv.grounding and inv.grounding["pass"]


def test_real_scoped_checker_is_detected():
    if not callable(getattr(grounding, "check_brief_scoped", None)):
        pytest.skip("인용 범위 대조 검사가 아직 없다")
    inv, signals, eid = _plain_brief_inv()
    assert inv.submit_brief(_brief(inv, eid))["accepted"]
    assert {"numbers_checked", "numbers_unmatched", "unmatched", "pass", "matches"} <= set(inv.grounding)


# ================================================================ 지난 점검(실행 사이의 기억)
def _prev_doc(run_id, created, *, cik=CIK, status="completed", synthetic=True, as_of=None, statuses=None, thesis=THESIS,
              source_kind="decomposed"):
    statuses = statuses or {"A1": "HOLDS", "A2": "WEAKENED", "A3": "HOLDS", "A4": "UNVERIFIABLE"}
    keep = ("id", "label", "metric", "operator", "threshold", "threshold_high")
    return {"result": {
        "run_id": run_id, "created_at": created, "status": status, "source": {"synthetic": synthetic},
        "input": {"as_of": as_of, "thesis": thesis}, "assumptions_source": {"kind": source_kind},
        "focus": {"cik": cik, "period_old": "2025-12-31", "period_new": "2026-03-31"},
        "assumptions": [{k: a[k] for k in keep} for a in _asm()],
        "brief": {"overall": {"recommendation": "WATCH", "headline": "지난 결론"},
                  "assumption_status": [{"assumption_id": k, "status": v, "summary": "지난 설명"} for k, v in statuses.items()],
                  "ddq_questions": [{"question": "인력 변동을 알려 주십시오.", "assumption_id": "A4", "priority": "must"},
                                    {"question": "묻지 않은 것", "assumption_id": "", "catch_all": True}]}},
        "events": []}


def _write_runs(folder: Path):
    folder.mkdir(exist_ok=True)
    docs = [_prev_doc("old", "2026-11-01T00:00:00+00:00"),
            _prev_doc("latest", "2026-11-05T00:00:00+00:00"),
            _prev_doc("incomplete", "2026-11-06T00:00:00+00:00", status="failed"),
            _prev_doc("other-manager", "2026-11-07T00:00:00+00:00", cik=1),
            _prev_doc("real-data", "2026-11-08T00:00:00+00:00", synthetic=False),
            _prev_doc("past-asof", "2026-11-09T00:00:00+00:00", as_of="2026-06-01",
                      statuses={"A1": "BROKEN", "A2": "BROKEN", "A3": "BROKEN", "A4": "UNVERIFIABLE"})]
    for d in docs:
        (folder / f"{d['result']['run_id']}.json").write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    (folder / "broken.json").write_text("{not json", encoding="utf-8")


def test_previous_review_finds_latest_completed_run_of_same_manager(tmp_path):
    _write_runs(tmp_path)
    inv, tools, signals = _ready(runs_dirs=(tmp_path, tmp_path / "missing"))
    out = tools["previous_review"].handler({"cik": CIK})
    assert out["found"] and out["run_id"] == "latest" and out["reviewed_on"] == "2026-11-05"
    assert (out["period_old"], out["period_new"], out["recommendation"]) == ("2025-12-31", "2026-03-31", "WATCH")
    assert [(a["id"], a["status"]) for a in out["assumptions"]] == [("A1", "HOLDS"), ("A2", "WEAKENED"), ("A3", "HOLDS"),
                                                                     ("A4", "UNVERIFIABLE")]
    assert out["open_questions"] == [{"question": "인력 변동을 알려 주십시오.", "assumption_id": "A4", "signal_id": None,
                                      "priority": "must"}]  # 마무리 질문은 빼고
    assert inv.previous == {"found": True, "cik": CIK, "run_id": "latest", "reviewed_on": "2026-11-05", "as_of": None,
                            "period_old": "2025-12-31", "period_new": "2026-03-31", "recommendation": "WATCH",
                            "comparable": True}


def test_previous_review_respects_as_of_and_missing_history(tmp_path):
    _write_runs(tmp_path)
    inv = _inv(runs_dirs=(tmp_path,), as_of=date(2026, 7, 1))
    assert inv.find_previous_review(CIK)["run_id"] == "past-asof"  # 기준 시점보다 뒤의 점검은 쓰지 않는다
    assert _inv(runs_dirs=(tmp_path,), as_of=date(2026, 5, 1)).find_previous_review(CIK) is None
    inv = _inv()
    assert inv.previous_review({"cik": CIK})["found"] is False and inv.previous == {"found": False, "cik": CIK}


def test_changes_since_last_are_checked_against_the_previous_review(tmp_path):
    _write_runs(tmp_path)
    inv, tools, signals = _ready(runs_dirs=(tmp_path,))
    eid = signals[0]["evidence_ids"][0]
    status = {"A1": "WEAKENED", "A2": "BROKEN", "A3": "BROKEN"}  # 지난 점검: 유지, 약화, 유지
    good = [{"assumption_id": "A1", "previous_assumption_id": "A1", "previous": "HOLDS", "current": "WEAKENED",
             "note": "보유 종목 수가 기준 범위를 벗어났다."},
            {"assumption_id": "A2", "previous_assumption_id": "A2", "previous": "WEAKENED", "current": "BROKEN",
             "note": "순매도가 이어졌다."},
            {"assumption_id": "A3", "previous_assumption_id": "A3", "previous": "HOLDS", "current": "BROKEN",
             "note": "옵션 포지션이 새로 공시됐다."}]
    with pytest.raises(ToolInputError, match="지난 점검 기록\\(2026-11-05\\)이 있습니다. previous_review로 확인"):
        inv.submit_brief(_brief(inv, eid, changes=good, **status))
    tools["previous_review"].handler({"cik": CIK})
    cases = [
        ([{**good[0], "previous": "BROKEN"}, *good[1:]], "'유지'\\(HOLDS\\)였습니다"),
        ([{**good[0], "current": "HOLDS"}, *good[1:]], "current를"),
        ([{**good[0], "previous_assumption_id": "A7"}, *good[1:]], "지난 점검에 'A7' 가정이 없습니다"),
        ([{**good[0], "note": "종목 수가 71개로 늘었다."}, *good[1:]], "수치를 쓰지 않습니다\\('71'\\)"),
        ([good[0], good[0], *good[1:]], "두 번"),
        (good[1:], "종목 수 40~60개\\(A1\\)는 지난 점검의 A1와 같은 기준인데"),
    ]
    for changes, message in cases:
        with pytest.raises(ToolInputError, match=message):
            inv.submit_brief(_brief(inv, eid, changes=changes, **status))
    with pytest.raises(ToolInputError, match="바뀌지 않은 가정"):
        inv.submit_brief(_brief(inv, eid, changes=[{**good[0], "previous": "WEAKENED", "previous_assumption_id": "A2",
                                                    "assumption_id": "A2", "current": "WEAKENED"}],
                                A1="HOLDS", A2="WEAKENED", A3="HOLDS"))
    assert inv.submit_brief(_brief(inv, eid, changes=good, **status))["accepted"]
    assert [c["assumption_id"] for c in inv.brief["changes_since_last"]] == ["A1", "A2", "A3"]
    assert "지난 점검(2026-11-05)을 이미 확인했다" in agents.prompt_brief(inv)


# ================================================================ 실행 기록 무결성
def test_event_hash_chain_survives_saving_and_detects_tampering():
    rec = run.Recorder(verbose=False)
    rec.emit("harness", "phase", name="decompose", title="①")
    rec.emit("investigator", "tool_result", tool="t", ok=True, ms=1, output={"value": 0.1648, "rows": [1, 2], "d": date(2026, 6, 30)})
    rec.emit("investigator", "text", text="조사 계획: 한국어 문장.")
    integ = rec.integrity()
    assert integ["algorithm"] == "sha256-chain" and integ["events"] == 3 and len(integ["head"]) == 64
    saved = json.loads(json.dumps(rec.events, ensure_ascii=False, indent=1, default=str))  # 저장했다가 다시 읽은 기록
    assert run.verify_integrity(saved, integ) is True
    saved[1]["output"]["value"] = 0.2
    assert run.verify_integrity(saved, integ) is False
    assert run.verify_integrity(saved[:2], integ) is False
    assert run.verify_integrity(saved, None) is None  # 무결성 기록이 없는 예전 실행


# ================================================================ 담당자가 확정한 가정으로 다시 점검(분해 단계 없음)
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
    """모델 없이 정해진 순서로 도구를 부르는 가짜 실행 계층. 열린 세션(에이전트)을 기록한다."""

    name, model = "scripted", "scripted-model"

    def __init__(self, steps):
        self.steps, self.opened = steps, []

    @asynccontextmanager
    async def session(self, *, agent, system, tools, emit, max_turns=40):
        self.opened.append(agent)
        yield ScriptedSession(agent, tools, emit, self.steps[agent])


def _investigate(s, prompt):
    assert "[가정의 출처] 담당자가 확정한 가정" in prompt
    s.say("조사 계획: 옵션 미사용(A3)과 순매도 10% 이내(A2)의 반증 조건부터 확인한다.")
    s.call("search_manager", {"name": "Sample Value"})
    s.call("evaluate_assumptions", ARGS)
    signals = s.call("screen_signals", ARGS)["signals"]
    js = [{"signal_id": x["id"], "assumption_ids": [] if i == len(signals) - 1 else ["A1"],
           "label": "IRRELEVANT" if i == len(signals) - 1 else "CONTRADICTS", "magnitude": 0.5, "confidence": 0.6,
           "rationale": "사유", "evidence_ids": x["evidence_ids"]} for i, x in enumerate(signals)]
    s.call("submit_assessment", {"judgments": js, "investigation_summary": "요약"})
    s.signals = signals


def _redteam(s, prompt):
    s.say("검증 계획: 버린 신호부터 다시 본다.")
    judged = json.loads(prompt.split("[검증 대상 신호]\n")[1].split("\n\n[")[0])
    last = judged[-1]["id"]
    s.call("submit_verdicts", {"verdicts": [
        _verdict(x["id"], "UPHOLD", x["evidence_ids"], ("⑨",) if x["id"] == last else ("①", "⑧")) for x in judged]})


def _write_brief(s, prompt):
    sig, last = s.signals[0], s.signals[-1]
    eid = sig["evidence_ids"][0]
    s.call("submit_brief", {
        "overall": {"recommendation": "WATCH", "headline": "옵션 포지션이 나타나 관찰대상(Watch List) 편입 검토를 권고한다.",
                    "summary": "요약이다."},
        "assumption_status": [{"assumption_id": a, "status": st, "summary": "설명이다.", "evidence_ids": [eid]}
                              for a, st in (("A1", "WEAKENED"), ("A2", "WEAKENED"), ("A3", "BROKEN"), ("A4", "UNVERIFIABLE"))],
        "top_signals": [_top(sig)], "discarded": [{"signal_id": last["id"], "reason": "선정 논리와 무관하다."}],
        "changes_since_last": [], "ddq_questions": _questions()})


def _cli(tmp_path, monkeypatch, assumptions_doc, *extra):
    monkeypatch.chdir(tmp_path)  # demo_runs 가 없는 곳에서(지난 점검이 섞이지 않게)
    path = tmp_path / "confirmed.json"
    path.write_text(json.dumps(assumptions_doc, ensure_ascii=False), encoding="utf-8")
    backend = ScriptedBackend({"investigator": [_investigate, _write_brief], "redteam": [_redteam]})
    result = run.main(["--source", "fixture", "--fixture-dir", str(FX), "--manager", "Sample Value",
                       "--assumptions-file", str(path), "--out", str(tmp_path / "runs"), *extra], backend=backend)
    return result, backend


def test_confirmed_assumptions_skip_the_decomposer(tmp_path, monkeypatch):
    result, backend = _cli(tmp_path, monkeypatch, _asm(), "--thesis", THESIS)
    assert backend.opened == ["investigator", "redteam"]  # 분해 세션을 열지 않는다
    assert result["status"] == "completed", result["error"]
    assert result["assumptions_source"] == {"kind": "confirmed", "from_run": None}
    assert [(a["id"], a["label"]) for a in result["assumptions"]] == [(a["id"], a["label"]) for a in _asm()]
    saved = json.loads((tmp_path / "runs" / f"{result['run_id']}.json").read_text(encoding="utf-8"))
    events = saved["events"]
    assert events[0] == {**events[0], "agent": "harness", "kind": "phase", "name": "decompose", "title": "① 확정된 가정 불러오기"}
    loaded = next(e for e in events if e["kind"] == "assumptions_loaded")
    assert loaded["count"] == 4 and loaded["from_run"] is None
    assert loaded["text"] == "담당자가 확정한 가정 4개를 불러왔다. 선정 논리 분해 단계는 건너뛴다."
    assert next(e for e in result["evidence"] if e["type"] == "assumptions")["title"] == "담당자가 확정한 가정"
    assert [p["agent"] for p in result["plans"]] == ["investigator", "redteam"]
    assert result["verdicts"]["verdicts"][-1]["checks_performed"] == ["⑨"]
    assert run.verify_integrity(events, saved["result"]["integrity"]) is True
    assert result["model"] == "scripted-model" and result["previous_review"] is None
    assert result["skills"]["investigator"] == ["investigating-13f-signals", "drafting-oversight-brief",
                                                "writing-oversight-findings"]


def test_confirmed_assumptions_from_a_saved_run_keep_ids_and_source(tmp_path, monkeypatch):
    doc = {"result": {"run_id": "20261111-000000-abcdef", "input": {"thesis": THESIS},
                      "assumptions": _asm(), "thesis_bias_flags": [{**FLAG, "bias_label": "과신"}]}}
    result, backend = _cli(tmp_path, monkeypatch, doc)  # 선정 논리도 저장된 실행에서 가져온다
    assert backend.opened == ["investigator", "redteam"]
    assert result["assumptions_source"] == {"kind": "confirmed", "from_run": "20261111-000000-abcdef"}
    assert result["input"]["thesis"] == THESIS and result["thesis_bias_flags"][0]["bias_label"] == "과신"


class RoleModelBackend(ScriptedBackend):
    """세션이 끝날 때 역할별 모델을 기록하는 가짜 실행 계층(ClaudeCodeBackend 와 같은 기록 형식)."""

    models = {"investigator": "claude-opus-5-5", "redteam": "claude-sonnet-5-5"}

    @asynccontextmanager
    async def session(self, *, agent, system, tools, emit, max_turns=40):
        self.opened.append(agent)
        try:
            yield ScriptedSession(agent, tools, emit, self.steps[agent])
        finally:
            emit(agent, "session_end", calls=0, model=self.models[agent])


def test_run_result_records_the_model_each_role_actually_used(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "confirmed.json"
    path.write_text(json.dumps(_asm(), ensure_ascii=False), encoding="utf-8")
    backend = RoleModelBackend({"investigator": [_investigate, _write_brief], "redteam": [_redteam]})
    result = run.main(["--source", "fixture", "--fixture-dir", str(FX), "--manager", "Sample Value", "--thesis", THESIS,
                       "--assumptions-file", str(path), "--out", str(tmp_path / "runs")], backend=backend)
    assert result["status"] == "completed", result["error"]
    # 반대 측만 다른 모델로 돌린 실행: 역할별로 실제 연 세션의 모델. 브리프는 조사 세션이 이어서 쓴다(investigator 의 모델)
    assert result["models"] == {"investigator": "claude-opus-5-5", "redteam": "claude-sonnet-5-5"}
    assert result["model"] == "scripted-model"  # 예전 실행과 같은 자리(기본 모델)는 그대로 둔다
    saved = json.loads((tmp_path / "runs" / f"{result['run_id']}.json").read_text(encoding="utf-8"))
    assert saved["result"]["models"] == result["models"]
    assert run.session_models([{"kind": "session_end", "agent": "redteam"}]) == {}  # 모델을 기록하지 않는 계층


class NoModelBackend:
    name, model = "none", None

    @asynccontextmanager
    async def session(self, **kw):
        raise AssertionError("모델 세션을 열면 안 된다")
        yield  # pragma: no cover


def test_invalid_confirmed_assumptions_are_rejected_before_any_model_call(tmp_path, monkeypatch, capsys):
    bad = _asm()
    del bad[0]["falsifier"]
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        run.main(["--source", "fixture", "--fixture-dir", str(FX), "--manager", "x", "--thesis", THESIS,
                  "--assumptions-file", str(path), "--out", str(tmp_path / "runs")], backend=NoModelBackend())
    assert e.value.code == 2
    assert "확정된 가정을 쓸 수 없습니다: A1: 반증 조건(falsifier)이 필요합니다" in capsys.readouterr().err
    assert not (tmp_path / "runs").exists()
    path.write_text(json.dumps({"nothing": 1}), encoding="utf-8")
    with pytest.raises(SystemExit):
        run.main(["--source", "fixture", "--fixture-dir", str(FX), "--manager", "x", "--thesis", THESIS,
                  "--assumptions-file", str(path)], backend=NoModelBackend())
    assert "가정 목록(JSON 배열)" in capsys.readouterr().err


def test_server_rejects_invalid_confirmed_assumptions(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    import diligent.server as server

    monkeypatch.setattr(server, "RUNS", tmp_path)
    monkeypatch.delenv("DILIGENT_PUBLIC_PORT", raising=False)
    monkeypatch.delenv("DILIGENT_MAX_ACTIVE_RUNS", raising=False)
    monkeypatch.setattr(server, "FIXTURE_DIR", str(FX))
    bad = _asm()
    bad[2]["metric"] = "sharpe_ratio"
    r = TestClient(server.app).post("/api/runs", json={"manager": "x", "thesis": THESIS, "source": "fixture",
                                                       "assumptions": bad})
    assert r.status_code == 400 and r.json()["detail"].startswith("확정된 가정을 쓸 수 없습니다: A3: 알 수 없는 측정 지표")
    assert not server.ACTIVE


def test_old_run_results_without_new_fields_still_work(tmp_path):
    """예전 실행(반증 조건·편향 표시·무결성 없음)도 지난 점검으로 읽히고, 무결성 검사는 '기록 없음'이다."""
    doc = _prev_doc("legacy", "2026-11-02T00:00:00+00:00")
    for a in doc["result"]["assumptions"]:
        a.pop("falsifier", None)
    (tmp_path / "legacy.json").write_text(json.dumps(doc), encoding="utf-8")
    assert _inv(runs_dirs=(tmp_path,)).find_previous_review(CIK)["run_id"] == "legacy"
    assert run.verify_integrity(doc["events"], doc["result"].get("integrity")) is None
    asyncio.run(asyncio.sleep(0))


def test_optional_fields_are_filled_so_saved_results_have_one_shape():
    inv, signals, dropped = _assessed()
    for j in inv.assessment["judgments"]:
        assert "evidence_ids" in j
    vs = [{"signal_id": s["id"], "verdict": "UPHOLD", "checks_performed": ["⑨"] if s["id"] == dropped else ["⑧"],
           "argument": "논거다.", "evidence_ids": s["evidence_ids"]} for s in signals]  # reasoning_flags·assumption_ids 생략
    inv.submit_verdicts({"verdicts": vs})
    assert all(v["reasoning_flags"] == [] and v["assumption_ids"] == [] for v in inv.verdicts["verdicts"])
    eid = signals[0]["evidence_ids"][0]
    qs = _questions()
    for q in qs:
        q.pop("signal_id")
        if not q["catch_all"]:
            q.pop("catch_all")
    inv.submit_brief(_brief(inv, eid, discarded=[{"signal_id": dropped, "reason": "무관하다."}], questions=qs))
    assert [(q["signal_id"], q["catch_all"]) for q in inv.brief["ddq_questions"]] == [("", False), ("", True)]


def test_irrelevant_judgment_may_omit_evidence_ids():
    inv, tools, signals = _ready()
    js = [{"signal_id": s["id"], "assumption_ids": ["A1"], "label": "CONTRADICTS", "magnitude": 0.5, "confidence": 0.5,
           "rationale": "r", "evidence_ids": s["evidence_ids"]} for s in signals]
    js[-1] = {"signal_id": signals[-1]["id"], "assumption_ids": [], "label": "IRRELEVANT", "magnitude": 0.1,
              "confidence": 0.5, "rationale": "무관하다."}
    assert inv.submit_assessment({"judgments": js, "investigation_summary": ""})["accepted"]
    assert inv.assessment["judgments"][-1]["evidence_ids"] == []
    with pytest.raises(ToolInputError, match="근거 ID가 필요"):
        inv2, _, sig2 = _ready()
        bad = [dict(j) for j in js]
        bad[0].pop("evidence_ids")
        inv2.submit_assessment({"judgments": bad, "investigation_summary": ""})
