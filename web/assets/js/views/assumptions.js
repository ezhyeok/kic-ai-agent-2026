// 가정 점검: 선정 논리를 나눈 가정마다 두 가지 판단을 나란히 놓은 점수표.
//  - 수치 점검: 코드가 공시 수치를 기준과 비교한 결과(a.check)
//  - 최종 판정: 에이전트가 조사와 반대 측 검증을 거쳐 내린 결론(a.final)
// 둘은 다를 수 있다(예: 최신 분기는 기준 안이지만 앞선 분기들이 기준을 넘었다). 다르면 그 사실을 한 줄로 짚어 준다.
// 가정마다 '이 가정을 깨는 관측'(반증 조건)과 그것을 공시로 판정할 수 있는지 운용사 답변이 있어야 하는지를 함께 보여 준다.
// 맨 위 선정 논리 원문에는 편향 점검에서 짚은 구절을 표시하고, 바로 아래에 그 이유와 담당자가 답해 볼 질문을 둔다.
// 끝난 점검에는 '기준 확인·확정'을 둔다: 담당자가 수치 기준(값·범위)과 중요도를 확인해 고치거나 가정을 빼고, 확정한 가정으로
// 같은 대상·선정 논리·위탁 가이드라인·기준 시점의 점검을 새로 시작한다(새 점검의 기준은 '담당자 확정'으로 남는다, confirm.js).
import { html, cx, useState, useEffect, useMemo } from '../lib.js';
import { Chip, EvidenceRefs, Empty, Icon, Skeleton, Segmented, AgentTag } from '../ui.js';
import { Rich, plain } from '../rich.js';
import { SegmentBar, BarSeries, BulletBar, ChartKey } from '../charts.js';
import { ASSUMPTION_STATUS, ASSUMPTION_STATUS_ORDER, THESIS_BIASES, falsifiableBy, checkStatus } from '../labels.js';
import { rememberAccountRun } from './newrun-holdings.js';
import { metricValue, measureTexts, criterionText, passes, mandateItems, josa, periodLabel, periodShort, isNum, DASH } from '../format.js';
import { canOpenRun, READONLY } from '../mode.js';
import { runsLeft, startFailure, demoThesis, DEMO_THESIS_PILL } from '../wording.js';
import { editKind, initialDraft, reviewDraft, confirmRequest, confirmLabel, originWord, staffLines, OP_WORDS, cleanReviewer } from '../confirm.js';

/* ───────── 표기 도우미 ───────── */

const TREND_KEYS = ['n_equity_positions', 'top10_weight', 'max_position_weight', 'turnover_ttm', 'annualized_turnover', 'quarterly_turnover',
  'net_flow_ratio', 'equity_value_change_pct', 'option_rows'];
const TREND_WINDOW = 8;                       // 좁은 칸에서도 분기 이름이 읽히는 막대 수(2년)
const IAPD_METRICS = new Set(['adv_disclosures', 'sec_registered']);
const ADV_METRICS = new Set(['raum_change_pct', 'coverage_13f_ratio', 'adv_sma_borrowings', 'adv_sma_derivatives']);
const AGE_METRICS = new Set(['holding_age_quarters', 'held_4q_share', 'held_8q_share']);
const PERF_METRICS = new Set(['holdings_return_q', 'sector_drift_q', 'excess_return_q']);
const BULLET_UNITS = new Set(['pct', 'pct_signed', 'pp', 'count', 'days', 'quarters']);
const WORD_UNITS = new Set(['bool', 'yes', 'days_late']);    // 값이 숫자가 아니라 말(해당 없음, 등록됨, 기한 1일 전 제출)인 지표

/** 지표 값 표기(모르는 지표는 숫자만) */
const fmt = (a, v, precise = false) => metricValue(a.metricDef, v, { precise });

/** 지표 이름을 본이름과 덧붙인 말로 나눈다: "최근 4개 분기 회전율(보유내역 기반 추정)" → ["최근 4개 분기 회전율", "보유내역 기반 추정"] */
function splitName(name) {
  const m = /^(.+?)\s*\(([^()]+)\)\s*$/.exec(String(name || ''));
  return m ? [m[1], m[2]] : [String(name || ''), ''];
}

/** 서버의 지표 정의는 에이전트에게 주는 지시가 섞여 있다. 설명이 따로 없을 때만, 지시 문장을 빼고 쓴다. */
function definitionText(raw) {
  const kept = plain(raw).split(/(?<=[.다])\s+/)
    .filter(s => s && !/operator|threshold|[=＝]\s*[01]\b|가정은|가정에 쓴다|지표로 잰다|둔다\.?$/.test(s));
  return kept.join(' ').trim();
}

/** 측정값이 어디서 왔는지(수치 점검 칸의 작은 출처 표시) */
function sourceOf(m, a) {
  const q = m.focus?.period_new ? periodLabel(m.focus.period_new) : '';
  if (IAPD_METRICS.has(a.metric)) return 'SEC IAPD 등록 정보';
  if (ADV_METRICS.has(a.metric)) return 'Form ADV';
  if (!q) return '';
  if (m.mode === 'account' && !AGE_METRICS.has(a.metric) && a.metric !== 'key_person_departures') {
    return a.metric === 'turnover_ttm' ? `${q}까지 4개 분기 · 올린 파일` : `${q} 계좌 파일`;
  }
  if (a.metric === 'turnover_ttm') return `${q}까지 4개 분기`;
  if (AGE_METRICS.has(a.metric)) return `${q} 보유 기준`;
  if (a.metric === 'filing_days_late') return `${q} 13F 제출`;
  if (PERF_METRICS.has(a.metric)) return `${q} 13F 기준 추정`;
  if (/^fund_(equity|cash|level3)_share$|^fund_derivative_positions$/.test(a.metric)) return `${q} N-PORT`;
  if (a.metric === 'fund_excess_return_12m') return '최근 12개월 N-PORT';
  if (a.metric === 'fund_net_flow_ratio') return `${q} N-PORT`;
  if (a.metric === 'key_person_departures') return '운용사 브로셔';
  return `${q} 공시`;
}

/** 이 가정의 지표를 여러 분기에 걸쳐 본 값(모델의 분기 추이: 최대 종목 비중은 분기 비교 자료들에서 모아 채워져 있다). */
function trendSeries(m, a) {
  if (!a.measurable || !TREND_KEYS.includes(a.metric) || !Array.isArray(m.trend)) return null;
  const until = m.focus?.period_new;                    // 점검한 분기 뒤의 값은 넣지 않는다(마지막 막대 = 측정값)
  const points = m.trend.filter(r => r?.period && isNum(r[a.metric]) && (!until || r.period <= until))
    .map(r => ({ period: r.period, value: r[a.metric] }))
    .sort((x, y) => (x.period < y.period ? -1 : x.period > y.period ? 1 : 0));
  if (points.length < 2) return null;
  return { points: points.slice(-TREND_WINDOW), evidenceId: m.trendEvidenceId };
}

/** 추이 차트에 그을 기준: 한쪽 기준은 점선, 범위 기준(15~25개)은 띠 */
function trendMark(a) {
  const { operator: op, threshold: t, threshold_high: hi } = a;
  if (!isNum(t)) return null;
  if (op === 'between' && isNum(hi)) return { band: { low: t, high: hi }, key: `기준 ${criterionText(a)}` };
  if (['<=', '>=', '<', '>'].includes(op)) return { line: { value: t }, key: `기준 ${fmt(a, t)}` };
  return null;
}

/** 수치 점검만 보면 나왔을 상태. 최종 판정이 이와 다르면 조사에서 수치 밖의 사정이 반영된 것이다. */
const EXPECTED = { PASS: 'HOLDS', FAIL: 'BROKEN', NOT_MEASURABLE: 'UNVERIFIABLE' };

