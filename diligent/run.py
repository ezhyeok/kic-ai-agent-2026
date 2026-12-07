"""실행기: 한 번의 실사 실행(run)을 돌리고 실행 기록·결과를 runs/<run_id>.json 으로 저장한다.

예) uv run python -m diligent.run --source fixture --manager "Sample Value Partners" --thesis-file examples/sample_thesis.txt
    담당자가 확정한 가정으로 다시 점검: --assumptions-file runs/<앞선 실행>.json (선정 논리 분해를 건너뛴다)
    등록 펀드·ETF 한 개(펀드 모드): --mode fund --fund ARKK (선정 논리가 없으면 투자설명서의 투자목적·주요 투자전략 문구를 쓴다)
    운용사명을 가린 평가용 실행: --blind (모델이 보는 글의 운용사명·법인 번호·인물 이름을 별칭으로 가린다, diligent/blind.py)
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

from . import blind, custody, reuse
from .agents import mode_of, run_pipeline, skills_used
from .backends import make_backend, plan_snapshot, usage_section
from .custody_review import build as build_account
from .fund_review import FundInvestigation
from .fund_source import FundSource
from .nport import NportInputError, NportUnsupportedFund
from .sec_client import SecAccessError
from .sources import FixtureSource, SecSource
from .tools import Investigation, ToolInputError

DEMO_RUNS = Path("demo_runs")  # 저장소에 포함하는 시연용 실행 결과. 지난 점검을 찾을 때 함께 본다
FUND_FIXTURE_DIR = "tests/fixtures/dev_fund"  # 펀드 모드의 개발용 가상 펀드 데이터

# 실행 기록 무결성: 이벤트마다 직전 해시와 이벤트의 정규화한 JSON을 이어 SHA-256 을 계산한다(해시 체인).
INTEGRITY_ALGORITHM = "sha256-chain"
GENESIS = "0" * 64
CANONICAL = "json: sort_keys, ensure_ascii=False, separators=(',', ':'), 직렬화할 수 없는 값은 str"


def canonical_event(ev: dict) -> str:
    """해시에 넣는 이벤트 표현. 저장 파일을 다시 읽은 이벤트에서도 같은 값이 나오게, 저장할 때와 같은 규칙으로 먼저 정규화한다."""
    normal = json.loads(json.dumps(ev, ensure_ascii=False, default=str))
    return json.dumps(normal, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def chain(head: str, ev: dict) -> str:
    return hashlib.sha256((head + canonical_event(ev)).encode("utf-8")).hexdigest()


def verify_integrity(events: list[dict], integrity: dict | None) -> bool | None:
    """저장된 실행 기록이 결과에 적힌 해시 체인과 맞는지. 무결성 기록이 없는 예전 실행은 None."""
    if not integrity or integrity.get("algorithm") != INTEGRITY_ALGORITHM:
        return None
    head = integrity.get("genesis", GENESIS)
    for ev in events:
        head = chain(head, ev)
    return head == integrity.get("head") and len(events) == integrity.get("events")


class Recorder:
    def __init__(self, verbose: bool = True):
        self.t0 = time.monotonic()
        self.events: list[dict] = []
        self.verbose = verbose
        self.listeners = []
        self.meta: dict = {}
        self.head = GENESIS

    def emit(self, agent: str, kind: str, **data):
        ev = {"t": round(time.monotonic() - self.t0, 2), "agent": agent, "kind": kind, **data}
        self.events.append(ev)
        self.head = chain(self.head, ev)
        for fn in self.listeners:
            fn(ev)
        if self.verbose:
            print(_line(ev), flush=True)

    def integrity(self) -> dict:
        return {"algorithm": INTEGRITY_ALGORITHM, "genesis": GENESIS, "events": len(self.events), "head": self.head,
                "canonical": CANONICAL}


def _line(ev: dict) -> str:
    k = ev["kind"]
    head = f"[{ev['t']:7.1f}s] {ev['agent']:<12}"
    if k == "phase":
        return f"\n{head} ===== {ev['title']} ====="
    if k == "text":
        return f"{head} 💬 {ev['text'][:300]}"
    if k == "plan":
        return f"{head} 🧭 {'계획 변경' if ev.get('change') else '계획'}: {ev['text'][:300]}"
    if k == "tool_call":
        return f"{head} 🔧 {ev['tool']}({json.dumps(ev['input'], ensure_ascii=False)[:160]})"
    if k == "tool_result":
        return f"{head} {'✅' if ev['ok'] else '❌'} {ev['tool']} {ev['ms']}ms {'' if ev['ok'] else ev['error'][:200]}"
    if k == "usage":
        if ev.get("cost_usd_list_price") is None:  # 구독 로그인(Codex): 금액 대신 토큰 수
            return (f"{head} 📊 {ev.get('model')} 입력 {ev.get('input_tokens')} 출력 {ev.get('output_tokens')} 토큰 "
                    f"(구독 사용, 비용 없음) {ev['duration_ms']}ms")
        return f"{head} 📊 turns={ev['turns']} cost(list)=${ev['cost_usd_list_price']} {ev['duration_ms']}ms"
    if k == "model_input":  # 운용사명을 가린 실행: 모델에 보낸 글(누출 점검용 기록)
        return f"{head} 🙈 모델 입력({ev.get('part')}) {len(str(ev.get('text') or ''))}자, 운용사명 가림"
    return f"{head} {k} {json.dumps({x: y for x, y in ev.items() if x not in ('t', 'agent', 'kind')}, ensure_ascii=False)[:200]}"


def build_result(inv: Investigation, run_id: str, backend_name: str, status: str, error: str | None) -> dict:
    return {
        "run_id": run_id,
        "created_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "status": status,
        "error": error,
        "backend": backend_name,
        # kind: 13F 가 아닌 자료로 한 점검의 자료 종류(account_file = 올린 위탁 계좌 보유내역 파일, diligent/custody.py). 13F 점검에는 없다
        "source": {"name": inv.source.name, "synthetic": inv.source.synthetic,
                   **({"kind": inv.source.kind} if getattr(inv.source, "kind", None) else {})},
        "input": {"manager": inv.manager_query, "thesis": inv.thesis,
                  "as_of": str(inv.as_of) if inv.as_of else None, "mandate": inv.mandate,
                  # 점검 모드(manager: 위탁운용사, fund: 등록 펀드 한 개), 펀드 모드의 대상 펀드와 약속 문구(선정 논리)의 출처
                  "mode": mode_of(inv), "fund": fund_input(inv), "thesis_source": getattr(inv, "thesis_source", None),
                  "manager_hint": getattr(inv, "manager_hint", None) or None,  # 자동완성에서 고른 법인 번호(있으면)
                  # 올린 계좌 파일로 한 점검: 파일의 사본(요약, 읽은 행 전체, 지문). 이 사본으로 같은 점검을 다시 만들 수 있다
                  **(inv.input_extras() if callable(getattr(inv, "input_extras", None)) else {})},
        "assumptions_source": inv.assumptions_source,
        "assumptions": inv.assumptions,
        "thesis_bias_flags": inv.thesis_bias_flags,
        "checks": inv.checks,
        "focus": _focus(inv),
        "plans": inv.plans,
        "signals": [{k: v for k, v in s.items() if k != "_key"} for s in inv.signals.values()],
        "assessment": inv.assessment,
        "verdicts": inv.verdicts,
        # 반대 측 추가 조사 요청 → 브리프 전 다시 조회 → 판정 갱신(요청, 이 단계의 조회, 신호별 결과). 요청이 없던 실행은 None
        "followup": getattr(inv, "followup", None),
        "brief": inv.brief,
        "grounding": inv.grounding,
        "previous_review": inv.previous,
        "playbook_consultations": inv.playbook_log,
        "skills": skills_used(mode_of(inv)),
        # 펀드 모드: 코드가 만든 성과 구획(수익률·벤치마크 비교, 성과 요인, 한계)과 브리프의 성과 해석. 운용사 모드는 None
        "performance": inv.performance_section() if callable(getattr(inv, "performance_section", None)) else None,
        # 펀드 모드: 구성 변화와 기여 종목(최근 두 공시와 점검 구간). 근거를 새로 만들 수 있어 evidence 보다 먼저 계산한다
        "composition": _composition_section(inv),
        "evidence": inv.store.all(),
    }


def _focus(inv: Investigation) -> dict:
    """판정에 쓴 대상(focus). 운용사 모드는 13F 제출 법인의 EDGAR 이름(name)을 함께 남긴다(화면의 '입력한 이름 → 법인명')."""
    focus = dict(inv.focus or {})
    if focus.get("cik") and mode_of(inv) == "manager" and not focus.get("name") and callable(getattr(inv, "filer_name", None)):
        focus["name"] = _safe(lambda: inv.filer_name(int(focus["cik"])))
    return focus


def _composition_section(inv: Investigation) -> dict | None:
    """구성 변화 구획. 계산하다 예상하지 못한 오류가 나도 실행 결과 저장은 막지 않는다(그 사유만 남긴다)."""
    fn = getattr(inv, "composition_section", None)
    if not callable(fn):
        return None
    try:
        return fn()
    except Exception as e:  # noqa: BLE001 - 화면용 부가 구획이다
        return {"segments": [], "unavailable": f"구성 변화를 계산하지 못했습니다({type(e).__name__})"}


def _safe(fn):
    """부가 기록 계산. 예상하지 못한 오류가 나도 실행 결과 저장은 막지 않는다."""
    try:
        return fn()
    except Exception:  # noqa: BLE001
        return None


def session_models(events: list[dict]) -> dict:
    """역할(세션)별 모델 {decomposer, investigator, redteam: 모델}: 세션이 끝날 때 남긴 기록에서 읽는다.

    연 세션만 들어간다(확정한 가정을 불러온 실행에는 decomposer 가 없다). 최종 브리프는 조사 세션이 이어서 쓰므로
    investigator 의 모델이다. 모델을 기록하지 않는 실행 계층(시험용 가짜 계층 등)이면 빈 사전."""
    return {e["agent"]: e["model"] for e in events if e.get("kind") == "session_end" and e.get("model")}


# 실행이 중단된 까닭 → 담당자가 읽는 문장(무슨 일이 있었는지, 무엇을 하면 되는지). 결과의 error·failure 와 실행 기록의 error 에는 이
# 문장만 남기고, 프로그램 오류 원문(예외 이름, 영어 응답)은 서버 기록(logging, diligent.run)에만 남긴다.
FAILURES = {
    "manager_not_found": "운용사의 13F 제출 법인을 찾지 못해 점검을 멈췄습니다. 새 점검에서 운용사 이름을 입력한 뒤 목록에서 법인을 골라 "
                         "다시 시작해 주십시오.",
    "manager_ambiguous": "이 이름과 맞는 13F 제출 법인이 여러 곳이라 하나를 골라 점검하지 않고 멈췄습니다. 새 점검에서 운용사 이름을 "
                         "입력한 뒤 목록에서 점검할 법인을 골라 다시 시작해 주십시오.",
    "decompose_failed": "선정 논리를 점검할 가정으로 나누지 못해 점검을 멈췄습니다. 선정 이유를 항목별로 조금 더 구체적으로 적어 다시 "
                        "시작해 주십시오.",
    "investigation_incomplete": "조사 에이전트가 판정을 내지 못하고 멈췄습니다. 잠시 뒤 같은 입력으로 다시 시작해 주십시오.",
    "model_quota": "모델 이용 한도에 걸려 점검을 멈췄습니다. 한도가 다시 열린 뒤 다시 시작해 주십시오.",
    "model_login": "모델 로그인이 만료되어 점검을 멈췄습니다. 운영자에게 알려 주십시오.",
    "model_unavailable": "설정된 모델을 쓸 수 없어 점검을 멈췄습니다. 운영자에게 알려 주십시오.",
    "timeout": "응답이 늦어 시간 제한에 걸려 점검을 멈췄습니다. 잠시 뒤 다시 시작해 주십시오.",
    "sec_unavailable": "SEC 공시 서버에서 자료를 받지 못해 점검을 멈췄습니다. 잠시 뒤 다시 시작해 주십시오.",
    "network": "외부 서버에 연결하지 못해 점검을 멈췄습니다. 잠시 뒤 다시 시작해 주십시오.",
    "agent_environment": "에이전트 실행 환경에 문제가 생겨 점검을 멈췄습니다. 운영자에게 알려 주십시오.",
    "unexpected": "예상하지 못한 문제로 점검을 멈췄습니다. 잠시 뒤 다시 시작하고, 같은 일이 되풀이되면 운영자에게 알려 주십시오.",
}
_FAILURE_RULES = (  # (까닭, 오류 문구에서 찾을 말). 위에서부터 처음 맞는 것
    ("model_quota", re.compile(r"usage limit|rate.?limit|too many requests|사용 한도|\b429\b|quota", re.I)),
    ("model_login", re.compile(r"로그인|unauthori[sz]ed|\b401\b|\blogin\b", re.I)),
    ("model_unavailable", re.compile(r"쓸 수 없는 모델|model\b.*\b(?:not found|not supported|does not exist)", re.I)),
    ("timeout", re.compile(r"timed? ?out|timeout|시간 안에 끝나지|deadline exceeded", re.I)),
    ("sec_unavailable", re.compile(r"sec\.gov|edgar|iapd|adviserinfo|SecAccess", re.I)),
    ("network", re.compile(r"connect|network|socket|dns|ssl|unreachable|reset by peer|stream disconnected|error sending request",
                           re.I)),
    # 모델 실행 계층(Codex CLI 등)을 띄우지 못했거나 알 수 없는 사유로 끝남: 서버 설정(PATH, DILIGENT_CODEX_CLI) 문제일 수 있다
    ("agent_environment", re.compile(r"no such file|not found|permission denied|exit code|종료 코드|subprocess|spawn", re.I)),
)
FAILURE_LOG = "_logs/run_failures.log"  # 실행 기록 폴더 안. 실행 목록(*.json)·화면이 읽지 않는 곳
log = logging.getLogger("diligent.run")


def _log_failure(out_dir: Path, run_id: str, code: str, e: BaseException) -> None:
    """프로그램 오류 원문(예외 이름·메시지·호출 경로)을 서버 기록에 남긴다: 로거(diligent.run)와 실행 기록 폴더의 FAILURE_LOG.
    사용자 서비스의 표준 오류는 보관되지 않을 수 있어 파일에도 쓴다. 쓰지 못해도 실행 결과 저장은 막지 않는다."""
    import traceback

    log.warning("점검 %s 중단(%s): %s: %s", run_id, code, type(e).__name__, e, exc_info=e)
    try:
        path = Path(out_dir) / FAILURE_LOG
        path.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().astimezone().replace(microsecond=0).isoformat()
        with path.open("a", encoding="utf-8") as fh:
            fh.write(f"=== {stamp} run={run_id} code={code}\n{''.join(traceback.format_exception(e)).rstrip()}\n")
    except OSError:
        pass


def failure_code(e: BaseException, inv: Investigation) -> str:
    """실행을 멈춘 예외 → FAILURES 의 까닭. 조사·판정 단계가 끝나지 않았는데 13F 분기를 하나도 읽지 않았으면 법인을 찾지 못한 것으로 본다."""
    if isinstance(e, RuntimeError) and str(e) == "가정 분해 실패":
        return "decompose_failed"
    if isinstance(e, RuntimeError) and str(e) == "조사·판정 단계가 제출 없이 끝남":
        if getattr(inv, "entity_choice", None) and not (getattr(inv, "manager_hint", None) or {}).get("cik"):
            return "manager_ambiguous"  # 이름이 맞는 최근 13F 제출 법인이 여럿이라 에이전트가 고르지 않고 멈췄다(tools._require_entity)
        read = getattr(inv, "focus", None) or any(x.get("type") in ("quarter_list", "filing", "compare")
                                                  for x in inv.store.all())
        return "investigation_incomplete" if read else "manager_not_found"
    if isinstance(e, (TimeoutError, asyncio.TimeoutError)):
        return "timeout"
    if isinstance(e, SecAccessError):
        return "sec_unavailable"
    if isinstance(e, (FileNotFoundError, PermissionError)):  # 모델 실행 계층(Codex CLI 등)을 띄우지 못함
        return "agent_environment"
    text = f"{type(e).__name__}: {e}"
    return next((code for code, pattern in _FAILURE_RULES if pattern.search(text)), "unexpected")


async def resolve_by_name(inv: Investigation) -> None:
    """목록에서 고르지 않고 운용사 이름만 적은 실데이터 점검: 그 이름과 맞는 최근 13F 제출 법인이 하나뿐이면 자동완성에서 고른 것처럼
    manager_hint 로 넘긴다(by='name', diligent/resolve.py). 여럿이거나 없으면 그대로 둔다(조사 에이전트가 운용사 검색으로 찾되, 이름이
    맞는 최근 13F 제출 법인이 여럿이면 하나를 고르지 않고 멈춘다: tools.Investigation._require_entity). 화면에서 시작한 점검은 서버가
    시작 전에 정한다(POST /api/runs: 여럿이면 409, 없으면 422). 이름 찾기가 실패해도 점검은 그대로 시작한다."""
    if mode_of(inv) != "manager" or getattr(inv, "manager_hint", None) or not isinstance(inv.source, SecSource):
        return
    from . import resolve

    try:
        hint = resolve.hint_of(await asyncio.to_thread(resolve.resolve_manager, inv.manager_query))
    except Exception:  # noqa: BLE001
        log.warning("운용사 이름으로 법인을 정하지 못함: %s", inv.manager_query, exc_info=True)
        return
    if hint:
        inv.manager_hint = hint


async def execute(inv: Investigation, backend, rec: Recorder, out_dir: Path, run_id: str | None = None) -> dict:
    run_id = run_id or datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    status, error, failure = "completed", None, None
    before = await plan_snapshot(backend)  # Codex: 실행 앞의 요금제 한도 사용률(5시간 창·주간 창)
    await resolve_by_name(inv)  # 목록에서 고르지 않고 이름만 적었으면, 맞는 최근 13F 제출 법인이 하나일 때 그 법인을 정해 둔다
    if callable(getattr(inv, "opening_events", None)):
        # 13F 가 아닌 자료로 하는 점검: 무엇을 읽었는지(올린 파일의 지문)를 실행 기록 맨 앞에 남긴다. 해시 체인에 들어가므로
        # 실행에 붙여 둔 사본이 나중에 바뀌면 드러난다(diligent/custody.py 의 verify_stored)
        for kind, data in inv.opening_events():
            rec.emit("harness", kind, **data)
    try:
        await run_pipeline(inv, backend, rec.emit)
        if inv.brief is None:
            status = "incomplete"
    except Exception as e:  # 실패도 기록으로 남긴다. 화면에는 담당자가 읽는 사유만, 프로그램 오류 원문은 서버 기록에만
        code = failure_code(e, inv)
        failure = {"code": code, "message": FAILURES[code]}
        status, error = "failed", failure["message"]
        _log_failure(out_dir, run_id, code, e)
        rec.emit("harness", "error", error=error, code=code)
    result = build_result(inv, run_id, backend.name, status, error)
    if failure:
        result["failure"] = failure
    result["model"] = getattr(backend, "model", None)  # 어떤 모델로 돌렸는지 기록(비교 실험의 '같은 모델' 근거)
    # 사용량: 토큰 합계(역할별). Codex 면 실행 앞뒤의 요금제 한도 사용률과 차이(금액 없음, 계정 전체 사용률)
    result["usage"] = usage_section(backend, rec.events, before, await plan_snapshot(backend))
    if callable(getattr(backend, "describe", None)):
        result["backend_detail"] = backend.describe()  # 실행 인자·역할별 모델·추론 노력(비밀 값 없음)
    result["models"] = session_models(rec.events)  # 역할(세션)별로 실제로 쓴 모델. 예: 반대 측만 다른 모델로 돌린 실행
    # 같은 입력·같은 공시의 점검을 다시 쓰기 위한 기록(diligent/reuse.py): 요청 열쇠와 이 점검이 읽은 공시의 지문. 판단은 저장된
    # 문서에서 매번 다시 계산하므로, 이 두 칸은 사람이 보는 기록이다(계산하지 못하면 None).
    result["reuse_key"] = _safe(lambda: reuse.stored_key({"result": result, "events": rec.events}))
    result["data_fingerprint"] = _safe(lambda: reuse.fingerprint_from_result(result))
    if isinstance(backend, blind.BlindBackend):  # 운용사명을 가린 실행: 별칭표(사람이 되돌릴 수 있게)와 누출 점검 결과
        result["blind"] = blind.section(backend.mask)
        result["blind"]["leak_scan"] = _safe(lambda: blind.scan_leaks({"result": result, "events": rec.events}))
    result["integrity"] = rec.integrity()  # 저장하는 실행 기록 전체에 대한 해시 체인(마지막 해시와 이벤트 수)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{run_id}.json").write_text(
        json.dumps({"result": result, "events": rec.events}, ensure_ascii=False, indent=1, default=str),
        encoding="utf-8")
    return result


def _load_run(run_id: str, dirs) -> dict | None:
    for d in dirs:
        p = Path(d) / f"{run_id}.json"
        if p.is_file():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return None
    return None


# ---------------------------------------------------------------- 담당자가 확정한 가정
@dataclass
class ConfirmedAssumptions:
    assumptions: list
    thesis_bias_flags: list = field(default_factory=list)
    from_run: str | None = None  # 저장된 실행에서 가져왔으면 그 실행 번호
    thesis: str | None = None  # 저장된 실행의 선정 논리(명령줄에 선정 논리가 없을 때 쓴다)


def parse_confirmed(obj) -> ConfirmedAssumptions:
    """확정 가정 입력: 가정 목록(submit_assumptions 양식), 또는 저장된 실행 결과(파일 전체나 그 result 부분)."""
    if isinstance(obj, list):
        return ConfirmedAssumptions(obj)
    if isinstance(obj, dict):
        r = obj["result"] if isinstance(obj.get("result"), dict) else obj
        if isinstance(r.get("assumptions"), list):
            return ConfirmedAssumptions(r["assumptions"], r.get("thesis_bias_flags") or [], r.get("run_id"),
                                        (r.get("input") or {}).get("thesis"))
    raise ToolInputError("확정된 가정은 가정 목록(JSON 배열)이거나, assumptions 가 든 저장된 실행 결과여야 합니다.")


def load_confirmed(inv: Investigation, confirmed: ConfirmedAssumptions, staff: dict | None = None) -> None:
    """확정 가정을 검증해 넣는다(submit_assumptions 와 같은 검증). 맞지 않으면 ToolInputError(한국어 사유).
    staff: 담당자가 가정 점검 화면에서 기준을 확인·확정한 기록(staff_confirmation). 주면 수치 기준을 모두 '담당자 확정'으로 남긴다."""
    if staff is None:
        inv.load_confirmed_assumptions(confirmed.assumptions, confirmed.thesis_bias_flags, confirmed.from_run)
    else:
        inv.load_confirmed_assumptions(confirmed.assumptions, confirmed.thesis_bias_flags, confirmed.from_run, staff=staff)


# 담당자가 고칠 수 있는 칸(가정 점검 화면의 '기준 확인·확정'). 지표·비교 방식·문장은 고치지 않는다(문장 속 기준 숫자만 새 값으로 바꾼다).
STAFF_FIELDS = ("threshold", "threshold_high", "importance")
# 문장 속 기준 숫자 뒤에 오는 단위(지표 단위별). 범위(15~25개)의 앞 숫자는 물결표·줄표가 뒤따른다
_TEXT_UNITS = {"%": r"%p?|퍼센트|프로", "개": r"개|종목", "건": r"건", "일": r"일", "분기": r"분기"}
_RANGE_NEXT = r"[~∼〜\-–]\s*\d"
_CONFIRM_NOTE = re.compile(r"\s*\([^()]*담당자[^()]*확인[^()]*\)")  # 에이전트가 제안한 기준에 붙인 '(기준 수치는 담당자 확인 필요)'


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != float("inf")


def _shown(v: float, unit: str) -> float:
    return round(v * 100 if unit == "%" else v, 6)


def _num_text(v: float) -> str:
    return f"{v:.2f}".rstrip("0").rstrip(".")


def _swap_numbers(text, swaps: dict[float, float], unit: str):
    """문장 속 기준 숫자(단위가 붙은 것, 범위의 앞 숫자)를 새 값으로. swaps: {보이는 옛 값: 보이는 새 값}(부호는 그대로 둔다)."""
    if not isinstance(text, str) or not swaps or unit not in _TEXT_UNITS:
        return text
    pattern = re.compile(rf"(?<![\d.])(\d+(?:\.\d+)?)(?=\s*(?:{_TEXT_UNITS[unit]}|{_RANGE_NEXT}))")

    def repl(m):
        new = swaps.get(round(float(m.group(1)), 6))
        return m.group(1) if new is None else _num_text(new)

    return pattern.sub(repl, text)


def staff_confirmation(confirmed: ConfirmedAssumptions, base: list | None, *, reviewer=None,
                       at: str) -> tuple[ConfirmedAssumptions, dict]:
    """담당자가 가정 점검 화면에서 고친 가정 → (문장 속 기준 숫자를 새 값으로 바꾼 가정, 확정 기록 assumptions_source.staff).

    base: 고치기 전 가정(앞선 실행의 가정). 없으면(보관된 실행 등) 바꾼 값·뺀 가정을 세지 않는다(changes·excluded 가 None).
    기준값은 숫자여야 하고 범위 기준은 하한 ≤ 상한이어야 한다. 맞지 않으면 ToolInputError(한국어 사유)."""
    from .analytics import metric_spec
    from .review_log import clean_reviewer
    from .tools import LABEL_MAX

    items = confirmed.assumptions
    if not isinstance(items, list) or not items:
        raise ToolInputError("확정할 가정이 하나 이상 필요합니다.")
    before = {str(a.get("id")): a for a in base or [] if isinstance(a, dict) and a.get("id")}
    out, changes = [], []
    for raw in items:
        if not isinstance(raw, dict):
            raise ToolInputError("가정의 형식이 맞지 않습니다.")
        x = dict(raw)
        aid = str(x.get("id") or "가정")
        measurable = x.get("metric") != "qualitative" and x.get("operator") not in (None, "none")
        if measurable:
            lo, hi = x.get("threshold"), x.get("threshold_high")
            if not _is_num(lo) or (hi is not None and not _is_num(hi)):
                raise ToolInputError(f"{aid}: 기준값은 숫자로 적어 주십시오.")
            if x.get("operator") == "between" and (hi is None or hi < lo):
                raise ToolInputError(f"{aid}: 범위 기준의 하한이 상한보다 클 수 없습니다.")
        old = before.get(aid)
        if old is not None:
            unit = metric_spec(str(x.get("metric")))["unit"]
            swaps = {}
            for f in ("threshold", "threshold_high"):
                a, b = old.get(f), x.get(f)
                if _is_num(a) and _is_num(b) and round(a, 9) != round(b, 9) and (a >= 0) == (b >= 0):
                    swaps[abs(_shown(a, unit))] = abs(_shown(b, unit))
            if swaps and measurable:
                for key in ("statement", "falsifier", "label"):
                    new = _swap_numbers(x.get(key), swaps, unit)
                    if key != "label" or len(" ".join(str(new or "").split())) <= LABEL_MAX:
                        x[key] = new
            for f in STAFF_FIELDS:
                a, b = old.get(f), x.get(f)
                same = (round(a, 9) == round(b, 9)) if _is_num(a) and _is_num(b) else a == b
                if not same and (f == "importance" or measurable):
                    changes.append({"id": aid, "label": x.get("label") or old.get("label"), "field": f, "before": a, "after": b})
        if measurable and isinstance(x.get("statement"), str):  # 담당자가 확정했으니 '(기준 수치는 담당자 확인 필요)' 같은 덧말은 뗀다
            x["statement"] = _CONFIRM_NOTE.sub("", x["statement"]).strip()
        out.append(x)
    ids = {str(x.get("id")) for x in out}
    staff = {"reviewer": clean_reviewer(reviewer), "confirmed_at": at,
             "changes": changes if base is not None else None,
             "excluded": [{"id": i, "label": a.get("label")} for i, a in before.items() if i not in ids] if base is not None else None}
    return ConfirmedAssumptions(out, confirmed.thesis_bias_flags, confirmed.from_run, confirmed.thesis), staff


# ---------------------------------------------------------------- 펀드 모드(등록 펀드·ETF 한 개)
def fund_input(inv: Investigation) -> dict | None:
    """실행 결과 input.fund: 사용자가 넣은 값과 정해진 펀드(시리즈·클래스·등록 법인). 운용사 모드는 None."""
    if mode_of(inv) != "fund":
        return None
    src = inv.source
    s, c = src.fund, src.fund_class
    out = {"query": getattr(inv, "fund_query", None) or src.fund_query, "label": src.fund_label() or None}
    if s is not None:
        out.update({"series_id": s.series_id, "name": s.name, "registrant_name": s.registrant_name,
                    "registrant_cik": s.registrant_cik, "class_id": c.class_id if c else None,
                    "ticker": (c.ticker if c else "") or next((x.ticker for x in s.classes if x.ticker), None)})
    return out


def build_fund_investigation(fund: str, thesis: str | None = None, *, source: str = "sec", fixture_dir: str | Path | None = None,
                             as_of: date | None = None, mandate: dict | None = None,
                             runs_dirs: tuple = ()) -> FundInvestigation:
    """펀드 모드 조사(명령줄·서버가 함께 쓴다). thesis 가 없으면 펀드 투자설명서의 투자목적·주요 투자전략 문구를 쓰고 그 출처를
    thesis_source 에 남긴다. 펀드를 찾을 수 없거나 약속 문구가 없으면 ToolInputError(한국어 사유)."""
    fund = (fund or "").strip()
    if not fund:
        raise ToolInputError("펀드 모드에는 대상 펀드(티커 또는 시리즈 ID)가 필요합니다.")
    src = FundSource.fixture(fixture_dir or FUND_FIXTURE_DIR, fund, as_of) if source == "fixture" else FundSource(fund, as_of=as_of)
    try:
        src.resolve()
    except NportUnsupportedFund as e:  # N-PORT 를 내지 않는 상품(예: SPY): 이름 검색으로도 점검할 수 없으니 대안을 알려 준다
        raise ToolInputError(str(e)) from None
    except NportInputError as e:  # 이름만 주어진 경우: 시리즈는 조사 에이전트가 펀드 검색으로 정한다(약속 문구는 찾을 수 없다)
        if not thesis:
            raise ToolInputError(f"{e} 이름으로 점검하려면 약속 문구나 투자 논리를 함께 넣으세요.") from None
    except SecAccessError as e:
        raise ToolInputError(f"SEC 펀드 목록을 받지 못했습니다(일시적 접근 실패일 수 있음): {e}") from None
    thesis_source: dict = {"kind": "user"}
    if not thesis:
        st = src.strategy()
        if not st:
            why = f"({'; '.join(src.notes)})" if src.notes else ""
            raise ToolInputError(f"펀드의 투자목적·주요 투자전략 문구(투자설명서)를 찾지 못했습니다{why}. 약속 문구나 투자 논리를 직접 "
                                 "넣으세요.")
        thesis = st["text"]
        thesis_source = {k: v for k, v in st.items() if k != "text"}
    return FundInvestigation(source=src, manager_query=src.fund_label() or fund, thesis=thesis, as_of=as_of,
                             mandate=mandate or {}, runs_dirs=runs_dirs, fund_query=fund, thesis_source=thesis_source)


def main(argv: list[str] | None = None, backend=None) -> dict:
    ap = argparse.ArgumentParser(description="DiliGent 실사 실행")
    ap.add_argument("--source", choices=["sec", "fixture"], default="sec")
    ap.add_argument("--fixture-dir", help="가상 데이터 폴더(기본: 운용사 모드 tests/fixtures/dev_manager, 펀드 모드 tests/fixtures/dev_fund)")
    ap.add_argument("--mode", choices=["manager", "fund"], default="manager",
                    help="manager: 위탁운용사(13F·Form ADV), fund: 등록 펀드·ETF 한 개(N-PORT·N-CEN)")
    ap.add_argument("--fund", help="펀드 모드의 대상: 티커, 시리즈 ID(S…), 클래스 ID(C…). 선정 논리를 주지 않으면 투자설명서의 "
                                   "투자목적·주요 투자전략 문구를 쓴다")
    ap.add_argument("--manager", help="운용사 모드의 대상 운용사명(운용사 모드에서 필수)")
    ap.add_argument("--manager-cik", type=int, help="점검할 13F 제출 법인의 CIK(화면에서 목록으로 고른 것과 같다). 이름과 맞는 최근 "
                                                     "13F 제출 법인이 여럿이면 이것으로 정한다")
    ap.add_argument("--manager-crd", type=int, help="그 법인의 투자자문사 등록 번호(CRD, 있으면)")
    ap.add_argument("--holdings-file",
                    help="위탁 계좌 보유내역 CSV(형식: diligent/custody.py, 예: examples/sample_account_holdings.csv). 주면 13F 대신 "
                         "이 파일의 보유내역으로 점검한다. 운용사 단위 자료(Form ADV·IAPD)는 --manager 나 --manager-crd 를 함께 줄 "
                         "때만 SEC 에서 읽는다")
    ap.add_argument("--thesis")
    ap.add_argument("--thesis-file")
    ap.add_argument("--as-of", help="YYYY-MM-DD (과거 시점 분석)")
    ap.add_argument("--mandate", help='JSON, 예: {"max_position_weight":0.1,"allow_options":false}')
    ap.add_argument("--assumptions-file",
                    help="담당자가 확정한 가정: 가정 목록 JSON 또는 저장된 실행 결과 파일. 주면 선정 논리 분해를 건너뛴다")
    ap.add_argument("--out", default="runs")
    ap.add_argument("--fresh", action="store_true",
                    help="같은 입력·같은 공시로 끝난 점검이 있어도 새로 실행한다(주지 않으면 그 점검의 결과를 돌려주고 모델을 부르지 않는다)")
    ap.add_argument("--blind", action="store_true",
                    help="평가용: 모델이 보는 글에서 운용사명·변형, CIK·CRD·SEC 파일 번호, 주소, 핵심 인력 이름을 별칭('운용사 A', "
                         "'CIK-A', '운용역 가')으로 가린다. 보유 종목과 숫자는 그대로. 지난 점검·재사용은 쓰지 않는다(운용사 모드만)")
    ap.add_argument("--blind-terms", default="",
                    help="--blind 에서 함께 가릴 말(쉼표로 구분). 선정 논리에 운용사명을 한글 등 다른 표기로 적었을 때 넣는다")
    a = ap.parse_args(argv)
    if a.blind and a.mode == "fund":
        ap.error("--blind 는 운용사 모드에서만 쓸 수 있습니다.")
    if a.blind and a.holdings_file:
        ap.error("--blind 는 계좌 보유내역 파일 점검(--holdings-file)과 함께 쓸 수 없습니다.")

    confirmed = None
    if a.assumptions_file:
        try:
            confirmed = parse_confirmed(json.loads(Path(a.assumptions_file).read_text(encoding="utf-8")))
        except (OSError, ValueError) as e:
            ap.error(f"확정 가정 파일을 읽을 수 없습니다: {e}")
        except ToolInputError as e:
            ap.error(str(e))
    thesis = a.thesis or (Path(a.thesis_file).read_text(encoding="utf-8") if a.thesis_file else None)
    if not thesis and confirmed and confirmed.thesis:
        thesis = confirmed.thesis
    if a.mode == "fund":  # 등록 펀드 한 개: 선정 논리가 없으면 투자설명서의 약속 문구를 쓴다
        try:
            inv = build_fund_investigation(a.fund or "", thesis, source=a.source, fixture_dir=a.fixture_dir,
                                           as_of=date.fromisoformat(a.as_of) if a.as_of else None,
                                           mandate=json.loads(a.mandate) if a.mandate else {},
                                           runs_dirs=(Path(a.out), DEMO_RUNS))
        except ToolInputError as e:
            ap.error(str(e))
    elif a.holdings_file:  # 올린 위탁 계좌 보유내역 파일로 점검(13F 를 읽지 않는다). 운용사는 주지 않아도 된다
        if not thesis:
            ap.error("선정 논리(--thesis 또는 --thesis-file)가 필요합니다.")
        try:
            book = custody.parse(Path(a.holdings_file).read_bytes(), Path(a.holdings_file).name)
        except OSError as e:
            ap.error(f"계좌 보유내역 파일을 읽을 수 없습니다: {e}")
        except custody.HoldingsFileError as e:
            ap.error(f"계좌 보유내역 파일을 쓸 수 없습니다: {e}")
        firm = None
        if a.manager or a.manager_crd:
            firm = FixtureSource(a.fixture_dir or "tests/fixtures/dev_manager") if a.source == "fixture" else SecSource()
        inv = build_account(book, thesis, manager=a.manager or "", manager_crd=a.manager_crd, firm=firm,
                            as_of=date.fromisoformat(a.as_of) if a.as_of else None,
                            mandate=json.loads(a.mandate) if a.mandate else {})
    else:
        if not a.manager:
            ap.error("운용사 모드에는 운용사명(--manager)이 필요합니다. 펀드·ETF는 --mode fund --fund <티커>로 점검합니다.")
        if not thesis:
            ap.error("선정 논리(--thesis 또는 --thesis-file)가 필요합니다.")
        source = FixtureSource(a.fixture_dir or "tests/fixtures/dev_manager") if a.source == "fixture" else SecSource()
        inv = Investigation(source=source, manager_query=a.manager, thesis=thesis,
                            as_of=date.fromisoformat(a.as_of) if a.as_of else None,
                            mandate=json.loads(a.mandate) if a.mandate else {},
                            runs_dirs=(Path(a.out), DEMO_RUNS),
                            manager_hint={k: v for k, v in (("cik", a.manager_cik), ("crd", a.manager_crd)) if v})
    if confirmed is not None:
        try:
            load_confirmed(inv, confirmed)  # 모델을 부르기 전에 검증한다
        except ToolInputError as e:
            ap.error(str(e))
    if a.mode != "fund" and isinstance(inv.source, SecSource) and not inv.manager_hint:
        # 이름만 준 실데이터 점검: 서버(POST /api/runs)처럼 시작 전에 13F 제출 법인을 정한다. 여럿이면 고르게 하고(--manager-cik),
        # 하나면 그 법인으로, 찾지 못하면 조사 에이전트가 찾는다(이름이 맞는 최근 13F 제출 법인이 여럿이면 에이전트도 고르지 않는다)
        from . import resolve

        res = _safe(lambda: resolve.resolve_manager(a.manager)) or {}
        if res.get("status") == "ambiguous":
            names = "; ".join(f"{c.get('name')} (--manager-cik {c['cik']})" for c in res.get("candidates") or [])
            ap.error(f"{res['message']} 후보: {names}")
        hint = resolve.hint_of(res) if res else None
        if hint:
            inv.manager_hint = hint
    if backend is None:
        backend = make_backend()  # DILIGENT_BACKEND(기본 codex, claude 도 고를 수 있다)
    if a.blind:  # 별칭표를 미리 채우고 선정 논리를 가린 글로 바꾼 뒤, 실행 계층을 감싼다(재사용하지 않는다)
        terms = [t.strip() for t in a.blind_terms.split(",") if t.strip()]
        backend = blind.BlindBackend(backend, blind.prepare(inv, terms))
    # 같은 입력·같은 공시로 끝난 점검(숫자 대조 통과)이 있으면 모델을 부르지 않고 그 결과를 돌려준다(올린 파일로 하는 점검은 다시 쓰지 않는다)
    elif not a.fresh and not a.holdings_file:
        hit = _safe(lambda: asyncio.run(reuse.find_reusable(inv, backend, (Path(a.out), DEMO_RUNS),
                                                            fixture_dir=a.fixture_dir or "tests/fixtures/dev_manager",
                                                            fund_fixture_dir=a.fixture_dir or FUND_FIXTURE_DIR)))
        doc = _load_run(hit["run_id"], (Path(a.out), DEMO_RUNS)) if hit else None
        if doc is not None:
            print(f"{reuse.REUSE_REASON}: run_id={hit['run_id']} ({hit.get('created_at')}, "
                  f"{reuse.basis_text(hit.get('current')) or '기준 공시 같음'}). 새로 실행하려면 --fresh")
            return {**doc["result"], "reused": True, "reuse_reason": reuse.REUSE_REASON}
    rec = Recorder()
    result = asyncio.run(execute(inv, backend, rec, Path(a.out)))
    g = result["grounding"] or {}
    if result.get("blind"):
        print(f"운용사명 가림: {blind.leak_summary(result['blind'].get('leak_scan') or {})}")
    print(f"\nstatus={result['status']} run_id={result['run_id']} "
          f"grounding={ {k: g.get(k) for k in ('numbers_checked', 'numbers_unmatched', 'pass')} }")
    return result


if __name__ == "__main__":
    main()
