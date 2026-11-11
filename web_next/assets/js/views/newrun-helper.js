// 새 점검 화면의 선정 논리 작성 도우미.
// (1) 선정 메모 형식의 템플릿 4가지: 이유 여섯 개, 숫자 칸은 고칠 수 있다(가정의 점검 기준이 된다).
// (2) 고른 운용사의 '현재 특징': 13F·Form ADV로 코드가 계산한 지금의 수치. '템플릿 숫자에 채우기'로 기준 칸을 반올림해 채운다.
// 템플릿 글은 실제 선정 이유가 아니다. 실제 이유는 담당자의 선정 문서에서 오고, 숫자는 선정 당시 약속받은 기준이어야 한다(화면 문구로 밝힌다).
import { html, cx, useState, useEffect, useRef } from '../lib.js';
import { Icon } from '../ui.js';
import { num, pct, usd, usdExact, quarter, quarterRange, issuerName } from '../format.js';
import * as api from '../api.js';

/** 기준 칸. 같은 키는 템플릿을 바꿔도 값이 이어진다. */
export const FIELDS = {
  posLo: { label: '보유 종목 수 하한', unit: '개', max: 3000 },
  posHi: { label: '보유 종목 수 상한', unit: '개', max: 5000 },
  top10Min: { label: '상위 10종목 비중 하한', unit: '%', max: 100 },
  top10Max: { label: '상위 10종목 비중 상한', unit: '%', max: 100 },
  maxW: { label: '한 종목 비중 상한', unit: '%', max: 100 },
  turn: { label: '연 회전율 상한', unit: '%', max: 400 },
  ageQ: { label: '평균 보유 기간 하한', unit: '분기', max: 12 },
  held8: { label: '2년 넘게 보유한 종목 비중 하한', unit: '%', max: 100 },
  held4: { label: '1년 넘게 보유한 종목 비중 하한', unit: '%', max: 100 },
  aumDrop: { label: '운용자산 1년 감소 한도', unit: '%', max: 100 },
  flowMin: { label: '분기 순매도 한도', unit: '%', max: 100 },
};

