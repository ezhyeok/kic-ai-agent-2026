"""반대 측(레드팀)을 다른 회사 모델(OpenAI GPT)로 돌리는 실행 계층: 서버에 로그인된 Codex CLI 를 `codex exec` 로 부른다.

역할별 모델을 DILIGENT_MODEL_REDTEAM=codex 또는 codex:<모델>(예: codex:gpt-6.1-sol)로 정하면 반대 측 세션만 이 계층으로 연다.
다른 역할은 그대로 Claude 다. 조사 에이전트와 반대 측이 같은 모델이면 오류가 같은 방향으로 겹칠 수 있다는 지적에 답하려고,
반대 측만 다른 회사 모델로 바꿔 잰다.

Claude 반대 측과 같은 것
- 지시문: 같은 반대 측 지시문(SYSTEMS[...]['redteam'])을 Codex 의 developer 지시로 넣는다.
- 프롬프트: 같은 반대 측 프롬프트(prompt_redteam). 주장(판정 사유는 빼고)과 인용된 근거의 데이터 전체가 이미 들어 있다.
- 제출 양식과 검증: submit_verdicts 스키마를 출력 양식(--output-schema)으로 주고, 받은 JSON 을 같은 submit_verdicts 검증 함수에
  넣는다. 반려되면 사유를 붙여 두 번까지 다시 묻는다(하네스의 재촉 횟수와 같다).
다른 것
- 도구를 부르지 않는다. Claude 반대 측은 조회 도구(분기 비교, Form ADV, 브로셔 등)와 참고 자료 읽기(consult_playbook)를 쓸 수
  있다. 여기서는 인용된 근거가 프롬프트에 이미 들어 있고, 참고 자료(플레이북)는 전부 프롬프트에 붙인다. 인용되지 않은 공시를 새로
  조회할 수는 없다.
- Codex 자체의 기본 지시문이 우리 지시문 앞에 들어간다(ChatGPT 로그인으로는 바꿀 수 없다).

Codex 실행 방식(설정은 실행 인자로만 바꾼다)
- 빈 임시 작업 폴더(-C), 읽기 전용 샌드박스(--sandbox read-only), 셸·플러그인·브라우저 등 도구 기능 끔(--disable), 웹 검색 끔.
- 사용자 설정 파일(~/.codex/config.toml)과 실행 규칙 파일을 읽지 않고(--ignore-user-config, --ignore-rules), 세션 파일을 남기지
  않는다(--ephemeral). ~/.codex 의 파일은 고치거나 복사하지 않는다. 인증은 CLI 가 기본 위치에서 스스로 읽는다(CODEX_HOME 은
  설정하지 않는다).
- 사용량은 Codex 가 알려 주는 토큰 수만 남긴다. ChatGPT 구독 로그인이라 금액은 없다(cost_basis: 'subscription').
"""

from __future__ import annotations

import asyncio
import copy
import json
import os
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import skills
from .tools import ToolInputError, ToolSpec

CODEX = "codex"
BACKEND = "codex-cli"
ROLES = ("redteam",)  # 도구 없이 주어진 자료만으로 할 수 있는 역할. 조사·분해는 조회·제출 도구가 있어야 한다
SUBMIT = {"redteam": "submit_verdicts"}
DEFAULT_EFFORT = "high"
DEFAULT_TIMEOUT_S = 900
# 실행 시 끄는 기능: 명령 실행, 플러그인·앱(MCP), 다중 에이전트, 브라우저·컴퓨터 사용, 이미지, 훅
DISABLED_FEATURES = ("shell_tool", "unified_exec", "apps", "plugins", "multi_agent", "browser_use", "browser_use_external",
                     "computer_use", "image_generation", "view_image", "hooks")
TOOL_ITEMS = ("command_execution", "file_change", "mcp_tool_call", "web_search")  # 도구를 썼다는 표시(끈 기능이라 없어야 한다)
Emit = Callable[..., None]


class CodexError(RuntimeError):
    """Codex 실행 자체가 실패함(로그인·모델·네트워크·시간 초과 등). 제출물 반려와는 다르다."""


def parse_spec(spec: str | None) -> tuple[bool, str | None]:
    """역할별 모델 값 → (Codex 인가, OpenAI 모델 이름). 'codex' → (True, None: CLI 기본 모델), 'codex:gpt-6.1-sol' → (True, 'gpt-6.1-sol')."""
    s = (spec or "").strip()
    if s == CODEX:
        return True, None
    if s.startswith(CODEX + ":"):
        return True, s[len(CODEX) + 1:].strip() or None
    return False, None


