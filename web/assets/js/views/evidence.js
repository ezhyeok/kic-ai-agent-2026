// 근거 자료: 색인(「근거 자료」 탭), 오른쪽 근거 서랍, 근거 종류별 전시.
// 원자료(JSON)는 화면에 그리지 않는다. 감사·재현용으로 파일 내려받기만 둔다.
import { html, cx, Component, useState, useEffect, useRef, useMemo } from '../lib.js';
import { Chip, Icon, Empty, Notice, Segmented, Skeleton } from '../ui.js';
import { BulletBar, BarSeries, SplitBar, WeightBar } from '../charts.js';
import {
  EVIDENCE_TYPES, CHECK_STATUS, METRICS, optionKind, metricShort,
  ADV_CLIENT_TYPES, ADV_ITEM11, ADV_OWNERSHIP, ADV_OWNERSHIP_F_HELP, ADV_ENTITY, advFilingTypeWord, FILING_REPORT_TYPES, AMENDMENT_TYPES, COMPOSITION_ROLES,
  NPORT_TYPE_LABELS, ACCOUNT_WORDING, ACCOUNT_SOURCE, checkStatus,
} from '../labels.js';
import {
  num, pct, pp, usd, usdExact, dateTime, dateOnly, metricValue, measureTexts, criterionText,
  issuerName, issuerFull, isNum, DASH, periodLabel, periodShort, periodRange, periodEnd,
} from '../format.js';
import { evidenceType } from '../model.js';
import { plain } from '../rich.js';
import { CompositionBody } from './composition.js';
import { Lineage } from './lineage.js';

/* ───────────────────────── 표기 도우미 ───────────────────────── */

const typeKey = e => String(e?.type || evidenceType(e) || 'other');                     // 서버가 준 종류 그대로(모르는 종류일 수 있다)
const typeOf = e => (EVIDENCE_TYPES[typeKey(e)] ? typeKey(e) : 'other');                // 이름을 아는 종류, 모르면 '근거 자료'
/** 펀드 모드: 같은 종류(filing, quarter_list)를 N-PORT 자료로 채운 근거 */
const isNport = e => {
  const d = e?.data || {};
  return /^NPORT/i.test(d.form || '') || /N-PORT/.test(`${d.deadline_rule || ''} ${e?.title || ''}`) || objs(d.quarters).some(q => /^NPORT/i.test(q.form || ''));
};
/** 계좌 파일 점검: 같은 종류(manager_search, quarter_list, filing)를 올린 계좌 보유내역 파일로 채운 근거(서버가 source_kind 를 적는다) */
const isAccount = e => e?.data?.source_kind === 'account_file';
const typeDef = e => (isNport(e) && NPORT_TYPE_LABELS[typeOf(e)] ? { ...EVIDENCE_TYPES[typeOf(e)], ...NPORT_TYPE_LABELS[typeOf(e)] }
  : isAccount(e) && ACCOUNT_WORDING.EVIDENCE_TYPES[typeOf(e)] ? { ...EVIDENCE_TYPES[typeOf(e)], ...ACCOUNT_WORDING.EVIDENCE_TYPES[typeOf(e)] }
  : EVIDENCE_TYPES[typeOf(e)] || { label: '근거 자료', source: '' });
const isHttp = u => /^https?:\/\//i.test(u || '');
const usdS = v => usd(v, { signed: true });
const bare = s => String(s).replace(/\s*달러$/, '');                 // 단위를 표 머리로 올릴 때
/** 표의 금액 칸: 1만 달러 이상은 "9.04억"·"2,462만"(머리에 '달러'), 그보다 작으면 "2,462달러"·"−14달러"·"0달러"(단위를 칸에 직접).
 *  같은 열의 다른 칸이 만·억으로 적혀 있어도 작은 값이 단위 없는 숫자로 보이지 않게 한다. signed 면 양수에 '+'. */
function moneyCell(v, { signed = false } = {}) {
  if (!isNum(v)) return DASH;
  const a = Math.abs(v);
  if (a >= 1e4) return bare(usd(v, { signed }));
  const sign = v < 0 ? '−' : signed && v > 0 ? '+' : '';
  return `${a === 0 ? '' : sign}${num(a, Number.isInteger(Math.round(a * 100) / 100) ? 0 : 2)}달러`;
}
const cnt = (v, unit = '개') => (isNum(v) ? `${num(v)}${unit}` : DASH);
const signedCnt = (v, unit = '개') => (!isNum(v) ? DASH : `${v < 0 ? '−' : '+'}${num(Math.abs(v))}${unit}`);
const list = v => (Array.isArray(v) ? v : []);
const objs = v => list(v).filter(x => x && typeof x === 'object');   // 객체 목록: 빈 칸이나 엉뚱한 값은 건너뛴다
const idNum = id => Number(String(id || '').replace(/\D/g, '')) || 0;
const metricName = k => metricShort(k);
/** 표·목록 칸의 종목·법인 이름(접미사까지), 툴팁(이름 + CUSIP) */
const fullName = raw => issuerFull(raw) || DASH;
const nameTip = row => [issuerFull(row?.issuer || row?.name), row?.cusip && 'CUSIP ' + row.cusip].filter(Boolean).join(' · ') || undefined;
const isQualitative = a => !a || a.metric === 'qualitative' || a.operator === 'none' || !METRICS[a.metric];

/** 분기말에서 제출일까지 걸린 날 수 */
function lagDays(period, filed) {
  const a = Date.parse(period), b = Date.parse(filed);
  return Number.isNaN(a) || Number.isNaN(b) ? null : Math.round((b - a) / 86400000);
}

/** 제출 기한 대비: −1 → "기한 1일 전", 0 → "기한 당일", 3 → "기한 3일 지연" */
const deadlineWord = d => (!isNum(d) ? DASH : d > 0 ? `기한 ${num(d)}일 지연` : d === 0 ? '기한 당일' : `기한 ${num(-d)}일 전`);
/** "2025-06-30" → "2025년 2분기말"(N-PORT 회계 분기말은 "2025년 7월말") */
const quarterEnd = periodEnd;
/** "1999-12" → "1999년 12월" */
const monthText = s => { const x = /^(\d{4})-(\d{2})/.exec(s || ''); return x ? `${x[1]}년 ${Number(x[2])}월` : ''; };
/** 억 달러 축(막대 값 표기) */
const eok = x => num(x / 1e8, Math.abs(x) >= 1e10 ? 0 : 1);

/* ───────────────────────── 제목·요약·인용 ───────────────────────── */

/** 이 근거가 다루는 두 분기(비교·종목 상세·수치 점검) */
function periodsOf(e, m) {
  const d = e?.data || {};
  if (d.period_old && d.period_new) return [d.period_old, d.period_new];
  for (const id of list(e?.derived_from)) {
    const p = m?.evidence?.[id]?.data;
    if (p?.period_old && p?.period_new && 'price_effect_usd' in p) return [p.period_old, p.period_new];
  }
  const found = String(e?.title || '').match(/\d{4}-\d{2}-\d{2}/g);
  return found && found.length >= 2 ? [found[0], found[1]] : null;
}

const rangeOf = (e, m) => { const p = periodsOf(e, m); return p ? periodRange(p[0], p[1]) : ''; };

/** 사람이 읽는 근거 제목 (종류별 규칙은 아래 EXHIBITS 표) */
export function evidenceTitle(e, m) {
  if (!e) return '';
  try { return exhibitOf(e).title(e, m) || UNKNOWN_EXHIBIT.title(e, m); } catch { return UNKNOWN_EXHIBIT.title(e, m); }
}

/** 근거의 핵심 사실 1~3개(짧은 문자열 배열) */
export function evidenceSummary(e, m) {
  if (!e) return [];
  try { return list(exhibitOf(e).facts(e, m)).filter(Boolean).slice(0, 3); } catch { return []; }
}

const shown = v => Math.round(v * 1000);                                // 화면 표기(소수 첫째 자리 %)와 같은 기준의 부호 판단

/** 기한을 넘겨 냈는지: 서버가 기한 대비 날짜(주말·공휴일 반영)를 주면 그것으로, 예전 실행은 분기말 후 45일로 판단한다 */
const isLate = q => (isNum(q?.days_past_deadline) ? q.days_past_deadline > 0 : isNum(q?.filing_lag_days) && q.filing_lag_days > 45);

function filingStats(quarters, n = 12) {
  const recent = quarters.slice().sort((a, b) => String(b.period).localeCompare(String(a.period))).slice(0, n);
  return {
    recent,
    late: recent.filter(isLate).length,
    amended: recent.filter(q => list(q.amendments).length > 0).length,
    byDeadline: recent.some(q => isNum(q.days_past_deadline)),
  };
}

/** 근거 번호 → 요약 보고서에서 이 근거를 인용한 곳 */
export function citationIndex(m) {
  const idx = {};
  const add = (id, place) => { (idx[id] ||= []).push(place); };
  for (const s of list(m?.topSignals)) {
    for (const id of new Set(list(s.evidenceIds))) add(id, { kind: 'signal', tab: 'brief', anchor: 'sig-' + s.id, key: 's' + s.id, text: plain(s.headline || s.title || '') });
  }
  for (const a of list(m?.assumptions)) {
    for (const id of new Set(list(a.final?.evidence_ids))) add(id, { kind: 'assumption', tab: 'assumptions', anchor: 'asm-' + a.id, key: 'a' + a.id, text: a.label, status: a.status, tip: a.statement });
  }
  list(m?.ddq).forEach((q, i) => {
    const anchor = q?.assumption_id && m?.assumptionById?.[q.assumption_id] ? 'q-' + q.assumption_id : undefined;
    for (const id of new Set(String(q?.reason || '').match(/\bE\d{1,3}\b/g) || [])) add(id, { kind: 'question', tab: 'questions', anchor, key: 'q' + i, text: plain(q.question || '') });
  });
  return idx;
}

function sourceLabel(e, m) {
  // 계좌 파일 점검: 올린 파일로 계산한 근거(분기 비교·추이·종목 상세)는 출처에 올린 파일을 함께 적는다
  if (m?.mode === 'account' && ACCOUNT_WORDING.EVIDENCE_TYPES[typeOf(e)]) return ACCOUNT_WORDING.EVIDENCE_TYPES[typeOf(e)].source;
  const src = typeDef(e).source || '';
  if (typeOf(e) === 'adv' && /월간/.test(e?.data?.source || '') && !e?.synthetic) return 'SEC 월간 투자자문사 자료';
  if (e?.synthetic && /SEC/.test(src)) return m?.sourceName || '가상 데이터(개발용)';
  return src;
}

/** 근거 계보(lineage.js)가 쓰는 이름: 종류 이름, 출처, 같은 종류의 원문을 묶는 열쇠(13F와 N-PORT 는 따로) */
export const evidenceKind = e => typeDef(e).label;
export const evidenceSource = (e, m) => sourceLabel(e, m);
export const evidenceGroupKey = e => typeKey(e) + (isNport(e) ? ':nport' : isAccount(e) ? ':account' : '');

/** 감사·재현용 원자료 파일 내려받기 (화면에는 그리지 않는다) */
function downloadEvidence(e, m, ctx) {
  const doc = {
    run_id: m?.id ?? null, id: e.id, type: typeKey(e), title: e.title || null, url: e.url || null, fetched_at: e.fetched_at || null,
    derived_from: list(e.derived_from), synthetic: Boolean(e.synthetic), data: e.data ?? null, ...(e.display ? { display: e.display } : {}),
  };
  const url = URL.createObjectURL(new Blob([JSON.stringify(doc, null, 2)], { type: 'application/json' }));
  const a = Object.assign(document.createElement('a'), { href: url, download: `${m?.id ? m.id + '-' : ''}${e.id}.json` });
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1500);
  ctx?.notify?.(`${e.id} 원자료 파일을 내려받았습니다`);
}

const DownloadButton = ({ e, m, ctx }) => html`
  <button type="button" class="btn btn-ghost btn-sm evb-download" title="감사·재현용 원자료 파일(.json)을 내려받습니다" onClick=${() => downloadEvidence(e, m, ctx)}>
    <${Icon} name="download" />원자료 내려받기</button>`;

/* ───────────────────────── 전시 공통 조각 ───────────────────────── */

const Sec = ({ title, note, children }) => html`
  <section class="evb-sec">
    ${(title || note) && html`<div class="evb-sec-hd">${title && html`<h3 class="evb-sec-title">${title}</h3>`}${note && html`<span class="evb-sec-note num">${note}</span>`}</div>`}
    ${children}
  </section>`;

/** 금액: 숫자는 크게, 단위는 작게 */
const Money = ({ v, signed }) => {
  const s = usd(v, { signed });
  const i = s.lastIndexOf(' ');
  return i < 0 ? s : html`<span title=${usdExact(v)}>${s.slice(0, i)}<span class="evb-unit">${s.slice(i + 1)}</span></span>`;
};

const Kpis = ({ items, cols = 3 }) => html`
  <dl class=${'evb-kpis cols-' + Math.min(cols, items.filter(Boolean).length)}>${items.filter(Boolean).map(k => html`
    <div class=${cx('evb-kpi', k.tone && 'tone-' + k.tone)} key=${k.label} title=${k.tip}>
      <dt>${k.label}</dt>
      <dd class="evb-kpi-value num">${k.value}</dd>
      ${k.sub && html`<dd class="evb-kpi-sub num">${k.sub}</dd>`}
    </div>`)}</dl>`;

const BeforeAfter = ({ a, b }) => html`
  <span class="evb-ba num"><span class="evb-ba-old">${a}</span><span class="evb-ba-arrow" aria-hidden="true">→</span><span class="evb-ba-new">${b}</span></span>`;

const POSITION_STATUS = { new: { label: '신규 편입', tone: 'neutral' }, exited: { label: '전량 매도', tone: 'neutral', outline: true } };

const Issuer = ({ row }) => html`
  <span class="evb-issuer">
    <span class="evb-issuer-name" title=${nameTip(row)}>${fullName(row.issuer)}</span>
    ${POSITION_STATUS[row.status] && html`<${Chip} def=${POSITION_STATUS[row.status]} outline=${POSITION_STATUS[row.status].outline} class="evb-tag" />`}
    ${row.split_adjusted && html`<${Chip} tone="neutral" outline class="evb-tag" title="주식 분할로 보고 직전 분기 주식 수를 보정해 계산했습니다"><${Icon} name="split" size=${11} />분할 보정<//>`}
    ${row.identifier_change_suspect && html`<${Chip} tone="warn" outline class="evb-tag" title="같은 분기에 같은 발행인의 다른 종목코드가 나타났습니다. 종목코드 변경이나 주식 종류 교체일 수 있어 매매로 단정하지 않습니다">종목코드 변경 의심<//>`}
  </span>`;

/** 주가 효과 / 매매 효과 막대의 이름표. 매매 효과는 순매수·순매도이지 고객 자금 흐름이 아니다. */
const effectParts = (price, trade) => [{ label: '주가 효과', value: price }, { label: html`매매 효과<small>(순매수·순매도)</small>`, value: trade }];
const FirmWideNote = ({ m }) => (m?.mode === 'account'
  ? html`<p class="evb-quiet"><${Icon} name="doc" size=${14} /><span>${ACCOUNT_SOURCE}로 계산한 이 계좌 한 개의 수치입니다. 13F(운용사 전체) 수치와 다릅니다.</span></p>`
  : html`<p class="evb-quiet"><${Icon} name="info" size=${14} /><span>13F는 운용사 전체 계좌를 합친 공시입니다. 위탁 계좌 기준 수치는 수탁 자료로 확인합니다.</span></p>`);

const Quiet = ({ children, icon }) => html`<p class="evb-quiet">${icon && html`<${Icon} name=${icon} size=${14} />`}<span>${children}</span></p>`;

/** 길어질 수 있는 표: 처음 몇 줄만 보이고 펼친다 */
function useMore(total, first) {
  const [open, setOpen] = useState(false);
  const more = total > first;
  const toggle = (label, less) => !more ? null : html`
    <button type="button" class="btn btn-ghost btn-sm evb-more" aria-expanded=${open} onClick=${() => setOpen(o => !o)}>
      <${Icon} name="chevronDown" class=${open ? 'is-flipped' : ''} />${open ? less : label}</button>`;
  return { limit: open || !more ? total : first, toggle };
}

/* ───────────────────────── 가정 목록 ───────────────────────── */

const IMPORTANCE = ['', '매우 낮음', '낮음', '보통', '높음', '매우 높음'];
const Importance = ({ v }) => {
  const n = Math.max(0, Math.min(5, Math.round(Number(v) || 0)));
  if (!n) return html`<span class="faint">${DASH}</span>`;
  return html`<span class="evb-imp" role="img" aria-label=${`중요도 ${n}/5 (${IMPORTANCE[n]})`} title=${`중요도 ${n}/5 · ${IMPORTANCE[n]}`}>
    ${[1, 2, 3, 4, 5].map(i => html`<i class=${i <= n ? 'on' : ''}></i>`)}</span>`;
};

function AssumptionsBody({ e, m, compact }) {
  const all = objs(e.data?.assumptions);
  if (!all.length) return html`<${Quiet}>가정이 아직 제출되지 않았습니다.<//>`;
  const qual = all.filter(isQualitative).length;
  return html`
    ${!compact && html`<p class="evb-lead">선정 논리를 점검 가능한 가정 ${all.length}개로 나눴습니다.${' '}
      <span class="evb-lead-sub">${[all.length - qual > 0 && `${all.length - qual}개는 ${m?.mode === 'account' ? '올린 계좌 파일의 수치로' : '공시 수치로'} 점검합니다.`, qual > 0 && `${qual}개는 ${m?.mode === 'account' ? '이번 자료로' : '공시로'} 잴 수 없어 추가 질의로 확인합니다.`].filter(Boolean).join(' ')}</span></p>`}
    <div class="evb-asm" role="table" aria-label="가정 목록">
      <div class="evb-asm-hd" role="row"><span role="columnheader">가정</span><span role="columnheader">지표</span><span role="columnheader">기준</span><span role="columnheader">중요도</span></div>
      ${all.map(a => {
        const label = m?.assumptionById?.[a.id]?.label || a.label || '';
        const q = isQualitative(a);
        const stem = label.replace(/…$/, '');
        const showLabel = Boolean(label) && label !== METRICS[a.metric]?.label && !(a.statement || '').startsWith(stem);
        return html`<div class="evb-asm-row" role="row" key=${a.id}>
          <div class="evb-asm-main" role="cell">
            <span class="evb-asm-id mono">${a.id}</span>
            <div class="evb-asm-text">
              ${showLabel && html`<div class="evb-asm-label">${label}</div>`}
              ${!(compact && showLabel) && html`<div class=${cx('evb-asm-stmt', !showLabel && 'is-primary')}>${plain(a.statement)}</div>`}
            </div>
          </div>
          <div class="evb-asm-metric" role="cell" data-label="지표">${q ? '정성 항목' : metricName(a.metric)}</div>
          <div class="evb-asm-thr num" role="cell" data-label="기준">${q ? html`<span class="muted">추가 질의로 확인</span>` : criterionText(a) || '수치 기준 없음'}</div>
          <div class="evb-asm-imp" role="cell" data-label="중요도"><${Importance} v=${a.importance} /></div>
        </div>`;
      })}
    </div>`;
}

/* ───────────────────────── 운용사 식별 ───────────────────────── */

const IAPD_SCOPE = { ACTIVE: { label: '등록 유효', tone: 'good' }, INACTIVE: { label: '등록 종료', tone: 'neutral' } };

function ManagerSearchBody({ e, m, compact }) {
  if (isAccount(e)) return html`<${AccountSearchBody} e=${e} compact=${compact} />`;
  const d = e.data || {};
  const ents = objs(d.edgar_entities), firms = objs(d.iapd_firms);
  const focus = m?.focus || {};
  const picked = ents.some(x => x.cik === focus.cik) || firms.some(x => x.crd === focus.crd);
  const target = () => html`<${Chip} tone="neutral" class="evb-tag">점검 대상<//>`;
  return html`
    ${!compact && html`<p class="evb-lead">이름으로 검색해 SEC EDGAR 법인 ${ents.length}곳과 IAPD 등록 법인 ${firms.length}곳을 찾았습니다.${' '}
      ${picked && html`<span class="evb-lead-sub">13F를 실제로 제출하는 법인과 이름이 맞는 등록 법인을 점검 대상으로 삼았습니다.</span>`}</p>`}
    <${Sec} title="SEC EDGAR 법인" note=${`${ents.length}곳`}>
      ${ents.length ? html`<ul class="evb-ents">${ents.map(x => html`
        <li class="evb-ent" key=${x.cik}>
          <div class="evb-ent-main">
            <div class="evb-ent-name"><span>${fullName(x.name)}</span>${x.cik === focus.cik && target()}</div>
            <div class="evb-ent-ids num">CIK ${x.cik ?? DASH}</div>
          </div>
          <div class=${cx('evb-ent-side num', !(x.filings_13f > 0) && 'is-none')}>
            ${x.filings_13f > 0 ? html`<b>${num(x.filings_13f)}건</b><span>13F 제출</span>` : html`<span>13F 제출 없음</span>`}</div>
        </li>`)}</ul>` : html`<${Quiet}>이름이 맞는 법인을 찾지 못했습니다.<//>`}
    <//>
    <${Sec} title="IAPD 등록 법인" note=${`${firms.length}곳`}>
      ${firms.length ? html`<ul class="evb-ents">${firms.map(x => html`
        <li class="evb-ent" key=${x.crd}>
          <div class="evb-ent-main">
            <div class="evb-ent-name"><span>${fullName(x.name)}</span>${x.crd === focus.crd && target()}</div>
            <div class="evb-ent-ids num">CRD ${x.crd ?? DASH}${x.sec_number ? ` · SEC 번호 ${x.sec_number}` : ''}</div>
          </div>
          <div class="evb-ent-side">${IAPD_SCOPE[String(x.scope || '').toUpperCase()] && html`<${Chip} def=${IAPD_SCOPE[String(x.scope).toUpperCase()]} dot />`}</div>
        </li>`)}</ul>` : html`<${Quiet}>이름이 맞는 등록 법인을 찾지 못했습니다.<//>`}
    <//>`;
}

/* ───────────────────────── 13F 제출 이력 ───────────────────────── */

function QuartersBody({ e, compact }) {
  if (isAccount(e)) return html`<${AccountQuartersBody} e=${e} compact=${compact} />`;
  return html`<${FilingHistoryBody} e=${e} compact=${compact} />`;
}

