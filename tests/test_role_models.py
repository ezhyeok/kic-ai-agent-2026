"""역할별 모델(DILIGENT_MODEL_<역할>)과 반대 측을 OpenAI 모델로 돌리는 Codex 실행 계층(diligent/codex.py).

모델·Codex CLI 를 부르지 않는다. Claude 세션은 ClaudeSDKClient 를, Codex 는 asyncio.create_subprocess_exec 를 가짜로 바꿔
역할별 모델이 세션에 들어가는지, 기록(사용량·세션 종료)에 남는지, Codex 를 어떤 인자로 부르는지, 받은 JSON 이 같은 제출 검증을
거치는지, 반려되면 두 번까지 다시 묻는지 본다.
"""

import asyncio
import importlib.util
import json
from pathlib import Path

import pytest
from claude_agent_sdk import ResultMessage

from diligent import agents, codex, codex_backend, llm

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("eval_redteam_traps", ROOT / "scripts" / "eval_redteam_traps.py")
ev = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ev)

SPEC = ev.load_spec(ev.DEFAULT_CASES)
BASE = ev.load_base(SPEC)
NUDGE = "아직 검증 결과가 제출되지 않았다. 버린 신호를 포함해 모든 판정을 검토해 검증 결과를 제출하라."


def _recorder():
    events = []
    return events, lambda agent, kind, **data: events.append({"agent": agent, "kind": kind, **data})


# ---------------------------------------------------------------- 역할별 모델(Claude)
def test_role_model_reads_the_per_role_variable(monkeypatch):
    monkeypatch.delenv("DILIGENT_MODEL_REDTEAM", raising=False)
    assert llm.role_model("redteam", "claude-opus-5-5") == "claude-opus-5-5"
    monkeypatch.setenv("DILIGENT_MODEL_REDTEAM", " claude-sonnet-5-5 ")
    assert llm.role_model("redteam", "claude-opus-5-5") == "claude-sonnet-5-5"
    assert llm.role_model("investigator", "claude-opus-5-5") == "claude-opus-5-5"  # 다른 역할은 기본 모델
    monkeypatch.setenv("DILIGENT_MODEL_REDTEAM", "  ")
    assert llm.role_model("redteam", "claude-opus-5-5") == "claude-opus-5-5"


def test_each_claude_session_gets_its_role_model_and_records_it(monkeypatch, tmp_path):
    seen = []

    class FakeClient:
        def __init__(self, options):
            seen.append(options)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(llm, "ClaudeSDKClient", FakeClient)
    monkeypatch.setenv("DILIGENT_MODEL_REDTEAM", "claude-sonnet-5-5")
    monkeypatch.delenv("DILIGENT_MODEL_INVESTIGATOR", raising=False)
    backend = llm.ClaudeCodeBackend(model="claude-opus-5-5", workdir=tmp_path)
    events, emit = _recorder()

    async def go():
        for agent in ("investigator", "redteam"):
            async with backend.session(agent=agent, system="지시문", tools=[], emit=emit) as s:
                assert s.model == backend.model_for(agent)

    asyncio.run(go())
    assert [o.model for o in seen] == ["claude-opus-5-5", "claude-sonnet-5-5"]
    assert [(e["agent"], e["model"]) for e in events if e["kind"] == "session_end"] == [
        ("investigator", "claude-opus-5-5"), ("redteam", "claude-sonnet-5-5")]
    assert backend.model == "claude-opus-5-5"  # 실행 결과의 model(기본 모델)은 그대로


