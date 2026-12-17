// 새 점검 화면의 운용사 찾기(콤보박스). SEC EDGAR 법인과 IAPD 자문사를 이름으로 찾아 고른다. 비어 있으면 최근 점검한 운용사를 보여 준다.
// 접근성: ARIA combobox(목록 팝업) 규칙을 따른다. 입력칸 role=combobox, 목록 role=listbox, 강조한 후보는 aria-activedescendant.
// 키: ↑ ↓ 이동, Enter 선택, Esc 닫기. 13F 보유내역이 없는 법인은 보이되 고를 수 없다. 입력칸의 Enter 는 양식을 내지 않는다.
// Enter 로 바로 고를 후보는 서버가 이 이름을 법인 하나로 정했을 때만 미리 강조한다(resolution resolved, diligent/resolve.py). 이름이
// 맞는 법인이 여럿이면 강조하지 않고, Enter 를 누르면 골라 달라고 알린다.
// 서버는 첫 응답을 로컬 색인으로 바로 주고 13F 확인은 뒤에서 한다('확인 중'). 확인이 끝나 다시 받은 응답에서도 이미 보인 후보의
// 자리는 그대로 둔다(keepOrder). 글을 더 치면 지난 요청은 바로 끊는다.
import { html, cx, useState, useEffect, useRef, useMemo, useCallback } from '../lib.js';
import { Icon } from '../ui.js';
import { RECOMMENDATION, MANAGER_STATUS, MANAGER_GROUP, REGISTRATION } from '../labels.js';
import { num, usd, usdExact, quarter, issuerFull, dateOnly } from '../format.js';
import * as api from '../api.js';

const DEBOUNCE_MS = 180;
const QMIN = 2, QMAX = 60;
const POLL_MS = 800, POLLS = 10;         // 서버가 '확인 중'이라고 하면 잠시 뒤 다시 묻는다(서버는 기억해 둔 것으로 바로 답한다)
const results = new Map();               // 검색어(소문자) → 응답. 다른 화면에 다녀와도 남는다
let recent = null;                       // 최근 점검한 운용사(처음 펼칠 때 한 번 받는다)

/** 후보에 있는 묶음을 정한 순서로(13F 제출 법인 → SEC 등록 자문사 → 그 밖, 모르는 묶음은 뒤에) */
const groupOrder = cs => {
  const seen = [...new Set(cs.map(c => c.group))], known = Object.keys(MANAGER_GROUP);
  return [...known.filter(g => seen.includes(g)), ...seen.filter(g => !known.includes(g))];
};

/** 같은 검색어를 다시 물어 받은 응답(확인 중이던 13F 상태가 채워진 것)에서 이미 보인 후보의 순서를 지킨다. 새로 온 후보는 자기
 *  묶음의 끝에 붙인다. 서버가 13F 제출 법인 색인으로 묶어 준 응답(후보마다 group)끼리만 맞춘다. 예전 방식 응답은 서버 순서 그대로. */
export function keepOrder(prev, next) {
  const a = prev?.candidates, b = next?.candidates;
  if (!a?.length || !b?.length || String(prev.query || '').toLowerCase() !== String(next.query || '').toLowerCase()) return next;
  if (!a.every(c => c.group) || !b.every(c => c.group)) return next;
  const at = new Map(a.map((c, i) => [c.key, i]));
  const candidates = groupOrder(b).flatMap(g => {
    const mine = b.filter(c => c.group === g);
    return [...mine.filter(c => at.has(c.key)).sort((x, y) => at.get(x.key) - at.get(y.key)), ...mine.filter(c => !at.has(c.key))];
  });
  return { ...next, candidates };
}

/** 검색어 비교용(대소문자·겹친 빈칸 무시). 서버 응답의 query 는 겹친 빈칸만 줄인 검색어다(diligent/search.py _query_text). */
const normQuery = s => String(s || '').split(/\s+/).filter(Boolean).join(' ').toLowerCase();

/** 이 응답이 지금 입력칸의 검색어로 받은 것인지. 글을 고친 뒤 새 응답이 오기 전(0.2~0.4초)에는 지난 검색어의 후보가 보이므로,
 *  그동안에는 후보를 고를 수 없게 한다(빠르게 Enter 를 눌러 엉뚱한 법인을 고르지 않게). */
export function freshFor(res, q) {
  return Boolean(res) && normQuery(res.query) === normQuery(q);
}

/** 지금 고를 수 있는 후보인지: 13F 보유내역이 있고(selectable), 지금 검색어로 받은 응답의 후보다(stale 이 아니다).
 *  byCrd(계좌 파일 점검): 보유내역은 올린 파일에서 읽으므로 13F 가 없어도 되고, 등록 자료를 읽을 CRD 번호가 있으면 고를 수 있다. */
