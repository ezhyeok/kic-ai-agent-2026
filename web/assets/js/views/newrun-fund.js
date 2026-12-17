// 새 점검 화면의 펀드 찾기(콤보박스, 펀드·ETF 모드). SEC 투자회사 시리즈·클래스 목록에서 이름·티커로 찾아 고른다(/api/funds/search).
// 운용사 찾기(newrun-picker.js)와 같은 규칙: 입력칸 role=combobox, 목록 role=listbox, 강조한 후보는 aria-activedescendant.
// 키: ↑ ↓ 이동, Enter 선택, Esc 닫기. 모양은 운용사 찾기의 mgr-* 스타일을 그대로 쓴다. 입력칸의 Enter 는 양식을 내지 않는다
// (펀드 모드는 펀드만 골라도 양식이 채워지므로, 고른 뒤 Enter 를 한 번 더 눌러도 점검이 시작되지 않게).
import { html, cx, useState, useEffect, useRef, useMemo, useCallback } from '../lib.js';
import { Icon } from '../ui.js';
import { num, issuerFull } from '../format.js';
import * as api from '../api.js';
import { onEnter } from './newrun-picker.js';

const DEBOUNCE_MS = 250;
const QMIN = 2, QMAX = 60;
const results = new Map();               // 검색어(소문자) → 응답. 다른 화면에 다녀와도 남는다

/** 화면에 보일 펀드 이름: 시리즈 이름에서 등록상표 표시를 떼고("State Street(R) SPDR(R) …" → "State Street SPDR …"),
 *  대문자로만 적힌 이름은 읽기 좋게("INVESCO EQUALLY-WEIGHTED S&P 500 FUND" → "Invesco Equally-Weighted S&P 500 Fund") */
export const fundName = c => issuerFull(c?.name || '') || '';
const tickersOf = c => (c?.tickers || []).filter(Boolean);

/** Enter 로 바로 고를 첫 후보의 시리즈 ID(없으면 null). 찾는 티커의 펀드가 목록에 없다는 안내(notice)와 함께 이름만 비슷한 다른
 *  펀드(레버리지 상품 등)를 보여 줄 때는 미리 강조하지 않는다: 담당자가 읽고 고른다. 안내가 있어도 첫 후보가 그 안내가 권하는
 *  대안이면(hint: SPY 대신 볼 수 있는 IVV) 강조한다. */
export const firstPick = (res, items) => (res?.notice && !items?.[0]?.hint ? null : items?.[0]?.series_id || null);
const optId = (base, c) => `${base}-opt-${String(c.series_id).replace(/[^\w-]/g, '-')}`;

/** 점검 대상으로 보낼 값: 친 티커와 같은 클래스 → 클래스가 하나면 그 클래스 → ETF 클래스 → 시리즈 ID.
 *  N-PORT 수익률은 클래스마다 달라(보수가 다르다) 어느 클래스로 볼지 정해 보낸다. */
export function fundTarget(c, q = '') {
  const t = String(q || '').trim().toUpperCase();
  const classes = (c?.classes || []).filter(x => x && x.ticker);
  // 친 티커 → 지수 이름으로 고른 클래스(예: 'S&P 500' 으로 찾은 Vanguard 500 Index Fund 의 VOO) → 하나뿐인 클래스 → ETF 클래스
  const pick = classes.find(x => x.ticker.toUpperCase() === t) || classes.find(x => c.hint_ticker && x.ticker === c.hint_ticker)
    || (classes.length === 1 ? classes[0] : null) || classes.find(x => /\bETF\b/i.test(x.name || '')) || null;
  return pick ? { fund: pick.ticker, ticker: pick.ticker, className: pick.name || '' } : { fund: c?.series_id || '', ticker: null, className: '' };
}

/** 고른 펀드를 한 줄로 확인: 시리즈 ID · 등록 법인 · 볼 클래스(티커) */
export function FundSelectedLine({ c, target, id }) {
  if (!c) return null;
  const facts = [`시리즈 ID ${c.series_id}`];
  if (c.registrant_name) facts.push(`등록 법인 ${issuerFull(c.registrant_name)}${c.registrant_cik ? `(CIK ${c.registrant_cik})` : ''}`);
  if (target?.ticker) facts.push(`수익률은 ${target.className ? `${target.className}(${target.ticker})` : target.ticker} 기준`);
  else if ((c.classes || []).length > 1) facts.push(`클래스 ${num(c.classes.length)}개 중 첫 클래스 기준`);
  return html`
    <p class="mgr-confirm" id=${id}>
      <${Icon} name="shieldCheck" size=${15} />
      <span><b>SEC 투자회사 목록에서 확인한 펀드</b>${facts.map(f => html`<span class="mgr-confirm-fact">${f}</span>`)}</span>
    </p>`;
}

