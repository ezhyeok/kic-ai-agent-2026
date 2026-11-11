"""보유 종목 기준 분기 수익률(추정)과 기여도 — 공개 13F 보유내역으로 코드가 계산한다. LLM 은 숫자를 만들지 않는다.

정의 (직전 분기 a → 이번 분기 b, 두 분기의 13F 주식 현물. 옵션·원금 단위 행·주식 수 0 행은 analytics.equity_book 처럼 뺀다)
  가격         p = 13F 금액 ÷ 주식 수 (같은 종목코드의 행은 합산)
  수익률       r_i = p_b,i ÷ (p_a,i ÷ k_i) − 1      (두 분기 모두 보유한 종목만. k_i 는 analytics.compare 가 추정한 분할 비율, 없으면 1)
  비중         w_i = V_a,i ÷ 직전 분기 13F 주식 보유액
  기여도       c_i = w_i × r_i                       (직전 분기 보유액 대비 %p)
  포착 비중     W = Σ w_i                             (두 분기 모두 보유한 종목의 직전 분기 비중 합)
  포착 수익률   R = Σ c_i ÷ W                         → '보유 종목 기준 분기 수익률(추정)'
  검산         Σ c_i = analytics.compare 의 주가 효과 합계 ÷ 직전 분기 주식 보유액 (가격 0·분할 미확정 종목이 없을 때)
분할         compare 가 분할로 본 종목은 그 비율로 보정한다. compare 가 분할로 보지 않았는데 주식 수가 1.8배 이상 늘고 가격이
             1.8배 이상 내린 종목은 분할과 매매가 겹친 것으로 보고 계산에서 뺀다(분할 비율을 13F만으로 정할 수 없음).
발행인       기여도·비중은 종목코드 앞 6자리(발행인)로 합산한다(analytics.issuer_book 과 같은 규칙). 발행인 수익률 = Σc ÷ Σw.
업종         sectors.py 의 넓은 업종. 업종 비중은 두 분기 각각 13F 주식 보유액 대비, 업종 비중 변화 = ½ Σ |Δw_업종|
             ('분류 불가'도 한 업종으로 센다. 어느 분기에도 분류된 종목이 없으면 잴 수 없음).
여러 분기     분기 포착 수익률을 이어 붙인다: Π(1 + R_q) − 1. 발행인 누적 기여도는 분기 기여도의 단순 합(복리 효과 미반영).
벤치마크     설정된 지수 ETF(기본: iShares Core S&P 500 ETF, 시리즈 S000004310)가 N-PORT 에 보고한 월간 총수익률(분배금
             재투자, 보수 차감 후)을 이어 붙인 달력 분기 수익률(diligent.nport.fund_returns, 있을 때만). 차이 = R − 벤치마크 분기
             수익률. 환경 변수 DILIGENT_BENCHMARK_FUND / _CLASS / _LABEL 로 바꾼다. 지수 회사의 지수 자료는 쓰지 않는다.

반영하지 못하는 것(결과의 notes 에 그대로 적는다)
  전량 매도·신규 편입 종목(한쪽 분기에만 있어 13F 가격이 하나뿐), 분기 중 매매, 배당, 보수·비용, 현금, 13(f) 증권이 아닌 자산,
  공매도. 그래서 실제 운용 수익률이 아니라 '계속 보유한 부분'의 가격 수익률 추정치다. 매도한 종목이 빠지므로 선택 편향이 있을 수 있다.
  13F 는 운용사 전체 기준이며 위탁 계좌 하나의 수익률이 아니다.
"""

from __future__ import annotations

import inspect
import os
from collections.abc import Mapping

from .analytics import compare, quarters_between
from .sectors import SECTOR_ORDER, UNCLASSIFIED_KEY, UNCLASSIFIED_LABEL, SectorMap, SecurityInfo, sector_table

LABEL = "보유 종목 기준 분기 수익률(추정)"
TOP_N = 5  # 근거 data 에 넣는 상위·하위 기여 발행인 수(전체 표는 display)
WINDOW_MAX_QUARTERS = 12  # 여러 분기 추이에서 이어 붙일 수 있는 최대 분기 수
PRICE_JUMP_UP = 2.0  # 한 분기 가격 수익률이 +200% 이상이면 원자료 확인 표시
PRICE_JUMP_DOWN = -2 / 3  # −66.7% 이하이면 원자료 확인 표시
REVERSE_SPLIT_SHARE_RATIO = 1 / 1.8  # 주식 수가 이 비율 이하로 줄고 보유액은 그대로면 병합(역분할) 가능성 표시
# 분기 비교(analytics.compare)가 분할로 보지 않았는데 주식 수가 이 배수 이상 늘고 가격이 이 배수 이상 내렸으면, 분할과 매매가 같은
# 분기에 겹친 것으로 보고 계산에서 뺀다. 매매가 섞이면 13F만으로는 분할 비율을 정할 수 없다(실제 사례: Akre 2025-06-30 분기
# O'Reilly 15:1 분할 + 약 27% 매도. 12:1, 15:1, 20:1 모두 그럴듯해 수익률이 −25%~+26%로 갈린다). 병합(역분할)은 보통 종목코드가
# 바뀌므로 같은 종목코드의 '주식 수 감소 + 가격 급등'은 매도 + 주가 급등으로 보고 계산에 넣되 표시만 한다(analytics 와 같은 판단).
SPLIT_UNRESOLVED_RATIO = 1.8

# 벤치마크: N-PORT 를 내는 지수 ETF. 지수 회사의 지수 자료(사용권 필요)는 쓰지 않는다.
BENCHMARK_ENV = "DILIGENT_BENCHMARK_FUND"  # 시리즈 ID(S…), 클래스 ID(C…), 티커, 시리즈가 하나인 등록 법인 CIK
BENCHMARK_CLASS_ENV = "DILIGENT_BENCHMARK_CLASS"  # 시리즈 안의 클래스(티커 또는 클래스 ID). 없으면 첫 클래스
BENCHMARK_LABEL_ENV = "DILIGENT_BENCHMARK_LABEL"
DEFAULT_BENCHMARK = {"id": "S000004310", "class": "IVV", "label": "iShares Core S&P 500 ETF(IVV)"}

STATUS_LABELS = {"covered": "계속 보유(계산에 포함)", "exited": "전량 매도(계산에서 제외)", "new": "신규 편입(계산에서 제외)",
                 "unpriced": "가격 계산 불가(계산에서 제외)", "unresolved": "분할 비율 미확정(계산에서 제외)"}