def test_usage_record_names_the_session_model_and_what_the_cli_reported():
    class FakeClient:
        async def receive_response(self):
            yield ResultMessage(subtype="success", duration_ms=5, duration_api_ms=4, is_error=False, num_turns=2,
                                session_id="s", total_cost_usd=0.25, usage={"input_tokens": 3, "output_tokens": 40},
                                model_usage={"claude-sonnet-5-5": {"costUSD": 0.24}, "claude-haiku-5-5": {"costUSD": 0.01}})

    events, emit = _recorder()
    asyncio.run(llm.AgentSession(FakeClient(), "redteam", emit, model="claude-sonnet-5-5")._drain())
    u = events[0]
    # 금액은 세션마다 CLI 가 그 세션 모델의 정가로 계산한 값이다(역할마다 모델이 달라도 요청별 금액을 더하면 된다)
    assert (u["kind"], u["model"], u["cost_usd_list_price"], u["cost_basis"]) == ("usage", "claude-sonnet-5-5", 0.25, "delta")
    assert u["models_reported"] == ["claude-haiku-5-5", "claude-sonnet-5-5"]


# ---------------------------------------------------------------- Codex: 값 해석·출력 양식·실행 인자
def test_codex_spec_parsing():
    assert codex.parse_spec("codex") == (True, None)
    assert codex.parse_spec(" codex:gpt-6.1-sol ") == (True, "gpt-6.1-sol")
    assert codex.parse_spec("codex:") == (True, None)
    assert codex.parse_spec("gpt-6-astra") == (True, "gpt-6-astra")  # GPT 모델 이름만 적어도 Codex
    for other in ("claude-sonnet-5-5", "codexx", "", None):
        assert codex.parse_spec(other) == (False, None)


def _submit_spec(inv):
    return next(t for t in inv.specs("redteam") if t.name == "submit_verdicts")


def test_strict_schema_requires_every_key_and_nulls_are_dropped_back():
    inv, _ = ev.build_batch(BASE, SPEC, "B1", ev.no_data_source())
    raw = _submit_spec(inv).schema
    before = json.dumps(raw, sort_keys=True)
    strict = codex.strict_schema(raw)
    assert json.dumps(raw, sort_keys=True) == before  # 원래 스키마는 그대로
    item = strict["properties"]["verdicts"]["items"]
    assert sorted(item["required"]) == sorted(item["properties"]) and item["additionalProperties"] is False
    assert item["properties"]["reasoning_flags"]["type"] == ["array", "null"]  # 원래 선택 항목은 null 도 받는다
    assert item["properties"]["verdict"]["type"] == "string"  # 원래 필수 항목은 그대로
    got = codex.drop_nulls({"verdicts": [{"signal_id": "S1", "reasoning_flags": None, "assumption_ids": None,
                                          "argument": "a", "evidence_ids": []}]}, raw)
    assert got == {"verdicts": [{"signal_id": "S1", "argument": "a", "evidence_ids": []}]}


def test_codex_argv_is_read_only_ephemeral_and_ignores_user_config(tmp_path):
    system = '지시문 "따옴표"\n둘째 줄'
    argv = codex.codex_argv("/bin/codex", tmp_path / "work", tmp_path / "s.json", tmp_path / "last.txt",
                            model="gpt-6.1-sol", effort="high", developer=system)
    assert argv[:2] == ["/bin/codex", "exec"] and argv[-1] == "-"  # 프롬프트는 표준 입력
    for flag in ("--json", "--ephemeral", "--skip-git-repo-check", "--ignore-user-config", "--ignore-rules"):
        assert flag in argv
    pairs = list(zip(argv, argv[1:]))
    assert ("--sandbox", "read-only") in pairs and ("--cd", str(tmp_path / "work")) in pairs
    assert ("--model", "gpt-6.1-sol") in pairs and ("--output-schema", str(tmp_path / "s.json")) in pairs
    assert ("-c", 'web_search="disabled"') in pairs and ("-c", 'model_reasoning_effort="high"') in pairs
    assert ("--disable", "shell_tool") in pairs and ("--disable", "plugins") in pairs
    dev = next(b for a, b in pairs if a == "-c" and b.startswith("developer_instructions="))
    assert json.loads(dev.split("=", 1)[1]) == system  # TOML 문자열로 그대로 넘어간다
    assert not any("danger" in a or "CODEX_HOME" in a for a in argv)
    assert "--model" not in codex.codex_argv("codex", tmp_path, tmp_path, tmp_path, model=None, effort="high", developer="")


