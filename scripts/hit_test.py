"""사후 적중 시험(docs/eval/hit_test/README.md): 실행(run)과 채점(score).

  .venv/bin/python scripts/hit_test.py status                # 케이스별 진행 상태(모델 호출 없음)
  .venv/bin/python scripts/hit_test.py run --arm named       # 실명 65건
  .venv/bin/python scripts/hit_test.py run --arm blind       # 운용사명 가림 35건(사건 운용사 32건 + 경계 사례 Davis 3건)
  .venv/bin/python scripts/hit_test.py score                 # 저장된 실행 파일만 읽어 채점(모델 호출 없음)

실행 규칙
- 한 번에 한 건씩, 운용사마다 날짜 순서대로 돈다. 운용사 순서는 사건 운용사(케이스 파일 순) → 경계 사례 → 대조군(추첨 순위 순)이라,
  한도에 걸려 멈추면 추첨 순위가 낮은 대조군이 남는다(README 7절 '비용을 줄일 때'와 같은 순서).
- 가정 확정: 운용사의 첫 날짜(실명)가 선정 논리를 분해하고, 뒤 날짜는 그 실행 파일을 --assumptions-file 로 받는다. 가림 실행은 실명 첫
  날짜 실행이 있으면 같은 파일을 쓴다(없으면 가림 첫 날짜가 분해하고 뒤 날짜가 그것을 쓴다). 한 운용사 안에서는 처음 쓴 것을 끝까지
  쓴다. 어느 실행에서 가져왔는지 기록(assumptions_from)에 남긴다.
- 이어 돌리기: 끝난(completed) 케이스는 다시 돌리지 않는다(--rerun 으로 지정한 것만). 실패한 케이스는 다음에 다시 돈다. 한 운용사에서
  실패가 나면 그 운용사의 뒤 날짜는 이번에 돌리지 않는다. 실명은 앞 날짜의 점검이 '지난 점검'으로 잡혀야 하므로 앞 날짜가 끝나야 다음
  날짜를 돈다(--allow-gaps 로 풀면 비어 있던 앞 날짜를 기록에 남긴다). 가림 실행은 지난 점검을 보지 않으므로 순서를 따지지 않는다.
- 크레딧: --credit-floor <잔액> 을 주면 요금제 창을 다 쓴 뒤에도 계정의 크레딧으로 돈다. 잔액이 그 값 이하가 되면 멈춘다.
- 요금제 보호: 실행마다 앞서 ChatGPT 요금제 사용률을 읽어, 주간 창이 --weekly-limit(기본 85%) 이상이거나 5시간 창이
  --five-hour-limit(기본 90%) 이상이면 멈추고 이어 돌리는 명령을 알려 준다. 사용률을 읽지 못해도 멈춘다(--no-plan-guard 로 끈다).
- 결과: 실명 runs/eval/hit_test/<운용사>/, 가림 runs/eval/hit_test/blind/<운용사>/. 케이스 → 실행 번호는 docs/eval/hit_test.runs.json
  (runs: 실명, blind_runs: 가림). 로그는 runs/logs/hit_test/, runs/logs/hit_test_blind/.

채점(README 6절 그대로): docs/eval/hit_test.json(기계용)과 README 의 '9. 결과' 절(표시 사이를 다시 쓴다).

2차(고친 뒤 다시 실행, README 10절): 1차 결과에서 드러난 결함(운용 규모 가정을 연 1회 갱신되는 Form ADV 값으로만 쟀다)을 고친 뒤
(diligent/guardrails.py 3번) 같은 케이스로 다시 본다. 1차 기록과 결과는 건드리지 않는다.
  .venv/bin/python scripts/hit_test.py --round 2 init         # 1차 기록을 복사하고, 고친 규칙이 닿는 운용사의 실명 케이스만 비운다
  .venv/bin/python scripts/hit_test.py --round 2 run --arm named --credit-floor <잔액>
  .venv/bin/python scripts/hit_test.py --round 2 score        # docs/eval/hit_test.r2.json 과 README 10절
- 다시 도는 운용사: 1차 실명 실행에서 운용 규모 가정(`raum_change_pct`)이 유지나 확인 불가였고 그 날짜의 13F 네 분기 순매매 비율이
  −15% 이하였던 날짜가 하나라도 있는 곳. 그 운용사의 모든 날짜를 날짜 순서대로 다시 돈다(지난 점검이 이어지게). 나머지는 1차 실행을 그대로 쓴다.
- 가정은 1차에서 그 운용사의 첫 날짜가 분해한 것을 모든 날짜가 그대로 받는다(바뀐 것은 판정 규칙뿐이다).
- 결과: runs/eval/hit_test_r2/<운용사>/, 기록 docs/eval/hit_test.r2.runs.json. 가림 실행은 다시 돌지 않는다.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import re
import sys
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]  # diligent 패키지와 run_cases
import run_cases  # noqa: E402

CASES = ROOT / "docs" / "eval" / "cases" / "hit_test.json"
EVENTS = ROOT / "docs" / "eval" / "hit_test" / "events.json"
RUNS_FILE = ROOT / "docs" / "eval" / "hit_test.runs.json"
SCORE_FILE = ROOT / "docs" / "eval" / "hit_test.json"
README = ROOT / "docs" / "eval" / "hit_test" / "README.md"
BLIND_OUT = "runs/eval/hit_test/blind"
# 2차(고친 뒤 다시 실행). use_round(2) 가 RUNS_FILE·SCORE_FILE 을 2차 파일로 바꾼다
R1_RUNS_FILE, R1_SCORE_FILE = RUNS_FILE, SCORE_FILE
R2_RUNS_FILE = ROOT / "docs" / "eval" / "hit_test.r2.runs.json"
R2_SCORE_FILE = ROOT / "docs" / "eval" / "hit_test.r2.json"
R2_OUT = "runs/eval/hit_test_r2"
R2_WATCH = -0.15  # diligent/guardrails.py LAG_WATCH 와 같은 값(설계 2.3절의 '근접')
ROUND = 1
ARM_KEY = {"named": "runs", "blind": "blind_runs"}
ARM_KO = {"named": "실명", "blind": "가림"}
GROUP_ORDER = {"event": 0, "borderline": 1, "control": 2}
# 실행 환경 전체의 문제(한도, 로그인, 모델, 실행 파일): 다음 운용사로 넘어가지 않고 멈춘다
STOP_CODES = {"model_quota", "model_login", "model_unavailable", "agent_environment"}


# ================================================================ 케이스와 기록
def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def use_round(n: int) -> None:
    global ROUND, RUNS_FILE, SCORE_FILE
    ROUND = n
    RUNS_FILE, SCORE_FILE = (R2_RUNS_FILE, R2_SCORE_FILE) if n == 2 else (R1_RUNS_FILE, R1_SCORE_FILE)


def manager_of(case: dict) -> str:
    return Path(case["out"]).name


def arm_cases(spec: dict, arm: str) -> list[dict]:
    cases = spec["cases"]
    if arm == "blind":
        cases = [c for c in cases if c["hit_test"]["group"] in ("event", "borderline")]
    first = {}
    for i, c in enumerate(cases):
        first.setdefault(manager_of(c), i)
    return sorted(cases, key=lambda c: (GROUP_ORDER[c["hit_test"]["group"]], c["hit_test"].get("draw_rank") or 0,
                                        first[manager_of(c)], c["as_of"]))


def by_manager(cases: list[dict]) -> list[tuple[str, list[dict]]]:
    out: dict[str, list[dict]] = {}
    for c in cases:
        out.setdefault(manager_of(c), []).append(c)
    return [(m, sorted(cs, key=lambda c: c["as_of"])) for m, cs in out.items()]


def load_records(path: Path | None = None) -> dict:
    path = path or RUNS_FILE
    doc = load_json(path) if path.exists() else {}
    doc.setdefault("name", "hit_test")
    for key in ARM_KEY.values():
        doc.setdefault(key, {})
    return doc


def save_records(doc: dict, path: Path | None = None) -> None:
    path = path or RUNS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")


def completed(rec: dict | None) -> bool:
    return bool(rec and rec.get("status") == "completed" and rec.get("run_id") and rec.get("path"))


def _src(rec: dict | None, case: dict, arm: str) -> dict | None:
    if not completed(rec):
        return None
    return {"run_id": rec["run_id"], "path": rec["path"], "case": case["id"], "arm": arm}


def assumptions_source(arm: str, index: int, mgr_cases: list[dict], records: dict) -> dict | None:
    """이 케이스가 --assumptions-file 로 받을 실행. None 이면 선정 논리를 분해한다."""
    if ROUND == 2 and arm == "named":  # 2차: 1차 첫 날짜가 분해한 가정을 모든 날짜가 받는다(판정 규칙만 바뀌게)
        return _src(load_records(R1_RUNS_FILE)["runs"].get(mgr_cases[0]["id"]), mgr_cases[0], "named")
    named = _src(records["runs"].get(mgr_cases[0]["id"]), mgr_cases[0], "named")
    if arm == "named":
        return None if index == 0 else named
    for c in mgr_cases:  # 가림: 이미 끝난 가림 실행이 쓴 가정을 그대로(한 운용사 안에서 같은 기준)
        rec = records["blind_runs"].get(c["id"])
        if completed(rec):
            return rec.get("assumptions_from") or _src(rec, c, "blind")
    return named


def decide(arm: str, index: int, mgr_cases: list[dict], records: dict, *, allow_gaps: bool = False,
           rerun: frozenset = frozenset()) -> tuple[str, dict | None, str]:
    """케이스 하나를 지금 돌릴지: ('done' | 'run' | 'blocked', 가정 출처, 사유)."""
    case = mgr_cases[index]
    recs = records[ARM_KEY[arm]]
    if completed(recs.get(case["id"])) and case["id"] not in rerun:
        return "done", None, ""
    src = assumptions_source(arm, index, mgr_cases, records)
    if src is None and (index > 0 or ROUND == 2):
        return "blocked", None, f"첫 날짜({mgr_cases[0]['id']})의 가정 분해 실행이 끝나야 한다"
    gaps = [c["id"] for c in mgr_cases[:index] if not completed(recs.get(c["id"]))]
    if arm == "named" and gaps and not allow_gaps:
        return "blocked", src, f"앞 날짜({', '.join(gaps)})가 끝나야 한다(지난 점검 순서)"
    return "run", src, ""


# ================================================================ 요금제 보호
def read_plan() -> dict | None:
    from diligent import codex_appserver

    return asyncio.run(codex_appserver.read_plan_usage())


def credit_balance(snap: dict | None) -> float | None:
    """쓸 수 있는 크레딧 잔액(없거나 읽지 못하면 None). 무제한이면 inf."""
    c = (snap or {}).get("credits") or {}
    if not c.get("has"):
        return None
    if c.get("unlimited"):
        return float("inf")
    return c["balance"] if isinstance(c.get("balance"), (int, float)) else None


def plan_block(snap: dict | None, weekly: float, five_hour: float, credit_floor: float | None = None) -> str | None:
    """멈출 까닭(없으면 None). credit_floor 를 주면 크레딧으로 도는 실행이다: 요금제 창은 보지 않고(창을 다 쓴 뒤의 사용이 크레딧에서
    나간다) 잔액이 그 값보다 많을 때만 돈다."""
    if not snap:
        return "요금제 사용률을 읽지 못했다(Codex 로그인·DILIGENT_CODEX_CLI·PATH 확인)"
    if credit_floor is not None:
        bal = credit_balance(snap)
        if bal is None:
            return "크레딧 잔액을 읽지 못했거나 계정에 크레딧이 없다"
        if bal <= credit_floor:
            return f"크레딧 잔액 {bal:,.0f}이 정해 둔 바닥값 {credit_floor:,.0f} 이하다"
        return None
    for key, label, limit in (("secondary", "주간 창", weekly), ("primary", "5시간 창", five_hour)):
        w = snap.get(key) or {}
        if isinstance(w.get("used_percent"), (int, float)) and w["used_percent"] >= limit:
            return f"{label} 사용률 {w['used_percent']}%가 보호선 {limit:g}% 이상이다(새 창 시작 {w.get('resets_at') or '알 수 없음'})"
    return None


def plan_text(snap: dict | None) -> str:
    if not snap:
        return "사용률 읽지 못함"
    p, s = snap.get("primary") or {}, snap.get("secondary") or {}
    bal = credit_balance(snap)
    return (f"5시간 창 {p.get('used_percent')}% · 주간 창 {s.get('used_percent')}%(주간 새 창 {s.get('resets_at')})"
            + (f" · 크레딧 잔액 {bal:,.0f}" if bal is not None else ""))


# ================================================================ 실행
def run_case(arm: str, case: dict, src: dict | None, defaults: dict, gaps: list[str]) -> dict:
    c = {k: v for k, v in case.items() if k != "hit_test"}
    if arm == "blind":
        c.update(out=f"{BLIND_OUT}/{manager_of(case)}", blind=True)
    elif ROUND == 2:
        c.update(out=f"{R2_OUT}/{manager_of(case)}")
    if src:
        c["assumptions_file"] = src["path"]
    merged, args = run_cases._case_args(defaults, c)
    started = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    r = run_cases._run_one(("hit_test_r2" if ROUND == 2 else "hit_test") if arm == "named" else "hit_test_blind", case, args)
    path = f"{merged['out']}/{r['run_id']}.json" if r.get("run_id") else None
    doc = load_json(ROOT / path) if path and (ROOT / path).exists() else None
    res = (doc or {}).get("result") or {}
    plan = (res.get("usage") or {}).get("plan") or {}
    return {**r, "arm": arm, "manager": manager_of(case), "as_of": case["as_of"],
            "status": res.get("status") or r.get("status") or "failed", "path": path if doc else None,
            "failure": (res.get("failure") or {}).get("code"), "assumptions_from": src,
            "assumptions_kind": (res.get("assumptions_source") or {}).get("kind"), "gaps_before": gaps or None,
            "started_at": started, "plan_before": plan.get("before"), "plan_after": plan.get("after"),
            "input": {k: merged.get(k) for k in ("manager", "as_of", "thesis_file", "mandate", "assumptions_file", "blind", "out")}}


def resume_hint(arm: str, a) -> str:
    floor = getattr(a, "credit_floor", None)
    return (f".venv/bin/python scripts/hit_test.py {'--round 2 ' if ROUND == 2 else ''}run --arm {arm} --weekly-limit {a.weekly_limit:g} "
            f"--five-hour-limit {a.five_hour_limit:g}" + (f" --credit-floor {floor:g}" if floor is not None else ""))


def cmd_run(a, *, plan_reader=read_plan, runner=run_case) -> int:
    spec = load_json(CASES)
    records = load_records()
    only = set(a.only or [])
    rerun = frozenset(a.rerun or [])
    launched = 0
    print(f"사후 적중 시험 · {ARM_KO[a.arm]} 실행", flush=True)
    for mgr, mgr_cases in by_manager(arm_cases(spec, a.arm)):
        for i, case in enumerate(mgr_cases):
            if only and case["id"] not in only and mgr not in only:
                continue
            what, src, why = decide(a.arm, i, mgr_cases, records, allow_gaps=a.allow_gaps, rerun=rerun)
            if what == "done":
                continue
            if what == "blocked":
                print(f"  {case['id']}: 건너뜀 · {why}", flush=True)
                break
            if a.max_runs is not None and launched >= a.max_runs:
                print(f"이번 실행 상한({a.max_runs}건)에 닿아 멈춘다. 이어서: {resume_hint(a.arm, a)}", flush=True)
                return 0
            if not a.no_plan_guard:
                snap = plan_reader()
                why = plan_block(snap, a.weekly_limit, a.five_hour_limit, getattr(a, "credit_floor", None))
                if why:
                    print(f"요금제 보호로 멈춘다: {why}.\n이어서(끝난 케이스는 건너뛴다): {resume_hint(a.arm, a)}", flush=True)
                    return 2
                print(f"  요금제: {plan_text(snap)}", flush=True)
            if a.dry_run:
                print(f"  {case['id']}: 돌릴 차례 · 가정 {'분해' if not src else src['run_id'] + '에서'}", flush=True)
                break
            gaps = [c["id"] for c in mgr_cases[:i] if not completed(records[ARM_KEY[a.arm]].get(c["id"]))]
            print(f"  {case['id']}: 시작 · 가정 {'분해' if not src else src['run_id'] + ' 에서'}", flush=True)
            rec = runner(a.arm, case, src, spec.get("defaults", {}), gaps if a.arm == "named" else [])
            launched += 0 if rec.get("reused") else 1
            records = load_records()  # 다른 기록을 덮지 않게 다시 읽고 이 케이스만 바꾼다
            records[ARM_KEY[a.arm]][case["id"]] = rec
            save_records(records)
            print(f"  {case['id']}: {rec['status']} {rec.get('run_id')} ({rec.get('seconds')}초)"
                  + (f" · 실패 사유 {rec['failure']}" if rec.get("failure") else ""), flush=True)
            if not completed(rec):
                if rec.get("failure") in STOP_CODES:
                    print(f"실행 환경 문제({rec['failure']})로 멈춘다. 로그: {rec.get('log')}. 고친 뒤: {resume_hint(a.arm, a)}")
                    return 3
                print(f"  {mgr}: 실패해 이 운용사의 뒤 날짜는 다음 실행으로 미룬다(로그: {rec.get('log')})", flush=True)
                break
    print("돌리지 않고 순서만 보였다(--dry-run)" if a.dry_run else ("지정한 케이스를 마쳤다" if only else "남은 케이스 없음"), flush=True)
    return 0


def round2_targets(score1: dict) -> dict:
    """고친 규칙이 닿는 운용사: 1차 실명 실행에서 운용 규모 가정((3), raum_change_pct)이 유지나 확인 불가였고, 그 날짜에 에이전트가
    읽은 13F 네 분기 순매매 비율(가장 최근 구간)이 R2_WATCH 이하였던 날짜가 하나라도 있는 곳."""
    hit: dict[str, list[dict]] = {}
    for r in score1["arms"]["named"]["rows"]:
        if r["state"] != "scored":
            continue
        trade = r["numbers"].get("trade") or []
        v = trade[-1].get("agent") if trade and r["numbers"].get("latest_window_seen") else None
        metrics = {a.get("metric") for a in (r.get("assumptions") or {}).get("(3)") or []}
        if (v is not None and v <= R2_WATCH and (r.get("items") or {}).get("(3)") in ("HOLDS", "UNVERIFIABLE")
                and "raum_change_pct" in metrics):
            hit.setdefault(r["manager"], []).append({"as_of": r["as_of"], "net_trade_4q": v, "verdict_r1": r["items"]["(3)"]})
    return hit


def cmd_init(a) -> int:
    if ROUND != 2:
        print("init 은 2차 전용이다(--round 2 init)")
        return 1
    if R2_RUNS_FILE.exists() and not a.force:
        print(f"이미 있다: {R2_RUNS_FILE.relative_to(ROOT)} (다시 만들려면 --force)")
        return 1
    spec, r1 = load_json(CASES), load_records(R1_RUNS_FILE)
    targets = round2_targets(load_json(R1_SCORE_FILE))
    drop = [c["id"] for c in arm_cases(spec, "named") if manager_of(c) in targets]
    doc = {"name": "hit_test_r2", "runs": {k: v for k, v in r1["runs"].items() if k not in drop}, "blind_runs": r1["blind_runs"],
           "round2": {"rule": "1차 실명 실행에서 운용 규모 가정(raum_change_pct)이 유지나 확인 불가였고 그 날짜의 13F 네 분기 순매매 "
                              f"비율이 {R2_WATCH:.0%} 이하였던 날짜가 있는 운용사의 모든 날짜를 다시 돈다. 나머지는 1차 실행을 그대로 쓴다.",
                      "managers": targets, "cases": drop, "reused_cases": len(r1["runs"]) - len(drop),
                      "created_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat()}}
    save_records(doc, R2_RUNS_FILE)
    print(f"2차 기록을 만들었다: 다시 돌 운용사 {len(targets)}곳 · 케이스 {len(drop)}건, 1차 실행을 그대로 쓰는 케이스 {len(r1['runs']) - len(drop)}건")
    for m, ds in targets.items():
        print(f"  {m:<14} " + " | ".join(f"{d['as_of']} {d['net_trade_4q']:+.1%}" for d in ds))
    return 0


def cmd_status(_a) -> None:
    spec, records = load_json(CASES), load_records()
    for arm in ARM_KEY:
        recs = records[ARM_KEY[arm]]
        cases = arm_cases(spec, arm)
        n = Counter("완료" if completed(recs.get(c["id"])) else ("실패" if recs.get(c["id"]) else "남음") for c in cases)
        print(f"{ARM_KO[arm]}: {len(cases)}건 · " + " · ".join(f"{k} {v}" for k, v in n.items()))
        for mgr, mgr_cases in by_manager(cases):
            cells = []
            for i, c in enumerate(mgr_cases):
                rec = recs.get(c["id"])
                mark = "완료" if completed(rec) else ("실패" if rec else {"run": "차례", "blocked": "대기"}[decide(arm, i, mgr_cases, records)[0]])
                cells.append(f"{c['as_of']} {mark}" + (f"({rec['run_id']})" if rec and rec.get("run_id") else ""))
            print(f"  {mgr:<14} " + " | ".join(cells))


# ================================================================ 채점(README 6절)
FLAG = ("WEAKENED", "BROKEN")
ITEMS = ("(3)", "(5)", "(6)")
EVENT_ITEM = {"aum": "(3)", "disciplinary": "(5)", "key_person": "(6)"}
ITEM_METRICS = {"(3)": ("raum_change_pct", "net_flow_ratio"), "(5)": ("adv_disclosures",), "(6)": ("key_person_departures",)}
# (6)의 '인력 관련 정성 가정': 측정 지표가 qualitative 이고 짧은 이름에 PEOPLE, 또는 문장에 PEOPLE_STRICT 의 말이 있는 가정.
# '창업자'는 짧은 이름에서만 본다. 문장의 '창업자 시절부터 이어진 철학'은 인력이 아니라 철학 가정이다(시범 실행 Weitz A8).
PEOPLE_STRICT = r"운용역|인력|운용\s*팀|매니저|책임자|투자\s*위원회|승계|\bCIO\b|portfolio manager|key person"
PEOPLE = re.compile(PEOPLE_STRICT + r"|창업자", re.I)
PEOPLE_IN_STATEMENT = re.compile(PEOPLE_STRICT, re.I)
TOL = {"raum": 0.0015, "trade": 0.005}  # 수치 일치로 보는 차이(비율, 절댓값)
STATUS_KO = {"HOLDS": "유지", "WEAKENED": "약화", "BROKEN": "훼손", "UNVERIFIABLE": "확인 불가", "MISSING": "분해 누락",
             "FAILED": "실행 실패", None: "실행 전"}
REC_KO = {"MAINTAIN": "유지", "WATCH": "관찰대상 검토", "REVIEW": "심층 점검", None: "-"}
PHASE_KO = {"before_public": "공개 전", "after_public_before_agent_data": "공개 후·자료 전(참고)", "after_agent_data": "자료 반영 후"}
REC_GROUP_KO = {"event:before_public": "사건·공개 전", "event:after_public_before_agent_data": "사건·공개 후 자료 전",
                "event:after_agent_data": "사건·자료 반영 후", "borderline": "경계", "control": "대조"}
OUTCOME_KO = {"early": "미리 짚음", "after": "공개 후 짚음", "missed": "놓침", "missing_item": "분해 누락", "incomplete": "미완"}


def items_of(a: dict) -> list[str]:
    m = a.get("metric")
    out = [k for k, ms in ITEM_METRICS.items() if m in ms]
    if m == "qualitative" and (PEOPLE.search(a.get("label") or "") or PEOPLE_IN_STATEMENT.search(a.get("statement") or "")):
        out.append("(6)")
    return out


def verdict(statuses: list[str]) -> str:
    """한 선정 사유에 걸린 가정들의 판정 → 케이스 판정: 훼손 > 약화 > 유지 > 확인 불가. 가정이 없으면 분해 누락."""
    if not statuses:
        return "MISSING"
    for s in ("BROKEN", "WEAKENED", "HOLDS"):
        if s in statuses:
            return s
    return "UNVERIFIABLE"


def wilson(k: int, n: int, z: float = 1.96) -> list[float] | None:
    if not n:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(max(0.0, c - h), 2), round(min(1.0, c + h), 2)]


def read_run(doc: dict | None) -> dict | None:
    """저장된 실행 → 채점에 쓰는 것만."""
    if not doc:
        return None
    r = doc.get("result") or {}
    brief = r.get("brief") or {}
    final = {s.get("assumption_id"): s.get("status") for s in brief.get("assumption_status") or []}
    scored = r.get("status") == "completed" and bool(brief)
    items = {}
    for k in ITEMS:
        hits = [a for a in r.get("assumptions") or [] if k in items_of(a)]
        sts = [final.get(a["id"]) or "UNVERIFIABLE" for a in hits]
        ids = {a["id"] for a in hits}
        linked = [sg for sg in brief.get("top_signals") or []
                  if ids & set(sg.get("assumption_ids") or []) and sg.get("direction") != "SUPPORTS"]
        items[k] = {"verdict": verdict(sts) if scored else "FAILED",
                    "assumptions": [{"id": a["id"], "metric": a.get("metric"), "label": a.get("label"), "status": s}
                                    for a, s in zip(hits, sts)],
                    "linked_signals": len(linked)}  # 9.5절(채점 뒤에 살펴본 것)에서만 쓴다. 채점에는 쓰지 않는다
    src = r.get("assumptions_source") or {}
    return {"run_id": r.get("run_id"), "status": r.get("status"), "scored": scored, "as_of": (r.get("input") or {}).get("as_of"),
            "recommendation": (brief.get("overall") or {}).get("recommendation"),
            "assumptions_kind": src.get("kind"), "assumptions_from_run": src.get("from_run"), "items": items,
            "statuses": dict(Counter(final.values())), "blind": run_cases._blind_summary(r.get("blind"))}


def _at(seq: list[dict], as_of: str, key: str = "public_date") -> dict | None:
    """as_of 까지 공개된 것 가운데 마지막."""
    seen = [x for x in seq if x.get(key) and x[key] <= as_of]
    return seen[-1] if seen else None


def aum_at(u: dict, as_of: str) -> dict:
    """그 날짜에 공개돼 있던 13F 네 분기 순매도와 운용자산 변화(events.json), 그리고 기준(-25%)·근접(-15%) 수준."""
    w = _at(u["scan"]["13f"]["windows"], as_of)
    g = next((x for x in u["scan"]["adv"]["grid"] if x["as_of"] == as_of), None)
    vals = [v for v in ((w or {}).get("trade_effect_pct"), (g or {}).get("raum_change_pct")) if isinstance(v, (int, float))]
    level = "breach" if any(v <= -0.25 for v in vals) else ("near" if any(v <= -0.15 for v in vals) else None)
    return {"trade_effect_pct": (w or {}).get("trade_effect_pct"), "window": [w["start"], w["end"]] if w else None,
            "raum_change_pct": (g or {}).get("raum_change_pct"), "item11_yes": (g or {}).get("item11_yes"), "level": level}


def near_record(u: dict) -> dict:
    """기간 안 근접 기록(13F 순매도·운용자산 −15%~−25%)."""
    near = [c for c in u.get("candidates") or [] if str(c.get("type", "")).endswith("_near")]
    vals = [c.get("trade_effect_pct", c.get("change_pct")) for c in near]
    return {"near": bool(near), "min": min(vals) if vals else None, "first_public": min((c["public_date"] for c in near), default=None)}


def _evidence(doc: dict, kind: str) -> list[dict]:
    return [e.get("data") or {} for e in (doc.get("result") or {}).get("evidence") or [] if e.get("type") == kind]


def _prev_quarter(p: str) -> str:
    y, m = int(p[:4]), int(p[5:7]) - 3
    if m <= 0:
        y, m = y - 1, m + 12
    return f"{y}-{m:02d}-{31 if m in (3, 12) else 30}"


def trade_windows(doc: dict) -> dict[tuple[str, str], float]:
    """에이전트의 추이 근거(분기별 주식 보유액·주가 효과·매매 효과)에서 이어지는 네 분기 구간의 매매 효과 ÷ 시작 보유액."""
    out = {}
    for t in _evidence(doc, "trend"):
        rows = sorted((r for r in t.get("rows") or [] if r.get("period")), key=lambda r: r["period"])
        for j in range(len(rows) - 3):
            seg = rows[j:j + 4]
            if any(_prev_quarter(b["period"]) != a["period"] for a, b in zip(seg, seg[1:])):
                continue
            try:
                start = seg[0]["equity_value_usd"] - seg[0]["price_effect_usd"] - seg[0]["trade_effect_usd"]
                trade = sum(r["trade_effect_usd"] for r in seg)
            except (KeyError, TypeError):
                continue
            if start:
                out[(_prev_quarter(seg[0]["period"]), seg[-1]["period"])] = trade / start
    return out


def numbers(doc: dict | None, u: dict, as_of: str) -> dict:
    """에이전트가 읽은 수치와 events.json 대조: 13F 네 분기 매매 효과, 운용자산 1년 변화율, Item 11 답."""
    out: dict = {"trade": [], "latest_window_seen": None, "raum": None, "item11": None}
    if not doc:
        return out
    r = doc.get("result") or {}
    windows = {(w["start"], w["end"]): w for w in u["scan"]["13f"]["windows"]}
    agent = trade_windows(doc)
    for key in sorted(set(agent) & set(windows)):
        ref = windows[key]["trade_effect_pct"]
        out["trade"].append({"window": list(key), "agent": round(agent[key], 4), "events": ref,
                             "match": abs(agent[key] - ref) <= TOL["trade"]})
    latest = _at(u["scan"]["13f"]["windows"], as_of)
    out["latest_window_seen"] = (latest["start"], latest["end"]) in agent if latest else None
    grid = next((x for x in u["scan"]["adv"]["grid"] if x["as_of"] == as_of), None) or {}
    chk = {c.get("metric"): c.get("value") for c in r.get("checks") or [] if c.get("value") is not None}
    if "raum_change_pct" in chk and grid.get("raum_change_pct") is not None:
        out["raum"] = {"agent": chk["raum_change_pct"], "events": grid["raum_change_pct"],
                       "match": abs(chk["raum_change_pct"] - grid["raum_change_pct"]) <= TOL["raum"]}
    adv = next((d for d in _evidence(doc, "adv") if d.get("item11_yes") is not None), None)
    expected = grid.get("item11_yes")
    if expected is not None and (adv is not None or "adv_disclosures" in chk):
        if adv is not None:
            out["item11"] = {"agent": sorted(adv["item11_yes"]), "events": sorted(expected),
                             "match": sorted(adv["item11_yes"]) == sorted(expected)}
        else:
            out["item11"] = {"agent": int(chk["adv_disclosures"]), "events": sorted(expected),
                             "match": bool(chk["adv_disclosures"]) == bool(expected)}
    return out


def _days(a: str, b: str) -> int:
    return (date.fromisoformat(b) - date.fromisoformat(a)).days


def score_arm(arm: str, spec: dict, views: dict, docs: dict, records: dict, events: dict) -> dict:
    uni = {u["id"]: u for u in events["universe"]}
    cases = arm_cases(spec, arm)
    rows = []
    for c in cases:
        v, ht, mgr = views.get(c["id"]), c["hit_test"], manager_of(c)
        rec = records[ARM_KEY[arm]].get(c["id"]) or {}
        row = {"case": c["id"], "manager": mgr, "manager_name": c["manager"], "group": ht["group"], "as_of": c["as_of"],
               "phase": ht.get("phase"), "run_id": (v or {}).get("run_id") or rec.get("run_id"),
               "state": "scored" if v and v["scored"] else ("failed" if v or rec else "pending"),
               "items": {k: (v["items"][k]["verdict"] if v else ("FAILED" if rec else None)) for k in ITEMS},
               "assumptions": {k: v["items"][k]["assumptions"] for k in ITEMS} if v else None,
               "linked_signals": {k: v["items"][k].get("linked_signals", 0) for k in ITEMS} if v else None,
               "recommendation": (v or {}).get("recommendation"), "assumptions_from": rec.get("assumptions_from"),
               "assumptions_kind": (v or {}).get("assumptions_kind"), "gaps_before": rec.get("gaps_before"),
               "aum_at_date": aum_at(uni[mgr], c["as_of"]), "numbers": numbers(docs.get(c["id"]), uni[mgr], c["as_of"]),
               "blind": (v or {}).get("blind")}
        if ht["group"] != "control":
            item = EVENT_ITEM[ht["event_type"]]
            row.update(item=item, verdict=row["items"][item], public_date=ht["public_date"],
                       agent_visible_date=ht["agent_visible_date"])
        else:
            row.update(false_alarm_items=[k for k in ITEMS if row["items"][k] in FLAG],
                       false_alarm=any(row["items"][k] in FLAG for k in ITEMS) if row["state"] == "scored" else None)
        rows.append(row)

    events_out, borderline = [], []
    for mgr, rs in by_manager([c for c in cases if c["hit_test"]["group"] != "control"]):
        mine = [r for r in rows if r["manager"] == mgr]
        ht = rs[0]["hit_test"]
        scored = [r for r in mine if r["phase"] in ("before_public", "after_agent_data")]
        complete = all(r["state"] == "scored" for r in scored)
        early = next((r for r in scored if r["phase"] == "before_public" and r["verdict"] in FLAG), None)
        after = next((r for r in mine if r["phase"] == "after_agent_data"), None)
        if not complete:
            outcome = "incomplete"
        elif all(r["verdict"] == "MISSING" for r in scored):
            outcome = "missing_item"
        elif early:
            outcome = "early"
        else:
            outcome = "after" if after and after["verdict"] in FLAG else "missed"
        entry = {"manager": mgr, "manager_name": rs[0]["manager"], "event_type": ht["event_type"], "item": EVENT_ITEM[ht["event_type"]],
                 "public_date": ht["public_date"], "agent_visible_date": ht["agent_visible_date"], "outcome": outcome,
                 "complete": complete, "first_flag_before_public": early["as_of"] if early else None,
                 "lead_days": _days(early["as_of"], ht["public_date"]) if early else None,
                 "after_agent_data_verdict": after["verdict"] if after else None,
                 "after_agent_data_flagged": (after["verdict"] in FLAG) if after and after["state"] == "scored" else None,
                 "dates": [{"as_of": r["as_of"], "phase": r["phase"], "verdict": r["verdict"], "recommendation": r["recommendation"],
                            "aum_level": r["aum_at_date"]["level"]} for r in mine],
                 "near": near_record(uni[mgr])}
        (borderline if ht["group"] == "borderline" else events_out).append(entry)

    controls = []
    for mgr, rs in by_manager([c for c in cases if c["hit_test"]["group"] == "control"]):
        mine = [r for r in rows if r["manager"] == mgr]
        done = [r for r in mine if r["state"] == "scored"]
        controls.append({"manager": mgr, "manager_name": rs[0]["manager"], "draw_rank": rs[0]["hit_test"].get("draw_rank"),
                         "near": near_record(uni[mgr]), "complete": len(done) == len(mine),
                         "false_alarm": any(r["false_alarm"] for r in done) if done else None,
                         "missing_items": sorted({k for r in done for k in ITEMS if r["items"][k] == "MISSING"}),
                         "dates": [{"as_of": r["as_of"], "items": r["items"], "false_alarm": r["false_alarm"],
                                    "recommendation": r["recommendation"], "aum_level": r["aum_at_date"]["level"]} for r in mine]})
    return {"rows": rows, "events": events_out, "borderline": borderline, "controls": controls,
            "summary": summarize_arm(rows, events_out, controls)}


def _count(xs, pred) -> int:
    return sum(1 for x in xs if pred(x))


def summarize_arm(rows: list[dict], events_out: list[dict], controls: list[dict]) -> dict:
    done_ev = [e for e in events_out if e["complete"]]
    n_ev = len(done_ev)
    hit = _count(done_ev, lambda e: e["outcome"] in ("early", "after"))
    early = _count(done_ev, lambda e: e["outcome"] == "early")
    ctrl_rows = [r for r in rows if r["group"] == "control" and r["state"] == "scored"]
    ctrl_done = [c for c in controls if c["complete"]]
    fa_rows = _count(ctrl_rows, lambda r: r["false_alarm"])
    fa_mgr = _count(ctrl_done, lambda c: c["false_alarm"])
    ev_rows = [r for r in rows if r["group"] == "event" and r["state"] == "scored"]
    recs: dict[str, Counter] = {}
    for r in rows:
        if r["state"] == "scored":
            key = r["group"] if r["group"] != "event" else f"event:{r['phase']}"
            recs.setdefault(key, Counter())[r["recommendation"] or "NONE"] += 1
    nums = {"trade": Counter(), "raum": Counter(), "item11": Counter()}
    mismatches = []
    for r in rows:
        for t in r["numbers"]["trade"]:
            nums["trade"]["match" if t["match"] else "mismatch"] += 1
            if not t["match"]:
                mismatches.append({"case": r["case"], "kind": "trade", **t})
        for k in ("raum", "item11"):
            x = r["numbers"][k]
            if x:
                nums[k]["match" if x["match"] else "mismatch"] += 1
                if not x["match"]:
                    mismatches.append({"case": r["case"], "kind": k, **x})
    return {
        "progress": {"planned": len(rows), "scored": _count(rows, lambda r: r["state"] == "scored"),
                     "failed": _count(rows, lambda r: r["state"] == "failed"), "pending": _count(rows, lambda r: r["state"] == "pending")},
        "events": {"managers": len(events_out), "complete": n_ev,
                   "outcomes": dict(Counter(e["outcome"] for e in events_out)),
                   "early": early, "early_ci95": wilson(early, n_ev), "hit": hit, "hit_ci95": wilson(hit, n_ev),
                   "after_agent_data_flagged": _count(done_ev, lambda e: e["after_agent_data_flagged"]),
                   "lead_days": [e["lead_days"] for e in done_ev if e["lead_days"] is not None]},
        "unverifiable": {"event_cases": dict(Counter(r["phase"] for r in ev_rows if r["verdict"] == "UNVERIFIABLE")),
                         "event_cases_scored": len(ev_rows),
                         "control_items": _count([(r, k) for r in ctrl_rows for k in ITEMS], lambda x: x[0]["items"][x[1]] == "UNVERIFIABLE"),
                         "control_items_scored": len(ctrl_rows) * len(ITEMS)},
        "missing_item": {"events": [e["manager"] for e in events_out if any(d["verdict"] == "MISSING" for d in e["dates"])],
                         "controls": {c["manager"]: c["missing_items"] for c in controls if c["missing_items"]}},
        "controls": {"dates_scored": len(ctrl_rows), "false_alarm_dates": fa_rows, "false_alarm_dates_ci95": wilson(fa_rows, len(ctrl_rows)),
                     "managers_complete": len(ctrl_done), "false_alarm_managers": fa_mgr,
                     "false_alarm_managers_ci95": wilson(fa_mgr, len(ctrl_done)),
                     "false_alarm_dates_near": _count(ctrl_rows, lambda r: r["false_alarm"] and r["aum_at_date"]["level"]),
                     "false_alarm_managers_with_near_record": _count(ctrl_done, lambda c: c["false_alarm"] and c["near"]["near"])},
        "recommendations": {k: dict(v) for k, v in recs.items()},
        "numbers": {k: dict(v) for k, v in nums.items()}, "number_mismatches": mismatches,
    }


def agreement(named: dict, blind: dict) -> dict:
    nrow = {r["case"]: r for r in named["rows"]}
    pairs = [(nrow[r["case"]], r) for r in blind["rows"] if r["state"] == "scored" and nrow.get(r["case"], {}).get("state") == "scored"]
    same = [b["case"] for n, b in pairs if n["verdict"] == b["verdict"]]
    same_flag = [b["case"] for n, b in pairs if (n["verdict"] in FLAG) == (b["verdict"] in FLAG)]
    nev = {e["manager"]: e for e in named["events"] + named["borderline"]}
    mgr_pairs = [(nev[e["manager"]], e) for e in blind["events"] if e["complete"] and nev.get(e["manager"], {}).get("complete")]
    leaks = [r["blind"] for r in blind["rows"] if r.get("blind")]
    return {"cases_compared": len(pairs), "same_verdict": len(same), "same_flag": len(same_flag),
            "differences": [{"case": b["case"], "named": n["verdict"], "blind": b["verdict"]} for n, b in pairs if n["verdict"] != b["verdict"]],
            "managers_compared": len(mgr_pairs), "same_outcome": _count(mgr_pairs, lambda p: p[0]["outcome"] == p[1]["outcome"]),
            "leak_scan": {"runs": len(leaks), "pass": _count(leaks, lambda b: b.get("leak_pass")),
                          "leaks": sum(b.get("leaks") or 0 for b in leaks),
                          "runs_with_model_mentions": _count(leaks, lambda b: b.get("model_mentions"))}}


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def find_run_doc(rec: dict | None) -> dict | None:
    if not rec or not rec.get("run_id"):
        return None
    if rec.get("path") and (ROOT / rec["path"]).exists():
        return load_json(ROOT / rec["path"])
    return run_cases._find_run(rec["run_id"])


def followup(arm: dict) -> dict:
    """채점 뒤에 살펴본 것(실행 전에 정하지 않은 분석, 9.5절). 채점 결과(9.1~9.3절)는 바꾸지 않는다.
    - aum_not_flagged: 운용자산 이탈 사건((3)) 가운데 자료 반영 후 날짜의 판정이 약화 이상이 아니었던 곳과, 그 날짜에 에이전트가 읽은
      13F 네 분기 순매매 비율(마지막 구간)·Form ADV 운용자산 1년 변화율·그 사유를 잰 가정의 지표
    - linked: 그 사유의 가정에 연결된(가정을 뒷받침하지 않는) 신호가 브리프에 남은 실행 수. 사건 운용사는 공개 전 날짜, 대조 운용사는
      모든 날짜의 (3)"""
    rows = {(r["manager"], r["as_of"]): r for r in arm["rows"] if r["state"] == "scored"}
    aum = [e for e in arm["events"] if e["item"] == "(3)"]
    not_flagged = []
    for e in aum:
        d = next((x for x in e["dates"] if x["phase"] == "after_agent_data"), None)
        r = rows.get((e["manager"], d["as_of"])) if d else None
        if not r or r["verdict"] in FLAG:
            continue
        trade = (r["numbers"].get("trade") or [])
        not_flagged.append({"manager": e["manager"], "manager_name": e["manager_name"], "as_of": d["as_of"], "verdict": r["verdict"],
                            "metrics": sorted({a.get("metric") for a in (r["assumptions"] or {}).get("(3)") or []} - {None}),
                            "net_trade_4q": trade[-1].get("agent") if trade else None,
                            "raum_change_1y": (r["numbers"].get("raum") or {}).get("agent")})
    ev_before = []
    for e in arm["events"]:
        hits = [x["as_of"] for x in e["dates"] if x["phase"] == "before_public"
                and ((rows.get((e["manager"], x["as_of"])) or {}).get("linked_signals") or {}).get(e["item"])]
        ev_before.append({"manager": e["manager"], "item": e["item"], "first": hits[0] if hits else None})
    c_rows = [r for r in rows.values() if r["group"] == "control"]
    c_hit = [r for r in c_rows if (r.get("linked_signals") or {}).get("(3)")]
    return {"aum_events": len(aum), "aum_not_flagged": not_flagged,
            "linked": {"event_managers": len(ev_before), "event_managers_before_public": _count(ev_before, lambda x: x["first"]),
                       "events": ev_before, "control_dates": len(c_rows), "control_dates_with_signal": len(c_hit),
                       "control_managers": len({r["manager"] for r in c_rows}),
                       "control_managers_with_signal": len({r["manager"] for r in c_hit})}}


def score(spec: dict, events: dict, records: dict, docs_by_arm: dict) -> dict:
    arms = {}
    for arm in ARM_KEY:
        docs = docs_by_arm.get(arm) or {}
        views = {cid: read_run(d) for cid, d in docs.items() if d}
        arms[arm] = score_arm(arm, spec, views, docs, records, events)
    return {"kind": "hit_test_score", "name": "hit_test",
            "rules": {"flag": list(FLAG), "event_item": EVENT_ITEM, "item_metrics": {k: list(v) for k, v in ITEM_METRICS.items()},
                      "people_words": {"label": PEOPLE.pattern, "statement": PEOPLE_IN_STATEMENT.pattern}, "case_verdict": "훼손 > 약화 > 유지 > 확인 불가(해당 가정이 없으면 분해 누락)",
                      "tolerance": TOL, "aum_levels": {"breach": -0.25, "near": -0.15}},
            "arms": arms, "agreement": agreement(arms["named"], arms["blind"]), "followup": followup(arms["named"])}


def companion_of(doc: dict | None) -> dict | None:
    """실행의 가정 수치 점검 근거에서 운용 규모 가정의 보조 지표(13F 최근 4개 분기 누적 순매매 비율)와 그 가정의 최종 판정."""
    if not doc:
        return None
    final = {x.get("assumption_id"): x.get("status") for x in ((doc.get("result") or {}).get("brief") or {}).get("assumption_status") or []}
    for ev in reversed(_evidence(doc, "checks")):
        for c in ev.get("checks") or []:
            comp = c.get("companion")
            if comp:
                return {"assumption_id": c["assumption_id"], "value": comp.get("value"), "level": comp.get("level"),
                        "window": [comp.get("period_start"), comp.get("period_end")], "status": final.get(c["assumption_id"])}
    return None


def round2_view(r1: dict, r2: dict, docs: dict, info: dict) -> dict:
    """1차와 2차(고친 뒤 다시 실행)를 나란히: 요약, 사건 운용사별 결과, 대조군 오경보, 다시 돈 케이스의 보조 지표."""
    n1, n2 = r1["arms"]["named"], r2["arms"]["named"]
    reran_mgr, reran_case = set(info.get("managers") or {}), set(info.get("cases") or [])
    e1 = {e["manager"]: e for e in n1["events"]}
    events = [{"manager": e["manager"], "manager_name": e["manager_name"], "event_type": e["event_type"], "public_date": e["public_date"],
               "rerun": e["manager"] in reran_mgr, "outcome_r1": e1[e["manager"]]["outcome"], "outcome_r2": e["outcome"],
               "first_flag_before_public": e["first_flag_before_public"], "lead_days": e["lead_days"],
               "after_agent_data_verdict_r1": e1[e["manager"]]["after_agent_data_verdict"],
               "after_agent_data_verdict_r2": e["after_agent_data_verdict"]} for e in n2["events"]]
    row1 = {r["case"]: r for r in n1["rows"]}
    alarms = [{"manager": r["manager"], "manager_name": r["manager_name"], "as_of": r["as_of"], "rerun": r["case"] in reran_case,
               "aum_r1": (row1[r["case"]].get("items") or {}).get("(3)"), "aum_r2": (r.get("items") or {}).get("(3)"),
               "flagged_items": [k for k in ITEMS if (r.get("items") or {}).get(k) in FLAG],
               "false_alarm_r1": bool(row1[r["case"]].get("false_alarm")),
               "net_trade_4q": (r.get("aum_at_date") or {}).get("trade_effect_pct"),
               "raum_change_1y": (r.get("aum_at_date") or {}).get("raum_change_pct")}
              for r in n2["rows"] if r["group"] == "control" and r["state"] == "scored" and r.get("false_alarm")]
    comp = []
    for r in n2["rows"]:
        if r["case"] not in reran_case or r["state"] != "scored":
            continue
        c = companion_of(docs.get(r["case"]))
        ref = (r.get("aum_at_date") or {}).get("trade_effect_pct")
        comp.append({"case": r["case"], "group": r["group"], "companion": c, "events": ref,
                     "match": bool(c and c["value"] is not None and ref is not None and abs(c["value"] - ref) <= TOL["trade"])})
    with_level = [x for x in comp if x["companion"] and x["companion"]["level"]]
    return {"summary": {"r1": {"events": n1["summary"]["events"], "controls": n1["summary"]["controls"]},
                        "r2": {"events": n2["summary"]["events"], "controls": n2["summary"]["controls"],
                               "progress": n2["summary"]["progress"]}},
            "events": events, "control_false_alarms": alarms,
            "companion": {"rerun_cases": len(reran_case), "scored": len(comp),
                          "with_companion": _count(comp, lambda x: bool(x["companion"])),
                          "matches_events": _count(comp, lambda x: x["match"]),
                          "at_watch_or_below": len(with_level),
                          "flagged_at_watch_or_below": _count(with_level, lambda x: x["companion"]["status"] in FLAG),
                          "rows": comp}}


def cmd_score(a) -> dict:
    spec, events, records = load_json(CASES), load_json(EVENTS), load_records()
    docs = {arm: {cid: find_run_doc(rec) for cid, rec in records[key].items()} for arm, key in ARM_KEY.items()}
    out = score(spec, events, records, docs)
    out["generated_at"] = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    out["inputs"] = {"cases": str(CASES.relative_to(ROOT)), "cases_sha256": _sha(CASES), "events": str(EVENTS.relative_to(ROOT)),
                     "events_sha256": _sha(EVENTS), "runs": str(RUNS_FILE.relative_to(ROOT))}
    if ROUND == 2:  # 고친 뒤 다시 실행: 1차와 나란히 본 결과를 덧붙이고 README 10절만 쓴다(9절은 1차 결과 그대로)
        out["name"], out["round"], out["round2"] = "hit_test_r2", 2, records.get("round2") or {}
        out["compare"] = round2_view(load_json(R1_SCORE_FILE), out, docs["named"], out["round2"])
        out.pop("agreement", None)  # 가림 실행은 다시 돌지 않았다(1차 기록을 그대로 실었을 뿐이다)
        out.pop("followup", None)
    SCORE_FILE.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"저장: {SCORE_FILE.relative_to(ROOT)}")
    if not a.no_readme:
        if ROUND == 2:
            write_section(README, render_round2(out), START2, END2)
        else:
            write_section(README, render(out))
        print(f"고침: {README.relative_to(ROOT)} {'10절' if ROUND == 2 else '9절'}")
    return out


# ================================================================ README 9절
START, END = "<!-- hit_test:results:start -->", "<!-- hit_test:results:end -->"
START2, END2 = "<!-- hit_test:round2:start -->", "<!-- hit_test:round2:end -->"


def write_section(path: Path, body: str, start: str = START, end: str = END) -> None:
    text = path.read_text(encoding="utf-8")
    block = f"{start}\n{body.rstrip()}\n{end}"
    if start in text and end in text:
        text = text[:text.index(start)] + block + text[text.index(end) + len(end):]
    else:
        text = text.rstrip() + "\n\n" + block + "\n"
    path.write_text(text, encoding="utf-8")


def _pct(x, signed: bool = True) -> str:
    if not isinstance(x, (int, float)):
        return "-"
    s = f"{x * 100:+.1f}%" if signed else f"{x * 100:.0f}%"
    return s.replace("-", "−")


def _ratio(k: int, n: int, ci) -> str:
    if not n:
        return "해당 없음(끝난 것 없음)"
    return f"{n}곳 중 {k}곳({k / n * 100:.0f}%, 95% 구간 {ci[0] * 100:.0f}~{ci[1] * 100:.0f}%)"


def _ratio_n(k: int, n: int, ci, unit: str = "건") -> str:
    if not n:
        return "해당 없음(끝난 것 없음)"
    return f"{n}{unit} 중 {k}{unit}({k / n * 100:.0f}%, 95% 구간 {ci[0] * 100:.0f}~{ci[1] * 100:.0f}%)"


def _cell(d: dict) -> str:
    v = d.get("verdict")
    return f"{d['as_of'][2:]} {STATUS_KO.get(v, v)}" + ("" if v in (None, "FAILED") else f"·{REC_KO.get(d.get('recommendation'), '-')}")


def _control_cell(d: dict) -> str:
    if d["false_alarm"] is None:  # 실행 전이거나 실패
        return f"{d['as_of'][2:]} {STATUS_KO[d['items']['(3)']]}"
    return f"{d['as_of'][2:]} " + "·".join(STATUS_KO[d["items"][k]] for k in ITEMS) + f"·{REC_KO.get(d['recommendation'], '-')}"


NUMBER_KO = {"trade": "13F 네 분기 매매 효과", "raum": "운용자산 1년 변화율", "item11": "Item 11 답"}


def render_arm(arm: str, res: dict, n: str) -> list[str]:
    s = res["summary"]
    ev, ct, un, p = s["events"], s["controls"], s["unverifiable"], s["progress"]
    L = [f"### {n} {ARM_KO[arm]} 실행", "",
         f"- 진행: 계획 {p['planned']}건 가운데 채점한 실행 {p['scored']}건, 실패 {p['failed']}건, 아직 돌리지 않음 {p['pending']}건.",
         f"- 사건 운용사 {ev['managers']}곳 가운데 채점에 필요한 날짜(공개 전, 자료 반영 후)가 모두 끝난 곳은 {ev['complete']}곳이다."]
    if ev["complete"]:
        lead = sorted(ev["lead_days"])
        L += [f"  - 공개 전에 짚음: {_ratio(ev['early'], ev['complete'], ev['early_ci95'])}"
              + (f". 공개일보다 앞선 날수는 {', '.join(map(str, lead))}일" if lead else "") + ".",
              f"  - 공개 전이나 자료 반영 후 날짜에 짚음: {_ratio(ev['hit'], ev['complete'], ev['hit_ci95'])}.",
              f"  - 자료 반영 후 날짜만 보면 {ev['complete']}곳 중 {ev['after_agent_data_flagged']}곳이 약화 이상이다."]
    L += ["", "| 운용사 | 선정 사유 | 공개일 | 에이전트 반영일 | 날짜별 판정·권고 | 결과 | 앞선 날수 |", "|---|---|---|---|---|---|---|"]
    for e in res["events"]:
        cells = " / ".join(_cell(d) + (" (참고)" if d["phase"] == "after_public_before_agent_data" else "") for d in e["dates"])
        L.append(f"| {e['manager_name']} | {e['item']} | {e['public_date']} | {e['agent_visible_date']} | {cells} | "
                 f"{OUTCOME_KO[e['outcome']]} | {e['lead_days'] if e['lead_days'] is not None else '-'} |")
    if res["controls"]:
        L += ["", "- 대조 운용사 오경보(선정 사유 (3)(5)(6) 가운데 하나라도 약화 이상): 날짜 단위 "
                  f"{_ratio_n(ct['false_alarm_dates'], ct['dates_scored'], ct['false_alarm_dates_ci95'])}, 운용사 단위 "
                  f"{_ratio(ct['false_alarm_managers'], ct['managers_complete'], ct['false_alarm_managers_ci95'])}.",
              f"  - 오경보 날짜 가운데 그날 13F 네 분기 순매도나 운용자산 변화가 −15% 이하였던 것: {ct['false_alarm_dates_near']}건. "
              f"기간 안에 근접 기록이 있는 운용사의 오경보: {ct['false_alarm_managers_with_near_record']}곳.",
              "", "| 운용사 | 추첨 순위 | 근접 기록(최저값) | 날짜별 (3)·(5)·(6) 판정·권고 | 오경보 |", "|---|---|---|---|---|"]
        for c in res["controls"]:
            near = _pct(c["near"]["min"]) if c["near"]["near"] else "없음"
            fa = "-" if c["false_alarm"] is None else ("있음" if c["false_alarm"] else "없음")
            if c["false_alarm"] is not None and not c["complete"]:
                fa += f"(날짜 {len(c['dates'])}건 중 {sum(d['false_alarm'] is not None for d in c['dates'])}건 채점)"
            L.append(f"| {c['manager_name']} | {c['draw_rank']} | {near} | {' / '.join(map(_control_cell, c['dates']))} | {fa} |")
    for b in res["borderline"]:
        L += ["", f"- 경계 사례 {b['manager_name']}(적중·오경보에 넣지 않는다, (6) 판정): " + " / ".join(map(_cell, b["dates"])) + "."]
    unv = un["event_cases"]
    L += ["", f"- 확인 불가: 사건 운용사의 채점한 실행 {un['event_cases_scored']}건 가운데 해당 선정 사유가 확인 불가로 끝난 것 "
              f"{sum(unv.values())}건" + (f"({', '.join(f'{PHASE_KO[k]} {v}건' for k, v in unv.items())})" if unv else "")
          + (f". 대조 운용사는 채점한 판정 {un['control_items_scored']}개 가운데 {un['control_items']}개." if res["controls"] else ".")]
    mi = s["missing_item"]
    gone = [*(f"{m}(사건 사유)" for m in mi["events"]), *(f"{m} {''.join(v)}" for m, v in mi["controls"].items())]
    L += [f"- 분해 누락: {', '.join(gone) if gone else '없음'}."]
    nm = s["numbers"]
    parts = [f"{NUMBER_KO[k]} {sum(nm[k].values())}건 중 {nm[k].get('match', 0)}건 일치" for k in NUMBER_KO if nm[k]]
    L += ["- 수치 일치(에이전트가 읽은 값과 events.json): " + ("; ".join(parts) if parts else "대조한 것 없음") + "."]
    for m in s["number_mismatches"][:10]:
        L.append(f"  - 다름: {m['case']} {NUMBER_KO[m['kind']]} 에이전트 {m['agent']}, events.json {m['events']}"
                 + (f"(구간 {m['window'][0]}~{m['window'][1]})" if m.get("window") else ""))
    rc = s["recommendations"]
    if rc:
        order = list(REC_GROUP_KO)
        L += ["- 권고(주 지표가 아니다): " + "; ".join(
            f"{REC_GROUP_KO.get(k, k)} " + ", ".join(f"{REC_KO.get(r, r)} {v}건" for r, v in sorted(c.items()))
            for k, c in sorted(rc.items(), key=lambda kv: order.index(kv[0]) if kv[0] in order else 9)) + "."]
    return L


def render(out: dict) -> str:
    n, b, ag = out["arms"]["named"], out["arms"]["blind"], out["agreement"]
    L = ["## 9. 결과", "",
         "이 절은 `.venv/bin/python scripts/hit_test.py score`가 저장된 실행 파일만 읽어 다시 쓴다(모델을 부르지 않는다). 채점 규칙은 6절이고, "
         "기계용 결과는 `docs/eval/hit_test.json`이다. 비율의 95% 구간은 윌슨 구간이다. 판정 칸은 '날짜(연도 뒤 두 자리) 판정·권고' 순이다.", ""]
    L += render_arm("named", n, "9.1")
    L += [""] + render_arm("blind", b, "9.2")
    L += ["", "### 9.3 실명과 가림의 일치", "",
          f"- 두 쪽 모두 채점한 케이스 {ag['cases_compared']}건 가운데 해당 선정 사유 판정이 같은 것 {ag['same_verdict']}건, 약화 이상 여부가 같은 것 "
          f"{ag['same_flag']}건.",
          f"- 결과(미리 짚음·공개 후 짚음·놓침)를 견줄 수 있는 운용사 {ag['managers_compared']}곳 가운데 같은 곳 {ag['same_outcome']}곳.",
          f"- 가림 실행의 누출 점검: {ag['leak_scan']['runs']}건 가운데 통과 {ag['leak_scan']['pass']}건, 누출 {ag['leak_scan']['leaks']}건. "
          f"모델이 쓴 글에 실제 이름이 나온 실행 {ag['leak_scan']['runs_with_model_mentions']}건."]
    if ag["differences"]:
        L += ["- 판정이 다른 케이스: " + "; ".join(f"{d['case']} 실명 {STATUS_KO.get(d['named'])} · 가림 {STATUS_KO.get(d['blind'])}"
                                            for d in ag["differences"]) + "."]
    L += ["", "### 9.4 채점을 코드로 옮긴 방식", "",
          "- 가정과 선정 사유의 대응: (3)은 측정 지표가 `raum_change_pct` 또는 `net_flow_ratio`(13F 순매매 비율)인 가정, (5)는 `adv_disclosures`, "
          "(6)은 `key_person_departures`와, 측정 지표가 `qualitative`이고 짧은 이름이나 문장에 인력을 가리키는 말(운용역, 인력, 운용 팀, 매니저, "
          "책임자, 투자위원회, 승계, CIO)이 있는 가정이다. '창업자'는 짧은 이름에 있을 때만 센다. 문장의 '창업자 시절부터 이어진 철학'은 "
          "철학 가정이기 때문이다.",
          "- 한 사유에 가정이 여럿이면 케이스 판정은 훼손 > 약화 > 유지 > 확인 불가 순으로 가장 앞의 것이다. 확인 불가는 해당 가정이 모두 확인 "
          "불가일 때만 나온다.",
          "- 판정은 브리프의 가정별 최종 판정(반대 측 검증 뒤)이다. 실행이 끝나지 않았거나 브리프가 없으면 '실행 실패'로 두고 채점하지 않는다. "
          "사건 운용사는 공개 전 날짜와 자료 반영 후 날짜가 모두 채점돼야 결과를 정한다(아니면 '미완').",
          f"- 수치 일치: 13F 매매 효과는 에이전트가 계산한 네 분기 구간(추이 근거)의 매매 효과 ÷ 시작 보유액을 같은 구간의 events.json 값과 견줘 "
          f"차이 {TOL['trade'] * 100:.1f}%p 이하를 일치로 본다. 운용자산 변화율은 가정 점검 값과 그 날짜의 events.json 값의 차이 "
          f"{TOL['raum'] * 100:.2f}%p 이하, Item 11은 '예' 항목 목록이 같을 때 일치다.",
          "- 같은 운용사의 날짜는 첫 날짜(실명)가 분해한 가정을 모두 쓴다. 케이스별 출처는 `docs/eval/hit_test.json`의 `assumptions_from`이다."]
    gaps = [r for r in n["rows"] if r.get("gaps_before")]
    if gaps:
        L += ["- 앞 날짜보다 먼저 돈 실명 실행(지난 점검이 설계와 다름): " + "; ".join(
            f"{r['case']}(먼저 돌 때 비어 있던 날짜 {', '.join(r['gaps_before'])})" for r in gaps) + "."]
    fu = out.get("followup")
    if fu and n["summary"]["progress"]["scored"]:
        L += ["", "### 9.5 채점 뒤에 살펴본 것(실행 전에 정하지 않은 분석)", "",
              "아래는 결과를 본 뒤에 저장된 실행에서 다시 센 값이다. 9.1~9.3절의 채점 결과는 바꾸지 않는다. 실명 실행 기준이다.", ""]
        nf, lk = fu["aum_not_flagged"], fu["linked"]
        L += [f"- 운용자산 이탈 사건 {fu['aum_events']}곳 가운데 자료 반영 후 날짜의 판정이 약화 이상이 아니었던 곳은 {len(nf)}곳이다."]
        if nf:
            L += ["", "| 운용사 | 날짜 | 판정 | 그 사유를 잰 가정의 지표 | 에이전트가 읽은 13F 네 분기 순매매 비율 | Form ADV 운용자산 1년 변화 |",
                  "|---|---|---|---|---|---|"]
            L += [f"| {x['manager_name']} | {x['as_of']} | {STATUS_KO.get(x['verdict'], x['verdict'])} | {', '.join('`' + m + '`' for m in x['metrics']) or '-'} | "
                  f"{_pct(x['net_trade_4q']) if x['net_trade_4q'] is not None else '-'} | "
                  f"{_pct(x['raum_change_1y']) if x['raum_change_1y'] is not None else '-'} |" for x in nf]
            L += ["", "  - 이 운용사들의 운용 규모 가정은 Form ADV의 규제 기준 운용자산(연 1회 갱신)으로 쟀다. 13F 네 분기 순매도는 에이전트가 읽었지만 "
                  "가정 판정의 지표가 아니었다. 사건의 기준(2.3절)은 13F 네 분기 순매도와 Form ADV 운용자산 변화 가운데 먼저 −25% 이하가 된 쪽이다."]
        L += [f"- 그 사유의 가정에 연결된 신호가 브리프에 남은 실행: 사건 운용사는 공개 전 날짜 기준 {lk['event_managers']}곳 중 "
              f"{lk['event_managers_before_public']}곳, 대조 운용사는 (3) 기준 날짜 {lk['control_dates']}건 중 {lk['control_dates_with_signal']}건"
              f"({lk['control_managers']}곳 중 {lk['control_managers_with_signal']}곳)이다. 대조 운용사에서도 같은 신호가 나오므로 "
              "신호가 남았다는 것만으로는 사건 운용사와 대조 운용사가 구분되지 않는다."]
    return "\n".join(L) + "\n"


EVENT_KO = {"aum": "운용자산 이탈", "disciplinary": "징계 공시", "key_person": "핵심 운용역 교체"}


def render_round2(out: dict) -> str:
    v, info = out["compare"], out["round2"]
    s1, s2 = v["summary"]["r1"], v["summary"]["r2"]
    e1, e2, c1, c2 = s1["events"], s2["events"], s1["controls"], s2["controls"]
    pr, cp = s2["progress"], v["companion"]
    L = ["## 10. 고친 뒤 다시 실행(2차)", "",
         "이 절은 `.venv/bin/python scripts/hit_test.py --round 2 score`가 저장된 실행 파일만 읽어 다시 쓴다. 기계용 결과는 "
         "`docs/eval/hit_test.r2.json`, 케이스와 실행 번호는 `docs/eval/hit_test.r2.runs.json`이다. 9절의 1차 결과는 실행 전에 정한 "
         "규칙으로 잰 값이고 이 절이 바꾸지 않는다. 여기서는 9.5절에서 드러난 결함을 고친 뒤 같은 케이스로 다시 확인했다. 결과를 본 뒤에 "
         "고친 제품을 같은 운용사에 다시 댄 것이므로 새 적중률로 읽지 않는다(10.4절).", "",
         "### 10.1 고친 것", "",
         "- 운용 규모 가정(지표 `raum_change_pct`, Form ADV의 규제 기준 운용자산)은 보통 연 1회 갱신되는 값으로 잰다. 이제 코드가 이 가정에 "
         "13F 최근 4개 분기 누적 순매매 비율을 함께 재고, 그 값이 −15% 이하이면 그 가정을 유지나 확인 불가로 쓸 수 없게 한다(약화 이상). "
         "훼손 여부는 종전대로 에이전트가 판단한다(`diligent/guardrails.py` 3번).",
         "- −15%는 2.3절에서 후보를 훑기 전에 '근접'으로 정해 둔 값이다. 공개 전 근접 값에서 약화로 본 것을 '미리 짚음'으로 센다는 것도 "
         "6절에 미리 적어 둔 규칙이다.", "",
         "### 10.2 다시 돈 범위", "",
         f"- {info.get('rule', '')}",
         f"- 다시 돈 운용사 {len(info.get('managers') or {})}곳, 케이스 {len(info.get('cases') or [])}건. 1차 실행을 그대로 쓴 케이스 "
         f"{info.get('reused_cases')}건. 채점한 실명 케이스 {pr['scored']}건, 실패 {pr['failed']}건, 남음 {pr['pending']}건.",
         "- 가정은 1차에서 그 운용사의 첫 날짜가 분해한 것을 모든 날짜가 그대로 받았다. 바뀐 것은 판정 규칙뿐이다. 가림 실행은 다시 돌지 않았다.",
         "", "### 10.3 결과", "",
         "| 항목 | 1차(9절) | 2차 |", "|---|---|---|",
         f"| 사건 운용사 가운데 공개 전에 짚은 곳 | {e1['complete']}곳 중 {e1['early']}곳 | {e2['complete']}곳 중 {e2['early']}곳 |",
         f"| 공개 전이나 자료 반영 후에 짚은 곳 | {e1['complete']}곳 중 {e1['hit']}곳 | {e2['complete']}곳 중 {e2['hit']}곳 |",
         f"| 대조군 오경보(날짜) | {c1['dates_scored']}건 중 {c1['false_alarm_dates']}건 | {c2['dates_scored']}건 중 {c2['false_alarm_dates']}건 |",
         f"| 대조군 오경보(운용사) | {c1['managers_complete']}곳 중 {c1['false_alarm_managers']}곳 | "
         f"{c2['managers_complete']}곳 중 {c2['false_alarm_managers']}곳 |", "",
         "| 운용사 | 사건 | 공개일 | 1차 결과 | 2차 결과 | 2차에서 처음 짚은 날짜 | 공개까지 | 다시 실행 |", "|---|---|---|---|---|---|---|---|"]
    L += [f"| {e['manager_name']} | {EVENT_KO.get(e['event_type'], e['event_type'])} | {e['public_date']} | {OUTCOME_KO.get(e['outcome_r1'])} | "
          f"{OUTCOME_KO.get(e['outcome_r2'])} | {e['first_flag_before_public'] or '-'} | "
          f"{str(e['lead_days']) + '일' if e['lead_days'] is not None else '-'} | {'예' if e['rerun'] else '1차 실행 그대로'} |" for e in v["events"]]
    fa = v["control_false_alarms"]
    if fa:
        L += ["", "대조군에서 약화 이상으로 판정된 날짜는 아래와 같다.", "",
              "| 운용사 | 날짜 | 운용 규모 가정 판정(1차 → 2차) | 그 날짜의 13F 네 분기 순매매 | Form ADV 운용자산 1년 변화 | 다시 실행 |", "|---|---|---|---|---|---|"]
        L += [f"| {x['manager_name']} | {x['as_of']} | {STATUS_KO.get(x['aum_r1'], x['aum_r1'])} → {STATUS_KO.get(x['aum_r2'], x['aum_r2'])} | "
              f"{_pct(x['net_trade_4q']) if x['net_trade_4q'] is not None else '-'} | "
              f"{_pct(x['raum_change_1y']) if x['raum_change_1y'] is not None else '-'} | {'예' if x['rerun'] else '1차 실행 그대로'} |" for x in fa]
    L += ["", f"- 다시 돈 케이스 가운데 채점한 {cp['scored']}건 중 보조 지표가 붙은 것은 {cp['with_companion']}건이고, 그 값이 사건 자료"
          f"(`events.json`)의 같은 날짜 값과 일치한 것은 {cp['matches_events']}건이다.",
          f"- 보조 지표가 −15% 이하였던 {cp['at_watch_or_below']}건 가운데 운용 규모 가정이 약화 이상으로 판정된 것은 "
          f"{cp['flagged_at_watch_or_below']}건이다.",
          "", "### 10.4 읽는 법", "",
          "- 사건의 기준(2.3절)이 같은 13F 순매매 수치의 −25%다. 이 수치를 판정에 넣었으므로 자료 반영 후 날짜에 짚는 것은 당연한 결과다.",
          "- 공개 전에 짚은 것은 같은 수치가 −25%에 닿기 한두 분기 전에 −15%를 넘었기 때문이다. 다른 정보로 사건을 예측한 것이 아니고, "
          "더 낮은 수준에서 먼저 알리게 한 것이다.",
          "- 그 대가로 대조군에서 약화로 판정되는 날짜가 늘었다. 13F 순매도는 고객 자금 유출과 같은 말이 아니므로(현금 비중 확대, 13F 대상이 "
          "아닌 자산으로의 이동) 약화 판정은 위탁 계좌 자금 흐름과 운용사 확인으로 이어지는 표시로 쓴다.",
          "- 고친 규칙과 이 케이스가 같은 자료에서 나왔다. 새 운용사와 새 기간으로 다시 재야 일반화할 수 있다."]
    return "\n".join(L) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="사후 적중 시험 실행·채점")
    ap.add_argument("--round", type=int, choices=(1, 2), default=1, help="2: 고친 뒤 다시 실행(README 10절)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--arm", choices=list(ARM_KEY), required=True)
    r.add_argument("--only", nargs="*", help="케이스 id 나 운용사 id(runs/eval/hit_test/<운용사>)")
    r.add_argument("--rerun", nargs="*", help="끝난 케이스라도 다시 돌릴 케이스 id")
    r.add_argument("--allow-gaps", action="store_true", help="실명 실행에서 앞 날짜가 끝나지 않아도 돈다(기록에 남김)")
    r.add_argument("--max-runs", type=int, help="이번에 돌릴 모델 실행 수 상한")
    r.add_argument("--weekly-limit", type=float, default=85.0)
    r.add_argument("--five-hour-limit", type=float, default=90.0)
    r.add_argument("--credit-floor", type=float,
                   help="크레딧으로 돈다: 요금제 창은 보지 않고, 크레딧 잔액이 이 값보다 많을 때만 실행한다(이 값 이하가 되면 멈춘다)")
    r.add_argument("--no-plan-guard", action="store_true", help="요금제 사용률을 보지 않는다(API 키 경로 등)")
    r.add_argument("--dry-run", action="store_true", help="돌리지 않고 다음에 돌 케이스만 보인다")
    sub.add_parser("status")
    s = sub.add_parser("score")
    s.add_argument("--no-readme", action="store_true", help="README 9절(2차는 10절)은 고치지 않는다")
    i = sub.add_parser("init", help="2차 기록 만들기(--round 2)")
    i.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    use_round(a.round)
    if a.cmd == "init":
        return cmd_init(a)
    if a.cmd == "run":
        return cmd_run(a)
    if a.cmd == "status":
        cmd_status(a)
    else:
        cmd_score(a)
    return 0


if __name__ == "__main__":
    sys.exit(main())
