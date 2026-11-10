"""실행기: 한 번의 실사 실행(run)을 돌리고 실행 기록·결과를 runs/<run_id>.json 으로 저장한다.

예) uv run python -m diligent.run --source fixture --manager "Sample Value Partners" --thesis-file examples/sample_thesis.txt
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

from .agents import run_pipeline
from .sources import FixtureSource, SecSource
from .tools import Investigation


class Recorder:
    def __init__(self, verbose: bool = True):
        self.t0 = time.monotonic()
        self.events: list[dict] = []
        self.verbose = verbose
        self.listeners = []
        self.meta: dict = {}

    def emit(self, agent: str, kind: str, **data):
        ev = {"t": round(time.monotonic() - self.t0, 2), "agent": agent, "kind": kind, **data}
        self.events.append(ev)
        for fn in self.listeners:
            fn(ev)
        if self.verbose:
            print(_line(ev), flush=True)


def _line(ev: dict) -> str:
    k = ev["kind"]
    head = f"[{ev['t']:7.1f}s] {ev['agent']:<12}"
    if k == "phase":
        return f"\n{head} ===== {ev['title']} ====="
    if k == "text":
        return f"{head} 💬 {ev['text'][:300]}"
    if k == "tool_call":
        return f"{head} 🔧 {ev['tool']}({json.dumps(ev['input'], ensure_ascii=False)[:160]})"
    if k == "tool_result":
        return f"{head} {'✅' if ev['ok'] else '❌'} {ev['tool']} {ev['ms']}ms {'' if ev['ok'] else ev['error'][:200]}"
    if k == "usage":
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
                  "as_of": str(inv.as_of) if inv.as_of else None, "mandate": inv.mandate},
        "assumptions": inv.assumptions,
        "checks": inv.checks,
        "focus": inv.focus,
        "signals": [{k: v for k, v in s.items() if k != "_key"} for s in inv.signals.values()],
        "assessment": inv.assessment,
        "verdicts": inv.verdicts,
        "brief": inv.brief,
        "grounding": inv.grounding,
        "evidence": inv.store.all(),
    }


async def execute(inv: Investigation, backend, rec: Recorder, out_dir: Path, run_id: str | None = None) -> dict:
    run_id = run_id or datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    status, error = "completed", None
    try:
        await run_pipeline(inv, backend, rec.emit)
        if inv.brief is None:
            status = "incomplete"
    except Exception as e:  # 실패도 기록으로 남긴다
        status, error = "failed", f"{type(e).__name__}: {e}"
        rec.emit("harness", "error", error=error)
    result = build_result(inv, run_id, backend.name, status, error)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{run_id}.json").write_text(
        json.dumps({"result": result, "events": rec.events}, ensure_ascii=False, indent=1, default=str),
        encoding="utf-8")
    return result


def main():
    ap = argparse.ArgumentParser(description="DiliGent 실사 실행")
    ap.add_argument("--source", choices=["sec", "fixture"], default="sec")
    ap.add_argument("--fixture-dir", default="tests/fixtures/dev_manager")
    ap.add_argument("--manager", required=True)
    ap.add_argument("--thesis")
    ap.add_argument("--thesis-file")
    ap.add_argument("--as-of", help="YYYY-MM-DD (과거 시점 분석)")
    ap.add_argument("--mandate", help='JSON, 예: {"max_position_weight":0.1,"allow_options":false}')
    ap.add_argument("--out", default="runs")
    a = ap.parse_args()

    thesis = a.thesis or Path(a.thesis_file).read_text(encoding="utf-8")
    source = FixtureSource(a.fixture_dir) if a.source == "fixture" else SecSource()
    inv = Investigation(source=source, manager_query=a.manager, thesis=thesis,
                        as_of=date.fromisoformat(a.as_of) if a.as_of else None,
                        mandate=json.loads(a.mandate) if a.mandate else {})
    from .llm import ClaudeCodeBackend

    rec = Recorder()
    result = asyncio.run(execute(inv, ClaudeCodeBackend(), rec, Path(a.out)))
    print(f"\nstatus={result['status']} run_id={result['run_id']} grounding={result['grounding']}")


if __name__ == "__main__":
    main()