def test_codex_child_process_never_gets_a_different_codex_home(monkeypatch):
    monkeypatch.setenv("CODEX_HOME", "/somewhere/else")
    assert "CODEX_HOME" not in codex.child_env()


def test_toolless_codex_is_only_for_the_redteam_role(monkeypatch, tmp_path):
    monkeypatch.setenv("DILIGENT_MODEL_INVESTIGATOR", "codex")
    monkeypatch.setenv("DILIGENT_CODEX_TOOLLESS", "1")
    backend = llm.ClaudeCodeBackend(model="claude-opus-5-5", workdir=tmp_path)
    _, emit = _recorder()

    async def go():
        async with backend.session(agent="investigator", system="s", tools=[], emit=emit):
            pass

    with pytest.raises(ValueError, match="반대 측 역할에만"):
        asyncio.run(go())


def test_codex_role_model_under_claude_opens_the_tool_path_for_any_role(monkeypatch, tmp_path):
    """도구 없는 경로를 따로 고르지 않으면 codex·gpt-… 역할은 다른 역할과 같은 Codex 도구 경로(MCP 다리)로 연다."""
    from diligent.codex_backend import CodexAgentSession

    monkeypatch.delenv("DILIGENT_CODEX_TOOLLESS", raising=False)
    monkeypatch.setenv("DILIGENT_MODEL_INVESTIGATOR", "gpt-6-astra")
    monkeypatch.setenv("DILIGENT_MODEL_REDTEAM", "codex:gpt-6.1-sol")
    monkeypatch.setenv("DILIGENT_CODEX_CWD", str(tmp_path / "codex"))
    backend = llm.ClaudeCodeBackend(model="claude-opus-5-5", workdir=tmp_path)
    events, emit = _recorder()
    inv, _ = _batch()

    async def go():
        seen = []
        for agent in ("investigator", "redteam"):
            async with backend.session(agent=agent, system="s", tools=inv.specs(agent), emit=emit) as s:
                seen.append((agent, type(s), s.model, s.bridge.url.startswith("http://127.0.0.1:")))
        return seen

    seen = asyncio.run(go())
    assert seen == [("investigator", CodexAgentSession, "gpt-6-astra", True), ("redteam", CodexAgentSession, "gpt-6.1-sol", True)]
    ends = [e for e in events if e["kind"] == "session_end"]
    assert [(e["agent"], e["model"], e["backend"]) for e in ends] == [("investigator", "gpt-6-astra", "codex-cli"),
                                                                     ("redteam", "gpt-6.1-sol", "codex-cli")]


def test_claude_backend_default_model_ignores_a_gpt_default(monkeypatch, tmp_path):
    monkeypatch.delenv("DILIGENT_CLAUDE_MODEL", raising=False)
    monkeypatch.setenv("DILIGENT_MODEL", "gpt-6.1-sol")  # Codex 기본 모델로 정한 값
    assert llm.ClaudeCodeBackend(workdir=tmp_path).model == "claude-opus-5-5"
    monkeypatch.setenv("DILIGENT_MODEL", "claude-sonnet-5-5")
    assert llm.ClaudeCodeBackend(workdir=tmp_path).model == "claude-sonnet-5-5"
    monkeypatch.setenv("DILIGENT_CLAUDE_MODEL", "claude-haiku-5")
    assert llm.ClaudeCodeBackend(workdir=tmp_path).model == "claude-haiku-5"


# ---------------------------------------------------------------- Codex: 가짜 하위 프로세스로 세션 전체
class _Stdin:
    def __init__(self):
        self.data, self.closed = b"", False

    def write(self, b):
        self.data += b

    async def drain(self):
        return None

    def close(self):
        self.closed = True


class _Stream:
    def __init__(self, lines):
        self._lines = [(x + "\n").encode() for x in lines]

    def __aiter__(self):
        async def gen():
            for x in self._lines:
                yield x
        return gen()

    async def read(self):
        return b"".join(self._lines)


