// 펀드 모드 요약 보고서의 '성과와 요인' 구획.
// 수치는 서버 코드가 만든 성과 근거(type 'fund_performance', diligent/fund_performance.py)에서 읽고, 해석 문장은 요약 보고서의 성과 해석
// (brief.performance: summary·drivers·promise_link)에서 읽는다. 근거는 성과 해석이 인용한 것, 없으면 마지막 성과 근거다.
// 그래프 색: 펀드 = 범주 1번(파랑), 벤치마크 = 범주 2번(주황). dataviz 검증기로 대비·색각 이상 구분을 확인한 쌍이다(performance.css).
import { html, cx, useState } from '../lib.js';
import { Icon, EvidenceRefs } from '../ui.js';
import { inline, plain } from '../rich.js';
import { useWidth } from '../charts.js';
import { pct, pp as ppRaw, num, isNum, issuerName, issuerFull, periodLabel } from '../format.js';
import { compositionSection } from './composition.js';

const list = v => (Array.isArray(v) ? v : []);
/** 'iShares Core S&P 500 ETF(IVV)' → 'IVV' (괄호 속 티커가 없으면 이름 그대로) */
const shortLabel = label => (/\(([A-Z][A-Z.]{0,6})\)\s*$/.exec(label || '') || [])[1] || label || '벤치마크';
/** 'S&P 500 Index' → 'S&P 500 지수' */
const indexName = s => String(s || '').replace(/\s*Index$/i, ' 지수').trim();
/** 크기만(부호 없이) 소수 둘째 자리 %p */
const ppAbs2 = v => (isNum(v) ? `${Math.abs(v * 100).toFixed(2)}%p` : '—');

/** 요약 보고서가 인용한 성과 근거(없으면 마지막 성과 근거). 없으면 null */
export function performanceEvidence(m) {
  const cited = list(m?.brief?.performance?.evidence_ids).map(id => m.evidence?.[id]).find(e => e?.type === 'fund_performance');
  return cited || list(m?.evidenceList).filter(e => e?.type === 'fund_performance').at(-1) || null;
}

/** '2025-07' → '2025년 7월', 짧게는 '25.7' */
const monthText = m => (/^\d{4}-\d{2}/.test(m || '') ? `${m.slice(0, 4)}년 ${Number(m.slice(5, 7))}월` : '—');
const monthShort = m => (/^\d{4}-\d{2}/.test(m || '') ? `${m.slice(2, 4)}.${Number(m.slice(5, 7))}` : '');
const rangeText = (a, b) => (a && b ? (a === b ? monthText(a) : `${monthText(a)}~${monthText(b)}`) : '—');
// 소수 첫째 자리에서 0이 되는 값은 부호 없이 적는다('−0.0%p' 대신 '0.0%p')
const signedPct = v => (isNum(v) && Math.abs(v) < 0.0005 ? '0.0%' : pct(v, { signed: true }));
const pp = v => (isNum(v) && Math.abs(v) < 0.0005 ? '0.0%p' : ppRaw(v));
const pp2 = v => (isNum(v) && Math.abs(v) < 0.00005 ? '0.00%p' : ppRaw(v, 2));   // 같은 지수를 따르는 두 ETF 의 작은 차이

