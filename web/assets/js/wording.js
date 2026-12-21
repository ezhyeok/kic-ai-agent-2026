// 검증기·도구·실행기가 남긴 문구(에이전트에게 보낸 재요청, 오류 문구, 실행 실패 사유)를 담당자가 읽는 문장으로 바꾼다.
// 예전 실행의 문구(내부 이름이 섞임)와 새 문구를 모두 알아본다. 조사 과정 화면과 실행 화면 머리가 같이 쓴다.
import { plain } from './rich.js';
import { quarter } from './format.js';

/** 시연용 가상 선정 논리(examples/akre_thesis_hypothetical.txt 와 같은 글). 실제 선정 사유가 아니다.
 *  새 점검 화면의 예시와, 소개 화면이 '시연용 가상 논리' 표시를 붙일지 판단하는 데 쓴다. */
export const DEMO_THESIS = `Akre Capital Management는 미국 퀄리티 성장주 집중형 위탁운용사로 선정되었다. 선정 사유는 다음과 같다.
(1) 15~25개 종목에 집중하는 확신형 포트폴리오
(2) 연 회전율 20% 이하의 장기 보유("복리 기계" 기업을 오래 보유)
(3) 운용 규모가 안정적이어서 자금 유출에 따른 강제 매도 위험이 낮음
(4) 옵션·레버리지를 쓰지 않는 단순한 롱온리 운용
(5) 규제·법률 이슈가 없는 깨끗한 이력
(6) 창업자 시절부터 이어진 운용 철학과 핵심 운용역의 연속성`;

/** 실행 화면에 붙이는 표시와 한 줄 안내 */
export const DEMO_THESIS_PILL = '시연용 가상 선정 논리';
export const DEMO_THESIS_NOTE = '이 점검의 선정 논리와 기준값은 공개 자료로 만든 시연용 가상 문서입니다. 실제 위탁 관계나 KIC의 평가가 아닙니다.';
export const DEMO_ACCOUNT_NOTE = '이 점검의 계좌와 선정 논리, 기준값은 시연용으로 만든 가상 자료입니다. 실제 위탁 관계나 KIC의 평가가 아닙니다.';

/** 이 점검의 선정 논리가 시연용 가상 글인지. 소개 화면(시연용으로 지정된 실행이거나 예시 글 그대로)과 계좌 파일 예시(시연용 예시 파일)가
 *  쓰는 기준에, 시연용 점검에서 확정한 가정을 그대로 가져온 점검을 더한다(같은 가상 문서의 기준값이다).
 *  투자설명서 원문을 약속으로 쓴 펀드 점검(실제 공시 문서)과 가상 데이터 점검(따로 표시한다)은 아니다. m: 화면 모델, runs: 실행 목록 */
export function demoThesis(m, runs) {
  if (!m || m.synthetic || m.thesisSource?.kind === 'prospectus') return false;
  if (m.mode === 'account') return Boolean(m.account?.sample);
  if (String(m.thesis || '').trim() === DEMO_THESIS) return true;
  const row = id => (Array.isArray(runs) ? runs.find(r => r?.run_id === id) : null);
  if (row(m.id)?.demo) return true;
  const from = m.assumptionsSource?.kind === 'confirmed' ? m.assumptionsSource.fromRun : null;
  return Boolean(from && row(from)?.demo);
}

// 코드 검사가 에이전트에게 보낸 재요청(명령문)을 담당자가 읽는 설명으로
const NUDGES = [
  [/submit_brief|브리프|요약 보고서/, '최종 요약 보고서를 제출하지 않은 채 차례를 마쳐, 제출을 다시 요청했습니다.'],
  [/submit_verdicts|검증 결과/, '반대 측 판정을 제출하지 않은 채 차례를 마쳐, 제출을 다시 요청했습니다.'],
  [/submit_assumptions|가정 목록/, '가정 목록을 제출하지 않은 채 차례를 마쳐, 제출을 다시 요청했습니다.'],
  [/submit_assessment|판정/, '후보 신호의 판정을 제출하지 않은 채 차례를 마쳐, 모든 신호를 판정해 제출하도록 다시 요청했습니다.'],
];
export function nudgeText(text) {
  const hit = NUDGES.find(([re]) => re.test(String(text || '')));
  return hit ? hit[1] : plain(text);
}

