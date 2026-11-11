"""반대 측 추가 조사 요청 → 다시 조회 → 판정 갱신(브리프 전 추가 조사 단계).

반대 측이 NEEDS_MORE 를 내면 하네스가 조사 세션에 한 번(조회 FOLLOWUP_LOOKUPS_MAX 번까지) 추가 조사를 맡긴다. 조사 에이전트는 요청마다
이 단계에서 조회한 근거로 판정을 다시 정하거나(RECHECKED), 공개 자료로 답할 수 없는 이유와 운용사 질문을 남긴다(PUBLIC_DATA_UNAVAILABLE).
그 결과는 브리프에 그대로 이어져야 한다. 모델 없이 정해진 순서로 도구를 부르는 가짜 실행 계층으로 시험한다.
"""

import json
import shutil
import subprocess
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from test_agent_design import ARGS, CIK, FX, THESIS, _asm, _questions, _ready, _top, _verdict

from diligent import agents, run
from diligent.tools import FOLLOWUP_LOOKUPS_MAX, ToolInputError

REQUEST = "최근 여러 분기 추이에서 순매도가 이어졌는지 확인하면 판정이 정해진다."


# ---------------------------------------------------------------- 도구 계층
def _reviewed(needs_more=("S5",), request=REQUEST):
    """판정(S1~S6 모두 '흔듦', S2 는 무관) → 반대 측 판정(needs_more 신호는 NEEDS_MORE)까지 마친 조사."""
    inv, tools, signals = _ready()
    js = [{"signal_id": s["id"], "assumption_ids": [] if s["id"] == "S2" else ["A2"],
           "label": "IRRELEVANT" if s["id"] == "S2" else "CONTRADICTS", "magnitude": 0.5, "confidence": 0.6,
           "rationale": "사유", "evidence_ids": s["evidence_ids"]} for s in signals]
    inv.plans.append({"agent": "investigator", "change": False, "text": "계획"})
    inv.submit_assessment({"judgments": js, "investigation_summary": "요약"})
    vs = []
    for s in signals:
        if s["id"] == "S2":
            vs.append(_verdict("S2", "UPHOLD", s["evidence_ids"], ("⑨",)))
        elif s["id"] in needs_more:
            vs.append({**_verdict(s["id"], "NEEDS_MORE", s["evidence_ids"]), "request": request})
        else:
            vs.append(_verdict(s["id"], "UPHOLD", s["evidence_ids"]))
    inv.submit_verdicts({"verdicts": vs})
    return inv, tools, {s["id"]: s for s in signals}


def _item(sid="S5", outcome="RECHECKED", label="CONTRADICTS", eids=(), finding="최근 네 분기 추이를 다시 확인했다.", q=""):
    return {"signal_id": sid, "outcome": outcome, "label": label, "finding": finding, "evidence_ids": list(eids),
            "manager_question": q}


def test_needs_more_must_say_what_to_check_and_becomes_a_followup_request():
    inv, tools, signals = _ready()
    js = [{"signal_id": s["id"], "assumption_ids": ["A1"], "label": "CONTRADICTS", "magnitude": 0.5, "confidence": 0.6,
           "rationale": "사유", "evidence_ids": s["evidence_ids"]} for s in signals]
    inv.plans.append({"agent": "investigator", "change": False, "text": "계획"})
    inv.submit_assessment({"judgments": js, "investigation_summary": ""})
    vs = [_verdict(s["id"], "UPHOLD", s["evidence_ids"]) for s in signals]
    vs[0] = _verdict(signals[0]["id"], "NEEDS_MORE", signals[0]["evidence_ids"])  # 요청(request) 없이
    with pytest.raises(ToolInputError, match="request에 한 문장"):
        inv.submit_verdicts({"verdicts": vs})
    vs[0]["request"] = "  지난 네 분기의   종목 수 추이를 확인한다. "
    assert inv.submit_verdicts({"verdicts": vs})["accepted"]
    reqs = inv.followup_requests()
    assert [(r["signal_id"], r["request"], r["label_before"]) for r in reqs] == [
        (signals[0]["id"], "지난 네 분기의 종목 수 추이를 확인한다.", "CONTRADICTS")]
    schema = next(t for t in inv.specs("redteam") if t.name == "submit_verdicts").schema
    item = schema["properties"]["verdicts"]["items"]
    assert "request" in item["properties"] and "request" not in item["required"]  # NEEDS_MORE 일 때만 코드가 요구한다


