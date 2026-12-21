"""사용자에게 보이는 말: 화면(web/assets/js)의 labels.js, rich.js 의 plain(), format.js 일부를 파이썬으로 옮긴 것.

서버가 사람이 읽는 문서(점검 메모, 표)를 만들 때는 이 모듈 한 곳만 쓴다. 아래 표들은 labels.js 의 최종 값(덧붙인 항목까지
합친 값)을 그대로 옮겼다. 화면의 말을 바꾸면 여기도 같이 바꾼다(tests/test_report.py 가 node 로 두 쪽을 대조한다).
영문 코드값(UPHOLD, CONTRADICTS 등)과 내부 필드 이름(net_flow_ratio 등)은 어떤 경우에도 그대로 내보내지 않는다.
"""

from __future__ import annotations

import math
import re
from decimal import ROUND_HALF_UP, Decimal

# ---------------------------------------------------------------- labels.js (최종 값)
# 권고. memo 는 문서에 쓰는 실무 단계 이름(labels.js 주석의 '유지 / 관찰대상(Watch List) 편입 검토 / 심층 점검 상정')
RECOMMENDATION = {
    'MAINTAIN': {'label': '유지', 'tone': 'good', 'blurb': '선정 논리와 어긋나는 신호가 없습니다.', 'memo': '유지'},
    'WATCH': {'label': '관찰대상 검토', 'tone': 'warn', 'blurb': '일부 가정이 약해졌습니다. 관찰대상 편입을 검토합니다.', 'memo': '관찰대상 편입 검토'},
    'REVIEW': {'label': '심층 점검', 'tone': 'bad', 'blurb': '선정 논리의 핵심 가정이 흔들렸습니다. 심층 점검 상정을 권고합니다.', 'memo': '심층 점검 상정'},
}

# 가정의 최종 판정
ASSUMPTION_STATUS = {
    'HOLDS': {'label': '유지', 'tone': 'good'},
    'WEAKENED': {'label': '약화', 'tone': 'warn'},
    'BROKEN': {'label': '훼손', 'tone': 'bad'},
    'UNVERIFIABLE': {'label': '확인 불가', 'tone': 'neutral'},
}

ASSUMPTION_STATUS_ORDER = ("BROKEN", "WEAKENED", "UNVERIFIABLE", "HOLDS")

# 코드의 수치 점검 결과
CHECK_STATUS = {
    'PASS': {'label': '기준 충족', 'tone': 'good'},
    'FAIL': {'label': '기준 이탈', 'tone': 'bad'},
    'NOT_MEASURABLE': {'label': '공시로 측정 불가', 'tone': 'neutral'},
}

# 신호가 선정 논리에 주는 방향
DIRECTION = {
    'CONTRADICTS': {'label': '선정 논리와 어긋남', 'short': '어긋남', 'tone': 'bad'},
    'SUPPORTS': {'label': '선정 논리를 뒷받침', 'short': '뒷받침', 'tone': 'good'},
    'UNCERTAIN': {'label': '판단 보류', 'short': '판단 보류', 'tone': 'warn'},
    'IRRELEVANT': {'label': '선정 논리와 무관', 'short': '무관', 'tone': 'neutral'},
}
DIRECTION_ORDER = ("CONTRADICTS", "UNCERTAIN", "SUPPORTS", "IRRELEVANT")

# 브리프에 남은 신호(반대 측 검증을 거친 신호)를 부르는 이름. 어긋나는 신호만이 아니라 뒷받침·판단 보류 신호도 남는다(labels.js 와 같다)
REMAINING_SIGNALS = "반대 측 검증을 거쳐 남은 신호"


def direction_split(directions) -> list[tuple[str, int]]:
    """남은 신호의 방향 코드 목록 → [(짧은 이름, 개수)] (0인 방향과 모르는 코드는 뺀다. labels.js directionSplit)."""
    n: dict[str, int] = {}
    for d in directions or []:
        if d in DIRECTION:
            n[d] = n.get(d, 0) + 1
    return [(DIRECTION[k]['short'], n[k]) for k in DIRECTION_ORDER if n.get(k)]


def direction_split_text(directions) -> str:
    """"어긋남 4 · 판단 보류 1" (나눌 방향이 없으면 '')"""
    return " · ".join(f"{name} {count}" for name, count in direction_split(directions))

# 반대 측 판정
REDTEAM = {
    'UPHOLD': {'label': '반박되지 않음 · 신호 유지', 'short': '유지', 'tone': 'bad', 'blurb': '반대 측이 다른 설명을 찾지 못했습니다.'},
    'DOWNGRADE': {'label': '영향 하향', 'short': '하향', 'tone': 'warn', 'blurb': '반대 측 반박으로 영향 크기를 낮췄습니다.'},
    'DISMISS': {'label': '오탐 · 기각', 'short': '기각', 'tone': 'neutral', 'blurb': '반대 측 반박으로 신호를 버렸습니다.'},
    'NEEDS_MORE': {'label': '추가 조사 요청', 'short': '추가 조사', 'tone': 'info', 'blurb': '판단에 필요한 자료가 더 필요합니다.'},
    'NOT_REVIEWED': {'label': '검증 대상 아님', 'short': '대상 아님', 'tone': 'neutral', 'blurb': ''},
    'REINSTATE': {'label': '버린 신호 되살림', 'short': '되살림', 'tone': 'bad', 'blurb': '조사 에이전트가 선정 논리와 무관하다고 버린 신호를 반대 측이 되살렸습니다.'},
}

# 반대 측 점검 항목
REDTEAM_CHECKS = {
    '①': '주가 효과로 설명되는가',
    '②': '주식 분할·병합 때문인가',
    '③': '정정 공시가 있었는가',
    '④': '13F의 한계 때문인가',
    '⑤': '한 분기만의 일시적 현상인가',
    '⑥': '그 가정과 정말 관련 있는가',
    '⑦': '영향 크기가 과장됐는가',
    '⑧': '조사 판단에 추론 오류가 있는가',
    '⑨': '버린 신호가 실제로는 가정을 건드리는가',
}

# 버린 신호에 대한 반대 측 판정(UPHOLD = 버린 판단이 맞다). 표에 없는 값은 REDTEAM 이름을 쓴다
DISCARD_VERDICT = {
    'UPHOLD': {'label': '버린 판단이 맞음', 'tone': 'neutral', 'blurb': '반대 측도 이 신호가 선정 논리와 무관하다고 봤습니다.'},
    'REINSTATE': {'label': '되살려야 함', 'tone': 'warn', 'blurb': '반대 측은 이 신호가 가정을 건드린다고 보고 되살리자고 했습니다.'},
}

# 반대 측이 짚은 조사 판단의 추론 오류
REASONING_FLAGS = {
    'NARRATIVE': {'label': '이야기 맞추기', 'help': '여러 신호를 한 줄거리로 엮어 같은 방향으로 판정했거나, 같은 사실을 두 신호로 겹쳐 셌습니다.'},
    'OVERCONFIDENCE': {'label': '과한 확신', 'help': '근거가 한 분기 수치나 대용 지표인데 확신과 영향 크기를 높게 매겼습니다.'},
    'ANCHORING': {'label': '기준점 고정', 'help': '코드가 붙인 주의 수준, 제안된 기준 수치, 가장 최근 분기 하나에 판정이 끌려갔습니다.'},
    'PRO_FORMA': {'label': '형식적 처리', 'help': '근거가 판정 내용과 맞지 않게 붙었거나, 13F의 한계가 수치를 바꿀 수 있는데 영향 크기와 확신에 반영하지 않았습니다.'},
}