/** 템플릿: 선정 메모 형식(이유 여섯 개). {키} 자리가 고칠 수 있는 숫자 칸이다. */
export const TEMPLATES = [
  {
    key: 'growth', name: '집중 성장형', blurb: '소수 종목 · 높은 확신',
    lead: '미국 대형 성장주에 집중 투자하는 위탁운용사로',
    items: [
      '{posLo}~{posHi}개 종목에 집중하는 확신형 포트폴리오',
      '상위 10종목 비중 {top10Min}% 이상: 가장 확신하는 기업에 자금을 모음',
      '한 종목 비중을 {maxW}% 이하로 묶는 집중 위험 관리',
      '연 회전율 {turn}% 이하의 장기 보유',
      '옵션·레버리지를 쓰지 않는 단순한 롱온리 운용',
      '창업자 겸 최고투자책임자가 직접 이끄는 안정적인 운용 인력',
    ],
    defaults: { posLo: 15, posHi: 30, top10Min: 50, maxW: 15, turn: 30 },
  },
  {
    key: 'value', name: '분산 가치형', blurb: '넓은 분산 · 쏠림 제한',
    lead: '저평가된 미국 기업에 폭넓게 분산 투자하는 가치형 위탁운용사로',
    items: [
      '{posLo}~{posHi}개 종목에 분산한 포트폴리오',
      '상위 10종목 비중 {top10Max}% 이하로 특정 종목에 쏠리지 않음',
      '한 종목 비중 {maxW}% 이하',
      '연 회전율 {turn}% 이하의 규율 있는 매매',
      '운용 규모가 안정적임: 규제 기준 운용자산이 1년 사이 {aumDrop}% 넘게 줄지 않음',
      '내재가치를 따지는 일관된 리서치 절차와 매도 원칙',
    ],
    defaults: { posLo: 60, posHi: 120, top10Max: 35, maxW: 5, turn: 40, aumDrop: 25 },
  },
  {
    key: 'quality', name: '퀄리티 장기 보유형', blurb: '우량 기업 · 긴 보유 기간',
    lead: '경쟁 우위가 뚜렷한 우량 기업을 오래 보유하는 위탁운용사로',
    items: [
      '{posLo}~{posHi}개 우량 기업에 집중',
      '평균 보유 기간 {ageQ}분기 이상(보유액 가중)',
      '2년 넘게 보유해 온 종목의 비중 {held8}% 이상',
      '연 회전율 {turn}% 이하',
      '옵션·파생상품을 쓰지 않는 롱온리 운용',
      '규제·법률 이슈가 없는 깨끗한 이력',
    ],
    defaults: { posLo: 20, posHi: 40, ageQ: 8, held8: 60, turn: 20 },
  },
  {
    key: 'consumer', name: '글로벌 소비재 집중형', blurb: '브랜드 기업 · 초장기 보유',
    lead: '세계적인 소비재·브랜드 기업에 집중 투자하는 위탁운용사로',
    items: [
      '{posLo}~{posHi}개 글로벌 소비재·브랜드 기업에 집중',
      '상위 10종목 비중 {top10Min}% 이상',
      '연 회전율 {turn}% 이하의 초장기 보유',
      '1년 넘게 보유해 온 종목의 비중 {held4}% 이상',
      '분기 순매도가 보유액의 {flowMin}%를 넘지 않는 안정적인 운용',
      '미국 밖 상장 기업까지 같은 원칙으로 고르는 일관된 투자 철학',
    ],
    defaults: { posLo: 20, posHi: 40, top10Min: 50, turn: 15, held4: 80, flowMin: 10 },
    note: '13F에는 미국에서 거래되는 증권만 나옵니다. 해외 상장 주식이 많은 운용사는 공시 수치가 포트폴리오의 일부만 보여 줍니다.',
  },
];
export const tplOf = key => TEMPLATES.find(t => t.key === key) || TEMPLATES[0];
const fieldsOf = t => [...new Set(t.items.flatMap(s => [...s.matchAll(/\{(\w+)\}/g)].map(m => m[1])))];
const valueOf = (t, values, k) => (values?.[k] ?? t.defaults[k] ?? '');
const parts = s => s.split(/(\{\w+\})/).filter(Boolean).map(p => (/^\{\w+\}$/.test(p) ? { field: p.slice(1, -1) } : p));

/** 템플릿 → 선정 논리 글(텍스트 칸에 넣는 글) */
export function memoText(t, values, managerShort) {
  const who = managerShort || '이 운용사';
  const fill = s => s.replace(/\{(\w+)\}/g, (_, k) => String(valueOf(t, values, k)));
  return [`${who}는 ${t.lead} 선정되었다. 선정 사유는 다음과 같다.`, ...t.items.map((s, i) => `(${i + 1}) ${fill(s)}`)].join('\n');
}

/* ───────── 현재 특징 → 기준 칸(반올림한 기준) ───────── */
const down5 = x => Math.floor(x / 5) * 5;
const up5 = x => Math.ceil(x / 5) * 5;

/** 공시로 본 지금 수치를 기준다운 숫자로 반올림: 19개 → 15~25개, 87.9% → 80% 이상, 20.0% → 25% 이하 */
export function criteriaFrom(p) {
  const m = p?.metrics || {};
  const out = {};
  const n = m.n_equity_positions?.value;
  if (Number.isFinite(n) && n > 0) {
    const step = n >= 60 ? 10 : 5;
    let lo = Math.max(1, Math.floor((n * 0.8) / step) * step), hi = Math.ceil((n * 1.25) / step) * step;
    if (lo >= n) lo = Math.max(1, lo - step);
    if (hi <= n) hi += step;
    Object.assign(out, { posLo: lo, posHi: hi });
  }
  const t10 = m.top10_weight?.value;
  if (Number.isFinite(t10)) Object.assign(out, { top10Min: Math.max(5, down5(t10 * 100 - 5)), top10Max: Math.min(100, up5(t10 * 100 + 5)) });
  const mw = m.max_issuer_weight?.value;
  if (Number.isFinite(mw)) out.maxW = Math.min(100, Math.max(5, up5(mw * 100 + 1)));
  const tt = m.turnover_ttm?.value;
  if (Number.isFinite(tt)) out.turn = Math.max(5, up5(tt * 100 + 2.5));
  const age = m.holding_age?.value;
  if (Number.isFinite(age) && age > 0) out.ageQ = Math.max(1, Math.min(12, Math.floor(age * 0.8)));
  const h8 = m.holding_age?.held_8q_share, h4 = m.holding_age?.held_4q_share;
  if (Number.isFinite(h8)) out.held8 = Math.max(5, down5(h8 * 100 - 5));
  if (Number.isFinite(h4)) out.held4 = Math.max(5, down5(h4 * 100 - 5));
  const flows = (m.net_flow || []).map(f => f.value).filter(Number.isFinite);
  if (flows.length) out.flowMin = Math.min(100, Math.max(5, up5(Math.max(0, -Math.min(...flows) * 100) + 2.5)));
  return out;
}

