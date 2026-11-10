"""13F 보유내역 정량 분석 — 숫자는 전부 여기(코드)에서 만든다. LLM은 숫자를 만들지 않는다.

핵심 항등식(검증 가능):
    운용규모 변화 ΔT = Σ 주가효과 + Σ 매매효과
    - 계속 보유 종목:  V_b − V_a = s_a·(p_b − p_a)  +  (s_b − s_a)·p_b
    - 신규 편입:       V_b       =        0         +  V_b
    - 전량 매도:      −V_a       =        0         + (−V_a)
"""

from __future__ import annotations

import math

from dataclasses import dataclass
from datetime import date, timedelta

from .edgar import Holdings, Position

# 후보 위험 신호 임계값 (기획서·UI에 그대로 공개)
THRESHOLDS = {
    "aum_drop_pct": -0.25,
    "aum_surge_pct": 0.40,
    "top10_up_pp": 0.08,
    "max_position_weight": 0.10,
    "quarterly_turnover": 0.35,
    "position_count_shift": 0.25,
    "large_new_position": 0.03,
    "large_exit": 0.03,
    "option_value_share": 0.05,
    "filing_grace_days": 47,  # 법정 45일 + 주말·휴일 여유
    "adv_stale_days": 400,
}


@dataclass
class Agg:
    cusip: str
    issuer: str
    title_class: str
    value_usd: float = 0.0
    shares: float = 0.0

    @property
    def price(self) -> float | None:
        return self.value_usd / self.shares if self.shares else None


def equity_book(positions: list[Position]) -> dict[str, Agg]:
    """주식(SH) 현물 포지션만 CUSIP 기준으로 합산. 옵션(Put/Call)·원금(PRN) 제외."""
    book: dict[str, Agg] = {}
    for p in positions:
        if p.put_call or p.share_type != "SH":
            continue
        a = book.setdefault(p.cusip, Agg(p.cusip, p.issuer, p.title_class))
        a.value_usd += p.value_usd
        a.shares += p.shares
    return book


def portfolio_metrics(h: Holdings, top_n: int = 10) -> dict:
    book = equity_book(h.positions)
    total_equity = sum(a.value_usd for a in book.values())
    total_all = sum(p.value_usd for p in h.positions)
    option_value = sum(p.value_usd for p in h.positions if p.put_call)
    ranked = sorted(book.values(), key=lambda a: a.value_usd, reverse=True)
    weights = [a.value_usd / total_equity for a in ranked] if total_equity else []
    hhi = sum(w * w for w in weights)
    top = [
        {"issuer": a.issuer, "cusip": a.cusip, "value_usd": a.value_usd, "weight": w}
        for a, w in zip(ranked[:top_n], weights[:top_n])
    ]
    return {
        "period": h.filing.period,
        "accession": h.filing.accession,
        "total_reported_value_usd": total_all,
        "equity_value_usd": total_equity,
        "n_equity_positions": len(book),
        "top10_weight": sum(weights[:10]),
        "max_position": top[0] if top else None,
        "hhi": hhi,
        "effective_n": (1 / hhi) if hhi else None,
        "option_rows": sum(1 for p in h.positions if p.put_call),
        "option_value_share": (option_value / total_all) if total_all else 0.0,
        "top_positions": top,
    }


_SPLIT_RATIOS = (2, 3, 4, 5, 6, 7, 8, 10, 12, 15, 20, 25, 30, 40, 50, 100)


