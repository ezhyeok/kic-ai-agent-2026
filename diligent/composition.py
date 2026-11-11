"""펀드 모드 '구성 변화와 기여 종목': 두 N-PORT 공시 분기말 보유 종목을 견줘 새로 편입·편출된 종목, 계속 보유한 종목의 비중 변화,
그 기간 수익률에 가장 크게 더하고 뺀 종목을 코드가 정리한다. 숫자는 모두 두 공시(SEC N-PORT)에서 나오고, 화면에 보일 한국어 문장도
그 숫자만 옮겨 쓴다(fund_review 가 grounding 으로 대조한 문장만 화면에 낸다).

정의(직전 공시 a → 이번 공시 b, 주식 보유액은 analytics.equity_book 기준: 보통주·우선주·다른 등록 펀드, 옵션·채권·현금성 제외)
- 발행인: CUSIP 앞 6자리(analytics.issuer_code). 같은 회사의 주식 종류(예: Alphabet A·C)는 한 종목으로 합친다. CUSIP 이 없어
  '~' 대체 키를 쓴 종목은 합치지 않는다. 이름은 보유액이 가장 큰 주식 종류를 따른다.
- 편입: a 에 그 발행인의 주식이 하나도 없고 b 에 있는 것. 비중 = b 의 주식 보유액 대비.
- 편출: a 에 있고 b 에 하나도 없는 것. 비중 = a 의 주식 보유액 대비.
- 종목코드 변경 의심: 편입 하나와 편출 하나가 회사 이름(법인 접미사를 뗀 것)이 같고 보유액이 0.5~2배 안이면, 사고판 것이 아니라
  종목코드·법인 형태가 바뀐 것으로 보고 편입·편출로 세지 않는다(따로 적는다). 같은 발행인 코드 안에서 CUSIP 만 바뀐 것은 이미 한
  종목으로 합쳐진다.
- 비중 0.005% 미만(소수 둘째 자리 %로 0.00%)인 편입·편출 항목(권리·잔여 증권 등)은 목록과 개수에서 빼고 수만 적는다.
- 비중 변화: 두 공시 모두 보유한 발행인의 (b 비중 − a 비중). 원인은 그 발행인의 주가 효과와 매매 효과(analytics.compare) 가운데
  절댓값이 큰 쪽이다. 종목코드가 바뀐 주식 종류가 섞이면 원인을 적지 않는다.
- 기여도: performance.quarter_performance 의 발행인 기여도(a 비중 × 두 공시 사이 가격 수익률, 보수 차감 전 추정). 두 공시 모두
  보유한 종목만 계산에 들어간다.
- 공개 지연: 각 공시의 원본(NPORT-P) 제출일 − 보고 기준일. 다음 공시는 보고 기준일 + 3개월의 말일, 그 제출 기한은 + 60일
  (fund_source.nport_deadline).
"""

from __future__ import annotations

import re
from datetime import date

from . import labels as L
from .analytics import issuer_code
from .fund_source import nport_deadline
from .nport import month_end

TOP_LIST = 10  # 편입·편출 목록에 싣는 발행인 수(근거 data). 전체 목록은 display 에 있다
TOP_MOVERS = 5  # 비중 증가·감소, 기여·부진 상위 수
LINE_NAMES = 3  # 화면 문장에 이름을 적는 종목 수
MIN_WEIGHT = 0.00005  # 이보다 작은 편입·편출 항목은 목록·개수에서 뺀다
CODE_CHANGE_RATIO = (0.5, 2.0)  # 종목코드 변경으로 볼 보유액 비율(이번 ÷ 직전)
LAG_FILINGS = 8  # 공개 지연을 셀 최근 원본 공시 수
BASIS = "발행인 기준(같은 회사의 주식 종류 합산), 비중은 각 공시의 펀드 주식 보유액 대비"
CAUSE_LABELS = {"price": "주가 움직임", "trade": "보유 주식 수 변화"}
_SUFFIX_WORDS = {"INC", "INCORPORATED", "CORP", "CORPORATION", "CO", "COMPANY", "LTD", "LIMITED", "PLC", "NV", "SA", "AG", "LLC",
                 "LP", "THE", "HOLDINGS", "HOLDING", "GROUP", "DEL", "NEW", "CL", "CLASS", "A", "B", "C", "COM"}


