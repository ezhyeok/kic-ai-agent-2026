"""펀드 모드 조사(FundInvestigation): 등록 펀드(ETF·공모펀드) 한 개가 스스로 밝힌 약속(투자설명서의 투자목적·주요 투자전략)대로
운용되는지 공개 공시로 다시 확인한다. 자료는 diligent/fund_source.py 의 FundSource(Form N-PORT 공개분, Form N-CEN, 찾으면 투자자문사의
IAPD·Form ADV).

tools.Investigation 을 그대로 쓰고 펀드에 맞지 않는 부분만 바꾼다. 운용사 모드의 동작은 바꾸지 않는다.
- 대상: 시리즈 ID 문자열. 운용사 모드 도구의 'cik' 입력 자리에 'series_id' 를 받고 안에서 시리즈 번호(fund_source.series_key)로 바꾼다.
  대상 펀드는 하네스가 사용자의 입력(티커·시리즈 ID)으로 정해 미리 등록하고, 펀드 검색이 돌려준 시리즈도 쓸 수 있다.
- 공시 분기: NPORT-P 보고 기준일(회계 분기말). 제출 기한은 보고 기준일 + 60일이다(13F 의 45일 규칙을 쓰지 않는다).
- 정정: N-PORT 정정은 보고서 전체를 다시 낸다(가장 늦게 접수된 공시가 앞선 공시를 대체).
- 주식이 아닌 자산: 주식 지표(종목 수, 집중도, 회전율, 보유 기간)는 주식 보유액 기준으로 그대로 재고, 채권·현금성·파생상품·구조화 채권과
  공정가치 3단계 자산은 자산 구성(asset_mix)으로 따로 본다. 펀드 지표(주식 비중, 현금성 비중, 파생상품 포지션 수, 공정가치 3단계 비중)는
  자산 구성에서 잰다.
- 자금 흐름: 운용사 모드의 등록 펀드 자금 유출입 도구를 그대로 쓰되, ETF 이면 판매·환매를 설정·환매로 읽도록 메모를 바꾼다.
- 성과: 펀드가 N-PORT 에 공시한 월간 총수익률과 벤치마크 지수 ETF(performance.benchmark_config, 기본 IVV)의 같은 달 수익률을 견준다
  (fund_returns 도구). 13F 보유 종목으로 추정하는 성과 도구(performance, performance_trend)는 펀드 모드에서 쓰지 않는다.
  벤치마크가 대상 펀드와 같은 지수를 따르면(예: VOO 와 IVV) 차이를 추적 차이로 다루고(벤치마크 대비 낮은 수익률 신호를 만들지 않는다),
  대상 펀드가 벤치마크 자신이면(IVV) 같은 지수를 따르는 다른 ETF(fund_performance.SAME_INDEX_PEERS)와 견준다.
- 구성 변화: 두 공시 사이 새로 편입·편출된 종목(발행인 기준), 계속 보유한 종목의 비중 변화, 수익률에 더하고 뺀 종목
  (diligent/composition.py). 성과 도구가 같은 두 공시로 만들고, 실행 결과의 구성 변화 구획(composition_section)은 최근 두 공개 공시와
  (다르면) 점검 구간을 견주며 화면 문장은 근거 대조를 통과한 것만 싣는다.
- 운용사 도구(IAPD·Form ADV·브로셔): N-CEN 으로 찾은 투자자문사에만 쓴다. 못 찾았으면 한국어로 이유를 돌려준다.
- 지표: 펀드에 맞는 지표만 고를 수 있고, 운용사 모드와 같은 이름의 지표는 정의를 펀드 기준으로 바꿔 보여 준다(FUND_METRIC_DEFINITIONS).
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field

from . import composition as comp
from . import edgar, grounding, nport, skills
from . import fund_performance as fperf
from . import performance as _performance
from .analytics import METRIC_SPECS, THRESHOLDS, days_late_text, equity_book, filing_facts, fmt_pct, screen_flags
from .fund_performance import compound as _compound, latest_common_window, months_back as _months_back, window_returns  # noqa: F401
from .fund_source import FundSource, nport_days_late, nport_deadline, series_id_of, series_key
from .sec_client import SecAccessError
from .tools import (_UNIT_HINT, FILING_SIGNALS, MANDATE_RULE_METRICS, MAX_TREND_QUARTERS, S_INT, S_STR, SIGNAL_METRICS,
                    Investigation, ToolInputError, ToolSpec, _obj, _options, _r, _top_holdings)

FUND_SKILL = "reviewing-registered-funds"
_SERIES_ID = re.compile(r"S\d{9}")

# ---------------------------------------------------------------- 지표: 펀드 모드에서 고를 수 있는 것과 그 정의
# 운용사 모드와 같은 이름의 지표는 계산이 같고(주식 보유액 기준) 정의 문구만 펀드 기준으로 바꾼다.
FUND_METRIC_DEFINITIONS = {
    "n_equity_positions": "N-PORT에 보고된 이 펀드의 주식 종목 수(보통주·우선주와 다른 등록 펀드, 종목코드 기준. 채권·현금성·파생상품 "
                          "제외). 펀드 한 개의 공시 분기말 값",
    "top10_weight": "펀드 주식 보유액(보통주·우선주·등록 펀드) 가운데 보유액 상위 10종목 비중(0~1). 분모는 순자산이 아니라 주식 보유액",
    "max_position_weight": "펀드 주식 보유액 가운데 가장 큰 발행인 한 곳의 비중(0~1, 같은 발행인의 주식 종류는 합산). 분모는 주식 "
                           "보유액(순자산 대비 비중은 보유내역의 공시 비율로 따로 본다)",
    "turnover_ttm": "최근 4개 공시 분기의 매수 합계와 매도 합계 중 작은 쪽 ÷ 다섯 공시 분기말 주식 보유액의 평균(0~1). 분기말 보유내역으로 "
                    "추정하므로 분기 중 매매는 빠지고 자금 유출입에 따른 매매가 섞인다. 투자설명서·재무제표의 회전율과 다를 수 있다",
    "holding_age_quarters": "지금 보유한 발행인별로 연속해서 보유한 공시 분기 수를 보유액으로 가중 평균한 값(N-PORT 공시 분기말 기준, "
                            "최근 13개 공시 분기 안에서만 센다)",
    "held_4q_share": "현재 펀드 주식 보유액 가운데 4개 공시 분기 전부터 빠짐없이 보유해 온 발행인의 비중(0~1)",
    "held_8q_share": "현재 펀드 주식 보유액 가운데 8개 공시 분기 전부터 빠짐없이 보유해 온 발행인의 비중(0~1)",
    "equity_value_change_pct": "펀드 주식 보유액의 공시 분기 변화율(주가 효과 + 매매 효과, 자금 유출입에 따른 매매 포함)",
    "fund_net_flow_ratio": "이 펀드의 공시 분기 순유출입(판매 + 분배금 재투자 − 환매, ETF 는 설정 − 환매) ÷ 직전 공시 분기말 순자산. "
                           "음수는 순유출. period_new 로 끝나는 공시 분기를 잰다(N-PORT, 분기말 약 60일 뒤 공개)",
    "raum_change_pct": "펀드 투자자문사(N-CEN 으로 찾은 회사)의 규제 기준 운용자산 1년 변화율(Form ADV). 투자자문사 전체 기준이며 이 "
                       "펀드만의 값이 아니다",
    "adv_disclosures": "펀드 투자자문사의 IAPD 징계·분쟁 공시 해당 여부(해당 있음=1, 해당 없음=0). 투자자문사 기준, 조회일 현재",
    "sec_registered": "펀드 투자자문사의 SEC 등록 여부(등록=1, 미등록=0). IAPD 기준, 조회일 현재",
    "key_person_departures": "펀드 투자자문사의 Form ADV Part 2B 에서 1년 전 판에는 있었지만 지금 판에는 없는 인물 수(투자자문사 전체 "
                             "기준이며 이 펀드의 운용역만은 아니다). 두 판 모두 Part 2B 가 공개됐을 때만 잴 수 있다",
    "qualitative": "공개 자료로 측정할 수 없는 가정. 펀드(투자자문사) 추가 질의로 확인한다",
}
FUND_METRIC_ORDER = (
    "n_equity_positions", "top10_weight", "max_position_weight", "turnover_ttm", "holding_age_quarters", "held_4q_share",
    "held_8q_share", "equity_value_change_pct", "fund_equity_share", "fund_cash_share", "fund_derivative_positions",
    "fund_level3_share", "fund_net_flow_ratio", "fund_excess_return_12m", "raum_change_pct", "adv_disclosures", "sec_registered",
    "key_person_departures", "qualitative",
)
FUND_ONLY_METRICS = ("fund_equity_share", "fund_cash_share", "fund_derivative_positions", "fund_level3_share",
                     "fund_excess_return_12m")


def fund_metric_definition(key: str) -> str:
    return FUND_METRIC_DEFINITIONS.get(key) or (METRIC_SPECS.get(key) or {}).get("definition", "")


FUND_METRICS = {k: f"{METRIC_SPECS[k]['label']} — {_UNIT_HINT[METRIC_SPECS[k]['unit']]}. {fund_metric_definition(k)}"
                for k in FUND_METRIC_ORDER if k in METRIC_SPECS}

# ---------------------------------------------------------------- 후보 신호(펀드 전용)와 그 임계값(공개)
FUND_THRESHOLDS = {
    "net_outflow_ratio": -0.10,  # 공시 분기 순유출입 ÷ 직전 분기말 순자산
    "net_inflow_ratio": 0.40,
    "equity_share_shift_pp": 0.10,  # 두 공시 분기 사이 주식 비중(순자산 대비) 변화
    "cash_like_share": 0.10,
    "level3_share": 0.02,  # 공정가치 3단계 자산 비중
    "underperformance_12m": -0.10,  # 최근 12개월 벤치마크 대비 차이
}
FUND_SIGNAL_METRICS = {
    **SIGNAL_METRICS,
    "FUND_NET_OUTFLOW": ("fund_net_flow_ratio",), "FUND_NET_INFLOW": ("fund_net_flow_ratio",),
    "FUND_ASSET_MIX_SHIFT": ("fund_equity_share",), "FUND_CASH_HIGH": ("fund_cash_share",),
    "FUND_DERIVATIVES": ("fund_derivative_positions", "option_rows"), "FUND_LEVEL3": ("fund_level3_share",),
    "FUND_UNDERPERFORMANCE": ("fund_excess_return_12m",),
}
FUND_FILING_SIGNALS = (*FILING_SIGNALS, "FUND_LATE_FILING")

# ---------------------------------------------------------------- 도구: 역할별 목록과 펀드 모드 설명
FUND_ROLE_TOOLS = {
    "decomposer": ("consult_playbook", "submit_assumptions"),
    "investigator": ("fund_profile", "fund_flows_search", "list_quarters", "compare_quarters", "position_detail", "trend",
                     "fund_flows", "fund_performance", "adviser_profile", "form_adv", "adv_brochure", "evaluate_assumptions",
                     "screen_signals", "consult_playbook", "previous_review", "propose_signal", "submit_assessment",
                     "submit_followup", "submit_brief"),
    "redteam": ("fund_profile", "list_quarters", "compare_quarters", "position_detail", "trend", "fund_flows",
                "fund_performance", "adviser_profile", "form_adv", "adv_brochure", "consult_playbook", "submit_verdicts"),
}
PERFORMANCE_SENTENCES_MAX = 3  # 브리프 성과 해석의 항목마다 문장 수 상한
PERFORMANCE_FIELDS = (("summary", "성과 요약"), ("drivers", "성과 요인"), ("promise_link", "약속과의 연결"))
PERFORMANCE_NOTE = ("브리프의 성과 해석(performance)은 이 근거 ID를 인용해 쓴다. 수익률 비교(returns)는 보수 차감 후 공시 수익률이고, 성과 요인"
                    "(drivers·concentration·attribution)은 두 공시 분기말 보유 종목으로 추정한 보수 차감 전 가격 수익률이다. 둘을 섞어 쓰지 않고, "
                    "문장에는 기간과 벤치마크 이름을 함께 쓴다. attribution.available 이 false 면 업종 배분·종목 선택 효과를 말하지 않는다. "
                    "benchmark.same_index 가 true 면 벤치마크도 이 펀드와 같은 지수를 따르는 ETF 다. 이때는 벤치마크보다 높았다·낮았다고 쓰지 "
                    "않고 두 ETF의 차이를 '추적 차이(보수·운용 방식 차이)'로 쓴다. composition 의 편입·편출·비중 변화 수치는 그 evidence_id 로 "
                    "인용한다. 과거 성과이며 매수·매도 판단의 근거가 아니다.")
COMPOSITION_NOTE = ("구성 변화 근거다. 발행인 기준(같은 회사의 주식 종류 합산)이고 비중은 각 공시의 펀드 주식 보유액 대비다. 두 공시 분기말만 "
                    "견준 것이라 분기 중에 들어왔다 나간 종목은 보이지 않는다. 이 수치를 쓸 때는 이 evidence_id 를 인용한다.")
PERFORMANCE_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string", "description": "성과 요약 두세 문장: 점검 구간과 최근 1년의 펀드·벤치마크 수익률과 차이, 벤치마크를 "
                                                     "이긴 달·분기 수. 기간, 벤치마크 이름, '보수 차감 후 총수익률 기준'을 밝히고 (E#)로 인용"},
        "drivers": {"type": "string", "description": "성과 요인 두세 문장: 기여도 상위·하위 종목과 업종, 상위 10종목의 기여, 업종 배분·종목 "
                                                     "선택 효과(계산됐을 때만). 보유 종목 추정(보수 차감 전)이라고 밝히고 (E#)로 인용"},
        "promise_link": {"type": "string", "description": "약속과의 연결 한두 문장: 성과 요인이 어느 가정과 어떻게 이어지는지(예: 고확신 집중 "
                                                          "가정과 상위 10종목의 기여). 사고팔라는 말은 쓰지 않는다"},
        "evidence_ids": {"type": "array", "items": {"type": "string"},
                         "description": "성과와 요인 근거 ID(필수)와 문장에서 함께 인용한 근거 ID"},
    },
    "required": ["summary", "drivers", "promise_link", "evidence_ids"],
    "additionalProperties": False,
}
ADVISER_TOOLS = ("adviser_profile", "form_adv", "adv_brochure")
SERIES_ARG = {"type": "string", "description": "대상 펀드의 시리즈 ID(S로 시작하는 10자리, 예: S000042977)"}

FUND_DESCRIPTIONS = {
    "fund_flows_search": "펀드 이름·티커로 SEC 에 등록된 펀드 시리즈 후보를 찾는다(시리즈 ID, 펀드 이름, 등록 법인, 클래스 티커). 대상 펀드는 "
                         "이미 정해져 있다. 대상이 이름으로만 주어져 시리즈를 정해야 할 때나 같은 펀드의 다른 클래스·전환 전 시리즈를 확인할 때만 "
                         "부른다. 이름이 비슷한 다른 펀드로 대신하지 않는다.",
    "list_quarters": "펀드의 N-PORT 공개 공시 목록(최근 16개 공시 분기, 분석 기준 시점(as_of) 이전 접수분): 보고 기준일(회계 분기말, 달력 "
                     "분기와 다를 수 있다), 그 공시에 월간 수익률·자금 흐름이 실린 세 달, 접수번호, 제출일, 제출 기한(보고 기준일 + 60일)과 "
                     "지연일, 정정 공시(NPORT-P/A, 보고서 전체를 다시 냄), 순자산. 비교할 공시 분기를 고를 때 부른다.",
    "compare_quarters": "두 공시 분기의 N-PORT 보유 종목을 비교한다(정정 공시가 있으면 가장 늦게 접수된 보고서). 주식(보통주·우선주·다른 "
                        "등록 펀드)만 집계해 주식 보유액 변화의 주가 효과/매매 효과 분해, 분기 회전율과 최근 4개 공시 분기 회전율(turnover_ttm), "
                        "상위 10종목 비중, 단일 발행인 최대 비중, 신규·전량 매도 종목, 분할 보정을 돌려준다. 채권·현금성·파생상품은 주식 집계에서 "
                        "빠지고 각 공시의 자산 구성(asset_mix)에 있다. 펀드 한 개의 값이다. 여기의 순매매 비율(net_flow_ratio)은 보유 종목 매매 "
                        "효과이고 펀드 자금 유출입이 아니다(자금 유출입은 자금 흐름 도구로 본다). 옵션 금액은 평가액이다.",
    "position_detail": "두 공시 분기 사이 특정 주식 종목(CUSIP 또는 이름 일부)의 주식 수·가격·비중 변화와 주가/매매 효과. 채권·파생상품은 "
                       "조회되지 않는다(각 공시의 자산 구성을 본다).",
    "trend": "최근 n개 공시 분기(2~16) 추이: 분기별 주식 보유액, 주가 효과·매매 효과, 매매 효과 비율(net_flow_ratio, 펀드 자금 유출입이 "
             "아님), 종목 수, 상위 10종목 비중, 단일 발행인 최대 비중, 분기 회전율, 최근 4개 공시 분기 회전율, 옵션 건수, 정정 반영 여부와 "
             "보유 기간(holding_age). 일시적 현상인지 추세인지, 장기 보유 성향이 유지되는지 판단할 때 부른다.",
    "fund_flows": "이 펀드의 N-PORT 공개분으로 공시 분기별 순자산과 자금 흐름을 돌려준다: 판매(sales), 분배금 재투자(reinvestment), "
                  "환매(redemption), 순유출입(판매 + 재투자 − 환매)과 그 비율(÷ 직전 공시 분기말 순자산). ETF 의 판매·환매는 지정 참가회사의 "
                  "설정·환매(대개 현물 바스켓 교환)이고, 세금 관리를 위한 대량 설정·환매 때문에 총액이 순자산보다 커질 수 있어 판단은 "
                  "순유출입으로 한다. quarters 는 공시(회계) 분기, calendar_quarters 는 달력 분기로 다시 묶은 값이다. series 에는 대상 펀드의 "
                  "시리즈 ID 를 넣는다. 분석 기준 시점(as_of)이 있으면 그날까지 접수된 공시만 쓴다.",
    "adviser_profile": "펀드 투자자문사(N-CEN 에 적힌 회사, 펀드 개요의 CRD)의 IAPD 등록 정보: SEC 등록 여부, Form ADV 제출일, 징계·분쟁 "
                       "공시 해당 여부(건수가 아님, 조회일 현재). 투자자문사 전체 기준이다. 투자자문사를 찾지 못했으면 쓸 수 없다.",
    "form_adv": "펀드 투자자문사(펀드 개요의 CRD)의 Form ADV Part 1 공개 사실: 제출일, 규제 기준 운용자산과 그 1년 변화, 직원 수, 징계 이력 "
                "질문(Item 11) 답변, 지배 주주·임원. 투자자문사 전체 기준이며 이 펀드만의 값이 아니다. 별도 계좌 차입·파생상품(Item 5.K)은 "
                "펀드 안의 파생상품과 무관하다. 분석 기준 시점(as_of)이 있으면 그 뒤에 제출된 문서는 쓰지 않는다.",
    "adv_brochure": "펀드 투자자문사(펀드 개요의 CRD)의 Form ADV Part 2A 브로셔와 Part 2B 핵심 인력 설명서, 1년 전 판과의 비교(인력 추가·제외, "
                    "투자 전략 문구 유사도). 투자자문사 전체의 설명서이며 이 펀드의 투자설명서가 아니다.",
    "evaluate_assumptions": "확정된 가정 각각을 코드로 측정해 PASS/FAIL/NOT_MEASURABLE을 낸다. 보유 종목 지표와 펀드 지표(주식 비중, "
                            "현금성 비중, 파생상품 포지션 수, 공정가치 3단계 비중)는 period_new 공시 기준, 순유출입 비율은 period_new 로 끝나는 "
                            "공시 분기, 벤치마크 대비 차이는 period_new 가 속한 달로 끝나는 12개월(벤치마크가 그 달까지 공개되지 않았으면 두 펀드 "
                            "모두 공개된 마지막 달), 투자자문사 지표는 crd 를 넣어야 잴 수 있다.",
    "screen_signals": "공개 임계값 기반 후보 신호와 가정 기준 이탈 신호를 만든다(신호 ID S#): 보유 종목 변화(집중도, 단일 발행인 비중, 회전율, "
                      "대형 편입·매도), 자산 구성(주식 비중 변화, 현금성 비중, 파생상품 포지션, 공정가치 3단계 자산), 자금 흐름(순유출·순유입), "
                      "최근 12개월 벤치마크 대비 차이, 공시 자체(정정 반영, 제출 기한 대비 지연). crd 를 넣으면 투자자문사 등록 정보도 본다.",
    "previous_review": "이 펀드(시리즈 ID)의 지난 정기 점검 결과를 본다: 점검일, 비교한 공시 분기, 가정별 상태, 답을 받지 못한 추가 질의. 분석 "
                       "기준 시점보다 뒤의 점검은 보이지 않는다. 지난 점검이 없으면 없다고 알려 준다.",
}
FUND_PROFILE_DESCRIPTION = (
    "대상 펀드의 개요를 돌려준다: 시리즈 ID, 펀드 이름, 등록 법인, 클래스와 티커, 펀드 유형(ETF 여부와 근거), N-CEN 에 적힌 투자자문사·위탁 "
    "투자자문사(이름, CRD, SEC 등록 번호; CRD 가 없으면 투자자문사를 특정하지 않는다), 공개된 N-PORT 공시 분기 수, 가장 최근 공시의 순자산과 "
    "자산 구성(주식·등록 펀드·현금성·채권·구조화 채권·파생상품 비중, 파생상품 포지션 수, 공정가치 3단계·처분 제한 자산 비중), 약속 문구(투자설명서)의 "
    "출처. 조사를 시작할 때 부른다. 투자자문사 도구에 넣을 CRD 는 여기서 확인한다.")
FUND_RETURNS_DESCRIPTION = (
    "펀드가 N-PORT 에 공시한 클래스별 월간 총수익률(보수 차감 후, 분배금 재투자, 순자산가치 기준)과 벤치마크 지수 ETF(기본 iShares Core S&P 500 "
    "ETF, 같은 방식의 N-PORT 공시 수익률)의 같은 달 수익률을 견준다: 달별 수익률과 차이, 공시 분기(세 달)별 누적, 두 펀드 모두 공개된 최근 12개월 "
    "누적 수익률과 차이, 클래스가 여럿이면 클래스별 12개월 수익률. n_quarters 는 읽을 공시 분기 수(공시 하나에 세 달, 4 이상이면 12개월 비교 "
    "가능). 벤치마크는 시장 비교용이며 투자설명서가 정한 비교 지수가 아닐 수 있다. 과거 수익률이고 앞날의 수익을 뜻하지 않는다.")
FUND_PERFORMANCE_DESCRIPTION = (
    "펀드의 성과와 그 요인을 코드가 계산해 돌려준다. 비교할 두 공시 분기(period_old → period_new)를 넣는다(보통 분기 비교와 같은 두 분기). "
    "returns: 펀드가 N-PORT 에 공시한 월간 총수익률(보수 차감 후)과 벤치마크 지수 ETF 의 같은 달 수익률을 이어 붙인 값으로, 점검 구간(두 공시 "
    "분기 사이 달)과 최근 1년(두 펀드 모두 공개된 마지막 달까지)의 펀드·벤치마크 수익률, 벤치마크 대비 차이, 벤치마크를 이긴 달 수, 공시 분기별 "
    "비교와 이긴 분기 수. drivers: 두 공시 분기말 보유 종목으로 추정한 가격 수익률(보수 차감 전)과 기여도 상위·하위 5개 발행인, 업종별 비중·기여도. "
    "concentration: 직전 공시 분기 비중 상위 10개 발행인의 기여도와 나머지의 기여도. attribution: 벤치마크의 공개 보유 종목 기준일이 같을 때 "
    "업종 배분 효과와 종목 선택 효과(아니면 잴 수 없는 이유). reported_vs_estimate: 공시 수익률과 보유 종목 추정의 차이. coverage·caveats: 업종을 "
    "찾지 못한 비중, 현금성·파생상품, 빠진 달, 보수 등 한계. 벤치마크는 투자설명서가 비교 지수로 적은 지수를 따르는 지수 ETF(없으면 S&P 500 지수 "
    "ETF)이고, 대상 펀드와 같은 지수를 따르면 benchmark.same_index 가 true 다(그 차이는 추적 차이). composition: 같은 두 공시 사이 새로 "
    "편입·편출된 종목(발행인 기준)과 비중 변화가 큰 종목의 요약과 그 근거 ID(구성 변화 근거). 판정 전에 한 번 부른다. 브리프의 성과 해석은 "
    "이 근거를 인용해 쓴다. 과거 성과이며 앞날을 뜻하지 않는다.")
FUND_ADV_NOTE = ("펀드 모드: 투자자문사(운용사) 전체 기준 자료이며 이 펀드만의 값이 아니다. 규제 기준 운용자산은 투자자문사가 운용하는 모든 "
                 "계좌·펀드의 합계이고, Item 5.K 의 별도 계좌 차입·파생상품 답변은 펀드 안의 파생상품과 무관하다(펀드의 파생상품은 N-PORT "
                 "자산 구성으로 본다). IAPD 정보는 조회일 현재 기준이다.")
FUND_FLOWS_NOTE = ("이 펀드 한 개의 자금 흐름이다. 순유출입에는 분배금 재투자가 들어 있어 분배가 있는 분기에는 유입이 커 보인다"
                   "(net_flow_ex_reinvestment_usd 는 판매 − 환매). 공시 분기는 회계 분기이며 달력 분기 값은 calendar_quarters 에 있다.")
ETF_FLOWS_NOTE = ("이 펀드는 ETF 다. 판매·환매는 지정 참가회사의 설정·환매(대개 현물 바스켓 교환) 금액이며 투자자가 거래소에서 사고판 금액이 "
                  "아니다. 세금 관리를 위한 대량 설정·환매로 총액이 순자산보다 커질 수 있으므로 총액이 아니라 순유출입(설정 − 환매)으로 판단한다.")
ETF_MIXED_FLOWS_NOTE = ("이 펀드는 ETF 클래스와 일반 펀드 클래스를 함께 둔 펀드다(클래스 {n}개). N-PORT 의 판매·환매는 모든 클래스를 합친 펀드 "
                        "전체 값이라 ETF 의 설정·환매(지정 참가회사, 대개 현물 바스켓 교환)와 일반 클래스의 매입·환매가 섞여 있고, ETF 클래스만의 "
                        "금액은 이 자료로 나눌 수 없다. 투자자가 거래소에서 사고판 금액도 아니다. 총액이 아니라 순유출입(판매 − 환매)으로 판단한다.")
RETURNS_NOTE = ("수익률은 N-PORT 에 공시된 월간 총수익률(보수 차감 후, 분배금 재투자, 순자산가치 기준)을 코드가 이어 붙인 값이다. ETF 의 시장가격 "
                "수익률과 다를 수 있다. 벤치마크도 지수 자체가 아니라 지수 ETF 의 공시 수익률(그 ETF 의 보수 차감 후)이다. 문장에는 'S&P 500 지수 "
                "ETF(IVV) 대비, 보수 차감 후 총수익률 기준'처럼 무엇과 견줬는지 쓰고, 기간을 밝힌다. 과거 수익률이며 앞날을 뜻하지 않는다.")
SCREEN_NOTE = ("후보 신호입니다. 각 신호가 어떤 가정을 지지/반박/무관한지 판정하고 필요하면 추가 조사하세요. N-PORT 수치는 이 펀드 한 개의 "
               "공시 분기말 값입니다(셋째 달 보고서만 공개, 분기말 약 60일 뒤). 벤치마크 대비 차이는 투자설명서의 약속이 아니라 시장 비교이며, "
               "어느 결과도 매수·매도 권유가 아닙니다.")

# 펀드 모드에서 읽을 수 있는 참고 자료: 펀드 스킬의 자료 + 운용사 모드 스킬 가운데 펀드에도 그대로 맞는 자료
FUND_PLAYBOOKS = {
    "decomposer": ((FUND_SKILL, ("prospectus-promises", "nport-public-data")),
                   ("decomposing-selection-thesis", ("thesis-bias-taxonomy",))),
    "investigator": ((FUND_SKILL, None), ("drafting-oversight-brief", None)),
    "redteam": ((FUND_SKILL, None), ("red-teaming-13f-signals", None)),
}

_GROSS_NOTE = re.compile(r"^한 달 판매 또는 환매가 (?P<base>.+?)의 25% 이상인 달\((?P<months>[^)]*)\)")


def fund_playbooks(role: str) -> dict:
    """펀드 모드에서 그 역할이 읽을 수 있는 참고 자료(topic → skills.Reference)."""
    out: dict = {}
    for name, topics in FUND_PLAYBOOKS[role]:
        refs = skills.load(name).references
        for topic in (topics or sorted(refs)):
            if topic in refs and topic not in out:
                out[topic] = refs[topic]
    return out


def group_nport_filings(filings: list) -> dict[str, dict]:
    """보고 기준일별로 원본(NPORT-P) 하나와 정정(NPORT-P/A) 목록을 묶는다(edgar.select_quarter_filings 와 같은 모양, 최신 기준일부터).

    같은 기준일에 원본이 둘 이상이면 가장 먼저 접수된 것을 원본으로, 나머지는 정정처럼 다룬다(늦게 접수된 보고서가 대체한다).
    원본이 목록에 없으면(as_of 이전에 원본이 없거나 읽지 못함) 가장 먼저 접수된 정정을 원본 자리에 둔다.
    """
    by_period: dict[str, list] = {}
    for f in filings:
        by_period.setdefault(f.period, []).append(f)
    out: dict[str, dict] = {}
    for period, fs in by_period.items():
        fs = sorted(fs, key=lambda f: (f.accepted or f.filing_date, f.accession))
        originals = [f for f in fs if not f.is_amendment]
        base = originals[0] if originals else fs[0]
        out[period] = {"original": base, "amendments": [f for f in fs if f is not base], "notice": None}
    return dict(sorted(out.items(), reverse=True))


@dataclass
class FundInvestigation(Investigation):
    """등록 펀드 한 개의 정기 점검. source 는 FundSource 여야 한다."""

    LAG_COMPANION_ON = False  # 13F 누적 순매매 보조 지표는 운용사 점검에만 쓴다(펀드는 N-PORT 순유출입을 본다)
    mode: str = "fund"
    fund_query: str = ""  # 사용자가 넣은 티커·시리즈 ID·이름
    thesis_source: dict | None = None  # 약속 문구의 출처: 투자설명서({"kind": "prospectus", ...}) 또는 {"kind": "user"}
    metric_catalog: dict = field(default_factory=lambda: dict(FUND_METRICS))  # 가정 검증(Investigation.validate_assumptions)이 본다
    _fund_cache: dict = field(default_factory=dict)

    def __post_init__(self):
        super().__post_init__()
        if not isinstance(self.source, FundSource):
            raise TypeError("FundInvestigation 의 source 는 FundSource 여야 합니다.")
        self.fund_query = self.fund_query or (self.source.fund_query or "")
        s = self.source.fund
        if s is not None:  # 대상 펀드는 하네스가 사용자 입력으로 정했다(짐작한 번호가 아니다)
            self._register_series(s)

    # ------------------------------------------------------------------ 대상 펀드·시리즈
    def _register_series(self, s: nport.FundSeries) -> None:
        self._fund_known |= {s.series_id.upper(), *(c.class_id.upper() for c in s.classes),
                             *(c.ticker.upper() for c in s.classes if c.ticker)}
        self._known_ids["cik"].add(series_key(s.series_id))

    def _series_cik(self, value) -> int:
        """도구 입력의 시리즈 ID(또는 이번 실행에서 확인된 티커·클래스 ID) → 시리즈 번호."""
        key = str(value or "").strip().upper()
        if not key:
            raise ToolInputError("펀드 시리즈 ID(S로 시작하는 10자리, 예: S000042977)를 넣으세요.")
        if key not in self._fund_known:
            raise ToolInputError(f"{key}: 이번 실행의 대상 펀드나 펀드 검색이 돌려준 시리즈가 아닙니다. 기억하거나 짐작한 시리즈는 쓸 수 "
                                 "없습니다. 펀드 개요나 펀드 검색 결과의 시리즈 ID 를 쓰세요.")
        if not _SERIES_ID.fullmatch(key):
            try:
                key = self.source.resolve_fund_series(key)[0].series_id
            except nport.NportInputError as e:
                raise ToolInputError(str(e)) from e
        cik = series_key(key)
        self._known_ids["cik"].add(cik)
        return cik

    @property
    def target_series_id(self) -> str | None:
        s = self.source.fund
        return s.series_id if s is not None else None

    # ------------------------------------------------------------------ 공시 목록·보유내역(N-PORT)
    def _quarters(self, cik: int) -> dict:
        if cik not in self._filings:
            fs = edgar.filter_as_of(self.source.list_13f_filings(cik), self.as_of)
            self._filings[cik] = group_nport_filings(fs)
        return self._filings[cik]

    def _filing(self, cik: int, period: str):
        q = self._quarters(cik)
        if period not in q or q[period]["original"] is None:
            have = ", ".join(sorted(q)[-8:]) or "없음"
            raise ToolInputError(f"{period} 기준 N-PORT 공시가 없습니다(분석 기준 시점 이전 접수분 기준). 공시 목록에서 보고 기준일(회계 "
                                 f"분기말)을 확인하세요. 최근 보고 기준일: {have}")
        return q[period]["original"]

    def _holdings_ev(self, cik: int, period: str):
        """보고 기준일의 N-PORT 보유내역(as_of 까지 접수된 가장 늦은 보고서)과 그 근거 ID. 자산 구성과 N-PORT 제출 기한을 함께 싣는다."""
        k = (cik, period)
        if k not in self._holdings:
            original = self._filing(cik, period)
            try:
                h = self.source.get_quarter_holdings(self._quarters(cik)[period], self.as_of)
            except (ValueError, SecAccessError) as e:
                raise ToolInputError(f"{period} 기준 N-PORT 보유내역을 읽을 수 없습니다: {e}") from e
            data, extra = filing_facts(h, period, original)
            late = nport_days_late(period, original.filing_date)
            mix = self.source.asset_mix_for(h.filing)
            for key in ("report_type", "other_managers_count", "confidential_omitted", "table_entry_total",
                        "table_value_total_usd"):
                data.pop(key, None)  # 13F 표지 항목: N-PORT 에는 없다
            data.update({
                "series_id": series_id_of(cik),
                "report_months": nport.report_months(period),
                "deadline": nport_deadline(period).isoformat(), "days_past_deadline": late,
                "deadline_status": days_late_text(late), "deadline_rule": "보고 기준일 + 60일(N-PORT)",
                "value_unit_note": "N-PORT 금액은 달러(valUSD)로 적힌다",
                "net_assets_usd": mix["net_assets_usd"],
                "asset_mix": {k2: v for k2, v in mix.items() if k2 not in ("net_assets_usd", "rows_by_class", "basis")},
            })
            display = {"top_holdings": _top_holdings(h), "options": _options(h, limit=50), **extra,
                       "asset_mix_rows": mix.get("rows_by_class"), "asset_mix_basis": mix.get("basis")}
            eid = self.store.add("filing", f"{period} 기준 N-PORT 보유내역", data, type="filing", display=display,
                                 url=h.filing.index_url if not self.source.synthetic else h.source_url,
                                 fetched_at=h.fetched_at, key=f"nport-holdings:{cik}:{period}")
            self._holdings[k] = (h, eid)
        return self._holdings[k]

    def _mix(self, cik: int, period: str) -> tuple[dict, str]:
        _, eid = self._holdings_ev(cik, period)
        return self.store.get(eid).data.get("asset_mix") or {}, eid

    # ------------------------------------------------------------------ 펀드 도구
    def list_quarters(self, a: dict) -> dict:
        cik = int(a["cik"])
        q = self._quarters(cik)
        rows = []
        for period, info in list(q.items())[:MAX_TREND_QUARTERS]:
            o = info["original"]
            latest = max([o, *info["amendments"]], key=lambda f: (f.accepted or f.filing_date, f.accession))
            rep = self.source.report_for(latest.accession)
            late = nport_days_late(period, o.filing_date)
            rows.append({
                "period": period, "months": nport.report_months(period), "accession": o.accession, "form": o.form,
                "filing_date": o.filing_date, "deadline": nport_deadline(period).isoformat(), "days_past_deadline": late,
                "deadline_status": days_late_text(late), "amendments": [f.accession for f in info["amendments"]],
                "net_assets_usd": round(rep.net_assets_usd) if rep and rep.net_assets_usd else None,
            })
        data = {"series_id": series_id_of(cik), "as_of": str(self.as_of) if self.as_of else None, "quarters": rows,
                "quarters_total": len(q), "earliest_period": min(q) if q else None,
                "deadline_rule": "보고 기준일(회계 분기말) + 60일, 주말·미국 연방 공휴일이면 다음 영업일",
                "notes": list(self.source.notes)}
        eid = self.store.add("computed", "N-PORT 공개 공시 이력", data, type="quarter_list", key=f"nport-quarters:{cik}")
        return {"evidence_id": eid, **data}

    def trend(self, a: dict) -> dict:
        if len(self._periods(int(a["cik"]))) < 2:
            raise ToolInputError("추이를 볼 N-PORT 공시 분기가 두 개 이상 없습니다(분석 기준 시점 이전 접수분 기준).")
        return super().trend(a)

    def fund_profile(self, a: dict) -> dict:
        cik = self._series_cik(a.get("series_id"))
        sid = series_id_of(cik)
        k = ("profile", cik)
        if k not in self._fund_cache:
            s = self.source.series(sid)
            look = self.source.adviser_lookup(sid)
            kind, basis = self.source.fund_type(sid)
            periods = self._periods(cik)
            latest, derived = None, []
            if periods:
                fdata = self.store.get(self._holdings_ev(cik, periods[-1])[1]).data
                latest = {"period": periods[-1], "filing_date": fdata.get("filing_date"), "net_assets_usd": fdata.get("net_assets_usd"),
                          "asset_mix": fdata.get("asset_mix")}
                derived.append(self._holdings_ev(cik, periods[-1])[1])
            src = dict(self.thesis_source or {})
            src.pop("text", None)
            st = self.source.strategy_record() if s is not None and s.series_id == self.target_series_id else None
            turnover = getattr(st, "portfolio_turnover_pct", None) if st is not None else None
            prospectus = ({"form": getattr(st, "form", None), "filing_date": getattr(st, "filing_date", None),
                           "portfolio_turnover_stated": _r(turnover / 100) if turnover is not None else None,
                           "portfolio_managers": getattr(st, "portfolio_managers", None),
                           "note": "투자설명서에 적힌 직전 회계연도 포트폴리오 회전율(재무제표 기준)과 운용역 문단이다. 보유내역으로 추정한 "
                                   "최근 4개 공시 분기 회전율과 기준이 다르다"}
                          if st is not None and (turnover is not None or getattr(st, "portfolio_managers", None)) else None)
            data = {
                "series_id": sid, "name": s.name if s else None, "registrant_name": s.registrant_name if s else None,
                "classes": [{"class_id": c.class_id, "class_name": c.name, "ticker": c.ticker} for c in (s.classes if s else ())],
                "fund_type": {"ETF": "ETF(상장지수펀드)", "open_end": "개방형 공모펀드(ETF 아님)"}.get(kind), "fund_type_basis": basis,
                "advisers": [{"name": x.name, "crd": x.crd, "sec_file_no": x.sec_file_no,
                              "role": "투자자문사" if x.role == "adviser" else "위탁 투자자문사"} for x in look.advisers],
                "adviser_identified": look.identified,
                "adviser_source": ({"form": look.form, "filing_date": look.filing_date, "accession": look.accession}
                                   if look.accession else None),
                "nport_quarters_available": len(periods), "first_period": periods[0] if periods else None, "latest": latest,
                "promise_source": src or None, "prospectus": prospectus, "as_of": str(self.as_of) if self.as_of else None,
                "notes": list(look.notes) + list(self.source.notes),
            }
            hist = self._history(cik)
            if hist["short"]:  # 공시 이력이 짧은 펀드(예: 새 시리즈로 바뀐 QQQ): 잴 수 없는 지표를 미리 알린다
                alt = hist.get("longer_alternative") or {}
                data["history_note"] = (
                    f"공개된 N-PORT 공시가 {len(periods)}건({periods[0] if periods else '없음'} 기준부터)이라 최근 12개월 수익률, 최근 4개 "
                    "공시 분기 회전율, 1년 이상 보유 비중은 잴 수 없거나 짧은 기간의 값이다."
                    + (f" 같은 {alt['index']}를 따르는 {alt['ticker']}의 공시 이력이 더 길다." if alt.get("ticker") else ""))
            title = f"펀드 개요: {s.name}" if s else "펀드 개요"
            eid = self.store.add("search", title, data, type="fund_profile", url=look.source_url, fetched_at=look.fetched_at,
                                 derived_from=derived, key=f"fundprofile:{cik}")
            self._fund_cache[k] = (data, eid)
        data, eid = self._fund_cache[k]
        hint = ("투자자문사 도구에는 advisers 의 CRD 를 넣는다." if data["adviser_identified"]
                else "투자자문사를 N-CEN 으로 특정하지 못해 투자자문사 도구는 쓸 수 없다. 운용 인력·조직은 추가 질의로 넘긴다.")
        return {"evidence_id": eid, **data, "hint": hint}

    def _benchmark_config(self) -> dict:
        """벤치마크: 투자설명서의 성과 비교 표가 이름을 댄 지수를 따르는 지수 ETF(fund_performance.INDEX_ETFS, 대상 펀드 자신은 빼고),
        찾지 못하면 운용사 모드 성과 도구와 같은 기본 설정(performance.benchmark_config, 기본 IVV)."""
        if "bench_cfg" not in self._fund_cache:
            default = dict(_performance.benchmark_config())
            is_default_ivv = default.get("id") == _performance.DEFAULT_BENCHMARK["id"]
            cfg = {**default, "matched_index": None,
                   "selection": "기본 벤치마크 S&P 500 지수 ETF(투자설명서에서 아는 비교 지수를 찾지 못함)" if is_default_ivv
                   else "설정된 기본 벤치마크(투자설명서에서 아는 비교 지수를 찾지 못함)"}
            target, own_index = self.target_series_id, None
            for name in self.source.prospectus_indexes():
                hit = fperf.index_etf(name)
                if not hit:
                    continue
                if is_default_ivv and hit[0] == _performance.DEFAULT_BENCHMARK["class"]:
                    if target != default.get("id"):  # 기본 벤치마크(IVV)가 곧 그 지수를 따르는 ETF
                        cfg = {**default, "matched_index": hit[1],
                               "selection": f"투자설명서가 비교 지수로 적은 {hit[1]}를 따르는 지수 ETF(기본 벤치마크와 같음)"}
                        break
                    own_index = own_index or hit[1]
                    continue
                try:
                    s, _ = self.source.resolve_fund_series(hit[0])
                except (nport.NportInputError, SecAccessError):
                    continue
                if s.series_id == target:
                    own_index = own_index or hit[1]
                    continue  # 지수 펀드 자신과 견주지 않는다
                cfg = {"id": s.series_id, "class": hit[0], "label": f"{s.name}({hit[0]})", "matched_index": hit[1],
                       "selection": f"투자설명서가 비교 지수로 적은 {hit[1]}를 따르는 지수 ETF"}
                break
            else:
                if own_index:  # 지수 펀드: 비교 지수를 따르는 ETF 가 이 펀드 자신이다
                    cfg["selection"] = (f"투자설명서의 비교 지수 {own_index}는 이 펀드가 따르는 지수 자체라 "
                                        + ("기본 벤치마크 S&P 500 지수 ETF(시장 전체)와 견줌" if is_default_ivv
                                           else "설정된 기본 벤치마크와 견줌")
                                        + ". 지수를 얼마나 잘 따랐는지(추종 차이)는 이 자료로 재지 않는다")
            self._fund_cache["bench_cfg"] = self._index_relation(cfg, default)
        return self._fund_cache["bench_cfg"]

    def _strategy_text(self) -> str:
        """대상 펀드의 투자목적·주요 투자전략 문구(투자설명서). 없으면 약속 문구가 투자설명서에서 왔을 때의 그 문구."""
        st = None
        if self.source.fund is not None:
            try:
                st = self.source.strategy()
            except (nport.NportInputError, SecAccessError, ValueError, OSError):
                st = None
        text = (st or {}).get("text") or ""
        if not text and (self.thesis_source or {}).get("kind") == "prospectus":
            text = self.thesis or ""
        return text

    def _index_relation(self, cfg: dict, default: dict) -> dict:
        """벤치마크와 대상 펀드가 같은 지수를 따르는지 붙인다(relation: same_index / same_fund / market).

        대상 펀드가 벤치마크 자신이면(예: IVV) 같은 지수를 따르는 다른 ETF(fund_performance.SAME_INDEX_PEERS)로 바꾼다. 같은 지수를 따르는
        두 ETF 의 수익률 차이는 시장보다 잘했거나 못했다는 뜻이 아니라 보수·운용 방식에서 생기는 추적 차이다."""
        target = self.target_series_id
        tracked = fperf.tracked_index(self._strategy_text())
        bench_index = fperf.INDEX_OF_TICKER.get(str(cfg.get("class") or "").upper()) or cfg.get("matched_index")
        cfg = {**cfg, "tracked_index": tracked, "benchmark_index": bench_index, "relation": "market"}
        if target and cfg.get("id") == target:
            index = tracked or bench_index
            for ticker in fperf.SAME_INDEX_PEERS.get(index, ()):
                try:
                    s, _ = self.source.resolve_fund_series(ticker)
                except (nport.NportInputError, SecAccessError):
                    continue
                if s.series_id == target:
                    continue
                label = f"{s.name}({ticker})"
                is_ivv = default.get("id") == _performance.DEFAULT_BENCHMARK["id"]
                base = default.get("label") or (_performance.DEFAULT_BENCHMARK["label"] if is_ivv else "")
                return {**cfg, "id": s.series_id, "class": ticker, "label": label, "matched_index": index, "benchmark_index": index,
                        "relation": "same_index",
                        "selection": f"이 펀드가 기본 벤치마크{(' ' + base) if base else ''} 자체라 같은 {index}를 따르는 {label}와 "
                                     "견줌. 같은 지수를 따르는 두 ETF의 차이는 이기고 진 것이 아니라 보수·운용 방식에서 생기는 추적 차이다"}
            return {**cfg, "relation": "same_fund",
                    "selection": "벤치마크가 이 펀드 자신이라 시장 대비 차이를 재지 않음(같은 지수를 따르는 다른 ETF를 찾지 못함)"}
        if tracked and bench_index and tracked == bench_index:
            cfg.update(relation="same_index",
                       selection=f"{cfg.get('selection')}. 이 펀드도 같은 {tracked}를 따르므로 두 ETF의 차이는 이기고 진 것이 아니라 "
                                 "보수·운용 방식에서 생기는 추적 차이다")
        return cfg

    def _same_index(self) -> bool:
        return self._benchmark_config().get("relation") in ("same_index", "same_fund")

    def benchmark_note(self) -> str | None:
        """가정 분해 요청에 붙이는 한 문장: 지표 '최근 12개월 벤치마크 대비 차이'가 무엇과 견준 값이고, 그 차이가 추적 차이인지
        (지수 추종 약속을 그 지표로 잴 수 있는지). 벤치마크를 정하지 못하면 None."""
        try:
            cfg = self._benchmark_config()
        except Exception:  # noqa: BLE001 - 분해 단계의 참고 정보다. 실행을 막지 않는다
            return None
        default = _performance.DEFAULT_BENCHMARK
        label = cfg.get("label") or (default["label"] if cfg.get("id") == default["id"]
                                     else f"지수 ETF({cfg['class']})" if cfg.get("class") else "벤치마크 지수 ETF")
        index, tracked = cfg.get("benchmark_index"), cfg.get("tracked_index")
        head = f"{label}{f', {index}를 따른다' if index else ''}."
        relation = cfg.get("relation")
        if relation == "same_fund":
            return ("이 펀드 자신이라 최근 12개월 벤치마크 대비 차이로는 아무것도 잴 수 없다(같은 지수를 따르는 다른 ETF를 찾지 "
                    "못했다).")
        if relation == "same_index":
            return f"{head} 이 펀드도 같은 지수를 따르므로 최근 12개월 벤치마크 대비 차이는 추적 차이다."
        if tracked:
            return (f"{head} 이 펀드가 따르는 {tracked}와 다른 지수라 최근 12개월 벤치마크 대비 차이는 시장 비교이며 추적 차이가 "
                    "아니다.")
        return f"{head} 최근 12개월 벤치마크 대비 차이는 시장 비교다(이 펀드가 따르는 지수는 확인되지 않았다)."

    def _benchmark(self) -> dict:
        """벤치마크 지수 ETF 의 N-PORT 월간 수익률(performance.load_benchmark: 가상 데이터는 소스의 benchmark_returns, 실데이터는
        nport.fund_returns). as_of 가 있으면 그날까지 접수된 공시만 쓴다."""
        if "bench" not in self._fund_cache:
            cfg = self._benchmark_config()
            b = _performance.load_benchmark(self.source, self.as_of, config={k: cfg.get(k) for k in ("id", "class", "label")})
            b.update(matched_index=cfg.get("matched_index"), selection=cfg.get("selection"))
            self._fund_cache["bench"] = b
        return self._fund_cache["bench"]

    def _returns_ev(self, cik: int, n: int = 4, share_class: str | None = None) -> tuple[dict, str]:
        sid = series_id_of(cik)
        n = max(1, min(int(n or 4), 12))
        k = ("returns", cik, n, (share_class or "").upper())
        if k not in self._fund_cache:
            try:
                fr = self.source.returns(sid, quarters=max(n + 1, 5))
            except nport.NportInputError as e:
                raise ToolInputError(str(e)) from e
            except SecAccessError as e:
                raise ToolInputError(f"SEC N-PORT 자료를 받지 못했습니다(일시적 접근 실패일 수 있음): {e}") from e
            target = self.source.fund
            cls_key = share_class or (self.source.fund_class.class_id if target is not None and target.series_id == sid
                                      and self.source.fund_class else None)
            rows = fr.class_rows(cls_key)
            if not rows:
                raise ToolInputError(f"{sid}: 기준 시점까지 공시된 월간 수익률이 없습니다.")
            cid = rows[0]["class_id"]
            cinfo = next((c for c in fr.classes if c["class_id"] == cid), {"class_id": cid, "class_name": "", "ticker": ""})
            fund_m = {r["month"]: r["return"] for r in rows}
            bench = self._benchmark()
            bench_m = {m: v["return"] for m, v in (bench.get("monthly") or {}).items() if v.get("return") is not None}
            months = sorted(fund_m)[-3 * n:]
            monthly = [{"month": m, "fund_return": _r(fund_m[m]), "benchmark_return": _r(bench_m.get(m)),
                        "difference": _r(fund_m[m] - bench_m[m]) if m in bench_m else None} for m in months]
            periods = sorted({r["period_end"] for r in rows})[-n:]
            fiscal = []
            for p in periods:
                ms = nport.report_months(p)
                if all(m in fund_m for m in ms):
                    f = _compound([fund_m[m] for m in ms])
                    b = _compound([bench_m[m] for m in ms]) if all(m in bench_m for m in ms) else None
                    fiscal.append({"period_end": p, "months": ms, "fund_return": _r(f), "benchmark_return": _r(b),
                                   "difference": _r(f - b) if b is not None else None})
            common = latest_common_window(fund_m, bench_m)
            own = window_returns(fund_m, bench_m, max(fund_m), 12)
            classes = []
            if len(fr.classes) > 1:
                for c in fr.classes:
                    crow = {r["month"]: r["return"] for r in fr.class_rows(c["class_id"])}
                    w = window_returns(crow, {}, max(crow), 12) if crow else None
                    classes.append({"class_id": c["class_id"], "ticker": c["ticker"], "class_name": c["class_name"],
                                    "trailing_12m_return": w["fund_return"] if w else None,
                                    "window_end_month": w["end_month"] if w else None})
            notes = list(fr.notes) + list(bench.get("notes") or [])
            if common and own and common["end_month"] != own["end_month"]:
                notes.append(f"벤치마크의 N-PORT 수익률이 {common['end_month']}까지만 공개돼 있어 12개월 비교는 그달까지로 했다. 펀드만의 최근 "
                             f"12개월({own['start_month']}~{own['end_month']}) 수익률은 trailing_12m_fund 에 있다")
            self._fund_cache[("months", cik, n, (share_class or "").upper())] = (fund_m, bench_m)
            cfg = self._benchmark_config()
            same = cfg.get("relation") in ("same_index", "same_fund")
            data = {
                "series_id": sid,
                "fund": {"name": fr.series.name, "class_id": cid, "ticker": cinfo.get("ticker"), "class_name": cinfo.get("class_name")},
                "benchmark": {"label": bench.get("label"), "series_id": bench.get("fund_id"), "available": bool(bench_m),
                              "basis": bench.get("basis"), "same_index": same, "index": cfg.get("benchmark_index") if same else None,
                              "note": (f"이 펀드와 같은 {cfg.get('benchmark_index') or '지수'}를 따르는 ETF다. 차이는 시장보다 잘했거나 "
                                       "못했다는 뜻이 아니라 보수·운용 방식에서 생기는 추적 차이로 읽는다") if same else
                                      "시장 비교용 벤치마크다. 투자설명서가 정한 비교 지수가 아닐 수 있다"},
                "monthly": monthly, "fiscal_quarters": fiscal,
                "trailing_12m": common, "trailing_12m_fund": own if (own and (not common or own["end_month"] != common["end_month"])) else None,
                "classes": classes or None, "as_of": str(self.as_of) if self.as_of else None, "notes": notes,
            }
            last = rows[-1]
            eid = self.store.add("computed", f"수익률과 벤치마크 비교: {fr.series.name}", data, type="fund_returns",
                                 display={"fund_monthly": [{"month": r["month"], "return": r["return"], "accession": r.get("accession")}
                                                           for r in rows]},
                                 url=last.get("source_url"), fetched_at=fr.fetched_at, key=f"fundreturns:{cik}:{n}:{cid}")
            self._fund_cache[k] = (data, eid)
        return self._fund_cache[k]

    def fund_returns(self, a: dict) -> dict:
        cik = self._series_cik(a.get("series_id"))
        data, eid = self._returns_ev(cik, int(a.get("n_quarters") or 4), a.get("share_class") or None)
        return {"evidence_id": eid, **data, "note": RETURNS_NOTE}

    # ------------------------------------------------------------------ 성과와 요인(fund_performance, diligent/fund_performance.py)
    def _bench_holdings(self, old: str, new: str) -> tuple[tuple | None, str | None]:
        """벤치마크 지수 ETF 의 두 기준일 보유 종목(펀드의 두 공시 분기말과 ±7일 안에 공개된 보고서가 있을 때). ((h_old, h_new), 이유)."""
        bench = self._benchmark()
        sid = str(bench.get("series_id") or self._benchmark_config().get("id") or "")
        if not _SERIES_ID.fullmatch(sid):
            return None, "벤치마크 시리즈를 알 수 없어 업종 배분·종목 선택 효과를 재지 않음"
        try:
            q = group_nport_filings(edgar.filter_as_of(self.source.list_13f_filings(series_key(sid)), self.as_of))
        except (nport.NportInputError, SecAccessError, ValueError) as e:
            return None, f"벤치마크의 N-PORT 보유 종목을 읽지 못해 업종 배분·종목 선택 효과를 재지 않음({e})"
        po, pn = fperf.match_period(list(q), old), fperf.match_period(list(q), new)
        if po is None or pn is None or po == pn:
            near = ", ".join(sorted(q)[-4:]) or "없음"
            return None, (f"벤치마크({bench.get('label')})의 공개 보유 종목 기준일({near})이 펀드의 공시 분기말({old}, {new})과 달라 "
                          "업종 배분·종목 선택 효과를 재지 않음(N-PORT 보유 종목은 회계 분기 셋째 달 말일만 공개된다)")
        try:
            return (self.source.get_quarter_holdings(q[po], self.as_of), self.source.get_quarter_holdings(q[pn], self.as_of)), None
        except (ValueError, SecAccessError) as e:
            return None, f"벤치마크 보유 종목을 읽지 못해 업종 배분·종목 선택 효과를 재지 않음({e})"

    def _sectors_for(self, holdings: list) -> object:
        """보유 종목의 업종(diligent/sectors.py). CUSIP 이 없어 '~' 대체 키를 쓴 종목은 묻지 않는다(분류 불가로 센다)."""
        cusips = sorted({c for h in holdings for c in equity_book(h.positions) if not c.startswith("~")})
        return self._perf_sectors(cusips) if cusips else None

    def _perf_raw(self, cik: int, old: str, new: str) -> tuple[dict, object]:
        """두 공시 분기의 보유 종목 기준 수익률 계산(performance.quarter_performance)과 업종 자료. 성과·구성 변화 근거가 함께 쓴다."""
        k = ("perfraw", cik, old, new)
        if k not in self._fund_cache:
            (ho, _), (hn, _) = self._holdings_ev(cik, old), self._holdings_ev(cik, new)
            smap = self._sectors_for([ho, hn])
            raw = _performance.quarter_performance(ho, hn, cmp=self._raw_compare(cik, old, new), sectors=smap)
            self._fund_cache[k] = (raw, smap)
        return self._fund_cache[k]

    def _history(self, cik: int) -> dict:
        """공개 N-PORT 공시 이력의 길이(분석 기준 시점까지). 4개 공시 분기 이하면 짧은 이력으로 본다(최근 1년 비교가 어렵다)."""
        ps = self._periods(cik)
        s = self.source.fund
        tickers = {c.ticker.upper() for c in (s.classes if s is not None and s.series_id == series_id_of(cik) else ()) if c.ticker}
        alt = next((fperf.LONGER_HISTORY[t] for t in sorted(tickers) if t in fperf.LONGER_HISTORY), None)
        short = len(ps) <= 4
        return {"nport_filings": len(ps), "first_period": ps[0] if ps else None, "short": short,
                "longer_alternative": {"ticker": alt[0], "index": alt[1]} if (alt and short) else None}

    def _performance_ev(self, cik: int, old: str, new: str) -> tuple[dict, str]:
        k = ("perf", cik, old, new)
        if k in self._fund_cache:
            return self._fund_cache[k]
        if not old or not new or old >= new:
            raise ToolInputError("비교의 이전 공시 분기(period_old)는 최신 공시 분기(period_new)보다 앞서야 합니다.")
        (ho, eo), (hn, en) = self._holdings_ev(cik, old), self._holdings_ev(cik, new)
        n = min(12, max(9, self._returns_quarters(cik, new)))
        rdata, reid = self._returns_ev(cik, n)
        fund_m, bench_m = self._fund_cache[("months", cik, n, "")]
        bench, cfg = self._benchmark(), self._benchmark_config()
        same = cfg.get("relation") in ("same_index", "same_fund")
        returns = fperf.returns_block(fund_m, bench_m, period_old=old, period_new=new,
                                      fiscal_periods=[p for p in self._periods(cik) if p <= new])
        if same:  # 같은 지수를 따르는 두 ETF: 달별 차이(추적 차이)의 크기. 최근 1년이 없으면 점검 구간의 달로 잰다
            t = returns.get("trailing_12m")
            returns["tracking"] = fperf.tracking_gap(fund_m, bench_m, fperf.months_back(t["end_month"], 12) if t
                                                     else fperf.months_after(old, new))
        raw, smap = self._perf_raw(cik, old, new)
        view, disp = _performance.performance_view(raw, sector_map=smap)
        drivers = {key: view[key] for key in ("measure", "covered_return_pct", "covered_weight", "contribution_total_pp",
                                              "positions_covered", "n_issuers_covered", "top_contributors", "top_detractors",
                                              "sectors", "sector_drift_pct", "unclassified")}
        drivers["excluded"] = {key: view["excluded"][key] for key in ("exited_positions", "exited_weight", "new_positions",
                                                                       "new_weight", "split_unresolved_positions")}
        months = fperf.months_after(old, new)
        reported = fperf.compound([fund_m[m] for m in months]) if months and all(m in fund_m for m in months) else None
        est = raw["covered_return"]
        rve = {"months": months, "reported_return_pct": _r(reported), "estimated_return_pct": _r(est),
               "gap_pp": _r(est - reported) if est is not None and reported is not None else None,
               "note": "공시 수익률은 보수 차감 후 총수익률이고, 추정은 두 공시 분기말 보유 종목의 가격 수익률(보수·배당·분기 중 매매·"
                       "현금·파생상품 미반영)이다"}
        if same:  # 같은 지수를 따르는 두 ETF 는 업종 구성이 거의 같아 업종 배분·종목 선택 효과가 뜻이 없다
            bh, why = None, (f"벤치마크가 이 펀드와 같은 {cfg.get('benchmark_index') or '지수'}를 따르는 ETF라 업종 배분·종목 선택 효과를 "
                             "재지 않음")
        else:
            bh, why = self._bench_holdings(old, new)
        bench_raw, bmeta = None, None
        if bh is not None:
            hbo, hbn = bh
            bench_raw = _performance.quarter_performance(hbo, hbn, sectors=self._sectors_for([hbo, hbn]))
            bmeta = {"period_old": hbo.filing.period, "period_new": hbn.filing.period,
                     "accessions": [hbo.filing.accession, hbn.filing.accession]}
        attribution = fperf.attribution_block(raw, bench_raw, unavailable=why)
        if bmeta:
            attribution["benchmark_holdings"] = bmeta
        mix = self.store.get(en).data.get("asset_mix") or {}
        coverage = {"sector_unclassified_weight_old": view["unclassified"]["weight_old"],
                    "sector_unclassified_weight_new": view["unclassified"]["weight_new"],
                    "covered_weight": view["covered_weight"], "equity_share": mix.get("equity_share"),
                    "cash_like_share": mix.get("cash_like_share"), "derivative_positions": mix.get("derivative_positions"),
                    "level3_share": mix.get("level3_share"),
                    "fund_missing_months": returns["window"]["fund_missing_months"],
                    "benchmark_missing_months": returns["window"]["benchmark_missing_months"]}
        f_info = rdata.get("fund") or {}
        data = {
            "series_id": series_id_of(cik), "period_old": old, "period_new": new,
            "fund": {"name": f_info.get("name"), "ticker": f_info.get("ticker"), "class_id": f_info.get("class_id")},
            "benchmark": {"label": bench.get("label"), "series_id": bench.get("series_id") or cfg.get("id"),
                          "basis": bench.get("basis"), "matched_index": cfg.get("matched_index"), "selection": cfg.get("selection"),
                          "available": bool(bench_m), "same_index": same, "index": cfg.get("benchmark_index"),
                          "fund_index": cfg.get("tracked_index")},
            "returns": {"basis": "N-PORT 월간 총수익률(보수 차감 후, 분배금 재투자, 순자산가치 기준)", **returns},
            "drivers": drivers, "concentration": fperf.concentration_block(raw), "attribution": attribution,
            "reported_vs_estimate": rve, "coverage": coverage, "top_n": _performance.TOP_N,
            "history": {**self._history(cik), "fund_months": len(fund_m)},
            "as_of": str(self.as_of) if self.as_of else None,
        }
        data["caveats"] = self._performance_caveats(data)
        display = {"chart": fperf.growth_series(fund_m, bench_m), "issuers": disp.get("issuers", [])[:40],
                   "sectors": disp.get("sectors", []), "sources": disp.get("sources", []),
                   "mapping_stats": disp.get("mapping_stats", {}), "names": _official_names(disp)}
        eid = self.store.add("computed", f"성과와 요인: {old} → {new}", data, type="fund_performance", display=display,
                             derived_from=[eo, en, reid], key=f"fundperf:{cik}:{old}:{new}")
        self._fund_cache[k] = (data, eid)
        self._fund_cache["perf_last"] = eid
        return self._fund_cache[k]

    @staticmethod
    def _performance_caveats(d: dict) -> list[str]:
        """성과 근거의 한계를 담당자가 읽는 문장으로(숫자는 근거 data 의 값을 옮긴다)."""
        b, w, rve, dr, cov, att = d["benchmark"], d["returns"]["window"], d["reported_vs_estimate"], d["drivers"], d["coverage"], \
            d["attribution"]
        pct = lambda x: f"{abs(x) * 100:.1f}%"  # noqa: E731
        out = [f"수익률은 N-PORT 에 공시된 월간 총수익률(보수 차감 후, 분배금 재투자, 순자산가치 기준)을 이어 붙인 값이고, 벤치마크도 지수 "
               f"자체가 아니라 {b.get('label') or '벤치마크 지수 ETF'}의 같은 방식 공시 수익률이다(그 ETF 의 보수도 빠져 있다).",
               f"벤치마크 선택: {b.get('selection')}. "
               + ("같은 지수를 따르는 ETF끼리 견준 값이라 수익률 차이는 시장보다 잘했거나 못했다는 뜻이 아니다. 앞날의 성과도 뜻하지 않는다."
                  if b.get("same_index") else "시장 비교용이며 앞날의 성과를 뜻하지 않는다.")]
        h = d.get("history") or {}
        if h.get("short"):
            alt = h.get("longer_alternative") or {}
            out.append(f"이 펀드의 공개 N-PORT 공시는 {h.get('nport_filings')}건({h.get('first_period')} 기준부터)이라 최근 1년 비교와 "
                       "여러 분기 추이가 짧거나 없다."
                       + (f" 같은 {alt.get('index')}를 따르는 {alt.get('ticker')}의 공시 이력이 더 길다." if alt.get("ticker") else ""))
        if w["benchmark_missing_months"]:
            out.append(f"벤치마크 수익률이 아직 공개되지 않은 달({', '.join(w['benchmark_missing_months'])})은 점검 구간 비교에서 빠졌다"
                       "(겹치는 달만 견준 값을 함께 둔다).")
        if w["fund_missing_months"]:
            out.append(f"펀드 수익률이 빠진 달: {', '.join(w['fund_missing_months'])}.")
        if rve["gap_pp"] is not None:
            out.append(f"성과 요인은 두 공시 분기말 보유 종목으로 추정한 가격 수익률(보수 차감 전)이라 공시 수익률과 {pct(rve['gap_pp'])}p "
                       "차이가 난다(보수, 배당, 분기 중 매매, 현금·파생상품, 신규 편입·전량 매도 종목이 빠진 영향).")
        ex = dr["excluded"]
        if ex["new_positions"] or ex["exited_positions"]:
            out.append(f"한쪽 공시에만 있는 종목코드(새로 나타난 {ex['new_positions']}개, 이번 비중 {pct(ex['new_weight'] or 0)} · 사라진 "
                       f"{ex['exited_positions']}개, 직전 비중 {pct(ex['exited_weight'] or 0)})는 가격이 한쪽뿐이라 요인 계산에서 빠졌다"
                       "(같은 회사의 종목코드 변경 포함).")
        if cov.get("sector_unclassified_weight_old"):
            out.append(f"업종을 찾지 못한 비중(직전 공시 분기 주식 보유액 기준 {pct(cov['sector_unclassified_weight_old'])})은 '분류 불가'로 셌다.")
        if cov.get("cash_like_share") or cov.get("derivative_positions"):
            out.append(f"현금성 자산(순자산의 {pct(cov.get('cash_like_share') or 0)})과 파생상품 {cov.get('derivative_positions') or 0}건은 "
                       "요인 계산에 들어가지 않는다.")
        out.append(att["reason"] + "." if not att.get("available") else
                   "업종 배분·종목 선택 효과는 펀드와 벤치마크 모두 보유 종목 가격 수익률 추정끼리 견준 값이다.")
        return out

    def fund_performance(self, a: dict) -> dict:
        cik = self._series_cik(a.get("series_id"))
        old, new = str(a.get("period_old") or ""), str(a.get("period_new") or "")
        data, eid = self._performance_ev(cik, old, new)
        out = {"evidence_id": eid, **data, "note": PERFORMANCE_NOTE}
        try:  # 같은 두 공시의 구성 변화(편입·편출·비중 변화). 근거 ID 가 따로 있다
            cdata, ceid = self._composition_ev(cik, old, new)
            out["composition"] = _composition_brief(cdata, ceid)
        except (ToolInputError, SecAccessError, ValueError) as e:
            out["composition"] = {"available": False, "reason": f"구성 변화를 계산하지 못함: {e}"}
        if data["benchmark"].get("same_index"):
            out["benchmark_note"] = (f"벤치마크 {data['benchmark'].get('label')}는 이 펀드와 같은 {data['benchmark'].get('index')}를 따른다. "
                                     "두 ETF의 수익률 차이는 이기고 진 것이 아니라 보수·운용 방식에서 생기는 추적 차이로 쓴다.")
        return out

    # ------------------------------------------------------------------ 구성 변화와 기여 종목(diligent/composition.py)
    def _composition_ev(self, cik: int, old: str, new: str) -> tuple[dict, str]:
        """두 공시 사이 구성 변화와 기여 종목 근거. 항목마다 그 값이 나온 N-PORT 보유내역 근거 ID 를 인용한다."""
        k = ("comp", cik, old, new)
        if k not in self._fund_cache:
            if not old or not new or old >= new:
                raise ToolInputError("비교의 이전 공시 분기는 최신 공시 분기보다 앞서야 합니다.")
            (_, eo), (_, en) = self._holdings_ev(cik, old), self._holdings_ev(cik, new)
            raw, smap = self._perf_raw(cik, old, new)
            data, display = comp.build(self._raw_compare(cik, old, new), raw, eo=eo, en=en, smap=smap, series_id=series_id_of(cik),
                                       quarters=self._quarters(cik))
            data["as_of"] = str(self.as_of) if self.as_of else None
            eid = self.store.add("computed", f"구성 변화와 기여 종목: {old} → {new}", data, type="composition", display=display,
                                 derived_from=[eo, en], key=f"composition:{cik}:{old}:{new}")
            self._fund_cache[k] = (data, eid)
        return self._fund_cache[k]

    def _ground_lines(self, texts: list[str], eid: str) -> dict:
        """코드가 만든 문장의 숫자를 그 문장의 근거 하나 안에서 대조한다(grounding.check_brief_scoped, 브리프와 같은 규칙)."""
        evidence = [e for e in self.store.all() if e["id"] == eid]
        out = {"numbers_checked": 0, "numbers_unmatched": 0, "unmatched": [], "pass": True}
        for i, text in enumerate(texts):
            shadow = {"overall": {"headline": "", "summary": ""}, "top_signals": [], "discarded": [], "ddq_questions": [],
                      "assumption_status": [{"assumption_id": "_composition", "status": "HOLDS", "summary": text, "evidence_ids": [eid]}]}
            r = grounding.check_brief_scoped(shadow, evidence, [], {})
            out["numbers_checked"] += r.get("numbers_checked") or 0
            out["numbers_unmatched"] += r.get("numbers_unmatched") or 0
            out["unmatched"] += [{"line": i, "text": u.get("text"), "reason": u.get("reason")} for u in r.get("unmatched") or []]
        out["pass"] = not out["unmatched"]
        return out

    def composition_section(self) -> dict | None:
        """실행 결과의 '구성 변화와 기여 종목'(화면용): 최근 두 공개 공시를 견주고, 점검 구간이 그와 다르면 그 구간도 견준다.
        화면 문장은 코드가 만들고 근거 대조를 통과한 것만 싣는다. 펀드를 정하지 못했거나 브리프가 없으면 None."""
        s = self.source.fund
        if s is None or self.brief is None:
            return None
        try:
            cik = series_key(s.series_id)
            ps = self._periods(cik)
            out: dict = {"series_id": s.series_id, "segments": [], "history": self._history(cik)}
            if len(ps) < 2:
                out["unavailable"] = (f"공개된 N-PORT 공시가 {len(ps)}건뿐이라 편입·편출을 견줄 수 없습니다(공시가 둘 이상 쌓이면 "
                                      "볼 수 있습니다).")
                return out
            pairs = [("latest", "최근 두 공시", ps[-2], ps[-1])]
            f = self.focus or {}
            review = (f.get("period_old"), f.get("period_new"))
            if f.get("mode") == "fund" and all(review) and review != (ps[-2], ps[-1]) and review[0] < review[1]:
                pairs.append(("review", "점검 구간", *review))
            for key, label, old, new in pairs:
                try:
                    data, eid = self._composition_ev(cik, old, new)
                except (ToolInputError, SecAccessError, ValueError) as e:
                    out.setdefault("errors", []).append(f"{old} → {new}: {e}")
                    continue
                items = comp.lines(data)
                lag = comp.lag_line(data)
                texts = [x["text"] for x in items] + ([lag] if lag else [])
                g = self._ground_lines(texts, eid)
                bad = {u["line"] for u in g["unmatched"]}
                out["segments"].append({
                    "key": key, "label": label, "evidence_id": eid, "period_old": old, "period_new": new,
                    "period_label": comp.period_phrase(data),
                    "lines": [x for i, x in enumerate(items) if i not in bad],
                    "lag_line": lag if lag and len(items) not in bad else None,
                    "grounding": {k: g[k] for k in ("numbers_checked", "numbers_unmatched", "pass")},
                    "dropped_lines": [texts[i] for i in sorted(bad)],
                })
            return out
        except (ToolInputError, nport.NportInputError, SecAccessError, ValueError, KeyError) as e:
            return {"series_id": s.series_id, "segments": [], "unavailable": f"구성 변화를 계산하지 못했습니다: {e}"}

    def brief_notes(self) -> list[str]:
        """최종 브리프 지시문에 덧붙일 이 펀드만의 참고 사항(이미 계산한 값만 쓰고 새로 조회하지 않는다)."""
        out = []
        cfg = self._fund_cache.get("bench_cfg") or {}
        label = (self._fund_cache.get("bench") or {}).get("label") or cfg.get("label") or "벤치마크"
        if cfg.get("relation") == "same_index":
            out.append(f"벤치마크 {label}는 이 펀드와 같은 {cfg.get('benchmark_index')}를 따른다. 종합 요약 셋째 문장과 성과 "
                       "해석에서 벤치마크보다 높았다·낮았다, 이겼다·졌다고 쓰지 말고 두 ETF의 수익률 차이를 '추적 차이(보수·운용 방식 "
                       "차이)'로 쓴다. 벤치마크보다 높았던 달·분기 수는 쓰지 않는다. 셋째 문장의 괄호 표시는 '보수 차감 후 총수익률 기준, "
                       "같은 지수 ETF 비교'로 쓰고, 추적 차이를 앞 문장에서 이미 썼으면 셋째 문장에서는 되풀이하지 않는다.")
        elif cfg.get("relation") == "same_fund":
            out.append("벤치마크가 이 펀드 자신이라 벤치마크 대비 차이를 쓰지 않는다. 셋째 문장에는 펀드 수익률과 순유출입만 쓴다.")
        last = self._fund_cache.get("perf_last")
        perf = self.store.get(last).data if last and self.store.exists(last) else {}
        h = perf.get("history") or {}
        if h.get("short") and not (perf.get("returns") or {}).get("trailing_12m"):
            out.append(f"이 펀드의 공개 N-PORT 공시는 {h.get('nport_filings')}건({h.get('first_period')} 기준부터)이라 최근 12개월 수익률 "
                       "비교가 없다. 종합 요약 셋째 문장에는 점검 구간 수익률을 쓰고, 12개월 비교가 없는 까닭(공시 이력이 짧음)을 짧게 "
                       "밝힌다.")
        return out

    def performance_section(self) -> dict | None:
        """실행 결과의 성과 구획(화면용): 브리프 성과 해석이 인용한 성과 근거(없으면 마지막으로 만든 것)와 에이전트의 해석."""
        perf = (self.brief or {}).get("performance") or {}
        cited = [e for e in perf.get("evidence_ids") or [] if self.store.exists(e) and self.store.get(e).type == "fund_performance"]
        eid = cited[0] if cited else self._fund_cache.get("perf_last")
        if not eid:
            return None
        e = self.store.get(eid)
        return {"evidence_id": eid, "title": e.title, "data": e.data, "display": e.display, "interpretation": perf or None}

    # ------------------------------------------------------------------ 브리프: 성과 해석(펀드 모드에서 필수)과 그 수치 대조
    def submit_brief(self, a: dict) -> dict:
        perf = a.get("performance")
        if not isinstance(perf, dict):
            raise ToolInputError("펀드 모드 브리프에는 성과 해석(performance: summary, drivers, promise_link, evidence_ids)이 필요합니다. "
                                 "비교한 두 공시 분기로 성과와 요인을 먼저 조회하고 그 근거를 인용하세요.")
        eids = [str(x) for x in perf.get("evidence_ids") or []]
        self._check_ids(eids, "성과 해석")
        if not any(self.store.get(e).type == "fund_performance" for e in eids):
            raise ToolInputError("성과 해석(performance)의 evidence_ids 에 성과와 요인 근거의 ID를 넣으세요. 아직 만들지 않았다면 비교한 두 "
                                 "공시 분기로 성과와 요인을 먼저 조회하세요.")
        for key, name in PERFORMANCE_FIELDS:
            text = " ".join(str(perf.get(key) or "").split())
            if not text:
                raise ToolInputError(f"성과 해석의 {name}({key})이 비어 있습니다.")
            if grounding.count_sentences(text) > PERFORMANCE_SENTENCES_MAX:
                raise ToolInputError(f"성과 해석의 {name}({key})은 {PERFORMANCE_SENTENCES_MAX}문장 이내로 씁니다.")
            perf[key] = text
        perf["evidence_ids"] = eids
        return super().submit_brief(a)

    def _ground_brief(self, a: dict) -> dict:
        g = super()._ground_brief(a)
        perf = a.get("performance") or {}
        if not perf:
            return g
        extra = self._ground_performance(perf)
        out = dict(g)
        out["numbers_checked"] = (g.get("numbers_checked") or 0) + extra["numbers_checked"]
        out["numbers_unmatched"] = (g.get("numbers_unmatched") or 0) + extra["numbers_unmatched"]
        out["unmatched"] = list(g.get("unmatched") or []) + extra["unmatched"]
        if "matches" in g:
            out["matches"] = list(g.get("matches") or []) + extra["matches"]
        out["pass"] = bool(g.get("pass")) and extra["pass"]
        return out

    def _ground_performance(self, perf: dict) -> dict:
        """성과 해석의 숫자를 인용한 근거 안에서 대조한다(grounding.check_brief_scoped 를 같은 규칙으로 쓰려고 그 필드만 담은 브리프를
        만들어 넘긴다). 필드 이름은 '성과 해석 …'으로 바꿔 돌려준다."""
        evidence, eids = self.store.all(), list(perf.get("evidence_ids") or [])
        out = {"numbers_checked": 0, "numbers_unmatched": 0, "unmatched": [], "matches": [], "pass": True}
        scoped = getattr(grounding, "check_brief_scoped", None)
        cited = [e for e in evidence if e["id"] in eids]
        for key, name in PERFORMANCE_FIELDS:
            text, field_name = perf.get(key) or "", f"성과 해석 {name}"
            if callable(scoped):
                shadow = {"overall": {"headline": "", "summary": text},
                          "assumption_status": [{"assumption_id": "_performance", "status": "HOLDS", "summary": "", "evidence_ids": eids}],
                          "top_signals": [], "discarded": [], "ddq_questions": []}
                r = scoped(shadow, evidence, self.assumptions, self.mandate or {})
            else:
                nums: list[float] = []
                strs: list[str] = []
                for e in cited:
                    store = type(self.store)()
                    store._items[e["id"]] = self.store.get(e["id"])
                    nums += store.numbers()
                    strs += store.strings()
                r = grounding.check_texts({field_name: text}, nums, strs)
            for kind in ("unmatched", "matches"):
                for u in r.get(kind) or []:
                    if u.get("field") in ("종합 요약", "한 줄 결론", field_name) or str(u.get("field", "")).startswith("가정 _performance"):
                        out[kind].append({**u, "field": field_name})
            out["numbers_checked"] += r.get("numbers_checked") or 0
            out["numbers_unmatched"] += r.get("numbers_unmatched") or 0
            out["pass"] = out["pass"] and bool(r.get("pass"))
        return out

    def _flows_quarters(self, cik: int, period: str) -> int:
        ps = self._periods(cik)
        return max(4, min(12, len([p for p in ps if p >= period])))

    def _fund_flows_ev(self, keys: tuple[str, ...], quarters: int):
        data, eid = super()._fund_flows_ev(keys, quarters)
        sid = keys[0] if keys and _SERIES_ID.fullmatch(keys[0]) else None
        if self.source.is_etf(sid) and not data.get("etf_flow_note"):
            for row in (data.get("quarters") or []) + (data.get("calendar_quarters") or []):
                row["notes"] = [_etf_gross_note(x) for x in row.get("notes") or []]
            s = self.source.series(sid) if sid else self.source.fund
            n_classes = len(getattr(s, "classes", None) or [])
            data["etf_flow_note"] = ETF_MIXED_FLOWS_NOTE.format(n=n_classes) if n_classes > 1 else ETF_FLOWS_NOTE
        return data, eid

    def _flows_for(self, cik: int, period: str) -> tuple[dict, str]:
        return self._fund_flows_ev((series_id_of(cik),), self._flows_quarters(cik, period))

    # ------------------------------------------------------------------ 가정 측정·후보 신호
    def _measure(self, metric: str, view: dict, crd, new_period: str, cik: int, used: list | None = None):
        used = [] if used is None else used
        if metric in ("fund_equity_share", "fund_cash_share", "fund_derivative_positions", "fund_level3_share"):
            mix, eid = self._mix(cik, new_period)
            used.append(eid)
            return {"fund_equity_share": mix.get("equity_share"), "fund_cash_share": mix.get("cash_like_share"),
                    "fund_derivative_positions": mix.get("derivative_positions"),
                    "fund_level3_share": mix.get("level3_share")}[metric]
        if metric == "fund_net_flow_ratio":
            try:
                data, eid = self._flows_for(cik, new_period)
            except ToolInputError:
                return None
            used.append(eid)
            row = next((r for r in data.get("quarters") or [] if r.get("period_end") == new_period), None)
            value = row.get("net_flow_ratio") if row else None
            return value if value is not None else nport.flow_ratio_for(data, new_period)
        if metric == "fund_excess_return_12m":
            try:
                w, eid = self._window_at(cik, new_period)
            except ToolInputError:
                return None
            used.append(eid)
            return w["difference"] if w else None
        return super()._measure(metric, view, crd, new_period, cik, used)

    def _returns_quarters(self, cik: int, period: str) -> int:
        """period 로 끝나는 12개월과 벤치마크 공개 지연(한 공시 분기)까지 읽을 공시 분기 수."""
        return max(4, min(12, len([p for p in self._periods(cik) if p >= period]) + 4))

    def _window_at(self, cik: int, period: str) -> tuple[dict | None, str]:
        """period 가 속한 달로 끝나는 12개월(벤치마크가 모자라면 두 펀드 모두 공개된 그 이전 마지막 달까지)과 수익률 근거 ID."""
        n = self._returns_quarters(cik, period)
        _, eid = self._returns_ev(cik, n)
        fund_m, bench_m = self._fund_cache[("months", cik, n, "")]
        return latest_common_window(fund_m, bench_m, period[:7]), eid

    def evaluate_assumptions(self, a: dict) -> dict:
        out = super().evaluate_assumptions(a)
        for c in self.checks:  # 같은 이름의 지표는 펀드 기준 정의로 보여 준다(근거 data 와 같은 객체라 함께 바뀐다)
            if c["metric"] in FUND_METRIC_DEFINITIONS:
                c["metric_definition"] = FUND_METRIC_DEFINITIONS[c["metric"]]
        return out

    def screen_signals(self, a: dict) -> dict:
        cik, old, new = int(a["cik"]), a["period_old"], a["period_new"]
        crd = a.get("crd")
        c, view, ceid = self._compare(cik, old, new)
        # cik 자리는 시리즈 번호다(mode 로 운용사 점검과 구분한다). 지난 점검 찾기는 cik 와 실행 모드를 함께 본다
        self.focus = {"cik": cik, "series_id": series_id_of(cik), "mode": "fund", "period_old": old, "period_new": new,
                      "crd": crd}
        q = self._quarters(cik)
        prof = self._profile(int(crd)) if crd else None
        (ho, eo), (hn, en) = self._holdings_ev(cik, old), self._holdings_ev(cik, new)
        raw = screen_flags(c, mandate=self.mandate or None, profile=prof[0] if prof else None,
                           quarter_info={p: q[p] for p in (old, new)}, holdings={old: ho, new: hn}, as_of=self.as_of)
        eids = [ceid] + ([prof[2]] if prof else [])
        for f in raw:
            if f["code"] == "LATE_FILING":  # 13F 제출 기한(45일) 규칙이다. N-PORT 기한은 아래에서 따로 본다
                continue
            ev = [ceid, eo, en] if f["code"] in FUND_FILING_SIGNALS else eids
            self._add_signal(f["code"], fund_title(f["title"]), f["severity_hint"], f["facts"], ev, origin="screen", key=f["key"])
        for f in self._fund_flags(cik, old, new, ceid, eo, en):
            self._add_signal(f["code"], f["title"], f["hint"], f["facts"], f["eids"], origin="screen", key=f["key"])
        self._link_assumption_failures(eids)
        return {"signals": [{k: v for k, v in s.items() if k != "_key"} for s in self.signals.values()],
                "thresholds": {**THRESHOLDS, **{f"fund_{k}": v for k, v in FUND_THRESHOLDS.items()}}, "note": SCREEN_NOTE}

    def _fund_flags(self, cik: int, old: str, new: str, ceid: str, eo: str, en: str) -> list[dict]:
        out: list[dict] = []

        def add(code, title, hint, key, eids, **facts):
            out.append({"code": code, "title": title, "hint": hint, "key": f"{code}|{key}", "eids": eids,
                        "facts": {k: (_r(v) if isinstance(v, float) else v) for k, v in facts.items()}})

        q = self._quarters(cik)
        for period in (old, new):
            o = q[period]["original"]
            late = nport_days_late(period, o.filing_date)
            if late > 0:
                deadline = nport_deadline(period).isoformat()
                add("FUND_LATE_FILING", f"{period} 기준 N-PORT 지연 제출: {days_late_text(late)} (제출 기한 {deadline})", "medium",
                    period, [ceid, eo, en], period=period, days_late=late, deadline=deadline, filing_date=o.filing_date)
        mo, mn = self.store.get(eo).data.get("asset_mix") or {}, self.store.get(en).data.get("asset_mix") or {}
        e_old, e_new = mo.get("equity_share"), mn.get("equity_share")
        if e_old is not None and e_new is not None and abs(e_new - e_old) >= FUND_THRESHOLDS["equity_share_shift_pp"]:
            add("FUND_ASSET_MIX_SHIFT", f"주식 비중(순자산 대비) 변화: {fmt_pct(e_old)} → {fmt_pct(e_new)}", "medium", new, [ceid, eo, en],
                equity_share_old=e_old, equity_share_new=e_new)
        cash = mn.get("cash_like_share")
        if cash is not None and cash >= FUND_THRESHOLDS["cash_like_share"]:
            add("FUND_CASH_HIGH", f"현금성 자산 비중 높음(순자산 대비): {fmt_pct(cash)}", "low", new, [en], cash_like_share=cash)
        d_old, d_new = mo.get("derivative_positions") or 0, mn.get("derivative_positions") or 0
        if d_new > 0:
            head = "파생상품 포지션 새로 나타남" if d_old == 0 else "파생상품 포지션 보유"
            add("FUND_DERIVATIVES", f"{head}: {d_new}건(직전 공시 {d_old}건)", "medium" if d_old == 0 else "low", new, [eo, en],
                derivative_positions_old=d_old, derivative_positions_new=d_new, derivative_net_share=mn.get("derivative_net_share"))
        lvl3 = mn.get("level3_share")
        if lvl3 is not None and lvl3 >= FUND_THRESHOLDS["level3_share"]:
            add("FUND_LEVEL3", f"공정가치 3단계 자산(비상장 주식 등) 비중: {fmt_pct(lvl3)}", "medium", new, [en],
                level3_share=lvl3, level3_share_old=mo.get("level3_share"))
        try:
            fdata, feid = self._flows_for(cik, new)
        except ToolInputError:
            fdata, feid = None, None
        row = next((r for r in (fdata or {}).get("quarters") or [] if r.get("period_end") == new), None)
        ratio = row.get("net_flow_ratio") if row else None
        etf = self.source.is_etf(series_id_of(cik))
        if ratio is not None and ratio <= FUND_THRESHOLDS["net_outflow_ratio"]:
            what = "설정·환매 순유출" if etf else "순유출"
            add("FUND_NET_OUTFLOW", f"{new} 공시 분기 {what}: 직전 분기말 순자산의 {fmt_pct(ratio, signed=True)}", "medium", new,
                [feid], net_flow_ratio=ratio, net_flow_usd=row.get("net_flow_usd"), period_end=new)
        if ratio is not None and ratio >= FUND_THRESHOLDS["net_inflow_ratio"]:
            what = "설정·환매 순유입" if etf else "순유입"
            add("FUND_NET_INFLOW", f"{new} 공시 분기 {what}: 직전 분기말 순자산의 {fmt_pct(ratio, signed=True)}(운용 용량 점검 필요)",
                "low", new, [feid], net_flow_ratio=ratio, net_flow_usd=row.get("net_flow_usd"), period_end=new)
        try:
            w, reid = self._window_at(cik, new)
        except ToolInputError:
            w, reid = None, None
        # 벤치마크가 같은 지수를 따르는 ETF(또는 이 펀드 자신)면 차이는 추적 차이라 '벤치마크보다 낮은 수익률' 신호로 만들지 않는다
        if (w and w["difference"] is not None and w["difference"] <= FUND_THRESHOLDS["underperformance_12m"]
                and not self._same_index()):
            label = self._benchmark().get("label") or "벤치마크"
            add("FUND_UNDERPERFORMANCE",
                f"최근 12개월({w['start_month']}~{w['end_month']}) 수익률이 {label}보다 {fmt_pct(-w['difference'])}p 낮음"
                "(보수 차감 후 총수익률 기준)", "low", w["end_month"], [reid],
                fund_return=w["fund_return"], benchmark_return=w["benchmark_return"], difference=w["difference"],
                start_month=w["start_month"], end_month=w["end_month"])
        return out

    def _link_assumption_failures(self, eids: list[str]) -> None:
        """가정 기준 이탈: 같은 사실을 가리키는 신호가 있으면 그 신호에 가정을 잇고, 없으면 '가정 기준 이탈' 신호를 만든다."""
        for chk in self.checks:
            if chk["status"] != "FAIL":
                continue
            asm = next(x for x in self.assumptions if x["id"] == chk["assumption_id"])
            same = [s for s in self.signals.values() if chk["metric"] in _fund_signal_metrics(s)]
            if same:
                for s in same:
                    rel = s["facts"].setdefault("breached_assumptions", [])
                    if asm["id"] not in rel:
                        rel.append(asm["id"])
                    if asm.get("importance", 3) >= 4:
                        s["severity_hint"] = "high"
                continue
            measured = f"{chk['metric_label']} {chk['value_text']}"
            if chk["metric"] in ("adv_disclosures", "sec_registered", "fund_derivative_positions"):
                title = f"가정 기준 이탈: {measured} (기준은 '{chk['criterion_text']}')"
            else:
                title = f"가정 기준 이탈: {measured} (기준 {chk['criterion_text']})"
            self._add_signal("ASSUMPTION_CHECK_FAIL", title, "high" if asm.get("importance", 3) >= 4 else "medium",
                             {"metric": chk["metric"], "value": chk["value"], "operator": chk["operator"],
                              "threshold": chk["threshold"], "threshold_high": chk["threshold_high"],
                              "assumption_id": asm["id"], "assumption_label": asm.get("label")},
                             list(dict.fromkeys(chk.get("evidence_ids", []) + eids)), origin="assumption",
                             key=f"ASSUMPTION_CHECK_FAIL|{asm['id']}")

    # ------------------------------------------------------------------ 참고 자료
    def consult_playbook(self, a: dict, role: str) -> dict:
        refs = fund_playbooks(role)
        topic = str(a.get("topic") or "")
        if topic not in refs:
            raise ToolInputError(f"'{topic}' 참고 자료는 없습니다. 고를 수 있는 주제: {sorted(refs)}")
        ref = refs[topic]
        again = any(x["role"] == role and x["topic"] == topic for x in self.playbook_log)
        self.playbook_log.append({"role": role, "topic": topic, "title": ref.title, "skill": ref.skill})
        out = {"topic": topic, "title": ref.title, "text": ref.text}
        if again:
            out["note"] = "이미 읽은 자료다. 같은 자료를 다시 읽지 않아도 된다."
        return out

    # ------------------------------------------------------------------ 도구 등록부
    def specs(self, role: str) -> list[ToolSpec]:
        base = {s.name: s for s in super().specs(role)}
        refs = fund_playbooks(role)
        own = {
            "fund_profile": ToolSpec("fund_profile", FUND_PROFILE_DESCRIPTION, _obj({"series_id": SERIES_ARG}, ["series_id"]),
                                     self.fund_profile),
            "fund_returns": ToolSpec("fund_returns", FUND_RETURNS_DESCRIPTION,
                                     {"type": "object", "properties": {
                                         "series_id": SERIES_ARG, "n_quarters": {**S_INT, "minimum": 1, "maximum": 12},
                                         "share_class": {**S_STR, "description": "클래스 티커나 클래스 ID(없으면 대상 클래스)"}},
                                      "required": ["series_id", "n_quarters"], "additionalProperties": False},
                                     self.fund_returns),
            "fund_performance": ToolSpec("fund_performance", FUND_PERFORMANCE_DESCRIPTION,
                                         _obj({"series_id": SERIES_ARG, "period_old": S_STR, "period_new": S_STR},
                                              ["series_id", "period_old", "period_new"]), self.fund_performance),
            "consult_playbook": ToolSpec(
                "consult_playbook",
                "참고 자료(플레이북)를 읽는다. 해석이 갈리는 대목에서 필요한 주제만 골라 읽는다. 읽은 기록은 실행 기록에 남는다. 주제: "
                + " / ".join(f"{t}: {r.title}(읽을 때: {r.when})" for t, r in refs.items()),
                _obj({"topic": {"type": "string", "enum": list(refs)}}, ["topic"]),
                lambda a: self.consult_playbook(a, role)),
        }
        out = []
        for name in FUND_ROLE_TOOLS[role]:
            if name in own:
                out.append(self._guarded(own[name], role))
            elif name in base:
                out.append(self._fund_spec(base[name]))
        return out

    def _fund_spec(self, spec: ToolSpec) -> ToolSpec:
        """운용사 모드 도구를 펀드 모드로: 설명을 바꾸고, 'cik' 입력을 'series_id' 로 받는다. 투자자문사 도구에는 펀드용 검사를 붙인다."""
        schema = copy.deepcopy(spec.schema)
        props = schema.get("properties") or {}
        handler = spec.handler
        if spec.name == "submit_assumptions":
            item = props["assumptions"]["items"]["properties"]
            item["metric"]["enum"] = list(self.metric_catalog)
            item["falsifiable_by"]["description"] = ("그 관찰의 출처. public_data=공개 공시(N-PORT, N-CEN, 투자자문사의 IAPD·Form ADV), "
                                                     "manager_answer=펀드(투자자문사) 답변(이 경우 metric은 qualitative)")
            flag = props["thesis_bias_flags"]["items"]["properties"]
            flag["quote"]["description"] = "약속 문구(투자설명서·담당자 논리) 원문에서 한 글자도 바꾸지 않고 옮긴 구절(원문에 없으면 반려)"
            flag["why"]["description"] = "이 펀드의 정기 점검에서 왜 문제가 될 수 있는지 한두 문장"
        if spec.name == "submit_brief":  # 펀드 모드 브리프에는 성과 해석이 꼭 들어간다(숫자는 만든 근거와 대조한다)
            props["performance"] = copy.deepcopy(PERFORMANCE_SCHEMA)
            schema["required"] = [*(schema.get("required") or []), "performance"]
        if spec.name == "form_adv":  # 펀드 모드에서는 13F 포착 비율을 재지 않는다
            props.pop("cik", None)
            props.pop("period", None)
            schema["required"] = [r for r in schema.get("required") or [] if r in props]
        if "cik" in props:
            props.pop("cik")
            schema["properties"] = {"series_id": SERIES_ARG, **props}
            schema["required"] = ["series_id" if r == "cik" else r for r in schema.get("required") or []]
            inner = handler

            def handler(a, inner=inner):
                a = dict(a)
                if "series_id" in a:
                    a["cik"] = self._series_cik(a.pop("series_id"))
                return inner(a)
        if spec.name in ADVISER_TOOLS:
            inner_adv = handler

            def handler(a, inner=inner_adv, name=spec.name):
                self._check_adviser(a.get("crd"))
                out = dict(inner(a))
                out["note"] = FUND_ADV_NOTE + " " + str(out.get("note") or "")
                return out
        if spec.name == "previous_review":
            inner_prev = handler

            def handler(a, inner=inner_prev):
                out = dict(inner(a))
                out["note"] = str(out.get("note") or "").replace("이 운용사의", "이 펀드의")
                return out
        if spec.name == "fund_flows":
            if "series" in props:
                props["series"]["description"] = "대상 펀드의 시리즈 ID(펀드가 전환·합병으로 시리즈가 바뀌었으면 쉼표로 이어서, 최대 3개)"
            inner_flows = handler

            def handler(a, inner=inner_flows):
                out = dict(inner(a))
                data = self.store.get(out["evidence_id"]).data
                if data.get("etf_flow_note"):
                    out["etf_flow_note"] = data["etf_flow_note"]
                out["note"] = FUND_FLOWS_NOTE
                return out
        if spec.name == "fund_flows_search":
            inner_search = handler

            def handler(a, inner=inner_search):
                out = dict(inner(a))
                out["hint"] = ("대상 펀드는 이미 정해져 있다. 후보는 이름으로 찾은 것이므로 대상과 같은 시리즈(또는 같은 펀드의 다른 클래스)인지 "
                               "확인하고, 이름이 비슷한 다른 펀드로 대신하지 않는다.")
                return out
        return ToolSpec(spec.name, FUND_DESCRIPTIONS.get(spec.name, spec.description), schema, handler)

    def _check_adviser(self, crd) -> None:
        try:
            value = int(crd)
        except (TypeError, ValueError):
            value = None
        look = self.source.adviser_lookup()
        crds = {x.crd for x in look.advisers if x.crd}
        if value in crds and value in self._known_ids["crd"]:
            return
        if not look.identified:
            why = "; ".join(look.notes) or "N-CEN 에 CRD 가 적힌 투자자문사가 없음"
            raise ToolInputError(f"이 펀드의 투자자문사를 N-CEN 공시로 특정하지 못해 투자자문사 자료를 조회할 수 없다({why}). 운용 인력·조직에 관한 "
                                 "가정은 추가 질의로 넘긴다.")
        if value in crds:
            raise ToolInputError("먼저 펀드 개요를 조회해 N-CEN 에 적힌 투자자문사의 CRD 를 확인한 뒤 부른다.")
        raise ToolInputError(f"CRD {crd}는 이 펀드의 N-CEN 에 적힌 투자자문사가 아니다. 펀드 개요의 투자자문사 CRD({sorted(crds)})를 쓴다.")


def _composition_brief(data: dict, eid: str) -> dict:
    """성과 도구 결과에 싣는 구성 변화 요약(에이전트용). 숫자는 구성 변화 근거(eid)의 값 그대로다."""
    def pick(rows, keys, n):
        return [{k: r.get(k) for k in keys if r.get(k) is not None} for r in (rows or [])[:n]]

    return {"evidence_id": eid, "period_old": data["period_old"], "period_new": data["period_new"], "basis": data["basis"],
            "added_count": data["added_count"], "added_weight_total": data["added_weight_total"],
            "removed_count": data["removed_count"], "removed_weight_total": data["removed_weight_total"],
            "added": pick(data["added"], ("issuer", "ticker", "weight_new"), 5),
            "removed": pick(data["removed"], ("issuer", "ticker", "weight_old"), 5),
            "weight_increases": pick(data["weight_increases"], ("issuer", "ticker", "weight_old", "weight_new", "weight_change_pp"), 3),
            "weight_decreases": pick(data["weight_decreases"], ("issuer", "ticker", "weight_old", "weight_new", "weight_change_pp"), 3),
            "code_changes": len(data.get("code_changes") or []), "note": COMPOSITION_NOTE}


def _fund_signal_metrics(sig: dict) -> tuple:
    if sig["code"] == "MANDATE_BREACH":
        return MANDATE_RULE_METRICS.get(sig["facts"].get("rule"), ())
    return FUND_SIGNAL_METRICS.get(sig["code"], ())


def _official_names(disp: dict) -> dict:
    """화면에 보일 공식 표기: 종목 이름(N-PORT 원문은 대문자일 때가 많다) → SEC 회사 이름(대소문자가 섞인 공식 표기일 때만).
    근거 데이터가 아니라 표시용이다(숫자 대조에 들어가지 않는다)."""
    company = {s.get("cusip"): s.get("company") for s in disp.get("securities") or [] if s.get("company")}
    out = {}
    for i in disp.get("issuers") or []:
        issuer = i.get("issuer") or ""
        name = next((company[c] for c in i.get("cusips") or [] if c in company), None)
        if issuer and name and re.search(r"[a-z]", name) and not re.search(r"[a-z]", issuer):
            out[issuer] = name
    return out


def fund_title(title: str) -> str:
    """analytics.screen_flags 의 13F·운용사 기준 제목을 펀드 기준으로."""
    t = title.replace("13F 주식 보유액", "펀드 주식 보유액").replace("운용사 전체 기준", "펀드 기준")
    return t.replace("13F", "N-PORT")


def _etf_gross_note(note: str) -> str:
    m = _GROSS_NOTE.match(note)
    if not m:
        return note
    return (f"한 달 설정 또는 환매 총액이 {m.group('base')}의 25% 이상인 달({m.group('months')}): ETF 는 지정 참가회사의 설정·환매"
            "(대개 현물 바스켓 교환)와 세금 관리를 위한 대량 설정·환매로 총액이 커질 수 있어 합병·대형 고객 이동의 근거로 보지 않는다. "
            "판단은 순유출입(설정 − 환매)으로 한다")


def fund_display_name(source: FundSource) -> str:
    return source.fund_label() or (source.fund_query or "")
