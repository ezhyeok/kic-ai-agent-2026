// 내부 코드값 → 사용자에게 보이는 말. 화면 어디에도 영문 코드값·필드명을 그대로 내보내지 않는다.
// tone: good | warn | bad | info | neutral | accent | agent-*  (색은 CSS 토큰이 정한다)

export const RECOMMENDATION = {
  // 실무 단계에 맞춘 이름: 유지 / 관찰대상(Watch List) 편입 검토 / 심층 점검 상정
  MAINTAIN: { label: '유지', tone: 'good', blurb: '선정 논리와 어긋나는 신호가 없습니다.' },
  WATCH: { label: '관찰대상 검토', tone: 'warn', blurb: '일부 가정이 약해졌습니다. 관찰대상 편입을 검토합니다.' },
  REVIEW: { label: '심층 점검', tone: 'bad', blurb: '선정 논리의 핵심 가정이 흔들렸습니다. 심층 점검 상정을 권고합니다.' },
};

export const ASSUMPTION_STATUS = {
  HOLDS: { label: '유지', tone: 'good' },
  WEAKENED: { label: '약화', tone: 'warn' },
  BROKEN: { label: '훼손', tone: 'bad' },
  UNVERIFIABLE: { label: '확인 불가', tone: 'neutral' },
};
export const ASSUMPTION_STATUS_ORDER = ['BROKEN', 'WEAKENED', 'UNVERIFIABLE', 'HOLDS'];

export const CHECK_STATUS = {
  PASS: { label: '기준 충족', tone: 'good' },
  FAIL: { label: '기준 이탈', tone: 'bad' },
  NOT_MEASURABLE: { label: '공시로 측정 불가', tone: 'neutral' },
};

export const DIRECTION = {
  CONTRADICTS: { label: '선정 논리와 어긋남', tone: 'bad' },
  SUPPORTS: { label: '선정 논리를 뒷받침', tone: 'good' },
  UNCERTAIN: { label: '판단 보류', tone: 'warn' },
  IRRELEVANT: { label: '선정 논리와 무관', tone: 'neutral' },
};

export const REDTEAM = {
  UPHOLD: { label: '반박 실패 · 신호 유지', short: '유지', tone: 'bad', blurb: '반대 측이 다른 설명을 찾지 못했습니다.' },
  DOWNGRADE: { label: '영향 하향', short: '하향', tone: 'warn', blurb: '반대 측 반박으로 영향 크기를 낮췄습니다.' },
  DISMISS: { label: '오탐 · 기각', short: '기각', tone: 'neutral', blurb: '반대 측 반박으로 신호를 버렸습니다.' },
  NEEDS_MORE: { label: '추가 조사 요청', short: '추가 조사', tone: 'info', blurb: '판단에 필요한 자료가 더 필요합니다.' },
  NOT_REVIEWED: { label: '검증 대상 아님', short: '대상 아님', tone: 'neutral', blurb: '' },
};

/** 반대 측 점검 항목(①~⑦) */
export const REDTEAM_CHECKS = {
  '①': '주가 효과로 설명되는가', '②': '주식 분할·병합 때문인가', '③': '정정 공시가 있었는가',
  '④': '13F의 한계 때문인가', '⑤': '한 분기만의 일시적 현상인가', '⑥': '그 가정과 정말 관련 있는가', '⑦': '영향 크기가 과장됐는가',
};

export const RUN_STATUS = {
  completed: { label: '완료', tone: 'good' },
  running: { label: '실행 중', tone: 'info' },
  failed: { label: '실패', tone: 'bad' },
  incomplete: { label: '미완료', tone: 'warn' },
};