class _Proc:
    def __init__(self, lines, code=0, stderr=""):
        self.stdin, self.stdout, self.stderr = _Stdin(), _Stream(lines), _Stream([stderr] if stderr else [])
        self.returncode = code

    async def wait(self):
        return self.returncode

    def kill(self):
        return None


class FakeCodex:
    """asyncio.create_subprocess_exec 대신: 정해 둔 답을 차례로 돌려주고, 부른 인자·작업 폴더·환경·표준 입력을 기록한다."""

    def __init__(self, answers):
        self.answers, self.calls = list(answers), []

    async def __call__(self, *argv, stdin=None, stdout=None, stderr=None, cwd=None, env=None, limit=None, **kw):
        answer = self.answers.pop(0)
        call = {"argv": list(argv), "cwd": cwd, "env": env, "cwd_empty": not any(Path(cwd).iterdir()),
                "schema": json.loads(Path(argv[argv.index("--output-schema") + 1]).read_text(encoding="utf-8"))}
        head = [json.dumps({"type": "thread.started", "thread_id": f"t{len(self.calls) + 1}"}), json.dumps({"type": "turn.started"})]
        if answer == "fail":
            msg = json.dumps({"type": "error", "status": 400, "error": {"message": "The model is not supported."}})
            proc = _Proc(head + [json.dumps({"type": "error", "message": msg}),
                                 json.dumps({"type": "turn.failed", "error": {"message": msg}})], code=1)
        else:
            text = json.dumps(answer, ensure_ascii=False)
            Path(argv[argv.index("--output-last-message") + 1]).write_text(text, encoding="utf-8")
            usage = {"input_tokens": 30000, "cached_input_tokens": 1000, "output_tokens": 5000, "reasoning_output_tokens": 3000}
            proc = _Proc(head + [json.dumps({"type": "item.completed", "item": {"id": "i0", "type": "reasoning", "text": "근거를 대조한다."}}),
                                 json.dumps({"type": "item.completed", "item": {"id": "i1", "type": "agent_message", "text": text}}),
                                 json.dumps({"type": "turn.completed", "usage": usage})])
        call["proc"] = proc
        self.calls.append(call)
        return proc


def _batch():
    inv, mapping = ev.build_batch(BASE, SPEC, "B1", ev.no_data_source())
    return inv, mapping


def _answer(inv, *, skip_check_on=None):
    """판정마다 유지(UPHOLD). skip_check_on 신호는 필수 점검 표시를 빼서 반려되게 한다."""
    vs = []
    for j in inv.assessment["judgments"]:
        check = "⑨" if j["label"] == "IRRELEVANT" else "⑧"
        vs.append({"signal_id": j["signal_id"], "verdict": "UPHOLD",
                   "checks_performed": [] if j["signal_id"] == skip_check_on else [check],
                   "reasoning_flags": None, "assumption_ids": None, "argument": "근거와 맞는다.",
                   "evidence_ids": list(j.get("evidence_ids") or [])})
    return {"verdicts": vs}


def _session(inv, emit, tmp_path, spec="codex:gpt-6.1-sol"):
    return codex.CodexSession(agent="redteam", system=agents.SYSTEMS["manager"]["redteam"], tools=inv.specs("redteam"),
                              emit=emit, spec=spec, cli="/fake/codex", effort="high", workroot=tmp_path / "root", timeout=60)


