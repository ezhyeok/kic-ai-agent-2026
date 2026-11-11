// 차트(직접 그린 SVG). 색은 CSS 변수로만 정한다. 모든 차트는 값이 없을 때도 깨지지 않는다.
// 큰 차트 라이브러리 대신 직접 그리는 이유: 필요한 것이 작은 인라인 차트 몇 종류뿐이고, 빌드 단계가 없다.
import { html, cx, useState, useEffect, useRef } from './lib.js';
import { isNum } from './format.js';

const toneVar = (tone, part = 'solid') => `var(--${tone || 'neutral'}-${part})`;

/** 작은 추세선. values: 숫자 배열(null 허용). threshold 를 주면 기준선을, band({ low, high })를 주면 기준 범위를 그린다. */
export function Sparkline({ values, width = 120, height = 32, tone = 'neutral', area = true, threshold, band, markLast = true, title }) {
  const pts = (values || []).map((v, i) => ({ v, i })).filter(p => isNum(p.v));
  if (pts.length < 2) return html`<svg class="spark" width=${width} height=${height}></svg>`;
  const rng = band && isNum(band.low) && isNum(band.high) ? band : null;
  const all = pts.map(p => p.v).concat(isNum(threshold) ? [threshold] : [], rng ? [rng.low, rng.high] : []);
  let min = Math.min(...all), max = Math.max(...all);
  if (min === max) { min -= 1; max += 1; }
  const pad = 3, n = (values.length - 1) || 1;
  const x = i => pad + (i / n) * (width - pad * 2);
  const y = v => pad + (1 - (v - min) / (max - min)) * (height - pad * 2);
  const line = pts.map((p, k) => `${k ? 'L' : 'M'}${x(p.i).toFixed(1)} ${y(p.v).toFixed(1)}`).join(' ');
  const last = pts.at(-1);
  return html`<svg class="spark" width=${width} height=${height} viewBox=${`0 0 ${width} ${height}`} role="img" aria-label=${title || '추세'}>
    ${rng && html`<rect x=${pad} y=${y(rng.high)} width=${width - pad * 2} height=${Math.max(1, y(rng.low) - y(rng.high))} class="bars-band" />`}
    ${area && !rng && html`<path d=${`${line} L${x(last.i).toFixed(1)} ${height - pad} L${x(pts[0].i).toFixed(1)} ${height - pad} Z`} fill=${toneVar(tone, 'bg')} />`}
    ${isNum(threshold) && html`<line x1=${pad} x2=${width - pad} y1=${y(threshold)} y2=${y(threshold)} class="spark-threshold" />`}
    <path d=${line} fill="none" stroke=${toneVar(tone)} stroke-width="1.75" stroke-linejoin="round" stroke-linecap="round" />
    ${markLast && html`<circle cx=${x(last.i)} cy=${y(last.v)} r="2.75" fill=${toneVar(tone)} stroke="var(--surface)" stroke-width="1.5" />`}
  </svg>`;
}