# 추가 질의 우선순위
DDQ_PRIORITY = {
    'must': {'label': '필수', 'tone': 'neutral', 'long': '꼭 물어야 할 질문'},
    'should': {'label': '권장', 'tone': 'neutral', 'long': '물어 두면 좋은 질문'},
}

DDQ_PRIORITY_ORDER = ("must", "should")

# 실행 상태
RUN_STATUS = {
    'completed': {'label': '완료', 'tone': 'good'},
    'running': {'label': '실행 중', 'tone': 'info'},
    'failed': {'label': '실패', 'tone': 'bad'},
    'incomplete': {'label': '미완료', 'tone': 'warn'},
}

# 지표. unit 은 metric_value 의 표기 방식, help 는 담당자가 읽는 설명(서버 정의보다 먼저 쓴다)
METRICS = {
    'n_equity_positions': {'label': '보유 종목 수', 'unit': 'count', 'suffix': '개'},
    'top10_weight': {'label': '상위 10종목 비중', 'unit': 'pct'},
    'max_position_weight': {'label': '단일 발행인 최대 비중', 'short': '최대 발행인 비중', 'unit': 'pct', 'help': '13F 주식 보유액 가운데 가장 큰 발행인 한 곳의 비중입니다. 같은 발행인의 주식 종류(종목코드 앞 6자리가 같은 종목)는 합산합니다.'},
    'annualized_turnover': {'label': '분기 회전율(연환산)', 'unit': 'pct', 'ref': True, 'help': '참고 수치: 한 분기 회전율 × 4입니다. 연간 회전율이 아니며, 연간 기준은 최근 4개 분기 회전율로 잽니다.'},
    'quarterly_turnover': {'label': '분기 회전율', 'unit': 'pct', 'ref': True, 'help': '참고 수치: 한 분기의 매수·매도 중 작은 쪽을 두 분기말 주식 보유액의 평균으로 나눈 값입니다(연환산하지 않은 한 분기 수치).'},
    'net_flow_ratio': {'label': '순매매 비율', 'unit': 'pct_signed', 'help': '분기 중 매매로 늘거나 준 금액 ÷ 직전 분기 보유액. 음수면 순매도입니다.'},
    'equity_value_change_pct': {'label': '주식 보유액 변화율', 'short': '보유액 변화율', 'unit': 'pct_signed', 'help': '13F 주식 보유액의 분기 변화율입니다(주가 효과 + 매매 효과).'},
    'option_rows': {'label': '옵션 포지션 수', 'unit': 'count', 'suffix': '건'},
    'option_value_share': {'label': '옵션 비중(기초자산 기준)', 'unit': 'pct'},
    'filing_lag_days': {'label': '13F 제출 소요일', 'unit': 'days', 'ref': True, 'help': '참고 수치: 분기말부터 13F 원본 제출일까지의 날짜 수입니다. 늦었는지는 제출 지연일(기한 대비)로 판단합니다.'},
    'adv_disclosures': {'label': '징계·분쟁 공시 여부', 'short': '징계·분쟁 공시', 'unit': 'bool', 'help': 'IAPD가 조회일 현재 기준으로 알려 주는 해당 여부입니다. 건수나 내용은 이 자료에 없습니다.'},
    'sec_registered': {'label': 'SEC 등록 여부', 'short': 'SEC 등록', 'unit': 'yes'},
    'qualitative': {'label': '정성 항목(공시로 측정 불가)', 'short': '정성 항목', 'unit': 'none'},
    'turnover_ttm': {'label': '최근 4개 분기 회전율(보유내역 기반 추정)', 'short': '최근 4개 분기 회전율', 'unit': 'pct', 'help': '최근 4개 분기의 매수 합계와 매도 합계 중 작은 쪽을 다섯 분기말 주식 보유액의 평균으로 나눈 값입니다. 분기말 보유내역으로 추정하므로 분기 중에 사고판 거래는 빠집니다.'},
    'holding_age_quarters': {'label': '평균 보유 기간(보유액 가중)', 'short': '평균 보유 기간', 'unit': 'quarters', 'help': '지금 보유한 발행인마다 연속해서 보유한 분기 수를 보유액으로 가중 평균한 값입니다. 최근 13개 분기말 안에서만 세므로 실제 보유 기간은 더 길 수 있습니다.'},
    'held_4q_share': {'label': '1년 이상 보유 비중', 'unit': 'pct', 'help': '지금 13F 주식 보유액 가운데 4개 분기 전 분기말부터 빠짐없이 보유해 온 발행인의 비중입니다.'},
    'held_8q_share': {'label': '2년 이상 보유 비중', 'unit': 'pct', 'help': '지금 13F 주식 보유액 가운데 8개 분기 전 분기말부터 빠짐없이 보유해 온 발행인의 비중입니다.'},
    'filing_days_late': {'label': '13F 제출 지연일', 'short': '제출 지연일', 'unit': 'days_late', 'help': '13F 원본 제출일과 제출 기한(분기말 후 45일, 그날이 주말·미국 연방 공휴일이면 다음 영업일)의 차이입니다. 0일 이하이면 기한 안에 낸 것입니다.'},
    'raum_change_pct': {'label': '규제 기준 운용자산 1년 변화율', 'short': '운용자산 1년 변화율', 'unit': 'pct_signed', 'help': 'Form ADV(Item 5.F)의 규제 기준 운용자산을 1년 전 시점에 공개돼 있던 값과 비교한 변화율입니다. 운용사 전체 기준이고 보통 1년에 한 번 갱신됩니다.'},
    'coverage_13f_ratio': {'label': '13F 포착 비율', 'unit': 'pct', 'help': '13F 주식 보유액을 Form ADV의 규제 기준 운용자산으로 나눈 값입니다. 13F가 운용사 전체 자산의 얼마를 보여 주는지 나타냅니다. 두 값의 기준일이 달라 100%를 넘을 수도 있습니다.'},
    'adv_sma_borrowings': {'label': '별도 계좌 차입 거래', 'short': '별도 계좌 차입', 'unit': 'bool', 'help': 'Form ADV(Item 5.K.(2))에서 별도 운용 계좌(펀드가 아닌 일임 계좌) 고객을 위해 차입 거래를 한다고 보고했는지입니다. 펀드 안의 차입은 이 답변에 들어가지 않습니다.'},
    'adv_sma_derivatives': {'label': '별도 계좌 파생상품 거래', 'short': '별도 계좌 파생상품', 'unit': 'bool', 'help': 'Form ADV(Item 5.K.(3))에서 별도 운용 계좌 고객을 위해 파생상품 거래를 한다고 보고했는지입니다. 펀드 안의 파생상품은 이 답변에 들어가지 않습니다.'},
    'holdings_return_q': {'label': '보유 종목 기준 분기 수익률(추정)', 'short': '분기 수익률(추정)', 'unit': 'pct_signed', 'help': '직전 분기와 이번 분기 13F에 모두 있는 주식의 한 분기 가격 수익률입니다(가격 = 13F 금액 ÷ 주식 수, 분할 보정, 직전 분기 보유액으로 가중). 전량 매도·신규 편입 종목, 분기 중 매매, 배당, 보수, 현금은 반영되지 않는 추정치이며 위탁 계좌의 실제 수익률이 아닙니다.'},
    'excess_return_q': {'label': '벤치마크 대비 차이', 'unit': 'pct_signed', 'help': '보유 종목 기준 분기 수익률(추정)에서 벤치마크 지수 ETF의 분기 총수익률(보수 차감 후, 분배금 재투자)을 뺀 값입니다. 배당을 뺀 가격 수익률을 총수익률과 견주므로 배당만큼 운용사 쪽이 낮게 나옵니다.'},
    'sector_drift_q': {'label': '업종 비중 변화', 'unit': 'pct', 'help': '한 분기 동안 13F 주식 보유액의 업종 구성이 바뀐 정도입니다(½ × 업종별 비중 변화의 절댓값 합, 0이면 그대로). 주가 변동과 매매가 함께 반영됩니다.'},
    'fund_net_flow_ratio': {'label': '등록 펀드 순유출입 비율', 'short': '펀드 순유출입', 'unit': 'pct_signed', 'help': '운용사가 운용하는 등록 펀드(뮤추얼 펀드·ETF) 한 개의 분기 순유출입(판매 + 분배금 재투자 − 환매)을 직전 분기말 순자산으로 나눈 값입니다(Form N-PORT). 그 펀드 한 개만의 값이며 일임 계좌·다른 펀드의 자금 흐름은 들어 있지 않습니다.'},
    'key_person_departures': {'label': '핵심 인력 이탈(1년 전 브로셔 대비)', 'short': '핵심 인력 이탈', 'unit': 'count', 'suffix': '건', 'help': 'Form ADV 2부 B(핵심 인력 설명서)에 1년 전에는 실렸지만 지금 판에는 없는 인물 수입니다. 퇴사가 아니라 역할 변경일 수 있어 운용사 확인이 필요합니다.'},
    # 등록 펀드 점검(펀드 모드, diligent/fund_review.py): labels.js 와 같은 값
    'fund_equity_share': {'label': '주식 비중(순자산 대비)', 'short': '주식 비중', 'unit': 'pct', 'help': 'N-PORT 보고 기준일의 보통주·우선주 평가액을 순자산으로 나눈 값입니다. 다른 ETF·펀드와 현금성 자산은 넣지 않습니다.'},
    'fund_cash_share': {'label': '현금성 자산 비중(순자산 대비)', 'short': '현금성 자산 비중', 'unit': 'pct', 'help': 'N-PORT 보고 기준일의 단기 운용 수단(머니마켓펀드 등)과 환매조건부채권 평가액을 순자산으로 나눈 값입니다. 보유 종목 목록에 없는 예금 현금은 빠집니다.'},
    'fund_derivative_positions': {'label': '파생상품 포지션 수', 'short': '파생상품 포지션', 'unit': 'count', 'suffix': '건', 'help': 'N-PORT 보유 종목 가운데 파생상품(옵션·선물·스와프·선도, 매도 포지션 포함) 행 수입니다.'},
    'fund_level3_share': {'label': '공정가치 3단계 자산 비중', 'short': '3단계 자산 비중', 'unit': 'pct', 'help': '관찰할 수 없는 입력으로 평가한 자산(비상장 주식 등)의 평가액을 순자산으로 나눈 값입니다. 유동성 분류는 아닙니다.'},
    'fund_excess_return_12m': {'label': '최근 12개월 벤치마크 대비 차이', 'short': '12개월 벤치마크 대비', 'unit': 'pct_signed', 'help': '펀드 클래스의 최근 12개월 누적 총수익률에서 벤치마크 지수 ETF의 같은 12개월 누적 총수익률을 뺀 값입니다(둘 다 N-PORT 공시 월간 총수익률, 보수 차감 후).'},
}