function FilingHistoryBody({ e, compact }) {
  const all = useMemo(() => objs(e.data?.quarters).sort((a, b) => String(b.period).localeCompare(String(a.period))), [e]);
  const first = compact ? 4 : 12;
  const { limit, toggle } = useMore(all.length, first);
  if (!all.length) return html`<${Quiet}>제출 이력이 없습니다.<//>`;
  const s = filingStats(all, 12);
  const n = s.recent.length;
  const np = isNport(e);                                       // 펀드 모드: N-PORT 공시(회계 분기말 + 60일)
  const unit = np ? '번의 공시' : '개 분기';
  const rule = s.byDeadline ? '제출 기한' : '기한(분기말 후 45일)';
  const lead = `최근 ${n}${unit} ${s.late ? `중 ${s.late}${np ? '번' : '개 분기'}이 ${rule}을 넘겨 제출됐고` : n > 1 ? `모두 ${rule} 안에 제출됐고` : `${rule} 안에 제출됐고`}, `
    + (s.amended ? `정정 공시는 ${s.amended}${np ? '번' : '개 분기'} 있었습니다.` : '정정 공시는 없었습니다.');
  const ruleText = np ? (e.data?.deadline_rule ? `제출 기한은 ${String(e.data.deadline_rule).replace(/,\s*/, '이고, 그날이 ').replace(/이면 다음 영업일$/, '이면 다음 영업일')}입니다.` : '')
    : '제출 기한은 분기말 후 45일이고, 그날이 주말·미국 연방 공휴일이면 다음 영업일입니다.';
  const hasNav = np && all.some(q => isNum(q.net_assets_usd));
  const amendChip = q => {
    const types = objs(q.amendment_types), ids = list(q.amendments), k = Math.max(types.length, ids.length);
    if (!k) return html`<span class="faint">없음</span>`;
    const word = t => t.type_label || AMENDMENT_TYPES[t.amendment_type] || '유형 미확인';
    const tip = types.length ? types.map(t => `${word(t)}${t.accepted_date ? ` · ${t.accepted_date} 접수` : ''}${t.accession ? ` · ${t.accession}` : ''}`).join('\n')
      : `정정 공시 접수 번호: ${ids.join(', ')}`;
    const one = types.length === 1 && word(types[0]) !== '유형 미확인' ? `${word(types[0])} 정정` : `정정 ${k}건`;
    return html`<${Chip} tone="warn" class="evb-tag" title=${tip}>${one}<//>`;
  };
  return html`
    <p class="evb-lead">${lead}${s.byDeadline && ruleText && html` <span class="evb-lead-sub">${ruleText}</span>`}</p>
    <div class="evb-table table-wrap">
      <table class="table table-compact evb-quarters">
        <thead><tr><th>${np ? '보고 기준일' : '분기'}</th><th>제출일</th><th class="r">${s.byDeadline ? '기한 대비' : '분기말 후 경과'}</th>${hasNav && html`<th class="r evb-wide-only">순자산</th>`}<th>정정 공시</th></tr></thead>
        <tbody>${all.slice(0, limit).map(q => {
          const late = isLate(q);
          const byDeadline = isNum(q.days_past_deadline);
          return html`<tr key=${q.period} title=${q.accession ? `접수 번호 ${q.accession}` : undefined}>
            <td class="evb-q num"><span class="evb-q-long">${periodLabel(q.period)}</span><span class="evb-q-short" title=${periodLabel(q.period)}>${periodShort(q.period)}</span></td>
            <td class="num nowrap">${q.filing_date || html`<span class="faint">제출 없음</span>`}${q.notice_filing && html`<${Chip} tone="neutral" outline class="evb-tag" title="보유내역 없이 다른 운용사 보고서에 포함됐다고 알리는 통지(13F-NT)">통지 제출<//>`}
              ${byDeadline && q.deadline && html`<div class="evb-cell-sub">기한 ${q.deadline}</div>`}</td>
            <td class="r">${byDeadline
              ? html`<span class=${cx('evb-lag', late && 'is-late')} title=${q.deadline_status || undefined}>${late && html`<span class="evb-lag-flag">지연</span>`}${q.days_past_deadline > 0 ? `${num(q.days_past_deadline)}일 늦음` : q.days_past_deadline === 0 ? '당일' : `${num(-q.days_past_deadline)}일 전`}</span>`
              : isNum(q.filing_lag_days) ? html`<span class=${cx('evb-lag', late && 'is-late')}>${late && html`<span class="evb-lag-flag"><span class="evb-wide-only">기한 </span>초과</span>`}${num(q.filing_lag_days)}일</span>` : DASH}</td>
            ${hasNav && html`<td class="r num evb-wide-only" title=${usdExact(q.net_assets_usd)}>${moneyCell(q.net_assets_usd)}</td>`}
            <td>${amendChip(q)}</td>
          </tr>`;
        })}</tbody>
      </table>
    </div>
    ${toggle(np ? `전체 ${num(all.length)}번의 공시 보기` : `전체 ${num(all.length)}개 분기 보기`, np ? `최근 ${Math.min(first, all.length)}번만 보기` : `최근 ${Math.min(first, all.length)}개 분기만 보기`)}`;
}

/* ───────────────────────── 13F 공시 원문 ───────────────────────── */

function HoldingsTable({ rows, unit = '종목' }) {
  const { limit, toggle } = useMore(rows.length, 10);
  // 서버는 보유액 상위 종목만 보낸다(옵션 제외). 비중은 주식 보유액 합계 대비다.
  const max = Math.max(...rows.map(r => (isNum(r.weight) ? r.weight : 0)), 0.0001);
  const hasShares = rows.some(r => isNum(r.shares));
  return html`
    <div class="evb-table table-wrap"><table class="table table-compact">
      <thead><tr><th>${unit}</th><th class="r">비중</th><th class="r">보유액<span class="evb-th-unit">달러</span></th>${hasShares && html`<th class="r evb-wide-only">주식 수</th>`}</tr></thead>
      <tbody>${rows.slice(0, limit).map((r, i) => html`<tr key=${(r.cusip || r.issuer_code || r.issuer) + i}>
        <td><${Issuer} row=${r} />${list(r.cusips).length > 1 && html` <${Chip} tone="neutral" outline class="evb-tag" title=${`종목코드 ${list(r.cusips).join(', ')}의 보유분을 합산했습니다`}>주식 종류 ${list(r.cusips).length}개 합산<//>`}</td>
        <td class="r evb-weight"><${WeightBar} value=${r.weight} max=${max} tone="neutral" /><span>${pct(r.weight)}</span></td>
        <td class="r" title=${usdExact(r.value_usd)}>${moneyCell(r.value_usd)}</td>
        ${hasShares && html`<td class="r evb-wide-only">${num(r.shares)}</td>`}
      </tr>`)}</tbody></table></div>
    ${toggle(`상위 ${num(rows.length)}개 모두 보기`, '상위 10개만 보기')}`;
}

function OptionsTable({ rows, single }) {
  return html`<div class="evb-table table-wrap"><table class="table table-compact">
    <thead><tr><th>기초자산</th><th>구분</th>${single ? html`<th class="r">기초자산 금액</th>` : html`<th class="r">직전 분기</th><th class="r">이번 분기</th>`}</tr></thead>
    <tbody>${rows.map((o, i) => {
      const cell = (v, sh) => html`<td class="r" title=${isNum(v) ? usdExact(v) : undefined}>${isNum(v) ? html`${usd(v)}${isNum(sh) && html`<div class="evb-cell-sub">${num(sh)}주</div>`}` : html`<span class="faint">없음</span>`}</td>`;
      return html`<tr key=${i}>
        <td><${Issuer} row=${o} /></td><td>${optionKind(o.put_call)}</td>
        ${single ? cell(o.new, o.sharesNew) : html`${cell(o.old, o.sharesOld)}${cell(o.new, o.sharesNew)}`}
      </tr>`;
    })}</tbody></table></div>`;
}

const optionRow = o => ({ issuer: o.issuer, cusip: o.cusip, put_call: o.put_call, new: o.underlying_value_usd ?? o.value_usd, sharesNew: o.shares_underlying ?? o.shares });

/** 공시 품질: 이 분기 13F를 그대로 믿어도 되는지 판단할 재료(정정 반영, 제출 기한, 표지 합계 대조, 비공개 처리, 보고 유형, 금액 단위).
 *  state: ok(이상 없음) · warn(확인할 점) · note(참고) */
function filingChecks(d, display) {
  const out = [];
  const amends = objs(d.amendments);
  if (d.composition_label || amends.length) {
    const comp = objs(display?.composition);
    const used = comp.filter(c => c.used !== false).length;
    const skipped = /미반영/.test(d.composition_label || '') || amends.some(a => a.role === 'skipped');   // 반영하지 못한 정정이 있으면 확인할 점
    const why = r => String(r || '').replace(/\s*\(\d{10}-\d{2}-\d{6}\)/g, '').trim();
    const items = comp.length > 1
      ? comp.map(c => [/\/A$/.test(c.form || '') ? `${AMENDMENT_TYPES[c.amendment_type] || '유형 미확인'} 정정` : '원본', c.accepted_date && `${c.accepted_date} 접수`,
          COMPOSITION_ROLES[c.role]].filter(Boolean).join(' · ') + (why(c.reason) && c.used === false ? ` — ${why(c.reason)}` : ''))
      : amends.map(a => [`${a.type_label || AMENDMENT_TYPES[a.amendment_type] || '유형 미확인'} 정정`, a.accepted_date && `${a.accepted_date} 접수`,
          a.role_label || COMPOSITION_ROLES[a.role]].filter(Boolean).join(' · '));
    out.push({ key: 'comp', label: '공시 구성', state: skipped ? 'warn' : amends.length ? 'note' : 'ok',
      value: d.composition_label || `원본 + 정정 ${amends.length}건 반영`, items,
      sub: amends.length && used > 1 ? `반영한 공시 ${used}건을 합쳐 이 분기 보유내역을 만들었습니다` : null });
  }
  if (isNum(d.days_past_deadline)) {
    out.push({ key: 'deadline', label: '제출 기한', state: d.days_past_deadline > 0 ? 'warn' : 'ok',
      value: d.deadline_status || deadlineWord(d.days_past_deadline),
      sub: [d.deadline && `기한 ${d.deadline}`, d.deadline_rule && `${String(d.deadline_rule).replace(/\s*\(N-PORT\)/, '')}`,
        d.original_filing_date && d.original_filing_date !== d.filing_date && `원본 제출 ${d.original_filing_date}`].filter(Boolean).join(' · ') || null });
  }
  if (d.reconciled == null && isNum(d.net_assets_usd) && d.net_assets_usd > 0 && isNum(d.value_parsed_usd ?? d.total_reported_value_usd)) {
    const v = d.value_parsed_usd ?? d.total_reported_value_usd, ratio = v / d.net_assets_usd;          // N-PORT: 표지 대신 순자산과 견준다
    out.push({ key: 'nav', label: '순자산 대조', state: Math.abs(ratio - 1) <= 0.05 ? 'ok' : 'note',
      value: `보유 종목 평가액이 순자산의 ${pct(ratio)}`, sub: `평가액 합계 ${usd(v)} · 순자산 ${usd(d.net_assets_usd)}` });
  }
  if (d.reconciled === true || d.reconciled === false) {
    const ok = d.reconciled;
    out.push({ key: 'recon', label: '표지 합계 대조', state: ok ? 'ok' : 'warn', value: ok ? '표지 합계와 일치' : '표지 합계와 다름',
      sub: ok ? [isNum(d.rows_parsed) && `${num(d.rows_parsed)}개 행`, isNum(d.value_parsed_usd) && usd(d.value_parsed_usd)].filter(Boolean).join(' · ') || null
        : `표지 ${num(d.table_entry_total)}개 행 · ${usd(d.table_value_total_usd)}, 읽은 보유내역 ${num(d.rows_parsed)}개 행 · ${usd(d.value_parsed_usd)}` });
  }
  if ('confidential_omitted' in d) {
    out.push({ key: 'conf', label: '비공개 처리', state: d.confidential_omitted === true ? 'warn' : 'ok',
      value: d.confidential_omitted === true ? '일부 종목을 비공개로 처리함' : d.confidential_omitted === false ? '비공개 처리 없음' : '비공개 처리 표시 없음',
      sub: d.confidential_omitted === true ? 'SEC에 비공개 처리를 요청한 종목은 이 공시에 실리지 않습니다' : null });
  }
  if (d.report_type) {
    out.push({ key: 'type', label: '보고 유형', state: d.report_type === '13F HOLDINGS REPORT' ? 'ok' : 'warn',
      value: FILING_REPORT_TYPES[d.report_type] || '그 밖의 보고 유형',
      sub: isNum(d.other_managers_count) && d.other_managers_count > 0 ? `함께 보고한 다른 운용사 ${num(d.other_managers_count)}곳` : null });
  }
  if (d.value_unit_note) {
    out.push({ key: 'unit', label: '금액 단위', state: /판단 보류|의심|주의|다를 수/.test(d.value_unit_note) ? 'note' : 'ok',
      value: /N-PORT/.test(d.value_unit_note) ? '달러(N-PORT 보고 단위)' : String(d.value_unit_note).replace(/^금액 단위\s*/, '').replace(/\s*\([A-Za-z]+\)/g, '') });
  }
  if (isNum(d.excluded_rows) && d.excluded_rows > 0) {
    out.push({ key: 'excl', label: '계산에서 뺀 행', state: 'note',
      value: `${num(d.excluded_rows)}개 행${isNum(d.excluded_value_usd) ? ` · ${usd(d.excluded_value_usd)}` : ''}`,
      sub: '주식 수가 0이거나 금액이 없어 주가를 알 수 없는 행이라 보유액·비중 계산에서 뺐습니다',
      items: objs(display?.excluded_rows).slice(0, 5).map(r => `${fullName(r.issuer)}${isNum(r.value_usd) ? ` · ${usd(r.value_usd)}` : ''}`) });
  }
  return out;
}

const QUALITY_ICON = { ok: 'check', warn: 'alert', note: 'info' };

function FilingQuality({ d, display }) {
  const rows = filingChecks(d, display);
  if (!rows.length) return null;
  const warns = rows.filter(r => r.state === 'warn').length, notes = rows.filter(r => r.state === 'note').length;
  return html`<${Sec} title="공시 품질" note=${warns ? `확인할 점 ${warns}개` : notes ? `참고 ${notes}개 · 나머지 이상 없음` : '모두 이상 없음'}>
    <ul class="evb-ql">${rows.map(r => html`
      <li class=${'evb-ql-row is-' + r.state} key=${r.key}>
        <span class="evb-ql-icon" aria-hidden="true"><${Icon} name=${QUALITY_ICON[r.state]} size=${13} /></span>
        <span class="evb-ql-label">${r.label}</span>
        <span class="evb-ql-value">${r.value}
          ${r.sub && html`<span class="evb-ql-sub">${r.sub}</span>`}
          ${r.items?.length > 0 && html`<span class="evb-ql-items">${r.items.map((t, i) => html`<span key=${i}>${t}</span>`)}</span>`}</span>
      </li>`)}</ul>
  <//>`;
}

/** 보유 종목: 종목코드별(주식 종류마다)과 발행인별(주식 종류 합산). 두 표가 다를 때만 고를 수 있게 한다. */
function HoldingsSection({ display }) {
  const [mode, setMode] = useState('cusip');
  const byCusip = objs(display?.top_holdings), byIssuer = objs(display?.top_issuers);
  const multi = byIssuer.some(x => list(x.cusips).length > 1);
  const issuerView = (mode === 'issuer' && multi) || !byCusip.length;
  const rows = issuerView ? byIssuer : byCusip;
  if (!rows.length) return null;
  return html`<${Sec} title="보유 종목" note=${`보유액 상위 ${num(rows.length)}개 · 비중은 주식 보유액 대비`}>
    ${multi && byCusip.length > 0 && html`<${Segmented} label="보유 종목 묶는 방식" size="sm" value=${issuerView ? 'issuer' : 'cusip'} onChange=${setMode} radio
      options=${[{ key: 'cusip', label: '종목코드별' }, { key: 'issuer', label: '발행인별(주식 종류 합산)' }]} class="evb-seg" />`}
    <${HoldingsTable} rows=${rows} unit=${issuerView ? '발행인' : '종목'} />
  <//>`;
}

const MIX_KEYS = [['equity_share', '주식'], ['registered_fund_share', '다른 펀드·ETF'], ['cash_like_share', '현금성 자산'], ['debt_share', '채권'],
  ['structured_note_share', '구조화 채권'], ['derivative_net_share', '파생상품(순평가)'], ['other_share', '그 밖의 자산']];
/** 자산 구성(N-PORT 보고 기준일, 순자산 대비) */
function AssetMix({ mix, title = '자산 구성', note }) {
  if (!mix || typeof mix !== 'object') return null;
  const rows = MIX_KEYS.map(([k, label]) => ({ k, label, v: mix[k] })).filter(r => isNum(r.v) && Math.abs(r.v) > 0).sort((a, b) => b.v - a.v);
  if (!rows.length) return null;
  const max = Math.max(...rows.map(r => Math.abs(r.v)), 0.0001);
  const risk = [
    isNum(mix.derivative_positions) && { k: '파생상품 포지션', v: mix.derivative_positions > 0 ? `${num(mix.derivative_positions)}건` : '없음', warn: mix.derivative_positions > 0 },
    isNum(mix.level3_share) && { k: '공정가치 3단계 자산', v: pct(mix.level3_share), warn: mix.level3_share >= 0.05, tip: METRICS.fund_level3_share?.help },
    isNum(mix.restricted_share) && mix.restricted_share > 0 && { k: '처분 제한 자산', v: pct(mix.restricted_share) },
    isNum(mix.securities_on_loan_rows) && mix.securities_on_loan_rows > 0 && { k: '대여 중인 증권', v: `${num(mix.securities_on_loan_rows)}행` },
    isNum(mix.negative_value_rows) && mix.negative_value_rows > 0 && { k: '평가액이 음수인 행', v: `${num(mix.negative_value_rows)}행` },
  ].filter(Boolean);
  return html`<${Sec} title=${title} note=${note || '순자산 대비'}>
    <div class="evb-panel evb-mix">
      <ul class="evb-mix-rows">${rows.map(r => html`<li key=${r.k}><span class="evb-mix-name">${r.label}</span>
        <${WeightBar} value=${Math.abs(r.v)} max=${max} tone="neutral" /><b class="num">${pct(r.v)}</b></li>`)}</ul>
      ${risk.length > 0 && html`<dl class="evb-mix-risk">${risk.map(x => html`<div key=${x.k} title=${x.tip}><dt>${x.k}</dt><dd class=${cx('num', x.warn && 'evb-warn')}>${x.v}</dd></div>`)}</dl>`}
    </div>
  <//>`;
}

function FilingBody({ e, m, compact }) {
  if (isAccount(e)) return html`<${AccountFilingBody} e=${e} compact=${compact} />`;
  const d = e.data || {};
  const lag = lagDays(d.period, d.filing_date);
  const accession = d.accession || (/\d{10}-\d{2}-\d{6}/.exec(`${e.title || ''} ${e.url || ''}`) || [])[0];
  const holdings = objs(e.display?.top_holdings), options = objs(e.display?.options);
  const late = isLate(isNum(d.days_past_deadline) ? d : { filing_lag_days: lag });
  const np = isNport(e);
  return html`
    <div class="evb-doc">
      <dl class="kv evb-kv">
        <dt>${np ? '보고 기준일' : '기준 분기'}</dt><dd class="num">${d.period ? html`${periodLabel(d.period)} <span class="faint">${d.period} 기준</span>` : DASH}</dd>
        ${np && isNum(d.net_assets_usd) && html`<dt>순자산</dt><dd class="num" title=${usdExact(d.net_assets_usd)}>${usd(d.net_assets_usd)}</dd>`}
        <dt>제출일</dt><dd class="num">${d.filing_date || DASH}${isNum(d.days_past_deadline)
          ? html` <span class=${late ? 'evb-warn' : 'faint'}>${d.deadline_status || deadlineWord(d.days_past_deadline)}</span>`
          : isNum(lag) && html` <span class=${lag > 45 ? 'evb-warn' : 'faint'}>분기말 후 ${num(lag)}일${lag > 45 ? ' · 기한(45일) 초과' : ''}</span>`}</dd>
        <dt>보유내역</dt><dd class="num">${isNum(d.rows) ? `${num(d.rows)}행` : DASH} <span class="faint">옵션 포함</span></dd>
        <dt>보고 금액 합계</dt><dd class="num" title=${usdExact(d.total_reported_value_usd)}>${usd(d.total_reported_value_usd)}</dd>
        ${accession && !compact && html`<dt>접수 번호</dt><dd class="mono">${accession}${d.form && html` <span class="faint">${d.form}</span>`}</dd>`}
      </dl>
      ${isHttp(e.url) ? html`<div class="evb-doc-foot">
          <span>${holdings.length ? 'SEC EDGAR에 접수된 원문입니다.' : '종목별 금액과 주식 수는 SEC 원문에서 확인할 수 있습니다.'}</span>
          <a class="btn btn-primary btn-sm" href=${e.url} target="_blank" rel="noopener noreferrer">SEC 원문 열기<${Icon} name="external" /></a></div>`
        : e.synthetic ? html`<div class="evb-doc-foot"><span>개발용 가상 데이터라 SEC 원문이 없습니다.</span></div>` : null}
    </div>
    ${!compact && html`<${FilingQuality} d=${d} display=${e.display} />`}
    ${!compact && np && html`<${AssetMix} mix=${d.asset_mix} />`}
    ${!compact && html`<${HoldingsSection} display=${e.display} />`}
    ${options.length > 0 && !compact && html`<${Sec} title="옵션 포지션" note="금액은 기초자산 기준"><${OptionsTable} rows=${options.map(optionRow)} single /><//>`}`;
}

/* ───────────────────────── 위탁 계좌 자료(올린 파일) ─────────────────────────
   계좌 파일 점검(서버 diligent/custody_review.py)의 근거. SEC 공시가 아니라 담당자가 올린 파일에서 읽은 값이므로, 공시 원문 링크 대신
   파일 이름과 파일의 행(머리 줄이 1행)을 적는다. 수치는 이 계좌 한 개의 값이다(13F 의 운용사 전체 값이 아니다). */

const AccountSourceNote = () => html`<p class="evb-quiet evb-account-note"><${Icon} name="doc" size=${14} /><span>${ACCOUNT_SOURCE}에서 읽은 이 계좌 한 개의 값입니다. SEC 공시 원문이 아니며, 13F(운용사 전체) 수치와 다릅니다. 파일이 수탁은행 원장과 같은지는 이 점검이 확인하지 않았습니다.</span></p>`;
/** 파일의 행 번호: [12] → "12행", [12, 48] → "12·48행" */
const fileRows = r => { const n = list(r.file_rows).filter(isNum); return n.length ? `${n.join('·')}행` : isNum(r.file_row) ? `${num(r.file_row)}행` : DASH; };
const NoteList = ({ notes }) => (list(notes).filter(n => typeof n === 'string' && n.trim()).length
  ? html`<ul class="evb-account-notes">${list(notes).filter(n => typeof n === 'string' && n.trim()).map(n => html`<li key=${n}>${n}</li>`)}</ul>` : null);