export const pickable = (c, stale = false, byCrd = false) => Boolean(byCrd ? c?.crd : c?.selectable) && !stale;
/** 계좌 파일 점검에서 후보 아래에 적는 한 줄(고를 수 없는 까닭) */
const NO_CRD_LINE = 'SEC 등록 투자자문사 번호(CRD)가 없어 운용사 단위 자료를 읽을 수 없습니다';

/** 후보 묶음: 13F 제출 법인 → SEC 등록 자문사 → 그 밖(서버의 group). 예전 방식 응답이면 고를 수 있는지·확인 중인지로 묶는다. */
export function candidateGroups(cs) {
  if (cs.length && cs.every(c => c.group)) {
    return groupOrder(cs).map(g => ({ id: g, label: MANAGER_GROUP[g] || g, items: cs.filter(c => c.group === g) }));
  }
  return [
    { id: 'ok', label: '13F를 내는 운용사', items: cs.filter(c => c.selectable) },
    { id: 'wait', label: '13F 제출 여부 확인 중', items: cs.filter(c => !c.selectable && c.status === 'pending') },
    { id: 'no', label: '공시로 점검할 수 없는 법인', items: cs.filter(c => !c.selectable && c.status !== 'pending') },
  ].filter(g => g.items.length);
}

/** 목록 아래 한 줄: 자료 출처, 또는 서버가 예전 방식으로 찾은 까닭(notice) */
function footLine(mode, res) {
  if (mode === 'recent') return '이 서버에서 점검한 기록';
  if (res?.notice === 'filer_index_building') return '13F 제출 법인 목록을 준비하는 중이라 이름 검색 결과로 보여 줍니다';
  if (res?.notice === 'filer_index_unavailable') return '13F 제출 법인 목록을 받지 못해 이름 검색 결과로 보여 줍니다 — 짧은 검색어에서는 운용사가 빠질 수 있습니다';
  const ranked = (res?.candidates || []).some(c => c.group);
  if (res?.sources?.edgar === 'error') return ranked ? 'EDGAR 이름 검색에 실패해 개인·일반 회사는 빠졌을 수 있습니다' : 'EDGAR 검색에 실패해 IAPD 결과만 보여 줍니다';
  if (res?.sources?.iapd === 'error') return 'IAPD 검색에 실패해 EDGAR 결과만 보여 줍니다';
  return ranked ? 'SEC EDGAR · Form ADV' : 'SEC EDGAR · IAPD';
}

// 법인 형태는 공시에 어떻게 적혀 있든 이렇게 적는다(마침표는 공시 그대로: "INC." → "Inc.", "L.P." → "L.P.")
const LEGAL_FORM = { CORP: 'Corp', INC: 'Inc', CO: 'Co', LTD: 'Ltd', LLC: 'LLC', LP: 'LP', LLP: 'LLP', LLLP: 'LLLP', PLC: 'plc',
  NV: 'NV', SA: 'SA', AG: 'AG', BV: 'BV', GMBH: 'GmbH', PTE: 'Pte', PTY: 'Pty' };
// 대문자로 두는 약칭(운용사·기관 이름에 자주 나오는 것). 모음이 없는 2~4글자 낱말(KKR, FMR, NPS, DWS)은 여기 없어도 약칭으로 본다
const ACRONYMS = new Set(['AQR', 'PIMCO', 'UBS', 'GIC', 'KIC', 'ETF', 'USA', 'US', 'UK', 'BNY', 'GMO', 'AEW', 'ING', 'AIG', 'AXA',
  'CIBC', 'TIAA', 'USAA', 'APG', 'ABN', 'AMRO', 'BMO', 'MUFG', 'IFM', 'QIC', 'PSP', 'REIT', 'SEI', 'ADIA', 'LSV', 'II', 'III', 'IV']);
// 모음이 없어도 약칭이 아닌 낱말(줄임말·호칭)
const NOT_ACRONYM = new Set(['ST', 'MT', 'FT', 'DR', 'MR', 'MRS', 'MS', 'JR', 'SR', 'GRP', 'MGMT', 'SVCS', 'FD', 'FDS', 'TR', 'CL', 'BK',
  'MFG', 'NTL', 'CTR', 'BLDG', 'VS', 'MC', 'WM']);
const SMALL_WORDS = new Set(['OF', 'AND', 'THE', 'FOR']);
// 회사가 낱말 가운데를 대문자로 적는 이름(공시가 대문자로만, 또는 첫 글자만 크게 적었을 때 바로잡는다)
const STYLED = { BLACKROCK: 'BlackRock', DOUBLELINE: 'DoubleLine', ALLIANCEBERNSTEIN: 'AllianceBernstein', PROSHARES: 'ProShares',
  WISDOMTREE: 'WisdomTree' };
