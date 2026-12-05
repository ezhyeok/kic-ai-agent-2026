"""시험용 가짜 Codex CLI. 진짜 CLI 처럼 MCP 다리에 HTTP 로 붙어 도구를 부르고, Codex 와 같은 모양의 JSONL 이벤트를 출력한다.

- `exec ...`: -c mcp_servers.diligent.url / bearer_token_env_var 를 읽어 다리에 붙는다(토큰은 환경 변수에서). 프롬프트는 표준 입력.
  FAKE_CODEX_SCENARIO(JSON 파일)의 실행 목록에서 이번 호출 순번의 단계를 차례로 한다:
  {"say": 문장} / {"call": 도구, "args": {...}} / {"fail": 오류 문장} / {"sleep": 초} / {"outside": "command_execution"}.
  호출마다 FAKE_CODEX_LOG 에 {argv, stdin, codex_home, api_key, token, tools, results} 한 줄을 남긴다(api_key: 받은 CODEX_API_KEY,
  시험용 가짜 값만 쓴다). MCP 설정이 없는 호출(scripts/openai_key_switch.py probe 등)은 다리에 붙지 않고 단계만 한다.
- `app-server`: initialize, account/rateLimits/read, model/list 에 정해진 값으로 답한다(FAKE_CODEX_RATE 로 사용률을 바꾼다).
"""

import json
import os
import sys
import time
import urllib.request


def _config(argv: list[str]) -> dict:
    out = {}
    for i, a in enumerate(argv):
        if a == "-c" and i + 1 < len(argv) and "=" in argv[i + 1]:
            k, v = argv[i + 1].split("=", 1)
            try:
                out[k] = json.loads(v)
            except ValueError:
                out[k] = v
    return out


def _post(url: str, token: str, msg: dict, session: str | None):
    headers = {"content-type": "application/json", "accept": "application/json, text/event-stream",
               "authorization": f"Bearer {token}"}
    if session:
        headers["mcp-session-id"] = session
    req = urllib.request.Request(url, data=json.dumps(msg).encode(), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=30) as r:
        body = r.read()
        return r.status, r.headers.get("mcp-session-id"), (json.loads(body) if body else None)


def _print(ev: dict) -> None:
    print(json.dumps(ev, ensure_ascii=False), flush=True)


def run_exec(argv: list[str]) -> int:
    cfg = _config(argv)
    prompt = sys.stdin.read()
    url = cfg.get("mcp_servers.diligent.url")
    token = os.environ.get(cfg.get("mcp_servers.diligent.bearer_token_env_var") or "", "")
    log_path = os.environ["FAKE_CODEX_LOG"]
    n = sum(1 for _ in open(log_path, encoding="utf-8")) if os.path.exists(log_path) else 0
    runs = json.load(open(os.environ["FAKE_CODEX_SCENARIO"], encoding="utf-8"))
    steps = runs[min(n, len(runs) - 1)]
    entry = {"argv": argv, "stdin": prompt, "codex_home": os.environ.get("CODEX_HOME"),
             "api_key": os.environ.get("CODEX_API_KEY"), "token": bool(token), "tools": [], "results": []}
    _print({"type": "thread.started", "thread_id": f"fake-thread-{n}"})
    _print({"type": "turn.started"})
    code = 0
    try:
        session = None
        if url:
            _, session, init = _post(url, token, {"jsonrpc": "2.0", "id": 0, "method": "initialize",
                                                  "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                                             "clientInfo": {"name": "fake-codex", "version": "0"}}}, None)
            entry["protocol"] = init["result"]["protocolVersion"]
            status, _, _ = _post(url, token, {"jsonrpc": "2.0", "method": "notifications/initialized"}, session)
            entry["initialized_status"] = status
            _, _, listed = _post(url, token, {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}, session)
            entry["tools"] = [t["name"] for t in listed["result"]["tools"]]
        mid = 2
        for i, step in enumerate(steps):
            if "say" in step:
                _print({"type": "item.completed", "item": {"id": f"item_{i}", "type": "agent_message", "text": step["say"]}})
            elif "think" in step:
                _print({"type": "item.completed", "item": {"id": f"item_{i}", "type": "reasoning", "text": step["think"]}})
            elif "call" in step:
                item = {"id": f"item_{i}", "type": "mcp_tool_call", "server": "diligent", "tool": step["call"],
                        "arguments": step.get("args", {}), "result": None, "error": None, "status": "in_progress"}
                _print({"type": "item.started", "item": item})
                _, _, res = _post(url, token, {"jsonrpc": "2.0", "id": mid, "method": "tools/call",
                                               "params": {"name": step["call"], "arguments": step.get("args", {})}}, session)
                mid += 1
                result = res["result"]
                entry["results"].append({"tool": step["call"], "isError": result.get("isError"),
                                         "text": result["content"][0]["text"]})
                _print({"type": "item.completed", "item": {**item, "result": result, "status": "completed"}})
            elif "outside" in step:
                _print({"type": "item.completed", "item": {"id": f"item_{i}", "type": step["outside"], "status": "declined"}})
            elif "sleep" in step:
                time.sleep(step["sleep"])
            elif "fail" in step:
                _print({"type": "turn.failed", "error": {"message": step["fail"]}})
                code = 1
                break
        if code == 0:
            _print({"type": "turn.completed", "usage": {"input_tokens": 1000, "cached_input_tokens": 800,
                                                        "cache_write_input_tokens": 0, "output_tokens": 50,
                                                        "reasoning_output_tokens": 10}})
    finally:
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return code


def run_app_server() -> int:
    rate = json.loads(os.environ.get("FAKE_CODEX_RATE") or '{"p": 40, "s": 80}')
    for raw in sys.stdin:
        msg = json.loads(raw)
        mid, method = msg.get("id"), msg.get("method")
        if mid is None:
            continue
        if method == "initialize":
            result = {"userAgent": "fake"}
        elif method == "account/rateLimits/read":
            result = {"rateLimits": {"limitId": "codex", "planType": "plus",
                                     "primary": {"usedPercent": rate["p"], "windowDurationMins": 300, "resetsAt": 1800000000},
                                     "secondary": {"usedPercent": rate["s"], "windowDurationMins": 10080,
                                                   "resetsAt": 1800500000}}}
        elif method == "model/list":
            result = {"data": [{"id": "gpt-x", "model": "gpt-x", "displayName": "GPT-X", "hidden": False, "isDefault": True,
                                "defaultReasoningEffort": "medium", "description": "가짜",
                                "supportedReasoningEfforts": [{"reasoningEffort": "low"}, {"reasoningEffort": "high"}]}]}
        else:
            print(json.dumps({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "nope"}}), flush=True)
            continue
        print(json.dumps({"jsonrpc": "2.0", "id": mid, "result": result}), flush=True)
    return 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["exec"]:
        sys.exit(run_exec(sys.argv[2:]))
    if sys.argv[1:2] == ["app-server"]:
        sys.exit(run_app_server())
    sys.exit(2)
