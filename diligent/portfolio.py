"""운용사 현황(포트폴리오): 이 서버에 완료된 점검이 있는 운용사마다 한 줄. 최근 점검, 지난 점검 대비 변화, 13F 공시 신선도.

- 운용사는 점검 결과의 CIK(result.focus.cik)로 묶고, CIK 가 없으면 정규화한 운용사명으로 묶는다(이름이 같은 CIK 묶음이
  있으면 그쪽에 넣는다). 가상 데이터 점검과 실데이터 점검은 섞지 않는다.
- 점검의 앞뒤는 지난 점검을 찾는 규칙(tools.Investigation.find_previous_review)과 같다: 기준일(과거 시점 분석이면 그 시점,
  아니면 실행일), 같은 날이면 실행 시각. 그래서 과거 시점을 재현한 점검이 '최근 점검'을 덮지 않는다.
- 지난 점검 대비 변화는 최근 점검의 브리프가 같은 지난 점검과 견줘 적은 changes_since_last 를 먼저 쓰고, 없으면 같은 가정끼리
  (짧은 이름 → 같은 기준 → 같은 번호·지표) 최종 상태를 견준다. 권고가 바뀌었는지도 함께 본다.
- 13F 신선도는 EDGAR 를 불러야 하므로 build_portfolio 는 부르지 않고 한 시간 동안 저장해 둔 값만 싣는다(없으면 None).
  화면은 /api/portfolio/freshness 로 운용사마다 따로 묻는다(freshness). 짧은 시간 안에 답이 없으면 저장된 공시 목록으로 답한다.
- 펀드 모드 점검(등록 펀드·ETF 한 개)도 한 줄이 된다. 펀드는 시리즈 ID(focus.series_id)로 묶고(focus.cik 자리의 숫자는 시리즈
  번호라 운용사 CIK 와 섞지 않는다), 13F 대신 N-PORT 공개 공시로 신선도를 본다(fund_freshness, 규칙은 NPORT_RULE).
"""

from __future__ import annotations

import asyncio
import calendar
import json
import logging
import os
import re
import statistics
import threading
import time
from collections.abc import Callable, Iterable
from datetime import date, datetime, timezone
from pathlib import Path

from . import edgar
from . import review_basis
from .sec_client import SecClient

STATUSES = ("HOLDS", "WEAKENED", "BROKEN", "UNVERIFIABLE")
# 가정 상태의 나쁜 정도. '확인 불가'는 좋고 나쁨으로 견주지 않는다(새로 약화·훼손으로 판정된 경우만 나빠진 것으로 본다).
STATUS_RANK = {"HOLDS": 0, "WEAKENED": 1, "BROKEN": 2}
REC_RANK = {"MAINTAIN": 1, "WATCH": 2, "REVIEW": 3}
# not_comparable: 지난 점검이 있지만 선정 논리(또는 확정한 가정)가 달라 견주지 않음(변화·나아짐·나빠짐에 세지 않는다)
DIRECTION_RANK = {"worse": 4, "mixed": 3, "changed": 2, "better": 1, "same": 0, "first": -1, "not_comparable": -1}
DEFAULT_ESTIMATE_S = 300.0  # 걸린 시간 기록이 하나도 없을 때의 예상(5분)
TOP_SIGNALS = 3
HISTORY = 12  # 한 줄에 싣는 점검 이력 수


# ---------------------------------------------------------------- 실행 기록 요약
_SUMMARIES: dict[str, tuple[int, int, dict | None]] = {}  # 파일 경로 → (수정 시각, 크기, 요약). 바뀐 파일만 다시 읽는다


def _review_date(as_of, created_at) -> str:
    """점검의 기준일(YYYY-MM-DD): 과거 시점 분석이면 그 시점, 아니면 한국 시각 실행일(tools._review_date 와 같은 규칙)."""
    return review_basis.review_day(as_of, created_at)


def summarize(doc: dict) -> dict | None:
    """저장된 실행 문서 → 운용사 현황에 필요한 것만 담은 작은 요약. 실행 결과가 아니면 None."""
    r = doc.get("result") if isinstance(doc, dict) else None
    if not isinstance(r, dict) or not r.get("run_id"):
        return None
    brief = r.get("brief") if isinstance(r.get("brief"), dict) else {}
    inp = r.get("input") if isinstance(r.get("input"), dict) else {}
    focus = r.get("focus") if isinstance(r.get("focus"), dict) else {}
    src = r.get("source") if isinstance(r.get("source"), dict) else {}
    overall = brief.get("overall") if isinstance(brief.get("overall"), dict) else {}
    status_of = {s.get("assumption_id"): s.get("status") for s in brief.get("assumption_status") or [] if isinstance(s, dict)}
    assumptions = [{"id": a.get("id"), "label": a.get("label"), "statement": a.get("statement"), "metric": a.get("metric"),
                    "operator": a.get("operator"), "threshold": a.get("threshold"), "threshold_high": a.get("threshold_high"),
                    "status": status_of.get(a.get("id"))}
                   for a in r.get("assumptions") or [] if isinstance(a, dict) and a.get("id")]
    signals = [{"id": t.get("signal_id"), "headline": t.get("headline"), "redteam": t.get("redteam"),
                "direction": t.get("direction")}
               for t in brief.get("top_signals") or [] if isinstance(t, dict) and t.get("signal_id")]
    events = doc.get("events") or []
    last = events[-1] if events and isinstance(events[-1], dict) else {}
    cik = focus.get("cik")
    csl = brief.get("changes_since_last")
    prev = r.get("previous_review")
    # 펀드 모드: focus.cik 자리는 시리즈 번호(S000042977 → 42977)라 CIK 로 쓰지 않는다. 시리즈 ID 로 묶는다.
    fund_in = inp.get("fund") if isinstance(inp.get("fund"), dict) else {}
    is_fund = (inp.get("mode") or focus.get("mode")) == "fund"
    series_id = (fund_in.get("series_id") or focus.get("series_id")) if is_fund else None
    if is_fund:
        cik = None
    return {
        "run_id": r["run_id"], "created_at": r.get("created_at"), "status": r.get("status"),
        "manager": inp.get("manager") or "", "as_of": inp.get("as_of"),
        # 점검한 13F 제출 법인의 정식 이름(실행이 focus.name 을 남겼을 때만. 입력한 이름이 한국어·약칭일 수 있다). 펀드 점검은 없음
        "legal_name": (str(focus.get("name")).strip() or None) if not is_fund and isinstance(focus.get("name"), str) else None,
        "synthetic": bool(src.get("synthetic")),
        "mode": "fund" if is_fund else "manager",
        "series_id": str(series_id) if series_id else None,
        "fund": ({k: fund_in.get(k) for k in ("label", "name", "ticker", "registrant_name", "registrant_cik", "class_id")}
                 if is_fund else None),
        "cik": int(cik) if isinstance(cik, (int, str)) and str(cik).isdigit() and int(cik) > 0 else None,
        "crd": focus.get("crd"), "period_old": focus.get("period_old"), "period_new": focus.get("period_new"),
        "has_brief": bool(brief),
        "recommendation": overall.get("recommendation"), "headline": overall.get("headline"),
        "assumptions": assumptions,
        "counts": {k: sum(1 for v in status_of.values() if v == k) for k in STATUSES} if brief else None,
        "signals": signals,
        "changes_since_last": [c for c in csl if isinstance(c, dict)] if isinstance(csl, list) else None,
        "previous_review": prev if isinstance(prev, dict) else None,
        "assumptions_source": ((r.get("assumptions_source") or {}).get("kind")
                               if isinstance(r.get("assumptions_source"), dict) else None),
        "duration_s": last.get("t") if isinstance(last.get("t"), (int, float)) else None,
        "review_date": _review_date(inp.get("as_of"), r.get("created_at")),
        # 지난 점검과 견줄 수 있는지 가리는 기준(선정 논리 지문, 확정한 가정의 기준 지문. diligent/review_basis.py)
        "basis": review_basis.basis_of(r),
    }


