// 근거 계보: 근거 하나가 요약 보고서의 어디에 인용됐고(위), 무엇으로 계산했는지(아래, SEC 공시 원문까지)를 한 그림으로 그린다.
// 근거의 derived_from(계산에 쓴 근거 번호)을 따라 내려가 원문(주소·수집 시각이 있는 자료)까지 잇는다.
// derived_from 을 남기지 않은 예전 실행은 요약 보고서 인용만 그린다.
import { html, useState, useMemo } from '../lib.js';
import { Chip, Icon } from '../ui.js';
import { ASSUMPTION_STATUS } from '../labels.js';
import { dateTime, periodLabel, periodRange } from '../format.js';
import { evidenceTitle, evidenceKind, evidenceSource, evidenceGroupKey, citationIndex } from './evidence.js';

const list = v => (Array.isArray(v) ? v : []);
const idNum = id => Number(String(id || '').replace(/\D/g, '')) || 0;
const byId = (a, b) => idNum(a.id) - idNum(b.id);
const isHttp = u => /^https?:\/\//i.test(u || '');
/** 계산에 쓴 근거 번호(중복·자기 자신 제외) */
const inputsOf = e => [...new Set(list(e?.derived_from).map(String))].filter(x => x && x !== String(e?.id));
const periodOf = e => String(e?.data?.period || e?.data?.period_new || '');
/** 그림 속 이름은 짧게(전체 제목은 툴팁): 운용사 한 곳의 등록·식별 자료는 종류 이름만, 보유내역 공시는 "2026년 2분기 13F 보유내역" */
const FIRM_LEVEL = new Set(['manager_search', 'adviser', 'adv', 'brochure', 'fund_profile', 'fund_search']);
function nodeTitle(ev, m) {
  if (FIRM_LEVEL.has(ev?.type)) return evidenceKind(ev);
  if (ev?.type === 'filing' && ev.data?.period) {
    const key = evidenceGroupKey(ev);   // 계좌 파일 점검: 13F 가 아니라 올린 파일의 계좌 보유내역
    return `${periodLabel(ev.data.period)} ${key.endsWith(':nport') ? 'N-PORT' : key.endsWith(':account') ? '계좌' : '13F'} 보유내역`;
  }
  return evidenceTitle(ev, m);
}

const MAX_DEPTH = 3;     // 이 근거 아래로 몇 단계까지 잇는지(실제 실행은 2단계를 넘지 않는다)
const GROUP_MIN = 3;     // 같은 종류의 원문이 이만큼 모이면 한 줄로 묶는다(13F 원문 5건 …)
const UP_FIRST = 4;      // 위(쓰인 곳)에서 처음 보여 줄 줄 수(하나만 넘치면 접지 않고 다 보인다)
const KIDS_FIRST = 6;    // 한 근거 아래에서 처음 보여 줄 줄 수

/** 이 근거를 계산에 쓴 자료 나무: [{ kind: 'ev', ev, kids, cut } | { kind: 'group', key, evs } | { kind: 'missing', id }] */
function sourcesOf(id, m, path, depth) {
  const ids = inputsOf(m?.evidence?.[id]).filter(x => !path.has(x));
  const computed = [], raw = new Map(), missing = [];
  for (const x of ids) {
    const ev = m?.evidence?.[x];
    if (!ev) missing.push({ kind: 'missing', id: x });
    else if (inputsOf(ev).length) computed.push(ev);
    else { const k = evidenceGroupKey(ev); raw.set(k, [...(raw.get(k) || []), ev]); }
  }
  const nodes = computed.sort(byId).map(ev => {
    const deeper = depth < MAX_DEPTH;
    return { kind: 'ev', ev, kids: deeper ? sourcesOf(ev.id, m, new Set([...path, ev.id]), depth + 1) : [], cut: !deeper };
  });
  for (const [key, evs] of raw) {
    if (evs.length >= GROUP_MIN) nodes.push({ kind: 'group', key, evs: evs.slice().sort((a, b) => periodOf(b).localeCompare(periodOf(a)) || byId(a, b)) });
    else evs.sort(byId).forEach(ev => nodes.push({ kind: 'ev', ev, kids: [] }));
  }
  return [...nodes, ...missing];
}