def is_codex(spec: str | None) -> bool:
    return parse_spec(spec)[0]


# ---------------------------------------------------------------- 출력 양식
def _nullable(v: dict) -> dict:
    t = v.get("type")
    if isinstance(t, str):
        out = {**v, "type": [t, "null"]}
    elif isinstance(t, list):
        out = {**v, "type": t if "null" in t else [*t, "null"]}
    else:
        return {"anyOf": [v, {"type": "null"}]}
    if isinstance(out.get("enum"), list) and None not in out["enum"]:
        out["enum"] = [*out["enum"], None]
    return out


def strict_schema(schema: dict) -> dict:
    """OpenAI 구조화 출력(strict)이 받는 스키마: 객체마다 모든 속성을 required 에 넣는다. 원래 선택 항목은 null 도 받게 하고,
    받은 뒤 drop_nulls 로 그 null 을 지워 원래 양식으로 되돌린다."""
    def walk(node):
        if not isinstance(node, dict):
            return node
        if isinstance(node.get("properties"), dict):
            required = set(node.get("required") or [])
            for k, v in list(node["properties"].items()):
                v = walk(v)
                node["properties"][k] = v if k in required else _nullable(v)
            node["required"] = list(node["properties"])
            node["additionalProperties"] = False
        if isinstance(node.get("items"), dict):
            node["items"] = walk(node["items"])
        for key in ("anyOf", "oneOf", "allOf"):
            if isinstance(node.get(key), list):
                node[key] = [walk(x) for x in node[key]]
        return node

    return walk(copy.deepcopy(schema))


def drop_nulls(value, schema: dict):
    """strict_schema 로 null 을 허용한 선택 항목에서 null 을 지운다(제출 검증은 원래 양식을 기대한다)."""
    if isinstance(value, dict) and isinstance(schema.get("properties"), dict):
        props, required = schema["properties"], set(schema.get("required") or [])
        return {k: drop_nulls(v, props.get(k) or {}) for k, v in value.items() if not (v is None and k not in required)}
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        return [drop_nulls(x, schema["items"]) for x in value]
    return value


# ---------------------------------------------------------------- 프롬프트
def run_rules(role: str) -> str:
    """Claude 세션과 같은 프롬프트 뒤에 붙이는 진행 방식(도구 대신 정해진 JSON 하나로 답한다)."""
    tool = SUBMIT[role]
    return f"""[이 실행의 진행 방식] 아래가 위의 도구·발화 지시보다 우선한다.
- 이번 검증은 도구 없이 한다. 조회 도구 대신 위의 '인용된 근거 데이터'와 아래 참고 자료만 근거로 쓴다. 명령을 실행하거나 파일을
  열지 않는다(작업 폴더는 비어 있고, 필요한 자료는 모두 이 글에 있다).
- {tool}를 부르는 대신 최종 답으로 {tool} 입력과 같은 JSON 객체 하나만 낸다(정해진 출력 양식). 검증 계획이나 다른 문장은 따로
  쓰지 않는다.
- 선택 항목은 해당이 없으면 null 로 둔다(reasoning_flags 는 찾은 추론 오류가 없으면 빈 목록, assumption_ids 는 REINSTATE 가
  아니면 빈 목록).
- 제출한 JSON 은 코드 검증기를 거친다. 반려되면 사유를 붙여 다시 묻는다."""


def playbook_block(role: str) -> str:
    """참고 자료(플레이북) 전체. Claude 세션에서는 consult_playbook 으로 골라 읽는 자료다."""
    refs = skills.playbooks(role)
    if not refs:
        return ""
    parts = [f"### {r.title} (주제: {t}, 읽을 때: {r.when})\n{r.text.strip()}" for t, r in refs.items()]
    return ("[참고 자료(플레이북) 전체] 다른 실행에서는 consult_playbook 도구로 골라 읽는 자료다. 해석이 갈리는 대목에서 참고한다.\n\n"
            + "\n\n".join(parts))


def compose(role: str, prompt: str) -> str:
    return "\n\n".join(p for p in (prompt.strip(), run_rules(role), playbook_block(role)) if p) + "\n"


