"""13F 보유내역 정량 분석 — 숫자는 전부 여기(코드)에서 만든다. LLM은 숫자를 만들지 않는다.

핵심 항등식(검증 가능):
    주식 보유액 변화 ΔT = Σ 주가효과 + Σ 매매효과
    - 계속 보유 종목:  V_b − V_a = s_a·(p_b − p_a)  +  (s_b − s_a)·p_b
    - 신규 편입:       V_b       =        0         +  V_b
    - 전량 매도:      −V_a       =        0         + (−V_a)
  주식 수가 0이거나 없는 행은 주가를 계산할 수 없어 집계에서 빼고(데이터 계층의 excluded_rows 와 같은 규칙),
  뺀 행 수와 금액을 결과에 남긴다. 그래서 항등식의 잔차는 항상 0이다.

여러 분기
    - 최근 4개 분기 회전율 = min(Σ매수, Σ매도) ÷ 다섯 분기말 주식 보유액의 평균 (SEC 펀드 회전율과 같은 구조)
    - 구간 합계: 분기별 주가효과·매매효과를 더하면 구간 전체의 보유액 변화와 같다
    - 보유 기간: 지금 보유한 발행인이 연속해서 몇 분기말에 나타났는가(조회 구간 안에서)
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta

from .adv import coverage_13f_ratio, raum_change
from .edgar import Holdings, Position, days_past_deadline, filing_deadline

# 후보 위험 신호 임계값 (기획서·UI에 그대로 공개)
THRESHOLDS = {
    "aum_drop_pct": -0.25,
    "aum_surge_pct": 0.40,
    "top10_up_pp": 0.08,
    "max_position_weight": 0.10,  # 단일 발행인(주식 종류 합산) 비중
    "quarterly_turnover": 0.35,
    "position_count_shift": 0.25,
    "large_new_position": 0.03,
    "large_exit": 0.03,
    "option_value_share": 0.05,
    "filing_days_late": 0,  # 제출 기한(분기말 + 45일, 주말·연방 공휴일이면 다음 영업일)을 넘긴 일수가 이 값보다 크면 지연
    "adv_stale_days": 400,
}

# ---------------------------------------------------------------- 지표 목록
# 가정이 참조하는 측정 지표와 화면·에이전트용 설명. 13F 지표는 모두 운용사 전체 기준이고 13(f) 증권만 본다.
SCOPE_13F = "운용사 전체 기준, 13(f) 증권만"
HOLDING_AGE_WINDOW = 13  # 보유 기간을 재는 구간: 최근 13개 분기말(3년)

# selectable=False 는 예전 실행 기록과 참고 표시에만 쓰는 지표다(가정의 측정 지표로는 고를 수 없다).
METRIC_SPECS: dict[str, dict] = {
    "n_equity_positions": {
        "label": "보유 종목 수", "unit": "개",
        "definition": f"13F에 보고된 주식 현물 종목 수(종목코드 기준, 옵션·채권 제외). {SCOPE_13F}"},
    "top10_weight": {
        "label": "상위 10종목 비중", "unit": "%",
        "definition": f"13F 주식 보유액 가운데 보유액 상위 10종목이 차지하는 비중(0~1). {SCOPE_13F}"},
    "max_position_weight": {
        "label": "단일 발행인 최대 비중", "unit": "%",
        "definition": "13F 주식 보유액 가운데 가장 큰 발행인 한 곳의 비중(0~1). 같은 발행인의 주식 종류"
                      f"(종목코드 앞 6자리가 같은 종목)는 합산한다. {SCOPE_13F}"},
    "turnover_ttm": {
        "label": "최근 4개 분기 회전율(보유내역 기반 추정)", "unit": "%",
        "definition": "최근 4개 분기의 매수 합계와 매도 합계 중 작은 쪽 ÷ 다섯 분기말 주식 보유액의 평균(0~1). 연간 회전율 가정은 "
                      f"이 지표로 잰다. 분기말 보유내역으로 추정하므로 분기 중에 사고판 거래는 빠진다. {SCOPE_13F}"},
    "net_flow_ratio": {
        "label": "순매매 비율", "unit": "%",
        "definition": "분기 순매수·순매도 금액(매매 효과) ÷ 직전 분기말 주식 보유액. 음수는 순매도. 13F에 보이는 매매 규모이며 "
                      f"고객 자금 유출입이나 운용 규모와 같은 말이 아니다(운용 규모는 규제 기준 운용자산으로 본다). {SCOPE_13F}"},
    "equity_value_change_pct": {
        "label": "주식 보유액 변화율", "unit": "%",
        "definition": f"13F 주식 보유액의 분기 변화율(주가 효과 + 매매 효과). {SCOPE_13F}"},
    "holding_age_quarters": {
        "label": "평균 보유 기간(보유액 가중)", "unit": "분기",
        "definition": "지금 보유한 발행인별로 연속해서 보유한 분기 수를 보유액으로 가중 평균한 값. 최근 3년(13개 분기말) 구간 안에서만 "
                      f"세므로 실제 보유 기간은 이보다 길 수 있다. 장기 보유 가정에 쓴다. {SCOPE_13F}"},
    "held_4q_share": {
        "label": "1년 이상 보유 비중", "unit": "%",
        "definition": f"현재 13F 주식 보유액 가운데 4개 분기 전 분기말부터 빠짐없이 보유해 온 발행인의 비중(0~1). {SCOPE_13F}"},
    "held_8q_share": {
        "label": "2년 이상 보유 비중", "unit": "%",
        "definition": f"현재 13F 주식 보유액 가운데 8개 분기 전 분기말부터 빠짐없이 보유해 온 발행인의 비중(0~1). {SCOPE_13F}"},
    "option_rows": {
        "label": "옵션 포지션", "unit": "건",
        "definition": f"13F에 보고된 옵션(Put/Call) 보유 포지션 수. 옵션 매도(발행) 포지션은 13F에 나오지 않는다. {SCOPE_13F}"},
    "option_value_share": {
        "label": "옵션 비중(기초자산 기준)", "unit": "%",
        "definition": f"13F 보고 금액 합계 가운데 옵션의 기초자산 금액이 차지하는 비중(0~1). {SCOPE_13F}"},
    "filing_days_late": {
        "label": "13F 제출 지연일", "unit": "일",
        "definition": "13F 원본 제출일 − 제출 기한(분기말 + 45일, 그날이 주말·미국 연방 공휴일이면 다음 영업일). 0 이하이면 기한 안에 "
                      "낸 것이다. '기한 내 제출' 가정은 operator '<='와 threshold 0으로 둔다"},
    "raum_change_pct": {
        "label": "규제 기준 운용자산 1년 변화율", "unit": "%",
        "definition": "Form ADV Part 1 Item 5.F의 규제 기준 운용자산: 기준 시점에 공개돼 있던 값 ÷ 1년 전에 공개돼 있던 값 − 1. "
                      "운용 규모 안정 가정은 이 지표로 잰다. 운용사 전체 기준이고 보통 연 1회 갱신되는 값이다"},
    "coverage_13f_ratio": {
        "label": "13F 포착 비율", "unit": "%",
        "definition": "13F 주식 보유액 ÷ Form ADV의 규제 기준 운용자산. 13F가 운용사 전체 자산의 얼마를 보여 주는지 나타낸다"
                      "(두 값의 기준일이 다를 수 있고 1을 넘을 수 있다)"},
    "adv_sma_borrowings": {
        "label": "별도 계좌 차입 거래", "unit": "여부",
        "definition": "Form ADV Part 1 Item 5.K.(2): 별도 운용 계좌(펀드가 아닌 일임 계좌) 고객을 위해 차입 거래를 한다고 "
                      "보고했는지(해당 있음=1, 해당 없음=0). 레버리지 미사용 가정에 쓴다. 펀드 안의 차입은 대상이 아니다"},
    "adv_sma_derivatives": {
        "label": "별도 계좌 파생상품 거래", "unit": "여부",
        "definition": "Form ADV Part 1 Item 5.K.(3): 별도 운용 계좌(펀드가 아닌 일임 계좌) 고객을 위해 파생상품 거래를 한다고 "
                      "보고했는지(해당 있음=1, 해당 없음=0). 펀드 안의 파생상품은 대상이 아니다"},
    "adv_disclosures": {
        "label": "징계·분쟁 공시", "unit": "여부",
        "definition": "IAPD의 징계·분쟁 공시 해당 여부(해당 있음=1, 해당 없음=0). 건수가 아니며 조회일 현재 기준이다. 과거 시점 "
                      "분석에서는 그 시점 SEC 월간 자료의 Form ADV Item 11(징계 이력 질문) 답변으로 정한다"},
    "sec_registered": {
        "label": "SEC 등록", "unit": "여부",
        "definition": "SEC 등록 투자자문사 여부(등록=1, 미등록=0). IAPD 기준, 조회일 현재. 과거 시점 분석에서는 그 시점 SEC 월간 "
                      "투자자문사 자료에 있었는지로 정한다"},
    # --- 보유 종목 기준 성과(diligent/performance.py). period_new 로 끝나는 한 분기(바로 앞 분기 → period_new)를 잰다 ---
    "holdings_return_q": {
        "label": "보유 종목 기준 분기 수익률(추정)", "unit": "%",
        "definition": "직전 분기와 이번 분기 13F에 모두 있는 주식의 한 분기 가격 수익률(가격 = 13F 금액 ÷ 주식 수, 분할 보정, "
                      "직전 분기 보유액으로 가중). 전량 매도·신규 편입 종목, 분기 중 매매, 배당, 보수, 현금은 반영되지 않는 추정치이며 "
                      "위탁 계좌의 실제 수익률이 아니다. 운용사 전체 기준이고 13(f) 증권 가운데 두 분기 모두 보유한 주식만 본다"},
    "sector_drift_q": {
        "label": "업종 비중 변화", "unit": "%",
        "definition": "한 분기 동안 13F 주식 보유액의 업종 구성이 바뀐 정도: ½ × Σ|이번 분기 업종 비중 − 직전 분기 업종 비중|"
                      "(0~1, 0이면 그대로). 주가 변동과 매매가 함께 반영된다. 업종은 공개 자료(OpenFIGI 티커 → SEC 회사 목록 → "
                      "SEC 표준산업분류 SIC)로 정한 넓은 업종이고, 찾지 못한 종목은 '분류 불가'라는 한 업종으로 센다. 운용사 전체 "
                      "기준이고 13(f) 주식 현물만 본다"},
    "excess_return_q": {
        "label": "벤치마크 대비 차이", "unit": "%",
        "definition": "보유 종목 기준 분기 수익률(추정) − 벤치마크 지수 ETF(기본: iShares Core S&P 500 ETF)의 N-PORT 공시 분기 "
                      "총수익률(보수 차감 후, 분배금 재투자). 배당을 뺀 가격 수익률 추정치를 총수익률과 견주므로 배당만큼 운용사 쪽이 "
                      "낮게 나온다. 그 분기의 벤치마크 수익률이 공개돼 있을 때만 잴 수 있다(N-PORT는 분기말 약 60일 뒤 공개)"},
    "fund_net_flow_ratio": {
        "label": "등록 펀드 순유출입 비율", "unit": "%",
        "definition": "운용사가 운용하는 등록 펀드(뮤추얼 펀드·ETF) 한 개의 분기 순유출입(판매 + 분배금 재투자 − 환매, Form N-PORT) ÷ "
                      "직전 분기말 순자산. 음수는 순유출. 그 펀드 한 개만의 값이며 별도 운용 계좌(일임)·다른 펀드·사모펀드의 자금 흐름은 "
                      "들어 있지 않다. 13F 와 같은 달력 분기로 묶어 재고, 펀드 회계 분기가 달력 분기와 다르면 분모는 분기 시작 전 마지막으로 "
                      "공개된 순자산이다. 분기말 약 60일 뒤 공개되며, 가정 점검 전에 펀드를 골라 자금 유출입을 조회해야 잴 수 있다"},
    "key_person_departures": {
        "label": "핵심 인력 이탈(1년 전 브로셔 대비)", "unit": "건",
        "definition": "Form ADV Part 2B(핵심 인력 설명서)에 1년 전에는 실렸지만 지금 판에는 없는 인물 수. 두 판 모두 Part 2B 를 공개했을 때만 "
                      "잴 수 있다(제출 의무가 없어 공개하지 않는 운용사가 많다). 빠진 것이 퇴사가 아니라 역할 변경일 수 있어 운용사 확인이 "
                      "필요하다. '핵심 인력 유지' 가정은 operator '=='와 threshold 0으로 둔다"},
    "qualitative": {
        "label": "운용사 확인 항목", "unit": "",
        "definition": "공개 자료로 측정할 수 없는 가정. 운용사 추가 질의로 확인한다"},
    # --- 펀드 모드 전용(diligent/fund_review.py, modes=("fund",)): 등록 펀드 한 개의 N-PORT 공시로 잰다. 운용사 모드에서는 고를 수 없다 ---
    "fund_equity_share": {
        "label": "주식 비중(순자산 대비)", "unit": "%", "modes": ("fund",),
        "definition": "N-PORT 보고 기준일의 보통주·우선주 평가액 ÷ 순자산(0~1). 다른 ETF·펀드(등록 펀드)와 현금성 자산은 넣지 않는다. "
                      "'순자산의 80% 이상을 주식에' 같은 약속은 이 지표로 잰다"},
    "fund_cash_share": {
        "label": "현금성 자산 비중(순자산 대비)", "unit": "%", "modes": ("fund",),
        "definition": "N-PORT 보고 기준일의 단기 운용 수단(머니마켓펀드 등)과 환매조건부채권 평가액 ÷ 순자산(0~1). 보유 종목 목록에 "
                      "없는 예금 현금은 빠진다"},
    "fund_derivative_positions": {
        "label": "파생상품 포지션 수", "unit": "건", "modes": ("fund",),
        "definition": "N-PORT 보유 종목 가운데 파생상품(옵션·선물·스와프·선도, 매도 포지션 포함) 행 수. '파생상품 미사용' 가정은 "
                      "operator '=='와 threshold 0으로 둔다"},
    "fund_level3_share": {
        "label": "공정가치 3단계 자산 비중", "unit": "%", "modes": ("fund",),
        "definition": "관찰할 수 없는 입력으로 평가한 자산(비상장 주식 등, 공정가치 3단계)의 평가액 ÷ 순자산(0~1). 유동성 분류가 아니며 "
                      "N-PORT 의 유동성 분류는 공개되지 않는다"},
    "fund_excess_return_12m": {
        "label": "최근 12개월 벤치마크 대비 차이", "unit": "%", "modes": ("fund",),
        "definition": "펀드 클래스의 최근 12개월 누적 총수익률 − 벤치마크 지수 ETF의 같은 12개월 누적 총수익률. 벤치마크는 투자설명서가 "
                      "비교 지수로 적은 지수를 따르는 지수 ETF(코드가 아는 지수만, 대상 펀드 자신은 쓰지 않는다)이고, 없으면 iShares Core "
                      "S&P 500 ETF 다(대상 펀드가 그 ETF 자신이면 같은 지수를 따르는 다른 ETF). 벤치마크가 대상 펀드와 같은 지수를 따르면 이 "
                      "값은 이기고 진 것이 아니라 추적 차이(보수·운용 방식 차이)이고, 다른 지수면 시장 비교다. 둘 다 N-PORT 에 공시된 월간 "
                      "총수익률(보수 차감 후, 분배금 재투자, 순자산가치 기준)을 이어 붙인 값이다. period_new 가 속한 달로 끝나는 12개월을 쓰고, "
                      "벤치마크가 그 달까지 공개되지 않았으면 두 펀드 모두 공개된 마지막 달로 끝나는 12개월을 쓴다"},
    # --- 참고·호환용(가정의 측정 지표로는 고를 수 없음) ---
    "quarterly_turnover": {
        "label": "분기 회전율", "unit": "%", "selectable": False,
        "definition": f"한 분기의 매수·매도 중 작은 쪽 ÷ 두 분기말 주식 보유액의 평균(연환산하지 않은 한 분기 수치). {SCOPE_13F}"},
    "annualized_turnover": {
        "label": "분기 회전율(연환산)", "unit": "%", "selectable": False,
        "definition": "참고 수치: 한 분기 회전율 × 4. 연간 회전율이 아니며 연간 기준과 비교하는 데 쓰지 않는다"
                      f"(연간 기준은 최근 4개 분기 회전율로 잰다). {SCOPE_13F}"},
    "filing_lag_days": {
        "label": "13F 제출 소요일", "unit": "일", "selectable": False,
        "definition": "참고 수치: 분기말부터 13F 원본 제출일까지의 날짜 수. 지연 여부는 제출 지연일(기한 대비)로 판단한다"},
}

# ---------------------------------------------------------------- 화면용 표현
# 신호 제목처럼 담당자가 그대로 읽는 문구는 코드가 만든다. 지표의 내부 이름(영문 키)을 화면에 내보내지 않는다.
METRIC_NAMES = {key: spec["label"] for key, spec in METRIC_SPECS.items()}
_COUNT_UNITS = {key: spec["unit"] for key, spec in METRIC_SPECS.items() if spec["unit"] in ("개", "건", "일", "분기")}
# 여부 지표는 건수가 아니다(징계·분쟁 공시는 IAPD 기준, 조회일 현재)
_FLAG_WORDS = {
    "adv_disclosures": ("해당 없음", "해당 있음"),
    "sec_registered": ("미등록", "등록"),
    "adv_sma_borrowings": ("해당 없음", "해당 있음"),
    "adv_sma_derivatives": ("해당 없음", "해당 있음"),
}


def metric_spec(metric: str) -> dict:
    """지표의 이름·단위·정의. 모르는 지표는 빈 설명."""
    return METRIC_SPECS.get(metric) or {"label": "측정 지표", "unit": "", "definition": ""}


def days_late_text(days) -> str:
    """제출 지연일 → '기한 대비 3일 지연' / '기한 당일 제출' / '기한 2일 전 제출'."""
    d = int(days)
    if d > 0:
        return f"기한 대비 {d}일 지연"
    return "기한 당일 제출" if d == 0 else f"기한 {-d}일 전 제출"


def fmt_pct(x: float, digits: int = 1, signed: bool = False) -> str:
    """비율(0~1) → '16.5%'. 음수는 '−16.5%'(U+2212), signed 면 양수에 '+'."""
    body = f"{abs(x) * 100:.{digits}f}%"
    if float(body[:-1]) == 0:
        return body
    return ("−" if x < 0 else "+" if signed else "") + body


def _fmt_count(x: float, unit: str) -> str:
    return f"{int(x) if float(x).is_integer() else round(float(x), 2)}{unit}"


def metric_text(metric: str, value, digits: int = 1) -> str:
    """지표 값을 담당자가 읽는 표현으로: 비율은 %, 개수는 개·건·일·분기, 여부는 있음/없음, 제출 지연일은 기한 대비."""
    if value is None:
        return "측정 불가"
    if metric in _FLAG_WORDS:
        return _FLAG_WORDS[metric][1 if value else 0]
    if metric == "filing_days_late":
        return days_late_text(value)
    if metric in _COUNT_UNITS:
        return _fmt_count(value, _COUNT_UNITS[metric])
    return fmt_pct(value, digits)


def criterion_text(metric: str, operator: str, lo, hi=None, digits: int = 1) -> str:
    """가정의 기준을 읽는 표현으로: '20.0% 이하', '−5.0% 이상', '15~25개', '0건', '기한 내 제출'."""
    if operator == "none" or lo is None:
        return ""
    if metric == "filing_days_late" and operator in ("<=", "=="):
        if lo == 0:
            return "기한 내 제출" if operator == "<=" else "기한 당일 제출"
        if operator == "<=" and lo > 0:
            return f"기한 대비 {_fmt_count(lo, '일')} 이내"
    a = _fmt_count(lo, "일") if metric == "filing_days_late" else metric_text(metric, lo, digits)
    if operator == "<=":
        return f"{a} 이하"
    if operator == "<":
        return f"{a} 미만"
    if operator == ">=":
        return f"{a} 이상"
    if operator == ">":
        return f"{a} 초과"
    if operator == "between":
        if hi is None:
            return f"{a} 이상"
        b = _fmt_count(hi, "일") if metric == "filing_days_late" else metric_text(metric, hi, digits)
        unit = _COUNT_UNITS.get(metric, "%")
        return f"{a.removesuffix(unit)}~{b}" if a.endswith(unit) and b.endswith(unit) else f"{a}~{b}"
    return a  # ==


NEAR_EDGE = 0.001  # 비율 지표: 측정값이 기준에서 0.1%p 안이면 소수 둘째 자리까지 쓴다(반올림이 판정을 가리지 않게)


def check_wording(metric: str, operator: str, value, lo, hi=None) -> tuple[str, str]:
    """(측정값, 기준) 표현. 비율 지표의 값이 기준에 가까우면(0.1%p 안, 예: 40.05% vs 40%, 20.01% vs 20%) 둘째 자리까지 쓴다:
    첫째 자리로 반올림하면 '40.1% · 기준 40.0% 이하'처럼 본문의 '40.05%'와 다르게 보이거나 판정과 어긋나 보인다."""
    v, c = metric_text(metric, value), criterion_text(metric, operator, lo, hi)
    ratio = metric not in _FLAG_WORDS and metric not in _COUNT_UNITS
    if ratio and value is not None and operator in ("<=", "<", ">=", ">", "between"):
        edges = [x for x in (lo, hi) if x is not None]
        if any(e != value and (abs(value - e) < NEAR_EDGE - 1e-12 or metric_text(metric, e) == v) for e in edges):
            v, c = metric_text(metric, value, 2), criterion_text(metric, operator, lo, hi, 2)
    return v, c


FIRM_WIDE = "운용사 전체 기준"  # 13F는 운용사가 재량권을 가진 모든 계좌의 합산이다(위탁 계좌 하나의 수치가 아님)


def breach_title(rule: str, limit, actual) -> str:
    """가이드라인 한도와 맞지 않는 수준이 13F(운용사 전체 기준)에 나타났다는 신호의 제목.

    위탁 계좌가 가이드라인을 어겼다는 뜻이 아니므로 '위반'이라고 쓰지 않는다(계좌 준수 여부는 수탁은행 보유내역으로 확인).
    규칙의 내부 이름 대신 측정값과 한도를 쓴다.
    """
    if rule in ("max_position_weight", "max_top10_weight", "max_quarterly_turnover"):
        name = {"max_position_weight": "단일 발행인 최대 비중", "max_top10_weight": "상위 10종목 비중",
                "max_quarterly_turnover": "분기 회전율"}[rule]
        a, b = fmt_pct(actual), fmt_pct(limit)
        # 소수 첫째 자리에서 한도와 같아 보이는 근소한 차이는 '초과'가 아니라 '한도 수준 도달'로 적는다
        head = "가이드라인 한도 수준 도달" if a == b else "가이드라인 한도를 넘는 수준"
        return f"{head}({FIRM_WIDE}): {name} {a} (한도 {b})"
    if rule == "min_positions":
        return (f"가이드라인 하한에 못 미치는 수준({FIRM_WIDE}): "
                f"보유 종목 수 {_fmt_count(actual, '개')} (하한 {_fmt_count(limit, '개')})")
    if rule == "max_positions":
        return (f"가이드라인 상한을 넘는 수준({FIRM_WIDE}): "
                f"보유 종목 수 {_fmt_count(actual, '개')} (상한 {_fmt_count(limit, '개')})")
    if rule == "allow_options":
        return f"가이드라인과 다른 포지션({FIRM_WIDE}): 옵션 포지션 {_fmt_count(actual, '건')} (가이드라인은 옵션 미사용)"
    # 새 규칙을 추가하고 제목을 빠뜨린 경우에도 내부 이름을 내보내지 않는다
    return f"가이드라인과 다른 수준({FIRM_WIDE})"


# ---------------------------------------------------------------- 종목·발행인 단위 집계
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


@dataclass
class IssuerAgg:
    """한 발행인의 주식 종류(종목코드)를 합친 것. 이름과 대표 종목코드는 보유액이 가장 큰 종목을 따른다."""

    code: str
    issuer: str
    cusip: str
    value_usd: float = 0.0
    cusips: list[str] = field(default_factory=list)


def issuer_code(cusip: str) -> str:
    """발행인 코드: CUSIP 앞 6자리(7~8번째 자리는 그 발행인의 증권 종류, 9번째는 검증 숫자).

    같은 신탁이 낸 상장지수펀드 여러 개도 앞 6자리가 같아 한 발행인으로 묶인다.
    """
    c = (cusip or "").strip().upper()
    return c[:6]


def equity_book(positions: list[Position]) -> dict[str, Agg]:
    """주식(SH) 현물 포지션만 CUSIP 기준으로 합산. 옵션(Put/Call)·원금(PRN)·주식 수가 0 이하인 행 제외."""
    book: dict[str, Agg] = {}
    for p in positions:
        if p.put_call or p.share_type != "SH" or not p.shares or p.shares <= 0:
            continue
        a = book.setdefault(p.cusip, Agg(p.cusip, p.issuer, p.title_class))
        a.value_usd += p.value_usd
        a.shares += p.shares
    return book


def issuer_book(positions: list[Position]) -> dict[str, IssuerAgg]:
    """주식 현물을 발행인(CUSIP 앞 6자리) 단위로 합산. 종목 단위 자료는 equity_book 에 그대로 있다."""
    book: dict[str, IssuerAgg] = {}
    for a in sorted(equity_book(positions).values(), key=lambda a: (-a.value_usd, a.cusip)):
        g = book.get(issuer_code(a.cusip))
        if g is None:
            g = book[issuer_code(a.cusip)] = IssuerAgg(issuer_code(a.cusip), a.issuer, a.cusip)
        g.value_usd += a.value_usd
        g.cusips.append(a.cusip)
    return book


def _unpriced_rows(h: Holdings) -> dict:
    """주가를 계산할 수 없어 분석에서 뺀 행(주식 수 0·금액 없음): 데이터 계층이 분리한 행 + 직접 넘어온 행."""
    rows = list(getattr(h, "excluded_rows", None) or [])
    rows += [p for p in h.positions if not p.put_call and p.share_type == "SH" and (not p.shares or p.shares <= 0)]
    return {"rows": len(rows), "value_usd": sum(p.value_usd for p in rows)}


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
    issuers = sorted(issuer_book(h.positions).values(), key=lambda g: g.value_usd, reverse=True)
    top_issuers = [
        {"issuer": g.issuer, "issuer_code": g.code, "cusip": g.cusip, "cusips": list(g.cusips),
         "value_usd": g.value_usd, "weight": g.value_usd / total_equity}
        for g in issuers[:top_n]
    ] if total_equity else []
    return {
        "period": h.filing.period,
        "accession": h.filing.accession,
        "total_reported_value_usd": total_all,
        "equity_value_usd": total_equity,
        "n_equity_positions": len(book),
        "n_issuers": len(issuers),
        "top10_weight": sum(weights[:10]),
        "max_position": top[0] if top else None,  # 종목(CUSIP) 단위 최대
        "max_issuer": top_issuers[0] if top_issuers else None,  # 발행인 단위 최대(주식 종류 합산)
        "hhi": hhi,
        "effective_n": (1 / hhi) if hhi else None,
        "option_rows": sum(1 for p in h.positions if p.put_call),
        "option_value_share": (option_value / total_all) if total_all else 0.0,
        "top_positions": top,
        "top_issuers": top_issuers,
    }


_SPLIT_RATIOS = (2, 3, 4, 5, 6, 7, 8, 10, 12, 15, 20, 25, 30, 40, 50, 100)


def _split_guess(sa: float, sb: float, pa: float | None, pb: float | None) -> float | None:
    """주식분할 의심 비율. 주식 수 비율 × 가격 비율 ≈ 1 이면 분할로 본다(같은 CUSIP의 병합은 제외)."""
    if not (sa and sb and pa and pb):
        return None
    r = sb / sa
    # 병합(역분할)은 보통 CUSIP이 새로 부여된다. 같은 CUSIP끼리 비교하므로 '주식 수 감소 × 가격 상승'은
    # 병합보다 '매도 + 주가 급등'일 가능성이 훨씬 높다(실데이터: 인텔 주가 3.2배 + 62% 매도가 1:3 병합처럼 보임).
    q = pa / pb  # 가격 비율(분할이면 대략 분할 비율 ÷ (1 + 분기 주가 변동))
    if r < 1.8 or q < 1.8:
        return None
    # 주식 수 비율 r = k × (1 + 매매 비율), 가격 비율 q = k ÷ (1 + 주가 변동).
    # 한 분기 매매는 클 수 있지만(예: 27% 매도) 주가 변동은 대개 그보다 작다 → 표준 분할 비율 k 가운데
    # 가격 쪽 어긋남에 더 큰 무게를 두어 가장 그럴듯한 k를 고른다.
    # (실데이터: O'Reilly 15:1 분할 + 약 27% 매도 → r 10.9, q 15.9. 예전 규칙은 이를 놓쳐 7.7억 달러 '매수'로 봤다.
    #  Booking 25:1 분할 + 2.4% 매수 → r 25.6, q 23.6 → 25)
    def score(k: int) -> float:
        return abs(math.log(q / k)) / 0.15 + abs(math.log(r / k)) / 0.40

    k = min(_SPLIT_RATIOS, key=score)
    # 받아들이는 범위: 분기 주가 변동 ±57% 이내, 분할 보정 후 주식 수 변화 −85%~+500%
    if abs(math.log(q / k)) > 0.45 or not (0.15 <= r / k <= 6.0):
        return None
    return k


def quarters_between(period_old: str, period_new: str) -> int:
    """두 분기말 사이의 분기 수(바로 다음 분기면 1)."""
    a, b = date.fromisoformat(period_old), date.fromisoformat(period_new)
    return round(((b.year - a.year) * 12 + (b.month - a.month)) / 3)


def _name_key(name: str) -> str:
    return "".join(ch for ch in (name or "").upper() if ch.isalnum())


def _identifier_changes(rows: list[dict]) -> list[dict]:
    """같은 분기에 한 종목코드가 사라지고 같은 발행인의 다른 종목코드가 나타난 경우를 찾는다.

    종목코드 변경(병합, 사명 변경, 본사 이전)이나 주식 종류 교체일 수 있다. 그대로 두면 '전량 매도 + 신규 편입'으로
    잡혀 회전율이 부풀기 때문에 알린다. 발행인 코드(앞 6자리)가 같은 쌍을 먼저 찾고, 남은 것 가운데 이름이 같은 쌍을 찾는다.
    """
    exited = [r for r in rows if r["status"] == "exited"]
    new = [r for r in rows if r["status"] == "new"]
    done: set[str] = set()
    found: list[dict] = []
    for key_of, basis in ((lambda r: r["issuer_code"], "발행인 코드(종목코드 앞 6자리)가 같음"),
                          (lambda r: _name_key(r["issuer"]), "발행인 이름이 같음")):
        groups: dict[str, tuple[list, list]] = defaultdict(lambda: ([], []))
        for r in exited:
            if r["cusip"] not in done:
                groups[key_of(r)][0].append(r)
        for r in new:
            if r["cusip"] not in done:
                groups[key_of(r)][1].append(r)
        for key in sorted(groups):
            ex, nw = groups[key]
            if not (key and ex and nw):
                continue
            done.update(r["cusip"] for r in ex + nw)
            value_old, value_new = sum(r["value_old_usd"] for r in ex), sum(r["value_new_usd"] for r in nw)
            found.append({
                "issuer": nw[0]["issuer"],
                "basis": basis,
                "exited": [{"cusip": r["cusip"], "issuer": r["issuer"], "value_old_usd": r["value_old_usd"],
                            "shares_old": r["shares_old"], "weight_old": r["weight_old"]} for r in ex],
                "new": [{"cusip": r["cusip"], "issuer": r["issuer"], "value_new_usd": r["value_new_usd"],
                         "shares_new": r["shares_new"], "weight_new": r["weight_new"]} for r in nw],
                "shares_unchanged": sum(r["shares_old"] for r in ex) == sum(r["shares_new"] for r in nw),
                # 종목코드만 바뀐 것이라면 실제 매매가 아닌 금액(사라진 쪽과 나타난 쪽 중 작은 금액)
                "matched_usd": min(value_old, value_new),
            })
    return found


def compare(h_old: Holdings, h_new: Holdings, top_k: int = 15) -> dict:
    a, b = equity_book(h_old.positions), equity_book(h_new.positions)
    ta = sum(x.value_usd for x in a.values())
    tb = sum(x.value_usd for x in b.values())
    rows = []
    buys = sells = price_total = trade_total = 0.0
    for cusip in sorted(set(a) | set(b)):
        pa, pb = a.get(cusip), b.get(cusip)
        va = pa.value_usd if pa else 0.0
        vb = pb.value_usd if pb else 0.0
        sa = pa.shares if pa else 0.0
        sb = pb.shares if pb else 0.0
        split = _split_guess(sa, sb, pa.price if pa else None, pb.price if pb else None)
        if pa and pb:
            # equity_book 이 주식 수 0인 행을 빼므로 두 분기 모두 주가가 있다.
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
                "issuer_code": issuer_code(cusip),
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
                "identifier_change_suspect": False,
            }
        )
    id_changes = _identifier_changes(rows)
    suspects = {x["cusip"] for g in id_changes for x in g["exited"] + g["new"]}
    for r in rows:
        r["identifier_change_suspect"] = r["cusip"] in suspects
    matched = sum(g["matched_usd"] for g in id_changes)
    m_old, m_new = portfolio_metrics(h_old), portfolio_metrics(h_new)
    avg_t = (ta + tb) / 2
    by_change = sorted(rows, key=lambda r: abs(r["weight_change_pp"]), reverse=True)
    return {
        "period_old": h_old.filing.period,
        "period_new": h_new.filing.period,
        "quarters_apart": quarters_between(h_old.filing.period, h_new.filing.period),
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
        # 종목코드 변경 의심 쌍을 매매로 보지 않았을 때의 회전율(의심 쌍이 없으면 None)
        "turnover_ex_identifier_changes": (min(buys - matched, sells - matched) / avg_t) if (id_changes and avg_t) else None,
        "identifier_changes": id_changes,
        "identifier_change_matched_usd": matched,
        "excluded_rows": {"old": _unpriced_rows(h_old), "new": _unpriced_rows(h_new)},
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


# ---------------------------------------------------------------- 여러 분기
def trailing_turnover(cmps: list[dict]) -> dict | None:
    """최근 4개 분기 회전율: min(Σ매수, Σ매도) ÷ 다섯 분기말 주식 보유액의 평균.

    cmps 는 서로 이어지는 네 분기의 compare() 결과(오래된 순). 네 건이 아니거나, 분기가 이어지지 않거나,
    한 건이 두 분기 이상을 건너뛰면 None(잴 수 없음).
    분기별 회전율(작은 쪽)을 더한 값과 다르다: Σ min(매수, 매도) ≤ min(Σ매수, Σ매도).
    """
    if len(cmps) != 4 or any(c["quarters_apart"] != 1 for c in cmps):
        return None
    if any(prev["period_new"] != cur["period_old"] for prev, cur in zip(cmps, cmps[1:])):
        return None
    values = [cmps[0]["metrics_old"]["equity_value_usd"]] + [c["metrics_new"]["equity_value_usd"] for c in cmps]
    avg = sum(values) / len(values)
    if not avg:
        return None
    buys, sells = sum(c["buys_usd"] for c in cmps), sum(c["sells_usd"] for c in cmps)
    matched = sum(c["identifier_change_matched_usd"] for c in cmps)
    return {
        "turnover": min(buys, sells) / avg,
        "buys_usd": buys,
        "sells_usd": sells,
        "avg_equity_value_usd": avg,
        "periods": [cmps[0]["period_old"]] + [c["period_new"] for c in cmps],
        "sum_of_quarterly_turnover": sum(c["turnover_estimate"] or 0.0 for c in cmps),
        "turnover_ex_identifier_changes": (min(buys - matched, sells - matched) / avg) if matched else None,
        "identifier_change_periods": [c["period_new"] for c in cmps if c["identifier_changes"]],
    }


def window_summary(cmps: list[dict]) -> dict | None:
    """이어지는 분기 비교 여러 건 → 구간 전체의 보유액 변화를 주가 효과와 매매 효과로 나눈 누적 합계.

    분기마다 항등식이 성립하므로 합계도 성립한다: 끝 보유액 − 시작 보유액 = Σ주가효과 + Σ매매효과.
    비중(share)은 두 효과가 전체 변화와 같은 방향일 때만 낸다(방향이 엇갈리면 100%를 넘어 오해를 부른다).
    """
    if not cmps or any(prev["period_new"] != cur["period_old"] for prev, cur in zip(cmps, cmps[1:])):
        return None
    start = cmps[0]["metrics_old"]["equity_value_usd"]
    end = cmps[-1]["metrics_new"]["equity_value_usd"]
    price = sum(c["price_effect_total_usd"] for c in cmps)
    trade = sum(c["trade_effect_total_usd"] for c in cmps)
    change = end - start
    same_direction = change != 0 and price * change >= 0 and trade * change >= 0
    return {
        "period_start": cmps[0]["period_old"],
        "period_end": cmps[-1]["period_new"],
        "quarters": sum(c["quarters_apart"] for c in cmps),
        "equity_value_start_usd": start,
        "equity_value_end_usd": end,
        "change_usd": change,
        "change_pct": (end / start - 1) if start else None,
        "price_effect_usd": price,
        "trade_effect_usd": trade,
        "price_effect_share": (price / change) if same_direction else None,
        "trade_effect_share": (trade / change) if same_direction else None,
        "net_selling_quarters": sum(1 for c in cmps if c["trade_effect_total_usd"] < 0),
        "identity_residual_usd": change - (price + trade),
    }


def holding_age(history: list[Holdings]) -> dict | None:
    """보유 기간: 최신 분기에 보유한 발행인이 연속해서 몇 분기째 보고됐는가(보유액 가중).

    history 는 분기 보유내역(오래된 순, 마지막이 기준 분기). 기준 분기에서 거슬러 올라가며 분기가 빠짐없이 이어지는
    구간만 쓴다. 발행인(CUSIP 앞 6자리) 단위로 세므로 종목코드 변경·주식 종류 교체에는 끊기지 않는다.
    보유 분기 수 = 연속해서 나타난 분기말 수 − 1 (이번 분기에 처음 나타나면 0, 구간 내내 보유했으면 구간 길이 − 1).
    구간 처음부터 보유한 발행인은 실제로는 더 오래 보유했을 수 있으므로 평균은 '최소' 값이다.
    """
    if not history:
        return None
    chain = [history[-1]]
    for h in reversed(history[:-1]):
        if quarters_between(h.filing.period, chain[-1].filing.period) != 1:
            break
        chain.append(h)
    books = [issuer_book(h.positions) for h in chain]  # books[0] 이 기준 분기
    latest = books[0]
    total = sum(g.value_usd for g in latest.values())
    if not total:
        return None
    n = len(chain)
    rows = []
    for code, g in latest.items():
        seen = 1
        while seen < n and code in books[seen]:
            seen += 1
        rows.append({
            "issuer": g.issuer, "issuer_code": code, "cusip": g.cusip, "weight": g.value_usd / total,
            "quarters_held": seen - 1, "held_since": chain[seen - 1].filing.period,
            "whole_window": seen == n,  # 구간 처음부터 보유 → 실제 보유 기간은 더 길 수 있음
        })
    rows.sort(key=lambda r: -r["weight"])

    def share_at_least(q: int) -> float | None:
        return sum(r["weight"] for r in rows if r["quarters_held"] >= q) if n > q else None

    return {
        "period_end": chain[0].filing.period,
        "period_start": chain[-1].filing.period,
        "quarter_ends": n,
        "max_measurable_quarters": n - 1,
        "value_weighted_quarters": sum(r["weight"] * r["quarters_held"] for r in rows),
        "held_4q_share": share_at_least(4),
        "held_8q_share": share_at_least(8),
        "whole_window_share": sum(r["weight"] for r in rows if r["whole_window"]),
        "new_this_quarter_share": sum(r["weight"] for r in rows if r["quarters_held"] == 0) if n > 1 else None,
        "positions": rows,
    }


# ---------------------------------------------------------------- 가이드라인·후보 신호
def check_mandate(metrics: dict, turnover: float | None, mandate: dict) -> list[dict]:
    """위탁 가이드라인(사용자 입력) 대비 공시 보유내역 점검. 단일 종목 한도는 발행인 단위(주식 종류 합산)로 본다."""
    out = []

    def breach(rule, limit, actual):
        out.append({"rule": rule, "limit": limit, "actual": actual})

    mp = metrics.get("max_issuer") or metrics.get("max_position") or {}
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
    """분기말부터 제출일까지의 날짜 수(참고용). 지연 여부는 edgar.days_past_deadline 로 판단한다."""
    return (date.fromisoformat(filing_date) - date.fromisoformat(period)).days


_AMEND_WORDS = {"RESTATEMENT": "전체 재작성", "NEW HOLDINGS": "추가 보유"}


def amendment_summary(composition: list[dict]) -> str:
    """반영한 정정 공시를 유형별로: '전체 재작성 1건', '추가 보유 2건', '전체 재작성 1건, 추가 보유 1건'."""
    used = [c for c in composition if c.get("used") and c["form"].endswith("/A")]
    parts = []
    for kind, word in _AMEND_WORDS.items():
        n = sum(1 for c in used if c.get("applied_as") == kind)
        if n:
            parts.append(f"{word} {n}건")
    return ", ".join(parts)


def _periods_text(periods: list[str]) -> str:
    return ", ".join(sorted(periods)) + " 분기"


def screen_flags(
    cmp: dict,
    *,
    mandate: dict | None = None,
    profile=None,
    quarter_info: dict | None = None,
    holdings: dict[str, Holdings] | None = None,
    as_of: date | None = None,
    t: dict = THRESHOLDS,
) -> list[dict]:
    """결정론적 1차 스크리닝 → '후보' 위험 신호. 확정은 에이전트 조사 + 반대 측 검증 이후.

    holdings: {분기말: 정정을 반영한 분기 보유내역}. 주면 공시 자체의 주의 사항(비공개 처리, 표지 합계 불일치,
    결합 보고·다른 운용사 포함, 반영한 정정 공시)도 신호로 낸다.
    """
    flags: list[dict] = []

    def add(code, title, hint, ident="", **facts):
        # key: 같은 사실을 가리키는 신호인지 판별하는 값(제목 문구와 무관하게 유지)
        flags.append({"code": code, "title": title, "severity_hint": hint, "facts": facts, "key": f"{code}|{ident}"})

    m_new = cmp["metrics_new"]
    chg = cmp["equity_value_change_pct"]
    if chg is not None and chg <= t["aum_drop_pct"]:
        add("AUM_DROP", f"13F 주식 보유액 급감: {fmt_pct(chg, signed=True)}", "high" if chg <= -0.4 else "medium",
            change_pct=chg, price_effect_usd=cmp["price_effect_total_usd"],
            trade_effect_usd=cmp["trade_effect_total_usd"])
    if chg is not None and chg >= t["aum_surge_pct"]:
        add("AUM_SURGE", f"13F 주식 보유액 급증: {fmt_pct(chg, signed=True)} (운용 용량 점검 필요)", "medium",
            change_pct=chg, price_effect_usd=cmp["price_effect_total_usd"],
            trade_effect_usd=cmp["trade_effect_total_usd"])
    if cmp["top10_change_pp"] >= t["top10_up_pp"]:
        add("CONCENTRATION_UP",
            f"상위 10종목 비중 상승: {fmt_pct(cmp['metrics_old']['top10_weight'])} → {fmt_pct(m_new['top10_weight'])}",
            "medium", top10_old=cmp["metrics_old"]["top10_weight"], top10_new=m_new["top10_weight"])
    mp = m_new.get("max_issuer") or m_new.get("max_position")
    if mp and mp["weight"] >= t["max_position_weight"]:
        classes = len(mp.get("cusips") or [mp["cusip"]])
        merged = f" (주식 종류 {classes}개 합산)" if classes > 1 else ""
        add("SINGLE_NAME_HEAVY", f"단일 발행인 비중 과다: {mp['issuer']} {fmt_pct(mp['weight'])}{merged}", "medium",
            issuer=mp["issuer"], cusip=mp["cusip"], cusips=list(mp.get("cusips") or [mp["cusip"]]), weight=mp["weight"])
    to = cmp["turnover_estimate"]
    if to is not None and to >= t["quarterly_turnover"]:
        add("TURNOVER_HIGH", f"분기 회전율 높음: {fmt_pct(to)}", "medium", turnover=to)
    n_old = cmp["metrics_old"]["n_equity_positions"]
    if n_old and abs(cmp["position_count_change"]) / n_old >= t["position_count_shift"]:
        add("POSITION_COUNT_SHIFT", f"보유 종목 수 급변: {n_old}개 → {m_new['n_equity_positions']}개", "low",
            n_old=n_old, n_new=m_new["n_equity_positions"])
    for r in cmp["new_positions"]:
        if r["weight_new"] >= t["large_new_position"]:
            add("LARGE_NEW_POSITION", f"대형 신규 편입: {r['issuer']} (비중 {fmt_pct(r['weight_new'])})", "low",
                ident=r["cusip"], cusip=r["cusip"], issuer=r["issuer"], weight_new=r["weight_new"],
                identifier_change_suspect=r.get("identifier_change_suspect", False))
    for r in cmp["exited_positions"]:
        if r["weight_old"] >= t["large_exit"]:
            add("LARGE_EXIT", f"대형 전량 매도: {r['issuer']} (직전 비중 {fmt_pct(r['weight_old'])})", "low",
                ident=r["cusip"], cusip=r["cusip"], issuer=r["issuer"], weight_old=r["weight_old"],
                identifier_change_suspect=r.get("identifier_change_suspect", False))
    if m_new["option_value_share"] >= t["option_value_share"]:
        add("OPTIONS_USAGE",
            f"옵션 비중 높음: 기초자산 기준 {fmt_pct(m_new['option_value_share'])}, {m_new['option_rows']}건", "medium",
            option_value_share=m_new["option_value_share"], option_rows=m_new["option_rows"])
    if mandate:
        # 같은 사실을 일반 신호와 가이드라인 신호로 두 번 세지 않는다 → 일반 신호를 가이드라인 신호에 합친다.
        merge_into = {"max_position_weight": "SINGLE_NAME_HEAVY", "allow_options": "OPTIONS_USAGE"}
        for b in check_mandate(m_new, to, mandate):
            facts = dict(b)
            if b["rule"] == "max_position_weight" and mp:
                facts.update(issuer=mp["issuer"], cusip=mp["cusip"], cusips=list(mp.get("cusips") or [mp["cusip"]]))
            if b["rule"] == "allow_options":
                facts.update(option_value_share=m_new["option_value_share"])
            dup = merge_into.get(b["rule"])
            if dup and any(f["code"] == dup for f in flags):
                flags[:] = [f for f in flags if f["code"] != dup]
                facts["merged_from"] = dup
            add("MANDATE_BREACH", breach_title(b["rule"], b["limit"], b["actual"]), "high", ident=b["rule"], **facts)
    for period, info in (quarter_info or {}).items():
        if info.get("amendments") and period not in (holdings or {}):  # 정정 반영 여부를 모르는 분기
            add("AMENDED_FILING", f"{period} 분기 13F 정정 공시 있음", "low", ident=period,
                period=period, amendments=[f.accession for f in info["amendments"]])
        orig = info.get("original")
        if orig:
            late = days_past_deadline(orig.period, orig.filing_date)
            if late > t["filing_days_late"]:
                deadline = filing_deadline(orig.period).isoformat()
                add("LATE_FILING", f"{period} 분기 13F 지연 제출: {days_late_text(late)} (제출 기한 {deadline})", "medium",
                    ident=period, period=period, days_late=late, deadline=deadline, filing_date=orig.filing_date)
    # 공시 자체의 주의 사항(표지와 정정 공시에서 읽은 것)
    hs = sorted((holdings or {}).items())
    for period, h in hs:
        used = [c for c in h.composition if c.get("used") and c["form"].endswith("/A")]
        skipped = [c for c in h.composition if c.get("role") == "skipped"]
        if used:
            relabelled = any(c.get("amendment_type") and c.get("amendment_type") != c.get("applied_as") for c in used)
            note = " ('추가 보유'로 표시된 공시가 표 전체를 다시 담아 전체 재작성으로 처리)" if relabelled else ""
            add("AMENDMENT_APPLIED", f"{period} 분기 13F 정정 공시 반영: {amendment_summary(h.composition)}{note}", "low",
                ident=period, period=period, composition_label=h.composition_label,
                amendments=[{"accession": c["accession"], "amendment_type": c.get("amendment_type"),
                             "applied_as": c.get("applied_as"), "accepted_date": c.get("accepted_date")} for c in used])
        if skipped:
            add("AMENDED_FILING", f"{period} 분기 13F 정정 공시 {len(skipped)}건 미반영(정정 유형을 확인하지 못함)", "low",
                ident=period, period=period, amendments=[c["accession"] for c in skipped])
    confidential = [(p, h) for p, h in hs if h.confidential_omitted]
    if confidential:
        added = sum(1 for _, h in confidential for c in h.composition if c.get("role") == "added")
        tail = f" (이후 공개된 추가 보유 공시 {added}건 반영)" if added else ""
        add("CONFIDENTIAL_OMITTED",
            f"13F에 비공개 처리로 빠진 보유 종목 있음: {_periods_text([p for p, _ in confidential])}{tail}", "medium",
            periods=[p for p, _ in confidential], amendments_added=added,
            effect="종목 수·집중도·매매 규모가 실제보다 작게 보일 수 있음")
    mismatched = [(p, h) for p, h in hs if h.reconciled is False]
    if mismatched:
        add("TOTALS_MISMATCH", f"13F 표지 합계와 보유내역 불일치: {_periods_text([p for p, _ in mismatched])}", "medium",
            periods=[p for p, _ in mismatched], details={p: h.reconcile_note for p, h in mismatched})
    combination = [p for p, h in hs if h.cover and h.cover.report_type == "13F COMBINATION REPORT"]
    if combination:
        add("COMBINATION_REPORT",
            f"13F 결합 보고서(보유 종목 일부는 다른 운용사 13F에 보고됨): {_periods_text(combination)}", "low",
            periods=combination, report_type="13F COMBINATION REPORT")
    others = [(p, h.cover.other_managers_count) for p, h in hs if h.cover and (h.cover.other_managers_count or 0) > 0]
    if others:
        counts = sorted({n for _, n in others})
        n_text = f"{counts[0]}곳" if len(counts) == 1 else f"{counts[0]}~{counts[-1]}곳"
        add("OTHER_MANAGERS_INCLUDED",
            f"13F 보고에 다른 운용사 {n_text}이 함께 포함됨(투자 재량 공유): {_periods_text([p for p, _ in others])}", "low",
            periods=[p for p, _ in others], other_managers_count={p: n for p, n in others})
    if profile is not None:
        basis = "기준 시점 Form ADV" if as_of else "IAPD 기준, 조회일 현재"  # 과거 시점 값은 tools.Investigation._profile_as_of
        if profile.has_disclosures:
            add("ADV_DISCLOSURES", f"징계·분쟁 공시 해당 있음({basis})", "high", crd=profile.crd)
        if profile.sec_registered is False:  # None: 그 시점 등록 여부를 알 수 없음(신호로 만들지 않는다)
            add("NOT_SEC_REGISTERED", f"SEC 등록 투자자문사가 아님({basis})", "medium", crd=profile.crd)
        ref = as_of or date.today()
        if profile.adv_filing_date and (ref - date.fromisoformat(profile.adv_filing_date)) > timedelta(
            days=t["adv_stale_days"]
        ):
            add("ADV_STALE", f"등록 서류(Form ADV) 갱신 지연: 최근 제출 {profile.adv_filing_date}", "low",
                adv_filing_date=profile.adv_filing_date)
    for i, f in enumerate(flags, 1):
        f["id"] = f"F{i}"
    return flags


# ---------------------------------------------------------------- 근거 자료의 모양(도구가 근거 저장소에 넣는 data / display)
# data 는 에이전트가 보고 수치 대조에도 쓰인다 → 판단에 필요한 값만 넣는다. 화면에만 필요한 긴 표는 display 로 보낸다.
def _r4(x, n: int = 4):
    return None if x is None else round(float(x), n)


def _usd(x):
    return None if x is None else round(float(x))


_AMEND_TYPE_WORDS = {"RESTATEMENT": "전체 재작성", "NEW HOLDINGS": "추가 보유"}
_ROLE_WORDS = {"base": "기준", "added": "추가 반영", "replaced": "대체됨", "skipped": "반영 안 함"}
_OWNERSHIP_BANDS = {"NA": "5% 미만", "A": "5% 이상 10% 미만", "B": "10% 이상 25% 미만", "C": "25% 이상 50% 미만",
                    "D": "50% 이상 75% 미만", "E": "75% 이상", "F": "기타(Schedule B 참고)"}


def amendment_type_label(kind: str | None) -> str:
    """정정 유형 → '전체 재작성' / '추가 보유' / '유형 미확인'."""
    return _AMEND_TYPE_WORDS.get(kind or "", "유형 미확인")


def value_unit_text(check: dict | None) -> str:
    """금액 단위 점검 결과를 한 문장으로. 주당 금액으로 단위를 고쳐 읽었거나(applied) 확인이 필요하면(suspect)
    데이터 계층의 문구(예: '이 공시는 금액을 천 달러 단위로 적은 것으로 보여 1,000배로 환산했다(…)')를 그대로 쓴다."""
    if not check:
        return ""
    if check.get("applied") or check.get("suspect"):
        return check.get("note") or ""
    assumed = {"USD": "달러", "USD_THOUSANDS": "천 달러"}.get(check.get("assumed"), "달러")
    implied = check.get("implied")
    if implied == check.get("assumed"):
        tail = "주당 금액 점검과 일치"
    elif implied == "AMBIGUOUS":
        tail = "주당 금액 점검으로는 판단 보류"
    else:
        tail = "주당 금액을 점검할 행이 적어 판단 보류"
    return f"금액 단위 {assumed}(제출일 기준으로 읽음), {tail}"


def filing_facts(h: Holdings, period: str, original=None) -> tuple[dict, dict]:
    """정정을 반영한 분기 보유내역 → (근거 data, 화면 display 추가분).

    data 에는 담당자·반대 측이 공시 자체를 믿을 수 있는지 판단할 재료를 담는다: 반영한 정정(유형), 표지 합계 대조,
    비공개 처리 표시, 보고 유형·다른 운용사 포함, 금액 단위 점검, 제출 기한 대비 지연일.
    original: 그 분기의 원본 13F-HR(제출 기한 판단 기준). 없으면 기준 공시로 판단한다.
    """
    f = h.filing
    timely = original or f
    late = days_past_deadline(period, timely.filing_date)
    cover = h.cover
    excluded = list(h.excluded_rows or [])
    amendments = [{
        "accession": c["accession"], "amendment_type": c.get("amendment_type"),
        "type_label": amendment_type_label(c.get("amendment_type")), "applied_as": c.get("applied_as"),
        "role": c["role"], "role_label": _ROLE_WORDS.get(c["role"], c["role"]), "accepted_date": c.get("accepted_date"),
    } for c in h.composition if c["form"].endswith("/A")]
    data = {
        "period": period,
        "filing_date": f.filing_date,
        "form": f.form,
        "accession": f.accession,
        "rows": len(h.positions),
        "total_reported_value_usd": _usd(sum(p.value_usd for p in h.positions)),
        "composition_label": h.composition_label or "원본",
        "amendments": amendments,
        "original_filing_date": timely.filing_date,
        "deadline": filing_deadline(period).isoformat(),
        "days_past_deadline": late,
        "deadline_status": days_late_text(late),
        "report_type": cover.report_type if cover else None,
        "other_managers_count": cover.other_managers_count if cover else None,
        "confidential_omitted": h.confidential_omitted,
        "reconciled": h.reconciled,
        "reconcile_note": h.reconcile_note,
        "rows_parsed": h.rows_parsed,
        "table_entry_total": h.table_entry_total,
        "value_parsed_usd": _usd(h.value_parsed_usd),
        "table_value_total_usd": _usd(h.table_value_total_usd),
        "value_unit_note": value_unit_text(h.value_unit_check),
        "excluded_rows": len(excluded),
        "notes": list(h.notes),
    }
    if excluded:
        data["excluded_value_usd"] = _usd(sum(p.value_usd for p in excluded))
    m = portfolio_metrics(h)
    display = {
        "composition": [dict(c) for c in h.composition],
        "excluded_rows": [{"issuer": p.issuer, "cusip": p.cusip, "value_usd": _usd(p.value_usd), "shares": p.shares}
                          for p in excluded],
        "top_issuers": [{"issuer": g["issuer"], "issuer_code": g["issuer_code"], "cusips": g["cusips"],
                         "value_usd": _usd(g["value_usd"]), "weight": _r4(g["weight"])} for g in m["top_issuers"]],
    }
    return data, display


def filing_brief(data: dict) -> dict:
    """분기 비교 결과에 함께 붙이는 공시 요약(근거 data 에서 고른 값)."""
    keys = ("composition_label", "days_past_deadline", "deadline_status", "reconciled", "confidential_omitted",
            "report_type", "other_managers_count", "excluded_rows")
    return {k: data.get(k) for k in keys}


def ttm_view(ttm: dict | None) -> dict | None:
    """최근 4개 분기 회전율 → 근거 data 용(반올림)."""
    if not ttm:
        return None
    out = {"value": _r4(ttm["turnover"]), "buys_usd": _usd(ttm["buys_usd"]), "sells_usd": _usd(ttm["sells_usd"]),
           "avg_equity_value_usd": _usd(ttm["avg_equity_value_usd"]), "periods": list(ttm["periods"])}
    if ttm.get("turnover_ex_identifier_changes") is not None:
        out["value_ex_identifier_changes"] = _r4(ttm["turnover_ex_identifier_changes"])
        out["identifier_change_periods"] = list(ttm["identifier_change_periods"])
    return out


def window_view(w: dict | None) -> dict | None:
    """구간 합계(주가 효과·매매 효과 누적) → 근거 data 용."""
    if not w:
        return None
    return {
        "period_start": w["period_start"], "period_end": w["period_end"], "quarters": w["quarters"],
        "equity_value_start_usd": _usd(w["equity_value_start_usd"]), "equity_value_end_usd": _usd(w["equity_value_end_usd"]),
        "change_usd": _usd(w["change_usd"]), "change_pct": _r4(w["change_pct"]),
        "price_effect_usd": _usd(w["price_effect_usd"]), "trade_effect_usd": _usd(w["trade_effect_usd"]),
        "price_effect_share": _r4(w["price_effect_share"]), "trade_effect_share": _r4(w["trade_effect_share"]),
        "net_selling_quarters": w["net_selling_quarters"],
    }


def age_view(age: dict | None) -> tuple[dict | None, list[dict]]:
    """보유 기간 → (근거 data 요약, 화면용 발행인별 표)."""
    if not age:
        return None, []
    data = {
        "period_start": age["period_start"], "period_end": age["period_end"], "quarter_ends": age["quarter_ends"],
        "holding_age_quarters": _r4(age["value_weighted_quarters"], 2),
        "held_4q_share": _r4(age["held_4q_share"]), "held_8q_share": _r4(age["held_8q_share"]),
        "whole_window_share": _r4(age["whole_window_share"]), "new_this_quarter_share": _r4(age["new_this_quarter_share"]),
    }
    rows = [{"issuer": r["issuer"], "issuer_code": r["issuer_code"], "cusip": r["cusip"], "weight": _r4(r["weight"]),
             "quarters_held": r["quarters_held"], "held_since": r["held_since"], "whole_window": r["whole_window"]}
            for r in age["positions"]]
    return data, rows


def trend_row(c: dict, ttm: dict | None, filing: dict | None = None) -> dict:
    """여러 분기 추이의 한 줄(그 분기와 직전 분기 비교)."""
    mo, mn = c["metrics_old"], c["metrics_new"]
    mi = mn.get("max_issuer") or {}
    old_eq = mo["equity_value_usd"]
    row = {
        "period": c["period_new"],
        "equity_value_usd": _usd(mn["equity_value_usd"]),
        "equity_value_change_pct": _r4(c["equity_value_change_pct"]),
        "price_effect_usd": _usd(c["price_effect_total_usd"]),
        "trade_effect_usd": _usd(c["trade_effect_total_usd"]),
        "net_flow_ratio": _r4(c["trade_effect_total_usd"] / old_eq) if old_eq else None,
        "n_equity_positions": mn["n_equity_positions"],
        "top10_weight": _r4(mn["top10_weight"]),
        "max_position_weight": _r4(mi.get("weight")),
        "max_position_issuer": mi.get("issuer"),
        "quarterly_turnover": _r4(c["turnover_estimate"]),
        "turnover_ttm": _r4(ttm["turnover"]) if ttm else None,
        "option_rows": mn["option_rows"],
    }
    if c["identifier_changes"]:
        row["identifier_change_suspects"] = len(c["identifier_changes"])
    if filing:
        row["composition_label"] = filing.get("composition_label")
        row["days_past_deadline"] = filing.get("days_past_deadline")
    return row


def coverage_view(period: str, equity_value_usd: float | None, snapshot) -> dict | None:
    """13F 포착 비율: 그 분기말 13F 주식 보유액 ÷ 그 분기말에 공개돼 있던 규제 기준 운용자산."""
    raum = getattr(snapshot, "raum_total_usd", None) if snapshot is not None else None
    ratio = coverage_13f_ratio(equity_value_usd, raum)
    if ratio is None:
        return None
    return {"period": period, "equity_value_usd": _usd(equity_value_usd), "raum_usd": raum,
            "raum_file_date": getattr(snapshot, "file_date", None), "raum_adv_filing_date": getattr(snapshot, "adv_filing_date", None),
            "ratio": _r4(ratio)}


def _plain(x):
    from dataclasses import asdict, is_dataclass

    return asdict(x) if is_dataclass(x) else dict(x)


def adv_facts(part, history: list, *, crd: int, as_of: str | None = None, coverage: dict | None = None) -> tuple[dict, dict]:
    """Form ADV Part 1(최신 제출분)과 SEC 월간 자료의 분기말 시점 값 → (근거 data, 화면 display).

    part: AdvPart1 또는 None. as_of 뒤에 제출된 문서면 값이 비어 있으므로(filing_date 없음) 그때는 history 의
    마지막 시점 값을 쓴다. history: AdvSnapshot 목록(오래된 순, 분기말 시점).
    규제 기준 운용자산 1년 변화는 마지막 분기말 시점 값과 그 4개 분기말 전 시점 값을 비교한다.
    """
    snaps = [s for s in history if getattr(s, "in_file", False)]
    use_part = part is not None and getattr(part, "filing_date", None) is not None
    latest = snaps[-1] if snaps else None
    src = part if use_part else latest
    notes: list[str] = []
    if part is not None and not use_part:  # 원래 문구(display.parse_notes)에는 내부 함수 이름이 있어 담당자용으로 다시 쓴다
        notes.append("최신 Form ADV Part 1 문서는 분석 기준 시점 뒤에 제출됐거나 제출일을 알 수 없어 쓰지 않음"
                     if as_of else "Form ADV Part 1 문서를 읽지 못함(사유는 화면의 문서 읽기 메모 참고)")
    if not use_part and latest is not None:
        notes.append(f"값은 SEC 월간 투자자문사 자료({latest.file_date} 기준 파일, {latest.requested_date} 시점)에서 읽음")
    if part is not None and use_part and part.parse_notes:
        notes += [f"Form ADV 문서 읽기: {n}" for n in part.parse_notes]

    def get(attr):
        return getattr(src, attr, None) if src is not None else None

    def flag(v):
        return None if v is None else bool(v)

    item11_yes = get("item11_yes")
    owners = (part.owners if use_part else None) or []
    change = None
    if len(history) >= 5:
        earlier, later = history[-5], history[-1]
        rc = raum_change(earlier, later)
        if rc is not None:
            change = {"from_date": earlier.requested_date, "to_date": later.requested_date,
                      "from_usd": rc["earlier_usd"], "to_usd": rc["later_usd"], "change_usd": rc["change_usd"],
                      "change_pct": _r4(rc["change_pct"]), "from_adv_filing_date": rc["earlier_filing_date"],
                      "to_adv_filing_date": rc["later_filing_date"], "same_filing": rc["same_filing"]}
            if rc["same_filing"]:
                notes.append("1년 전과 같은 Form ADV 제출분의 값이라 변화가 없어도 운용 규모가 안정적이라는 뜻은 아님")
    data = {
        "crd": crd,
        "name": get("name"),
        "source": ("IAPD Form ADV Part 1 문서(최신 제출분)" if use_part
                   else "SEC 월간 등록 투자자문사 자료" if latest is not None else None),
        "adv_filing_date": part.filing_date if use_part else get("adv_filing_date"),
        "filing_type": part.filing_type if use_part else None,
        "raum_total_usd": get("raum_total_usd"),
        "raum_discretionary_usd": get("raum_discretionary_usd"),
        "raum_non_discretionary_usd": get("raum_non_discretionary_usd"),
        "accounts_total": get("accounts_total"),
        "accounts_discretionary": get("accounts_discretionary"),
        "employees": get("employees"),
        "employees_investment": get("employees_investment"),
        "sma_borrowings": flag(get("sma_borrowings")),
        "sma_derivatives": flag(get("sma_derivatives")),
        "item11_any_yes": None if item11_yes is None else bool(item11_yes),
        "item11_yes": item11_yes,
        "control_persons": [{"name": o.name, "title": o.title, "date_acquired": o.date_acquired,
                             "ownership_band": _OWNERSHIP_BANDS.get(o.ownership_code or "", o.ownership_code)}
                            for o in owners if o.control_person][:12] or None,
        "history": [{"date": s.requested_date, "file_date": s.file_date, "adv_filing_date": s.adv_filing_date,
                     "raum_total_usd": s.raum_total_usd, "accounts_total": s.accounts_total} for s in snaps],
        "raum_change": change,
        "coverage_13f": coverage,
        "as_of": as_of,
        "notes": notes,
    }
    display = {
        "client_types": part.client_types if use_part else None,
        "sma_asset_mix": part.sma_asset_mix if use_part else None,
        "sma_exposure": part.sma_exposure if use_part else None,
        "sma_exposure_narrative": part.sma_exposure_narrative if use_part else None,
        "item11": part.item11 if use_part else None,
        "owners": [_plain(o) for o in (part.owners or [])] if use_part else None,
        "indirect_owners": [_plain(o) for o in (part.indirect_owners or [])] if use_part else None,
        "parse_notes": list(part.parse_notes) if part is not None else None,
        "history": [{"requested_date": s.requested_date, "file_date": s.file_date, "in_file": s.in_file,
                     "adv_filing_date": s.adv_filing_date, "raum_total_usd": s.raum_total_usd,
                     "accounts_total": s.accounts_total, "employees": s.employees,
                     "employees_investment": s.employees_investment, "sma_borrowings": s.sma_borrowings,
                     "sma_derivatives": s.sma_derivatives, "item11_yes": s.item11_yes, "source_url": s.source_url,
                     "notes": list(s.notes)} for s in history],
    }
    return data, display


def adv_metric(data: dict, metric: str):
    """Form ADV 근거 data → 가정 측정값. 잴 수 없으면 None."""
    if metric == "raum_change_pct":
        ch = data.get("raum_change")
        return None if not ch or ch["same_filing"] or ch["change_pct"] is None else ch["change_pct"]
    if metric == "coverage_13f_ratio":
        cov = data.get("coverage_13f")
        return cov["ratio"] if cov else None
    if metric in ("adv_sma_borrowings", "adv_sma_derivatives"):
        v = data.get(metric.removeprefix("adv_"))
        return None if v is None else int(v)
    return None
