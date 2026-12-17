"""Codex CLI 의 app-server(JSON-RPC, 표준 입출력)에 읽기 전용 질문만 한다: ChatGPT 요금제 한도 사용률, 이 로그인으로 쓸 수 있는 모델.

- 모델을 부르지 않는다(요금제 사용량을 쓰지 않는다). 허용 목록에 있는 읽기 메서드만 보낸다. 설정을 쓰는 메서드
  (config/value/write, config/batchWrite 등)는 이 모듈로 보낼 수 없다.
- ~/.codex 의 파일을 이 모듈이 직접 읽거나 고치지 않는다. 구독 경로에서는 인증을 CLI 가 기본 위치(~/.codex)에서 스스로 읽는다
  (CODEX_HOME 을 넘기지 않는다).
- `codex exec --json` 의 이벤트에는 토큰 수(turn.completed.usage)만 있고 한도 사용률은 없다(0.160 확인). 그래서 실행 앞뒤로
  account/rateLimits/read 를 따로 읽어 차이를 잰다. 사용률은 정수(%)라 짧은 실행은 0%p 로 나올 수 있다(그대로 기록한다).

인증 경로(auth_mode). DiliGent 가 띄우는 Codex 에만 적용한다(공용 ~/.codex 와 다른 Codex 사용은 그대로).
- 'subscription'(기본): 서버에 로그인된 ChatGPT 구독. CODEX_HOME·CODEX_API_KEY 를 넘기지 않는다.
- 'api_key': .env 의 DILIGENT_OPENAI_API_KEY 가 있으면. 키는 실행 단위 환경 변수 CODEX_API_KEY 로만 넘기고, CODEX_HOME 을
  DiliGent 전용 폴더(<Codex 작업 폴더 상위>/api_home, 권한 700)로 돌린다. 그 폴더에는 로그인 파일이 없으므로 Codex 는 이 키 말고
  다른 인증을 찾을 수 없다(구독 로그인 파일 ~/.codex/auth.json 은 읽지 않는다. Codex CLI 0.174.0 으로 확인, docs/codex_backend.md 8절).
  요금제 한도 사용률은 ChatGPT 구독의 값이라 읽지 않는다.
- DILIGENT_CODEX_AUTH=subscription 이면 키가 있어도 구독 경로(운영자 본인의 측정 실행), api_key 면 키가 없어도 API 키 경로
  (구독으로 돌아가지 않고 실패한다).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping

READ_ONLY_METHODS = ("account/rateLimits/read", "model/list")
DEFAULT_TIMEOUT_S = 30.0
API_KEY_ENV = "DILIGENT_OPENAI_API_KEY"
AUTH_ENV = "DILIGENT_CODEX_AUTH"
SUBSCRIPTION, API_KEY = "subscription", "api_key"
API_HOME = "api_home"  # API 키 경로의 CODEX_HOME(Codex 작업 폴더 상위 아래)


class AppServerError(RuntimeError):
    """app-server 에 묻지 못함(CLI 없음, 시간 초과, 오류 응답)."""


def codex_cli() -> str:
    return os.environ.get("DILIGENT_CODEX_CLI") or shutil.which("codex") or "codex"


# Codex 자식 프로세스에 넘기는 환경 변수(허용 목록). DiliGent 프로세스의 비밀 값(.env 의 DILIGENT_ORIGIN_SECRET 등)은 넘기지
# 않는다. Codex 는 실행 환경을 ~/.codex 아래 파일(셸 스냅숏)에 적을 수 있다(2026-11-11 확인). 인증 변수(CODEX_HOME, CODEX_API_KEY)는
# 셸에 있어도 넘기지 않고 auth_env() 로만 정한다. 더 넘길 것이 있으면(사내 프록시·인증서 등) DILIGENT_CODEX_ENV_PASS=이름1,이름2.
ENV_KEEP = ("PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "LANGUAGE", "TERM", "TZ", "TMPDIR", "XDG_RUNTIME_DIR",
            "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME", "DBUS_SESSION_BUS_ADDRESS", "SSL_CERT_FILE", "SSL_CERT_DIR",
            "NODE_EXTRA_CA_CERTS", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY", "http_proxy", "https_proxy",
            "no_proxy", "all_proxy")
AUTH_VARS = ("CODEX_HOME", "CODEX_API_KEY", "OPENAI_API_KEY", API_KEY_ENV)  # DILIGENT_CODEX_ENV_PASS 로도 넘기지 않는다


def auth_mode(env: Mapping[str, str] | None = None) -> str:
    """DiliGent 의 Codex 호출이 쓰는 인증 경로: 'api_key' 또는 'subscription'(모듈 설명)."""
    env = os.environ if env is None else env
    want = (env.get(AUTH_ENV) or "").strip().lower()
    if want in (SUBSCRIPTION, API_KEY):
        return want
    return API_KEY if (env.get(API_KEY_ENV) or "").strip() else SUBSCRIPTION


def api_home(env: Mapping[str, str] | None = None) -> Path:
    """API 키 경로의 CODEX_HOME: <DILIGENT_CODEX_CWD 또는 <DILIGENT_AGENT_CWD>/codex>/api_home(codex_backend 의 작업 폴더 상위와 같은 곳)."""
    env = os.environ if env is None else env
    root = (env.get("DILIGENT_CODEX_CWD") or "").strip()
    if not root:
        root = Path((env.get("DILIGENT_AGENT_CWD") or "").strip() or "data/agent_cwd") / "codex"
    return (Path(root) / API_HOME).resolve()


def auth_env(env: Mapping[str, str] | None = None) -> dict[str, str]:
    """인증 경로에 맞는 Codex 자식 프로세스 환경 변수. 구독이면 없음, API 키면 CODEX_HOME(전용 폴더, 없으면 만든다)과 CODEX_API_KEY."""
    env = os.environ if env is None else env
    if auth_mode(env) != API_KEY:
        return {}
    home = api_home(env)
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    out = {"CODEX_HOME": str(home)}
    key = (env.get(API_KEY_ENV) or "").strip()
    if key:  # 키 없이 api_key 를 강제했으면 넘기지 않는다: Codex 가 인증 없이 요청해 401 로 실패한다(구독으로 돌아가지 않는다)
        out["CODEX_API_KEY"] = key
    return out


def minimal_env(extra: dict[str, str] | None = None) -> dict:
    """Codex 에 넘길 최소 환경(허용 목록 + LC_* + DILIGENT_CODEX_ENV_PASS 에 적은 이름) + 인증 경로(auth_env) + extra."""
    passing = {x.strip() for x in (os.environ.get("DILIGENT_CODEX_ENV_PASS") or "").split(",") if x.strip()}
    passing.difference_update(AUTH_VARS)
    env = {k: v for k, v in os.environ.items() if k in ENV_KEEP or k.startswith("LC_") or k in passing}
    env.update(auth_env())
    env.update(extra or {})
    return env


def _env() -> dict:
    return minimal_env()


async def app_server_request(method: str, params=None, *, cli: str | None = None, timeout: float = DEFAULT_TIMEOUT_S):
    """app-server 를 잠깐 띄워 initialize 뒤 읽기 메서드 하나를 부르고 결과(result)를 돌려준다."""
    if method not in READ_ONLY_METHODS:
        raise ValueError(f"읽기 전용 메서드만 부를 수 있습니다: {READ_ONLY_METHODS}")
    proc = await asyncio.create_subprocess_exec(
        cli or codex_cli(), "app-server", stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, env=_env(), limit=16 * 1024 * 1024)

    def send(msg: dict) -> None:
        proc.stdin.write((json.dumps(msg) + "\n").encode("utf-8"))

    async def talk():
        send({"jsonrpc": "2.0", "id": 1, "method": "initialize",
              "params": {"clientInfo": {"name": "diligent", "version": "0.1.0"}}})
        await proc.stdin.drain()
        async for raw in proc.stdout:
            try:
                msg = json.loads(raw.decode("utf-8", "replace"))
            except ValueError:
                continue
            if msg.get("id") == 1:
                if msg.get("error"):
                    raise AppServerError(f"app-server 초기화 실패: {msg['error']}")
                send({"jsonrpc": "2.0", "method": "initialized"})
                send({"jsonrpc": "2.0", "id": 2, "method": method, "params": params})
                await proc.stdin.drain()
            elif msg.get("id") == 2:
                if msg.get("error"):
                    raise AppServerError(f"{method} 실패: {msg['error']}")
                return msg.get("result")
        raise AppServerError("app-server 가 답하지 않고 끝났습니다.")

    try:
        return await asyncio.wait_for(talk(), timeout)
    except asyncio.TimeoutError:
        raise AppServerError(f"app-server 가 {int(timeout)}초 안에 답하지 않았습니다.") from None
    finally:
        with contextlib.suppress(Exception):
            proc.stdin.close()
        with contextlib.suppress(ProcessLookupError):
            proc.terminate()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(proc.wait(), 5)
        if proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()


# ---------------------------------------------------------------- 요금제 한도 사용률
def _iso(ts) -> str | None:
    if not isinstance(ts, (int, float)):
        return None
    return datetime.fromtimestamp(ts, timezone.utc).replace(microsecond=0).isoformat()


def _window(w) -> dict | None:
    if not isinstance(w, dict) or not isinstance(w.get("usedPercent"), (int, float)):
        return None
    return {"used_percent": w["usedPercent"], "window_minutes": w.get("windowDurationMins"),
            "resets_at": _iso(w.get("resetsAt")), "resets_at_unix": w.get("resetsAt")}


def normalize_rate_limits(result: dict | None) -> dict | None:
    """account/rateLimits/read 결과 → {plan_type, limit_id, primary, secondary[, credits]}(창마다 used_percent, window_minutes, resets_at).

    primary 는 보통 5시간 창(300분), secondary 는 주간 창(10080분)이다. 창 길이는 응답에 적힌 값을 그대로 둔다."""
    rl = (result or {}).get("rateLimits") if isinstance(result, dict) else None
    if not isinstance(rl, dict):
        return None
    out = {"plan_type": rl.get("planType"), "limit_id": rl.get("limitId"),
           "primary": _window(rl.get("primary")), "secondary": _window(rl.get("secondary")),
           "read_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat()}
    if out["primary"] is None and out["secondary"] is None:
        return None
    credits = _credits(rl.get("credits"))
    if credits:
        out["credits"] = credits  # 요금제 창을 다 쓴 뒤에 쓰이는 크레딧(계정에 있을 때만 응답에 온다)
    return out


def _credits(raw) -> dict | None:
    """rateLimits.credits → {has, unlimited, balance}. balance 는 숫자로 읽히지 않으면 None."""
    if not isinstance(raw, dict):
        return None
    try:
        balance = float(raw.get("balance"))
    except (TypeError, ValueError):
        balance = None
    return {"has": bool(raw.get("hasCredits")), "unlimited": bool(raw.get("unlimited")), "balance": balance}


async def read_plan_usage(*, cli: str | None = None, timeout: float = DEFAULT_TIMEOUT_S) -> dict | None:
    """지금의 요금제 한도 사용률. 읽지 못하면 None(추정하지 않는다). API 키 경로에서는 묻지 않고 None(ChatGPT 구독의 값이다)."""
    if auth_mode() == API_KEY:
        return None
    try:
        return normalize_rate_limits(await app_server_request("account/rateLimits/read", None, cli=cli, timeout=timeout))
    except (AppServerError, OSError, ValueError):
        return None


def plan_delta(before: dict | None, after: dict | None) -> dict:
    """실행 앞뒤 사용률의 차이(%p). 창이 그사이 새로 시작됐으면(재설정 시각이 바뀜) 그 창의 차이는 None 과 사유를 남긴다."""
    out: dict = {}
    for key, label in (("primary", "5시간 창"), ("secondary", "주간 창")):
        b, a = (before or {}).get(key), (after or {}).get(key)
        if not b or not a:
            out[key] = {"used_percent_delta": None, "note": "사용률을 읽지 못함"}
        elif b.get("resets_at_unix") != a.get("resets_at_unix"):
            out[key] = {"used_percent_delta": None, "note": f"실행 중에 {label}이 새로 시작됨(차이를 잴 수 없음)"}
        else:
            out[key] = {"used_percent_delta": a["used_percent"] - b["used_percent"], "window_minutes": a.get("window_minutes"),
                        "note": "정수 % 단위라 1%p 미만은 0으로 나온다"}
    return out


# ---------------------------------------------------------------- 쓸 수 있는 모델
def normalize_models(result: dict | None) -> list[dict]:
    rows = (result or {}).get("data") if isinstance(result, dict) else None
    out = []
    for m in rows or []:
        if not isinstance(m, dict):
            continue
        efforts = [e.get("reasoningEffort") or e.get("effort") for e in m.get("supportedReasoningEfforts") or []
                   if isinstance(e, dict)]
        out.append({"model": m.get("model") or m.get("id"), "display_name": m.get("displayName"),
                    "default_effort": m.get("defaultReasoningEffort"), "efforts": [e for e in efforts if e],
                    "hidden": bool(m.get("hidden")), "is_default": bool(m.get("isDefault")),
                    "description": m.get("description")})
    return out


async def list_models(*, include_hidden: bool = False, cli: str | None = None,
                      timeout: float = DEFAULT_TIMEOUT_S) -> list[dict]:
    """이 로그인의 모델 목록(model/list). 실패하면 AppServerError."""
    result = await app_server_request("model/list", {"includeHidden": include_hidden, "limit": 100}, cli=cli, timeout=timeout)
    return normalize_models(result)