/* ───────── 현재 특징 불러오기(계산 중이면 진행 정도를 보이며 다시 묻는다) ───────── */
const profiles = new Map();              // 후보 키 → { status, data, progress, error }

function useProfile(manager) {
  const key = manager?.cik ? `${manager.cik}:${manager.crd || ''}` : null;
  const [state, setState] = useState(() => (key && profiles.get(key)) || { status: 'idle' });
  const timer = useRef(0), ctrl = useRef(null);
  useEffect(() => {
    setState((key && profiles.get(key)) || { status: 'idle' });
    return () => { clearTimeout(timer.current); ctrl.current?.abort(); };
  }, [key]);
  const save = s => { if (key) profiles.set(key, s); setState(s); };
  const load = () => {
    if (!key) return;
    clearTimeout(timer.current); ctrl.current?.abort();
    const c = ctrl.current = new AbortController();
    const step = () => api.managerProfile(manager.cik, manager.crd, { signal: c.signal }).then(body => {
      if (c.signal.aborted) return;
      if (body?.status === 'pending') {
        save({ status: 'loading', progress: body.progress });
        timer.current = setTimeout(step, 1500);
      } else save({ status: 'ready', data: body });
    }).catch(e => {
      if (e?.name === 'AbortError') return;
      save({ status: 'error', error: typeof e?.status === 'number' && e.message ? e.message : 'SEC 공시 서버에서 자료를 가져오지 못했습니다.' });
    });
    save({ status: 'loading', progress: null });
    step();
  };
  return [state, load];
}

