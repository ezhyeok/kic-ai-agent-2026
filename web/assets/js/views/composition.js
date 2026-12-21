// 펀드 모드 요약 보고서의 '구성 변화와 기여 종목' 구획: 두 N-PORT 공시 사이 새로 편입·편출된 종목, 계속 보유한 종목의 비중 변화,
// 그 기간 수익률에 가장 크게 더하고 뺀 종목. 수치는 서버 코드가 만든 구성 변화 근거(type 'composition', diligent/composition.py)에서
// 읽고, 맨 위 요약 문장은 서버가 같은 숫자로 만들어 근거 대조(grounding)를 통과한 것만 싣는다(result.composition.segments[].lines).
// 항목마다 그 값이 나온 공시의 근거 번호를 단다: 편입 = 이번 공시, 편출 = 직전 공시, 비중 변화·기여도 = 두 공시.
import { html, cx, useState } from '../lib.js';
import { Icon, Segmented } from '../ui.js';
import { pct, pp, num, isNum, issuerFull, periodLabel, periodRange, periodEnd } from '../format.js';

const list = v => (Array.isArray(v) ? v : []);
const LIST_SHOWN = 6;      // 편입·편출 표에 처음 보이는 종목 수(나머지는 '더 보기')

/** 화면에 그릴 구획(서버가 구성 변화 근거를 만든 실행만). 없으면 null */
export function compositionSection(m) {
  const c = m?.composition;
  return c && typeof c === 'object' && (list(c.segments).length || c.unavailable) ? c : null;
}

// 비중·기여도는 소수 둘째 자리(종목 하나의 비중이 0.1% 아래인 경우가 흔하다)
const w2 = v => pct(v, { digits: 2 });
const pp2 = v => (isNum(v) && Math.abs(v) < 0.00005 ? '0.00%p' : pp(v, 2));
const signed1 = v => (isNum(v) && Math.abs(v) < 0.0005 ? '0.0%' : pct(v, { signed: true }));
/** 문장 속 날짜가 좁은 화면에서 하이픈에서 끊기지 않게(보이는 글자만 바꾼다: U+2011 줄바꿈 없는 하이픈) */
const keepDates = t => String(t || '').replace(/(\d{4})-(\d{2})-(\d{2})/g, '$1\u2011$2\u2011$3');
/** '2026-04' 들 → '2026년 4월~6월' */
function monthSpan(months) {
  const ms = list(months).filter(m => /^\d{4}-\d{2}/.test(m));
  if (!ms.length) return '';
  const [a, b] = [ms[0], ms.at(-1)];
  const head = `${a.slice(0, 4)}년 ${Number(a.slice(5, 7))}월`;
  if (a === b) return head;
  return a.slice(0, 4) === b.slice(0, 4) ? `${head}~${Number(b.slice(5, 7))}월` : `${head}~${b.slice(0, 4)}년 ${Number(b.slice(5, 7))}월`;
}

const EvChips = ({ ids, ctx, m }) => html`<span class="cp-ev">${list(ids).map(id => html`<button type="button" key=${id} class="ref ref-ev"
  title=${`${m?.evidence?.[id]?.title || '근거 자료'} 열기`} onClick=${e => { e.stopPropagation(); ctx.openEvidence(id); }}>${id}</button>`)}</span>`;

const Name = ({ x }) => html`<span class="cp-name" title=${issuerFull(x.issuer || x.name)}>
  <span class="cp-name-text">${x.name || issuerFull(x.issuer)}</span>${x.ticker && html`<span class="cp-ticker">${x.ticker}</span>`}</span>`;

/** 비중 막대(목록 안 최댓값 기준) */
const WeightBar = ({ value, max, tone }) => (!isNum(value) || !max ? null : html`<span class="cp-bar" aria-hidden="true">
  <span class=${cx('cp-bar-fill', tone && 'is-' + tone)} style=${`width:${Math.max(3, Math.min(100, value / max * 100)).toFixed(1)}%`}></span></span>`);

