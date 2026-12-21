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

/** 신호가 선정 논리에 주는 방향. short 는 개수를 나눠 적을 때의 짧은 이름("어긋남 4 · 판단 보류 1"). */
export const DIRECTION = {
  CONTRADICTS: { label: '선정 논리와 어긋남', short: '어긋남', tone: 'bad' },
  SUPPORTS: { label: '선정 논리를 뒷받침', short: '뒷받침', tone: 'good' },
  UNCERTAIN: { label: '판단 보류', short: '판단 보류', tone: 'warn' },
  IRRELEVANT: { label: '선정 논리와 무관', short: '무관', tone: 'neutral' },
};
/** 나눠 적는 순서: 어긋남 → 판단 보류 → 뒷받침 → 무관 */
export const DIRECTION_ORDER = ['CONTRADICTS', 'UNCERTAIN', 'SUPPORTS', 'IRRELEVANT'];

/** 요약 보고서에 남은 신호(반대 측 검증을 거친 신호)를 부르는 이름. 어긋나는 신호만 세는 것이 아니다(뒷받침·판단 보류도 남는다).
 *  화면 타일·요약 보고서 머리·Word·Excel 이 같은 이름을 쓴다(diligent/labels.py REMAINING_SIGNALS). */
export const REMAINING_SIGNALS = '반대 측 검증을 거쳐 남은 신호';

/** 남은 신호의 방향별 개수: [{ key, label, tone, count }] (0인 방향과 방향이 없는 신호는 뺀다). signals 는 direction 을 가진 항목들. */
export function directionSplit(signals) {
  const n = {};
  for (const s of Array.isArray(signals) ? signals : []) if (s && DIRECTION[s.direction]) n[s.direction] = (n[s.direction] || 0) + 1;
  return DIRECTION_ORDER.filter(k => n[k]).map(k => ({ key: k, label: DIRECTION[k].short, tone: DIRECTION[k].tone, count: n[k] }));
}
/** "어긋남 4 · 판단 보류 1" (나눌 방향이 없으면 '') */
export const directionSplitText = signals => directionSplit(signals).map(p => `${p.label} ${p.count}`).join(' · ');