FLAG_LABELS = {
    "split": "주식분할로 보고 직전 분기 가격을 분할 비율로 나눠 계산",
    "split_unresolved": "주식 수가 크게 늘고 가격이 크게 내림: 분할과 매매가 겹친 것으로 보이나 13F만으로 분할 비율을 정할 수 없어 "
                        "계산에서 뺌",
    "identifier_change": "종목코드 변경 의심(같은 발행인의 다른 종목코드가 같은 분기에 사라지고 나타남)",
    "price_jump": "한 분기 가격 변화가 매우 큼(원자료·기업 행위 확인 필요)",
    "reverse_split_check": "주식 수 감소와 주가 급등이 함께 나타남(병합일 수 있어 확인 필요)",
}
LIMITS_NOTE = (
    "보유 종목 기준 분기 수익률(추정)은 두 분기 13F에 모두 있는 주식만으로 계산한 가격 수익률이다(가격 = 13F 금액 ÷ 주식 수, "
    "비중은 직전 분기 13F 주식 보유액 기준). 전량 매도·신규 편입 종목, 분기 중 매매, 배당, 보수, 현금, 13(f) 증권이 아닌 자산은 "
    "반영되지 않는다. 운용사 전체 기준이며 위탁 계좌의 실제 수익률이 아니다.")
CONTRIBUTION_NOTE = ("기여도(contribution_pp)는 직전 분기 비중 × 수익률이다. 기여도 합계는 포착 비중 × 포착 수익률과 같아서, "
                     "포착 비중이 1보다 작으면 포착 수익률보다 0에 가깝다.")
EXIT_NOTE = ("전량 매도한 종목은 이번 분기말 13F 가격이 없어 계산에서 빠졌다. 매도한 종목의 분기 성과에 따라 실제 수익률과 차이가 "
             "날 수 있다(선택 편향).")
DIFF_NOTE = ("벤치마크와의 차이는 '배당을 뺀 가격 수익률 추정치'에서 'ETF 총수익률(분배금 재투자, 보수 차감 후)'을 뺀 값이다. "
             "배당만큼 운용사 쪽이 낮게 나오는 편향이 있고, 13F 밖 자산·현금·운용 보수는 반영되지 않았다.")

# ---------------------------------------------------------------- 에이전트 도구 설명(tools.py 의 도구 등록부가 쓴다)
TOOL_DESCRIPTION = (
    "바로 이어지는 두 분기 13F로 '보유 종목 기준 분기 수익률(추정)'을 계산하고 어디서 나왔는지 나눈다. 돌려주는 것: 두 분기 모두 보유한 "
    "주식의 직전 분기 비중 합(covered_weight)과 그 부분의 가격 수익률(covered_return_pct, 가격 = 13F 금액 ÷ 주식 수, 분할 보정), "
    "발행인별 기여도(직전 분기 비중 × 수익률, %p) 상위·하위, 업종별 기여도와 두 분기 업종 비중·업종 비중 변화(½Σ|Δ비중|), 계산에서 뺀 것"
    "(전량 매도·신규 편입·옵션·주식 수 0 행·종목코드 변경 의심)의 수와 비중, 벤치마크 지수 ETF의 N-PORT 공시 총수익률과의 차이(그 분기 "
    "값이 공개돼 있을 때만). 운용사가 벤치마크를 이겼는가, 성과가 어느 종목·업종에서 나왔는가, 업종 구성이 바뀌었는가를 볼 때 부른다. "
    "한계: 분기말 보유내역만 보므로 전량 매도·신규 편입 종목, 분기 중 매매, 배당, 보수, 현금이 빠진 가격 수익률 추정치이고, 운용사 전체 "
    "기준(13(f) 증권)이라 위탁 계좌의 실제 수익률이 아니다. 업종은 공개 자료(OpenFIGI 티커 → SEC 회사 목록 → SEC 표준산업분류)로 정하며 "
    "찾지 못한 종목은 '분류 불가'로 둔다. 처음 부르면 업종 조회에 시간이 걸릴 수 있다.")
TREND_TOOL_DESCRIPTION = (
    "최근 n개 분기(1~12)의 '보유 종목 기준 분기 수익률(추정)'을 이어 붙인 누적 추정치(cumulative_return_pct)와 분기별 포착 비중, "
    "벤치마크 지수 ETF 누적 총수익률과의 차이와 벤치마크를 웃돈 분기 수(값이 공개된 분기만), 분기별 업종 비중 변화와 구간 전체의 업종 "
    "비중 변화, 구간 누적 기여도가 큰 발행인(분기 기여도의 단순 합)을 돌려준다. 성과가 일시적인지 꾸준한지, 누적 성과를 몇 종목이 "
    "만들었는지, 업종 구성이 서서히 바뀌었는지 볼 때 부른다. 가장 최근 분기에서 거슬러 올라가 분기가 이어지는 데까지만 쓴다. 한계는 분기 "
    "수익률과 같고, 분기마다 계산에 들어간 종목이 달라 누적 값은 대략적인 추정이다.")
TOOL_NOTE = (
    "covered_return_pct 가 '보유 종목 기준 분기 수익률(추정)'이다: 두 분기 모두 보유한 주식(직전 분기 비중 합 covered_weight)의 "
    "가격 수익률이며 전량 매도·신규 편입 종목, 분기 중 매매, 배당, 보수, 현금은 빠진다. 수익률을 말할 때는 이 이름과 포착 비중을 함께 "
    "적는다. contribution_pp 는 직전 분기 비중 × 수익률(%p)이고 합계 contribution_total_pp 는 covered_weight × covered_return_pct 다. "
    "benchmark.excess_return_pct 는 이 추정치 − 벤치마크 ETF 총수익률(보수 차감 후)이라 배당만큼 운용사에 불리하다. "
    "sector_drift_pct 는 ½Σ|업종 비중 변화|이고 '분류 불가' 비중(unclassified)만큼 덜 정확하다. 13F는 운용사 전체 기준이다.")
TREND_TOOL_NOTE = (
    "cumulative_return_pct 는 분기별 보유 종목 기준 수익률(추정)을 이어 붙인 값이고, rows 의 covered_weight 는 분기마다 계산에 들어간 "
    "비중이다. cumulative_excess_return_pct 는 누적 추정치 − 벤치마크 ETF 누적 총수익률(배당만큼 운용사에 불리)이며 벤치마크 값이 모든 "
    "분기에 있을 때만 있다. contribution_sum_pp 는 발행인의 분기 기여도(%p) 단순 합이다. sector_drift_window_pct 는 구간 처음과 끝의 "
    "업종 비중 차이(½Σ|Δ비중|)다.")


