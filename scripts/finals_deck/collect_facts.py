"""결선 발표 자료(docs/finals/deck)에 쓰는 숫자를 모아 data/facts.json 에 쓴다. 모델 호출은 하지 않는다.

숫자마다 value(계산에 쓰는 값), display(화면 글자), source(파일 경로#위치 또는 명령)를 붙인다.
발표 자료 화면(deck.js)은 이 파일과 손으로 채우는 data/manual.json 만 읽고, 쪽마다 쓴 숫자의 출처를 쪽 아래에 적는다.

읽는 곳
- 저장소(이 작업 트리): demo_runs/, docs/eval/, docs/governance/, diligent/(역할별 도구·끈 기능·스킬), tests/
- 앱 루트(공용 체크아웃, git common dir 의 부모): runs/(일괄 점검 대기열, 12-05 실행, 상태 점검 기록, 가림 점검), .env
  runs/ 는 저장소에 없다. 앱 루트를 못 찾거나 파일이 없으면 그 묶음은 지난 facts.json 값을 그대로 두고 stale 로 표시한다.

  <앱 루트>/.venv/bin/python scripts/finals_deck/collect_facts.py [--app-root 경로] [--pytest] [--gitleaks 실행파일] [--grounding-repro [결과 파일]]
    --pytest    전체 단위 테스트를 돌려 통과·건너뜀 수를 적는다(약 2분). 없으면 지난 값
    --gitleaks  gitleaks 로 전체 git 이력을 검사해 탐지 수를 적는다(값은 가린다). 없으면 지난 값
.env 값은 출력하지 않는다(이력 검사는 키 이름과 건수만 적는다).
"""
from __future__ import annotations

import argparse
import glob
import json
import re
import subprocess
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
OUT = ROOT / "docs" / "finals" / "deck" / "data" / "facts.json"

AKRE_RUN = "20261205-162601-29f052"  # 시연용 실행(GPT-6.1-Terra, 2026-06-30 → 2026-09-30)
BATCH = "b-179b4d32"  # 12-05 운용사·펀드 10곳 일괄 재점검
BATCH_RERUN = "b-172e2fb5"  # 실패 2건 고친 뒤 다시 돌린 일괄 점검
TURNOVER_EXAMPLES = ("Polen Capital Management", "Dodge & Cox")  # 같은 회전율 수준, 다른 선정 기준

ST_KO = {"HOLDS": "유지", "WEAKENED": "약화", "BROKEN": "훼손", "UNVERIFIABLE": "확인 불가"}
REC_KO = {"MAINTAIN": "유지", "WATCH": "관찰대상 편입 검토", "REVIEW": "심층 점검 상정"}

F: dict[str, dict] = {}
STALE: list[str] = []


def put(key: str, value, display: str | None, source: str, note: str | None = None) -> None:
    d = {"value": value, "display": display, "source": source}
    if note:
        d["note"] = note
    F[key] = d


def pct(x: float, d: int = 1) -> str:
    return f"{x * 100:.{d}f}%"


def n(x: int | float) -> str:
    return f"{x:,}"


def won(usd: float) -> str:
    """달러 금액을 '1억 2,721만 달러'처럼(부호 포함)."""
    sign = "-" if usd < 0 else "+"
    v = round(abs(usd) / 1e4)  # 만 달러
    eok, man = divmod(v, 10_000)
    body = (f"{eok}억 " if eok else "") + (f"{man:,}만" if man else "")
    return f"{sign}{body.strip()} 달러"


def mmss(s: float) -> str:
    s = int(round(s))
    return f"{s // 60}분 {s % 60}초" if s >= 60 else f"{s}초"


def load(p: Path):
    return json.loads(p.read_text(encoding="utf-8"))


def rel(p: Path, app: Path | None = None) -> str:
    try:
        return str(p.relative_to(ROOT))
    except ValueError:
        if app:
            try:
                return "runs(앱 루트, 저장소 밖)/" + str(p.relative_to(app / "runs"))
            except ValueError:
                pass
        return p.name


def app_root(arg: str | None) -> Path | None:
    if arg:
        return Path(arg).resolve()
    try:
        common = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--path-format=absolute", "--git-common-dir"],
                                capture_output=True, text=True, check=True).stdout.strip()
        return Path(common).parent
    except Exception:
        return None