def test_followup_tool_is_closed_outside_the_followup_step():
    inv, tools, signals = _reviewed()
    with pytest.raises(ToolInputError, match="추가 조사 요청을 처리하는 단계가 아닙니다"):
        tools["submit_followup"].handler({"followups": [_item(eids=["E8"])]})
    assert inv.followup is None
    assert "submit_followup" in [t.name for t in inv.specs("investigator")]
    assert "submit_followup" not in [t.name for t in inv.specs("redteam")]


def test_rechecked_needs_a_lookup_in_this_step_and_must_cite_its_evidence():
    inv, tools, signals = _reviewed()
    assert [r["signal_id"] for r in inv.start_followup()] == ["S5"]
    with pytest.raises(ToolInputError, match="조회한 기록이 없습니다"):
        tools["submit_followup"].handler({"followups": [_item(eids=["E8"])]})
    trend = tools["trend"].handler({"cik": CIK, "n_quarters": 4})  # 요청한 내용(여러 분기 추이)을 다시 조회
    with pytest.raises(ToolInputError, match=f"이번 단계에서 조회한 근거 \\['{trend['evidence_id']}'\\]"):
        tools["submit_followup"].handler({"followups": [_item(eids=["E8"])]})  # 예전 근거만 인용
    with pytest.raises(ToolInputError, match="근거 데이터에 없는 숫자"):
        tools["submit_followup"].handler({"followups": [_item(eids=[trend["evidence_id"]],
                                                              finding="순매도 비율이 -63.2%였다.")]})
    out = tools["submit_followup"].handler({"followups": [_item(eids=[trend["evidence_id"], "E8"])]})
    assert out == {**out, "accepted": True, "answered": 1, "rechecked": 1, "public_data_unavailable": 0, "changed": 0}
    f = inv.followup
    assert f["status"] == "submitted" and f["max_lookups"] == FOLLOWUP_LOOKUPS_MAX
    assert [(x["tool"], x["ok"], x["evidence_id"], x["new"]) for x in f["lookups"]] == [("trend", True, trend["evidence_id"], True)]
    it = f["items"][0]
    assert (it["label_before"], it["label_after"], it["changed"], it["tools"]) == ("CONTRADICTS", "CONTRADICTS", False, ["trend"])
    assert it["new_evidence_ids"] == [trend["evidence_id"]] and it["ask_manager"] is False and it["manager_question"] == ""
    with pytest.raises(ToolInputError, match="단계가 아닙니다"):  # 한 번만 받는다
        tools["submit_followup"].handler({"followups": [_item(eids=[trend["evidence_id"]])]})


def test_public_data_unavailable_needs_reason_uncertain_label_and_a_manager_question():
    inv, tools, signals = _reviewed(needs_more=("S6",), request="그 옵션이 헤지용인지 확인해야 판정이 정해진다.")
    inv.start_followup()
    base = dict(sid="S6", outcome="PUBLIC_DATA_UNAVAILABLE", finding="13F에는 옵션의 목적이 실리지 않아 공개 자료로 답할 수 없다.")
    cases = [
        (_item(**{**base, "label": "CONTRADICTS"}), "UNCERTAIN"),
        (_item(**{**base, "label": "UNCERTAIN"}), "manager_question"),
        (_item(**{**base, "label": "UNCERTAIN", "q": "S6 옵션의 목적을 알려 주십시오."}), "번호를 넣지 않습니다"),
        (_item(**{**base, "label": "UNCERTAIN", "finding": " ", "q": "옵션의 목적을 알려 주십시오."}), "finding"),
        (_item(**{**base, "label": "UNCERTAIN", "sid": "S1", "q": "옵션의 목적을 알려 주십시오."}), "요청한 신호가 아닙니다"),
    ]
    for item, message in cases:
        with pytest.raises(ToolInputError, match=message):
            tools["submit_followup"].handler({"followups": [item]})
    q = "분기말에 보유한 옵션 포지션의 목적과 현재 옵션 사용 정책을 설명해 주십시오."
    out = tools["submit_followup"].handler({"followups": [_item(**{**base, "label": "UNCERTAIN", "q": q})]})
    assert out["public_data_unavailable"] == 1 and out["changed"] == 1
    it = inv.followup["items"][0]
    assert it["outcome"] == "PUBLIC_DATA_UNAVAILABLE" and it["ask_manager"] and it["manager_question"] == q
    assert inv.followup["lookups"] == [] and it["tools"] == []  # 조회를 지어내지 않는다


