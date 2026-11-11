// 에이전트가 쓴 문장을 화면용으로 바꾼다: 근거 번호(E7)·가정 번호(A3)·신호 번호(S2)를 누를 수 있는 표식으로,
// 간단한 마크다운(굵게, 목록, 표)을 화면 요소로. 원문에 섞인 내부 코드값·필드 이름·도구 이름은 사용자용 말로 바꿔 보여 준다.
import { html } from './lib.js';
import {
  RECOMMENDATION, ASSUMPTION_STATUS, DIRECTION, REDTEAM, CHECK_STATUS, SIGNAL_CODES, METRICS, MANDATE_RULES, TOOLS, FIELD_WORDS,
  magnitudeWord, confidenceWord,
} from './labels.js';
import { josa, issuerName } from './format.js';

/* ───────── 내부 표현 → 사용자용 말 (모든 화면이 같은 결과를 얻도록 여기 한 곳에서 한다) ───────── */

const fromLabels = (table, key = 'label') => Object.fromEntries(Object.entries(table).map(([k, v]) => [k, typeof v === 'string' ? v : v[key]]));
/** 코드값 → 말. 문장 속에 홀로 나온 코드값은 작은따옴표로 감싸 보여 준다('약화'). */
const CODE_WORDS = {
  ...fromLabels(RECOMMENDATION), ...fromLabels(ASSUMPTION_STATUS), ...fromLabels(DIRECTION), ...fromLabels(REDTEAM, 'short'),
  ...fromLabels(CHECK_STATUS), ...fromLabels(SIGNAL_CODES),
};
/** 내부 필드·지표·조항 이름 → 말 */
const KEY_WORDS = {
  ...fromLabels(MANDATE_RULES), ...fromLabels(METRICS), ...FIELD_WORDS,
  qualitative: '정성 항목', annualized_turnover: '회전율 추정(분기 연환산)', quarterly_turnover: '분기 회전율 추정', allow_options: '옵션 사용 금지',
};
/** 이름이 바뀐 낱말(예전 실행의 글에 남아 있다).
 *  13F는 운용사 전체 자료라 위탁 계좌의 가이드라인 '위반'을 확정할 수 없다. 예전 실행의 '위반'은 제품의 말인 '이탈'로 바꾼다. */
const RETIRED = [[/운용사\s*질의서|질의서|\bDDQ\b/g, '추가 질의'], [/레드\s?팀|\bred[\s-]?team\b/gi, '반대 측'],
  [/위반으로/g, '이탈로'], [/위반/g, '이탈'], [/브로셔\s*설명서/g, '핵심 인력 설명서']];
/** 문장 속 공시 원문 그대로의 대문자 회사 이름("SPACE EXPLORATION TECHNOLOGIES CORP", "10X GENOMICS INC") → 표에 쓰는 이름("Space
 *  Exploration Technologies", "10X Genomics"). 법인 형태로 끝나는 두 낱말 이상의 대문자 묶음만 바꾼다(S&P 500, ETF 같은 약어는 그대로). */