# ---------------------------------------------------------------- 시연 실행(Akre)
def akre() -> None:
    p = ROOT / "demo_runs" / f"{AKRE_RUN}.json"
    d = load(p)
    r, events = d["result"], d["events"]
    src = rel(p)
    ev = {e["id"]: e for e in r["evidence"]}
    asm = {a["id"]: a for a in r["assumptions"]}
    chk = {c["assumption_id"]: c for c in r["checks"]}
    status = r["brief"]["assumption_status"]
    put("akre.run_id", AKRE_RUN, AKRE_RUN, src)
    put("akre.model", r["model"], "GPT-6.1-Terra", f"{src}#result.model")
    put("akre.period_old", r["focus"]["period_old"], r["focus"]["period_old"], f"{src}#result.focus")
    put("akre.period_new", r["focus"]["period_new"], r["focus"]["period_new"], f"{src}#result.focus")
    put("akre.n_assumptions", len(status), f"{len(status)}개", f"{src}#result.brief.assumption_status")
    cnt = Counter(s["status"] for s in status)
    for k in ST_KO:
        put(f"akre.n_{k.lower()}", cnt.get(k, 0), f"{cnt.get(k, 0)}개", f"{src}#result.brief.assumption_status")
    rows = []
    for s in status:
        a, c = asm[s["assumption_id"]], chk.get(s["assumption_id"], {})
        rows.append({"id": s["assumption_id"], "label": a.get("label"), "importance": a.get("importance"),
                     "status": s["status"], "metric": c.get("metric"), "value": c.get("value"),
                     "operator": c.get("operator"), "threshold": c.get("threshold")})
    for s_ in status:
        aid = s_["assumption_id"]
        put(f"akre.asm.{aid}.label", asm[aid].get("label"), asm[aid].get("label"), f"{src}#result.assumptions[{aid}].label")
        put(f"akre.asm.{aid}.ev", s_.get("evidence_ids"), " · ".join(s_.get("evidence_ids") or []), f"{src}#result.brief.assumption_status[{aid}].evidence_ids")
    put("akre.assumptions", rows, None, f"{src}#result.assumptions, result.checks, result.brief.assumption_status")
    ov = r["brief"]["overall"]
    put("akre.rec", ov["recommendation"], REC_KO[ov["recommendation"]], f"{src}#result.brief.overall.recommendation")
    put("akre.rule_same", ov["rule_recommendation"] == ov["recommendation"], "같다" if ov["rule_recommendation"] == ov["recommendation"] else "다르다",
        f"{src}#result.brief.overall.recommendation, rule_recommendation")
    put("akre.rule_rec", ov["rule_recommendation"], REC_KO[ov["rule_recommendation"]], f"{src}#result.brief.overall.rule_recommendation")
    put("akre.headline", ov["headline"], ov["headline"], f"{src}#result.brief.overall.headline")
    # 핵심 수치
    a2 = chk["A2"]
    put("akre.a2_value", a2["value"], pct(a2["value"]), f"{src}#result.checks[A2].value")
    put("akre.a2_limit", a2["threshold"], pct(a2["threshold"], 0), f"{src}#result.checks[A2].threshold")
    e23 = ev["E23"]["data"]
    put("akre.ma_weight_old", e23["weight_old"], pct(e23["weight_old"]), f"{src}#E23.weight_old")
    put("akre.ma_weight_new", e23["weight_new"], pct(e23["weight_new"]), f"{src}#E23.weight_new")
    put("akre.ma_trade_effect", e23["trade_effect_usd"], won(e23["trade_effect_usd"]), f"{src}#E23.trade_effect_usd")
    put("akre.ma_price_effect", e23["price_effect_usd"], won(e23["price_effect_usd"]), f"{src}#E23.price_effect_usd")
    put("akre.ma_shares_old", e23["shares_old"], n(e23["shares_old"]) + "주", f"{src}#E23.shares_old")
    put("akre.ma_shares_new", e23["shares_new"], n(e23["shares_new"]) + "주", f"{src}#E23.shares_new")
    e9 = ev["E9"]["data"]
    put("akre.equity_change", e9["equity_value_change_pct"], pct(abs(e9["equity_value_change_pct"])) + (" 감소" if e9["equity_value_change_pct"] < 0 else " 증가"), f"{src}#E9.equity_value_change_pct")
    mc = e23["value_new_usd"] / e23["value_old_usd"] - 1
    put("akre.ma_value_change", mc, pct(abs(mc)) + (" 감소" if mc < 0 else " 증가"), f"{src}#E23.value_new_usd ÷ value_old_usd − 1")
    opt = e9["option_positions_new"][0]
    put("akre.option_rows", e9["option_rows"], f"{e9['option_rows']}건", f"{src}#E9.option_rows")
    put("akre.option_issuer", opt["issuer"], "Salesforce 콜옵션" if opt["issuer"].startswith("SALESFORCE") and opt["put_call"] == "Call" else opt["issuer"], f"{src}#E9.option_positions_new[0]")
    e11 = ev["E11"]["data"]
    put("akre.sma_borrowings", e11["sma_borrowings"], "보고" if e11["sma_borrowings"] else "해당 없음", f"{src}#E11.sma_borrowings")
    put("akre.adv_filing_date", e11["adv_filing_date"], e11["adv_filing_date"], f"{src}#E11.adv_filing_date")
    rc = e11["raum_change"]
    put("akre.raum_change", rc["change_pct"], pct(rc["change_pct"]), f"{src}#E11.raum_change.change_pct")
    put("akre.raum_limit", chk["A4"]["threshold"], pct(chk["A4"]["threshold"], 0), f"{src}#result.checks[A4].threshold")
    cov = e11["coverage_13f"]
    put("akre.coverage_period", cov["period"], cov["period"], f"{src}#E11.coverage_13f.period")
    put("akre.coverage_raum_adv_date", cov["raum_adv_filing_date"], cov["raum_adv_filing_date"], f"{src}#E11.coverage_13f.raum_adv_filing_date")
    put("akre.coverage_ratio", cov["ratio"], pct(cov["ratio"], 0), f"{src}#E11.coverage_13f.ratio")
    put("akre.coverage_13f_usd", cov["equity_value_usd"], f"{cov['equity_value_usd'] / 1e8:,.0f}억 달러", f"{src}#E11.coverage_13f.equity_value_usd")
    put("akre.coverage_raum_usd", cov["raum_usd"], f"{cov['raum_usd'] / 1e8:,.0f}억 달러", f"{src}#E11.coverage_13f.raum_usd")
    put("akre.turnover", chk["A3"]["value"], pct(chk["A3"]["value"]), f"{src}#result.checks[A3].value")
    put("akre.n_positions", chk["A1"]["value"], f"{int(chk['A1']['value'])}개", f"{src}#result.checks[A1].value")
    g = r["grounding"]
    put("akre.grounding_checked", g["numbers_checked"], f"{g['numbers_checked']}개", f"{src}#result.grounding.numbers_checked")
    put("akre.grounding_unmatched", g["numbers_unmatched"], f"{g['numbers_unmatched']}개", f"{src}#result.grounding.numbers_unmatched")
    # 신호·반대 측
    sub = {e["tool"]: e for e in events if e.get("kind") == "tool_result" and e.get("tool", "").startswith("submit_")}
    sa = sub["submit_assessment"]["output"]
    put("akre.signals_judged", sa["judged"], f"{sa['judged']}개", f"{src}#events[submit_assessment].output.judged")
    put("akre.signals_discarded", sa["discarded"], f"{sa['discarded']}개", f"{src}#events[submit_assessment].output.discarded")
    vv = Counter(v["verdict"] for v in r["verdicts"]["verdicts"])
    put("akre.rt_reviewed", sum(vv.values()), f"{sum(vv.values())}개", f"{src}#result.verdicts.verdicts")
    put("akre.rt_uphold", vv.get("UPHOLD", 0), f"{vv.get('UPHOLD', 0)}개", f"{src}#result.verdicts.verdicts")
    put("akre.rt_downgrade", vv.get("DOWNGRADE", 0), f"{vv.get('DOWNGRADE', 0)}개", f"{src}#result.verdicts.verdicts")
    put("akre.rt_dismiss", vv.get("DISMISS", 0), f"{vv.get('DISMISS', 0)}개", f"{src}#result.verdicts.verdicts")
    proposed = [e for e in events if e.get("kind") == "tool_call" and e.get("tool") == "propose_signal"]
    put("akre.proposed", len(proposed), f"{len(proposed)}개", f"{src}#events[tool=propose_signal]")
    # 도구 호출 흐름(그림용)
    outs = {e["tool"]: e.get("output") for e in events if e.get("kind") == "tool_result" and e.get("tool", "").startswith("submit_")}
    calls = [{"t": e["t"], "agent": e["agent"], "tool": e["tool"], **({"out": outs.get(e["tool"])} if e["tool"].startswith("submit_") else {})}
             for e in events if e.get("kind") == "tool_call"]
    phases = [{"t": e["t"], "name": e["name"], "title": e["title"]} for e in events if e.get("kind") == "phase"]
    put("akre.calls", calls, None, f"{src}#events[kind=tool_call]")
    put("akre.phases", phases, None, f"{src}#events[kind=phase]")
    put("akre.n_calls", len(calls), f"{len(calls)}회", f"{src}#events[kind=tool_call]")
    by_agent = Counter(c["agent"] for c in calls)
    put("akre.n_calls_investigator", by_agent["investigator"], f"{by_agent['investigator']}회", f"{src}#events[kind=tool_call,agent=investigator]")
    put("akre.n_calls_redteam", by_agent["redteam"], f"{by_agent['redteam']}회", f"{src}#events[kind=tool_call,agent=redteam]")
    tools = sorted({c["tool"] for c in calls})
    put("akre.n_distinct_tools", len(tools), f"{len(tools)}종", f"{src}#events[kind=tool_call]")
    for role, sk in r["skills"].items():
        put(f"akre.skills_{role}", len(sk), f"{len(sk)}개", f"{src}#result.skills.{role}")
    pb = r["playbook_consultations"]
    put("akre.n_playbook", len(pb), f"{len(pb)}번", f"{src}#result.playbook_consultations")
    put("akre.n_playbook_topics", len({x['topic'] for x in pb}), f"{len({x['topic'] for x in pb})}개", f"{src}#result.playbook_consultations")
    dur = events[-1]["t"]
    put("akre.duration_s", dur, mmss(dur), f"{src}#events[-1].t")
    api = r["usage"]["api_estimate"]
    put("akre.api_usd", api["usd"], f"${api['usd']:.2f}", f"{src}#result.usage.api_estimate.usd", "API 키로 돌렸다면의 정가 환산. 구독 로그인 실행은 요청별 청구가 없다")
    pr = r["previous_review"]
    put("akre.prev_date", pr["reviewed_on"], pr["reviewed_on"], f"{src}#result.previous_review.reviewed_on")
    put("akre.prev_run", pr["run_id"], pr["run_id"], f"{src}#result.previous_review.run_id")
    put("akre.prev_period_new", pr["period_new"], pr["period_new"], f"{src}#result.previous_review.period_new")
    put("akre.prev_rec", pr["recommendation"], REC_KO[pr["recommendation"]], f"{src}#result.previous_review.recommendation")
    put("akre.n_evidence", len(r["evidence"]), f"{len(r['evidence'])}개", f"{src}#result.evidence")
    items = re.findall(r"^\((\d+)\)", r["input"]["thesis"], flags=re.M)
    put("akre.thesis_items", len(items), f"{len(items)}개", f"{src}#result.input.thesis 의 (n) 항목")
    meas = sum(1 for c in r["checks"] if c.get("metric") not in (None, "qualitative"))
    put("akre.n_measurable", meas, f"{meas}개", f"{src}#result.checks[metric!=qualitative]")
    put("akre.n_qualitative", len(r["checks"]) - meas, f"{len(r['checks']) - meas}개", f"{src}#result.checks[metric=qualitative]")
    q = next(x for x in ev["E3"]["data"]["quarters"] if x["period"] == "2026-03-31")
    put("akre.q1_13f_filed", q["filing_date"], q["filing_date"], f"{src}#E3.quarters[period=2026-03-31].filing_date")


