"""실행기: 한 번의 실사 실행(run)을 돌리고 실행 기록·결과를 runs/<run_id>.json 으로 저장한다.

예) uv run python -m diligent.run --source fixture --manager "Sample Value Partners" --thesis-file examples/sample_thesis.txt
    담당자가 확정한 가정으로 다시 점검: --assumptions-file runs/<앞선 실행>.json (선정 논리 분해를 건너뛴다)
    등록 펀드·ETF 한 개(펀드 모드): --mode fund --fund ARKK (선정 논리가 없으면 투자설명서의 투자목적·주요 투자전략 문구를 쓴다)
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import time
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

from . import reuse
from .agents import mode_of, run_pipeline, skills_used
from .backends import make_backend, plan_snapshot, usage_section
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
    return f"{head} {k} {json.dumps({x: y for x, y in ev.items() if x not in ('t', 'agent', 'kind')}, ensure_ascii=False)[:200]}"


def build_result(inv: Investigation, run_id: str, backend_name: str, status: str, error: str | None) -> dict:
    return {
        "run_id": run_id,
        "created_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "status": status,
        "error": error,
        "backend": backend_name,
        "source": {"name": inv.source.name, "synthetic": inv.source.synthetic},
        "input": {"manager": inv.manager_query, "thesis": inv.thesis,
                  "as_of": str(inv.as_of) if inv.as_of else None, "mandate": inv.mandate,
                  # 점검 모드(manager: 위탁운용사, fund: 등록 펀드 한 개), 펀드 모드의 대상 펀드와 약속 문구(선정 논리)의 출처
                  "mode": mode_of(inv), "fund": fund_input(inv), "thesis_source": getattr(inv, "thesis_source", None),
                  "manager_hint": getattr(inv, "manager_hint", None) or None},  # 자동완성에서 고른 법인 번호(있으면)
        "assumptions_source": inv.assumptions_source,
        "assumptions": inv.assumptions,
        "thesis_bias_flags": inv.thesis_bias_flags,
        "checks": inv.checks,
        "focus": inv.focus,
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


async def execute(inv: Investigation, backend, rec: Recorder, out_dir: Path, run_id: str | None = None) -> dict:
    run_id = run_id or datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    status, error = "completed", None
    before = await plan_snapshot(backend)  # Codex: 실행 앞의 요금제 한도 사용률(5시간 창·주간 창)
    try:
        await run_pipeline(inv, backend, rec.emit)
        if inv.brief is None:
            status = "incomplete"
    except Exception as e:  # 실패도 기록으로 남긴다
        status, error = "failed", f"{type(e).__name__}: {e}"
        rec.emit("harness", "error", error=error)
    result = build_result(inv, run_id, backend.name, status, error)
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


def load_confirmed(inv: Investigation, confirmed: ConfirmedAssumptions) -> None:
    """확정 가정을 검증해 넣는다(submit_assumptions 와 같은 검증). 맞지 않으면 ToolInputError(한국어 사유)."""
    inv.load_confirmed_assumptions(confirmed.assumptions, confirmed.thesis_bias_flags, confirmed.from_run)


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
    ap.add_argument("--thesis")
    ap.add_argument("--thesis-file")
    ap.add_argument("--as-of", help="YYYY-MM-DD (과거 시점 분석)")
    ap.add_argument("--mandate", help='JSON, 예: {"max_position_weight":0.1,"allow_options":false}')
    ap.add_argument("--assumptions-file",
                    help="담당자가 확정한 가정: 가정 목록 JSON 또는 저장된 실행 결과 파일. 주면 선정 논리 분해를 건너뛴다")
    ap.add_argument("--out", default="runs")
    ap.add_argument("--fresh", action="store_true",
                    help="같은 입력·같은 공시로 끝난 점검이 있어도 새로 실행한다(주지 않으면 그 점검의 결과를 돌려주고 모델을 부르지 않는다)")
    a = ap.parse_args(argv)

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
    else:
        if not a.manager:
            ap.error("운용사 모드에는 운용사명(--manager)이 필요합니다. 펀드·ETF는 --mode fund --fund <티커>로 점검합니다.")
        if not thesis:
            ap.error("선정 논리(--thesis 또는 --thesis-file)가 필요합니다.")
        source = FixtureSource(a.fixture_dir or "tests/fixtures/dev_manager") if a.source == "fixture" else SecSource()
        inv = Investigation(source=source, manager_query=a.manager, thesis=thesis,
                            as_of=date.fromisoformat(a.as_of) if a.as_of else None,
                            mandate=json.loads(a.mandate) if a.mandate else {},
                            runs_dirs=(Path(a.out), DEMO_RUNS))
    if confirmed is not None:
        try:
            load_confirmed(inv, confirmed)  # 모델을 부르기 전에 검증한다
        except ToolInputError as e:
            ap.error(str(e))
    if backend is None:
        backend = make_backend()  # DILIGENT_BACKEND(기본 codex, claude 도 고를 수 있다)
    if not a.fresh:  # 같은 입력·같은 공시로 끝난 점검(숫자 대조 통과)이 있으면 모델을 부르지 않고 그 결과를 돌려준다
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
    print(f"\nstatus={result['status']} run_id={result['run_id']} "
          f"grounding={ {k: g.get(k) for k in ('numbers_checked', 'numbers_unmatched', 'pass')} }")
    return result


if __name__ == "__main__":
    main()