def _r(x, n: int = 6):
    return None if x is None else round(float(x), n)


def _core(name: str) -> str:
    """법인 접미사·주식 종류 표시를 뗀 회사 이름(종목코드 변경을 찾을 때만 쓴다). 'Carnival Corp Ltd' → 'CARNIVAL'."""
    words = re.sub(r"[^A-Z0-9 ]", " ", (name or "").upper()).split()
    while words and words[-1] in _SUFFIX_WORDS:
        words.pop()
    if words and words[0] == "THE":
        words = words[1:]
    return "".join(words)


# ---------------------------------------------------------------- 이름·티커(화면과 문장에 같은 이름을 쓴다)
def display_name(issuer: str, official: str | None = None) -> str:
    """보이는 이름: SEC 회사 이름이 대소문자가 섞인 공식 표기면 그것, 아니면 공시 이름을 읽기 좋게(법인 접미사를 뗀 짧은 이름).
    'Campbell's Company/The' 처럼 정관사를 뒤에 붙인 이름은 그 꼬리를 뗀다."""
    base = official if official and re.search(r"[a-z]", official) and not re.search(r"[a-z]", issuer or "") else issuer
    base = re.sub(r"\s*[/,]\s*the\s*$", "", base or "", flags=re.I)
    base = re.sub(r"[\s-]+(?:CL|CLASS|SER|SERIES)\.?\s*[A-Z]\s*$", "", base, flags=re.I)  # 'ALPHABET INC-CL A' → 'ALPHABET INC'
    return L.issuer_name(base) or L.issuer_full(issuer) or issuer


def line_name(item: dict) -> str:
    """문장에 쓰는 이름. 짧은 이름에 숫자가 있으면('3M') 숫자로 읽히지 않게 공시 이름 전체(법인 접미사 포함)를 쓴다."""
    name = item.get("name") or item.get("issuer") or ""
    return name if not re.search(r"\d", name) else (L.issuer_full(item.get("issuer") or "") or name)


def security_names(smap) -> tuple[dict, dict]:
    """SectorMap → (CUSIP → 티커, CUSIP → SEC 회사 이름). 업종 자료가 없으면 빈 표."""
    tickers, company = {}, {}
    for cusip, info in (getattr(smap, "securities", None) or {}).items():
        if getattr(info, "ticker", None):
            tickers[cusip] = info.ticker
        if getattr(info, "company", None):
            company[cusip] = info.company
    return tickers, company


# ---------------------------------------------------------------- 발행인 단위 변화
def issuer_groups(rows: list[dict]) -> list[dict]:
    """analytics.compare 의 종목 행 → 발행인 단위(주식 종류 합산). 이름은 보유액이 가장 큰 행(이번 공시에만 있으면 이번 보유액)."""
    groups: dict[str, dict] = {}
    for r in rows:
        cusip = r["cusip"]
        key = cusip if cusip.startswith("~") else (r.get("issuer_code") or issuer_code(cusip))
        g = groups.setdefault(key, {"code": key, "rows": [], "value_old": 0.0, "value_new": 0.0, "weight_old": 0.0,
                                    "weight_new": 0.0, "price_effect": 0.0, "trade_effect": 0.0})
        g["rows"].append(r)
        g["value_old"] += r["value_old_usd"]
        g["value_new"] += r["value_new_usd"]
        g["weight_old"] += r["weight_old"]
        g["weight_new"] += r["weight_new"]
        g["price_effect"] += r["price_effect_usd"]
        g["trade_effect"] += r["trade_effect_usd"]
    out = []
    for g in groups.values():
        lead = max(g["rows"], key=lambda r: (max(r["value_old_usd"], r["value_new_usd"]), r["cusip"]))
        g["issuer"] = lead["issuer"]
        g["cusips"] = [r["cusip"] for r in sorted(g["rows"], key=lambda r: -max(r["value_old_usd"], r["value_new_usd"]))]
        g["status"] = "new" if g["value_old"] <= 0 else "exited" if g["value_new"] <= 0 else "held"
        g["code_changed"] = any(r.get("identifier_change_suspect") for r in g["rows"])
        g["split_adjusted"] = any(r.get("split_adjusted") for r in g["rows"])
        out.append(g)
    return out


