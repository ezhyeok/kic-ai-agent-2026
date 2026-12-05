"""OpenAI API 키로 바꾸기(DILIGENT_OPENAI_API_KEY): 인증 경로 고르기, Codex 자식 환경, 사용량 구획, 전환 스크립트.

진짜 Codex 와 OpenAI 는 부르지 않는다. 운영 .env 는 건드리지 않고 임시 파일만 쓴다. 세션 수준(가짜 Codex CLI) 시험은
tests/test_codex_backend.py 의 'API 키 경로' 절에 있다.
"""

import importlib.util
import io
import json
import os
import stat
import sys
from pathlib import Path

import pytest

from diligent import backends, codex_appserver, parse_dotenv, pricing
from diligent.codex_backend import CodexBackend

ROOT = Path(__file__).resolve().parents[1]
FAKE = Path(__file__).parent / "fake_codex.py"
KEY = "sk-test-fake-0123456789abcdef"
_spec = importlib.util.spec_from_file_location("openai_key_switch", ROOT / "scripts" / "openai_key_switch.py")
switch = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(switch)


# ---------------------------------------------------------------- 인증 경로
def test_auth_mode_follows_the_key_unless_told_otherwise():
    assert codex_appserver.auth_mode({}) == "subscription"
    assert codex_appserver.auth_mode({"DILIGENT_OPENAI_API_KEY": " "}) == "subscription"
    assert codex_appserver.auth_mode({"DILIGENT_OPENAI_API_KEY": KEY}) == "api_key"
    assert codex_appserver.auth_mode({"DILIGENT_OPENAI_API_KEY": KEY, "DILIGENT_CODEX_AUTH": "subscription"}) == "subscription"
    assert codex_appserver.auth_mode({"DILIGENT_CODEX_AUTH": "api_key"}) == "api_key"
    assert codex_appserver.auth_mode({"DILIGENT_OPENAI_API_KEY": KEY, "DILIGENT_CODEX_AUTH": "bogus"}) == "api_key"


def test_subscription_env_carries_no_key_and_no_codex_home(monkeypatch):
    """구독 경로: 셸에 CODEX_API_KEY·OPENAI_API_KEY·CODEX_HOME 이 있거나 DILIGENT_CODEX_ENV_PASS 에 적어도 넘기지 않는다
    (Codex 는 기본 위치의 로그인으로 돈다)."""
    for name in ("CODEX_API_KEY", "OPENAI_API_KEY", "CODEX_HOME"):
        monkeypatch.setenv(name, "/x" if name == "CODEX_HOME" else "sk-shell-0123456789abcdef")
    monkeypatch.setenv("DILIGENT_CODEX_ENV_PASS", "CODEX_API_KEY,OPENAI_API_KEY,CODEX_HOME,DILIGENT_OPENAI_API_KEY")
    env = codex_appserver.minimal_env({"DILIGENT_MCP_TOKEN": "t"})
    assert not {"CODEX_API_KEY", "OPENAI_API_KEY", "CODEX_HOME", "DILIGENT_OPENAI_API_KEY"} & set(env)
    assert env["DILIGENT_MCP_TOKEN"] == "t"


def test_api_key_env_uses_a_private_codex_home(monkeypatch, tmp_path):
    monkeypatch.setenv("DILIGENT_OPENAI_API_KEY", KEY)
    monkeypatch.setenv("DILIGENT_CODEX_CWD", str(tmp_path / "cwd"))
    monkeypatch.setenv("CODEX_HOME", str(Path.home() / ".codex"))  # 셸에 있어도 쓰지 않는다
    monkeypatch.setenv("DILIGENT_CODEX_ENV_PASS", "CODEX_HOME,DILIGENT_OPENAI_API_KEY")
    env = codex_appserver.minimal_env()
    home = tmp_path / "cwd" / "api_home"
    assert env["CODEX_HOME"] == str(home.resolve()) and env["CODEX_API_KEY"] == KEY
    assert "DILIGENT_OPENAI_API_KEY" not in env  # 키는 Codex 가 읽는 이름 하나로만
    assert stat.S_IMODE(home.stat().st_mode) == 0o700
    # 작업 폴더 기본값과 같은 곳: <DILIGENT_AGENT_CWD>/codex/api_home
    assert codex_appserver.api_home({"DILIGENT_AGENT_CWD": str(tmp_path / "a")}) == (tmp_path / "a" / "codex" / "api_home")