# 비교 방식
OPERATORS = {
    '<=': '이하',
    '>=': '이상',
    '<': '미만',
    '>': '초과',
    '==': '',
    'between': '범위',
    'none': '',
}

# 위탁 가이드라인 조항
MANDATE_RULES = {
    'max_position_weight': {'label': '단일 종목 비중 한도', 'short': '단일 종목 한도', 'metric': 'max_position_weight', 'kind': 'pct'},
    'max_top10_weight': {'label': '상위 10종목 비중 한도', 'metric': 'top10_weight', 'kind': 'pct'},
    'min_positions': {'label': '최소 보유 종목 수', 'metric': 'n_equity_positions', 'kind': 'count'},
    'max_positions': {'label': '최대 보유 종목 수', 'metric': 'n_equity_positions', 'kind': 'count'},
    'max_quarterly_turnover': {'label': '분기 회전율 한도', 'metric': 'annualized_turnover', 'kind': 'pct'},
    'allow_options': {'label': '옵션 불허 조항', 'short': '옵션 사용', 'metric': 'option_rows', 'kind': 'allow'},
}

# 근거 자료 종류
EVIDENCE_TYPES = {
    'assumptions': {'label': '가정 목록', 'source': '에이전트 제출', 'tone': 'accent'},
    'manager_search': {'label': '운용사 식별', 'source': 'SEC EDGAR · IAPD 검색', 'tone': 'info'},
    'quarter_list': {'label': '13F 제출 이력', 'source': 'SEC EDGAR', 'tone': 'info'},
    'filing': {'label': '13F 공시 원문', 'source': 'SEC EDGAR', 'tone': 'info'},
    'compare': {'label': '분기 비교', 'source': '코드 계산', 'tone': 'neutral'},
    'checks': {'label': '가정 수치 점검', 'source': '코드 계산', 'tone': 'neutral'},
    'trend': {'label': '분기 추이', 'source': '코드 계산', 'tone': 'neutral'},
    'position': {'label': '종목 상세', 'source': '코드 계산', 'tone': 'neutral'},
    'adviser': {'label': '투자자문사 등록 정보', 'source': 'SEC IAPD', 'tone': 'info'},
    'other': {'label': '근거 자료', 'source': '', 'tone': 'neutral'},
    'adv': {'label': 'Form ADV 등록 사항', 'source': 'SEC IAPD · Form ADV', 'tone': 'info'},
    'brochure': {'label': '운용사 브로셔(Form ADV 2부)', 'source': 'SEC IAPD · 브로셔', 'tone': 'info'},
    'fund_search': {'label': '등록 펀드 검색', 'source': 'SEC 투자회사 목록', 'tone': 'info'},
    'nport': {'label': '등록 펀드 자금 흐름', 'source': 'SEC EDGAR · N-PORT', 'tone': 'info'},
    'performance': {'label': '보유 종목 기준 수익률', 'source': '코드 계산', 'tone': 'neutral'},
    'performance_trend': {'label': '수익률 추이', 'source': '코드 계산', 'tone': 'neutral'},
    'fund_profile': {'label': '펀드 개요', 'source': 'SEC EDGAR · N-CEN · 투자설명서', 'tone': 'info'},
    'fund_returns': {'label': '펀드 수익률', 'source': 'SEC EDGAR · N-PORT', 'tone': 'info'},
    'fund_performance': {'label': '성과와 요인', 'source': 'SEC EDGAR · N-PORT · 코드 계산', 'tone': 'neutral'},
    'composition': {'label': '구성 변화와 기여 종목', 'source': 'SEC EDGAR · N-PORT · 코드 계산', 'tone': 'neutral'},
}

