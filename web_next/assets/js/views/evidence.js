// 근거 자료: 색인(「근거 자료」 탭), 오른쪽 근거 서랍, 근거 종류별 전시.
// 원자료(JSON)는 화면에 그리지 않는다. 감사·재현용으로 파일 내려받기만 둔다.
import { html, cx, Component, useState, useEffect, useRef, useMemo } from '../lib.js';
import { Chip, Icon, Empty, Notice } from '../ui.js';
import { BulletBar, BarSeries, SplitBar, WeightBar } from '../charts.js';
import { EVIDENCE_TYPES, CHECK_STATUS, ASSUMPTION_STATUS, METRICS, optionKind, metricShort } from '../labels.js';
import {
  num, pct, pp, usd, usdExact, quarter, quarterShort, quarterRange, dateTime, dateOnly, metricValue, measureTexts, criterionText,
  issuerName, issuerFull, isNum, DASH,
} from '../format.js';
import { evidenceType } from '../model.js';
import { plain } from '../rich.js';

/* ───────────────────────── 표기 도우미 ───────────────────────── */

const typeKey = e => String(e?.type || evidenceType(e) || 'other');                     // 서버가 준 종류 그대로(모르는 종류일 수 있다)
const typeOf = e => (EVIDENCE_TYPES[typeKey(e)] ? typeKey(e) : 'other');                // 이름을 아는 종류, 모르면 '근거 자료'
const typeDef = e => EVIDENCE_TYPES[typeOf(e)] || { label: '근거 자료', source: '' };
const isHttp = u => /^https?:\/\//i.test(u || '');
const usdS = v => usd(v, { signed: true });
const bare = s => String(s).replace(/\s*달러$/, '');                 // 단위를 표 머리로 올릴 때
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

const rangeOf = (e, m) => { const p = periodsOf(e, m); return p ? quarterRange(p[0], p[1]) : ''; };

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

function filingStats(quarters, n = 12) {
  const recent = quarters.slice().sort((a, b) => String(b.period).localeCompare(String(a.period))).slice(0, n);
  return {
    recent,
    late: recent.filter(q => isNum(q.filing_lag_days) && q.filing_lag_days > 45).length,
    amended: recent.filter(q => list(q.amendments).length > 0).length,
  };
}