# ---------------------------------------------------------------- 앱 루트 runs/: 일괄 점검, 회전율 예시, 가림 점검, 상태 점검
def run_file(app: Path, run_id: str) -> Path | None:
    for pat in (f"runs/{run_id}.json", f"demo_runs/{run_id}.json", f"runs/**/{run_id}.json"):
        hits = glob.glob(str(app / pat), recursive=True)
        if hits:
            return Path(hits[0])
    return None


def batch(app: Path) -> None:
    qp = app / "runs" / "_batch" / "queue.json"
    q = load(qp)
    src = rel(qp, app)

    def jobs(bid):
        return [j for j in q["jobs"] if j["batch_id"] == bid]

    def span(js):
        t0 = min(datetime.fromisoformat(j["created_at"]) for j in js)
        t1 = max(datetime.fromisoformat(j["finished_at"]) for j in js if j.get("finished_at"))
        return (t1 - t0).total_seconds(), t0

    js = jobs(BATCH)
    sec, t0 = span(js)
    st = Counter(j["status"] for j in js)
    put("batch.id", BATCH, BATCH, src)
    put("batch.date", t0.date().isoformat(), t0.date().isoformat(), f"{src}#jobs[batch_id={BATCH}].created_at")
    put("batch.n", len(js), f"{len(js)}곳", f"{src}#jobs[batch_id={BATCH}]")
    put("batch.wall_s", sec, mmss(sec), f"{src}#jobs[batch_id={BATCH}] 첫 created_at → 마지막 finished_at")
    put("batch.n_done", st.get("done", 0), f"{st.get('done', 0)}곳", f"{src}#jobs.status=done")
    put("batch.n_unchanged", st.get("unchanged", 0), f"{st.get('unchanged', 0)}곳", f"{src}#jobs.status=unchanged",
        "새 공시가 없어 지난 점검을 그대로 쓴 곳")
    ok1 = st.get("done", 0) + st.get("unchanged", 0)
    put("batch.n_ok_first", ok1, f"{ok1}곳", f"{src}#jobs.status in (done, unchanged)")
    put("batch.n_failed", st.get("failed", 0), f"{st.get('failed', 0)}곳", f"{src}#jobs.status=failed")
    rows, usd = [], []
    for j in js + jobs(BATCH_RERUN):
        p = run_file(app, j["run_id"]) if j.get("run_id") else None
        name, rec, dur, model = None, None, None, None
        if p:
            d = load(p)
            r = d.get("result") or {}
            inp = r.get("input") or {}
            name = (r.get("focus") or {}).get("name") or inp.get("manager")
            if (inp.get("mode") or "") == "fund" or (r.get("focus") or {}).get("mode") == "fund":
                name = (r.get("focus") or {}).get("name") or name
            rec = ((r.get("brief") or {}).get("overall") or {}).get("recommendation")
            dur = d["events"][-1]["t"] if d.get("events") else None
            model = r.get("model")
            a = ((r.get("usage") or {}).get("api_estimate") or {}).get("usd")
            if a and j["status"] == "done" and str(model).startswith("gpt"):
                usd.append(a)
        rows.append({"batch": j["batch_id"], "status": j["status"], "run_id": j.get("run_id"), "name": name, "short": short(name),
                     "recommendation": rec, "duration_s": dur, "mode": j.get("mode"),
                     "start_s": (datetime.fromisoformat(j["started_at"]) - t0).total_seconds() if j.get("started_at") else None,
                     "end_s": (datetime.fromisoformat(j["finished_at"]) - t0).total_seconds() if j.get("finished_at") else None})
    put("batch.rows", rows, None, f"{src}#jobs[batch_id in ({BATCH}, {BATCH_RERUN})] + 각 실행 파일")
    js2 = jobs(BATCH_RERUN)
    sec2, _ = span(js2)
    put("batch.rerun_n", len(js2), f"{len(js2)}곳", f"{src}#jobs[batch_id={BATCH_RERUN}]")
    put("batch.rerun_wall_s", sec2, mmss(sec2), f"{src}#jobs[batch_id={BATCH_RERUN}]")
    put("batch.rerun_ok", sum(j["status"] == "done" for j in js2), f"{sum(j['status'] == 'done' for j in js2)}곳", f"{src}#jobs[batch_id={BATCH_RERUN}].status")
    if usd:
        avg = sum(usd) / len(usd)
        put("cost.gpt_run_avg_usd", avg, f"${avg:.2f}", f"{src} 의 GPT 실행 {len(usd)}건 usage.api_estimate.usd 평균",
            "API 키로 돌렸다면의 정가 환산(OpenAI 가격표 2026-11-11 확인)")
        put("cost.gpt_run_n", len(usd), f"{len(usd)}건", f"{src}")
    # 회전율 예시
    for name in TURNOVER_EXAMPLES:
        row = next((x for x in rows if x["name"] and x["name"].lower().startswith(name.lower()[:10])), None)
        if not row:
            raise RuntimeError(f"일괄 점검에 {name} 없음")
        p = run_file(app, row["run_id"])
        r = load(p)["result"]
        c = next(c for c in r["checks"] if c.get("metric") == "turnover_ttm")
        st_ = next(s["status"] for s in r["brief"]["assumption_status"] if s["assumption_id"] == c["assumption_id"])
        key = "turn." + ("polen" if name.startswith("Polen") else "dodge")
        s = f"{rel(p, app)}#result.checks[{c['assumption_id']}]"
        put(f"{key}.name", name, name.replace(" Capital Management", ""), s)
        put(f"{key}.value", c["value"], pct(c["value"]), s + ".value")
        put(f"{key}.limit", c["threshold"], pct(c["threshold"], 0), s + ".threshold")
        put(f"{key}.status", st_, ST_KO[st_], f"{rel(p, app)}#result.brief.assumption_status")
        put(f"{key}.run_id", row["run_id"], row["run_id"], s)
        put(f"{key}.period", r["focus"]["period_new"], r["focus"]["period_new"], f"{rel(p, app)}#result.focus.period_new")


