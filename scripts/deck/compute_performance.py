"""9쪽 도표 4: 보유 종목 기준 분기 수익률(추정)을 제품 코드로 계산해 docs/proposal/deck/exhibits.json 의 "performance" 에 쓴다.

LLM 을 부르지 않는다. 에이전트 도구(diligent.tools.Investigation)가 쓰는 계산 경로를 그대로 탄다:
  13F 보유내역 → analytics.compare(분할 추정 포함) → performance.quarter_performance → window_performance
  벤치마크: performance.load_benchmark(기본 iShares Core S&P 500 ETF 의 N-PORT 공시 수익률)
  업종: sectors(OpenFIGI → SEC 회사 목록 → SIC). 업종을 못 찾은 비중은 '분류 불가'로 그대로 적는다.

실행(저장소 루트에서, 프로젝트 가상환경):
  .venv/bin/python scripts/deck/compute_performance.py              # 캐시만 읽는다(DILIGENT_OFFLINE=1)
  .venv/bin/python scripts/deck/compute_performance.py --online     # 캐시에 없으면 SEC·OpenFIGI 에 묻는다(SecClient 규칙)
  옵션: --end 2026-06-30(구간 끝 분기) --quarters 4(표시 구간) --long 12(긴 구간) --out docs/proposal/deck/exhibits.json

운용사 목록은 facts.json 의 perf_managers(사례 파일의 id 순서, CIK 는 실행 기록의 focus 에서 확인한 값).
exhibits.json 의 다른 키는 그대로 둔다.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DECK = ROOT / "docs" / "proposal" / "deck"


def git_head() -> dict:
    def run(*a):
        try:
            return subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True, timeout=20).stdout.strip()
        except Exception:  # noqa: BLE001
            return ""
    dirty = run("status", "--porcelain", "--", "diligent/analytics.py", "diligent/performance.py", "diligent/sectors.py")
    return {"head": run("rev-parse", "--short", "HEAD"), "uncommitted_changes_in_calc_modules": bool(dirty)}


def r4(x):
    # 6자리로 남긴다: 화면 쪽에서 한 번만 반올림하게(두 번 반올림하면 .x5 경계에서 한 자리가 틀어진다)
    return None if x is None else round(float(x), 6)


def chain_for(inv, cik: int, end: str, n: int, quarters_between) -> list[str]:
    ps = [p for p in inv._periods(cik) if p <= end]
    if not ps:
        return []
    chain = ps[-1:]
    for p in reversed(ps[:-1]):
        if len(chain) > n or quarters_between(p, chain[0]) != 1:
            break
        chain.insert(0, p)
    return chain


def window_summary(P, qs: list[dict]) -> dict | None:
    w = P.window_performance(qs)
    if not w:
        return None
    return {
        "period_start": w["period_start"], "period_end": w["period_end"], "n_quarters": w["quarters"],
        "cumulative_return": r4(w["cumulative_return"]), "cumulative_benchmark_return": r4(w["cumulative_benchmark_return"]),
        "cumulative_excess_return": r4(w["cumulative_excess_return"]),
        "quarters_with_benchmark": w["quarters_with_benchmark"], "quarters_above_benchmark": w["quarters_above_benchmark"],
        "covered_weight_min": r4(w["covered_weight_min"]), "covered_weight_avg": r4(w["covered_weight_avg"]),
        "top_contributors": [{"issuer": s["issuer"], "ticker": s["ticker"], "sector": s["sector"],
                              "contribution": r4(s["contribution"]), "quarters": s["quarters"]} for s in w["top_contributors"]],
        "top_detractors": [{"issuer": s["issuer"], "ticker": s["ticker"], "sector": s["sector"],
                            "contribution": r4(s["contribution"]), "quarters": s["quarters"]} for s in w["top_detractors"]],
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--online", action="store_true", help="캐시에 없는 자료를 SEC·OpenFIGI 에 묻는다")
    ap.add_argument("--end", default="2026-06-30", help="구간 끝 분기(모든 운용사에 같게)")
    ap.add_argument("--quarters", type=int, default=4, help="표시 구간 분기 수")
    ap.add_argument("--long", type=int, default=12, help="긴 구간 분기 수(참고용)")
    ap.add_argument("--out", default=str(DECK / "exhibits.json"))
    args = ap.parse_args()

    if not args.online:
        os.environ["DILIGENT_OFFLINE"] = "1"
    sys.path.insert(0, str(ROOT))
    from diligent import performance as P  # noqa: E402  (.env 를 읽고, 오프라인 설정을 본다)
    from diligent.analytics import quarters_between  # noqa: E402
    from diligent.sources import SecSource  # noqa: E402
    from diligent.tools import Investigation  # noqa: E402

    facts = json.loads((DECK / "facts.json").read_text(encoding="utf-8"))
    managers = facts.get("perf_managers") or []
    if not managers:
        print("facts.json 에 perf_managers 가 없다", file=sys.stderr)
        return 2
    src = SecSource()
    n_long = max(args.long, args.quarters)
    out_mgrs, bench_meta, problems = [], None, []
    for m in managers:
        inv = Investigation(source=src, manager_query=m["name"], thesis="")
        try:
            chain = chain_for(inv, int(m["cik"]), args.end, n_long, quarters_between)
            qs = [inv._perf_quarter(int(m["cik"]), o, nw)[0] for o, nw in zip(chain, chain[1:])]
        except Exception as e:  # noqa: BLE001
            problems.append(f"{m['short']}: {type(e).__name__}: {e}")
            continue
        if len(qs) < args.quarters:
            problems.append(f"{m['short']}: 이어지는 분기가 {len(qs)}개뿐")
            continue
        bench_meta = bench_meta or inv._perf_bench()
        last = qs[-1]
        rows = [{"period": q["period_new"], "covered_return": r4(q["covered_return"]), "covered_weight": r4(q["covered_weight"]),
                 "benchmark_return": r4((q.get("benchmark") or {}).get("return")),
                 "exited_weight": r4(q["excluded"]["exited_weight"]), "new_weight": r4(q["excluded"]["new_weight"]),
                 "split_unresolved_weight": r4(q["excluded"]["split_unresolved_weight"]),
                 "unclassified_weight_old": r4(q["unclassified"]["weight_old"])} for q in qs]
        splits = [{"period": q["period_new"], "issuer": s["issuer"], "ratio": s["ratio"]} for q in qs for s in q["split_adjusted"]]
        flagged = [{"period": q["period_new"], "issuer": f["issuer"], "flag": f["flag"], "return": r4(f["return"]),
                    "weight_old": r4(f["weight_old"])} for q in qs for f in q["flagged"]]
        win_qs = qs[-args.quarters:]
        # 업종 분류 범위: 표시 구간의 분기별 '분류 불가' 비중(직전 분기 장부 기준) 중 최대
        unc_max = max(q["unclassified"]["weight_old"] for q in win_qs)
        out_mgrs.append({
            "id": m.get("id"), "short": m["short"], "name": m["name"], "cik": int(m["cik"]),
            "window": window_summary(P, win_qs), "long": window_summary(P, qs),
            "latest_quarter": {"period_old": last["period_old"], "period_new": last["period_new"],
                               "covered_return": r4(last["covered_return"]), "covered_weight": r4(last["covered_weight"]),
                               "benchmark_return": r4((last.get("benchmark") or {}).get("return"))},
            "unclassified_weight_max": r4(unc_max),
            "rows": rows, "split_adjusted": splits, "flagged": flagged,
        })
        w = out_mgrs[-1]["window"]
        print(f"{m['short']:>14}: {w['period_start']}→{w['period_end']} 누적 {w['cumulative_return']:+.3f} "
              f"(벤치마크 {w['cumulative_benchmark_return'] if w['cumulative_benchmark_return'] is None else round(w['cumulative_benchmark_return'], 3)}) "
              f"포착 최소 {w['covered_weight_min']:.3f} · 분류 불가 최대 {unc_max:.3f} · 분할 보정 {len(splits)}건")

    if not out_mgrs:
        print("계산한 운용사가 없다: " + "; ".join(problems), file=sys.stderr)
        return 1
    bm = bench_meta or {}
    exhibit = {
        "kind": "holdings_return_comparison",
        "measure": P.LABEL,
        "computed_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "computed_by": "scripts/deck/compute_performance.py (diligent.performance, LLM 없음)",
        "code": git_head(),
        "data_mode": "online" if args.online else "cache_only",
        "end": args.end, "window_quarters": args.quarters, "long_quarters": n_long,
        "benchmark": {"label": bm.get("label"), "basis": bm.get("basis"), "series_id": bm.get("series_id"),
                      "ticker": bm.get("ticker"), "available": bool(bm.get("available")),
                      "quarters": {k: r4(v["return"]) for k, v in sorted((bm.get("quarterly") or {}).items())}},
        "managers": out_mgrs,
        "problems": problems,
        "notes": [P.LIMITS_NOTE, P.DIFF_NOTE,
                  "업종(SIC)은 조회일 현재 SEC 등록 정보다. 업종을 찾지 못한 비중은 unclassified_weight_max 로 적었다."],
    }
    path = Path(args.out)
    cur = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    cur["performance"] = exhibit
    path.write_text(json.dumps(cur, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"saved {path} (운용사 {len(out_mgrs)}곳{', 문제 ' + str(len(problems)) + '건' if problems else ''})")
    for p in problems:
        print("  warn:", p, file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