def test_every_request_must_be_answered_once():
    inv, tools, signals = _reviewed(needs_more=("S5", "S6"))
    inv.start_followup()
    trend = tools["trend"].handler({"cik": CIK, "n_quarters": 4})
    one = _item(eids=[trend["evidence_id"]])
    with pytest.raises(ToolInputError, match="답하지 않은 신호가 있습니다: \\['S6'\\]"):
        tools["submit_followup"].handler({"followups": [one]})
    with pytest.raises(ToolInputError, match="두 번"):
        tools["submit_followup"].handler({"followups": [one, one]})


def test_followup_step_blocks_rewriting_tools_and_the_brief_and_caps_lookups():
    inv, tools, signals = _reviewed()
    inv.start_followup()
    with pytest.raises(ToolInputError, match="다시 하지 않습니다"):
        tools["screen_signals"].handler(ARGS)
    with pytest.raises(ToolInputError, match="다시 하지 않습니다"):
        tools["evaluate_assumptions"].handler(ARGS)
    with pytest.raises(ToolInputError, match="먼저 submit_followup"):
        tools["submit_brief"].handler({})
    tools["consult_playbook"].handler({"topic": "13f-limits-and-pitfalls"})  # 참고 자료는 조회 수에 넣지 않는다
    for n in range(FOLLOWUP_LOOKUPS_MAX):
        tools["trend"].handler({"cik": CIK, "n_quarters": 2 + n})
    with pytest.raises(ToolInputError, match=f"조회 한도\\({FOLLOWUP_LOOKUPS_MAX}회\\)"):
        tools["list_quarters"].handler({"cik": CIK})
    assert len(inv.followup["lookups"]) == FOLLOWUP_LOOKUPS_MAX
    closed = inv.close_followup()  # 제출 없이 닫힘(하네스)
    assert closed["status"] == "not_submitted" and inv.followup["items"] == []
    tools["list_quarters"].handler({"cik": CIK})  # 단계가 닫히면 다시 평소대로


def _followed_up(outcome="RECHECKED"):
    inv, tools, signals = _reviewed(needs_more=("S5",))
    inv.start_followup()
    if outcome == "RECHECKED":
        trend = tools["trend"].handler({"cik": CIK, "n_quarters": 4})
        item = _item(label="UNCERTAIN", eids=[trend["evidence_id"]], finding="추이를 다시 봤지만 순매도가 이어졌는지 판단할 수 없다.",
                     q="최근 분기에 보유 주식이 줄어든 배경을 설명해 주십시오.")
    else:
        item = _item(outcome="PUBLIC_DATA_UNAVAILABLE", label="UNCERTAIN", finding="공개 자료에 없다.",
                     q="최근 분기에 보유 주식이 줄어든 배경을 설명해 주십시오.")
    tools["submit_followup"].handler({"followups": [item]})
    return inv, signals