/* ── 누적 수익률 그래프(펀드 vs 벤치마크) ─────────────────────────────────────────── */
function GrowthChart({ rows, fundLabel, benchLabel }) {
  const [ref, W] = useWidth();
  const [hover, setHover] = useState(null);
  const data = list(rows).filter(r => isNum(r?.fund_index));
  if (data.length < 2) return html`<div class="chart-empty">그래프로 그릴 달이 부족합니다</div>`;
  const H = 210, padL = 44, padR = 12, padT = 12, padB = 26;
  let svg = null, tip = null;
  if (W > 0) {
    const vals = data.flatMap(r => [r.fund_index, r.benchmark_index]).filter(isNum).map(v => v - 1);
    let lo = Math.min(0, ...vals), hi = Math.max(0, ...vals);
    const span = (hi - lo) || 0.1;
    lo -= span * 0.08; hi += span * 0.08;
    const plotW = Math.max(40, W - padL - padR), plotH = H - padT - padB;
    const x = i => padL + (data.length === 1 ? plotW / 2 : (i / (data.length - 1)) * plotW);
    const y = v => padT + (1 - (v - lo) / (hi - lo)) * plotH;
    const path = key => {
      let d = '', open = false;
      data.forEach((r, i) => {
        if (!isNum(r[key])) { open = false; return; }
        d += `${open ? 'L' : 'M'}${x(i).toFixed(1)} ${y(r[key] - 1).toFixed(1)}`;
        open = true;
      });
      return d;
    };
    // 축 눈금: 0%와 위·아래 끝 근처 두어 개(격자는 옅게)
    const step = [0.02, 0.05, 0.1, 0.2, 0.25, 0.5, 1].find(s => (hi - lo) / s <= 5) || 1;
    const ticks = [];
    for (let t = Math.ceil(lo / step) * step; t <= hi + 1e-9; t += step) ticks.push(Math.round(t * 1e6) / 1e6);
    const every = Math.max(1, Math.ceil(data.length / Math.max(2, Math.floor(plotW / 54))));
    const lastF = data.length - 1;
    const lastB = data.map((r, i) => (isNum(r.benchmark_index) ? i : -1)).filter(i => i >= 0).at(-1);
    const onMove = e => {
      const box = e.currentTarget.getBoundingClientRect();
      const rel = (e.clientX - box.left) / box.width * W;
      const i = Math.round(((rel - padL) / plotW) * (data.length - 1));
      setHover(Math.max(0, Math.min(data.length - 1, i)));
    };
    svg = html`<svg class="pf-chart-svg" width=${W} height=${H} viewBox=${`0 0 ${W} ${H}`} role="img"
        aria-label=${`누적 수익률: ${fundLabel} ${signedPct(data[lastF].fund_index - 1)}${isNum(lastB) ? `, ${benchLabel} ${signedPct(data[lastB].benchmark_index - 1)}` : ''}`}
        onPointerMove=${onMove} onPointerLeave=${() => setHover(null)}>
      ${ticks.map(t => html`<g key=${t}>
        <line x1=${padL} x2=${padL + plotW} y1=${y(t)} y2=${y(t)} class=${cx('pf-grid', t === 0 && 'is-zero')} />
        <text x=${padL - 6} y=${y(t) + 3.5} text-anchor="end" class="pf-axis">${t === 0 ? '0%' : signedPct(t).replace('.0%', '%')}</text></g>`)}
      ${data.map((r, i) => (lastF - i) % every === 0 && html`<text key=${'x' + i} x=${x(i)} y=${H - 7} text-anchor="middle" class="pf-axis">${monthShort(r.month)}</text>`)}
      <path d=${path('benchmark_index')} class="pf-line is-bench" />
      <path d=${path('fund_index')} class="pf-line is-fund" />
      ${isNum(lastB) && html`<circle cx=${x(lastB)} cy=${y(data[lastB].benchmark_index - 1)} r="4" class="pf-dot is-bench" />`}
      <circle cx=${x(lastF)} cy=${y(data[lastF].fund_index - 1)} r="4" class="pf-dot is-fund" />
      ${hover != null && html`<line x1=${x(hover)} x2=${x(hover)} y1=${padT} y2=${padT + plotH} class="pf-cross" />`}
    </svg>`;
    if (hover != null) {
      const r = data[hover];
      const left = Math.min(Math.max(x(hover) + 10, 0), Math.max(0, W - 196));
      tip = html`<div class="pf-tip" style=${`left:${left}px`} role="status">
        <div class="pf-tip-month">${monthText(r.month)} 말 누적</div>
        <div class="pf-tip-row"><i class="pf-key is-fund"></i><b class="num">${signedPct(r.fund_index - 1)}</b><span>${fundLabel}</span></div>
        <div class="pf-tip-row"><i class="pf-key is-bench"></i><b class="num">${isNum(r.benchmark_index) ? signedPct(r.benchmark_index - 1) : '공개 전'}</b><span>${benchLabel}</span></div>
        <div class="pf-tip-sub num">그달 수익률 ${signedPct(r.fund_return)} · ${isNum(r.benchmark_return) ? signedPct(r.benchmark_return) : '벤치마크 공개 전'}</div>
      </div>`;
    }
  }
  return html`<div class="pf-chart" ref=${ref} style=${`height:${H}px`}>${svg}${tip}</div>`;
}