const CAPS_NAME_RE = /(^|[^A-Za-z0-9&])((?:[A-Z0-9][A-Z0-9&'.-]*\s+){1,6}(?:INC|INCORPORATED|CORP|CORPORATION|CO|COMPANY|LTD|LIMITED|PLC|LLC|LP|NV|SA|AG|HOLDINGS|HLDGS)\.?)(?![A-Za-z0-9])/g;
const tidyCapsNames = s => s.replace(CAPS_NAME_RE, (all, pre, name) => (/[A-Z]{3}/.test(name) ? pre + (issuerName(name) || name) : all));

const alt = keys => keys.slice().sort((a, b) => b.length - a.length).join('|');
const JOSA_TAIL = `(?:(으로|이라|이다|을|를|이|가|은|는|와|과|로|라|다)(?=[\\s,.)!?·:;'"」]|$))?`;
const CODES = alt(Object.keys(CODE_WORDS));
const CODE_AFTER_RE = new RegExp(`([가-힣'’)])\\s?\\((?:${CODES})\\)`, 'g');                          // 유지(HOLDS) → 유지
const CODE_BEFORE_RE = new RegExp(`\\b(?:${CODES})\\s?\\(([^()\\d]*[가-힣][^()\\d]*)\\)`, 'g');        // HOLDS(유지) → 유지
const CODE_RE = new RegExp(`(['"‘“]?)\\b(${CODES})\\b(['"’”]?)${JOSA_TAIL}`, 'g');
const TOOL_RE = new RegExp(`\\b(${alt(Object.keys(TOOLS).filter(k => k.includes('_')))})\\b${JOSA_TAIL}`, 'g');
const KEY_AFTER_RE = new RegExp(`([가-힣)])\\s?\\((?:${alt(Object.keys(KEY_WORDS))})\\)`, 'g');        // 순매매 비율(net_flow_ratio) → 순매매 비율
const KEY_RE = new RegExp(`\\b(${alt(Object.keys(KEY_WORDS))})\\b${JOSA_TAIL}`, 'g');
const SNAKE_RE = new RegExp(`\\b[A-Za-z]+(?:_[A-Za-z0-9]+)+\\b${JOSA_TAIL}`, 'g');
const NUM = '([0-9]+(?:\\.[0-9]+)?)';
const MAG_SHIFT_RE = new RegExp(`\\bmagnitude\\s*[:=]?\\s*${NUM}\\s*(?:→|->|에서)\\s*${NUM}${JOSA_TAIL}`, 'gi');   // magnitude 0.6→0.3
const MAG_RE = new RegExp(`\\bmagnitude\\s*[:=]?\\s*${NUM}(?:\\s*~\\s*${NUM})?${JOSA_TAIL}`, 'gi');
const CONF_RE = new RegExp(`\\bconfidence\\s*[:=]?\\s*${NUM}${JOSA_TAIL}`, 'gi');
const NEEDS_WORK = /[A-Za-z_]|질의서|레드|위반|브로셔/;

/** 내부 표현을 읽을 수 있는 말로 바꾼다. 예전 실행의 글, 검증기 문구, 도구 오류 문구에 남아 있는
 *  코드값(HOLDS), 지표·필드 이름(net_flow_ratio), 도구 이름(compare_quarters), magnitude 0.5 같은 표현을 다룬다.
 *  바뀐 낱말 뒤의 조사는 받침에 맞게 고친다. 새 실행은 에이전트가 처음부터 이런 표현을 쓰지 않는다. */
export function plain(text) {
  let s = String(text ?? '');
  if (!NEEDS_WORK.test(s)) return s;
  s = s
    .replace(/`([A-Za-z]+(?:_[A-Za-z0-9]+)+|[A-Z]{4,})`/g, '$1')                                     // `net_flow_ratio` → net_flow_ratio
    .replace(/\bas_of\s*기준(?!\s*시점)/g, '기준 시점')
    .replace(MAG_SHIFT_RE, (_, a, b, j) => `영향 크기 '${magnitudeWord(Number(a))}' → '${magnitudeWord(Number(b))}'${josa(magnitudeWord(Number(b)), j)}`)
    .replace(MAG_RE, (_, a, b, j) => `영향 크기 '${magnitudeWord(Number(b ?? a))}'${josa(magnitudeWord(Number(b ?? a)), j)}`)
    .replace(CONF_RE, (_, a, j) => `확신도 '${confidenceWord(Number(a))}'${josa(confidenceWord(Number(a)), j)}`)
    .replace(CODE_AFTER_RE, '$1')
    .replace(CODE_BEFORE_RE, '$1')
    .replace(CODE_RE, (_, q1, code, q2, j) => `'${CODE_WORDS[code]}'${josa(CODE_WORDS[code], j)}`)
    .replace(TOOL_RE, (_, tool, j) => `「${TOOLS[tool].label}」${josa(TOOLS[tool].label, j)}`)
    .replace(KEY_AFTER_RE, '$1')
    .replace(KEY_RE, (_, key, j) => KEY_WORDS[key] + josa(KEY_WORDS[key], j))
    .replace(/\[((?:'[^']*'(?:,\s*)?)+)\]/g, (_, inner) => inner.replace(/'/g, ''))                  // ['S1', 'S2'] → S1, S2
    .replace(SNAKE_RE, (_, j) => '해당 항목' + josa('해당 항목', j))                                    // 그 밖의 내부 이름
    .replace(/^(\s*\|\s*)id(\s*\|)/gim, '$1번호$2');                                                  // 예전 실행의 표 머리
  for (const [re, word] of RETIRED) s = s.replace(re, word);
  return tidyCapsNames(s);
}

/* ───────── 참조 번호와 간단한 마크다운 ───────── */

const REF_RE = /\b([EAS])(\d{1,3})\b/g;
/** 괄호로 묶은 번호 "(E6, E21)", "(A1)" */
const REF_GROUP_RE = /\s*\(\s*([EA]\d{1,3}(?:\s*[,·]\s*[EA]\d{1,3})*)\s*\)/g;

const evRef = (id, key, ctx) => html`<button type="button" class="ref ref-ev" key=${key} title="근거 자료 열기"
  onClick=${ev => { ev.stopPropagation(); ctx.onEvidence && ctx.onEvidence(id); }}>${id}</button>`;

function refs(part, pi, ctx, out) {
  let last = 0, m;
  REF_RE.lastIndex = 0;
  while ((m = REF_RE.exec(part))) {
    if (m.index > last) out.push(part.slice(last, m.index));
    const id = m[1] + m[2];
    if (m[1] === 'E') out.push(evRef(id, pi + ':' + m.index, ctx));
    else if (m[1] === 'A' && ctx.assumptionById?.[id]) {
      const a = ctx.assumptionById[id];
      out.push(html`<span class="ref ref-asm" key=${pi + ':' + m.index} title=${a.statement}>${a.label}</span>`);
    } else out.push(id);
    last = m.index + m[0].length;
  }
  if (last < part.length) out.push(part.slice(last));
}

/** 한 줄 안의 굵게·코드·참조 번호를 화면 요소로. ctx: { onEvidence(id), assumptionById } */
export function inline(text, ctx = {}) {
  const out = [];
  const parts = String(text ?? '').split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
  parts.forEach((part, pi) => {
    if (!part) return;
    if (part.startsWith('**')) { out.push(html`<strong key=${'b' + pi}>${inline(part.slice(2, -2), ctx)}</strong>`); return; }
    if (part.startsWith('`')) { out.push(html`<span class="mono" key=${'c' + pi}>${part.slice(1, -1)}</span>`); return; }
    let last = 0, g;
    REF_GROUP_RE.lastIndex = 0;
    while ((g = REF_GROUP_RE.exec(part))) {
      const ids = g[1].split(/\s*[,·]\s*/), before = part.slice(last, g.index);
      let tail = '';
      if (ids.every(id => id[0] === 'E')) {
        // 근거 번호 묶음: 괄호·쉼표 없이 번호 표식만 나란히. 바로 앞 낱말과 바로 뒤의 마침표·쉼표는 표식과 한 덩어리로 둔다
        // (줄이 '. 순매도로…'처럼 문장부호로, 또는 표식 하나로 시작하지 않게). 앞 낱말에 번호 표기가 있으면 붙이지 않는다.
        const w = /[^\s([{]{1,16}$/.exec(before);
        const lead = w && !/\b[EAS]\d{1,3}\b/.test(w[0]) ? w[0] : '';
        const head = lead ? before.slice(0, before.length - lead.length) : before;
        if (head) refs(head, `${pi}.${last}`, ctx, out);
        tail = (/^[.,;:!?)\]」』]+/.exec(part.slice(g.index + g[0].length)) || [''])[0];
        const group = html`<span class="ref-group" key=${`${pi}g${g.index}`}>${ids.map((id, k) => evRef(id, k, ctx))}</span>`;
        out.push(lead || tail ? html`<span class="ref-tail" key=${`${pi}t${g.index}`}>${lead}${group}${tail}</span>` : group);
      } else {
        // "옵션 미사용(A5)"처럼 가정 이름 바로 뒤에 붙은 번호는 이름이 겹치므로 뺀다. 그 밖에는 원문대로(번호는 가정 이름 표식으로).
        const a = ids.length === 1 ? ctx.assumptionById?.[ids[0]] : null;
        const name = String(a?.label || '').replace(/…$/, '');
        if (name && before.trimEnd().endsWith(name)) { if (before) refs(before, `${pi}.${last}`, ctx, out); }
        else refs(before + g[0], `${pi}.${last}`, ctx, out);
      }
      last = g.index + g[0].length + tail.length;
    }
    if (last < part.length) refs(part.slice(last), `${pi}.${last}`, ctx, out);
  });
  return out;
}

/** 여러 줄 글: 문단, 목록, 표를 화면 요소로 */
export function Rich({ text, ctx, class: cls }) {
  const lines = plain(text).replace(/\r/g, '').split('\n');
  const blocks = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) { i += 1; continue; }
    if (/^\s*\|.*\|\s*$/.test(line)) {                       // 표
      const rows = [];
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) {
        if (!/^\s*\|[\s:|-]+\|\s*$/.test(lines[i])) rows.push(lines[i].trim().slice(1, -1).split('|').map(c => c.trim()));
        i += 1;
      }
      const [head, ...body] = rows;
      blocks.push(html`<div class="table-wrap"><table class="table table-compact">
        <thead><tr>${(head || []).map(c => html`<th>${inline(c, ctx)}</th>`)}</tr></thead>
        <tbody>${body.map(r => html`<tr>${r.map(c => html`<td>${inline(c, ctx)}</td>`)}</tr>`)}</tbody></table></div>`);
      continue;
    }
    if (/^\s*([-*•]|\d+[.)])\s+/.test(line)) {              // 목록
      const items = [];
      const ordered = /^\s*\d+[.)]\s+/.test(line);
      while (i < lines.length && /^\s*([-*•]|\d+[.)])\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*([-*•]|\d+[.)])\s+/, ''));
        i += 1;
      }
      blocks.push(ordered
        ? html`<ol class="rich-list">${items.map(t => html`<li>${inline(t, ctx)}</li>`)}</ol>`
        : html`<ul class="rich-list">${items.map(t => html`<li>${inline(t, ctx)}</li>`)}</ul>`);
      continue;
    }
    const h = /^\s*#{1,4}\s+(.*)$/.exec(line);
    if (h) { blocks.push(html`<p class="rich-h">${inline(h[1], ctx)}</p>`); i += 1; continue; }
    const para = [];
    while (i < lines.length && lines[i].trim() && !/^\s*\|.*\|\s*$/.test(lines[i]) && !/^\s*([-*•]|\d+[.)])\s+/.test(lines[i])) {
      para.push(lines[i].trim());
      i += 1;
    }
    blocks.push(html`<p>${inline(para.join(' '), ctx)}</p>`);
  }
  return html`<div class=${'rich ' + (cls || '')}>${blocks}</div>`;
}

/** 문장에 이미 나온 근거 번호를 뺀 나머지(문장 뒤에 덧붙일 것) */
export const restEvidence = (text, ids) => (ids || []).filter(id => !new RegExp(`\\b${id}\\b`).test(text || ''));