# 도구 이름 → 말(plain 이 예전 실행 글의 도구 이름을 바꿀 때 쓴다)
TOOLS = {
    'search_manager': {'label': '운용사 찾기', 'verb': '운용사를 찾는 중'},
    'list_quarters': {'label': '13F 제출 이력 확인', 'verb': '13F 제출 이력을 확인하는 중'},
    'compare_quarters': {'label': '두 분기 비교', 'verb': '두 분기를 비교하는 중'},
    'position_detail': {'label': '종목 상세 조회', 'verb': '종목을 자세히 보는 중'},
    'trend': {'label': '여러 분기 추이 조회', 'verb': '여러 분기 추이를 보는 중'},
    'adviser_profile': {'label': '등록·징계 정보 조회', 'verb': '등록 정보를 확인하는 중'},
    'evaluate_assumptions': {'label': '가정 수치 점검', 'verb': '가정을 수치로 점검하는 중'},
    'screen_signals': {'label': '후보 신호 선별', 'verb': '후보 신호를 고르는 중'},
    'submit_assumptions': {'label': '가정 제출', 'verb': '가정을 제출하는 중', 'submit': True},
    'submit_assessment': {'label': '신호 판정 제출', 'verb': '판정을 제출하는 중', 'submit': True},
    'submit_verdicts': {'label': '반대 측 판정 제출', 'verb': '반대 측 판정을 제출하는 중', 'submit': True},
    'submit_followup': {'label': '추가 조사 결과 제출', 'verb': '추가 조사 결과를 제출하는 중', 'submit': True},
    'submit_brief': {'label': '요약 보고서 제출', 'verb': '요약 보고서를 제출하는 중', 'submit': True},
    'form_adv': {'label': 'Form ADV 정보 조회', 'verb': 'Form ADV를 확인하는 중'},
    'adv_brochure': {'label': '운용 안내서 조회', 'verb': '운용 안내서(Form ADV 2부)를 읽는 중'},
    'fund_flows_search': {'label': '공모펀드 찾기', 'verb': '운용하는 공모펀드를 찾는 중'},
    'fund_flows': {'label': '펀드 자금 흐름 조회', 'verb': '펀드 자금 흐름을 확인하는 중'},
    'performance': {'label': '보유 종목 수익률 추정', 'verb': '보유 종목 기준 수익률을 계산하는 중'},
    'performance_trend': {'label': '보유 종목 수익률 추이', 'verb': '보유 종목 기준 수익률 추이를 보는 중'},
    'consult_playbook': {'label': '참고 자료 확인', 'verb': '참고 자료를 읽는 중'},
    'previous_review': {'label': '지난 점검 불러오기', 'verb': '지난 점검을 불러오는 중'},
    'propose_signal': {'label': '신호 직접 등록', 'verb': '찾은 사실을 신호로 등록하는 중'},
    'fund_profile': {'label': '펀드 개요 조회', 'verb': '펀드 개요와 투자자문사를 확인하는 중'},
    'fund_returns': {'label': '펀드 수익률 조회', 'verb': '펀드의 월간 수익률을 확인하는 중'},
    'fund_performance': {'label': '성과와 요인 계산', 'verb': '성과와 그 요인을 계산하는 중'},
}

# 후보 신호의 종류. 13F는 운용사 전체 자료이므로 가이드라인 '위반'이라고 쓰지 않는다
SIGNAL_CODES = {
    'MANDATE_BREACH': '가이드라인 한도 수준(운용사 전체 기준)',
    'ASSUMPTION_CHECK_FAIL': '가정 기준 이탈',
    'AUM_DROP': '보유액 급감',
    'AUM_SURGE': '보유액 급증',
    'CONCENTRATION_UP': '상위 종목 집중도 상승',
    'SINGLE_NAME_HEAVY': '단일 종목 비중 높음',
    'TURNOVER_HIGH': '높은 회전율',
    'POSITION_COUNT_SHIFT': '보유 종목 수 급변',
    'LARGE_NEW_POSITION': '대규모 신규 편입',
    'LARGE_EXIT': '대규모 전량 매도',
    'OPTIONS_USAGE': '옵션 보유',
    'AMENDED_FILING': '정정 공시',
    'LATE_FILING': '13F 지연 제출',
    'ADV_DISCLOSURES': '징계·분쟁 공시 해당 있음',
    'NOT_SEC_REGISTERED': 'SEC 미등록',
    'ADV_STALE': '등록 서류 갱신 지연',
    'AGENT_PROPOSED': '에이전트가 직접 찾은 신호',
    'AMENDMENT_APPLIED': '정정 공시 반영',
    'CONFIDENTIAL_OMITTED': '비공개 처리로 빠진 종목',
    'TOTALS_MISMATCH': '표지 합계와 보유내역 불일치',
    'COMBINATION_REPORT': '13F 결합 보고서',
    'OTHER_MANAGERS_INCLUDED': '다른 운용사 포함 보고',
    # 펀드 모드의 후보 신호(diligent/fund_review.py 의 FUND_* 코드)
    'FUND_LATE_FILING': 'N-PORT 지연 제출',
    'FUND_ASSET_MIX_SHIFT': '자산 구성 변화',
    'FUND_CASH_HIGH': '현금성 자산 비중 높음',
    'FUND_DERIVATIVES': '파생상품 포지션',
    'FUND_LEVEL3': '공정가치 3단계 자산 비중',
    'FUND_NET_OUTFLOW': '자금 순유출',
    'FUND_NET_INFLOW': '자금 순유입',
    'FUND_UNDERPERFORMANCE': '벤치마크 대비 낮은 수익률',
}

# 신호 종류가 가리키는 지표(labels.js SIGNAL_METRIC, 서버 tools.SIGNAL_METRICS 의 첫 지표)
SIGNAL_METRIC = {
    'POSITION_COUNT_SHIFT': 'n_equity_positions', 'CONCENTRATION_UP': 'top10_weight', 'SINGLE_NAME_HEAVY': 'max_position_weight',
    'TURNOVER_HIGH': 'annualized_turnover', 'AUM_DROP': 'equity_value_change_pct', 'AUM_SURGE': 'equity_value_change_pct',
    'OPTIONS_USAGE': 'option_rows', 'LATE_FILING': 'filing_lag_days', 'ADV_DISCLOSURES': 'adv_disclosures', 'NOT_SEC_REGISTERED': 'sec_registered',
    'FUND_NET_OUTFLOW': 'fund_net_flow_ratio', 'FUND_NET_INFLOW': 'fund_net_flow_ratio', 'FUND_ASSET_MIX_SHIFT': 'fund_equity_share',
    'FUND_CASH_HIGH': 'fund_cash_share', 'FUND_DERIVATIVES': 'fund_derivative_positions', 'FUND_LEVEL3': 'fund_level3_share',
    'FUND_UNDERPERFORMANCE': 'fund_excess_return_12m',
}

# 신호 종류의 중립 이름: 신호가 선정 논리를 뒷받침하거나 수치가 기준을 충족했을 때 쓴다(labels.js SIGNAL_CATEGORY 와 같은 값)
SIGNAL_CATEGORY = {
    'ASSUMPTION_CHECK_FAIL': '가정 수치 점검', 'AUM_DROP': '보유액 변화', 'AUM_SURGE': '보유액 변화', 'CONCENTRATION_UP': '상위 종목 집중도',
    'SINGLE_NAME_HEAVY': '단일 종목 비중', 'TURNOVER_HIGH': '회전율', 'POSITION_COUNT_SHIFT': '보유 종목 수 변화', 'LARGE_NEW_POSITION': '신규 편입',
    'LARGE_EXIT': '전량 매도', 'LATE_FILING': '13F 제출 시기', 'ADV_DISCLOSURES': '징계·분쟁 공시', 'NOT_SEC_REGISTERED': 'SEC 등록 여부',
    'ADV_STALE': '등록 서류 갱신', 'FUND_LATE_FILING': 'N-PORT 제출 시기', 'FUND_ASSET_MIX_SHIFT': '자산 구성', 'FUND_CASH_HIGH': '현금성 자산 비중',
    'FUND_NET_OUTFLOW': '자금 흐름', 'FUND_NET_INFLOW': '자금 흐름', 'FUND_UNDERPERFORMANCE': '벤치마크 대비 수익률',
}
_SIGNAL_CATEGORY_FUND = {'LATE_FILING': 'N-PORT 제출 시기'}


