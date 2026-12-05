"""실행 계층 고르기. 명령줄(run.py)·웹 서버(server.py)·측정 스크립트가 이 함수 하나로 실행 계층을 만든다.

- DILIGENT_BACKEND=codex(기본): 모든 역할을 OpenAI GPT(서버에 로그인된 Codex CLI, diligent/codex_backend.py)로 돌린다.
  .env 에 DILIGENT_OPENAI_API_KEY 가 있으면 구독 로그인 대신 그 API 키로 부른다(codex_appserver.auth_mode).
  모델은 DILIGENT_CODEX_MODEL 또는 DILIGENT_MODEL(claude-* 가 아니면), 역할별로 DILIGENT_MODEL_<역할>
  (DECOMPOSER, INVESTIGATOR, REDTEAM). 추론 노력은 DILIGENT_CODEX_EFFORT, 역할별 DILIGENT_CODEX_EFFORT_<역할>.
- DILIGENT_BACKEND=claude: 지금까지의 Claude Agent SDK 경로(llm.ClaudeCodeBackend). claude_agent_sdk 는 이때만 불러온다.
- 섞기: codex 에서 역할 모델이 claude-* 이면(예: DILIGENT_MODEL_REDTEAM=claude-opus-5-5) 그 역할만 Claude 로 연다.
최종 브리프는 조사 세션이 이어서 쓰므로 조사 역할(INVESTIGATOR)의 실행 계층·모델을 따른다.
"""

from __future__ import annotations

import os

from . import codex_appserver, pricing
from .codex_backend import ROLES, CodexBackend, is_claude_model, run_usage

CODEX_NAMES = ("codex", "codex-cli", "openai", "gpt")
CLAUDE_NAMES = ("claude", "claude-code", "anthropic")


def backend_kind(value: str | None = None) -> str:
    """'codex' 또는 'claude'. 값이 없으면 codex(Claude 를 쓸 수 없어도 서비스가 돈다)."""
    v = (value if value is not None else os.environ.get("DILIGENT_BACKEND") or "").strip().lower()
    if not v or v in CODEX_NAMES:
        return "codex"
    if v in CLAUDE_NAMES:
        return "claude"
    raise ValueError(f"알 수 없는 실행 계층 DILIGENT_BACKEND={v!r}. codex 또는 claude 중 하나입니다.")


def _claude_roles() -> list[str]:
    return [r for r in ROLES if is_claude_model(os.environ.get(f"DILIGENT_MODEL_{r.upper()}"))]


class RoutedBackend:
    """기본은 Codex, 역할 모델이 claude-* 인 역할만 Claude 로 여는 실행 계층."""

    def __init__(self, codex: CodexBackend, claude_roles: list[str]):
        from .llm import ClaudeCodeBackend  # Claude 를 고른 역할이 있을 때만 불러온다

        self.codex, self.claude = codex, ClaudeCodeBackend()
        self.claude_roles = list(claude_roles)
        self.model = codex.model
        self.name = f"{codex.name} + claude-code({', '.join(self.claude_roles)})"

    def model_for(self, agent: str) -> str:
        return self.claude.model_for(agent) if agent in self.claude_roles else self.codex.model_for(agent)

    def session(self, *, agent: str, **kw):
        return (self.claude if agent in self.claude_roles else self.codex).session(agent=agent, **kw)

    async def plan_usage(self):
        return await self.codex.plan_usage()

    def describe(self) -> dict:
        return {**self.codex.describe(), "claude_roles": self.claude_roles}


def make_backend(kind: str | None = None, **codex_kw):
    """DILIGENT_BACKEND 에 맞는 실행 계층. codex_kw 는 CodexBackend 에 넘긴다(측정 스크립트가 모델·추론 노력을 정할 때)."""
    if backend_kind(kind) == "claude":
        from .llm import ClaudeCodeBackend

        return ClaudeCodeBackend()
    codex = CodexBackend(**codex_kw)
    claude_roles = _claude_roles()
    return RoutedBackend(codex, claude_roles) if claude_roles else codex


async def plan_snapshot(backend) -> dict | None:
    """요금제 한도 사용률(Codex 실행 계층만). 금액이 있는 계층(Claude)이나 읽지 못하면 None."""
    fn = getattr(backend, "plan_usage", None)
    if fn is None:
        return None
    try:
        return await fn()
    except Exception:  # noqa: BLE001 - 사용률은 부가 기록이다. 실행을 막지 않는다
        return None


def usage_section(backend, events: list[dict], before: dict | None, after: dict | None) -> dict:
    """실행 결과의 usage 구획: 토큰 합계(역할별). Codex 면 요금제 한도 사용률 앞뒤와 차이(구독 로그인일 때만), 그리고 API 정가
    환산 추정(공식 가격표에 있는 모델만, diligent/pricing.py)."""
    if getattr(backend, "plan_usage", None) is None:
        return run_usage(events)
    api_key = codex_appserver.auth_mode() == codex_appserver.API_KEY  # API 키: 구독 요금제 한도 구획을 넣지 않는다
    out = run_usage(events) if api_key else run_usage(events, before, after)
    out["api_estimate"] = pricing.estimate([e for e in events if e.get("kind") == "usage"])
    return out