/** 근거 번호 → 브리프에서 이 근거를 인용한 곳 */
function citationIndex(m) {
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
  const src = typeDef(e).source || '';
  if (e?.synthetic && /SEC/.test(src)) return m?.sourceName || '가상 데이터(개발용)';
  return src;
}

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
    <div class="evb-kpi" key=${k.label}>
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
  </span>`;

/** 주가 효과 / 매매 효과 막대의 이름표. 매매 효과는 순매수·순매도이지 고객 자금 흐름이 아니다. */
const effectParts = (price, trade) => [{ label: '주가 효과', value: price }, { label: html`매매 효과<small>(순매수·순매도)</small>`, value: trade }];
const FirmWideNote = () => html`<p class="evb-quiet"><${Icon} name="info" size=${14} /><span>13F는 운용사 전체 계좌를 합친 공시입니다. 위탁 계좌 기준 수치는 수탁 자료로 확인합니다.</span></p>`;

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
      <span class="evb-lead-sub">${[all.length - qual > 0 && `${all.length - qual}개는 공시 수치로 점검합니다.`, qual > 0 && `${qual}개는 공시로 잴 수 없어 추가 질의로 확인합니다.`].filter(Boolean).join(' ')}</span></p>`}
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
  const all = useMemo(() => objs(e.data?.quarters).sort((a, b) => String(b.period).localeCompare(String(a.period))), [e]);
  const first = compact ? 4 : 12;
  const { limit, toggle } = useMore(all.length, first);
  if (!all.length) return html`<${Quiet}>제출 이력이 없습니다.<//>`;
  const s = filingStats(all, 12);
  const n = s.recent.length;
  const lead = `최근 ${n}개 분기 ${s.late ? `중 ${s.late}개 분기가 기한(분기말 후 45일)을 넘겨 제출됐고` : n > 1 ? '모두 기한(분기말 후 45일) 안에 제출됐고' : '기한(분기말 후 45일) 안에 제출됐고'}, `
    + (s.amended ? `정정 공시는 ${s.amended}개 분기에 있었습니다.` : '정정 공시는 없었습니다.');
  return html`
    <p class="evb-lead">${lead}</p>
    <div class="evb-table table-wrap">
      <table class="table table-compact evb-quarters">
        <thead><tr><th>분기</th><th>제출일</th><th class="r">분기말 후 경과</th><th>정정 공시</th></tr></thead>
        <tbody>${all.slice(0, limit).map(q => {
          const late = isNum(q.filing_lag_days) && q.filing_lag_days > 45;
          const am = list(q.amendments).length;
          return html`<tr key=${q.period} title=${q.accession ? `접수 번호 ${q.accession}` : undefined}>
            <td class="evb-q num"><span class="evb-q-long">${quarter(q.period)}</span><span class="evb-q-short" title=${quarter(q.period)}>${quarterShort(q.period)}</span></td>
            <td class="num nowrap">${q.filing_date || html`<span class="faint">제출 없음</span>`}${q.notice_filing && html`<${Chip} tone="neutral" outline class="evb-tag" title="보유내역 없이 다른 운용사 보고서에 포함됐다고 알리는 통지(13F-NT)">통지 제출<//>`}</td>
            <td class="r">${isNum(q.filing_lag_days) ? html`<span class=${cx('evb-lag', late && 'is-late')}>${late && html`<span class="evb-lag-flag"><span class="evb-wide-only">기한 </span>초과</span>`}${num(q.filing_lag_days)}일</span>` : DASH}</td>
            <td>${am > 0 ? html`<${Chip} tone="warn" class="evb-tag" title=${`정정 공시 접수 번호: ${list(q.amendments).join(', ')}`}>정정 ${am}건<//>` : html`<span class="faint">없음</span>`}</td>
          </tr>`;
        })}</tbody>
      </table>
    </div>
    ${toggle(`전체 ${num(all.length)}개 분기 보기`, `최근 ${Math.min(first, all.length)}개 분기만 보기`)}`;
}

/* ───────────────────────── 13F 공시 원문 ───────────────────────── */