def signal_kind_label(code, mode: str | None = None, neutral: bool = False) -> str | None:
    """신호 종류 이름. neutral 이면(뒷받침하는 신호, 기준을 충족한 수치) 문제를 단정하지 않는 이름(labels.js signalKindLabel)."""
    if neutral:
        name = (_SIGNAL_CATEGORY_FUND.get(code) if mode == "fund" else None) or SIGNAL_CATEGORY.get(code)
        if name:
            return name
    return wording("SIGNAL_CODES", code, mode)


# 펀드 모드(등록 펀드·ETF 한 개, N-PORT 기준)에서 바꿔 읽는 말: 13F·운용사 전체를 가리키는 이름만 바꾼다(labels.js FUND_WORDING)
FUND_WORDING = {
    'TOOLS': {'list_quarters': {'label': 'N-PORT 공시 이력 확인', 'verb': 'N-PORT 공개 공시 이력을 확인하는 중'}},
    'EVIDENCE_TYPES': {
        'quarter_list': {'label': 'N-PORT 공시 이력', 'source': 'SEC EDGAR · N-PORT', 'tone': 'info'},
        'filing': {'label': 'N-PORT 보유내역', 'source': 'SEC EDGAR · N-PORT', 'tone': 'info'},
    },
    'REDTEAM_CHECKS': {'④': 'N-PORT의 한계 때문인가'},
    'SIGNAL_CODES': {'MANDATE_BREACH': '가이드라인 한도 수준(펀드 기준)', 'LATE_FILING': 'N-PORT 지연 제출'},
}


# 위탁 계좌 보유내역 파일로 한 점검(올린 파일, diligent/custody.py)에서 바꿔 읽는 말(labels.js ACCOUNT_WORDING 과 같다).
# 보유내역 수치가 13F(운용사 전체)가 아니라 올린 파일의 계좌 한 개 값이다.
ACCOUNT_SOURCE = '위탁 계좌 자료(올린 파일)'
ACCOUNT_SCOPE = '위탁 계좌 파일 기준'
ACCOUNT_WORDING = {
    'TOOLS': {
        'search_manager': {'label': '점검 대상 확인', 'verb': '점검 대상을 확인하는 중'},
        'list_quarters': {'label': '계좌 보유내역 기준일 확인', 'verb': '올린 파일의 기준일을 확인하는 중'},
        'compare_quarters': {'label': '두 기준일 비교', 'verb': '두 기준일의 계좌 보유내역을 비교하는 중'},
        'trend': {'label': '여러 기준일 추이 조회', 'verb': '여러 기준일 추이를 보는 중'},
    },
    'EVIDENCE_TYPES': {
        'manager_search': {'label': '점검 대상 확인', 'source': ACCOUNT_SOURCE, 'tone': 'info'},
        'quarter_list': {'label': '계좌 보유내역 기준일', 'source': ACCOUNT_SOURCE, 'tone': 'info'},
        'filing': {'label': '계좌 보유내역', 'source': ACCOUNT_SOURCE, 'tone': 'info'},
        'compare': {'label': '분기 비교', 'source': '올린 파일 · 코드 계산', 'tone': 'neutral'},
        'trend': {'label': '분기 추이', 'source': '올린 파일 · 코드 계산', 'tone': 'neutral'},
        'position': {'label': '종목 상세', 'source': '올린 파일 · 코드 계산', 'tone': 'neutral'},
    },
    'REDTEAM_CHECKS': {'③': '파일의 행을 잘못 읽었는가', '④': '계좌 파일의 한계 때문인가'},
    'SIGNAL_CODES': {'MANDATE_BREACH': f'가이드라인 조항 저촉({ACCOUNT_SCOPE})'},
}
_MODE_WORDING = {'fund': FUND_WORDING, 'account': ACCOUNT_WORDING}


def wording(table: str, key, mode: str | None = None):
    """실행 방식에 맞는 이름: mode 가 'fund' 이면 FUND_WORDING, 'account'(올린 계좌 파일)이면 ACCOUNT_WORDING 을 먼저 본다
    (labels.js wording 과 같다)."""
    if key in _MODE_WORDING.get(mode, {}).get(table, {}):
        return _MODE_WORDING[mode][table][key]
    return {"TOOLS": TOOLS, "EVIDENCE_TYPES": EVIDENCE_TYPES, "REDTEAM_CHECKS": REDTEAM_CHECKS,
            "SIGNAL_CODES": SIGNAL_CODES}[table].get(key)

# 예전 실행의 글에 남은 내부 필드 이름 → 말(plain 이 쓴다)
FIELD_WORDS = {
    'as_of': '기준 시점',
    'evidence_ids': '근거 번호',
    'evidence_id': '근거 번호',
    'period_old': '앞 분기',
    'period_new': '뒤 분기',
    'n_quarters': '분기 수',
    'filings_13f': '13F 공시 건수',
    'option_positions_old': '옵션 목록',
    'option_positions_new': '옵션 목록',
    'top_signals': '남은 신호',
    'discarded': '버린 신호',
    'ddq_questions': '추가 질의',
    'assumption_status': '가정 상태',
    'assumption_ids': '관련 가정',
    'assumption_id': '가정',
    'signal_id': '신호',
    'redteam_note': '반대 측 메모',
    'why_it_matters': '중요한 이유',
    'checks_performed': '점검 항목',
    'investigation_summary': '조사 요약',
    'threshold_high': '기준 상한',
    'threshold': '기준값',
    'operator': '비교 방식',
    'metric': '지표',
    'direction': '방향',
    'severity_hint': '주의 수준',
    'price_effect_usd': '주가 효과',
    'trade_effect_usd': '매매 효과',
    'price_effect': '주가 효과',
    'trade_effect': '매매 효과',
    'split_adjusted': '분할 보정',
    'recommendation': '권고',
    'rationale': '판정 사유',
    'magnitude': '영향 크기',
    'confidence': '확신도',
    'notice_filing': '통지 제출(13F-NT)',
    'filing_date': '제출일',
    'equity_value_usd': '주식 보유액',
    'weight_new': '이번 분기 비중',
    'weight_old': '직전 분기 비중',
}


def magnitude_word(v) -> str:
    """0~1 영향 크기를 말로(화면 magnitudeWord)."""
    if not isinstance(v, (int, float)):
        return ""
    return "큼" if v >= 0.7 else "중간" if v >= 0.4 else "작음" if v >= 0.2 else "아주 작음"


def confidence_word(v) -> str:
    """0~1 확신도를 말로(화면 confidenceWord)."""
    if not isinstance(v, (int, float)):
        return ""
    return "높음" if v >= 0.75 else "보통" if v >= 0.5 else "낮음"


def label_of(table: dict, code, key: str = "label", default: str = "") -> str:
    """코드값 → 말. 모르는 코드값은 내보내지 않고 default 를 돌려준다."""
    v = table.get(code) if isinstance(code, str) else None
    if v is None:
        return default
    return v if isinstance(v, str) else v.get(key, default)


def discard_verdict(code) -> dict:
    """버린 신호에 대한 반대 측 판정(화면 brief.js 와 같은 순서: DISCARD_VERDICT → REDTEAM → 검증 대상 아님)."""
    return DISCARD_VERDICT.get(code) or REDTEAM.get(code) or REDTEAM["NOT_REVIEWED"]


# ---------------------------------------------------------------- format.js: 숫자, 지표 값과 기준
DASH = "—"