/** 근거 하나의 계보: { up(요약 보고서 인용·이 자료로 계산한 근거), down(계산에 쓴 자료 나무), recorded(이 실행이 계산 연결을 남겼는지) } */
export function lineageOf(id, m) {
  const e = m?.evidence?.[id];
  if (!e) return { up: [], down: [], recorded: false };
  const cites = citationIndex(m);
  const places = cites[id] || [];
  const order = { signal: 0, assumption: 1, question: 2 };
  const users = list(m?.evidenceList).filter(x => x.id !== id && inputsOf(x).includes(String(id))).sort(byId)
    .map(ev => ({ kind: 'user', key: 'u' + ev.id, ev, cites: (cites[ev.id] || []).length }));
  return {
    up: [...places.slice().sort((a, b) => order[a.kind] - order[b.kind]).map(p => ({ kind: 'place', key: p.key, place: p })), ...users],
    down: sourcesOf(String(id), m, new Set([String(id)]), 1),
    recorded: list(m?.evidenceList).some(x => inputsOf(x).length > 0),
  };
}

/* ───────────────────────── 줄 ───────────────────────── */

/** 원문 자료의 출처와 수집 날짜: "SEC EDGAR · 2026-11-10 수집" (출처는 첫 마디만, 수집 시각은 원문 링크의 툴팁. 좁은 화면은 출처를 감춘다) */
function rawMeta(ev, m) {
  const src = String(evidenceSource(ev, m) || '').split(' · ')[0];
  const when = ev.fetched_at ? `${dateTime(ev.fetched_at).slice(0, 10)} 수집` : '';
  if (!src || !when) return src || when;
  return html`<span class="lin-src">${src} · </span>${when}`;
}

/** 원문 링크(주소가 없으면 같은 너비의 빈 칸: 오른쪽 글자 끝을 줄마다 맞춘다) */
const SourceLink = ({ ev }) => (!isHttp(ev?.url) ? html`<span class="lin-slot" aria-hidden="true"></span>` : html`
  <a class="lin-link" href=${ev.url} target="_blank" rel="noopener noreferrer" title=${`원문 열기 · ${ev.url}${ev.fetched_at ? `\n수집 ${dateTime(ev.fetched_at)}` : ''}`}
    aria-label=${`${ev.id} 원문 열기`} onClick=${x => x.stopPropagation()}><${Icon} name="external" size=${13} /></a>`);

/** 근거 한 줄: 번호 · 제목 · 출처(원문이면 수집일과 원문 링크) */
function EvRow({ ev, m, onOpen, meta }) {
  const raw = isHttp(ev.url);
  const kind = evidenceKind(ev);
  const text = meta ?? (raw ? rawMeta(ev, m) : evidenceSource(ev, m) || kind);
  return html`<div class="lin-row">
    <button type="button" class="lin-node" onClick=${() => onOpen(ev.id)} title=${`${kind} · ${evidenceTitle(ev, m)}`}>
      <span class="ref ref-ev lin-id">${ev.id}</span>
      <span class="lin-name">${nodeTitle(ev, m)}</span>
      <span class="lin-meta num">${text}</span>
    </button>
    <${SourceLink} ev=${ev} />
  </div>`;
}

const PLACE = {
  signal: { icon: 'flag', label: '신호' },
  assumption: { icon: 'scale', label: '가정 판정' },
  question: { icon: 'help', label: '추가 질의' },
};

/** 요약 보고서에서 이 근거를 인용한 자리(신호·가정 판정·추가 질의) */
function PlaceRow({ p, onGo }) {
  const def = PLACE[p.kind] || PLACE.signal;
  const st = p.kind === 'assumption' ? ASSUMPTION_STATUS[p.status] : null;
  return html`<div class="lin-row">
    <button type="button" class="lin-node" onClick=${() => onGo(p.tab, p.anchor)} title=${[p.text, p.tip].filter(Boolean).join('\n')}>
      <span class="lin-kind"><${Icon} name=${def.icon} size=${12} />${def.label}</span>
      <span class="lin-name">${p.text || def.label}</span>
      ${st && html`<${Chip} def=${st} dot class="lin-tag" />`}
    </button>
    <span class="lin-slot" aria-hidden="true"></span>
  </div>`;
}