function AccountSearchBody({ e, compact }) {
  const d = e.data || {}, a = d.account || {};
  const firms = objs(d.iapd_firms), periods = list(a.periods).map(String).sort();
  return html`
    ${!compact && html`<p class="evb-lead">이 점검의 보유내역은 담당자가 올린 계좌 보유내역 파일에서 읽습니다. <span class="evb-lead-sub">13F 공시는 읽지 않았습니다.</span></p>`}
    <${Sec} title="점검 대상 계좌">
      <dl class="kv evb-kv">
        <dt>계좌</dt><dd>${a.name || DASH}</dd>
        <dt>올린 파일</dt><dd class="evb-account-file">${a.file_name || DASH}</dd>
        ${periods.length > 0 && html`<dt>기준일</dt><dd class="num">${num(periods.length)}개 <span class="faint">${periods[0]} ~ ${periods.at(-1)}</span></dd>`}
        ${a.identifier && html`<dt>종목 구분</dt><dd>${a.identifier}</dd>`}
      </dl>
    <//>
    <${Sec} title="운용사 단위 자료" note=${firms.length ? 'Form ADV · IAPD' : null}>
      ${firms.length ? html`<ul class="evb-ents">${firms.map(x => html`
        <li class="evb-ent" key=${x.crd}>
          <div class="evb-ent-main">
            <div class="evb-ent-name"><span>${x.name ? fullName(x.name) : '이름을 읽지 못한 등록 법인'}</span>${x.picked && html`<${Chip} tone="neutral" class="evb-tag">담당자가 고른 운용사<//>`}</div>
            <div class="evb-ent-ids num">CRD ${x.crd ?? DASH}${x.sec_number ? ` · SEC 번호 ${x.sec_number}` : ''}</div>
          </div>
        </li>`)}</ul>` : html`<${Quiet}>등록 운용사를 고르지 않은 점검입니다. 운용자산, 징계 이력 같은 운용사 단위 자료(Form ADV·IAPD)는 보지 않았습니다.<//>`}
    <//>`;
}

function AccountQuartersBody({ e, compact }) {
  const d = e.data || {};
  const all = useMemo(() => objs(d.quarters).sort((a, b) => String(b.period).localeCompare(String(a.period))), [e]);
  if (!all.length) return html`<${Quiet}>올린 파일에서 쓸 수 있는 기준일이 없습니다.<//>`;
  const anyOption = all.some(q => q.option_rows > 0), anyOther = all.some(q => q.other_rows > 0);
  return html`
    <p class="evb-lead">올린 파일${d.file_name ? `(${d.file_name})` : ''}에서 기준일 ${num(all.length)}개를 읽었습니다.${d.as_of ? html` <span class="evb-lead-sub">기준 시점 ${d.as_of}까지의 기준일만 씁니다.</span>` : ''}</p>
    <div class="evb-table table-wrap">
      <table class="table table-compact">
        <thead><tr><th>기준일</th><th class="r">주식</th>${anyOption && html`<th class="r">옵션</th>`}${anyOther && html`<th class="r evb-wide-only">그 밖</th>`}
          <th class="r">주식 평가액<span class="evb-th-unit">달러</span></th><th class="r">파일의 행</th></tr></thead>
        <tbody>${all.map(q => html`<tr key=${q.period}>
          <td class="evb-q num"><span class="evb-q-long">${periodLabel(q.period)}</span><span class="evb-q-short" title=${periodLabel(q.period)}>${periodShort(q.period)}</span></td>
          <td class="r num">${cnt(q.equity_rows, '종목')}</td>
          ${anyOption && html`<td class="r num">${q.option_rows > 0 ? cnt(q.option_rows, '건') : html`<span class="faint">없음</span>`}</td>`}
          ${anyOther && html`<td class="r num evb-wide-only">${q.other_rows > 0 ? cnt(q.other_rows, '행') : html`<span class="faint">없음</span>`}</td>`}
          <td class="r num" title=${usdExact(q.equity_value_usd)}>${moneyCell(q.equity_value_usd)}</td>
          <td class="r num nowrap">${q.file_rows || DASH}</td>
        </tr>`)}</tbody>
      </table>
    </div>
    ${!compact && html`<${NoteList} notes=${d.notes} />`}
    ${!compact && html`<${AccountSourceNote} />`}`;
}

function AccountHoldingsTable({ rows }) {
  const { limit, toggle } = useMore(rows.length, 10);
  const max = Math.max(...rows.map(r => (isNum(r.weight) ? r.weight : 0)), 0.0001);
  const hasShares = rows.some(r => isNum(r.shares));
  return html`
    <div class="evb-table table-wrap"><table class="table table-compact">
      <thead><tr><th>종목</th><th class="r">비중</th><th class="r">평가액<span class="evb-th-unit">달러</span></th>${hasShares && html`<th class="r evb-wide-only">수량</th>`}<th class="r">파일의 행</th></tr></thead>
      <tbody>${rows.slice(0, limit).map((r, i) => html`<tr key=${(r.cusip || r.issuer) + i}>
        <td><span class="evb-issuer"><span class="evb-issuer-name" title=${[issuerFull(r.issuer), r.ident].filter(Boolean).join(' · ') || undefined}>${fullName(r.issuer)}</span>
          ${r.ident && html`<span class="evb-account-id num">${r.ident}</span>`}</span></td>
        <td class="r evb-weight"><${WeightBar} value=${r.weight} max=${max} tone="neutral" /><span>${pct(r.weight)}</span></td>
        <td class="r" title=${usdExact(r.value_usd)}>${moneyCell(r.value_usd)}</td>
        ${hasShares && html`<td class="r evb-wide-only">${num(r.shares)}</td>`}
        <td class="r num nowrap" title="올린 파일에서 이 종목이 적힌 행(머리 줄이 1행)">${fileRows(r)}</td>
      </tr>`)}</tbody></table></div>
    ${toggle(`상위 ${num(rows.length)}개 모두 보기`, '상위 10개만 보기')}`;
}

function AccountFilingBody({ e, compact }) {
  const d = e.data || {};
  const holdings = objs(e.display?.top_holdings), options = objs(e.display?.options), others = objs(e.display?.other_rows);
  const mix = [isNum(d.equity_rows) && `주식 ${num(d.equity_rows)}종목`, d.option_rows > 0 && `옵션 ${num(d.option_rows)}건`, d.other_rows > 0 && `그 밖 ${num(d.other_rows)}행`].filter(Boolean).join(' · ');
  return html`
    <div class="evb-doc">
      <dl class="kv evb-kv">
        <dt>기준일</dt><dd class="num">${d.period ? html`${periodLabel(d.period)} <span class="faint">${d.period} 기준</span>` : DASH}</dd>
        <dt>계좌</dt><dd>${d.account || DASH}</dd>
        <dt>올린 파일</dt><dd class="evb-account-file">${d.file_name || DASH}</dd>
        <dt>파일의 행</dt><dd class="num">${d.file_rows || DASH}${isNum(d.file_row_count) ? html` <span class="faint">${num(d.file_row_count)}개 행</span>` : ''}</dd>
        ${mix && html`<dt>구성</dt><dd class="num">${mix}</dd>`}
        <dt>평가액 합계</dt><dd class="num" title=${usdExact(d.total_reported_value_usd)}>${usd(d.total_reported_value_usd)} <span class="faint">주식과 옵션 행</span></dd>
        ${d.identifier && !compact && html`<dt>종목 구분</dt><dd>${d.identifier}</dd>`}
      </dl>
      <div class="evb-doc-foot"><span>담당자가 올린 파일에서 읽은 값입니다. SEC 공시 원문이 아닙니다.</span></div>
    </div>
    ${!compact && holdings.length > 0 && html`<${Sec} title="보유 종목" note=${`평가액 상위 ${num(holdings.length)}개 · 비중은 주식 평가액 대비`}><${AccountHoldingsTable} rows=${holdings} /><//>`}
    ${!compact && options.length > 0 && html`<${Sec} title="옵션 포지션" note="금액은 파일의 평가액 기준">
      <div class="evb-table table-wrap"><table class="table table-compact">
        <thead><tr><th>기초자산</th><th>구분</th><th class="r">평가액</th><th class="r">파일의 행</th></tr></thead>
        <tbody>${options.map((o, i) => html`<tr key=${i}><td><span class="evb-issuer"><span class="evb-issuer-name">${fullName(o.issuer)}</span>${o.ident && html`<span class="evb-account-id num">${o.ident}</span>`}</span></td>
          <td>${optionKind(o.put_call)}</td><td class="r" title=${usdExact(o.value_usd)}>${usd(o.value_usd)}</td><td class="r num nowrap">${fileRows(o)}</td></tr>`)}</tbody></table></div><//>`}
    ${!compact && others.length > 0 && html`<${Sec} title="주식·옵션이 아닌 행" note="지표 계산에 넣지 않았습니다">
      <div class="evb-table table-wrap"><table class="table table-compact">
        <thead><tr><th>이름</th><th>유형</th><th class="r">평가액</th><th class="r">파일의 행</th></tr></thead>
        <tbody>${others.map((o, i) => html`<tr key=${i}><td>${o.name || DASH}</td><td>${o.type_label || DASH}</td>
          <td class="r" title=${usdExact(o.value_usd)}>${usd(o.value_usd)}</td><td class="r num nowrap">${isNum(o.file_row) ? `${num(o.file_row)}행` : DASH}</td></tr>`)}</tbody></table></div><//>`}
    ${!compact && html`<${NoteList} notes=${d.notes} />`}
    ${!compact && html`<${AccountSourceNote} />`}`;
}

/* ───────────────────────── 분기 비교 ───────────────────────── */

/** 보유액 변화를 주가 효과와 매매 효과로 나눈 한 줄 풀이 */
function decompositionReading(dv, price, trade) {
  if (!isNum(dv) || !isNum(price) || !isNum(trade)) return '';
  const base = Math.max(Math.abs(price), Math.abs(trade), 1);
  if (Math.abs(dv) < base * 0.02 && Math.abs(price) > 0 && Math.abs(trade) > 0) {
    return `${price > 0 ? '주가 상승' : '주가 하락'}과 ${trade > 0 ? '순매수' : '순매도'}가 서로 상쇄돼 보유액은 거의 그대로입니다.`;
  }
  const down = dv < 0, word = down ? '감소' : '증가';
  const tradeWord = trade < 0 ? '순매도' : '순매수', priceWord = price < 0 ? '주가 하락' : '주가 상승';
  const tradeSame = trade !== 0 && (trade < 0) === down, priceSame = price !== 0 && (price < 0) === down;
  if (tradeSame && priceSame) {
    const share = trade / dv;
    if (share >= 0.8) return `보유액 ${word}의 대부분은 매매(${tradeWord})에서 나왔습니다.`;
    if (share <= 0.2) return `보유액 ${word}의 대부분은 ${priceWord}에서 나왔습니다.`;
    return `보유액 ${word} 가운데 매매(${tradeWord})가 ${pct(share, { digits: 0 })}, ${priceWord}이 ${pct(1 - share, { digits: 0 })}를 차지합니다.`;
  }
  if (tradeSame) {
    if (Math.abs(price) <= Math.abs(trade) * 0.1) return `보유액 ${word}의 대부분은 매매(${tradeWord})에서 나왔습니다.${price === 0 ? '' : ' 주가 효과는 거의 없었습니다.'}`;
    return `${priceWord}분보다 ${tradeWord}가 더 커서 보유액이 ${down ? '줄었습니다' : '늘었습니다'}.`;
  }
  if (priceSame) {
    if (Math.abs(trade) <= Math.abs(price) * 0.1) return `보유액 ${word}의 대부분은 ${priceWord}에서 나왔습니다.${trade === 0 ? ' 매매는 없었습니다.' : ' 매매 효과는 거의 없었습니다.'}`;
    return `${tradeWord}분보다 ${priceWord} 폭이 더 커서 보유액이 ${down ? '줄었습니다' : '늘었습니다'}.`;
  }
  return '';
}

function Decomposition({ dv, price, trade, residual }) {
  if (!isNum(price) && !isNum(trade)) return null;
  const reading = decompositionReading(dv, price, trade);
  return html`
    <${Sec} title="보유액 변화 분해" note=${isNum(dv) ? `보유액 변화 ${usdS(dv)}` : null}>
      <div class="evb-panel">
        <${SplitBar} parts=${effectParts(price, trade)} format=${usdS} />
        ${reading && html`<p class="evb-reading">${reading}</p>`}
      </div>
      ${isNum(residual) && (Math.abs(residual) < 1
        ? html`<p class="evb-verify"><${Icon} name="shieldCheck" size=${14} /><span>분해 검산: 주가 효과 + 매매 효과 = 보유액 변화, 잔차 0달러</span></p>`
        : html`<p class="evb-verify is-off"><${Icon} name="alert" size=${14} /><span>분해 검산: 주가 효과 + 매매 효과와 보유액 변화 사이에 잔차 ${usdExact(residual)}가 있습니다.</span></p>`)}
    <//>`;
}

function ChangesTable({ rows }) {
  return html`<div class="evb-table table-wrap"><table class="table table-compact evb-changes">
    <thead><tr><th>종목</th><th class="r">비중</th><th class="r">주가 효과<span class="evb-th-unit">달러</span></th><th class="r" title="순매수(+) · 순매도(−)">매매 효과<span class="evb-th-unit">달러</span></th></tr></thead>
    <tbody>${rows.map((r, i) => {
      const dw = isNum(r.weight_old) && isNum(r.weight_new) ? r.weight_new - r.weight_old : null;
      return html`<tr key=${(r.cusip || r.issuer) + i}>
        <td><${Issuer} row=${r} /></td>
        <td class="r"><${BeforeAfter} a=${r.status === 'new' ? DASH : pct(r.weight_old)} b=${r.status === 'exited' ? DASH : pct(r.weight_new)} />
          ${isNum(dw) && html`<div class="evb-cell-sub">${pp(dw)}</div>`}</td>
        <td class="r" title=${usdExact(r.price_effect_usd)}>${moneyCell(r.price_effect_usd, { signed: true })}</td>
        <td class="r" title=${usdExact(r.trade_effect_usd)}>${moneyCell(r.trade_effect_usd, { signed: true })}</td>
      </tr>`;
    })}</tbody></table></div>`;
}

function PositionsSection({ d, display }) {
  // 서버가 보내는 종목별 변화는 비중 변화가 큰 순서로 최대 60개다(positions_total 은 두 분기에 걸친 전체 종목 수).
  const all = objs(display?.positions).sort((a, b) => Math.abs((b.weight_new ?? 0) - (b.weight_old ?? 0)) - Math.abs((a.weight_new ?? 0) - (a.weight_old ?? 0)));
  const top = objs(d.largest_weight_changes_top5);
  const rows = all.length ? all : top;
  const total = isNum(display?.positions_total) ? display.positions_total : null;
  const { limit, toggle } = useMore(rows.length, all.length ? 8 : 5);
  if (!rows.length) return null;
  const note = !all.length ? `상위 ${rows.length}개`
    : total && total > all.length ? `전체 ${num(total)}개 종목 중 변화가 큰 ${num(all.length)}개` : `전체 ${num(all.length)}개 종목`;
  return html`<${Sec} title="비중 변화가 큰 종목" note=${note}>
    <${ChangesTable} rows=${rows.slice(0, limit)} />
    ${toggle(total && total > rows.length ? `변화가 큰 ${num(rows.length)}개 모두 보기` : `전체 ${num(rows.length)}개 종목 보기`, '변화가 큰 종목만 보기')}
  <//>`;
}

function InOutList({ title, count, rows, field, totalWeight, emptyText }) {
  const max = Math.max(...rows.map(r => r[field] || 0), 0.0001);
  return html`<div class="evb-inout">
    <div class="evb-inout-hd"><span class="evb-inout-title">${title}</span><b class="num">${num(count)}개</b>
      ${count > 0 ? (isNum(totalWeight) && html`<span class="evb-inout-note num">합계 비중 ${pct(totalWeight)}</span>`) : html`<span class="evb-inout-note">${emptyText}</span>`}</div>
    ${count > 0 && html`<ul class="evb-inout-list">${rows.map((r, i) => html`
        <li key=${(r.cusip || r.issuer) + i}><span class="evb-issuer-name" title=${nameTip(r)}>${fullName(r.issuer)}</span>
          <span class="evb-weight num"><${WeightBar} value=${r[field]} max=${max} tone="neutral" /><span>${pct(r[field])}</span></span></li>`)}
        ${count > rows.length && html`<li class="evb-inout-rest faint">외 ${num(count - rows.length)}개 종목</li>`}</ul>`}
  </div>`;
}

function mergeOptions(oldL, newL) {
  const key = o => `${o.cusip || o.issuer}|${String(o.put_call || '').toLowerCase()}`;
  const map = new Map();
  for (const o of objs(oldL)) map.set(key(o), { issuer: o.issuer, cusip: o.cusip, put_call: o.put_call, old: o.underlying_value_usd, sharesOld: o.shares_underlying });
  for (const o of objs(newL)) {
    const cur = map.get(key(o)) || { issuer: o.issuer, cusip: o.cusip, put_call: o.put_call };
    map.set(key(o), { ...cur, new: o.underlying_value_usd, sharesNew: o.shares_underlying });
  }
  return [...map.values()];
}

/** 최근 4개 분기 회전율의 계산: 매수 합계와 매도 합계 중 작은 쪽 ÷ 다섯 분기말 평균 보유액 */
function TurnoverTtm({ t, quarterly, annualized }) {
  if (!t || !isNum(t.value)) return null;
  const buys = t.buys_usd, sells = t.sells_usd, avg = t.avg_equity_value_usd;
  const useBuys = isNum(buys) && isNum(sells) ? buys <= sells : null;
  const small = useBuys == null ? null : useBuys ? buys : sells;
  const ps = list(t.periods).filter(p => /^\d{4}-\d{2}/.test(p)).sort();
  return html`<${Sec} title="최근 4개 분기 회전율" note=${ps.length > 1 ? `${quarterEnd(ps[0])}~${quarterEnd(ps.at(-1))} · 분기말 ${ps.length}개` : null}>
    <div class="evb-panel">
      ${isNum(small) && isNum(avg) ? html`<div class="evb-eq" role="img" aria-label=${`${useBuys ? '매수' : '매도'} 합계 ${usd(small)} 나누기 평균 보유액 ${usd(avg)}은 ${pct(t.value)}`}>
          <span class="evb-eq-term"><b class="num" title=${usdExact(small)}>${usd(small)}</b><span>${useBuys ? '매수' : '매도'} 합계(작은 쪽)</span></span>
          <span class="evb-eq-op" aria-hidden="true">÷</span>
          <span class="evb-eq-term"><b class="num" title=${usdExact(avg)}>${usd(avg)}</b><span>분기말 평균 보유액</span></span>
          <span class="evb-eq-op" aria-hidden="true">=</span>
          <span class="evb-eq-term is-result"><b class="num">${pct(t.value)}</b><span>회전율</span></span>
        </div>`
        : html`<div class="evb-eq"><span class="evb-eq-term is-result"><b class="num">${pct(t.value)}</b><span>회전율</span></span></div>`}
      ${isNum(buys) && isNum(sells) && html`<p class="evb-reading">같은 4개 분기의 매수 합계는 <b class="num" title=${usdExact(buys)}>${usd(buys)}</b>, 매도 합계는 <b class="num" title=${usdExact(sells)}>${usd(sells)}</b>입니다.
        작은 쪽만 쓰므로 한쪽으로만 늘어난 ${useBuys ? '순매도' : '순매수'}분은 회전율에 들어가지 않습니다.</p>`}
    </div>
    ${isNum(t.value_ex_identifier_changes) && html`<${Quiet} icon="info">종목코드 변경으로 의심되는 금액을 빼면 ${pct(t.value_ex_identifier_changes)}입니다.<//>`}
    ${(isNum(quarterly) || isNum(annualized)) && html`<${Quiet}>참고: 이 분기 하나의 회전율은 ${pct(quarterly)}${isNum(annualized) ? `(연환산 ${pct(annualized)})` : ''}입니다. 연환산 값은 한 분기를 4배 한 것이라 연간 회전율로 쓰지 않습니다.<//>`}
  <//>`;
}

/** 같은 분기에 사라진 종목코드와 같은 발행인의 새 종목코드: 종목코드 변경·주식 종류 교체일 수 있어 매매로 단정하지 않는다 */
function IdentifierChanges({ rows, exTurnover }) {
  if (!rows.length) return null;
  return html`<${Sec} title="종목코드 변경 의심" note=${`${num(rows.length)}건`}>
    <ul class="evb-idch">${rows.map((r, i) => html`<li key=${i}>
      <div class="evb-idch-top"><b title=${issuerFull(r.issuer)}>${fullName(r.issuer)}</b>${r.shares_unchanged && html`<${Chip} tone="neutral" outline class="evb-tag">주식 수 같음<//>`}</div>
      <div class="evb-idch-ids mono">${list(r.exited_cusips).join(', ') || DASH}<span class="evb-ba-arrow" aria-hidden="true"> → </span>${list(r.new_cusips).join(', ') || DASH}</div>
      <div class="evb-idch-sub">${r.basis ? plain(r.basis) : ''}${isNum(r.matched_usd) ? `${r.basis ? ' · ' : ''}매매가 아닐 수 있는 금액 ${usd(r.matched_usd)}` : ''}</div>
    </li>`)}</ul>
    <${Quiet} icon="info">사라진 종목과 새 종목을 그대로 두면 전량 매도와 신규 편입으로 잡혀 회전율이 부풉니다.${isNum(exTurnover) ? ` 이 금액을 빼면 이 분기 회전율은 ${pct(exTurnover)}입니다.` : ''}<//>
  <//>`;
}

/** 두 분기 공시의 품질을 한 줄로: 모두 이상 없으면 짧게, 아니면 걸린 것만 */
function FilingsLine({ f, periods }) {
  if (!f || (!f.old && !f.new)) return null;
  const issues = [];
  for (const [side, p] of [['old', periods?.[0]], ['new', periods?.[1]]]) {
    const x = f[side];
    if (!x) continue;
    const q = p ? periodLabel(p) : side === 'old' ? '직전 분기' : '이번 분기';
    if (x.composition_label && x.composition_label !== '원본') issues.push(`${q}: ${x.composition_label}`);
    if (isNum(x.days_past_deadline) && x.days_past_deadline > 0) issues.push(`${q}: ${x.deadline_status || deadlineWord(x.days_past_deadline)}`);
    if (x.reconciled === false) issues.push(`${q}: 표지 합계와 다름`);
    if (x.confidential_omitted === true) issues.push(`${q}: 일부 종목 비공개`);
    if (x.report_type && x.report_type !== '13F HOLDINGS REPORT') issues.push(`${q}: ${FILING_REPORT_TYPES[x.report_type] || '그 밖의 보고 유형'}`);
    if (isNum(x.excluded_rows) && x.excluded_rows > 0) issues.push(`${q}: 계산에서 뺀 행 ${num(x.excluded_rows)}개`);
  }
  return issues.length
    ? html`<p class="evb-verify is-off"><${Icon} name="alert" size=${14} /><span>두 분기 공시에서 확인할 점: ${issues.join(' · ')}</span></p>`
    : html`<p class="evb-verify"><${Icon} name="shieldCheck" size=${14} /><span>두 분기 공시 모두 원본 그대로이고, 기한 안에 냈고, 표지 합계와 일치합니다.</span></p>`;
}

function CompareBody({ e, m, compact }) {
  const d = e.data || {};
  const v = d.equity_value_usd || {}, n = d.n_equity_positions || {}, t10 = d.top10_weight || {}, mx = d.max_position || {};
  const dv = isNum(v.old) && isNum(v.new) ? v.new - v.old : null;
  const dn = isNum(n.old) && isNum(n.new) ? n.new - n.old : null;
  const sameMax = mx.old && mx.new && (mx.old.cusip || mx.old.issuer) === (mx.new.cusip || mx.new.issuer);
  const flow = d.net_flow_ratio;
  const ttm = d.turnover_ttm && typeof d.turnover_ttm === 'object' && isNum(d.turnover_ttm.value) ? d.turnover_ttm : null;
  const classes = list(mx.new?.cusips).length;
  const kpis = [
    { label: '주식 보유액', value: html`<${Money} v=${v.new} />`,
      sub: !isNum(v.old) ? null : isNum(d.equity_value_change_pct) ? html`<span title=${usdExact(v.old)}>${usd(v.old)}</span>에서 ${pct(d.equity_value_change_pct, { signed: true })}` : `직전 ${usd(v.old)}` },
    { label: '순매매 비율', value: pct(flow, { signed: true }),
      sub: !isNum(flow) ? null : shown(flow) < 0 ? '직전 분기 보유액 대비 순매도' : shown(flow) > 0 ? '직전 분기 보유액 대비 순매수' : '순매매가 거의 없음' },
    ttm ? { label: '최근 4개 분기 회전율', value: pct(ttm.value), sub: isNum(d.quarterly_turnover) ? `이 분기 하나는 ${pct(d.quarterly_turnover)}` : '보유내역 기반 추정', tip: METRICS.turnover_ttm?.help }
      : { label: '보유내역 기반 회전율 추정', value: pct(d.annualized_turnover), sub: isNum(d.quarterly_turnover) ? `연환산 · 분기 ${pct(d.quarterly_turnover)}` : '연환산' },
    { label: '보유 종목 수', value: cnt(n.new), sub: dn == null ? null : dn === 0 ? '직전 분기와 같음' : `${cnt(n.old)}에서 ${signedCnt(dn)}` },
    { label: '상위 10종목 비중', value: pct(t10.new), sub: isNum(t10.old) && isNum(t10.new) ? `${pct(t10.old)}에서 ${pp(t10.new - t10.old)}` : null },
    { label: '단일 발행인 최대 비중', value: pct(mx.new?.weight), tip: METRICS.max_position_weight?.help,
      sub: mx.new ? html`<span title=${issuerFull(mx.new.issuer)}>${issuerName(mx.new.issuer)}</span>${classes > 1 ? ` · 주식 종류 ${classes}개 합산` : ''}${isNum(mx.old?.weight) && html` · 직전 ${sameMax ? '' : issuerName(mx.old.issuer) + ' '}${pct(mx.old.weight)}`}` : null },
  ];
  if (compact) {
    return html`<${Kpis} items=${kpis.slice(0, 4)} cols=${4} />
      <${Decomposition} dv=${dv} price=${d.price_effect_usd} trade=${d.trade_effect_usd} />`;
  }
  const options = mergeOptions(d.option_positions_old, d.option_positions_new);
  const splits = objs(d.split_adjusted_positions);
  const newTop = objs(d.new_positions_top5), outTop = objs(d.exited_positions_top5);
  const nNew = isNum(d.new_positions_count) ? d.new_positions_count : newTop.length, nOut = isNum(d.exited_positions_count) ? d.exited_positions_count : outTop.length;
  const unpriced = d.unpriced_rows_excluded && typeof d.unpriced_rows_excluded === 'object' ? d.unpriced_rows_excluded : null;
  const unpricedText = unpriced ? [['old', d.period_old], ['new', d.period_new]]
    .filter(([k]) => isNum(unpriced[k]?.rows) && unpriced[k].rows > 0)
    .map(([k, p]) => `${p ? periodLabel(p) : k === 'old' ? '직전 분기' : '이번 분기'} ${num(unpriced[k].rows)}개 행${isNum(unpriced[k].value_usd) && unpriced[k].value_usd > 0 ? `(${usd(unpriced[k].value_usd)})` : ''}`).join(', ') : '';
  return html`
    <${Kpis} items=${kpis} />
    <${FilingsLine} f=${d.filings} periods=${[d.period_old, d.period_new]} />
    <${Decomposition} dv=${dv} price=${d.price_effect_usd} trade=${d.trade_effect_usd} residual=${d.identity_residual_usd} />
    <${TurnoverTtm} t=${ttm} quarterly=${d.quarterly_turnover} annualized=${d.annualized_turnover} />
    <${IdentifierChanges} rows=${objs(d.identifier_changes)} exTurnover=${d.quarterly_turnover_ex_identifier_changes} />
    <${PositionsSection} d=${d} display=${e.display} />
    ${unpricedText && html`<${Quiet} icon="info">주가를 알 수 없는 행(주식 수가 0이거나 금액이 없는 행)은 보유액·회전율 계산에서 뺐습니다: ${unpricedText}.<//>`}
    <${Sec} title="신규 편입 · 전량 매도">
      ${nNew + nOut > 0 ? html`<div class="evb-inout-grid">
        <${InOutList} title="신규 편입" count=${nNew} rows=${newTop} field="weight_new" totalWeight=${d.new_positions_total_weight} emptyText="새로 편입한 종목이 없습니다." />
        <${InOutList} title="전량 매도" count=${nOut} rows=${outTop} field="weight_old" emptyText="전량 매도한 종목이 없습니다." />
      </div>` : html`<${Quiet}>두 분기 사이에 새로 편입하거나 전량 매도한 종목이 없습니다.<//>`}
    <//>
    <${Sec} title="옵션 포지션" note=${options.length ? '금액은 기초자산 기준' : null}>
      ${options.length ? html`<${OptionsTable} rows=${options} />
        <${Quiet}>옵션은 주식 보유액과 비중 계산에 넣지 않았습니다.${isNum(d.option_value_share) ? ` 이번 분기 옵션 비중은 기초자산 기준 ${pct(d.option_value_share)}입니다.` : ''}<//>`
        : html`<${Quiet}>두 분기 모두 옵션 포지션이 없습니다.<//>`}
    <//>
    ${splits.length > 0 && html`<${Sec} title="주식 분할 보정">
      <ul class="evb-splits">${splits.map((s, i) => html`<li key=${i}><${Icon} name="split" size=${14} />
        <span><b title=${issuerFull(s.issuer)}>${issuerName(s.issuer)}</b> — ${isNum(s.ratio) ? `${num(s.ratio, Number.isInteger(s.ratio) ? 0 : 2)}대 1 ` : ''}주식 분할로 보고, 직전 분기 주식 수를 분할 기준으로 맞춰 계산했습니다.</span></li>`)}</ul>
    <//>`}
    <${FirmWideNote} m=${m} />`;
}

/* ───────────────────────── 가정 수치 점검 ───────────────────────── */

function ChecksBody({ e, m, compact, onOpen }) {
  const checks = objs(e.data?.checks);
  if (!checks.length) return html`<${Quiet}>점검 결과가 아직 없습니다.<//>`;
  const by = k => checks.filter(c => c.status === k).length;
  const items = checks.map(c => {
    const a = m?.assumptionById?.[c.assumption_id];
    const q = c.status === 'NOT_MEASURABLE' || isQualitative(c);
    const own = measureTexts(c);
    // 서버가 화면용 문구(측정값·기준)를 주면 그것을 쓴다. 예전 실행은 화면에서 만든다.
    const t = { ...own, value: c.value_text && c.value_text !== '측정 불가' ? c.value_text : own.value, criterion: c.criterion_text || own.criterion };
    return { c, a, q, t, st: checkStatus(c.status, m?.mode) || checkStatus('NOT_MEASURABLE', m?.mode),
      metric: c.metric_label || (METRICS[c.metric] ? METRICS[c.metric].label : ''),
      name: a?.label && !/…$/.test(a.label) ? a.label : c.label || (q ? '정성 항목' : metricName(c.metric)) };
  });
  const nameOf = r => html`<span class="evb-check-name" title=${r.a?.statement}><span class="evb-asm-id mono">${r.c.assumption_id}</span>${r.name}</span>`;
  if (compact) {
    return html`<ul class="evb-checks is-dense">${items.map(r => html`
      <li class=${cx('evb-check-row', 'tone-' + r.st.tone)} key=${r.c.assumption_id}>
        ${nameOf(r)}
        <span class="evb-check-inline num">${r.q ? html`<span class="faint">추가 질의로 확인</span>`
          : html`<b class=${r.c.status === 'FAIL' ? 'is-fail' : ''}>${r.t.value}</b><span class="faint">기준 ${r.t.criterion || DASH}</span>`}</span>
        <${Chip} def=${r.st} dot class="evb-tag" />
      </li>`)}</ul>`;
  }
  return html`
    <p class="evb-lead">공시 수치로 잴 수 있는 가정 ${by('PASS') + by('FAIL')}개 중 ${by('PASS')}개가 기준을 충족하고 ${by('FAIL')}개가 기준을 벗어났습니다.${' '}
      ${by('NOT_MEASURABLE') > 0 && html`<span class="evb-lead-sub">${by('NOT_MEASURABLE')}개는 공시로 잴 수 없는 정성 항목입니다.</span>`}</p>
    <ul class="evb-checks">${items.map(r => {
      const { c, a, q, st, t } = r;
      const bullet = !q && ['<=', '>=', '<', '>', 'between'].includes(c.operator) && isNum(c.value) && isNum(c.threshold);
      const refs = list(c.evidence_ids).filter(id => id && id !== e.id);
      return html`<li class=${cx('evb-check', 'tone-' + st.tone)} key=${c.assumption_id}>
        <div class="evb-check-top">${nameOf(r)}<${Chip} def=${st} dot /></div>
        ${q ? html`<p class="evb-check-note">${a?.statement ? plain(a.statement) + ' ' : ''}<span class="faint">공시 수치로 잴 수 없어 추가 질의로 확인합니다.</span></p>`
          : html`<div class="evb-check-nums">
              <dl class="evb-check-kv">
                <div><dt>측정값</dt><dd class=${cx('num', c.status === 'FAIL' && 'is-fail')}>${t.value}</dd></div>
                <div><dt>기준</dt><dd class="num">${t.criterion || DASH}</dd></div>
              </dl>
              ${bullet && html`<${BulletBar} value=${c.value} threshold=${c.threshold} thresholdHigh=${c.threshold_high} operator=${c.operator}
                tone=${st.tone} format=${x => metricValue(METRICS[c.metric], x, { precise: t.precise })} width=${168} />`}
            </div>
            ${(r.metric || refs.length > 0) && html`<div class="evb-check-meta">
              ${r.metric && html`<span class="evb-check-metric">${r.metric}</span>`}
              ${refs.length > 0 && html`<span class="evb-check-refs"><span class="faint">계산 근거</span>${refs.map(id => onOpen
                ? html`<${EvChip} key=${id} id=${id} m=${m} onOpen=${onOpen} />` : html`<span class="ref ref-ev" key=${id}>${id}</span>`)}</span>`}
            </div>`}`}
      </li>`;
    })}</ul>
    <${FirmWideNote} m=${m} />`;
}

/* ───────────────────────── 분기 추이 ───────────────────────── */

/** 가정에 이 지표의 수치 기준이 있으면 차트 기준선으로 쓴다 */
function thresholdOf(m, metric) {
  const a = list(m?.assumptions).find(x => x.metric === metric && isNum(x.threshold) && ['<=', '>=', '<', '>'].includes(x.operator));
  if (!a) return null;
  const whole = Number.isInteger(Math.round(a.threshold * 1e6) / 1e4);
  return { value: a.threshold, op: a.operator, label: `기준 ${pct(a.threshold, { digits: whole ? 0 : 1, signed: METRICS[metric]?.unit === 'pct_signed' })}` };
}

/** 추이 풀이 1~2문장. 구간 누적 변화(window)가 있으면 보유액 변화는 그 구역이 같은 기준으로 말하므로 여기서는 뺀다. */
function trendReading(rows, { withValue = true } = {}) {
  const flows = rows.filter(r => isNum(r.net_flow_ratio));
  const out = [];
  if (flows.length) {
    const sells = flows.filter(r => shown(r.net_flow_ratio) < 0).length, buys = flows.filter(r => shown(r.net_flow_ratio) > 0).length;
    let streak = 0;
    for (let i = flows.length - 1; i >= 0 && shown(flows[i].net_flow_ratio) < 0; i -= 1) streak += 1;
    let s = sells === 0 && buys === 0 ? `${flows.length}개 분기 동안 순매매가 거의 없었습니다.`
      : sells >= buys ? `${flows.length}개 분기 중 ${sells}개 분기가 순매도였습니다.` : `${flows.length}개 분기 중 ${buys}개 분기가 순매수였습니다.`;
    if (streak >= 2 && streak < flows.length) s = s.replace(/였습니다\.$/, `였고, 최근 ${streak}개 분기는 연속 순매도입니다.`);
    out.push(s);
  }
  const a = rows[0], b = rows.at(-1);
  if (withValue && rows.length > 1 && isNum(a.equity_value_usd) && isNum(b.equity_value_usd) && a.equity_value_usd > 0) {
    const chg = b.equity_value_usd / a.equity_value_usd - 1;
    out.push(`주식 보유액은 ${periodLabel(a.period)} ${usd(a.equity_value_usd)}에서 ${periodLabel(b.period)} ${usd(b.equity_value_usd)}로 ${pct(Math.abs(chg))} ${chg < 0 ? '줄었습니다' : '늘었습니다'}.`);
  }
  return out;
}

const pct0 = (x, signed) => (Math.round(x * 100) === 0 ? '0%' : pct(x, { digits: 0, signed }));
/** 기준선이 있는 차트의 값 표기: 정수 %로 반올림하면 기준과 같아 보이는 값(19.5% 대 기준 20%)은 소수 한 자리까지 적는다 */
const pctNear = (x, t, signed) => (t && isNum(x) && isNum(t.value) && x !== t.value && Math.round(x * 100) === Math.round(t.value * 100)
  ? pct(x, { digits: 1, signed }) : pct0(x, signed));

function TrendChart({ title, latest, note, items, format, threshold }) {
  return html`<figure class="evb-chart">
    <figcaption><span class="evb-chart-title">${title}</span>${note && html`<span class="evb-chart-note">${note}</span>`}<b class="evb-chart-latest num">${latest}</b></figcaption>
    <${BarSeries} items=${items} format=${format} threshold=${threshold} height=${132} highlightLast=${false} />
  </figure>`;
}

/** 구간 누적 변화: 첫 분기말부터 마지막 분기말까지 보유액 변화를 주가 효과와 매매 효과로 나눈 합계 */
function WindowSection({ w }) {
  if (!w || !isNum(w.price_effect_usd) || !isNum(w.trade_effect_usd)) return null;
  const dv = isNum(w.change_usd) ? w.change_usd : isNum(w.equity_value_start_usd) && isNum(w.equity_value_end_usd) ? w.equity_value_end_usd - w.equity_value_start_usd : null;
  const reading = decompositionReading(dv, w.price_effect_usd, w.trade_effect_usd);
  const n = isNum(w.quarters) ? w.quarters : null;
  return html`<${Sec} title="구간 누적 변화" note=${w.period_start && w.period_end ? `${quarterEnd(w.period_start)} → ${quarterEnd(w.period_end)}${n ? ` · ${num(n)}개 분기` : ''}` : null}>
    <div class="evb-panel">
      ${isNum(w.equity_value_start_usd) && isNum(w.equity_value_end_usd) && html`<div class="evb-window-top">
        <span class="evb-window-label">주식 보유액</span>
        <${BeforeAfter} a=${html`<span title=${usdExact(w.equity_value_start_usd)}>${usd(w.equity_value_start_usd)}</span>`} b=${html`<span title=${usdExact(w.equity_value_end_usd)}>${usd(w.equity_value_end_usd)}</span>`} />
        ${isNum(w.change_pct) && html`<b class=${cx('evb-window-chg num', w.change_pct < 0 && 'is-down')}>${pct(w.change_pct, { signed: true })}</b>`}
      </div>`}
      <${SplitBar} parts=${effectParts(w.price_effect_usd, w.trade_effect_usd)} format=${usdS} />
      ${(reading || isNum(w.net_selling_quarters)) && html`<p class="evb-reading">${reading}${isNum(w.net_selling_quarters) && n
        ? `${reading ? ' ' : ''}${num(n)}개 분기 중 ${num(w.net_selling_quarters)}개 분기가 순매도였습니다.` : ''}</p>`}
    </div>
  <//>`;
}

/** 보유 기간: 지금 보유한 발행인마다 연속 보유한 분기 수(최근 13개 분기말 안에서 셈) */
function HoldingAgeSection({ age, rows, compact, standalone }) {
  const all = objs(rows).sort((a, b) => (b.weight ?? 0) - (a.weight ?? 0));
  const { limit, toggle } = useMore(all.length, compact ? 0 : 8);
  if (!age || !isNum(age.holding_age_quarters)) return null;
  const span = isNum(age.quarter_ends) ? Math.max(1, age.quarter_ends - 1) : Math.max(1, ...all.map(r => r.quarters_held || 0));
  const kpis = [
    { label: '평균 보유 기간', value: `${num(age.holding_age_quarters, Number.isInteger(age.holding_age_quarters) ? 0 : 1)}분기`, sub: '보유액 가중', tip: METRICS.holding_age_quarters?.help },
    { label: '1년 이상 보유 비중', value: pct(age.held_4q_share), sub: '4개 분기 전부터 계속 보유', tip: METRICS.held_4q_share?.help },
    { label: '2년 이상 보유 비중', value: pct(age.held_8q_share), sub: '8개 분기 전부터 계속 보유', tip: METRICS.held_8q_share?.help },
  ];
  const body = html`
    <${Kpis} items=${kpis} />
    ${all.length > 0 && !compact && html`<div class="evb-table table-wrap"><table class="table table-compact evb-age">
      <thead><tr><th>발행인</th><th class="r">비중</th><th>연속 보유</th><th class="r evb-wide-only">보유 시작</th></tr></thead>
      <tbody>${all.slice(0, limit).map((r, i) => html`<tr key=${(r.issuer_code || r.cusip || r.issuer) + i}>
        <td><span class="evb-issuer-name" title=${nameTip(r)}>${fullName(r.issuer)}</span></td>
        <td class="r">${pct(r.weight)}</td>
        <td><span class="evb-age-cell"><${WeightBar} value=${r.quarters_held} max=${span} tone="neutral" />
          <span class="num">${num(r.quarters_held)}분기</span>${r.whole_window && html`<span class="evb-age-all" title="집계 구간의 첫 분기말부터 보유했습니다. 실제로는 더 오래 보유했을 수 있습니다">구간 내내</span>`}</span></td>
        <td class="r num evb-wide-only">${r.held_since ? `${periodLabel(r.held_since)}${r.whole_window ? ' 이전' : ''}` : DASH}</td>
      </tr>`)}</tbody></table></div>`}
    ${!compact && all.length > 0 && toggle(`${num(all.length)}개 발행인 모두 보기`, '비중이 큰 8개만 보기')}
    ${!compact && html`<${Quiet} icon="info">최근 ${isNum(age.quarter_ends) ? `${num(age.quarter_ends)}개 분기말` : '13개 분기말'}${age.period_start && age.period_end ? `(${periodLabel(age.period_start)}~${periodLabel(age.period_end)})` : ''} 안에서만 세므로 실제 보유 기간은 이보다 길 수 있습니다.${isNum(age.whole_window_share) ? ` 구간 내내 보유한 발행인의 비중은 ${pct(age.whole_window_share)}입니다.` : ''}${isNum(age.new_this_quarter_share) && age.new_this_quarter_share > 0 ? ` 이번 분기에 새로 편입한 비중은 ${pct(age.new_this_quarter_share)}입니다.` : ''}<//>`}`;
  return standalone ? body : html`<${Sec} title="보유 기간" note=${age.period_end ? `${periodLabel(age.period_end)} 보유 기준` : null}>${body}<//>`;
}

/** 분기 추이 자료 없이 보유 기간만 계산한 근거 */
function HoldingAgeBody({ e, m, compact }) {
  const d = e.data || {};
  const top = objs(e.display?.holding_age_positions);
  return html`
    ${!compact && html`<p class="evb-lead">지금 보유한 발행인을 보유액으로 가중하면 평균 ${num(d.holding_age_quarters, Number.isInteger(d.holding_age_quarters) ? 0 : 1)}분기째 들고 있습니다.${' '}
      <span class="evb-lead-sub">${isNum(d.held_8q_share) ? `보유액의 ${pct(d.held_8q_share)}는 2년 넘게 빠짐없이 보유해 온 발행인입니다.` : ''}</span></p>`}
    <${HoldingAgeSection} age=${d} rows=${top} compact=${compact} standalone />
    ${!compact && html`<${FirmWideNote} m=${m} />`}`;
}

function TrendBody({ e, m, compact }) {
  const d = e.data || {};
  const rows = objs(d.rows).filter(r => r.period);
  if (!rows.length) return isNum(d.holding_age_quarters) ? html`<${HoldingAgeBody} e=${e} m=${m} compact=${compact} />` : html`<${Quiet}>표시할 분기가 없습니다.<//>`;
  const last = rows.at(-1);
  const [lead, sub] = trendReading(rows, { withValue: !(d.window && isNum(d.window.price_effect_usd)) });
  // 회전율: 최근 4개 분기 회전율이 있으면 그것을(연간 기준과 견줄 수 있는 값), 없으면(예전 실행) 분기 회전율의 연환산 값을
  const ttmKey = rows.some(r => isNum(r.turnover_ttm)) ? 'turnover_ttm' : 'annualized_turnover';
  const ttmByPeriod = new Map(objs(e.display?.turnover_ttm).filter(t => t.period).map(t => [t.period, t]));
  const tFlow = thresholdOf(m, 'net_flow_ratio'), tTurn = thresholdOf(m, ttmKey);
  const breach = (t, x) => t && isNum(x) && (t.op === '<=' ? x > t.value : x < t.value);
  const lab = r => periodShort(r.period);
  const hasMax = rows.some(r => isNum(r.max_position_weight));
  const flowChart = html`<${TrendChart} title="순매매 비율" note="직전 분기 보유액 대비" latest=${pct(last.net_flow_ratio, { signed: true })} threshold=${tFlow}
    format=${x => pctNear(x, tFlow, true)}
    items=${rows.map(r => {
      const sgn = isNum(r.net_flow_ratio) ? shown(r.net_flow_ratio) : 0;
      return { label: lab(r), value: r.net_flow_ratio, title: periodLabel(r.period), tone: sgn < 0 ? 'bad' : sgn > 0 ? 'good' : 'neutral', dim: Boolean(tFlow) && !breach(tFlow, r.net_flow_ratio) };
    })} />`;
  if (compact) return html`${lead && html`<p class="evb-lead">${lead}</p>`}<div class="evb-charts">${flowChart}</div>`;
  const overTurn = tTurn ? rows.filter(r => breach(tTurn, r[ttmKey])).length : 0;
  const ttmNote = ttmKey === 'turnover_ttm' ? '보유내역 기반 추정' : '연환산';
  const turnTip = r => {
    const t = ttmByPeriod.get(r.period);
    return t && isNum(t.buys_usd) && isNum(t.sells_usd) ? `매수 ${usd(t.buys_usd)} · 매도 ${usd(t.sells_usd)} · 평균 보유액 ${usd(t.avg_equity_value_usd)}` : '';
  };
  return html`
    ${lead && html`<p class="evb-lead">${lead}${sub && html` <span class="evb-lead-sub">${sub}</span>`}</p>`}
    <div class="evb-charts">
      <${TrendChart} title="주식 보유액" note="억 달러" latest=${usd(last.equity_value_usd)} format=${x => num(x / 1e8)}
        items=${rows.map((r, i) => ({ label: lab(r), value: r.equity_value_usd, tone: i === rows.length - 1 ? 'ink' : 'neutral', title: periodLabel(r.period) }))} />
      ${flowChart}
      <${TrendChart} title=${ttmKey === 'turnover_ttm' ? '최근 4개 분기 회전율' : '보유내역 기반 회전율 추정'} note=${tTurn && overTurn > 0 ? `${ttmNote} · ${overTurn}개 분기가 기준 초과` : ttmNote}
        latest=${pct(last[ttmKey])} threshold=${tTurn} format=${x => pctNear(x, tTurn)}
        items=${rows.map(r => ({ label: lab(r), value: r[ttmKey], tone: breach(tTurn, r[ttmKey]) ? 'warn' : 'neutral', title: periodLabel(r.period), note: turnTip(r) }))} />
    </div>
    <${WindowSection} w=${d.window} />
    <${HoldingAgeSection} age=${d.holding_age} rows=${e.display?.holding_age_positions} />
    <${Sec} title="분기별 수치" note="최신 분기부터">
      <div class="evb-table table-wrap"><table class="table table-compact evb-trend-table">
        <thead><tr><th>분기</th><th class="r">보유액<span class="evb-th-unit">달러</span></th><th class="r">순매매</th>
          <th class="r" title=${METRICS[ttmKey]?.label}>${ttmKey === 'turnover_ttm' ? html`<span class="evb-wide-only">4분기 </span>회전율` : '회전율 추정'}</th><th class="r">종목 수</th><th class="r evb-wide-only">상위 10</th>
          ${hasMax && html`<th class="r evb-wide-only" title=${METRICS.max_position_weight.label}>최대 발행인</th>`}<th class="r">옵션</th></tr></thead>
        <tbody>${rows.slice().reverse().map(r => html`<tr key=${r.period}>
          <td class="evb-q num" title=${periodLabel(r.period)}>${periodShort(r.period)}${r.composition_label && r.composition_label !== '원본'
            ? html`<span class="evb-q-flag" title=${r.composition_label}>정정</span>` : null}${isNum(r.days_past_deadline) && r.days_past_deadline > 0
            ? html`<span class="evb-q-flag" title=${`제출 ${deadlineWord(r.days_past_deadline)}`}>지연</span>` : null}</td>
          <td class="r" title=${usdExact(r.equity_value_usd)}>${moneyCell(r.equity_value_usd)}</td>
          <td class=${cx('r', breach(tFlow, r.net_flow_ratio) && 'evb-warn')}>${pct(r.net_flow_ratio, { signed: true })}</td>
          <td class=${cx('r', breach(tTurn, r[ttmKey]) && 'evb-warn')} title=${turnTip(r) || undefined}>${pct(r[ttmKey])}</td>
          <td class="r">${num(r.n_equity_positions)}</td>
          <td class="r evb-wide-only">${pct(r.top10_weight)}</td>
          ${hasMax && html`<td class="r evb-wide-only" title=${r.max_position_issuer ? issuerFull(r.max_position_issuer) : undefined}>${pct(r.max_position_weight)}</td>`}
          <td class="r">${isNum(r.option_rows) ? (r.option_rows > 0 ? `${num(r.option_rows)}건` : html`<span class="faint">없음</span>`) : DASH}</td>
        </tr>`)}</tbody></table></div>
      <${Quiet}>${ttmKey === 'turnover_ttm' ? '회전율은 그 분기로 끝나는 최근 4개 분기의 매수·매도 중 작은 쪽을 다섯 분기말 평균 보유액으로 나눈 추정치입니다.' : '회전율은 보유내역 변화로 추정한 연환산 값입니다.'}${(tFlow || tTurn) ? ` 색으로 표시한 값은 가정의 기준(${[tFlow && `순매매 ${tFlow.label.replace('기준 ', '')} 이상`, tTurn && `회전율 ${tTurn.label.replace('기준 ', '')} 이하`].filter(Boolean).join(', ')})을 벗어난 분기입니다.` : ''}<//>
    <//>
    <${FirmWideNote} m=${m} />`;
}

/* ───────────────────────── 종목 상세 ───────────────────────── */

function PositionBody({ e, m, compact }) {
  const d = e.data || {};
  const isNew = d.status === 'new', isOut = d.status === 'exited';
  const dvalue = isNum(d.value_old_usd) && isNum(d.value_new_usd) ? d.value_new_usd - d.value_old_usd : null;
  const dw = isNum(d.weight_change_pp) ? d.weight_change_pp : isNum(d.weight_old) && isNum(d.weight_new) ? d.weight_new - d.weight_old : null;
  const dshare = isNum(d.shares_old) && isNum(d.shares_new) && d.shares_old > 0 ? d.shares_new / d.shares_old - 1 : null;
  const from = (old, change, first) => (isNew ? (first ? '직전 분기에는 보유하지 않음' : null) : isOut ? html`직전 ${old}` : html`${old}에서 ${change}`);
  const kpis = [
    { label: '비중', value: isOut ? DASH : pct(d.weight_new), sub: from(pct(d.weight_old), isNum(dw) ? pp(dw) : DASH, true) },
    { label: '주식 수', value: isOut ? '0주' : cnt(d.shares_new, '주'),
      sub: d.split_adjusted && !isNew && !isOut ? `직전 ${cnt(d.shares_old, '주')}(분할 전)` : from(cnt(d.shares_old, '주'), isNum(dshare) ? pct(dshare, { signed: true }) : DASH) },
    { label: '보유액', value: isOut ? DASH : html`<${Money} v=${d.value_new_usd} />`, sub: from(html`<span title=${usdExact(d.value_old_usd)}>${isNew || isOut ? usd(d.value_old_usd) : bare(usd(d.value_old_usd))}</span>`, isNum(dvalue) ? usdS(dvalue) : DASH) },
  ];
  const squeezed = !isNew && !isOut && isNum(dvalue) && dvalue < 0 && isNum(dw) && dw > 0;
  return html`
    <div class="evb-ident">
      ${d.cusip && html`<span class="evb-ident-id">CUSIP <span class="mono">${d.cusip}</span></span>`}
      <${Chip} def=${POSITION_STATUS[d.status] || { label: '계속 보유', tone: 'neutral' }} />
      ${d.split_adjusted && html`<${Chip} tone="neutral" outline><${Icon} name="split" size=${11} />분할 보정<//>`}
      ${d.identifier_change_suspect && html`<${Chip} tone="warn" outline>종목코드 변경 의심<//>`}
    </div>
    ${d.identifier_change_suspect && html`<${Notice} tone="warn" icon="alert">같은 분기에 같은 발행인의 다른 종목코드가 나타났습니다. 종목코드 변경이나 주식 종류 교체일 수 있어, 이 종목의 신규 편입·전량 매도를 실제 매매로 단정하지 않습니다.<//>`}
    <${Kpis} items=${kpis} />
    <${Sec} title="보유액 변화 분해" note=${isNum(dvalue) ? `보유액 변화 ${usdS(dvalue)}` : null}>
      <div class="evb-panel">
        <${SplitBar} parts=${effectParts(d.price_effect_usd, d.trade_effect_usd)} format=${usdS} />
        ${!compact && squeezed && html`<p class="evb-reading">보유액은 줄었는데 비중은 올랐습니다. 포트폴리오 전체 보유액이 이 종목보다 더 큰 폭으로 줄었기 때문입니다.</p>`}
        ${!compact && isNew && html`<p class="evb-reading">직전 분기에 없던 종목이라 보유액 전체가 매매 효과(매수)입니다.</p>`}
        ${!compact && isOut && html`<p class="evb-reading">이번 분기에 전량 매도해 직전 분기 보유액 전체가 매매 효과(매도)입니다.</p>`}
      </div>
    <//>
    ${d.split_adjusted && html`<${Notice} tone="neutral" icon="split">${isNum(d.split_ratio_guess) ? `${num(d.split_ratio_guess, Number.isInteger(d.split_ratio_guess) ? 0 : 2)}대 1 ` : ''}주식 분할이 있었던 것으로 보고, 직전 분기 주식 수와 주가를 분할 기준으로 맞춘 뒤 주가 효과와 매매 효과를 계산했습니다.<//>`}
    ${!compact && html`<${FirmWideNote} m=${m} />`}`;
}

/* ───────────────────────── 투자자문사 등록 정보 ───────────────────────── */

function AdviserBody({ e, m, compact }) {
  const d = e.data || {};
  const reg = d.sec_registered == null ? null : Boolean(d.sec_registered);
  const disc = d.adv_disclosures == null ? null : Boolean(d.adv_disclosures);
  return html`
    <dl class="kv evb-kv">
      <dt>법인명</dt><dd>${fullName(d.name)}</dd>
      <dt>CRD 번호</dt><dd class="num">${d.crd ?? DASH}</dd>
      <dt>SEC 등록 여부</dt><dd>${reg == null ? html`<span class="faint">확인 불가</span>` : html`<${Chip} tone=${reg ? 'good' : 'bad'} dot>${reg ? '등록됨' : '등록되지 않음'}<//>`}</dd>
      <dt>징계·분쟁 공시</dt><dd>${disc == null ? html`<span class="faint">확인 불가</span>` : html`<${Chip} tone=${disc ? 'bad' : 'good'} dot>${disc ? '해당 있음' : '해당 없음'}<//> <span class="faint">IAPD 기준, <span class="nowrap">조회일${e.fetched_at ? `(${dateOnly(e.fetched_at)})` : ''}</span> 현재</span>`}</dd>
      <dt>Form ADV 제출일</dt><dd class="num">${d.adv_filing_date || DASH}</dd>
      ${!compact && html`<dt>운용 안내서 기준일</dt><dd class="num">${d.latest_brochure_date || DASH} <span class="faint">Form ADV 2부</span></dd>`}
    </dl>
    ${!compact && html`<${Notice} tone="neutral" icon="clock">IAPD는 현재 시점의 정보만 보여 줍니다.${d.point_in_time === false && m?.asOf ? ' 과거 기준 시점으로 점검한 이 실행에서는 참고용입니다.' : ' 과거 어느 시점의 등록·징계 상태였는지는 이 자료로 알 수 없습니다.'}<//>`}
    ${isHttp(e.url) && html`<a class="btn evb-open" href=${e.url} target="_blank" rel="noopener noreferrer"><${Icon} name="external" />IAPD 공개 페이지 열기</a>`}`;
}

/* ───────────────────────── Form ADV 등록 사항 ───────────────────────── */

/** 직함(영문 원문) → 말. 모르는 직함이 섞이면 원문을 읽기 좋게 바꿔 쓴다(직함은 공시 원문이라 지어내지 않는다). */
const TITLE_WORDS = {
  CEO: 'CEO', 'CHIEF EXECUTIVE OFFICER': 'CEO', CIO: 'CIO', 'CHIEF INVESTMENT OFFICER': 'CIO', CFO: 'CFO', 'CHIEF FINANCIAL OFFICER': 'CFO',
  COO: 'COO', 'CHIEF OPERATING OFFICER': 'COO', CCO: '준법감시인', 'CHIEF COMPLIANCE OFFICER': '준법감시인', PRESIDENT: '사장', CHAIRMAN: '의장',
  'VICE PRESIDENT': '부사장', 'MANAGING MEMBER': '업무집행 사원', MEMBER: '사원', 'SOLE MEMBER': '단독 사원', TRUSTEE: '수탁자',
  'GENERAL PARTNER': '무한책임사원', 'LIMITED PARTNER': '유한책임사원', PARTNER: '파트너', 'MANAGING PARTNER': '대표 파트너', DIRECTOR: '이사',
  SECRETARY: '총무', TREASURER: '재무 담당', 'PORTFOLIO MANAGER': '포트폴리오 매니저', SHAREHOLDER: '주주', OWNER: '소유주', PRINCIPAL: '주요 임원',
};
function titleWords(raw) {
  const s = String(raw || '').trim();
  if (!s) return '';
  const parts = s.toUpperCase().split(/\s*(?:,|\/|;|&|\bAND\b)\s*/).map(x => x.replace(/\s+/g, ' ').trim()).filter(Boolean);
  if (parts.length && parts.every(p => TITLE_WORDS[p])) return [...new Set(parts.map(p => TITLE_WORDS[p]))].join(' · ');
  return issuerFull(s);
}
/** 사람 이름: 공시의 "AKRE, CHARLES, THOMAS" → "Charles Thomas Akre". 법인은 법인 이름 표기 규칙대로. */
function personName(raw, type) {
  const s = String(raw || '').replace(/\s+/g, ' ').trim();
  if (!s) return DASH;
  if (type === 'I' && s.includes(',') && !/[a-z]/.test(s)) {
    const [last, ...rest] = s.split(',').map(x => x.trim()).filter(Boolean);
    const cap = w => w.split(/([-'])/).map(p => (p.length > 1 ? p[0] + p.slice(1).toLowerCase() : p)).join('');
    const given = rest.flatMap(r => r.split(' ')).filter(Boolean).map(w => (/^[A-Z]$/.test(w) ? w + '.' : cap(w)));
    return [...given, cap(last)].join(' ').replace(/\b(Jr|Sr)\b\.?/g, '$1.');
  }
  return issuerFull(s).replace(/\b(JR|SR)\b\.?/g, m => `${m[0]}${m[1].toLowerCase()}.`);
}
/** 총명목 노출도 구간 "<10%", "10-149%", "150% or more" → 말 */
function bucketWord(b) {
  const s = String(b || '').trim();
  let x;
  if ((x = /^<\s*(\d+)\s*%$/.exec(s))) return `${x[1]}% 미만`;
  if ((x = /^(\d+)\s*[-–~]\s*(\d+)\s*%$/.exec(s))) return `${x[1]}~${x[2]}%`;
  if ((x = /^(?:>=?|≥)?\s*(\d+)\s*%\s*(?:or more|\+|이상)?$/i.exec(s))) return `${x[1]}% 이상`;
  return '그 밖의 구간';
}

/** 규제 기준 운용자산 추이(분기말마다 공개돼 있던 값). 1년 변화율에 쓴 두 시점을 진하게. */
function AumHistory({ history, rc }) {
  const rows = objs(history).filter(h => h.date && isNum(h.raum_total_usd)).sort((a, b) => String(a.date).localeCompare(String(b.date)));
  if (rows.length < 2) return null;
  const marks = rc && !rc.same_filing ? new Set([rc.from_date, rc.to_date]) : null;
  const items = rows.map((h, i) => ({
    label: periodShort(h.date), title: `${quarterEnd(h.date)} 시점`, value: h.raum_total_usd, note: h.adv_filing_date ? `Form ADV ${h.adv_filing_date} 제출분` : '',
    tone: i === rows.length - 1 ? 'ink' : 'neutral', dim: marks ? !marks.has(h.date) : false,
  }));
  return html`
    <div class="evb-charts"><${TrendChart} title="규제 기준 운용자산" note="분기말마다 공개돼 있던 값 · 억 달러" latest=${usd(rows.at(-1).raum_total_usd)} items=${items} format=${eok} /></div>
    ${marks ? html`<${Quiet}>1년 변화율은 ${quarterEnd(rc.from_date)} 시점 값(${usd(rc.from_usd)}${rc.from_adv_filing_date ? `, ${rc.from_adv_filing_date} 제출분` : ''})과 ${quarterEnd(rc.to_date)} 시점 값(${usd(rc.to_usd)}${rc.to_adv_filing_date ? `, ${rc.to_adv_filing_date} 제출분` : ''})을 견줬습니다. 진하게 표시한 두 막대입니다. 운용자산은 보통 1년에 한 번 갱신돼 계단 모양이 됩니다.<//>`
      : rc?.same_filing ? html`<${Quiet} icon="info">1년 전과 같은 Form ADV 제출분의 값이라 변화가 없어도 운용 규모가 안정적이라는 뜻은 아닙니다.<//>`
      : html`<${Quiet}>운용자산은 보통 1년에 한 번 갱신돼 계단 모양이 됩니다.<//>`}`;
}

/** 13F 포착 비율: 13F 주식 보유액 ÷ 규제 기준 운용자산 */
function CoveragePanel({ c }) {
  if (!c || !isNum(c.ratio)) return null;
  const w = Math.max(0, Math.min(100, c.ratio * 100));
  return html`<${Sec} title="13F 포착 비율" note=${c.period ? `${periodLabel(c.period)} 13F 기준` : null}>
    <div class="evb-panel evb-cov">
      <div class="evb-cov-top">
        <b class="evb-cov-value num">${pct(c.ratio)}</b>
        <span class="evb-cov-bar" role="img" aria-label=${`운용자산 가운데 13F로 보이는 몫 ${pct(c.ratio)}`}><span style=${`width:${w.toFixed(1)}%`}></span></span>
      </div>
      <p class="evb-cov-eq num">13F 주식 보유액 <b title=${usdExact(c.equity_value_usd)}>${usd(c.equity_value_usd)}</b> ÷ 규제 기준 운용자산 <b title=${usdExact(c.raum_usd)}>${usd(c.raum_usd)}</b></p>
      <p class="evb-reading">13F가 운용사 전체 자산 가운데 이만큼을 보여 준다는 뜻입니다. 나머지는 13F에 실리지 않는 자산(채권·현금·비상장 자산·미국 밖 증권 등)이거나 두 값의 기준일 차이입니다.</p>
    </div>
    ${(c.period || c.raum_adv_filing_date) && html`<${Quiet}>13F는 ${quarterEnd(c.period)} 값${c.raum_adv_filing_date ? `, 운용자산은 ${c.raum_adv_filing_date}에 제출된 Form ADV 값` : ''}입니다.${c.ratio > 1 ? ' 기준일이 달라 100%를 넘었습니다.' : ''}<//>`}
  <//>`;
}

/** 별도 운용 계좌(펀드가 아닌 일임 계좌)의 차입·파생상품 거래(Item 5.K) */
function SmaSection({ d, disp }) {
  if (d.sma_borrowings == null && d.sma_derivatives == null) return null;
  const flag = v => (v == null ? html`<span class="faint">확인 불가</span>` : html`<${Chip} tone=${v ? 'warn' : 'good'} dot>${v ? '해당 있음' : '해당 없음'}<//>`);
  const all = objs(disp?.sma_exposure);
  const period = all.some(x => x.period === 'end_of_year') ? 'end_of_year' : all[0]?.period;
  const rows = all.filter(x => x.period === period && ((isNum(x.raum_usd) && x.raum_usd > 0) || (isNum(x.borrowings_usd) && x.borrowings_usd > 0)));
  const hasDeriv = rows.some(x => isNum(x.derivatives_pct));
  return html`<${Sec} title="별도 계좌 차입·파생상품" note="Form ADV Item 5.K">
    <dl class="kv evb-kv">
      <dt>차입 거래</dt><dd>${flag(d.sma_borrowings)}</dd>
      <dt>파생상품 거래</dt><dd>${flag(d.sma_derivatives)}</dd>
    </dl>
    ${rows.length > 0 && html`<div class="evb-table table-wrap"><table class="table table-compact">
      <thead><tr><th>총명목 노출도</th><th class="r">해당 계좌 자산<span class="evb-th-unit">달러</span></th><th class="r">차입액<span class="evb-th-unit">달러</span></th>${hasDeriv && html`<th class="r">파생상품</th>`}</tr></thead>
      <tbody>${rows.map((x, i) => html`<tr key=${i}>
        <td>${bucketWord(x.bucket)}</td>
        <td class="r" title=${usdExact(x.raum_usd)}>${moneyCell(x.raum_usd)}</td>
        <td class="r" title=${usdExact(x.borrowings_usd)}>${isNum(x.borrowings_usd) && x.borrowings_usd > 0 ? moneyCell(x.borrowings_usd) : html`<span class="faint">없음</span>`}</td>
        ${hasDeriv && html`<td class="r">${isNum(x.derivatives_pct) ? `${num(x.derivatives_pct, 1)}%` : DASH}</td>`}
      </tr>`)}</tbody></table></div>`}
    <${Quiet} icon="info">펀드가 아닌 일임 계좌(별도 운용 계좌) 기준입니다. 펀드 안의 차입·파생상품은 이 답변에 들어가지 않습니다.${rows.length ? ` 표는 ${period === 'mid_year' ? '연중' : '연말'} 기준입니다.` : ''}<//>
  <//>`;
}

/** 징계·형사·규제 이력 질문(Item 11)의 답 */
function Item11Section({ d, disp }) {
  const yes = list(d.item11_yes).map(String);
  const any = d.item11_any_yes == null ? (yes.length ? true : null) : Boolean(d.item11_any_yes);
  if (any == null) return null;
  const asked = disp?.item11 && typeof disp.item11 === 'object' ? Object.keys(disp.item11).length : 0;
  const groups = [];
  for (const code of yes) {
    const letter = (/^11([A-H])?/.exec(code) || [])[1] || '';
    const g = groups.find(x => x.letter === letter) || (groups.push({ letter, codes: [] }), groups.at(-1));
    g.codes.push(code);
  }
  return html`<${Sec} title="징계·형사·규제 이력" note="Form ADV Item 11">
    ${!any ? html`<p class="evb-clean"><${Chip} tone="good" dot>해당 없음<//><span>${asked ? `이력 질문 ${num(asked)}개에 모두 '아니오'로 답했습니다.` : "이력 질문에 '예'라고 답한 항목이 없습니다."}</span></p>`
      : html`<ul class="evb-item11">${groups.map(g => html`<li key=${g.letter}>
          <${Chip} tone="bad" dot>해당 있음<//><span class="evb-item11-name">${ADV_ITEM11[g.letter] || '그 밖의 이력 질문'}</span>
          <span class="faint num">${g.codes.length}개 질문</span></li>`)}</ul>`}
  <//>`;
}

