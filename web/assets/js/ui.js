// 공통 부품. 화면 모듈은 같은 부품을 써서 모양을 맞춘다.
import { html, cx } from './lib.js';
import { Icon } from './icons.js';
import { restEvidence } from './rich.js';
import { agentDef, agentName } from './labels.js';

/** 상태·분류 칩. def 는 labels.js 의 { label, tone } */
export const Chip = ({ def, tone, dot, outline, lg, children, title, class: cls }) => html`
  <span class=${cx('chip', 'tone-' + (tone || def?.tone || 'neutral'), outline && 'chip-outline', lg && 'chip-lg', cls)} title=${title}>
    ${dot && html`<span class="dot"></span>`}${children ?? def?.label}</span>`;

export const Dot = ({ tone = 'neutral', live }) => html`<span class=${cx('dot', 'tone-' + tone, live && 'dot-live')}></span>`;

/** 근거 번호 표식들. 누르면 근거 서랍이 열린다. text 를 주면 그 문장에 이미 나온 번호는 뺀다. */
export function EvidenceRefs({ ids, text, ctx, label = '근거' }) {
  const list = text ? restEvidence(text, ids) : (ids || []);
  if (!list.length) return null;
  return html`<span class="ev-refs">${label && html`<span class="faint">${label}</span>`}
    ${list.map(id => html`<button type="button" class="ref ref-ev" title="근거 자료 열기" onClick=${e => { e.stopPropagation(); ctx.openEvidence(id); }}>${id}</button>`)}</span>`;
}

/** 가정 표식: 짧은 이름을 보여 주고, 전체 문장은 툴팁으로. onOpen 을 주면 누를 수 있다(그 가정의 점검 결과로 이동). */
export const AssumptionTag = ({ a, onOpen }) => (!a ? null : onOpen
  ? html`<button type="button" class="ref ref-asm" title=${`${a.statement || a.label}\n눌러서 이 가정의 점검 결과 보기`} onClick=${e => { e.stopPropagation(); onOpen(a); }}>${a.label}</button>`
  : html`<span class="ref ref-asm" title=${a.statement}>${a.label}</span>`);

/** 누가 한 일인지: 식별색 점 + 이름("조사 에이전트"). short 면 이름만("조사"). */
export const AgentTag = ({ agent, short, long, class: cls }) => html`
  <span class=${cx('agent-tag', 'tone-' + agentDef(agent).tone, cls)}><span class="dot"></span>${short ? agentDef(agent).label : agentName(agent, { long })}</span>`;

export const Stat = ({ value, label, sub, tone, class: cls }) => html`
  <div class=${cx('stat', tone && 'tone-' + tone, cls)}>
    <div class="stat-value" style=${tone ? 'color:var(--tone-fg)' : undefined}>${value}</div>
    <div class="stat-label">${label}</div>${sub && html`<div class="stat-sub">${sub}</div>`}
  </div>`;

export const SectionTitle = ({ children, count, right }) => html`
  <h2 class="section-title"><span>${children}</span>${count != null && html`<span class="count">${count}</span>`}
    ${right && html`<span style="margin-left:auto">${right}</span>`}</h2>`;

/** 나란히 놓인 선택지. options: [{ key, label, tone? }]. radio 면 하나를 고르는 선택(라디오), 아니면 누름 단추 묶음. */
export function Segmented({ label, value, options, onChange, size, radio, class: cls }) {
  return html`
    <div class=${cx('seg', size && 'seg-' + size, cls)} role=${radio ? 'radiogroup' : 'group'} aria-label=${label}>
      ${options.map(o => html`<button type="button" key=${o.key} class=${cx('seg-btn', value === o.key && 'is-on', o.tone && 'tone-' + o.tone)}
        role=${radio ? 'radio' : undefined} aria-checked=${radio ? (value === o.key ? 'true' : 'false') : undefined}
        aria-pressed=${radio ? undefined : value === o.key} data-key=${o.key} onClick=${() => onChange(o.key)}>
        ${o.tone && html`<span class="dot"></span>`}${o.label}</button>`)}
    </div>`;
}

export const Empty = ({ icon = 'doc', title, children }) => html`
  <div class="empty"><${Icon} name=${icon} size=${28} /><div class="empty-title">${title}</div>${children && html`<div>${children}</div>`}</div>`;

export const Notice = ({ tone = 'neutral', icon = 'info', children }) => html`
  <div class=${'notice tone-' + tone}><${Icon} name=${icon} /><div>${children}</div></div>`;

export const Skeleton = ({ w = '100%', h = 14 }) => html`<div class="skeleton" style=${`width:${typeof w === 'number' ? w + 'px' : w};height:${h}px`}></div>`;

export { Icon };
