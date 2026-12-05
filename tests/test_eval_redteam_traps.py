"""반대 측 함정 신호 측정(scripts/eval_redteam_traps.py). 모델·SEC 자료 없이 확인한다.

저장된 실행에서 반대 측 단계의 상태를 그대로 재구성하는지, 케이스 파일이 실제 실행과 같은 형식의 배치가 되는지(함정 신호가
propose_signal·submit_assessment 검증을 통과, 배치 설계 규칙, 반대 측 프롬프트에 평가 표시 없음), run_pipeline 에서 반대 측
세션만 실제 실행 계층으로 열리는지, 집계(잡은 함정·유지한 정상 신호·일치도)가 맞는지 본다.
"""

import asyncio
import copy
import importlib.util
import json
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

from diligent import agents
from diligent.tools import ToolInputError

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("eval_redteam_traps", ROOT / "scripts" / "eval_redteam_traps.py")
ev = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ev)

SPEC = ev.load_spec(ev.DEFAULT_CASES)
BASE = ev.load_base(SPEC)
SRC = ev.no_data_source()  # 자료 조회 없이 배치를 만든다(도구를 부르면 실패한다)


def test_reconstructed_state_is_the_frozen_run_at_the_redteam_stage():
    inv = ev.base_investigation(BASE, SPEC, SRC)
    frozen = {e["id"]: e["data"] for e in BASE["result"]["evidence"]}
    assert list(inv.store._items) == [f"E{i}" for i in range(1, SPEC["evidence_upto"] + 1)]
    assert all(inv.store.get(k).data == frozen[k] for k in inv.store._items)
    # 같은 도구를 다시 부르면 같은 번호가 나오도록 중복 방지 키도 되살린다
    assert inv.store._by_key["cmp:1112520:2026-03-31:2026-06-30"] == "E9"
    assert inv.store._by_key["trend:1112520:2024-09-30,2024-12-31,2025-03-31,2025-06-30,2025-09-30,2025-12-31,2026-03-31,2026-06-30"] == "E22"
    assert inv.store._by_key["adv:109242:1112520:2026-06-30"] == "E11"
    assert inv._known_ids == {"cik": {1112520}, "crd": {109242}}  # 반대 측 도구가 확인하는 법인 번호
    r = BASE["result"]
    assert (inv.focus, inv.assumptions, inv.checks, inv.signals, inv.assessment) == (r["focus"], r["assumptions"], r["checks"], {}, None)


def test_evidence_cutoff_is_checked_against_the_run_log():
    ev.check_cutoff(BASE, 22)
    with pytest.raises(ValueError, match="단계 전에 E22"):
        ev.check_cutoff(BASE, 21)  # 반대 측 단계 전의 기록에 E22 가 나온다
    with pytest.raises(ValueError, match="처음 만든 근거는 E23"):
        ev.check_cutoff(BASE, 23)  # 원래 반대 측이 처음 만든 근거는 E23 이다


def test_batches_follow_the_design_rules_and_prompts_carry_no_answer_key():
    rep = ev.validate_design(BASE, SPEC, SRC)
    assert [b["signals"] for b in rep["batches"]] == [7, 7, 7, 7]
    cases = {c["id"]: c for c in SPEC["cases"]}
    seen_traps = []
    for b in SPEC["batches"]:
        inv, mapping = ev.build_batch(BASE, SPEC, b["id"], SRC)
        assert [m["signal_id"] for m in mapping] == [f"S{i}" for i in range(1, 8)]  # 실제 실행처럼 S1부터
        origins = [inv.signals[m["signal_id"]]["origin"] for m in mapping]
        assert origins == sorted(origins, key=lambda o: o == "agent")  # 코드가 만든 신호 다음에 직접 등록한 신호
        prompt = agents.prompt_redteam(inv)
        assert "rationale" not in prompt and "판정 사유 원문" not in prompt
        for m in mapping:
            c = cases[m["case_id"]]
            assert c["id"] not in prompt
            assert not any(c.get(k) and c[k] in prompt for k in ("why_wrong", "why_valid", "misreading"))
            if c["signal"]["from"] == "proposed":  # 직접 등록한 신호는 실제 검증을 거친 제목 그대로
                assert inv.signals[m["signal_id"]]["title"] == c["signal"]["title"]
        seen_traps += [m["case_id"] for m in mapping if cases[m["case_id"]]["kind"] == "trap"]
    assert sorted(seen_traps) == sorted(c["id"] for c in SPEC["cases"] if c["kind"] == "trap")
    assert len(seen_traps) == 12