def _split_guess(sa: float, sb: float, pa: float | None, pb: float | None) -> float | None:
    """주식분할 의심 비율. 주식 수 비율 × 가격 비율 ≈ 1 이면 분할로 본다(같은 CUSIP의 병합은 제외)."""
    if not (sa and sb and pa and pb):
        return None
    r = sb / sa
    # 병합(역분할)은 보통 CUSIP이 새로 부여된다. 같은 CUSIP끼리 비교하므로 '주식 수 감소 × 가격 상승'은
    # 병합보다 '매도 + 주가 급등'일 가능성이 훨씬 높다(실데이터: 인텔 주가 3.2배 + 62% 매도가 1:3 병합처럼 보임).
    if r < 1.8:
        return None
    if abs(r * (pb / pa) - 1) >= 0.25:
        return None
    # 주식 수 비율에는 매매가, 가격 비율에는 주가 변동이 섞여 있다 → 두 추정의 기하평균을 표준 분할 비율에 맞춘다.
    # (예: 25:1 분할 + 2.4% 추가 매수 → 주식 수 비율 25.6, 이를 반올림해 26으로 보면 매수가 매도로 뒤집힌다)
    est = math.sqrt(r * pa / pb)
    return min(_SPLIT_RATIOS, key=lambda k: abs(math.log(est / k)))


def compare(h_old: Holdings, h_new: Holdings, top_k: int = 15) -> dict:
    a, b = equity_book(h_old.positions), equity_book(h_new.positions)
    ta = sum(x.value_usd for x in a.values())
    tb = sum(x.value_usd for x in b.values())
    rows = []
    buys = sells = price_total = trade_total = 0.0
    for cusip in set(a) | set(b):
        pa, pb = a.get(cusip), b.get(cusip)
        va = pa.value_usd if pa else 0.0
        vb = pb.value_usd if pb else 0.0
        sa = pa.shares if pa else 0.0
        sb = pb.shares if pb else 0.0
        split = _split_guess(sa, sb, pa.price if pa else None, pb.price if pb else None)
        if pa and pb and pa.price is not None and pb.price is not None:
            # 분할 의심 시 직전 분기 주식 수·가격을 분할 기준으로 보정 (s·p = V 는 그대로)
            sa_adj = sa * split if split else sa
            pa_adj = pa.price / split if split else pa.price
            price_eff = sa_adj * (pb.price - pa_adj)
            trade_eff = (sb - sa_adj) * pb.price
            buys += max(0.0, sb - sa_adj) * pb.price
            sells += max(0.0, sa_adj - sb) * pb.price
            status = "held"
        elif pb:
            price_eff, trade_eff = 0.0, vb
            buys += vb
            status = "new"
        else:
            price_eff, trade_eff = 0.0, -va
            sells += va
            status = "exited"
        price_total += price_eff
        trade_total += trade_eff
        rows.append(
            {
                "cusip": cusip,
                "issuer": (pb or pa).issuer,
                "status": status,
                "weight_old": va / ta if ta else 0.0,
                "weight_new": vb / tb if tb else 0.0,
                "weight_change_pp": (vb / tb if tb else 0.0) - (va / ta if ta else 0.0),
                "value_old_usd": va,
                "value_new_usd": vb,
                "shares_old": sa,
                "shares_new": sb,
                "price_effect_usd": price_eff,
                "trade_effect_usd": trade_eff,
                "split_ratio_guess": split,
                "split_adjusted": bool(split),
            }
        )
    m_old, m_new = portfolio_metrics(h_old), portfolio_metrics(h_new)
    avg_t = (ta + tb) / 2
    by_change = sorted(rows, key=lambda r: abs(r["weight_change_pp"]), reverse=True)
    return {
        "period_old": h_old.filing.period,
        "period_new": h_new.filing.period,
        "metrics_old": m_old,
        "metrics_new": m_new,
        "equity_value_change_pct": (tb / ta - 1) if ta else None,
        "equity_value_change_usd": tb - ta,
        "price_effect_total_usd": price_total,
        "trade_effect_total_usd": trade_total,
        "identity_residual_usd": (tb - ta) - (price_total + trade_total),  # 항상 ≈0이어야 함
        "turnover_estimate": (min(buys, sells) / avg_t) if avg_t else None,
        "buys_usd": buys,
        "sells_usd": sells,
        "top10_change_pp": m_new["top10_weight"] - m_old["top10_weight"],
        "position_count_change": m_new["n_equity_positions"] - m_old["n_equity_positions"],
        "new_positions": sorted((r for r in rows if r["status"] == "new"), key=lambda r: -r["weight_new"])[:top_k],
        "exited_positions": sorted((r for r in rows if r["status"] == "exited"), key=lambda r: -r["weight_old"])[:top_k],
        "largest_weight_changes": by_change[:top_k],
        "split_suspects": [r for r in rows if r["split_ratio_guess"]],
        "_rows": rows,
    }