function HoldingsTable({ rows }) {
  const { limit, toggle } = useMore(rows.length, 10);
  // 서버는 보유액 상위 종목만 보낸다(옵션 제외). 비중은 주식 보유액 합계 대비다.
  const max = Math.max(...rows.map(r => (isNum(r.weight) ? r.weight : 0)), 0.0001);
  const hasShares = rows.some(r => isNum(r.shares));
  return html`
    <div class="evb-table table-wrap"><table class="table table-compact">
      <thead><tr><th>종목</th><th class="r">비중</th><th class="r">보유액<span class="evb-th-unit">달러</span></th>${hasShares && html`<th class="r evb-wide-only">주식 수</th>`}</tr></thead>
      <tbody>${rows.slice(0, limit).map((r, i) => html`<tr key=${(r.cusip || r.issuer) + i}>
        <td><${Issuer} row=${r} /></td>
        <td class="r evb-weight"><${WeightBar} value=${r.weight} max=${max} tone="neutral" /><span>${pct(r.weight)}</span></td>
        <td class="r" title=${usdExact(r.value_usd)}>${bare(usd(r.value_usd))}</td>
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

function FilingBody({ e, m, compact }) {
  const d = e.data || {};
  const lag = lagDays(d.period, d.filing_date);
  const accession = (/\d{10}-\d{2}-\d{6}/.exec(`${e.title || ''} ${e.url || ''}`) || [])[0];
  const holdings = objs(e.display?.top_holdings), options = objs(e.display?.options);
  return html`
    <div class="evb-doc">
      <dl class="kv evb-kv">
        <dt>기준 분기</dt><dd class="num">${d.period ? html`${quarter(d.period)} <span class="faint">${d.period} 기준</span>` : DASH}</dd>
        <dt>제출일</dt><dd class="num">${d.filing_date || DASH}${isNum(lag) && html` <span class=${lag > 45 ? 'evb-warn' : 'faint'}>분기말 후 ${num(lag)}일${lag > 45 ? ' · 기한(45일) 초과' : ''}</span>`}</dd>
        <dt>보유내역</dt><dd class="num">${isNum(d.rows) ? `${num(d.rows)}행` : DASH} <span class="faint">옵션 포함</span></dd>
        <dt>보고 금액 합계</dt><dd class="num" title=${usdExact(d.total_reported_value_usd)}>${usd(d.total_reported_value_usd)}</dd>
        ${accession && !compact && html`<dt>접수 번호</dt><dd class="mono">${accession}</dd>`}
      </dl>
      ${isHttp(e.url) ? html`<div class="evb-doc-foot">
          <span>${holdings.length ? 'SEC EDGAR에 접수된 원문입니다.' : '종목별 금액과 주식 수는 SEC 원문에서 확인할 수 있습니다.'}</span>
          <a class="btn btn-primary btn-sm" href=${e.url} target="_blank" rel="noopener noreferrer">SEC 원문 열기<${Icon} name="external" /></a></div>`
        : e.synthetic ? html`<div class="evb-doc-foot"><span>개발용 가상 데이터라 SEC 원문이 없습니다.</span></div>` : null}
    </div>
    ${holdings.length > 0 && !compact && html`<${Sec} title="보유 종목" note=${`보유액 상위 ${num(holdings.length)}개 · 비중은 주식 보유액 대비`}><${HoldingsTable} rows=${holdings} /><//>`}
    ${options.length > 0 && !compact && html`<${Sec} title="옵션 포지션" note="금액은 기초자산 기준"><${OptionsTable} rows=${options.map(optionRow)} single /><//>`}`;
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
        <td class="r" title=${usdExact(r.price_effect_usd)}>${bare(usdS(r.price_effect_usd))}</td>
        <td class="r" title=${usdExact(r.trade_effect_usd)}>${bare(usdS(r.trade_effect_usd))}</td>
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

function CompareBody({ e, m, compact }) {
  const d = e.data || {};
  const v = d.equity_value_usd || {}, n = d.n_equity_positions || {}, t10 = d.top10_weight || {}, mx = d.max_position || {};
  const dv = isNum(v.old) && isNum(v.new) ? v.new - v.old : null;
  const dn = isNum(n.old) && isNum(n.new) ? n.new - n.old : null;
  const sameMax = mx.old && mx.new && (mx.old.cusip || mx.old.issuer) === (mx.new.cusip || mx.new.issuer);
  const flow = d.net_flow_ratio;
  const kpis = [
    { label: '주식 보유액', value: html`<${Money} v=${v.new} />`,
      sub: !isNum(v.old) ? null : isNum(d.equity_value_change_pct) ? html`<span title=${usdExact(v.old)}>${usd(v.old)}</span>에서 ${pct(d.equity_value_change_pct, { signed: true })}` : `직전 ${usd(v.old)}` },
    { label: '순매매 비율', value: pct(flow, { signed: true }),
      sub: !isNum(flow) ? null : shown(flow) < 0 ? '직전 분기 보유액 대비 순매도' : shown(flow) > 0 ? '직전 분기 보유액 대비 순매수' : '순매매가 거의 없음' },
    { label: '보유내역 기반 회전율 추정', value: pct(d.annualized_turnover), sub: isNum(d.quarterly_turnover) ? `연환산 · 분기 ${pct(d.quarterly_turnover)}` : '연환산' },
    { label: '보유 종목 수', value: cnt(n.new), sub: dn == null ? null : dn === 0 ? '직전 분기와 같음' : `${cnt(n.old)}에서 ${signedCnt(dn)}` },
    { label: '상위 10종목 비중', value: pct(t10.new), sub: isNum(t10.old) && isNum(t10.new) ? `${pct(t10.old)}에서 ${pp(t10.new - t10.old)}` : null },
    { label: '최대 종목 비중', value: pct(mx.new?.weight),
      sub: mx.new ? html`<span title=${issuerFull(mx.new.issuer)}>${issuerName(mx.new.issuer)}</span>${isNum(mx.old?.weight) && html` · 직전 ${sameMax ? '' : issuerName(mx.old.issuer) + ' '}${pct(mx.old.weight)}`}` : null },
  ];
  if (compact) {
    return html`<${Kpis} items=${kpis.slice(0, 4)} cols=${4} />
      <${Decomposition} dv=${dv} price=${d.price_effect_usd} trade=${d.trade_effect_usd} />`;
  }
  const options = mergeOptions(d.option_positions_old, d.option_positions_new);
  const splits = objs(d.split_adjusted_positions);
  const newTop = objs(d.new_positions_top5), outTop = objs(d.exited_positions_top5);
  const nNew = isNum(d.new_positions_count) ? d.new_positions_count : newTop.length, nOut = isNum(d.exited_positions_count) ? d.exited_positions_count : outTop.length;
  return html`
    <${Kpis} items=${kpis} />
    <${Decomposition} dv=${dv} price=${d.price_effect_usd} trade=${d.trade_effect_usd} residual=${d.identity_residual_usd} />
    <${PositionsSection} d=${d} display=${e.display} />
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
    <${FirmWideNote} />`;
}

/* ───────────────────────── 가정 수치 점검 ───────────────────────── */

function ChecksBody({ e, m, compact }) {
  const checks = objs(e.data?.checks);
  if (!checks.length) return html`<${Quiet}>점검 결과가 아직 없습니다.<//>`;
  const by = k => checks.filter(c => c.status === k).length;
  const items = checks.map(c => {
    const a = m?.assumptionById?.[c.assumption_id];
    const q = c.status === 'NOT_MEASURABLE' || isQualitative(c);
    return { c, a, q, t: measureTexts(c), st: CHECK_STATUS[c.status] || CHECK_STATUS.NOT_MEASURABLE,
      name: a?.label && !/…$/.test(a.label) ? a.label : q ? '정성 항목' : metricName(c.metric) };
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
      const bullet = !q && ['<=', '>=', 'between'].includes(c.operator) && isNum(c.value) && isNum(c.threshold);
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
            </div>`}
      </li>`;
    })}</ul>
    <${FirmWideNote} />`;
}

/* ───────────────────────── 분기 추이 ───────────────────────── */

/** 가정에 이 지표의 수치 기준이 있으면 차트 기준선으로 쓴다 */
function thresholdOf(m, metric) {
  const a = list(m?.assumptions).find(x => x.metric === metric && isNum(x.threshold) && (x.operator === '<=' || x.operator === '>='));
  if (!a) return null;
  const whole = Number.isInteger(Math.round(a.threshold * 1e6) / 1e4);
  return { value: a.threshold, op: a.operator, label: `기준 ${pct(a.threshold, { digits: whole ? 0 : 1, signed: METRICS[metric]?.unit === 'pct_signed' })}` };
}

function trendReading(rows) {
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
  if (rows.length > 1 && isNum(a.equity_value_usd) && isNum(b.equity_value_usd) && a.equity_value_usd > 0) {
    const chg = b.equity_value_usd / a.equity_value_usd - 1;
    out.push(`주식 보유액은 ${quarter(a.period)} ${usd(a.equity_value_usd)}에서 ${quarter(b.period)} ${usd(b.equity_value_usd)}로 ${pct(Math.abs(chg))} ${chg < 0 ? '줄었습니다' : '늘었습니다'}.`);
  }
  return out;
}

const pct0 = (x, signed) => (Math.round(x * 100) === 0 ? '0%' : pct(x, { digits: 0, signed }));

function TrendChart({ title, latest, note, items, format, threshold }) {
  return html`<figure class="evb-chart">
    <figcaption><span class="evb-chart-title">${title}</span>${note && html`<span class="evb-chart-note">${note}</span>`}<b class="evb-chart-latest num">${latest}</b></figcaption>
    <${BarSeries} items=${items} format=${format} threshold=${threshold} height=${132} highlightLast=${false} />
  </figure>`;
}

function TrendBody({ e, m, compact }) {
  const rows = objs(e.data?.rows).filter(r => r.period);
  if (!rows.length) return html`<${Quiet}>표시할 분기가 없습니다.<//>`;
  const last = rows.at(-1);
  const [lead, sub] = trendReading(rows);
  const tFlow = thresholdOf(m, 'net_flow_ratio'), tTurn = thresholdOf(m, 'annualized_turnover');
  const breach = (t, x) => t && isNum(x) && (t.op === '<=' ? x > t.value : x < t.value);
  const lab = r => quarterShort(r.period);
  const flowChart = html`<${TrendChart} title="순매매 비율" note="직전 분기 보유액 대비" latest=${pct(last.net_flow_ratio, { signed: true })} threshold=${tFlow}
    format=${x => pct0(x, true)}
    items=${rows.map(r => {
      const sgn = isNum(r.net_flow_ratio) ? shown(r.net_flow_ratio) : 0;
      return { label: lab(r), value: r.net_flow_ratio, title: quarter(r.period), tone: sgn < 0 ? 'bad' : sgn > 0 ? 'good' : 'neutral', dim: Boolean(tFlow) && !breach(tFlow, r.net_flow_ratio) };
    })} />`;
  if (compact) return html`${lead && html`<p class="evb-lead">${lead}</p>`}<div class="evb-charts">${flowChart}</div>`;
  const overTurn = tTurn ? rows.filter(r => breach(tTurn, r.annualized_turnover)).length : 0;
  return html`
    ${lead && html`<p class="evb-lead">${lead}${sub && html` <span class="evb-lead-sub">${sub}</span>`}</p>`}
    <div class="evb-charts">
      <${TrendChart} title="주식 보유액" note="억 달러" latest=${usd(last.equity_value_usd)} format=${x => num(x / 1e8)}
        items=${rows.map((r, i) => ({ label: lab(r), value: r.equity_value_usd, tone: i === rows.length - 1 ? 'ink' : 'neutral', title: quarter(r.period) }))} />
      ${flowChart}
      <${TrendChart} title="보유내역 기반 회전율 추정" note=${tTurn && overTurn > 0 ? `연환산 · ${overTurn}개 분기가 기준 초과` : '연환산'} latest=${pct(last.annualized_turnover)} threshold=${tTurn}
        format=${x => pct0(x)}
        items=${rows.map(r => ({ label: lab(r), value: r.annualized_turnover, tone: breach(tTurn, r.annualized_turnover) ? 'warn' : 'neutral', title: quarter(r.period) }))} />
    </div>
    <${Sec} title="분기별 수치" note="최신 분기부터">
      <div class="evb-table table-wrap"><table class="table table-compact evb-trend-table">
        <thead><tr><th>분기</th><th class="r">보유액<span class="evb-th-unit">달러</span></th><th class="r">순매매</th><th class="r" title=${METRICS.annualized_turnover.label}>회전율 추정</th><th class="r">종목 수</th><th class="r">상위 10</th><th class="r">옵션</th></tr></thead>
        <tbody>${rows.slice().reverse().map(r => html`<tr key=${r.period}>
          <td class="evb-q num" title=${quarter(r.period)}>${quarterShort(r.period)}</td>
          <td class="r" title=${usdExact(r.equity_value_usd)}>${bare(usd(r.equity_value_usd))}</td>
          <td class=${cx('r', breach(tFlow, r.net_flow_ratio) && 'evb-warn')}>${pct(r.net_flow_ratio, { signed: true })}</td>
          <td class=${cx('r', breach(tTurn, r.annualized_turnover) && 'evb-warn')}>${pct(r.annualized_turnover)}</td>
          <td class="r">${num(r.n_equity_positions)}</td>
          <td class="r">${pct(r.top10_weight)}</td>
          <td class="r">${isNum(r.option_rows) ? (r.option_rows > 0 ? `${num(r.option_rows)}건` : html`<span class="faint">없음</span>`) : DASH}</td>
        </tr>`)}</tbody></table></div>
      <${Quiet}>회전율은 보유내역 변화로 추정한 연환산 값입니다.${(tFlow || tTurn) ? ` 색으로 표시한 값은 가정의 기준(${[tFlow && `순매매 ${tFlow.label.replace('기준 ', '')} 이상`, tTurn && `회전율 ${tTurn.label.replace('기준 ', '')} 이하`].filter(Boolean).join(', ')})을 벗어난 분기입니다.` : ''}<//>
    <//>
    <${FirmWideNote} />`;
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
    </div>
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
    ${!compact && html`<${FirmWideNote} />`}`;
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
    facts: e => {
      const all = objs(e.data?.assumptions), q = all.filter(isQualitative).length;
      return [all.length - q > 0 && `공시 수치로 점검 ${all.length - q}개`, q > 0 && `추가 질의로 확인 ${q}개`];
    },
  },
  manager_search: {
    body: ManagerSearchBody,
    title: (e, m) => { const name = (/:\s*(.+)$/.exec(e.title || '') || [])[1] || m?.manager; return name ? `‘${name}’ 검색 결과` : '운용사 검색 결과'; },
    facts: e => [`SEC EDGAR 법인 ${objs(e.data?.edgar_entities).length}곳`, `IAPD 등록 법인 ${objs(e.data?.iapd_firms).length}곳`],
  },
  quarter_list: {
    body: QuartersBody,
    title: () => '13F 제출 이력',
    facts: e => {
      const qs = objs(e.data?.quarters), st = filingStats(qs), n = st.recent.length;
      return [n > 0 && (st.late ? `최근 ${n}개 분기 중 ${st.late}개 기한 초과` : `최근 ${n}개 분기 기한 내 제출`),
        n > 0 && (st.amended ? `정정 공시 ${st.amended}개 분기` : '정정 공시 없음'), `전체 ${num(qs.length)}개 분기`];
    },
  },
  filing: {
    body: FilingBody,
    title: e => (e.data?.period ? `${quarter(e.data.period)} 13F 보유내역` : '13F 보유내역'),
    facts: e => {
      const d = e.data || {};
      return [d.filing_date && `제출 ${d.filing_date}`, isNum(d.rows) && `보유내역 ${num(d.rows)}행`, isNum(d.total_reported_value_usd) && `보고 금액 ${usd(d.total_reported_value_usd)}`];
    },
  },
  compare: {
    body: CompareBody,
    title: (e, m) => (rangeOf(e, m) ? `${rangeOf(e, m)} 비교` : '분기 비교'),
    facts: e => {
      const d = e.data || {}, v = d.equity_value_usd || {};
      return [isNum(v.old) && isNum(v.new) && `보유액 ${bare(usd(v.old))} → ${usd(v.new)}`,
        isNum(d.net_flow_ratio) && `순매매 ${pct(d.net_flow_ratio, { signed: true })}`,
        isNum(d.annualized_turnover) && `회전율 추정 ${pct(d.annualized_turnover)}`];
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
    title: e => (objs(e.data?.rows).length ? `최근 ${objs(e.data?.rows).length}개 분기 추이` : '분기 추이'),
    facts: e => {
      const rows = objs(e.data?.rows);
      if (!rows.length) return [];
      const a = rows[0], b = rows.at(-1), flows = rows.filter(r => isNum(r.net_flow_ratio));
      return [isNum(a.equity_value_usd) && isNum(b.equity_value_usd) && `보유액 ${bare(usd(a.equity_value_usd))} → ${usd(b.equity_value_usd)}`,
        flows.length > 0 && `${flows.length}개 분기 중 ${flows.filter(r => shown(r.net_flow_ratio) < 0).length}개 순매도`,
        `${quarterShort(a.period)}~${quarterShort(b.period)}`];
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
};
const UNKNOWN_EXHIBIT = { body: OtherBody, title: e => plain(e?.title || '').trim() || '근거 자료', facts: () => [] };
const exhibitOf = e => (Object.hasOwn(EXHIBITS, typeKey(e)) ? EXHIBITS[typeKey(e)] : UNKNOWN_EXHIBIT);

/** 전시를 그리다 오류가 나면(서버가 보낸 모양이 예상과 다를 때) 화면 전체가 멈추지 않게 일반 보기로 바꾼다. */
class Safe extends Component {
  constructor(props) { super(props); this.state = { failedId: null }; }
  componentDidCatch() { this.setState({ failedId: this.props.id }); }
  render() { return this.state.failedId === this.props.id ? this.props.fallback : this.props.children; }
}

/** 근거 자료 본문(종류별 전시). compact 면 다른 화면 안에 넣는 작은 판으로 그린다. */
export function EvidenceBody({ e, m, ctx, compact }) {
  if (!e) return null;
  const Body = exhibitOf(e).body;
  const cls = Body === OtherBody ? 'other' : typeKey(e).replace(/[^a-z0-9]+/gi, '-');
  return html`<div class=${cx('evb', 'evb-type-' + cls, compact && 'is-compact')}>
    <${Safe} id=${e.id} fallback=${html`<${OtherBody} e=${e} m=${m} ctx=${ctx} compact=${compact} />`}>
      <${Body} e=${e} m=${m} ctx=${ctx} compact=${compact} />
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

function ChipRow({ ids, m, onOpen }) {
  const { limit, toggle } = useMore(ids.length, 12);
  return html`<span class="evd-chips">${ids.slice(0, limit).map(id => html`<${EvChip} key=${id} id=${id} m=${m} onOpen=${onOpen} />`)}
    ${toggle(`외 ${ids.length - 12}건`, '접기')}</span>`;
}

function Provenance({ e, m, ctx, onOpen }) {
  const [opened, setOpen] = useState(null);                 // null = 아직 누르지 않음(인용한 곳이 적으면 펼쳐 둔다)
  const derived = list(e.derived_from);
  const used = list(m?.evidenceList).filter(x => list(x.derived_from).includes(e.id)).map(x => x.id);
  const places = useMemo(() => citationIndex(m)[e.id] || [], [m, e.id]);
  const signals = places.filter(p => p.kind === 'signal'), asms = places.filter(p => p.kind === 'assumption'), qs = places.filter(p => p.kind === 'question');
  const goTab = (tab, anchor) => { ctx.closeEvidence(); ctx.setTab(tab, anchor); };
  const hasBrief = Boolean(m?.brief);
  if (!derived.length && !used.length && !hasBrief) return null;
  const open = opened ?? (signals.length + asms.length <= 3);
  const names = ps => ps.map(p => p.text).join('\n');
  return html`<dl class="evd-prov">
    ${derived.length > 0 && html`<div><dt>계산에 쓴 자료</dt><dd><${ChipRow} ids=${derived} m=${m} onOpen=${onOpen} /></dd></div>`}
    ${used.length > 0 && html`<div><dt>이 자료로 계산한 근거</dt><dd><${ChipRow} ids=${used} m=${m} onOpen=${onOpen} /></dd></div>`}
    ${hasBrief && html`<div><dt>이 근거를 인용한 곳</dt><dd>
      ${places.length ? html`<span class="evd-cites">
        ${signals.length > 0 && html`<button type="button" class="evd-cite" title=${`브리프로 이동\n${names(signals)}`} onClick=${() => goTab('brief', signals[0].anchor)}>
          <${Icon} name="flag" size=${12} />신호 ${signals.length}건</button>`}
        ${asms.length > 0 && html`<button type="button" class="evd-cite" title=${`가정 점검으로 이동\n${names(asms)}`} onClick=${() => goTab('assumptions', asms[0].anchor)}>
          <span class="evd-cite-dots">${asms.map(p => html`<span class=${cx('dot', 'tone-' + (ASSUMPTION_STATUS[p.status]?.tone || 'neutral'))} key=${p.key}></span>`)}</span>가정 판정 ${asms.length}건</button>`}
        ${qs.length > 0 && html`<button type="button" class="evd-cite" title=${`추가 질의로 이동\n${names(qs)}`} onClick=${() => goTab('questions', qs[0].anchor)}>
          <${Icon} name="help" size=${12} />추가 질의 ${qs.length}건</button>`}
        ${signals.length + asms.length > 0 && html`<button type="button" class="evd-cite-more" aria-expanded=${open} onClick=${() => setOpen(!open)}>
          ${open ? '접기' : '자세히'}<${Icon} name="chevronDown" size=${13} class=${open ? 'is-flipped' : ''} /></button>`}
      </span>
      ${open && signals.length + asms.length > 0 && html`<ul class="evd-cite-list">
        ${signals.map(p => html`<li key=${p.key}><button type="button" onClick=${() => goTab(p.tab, p.anchor)}><span class="evd-cite-kind">신호</span><span class="evd-cite-text">${p.text}</span></button></li>`)}
        ${asms.map(p => { const st = ASSUMPTION_STATUS[p.status]; return html`<li key=${p.key}><button type="button" title=${p.tip} onClick=${() => goTab(p.tab, p.anchor)}>
          <span class="evd-cite-kind">가정 판정</span><span class="evd-cite-text">${p.text}</span>${st && html`<${Chip} def=${st} dot class="evb-tag" />`}</button></li>`; })}
      </ul>`}`
      : html`<span class="faint">${used.length ? '브리프에서 직접 인용하지 않고, 다른 근거의 계산에 쓰였습니다.' : '브리프에서 직접 인용하지 않았습니다.'}</span>`}
    </dd></div>`}
  </dl>`;
}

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
              <${Provenance} e=${e} m=${m} ctx=${ctx} onOpen=${jump} />
            </div>
            <${EvidenceBody} e=${e} m=${m} ctx=${ctx} />`
          : html`<div class="evd-missing">
              <${Icon} name="search" size=${26} />
              <h2 class="evd-title" id="evd-title">이 근거 자료를 찾을 수 없습니다</h2>
              <p>문장에 ${missingId} 번호가 인용됐지만, 이 실행이 모은 근거 자료에는 없습니다.${m?.running ? ' 실행 중이라면 아직 도착하지 않았을 수 있습니다.' : ''}</p>
              <button type="button" class="btn" onClick=${() => { ctx.closeEvidence(); ctx.setTab('evidence'); }}>근거 자료 전체 보기</button>
            </div>`}
        </div>
        ${e && !generic && html`<footer class="evd-foot">
          <${DownloadButton} e=${e} m=${m} ctx=${ctx} />
          <span class="evd-foot-note">화면에 보이는 내용의 원자료입니다 · 감사·재현용</span>
        </footer>`}
      </aside>
    </div>`;
}