/** 그래프 아래 표로 보기(그래프 없이도 값을 읽을 수 있게) */
function ChartTable({ rows, fundLabel, benchLabel }) {
  const data = list(rows).filter(r => isNum(r?.fund_index));
  if (!data.length) return null;
  return html`<details class="pf-table-toggle">
    <summary>표로 보기</summary>
    <div class="pf-scroll"><table class="pf-table">
      <thead><tr><th>달</th><th class="r">${fundLabel} 그달</th><th class="r">${benchLabel} 그달</th><th class="r">펀드 누적</th><th class="r">벤치마크 누적</th></tr></thead>
      <tbody>${data.map(r => html`<tr key=${r.month}><td>${monthText(r.month)}</td><td class="r num">${signedPct(r.fund_return)}</td>
        <td class="r num">${isNum(r.benchmark_return) ? signedPct(r.benchmark_return) : '공개 전'}</td>
        <td class="r num">${signedPct(r.fund_index - 1)}</td><td class="r num">${isNum(r.benchmark_index) ? signedPct(r.benchmark_index - 1) : '—'}</td></tr>`)}</tbody>
    </table></div>
  </details>`;
}

/* ── 숫자 칸 ─────────────────────────────────────────────────────────────────────── */
const Kpi = ({ label, value, sub, tone }) => html`<div class=${cx('pf-kpi', tone && 'tone-' + tone)}>
  <div class="pf-kpi-label">${label}</div><div class="pf-kpi-value num">${value}</div>${sub && html`<div class="pf-kpi-sub">${sub}</div>`}</div>`;

/** 기여도 막대(0 기준 좌우, 최대 절댓값 기준) */
const ContribBar = ({ value, max }) => (!isNum(value) || !max ? null : html`<span class="pf-cbar">
  <span class=${cx('pf-cbar-fill', value < 0 ? 'is-neg' : 'is-pos')} style=${`width:${Math.min(50, Math.abs(value) / max * 50).toFixed(1)}%`}></span></span>`);

function Movers({ title, rows, max, names = {} }) {
  return html`<div class="pf-movers">
    <div class="pf-sub-title">${title}</div>
    ${rows.length ? html`<div class="pf-scroll"><table class="pf-table">
      <thead><tr><th>종목</th><th class="pf-col-sector">업종</th><th class="r">직전 비중</th><th class="r">수익률</th><th class="r">기여도</th></tr></thead>
      <tbody>${rows.map(x => html`<tr key=${x.issuer}>
        <td title=${issuerFull(names[x.issuer] || x.issuer)}><span class="pf-issuer">${issuerName(names[x.issuer] || x.issuer)}</span>${x.ticker && html`<span class="pf-ticker">${x.ticker}</span>`}</td>
        <td class="pf-col-sector">${x.sector || '—'}</td><td class="r num">${pct(x.weight_old)}</td>
        <td class="r num">${signedPct(x.return_pct)}</td>
        <td class="r num pf-contrib"><span>${pp(x.contribution_pp)}</span><${ContribBar} value=${x.contribution_pp} max=${max} /></td></tr>`)}</tbody>
    </table></div>` : html`<p class="pf-quiet">해당 종목 없음</p>`}
  </div>`;
}

