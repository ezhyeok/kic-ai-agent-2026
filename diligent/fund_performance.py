"""펀드 모드 성과 분석: 펀드가 N-PORT 에 공시한 월간 총수익률을 벤치마크 지수 ETF 와 같은 달끼리 견주고, 두 공시 분기말 보유 종목으로
성과 요인(기여·부진 종목, 업종, 집중도, 벤치마크 대비 업종 배분·종목 선택 효과)을 추정한다. 숫자는 모두 코드가 만든다.

수익률(보수 차감 후, 공시 값)
- 월간 총수익률(N-PORT Item B.5, 클래스별, 분배금 재투자, 순자산가치 기준)을 이어 붙인 복리 수익률: (1+r1)…(1+rn) − 1.
- 점검 구간: period_old 다음 달부터 period_new 가 든 달까지. 최근 1년: 두 펀드 모두 공개된 마지막 달로 끝나는 12개월.
- 벤치마크 대비 차이 = 펀드 − 벤치마크(퍼센트포인트). 이긴 달 = 그달 펀드 수익률 > 벤치마크 수익률. 이긴 공시 분기도 같은 방식으로 센다.
- 벤치마크는 투자설명서가 비교 지수로 적은 지수를 따르는 지수 ETF(INDEX_ETFS), 찾지 못하면 performance.benchmark_config()(기본 IVV).

요인(보수 차감 전, 보유 종목으로 추정)
- performance.quarter_performance(두 공시 분기말 N-PORT 보유 종목, 업종은 diligent/sectors.py)를 그대로 쓴다. 두 분기 모두 보유한 주식의
  가격 수익률이라 보수·배당·분기 중 매매·현금·파생상품이 빠진다. 그래서 공시 수익률과의 차이(gap)를 함께 적는다.
- 집중도 기여: 직전 공시 분기말 비중 상위 10개 발행인의 기여도 합과 나머지의 기여도 합(둘을 더하면 추정 수익률 × 포착 비중).
- 업종 배분·종목 선택(브린슨-파첼): 벤치마크 지수 ETF 의 공개 보유 종목 기준일이 펀드의 두 공시 분기말과 같을 때(±7일)만 잰다.
  업종 비중 w 는 계산에 들어간(두 분기 모두 보유한) 부분의 직전 분기 비중을 100%로 다시 맞춘 값, 업종 수익률 r 은 그 부분의 가격 수익률,
  R 은 전체 추정 수익률이다. 배분 = Σ (w펀드 − w벤치) × (r벤치 − R벤치), 선택 = Σ w펀드 × (r펀드 − r벤치). 벤치마크에 없는 업종은
  r벤치 = R벤치 로 둔다. 배분 + 선택 = R펀드 − R벤치(추정끼리의 차이). 두 쪽 모두 업종을 찾은 비중이 80% 이상일 때만 잰다.
"""

from __future__ import annotations

import re
from datetime import date

from .sectors import UNCLASSIFIED_KEY

TOP_CONCENTRATION = 10
MIN_CLASSIFIED = 0.8
DATE_TOLERANCE_DAYS = 7
CHART_MONTHS = 24