const capWord = w => w[0].toUpperCase() + w.slice(1).toLowerCase();

/** 낱말 하나의 대소문자(문장부호를 뗀 글자 부분). mixed: 공시가 이미 대소문자를 섞어 적은 이름 */
function nameWord(w, first, mixed) {
  const up = w.toUpperCase();
  if (/^[A-Za-z](\.[A-Za-z])+$/.test(w)) return up;                              // 점으로 끊은 머리글자: L.P, L.L.C, N.V
  if (!/^[A-Za-z]+$/.test(w)) return w;                                          // 숫자·기호가 섞인 낱말(C&T, 3M)은 그대로
  if (LEGAL_FORM[up] && !first) return LEGAL_FORM[up];
  if (ACRONYMS.has(up)) return up;
  if (STYLED[up] && (w === up || w === capWord(w))) return STYLED[up];
  if (w.length >= 2 && w.length <= 4 && !/[AEIOUY]/.test(up) && !NOT_ACRONYM.has(up)) return up;
  if (w === up && w.length >= 3 && w.length <= 4 && !/[AEIOU]/.test(up)) return capWord(w);   // Y 가 모음인 낱말: SKY → Sky
  // 대소문자를 섞어 적은 이름 안에 대문자로만 남은 낱말("VANGUARD ASSET MANAGEMENT, Ltd", "Korea Investment CORP")
  if (mixed && w === up && SMALL_WORDS.has(up)) return first ? capWord(w) : w.toLowerCase();
  if (mixed && w === up && w.length >= 4) return capWord(w);
  return w;
}

/** 법인 이름을 읽기 쉬운 대소문자로: "AQR CAPITAL MANAGEMENT LLC" → "AQR Capital Management LLC", "Korea Investment CORP" →
 *  "Korea Investment Corp", "PIMCO HIGH INCOME FUND" → "PIMCO High Income Fund". 법인 형태는 Corp·Inc·Ltd·LLC·LP·LLP 로,
 *  약칭(AQR, KKR, FMR, PIMCO, UBS, GIC, NPS, ETF, USA 등과 모음이 없는 2~4글자 낱말)은 대문자로 둔다. */
export function legalCase(raw) {
  const text = String(raw ?? '').replace(/\s*\\[A-Za-z]{1,4}\\?\s*$/, '');           // EDGAR 이름 끝의 설립지 표시 "\\DE\\"
  const mixed = /[a-z]/.test(text);
  return issuerFull(text).split(' ').map((tok, i) => {
    const [, pre, mid, post] = /^([^A-Za-z0-9]*)(.*?)([^A-Za-z0-9]*)$/.exec(tok);
    if (!mid) return tok;
    // 줄표·빗금으로 이은 낱말(Accel-KKR, Wellington-Altus)은 조각마다 본다
    return pre + mid.split(/([-\/])/).map((part, k) => (k % 2 ? part : nameWord(part, i === 0 && k === 0, mixed))).join('') + post;
  }).join(' ');
}

/** 화면에 보일 법인 이름: 공식 이름을 읽기 쉬운 대소문자로("AKRE CAPITAL MANAGEMENT LLC" → "Akre Capital Management LLC") */
export const managerName = c => legalCase(c?.name || '') || '';

const LEGAL = new Set(['llc', 'lp', 'llp', 'inc', 'inc.', 'corp', 'co', 'co.', 'ltd', 'l.p.', 'l.l.c.', 'plc', '&', 'and', 'the', 'of']);
function monogram(name) {
  const words = String(name || '').replace(/[,()]/g, ' ').split(/\s+/).filter(w => w && !LEGAL.has(w.toLowerCase()));
  return (words.slice(0, 2).map(w => w[0]).join('') || '?').toUpperCase();
}