/** 수치 점검과 최종 판정이 다를 때 그 차이를 짚는 한 줄(같으면 null) */
function insight(a, mode) {
  const text = insightText(a);   // 계좌 파일 점검: 판정 자료가 공시가 아니라 올린 파일(과 고른 운용사의 등록 자료)이다
  return text && mode === 'account' ? text.replace('공시만으로는', '이번 점검의 자료만으로는').replace('공시 수치로는', '이번 점검의 자료로는') : text;
}
function insightText(a) {
  const c = a.measurable ? a.check?.status : 'NOT_MEASURABLE';
  const f = a.final?.status;
  const label = ASSUMPTION_STATUS[f]?.label;
  if (!c || !label || !(c in EXPECTED) || EXPECTED[c] === f) return null;
  if (c === 'PASS') return f === 'UNVERIFIABLE'
    ? '수치는 기준을 충족했지만, 공시만으로는 확인할 수 없다고 판정했습니다.'
    : `수치는 기준을 충족했지만 최종 판정은 '${label}'입니다.`;
  if (c === 'FAIL') return f === 'WEAKENED' ? `수치는 기준을 벗어났지만 최종 판정은 '훼손'이 아니라 '약화'입니다.`
    : f === 'UNVERIFIABLE' ? '수치는 기준을 벗어났지만, 공시만으로는 결론을 내릴 수 없다고 판정했습니다.'
    : `수치는 기준을 벗어났지만 최종 판정은 '${label}'입니다.`;
  return `공시 수치로는 잴 수 없지만, 조사에서 찾은 근거로 '${label}'${josa(label, '으로')} 판정했습니다.`;
}

/* ───────── 정렬·필터 ───────── */

const SEVERITY = Object.fromEntries(ASSUMPTION_STATUS_ORDER.map((k, i) => [k, i]));
const sev = a => SEVERITY[a.status] ?? ASSUMPTION_STATUS_ORDER.length;
const imp = a => (isNum(a.importance) ? a.importance : 0);
const idNum = a => Number(String(a.id).replace(/\D/g, '')) || 0;
const SORTS = {
  status: { label: '상태', fn: (x, y) => sev(x) - sev(y) || imp(y) - imp(x) || idNum(x) - idNum(y) },
  importance: { label: '중요도', fn: (x, y) => imp(y) - imp(x) || sev(x) - sev(y) || idNum(x) - idNum(y) },
  id: { label: '번호', fn: (x, y) => idNum(x) - idNum(y) },
};

/* ───────── 선정 논리 편향 점검 ───────── */

/** 화면 안의 한 자리를 보이게 하고 잠깐 짚어 준다 */
function flash(id) {
  const el = document.getElementById(id);
  if (!el) return;
  el.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  el.classList.remove('is-flash');
  void el.offsetWidth;
  el.classList.add('is-flash');
  setTimeout(() => el.classList.remove('is-flash'), 1900);
}

/** 인용 구절이 원문 어디에 있는지. 서버는 원문 그대로를 주지만, 실행 중(제출 원문)에는 줄바꿈·공백이 다를 수 있다. */
function findQuote(text, quote) {
  const q = String(quote || '').trim().replace(/^["'“”‘’「」『』]+|["'“”‘’「」『』]+$/g, '');
  if (q.length < 2) return null;
  const at = text.indexOf(q);
  if (at >= 0) return [at, at + q.length];
  const esc = q.split(/\s+/).map(w => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('\\s+');
  const m = new RegExp(esc).exec(text);
  return m ? [m.index, m.index + m[0].length] : null;
}

/** 표시할 구절 목록: [{ start, end, ns: [편향 번호…] }] 겹치면 하나로 합친다 */
function biasMarks(text, flags) {
  const found = flags.map((f, i) => { const r = findQuote(text, f.quote); return r && { start: r[0], end: r[1], ns: [i + 1] }; })
    .filter(Boolean).sort((a, b) => a.start - b.start);
  const out = [];
  for (const r of found) {
    const prev = out.at(-1);
    if (prev && r.start < prev.end) { prev.end = Math.max(prev.end, r.end); prev.ns.push(...r.ns); }
    else out.push({ ...r });
  }
  return out;
}

const biasName = f => f.bias_label || THESIS_BIASES[f.bias] || '편향 표현';

/** 원문에 짚은 구절을 표시한 선정 논리 */
function ThesisText({ text, marks, flags, onMark }) {
  if (!marks.length) return text;
  const nodes = [];
  let at = 0;
  marks.forEach(r => {
    if (r.start > at) nodes.push(text.slice(at, r.start));
    const names = r.ns.map(n => biasName(flags[n - 1])).join(', ');
    nodes.push(html`<mark class="asm-bias-mark" id=${'bias-mark-' + r.ns[0]} title=${`${names} · 눌러서 이유 보기`}
      role="button" tabindex="0" onClick=${() => onMark(r.ns[0])}
      onKeyDown=${e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onMark(r.ns[0]); } }}>${text.slice(r.start, r.end)}${r.ns.map(n => html`<span class="asm-bias-n num" aria-hidden="true">${n}</span>`)}</mark>`);
    at = r.end;
  });
  if (at < text.length) nodes.push(text.slice(at));
  return nodes;
}

/** 담당자가 쓴 선정 논리의 편향 점검: 짚은 표현마다 편향 이름, 인용, 이유, 담당자가 답해 볼 질문 */
function BiasCheck({ flags, marks, onQuote }) {
  const located = new Set(marks.flatMap(r => r.ns));
  return html`
    <section class="asm-bias" aria-label="선정 논리 편향 점검">
      <div class="asm-bias-hd">
        <h3 class="asm-source-title"><${Icon} name="scanCheck" />선정 논리 편향 점검
          ${flags.length > 0 && html`<span class="asm-source-sub num">${flags.length}건</span>`}</h3>
        <${AgentTag} agent="decomposer" class="asm-bias-by" />
      </div>
      ${flags.length ? html`
        <p class="asm-bias-lead">판단을 한쪽으로 기울게 할 수 있는 표현을 짚었습니다. 표시한 구절을 다시 읽고 질문에 답해 보십시오.</p>
        <ol class=${cx('asm-bias-list', flags.length > 1 && 'is-multi')}>${flags.map((f, i) => html`
          <li class="asm-bias-item" id=${'bias-' + (i + 1)} key=${i}>
            <div class="asm-bias-top">
              <span class="asm-bias-badge num" aria-hidden="true">${i + 1}</span>
              <${Chip} tone="warn" class="asm-bias-chip">${biasName(f)}</${Chip}>
            </div>
            ${located.has(i + 1)
              ? html`<button type="button" class="asm-bias-quote" title="원문에서 이 구절 보기" onClick=${() => onQuote(i + 1)}>
                  <${Icon} name="quote" size=${14} /><span>${String(f.quote).trim()}</span></button>`
              : html`<p class="asm-bias-quote is-static"><${Icon} name="quote" size=${14} /><span>${String(f.quote).trim()}</span></p>`}
            ${f.why && html`<p class="asm-bias-why">${plain(f.why)}</p>`}
            ${f.question && html`<div class="asm-bias-q"><span class="asm-bias-q-cap">담당자가 답해 볼 질문</span><p>${plain(f.question)}</p></div>`}
          </li>`)}</ol>`
      : html`<p class="asm-bias-none"><${Icon} name="check" size=${14} />눈에 띄는 편향 표현이 없습니다.</p>`}
    </section>`;
}

/* ───────── 담당자가 입력한 선정 논리 ───────── */

/** 투자설명서 원문은 투자 목표·주요 투자전략까지만 보인다. 뒤의 주요 위험 설명(Principal Risks)은 제목과 맞지 않고 몇 쪽을 차지한다
 *  (Word 메모 report.py 와 같은 규칙: 위험 설명이 앞쪽 200자 안에서 시작하면 자르지 않는다). 반환: { text, cut(잘랐는지) } */
export function prospectusText(text) {
  const src = String(text || '');
  const m = /\b(?:Summary\s+of\s+(?:the\s+)?)?Principal\s+Risks\b/i.exec(src);
  return m && m.index > 200 ? { text: src.slice(0, m.index).trimEnd(), cut: true } : { text: src, cut: false };
}

/** 가정 문장에서 투자설명서 영문 인용을 떼어 낸다: 한국어 문장 + "영문 원문" (+ 덧붙인 말). 한국어 문장이 없거나 인용이 영문이 아니면 null.
 *  펀드 점검의 가정은 같은 영문 문장을 여러 가정이 되풀이해 인용한다. 화면은 한국어 문장을 보이고 원문은 '원문 보기' 안에 둔다. */
export function splitQuote(statement) {
  const src = String(statement || '');
  const m = /\s*"([^"]{24,})"\s*/.exec(src) || /\s*“([^“”]{24,})”\s*/.exec(src);
  if (!m) return null;
  const quote = m[1].trim();
  const latin = (quote.match(/[A-Za-z]/g) || []).length;
  if (latin < quote.length * 0.5) return null;                                   // 한국어 인용(예: 담당자 문장의 따옴표)은 그대로 둔다
  const text = `${src.slice(0, m.index)} ${src.slice(m.index + m[0].length)}`.replace(/\s+([.,)])/g, '$1').replace(/\s{2,}/g, ' ').trim();
  return /[가-힣]/.test(text) ? { text, quote } : null;
}