# 투자설명서가 이름을 대는 비교 지수 → 그 지수를 따르는 지수 ETF(N-PORT 를 내는 등록 펀드)의 티커. 앞의 것부터 맞춘다.
INDEX_ETFS = (
    (r"S&P\s*500\s+Equal\s+Weight", "RSP", "S&P 500 Equal Weight Index"),
    (r"S&P\s*500\s+Growth", "IVW", "S&P 500 Growth Index"),
    (r"S&P\s*500\s+Value", "IVE", "S&P 500 Value Index"),
    (r"S&P\s*500", "IVV", "S&P 500 Index"),
    (r"S&P\s*Mid\s*Cap\s*400", "IJH", "S&P MidCap 400 Index"),
    (r"S&P\s*Small\s*Cap\s*600", "IJR", "S&P SmallCap 600 Index"),
    (r"Russell\s*1000\s*Growth", "IWF", "Russell 1000 Growth Index"),
    (r"Russell\s*1000\s*Value", "IWD", "Russell 1000 Value Index"),
    (r"Russell\s*1000", "IWB", "Russell 1000 Index"),
    (r"Russell\s*2000\s*Growth", "IWO", "Russell 2000 Growth Index"),
    (r"Russell\s*2000\s*Value", "IWN", "Russell 2000 Value Index"),
    (r"Russell\s*2000", "IWM", "Russell 2000 Index"),
    (r"Russell\s*3000", "IWV", "Russell 3000 Index"),
    (r"Russell\s*Mid\s*cap\s*Growth", "IWP", "Russell Midcap Growth Index"),
    (r"Russell\s*Mid\s*cap", "IWR", "Russell Midcap Index"),
    (r"MSCI\s*World", "URTH", "MSCI World Index"),
    (r"MSCI\s*EAFE", "EFA", "MSCI EAFE Index"),
    (r"MSCI\s*ACWI|MSCI\s*All\s*Country\s*World", "ACWI", "MSCI ACWI Index"),
    (r"MSCI\s*Emerging\s*Markets", "EEM", "MSCI Emerging Markets Index"),
    (r"CRSP\s*US\s*Large\s*Cap\s*Growth", "VUG", "CRSP US Large Cap Growth Index"),
    (r"CRSP\s*US\s*Total\s*Market", "VTI", "CRSP US Total Market Index"),
)
# 지수 ETF 티커 → 그 ETF 가 따르는 지수(벤치마크가 대상 펀드와 같은 지수를 따르는지 볼 때 쓴다)
INDEX_OF_TICKER = {ticker: label for _, ticker, label in INDEX_ETFS} | {
    "VOO": "S&P 500 Index", "SPYM": "S&P 500 Index", "QQQ": "Nasdaq-100 Index", "QQQM": "Nasdaq-100 Index"}
# 같은 지수를 따르는 다른 ETF(대상 펀드가 벤치마크 자신일 때 대신 견줄 ETF, 앞의 것부터). N-PORT 를 내는 등록 펀드만 둔다.
SAME_INDEX_PEERS = {"S&P 500 Index": ("IVV", "VOO", "SPYM"), "Nasdaq-100 Index": ("QQQM", "QQQ")}
# 공개 공시 이력이 짧은 펀드 → 같은 지수를 따르고 이력이 긴 ETF(QQQ 는 2025-12-31 보고 기준일부터 새 시리즈로 N-PORT 를 낸다)
LONGER_HISTORY = {"QQQ": ("QQQM", "Nasdaq-100 Index")}

# 투자설명서가 밝힌 추종 지수: 'seeks to track …', 'designed to track …', 'attempts to replicate …' 뒤에 나오는 지수 이름
_TRACK = re.compile(r"(?<!not\s)\b(?:seeks?|designed|attempts?|intends?|strives?|goal\s+is|objective\s+is)\s+to\s+"
                    r"(?:track|replicate|correspond|match)\b", re.I)
TRACKED_INDEXES = tuple((pat, label) for pat, _, label in INDEX_ETFS) + (
    (r"Standard\s*&\s*Poor['’]?s\s*500", "S&P 500 Index"),
    (r"Nasdaq[\s-]*100", "Nasdaq-100 Index"),
    (r"Dow\s+Jones\s+U\.?\s?S\.?\s+Dividend\s+100", "Dow Jones U.S. Dividend 100 Index"),
)
TRACK_WINDOW = 260