const Owner = ({ o, indirect }) => html`
  <li class="evb-owner">
    <span class="evb-owner-icon" aria-hidden="true"><${Icon} name=${o.entity_type === 'I' || (!o.entity_type && !indirect) ? 'user' : 'building'} size=${14} /></span>
    <div class="evb-owner-main">
      <div class="evb-owner-name"><span>${personName(o.name, o.entity_type || 'I')}</span>${o.control_person && html`<${Chip} tone="neutral" outline class="evb-tag" title="Form ADV에서 경영·정책을 좌우할 수 있다고 보고한 사람·법인입니다">지배권<//>`}</div>
      <div class="evb-owner-sub">${[titleWords(o.title), monthText(o.date_acquired) && `${monthText(o.date_acquired)}부터`, o.entity_type && o.entity_type !== 'I' && ADV_ENTITY[o.entity_type]].filter(Boolean).join(' · ')}</div>
      ${indirect && o.owned_entity && html`<div class="evb-owner-via">보유 경로 · ${personName(o.owned_entity, 'DE')}</div>`}
    </div>
    <span class="evb-owner-band" title=${o.ownership_code === 'F' ? ADV_OWNERSHIP_F_HELP : undefined}>${ADV_OWNERSHIP[o.ownership_code] || o.ownership_band || DASH}</span>
  </li>`;

/** 소유 구조: 직접 소유자(Schedule A)와 간접 소유자(Schedule B) */
function OwnersSection({ disp, control }) {
  const direct = objs(disp?.owners), indirect = objs(disp?.indirect_owners);
  const rows = direct.length ? direct : objs(control);              // 문서를 읽지 못했으면 지배권자 목록만이라도
  const more = useMore(rows.length, 6), moreB = useMore(indirect.length, 4);
  if (!rows.length && !indirect.length) return null;
  return html`<${Sec} title="소유 구조" note=${[rows.length && `직접 소유 ${num(rows.length)}`, indirect.length && `간접 소유 ${num(indirect.length)}`].filter(Boolean).join(' · ')}>
    ${rows.length > 0 && html`<ul class="evb-owners">${rows.slice(0, more.limit).map((o, i) => html`<${Owner} key=${'a' + i} o=${o} />`)}</ul>
      ${more.toggle(`직접 소유자 ${num(rows.length)}명 모두 보기`, '접기')}`}
    ${indirect.length > 0 && html`<div class="evb-owners-cap">간접 소유자 <span class="faint">직접 소유자를 거쳐 지분을 가진 사람·법인</span></div>
      <ul class="evb-owners">${indirect.slice(0, moreB.limit).map((o, i) => html`<${Owner} key=${'b' + i} o=${o} indirect />`)}</ul>
      ${moreB.toggle(`간접 소유자 ${num(indirect.length)}명 모두 보기`, '접기')}`}
  <//>`;
}

