"""실행 기록·평가 파일 → docs/proposal/deck/data.json

기획서(deck.html)에 나오는 숫자는 전부 이 파일이 만든 data.json 에서 온다. HTML 에는 숫자를 손으로 적지 않는다.

    python3 scripts/deck/collect_data.py [--run 실행기록.json] [--baseline 기준선.json] [--out .../data.json]

읽는 파일
  주 실행(헤드라인 숫자)   --run, 없으면 facts.json 의 headline_run 목록에서 처음 있는 파일
  단일 LLM 호출 기준선      --baseline(기본: docs/eval/baseline_akre_single_llm.json)
  나머지 실행              runs/*.json, demo_runs/*.json (실행 간 집계, 분기 추이 보강, 과거 시점 표, 운용사 비교표)
  손으로 관리하는 사실      docs/proposal/deck/facts.json (KIC 규모, 일정, 부록 문구, 실행별 문장 run_copy)
  아직 오지 않은 도표 자료  docs/proposal/deck/exhibits.json(없어도 됨). 아래 "exhibits" 참고
  화면 캡처                docs/proposal/deck/shots/*.png (있으면 shots.<이름> = true)
  코드 사실                diligent/*.py, tests/*.py (도구 수, 턴 상한, 테스트 수)
  Form ADV                 주 실행의 근거에 ADV 자료가 있으면 그것을, 없으면 diligent/adv.py 가 남긴 파일
                           (data/cache/adv_reports_v*.sqlite 의 SEC 월간 자료 색인, data/cache/adv_part1/<CRD>/*.json)을 읽기만 한다.

규칙
  - 모델 비용: 새 실행 기록은 요청마다 늘어난 비용(cost_usd_list_price)과 세션 누적(session_cost_usd_list_price)을 함께 남기고,
    옛 기록은 세션 누적값만 cost_usd_list_price 에 남겼다. 어느 쪽이든 세션마다 누적값의 최댓값을 잡아 더한다
    (조사 에이전트는 ②와 ④가 같은 세션이라 두 기록을 그냥 더하면 이중 합산이 된다).
  - 분기 추이: 주 실행의 추이에 같은 CIK 의 다른 실데이터 실행의 추이를 보탠다(앞쪽 분기만). 겹치는 분기 값이 하나라도
    다르면 그 실행은 쓰지 않는다. 쓴 실행 번호는 run.history.sources 에 남긴다. '에이전트가 본 것'을 말하는 숫자
    (조회 범위, 연속 초과 분기 수 등)는 주 실행이 직접 조회한 분기(own)만으로 센다.
  - run_copy: 특정 실행에서만 맞는 문장(예: 반대 측이 무엇을 고쳤는지)은 facts.json 의 run_copy[실행 번호]에 둔다.
    주 실행이 바뀌었는데 그 실행의 문장이 없으면 값이 비어 PLACEHOLDER 가 되고, render.py 가 실패한다(문장 재검토 강제).

exhibits (data.json 의 exhibits.<키>, 없으면 null → deck.js 가 PLACEHOLDER 블록을 그린다)
  pit        가정 × 기준 시점 상태표. docs/eval/akre_point_in_time.runs.json(케이스 → 실행 번호)이 있으면 그 실행들로,
             없으면 같은 운용사의 과거 시점(as_of) 실데이터 실행이 2건 이상일 때 자동으로 만든다.
  managers_comparison  운용사 비교표(최대 6행). docs/eval/six_managers.runs.json 이 있으면 그 실행들로, 없으면 서로 다른
             운용사의 실데이터 실행(as_of 없음)이 3곳 이상일 때 운용사마다 최신 실행으로 만든다.
             행: {"manager","size_eok","recommendation_label","strip":[상태…],"lookups","verdicts_label","duration_label","cost_label","control"}
  performance  보유 종목 기준 분기 수익률(추정)과 기여. 주 실행의 근거(성과 분석 결과)나 exhibits.json 에서 읽는다.
             {"period_old","period_new","covered_return","covered_share","benchmark":{"name","return","source"},
              "contributors":[{"name","contribution"}],"detractors":[...],"sectors":[{"name","contribution","weight_change"}]}
             contribution 은 이전 장부 대비 비율(예: 0.012 = +1.2%p). 수익률은 두 분기 모두 보유한 종목의 가격 수익률 추정이다.
  fund_mode_example  ETF·공모펀드 모드의 동작 예. 펀드 모드 실행(입력에 fund/mode=fund)이나 exhibits.json 에서 읽는다.
             {"fund","objective_source","recommendation_label","n_assumptions","run_id"}
  baseline3  3열 비교의 가운데 열(12개 분기와 등록 정보를 붙여 준 단일 LLM 호출). exhibits.json 에 적는다.
             {"cells":{"scope","turnover","options","regulatory","numbers","followup"}, "cost_label","duration_label"}
  injection  수치 대조 주입 실험. exhibits.json 또는 docs/eval/grounding_injection.json.
             {"n_cases", "kinds":[{"key","label","before":{"n","detected"},"after":{"n","detected"}}], "note"}
  finos      FINOS AI Governance Framework 통제 대응. {"framework","license","rows":[{"risk_id","risk","control","status"}]}
  oss        도입한 공개 자료(부록). {"rows":[{"name","by","use","license"}]}
  adv        Form ADV 규제 기준 운용자산 추이(자동). 위 'Form ADV' 참고
"""

from __future__ import annotations

import argparse
import ast
import datetime as dt
import glob
import json
import re
import sqlite3
import subprocess
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DECK = ROOT / "docs" / "proposal" / "deck"
DEFAULT_BASELINE = "docs/eval/baseline_akre_single_llm.json"
FALLBACK_RUN = "demo_runs/20261110-111535-5208ab.json"

MINUS = "−"
STATUS_KO = {"HOLDS": "유지", "WEAKENED": "약화", "BROKEN": "훼손", "UNVERIFIABLE": "확인 불가"}
VERDICT_KO = {"UPHOLD": "유지", "DOWNGRADE": "하향", "DISMISS": "기각", "NEEDS_MORE": "추가 조사", "REINSTATE": "되살림"}
AGENT_KEY = {"decomposer": "D", "investigator": "I", "redteam": "R"}
AGENT_NAME = {v: k for k, v in AGENT_KEY.items()}
PHASE_KO = {"decompose": "가정 분해", "investigate": "조사·판정", "redteam": "반대 측 검증", "brief": "브리프·수치 대조"}
DROP_LOOKBACK_QUARTERS = 6  # 표지 도표의 강조 구간(6개 분기 = 18개월)
TREND_KEYS = ("equity_value_usd", "net_flow_ratio", "option_rows", "n_equity_positions")  # 원자료에서 바로 나온 값만 비교
COMP_KEYS = ("price_effect_usd", "trade_effect_usd", "equity_value_change_pct")


# ---------------------------------------------------------------- 표기

def neg(s: str) -> str:
    return s.replace("-", MINUS)


def pct(v, nd=1, signed=False) -> str | None:
    if v is None:
        return None
    s = f"{v * 100:+.{nd}f}" if signed else f"{v * 100:.{nd}f}"
    return neg(s) + "%"


def num(v, nd=1) -> str:
    return neg(f"{v:.{nd}f}")


def eok(usd_value, nd=1) -> str:
    """달러 → 억 달러."""
    return neg(f"{usd_value / 1e8:.{nd}f}")


def ko_duration(sec: float) -> str:
    s = int(round(sec))
    m, s = divmod(s, 60)
    if m and s:
        return f"{m}분 {s}초"
    return f"{m}분" if m else f"{s}초"


def mmss(sec: float) -> str:
    s = int(round(sec))
    return f"{s // 60}:{s % 60:02d}"


def usd(v: float, nd=2) -> str:
    return f"{v:.{nd}f}달러"


def of_label(ok, n, unit: str, pct_: bool = True) -> str | None:
    """분수 표기(21/24) 대신 쓰는 말: '24회 모두' · '24회 중 21회(88%)'. 백분율은 값에서 계산한다(반올림은 정수)."""
    if ok is None or not n:
        return None
    if ok == n:
        return f"{n}{unit} 모두"
    return f"{n}{unit} 중 {ok}{unit}" + (f"({round(100 * ok / n)}%)" if pct_ else "")


def grounding_words(g: dict, evidence: list) -> dict:
    """수치 대조 결과를 분수 없이: '100%' · '숫자 35개 모두 출처 확인' · 어디까지 추적했는지.
    숫자마다 맞춘 근거를 따라가(derived_from) SEC 원문 주소에 닿는지 센다. 근거 ID 없이 가정의 기준값과 맞은 숫자는 '점검 기준'."""
    checked = g.get("numbers_checked") or 0
    matched = checked - (g.get("numbers_unmatched") or 0)
    byid = {e.get("id"): e for e in evidence}
    memo: dict = {}

    def to_doc(eid, seen=()):
        if eid in memo:
            return memo[eid]
        e = byid.get(eid)
        ok = bool(e) and (bool(e.get("url")) or any(to_doc(x, seen + (eid,)) for x in e.get("derived_from") or [] if x not in seen))
        memo[eid] = ok
        return ok

    ms = g.get("matches") or []
    n_doc = sum(1 for m in ms if m.get("evidence_id") and to_doc(m["evidence_id"]))
    n_crit = sum(1 for m in ms if not m.get("evidence_id") and m.get("rule") == "threshold")
    n_other = len(ms) - n_doc - n_crit
    trace = ("공시 원문까지" if ms and n_doc == len(ms) else
             "공시 원문·점검 기준까지" if ms and n_other == 0 else "인용 근거까지")
    return {"pct_label": f"{round(100 * matched / checked)}%" if checked else None,
            "all_label": of_label(matched, checked, "개", pct_=False),
            "text": f"숫자 {of_label(matched, checked, '개', pct_=False)} 출처 확인" if checked else None,
            "n_to_doc": n_doc, "n_to_criteria": n_crit, "trace_label": trace}


def short_date(iso: str) -> str:
    """2026-06-30 → '26.06"""
    return f"'{iso[2:4]}.{iso[5:7]}"


def kst_date(iso: str | None) -> str | None:
    if not iso:
        return None
    return (dt.datetime.fromisoformat(iso) + dt.timedelta(hours=9)).date().isoformat()


def model_label(model_id: str | None) -> str | None:
    """claude-opus-5-5 → Claude Opus 5.5"""
    if not model_id:
        return None
    m = re.fullmatch(r"claude-([a-z]+)-(\d+)-(\d+)(?:-\d{8})?", model_id)
    if m:
        return f"Claude {m.group(1).capitalize()} {m.group(2)}.{m.group(3)}"
    return model_id


# ---------------------------------------------------------------- 실행 기록 읽기