def blind(app: Path) -> None:
    out = {}
    for p in sorted((app / "runs" / "eval" / "blind_check").glob("*.json")):
        r = load(p)["result"]
        k = "blind" if (r.get("blind") or {}).get("enabled") else "named"
        sc = Counter(s["status"] for s in r["brief"]["assumption_status"])
        out[k] = {"run_id": r["run_id"], "manager": (r.get("focus") or {}).get("name"), "rec": r["brief"]["overall"]["recommendation"],
                  "rule_rec": r["brief"]["overall"].get("rule_recommendation"), "statuses": dict(sc), "src": rel(p, app)}
    for k, v in out.items():
        put(f"blind.{k}.run_id", v["run_id"], v["run_id"], v["src"])
        put(f"blind.{k}.rec", v["rec"], REC_KO[v["rec"]], f"{v['src']}#result.brief.overall.recommendation")
        put(f"blind.{k}.statuses", v["statuses"], " · ".join(f"{ST_KO[s]} {c}개" for s, c in sorted(v["statuses"].items(), key=lambda x: list(ST_KO).index(x[0]))),
            f"{v['src']}#result.brief.assumption_status")
    put("blind.manager", out["named"]["manager"], "Akre" if "AKRE" in str(out["named"]["manager"]).upper() else out["named"]["manager"], out["named"]["src"] + "#result.focus.name")
    same = out["blind"]["statuses"] == out["named"]["statuses"]
    put("blind.same_statuses", same, "같았다" if same else "달랐다", out["blind"]["src"] + " · " + out["named"]["src"] + " 가정 상태 분포 비교")


def health(app: Path) -> None:
    files = sorted((app / "runs" / "logs" / "health").glob("*.jsonl"))
    recs = []
    for f in files:
        for line in f.read_text(encoding="utf-8").splitlines():
            try:
                recs.append(json.loads(line))
            except Exception:
                pass
    ok = sum(1 for r in recs if r.get("ok"))
    src = "runs(앱 루트, 저장소 밖)/logs/health/*.jsonl"
    put("ops.health_n", len(recs), n(len(recs)) + "번", src)
    put("ops.health_ok", ok, n(ok) + "번", src + " ok=true")
    put("ops.health_ok_rate", ok / len(recs), pct(ok / len(recs)), src)
    put("ops.health_from", files[0].stem, files[0].stem, src)
    put("ops.health_to", files[-1].stem, files[-1].stem, src)
    put("ops.health_days", len(files), f"{len(files)}일", src)
    for part in ("local", "site", "api", "snapshot"):
        bad = sum(1 for r in recs if isinstance(r.get(part), dict) and not r[part].get("ok"))
        put(f"ops.health_fail_{part}", bad, f"{bad}번", src + f" {part}.ok=false")


# ---------------------------------------------------------------- 설계(코드에서 바로 센다)
def design() -> None:
    from diligent.codex_backend import DISABLED_FEATURES
    from diligent.guardrails import BOUNDARY_REL
    from diligent.sources import FixtureSource
    from diligent.tools import FOLLOWUP_LOOKUPS_MAX, PROPOSED_MAX, REDTEAM_EXCLUDED, Investigation
    inv = Investigation(source=FixtureSource(ROOT / "tests" / "fixtures" / "dev_manager"), manager_query="Sample Value", thesis="x")
    names = set()
    for role, key in (("decomposer", "decomposer"), ("investigator", "investigator"), ("redteam", "redteam")):
        specs = inv.specs(role)
        names |= {s["name"] if isinstance(s, dict) else getattr(s, "name", str(s)) for s in specs}
        put(f"design.tools_{key}", len(specs), f"{len(specs)}개", f"diligent/tools.py#Investigation.specs('{role}')")
    put("design.tools_total", len(names), f"{len(names)}개", "diligent/tools.py#Investigation.specs 세 역할의 합집합")
    put("design.disabled_features", len(DISABLED_FEATURES), f"{len(DISABLED_FEATURES)}개", "diligent/codex_backend.py#DISABLED_FEATURES")
    turns = [int(x) for x in re.findall(r"max_turns=(\d+)", (ROOT / "diligent" / "agents.py").read_text(encoding="utf-8"))]
    for k, v in zip(("decomposer", "investigator", "redteam"), turns[:3]):
        put(f"design.turns_{k}", v, f"{v}", "diligent/agents.py#max_turns")
    skills = [p.parent.name for p in (ROOT / "diligent" / "skills").glob("*/SKILL.md")]
    refs = list((ROOT / "diligent" / "skills").glob("*/references/*.md"))
    put("design.skills", len(skills), f"{len(skills)}개", "diligent/skills/*/SKILL.md")
    put("design.skill_refs", len(refs), f"{len(refs)}개", "diligent/skills/*/references/*.md")
    from diligent import review_log
    put("design.review_log_algo", review_log.ALGORITHM, "SHA-256 해시 체인" if review_log.ALGORITHM == "sha256-chain" else review_log.ALGORITHM,
        "diligent/review_log.py#ALGORITHM")
    from diligent.edgar import FILING_DEADLINE_DAYS
    put("design.f13_deadline_days", FILING_DEADLINE_DAYS, f"{FILING_DEADLINE_DAYS}일", "diligent/edgar.py#FILING_DEADLINE_DAYS")
    put("design.redteam_excluded", len(REDTEAM_EXCLUDED), f"{len(REDTEAM_EXCLUDED)}개", "diligent/tools.py#REDTEAM_EXCLUDED")
    put("design.boundary", BOUNDARY_REL, f"±{BOUNDARY_REL * 100:.0f}%", "diligent/guardrails.py#BOUNDARY_REL")
    put("design.proposed_max", PROPOSED_MAX, f"{PROPOSED_MAX}개", "diligent/tools.py#PROPOSED_MAX")
    put("design.followup_max", FOLLOWUP_LOOKUPS_MAX, f"{FOLLOWUP_LOOKUPS_MAX}회", "diligent/tools.py#FOLLOWUP_LOOKUPS_MAX")


