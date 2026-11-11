"""Codex 경로의 호환 이름과 도구 없는 반대 측(선택). Codex 를 부르는 실제 경로는 하나다: diligent/codex_backend.py.

- 기본(DILIGENT_BACKEND=codex)에서는 모든 역할이 codex_backend 의 도구 경로(MCP 다리)로 돈다. Claude 실행 계층
  (DILIGENT_BACKEND=claude)에서 역할 모델을 codex, codex:<모델>, gpt-… 로 정해도 그 역할은 같은 도구 경로로 연다(llm.py).
- 도구 없는 반대 측(이 모듈의 CodexSession)은 DILIGENT_CODEX_TOOLLESS=1 일 때만 쓴다. 2026-11-11 의 교차 모델 함정 시험
  (docs/eval/redteam_traps_gpt.json)을 같은 조건으로 다시 재려고 남겨 둔다. 실행 인자·프로세스 실행·환경은 codex_backend 와
  같은 것을 쓴다(codex_argv, run_codex, child_env).

도구 없는 반대 측이 Claude 반대 측과 같은 것
- 지시문: 같은 반대 측 지시문(SYSTEMS[...]['redteam'])을 Codex 의 developer 지시로 넣는다.
- 프롬프트: 같은 반대 측 프롬프트(prompt_redteam). 주장(판정 사유는 빼고)과 인용된 근거의 데이터 전체가 이미 들어 있다.
- 제출 양식과 검증: submit_verdicts 스키마를 출력 양식(--output-schema)으로 주고, 받은 JSON 을 같은 submit_verdicts 검증 함수에
  넣는다. 반려되면 사유를 붙여 두 번까지 다시 묻는다(하네스의 재촉 횟수와 같다).
다른 것: 조회 도구와 참고 자료 읽기(consult_playbook)를 쓰지 않는다(참고 자료는 전부 프롬프트에 붙인다).
"""

from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Callable

from . import codex_backend as _cb
from . import skills
from .codex_backend import CodexError, child_env, parse_spec, shown_argv, toml_string  # noqa: F401 - 호환 이름
from .tools import ToolInputError, ToolSpec

CODEX = "codex"
BACKEND = _cb.BACKEND
ROLES = ("redteam",)  # 도구 없이 주어진 자료만으로 할 수 있는 역할
SUBMIT = {"redteam": "submit_verdicts"}
DEFAULT_EFFORT = "high"
DEFAULT_TIMEOUT_S = 900
DISABLED_FEATURES = _cb.DISABLED_FEATURES
TOOL_ITEMS = ("command_execution", "file_change", "mcp_tool_call", "web_search")  # 도구를 썼다는 표시(끈 기능이라 없어야 한다)
Emit = Callable[..., None]


def is_codex(spec: str | None) -> bool:
    return parse_spec(spec)[0]


def toolless_requested() -> bool:
    """DILIGENT_CODEX_TOOLLESS=1: Claude 실행 계층에서 codex 로 정한 반대 측을 도구 없는 경로로 연다(함정 시험 재현용)."""
    return (os.environ.get("DILIGENT_CODEX_TOOLLESS") or "").strip().lower() in ("1", "true", "yes")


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


# ---------------------------------------------------------------- 실행(codex_backend 와 같은 인자·프로세스 실행)
def codex_argv(cli: str, workdir: Path, schema_path: Path, last_path: Path, *, model: str | None, effort: str,
               developer: str) -> list[str]:
    """도구 없는 반대 측의 실행 인자: codex_backend.codex_argv 에 출력 양식(--output-schema)과 최종 답 파일(-o)만 더한다."""
    return _cb.codex_argv(cli, workdir, model=model, effort=effort, developer=developer,
                          output_schema=schema_path, last_message=last_path)