/** 에이전트. tone 은 식별색이다(상태색·링크색과 겹치지 않는다): 가정 분해 청록, 조사 짙은 중립색, 반대 측 보라, 검증기 회색. */
export const AGENTS = {
  decomposer: { label: '가정 분해', role: '선정 논리를 점검 가능한 가정으로 나눕니다', tone: 'agent-decomposer' },
  investigator: { label: '조사', role: '공시를 조사해 신호와 가정을 연결합니다', tone: 'agent-investigator' },
  redteam: { label: '반대 측', role: '판정을 깨는 다른 설명을 찾습니다', tone: 'agent-redteam' },
  harness: { label: '검증기', role: '제출물의 구조와 숫자를 코드로 대조합니다', tone: 'agent-harness' },
};
export const AGENT_ORDER = ['decomposer', 'investigator', 'redteam'];
export const agentDef = k => AGENTS[k] || AGENTS.harness;
/** 화면에 쓰는 이름: "조사 에이전트", "검증기". long 이면 검증기가 코드임을 밝힌다("검증기(코드)"). */
export const agentName = (k, { long = false } = {}) =>
  (AGENTS[k] && k !== 'harness' ? `${AGENTS[k].label} 에이전트` : long ? '검증기(코드)' : '검증기');

export const PHASES = {
  decompose: { n: 1, label: '가정 분해', desc: '선정 논리를 점검 가능한 가정으로' },
  investigate: { n: 2, label: '조사·판정', desc: '공시를 조사해 신호를 가정에 연결' },
  redteam: { n: 3, label: '반대 측 검증', desc: '판정을 깨는 다른 설명 찾기' },
  brief: { n: 4, label: '브리프·수치 대조', desc: '반박을 반영하고 숫자를 근거와 대조' },
};

/** 단계별 설명(소개·새 점검 화면): 누가 무엇을 하고, 코드가 무엇을 확인해야 다음 단계가 열리는지 */
export const STAGES = [
  { key: 'decompose', agents: ['decomposer'], line: '담당자가 쓴 선정 논리를 수치로 점검할 수 있는 가정으로 나눕니다.', gate: '지표와 기준을 갖춘 가정만 통과' },
  { key: 'investigate', agents: ['investigator'], line: '공시를 직접 조회해 신호를 찾고, 그 신호가 어느 가정을 건드리는지 판정합니다.', gate: '후보 신호를 모두 판정하고, 실제 근거만 인용' },
  { key: 'redteam', agents: ['redteam'], line: '조사 에이전트와 분리된 맥락에서, 판정마다 다른 설명이 가능한지 따집니다.', gate: '판정된 신호를 하나도 빼지 않고 검토' },
  { key: 'brief', agents: ['investigator', 'harness'], line: '반박을 반영해 브리프를 쓰고, 문장 속 숫자를 근거 데이터와 대조합니다.', gate: '근거에 없는 숫자가 있으면 반려' },
];

/** 지표. unit 은 format.metricValue 가 쓴다. short 는 좁은 칸(표 머리, 요약 줄)에 쓰는 이름.
 *  회전율은 보유내역 변화로 추정한 분기 값의 연환산이다. 직전 4개 분기 합산 값이 들어오기 전까지 이 이름을 쓴다. */
export const METRICS = {
  n_equity_positions: { label: '보유 종목 수', unit: 'count', suffix: '개' },
  top10_weight: { label: '상위 10종목 비중', unit: 'pct' },
  max_position_weight: { label: '최대 종목 비중', unit: 'pct' },
  annualized_turnover: { label: '보유내역 기반 회전율 추정(분기 연환산)', short: '회전율 추정', unit: 'pct',
    help: '두 분기 보유내역의 변화로 추정한 분기 회전율을 1년으로 환산한 값입니다. 분기 중의 매매는 반영되지 않습니다.' },
  quarterly_turnover: { label: '보유내역 기반 분기 회전율 추정', short: '분기 회전율 추정', unit: 'pct' },
  net_flow_ratio: { label: '순매매 비율', unit: 'pct_signed', help: '분기 중 매매로 늘거나 준 금액 ÷ 직전 분기 보유액. 음수면 순매도입니다.' },
  equity_value_change_pct: { label: '보유액 변화율', unit: 'pct_signed' },
  option_rows: { label: '옵션 포지션 수', unit: 'count', suffix: '건' },
  option_value_share: { label: '옵션 비중(기초자산 기준)', unit: 'pct' },
  filing_lag_days: { label: '13F 제출 경과일', unit: 'days' },
  adv_disclosures: { label: '징계·분쟁 공시 여부', short: '징계·분쟁 공시', unit: 'bool', help: 'IAPD가 조회일 현재 기준으로 알려 주는 해당 여부입니다. 건수나 내용은 이 자료에 없습니다.' },
  sec_registered: { label: 'SEC 등록 여부', short: 'SEC 등록', unit: 'yes' },
  qualitative: { label: '정성 항목(공시로 측정 불가)', short: '정성 항목', unit: 'none' },
};
export const metricLabel = m => METRICS[m]?.label || m;
/** 좁은 칸용 지표 이름. 모르는 지표는 일반 이름으로 바꾼다(내부 이름을 내보이지 않는다). */
export const metricShort = m => METRICS[m]?.short || METRICS[m]?.label || '기타 지표';