def tracked_index(text: str) -> str | None:
    """투자설명서의 투자목적·주요 투자전략 문구에서 펀드가 따르는 지수(아는 지수만). 지수를 따른다는 말이 없으면 None.

    'seeks to track the investment results of the S&P 500' → 'S&P 500 Index'. 그 말 뒤 TRACK_WINDOW 글자 안에서 가장 먼저 나오는
    지수 이름을 쓰고, 같은 자리에서 맞는 이름이 여럿이면 좁은 지수(S&P 500 Growth)가 넓은 지수(S&P 500)를 이긴다."""
    text = text or ""
    for m in _TRACK.finditer(text):
        window = text[m.end():m.end() + TRACK_WINDOW]
        best = None
        for order, (pat, label) in enumerate(TRACKED_INDEXES):
            hit = re.search(pat, window, re.I)
            if hit and (best is None or (hit.start(), order) < best[:2]):
                best = (hit.start(), order, label)
        if best:
            return best[2]
    return None


def tracking_gap(fund: dict[str, float], bench: dict[str, float], months: list[str]) -> dict | None:
    """같은 지수를 따르는 두 펀드의 달별 수익률 차이: 견준 달 수, 차이가 가장 컸던 달과 그 크기, 평균 크기(절댓값)."""
    both = [m for m in months if m in fund and m in bench]
    if not both:
        return None
    diffs = [(m, fund[m] - bench[m]) for m in both]
    month, worst = max(diffs, key=lambda x: (abs(x[1]), x[0]))
    return {"months_compared": len(both), "max_month": month, "max_abs_monthly_difference_pct": round(abs(worst), 6),
            "mean_abs_monthly_difference_pct": round(sum(abs(d) for _, d in diffs) / len(diffs), 6)}


_TABLE_HEAD = re.compile(r"average\s+annual\s+(?:total\s+)?returns", re.I)
_PERF_SECTION = re.compile(r"annual\s+total\s+returns|performance", re.I)
SCOPE_CHARS = 3000


def _r4(x, n: int = 4):
    return None if x is None else round(float(x), n)


# ---------------------------------------------------------------- 달·복리
def compound(rs: list[float]) -> float:
    g = 1.0
    for r in rs:
        g *= 1 + r
    return g - 1


def months_back(end_month: str, n: int) -> list[str]:
    """end_month(YYYY-MM)로 끝나는 n개월(오래된 순)."""
    y, m = int(end_month[:4]), int(end_month[5:7])
    out = []
    for k in range(n - 1, -1, -1):
        t = y * 12 + (m - 1) - k
        out.append(f"{t // 12:04d}-{t % 12 + 1:02d}")
    return out


def months_after(period_old: str, period_new: str) -> list[str]:
    """period_old 가 든 달 다음 달부터 period_new 가 든 달까지(오래된 순)."""
    a = int(period_old[:4]) * 12 + int(period_old[5:7]) - 1
    b = int(period_new[:4]) * 12 + int(period_new[5:7]) - 1
    return months_back(period_new[:7], b - a) if b > a else []


def window_returns(fund: dict[str, float], bench: dict[str, float], end_month: str, length: int = 12) -> dict | None:
    """end_month 로 끝나는 length 개월 누적 수익률(펀드는 모든 달이 있어야 함). 벤치마크가 모자라면 benchmark_return 은 None."""
    months = months_back(end_month, length)
    if any(m not in fund for m in months):
        return None
    f = compound([fund[m] for m in months])
    b = compound([bench[m] for m in months]) if all(m in bench for m in months) else None
    return {"start_month": months[0], "end_month": months[-1], "months": length, "fund_return": _r4(f),
            "benchmark_return": _r4(b), "difference": _r4(f - b) if b is not None else None}


def latest_common_window(fund: dict[str, float], bench: dict[str, float], end_month: str | None = None,
                         length: int = 12) -> dict | None:
    """end_month(없으면 펀드의 마지막 달) 이전에서 두 펀드 모두 length 개월이 이어지는 가장 늦은 구간."""
    months = sorted(m for m in fund if end_month is None or m <= end_month)
    for m in reversed(months):
        w = window_returns(fund, bench, m, length)
        if w and w["benchmark_return"] is not None:
            return w
    return None