class CodexSession:
    """AgentSession 과 같은 모양(send, usage). 한 번의 send 에서 codex exec 를 최대 1 + max_nudges 번 부른다. 도구는 쓰지 않는다."""

    def __init__(self, *, agent: str, system: str, tools: list[ToolSpec], emit: Emit, spec: str,
                 cli: str | None = None, effort: str | None = None, workroot: str | Path | None = None,
                 timeout: float | None = None):
        if agent not in ROLES:
            raise ValueError(f"도구 없는 Codex(GPT)는 반대 측 역할에만 쓸 수 있습니다(DILIGENT_MODEL_{agent.upper()}={spec}). "
                             "다른 역할은 도구를 쓰는 Codex 경로로 엽니다(DILIGENT_CODEX_TOOLLESS 를 끄세요).")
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
            final = await self._exec(ask)
            error, answer = self._submit(final)
            if error is None or done is None or done() or n >= max_nudges:
                return
            n += 1
            self.emit(self.agent, "nudge", text=nudge or "제출이 반려됐다. 반려 사유를 고쳐 다시 제출하라.")
            ask = reask(base, answer, error, nudge)

    async def _exec(self, prompt: str) -> str:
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
            run = await _cb.run_codex(argv, prompt, cwd=work, env=child_env(), timeout=self.timeout, on_event=self._on_event)
            final = last_path.read_text(encoding="utf-8").strip() if last_path.exists() else ""
        final, tools_used = self._collect(run, final)
        self._record_usage(run, tools_used)
        if run.timed_out:
            raise CodexError(f"Codex 응답이 {int(self.timeout)}초 안에 끝나지 않았습니다.")
        failed = next((e for e in run.events if e.get("type") == "turn.failed"), None)
        if failed is not None or run.returncode not in (0, None) or not final:
            why = (_cb._error_message(failed.get("error")) if failed else "") or next(
                (_cb._error_message(e) for e in reversed(run.events) if e.get("type") == "error"), "") or run.stderr.strip()[-500:]
            raise CodexError(f"Codex 실행 실패(종료 코드 {run.returncode}): {why or '최종 답이 없음'}")
        return final

    def _on_event(self, ev: dict) -> None:
        if ev.get("type") != "item.completed":
            return
        item = ev.get("item") or {}
        if item.get("type") == "reasoning" and str(item.get("text") or "").strip():
            self.emit(self.agent, "thinking", text=str(item["text"]).strip())

    @staticmethod
    def _collect(run, final: str) -> tuple[str, list[str]]:
        messages, tools_used = [], []
        for ev in run.events:
            kind = ev.get("type")
            if kind == "thread.started":
                run.thread_id = ev.get("thread_id")
            elif kind == "turn.completed":
                run.usage = ev.get("usage") or {}
            elif kind == "item.completed":
                item = ev.get("item") or {}
                if item.get("type") in TOOL_ITEMS:
                    tools_used.append(item["type"])
                elif item.get("type") == "agent_message":
                    messages.append(str(item.get("text") or "").strip())
                elif item.get("type") == "error":  # 실행을 멈추지 않는 경고(예: 모델 정보 없음)
                    run.warnings.append(str(item.get("message") or "")[:300])
        if not final and messages:  # 최종 답 파일(-o)이 없으면 마지막 메시지
            final = messages[-1]
        return final, tools_used

    def _record_usage(self, run, tools_used: list[str]) -> None:
        u = run.usage
        rec = {
            "turns": 1, "duration_ms": run.duration_ms, "model": self.model, "models_reported": None,
            "backend": self.backend, "reasoning_effort": self.effort,
            # ChatGPT 구독 로그인: 금액은 알 수 없다(0달러로 세지 않는다). 입력 토큰에는 캐시분이 들어 있다(OpenAI 기준).
            "cost_usd_list_price": None, "session_cost_usd_list_price": None, "cost_basis": "subscription",
            "input_tokens": u.get("input_tokens"), "output_tokens": u.get("output_tokens"),
            "cached_input_tokens": u.get("cached_input_tokens"), "reasoning_output_tokens": u.get("reasoning_output_tokens"),
            "is_error": bool(run.timed_out or run.returncode not in (0, None)
                             or any(e.get("type") == "turn.failed" for e in run.events)),
            "terminal_reason": "timeout" if run.timed_out else ("completed" if run.usage else "failed"),
            "thread_id": run.thread_id, "tools_used": tools_used, "warnings": run.warnings, "toolless": True,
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
    """측정 결과 파일에 남기는 도구 없는 반대 측의 Codex 설정(버전, 모델, 추론 노력, 실행 인자). 비밀 값은 없다."""
    cli = cli or os.environ.get("DILIGENT_CODEX_CLI") or shutil.which("codex") or "codex"
    try:
        version = subprocess.run([cli, "--version"], capture_output=True, text=True, timeout=30).stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        version = None
    model = parse_spec(spec)[1]
    effort = os.environ.get("DILIGENT_CODEX_EFFORT") or DEFAULT_EFFORT
    argv = codex_argv("codex", Path("<작업 폴더>"), Path("<출력 양식>"), Path("<최종 답>"), model=model, effort=effort,
                      developer="")
    return {"backend": BACKEND, "mode": "toolless", "cli_version": version, "model": model or "CLI 기본 모델",
            "reasoning_effort": effort, "argv": shown_argv(argv),
            "auth": "서버에 로그인된 Codex CLI(ChatGPT 계정). 인증 파일은 CLI 가 읽는다"}