/* ───────────────────────── 근거 자료 탭(색인) ───────────────────────── */

const TYPE_ORDER = ['assumptions', 'manager_search', 'adviser', 'quarter_list', 'checks', 'compare', 'trend', 'position', 'filing', 'other'];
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
      aria-label=${`${e.id} ${title}${n ? `, 브리프 인용 ${n}곳` : ''}. 눌러서 자세히 보기`}>
      <span class="ref ref-ev evi-id">${e.id}</span>
      <span class="evi-title"><span class="evi-title-text">${title}</span>${focus && html`<span class="evi-flag">판정 기준 분기</span>`}</span>
      <span class="evi-facts num">${facts.map((f, i) => html`<span class="evi-fact" key=${i}>${f}</span>`)}</span>
      <span class="evi-cited">${n > 0 && html`<span class="evi-cited-on num" title=${`브리프의 신호·가정 판정·추가 질의 ${n}곳에서 인용`}><span class="dot"></span>인용 ${n}</span>`}</span>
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
    return order.map(type => ({ type, def: EVIDENCE_TYPES[type] || { label: '근거 자료', source: '' }, items: sortGroup(type, all.filter(e => typeOf(e) === type), m) }))
      .filter(g => g.items.length);
  }, [m]);

  if (!all.length) {
    return html`<${Empty} icon="layers" title=${m?.running ? '아직 모은 근거가 없습니다' : '이 실행에는 근거 자료가 없습니다'}>
      ${m?.running ? '에이전트가 공시를 조사하기 시작하면 여기에 차례로 쌓입니다.' : '실행이 근거를 모으기 전에 끝났습니다.'}<//>`;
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
        <p class="evi-intro">에이전트가 조사하며 모은 근거 <b class="num">${all.length}건</b>입니다. 브리프와 판정에 붙은 근거 번호(E1, E2…)를 누르면 해당 자료가 열립니다.${m?.running ? ' 조사가 진행되는 동안 계속 늘어납니다.' : ''}</p>
        ${citedCount > 0 && html`<button type="button" class=${cx('evi-toggle', citedOnly && 'is-on')} role="switch" aria-checked=${citedOnly} onClick=${() => setCitedOnly(v => !v)}>
          <span class="evi-toggle-knob" aria-hidden="true"></span>브리프에 인용된 ${citedCount}건만</button>`}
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
