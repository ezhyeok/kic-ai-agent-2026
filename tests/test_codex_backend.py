"""모든 역할을 Codex(OpenAI GPT)로 돌리는 실행 계층(diligent/codex_backend.py)과 MCP 다리(diligent/mcp_bridge.py).

진짜 Codex CLI 와 모델은 부르지 않는다. 가짜 CLI(tests/fake_codex.py)가 진짜처럼 MCP 다리에 HTTP 로 붙어 도구를 부르고 Codex 와
같은 모양의 JSONL 을 출력한다. 그래서 다리(HTTP·인증·스키마 검사·반려), 세션(이벤트 변환·사용량·재촉·앞선 대화 다시 붙이기),
실행 인자(읽기 전용·세션 파일 없음·사용자 설정 무시·도구 기능 끔)를 실제 경로 그대로 확인한다.
"""

import asyncio
import json
import os
import stat
import sys
from pathlib import Path

import httpx
import pytest

from diligent import codex_appserver, codex_backend, mcp_bridge
from diligent.codex_backend import CodexBackend, CodexError, run_usage
from diligent.mcp_bridge import McpBridge, SchemaError, rejection_text, validate
from diligent.sources import FixtureSource
from diligent.tools import Investigation, ToolInputError, ToolSpec

FAKE = Path(__file__).parent / "fake_codex.py"
FX = Path(__file__).parent / "fixtures" / "dev_manager"
OBJ = {"type": "object", "properties": {"code": {"type": "string"}}, "required": ["code"], "additionalProperties": False}
SUBMIT = {"type": "object", "properties": {"total": {"type": "integer"}, "note": {"type": "string"}},
          "required": ["total", "note"], "additionalProperties": False}


def _recorder():
    events = []
    return events, lambda agent, kind, **data: events.append({"agent": agent, "kind": kind, **data})


def _tools(state: dict):
    def lookup(a):
        if a["code"] == "ERR":
            raise RuntimeError("자료 서버 응답 없음")
        return {"code": a["code"], "value": {"AAA": 17, "BBB": 25}.get(a["code"], 0)}

    def submit(a):
        if a["total"] != 42:
            raise ToolInputError(f"합계가 틀렸습니다({a['total']}).")
        state["answer"] = a
        return {"accepted": True}

    return [ToolSpec("lookup_value", "코드의 값을 돌려준다.", OBJ, lookup),
            ToolSpec("submit_total", "합계를 제출한다.", SUBMIT, submit)]