/** 0 기준 좌우 막대(기여도, 비중 변화) */
const DivBar = ({ value, max }) => (!isNum(value) || !max ? null : html`<span class="cp-dbar" aria-hidden="true">
  <span class=${cx('cp-dbar-fill', value < 0 ? 'is-neg' : 'is-pos')} style=${`width:${Math.min(50, Math.abs(value) / max * 50).toFixed(1)}%`}></span></span>`);

function Block({ title, sub, count, children, empty }) {
  return html`<div class="cp-block">
    <div class="cp-block-hd"><span class="cp-block-title">${title}</span>${isNum(count) && html`<span class="cp-block-n num">${num(count)}</span>`}</div>
    ${sub && html`<p class="cp-block-sub">${sub}</p>`}
    ${empty ? html`<p class="cp-quiet">${empty}</p>` : children}
  </div>`;
}

/** 새로 편입·편출된 종목 표(비중 순). all 이 더 길면 '더 보기' */
function ListTable({ rows, all, field, tone, ctx, m }) {
  const [open, setOpen] = useState(false);
  const full = list(all).length > list(rows).length ? list(all) : list(rows);
  const shown = open ? full : full.slice(0, LIST_SHOWN);
  const max = Math.max(0, ...full.map(x => x[field] || 0));
  return html`<div>
    <ul class="cp-rows">${shown.map((x, i) => html`<li class="cp-row" key=${(x.issuer || '') + i}>
      <${Name} x=${x} />
      <span class="cp-val num">${w2(x[field])}</span>
      <${WeightBar} value=${x[field]} max=${max} tone=${tone} />
      <${EvChips} ids=${x.evidence_ids} ctx=${ctx} m=${m} />
    </li>`)}</ul>
    ${full.length > LIST_SHOWN && html`<button type="button" class="cp-more" aria-expanded=${open} onClick=${() => setOpen(!open)}>
      ${open ? '접기' : `${num(full.length - LIST_SHOWN)}개 더 보기`}<${Icon} name="chevronDown" size=${13} class=${open ? 'is-flipped' : ''} /></button>`}
  </div>`;
}

/** 계속 보유한 종목의 비중 변화(늘어난 / 줄어든) */
function MoveTable({ rows, max, ctx, m }) {
  return html`<ul class="cp-rows">${list(rows).map((x, i) => html`<li class="cp-row cp-row-move" key=${(x.issuer || '') + i}>
    <span class="cp-move-main"><${Name} x=${x} /><span class="cp-move-sub num">${w2(x.weight_old)} → ${w2(x.weight_new)}${x.cause ? ` · ${x.cause}` : ''}</span></span>
    <span class=${cx('cp-val num', x.weight_change_pp < 0 ? 'is-neg' : 'is-pos')}>${pp2(x.weight_change_pp)}</span>
    <${DivBar} value=${x.weight_change_pp} max=${max} />
    <${EvChips} ids=${x.evidence_ids} ctx=${ctx} m=${m} />
  </li>`)}</ul>`;
}

/** 수익률에 더한 / 뺀 종목(기여도) */
function ContribTable({ rows, max, ctx, m }) {
  return html`<ul class="cp-rows">${list(rows).map((x, i) => html`<li class="cp-row cp-row-move" key=${(x.issuer || '') + i}>
    <span class="cp-move-main"><${Name} x=${x} /><span class="cp-move-sub num">종목 수익률 ${signed1(x.return_pct)} · 직전 비중 ${w2(x.weight_old)}</span></span>
    <span class=${cx('cp-val num', x.contribution_pp < 0 ? 'is-neg' : 'is-pos')}>${pp2(x.contribution_pp)}</span>
    <${DivBar} value=${x.contribution_pp} max=${max} />
    <${EvChips} ids=${x.evidence_ids} ctx=${ctx} m=${m} />
  </li>`)}</ul>`;
}

const Kpi = ({ label, value, sub }) => html`<div class="cp-kpi">
  <div class="cp-kpi-label">${label}</div><div class="cp-kpi-value num">${value}</div>${sub && html`<div class="cp-kpi-sub">${sub}</div>`}</div>`;