export const OPERATORS = { '<=': '이하', '>=': '이상', '==': '', between: '범위', none: '' };

/** 위탁 가이드라인 조항: 이름과 그 조항이 가리키는 지표. kind 는 값 표기 방식(format.mandateItems). */
export const MANDATE_RULES = {
  max_position_weight: { label: '단일 종목 비중 한도', short: '단일 종목 한도', metric: 'max_position_weight', kind: 'pct' },
  max_top10_weight: { label: '상위 10종목 비중 한도', metric: 'top10_weight', kind: 'pct' },
  min_positions: { label: '최소 보유 종목 수', metric: 'n_equity_positions', kind: 'count' },
  max_positions: { label: '최대 보유 종목 수', metric: 'n_equity_positions', kind: 'count' },
  max_quarterly_turnover: { label: '분기 회전율 한도', metric: 'annualized_turnover', kind: 'pct' },
  allow_options: { label: '옵션 불허 조항', short: '옵션 사용', metric: 'option_rows', kind: 'allow' },
};

/** 근거 자료 종류: 근거 카드의 머리표와 그리는 방식 */
export const EVIDENCE_TYPES = {
  assumptions: { label: '가정 목록', source: '에이전트 제출', tone: 'accent' },
  manager_search: { label: '운용사 식별', source: 'SEC EDGAR · IAPD 검색', tone: 'info' },
  quarter_list: { label: '13F 제출 이력', source: 'SEC EDGAR', tone: 'info' },
  filing: { label: '13F 공시 원문', source: 'SEC EDGAR', tone: 'info' },
  compare: { label: '분기 비교', source: '코드 계산', tone: 'neutral' },
  checks: { label: '가정 수치 점검', source: '코드 계산', tone: 'neutral' },
  trend: { label: '분기 추이', source: '코드 계산', tone: 'neutral' },
  position: { label: '종목 상세', source: '코드 계산', tone: 'neutral' },
  adviser: { label: '투자자문사 등록 정보', source: 'SEC IAPD', tone: 'info' },
  other: { label: '근거 자료', source: '', tone: 'neutral' },
};

/** 도구 이름 → 조사 과정에서 보여 줄 말 */
export const TOOLS = {
  search_manager: { label: '운용사 찾기', verb: '운용사를 찾는 중' },
  list_quarters: { label: '13F 제출 이력 확인', verb: '13F 제출 이력을 확인하는 중' },
  compare_quarters: { label: '두 분기 비교', verb: '두 분기를 비교하는 중' },
  position_detail: { label: '종목 상세 조회', verb: '종목을 자세히 보는 중' },
  trend: { label: '여러 분기 추이 조회', verb: '여러 분기 추이를 보는 중' },
  adviser_profile: { label: '등록·징계 정보 조회', verb: '등록 정보를 확인하는 중' },
  evaluate_assumptions: { label: '가정 수치 점검', verb: '가정을 수치로 점검하는 중' },
  screen_signals: { label: '후보 신호 선별', verb: '후보 신호를 고르는 중' },
  submit_assumptions: { label: '가정 제출', verb: '가정을 제출하는 중', submit: true },
  submit_assessment: { label: '신호 판정 제출', verb: '판정을 제출하는 중', submit: true },
  submit_verdicts: { label: '반대 측 판정 제출', verb: '반대 측 판정을 제출하는 중', submit: true },
  submit_brief: { label: '브리프 제출', verb: '브리프를 제출하는 중', submit: true },
};