/** 이름 비교용(대소문자·문장부호·끝의 법인 형태 무시) */
export function sameName(a, b) {
  const n = s => String(s || '').toLowerCase().replace(/[.,'’]/g, '').replace(/\s+/g, ' ').trim()
    .replace(/(\s(llc|inc|lp|llp|corp|co|ltd|plc|incorporated|corporation|company|limited))+$/, '');
  return Boolean(n(a)) && n(a) === n(b);
}

/** "운용자산 118.2억 달러, 2026-06 기준" 에 쓰는 기준 달 */
const month = d => (d ? String(d).slice(0, 7) : '');

/** 후보 한 줄의 보조 정보: CIK · CRD · 13F N건 · 최근 YYYY년 N분기 · (오른쪽에 13F 보고액을 보일 때) 운용자산 */
export function metaParts(c) {
  const out = [];
  if (c.cik) out.push(`CIK ${c.cik}`);
  if (c.crd) out.push(`CRD ${c.crd}`);
  if (c.filings_13f) out.push(`13F ${num(c.filings_13f)}건${c.filings_13f_complete === false ? ' 이상' : ''}`);
  if (c.latest_13f_period) out.push(`최근 ${quarter(c.latest_13f_period)}`);
  if (c.value_13f_usd && c.aum_usd) out.push(`운용자산 ${usd(c.aum_usd)}`);
  return out;
}

/** 후보 오른쪽에 보일 규모: 최근 13F 보고 총액(법인마다 같은 기준이라 견줄 수 있다), 없으면 규제 기준 운용자산. 둘 다 없으면 null */
export function sizeOf(c) {
  if (c?.value_13f_usd) return { kind: '13f', value: c.value_13f_usd, label: `13F 보고액${c.latest_13f_period ? `, ${quarter(c.latest_13f_period)}` : ''}` };
  if (c?.aum_usd) return { kind: 'aum', value: c.aum_usd, label: `운용자산${c.aum_date ? `, ${month(c.aum_date)} 기준` : ''}` };
  return null;
}

/** Enter 로 바로 고를 후보의 key(없으면 null). 서버가 이 이름을 법인 하나로 정했고(resolution resolved) 그 후보를 지금 고를 수 있을
 *  때만이다. 이름이 맞는 법인이 여럿이거나(ambiguous) 맞는 13F 제출 법인이 없으면(none: 오래된 13F 만 있는 법인 등) 미리 강조하지
 *  않는다. 담당자가 13F 규모를 보고 직접 고른다. */
export function autoPick(res, flat, stale = false, byCrd = false) {
  const r = res?.resolution;
  if (stale || r?.status !== 'resolved' || !r.candidate) return null;
  const c = (flat || []).find(x => x.key === r.candidate.key) || null;
  return pickable(c, false, byCrd) ? c.key : null;
}

/** 콤보박스 입력칸의 Enter. 양식 제출은 언제나 막는다(후보를 고른 뒤 목록이 닫힌 채로 한 번 더 눌러도 점검이 시작되지 않게).
 *  반환: 'choose'(강조한 후보를 고른다) | 'ask'(목록은 있는데 강조한 후보가 없다: 골라 달라고 알린다) | null(할 일 없음) */
export function onEnter(e, { open, hasList, stale = false, activeIndex }) {
  e.preventDefault();
  if (!open || !hasList || stale) return null;
  return activeIndex >= 0 ? 'choose' : 'ask';
}

/** 목록 위에 보일 한 줄(없으면 null): 이름이 맞는 법인이 13F 를 내지 않는 까닭(서버의 resolution.reason), Enter 를 눌렀는데 고를
 *  후보가 정해지지 않았을 때(asked)의 안내. 문장은 서버가 준다(diligent/resolve.py 의 MESSAGES). */
export function listNote(res, asked = false) {
  const r = res?.resolution;
  // 맞는 이름이 없어 서버가 철자가 비슷한 이름으로 찾았다(예: Blakrock → BlackRock)
  if (res?.spelling?.used) return `‘${res.spelling.typed}’와 맞는 이름이 없어 철자가 비슷한 이름(${legalCase(res.spelling.used)})으로 찾은 결과입니다.`;
  if (!r) return null;
  if (r.status === 'none' && r.reason && !res.pending) return r.message || null;
  if (!asked) return null;
  if (r.status === 'resolved') return '13F 제출 여부를 확인하고 있습니다. 잠시 뒤 다시 눌러 주십시오.';
  return r.message || null;
}

/** 후보 아래 한 줄 설명(고를 수 없거나 주의가 필요할 때) */
export function statusLine(c) {
  if (c.status === 'stale' && c.latest_13f_period) return `최근 13F가 ${quarter(c.latest_13f_period)}입니다 — 지금의 운용과 다를 수 있습니다`;
  return MANAGER_STATUS[c.status]?.line || '';
}

/** 검색어 낱말이 시작되는 자리를 굵게 */
function highlight(name, q) {
  const words = String(q || '').toLowerCase().split(/\s+/).map(w => w.replace(/[^a-z0-9&]/g, '')).filter(Boolean);
  const marks = [];
  for (const w of words) {
    const re = new RegExp(`(^|[^a-z0-9])(${w.replace(/[&]/g, '\\&')})`, 'i');
    const m = re.exec(name);
    if (m) marks.push([m.index + m[1].length, m.index + m[1].length + w.length]);
  }
  if (!marks.length) return name;
  marks.sort((a, b) => a[0] - b[0]);
  const out = [];
  let at = 0;
  for (const [s, e] of marks) {
    if (s < at) continue;
    if (s > at) out.push(name.slice(at, s));
    out.push(html`<mark>${name.slice(s, e)}</mark>`);
    at = e;
  }
  if (at < name.length) out.push(name.slice(at));
  return out;
}

const optId = (base, c) => `${base}-opt-${String(c.key).replace(/[^\w-]/g, '-')}`;

const aumTitle = c => `규제 기준 운용자산(Form ADV Item 5.F) ${usdExact(c.aum_usd)}${c.aum_date ? ` · ${c.aum_date} 제출분` : ''}`;

function Option({ c, id, q, active, stale, byCrd, onHover, onChoose }) {
  const st = MANAGER_STATUS[c.status] || MANAGER_STATUS.pending;
  const rec = c.recommendation && RECOMMENDATION[c.recommendation];   // 최근 점검한 운용사(권고가 있다)
  // 확인 중은 묶음 이름과 돌아가는 표시로 충분하다. 계좌 파일 점검에서는 13F 가 있는지가 아니라 CRD 가 있는지만 적는다
  const why = byCrd ? (c.crd ? '' : NO_CRD_LINE) : rec || c.status === 'pending' ? '' : statusLine(c);
  const meta = rec ? [c.cik && `CIK ${c.cik}`, c.crd && `CRD ${c.crd}`, c.aum_usd && `운용자산 ${usd(c.aum_usd)}`].filter(Boolean) : metaParts(c);
  if (c.alias) meta.push(`다른 이름 ${/[가-힣]/.test(c.alias) ? c.alias : legalCase(c.alias)}`);
  const ok = pickable(c, stale, byCrd);
  const size = rec ? null : sizeOf(c);
  return html`
    <div role="option" id=${id} aria-selected=${active ? 'true' : 'false'} aria-disabled=${ok ? undefined : 'true'}
      class=${cx('mgr-opt', active && 'is-active', !ok && 'is-disabled', stale && 'is-stale')}
      onMouseMove=${onHover} onClick=${onChoose}>
      <span class="mgr-mono" aria-hidden="true">${c.status === 'pending' ? html`<span class="mgr-spin mgr-spin-sm"></span>` : monogram(managerName(c))}</span>
      <span class="mgr-opt-main">
        <span class="mgr-opt-name">${highlight(managerName(c), q)}</span>
        ${meta.length > 0 && html`<span class="mgr-opt-meta">${meta.map(m => html`<span>${m}</span>`)}</span>`}
        ${why && html`<span class=${cx('mgr-opt-why', 'tone-' + (byCrd ? 'neutral' : st.tone))}>${why}</span>`}
      </span>
      <span class="mgr-opt-side">
        ${rec ? html`
          <span class=${cx('chip', 'tone-' + rec.tone)} title="가장 최근 점검의 권고"><span class="dot"></span>${rec.label}</span>
          ${c.reviewed_at && html`<span class="mgr-when">${dateOnly(c.reviewed_at)} 점검${c.reviews > 1 ? ` · ${num(c.reviews)}회` : ''}</span>`}`
        : size ? html`<span class="mgr-aum" title=${size.kind === '13f' ? `최근 13F 보고 총액 ${usdExact(size.value)}` : aumTitle(c)}>
            <b>${usd(size.value)}</b><span>${size.label}</span></span>` : null}
      </span>
    </div>`;
}

/** 고른 법인을 한 줄로 확인: "SEC EDGAR·IAPD에서 확인 · CIK … · CRD … · 13F N건, 최근 … · 운용자산 …" */
export function SelectedLine({ c, id, byCrd = false }) {
  if (!c) return null;
  const warn = !byCrd && (c.status === 'stale' || c.status === 'unverified');   // 계좌 파일 점검은 13F 를 읽지 않으니 13F 가 오래됐다고 알리지 않는다
  const facts = [];
  if (c.cik) facts.push(`CIK ${c.cik}`);
  if (c.crd) facts.push(`CRD ${c.crd}`);
  if (c.registration && REGISTRATION[c.registration]) facts.push(REGISTRATION[c.registration]);
  if (c.filings_13f) facts.push(`13F ${num(c.filings_13f)}건${c.filings_13f_complete === false ? ' 이상' : ''}${c.latest_13f_period ? `, 최근 ${quarter(c.latest_13f_period)}` : ''}`);
  if (c.value_13f_usd) facts.push(`13F 보고액 ${usd(c.value_13f_usd)}`);
  if (c.aum_usd) facts.push(`운용자산 ${usd(c.aum_usd)}${c.aum_date ? `(${month(c.aum_date)} 기준)` : ''}`);
  return html`
    <p class=${cx('mgr-confirm', warn && 'is-warn')} id=${id}>
      <${Icon} name=${warn ? 'alert' : 'shieldCheck'} size=${15} />
      <span><b>${warn ? statusLine(c) : c.crd ? (c.cik ? 'SEC EDGAR와 IAPD에서 확인한 법인' : 'IAPD에서 확인한 등록 투자자문사') : 'SEC EDGAR에서 확인한 법인'}</b>${facts.map(f => html`<span class="mgr-confirm-fact">${f}</span>`)}</span>
    </p>`;
}

/**
 * props: id, text(입력칸 글), selected(고른 후보 또는 null), onText(글), onSelect(후보), onResults(응답: 이름만 적고 고르지 않은 경우 검사용),
 *        onBlur(입력칸을 떠날 때: 검사 문구를 보이게), invalid, describedBy, searchable(false 면 찾지 않고 글만 받는다),
 *        byCrd(계좌 파일 점검: 13F 가 없어도 CRD 번호가 있는 법인을 고를 수 있다)
 */
export function ManagerPicker({ id = 'nr-manager', text, selected, onText, onSelect, onResults, onBlur, invalid, describedBy, searchable = true, byCrd = false }) {
  const [open, setOpen] = useState(false);
  const [activeKey, setActiveKey] = useState(null);
  const [res, setRes] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [sugs, setSugs] = useState(recent);
  const [asked, setAsked] = useState(false);          // Enter 를 눌렀는데 고를 후보가 정해지지 않았다(목록 위에 알린다)
  const timer = useRef(0), ctrl = useRef(null), polls = useRef(0), listRef = useRef(null), inputRef = useRef(null);
  const userKey = useRef(null);                       // 담당자가 ↑ ↓ 나 마우스로 직접 강조한 후보(검색어가 바뀌면 지운다)
  const listId = `${id}-list`;
  const q = text.trim();
  const isSelectedText = Boolean(selected) && managerName(selected) === text;
  const mode = !searchable ? 'off' : isSelectedText ? 'selected' : !q ? 'recent' : q.length < QMIN ? 'short' : q.length > QMAX ? 'long' : 'search';

  const loadRecent = useCallback(() => {
    if (recent) return;
    api.managerSuggestions().then(b => { recent = Array.isArray(b?.suggestions) ? b.suggestions : []; setSugs(recent); })
      .catch(() => { recent = []; setSugs(recent); });
  }, []);

  const run = useCallback(async query => {
    ctrl.current?.abort();
    const c = ctrl.current = new AbortController();
    try {
      const got = await api.searchManagers(query, { signal: c.signal });
      if (c.signal.aborted) return;
      const body = keepOrder(results.get(query.toLowerCase()), got);   // 확인이 끝나 다시 받아도 보이던 후보는 제자리에
      results.set(query.toLowerCase(), body);
      setRes(body); setError(null); setLoading(false);
      onResults && onResults(body);
      if (body.pending && polls.current < POLLS) {
        polls.current += 1;
        timer.current = setTimeout(() => run(query), POLL_MS);
      }
    } catch (e) {
      if (e?.name === 'AbortError') return;
      setError(typeof e?.status === 'number' && e.message ? e.message : '검색 서버에 연결하지 못했습니다.');
      setLoading(false);
    }
  }, [onResults]);

  // 글이 바뀌면 잠시 기다렸다 찾는다(같은 검색어는 기억해 둔 응답을 바로 쓴다). 지난 글의 요청은 바로 끊어, 늦게 온 응답이
  // 새 글의 목록을 덮거나 빠르게 칠 때 요청이 줄 서지 않게 한다.
  useEffect(() => {
    clearTimeout(timer.current);
    ctrl.current?.abort();
    if (mode !== 'search') { setLoading(false); setError(null); return undefined; }
    const hit = results.get(q.toLowerCase());
    polls.current = 0;
    if (hit) { setRes(hit); setError(null); onResults && onResults(hit); }
    if (hit && !hit.pending) { setLoading(false); return undefined; }
    setLoading(true);
    timer.current = setTimeout(() => run(q), hit ? POLL_MS : DEBOUNCE_MS);
    return () => clearTimeout(timer.current);
  }, [q, mode]);
  useEffect(() => () => { clearTimeout(timer.current); ctrl.current?.abort(); }, []);

  const groups = useMemo(() => {
    if (mode === 'recent') return sugs?.length ? [{ id: 'recent', label: '최근 점검한 운용사', items: sugs }] : [];
    if (mode !== 'search' || !res || error) return [];
    return candidateGroups(res.candidates || []);
  }, [mode, sugs, res, error]);
  const flat = useMemo(() => groups.flatMap(g => g.items), [groups]);
  // 지난 검색어의 응답이 아직 보이는 동안(글을 고친 직후 새 응답이 오기 전): 목록은 그대로 두되 고를 수 없게 한다
  const stale = mode === 'search' && Boolean(res) && !freshFor(res, q);
  const activeIndex = stale ? -1 : flat.findIndex(c => c.key === activeKey);

  // 목록이 바뀌면 Enter 로 바로 고를 후보를 강조한다: 서버가 이 이름을 법인 하나로 정했을 때만(autoPick). 담당자가 직접 강조한
  // 후보가 목록에 남아 있으면 그대로 둔다. 지난 검색어의 응답이면 아무것도 강조하지 않는다.
  useEffect(() => { userKey.current = null; setAsked(false); }, [q]);
  useEffect(() => {
    if (stale) { if (activeKey !== null) setActiveKey(null); return; }
    if (userKey.current && flat.some(c => c.key === userKey.current)) { if (activeKey !== userKey.current) setActiveKey(userKey.current); return; }
    const key = mode === 'search' ? autoPick(res, flat, false, byCrd) : null;
    if (key !== activeKey) setActiveKey(key);
  }, [flat, stale, res]);
  useEffect(() => {
    if (!open || activeIndex < 0) return;
    document.getElementById(optId(id, flat[activeIndex]))?.scrollIntoView({ block: 'nearest' });
  }, [activeKey, open]);

  const message = (() => {
    if (mode === 'short') return { icon: 'search', text: '두 글자 이상 입력하면 SEC EDGAR와 IAPD에서 찾습니다.' };
    if (mode === 'long') return { icon: 'alert', text: `검색어는 ${QMAX}자 이하로 줄여 주십시오.` };
    if (mode !== 'search') return null;
    if (error) return { icon: 'alert', tone: 'bad', text: error, sub: '이름을 그대로 적어 두면 점검을 시작할 때 에이전트가 직접 찾습니다.' };
    if (res?.notice === 'english') return { icon: 'info', text: '영문 이름으로 찾아 주십시오. SEC 공시는 영문 이름만 씁니다.', sub: '한글 이름은 국민연금, 블랙록처럼 널리 알려진 일부 기관만 찾습니다. 영문 예: Akre, Dodge & Cox, Gardner Russo' };
    if (!res) return null;
    if (!res.candidates?.length && !res.pending) return { icon: 'search', text: `‘${q}’와 맞는 운용사를 찾지 못했습니다.`, sub: '공식 영문 이름의 앞부분으로 찾아 보십시오. 예: Dodge & Cox → dodge' };
    return null;
  })();
  const showSkeleton = mode === 'search' && loading && !res && !error;
  const hasList = groups.length > 0;
  const popup = open && (hasList || message || showSkeleton);
  const note = mode === 'search' && hasList && !stale ? listNote(res, asked) : null;

  const live = mode === 'search'
    ? ((loading && !res) || stale ? '찾는 중' : error ? error : res ? (res.candidates?.length ? `후보 ${res.candidates.length}곳, 고를 수 있는 운용사 ${res.candidates.filter(c => pickable(c, false, byCrd)).length}곳${note ? `. ${note}` : ''}` : '맞는 운용사가 없습니다') : '')
    : mode === 'recent' && open && sugs?.length ? `최근 점검한 운용사 ${sugs.length}곳` : '';

  const choose = c => {
    if (!c || !pickable(c, stale, byCrd)) return;
    onSelect(c);
    setOpen(false);
  };
  const move = dir => {
    if (!flat.length || stale) return;
    const i = activeIndex < 0 ? (dir > 0 ? 0 : flat.length - 1) : (activeIndex + dir + flat.length) % flat.length;
    userKey.current = flat[i].key;
    setActiveKey(flat[i].key);
  };
  const hover = c => {
    if (stale || activeKey === c.key) return;
    userKey.current = c.key;
    setActiveKey(c.key);
  };
  const onKeyDown = e => {
    if (e.isComposing) return;                              // 한글 조합 중에는 키를 가로채지 않는다
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      if (!open) { setOpen(true); if (mode === 'recent') loadRecent(); return; }
      move(e.key === 'ArrowDown' ? 1 : -1);
    } else if (e.key === 'Enter') {
      // 새 검색어의 후보가 오기 전(stale)에는 지난 후보를 고르지 않는다. 강조한 후보가 없으면 고르지 않고 골라 달라고 알린다
      const todo = onEnter(e, { open, hasList, stale, activeIndex });
      if (todo === 'choose') choose(flat[activeIndex]);
      else if (todo === 'ask') setAsked(true);
    } else if (e.key === 'Escape') {
      if (open) { e.preventDefault(); setOpen(false); }
    } else if (e.key === 'Tab') {
      setOpen(false);
    }
  };
  const clear = () => {
    onText('');
    setRes(null); setError(null);
    inputRef.current?.focus();
    setOpen(true); loadRecent();
  };

  const lead = isSelectedText ? html`<${Icon} name="check" size=${17} />`
    : loading && mode === 'search' ? html`<span class="mgr-spin"></span>` : html`<${Icon} name="search" size=${17} />`;

  return html`
    <div class=${cx('mgr', popup && 'is-open', isSelectedText && 'is-selected', invalid && 'is-invalid')}>
      <div class="mgr-field">
        <span class="mgr-lead" aria-hidden="true">${lead}</span>
        <input ref=${inputRef} id=${id} class="input mgr-input" type="text" role="combobox" aria-autocomplete="list"
          aria-expanded=${popup && hasList ? 'true' : 'false'} aria-controls=${listId}
          aria-activedescendant=${popup && activeIndex >= 0 ? optId(id, flat[activeIndex]) : undefined}
          aria-invalid=${invalid ? 'true' : undefined} aria-describedby=${describedBy}
          autocomplete="off" autocapitalize="off" spellcheck=${false} maxlength="120"
          placeholder=${searchable ? '예: Akre, Dodge & Cox, Polen' : '예: Sample Value Partners'} value=${text}
          onInput=${e => { onText(e.target.value); setOpen(true); if (!e.target.value.trim()) loadRecent(); }}
          onFocus=${() => {
            setOpen(true); loadRecent();
            // 좁은 화면(휴대폰)에서는 입력칸을 위로 올려 키보드가 떠도 후보 목록이 보이게 한다
            if (window.matchMedia('(max-width: 720px)').matches) setTimeout(() => inputRef.current?.scrollIntoView({ block: 'start', behavior: 'smooth' }), 60);
          }} onClick=${() => { if (!open) setOpen(true); }}
          onBlur=${() => { setOpen(false); onBlur && onBlur(); }} onKeyDown=${onKeyDown} />
        ${text && html`<button type="button" class="mgr-clear" aria-label="운용사 지우기" title="지우기"
          onMouseDown=${e => e.preventDefault()} onClick=${clear}><${Icon} name="x" size=${15} /></button>`}
      </div>
      ${popup && html`
        <div class="mgr-pop" onMouseDown=${e => e.preventDefault()}>
          ${(loading || stale) && res && html`<div class="mgr-progress" aria-hidden="true"></div>`}
          ${note && html`<div class="mgr-msg tone-info fund-notice" role="note"><${Icon} name="info" size=${16} /><div><p>${note}</p></div></div>`}
          ${hasList && html`
            <div id=${listId} role="listbox" aria-label="운용사 후보" class="mgr-list" ref=${listRef}>
              ${groups.map(g => html`
                <div role="group" aria-labelledby=${`${listId}-${g.id}`} key=${g.id}>
                  <div class="mgr-group" id=${`${listId}-${g.id}`} role="presentation">
                    <span>${g.label}</span><span class="mgr-group-n num">${num(g.items.length)}</span></div>
                  ${g.items.map(c => html`<${Option} key=${c.key} c=${c} id=${optId(id, c)} q=${mode === 'search' ? q : ''}
                      active=${!stale && c.key === activeKey} stale=${stale} byCrd=${byCrd}
                      onHover=${() => hover(c)} onChoose=${() => choose(c)} />`)}
                </div>`)}
            </div>`}
          ${showSkeleton && html`
            <div class="mgr-skel" aria-hidden="true">
              ${[0, 1, 2].map(i => html`<div class="mgr-skel-row" key=${i}><span class="skeleton mgr-skel-mono"></span>
                <span class="mgr-skel-lines"><span class="skeleton" style=${`width:${[62, 48, 55][i]}%;height:13px`}></span>
                <span class="skeleton" style=${`width:${[40, 52, 34][i]}%;height:11px`}></span></span></div>`)}
              <p class="mgr-skel-cap">SEC EDGAR와 IAPD에서 찾는 중</p>
            </div>`}
          ${message && !hasList && html`
            <div class=${cx('mgr-msg', message.tone && 'tone-' + message.tone)}>
              <${Icon} name=${message.icon} size=${16} />
              <div><p>${message.text}</p>${message.sub && html`<p class="mgr-msg-sub">${message.sub}</p>`}</div>
            </div>`}
          <div class="mgr-foot">
            <span>${footLine(mode, res)}</span>
            <span class="mgr-keys" aria-hidden="true"><kbd>↑</kbd><kbd>↓</kbd> 이동 <kbd>Enter</kbd> 선택 <kbd>Esc</kbd> 닫기</span>
          </div>
        </div>`}
      <div class="sr-only" aria-live="polite">${live}</div>
    </div>`;
}