def _brief(signals, top, discarded, questions):
    eid = signals["S1"]["evidence_ids"][0]
    st = {"A1": "WEAKENED", "A2": "WEAKENED", "A3": "BROKEN", "A4": "UNVERIFIABLE"}
    return {"overall": {"recommendation": "WATCH", "headline": "순매도가 이어져 관찰대상 편입 검토를 권고한다.", "summary": "요약이다."},
            "assumption_status": [{"assumption_id": k, "status": v, "summary": "설명이다.", "evidence_ids": [eid]} for k, v in st.items()],
            "top_signals": top, "discarded": discarded, "ddq_questions": questions}


@pytest.mark.parametrize("outcome", ["RECHECKED", "PUBLIC_DATA_UNAVAILABLE"])
def test_brief_must_carry_the_followup_result(outcome):
    inv, signals = _followed_up(outcome)
    s5, drop = signals["S5"], [{"signal_id": "S2", "reason": "선정 논리와 무관하다."}]
    linked = {"question": "최근 분기에 보유 주식이 줄어든 배경을 설명해 주십시오.", "priority": "must", "assumption_id": "A2",
              "signal_id": "S5", "reason": "추가 조사에서 판단을 보류했다.", "catch_all": False}
    with pytest.raises(ToolInputError, match="추가 조사한 신호 S5가 브리프에 없습니다"):
        inv.submit_brief(_brief(signals, [], drop, _questions()))
    with pytest.raises(ToolInputError, match="'판단 보류'\\(UNCERTAIN\\)"):
        inv.submit_brief(_brief(signals, [_top(s5, "NEEDS_MORE")], drop, _questions(linked)))  # direction 이 예전 판정(흔듦)
    with pytest.raises(ToolInputError, match="signal_id 'S5'"):
        inv.submit_brief(_brief(signals, [_top(s5, "NEEDS_MORE", direction="UNCERTAIN")], drop, _questions()))
    r = inv.submit_brief(_brief(signals, [_top(s5, "NEEDS_MORE", direction="UNCERTAIN")], drop, _questions(linked)))
    assert r["accepted"] and inv.brief["top_signals"][0]["direction"] == "UNCERTAIN"
    assert [q["signal_id"] for q in inv.brief["ddq_questions"]][:1] == ["S5"]


def test_brief_check_is_skipped_when_the_followup_was_not_submitted():
    inv, tools, signals = _reviewed()
    inv.start_followup()
    inv.close_followup()
    drop = [{"signal_id": "S2", "reason": "무관하다."}]
    assert inv.submit_brief(_brief(signals, [], drop, _questions()))["accepted"]  # 예전과 같은 검사만


# ---------------------------------------------------------------- 하네스(가짜 실행 계층)
class FakeSession:
    """실제 실행 계층처럼 send(prompt, done, nudge, max_nudges) 안에서 재촉한다. 단계(steps)마다 요청 하나를 처리한다."""

    def __init__(self, agent, tools, emit, steps, backend):
        self.agent, self.tools, self.emit, self.steps = agent, {t.name: t for t in tools}, emit, steps
        self.log, self.prompts = backend.log, backend.prompts

    async def send(self, prompt, done=None, nudge="", max_nudges=2):
        self.log.append((self.agent, "send", max_nudges))
        self.prompts.append((self.agent, prompt))
        self.steps.pop(0)(self, prompt)
        n = 0
        while done is not None and not done() and n < max_nudges:
            n += 1
            self.emit(self.agent, "nudge", text=nudge)
            self.log.append((self.agent, "nudge", max_nudges))
            if self.steps and getattr(self.steps[0], "nudge_step", False):
                self.steps.pop(0)(self, nudge)

    def say(self, text):
        self.emit(self.agent, "text", text=text)

    def call(self, name, args):
        self.emit(self.agent, "tool_call", tool=name, input=json.loads(json.dumps(args)))
        try:
            out = self.tools[name].handler(args)
        except ToolInputError as e:
            self.emit(self.agent, "tool_result", tool=name, ok=False, ms=0, error=str(e))
            raise
        self.emit(self.agent, "tool_result", tool=name, ok=True, ms=0, output=out)
        return out