@pytest.fixture()
def fake_cli(tmp_path, monkeypatch):
    """가짜 Codex 실행 파일과 시나리오·기록 파일. scenario(runs) 로 실행별 단계를 정하고 log() 로 호출 기록을 읽는다."""
    cli = tmp_path / "codex"
    cli.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE}" "$@"\n', encoding="utf-8")
    cli.chmod(cli.stat().st_mode | stat.S_IEXEC)
    scenario, log = tmp_path / "scenario.json", tmp_path / "calls.jsonl"
    monkeypatch.setenv("FAKE_CODEX_SCENARIO", str(scenario))
    monkeypatch.setenv("FAKE_CODEX_LOG", str(log))
    # Codex 에는 허용 목록의 환경 변수만 간다. 가짜 CLI 가 쓰는 변수는 이름을 적어 넘긴다(CODEX_HOME 은 적어도 넘기지 않는다)
    monkeypatch.setenv("DILIGENT_CODEX_ENV_PASS", "FAKE_CODEX_SCENARIO,FAKE_CODEX_LOG,FAKE_CODEX_RATE,CODEX_HOME")
    monkeypatch.setenv("CODEX_HOME", "/should/not/reach/the/child")

    class Fake:
        path = str(cli)

        @staticmethod
        def scenario(runs):
            scenario.write_text(json.dumps(runs, ensure_ascii=False), encoding="utf-8")

        @staticmethod
        def log():
            return [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []

    return Fake


def _backend(fake_cli, tmp_path, **kw):
    return CodexBackend(model=kw.pop("model", "gpt-test"), effort=kw.pop("effort", "low"), cli=fake_cli.path,
                        workdir=tmp_path / "work", timeout=kw.pop("timeout", 60), reasoning_summary=None, **kw)


# ---------------------------------------------------------------- 스키마 검사
def test_validate_accepts_and_coerces_integral_floats():
    assert validate({"total": 42.0, "note": "x"}, SUBMIT) == {"total": 42, "note": "x"}
    assert validate({"a": [1, 2]}, {"type": "object", "properties": {"a": {"type": "array", "items": {"type": "integer"}}}}) == {"a": [1, 2]}


@pytest.mark.parametrize("value, kind, text", [
    ({"note": "x"}, "missing", "필수 항목이 빠졌습니다(total)"),
    ({"total": 1, "note": "x", "extra": 1}, "unexpected", "정해진 양식에 없는 항목이 들어 있습니다(extra)"),
    ({"total": "1", "note": "x"}, "invalid", "입력 형식이 정해진 양식과 맞지 않습니다(total:"),
    ({"total": True, "note": "x"}, "invalid", "is not of type 'integer'"),
])
def test_schema_rejections_use_the_claude_path_wording(value, kind, text):
    with pytest.raises(SchemaError) as e:
        validate(value, SUBMIT)
    assert e.value.kind == kind
    msg = rejection_text(e.value)
    assert msg.startswith("입력 형식 오류로 접수되지 않았습니다: ") and text in msg


def test_nested_enum_and_range_errors_name_the_path():
    schema = {"type": "object", "properties": {"items": {"type": "array", "items": {
        "type": "object", "properties": {"label": {"type": "string", "enum": ["A", "B"]},
                                         "w": {"type": "number", "minimum": 0, "maximum": 1}},
        "required": ["label"], "additionalProperties": False}}}}
    with pytest.raises(SchemaError) as e:
        validate({"items": [{"label": "A", "w": 0.5}, {"label": "C"}]}, schema)
    assert "items[1].label" in e.value.detail and "is not one of" in e.value.detail
    with pytest.raises(SchemaError) as e:
        validate({"items": [{"label": "A", "w": 1.5}]}, schema)
    assert "greater than the maximum" in e.value.detail


# ---------------------------------------------------------------- MCP 다리(HTTP)
def test_bridge_serves_mcp_over_http_with_token_and_records_calls():
    state, (events, emit) = {}, _recorder()

    async def go():
        async with McpBridge(_tools(state), agent="investigator", emit=emit) as b:
            auth = {"authorization": f"Bearer {b.token}", "accept": "application/json, text/event-stream"}
            async with httpx.AsyncClient(timeout=10) as c:
                assert (await c.post(b.url, json={"jsonrpc": "2.0", "id": 1, "method": "ping"})).status_code == 401
                bad = await c.post(b.url, json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
                                   headers={**auth, "host": "evil.example"})
                assert bad.status_code == 403
                init = await c.post(b.url, headers=auth, json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                    "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}})
                assert init.status_code == 200 and init.json()["result"]["protocolVersion"] == "2025-06-18"
                assert init.headers["mcp-session-id"] == b.session_id
                note = await c.post(b.url, headers=auth, json={"jsonrpc": "2.0", "method": "notifications/initialized"})
                assert note.status_code == 202 and note.content == b""
                assert (await c.get(b.url, headers=auth)).status_code == 405
                listed = (await c.post(b.url, headers=auth, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"})).json()
                tools = {t["name"]: t for t in listed["result"]["tools"]}
                assert set(tools) == {"lookup_value", "submit_total"}
                assert tools["lookup_value"]["inputSchema"] == OBJ
                assert tools["lookup_value"]["annotations"]["readOnlyHint"] is True
                assert tools["submit_total"]["annotations"]["readOnlyHint"] is False

                async def call(name, args, mid):
                    r = await c.post(b.url, headers=auth, json={"jsonrpc": "2.0", "id": mid, "method": "tools/call",
                                                                 "params": {"name": name, "arguments": args}})
                    return r.json()["result"]

                ok = await call("lookup_value", {"code": "AAA"}, 3)
                assert ok["isError"] is False and json.loads(ok["content"][0]["text"]) == {"code": "AAA", "value": 17}
                schema = await call("lookup_value", {"code": 5}, 4)
                assert schema["isError"] and schema["content"][0]["text"].startswith("입력 형식 오류로 접수되지 않았습니다")
                failed = await call("lookup_value", {"code": "ERR"}, 5)
                assert failed["isError"] and failed["content"][0]["text"] == "도구 실행 실패: RuntimeError: 자료 서버 응답 없음"
                rejected = await call("submit_total", {"total": 41, "note": "n"}, 6)
                assert rejected["isError"] and rejected["content"][0]["text"] == "입력 오류: 합계가 틀렸습니다(41)."
                accepted = await call("submit_total", {"total": 42, "note": "n"}, 7)
                assert accepted["isError"] is False
                unknown = await c.post(b.url, headers=auth, json={"jsonrpc": "2.0", "id": 8, "method": "resources/list"})
                assert unknown.json()["error"]["code"] == -32601
            return b

    b = asyncio.run(go())
    assert state["answer"] == {"total": 42, "note": "n"} and b.accepted == ["submit_total"]
    kinds = [(e["kind"], e["tool"], e.get("ok")) for e in events]
    assert kinds == [("tool_call", "lookup_value", None), ("tool_result", "lookup_value", True),
                     ("tool_call", "lookup_value", None), ("tool_result", "lookup_value", False),
                     ("tool_call", "lookup_value", None), ("tool_result", "lookup_value", False),
                     ("tool_call", "submit_total", None), ("tool_result", "submit_total", False),
                     ("tool_call", "submit_total", None), ("tool_result", "submit_total", True)]
    assert all(e["agent"] == "investigator" for e in events)
    assert events[1]["output"] == {"code": "AAA", "value": 17}
    assert events[7]["error"] == "합계가 틀렸습니다(41)."  # 반려 사유는 도구가 낸 문장 그대로(Claude 경로와 같다)


def test_bridge_lookup_budget_still_accepts_submits():
    state, (events, emit) = {}, _recorder()

    async def go():
        b = McpBridge(_tools(state), agent="redteam", emit=emit, max_calls=1)
        first = await b.call("lookup_value", {"code": "AAA"})
        over = await b.call("lookup_value", {"code": "BBB"})
        sub = await b.call("submit_total", {"total": 42, "note": "n"})
        return first, over, sub

    first, over, sub = asyncio.run(go())
    assert not first["isError"] and over["isError"] and "조회 한도(1회)" in over["content"][0]["text"]
    assert not sub["isError"] and state["answer"]["total"] == 42


def test_bridge_times_the_tool_itself_not_the_time_spent_waiting_in_line():
    """한꺼번에 들어온 호출은 한 번에 하나씩 돈다. 걸린 시간(ms)에는 줄 선 시간이 들어가지 않고, 줄 선 시간은 wait_ms 로 따로 남는다."""
    import time as _time
    events, emit = _recorder()

    def slow(a):
        _time.sleep(0.2)
        return {"ok": True}

    spec = ToolSpec("lookup_slow", "느린 조회", {"type": "object", "properties": {}, "additionalProperties": False}, slow)

    async def go():
        b = McpBridge([spec], agent="investigator", emit=emit)
        await asyncio.gather(b.call("lookup_slow", {}), b.call("lookup_slow", {}), b.call("lookup_slow", {}))
        return b

    b = asyncio.run(go())
    ms = [c["ms"] for c in b.calls]
    assert len(ms) == 3 and all(150 <= x < 380 for x in ms), ms          # 각자 약 0.2초(줄 선 시간 0.2·0.4초는 빠진다)
    waits = [e.get("wait_ms") for e in events if e["kind"] == "tool_result"]
    assert waits[0] is None and waits[1] >= 150 and waits[2] >= 350, waits


def test_bridge_config_names_the_token_variable_not_the_token():
    b = McpBridge([], agent="decomposer", emit=lambda *a, **k: None)
    b.port = 43210
    args = b.codex_config()
    joined = " ".join(args)
    assert 'mcp_servers.diligent.url="http://127.0.0.1:43210/mcp"' in joined
    assert 'mcp_servers.diligent.bearer_token_env_var="DILIGENT_MCP_TOKEN"' in joined
    assert 'mcp_servers.diligent.default_tools_approval_mode="approve"' in joined
    assert "mcp_servers.diligent.required=true" in joined
    assert b.token not in joined and b.child_env() == {"DILIGENT_MCP_TOKEN": b.token}


# ---------------------------------------------------------------- 세션(가짜 CLI)
def test_codex_session_runs_tools_through_the_bridge_and_retries_a_rejected_submit(fake_cli, tmp_path):
    fake_cli.scenario([[
        {"say": "조사 계획: 두 값을 먼저 조회한다."}, {"think": "합계를 확인한다."},
        {"call": "lookup_value", "args": {"code": "AAA"}}, {"call": "lookup_value", "args": {"code": "BBB"}},
        {"call": "submit_total", "args": {"total": 41, "note": "틀린 합계"}},
        {"call": "submit_total", "args": {"total": 42, "note": "17+25"}}, {"say": "완료"}]])
    state, (events, emit) = {}, _recorder()
    backend = _backend(fake_cli, tmp_path)

    async def go():
        async with backend.session(agent="investigator", system="역할 지시문", tools=_tools(state), emit=emit,
                                   max_turns=10) as s:
            await s.send("두 값을 더해 제출하라.", done=lambda: "answer" in state, nudge="제출하라.")
            return s

    s = asyncio.run(go())
    assert state["answer"] == {"total": 42, "note": "17+25"}
    kinds = [e["kind"] for e in events]
    # 추론 요약(reasoning)은 화면이 그리지 않는 기록(reasoning_summary)으로만 남는다('thinking' 은 화면이 발화로 그린다)
    assert kinds == ["text", "reasoning_summary", "tool_call", "tool_result", "tool_call", "tool_result", "tool_call",
                     "tool_result", "tool_call", "tool_result", "text", "usage", "session_end"]
    assert [e.get("ok") for e in events if e["kind"] == "tool_result"] == [True, True, False, True]
    usage = events[-2]
    assert (usage["model"], usage["backend"], usage["reasoning_effort"], usage["cost_basis"]) == (
        "gpt-test", "codex-cli", "low", "subscription")
    assert usage["cost_usd_list_price"] is None and usage["input_tokens"] == 1000 and usage["cached_input_tokens"] == 800
    assert (usage["tool_calls"], usage["tool_rejections"], usage["codex_tool_items"]) == (4, 1, 4)
    assert events[-1] == {"agent": "investigator", "kind": "session_end", "calls": 1, "model": "gpt-test",
                          "backend": "codex-cli", "reasoning_effort": "low"}
    (call,) = fake_cli.log()
    assert call["codex_home"] is None and call["token"] is True  # CODEX_HOME 은 넘기지 않고, 토큰은 환경 변수로만
    assert call["tools"] == ["lookup_value", "submit_total"] and call["stdin"] == "두 값을 더해 제출하라.\n"
    argv = call["argv"]
    for flag in ("--json", "--ephemeral", "--skip-git-repo-check", "--ignore-user-config", "--ignore-rules"):
        assert flag in argv
    assert argv[argv.index("--sandbox") + 1] == "read-only" and argv[argv.index("--model") + 1] == "gpt-test"
    assert argv[-1] == "-" and Path(argv[argv.index("--cd") + 1]).parent == (tmp_path / "work").resolve()
    disabled = {argv[i + 1] for i, a in enumerate(argv) if a == "--disable"}
    assert {"shell_tool", "unified_exec", "apps", "plugins", "multi_agent", "browser_use", "computer_use"} <= disabled
    configs = [argv[i + 1] for i, a in enumerate(argv) if a == "-c"]
    assert 'web_search="disabled"' in configs and 'model_reasoning_effort="low"' in configs
    assert 'model_reasoning_summary="none"' in configs  # 영어 추론 요약을 요청하지 않는다(빼면 CLI 기본값 auto)
    dev = next(c for c in configs if c.startswith("developer_instructions="))
    assert "역할 지시문" in json.loads(dev.split("=", 1)[1]) and "셸 명령" in dev
    assert not any(s.bridge.token in a for a in argv)  # 토큰 값은 명령줄에 없다
    assert s.argv_shown[s.argv_shown.index("--cd") + 1] == "<빈 작업 폴더>"
    assert any(a.endswith('"http://127.0.0.1:<임의 포트>/mcp"') for a in s.argv_shown)


def test_nudge_runs_again_with_the_earlier_conversation(fake_cli, tmp_path):
    fake_cli.scenario([
        [{"say": "값을 조회했다."}, {"call": "lookup_value", "args": {"code": "AAA"}}],  # 제출 없이 끝남
        [{"call": "lookup_value", "args": {"code": "BBB"}}, {"call": "submit_total", "args": {"total": 42, "note": "n"}}]])
    state, (events, emit) = {}, _recorder()

    async def go():
        async with _backend(fake_cli, tmp_path).session(agent="redteam", system="s", tools=_tools(state), emit=emit) as s:
            await s.send("제출하라.", done=lambda: "answer" in state, nudge="아직 제출되지 않았다. 제출하라.")

    asyncio.run(go())
    assert state["answer"]["total"] == 42
    assert [e["kind"] for e in events].count("usage") == 2 and any(e["kind"] == "nudge" for e in events)
    first, second = fake_cli.log()
    assert "[이 세션의 앞선 대화]" not in first["stdin"]
    replay = second["stdin"]
    assert replay.index("### 요청 1\n제출하라.") < replay.index("- 발화: 값을 조회했다.") < replay.index(
        '- 도구 lookup_value 호출 {"code": "AAA"}') < replay.index("[이번 요청]\n아직 제출되지 않았다. 제출하라.")
    assert '결과 {"code": "AAA", "value": 17}' in replay


def test_second_send_in_the_same_session_carries_the_first(fake_cli, tmp_path):
    fake_cli.scenario([[{"call": "submit_total", "args": {"total": 40, "note": "a"}},
                        {"call": "submit_total", "args": {"total": 42, "note": "a"}}],
                       [{"say": "브리프를 썼다."}]])
    state, (events, emit) = {}, _recorder()

    async def go():
        async with _backend(fake_cli, tmp_path).session(agent="investigator", system="s", tools=_tools(state),
                                                         emit=emit) as s:
            await s.send("판정하라.", done=lambda: "answer" in state, nudge="n")
            await s.send("브리프를 써라.")

    asyncio.run(go())
    second = fake_cli.log()[1]["stdin"]
    assert "반려 합계가 틀렸습니다(40)." in second and "[이번 요청]\n브리프를 써라." in second


def test_failed_turn_raises_with_a_readable_reason(fake_cli, tmp_path):
    fake_cli.scenario([[{"fail": "You've hit your usage limit. Upgrade to Pro or try again later."}]])
    events, emit = _recorder()

    async def go():
        async with _backend(fake_cli, tmp_path).session(agent="decomposer", system="s", tools=[], emit=emit) as s:
            await s.send("가정을 제출하라.")

    with pytest.raises(CodexError, match="사용 한도"):
        asyncio.run(go())
    usage = next(e for e in events if e["kind"] == "usage")
    assert usage["is_error"] and usage["terminal_reason"] == "failed"
    assert events[-1]["kind"] == "session_end"  # 실패해도 세션 종료를 남긴다


def test_timeout_kills_codex(fake_cli, tmp_path):
    fake_cli.scenario([[{"sleep": 30}]])
    events, emit = _recorder()

    async def go():
        async with _backend(fake_cli, tmp_path, timeout=2).session(agent="redteam", system="s", tools=[], emit=emit) as s:
            await s.send("x")

    with pytest.raises(CodexError, match="2초 안에"):
        asyncio.run(go())
    assert next(e for e in events if e["kind"] == "usage")["terminal_reason"] == "timeout"


def test_outside_tool_items_are_flagged(fake_cli, tmp_path):
    fake_cli.scenario([[{"outside": "command_execution"}, {"say": "끝"}]])
    events, emit = _recorder()

    async def go():
        async with _backend(fake_cli, tmp_path).session(agent="redteam", system="s", tools=[], emit=emit) as s:
            await s.send("x")

    asyncio.run(go())
    assert any(e["kind"] == "notice" and "command_execution" in e["text"] for e in events)
    assert next(e for e in events if e["kind"] == "usage")["outside_items"] == ["command_execution"]


def test_real_decomposer_tools_and_validator_through_the_bridge(fake_cli, tmp_path):
    """실제 도구 등록부(inv.specs)와 제출 검증: 첫 제출은 반려(편향 인용이 원문에 없음), 고친 제출은 접수."""
    from diligent import agents

    asm = [{"id": "A1", "label": "옵션 미사용", "statement": "옵션을 쓰지 않는다.", "metric": "option_rows", "operator": "==",
            "threshold": 0, "threshold_high": None, "importance": 3, "evidence_needed": "13F 옵션 행",
            "falsifier": "13F에 옵션 행이 나타난다.", "falsifiable_by": "public_data"}]
    bad_flag = {"bias": "overconfidence", "quote": "원문에 없는 구절", "why": "단정한다.", "question": "무엇이 바뀌면 판단을 바꾸겠는가?"}
    fake_cli.scenario([[
        {"call": "consult_playbook", "args": {"topic": "falsifiers-and-public-data"}},
        {"call": "submit_assumptions", "args": {"assumptions": asm, "thesis_bias_flags": [bad_flag]}},
        {"call": "submit_assumptions", "args": {"assumptions": asm, "thesis_bias_flags": []}},
        {"say": "가정 1개를 제출했다."}]])
    inv = Investigation(source=FixtureSource(FX), manager_query="Sample Value", thesis="옵션을 쓰지 않는 운용사다.")
    events, emit = _recorder()

    async def go():
        async with _backend(fake_cli, tmp_path).session(agent="decomposer", system=agents.SYSTEMS["manager"]["decomposer"],
                                                         tools=inv.specs("decomposer"), emit=emit, max_turns=10) as s:
            await s.send(agents.prompt_decompose(inv), done=lambda: bool(inv.assumptions), nudge="제출하라.")

    asyncio.run(go())
    assert [a["id"] for a in inv.assumptions] == ["A1"] and inv.playbook_log[0]["topic"] == "falsifiers-and-public-data"
    results = [e for e in events if e["kind"] == "tool_result"]
    assert [(e["tool"], e["ok"]) for e in results] == [("consult_playbook", True), ("submit_assumptions", False),
                                                       ("submit_assumptions", True)]
    assert "원문에 없습니다" in results[1]["error"]
    (call,) = fake_cli.log()
    assert call["tools"] == ["consult_playbook", "submit_assumptions"]  # 그 역할의 도구만 내보낸다


# ---------------------------------------------------------------- 모델·추론 노력 선택
def test_model_and_effort_selection(monkeypatch, tmp_path):
    for k in ("DILIGENT_CODEX_MODEL", "DILIGENT_MODEL", "DILIGENT_MODEL_REDTEAM", "DILIGENT_MODEL_INVESTIGATOR",
              "DILIGENT_CODEX_EFFORT", "DILIGENT_CODEX_EFFORT_REDTEAM"):
        monkeypatch.delenv(k, raising=False)
    assert CodexBackend(workdir=tmp_path).model == codex_backend.DEFAULT_MODEL == "gpt-6.1-terra"
    assert CodexBackend(workdir=tmp_path).effort == codex_backend.DEFAULT_EFFORT == "medium"
    monkeypatch.setenv("DILIGENT_MODEL", "claude-opus-5-5")  # Claude 모델 이름은 Codex 기본값으로 쓰지 않는다
    assert CodexBackend(workdir=tmp_path).model == codex_backend.DEFAULT_MODEL
    monkeypatch.setenv("DILIGENT_MODEL", "gpt-6-astra")
    assert CodexBackend(workdir=tmp_path).model == "gpt-6-astra"
    monkeypatch.setenv("DILIGENT_CODEX_MODEL", "codex:gpt-6.1-sol")  # 기본값과 다른 모델로 바꾸는지 본다
    b = CodexBackend(workdir=tmp_path)
    assert b.model == "gpt-6.1-sol"
    monkeypatch.setenv("DILIGENT_MODEL_REDTEAM", "codex:gpt-6-luna")
    monkeypatch.setenv("DILIGENT_MODEL_INVESTIGATOR", "claude-sonnet-5-5")
    assert (b.model_for("redteam"), b.model_for("investigator"), b.model_for("decomposer")) == (
        "gpt-6-luna", "gpt-6.1-sol", "gpt-6.1-sol")
    monkeypatch.setenv("DILIGENT_CODEX_EFFORT", "high")
    monkeypatch.setenv("DILIGENT_CODEX_EFFORT_REDTEAM", "xhigh")
    b = CodexBackend(workdir=tmp_path)
    assert (b.effort_for("redteam"), b.effort_for("investigator")) == ("xhigh", "high")
    d = b.describe()
    assert d["roles"]["redteam"] == {"model": "gpt-6-luna", "reasoning_effort": "xhigh"}
    assert "developer_instructions=<역할 지시문>" in d["argv"]


def test_child_env_never_carries_codex_home(monkeypatch):
    monkeypatch.setenv("CODEX_HOME", "/tmp/elsewhere")
    env = codex_backend.child_env({"DILIGENT_MCP_TOKEN": "t"})
    assert "CODEX_HOME" not in env and env["DILIGENT_MCP_TOKEN"] == "t"


# ---------------------------------------------------------------- API 키 경로(DILIGENT_OPENAI_API_KEY)
FAKE_KEY = "sk-test-fake-0123456789abcdef"


def _session_run(backend):
    state, (events, emit) = {}, _recorder()

    async def go():
        async with backend.session(agent="investigator", system="역할 지시문", tools=_tools(state), emit=emit,
                                   max_turns=10) as s:
            await s.send("두 값을 더해 제출하라.", done=lambda: "answer" in state, nudge="제출하라.", max_nudges=0)

    asyncio.run(go())
    return state, events


def test_api_key_path_gives_codex_only_the_key_and_a_private_home(fake_cli, tmp_path, monkeypatch):
    """키가 있으면 Codex 는 실행 단위 CODEX_API_KEY 와 DiliGent 전용 CODEX_HOME 으로 돈다(공용 ~/.codex 로그인을 찾을 수 없다).
    키는 명령줄에 없고, 사용량은 'api_key' 로 남는다. DILIGENT_CODEX_AUTH=subscription 이면 키가 있어도 예전 그대로."""
    monkeypatch.setenv("DILIGENT_OPENAI_API_KEY", FAKE_KEY)
    monkeypatch.setenv("DILIGENT_CODEX_CWD", str(tmp_path / "cwd"))
    fake_cli.scenario([[{"call": "submit_total", "args": {"total": 42, "note": "17+25"}}]])
    state, events = _session_run(_backend(fake_cli, tmp_path))
    assert state["answer"]["total"] == 42
    (call,) = fake_cli.log()
    home = tmp_path / "cwd" / "api_home"
    assert call["api_key"] == FAKE_KEY and call["codex_home"] == str(home.resolve())
    assert stat.S_IMODE(home.stat().st_mode) == 0o700 and not (home / "auth.json").exists()
    assert str(Path.home() / ".codex") not in call["codex_home"]
    configs = [b for a, b in zip(call["argv"], call["argv"][1:]) if a == "-c"]
    assert 'forced_login_method="api"' in configs
    assert not any(FAKE_KEY in a for a in call["argv"])
    usage = next(e for e in events if e["kind"] == "usage")
    assert usage["cost_basis"] == "api_key" and usage["cost_usd_list_price"] is None
    assert "API 키" in _backend(fake_cli, tmp_path).describe()["auth"]

    monkeypatch.setenv("DILIGENT_CODEX_AUTH", "subscription")  # 운영자 본인의 측정 실행
    _session_run(_backend(fake_cli, tmp_path))
    call = fake_cli.log()[-1]
    assert call["api_key"] is None and call["codex_home"] is None
    assert not any("forced_login_method" in a for a in call["argv"])


def test_api_key_path_never_falls_back_to_the_subscription(fake_cli, tmp_path, monkeypatch):
    """DILIGENT_CODEX_AUTH=api_key 인데 키가 없으면 키 없이 전용 폴더로 실행한다(Codex 는 인증 없이 요청해 401 로 실패한다)."""
    monkeypatch.setenv("DILIGENT_CODEX_AUTH", "api_key")
    monkeypatch.setenv("DILIGENT_CODEX_CWD", str(tmp_path / "cwd"))
    fake_cli.scenario([[{"say": "OK"}]])
    _session_run(_backend(fake_cli, tmp_path))
    (call,) = fake_cli.log()
    assert call["api_key"] is None and call["codex_home"] == str((tmp_path / "cwd" / "api_home").resolve())


def test_invalid_api_key_fails_with_a_clear_reason(fake_cli, tmp_path, monkeypatch):
    """Codex CLI 0.174.0 이 가짜 키(sk-test-invalid)로 실제로 낸 실패 문구 그대로. 화면에는 '모델 로그인' 실패로 보인다."""
    from diligent.run import failure_code

    monkeypatch.setenv("DILIGENT_OPENAI_API_KEY", FAKE_KEY)
    monkeypatch.setenv("DILIGENT_CODEX_CWD", str(tmp_path / "cwd"))
    fake_cli.scenario([[{"fail": "unexpected status 401 Unauthorized: Incorrect API key provided: sk-test-***alid. You can "
                                 "find your API key at https://platform.openai.com/account/api-keys., url: "
                                 "https://api.openai.com/v1/responses, auth error: 401, auth error code: invalid_api_key"}]])
    with pytest.raises(CodexError) as e:
        _session_run(_backend(fake_cli, tmp_path))
    assert "OpenAI API 키가 올바르지 않습니다" in str(e.value) and "DILIGENT_OPENAI_API_KEY" in str(e.value)
    assert failure_code(e.value, None) == "model_login"
    quota = CodexError("Codex 실행 실패(종료 코드 1): " + codex_backend.explain_failure(
        "Quota exceeded. Check your plan and billing details."))
    assert "OpenAI 대시보드" in str(quota) and failure_code(quota, None) == "model_quota"


def test_plan_usage_is_not_read_on_the_api_key_path(fake_cli, tmp_path, monkeypatch):
    """요금제 한도 사용률은 ChatGPT 구독의 값이다: API 키 경로에서는 app-server 를 띄우지 않고 None."""
    backend = _backend(fake_cli, tmp_path)
    assert asyncio.run(backend.plan_usage())["primary"]["used_percent"] == 40
    monkeypatch.setenv("DILIGENT_OPENAI_API_KEY", FAKE_KEY)
    monkeypatch.setenv("DILIGENT_CODEX_CWD", str(tmp_path / "cwd"))

    async def must_not_run(*a, **k):
        raise AssertionError("app-server 를 띄웠다")

    monkeypatch.setattr(codex_appserver, "app_server_request", must_not_run)
    assert asyncio.run(backend.plan_usage()) is None


def test_child_env_is_an_allowlist_without_diligent_secrets(monkeypatch):
    """Codex 는 실행 환경을 ~/.codex 의 셸 스냅숏에 적을 수 있다: DiliGent 의 비밀 값(.env)을 넘기지 않는다."""
    monkeypatch.setenv("DILIGENT_ORIGIN_SECRET", "s" * 40)
    monkeypatch.setenv("SEC_USER_AGENT", "someone@example.com")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-x")
    monkeypatch.setenv("LC_ALL", "C.UTF-8")
    monkeypatch.delenv("DILIGENT_CODEX_ENV_PASS", raising=False)
    env = codex_backend.child_env({"DILIGENT_MCP_TOKEN": "t"})
    for secret in ("DILIGENT_ORIGIN_SECRET", "SEC_USER_AGENT", "ANTHROPIC_API_KEY"):
        assert secret not in env
    assert env["PATH"] == os.environ["PATH"] and env["LC_ALL"] == "C.UTF-8" and env["DILIGENT_MCP_TOKEN"] == "t"
    monkeypatch.setenv("DILIGENT_CODEX_ENV_PASS", "SEC_USER_AGENT, CODEX_HOME")
    monkeypatch.setenv("CODEX_HOME", "/tmp/elsewhere")
    env = codex_backend.child_env()
    assert env["SEC_USER_AGENT"] == "someone@example.com" and "CODEX_HOME" not in env


def test_shell_snapshot_is_disabled():
    argv = codex_backend.codex_argv("codex", Path("/w"), model="m", effort="low", developer="d")
    assert ("--disable", "shell_snapshot") in list(zip(argv, argv[1:]))


def test_reasoning_summaries_are_off_unless_asked(monkeypatch, tmp_path):
    """GPT 의 추론 요약은 영어 소제목뿐이다: 기본은 요청하지 않고(none), 켜도 화면이 그리지 않는 기록으로만 남는다."""
    def summary(argv):
        return [b for a, b in zip(argv, argv[1:]) if a == "-c" and b.startswith("model_reasoning_summary=")]

    assert summary(codex_backend.codex_argv("codex", Path("/w"), model="m", effort="low", developer="d")) == [
        'model_reasoning_summary="none"']
    assert summary(codex_backend.codex_argv("codex", Path("/w"), model="m", effort="low", developer="d",
                                            reasoning_summary=None)) == ['model_reasoning_summary="none"']
    monkeypatch.delenv("DILIGENT_CODEX_REASONING_SUMMARY", raising=False)
    assert CodexBackend(workdir=tmp_path).reasoning_summary == "none"
    for value, want in (("auto", "auto"), ("Detailed", "detailed"), ("off", "none"), ("0", "none"), ("bogus", "none")):
        monkeypatch.setenv("DILIGENT_CODEX_REASONING_SUMMARY", value)
        assert CodexBackend(workdir=tmp_path).reasoning_summary == want, value
    assert 'model_reasoning_summary="none"' in CodexBackend(workdir=tmp_path).describe()["argv"]


def test_failure_explanations():
    assert "사용 한도" in codex_backend.explain_failure("You've hit your usage limit")
    assert "로그인" in codex_backend.explain_failure("401 Unauthorized")
    assert "쓸 수 없는 모델" in codex_backend.explain_failure("model gpt-9 not found")


# ---------------------------------------------------------------- 사용량(토큰, 요금제 한도)
def test_run_usage_sums_tokens_by_agent_and_plan_delta():
    events = [{"agent": "investigator", "kind": "usage", "duration_ms": 10, "input_tokens": 100, "cached_input_tokens": 60,
               "output_tokens": 5, "reasoning_output_tokens": 2, "cost_basis": "subscription"},
              {"agent": "redteam", "kind": "usage", "duration_ms": 20, "input_tokens": 50, "cached_input_tokens": 10,
               "output_tokens": 7, "reasoning_output_tokens": 0, "cost_basis": "subscription"},
              {"agent": "redteam", "kind": "text", "text": "x"}]
    before = {"primary": {"used_percent": 40, "resets_at_unix": 1}, "secondary": {"used_percent": 80, "resets_at_unix": 2}}
    after = {"primary": {"used_percent": 46, "resets_at_unix": 1, "window_minutes": 300},
             "secondary": {"used_percent": 81, "resets_at_unix": 2, "window_minutes": 10080}}
    u = run_usage(events, before, after)
    assert u["tokens"] == {"input_tokens": 150, "cached_input_tokens": 70, "cache_write_input_tokens": None,
                           "output_tokens": 12, "reasoning_output_tokens": 2}
    assert u["by_agent"]["redteam"]["requests"] == 1 and u["cost_basis"] == "subscription"
    assert u["plan"]["delta"]["primary"]["used_percent_delta"] == 6
    assert u["plan"]["delta"]["secondary"]["used_percent_delta"] == 1
    reset = {**after, "primary": {"used_percent": 3, "resets_at_unix": 99}}
    d = run_usage(events, before, reset)["plan"]["delta"]
    assert d["primary"]["used_percent_delta"] is None and "새로 시작" in d["primary"]["note"]
    assert run_usage(events, None, None)["plan"]["delta"]["primary"]["used_percent_delta"] is None
    assert "plan" not in run_usage(events)


def test_app_server_reads_rate_limits_and_models_with_the_fake_cli(fake_cli, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_RATE", '{"p": 12, "s": 34}')
    snap = asyncio.run(codex_appserver.read_plan_usage(cli=fake_cli.path))
    assert snap["plan_type"] == "plus" and snap["primary"]["used_percent"] == 12 and snap["primary"]["window_minutes"] == 300
    assert snap["secondary"]["used_percent"] == 34 and snap["secondary"]["resets_at"].startswith("2027-")
    models = asyncio.run(codex_appserver.list_models(cli=fake_cli.path))
    assert models == [{"model": "gpt-x", "display_name": "GPT-X", "default_effort": "medium", "efforts": ["low", "high"],
                       "hidden": False, "is_default": True, "description": "가짜"}]


def test_app_server_refuses_config_writes():
    with pytest.raises(ValueError, match="읽기 전용"):
        asyncio.run(codex_appserver.app_server_request("config/value/write", {"keyPath": "model", "value": "x"}))


def test_plan_usage_is_none_when_the_cli_is_missing():
    assert asyncio.run(codex_appserver.read_plan_usage(cli="/nonexistent/codex")) is None


def test_rate_limits_carry_the_credit_balance_when_the_account_has_one():
    raw = {"rateLimits": {"planType": "plus", "limitId": "codex",
                          "primary": {"usedPercent": 0, "windowDurationMins": 300, "resetsAt": 1797502071},
                          "secondary": {"usedPercent": 100, "windowDurationMins": 10080, "resetsAt": 1797652989},
                          "credits": {"hasCredits": True, "unlimited": False, "balance": "28611.6597830000"}}}
    snap = codex_appserver.normalize_rate_limits(raw)
    assert snap["credits"] == {"has": True, "unlimited": False, "balance": 28611.659783} and snap["secondary"]["used_percent"] == 100
    del raw["rateLimits"]["credits"]
    assert "credits" not in codex_appserver.normalize_rate_limits(raw)            # 크레딧이 없는 응답은 전과 같다
    raw["rateLimits"]["credits"] = {"hasCredits": False, "unlimited": False, "balance": None}
    assert codex_appserver.normalize_rate_limits(raw)["credits"] == {"has": False, "unlimited": False, "balance": None}