const ids = v => String(v).replace(/'/g, '');

/* ───────── 스키마 검사에서 걸린 제출(필수 항목 빠짐 등): 내부 필드 이름 대신 말로 ─────────
   서버 문구(diligent/mcp_bridge.rejection_text, llm.schema_rejection): "입력 형식 오류로 접수되지 않았습니다: 필수 항목이
   빠졌습니다(falsifier, assumptions[1])" → "필수 항목이 빠졌습니다: 2번째 가정의 반증 조건." */
const SCHEMA_WORDS = {
  assumptions: '가정', thesis_bias_flags: '편향 표시', judgments: '판정', verdicts: '반대 측 판정', followups: '추가 조사 결과',
  top_signals: '핵심 신호', discarded: '버린 신호', ddq_questions: '추가 질의', assumption_status: '가정 상태',
  changes_since_last: '지난 점검 대비 변화', overall: '종합 결론', performance: '성과 해석', facts: '사실',
  id: '번호', label: '짧은 이름', statement: '가정 문장', metric: '지표', operator: '비교 방식', threshold: '기준값',
  threshold_high: '기준 상한', importance: '중요도', evidence_needed: '확인할 자료', falsifier: '반증 조건',
  falsifiable_by: '반증 관찰의 출처', bias: '편향', quote: '인용', why: '이유', question: '질문', signal_id: '신호 번호',
  assumption_ids: '관련 가정', assumption_id: '가정 번호', evidence_ids: '근거 번호', magnitude: '영향 크기', confidence: '확신도',
  rationale: '판정 사유', verdict: '판정', checks_performed: '점검 항목', reasoning_flags: '추론 오류 표시', argument: '논거',
  request: '추가 조사 요청', outcome: '결과 구분', finding: '조사 결과', manager_question: '운용사 질문', headline: '제목',
  why_it_matters: '중요한 이유', direction: '방향', redteam: '반대 측 판정', redteam_note: '반대 측 메모',
  review_question: '담당자 검토 질문', review_evidence_id: '검토 질문의 근거', reason: '사유', priority: '우선순위',
  catch_all: '마무리 질문 표시', summary: '요약', recommendation: '권고', status: '상태', note: '설명', previous: '지난 상태',
  current: '이번 상태', previous_assumption_id: '지난 가정 번호', title: '제목', drivers: '성과 요인', promise_link: '약속과의 연결',
  investigation_summary: '조사 요약',
};
/** 'assumptions[1].falsifier' → '2번째 가정의 반증 조건'. 모르는 이름이 섞이면 '' (위치를 말하지 않는다) */
function schemaPath(path) {
  const words = String(path || '').split('.').filter(Boolean).map(p => {
    const m = /^(\w+)\[(\d+)\]$/.exec(p);
    return m ? (SCHEMA_WORDS[m[1]] ? `${Number(m[2]) + 1}번째 ${SCHEMA_WORDS[m[1]]}` : null) : SCHEMA_WORDS[p] || null;
  });
  return words.length && words.every(Boolean) ? words.join('의 ') : '';
}
function schemaText(s) {
  let m;
  if ((m = /필수 항목이 빠졌습니다\((\w+)(?:,\s*([\w.[\]]+))?\)/.exec(s))) {
    const where = [m[2] && schemaPath(m[2]), SCHEMA_WORDS[m[1]]].filter(Boolean).join('의 ');
    return `필수 항목이 빠졌습니다${where ? `: ${where}` : ''}.`;
  }
  if (/정해진 양식에 없는 항목/.test(s)) return '정해진 양식에 없는 항목이 들어 있었습니다.';
  if ((m = /맞지 않습니다\(([\w.[\]]+):/.exec(s)) && schemaPath(m[1])) return `값이 정해진 형식과 맞지 않았습니다: ${schemaPath(m[1])}.`;
  return '입력이 정해진 양식과 맞지 않았습니다.';
}

const ERROR_RULES = [
  [/이 세션에서 쓸 수 없는 도구입니다[\s\S]*$/, () => '이 단계에서 쓸 수 없는 도구를 불렀습니다.'],
  [/\s*:?\s*https?:\/\/\S+/g, () => ''],                                   // 주소(URL)는 담당자에게 뜻이 없다
  [/옵션 포지션은 compare_quarters 결과의 option_positions_old\/new를 보세요\.?/, () => '옵션 포지션은 「두 분기 비교」 결과에 따로 나옵니다.'],
  [/(\d{4}-\d{2}-\d{2}) 분기 13F(?:-HR| 보유내역 공시)[이가] 없습니다\(.*?\)\.\s*(?:list_quarters로|13F 제출 이력에서 분기를) 확인하세요\.?/,
    (_, p) => `${quarter(p)} 13F 공시가 없습니다(기준 시점까지 접수된 공시 기준).`],
  [/period_old는 period_new보다 이전 분기여야 합니다\.?/, () => '비교할 두 분기의 순서가 바뀌었습니다. 앞 분기가 뒤 분기보다 이전이어야 합니다.'],
  [/존재하지 않는 근거 ID \[(.*?)\]\.(?:\s*도구 결과.*?인용하세요\.?)?/,
    (_, v) => `조회한 적 없는 근거 번호(${ids(v)})를 인용했습니다. 조회 결과로 받은 근거만 인용할 수 있습니다.`],
  [/알 수 없는 (?:측정 지표\(metric\)|metric) '.*?'\.\s*허용:.*$/s, () => '정해진 지표 목록에 없는 지표를 썼습니다.'],
  [/(?:비교 방식\(operator\)은|operator는) .*? 중 하나\.?$/s, () => '비교 방식(이상·이하·같음·범위)이 올바르지 않습니다.'],
  [/측정 지표에는 (?:기준 수치\(threshold\)|threshold)가 필요합니다.*$/s, () => '수치로 점검하는 가정에는 기준값이 필요합니다.'],
  [/판정하지 않은 신호가 있습니다: \[(.*?)\]\..*$/s, (_, v) => `판정하지 않은 신호가 있습니다(${ids(v)}). 모든 후보 신호를 판정해야 합니다.`],
  [/검증하지 않은 신호: \[(.*?)\]/, (_, v) => `검토하지 않은 신호가 있습니다(${ids(v)}).`],
  [/존재하지 않는 (신호|가정) \[?'?([A-Z]\d+(?:', '[A-Z]\d+)*)'?\]?/, (_, kind, v) => `목록에 없는 ${kind}(${ids(v)})${kind === '신호' ? '를' : '을'} 가리켰습니다.`],
  [/Additional properties are not allowed\s*\(.*?\)\.?/, () => '정해진 양식에 없는 항목이 들어 있습니다.'],
  [/'[\w.]+' is a required property\.?/, () => '필수 항목이 빠졌습니다.'],
  [/\s?\((?:[A-Za-z_.]+|E#|S#)\)/g, () => ''],                       // 한국어 뒤에 붙은 내부 이름: 짧은 이름(label) → 짧은 이름
  [/'none'/g, () => "'없음'"],
  [/근거 ID/g, () => '근거 번호'],
];
// 검증기가 에이전트에게 한 말(명령문)을 담당자가 읽는 규칙 설명으로: "4문장 이내로 줄이세요" → "4문장 이내로 줄여야 합니다"
const ORDERS = [[/하세요/g, '해야 합니다'], [/쓰세요/g, '써야 합니다'], [/줄이세요/g, '줄여야 합니다'], [/적으세요/g, '적어야 합니다'], [/두세요/g, '둬야 합니다'],
  [/보세요/g, '봐야 합니다'], [/고치세요/g, '고쳐야 합니다'], [/빼세요/g, '빼야 합니다'], [/넣으세요/g, '넣어야 합니다'], [/바꾸세요/g, '바꿔야 합니다'], [/마세요/g, '말아야 합니다']];
const ENGLISH_RUN = /[A-Za-z][A-Za-z']+(?:[\s,:;]+[A-Za-z(][A-Za-z']*\)?){2,}[.:]?/g;      // 영어 낱말이 셋 이상 이어진 토막

/** 검증기·도구가 돌려준 오류 문구 → 사용자용 문장 */
export function errorText(raw) {
  let s = String(raw ?? '').trim();
  if (!s) return '요청이 받아들여지지 않았습니다.';
  if (/^입력 형식 오류로 접수되지 않았습니다/.test(s)) return schemaText(s);   // 스키마 검사: 필드 이름 대신 말로
  const cls = /^[A-Za-z_.]*(?:Error|Exception|Timeout|Interrupt)\w*:\s*/.exec(s);     // 프로그램 오류 이름은 떼어 낸다
  if (cls) {
    if (/SecAccess|HTTP|Connect|Timeout/i.test(cls[0])) return 'SEC 공시 서버에서 자료를 받지 못했습니다(일시적인 접근 문제일 수 있습니다).';
    s = s.slice(cls[0].length).trim();
    if (!/[가-힣]/.test(s)) return '자료를 가져오는 중 문제가 생겼습니다.';
  }
  for (const [re, fn] of ERROR_RULES) s = s.replace(re, fn);
  s = plain(s).split(/('[^']*'|"[^"]*")/).map((part, i) => (i % 2 ? part : part.replace(ENGLISH_RUN, ''))).join('')   // 따옴표 안(검색어·이름)은 그대로 둔다
    .replace(/\(\s*\)/g, '').replace(/[:\s]+$/, '').replace(/\s{2,}/g, ' ')
    .replace(/^(S\d+):\s*/, '신호 $1: ').replace(/^(A\d+):\s*/, '$1 가정: ');
  for (const [re, word] of ORDERS) s = s.replace(re, word);
  if (!/[가-힣]/.test(s)) return '요청이 받아들여지지 않았습니다.';
  return /[.?!]$/.test(s) ? s : s + '.';
}

/** 요약 보고서 수치 대조 실패 문구 → [{ field, text, reason }] (그 문구가 아니면 null).
 *  예전 문구 "signal[S4].headline → '13'"와 지금 문구 "신호 S6 중요한 이유의 '25.9%'(근거 데이터에 없는 값) (수치 대조 반려 1/2회. …)"를
 *  모두 읽는다. reason 은 숫자마다 붙은 사유(없으면 ''). */
export function parseGrounding(raw) {
  const m = /^수치 대조 실패:[^:]*:\s*(.+)$/s.exec(String(raw ?? ''));
  if (!m) return null;
  const body = m[1].replace(/\s*\(수치 대조 반려[\s\S]*$/, '');
  const rows = body.split(/;\s*/).map(s => /^(.*?)(?:\s*→\s*|의\s*)'(.*?)'\s*(?:\((.*)\))?\s*$/s.exec(s.trim())).filter(Boolean)
    .map(x => ({ field: x[1], text: x[2], reason: (x[3] || '').trim() }));
  return rows.length ? rows : null;
}

/** 첫 문장(마침표가 한글·닫는 괄호·따옴표 뒤에 올 때만 끊는다: 25.9% 같은 숫자 안에서 끊지 않는다) */
const firstSentence = s => (/^([\s\S]+?[가-힣)'"’”\]][.!?])(?=\s|$)/.exec(s)?.[1] || s).trim();

/** 검증기가 돌려보낸 제출(submit_*)을 담당자가 읽는 한 단계로: 어느 점검에서 돌려보냈는지(check), 짧은 사유 한 문장(reason),
 *  자세히 볼 전체 사유(detail: 사유와 같으면 ''), 숫자 대조라면 숫자별 행(rows)과 몇 번째 반려인지(round: '1/2'). */
export function returnedSubmit(raw) {
  const s = String(raw ?? '').trim();
  const rows = parseGrounding(s);
  if (rows) {
    const old = /수치 대조 반려 (\d+)\/(\d+)회/.exec(s);                 // 예전 기록의 문구
    const now = /수치 대조 반려 (\d+)회 중 (\d+)회째/.exec(s);          // 지금 문구: '2회 중 1회째'
    const round = now ? [null, now[2], now[1]] : old;
    return { check: '숫자 대조', rows, round: round ? `${round[1]}/${round[2]}` : '',
             reason: `근거 자료에서 확인되지 않는 숫자 ${rows.length >= 10 ? '10개 이상' : `${rows.length}개`}`, detail: '' };
  }
  const detail = errorText(s);
  const reason = firstSentence(detail);
  const check = /^입력 형식 오류/.test(s) ? '형식 점검'
    : /근거 (?:ID|번호)|근거에 없|근거 데이터에 없|인용/.test(s) ? '근거 점검'
    : /판정하지 않은|검증하지 않은|보고하지 않은|(?:브리프|요약 보고서)에 없습니다|답하지 않은|연결된 추가 질의가 없/.test(s) ? '누락 점검'
    : '형식 점검';
  return { check, reason, detail: detail === reason ? '' : detail, rows: null, round: '' };
}

/** 공개 주소에서 오늘 더 시작할 수 있는 실행 수(GET /api/limits): 하루 전체 남은 수와 접속 위치별 남은 수 가운데 작은 쪽.
 *  로컬 주소(public 이 false)이거나 아직 모르면 null. */
export function runsLeft(limits) {
  if (!limits || limits.public !== true) return null;
  const ns = [limits.global_left, limits.per_ip_left].filter(v => typeof v === 'number' && Number.isFinite(v));
  return ns.length ? Math.max(0, Math.min(...ns)) : null;
}

/** 점검 시작 요청이 거절됐을 때 담당자가 읽는 안내. err: api.js 가 던진 오류({ status, detail: 서버의 한국어 문장 }).
 *  반환 { kind, title, text, field }: kind 는 busy(다른 점검 진행 중) | quota(오늘 실행 수를 다 씀) | code(접근 코드) |
 *  forbidden(이 주소에서 시작할 수 없음) | network | other. field 가 'code' 면 접근 코드 칸을 짚는다.
 *  '저장된 결과 보기' 같은 다음 행동 링크는 화면이 kind 를 보고 붙인다. 영문 응답(앞단 프록시)이나 상태 번호는 보이지 않는다. */
export function startFailure(err, { perIp = null } = {}) {
  const status = typeof err?.status === 'number' ? err.status : 0;
  const detail = typeof err?.detail === 'string' && /[가-힣]/.test(err.detail) ? err.detail.trim() : '';
  const saved = '저장된 점검 결과는 계속 볼 수 있습니다.';
  if (!status) return { kind: 'network', title: '서버에 연결하지 못했습니다.', text: '인터넷 연결을 확인하고 잠시 뒤 다시 시도해 주십시오.' };
  if (status === 429 && /진행 중/.test(detail)) {
    return { kind: 'busy', title: '다른 점검이 진행 중입니다.', text: '이 서버는 한 번에 점검 하나만 실행합니다. 진행 중인 점검이 끝나면 다시 시작해 주십시오.' };
  }
  if (status === 429 && /접속 위치/.test(detail)) {
    const n = typeof perIp === 'number' && perIp > 0 ? `${perIp}회` : '정해진 횟수';
    return { kind: 'quota', title: '오늘 이 접속 위치에서 시작할 수 있는 실행을 모두 썼습니다.',
             text: `공개 시연은 접속 위치마다 하루 ${n}까지 새 점검을 시작할 수 있습니다. 내일 다시 시작해 주십시오. ${saved}` };
  }
  if (status === 429 && /공개 시연|실행 수/.test(detail)) {
    return { kind: 'quota', title: '오늘 공개 시연의 실행 횟수를 모두 썼습니다.', text: `새 점검은 내일 다시 시작할 수 있습니다. ${saved}` };
  }
  if (status === 429) return { kind: 'busy', title: '지금은 점검을 시작할 수 없습니다.', text: `요청이 몰려 처리하지 못했습니다. 잠시 뒤 다시 시도해 주십시오. ${saved}` };
  if (status === 403 && /접근 코드가 필요/.test(detail)) {
    return { kind: 'code', field: 'code', title: '접근 코드가 필요합니다.',
             text: `공개 시연에서 새 점검을 시작하려면 운영자에게 받은 접근 코드를 적어 주십시오. ${saved}` };
  }
  if (status === 403 && /접근 코드/.test(detail)) {
    return { kind: 'code', field: 'code', title: '접근 코드가 맞지 않습니다.', text: `코드를 다시 확인해 적어 주십시오. ${saved}` };
  }
  if (status === 403) return { kind: 'forbidden', title: '이 주소에서는 지금 새 점검을 시작할 수 없습니다.', text: detail || saved };
  if (status >= 500 && !detail) return { kind: 'network', title: '서버가 응답하지 않습니다.', text: '잠시 뒤 다시 시도해 주십시오.' };
  return { kind: 'other', title: '', text: detail || '점검을 시작하지 못했습니다. 잠시 뒤 다시 시도해 주십시오.' };
}

const FAILURES = [
  [/time[ds]?\s?out|timeout|deadline/i, '응답을 기다리다 시간이 초과되어 점검을 끝내지 못했습니다.'],
  [/rate.?limit|too many requests|\b429\b|overloaded|\b529\b|quota|usage limit/i, '모델 사용 한도에 걸려 점검을 끝내지 못했습니다. 잠시 뒤 다시 시작해 주십시오.'],
  [/sec\.gov|edgar|iapd|adviserinfo/i, 'SEC 공시 서버에서 자료를 가져오지 못해 점검을 끝내지 못했습니다.'],
  [/connect|network|socket|dns|ssl|unreachable|reset by peer|\bhttp\b/i, '외부 서버에 연결하지 못해 점검을 끝내지 못했습니다.'],
  [/process|cli|exit code|subprocess|spawn|not found|permission/i, '에이전트 실행 환경에 문제가 생겨 점검을 끝내지 못했습니다.'],
];
// 모델 실행 계층(Codex CLI)의 운영 문제: 서버 문구(diligent/codex_backend.explain_failure)에 API 의 영어 원문이 괄호로 붙어 온다.
// 한국어가 섞였어도 원문을 보이지 않고 정해진 말로 바꾼다(원문은 '자세히'에 남는다).
const OPERATIONAL = [
  [/사용 한도|usage limit|rate.?limit|too many requests/i, FAILURES[1][1]],
  [/로그인이 필요|\bunauthori[sz]ed\b|\b401\b/i, '모델 로그인이 만료되어 점검을 끝내지 못했습니다. 운영자에게 알려 주십시오.'],
  [/쓸 수 없는 모델|model\b.*\b(?:not found|not supported|does not exist)/i, '설정된 모델을 쓸 수 없어 점검을 끝내지 못했습니다. 운영자에게 알려 주십시오.'],
];
/** 실행 실패 사유(프로그램 오류 문구) → { text: 담당자가 읽는 한 문장, detail: 원문(자세히 보기용, 없으면 '') } */
export function failureText(raw) {
  const detail = String(raw ?? '').trim();
  if (!detail) return { text: '점검을 끝내지 못했습니다.', detail: '' };
  const op = OPERATIONAL.find(([re]) => re.test(detail));
  if (op) return { text: op[1], detail };
  const body = detail.replace(/^[A-Za-z_.]*(?:Error|Exception|Timeout|Interrupt)\w*:\s*/, '');
  // 프로그램 오류 이름이 없으면 서버가 이미 담당자가 읽는 사유로 바꿔 둔 문장이다(diligent/run.py FAILURES): '자세히'에 같은 말을 두지 않는다
  const sentence = body === detail;
  if (/[가-힣]{2,}/.test(body) && !ENGLISH_RUN.test(body)) { ENGLISH_RUN.lastIndex = 0; return { text: errorText(body), detail: sentence ? '' : detail }; }
  ENGLISH_RUN.lastIndex = 0;
  const hit = FAILURES.find(([re]) => re.test(detail));
  return { text: hit ? hit[1] : '예상하지 못한 문제로 점검을 끝내지 못했습니다.', detail };
}