/** 고객 유형(Item 5.D): 운용자산이 큰 순서 */
function ClientTypes({ rows }) {
  const all = objs(rows).filter(t => (isNum(t.clients) && t.clients > 0) || (isNum(t.raum_usd) && t.raum_usd > 0))
    .sort((a, b) => (b.raum_usd ?? 0) - (a.raum_usd ?? 0));
  if (!all.length) return null;
  const total = all.reduce((s, t) => s + (isNum(t.raum_usd) ? t.raum_usd : 0), 0);
  const max = Math.max(...all.map(t => (isNum(t.raum_usd) ? t.raum_usd : 0)), 1);
  return html`<${Sec} title="고객 유형" note="Form ADV Item 5.D · 운용자산 순">
    <div class="evb-table table-wrap"><table class="table table-compact evb-clients">
      <thead><tr><th>고객 유형</th><th class="r">고객 수</th><th class="r">운용자산<span class="evb-th-unit">달러</span></th></tr></thead>
      <tbody>${all.map(t => html`<tr key=${t.code}>
        <td>${ADV_CLIENT_TYPES[String(t.code || '').toLowerCase()] || '그 밖의 고객'}</td>
        <td class="r">${isNum(t.clients) && t.clients > 0 ? num(t.clients) : t.fewer_than_5 ? '5 미만' : DASH}</td>
        <td class="r evb-weight"><${WeightBar} value=${t.raum_usd} max=${max} tone="neutral" />
          <span title=${usdExact(t.raum_usd)}>${moneyCell(t.raum_usd)}</span>${total > 0 && isNum(t.raum_usd) && html`<span class="evb-share num">${t.raum_usd > 0 && t.raum_usd / total < 0.005 ? '1% 미만' : pct(t.raum_usd / total, { digits: 0 })}</span>`}</td>
      </tr>`)}</tbody></table></div>
  <//>`;
}