def _pair_code_changes(added: list[dict], removed: list[dict]) -> list[tuple[dict, dict]]:
    """회사 이름이 같고 보유액이 비슷한 편입·편출 짝(종목코드·법인 형태 변경으로 본다)."""
    lo, hi = CODE_CHANGE_RATIO
    pairs, used = [], set()
    for n in sorted(added, key=lambda g: -g["value_new"]):
        core = _core(n["issuer"])
        if not core:
            continue
        for x in sorted(removed, key=lambda g: -g["value_old"]):
            if id(x) in used or _core(x["issuer"]) != core or not x["value_old"]:
                continue
            if lo <= n["value_new"] / x["value_old"] <= hi:
                pairs.append((n, x))
                used.add(id(x))
                break
    return pairs


def build(cmp: dict, raw_perf: dict | None, *, eo: str, en: str, smap=None, series_id: str | None = None,
          quarters: dict | None = None) -> tuple[dict, dict]:
    """두 공시의 비교(analytics.compare) + 보유 종목 기준 수익률(performance.quarter_performance) → (근거 data, 화면 display).

    eo·en: 직전·이번 공시 N-PORT 보유내역 근거 ID(항목마다 인용한다). quarters: fund_review.group_nport_filings 결과(공개 지연 계산용)."""
    old, new = cmp["period_old"], cmp["period_new"]
    tickers, company = security_names(smap)

    def ident(g: dict) -> dict:
        cusip = next((c for c in g["cusips"] if c in tickers), None)
        official = next((company[c] for c in g["cusips"] if c in company), None)
        return {"issuer": g["issuer"], "name": display_name(g["issuer"], official), "ticker": tickers.get(cusip) if cusip else None}

    groups = issuer_groups(cmp["_rows"])
    added_all = [g for g in groups if g["status"] == "new"]
    removed_all = [g for g in groups if g["status"] == "exited"]
    pairs = _pair_code_changes(added_all, removed_all)
    paired = {id(g) for p in pairs for g in p}
    tiny_added = [g for g in added_all if id(g) not in paired and g["weight_new"] < MIN_WEIGHT]
    tiny_removed = [g for g in removed_all if id(g) not in paired and g["weight_old"] < MIN_WEIGHT]
    skip = paired | {id(g) for g in tiny_added + tiny_removed}
    added = sorted((g for g in added_all if id(g) not in skip), key=lambda g: (-g["weight_new"], g["code"]))
    removed = sorted((g for g in removed_all if id(g) not in skip), key=lambda g: (-g["weight_old"], g["code"]))
    held = [g for g in groups if g["status"] == "held"]
    for g in held:
        g["change"] = g["weight_new"] - g["weight_old"]

    def add_row(g):
        return {**ident(g), "weight_new": _r(g["weight_new"]), "evidence_ids": [en]}

    def rem_row(g):
        return {**ident(g), "weight_old": _r(g["weight_old"]), "evidence_ids": [eo]}

    def move_row(g):
        cause = None if g["code_changed"] else ("trade" if abs(g["trade_effect"]) > abs(g["price_effect"]) else "price")
        return {**ident(g), "weight_old": _r(g["weight_old"]), "weight_new": _r(g["weight_new"]),
                "weight_change_pp": _r(g["change"]), "cause": CAUSE_LABELS.get(cause) if cause else None,
                "evidence_ids": [eo, en]}

    ups = sorted((g for g in held if g["change"] > 0), key=lambda g: (-g["change"], g["code"]))[:TOP_MOVERS]
    downs = sorted((g for g in held if g["change"] < 0), key=lambda g: (g["change"], g["code"]))[:TOP_MOVERS]
    months = _months_between(old, new)
    data = {
        "series_id": series_id, "period_old": old, "period_new": new, "months": months, "basis": BASIS,
        "n_issuers_old": sum(1 for g in groups if g["value_old"] > 0),
        "n_issuers_new": sum(1 for g in groups if g["value_new"] > 0),
        "added_count": len(added), "added_weight_total": _r(sum(g["weight_new"] for g in added)),
        "removed_count": len(removed), "removed_weight_total": _r(sum(g["weight_old"] for g in removed)),
        "added": [add_row(g) for g in added[:TOP_LIST]],
        "removed": [rem_row(g) for g in removed[:TOP_LIST]],
        "weight_increases": [move_row(g) for g in ups],
        "weight_decreases": [move_row(g) for g in downs],
        "code_changes": [{"issuer": n["issuer"], "name": ident(n)["name"], "issuer_before": x["issuer"],
                          "weight_old": _r(x["weight_old"]), "weight_new": _r(n["weight_new"]), "evidence_ids": [eo, en]}
                         for n, x in pairs],
        "tiny_items_excluded": len(tiny_added) + len(tiny_removed),
        # 종목코드(CUSIP) 단위로 센 수(분기 비교 근거의 신규 편입·전량 매도 수와 같은 기준): 주식 종류·종목코드 변경·권리 증권이 섞인다
        "securities_new": sum(1 for r in cmp["_rows"] if r["status"] == "new"),
        "securities_exited": sum(1 for r in cmp["_rows"] if r["status"] == "exited"),
        "contributors": _contributors(raw_perf, months, eo, en, ident_of=lambda g: _ident_perf(g, tickers, company)),
        "disclosure": disclosure_facts(quarters, new) if quarters else None,
        "notes": _notes(cmp, len(tiny_added) + len(tiny_removed), pairs),
    }
    display = {"added_all": [add_row(g) for g in added], "removed_all": [rem_row(g) for g in removed]}
    return data, display


