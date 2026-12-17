// 숫자·금액·날짜·이름 표기. 화면에 나오는 모든 수치는 이 함수들을 거친다(원자료 값을 그대로 보여 주지 않는다).
import { METRICS, MANDATE_RULES } from './labels.js';

const nf0 = new Intl.NumberFormat('ko-KR', { maximumFractionDigits: 0 });
const nf1 = new Intl.NumberFormat('ko-KR', { minimumFractionDigits: 1, maximumFractionDigits: 1 });
const nf2 = new Intl.NumberFormat('ko-KR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });

export const isNum = v => typeof v === 'number' && Number.isFinite(v);
export const DASH = '—';

/** 1234567 → "1,234,567" */
export const num = (v, digits = 0) => !isNum(v) ? DASH : (digits === 0 ? nf0 : digits === 1 ? nf1 : nf2).format(v);

/** 비율(0.1651) → "16.5%". signed 면 +/− 부호를 붙인다. */
export function pct(v, { digits = 1, signed = false } = {}) {
  if (!isNum(v)) return DASH;
  const x = v * 100;
  const body = Math.abs(x).toFixed(digits);
  const sign = x < 0 ? '−' : signed && x > 0 ? '+' : '';
  return `${sign}${body}%`;
}

/** 비율 차이(0.0137) → "+1.4%p" */
export function pp(v, digits = 1) {
  if (!isNum(v)) return DASH;
  const x = v * 100;
  return `${x < 0 ? '−' : '+'}${Math.abs(x).toFixed(digits)}%p`;
}

/** 달러 금액을 읽기 쉬운 한국어 단위로: 5106870308 → "51.1억 달러", 15666000 → "1,567만 달러", 0.62 → "0.62 달러" */
export function usd(v, { signed = false } = {}) {
  if (!isNum(v)) return DASH;
  const a = Math.abs(v);
  const sign = v < 0 ? '−' : signed && v > 0 ? '+' : '';
  let body;
  if (a >= 1e12) body = `${nf2.format(a / 1e12)}조`;
  else if (a >= 1e8) body = `${nf1.format(a / 1e8)}억`;          // 1억 이상은 소수 한 자리로 맞춘다(8.1억, 51.1억). 원값은 usdExact(툴팁)
  else if (a >= 1e4) body = `${nf0.format(a / 1e4)}만`;
  else if (a >= 100 || a === 0) body = nf0.format(a);
  else body = nf2.format(a);                       // 100달러 미만은 센트까지
  return `${a === 0 ? '' : sign}${body} 달러`;
}

/** 달러 금액 원값: "5,106,870,308달러" (툴팁·상세용) */
export const usdExact = v => !isNum(v) ? DASH : `${v < 0 ? '−' : ''}${nf0.format(Math.abs(v))}달러`;

/** 작은 달러 금액을 센트까지: 0.6234 → "$0.62" (모델 비용처럼 달러 기호로 쓰는 값) */
export const usdCents = v => !isNum(v) ? DASH : `${v < 0 ? '−' : ''}$${nf2.format(Math.abs(v))}`;

/** "2026-06-30" → "2026년 2분기" */
export function quarter(period) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(period || '');
  if (!m) return period || DASH;
  return `${m[1]}년 ${Math.ceil(Number(m[2]) / 3)}분기`;
}
/** "2026-06-30" → "26.2Q" (차트 축·표의 좁은 칸) */
export function quarterShort(period) {
  const m = /^(\d{4})-(\d{2})/.exec(period || '');
  return m ? `${m[1].slice(2)}.${Math.ceil(Number(m[2]) / 3)}Q` : (period || DASH);
}
/** "2026-03-31", "2026-06-30" → "2026년 1분기 → 2분기" (해가 다르면 둘 다 연도를 쓴다) */
export function quarterRange(a, b, sep = ' → ') {
  if (!a || !b) return '';
  const qa = quarter(a), qb = quarter(b);
  return String(a).slice(0, 4) === String(b).slice(0, 4) ? `${qa}${sep}${qb.replace(/^\d{4}년\s*/, '')}` : `${qa}${sep}${qb}`;
}