def _isnum(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _fixed(x: float, digits: int, exact: bool = True) -> str:
    """자바스크립트와 같은 반올림. exact: toFixed 처럼 이진 소수의 정확한 값으로(1.005 → '1.00'),
    아니면 Intl.NumberFormat 처럼 가장 짧은 십진 표기로(1.005 → '1.01'). 한가운데면 위로."""
    d = Decimal(x) if exact else Decimal(repr(float(x)))
    return str(d.quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP))


def num(v, digits: int = 0) -> str:
    """1234567 → '1,234,567' (Intl ko-KR 과 같다)."""
    if not _isnum(v):
        return DASH
    body = _fixed(abs(v), digits, exact=False)
    whole, _, frac = body.partition(".")
    text = f"{int(whole):,}" + (f".{frac}" if frac else "")
    return ("-" if v < 0 else "") + text  # Intl 처럼 0으로 반올림된 음수도 부호를 남긴다


def pct(v, digits: int = 1, signed: bool = False) -> str:
    """비율(0.1651) → '16.5%'. 음수는 '−'(U+2212), signed 면 양수에 '+'."""
    if not _isnum(v):
        return DASH
    x = v * 100
    sign = "−" if x < 0 else "+" if signed and x > 0 else ""
    return f"{sign}{_fixed(abs(x), digits)}%"


def pp(v, digits: int = 1) -> str:
    """비율 차이(0.0137) → '+1.4%p'"""
    if not _isnum(v):
        return DASH
    x = v * 100
    return f"{'−' if x < 0 else '+'}{_fixed(abs(x), digits)}%p"


def metric_value(metric_def: dict | None, v, precise: bool = False) -> str:
    """지표 값을 지표 종류에 맞게(화면 format.metricValue). 모르는 지표는 숫자만."""
    if v is None:
        return DASH
    unit = (metric_def or {}).get("unit")
    if unit == "pct":
        return pct(v, 2 if precise else 1)
    if unit == "pct_signed":
        return pct(v, 2 if precise else 1, signed=True)
    if unit == "count":
        return f"{num(v)}{metric_def.get('suffix') or '개'}"
    if unit == "days":
        return f"{num(v)}일"
    if unit == "pp":
        return pp(v, 2 if precise else 1)
    if unit == "quarters":
        return f"{num(v, 0 if float(v).is_integer() else 2 if precise else 1)}분기" if _isnum(v) else DASH
    if unit == "days_late":
        if not _isnum(v):
            return DASH
        return f"기한 대비 {num(v)}일 지연" if v > 0 else "기한 당일 제출" if v == 0 else f"기한 {num(-v)}일 전 제출"
    if unit == "bool":
        return "해당 있음" if v else "해당 없음"
    if unit == "yes":
        return "등록됨" if v else "미등록"
    return num(v, 0 if float(v).is_integer() else 2) if _isnum(v) else DASH


def _has_criterion(c: dict) -> bool:
    return bool(c) and c.get("metric") != "qualitative" and c.get("operator") not in (None, "", "none") \
        and _isnum(c.get("threshold"))


def criterion_text(c: dict, precise: bool = False) -> str | None:
    """기준을 말로(화면 format.criterionText): '15~25개', '20.0% 이하', '없어야 함'. 수치 기준이 없으면 None."""
    if not _has_criterion(c):
        return None
    d = METRICS.get(c.get("metric"))
    unit = (d or {}).get("unit")
    op, lo, hi = c.get("operator"), c.get("threshold"), c.get("threshold_high")

    def v(x):
        return metric_value(d, x, precise)

    if unit in ("bool", "yes"):
        want = lo > 0 if op == ">=" else lo >= 1 if op == "<=" else bool(lo)
        if unit == "yes":
            return "등록돼 있어야 함" if want else "등록돼 있지 않아야 함"
        return "있어야 함" if want else "없어야 함"
    if unit == "count" and lo == 0 and op in ("==", "<="):
        return "없어야 함"
    if unit == "days_late" and op in ("<=", "=="):
        if lo == 0:
            return "기한 내 제출" if op == "<=" else "기한 당일 제출"
        if op == "<=" and lo > 0:
            return f"기한 대비 {num(lo)}일 이내"
    if op == "<=":
        return f"{v(lo)} 이하"
    if op == ">=":
        return f"{v(lo)} 이상"
    if op == "<":  # 선정 논리가 '미만'·'초과'라고 적은 기준(경계값은 포함하지 않는다)
        return f"{v(lo)} 미만"
    if op == ">":
        return f"{v(lo)} 초과"
    if op == "==":
        return f"정확히 {v(lo)}"
    if op == "between":
        if not _isnum(hi):
            return f"{v(lo)} 이상"
        up = v(hi)
        m = re.search(r"[^\d.,\s]+$", up)
        unit_text = m.group(0) if m else ""
        low = v(lo)
        return f"{low[:-len(unit_text)] if unit_text and low.endswith(unit_text) else low}~{up}"
    return None


def measure_texts(c: dict, value=None) -> dict:
    """측정값과 기준을 같은 자릿수로(화면 format.measureTexts). 반올림하면 같아 보일 만큼 붙어 있으면 둘 다 한 자리 더."""
    d = METRICS.get(c.get("metric"))
    precise = bool(d) and _isnum(value) and any(
        _isnum(t) and t != value and metric_value(d, t) == metric_value(d, value)
        for t in (c.get("threshold"), c.get("threshold_high")))
    return {"value": metric_value(d, value, precise), "criterion": criterion_text(c, precise), "precise": precise}


# ---------------------------------------------------------------- format.js: 조사, 분기, 법인·종목 이름
_JOSA = (("이", "가"), ("을", "를"), ("은", "는"), ("과", "와"), ("으로", "로"), ("이라", "라"), ("이다", "다"))


def josa(word, j) -> str:
    """받침에 맞는 조사: josa('약화', '를') → '를', josa('훼손', '를') → '을'. 한글로 끝나지 않으면 받은 조사 그대로."""
    if not j:
        return ""
    pair = next((p for p in _JOSA if j in p), None)
    w = re.sub(r"['\"’”)\]」』\s]+$", "", str(word if word is not None else ""))
    c = ord(w[-1]) if w else 0
    if not pair or not 0xAC00 <= c <= 0xD7A3:
        return j
    jong = (c - 0xAC00) % 28
    if pair[0] == "으로":
        return "로" if jong in (0, 8) else "으로"
    return pair[0] if jong else pair[1]


def quarter(period) -> str:
    """'2026-06-30' → '2026년 2분기'"""
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", str(period or ""))
    if not m:
        return str(period or "")
    return f"{m.group(1)}년 {(int(m.group(2)) + 2) // 3}분기"


def quarter_range(a, b, sep: str = " → ") -> str:
    """'2026-03-31', '2026-06-30' → '2026년 1분기 → 2분기' (해가 다르면 둘 다 연도를 쓴다)"""
    if not a or not b:
        return ""
    qa, qb = quarter(a), quarter(b)
    if str(a)[:4] == str(b)[:4]:
        qb = re.sub(r"^\d{4}년\s*", "", qb)
    return f"{qa}{sep}{qb}"


def period_label(period) -> str:
    """보고 기준일(화면 format.js periodLabel): 달력 분기말이면 '2026년 2분기', 아니면(N-PORT 회계 분기말) '2026년 7월말'."""
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", str(period or ""))
    if not m:
        return str(period or "")
    return quarter(period) if int(m.group(2)) % 3 == 0 else f"{m.group(1)}년 {int(m.group(2))}월말"


def period_range(a, b, sep: str = " → ") -> str:
    """두 보고 기준일(화면 format.js periodRange): '2026년 4월말 → 7월말', 달력 분기말이면 quarter_range 와 같다."""
    if not a or not b:
        return ""
    pa, pb = period_label(a), period_label(b)
    if str(a)[:4] == str(b)[:4]:
        pb = re.sub(r"^\d{4}년\s*", "", pb)
    return f"{pa}{sep}{pb}"