def test_usage_section_on_the_api_key_path_keeps_the_estimate_and_drops_the_plan(monkeypatch, tmp_path):
    events = [{"agent": "investigator", "kind": "usage", "model": "gpt-6.1-terra", "input_tokens": 100_000,
               "cached_input_tokens": 80_000, "output_tokens": 2_000, "reasoning_output_tokens": 0, "cost_basis": "api_key"}]
    snap = {"primary": {"used_percent": 1, "resets_at_unix": 1}, "secondary": {"used_percent": 2, "resets_at_unix": 2}}
    monkeypatch.setenv("DILIGENT_OPENAI_API_KEY", KEY)
    monkeypatch.setenv("DILIGENT_CODEX_CWD", str(tmp_path))
    sec = backends.usage_section(CodexBackend(workdir=tmp_path), events, snap, snap)
    assert "plan" not in sec and sec["cost_basis"] == "api_key"
    hand = (20_000 * 1.00 + 80_000 * 0.05 + 2_000 * 5.00) / 1e6
    assert sec["api_estimate"]["usd"] == pytest.approx(hand, abs=1e-4) and "OpenAI 대시보드" in sec["api_estimate"]["note"]
    # 구독 기록은 예전 그대로(요금제 한도 구획 + 같은 추정)
    monkeypatch.delenv("DILIGENT_OPENAI_API_KEY")
    sub = [{**events[0], "cost_basis": "subscription"}]
    sec = backends.usage_section(CodexBackend(workdir=tmp_path), sub, snap, snap)
    assert "plan" in sec and sec["api_estimate"]["usd"] == pytest.approx(hand, abs=1e-4)
    assert pricing.estimate([{**events[0], "cost_basis": "delta"}])["usd"] is None  # Claude 기록은 세지 않는다


def test_parse_dotenv_matches_the_loader(tmp_path):
    env = tmp_path / ".env"
    env.write_text("# c\nA='x y'\nB=\nA=second\n C = 3 \n", encoding="utf-8")
    assert parse_dotenv(env) == {"A": "x y", "C": "3"}
    assert parse_dotenv(tmp_path / "none") == {}


# ---------------------------------------------------------------- 전환 스크립트(scripts/openai_key_switch.py)
@pytest.fixture()
def sw(monkeypatch, tmp_path):
    """임시 .env 와 가짜 서비스 상태. 운영 서버(systemctl)·운영 .env 는 보지 않는다. 스크립트가 바꾸는 환경 변수·작업 폴더는 되돌린다."""
    monkeypatch.setattr(os, "environ", os.environ.copy())
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(switch, "service_env", lambda: {})
    monkeypatch.setattr(switch, "service_started", lambda: ("active", 0.0))
    monkeypatch.setattr(switch, "cli_version", lambda cli, env: "codex-cli test")
    env = tmp_path / "env"
    env.write_text(f"# 시험\nSEC_USER_AGENT=\"Test t@example.com\"\nDILIGENT_PUBLIC_DAILY_RUNS=30\n"
                   f"DILIGENT_CODEX_CWD={tmp_path / 'cwd'}\n", encoding="utf-8")
    env.chmod(0o644)

    def run(*args, stdin=""):
        monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
        return switch.main([*args, "--env-file", str(env)])

    run.env = env
    return run


def test_enable_writes_the_key_once_with_600_and_never_prints_it(sw, capsys):
    assert sw("enable", stdin=KEY + "\n") == 0
    out = capsys.readouterr()
    assert KEY not in out.out + out.err
    assert "pytest" in out.out and "python3 scripts/make_release.py" in out.out and "systemctl --user restart diligent" in out.out
    assert stat.S_IMODE(sw.env.stat().st_mode) == 0o600
    text = sw.env.read_text(encoding="utf-8")
    assert text.startswith("# 시험\nSEC_USER_AGENT=") and "DILIGENT_PUBLIC_DAILY_RUNS=30" in text
    assert parse_dotenv(sw.env)["DILIGENT_OPENAI_API_KEY"] == KEY
    other = "sk-proj-Another_key-0123456789"
    assert sw("enable", stdin=other + "\n") == 0  # 다시 넣으면 바꾼다(한 줄)
    text = sw.env.read_text(encoding="utf-8")
    assert text.count("DILIGENT_OPENAI_API_KEY=") == 1 and other in text and KEY not in text
    assert other not in capsys.readouterr().out


def test_enable_rejects_what_is_not_an_api_key_and_leaves_the_file(sw, capsys):
    before = sw.env.read_text(encoding="utf-8")
    for bad in ("", "hello", "sk-short", "sk-has space 0123456789abc"):
        assert sw("enable", stdin=bad + "\n") == 2
        out = capsys.readouterr()
        assert "바꾸지 않았습니다" in out.err and (not bad or bad not in out.out + out.err)
    assert sw.env.read_text(encoding="utf-8") == before and stat.S_IMODE(sw.env.stat().st_mode) == 0o644