export const REDTEAM = {
  UPHOLD: { label: '반박되지 않음 · 신호 유지', short: '유지', tone: 'bad', blurb: '반대 측이 다른 설명을 찾지 못했습니다.' },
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

/** 에이전트. tone 은 식별색이다(상태색·링크색과 겹치지 않는다): 가정 분해 청록, 조사 짙은 중립색, 반대 측 보라, 코드 검사 회색.
 *  harness 는 에이전트가 아니라 제출물을 검사하는 코드다. 화면에서는 '코드 검사'로 부른다. */
export const AGENTS = {
  decomposer: { label: '가정 분해', role: '선정 논리를 점검 가능한 가정으로 나눕니다', tone: 'agent-decomposer' },
  investigator: { label: '조사', role: '공시를 조사해 신호와 가정을 연결합니다', tone: 'agent-investigator' },
  redteam: { label: '반대 측', role: '판정을 깨는 다른 설명을 찾습니다', tone: 'agent-redteam' },
  harness: { label: '코드 검사', role: '제출물의 구조와 숫자를 코드로 대조합니다', tone: 'agent-harness' },
};
export const AGENT_ORDER = ['decomposer', 'investigator', 'redteam'];
export const agentDef = k => AGENTS[k] || AGENTS.harness;
/** 화면에 쓰는 이름: "조사 에이전트", "코드 검사"(제출물을 검사하는 코드) */
export const agentName = k => (AGENTS[k] && k !== 'harness' ? `${AGENTS[k].label} 에이전트` : '코드 검사');

export const PHASES = {
  decompose: { n: 1, label: '가정 분해', desc: '선정 논리를 점검 가능한 가정으로' },
  investigate: { n: 2, label: '조사·판정', desc: '공시를 조사해 신호를 가정에 연결' },
  redteam: { n: 3, label: '반대 측 검증', desc: '판정을 깨는 다른 설명 찾기' },
  // 반대 측이 추가 조사를 요청한 실행에만 있다(③과 ④ 사이, 조사 에이전트가 한 번 더 조회)
  followup: { icon: 'refresh', optional: true, label: '추가 조사', desc: '반대 측 추가 조사 요청 → 다시 조회 → 판정 갱신' },
  brief: { n: 4, label: '요약 보고서·수치 대조', desc: '반박을 반영하고 숫자를 근거와 대조' },
};

/** 단계별 설명(소개·새 점검 화면): 누가 무엇을 하고, 코드가 무엇을 확인해야 다음 단계가 열리는지 */
export const STAGES = [
  { key: 'decompose', agents: ['decomposer'], line: '담당자가 쓴 선정 논리를 수치로 점검할 수 있는 가정으로 나눕니다.', gate: '지표와 기준을 갖춘 가정만 통과' },
  { key: 'investigate', agents: ['investigator'], line: '공시를 직접 조회해 신호를 찾고, 그 신호가 어느 가정을 건드리는지 판정합니다.', gate: '후보 신호를 모두 판정하고, 실제 근거만 인용' },
  { key: 'redteam', agents: ['redteam'], line: '조사 에이전트의 대화를 보지 않은 상태에서, 판정마다 다른 설명이 가능한지 따집니다.', gate: '판정된 신호를 하나도 빼지 않고 검토' },
  { key: 'brief', agents: ['investigator', 'harness'], line: '반박을 반영해 요약 보고서를 쓰고, 문장 속 숫자를 근거 데이터와 대조합니다.', gate: '근거에 없는 숫자가 있으면 반려' },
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

export const OPERATORS = { '<=': '이하', '>=': '이상', '<': '미만', '>': '초과', '==': '', between: '범위', none: '' };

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
  submit_followup: { label: '추가 조사 결과 제출', verb: '추가 조사 결과를 제출하는 중', submit: true },
  submit_brief: { label: '요약 보고서 제출', verb: '요약 보고서를 제출하는 중', submit: true },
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

/** 운용사 후보의 상태(서버 diligent/search.py). label 은 짧은 표시, line 은 후보 아래 한 줄 설명. 고를 수 있는지는 서버의 selectable. */
export const MANAGER_STATUS = {
  ready: { label: '13F 제출', tone: 'good' },
  stale: { label: '최근 13F 없음', tone: 'warn', line: '최근 13F가 오래되어 지금의 운용과 다를 수 있습니다' },
  unverified: { label: '13F 확인 못 함', tone: 'warn', line: '13F 제출 여부를 지금 확인하지 못했습니다. 점검을 시작하면 다시 확인합니다' },
  pending: { label: '13F 확인 중', tone: 'neutral', line: '13F 제출 여부를 확인하고 있습니다' },
  // 13F 는 미국 상장주식을 1억 달러 이상 운용하는 기관만 낸다. 개인·일반 회사·작은 자문사에는 원래 없는 공시라 '미제출'(빠뜨림)로 읽히지 않게 쓴다
  no_13f: { label: '13F 없음', tone: 'neutral', line: '13F 없음 — 13F 보유내역을 내지 않는 법인이라 공시로 점검할 수 없습니다' },
  notice_only: { label: '13F 통지만 제출', tone: 'neutral', line: '13F 통지만 제출 — 보유내역은 다른 운용사가 보고합니다' },
  no_edgar: { label: '13F 없음', tone: 'neutral', line: '13F 없음 — 13F를 내는 EDGAR 법인을 찾지 못해 공시로 점검할 수 없습니다' },
};
/** 운용사 후보 묶음(서버 diligent/search.py 의 group). 서버가 13F 제출 법인 색인으로 줄 세운 순서 그대로 보여 준다. */
export const MANAGER_GROUP = {
  filer: '13F를 내는 운용사',
  adviser: 'SEC 등록 투자자문사(최근 13F 없음)',
  other: '그 밖의 법인·개인',
};
/** IAPD 등록 구분 */
export const REGISTRATION = { sec: 'SEC 등록 투자자문사', era: '보고 면제 자문사', state: '주 등록 자문사', inactive: '등록 종료' };

export const OPTION_KIND = { call: '콜옵션', put: '풋옵션' };
export const optionKind = v => OPTION_KIND[String(v || '').toLowerCase()] || '옵션';
/** 옵션 포지션을 부르는 말: 종목 이름 뒤에 '콜옵션'·'풋옵션'을 붙인다. 이름에 이미 Call·Put 이 적혀 있으면(계좌 파일의 종목명
 *  "NVIDIA Corp Call 2027-01-15 200") 그 낱말을 우리말로 바꿔 적는다: 같은 말을 두 번 하지 않는다("… Call … 콜옵션"). */
export function optionName(name, putCall) {
  const n = String(name || '').trim();
  const said = /\b(call|put)s?\b(?:\s+options?\b)?/i.exec(n);
  if (said) return n.replace(said[0], OPTION_KIND[said[1].toLowerCase()]).replace(/\s{2,}/g, ' ').trim();
  return n ? `${n} ${optionKind(putCall)}` : optionKind(putCall);
}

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

/* ───────── 판단 흐름에 새로 생긴 값(조사 계획, 참고 자료, 직접 찾은 신호, 추론 오류 점검, 추가 질의 우선순위) ─────────
   기존 표에 항목을 더한다. 예전 실행에는 이 값들이 없고, 화면은 없을 때 그 자리를 비운다. */

Object.assign(TOOLS, {
  form_adv: { label: 'Form ADV 정보 조회', verb: 'Form ADV를 확인하는 중' },
  adv_brochure: { label: '운용 안내서 조회', verb: '운용 안내서(Form ADV 2부)를 읽는 중' },
  fund_flows_search: { label: '공모펀드 찾기', verb: '운용하는 공모펀드를 찾는 중' },
  fund_flows: { label: '펀드 자금 흐름 조회', verb: '펀드 자금 흐름을 확인하는 중' },
  // 운용사 모드의 수익률 도구는 펀드가 아니라 13F 보유 종목으로 추정한 수익률이다(서버 diligent/performance.py)
  performance: { label: '보유 종목 수익률 추정', verb: '보유 종목 기준 수익률을 계산하는 중' },
  performance_trend: { label: '보유 종목 수익률 추이', verb: '보유 종목 기준 수익률 추이를 보는 중' },
  consult_playbook: { label: '참고 자료 확인', verb: '참고 자료를 읽는 중' },
  previous_review: { label: '지난 점검 불러오기', verb: '지난 점검을 불러오는 중' },
  propose_signal: { label: '신호 직접 등록', verb: '찾은 사실을 신호로 등록하는 중' },
  fund_profile: { label: '펀드 개요 조회', verb: '펀드 개요와 투자자문사를 확인하는 중' },
  fund_returns: { label: '펀드 수익률 조회', verb: '펀드의 월간 수익률을 확인하는 중' },
  fund_performance: { label: '성과와 요인 계산', verb: '성과와 그 요인을 계산하는 중' },
});

Object.assign(SIGNAL_CODES, {
  AGENT_PROPOSED: '에이전트가 직접 찾은 신호',
  AMENDMENT_APPLIED: '정정 공시 반영',
  CONFIDENTIAL_OMITTED: '비공개 처리로 빠진 종목',
  TOTALS_MISMATCH: '표지 합계와 보유내역 불일치',
  COMBINATION_REPORT: '13F 결합 보고서',
  OTHER_MANAGERS_INCLUDED: '다른 운용사 포함 보고',
});

/** 반대 측 판정: 버린 신호를 되살림 */
Object.assign(REDTEAM, {
  REINSTATE: { label: '버린 신호 되살림', short: '되살림', tone: 'bad', blurb: '조사 에이전트가 선정 논리와 무관하다고 버린 신호를 반대 측이 되살렸습니다.' },
});
/** 반대 측 점검 항목 ⑧·⑨ */
Object.assign(REDTEAM_CHECKS, { '⑧': '조사 판단에 추론 오류가 있는가', '⑨': '버린 신호가 실제로는 가정을 건드리는가' });

/** 조사 에이전트가 버린 신호에 대한 반대 측 판정(같은 코드값이라도 뜻이 다르다: UPHOLD = 버린 판단이 맞다) */
export const DISCARD_VERDICT = {
  UPHOLD: { label: '버린 판단이 맞음', tone: 'neutral', blurb: '반대 측도 이 신호가 선정 논리와 무관하다고 봤습니다.' },
  REINSTATE: { label: '되살려야 함', tone: 'warn', blurb: '반대 측은 이 신호가 가정을 건드린다고 보고 되살리자고 했습니다.' },
};

/** 반대 측이 짚은 조사 판단의 추론 오류(diligent/skills/red-teaming-13f-signals 의 네 가지). 이름은 에이전트가 글에서 쓰는 말과 같다. */
export const REASONING_FLAGS = {
  NARRATIVE: { label: '이야기 맞추기', help: '여러 신호를 한 줄거리로 엮어 같은 방향으로 판정했거나, 같은 사실을 두 신호로 겹쳐 셌습니다.' },
  OVERCONFIDENCE: { label: '과한 확신', help: '근거가 한 분기 수치나 대용 지표인데 확신과 영향 크기를 높게 매겼습니다.' },
  ANCHORING: { label: '기준점 고정', help: '코드가 붙인 주의 수준, 제안된 기준 수치, 가장 최근 분기 하나에 판정이 끌려갔습니다.' },
  PRO_FORMA: { label: '형식적 처리', help: '근거가 판정 내용과 맞지 않게 붙었거나, 13F의 한계가 수치를 바꿀 수 있는데 영향 크기와 확신에 반영하지 않았습니다.' },
};

/** 추가 질의 우선순위 */
export const DDQ_PRIORITY = {
  must: { label: '필수', tone: 'neutral', long: '꼭 물어야 할 질문' },
  should: { label: '권장', tone: 'neutral', long: '물어 두면 좋은 질문' },
};
export const DDQ_PRIORITY_ORDER = ['must', 'should'];

/** 에이전트가 밝힌 계획의 이름 */
export const PLAN_LABEL = { decomposer: '분해 계획', investigator: '조사 계획', redteam: '검증 계획' };

/* ───────── 가정 점검·근거 자료·숫자 대조에 새로 쓰는 말 ─────────
   지표 이름·단위·뜻은 서버 diligent/analytics.py 의 METRIC_SPECS 를 따른다. 위 METRICS 의 같은 키는 여기 값으로 바뀐다.
   unit 은 format.metricValue 의 표기 방식이다: pct, pct_signed, pp, count, days, days_late, quarters, bool, yes, none.
   help 는 담당자가 읽는 설명이다(서버의 metric_definition 은 에이전트에게 주는 지시가 섞여 있어 화면에는 이것을 먼저 쓴다).
   ref: true 는 참고 수치(가정의 측정 지표로는 쓰지 않는다). */
Object.assign(METRICS, {
  max_position_weight: { label: '단일 발행인 최대 비중', short: '최대 발행인 비중', unit: 'pct',
    help: '13F 주식 보유액 가운데 가장 큰 발행인 한 곳의 비중입니다. 같은 발행인의 주식 종류(종목코드 앞 6자리가 같은 종목)는 합산합니다.' },
  turnover_ttm: { label: '최근 4개 분기 회전율(보유내역 기반 추정)', short: '최근 4개 분기 회전율', unit: 'pct',
    help: '최근 4개 분기의 매수 합계와 매도 합계 중 작은 쪽을 다섯 분기말 주식 보유액의 평균으로 나눈 값입니다. 분기말 보유내역으로 추정하므로 분기 중에 사고판 거래는 빠집니다.' },
  equity_value_change_pct: { label: '주식 보유액 변화율', short: '보유액 변화율', unit: 'pct_signed', help: '13F 주식 보유액의 분기 변화율입니다(주가 효과 + 매매 효과).' },
  holding_age_quarters: { label: '평균 보유 기간(보유액 가중)', short: '평균 보유 기간', unit: 'quarters',
    help: '지금 보유한 발행인마다 연속해서 보유한 분기 수를 보유액으로 가중 평균한 값입니다. 최근 13개 분기말 안에서만 세므로 실제 보유 기간은 더 길 수 있습니다.' },
  held_4q_share: { label: '1년 이상 보유 비중', unit: 'pct', help: '지금 13F 주식 보유액 가운데 4개 분기 전 분기말부터 빠짐없이 보유해 온 발행인의 비중입니다.' },
  held_8q_share: { label: '2년 이상 보유 비중', unit: 'pct', help: '지금 13F 주식 보유액 가운데 8개 분기 전 분기말부터 빠짐없이 보유해 온 발행인의 비중입니다.' },
  filing_days_late: { label: '13F 제출 지연일', short: '제출 지연일', unit: 'days_late',
    help: '13F 원본 제출일과 제출 기한(분기말 후 45일, 그날이 주말·미국 연방 공휴일이면 다음 영업일)의 차이입니다. 0일 이하이면 기한 안에 낸 것입니다.' },
  raum_change_pct: { label: '규제 기준 운용자산 1년 변화율', short: '운용자산 1년 변화율', unit: 'pct_signed',
    help: 'Form ADV(Item 5.F)의 규제 기준 운용자산을 1년 전 시점에 공개돼 있던 값과 비교한 변화율입니다. 운용사 전체 기준이고 보통 1년에 한 번 갱신됩니다.' },
  coverage_13f_ratio: { label: '13F 포착 비율', unit: 'pct',
    help: '13F 주식 보유액을 Form ADV의 규제 기준 운용자산으로 나눈 값입니다. 13F가 운용사 전체 자산의 얼마를 보여 주는지 나타냅니다. 두 값의 기준일이 달라 100%를 넘을 수도 있습니다.' },
  adv_sma_borrowings: { label: '별도 계좌 차입 거래', short: '별도 계좌 차입', unit: 'bool',
    help: 'Form ADV(Item 5.K.(2))에서 별도 운용 계좌(펀드가 아닌 일임 계좌) 고객을 위해 차입 거래를 한다고 보고했는지입니다. 펀드 안의 차입은 이 답변에 들어가지 않습니다.' },
  adv_sma_derivatives: { label: '별도 계좌 파생상품 거래', short: '별도 계좌 파생상품', unit: 'bool',
    help: 'Form ADV(Item 5.K.(3))에서 별도 운용 계좌 고객을 위해 파생상품 거래를 한다고 보고했는지입니다. 펀드 안의 파생상품은 이 답변에 들어가지 않습니다.' },
  // 보유 종목 기준 성과(서버 diligent/performance.py), 등록 펀드 자금 흐름(nport.py), 브로셔 핵심 인력(brochure.py)
  holdings_return_q: { label: '보유 종목 기준 분기 수익률(추정)', short: '분기 수익률(추정)', unit: 'pct_signed',
    help: '직전 분기와 이번 분기 13F에 모두 있는 주식의 한 분기 가격 수익률입니다(가격 = 13F 금액 ÷ 주식 수, 분할 보정, 직전 분기 보유액으로 가중). 전량 매도·신규 편입 종목, 분기 중 매매, 배당, 보수, 현금은 반영되지 않는 추정치이며 위탁 계좌의 실제 수익률이 아닙니다.' },
  excess_return_q: { label: '벤치마크 대비 차이', unit: 'pct_signed',
    help: '보유 종목 기준 분기 수익률(추정)에서 벤치마크 지수 ETF의 분기 총수익률(보수 차감 후, 분배금 재투자)을 뺀 값입니다. 배당을 뺀 가격 수익률을 총수익률과 견주므로 배당만큼 운용사 쪽이 낮게 나옵니다.' },
  sector_drift_q: { label: '업종 비중 변화', unit: 'pct',
    help: '한 분기 동안 13F 주식 보유액의 업종 구성이 바뀐 정도입니다(½ × 업종별 비중 변화의 절댓값 합, 0이면 그대로). 주가 변동과 매매가 함께 반영됩니다.' },
  fund_net_flow_ratio: { label: '등록 펀드 순유출입 비율', short: '펀드 순유출입', unit: 'pct_signed',
    help: '운용사가 운용하는 등록 펀드(뮤추얼 펀드·ETF) 한 개의 분기 순유출입(판매 + 분배금 재투자 − 환매)을 직전 분기말 순자산으로 나눈 값입니다(Form N-PORT). 그 펀드 한 개만의 값이며 일임 계좌·다른 펀드의 자금 흐름은 들어 있지 않습니다.' },
  key_person_departures: { label: '핵심 인력 이탈(1년 전 브로셔 대비)', short: '핵심 인력 이탈', unit: 'count', suffix: '건',
    help: 'Form ADV 2부 B(핵심 인력 설명서)에 1년 전에는 실렸지만 지금 판에는 없는 인물 수입니다. 퇴사가 아니라 역할 변경일 수 있어 운용사 확인이 필요합니다.' },
  // 등록 펀드 점검(펀드 모드, 서버 diligent/fund_review.py): N-PORT 보유내역과 수익률로 잰다
  fund_equity_share: { label: '주식 비중(순자산 대비)', short: '주식 비중', unit: 'pct',
    help: 'N-PORT 보고 기준일의 보통주·우선주 평가액을 순자산으로 나눈 값입니다. 다른 ETF·펀드와 현금성 자산은 넣지 않습니다.' },
  fund_cash_share: { label: '현금성 자산 비중(순자산 대비)', short: '현금성 자산 비중', unit: 'pct',
    help: 'N-PORT 보고 기준일의 단기 운용 수단(머니마켓펀드 등)과 환매조건부채권 평가액을 순자산으로 나눈 값입니다. 보유 종목 목록에 없는 예금 현금은 빠집니다.' },
  fund_derivative_positions: { label: '파생상품 포지션 수', short: '파생상품 포지션', unit: 'count', suffix: '건',
    help: 'N-PORT 보유 종목 가운데 파생상품(옵션·선물·스와프·선도, 매도 포지션 포함) 행 수입니다.' },
  fund_level3_share: { label: '공정가치 3단계 자산 비중', short: '3단계 자산 비중', unit: 'pct',
    help: '관찰할 수 없는 입력으로 평가한 자산(비상장 주식 등)의 평가액을 순자산으로 나눈 값입니다. 유동성 분류는 아닙니다.' },
  fund_excess_return_12m: { label: '최근 12개월 벤치마크 대비 차이', short: '12개월 벤치마크 대비', unit: 'pct_signed',
    help: '펀드 클래스의 최근 12개월 누적 총수익률에서 벤치마크 지수 ETF의 같은 12개월 누적 총수익률을 뺀 값입니다(둘 다 N-PORT 공시 월간 총수익률, 보수 차감 후).' },
  quarterly_turnover: { label: '분기 회전율', unit: 'pct', ref: true,
    help: '참고 수치: 한 분기의 매수·매도 중 작은 쪽을 두 분기말 주식 보유액의 평균으로 나눈 값입니다(연환산하지 않은 한 분기 수치).' },
  annualized_turnover: { label: '분기 회전율(연환산)', unit: 'pct', ref: true,
    help: '참고 수치: 한 분기 회전율 × 4입니다. 연간 회전율이 아니며, 연간 기준은 최근 4개 분기 회전율로 잽니다.' },
  filing_lag_days: { label: '13F 제출 소요일', unit: 'days', ref: true,
    help: '참고 수치: 분기말부터 13F 원본 제출일까지의 날짜 수입니다. 늦었는지는 제출 지연일(기한 대비)로 판단합니다.' },
});

Object.assign(EVIDENCE_TYPES, {
  adv: { label: 'Form ADV 등록 사항', source: 'SEC IAPD · Form ADV', tone: 'info' },
  brochure: { label: '운용사 브로셔(Form ADV 2부)', source: 'SEC IAPD · 브로셔', tone: 'info' },
  fund_search: { label: '등록 펀드 검색', source: 'SEC 투자회사 목록', tone: 'info' },
  nport: { label: '등록 펀드 자금 흐름', source: 'SEC EDGAR · N-PORT', tone: 'info' },
  performance: { label: '보유 종목 기준 수익률', source: '코드 계산', tone: 'neutral' },
  performance_trend: { label: '수익률 추이', source: '코드 계산', tone: 'neutral' },
  fund_profile: { label: '펀드 개요', source: 'SEC EDGAR · N-CEN · 투자설명서', tone: 'info' },
  fund_returns: { label: '펀드 수익률', source: 'SEC EDGAR · N-PORT', tone: 'info' },
  fund_performance: { label: '성과와 요인', source: 'SEC EDGAR · N-PORT · 코드 계산', tone: 'neutral' },
  composition: { label: '구성 변화와 기여 종목', source: 'SEC EDGAR · N-PORT · 코드 계산', tone: 'neutral' },
});
/** 펀드 모드에서 같은 종류를 N-PORT 자료로 채운 근거의 이름(13F 가 아니다) */
export const NPORT_TYPE_LABELS = {
  filing: { label: 'N-PORT 보유내역', source: 'SEC EDGAR · N-PORT' },
  quarter_list: { label: 'N-PORT 공시 이력', source: 'SEC EDGAR · N-PORT' },
};

/** 펀드 모드의 후보 신호(서버 diligent/fund_review.py 의 FUND_* 코드). 제목은 서버가 사실 값으로 만든 한국어 문장을 쓴다. */
Object.assign(SIGNAL_CODES, {
  FUND_LATE_FILING: 'N-PORT 지연 제출',
  FUND_ASSET_MIX_SHIFT: '자산 구성 변화',
  FUND_CASH_HIGH: '현금성 자산 비중 높음',
  FUND_DERIVATIVES: '파생상품 포지션',
  FUND_LEVEL3: '공정가치 3단계 자산 비중',
  FUND_NET_OUTFLOW: '자금 순유출',
  FUND_NET_INFLOW: '자금 순유입',
  FUND_UNDERPERFORMANCE: '벤치마크 대비 낮은 수익률',
});
Object.assign(SIGNAL_METRIC, {
  FUND_NET_OUTFLOW: 'fund_net_flow_ratio', FUND_NET_INFLOW: 'fund_net_flow_ratio', FUND_ASSET_MIX_SHIFT: 'fund_equity_share',
  FUND_CASH_HIGH: 'fund_cash_share', FUND_DERIVATIVES: 'fund_derivative_positions', FUND_LEVEL3: 'fund_level3_share',
  FUND_UNDERPERFORMANCE: 'fund_excess_return_12m',
});

/* ───────── 펀드 모드(등록 펀드·ETF 한 개, N-PORT 기준)에서 바꿔 읽는 말 ─────────
   운용사 모드와 같은 도구·근거·점검 항목·신호 이름 가운데 13F·운용사 전체를 가리키는 것만 바꾼다(diligent/labels.py 와 같은 값).
   펀드 실행인지는 실행 결과의 input.mode 로 안다(model.js 의 m.mode). */
export const FUND_WORDING = {
  TOOLS: { list_quarters: { label: 'N-PORT 공시 이력 확인', verb: 'N-PORT 공개 공시 이력을 확인하는 중' } },
  EVIDENCE_TYPES: {
    quarter_list: { label: 'N-PORT 공시 이력', source: 'SEC EDGAR · N-PORT', tone: 'info' },
    filing: { label: 'N-PORT 보유내역', source: 'SEC EDGAR · N-PORT', tone: 'info' },
  },
  REDTEAM_CHECKS: { '④': 'N-PORT의 한계 때문인가' },
  SIGNAL_CODES: { MANDATE_BREACH: '가이드라인 한도 수준(펀드 기준)', LATE_FILING: 'N-PORT 지연 제출' },
};
/* ───────── 위탁 계좌 보유내역 파일로 한 점검(올린 파일, 서버 diligent/custody.py)에서 바꿔 읽는 말 ─────────
   보유내역 수치가 13F(운용사 전체)가 아니라 올린 파일의 계좌 한 개 값이다. 13F·운용사 전체·SEC 공시를 가리키는 이름만 바꾼다.
   계좌 파일 점검인지는 실행 결과의 source.kind 로 안다(model.js 의 m.mode === 'account'). */
export const ACCOUNT_SOURCE = '위탁 계좌 자료(올린 파일)';
export const ACCOUNT_SCOPE = '위탁 계좌 파일 기준';
export const ACCOUNT_WORDING = {
  TOOLS: {
    search_manager: { label: '점검 대상 확인', verb: '점검 대상을 확인하는 중' },
    list_quarters: { label: '계좌 보유내역 기준일 확인', verb: '올린 파일의 기준일을 확인하는 중' },
    compare_quarters: { label: '두 기준일 비교', verb: '두 기준일의 계좌 보유내역을 비교하는 중' },
    trend: { label: '여러 기준일 추이 조회', verb: '여러 기준일 추이를 보는 중' },
  },
  EVIDENCE_TYPES: {
    manager_search: { label: '점검 대상 확인', source: ACCOUNT_SOURCE, tone: 'info' },
    quarter_list: { label: '계좌 보유내역 기준일', source: ACCOUNT_SOURCE, tone: 'info' },
    filing: { label: '계좌 보유내역', source: ACCOUNT_SOURCE, tone: 'info' },
    compare: { label: '분기 비교', source: '올린 파일 · 코드 계산', tone: 'neutral' },
    trend: { label: '분기 추이', source: '올린 파일 · 코드 계산', tone: 'neutral' },
    position: { label: '종목 상세', source: '올린 파일 · 코드 계산', tone: 'neutral' },
  },
  REDTEAM_CHECKS: { '③': '파일의 행을 잘못 읽었는가', '④': '계좌 파일의 한계 때문인가' },
  SIGNAL_CODES: { MANDATE_BREACH: `가이드라인 조항 저촉(${ACCOUNT_SCOPE})` },
};
/** 지표 설명(METRICS 의 help)과 안내 문장의 13F·운용사 전체 표현 → 계좌 파일 표현(서버 custody_review.account_text 와 같은 뜻) */
const ACCOUNT_TEXT = [
  [/지금 13F 주식 보유액/g, '지금 계좌 주식 보유액'], [/13F 주식 보유액/g, '계좌 주식 보유액'],
  [/13F에 보고된/g, '계좌 파일에 있는'], [/운용사 전체 기준, 13\(f\) 증권만/g, `${ACCOUNT_SCOPE}(이 계좌 한 개의 주식·옵션 행)`],
  [/옵션 비중\(기초자산 기준\)/g, '옵션 비중(평가액 기준)'],
];
export const accountText = text => (typeof text === 'string' ? ACCOUNT_TEXT.reduce((t, [re, to]) => t.replace(re, to), text) : text);
/** 실행 방식에 맞는 글: 계좌 파일 점검이면 13F·운용사 전체 표현을 계좌 파일 표현으로 바꾼다. */
export const scoped = (text, mode) => (mode === 'account' ? accountText(text) : text);

const WORDING_TABLES = { TOOLS, EVIDENCE_TYPES, REDTEAM_CHECKS, SIGNAL_CODES };
const MODE_WORDING = { fund: FUND_WORDING, account: ACCOUNT_WORDING };
/** 실행 방식에 맞는 이름: mode 가 'fund' 이면 FUND_WORDING, 'account'(올린 계좌 파일)이면 ACCOUNT_WORDING 을 먼저 본다. 없으면 undefined. */
export const wording = (table, key, mode) =>
  (MODE_WORDING[mode]?.[table]?.[key] !== undefined ? MODE_WORDING[mode][table][key] : WORDING_TABLES[table]?.[key]);
export const toolDef = (name, mode) => wording('TOOLS', name, mode);
export const evidenceTypeDef = (type, mode) => wording('EVIDENCE_TYPES', type, mode);
export const redteamCheck = (code, mode) => wording('REDTEAM_CHECKS', code, mode);
export const signalKindOf = (code, mode) => wording('SIGNAL_CODES', code, mode) || null;

/** 신호 종류의 중립 이름: 신호가 선정 논리를 뒷받침하거나 수치가 기준을 충족했을 때 쓴다. "단일 종목 비중 높음"이 "기준 이내 · 기준 충족"
 *  카드 위에 붙지 않게. 여기 없는 종류는 이름이 이미 중립이다(diligent/labels.py SIGNAL_CATEGORY 와 같은 값). */
export const SIGNAL_CATEGORY = {
  ASSUMPTION_CHECK_FAIL: '가정 수치 점검', AUM_DROP: '보유액 변화', AUM_SURGE: '보유액 변화', CONCENTRATION_UP: '상위 종목 집중도',
  SINGLE_NAME_HEAVY: '단일 종목 비중', TURNOVER_HIGH: '회전율', POSITION_COUNT_SHIFT: '보유 종목 수 변화', LARGE_NEW_POSITION: '신규 편입',
  LARGE_EXIT: '전량 매도', LATE_FILING: '13F 제출 시기', ADV_DISCLOSURES: '징계·분쟁 공시', NOT_SEC_REGISTERED: 'SEC 등록 여부',
  ADV_STALE: '등록 서류 갱신', FUND_LATE_FILING: 'N-PORT 제출 시기', FUND_ASSET_MIX_SHIFT: '자산 구성', FUND_CASH_HIGH: '현금성 자산 비중',
  FUND_NET_OUTFLOW: '자금 흐름', FUND_NET_INFLOW: '자금 흐름', FUND_UNDERPERFORMANCE: '벤치마크 대비 수익률',
};
const SIGNAL_CATEGORY_FUND = { LATE_FILING: 'N-PORT 제출 시기' };
/** 신호 종류 이름. neutral 이면(뒷받침하는 신호, 기준을 충족한 수치) 문제를 단정하지 않는 이름을 쓴다. */
export const signalKindLabel = (code, mode, neutral = false) =>
  (neutral && ((mode === 'fund' && SIGNAL_CATEGORY_FUND[code]) || SIGNAL_CATEGORY[code])) || signalKindOf(code, mode);

/** 가정을 깨는 관측을 무엇으로 확인하는지(가정의 falsifiable_by) */
export const FALSIFIABLE_BY = {
  public_data: { label: '공시로 판정', long: '공개 공시만으로 이 관측이 나타났는지 확인할 수 있습니다.', icon: 'database' },
  manager_answer: { label: '운용사 답변으로 판정', long: '공개 공시에는 없는 사실이라 운용사의 답변을 받아야 확인할 수 있습니다.', icon: 'user' },
};
/** 계좌 파일 점검에서 같은 항목을 읽는 말(판정에 쓰는 자료가 올린 파일이다) */
const FALSIFIABLE_BY_ACCOUNT = {
  public_data: { label: '점검 자료로 판정', long: '올린 계좌 보유내역 파일(운용사를 골랐으면 SEC 등록 자료 포함)만으로 이 관측이 나타났는지 확인할 수 있습니다.', icon: 'database' },
  manager_answer: { label: '운용사 답변으로 판정', long: '이번 점검의 자료에는 없는 사실이라 운용사의 답변을 받아야 확인할 수 있습니다.', icon: 'user' },
};
/** 단계 설명. 계좌 파일 점검의 조사 단계는 공시가 아니라 올린 계좌 보유내역을 조사한다. */
export const ACCOUNT_INVESTIGATE = '올린 계좌 보유내역을 조사해 신호를 가정에 연결';
export const phaseText = (name, desc, mode) => (mode === 'account' && name === 'investigate' && desc === PHASES.investigate.desc ? ACCOUNT_INVESTIGATE : desc);
/** 수치 점검 결과의 이름. 계좌 파일 점검에서 잴 수 없는 까닭은 공시가 아니라 이번 점검의 자료(올린 파일과 고른 운용사의 등록 자료)다. */
export const checkStatus = (key, mode) => (mode === 'account' && key === 'NOT_MEASURABLE'
  ? { ...CHECK_STATUS.NOT_MEASURABLE, label: '이번 자료로 측정 불가' } : CHECK_STATUS[key]);
export const falsifiableBy = (key, mode) => (mode === 'account' ? FALSIFIABLE_BY_ACCOUNT[key] : FALSIFIABLE_BY[key]);

/** 선정 논리 편향 점검의 편향 이름(서버 tools.BIAS_LABELS 와 같다. 서버가 bias_label 을 주면 그것을 쓴다) */
export const THESIS_BIASES = {
  confirmation: '확증 편향', overconfidence: '과신', representativeness: '대표성 편향', anchoring: '기준점 편향',
  availability: '가용성 편향', status_quo: '현상 유지 편향', illusion_of_control: '통제 착각', framing: '틀 효과',
  hindsight: '사후 확신 편향', endowment: '보유 효과',
};

/** 요약 보고서 숫자 대조(서버 grounding.check_brief_scoped 의 rule): 숫자를 근거와 어떻게 맞췄는지.
 *  rounded 는 화면이 정한다(rule 이 direct 인데 근거 값을 반올림해 적은 경우). */
export const GROUNDING_RULES = {
  direct: '값 그대로', rounded: '반올림', threshold: '가정 기준값', mandate: '위탁 가이드라인 값', importance: '가정 중요도',
  constant: '규정 값', brief_count: '요약 보고서 항목 수', identifier: '식별 번호', difference: '두 값의 차이', change_rate: '변화율 계산',
  share_of: '비중 계산', multiple: '배수 계산', sum: '합계', mean: '평균', rows_total: '분기 수',
  count_rows: '조건에 맞는 분기 수', consecutive_rows: '연속 분기 수', period_span: '두 시점 사이 기간',
};
/** 근거와 맞지 않은 숫자의 사유(서버 unmatched[].reason) */
export const GROUNDING_MISS = {
  no_citation: '이 문장은 근거를 인용하지 않아 대조할 근거가 없습니다.',
  wrong_field: '인용한 근거에 같은 숫자가 있지만, 문장이 말하는 지표·종목의 값이 아닙니다.',
  uncited: '이 문장이 인용하지 않은 근거에만 있는 값입니다.',
  wrong_period: '인용한 근거에 있는 값이지만, 문장이 말하는 분기가 아닌 다른 분기의 값입니다.',
  absent: '근거 자료에서 이 숫자를 찾지 못했습니다.',
};

/** 근거 자료 안의 항목 이름(숫자 대조에서 위치를 말로 적을 때). 지표 이름은 METRICS 에서 먼저 찾는다. */
export const EVIDENCE_FIELDS = {
  value: '측정값', threshold: '기준값', threshold_high: '기준 상한', importance: '중요도',
  equity_value_usd: '주식 보유액', equity_value_start_usd: '시작 시점 주식 보유액', equity_value_end_usd: '끝 시점 주식 보유액',
  change_usd: '변화액', change_pct: '변화율', price_effect_usd: '주가 효과', trade_effect_usd: '매매 효과',
  price_effect_share: '주가 효과의 몫', trade_effect_share: '매매 효과의 몫', net_selling_quarters: '순매도 분기 수', quarters: '분기 수',
  weight: '비중', weight_old: '비중', weight_new: '비중', weight_change_pp: '비중 변화',
  value_old_usd: '보유액', value_new_usd: '보유액', value_usd: '금액', shares: '주식 수', shares_old: '주식 수', shares_new: '주식 수',
  underlying_value_usd: '기초자산 금액', shares_underlying: '기초자산 주식 수',
  rows: '보유내역 행 수', total_reported_value_usd: '보고 금액 합계', other_managers_count: '함께 보고한 다른 운용사 수',
  days_past_deadline: '제출 기한 대비 날짜', excluded_rows: '계산에서 뺀 행 수', rows_parsed: '읽은 행 수', table_entry_total: '표지의 행 수',
  value_parsed_usd: '읽은 금액 합계', table_value_total_usd: '표지의 금액 합계',
  new_positions_count: '신규 편입 종목 수', exited_positions_count: '전량 매도 종목 수', new_positions_total_weight: '신규 편입 종목 비중 합계',
  raum_total_usd: '규제 기준 운용자산', raum_discretionary_usd: '재량 운용자산', raum_non_discretionary_usd: '비재량 운용자산', raum_usd: '규제 기준 운용자산',
  accounts_total: '계좌 수', accounts_discretionary: '재량 계좌 수', employees: '직원 수', employees_investment: '투자 인력 수',
  from_usd: '1년 전 값', to_usd: '최근 값', ratio: '비율', clients: '고객 수',
  buys_usd: '매수 합계', sells_usd: '매도 합계', avg_equity_value_usd: '평균 주식 보유액', sum_of_quarterly_turnover: '분기 회전율의 합',
  quarters_held: '연속 보유 분기 수', quarter_ends: '분기말 수', whole_window_share: '구간 내내 보유한 비중', new_this_quarter_share: '이번 분기 신규 편입 비중',
  filings_13f: '13F 제출 건수', identity_residual_usd: '분해 잔차', matched_usd: '종목코드만 바뀌었을 수 있는 금액',
  value_ex_identifier_changes: '종목코드 변경을 뺀 회전율', quarterly_turnover_ex_identifier_changes: '종목코드 변경을 뺀 분기 회전율',
  // 보유 종목 기준 수익률·등록 펀드·브로셔
  covered_return_pct: '보유 종목 기준 수익률(추정)', covered_weight: '포착 비중', contribution_total_pp: '기여도 합계', contribution_pp: '기여도',
  contribution_sum_pp: '누적 기여도', return_pct: '수익률', excess_return_pct: '벤치마크 대비 차이', benchmark_return_pct: '벤치마크 수익률',
  sector_drift_pct: '업종 비중 변화', sector_drift_window_pct: '구간 업종 비중 변화', cumulative_return_pct: '누적 수익률(추정)',
  cumulative_benchmark_return_pct: '벤치마크 누적 수익률', cumulative_excess_return_pct: '벤치마크 대비 누적 차이', n_quarters: '분기 수',
  n_quarters_with_benchmark: '벤치마크와 견준 분기 수', n_quarters_above_benchmark: '벤치마크를 웃돈 분기 수', covered_weight_min: '가장 낮은 포착 비중',
  covered_weight_avg: '평균 포착 비중', positions_covered: '계산에 넣은 종목 수', n_issuers_covered: '계산에 넣은 발행인 수',
  equity_value_old_usd: '직전 분기 주식 보유액', n_quarters_held: '보유 분기 수', weight_last: '마지막 분기 비중',
  exited_positions: '전량 매도 종목 수', exited_weight: '전량 매도 종목 비중', new_positions: '신규 편입 종목 수', new_weight: '신규 편입 종목 비중',
  net_assets_usd: '순자산', prior_net_assets_usd: '직전 분기말 순자산', sales_usd: '판매액', reinvestment_usd: '분배금 재투자', redemption_usd: '환매액',
  net_flow_usd: '순유출입', net_flow_ex_reinvestment_usd: '재투자를 뺀 순유출입', ratio_base_usd: '비율의 분모 순자산',
  key_person_departures: '1년 전보다 빠진 인물 수', strategy_similarity: '전략 문구 유사도', total_usd: '운용 규모', classes: '클래스 수',
  // 펀드 모드(N-PORT 자산 구성, 수익률)
  equity_share: '주식 비중', registered_fund_share: '다른 펀드·ETF 비중', cash_like_share: '현금성 자산 비중', debt_share: '채권 비중',
  structured_note_share: '구조화 채권 비중', derivative_net_share: '파생상품 순평가 비중', other_share: '그 밖의 자산 비중',
  derivative_positions: '파생상품 포지션 수', negative_value_rows: '평가액이 음수인 행 수', level3_share: '공정가치 3단계 자산 비중',
  restricted_share: '처분 제한 자산 비중', securities_on_loan_rows: '대여 중인 증권 행 수', fund_return: '펀드 수익률', benchmark_return: '벤치마크 수익률',
  difference: '벤치마크 대비 차이', portfolio_turnover_stated: '투자설명서의 포트폴리오 회전율', nport_quarters_available: '공개된 N-PORT 공시 수',
  statement: '문장',
};

/* ───────── Form ADV 의 코드값 ───────── */

/** 고객 유형(Item 5.D 의 a~n) */
export const ADV_CLIENT_TYPES = {
  a: '개인(고액 자산가 제외)', b: '고액 자산가 개인', c: '은행·저축기관', d: '투자회사(등록 펀드)', e: '사업개발회사(BDC)',
  f: '사모·집합 투자기구', g: '연금·이익분배 제도', h: '자선 단체', i: '주·지방 정부(공무원 연금 포함)', j: '다른 투자자문사',
  k: '보험회사', l: '국부펀드·외국 공공기관', m: '법인·그 밖의 사업체', n: '그 밖의 고객',
};
/** 징계·형사·규제 이력 질문(Item 11)의 묶음 */
export const ADV_ITEM11 = {
  '': '아래 사건에 운용사나 감독 대상 인력이 관련되는지(첫 질문)',
  A: '형사: 중범죄 유죄 판결·기소', B: '형사: 투자 관련 경범죄 등 유죄 판결·기소', C: 'SEC·CFTC의 규제 조치',
  D: '다른 연방·주·외국 금융 규제 기관의 조치', E: '자율규제기관·상품거래소의 조치', F: '변호사·회계사·연방 계약자 자격의 취소·정지',
  G: '진행 중인 규제 절차', H: '투자 관련 민사 소송(금지 명령·위반 판단·화해)',
};
/** 소유 지분 구간(Schedule A·B 의 소유 코드) */
export const ADV_OWNERSHIP = {
  NA: '5% 미만', A: '5% 이상 10% 미만', B: '10% 이상 25% 미만', C: '25% 이상 50% 미만', D: '50% 이상 75% 미만', E: '75% 이상',
  F: '지분 외 지배',
};
/** 소유 코드 F 의 뜻(툴팁) */
export const ADV_OWNERSHIP_F_HELP = '지분 비율이 아니라 무한책임사원·수탁자·선임된 관리자 같은 지위로 지배하는 경우입니다.';
/** 소유자 구분 */
export const ADV_ENTITY = { I: '개인', DE: '미국 법인', FE: '미국 외 법인' };
/** Form ADV 제출 유형(영문 원문) → 말. 모르는 유형은 빈 문자열 */
export function advFilingTypeWord(raw) {
  const s = String(raw || '').toLowerCase();
  if (!s) return '';
  const scope = /all sections/.test(s) ? '(전체 항목)' : /selected|some sections/.test(s) ? '(일부 항목)' : '';
  if (/other[\s-]*than[\s-]*annual/.test(s)) return `수시 정정${scope}`;
  if (/annual/.test(s)) return `연차 갱신${scope}`;
  if (/initial/.test(s)) return '최초 등록';
  if (/withdraw/.test(s)) return '등록 철회';
  return '';
}

/* ───────── 13F 공시 품질의 코드값 ───────── */

/** 13F 표지의 보고 유형 */
export const FILING_REPORT_TYPES = {
  '13F HOLDINGS REPORT': '보유내역 보고서', '13F NOTICE': '통지(보유내역은 다른 운용사가 보고)',
  '13F COMBINATION REPORT': '결합 보고서(일부는 다른 운용사가 보고)',
};
/** 정정 공시의 유형 */
export const AMENDMENT_TYPES = { RESTATEMENT: '전체 재작성', 'NEW HOLDINGS': '추가 보유' };
/** 분기 보유내역을 만들 때 각 공시가 맡은 역할 */
export const COMPOSITION_ROLES = { base: '기준', added: '추가 반영', replaced: '대체됨', skipped: '반영 안 함' };

/* ───────── 운용사 현황: 일괄 다시 점검 ───────── */

/** 일괄 다시 점검 대기열의 상태 */
export const BATCH_STATUS = {
  queued: { label: '대기 중', tone: 'neutral' },
  running: { label: '점검 중', tone: 'info' },
  done: { label: '완료', tone: 'good' },
  unchanged: { label: '변경 없음 · 지난 점검 유지', tone: 'neutral' },   // 최근 점검 뒤 공시가 바뀌지 않아 새로 돌리지 않았다
  failed: { label: '실패', tone: 'bad' },
  cancelled: { label: '취소됨', tone: 'neutral' },
  interrupted: { label: '중단됨', tone: 'warn' },
};