/** ISO 시각 → 보는 사람의 현지 시각 "2026-11-10 11:17" */
export function dateTime(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  const p = n => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}
export const dateOnly = iso => dateTime(iso).slice(0, 10);

/** 128.4초 → "2분 8초" */
export function duration(sec) {
  if (!isNum(sec)) return DASH;
  const s = Math.round(sec);
  if (s < 60) return `${s}초`;
  const m = Math.floor(s / 60), r = s % 60;
  return r ? `${m}분 ${r}초` : `${m}분`;
}

/** 받침에 맞는 조사: josa('약화', '를') → '를', josa('훼손', '를') → '을'. 숫자로 끝나는 말(근거 번호 E11, 가정 번호 A2)은 그 숫자를
 *  읽는 소리로 고른다: josa('E11', '를') → '을'(십일), josa('E2', '를') → '를'(이). 그 밖의 글자로 끝나면 받은 조사를 그대로 돌려준다. */
const JOSA = [['이', '가'], ['을', '를'], ['은', '는'], ['과', '와'], ['으로', '로'], ['이라', '라'], ['이다', '다']];
// 끝자리 숫자를 읽는 소리의 받침(종성 번호. 0 = 받침 없음, 8 = ㄹ): 영·일·이·삼·사·오·육·칠·팔·구. 끝자리 0 은 십·백·천으로 읽어도 받침이 있다
const DIGIT_JONG = [21, 8, 0, 16, 0, 0, 1, 8, 8, 0];
export function josa(word, j) {
  if (!j) return '';
  const pair = JOSA.find(p => p.includes(j));
  const w = String(word ?? '').replace(/['"’”)\]」』\s]+$/, '');
  const c = w.charCodeAt(w.length - 1);
  const digit = c >= 0x30 && c <= 0x39;
  if (!pair || !(digit || (c >= 0xac00 && c <= 0xd7a3))) return j;
  const jong = digit ? DIGIT_JONG[c - 0x30] : (c - 0xac00) % 28;
  if (pair[0] === '으로') return jong === 0 || jong === 8 ? '로' : '으로';
  return jong ? pair[0] : pair[1];
}

/* ───────── 지표 값과 기준 ───────── */

/** 지표 값을 지표 종류에 맞게 표기 (labels.js 의 METRICS 정의를 쓴다). 모르는 지표는 숫자만 보여 준다. */
export function metricValue(metricDef, v, { precise = false } = {}) {
  if (v == null) return DASH;
  switch (metricDef?.unit) {
    case 'pct': return pct(v, { digits: precise ? 2 : 1 });
    case 'pct_signed': return pct(v, { digits: precise ? 2 : 1, signed: true });
    case 'count': return `${num(v)}${metricDef.suffix || '개'}`;
    case 'days': return `${num(v)}일`;
    case 'pp': return pp(v, precise ? 2 : 1);                                                       // 비율 차이: "+1.4%p"
    case 'quarters': return isNum(v) ? `${num(v, Number.isInteger(v) ? 0 : precise ? 2 : 1)}분기` : DASH;   // "10.2분기"
    case 'days_late': return !isNum(v) ? DASH : v > 0 ? `기한 대비 ${num(v)}일 지연` : v === 0 ? '기한 당일 제출' : `기한 ${num(-v)}일 전 제출`;
    case 'bool': return v ? '해당 있음' : '해당 없음';
    case 'yes': return v ? '등록됨' : '미등록';
    default: return isNum(v) ? num(v, Number.isInteger(v) ? 0 : 2) : DASH;
  }
}

const hasCriterion = c => Boolean(c) && c.metric !== 'qualitative' && c.operator && c.operator !== 'none' && isNum(c.threshold);

/** 측정값과 기준을 같은 자릿수로 표기한다. 반올림하면 같아 보일 만큼 붙어 있으면(20.0% 대 20.01%) 둘 다 한 자리 더 보여 준다.
 *  c: { metric, operator, threshold, threshold_high, value } — 가정, 수치 점검 항목, 신호의 사실 값에 모두 쓴다.
 *  반환: { value, criterion, precise } (기준이 없으면 criterion 은 null) */
export function measureTexts(c, value = c?.value) {
  const def = METRICS[c?.metric] || null;
  const short = x => metricValue(def, x);
  const precise = Boolean(def) && isNum(value)
    && [c.threshold, c.threshold_high].some(t => isNum(t) && t !== value && short(t) === short(value));
  return { value: metricValue(def, value, { precise }), criterion: criterionText(c, { precise }), precise };
}

/** 측정값을 말로: "19개", "20.01%", "해당 없음", "등록됨" */
export const measuredText = (c, value = c?.value) => measureTexts(c, value).value;

/** 기준을 말로: "15~25개", "20.0% 이하", "−5.0% 이상", "없어야 함", "등록돼 있어야 함". 수치 기준이 없으면 null */
export function criterionText(c, { precise = false } = {}) {
  if (!hasCriterion(c)) return null;
  const def = METRICS[c.metric] || null;
  const { operator: op, threshold: lo, threshold_high: hi } = c;
  const v = x => metricValue(def, x, { precise });
  if (def?.unit === 'bool' || def?.unit === 'yes') {
    const want = op === '>=' ? lo > 0 : op === '<=' ? lo >= 1 : Boolean(lo);
    if (def.unit === 'yes') return want ? '등록돼 있어야 함' : '등록돼 있지 않아야 함';
    return want ? '있어야 함' : '없어야 함';
  }
  if (def?.unit === 'count' && lo === 0 && (op === '==' || op === '<=')) return '없어야 함';
  if (def?.unit === 'days_late' && (op === '<=' || op === '==')) {                // 제출 지연일: 0 이하 = 기한 안에 제출
    if (lo === 0) return op === '<=' ? '기한 내 제출' : '기한 당일 제출';
    if (op === '<=' && lo > 0) return `기한 대비 ${num(lo)}일 이내`;
  }
  if (op === '<=') return `${v(lo)} 이하`;
  if (op === '>=') return `${v(lo)} 이상`;
  if (op === '<') return `${v(lo)} 미만`;      // 선정 논리가 '미만'·'초과'라고 적은 기준(경계값은 포함하지 않는다)
  if (op === '>') return `${v(lo)} 초과`;
  if (op === '==') return `정확히 ${v(lo)}`;
  if (op === 'between') {
    if (!isNum(hi)) return `${v(lo)} 이상`;
    const up = v(hi), unit = (/[^\d.,\s]+$/.exec(up) || [''])[0];
    return `${unit && v(lo).endsWith(unit) ? v(lo).slice(0, -unit.length) : v(lo)}~${up}`;
  }
  return null;
}

/** 값이 기준 안인지(판단할 수 없으면 null) */
export function passes(c, value = c?.value) {
  if (!hasCriterion(c) || !isNum(value)) return null;
  const { operator: op, threshold: lo, threshold_high: hi } = c;
  if (op === '<=') return value <= lo;
  if (op === '>=') return value >= lo;
  if (op === '<') return value < lo;
  if (op === '>') return value > lo;
  if (op === '==') return Math.abs(value - lo) < 1e-9;
  if (op === 'between') return isNum(hi) ? value >= lo && value <= hi : value >= lo;
  return null;
}

/** 위탁 가이드라인을 말로: [{ key, label, value }] (입력된 조항만) */
export function mandateItems(mandate) {
  const md = mandate || {};
  const pctShort = v => pct(v, { digits: Math.abs(v * 100 - Math.round(v * 100)) < 1e-6 ? 0 : 1 });
  const out = [];
  for (const [key, rule] of Object.entries(MANDATE_RULES)) {
    const v = md[key];
    if (rule.kind === 'allow') {
      if (typeof v === 'boolean') out.push({ key, label: rule.short || rule.label, value: v ? '허용' : '금지' });
    } else if (isNum(v)) {
      out.push({ key, label: rule.short || rule.label, value: rule.kind === 'pct' ? pctShort(v) : `${num(v)}개` });
    }
  }
  return out;
}

/* ───────── 법인·종목 이름 ───────── */

// SEC 공시의 대문자 이름을 읽기 좋게 바꿀 때 쓰는 낱말들
const NAME_WORDS = {
  INC: 'Inc', CORP: 'Corp', CO: 'Co', COS: 'Cos', LTD: 'Ltd', LLC: 'LLC', LP: 'LP', LLP: 'LLP', PLC: 'plc', NV: 'NV', SA: 'SA', AG: 'AG',
  ETF: 'ETF', REIT: 'REIT', ADR: 'ADR', ADS: 'ADS', USA: 'USA', US: 'US', UK: 'UK', SPDR: 'SPDR', ISHARES: 'iShares', JPMORGAN: 'JPMorgan',
  HLDGS: 'Holdings', HLDG: 'Holding', GRP: 'Group', INTL: 'International', MGMT: 'Management', FINL: 'Financial', SVCS: 'Services', TR: 'Trust', CL: 'Class',
  STMICROELECTRONICS: 'STMicroelectronics',
  MANUFAC: 'Manufacturing', MANUFACT: 'Manufacturing', MANUFACTUR: 'Manufacturing', MANUFACTURIN: 'Manufacturing',   // 13F 이름 칸(30자)에서 잘린 낱말
};
const NAME_KEEP = new Set(['IBM', 'AMD', 'AIG', 'CME', 'UPS', 'HCA', 'EOG', 'ITT', 'MSCI', 'NYSE', 'GE', 'UBS', 'HSBC', 'ING', 'SAP', 'ASML', 'TSMC', 'KLA', 'AES', 'ADP', 'EQT', 'IAC', 'SEI', 'KKR', 'CCC', 'II', 'III', 'IV', 'AI',
  'CLO', 'CDW', 'YPF', 'BBB', 'ARK']);
// 공시가 이미 대소문자를 섞어 적었지만 모든 낱말의 첫 글자만 크게 쓴 이름("Cdw Corp", "Ishares Inc", "Stmicroelectronics N V")에서 고칠 낱말
const MIXED_FIX = { Cdw: 'CDW', Ypf: 'YPF', Bbb: 'BBB', Clo: 'CLO', Ishares: 'iShares', Stmicroelectronics: 'STMicroelectronics', Jpmorgan: 'JPMorgan',
  Spdr: 'SPDR', Etf: 'ETF', Llc: 'LLC', Ii: 'II', Iii: 'III', Manufac: 'Manufacturing', Manufactur: 'Manufacturing', Manufacturin: 'Manufacturing' };
/** 이름의 공시 꼬리표를 뗀다: 등록상표 표시("State Street(R) SPDR(R) …"), EDGAR 법인명 끝의 주(州)·구분 표시("CDW CORP/DE", "… CO /TA", "/DE/") */
const tidyRaw = raw => String(raw ?? '').replace(/\s*\((?:R|TM|SM)\)|[®™℠]/gi, '').replace(/(?:\s*\/\s*[A-Za-z]{1,4}\s*\/?)+\s*$/, '')
  .replace(/\bi(?=[A-Z]{3,}\b)/g, 'I')                                   // "iSHARES TRUST" → 대문자 이름으로 보고 읽기 좋게("iShares Trust")
  .replace(/\s+/g, ' ').trim();
const fixMixed = s => s.replace(/\b[A-Z][a-z]+\b/g, w => MIXED_FIX[w] || w).replace(/\bN V$/, 'NV').replace(/\bS A$/, 'SA');
const NAME_SMALL = new Set(['OF', 'AND', 'THE', 'FOR', 'IN', 'ON', 'AT', 'DE', 'LA', 'DU', 'VAN', 'VON']);
const NAME_TAIL = new Set(['DEL', 'NEW']);                              // 법인 접미사 뒤에 붙는 설립지·구분 표시
const NAME_SUFFIX = new Set(['INC', 'INCORPORATED', 'CORP', 'CORPORATION', 'CO', 'COMPANY', 'LLC', 'LP', 'LLP', 'LTD', 'LIMITED', 'PLC', 'NV', 'SA', 'AG', 'TR']);
const SHARE_CLASS = new Set(['CL', 'CLASS', 'SER', 'SERIES']);
const DROP_TAIL = new Set(['COM', 'DEL', 'NEW', '&', 'AND', 'THE']);     // 짧은 이름에서 접미사와 함께 떼는 꼬리
const capWord = p => (p ? p[0] + p.slice(1).toLowerCase() : p);
const core = w => w.replace(/[^A-Z0-9&]/g, '');
const joinInitials = s => s.replace(/\bL\s+L\s+C\b/g, 'LLC').replace(/\bL\s+L\s+P\b/g, 'LLP').replace(/\bL\s+P\b/g, 'LP').replace(/\bN\s+V\b/g, 'NV').replace(/\bS\s+A\b/g, 'SA');

function readableWords(words) {
  return words.map((w, i) => {
    const [, pre, mid, post] = /^([^A-Z0-9]*)(.*?)([^A-Z0-9]*)$/.exec(w);
    let out;
    if (!mid) out = '';
    else if (/\d/.test(mid)) out = mid;
    else if (NAME_WORDS[mid]) out = NAME_WORDS[mid];
    else if (NAME_KEEP.has(mid) || (mid.includes('&') && mid.length <= 5)) out = mid;
    else if (i > 0 && NAME_SMALL.has(mid)) out = mid.toLowerCase();
    // 아포스트로피 뒤 한 글자는 소문자("CAMPBELL'S" → "Campbell's", "'S"로 남기지 않는다)
    else out = mid.split(/([-/.'&])/).map((p, k, parts) => (p.length === 1 && k > 0 && parts[k - 1] === "'" ? p.toLowerCase()
      : (p.length === 1 || NAME_KEEP.has(p) || (p.length <= 3 && /^[A-Z]+$/.test(p) && !/[AEIOU]/.test(p))) ? p : capWord(p))).join('');
    return pre + out + post;
  }).join(' ').trim();
}

/** 공시의 대문자 법인·종목 이름을 읽기 좋게, 법인 접미사까지: "MASTERCARD INCORPORATED" → "Mastercard Incorporated",
 *  "KKR & CO L P DEL" → "KKR & Co LP". 표·툴팁·법인 목록처럼 정식 이름이 필요한 곳에 쓴다. 빈 값이면 ''. */
export function issuerFull(raw) {
  const s = tidyRaw(raw);
  if (!s || /[a-z]/.test(s)) return fixMixed(s);                        // 이미 대소문자가 섞여 있으면 그대로(약어만 바로잡는다)
  let words = joinInitials(s).split(' ');
  if (words.length > 2 && NAME_TAIL.has(core(words.at(-1))) && NAME_SUFFIX.has(core(words.at(-2)))) words = words.slice(0, -1);
  return readableWords(words);
}

/** 짧은 이름(법인 접미사를 뗀다): "MASTERCARD INCORPORATED" → "Mastercard", "KKR & CO L P DEL" → "KKR".
 *  문장·수치 타일·칩처럼 종목을 가리키기만 하면 되는 곳에 쓴다. 빈 값이면 ''. */
export function issuerName(raw) {
  const t = tidyRaw(raw);
  if (!t) return '';
  const mixed = /[a-z]/.test(t);
  const s = mixed ? fixMixed(t) : t;
  const words = joinInitials(mixed ? s.toUpperCase() : s).split(' ');
  const shown = mixed ? s.split(' ') : words;                           // 대소문자가 섞인 이름은 원래 표기를 살린다(약어만 바로잡는다)
  let n = words.length;
  const key = i => core(words[i].replace(/[.,]/g, ''));
  while (n > 1) {
    const k = key(n - 1);
    if (NAME_SUFFIX.has(k) && k !== 'TR') n -= 1;
    else if (DROP_TAIL.has(k)) n -= 1;
    else if (n > 2 && /^[A-Z]$/.test(k) && SHARE_CLASS.has(key(n - 2))) n -= 2;      // "CL A"
    else break;
  }
  if (mixed && shown.length === words.length) return shown.slice(0, n).join(' ').replace(/[,\s]+$/, '');
  return readableWords(words.slice(0, n)).replace(/[,\s]+$/, '');
}

/* ───────── 모델 이름·토큰 수, 실행 번호 ───────── */

/** 토큰 수를 짧게: 1234 → "1,234", 123456 → "12.3만", 12345678 → "1,235만" */
export function tokenCount(v) {
  if (!isNum(v)) return DASH;
  const a = Math.abs(v);
  if (a >= 1e8) return `${nf1.format(v / 1e8)}억`;
  if (a >= 1e6) return `${nf0.format(v / 1e4)}만`;
  if (a >= 1e4) return `${nf1.format(v / 1e4)}만`;
  return nf0.format(v);
}

/** 모델 식별자 → 읽는 이름: "claude-opus-5-5" → "Claude Opus 5.5", "gpt-5.1-codex" → "GPT-5.1-Codex". 모르면 '' */
export function modelName(id) {
  const s = String(id ?? '').trim();
  if (!s) return '';
  const cap = w => (w ? w[0].toUpperCase() + w.slice(1) : w);
  let m = /^claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?(?:-\d{8})?$/i.exec(s);
  if (m) return `Claude ${cap(m[1].toLowerCase())} ${m[2]}${m[3] ? '.' + m[3] : ''}`;
  m = /^claude-(\d+)(?:-(\d{1,2}))?-([a-z]+)(?:-\d{8})?$/i.exec(s);
  if (m) return `Claude ${cap(m[3].toLowerCase())} ${m[1]}${m[2] ? '.' + m[2] : ''}`;
  m = /^gpt-?(.+)$/i.exec(s);
  if (m) return `GPT-${m[1].split('-').map(p => (/^[a-z]+$/.test(p) ? cap(p) : p)).join('-')}`;
  if (/^o\d/i.test(s)) return s.toLowerCase();
  return s.split(/[-_\s]+/).filter(Boolean).map(p => (/^[a-z]+$/.test(p) ? cap(p) : p)).join(' ');
}

/** 실행 번호(20261111-081952-60866b) → 실행 시각 "2026-11-11 08:19". 모양이 다르면 '' */
export function runIdTime(id) {
  const m = /^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})/.exec(String(id ?? ''));
  return m ? `${m[1]}-${m[2]}-${m[3]} ${m[4]}:${m[5]}` : '';
}

/* ───────── 보고 기준일(13F 달력 분기말, N-PORT 회계 분기말) ─────────
   13F 는 늘 달력 분기말(3·6·9·12월말)이라 quarter() 로 충분하다. 등록 펀드(N-PORT)는 회계 분기말이 1·4·7·10월말일 수 있어,
   달력 분기말이 아니면 "2026년 7월말"처럼 달로 적는다(“3분기”라고 쓰면 다른 기간으로 읽힌다). */
const isCalendarQuarterEnd = p => { const m = /^\d{4}-(\d{2})/.exec(p || ''); return Boolean(m) && Number(m[1]) % 3 === 0; };
/** "2026-06-30" → "2026년 2분기", "2026-07-31" → "2026년 7월말" */
export function periodLabel(p) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(p || '');
  if (!m) return p || DASH;
  return isCalendarQuarterEnd(p) ? quarter(p) : `${m[1]}년 ${Number(m[2])}월말`;
}
/** 좁은 칸: "26.2Q", 달력 분기말이 아니면 "26.7월" */
export function periodShort(p) {
  const m = /^(\d{4})-(\d{2})/.exec(p || '');
  if (!m) return p || DASH;
  return isCalendarQuarterEnd(p) ? quarterShort(p) : `${m[1].slice(2)}.${Number(m[2])}월`;
}
/** 분기말 시점: "2025년 2분기말", 달력 분기말이 아니면 "2025년 7월말" */
export const periodEnd = p => (!/^\d{4}-\d{2}/.test(p || '') ? DASH : isCalendarQuarterEnd(p) ? `${quarter(p)}말` : periodLabel(p));
/** 두 기준일: "2026년 1분기 → 2분기", "2026년 4월말 → 7월말" (해가 다르면 둘 다 연도) */
export function periodRange(a, b, sep = ' → ') {
  if (!a || !b) return '';
  const pa = periodLabel(a), pb = periodLabel(b);
  return String(a).slice(0, 4) === String(b).slice(0, 4) ? `${pa}${sep}${pb.replace(/^\d{4}년\s*/, '')}` : `${pa}${sep}${pb}`;
}