/** 같은 종류의 원문 여러 건을 묶은 줄. 누르면 한 건씩 펼친다. */
function GroupRow({ node, m, onOpen }) {
  const [open, setOpen] = useState(false);
  const evs = node.evs, first = evs[0];
  const periods = evs.map(periodOf).filter(Boolean).sort();
  const span = periods.length > 1 ? periodRange(periods[0], periods.at(-1), '~') : periods[0] ? periodLabel(periods[0]) : '';
  return html`<li class="lin-li">
    <div class="lin-row is-group">
      <button type="button" class="lin-node" aria-expanded=${open} onClick=${() => setOpen(!open)} title=${evs.map(x => `${x.id} ${evidenceTitle(x, m)}`).join('\n')}>
        <span class="lin-stack" aria-hidden="true"><${Icon} name="doc" size=${13} /></span>
        <span class="lin-name">${evidenceKind(first)} ${evs.length}건</span>
        ${span && html`<span class="lin-sub num">${span}</span>`}
        <span class="lin-meta">${evidenceSource(first, m)}</span>
        <span class="lin-caret"><${Icon} name="chevronDown" size=${14} class=${open ? 'is-flipped' : ''} /></span>
      </button>
    </div>
    ${open && html`<ul class="lin-kids">${evs.map(ev => html`<li class="lin-li" key=${ev.id}><${EvRow} ev=${ev} m=${m} onOpen=${onOpen} /></li>`)}</ul>`}
  </li>`;
}

/** 계산에 쓴 자료(나무의 한 단계) */
function Kids({ nodes, m, onOpen }) {
  const [all, setAll] = useState(false);
  if (!nodes.length) return null;
  const shown = all ? nodes : nodes.slice(0, KIDS_FIRST);
  return html`<ul class="lin-kids">
    ${shown.map(n => n.kind === 'group' ? html`<${GroupRow} key=${'g' + n.key} node=${n} m=${m} onOpen=${onOpen} />`
      : n.kind === 'missing' ? html`<li class="lin-li" key=${'x' + n.id}><div class="lin-row"><span class="lin-node">
          <span class="ref ref-ev lin-id is-off">${n.id}</span><span class="lin-name faint">이 실행의 근거 자료에 없습니다</span></span></div></li>`
      : html`<li class="lin-li" key=${n.ev.id}>
          <${EvRow} ev=${n.ev} m=${m} onOpen=${onOpen} />
          ${n.cut && inputsOf(n.ev).length > 0 ? html`<ul class="lin-kids"><li class="lin-li"><div class="lin-row is-more"><span class="lin-node faint">
              계산에 쓴 자료 ${inputsOf(n.ev).length}건 · 이 근거를 열어 이어서 봅니다</span></div></li></ul>`
            : html`<${Kids} nodes=${n.kids} m=${m} onOpen=${onOpen} />`}
        </li>`)}
    ${nodes.length > KIDS_FIRST && html`<li class="lin-li"><div class="lin-row is-more">
      <button type="button" class="lin-node lin-more" aria-expanded=${all} onClick=${() => setAll(!all)}>${all ? '접기' : `외 ${nodes.length - KIDS_FIRST}건 더 보기`}</button></div></li>`}
  </ul>`;
}

/* ───────────────────────── 근거 서랍의 계보 ───────────────────────── */

/** 근거 서랍 위쪽의 계보 그림. 위 = 요약 보고서에서 인용한 곳·이 자료로 계산한 근거, 가운데 = 이 근거, 아래 = 계산에 쓴 자료 → 공시 원문.
 *  onOpen(id): 서랍 안에서 다른 근거로 넘어간다(돌아가기 가능). 요약 보고서 자리를 누르면 서랍을 닫고 그 자리로 간다. */