/** 실행 번호(20261111-081952-…) → "2026-11-11 08:19" */
const runTime = id => { const x = /^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})/.exec(String(id || '')); return x ? `${x[1]}-${x[2]}-${x[3]} ${x[4]}:${x[5]}` : ''; };
/** 서버가 적은 시각(2026-12-05T17:39:02+09:00) → "2026-12-05 17:39"(서버 현지 시각 그대로) */
const runTimeIso = iso => { const x = /^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})/.exec(String(iso || '')); return x ? `${x[1]} ${x[2]}` : ''; };

function Source({ m, ctx }) {
  const [open, setOpen] = useState(false);
  const thesis = String(m.thesis || '').trim();
  const flags = Array.isArray(m.thesisBiasFlags) ? m.thesisBiasFlags : null;     // null = 편향 점검을 하지 않은 예전 실행
  const marks = useMemo(() => (flags && thesis ? biasMarks(thesis, flags) : []), [thesis, flags]);
  // 펀드 모드에서 선정 논리를 비워 두면 투자설명서(497K, 없으면 485BPOS)의 투자 목표·전략 원문(영문)을 약속으로 쓴다.
  // 담당자가 입력한 글이 아니므로 그렇게 부르지 않고, 긴 영문은 처음 몇 줄만 보인다(Word 메모 report.py 와 같은 제목).
  const ts = m.thesisSource;
  const prospectus = m.mode === 'fund' && ts?.kind === 'prospectus';
  const heading = prospectus ? `투자설명서에 적힌 투자 목표·전략(${ts.form || '497K'})` : '담당자가 입력한 선정 논리';
  const shown = prospectus ? prospectusText(thesis) : { text: thesis, cut: false };      // 투자설명서는 주요 위험 설명 앞까지만
  const long = prospectus ? shown.text.split('\n').length > 4 || shown.text.length > 360 : thesis.split('\n').length > 10 || thesis.length > 700;
  const items = mandateItems(m.mandate);
  const n = m.assumptions.length;
  const listId = m.evidenceList.find(e => e.type === 'assumptions')?.id;
  const src = m.assumptionsSource;
  const confirmed = src?.kind === 'confirmed';
  const fromRun = confirmed && src.fromRun && src.fromRun !== m.id && canOpenRun(src.fromRun, ctx.runs) ? src.fromRun : null;
  const staff = confirmed ? src.staff : null;               // 담당자가 가정 점검 화면에서 기준을 확인·확정한 점검
  const lines = staffLines(staff, m.assumptionById);
  // 원문 속 구절 → 아래 편향 항목, 편향 항목의 인용 → 원문 속 구절(접혀 있으면 펼친 뒤)
  const toItem = k => flash('bias-' + k);
  const toMark = k => { if (long && !open) { setOpen(true); setTimeout(() => flash('bias-mark-' + k), 60); } else flash('bias-mark-' + k); };
  return html`
    <section class=${cx('asm-source card', flags && 'has-bias')} aria-label=${heading}>
      <div class="asm-source-main">
        <h2 class="asm-source-title"><${Icon} name=${prospectus ? 'doc' : 'user'} />${heading}${demoThesis(m, ctx.runs) && html`<span class="asm-source-sub is-demo">${DEMO_THESIS_PILL}</span>`}</h2>
        ${prospectus && html`<p class="asm-source-from">
          <span>${ts.filing_date ? `${ts.filing_date} 제출 · ` : ''}담당자가 선정 논리를 비워 두어 펀드가 공시한 원문(영문)을 약속으로 점검했습니다.</span>
          ${/^https:\/\/www\.sec\.gov\//.test(ts.source_url || '') && html`<a class="asm-source-link" href=${ts.source_url} target="_blank" rel="noopener noreferrer">SEC EDGAR 원문<${Icon} name="arrowUpRight" size=${12} /></a>`}
        </p>`}
        ${thesis
          ? html`<p class=${cx('asm-thesis', prospectus && 'is-filing', long && !open && 'is-clamped')} lang=${prospectus ? 'en' : undefined}><${ThesisText} text=${shown.text} marks=${shown.cut ? marks.filter(r => r.end <= shown.text.length) : marks} flags=${flags || []} onMark=${toItem} /></p>
            ${shown.cut && (open || !long) && html`<p class="asm-source-cut">이하 주요 위험 설명은 싣지 않았습니다. 전문은 SEC EDGAR 원문에 있습니다.</p>`}`
          : html`<p class="asm-thesis faint">입력된 선정 논리가 없습니다.</p>`}
        ${long && html`<button type="button" class="asm-more" aria-expanded=${open} onClick=${() => setOpen(o => !o)}>
          ${open ? '접기' : '전체 보기'}<${Icon} name="chevronDown" class=${open ? 'is-up' : ''} /></button>`}
      </div>
      ${flags && thesis && html`<div class="asm-source-bias"><${BiasCheck} flags=${flags} marks=${marks} onQuote=${toMark} /></div>`}
      <div class="asm-source-side">
        <h3 class="asm-source-title"><${Icon} name="shield" />위탁 가이드라인<span class="asm-source-sub">계좌 기준</span></h3>
        ${items.length
          ? html`<dl class="asm-mandate">${items.map(it => html`<div><dt>${it.label}</dt><dd class="num">${it.value}</dd></div>`)}</dl>`
          : html`<p class="asm-source-note">입력된 위탁 가이드라인이 없습니다.</p>`}
        ${items.length > 0 && html`<p class="asm-source-note">${m.mode === 'fund' ? 'N-PORT는 이 펀드 한 개의 분기말 자료입니다. 위탁 계좌 기준은 수탁 자료로 확인해야 합니다.'
          : m.mode === 'account' ? '수치는 올린 계좌 보유내역 파일의 이 계좌 한 개 값입니다. 13F(운용사 전체) 수치가 아니며, 파일이 수탁은행 원장과 같은지는 이 점검이 확인하지 않았습니다.'
          : '13F는 운용사 전체 계좌를 합친 자료여서 운용사 전체 수준만 보여 줍니다. 위탁 계좌 기준은 수탁 자료로 확인해야 합니다.'}</p>`}
        <p class="asm-source-note">${n > 0
          ? staff
            ? html`담당자${staff.reviewer ? `(${staff.reviewer})` : ''}가 기준을 확인해 확정한 가정 <b class="num">${n}개</b>로 점검했습니다.${listId && html` <${EvidenceRefs} ids=${[listId]} ctx=${ctx} label="" />`}
                ${staff.at && html`<span class="asm-staff-when num">${runTimeIso(staff.at)} 확정</span>`}
                ${fromRun && html`<a class="asm-source-link" href=${`#/runs/${fromRun}/assumptions`}>${runTime(fromRun) ? `${runTime(fromRun)} 점검에서 확정` : '확정한 점검 보기'}<${Icon} name="arrowRight" size=${12} /></a>`}`
          : confirmed
            ? html`앞선 점검에서 담당자가 확정한 가정 <b class="num">${n}개</b>를 그대로 점검했습니다.${listId && html` <${EvidenceRefs} ids=${[listId]} ctx=${ctx} label="" />`}
                ${fromRun && html`<a class="asm-source-link" href=${`#/runs/${fromRun}/assumptions`}>${runTime(fromRun) ? `${runTime(fromRun)} 점검의 가정` : '확정한 점검 보기'}<${Icon} name="arrowRight" size=${12} /></a>`}`
            : html`이 내용을 가정 <b class="num">${n}개</b>로 나눴습니다.${listId && html` <${EvidenceRefs} ids=${[listId]} ctx=${ctx} label="" />`}`
          : m.running ? '이 내용을 점검할 수 있는 가정으로 나누는 중입니다.' : '이 실행에는 나눈 가정이 없습니다.'}</p>
        ${staff && (lines.changes.length > 0 || lines.excluded.length > 0) && html`<div class="asm-staff">
          ${lines.changes.length > 0 && html`<div class="asm-staff-k">담당자가 바꾼 값</div>
            <ul class="asm-staff-list">${lines.changes.map(c => html`<li key=${c.id + c.before}><span class="asm-staff-id">${c.id}</span>
              <span class="asm-staff-name">${c.label}</span><span class="asm-staff-move num">${c.before}<${Icon} name="arrowRight" size=${11} />${c.after}</span></li>`)}</ul>`}
          ${lines.excluded.length > 0 && html`<div class="asm-staff-k">담당자가 뺀 가정</div>
            <ul class="asm-staff-list">${lines.excluded.map(x => html`<li key=${x.id}><span class="asm-staff-id">${x.id}</span><span class="asm-staff-name">${x.label}</span></li>`)}</ul>`}
        </div>`}
        ${staff && staff.known && !lines.changes.length && !lines.excluded.length && html`<p class="asm-source-note">고치기 전 가정과 값이 같습니다. 담당자가 기준을 그대로 확정했습니다.</p>`}
      </div>
    </section>`;
}

/* ───────── 요약·필터·정렬 ───────── */

const Pill = ({ label, tone, count, active, disabled, onPick }) => html`
  <button type="button" class=${cx('asm-pill', tone && 'tone-' + tone, active && 'is-active')} aria-pressed=${active} disabled=${disabled} onClick=${onPick}>
    ${tone && html`<span class="dot"></span>`}${label}<span class="asm-pill-n num">${count}</span></button>`;

function Toolbar({ m, filter, setFilter, sort, setSort, differ }) {
  const total = m.assumptions.length;
  const judged = ASSUMPTION_STATUS_ORDER.reduce((s, k) => s + (m.counts[k] || 0), 0);
  const segs = ASSUMPTION_STATUS_ORDER.map(k => ({ label: ASSUMPTION_STATUS[k].label, value: m.counts[k] || 0, tone: ASSUMPTION_STATUS[k].tone }));
  return html`
    <div class="asm-bar">
      <div class="asm-dist" aria-hidden=${judged ? undefined : 'true'}>
        ${judged ? html`<${SegmentBar} segments=${segs} legend=${false} height=${6} />` : html`<div class="asm-dist-empty"></div>`}
      </div>
      <div class="asm-tools">
        <div class="asm-pills" role="group" aria-label="최종 판정으로 걸러 보기">
          <${Pill} label="전체" count=${total} active=${filter === 'ALL'} onPick=${() => setFilter('ALL')} />
          ${ASSUMPTION_STATUS_ORDER.map(k => html`<${Pill} key=${k} label=${ASSUMPTION_STATUS[k].label} tone=${ASSUMPTION_STATUS[k].tone}
            count=${m.counts[k] || 0} active=${filter === k} disabled=${!m.counts[k] && filter !== k} onPick=${() => setFilter(k)} />`)}
        </div>
        <div class="asm-sort">
          <span class="asm-sort-label">정렬</span>
          <${Segmented} label="정렬 기준" size="sm" value=${sort} onChange=${setSort} options=${Object.entries(SORTS).map(([key, s]) => ({ key, label: s.label }))} />
        </div>
      </div>
      <p class="asm-legend">
        <span><b>수치 점검</b>은 코드가 ${m.mode === 'account' ? '올린 계좌 파일의 수치(이 계좌 한 개)' : `공시 수치(${m.mode === 'fund' ? '이 펀드의 N-PORT' : '운용사 전체'})`}를 가정의 기준과 비교한 결과이고, <b>최종 판정</b>은 에이전트가 조사와 반대 측 검증을 거쳐 내린 결론입니다.</span>
        ${differ > 0 && html`<span class="asm-legend-differ"><${Icon} name="split" size=${13} />둘이 다른 가정 <b class="num">${differ}개</b></span>`}
        ${!judged && m.running && html`<span class="asm-legend-differ"><span class="dot dot-live tone-info"></span>최종 판정은 조사가 끝나면 채워집니다</span>`}
      </p>
    </div>`;
}

/* ───────── 가정 한 줄 ───────── */

const Importance = ({ n }) => !isNum(n) ? null : html`
  <span class="asm-imp" role="img" aria-label=${`중요도 5단계 중 ${n}`} title=${`중요도 ${n} / 5`}>
    <span class="asm-imp-label">중요도</span>
    <span class="asm-imp-pips">${[1, 2, 3, 4, 5].map(i => html`<i class=${i <= n ? 'is-on' : ''}></i>`)}</span>
  </span>`;

const ZoneHead = ({ title, by, children }) => html`
  <div class="asm-zone-hd"><span class="asm-cap">${title}</span>${children}<span class="asm-by">${by}</span></div>`;

const QuestionsLink = ({ n, a, ctx, strong }) => html`
  <button type="button" class=${cx('asm-link', strong && 'is-strong')} onClick=${() => ctx.setTab('questions', n > 0 ? 'q-' + a.id : undefined)}>
    <${Icon} name="help" size=${14} />${n > 0 ? html`관련 추가 질의 <span class="num">${n}건</span>` : '추가 질의 보기'}<${Icon} name="arrowRight" size=${14} /></button>`;

/** 이 가정을 깨는 관측(반증 조건)과, 그것을 무엇으로 판정하는지 */
function Falsifier({ a, mode }) {
  const text = plain(a.falsifier || '').trim();
  if (!text) return null;
  const by = falsifiableBy(a.falsifiable_by, mode);
  return html`
    <div class="asm-fals">
      <div class="asm-fals-cap"><${Icon} name="eye" size=${13} />이 가정을 깨는 관측</div>
      <p class="asm-fals-text">${text}</p>
      ${by && html`<span class=${'asm-fals-by is-' + a.falsifiable_by} title=${by.long}><${Icon} name=${by.icon} size=${12} />${by.label}</span>`}
    </div>`;
}

/** 분기 추이를 막대에 맞게: 기준을 벗어난 분기는 붉게 */
function trendView(a, t) {
  let breaches = 0, known = 0;
  const items = t.points.map(p => {
    const ok = passes(a, p.value);
    if (ok != null) known += 1;
    if (ok === false) breaches += 1;
    return { label: periodShort(p.period), title: periodLabel(p.period), value: p.value, tone: ok === false ? 'bad' : 'neutral', note: ok === false ? '기준 이탈' : ok ? '기준 충족' : '' };
  });
  return { items, mark: trendMark(a), n: items.length, breaches, judged: known === items.length,
    range: `${periodLabel(t.points[0].period)}부터 ${periodLabel(t.points.at(-1).period)}까지` };
}

function Trend({ a, v }) {
  return html`
    <div class="asm-trend">
      <div class="asm-trend-hd">
        <span title=${v.range}>최근 ${v.n}개 분기</span>
        ${v.mark && html`<${ChartKey} band=${Boolean(v.mark.band)}>${v.mark.key}<//>`}
      </div>
      <${BarSeries} items=${v.items} height=${76} valueLabels=${false} format=${x => fmt(a, x)} threshold=${v.mark?.line} band=${v.mark?.band} />
    </div>`;
}

/** 수치 점검: 코드가 계산한 값, 기준, 기준 대비 위치, 분기 추이 */
function MeasureZone({ a, m, ctx, checksId, questions }) {
  const c = a.check;
  if (!a.measurable) {
    // 예전 실행은 문장 앞에 "운용사 질의서:" 같은 머리말이 붙어 있다. 바로 아래에 추가 질의로 가는 단추가 있으므로 뗀다.
    const need = plain(a.evidence_needed).replace(/^\s*추가\s*질의\s*[:：]\s*/, '').trim();
    return html`
      <div class="asm-measure is-qual">
        <${ZoneHead} title="수치 점검" by="코드 계산"><${Chip} def=${checkStatus('NOT_MEASURABLE', m.mode)} dot /><//>
        <p class="asm-qual-lead">${m.mode === 'account' ? '이번 점검의 자료에는 이 가정을 잴 수 있는 수치가 없습니다. 운용사에 직접 확인해야 합니다.'
          : '공개 공시에는 이 가정을 잴 수 있는 수치가 없습니다. 운용사에 직접 확인해야 합니다.'}</p>
        ${need && html`<div class="asm-need"><div class="asm-need-cap">확인이 필요한 것</div><p>${need}</p></div>`}
        ${m.running && !m.ddq.length
          ? html`<p class="asm-pending-note">점검이 끝나면 운용사에 물을 추가 질의가 정리됩니다.</p>`
          : html`<${QuestionsLink} n=${questions} a=${a} ctx=${ctx} strong />`}
      </div>`;
  }
  const def = c ? checkStatus(c.status, m.mode) : null;
  const hasValue = Boolean(c) && c.value != null && c.status !== 'NOT_MEASURABLE';
  const pending = !c && m.running;
  const text = measureTexts(a, c?.value);             // 측정값과 기준을 같은 자릿수로(20.01% 대 20.00% 이하)
  // 서버가 화면용 문구를 주면 그것을 쓴다(측정값·기준·지표 이름). 예전 실행은 화면에서 만든다.
  const valueText = hasValue && c.value_text && c.value_text !== '측정 불가' ? c.value_text : text.value;
  const crit = c?.criterion_text || text.criterion;
  const [name, qual] = splitName(c?.metric_label || (a.metricDef ? a.metricLabel : '측정 지표'));
  const help = a.metricDef?.help || definitionText(c?.metric_definition);
  const tone = c?.status === 'FAIL' ? 'bad' : c?.status === 'PASS' ? 'good' : 'neutral';
  const canBullet = BULLET_UNITS.has(a.metricDef?.unit) && ['<=', '>=', '<', '>', 'between'].includes(a.operator)
    && isNum(a.threshold) && (a.operator !== 'between' || isNum(a.threshold_high));
  const series = trendSeries(m, a);
  const trend = series ? trendView(a, series) : null;
  const expectTrend = pending && TREND_KEYS.includes(a.metric);
  const from = sourceOf(m, a);
  // 계산 근거: 이 지표를 잰 자료(분기 비교, Form ADV, 보유 기간…)가 있으면 그것을, 없으면(예전 실행) 수치 점검 자료를
  const direct = hasValue ? (Array.isArray(c.evidence_ids) && c.evidence_ids.length ? c.evidence_ids : [checksId]) : [];
  const refs = [...new Set([...direct, series?.evidenceId].filter(Boolean))];
  return html`
    <div class="asm-measure">
      <${ZoneHead} title="수치 점검" by="코드 계산">
        ${def ? html`<${Chip} def=${def} dot />` : html`<${Chip} tone="neutral" outline>${pending ? '계산 전' : '기록 없음'}</${Chip}>`}
      <//>
      <div class="asm-metric">
        <span class="asm-metric-name" title=${qual ? `${name}(${qual})` : name}>${name}${qual && html`<span class="asm-metric-q">${qual}</span>`}</span>
        ${help && html`<span class="asm-help" tabindex="0" role="img" aria-label=${help} title=${help}><${Icon} name="info" size=${13} /></span>`}
        ${hasValue && from && html`<span class="asm-metric-src">${from}</span>`}
      </div>
      <div class="asm-value-row">
        ${hasValue ? html`<span class=${cx('asm-value num', WORD_UNITS.has(a.metricDef?.unit) && 'is-word')}>${valueText}</span>`
          : pending ? html`<span class="asm-value-wait"><${Skeleton} w=${104} h=${28} /></span>`
          : html`<span class="asm-value is-empty">${DASH}</span>`}
        ${crit && html`<span class="asm-crit"><span class="asm-crit-k">기준</span><span class="num">${crit}</span>${a.threshold_origin === 'confirmed'
          ? html`<span class="asm-crit-own is-staff" tabindex="0" title="담당자가 가정 점검 화면에서 확인해 확정한 기준입니다.">담당자 확정</span>`
          : a.threshold_proposed && html`<span class="asm-crit-own" tabindex="0"
          title="선정 논리·가이드라인에 수치가 없어 에이전트가 제안한 기준입니다. 아래 '기준 확인·확정'에서 담당자가 확인해 확정합니다.">에이전트 제안</span>`}</span>`}
        ${hasValue && c.near_threshold && html`<span class="asm-crit-own asm-near" tabindex="0"
          title=${m.mode === 'account' ? '측정값이 기준의 ±5% 안입니다. 분기말 한 시점의 값이고 올린 파일이 수탁은행 원장과 같은지 확인하지 않았으므로, 이 정도 차이로는 훼손으로 판정하지 않고 다음 기준일 값이나 수탁은행 원장으로 확인합니다.'
            : '측정값이 기준의 ±5% 안입니다. 분기말 한 시점의 값이고 13F 지표는 추정치라 이 정도 차이로는 훼손으로 판정하지 않고, 다음 분기 값이나 위탁 계좌 자료로 확인합니다.'}>기준 경계</span>`}
      </div>
      ${canBullet && (hasValue
        ? html`<div class="asm-bullet"><${BulletBar} value=${c.value} threshold=${a.threshold} thresholdHigh=${a.threshold_high}
            operator=${a.operator} tone=${tone} format=${v => fmt(a, v)} width=${280} /></div>`
        : pending ? html`<div class="asm-bullet is-wait"><${Skeleton} h=${8} /></div>` : null)}
      ${c?.companion && html`<${Companion} v=${c.companion} />`}
      ${pending && html`<p class="asm-pending-note">${m.mode === 'account' ? '계좌 보유내역을 조회하면 값이 채워집니다.' : '공시를 조회하면 값이 채워집니다.'}</p>`}
      ${!c && !m.running && html`<p class="asm-pending-note">이 실행에는 수치 점검 기록이 없습니다.</p>`}
      ${c && !hasValue && html`<p class="asm-pending-note">${m.mode === 'account'
        ? (typeof c.note === 'string' && /[가-힣]/.test(c.note) ? `이번 점검에서는 이 지표를 재지 못했습니다(${c.note}).` : '이번 점검의 자료로는 이 지표를 계산할 수 없습니다.')
        : '이번 점검에서는 이 지표를 계산할 공시 자료를 찾지 못했습니다.'}</p>`}
      ${trend ? html`<${Trend} a=${a} v=${trend} />` : expectTrend ? html`<div class="asm-trend is-wait"><${Skeleton} h=${76} /></div>` : null}
      ${(refs.length > 0 || trend?.judged) && html`<div class="asm-zone-ft">
        ${trend?.judged && html`<span class="asm-trend-note">${trend.breaches
          ? html`<span class="dot tone-bad"></span>${trend.n}개 분기 중 <b class="num">${trend.breaches}개</b> 분기 기준 이탈`
          : html`<span class="dot tone-good"></span>${trend.n}개 분기 모두 기준 충족`}</span>`}
        <${EvidenceRefs} ids=${refs} ctx=${ctx} label=${trend?.judged ? '' : '계산 근거'} />
      </div>`}
    </div>`;
}

/** 보조 지표: 연 1회 갱신되는 지표(Form ADV 운용자산) 옆에 코드가 함께 잰 13F 최근 4개 분기 누적 순매매 비율 */
function Companion({ v }) {
  const span = v.period_start && v.period_end ? `${v.period_start} ~ ${v.period_end}` : '';
  const rule = '−15% 이하이면 유지로 판정하지 않음';
  return html`
    <div class=${cx('asm-companion', v.level && 'is-flag')}>
      <div class="asm-companion-hd">
        <span class="asm-companion-k">함께 본 지표</span>
        <span class="asm-companion-name">${v.metric_label}</span>
      </div>
      <div class="asm-companion-row">
        <span class="asm-companion-v num">${v.value_text}</span>
        ${v.level
          ? html`<span class="asm-crit-own asm-near" tabindex="0"
              title="13F 기준 최근 4개 분기 누적 순매도가 주식 보유액의 15% 이상이면, Form ADV 값이 기준 안이어도 이 가정을 유지로 판정하지 않습니다.">${rule}</span>`
          : html`<span class="asm-companion-c">${rule}</span>`}
      </div>
      ${span && html`<div class="asm-companion-c num">${span}</div>`}
      <p class="asm-companion-note">Form ADV의 운용자산은 보통 1년에 한 번 갱신됩니다. 분기마다 나오는 13F의 순매매를 함께 봅니다. 13F 순매도는 고객 자금 유출과 같은 말이 아니므로 위탁 계좌 자금 흐름으로 확인합니다.</p>
    </div>`;
}

/** 최종 판정: 에이전트의 결론, 요약, 근거 */
function FinalZone({ a, m, ctx, richCtx, questions }) {
  const f = a.final;
  const def = f ? ASSUMPTION_STATUS[f.status] : null;
  const note = insight(a, m.mode);
  // 예전 실행의 글에는 '(null)' 같은 프로그램 값이 섞여 있다(새 실행은 쓰지 않는다)
  const summary = String(f?.summary || '').replace(/\s*\((?:null|none|undefined|nan)\)/gi, '');
  return html`
    <div class="asm-final">
      <${ZoneHead} title="최종 판정" by="에이전트 조사 · 반대 측 검증">
        ${def ? html`<${Chip} def=${def} dot lg />` : html`<${Chip} tone="neutral" outline lg>${f ? '분류 없음' : m.running ? '판정 전' : '판정 없음'}</${Chip}>`}
      <//>
      ${note && html`<p class="asm-insight"><${Icon} name="split" size=${14} /><span>${note}</span></p>`}
      ${f ? html`
          ${summary && html`<${Rich} text=${summary} ctx=${richCtx} class="asm-summary" />`}
          <div class="asm-zone-ft">
            <${EvidenceRefs} ids=${f.evidence_ids} text=${summary} ctx=${ctx} />
            ${a.measurable && questions > 0 && html`<${QuestionsLink} n=${questions} a=${a} ctx=${ctx} />`}
          </div>`
        : m.running ? html`
          <div class="asm-final-wait" aria-hidden="true"><${Skeleton} h=${12} /><${Skeleton} h=${12} /><${Skeleton} w="62%" h=${12} /></div>
          <p class="asm-pending-note">조사와 반대 측 검증이 끝나면 판정과 근거가 채워집니다.</p>`
        : html`<p class="asm-pending-note">실행이 끝까지 진행되지 않아 최종 판정이 없습니다.</p>`}
    </div>`;
}

/** 투자설명서 영문 인용: 한국어 문장 아래 '원문 보기'로 접어 둔다 */
const QuoteToggle = ({ quote }) => html`
  <details class="asm-quote">
    <summary><${Icon} name="chevronRight" size=${12} />원문 보기</summary>
    <p lang="en">${quote}</p>
  </details>`;

function Row({ a, m, ctx, richCtx, checksId }) {
  const questions = m.ddq.filter(q => q.assumption_id === a.id).length;
  const split = splitQuote(plain(a.statement));                 // 펀드 점검: 한국어 문장과 투자설명서 영문 인용을 나눈다
  const statement = split ? split.text : plain(a.statement);
  // 예전 실행은 짧은 이름이 없어 문장 앞부분을 잘라 쓴다. 그럴 때는 문장 자체를 제목으로 쓴다.
  // 모르는 지표면 모델이 지표 코드값을 이름으로 넣는다. 그때도 문장을 제목으로 쓴다.
  const cut = /…$/.test(a.label || '') && statement.startsWith(a.label.slice(0, -1));
  const useStatement = statement && (cut || !a.label || (!a.metricDef && a.label === a.metric));
  return html`
    <article class="asm-row card" id=${'asm-' + a.id} aria-label=${`가정 ${useStatement ? statement : a.label}`}>
      <div class="asm-id">
        <div class="asm-zone-hd"><span class="asm-no">${a.id}</span><${Importance} n=${a.importance} /></div>
        ${useStatement ? html`<h3 class="asm-title is-long">${statement}</h3>`
          : html`<h3 class="asm-title">${a.label}</h3>${statement && html`<p class="asm-statement">${statement}</p>`}`}
        ${split && html`<${QuoteToggle} quote=${split.quote} />`}
        <${Falsifier} a=${a} mode=${m.mode} />
      </div>
      <${MeasureZone} a=${a} m=${m} ctx=${ctx} checksId=${checksId} questions=${questions} />
      <${FinalZone} a=${a} m=${m} ctx=${ctx} richCtx=${richCtx} questions=${questions} />
    </article>`;
}

/* ───────── 기준 확인·확정 ───────── */

/** 숫자 칸: 단위가 칸 안 오른쪽에 붙는다(%·개·일·분기) */
const NumField = ({ id, value, unit, label, error, onInput }) => html`
  <span class=${cx('cf-num', error && 'is-bad')}>
    <input class="input num" id=${id} type="text" inputmode="decimal" autocomplete="off" spellcheck="false" value=${value}
      aria-label=${label} aria-invalid=${error ? 'true' : undefined} onInput=${e => onInput(e.target.value)} />
    <span class="cf-unit" aria-hidden="true">${unit.suffix}</span>
  </span>`;

/** 중요도 1~5: 처음 값에는 작은 점을 찍어 바꾼 것을 알아보게 한다 */
const ImportancePick = ({ id, value, was, onPick, disabled }) => html`
  <div class="cf-imp" role="radiogroup" aria-label=${`${id} 중요도`}>
    ${[1, 2, 3, 4, 5].map(n => html`<button type="button" key=${n} role="radio" aria-checked=${value === n ? 'true' : 'false'} disabled=${disabled}
      class=${cx('cf-imp-btn num', value === n && 'is-on', was === n && 'is-was')} title=${was === n ? `처음 값 ${n}` : undefined}
      onClick=${() => onPick(n)}>${n}</button>`)}
  </div>`;

function ConfirmRow({ r, d, set }) {
  const { a, kind, unit } = r;
  const changed = r.changed.threshold || r.changed.importance;
  const origin = originWord(a);
  const op = a.operator;
  return html`
    <li class=${cx('cf-row', changed && 'is-changed', !r.include && 'is-off')} key=${a.id}>
      <div class="cf-asm">
        <span class="cf-no">${a.id}</span>
        <div class="cf-asm-text">
          <span class="cf-name" title=${plain(a.statement)}>${a.label}</span>
          <span class="cf-meta">${a.metricDef ? a.metricLabel : ''}${origin && html`<span class=${cx('cf-origin', origin === '에이전트 제안' && 'is-agent', origin === '담당자 확정' && 'is-staff')}>${origin}</span>`}</span>
        </div>
      </div>
      <div class="cf-crit">
        ${kind === 'number' ? html`
          <div class="cf-crit-in">
            <${NumField} id=${'cf-lo-' + a.id} value=${d.lo} unit=${unit} label=${`${a.id} ${op === 'between' ? '하한' : '기준값'}`} error=${r.errors.lo}
              onInput=${v => set(a.id, { lo: v })} />
            ${op === 'between' ? html`<span class="cf-tilde" aria-hidden="true">~</span>
              <${NumField} id=${'cf-hi-' + a.id} value=${d.hi} unit=${unit} label=${`${a.id} 상한`} error=${r.errors.hi} onInput=${v => set(a.id, { hi: v })} />`
              : html`<span class="cf-op">${OP_WORDS[op]}</span>`}
          </div>`
          : html`<div class="cf-crit-in"><span class="cf-fixed">${r.before || DASH}</span></div>
            <p class="cf-hint">조건으로 정한 기준이라 값은 고치지 않습니다.</p>`}
        ${(r.errors.lo || r.errors.hi) && html`<p class="cf-err" role="alert"><${Icon} name="alert" size=${12} />${r.errors.lo || r.errors.hi}</p>`}
        ${r.changed.threshold && html`<p class="cf-was num">처음 값 ${r.before}<${Icon} name="arrowRight" size=${11} /><b>${r.after}</b></p>`}
      </div>
      <div class="cf-imp-cell">
        <${ImportancePick} id=${a.id} value=${r.importance} was=${a.importance} disabled=${!r.include} onPick=${n => set(a.id, { importance: n })} />
        ${r.changed.importance && html`<p class="cf-was num">처음 값 ${a.importance}<${Icon} name="arrowRight" size=${11} /><b>${r.importance}</b></p>`}
      </div>
      <div class="cf-inc">
        <button type="button" role="switch" aria-checked=${r.include ? 'true' : 'false'} class=${cx('cf-switch', r.include && 'is-on')}
          aria-label=${`${a.id} 점검에 넣기`} onClick=${() => set(a.id, { include: !r.include })}><span class="cf-switch-knob"></span></button>
        <span class="cf-inc-k">${r.include ? '넣음' : '뺌'}</span>
      </div>
    </li>`;
}

function Confirm({ m, ctx }) {
  const list = m.assumptions || [];
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState(() => initialDraft(list));
  const [name, setName] = useState(ctx.reviewer || '');
  const [code, setCode] = useState('');
  const [codeAsked, setCodeAsked] = useState(false);
  const [codeErr, setCodeErr] = useState(null);
  const [busy, setBusy] = useState(false);
  const [fail, setFail] = useState(null);
  useEffect(() => { setDraft(initialDraft(list)); setFail(null); setOpen(false); }, [m.id]);
  const rv = useMemo(() => reviewDraft(list, draft), [list, draft]);
  const editable = rv.rows.filter(r => r.kind !== 'qual');
  const qual = rv.rows.filter(r => r.kind === 'qual');
  const numeric = rv.rows.filter(r => r.kind === 'number').length;
  const proposed = list.filter(a => a.threshold_proposed).length;
  const staff = m.assumptionsSource?.kind === 'confirmed' ? m.assumptionsSource.staff : null;
  const pub = ctx.limits?.public === true ? ctx.limits : null;   // 공개 주소일 때만(로컬 주소는 제한이 없다)
  const left = runsLeft(pub);
  const needCode = Boolean(pub?.code_required) || codeAsked;
  const criteriaChanged = rv.rows.some(r => r.changed.threshold) || rv.excluded > 0;
  const set = (id, patch) => { setDraft(d => ({ ...d, [id]: { ...(d[id] || {}), ...patch } })); setFail(null); };
  const reset = () => { setDraft(initialDraft(list)); setFail(null); };
  const target = m.mode === 'fund' ? '펀드' : m.mode === 'account' ? '계좌' : '운용사';

  const submit = async () => {
    if (busy) return;
    const bad = rv.rows.find(r => r.errors.lo || r.errors.hi);
    if (bad) { document.getElementById((bad.errors.lo ? 'cf-lo-' : 'cf-hi-') + bad.a.id)?.focus(); return; }
    if (!rv.included) return;
    setBusy(true); setFail(null); setCodeErr(null);
    const who = cleanReviewer(name);
    ctx.setReviewer?.(who);
    try {
      const started = await ctx.startRun(confirmRequest(m, rv, { reviewer: who }), needCode && code.trim() ? { code: code.trim() } : {});
      if (m.mode === 'account' && started?.run_id) rememberAccountRun(started.run_id, { label: m.account?.label });   // 목록에 나오지 않는 점검
      setOpen(false);
    } catch (ex) {
      const fx = startFailure(ex, { perIp: pub?.per_ip_limit ?? null });
      setFail(fx);
      if (fx.field === 'code') {                      // 접근 코드 칸을 보이고 짚는다
        setCodeAsked(true);
        setCodeErr(code.trim() ? '접근 코드가 맞지 않습니다. 다시 확인해 주십시오.' : '접근 코드를 적어 주십시오.');
        setTimeout(() => document.getElementById('cf-code')?.focus(), 40);
      }
      ctx.refreshRuns?.();
      if (ex?.status === 429 || ex?.status === 403) ctx.refreshLimits?.();   // 남은 실행 수·접근 코드 요구를 새로 받는다
    } finally { setBusy(false); }
  };

  const lead = staff
    ? `담당자가 확정한 기준으로 점검한 결과입니다. 기준을 다시 고쳐 확정하면 같은 ${target}${josa(target, '을')} 새로 점검합니다.`
    : proposed > 0
      ? html`수치 기준 <b class="num">${numeric}개</b> 가운데 <b class="num">${proposed}개</b>는 선정 논리·가이드라인에 수치가 없어 에이전트가 제안한 값입니다. 기준값과 중요도를 확인해 확정하면 확정한 기준으로 같은 ${target}${josa(target, '을')} 다시 점검합니다.`
      : `기준값과 중요도를 확인해 확정하면 확정한 기준으로 같은 ${target}${josa(target, '을')} 다시 점검합니다. 확정한 기준은 결과와 내보낸 파일에 '담당자 확정'으로 남습니다.`;
  const failTone = fail?.kind === 'busy' || fail?.kind === 'quota' ? 'warn' : 'bad';

  return html`
    <section class=${cx('cf card', open && 'is-open')} aria-label="기준 확인·확정" id="asm-confirm">
      <div class="cf-hd">
        <span class="cf-icon" aria-hidden="true"><${Icon} name="sliders" size=${16} /></span>
        <div class="cf-hd-text">
          <h3 class="cf-title">기준 확인·확정${proposed > 0 && !staff && html`<span class="cf-pending num">에이전트 제안 ${proposed}개</span>`}</h3>
          <p class="cf-lead">${lead}</p>
        </div>
        <button type="button" class=${cx('btn', open ? 'btn-ghost' : '')} aria-expanded=${open} aria-controls="cf-body" onClick=${() => setOpen(o => !o)}>
          ${open ? '접기' : '기준 확인하기'}<${Icon} name="chevronDown" class=${open ? 'is-up' : ''} /></button>
      </div>
      ${open && html`<div class="cf-body" id="cf-body">
        <div class="cf-cols" aria-hidden="true"><span>가정</span><span>기준</span><span>중요도</span><span>점검</span></div>
        <ul class="cf-list">${editable.map(r => html`<${ConfirmRow} key=${r.a.id} r=${r} d=${draft[r.a.id] || {}} set=${set} />`)}</ul>
        ${qual.length > 0 && html`<div class="cf-qual">
          <p class="cf-qual-hd"><${Icon} name="help" size=${13} /><span>${m.mode === 'account' ? '이번 자료로 잴 수 없는 가정' : '공시로 잴 수 없는 가정'} <b class="num">${qual.length}개</b>는 운용사에 확인할 항목이라 그대로 점검합니다.</span></p>
          <ul class="cf-qual-list">${qual.map(r => html`<li key=${r.a.id}><span class="cf-no">${r.a.id}</span><span class="cf-name">${r.a.label}</span>
            ${isNum(r.a.importance) && html`<span class="cf-qual-imp num">중요도 ${r.a.importance}</span>`}</li>`)}</ul>
        </div>`}
        <footer class="cf-foot">
          <div class="cf-sum">
            <span>점검할 가정 <b class="num">${rv.included}개</b></span>
            <span class="cf-sum-split">바꾼 값 <b class=${cx('num', rv.changed > 0 && 'is-on')}>${rv.changed}개</b></span>
            <span class="cf-sum-split">뺀 가정 <b class=${cx('num', rv.excluded > 0 && 'is-on')}>${rv.excluded}개</b></span>
            ${(rv.changed > 0 || rv.excluded > 0) && html`<button type="button" class="btn btn-ghost btn-sm cf-reset" onClick=${reset}><${Icon} name="refresh" size=${13} />처음 값으로</button>`}
          </div>
          ${criteriaChanged && html`<p class="cf-note"><${Icon} name="info" size=${14} /><span>기준값을 바꾸거나 가정을 빼면 새 점검은 이 점검과 기준이 달라 '지난 점검 대비'에서 권고와 가정 상태를 견주지 않습니다. 중요도만 바꾸면 그대로 견줍니다.</span></p>`}
          <div class="cf-fields">
            <label class="cf-field"><span class="cf-field-k">확정한 담당자</span>
              <input class="input" type="text" maxlength="40" value=${name} placeholder="이름 (선택)" autocomplete="name"
                onInput=${e => setName(e.target.value)} /></label>
            ${needCode && html`<label class="cf-field"><span class="cf-field-k">접근 코드</span>
              <input class="input" id="cf-code" type="password" value=${code} placeholder="운영자에게 받은 코드" autocomplete="off"
                aria-invalid=${codeErr ? 'true' : undefined} onInput=${e => { setCode(e.target.value); setCodeErr(null); setFail(null); }} />
              ${codeErr && html`<span class="cf-err" role="alert"><${Icon} name="alert" size=${12} />${codeErr}</span>`}</label>`}
          </div>
          ${fail && html`<div class=${cx('notice cf-fail', 'tone-' + failTone)} role="alert"><${Icon} name="alert" />
            <div>${fail.title && html`<p class="cf-fail-title">${fail.title}</p>`}<p>${fail.text}</p></div></div>`}
          <div class="cf-go">
            <p class="cf-go-note">같은 ${target}·선정 논리·위탁 가이드라인${m.asOf ? `·기준 시점(${m.asOf})` : ''}으로 새 점검을 시작합니다. 보통 3~5분 걸리고, 지금 결과는 그대로 남습니다.</p>
            <div class="cf-go-act">
              ${left !== null && html`<p class=${cx('nr-quota', left > 0 ? 'tone-good' : 'tone-warn')}><span class="dot" aria-hidden="true"></span><span>오늘 남은 실행 <b class="num">${left}회</b></span></p>`}
              <button type="button" class="btn btn-primary" onClick=${submit} disabled=${busy || rv.invalid > 0 || !rv.included || left === 0}
                aria-busy=${busy ? 'true' : undefined}>${busy ? '점검을 시작하는 중' : html`${confirmLabel(m)}<${Icon} name="arrowRight" />`}</button>
            </div>
          </div>
          ${ctx.PublicNotice && html`<${ctx.PublicNotice} limits=${ctx.limits} />`}
        </footer>
      </div>`}
    </section>`;
}

/* ───────── 화면 ───────── */

export function Assumptions({ m, ctx }) {
  const [filter, setFilter] = useState('ALL');
  const [sort, setSort] = useState('status');
  const list = m.assumptions || [];
  const rows = useMemo(
    () => list.filter(a => filter === 'ALL' || a.status === filter).sort(SORTS[sort].fn),
    [list, filter, sort]);
  const richCtx = useMemo(() => ({ onEvidence: ctx.openEvidence, assumptionById: m.assumptionById }), [ctx, m]);
  const checksId = m.evidenceList.filter(e => e.type === 'checks').at(-1)?.id || null;
  const differ = list.filter(a => insight(a, m.mode)).length;
  // 다른 화면에서 특정 가정을 가리키며 건너왔는데 지금 필터에 가려 있으면 필터를 푼다
  const target = /^asm-(.+)$/.exec(ctx.anchor?.id || '')?.[1];
  useEffect(() => {
    if (target && filter !== 'ALL' && m.assumptionById[target] && m.assumptionById[target].status !== filter) setFilter('ALL');
  }, [ctx.anchor?.seq]);

  return html`
    <div class="asm">
      <${Source} m=${m} ctx=${ctx} />
      ${!READONLY && !m.running && m.status === 'completed' && !m.blind && ctx.startRun && list.some(a => editKind(a) !== 'qual')
        && html`<${Confirm} m=${m} ctx=${ctx} />`}
      ${!list.length
        ? html`<div class="card"><${Empty} icon="scale" title=${m.running ? '가정을 나누는 중입니다' : '나눈 가정이 없습니다'}>
            ${m.running ? '선정 논리를 점검할 수 있는 가정으로 나누고 있습니다. 잠시 뒤 여기에 나타납니다.'
              : '이 실행에는 선정 논리를 나눈 가정이 기록되지 않았습니다.'}</${Empty}></div>`
        : html`
          <${Toolbar} m=${m} filter=${filter} setFilter=${setFilter} sort=${sort} setSort=${setSort} differ=${differ} />
          ${rows.length
            ? html`<div class="asm-list">${rows.map(a => html`<${Row} key=${a.id} a=${a} m=${m} ctx=${ctx} richCtx=${richCtx} checksId=${checksId} />`)}</div>`
            : html`<div class="card"><${Empty} icon="scale" title=${`'${ASSUMPTION_STATUS[filter]?.label || ''}' 상태인 가정이 없습니다`}>
                <button type="button" class="btn btn-sm" onClick=${() => setFilter('ALL')}>전체 보기</button></${Empty}></div>`}`}
    </div>`;
}