def _r4(x, n: int = 4):
    return None if x is None else round(float(x), n)


def _usd(x):
    return None if x is None else round(float(x))


def _price(value: float, shares: float) -> float | None:
    return value / shares if shares and shares > 0 else None


def _info(sectors, cusip: str) -> SecurityInfo:
    if isinstance(sectors, SectorMap):
        return sectors.get(cusip)
    if isinstance(sectors, Mapping):
        got = sectors.get(cusip)
        if isinstance(got, SecurityInfo):
            return got
    return SecurityInfo(cusip, reason="업종 자료를 조회하지 않음")


# ---------------------------------------------------------------- 한 분기
def quarter_performance(h_old, h_new, *, cmp: dict | None = None, sectors=None, top_n: int = TOP_N) -> dict:
    """두 분기 13F(Holdings) → 보유 종목 기준 분기 수익률(추정), 기여도, 업종 비중. 값은 반올림하지 않는다.

    cmp: 같은 두 분기의 analytics.compare 결과(있으면 다시 계산하지 않는다). sectors: SectorMap 또는 {cusip: SecurityInfo}.
    """
    c = cmp if cmp is not None else compare(h_old, h_new)
    total_old = c["metrics_old"]["equity_value_usd"]
    total_new = c["metrics_new"]["equity_value_usd"]
    rows: list[dict] = []
    for r in c["_rows"]:
        info = _info(sectors, r["cusip"])
        va, vb, sa, sb = r["value_old_usd"], r["value_new_usd"], r["shares_old"], r["shares_new"]
        pa, pb = _price(va, sa), _price(vb, sb)
        k = r["split_ratio_guess"] or 1
        row = {"cusip": r["cusip"], "issuer": r["issuer"], "issuer_code": r["issuer_code"], "ticker": info.ticker,
               "sector_key": info.sector_key, "sector": info.sector, "status": r["status"],
               "weight_old": r["weight_old"], "weight_new": r["weight_new"], "value_old_usd": va, "value_new_usd": vb,
               "shares_old": sa, "shares_new": sb, "price_old": pa, "price_new": pb, "split_ratio": r["split_ratio_guess"],
               "return": None, "contribution": None, "flags": []}
        if r["status"] == "held":
            if not pa or pb is None:  # 직전 분기 금액 0(반올림된 소액) → 수익률을 낼 수 없다
                row["status"] = "unpriced"
            elif not r["split_ratio_guess"] and sb / sa >= SPLIT_UNRESOLVED_RATIO and pa / pb >= SPLIT_UNRESOLVED_RATIO:
                row["status"] = "unresolved"
                row["flags"].append("split_unresolved")
            else:
                ret = pb * k / pa - 1
                row.update(status="covered", **{"return": ret, "contribution": r["weight_old"] * ret})
                if r["split_ratio_guess"]:
                    row["flags"].append("split")
                if ret >= PRICE_JUMP_UP or ret <= PRICE_JUMP_DOWN:
                    row["flags"].append("price_jump")
                if not r["split_ratio_guess"] and sb / sa <= REVERSE_SPLIT_SHARE_RATIO and va and abs(vb / va - 1) < 0.25:
                    row["flags"].append("reverse_split_check")
        if r["identifier_change_suspect"]:
            row["flags"].append("identifier_change")
        rows.append(row)

    covered = [x for x in rows if x["status"] == "covered"]
    w_cov = sum(x["weight_old"] for x in covered)
    c_sum = sum(x["contribution"] for x in covered)

    # 발행인(종목코드 앞 6자리) 단위: 이름·티커·업종은 직전 분기 보유액이 가장 큰 종목을 따른다
    groups: dict[str, dict] = {}
    for x in sorted(covered, key=lambda x: (-x["value_old_usd"], x["cusip"])):
        g = groups.get(x["issuer_code"])
        if g is None:
            g = groups[x["issuer_code"]] = {"issuer_code": x["issuer_code"], "issuer": x["issuer"], "ticker": x["ticker"],
                                            "sector_key": x["sector_key"], "sector": x["sector"], "cusips": [],
                                            "weight_old": 0.0, "weight_new": 0.0, "contribution": 0.0, "flags": []}
        g["cusips"].append(x["cusip"])
        g["weight_old"] += x["weight_old"]
        g["weight_new"] += x["weight_new"]
        g["contribution"] += x["contribution"]
        g["flags"] += [f for f in x["flags"] if f not in g["flags"]]
    for g in groups.values():
        g["return"] = g["contribution"] / g["weight_old"] if g["weight_old"] else None
    issuers = sorted(groups.values(), key=lambda g: (-g["contribution"], g["issuer_code"]))
    top = [g for g in issuers if g["contribution"] > 0][:top_n]
    bottom = sorted((g for g in issuers if g["contribution"] < 0), key=lambda g: (g["contribution"], g["issuer_code"]))[:top_n]

    # 업종: 두 분기 비중(전체 보유액 기준), 계산에 들어간 부분의 비중·기여도
    slots: dict[str, dict] = {}
    for x in rows:
        s = slots.setdefault(x["sector_key"], {"sector_key": x["sector_key"], "sector": x["sector"], "weight_old": 0.0,
                                               "weight_new": 0.0, "covered_weight": 0.0, "contribution": 0.0,
                                               "positions_old": 0, "positions_new": 0})
        s["weight_old"] += x["weight_old"]
        s["weight_new"] += x["weight_new"]
        s["positions_old"] += 1 if x["shares_old"] > 0 else 0
        s["positions_new"] += 1 if x["shares_new"] > 0 else 0
        if x["status"] == "covered":
            s["covered_weight"] += x["weight_old"]
            s["contribution"] += x["contribution"]
    for s in slots.values():
        s["weight_change"] = s["weight_new"] - s["weight_old"]
        s["return"] = s["contribution"] / s["covered_weight"] if s["covered_weight"] else None
    order = {k: i for i, k in enumerate(SECTOR_ORDER)}
    sector_rows = sorted(slots.values(), key=lambda s: (s["sector_key"] == UNCLASSIFIED_KEY, -s["weight_new"],
                                                        -s["weight_old"], order.get(s["sector_key"], 99)))
    unc = slots.get(UNCLASSIFIED_KEY) or {"weight_old": 0.0, "weight_new": 0.0, "positions_old": 0, "positions_new": 0}
    classified_old = (1.0 - unc["weight_old"]) if total_old else 0.0
    classified_new = (1.0 - unc["weight_new"]) if total_new else 0.0
    measurable = bool(total_old and total_new) and (classified_old > 1e-12 or classified_new > 1e-12)
    drift = 0.5 * sum(abs(s["weight_change"]) for s in slots.values()) if measurable else None

    def count(h, pred) -> int:
        return sum(1 for p in h.positions if pred(p))

    excl = c.get("excluded_rows") or {}
    excluded = {
        "exited_positions": sum(1 for x in rows if x["status"] == "exited"),
        "exited_weight": sum(x["weight_old"] for x in rows if x["status"] == "exited"),
        "new_positions": sum(1 for x in rows if x["status"] == "new"),
        "new_weight": sum(x["weight_new"] for x in rows if x["status"] == "new"),
        "zero_price_positions": sum(1 for x in rows if x["status"] == "unpriced"),
        "split_unresolved_positions": sum(1 for x in rows if x["status"] == "unresolved"),
        "split_unresolved_weight": sum(x["weight_old"] for x in rows if x["status"] == "unresolved"),
        "identifier_change_positions": sum(1 for x in rows if "identifier_change" in x["flags"]),
        "option_rows": {"old": count(h_old, lambda p: p.put_call), "new": count(h_new, lambda p: p.put_call)},
        "non_share_rows": {"old": count(h_old, lambda p: not p.put_call and p.share_type != "SH"),
                           "new": count(h_new, lambda p: not p.put_call and p.share_type != "SH")},
        "zero_share_rows": {"old": (excl.get("old") or {}).get("rows", 0), "new": (excl.get("new") or {}).get("rows", 0)},
    }
    price_ratio = c["price_effect_total_usd"] / total_old if total_old else None
    return {
        "period_old": c["period_old"], "period_new": c["period_new"], "quarters_apart": c["quarters_apart"],
        "equity_value_old_usd": total_old, "equity_value_new_usd": total_new,
        "covered_weight": w_cov, "covered_return": (c_sum / w_cov) if w_cov > 0 else None, "contribution_total": c_sum,
        "positions_covered": len(covered), "issuers_covered": len(groups),
        "rows": rows, "issuers": issuers, "top_contributors": top, "top_detractors": bottom,
        "sectors": sector_rows, "sector_drift": drift,
        "classified_weight_old": classified_old, "classified_weight_new": classified_new,
        "unclassified": {"positions_old": unc["positions_old"], "positions_new": unc["positions_new"],
                         "weight_old": unc["weight_old"], "weight_new": unc["weight_new"]},
        "excluded": excluded,
        "split_adjusted": [{"issuer": x["issuer"], "cusip": x["cusip"], "ratio": x["split_ratio"]}
                           for x in covered if "split" in x["flags"]],
        "flagged": [{"issuer": x["issuer"], "cusip": x["cusip"], "flag": f, "return": x["return"],
                     "weight_old": x["weight_old"]}
                    for x in rows for f in x["flags"] if f in ("split_unresolved", "price_jump", "reverse_split_check")],
        # 검산: 기여도 합계 = compare 의 주가 효과 ÷ 직전 분기 보유액(가격 0·분할 미확정 종목이 없으면 차이 0)
        "price_effect_ratio": price_ratio,
        "check_residual": (c_sum - price_ratio) if price_ratio is not None else None,
    }