/** 검색어 낱말이 시작되는 자리를 굵게(티커와 이름 모두) */
function highlight(name, q) {
  const words = String(q || '').toLowerCase().split(/\s+/).map(w => w.replace(/[^a-z0-9&]/g, '')).filter(Boolean);
  const marks = [];
  for (const w of words) {
    const m = new RegExp(`(^|[^a-z0-9])(${w.replace(/[&]/g, '\\&')})`, 'i').exec(name);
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

/** 공개 N-PORT 공시 이력이 짧은 후보(예: 새 시리즈로 바뀐 QQQ): 최근 1년 비교가 어렵다는 한 줄 */
const historyNote = h => (h && h.short && isFinite(h.filings)
  ? (h.filings ? `공개 공시 ${num(h.filings)}건(첫 제출 ${h.first_filed}) · 최근 1년 비교가 어렵습니다` : '아직 공개된 N-PORT 공시가 없습니다')
  : null);

function Option({ c, id, q, active, onHover, onChoose }) {
  // 친 글과 같은 티커를 앞에(예: 'VUG' 를 치면 여러 클래스 가운데 VUG 가 먼저 보인다)
  const t = String(q || '').trim().toUpperCase();
  const rank = x => (x.toUpperCase() === t || x === c.hint_ticker ? 0 : t && x.toUpperCase().startsWith(t) ? 1 : 2);
  const tickers = tickersOf(c).slice().sort((a, b) => rank(a) - rank(b));
  const shown = tickers.slice(0, 3);
  const meta = [issuerFull(c.registrant_name || ''), c.series_id, (c.classes || []).length > 1 ? `클래스 ${num(c.classes.length)}개` : null].filter(Boolean);
  const note = historyNote(c.history);
  return html`
    <div role="option" id=${id} aria-selected=${active ? 'true' : 'false'} class=${cx('mgr-opt', active && 'is-active')}
      onMouseMove=${onHover} onClick=${onChoose}>
      <span class="mgr-mono" aria-hidden="true"><${Icon} name="layers" size=${16} /></span>
      <span class="mgr-opt-main">
        <span class="fund-name-row"><span class="mgr-opt-name">${highlight(fundName(c), q)}</span>${c.hint && html`<span class="fund-hint">${c.hint}</span>`}</span>
        ${meta.length > 0 && html`<span class="mgr-opt-meta">${meta.map(m => html`<span>${m}</span>`)}</span>`}
        ${note && html`<span class="fund-history"><${Icon} name="clock" size=${12} />${note}</span>`}
      </span>
      <span class="mgr-opt-side fund-tickers">
        ${shown.map(t => html`<span class="fund-ticker">${highlight(t, q)}</span>`)}
        ${tickers.length > shown.length && html`<span class="mgr-when">외 ${num(tickers.length - shown.length)}개</span>`}
      </span>
    </div>`;
}

/**
 * props: id, text(입력칸 글), selected(고른 후보 또는 null), onText(글), onSelect(후보), onBlur, invalid, describedBy, source('sec'|'fixture')
 */
export function FundPicker({ id = 'nr-fund', text, selected, onText, onSelect, onBlur, invalid, describedBy, source = 'sec' }) {
  const [open, setOpen] = useState(false);
  const [activeKey, setActiveKey] = useState(null);
  const [res, setRes] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const timer = useRef(0), ctrl = useRef(null), inputRef = useRef(null);
  const listId = `${id}-list`;
  const q = text.trim();
  const isSelectedText = Boolean(selected) && fundName(selected) === text;
  const mode = isSelectedText ? 'selected' : !q ? 'empty' : q.length < QMIN ? 'short' : q.length > QMAX ? 'long' : 'search';
  const cacheKey = `${source}:${q.toLowerCase()}`;

  const run = useCallback(async query => {
    ctrl.current?.abort();
    const c = ctrl.current = new AbortController();
    try {
      const body = await api.searchFunds(query, { signal: c.signal, source });
      if (c.signal.aborted) return;
      results.set(`${source}:${query.toLowerCase()}`, body);
      setRes(body); setError(null); setLoading(false);
    } catch (e) {
      if (e?.name === 'AbortError') return;
      setError(typeof e?.status === 'number' && e.message ? e.message : '검색 서버에 연결하지 못했습니다.');
      setLoading(false);
    }
  }, [source]);

  // 글이 바뀌면 잠시 기다렸다 찾는다(같은 검색어는 기억해 둔 응답을 바로 쓴다)
  useEffect(() => {
    clearTimeout(timer.current);
    if (mode !== 'search') { ctrl.current?.abort(); setLoading(false); setError(null); return undefined; }
    const hit = results.get(cacheKey);
    if (hit) { setRes(hit); setError(null); setLoading(false); return undefined; }
    setLoading(true);
    timer.current = setTimeout(() => run(q), DEBOUNCE_MS);
    return () => clearTimeout(timer.current);
  }, [q, mode, source]);
  useEffect(() => () => { clearTimeout(timer.current); ctrl.current?.abort(); }, []);

  const items = useMemo(() => (mode === 'search' && res && !error ? (res.candidates || []) : []), [mode, res, error]);
  const activeIndex = items.findIndex(c => c.series_id === activeKey);
  // 목록이 바뀌면 첫 후보를 강조한다(Enter 로 바로 고른다). 안내가 붙은 결과(찾는 티커의 펀드가 없어 다른 펀드를 보여 줄 때)에서는
  // 강조하지 않는다: 안내를 읽고 직접 고른다.
  useEffect(() => { if (activeIndex < 0) setActiveKey(firstPick(mode === 'search' ? res : null, items)); }, [items]);
  useEffect(() => {
    if (!open || activeIndex < 0) return;
    document.getElementById(optId(id, items[activeIndex]))?.scrollIntoView({ block: 'nearest' });
  }, [activeKey, open]);

  const notice = mode === 'search' && res && !error && res.notice ? res.notice : null;   // 예: SPY 는 N-PORT 를 내지 않음(대안 ETF 안내)
  const message = (() => {
    if (mode === 'empty') return { icon: 'search', text: '펀드 이름, 티커, 지수 이름으로 찾습니다.', sub: '예: VOO, QQQ, S&P 500, 나스닥100, Vanguard Growth' };
    if (mode === 'short') return { icon: 'search', text: '두 글자 이상 입력하면 SEC 투자회사 목록에서 찾습니다.' };
    if (mode === 'long') return { icon: 'alert', text: `검색어는 ${QMAX}자 이하로 줄여 주십시오.` };
    if (mode !== 'search') return null;
    if (error) return { icon: 'alert', tone: 'bad', text: error, sub: '티커나 시리즈 ID를 그대로 적어 두면 점검을 시작할 때 서버가 다시 찾습니다.' };
    if (res && !items.length && !notice) return { icon: 'search', text: `‘${q}’와 맞는 펀드를 찾지 못했습니다.`, sub: '티커(예: VOO)나 공식 영문 이름의 앞부분, 지수 이름(예: S&P 500)으로 찾아 보십시오.' };
    return null;
  })();
  const showSkeleton = mode === 'search' && loading && !res && !error;
  const hasList = items.length > 0;
  const popup = open && (hasList || message || notice || showSkeleton);
  const live = mode === 'search' ? (loading && !res ? '찾는 중' : error ? error : res ? (items.length ? `펀드 후보 ${items.length}개` : '맞는 펀드가 없습니다') : '') : '';

  const choose = c => { if (c) { onSelect(c, q); setOpen(false); } };
  const move = dir => {
    if (!items.length) return;
    const i = activeIndex < 0 ? (dir > 0 ? 0 : items.length - 1) : (activeIndex + dir + items.length) % items.length;
    setActiveKey(items[i].series_id);
  };
  const onKeyDown = e => {
    if (e.isComposing) return;                              // 한글 조합 중에는 키를 가로채지 않는다
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      if (!open) { setOpen(true); return; }
      move(e.key === 'ArrowDown' ? 1 : -1);
    } else if (e.key === 'Enter') {
      if (onEnter(e, { open, hasList, activeIndex }) === 'choose') choose(items[activeIndex]);
    } else if (e.key === 'Escape') {
      if (open) { e.preventDefault(); setOpen(false); }
    } else if (e.key === 'Tab') {
      setOpen(false);
    }
  };
  const clear = () => { onText(''); setRes(null); setError(null); inputRef.current?.focus(); setOpen(true); };
  const lead = isSelectedText ? html`<${Icon} name="check" size=${17} />`
    : loading && mode === 'search' ? html`<span class="mgr-spin"></span>` : html`<${Icon} name="search" size=${17} />`;

  return html`
    <div class=${cx('mgr', popup && 'is-open', isSelectedText && 'is-selected', invalid && 'is-invalid')}>
      <div class="mgr-field">
        <span class="mgr-lead" aria-hidden="true">${lead}</span>
        <input ref=${inputRef} id=${id} class="input mgr-input" type="text" role="combobox" aria-autocomplete="list"
          aria-expanded=${popup && hasList ? 'true' : 'false'} aria-controls=${listId}
          aria-activedescendant=${popup && activeIndex >= 0 ? optId(id, items[activeIndex]) : undefined}
          aria-invalid=${invalid ? 'true' : undefined} aria-describedby=${describedBy}
          autocomplete="off" autocapitalize="off" spellcheck=${false} maxlength="120"
          placeholder=${source === 'fixture' ? '예: SINV, Sample Innovation' : '예: VOO, QQQ, 나스닥100, Vanguard Growth'} value=${text}
          onInput=${e => { onText(e.target.value); setOpen(true); }}
          onFocus=${() => {
            setOpen(true);
            if (window.matchMedia('(max-width: 720px)').matches) setTimeout(() => inputRef.current?.scrollIntoView({ block: 'start', behavior: 'smooth' }), 60);
          }} onClick=${() => { if (!open) setOpen(true); }}
          onBlur=${() => { setOpen(false); onBlur && onBlur(); }} onKeyDown=${onKeyDown} />
        ${text && html`<button type="button" class="mgr-clear" aria-label="펀드 지우기" title="지우기"
          onMouseDown=${e => e.preventDefault()} onClick=${clear}><${Icon} name="x" size=${15} /></button>`}
      </div>
      ${popup && html`
        <div class="mgr-pop" onMouseDown=${e => e.preventDefault()}>
          ${loading && res && html`<div class="mgr-progress" aria-hidden="true"></div>`}
          ${notice && html`<div class="mgr-msg tone-info fund-notice" role="note"><${Icon} name="info" size=${16} /><div><p>${notice}</p></div></div>`}
          ${hasList && html`
            <div id=${listId} role="listbox" aria-label="펀드 후보" class="mgr-list">
              <div role="group" aria-labelledby=${`${listId}-g`}>
                <div class="mgr-group" id=${`${listId}-g`} role="presentation"><span>${res?.alias ? `‘${res.alias}’ 대표 추종 ETF와 이름이 맞는 펀드` : 'N-PORT를 내는 등록 펀드·ETF'}</span><span class="mgr-group-n num">${num(items.length)}</span></div>
                ${items.map(c => html`<${Option} key=${c.series_id} c=${c} id=${optId(id, c)} q=${q}
                  active=${c.series_id === activeKey} onHover=${() => activeKey !== c.series_id && setActiveKey(c.series_id)} onChoose=${() => choose(c)} />`)}
              </div>
            </div>`}
          ${showSkeleton && html`
            <div class="mgr-skel" aria-hidden="true">
              ${[0, 1, 2].map(i => html`<div class="mgr-skel-row" key=${i}><span class="skeleton mgr-skel-mono"></span>
                <span class="mgr-skel-lines"><span class="skeleton" style=${`width:${[58, 46, 52][i]}%;height:13px`}></span>
                <span class="skeleton" style=${`width:${[38, 50, 30][i]}%;height:11px`}></span></span></div>`)}
              <p class="mgr-skel-cap">SEC 투자회사 목록에서 찾는 중</p>
            </div>`}
          ${message && !hasList && html`
            <div class=${cx('mgr-msg', message.tone && 'tone-' + message.tone)}>
              <${Icon} name=${message.icon} size=${16} />
              <div><p>${message.text}</p>${message.sub && html`<p class="mgr-msg-sub">${message.sub}</p>`}</div>
            </div>`}
          <div class="mgr-foot">
            <span>${source === 'fixture' ? '개발용 가상 펀드 목록' : 'SEC 투자회사 시리즈·클래스 목록'}</span>
            <span class="mgr-keys" aria-hidden="true"><kbd>↑</kbd><kbd>↓</kbd> 이동 <kbd>Enter</kbd> 선택 <kbd>Esc</kbd> 닫기</span>
          </div>
        </div>`}
      <div class="sr-only" aria-live="polite">${live}</div>
    </div>`;
}
