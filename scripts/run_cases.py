"""여러 점검을 한꺼번에 돌리고(run), 결과를 비교표로 모은다(summarize).

  uv run python scripts/run_cases.py run docs/eval/cases/akre_point_in_time.json --jobs 2
  uv run python scripts/run_cases.py summarize docs/eval/cases/akre_point_in_time.json

케이스 파일(JSON):
  {"name": "...", "description": "...",
   "defaults": {"source": "sec", "manager": "...", "thesis_file": "...", "mandate": {...}, "assumptions_file": null},
   "cases": [{"id": "asof-2025-05-20", "as_of": "2025-05-20"}, ...]}
케이스마다 defaults 를 덮어쓸 수 있다. 실행은 `python -m diligent.run` 을 그대로 부르므로 화면에서 시작한 실행과 같은 경로를 탄다.
"blind": true 면 운용사명을 가린 실행(--blind), "blind_terms": ["아크레", ...] 는 함께 가릴 한글 표기 등(--blind-terms).
결과: docs/eval/<name>.runs.json(케이스 → 실행 번호), docs/eval/<name>.json(비교표). 로그는 runs/logs/<name>/ (저장소에 올리지 않음).
요약은 저장된 실행 파일만 읽는다(모델 호출 없음).
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import os
import re
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REUSE_REASON = "같은 입력·같은 공시로 이미 끝난 점검"  # diligent.reuse.REUSE_REASON(실행기가 이 말로 시작하는 줄을 찍는다)
# archive: 대체된 옛 실행, eval: 반복 실험처럼 화면 목록에 올리지 않는 실행(둘 다 지난 점검 조회에서 빠진다)
RUN_DIRS = [ROOT / "runs", ROOT / "demo_runs", ROOT / "runs" / "archive", ROOT / "runs" / "eval"]


def _load_cases(path: Path) -> dict:
    spec = json.loads(path.read_text(encoding="utf-8"))
    spec.setdefault("name", path.stem)
    return spec


def _case_args(defaults: dict, case: dict) -> tuple[dict, list[str]]:
    c = {**defaults, **case}
    args = [sys.executable, "-m", "diligent.run", "--source", c.get("source", "sec"), "--manager", c["manager"]]
    if c.get("thesis_file"):
        args += ["--thesis-file", c["thesis_file"]]
    elif c.get("thesis"):
        args += ["--thesis", c["thesis"]]
    if c.get("mandate"):
        args += ["--mandate", json.dumps(c["mandate"], ensure_ascii=False)]
    if c.get("as_of"):
        args += ["--as-of", c["as_of"]]
    if c.get("assumptions_file"):
        args += ["--assumptions-file", c["assumptions_file"]]
    if c.get("source") == "fixture" and c.get("fixture_dir"):
        args += ["--fixture-dir", c["fixture_dir"]]
    if c.get("out"):  # 실행 결과 폴더(지난 점검도 이 폴더와 demo_runs 에서만 찾는다)
        args += ["--out", c["out"]]
    if c.get("blind"):  # 운용사명을 가린 평가용 실행(diligent/blind.py)
        args += ["--blind"]
        if c.get("blind_terms"):
            args += ["--blind-terms", ",".join(c["blind_terms"])]
    return c, args


def _run_one(name: str, case: dict, args: list[str]) -> dict:
    log_dir = ROOT / "runs" / "logs" / name
    log_dir.mkdir(parents=True, exist_ok=True)
    log = log_dir / f"{case['id']}.log"
    t0 = time.monotonic()
    env = dict(os.environ, PYTHONPATH=str(ROOT))
    with log.open("w", encoding="utf-8") as fh:
        proc = subprocess.run(args, cwd=ROOT, stdout=fh, stderr=subprocess.STDOUT, env=env)
    text = log.read_text(encoding="utf-8", errors="replace")
    m = re.findall(r"status=(\w+) run_id=([\w-]+)", text)
    status, run_id = (m[-1] if m else (None, None))
    reused = re.search(r"^" + re.escape(REUSE_REASON) + r": run_id=([\w-]+)", text, re.M) if not m else None
    if reused:  # 같은 입력·같은 공시로 이미 끝난 점검을 돌려받음(모델 호출 없음)
        status, run_id = "completed", reused.group(1)
    out = {"id": case["id"], "run_id": run_id, "status": status, "returncode": proc.returncode,
           "seconds": round(time.monotonic() - t0, 1), "log": str(log.relative_to(ROOT))}
    if reused:
        out["reused"] = True
    return out


def cmd_run(spec_path: Path, jobs: int, only: list[str] | None, out_dir: str | None = None) -> None:
    spec = _load_cases(spec_path)
    name, defaults = spec["name"], spec.get("defaults", {})
    if out_dir:
        defaults = {**defaults, "out": out_dir}
    out = ROOT / "docs" / "eval" / f"{name}.runs.json"
    done = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {"name": name, "runs": {}}
    todo = [c for c in spec["cases"] if (not only or c["id"] in only)]
    print(f"{name}: {len(todo)}건 실행 (동시 {jobs})", flush=True)
    with cf.ThreadPoolExecutor(max_workers=jobs) as ex:
        futs = {}
        for c in todo:
            merged, args = _case_args(defaults, c)
            futs[ex.submit(_run_one, name, c, args)] = merged
        for f in cf.as_completed(futs):
            r = f.result()
            r["input"] = {k: futs[f].get(k) for k in ("manager", "as_of", "source", "thesis_file", "mandate", "assumptions_file",
                                                      "blind")}
            done["runs"][r["id"]] = r
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(done, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"  {r['id']}: {r['status']} {r['run_id']} ({r['seconds']}초)", flush=True)


# ---------------------------------------------------------------- 요약

def _find_run(run_id: str) -> dict | None:
    # runs/eval/<실험>/ 이나 runs/eval/hit_test/<운용사>/ 처럼 --out 으로 따로 모은 실행도 찾는다(몇 단계 아래든)
    for p in [d / f"{run_id}.json" for d in RUN_DIRS] + sorted((ROOT / "runs" / "eval").rglob(f"{run_id}.json")):
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8"))
    return None


def _cost(events: list[dict]) -> float | None:
    usage = [e for e in events if e.get("kind") == "usage"]
    if not usage:
        return None
    if any(u.get("cost_usd_list_price") is None for u in usage):  # 금액을 알리지 않는 기록(구독 로그인의 Codex 등): 0달러로 세지 않는다
        return None
    if any(u.get("cost_basis") == "delta" for u in usage):
        return round(sum(u.get("cost_usd_list_price") or 0 for u in usage), 4)
    per_agent: dict[str, float] = {}
    for u in usage:  # 예전 실행: 세션 누적값이라 에이전트별 최댓값만 더한다
        per_agent[u["agent"]] = max(per_agent.get(u["agent"], 0.0), u.get("cost_usd_list_price") or 0.0)
    return round(sum(per_agent.values()), 4)


def summarize_run(doc: dict) -> dict:
    r, ev = doc["result"], doc.get("events") or []
    brief = r.get("brief") or {}
    finals = {s["assumption_id"]: s for s in brief.get("assumption_status", [])}
    checks = {c["assumption_id"]: c for c in r.get("checks") or []}
    verdicts = {v["signal_id"]: v for v in (r.get("verdicts") or {}).get("verdicts", [])}
    calls = [e for e in ev if e.get("kind") == "tool_call"]
    lookups = [e for e in calls if not str(e.get("tool", "")).startswith("submit_")]
    rejected = [e for e in ev if e.get("kind") == "tool_result" and not e.get("ok")]
    g = r.get("grounding") or {}
    return {
        "run_id": r.get("run_id"),
        "manager": r["input"]["manager"],
        "as_of": r["input"].get("as_of"),
        "source": (r.get("source") or {}).get("name"),
        "synthetic": (r.get("source") or {}).get("synthetic"),
        "model": r.get("model"),
        "status": r.get("status"),
        "periods": [r.get("focus", {}).get("period_old"), r.get("focus", {}).get("period_new")],
        "recommendation": (brief.get("overall") or {}).get("recommendation"),
        "headline": (brief.get("overall") or {}).get("headline"),
        "assumptions_source": r.get("assumptions_source"),
        "assumptions": [{
            "id": a["id"], "label": a.get("label"), "statement": a.get("statement"), "metric": a.get("metric"),
            "operator": a.get("operator"), "threshold": a.get("threshold"), "threshold_high": a.get("threshold_high"),
            "importance": a.get("importance"),
            "value": (checks.get(a["id"]) or {}).get("value"), "check": (checks.get(a["id"]) or {}).get("status"),
            "status": (finals.get(a["id"]) or {}).get("status"),
        } for a in r.get("assumptions") or []],
        "status_counts": dict(Counter(s["status"] for s in brief.get("assumption_status", []))),
        "top_signals": [{"id": t["signal_id"], "headline": t.get("headline"), "direction": t.get("direction"),
                         "redteam": t.get("redteam"), "assumption_ids": t.get("assumption_ids")}
                        for t in brief.get("top_signals", [])],
        "discarded": len(brief.get("discarded", [])),
        "redteam": dict(Counter(v.get("verdict") for v in verdicts.values())),
        "questions": len(brief.get("ddq_questions", [])),
        "lookups": len(lookups),
        "lookups_by_agent": dict(Counter(e["agent"] for e in lookups)),
        "tools_by_name": dict(Counter(e["tool"] for e in lookups)),
        "rejections": len(rejected),
        "signals_proposed_by_agent": sum(1 for s in r.get("signals") or [] if s.get("origin") == "agent"),
        "duration_s": ev[-1]["t"] if ev else None,
        "cost_usd": _cost(ev),
        "grounding": {k: g.get(k) for k in ("numbers_checked", "numbers_unmatched", "pass", "scope")},
        "blind": _blind_summary(r.get("blind")),
    }


def _blind_summary(b) -> dict | None:
    """운용사명을 가린 실행이면 누출 점검 요약(누출 건수, 모델이 쓴 글의 실제 이름 건수). 아니면 None."""
    if not isinstance(b, dict) or not b.get("enabled"):
        return None
    scan = b.get("leak_scan") or {}
    return {"leak_pass": scan.get("pass"), "leaks": scan.get("leak_count"), "model_mentions": scan.get("model_mention_count"),
            "aliases": len(b.get("aliases") or [])}


def cmd_summarize(spec_path: Path, dst: Path | None = None) -> None:
    spec = _load_cases(spec_path)
    name = spec["name"]
    dst = dst or ROOT / "docs" / "eval" / f"{name}.json"
    if dst.exists() and json.loads(dst.read_text(encoding="utf-8")).get("kind") == "hit_test_score":
        sys.exit(f"{os.path.relpath(dst, ROOT)} 은 채점 결과(scripts/hit_test.py score)다. 요약은 --out 으로 다른 파일에 쓴다.")
    runs_file = ROOT / "docs" / "eval" / f"{name}.runs.json"
    mapping = json.loads(runs_file.read_text(encoding="utf-8"))["runs"]
    rows = []
    for c in spec["cases"]:
        m = mapping.get(c["id"])
        doc = _find_run(m["run_id"]) if m and m.get("run_id") else None
        if not doc:
            rows.append({"case": c["id"], "missing": True})
            continue
        rows.append({"case": c["id"], **summarize_run(doc)})
    out = {"name": name, "description": spec.get("description"), "generated_from": [r.get("run_id") for r in rows],
           "runs": rows}
    # 같은 가정으로 여러 시점을 돌린 경우: 가정 × 기준 시점 표
    ok = [r for r in rows if not r.get("missing")]
    ids = [a["id"] for a in ok[0]["assumptions"]] if ok else []
    if ok and all([a["id"] for a in r["assumptions"]] == ids for r in ok):
        out["matrix"] = {
            "columns": [{"case": r["case"], "as_of": r["as_of"], "periods": r["periods"], "recommendation": r["recommendation"]} for r in ok],
            "rows": [{"id": i, "label": ok[0]["assumptions"][k]["label"], "statement": ok[0]["assumptions"][k]["statement"],
                      "metric": ok[0]["assumptions"][k]["metric"],
                      "cells": [{"status": r["assumptions"][k]["status"], "check": r["assumptions"][k]["check"],
                                 "value": r["assumptions"][k]["value"]} for r in ok]}
                     for k, i in enumerate(ids)],
        }
    elif len(ok) > 1:
        # 같은 입력을 반복해 실행마다 가정을 새로 나눈 경우: 가정 번호가 달라도 지표(정성 가정은 짧은 이름)로 맞춰 판정 분포를 센다
        by: dict[str, dict] = {}
        for r in ok:
            for a in r["assumptions"]:
                key = a["metric"] if a.get("metric") and a["metric"] != "qualitative" else f"qualitative:{a['label']}"
                e = by.setdefault(key, {"metric": a.get("metric"), "labels": [], "statuses": {}, "runs": 0})
                e["runs"] += 1
                e["statuses"][a["status"] or "NONE"] = e["statuses"].get(a["status"] or "NONE", 0) + 1
                if a["label"] not in e["labels"]:
                    e["labels"].append(a["label"])
        recs: dict[str, int] = {}
        for r in ok:
            recs[r["recommendation"] or "NONE"] = recs.get(r["recommendation"] or "NONE", 0) + 1
        out["repeat"] = {"n": len(ok), "recommendations": recs,
                         "by_metric": dict(sorted(by.items(), key=lambda kv: -kv[1]["runs"])),
                         "note": "실행마다 선정 논리를 새로 분해하므로 가정 번호가 다르다. 같은 지표를 잰 가정끼리 판정을 센다."}
    dst.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"저장: {os.path.relpath(dst, ROOT)}")
    for r in rows:
        if r.get("missing"):
            print(f"  {r['case']}: 결과 없음")
            continue
        print(f"  {r['case']:<22} {r['recommendation'] or '-':<9} {r['status_counts']}  신호 {len(r['top_signals'])}  "
              f"조회 {r['lookups']}  반대측 {r['redteam']}  {r['duration_s']}s  ${r['cost_usd']}  숫자 {r['grounding']}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("run")
    a.add_argument("spec")
    a.add_argument("--jobs", type=int, default=1)
    a.add_argument("--only", nargs="*")
    a.add_argument("--out", help="실행 결과 폴더(기본 runs). 옛 실행과 섞이지 않게 다시 돌릴 때 쓴다")
    b = sub.add_parser("summarize")
    b.add_argument("spec")
    b.add_argument("--out", help="요약 파일(기본 docs/eval/<name>.json)")
    ns = ap.parse_args()
    if ns.cmd == "run":
        cmd_run(Path(ns.spec), ns.jobs, ns.only, ns.out)
    else:
        cmd_summarize(Path(ns.spec), Path(ns.out).resolve() if ns.out else None)


if __name__ == "__main__":
    main()