# ---------------------------------------------------------------- 벤치마크(N-PORT)
def benchmark_config() -> dict:
    """벤치마크 펀드 설정. 환경 변수로 바꿀 수 있고, 없으면 iShares Core S&P 500 ETF(IVV). label 은 직접 정했을 때만 있다
    (없으면 N-PORT 의 펀드 이름·티커로 짓는다)."""
    fund = os.environ.get(BENCHMARK_ENV, "").strip() or DEFAULT_BENCHMARK["id"]
    default_class = DEFAULT_BENCHMARK["class"] if fund == DEFAULT_BENCHMARK["id"] else None
    return {"id": fund, "class": os.environ.get(BENCHMARK_CLASS_ENV, "").strip() or default_class,
            "label": os.environ.get(BENCHMARK_LABEL_ENV, "").strip() or None}


def _nport_fund_returns():
    """diligent.nport.fund_returns 가 있으면 그 함수(없으면 None)."""
    try:
        from . import nport
    except ImportError:
        return None
    fn = getattr(nport, "fund_returns", None)
    return fn if callable(fn) else None


def _call(fn, fund_id, as_of, quarters: int, client):
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        params = {}
    kw = {}
    if "quarters" in params:
        kw["quarters"] = quarters
    if "client" in params and client is not None:
        kw["client"] = client
    return fn(fund_id, as_of, **kw)


def _get(raw, key, default=None):
    return raw.get(key, default) if isinstance(raw, Mapping) else getattr(raw, key, default)


def _class_rows(raw, class_key: str | None, quarterly: bool) -> list[dict]:
    fn = getattr(raw, "class_rows", None)
    if callable(fn):
        return list(fn(class_key, quarterly=quarterly))
    rows = list(_get(raw, "quarterly" if quarterly else "monthly", None) or [])
    if not rows:
        return []
    classes = list(_get(raw, "classes", None) or [])
    key = (class_key or "").upper()
    cid = next((c.get("class_id") for c in classes if key and key in ((c.get("class_id") or "").upper(),
                                                                         (c.get("ticker") or "").upper())), None)
    cid = cid or (classes[0].get("class_id") if classes else rows[0].get("class_id"))
    return sorted((r for r in rows if r.get("class_id") == cid), key=lambda r: r.get("quarter_end") or r.get("month") or "")