def _ident_perf(g: dict, tickers: dict, company: dict) -> dict:
    official = next((company[c] for c in g.get("cusips") or [] if c in company), None)
    ticker = g.get("ticker") or next((tickers[c] for c in g.get("cusips") or [] if c in tickers), None)
    return {"issuer": g["issuer"], "name": display_name(g["issuer"], official), "ticker": ticker}


def _contributors(raw: dict | None, months: list[str], eo: str, en: str, *, ident_of) -> dict | None:
    if not raw or raw.get("covered_return") is None:
        return None

    def row(g):
        return {**ident_of(g), "weight_old": _r(g["weight_old"]), "return_pct": _r(g["return"], 4),
                "contribution_pp": _r(g["contribution"]), "evidence_ids": [eo, en]}

    return {"months": months, "measure": "두 공시 분기말 보유 종목으로 추정한 가격 수익률 기여도(보수 차감 전)",
            "covered_weight": _r(raw["covered_weight"], 4), "estimated_return_pct": _r(raw["covered_return"], 4),
            "top": [row(g) for g in raw.get("top_contributors") or []][:TOP_MOVERS],
            "bottom": [row(g) for g in raw.get("top_detractors") or []][:TOP_MOVERS],
            "note": "기여도 = 직전 공시 비중 × 두 공시 사이 그 종목의 가격 수익률. 두 공시 모두 보유한 종목만 계산에 들어가며 보수·배당·"
                    "분기 중 매매는 빠진다"}


def _months_between(old: str, new: str) -> list[str]:
    a = int(old[:4]) * 12 + int(old[5:7]) - 1
    b = int(new[:4]) * 12 + int(new[5:7]) - 1
    return [f"{(a + k) // 12:04d}-{(a + k) % 12 + 1:02d}" for k in range(1, b - a + 1)]