export function Lineage({ e, m, ctx, onOpen }) {
  const [upAll, setUpAll] = useState(false);
  const lin = useMemo(() => lineageOf(e.id, m), [e.id, m]);
  const goTab = (tab, anchor) => { ctx.closeEvidence(); ctx.setTab(tab, anchor); };
  const hasBrief = Boolean(m?.brief);
  const { up, down } = lin;
  const cited = up.some(x => x.kind === 'place');
  const computedType = /코드 계산/.test(evidenceSource(e, m)) && !isHttp(e.url);
  const unlinked = !lin.recorded && computedType;            // 예전 실행: 계산 연결을 남기지 않았다
  if (!up.length && !down.length && !hasBrief) return null;
  const upFold = up.length > UP_FIRST + 1;
  const upShown = upAll || !upFold ? up : up.slice(0, UP_FIRST);
  const raw = isHttp(e.url);
  const note = !hasBrief ? '' : !cited
    ? (up.length ? '요약 보고서에서 직접 인용하지 않았고, 위 근거의 계산에 쓰였습니다.' : '요약 보고서에서 직접 인용하지 않았습니다.')
    : '';

  return html`<section class="lin" aria-labelledby="lin-title">
    <header class="lin-hd">
      <h3 class="lin-title" id="lin-title">근거 계보</h3>
      <span class="lin-legend" aria-hidden="true">
        <span>요약 보고서</span><${Icon} name="chevronRight" size=${11} /><span>근거</span><${Icon} name="chevronRight" size=${11} /><span>계산</span><${Icon} name="chevronRight" size=${11} /><span>${m?.mode === 'account' ? '올린 파일' : '공시 원문'}</span>
      </span>
    </header>
    <div class="lin-body">
      ${up.length > 0 && html`<ul class="lin-up">
        ${upShown.map(x => html`<li class="lin-li" key=${x.key}>${x.kind === 'place'
          ? html`<${PlaceRow} p=${x.place} onGo=${goTab} />`
          : html`<${EvRow} ev=${x.ev} m=${m} onOpen=${onOpen} meta=${x.cites ? `요약 보고서 인용 ${x.cites}곳` : '다른 계산에 쓰임'} />`}</li>`)}
        ${upFold && html`<li class="lin-li"><div class="lin-row is-more">
          <button type="button" class="lin-node lin-more" aria-expanded=${upAll} onClick=${() => setUpAll(!upAll)}>${upAll ? '접기' : `외 ${up.length - UP_FIRST}곳 더 보기`}</button></div></li>`}
      </ul>`}
      <div class="lin-focus">
        <span class="ref lin-id lin-id-here">${e.id}</span>
        <span class="lin-name">${evidenceTitle(e, m)}</span>
        <span class="lin-meta num">${raw ? rawMeta(e, m) : evidenceSource(e, m) || evidenceKind(e)}</span>
        <${SourceLink} ev=${e} />
      </div>
      <${Kids} nodes=${down} m=${m} onOpen=${onOpen} />
      ${(note || unlinked) && html`<p class="lin-note">${note}${note && unlinked ? ' ' : ''}${unlinked ? '이 실행은 계산에 쓴 자료의 연결을 기록하지 않은 이전 형식입니다.' : ''}</p>`}
    </div>
  </section>`;
}

/* ───────────────────────── 숫자 하나에서 원문까지 ───────────────────────── */

/** 이 근거에 계산에 쓴 자료가 있는지(숫자 대조 내역이 '원문까지' 단추를 달지 정할 때) */
export const hasSources = (id, m) => inputsOf(m?.evidence?.[id]).length > 0;

/** 근거 하나에서 공시 원문까지 내려가는 작은 그림(숫자 대조 내역에서 숫자 하나를 따라갈 때). 계산에 쓴 자료가 없으면 그리지 않는다. */
export function SourceTree({ id, m, onOpen }) {
  const e = m?.evidence?.[id];
  const down = useMemo(() => (e ? sourcesOf(String(id), m, new Set([String(id)]), 1) : []), [id, m]);
  if (!e || !down.length) return null;
  return html`<div class="lin lin-compact">
    <div class="lin-body">
      <div class="lin-root"><${EvRow} ev=${e} m=${m} onOpen=${onOpen} /></div>
      <${Kids} nodes=${down} m=${m} onOpen=${onOpen} />
    </div>
  </div>`;
}