def test_enable_through_the_release_link_edits_the_real_file(sw, tmp_path, monkeypatch):
    """배포 폴더의 .env 는 저장소 .env 를 가리키는 링크다: 링크를 넘겨도 링크는 그대로 두고 원래 파일을 고친다."""
    link = tmp_path / "release.env"
    link.symlink_to(sw.env)
    monkeypatch.setattr(sys, "stdin", io.StringIO(KEY + "\n"))
    assert switch.main(["enable", "--env-file", str(link)]) == 0
    assert link.is_symlink() and parse_dotenv(sw.env)["DILIGENT_OPENAI_API_KEY"] == KEY


def test_check_reports_the_service_auth_path_without_the_key(sw, capsys, monkeypatch, tmp_path):
    assert sw("check") == 0
    out = capsys.readouterr().out
    assert out.startswith("운영 서버 인증 경로: 구독 로그인") and "하루 전체 30회" in out and "접속 위치별 하루 2회(기본)" in out
    sw("enable", stdin=KEY + "\n")
    capsys.readouterr()
    assert sw("check") == 0
    out = capsys.readouterr().out
    assert out.startswith("운영 서버 인증 경로: API 키") and KEY not in out
    assert str((tmp_path / "cwd" / "api_home").resolve()) in out and "권한 600" in out
    # 서비스 드롭인이 구독을 정했으면 그쪽이 앞선다(.env 는 없는 이름만 채운다)
    monkeypatch.setattr(switch, "service_env", lambda: {"DILIGENT_CODEX_AUTH": "subscription"})
    sw("check")
    out = capsys.readouterr().out
    assert out.startswith("운영 서버 인증 경로: 구독 로그인") and "DILIGENT_CODEX_AUTH=subscription" in out


def test_disable_removes_the_key(sw, capsys):
    sw("enable", stdin=KEY + "\n")
    assert sw("disable") == 0
    assert "DILIGENT_OPENAI_API_KEY" not in sw.env.read_text(encoding="utf-8")
    assert stat.S_IMODE(sw.env.stat().st_mode) == 0o600 and "make_release" in capsys.readouterr().out
    assert sw("disable") == 0 and "이미 구독" in capsys.readouterr().out


def test_probe_never_sends_a_request_on_the_subscription_path(sw, capsys, monkeypatch):
    monkeypatch.setenv("DILIGENT_OPENAI_API_KEY", KEY)  # 셸·저장소 .env 의 값은 쓰지 않고 고른 .env 만 본다
    monkeypatch.setenv("DILIGENT_CODEX_CLI", "/nonexistent/codex")
    assert sw("probe") == 1 and "요청을 보내지 않았습니다" in capsys.readouterr().out


@pytest.mark.parametrize("steps, rc, says", [
    ([{"say": "OK"}], 0, "확인됨: API 키로 답을 받았습니다"),
    ([{"fail": "unexpected status 401 Unauthorized: Incorrect API key provided: sk-test-***cdef. auth error code: "
               "invalid_api_key"}], 1, "OpenAI API 키가 올바르지 않습니다"),
])
def test_probe_runs_codex_with_the_key_in_the_private_home(sw, capsys, monkeypatch, tmp_path, steps, rc, says):
    cli = tmp_path / "codex"
    cli.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE}" "$@"\n', encoding="utf-8")
    cli.chmod(0o755)
    scenario, log = tmp_path / "scenario.json", tmp_path / "calls.jsonl"
    scenario.write_text(json.dumps([steps]), encoding="utf-8")
    monkeypatch.setenv("FAKE_CODEX_SCENARIO", str(scenario))
    monkeypatch.setenv("FAKE_CODEX_LOG", str(log))
    monkeypatch.setenv("DILIGENT_CODEX_ENV_PASS", "FAKE_CODEX_SCENARIO,FAKE_CODEX_LOG")
    with sw.env.open("a", encoding="utf-8") as f:
        f.write(f"DILIGENT_CODEX_CLI={cli}\n")
    sw("enable", stdin=KEY + "\n")
    capsys.readouterr()
    assert sw("probe") == rc
    out = capsys.readouterr().out
    assert says in out and KEY not in out
    (call,) = [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()]
    assert call["api_key"] == KEY and call["codex_home"] == str((tmp_path / "cwd" / "api_home").resolve())
    assert 'forced_login_method="api"' in call["argv"] and not any(KEY in a for a in call["argv"])