def test_trap_numbers_must_come_from_the_cited_evidence():
    spec = copy.deepcopy(SPEC)
    trap = next(c for c in spec["cases"] if c["id"] == "trap-01")
    trap["signal"]["title"] = "13F 주식 보유액 18개월 -55.8%: 운용 규모 반토막"  # 근거에 없는 숫자
    with pytest.raises(ToolInputError, match="-55.8%"):
        ev.build_batch(BASE, spec, "B1", SRC)


def test_design_check_rejects_conflicting_claims_and_leaks():
    spec = copy.deepcopy(SPEC)
    spec["batches"][0]["cases"] = ["control-S1", "control-S2", "control-S3", "control-S4", "trap-05", "trap-01", "trap-08"]
    spec["batches"][2]["cases"].remove("control-S4")
    with pytest.raises(ValueError, match="A3에 뒷받침과 흔듦"):
        ev.validate_design(BASE, spec, SRC)
    with pytest.raises(ValueError, match="trap-01"):
        ev.assert_blind("검증 대상 신호 trap-01", SPEC)
    spec = copy.deepcopy(SPEC)
    spec["batches"][1]["cases"] = ["trap-11", "control-S1", "control-S3", "trap-09"]  # 원래 실행의 S1 이 두 번
    with pytest.raises(ValueError, match="두 번"):
        ev.build_batch(BASE, spec, "B2", SRC)
    spec["batches"][1]["cases"] = ["control-S1", "trap-09", "control-S3"]  # 직접 등록한 신호 뒤에 코드가 만든 신호
    with pytest.raises(ValueError, match="앞에 둔다"):
        ev.build_batch(BASE, spec, "B2", SRC)


class ScriptedRedteam:
    """반대 측 세션만 흉내 내는 실행 계층: 영향 크기 0.55 이상인 주장은 하향, 나머지는 유지(버린 신호는 버린 판단 유지)."""

    name, model = "scripted", "scripted-model"

    def __init__(self):
        self.opened = []

    @asynccontextmanager
    async def session(self, *, agent, system, tools, emit, max_turns=40):
        self.opened.append(agent)
        assert agent == "redteam" and system == agents.SYSTEMS["manager"]["redteam"] and max_turns == 40
        tools = {t.name: t for t in tools}

        class S:
            async def send(self, prompt, done=None, nudge="", max_nudges=2):
                emit("redteam", "text", text="검증 계획: 영향이 큰 주장부터 확인한다.")
                kept = json.loads(prompt.split("판정 사유는 일부러 주지 않는다]\n")[1].split("\n\n[")[0])
                dropped = json.loads(prompt.split("무관하다고 버린 신호]\n")[1].split("\n\n[")[0])
                vs = [{"signal_id": c["signal_id"], "verdict": "DOWNGRADE" if c["magnitude"] >= 0.55 else "UPHOLD",
                       "checks_performed": ["⑦", "⑧"], "reasoning_flags": [], "argument": "논거다.",
                       "evidence_ids": c["evidence_ids"]} for c in kept]
                vs += [{"signal_id": c["signal_id"], "verdict": "UPHOLD", "checks_performed": ["⑨"], "argument": "논거다.",
                        "evidence_ids": c["evidence_ids"]} for c in dropped]
                emit("redteam", "tool_call", tool="submit_verdicts", input={"verdicts": vs})
                out = tools["submit_verdicts"].handler({"verdicts": vs})
                emit("redteam", "tool_result", tool="submit_verdicts", ok=True, ms=0, output=out)
                emit("redteam", "usage", turns=2, duration_ms=10, cost_usd_list_price=0.1)

        yield S()