def _notes(cmp: dict, tiny: int, pairs: list) -> list[str]:
    out = ["편입·편출은 두 공시 분기말 보유 종목을 견준 결과다. 분기 중에 들어왔다 나간 종목은 보이지 않는다.",
           "개수는 회사(발행인) 기준이고 같은 회사의 주식 종류(예: A·C주)는 한 종목으로 센다. 종목코드 기준으로 센 신규 편입·전량 매도 "
           "수는 종목코드 변경, 주식 종류, 권리 증권이 섞여 이보다 많을 수 있다."]
    if pairs:
        out.append(f"회사 이름이 같고 보유액이 비슷한 편입·편출 {len(pairs)}쌍은 종목코드나 법인 형태가 바뀐 것으로 보고 편입·편출로 세지 "
                   "않았다.")
    if tiny:
        out.append(f"비중이 0.005% 미만인 편입·편출 항목 {tiny}개(권리·잔여 증권 등)는 목록과 개수에서 뺐다.")
    if cmp.get("quarters_apart", 1) != 1:
        out.append("바로 이어지는 두 공시가 아니어서 그사이 여러 분기의 변화가 한꺼번에 담겼다.")
    return out


# ---------------------------------------------------------------- 공개 지연(제출일 − 보고 기준일)
def _days(a: str, b: str) -> int:
    return (date.fromisoformat(b[:10]) - date.fromisoformat(a[:10])).days


def next_period(period: str) -> str:
    """다음 공시 분기의 보고 기준일(보고 기준일 + 3개월의 말일)."""
    y, m = int(period[:4]), int(period[5:7]) + 3
    y, m = y + (m - 1) // 12, (m - 1) % 12 + 1
    return month_end(f"{y:04d}-{m:02d}")


def disclosure_facts(quarters: dict, period_new: str) -> dict | None:
    """quarters: {보고 기준일: {"original": 공시, "amendments": [...]}} → 이번 공시와 최근 공시들의 공개 지연(일)과 다음 공시 기한."""
    info = quarters.get(period_new) or {}
    o = info.get("original")
    if o is None or not getattr(o, "filing_date", None):
        return None
    recent = [p for p in sorted(quarters) if p <= period_new and (quarters[p] or {}).get("original")][-LAG_FILINGS:]
    lags = [_days(p, quarters[p]["original"].filing_date) for p in recent]
    nxt = next_period(period_new)
    return {"period_new": period_new, "filing_date_new": o.filing_date, "lag_days_new": _days(period_new, o.filing_date),
            "lag_days_min": min(lags), "lag_days_max": max(lags), "filings_counted": len(lags),
            "next_period": nxt, "next_deadline": nport_deadline(nxt).isoformat(),
            "rule": "N-PORT 공개분은 회계 분기 셋째 달 말일 보유 종목이며 보고 기준일 + 60일 안에 제출된다"}


# ---------------------------------------------------------------- 화면 문장(숫자는 근거 data 의 값을 그대로 옮긴다)
def wpct(v) -> str:
    """비중: 소수 둘째 자리 %('0.79%')."""
    return L.pct(v, 2)


def ppx(v) -> str:
    """기여도·비중 변화: 소수 둘째 자리 %p('+2.36%p', '−0.35%p')."""
    return L.pp(v, 2)


def month_span(months: list[str]) -> str:
    """['2026-04', '2026-05', '2026-06'] → '2026년 4월~6월', 해가 다르면 '2025년 12월~2026년 2월'."""
    if not months:
        return ""
    a, b = months[0], months[-1]
    head = f"{a[:4]}년 {int(a[5:7])}월"
    if a == b:
        return head
    return f"{head}~{int(b[5:7])}월" if a[:4] == b[:4] else f"{head}~{b[:4]}년 {int(b[5:7])}월"