def test_codex_redteam_gets_the_same_prompt_and_its_json_passes_the_same_validator(monkeypatch, tmp_path):
    inv, _ = _batch()
    fake = FakeCodex([_answer(inv)])
    monkeypatch.setattr(codex_backend.asyncio, "create_subprocess_exec", fake)
    events, emit = _recorder()
    prompt = agents.prompt_redteam(inv)
    s = _session(inv, emit, tmp_path)
    asyncio.run(s.send(prompt, done=lambda: inv.verdicts is not None, nudge=NUDGE))

    assert inv.verdicts is not None and len(inv.verdicts["verdicts"]) == len(inv.assessment["judgments"])
    assert "reasoning_flags" in inv.verdicts["verdicts"][0]  # null 을 지운 뒤 검증 함수가 기본값(빈 목록)을 채웠다
    call = fake.calls[0]
    sent = call["proc"].stdin.data.decode("utf-8")
    assert sent.startswith(prompt.strip())  # Claude 반대 측과 같은 프롬프트(주장 + 인용된 근거 데이터 전체)
    assert "[인용된 근거 데이터]" in sent and '"E9"' in sent
    assert "[이 실행의 진행 방식]" in sent and "명령을 실행하거나" in sent
    assert "[참고 자료(플레이북) 전체]" in sent and "13F의 한계와 흔한 함정" in sent
    dev = next(b for a, b in zip(call["argv"], call["argv"][1:]) if a == "-c" and b.startswith("developer_instructions="))
    assert json.loads(dev.split("=", 1)[1]) == agents.SYSTEMS["manager"]["redteam"]  # 같은 지시문
    assert call["cwd_empty"] and "CODEX_HOME" not in call["env"]
    assert call["schema"]["properties"]["verdicts"]["items"]["additionalProperties"] is False
    assert not any((tmp_path / "root").iterdir())  # 임시 작업 폴더는 지운다

    kinds = [e["kind"] for e in events]
    assert kinds == ["thinking", "usage", "tool_call", "tool_result"]
    usage = events[1]
    assert (usage["model"], usage["backend"], usage["cost_usd_list_price"], usage["cost_basis"]) == (
        "gpt-6.1-sol", "codex-cli", None, "subscription")
    assert (usage["input_tokens"], usage["output_tokens"], usage["reasoning_output_tokens"]) == (30000, 5000, 3000)
    assert usage["reasoning_effort"] == "high" and usage["tools_used"] == [] and usage["thread_id"] == "t1"
    assert events[3]["ok"] is True and events[3]["tool"] == "submit_verdicts"
    assert s.model == "gpt-6.1-sol" and s.usage == [{k: v for k, v in usage.items() if k not in ("agent", "kind")}]


def test_rejected_codex_answer_is_asked_again_with_the_reason(monkeypatch, tmp_path):
    inv, _ = _batch()
    fake = FakeCodex([_answer(inv, skip_check_on="S1"), _answer(inv)])
    monkeypatch.setattr(codex_backend.asyncio, "create_subprocess_exec", fake)
    events, emit = _recorder()
    asyncio.run(_session(inv, emit, tmp_path).send(agents.prompt_redteam(inv), done=lambda: inv.verdicts is not None,
                                                    nudge=NUDGE))
    assert len(fake.calls) == 2 and inv.verdicts is not None
    second = fake.calls[1]["proc"].stdin.data.decode("utf-8")
    assert "[앞선 제출과 반려 사유]" in second and "'⑧'" in second and NUDGE in second
    results = [e for e in events if e["kind"] == "tool_result"]
    assert [r["ok"] for r in results] == [False, True] and "⑧" in results[0]["error"]
    assert [e["text"] for e in events if e["kind"] == "nudge"] == [NUDGE]


def test_codex_is_asked_at_most_twice_more(monkeypatch, tmp_path):
    inv, _ = _batch()
    fake = FakeCodex([_answer(inv, skip_check_on="S1")] * 4)
    monkeypatch.setattr(codex_backend.asyncio, "create_subprocess_exec", fake)
    events, emit = _recorder()
    asyncio.run(_session(inv, emit, tmp_path).send(agents.prompt_redteam(inv), done=lambda: inv.verdicts is not None,
                                                    nudge=NUDGE))
    assert len(fake.calls) == 3 and inv.verdicts is None  # 처음 + 다시 묻기 두 번
    assert sum(1 for e in events if e["kind"] == "nudge") == 2