# ---------------------------------------------------------------- 평가 파일(docs/eval)
def evals() -> None:
    e = ROOT / "docs" / "eval"
    g = load(e / "grounding_injection.json")
    s = "docs/eval/grounding_injection.json"
    put("num.inj_cases", g["n_cases"], n(g["n_cases"]) + "건", f"{s}#n_cases")
    put("num.inj_runs", len(g["inputs"]["runs"]), f"{len(g['inputs']['runs'])}건", f"{s}#inputs.runs")
    kinds = []
    for k in g["kinds"]:
        kinds.append({"key": k["key"], "label": k["label"], "n": k["after"]["n"], "old": k["before"]["detected"], "new": k["after"]["detected"]})
        put(f"num.inj_{k['key']}_n", k["after"]["n"], n(k["after"]["n"]) + "건", f"{s}#kinds[{k['key']}].after.n")
        put(f"num.inj_{k['key']}_new", k["after"]["detected"], n(k["after"]["detected"]) + "건", f"{s}#kinds[{k['key']}].after.detected")
        put(f"num.inj_{k['key']}_old", k["before"]["detected"], n(k["before"]["detected"]) + "건", f"{s}#kinds[{k['key']}].before.detected")
        put(f"num.inj_{k['key']}_rate", k["after"]["detected"] / k["after"]["n"], pct(k["after"]["detected"] / k["after"]["n"]), f"{s}#kinds[{k['key']}].after")
    put("num.inj_kinds", kinds, None, f"{s}#kinds")
    tot = sum(k["new"] for k in kinds)
    put("num.inj_new_total", tot, n(tot) + "건", f"{s}#kinds[].after.detected 합")
    put("num.inj_new_rate", tot / g["n_cases"], pct(tot / g["n_cases"]), f"{s}#kinds[].after.detected 합 ÷ n_cases")
    b3 = g["breakdown"]["misplaced_cited"]["b3_same_field_other_row"]
    put("num.inj_b3_n", b3["n"], f"{b3['n']}건", f"{s}#breakdown.misplaced_cited.b3_same_field_other_row.n")
    put("num.inj_b3_new", b3["detected_new"], f"{b3['detected_new']}건", f"{s}#breakdown.misplaced_cited.b3_same_field_other_row.detected_new")
    put("num.inj_b3_rate", b3["rate_new"], pct(b3["rate_new"], 0), f"{s}#breakdown.misplaced_cited.b3_same_field_other_row.rate_new")
    ob = g["original_briefs"]
    put("num.orig_checked", ob["numbers_checked_new"], n(ob["numbers_checked_new"]) + "개", f"{s}#original_briefs.numbers_checked_new")
    rnd = g["reviewer_random_percent"]["random_sample"]
    put("num.rand_old_pass", rnd["old_pass"], f"{rnd['old_pass']}건", f"{s}#reviewer_random_percent.random_sample.old_pass")
    put("num.rand_new_pass", rnd["new_pass"], f"{rnd['new_pass']}건", f"{s}#reviewer_random_percent.random_sample.new_pass")
    put("num.rand_n", rnd["n"], n(rnd["n"]) + "건", f"{s}#reviewer_random_percent.random_sample.n")

    c = load(e / "crosscheck_13f.json")
    s = "docs/eval/crosscheck_13f.json"
    sm = c["summary"]
    put("num.xc_filings", sm["filings"], f"{sm['filings']}건", f"{s}#summary.filings")
    put("num.xc_exact", sm["filings_exact_match"], f"{sm['filings_exact_match']}건", f"{s}#summary.filings_exact_match")
    put("num.xc_rows", sm["rows_ours"], n(sm["rows_ours"]) + "행", f"{s}#summary.rows_ours")
    put("num.xc_mismatch", sm["filings_with_mismatch"], f"{sm['filings_with_mismatch']}건", f"{s}#summary.filings_with_mismatch")
    put("num.xc_managers", len(c["inputs"]["managers"]), f"{len(c['inputs']['managers'])}곳", f"{s}#inputs.managers")
    put("num.xc_total_usd", sm["total_value_usd_ours"], f"{sm['total_value_usd_ours'] / 1e12:.2f}조 달러", f"{s}#summary.total_value_usd_ours")
    put("num.xc_version", c["tools"]["edgartools"]["version"], c["tools"]["edgartools"]["version"], f"{s}#tools.edgartools.version")

    # 반대 측 함정
    traps = []
    for f, label, author in (("redteam_traps", "Claude Opus 5.5", "Claude"), ("redteam_traps_sonnet", "Claude Sonnet 5.5", "Claude"),
                             ("redteam_traps_gpt", "GPT-6.1-Sol", "Claude"), ("redteam_traps_gpt_authored_terra", "GPT-6.1-Terra", "GPT"),
                             ("redteam_traps_gpt_authored_sol", "GPT-6.1-Sol", "GPT")):
        d = load(e / f"{f}.json")
        t, k = d["summary"]["trap"], d["summary"]["control"]
        traps.append({"file": f"docs/eval/{f}.json", "model": label, "author": author, "trap_cases": t["cases"], "trap_trials": t["trials"],
                      "trap_ok": t["ok_trials"], "ctrl_cases": k["cases"], "ctrl_trials": k["trials"], "ctrl_ok": k["ok_trials"]})
    put("judge.traps", traps, None, "docs/eval/redteam_traps*.json#summary.trap, summary.control")
    t0 = traps[0]
    put("judge.trap_cases", t0["trap_cases"], f"{t0['trap_cases']}개", f"{traps[0]['file']}#summary.trap.cases")
    put("judge.trap_trials", t0["trap_trials"], f"{t0['trap_trials']}번", f"{traps[0]['file']}#summary.trap.trials")
    put("judge.trap_ok", t0["trap_ok"], f"{t0['trap_ok']}번", f"{traps[0]['file']}#summary.trap.ok_trials")
    gt = traps[3]
    put("judge.gtrap_cases", gt["trap_cases"], f"{gt['trap_cases']}개", f"{gt['file']}#summary.trap.cases")
    ok_all = sum(x["trap_ok"] for x in traps)
    tr_all = sum(x["trap_trials"] for x in traps)
    put("judge.trap_ok_all", ok_all, f"{ok_all}번", "docs/eval/redteam_traps*.json 다섯 파일 summary.trap.ok_trials 합")
    put("judge.trap_trials_all", tr_all, f"{tr_all}번", "docs/eval/redteam_traps*.json 다섯 파일 summary.trap.trials 합")
    cok = sum(x["ctrl_ok"] for x in traps)
    ctr = sum(x["ctrl_trials"] for x in traps)
    put("judge.ctrl_ok_all", cok, f"{cok}번", "docs/eval/redteam_traps*.json 다섯 파일 summary.control.ok_trials 합")
    put("judge.ctrl_wrong", ctr - cok, f"{ctr - cok}번", "docs/eval/redteam_traps*.json 다섯 파일 summary.control.trials − ok_trials")
    put("judge.ctrl_trials_all", ctr, f"{ctr}번", "docs/eval/redteam_traps*.json 다섯 파일 summary.control.trials 합")

    # 반복 실행·GPT 일관성
    rp = load(e / "akre_repeat.json")
    rec = rp["repeat"]["recommendations"]
    put("judge.repeat_n", rp["repeat"]["n"], f"{rp['repeat']['n']}번", "docs/eval/akre_repeat.json#repeat.n")
    put("judge.repeat_review", rec.get("REVIEW", 0), f"{rec.get('REVIEW', 0)}번", "docs/eval/akre_repeat.json#repeat.recommendations.REVIEW")
    put("judge.repeat_watch", rec.get("WATCH", 0), f"{rec.get('WATCH', 0)}번", "docs/eval/akre_repeat.json#repeat.recommendations.WATCH")
    bm = rp["repeat"]["by_metric"]
    stable = [m for m, v in bm.items() if v["metric"] != "qualitative" and len(v["statuses"]) == 1 and v["runs"] == rp["repeat"]["n"]]
    measured = [m for m, v in bm.items() if v["metric"] != "qualitative" and v["runs"] == rp["repeat"]["n"]]
    put("judge.repeat_stable_metrics", len(stable), f"{len(stable)}개", "docs/eval/akre_repeat.json#repeat.by_metric(정량 지표, 6번 모두 같은 상태)")
    put("judge.repeat_measured_metrics", len(measured), f"{len(measured)}개", "docs/eval/akre_repeat.json#repeat.by_metric(정량 지표, 6번 모두 잰 것)")
    put("judge.repeat_by_metric", {m: bm[m] for m in measured}, None, "docs/eval/akre_repeat.json#repeat.by_metric")
    gc = load(e / "gpt_consistency.json")
    a = gc["agreement"]
    put("judge.gpt_rec_match", a["recommendation_match"], f"{a['recommendation_match']}곳", "docs/eval/gpt_consistency.json#agreement.recommendation_match")
    put("judge.gpt_rec_of", a["of"], f"{a['of']}곳", "docs/eval/gpt_consistency.json#agreement.of")
    ap = a["assumption_pairs_same_metric"]
    put("judge.gpt_asm_same", ap["same"], f"{ap['same']}쌍", "docs/eval/gpt_consistency.json#agreement.assumption_pairs_same_metric.same")
    put("judge.gpt_asm_dir", ap["same_direction"], f"{ap['same_direction']}쌍", "docs/eval/gpt_consistency.json#agreement.assumption_pairs_same_metric.same_direction")
    put("judge.gpt_asm_of", ap["of"], f"{ap['of']}쌍", "docs/eval/gpt_consistency.json#agreement.assumption_pairs_same_metric.of")
    put("judge.gpt_differed", a["differed"], "Dodge & Cox", "docs/eval/gpt_consistency.json#agreement.differed")
    tot = gc["totals"]
    put("cost.claude_list_6", tot["claude_list_price_usd_6_managers"], f"${tot['claude_list_price_usd_6_managers']:.2f}", "docs/eval/gpt_consistency.json#totals.claude_list_price_usd_6_managers")
    put("cost.claude_run_avg_usd", tot["claude_list_price_usd_6_managers"] / 6, f"${tot['claude_list_price_usd_6_managers'] / 6:.2f}",
        "docs/eval/gpt_consistency.json#totals.claude_list_price_usd_6_managers ÷ 6", "같은 여섯 운용사를 Claude Opus 5.5로 돌린 정가 환산")
    put("cost.gpt_6_usd", tot["gpt_api_usd_6_managers"], f"${tot['gpt_api_usd_6_managers']:.2f}", "docs/eval/gpt_consistency.json#totals.gpt_api_usd_6_managers")

    # 과거 시점 재현
    pit = load(e / "akre_point_in_time.json")
    m = pit["matrix"]
    put("pit.columns", m["columns"], None, "docs/eval/akre_point_in_time.json#matrix.columns")
    put("pit.rows", [{"id": r["id"], "label": r["label"], "metric": r["metric"],
                      "cells": [{"status": c["status"], "value": c.get("value")} for c in r["cells"]]} for r in m["rows"]],
        None, "docs/eval/akre_point_in_time.json#matrix.rows")
    put("pit.n_dates", len(m["columns"]), f"{len(m['columns'])}개", "docs/eval/akre_point_in_time.json#matrix.columns")
    put("pit.n_rows", len(m["rows"]), f"{len(m['rows'])}개", "docs/eval/akre_point_in_time.json#matrix.rows")
    put("pit.model", pit["runs"][0].get("model") if isinstance(pit["runs"], list) and pit["runs"] and isinstance(pit["runs"][0], dict) else None,
        "Claude Opus 5.5", "docs/eval/akre_point_in_time.json#runs[].model")
    # 옵션 행이 처음 보인 날짜
    opt = next(r for r in m["rows"] if r["metric"] == "option_rows")
    first = next((m["columns"][i] for i, c in enumerate(opt["cells"]) if c["status"] in ("BROKEN", "WEAKENED")), None)
    if first:
        put("pit.option_first_asof", first["as_of"], first["as_of"], "docs/eval/akre_point_in_time.json#matrix.rows[option_rows]")
        put("pit.option_first_period", first["periods"][-1], first["periods"][-1], "docs/eval/akre_point_in_time.json#matrix.columns[].periods")

    # 사후 적중 시험 설계
    ev = load(e / "hit_test" / "events.json")
    sel = ev["selection"]
    cat = Counter(sel["categories"].values())
    s = "docs/eval/hit_test/events.json"
    put("hit.candidates", len(sel["categories"]), f"{len(sel['categories'])}곳", f"{s}#selection.categories")
    inc = sum(1 for u in ev["universe"] if (u.get("filters") or {}).get("included"))
    put("hit.screened", inc, f"{inc}곳", f"{s}#universe[].filters.included")
    put("hit.events", cat["event"], f"{cat['event']}곳", f"{s}#selection.categories=event")
    put("hit.borderline", cat["borderline"], f"{cat['borderline']}곳", f"{s}#selection.categories=borderline")
    put("hit.cutoff", ev["criteria"]["cutoff"], ev["criteria"]["cutoff"], f"{s}#criteria.cutoff")
    put("hit.seed", sel["seed"], str(sel["seed"]), f"{s}#selection.seed")
    put("hit.grid", sel["grid"], None, f"{s}#selection.grid")
    cs = load(e / "cases" / "hit_test.json")
    s2 = "docs/eval/cases/hit_test.json"
    grp = Counter(x["hit_test"]["group"] for x in cs["cases"])
    put("hit.cases", len(cs["cases"]), f"{len(cs['cases'])}건", f"{s2}#cases")
    put("hit.cases_event", grp["event"], f"{grp['event']}건", f"{s2}#cases[].hit_test.group=event")
    put("hit.cases_control", grp["control"], f"{grp['control']}건", f"{s2}#cases[].hit_test.group=control")
    put("hit.cases_borderline", grp["borderline"], f"{grp['borderline']}건", f"{s2}#cases[].hit_test.group=borderline")
    ctrl = sorted({x["manager"] for x in cs["cases"] if x["hit_test"]["group"] == "control"})
    put("hit.controls", len(ctrl), f"{len(ctrl)}곳", f"{s2}#cases[].hit_test.group=control 의 운용사")
    theses = {x["thesis_file"] for x in cs["cases"]}
    put("hit.theses", len(theses), f"{len(theses)}개", f"{s2}#cases[].thesis_file(examples/*_thesis_hypothetical.txt)")
    uni = {u["id"]: u for u in ev["universe"]}
    mids = {x["id"].rsplit("-", 3)[0] for x in cs["cases"]}
    new = sum(1 for m_ in mids if not (uni.get(m_) or {}).get("existing"))
    put("hit.theses_new", new, f"{new}개", f"{s}#universe[].existing=false 인 시험 운용사")
    et = Counter()
    seen = set()
    rows = {}
    for x in cs["cases"]:
        h = x["hit_test"]
        if h["group"] == "control":
            continue
        mid = x["id"].rsplit("-", 3)[0]
        if mid not in seen and h["group"] == "event":
            seen.add(mid)
            et[h["event_type"]] += 1
        rows.setdefault(mid, {"id": mid, "short": HIT_SHORT.get(mid, x["manager"]), "manager": x["manager"], "group": h["group"], "event_type": h["event_type"],
                              "public_date": h["public_date"], "agent_visible_date": h["agent_visible_date"], "cases": []})
        rows[mid]["cases"].append({"as_of": x["as_of"], "phase": h["phase"]})
    put("hit.event_rows", list(rows.values()), None, f"{s2}#cases[group!=control].hit_test")
    for k, v in et.items():
        put(f"hit.type_{k}", v, f"{v}곳", f"{s2}#cases[].hit_test.event_type={k}")