function Sectors({ sectors, attribution }) {
  const rows = list(sectors).filter(s => s && (s.weight_old || s.weight_new));
  if (!rows.length) return null;
  const attr = attribution?.available ? Object.fromEntries(list(attribution.by_sector).map(r => [r.sector, r])) : null;
  return html`<div class="pf-sectors">
    <div class="pf-sub-title">업종별 비중과 기여도${attr ? ' · 벤치마크 대비 배분·선택 효과' : ''}</div>
    <div class="pf-scroll"><table class="pf-table">
      <thead><tr><th>업종</th><th class="r">직전 비중</th><th class="r">이번 비중</th><th class="r">수익률</th><th class="r">기여도</th>
        ${attr && html`<th class="r">벤치마크 비중</th><th class="r">배분 효과</th><th class="r">선택 효과</th>`}</tr></thead>
      <tbody>${rows.map(s => {
        const a = attr?.[s.sector];
        return html`<tr key=${s.sector}><td>${s.sector}</td><td class="r num">${pct(s.weight_old)}</td><td class="r num">${pct(s.weight_new)}</td>
          <td class="r num">${isNum(s.return_pct) ? signedPct(s.return_pct) : '—'}</td><td class="r num">${isNum(s.contribution_pp) ? pp(s.contribution_pp) : '—'}</td>
          ${attr && html`<td class="r num">${a ? pct(a.benchmark_weight) : '—'}</td><td class="r num">${a ? pp(a.allocation_pp) : '—'}</td>
            <td class="r num">${a ? pp(a.selection_pp) : '—'}</td>`}</tr>`;
      })}</tbody>
    </table></div>
  </div>`;
}

/** 코드가 만든 요인 문장(숫자는 근거의 값 그대로) */
function factorLines(d) {
  const out = [];
  const c = d.concentration, a = d.attribution, r = d.reported_vs_estimate;
  if (c && isNum(c.top_contribution_pp)) {
    out.push(`직전 공시 분기 비중 상위 ${c.top_n}개 종목(비중 ${pct(c.top_weight_old)})의 기여도는 ${pp(c.top_contribution_pp)}, 나머지 종목은 ${pp(c.rest_contribution_pp)}입니다.`);
  }
  if (a?.available) out.push(`벤치마크와 견주면 업종 배분 효과 ${pp(a.allocation_pp)}, 종목 선택 효과 ${pp(a.selection_pp)}입니다(둘 다 보유 종목 추정끼리의 차이).`);
  else if (a?.reason) out.push(`업종 배분·종목 선택 효과는 계산하지 않았습니다: ${a.reason}.`);
  if (r && isNum(r.estimated_return_pct) && isNum(r.reported_return_pct)) {
    out.push(`보유 종목으로 추정한 점검 구간 수익률은 ${signedPct(r.estimated_return_pct)}(보수 차감 전), 공시 수익률은 ${signedPct(r.reported_return_pct)}(보수 차감 후)입니다.`);
  }
  return out;
}