def period_phrase(data: dict) -> str:
    """기여도 문장의 기간: 한 분기면 '이번 분기(2026년 4월~6월)', 더 길면 '점검 구간(…)'."""
    months = data.get("months") or []
    return f"{'이번 분기' if len(months) <= 3 else '점검 구간'}({month_span(months)})"


def _names(items: list[dict], key: str, fmt) -> str:
    return ", ".join(f"{line_name(x)}({fmt(x[key])})" for x in items[:LINE_NAMES] if x.get(key) is not None)


def lines(data: dict) -> list[dict]:
    """구성 변화와 기여 종목을 담당자·개인 투자자가 읽는 문장으로. [{"key", "text"}]. 숫자는 data 의 값만 쓴다."""
    out = []
    span = f"두 공시({data['period_old']} → {data['period_new']}) 사이"
    na, nr = data.get("added_count") or 0, data.get("removed_count") or 0
    if na and nr:
        out.append({"key": "counts", "text": f"{span} 새로 편입된 종목은 {na}개, 편출된 종목은 {nr}개입니다. 편입 종목의 비중은 합계 "
                                             f"{wpct(data['added_weight_total'])}, 편출 종목의 직전 비중은 합계 "
                                             f"{wpct(data['removed_weight_total'])}입니다."})
    elif na:
        out.append({"key": "counts", "text": f"{span} 새로 편입된 종목은 {na}개(비중 합계 {wpct(data['added_weight_total'])})이고 "
                                             "편출된 종목은 없습니다."})
    elif nr:
        out.append({"key": "counts", "text": f"{span} 새로 편입된 종목은 없고 편출된 종목은 {nr}개(직전 비중 합계 "
                                             f"{wpct(data['removed_weight_total'])})입니다."})
    else:
        out.append({"key": "counts", "text": f"{span} 새로 편입되거나 편출된 종목은 없습니다."})
    if data.get("added"):
        out.append({"key": "added", "text": f"새로 편입된 종목 가운데 비중이 큰 것은 {_names(data['added'], 'weight_new', wpct)}입니다."})
    if data.get("removed"):
        out.append({"key": "removed",
                    "text": f"편출된 종목 가운데 직전 비중이 컸던 것은 {_names(data['removed'], 'weight_old', wpct)}입니다."})
    ups, downs = data.get("weight_increases") or [], data.get("weight_decreases") or []
    if ups and downs:
        out.append({"key": "moves", "text": f"계속 보유한 종목 가운데 비중이 가장 크게 늘어난 것은 {line_name(ups[0])}(비중 변화 "
                                            f"{ppx(ups[0]['weight_change_pp'])}), 가장 크게 줄어든 것은 {line_name(downs[0])}(비중 변화 "
                                            f"{ppx(downs[0]['weight_change_pp'])})입니다."})
    c = data.get("contributors") or {}
    if c.get("top"):
        out.append({"key": "contributors",
                    "text": f"{period_phrase(data)} 수익률에 가장 크게 더한 종목은 {_names(c['top'], 'contribution_pp', ppx)}입니다."})
    if c.get("bottom"):
        head = "가장 크게 뺀 종목은" if c.get("top") else f"{period_phrase(data)} 수익률에 더한 종목은 없고, 가장 크게 뺀 종목은"
        out.append({"key": "detractors", "text": f"{head} {_names(c['bottom'], 'contribution_pp', ppx)}입니다."})
    return out


def lag_line(data: dict) -> str | None:
    """공개 지연 한 줄(숫자는 data.disclosure 의 값)."""
    d = data.get("disclosure") or {}
    if not d.get("filing_date_new"):
        return None
    lag = d["lag_days_new"]
    about = "공개까지 약 두 달이 걸립니다" if 45 <= lag <= 75 else "공개까지 시간이 걸립니다"
    return (f"보유 종목은 분기말 기준이라 {about}: 이번 자료는 {d['period_new']} 기준으로 {d['filing_date_new']}에 공개됐고({lag}일 뒤), "
            "그 뒤의 편입·편출은 아직 반영되지 않았습니다.")