# ---------------------------------------------------------------- 수익률 비교
def window_stats(fund: dict[str, float], bench: dict[str, float], months: list[str]) -> dict:
    """정해진 달들의 펀드·벤치마크 누적 수익률, 차이, 이긴 달 수. 벤치마크가 일부 달만 있으면 겹치는 달(common)로도 견준다."""
    both = [m for m in months if m in fund and m in bench]
    f_all = all(m in fund for m in months) and bool(months)
    b_all = all(m in bench for m in months) and bool(months)
    f = compound([fund[m] for m in months]) if f_all else None
    b = compound([bench[m] for m in months]) if b_all else None
    out = {"start_month": months[0] if months else None, "end_month": months[-1] if months else None, "months": len(months),
           "fund_return_pct": _r4(f), "benchmark_return_pct": _r4(b),
           "excess_return_pct": _r4(f - b) if f is not None and b is not None else None,
           "months_compared": len(both), "months_beat": sum(1 for m in both if fund[m] > bench[m]),
           "benchmark_missing_months": [m for m in months if m not in bench],
           "fund_missing_months": [m for m in months if m not in fund], "common": None}
    if both and len(both) < len(months):
        fc, bc = compound([fund[m] for m in both]), compound([bench[m] for m in both])
        out["common"] = {"start_month": both[0], "end_month": both[-1], "months": len(both), "fund_return_pct": _r4(fc),
                         "benchmark_return_pct": _r4(bc), "excess_return_pct": _r4(fc - bc)}
    return out


def returns_block(fund: dict[str, float], bench: dict[str, float], *, period_old: str, period_new: str,
                  fiscal_periods: list[str]) -> dict:
    """점검 구간(두 공시 분기 사이)과 최근 1년의 수익률 비교, 공시 분기별 비교와 이긴 횟수."""
    window = window_stats(fund, bench, months_after(period_old, period_new))
    common = latest_common_window(fund, bench)
    trailing = window_stats(fund, bench, months_back(common["end_month"], 12)) if common else None
    own = None
    if fund:
        last = max(fund)
        if trailing is None or trailing["end_month"] != last:
            own = window_stats(fund, bench, months_back(last, 12))
            own = own if own["fund_return_pct"] is not None else None
    quarters = []
    for p in sorted(fiscal_periods)[-4:]:
        a = int(p[:4]) * 12 + int(p[5:7]) - 1
        ms = [f"{(a - k) // 12:04d}-{(a - k) % 12 + 1:02d}" for k in (2, 1, 0)]
        s = window_stats(fund, bench, ms)
        if s["fund_return_pct"] is None:
            continue
        quarters.append({"period_end": p, "months": ms, "fund_return_pct": s["fund_return_pct"],
                         "benchmark_return_pct": s["benchmark_return_pct"], "excess_return_pct": s["excess_return_pct"],
                         "beat": None if s["excess_return_pct"] is None else s["excess_return_pct"] > 0})
    compared = [q for q in quarters if q["beat"] is not None]
    return {"window": window, "trailing_12m": trailing, "trailing_12m_fund_only": own, "fiscal_quarters": quarters,
            "quarters_compared": len(compared), "quarters_beat": sum(1 for q in compared if q["beat"])}


def growth_series(fund: dict[str, float], bench: dict[str, float], months: int = CHART_MONTHS) -> list[dict]:
    """화면 차트용: 최근 months 개월의 누적 성장(시작 전 = 1). 벤치마크가 없는 달부터는 벤치마크 값이 None."""
    if not fund:
        return []
    ms = [m for m in months_back(max(fund), months) if m in fund]
    rows, gf, gb, b_on = [], 1.0, 1.0, True
    for m in ms:
        gf *= 1 + fund[m]
        if b_on and m in bench:
            gb *= 1 + bench[m]
        else:
            b_on = False
        rows.append({"month": m, "fund_index": round(gf, 6), "benchmark_index": round(gb, 6) if b_on else None,
                     "fund_return": _r4(fund[m]), "benchmark_return": _r4(bench.get(m))})
    return rows