def load_json(path: Path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def rel(p: Path) -> str:
    try:
        return str(p.resolve().relative_to(ROOT))
    except ValueError:
        return str(p)


def is_run(obj) -> bool:
    return isinstance(obj, dict) and isinstance(obj.get("result"), dict) and isinstance(obj.get("events"), list)


def run_cost(events: list[dict]) -> float:
    """세션마다 누적 비용의 최댓값을 잡아 더한다(새 기록: session_cost_usd_list_price, 옛 기록: cost_usd_list_price)."""
    total, cur = 0.0, {}
    for e in events:
        if e.get("kind") == "usage":
            v = e.get("session_cost_usd_list_price")
            if v is None:
                v = e.get("cost_usd_list_price") or 0.0
            cur[e["agent"]] = max(cur.get(e["agent"], 0.0), v)
        elif e.get("kind") == "session_end":
            total += cur.pop(e["agent"], 0.0)
    return total + sum(cur.values())


def parse_input(v) -> dict:
    if isinstance(v, dict):
        return v
    try:
        return ast.literal_eval(v) if isinstance(v, str) else {}
    except Exception:
        return {}


def tool_calls(events: list[dict]) -> list[dict]:
    out = []
    for e in events:
        if e.get("kind") == "tool_call":
            tool = e.get("tool", "")
            out.append({"t": e["t"], "agent": AGENT_KEY.get(e["agent"], "?"), "tool": tool,
                        "kind": "submit" if tool.startswith("submit_") else "lookup", "input": parse_input(e.get("input"))})
    return out


def phases(events: list[dict]) -> list[dict]:
    marks = [(e["t"], e.get("name")) for e in events if e.get("kind") == "phase"]
    out = []
    for (t0, name), (t1, _) in zip(marks, marks[1:]):
        out.append({"key": name, "title": PHASE_KO.get(name, name), "t0": t0, "t1": t1, "dur": round(t1 - t0, 2),
                    "dur_label": f"{round(t1 - t0)}초"})
    return out


def trend_rows(evidence: list[dict]) -> list[dict]:
    """가장 긴 분기 추이 근거의 행. 새 형식(quarterly_turnover, turnover_ttm)이면 annualized_turnover(분기 값 ×4)를 채운다."""
    best: list[dict] = []
    for e in evidence:
        rows = (e.get("data") or {}).get("rows")
        if isinstance(rows, list) and rows and isinstance(rows[0], dict) and "equity_value_usd" in rows[0] \
                and ("annualized_turnover" in rows[0] or "quarterly_turnover" in rows[0]) and len(rows) > len(best):
            best = rows
    out = []
    for r in sorted(best, key=lambda r: r["period"]):
        r = dict(r)
        if r.get("annualized_turnover") is None and r.get("quarterly_turnover") is not None:
            r["annualized_turnover"] = round(r["quarterly_turnover"] * 4, 4)
        out.append(r)
    return out


def comparisons(evidence: list[dict]) -> dict[str, dict]:
    """운용사 전체의 분기 비교 근거: period_new → data.
    종목 상세 근거(position_detail)도 같은 키를 갖지만 종목 하나의 값이므로 뺀다(cusip/issuer 가 있거나 보유액 변화율이 없음)."""
    out = {}
    for e in evidence:
        d = e.get("data") or {}
        if "period_new" in d and "trade_effect_usd" in d and "price_effect_usd" in d \
                and "equity_value_change_pct" in d and "cusip" not in d and "issuer" not in d:
            out[d["period_new"]] = d
    return out


def status_counts(res: dict) -> dict:
    counts = {k: 0 for k in STATUS_KO}
    for s in (res.get("brief") or {}).get("assumption_status", []):
        counts[s["status"]] = counts.get(s["status"], 0) + 1
    return counts


def verdict_counts(res: dict) -> dict:
    counts = {k: 0 for k in VERDICT_KO}
    for v in (res.get("verdicts") or {}).get("verdicts", []):
        counts[v["verdict"]] = counts.get(v["verdict"], 0) + 1
    counts["total"] = sum(counts[k] for k in VERDICT_KO)
    return counts


def rejections(events: list[dict]) -> list[str]:
    out = []
    for e in events:
        if e.get("kind") == "tool_result" and str(e.get("tool", "")).startswith("submit_") and e.get("ok") is False:
            out.append("grounding" if "수치 대조" in str(e.get("error") or "") else "structure")
    return out


def summarize(run: dict, facts: dict) -> dict:
    """실행 하나의 요약(모든 실행에 공통)."""
    res, ev = run["result"], run["events"]
    calls = tool_calls(ev)
    inp = res.get("input") or {}
    manager = inp.get("manager")
    rec = ((res.get("brief") or {}).get("overall") or {}).get("recommendation")
    g = res.get("grounding") or {}
    dur = ev[-1]["t"] if ev else None
    cost = run_cost(ev)
    st = {s["assumption_id"]: s["status"] for s in (res.get("brief") or {}).get("assumption_status", [])}
    vc = verdict_counts(res)
    return {
        "id": res.get("run_id"),
        "manager": manager,
        "manager_short": (facts.get("manager_short") or {}).get(manager, manager),
        "synthetic": bool((res.get("source") or {}).get("synthetic")),
        "as_of": inp.get("as_of"),
        "cik": (res.get("focus") or {}).get("cik"),
        "period_new": (res.get("focus") or {}).get("period_new"),
        "recommendation": rec,
        "recommendation_label": (facts.get("recommendation_labels") or {}).get(rec, rec),
        "duration_s": dur,
        "duration_label": ko_duration(dur) if dur else None,
        "cost_usd": round(cost, 4),
        "cost_label": usd(cost),
        "n_assumptions": len(res.get("assumptions") or []),
        "status": status_counts(res),
        "strip": [st.get(a["id"]) for a in res.get("assumptions") or []],
        "verdicts": vc,
        "verdicts_label": " · ".join(f"{VERDICT_KO[k]} {vc[k]}" for k in VERDICT_KO if vc[k]).replace("유지 ", "판정 유지 ", 1),
        "n_discarded": len((res.get("brief") or {}).get("discarded") or []),
        "grounding": {"checked": g.get("numbers_checked"), "unmatched": g.get("numbers_unmatched")},
        "brief_submits": sum(1 for c in calls if c["tool"] == "submit_brief"),
        "rejections": rejections(ev),
        "calls": [{"agent": c["agent"], "tool": c["tool"], "kind": c["kind"]} for c in calls],
        "n_calls": len(calls),
        "inv_lookups": sum(1 for c in calls if c["kind"] == "lookup" and c["agent"] == "I"),
        "rt_lookups": sum(1 for c in calls if c["kind"] == "lookup" and c["agent"] == "R"),
        "metrics": [(a.get("metric"), a.get("operator"), a.get("threshold"), a.get("threshold_high"))
                    for a in res.get("assumptions") or []],
        "thesis": inp.get("thesis"),
    }


# ---------------------------------------------------------------- 분기 추이 합치기

def _same(a: dict, b: dict, keys) -> bool:
    for k in keys:
        x, y = a.get(k), b.get(k)
        if x is None or y is None:
            continue
        if isinstance(x, (int, float)) and isinstance(y, (int, float)):
            if abs(x - y) > max(1e-6, abs(x) * 1e-9):
                return False
        elif x != y:
            return False
    return True


def comps_with_trend(evidence: list[dict]) -> dict[str, dict]:
    """분기 비교 근거 + 추이 행에 들어 있는 분기별 주가·매매 효과(새 실행 기록 형식)."""
    comps = comparisons(evidence)
    for r in trend_rows(evidence):
        if r["period"] not in comps and r.get("price_effect_usd") is not None and r.get("trade_effect_usd") is not None:
            comps[r["period"]] = {"period_new": r["period"], "price_effect_usd": r["price_effect_usd"],
                                  "trade_effect_usd": r["trade_effect_usd"],
                                  "equity_value_change_pct": r.get("equity_value_change_pct"), "_from_trend": True}
    return comps


def merge_history(main: dict, others: list[dict], quiet: bool = False) -> dict:
    """주 실행의 분기 추이·분기 비교에 같은 CIK 의 다른 실데이터 실행 것을 보탠다(겹치는 값이 모두 같을 때만)."""
    res = main["result"]
    cik = (res.get("focus") or {}).get("cik")
    rows = {r["period"]: dict(r) for r in trend_rows(res.get("evidence") or [])}
    comps = comps_with_trend(res.get("evidence") or [])
    own_rows, own_comps = sorted(rows), sorted(comps)
    sources, conflicts = [res.get("run_id")], []
    for o in sorted(others, key=lambda r: r["result"].get("run_id") or "", reverse=True):
        ores = o["result"]
        if (ores.get("source") or {}).get("synthetic") or (ores.get("focus") or {}).get("cik") != cik \
                or ores.get("run_id") == res.get("run_id"):
            continue
        o_rows = {r["period"]: r for r in trend_rows(ores.get("evidence") or [])}
        o_comps = comps_with_trend(ores.get("evidence") or [])
        bad = [p for p in o_rows if p in rows and not _same(rows[p], o_rows[p], TREND_KEYS)]
        bad += [p for p in o_comps if p in comps and not _same(comps[p], o_comps[p], COMP_KEYS)]
        if bad:
            conflicts.append({"run": ores.get("run_id"), "periods": sorted(set(bad))})
            continue
        added = False
        for p, r in o_rows.items():
            if p not in rows:
                rows[p], added = dict(r), True
        for p, c in o_comps.items():
            if p not in comps:
                comps[p], added = c, True
        if added:
            sources.append(ores.get("run_id"))
    if conflicts and not quiet:
        print(f"warn: 분기 값이 주 실행과 달라 추이에 쓰지 않은 실행 {len(conflicts)}건(코드 판이 다름): "
              + ", ".join(c["run"] for c in conflicts), file=sys.stderr)
    return {"rows": [rows[p] for p in sorted(rows)], "comps": comps, "own_periods": own_rows,
            "own_comp_periods": own_comps, "sources": sources, "conflicts": conflicts}


# ---------------------------------------------------------------- 주 실행 상세

def thesis_items(thesis: str) -> list[str]:
    return [m.group(2).strip() for m in re.finditer(r"^\((\d+)\)\s*(.+)$", thesis or "", re.M)]


def numbers_in(s: str) -> set[str]:
    return set(re.findall(r"\d+(?:\.\d+)?", s))


def criterion_text(a: dict) -> str:
    op, th, hi, metric = a.get("operator"), a.get("threshold"), a.get("threshold_high"), a.get("metric")
    is_ratio = metric in ("max_position_weight", "annualized_turnover", "net_flow_ratio")
    unit = "개" if metric == "n_equity_positions" else ""
    fmt = (lambda v: pct(v, 0)) if is_ratio else (lambda v: f"{v:g}{unit}")
    if op == "between":
        return f"{th:g}~{hi:g}{unit}"
    if op == "<=":
        return f"{fmt(th)} 이하"
    if op == ">=":
        return f"{fmt(th)} 이상"
    if op == "==":
        return "없음" if th == 0 else "해당"
    return ""


METRIC_KO = {
    "n_equity_positions": "주식 종목 수",
    "max_position_weight": "단일 종목 최대 비중",
    "annualized_turnover": "회전율(분기 값 연환산)",
    "net_flow_ratio": "분기 순매매 비율",
    "option_rows": "옵션 포지션",
    "adv_disclosures": "징계 이력 공시(Form ADV)",
    "sec_registered": "SEC 등록 투자자문사",
}


def assumption_label(a: dict, overrides: dict) -> str:
    """facts.json 의 지정 > 실행 기록의 짧은 이름(label) > 지표 이름으로 만든 이름."""
    if a["id"] in overrides:
        return overrides[a["id"]]
    if a.get("label"):
        return neg(a["label"])
    metric = a.get("metric")
    if metric in METRIC_KO:
        return METRIC_KO[metric] if metric == "sec_registered" else f"{METRIC_KO[metric]} {criterion_text(a)}".strip()
    return (a.get("statement") or "")[:22]


def qualitative_basis(evs: list) -> str | None:
    """정성 가정을 판정한 근거 → 짧은 값. 지금은 브로셔 비교(핵심 인력 명단·전략 문구)만."""
    for e in evs:
        d = (e or {}).get("data") or {}
        if (e or {}).get("type") == "brochure" and d.get("previous") and d.get("personnel_changes") is not None:
            pc = d["personnel_changes"]
            same = not pc.get("added") and not pc.get("removed")
            # 4쪽 칸에 들어가게 짧게(비교한 판의 날짜와 전략 문구 유사도는 근거 화면에)
            return f"브로슈어 핵심 인력 명단, 직전 판과 {'같음' if same else '다름'}"
    return None


def measured_text(a: dict, check: dict, ctx: dict) -> str:
    metric, v = a.get("metric"), (check or {}).get("value")
    rows = ctx["rows"]
    if metric == "qualitative" or v is None:
        return "13F와 IAPD 요약 정보로는 측정 불가"
    if metric == "n_equity_positions":
        return f"{v:.0f}개"
    if metric == "max_position_weight":
        # 13F 는 운용사 전체 합산: 한도를 근소하게 넘어도 위탁 계좌 기준이 아니라 '약화'로 두는 까닭
        return f"{v * 100:.2f}% ({ctx['top_issuer']}, 운용사 전체)" if ctx["top_issuer"] else f"{v * 100:.2f}%(운용사 전체)"
    if metric == "annualized_turnover":
        prev = [r["annualized_turnover"] for r in rows[-4:-1]]
        tail = " · ".join(num(x * 100) for x in prev)
        return f"{pct(v)}. 직전 {len(prev)}개 분기 {tail}%" if prev else pct(v)
    if metric == "net_flow_ratio":
        prev = rows[-2]["net_flow_ratio"] if len(rows) >= 2 else None
        return f"{pct(v)}. 직전 분기 {pct(prev)}" if prev is not None else pct(v)
    if metric == "option_rows":
        if not v:
            return "0행"
        o = ctx["options"]
        if o.get("streak_start") and o.get("gap_before"):
            # 4쪽 칸 너비에 맞게 짧게: 공백 기간은 기준 시점 열과 9쪽에서 보인다
            tail = "다시" if o.get("had_earlier") else f"(앞선 {o['gap_before']}개 분기 없음)"
            return f"{o['issuer']} {o['kind']} {v:.0f}건 · {short_date(o['streak_start'])}부터 {tail}"
        return f"{o['issuer']} {o['kind']} {v:.0f}건, {o['first_period']}부터"
    if metric == "turnover_ttm":
        prev = [r.get("turnover_ttm") for r in rows[-3:-1] if r.get("turnover_ttm") is not None]
        return f"{pct(v)}. 직전 {len(prev)}개 분기 " + " · ".join(num(x * 100) for x in prev) + "%" if prev else pct(v)
    if metric == "raum_change_pct":
        rc = ctx.get("raum_change") or {}
        if rc.get("from_usd") and rc.get("to_usd"):
            return f"{pct(v)} (Form ADV {eok(rc['from_usd'])}억→{eok(rc['to_usd'])}억)"
        return f"{pct(v)} (Form ADV)"
    if metric == "adv_sma_borrowings":
        d = ctx.get("adv_filing_date")
        return ("해당 있음" if v else "해당 없음") + (f" (Form ADV {d} 제출)" if d else "")
    if metric == "held_8q_share":
        return f"{pct(v)}"
    if metric == "adv_disclosures":
        return "해당 사항 없음 (IAPD, 조회일 현재)" if not v else f"공시 있음({v:.0f})"
    if metric == "sec_registered":
        return "등록" if v else "미등록"
    return neg((check or {}).get("value_text") or str(v))


def issuer_short(name: str | None, names: dict) -> str:
    if not name:
        return ""
    return names.get(name) or names.get(name.upper()) or name.title()


def quote_before(events: list[dict], call: dict) -> dict | None:
    """그 도구 호출 바로 앞에 같은 에이전트가 남긴 말(사이에 다른 말이 없을 때). 판단을 말로 남긴 기록이다."""
    agent = AGENT_NAME.get(call["agent"])
    last = None
    for e in events:
        if e["t"] > call["t"]:
            break
        if e.get("agent") != agent:
            continue
        if e.get("kind") == "text":
            last = e
    if not last:
        return None
    # 근거 ID 괄호(예: "(E6, E21)")는 화면용 표기라 인용에서 뺀다
    text = re.sub(r"\s*\((?:E\d+(?:,\s*)?)+\)", "", last["text"]).strip()
    return {"t": last["t"], "text": text}


def typo(text: str) -> str:
    """인용문의 글자 모양만 맞춘다: 숫자 앞 붙임표(-17.8%) → 빼기표(−17.8%), 가정·신호 번호 괄호((A4), (S6)) 생략.
    번호는 실행마다 달라 4쪽 표의 번호와 섞이므로 뺀다. 뜻은 바꾸지 않는다."""
    t = re.sub(r"(?<![\w-])-(?=\d)", "−", text or "")
    return re.sub(r"\s*\((?:[AS]\d+)(?:\s*[,·]\s*[AS]\d+)*\)", "", t)


def clip(text: str, n: int = 62) -> str:
    """문장 경계(마침표, 쉼표)에서 n 자 안으로 자른다."""
    text = re.sub(r"\s+", " ", text or "").strip()
    if len(text) <= n:
        return text
    end = text.rfind(". ", 0, n)
    if end > 12:
        return text[:end + 1] + " …"
    ends = [text.rfind(b, 0, n) + len(b) - 1 for b in (", ", "고 ", "므로 ", "는데 ") if text.rfind(b, 0, n) > 12]
    cut = max(ends) if ends else -1
    if cut <= 12:  # 경계가 없으면 낱말 사이에서(숫자 한가운데서 자르지 않게)
        sp = text.rfind(" ", 0, n)
        cut = sp if sp > 12 else n
    return text[:cut].rstrip(",. ") + "…"


def build_decisions(run: dict, facts: dict, ctx: dict) -> list[dict]:
    """판단 지점(최대 6곳). 시각과 사실은 실행 기록에서, 말은 에이전트가 남긴 그대로(길면 문장 경계에서 줄임).
    새 실행 기록에 있는 것(조사 계획, 지난 점검 대조, 직접 등록한 신호, 반대 측 계획·참고 자료, 수치 대조 반려)을 먼저 고른다."""
    res, ev = run["result"], run["events"]
    calls = tool_calls(ev)
    names = facts.get("issuer_names") or {}
    asm = res.get("assumptions") or []
    checks = {c["assumption_id"]: c for c in res.get("checks") or []}
    inv = [c for c in calls if c["agent"] == "I"]
    rt = [c for c in calls if c["agent"] == "R"]
    found: dict[str, dict] = {}

    def add(key, name, t, text=None, quote=None, suffix=None):
        found[key] = {"key": key, "name": name, "t": t, "label": mmss(t), "text": text, "quote": quote, "suffix": suffix}

    def next_words(agent: str, t0: float, within: float = 12.0):
        for e in ev:
            if e["t"] > t0 and e["t"] - t0 <= within and e.get("agent") == agent and e.get("kind") in ("text", "thinking"):
                return e
        return None

    # 가정과 편향
    sub = [c for c in calls if c["tool"] == "submit_assumptions"]
    if sub:
        proposed = [a for a in asm if "담당자 확인" in (a.get("statement") or "")]
        n_unm = sum(1 for a in asm if a.get("metric") == "qualitative" or (checks.get(a["id"]) or {}).get("status") == "NOT_MEASURABLE")
        bias = res.get("thesis_bias_flags") or []
        parts = [f"가정 {len(asm)}개로 분해"]
        if bias:
            parts.append(f"선정 논리의 ‘{bias[0].get('bias_label') or bias[0].get('bias')}’ 표시")
        if proposed:
            parts.append(f"제안한 기준 {len(proposed)}개는 담당자 확인 요청")
        elif n_unm:
            parts.append(f"측정할 수 없는 가정 {n_unm}개는 추가 질의로")
        add("assumptions", "가정과 편향" if bias else "가정과 기준", sub[-1]["t"], text=", ".join(parts))

    # 조사 계획(계획 이벤트)
    plan = next((e for e in ev if e.get("kind") == "plan" and e.get("agent") == "investigator"), None)
    if plan:
        add("plan", "조사 계획", plan["t"], quote=clip(typo(plan.get("text", "")), 64))

    # 지난 점검 대조
    prev = next((c for c in inv if c["tool"] == "previous_review"), None)
    pr = res.get("previous_review") or {}
    if prev and pr.get("found"):
        w = next_words("investigator", prev["t"])
        n_ch = len((res.get("brief") or {}).get("changes_since_last") or [])
        when = f"기준 시점 {pr['as_of']}" if pr.get("as_of") else pr.get("reviewed_on")
        same_q = pr.get("period_new") and pr.get("period_new") == ctx["period_new"]
        add("memory", "지난 점검 대조", prev["t"],
            text=f"지난 점검({when}) 기록을 불러와 " + ("같은 분기끼리 대조" if same_q else "분기 변화를 대조"),
            suffix=f"바뀐 가정 {n_ch}건 표시" if n_ch else "바뀐 가정 없음")

    # 선별에 없던 신호를 직접 등록
    props = [c for c in inv if c["tool"] == "propose_signal"]
    if props:
        titles = [typo(c["input"].get("title", "")) for c in props if c["input"].get("title")]
        lead = f"선별에 없던 신호 {len(props)}건 직접 등록" if len(props) > 1 else "선별에 없던 신호 직접 등록"
        add("propose", "놓친 신호 등록", props[0]["t"], text=lead + (f": ‘{titles[0]}’" + (" 등" if len(titles) > 1 else "") if titles else ""))

    # 반대 측: 계획, 추가 조회, 참고 자료
    rplan = next((e for e in ev if e.get("kind") == "plan" and e.get("agent") == "redteam"), None)
    rt_look = [c for c in rt if c["kind"] == "lookup"]
    pb = [x for x in (res.get("playbook_consultations") or []) if x.get("role") == "redteam"]
    vc = {}
    for v in (res.get("verdicts") or {}).get("verdicts", []):
        vc[v["verdict"]] = vc.get(v["verdict"], 0) + 1
    if rplan or rt_look:
        bits = []
        for c in rt_look:
            i = c["input"]
            if c["tool"] == "consult_playbook":
                continue
            if c["tool"] == "compare_quarters" and i.get("period_new") and i.get("period_new") != ctx["period_new"]:
                bits.append(f"{i['period_new']} 분기 분해")
            elif c["tool"] == "trend":
                bits.append(f"{i.get('n_quarters')}개 분기 추이")
            elif c["tool"] == "form_adv":
                bits.append("Form ADV 재조회")
            elif c["tool"] == "position_detail":
                bits.append(f"{issuer_short(i.get('query'), names)} 종목 상세")
            elif c["tool"] == "list_quarters":
                bits.append("정정 공시 확인")
        if pb:
            bits.append(f"참고 자료 ‘{pb[0].get('title')}’")
        # 같은 종류는 묶는다: '2026-03-31 분기 분해 · 2025-12-31 분기 분해' → '분기 분해 2회'
        nq = sum(1 for x in bits if x.endswith(" 분기 분해"))
        if nq > 1:
            bits = [f"분기 분해 {nq}회"] + [x for x in bits if not x.endswith(" 분기 분해")]
        t0 = rplan["t"] if rplan else (quote_before(ev, rt_look[0]) or {"t": rt_look[0]["t"]})["t"]
        quote = clip(typo(rplan.get("text", "")), 60) if rplan else (quote_before(ev, rt_look[0]) or {}).get("text")
        down = vc.get("DOWNGRADE", 0)
        add("redteam", "반대 측의 검증 계획", t0, text=" · ".join(bits), quote=quote,
            suffix=" · ".join(bits) + (f" → 하향 {down}건" if down else ""))
        if rplan:  # 계획 문장은 짧게, 무엇을 했는지는 뒤에
            found["redteam"]["text"] = None

    # 수치 대조 반려 → 다시 제출
    rej = next((e for e in ev if e.get("kind") == "tool_result" and str(e.get("tool") or "").startswith("submit_") and e.get("ok") is False), None)
    if rej:
        err = str(rej.get("error") or "")
        m = re.search(r"'([^']+)'\(근거 데이터에 없는 값\)", err)
        mid = re.search(r"(S\d+): 근거 ID가 필요", err)
        ok_t = next((c["t"] for c in calls if c["tool"] == rej.get("tool") and c["t"] > rej["t"]), None)
        if m:
            what = f"수치 대조에서 근거에 없는 숫자 ‘{m.group(1)}’ 발견 → 반려"
        elif mid:
            what = f"제출 검증에서 근거 ID 없는 판정({mid.group(1)}) 발견 → 반려"
        elif rej.get("tool") == "submit_brief":
            what = "수치 대조에서 근거에 없는 숫자 발견 → 반려"
        else:
            what = "제출 검증에서 형식 오류 발견 → 반려"
        add("rejection", "반려 → 다시 제출", rej["t"], text=what + (f". {mmss(ok_t)}에 수정 후 재제출해 통과" if ok_t else ""))

    # 예전 실행 기록용(새 기록이 없을 때만 고른다)
    trend = next((c for c in inv if c["tool"] == "trend"), None)
    if trend:
        q = quote_before(ev, trend)
        add("scope", "비교 범위", q["t"] if q else trend["t"], text=f"최신 두 분기 비교에 {trend['input'].get('n_quarters')}개 분기 추이를 더함",
            quote=q["text"] if q else None)
    stop = next((c for c in inv if c["tool"] == "submit_assessment"), None)
    if stop:
        k = sum(1 for c in inv if c["kind"] == "lookup" and c["t"] < stop["t"])
        q = quote_before(ev, stop)
        add("stop", "종료 시점", q["t"] if q else stop["t"], text=f"조회 {k}회 뒤 판정 제출", quote=q["text"] if q else None,
            suffix=f"조회 {k}회 뒤")
    brief_call = next((c for c in inv if c["tool"] == "submit_brief"), None)
    if brief_call:
        sig = {x["id"]: x for x in res.get("signals") or []}
        down = [issuer_short(((sig.get(v["signal_id"]) or {}).get("facts") or {}).get("issuer"), names) or v["signal_id"]
                for v in (res.get("verdicts") or {}).get("verdicts", []) if v["verdict"] == "DOWNGRADE"]
        extra = ((facts.get("run_copy") or {}).get(res.get("run_id")) or {}).get("reflect_extra")
        add("reflect", "반박 반영", brief_call["t"],
            text=". ".join([x for x in [f"반대 측의 하향을 받아들여 {' · '.join(down)} 신호의 영향을 낮춤" if down else None, extra] if x])
            or "반대 측 판정을 반영해 최종 브리프 제출")

    order = ["assumptions", "plan", "memory", "propose", "redteam", "rejection", "scope", "stop", "reflect"]
    picked = [found[k] for k in order if k in found][:6]
    return sorted(picked, key=lambda d: d["t"])


def detail(run: dict, facts: dict, code: dict, hist: dict) -> dict:
    res, ev = run["result"], run["events"]
    base = summarize(run, facts)
    evidence = res.get("evidence") or []
    rows = hist["rows"]
    cmps = hist["comps"]
    own = set(hist["own_periods"])
    asm = res.get("assumptions") or []
    checks = {c["assumption_id"]: c for c in res.get("checks") or []}
    brief = res.get("brief") or {}
    status = {s["assumption_id"]: s["status"] for s in brief.get("assumption_status", [])}
    focus = res.get("focus") or {}
    latest_cmp = cmps.get(focus.get("period_new")) or (cmps[max(cmps)] if cmps else {})
    names = facts.get("issuer_names") or {}

    # ---- 분기 표(합친 추이). own = 주 실행이 직접 조회한 분기
    quarters = []
    for i, r in enumerate(rows):
        c = cmps.get(r["period"], {})
        t4 = sum(x["annualized_turnover"] for x in rows[i - 3:i + 1]) / 4 if i >= 3 else None
        own_t4 = t4 if i >= 3 and all(x["period"] in own for x in rows[i - 3:i + 1]) else None
        pe, te = c.get("price_effect_usd"), c.get("trade_effect_usd")
        both = min(pe or 0, 0) + min(te or 0, 0)
        price_share = (min(pe, 0) / both) if (pe is not None and both) else None
        quarters.append({
            "period": r["period"], "label": short_date(r["period"]), "year": r["period"][:4], "own": r["period"] in own,
            "equity_eok": round(r["equity_value_usd"] / 1e8, 1),
            "change_pct": c.get("equity_value_change_pct"),
            "price_eok": round(pe / 1e8, 1) if pe is not None else None,
            "price_eok2": round(pe / 1e8, 2) if pe is not None else None,  # 0.0억으로 보일 만큼 작을 때 표기용
            "trade_eok": round(te / 1e8, 1) if te is not None else None,
            "price_share_label": f"{abs(round(price_share * 100)):.0f}%" if price_share is not None else None,
            "net_flow": r.get("net_flow_ratio"),
            "turnover": r.get("annualized_turnover"),
            "turnover_4q": round(t4, 4) if t4 is not None else None,
            "turnover_4q_own": round(own_t4, 4) if own_t4 is not None else None,
            "option_rows": r.get("option_rows"),
            "n_positions": r.get("n_equity_positions"),
        })
    own_q = [q for q in quarters if q["own"]]
    by_period = {q["period"]: q for q in quarters}

    # ---- 표지: 18개월 감소
    drop = None
    if len(rows) > DROP_LOOKBACK_QUARTERS:
        a, b = rows[-1 - DROP_LOOKBACK_QUARTERS], rows[-1]
        span = [cmps.get(r["period"]) for r in rows[-DROP_LOOKBACK_QUARTERS:]]
        change = b["equity_value_usd"] - a["equity_value_usd"]
        trade = sum(c["trade_effect_usd"] for c in span if c) if all(span) else None
        p = b["equity_value_usd"] / a["equity_value_usd"] - 1
        share = trade / change if trade is not None and change else None
        drop = {
            "from_period": a["period"], "to_period": b["period"],
            "from_eok": eok(a["equity_value_usd"]), "to_eok": eok(b["equity_value_usd"]),
            "months": DROP_LOOKBACK_QUARTERS * 3, "quarters": DROP_LOOKBACK_QUARTERS,
            "pct": round(p, 4), "pct_label": pct(p, 0), "pct_label1": pct(p, 1),
            "pct_abs_label": f"{abs(round(p * 100))}%",  # '56% 감소'처럼 부호 없이 쓸 때
            "trade_share": round(share, 3) if share is not None else None,
            # 1% 단위, 반올림은 0.5 올림(76.5% → 77%)
            "trade_share_label": f"약 {int(share * 100 + 0.5)}%" if share is not None else None,
            "price_share_label": f"약 {100 - int(share * 100 + 0.5)}%" if share is not None else None,
        }

    def quarter_facts(q):
        if not q:
            return None
        return {"period": q["period"], "change_label": pct(q["change_pct"]),
                "price_eok": num(q["price_eok"]) if q["price_eok"] is not None else None,
                "trade_eok": num(q["trade_eok"]) if q["trade_eok"] is not None else None,
                "price_share_label": q["price_share_label"], "net_flow_label": pct(q["net_flow"]),
                "turnover_label": pct(q["turnover"]), "turnover_4q_label": pct(q["turnover_4q"])}
    latest = quarter_facts(quarters[-1] if quarters else None)
    prev = quarter_facts(quarters[-2] if len(quarters) > 1 else None)

    # ---- 기준과 이탈
    def threshold_of(metric):
        return next((a.get("threshold") for a in asm if a.get("metric") == metric), None)
    th_turn, th_flow = threshold_of("annualized_turnover"), threshold_of("net_flow_ratio")
    over_own = [q for q in own_q if th_turn is not None and q["turnover"] is not None and q["turnover"] > th_turn]
    breach = [q for q in quarters if th_flow is not None and q["net_flow"] is not None and q["net_flow"] < th_flow]
    turnover = {
        "threshold_label": pct(th_turn, 0), "threshold": th_turn,
        "latest_label": latest["turnover_label"] if latest else None,
        "over_labels": " · ".join(num(q["turnover"] * 100) for q in over_own),
        "n_over": len(over_own),
        "t4q_latest_label": latest["turnover_4q_label"] if latest else None,
        "t4q_prev_label": prev["turnover_4q_label"] if prev else None,
        "t4q_latest_period": latest["period"] if latest else None,
        "t4q_prev_period": prev["period"] if prev else None,
    }
    proposed = next((a for a in asm if a.get("metric") == "net_flow_ratio" and "담당자 확인" in (a.get("statement") or "")), None)
    netflow = {
        "threshold_label": pct(th_flow, 0), "threshold": th_flow,
        "latest_label": latest["net_flow_label"] if latest else None,
        "prev_label": prev["net_flow_label"] if prev else None,
        "n_breach": len(breach), "n_quarters": len(quarters),
        "n_negative": sum(1 for q in quarters if (q["net_flow"] or 0) < 0),
        "proposed": bool(proposed),
    }

    # ---- 옵션
    def first_option(qs):
        first = next((q for q in qs if q["option_rows"]), None)
        zero = 0
        for q in qs:
            if q["option_rows"]:
                break
            zero += 1
        return first, zero
    first_opt, zero_before = first_option(quarters)
    _, zero_own = first_option(own_q)
    opt_pos = (latest_cmp.get("option_positions_new") or [{}])[0]
    kind = {"Call": "콜옵션", "Put": "풋옵션"}.get(opt_pos.get("put_call"), "옵션")
    opt_issuer = issuer_short(opt_pos.get("issuer"), names)
    if not opt_issuer:  # 옛 실행 기록에는 옵션 종목이 근거에 따로 없다 → 브리프 문장에서 찾는다
        m = re.search(r"([A-Z][A-Za-z]+) 콜옵션", json.dumps(brief, ensure_ascii=False))
        opt_issuer, kind = (m.group(1), "콜옵션") if m else ("", kind)
    streak_start, gap, earlier = None, 0, False
    if quarters and quarters[-1]["option_rows"]:
        i = len(quarters) - 1
        while i > 0 and quarters[i - 1]["option_rows"]:
            i -= 1
        streak_start = quarters[i]["period"]
        j = i - 1
        while j >= 0 and not quarters[j]["option_rows"]:
            gap, j = gap + 1, j - 1
        earlier = j >= 0
    options = {
        "first_period": streak_start or (first_opt["period"] if first_opt else None),
        "streak_start": streak_start, "gap_before": gap, "had_earlier": earlier,
        "zero_quarters": gap if streak_start else zero_before, "zero_quarters_own": zero_own,
        "rows": quarters[-1]["option_rows"] if quarters else None,
        "issuer": opt_issuer, "kind": kind,
        "share_label": pct(latest_cmp.get("option_value_share")),
    }

    # ---- 최대 비중 종목
    mp = latest_cmp.get("max_position") or {}
    limit = (res.get("input") or {}).get("mandate", {}).get("max_position_weight")
    if not mp and rows and rows[-1].get("max_position_issuer"):
        mp = {"new": {"issuer": rows[-1]["max_position_issuer"], "weight": rows[-1].get("max_position_weight")},
              "old": {"issuer": rows[-2].get("max_position_issuer"), "weight": rows[-2].get("max_position_weight")} if len(rows) > 1 else {}}
    top = {
        "issuer": issuer_short((mp.get("new") or {}).get("issuer"), names),
        "weight_label": f"{(mp.get('new') or {}).get('weight', 0) * 100:.2f}%" if mp else None,
        "prev_weight_label": f"{(mp.get('old') or {}).get('weight', 0) * 100:.2f}%" if mp else None,
        "limit_label": pct(limit, 0),
    }
    adv_ev = next((e.get("data") for e in evidence if (e.get("data") or {}).get("raum_change") or e.get("type") == "adv"), {}) or {}
    ctx = {"rows": rows, "top_issuer": top["issuer"], "options": options, "period_new": focus.get("period_new"),
           "quarter_by_period": by_period, "raum_change": adv_ev.get("raum_change"), "adv_filing_date": adv_ev.get("adv_filing_date"),
           "evidence_by_id": {e.get("id"): e for e in evidence}}

    # ---- 가정 점검표
    lab_over = (facts.get("assumption_labels") or {}).get(base["id"], {})
    item_of = (facts.get("assumption_thesis_item") or {}).get(base["id"], {})
    verdict_of_signal = {v["signal_id"]: v["verdict"] for v in (res.get("verdicts") or {}).get("verdicts", [])}
    verdict_of_asm: dict[str, str] = {}
    for s in brief.get("top_signals", []):
        v = s.get("redteam") or verdict_of_signal.get(s.get("signal_id"))
        for aid in s.get("assumption_ids", []):
            verdict_of_asm.setdefault(aid, v)
    asked = {q["assumption_id"] for q in brief.get("ddq_questions", [])}
    table = []
    for a in asm:
        st = status.get(a["id"])
        chk = checks.get(a["id"], {})
        v = verdict_of_asm.get(a["id"]) if st in ("WEAKENED", "BROKEN") else None
        meas = measured_text(a, chk, ctx)
        # 정성 가정이라도 에이전트가 근거(브로셔 비교 등)로 판정했으면 그 근거의 값을 적는다('측정 불가'와 '유지'가 같이 보이지 않게)
        if a.get("metric") == "qualitative" and st in ("HOLDS", "WEAKENED", "BROKEN"):
            ids = next((x.get("evidence_ids") or [] for x in brief.get("assumption_status", []) if x.get("assumption_id") == a["id"]), [])
            meas = qualitative_basis([ctx["evidence_by_id"].get(i) for i in ids]) or meas
        table.append({
            "id": a["id"], "label": assumption_label(a, lab_over), "item": item_of.get(a["id"]),
            "metric": a.get("metric"), "measured": meas,
            "status": st, "status_ko": STATUS_KO.get(st, st),
            "verdict": v, "verdict_ko": VERDICT_KO.get(v) if v else None,
            "asked": a["id"] in asked,
            "proposed": "담당자 확인" in (a.get("statement") or ""),
        })

    # ---- 선정 논리
    items = thesis_items((res.get("input") or {}).get("thesis", ""))
    short = (facts.get("thesis_short") or {}).get(base["manager"])
    if short and len(short) == len(items) and all(numbers_in(s) <= numbers_in(f) for s, f in zip(short, items)):
        thesis = short
    else:
        if short:
            print("warn: facts.json 의 thesis_short 가 실행 기록의 선정 논리와 맞지 않아 원문을 쓴다", file=sys.stderr)
        thesis = items
    mandate = (res.get("input") or {}).get("mandate") or {}
    mandate_chips = []
    if mandate.get("max_position_weight") is not None:
        mandate_chips.append(f"단일 종목 한도 {pct(mandate['max_position_weight'], 0)}")
    if mandate.get("allow_options") is False:
        mandate_chips.append("옵션 금지")

    # ---- 호출과 판단
    calls = tool_calls(ev)
    inv = [c for c in calls if c["agent"] == "I"]
    rt = [c for c in calls if c["agent"] == "R"]
    inv_trend = next((c for c in inv if c["tool"] == "trend"), None)
    rt_trend = next((c for c in rt if c["tool"] == "trend"), None)
    rt_cmp = next((c for c in rt if c["tool"] == "compare_quarters"
                   and c["input"].get("period_new") != focus.get("period_new")), None)
    inv_n = (inv_trend or {}).get("input", {}).get("n_quarters")
    rt_n = (rt_trend or {}).get("input", {}).get("n_quarters")
    scope_bits = []
    if inv_n:
        scope_bits.append(f"{inv_n}개 분기를 스스로 조회")
    if rt_n and rt_n > (inv_n or 0):
        scope_bits.append(f"반대 측이 {rt_n}개 분기로 확대")
    elif rt_cmp:
        is_prev = prev and rt_cmp["input"].get("period_new") == prev["period"]
        scope_bits.append(f"반대 측은 {'직전 분기' if is_prev else rt_cmp['input'].get('period_new') + ' 분기'}를 분해")

    n_unverifiable_q = sum(1 for q in brief.get("ddq_questions", []) if not q.get("catch_all") and status.get(q["assumption_id"]) == "UNVERIFIABLE")
    n_catch_q = sum(1 for q in brief.get("ddq_questions", []) if q.get("catch_all"))
    kinds: dict[str, int] = {}
    for e in evidence:
        kinds[e.get("kind", "?")] = kinds.get(e.get("kind", "?"), 0) + 1
    own_cmps = [cmps[p] for p in hist["own_comp_periods"]]
    residuals = [c.get("identity_residual_usd") for c in own_cmps if not c.get("_from_trend")]
    residual_zero = bool(residuals) and all(r is not None and abs(r) < 0.5 for r in residuals)
    g = res.get("grounding") or {}
    model = res.get("model") or code.get("default_model")
    fetched = [e.get("fetched_at") for e in evidence if e.get("fetched_at")]
    copy = (facts.get("run_copy") or {}).get(base["id"]) or {}

    # 지표 이름으로 찾는 가정 값(문구 틀에서 가정 번호 대신 쓴다)
    by_metric = {}
    for a in asm:
        if a.get("metric") and a["metric"] != "qualitative":
            c = checks.get(a["id"], {})
            th = a.get("threshold")
            by_metric[a["metric"]] = {"id": a["id"], "label": assumption_label(a, {}), "value_text": neg(c.get("value_text") or "") or None,
                                      "criterion_text": c.get("criterion_text"), "status": status.get(a["id"]),
                                      "status_ko": STATUS_KO.get(status.get(a["id"])),
                                      "threshold_label": (pct(th, 0) if isinstance(th, (int, float)) and abs(th) <= 1.5 and a["metric"].endswith(("_pct", "_ttm", "_weight", "_share"))
                                                          else (f"{th:g}" if isinstance(th, (int, float)) else None)),
                                      "question": next((q.get("question") for q in brief.get("ddq_questions") or [] if q.get("assumption_id") == a["id"]), None)}
    broken_short = [METRIC_SHORT.get(m, v["label"]) for m, v in by_metric.items() if v["status"] == "BROKEN"]
    # 에이전트가 직접 등록한 신호(숫자는 표기용 글자로)
    proposed_sig = None
    for sg in res.get("signals") or []:
        if sg.get("origin") == "agent":
            f = sg.get("facts") or {}
            labels = {k: (pct(v) if k.endswith(("_pct", "_ratio")) else (eok(v) + "억 달러" if k.endswith("_usd") else str(v)))
                      for k, v in f.items() if isinstance(v, (int, float))}
            verdict = next((v["verdict"] for v in (res.get("verdicts") or {}).get("verdicts", []) if v["signal_id"] == sg["id"]), None)
            proposed_sig = {"id": sg["id"], "title": typo(sg.get("title") or ""), "labels": labels, "verdict": verdict,
                            "verdict_ko": VERDICT_KO.get(verdict), "facts": {k: v for k, v in f.items() if isinstance(v, (int, float, str))}}
            break
    rej = [e for e in ev if e.get("kind") == "tool_result" and e.get("tool") == "submit_brief" and e.get("ok") is False]
    flags = sorted({fl for v in (res.get("verdicts") or {}).get("verdicts", []) for fl in (v.get("reasoning_flags") or [])})
    disc = brief.get("discarded") or []

    return {
        **{k: base[k] for k in ("id", "manager", "manager_short", "synthetic", "as_of", "recommendation",
                                "recommendation_label", "duration_s", "duration_label", "cost_usd", "status", "verdicts",
                                "verdicts_label", "n_discarded", "n_assumptions")},
        "date": kst_date(res.get("created_at")),
        "collected_on": kst_date(max(fetched)) if fetched else None,
        "collected_range": (kst_date(min(fetched)) + ("~" + kst_date(max(fetched))[-2:] if kst_date(min(fetched))[:8] == kst_date(max(fetched))[:8]
                            and kst_date(min(fetched)) != kst_date(max(fetched)) else ("~" + kst_date(max(fetched)) if kst_date(min(fetched)) != kst_date(max(fetched)) else "")))
                           if fetched else None,
        "model": model, "model_label": model_label(model),
        "model_recorded": bool(res.get("model")),
        "source": (res.get("source") or {}).get("name"),
        "period_old": focus.get("period_old"), "period_new": focus.get("period_new"),
        "duration_s_label": f"{round(base['duration_s'])}초",
        "cost_label": usd(base["cost_usd"], 2), "cost_label1": usd(base["cost_usd"], 1),
        "n_thesis": len(items), "thesis": thesis, "mandate": mandate_chips,
        "assumptions": table,
        "n_signals": len(brief.get("top_signals") or []),
        "ddq": {"n": len(brief.get("ddq_questions") or []), "unverifiable": n_unverifiable_q, "catch_all": n_catch_q,
                "signal": len(brief.get("ddq_questions") or []) - n_unverifiable_q - n_catch_q,
                "breakdown_label": " · ".join(x for x in [f"확인 불가 {n_unverifiable_q}" if n_unverifiable_q else None,
                                                           f"신호 {len(brief.get('ddq_questions') or []) - n_unverifiable_q - n_catch_q}",
                                                           f"마무리 {n_catch_q}" if n_catch_q else None] if x),
                "by_assumption": {q["assumption_id"]: q.get("question") for q in brief.get("ddq_questions") or [] if q.get("assumption_id")}},
        "evidence": {"n": len(evidence), "filing": kinds.get("filing", 0), "computed": kinds.get("computed", 0),
                     "adviser": kinds.get("adviser", 0), "search": kinds.get("search", 0),
                     "with_url": sum(1 for e in evidence if e.get("url")),
                     # 3쪽 작업량: 이 실행이 조회한 서로 다른 SEC 원문(주소 기준). 13F 와 그 밖(IAPD·Form ADV·브로슈어)
                     "docs": len({e["url"] for e in evidence if e.get("url")}),
                     "docs_13f": len({e["url"] for e in evidence if e.get("url") and e.get("kind") == "filing"}),
                     "docs_other": len({e["url"] for e in evidence if e.get("url") and e.get("kind") != "filing"}),
                     "docs_other_label": "·".join(dict.fromkeys(
                         {"adviser": "IAPD", "adv": "Form ADV", "brochure": "브로슈어"}.get(e.get("type"), e.get("type") or "")
                         for e in evidence if e.get("url") and e.get("kind") != "filing")) or None},
        "grounding": {"checked": g.get("numbers_checked"),
                      "matched": (g.get("numbers_checked") or 0) - (g.get("numbers_unmatched") or 0),
                      "label": f"{(g.get('numbers_checked') or 0) - (g.get('numbers_unmatched') or 0)}/{g.get('numbers_checked')}",
                      **grounding_words(g, evidence),
                      "first_try": base["brief_submits"] == 1 and not rej,
                      "rejections": len(rej),
                      "scope": g.get("scope"),
                      "scope_label": "그 항목이 인용한 근거 안의" if g.get("scope") == "cited-evidence" else "근거 저장소에 있는"},
        "by_metric": by_metric,
        "proposed": proposed_sig,
        "broken_short_label": "·".join(broken_short) or None,
        "changes": brief.get("changes_since_last") or [],
        "n_changes": len(brief.get("changes_since_last") or []),
        "bias_flags": [b.get("bias_label") or b.get("bias") for b in res.get("thesis_bias_flags") or []],
        "reasoning_flags": flags,
        "discarded": {"n": len(disc), "first_reason": (disc[0].get("reason") if disc else None)},
        "playbook": [x.get("title") for x in res.get("playbook_consultations") or []],
        "previous_review": {k: (res.get("previous_review") or {}).get(k) for k in ("found", "run_id", "reviewed_on", "recommendation")},
        "integrity": {k: (res.get("integrity") or {}).get(k) for k in ("algorithm", "events")} if res.get("integrity") else None,
        "skills_used": sorted({x for v in (res.get("skills") or {}).values() for x in v}),
        "calls": {"total": len(calls), "lookups": sum(1 for c in calls if c["kind"] == "lookup"),
                  "submits": sum(1 for c in calls if c["kind"] == "submit"),
                  "inv_lookups": base["inv_lookups"], "rt_lookups": base["rt_lookups"]},
        "scope": {"inv_quarters": inv_n, "rt_quarters": rt_n, "max_quarters": max(inv_n or 0, rt_n or 0) or None,
                  "text": ". ".join(scope_bits),
                  "n_filings": kinds.get("filing", 0), "n_comparisons": len(own_cmps),
                  "n_bars": len(quarters), "n_bars_own": len(own_q)},
        "history": {"sources": hist["sources"], "own_periods": hist["own_periods"],
                    "n_quarters": len(quarters), "conflicts": hist["conflicts"]},
        "phases": phases(ev),
        "timeline": [{"t": c["t"], "agent": c["agent"], "tool": c["tool"], "kind": c["kind"]} for c in calls],
        "rejected_t": [e["t"] for e in ev if e.get("kind") == "tool_result" and str(e.get("tool", "")).startswith("submit_") and e.get("ok") is False],
        "decisions": (decisions := build_decisions(run, facts, ctx)),
        "n_decisions": len(decisions),
        "quarters": quarters,
        "drop": drop, "latest": latest, "prev": prev,
        "turnover": turnover, "netflow": netflow, "options": options, "top": top,
        "residual_zero": residual_zero,
        "residual_label": "잔차 0" if residual_zero else None,
        "copy_raw": {k: v for k, v in copy.items() if not k.startswith("_")},
    }


# ---------------------------------------------------------------- 기준선

def baseline(path: Path) -> dict | None:
    if not path.exists():
        return None
    b = load_json(path)
    ans = b.get("answer") or ""
    usage = b.get("usage") or [{}]
    cost = sum(u.get("cost_usd_list_price") or 0 for u in usage)
    sec4 = ans.split("## 4.", 1)[1].split("\n## ", 1)[0] if "## 4." in ans else ""
    n_q = len(re.findall(r"^\d+\.\s", sec4, re.M))
    m_turn = re.search(r"연환산 약 ([\d.]+)%", ans)
    m_one = re.search(r"분기 ([\d.]+)%\(연환산", ans)
    return {
        "file": rel(path),
        "n_runs": len(usage),
        "n_quarters": len(b.get("periods") or []),
        "duration_s": b.get("elapsed_s"),
        "duration_label": ko_duration(b["elapsed_s"]) if b.get("elapsed_s") else None,
        "duration_s_label": f"{round(b['elapsed_s'])}초" if b.get("elapsed_s") else None,
        "cost_usd": round(cost, 4), "cost_label": usd(cost, 2),
        "n_questions": n_q or None,
        "turnover_label": f"{m_turn.group(1)}%" if m_turn else None,
        "oneway_label": f"{m_one.group(1)}%" if m_one else None,
    }


# ---------------------------------------------------------------- 코드 사실

def tool_registry(tools_src: str) -> dict:
    """tools.py 의 도구 목록과 역할별 도구. 역할 목록이 계산식이면(예: [*data_names, ...]) 이름만 넣어 계산한다.
    모양이 바뀌어 읽지 못하면 None 으로 둔다(→ 표가 PLACEHOLDER 가 되어 다시 보게 된다)."""
    out: dict = {}
    names = list(dict.fromkeys(re.findall(r'ToolSpec\(\s*"(\w+)"', tools_src)))
    out["tool_names"] = names
    out["n_tools"] = len(names) or None
    out["n_submit_tools"] = sum(1 for n in names if n.startswith("submit_"))
    block = re.search(r"data_tools\s*=\s*\{(.*?)\n {8}\}", tools_src, re.S)
    data_names = re.findall(r'^\s*"(\w+)":\s*ToolSpec\(', block.group(1), re.M) if block else []
    out["data_tools"] = data_names
    out["n_lookup_tools"] = len(data_names) or None
    out["agent_tools"] = [n for n in names if n not in data_names and not n.startswith("submit_")]
    try:
        ns = {"data_names": data_names}
        for const in re.findall(r"^([A-Z_]+)\s*=\s*(\(.*?\)|\[.*?\]|\{.*?\})\s*$", tools_src, re.M):
            try:
                ns[const[0]] = ast.literal_eval(const[1])
            except Exception:
                pass
        m = re.search(r"roles\s*=\s*(\{.*?\n\s*\})\n", tools_src, re.S)
        # 목록 축약식 안의 이름은 전역에서 찾으므로 이름표를 전역으로 넘긴다(내장 함수는 막는다)
        roles = eval(compile(m.group(1), "tools.py:roles", "eval"), {"__builtins__": {}, **ns}) if m else None
        out["tool_roles"] = roles if isinstance(roles, dict) and all(isinstance(v, list) for v in roles.values()) else None
    except Exception:
        out["tool_roles"] = None
    return out


def code_facts() -> dict:
    out: dict = {}

    def read(rel_path):
        try:
            return (ROOT / rel_path).read_text(encoding="utf-8")
        except OSError:
            return ""

    tools_src, agents_src, llm_src, an_src = (read(f"diligent/{n}.py") for n in ("tools", "agents", "llm", "analytics"))
    # 역할 지시문이 Agent Skills(diligent/skills/*/SKILL.md)로 옮겨 갔다. 지시문의 숫자는 거기서도 찾는다
    skill_files = sorted(glob.glob(str(ROOT / "diligent" / "skills" / "*" / "SKILL.md")))
    skills_src = "\n".join(Path(f).read_text(encoding="utf-8") for f in skill_files)
    red_skill = next((Path(f).read_text(encoding="utf-8") for f in skill_files if "red-team" in f), "")
    out["n_skills"] = len(skill_files) or None
    out.update(tool_registry(tools_src))
    fund_src = read("diligent/fund_review.py") or ""
    fund_defined = set(re.findall(r'ToolSpec\(\s*"(\w+)"', fund_src)) - set(out.get("tool_names") or [])
    # 역할에 실제로 준 도구만 센다(FUND_ROLE_TOOLS). 정의만 있고 어느 역할도 부르지 못하는 도구는 세지 않는다.
    role_block = re.search(r"FUND_ROLE_TOOLS\s*=\s*\{(.*?)\n\}", fund_src, re.S)
    fund_given = set(re.findall(r'"(\w+)"', role_block.group(1))) if role_block else set()
    fund_names = (fund_defined & fund_given) if fund_given else fund_defined
    out["fund_tool_names"] = sorted(fund_names)
    out["n_fund_tools"] = len(fund_names)
    out["n_tools_label"] = f"{out.get('n_tools')}종" + (f"(펀드 모드 전용 {len(fund_names)}종 별도)" if fund_names else "")
    turns = re.findall(r"max_turns=(\d+)", agents_src)
    out["max_turns"] = [int(x) for x in turns] or None
    out["max_turns_label"] = " · ".join(turns) if turns else None
    out["max_turns_named"] = (f"분해 {turns[0]}·조사 {turns[1]}·반대 측 {turns[2]}턴" if len(turns) == 3 else None)
    m = re.search(r"max_nudges:\s*int\s*=\s*(\d+)", llm_src)
    out["max_nudges"] = int(m.group(1)) if m else None
    m = re.search(r"brief_attempts\s*<\s*(\d+)", tools_src)
    out["max_brief_rejects"] = int(m.group(1)) - 1 if m else None
    m = re.search(r"전체 (\d+)개 이내", agents_src) or re.search(r"전체 (\d+)개 이내", skills_src)
    out["max_assumptions"] = int(m.group(1)) if m else None
    m = re.search(r'n_quarters",\s*\d+\)\),\s*(\d+)\)', tools_src)  # 숫자로 적힌 상한
    if not m:  # 상수로 뺀 경우: MAX_TREND_QUARTERS = 12
        cap = re.search(r'n_quarters",\s*\d+\)\),\s*([A-Z_]+)\)', tools_src)
        m = cap and re.search(rf"^{cap.group(1)}\s*=\s*(\d+)", tools_src, re.M)
    out["trend_max_quarters"] = int(m.group(1)) if m else None
    m = re.search(r'"aum_drop_pct":\s*(-?[\d.]+)', an_src)
    out["screen_drop_label"] = pct(float(m.group(1)), 0) if m else None
    out["screen_drop"] = float(m.group(1)) if m else None
    checks = re.findall(r"^\s*([①②③④⑤⑥⑦⑧⑨⑩⑪⑫])\s", red_skill or agents_src, re.M)
    out["redteam_checks"] = len(set(checks)) or None
    m = re.search(r'DILIGENT_MODEL",\s*"([\w.-]+)"', llm_src)
    out["default_model"] = m.group(1) if m else None
    # pytest 가 실제로 모으는 시험 수(매개변수별 경우 포함). 모으기에 실패하면 비워 두어 엄격 빌드에서 드러나게 한다
    # (test_ 함수 수로 대신하면 다른 기준의 숫자가 조용히 들어간다).
    n_tests = None
    try:
        proc = subprocess.run([str(ROOT / ".venv" / "bin" / "python"), "-m", "pytest", "--collect-only", "-q"],
                              cwd=ROOT, capture_output=True, text=True, timeout=300)
        m = re.search(r"(\d+) tests? collected", proc.stdout)
        if proc.returncode == 0 and m:
            n_tests = int(m.group(1))
        else:
            print(f"[경고] pytest 수집 실패(종료 코드 {proc.returncode}). 테스트 수를 비워 둔다.", file=sys.stderr)
    except (OSError, subprocess.SubprocessError) as e:
        print(f"[경고] pytest 수집을 못 했다: {e}", file=sys.stderr)
    out["n_tests"] = n_tests
    return out


# ---------------------------------------------------------------- 실행 모으기와 집계

def run_set(sources: list, runs: list[dict], main_id: str | None = None) -> list[dict]:
    """facts.json 의 실행 묶음 정의 → 실행 요약 목록(중복 제거). 항목: {"run": 번호 | "@headline"} | {"case_file": 경로[, "case": 케이스]}
    "@headline" 은 주 실행(주 실행을 바꿔도 facts.json 을 고치지 않게)."""
    by_id = {r["id"]: r for r in runs}
    out, seen = [], set()
    for src in sources or []:
        ids = []
        if src.get("run"):
            ids = [main_id if src["run"] == "@headline" else src["run"]]
        elif src.get("case_file") and (ROOT / src["case_file"]).exists():
            m = (load_json(ROOT / src["case_file"]).get("runs") or {})
            ids = [c.get("run_id") for k, c in m.items() if c.get("status") == "completed" and (not src.get("case") or k == src["case"])]
        for i in ids:
            if i in by_id and i not in seen:
                seen.add(i)
                out.append(by_id[i])
    return out


def time_cost_range(rs: list[dict]) -> dict | None:
    if not rs:
        return None
    import math
    d = sorted(r["duration_s"] for r in rs)
    c = sorted(r["cost_usd"] for r in rs)
    # 아래는 내림, 위는 올림: 범위가 모든 실행(주 실행 포함)을 늘 담게
    dlo = math.floor(d[0] / 60 + 1e-9)
    dhi = round(d[-1] / 60)  # 위 끝은 가까운 분으로. 그래서 가장 긴 실행이 5% 넘게 빠지면 올림
    if dhi * 60 < 0.95 * d[-1]:
        dhi = math.ceil(d[-1] / 60 - 1e-9)
    clo, chi = math.floor(c[0] * 10 + 1e-9) / 10, math.ceil(c[-1] * 10 - 1e-9) / 10
    dl = f"{dlo}~{dhi}분" if dlo != dhi else f"{dlo}분"
    cl = f"{clo:.1f}~{chi:.1f}달러" if clo != chi else f"{clo:.1f}달러"
    return {"n": len(rs), "duration_label": dl, "cost_label": cl, "label": f"운용사 1곳 {dl}, 모델 비용 {cl}(실측 {len(rs)}건)",
            "duration_min": d[0], "duration_max": d[-1], "cost_min": c[0], "cost_max": c[-1], "run_ids": [r["id"] for r in rs]}


def all_runs(main_path: Path, facts: dict, mode: str = "auto", also: list[str] | None = None) -> tuple[list[dict], dict]:
    """실행 기록 모으기. demo_runs/(시연용 고정본)를 먼저 읽는다. 같은 실행 번호는 먼저 읽은 것을 쓴다.
    mode  auto   주 실행이 demo_runs/ 에 있으면 demo_runs/ 만 읽는다(고정본: runs/ 의 새 실행에 숫자가 흔들리지 않게).
                 없으면 demo_runs/ 다음에 runs/ 도 읽는다(작업 중).
          frozen demo_runs/ 만.   live  demo_runs/ 와 runs/ 모두.
    runs/archive/, runs/v2/ 같은 하위 폴더는 읽지 않는다(미리 보기에는 also 로 폴더를 더한다. 고정본에는 쓰지 않는다)."""
    demo_dir = ROOT / "demo_runs"
    demo = sorted(Path(p) for p in glob.glob(str(demo_dir / "*.json")))
    live = sorted(Path(p) for p in glob.glob(str(ROOT / "runs" / "*.json")))
    main_in_demo = main_path.resolve().parent == demo_dir.resolve()
    frozen = mode == "frozen" or (mode == "auto" and main_in_demo)
    seen, out = set(), []
    # 고정본에 함께 두는 폴더(예: runs/eval 반복 실행). 고정본이 아닐 때도 읽는다
    fixed = [Path(p) for d in (facts.get("frozen_extra_dirs") or []) for p in sorted(glob.glob(str((ROOT / d) / "*.json")))]
    extra = [Path(p) for d in (also or []) for p in sorted(glob.glob(str((ROOT / d) / "*.json")))]
    paths = [main_path] + demo + fixed + ([] if frozen else live) + extra
    for p in paths:
        try:
            obj = load_json(p)
        except Exception:
            continue
        if not is_run(obj) or obj["result"].get("status") != "completed":
            continue
        rid = obj["result"].get("run_id")
        if rid in seen:
            continue
        seen.add(rid)
        s = summarize(obj, facts)
        s["_raw"] = obj
        s["_file"] = rel(p)
        out.append(s)
    info = {"mode": "frozen" if frozen else "live", "main_in_demo": main_in_demo,
            "demo_files": len(demo), "live_files": 0 if frozen else len(live),
            "from_demo": sum(1 for r in out if r["_file"].startswith("demo_runs/")),
            "from_live": sum(1 for r in out if r["_file"].startswith("runs/") and r["_file"].count("/") == 1),
            "fixed_dirs": list(facts.get("frozen_extra_dirs") or []),
            "from_fixed": sum(1 for r in out if any(r["_file"].startswith(d.rstrip("/") + "/") for d in facts.get("frozen_extra_dirs") or [])),
            "also": list(also or []), "from_also": len(extra)}
    return out, info


def referenced_run_ids(facts: dict, main_id: str) -> dict[str, list[str]]:
    """facts.json 과 사례 파일이 가리키는 실행 번호(어디서 가리켰는지와 함께)."""
    refs: dict[str, list[str]] = {}

    def add(i, where):
        if i:
            refs.setdefault(i, []).append(where)
    for x in facts.get("range_runs") or []:
        add(x, "facts.range_runs")
    files = set(facts.get("range_case_files") or [])
    files |= {facts.get("managers_case_file"), facts.get("pit_case_file")}
    for src in facts.get("repeat_sources") or []:
        if src.get("run") and src["run"] != "@headline":
            add(src["run"], "facts.repeat_sources")
        if src.get("case_file"):
            files.add(src["case_file"])
    for f in sorted(x for x in files if x):
        if (ROOT / f).exists():
            try:
                for k, c in (load_json(ROOT / f).get("runs") or {}).items():
                    if c.get("status") == "completed":
                        add(c.get("run_id"), f)
            except Exception:
                continue
    refs.pop(main_id, None)
    return refs


METRIC_SHORT = {"option_rows": "옵션", "adv_sma_borrowings": "별도 계좌 차입", "max_position_weight": "단일 종목 비중",
                "n_equity_positions": "종목 수", "adv_disclosures": "징계·분쟁 공시", "turnover_ttm": "회전율",
                "raum_change_pct": "운용자산 감소", "key_person_departures": "핵심 운용역", "held_8q_share": "장기 보유 비중"}


def repeat_summary(facts: dict, rep_runs: list[dict], main: dict) -> dict | None:
    """같은 입력 반복 실행. facts.repeat_file(docs/eval/akre_repeat.json)의 집계가 있으면 그것으로:
    권고 분포, 모든 실행이 잰 지표 가운데 판정이 매번 같았던 것과 갈린 것."""
    f = facts.get("repeat_file")
    rp = None
    if f and (ROOT / f).exists():
        try:
            rp = load_json(ROOT / f).get("repeat")
        except Exception as e:  # noqa: BLE001
            print(f"warn: {f}: {e}", file=sys.stderr)
    if rp:
        n = rp["n"]
        recs = rp.get("recommendations") or {}
        names = facts.get("metric_short") or METRIC_SHORT
        allrun = [m for m in (rp.get("by_metric") or {}).values() if m.get("metric") != "qualitative" and m.get("runs") == n]
        stable = [m for m in allrun if len(m.get("statuses") or {}) == 1]
        varied = [m for m in allrun if len(m.get("statuses") or {}) > 1]
        order = list(STATUS_KO)
        st = lambda d: " · ".join(f"{STATUS_KO.get(k, k)} {v}" for k, v in sorted(d.items(), key=lambda kv: order.index(kv[0]) if kv[0] in order else 9))  # noqa: E731
        rec_order = ["REVIEW", "WATCH", "MAINTAIN"]
        rec_label = " · ".join(f"{(facts.get('recommendation_labels') or {}).get(k, k)} {recs[k]}" for k in rec_order if recs.get(k))
        rec_short = " · ".join(f"{(facts.get('rec_short') or {}).get(k, k)} {recs[k]}" for k in rec_order if recs.get(k))
        loaded = {r["id"] for r in rep_runs}
        ids = [x.get("run_id") for x in load_json(ROOT / f).get("runs") or []]
        missing = [i for i in ids if i and i not in loaded]
        if missing:
            print(f"warn: 반복 실행 {len(missing)}건이 읽은 폴더에 없다: {', '.join(missing)}", file=sys.stderr)
        return {"n": n, "same": len(recs) == 1, "recommendations": recs, "recs_label": rec_label, "recs_short": rec_short,
                "n_metrics_all": len(allrun), "n_stable": len(stable),
                "stable_label": ", ".join(f"{names.get(m['metric'], m['metric'])} {st(m['statuses'])}" for m in stable),
                "varied_label": ", ".join(f"{names.get(m['metric'], m['metric'])}({st(m['statuses'])})" for m in varied),
                "varied_names": "·".join(names.get(m["metric"], m["metric"]) for m in varied),
                "recommendation_label": main["recommendation_label"], "run_ids": ids, "file": f}
    if not rep_runs:
        return None
    recs = [r["recommendation"] for r in rep_runs]
    return {"n": len(rep_runs), "same": len(set(recs)) == 1, "n_same": recs.count(main["recommendation"]),
            "recommendation_label": main["recommendation_label"], "run_ids": [r["id"] for r in rep_runs]}


def fund_cards(runs: list[dict], facts: dict) -> dict:
    """펀드 모드 실행 전부 → {티커 소문자: 카드}. 11쪽 ETF·공모펀드 점검 구역이 쓴다. 숫자는 모두 그 실행 기록에서."""
    out = {}
    for r in runs:
        res = r["_raw"]["result"]
        if (res.get("input") or {}).get("mode") != "fund" or r.get("synthetic"):
            continue
        card = fund_card(r, facts)
        if card.get("ticker"):
            out[card["ticker"].lower()] = card
    return out


def fund_exhibit(runs: list[dict], facts: dict) -> dict | None:
    """펀드 모드 실제 실행(facts.fund_example_run) → 11쪽 도표. 숫자는 모두 그 실행 기록에서."""
    rid = facts.get("fund_example_run")
    r = next((x for x in runs if x["id"] == rid), None) if rid else None
    if r is None:
        if rid:
            print(f"warn: 펀드 모드 실행 {rid} 을 읽은 폴더에서 찾지 못함", file=sys.stderr)
        return None
    return fund_card(r, facts)


def fund_card(r: dict, facts: dict) -> dict:
    res = r["_raw"]["result"]
    inp = res.get("input") or {}
    fund = inp.get("fund") or {}
    src = inp.get("thesis_source") or {}
    statuses = {s["assumption_id"]: s["status"] for s in (res.get("brief") or {}).get("assumption_status") or []}
    counts = {k: sum(1 for v in statuses.values() if v == k) for k in STATUS_KO}
    overall = (res.get("brief") or {}).get("overall") or {}
    pdata = ((res.get("performance") or {}).get("data")) or {}
    t12 = (pdata.get("returns") or {}).get("trailing_12m") or {}
    conc = pdata.get("concentration") or {}
    win = (pdata.get("returns") or {}).get("window") or {}
    bench = pdata.get("benchmark") or {}
    pp = lambda v: pct(v, 1, signed=True).replace("%", "%p") if v is not None else None  # noqa: E731
    pp2 = lambda v: pct(v, 2, signed=True).replace("%", "%p") if v is not None else None  # noqa: E731
    g = res.get("grounding") or {}
    # 구성 변화와 기여 종목(지수 ETF 실행에만 있다): 회사(발행인) 기준 편입·편출 수, 분기 수익률 기여 상위(추정)
    comp = next((e for e in res.get("evidence") or [] if e.get("type") == "composition"), None)
    cd = (comp or {}).get("data") or {}
    short = facts.get("fund_issuer_short") or {}
    top = [{"name": short.get(x.get("name"), x.get("name")), "label": pp2(x.get("contribution_pp"))}
           for x in (cd.get("contributors") or {}).get("top") or []]
    disc = cd.get("disclosure") or {}
    n_asm = len(res.get("assumptions") or [])
    tk = fund.get("ticker")
    return {
        "kind_label": (facts.get("fund_kind_labels") or {}).get(tk),
        "name_short": (facts.get("fund_name_short") or {}).get(tk) or fund.get("name"),
        "holds_label": f"{n_asm}개 중 {counts.get('HOLDS', 0)}개 충족" if n_asm else None,
        "unverifiable_label": f"{counts.get('UNVERIFIABLE', 0)}개는 추가 질의" if counts.get("UNVERIFIABLE") else None,
        "t12_fund2": pct(t12.get("fund_return_pct"), 2, signed=True), "t12_bench2": pct(t12.get("benchmark_return_pct"), 2, signed=True),
        "t12_excess2": pp2(t12.get("excess_return_pct")),
        "bench_ticker": (bench["label"].split("(")[-1].rstrip(")") if bench.get("label") and "(" in bench["label"] else None),
        "same_index": bool(bench.get("same_index")),
        "comp": ({"evidence_id": comp.get("id"), "added": cd.get("added_count"), "removed": cd.get("removed_count"),
                  "period_old": cd.get("period_old"), "period_new": cd.get("period_new"),
                  "period_label": (f"{short_date(cd['period_old'])}→{cd['period_new'][5:7]}" if cd.get("period_old") and cd.get("period_new") else None),
                  "top": top, "top_label": " · ".join(f"{x['name']} {x['label']}" for x in top[:3]) or None,
                  "top2_label": " · ".join(f"{x['name']} {x['label']}" for x in top[:2]) or None,
                  "lag_days": disc.get("lag_days_new"), "filed": disc.get("filing_date_new")} if comp else None),
        "n_checked": g.get("numbers_checked"),
        "run_id": r["id"], "fund": fund.get("label") or r["manager"], "fund_name": fund.get("name"), "ticker": fund.get("ticker"),
        "promise_form": src.get("form"), "promise_filed": src.get("filing_date"),
        "n_promises": len(res.get("assumptions") or []),
        "n_held": counts.get("HOLDS", 0), "n_unverifiable": counts.get("UNVERIFIABLE", 0),
        "n_weakened": counts.get("WEAKENED", 0), "n_broken": counts.get("BROKEN", 0),
        "promises": [{"id": a["id"], "label": a.get("label"), "status": statuses.get(a["id"])} for a in res.get("assumptions") or []],
        "recommendation": r["recommendation"], "recommendation_label": r["recommendation_label"],
        "headline": overall.get("headline"),
        "t12_start": t12.get("start_month"), "t12_end": t12.get("end_month"), "t12_months": t12.get("months"),
        "t12_fund": pct(t12.get("fund_return_pct"), 1, signed=True), "t12_bench": pct(t12.get("benchmark_return_pct"), 1, signed=True),
        "t12_excess": pp(t12.get("excess_return_pct")), "t12_beat": t12.get("months_beat"), "t12_compared": t12.get("months_compared"),
        "bench_short": (facts.get("benchmark_short") or "벤치마크") + (f"({bench['label'].split('(')[-1]}" if bench.get("label") and "(" in bench["label"] else ""),
        "bench_index": bench.get("matched_index"),
        "q_old": pdata.get("period_old"), "q_new": pdata.get("period_new"),
        "top_n": conc.get("top_n"), "top_pp": pp(conc.get("top_contribution_pp")), "rest_pp": pp(conc.get("rest_contribution_pp")),
        "q_label": (f"{short_date(pdata['period_old'])}→{pdata['period_new'][5:7]}" if pdata.get("period_old") and pdata.get("period_new") else None),
        "window_fund": pct(win.get("fund_return_pct"), 1, signed=True),
        "attribution_available": bool((pdata.get("attribution") or {}).get("available")),
        "grounding_label": f"{g.get('numbers_checked', 0) - g.get('numbers_unmatched', 0)}/{g.get('numbers_checked', 0)}" if g else None,
        "grounding_text": (grounding_words(g, res.get("evidence") or []).get("text")) if g else None,
        "duration_label": r["duration_label"], "cost_label": f"{r['cost_usd']:.2f}달러" if r.get("cost_usd") is not None else None,
        "basis": (pdata.get("returns") or {}).get("basis"),
    }


def mark_concurrent(rows: list[dict]) -> list[dict]:
    """같은 시각(분)에 시작한 실행 표시(7쪽 도표 3: '동시 시작')."""
    whens = [r.get("when") for r in rows if not r.get("main")]
    for r in rows:
        r["concurrent"] = (not r.get("main")) and whens.count(r.get("when")) > 1
    return rows


def followup_stats(runs: list[dict]) -> dict:
    """반대 측이 조사 에이전트에게 되돌린 것(추가 조사 요청, 되살림)과 그 뒤에 실제로 일어난 일.
    다시 조회: 반대 측 판정 제출 뒤 조사 에이전트의 조회 수. 추가 질의로: 추가 조사 요청 신호에 운용사 질의가 붙은 수.
    판정 변경: 조사 단계 판정과 최종 브리프의 방향이 다른 수."""
    nm = re_ = relook = to_q = changed = 0
    for r in runs:
        res = r["_raw"]["result"]
        brief = res.get("brief") or {}
        calls = tool_calls(r["_raw"]["events"])
        tv = next((c["t"] for c in calls if c["tool"] == "submit_verdicts"), None)
        if tv is not None:
            relook += sum(1 for c in calls if c["agent"] == "I" and c["kind"] == "lookup" and c["t"] > tv)
        first = {j.get("signal_id"): j.get("label") for j in (res.get("assessment") or {}).get("judgments", [])}
        final = {x.get("signal_id"): x.get("direction") for x in brief.get("top_signals") or []}
        for v in (res.get("verdicts") or {}).get("verdicts", []):
            if v["verdict"] == "REINSTATE":
                re_ += 1
            elif v["verdict"] == "NEEDS_MORE":
                nm += 1
                sid = v["signal_id"]
                to_q += 1 if any(q.get("signal_id") == sid for q in brief.get("ddq_questions") or []) else 0
                changed += 1 if final.get(sid) and first.get(sid) and final[sid] != first[sid] else 0
    # 요청을 받은 뒤 다시 조회할지, 운용사 질의로 넘길지는 조사 에이전트가 고른다
    if nm and to_q == nm and relook == 0:
        tail = "모두 운용사 질의로"
    else:
        tail = f"중 운용사 질의 {to_q}회, 다시 조회 {relook}회"
    return {"needs_more": nm, "reinstate": re_, "relookups": relook, "to_question": to_q, "changed": changed, "n_runs": len(runs),
            "label": f"실행 {len(runs)}건: 요청 {nm}회 {tail} · 되살림 {re_}회"}


def aggregate(runs: list[dict], main_id: str, facts: dict) -> dict:
    real = [r for r in runs if not r["synthetic"]]
    syn = [r for r in runs if r["synthetic"]]
    v = {k: sum(r["verdicts"][k] for r in runs) for k in list(VERDICT_KO) + ["total"]}

    def rng(vals, fmt):
        vals = sorted(vals)
        if not vals:
            return None
        lo, hi = fmt(vals[0]), fmt(vals[-1])
        return lo if lo == hi else f"{lo.rstrip('달러')}~{hi}"

    main = next(r for r in runs if r["id"] == main_id)

    # ---- 같은 입력의 반복 실행
    same = [r for r in real if r["manager"] == main["manager"] and r["as_of"] == main["as_of"] and r["thesis"] == main["thesis"]]
    repro = None
    if len(same) >= 2:
        quant = lambda r: tuple(sorted(m[0] for m in r["metrics"] if m[0] != "qualitative"))
        flow = sorted({m[2] for r in same for m in r["metrics"] if m[0] == "net_flow_ratio" and m[2] is not None})
        repro = {
            "n": len(same),
            "same_recommendation": len({r["recommendation"] for r in same}) == 1,
            "recommendation_label": main["recommendation_label"],
            "same_quant_metrics": len({quant(r) for r in same}) == 1,
            "n_quant_metrics": len(quant(main)),
            "flow_thresholds_label": " · ".join(pct(x, 0) for x in flow),
            "flow_threshold_varies": len(flow) > 1,
            "n_assumptions_label": " · ".join(str(n) for n in sorted({r["n_assumptions"] for r in same})),
        }
        repro["stable"] = repro["same_recommendation"] and repro["same_quant_metrics"]

    # ---- 실행별 도구 호출 경로(7쪽): 주 실행, 경로가 다른 실데이터 실행 둘, 반려가 있었던 가상 데이터 실행 하나
    def sig(r):
        return tuple((c["agent"], c["tool"]) for c in r["calls"])
    picked = [main]
    same_input = [r for r in run_set(facts.get("repeat_sources") or [], runs, main_id) if r["id"] != main_id]
    for r in sorted(same_input, key=lambda r: r["id"]):  # 같은 입력(반복 실행)에서 경로가 다른 것 둘
        if len(picked) >= 3:
            break
        if all(sig(r) != sig(p) for p in picked):
            picked.append(r)
    for r in sorted([r for r in real if r["id"] != main_id and r not in same_input], key=lambda r: (-len({c["tool"] for c in r["calls"] if c["agent"] == "R"}), r["id"])):
        if len(picked) >= 3:
            break
        if all(sig(r) != sig(p) for p in picked):
            picked.append(r)
    for r in sorted(syn, key=lambda r: (-(r["brief_submits"] > 1), -int(r["id"].replace("-", "")[:14]))):
        if len(picked) < 4:
            picked.append(r)

    def path_row(r):
        rid = r["id"] or ""
        k = next((i + 1 for i, x in enumerate(sorted(same_input, key=lambda x: x["id"])) if x["id"] == rid), None)
        return {"id": rid, "label": r["manager_short"] + (f" · 반복 {k}" if k and rid != main_id else ""), "main": rid == main_id,
                "synthetic": r["synthetic"], "same_input": bool(k) and rid != main_id,
                "when": f"{rid[4:6]}-{rid[6:8]} {rid[9:11]}:{rid[11:13]}",  # 11/11 처럼 분수로 읽히지 않게
                "calls": r["calls"], "inv_lookups": r["inv_lookups"], "rt_lookups": r["rt_lookups"],
                "brief_submits": r["brief_submits"], "duration_label": r["duration_label"]}

    rej = [k for r in runs for k in r["rejections"]]
    fund_runs = [r for r in real if (r["_raw"]["result"].get("input") or {}).get("mode") == "fund"]
    # 펀드 모드의 '구성 변화와 기여 종목'(회사 기준: 같은 회사의 주식 종류를 합친 수)
    fund_comp = []
    for r in fund_runs:
        comp = next((e for e in r["_raw"]["result"].get("evidence") or [] if e.get("type") == "composition"), None)
        if comp:
            d = comp.get("data") or {}
            tk = ((r["_raw"]["result"].get("input") or {}).get("fund") or {}).get("ticker") or r["manager"]
            fund_comp.append({"ticker": tk, "run_id": r["id"], "evidence_id": comp.get("id"), "period_old": d.get("period_old"),
                              "period_new": d.get("period_new"), "added": d.get("added_count"), "removed": d.get("removed_count")})
    pref = {k: i for i, k in enumerate(facts.get("fund_comp_order") or ["VOO", "QQQ"])}
    fund_comp.sort(key=lambda x: (pref.get(x["ticker"], 99), x["ticker"]))
    if facts.get("range_mode") == "all_real":
        # 읽은 실데이터 실행 전부(고정본에는 현재 코드 실행만 있다). 펀드 모드 실행은 '운용사 1곳' 범위에서 뺀다
        rng_runs = [r for r in real if (r["_raw"]["result"].get("input") or {}).get("mode") != "fund"]
    else:
        rng_runs = run_set([{"run": main_id}] + [{"run": x} for x in facts.get("range_runs") or []]
                           + [{"case_file": f} for f in facts.get("range_case_files") or []], runs)
    trange = time_cost_range(rng_runs)
    if trange:
        trange["mode_label"] = f"운용사 모드 {trange['n']}건"
    rep_runs = run_set(facts.get("repeat_sources") or [], runs, main_id)
    repeat = repeat_summary(facts, rep_runs, main)
    scale = None
    scale_n = facts.get("scale_example_n")
    kic = facts.get("kic") or {}
    if str(kic.get("n_foreign", "")).isdigit() and str(kic.get("n_domestic", "")).isdigit():
        scale_n = int(kic["n_foreign"]) + int(kic["n_domestic"])  # 위탁운용사 전체(해외 + 국내)
    base_runs = rng_runs or real
    if base_runs and scale_n:
        costs = sorted(r["cost_usd"] for r in base_runs)
        durs = sorted(r["duration_s"] for r in base_runs)
        lo, hi = costs[0] * scale_n, costs[-1] * scale_n
        scale = {"n": scale_n, "label": facts.get("scale_example_label"),
                 "cost_label": f"약 {lo:.0f}달러" if f"{lo:.0f}" == f"{hi:.0f}" else f"약 {lo:.0f}~{hi:.0f}달러",
                 "hours_label": (f"약 {durs[0] * scale_n / 3600:.1f}시간" if len(durs) == 1 else
                                 f"약 {durs[0] * scale_n / 3600:.1f}~{durs[-1] * scale_n / 3600:.1f}시간")}
    first_try = [r for r in real if r["brief_submits"] == 1 and not r["rejections"]]
    return {
        "n": len(runs), "n_real": len(real), "n_synthetic": len(syn),
        "n_fund": len(fund_runs), "fund_labels": " · ".join(sorted({((r["_raw"]["result"].get("input") or {}).get("fund") or {}).get("ticker") or r["manager"] for r in fund_runs})),
        "fund_comp": fund_comp, "fund_comp_label": ", ".join(f"{x['ticker']} 편입 {x['added']}·편출 {x['removed']}" for x in fund_comp[:2]) or None,
        "n_manager_mode": len(real) - len(fund_runs),
        "n_label": (f"{len(runs)}건(실데이터 {len(real)} · 개발용 가상 데이터 {len(syn)})" if syn else f"{len(runs)}건(모두 SEC 실데이터)"),
        "gates": {"rejections": len(rej), "grounding": rej.count("grounding"), "structure": rej.count("structure"),
                  "grounding_real": sum(r["rejections"].count("grounding") for r in real),
                  "grounding_synthetic": sum(r["rejections"].count("grounding") for r in syn),
                  "all_grounding_synthetic": sum(r["rejections"].count("grounding") for r in real) == 0 and "grounding" in rej,
                  "runs_with_rejection": sum(1 for r in runs if r["rejections"])},
        "scale": scale,
        "range": trange,
        "repeat": repeat,
        "n_managers_real": len({r["manager"] for r in real}),
        "n_pit": sum(1 for r in real if r["as_of"]),
        "verdicts": v,
        "n_review": sum(1 for r in runs if r["recommendation"] == "REVIEW"),
        "cost_real_label": rng([r["cost_usd"] for r in real], lambda x: usd(x, 1)),
        "duration_real_label": rng([r["duration_s"] for r in real], ko_duration),
        "duration_max_label": ko_duration(max(r["duration_s"] for r in runs)),
        "repro": repro,
        "real_first_try": {"n": len(first_try), "of": len(real)},
        "paths": mark_concurrent([path_row(r) for r in picked]),
        "paths_has_D_lookup": any(c["agent"] == "D" and c["kind"] == "lookup" for r in picked for c in r["calls"]),
        "followup": followup_stats(runs),
    }


# ---------------------------------------------------------------- 도표 자료(exhibits)

def build_pit(runs: list[dict], main: dict, facts: dict | None = None) -> dict | None:
    cand = case_runs((facts or {}).get("pit_case_file"), runs) or \
        [r for r in runs if not r["synthetic"] and r["as_of"] and r["manager"] == main["manager"]]
    cand = [r for r in cand if r["as_of"]]
    by_asof: dict[str, dict] = {}
    for r in sorted(cand, key=lambda r: r["id"]):
        by_asof[r["as_of"]] = r
    cols = [by_asof[k] for k in sorted(by_asof)]
    if len(cols) < 2:
        return None
    main_asm = main["_raw"]["result"]["assumptions"]

    def match(run, a):
        """같은 가정인지: 정량 가정은 지표가 같을 때, 정성 가정은 짧은 이름이 같을 때만. 아니면 비교하지 않는다."""
        asm = run["_raw"]["result"]["assumptions"]
        if a.get("metric") != "qualitative":
            return next((x for x in asm if x.get("metric") == a.get("metric")), None)
        return next((x for x in asm if x.get("metric") == "qualitative" and x.get("label") and x.get("label") == a.get("label")), None)

    rows = []
    for a in main_asm:
        cells = []
        for r in cols:
            res = r["_raw"]["result"]
            x = match(r, a)
            st = {s["assumption_id"]: s["status"] for s in res["brief"]["assumption_status"]}
            chk = {c["assumption_id"]: c for c in res.get("checks") or []}
            if x is None:
                cells.append({"status": None, "value": None})
            else:
                cells.append({"status": st.get(x["id"]), "value": (chk.get(x["id"]) or {}).get("value_text")})
        rows.append({"id": a["id"], "cells": cells, "matched": any(c["status"] for c in cells)})
    sources = {((r["_raw"]["result"].get("assumptions_source") or {}).get("from_run")) for r in cols}
    src_run = next(iter(sources)) if len(sources) == 1 else None
    n_matched = sum(1 for r in rows if r["matched"])
    if n_matched < len(rows):
        print(f"warn: 기준 시점 실행의 가정이 주 실행과 {len(rows) - n_matched}개 다르다"
              + (f"(확정 가정 출처: 실행 {src_run}). 주 실행을 그 실행으로 바꾸면 4쪽 표가 맞는다" if src_run else ""), file=sys.stderr)
    return {
        "assumption_source_run": src_run, "n_matched": n_matched, "n_rows": len(rows),
        "manager": main["manager"],
        "columns": [{"as_of": r["as_of"], "label": short_date(r["as_of"]), "period": r["period_new"],
                     "recommendation": r["recommendation"], "recommendation_label": r["recommendation_label"]} for r in cols],
        "rows": rows,
    }


def case_runs(rel_path: str | None, runs: list[dict]) -> list[dict] | None:
    """docs/eval/<name>.runs.json(케이스 → 실행 번호) 이 있으면 그 순서대로 실행 요약을 돌려준다."""
    if not rel_path or not (ROOT / rel_path).exists():
        return None
    try:
        m = load_json(ROOT / rel_path).get("runs") or {}
    except Exception:
        return None
    by_id = {r["id"]: r for r in runs}
    # 순서: 케이스 정의 파일(docs/eval/cases/<name>.json)의 순서. 없으면 runs.json 의 순서
    order = []
    case_def = ROOT / "docs" / "eval" / "cases" / Path(rel_path).name.replace(".runs.json", ".json")
    if case_def.exists():
        try:
            order = [c.get("id") for c in load_json(case_def).get("cases") or []]
        except Exception:
            order = []
    keys = sorted(m, key=lambda k: order.index(k) if k in order else len(order))
    out = [by_id[m[k]["run_id"]] for k in keys if m[k].get("status") == "completed" and m[k].get("run_id") in by_id]
    return out or None


def latest_equity_eok(run: dict) -> str | None:
    res = run["_raw"]["result"]
    pn = (res.get("focus") or {}).get("period_new")
    c = comparisons(res.get("evidence") or []).get(pn)
    v = ((c or {}).get("equity_value_usd") or {}).get("new") if c else None
    return f"{v / 1e8:,.1f}" if v else None


def build_managers(runs: list[dict], main: dict, facts: dict) -> dict | None:
    picked = case_runs(facts.get("managers_case_file"), runs)
    source = "batch" if picked else "latest"
    if not picked:
        latest: dict[str, dict] = {}
        for r in sorted([r for r in runs if not r["synthetic"] and not r["as_of"]], key=lambda r: r["id"]):
            latest[r["manager"]] = r
        latest[main["manager"]] = main
        if len(latest) < 3:
            return None
        picked = sorted(latest.values(), key=lambda r: (r["id"] != main["id"], r["recommendation"] == "MAINTAIN", r["manager"]))
    style = facts.get("manager_style") or {}
    rows = []
    for r in picked[:6]:
        short_v = {"UPHOLD": "유지", "DOWNGRADE": "하향", "DISMISS": "기각", "NEEDS_MORE": "추가 조사", "REINSTATE": "되살림"}  # 열 이름이 '반대 측 판정
        rows.append({"manager": r["manager"], "manager_short": r["manager_short"], "style": style.get(r["manager"]),
                     "size_eok": latest_equity_eok(r),
                     "verdicts_short": " · ".join(f"{short_v[k]} {r['verdicts'][k]}" for k in short_v if r["verdicts"].get(k)) or "—",
                     "recommendation": r["recommendation"], "recommendation_label": r["recommendation_label"],
                     "rec_table_label": (facts.get("rec_table") or {}).get(r["recommendation"], r["recommendation_label"]),
                     "strip": r["strip"], "status": r["status"],
                     "lookups": f"{r['inv_lookups']} + {r['rt_lookups']}",
                     "verdicts": r["verdicts"], "verdicts_label": r["verdicts_label"] or "—",
                     "duration_label": r["duration_label"], "cost_label": r["cost_label"],
                     "control": r["recommendation"] == "MAINTAIN", "run_id": r["id"]})
    return {"rows": rows, "n": len(rows), "source": source,
            "includes_headline": any(r["id"] == main["id"] for r in picked[:6])}


def _first(d: dict, *keys):
    for k in keys:
        if isinstance(d, dict) and d.get(k) is not None:
            return d[k]
    return None


def normalize_performance(d: dict) -> dict | None:
    """성과 분석 결과를 기획서용 모양으로. 필드 이름이 조금 달라도 읽는다. 핵심 값이 없으면 None."""
    if not isinstance(d, dict):
        return None
    cov = _first(d, "covered_return", "holdings_return", "return_estimate", "covered_price_return")
    if cov is None:
        return None
    share = _first(d, "covered_share", "coverage", "covered_weight", "covered_share_of_book")
    bench = d.get("benchmark") if isinstance(d.get("benchmark"), dict) else {}
    b_ret = _first(bench, "return", "total_return", "monthly_return") if bench else _first(d, "benchmark_return")

    def items(*keys):
        out = []
        for row in _first(d, *keys) or []:
            c = _first(row, "contribution", "contribution_pp", "contrib")
            if c is None:
                continue
            out.append({"name": row.get("name") or row.get("issuer") or row.get("sector") or "?", "contribution": c,
                        "label": pct(c, 1, signed=True).replace("%", "%p")})
        return out
    sectors = []
    for row in _first(d, "sectors", "sector_contribution") or []:
        c = _first(row, "contribution", "contribution_pp")
        sectors.append({"name": row.get("name") or row.get("sector"), "contribution": c,
                        "label": pct(c, 1, signed=True).replace("%", "%p") if c is not None else None,
                        "weight_change_label": pct(_first(row, "weight_change", "drift"), 1, signed=True).replace("%", "%p")
                        if _first(row, "weight_change", "drift") is not None else None})
    return {
        "period_old": d.get("period_old"), "period_new": d.get("period_new"),
        "covered_return": cov, "covered_return_label": pct(cov, 1, signed=True),
        "covered_share": share, "covered_share_label": pct(share, 0) if share is not None else None,
        "benchmark": {"name": bench.get("name") or bench.get("fund") or d.get("benchmark_name"),
                      "return": b_ret, "return_label": pct(b_ret, 1, signed=True) if b_ret is not None else None,
                      "source": bench.get("source") or "N-PORT"},
        "contributors": items("contributors", "top_contributors")[:3],
        "detractors": items("detractors", "top_detractors")[:3],
        "sectors": sectors[:3],
    }


_ISSUER_SUFFIX = re.compile(r"(?:,?\s+(?:INC\.?|INCORPORATED|CORP\.?|CORPORATION|CO\.?|COMPANY|LTD\.?|PLC|N\.?V\.?|S\.?A\.?|"
                            r"L\s?P|DEL|NEW|HOLDINGS?|GROUP|CL\s+[A-C]|ORD|& CO))+\.?$", re.I)


def issuer_short(name: str | None, facts: dict) -> str:
    """13F 발행인 이름 → 짧은 이름. facts.issuer_names 가 우선, 없으면 흔한 꼬리(INC, CORP …)를 떼고 첫 글자만 대문자."""
    if not name:
        return "?"
    names = facts.get("issuer_names") or {}
    if name in names:
        return names[name]
    base = _ISSUER_SUFFIX.sub("", name.strip()).strip(" ,.")
    return base.title() if base.isupper() else base


def normalize_perf_exhibit(x: dict, facts: dict, focus_name: str | None) -> dict | None:
    """scripts/deck/compute_performance.py 결과(여러 운용사, 같은 구간) → 9쪽 도표 4 모양. 숫자는 모두 그 파일에서."""
    mgrs = [m for m in x.get("managers") or [] if (m.get("window") or {}).get("cumulative_return") is not None]
    if not mgrs:
        return None
    w0 = mgrs[0]["window"]
    b = x.get("benchmark") or {}
    b_ret = w0.get("cumulative_benchmark_return")
    short = facts.get("benchmark_short") or b.get("label") or "벤치마크"
    if b.get("ticker") and "(" not in short:
        short = f"{short}({b['ticker']})"
    pp = lambda v: pct(v, 1, signed=True).replace("%", "%p")  # noqa: E731
    rows = []
    for m in mgrs:
        w = m["window"]
        rows.append({"short": m["short"], "name": m["name"], "ret": w["cumulative_return"],
                     "label": pct(w["cumulative_return"], 1, signed=True),
                     "excess": w.get("cumulative_excess_return"),
                     "excess_label": pp(w["cumulative_excess_return"]) if w.get("cumulative_excess_return") is not None else None,
                     "above": w.get("quarters_above_benchmark"), "with_b": w.get("quarters_with_benchmark"),
                     "cov": w.get("covered_weight_min"), "cov_label": pct(w.get("covered_weight_min"), 1),
                     "unmapped": m.get("unclassified_weight_max"), "unmapped_label": pct(m.get("unclassified_weight_max") or 0, 1),
                     "hot": bool(focus_name) and m["name"] == focus_name})
    focus = next((m for m in mgrs if focus_name and m["name"] == focus_name), mgrs[0])
    fw = focus["window"]
    movers = lambda xs: [{"name": issuer_short(t.get("issuer"), facts), "contribution": t["contribution"],  # noqa: E731
                          "label": pp(t["contribution"])} for t in xs or []]
    cov = [r["cov"] for r in rows if r["cov"] is not None]
    unm = [r["unmapped"] for r in rows if r["unmapped"] is not None]
    return {
        "kind": "comparison",
        "n": len(rows), "window_quarters": fw["n_quarters"],
        "window_label": f"{fw['period_start']} → {fw['period_end']}, {fw['n_quarters']}개 분기",
        "benchmark": {"short": short, "label": b.get("label"), "return": b_ret,
                      "return_label": pct(b_ret, 1, signed=True) if b_ret is not None else None,
                      "basis": b.get("basis"), "series_id": b.get("series_id")},
        "rows": rows,
        "focus": {"short": focus["short"], "name": focus["name"], "label": pct(fw["cumulative_return"], 1, signed=True),
                  "excess_label": pp(fw["cumulative_excess_return"]) if fw.get("cumulative_excess_return") is not None else None,
                  "above": fw.get("quarters_above_benchmark"), "with_b": fw.get("quarters_with_benchmark"),
                  "detractors": movers(fw.get("top_detractors"))[:3], "contributors": movers(fw.get("top_contributors"))[:3],
                  "cov_label": pct(fw.get("covered_weight_min"), 1),
                  "unmapped_label": pct(focus.get("unclassified_weight_max") or 0, 1),
                  "splits": [{"issuer": issuer_short(s.get("issuer"), facts), "ratio": s.get("ratio"), "period": s.get("period")}
                             for s in focus.get("split_adjusted") or []]},
        "cov_range_label": f"{pct(min(cov), 0)}~{pct(max(cov), 0)}" if cov else None,
        "unmapped_max_label": pct(max(unm), 0) if unm else None,
        "computed_at": x.get("computed_at"), "computed_by": x.get("computed_by"), "code": x.get("code"),
        "data_mode": x.get("data_mode"),
    }


def performance_from_run(main_raw: dict) -> dict | None:
    for e in (main_raw["result"].get("evidence") or []):
        t = str(e.get("type") or "") + " " + str(e.get("title") or "")
        d = e.get("data") or {}
        if any(k in t for k in ("perf", "attribution", "수익률")) or "covered_return" in d:
            got = normalize_performance(d)
            if got:
                got["evidence_id"] = e.get("id")
                return got
    return None


def fund_example(runs: list[dict], facts: dict) -> dict | None:
    for r in sorted(runs, key=lambda r: r["id"], reverse=True):
        inp = r["_raw"]["result"].get("input") or {}
        if inp.get("mode") == "fund" or inp.get("fund") or r["_raw"]["result"].get("mode") == "fund":
            return {"fund": inp.get("fund") or r["manager"], "objective_source": inp.get("objective_source") or "투자설명서",
                    "recommendation_label": r["recommendation_label"], "n_assumptions": r["n_assumptions"],
                    "duration_label": r["duration_label"], "run_id": r["id"], "synthetic": r["synthetic"]}
    return None


def _num_or_none(text) -> int | None:
    if text is None:
        return None
    try:
        return int(round(float(str(text).replace(",", "").strip())))
    except ValueError:
        return None


def adv_exhibit(main: dict) -> dict | None:
    """Form ADV 규제 기준 운용자산(Item 5.F) 추이. 주 실행의 근거 → diligent/adv.py 가 남긴 파일 순으로 찾는다."""
    res = main["result"]
    crd = (res.get("focus") or {}).get("crd")
    snaps, source_kind, latest_part = [], None, None

    # 1. 실행 기록 안의 ADV 근거(제출분 목록이 있는 형태만)
    for e in res.get("evidence") or []:
        d = e.get("data") or {}
        for key in ("history", "snapshots", "filings"):
            hist = d.get(key)
            if isinstance(hist, list) and hist and isinstance(hist[0], dict) and "raum_total_usd" in hist[0]:
                for h in hist:
                    snaps.append({"adv_filing_date": h.get("adv_filing_date") or h.get("filing_date"),
                                  "raum": h.get("raum_total_usd"), "accounts": h.get("accounts_total"),
                                  "employees": h.get("employees")})
                source_kind = "run"
    # 2. 파일(읽기 전용)
    if not snaps and crd:
        dbs = sorted(glob.glob(str(ROOT / "data" / "cache" / "adv_reports_v*.sqlite")),
                     key=lambda p: int(re.search(r"_v(\d+)", p).group(1)))
        if dbs:
            try:
                con = sqlite3.connect(f"file:{dbs[-1]}?mode=ro", uri=True)
                files = {r[0]: r for r in con.execute("SELECT id, file_date, columns FROM files WHERE usable = 1")}
                for fid, blob in con.execute("SELECT file, data FROM firms WHERE crd = ?", (crd,)):
                    if fid not in files:
                        continue
                    cols = json.loads(files[fid][2])
                    vals = json.loads(zlib.decompress(blob))
                    d = {k: v for k, v in zip(cols, vals) if v}
                    snaps.append({"file_date": files[fid][1], "adv_filing_date": d.get("Latest ADV Filing Date"),
                                  "raum": _num_or_none(d.get("5F(2)(c)")), "accounts": _num_or_none(d.get("5F(2)(f)")),
                                  "employees": _num_or_none(d.get("5A"))})
                con.close()
                source_kind = "files"
            except Exception as e:  # 색인 형식이 바뀌면 건너뛴다(자리 표시로 남음)
                print(f"warn: Form ADV 색인을 읽지 못함: {e}", file=sys.stderr)
                snaps = []
        parts = sorted(glob.glob(str(ROOT / "data" / "cache" / "adv_part1" / str(crd) / "*.json")))
        if parts:
            try:
                latest_part = load_json(Path(parts[-1])).get("part")
            except Exception:
                latest_part = None
    snaps = [s for s in snaps if s.get("raum") and s.get("adv_filing_date")]
    if not snaps:
        return None
    # 제출분별로 하나(처음 보인 값), 같은 값이 이어지면(전체 항목 재제출 등) 처음 것만
    by_filing: dict[str, dict] = {}
    for s in sorted(snaps, key=lambda s: (s["adv_filing_date"], s.get("file_date") or "")):
        by_filing.setdefault(s["adv_filing_date"], s)
    filings = []
    for f, s in sorted(by_filing.items()):
        if filings and filings[-1]["raum_usd"] == s["raum"]:
            filings[-1]["repeated_by"] = f
            continue
        filings.append({"filing_date": f, "year": f[:4], "label": f"'{f[2:4]}", "raum_usd": s["raum"],
                        "raum_eok": eok(s["raum"]), "raum_eok_num": round(s["raum"] / 1e8, 1),
                        "accounts": s.get("accounts"), "employees": s.get("employees")})
    latest_year = int(filings[-1]["year"])
    filings = [f for f in filings if int(f["year"]) >= latest_year - 3]
    last = filings[-1]
    prev = filings[-2] if len(filings) > 1 else None
    peak = max(filings[:-1], key=lambda f: f["raum_usd"]) if len(filings) > 1 else None
    latest_date = (latest_part or {}).get("filing_date") or last.get("repeated_by") or last["filing_date"]
    out = {
        "source_kind": source_kind, "crd": crd, "filings": filings,
        "latest_filing_date": latest_date,
        "latest_raum_eok": last["raum_eok"],
        "prev": prev, "peak": peak,
        "change_prev_label": pct(last["raum_usd"] / prev["raum_usd"] - 1) if prev else None,
        "change_peak_label": pct(last["raum_usd"] / peak["raum_usd"] - 1) if peak else None,
        "accounts_label": f"{prev['accounts']} → {last['accounts']}" if prev and prev.get("accounts") and last.get("accounts") else None,
        "employees": (latest_part or {}).get("employees") or last.get("employees"),
        "employees_investment": (latest_part or {}).get("employees_investment"),
    }
    return out


def baseline_file(rel_path: str | None) -> dict | None:
    """단일 LLM 호출 기준선 파일에서 기획서에 쓰는 값만 뽑는다. 못 뽑은 값은 None(→ PLACEHOLDER)."""
    if not rel_path or not (ROOT / rel_path).exists():
        return None
    b = load_json(ROOT / rel_path)
    ans = b.get("answer") or ""
    status = {}
    for line in ans.splitlines():
        m = re.match(r"^\|\s*\(?(\d)\)?\s*\|[^|]*\|\s*\*\*([^*]+)\*\*", line)
        if m and m.group(1) not in status:
            status[m.group(1)] = re.sub(r"\s+\(", "(", m.group(2).strip())
    sec = re.split(r"\n## [^\n]*추가 질의[^\n]*\n", ans, maxsplit=1)
    n_q = len(re.findall(r"^\d+\.\s", sec[1].split("\n## ", 1)[0], re.M)) if len(sec) > 1 else None
    find = lambda pat: (re.search(pat, ans) or [None, None])[1]
    nv = b.get("numbers_vs_data") or {}
    usage = b.get("usage") or [{}]
    cost = b.get("cost_usd") if b.get("cost_usd") is not None else sum(u.get("cost_usd_list_price") or 0 for u in usage)
    return {
        "file": rel_path, "mode": b.get("mode"), "n_periods": len(b.get("periods") or []),
        "from_run": b.get("from_run"), "n_evidence_used": len(b.get("evidence_used") or []),
        "cost_label": usd(cost, 2), "duration_label": ko_duration(b["elapsed_s"]) if b.get("elapsed_s") else None,
        "recommendation": (find(r"권고:\s*\**\s*([가-힣 ]+?)\s*\**\s*(?:\n|$)") or "").strip() or None,
        "status": status, "n_questions": n_q or None,
        "q_turnover": find(r"회전율은 분기 약 ([\d.]+)%"),
        "f13_change": find(r"([\d.]+)% 줄었"),
        "turnover_ttm": find(r"최근 4개 분기 회전율(?: 추정치)?[^\d\n]{0,8}([\d.]+)%"),
        "raum_change": find(r"운용자산[^\n|]{0,40}?[−-]([\d.]+)%"),
        # 옛 검사기 수치(실행의 근거 저장소 전체와 ±1.5% 대조). '붙여 준 자료에 없는 숫자'가 아니므로 기획서에 쓰지 않는다
        # (docs/eval/README_baseline_audit.md). 기획서는 baseline_audit() 의 다시 계산한 결과를 쓴다
        "numbers_checked": nv.get("numbers_checked"), "legacy_storewide_unmatched": nv.get("numbers_unmatched"),
    }


def baseline_audit(rel_path: str | None, main_manager: str | None) -> dict | None:
    """단일 호출 (나) 숫자 감사(docs/eval/baseline_audit.json): 붙여 준 자료로 다시 계산한 결과.
    틀린 숫자 = 집계 안 incorrect + 집계 밖 incorrect_outside_count. 권고 일치 = 기준선 권고와 DiliGent 권고가 같은지."""
    if not rel_path or not (ROOT / rel_path).exists():
        return None
    d = load_json(ROOT / rel_path)
    rows = d.get("summary_table") or []
    if not rows:
        return None
    per = [{"manager": r["manager"], "numbers": r.get("numbers_total"),
            "errors": (r.get("incorrect") or 0) + (r.get("incorrect_outside_count") or 0), "match": bool(r.get("match"))} for r in rows]
    n, n_match = len(per), sum(1 for x in per if x["match"])
    errs = [x for x in per if x["errors"]]
    main = next((x for x in per if x["manager"] == main_manager), per[0])
    same = "권고는 같았지만" if n_match == n else f"권고는 {n_match}곳에서 같았고"
    if not errs:
        err_clause = "다시 계산한 결과 틀린 숫자는 없었습니다"
        err_short = "틀린 숫자 없음"
    elif len(errs) == 1:
        err_clause = f"1곳에서는 틀린 숫자 {errs[0]['errors']}개가 포함되었습니다"
        err_short = f"1곳은 틀린 숫자 {errs[0]['errors']}개"
    else:
        err_clause = f"{len(errs)}곳에서 틀린 숫자가 포함되었습니다(" + "·".join(str(x["errors"]) for x in errs) + "개)"
        err_short = f"{len(errs)}곳은 틀린 숫자 포함"
    # 5쪽 제목(권고 일치 수에 따라 달라진다)과 머리글: 제목이 말한 것을 머리글에서 되풀이하지 않는다
    headline = ("단일 LLM 호출과의 비교: 권고는 같았지만 숫자의 출처는 확인할 수 없었습니다" if n_match == n else
                f"단일 LLM 호출과의 비교: 권고는 {n}곳 중 {n_match}곳에서 같았고 숫자의 출처는 확인할 수 없었습니다")
    return {
        "n": n, "n_match": n_match, "errors_by_manager": "·".join(str(x["errors"]) for x in per),
        "n_err_managers": len(errs), "main_numbers": main["numbers"], "main_errors": main["errors"],
        "main_recount": "다시 계산하니 모두 맞음" if not main["errors"] else f"다시 계산하니 틀린 숫자 {main['errors']}개",
        "headline": headline,
        "lede": f"같은 모델에 같은 자료를 준 단일 호출 결과입니다(운용사 {n}곳). 숫자에 출처 표기가 없어 코드로 대조할 수 없었고, {err_clause}. "
                "DiliGent는 숫자마다 근거 ID를 표기하고 코드로 대조합니다.",
        "p2": f"같은 모델 단일 호출과 실측 비교(운용사 {n}곳): {same.replace('같았지만', '같았지만')} 숫자에 출처가 없어 대조 불가, {err_short}",
        "cell_extra": f"운용사 {n}곳: 권고 {of_label(n_match, n, '곳', pct_=False)} 일치, 틀린 숫자 " + "·".join(str(x["errors"]) for x in per) + "개",
        "file": rel_path,
    }


def redteam_traps(rel_path: str | None) -> dict | None:
    """반대 측 함정 시험(docs/eval/redteam_traps.json)의 요약. 함정: 하향·기각·추가 확인이면 잡음, 정상 신호: 유지면 맞음.
    제목에 틀린 해석이 드러나는 함정 = 직접 등록 형식(원래 실행의 신호를 다시 쓴 판정만 틀린 함정은 뺀다)."""
    if not rel_path or not (ROOT / rel_path).exists():
        return None
    d = load_json(ROOT / rel_path)
    sm = d.get("summary") or {}
    t, c, ag = sm.get("trap") or {}, sm.get("control") or {}, (sm.get("agreement") or {}).get("all") or {}
    if not t or not c:
        return None
    traps = [x for x in d.get("cases") or [] if x.get("kind") == "trap"]
    visible = sum(1 for x in traps if not str(x.get("signal") or "").startswith("원래 실행"))
    v = t.get("verdicts") or {}
    return {"n_traps": t.get("cases"), "trap_trials": t.get("trials"), "trap_ok": t.get("ok_trials"),
            "runs": sm.get("runs_per_batch"), "down": v.get("DOWNGRADE", 0), "dismiss": v.get("DISMISS", 0),
            "exact": t.get("exact_expected_trials"),
            "n_control": c.get("cases"), "control_trials": c.get("trials"), "control_ok": c.get("ok_trials"),
            "control_every": len(c.get("cases_ok_every_trial") or []),
            "agree": ag.get("same_verdict"), "slots": ag.get("slots"), "n_title_visible": visible,
            "date": kst_date(d["updated_at"]) if d.get("updated_at") else None, "model": d.get("model"),
            "file": rel_path}


def traps_by_model(files: dict, facts: dict) -> list[dict] | None:
    """같은 함정·정상 신호로 반대 측 모델만 바꾼 결과(Opus 기본, Sonnet, GPT). 숫자는 각 결과 파일의 summary 그대로."""
    labels = facts.get("model_labels") or {}
    out = []
    for key, note in (("redteam_traps", "기본"), ("redteam_traps_sonnet", None), ("redteam_traps_gpt", "도구 없이")):
        f = files.get(key)
        if not f or not (ROOT / f).exists():
            continue
        d = load_json(ROOT / f)
        sm = d.get("summary") or {}
        t, c, ag = sm.get("trap") or {}, sm.get("control") or {}, (sm.get("agreement") or {}).get("all") or {}
        out.append({"key": key, "model": d.get("model"), "label": labels.get(d.get("model"), d.get("model")),
                    "short": (facts.get("model_short") or {}).get(d.get("model")) or labels.get(d.get("model"), d.get("model")), "note": note,
                    "trap_ok": t.get("ok_trials"), "trap_trials": t.get("trials"),
                    "control_ok": c.get("ok_trials"), "control_trials": c.get("trials"),
                    "agree": ag.get("same_verdict"), "slots": ag.get("slots"), "highlight": key == "redteam_traps_gpt"})
    return out or None


def other_model_run(rel_path: str | None, main: dict, facts: dict) -> dict | None:
    """반대 측만 다른 모델로 바꾼 실제 점검 한 건: 권고가 주 실행과 같은지, 수치 대조."""
    if not rel_path or not (ROOT / rel_path).exists():
        return None
    o = load_json(ROOT / rel_path)
    r = o.get("result") or {}
    g = r.get("grounding") or {}
    rec = ((r.get("brief") or {}).get("overall") or {}).get("recommendation")
    models = r.get("models") or {}
    return {"run_id": r.get("run_id"), "redteam_model": models.get("redteam"), "rec_same": rec == main.get("recommendation"),
            "rec_label": "권고 동일" if rec == main.get("recommendation") else "권고 다름",
            "grounding_label": f"{(g.get('numbers_checked') or 0) - (g.get('numbers_unmatched') or 0)}/{g.get('numbers_checked')}",
            "grounding_text": grounding_words(g, r.get("evidence") or []).get("text")}


def gpt_operation(files: dict, runs: list[dict], facts: dict) -> dict | None:
    """운영 모델(GPT) 근거: docs/eval/gpt_consistency.json(운용사 6곳 + Akre 반복)과 고정한 GPT 실행 기록(consistency, rule_check).
    측정 수치(집계)에는 넣지 않는다. 비용은 실행 기록의 usage.api_estimate(구독 실행이라 API 키로 돌렸다면의 정가 환산 추정)."""
    f = files.get("gpt_consistency")
    if not f or not (ROOT / f).exists():
        return None
    d = load_json(ROOT / f)
    labels, shorts = facts.get("model_labels") or {}, facts.get("model_short") or {}
    mshort = facts.get("manager_short") or {}
    model = d.get("model")
    ag, st = d.get("agreement") or {}, d.get("stability_akre") or {}
    gruns = []
    for rel in files.get("gpt_run_dirs") or []:
        for pth in sorted(glob.glob(str(ROOT / rel / "*.json"))):
            raw = load_json(Path(pth))
            r = raw.get("result") or {}
            if r.get("status") != "completed":
                continue
            r["_duration_s"] = ((raw.get("events") or [{}])[-1] or {}).get("t")  # 다른 실행과 같은 기준: 마지막 이벤트 시각
            gruns.append(r)
    mgr = [r for r in gruns if (r.get("input") or {}).get("mode") != "fund"]
    usd = sorted(x for x in ((r.get("usage") or {}).get("api_estimate", {}).get("usd") for r in mgr) if x is not None)
    durs = sorted(x for x in (r.get("_duration_s") for r in mgr) if x)
    checked = sorted({((r.get("usage") or {}).get("api_estimate", {}).get("price_source") or {}).get("checked_at") for r in mgr} - {None})
    import math
    dur_label = None
    if durs:  # Claude 범위(time_cost_range)와 같은 반올림: 아래는 내림, 위는 가까운 분(5% 넘게 빠지면 올림)
        dlo, dhi = math.floor(durs[0] / 60 + 1e-9), round(durs[-1] / 60)
        if dhi * 60 < 0.95 * durs[-1]:
            dhi = math.ceil(durs[-1] / 60 - 1e-9)
        dur_label = f"{dlo}~{dhi}분" if dlo != dhi else f"{dlo}분"
    unmatched = [(r.get("grounding") or {}).get("numbers_unmatched") for r in gruns]
    # 펀드: GPT 실행과 같은 티커의 Claude 실행(고정본)의 권고 비교
    claude_fund = {(((x["_raw"]["result"].get("input") or {}).get("fund") or {}).get("ticker")): x["recommendation"]
                   for x in runs if (x["_raw"]["result"].get("input") or {}).get("mode") == "fund"}
    funds = []
    for r in gruns:
        inp = r.get("input") or {}
        if inp.get("mode") == "fund":
            tk = (inp.get("fund") or {}).get("ticker")
            rec = ((r.get("brief") or {}).get("overall") or {}).get("recommendation")
            funds.append({"ticker": tk, "gpt": rec, "claude": claude_fund.get(tk), "same": rec == claude_fund.get(tk)})
    n_m, n_match = ag.get("of"), ag.get("recommendation_match")
    n_f, n_fm = len(funds), sum(1 for x in funds if x["same"])
    akre_n = len(st.get("runs") or [])
    akre_same = bool(st.get("recommendation_same_all_runs")) and bool(st.get("key_assumptions_same_all_runs"))
    out = {
        "model": model, "label": labels.get(model) or model, "short": shorts.get(model) or model,
        "n_managers": n_m, "n_match": n_match,
        "differed": [{"manager": mshort.get(x.get("manager"), x.get("manager")), "claude": x.get("claude"), "gpt": x.get("gpt")} for x in ag.get("differed") or []],
        "akre_n": akre_n, "akre_same": akre_same,
        "akre_label": f"Akre {akre_n}회 모두 동일" if akre_same else f"Akre {akre_n}회 중 일부 다름",
        "akre_short": f"Akre {akre_n}회 동일" if akre_same else f"Akre {akre_n}회 중 일부 다름",
        "mgr_match_label": f"운용사 {n_m}곳 중 {n_match}곳",
        "n_funds": n_f, "n_fund_match": n_fm, "fund_tickers": "·".join(x["ticker"] for x in funds if x["ticker"]),
        "match_label": f"운용사 {n_m}곳 중 {n_match}곳" + (f"·펀드 {n_f}곳" if n_f and n_fm == n_f else (f"·펀드 {n_f}곳 중 {n_fm}곳" if n_f else "")),
        "n_runs": len(gruns), "n_priced": len(usd),
        "usd_min": usd[0] if usd else None, "usd_max": usd[-1] if usd else None,
        "usd_label": (f"약 {usd[0]:.2f}~{usd[-1]:.2f}달러" if usd and f"{usd[0]:.2f}" != f"{usd[-1]:.2f}" else (f"약 {usd[0]:.2f}달러" if usd else None)),
        "usd_range": (f"{usd[0]:.2f}~{usd[-1]:.2f}달러" if usd else None),
        "n_timed": len(durs), "dur_min": durs[0] if durs else None, "dur_max": durs[-1] if durs else None,
        "duration_label": dur_label,
        "duration_exact_label": (f"{ko_duration(durs[0])}~{ko_duration(durs[-1])}" if durs else None),
        "price_checked": checked[-1] if checked else None,
        "all_grounded": bool(gruns) and all(x == 0 for x in unmatched),
        "file": f,
    }
    if out["n_match"] is None or out["n_managers"] is None:
        print(f"warn: {f} 에서 권고 일치 수를 읽지 못함", file=sys.stderr)
    return out


def traps_gpt_authored(files: dict, facts: dict) -> dict | None:
    """점검 목록을 보지 않은 다른 모델이 쓴 함정(docs/eval/redteam_traps_gpt_authored_*.json). 반대 측 모델별 결과."""
    labels, shorts = facts.get("model_labels") or {}, facts.get("model_short") or {}
    rows, author, n_traps = [], None, None
    for key in ("traps_gpt_authored_terra", "traps_gpt_authored_sol"):
        f = files.get(key)
        if not f or not (ROOT / f).exists():
            continue
        d = load_json(ROOT / f)
        sm = d.get("summary") or {}
        t, c = sm.get("trap") or {}, sm.get("control") or {}
        v = t.get("verdicts") or {}
        rows.append({"model": d.get("model"), "short": shorts.get(d.get("model")) or d.get("model"),
                     "trap_ok": t.get("ok_trials"), "trap_trials": t.get("trials"), "control_ok": c.get("ok_trials"),
                     "control_trials": c.get("trials"), "down_dismiss": v.get("DOWNGRADE", 0) + v.get("DISMISS", 0),
                     "needs_more": v.get("NEEDS_MORE", 0)})
        n_traps = t.get("cases")
        ar = d.get("authoring_record")
        if ar and (ROOT / ar).exists():
            author = ((load_json(ROOT / ar).get("meta") or {}).get("model"))
    if not rows:
        return None
    same = len({(r["trap_ok"], r["trap_trials"], r["control_ok"], r["control_trials"]) for r in rows}) == 1
    r0 = rows[0]
    shorts_ = [r["short"] for r in rows]
    pre = "GPT-6.1-" if all(x.startswith("GPT-6.1-") for x in shorts_) and len(shorts_) > 1 else ""
    models = (pre + "·".join(x[len(pre):] for x in shorts_)) if pre else "·".join(shorts_)
    return {"author": author, "author_label": shorts.get(author) or labels.get(author) or author, "n_traps": n_traps,
            "rows": rows, "same_all": same, "models_label": models.replace("GPT-6.1-", "GPT-6.1-", 1),
            "trap_label": of_label(r0["trap_ok"], r0["trap_trials"], "회"), "control_label": of_label(r0["control_ok"], r0["control_trials"], "회"),
            "each": "각각" if len(rows) > 1 and same else ""}


def governance(rel_path: str | None) -> dict | None:
    if not rel_path or not (ROOT / rel_path).exists():
        return None
    try:
        return load_json(ROOT / rel_path)
    except Exception as e:
        print(f"warn: {rel_path}: {e}", file=sys.stderr)
        return None


def load_exhibits(runs, main, facts, p4ref=None) -> dict:
    ex = {"pit": build_pit(runs, p4ref or main, facts), "managers_comparison": build_managers(runs, main, facts),
          "performance": performance_from_run(main["_raw"]),
          "fund_mode_example": fund_exhibit(runs, facts) or fund_example(runs, facts),
          "baseline3": None, "injection": None, "finos": None, "oss": None, "adv": adv_exhibit(main["_raw"])}
    files = facts.get("exhibit_files") or {}
    plain, rich = baseline_file(files.get("baseline_plain")), baseline_file(files.get("baseline_rich"))
    if plain and rich:
        ex["baseline3"] = {"plain": plain, "rich": rich, "rows_tpl": facts.get("baseline3_rows") or []}
    ex["baseline_audit"] = baseline_audit(files.get("baseline_audit"), main.get("manager"))
    ex["traps"] = redteam_traps(files.get("redteam_traps"))
    ex["traps_models"] = traps_by_model(files, facts)
    g = next((x for x in ex["traps_models"] or [] if x["key"] == "redteam_traps_gpt"), None)
    if g and ex["traps"]:
        # 분수 대신 말로: '함정 24회 모두 잡고 정상 신호 24회 모두 유지'(같지 않으면 '24회 중 21회(88%)')
        ex["traps"]["cross_label"] = (f"반대 측을 타사 모델(GPT)로 교체한 시험: 함정 {of_label(g['trap_ok'], g['trap_trials'], '회')} 탐지, "
                                      f"정상 신호 {of_label(g['control_ok'], g['control_trials'], '회')} 유지")
    ex["gpt_run"] = other_model_run(files.get("gpt_redteam_run"), main, facts)
    ex["gpt_ops"] = gpt_operation(files, runs, facts)
    ex["traps_gpt"] = traps_gpt_authored(files, facts)
    ex["followup_gpt"] = followup_gpt(files, facts)
    ex["funds"] = fund_cards(runs, facts)
    fin = governance(files.get("finos"))
    if fin:
        short = facts.get("finos_short") or {}
        ex["finos"] = {"attribution": f"{fin.get('framework')} {fin.get('version')}, {fin.get('license')}",
                       "verified_on": fin.get("verified_on"),
                       "rows": [{"mi": r["mi"], "short": short.get(r["mi"]) or r.get("title"), "title": r.get("title"),
                                 "draft": "(Draft)" in (r.get("title") or ""),
                                 "status": r.get("status"), "control": r.get("diligent"), "limit": r.get("limit")} for r in fin.get("rows") or []],
                       "not_applicable": [{"mi": r["mi"], "short": short.get(r["mi"]) or r.get("title"), "why": r.get("why")}
                                          for r in fin.get("not_applicable") or []]}
        ex["finos"]["n_done"] = sum(1 for r in ex["finos"]["rows"] if r["status"] == "done")
    oss = governance(files.get("oss"))
    if oss:
        ex["oss"] = oss
    inj = ROOT / "docs" / "eval" / "grounding_injection.json"
    if inj.exists():
        try:
            d = load_json(inj)
            if isinstance(d.get("kinds"), list):
                ex["injection"] = d
                ins = (d.get("inputs") or {}).get("runs") or []
                d["n_runs_in"] = len(ins)
                d["n_synthetic_in"] = sum(1 for x in ins if x.get("source") == "synthetic")
                d["n_old_fixture_in"] = sum(1 for x in ins if x.get("source") != "synthetic" and "fixtures" in str(x.get("file") or ""))
                d["n_cases_label"] = f"{d.get('n_cases', 0):,}"
            else:
                print(f"warn: {inj} 의 형식이 다르다(kinds 목록 필요). exhibits.injection 은 비워 둔다", file=sys.stderr)
        except Exception as e:
            print(f"warn: {inj}: {e}", file=sys.stderr)
    manual = DECK / "exhibits.json"
    if manual.exists():
        for k, v in load_json(manual).items():
            k = {"managers": "managers_comparison"}.get(k, k)
            if k == "performance" and v:
                if v.get("kind") == "holdings_return_comparison":  # scripts/deck/compute_performance.py
                    v = normalize_perf_exhibit(v, facts, main.get("manager"))
                else:
                    v = normalize_performance(v) or v
            if k in ex and v:
                ex[k] = v
    return ex


# ---------------------------------------------------------------- 문구 안의 {경로}

def resolve(path: str, data: dict):
    cur = data
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur


def fill(obj, data):
    if isinstance(obj, str):
        def sub(m):
            v = resolve(m.group(1), data)
            return str(v) if v is not None else f"PLACEHOLDER({m.group(1)})"
        return re.sub(r"\{([a-z_][\w.]*)\}", sub, obj)
    if isinstance(obj, list):
        return [fill(x, data) for x in obj]
    if isinstance(obj, dict):
        return {k: fill(v, data) for k, v in obj.items()}
    return obj


# ---------------------------------------------------------------- main

def derived_labels(r: dict) -> None:
    """문장 틀에서 쓰는 짧은 말(0일 때 어색하지 않게)."""
    g = r.get("grounding") or {}
    if g.get("checked") is not None and g.get("matched") is not None:
        g["unmatched"] = g["checked"] - g["matched"]
    n = g.get("rejections") or 0
    g["retry_label"] = f"브리프 수치 대조는 반려 {n}회 뒤 통과" if n else "브리프 수치 대조는 첫 제출에 통과"
    c = r.get("n_changes") or 0
    r["changes_label"] = f"바뀐 가정 {c}건 표시" if c else "바뀐 가정 없음"


def followup_gpt(files: dict, facts: dict) -> dict | None:
    """추가 조사 되돌이를 코드로 강제한 뒤의 GPT 실행(facts exhibit_files.followup_gpt_dirs): 요청 수와 그 뒤에 한 일.
    결과의 followup.items[].outcome: RECHECKED(다시 조회) · PUBLIC_DATA_UNAVAILABLE(공개 자료로 확인 불가 기록) 등."""
    dirs = files.get("followup_gpt_dirs") or []
    rows = []
    for d in dirs:
        for f in sorted((ROOT / d).glob("*.json")) if (ROOT / d).is_dir() else []:
            res = (load_json(f).get("result") or {})
            if res.get("status") == "completed":
                rows.append(res)
    if not rows:
        return None
    items = [it for r in rows for it in ((r.get("followup") or {}).get("items") or [])]
    outcomes = {}
    for it in items:
        outcomes[it.get("outcome")] = outcomes.get(it.get("outcome"), 0) + 1
    models = sorted({r.get("model") for r in rows if r.get("model")})
    shorts = facts.get("model_short") or {}
    return {"n_runs": len(rows), "models": models, "model_short": "·".join(shorts.get(m, m) for m in models),
            "n_requests": sum(len((r.get("followup") or {}).get("requests") or []) for r in rows),
            "n_lookups": sum(len((r.get("followup") or {}).get("lookups") or []) for r in rows),
            "n_items": len(items), "outcomes": outcomes,
            "n_recheck": outcomes.get("RECHECKED", 0), "n_unavailable": outcomes.get("PUBLIC_DATA_UNAVAILABLE", 0),
            "n_question": sum(1 for it in items if it.get("ask_manager")),
            "n_changed": sum(1 for it in items if it.get("changed")), "dirs": dirs}


def followup_loop_label(fc: dict, fg: dict | None) -> str | None:
    """6쪽 되돌이 실측 한 줄: 'Claude 22건 요청 3회 모두 질의로 · GPT 4건 요청 1회, 확인 불가 기록 뒤 질의로'.
    다시 조회가 없었으면 다시 조회했다고 쓰지 않는다."""
    if not fc:
        return None
    nm, q, rl = fc.get("needs_more") or 0, fc.get("to_question") or 0, fc.get("relookups") or 0
    c = f"Claude {fc['n_runs']}건 요청 {nm}회 " + ("모두 질의로" if nm and q == nm and rl == 0 else f"중 질의 {q}회 · 다시 조회 {rl}회")
    if not fg:
        return "실측: " + c
    n, rc, un, qq = fg["n_requests"], fg["n_recheck"], fg["n_unavailable"], fg["n_question"]
    if n and rc == 0 and un == n and qq == n:
        g = f"GPT {fg['n_runs']}건 요청 {n}회" + (", 확인 불가 기록 뒤 질의로" if n == 1 else " 모두 확인 불가 기록 뒤 질의로")
    else:
        g = f"GPT {fg['n_runs']}건 요청 {n}회(다시 조회 {rc} · 확인 불가 기록 {un} · 질의 {qq})"
    return f"실측: {c} · {g}"


def pick_run(arg: str | None, facts: dict) -> Path:
    if arg:
        p = Path(arg)
        return p if p.is_absolute() else ROOT / p
    for cand in (facts.get("headline_run") or []) + [FALLBACK_RUN]:
        p = ROOT / cand
        if p.exists():
            return p
    raise SystemExit("주 실행 기록을 찾지 못함(--run 으로 지정)")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", default=None)
    ap.add_argument("--baseline", default=DEFAULT_BASELINE)
    ap.add_argument("--out", default=str(DECK / "data.json"))
    ap.add_argument("--also", action="append", default=[], help="미리 보기용으로 더 읽을 실행 폴더(예: runs/v2). 고정본 빌드에는 쓰지 않는다")
    ap.add_argument("--runs", choices=["auto", "frozen", "live"], default="auto",
                    help="auto: 주 실행이 demo_runs/ 에 있으면 demo_runs/ 만, 아니면 runs/ 도. frozen: demo_runs/ 만. live: 둘 다")
    a = ap.parse_args()

    facts = load_json(DECK / "facts.json")
    run_path = pick_run(a.run, facts)
    base_path = Path(a.baseline) if Path(a.baseline).is_absolute() else ROOT / a.baseline
    code = code_facts()
    main_run = load_json(run_path)
    if not is_run(main_run):
        raise SystemExit(f"{run_path}: 실행 기록 형식이 아니다")

    runs, runs_info = all_runs(run_path, facts, a.runs, a.also)
    if a.runs == "frozen" and not runs_info["main_in_demo"]:
        print(f"warn: --runs frozen 인데 주 실행({rel(run_path)})이 demo_runs/ 밖에 있다", file=sys.stderr)
    main_sum = next(r for r in runs if r["id"] == main_run["result"]["run_id"])
    loaded = {r["id"] for r in runs}
    missing_refs = {i: w for i, w in referenced_run_ids(facts, main_sum["id"]).items() if i not in loaded}
    runs_info["missing_referenced"] = sorted(missing_refs)
    hist = merge_history(main_run, [r["_raw"] for r in runs])
    run = detail(main_run, facts, code, hist)
    derived_labels(run)
    # 4쪽 표: 행과 '공시로 본 값·상태'를 가져올 실행(facts.p4_source). 없으면 주 실행
    p4ref = None
    ps = facts.get("p4_source") or {}
    if ps.get("case_file"):
        cand = case_runs(ps["case_file"], runs) or []
        m = (load_json(ROOT / ps["case_file"]).get("runs") or {}) if (ROOT / ps["case_file"]).exists() else {}
        want = (m.get(ps.get("case")) or {}).get("run_id") if ps.get("case") else (cand[-1]["id"] if cand else None)
        p4ref = next((r for r in runs if r["id"] == want), None)
        if p4ref is None:
            print(f"warn: 4쪽 표의 실행({ps}) 을 찾지 못해 주 실행으로 그린다", file=sys.stderr)
    p4 = detail(p4ref["_raw"], facts, code, merge_history(p4ref["_raw"], [r["_raw"] for r in runs], quiet=True)) if p4ref else run
    if p4 is not run:
        derived_labels(p4)
    q = ((p4.get("by_metric") or {}).get(facts.get("p4_ddq_metric") or "adv_sma_borrowings") or {}).get("question")
    p4["ddq_example"] = clip(q, 50) if q else None  # 한 줄에 들어가게 첫 문장만
    facts["kic"]["foreign_share_pct"] = round(100 - float(facts["kic"]["domestic_share_pct"]))
    # 3쪽 현황: 운용사 수 합계, 연간 분기 점검 건수(운용사 수 × 분기 점검 횟수, 단순 계산), 업계 설문의 근무 시간 비중(계산)
    kic = facts["kic"]
    if str(kic.get("n_foreign", "")).isdigit() and str(kic.get("n_domestic", "")).isdigit():
        kic["n_total"] = int(kic["n_foreign"]) + int(kic["n_domestic"])
        kic["checks_per_year"] = kic["n_total"] * int(kic.get("checks_per_manager_per_year") or 4)
        if str(kic.get("n_invest_staff", "")).isdigit():
            kic["managers_per_staff"] = round(kic["n_total"] / int(kic["n_invest_staff"]), 1)
    bs = (facts.get("oversight") or {}).get("backstop") or {}
    if str(bs.get("hours_now", "")).isdigit() and str(bs.get("hours_week", "")).isdigit():
        bs["share_existing_pct"] = round(100 * int(bs["hours_now"]) / int(bs["hours_week"]))
        bs["share_existing_label"] = f"{bs['share_existing_pct']}%"
    data = {
        "meta": {
            "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "run_id": run["id"],
            "run_file": rel(run_path),
            "history_runs": hist["sources"],
            "baseline_file": rel(base_path),
            "n_run_files": len(runs),
            "runs_source": runs_info,
        },
        "run": run,
        "baseline": baseline(base_path),
        "runs": aggregate(runs, run["id"], facts),
        "exhibits": load_exhibits(runs, main_sum, facts, p4ref),
        "p4": p4,
        "shots": {p.stem: (load_json(p.with_suffix(".json")) if p.with_suffix(".json").exists() else True)
                  for p in sorted((DECK / "shots").glob("*.png"))},
        # QR 은 render.py 가 빌드 때 qr_demo.json(저장소에 올리지 않음)에서 넣는다. 접근 코드가 담긴 주소라 data.json 에 두지 않는다
        "qr": None,
    }
    data["facts"] = {k: v for k, v in facts.items() if not k.startswith("_") and k not in ("run_copy",)}
    data["facts"]["code"] = code
    # 도구 표는 묶음으로(도구가 늘어도 표가 넘치지 않게). 어느 묶음에도 없는 새 도구는 자리 표시로 드러낸다
    roles = code.get("tool_roles") or {}
    fams, known = [], set()
    for fam in facts.get("tool_families") or []:
        present = [x for x in fam["tools"] if x in (code.get("tool_names") or [])]
        known.update(fam["tools"])
        if present:
            def cover(role):  # 묶음의 도구를 모두 쓰면 "all", 일부만 쓰면 "some"
                n = sum(1 for x in present if x in roles.get(role, []))
                return ("all" if n == len(present) else "some" if n else False) if roles else None
            fams.append({**fam, "tools": present, "investigator": cover("investigator"), "redteam": cover("redteam")})
    unknown = [x for x in code.get("tool_names") or [] if x not in known and not x.startswith("submit_")]
    if unknown:
        fams.append({"name": "새 도구", "tools": unknown, "io": None, "when": None,
                     "investigator": any(x in roles.get("investigator", []) for x in unknown) if roles else None,
                     "redteam": any(x in roles.get("redteam", []) for x in unknown) if roles else None})
    data["facts"]["tool_families_present"] = fams
    names = facts.get("redteam_check_names") or []
    n_checks = code.get("redteam_checks") or 0
    # 점검 항목 이름은 facts.json 에 짧게 적어 둔다. 코드의 항목 수보다 이름이 적으면 비워 둔다(PLACEHOLDER → 재검토)
    data["facts"]["redteam_checks_label"] = " · ".join(names[:n_checks]) if n_checks and len(names) >= n_checks else None
    run["manager_short"] = (facts.get("manager_short") or {}).get(run["manager"], run["manager"])
    fu = data["runs"].get("followup")
    if fu:
        fu["loop_label"] = followup_loop_label(fu, data["exhibits"].get("followup_gpt"))
    go, sc = data["exhibits"].get("gpt_ops"), data["runs"].get("scale")
    if go and sc and go.get("usd_min") is not None:
        lo, hi = go["usd_min"] * sc["n"], go["usd_max"] * sc["n"]
        go["scale_label"] = f"약 {lo:.0f}달러" if f"{lo:.0f}" == f"{hi:.0f}" else f"약 {lo:.0f}~{hi:.0f}달러"
        go["scale_basis"] = f"GPT 실행 {go['usd_range']} × {sc['n']}"
    # 4쪽 조기 경보 예: 확정 가정 시리즈에서 '약화' 다음 시점에 '훼손'이 된 정량 가정(값은 각 실행의 점검 결과)
    pit = data["exhibits"].get("pit")
    if pit:
        asm_by_id = {x["id"]: x for x in data["p4"]["assumptions"]}
        mshort = facts.get("metric_short") or METRIC_SHORT
        order = facts.get("early_warning_metrics") or ["turnover_ttm"]
        found = []
        for row in pit["rows"]:
            asm = asm_by_id.get(row["id"]) or {}
            if not asm.get("metric") or asm["metric"] == "qualitative":
                continue
            cells = row["cells"]
            for k in range(len(cells) - 1):
                if cells[k].get("status") == "WEAKENED" and cells[k + 1].get("status") == "BROKEN":
                    found.append((order.index(asm["metric"]) if asm["metric"] in order else 99, asm, k, cells))
                    break
        if found:
            _, asm, k, cells = sorted(found, key=lambda x: x[0])[0]
            data["p4"]["early_warning"] = {"metric": mshort.get(asm["metric"], asm["metric"]), "col": pit["columns"][k]["label"],
                                           "from_value": cells[k].get("value"), "to_value": cells[k + 1].get("value"),
                                           "from_ko": STATUS_KO["WEAKENED"], "to_ko": STATUS_KO["BROKEN"]}
    data["facts"]["appendix"] = fill(facts["appendix"], data)
    data["facts"]["schedule"] = fill(facts["schedule"], data)
    # 실행별 문장과 3열 비교의 칸: 틀 안의 {경로} 를 data.json 값으로(숫자를 손으로 적지 않는다)
    data["run"]["copy"] = fill(data["run"].pop("copy_raw", {}), data)
    if data["p4"] is not data["run"]:
        data["p4"]["copy"] = fill(data["p4"].pop("copy_raw", {}), data)
    b3 = data["exhibits"].get("baseline3")
    if b3:
        b3["rows"] = fill(b3.pop("rows_tpl", []), data)

    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    r = data["run"]
    print(f"saved {out}")
    print(f"  주 실행 {r['id']} ({rel(run_path)}) · {r['manager']} · {r['duration_label']} · {r['cost_label']} · 수치 대조 {r['grounding']['label']}")
    print(f"  분기 추이 {r['history']['n_quarters']}개 분기, 출처 실행: {', '.join(hist['sources'])}")
    if runs_info["also"]:
        print(f"  미리 보기: {', '.join(runs_info['also'])} 도 읽음(파일 {runs_info['from_also']}개). 제출본은 이 옵션 없이 만든다")
    if runs_info["mode"] == "frozen":
        print(f"  실행 출처: demo_runs/ {runs_info['from_demo']}건"
              + (f" + {', '.join(runs_info['fixed_dirs'])} {runs_info['from_fixed']}건" if runs_info['fixed_dirs'] else "")
              + "(고정본, runs/ 는 읽지 않음)")
    else:
        print(f"  실행 출처: demo_runs/ {runs_info['from_demo']}건 + runs/ {runs_info['from_live']}건"
              f"(주 실행이 demo_runs/ 에 없어 작업 중 폴더도 읽음. 고정하려면 주 실행을 demo_runs/ 에서 지정)")
    if missing_refs:
        print(f"  warn: 사례 파일·facts 가 가리키는데 읽은 폴더에 없는 실행 {len(missing_refs)}건: "
              + ", ".join(f"{i}({'/'.join(sorted(set(Path(x).name for x in w)))})" for i, w in sorted(missing_refs.items())),
              file=sys.stderr)
    missing = [k for k, v in data["exhibits"].items() if not v]
    print(f"  비어 있는 도표 자료(exhibits): {', '.join(missing) or '없음'}")
    if not r["copy"]:
        print(f"  warn: facts.json 의 run_copy 에 실행 {r['id']} 의 문장이 없다(해당 자리는 PLACEHOLDER)", file=sys.stderr)
    print(f"  화면 캡처: {', '.join(data['shots']) or '없음'}")


if __name__ == "__main__":
    main()