/** 후보 신호의 종류(서버 analytics.screen_flags 와 tools 의 코드와 같다).
 *  13F는 운용사 전체 자료이므로 가이드라인 '위반'이라고 쓰지 않는다. IAPD 징계·분쟁 공시는 해당 여부만 안다. */
export const SIGNAL_CODES = {
  MANDATE_BREACH: '가이드라인 한도 수준(운용사 전체 기준)',
  ASSUMPTION_CHECK_FAIL: '가정 기준 이탈',
  AUM_DROP: '보유액 급감',
  AUM_SURGE: '보유액 급증',
  CONCENTRATION_UP: '상위 종목 집중도 상승',
  SINGLE_NAME_HEAVY: '단일 종목 비중 높음',
  TURNOVER_HIGH: '높은 회전율',
  POSITION_COUNT_SHIFT: '보유 종목 수 급변',
  LARGE_NEW_POSITION: '대규모 신규 편입',
  LARGE_EXIT: '대규모 전량 매도',
  OPTIONS_USAGE: '옵션 보유',
  AMENDED_FILING: '정정 공시',
  LATE_FILING: '13F 지연 제출',
  ADV_DISCLOSURES: '징계·분쟁 공시 해당 있음',
  NOT_SEC_REGISTERED: 'SEC 미등록',
  ADV_STALE: '등록 서류 갱신 지연',
};
export const signalKind = code => SIGNAL_CODES[code] || null;

/** 신호 종류가 가리키는 지표(서버 tools.SIGNAL_METRICS 의 첫 지표) */
export const SIGNAL_METRIC = {
  POSITION_COUNT_SHIFT: 'n_equity_positions', CONCENTRATION_UP: 'top10_weight', SINGLE_NAME_HEAVY: 'max_position_weight',
  TURNOVER_HIGH: 'annualized_turnover', AUM_DROP: 'equity_value_change_pct', AUM_SURGE: 'equity_value_change_pct',
  OPTIONS_USAGE: 'option_rows', LATE_FILING: 'filing_lag_days', ADV_DISCLOSURES: 'adv_disclosures', NOT_SEC_REGISTERED: 'sec_registered',
};

export const OPTION_KIND = { call: '콜옵션', put: '풋옵션' };
export const optionKind = v => OPTION_KIND[String(v || '').toLowerCase()] || '옵션';

/** 예전 실행의 글에 남은 내부 필드 이름 → 말(rich.plain 이 쓴다). 지표·조항 이름은 METRICS·MANDATE_RULES 에서 가져온다. */
export const FIELD_WORDS = {
  as_of: '기준 시점', evidence_ids: '근거 번호', evidence_id: '근거 번호', period_old: '앞 분기', period_new: '뒤 분기',
  n_quarters: '분기 수', filings_13f: '13F 공시 건수', option_positions_old: '옵션 목록', option_positions_new: '옵션 목록',
  top_signals: '남은 신호', discarded: '버린 신호', ddq_questions: '추가 질의', assumption_status: '가정 상태',
  assumption_ids: '관련 가정', assumption_id: '가정', signal_id: '신호', redteam_note: '반대 측 메모', why_it_matters: '중요한 이유',
  checks_performed: '점검 항목', investigation_summary: '조사 요약', threshold_high: '기준 상한', threshold: '기준값',
  operator: '비교 방식', metric: '지표', direction: '방향', severity_hint: '주의 수준',
  price_effect_usd: '주가 효과', trade_effect_usd: '매매 효과', price_effect: '주가 효과', trade_effect: '매매 효과',
  split_adjusted: '분할 보정', recommendation: '권고', rationale: '판정 사유', magnitude: '영향 크기', confidence: '확신도',
  notice_filing: '통지 제출(13F-NT)', filing_date: '제출일', equity_value_usd: '주식 보유액', weight_new: '이번 분기 비중', weight_old: '직전 분기 비중',
};

/** 0~1 크기를 말로 */
export const magnitudeWord = v => v == null ? '' : v >= 0.7 ? '큼' : v >= 0.4 ? '중간' : v >= 0.2 ? '작음' : '아주 작음';
export const confidenceWord = v => v == null ? '' : v >= 0.75 ? '높음' : v >= 0.5 ? '보통' : '낮음';