def position_detail(cmp: dict, cusip_or_name: str) -> dict | None:
    key = cusip_or_name.strip().upper()
    for r in cmp["_rows"]:
        if r["cusip"] == key or key in r["issuer"].upper():
            return r
    return None


def check_mandate(metrics: dict, turnover: float | None, mandate: dict) -> list[dict]:
    """위탁 가이드라인(사용자 입력) 대비 공시 보유내역 점검."""
    out = []

    def breach(rule, limit, actual):
        out.append({"rule": rule, "limit": limit, "actual": actual})

    mp = metrics.get("max_position") or {}
    if "max_position_weight" in mandate and mp and mp["weight"] > mandate["max_position_weight"]:
        breach("max_position_weight", mandate["max_position_weight"], mp["weight"])
    if "max_top10_weight" in mandate and metrics["top10_weight"] > mandate["max_top10_weight"]:
        breach("max_top10_weight", mandate["max_top10_weight"], metrics["top10_weight"])
    if "min_positions" in mandate and metrics["n_equity_positions"] < mandate["min_positions"]:
        breach("min_positions", mandate["min_positions"], metrics["n_equity_positions"])
    if "max_positions" in mandate and metrics["n_equity_positions"] > mandate["max_positions"]:
        breach("max_positions", mandate["max_positions"], metrics["n_equity_positions"])
    if mandate.get("allow_options") is False and metrics["option_rows"] > 0:
        breach("allow_options", False, metrics["option_rows"])
    if "max_quarterly_turnover" in mandate and turnover is not None and turnover > mandate["max_quarterly_turnover"]:
        breach("max_quarterly_turnover", mandate["max_quarterly_turnover"], turnover)
    return out


def filing_lag_days(period: str, filing_date: str) -> int:
    return (date.fromisoformat(filing_date) - date.fromisoformat(period)).days