class FakeBackend:
    name, model = "fake", "fake-model"

    def __init__(self, steps):
        self.steps, self.log, self.prompts = steps, [], []

    @asynccontextmanager
    async def session(self, *, agent, system, tools, emit, max_turns=40):
        yield FakeSession(agent, tools, emit, self.steps[agent], self)


def _investigate(s, prompt):
    s.say("조사 계획: 순매도 10% 이내(A2)와 옵션 미사용(A3)의 반증 조건부터 확인한다.")
    s.call("search_manager", {"name": "Sample Value"})
    s.call("evaluate_assumptions", ARGS)
    signals = s.call("screen_signals", ARGS)["signals"]
    s.signals = {x["id"]: x for x in signals}
    js = [{"signal_id": x["id"], "assumption_ids": [] if x["id"] == "S2" else ["A2"],
           "label": "IRRELEVANT" if x["id"] == "S2" else "CONTRADICTS", "magnitude": 0.5, "confidence": 0.6,
           "rationale": "사유", "evidence_ids": x["evidence_ids"]} for x in signals]
    s.call("submit_assessment", {"judgments": js, "investigation_summary": "요약"})


def _redteam(needs_more):
    def step(s, prompt):
        s.say("검증 계획: 순매도 신호부터 다시 본다.")
        judged = json.loads(prompt.split("[검증 대상 신호]\n")[1].split("\n\n[")[0])
        vs = []
        for x in judged:
            if x["id"] == "S2":
                vs.append(_verdict("S2", "UPHOLD", x["evidence_ids"], ("⑨",)))
            elif x["id"] in needs_more:
                vs.append({**_verdict(x["id"], "NEEDS_MORE", x["evidence_ids"]), "request": REQUEST})
            else:
                vs.append(_verdict(x["id"], "UPHOLD", x["evidence_ids"]))
        s.call("submit_verdicts", {"verdicts": vs})
    return step


def _recheck(s, prompt):
    assert prompt.startswith("[반대 측 추가 조사 요청]") and "submit_followup" in prompt and REQUEST in prompt
    assert isinstance(prompt, agents.Prompt) and prompt.lead.startswith("반대 측이 요청 끝의")  # Codex 경로: 지침을 앞에
    with pytest.raises(ToolInputError):
        s.call("screen_signals", ARGS)  # 판정의 바탕을 다시 쓰는 도구는 막힌다
    s.say("여러 분기 추이에서 순매도가 이어졌는지 확인한다.")
    trend = s.call("trend", {"cik": CIK, "n_quarters": 4})
    s.call("submit_followup", {"followups": [
        _item(label="UNCERTAIN", eids=[trend["evidence_id"]], finding="추이를 다시 봤지만 원인은 공시로 가를 수 없다.",
              q="최근 분기에 보유 주식이 줄어든 배경을 설명해 주십시오.")]})
    s.say("추가 조사 결과 1건을 제출했다.")


def _unavailable(s, prompt):
    s.call("submit_followup", {"followups": [
        _item(outcome="PUBLIC_DATA_UNAVAILABLE", label="UNCERTAIN", finding="13F에는 매도 이유가 실리지 않는다.",
              q="최근 분기에 보유 주식이 줄어든 배경을 설명해 주십시오.")]})


def _write_brief(direction="UNCERTAIN", link=True):
    def step(s, prompt):
        sig = s.signals["S5"]
        q = {"question": "최근 분기에 보유 주식이 줄어든 배경을 설명해 주십시오.", "priority": "must", "assumption_id": "A2",
             "signal_id": "S5", "reason": "추가 조사에서 판단을 보류했다.", "catch_all": False}
        eid = sig["evidence_ids"][0]
        s.call("submit_brief", {
            "overall": {"recommendation": "WATCH", "headline": "순매도가 이어져 관찰대상 편입 검토를 권고한다.", "summary": "요약이다."},
            "assumption_status": [{"assumption_id": a, "status": st, "summary": "설명이다.", "evidence_ids": [eid]}
                                  for a, st in (("A1", "HOLDS"), ("A2", "WEAKENED"), ("A3", "BROKEN"), ("A4", "UNVERIFIABLE"))],
            "top_signals": [_top(sig, "NEEDS_MORE", direction=direction)] if direction else [],
            "discarded": [{"signal_id": "S2", "reason": "선정 논리와 무관하다."}],
            "changes_since_last": [], "ddq_questions": _questions(q) if link else _questions()})
    return step