function ProfileStats({ p }) {
  const m = p.metrics || {}, a = p.adv;
  const flows = m.net_flow || [];
  const cells = [
    { k: '보유 종목 수', v: m.n_equity_positions ? `${num(m.n_equity_positions.value)}개` : null, s: quarter(m.n_equity_positions?.period) },
    { k: '상위 10종목 비중', v: m.top10_weight ? pct(m.top10_weight.value) : null, s: '13F 주식 보유액 기준' },
    { k: '한 종목 최대 비중', v: m.max_issuer_weight ? pct(m.max_issuer_weight.value) : null, s: m.max_issuer_weight ? issuerName(m.max_issuer_weight.issuer) : '' },
    { k: '최근 4개 분기 회전율', v: m.turnover_ttm ? pct(m.turnover_ttm.value) : null,
      s: m.turnover_ttm ? quarterRange(m.turnover_ttm.period_start, m.turnover_ttm.period_end, '~') : '이어지는 다섯 분기가 없어 계산 못 함' },
    { k: '분기 순매매 비율', v: flows.length ? flows.map(f => pct(f.value, { signed: true })).join(' · ') : null,
      s: flows.length ? flows.map(f => quarter(f.period).replace(/^\d{4}년\s*/, '')).join(' · ') + (flows.some(f => f.value < 0) ? ' · 음수는 순매도' : '') : '' },
    { k: '옵션 포지션', v: m.option_rows ? `${num(m.option_rows.value)}건` : null, s: m.option_rows?.value ? '13F에 보고된 옵션 보유' : '13F에 옵션 없음' },
    { k: '평균 보유 기간', v: m.holding_age ? `${num(m.holding_age.value, 1)}분기` : null,
      s: m.holding_age?.held_8q_share != null ? `2년 넘게 보유 ${pct(m.holding_age.held_8q_share, { digits: 0 })}` : m.holding_age ? '보유액 가중' : '',
      title: m.holding_age ? `보유액 가중 평균, 최근 ${num(m.holding_age.quarter_ends)}개 분기말(${quarterRange(m.holding_age.period_start, m.holding_age.period_end, '~')}) 안에서 셈` : undefined },
    { k: '규제 기준 운용자산', v: a?.aum_usd ? usd(a.aum_usd) : null, s: a?.adv_filing_date ? `Form ADV ${a.adv_filing_date} 제출분` : '', title: a?.aum_usd ? usdExact(a.aum_usd) : undefined },
    { k: '계좌 · 직원', v: a?.accounts ? `계좌 ${num(a.accounts)}개` : a?.employees ? `직원 ${num(a.employees)}명` : null,
      s: [a?.accounts && a?.employees ? `직원 ${num(a.employees)}명` : '', a?.employees_investment ? `투자 인력 ${num(a.employees_investment)}명` : '']
        .filter(Boolean).join(' · ') || (a ? 'Form ADV Item 5' : '') },
  ];
  return html`<dl class="th-stats">${cells.map(c => html`
    <div class="th-stat" key=${c.k}><dt>${c.k}</dt><dd class=${cx('num', c.v == null && 'is-na')} title=${c.title}>${c.v ?? '공시에 없음'}</dd>
      ${c.s && html`<dd class="th-stat-sub">${c.s}</dd>`}</div>`)}</dl>`;
}

function ProfilePanel({ manager, state, onLoad, onFill, fillable }) {
  const name = manager ? issuerName(manager.name) || manager.name : '';
  if (!manager?.cik) {
    return html`
      <div class="th-prof is-idle">
        <span class="th-prof-icon"><${Icon} name="chart" size=${16} /></span>
        <div class="th-prof-copy"><b>공시로 현재 특징 보기</b><p>위에서 운용사를 고르면 13F와 Form ADV로 계산한 지금의 특징을 볼 수 있습니다.</p></div>
        <button type="button" class="btn btn-sm" disabled title="운용사를 먼저 고르십시오">공시로 현재 특징 보기</button>
      </div>`;
  }
  if (state.status === 'idle') {
    return html`
      <div class="th-prof is-idle">
        <span class="th-prof-icon"><${Icon} name="chart" size=${16} /></span>
        <div class="th-prof-copy"><b>${name}의 지금 모습</b><p>13F 보유내역과 Form ADV로 종목 수, 집중도, 회전율, 보유 기간을 계산합니다.</p></div>
        <button type="button" class="btn btn-sm" onClick=${onLoad}><${Icon} name="chart" size=${14} />공시로 현재 특징 보기</button>
      </div>`;
  }
  if (state.status === 'loading') {
    const pg = state.progress;
    const share = pg && pg.total ? Math.max(0.06, pg.done / pg.total) : 0.06;
    return html`
      <div class="th-prof" aria-busy="true">
        <div class="th-prof-head"><b>현재 특징 계산 중</b><span class="faint">${pg?.total ? `13F ${num(pg.total)}개 분기 중 ${num(pg.done)}개 읽음` : '13F 공시 목록을 확인하는 중'}</span></div>
        <div class="th-bar" role="progressbar" aria-label="현재 특징 계산" aria-valuemin="0" aria-valuemax=${pg?.total || 1} aria-valuenow=${pg?.done || 0}>
          <span style=${`width:${Math.round(share * 100)}%`}></span></div>
        <p class="th-prof-wait">처음 보는 운용사는 최근 13개 분기 보유내역을 읽느라 20초쯤 걸릴 수 있습니다. 다른 칸을 먼저 채워도 됩니다.</p>
      </div>`;
  }
  if (state.status === 'error') {
    return html`
      <div class="th-prof is-idle tone-bad">
        <span class="th-prof-icon"><${Icon} name="alert" size=${16} /></span>
        <div class="th-prof-copy"><b>현재 특징을 불러오지 못했습니다</b><p>${state.error}</p></div>
        <button type="button" class="btn btn-sm" onClick=${onLoad}><${Icon} name="refresh" size=${14} />다시 시도</button>
      </div>`;
  }
  const p = state.data;
  return html`
    <section class="th-prof" aria-label="공시로 본 현재 특징">
      <div class="th-prof-head">
        <b>현재 특징 · 공시 기준</b>
        <span class="faint">13F ${quarter(p.period)}${p.adv?.adv_filing_date ? ` · Form ADV ${p.adv.adv_filing_date}` : ''}</span>
      </div>
      <${ProfileStats} p=${p} />
      <div class="th-prof-foot">
        <p>지금 공시에 보이는 특징입니다. 13F는 운용사 전체 계좌를 합친 자료이고, 선정 당시 약속받은 기준이 아닙니다.</p>
        <button type="button" class="btn btn-sm" onClick=${onFill} disabled=${!fillable}><${Icon} name="arrowDown" size=${14} />템플릿 숫자에 채우기</button>
      </div>
    </section>`;
}