def screen_flags(
    cmp: dict,
    *,
    mandate: dict | None = None,
    profile=None,
    quarter_info: dict | None = None,
    as_of: date | None = None,
    t: dict = THRESHOLDS,
) -> list[dict]:
    """결정론적 1차 스크리닝 → '후보' 위험 신호. 확정은 에이전트 조사 + 반대 측 검증 이후."""
    flags: list[dict] = []

    def add(code, title, hint, **facts):
        flags.append({"code": code, "title": title, "severity_hint": hint, "facts": facts})

    m_new = cmp["metrics_new"]
    chg = cmp["equity_value_change_pct"]
    if chg is not None and chg <= t["aum_drop_pct"]:
        add("AUM_DROP", "13F 주식 보유 규모 급감", "high" if chg <= -0.4 else "medium",
            change_pct=chg, price_effect_usd=cmp["price_effect_total_usd"],
            trade_effect_usd=cmp["trade_effect_total_usd"])
    if chg is not None and chg >= t["aum_surge_pct"]:
        add("AUM_SURGE", "13F 주식 보유 규모 급증(운용 용량 점검 필요)", "medium",
            change_pct=chg, price_effect_usd=cmp["price_effect_total_usd"],
            trade_effect_usd=cmp["trade_effect_total_usd"])
    if cmp["top10_change_pp"] >= t["top10_up_pp"]:
        add("CONCENTRATION_UP", "상위 10종목 집중도 상승", "medium",
            top10_old=cmp["metrics_old"]["top10_weight"], top10_new=m_new["top10_weight"])
    mp = m_new.get("max_position")
    if mp and mp["weight"] >= t["max_position_weight"]:
        add("SINGLE_NAME_HEAVY", "단일 종목 비중 과다", "medium", issuer=mp["issuer"], cusip=mp["cusip"],
            weight=mp["weight"])
    to = cmp["turnover_estimate"]
    if to is not None and to >= t["quarterly_turnover"]:
        add("TURNOVER_HIGH", "분기 회전율 추정치 높음", "medium", turnover=to)
    n_old = cmp["metrics_old"]["n_equity_positions"]
    if n_old and abs(cmp["position_count_change"]) / n_old >= t["position_count_shift"]:
        add("POSITION_COUNT_SHIFT", "보유 종목 수 급변", "low", n_old=n_old, n_new=m_new["n_equity_positions"])
    for r in cmp["new_positions"]:
        if r["weight_new"] >= t["large_new_position"]:
            add("LARGE_NEW_POSITION", f"대형 신규 편입: {r['issuer']}", "low", cusip=r["cusip"],
                weight_new=r["weight_new"])
    for r in cmp["exited_positions"]:
        if r["weight_old"] >= t["large_exit"]:
            add("LARGE_EXIT", f"대형 전량 매도: {r['issuer']}", "low", cusip=r["cusip"], weight_old=r["weight_old"])
    if m_new["option_value_share"] >= t["option_value_share"]:
        add("OPTIONS_USAGE", "옵션 포지션 비중(기초자산 기준) 높음", "medium",
            option_value_share=m_new["option_value_share"], option_rows=m_new["option_rows"])
    if mandate:
        # 같은 사실을 일반 신호와 가이드라인 위반으로 두 번 세지 않는다 → 일반 신호를 위반 신호에 합친다.
        merge_into = {"max_position_weight": "SINGLE_NAME_HEAVY", "allow_options": "OPTIONS_USAGE"}
        for b in check_mandate(m_new, to, mandate):
            facts = dict(b)
            if b["rule"] == "max_position_weight" and mp:
                facts.update(issuer=mp["issuer"], cusip=mp["cusip"])
            if b["rule"] == "allow_options":
                facts.update(option_value_share=m_new["option_value_share"])
            dup = merge_into.get(b["rule"])
            if dup and any(f["code"] == dup for f in flags):
                flags[:] = [f for f in flags if f["code"] != dup]
                facts["merged_from"] = dup
            add("MANDATE_BREACH", f"위탁 가이드라인 위반 소지: {b['rule']}", "high", **facts)
    for period, info in (quarter_info or {}).items():
        if info.get("amendments"):
            add("AMENDED_FILING", f"{period} 분기 13F 정정 공시 존재", "low",
                period=period, amendments=[f.accession for f in info["amendments"]])
        orig = info.get("original")
        if orig and filing_lag_days(orig.period, orig.filing_date) > t["filing_grace_days"]:
            add("LATE_FILING", f"{period} 분기 13F 지연 제출", "medium", period=period,
                lag_days=filing_lag_days(orig.period, orig.filing_date))
    if profile is not None:
        if profile.has_disclosures:
            add("ADV_DISCLOSURES", "IAPD 징계·분쟁 공시(Disclosure) 있음", "high", crd=profile.crd)
        if not profile.sec_registered:
            add("NOT_SEC_REGISTERED", "SEC 등록 투자자문사가 아님", "medium", crd=profile.crd)
        ref = as_of or date.today()
        if profile.adv_filing_date and (ref - date.fromisoformat(profile.adv_filing_date)) > timedelta(
            days=t["adv_stale_days"]
        ):
            add("ADV_STALE", "Form ADV 최신 제출일이 오래됨", "low", adv_filing_date=profile.adv_filing_date)
    for i, f in enumerate(flags, 1):
        f["id"] = f"F{i}"
    return flags