_NAME_WORDS = {
    "INC": "Inc", "CORP": "Corp", "CO": "Co", "COS": "Cos", "LTD": "Ltd", "LLC": "LLC", "LP": "LP", "LLP": "LLP", "PLC": "plc",
    "NV": "NV", "SA": "SA", "AG": "AG", "ETF": "ETF", "REIT": "REIT", "ADR": "ADR", "ADS": "ADS", "USA": "USA", "US": "US",
    "UK": "UK", "SPDR": "SPDR", "ISHARES": "iShares", "JPMORGAN": "JPMorgan", "HLDGS": "Holdings", "HLDG": "Holding",
    "GRP": "Group", "INTL": "International", "MGMT": "Management", "FINL": "Financial", "SVCS": "Services", "TR": "Trust",
    "CL": "Class", "STMICROELECTRONICS": "STMicroelectronics",
    # 13F 이름 칸(30자)에서 잘린 낱말
    "MANUFAC": "Manufacturing", "MANUFACT": "Manufacturing", "MANUFACTUR": "Manufacturing", "MANUFACTURIN": "Manufacturing",
}
_NAME_KEEP = {"IBM", "AMD", "AIG", "CME", "UPS", "HCA", "EOG", "ITT", "MSCI", "NYSE", "GE", "UBS", "HSBC", "ING", "SAP", "ASML",
              "TSMC", "KLA", "AES", "ADP", "EQT", "IAC", "SEI", "KKR", "CCC", "II", "III", "IV", "AI", "CLO", "CDW", "YPF", "BBB",
              "ARK"}
# 공시가 대소문자를 섞어 적었지만 모든 낱말의 첫 글자만 크게 쓴 이름("Cdw Corp", "Ishares Inc")에서 고칠 낱말(화면 format.js 와 같다)
_MIXED_FIX = {"Cdw": "CDW", "Ypf": "YPF", "Bbb": "BBB", "Clo": "CLO", "Ishares": "iShares", "Stmicroelectronics": "STMicroelectronics",
              "Jpmorgan": "JPMorgan", "Spdr": "SPDR", "Etf": "ETF", "Llc": "LLC", "Ii": "II", "Iii": "III", "Manufac": "Manufacturing",
              "Manufactur": "Manufacturing", "Manufacturin": "Manufacturing"}


def _tidy_raw(raw) -> str:
    """등록상표 표시((R), ®)와 EDGAR 법인명 끝의 주(州)·구분 표시('CDW CORP/DE', '… CO /TA')를 뗀다(format.js tidyRaw)."""
    s = re.sub(r"\s*\((?:R|TM|SM)\)|[®™℠]", "", str(raw or ""), flags=re.I)
    s = re.sub(r"(?:\s*/\s*[A-Za-z]{1,4}\s*/?)+\s*$", "", s)
    s = re.sub(r"\bi(?=[A-Z]{3,}\b)", "I", s)  # 'iSHARES TRUST' → 대문자 이름으로 보고 읽기 좋게('iShares Trust')
    return re.sub(r"\s+", " ", s).strip()


def _fix_mixed(s: str) -> str:
    s = re.sub(r"\b[A-Z][a-z]+\b", lambda m: _MIXED_FIX.get(m.group(0), m.group(0)), s)
    return re.sub(r"\bS A$", "SA", re.sub(r"\bN V$", "NV", s))
_NAME_SMALL = {"OF", "AND", "THE", "FOR", "IN", "ON", "AT", "DE", "LA", "DU", "VAN", "VON"}
_NAME_TAIL = {"DEL", "NEW"}
_NAME_SUFFIX = {"INC", "INCORPORATED", "CORP", "CORPORATION", "CO", "COMPANY", "LLC", "LP", "LLP", "LTD", "LIMITED", "PLC",
                "NV", "SA", "AG", "TR"}
_SHARE_CLASS = {"CL", "CLASS", "SER", "SERIES"}
_DROP_TAIL = {"COM", "DEL", "NEW", "&", "AND", "THE"}


def _core(w: str) -> str:
    return re.sub(r"[^A-Z0-9&]", "", w)


def _join_initials(s: str) -> str:
    for pat, rep in ((r"\bL\s+L\s+C\b", "LLC"), (r"\bL\s+L\s+P\b", "LLP"), (r"\bL\s+P\b", "LP"), (r"\bN\s+V\b", "NV"),
                     (r"\bS\s+A\b", "SA")):
        s = re.sub(pat, rep, s, flags=re.ASCII)
    return s


def _cap(p: str) -> str:
    return p[0] + p[1:].lower() if p else p


def _readable(words: list[str]) -> str:
    out = []
    for i, w in enumerate(words):
        pre, mid, post = re.match(r"^([^A-Z0-9]*)(.*?)([^A-Z0-9]*)$", w, re.S).groups()
        if not mid:
            word = ""
        elif re.search(r"\d", mid):
            word = mid
        elif mid in _NAME_WORDS:
            word = _NAME_WORDS[mid]
        elif mid in _NAME_KEEP or ("&" in mid and len(mid) <= 5):
            word = mid
        elif i > 0 and mid in _NAME_SMALL:
            word = mid.lower()
        else:
            parts = re.split(r"([-/.'&])", mid)
            # 아포스트로피 뒤 한 글자는 소문자: "CAMPBELL'S" → "Campbell's"("Campbell'S"로 남기지 않는다. format.js 와 같다)
            word = "".join(p.lower() if len(p) == 1 and k > 0 and parts[k - 1] == "'" else
                           p if len(p) == 1 or p in _NAME_KEEP or (len(p) <= 3 and re.fullmatch(r"[A-Z]+", p)
                                                                   and not re.search(r"[AEIOU]", p))
                           else _cap(p) for k, p in enumerate(parts))
        out.append(pre + word + post)
    return " ".join(out).strip()


def issuer_full(raw) -> str:
    """공시의 대문자 법인·종목 이름을 읽기 좋게, 법인 접미사까지: 'MASTERCARD INCORPORATED' → 'Mastercard Incorporated'."""
    s = _tidy_raw(raw)
    if not s or re.search(r"[a-z]", s):
        return _fix_mixed(s)
    words = _join_initials(s).split(" ")
    if len(words) > 2 and _core(words[-1]) in _NAME_TAIL and _core(words[-2]) in _NAME_SUFFIX:
        words = words[:-1]
    return _readable(words)


def issuer_name(raw) -> str:
    """짧은 이름(법인 접미사를 뗀다): 'MASTERCARD INCORPORATED' → 'Mastercard', 'AKRE CAPITAL MANAGEMENT, LLC' → 'Akre Capital Management'."""
    s = _tidy_raw(raw)
    if not s:
        return ""
    mixed = bool(re.search(r"[a-z]", s))
    if mixed:
        s = _fix_mixed(s)
    words = _join_initials(s.upper() if mixed else s).split(" ")
    shown = s.split(" ") if mixed else words
    n = len(words)

    def key(i):
        return _core(words[i].replace(".", "").replace(",", ""))

    while n > 1:
        k = key(n - 1)
        if (k in _NAME_SUFFIX and k != "TR") or k in _DROP_TAIL:
            n -= 1
        elif n > 2 and re.fullmatch(r"[A-Z]", k) and key(n - 2) in _SHARE_CLASS:
            n -= 2
        else:
            break
    if mixed and len(shown) == len(words):
        return re.sub(r"[,\s]+$", "", " ".join(shown[:n]))
    return re.sub(r"[,\s]+$", "", _readable(words[:n]))