/** 한 구간(두 공시)의 본문. 다른 화면(근거 서랍)에서도 쓴다: lines·lagLine 을 주지 않으면 요약 문장 없이 표만 */
export function CompositionBody({ d, disp = {}, seg = null, ctx, m, compact = false }) {
  if (!d) return null;
  const c = d.contributors || null;
  const months = monthSpan(d.months);
  const periodWord = list(d.months).length <= 3 ? '이번 분기' : '점검 구간';
  const moveMax = Math.max(0, ...[...list(d.weight_increases), ...list(d.weight_decreases)].map(x => Math.abs(x.weight_change_pp || 0)));
  const cMax = Math.max(0, ...[...list(c?.top), ...list(c?.bottom)].map(x => Math.abs(x.contribution_pp || 0)));
  const dis = d.disclosure || null;
  const lines = list(seg?.lines);
  const g = seg?.grounding;
  return html`
    ${!compact && html`<div class="cp-kpis">
      <${Kpi} label="새로 편입" value=${`${num(d.added_count)}개`} sub=${d.added_count ? `이번 비중 합계 ${w2(d.added_weight_total)}` : '없음'} />
      <${Kpi} label="편출" value=${`${num(d.removed_count)}개`} sub=${d.removed_count ? `직전 비중 합계 ${w2(d.removed_weight_total)}` : '없음'} />
      <${Kpi} label="보유 종목 수" value=${`${num(d.n_issuers_old)} → ${num(d.n_issuers_new)}개`} sub="같은 회사의 주식 종류는 하나로 셈" />
      <${Kpi} label="다음 공개" value=${dis?.next_deadline ? `${dis.next_deadline}까지` : '—'}
        sub=${dis?.next_period ? `${periodEnd(dis.next_period)} 보유 종목(제출 기한)` : ''} />
    </div>`}

    ${lines.length > 0 && html`<div class="cp-read">
      <div class="cp-read-hd"><span class="cp-read-title">한눈에 보기</span>
        ${g && isNum(g.numbers_checked) && g.numbers_checked > 0 && html`<span class=${cx('cp-check', g.pass ? 'tone-good' : 'tone-warn')}
          title="문장 속 숫자를 근거 자료의 값과 코드로 대조했습니다"><${Icon} name="check" size=${12} />숫자 ${num(g.numbers_checked)}개 근거와 일치</span>`}</div>
      <ul class="cp-lines">${lines.map(l => html`<li key=${l.key}>${keepDates(l.text)}</li>`)}</ul>
    </div>`}

    <div class="cp-grid">
      <${Block} title="새로 편입된 종목" count=${d.added_count} sub=${`${periodLabel(d.period_new)} 공시에 처음 담긴 종목 · 이번 비중`}
        empty=${!list(d.added).length && '두 공시 사이 새로 담긴 종목이 없습니다.'}>
        <${ListTable} rows=${d.added} all=${disp.added_all} field="weight_new" tone="add" ctx=${ctx} m=${m} />
      <//>
      <${Block} title="편출된 종목" count=${d.removed_count} sub=${`${periodLabel(d.period_old)} 공시에 있었고 이번에 빠진 종목 · 직전 비중`}
        empty=${!list(d.removed).length && '두 공시 사이 빠진 종목이 없습니다.'}>
        <${ListTable} rows=${d.removed} all=${disp.removed_all} field="weight_old" tone="drop" ctx=${ctx} m=${m} />
      <//>
    </div>

    ${(list(d.weight_increases).length > 0 || list(d.weight_decreases).length > 0) && html`<div class="cp-grid">
      <${Block} title="비중이 가장 크게 늘어난 종목" sub="두 공시 모두 담은 종목 · 직전 → 이번 비중"
        empty=${!list(d.weight_increases).length && '비중이 늘어난 종목이 없습니다.'}>
        <${MoveTable} rows=${d.weight_increases} max=${moveMax} ctx=${ctx} m=${m} /><//>
      <${Block} title="비중이 가장 크게 줄어든 종목" sub="두 공시 모두 담은 종목 · 직전 → 이번 비중"
        empty=${!list(d.weight_decreases).length && '비중이 줄어든 종목이 없습니다.'}>
        <${MoveTable} rows=${d.weight_decreases} max=${moveMax} ctx=${ctx} m=${m} /><//>
    </div>`}

    ${c && html`<div class="cp-grid">
      <${Block} title=${`${periodWord} 수익률에 가장 크게 더한 종목`} sub=${months ? `${months} · 기여도 = 직전 비중 × 종목 수익률` : ''}
        empty=${!list(c.top).length && '수익률에 더한 종목이 없습니다.'}>
        <${ContribTable} rows=${c.top} max=${cMax} ctx=${ctx} m=${m} /><//>
      <${Block} title=${`${periodWord} 수익률에서 가장 크게 뺀 종목`} sub=${months ? `${months} · 보유 종목으로 추정, 보수 차감 전` : ''}
        empty=${!list(c.bottom).length && '수익률에서 뺀 종목이 없습니다.'}>
        <${ContribTable} rows=${c.bottom} max=${cMax} ctx=${ctx} m=${m} /><//>
    </div>`}

    ${list(d.code_changes).length > 0 && html`<p class="cp-note"><${Icon} name="info" size=${13} />
      종목코드나 법인 형태가 바뀐 것으로 보여 편입·편출로 세지 않은 종목: ${list(d.code_changes).map(x => x.name || issuerFull(x.issuer)).join(', ')}</p>`}
  `;
}

