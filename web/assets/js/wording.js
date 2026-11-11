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

// 검증기가 에이전트에게 보낸 재요청(명령문)을 담당자가 읽는 설명으로
const NUDGES = [
  [/submit_brief|브리프/, '최종 브리프를 제출하지 않은 채 차례를 마쳐, 제출을 다시 요청했습니다.'],
  [/submit_verdicts|검증 결과/, '반대 측 판정을 제출하지 않은 채 차례를 마쳐, 제출을 다시 요청했습니다.'],
  [/submit_assumptions|가정 목록/, '가정 목록을 제출하지 않은 채 차례를 마쳐, 제출을 다시 요청했습니다.'],
  [/submit_assessment|판정/, '후보 신호의 판정을 제출하지 않은 채 차례를 마쳐, 모든 신호를 판정해 제출하도록 다시 요청했습니다.'],
];
export function nudgeText(text) {
  const hit = NUDGES.find(([re]) => re.test(String(text || '')));
  return hit ? hit[1] : plain(text);
}

const ids = v => String(v).replace(/'/g, '');
const ERROR_RULES = [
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
  const cls = /^[A-Za-z_.]*(?:Error|Exception|Timeout|Interrupt)\w*:\s*/.exec(s);     // 프로그램 오류 이름은 떼어 낸다
  if (cls) {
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

/** 브리프 수치 대조 실패 문구 → [{ field, text }] (그 문구가 아니면 null) */
export function parseGrounding(raw) {
  const m = /^수치 대조 실패:[^:]*:\s*(.+)$/s.exec(String(raw ?? ''));
  if (!m) return null;
  const rows = m[1].split(/;\s*/).map(s => /^(.*?)(?:\s*→\s*|의\s*)'(.*)'$/s.exec(s.trim())).filter(Boolean).map(x => ({ field: x[1], text: x[2] }));
  return rows.length ? rows : null;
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
/** 실행 실패 사유(프로그램 오류 문구) → { text: 담당자가 읽는 한 문장, detail: 원문(자세히 보기용, 없으면 '') } */
export function failureText(raw) {
  const detail = String(raw ?? '').trim();
  if (!detail) return { text: '점검을 끝내지 못했습니다.', detail: '' };
  const body = detail.replace(/^[A-Za-z_.]*(?:Error|Exception|Timeout|Interrupt)\w*:\s*/, '');
  if (/[가-힣]{2,}/.test(body) && !ENGLISH_RUN.test(body)) { ENGLISH_RUN.lastIndex = 0; return { text: errorText(body), detail }; }
  ENGLISH_RUN.lastIndex = 0;
  const hit = FAILURES.find(([re]) => re.test(detail));
  return { text: hit ? hit[1] : '예상하지 못한 문제로 점검을 끝내지 못했습니다.', detail };
}