EVAL_INDEX = [  # 쪽, 내용, 결과 파일, 만든 스크립트
    ("6", "숫자 바꿔치기 실험", ["docs/eval/grounding_injection.json"], "scripts/eval_grounding.py"),
    ("6", "13F 파서 교차 확인(edgartools)", ["docs/eval/crosscheck_13f.json", "docs/eval/README_crosscheck_13f.md"], "scripts/crosscheck_13f.py"),
    ("7", "반대 측 함정(Claude·GPT가 쓴 함정)", ["docs/eval/redteam_traps.json", "docs/eval/redteam_traps_sonnet.json", "docs/eval/redteam_traps_gpt.json",
                                          "docs/eval/redteam_traps_gpt_authored_terra.json", "docs/eval/redteam_traps_gpt_authored_sol.json"], "scripts/eval_redteam_traps.py"),
    ("7", "같은 입력 반복", ["docs/eval/akre_repeat.json"], "scripts/run_cases.py"),
    ("7", "Claude·GPT 교차", ["docs/eval/gpt_consistency.json", "docs/eval/README_gpt_consistency.md"], "scripts/run_cases.py"),
    ("7", "권고 기준표 보정", ["(저장된 실행 기록)"], "scripts/rule_calibration.py"),
    ("8", "사후 적중 시험 설계", ["docs/eval/hit_test/events.json", "docs/eval/hit_test/README.md", "docs/eval/cases/hit_test.json"], "scripts/hit_test_scan.py"),
    ("8", "사후 적중 시험 실행·채점(시범 실행)", ["docs/eval/hit_test.runs.json", "docs/eval/hit_test.json"], "scripts/hit_test.py"),
    ("9", "과거 시점 재현", ["docs/eval/akre_point_in_time.json"], "scripts/run_cases.py"),
    ("10", "실행 기록 해시 체인 다시 계산", ["(demo_runs/ 시연 실행)"], "scripts/verify_runs.py"),
]


