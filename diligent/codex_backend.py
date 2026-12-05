"""모든 역할(가정 분해, 조사·판정, 반대 측, 최종 브리프)을 OpenAI GPT 로 돌리는 실행 계층: 서버에 로그인된 Codex CLI(`codex exec`).

llm.ClaudeCodeBackend 와 같은 모양이다: backend.session(agent, system, tools, emit, max_turns) 안에서 s.send(prompt, done, nudge).
에이전트·도구·하네스 코드는 바꾸지 않는다.

동작
- 세션마다 MCP 다리(mcp_bridge.McpBridge)를 이 프로세스 안에 열고(127.0.0.1 임의 포트, 실행마다 새 토큰), 그 역할의 도구
  (inv.specs(role))만 내보낸다. Codex 는 -c mcp_servers.diligent.url=... 로 그 주소에 붙는다. 도구는 이 프로세스의 조사 상태
  (근거 저장소·가정·신호·제출물)를 그대로 읽고 고친다.
- send() 한 번이 `codex exec --json` 한 번이다. Codex 는 한 턴 안에서 도구를 여러 번 부르고, 제출 도구가 반려하면 그 사유를 읽고
  고쳐 다시 부른다(Claude 경로와 같다). 턴이 제출 없이 끝나면 하네스가 준 재촉 문구로 다시 돈다(최대 max_nudges 번).
- 같은 세션의 다음 send()(조사 → 최종 브리프, 재촉)에는 앞선 대화(요청, 발화, 도구 호출과 결과)를 다시 붙여 보낸다. Codex 세션
  파일을 남기지 않으므로(--ephemeral) 이어 하기(exec resume)는 쓰지 않는다.
- JSONL 이벤트 → 실행 기록: agent_message → text, turn.completed → usage. 도구 호출·결과(tool_call, tool_result)는 MCP 다리가
  실제로 실행한 입력·결과로 남긴다. 실행 오류(turn.failed, error)는 CodexError 로 하네스에 넘기고(화면은 한국어 사유로 바꿔 보인다),
  멈추지 않는 경고(item error)와 끈 기능의 도구 항목은 사용량 기록에만 남긴다.
- 추론 요약(reasoning)은 요청하지 않는다(model_reasoning_summary="none"). 이 모델들의 요약은 "**Clarifying 13F count scope**" 같은
  영어 소제목뿐이라 담당자 화면에 보일 말이 아니다. 요약은 표시용 글이고, 이 경로는 요약을 앞선 대화(render_history)로 다시 보내지도
  않으므로 끄면 그 글만 생기지 않는다. 디버깅으로 DILIGENT_CODEX_REASONING_SUMMARY=auto 를 주면 kind="reasoning_summary" 로
  실행 기록에만 남는다(조사 과정 화면은 그리지 않는다).

Codex 실행 방식(설정은 실행 인자로만 바꾼다. ~/.codex 의 파일은 고치거나 복사하지 않는다. 구독 경로에서는 CODEX_HOME 을 넘기지
않고, API 키 경로(DILIGENT_OPENAI_API_KEY)에서만 DiliGent 전용 폴더를 CODEX_HOME 으로 준다: codex_appserver.auth_env)
- 빈 작업 폴더(--cd, 늘 같은 경로), 읽기 전용 샌드박스(--sandbox read-only), 세션 파일 남기지 않음(--ephemeral), 사용자 설정
  파일과 실행 규칙 파일을 읽지 않음(--ignore-user-config, --ignore-rules: 다른 프로젝트의 MCP 서버·플러그인이 섞이지 않는다).
- 프롬프트 캐시: 요청의 앞부분이 실행마다 같도록 실행 환경 안내(environment_context)를 끄고(include_environment_context=false),
  지시문이 따로 있는 요청(agents.Prompt)은 지시문을 맨 앞에, 실행 자료를 뒤에 보낸다(compose).
- 셸·플러그인·앱·브라우저·이미지·훅·다중 에이전트 등 Codex 자체 도구 기능은 끈다(--disable ...), 웹 검색도 끈다.
- 지시문: 역할 지시문(SYSTEMS[...][역할])을 developer_instructions 로 넣는다. Codex 자체의 기본 지시문은 그 앞에 남는다
  (ChatGPT 로그인으로는 바꿀 수 없다).
- 사용량: Codex 가 알려 주는 토큰 수만 남긴다. 요청별 금액은 없다(구독 로그인 cost_basis: 'subscription', API 키
  cost_basis: 'api_key', 금액 None). API 정가 환산 추정은 실행 단위로 backends.usage_section 이 pricing.py 로 붙인다.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import signal
import tempfile
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import codex_appserver
from .mcp_bridge import SERVER_NAME, McpBridge
from .tools import ToolSpec

BACKEND = "codex-cli"
# 기본 모델(추론 노력 medium). 2026-11-11 모델 8종 비교(docs/eval/eval_models.json)에서 두 점검(운용사·펀드) 모두 권고가 Claude 와
# 같은 모델 가운데 가장 빠르고 API 정가 환산이 가장 낮았다. CLI 자체의 기본 모델(gpt-6.1-sol)과 다르다. DILIGENT_CODEX_MODEL 로 바꾼다
DEFAULT_MODEL = "gpt-6.1-terra"
DEFAULT_EFFORT = "medium"
DEFAULT_TIMEOUT_S = 1800
ROLES = ("decomposer", "investigator", "redteam")
# 실행 시 끄는 Codex 기능(0.160 의 codex features list 에 있는 이름): 명령 실행, 앱·플러그인(MCP 커넥터), 다중 에이전트,
# 브라우저·컴퓨터 사용, 이미지, 훅, 도구·스킬 추천, 대기·목표 도구 등. code_mode_host 는 끄지 않는다(이 모델들은 도구 방식이
# code_mode_only 라 끄면 도구 호출 자체가 막힐 수 있다고 CLI 가 경고한다).
# shell_snapshot: 셸 명령을 쓰지 않는데도 Codex 가 실행 환경 전체를 ~/.codex/shell_snapshots/*.sh 에 적는다(2026-11-11 확인).
DISABLED_FEATURES = ("shell_tool", "unified_exec", "shell_snapshot", "apps", "plugins", "multi_agent", "browser_use",
                     "browser_use_external", "computer_use", "image_generation", "view_image", "hooks", "tool_suggest",
                     "skill_search", "skill_mcp_dependency_install", "sleep_tool", "goals", "in_app_browser",
                     "workspace_dependencies", "realtime_conversation")
CONFIG = (
    ("web_search", '"disabled"'),
    ("include_permissions_instructions", "false"),  # 샌드박스·승인 안내문(코딩 작업용)을 빼 입력을 줄인다
    ("include_apps_instructions", "false"),
    ("include_collaboration_mode_instructions", "false"),
    # 실행 환경 안내(<environment_context>: 작업 폴더 경로·셸·날짜 등)를 빼 developer 지시문 바로 뒤에 요청 글이 오게 한다. 이 안내는
    # 셸·파일을 쓰지 않는 이 에이전트에 쓸모가 없고, 실행마다 바뀌는 값이 들어가면 그 뒤의 글이 프롬프트 캐시에서 빠진다.
    # 되살리려면 DILIGENT_CODEX_ENV_CONTEXT=1.
    ("include_environment_context", "false"),
    ("tool_output_token_limit", "40000"),  # 기본(모델 정보: 1만 토큰)보다 크게: 큰 도구 결과가 잘려 숫자를 놓치지 않게
)
OUTSIDE_ITEMS = ("command_execution", "file_change", "web_search")  # 끈 기능이라 나오면 안 되는 Codex 자체 도구
# 추론 요약: Codex CLI 0.167 이 받는 값(auto | concise | detailed | none). 기본은 요청하지 않음(none, 모듈 설명 참고)
REASONING_SUMMARIES = ("auto", "concise", "detailed", "none")
DEFAULT_REASONING_SUMMARY = "none"
REASONING_EVENT = "reasoning_summary"  # 요약을 켰을 때의 실행 기록 이름(화면이 그리지 않는 기록. 'thinking' 은 화면이 그린다)
REPLAY_RESULT_CHARS = 20_000  # 앞선 대화를 다시 붙일 때 도구 결과 하나의 최대 글자 수
EMPTY_DIR = "empty"  # 모든 codex exec 가 함께 쓰는 빈 작업 폴더(작업 폴더 상위 아래). 읽기 전용 샌드박스라 아무것도 쓰이지 않는다
# 지시문을 맨 앞에 둔 요청(agents.Prompt)에 앞선 대화를 붙일 때, 맨 끝에서 지시문이 어디 있는지 다시 알린다
LEAD_REMINDER = "이번 요청의 지침은 이 글 맨 앞의 [이번 요청의 지침]에 있다. 앞선 대화를 이어서 그 지침대로 처리한다."
Emit = Callable[..., None]


class CodexError(RuntimeError):
    """Codex 실행 자체가 실패함(로그인·모델·요금제 한도·네트워크·시간 초과 등). 제출물 반려와는 다르다."""


# ---------------------------------------------------------------- 설정 값
def _env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def parse_spec(spec: str | None) -> tuple[bool, str | None]:
    """역할별 모델 값 → (Codex 인가, OpenAI 모델 이름).

    'codex' → (True, None: CLI 기본 모델), 'codex:gpt-6.1-sol' → (True, 'gpt-6.1-sol'), 'gpt-6-astra' → (True, 'gpt-6-astra'),
    'claude-…' 등 그 밖 → (False, None)."""
    s = (spec or "").strip()
    if s == "codex":
        return True, None
    if s.startswith("codex:"):
        return True, s[len("codex:"):].strip() or None
    if s.lower().startswith("gpt-"):
        return True, s
    return False, None


def is_codex(spec: str | None) -> bool:
    return parse_spec(spec)[0]


def strip_codex_prefix(spec: str) -> str:
    """'codex:gpt-6-astra' → 'gpt-6-astra', 'codex' → ''(반대 측만 Codex 로 돌리던 표기와 호환)."""
    s = spec.strip()
    if s == "codex":
        return ""
    return s[len("codex:"):].strip() if s.startswith("codex:") else s


def is_claude_model(spec: str | None) -> bool:
    return (spec or "").strip().lower().startswith("claude")


def default_model() -> str:
    for name in ("DILIGENT_CODEX_MODEL", "DILIGENT_MODEL"):
        v = strip_codex_prefix(_env(name))
        if v and not is_claude_model(v):
            return v
    return DEFAULT_MODEL


def toml_string(s: str) -> str:
    """-c key=value 의 값으로 넣는 TOML 기본 문자열(JSON 문자열 이스케이프와 호환)."""
    return json.dumps(s, ensure_ascii=False).replace("\x7f", "\\u007f")


def developer_text(agent: str, system: str) -> str:
    """역할 지시문 앞에 붙이는 실행 환경 안내(Codex 의 기본 지시문은 코딩 작업을 전제로 한다). 안내는 역할 이름까지 모든 역할에
    같은 글이다(역할 이름은 안내 끝에 둔다: 요청의 앞부분이 역할끼리도 같게)."""
    return (f"[실행 환경] 너는 DiliGent(위탁운용사 정기 점검)의 에이전트다. 코딩 작업이 아니다. 셸 명령·파일 열기·파일 편집·"
            f"웹 검색을 하지 않는다. 자료 조회와 제출은 '{SERVER_NAME}' MCP 서버의 도구로만 한다. 작업 폴더는 비어 있다. 아래 지시문에 "
            "나오는 도구 이름(예: submit_assessment)은 그 MCP 도구의 이름이다. 요청이 첫 발화를 정해 두었으면 도구를 부르기 전에 일반 "
            f"메시지로 쓰고, 정해 두지 않았으면 따로 계획을 말하지 않는다. 이 세션의 역할: {agent}.\n\n" + system.strip() + "\n")


def request_parts(prompt) -> tuple[str, str]:
    """요청 글 → (실행마다 같은 지시문, 실행 자료). agents.Prompt 가 아니면(재촉 문구 등) ("", 글)."""
    lead, body = getattr(prompt, "lead", ""), getattr(prompt, "body", None)
    return (lead, body) if lead and isinstance(body, str) else ("", str(prompt))


@contextlib.contextmanager
def exec_dir(workroot: Path):
    """codex exec 의 작업 폴더. 늘 같은 빈 폴더(workroot/empty)를 쓴다: 실행마다 경로가 바뀌면 Codex 가 요청에 넣는 실행 환경
    안내가 달라진다(안내를 켠 경우). 누가 그 폴더에 무언가를 남겼으면 예전처럼 실행마다 새 빈 임시 폴더를 쓴다."""
    fixed = workroot / EMPTY_DIR
    try:
        fixed.mkdir(parents=True, exist_ok=True)
        empty = not any(fixed.iterdir())
    except OSError:
        empty = False
    if empty:
        yield fixed
        return
    with tempfile.TemporaryDirectory(prefix="diligent-codex-", dir=workroot) as tmp:
        yield Path(tmp)


def reasoning_summary_value(value: str | None) -> str:
    """추론 요약 설정 값 → Codex 가 받는 값. 비었거나 끔(off, 0, false)이거나 모르는 값이면 'none'(요청하지 않음)."""
    v = (value or "").strip().lower()
    return v if v in REASONING_SUMMARIES else DEFAULT_REASONING_SUMMARY


def codex_argv(cli: str, workdir: Path, *, model: str | None, effort: str, developer: str, mcp_args=(),
               reasoning_summary: str | None = DEFAULT_REASONING_SUMMARY, output_schema: Path | None = None,
               last_message: Path | None = None) -> list[str]:
    """모든 Codex 호출이 쓰는 실행 인자(도구를 쓰는 세션과 도구 없는 반대 측(codex.py)이 같은 것을 쓴다).

    mcp_args: MCP 다리 설정(-c mcp_servers.diligent.…). output_schema/last_message: 최종 답을 정해진 JSON 으로 받을 때
    (--output-schema, --output-last-message. 도구 없는 반대 측). reasoning_summary 는 늘 명시한다: 빼면 CLI 가 모델 기본값(auto)으로
    영어 추론 요약을 만든다."""
    argv = [cli, "exec", "--json", "--ephemeral", "--skip-git-repo-check", "--ignore-user-config", "--ignore-rules",
            "--sandbox", "read-only", "--cd", str(workdir), "--color", "never"]
    if model:
        argv += ["--model", model]
    argv += ["-c", f"model_reasoning_effort={toml_string(effort)}"]
    argv += ["-c", f"model_reasoning_summary={toml_string(reasoning_summary_value(reasoning_summary))}"]
    keep_env = _env("DILIGENT_CODEX_ENV_CONTEXT") in ("1", "true", "on")
    for key, value in CONFIG:
        if key == "include_environment_context" and keep_env:
            continue
        argv += ["-c", f"{key}={value}"]
    if codex_appserver.auth_mode() == codex_appserver.API_KEY:
        argv += ["-c", 'forced_login_method="api"']  # API 키 경로: 전용 폴더에 ChatGPT 로그인이 생겨도 쓰지 않는다
    argv += ["-c", f"developer_instructions={toml_string(developer)}"]
    for feature in DISABLED_FEATURES:
        argv += ["--disable", feature]
    if output_schema is not None:
        argv += ["--output-schema", str(output_schema)]
    if last_message is not None:
        argv += ["--output-last-message", str(last_message)]
    return argv + list(mcp_args) + ["-"]  # '-': 프롬프트는 표준 입력으로


_PATH_LABELS = {"--cd": "<빈 작업 폴더>", "--output-schema": "<출력 양식>", "--output-last-message": "<최종 답>"}


def shown_argv(argv: list[str]) -> list[str]:
    """기록용 실행 인자: 지시문과 임시 경로·포트는 줄여 적는다(토큰 값은 인자에 없다)."""
    out = []
    for i, a in enumerate(argv):
        prev = argv[i - 1] if i else ""
        if a.startswith("developer_instructions="):
            out.append("developer_instructions=<역할 지시문>")
        elif ".url=" in a and "127.0.0.1" in a:
            out.append(a.split("=", 1)[0] + '="http://127.0.0.1:<임의 포트>/mcp"')
        elif prev in _PATH_LABELS:
            out.append(_PATH_LABELS[prev])
        elif a.startswith(tempfile.gettempdir()) or "/diligent-codex-" in a:
            out.append("<임시 경로>")
        else:
            out.append(a)
    return out


def child_env(extra: dict[str, str] | None = None) -> dict:
    """Codex 자식 프로세스의 환경: 허용 목록만(DiliGent 의 비밀 값은 넘기지 않는다) + 인증 경로(API 키 경로에서만 CODEX_HOME 과
    CODEX_API_KEY, codex_appserver.auth_env) + extra(MCP 토큰)."""
    return codex_appserver.minimal_env(extra)


def cost_basis() -> str:
    """사용량 기록의 cost_basis: 구독 로그인 'subscription', API 키 'api_key'(둘 다 요청별 금액은 없다)."""
    return "api_key" if codex_appserver.auth_mode() == codex_appserver.API_KEY else "subscription"


# ---------------------------------------------------------------- codex exec 한 번
@dataclass
class CodexRun:
    events: list[dict] = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    thread_id: str | None = None
    messages: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    outside: list[str] = field(default_factory=list)  # 끈 기능인데 나온 Codex 자체 도구 항목
    tool_items: int = 0  # Codex 가 기록한 MCP 도구 호출 수(다리가 받은 호출 수와 견준다)
    tool_item_errors: list[str] = field(default_factory=list)
    error: str | None = None
    returncode: int | None = None
    stderr: str = ""
    duration_ms: int = 0
    timed_out: bool = False


def _error_message(raw) -> str:
    """Codex 오류 이벤트의 메시지(API 오류 JSON 이면 그 안의 message)."""
    text = raw.get("message") if isinstance(raw, dict) else raw
    text = str(text or "")
    with contextlib.suppress(ValueError, AttributeError):
        inner = json.loads(text)
        text = (inner.get("error") or {}).get("message") or text
    return text[:500]


def explain_failure(text: str) -> str:
    """Codex 실패 사유를 화면에 보여 줄 문장으로(요금제 한도·로그인·모델 이름 오류는 따로 알린다). API 키 경로의 문장은 따로 쓴다."""
    low = text.lower()
    api = codex_appserver.auth_mode() == codex_appserver.API_KEY
    if "invalid_api_key" in low or "incorrect api key" in low:
        return (f"OpenAI API 키가 올바르지 않습니다(401). 서버 .env 의 DILIGENT_OPENAI_API_KEY 를 확인하세요"
                f"(scripts/openai_key_switch.py check). ({text[:200]})")
    if api and ("quota" in low or "billing" in low):
        return f"OpenAI API 사용 한도(예산·크레딧)에 걸렸습니다. OpenAI 대시보드의 한도와 결제를 확인하세요({text[:200]})."
    if "usage limit" in low or "rate limit" in low or "too many requests" in low:
        if api:
            return f"OpenAI API 의 요청 한도에 걸렸습니다. 잠시 뒤 다시 실행하세요({text[:200]})."
        return f"ChatGPT 요금제의 Codex 사용 한도에 걸렸습니다. 한도가 다시 열린 뒤 실행하세요({text[:200]})."
    if "login" in low or "unauthorized" in low or "401" in low or "auth" in low:
        if api:
            return f"OpenAI API 키 인증(401)에 실패했습니다. 서버 .env 의 DILIGENT_OPENAI_API_KEY 를 확인하세요. ({text[:200]})"
        return f"Codex CLI 로그인이 필요하거나 만료됐습니다(서버에서 codex login). ({text[:200]})"
    if "model" in low and ("not found" in low or "not supported" in low or "does not exist" in low or "unknown" in low):
        return f"이 로그인으로 쓸 수 없는 모델입니다. DILIGENT_CODEX_MODEL 을 확인하세요({text[:200]})."
    return text[:500]


async def run_codex(argv: list[str], prompt: str, *, cwd: Path, env: dict, timeout: float,
                    on_event: Callable[[dict], None]) -> CodexRun:
    """codex exec 를 한 번 돌린다. 프롬프트는 표준 입력으로, 표준 출력의 JSONL 이벤트는 받는 대로 on_event 에 넘긴다.

    시간 안에 끝나지 않거나 바깥에서 취소되면 Codex 와 그 하위 프로세스를 모두 끝낸다."""
    t0 = time.monotonic()
    proc = await asyncio.create_subprocess_exec(*argv, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.PIPE, cwd=str(cwd), env=env,
                                                limit=64 * 1024 * 1024, start_new_session=True)
    run = CodexRun()

    async def feed():
        try:
            proc.stdin.write(prompt.encode("utf-8"))
            await proc.stdin.drain()
            proc.stdin.close()
        except (BrokenPipeError, ConnectionResetError):  # 입력을 읽기 전에 끝난 경우: 종료 코드와 오류 출력으로 판단한다
            pass

    async def read_out():
        async for raw in proc.stdout:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("{"):
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            run.events.append(ev)
            on_event(ev)

    async def read_err():
        data = await proc.stderr.read()
        run.stderr = data.decode("utf-8", "replace")[-8000:]

    def kill():  # Codex 와 그 하위 프로세스(같은 세션)를 함께 끝낸다. 프로세스 그룹을 못 찾으면 Codex 만
        pid = getattr(proc, "pid", None)
        if isinstance(pid, int) and pid > 0:
            try:
                os.killpg(pid, signal.SIGKILL)
                return
            except (ProcessLookupError, PermissionError, OSError):
                pass
        with contextlib.suppress(ProcessLookupError):
            proc.kill()

    try:
        await asyncio.wait_for(asyncio.gather(feed(), read_out(), read_err()), timeout)
        run.returncode = await asyncio.wait_for(proc.wait(), 30)
    except asyncio.TimeoutError:
        kill()
        await proc.wait()
        run.timed_out, run.returncode = True, proc.returncode
    except BaseException:  # 취소(서버 종료 등): 고아 프로세스를 남기지 않는다
        kill()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(proc.wait(), 5)
        raise
    run.duration_ms = int((time.monotonic() - t0) * 1000)
    return run


# ---------------------------------------------------------------- 앞선 대화 다시 붙이기
def _clip(text: str, n: int) -> str:
    return text if len(text) <= n else text[:n] + f" …(이하 {len(text) - n}자 생략. 같은 도구를 같은 입력으로 다시 부르면 전체를 받는다)"


def render_history(entries: list[dict]) -> str:
    """같은 세션에서 앞서 주고받은 내용(요청, 발화, 도구 호출과 결과·반려)을 다음 요청 앞에 붙일 글로."""
    lines = ["[이 세션의 앞선 대화] 같은 세션에서 앞서 주고받은 내용이다(도구 결과 포함). 이 내용을 이어서 아래 [이번 요청]을 "
             "처리한다. 앞선 도구 결과에 있는 근거 ID와 수치는 그대로 쓸 수 있다. 앞서 이미 한 발화(조사 계획·검증 계획)는 되풀이하지 "
             "않는다. 계획을 바꿀 때만 '계획 변경:'으로 말한다."]
    n = 0
    for e in entries:
        if e["role"] == "user":
            n += 1
            lines += ["", f"### 요청 {n}", e["text"].strip(), "", f"### 요청 {n}에 대한 진행(순서대로)"]
        elif e["role"] == "assistant":
            lines.append(f"- 발화: {e['text'].strip()}")
        elif e["role"] == "tool":
            inp = json.dumps(e.get("input"), ensure_ascii=False, default=str)
            if e.get("ok"):
                out = json.dumps(e.get("output"), ensure_ascii=False, default=str)
                lines.append(f"- 도구 {e['tool']} 호출 {_clip(inp, 6000)}\n  결과 {_clip(out, REPLAY_RESULT_CHARS)}")
            else:
                lines.append(f"- 도구 {e['tool']} 호출 {_clip(inp, 6000)}\n  반려 {e.get('error')}")
    return "\n".join(lines)


# ---------------------------------------------------------------- 세션
class CodexAgentSession:
    """llm.AgentSession 과 같은 모양(send, usage). 세션 하나 = MCP 다리 하나, send 한 번 = codex exec 한 번(+ 재촉)."""

    def __init__(self, *, agent: str, system: str, tools: list[ToolSpec], emit: Emit, model: str, effort: str,
                 cli: str, workroot: Path, timeout: float, max_calls: int | None = None,
                 reasoning_summary: str | None = None):
        self.agent, self.emit, self.model, self.effort = agent, emit, model, effort
        self.cli, self.workroot, self.timeout = cli, workroot, timeout
        self.reasoning_summary = reasoning_summary
        self.developer = developer_text(agent, system)
        self.bridge = McpBridge(tools, agent=agent, emit=emit, max_calls=max_calls)
        self.bridge.on_call = self._on_call
        self.backend = BACKEND
        self.usage: list[dict] = []
        self.history: list[dict] = []  # {role: user|assistant|tool, ...}
        self.argv_shown: list[str] = []
        self._run: CodexRun | None = None

    # ------------------------------------------------------------ 하네스가 부르는 것
    async def send(self, prompt: str, *, done: Callable[[], bool] | None = None, nudge: str = "", max_nudges: int = 2):
        await self._exec(prompt)
        n = 0
        while done is not None and not done() and n < max_nudges:
            n += 1
            self.emit(self.agent, "nudge", text=nudge)
            await self._exec(nudge)

    # ------------------------------------------------------------ 내부
    def compose(self, prompt) -> str:
        """표준 입력으로 보낼 글. 지시문이 따로 있는 요청(agents.Prompt)은 지시문을 맨 앞에 둔다: 도구 정의 → developer 지시문 →
        이 지시문까지가 실행·운용사가 달라도 같은 글이 되어 프롬프트 캐시에 남는다. 실행 자료와 앞선 대화는 그 뒤에 온다."""
        lead, body = request_parts(prompt)
        if not self.history:
            return (f"{lead}\n\n{body.strip()}" if lead else body.strip()) + "\n"
        if lead:
            return (f"[이번 요청의 지침]\n{lead}\n\n{render_history(self.history)}\n\n[이번 요청]\n{body.strip()}\n\n"
                    f"{LEAD_REMINDER}\n")
        return render_history(self.history) + "\n\n[이번 요청]\n" + body.strip() + "\n"

    async def _exec(self, prompt) -> CodexRun:
        stdin_text = self.compose(prompt)
        lead, body = request_parts(prompt)
        self.history.append({"role": "user", "text": f"{lead}\n\n{body.strip()}" if lead else str(prompt)})
        self.workroot.mkdir(parents=True, exist_ok=True)
        calls_before = len(self.bridge.calls)
        with exec_dir(self.workroot) as work:  # 비어 있는 작업 폴더(늘 같은 경로)
            argv = codex_argv(self.cli, work, model=self.model, effort=self.effort, developer=self.developer,
                              mcp_args=self.bridge.codex_config(), reasoning_summary=self.reasoning_summary)
            self.argv_shown = shown_argv(argv)
            self._run = CodexRun()
            run = await run_codex(argv, stdin_text, cwd=work, env=child_env(self.bridge.child_env()), timeout=self.timeout,
                                  on_event=self._on_event)
            run.messages, run.warnings, run.outside = self._run.messages, self._run.warnings, self._run.outside
            run.tool_items, run.tool_item_errors = self._run.tool_items, self._run.tool_item_errors
        self._collect(run)
        calls = self.bridge.calls[calls_before:]
        self._record_usage(run, calls)
        failed = next((e for e in run.events if e.get("type") == "turn.failed"), None)
        if run.timed_out:
            raise CodexError(f"Codex 응답이 {int(self.timeout)}초 안에 끝나지 않았습니다.")
        if failed is not None or run.returncode not in (0, None):
            why = (_error_message(failed.get("error")) if failed else "") or next(
                (_error_message(e) for e in reversed(run.events) if e.get("type") == "error"), "") or run.stderr.strip()[-500:]
            raise CodexError(f"Codex 실행 실패(종료 코드 {run.returncode}): {explain_failure(why or '사유 없음')}")
        return run

    def _on_call(self, record: dict) -> None:
        """MCP 다리가 도구 하나를 끝낼 때마다: 앞선 대화(다시 붙일 글)에 남긴다."""
        self.history.append({"role": "tool", **record})

    def _on_event(self, ev: dict) -> None:
        run = self._run
        kind = ev.get("type")
        item = ev.get("item") or {}
        itype = item.get("type")
        if kind == "item.completed":
            if itype == "agent_message":
                text = str(item.get("text") or "").strip()
                if text:
                    run.messages.append(text)
                    self.history.append({"role": "assistant", "text": text})
                    self.emit(self.agent, "text", text=text)
            elif itype == "reasoning":  # 요약을 켰을 때만 온다(기본은 요청하지 않음). 영어 소제목이라 화면에는 보이지 않는 기록으로
                text = str(item.get("text") or "").strip()
                if text:
                    self.emit(self.agent, REASONING_EVENT, text=text)
            elif itype == "mcp_tool_call":
                run.tool_items += 1
                if item.get("error"):
                    run.tool_item_errors.append(_error_message(item.get("error")))
            elif itype in OUTSIDE_ITEMS:
                run.outside.append(itype)
                self.emit(self.agent, "notice", text=f"Codex 자체 도구 사용이 감지됨({itype}). 이 실행에서는 꺼 둔 기능이다.")
            elif itype == "error":  # 실행을 멈추지 않는 경고(예: 모델 정보 없음)
                run.warnings.append(str(item.get("message") or "")[:300])

    @staticmethod
    def _collect(run: CodexRun) -> None:
        for ev in run.events:
            kind = ev.get("type")
            if kind == "thread.started":
                run.thread_id = ev.get("thread_id")
            elif kind == "turn.completed":
                run.usage = ev.get("usage") or {}
            elif kind in ("turn.failed", "error") and run.error is None:
                run.error = _error_message(ev.get("error") if kind == "turn.failed" else ev)

    def _record_usage(self, run: CodexRun, calls: list[dict]) -> None:
        u = run.usage
        rec = {
            "turns": 1, "duration_ms": run.duration_ms, "model": self.model, "models_reported": None,
            "backend": self.backend, "reasoning_effort": self.effort,
            # 요청별 금액이 없다(0달러로 세지 않는다. API 키 실행의 정가 환산은 실행 단위 api_estimate). 입력 토큰에는 캐시분이 들어
            # 있다(OpenAI 기준).
            "cost_usd_list_price": None, "session_cost_usd_list_price": None, "cost_basis": cost_basis(),
            "input_tokens": u.get("input_tokens"), "output_tokens": u.get("output_tokens"),
            "cached_input_tokens": u.get("cached_input_tokens"), "cache_write_input_tokens": u.get("cache_write_input_tokens"),
            "reasoning_output_tokens": u.get("reasoning_output_tokens"),
            "is_error": bool(run.timed_out or run.returncode not in (0, None) or run.error),
            "terminal_reason": "timeout" if run.timed_out else ("completed" if u else "failed"),
            "thread_id": run.thread_id, "tool_calls": len(calls), "tool_rejections": sum(1 for c in calls if not c["ok"]),
            "codex_tool_items": run.tool_items, "warnings": run.warnings[:5], "outside_items": run.outside,
        }
        self.usage.append(rec)
        self.emit(self.agent, "usage", **rec)


# ---------------------------------------------------------------- 실행 계층
AUTH_TEXT = {  # 실행 결과의 backend_detail.auth(비밀 값·경로 없음)
    codex_appserver.SUBSCRIPTION: "서버에 로그인된 Codex CLI(ChatGPT 계정). 인증 파일은 CLI 가 읽는다",
    codex_appserver.API_KEY: "OpenAI API 키(DILIGENT_OPENAI_API_KEY). Codex 는 DiliGent 전용 폴더를 CODEX_HOME 으로 써서 구독 "
                             "로그인(~/.codex)을 읽지 않는다",
}


class CodexBackend:
    """역할 세션을 Codex(OpenAI GPT)로 연다. 모델: DILIGENT_MODEL_<역할> > DILIGENT_CODEX_MODEL > DILIGENT_MODEL(claude-* 가
    아니면) > DEFAULT_MODEL. 추론 노력: DILIGENT_CODEX_EFFORT_<역할> > DILIGENT_CODEX_EFFORT > DEFAULT_EFFORT."""

    name = "codex-cli (OpenAI GPT, MCP 도구)"

    def __init__(self, model: str | None = None, *, effort: str | None = None, cli: str | None = None,
                 workdir: str | Path | None = None, timeout: float | None = None, reasoning_summary: str | None = None):
        self.model = strip_codex_prefix(model) if model else default_model()
        self.effort = effort or _env("DILIGENT_CODEX_EFFORT") or DEFAULT_EFFORT
        self.cli = cli or _env("DILIGENT_CODEX_CLI") or shutil.which("codex") or "codex"
        root = workdir or _env("DILIGENT_CODEX_CWD") or Path(_env("DILIGENT_AGENT_CWD") or "data/agent_cwd") / "codex"
        self.workroot = Path(root).resolve()
        self.timeout = float(timeout or _env("DILIGENT_CODEX_TIMEOUT") or DEFAULT_TIMEOUT_S)
        # 추론 요약: 기본은 요청하지 않음('none'). DILIGENT_CODEX_REASONING_SUMMARY=auto|concise|detailed 로 켠다(실행 기록에만 남음)
        self.reasoning_summary = reasoning_summary_value(
            reasoning_summary if reasoning_summary is not None else _env("DILIGENT_CODEX_REASONING_SUMMARY"))

    def model_for(self, agent: str) -> str:
        v = strip_codex_prefix(_env(f"DILIGENT_MODEL_{agent.upper()}"))
        return v if v and not is_claude_model(v) else self.model

    def effort_for(self, agent: str) -> str:
        return _env(f"DILIGENT_CODEX_EFFORT_{agent.upper()}") or self.effort

    def describe(self) -> dict:
        """실행 결과·측정 파일에 남기는 설정(비밀 값 없음)."""
        argv = codex_argv("codex", Path("<빈 작업 폴더>"), model=self.model, effort=self.effort, developer="",
                          mcp_args=["-c", f'mcp_servers.{SERVER_NAME}.url="http://127.0.0.1:<임의 포트>/mcp"'],
                          reasoning_summary=self.reasoning_summary)
        return {"backend": BACKEND, "model": self.model, "reasoning_effort": self.effort,
                "roles": {r: {"model": self.model_for(r), "reasoning_effort": self.effort_for(r)} for r in ROLES},
                "argv": shown_argv(argv), "auth": AUTH_TEXT[codex_appserver.auth_mode()]}

    async def plan_usage(self) -> dict | None:
        """지금의 요금제 한도 사용률(5시간 창·주간 창). 실행 앞뒤에 불러 차이를 잰다. 읽지 못하면 None(보통 1초, 최대 10초).
        API 키 경로에서는 늘 None(구독 요금제의 값이라 묻지 않는다)."""
        return await codex_appserver.read_plan_usage(cli=self.cli, timeout=10)

    @asynccontextmanager
    async def session(self, *, agent: str, system: str, tools: list[ToolSpec], emit: Emit, max_turns: int = 40):
        s = CodexAgentSession(agent=agent, system=system, tools=tools, emit=emit, model=self.model_for(agent),
                              effort=self.effort_for(agent), cli=self.cli, workroot=self.workroot, timeout=self.timeout,
                              max_calls=max_turns, reasoning_summary=self.reasoning_summary)
        await s.bridge.start()
        try:
            yield s
        finally:
            await s.bridge.stop()
            emit(agent, "session_end", calls=len(s.usage), model=s.model, backend=BACKEND, reasoning_effort=s.effort)


# ---------------------------------------------------------------- 실행 한 번의 사용량 요약
TOKEN_KEYS = ("input_tokens", "cached_input_tokens", "cache_write_input_tokens", "output_tokens", "reasoning_output_tokens")
_UNREAD = object()


def run_usage(events: list[dict], before=_UNREAD, after=_UNREAD) -> dict:
    """실행 기록의 usage 이벤트 합계(역할별·전체 토큰)와 요금제 한도 사용률(앞뒤, 차이). 금액은 넣지 않는다.

    before/after 를 넘기면(읽지 못해 None 이어도) plan 구획을 넣는다. 둘 다 넘기지 않으면 토큰 합계만.
    결과 예: {"tokens": {...}, "by_agent": {...}, "plan": {"before": ..., "after": ..., "delta": ...}, "cost_basis": ...}"""
    usage = [e for e in events if e.get("kind") == "usage"]
    total = {k: 0 for k in TOKEN_KEYS}
    seen = {k: False for k in TOKEN_KEYS}
    by_agent: dict[str, dict] = {}
    for u in usage:
        row = by_agent.setdefault(u.get("agent") or "?", {k: 0 for k in TOKEN_KEYS} | {"requests": 0, "duration_ms": 0})
        row["requests"] += 1
        row["duration_ms"] += int(u.get("duration_ms") or 0)
        for k in TOKEN_KEYS:
            v = u.get(k)
            if k == "cached_input_tokens" and v is None:
                v = u.get("cache_read_input_tokens")  # Claude 기록의 이름
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                total[k] += v
                row[k] += v
                seen[k] = True
    bases = sorted({str(u.get("cost_basis")) for u in usage if u.get("cost_basis")})
    out = {"tokens": {k: (total[k] if seen[k] else None) for k in TOKEN_KEYS}, "by_agent": by_agent,
           "requests": len(usage), "cost_basis": bases[0] if len(bases) == 1 else (bases or None)}
    if before is not _UNREAD or after is not _UNREAD:
        before = None if before is _UNREAD else before
        after = None if after is _UNREAD else after
        out["plan"] = {"before": before, "after": after, "delta": codex_appserver.plan_delta(before, after),
                       "note": "계정 전체 사용률이다. 같은 시간에 다른 Codex 작업이 돌았다면 그 사용량도 섞인다."}
    return out