def _summary(path: Path) -> dict | None:
    try:
        st = path.stat()
    except OSError:
        return None
    key = str(path)
    hit = _SUMMARIES.get(key)
    if hit and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
        return hit[2]
    try:
        s = summarize(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        s = None  # 쓰는 중이거나 깨진 파일: 다음에 크기·시각이 바뀌면 다시 읽는다
    _SUMMARIES[key] = (st.st_mtime_ns, st.st_size, s)
    return s


def load_summaries(dirs: Iterable[Path]) -> list[dict]:
    """실행 기록 폴더들(앞의 것: runs, 뒤의 것: 시연용)에서 실행 요약을 모은다. 같은 실행 번호는 한 번만."""
    out: dict[str, dict] = {}
    dirs = list(dirs)
    for i, d in enumerate(dirs):
        d = Path(d)
        for p in sorted(d.glob("*.json")) if d.is_dir() else []:
            s = _summary(p)
            if s is None:
                continue
            demo = i > 0
            if s["run_id"] in out:
                if demo:
                    out[s["run_id"]] = {**out[s["run_id"]], "demo": True}
                continue
            out[s["run_id"]] = {**s, "demo": demo}
    return list(out.values())


# ---------------------------------------------------------------- 운용사별 묶기
_LEGAL = re.compile(r"\b(llc|l\s?l\s?c|inc|incorporated|lp|l\s?p|llp|ltd|limited|co|corp|corporation|company|plc)\b")


def normalize_name(name) -> str:
    """운용사명 비교용: 소문자, 문장부호·법인 접미사 제거, 공백 하나."""
    s = re.sub(r"[.,&'’()/-]+", " ", str(name or "").lower())
    s = _LEGAL.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip()


def _rank(s: dict) -> tuple[str, str]:
    return (s.get("review_date") or "", str(s.get("created_at") or ""))


def group_runs(summaries: Iterable[dict]) -> dict[str, list[dict]]:
    """완료된 점검을 운용사별로 묶는다(키 → 최신 순 목록). 키 예: 'sec:cik:1112520', 'fixture:name:sample value partners'.
    펀드 모드 점검은 펀드별로 따로 묶는다: 'sec:fund:S000042977'(시리즈 ID 가 없으면 'sec:fundname:…'). 운용사와 섞지 않는다."""
    done = [s for s in summaries if s.get("status") == "completed" and s.get("has_brief")]
    groups: dict[str, list[dict]] = {}
    names: dict[tuple[bool, str], str] = {}  # (가상 여부, 정규화한 이름) → CIK 묶음 키
    for s in [s for s in done if s.get("mode") == "fund"]:
        kind = "fixture" if s["synthetic"] else "sec"
        n = normalize_name(s["manager"])
        key = (f"{kind}:fund:{s['series_id']}" if s.get("series_id") else f"{kind}:fundname:{n}" if n
               else f"run:{s['run_id']}")
        groups.setdefault(key, []).append(s)
    done = [s for s in done if s.get("mode") != "fund"]
    for s in done:
        if s["cik"]:
            key = f"{'fixture' if s['synthetic'] else 'sec'}:cik:{s['cik']}"
            groups.setdefault(key, []).append(s)
            if normalize_name(s["manager"]):
                names.setdefault((s["synthetic"], normalize_name(s["manager"])), key)
    for s in done:
        if s["cik"]:
            continue
        n = normalize_name(s["manager"])
        key = names.get((s["synthetic"], n)) or (f"{'fixture' if s['synthetic'] else 'sec'}:name:{n}" if n
                                                  else f"run:{s['run_id']}")
        groups.setdefault(key, []).append(s)
    return {k: sorted(v, key=_rank, reverse=True) for k, v in groups.items()}


# ---------------------------------------------------------------- 지난 점검 대비 변화
def _norm(s) -> str:
    return re.sub(r"\s+", "", str(s or "")).lower()


def match_assumptions(current: list[dict], previous: list[dict]) -> list[tuple[dict, dict | None]]:
    """이번 가정마다 지난 점검에서 같은 것을 잰 가정: 짧은 이름이 같으면, 아니면 같은 기준(지표·비교 방식·기준값),
    아니면 같은 번호이면서 같은 지표. 지난 가정 하나는 한 번만 짝짓는다."""
    used: set[int] = set()
    out = []

    def take(pred):
        return next((i for i, p in enumerate(previous) if i not in used and pred(p)), None)

    for cur in current:
        i = None
        if cur.get("label"):
            i = take(lambda p: p.get("label") and _norm(p["label"]) == _norm(cur["label"]))
        if i is None and cur.get("metric") and cur["metric"] != "qualitative":
            crit = (cur.get("metric"), cur.get("operator"), cur.get("threshold"), cur.get("threshold_high"))
            i = take(lambda p: (p.get("metric"), p.get("operator"), p.get("threshold"), p.get("threshold_high")) == crit)
        if i is None:
            i = take(lambda p: p.get("id") == cur.get("id") and p.get("metric") == cur.get("metric"))
        if i is not None:
            used.add(i)
        out.append((cur, previous[i] if i is not None else None))
    return out


def status_direction(prev, cur) -> str:
    """가정 상태 변화의 방향: worse(새로 약화·훼손, 더 나빠짐) / better / changed(확인 불가가 끼어 있음)."""
    if prev == cur:
        return "same"
    if cur in ("WEAKENED", "BROKEN") and (prev not in STATUS_RANK or STATUS_RANK[cur] > STATUS_RANK[prev]):
        return "worse"
    if prev in STATUS_RANK and cur in STATUS_RANK:
        return "better" if STATUS_RANK[cur] < STATUS_RANK[prev] else "worse"
    return "changed"


def _rec_direction(prev, cur) -> str:
    if not prev or not cur or prev == cur or prev not in REC_RANK or cur not in REC_RANK:
        return "same"
    return "worse" if REC_RANK[cur] > REC_RANK[prev] else "better"


def not_comparable_change(reason: str | None, skipped: dict | None) -> dict:
    """지난 점검이 있지만 선정 논리(또는 확정한 가정)가 달라 견주지 않을 때. 다른 이유로 고른 점검끼리의 차이는 운용사의 변화가
    아니므로 변화·나아짐·나빠짐에 세지 않는다. skipped: 견주지 않은 가장 최근 지난 점검(링크용)."""
    reason = reason if reason in review_basis.NOT_COMPARABLE else "thesis_changed"
    return {"basis": "not_comparable", "first": False, "changed": False, "direction": "not_comparable",
            "recommendation": None, "assumptions": [], "worse": 0, "better": 0, "other": 0,
            "reason": reason, "message": review_basis.NOT_COMPARABLE[reason], "skipped": _run_ref(skipped) if skipped else None}


def compare_reviews(latest: dict, previous: dict | None) -> dict:
    """최근 점검과 지난 점검의 차이. basis: brief(브리프가 기록한 변화) | computed(가정끼리 견줌) | none(첫 점검) |
    not_comparable(선정 논리가 달라 견주지 않음, diligent/review_basis.py)."""
    if previous is None:
        return {"basis": "none", "first": True, "changed": False, "direction": "first", "recommendation": None,
                "assumptions": [], "worse": 0, "better": 0, "other": 0}
    if "basis" in latest and "basis" in previous:
        ok, why = review_basis.comparable(latest["basis"], previous["basis"])
        if not ok:
            return not_comparable_change(why, previous)
    by_id = {a["id"]: a for a in latest.get("assumptions") or []}
    pr = latest.get("previous_review") or {}
    csl = latest.get("changes_since_last")
    items = []
    if csl is not None and pr.get("found") and pr.get("run_id") == previous["run_id"]:
        basis = "brief"
        for c in csl:
            a = by_id.get(c.get("assumption_id")) or {}
            if c.get("previous") == c.get("current"):
                continue
            items.append({"assumption_id": c.get("assumption_id"), "label": a.get("label"), "metric": a.get("metric"),
                          "statement": a.get("statement"), "previous": c.get("previous"), "current": c.get("current"),
                          "note": c.get("note") or None})
    else:
        basis = "computed"
        for cur, prev in match_assumptions(latest.get("assumptions") or [], previous.get("assumptions") or []):
            if prev and cur.get("status") and prev.get("status") and cur["status"] != prev["status"]:
                items.append({"assumption_id": cur["id"], "label": cur.get("label") or prev.get("label"),
                              "metric": cur.get("metric"), "statement": cur.get("statement"),
                              "previous": prev["status"], "current": cur["status"], "note": None})
    for it in items:
        it["direction"] = status_direction(it["previous"], it["current"])
    order = {"worse": 0, "better": 1, "changed": 2}  # 나빠진 것, 나아진 것, 그 밖의 변화(확인 불가가 낀 것) 순
    items.sort(key=lambda it: (order.get(it["direction"], 3), -STATUS_RANK.get(it["current"], -1)))
    rec_prev, rec_cur = previous.get("recommendation"), latest.get("recommendation")
    rec = {"previous": rec_prev, "current": rec_cur, "changed": bool(rec_prev and rec_cur and rec_prev != rec_cur),
           "direction": _rec_direction(rec_prev, rec_cur)}
    worse = sum(1 for it in items if it["direction"] == "worse")
    better = sum(1 for it in items if it["direction"] == "better")
    other = len(items) - worse - better
    if rec["changed"]:
        direction = rec["direction"]
    elif worse and better:
        direction = "mixed"
    elif worse:
        direction = "worse"
    elif better:
        direction = "better"
    elif other:
        direction = "changed"
    else:
        direction = "same"
    return {"basis": basis, "first": False, "changed": bool(items or rec["changed"]), "direction": direction,
            "recommendation": rec, "assumptions": items, "worse": worse, "better": better, "other": other}


# ---------------------------------------------------------------- 13F 제출 기한·신선도
def _qend(y: int, m: int) -> date:
    return date(y, m, 31 if m in (3, 12) else 30)


def quarter_end(d: date) -> date:
    """d 가 속한 분기의 말일"""
    return _qend(d.year, ((d.month - 1) // 3 + 1) * 3)


def next_quarter_end(q: date) -> date:
    return _qend(q.year + 1, 3) if q.month == 12 else _qend(q.year, q.month + 3)


def prev_quarter_end(q: date) -> date:
    return _qend(q.year - 1, 12) if q.month == 3 else _qend(q.year, q.month - 3)


def last_due_period(today: date) -> date:
    """제출 기한이 이미 지난(오늘보다 앞선) 분기 가운데 가장 최근 분기말."""
    q = quarter_end(today)
    while edgar.filing_deadline(q) >= today:
        q = prev_quarter_end(q)
    return q


def filing_schedule(today: date | None = None) -> dict:
    """모든 운용사에 공통인 다음 13F 제출 기한: 기한이 오늘이거나 그 뒤인 가장 이른 분기(분기말 + 45일, 영업일 보정)."""
    today = today or date.today()
    q = next_quarter_end(last_due_period(today))
    d = edgar.filing_deadline(q)
    return {"period": q.isoformat(), "deadline": d.isoformat(), "days_left": (d - today).days, "quarter_closed": q < today}


def filing_state(filings: list, today: date | None = None) -> dict:
    """13F 공시 목록 → 보유내역이 있는 가장 최근 분기, 그 제출일, 이 운용사의 다음 제출 기한, 기한을 넘긴 미제출 분기."""
    today = today or date.today()
    quarters = edgar.select_quarter_filings(filings)
    reported = [(p, q) for p, q in quarters.items() if q["original"] is not None or q["amendments"]]
    filed = {p for p, q in quarters.items() if q["original"] is not None or q["amendments"] or q["notice"] is not None}
    latest_period, latest = reported[0] if reported else (None, None)
    first = None
    if latest:
        first = latest["original"] or min(latest["amendments"], key=lambda f: (f.accepted or f.filing_date, f.accession))
    due = last_due_period(today)
    overdue = None
    if filed and due.isoformat() not in filed and not any(p > due.isoformat() for p in filed):
        dd = edgar.filing_deadline(due)
        overdue = {"period": due.isoformat(), "deadline": dd.isoformat(), "days_past": (today - dd).days}
    q = next_quarter_end(due)
    while q.isoformat() in filed:
        q = next_quarter_end(q)
    nd = edgar.filing_deadline(q)
    return {"latest_period": latest_period, "latest_filed": first.filing_date if first else None,
            "latest_form": first.form if first else None, "periods": [p for p, _ in reported],
            "next_due": {"period": q.isoformat(), "deadline": nd.isoformat(), "days_left": (nd - today).days},
            "overdue": overdue}


def with_review(state: dict, reviewed_period: str | None) -> dict:
    """공시 상태에 '지난 점검 뒤에 나온 분기'를 더한다(화면에 보낼 모양)."""
    newer = [p for p in state.get("periods") or [] if reviewed_period and p > reviewed_period]
    out = {k: v for k, v in state.items() if k != "periods"}
    out.update(reviewed_period=reviewed_period, new_filing=bool(newer), newer_periods=newer[:8])
    return out


FRESH_TTL_S = 3600  # 한 시간 동안 다시 묻지 않는다
STALE_TTL_S = 300  # 저장본으로 답한 경우는 5분 뒤 다시 시도
_FRESH: dict[tuple[bool, int], dict] = {}  # (가상 여부, CIK) → {"at", "ttl", "state"}
_INFLIGHT: dict[tuple[bool, int], asyncio.Task] = {}
_CLIENTS: dict[str, SecClient] = {}


def cached_state(key: tuple[bool, int]) -> dict | None:
    hit = _FRESH.get(key)
    if hit and time.monotonic() - hit["at"] < hit["ttl"]:
        return hit["state"]
    return None


def peek_state(key: tuple) -> dict | None:
    """저장해 둔 신선도(저장 기한이 지났어도). 확인 시각(checked_at)과 상태(status)가 함께 실린다. 운용사 현황의 첫 응답은 이것으로
    채우고, 새 값은 뒤에서 받아 둔다(FreshnessRefresher, serve.py 가 켠다)."""
    hit = _FRESH.get(key)
    return hit["state"] if hit else None


def _stale_answer(key: tuple) -> dict | None:
    """뒤에서 새로 받아 두는 작업(FreshnessRefresher)이 돌고 있으면 기한이 지난 값으로 바로 답하고 새로 받게 깨운다."""
    if _REFRESHER is None:
        return None
    old = peek_state(key)
    _REFRESHER.nudge()
    return old


def _remember(key: tuple[bool, int], state: dict) -> None:
    ttl = FRESH_TTL_S if state.get("status") == "ok" else STALE_TTL_S if state.get("status") == "stale" else 60
    _FRESH[key] = {"at": time.monotonic(), "ttl": ttl, "state": state}


def _sec_client(offline: bool = False) -> SecClient:
    """신선도 확인 전용 SEC 클라이언트. 실행 중인 점검과 합쳐도 초당 10회를 넘지 않게 간격을 넓게 둔다."""
    name = "offline" if offline else "live"
    if name not in _CLIENTS:
        _CLIENTS[name] = SecClient(offline=True) if offline else SecClient(
            timeout=float(os.environ.get("DILIGENT_FRESHNESS_HTTP_TIMEOUT", "4")), min_interval=0.5)
    return _CLIENTS[name]


class _Fixed:
    """edgar.list_13f_filings 가 부르는 client 자리: 이미 받은 응답을 그대로 돌려준다(파싱 규칙을 한 곳에 둔다)."""

    def __init__(self, fetched):
        self.fetched = fetched

    def get(self, url, **_):
        return self.fetched


def _sec_state(cik: int, today: date | None, *, stored_only: bool = False) -> dict:
    """EDGAR 최신 공시 목록(stored_only 면 저장해 둔 목록)으로 공시 상태를 만든다. 둘 다 없으면 status=unavailable."""
    url = edgar.SUBMISSIONS.format(cik=cik)
    fetched, status = None, "stale"
    if not stored_only:
        client = _sec_client()
        try:
            fetched = client.get(url, refresh=not client.offline)
            status = "stale" if fetched.from_cache else "ok"
        except Exception:  # 네트워크·정책 차단 → 저장본으로
            fetched = None
    if fetched is None:
        try:
            fetched = _sec_client(offline=True).get(url)
        except Exception:
            return {"status": "unavailable", "source": "sec", "checked_at": None}
    try:
        filings = edgar.list_13f_filings(_Fixed(fetched), cik)
    except (KeyError, ValueError, TypeError):
        return {"status": "unavailable", "source": "sec", "checked_at": None}
    return {**filing_state(filings, today), "status": status, "source": "sec", "checked_at": fetched.fetched_at}


def _fixture_state(cik: int, fixture_dir: str | Path, today: date | None) -> dict:
    from .sources import FixtureSource

    try:
        src = FixtureSource(fixture_dir)
        filings = src.list_13f_filings(cik)
    except (OSError, ValueError, KeyError, TypeError):
        return {"status": "unavailable", "source": "fixture", "checked_at": None}
    return {**filing_state(filings, today), "status": "ok", "source": "fixture", "checked_at": src.m.get("generated_at")}


def _fetch_state(key: tuple[bool, int], fixture_dir, today) -> dict:
    synthetic, cik = key
    state = _fixture_state(cik, fixture_dir, today) if synthetic else _sec_state(cik, today)
    _remember(key, state)
    return state


async def freshness(cik: int, synthetic: bool, reviewed_period: str | None, *, fixture_dir: str | Path,
                    budget_s: float | None = None, today: date | None = None) -> dict:
    """한 운용사의 13F 신선도. 한 시간 안에 확인한 값이 있으면 그대로, 없으면 EDGAR 에 묻되 budget_s 안에 답이 없으면
    저장해 둔 공시 목록으로 답한다(그동안 받던 응답은 끝나면 저장해 둔다)."""
    key = (bool(synthetic), int(cik))
    state = cached_state(key) or _stale_answer(key)
    if state is None:
        budget = budget_s if budget_s is not None else float(os.environ.get("DILIGENT_FRESHNESS_BUDGET_S", "5"))
        loop = asyncio.get_running_loop()
        task = _INFLIGHT.get(key)
        if task is None or task.done() or task.get_loop() is not loop:
            task = loop.create_task(asyncio.to_thread(_fetch_state, key, fixture_dir, today))
            _INFLIGHT[key] = task
            task.add_done_callback(lambda t, k=key: _INFLIGHT.pop(k, None) if _INFLIGHT.get(k) is t else None)
        try:
            state = await asyncio.wait_for(asyncio.shield(task), timeout=budget)
        except Exception:  # 시간 초과·예상하지 못한 오류 → 저장본
            state = (await asyncio.to_thread(_sec_state, key[1], today, stored_only=True) if not synthetic
                     else {"status": "unavailable", "source": "fixture", "checked_at": None})
    return with_review(state, reviewed_period)


# ---------------------------------------------------------------- 펀드: N-PORT 공개 공시 신선도
NPORT_RULE = ("N-PORT는 회계 분기 셋째 달 보고서만 공개됩니다. 분기말 뒤 60일 안에 제출하고(그날이 주말·미국 연방 공휴일이면 "
              "다음 영업일), 다음 공개 예정일은 다음 회계 분기말에 이 기한을 적용한 날입니다.")
FUND_PERIODS_MAX = 4  # 보고 기준일을 알아내는 최근 원본 공시(NPORT-P) 수
_PERIOD_BY_ACC: dict[str, str] = {}  # 접수번호 → 보고 기준일(공시 색인에서 읽은 값. 바뀌지 않는다)


def fund_key(synthetic: bool, series_id: str) -> tuple[bool, str]:
    return (bool(synthetic), f"fund:{series_id}")


def _month_end_after(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    return date(d.year + y, m + 1, calendar.monthrange(d.year + y, m + 1)[1])


def fund_filing_state(periods: dict[str, str], today: date | None = None) -> dict:
    """N-PORT 공개 공시(보고 기준일 → 제출일) → 가장 최근 공개 분기, 다음 공개 예정(다음 회계 분기말 + 60일, 영업일 보정),
    공개 기한이 지났는데 나오지 않은 분기. 회계 분기는 가장 최근 보고 기준일에서 석 달씩 센다(NPORT_RULE)."""
    from .fund_source import nport_deadline

    today = today or date.today()
    ps = sorted(periods, reverse=True)
    out = {"kind": "nport", "rule": NPORT_RULE, "periods": ps, "latest_period": ps[0] if ps else None,
           "latest_filed": periods.get(ps[0]) if ps else None, "latest_form": "NPORT-P" if ps else None,
           "next_due": None, "overdue": None}
    if not ps:
        return out
    q = _month_end_after(date.fromisoformat(ps[0]), 3)
    while nport_deadline(q) < today:  # 기한이 지났는데 공개되지 않은 분기(처음 것만 알린다)
        if out["overdue"] is None:
            d = nport_deadline(q)
            out["overdue"] = {"period": q.isoformat(), "deadline": d.isoformat(), "days_past": (today - d).days}
        q = _month_end_after(q, 3)
    d = nport_deadline(q)
    out["next_due"] = {"period": q.isoformat(), "deadline": d.isoformat(), "days_left": (d - today).days}
    return out


def _fund_unavailable(source: str) -> dict:
    return {"kind": "nport", "rule": NPORT_RULE, "status": "unavailable", "source": source, "checked_at": None}


def _fund_sec_state(series_id: str, today: date | None, reviewed: str | None = None, *, stored_only: bool = False) -> dict:
    """시리즈의 EDGAR 공시 목록(첫 쪽, stored_only 면 저장본)과 최근 원본 공시의 색인 쪽으로 N-PORT 신선도를 만든다.
    보고 기준일은 공시 목록에 없어 공시 색인(10KB 안팎)에서 읽는다. 보유 종목 원문은 받지 않는다."""
    from . import nport
    from .fund_source import filing_period

    url = nport.SERIES_FILINGS.format(key=series_id, form="NPORT-P", start=0)
    fetched, status, client = None, "stale", _sec_client(offline=True)
    if not stored_only:
        live = _sec_client()
        try:
            fetched = live.get(url, refresh=not live.offline)
            status, client = ("stale" if fetched.from_cache else "ok"), live
        except Exception:  # 네트워크·정책 차단 → 저장본
            fetched = None
    if fetched is None:
        try:
            fetched = _sec_client(offline=True).get(url)
        except Exception:
            return _fund_unavailable("sec")
    try:
        filings = nport.parse_filing_feed(fetched.text, series_id, ("NPORT-P",))
    except Exception:  # 목록을 읽지 못함
        return _fund_unavailable("sec")
    filings.sort(key=lambda f: (f.accepted or f.filing_date, f.accession), reverse=True)
    periods: dict[str, str] = {}
    for f in filings[:FUND_PERIODS_MAX]:
        p = _PERIOD_BY_ACC.get(f.accession)
        if p is None:
            for c in ([client] if client.offline else [client, _sec_client(offline=True)]):
                try:
                    p = filing_period(c, f)
                    break
                except Exception:  # 이 공시의 색인을 받지 못함 → 저장본으로, 그래도 없으면 건너뛴다
                    continue
        if not p:
            continue
        _PERIOD_BY_ACC[f.accession] = p
        periods[p] = min(periods.get(p) or f.filing_date, f.filing_date)
        if reviewed and p <= reviewed:
            break  # 지난 점검의 분기까지 왔으면 더 오래된 공시는 볼 필요가 없다
    return {**fund_filing_state(periods, today), "status": status, "source": "sec", "checked_at": fetched.fetched_at}


def _fund_fixture_state(series_id: str, fixture_dir: str | Path, today: date | None) -> dict:
    from .fund_source import FundSource

    try:
        src = FundSource.fixture(fixture_dir, series_id)
        periods: dict[str, str] = {}
        for f in src.nport_filings(series_id):
            if f.form == "NPORT-P":
                p = src.report(f).period_end
                periods[p] = min(periods.get(p) or f.filing_date, f.filing_date)
    except Exception:  # 가상 데이터에 이 펀드가 없음
        return _fund_unavailable("fixture")
    return {**fund_filing_state(periods, today), "status": "ok", "source": "fixture", "checked_at": None}


async def fund_freshness(series_id: str, synthetic: bool, reviewed_period: str | None, *, fixture_dir: str | Path,
                         budget_s: float | None = None, today: date | None = None) -> dict:
    """펀드 한 개의 N-PORT 신선도(freshness 와 같은 규칙: 한 시간 저장, budget_s 안에 답이 없으면 저장된 공시 목록으로)."""
    key = fund_key(synthetic, series_id)
    state = cached_state(key) or _stale_answer(key)
    if state is None:
        budget = budget_s if budget_s is not None else float(os.environ.get("DILIGENT_FRESHNESS_BUDGET_S", "5"))

        def fetch() -> dict:
            st = (_fund_fixture_state(series_id, fixture_dir, today) if synthetic
                  else _fund_sec_state(series_id, today, reviewed_period))
            _remember(key, st)
            return st

        loop = asyncio.get_running_loop()
        task = _INFLIGHT.get(key)
        if task is None or task.done() or task.get_loop() is not loop:
            task = loop.create_task(asyncio.to_thread(fetch))
            _INFLIGHT[key] = task
            task.add_done_callback(lambda t, k=key: _INFLIGHT.pop(k, None) if _INFLIGHT.get(k) is t else None)
        try:
            state = await asyncio.wait_for(asyncio.shield(task), timeout=budget)
        except Exception:  # 시간 초과·예상하지 못한 오류 → 저장본
            state = (await asyncio.to_thread(_fund_sec_state, series_id, today, reviewed_period, stored_only=True)
                     if not synthetic else _fund_unavailable("fixture"))
    return with_review(state, reviewed_period)


# ---------------------------------------------------------------- 화면 한 줄
def _signal(s: dict) -> dict:
    return {"id": s.get("id"), "headline": s.get("headline"), "redteam": s.get("redteam"), "direction": s.get("direction")}


def _top_signal(signals: list[dict], recommendation: str | None = None) -> dict | None:
    """가장 중요한 신호. 관찰대상·심층 점검 권고면 선정 논리와 어긋나는 신호 가운데 반대 측 반박에도 유지된 첫 신호(없으면 첫 어긋나는
    신호): 권고의 까닭을 보여 줄 자리에 뒷받침·판단 보류 신호가 오지 않게(화면 portfolio.js keySignal 과 같은 규칙).
    그 밖에는 반대 측 반박에도 유지된 첫 신호, 없으면 브리프의 첫 신호."""
    if recommendation in ("WATCH", "REVIEW"):
        contra = [s for s in signals if s.get("direction") == "CONTRADICTS"]
        pick = next((s for s in contra if s.get("redteam") == "UPHOLD"), contra[0] if contra else None)
        if pick:
            return pick
    return next((s for s in signals if s.get("redteam") == "UPHOLD"), signals[0] if signals else None)


def _run_ref(s: dict) -> dict:
    return {"run_id": s["run_id"], "created_at": s.get("created_at"), "as_of": s.get("as_of"),
            "period_old": s.get("period_old"), "period_new": s.get("period_new"),
            "recommendation": s.get("recommendation"), "counts": s.get("counts")}


def _severity(s: dict) -> int:
    c = s.get("counts") or {}
    return REC_RANK.get(s.get("recommendation"), 0) * 100 + (c.get("BROKEN") or 0) * 10 + (c.get("WEAKENED") or 0)


def _median(values: list[float]) -> float | None:
    vals = [v for v in values if isinstance(v, (int, float)) and v > 0]
    return float(statistics.median(vals)) if vals else None


def pick_previous(latest: dict, earlier: list[dict]) -> dict | None:
    """견줄 지난 점검: 최근 점검이 견준 점검(previous_review)이 같은 선정 논리면 그것, 아니면 같은 선정 논리로 한 가장 최근 점검
    (tools.Investigation.previous_context 와 같은 규칙). 같은 선정 논리로 한 점검이 없으면 가장 최근 점검을 돌려주고 compare_reviews 가
    견주지 않음(not_comparable)으로 낸다. 지난 점검이 없으면 None."""
    if not earlier:
        return None
    cur = latest.get("basis")

    def same(s: dict) -> bool:
        return cur is None or s.get("basis") is None or review_basis.comparable(cur, s["basis"])[0]

    pr = latest.get("previous_review") or {}
    if pr.get("found") and pr.get("comparable") is not False and pr.get("run_id") and pr["run_id"] != latest["run_id"]:
        hit = next((s for s in earlier if s["run_id"] == pr["run_id"]), None)
        if hit is not None and same(hit):
            return hit
    return next((s for s in earlier if same(s)), earlier[0])


def build_row(key: str, runs: list[dict], fallback_estimate: float) -> dict:
    latest = runs[0]
    previous = pick_previous(latest, runs[1:])
    change = compare_reviews(latest, previous)
    if change["basis"] == "not_comparable":
        previous = None  # 견주지 않은 점검은 '비교 대상'이 아니다(change.skipped 에 남긴다)
    signals = latest.get("signals") or []
    top = _top_signal(signals, latest.get("recommendation"))
    return {
        "key": key,
        "manager": latest.get("manager") or "",
        "legal_name": latest.get("legal_name"),
        "cik": latest.get("cik"), "crd": latest.get("crd"),
        # 펀드 모드 점검이면 mode='fund', 시리즈 ID, 펀드 이름·티커(cik 는 None, crd 는 N-CEN 의 투자자문사)
        "mode": latest.get("mode") or "manager", "series_id": latest.get("series_id"), "fund": latest.get("fund"),
        "synthetic": latest["synthetic"],
        "reviews": len(runs),
        "latest": {**_run_ref(latest), "headline": latest.get("headline"), "demo": bool(latest.get("demo")),
                   "assumptions": len(latest.get("assumptions") or []), "signals_total": len(signals),
                   "signals": [_signal(s) for s in signals[:TOP_SIGNALS]],
                   "top_signal": _signal(top) if top else None,
                   "assumptions_source": latest.get("assumptions_source"), "duration_s": latest.get("duration_s")},
        "previous": _run_ref(previous) if previous else None,
        # 점검 이력(기준일 순, 최신이 먼저). 과거 시점을 재현한 점검은 as_of(기준 시점)를 함께 보여 준다.
        "history": [{**_run_ref(s), "demo": bool(s.get("demo"))} for s in runs[:HISTORY]],
        "change": change,
        "severity": _severity(latest),
        "freshness": None,
        "estimate_s": round(_median([s.get("duration_s") for s in runs]) or fallback_estimate, 1),
        "running": None,
        "_names": {normalize_name(s.get("manager")) for s in runs} - {""},
    }


def sort_key(row: dict):
    """기본 정렬: 심각도(권고 → 훼손 수 → 약화 수), 그다음 변화(나빠짐 → 섞임 → 바뀜 → 나아짐 → 같음 → 첫 점검), 이름."""
    ch = row["change"]
    return (-row["severity"], -DIRECTION_RANK.get(ch["direction"], 0), -len(ch["assumptions"]), row["manager"].lower())


def build_rows(dirs: Iterable[Path]) -> list[dict]:
    groups = group_runs(load_summaries(dirs))
    fallback = _median([s.get("duration_s") for runs in groups.values() for s in runs]) or DEFAULT_ESTIMATE_S
    return sorted((build_row(k, runs, fallback) for k, runs in groups.items()), key=sort_key)


def find_row(dirs: Iterable[Path], *, cik: int | None = None, synthetic: bool | None = None,
             key: str | None = None, series_id: str | None = None) -> dict | None:
    for row in build_rows(dirs):
        if key is not None and row["key"] == key:
            return row
        same_kind = synthetic is None or row["synthetic"] == bool(synthetic)
        if cik is not None and row["cik"] == cik and same_kind:
            return row
        if series_id is not None and row.get("series_id") == series_id and same_kind:
            return row
    return None


def public_row(row: dict) -> dict:
    return {k: v for k, v in row.items() if not k.startswith("_")}


def build_portfolio(dirs: Iterable[Path], *, active: dict | None = None, today: date | None = None) -> dict:
    """GET /api/portfolio 의 본문. 네트워크를 부르지 않는다. 13F·N-PORT 신선도는 저장해 둔 값을 기한이 지났어도 싣는다(확인 시각과
    함께). 화면은 값이 없는 줄만 따로 묻는다. 뒤에서 새로 받아 두는 작업이 돌면 값이 없는 줄이 있을 때 깨운다(FreshnessRefresher)."""
    today = today or date.today()
    rows = build_rows(dirs)
    running = []
    for rid, rec in (active or {}).items():
        meta = getattr(rec, "meta", None) or {}
        running.append((normalize_name(meta.get("manager")), bool(meta.get("synthetic")), rid, meta.get("created_at"),
                        "fund" if meta.get("mode") == "fund" else "manager"))
    missing = False
    for row in rows:
        if row.get("mode") == "fund" and row.get("series_id"):
            st = peek_state(fund_key(row["synthetic"], row["series_id"]))
            if st is not None:
                row["freshness"] = with_review(st, row["latest"]["period_new"])
            missing = missing or st is None
        elif row["cik"]:
            st = peek_state((row["synthetic"], row["cik"]))
            if st is not None:
                row["freshness"] = with_review(st, row["latest"]["period_new"])
            missing = missing or st is None
        else:
            row["freshness"] = {"status": "unavailable", "source": None, "checked_at": None, "reviewed_period":
                                row["latest"]["period_new"], "new_filing": False, "newer_periods": [],
                                **({"kind": "nport", "rule": NPORT_RULE} if row.get("mode") == "fund" else {})}
        hit = next((r for r in running if r[0] and r[0] in row["_names"] and r[1] == row["synthetic"]
                    and r[4] == (row.get("mode") or "manager")), None)
        if hit:
            row["running"] = {"run_id": hit[2], "started_at": hit[3]}
    if missing and _REFRESHER is not None:
        _REFRESHER.nudge()
    real = [r for r in rows if not r["synthetic"]]
    funds = [r for r in real if r.get("mode") == "fund"]
    by_rec = {k: sum(1 for r in real if r["latest"]["recommendation"] == k) for k in ("REVIEW", "WATCH", "MAINTAIN")}
    by_rec["NONE"] = len(real) - sum(by_rec.values())
    return {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "managers": [public_row(r) for r in rows],
        # managers 는 운용사 행만, funds 는 펀드 행만 센다(둘 다 실데이터 점검). total = managers + funds
        "summary": {"managers": len(real) - len(funds), "funds": len(funds), "total": len(real),
                    "synthetic": len(rows) - len(real), "by_recommendation": by_rec,
                    "changed": sum(1 for r in real if r["change"]["changed"]),
                    "worse": sum(1 for r in real if r["change"]["direction"] in ("worse", "mixed")),
                    "new_filings": sum(1 for r in real if (r["freshness"] or {}).get("new_filing")),
                    "freshness_pending": sum(1 for r in real if r["freshness"] is None)},
        "schedule": filing_schedule(today),
    }


# ---------------------------------------------------------------- 신선도를 뒤에서 미리 받아 두기(serve.py 가 켠다)
_REFRESHER: FreshnessRefresher | None = None


def row_key(row: dict) -> tuple | None:
    """현황 한 줄의 신선도 열쇠(운용사: (가상 여부, CIK), 펀드: fund_key). 신선도를 볼 수 없는 줄은 None."""
    if row.get("mode") == "fund" and row.get("series_id"):
        return fund_key(row["synthetic"], row["series_id"])
    if row.get("cik"):
        return (bool(row["synthetic"]), int(row["cik"]))
    return None


def refresh_row(row: dict, *, fixture_dir, fund_fixture_dir, stored_only: bool = False,
                today: date | None = None) -> dict | None:
    """한 줄의 신선도를 받아 저장해 두고 돌려준다. stored_only: 네트워크 없이 저장해 둔 공시 목록만 읽는다(저장본도 없으면 남기지
    않고 None). 펀드 줄은 지난 점검 분기까지만 거슬러 본다(fund_freshness 와 같다)."""
    key = row_key(row)
    if key is None:
        return None
    reviewed = (row.get("latest") or {}).get("period_new")
    if row.get("mode") == "fund" and row.get("series_id"):
        series = row["series_id"]
        st = (_fund_fixture_state(series, fund_fixture_dir, today) if row["synthetic"]
              else _fund_sec_state(series, today, reviewed, stored_only=stored_only))
    else:
        st = (_fixture_state(row["cik"], fixture_dir, today) if row["synthetic"]
              else _sec_state(row["cik"], today, stored_only=stored_only))
    if stored_only and st.get("status") == "unavailable":
        return None
    _remember(key, st)
    return st


class FreshnessRefresher:
    """운용사 현황의 13F·N-PORT 신선도를 뒤에서 받아 둔다. 그래서 GET /api/portfolio 의 첫 응답이 저장해 둔 값으로 모든 줄을 채우고
    (화면이 줄마다 따로 묻지 않는다), 기한이 지나기 전에 새 값으로 바뀐다.
    - 켤 때: 메모리에 값이 없는 줄은 저장해 둔 공시 목록(디스크)으로 먼저 채운다(네트워크 없음).
    - 그다음 interval_s 마다(또는 깨우면): 값이 없거나 다음 차례 전에 기한이 지나는 줄을 SEC 에서 새로 받는다(SecClient 간격 규칙을
      그대로 따른다)."""

    def __init__(self, dirs_fn: Callable[[], Iterable[Path]], *, fixture_dir, fund_fixture_dir, interval_s: float = 600.0):
        self.dirs_fn, self.fixture_dir, self.fund_fixture_dir = dirs_fn, fixture_dir, fund_fixture_dir
        self.interval_s = float(interval_s)
        self._wake = threading.Event()
        self.rounds = 0

    def nudge(self) -> None:
        self._wake.set()

    def due(self, rows: list[dict]) -> list[dict]:
        now = time.monotonic()
        out = []
        for row in rows:
            key = row_key(row)
            hit = _FRESH.get(key) if key else None
            if key and (hit is None or now - hit["at"] >= hit["ttl"] - self.interval_s):
                out.append(row)
        return out

    def run_once(self, *, prime: bool = False) -> int:
        """한 차례: prime 이면 값이 없는 줄을 저장본으로 먼저 채우고, 새로 받을 차례인 줄을 받는다. 받은 줄 수를 돌려준다."""
        rows = build_rows(self.dirs_fn())
        kw = {"fixture_dir": self.fixture_dir, "fund_fixture_dir": self.fund_fixture_dir}
        if prime:
            for row in rows:
                key = row_key(row)
                if key and key not in _FRESH:
                    try:
                        refresh_row(row, stored_only=True, **kw)
                    except Exception:  # noqa: BLE001 - 저장본을 못 읽으면 네트워크로 받는다
                        pass
        n = 0
        for row in self.due(rows):
            try:
                refresh_row(row, **kw)
                n += 1
            except Exception:  # noqa: BLE001 - 한 줄이 실패해도 다음 줄은 받는다
                logging.getLogger("diligent.portfolio").warning("신선도를 받지 못함: %s", row.get("key"), exc_info=True)
        self.rounds += 1
        return n

    def _run(self) -> None:
        prime = True
        while True:
            try:
                self.run_once(prime=prime)
            except Exception:  # noqa: BLE001
                logging.getLogger("diligent.portfolio").exception("신선도 미리 받기 실패")
            prime = False
            self._wake.wait(self.interval_s)
            self._wake.clear()

    def start(self) -> FreshnessRefresher:
        threading.Thread(target=self._run, name="freshness", daemon=True).start()
        return self


def start_refresher(dirs_fn: Callable[[], Iterable[Path]], **kw) -> FreshnessRefresher:
    """신선도를 뒤에서 받아 두는 작업을 한 번만 켠다(serve.py). 켜 두면 신선도 요청이 기한 지난 값으로 바로 답하고 새로 받게 깨운다."""
    global _REFRESHER
    if _REFRESHER is None:
        _REFRESHER = FreshnessRefresher(dirs_fn, **kw).start()
    return _REFRESHER