/** 놓인 칸의 실제 너비(px). 차트를 늘려 그리지 않고 그 너비에 맞춰 그려, 글자 크기가 어디서나 같다. */
export function useWidth() {
  const ref = useRef(null);
  const [w, setW] = useState(0);
  useEffect(() => {
    const el = ref.current;
    if (!el) return undefined;
    setW(Math.round(el.clientWidth));
    if (typeof ResizeObserver === 'undefined') return undefined;
    const ro = new ResizeObserver(([en]) => setW(Math.round(en.contentRect.width)));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, w];
}

const BAR_FILL = { neutral: 'var(--viz-muted)', ink: 'var(--viz-ink)', good: 'var(--viz-pos)', bad: 'var(--viz-neg)', warn: 'var(--warn-solid)', info: 'var(--viz-highlight)' };
/** 글자 너비 어림(10.5px 글자 기준): 한글·전각은 넓게, 숫자·영문·기호는 좁게 */
const textWidth = s => [...String(s ?? '')].reduce((w, ch) => w + (ch > '⹿' ? 10.5 : ch === ' ' ? 3 : 6.1), 0);
const overlaps = (a, b) => a.x0 < b.x1 + 2 && b.x0 < a.x1 + 2 && a.y0 < b.y1 && b.y0 < a.y1;

/** 세로 막대 시계열(음수 지원). 0 기준선만 긋고 격자는 그리지 않는다. 값은 막대에 직접 적는다.
 *  items: [{ label, value, tone?, dim?, title?, note? }]  tone: neutral | ink | good | bad | warn | info (뜻이 있을 때만 색을 쓴다)
 *  threshold: { value, label? } 기준선(점선)   band: { low, high, label? } 기준 범위(옅은 띠)
 *    label 을 주면 그림 오른쪽 여백에 적는다(막대·값과 겹치지 않는다). 안 주면 호출한 쪽이 ChartKey 로 범례를 단다.
 *  valueLabels: true 면 값 표기. 칸이 좁아 다 적을 수 없으면 마지막·최저·최고 값만 적는다. false 면 적지 않는다.
 *  highlightLast: 마지막 막대만 또렷하게(나머지는 옅게)   labelEvery: 축 이름을 몇 칸마다 적을지(기본은 칸 너비에 맞춰 자동)
 *  놓인 칸의 너비를 재서 그 크기로 그린다 → 글자 크기는 너비와 무관하게 일정하다. */
export function BarSeries({ items, height = 150, format = v => String(v), threshold, band, valueLabels = true, highlightLast = true, labelEvery, class: cls }) {
  const [ref, W] = useWidth();
  const data = (items || []).filter(d => isNum(d.value));
  if (!data.length) return html`<div class="chart-empty">표시할 값이 없습니다</div>`;
  let svg = null;
  if (W > 0) {
    const thr = threshold && isNum(threshold.value) ? threshold : null;
    const rng = band && isNum(band.low) && isNum(band.high) ? band : null;
    const vals = data.map(d => d.value).concat(thr ? [thr.value] : [], rng ? [rng.low, rng.high] : []);
    const max = Math.max(0, ...vals), min = Math.min(0, ...vals), span = (max - min) || 1;
    const sideLabel = thr?.label || rng?.label || '';
    const padL = 2, padR = sideLabel ? Math.ceil(textWidth(sideLabel)) + 10 : 2;
    const padT = valueLabels ? 16 : 6, padB = 19 + (valueLabels && min < 0 ? 12 : 0);
    const plotW = Math.max(24, W - padL - padR), plotH = Math.max(12, height - padT - padB);
    const y = v => padT + (1 - (v - min) / span) * plotH;
    const slot = plotW / data.length, bw = Math.max(3, Math.min(30, slot * 0.62));
    const last = data.length - 1;
    const xc = i => padL + slot * i + slot / 2;
    const bar = d => ({ top: Math.min(y(d.value), y(0)), h: Math.max(1.5, Math.abs(y(d.value) - y(0))) });

    // 값 표기: 다 들어가면 전부, 아니면 마지막 → 최저 → 최고 순으로 서로 겹치지 않는 것만
    const shown = new Set();
    if (valueLabels) {
      const box = i => {
        const { top, h } = bar(data[i]), w = textWidth(format(data[i].value));
        const ty = data[i].value >= 0 ? top - 5 : top + h + 11;
        return { x0: xc(i) - w / 2, x1: xc(i) + w / 2, y0: ty - 10, y1: ty + 2 };
      };
      if (Math.max(...data.map(d => textWidth(format(d.value)))) + 4 <= slot) data.forEach((_, i) => shown.add(i));
      else {
        const lo = data.reduce((k, d, i) => (d.value < data[k].value ? i : k), 0), hi = data.reduce((k, d, i) => (d.value > data[k].value ? i : k), 0);
        const placed = [];
        for (const i of [last, lo, hi]) {
          if (shown.has(i)) continue;
          const b = box(i);
          if (placed.every(p => !overlaps(p, b))) { shown.add(i); placed.push(b); }
        }
      }
    }
    // 축 이름: 칸이 좁으면 마지막 칸부터 거슬러 몇 칸마다 하나씩
    const step = Math.max(1, Math.round(labelEvery || Math.ceil((Math.max(...data.map(d => textWidth(d.label))) + 6) / slot)));
    const sideY = thr ? y(thr.value) : rng ? (y(rng.low) + y(rng.high)) / 2 : 0;
    svg = html`<svg class="bars" width=${W} height=${height} viewBox=${`0 0 ${W} ${height}`} role="img"
        aria-label=${data.map(d => `${d.title || d.label} ${format(d.value)}`).join(', ')}>
      ${rng && html`<g>
        <rect x=${padL} y=${y(rng.high)} width=${plotW} height=${Math.max(1, y(rng.low) - y(rng.high))} class="bars-band" />
        <line x1=${padL} x2=${padL + plotW} y1=${y(rng.high)} y2=${y(rng.high)} class="bars-band-edge" />
        <line x1=${padL} x2=${padL + plotW} y1=${y(rng.low)} y2=${y(rng.low)} class="bars-band-edge" /></g>`}
      <line x1=${padL} x2=${padL + plotW} y1=${y(0)} y2=${y(0)} class="bars-zero" />
      ${data.map((d, i) => {
        const { top, h } = bar(d), isLast = i === last;
        return html`<g key=${i}>
          <rect x=${xc(i) - bw / 2} y=${top} width=${bw} height=${h} rx="2.5" fill=${BAR_FILL[d.tone] || BAR_FILL.neutral}
            opacity=${d.dim ? 0.42 : highlightLast && !isLast ? 0.6 : 1}><title>${d.title || d.label}: ${format(d.value)}${d.note ? ' · ' + d.note : ''}</title></rect>
          ${shown.has(i) && html`<text x=${xc(i)} y=${d.value >= 0 ? top - 5 : top + h + 11} text-anchor="middle" class=${cx('bars-value', isLast && 'is-last')}>${format(d.value)}</text>`}
          ${(last - i) % step === 0 && html`<text x=${xc(i)} y=${height - 5} text-anchor="middle" class="bars-label">${d.label}</text>`}
        </g>`;
      })}
      ${thr && html`<line x1=${padL} x2=${padL + plotW + (sideLabel ? 4 : 0)} y1=${y(thr.value)} y2=${y(thr.value)} class="bars-threshold" />`}
      ${sideLabel && html`<text x=${padL + plotW + 8} y=${Math.max(padT + 4, Math.min(height - padB, sideY + 3.5))} class="bars-threshold-label">${sideLabel}</text>`}
    </svg>`;
  }
  return html`<div class=${cx('bars-wrap', cls)} ref=${ref} style=${`height:${height}px`}>${svg}</div>`;
}

/** 차트 범례 한 조각: 기준선(점선) 또는 기준 범위(옅은 띠)와 그 이름 */
export const ChartKey = ({ band, children }) => html`<span class="chart-key num"><i class=${band ? 'is-band' : ''}></i>${children}</span>`;

/** 측정값과 기준을 한 줄에 놓은 막대. operator: '<=' | '>=' | 'between' | '=='. 허용 구간을 옅게 칠하고 측정값을 점으로 찍는다. */
export function BulletBar({ value, threshold, thresholdHigh, operator, tone = 'neutral', format = v => String(v), width = 220 }) {
  if (!isNum(value) || !isNum(threshold)) return null;
  const refs = [value, threshold, isNum(thresholdHigh) ? thresholdHigh : threshold, 0];
  let lo = Math.min(...refs), hi = Math.max(...refs);
  const padv = (hi - lo || Math.abs(hi) || 1) * 0.18;
  lo -= lo < 0 ? padv : 0; hi += padv;
  const H = 30, pad = 4, x = v => pad + ((v - lo) / (hi - lo)) * (width - pad * 2);
  let okFrom = lo, okTo = hi;
  if (operator === '<=' || operator === '<') okTo = threshold; else if (operator === '>=' || operator === '>') okFrom = threshold;
  else if (operator === 'between') { okFrom = threshold; okTo = thresholdHigh; }
  else if (operator === '==') { okFrom = threshold; okTo = threshold; }
  const marks = operator === 'between' ? [threshold, thresholdHigh] : [threshold];
  return html`<svg class="bullet" width=${width} height=${H} viewBox=${`0 0 ${width} ${H}`} role="img" aria-label=${`측정값 ${format(value)}, 기준 ${format(threshold)}`}>
    <rect x=${pad} y="11" width=${width - pad * 2} height="8" rx="4" class="bullet-track" />
    ${okTo > okFrom && html`<rect x=${x(okFrom)} y="11" width=${Math.max(2, x(okTo) - x(okFrom))} height="8" rx="4" class="bullet-ok" />`}
    ${marks.map(t => html`<line x1=${x(t)} x2=${x(t)} y1="6" y2="24" class="bullet-threshold" />`)}
    <circle cx=${x(value)} cy="15" r="6" fill=${toneVar(tone)} stroke="var(--surface)" stroke-width="2" />
  </svg>`;
}

/** 부호가 있는 값들을 가운데 0 기준으로 좌우에 그린 가로 막대(예: 주가 효과 vs 매매 효과). parts: [{ label, value, tone }] */
export function SplitBar({ parts, format = v => String(v) }) {
  const data = (parts || []).filter(p => isNum(p.value));
  if (!data.length) return null;
  const max = Math.max(...data.map(p => Math.abs(p.value))) || 1;
  return html`<div class="splitbar">${data.map(p => html`
    <div class="splitbar-row">
      <div class="splitbar-label">${p.label}</div>
      <div class="splitbar-track"><span class="splitbar-zero"></span>
        <span class=${cx('splitbar-fill', p.value < 0 ? 'neg' : 'pos')} style=${`width:${(Math.abs(p.value) / max * 50).toFixed(2)}%;background:${toneVar(p.tone || (p.value < 0 ? 'bad' : 'good'))}`}></span></div>
      <div class="splitbar-value num">${format(p.value)}</div>
    </div>`)}</div>`;
}

/** 비율 막대(예: 가정 상태 분포). segments: [{ label, value, tone }] */
export function SegmentBar({ segments, legend = true, height = 10 }) {
  const data = (segments || []).filter(s => s.value > 0);
  const total = data.reduce((s, d) => s + d.value, 0);
  if (!total) return null;
  return html`<div class="segbar">
    <div class="segbar-track" style=${`height:${height}px`}>${data.map(d => html`<span class=${'tone-' + d.tone} style=${`flex:${d.value};background:var(--tone-solid)`} title=${`${d.label} ${d.value}`}></span>`)}</div>
    ${legend && html`<div class="segbar-legend">${data.map(d => html`<span class=${'segbar-key tone-' + d.tone}><span class="dot"></span>${d.label} <b class="num">${d.value}</b></span>`)}</div>`}
  </div>`;
}

/** 표 칸 안의 작은 가로 막대(비중 등). value 0~max */
export const WeightBar = ({ value, max = 1, tone = 'info' }) => !isNum(value) ? null : html`
  <span class="weightbar"><span style=${`width:${Math.max(0, Math.min(100, value / max * 100)).toFixed(1)}%;background:${toneVar(tone)}`}></span></span>`;