export function FundPerformance({ m, ctx }) {
  const ev = performanceEvidence(m);
  if (!ev?.data) return null;
  const d = ev.data, disp = ev.display || {};
  const perf = m.brief?.performance || null;
  const richCtx = { onEvidence: ctx.openEvidence, assumptionById: m.assumptionById };
  const fundLabel = d.fund?.ticker || d.fund?.name || '펀드';
  const benchLabel = d.benchmark?.label || '벤치마크';
  // 벤치마크가 이 펀드와 같은 지수를 따르는 ETF(예: VOO 와 IVV): 차이는 이기고 진 것이 아니라 추적 차이로 보여 준다
  const same = Boolean(d.benchmark?.same_index);
  const benchShort = shortLabel(benchLabel), idx = indexName(d.benchmark?.index) || '같은 지수';
  const t12 = d.returns?.trailing_12m, win = d.returns?.window, wc = win?.common;
  const ret = d.returns || {};
  const trk = ret.tracking || null;
  const hist = d.history || null;
  const drivers = d.drivers || {};
  const movers = [...list(drivers.top_contributors), ...list(drivers.top_detractors)];
  const max = Math.max(0, ...movers.map(x => Math.abs(x.contribution_pp || 0)));
  const texts = [['성과 요약', perf?.summary], ['성과 요인', perf?.drivers], ['약속과의 연결', perf?.promise_link]].filter(([, t]) => t);
  // 기여·부진 종목은 아래 '구성 변화와 기여 종목'이 같은 숫자를 더 자세히 보여 준다(그 구획이 없는 예전 실행만 여기서 표로)
  const moversBelow = list(compositionSection(m)?.segments).some(s => m.evidence?.[s.evidence_id]?.data?.contributors);
  // 숫자 칸의 기간: 최근 1년. 공시 이력이 짧아 1년이 없으면(예: 새 시리즈로 바뀐 QQQ) 점검 구간 값을 그 이름으로 보여 준다
  const useWin = !t12 && isNum(win?.fund_return_pct);
  const k = t12 || (useWin ? win : null);
  const kLabel = t12 ? '최근 1년' : '점검 구간';
  const why = hist?.short ? (useWin ? `공개 공시 ${num(hist.nport_filings)}건뿐이라 1년 비교 없음`
    : `공개 공시 ${num(hist.nport_filings)}건(${periodLabel(hist.first_period)}부터)뿐이라 1년 비교 없음`) : '비교할 12개월이 없음';
  const excessTone = !same && isNum(k?.excess_return_pct) ? (k.excess_return_pct >= 0 ? 'good' : 'bad') : null;
  return html`
    <section class="pf card" aria-label="성과와 요인" id="performance">
      <header class="pf-hd">
        <span class="pf-title"><${Icon} name="chart" size=${16} />성과와 요인</span>
        <span class="pf-basis">${fundLabel} · ${same ? `같은 ${idx}를 따르는 ${benchShort}와 비교` : `${benchLabel}와 비교`} · 보수 차감 후 총수익률</span>
        <button type="button" class="ref ref-ev pf-ev" title="성과 근거 열기" onClick=${() => ctx.openEvidence(ev.id)}>${ev.id}</button>
      </header>

      <div class="pf-kpis">
        <${Kpi} label=${`${kLabel} ${fundLabel}`} value=${k ? signedPct(k.fund_return_pct) : '—'}
          sub=${k ? (useWin ? `${rangeText(k.start_month, k.end_month)} · ${why}` : rangeText(k.start_month, k.end_month)) : why} />
        <${Kpi} label=${same ? `같은 기간 ${benchShort}` : '같은 기간 벤치마크'} value=${isNum(k?.benchmark_return_pct) ? signedPct(k.benchmark_return_pct) : '—'} sub=${benchLabel} />
        ${same
          ? html`<${Kpi} label="두 ETF의 차이(추적 차이)" value=${isNum(k?.excess_return_pct) ? pp2(k.excess_return_pct) : '—'} sub=${`같은 ${idx} · 보수·운용 방식 차이`} />`
          : html`<${Kpi} label="벤치마크 대비 차이" value=${isNum(k?.excess_return_pct) ? pp(k.excess_return_pct) : '—'} sub="시장 비교 · 투자설명서의 약속이 아님" tone=${excessTone} />`}
        ${same
          ? html`<${Kpi} label="달별 차이가 가장 컸던 달" value=${trk ? ppAbs2(trk.max_abs_monthly_difference_pct) : '—'}
              sub=${trk ? `${monthText(trk.max_month)} · ${num(trk.months_compared)}개월 평균 ${ppAbs2(trk.mean_abs_monthly_difference_pct)}` : ''} />`
          : html`<${Kpi} label="벤치마크보다 높았던 기간" value=${isNum(k?.months_compared) ? `${num(k.months_compared)}개월 중 ${num(k.months_beat || 0)}개월` : '—'}
              sub=${ret.quarters_compared ? `공시 분기 ${num(ret.quarters_compared)}개 중 ${num(ret.quarters_beat || 0)}개` : ''} />`}
      </div>

      <div class="pf-chart-wrap">
        <div class="pf-legend">
          <span class="pf-legend-item"><i class="pf-key is-fund"></i>${fundLabel}</span>
          <span class="pf-legend-item"><i class="pf-key is-bench"></i>${benchLabel}</span>
          <span class="pf-legend-note">${same ? '같은 지수를 따라 두 선이 거의 겹칩니다 · ' : ''}최근 ${list(disp.chart).length}개월 누적 수익률(시작 전 = 0%)</span>
        </div>
        <${GrowthChart} rows=${disp.chart} fundLabel=${fundLabel} benchLabel=${benchLabel} />
        <${ChartTable} rows=${disp.chart} fundLabel=${fundLabel} benchLabel=${benchLabel} />
      </div>

      ${(win || d.benchmark?.selection) && html`<div class="pf-window">
        ${win && html`<p class="num">점검 구간 ${rangeText(win.start_month, win.end_month)}: ${fundLabel} ${signedPct(win.fund_return_pct)}${isNum(win.benchmark_return_pct)
          ? (same ? `, ${benchShort} ${signedPct(win.benchmark_return_pct)}(차이 ${pp2(win.excess_return_pct)}, 같은 지수를 따르는 두 ETF의 추적 차이)`
            : `, 벤치마크 ${signedPct(win.benchmark_return_pct)}(차이 ${pp(win.excess_return_pct)})`)
          : wc ? `. 벤치마크 수익률이 공개된 ${rangeText(wc.start_month, wc.end_month)}만 견주면 ${fundLabel} ${signedPct(wc.fund_return_pct)}, 벤치마크 ${signedPct(wc.benchmark_return_pct)}(차이 ${same ? pp2(wc.excess_return_pct) : pp(wc.excess_return_pct)})`
          : ', 벤치마크 수익률은 아직 공개되지 않음'}.</p>`}
        ${d.benchmark?.selection && html`<p class="pf-why">벤치마크를 고른 이유: ${d.benchmark.selection}.</p>`}
      </div>`}

      ${texts.length > 0 && html`<div class="pf-read">${texts.map(([label, t]) => html`<div class="pf-read-row" key=${label}>
        <div class="pf-read-label">${label}</div><p class="pf-read-text">${inline(plain(t), richCtx)}</p></div>`)}
        ${perf && html`<${EvidenceRefs} ids=${perf.evidence_ids} text=${texts.map(([, t]) => t).join(' ')} ctx=${ctx} />`}</div>`}

      ${moversBelow
        ? html`<p class="pf-pointer"><${Icon} name="arrowDown" size=${14} />수익률에 가장 크게 더하고 뺀 종목과 새로 편입·편출된 종목은
            <a href="#composition" onClick=${e => { e.preventDefault(); document.getElementById('composition')?.scrollIntoView({ behavior: 'smooth', block: 'start' }); }}>구성 변화와 기여 종목</a>에서 볼 수 있습니다.</p>`
        : html`<div class="pf-grid">
          <${Movers} title="기여도 상위 종목" rows=${list(drivers.top_contributors)} max=${max} names=${disp.names || {}} />
          <${Movers} title="기여도 하위 종목" rows=${list(drivers.top_detractors)} max=${max} names=${disp.names || {}} />
        </div>`}
      <ul class="pf-factors">${factorLines(d).map((t, i) => html`<li key=${i}>${t}</li>`)}</ul>
      <${Sectors} sectors=${drivers.sectors} attribution=${d.attribution} />

      ${list(d.caveats).length > 0 && html`<details class="pf-caveats">
        <summary><${Icon} name="info" size=${14} />계산 방법과 한계 ${list(d.caveats).length}가지</summary>
        <ul>${list(d.caveats).map((c, i) => html`<li key=${i}>${c}</li>`)}</ul>
      </details>`}
    </section>`;
}