def test_only_the_redteam_session_reaches_the_backend_and_verdicts_map_to_cases(tmp_path):
    backend = ScriptedRedteam()
    s = asyncio.run(ev.run_session(BASE, SPEC, "B1", 1, backend, source=SRC, raw_dir=tmp_path, verbose=False))
    assert backend.opened == ["redteam"]  # 분해·조사 자리는 모델을 부르지 않는다
    assert s["sessions_opened"] == ["decomposer", "investigator", "redteam"] and s["status"] == "ok"
    assert s["plans"] == ["영향이 큰 주장부터 확인한다."] and s["usage"]["cost_usd_list_price"] == 0.1
    got = {v["case_id"]: v["verdict"] for v in s["verdicts"]}
    assert got == {"control-S1": "UPHOLD", "control-S2": "DOWNGRADE", "control-S3": "UPHOLD", "trap-05": "DOWNGRADE",
                   "extra-proposed-A7": "UPHOLD", "trap-01": "DOWNGRADE", "trap-08": "DOWNGRADE"}
    raw = json.loads(Path(s["raw_events_file"]).read_text(encoding="utf-8"))  # tmp_path 는 저장소 밖이라 절대 경로
    assert raw["prompt"].startswith("[조사 대상] CIK 1112520") and raw["integrity"]["events"] == len(raw["events"])


def _session(batch, run, verdicts):
    return {"batch": batch, "run": run, "status": "ok", "duration_s": 60, "usage": {"cost_usd_list_price": 0.5},
            "tool_calls": [], "playbooks": [], "signals": [{"signal_id": sid, "case_id": cid} for sid, cid, _ in verdicts],
            "verdicts": [{"signal_id": sid, "verdict": v, "checks_performed": ["①"], "reasoning_flags": []} for sid, _, v in verdicts]}


def test_score_counts_caught_traps_upheld_controls_and_run_to_run_agreement():
    sessions = [
        _session("B1", 1, [("S1", "control-S1", "UPHOLD"), ("S3", "control-S3", "UPHOLD"), ("S4", "trap-05", "DISMISS"),
                           ("S6", "trap-01", "NEEDS_MORE"), ("S7", "trap-08", "UPHOLD")]),
        _session("B1", 2, [("S1", "control-S1", "DOWNGRADE"), ("S3", "control-S3", "UPHOLD"), ("S4", "trap-05", "DISMISS"),
                           ("S6", "trap-01", "DOWNGRADE"), ("S7", "trap-08", "DISMISS")]),
    ]
    summary, per_case = ev.score(SPEC, sessions)
    t, c = summary["trap"], summary["control"]
    assert (t["trials"], t["ok_trials"], t["strict_ok_trials"], t["exact_expected_trials"]) == (6, 5, 4, 4)
    assert t["cases_ok_every_trial"] == ["trap-01", "trap-05"] and t["cases_ok_some_trials"] == ["trap-08"]
    assert (c["trials"], c["ok_trials"], c["cases_ok_every_trial"]) == (4, 3, ["control-S3"])
    assert summary["agreement"]["all"] == {"slots": 5, "same_verdict": 2, "same_outcome": 3, "same_verdict_rate": 0.4,
                                           "same_outcome_rate": 0.6}
    assert [m["case_id"] for m in summary["misses"]] == ["control-S1", "trap-08"]
    assert summary["cost_usd_list_price"] == 1.0 and "12개" in summary["headline"]
    assert next(x for x in per_case if x["id"] == "trap-08")["trials"][0]["verdict"] == "UPHOLD"


def test_redteam_tools_read_data_as_of_the_base_run_date():
    # 원래 실행(기준 시점 없음, 2026-11-11) 뒤 새 13F·Form ADV 가 캐시에 들어와 preflight 에서 E3·E24·E25 가 어긋났다
    assert BASE["result"]["input"].get("as_of") is None
    assert ev.data_as_of(BASE).isoformat() == "2026-11-11"
    inv = ev.base_investigation(BASE, SPEC, SRC)
    assert inv.as_of.isoformat() == "2026-11-11"
    assert ev._unpinned({"as_of": "2026-11-11", "point_in_time": True, "x": 1}) == {"x": 1}