# ---------------------------------------------------------------- rich.js plain(): 예전 실행 글의 내부 표현 → 말
def _from(table: dict, key: str = "label") -> dict:
    return {k: (v if isinstance(v, str) else v[key]) for k, v in table.items()}


# rich.js 와 같은 표: 코드값 → 말, 내부 필드·지표·조항 이름 → 말
CODE_WORDS = {**_from(RECOMMENDATION), **_from(ASSUMPTION_STATUS), **_from(DIRECTION), **_from(REDTEAM, "short"),
              **_from(CHECK_STATUS), **SIGNAL_CODES}
KEY_WORDS = {**_from(MANDATE_RULES), **_from(METRICS), **FIELD_WORDS,
             "qualitative": "정성 항목", "annualized_turnover": "회전율 추정(분기 연환산)",
             "quarterly_turnover": "분기 회전율 추정", "allow_options": "옵션 사용 금지"}
# 이름이 바뀐 낱말. 13F는 운용사 전체 자료라 위탁 계좌의 가이드라인 '위반'을 확정할 수 없다(제품의 말은 '이탈').
_RETIRED = ((re.compile(r"운용사\s*질의서|질의서|\bDDQ\b", re.A), "추가 질의"),
            (re.compile(r"레드\s?팀|\bred[\s-]?team\b", re.A | re.I), "반대 측"),
            (re.compile("위반으로"), "이탈로"), (re.compile("위반"), "이탈"),
            (re.compile(r"브로셔\s*설명서"), "핵심 인력 설명서"))
# 문장 속 공시 원문 그대로의 대문자 회사 이름 → 표에 쓰는 이름(rich.js tidyCapsNames). 법인 형태로 끝나는 두 낱말 이상의 대문자 묶음만.
_CAPS_NAME_RE = re.compile(r"(^|[^A-Za-z0-9&])((?:[A-Z0-9][A-Z0-9&'.-]*\s+){1,6}(?:INC|INCORPORATED|CORP|CORPORATION|CO|COMPANY|"
                           r"LTD|LIMITED|PLC|LLC|LP|NV|SA|AG|HOLDINGS|HLDGS)\.?)(?![A-Za-z0-9])")


def _tidy_caps_names(s: str) -> str:
    return _CAPS_NAME_RE.sub(lambda m: (m.group(1) + (issuer_name(m.group(2)) or m.group(2))
                                        if re.search(r"[A-Z]{3}", m.group(2)) else m.group(0)), s)


def _alt(keys) -> str:
    return "|".join(re.escape(k) for k in sorted(keys, key=len, reverse=True))


# 자바스크립트 정규식처럼 \b·\w 를 영문 기준으로 본다(re.ASCII). 그렇지 않으면 'HOLDS는'의 경계를 찾지 못한다.
_A = re.ASCII
_JOSA_TAIL = r"(?:(으로|이라|이다|을|를|이|가|은|는|와|과|로|라|다)(?=[\s,.)!?·:;'\"」]|$))?"
_CODES = _alt(CODE_WORDS)
_CODE_AFTER_RE = re.compile(rf"([가-힣'’)])\s?\((?:{_CODES})\)", _A)
_CODE_BEFORE_RE = re.compile(rf"\b(?:{_CODES})\s?\(([^()\d]*[가-힣][^()\d]*)\)", _A)
_CODE_RE = re.compile(rf"(['\"‘“]?)\b({_CODES})\b(['\"’”]?){_JOSA_TAIL}", _A)
_TOOL_RE = re.compile(rf"\b({_alt(k for k in TOOLS if '_' in k)})\b{_JOSA_TAIL}", _A)
_KEY_AFTER_RE = re.compile(rf"([가-힣)])\s?\((?:{_alt(KEY_WORDS)})\)", _A)
_KEY_RE = re.compile(rf"\b({_alt(KEY_WORDS)})\b{_JOSA_TAIL}", _A)
_SNAKE_RE = re.compile(rf"\b[A-Za-z]+(?:_[A-Za-z0-9]+)+\b{_JOSA_TAIL}", _A)
_NUM = r"([0-9]+(?:\.[0-9]+)?)"
_MAG_SHIFT_RE = re.compile(rf"\bmagnitude\s*[:=]?\s*{_NUM}\s*(?:→|->|에서)\s*{_NUM}{_JOSA_TAIL}", _A | re.I)
_MAG_RE = re.compile(rf"\bmagnitude\s*[:=]?\s*{_NUM}(?:\s*~\s*{_NUM})?{_JOSA_TAIL}", _A | re.I)
_CONF_RE = re.compile(rf"\bconfidence\s*[:=]?\s*{_NUM}{_JOSA_TAIL}", _A | re.I)
_NEEDS_WORK = re.compile(r"[A-Za-z_]|질의서|레드|위반|브로셔")


def _mag(m: re.Match) -> str:
    a, b, j = m.group(1), m.group(2), m.group(3)
    w = magnitude_word(float(b if b is not None else a))
    return f"영향 크기 '{w}'{josa(w, j)}"


def _mag_shift(m: re.Match) -> str:
    a, b = magnitude_word(float(m.group(1))), magnitude_word(float(m.group(2)))
    return f"영향 크기 '{a}' → '{b}'{josa(b, m.group(3))}"


def _conf(m: re.Match) -> str:
    w = confidence_word(float(m.group(1)))
    return f"확신도 '{w}'{josa(w, m.group(2))}"


def plain(text) -> str:
    """내부 표현을 읽을 수 있는 말로 바꾼다(화면 rich.js plain() 과 같은 규칙).

    예전 실행의 글에 남은 코드값(HOLDS), 지표·필드 이름(net_flow_ratio), 도구 이름(compare_quarters),
    magnitude 0.5 같은 표현을 다루고, 바뀐 낱말 뒤의 조사는 받침에 맞게 고친다.
    """
    s = str(text if text is not None else "")
    if not _NEEDS_WORK.search(s):
        return s
    s = re.sub(r"`([A-Za-z]+(?:_[A-Za-z0-9]+)+|[A-Z]{4,})`", r"\1", s)
    s = re.sub(r"\bas_of\s*기준(?!\s*시점)", "기준 시점", s, flags=_A)
    s = _MAG_SHIFT_RE.sub(_mag_shift, s)
    s = _MAG_RE.sub(_mag, s)
    s = _CONF_RE.sub(_conf, s)
    s = _CODE_AFTER_RE.sub(r"\1", s)
    s = _CODE_BEFORE_RE.sub(r"\1", s)
    s = _CODE_RE.sub(lambda m: f"'{CODE_WORDS[m.group(2)]}'{josa(CODE_WORDS[m.group(2)], m.group(4))}", s)
    s = _TOOL_RE.sub(lambda m: f"「{TOOLS[m.group(1)]['label']}」{josa(TOOLS[m.group(1)]['label'], m.group(2))}", s)
    s = _KEY_AFTER_RE.sub(r"\1", s)
    s = _KEY_RE.sub(lambda m: KEY_WORDS[m.group(1)] + josa(KEY_WORDS[m.group(1)], m.group(2)), s)
    s = re.sub(r"\[((?:'[^']*'(?:,\s*)?)+)\]", lambda m: m.group(1).replace("'", ""), s)
    s = _SNAKE_RE.sub(lambda m: "해당 항목" + josa("해당 항목", m.group(1)), s)
    s = re.sub(r"^(\s*\|\s*)id(\s*\|)", r"\1번호\2", s, flags=re.M | re.I)
    for pat, word in _RETIRED:
        s = pat.sub(word, s)
    return _tidy_caps_names(s)
