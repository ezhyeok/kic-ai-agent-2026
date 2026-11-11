"""DiliGent 도구를 MCP(Model Context Protocol) 서버로 내보내는 다리. 실행 중인 이 파이썬 프로세스 안에서 streamable HTTP 로 연다.

왜 같은 프로세스인가: 도구는 실행 하나의 조사 상태(Investigation: 근거 저장소, 가정, 신호, 제출물)를 읽고 고친다. Codex CLI 가
따로 띄우는 MCP 서버(stdio)는 다른 프로세스라 그 상태를 볼 수 없다. 그래서 127.0.0.1 의 임의 포트에 HTTP 서버를 열고 Codex 에는
주소만 알려 준다(-c mcp_servers.<이름>.url=...). 도구 호출은 이 프로세스의 이벤트 루프에서 받아 Claude 경로(llm.py 의 도구
래퍼)와 같게 asyncio.to_thread 로 실행하고, 실행 기록(emit)도 같은 모양(tool_call, tool_result)으로 남긴다.

구현 범위(MCP streamable HTTP 의 최소 부분, 2025-03-26 이후 판)
- POST /mcp: JSON-RPC 메시지 하나(또는 배열)를 받아 application/json 으로 답한다. SSE 스트림은 쓰지 않는다.
- 메서드: initialize, notifications/*(알림), ping, tools/list, tools/call. 그 밖은 -32601(없는 메서드).
- GET /mcp 는 405(서버가 먼저 보내는 알림 스트림 없음), DELETE /mcp 는 세션 종료로 보고 200.
- 입력 검사: 도구 스키마(type, properties, required, additionalProperties, enum, items, minimum, maximum)로 먼저 검사한다.
  Claude Code 는 도구에 넘기기 전에 스키마를 검사하지만 Codex 는 하지 않으므로, 같은 반려 문구를 여기서 낸다.
- 보안: 127.0.0.1 에만 열고 실행마다 새 bearer 토큰(난수)을 요구한다. 토큰은 환경 변수로 Codex 에 넘겨 명령줄(ps)에 나오지
  않는다. Host 헤더가 127.0.0.1/localhost 가 아니면 거부한다(DNS 리바인딩 방지).
- 도구는 한 번에 하나씩 실행한다(조사 상태는 스레드 안전하지 않다). Codex 에도 병렬 호출을 끄라고 알린다.
- 조회 도구 호출 수 한도(max_calls): 넘으면 조회 대신 제출하라는 반려를 돌려준다(Claude 경로의 max_turns 에 해당). 제출 도구는
  한도와 무관하게 받는다.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import hmac
import json
import secrets
import socket
import time
from typing import Callable

from .tools import ToolInputError, ToolSpec

Emit = Callable[..., None]
SERVER_NAME = "diligent"
TOKEN_ENV = "DILIGENT_MCP_TOKEN"  # Codex 에 bearer 토큰을 넘기는 환경 변수 이름(값은 명령줄에 쓰지 않는다)
PATH = "/mcp"
PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")  # 클라이언트가 고른 판이 이 안에 있으면 그대로 쓴다
SUBMIT_PREFIX = "submit_"
_STATE_TOOLS = ("propose_signal",)  # 조회가 아니라 조사 상태에 무언가를 등록하는 도구(제출 도구와 함께 읽기 전용 표시를 하지 않는다)


# ---------------------------------------------------------------- 입력 스키마 검사(도구 스키마가 쓰는 부분만)
_TYPES = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
}


class SchemaError(ValueError):
    """스키마에 맞지 않는 입력. kind: missing / unexpected / invalid."""

    def __init__(self, kind: str, path: str, detail: str):
        super().__init__(detail)
        self.kind, self.path, self.detail = kind, path, detail


def _where(path: str) -> str:
    return path or "입력"


def validate(value, schema: dict, path: str = ""):
    """도구 입력을 스키마로 검사하고, 정수 자리에 온 3.0 같은 값은 정수로 바꾼 사본을 돌려준다(맞지 않으면 SchemaError)."""
    if not isinstance(schema, dict):
        return value
    types = schema.get("type")
    if types is not None:
        allowed = types if isinstance(types, list) else [types]
        if ("integer" in allowed and isinstance(value, float) and value.is_integer()
                and not any(t in ("number",) for t in allowed)):
            value = int(value)
        if not any(_TYPES.get(t, lambda v: True)(value) for t in allowed):
            raise SchemaError("invalid", path, f"{_where(path)}: {json.dumps(value, ensure_ascii=False)[:80]} is not of type "
                                               f"{' or '.join(repr(t) for t in allowed)}")
    if "enum" in schema and value not in schema["enum"]:
        raise SchemaError("invalid", path, f"{_where(path)}: {json.dumps(value, ensure_ascii=False)[:80]} is not one of "
                                           f"{json.dumps(schema['enum'], ensure_ascii=False)[:300]}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            raise SchemaError("invalid", path, f"{_where(path)}: {value} is less than the minimum of {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            raise SchemaError("invalid", path, f"{_where(path)}: {value} is greater than the maximum of {schema['maximum']}")
    if isinstance(value, dict):
        props = schema.get("properties") or {}
        for key in schema.get("required") or []:
            if key not in value:
                raise SchemaError("missing", path, f"'{key}' is a required property" + (f" ({path})" if path else ""))
        extra = schema.get("additionalProperties", True)
        out = {}
        for key, v in value.items():
            sub = f"{path}.{key}" if path else key
            if key in props:
                out[key] = validate(v, props[key], sub)
            elif extra is False:
                raise SchemaError("unexpected", path, f"Additional properties are not allowed ('{key}' was unexpected)"
                                                      + (f" ({path})" if path else ""))
            else:
                out[key] = validate(v, extra, sub) if isinstance(extra, dict) else v
        return out
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        return [validate(v, schema["items"], f"{path}[{i}]") for i, v in enumerate(value)]
    return value


def rejection_text(err: SchemaError) -> str:
    """스키마 검사에서 걸린 입력의 반려 사유. llm.schema_rejection 과 같은 문구를 쓴다(화면·평가가 같은 기준으로 센다)."""
    if err.kind == "missing":
        name = err.detail.split("'")[1]
        detail = f"필수 항목이 빠졌습니다({name}{', ' + err.path if err.path else ''})"
    elif err.kind == "unexpected":
        name = err.detail.split("'")[1]
        detail = f"정해진 양식에 없는 항목이 들어 있습니다({name}{', ' + err.path if err.path else ''})"
    else:
        detail = f"입력 형식이 정해진 양식과 맞지 않습니다({err.detail})"
    return f"입력 형식 오류로 접수되지 않았습니다: {detail}"


# ---------------------------------------------------------------- 서버
def _annotations(name: str) -> dict:
    """MCP 도구 표시: 조회 도구는 읽기 전용, 제출·등록 도구는 조사 상태를 바꾼다(되돌릴 수 없는 외부 변경은 없다)."""
    writes = name.startswith(SUBMIT_PREFIX) or name in _STATE_TOOLS
    return {"readOnlyHint": not writes, "destructiveHint": False, "idempotentHint": not writes, "openWorldHint": False}


def _jsonrpc_error(mid, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


class McpBridge:
    """도구 목록(ToolSpec)을 MCP 서버로 연다. `async with McpBridge(...) as bridge:` 안에서 bridge.url 로 접속한다.

    기록: 도구를 부를 때마다 emit(agent, 'tool_call', tool, input)과 emit(agent, 'tool_result', tool, ok, ms, output|error).
    self.calls 에 호출마다 {tool, ok, ms, error} 를, self.accepted 에 접수된 제출 도구 이름을 남긴다."""

    def __init__(self, tools: list[ToolSpec], *, agent: str, emit: Emit, name: str = SERVER_NAME,
                 max_calls: int | None = None, host: str = "127.0.0.1"):
        names = [t.name for t in tools]
        if len(set(names)) != len(names):
            raise ValueError(f"도구 이름이 겹칩니다: {names}")
        self.tools = {t.name: t for t in tools}
        self.agent, self.emit, self.name, self.host = agent, emit, name, host
        self.max_calls = max_calls
        self.token = secrets.token_urlsafe(32)
        self.session_id = secrets.token_hex(16)
        self.calls: list[dict] = []
        self.accepted: list[str] = []
        self.lookups = 0  # 제출 도구가 아닌 호출 수(한도 계산용)
        # 호출이 끝날 때마다 부르는 함수(선택): {tool, input, ok, ms, output|error}. 세션이 앞선 대화를 다시 붙일 때 쓴다
        self.on_call: Callable[[dict], None] | None = None
        self.port: int | None = None
        self._lock = asyncio.Lock()
        self._server = None
        self._task: asyncio.Task | None = None
        self._sock: socket.socket | None = None

    # ------------------------------------------------------------ 시작·종료
    @property
    def url(self) -> str:
        if self.port is None:
            raise RuntimeError("MCP 다리가 아직 열리지 않았습니다.")
        return f"http://{self.host}:{self.port}{PATH}"

    async def start(self) -> str:
        import uvicorn  # 서버(FastAPI)와 같은 의존성

        class _Server(uvicorn.Server):
            @contextlib.contextmanager
            def capture_signals(self):  # 호스트 프로그램(웹 서버·명령줄)의 신호 처리기를 건드리지 않는다
                yield

        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((self.host, 0))  # 0: 운영체제가 비어 있는 포트를 고른다
        sock.listen(64)
        sock.setblocking(False)
        self._sock, self.port = sock, sock.getsockname()[1]
        config = uvicorn.Config(self._app, host=self.host, port=self.port, interface="asgi3", log_config=None,
                                log_level="warning", access_log=False, lifespan="off", ws="none", proxy_headers=False,
                                server_header=False, date_header=False, timeout_graceful_shutdown=2,
                                timeout_keep_alive=600)
        self._server = _Server(config)
        self._task = asyncio.create_task(self._server.serve(sockets=[sock]), name=f"mcp-bridge-{self.agent}")
        for _ in range(500):  # 최대 5초
            if self._server.started:
                return self.url
            if self._task.done():
                break
            await asyncio.sleep(0.01)
        await self.stop()
        raise RuntimeError("MCP 다리를 열지 못했습니다.")

    async def stop(self) -> None:
        if self._server is not None:
            self._server.should_exit = True
        if self._task is not None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._task, 10)
        if self._sock is not None:
            with contextlib.suppress(OSError):
                self._sock.close()
        self._server, self._task, self._sock = None, None, None

    async def __aenter__(self) -> "McpBridge":
        await self.start()
        return self

    async def __aexit__(self, *exc) -> bool:
        await self.stop()
        return False

    def codex_config(self) -> list[str]:
        """Codex 실행 인자(-c ...)로 이 서버를 알린다. 토큰은 값 대신 환경 변수 이름만 적는다(child_env 로 넘긴다)."""
        key = f"mcp_servers.{self.name}"
        pairs = [
            (f"{key}.url", json.dumps(self.url)),
            (f"{key}.bearer_token_env_var", json.dumps(TOKEN_ENV)),
            (f"{key}.startup_timeout_sec", "30"),
            (f"{key}.tool_timeout_sec", "900"),  # SEC 자료를 처음 받는 조회는 수십 초가 걸릴 수 있다
            (f"{key}.supports_parallel_tool_calls", "false"),
            (f"{key}.default_tools_approval_mode", json.dumps("approve")),  # 비대화형 실행: 도구마다 승인을 묻지 않는다
            (f"{key}.required", "true"),  # 다리에 붙지 못하면 Codex 가 바로 실패한다(도구 없이 답을 지어내지 않게)
        ]
        out: list[str] = []
        for k, v in pairs:
            out += ["-c", f"{k}={v}"]
        return out

    def child_env(self) -> dict[str, str]:
        return {TOKEN_ENV: self.token}

    # ------------------------------------------------------------ HTTP(ASGI)
    async def _app(self, scope, receive, send):
        if scope["type"] != "http":
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers") or []}
        body = b""
        while True:
            msg = await receive()
            body += msg.get("body", b"")
            if not msg.get("more_body"):
                break
        status, payload, extra = await self._http(scope["method"], scope.get("path", ""), headers, body)
        out_headers = [(b"content-type", b"application/json")] if payload is not None else []
        out_headers += [(k.encode("latin-1"), v.encode("latin-1")) for k, v in extra.items()]
        data = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8") if payload is not None else b""
        out_headers.append((b"content-length", str(len(data)).encode()))
        await send({"type": "http.response.start", "status": status, "headers": out_headers})
        await send({"type": "http.response.body", "body": data})

    def _host_ok(self, host: str) -> bool:
        name = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
        return name in ("127.0.0.1", "localhost", self.host)

    async def _http(self, method: str, path: str, headers: dict, body: bytes) -> tuple[int, object, dict]:
        if path.rstrip("/") != PATH:
            return 404, {"error": "not found"}, {}
        if not self._host_ok(headers.get("host", "")):
            return 403, {"error": "forbidden host"}, {}
        auth = headers.get("authorization", "")
        if not hmac.compare_digest(auth.encode(), f"Bearer {self.token}".encode()):
            return 401, {"error": "unauthorized"}, {"www-authenticate": "Bearer"}
        if method == "GET":  # 서버가 먼저 보내는 알림 스트림은 없다
            return 405, None, {"allow": "POST, DELETE"}
        if method == "DELETE":
            return 200, None, {}
        if method != "POST":
            return 405, None, {"allow": "POST, DELETE"}
        try:
            msg = json.loads(body.decode("utf-8") or "null")
        except ValueError:
            return 400, _jsonrpc_error(None, -32700, "Parse error"), {}
        batch = isinstance(msg, list)
        replies = [r for r in [await self._rpc(m) for m in (msg if batch else [msg])] if r is not None]
        extra = {"mcp-session-id": self.session_id}
        if not replies:  # 알림·응답만 왔다
            return 202, None, extra
        return 200, (replies if batch else replies[0]), extra

    async def _rpc(self, m) -> dict | None:
        if not isinstance(m, dict) or m.get("jsonrpc") != "2.0":
            return _jsonrpc_error(None, -32600, "Invalid Request")
        if "method" not in m:  # 클라이언트가 보낸 응답(우리는 요청을 보내지 않으므로 무시)
            return None
        method, mid, params = m["method"], m.get("id"), m.get("params") or {}
        if mid is None:  # 알림(notifications/initialized, notifications/cancelled 등)
            return None
        if method == "initialize":
            asked = str(params.get("protocolVersion") or "")
            return {"jsonrpc": "2.0", "id": mid, "result": {
                "protocolVersion": asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": self.name, "version": "0.1.0"},
                "instructions": "DiliGent 실사 도구다. 자료 조회와 제출은 이 도구로만 한다(셸 명령·파일·웹 검색은 쓰지 않는다).",
            }}
        if method == "ping":
            return {"jsonrpc": "2.0", "id": mid, "result": {}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": mid, "result": {"tools": [
                {"name": t.name, "description": t.description, "inputSchema": t.schema, "annotations": _annotations(t.name)}
                for t in self.tools.values()]}}
        if method == "tools/call":
            name = str(params.get("name") or "")
            args = params.get("arguments")
            return {"jsonrpc": "2.0", "id": mid, "result": await self.call(name, {} if args is None else args)}
        return _jsonrpc_error(mid, -32601, f"Method not found: {method}")

    # ------------------------------------------------------------ 도구 실행
    def _record(self, tool: str, args, ok: bool, ms: int, *, output=None, error: str | None = None) -> None:
        self.calls.append({"tool": tool, "ok": ok, "ms": ms, **({"error": error} if error else {})})
        if self.on_call is not None:
            rec = {"tool": tool, "input": args, "ok": ok, "ms": ms}
            rec.update({"output": output} if ok else {"error": error})
            self.on_call(rec)

    def _fail(self, tool: str, args, t0: float, error: str, text: str) -> dict:
        ms = int((time.monotonic() - t0) * 1000)
        self.emit(self.agent, "tool_result", tool=tool, ok=False, ms=ms, error=error)
        self._record(tool, args, False, ms, error=error)
        return {"content": [{"type": "text", "text": text}], "isError": True}

    async def call(self, name: str, args) -> dict:
        """도구 하나를 부른다(MCP tools/call 결과 모양으로 돌려준다). Claude 경로의 도구 래퍼와 같은 기록·반려 문구를 쓴다."""
        t0 = time.monotonic()
        self.emit(self.agent, "tool_call", tool=name, input=copy.deepcopy(args))
        spec = self.tools.get(name)
        if spec is None:
            error = f"이 세션에서 쓸 수 없는 도구입니다({name}). 쓸 수 있는 도구: {sorted(self.tools)}"
            return self._fail(name, args, t0, error, f"입력 오류: {error}")
        try:
            clean = validate(args, spec.schema)
        except SchemaError as e:
            error = rejection_text(e)
            return self._fail(name, args, t0, error, error)
        submit = name.startswith(SUBMIT_PREFIX)
        if not submit and self.max_calls is not None and self.lookups >= self.max_calls:
            error = (f"이 단계의 조회 한도({self.max_calls}회)에 이르렀습니다. 더 조회하지 말고 지금까지 모은 근거로 제출하세요.")
            return self._fail(name, args, t0, error, f"입력 오류: {error}")
        if not submit:
            self.lookups += 1
        async with self._lock:  # 조사 상태는 한 번에 한 도구만 고친다
            # 여러 호출이 한꺼번에 들어오면 줄을 선다. 걸린 시간(ms)은 줄 선 시간을 빼고 이 도구가 실제로 돈 시간만 잰다.
            t_run = time.monotonic()
            wait_ms = int((t_run - t0) * 1000)
            try:
                result = await asyncio.to_thread(spec.handler, clean)
            except ToolInputError as e:
                return self._fail(name, args, t_run, str(e), f"입력 오류: {e}")
            except Exception as e:  # noqa: BLE001 - 데이터 접근 실패 등: 에이전트가 읽고 대응하도록 그대로 전달(Claude 경로와 같다)
                msg = f"{type(e).__name__}: {e}"
                return self._fail(name, args, t_run, msg, f"도구 실행 실패: {msg}")
            ms = int((time.monotonic() - t_run) * 1000)
        waited = {"wait_ms": wait_ms} if wait_ms >= 50 else {}   # 줄 선 시간이 눈에 띌 때만 남긴다
        self.emit(self.agent, "tool_result", tool=name, ok=True, ms=ms, output=result, **waited)
        self._record(name, args, True, ms, output=result)
        if submit:
            self.accepted.append(name)
        return {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False, default=str)}], "isError": False}