def reask(base: str, answer, error: str, nudge: str) -> str:
    """반려된 제출을 고쳐 다시 내라는 요청(실행마다 새 세션이라 앞선 답과 반려 사유를 함께 준다)."""
    shown = answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False, indent=1)
    return (f"{base}\n[앞선 제출과 반려 사유]\n앞선 제출:\n{shown}\n\n검증기 반려 사유: {error}\n"
            f"{nudge.strip() + chr(10) if nudge.strip() else ''}반려 사유를 고친 JSON 객체 하나를 다시 낸다.\n")


# ---------------------------------------------------------------- 실행
def toml_string(s: str) -> str:
    """-c key=value 의 값으로 넣는 TOML 문자열(JSON 문자열 이스케이프는 TOML 기본 문자열과 호환된다)."""
    return json.dumps(s, ensure_ascii=False).replace("\x7f", "\\u007f")


def codex_argv(cli: str, workdir: Path, schema_path: Path, last_path: Path, *, model: str | None, effort: str,
               developer: str) -> list[str]:
    argv = [cli, "exec", "--json", "--ephemeral", "--skip-git-repo-check", "--ignore-user-config", "--ignore-rules",
            "--sandbox", "read-only", "--cd", str(workdir), "--color", "never"]
    if model:
        argv += ["--model", model]
    argv += ["-c", f"model_reasoning_effort={toml_string(effort)}", "-c", 'web_search="disabled"',
             "-c", f"developer_instructions={toml_string(developer)}"]
    for feature in DISABLED_FEATURES:
        argv += ["--disable", feature]
    return argv + ["--output-schema", str(schema_path), "--output-last-message", str(last_path), "-"]  # '-': 프롬프트는 표준 입력


def shown_argv(argv: list[str]) -> list[str]:
    """기록용 실행 인자: 지시문과 임시 경로는 줄여 적는다(비밀 값은 인자에 없다)."""
    out = []
    for a in argv:
        if a.startswith("developer_instructions="):
            out.append("developer_instructions=<반대 측 지시문>")
        elif a.startswith(tempfile.gettempdir()) or "/diligent-codex-" in a:
            out.append("<임시 경로>")
        else:
            out.append(a)
    return out


def child_env() -> dict:
    env = dict(os.environ)
    env.pop("CODEX_HOME", None)  # 인증·설정은 CLI 기본 위치(~/.codex)에서. 다른 폴더로 돌리지 않는다
    return env


@dataclass
class CodexRun:
    events: list[dict] = field(default_factory=list)
    final: str = ""
    usage: dict = field(default_factory=dict)
    thread_id: str | None = None
    tools_used: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    returncode: int | None = None
    stderr: str = ""
    duration_ms: int = 0


async def run_codex(argv: list[str], prompt: str, *, cwd: Path, timeout: float, on_event: Callable[[dict], None]) -> CodexRun:
    """codex exec 를 한 번 돌린다. 프롬프트는 표준 입력으로 주고, 표준 출력의 JSONL 이벤트를 받는 대로 on_event 에 넘긴다."""
    t0 = time.monotonic()
    proc = await asyncio.create_subprocess_exec(*argv, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.PIPE, cwd=str(cwd), env=child_env(),
                                                limit=32 * 1024 * 1024)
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
        run.stderr = (await proc.stderr.read()).decode("utf-8", "replace")

    def kill():
        try:
            proc.kill()
        except ProcessLookupError:
            pass

    try:
        await asyncio.wait_for(asyncio.gather(feed(), read_out(), read_err()), timeout)
        run.returncode = await asyncio.wait_for(proc.wait(), 30)
    except asyncio.TimeoutError:
        kill()
        await proc.wait()
        raise CodexError(f"Codex 응답이 {int(timeout)}초 안에 끝나지 않았습니다.") from None
    except BaseException:  # 실행 취소 등: 하위 프로세스를 남기지 않는다
        kill()
        raise
    run.duration_ms = int((time.monotonic() - t0) * 1000)
    return run


def _error_message(raw) -> str:
    """Codex 오류 이벤트의 메시지(API 오류 JSON 이면 그 안의 message)."""
    text = raw.get("message") if isinstance(raw, dict) else raw
    text = str(text or "")
    try:
        inner = json.loads(text)
        text = (inner.get("error") or {}).get("message") or text
    except (ValueError, AttributeError):
        pass
    return text[:500]