def _run(tmp_path, monkeypatch, backend):
    monkeypatch.chdir(tmp_path)  # demo_runs 가 없는 곳에서(지난 점검이 섞이지 않게)
    path = tmp_path / "confirmed.json"
    path.write_text(json.dumps(_asm(), ensure_ascii=False), encoding="utf-8")
    result = run.main(["--source", "fixture", "--fixture-dir", str(FX), "--manager", "Sample Value", "--thesis", THESIS,
                       "--assumptions-file", str(path), "--out", str(tmp_path / "runs")], backend=backend)
    saved = json.loads((tmp_path / "runs" / f"{result['run_id']}.json").read_text(encoding="utf-8"))
    return result, saved["events"], saved


def test_pipeline_runs_one_followup_round_before_the_brief_and_logs_it(tmp_path, monkeypatch):
    brief = _write_brief()
    backend = FakeBackend({"investigator": [_investigate, _recheck, brief], "redteam": [_redteam({"S5"})]})
    result, events, saved = _run(tmp_path, monkeypatch, backend)
    assert result["status"] == "completed", result["error"]
    phases = [e["name"] for e in events if e["kind"] == "phase"]
    assert phases == ["decompose", "investigate", "redteam", "followup", "brief", "done"]
    assert [x for x in backend.log if x[0] == "investigator"] == [("investigator", "send", 2), ("investigator", "send", 1),
                                                                   ("investigator", "send", 2)]  # 추가 조사는 재촉 1번까지
    req = next(e for e in events if e["kind"] == "followup_requested")
    assert req["agent"] == "harness" and req["count"] == 1 and req["max_lookups"] == FOLLOWUP_LOOKUPS_MAX
    assert req["requests"][0] == {**req["requests"][0], "signal_id": "S5", "request": REQUEST, "label_before": "CONTRADICTS"}
    done = next(e for e in events if e["kind"] == "followup_done")
    assert (done["status"], done["lookups"], done["tools"], done["changed"]) == ("submitted", 1, ["trend"], 1)
    assert done["items"][0]["label_before"] == "CONTRADICTS" and done["items"][0]["label_after"] == "UNCERTAIN"
    assert done["text"] == "다시 조회 1회 · 판정 갱신 S5 흔듦 → 판단 보류"
    # 추가 조사 단계의 조회·반려·제출은 그 단계 안에 기록된다
    at = next(i for i, e in enumerate(events) if e["kind"] == "phase" and e["name"] == "followup")
    to = next(i for i, e in enumerate(events) if e["kind"] == "phase" and e["name"] == "brief")
    in_step = [e for e in events[at:to] if e["kind"] == "tool_result"]
    assert [(e["tool"], e["ok"]) for e in in_step] == [("screen_signals", False), ("trend", True), ("submit_followup", True)]
    f = result["followup"]
    assert f["status"] == "submitted" and f["items"][0]["evidence_ids"] == [f["lookups"][0]["evidence_id"]]
    brief_prompt = [p for a, p in backend.prompts if a == "investigator"][-1]
    assert "[추가 조사 결과]" in brief_prompt and '"label_after": "UNCERTAIN"' in brief_prompt
    assert run.verify_integrity(events, saved["result"]["integrity"]) is True
    assert result["brief"]["top_signals"][0]["direction"] == "UNCERTAIN"