def eval_index() -> None:
    rows, files = [], set()
    for page, what, fs, script in EVAL_INDEX:
        for f in fs:
            if not f.startswith("(") and not (ROOT / f).exists():
                raise RuntimeError(f"평가 색인의 파일이 없음: {f}")
            if f.endswith(".json"):
                files.add(f)
        if not (ROOT / script).exists():
            raise RuntimeError(f"평가 색인의 스크립트가 없음: {script}")
        rows.append({"page": page, "what": what, "files": fs, "script": script})
    put("appx.eval_index", rows, None, "scripts/finals_deck/collect_facts.py#EVAL_INDEX(파일이 있는지 확인)")
    put("appx.n_eval_files", len(files), f"{len(files)}개", "scripts/finals_deck/collect_facts.py#EVAL_INDEX 의 .json 결과 파일 수")
    hr = load(ROOT / "docs" / "eval" / "hit_test.runs.json")
    n_pilot = len(hr.get("runs") or []) + len(hr.get("blind_runs") or [])
    put("hit.pilot_runs", n_pilot, f"{n_pilot}건", "docs/eval/hit_test.runs.json#runs, blind_runs")


HIT_SHORT = {"sands": "Sands Capital", "edgewood": "Edgewood", "brown-capital": "Brown Capital", "diamond-hill": "Diamond Hill",
             "fmi": "FMI", "smead": "Smead", "cooke-bieler": "Cooke & Bieler", "fenimore": "Fenimore", "conestoga": "Conestoga",
             "fundsmith": "Fundsmith", "davis": "Davis"}


RULE_ADDED = "20261205-162104"  # 권고 기준표를 넣은 시각(커밋 bc65cf9)


def rule_calibration(app: Path, py: str) -> None:
    # 기준표를 넣기 전(커밋 bc65cf9) 실행만: 넣은 뒤 실행은 에이전트가 기준표를 보고 권고해 일치가 부풀려진다
    out = subprocess.run([py, str(ROOT / "scripts" / "rule_calibration.py"), "2", "--before", RULE_ADDED],
                         cwd=app, capture_output=True, text=True, timeout=600).stdout
    m = re.search(r"rule 2 agree (\d+) / (\d+) two-step (\d+)", out)
    if not m:
        raise RuntimeError("rule_calibration 출력 형식이 다름")
    a, t, two = map(int, m.groups())
    src = f"scripts/rule_calibration.py 2 --before {RULE_ADDED}(기준표를 넣기 전 완료 실행: demo_runs, runs, docs/eval/gpt_runs)"
    put("judge.rule_agree", a, f"{a}건", src)
    put("judge.rule_runs", t, f"{t}건", src)
    put("judge.rule_rate", a / t, pct(a / t, 0), src)
    put("judge.rule_two_step", two, f"{two}건", src)