class CodexSession:
    """AgentSession 과 같은 모양(send, usage). 한 번의 send 에서 codex exec 를 최대 1 + max_nudges 번 부른다."""

    def __init__(self, *, agent: str, system: str, tools: list[ToolSpec], emit: Emit, spec: str,
                 cli: str | None = None, effort: str | None = None, workroot: str | Path | None = None,
                 timeout: float | None = None):
        if agent not in ROLES:
            raise ValueError(f"Codex(GPT)는 반대 측 역할에만 쓸 수 있습니다(DILIGENT_MODEL_{agent.upper()}={spec}). "
                             "조사·분해 역할은 조회·제출 도구가 있어야 합니다.")
        submit = next((t for t in tools if t.name == SUBMIT[agent]), None)
        if submit is None:
            raise ValueError(f"{agent} 세션에 제출 도구({SUBMIT[agent]})가 없습니다.")
        self.agent, self.system, self.emit, self.submit = agent, system, emit, submit
        self.codex_model = parse_spec(spec)[1]
        self.model = self.codex_model or CODEX  # 실행 결과의 역할별 모델. 이름을 주지 않으면 CLI 기본 모델('codex')
        self.backend = BACKEND
        self.cli = cli or os.environ.get("DILIGENT_CODEX_CLI") or shutil.which("codex") or "codex"
        self.effort = effort or os.environ.get("DILIGENT_CODEX_EFFORT") or DEFAULT_EFFORT
        root = workroot or os.environ.get("DILIGENT_CODEX_CWD") or tempfile.gettempdir()
        self.workroot = Path(root).resolve()
        self.timeout = float(timeout or os.environ.get("DILIGENT_CODEX_TIMEOUT") or DEFAULT_TIMEOUT_S)
        self.schema = strict_schema(submit.schema)
        self.usage: list[dict] = []
        self.argv_shown: list[str] = []

    async def send(self, prompt: str, *, done: Callable[[], bool] | None = None, nudge: str = "", max_nudges: int = 2):
        base = compose(self.agent, prompt)
        ask, n = base, 0
        while True:
            run = await self._exec(ask)
            error, answer = self._submit(run.final)
            if error is None or done is None or done() or n >= max_nudges:
                return
            n += 1
            self.emit(self.agent, "nudge", text=nudge or "제출이 반려됐다. 반려 사유를 고쳐 다시 제출하라.")
            ask = reask(base, answer, error, nudge)

    async def _exec(self, prompt: str) -> CodexRun:
        self.workroot.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="diligent-codex-", dir=self.workroot) as tmp:
            tmp = Path(tmp)
            work = tmp / "work"  # Codex 의 작업 폴더: 비어 있다(양식·답 파일은 그 밖에 둔다)
            work.mkdir()
            schema_path, last_path = tmp / "output_schema.json", tmp / "last_message.txt"
            schema_path.write_text(json.dumps(self.schema, ensure_ascii=False), encoding="utf-8")
            argv = codex_argv(self.cli, work, schema_path, last_path, model=self.codex_model, effort=self.effort,
                              developer=self.system)
            self.argv_shown = shown_argv(argv)
            run = await run_codex(argv, prompt, cwd=work, timeout=self.timeout, on_event=self._on_event)
            if last_path.exists():
                run.final = last_path.read_text(encoding="utf-8").strip()
        self._collect(run)
        self._record_usage(run)
        failed = next((e for e in run.events if e.get("type") == "turn.failed"), None)
        if failed is not None or run.returncode not in (0, None) or not run.final:
            why = (_error_message(failed.get("error")) if failed else "") or next(
                (_error_message(e) for e in reversed(run.events) if e.get("type") == "error"), "") or run.stderr.strip()[-500:]
            raise CodexError(f"Codex 실행 실패(종료 코드 {run.returncode}): {why or '최종 답이 없음'}")
        return run

    def _on_event(self, ev: dict) -> None:
        if ev.get("type") != "item.completed":
            return
        item = ev.get("item") or {}
        if item.get("type") == "reasoning" and str(item.get("text") or "").strip():
            self.emit(self.agent, "thinking", text=str(item["text"]).strip())

    @staticmethod
    def _collect(run: CodexRun) -> None:
        messages = []
        for ev in run.events:
            kind = ev.get("type")
            if kind == "thread.started":
                run.thread_id = ev.get("thread_id")
            elif kind == "turn.completed":
                run.usage = ev.get("usage") or {}
            elif kind == "item.completed":
                item = ev.get("item") or {}
                if item.get("type") in TOOL_ITEMS:
                    run.tools_used.append(item["type"])
                elif item.get("type") == "agent_message":
                    messages.append(str(item.get("text") or "").strip())
                elif item.get("type") == "error":  # 실행을 멈추지 않는 경고(예: 모델 정보 없음)
                    run.warnings.append(str(item.get("message") or "")[:300])
        if not run.final and messages:  # 최종 답 파일(-o)이 없으면 마지막 메시지
            run.final = messages[-1]

    def _record_usage(self, run: CodexRun) -> None:
        u = run.usage
        rec = {
            "turns": 1, "duration_ms": run.duration_ms, "model": self.model, "models_reported": None,
            "backend": self.backend, "reasoning_effort": self.effort,
            # ChatGPT 구독 로그인: 금액은 알 수 없다(0달러로 세지 않는다). 입력 토큰에는 캐시분이 들어 있다(OpenAI 기준).
            "cost_usd_list_price": None, "session_cost_usd_list_price": None, "cost_basis": "subscription",
            "input_tokens": u.get("input_tokens"), "output_tokens": u.get("output_tokens"),
            "cached_input_tokens": u.get("cached_input_tokens"), "reasoning_output_tokens": u.get("reasoning_output_tokens"),
            "is_error": run.returncode not in (0, None) or any(e.get("type") == "turn.failed" for e in run.events),
            "terminal_reason": "completed" if run.usage else "failed", "thread_id": run.thread_id,
            "tools_used": run.tools_used, "warnings": run.warnings,
        }
        self.usage.append(rec)
        self.emit(self.agent, "usage", **rec)

    def _submit(self, text: str):
        """최종 답(JSON) → 같은 제출 검증. 돌려주는 것: (반려 사유 또는 None, 받은 답)."""
        name = self.submit.name
        try:
            data = json.loads(text)
            if not isinstance(data, dict):
                raise ValueError("JSON 객체가 아님")
        except ValueError as e:
            error = f"입력 형식 오류로 접수되지 않았습니다: 최종 답이 정해진 JSON 양식이 아닙니다({e})"
            self.emit(self.agent, "tool_result", tool=name, ok=False, ms=0, error=error)
            return error, text
        args = drop_nulls(data, self.submit.schema)
        self.emit(self.agent, "tool_call", tool=name, input=copy.deepcopy(args))
        t0 = time.monotonic()
        try:
            out = self.submit.handler(args)
        except ToolInputError as e:
            self.emit(self.agent, "tool_result", tool=name, ok=False, ms=int((time.monotonic() - t0) * 1000), error=str(e))
            return f"입력 오류: {e}", args
        except Exception as e:  # noqa: BLE001 - Claude 도구 래퍼와 같게 실패 사유를 기록하고 다시 묻는다
            msg = f"{type(e).__name__}: {e}"
            self.emit(self.agent, "tool_result", tool=name, ok=False, ms=int((time.monotonic() - t0) * 1000), error=msg)
            return f"도구 실행 실패: {msg}", args
        self.emit(self.agent, "tool_result", tool=name, ok=True, ms=int((time.monotonic() - t0) * 1000), output=out)
        return None, args


def describe(spec: str, cli: str | None = None) -> dict:
    """측정 결과 파일에 남기는 Codex 설정(버전, 모델, 추론 노력, 실행 인자). 비밀 값은 없다."""
    cli = cli or os.environ.get("DILIGENT_CODEX_CLI") or shutil.which("codex") or "codex"
    try:
        version = subprocess.run([cli, "--version"], capture_output=True, text=True, timeout=30).stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        version = None
    model = parse_spec(spec)[1]
    effort = os.environ.get("DILIGENT_CODEX_EFFORT") or DEFAULT_EFFORT
    argv = codex_argv("codex", Path("<작업 폴더>"), Path("<출력 양식>"), Path("<최종 답>"), model=model, effort=effort,
                      developer="")
    return {"backend": BACKEND, "cli_version": version, "model": model or "CLI 기본 모델", "reasoning_effort": effort,
            "argv": shown_argv(argv), "auth": "서버에 로그인된 Codex CLI(ChatGPT 계정). 인증 파일은 CLI 가 읽는다"}