def _quarter_end_of(month: str) -> str:
    y, m = int(month[:4]), int(month[5:7])
    qm = ((m - 1) // 3 + 1) * 3
    return f"{y:04d}-{qm:02d}-{30 if qm in (6, 9) else 31:02d}"


def normalize_fund_returns(raw, class_key: str | None = None) -> dict:
    """nport.FundReturns(또는 같은 모양의 dict) → {"quarterly": {YYYY-MM: 행}, "monthly": {YYYY-MM: 행}, 펀드 이름·티커 …}."""
    monthly_rows = _class_rows(raw, class_key, quarterly=False)
    quarterly_rows = _class_rows(raw, class_key, quarterly=True)
    if not quarterly_rows and monthly_rows:  # 분기 값이 없는 dict 모양: 세 달이 모두 있는 달력 분기만 복리로 잇는다
        by_q: dict[str, list[dict]] = {}
        for r in monthly_rows:
            by_q.setdefault(_quarter_end_of(r["month"]), []).append(r)
        for q_end, ms in sorted(by_q.items()):
            if len(ms) == 3 and all(m.get("return") is not None for m in ms):
                g = 1.0
                for m in ms:
                    g *= 1 + float(m["return"])
                quarterly_rows.append({"quarter_end": q_end, "class_id": ms[0].get("class_id"), "ticker": ms[0].get("ticker"),
                                       "return": g - 1, "months": [m["month"] for m in ms],
                                       "accessions": sorted({m.get("accession") for m in ms if m.get("accession")})})
    series = _get(raw, "series", None)
    name = _get(series, "name", None) if series is not None else None
    sid = _get(series, "series_id", None) if series is not None else None
    ticker = next((r.get("ticker") for r in quarterly_rows + monthly_rows if r.get("ticker")), None)
    quarterly = {r["quarter_end"][:7]: {"quarter_end": r["quarter_end"], "return": float(r["return"]),
                                        "months": list(r.get("months") or []), "accessions": list(r.get("accessions") or [])}
                 for r in quarterly_rows if r.get("return") is not None}
    monthly = {r["month"]: {"month": r["month"], "return": float(r["return"]), "accession": r.get("accession"),
                            "accepted_date": r.get("accepted_date"), "source_url": r.get("source_url")}
               for r in monthly_rows if r.get("return") is not None}
    return {"series_id": sid, "name": name, "ticker": ticker, "class_id": next(
        (r.get("class_id") for r in quarterly_rows + monthly_rows if r.get("class_id")), None),
        "quarterly": quarterly, "monthly": monthly, "fetched_at": _get(raw, "fetched_at", None),
        "source_notes": list(_get(raw, "notes", None) or [])}


def load_benchmark(source, as_of=None, *, config: dict | None = None, quarters: int = WINDOW_MAX_QUARTERS + 1) -> dict:
    """벤치마크 지수 ETF 의 N-PORT 분기 총수익률. 없으면 available=False 와 이유(notes).

    1) 데이터 소스가 benchmark_returns() 로 주면 그것(가상 데이터 등), 2) 실데이터 소스면 diligent.nport.fund_returns 를
    찾아 부른다(기능이 없으면 벤치마크 없이 진행). as_of 가 있으면 그날까지 접수된 N-PORT 공시만 쓴다.
    """
    cfg = config or benchmark_config()
    fallback = DEFAULT_BENCHMARK["label"] if cfg["id"] == DEFAULT_BENCHMARK["id"] else str(cfg["id"])
    out = {"available": False, "fund_id": cfg["id"], "class": cfg.get("class"), "label": cfg.get("label") or fallback,
           "quarterly": {}, "monthly": {}, "notes": []}
    raw, why = None, None
    hook = getattr(source, "benchmark_returns", None)
    if callable(hook):
        try:
            raw = hook(cfg["id"], as_of)
        except Exception as e:  # noqa: BLE001 - 벤치마크가 없어도 분석은 진행한다
            why = f"벤치마크 수익률을 받지 못함({type(e).__name__}: {e})"
    if raw is None and why is None:
        if getattr(source, "synthetic", False):
            why = "가상 데이터에는 벤치마크 수익률 자료가 없음"
        else:
            fn = _nport_fund_returns()
            if fn is None:
                why = "N-PORT 수익률 기능이 없어 벤치마크 비교를 하지 않음"
            else:
                try:
                    raw = _call(fn, cfg["id"], as_of, quarters, getattr(source, "client", None))
                except Exception as e:  # noqa: BLE001
                    why = f"벤치마크 펀드의 N-PORT 수익률을 받지 못함({type(e).__name__}: {e})"
    if raw is None:
        out["notes"].append(why or "벤치마크 수익률 자료가 없음")
        return out
    norm = normalize_fund_returns(raw, cfg.get("class"))
    name = norm["name"] or fallback
    label = cfg.get("label") or (f"{name}({norm['ticker']})" if norm["name"] and norm["ticker"] else name)
    basis = _get(raw, "basis", None) or f"{name}의 N-PORT 공시 수익률(보수 차감 후 총수익)"
    out.update(norm, label=label, available=bool(norm["quarterly"]), basis=basis)
    if not norm["quarterly"]:
        out["notes"].append("벤치마크 펀드의 N-PORT 공시에서 세 달이 모두 있는 분기 수익률을 찾지 못함")
    return out


def benchmark_quarter(bench: dict | None, period_old: str, period_new: str) -> dict | None:
    """두 분기(바로 이어지는 분기) 사이의 벤치마크 분기 총수익률. 없으면 None."""
    if not bench or not bench.get("available") or quarters_between(period_old, period_new) != 1:
        return None
    q = bench["quarterly"].get(period_new[:7])
    if q is None:
        return None
    return {"return": q["return"], "quarter_end": q["quarter_end"], "months": list(q["months"]),
            "accessions": list(q["accessions"])}


def benchmark_note(bench: dict | None, period_old: str, period_new: str) -> str | None:
    """벤치마크 분기 수익률을 쓰지 못한 이유(쓸 수 있으면 None)."""
    if not bench or not bench.get("available"):
        reasons = (bench or {}).get("notes") or ["벤치마크 수익률 자료가 없음"]
        return f"벤치마크 비교 없음: {reasons[0]}"
    if quarters_between(period_old, period_new) != 1:
        return "벤치마크 비교 없음: 바로 이어지는 두 분기가 아니어서 분기 수익률과 견줄 수 없음"
    if period_new[:7] not in bench["quarterly"]:
        return (f"벤치마크 비교 없음: {bench.get('label')}의 {period_new} 분기 N-PORT 수익률이 아직 공개되지 않았거나 "
                "기준 시점 이후에 접수됨(N-PORT는 분기말 약 60일 뒤 공개)")
    return None


# ---------------------------------------------------------------- 여러 분기
def window_performance(quarters: list[dict]) -> dict | None:
    """이어지는 분기들의 quarter_performance 결과(오래된 순) → 누적 추정. 각 결과에 "benchmark"(benchmark_quarter) 가
    있으면 벤치마크도 잇는다. 분기가 이어지지 않으면 None."""
    if not quarters or any(q["quarters_apart"] != 1 for q in quarters):
        return None
    if any(a["period_new"] != b["period_old"] for a, b in zip(quarters, quarters[1:])):
        return None
    growth, b_growth = 1.0, 1.0
    have_r = all(q["covered_return"] is not None for q in quarters)
    have_b = all((q.get("benchmark") or {}).get("return") is not None for q in quarters)
    rows, issuers = [], {}
    for q in quarters:
        r = q["covered_return"]
        b = (q.get("benchmark") or {}).get("return")
        if r is not None:
            growth *= 1 + r
        if b is not None:
            b_growth *= 1 + b
        rows.append({"period_old": q["period_old"], "period": q["period_new"], "covered_weight": q["covered_weight"],
                     "covered_return": r, "contribution_total": q["contribution_total"], "sector_drift": q["sector_drift"],
                     "benchmark_return": b, "excess_return": (r - b) if (r is not None and b is not None) else None,
                     "positions_covered": q["positions_covered"], "exited_weight": q["excluded"]["exited_weight"],
                     "new_weight": q["excluded"]["new_weight"],
                     "split_unresolved_weight": q["excluded"]["split_unresolved_weight"]})
        for g in q["issuers"]:
            s = issuers.setdefault(g["issuer_code"], {"issuer_code": g["issuer_code"], "issuer": g["issuer"],
                                                      "ticker": g["ticker"], "sector": g["sector"],
                                                      "sector_key": g["sector_key"], "contribution": 0.0, "quarters": 0,
                                                      "weight_last": 0.0, "period_last": None})
            s["contribution"] += g["contribution"]
            s["quarters"] += 1
            s.update(issuer=g["issuer"], ticker=g["ticker"] or s["ticker"], sector=g["sector"], sector_key=g["sector_key"],
                     weight_last=g["weight_old"], period_last=q["period_new"])
    ranked = sorted(issuers.values(), key=lambda s: (-s["contribution"], s["issuer_code"]))
    # 분기말별 업종 비중(첫 분기의 직전 분기말 + 각 분기말)
    first = quarters[0]
    weights = [{"period": first["period_old"], "weights": {s["sector"]: s["weight_old"] for s in first["sectors"]
                                                           if s["weight_old"]}}]
    weights += [{"period": q["period_new"], "weights": {s["sector"]: s["weight_new"] for s in q["sectors"] if s["weight_new"]}}
                for q in quarters]
    start, end = weights[0]["weights"], weights[-1]["weights"]
    classified = [1.0 - w["weights"].get(UNCLASSIFIED_LABEL, 0.0) for w in (weights[0], weights[-1])]
    window_drift = (0.5 * sum(abs(end.get(k, 0.0) - start.get(k, 0.0)) for k in set(start) | set(end))
                    if any(c > 1e-12 for c in classified) and start and end else None)
    with_b = [x for x in rows if x["excess_return"] is not None]
    cov = [x["covered_weight"] for x in rows]
    return {
        "period_start": first["period_old"], "period_end": quarters[-1]["period_new"], "quarters": len(quarters),
        "rows": rows,
        "cumulative_return": (growth - 1) if have_r else None,
        "cumulative_benchmark_return": (b_growth - 1) if have_b else None,
        "cumulative_excess_return": (growth - b_growth) if (have_r and have_b) else None,
        "quarters_with_benchmark": len(with_b),
        "quarters_above_benchmark": sum(1 for x in with_b if x["excess_return"] > 0),
        "covered_weight_min": min(cov), "covered_weight_avg": sum(cov) / len(cov),
        "sector_drift_window": window_drift,
        "issuers": ranked,
        "top_contributors": [s for s in ranked if s["contribution"] > 0][:TOP_N],
        "top_detractors": sorted((s for s in ranked if s["contribution"] < 0),
                                 key=lambda s: (s["contribution"], s["issuer_code"]))[:TOP_N],
        "sector_weights": weights,
    }


# ---------------------------------------------------------------- 근거 자료의 모양(data: 에이전트·수치 대조, display: 화면)
def sector_notes(sector_map: SectorMap | None) -> list[str]:
    if sector_map is None:
        return ["업종 자료 없음: 모든 종목을 '분류 불가'로 둠"]
    names = [s["name"] for s in sector_map.sources if s.get("name")]
    out = [f"업종 자료: {', '.join(names)}"] if names else []
    return out + list(sector_map.notes)


def _mover(g: dict) -> dict:
    return {"issuer": g["issuer"], "ticker": g["ticker"], "sector": g["sector"], "weight_old": _r4(g["weight_old"]),
            "return_pct": _r4(g["return"]), "contribution_pp": _r4(g["contribution"])}


def performance_view(raw: dict, *, sector_map: SectorMap | None = None, benchmark: dict | None = None,
                     bench_meta: dict | None = None, as_of: str | None = None) -> tuple[dict, dict]:
    """quarter_performance 결과 → (근거 data, 화면 display). benchmark: benchmark_quarter 결과, bench_meta: load_benchmark 결과."""
    ex = raw["excluded"]
    notes = [LIMITS_NOTE, CONTRIBUTION_NOTE]
    if ex["exited_positions"]:
        notes.append(EXIT_NOTE)
    if ex["option_rows"]["old"] or ex["option_rows"]["new"]:
        notes.append("옵션 행은 기초자산 금액으로 보고되므로 계산에서 뺐다.")
    if ex["zero_share_rows"]["old"] or ex["zero_share_rows"]["new"]:
        notes.append("주식 수가 0이거나 금액이 없는 행은 가격을 계산할 수 없어 뺐다(excluded.zero_share_rows).")
    if ex["identifier_change_positions"]:
        notes.append("종목코드 변경이 의심되는 종목은 두 종목코드를 이어 볼 근거가 없어 전량 매도·신규 편입으로 남겨 계산에서 뺐다.")
    if raw["split_adjusted"]:
        notes.append("주식분할로 보이는 종목은 직전 분기 가격을 분할 비율로 나눠 계산했다(split_adjusted_positions).")
    if ex["split_unresolved_positions"]:
        notes.append("주식 수가 크게 늘고 가격이 크게 내린 종목은 주식분할과 매매가 같은 분기에 겹친 것으로 보이며, 13F만으로는 분할 "
                     "비율을 정할 수 없어 계산에서 뺐다(excluded.split_unresolved_positions). 그만큼 포착 비중이 줄었다.")
    if any(x["flag"] != "split_unresolved" for x in raw["flagged"]):
        notes.append("flagged_positions 의 종목은 가격 변화가 매우 크거나 병합(역분할) 가능성이 있어 원자료 확인이 필요하다.")
    if raw["quarters_apart"] != 1:
        notes.append("바로 이어지는 두 분기가 아니어서 한 분기 수익률이 아니라 두 시점 사이의 가격 수익률이다.")
    notes += sector_notes(sector_map)
    if raw["sector_drift"] is None:
        notes.append("두 분기 모두 업종을 찾은 종목이 없어 업종 비중 변화를 잴 수 없음")
    elif raw["unclassified"]["weight_old"] or raw["unclassified"]["weight_new"]:
        notes.append("'분류 불가' 비중이 있어 업종 비중과 업종 비중 변화는 그만큼 덜 정확하다(unclassified).")
    if as_of:
        notes.append("업종(SIC)은 조회일 현재 SEC 등록 정보라 과거 시점 분석에서도 지금의 분류를 쓴다.")
    bench_data = None
    if benchmark is not None and raw["covered_return"] is not None:
        bench_data = {"name": (bench_meta or {}).get("name"), "ticker": (bench_meta or {}).get("ticker"),
                      "series_id": (bench_meta or {}).get("series_id"), "basis": (bench_meta or {}).get("basis"),
                      "quarter_end": benchmark["quarter_end"], "return_pct": _r4(benchmark["return"]),
                      "excess_return_pct": _r4(raw["covered_return"] - benchmark["return"]),
                      "accessions": benchmark["accessions"]}
        notes.append(DIFF_NOTE)
    else:
        why = benchmark_note(bench_meta, raw["period_old"], raw["period_new"])
        notes.append(why or "벤치마크 비교 없음: 계산에 들어간 종목이 없음")
    data = {
        "period_old": raw["period_old"], "period_new": raw["period_new"], "measure": LABEL,
        "covered_return_pct": _r4(raw["covered_return"]),
        "covered_weight": _r4(raw["covered_weight"]),
        "contribution_total_pp": _r4(raw["contribution_total"]),
        "positions_covered": raw["positions_covered"],
        "n_issuers_covered": raw["issuers_covered"],
        "equity_value_old_usd": _usd(raw["equity_value_old_usd"]),
        "excluded": {
            "exited_positions": ex["exited_positions"], "exited_weight": _r4(ex["exited_weight"]),
            "new_positions": ex["new_positions"], "new_weight": _r4(ex["new_weight"]),
            "zero_price_positions": ex["zero_price_positions"],
            "split_unresolved_positions": ex["split_unresolved_positions"],
            "split_unresolved_weight": _r4(ex["split_unresolved_weight"]),
            "identifier_change_positions": ex["identifier_change_positions"],
            "option_rows": dict(ex["option_rows"]), "non_share_rows": dict(ex["non_share_rows"]),
            "zero_share_rows": dict(ex["zero_share_rows"]),
        },
        "top_contributors": [_mover(g) for g in raw["top_contributors"]],
        "top_detractors": [_mover(g) for g in raw["top_detractors"]],
        "sectors": [{"sector": s["sector"], "weight_old": _r4(s["weight_old"]), "weight_new": _r4(s["weight_new"]),
                     "weight_change_pp": _r4(s["weight_change"]), "covered_weight": _r4(s["covered_weight"]),
                     "return_pct": _r4(s["return"]), "contribution_pp": _r4(s["contribution"])} for s in raw["sectors"]],
        "sector_drift_pct": _r4(raw["sector_drift"]),
        "unclassified": {"positions_old": raw["unclassified"]["positions_old"],
                         "positions_new": raw["unclassified"]["positions_new"],
                         "weight_old": _r4(raw["unclassified"]["weight_old"]),
                         "weight_new": _r4(raw["unclassified"]["weight_new"])},
        "split_adjusted_positions": [{"issuer": x["issuer"], "ratio": x["ratio"]} for x in raw["split_adjusted"]],
        "flagged_positions": [{"issuer": x["issuer"], "flag": FLAG_LABELS[x["flag"]], "weight_old": _r4(x["weight_old"]),
                               "return_pct": _r4(x["return"])} for x in raw["flagged"]],
        "benchmark": bench_data,
        "notes": notes,
    }
    order = {"covered": 0, "unresolved": 1, "unpriced": 2, "exited": 3, "new": 4}
    positions = sorted(raw["rows"], key=lambda x: (order[x["status"]], -(x["contribution"] or 0.0) if x["status"] == "covered"
                                                   else -(x["weight_old"] + x["weight_new"]), x["cusip"]))
    securities = []
    if sector_map is not None:
        for cusip in sorted({x["cusip"] for x in raw["rows"]}):
            i = sector_map.get(cusip)
            securities.append({"cusip": cusip, "ticker": i.ticker, "name": i.name, "security_type": i.security_type,
                               "cik": i.cik, "company": i.company, "sic": i.sic, "sic_description": i.sic_description,
                               "sector_key": i.sector_key, "sector": i.sector, "reason": i.reason or None})
    display = {
        "positions_total": len(positions),
        "positions": [{
            "issuer": x["issuer"], "issuer_code": x["issuer_code"], "cusip": x["cusip"], "ticker": x["ticker"],
            "sector_key": x["sector_key"], "sector": x["sector"], "status": x["status"],
            "status_label": STATUS_LABELS[x["status"]], "weight_old": _r4(x["weight_old"]), "weight_new": _r4(x["weight_new"]),
            "value_old_usd": _usd(x["value_old_usd"]), "value_new_usd": _usd(x["value_new_usd"]),
            "price_old": _r4(x["price_old"]), "price_new": _r4(x["price_new"]), "split_ratio": x["split_ratio"],
            "return_pct": _r4(x["return"]), "contribution_pp": _r4(x["contribution"], 6),
            "flags": [FLAG_LABELS[f] for f in x["flags"]],
        } for x in positions],
        "issuers": [{"issuer": g["issuer"], "issuer_code": g["issuer_code"], "ticker": g["ticker"], "sector": g["sector"],
                     "cusips": list(g["cusips"]), "weight_old": _r4(g["weight_old"]), "weight_new": _r4(g["weight_new"]),
                     "return_pct": _r4(g["return"]), "contribution_pp": _r4(g["contribution"], 6)} for g in raw["issuers"]],
        "sectors": [{"sector_key": s["sector_key"], "sector": s["sector"], "weight_old": _r4(s["weight_old"]),
                     "weight_new": _r4(s["weight_new"]), "weight_change_pp": _r4(s["weight_change"]),
                     "covered_weight": _r4(s["covered_weight"]), "return_pct": _r4(s["return"]),
                     "contribution_pp": _r4(s["contribution"], 6), "positions_old": s["positions_old"],
                     "positions_new": s["positions_new"]} for s in raw["sectors"]],
        "securities": securities,
        "sector_definitions": sector_table(),
        "sources": list(sector_map.sources) if sector_map is not None else [],
        "benchmark": _bench_display(bench_meta, raw["period_new"]) if benchmark is not None else None,
        "mapping_stats": dict(sector_map.stats) if sector_map is not None else {},
    }
    return data, display


def _bench_display(bench: dict | None, period_new: str) -> dict | None:
    if not bench or not bench.get("available"):
        return None
    q = bench["quarterly"].get(period_new[:7]) or {}
    months = [bench["monthly"][m] for m in q.get("months", []) if m in bench["monthly"]]
    return {"label": bench.get("label"), "name": bench.get("name"), "ticker": bench.get("ticker"),
            "series_id": bench.get("series_id"), "class_id": bench.get("class_id"), "basis": bench.get("basis"),
            "months": [{"month": m["month"], "return_pct": _r4(m["return"], 6), "accession": m.get("accession"),
                        "accepted_date": m.get("accepted_date"), "source_url": m.get("source_url")} for m in months],
            "fetched_at": bench.get("fetched_at"), "source_notes": list(bench.get("source_notes") or [])}


def trend_view(w: dict, *, bench_meta: dict | None = None, sector_notes: list[str] | None = None,
               gap_note: str | None = None) -> tuple[dict, dict]:
    """window_performance 결과 → (근거 data, 화면 display)."""
    notes = [LIMITS_NOTE,
             "누적 수익률은 분기별 보유 종목 기준 수익률을 이어 붙인 값(Π(1+R)−1)이다. 분기마다 계산에 들어간 종목이 달라"
             "(covered_weight) 실제 누적 수익률과 다를 수 있다.",
             "발행인 누적 기여도(contribution_sum_pp)는 분기 기여도(%p)를 단순히 더한 값으로 복리 효과를 반영하지 않는다."]
    if gap_note:
        notes.append(gap_note)
    if w["cumulative_benchmark_return"] is not None:
        notes.append(DIFF_NOTE)
    else:
        reasons = (bench_meta or {}).get("notes") or []
        if bench_meta and bench_meta.get("available"):
            missing = [x["period"] for x in w["rows"] if x["benchmark_return"] is None]
            notes.append(f"벤치마크 누적 비교 없음: 벤치마크 분기 수익률이 없는 분기가 있음({', '.join(missing)})")
        else:
            notes.append(f"벤치마크 비교 없음: {reasons[0] if reasons else '벤치마크 수익률 자료가 없음'}")
    notes += list(sector_notes or [])
    data = {
        "period_start": w["period_start"], "period_end": w["period_end"], "n_quarters": w["quarters"], "measure": LABEL,
        "rows": [{"period": x["period"], "period_old": x["period_old"], "covered_weight": _r4(x["covered_weight"]),
                  "covered_return_pct": _r4(x["covered_return"]), "contribution_total_pp": _r4(x["contribution_total"]),
                  "sector_drift_pct": _r4(x["sector_drift"]), "benchmark_return_pct": _r4(x["benchmark_return"]),
                  "excess_return_pct": _r4(x["excess_return"])} for x in w["rows"]],
        "cumulative_return_pct": _r4(w["cumulative_return"]),
        "cumulative_benchmark_return_pct": _r4(w["cumulative_benchmark_return"]),
        "cumulative_excess_return_pct": _r4(w["cumulative_excess_return"]),
        "n_quarters_with_benchmark": w["quarters_with_benchmark"],
        "n_quarters_above_benchmark": w["quarters_above_benchmark"],
        "covered_weight_min": _r4(w["covered_weight_min"]), "covered_weight_avg": _r4(w["covered_weight_avg"]),
        "sector_drift_window_pct": _r4(w["sector_drift_window"]),
        "top_cumulative_contributors": [{"issuer": s["issuer"], "ticker": s["ticker"], "sector": s["sector"],
                                         "n_quarters_held": s["quarters"], "contribution_sum_pp": _r4(s["contribution"])}
                                        for s in w["top_contributors"]],
        "top_cumulative_detractors": [{"issuer": s["issuer"], "ticker": s["ticker"], "sector": s["sector"],
                                       "n_quarters_held": s["quarters"], "contribution_sum_pp": _r4(s["contribution"])}
                                      for s in w["top_detractors"]],
        "benchmark": ({"name": bench_meta.get("name"), "ticker": bench_meta.get("ticker"),
                       "series_id": bench_meta.get("series_id"), "basis": bench_meta.get("basis")}
                      if bench_meta and bench_meta.get("available") else None),
        "notes": notes,
    }
    display = {
        "quarters": [{"period_old": x["period_old"], "period": x["period"], "covered_weight": _r4(x["covered_weight"]),
                      "covered_return_pct": _r4(x["covered_return"]), "contribution_total_pp": _r4(x["contribution_total"]),
                      "sector_drift_pct": _r4(x["sector_drift"]), "benchmark_return_pct": _r4(x["benchmark_return"]),
                      "excess_return_pct": _r4(x["excess_return"]), "positions_covered": x["positions_covered"],
                      "exited_weight": _r4(x["exited_weight"]), "new_weight": _r4(x["new_weight"]),
                      "split_unresolved_weight": _r4(x["split_unresolved_weight"])} for x in w["rows"]],
        "issuers": [{"issuer": s["issuer"], "issuer_code": s["issuer_code"], "ticker": s["ticker"], "sector": s["sector"],
                     "n_quarters_held": s["quarters"], "contribution_sum_pp": _r4(s["contribution"], 6),
                     "weight_last": _r4(s["weight_last"]), "period_last": s["period_last"]} for s in w["issuers"]],
        "sector_weights": [{"period": x["period"], "weights": {k: _r4(v) for k, v in sorted(x["weights"].items(),
                                                                                         key=lambda kv: -kv[1])}}
                           for x in w["sector_weights"]],
        "sector_definitions": sector_table(),
        "benchmark": ({"label": bench_meta.get("label"), "basis": bench_meta.get("basis"),
                       "series_id": bench_meta.get("series_id"), "ticker": bench_meta.get("ticker"),
                       "quarters": [{"quarter_end": q["quarter_end"], "return_pct": _r4(q["return"], 6),
                                     "accessions": q["accessions"]} for q in bench_meta["quarterly"].values()
                                    if w["period_start"] < q["quarter_end"] <= w["period_end"]],
                       "fetched_at": bench_meta.get("fetched_at")} if bench_meta and bench_meta.get("available") else None),
    }
    return data, display


def performance_metric(data: dict, metric: str):
    """performance 근거 data → 가정 측정값(holdings_return_q, sector_drift_q, excess_return_q). 잴 수 없으면 None."""
    if metric == "holdings_return_q":
        return data.get("covered_return_pct")
    if metric == "sector_drift_q":
        return data.get("sector_drift_pct")
    if metric == "excess_return_q":
        return (data.get("benchmark") or {}).get("excess_return_pct")
    return None
