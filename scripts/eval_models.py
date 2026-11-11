"""여러 GPT 모델(Codex CLI)로 같은 점검을 돌려 비교한다: 운용사 점검(Akre)과 펀드 점검(VOO) 한 건씩, 모델마다.

  uv run python scripts/eval_models.py plan                                   # 무엇을 돌릴지와 지금의 요금제 한도 사용률(모델 호출 없음)
  uv run python scripts/eval_models.py run --models gpt-6.1-sol,gpt-6-astra   # 모델마다 운용사·펀드 점검(모델 호출)
  uv run python scripts/eval_models.py run --models gpt-6-luna --cases fund --effort high
  uv run python scripts/eval_models.py summarize                              # 저장된 실행만으로 다시 집계(모델 호출 없음)

입력(데모 실행과 같게)
- manager: demo_runs/20261111-101456-2d5ed2.json 의 운용사·선정 논리·가이드라인(Akre Capital Management). 가정 분해부터 전 단계.
- fund: demo_runs/20261111-134602-c8d215.json 과 같은 펀드(VOO). 약속 문구는 투자설명서에서 다시 읽고, 데모와 같은 글인지 기록한다.
- 지난 점검은 찾지 않는다(모델마다 같은 조건). 자료는 SEC 캐시만 읽는다(DILIGENT_OFFLINE=1, --online 으로 끈다).

기록(실행마다): 상태, 권고, 수치 대조(확인한 숫자·맞지 않은 숫자), 제출 반려 수(도구별), 재촉 수, 반대 측 판정 분포, 걸린 시간,
토큰(역할별), 요금제 한도 사용률(실행 앞뒤의 5시간 창·주간 창 %, 차이). 금액은 없다(ChatGPT 구독 로그인).
출력: runs/eval_models/<모델>/<실행 번호>.json(실행 전체, 저장소에 올리지 않음), docs/eval/eval_models.json(요약).

요금제 보호: 실행마다 앞서 한도 사용률을 읽는다. 주간 창이 --stop-weekly(기본 95)% 이상이면 남은 실행을 모두 건너뛰고 사유를
남긴다(서비스가 쓸 몫을 남긴다). 5시간 창이 --stop-5h(기본 90)% 이상이면 그 창이 새로 시작될 때까지 기다린 뒤 잇는다(--no-wait 이면
건너뛴다). 한 번에 하나씩 돌린다(사용률 차이를 실행 하나에 귀속하려고. 그래도 같은 시간에 계정의 다른 Codex 작업이 돌면 섞인다).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

MANAGER_BASE = ROOT / "demo_runs" / "20261111-101456-2d5ed2.json"
FUND_BASE = ROOT / "demo_runs" / "20261111-134602-c8d215.json"
RUNS = ROOT / "runs" / "eval_models"
SUMMARY = ROOT / "docs" / "eval" / "eval_models.json"
DEFAULT_MODELS = ("gpt-6.1-sol", "gpt-6-astra", "gpt-6.1-terra", "gpt-6-luna")
CASES = ("manager", "fund")
MANAGERS = 204  # 분기 점검 대상 위탁운용사 수(가정): 1회 점검 값 × 204


def _rel(p: Path) -> str:
    return str(p.resolve().relative_to(ROOT)) if p.resolve().is_relative_to(ROOT) else str(p)


def _safe(model: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", model)


def case_inputs() -> dict:
    m = json.loads(MANAGER_BASE.read_text(encoding="utf-8"))["result"]["input"]
    f = json.loads(FUND_BASE.read_text(encoding="utf-8"))["result"]["input"]
    return {
        "manager": {"base_run": _rel(MANAGER_BASE), "manager": m["manager"], "thesis": m["thesis"], "mandate": m["mandate"] or {},
                    "as_of": m["as_of"]},
        "fund": {"base_run": _rel(FUND_BASE), "fund": (f.get("fund") or {}).get("query") or "VOO", "thesis": f["thesis"],
                 "thesis_source": f.get("thesis_source"), "mandate": f["mandate"] or {}, "as_of": f["as_of"]},
    }


def build_investigation(case: str, spec: dict):
    from datetime import date

    from diligent.run import build_fund_investigation
    from diligent.sources import SecSource
    from diligent.tools import Investigation

    as_of = date.fromisoformat(spec["as_of"]) if spec.get("as_of") else None
    if case == "manager":
        return Investigation(source=SecSource(), manager_query=spec["manager"], thesis=spec["thesis"], as_of=as_of,
                             mandate=spec["mandate"], runs_dirs=())
    return build_fund_investigation(spec["fund"], None, source="sec", as_of=as_of, mandate=spec["mandate"], runs_dirs=())


# ---------------------------------------------------------------- 실행 한 건 요약(저장된 실행 파일만 읽는다)
def summarize_run(result: dict, events: list[dict]) -> dict:
    g = result.get("grounding") or {}
    results = [e for e in events if e.get("kind") == "tool_result"]
    rejected = Counter(e["tool"] for e in results if not e.get("ok") and str(e.get("tool", "")).startswith("submit_"))
    tool_errors = Counter(e["tool"] for e in results if not e.get("ok") and not str(e.get("tool", "")).startswith("submit_"))
    verdicts = Counter(v.get("verdict") for v in (result.get("verdicts") or {}).get("verdicts") or [])
    usage = result.get("usage") or {}
    from diligent import pricing

    est = usage.get("api_estimate") or pricing.estimate([e for e in events if e.get("kind") == "usage"])
    return {
        "run_id": result.get("run_id"), "status": result.get("status"), "error": result.get("error"),
        "recommendation": ((result.get("brief") or {}).get("overall") or {}).get("recommendation"),
        "headline": ((result.get("brief") or {}).get("overall") or {}).get("headline"),
        "grounding": {k: g.get(k) for k in ("numbers_checked", "numbers_unmatched", "pass")},
        "submit_rejections": sum(rejected.values()), "submit_rejections_by_tool": dict(rejected),
        "tool_errors": sum(tool_errors.values()), "tool_errors_by_tool": dict(tool_errors),
        "nudges": sum(1 for e in events if e.get("kind") == "nudge"),
        "tool_calls": sum(1 for e in events if e.get("kind") == "tool_call"),
        "redteam_verdicts": dict(verdicts),
        "assumptions": len(result.get("assumptions") or []), "signals": len(result.get("signals") or []),
        "judgments": len((result.get("assessment") or {}).get("judgments") or []),
        "duration_s": events[-1].get("t") if events else None,
        "models": result.get("models"),
        "tokens": usage.get("tokens"), "tokens_by_agent": usage.get("by_agent"),
        "plan": usage.get("plan"),
        # API 키로 돌렸다면의 정가 환산 추정(공식 가격표에 있는 모델만, diligent/pricing.py)
        "api_estimate": {k: est.get(k) for k in ("usd", "usd_upper", "usd_if_reasoning_separate", "turns_over_272k",
                                                 "unpriced_models", "no_long_context_price")},
    }


def _pct_delta(run: dict, window: str):
    d = (((run.get("plan") or {}).get("delta") or {}).get(window) or {})
    return d.get("used_percent_delta")


def model_headline(runs: dict[str, dict]) -> str:
    """'1회 점검 = 5시간 한도의 X%p, 주간 한도의 Y%p'(실행마다 잰 차이의 평균). 잴 수 없으면 그렇다고 적는다(추정하지 않는다)."""
    done = {c: r for c, r in runs.items() if r.get("status") == "completed"}
    if not done:
        return "완료된 점검 없음"
    p = [_pct_delta(r, "primary") for r in done.values()]
    s = [_pct_delta(r, "secondary") for r in done.values()]
    if any(x is None for x in p + s):
        return "요금제 한도 사용률을 잴 수 없었다(토큰만 기록). 사유는 실행별 plan.delta.note"
    detail = ", ".join(f"{'운용사' if c == 'manager' else '펀드'} {_pct_delta(r, 'primary')}%p/{_pct_delta(r, 'secondary')}%p"
                       for c, r in done.items())
    return (f"1회 점검 = 5시간 한도의 {sum(p) / len(p):.1f}%p, 주간 한도의 {sum(s) / len(s):.1f}%p "
            f"(실행 {len(done)}건 평균, {detail}. 사용률은 정수 %라 1%p 미만은 0으로 나온다)")


def _runs_per_window(delta) -> int | None:
    return int(100 // delta) if isinstance(delta, (int, float)) and delta > 0 else None


def model_projection(runs: dict[str, dict]) -> dict:
    """모델 하나: 점검 1건의 API 정가 환산 추정과 요금제 한도(창 하나에 들어가는 점검 수), 위탁운용사 204곳 분기 점검 추정."""
    per_case = {}
    for case, r in runs.items():
        if r.get("status") != "completed":
            continue
        est = r.get("api_estimate") or {}
        d5, dw = _pct_delta(r, "primary"), _pct_delta(r, "secondary")
        per_case[case] = {"api_usd": est.get("usd"), "api_usd_upper": est.get("usd_upper"),
                          "unpriced": est.get("unpriced_models"), "duration_s": r.get("duration_s"),
                          "plan_5h_delta": d5, "plan_weekly_delta": dw,
                          "runs_per_5h_window": _runs_per_window(d5), "runs_per_weekly_window": _runs_per_window(dw)}
    out: dict = {"per_case": per_case}
    m = per_case.get("manager")
    if m:
        dur = m.get("duration_s")
        out["managers_204"] = {
            "basis": f"운용사 점검(Akre) 1건의 측정값 × {MANAGERS}(한 번에 하나씩 돌린다고 보고 시간도 그대로 곱함)",
            "api_usd": round(m["api_usd"] * MANAGERS, 2) if isinstance(m.get("api_usd"), (int, float)) else None,
            "hours": round(dur * MANAGERS / 3600, 1) if isinstance(dur, (int, float)) else None,
            "weekly_windows": round(m["plan_weekly_delta"] * MANAGERS / 100, 1)
            if isinstance(m.get("plan_weekly_delta"), (int, float)) else None,
        }
    return out


def cost_line(model: str, runs: dict[str, dict]) -> str:
    """'API 키로 돌렸다면 약 $X (정가 환산)' 문장(점검별). 가격표에 없으면 '공식 가격 없음'."""
    parts = []
    for case in CASES:
        r = runs.get(case)
        if not r or r.get("status") != "completed":
            continue
        est = r.get("api_estimate") or {}
        label = "운용사" if case == "manager" else "펀드"
        if est.get("usd") is None:
            parts.append(f"{label}: 공식 가격 없음")
        else:
            parts.append(f"{label}: API 키로 돌렸다면 약 ${est['usd']:.2f} (정가 환산)")
    return " / ".join(parts) or "완료된 점검 없음"


def build_summary(doc: dict) -> dict:
    for m in doc["models"]:
        m["headline"] = model_headline(m["runs"])
        m["cost_line"] = cost_line(m["model"], m["runs"])
        m["projection"] = model_projection(m["runs"])
    from diligent import pricing

    doc["api_prices"] = pricing.table()  # 금액을 다시 계산할 수 있게 가격표와 출처 날짜를 함께 둔다
    doc["claude_baseline_cost"] = {"manager": {"run": "demo_runs/20261111-101456-2d5ed2.json", "usd_list_price": 1.32},
                                   "fund": {"run": "demo_runs/20261111-134602-c8d215.json", "usd_list_price": 1.59},
                                   "basis": "Claude Opus 5.5 정가 환산(SDK 보고)"}
    doc["updated_at"] = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    return doc


def _load_summary() -> dict:
    if SUMMARY.exists():
        return json.loads(SUMMARY.read_text(encoding="utf-8"))
    return {"name": "eval_models", "cases": case_inputs(), "models": []}


def _save(doc: dict) -> None:
    SUMMARY.parent.mkdir(parents=True, exist_ok=True)
    SUMMARY.write_text(json.dumps(build_summary(doc), ensure_ascii=False, indent=1, default=str), encoding="utf-8")


def _model_entry(doc: dict, model: str, effort: str) -> dict:
    for m in doc["models"]:
        if m["model"] == model and m.get("reasoning_effort") == effort:
            return m
    m = {"model": model, "reasoning_effort": effort, "runs": {}}
    doc["models"].append(m)
    return m


# ---------------------------------------------------------------- 실행
def _over_limit(snap: dict | None, stop_5h: float, stop_weekly: float) -> str | None:
    if not snap:
        return None
    p, s = (snap.get("primary") or {}).get("used_percent"), (snap.get("secondary") or {}).get("used_percent")
    if isinstance(p, (int, float)) and p >= stop_5h:
        return f"5시간 창 사용률 {p}% ≥ {stop_5h}%(재설정 {snap['primary'].get('resets_at')})"
    if isinstance(s, (int, float)) and s >= stop_weekly:
        return f"주간 창 사용률 {s}% ≥ {stop_weekly}%(재설정 {snap['secondary'].get('resets_at')})"
    return None


def _weekly_over(snap: dict | None, stop_weekly: float) -> bool:
    s = ((snap or {}).get("secondary") or {}).get("used_percent")
    return isinstance(s, (int, float)) and s >= stop_weekly


class WeeklyLimit(Exception):
    """주간 창이 보호선에 닿음: 남은 실행을 모두 건너뛴다."""


async def _guard(backend, stop_5h: float, stop_weekly: float, wait: bool) -> dict | None:
    """실행 전 요금제 보호. 주간 창이 넘으면 WeeklyLimit, 5시간 창이 넘으면 그 창이 새로 시작될 때까지 기다린다(wait)."""
    from diligent.backends import plan_snapshot

    while True:
        snap = await plan_snapshot(backend)
        why = _over_limit(snap, stop_5h, stop_weekly)
        if not why:
            return snap
        if _weekly_over(snap, stop_weekly):
            raise WeeklyLimit(why)
        if not wait:
            raise RuntimeError(f"요금제 보호로 건너뜀: {why}")
        resets = ((snap or {}).get("primary") or {}).get("resets_at_unix")
        delay = max(60.0, min(5 * 3600.0, (resets or time.time() + 600) - time.time() + 30))
        print(f"요금제 보호: {why}. {int(delay)}초 기다린다.", flush=True)
        await asyncio.sleep(delay)


async def run_case(model: str, effort: str, case: str, spec: dict, *, stop_5h: float, stop_weekly: float,
                   wait: bool = True) -> dict:
    from diligent.codex_backend import CodexBackend
    from diligent.run import Recorder, execute

    backend = CodexBackend(model=model, effort=effort)
    await _guard(backend, stop_5h, stop_weekly, wait)
    out_dir = RUNS / _safe(model)
    rec = Recorder(verbose=True)
    inv = await asyncio.to_thread(build_investigation, case, spec)
    note = None
    if case == "fund" and inv.thesis != spec["thesis"]:
        note = "투자설명서에서 다시 읽은 약속 문구가 데모 실행과 다르다"
    t0 = time.monotonic()
    result = await execute(inv, backend, rec, out_dir)  # result["usage"]: 토큰과 실행 앞뒤의 요금제 한도 사용률(run.execute 가 잰다)
    result["eval"] = {"case": case, "base_run": spec["base_run"], "codex": backend.describe(), "wall_s": round(time.monotonic() - t0, 1),
                      "offline": os.environ.get("DILIGENT_OFFLINE") == "1", "input_note": note}
    path = out_dir / f"{result['run_id']}.json"
    path.write_text(json.dumps({"result": result, "events": rec.events}, ensure_ascii=False, indent=1, default=str),
                    encoding="utf-8")
    row = summarize_run(result, rec.events)
    row.update({"path": _rel(path), "wall_s": result["eval"]["wall_s"], "input_note": note})
    return row


def _preload() -> None:
    """돌리는 동안 저장소의 코드가 고쳐져도 반쯤 고친 모듈을 불러오지 않게, 쓰는 모듈을 처음에 모두 불러 둔다."""
    import diligent.backends  # noqa: F401
    import diligent.codex_backend  # noqa: F401
    import diligent.fund_review  # noqa: F401
    import diligent.fund_source  # noqa: F401
    import diligent.run  # noqa: F401
    import diligent.sources  # noqa: F401


async def cmd_run(a) -> None:
    if not a.online:
        os.environ["DILIGENT_OFFLINE"] = "1"
    os.chdir(ROOT)
    _preload()
    specs = case_inputs()
    doc = _load_summary()
    doc["cases"] = specs
    stopped = None
    for model in [m.strip() for m in a.models.split(",") if m.strip()]:
        entry = _model_entry(doc, model, a.effort)
        for case in [c.strip() for c in a.cases.split(",") if c.strip()]:
            print(f"\n=== {model} ({a.effort}) · {case} ===", flush=True)
            if a.skip_done and (entry["runs"].get(case) or {}).get("status") == "completed":
                print("이미 끝난 결과가 있어 건너뛴다(--skip-done).", flush=True)
                continue
            if stopped:
                row = {"status": "skipped", "error": f"요금제 보호로 건너뜀: {stopped}"}
            else:
                try:
                    row = await run_case(model, a.effort, case, specs[case], stop_5h=a.stop_5h, stop_weekly=a.stop_weekly,
                                         wait=not a.no_wait)
                except WeeklyLimit as e:
                    stopped = str(e)
                    row = {"status": "skipped", "error": f"요금제 보호로 건너뜀: {stopped}"}
                except Exception as e:  # noqa: BLE001 - 한 건이 실패해도 나머지를 돌린다
                    row = {"status": "failed", "error": f"{type(e).__name__}: {e}"}
            if row.get("status") == "skipped" and (entry["runs"].get(case) or {}).get("status") == "completed":
                continue  # 앞서 끝난 결과를 건너뜀 기록으로 덮지 않는다
            entry["runs"][case] = row
            _save(doc)
            print(f"→ {row.get('status')} 권고={row.get('recommendation')} 대조={row.get('grounding')} "
                  f"반려={row.get('submit_rejections')} 시간={row.get('duration_s')}s", flush=True)
            if row.get("status") == "skipped":
                print(row["error"], flush=True)
    print(f"\n요약: {_rel(SUMMARY)}")


def claude_reference() -> dict:
    """비교 기준: 데모 실행(Claude Opus 5.5)의 같은 항목. 토큰은 기록에서 더하고, 금액은 정가 환산(Claude 기록에만 있다)."""
    from diligent.codex_backend import run_usage

    out = {}
    for case, base in (("manager", MANAGER_BASE), ("fund", FUND_BASE)):
        doc = json.loads(base.read_text(encoding="utf-8"))
        row = summarize_run({**doc["result"], "usage": run_usage(doc["events"])}, doc["events"])
        usage = [e for e in doc["events"] if e.get("kind") == "usage"]
        # Claude 기록의 input_tokens 는 캐시를 뺀 값이다. OpenAI 기준(입력에 캐시분 포함)과 맞추려고 캐시 읽기·쓰기를 더한다
        row["tokens"] = {"input_tokens": sum((u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0)
                                             + (u.get("cache_creation_input_tokens") or 0) for u in usage),
                         "cached_input_tokens": sum(u.get("cache_read_input_tokens") or 0 for u in usage),
                         "output_tokens": sum(u.get("output_tokens") or 0 for u in usage)}
        costs = [e.get("cost_usd_list_price") for e in usage]
        row["cost_usd_list_price"] = round(sum(costs), 4) if costs and all(c is not None for c in costs) else None
        row["model"] = doc["result"].get("model")
        row["path"] = _rel(base)
        out[case] = row
    return out


def _cell_tokens(t: dict | None) -> str:
    if not t or t.get("input_tokens") is None:
        return "—"
    return f"{t['input_tokens'] / 1e4:.1f}만/{(t.get('output_tokens') or 0) / 1e4:.1f}만"


def _cell_plan(row: dict) -> str:
    d = ((row.get("plan") or {}).get("delta") or {})
    p, w = (d.get("primary") or {}).get("used_percent_delta"), (d.get("secondary") or {}).get("used_percent_delta")
    return "—" if p is None and w is None else f"+{p}%p / +{w}%p"


def _cell_verdicts(v: dict | None) -> str:
    short = {"UPHOLD": "유지", "DOWNGRADE": "하향", "DISMISS": "기각", "NEEDS_MORE": "추가 확인", "REINSTATE": "되살림"}
    return " ".join(f"{short.get(k, k)} {n}" for k, n in (v or {}).items()) or "—"


def table(doc: dict) -> str:
    """비교표(Markdown). 권고는 Claude 데모 실행과 같으면 '같음'을 붙인다."""
    ref = doc.get("reference") or {}
    rec_word = {"MAINTAIN": "유지", "WATCH": "관찰", "REVIEW": "심층 점검"}
    head = ("| 모델 | 점검 | 상태 | 권고(Claude 대비) | 숫자 대조 확인/불일치 | 제출 반려 | 반대 측 판정 | 시간 | 토큰 입력/출력 | "
            "API 정가 환산(추정) | 5시간/주간 한도 |\n|---|---|---|---|---|---|---|---|---|---|---|")
    lines = [head]

    def money(row: dict) -> str:
        if row.get("cost_usd_list_price") is not None:  # Claude: SDK 가 보고한 정가 환산
            return f"${row['cost_usd_list_price']:.2f}(정가)"
        est = row.get("api_estimate") or {}
        if est.get("unpriced_models"):
            return "공식 가격 없음"
        if est.get("usd") is None:
            return "—"
        flag = f", 272K 초과 턴 있음(상한 ${est['usd_upper']:.2f})" if est.get("turns_over_272k") and est.get("usd_upper") else ""
        return f"약 ${est['usd']:.2f}{flag}"

    def line(model: str, case: str, row: dict, ref_row: dict | None) -> str:
        g = row.get("grounding") or {}
        rec = row.get("recommendation")
        same = "" if not ref_row or not rec else (" (같음)" if rec == ref_row.get("recommendation") else " (다름)")
        dur = row.get("duration_s")
        return (f"| {model} | {'운용사 Akre' if case == 'manager' else '펀드 VOO'} | {row.get('status')} | "
                f"{rec_word.get(rec, rec or '—')}{same} | {g.get('numbers_checked', '—')}/{g.get('numbers_unmatched', '—')} | "
                f"{row.get('submit_rejections', '—')} | {_cell_verdicts(row.get('redteam_verdicts'))} | "
                f"{f'{int(dur // 60)}분 {int(dur % 60)}초' if isinstance(dur, (int, float)) else '—'} | {_cell_tokens(row.get('tokens'))} | "
                f"{money(row)} | {_cell_plan(row)} |")

    for case in CASES:
        if case in ref:
            r = ref[case]
            lines.append(line(f"(기준) {r.get('model')}", case, r, None))
    for m in doc["models"]:
        for case in CASES:
            if case in m["runs"]:
                lines.append(line(m["model"], case, m["runs"][case], ref.get(case)))
    return "\n".join(lines)


def projection_table(doc: dict) -> str:
    """모델별: 점검 1건의 API 정가 환산 추정, 창 하나에 들어가는 점검 수, 위탁운용사 204곳 분기 점검 추정."""
    lines = ["| 모델 | 운용사 1건 API 추정 | 펀드 1건 API 추정 | 5시간 창당 점검 수 | 주간 창당 점검 수 | 204곳 API 추정 | 204곳 시간 | "
             "204곳에 드는 주간 창 |", "|---|---|---|---|---|---|---|---|"]
    ref = doc.get("reference") or {}
    if ref.get("manager"):
        r = ref["manager"]
        usd, dur = r.get("cost_usd_list_price"), r.get("duration_s")
        fund = (ref.get("fund") or {}).get("cost_usd_list_price")
        lines.append(f"| (기준) {r.get('model')} | ${usd:.2f}(정가) | {f'${fund:.2f}(정가)' if fund is not None else '—'} | — | — | "
                     f"${usd * MANAGERS:,.0f}(정가) | {dur * MANAGERS / 3600:.1f}시간 | — |")

    def usd_cell(c: dict | None) -> str:
        if not c:
            return "—"
        if c.get("unpriced"):
            return "공식 가격 없음"
        return f"약 ${c['api_usd']:.2f}" if isinstance(c.get("api_usd"), (int, float)) else "—"

    def n_cell(v) -> str:
        return f"약 {v}건" if v else "—"

    for m in doc["models"]:
        pj = m.get("projection") or model_projection(m["runs"])
        pc, big = pj.get("per_case") or {}, pj.get("managers_204") or {}
        mg, fd = pc.get("manager"), pc.get("fund")
        per5 = min([c["runs_per_5h_window"] for c in pc.values() if c.get("runs_per_5h_window")] or [0]) or None
        perw = min([c["runs_per_weekly_window"] for c in pc.values() if c.get("runs_per_weekly_window")] or [0]) or None
        if isinstance(big.get("api_usd"), (int, float)):
            api204 = f"약 ${big['api_usd']:,.0f}"
        else:
            api204 = "공식 가격 없음" if mg and mg.get("unpriced") else "—"
        hours = f"{big['hours']}시간" if big.get("hours") else "—"
        weeks = f"약 {big['weekly_windows']}개" if big.get("weekly_windows") else "—"
        lines.append(f"| {m['model']} | {usd_cell(mg)} | {usd_cell(fd)} | {n_cell(per5)} | {n_cell(perw)} | {api204} | "
                     f"{hours} | {weeks} |")
    return "\n".join(lines)


def refresh(doc: dict) -> dict:
    """저장된 실행 파일로 각 행을 다시 요약한다(모델 호출 없음). 요약 방식이 바뀌어도 숫자를 다시 낼 수 있다."""
    for m in doc["models"]:
        for case, row in list(m["runs"].items()):
            path = ROOT / row["path"] if row.get("path") else None
            if path and path.exists():
                saved = json.loads(path.read_text(encoding="utf-8"))
                m["runs"][case] = {**row, **summarize_run(saved["result"], saved["events"])}
    return doc


def cmd_table(_a) -> None:
    doc = refresh(_load_summary())
    doc["reference"] = claude_reference()
    _save(doc)
    doc = _load_summary()
    print(table(doc))
    print()
    print(projection_table(doc))


def cmd_summarize(_a) -> None:
    doc = refresh(_load_summary())
    _save(doc)
    for m in doc["models"]:
        print(f"{m['model']} ({m['reasoning_effort']}): {m['headline']}")


async def cmd_plan(a) -> None:
    from diligent import codex_appserver

    specs = case_inputs()
    snap = await codex_appserver.read_plan_usage()
    print("케이스:", {k: v["base_run"] for k, v in specs.items()})
    print("모델:", a.models, "추론 노력:", a.effort, "케이스:", a.cases)
    print("지금 요금제 한도 사용률:", json.dumps(snap, ensure_ascii=False))
    why = _over_limit(snap, a.stop_5h, a.stop_weekly)
    print("요금제 보호:", why or "통과")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="GPT 모델별 DiliGent 점검 비교(Codex CLI)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("plan", "run"):
        p = sub.add_parser(name)
        p.add_argument("--models", default=",".join(DEFAULT_MODELS))
        p.add_argument("--effort", default=os.environ.get("DILIGENT_CODEX_EFFORT") or "medium")
        p.add_argument("--cases", default=",".join(CASES))
        p.add_argument("--stop-5h", type=float, default=90.0)
        p.add_argument("--stop-weekly", type=float, default=95.0)
        p.add_argument("--online", action="store_true", help="SEC 캐시 밖의 자료도 받는다(기본은 캐시만)")
        p.add_argument("--no-wait", action="store_true", help="5시간 창이 보호선을 넘으면 기다리지 않고 건너뛴다")
        p.add_argument("--skip-done", action="store_true", help="요약에 이미 끝난(completed) 결과가 있는 모델·케이스는 건너뛴다")
    sub.add_parser("summarize")
    sub.add_parser("table", help="비교표(Markdown)를 찍고, Claude 데모 실행 기준값을 요약에 넣는다(모델 호출 없음)")
    a = ap.parse_args(argv)
    if a.cmd == "run":
        asyncio.run(cmd_run(a))
    elif a.cmd == "plan":
        asyncio.run(cmd_plan(a))
    elif a.cmd == "table":
        cmd_table(a)
    else:
        cmd_summarize(a)


if __name__ == "__main__":
    main()