function AdvBody({ e, m, compact }) {
  const d = e.data || {}, disp = e.display || {};
  const rc = d.raum_change && typeof d.raum_change === 'object' && isNum(d.raum_change.change_pct) ? d.raum_change : null;
  const cov = d.coverage_13f && typeof d.coverage_13f === 'object' ? d.coverage_13f : null;
  const raum = d.raum_total_usd;
  const monthly = /월간/.test(d.source || '');
  const ftype = advFilingTypeWord(d.filing_type);
  const nonDisc = isNum(d.raum_non_discretionary_usd) && d.raum_non_discretionary_usd > 0;
  const kpis = [
    { label: '규제 기준 운용자산', value: html`<${Money} v=${raum} />`, tip: METRICS.raum_change_pct?.help,
      sub: !isNum(raum) ? null : nonDisc ? `재량 ${usd(d.raum_discretionary_usd)} · 비재량 ${usd(d.raum_non_discretionary_usd)}` : '전액 재량 운용' },
    { label: '1년 변화', value: rc ? (rc.same_filing ? '잴 수 없음' : pct(rc.change_pct, { signed: true })) : DASH,
      sub: rc ? (rc.same_filing ? '1년 전과 같은 제출분' : `${quarterEnd(rc.from_date)} ${usd(rc.from_usd)}에서`) : null },
    { label: '13F 포착 비율', value: cov && isNum(cov.ratio) ? pct(cov.ratio) : DASH, sub: cov?.period ? `${periodLabel(cov.period)} 13F 기준` : null, tip: METRICS.coverage_13f_ratio?.help },
    { label: '계좌', value: cnt(d.accounts_total),
      sub: isNum(d.accounts_discretionary) ? (d.accounts_discretionary === d.accounts_total ? '모두 재량 계좌' : `재량 ${cnt(d.accounts_discretionary)}`) : null },
    { label: '직원', value: cnt(d.employees, '명'), sub: isNum(d.employees_investment) ? `투자 인력 ${num(d.employees_investment)}명` : null },
    { label: '징계 이력', value: d.item11_any_yes == null ? '확인 불가' : d.item11_any_yes ? '해당 있음' : '해당 없음',
      tone: d.item11_any_yes == null ? null : d.item11_any_yes ? 'bad' : 'good', sub: 'Form ADV Item 11' },
  ];
  if (compact) return html`<${Kpis} items=${kpis.slice(0, 3)} />`;
  const lead = !isNum(raum) ? 'Form ADV에서 운용자산을 읽지 못했습니다.'
    : rc && !rc.same_filing ? `규제 기준 운용자산은 ${usd(raum)}로, 1년 전(${quarterEnd(rc.from_date)} 시점)보다 ${pct(Math.abs(rc.change_pct))} ${rc.change_pct < 0 ? '줄었습니다' : '늘었습니다'}.`
    : `규제 기준 운용자산은 ${usd(raum)}입니다.${rc?.same_filing ? ' 1년 전과 같은 제출분의 값이라 1년 변화는 잴 수 없습니다.' : ''}`;
  const src = monthly ? `SEC 월간 등록 투자자문사 자료에서 읽었습니다${d.adv_filing_date ? `(Form ADV ${d.adv_filing_date} 제출분)` : ''}.`
    : d.adv_filing_date ? `Form ADV 1부, ${d.adv_filing_date} 제출${ftype ? ` · ${ftype}` : ''}.` : '';
  const notes = list(d.notes).filter(x => typeof x === 'string' && x.trim());
  const pdf = /\.pdf(?:$|\?)/i.test(e.url || '');
  return html`
    <p class="evb-lead">${lead}${src && html` <span class="evb-lead-sub">${src}</span>`}</p>
    <${Kpis} items=${kpis} />
    <${AumHistory} history=${d.history} rc=${rc} />
    <${CoveragePanel} c=${cov} />
    <${SmaSection} d=${d} disp=${disp} />
    <${Item11Section} d=${d} disp=${disp} />
    <${OwnersSection} disp=${disp} control=${d.control_persons} />
    <${ClientTypes} rows=${disp.client_types} />
    ${notes.length > 0 && html`<ul class="evb-notes">${notes.map((t, i) => html`<li key=${i}><${Icon} name="info" size=${13} /><span>${plain(t)}</span></li>`)}</ul>`}
    ${d.point_in_time && html`<${Notice} tone="neutral" icon="clock">분기말마다 그때 공개돼 있던 값으로 계산했습니다. 과거 기준 시점의 점검에서도 그 시점에 알 수 있던 값만 씁니다.<//>`}
    ${isHttp(e.url) && html`<a class="btn evb-open" href=${e.url} target="_blank" rel="noopener noreferrer"><${Icon} name="external" />${pdf ? 'Form ADV 원문 열기' : 'SEC 원자료 열기'}</a>`}`;
}

/* ───────────────────────── 성과·펀드·브로셔 공통 ───────────────────────── */

/** 서버가 남긴 계산 메모를 화면용으로: 괄호 속 내부 이름을 떼고 남은 표현을 바꾼다 */
function noteText(s) {
  const t = String(s ?? '')
    .replace(/\s*\((?:[a-z][a-z0-9]*[._])+[a-z0-9_.]*\)/gi, '')          // (excluded.zero_share_rows)
    .replace(/\s*\([a-z_]+\)/g, '')                                      // (unclassified)
    .replace(/\b[a-z]+(?:_[a-z0-9]+)+\s*의\s+/g, '표시한 ')               // flagged_positions 의 종목은
    .replace(/\s{2,}/g, ' ').trim();
  return plain(t);
}
/** 계산 방법·한계 메모(접어 둔다) */
const NotesFold = ({ notes, title = '계산 방법과 한계' }) => {
  const rows = list(notes).filter(x => typeof x === 'string' && x.trim()).map(noteText).filter(Boolean);
  if (!rows.length) return null;
  return html`<details class="evb-fold"><summary><${Icon} name="chevronRight" size=${14} />${title}<span class="faint num">${rows.length}</span></summary>
    <ul class="evb-notes">${rows.map((t, i) => html`<li key=${i}><${Icon} name="info" size=${13} /><span>${t}</span></li>`)}</ul></details>`;
};
/** 기여도·비중 차이(0.0123 → "+1.2%p", 아주 작으면 둘째 자리까지) */
const ppx = v => (!isNum(v) ? DASH : v === 0 ? '0.0%p' : pp(v, Math.abs(v * 100) < 0.05 ? 2 : 1));
/** 부호 없는 %p(문장 속 '… 0.3%p 낮습니다') */
const ppAbs = v => (!isNum(v) ? DASH : `${num(Math.abs(v) * 100, Math.abs(v * 100) < 0.05 && v !== 0 ? 2 : 1)}%p`);
/** 기여도 막대(가운데 0, 오른쪽 플러스·왼쪽 마이너스) */
const ContribBars = ({ rows, value = 'contribution_pp' }) => {
  const parts = objs(rows).filter(r => isNum(r[value])).map(r => ({
    label: html`<span class="evb-contrib-name" title=${issuerFull(r.issuer)}>${issuerName(r.issuer) || DASH}</span>${r.sector && html`<small>${r.sector}</small>`}`,
    value: r[value], tone: r[value] < 0 ? 'bad' : 'good',
  }));
  return parts.length ? html`<div class="evb-panel evb-contrib"><${SplitBar} parts=${parts} format=${ppx} /></div>` : null;
};

/* ───────────────────────── 보유 종목 기준 수익률(추정) ───────────────────────── */

function excludedText(x) {
  if (!x || typeof x !== 'object') return '';
  const parts = [
    x.exited_positions > 0 && `전량 매도 ${num(x.exited_positions)}개${isNum(x.exited_weight) ? `(직전 비중 ${pct(x.exited_weight)})` : ''}`,
    x.new_positions > 0 && `신규 편입 ${num(x.new_positions)}개${isNum(x.new_weight) ? `(이번 비중 ${pct(x.new_weight)})` : ''}`,
    x.split_unresolved_positions > 0 && `분할 비율을 정할 수 없는 ${num(x.split_unresolved_positions)}개${isNum(x.split_unresolved_weight) ? `(${pct(x.split_unresolved_weight)})` : ''}`,
    x.identifier_change_positions > 0 && `종목코드 변경 의심 ${num(x.identifier_change_positions)}개`,
    x.zero_price_positions > 0 && `가격 계산 불가 ${num(x.zero_price_positions)}개`,
    ((x.option_rows?.old || 0) + (x.option_rows?.new || 0)) > 0 && '옵션 행',
  ].filter(Boolean);
  return parts.join(', ');
}

function PerformanceBody({ e, m, compact }) {
  const d = e.data || {};
  const b = d.benchmark && typeof d.benchmark === 'object' ? d.benchmark : null;
  const r = d.covered_return_pct;
  const q = d.period_new ? periodLabel(d.period_new) : '이번 분기';
  const kpis = [
    { label: '분기 수익률(추정)', value: pct(r, { signed: true }), sub: isNum(d.covered_weight) ? `직전 보유액의 ${pct(d.covered_weight, { digits: 0 })}로 계산` : null, tip: METRICS.holdings_return_q?.help },
    { label: '벤치마크', value: b ? pct(b.return_pct, { signed: true }) : '비교 없음', sub: b ? (b.ticker ? `${b.ticker} 총수익률` : '지수 ETF 총수익률') : null },
    { label: '벤치마크 대비 차이', value: b ? ppx(b.excess_return_pct) : DASH, sub: b ? '배당만큼 운용사 쪽이 낮게 나옴' : null, tip: METRICS.excess_return_q?.help },
    { label: '업종 비중 변화', value: pct(d.sector_drift_pct), sub: '두 분기 업종 구성 차이', tip: METRICS.sector_drift_q?.help },
    { label: '계산에 넣은 종목', value: cnt(d.positions_covered), sub: isNum(d.n_issuers_covered) ? `발행인 ${num(d.n_issuers_covered)}곳` : null },
    { label: '기여도 합계', value: ppx(d.contribution_total_pp), sub: '직전 비중 × 수익률의 합' },
  ];
  if (compact) return html`<${Kpis} items=${kpis.slice(0, 3)} />`;
  const sectors = objs(d.sectors).sort((x, y) => (y.weight_new ?? 0) - (x.weight_new ?? 0));
  const ex = excludedText(d.excluded);
  const lead = isNum(r) ? `${q} 보유 종목 기준 수익률(추정)은 ${pct(r, { signed: true })}입니다.` : `${q} 보유 종목 기준 수익률을 계산할 종목이 없었습니다.`;
  const sub = b && isNum(b.excess_return_pct)
    ? `같은 분기 벤치마크 총수익률 ${pct(b.return_pct, { signed: true })}보다 ${ppAbs(b.excess_return_pct)} ${b.excess_return_pct >= 0 ? '높습니다' : '낮습니다'}.` : '';
  return html`
    <p class="evb-lead">${lead}${sub && html` <span class="evb-lead-sub">${sub}</span>`}</p>
    <${Kpis} items=${kpis} />
    ${(objs(d.top_contributors).length > 0 || objs(d.top_detractors).length > 0) && html`<${Sec} title="수익에 기여한 발행인" note="직전 분기 비중 × 수익률">
      <${ContribBars} rows=${[...objs(d.top_contributors), ...objs(d.top_detractors).slice().reverse()]} />
    <//>`}
    ${sectors.length > 0 && html`<${Sec} title="업종별" note=${isNum(d.sector_drift_pct) ? `업종 비중 변화 ${pct(d.sector_drift_pct)}` : null}>
      <div class="evb-table table-wrap"><table class="table table-compact">
        <thead><tr><th>업종</th><th class="r">비중</th><th class="r">수익률</th><th class="r">기여도</th></tr></thead>
        <tbody>${sectors.map((s, i) => html`<tr key=${i}>
          <td>${s.sector || '분류 불가'}</td>
          <td class="r"><${BeforeAfter} a=${pct(s.weight_old)} b=${pct(s.weight_new)} /></td>
          <td class=${cx('r', isNum(s.return_pct) && s.return_pct < 0 && 'evb-neg')}>${pct(s.return_pct, { signed: true })}</td>
          <td class="r">${ppx(s.contribution_pp)}</td>
        </tr>`)}</tbody></table></div>
    <//>`}
    ${objs(d.flagged_positions).length > 0 && html`<${Sec} title="원자료를 확인할 종목">
      <ul class="evb-splits">${objs(d.flagged_positions).map((f, i) => html`<li key=${i}><${Icon} name="alert" size=${14} />
        <span><b title=${issuerFull(f.issuer)}>${issuerName(f.issuer)}</b> — ${noteText(f.flag)}${isNum(f.return_pct) ? ` (수익률 ${pct(f.return_pct, { signed: true })})` : ''}</span></li>`)}</ul>
    <//>`}
    ${ex && html`<${Quiet} icon="info">계산에서 뺀 것: ${ex}. 그래서 실제 운용 수익률이 아니라 계속 보유한 부분의 가격 수익률 추정치입니다.<//>`}
    <${NotesFold} notes=${d.notes} />
    <${FirmWideNote} m=${m} />`;
}

function PerformanceTrendBody({ e, m, compact }) {
  const d = e.data || {};
  const rows = objs(d.rows).filter(r => r.period).sort((a, b) => String(a.period).localeCompare(String(b.period)));
  const hasBench = rows.some(r => isNum(r.benchmark_return_pct));
  const kpis = [
    { label: '누적 수익률(추정)', value: pct(d.cumulative_return_pct, { signed: true }), sub: isNum(d.n_quarters) ? `${num(d.n_quarters)}개 분기 이어 붙임` : null },
    { label: '벤치마크 누적', value: isNum(d.cumulative_benchmark_return_pct) ? pct(d.cumulative_benchmark_return_pct, { signed: true }) : '비교 없음', sub: d.benchmark?.ticker ? `${d.benchmark.ticker} 총수익률` : null },
    { label: '누적 차이', value: isNum(d.cumulative_excess_return_pct) ? ppx(d.cumulative_excess_return_pct) : DASH, sub: '배당만큼 운용사 쪽이 낮게 나옴' },
    { label: '벤치마크를 웃돈 분기', value: isNum(d.n_quarters_with_benchmark) && d.n_quarters_with_benchmark > 0 ? `${num(d.n_quarters_with_benchmark)}개 중 ${num(d.n_quarters_above_benchmark || 0)}개` : DASH,
      sub: isNum(d.n_quarters_with_benchmark) && d.n_quarters_with_benchmark > 0 ? '벤치마크 값이 있는 분기 기준' : '비교할 분기 없음' },
    { label: '평균 포착 비중', value: pct(d.covered_weight_avg, { digits: 0 }), sub: isNum(d.covered_weight_min) ? `가장 낮은 분기 ${pct(d.covered_weight_min, { digits: 0 })}` : null },
    { label: '구간 업종 비중 변화', value: pct(d.sector_drift_window_pct), sub: '처음과 끝 분기 비교' },
  ];
  if (compact) return html`<${Kpis} items=${kpis.slice(0, 3)} />`;
  const defs = new Map(objs(e.display?.sector_definitions).map(s => [s.key, s.label]));
  const sw = objs(e.display?.sector_weights).filter(x => x.period && x.weights && typeof x.weights === 'object');
  const first = sw[0], last = sw.at(-1);
  const sectorRows = first && last && first !== last ? [...new Set([...Object.keys(first.weights), ...Object.keys(last.weights)])]
    .map(k => ({ name: defs.get(k) || (/[가-힣]/.test(k) ? k : '분류 불가'), a: first.weights[k] ?? 0, b: last.weights[k] ?? 0 }))
    .sort((x, y) => y.b - x.b) : [];
  return html`
    <p class="evb-lead">${isNum(d.cumulative_return_pct) ? `최근 ${num(d.n_quarters ?? rows.length)}개 분기 보유 종목 기준 누적 수익률(추정)은 ${pct(d.cumulative_return_pct, { signed: true })}입니다.` : '누적 수익률을 계산하지 못했습니다.'}
      ${isNum(d.cumulative_excess_return_pct) && html` <span class="evb-lead-sub">벤치마크 누적 ${pct(d.cumulative_benchmark_return_pct, { signed: true })}보다 ${ppAbs(d.cumulative_excess_return_pct)} ${d.cumulative_excess_return_pct >= 0 ? '높습니다' : '낮습니다'}.</span>`}</p>
    <${Kpis} items=${kpis} />
    ${rows.length > 1 && html`<div class="evb-charts">
      <${TrendChart} title="분기별 수익률(추정)" note="보유 종목 기준" latest=${pct(rows.at(-1).covered_return_pct, { signed: true })} format=${x => pct0(x, true)}
        items=${rows.map(r => ({ label: periodShort(r.period), title: periodLabel(r.period), value: r.covered_return_pct, tone: isNum(r.covered_return_pct) && r.covered_return_pct < 0 ? 'bad' : 'good',
          note: isNum(r.covered_weight) ? `포착 비중 ${pct(r.covered_weight, { digits: 0 })}` : '' }))} />
      ${hasBench && html`<${TrendChart} title="벤치마크 대비 차이" note="%p" latest=${ppx(rows.at(-1).excess_return_pct)} format=${x => (Math.abs(x * 100) < 0.05 ? '0' : pp(x, 1).replace('%p', ''))}
        items=${rows.filter(r => isNum(r.excess_return_pct)).map(r => ({ label: periodShort(r.period), title: periodLabel(r.period), value: r.excess_return_pct, tone: r.excess_return_pct < 0 ? 'bad' : 'good' }))} />`}
    </div>`}
    ${rows.length > 0 && html`<${Sec} title="분기별 수치" note="최신 분기부터">
      <div class="evb-table table-wrap"><table class="table table-compact">
        <thead><tr><th>분기</th><th class="r">수익률</th>${hasBench && html`<th class="r">벤치마크</th><th class="r">차이</th>`}<th class="r">포착 비중</th><th class="r evb-wide-only">업종 변화</th></tr></thead>
        <tbody>${rows.slice().reverse().map(r => html`<tr key=${r.period}>
          <td class="evb-q num" title=${periodLabel(r.period)}>${periodShort(r.period)}</td>
          <td class=${cx('r', isNum(r.covered_return_pct) && r.covered_return_pct < 0 && 'evb-neg')}>${pct(r.covered_return_pct, { signed: true })}</td>
          ${hasBench && html`<td class="r">${pct(r.benchmark_return_pct, { signed: true })}</td><td class="r">${ppx(r.excess_return_pct)}</td>`}
          <td class="r">${pct(r.covered_weight, { digits: 0 })}</td>
          <td class="r evb-wide-only">${pct(r.sector_drift_pct)}</td>
        </tr>`)}</tbody></table></div>
    <//>`}
    ${(objs(d.top_cumulative_contributors).length > 0 || objs(d.top_cumulative_detractors).length > 0) && html`<${Sec} title="누적 기여가 큰 발행인" note="분기 기여도의 단순 합">
      <${ContribBars} rows=${[...objs(d.top_cumulative_contributors), ...objs(d.top_cumulative_detractors).slice().reverse()]} value="contribution_sum_pp" />
    <//>`}
    ${sectorRows.length > 0 && html`<${Sec} title="업종 구성 변화" note=${`${periodLabel(first.period)} → ${periodLabel(last.period)}`}>
      <div class="evb-table table-wrap"><table class="table table-compact">
        <thead><tr><th>업종</th><th class="r">비중</th><th class="r">변화</th></tr></thead>
        <tbody>${sectorRows.map((s, i) => html`<tr key=${i}><td>${s.name}</td><td class="r"><${BeforeAfter} a=${pct(s.a)} b=${pct(s.b)} /></td><td class="r">${ppx(s.b - s.a)}</td></tr>`)}</tbody>
      </table></div>
    <//>`}
    <${NotesFold} notes=${d.notes} />
    <${FirmWideNote} m=${m} />`;
}

/* ───────────────────────── 등록 펀드(Form N-PORT) ───────────────────────── */

function FundSearchBody({ e, compact }) {
  const d = e.data || {};
  const rows = objs(d.candidates);
  return html`
    ${!compact && html`<p class="evb-lead">${d.query ? `‘${d.query}’로 찾은 등록 펀드 후보 ${num(rows.length)}개입니다.` : `등록 펀드 후보 ${num(rows.length)}개입니다.`}
      <span class="evb-lead-sub">이름으로 찾은 후보라, 운용사와 관계가 분명한 펀드만 자금 흐름을 조회합니다.</span></p>`}
    ${rows.length ? html`<ul class="evb-ents">${rows.map((s, i) => html`
      <li class="evb-ent" key=${s.series_id || i}>
        <div class="evb-ent-main">
          <div class="evb-ent-name"><span>${issuerFull(s.series_name) || DASH}</span>${list(s.tickers).slice(0, 4).map(t => html`<span class="evb-ticker mono" key=${t}>${t}</span>`)}</div>
          <div class="evb-ent-ids">${s.registrant_name ? issuerFull(s.registrant_name) : ''}${s.series_id ? html`${s.registrant_name ? ' · ' : ''}<span class="mono">${s.series_id}</span>` : ''}</div>
        </div>
        ${isNum(s.classes) && html`<div class="evb-ent-side num"><b>${num(s.classes)}</b><span>클래스</span></div>`}
      </li>`)}</ul>` : html`<${Quiet}>이름이 맞는 등록 펀드를 찾지 못했습니다.<//>`}`;
}

function NportBody({ e, m, compact }) {
  const d = e.data || {};
  const cq = objs(d.calendar_quarters).filter(c => c.quarter_end).sort((a, b) => String(a.quarter_end).localeCompare(String(b.quarter_end)));
  const fq = objs(d.quarters).filter(x => x.period_end).sort((a, b) => String(a.period_end).localeCompare(String(b.period_end)));
  const last = cq.at(-1), lastF = fq.at(-1);
  const outs = cq.filter(c => isNum(c.net_flow_ratio) && shown(c.net_flow_ratio) < 0).length;
  const name = issuerFull(d.series_name) || '등록 펀드';
  const kpis = [
    { label: '최근 분기 순유출입 비율', value: last ? pct(last.net_flow_ratio, { signed: true }) : DASH, sub: last ? periodLabel(last.quarter_end) : null, tip: METRICS.fund_net_flow_ratio?.help },
    { label: '최근 분기 순유출입', value: last && isNum(last.net_flow_usd) ? html`<${Money} v=${last.net_flow_usd} signed />` : DASH, sub: '판매 + 재투자 − 환매' },
    { label: '순자산', value: lastF && isNum(lastF.net_assets_usd) ? html`<${Money} v=${lastF.net_assets_usd} />` : DASH, sub: lastF ? `${periodLabel(lastF.period_end)} 기준` : null },
  ];
  if (compact) return html`<${Kpis} items=${kpis} />`;
  return html`
    <p class="evb-lead">${name}${list(d.tickers).length ? ` (${list(d.tickers).slice(0, 3).join(', ')})` : ''}의 최근 ${num(cq.length)}개 분기 중 ${num(outs)}개 분기가 순유출이었습니다.
      <span class="evb-lead-sub">13F와 같은 달력 분기로 묶었습니다.</span></p>
    <${Kpis} items=${kpis} />
    ${cq.length > 1 && html`<div class="evb-charts"><${TrendChart} title="분기 순유출입 비율" note="직전 분기말 순자산 대비" latest=${pct(last.net_flow_ratio, { signed: true })} format=${x => pct0(x, true)}
      items=${cq.map(c => { const s = isNum(c.net_flow_ratio) ? shown(c.net_flow_ratio) : 0; return { label: periodShort(c.quarter_end), title: periodLabel(c.quarter_end), value: c.net_flow_ratio, tone: s < 0 ? 'bad' : s > 0 ? 'good' : 'neutral' }; })} /></div>`}
    ${cq.length > 0 && html`<${Sec} title="분기별 자금 흐름" note="달력 분기 · 최신 분기부터">
      <div class="evb-table table-wrap evb-flows"><table class="table table-compact">
        <thead><tr><th>분기</th><th class="r">판매<span class="evb-th-unit">달러</span></th><th class="r">재투자</th><th class="r">환매</th><th class="r">순유출입</th><th class="r">비율</th></tr></thead>
        <tbody>${cq.slice().reverse().map(c => html`<tr key=${c.quarter_end}>
          <td class="evb-q num" title=${periodLabel(c.quarter_end)}>${periodShort(c.quarter_end)}</td>
          <td class="r" title=${usdExact(c.sales_usd)}>${moneyCell(c.sales_usd)}</td>
          <td class="r" title=${usdExact(c.reinvestment_usd)}>${moneyCell(c.reinvestment_usd)}</td>
          <td class="r" title=${usdExact(c.redemption_usd)}>${moneyCell(c.redemption_usd)}</td>
          <td class=${cx('r', isNum(c.net_flow_usd) && c.net_flow_usd < 0 && 'evb-neg')} title=${usdExact(c.net_flow_usd)}>${moneyCell(c.net_flow_usd, { signed: true })}</td>
          <td class="r">${pct(c.net_flow_ratio, { signed: true })}</td>
        </tr>`)}</tbody></table></div>
    <//>`}
    ${cq.some(c => ['sales_usd', 'reinvestment_usd', 'redemption_usd'].some(k => isNum(c[k]) && c[k] < 0)) && html`<${Quiet} icon="info">판매·재투자·환매가 음수인 분기는 N-PORT 보고서에 적힌 조정분(앞선 달의 금액 정정 등)을 그대로 옮긴 것입니다.<//>`}
    ${d.etf_flow_note && html`<${Quiet} icon="info">ETF의 판매·환매는 지정 참가회사의 설정·환매 금액이고 거래소에서 투자자가 사고판 금액이 아닙니다. 세금 관리를 위한 대량 설정·환매로 총액이 커질 수 있어 순유출입으로 판단합니다.<//>`}
    <${Quiet} icon="info">이 펀드 한 개의 값입니다. 운용사의 일임 계좌·다른 펀드·사모펀드의 자금 흐름은 들어 있지 않습니다. 순유출입에는 분배금 재투자가 들어 있어 분배가 있는 분기(대개 연말)에는 유입이 커 보입니다.<//>
    <${NotesFold} notes=${d.notes} title="계산 메모" />
    ${isHttp(e.url) && html`<a class="btn evb-open" href=${e.url} target="_blank" rel="noopener noreferrer"><${Icon} name="external" />최근 N-PORT 원문 열기</a>`}`;
}

/* ───────────────────────── 운용사 브로셔(Form ADV 2부) ───────────────────────── */

function MaterialChanges({ short, full, title = '중요 변경 사항', note = '브로셔 Item 2 · 원문' }) {
  const [open, setOpen] = useState(false);
  const text = String((open && full) || short || full || '').trim();
  if (!text) return null;
  const more = Boolean(full) && String(full).trim().length > String(short || '').trim().length + 20;
  return html`<${Sec} title=${title} note=${note}>
    <blockquote class=${cx('evb-orig', !open && more && 'is-clamped')} lang="en">${text}</blockquote>
    ${more && html`<button type="button" class="btn btn-ghost btn-sm evb-more" aria-expanded=${open} onClick=${() => setOpen(o => !o)}>
      <${Icon} name="chevronDown" class=${open ? 'is-flipped' : ''} />${open ? '접기' : '원문 전체 보기'}</button>`}
  <//>`;
}