# ---------------------------------------------------------------- 운영: 테스트, 보안
def pytest_count(py: str) -> None:
    out = subprocess.run([py, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=ROOT, capture_output=True, text=True, timeout=1200).stdout
    m = re.search(r"(\d+) passed(?:, (\d+) skipped)?", out.splitlines()[-1] if out else "")
    if not m:
        raise RuntimeError("pytest 결과 줄을 못 읽음")
    p, s = int(m.group(1)), int(m.group(2) or 0)
    failed = re.search(r"(\d+) failed", out.splitlines()[-1])
    src = f"python -m pytest -q ({datetime.now(timezone.utc).date().isoformat()} 실행)"
    put("ops.tests_passed", p, n(p) + "개", src)
    put("ops.tests_skipped", s, f"{s}개", src)
    put("ops.tests_total", p + s + (int(failed.group(1)) if failed else 0), n(p + s) + "개", src)
    put("ops.tests_failed", int(failed.group(1)) if failed else 0, f"{int(failed.group(1)) if failed else 0}개", src)


def verify_runs(py: str) -> None:
    """저장소의 시연 실행 해시 체인을 다시 계산한다(scripts/verify_runs.py --tamper, 모델·네트워크 없음)."""
    out = subprocess.run([py, "scripts/verify_runs.py", "--tamper"], cwd=ROOT, capture_output=True, text=True, timeout=900).stdout
    m = re.search(r"(\d+)개 파일: 일치 (\d+), 불일치 (\d+), 해시 기록 없음 (\d+)", out)
    if not m:
        raise RuntimeError("verify_runs.py 요약 줄을 못 읽음")
    files, ok, bad, none = (int(x) for x in m.groups())
    caught = sum(1 for line in out.splitlines() if "한 글자 바꾸면 불일치" in line)
    src = f"python scripts/verify_runs.py --tamper ({datetime.now(timezone.utc).date().isoformat()} 실행, demo_runs/*.json)"
    put("ops.verify_files", files, f"{files}건", src)
    put("ops.verify_match", ok, f"{ok}건", src)
    put("ops.verify_mismatch", bad, f"{bad}건", src)
    put("ops.verify_tamper_caught", caught, f"{caught}건", src)


GROUNDING_META = {"generated_by", "inputs", "note", "previous", "experiment"}


def grounding_repro(py: str, given: str | None) -> None:
    """주입 실험을 기록된 입력·시드로 다시 재어(eval_grounding.py --inputs-from) 결과 항목을 견준다. given 이 있으면 그 파일을 쓴다."""
    ref_path = ROOT / "docs" / "eval" / "grounding_injection.json"
    with tempfile.TemporaryDirectory() as td:
        out = Path(given) if given else Path(td) / "g.json"
        if not given:
            subprocess.run([py, "scripts/eval_grounding.py", "--inputs-from", str(ref_path), "--out", str(out)], cwd=ROOT,
                           capture_output=True, text=True, timeout=3600, check=True)
        new = load(out)
    ref = load(ref_path)
    keys = sorted(k for k in ref if k not in GROUNDING_META)
    diff = [k for k in keys if ref.get(k) != new.get(k)]
    src = f"python scripts/eval_grounding.py --inputs-from docs/eval/grounding_injection.json ({datetime.now(timezone.utc).date().isoformat()} 실행, 결과 항목 {len(keys)}개 비교)"
    put("num.inj_repro_fields", len(keys), f"{len(keys)}개", src)
    put("num.inj_repro_diff", len(diff), f"{len(diff)}개", src)
    put("num.inj_repro_same", not diff, "모두 같았다" if not diff else f"{len(diff)}개 달랐다", src)


def gitleaks(binary: str) -> None:
    with tempfile.TemporaryDirectory() as td:
        rp = Path(td) / "r.json"
        pr = subprocess.run([binary, "git", str(ROOT), "--log-opts=--all", "--redact", "--no-banner", "--report-format", "json",
                             "--report-path", str(rp)], capture_output=True, text=True, timeout=900)
        log = pr.stdout + pr.stderr
        commits = int(re.search(r"(\d+) commits scanned", log).group(1))
        ver = subprocess.run([binary, "version"], capture_output=True, text=True).stdout.strip()
        found = json.loads(rp.read_text()) if rp.exists() and rp.stat().st_size else []
    src = f"gitleaks {ver} git --log-opts=--all --redact ({datetime.now(timezone.utc).date().isoformat()} 실행)"
    put("sec.gitleaks_version", ver, ver, src)
    put("sec.gitleaks_commits", commits, f"{commits}개", src)
    put("sec.gitleaks_findings", len(found), f"{len(found)}건", src)
    put("sec.gitleaks_detail", [{"rule": f["RuleID"], "file": f["File"], "line": f["StartLine"]} for f in found], None, src,
        "탐지 위치만 적는다(값은 --redact 로 가렸다)")


def env_history(app: Path) -> None:
    sys.path.insert(0, str(ROOT / "scripts"))
    from make_readonly_site import sensitive_values
    vals = sensitive_values(app / ".env")
    log = subprocess.run(["git", "-C", str(ROOT), "log", "-p", "--all", "--no-color", "--no-ext-diff"], capture_output=True, timeout=600).stdout
    hits = sorted({k for v, k in vals.items() if v.encode() in log})
    src = "git log -p --all 전체에서 .env 값(scripts/make_readonly_site.py sensitive_values) 검색"
    put("sec.env_values_checked", len(vals), f"{len(vals)}개", src)
    put("sec.env_history_hits", len(hits), f"{len(hits)}건", src, "값이 아닌 키 이름만 센다")
    put("sec.git_commits_all", int(subprocess.run(["git", "-C", str(ROOT), "rev-list", "--count", "--all"], capture_output=True, text=True).stdout),
        None, "git rev-list --count --all")
    F["sec.git_commits_all"]["display"] = f"{F['sec.git_commits_all']['value']}개"


def public_gate() -> None:
    """공개 서비스 API 가 접근 코드 없이는 닫혀 있는지(코드 없이 실행 목록을 요청해 상태 코드만 본다)."""
    import urllib.error
    import urllib.request
    url = "https://diligent-ai.vercel.app/api/runs"
    req = urllib.request.Request(url, headers={"User-Agent": "DiliGentQA deck-facts"})
    try:
        code = urllib.request.urlopen(req, timeout=20).status
    except urllib.error.HTTPError as e:
        code = e.code
    put("sec.public_no_code_status", code, str(code), f"공개 서비스 /api/runs 에 접근 코드 없이 요청({datetime.now(timezone.utc).date().isoformat()})")


SHORT = {"AKRE": "Akre", "POLEN": "Polen", "DAVIS": "Davis", "DODGE": "Dodge & Cox", "GARDNER": "Gardner Russo & Quinn",
         "WEITZ": "Weitz", "INVESCO QQQ": "QQQ", "ARK INNOVATION": "ARKK", "VANGUARD 500": "VFINX", "VANGUARD GROWTH": "VIGRX"}


def short(name: str | None) -> str | None:
    up = (name or "").upper()
    return next((v for k, v in SHORT.items() if up.startswith(k)), name)


def oss() -> None:
    o = load(ROOT / "docs" / "governance" / "oss_adoptions.json")
    s = "docs/governance/oss_adoptions.json"
    for g in ("software", "data", "design", "agent_material"):
        put(f"oss.{g}", [{"name": x["name"], "license": x["license"], "used_for": x.get("used_for")} for x in o[g]], None, f"{s}#{g}")
        put(f"oss.n_{g}", len(o[g]), f"{len(o[g])}개", f"{s}#{g}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--app-root")
    ap.add_argument("--pytest", action="store_true")
    ap.add_argument("--gitleaks")
    ap.add_argument("--grounding-repro", nargs="?", const="", default=None,
                    help="주입 실험을 기록된 입력으로 다시 재어 견준다(수 분). 경로를 주면 이미 만든 결과 파일을 쓴다")
    a = ap.parse_args()
    app = app_root(a.app_root)
    py = sys.executable
    prev = load(OUT)["facts"] if OUT.exists() else {}

    def section(prefixes: tuple[str, ...], fn, *args) -> None:
        try:
            fn(*args)
        except Exception as e:  # 지난 값을 두고 알린다
            kept = [k for k in prev if k.startswith(prefixes) and k not in F]
            for k in kept:
                F[k] = dict(prev[k], stale=True)
            STALE.append(f"{fn.__name__}: {type(e).__name__}: {e} → 지난 값 {len(kept)}개 유지")

    section(("akre.",), akre)
    section(("design.",), design)
    section(("num.", "judge.trap", "judge.ctrl", "judge.repeat", "judge.gpt", "cost.claude", "cost.gpt_6", "pit.", "hit."), evals)
    section(("oss.",), oss)
    section(("sec.public",), public_gate)
    section(("appx.",), eval_index)
    if app and (app / "runs").is_dir():
        section(("batch.", "turn.", "cost.gpt_run"), batch, app)
        section(("blind.",), blind, app)
        section(("ops.health",), health, app)
        section(("judge.rule",), rule_calibration, app, py)
        section(("sec.env", "sec.git_commits"), env_history, app)
    else:
        for k in prev:
            if k.startswith(("batch.", "turn.", "cost.gpt_run", "blind.", "ops.health", "judge.rule", "sec.env", "sec.git_commits")) and k not in F:
                F[k] = dict(prev[k], stale=True)
        STALE.append("앱 루트 runs/ 없음 → 지난 값 유지")
    if a.pytest:
        section(("ops.tests",), pytest_count, py)
    if a.gitleaks:
        section(("sec.gitleaks",), gitleaks, a.gitleaks)
    section(("ops.verify",), verify_runs, py)
    if a.grounding_repro is not None:
        section(("num.inj_repro",), grounding_repro, py, a.grounding_repro or None)
    for k, v in prev.items():  # 이번에 다시 재지 않은 묶음(테스트, gitleaks)은 지난 값을 그대로
        if k not in F and k.startswith(("ops.tests", "sec.gitleaks", "num.inj_repro")):
            F[k] = v
    out = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "generator": "scripts/finals_deck/collect_facts.py", "git_head": subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"],
                                                                                          capture_output=True, text=True).stdout.strip(),
           "stale": STALE, "facts": dict(sorted(F.items()))}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{rel(OUT)}: 숫자 {len(F)}개" + (f", 지난 값 유지 {len(STALE)}묶음" if STALE else ""))
    for s in STALE:
        print("  stale:", s)
    return 0


if __name__ == "__main__":
    sys.exit(main())