def test_codex_failure_is_raised_not_substituted(monkeypatch, tmp_path):
    inv, _ = _batch()
    monkeypatch.setattr(codex_backend.asyncio, "create_subprocess_exec", FakeCodex(["fail"]))
    events, emit = _recorder()
    with pytest.raises(codex.CodexError, match="The model is not supported"):
        asyncio.run(_session(inv, emit, tmp_path, spec="codex:no-such-model").send(agents.prompt_redteam(inv)))
    assert inv.verdicts is None and events[-1]["kind"] == "usage" and events[-1]["is_error"] is True


def test_codex_that_never_finishes_is_killed_and_reported(monkeypatch, tmp_path):
    inv, _ = _batch()
    killed = []

    class Hang(_Stream):
        def __aiter__(self):
            async def gen():
                await asyncio.sleep(30)
                yield b""
            return gen()

    async def fake(*argv, **kw):
        proc = _Proc([])
        proc.stdout, proc.kill = Hang([]), lambda: killed.append(True)
        return proc

    monkeypatch.setattr(codex_backend.asyncio, "create_subprocess_exec", fake)
    _, emit = _recorder()
    s = codex.CodexSession(agent="redteam", system="s", tools=inv.specs("redteam"), emit=emit, spec="codex",
                           cli="/fake/codex", workroot=tmp_path, timeout=0.2)
    with pytest.raises(codex.CodexError, match="초 안에 끝나지 않았습니다"):
        asyncio.run(s.send("p"))
    assert killed == [True] and s.model == "codex"  # 모델 이름을 주지 않으면 CLI 기본 모델('codex')로 기록


def test_backend_routes_only_the_redteam_session_to_toolless_codex_when_asked(monkeypatch, tmp_path):
    inv, _ = _batch()
    monkeypatch.setattr(codex_backend.asyncio, "create_subprocess_exec", FakeCodex([_answer(inv)]))
    monkeypatch.setenv("DILIGENT_MODEL_REDTEAM", "codex:gpt-6.1-sol")
    monkeypatch.setenv("DILIGENT_CODEX_TOOLLESS", "1")  # 함정 시험 재현용 경로
    monkeypatch.setenv("DILIGENT_CODEX_CWD", str(tmp_path / "root"))
    monkeypatch.setenv("DILIGENT_CODEX_CLI", "/fake/codex")
    backend = llm.ClaudeCodeBackend(model="claude-opus-5-5", workdir=tmp_path)
    events, emit = _recorder()

    async def go():
        async with backend.session(agent="redteam", system=agents.SYSTEMS["manager"]["redteam"],
                                   tools=inv.specs("redteam"), emit=emit) as s:
            assert isinstance(s, codex.CodexSession)
            await s.send(agents.prompt_redteam(inv), done=lambda: inv.verdicts is not None, nudge=NUDGE)

    asyncio.run(go())
    end = events[-1]
    assert (end["kind"], end["model"], end["backend"], end["calls"]) == ("session_end", "gpt-6.1-sol", "codex-cli", 1)
    assert inv.verdicts is not None


def test_trap_eval_counts_unknown_cost_as_unknown_not_zero():
    s = ev._session_summary([
        {"agent": "redteam", "kind": "usage", "turns": 1, "duration_ms": 10, "cost_usd_list_price": None,
         "input_tokens": 100, "output_tokens": 10, "cached_input_tokens": 5, "reasoning_output_tokens": 7},
        {"agent": "redteam", "kind": "session_end", "model": "gpt-6.1-sol", "backend": "codex-cli"}])
    assert s["usage"]["cost_usd_list_price"] is None and s["usage"]["reasoning_output_tokens"] == 7
    assert (s["model"], s["backend"]) == ("gpt-6.1-sol", "codex-cli")
    summary, _ = ev.score(SPEC, [{"batch": "B1", "run": 1, "signals": [], "verdicts": [], "status": "ok", "usage": s["usage"]}])
    assert summary["cost_usd_list_price"] is None and summary["tokens"]["input_tokens"] == 100

    class B:
        model = "claude-opus-5-5"

        def model_for(self, agent):
            return "codex:gpt-6.1-sol" if agent == "redteam" else self.model

    assert ev.redteam_model(B()) == "codex:gpt-6.1-sol"