function BrochureBody({ e, m, compact }) {
  const d = e.data || {}, disp = e.display || {};
  const people = objs(d.key_personnel);
  const ch = d.personnel_changes && typeof d.personnel_changes === 'object' ? d.personnel_changes : null;
  const firm = issuerName(d.firm_name) || '운용사';
  const kpis = [
    { label: '핵심 인력', value: d.part2b_included ? cnt(people.length, '명') : '공개 안 됨', sub: d.part2b_included ? '핵심 인력 설명서(2부 B) 기준' : d.part2b_on_request ? '요청하면 받을 수 있다고 적음' : '운용사에 요청해야 함' },
    { label: '1년 전보다 빠진 인물', value: isNum(d.key_person_departures) ? cnt(d.key_person_departures, '명') : '잴 수 없음', sub: ch?.compared_with ? `${ch.compared_with} 판과 비교` : '두 판 모두 2부 B가 있어야 함', tip: METRICS.key_person_departures?.help },
    { label: '전략 문구 유사도', value: isNum(d.strategy_similarity) ? pct(d.strategy_similarity, { digits: 0 }) : DASH, sub: '1년 전 판의 Item 8 대비' },
    { label: '브로셔의 운용 규모', value: isNum(d.aum?.total_usd) ? html`<${Money} v=${d.aum.total_usd} />` : DASH, sub: d.aum?.as_of ? `${d.aum.as_of} 기준` : null },
  ];
  if (compact) return html`<${Kpis} items=${kpis.slice(0, 3)} />`;
  if (!list(d.documents).length) {
    return html`<${Quiet} icon="doc">${firm}의 브로셔를 찾지 못했습니다.<//><${NotesFold} notes=${d.notes} title="찾지 못한 사유" />`;
  }
  return html`
    <p class="evb-lead">${firm} 브로셔${d.brochure_date ? ` ${d.brochure_date} 판` : ''}${d.filed_date ? `(${d.filed_date} 제출)` : ''}입니다.
      <span class="evb-lead-sub">${isNum(d.key_person_departures) ? (d.key_person_departures > 0 ? `1년 전 판에 있던 인물 ${num(d.key_person_departures)}명이 지금 판에 없습니다. 퇴사인지 역할 변경인지는 운용사에 확인해야 합니다.` : '1년 전 판과 견줘 빠진 핵심 인력이 없습니다.') : ''}</span></p>
    ${d.point_in_time === false && html`<${Notice} tone="warn" icon="clock">기준 시점에 공개돼 있던 판을 찾지 못해 다른 시점의 판을 읽었습니다. 참고로만 봐야 합니다.<//>`}
    <${Kpis} items=${kpis} cols=${4} />
    <${MaterialChanges} short=${d.material_changes} full=${disp.material_changes_full} />
    ${people.length > 0 && html`<${Sec} title="핵심 인력" note=${`핵심 인력 설명서(2부 B) · ${num(isNum(d.key_personnel_count) ? d.key_personnel_count : people.length)}명`}>
      ${people.some(p => p.title) || people.some(p => isNum(p.joined_year))
        ? html`<div class="evb-table table-wrap"><table class="table table-compact">
            <thead><tr><th>이름</th>${people.some(p => p.title) && html`<th>직함</th>`}${people.some(p => isNum(p.joined_year)) && html`<th class="r">합류</th>`}</tr></thead>
            <tbody>${people.map((p, i) => html`<tr key=${i}><td><b class="evb-issuer-name">${personName(p.name, 'I')}</b></td>
              ${people.some(x => x.title) && html`<td>${titleWords(p.title) || DASH}</td>`}
              ${people.some(x => isNum(x.joined_year)) && html`<td class="r num">${isNum(p.joined_year) ? `${p.joined_year}년` : DASH}</td>`}</tr>`)}</tbody></table></div>`
        : html`<ul class="evb-names">${people.map((p, i) => html`<li key=${i}><${Icon} name="user" size=${13} />${personName(p.name, 'I')}</li>`)}</ul>`}
    <//>`}
    ${ch && (list(ch.added).length > 0 || list(ch.removed).length > 0) && html`<${Sec} title="1년 전 판과 달라진 인물" note=${ch.compared_with ? `${ch.compared_with} 판 대비` : null}>
      <ul class="evb-people-ch">
        ${list(ch.removed).map((n, i) => html`<li key=${'r' + i}><${Chip} tone="warn" class="evb-tag">빠짐<//><span>${personName(n, 'I')}</span></li>`)}
        ${list(ch.added).map((n, i) => html`<li key=${'a' + i}><${Chip} tone="neutral" outline class="evb-tag">새로 실림<//><span>${personName(n, 'I')}</span></li>`)}
      </ul>
    <//>`}
    ${list(d.documents).length > 0 && html`<${Sec} title="읽은 문서">
      <ul class="evb-ents">${objs(d.documents).map((doc, i) => html`<li class="evb-ent" key=${i}>
        <div class="evb-ent-main"><div class="evb-ent-name"><span>${doc.name ? issuerFull(doc.name).replace(/\bAdv\b/g, 'ADV') : '브로셔'}</span></div>
          <div class="evb-ent-ids num">${[doc.brochure_date && `${doc.brochure_date} 판`, doc.filed_date && `${doc.filed_date} 제출`].filter(Boolean).join(' · ')}</div></div>
        <div class="evb-ent-side evb-doc-parts">${doc.part2a && html`<${Chip} tone="neutral" outline class="evb-tag">2부 A<//>`}${doc.part2b && html`<${Chip} tone="neutral" outline class="evb-tag">2부 B<//>`}</div>
      </li>`)}</ul>
    <//>`}
    <${NotesFold} notes=${d.notes} title="읽기 메모" />
    ${isHttp(e.url) && html`<a class="btn evb-open" href=${e.url} target="_blank" rel="noopener noreferrer"><${Icon} name="external" />IAPD 브로셔 열기</a>`}`;
}

/* ───────────────────────── 펀드 개요(펀드 모드) ───────────────────────── */

const monthWord = s => { const x = /^(\d{4})-(\d{2})/.exec(s || ''); return x ? `${x[1]}년 ${Number(x[2])}월` : DASH; };
const monthShort = s => { const x = /^(\d{4})-(\d{2})/.exec(s || ''); return x ? `${x[1].slice(2)}.${Number(x[2])}월` : DASH; };

function FundProfileBody({ e, m, compact }) {
  const d = e.data || {};
  const latest = d.latest && typeof d.latest === 'object' ? d.latest : null;
  const mix = latest?.asset_mix || null;
  const pr = d.prospectus && typeof d.prospectus === 'object' ? d.prospectus : null;
  const src = d.promise_source && typeof d.promise_source === 'object' ? d.promise_source : null;
  const advisers = objs(d.advisers);
  const kpis = [
    { label: '순자산', value: latest && isNum(latest.net_assets_usd) ? html`<${Money} v=${latest.net_assets_usd} />` : DASH, sub: latest?.period ? `${periodLabel(latest.period)} 기준` : null },
    { label: '주식 비중', value: mix && isNum(mix.equity_share) ? pct(mix.equity_share) : DASH, sub: '순자산 대비', tip: METRICS.fund_equity_share?.help },
    { label: '공개된 N-PORT 공시', value: isNum(d.nport_quarters_available) ? `${num(d.nport_quarters_available)}번` : DASH, sub: d.first_period ? `${periodLabel(d.first_period)}부터` : null },
    { label: '투자설명서의 회전율', value: pr && isNum(pr.portfolio_turnover_stated) ? pct(pr.portfolio_turnover_stated, { digits: 0 }) : DASH, sub: '직전 회계연도 · 재무제표 기준' },
  ];
  if (compact) return html`<${Kpis} items=${kpis} cols=${4} />`;
  const name = issuerFull(d.name) || '이 펀드';
  return html`
    <p class="evb-lead">${name}${d.fund_type ? `는 ${d.fund_type}이고` : ''}${advisers[0] ? `${d.fund_type ? ',' : '의'} 투자자문사는 ${issuerFull(advisers[0].name)}입니다.` : d.fund_type ? '입니다.' : '입니다.'}
      ${d.adviser_source?.form && html` <span class="evb-lead-sub">${d.adviser_source.form} ${d.adviser_source.filing_date || ''} 제출분 기준입니다.</span>`}</p>
    <${Kpis} items=${kpis} cols=${4} />
    ${objs(d.classes).length > 0 && html`<${Sec} title="클래스" note=${`${num(objs(d.classes).length)}개`}>
      <ul class="evb-ents">${objs(d.classes).map((c, i) => html`<li class="evb-ent" key=${c.class_id || i}>
        <div class="evb-ent-main"><div class="evb-ent-name"><span>${issuerFull(c.class_name) || '클래스'}</span>${c.ticker && html`<span class="evb-ticker mono">${c.ticker}</span>`}</div>
          ${c.class_id && html`<div class="evb-ent-ids mono">${c.class_id}</div>`}</div></li>`)}</ul>
    <//>`}
    ${advisers.length > 0 ? html`<${Sec} title="투자자문사" note=${d.adviser_source?.form ? `${d.adviser_source.form} 기준` : null}>
      <ul class="evb-ents">${advisers.map((a, i) => html`<li class="evb-ent" key=${a.crd || i}>
        <div class="evb-ent-main"><div class="evb-ent-name"><span>${issuerFull(a.name)}</span>${a.role && html`<${Chip} tone="neutral" outline class="evb-tag">${a.role}<//>`}</div>
          <div class="evb-ent-ids num">${[a.crd && `CRD ${a.crd}`, a.sec_file_no && `SEC 번호 ${a.sec_file_no}`].filter(Boolean).join(' · ')}</div></div></li>`)}</ul>
    <//>` : d.adviser_identified === false && html`<${Quiet} icon="info">투자자문사를 N-CEN 공시로 특정하지 못했습니다. 운용 인력과 조직은 추가 질의로 확인합니다.<//>`}
    <${AssetMix} mix=${mix} title="자산 구성" note=${latest?.period ? `${periodLabel(latest.period)} · 순자산 대비` : null} />
    ${src && html`<${Sec} title="운용 약속의 출처">
      <dl class="kv evb-kv">
        <dt>문서</dt><dd>${src.kind === 'prospectus' ? '투자설명서' : '공시 문서'}${src.form ? ` (${src.form})` : ''}</dd>
        ${src.filing_date && html`<dt>제출일</dt><dd class="num">${src.filing_date}</dd>`}
        ${src.accession && html`<dt>접수 번호</dt><dd class="mono">${src.accession}</dd>`}
      </dl>
      ${isHttp(src.source_url) && html`<a class="btn evb-open" href=${src.source_url} target="_blank" rel="noopener noreferrer"><${Icon} name="external" />투자설명서 원문 열기</a>`}
    <//>`}
    ${pr?.portfolio_managers && html`<${MaterialChanges} short=${pr.portfolio_managers} title="투자설명서의 운용역 문단" note="원문" />`}
    <${NotesFold} notes=${d.notes} title="읽기 메모" />`;
}

/* ───────────────────────── 펀드 수익률(펀드 모드) ───────────────────────── */

function FundReturnsBody({ e, m, compact }) {
  const d = e.data || {};
  const t = d.trailing_12m && typeof d.trailing_12m === 'object' ? d.trailing_12m : null;
  const own = d.trailing_12m_fund && typeof d.trailing_12m_fund === 'object' ? d.trailing_12m_fund : null;
  const fund = d.fund || {}, bench = d.benchmark || {};
  const tk = fund.ticker || issuerName(fund.name) || '펀드';
  const bl = String(bench.label || '벤치마크').replace(/^iShares Core S&P 500 ETF\(IVV\)$/, 'S&P 500 ETF(IVV)');
  const span = !t ? '' : String(t.start_month).slice(0, 4) === String(t.end_month).slice(0, 4)
    ? `${monthWord(t.start_month)}~${Number(String(t.end_month).slice(5, 7))}월` : `${monthWord(t.start_month)}~${monthWord(t.end_month)}`;
  const kpis = [
    { label: '최근 12개월 수익률', value: t ? pct(t.fund_return, { signed: true }) : own ? pct(own.fund_return, { signed: true }) : DASH, sub: t ? span : own ? `${monthWord(own.start_month)}~${monthWord(own.end_month)}` : null },
    { label: '같은 기간 벤치마크', value: t && isNum(t.benchmark_return) ? pct(t.benchmark_return, { signed: true }) : '비교 없음', sub: bl },
    { label: '벤치마크 대비 차이', value: t && isNum(t.difference) ? ppx(t.difference) : DASH, sub: '총수익률 차이(보수 차감 후)', tip: METRICS.fund_excess_return_12m?.help },
  ];
  if (own) kpis.push({ label: '펀드만의 최근 12개월', value: pct(own.fund_return, { signed: true }), sub: `${monthWord(own.start_month)}~${monthWord(own.end_month)} · 벤치마크 미공개` });
  if (compact) return html`<${Kpis} items=${kpis.slice(0, 3)} />`;
  const monthly = objs(d.monthly).filter(r => r.month).sort((a, b) => String(a.month).localeCompare(String(b.month)));
  const fq = objs(d.fiscal_quarters).filter(r => r.period_end);
  return html`
    <p class="evb-lead">${t ? `최근 12개월(${span}) ${tk} 총수익률은 ${pct(t.fund_return, { signed: true })}입니다.` : `${tk}의 공시 수익률입니다.`}
      ${t && isNum(t.difference) && html` <span class="evb-lead-sub">같은 기간 ${bl} ${pct(t.benchmark_return, { signed: true })}보다 ${ppAbs(t.difference)} ${t.difference >= 0 ? '높습니다' : '낮습니다'}.</span>`}</p>
    <${Kpis} items=${kpis} cols=${kpis.length === 4 ? 4 : 3} />
    ${monthly.length > 1 && html`<div class="evb-charts">
      <${TrendChart} title="월간 수익률" note="펀드 · 보수 차감 후" latest=${pct(monthly.at(-1).fund_return, { signed: true })} format=${x => pct0(x, true)}
        items=${monthly.map(r => ({ label: monthShort(r.month), title: monthWord(r.month), value: r.fund_return, tone: isNum(r.fund_return) && r.fund_return < 0 ? 'bad' : 'good',
          note: isNum(r.benchmark_return) ? `벤치마크 ${pct(r.benchmark_return, { signed: true })}` : '' }))} />
      ${monthly.some(r => isNum(r.difference)) && html`<${TrendChart} title="벤치마크 대비 차이" note="월 · %p" latest=${ppx(monthly.filter(r => isNum(r.difference)).at(-1)?.difference)}
        format=${x => (Math.abs(x * 100) < 0.05 ? '0' : pp(x, 0).replace('%p', ''))}
        items=${monthly.filter(r => isNum(r.difference)).map(r => ({ label: monthShort(r.month), title: monthWord(r.month), value: r.difference, tone: r.difference < 0 ? 'bad' : 'good' }))} />`}
    </div>`}
    ${fq.length > 0 && html`<${Sec} title="회계 분기별" note="최신 분기부터">
      <div class="evb-table table-wrap"><table class="table table-compact">
        <thead><tr><th>보고 기준일</th><th class="r">펀드</th><th class="r">벤치마크</th><th class="r">차이</th></tr></thead>
        <tbody>${fq.slice().reverse().map(r => html`<tr key=${r.period_end}>
          <td class="evb-q num" title=${periodLabel(r.period_end)}>${periodLabel(r.period_end)}</td>
          <td class=${cx('r', isNum(r.fund_return) && r.fund_return < 0 && 'evb-neg')}>${pct(r.fund_return, { signed: true })}</td>
          <td class="r">${pct(r.benchmark_return, { signed: true })}</td>
          <td class="r">${ppx(r.difference)}</td>
        </tr>`)}</tbody></table></div>
    <//>`}
    ${objs(d.classes).length > 1 && html`<${Sec} title="클래스별 최근 12개월">
      <ul class="evb-ents">${objs(d.classes).map((c, i) => html`<li class="evb-ent" key=${c.class_id || i}>
        <div class="evb-ent-main"><div class="evb-ent-name"><span>${issuerFull(c.class_name) || '클래스'}</span>${c.ticker && html`<span class="evb-ticker mono">${c.ticker}</span>`}</div></div>
        <div class="evb-ent-side num"><b>${pct(c.trailing_12m_return, { signed: true })}</b><span>${c.window_end_month ? `${monthWord(c.window_end_month)}까지` : ''}</span></div></li>`)}</ul>
    <//>`}
    <${Quiet} icon="info">벤치마크는 시장 비교용 지수 ETF입니다. 투자설명서가 정한 비교 지수가 아닐 수 있습니다. 두 수익률 모두 N-PORT에 공시된 월간 총수익률(분배금 재투자, 보수 차감 후)을 이어 붙인 값입니다.<//>
    <${NotesFold} notes=${d.notes} title="계산 메모" />`;
}

/** 정리된 보기가 없는 자료(모르는 종류, 그리다 실패한 자료): 원자료 키를 그대로 내보이지 않고 내려받기만 준다. */
function OtherBody({ e, m, ctx, compact }) {
  if (compact) return html`<${Quiet} icon="doc">화면용으로 정리된 보기가 아직 없는 자료입니다. 근거 자료에서 원자료 파일로 확인할 수 있습니다.<//>`;
  return html`<div class="evb-other">
    <${Icon} name="doc" size=${22} />
    <p>이 자료는 화면용으로 정리된 보기가 아직 없습니다.</p>
    <p class="faint">내용은 원자료 파일로 확인할 수 있습니다.</p>
    <${DownloadButton} e=${e} m=${m} ctx=${ctx} />
  </div>`;
}

/* ───────────────────────── 근거 종류별 그리는 법 ─────────────────────────
   새 종류가 생기면 이 표에 한 항목만 더한다: body(전시 컴포넌트), title(제목), facts(색인에 보일 핵심 사실 1~3개).
   표에 없는 종류, 그리다 실패한 자료는 UNKNOWN_EXHIBIT 으로 그린다(제목·출처와 원자료 내려받기만). */
const EXHIBITS = {
  assumptions: {
    body: AssumptionsBody,
    title: e => (objs(e.data?.assumptions).length ? `선정 논리에서 나눈 가정 ${objs(e.data?.assumptions).length}개` : '선정 논리에서 나눈 가정'),
    facts: (e, m) => {
      const all = objs(e.data?.assumptions), q = all.filter(isQualitative).length;
      return [all.length - q > 0 && `${m?.mode === 'account' ? '계좌 파일 수치로 점검' : '공시 수치로 점검'} ${all.length - q}개`, q > 0 && `추가 질의로 확인 ${q}개`];
    },
  },
  manager_search: {
    body: ManagerSearchBody,
    title: (e, m) => {
      if (isAccount(e)) return `점검 대상 계좌: ${e.data?.account?.name || '이름 없는 계좌'}`;
      const name = (/:\s*(.+)$/.exec(e.title || '') || [])[1] || m?.manager; return name ? `‘${name}’ 검색 결과` : '운용사 검색 결과';
    },
    facts: e => (isAccount(e)
      ? [e.data?.account?.file_name && `올린 파일 ${e.data.account.file_name}`, `기준일 ${num(list(e.data?.account?.periods).length)}개`,
         objs(e.data?.iapd_firms).length ? '등록 운용사 고름' : '등록 운용사 고르지 않음']
      : [`SEC EDGAR 법인 ${objs(e.data?.edgar_entities).length}곳`, `IAPD 등록 법인 ${objs(e.data?.iapd_firms).length}곳`]),
  },
  quarter_list: {
    body: QuartersBody,
    title: e => (isNport(e) ? 'N-PORT 공시 이력' : isAccount(e) ? '계좌 보유내역 기준일(올린 파일)' : '13F 제출 이력'),
    facts: e => {
      const qs = objs(e.data?.quarters), st = filingStats(qs), n = st.recent.length;
      if (isAccount(e)) return [`기준일 ${num(qs.length)}개`, e.data?.file_name && `올린 파일 ${e.data.file_name}`];
      return [n > 0 && (st.late ? `최근 ${n}개 분기 중 ${st.late}개 기한 초과` : `최근 ${n}개 분기 기한 내 제출`),
        n > 0 && (st.amended ? `정정 공시 ${st.amended}개 분기` : '정정 공시 없음'), `전체 ${num(qs.length)}개 분기`];
    },
  },
  filing: {
    body: FilingBody,
    title: e => (isNport(e) ? (e.data?.period ? `${periodLabel(e.data.period)} 기준 N-PORT 보유내역` : 'N-PORT 보유내역')
      : isAccount(e) ? (e.data?.period ? `${periodLabel(e.data.period)} 계좌 보유내역(올린 파일)` : '계좌 보유내역(올린 파일)')
      : e.data?.period ? `${periodLabel(e.data.period)} 13F 보유내역` : '13F 보유내역'),
    facts: e => {
      const d = e.data || {};
      if (isNport(e)) {
        return [d.filing_date && `제출 ${d.filing_date}${isNum(d.days_past_deadline) && d.days_past_deadline > 0 ? ' · 지연' : ''}`,
          isNum(d.net_assets_usd) && `순자산 ${usd(d.net_assets_usd)}`, isNum(d.asset_mix?.equity_share) && `주식 비중 ${pct(d.asset_mix.equity_share)}`];
      }
      if (isAccount(e)) {
        return [d.file_rows && `파일의 ${d.file_rows}`, isNum(d.equity_rows) && `주식 ${num(d.equity_rows)}종목${d.option_rows > 0 ? ` · 옵션 ${num(d.option_rows)}건` : ''}`,
          isNum(d.total_reported_value_usd) && `평가액 ${usd(d.total_reported_value_usd)}`];
      }
      const warn = filingChecks(d, e.display).filter(c => c.state === 'warn').length;
      return [d.filing_date && `제출 ${d.filing_date}${isNum(d.days_past_deadline) && d.days_past_deadline > 0 ? ' · 지연' : ''}`,
        d.composition_label && d.composition_label !== '원본' ? d.composition_label : warn ? `공시 품질 확인할 점 ${warn}개` : isNum(d.rows) && `보유내역 ${num(d.rows)}행`,
        isNum(d.total_reported_value_usd) && `보고 금액 ${usd(d.total_reported_value_usd)}`];
    },
  },
  compare: {
    body: CompareBody,
    title: (e, m) => (rangeOf(e, m) ? `${rangeOf(e, m)} 비교` : '분기 비교'),
    facts: e => {
      const d = e.data || {}, v = d.equity_value_usd || {};
      return [isNum(v.old) && isNum(v.new) && `보유액 ${bare(usd(v.old))} → ${usd(v.new)}`,
        isNum(d.net_flow_ratio) && `순매매 ${pct(d.net_flow_ratio, { signed: true })}`,
        isNum(d.turnover_ttm?.value) ? `4분기 회전율 ${pct(d.turnover_ttm.value)}` : isNum(d.annualized_turnover) && `회전율 추정 ${pct(d.annualized_turnover)}`];
    },
  },
  checks: {
    body: ChecksBody,
    title: (e, m) => (rangeOf(e, m) ? `가정 수치 점검 · ${rangeOf(e, m)}` : '가정 수치 점검'),
    facts: e => {
      const by = k => objs(e.data?.checks).filter(c => c.status === k).length;
      return [by('PASS') > 0 && `기준 충족 ${by('PASS')}개`, by('FAIL') > 0 && `기준 이탈 ${by('FAIL')}개`, by('NOT_MEASURABLE') > 0 && `측정 불가 ${by('NOT_MEASURABLE')}개`];
    },
  },
  trend: {
    body: TrendBody,
    title: e => (objs(e.data?.rows).length ? `최근 ${objs(e.data?.rows).length}개 분기 추이`
      : isNum(e.data?.holding_age_quarters) ? `보유 기간 · 최근 ${num(e.data.quarter_ends ?? 13)}개 분기말` : '분기 추이'),
    facts: e => {
      const rows = objs(e.data?.rows), d = e.data || {};
      if (!rows.length) {
        return isNum(d.holding_age_quarters) ? [`평균 보유 ${num(d.holding_age_quarters, Number.isInteger(d.holding_age_quarters) ? 0 : 1)}분기`,
          isNum(d.held_8q_share) && `2년 이상 보유 ${pct(d.held_8q_share)}`, d.period_start && d.period_end && `${periodShort(d.period_start)}~${periodShort(d.period_end)}`] : [];
      }
      const a = rows[0], b = rows.at(-1), flows = rows.filter(r => isNum(r.net_flow_ratio));
      return [isNum(a.equity_value_usd) && isNum(b.equity_value_usd) && `보유액 ${bare(usd(a.equity_value_usd))} → ${usd(b.equity_value_usd)}`,
        flows.length > 0 && `${flows.length}개 분기 중 ${flows.filter(r => shown(r.net_flow_ratio) < 0).length}개 순매도`,
        `${periodShort(a.period)}~${periodShort(b.period)}`];
    },
  },
  position: {
    body: PositionBody,
    title: (e, m) => [issuerName(e.data?.issuer) || '종목 상세', rangeOf(e, m)].filter(Boolean).join(' · '),
    facts: e => {
      const d = e.data || {};
      return [d.status === 'new' ? `신규 편입 · 비중 ${pct(d.weight_new)}` : d.status === 'exited' ? `전량 매도 · 직전 비중 ${pct(d.weight_old)}`
        : isNum(d.weight_old) && isNum(d.weight_new) && `비중 ${pct(d.weight_old)} → ${pct(d.weight_new)}`,
        isNum(d.trade_effect_usd) && `매매 효과 ${usdS(d.trade_effect_usd)}`, isNum(d.price_effect_usd) && `주가 효과 ${usdS(d.price_effect_usd)}`];
    },
  },
  adviser: {
    body: AdviserBody,
    title: e => (issuerName(e.data?.name) ? `${issuerName(e.data.name)} 등록 정보` : '투자자문사 등록 정보'),
    facts: e => {
      const d = e.data || {};
      return [d.sec_registered != null && (d.sec_registered ? 'SEC 등록' : 'SEC 미등록'),
        `징계·분쟁 공시 ${d.adv_disclosures == null ? '확인 불가' : d.adv_disclosures ? '해당 있음' : '해당 없음'}`, d.adv_filing_date && `Form ADV ${d.adv_filing_date}`];
    },
  },
  adv: {
    body: AdvBody,
    title: e => (issuerName(e.data?.name) ? `${issuerName(e.data.name)} Form ADV 등록 사항` : 'Form ADV 등록 사항'),
    facts: e => {
      const d = e.data || {}, rc = d.raum_change, cov = d.coverage_13f;
      return [isNum(d.raum_total_usd) && `운용자산 ${usd(d.raum_total_usd)}`,
        rc && isNum(rc.change_pct) && !rc.same_filing ? `1년 ${pct(rc.change_pct, { signed: true })}` : d.item11_any_yes != null && `징계 이력 ${d.item11_any_yes ? '해당 있음' : '해당 없음'}`,
        cov && isNum(cov.ratio) && `13F 포착 ${pct(cov.ratio)}${cov.period ? ` · ${periodShort(cov.period)}` : ''}`];
    },
  },
  performance: {
    body: PerformanceBody,
    title: (e, m) => (rangeOf(e, m) ? `${rangeOf(e, m)} 보유 종목 기준 수익률` : '보유 종목 기준 수익률(추정)'),
    facts: e => {
      const d = e.data || {}, b = d.benchmark;
      return [isNum(d.covered_return_pct) && `수익률(추정) ${pct(d.covered_return_pct, { signed: true })}`,
        b && isNum(b.excess_return_pct) ? `벤치마크 대비 ${ppx(b.excess_return_pct)}` : isNum(d.covered_weight) && `포착 비중 ${pct(d.covered_weight, { digits: 0 })}`,
        isNum(d.sector_drift_pct) && `업종 비중 변화 ${pct(d.sector_drift_pct)}`];
    },
  },
  performance_trend: {
    body: PerformanceTrendBody,
    title: e => (isNum(e.data?.n_quarters) ? `최근 ${num(e.data.n_quarters)}개 분기 보유 종목 기준 수익률` : '보유 종목 기준 수익률 추이'),
    facts: e => {
      const d = e.data || {};
      return [isNum(d.cumulative_return_pct) && `누적(추정) ${pct(d.cumulative_return_pct, { signed: true })}`,
        isNum(d.cumulative_excess_return_pct) && `벤치마크 대비 ${ppx(d.cumulative_excess_return_pct)}`,
        d.period_start && d.period_end && `${periodShort(d.period_start)}~${periodShort(d.period_end)}`];
    },
  },
  fund_profile: {
    body: FundProfileBody,
    title: e => (issuerFull(e.data?.name) ? `${issuerFull(e.data.name)} 펀드 개요` : '펀드 개요'),
    facts: e => {
      const d = e.data || {}, l = d.latest || {};
      return [d.fund_type, isNum(l.net_assets_usd) && `순자산 ${usd(l.net_assets_usd)}`, objs(d.advisers)[0] && `자문사 ${issuerName(objs(d.advisers)[0].name)}`];
    },
  },
  fund_returns: {
    body: FundReturnsBody,
    title: e => (e.data?.fund?.ticker ? `${e.data.fund.ticker} 수익률과 벤치마크 비교` : '펀드 수익률과 벤치마크 비교'),
    facts: e => {
      const t = e.data?.trailing_12m;
      return [t && isNum(t.fund_return) && `12개월 ${pct(t.fund_return, { signed: true })}`, t && isNum(t.difference) && `벤치마크 대비 ${ppx(t.difference)}`,
        t?.end_month && `${monthShort(t.end_month)}까지`];
    },
  },
  composition: {
    // 요약 보고서의 '구성 변화와 기여 종목'과 같은 표(숫자 칸·요약 문장 없이). 표 안의 근거 번호는 서랍 안에서 넘어간다(돌아가기 가능)
    body: ({ e, m, ctx, onOpen }) => html`<${CompositionBody} d=${e.data} disp=${e.display || {}} m=${m} compact=${true}
      ctx=${onOpen ? { ...ctx, openEvidence: onOpen } : ctx} />`,
    title: e => (e.data?.period_old ? `${periodRange(e.data.period_old, e.data.period_new)} 구성 변화와 기여 종목` : '구성 변화와 기여 종목'),
    facts: e => {
      const d = e.data || {}, top = objs(d.contributors?.top)[0];
      return [isNum(d.added_count) && `편입 ${num(d.added_count)}개`, isNum(d.removed_count) && `편출 ${num(d.removed_count)}개`,
        top && `가장 크게 더한 종목 ${top.name || issuerName(top.issuer)}`];
    },
  },
  fund_search: {
    body: FundSearchBody,
    title: e => (e.data?.query ? `‘${e.data.query}’ 등록 펀드 검색` : '등록 펀드 검색'),
    facts: e => [`후보 ${num(objs(e.data?.candidates).length)}개`],
  },
  nport: {
    body: NportBody,
    title: e => (issuerFull(e.data?.series_name) ? `${issuerFull(e.data.series_name)} 자금 흐름` : '등록 펀드 자금 흐름'),
    facts: e => {
      const cq = objs(e.data?.calendar_quarters).filter(c => c.quarter_end).sort((a, b) => String(a.quarter_end).localeCompare(String(b.quarter_end)));
      const last = cq.at(-1);
      return [last && isNum(last.net_flow_ratio) && `${periodShort(last.quarter_end)} 순유출입 ${pct(last.net_flow_ratio, { signed: true })}`,
        cq.length > 0 && `${num(cq.length)}개 분기 중 ${num(cq.filter(c => isNum(c.net_flow_ratio) && shown(c.net_flow_ratio) < 0).length)}개 순유출`,
        list(e.data?.tickers).slice(0, 2).join(', ')];
    },
  },
  brochure: {
    body: BrochureBody,
    title: e => (issuerName(e.data?.firm_name) ? `${issuerName(e.data.firm_name)} 브로셔·핵심 인력` : '운용사 브로셔·핵심 인력'),
    facts: e => {
      const d = e.data || {};
      return [d.brochure_date && `${d.brochure_date} 판`, d.part2b_included ? `핵심 인력 ${num(objs(d.key_personnel).length)}명` : list(d.documents).length ? '핵심 인력 설명서 없음' : '브로셔 없음',
        isNum(d.key_person_departures) && `1년 새 빠진 인물 ${num(d.key_person_departures)}명`];
    },
  },
};
const UNKNOWN_EXHIBIT = { body: OtherBody, title: e => plain(e?.title || '').trim() || '근거 자료', facts: () => [] };
const exhibitOf = e => (Object.hasOwn(EXHIBITS, typeKey(e)) ? EXHIBITS[typeKey(e)] : UNKNOWN_EXHIBIT);

/** 전시를 그리다 오류가 나면(서버가 보낸 모양이 예상과 다를 때) 화면 전체가 멈추지 않게 일반 보기로 바꾼다. */
class Safe extends Component {
  constructor(props) { super(props); this.state = { failedId: null }; }
  componentDidCatch() { this.setState({ failedId: this.props.id }); }
  render() { return this.state.failedId === this.props.id ? this.props.fallback : this.props.children; }
}

/** 근거 자료 본문(종류별 전시). compact 면 다른 화면 안에 넣는 작은 판으로 그린다.
 *  onOpen 을 주면(근거 서랍) 본문 안의 다른 근거 번호를 눌렀을 때 서랍 안에서 그 근거로 넘어간다(돌아가기 가능). */
export function EvidenceBody({ e, m, ctx, compact, onOpen }) {
  if (!e) return null;
  const Body = exhibitOf(e).body;
  const cls = Body === OtherBody ? 'other' : typeKey(e).replace(/[^a-z0-9]+/gi, '-');
  return html`<div class=${cx('evb', 'evb-type-' + cls, compact && 'is-compact')}>
    <${Safe} id=${e.id} fallback=${html`<${OtherBody} e=${e} m=${m} ctx=${ctx} compact=${compact} />`}>
      <${Body} e=${e} m=${m} ctx=${ctx} compact=${compact} onOpen=${onOpen} />
    <//>
  </div>`;
}

/* ───────────────────────── 근거 서랍 ───────────────────────── */

const FOCUSABLE = 'a[href], button:not([disabled]), [tabindex]:not([tabindex="-1"])';
function trapFocus(ev, root) {
  if (!root) return;
  const items = [...root.querySelectorAll(FOCUSABLE)].filter(el => el.offsetParent !== null);
  if (!items.length) { ev.preventDefault(); return; }
  const first = items[0], last = items.at(-1), act = document.activeElement;
  if (!root.contains(act)) { ev.preventDefault(); first.focus(); }
  else if (ev.shiftKey && (act === first || act === root)) { ev.preventDefault(); last.focus(); }
  else if (!ev.shiftKey && act === last) { ev.preventDefault(); first.focus(); }
}

const EvChip = ({ id, m, onOpen }) => {
  const t = m?.evidence?.[id];
  return html`<button type="button" class="ref ref-ev" title=${t ? `${typeDef(t).label} · ${evidenceTitle(t, m)}` : '근거 자료 열기'} onClick=${() => onOpen(id)}>${id}</button>`;
};

export function EvidenceDrawer({ e, missingId, m, ctx }) {
  const open = Boolean(e || missingId);
  const id = e?.id || missingId || null;
  const panel = useRef(null), body = useRef(null), trail = useRef([]);
  const close = useRef(ctx.closeEvidence);
  close.current = ctx.closeEvidence;

  useEffect(() => {
    if (!open) return undefined;
    const before = document.activeElement;
    const onKey = ev => {
      if (ev.key === 'Escape') { ev.preventDefault(); close.current(); }
      else if (ev.key === 'Tab') trapFocus(ev, panel.current);
    };
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('keydown', onKey);
      trail.current = [];
      if (before && document.contains(before) && typeof before.focus === 'function') before.focus({ preventScroll: true });
    };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    if (panel.current) panel.current.focus({ preventScroll: true });
    if (body.current) body.current.scrollTop = 0;
  }, [open, id]);

  if (!open) return null;
  const jump = next => { if (next && next !== id) { trail.current.push(id); ctx.openEvidence(next); } };
  const back = () => { const prev = trail.current.pop(); if (prev) ctx.openEvidence(prev); };
  const prevId = trail.current.at(-1);
  const generic = e ? exhibitOf(e).body === OtherBody : false;
  const src = e ? sourceLabel(e, m) : '';
  // 가벼운 문서로 연 실행에서 이 근거의 표시(display)를 아직 받지 않았다: 제목과 출처만 먼저 보이고 본문 자리는 받는 동안 비워 둔다(app.js 가 받는다)
  const pending = Boolean(e && m?.pendingEvidence?.has(String(e.id)));

  return html`
    <div class="drawer-backdrop evd-backdrop" onClick=${ctx.closeEvidence}>
      <aside class="drawer evd" ref=${panel} role="dialog" aria-modal="true" aria-labelledby="evd-title" tabindex="-1" onClick=${ev => ev.stopPropagation()}>
        <header class="drawer-head evd-head">
          <div class="evd-head-id">
            ${prevId && html`<button type="button" class="btn btn-ghost btn-sm evd-back" onClick=${back} title=${`근거 ${prevId} 화면으로 돌아가기`}><${Icon} name="arrowLeft" />${prevId}</button>`}
            <span class="ref ref-ev evd-id">${id}</span>
            <span class="evd-type">${e ? typeDef(e).label : '근거 자료'}</span>
          </div>
          <button type="button" class="btn btn-ghost btn-sm evd-close" onClick=${ctx.closeEvidence} aria-label="근거 서랍 닫기" title="닫기 (Esc)"><${Icon} name="x" /></button>
        </header>
        <div class="drawer-body evd-body" ref=${body} key=${id}>
          ${e ? html`
            <div class="evd-intro">
              <h2 class="evd-title" id="evd-title">${evidenceTitle(e, m)}</h2>
              <p class="evd-source">
                ${src && html`<span><span class="faint">출처</span> ${src}</span>`}
                ${isHttp(e.url) && html`<a href=${e.url} target="_blank" rel="noopener noreferrer">원문 열기<${Icon} name="external" size=${12} /></a>`}
                ${e.fetched_at && html`<span class="num"><span class="faint">수집</span> ${dateTime(e.fetched_at)}</span>`}
                ${e.synthetic && html`<${Chip} tone="warn">가상 데이터<//>`}
              </p>
              <${Lineage} e=${e} m=${m} ctx=${ctx} onOpen=${jump} />
            </div>
            ${pending ? html`<div class="run-skeleton evd-wait" aria-busy="true" aria-label="불러오는 중"><${Skeleton} w="45%" h=${16} /><${Skeleton} h=${120} /><${Skeleton} h=${180} /></div>`
              : html`<${EvidenceBody} e=${e} m=${m} ctx=${ctx} onOpen=${jump} />`}`
          : html`<div class="evd-missing">
              <${Icon} name="search" size=${26} />
              <h2 class="evd-title" id="evd-title">이 근거 자료를 찾을 수 없습니다</h2>
              <p>문장에 ${missingId} 번호가 인용됐지만, 이 실행이 모은 근거 자료에는 없습니다.${m?.running ? ' 실행 중이라면 아직 도착하지 않았을 수 있습니다.' : ''}</p>
              <button type="button" class="btn" onClick=${() => { ctx.closeEvidence(); ctx.setTab('evidence'); }}>근거 자료 전체 보기</button>
            </div>`}
        </div>
        ${e && !generic && !pending && html`<footer class="evd-foot">
          <${DownloadButton} e=${e} m=${m} ctx=${ctx} />
          <span class="evd-foot-note">화면에 보이는 내용의 원자료입니다 · 감사·재현용</span>
        </footer>`}
      </aside>
    </div>`;
}