def test_brief_prompt_carries_the_followup_result(tmp_path, monkeypatch):
    brief = _write_brief()
    backend = FakeBackend({"investigator": [_investigate, _unavailable, brief], "redteam": [_redteam({"S5"})]})
    result, events, _ = _run(tmp_path, monkeypatch, backend)
    assert result["status"] == "completed", result["error"]
    done = next(e for e in events if e["kind"] == "followup_done")
    assert done["lookups"] == 0 and done["items"][0]["outcome"] == "PUBLIC_DATA_UNAVAILABLE"
    assert "공개 자료로 확인 불가 S5(운용사 질의로)" in done["text"]
    q = next(q for q in result["brief"]["ddq_questions"] if q["signal_id"] == "S5")
    assert q["question"] == result["followup"]["items"][0]["manager_question"]  # 확인 불가 기록이 운용사 질의가 된다


def test_no_followup_step_without_a_request(tmp_path, monkeypatch):
    backend = FakeBackend({"investigator": [_investigate, _write_brief(direction=None, link=False)],
                           "redteam": [_redteam(set())]})
    result, events, _ = _run(tmp_path, monkeypatch, backend)
    assert result["status"] == "completed", result["error"]
    assert "followup" not in [e.get("name") for e in events if e["kind"] == "phase"]
    assert not [e for e in events if e["kind"].startswith("followup")]
    assert result["followup"] is None and len([x for x in backend.log if x[:2] == ("investigator", "send")]) == 2


def test_unanswered_followup_is_closed_after_one_nudge_and_the_brief_goes_on(tmp_path, monkeypatch):
    def silent(s, prompt):
        s.say("확인해 보겠다.")

    def still_silent(s, nudge):
        assert "submit_followup" in nudge

    still_silent.nudge_step = True
    brief = _write_brief(direction="CONTRADICTS", link=False)
    backend = FakeBackend({"investigator": [_investigate, silent, still_silent, brief], "redteam": [_redteam({"S5"})]})
    result, events, _ = _run(tmp_path, monkeypatch, backend)
    assert result["status"] == "completed", result["error"]
    assert [k for a, k, n in backend.log if a == "investigator"] == ["send", "send", "nudge", "send"]
    done = next(e for e in events if e["kind"] == "followup_done")
    assert done["status"] == "not_submitted" and done["items"] == [] and "제출되지 않았다" in done["text"]
    assert result["followup"]["status"] == "not_submitted"


# ---------------------------------------------------------------- 화면: '조사 과정'에 추가 조사 단계로 묶인다
NODE = shutil.which("node")
JS = Path(__file__).resolve().parent.parent / "web" / "assets" / "js"


@pytest.mark.skipif(not NODE or not (JS / "model.js").exists(), reason="node 또는 web 화면이 없음")
def test_activity_groups_followup_events_into_their_own_phase(tmp_path, monkeypatch):
    backend = FakeBackend({"investigator": [_investigate, _recheck, _write_brief()], "redteam": [_redteam({"S5"})]})
    result, events, _ = _run(tmp_path, monkeypatch, backend)
    script = f"""
      const M = await import({json.dumps((JS / 'model.js').as_uri())});
      const L = await import({json.dumps((JS / 'labels.js').as_uri())});
      const phases = M.buildActivity({json.dumps(events, ensure_ascii=False)});
      const p = phases.find(x => x.name === 'followup');
      console.log(JSON.stringify({{ names: phases.map(x => x.name), label: p.label, icon: p.icon,
        items: p.items.map(x => x.kind === 'tool' ? x.tool + ':' + x.status : x.kind + (x.stage ? ':' + x.stage : '')),
        done: p.items.find(x => x.stage === 'done'), optional: L.PHASES.followup.optional, tool: L.TOOLS.submit_followup }}));"""
    out = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
    js = json.loads(out.stdout)
    assert js["names"] == ["decompose", "investigate", "redteam", "followup", "brief", "done"]
    assert js["label"] == "추가 조사" and js["icon"] == "refresh" and js["optional"] is True
    assert js["items"][0] == "followup:request" and js["items"][-1] == "followup:done"
    assert {"screen_signals:rejected", "trend:ok", "submit_followup:ok"} <= set(js["items"])
    assert js["done"]["lookups"] == 1 and js["done"]["items"][0]["label_after"] == "UNCERTAIN"
    assert js["tool"]["submit"] is True