function NumberSlot({ k, value, filled, onChange }) {
  const f = FIELDS[k];
  const v = String(value ?? '');
  return html`<input class=${cx('th-num', filled && 'is-filled')} type="text" inputmode="numeric" maxlength="4" value=${v}
    aria-label=${`${f.label}(${f.unit})`} title=${filled ? '공시 수치로 채운 값입니다. 선정 당시 기준으로 고쳐 주십시오.' : `${f.label}(${f.unit})`}
    style=${`width:${Math.max(2, v.length) + 1.6}ch`}
    onInput=${e => { const d = e.target.value.replace(/\D/g, '').slice(0, 4); e.target.value = d; onChange(k, d); }}
    onBlur=${e => { const d = Number(e.target.value); if (!e.target.value || !(d > 0)) onChange(k, null); else if (d > f.max) onChange(k, String(f.max)); }} />`;
}

/**
 * props: manager(고른 후보 또는 null), state({ tpl, values, filled }), setState(patch),
 *        hasThesis(텍스트 칸에 글이 있는지), onInsert(text, mode: 'replace' | 'append'), onClose
 */
export function ThesisHelper({ id, manager, state, setState, hasThesis, onInsert, onClose }) {
  const t = tplOf(state.tpl);
  const [prof, loadProf] = useProfile(manager);
  const [ask, setAsk] = useState(false);              // 이미 쓴 글이 있을 때 바꿀지 덧붙일지 묻는 중
  const [fillNote, setFillNote] = useState(null);
  const short = manager ? issuerName(manager.name) || manager.name : '';
  const keys = fieldsOf(t);
  const setVal = (k, v) => {
    setState({ values: { ...state.values, [k]: v == null ? undefined : Number(v) || v }, filled: (state.filled || []).filter(x => x !== k) });
    setFillNote(null);
  };
  const fill = () => {
    const got = criteriaFrom(prof.data);
    const used = keys.filter(k => got[k] != null);
    const missed = keys.filter(k => got[k] == null);
    setState({ values: { ...state.values, ...Object.fromEntries(used.map(k => [k, got[k]])) }, filled: used });
    const opts = prof.data?.metrics?.option_rows?.value || 0;
    const mentionsNoOptions = t.items.some(s => s.includes('옵션'));
    setFillNote({
      used: used.length, missed: missed.map(k => FIELDS[k].label),
      options: mentionsNoOptions && opts > 0 ? opts : 0,
    });
  };
  const text = memoText(t, state.values, short);
  const insert = mode => { onInsert(text, mode); setAsk(false); };

  return html`
    <section class="th" id=${id} aria-label="선정 논리 작성 도우미">
      <header class="th-head">
        <span class="th-head-icon"><${Icon} name="pencil" size=${15} /></span>
        <div class="th-head-copy">
          <h3>작성 도우미</h3>
          <p>선정 메모의 형식만 잡아 드립니다. <b>실제 선정 이유는 선정 문서에서 옮기고, 숫자는 선정 당시 약속받은 기준으로</b> 고쳐 주십시오.</p>
        </div>
        <button type="button" class="btn btn-ghost btn-sm th-close" onClick=${onClose} aria-label="작성 도우미 닫기"><${Icon} name="x" size=${15} /></button>
      </header>

      <div class="th-tpls" role="radiogroup" aria-label="템플릿 유형">
        ${TEMPLATES.map(x => html`
          <button type="button" role="radio" aria-checked=${x.key === t.key ? 'true' : 'false'} key=${x.key}
            class=${cx('th-tpl', x.key === t.key && 'is-on')} onClick=${() => { setState({ tpl: x.key }); setFillNote(null); }}>
            <b>${x.name}</b><span>${x.blurb}</span></button>`)}
      </div>

      <${ProfilePanel} manager=${manager} state=${prof} onLoad=${loadProf} onFill=${fill} fillable=${prof.status === 'ready'} />
      ${fillNote && html`
        <div class="th-filled notice tone-warn" role="status">
          <${Icon} name="info" />
          <div>
            <p><b>현재 공시 수치를 반올림해 기준 ${num(fillNote.used)}칸을 채웠습니다.</b> 지금 수치로 정한 기준은 지금 상태를 통과하므로 앞으로의 변화만 잡아냅니다. 선정 당시 약속받은 기준과 다르면 고쳐 주십시오.</p>
            ${fillNote.missed.length > 0 && html`<p class="th-filled-sub">공시로 계산하지 못해 그대로 둔 칸: ${fillNote.missed.join(', ')}</p>`}
            ${fillNote.options > 0 && html`<p class="th-filled-sub">현재 13F에 옵션 포지션이 ${num(fillNote.options)}건 있습니다. 선정 당시 '옵션 미사용'을 약속받았다면 그 문장은 그대로 두십시오.</p>`}
          </div>
        </div>`}

      <div class="th-memo" aria-label="선정 메모 미리 보기">
        <p class="th-memo-lead"><span class="th-memo-who">${short || '이 운용사'}</span>는 ${t.lead} 선정되었다. 선정 사유는 다음과 같다.</p>
        <ol>
          ${t.items.map((s, i) => html`<li key=${t.key + i}><span class="th-memo-n num">(${i + 1})</span><span>
            ${parts(s).map(p => (typeof p === 'string' ? p : html`<${NumberSlot} k=${p.field} value=${valueOf(t, state.values, p.field)}
              filled=${(state.filled || []).includes(p.field)} onChange=${setVal} />`))}</span></li>`)}
        </ol>
        <p class="th-memo-hint"><${Icon} name="pencil" size=${12} />네모 칸의 숫자는 고칠 수 있고, 점검할 때 공시로 재는 기준이 됩니다. 숫자가 없는 이유는 운용사 면담에서 물을 추가 질의가 됩니다.</p>
        ${t.note && html`<p class="th-memo-hint"><${Icon} name="info" size=${12} />${t.note}</p>`}
      </div>

      <footer class="th-foot">
        ${ask ? html`
          <div class="th-ask" role="group" aria-label="이미 쓴 선정 논리 처리">
            <span>이미 쓴 선정 논리가 있습니다.</span>
            <button type="button" class="btn btn-sm" onClick=${() => insert('replace')}>바꾸기</button>
            <button type="button" class="btn btn-sm" onClick=${() => insert('append')}>아래에 덧붙이기</button>
            <button type="button" class="btn btn-ghost btn-sm" onClick=${() => setAsk(false)}>취소</button>
          </div>` : html`
          <span class="th-foot-note">넣은 뒤에도 텍스트 칸에서 자유롭게 고칠 수 있습니다.</span>
          <button type="button" class="btn btn-sm th-insert" onClick=${() => (hasThesis ? setAsk(true) : insert('replace'))}>
            <${Icon} name="arrowDown" size=${14} />선정 논리에 넣기</button>`}
      </footer>
    </section>`;
}