export function FundComposition({ m, ctx }) {
  const sec = compositionSection(m);
  const segs = list(sec?.segments).filter(s => s?.evidence_id && m.evidence?.[s.evidence_id]);
  const [key, setKey] = useState(null);
  if (!sec) return null;
  const seg = segs.find(s => s.key === key) || segs[0] || null;
  const ev = seg ? m.evidence[seg.evidence_id] : null;
  const d = ev?.data || null;
  const dis = d?.disclosure || null;
  return html`
    <section class="cp card" aria-label="구성 변화와 기여 종목" id="composition">
      <header class="cp-hd">
        <span class="cp-title"><${Icon} name="layers" size=${16} />구성 변화와 기여 종목</span>
        ${d && html`<span class="cp-basis">N-PORT 공시 ${periodRange(d.period_old, d.period_new)} · 회사 기준(주식 종류 합산)</span>`}
        <span class="cp-hd-right">
          ${segs.length > 1 && html`<${Segmented} label="비교할 두 공시" size="sm" value=${seg?.key}
            options=${segs.map(s => ({ key: s.key, label: s.label }))} onChange=${setKey} />`}
          ${ev && html`<button type="button" class="ref ref-ev" title="구성 변화 근거 열기" onClick=${() => ctx.openEvidence(ev.id)}>${ev.id}</button>`}
        </span>
      </header>
      ${d ? html`<${CompositionBody} d=${d} disp=${ev.display || {}} seg=${seg} ctx=${ctx} m=${m} />`
        : html`<p class="cp-quiet cp-pad">${sec.unavailable || '두 공시를 견줄 자료가 없습니다.'}</p>`}
      ${d && seg?.lag_line && html`<p class="cp-lag"><${Icon} name="clock" size=${14} /><span>${keepDates(seg.lag_line)}
        ${dis && isNum(dis.filings_counted) && html`<span class="cp-lag-sub num"> 최근 ${num(dis.filings_counted)}개 공시는 분기말 ${num(dis.lag_days_min)}~${num(dis.lag_days_max)}일 뒤 공개.</span>`}</span></p>`}
      ${d && html`<details class="cp-caveats">
        <summary><${Icon} name="info" size=${14} />계산 방법과 한계</summary>
        <ul>
          <li>${d.basis}.</li>
          ${list(d.notes).map((t, i) => html`<li key=${i}>${t}</li>`)}
          ${isNum(d.securities_new) && html`<li>종목코드 기준으로는 새로 나타난 종목코드 ${num(d.securities_new)}개, 사라진 종목코드 ${num(d.securities_exited)}개입니다.</li>`}
          ${d.contributors?.note && html`<li>${d.contributors.note}.</li>`}
        </ul>
      </details>`}
    </section>`;
}
