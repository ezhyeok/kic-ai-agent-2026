"""LLM 실행 계층.

현재 백엔드: 서버에 설치된 Claude Code를 Claude Agent SDK로 구동(데모·개발용).
공개 데모 URL 배포 전에는 API 키 기반 백엔드로 교체한다. 에이전트·도구 코드는 이 계층만 의존한다.
"""

from __future__ import annotations

import asyncio
import json
import os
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
    ToolUseBlock,
    create_sdk_mcp_server,
    tool,
)

from .tools import ToolInputError, ToolSpec

SERVER = "diligent"
PREFIX = f"mcp__{SERVER}__"
Emit = Callable[..., None]

# 개발 중 Claude Code 세션 안에서 실행될 때 하위 프로세스가 '중첩 세션'으로 인식되지 않도록 정리
for _k in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_CHILD_SESSION"):
    os.environ.pop(_k, None)


class AgentSession:
    def __init__(self, client: ClaudeSDKClient, agent: str, emit: Emit):
        self.client, self.agent, self.emit = client, agent, emit
        self.usage: list[dict] = []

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
                        self.emit(self.agent, "tool_call", tool=b.name.removeprefix(PREFIX), input=b.input)
            elif isinstance(m, ResultMessage):
                u = m.usage or {}
                rec = {
                    "turns": m.num_turns, "duration_ms": m.duration_ms, "cost_usd_list_price": m.total_cost_usd,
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
        self.model = model or os.environ.get("DILIGENT_MODEL", "claude-opus-5-5")
        self.cli_path = cli_path or os.environ.get("DILIGENT_CLAUDE_CLI") or None
        # 빈 작업 폴더: 프로젝트 CLAUDE.md·메모리 등 개발 맥락이 에이전트에 섞이지 않게 격리
        self.workdir = Path(workdir or os.environ.get("DILIGENT_AGENT_CWD", "data/agent_cwd")).resolve()
        self.workdir.mkdir(parents=True, exist_ok=True)

    @asynccontextmanager
    async def session(self, *, agent: str, system: str, tools: list[ToolSpec], emit: Emit, max_turns: int = 40):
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
            model=self.model,
            cli_path=self.cli_path,
            cwd=str(self.workdir),
        )
        async with ClaudeSDKClient(options=opts) as client:
            s = AgentSession(client, agent, emit)
            try:
                yield s
            finally:
                emit(agent, "session_end", calls=len(s.usage))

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