# ---------------------------------------------------------------- 요인
def concentration_block(raw: dict, top: int = TOP_CONCENTRATION) -> dict | None:
    """직전 공시 분기말 비중 상위 top 개 발행인(계산에 들어간 것)의 기여도와 나머지의 기여도."""
    issuers = sorted(raw.get("issuers") or [], key=lambda g: (-g["weight_old"], g["issuer_code"]))
    if not issuers:
        return None
    head, tail = issuers[:top], issuers[top:]
    w_head, w_tail = sum(g["weight_old"] for g in head), sum(g["weight_old"] for g in tail)
    c_head, c_tail = sum(g["contribution"] for g in head), sum(g["contribution"] for g in tail)
    return {"top_n": top, "top_weight_old": _r4(w_head), "top_contribution_pp": _r4(c_head),
            "top_return_pct": _r4(c_head / w_head) if w_head else None, "rest_weight_old": _r4(w_tail),
            "rest_contribution_pp": _r4(c_tail), "rest_return_pct": _r4(c_tail / w_tail) if w_tail else None,
            "issuers": [g["issuer"] for g in head]}


def _sector_weights(raw: dict) -> tuple[dict[str, dict], float]:
    """계산에 들어간 부분의 업종 비중(직전 분기, 합 1로 다시 맞춤)과 업종 수익률, 그리고 업종을 찾은 비중."""
    rows = [s for s in raw.get("sectors") or [] if s.get("covered_weight")]
    total = sum(s["covered_weight"] for s in rows)
    if not total:
        return {}, 0.0
    out = {s["sector_key"]: {"sector": s["sector"], "weight": s["covered_weight"] / total, "return": s["return"]} for s in rows}
    classified = sum(v["weight"] for k, v in out.items() if k != UNCLASSIFIED_KEY)
    return out, classified


def attribution_block(fund_raw: dict, bench_raw: dict | None, *, min_classified: float = MIN_CLASSIFIED,
                      unavailable: str | None = None) -> dict:
    """업종 배분·종목 선택 효과(브린슨-파첼, 모듈 설명 참고). 잴 수 없으면 available=False 와 이유."""
    if bench_raw is None:
        return {"available": False, "reason": unavailable or "벤치마크의 같은 기준일 보유 종목이 없어 재지 않음"}
    fw, f_cls = _sector_weights(fund_raw)
    bw, b_cls = _sector_weights(bench_raw)
    rf, rb = fund_raw.get("covered_return"), bench_raw.get("covered_return")
    if not fw or not bw or rf is None or rb is None:
        return {"available": False, "reason": "계산에 들어간 종목이 없어 재지 않음"}
    if f_cls < min_classified or b_cls < min_classified:
        return {"available": False, "classified_weight_fund": _r4(f_cls), "classified_weight_benchmark": _r4(b_cls),
                "reason": f"업종을 찾은 비중이 {int(min_classified * 100)}%에 못 미쳐(펀드 {f_cls * 100:.1f}%, 벤치마크 "
                          f"{b_cls * 100:.1f}%) 업종 배분·종목 선택 효과를 재지 않음"}
    rows = []
    for key in sorted(set(fw) | set(bw)):
        f, b = fw.get(key), bw.get(key)
        w_f, w_b = (f["weight"] if f else 0.0), (b["weight"] if b else 0.0)
        r_b = b["return"] if b and b["return"] is not None else rb
        r_f = f["return"] if f and f["return"] is not None else r_b
        alloc = (w_f - w_b) * (r_b - rb)
        sel = w_f * (r_f - r_b)
        rows.append({"sector_key": key, "sector": (f or b)["sector"], "fund_weight": _r4(w_f), "benchmark_weight": _r4(w_b),
                     "fund_return_pct": _r4(f["return"]) if f else None, "benchmark_return_pct": _r4(b["return"]) if b else None,
                     "allocation_pp": _r4(alloc), "selection_pp": _r4(sel), "_a": alloc, "_s": sel})
    a_sum, s_sum = sum(x["_a"] for x in rows), sum(x["_s"] for x in rows)
    rows.sort(key=lambda x: -abs(x["_a"] + x["_s"]))
    for x in rows:
        x.pop("_a")
        x.pop("_s")
    return {"available": True, "method": "브린슨-파첼(계산에 들어간 부분의 직전 공시 분기 업종 비중과 가격 수익률)",
            "fund_estimated_return_pct": _r4(rf), "benchmark_estimated_return_pct": _r4(rb),
            "estimated_excess_pp": _r4(rf - rb), "allocation_pp": _r4(a_sum), "selection_pp": _r4(s_sum),
            "classified_weight_fund": _r4(f_cls), "classified_weight_benchmark": _r4(b_cls), "by_sector": rows}


