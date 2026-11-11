"""Claude 실행 계층(선택): 서버에 설치된 Claude Code를 Claude Agent SDK로 구동한다.

기본 실행 계층은 Codex(OpenAI GPT, diligent/codex_backend.py)다. 이 모듈은 DILIGENT_BACKEND=claude 이거나 Codex 실행 계층에서
역할 모델을 claude-* 로 정했을 때만 불러온다(diligent/backends.py). claude_agent_sdk 가 없어도 기본 경로는 돈다.
에이전트·도구 코드는 실행 계층의 session() 모양만 의존한다.

역할별 모델: DILIGENT_MODEL_<역할>(DECOMPOSER, INVESTIGATOR, REDTEAM)로 그 역할의 세션만 다른 모델로 돌린다. 값이 codex,
codex:<모델>, gpt-… 이면 그 역할은 Codex 의 도구 경로(다른 역할과 같은 길)로 연다. DILIGENT_CODEX_TOOLLESS=1 이면 반대 측만
도구 없는 Codex(diligent/codex.py, 함정 시험 재현용)로 연다. 실제로 쓴 모델은 세션 종료 기록과 실행 결과의 models 에 남는다.
최종 브리프는 조사 세션이 이어서 쓰므로 조사 역할(INVESTIGATOR)의 모델을 따른다(브리프 세션은 따로 없다).
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Callable

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    ResultMessage,
    TextBlock,
    ThinkingBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
    create_sdk_mcp_server,
    tool,
)

from .codex import CodexSession, is_codex, parse_spec, toolless_requested
from .tools import ToolInputError, ToolSpec

DEFAULT_CLAUDE_MODEL = "claude-opus-5-5"

SERVER = "diligent"
PREFIX = f"mcp__{SERVER}__"
Emit = Callable[..., None]

# 개발 중 Claude Code 세션 안에서 실행될 때 하위 프로세스가 '중첩 세션'으로 인식되지 않도록 정리
for _k in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_CHILD_SESSION"):
    os.environ.pop(_k, None)


# 도구 함수가 직접 돌려준 오류의 머리말(이 경우 실행 기록은 도구 래퍼가 이미 남겼다)
_OWN_ERRORS = ("입력 오류:", "도구 실행 실패:")
_MISSING = re.compile(r"'([^']+)' is a required property")
_UNEXPECTED = re.compile(r"Additional properties are not allowed \((.+?) (?:was|were) unexpected\)")


def schema_rejection(content) -> str | None:
    """도구 입력이 스키마 검증에서 걸려 도구 함수까지 오지 못한 경우의 반려 사유(그 밖에는 None).

    이런 호출은 도구 래퍼를 거치지 않으므로 여기서 잡지 않으면 실행 기록에 '결과 없는 도구 호출'로 남는다.
    """
    if isinstance(content, list):
        content = " ".join(str(x.get("text", "")) for x in content if isinstance(x, dict))
    text = str(content or "").strip()
    if not text or text.startswith(_OWN_ERRORS):
        return None
    detail = text.removeprefix("Input validation error:").strip()
    missing, unexpected = _MISSING.search(detail), _UNEXPECTED.search(detail)
    if missing:
        detail = f"필수 항목이 빠졌습니다({missing.group(1)})"
    elif unexpected:
        detail = f"정해진 양식에 없는 항목이 들어 있습니다({unexpected.group(1).replace(chr(39), '')})"
    else:  # 그 밖의 형식 오류(값의 종류가 다름 등)는 원문을 덧붙인다
        detail = f"입력 형식이 정해진 양식과 맞지 않습니다({detail})"
    return f"입력 형식 오류로 접수되지 않았습니다: {detail}"


def role_model(agent: str, default: str) -> str:
    """역할별 모델: DILIGENT_MODEL_<역할>(예: DILIGENT_MODEL_REDTEAM=claude-sonnet-5-5)이 있으면 그 값, 없으면 기본 모델.

    역할은 세션 단위다(decomposer, investigator, redteam). 최종 브리프는 조사 세션이 이어서 쓰므로 조사 에이전트의 모델을 따른다."""
    return (os.environ.get(f"DILIGENT_MODEL_{agent.upper()}") or "").strip() or default


class AgentSession:
    def __init__(self, client: ClaudeSDKClient, agent: str, emit: Emit, model: str | None = None):
        self.client, self.agent, self.emit, self.model = client, agent, emit, model
        self.usage: list[dict] = []
        self._calls: dict[str, str] = {}  # 도구 호출 ID → 도구 이름
        self._cost_seen = 0.0  # SDK가 알려 주는 비용은 세션 누적값이다. 요청마다 늘어난 만큼만 기록한다.

    async def send(self, prompt: str, *, done: Callable[[], bool] | None = None, nudge: str = "", max_nudges: int = 2):
        await self.client.query(prompt)
        await self._drain()
        n = 0
        while done is not None and not done() and n < max_nudges:
            n += 1
            self.emit(self.agent, "nudge", text=nudge)
            await self.client.query(nudge)
            await self._drain()

    async def _drain(self):
        async for m in self.client.receive_response():
            if isinstance(m, AssistantMessage):
                for b in m.content:
                    if isinstance(b, TextBlock) and b.text.strip():
                        self.emit(self.agent, "text", text=b.text.strip())
                    elif isinstance(b, ThinkingBlock) and b.thinking.strip():
                        self.emit(self.agent, "thinking", text=b.thinking.strip())
                    elif isinstance(b, ToolUseBlock):
                        self._calls[b.id] = b.name.removeprefix(PREFIX)
                        self.emit(self.agent, "tool_call", tool=self._calls[b.id], input=b.input)
            elif isinstance(m, UserMessage) and isinstance(m.content, list):
                for b in m.content:
                    if isinstance(b, ToolResultBlock) and b.is_error and b.tool_use_id in self._calls:
                        error = schema_rejection(b.content)
                        if error:
                            self.emit(self.agent, "tool_result", tool=self._calls[b.tool_use_id], ok=False, ms=0, error=error)
            elif isinstance(m, ResultMessage):
                u = m.usage or {}
                total = m.total_cost_usd or 0.0
                delta, self._cost_seen = max(0.0, total - self._cost_seen), max(total, self._cost_seen)
                rec = {
                    "turns": m.num_turns, "duration_ms": m.duration_ms,
                    # 비용은 세션마다 Claude Code가 그 세션의 모델 정가로 계산한다. 역할마다 모델이 달라도 요청별 금액을 더하면 된다.
                    "model": self.model, "models_reported": sorted(m.model_usage) if m.model_usage else None,
                    "cost_usd_list_price": round(delta, 6), "session_cost_usd_list_price": round(total, 6),
                    "cost_basis": "delta",
                    "input_tokens": u.get("input_tokens"), "output_tokens": u.get("output_tokens"),
                    "cache_read_input_tokens": u.get("cache_read_input_tokens"),
                    "cache_creation_input_tokens": u.get("cache_creation_input_tokens"),
                    "is_error": m.is_error, "terminal_reason": getattr(m, "terminal_reason", None),
                }
                self.usage.append(rec)
                self.emit(self.agent, "usage", **rec)


class ClaudeCodeBackend:
    name = "claude-code (Claude Agent SDK)"

    def __init__(self, model: str | None = None, cli_path: str | None = None, workdir: str | Path | None = None):
        # 기본 모델: DILIGENT_CLAUDE_MODEL, 또는 claude 로 시작하는 DILIGENT_MODEL(기본 실행 계층이 Codex 라 DILIGENT_MODEL 이
        # GPT 모델 이름일 수 있다). 둘 다 없으면 DEFAULT_CLAUDE_MODEL.
        env_model = (os.environ.get("DILIGENT_MODEL") or "").strip()
        self.model = (model or (os.environ.get("DILIGENT_CLAUDE_MODEL") or "").strip()
                      or (env_model if env_model.lower().startswith("claude") else "") or DEFAULT_CLAUDE_MODEL)
        self.cli_path = cli_path or os.environ.get("DILIGENT_CLAUDE_CLI") or None
        # 빈 작업 폴더: 프로젝트 CLAUDE.md·메모리 등 개발 맥락이 에이전트에 섞이지 않게 격리
        self.workdir = Path(workdir or os.environ.get("DILIGENT_AGENT_CWD", "data/agent_cwd")).resolve()
        self.workdir.mkdir(parents=True, exist_ok=True)

    def model_for(self, agent: str) -> str:
        """이 역할의 세션이 쓸 모델(DILIGENT_MODEL_<역할>, 없으면 기본 모델)."""
        return role_model(agent, self.model)

    @asynccontextmanager
    async def session(self, *, agent: str, system: str, tools: list[ToolSpec], emit: Emit, max_turns: int = 40):
        model = self.model_for(agent)
        if is_codex(model) and toolless_requested():  # 함정 시험 재현용: 반대 측만 도구 없는 Codex(GPT)로
            s = CodexSession(agent=agent, system=system, tools=tools, emit=emit, spec=model)
            try:
                yield s
            finally:
                emit(agent, "session_end", calls=len(s.usage), model=s.model, backend=s.backend)
            return
        if is_codex(model):  # 이 역할만 OpenAI GPT(Codex CLI)로: 다른 역할과 같은 도구 경로(MCP 다리)
            from .codex_backend import CodexBackend

            async with CodexBackend(model=parse_spec(model)[1]).session(agent=agent, system=system, tools=tools, emit=emit,
                                                                        max_turns=max_turns) as s:
                yield s
            return
        server = create_sdk_mcp_server(name=SERVER, version="0.1.0", tools=[self._wrap(t, agent, emit) for t in tools])
        opts = ClaudeAgentOptions(
            system_prompt=system,
            mcp_servers={SERVER: server},
            strict_mcp_config=True,
            tools=[],  # Claude Code 기본 도구(파일·셸·웹) 전부 비활성화
            allowed_tools=[PREFIX + t.name for t in tools],
            setting_sources=[],
            skills=[],
            max_turns=max_turns,
            model=model,
            cli_path=self.cli_path,
            cwd=str(self.workdir),
        )
        async with ClaudeSDKClient(options=opts) as client:
            s = AgentSession(client, agent, emit, model=model)
            try:
                yield s
            finally:
                emit(agent, "session_end", calls=len(s.usage), model=model)

    @staticmethod
    def _wrap(spec: ToolSpec, agent: str, emit: Emit):
        @tool(spec.name, spec.description, spec.schema)
        async def handler(args):
            t0 = time.monotonic()
            try:
                result = await asyncio.to_thread(spec.handler, args)
            except ToolInputError as e:
                emit(agent, "tool_result", tool=spec.name, ok=False, ms=int((time.monotonic() - t0) * 1000), error=str(e))
                return {"content": [{"type": "text", "text": f"입력 오류: {e}"}], "is_error": True}
            except Exception as e:  # 데이터 접근 실패 등 — 에이전트가 읽고 대응하도록 그대로 전달
                msg = f"{type(e).__name__}: {e}"
                emit(agent, "tool_result", tool=spec.name, ok=False, ms=int((time.monotonic() - t0) * 1000), error=msg)
                return {"content": [{"type": "text", "text": f"도구 실행 실패: {msg}"}], "is_error": True}
            emit(agent, "tool_result", tool=spec.name, ok=True, ms=int((time.monotonic() - t0) * 1000), output=result)
            return {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False, default=str)}]}

        return handler