/* ───────────────────────── 근거 자료 탭(색인) ───────────────────────── */

const TYPE_ORDER = ['assumptions', 'manager_search', 'fund_profile', 'adviser', 'adv', 'brochure', 'quarter_list', 'checks', 'compare', 'trend', 'position',
  'performance', 'performance_trend', 'fund_returns', 'composition', 'fund_search', 'nport', 'filing', 'other'];
const periodKey = e => e.data?.period_new || e.data?.period || '';

function sortGroup(type, items, m) {
  const byId = (a, b) => idNum(a.id) - idNum(b.id);
  if (type === 'compare' || type === 'filing') {
    return items.slice().sort((a, b) => (b.id === m.compareEvidenceId) - (a.id === m.compareEvidenceId) || periodKey(b).localeCompare(periodKey(a)) || byId(a, b));
  }
  if (type === 'trend') return items.slice().sort((a, b) => list(b.data?.rows).length - list(a.data?.rows).length || byId(a, b));
  return items.slice().sort(byId);
}

function IndexRow({ e, m, ctx, cites }) {
  const title = evidenceTitle(e, m), facts = evidenceSummary(e, m), n = cites.length;
  const focus = e.id === m.compareEvidenceId;
  return html`<li>
    <button type="button" class="evi-row" data-ev=${e.id} onClick=${() => ctx.openEvidence(e.id)}
      title=${[title, ...facts.filter(f => typeof f === 'string' && f)].join('\n')}
      aria-label=${`${e.id} ${title}${n ? `, 요약 보고서 인용 ${n}곳` : ''}. 눌러서 자세히 보기`}>
      <span class="ref ref-ev evi-id">${e.id}</span>
      <span class="evi-title"><span class="evi-title-text">${title}</span>${focus && html`<span class="evi-flag">판정 기준 분기</span>`}</span>
      <span class="evi-facts num">${facts.map((f, i) => html`<span class="evi-fact" key=${i}>${f}</span>`)}</span>
      <span class="evi-cited">${n > 0 && html`<span class="evi-cited-on num" title=${`요약 보고서의 신호·가정 판정·추가 질의 ${n}곳에서 인용`}><span class="dot"></span>인용 ${n}</span>`}</span>
      <${Icon} name="chevronRight" class="evi-go" />
    </button>
  </li>`;
}

export function EvidenceList({ m, ctx }) {
  const [filter, setFilter] = useState('all');
  const [citedOnly, setCitedOnly] = useState(false);
  const all = list(m?.evidenceList);
  const cites = useMemo(() => citationIndex(m), [m]);
  const groups = useMemo(() => {
    const present = [...new Set(all.map(typeOf))];
    const order = [...TYPE_ORDER.filter(t => t !== 'other'), ...present.filter(t => !TYPE_ORDER.includes(t)), 'other'];   // 새 종류는 '근거 자료' 앞에
    return order.map(type => {
      const items = sortGroup(type, all.filter(e => typeOf(e) === type), m);
      const def = items.length && items.every(isNport) && NPORT_TYPE_LABELS[type] ? { ...EVIDENCE_TYPES[type], ...NPORT_TYPE_LABELS[type] }
        : m?.mode === 'account' && ACCOUNT_WORDING.EVIDENCE_TYPES[type] ? { ...EVIDENCE_TYPES[type], ...ACCOUNT_WORDING.EVIDENCE_TYPES[type] }
        : EVIDENCE_TYPES[type] || { label: '근거 자료', source: '' };
      return { type, def, items };
    }).filter(g => g.items.length);
  }, [m]);

  if (!all.length) {
    return html`<${Empty} icon="layers" title=${m?.running ? '아직 모은 근거가 없습니다' : '이 실행에는 근거 자료가 없습니다'}>
      ${m?.running ? (m.mode === 'account' ? '에이전트가 올린 계좌 보유내역을 조사하기 시작하면 여기에 차례로 쌓입니다.' : '에이전트가 공시를 조사하기 시작하면 여기에 차례로 쌓입니다.') : '실행이 근거를 모으기 전에 끝났습니다.'}<//>`;
  }
  const citedCount = all.filter(e => cites[e.id]?.length).length;
  const active = groups.some(g => g.type === filter) ? filter : 'all';
  const visible = groups
    .filter(g => active === 'all' || g.type === active)
    .map(g => ({ ...g, items: citedOnly ? g.items.filter(e => cites[e.id]?.length) : g.items }))
    .filter(g => g.items.length);

  return html`
    <div class="evi">
      <div class="evi-top">
        <p class="evi-intro">에이전트가 조사하며 모은 근거 <b class="num">${all.length}건</b>입니다. 요약 보고서와 판정에 붙은 근거 번호(E1, E2…)를 누르면 해당 자료가 열립니다.${m?.running ? ' 조사가 진행되는 동안 계속 늘어납니다.' : ''}</p>
        ${citedCount > 0 && html`<button type="button" class=${cx('evi-toggle', citedOnly && 'is-on')} role="switch" aria-checked=${citedOnly} onClick=${() => setCitedOnly(v => !v)}>
          <span class="evi-toggle-knob" aria-hidden="true"></span>요약 보고서에 인용된 ${citedCount}건만</button>`}
      </div>
      <div class="evi-filters" role="group" aria-label="근거 종류로 거르기">
        <button type="button" class=${cx('evi-filter', active === 'all' && 'is-on')} aria-pressed=${active === 'all'} onClick=${() => setFilter('all')}>전체<span class="evi-filter-n num">${all.length}</span></button>
        ${groups.map(g => html`<button type="button" key=${g.type} class=${cx('evi-filter', active === g.type && 'is-on')} aria-pressed=${active === g.type}
          onClick=${() => setFilter(active === g.type ? 'all' : g.type)}>${g.def.label}<span class="evi-filter-n num">${g.items.length}</span></button>`)}
      </div>
      ${visible.length ? html`<div class="evi-index">
        ${visible.map(g => html`<section class="evi-group" key=${g.type} aria-label=${g.def.label}>
          <header class="evi-group-hd">
            <h3 class="evi-group-title">${g.def.label}</h3><span class="evi-group-n num">${g.items.length}</span>
            <span class="evi-group-src">${sourceLabel(g.items[0], m)}</span>
          </header>
          <ul class="evi-rows">${g.items.map(e => html`<${IndexRow} key=${e.id} e=${e} m=${m} ctx=${ctx} cites=${cites[e.id] || []} />`)}</ul>
        </section>`)}
      </div>` : html`<${Empty} icon="search" title="조건에 맞는 근거가 없습니다">
        <button type="button" class="btn btn-sm" onClick=${() => { setFilter('all'); setCitedOnly(false); }}>전체 보기</button><//>`}
    </div>`;
}
