"""실행 계층 고르기(diligent/backends.py): 기본은 Codex, DILIGENT_BACKEND=claude 이면 Claude, 역할 모델이 claude-* 이면 그 역할만
Claude. 모델을 부르지 않는다."""

import asyncio
from contextlib import asynccontextmanager

import pytest

from diligent import backends
from diligent.codex_backend import CodexBackend

ROLE_VARS = ("DILIGENT_BACKEND", "DILIGENT_MODEL_DECOMPOSER", "DILIGENT_MODEL_INVESTIGATOR", "DILIGENT_MODEL_REDTEAM",
             "DILIGENT_MODEL", "DILIGENT_CODEX_MODEL")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path):
    for k in ROLE_VARS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("DILIGENT_CODEX_CWD", str(tmp_path / "codex"))


def test_backend_kind_defaults_to_codex():
    assert backends.backend_kind("") == "codex" and backends.backend_kind("Codex-CLI") == "codex"
    assert backends.backend_kind("claude") == "claude" and backends.backend_kind("claude-code") == "claude"
    with pytest.raises(ValueError, match="알 수 없는 실행 계층"):
        backends.backend_kind("gemini")


def test_make_backend_is_codex_without_any_setting(monkeypatch):
    monkeypatch.delenv("DILIGENT_CODEX_EFFORT", raising=False)
    b = backends.make_backend()
    assert isinstance(b, CodexBackend) and b.model == "gpt-6.1-terra" and b.effort == "medium"
    assert {r["model"] for r in b.describe()["roles"].values()} == {"gpt-6.1-terra"}


def test_model_env_overrides_the_default(monkeypatch):
    monkeypatch.setenv("DILIGENT_CODEX_MODEL", "gpt-6.1-sol")
    assert backends.make_backend().model == "gpt-6.1-sol"
    monkeypatch.delenv("DILIGENT_CODEX_MODEL")
    monkeypatch.setenv("DILIGENT_MODEL", "codex:gpt-6-astra")  # claude-* 가 아닌 DILIGENT_MODEL 도 받는다
    assert backends.make_backend().model == "gpt-6-astra"
    monkeypatch.setenv("DILIGENT_MODEL_REDTEAM", "gpt-6-luna")
    assert backends.make_backend().model_for("redteam") == "gpt-6-luna"


def test_make_backend_claude_when_asked(monkeypatch):
    monkeypatch.setenv("DILIGENT_BACKEND", "claude")
    from diligent.llm import ClaudeCodeBackend

    assert isinstance(backends.make_backend(), ClaudeCodeBackend)


def test_claude_role_model_routes_only_that_role(monkeypatch):
    monkeypatch.setenv("DILIGENT_MODEL_REDTEAM", "claude-opus-5-5")
    monkeypatch.setenv("DILIGENT_CODEX_MODEL", "gpt-6-astra")
    b = backends.make_backend()
    assert isinstance(b, backends.RoutedBackend) and b.claude_roles == ["redteam"]
    assert b.model_for("redteam") == "claude-opus-5-5" and b.model_for("investigator") == "gpt-6-astra"
    opened = []

    def fake(label):
        @asynccontextmanager
        async def session(*, agent, **kw):
            opened.append((label, agent))
            yield None
        return session

    b.codex.session, b.claude.session = fake("codex"), fake("claude")

    async def go():
        for agent in ("decomposer", "investigator", "redteam"):
            async with b.session(agent=agent, system="s", tools=[], emit=None):
                pass

    asyncio.run(go())
    assert opened == [("codex", "decomposer"), ("codex", "investigator"), ("claude", "redteam")]
    assert b.describe()["claude_roles"] == ["redteam"]


def test_plan_snapshot_and_usage_section():
    class NoPlan:
        pass

    class WithPlan:
        async def plan_usage(self):
            return {"primary": {"used_percent": 1, "resets_at_unix": 1}, "secondary": {"used_percent": 2, "resets_at_unix": 2}}

    class Broken:
        async def plan_usage(self):
            raise RuntimeError("x")

    assert asyncio.run(backends.plan_snapshot(NoPlan())) is None
    assert asyncio.run(backends.plan_snapshot(Broken())) is None
    snap = asyncio.run(backends.plan_snapshot(WithPlan()))
    events = [{"agent": "investigator", "kind": "usage", "input_tokens": 5, "cost_basis": "subscription"}]
    assert "plan" not in backends.usage_section(NoPlan(), events, None, None)
    sec = backends.usage_section(WithPlan(), events, snap, snap)
    assert sec["plan"]["delta"]["primary"]["used_percent_delta"] == 0 and sec["tokens"]["input_tokens"] == 5