def match_period(periods: list[str], target: str, tolerance_days: int = DATE_TOLERANCE_DAYS) -> str | None:
    """target 과 tolerance_days 안에 있는 보고 기준일(가장 가까운 것)."""
    t = date.fromisoformat(target)
    best = min(periods, key=lambda p: abs((date.fromisoformat(p) - t).days), default=None)
    return best if best is not None and abs((date.fromisoformat(best) - t).days) <= tolerance_days else None


# ---------------------------------------------------------------- 투자설명서의 비교 지수
def index_etf(name: str) -> tuple[str, str] | None:
    """지수 이름 → (지수 ETF 티커, 지수의 정식 이름). 모르는 지수면 None."""
    for pat, ticker, label in INDEX_ETFS:
        if re.search(pat, name, re.I):
            return ticker, label
    return None


def _index_scopes(text: str) -> list[tuple[int, int]]:
    """성과 비교 표를 볼 구간들. 'Average Annual (Total) Returns' 가 나오는 자리마다 SCOPE_CHARS 만큼(겹치면 합친다).
    그런 표제가 없을 때만 'annual total returns'·'performance' 가 처음 나온 자리부터 본다.
    (요약 투자설명서는 위험 설명이 길어 성과 표가 뒤쪽에 있다. 'performance' 가 처음 나온 자리만 보면 표를 놓친다.)"""
    starts = [m.start() for m in _TABLE_HEAD.finditer(text)]
    if not starts:
        first = _PERF_SECTION.search(text)
        starts = [first.start()] if first else []
    merged: list[list[int]] = []
    for s in starts:
        if merged and s <= merged[-1][1]:
            merged[-1][1] = s + SCOPE_CHARS
        else:
            merged.append([s, s + SCOPE_CHARS])
    return [(s, e) for s, e in merged]


def prospectus_indexes(text: str) -> list[str]:
    """투자설명서 본문에서 성과 비교 표(와 그 앞의 비교 설명)에 나온 지수 이름(처음 나온 순서, 아는 지수만). 못 찾으면 빈 목록."""
    text = text or ""
    first_seen: dict[str, int] = {}
    taken: set[int] = set()
    for s, e in _index_scopes(text):
        scope = text[s:e]
        for pat, _, label in INDEX_ETFS:  # 좁은 지수(S&P 500 Growth)가 넓은 지수(S&P 500)보다 앞에 있다
            for hit in re.finditer(pat + r"[^.;]{0,40}?Index", scope, re.I):
                pos = s + hit.start()
                if pos in taken:  # 더 좁은 지수가 같은 자리에서 먼저 맞았다
                    continue
                taken.add(pos)
                first_seen.setdefault(label, pos)
    return sorted(first_seen, key=first_seen.get)
