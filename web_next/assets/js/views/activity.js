// 조사 과정: 세 에이전트(가정 분해, 조사, 반대 측)와 검증기가 한 일을 시간 순서대로 보여 준다.
// 도구 이름·입력·결과 원자료는 화면에 내보내지 않는다. 도구마다 "무엇을 봤고 무엇이 나왔는지"를 말로 요약한다.
import { html, cx, useState, useEffect, useRef, useMemo } from '../lib.js';
import { Icon, Empty, Segmented } from '../ui.js';
import { Rich, inline, plain } from '../rich.js';
import {
  AGENTS, AGENT_ORDER, PHASES, TOOLS, RECOMMENDATION, DIRECTION, REDTEAM, agentDef, agentName, signalKind,
} from '../labels.js';
import { num, pct, usd, usdCents, quarter, duration, issuerName, isNum, DASH } from '../format.js';
import { signalTitle } from '../model.js';
import { errorText, nudgeText, parseGrounding, failureText } from '../wording.js';
import { evidenceSummary } from './evidence.js';

/* ───────────────────────── 기본 도우미 ───────────────────────── */

const PHASE_AGENT = { decompose: 'decomposer', investigate: 'investigator', redteam: 'redteam', brief: 'investigator' };
const isSubmit = tool => Boolean(TOOLS[tool]?.submit) || String(tool).startsWith('submit_');

/** 시작 후 경과 시각 "1:05" */
const clock = t => (isNum(t) ? `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, '0')}` : '');
const clockTitle = t => (isNum(t) ? `시작 후 ${duration(t)}` : undefined);

/** 요약 한 조각. k: 이름, v: 값, tone: 색(뜻이 있을 때만) */
const fact = (k, v, tone) => ({ k, v, tone });
const safe = fn => { try { return fn(); } catch { return null; } };

const SIGNAL_FIELD = { headline: '제목', why: '중요한 이유', redteam_note: '반대 측 검증 메모' };   // 서버의 새 문구와 같은 이름

/* ───────────────────────── 도구별 요약 ───────────────────────── */

const SEVERITY_RANK = { high: 0, medium: 1, low: 2 };

const periodPair = x => (x?.period_old && x?.period_new ? `${quarter(x.period_old)} → ${quarter(x.period_new)}` : '');
const valid = f => typeof f === 'string' ? Boolean(f) : f && f.v != null && f.v !== '' && f.v !== DASH;

const LOOKUPS = {
  search_manager: {
    icon: 'search',
    detail: it => it.input?.name || '',
    facts(o) {
      const ents = o.edgar_entities || [], firms = o.iapd_firms || [];
      if (!ents.length && !firms.length) return ['이름이 일치하는 법인을 찾지 못했습니다'];
      const filers = ents.filter(e => e.filings_13f > 0);
      const out = [];
      if (!filers.length) out.push('13F를 제출하는 법인 없음');
      else if (ents.length > filers.length) out.push(fact(`후보 ${num(ents.length)}곳 중 13F 제출 법인`, `${num(filers.length)}곳`));
      else out.push(fact('13F 제출 법인', `${num(filers.length)}곳`));
      if (filers.length === 1 && isNum(filers[0].filings_13f)) out.push(fact('13F 공시', `${num(filers[0].filings_13f)}건`));
      out.push(firms.length ? fact('SEC 등록 투자자문사', `${num(firms.length)}곳`) : '등록 투자자문사 없음');
      return out;
    },
  },
  list_quarters: {
    icon: 'list',
    facts(o) {
      const q = (o.quarters || []).filter(x => x.period);
      if (!q.length) return ['제출된 13F 공시가 없습니다'];
      const periods = q.map(x => x.period).sort();
      const latest = q.find(x => x.period === periods.at(-1));
      const amended = q.filter(x => (x.amendments || []).length).length;
      return [
        fact('13F 공시', `${num(q.length)}개 분기`),
        periods.length > 1 ? `${quarter(periods[0])} ~ ${quarter(periods.at(-1))}` : quarter(periods[0]),
        isNum(latest?.filing_lag_days) && fact('최신 분기는 분기 말 뒤', `${num(latest.filing_lag_days)}일 만에 제출`),
        amended ? fact('정정 공시', `${num(amended)}개 분기`) : '정정 공시 없음',
      ];
    },
  },
  compare_quarters: {
    icon: 'split',
    detail: it => periodPair(it.output) || periodPair(it.input),
    facts(o) {
      const out = [
        fact('보유액', pct(o.equity_value_change_pct, { signed: true })),
        fact('순매매', pct(o.net_flow_ratio, { signed: true })),
        fact('회전율 추정', pct(o.annualized_turnover)),
      ];
      if (o.new_positions_count > 0) out.push(fact('신규 편입', `${num(o.new_positions_count)}종목`));
      if (o.exited_positions_count > 0) out.push(fact('전량 매도', `${num(o.exited_positions_count)}종목`));
      if (o.option_rows > 0) out.push(fact('옵션', `${num(o.option_rows)}건`));
      if ((o.split_adjusted_positions || []).length) out.push(fact('주식 분할 보정', `${num(o.split_adjusted_positions.length)}종목`));
      return out;
    },
  },
  position_detail: {
    icon: 'building',
    detail: it => (it.output?.issuer ? issuerName(it.output.issuer) : it.input?.query ? (it.status === 'rejected' ? `“${it.input.query}”` : issuerName(it.input.query)) : ''),
    facts(o) {
      if (o.status === 'new') return ['이번 분기 신규 편입', fact('비중', pct(o.weight_new)), fact('매수', usd(o.value_new_usd))];
      if (o.status === 'exited') return ['이번 분기 전량 매도', fact('직전 비중', pct(o.weight_old)), fact('매도', usd(o.value_old_usd))];
      const out = [];
      if (isNum(o.weight_old) && isNum(o.weight_new)) out.push(fact('비중', `${pct(o.weight_old)} → ${pct(o.weight_new)}`));
      if (isNum(o.shares_old) && isNum(o.shares_new) && o.shares_old > 0) {
        const ch = (o.shares_new - o.shares_old) / o.shares_old;
        out.push(Math.abs(ch) < 0.00005 ? '주식 수 변동 없음' : fact('주식 수', pct(ch, { signed: true })));
      }
      if (isNum(o.trade_effect_usd) && Math.abs(o.trade_effect_usd) >= 1) out.push(fact('매매 효과', usd(o.trade_effect_usd, { signed: true })));
      if (isNum(o.price_effect_usd) && Math.abs(o.price_effect_usd) >= 1) out.push(fact('주가 효과', usd(o.price_effect_usd, { signed: true })));
      if (o.split_adjusted) out.push('주식 분할 보정');
      return out;
    },
  },
  trend: {
    icon: 'activity',
    detail: it => (isNum(it.input?.n_quarters) ? `최근 ${num(it.input.n_quarters)}개 분기` : ''),
    facts(o) {
      const rows = o.rows || [];
      if (!rows.length) return ['비교할 분기가 부족합니다'];
      const sells = rows.filter(r => isNum(r.net_flow_ratio) && r.net_flow_ratio < -0.0005).length;
      const out = [sells ? `${num(rows.length)}개 분기 중 ${num(sells)}개 분기가 순매도` : `${num(rows.length)}개 분기 모두 순매도 없음`];
      const first = rows[0]?.equity_value_usd, last = rows.at(-1)?.equity_value_usd;
      if (rows.length > 1 && isNum(first) && isNum(last)) out.push(fact('보유액', `${usd(first).replace(/ 달러$/, '')} → ${usd(last)}`));
      const opt = rows.filter(r => r.option_rows > 0).length;
      if (opt) out.push(fact('옵션 보유', `${num(opt)}개 분기`));
      return out;
    },
  },
  adviser_profile: {
    icon: 'shield',
    detail: it => issuerName(it.output?.name),
    facts(o) {
      return [
        o.sec_registered ? 'SEC 등록' : fact('SEC 등록', '아님', 'bad'),
        o.adv_disclosures == null ? '징계·분쟁 공시 확인 불가' : o.adv_disclosures ? fact('징계·분쟁 공시', '있음', 'bad') : '징계·분쟁 공시 없음',
        o.adv_filing_date && fact('최근 등록 서류 제출', o.adv_filing_date),
      ];
    },
  },
  evaluate_assumptions: {
    icon: 'scale',
    detail: it => (it.input?.period_new ? `${quarter(it.input.period_new)} 기준` : ''),
    facts(o) {
      const c = { PASS: 0, FAIL: 0, NOT_MEASURABLE: 0 };
      (o.checks || []).forEach(x => { if (x.status in c) c[x.status] += 1; });
      return [
        c.PASS && fact('충족', num(c.PASS), 'good'),
        c.FAIL && fact('이탈', num(c.FAIL), 'bad'),
        c.NOT_MEASURABLE && fact('측정 불가', num(c.NOT_MEASURABLE), 'neutral'),
      ];
    },
  },
  screen_signals: {
    icon: 'flag',
    detail: it => periodPair(it.input),
    facts(o) {
      const sig = o.signals || [];
      if (!sig.length) return ['후보 신호 없음'];
      const kinds = new Map();
      sig.forEach(s => {
        const k = signalKind(s.code) || '그 밖의 신호', cur = kinds.get(k) || { n: 0, rank: 9 };
        kinds.set(k, { n: cur.n + 1, rank: Math.min(cur.rank, SEVERITY_RANK[s.severity_hint] ?? 3) });
      });
      const sorted = [...kinds].sort((a, b) => a[1].rank - b[1].rank || b[1].n - a[1].n);
      const shown = sorted.slice(0, 3), rest = sorted.slice(3).reduce((s, [, v]) => s + v.n, 0);
      return [fact('후보 신호', `${num(sig.length)}건`), ...shown.map(([k, v]) => fact(k, num(v.n))), rest && fact('그 밖', `${num(rest)}건`)];
    },
  },
};

/** 도구 한 번의 호출을 사람이 읽는 제목·요약으로 */
function describeLookup(it, m) {
  const def = LOOKUPS[it.tool] || {};
  let facts = [];
  if (it.status === 'ok') {
    facts = (safe(() => def.facts?.(it.output || {}, it, m)) || []).filter(valid);
    if (!facts.length && it.evidenceId) {                      // 모르는 도구는 근거 화면의 요약을 빌려 쓴다
      facts = (safe(() => evidenceSummary(m.evidence[it.evidenceId], m)) || []).filter(x => typeof x === 'string' && x).slice(0, 4);
    }
  }
  return {
    icon: def.icon || 'database',
    label: TOOLS[it.tool]?.label || '자료 조회',
    detail: safe(() => def.detail?.(it)) || '',
    facts,
  };
}

const countBy = (list, key) => list.reduce((c, x) => (c[x[key]] = (c[x[key]] || 0) + 1, c), {});

/** 제출(가정, 판정, 반대 측 판정, 브리프)을 사람이 읽는 제목·요약으로 */
const SUBMITS = {
  submit_assumptions(it) {
    const list = it.input?.assumptions || [];
    const n = isNum(it.output?.count) ? it.output.count : list.length;
    const measurable = list.filter(a => a.metric !== 'qualitative' && a.operator !== 'none').length;
    return {
      title: n ? `가정 ${num(n)}개 제출` : '가정 제출',
      pass: '형식 검증 통과', passTitle: '지표·비교 방식·기준값이 정해진 형식에 맞는지 코드로 확인했습니다',
      facts: list.length ? [fact('수치로 점검', `${num(measurable)}개`), fact('추가 질의로 확인', `${num(list.length - measurable)}개`)] : [],
    };
  },
  submit_assessment(it) {
    const js = it.input?.judgments || [];
    const c = countBy(js, 'label');
    return {
      title: '신호 판정 제출',
      pass: '인용 근거 검증 통과', passTitle: '모든 후보 신호를 판정했는지, 인용한 근거가 실제로 있는지 코드로 확인했습니다',
      facts: [
        js.length && fact('판정', `${num(js.length)}건`),
        ...Object.keys(DIRECTION).filter(k => c[k]).map(k => fact(DIRECTION[k].label, num(c[k]), DIRECTION[k].tone)),
      ],
    };
  },
  submit_verdicts(it) {
    const c = countBy(it.input?.verdicts || [], 'verdict');
    return {
      title: '반대 측 판정 제출',
      pass: '인용 근거 검증 통과', passTitle: '검토 대상 신호를 모두 다뤘는지, 인용한 근거가 실제로 있는지 코드로 확인했습니다',
      facts: Object.keys(REDTEAM).filter(k => c[k]).map(k => fact(REDTEAM[k].short, num(c[k]), REDTEAM[k].tone)),
    };
  },
  submit_brief(it) {
    const i = it.input || {}, g = it.output?.grounding;
    const rec = RECOMMENDATION[i.overall?.recommendation];
    const out = { title: '브리프 제출', facts: [
      rec && fact('권고', rec.label, rec.tone),
      (i.top_signals || []).length ? fact('남은 신호', `${num(i.top_signals.length)}건`) : null,
      (i.discarded || []).length ? fact('버린 신호', `${num(i.discarded.length)}건`) : null,
      (i.ddq_questions || []).length ? fact('추가 질의', `${num(i.ddq_questions.length)}개`) : null,
    ] };
    if (g && isNum(g.numbers_checked)) {
      const bad = g.numbers_unmatched || 0;
      out.pass = bad ? `숫자 ${num(g.numbers_checked)}개 중 ${num(bad)}개 불일치` : `숫자 ${num(g.numbers_checked)}개 근거와 일치`;
      out.passTone = bad ? 'warn' : 'good';
      out.passTitle = '브리프 문장에 나온 숫자를 근거 자료의 값과 하나씩 코드로 대조했습니다';
    }
    return out;
  },
};
function describeSubmit(it) {
  const d = safe(() => SUBMITS[it.tool]?.(it)) || { title: TOOLS[it.tool]?.label || '제출', facts: [] };
  return { ...d, label: TOOLS[it.tool]?.label || '제출', facts: (d.facts || []).filter(valid) };
}

/* ───────────────────────── 화면용 구조 ───────────────────────── */

/** 모델의 단계별 활동에 화면 전용 정보(재제출 순서, 단계별 집계, 신호 목록)를 덧붙인다 */
function prepare(activity) {
  const phases = [], signals = {}, submits = {};
  let ended = false;
  (activity || []).forEach((p, pi) => {
    if (p.name === 'done') { ended = true; return; }
    const items = (p.items || []).map((it, ii) => {
      const x = { ...it, key: `${pi}-${ii}`, submit: it.kind === 'tool' && isSubmit(it.tool) };
      if (x.submit) {
        const list = (submits[`${it.agent}|${it.tool}`] ||= []);
        x.attempt = list.length + 1;
        list.push(x);
      }
      if (it.kind === 'tool' && it.tool === 'screen_signals') (it.output?.signals || []).forEach(s => { signals[s.id] = s; });
      return x;
    });
    const tools = items.filter(x => x.kind === 'tool');
    phases.push({
      ...p, key: String(pi), items,
      label: p.label || PHASES[p.name]?.label || '준비',
      desc: PHASES[p.name]?.desc || '',
      agent: items.find(x => AGENTS[x.agent] && x.agent !== 'harness')?.agent || PHASE_AGENT[p.name] || null,
      lookups: tools.filter(x => !x.submit).length,
      rejections: tools.filter(x => x.status === 'rejected').length,
    });
  });
  Object.values(submits).forEach(list => list.forEach((x, i) => { x.next = list[i + 1] || null; }));
  return { phases, signals, ended };
}

/* ───────────────────────── 부품 ───────────────────────── */

// 조각 사이의 가운뎃점은 같은 줄에 있을 때만 보인다(줄이 바뀌면 CSS 가 잘라 낸다)
const Facts = ({ facts }) => (facts?.length ? html`
  <span class="act-facts"><span class="act-facts-in">${facts.map(f => (typeof f === 'string'
    ? html`<span class="act-fact">${f}</span>`
    : html`<span class=${cx('act-fact', f.tone && 'tone-' + f.tone)}>${f.tone && html`<span class="dot"></span>`}<span class="act-fact-k">${f.k}</span> <b class="num">${f.v}</b></span>`))}
  </span></span>` : null);

const Dots = () => html`<span class="act-dots" aria-hidden="true"><i></i><i></i><i></i></span>`;

const EvidenceMark = ({ id }) => html`<span class="ref ref-ev act-ev">${id}</span>`;

/** 에이전트 발화 */
function SayItem({ it, open, onToggle, richCtx }) {
  const a = agentDef(it.agent);
  const text = useMemo(() => plain(it.text), [it.text]);
  const long = text.length > 340 || text.split('\n').length > 6 || /\n\s*\|/.test(text);
  return html`
    <li class=${cx('act-row act-say', 'tone-' + a.tone)}>
      <span class="act-time" title=${clockTitle(it.t)}>${clock(it.t)}</span>
      <span class="act-node act-node-dot" aria-hidden="true"></span>
      <div class="act-body">
        <div class="act-who">${a.label}</div>
        <div class=${cx('act-text', long && !open && 'is-clamped')}><${Rich} text=${text} ctx=${richCtx} /></div>
        ${long && html`<button type="button" class=${cx('act-more', open && 'is-open')} aria-expanded=${open} onClick=${onToggle}>
          ${open ? '접기' : '더 보기'}<${Icon} name="chevronDown" size=${14} /></button>`}
      </div>
    </li>`;
}

/** 자료 조회 한 번 */
function LookupItem({ it, m, ctx, richCtx, live }) {
  const a = agentDef(it.agent);
  const d = describeLookup(it, m);
  const running = it.status === 'running', failed = it.status === 'rejected';
  const silent = it.status === 'unanswered' || (running && !live);        // 결과가 기록되지 않은 호출
  const took = isNum(it.ms) && it.ms >= 1000 ? `${(it.ms / 1000).toFixed(1)}초` : null;
  const clickable = it.status === 'ok' && it.evidenceId;
  const inner = html`
    <span class="act-card-main">
      <span class="act-card-title"><b>${d.label}</b>${d.detail && html`<span class="act-card-detail">${d.detail}</span>`}</span>
      ${silent ? html`<span class="act-facts">결과가 기록되지 않았습니다.</span>`
        : running ? html`<span class="act-pending">결과를 기다리는 중<${Dots} /></span>`
        : failed ? html`<span class="act-error">${inline(errorText(it.error), richCtx)}</span>`
        : d.facts.length ? html`<${Facts} facts=${d.facts} />` : html`<span class="act-facts">조회를 마쳤습니다</span>`}
    </span>
    ${(took || failed || clickable) && html`<span class="act-card-side">
      ${took && html`<span class="act-ms" title="조회에 걸린 시간">${took}</span>`}
      ${failed && html`<span class="chip tone-bad">조회 실패</span>`}
      ${clickable && html`<${EvidenceMark} id=${it.evidenceId} />`}
    </span>`}`;
  return html`
    <li class=${cx('act-row act-tool', 'tone-' + a.tone, failed && 'is-failed', running && live && 'is-running')}>
      <span class="act-time" title=${clockTitle(it.t)}>${clock(it.t)}</span>
      <span class=${cx('act-node act-node-icon', failed && 'tone-bad')} title=${agentName(it.agent)}>
        ${running && live ? html`<span class="act-spin"></span>` : html`<${Icon} name=${failed ? 'x' : d.icon} />`}</span>
      <div class="act-body">
        ${clickable
          ? html`<button type="button" class="act-card is-link" title=${`근거 자료 ${it.evidenceId} 열기`} onClick=${() => ctx.openEvidence(it.evidenceId)}>${inner}</button>`
          : html`<div class="act-card">${inner}</div>`}
      </div>
    </li>`;
}

/** 브리프 수치 대조에서 걸린 곳 */
function GroundingRows({ rows, m, signals, richCtx }) {
  const groups = [...rows.reduce((g, r) => g.set(r.field, [...(g.get(r.field) || []), r.text]), new Map())];
  const shown = groups.slice(0, 6), hidden = groups.slice(6).reduce((s, [, t]) => s + t.length, 0);
  const where = field => {
    let x;
    if ((x = /^assumption\[(\w+)\]$/.exec(field))) {
      const a = m.assumptionById?.[x[1]];
      return html`${a ? html`<span class="ref ref-asm" title=${a.statement}>${a.label}</span>` : `가정 ${x[1]}`} 상태 설명`;
    }
    if ((x = /^signal\[(\w+)\]\.(\w+)$/.exec(field))) return html`<span title=${signals[x[1]] ? signalTitle(signals[x[1]], m.assumptionById) : undefined}>신호 ${x[1]}</span> ${SIGNAL_FIELD[x[2]] || '설명'}`;
    if ((x = /^discarded\[(\w+)\]$/.exec(field))) return html`<span title=${signals[x[1]] ? signalTitle(signals[x[1]], m.assumptionById) : undefined}>버린 신호 ${x[1]}</span> 사유`;
    if (field === 'overall.summary') return '종합 요약';
    // 새 문구는 이미 한국어다("가정 A4 상태 설명"). 가정 번호는 짧은 이름 표식으로 바뀐다.
    return /[가-힣]/.test(field) ? inline(plain(field).replace(/^가정 (?=A\d+\b)/, ''), richCtx) : '브리프 문장';
  };
  return html`
    <span class="act-error">브리프 문장에 근거 자료에서 확인되지 않는 숫자가 ${rows.length >= 10 ? '10곳 이상' : `${rows.length}곳`} 있어 검증기가 돌려보냈습니다.</span>
    <ul class="act-err-list">
      ${shown.map(([field, texts]) => html`<li><span class="act-err-where">${where(field)}</span>
        <span class="act-err-nums">${texts.map(t => html`<span class="act-quote">${t}</span>`)}</span></li>`)}
      ${hidden > 0 && html`<li class="faint">그 밖에 ${hidden}곳</li>`}
    </ul>`;
}

/** 제출: 단계의 매듭 */
function SubmitItem({ it, m, ctx, richCtx, live, signals }) {
  const a = agentDef(it.agent);
  const d = describeSubmit(it);
  const running = it.status === 'running', failed = it.status === 'rejected';
  const silent = it.status === 'unanswered' || (running && !live);        // 검증기의 응답이 기록되지 않은 제출
  const grounding = failed ? parseGrounding(it.error) : null;
  const retried = it.attempt > 1;
  const title = failed ? d.label : retried && it.status === 'ok' ? d.title.replace(/제출$/, '다시 제출') : d.title;
  return html`
    <li class=${cx('act-row act-tool act-mile', 'tone-' + (failed ? 'bad' : a.tone), failed && 'is-failed', silent && 'is-silent')}>
      <span class="act-time" title=${clockTitle(it.t)}>${clock(it.t)}</span>
      <span class="act-node act-node-icon" title=${agentName(it.agent)}>
        ${running && live ? html`<span class="act-spin"></span>` : html`<${Icon} name=${failed ? 'x' : silent ? 'minus' : 'check'} />`}</span>
      <div class="act-body">
        <div class="act-card">
          <div class="act-card-main">
            <span class="act-card-title"><b>${running || silent ? d.label : title}</b>
              ${failed && it.attempt > 1 && html`<span class="act-card-detail">${it.attempt}번째 시도</span>`}</span>
            ${silent ? html`<span class="act-facts">검증기의 응답이 기록되지 않았습니다.${it.next ? ' 에이전트가 다시 제출했습니다.' : ''}</span>`
              : running ? html`<span class="act-pending">검증기가 확인하는 중<${Dots} /></span>`
              : failed ? html`
                ${grounding ? html`<${GroundingRows} rows=${grounding} m=${m} signals=${signals} richCtx=${richCtx} />` : html`<span class="act-error">${inline(errorText(it.error), richCtx)}</span>`}
                <span class="act-after"><${Icon} name="refresh" size=${13} />${it.next
                  ? (it.next.status === 'ok' ? '에이전트가 고쳐서 다시 제출했고, 통과했습니다.' : it.next.status === 'rejected' ? '에이전트가 고쳐서 다시 제출했습니다.' : '에이전트가 고쳐서 다시 제출하는 중입니다.')
                  : (live ? '에이전트가 고치는 중입니다.' : '다시 제출한 기록이 없습니다.')}</span>`
              : html`<${Facts} facts=${d.facts} />`}
          </div>
          <span class="act-card-side">
            ${failed && html`<span class="chip tone-bad">검증기 반려</span>`}
            ${it.status === 'ok' && d.pass && html`<span class=${'chip tone-' + (d.passTone || 'good')} title=${d.passTitle}><${Icon} name="shieldCheck" size=${13} />${d.pass}</span>`}
            ${it.status === 'ok' && it.evidenceId && html`<button type="button" class="ref ref-ev act-ev" title=${`근거 자료 ${it.evidenceId} 열기`}
              onClick=${() => ctx.openEvidence(it.evidenceId)}>${it.evidenceId}</button>`}
          </span>
        </div>
      </div>
    </li>`;
}

/** 검증기의 재요청, 실행 오류 */
function NoticeItem({ it, richCtx }) {
  const error = it.kind === 'error';
  return html`
    <li class=${cx('act-row act-tool act-notice', error ? 'tone-bad' : 'tone-warn')}>
      <span class="act-time" title=${clockTitle(it.t)}>${clock(it.t)}</span>
      <span class="act-node act-node-icon"><${Icon} name=${error ? 'alert' : 'refresh'} /></span>
      <div class="act-body">
        <div class="act-card">
          <span class="act-card-main">
            <span class="act-card-title"><b>${error ? '실행이 중단됐습니다' : '검증기가 제출을 다시 요청했습니다'}</b>
              ${!error && AGENTS[it.agent] && it.agent !== 'harness' && html`<span class="act-card-detail">${agentName(it.agent)}에게</span>`}</span>
            <span class="act-error">${inline(error ? failureText(it.text).text : nudgeText(it.text), richCtx)}</span>
          </span>
        </div>
      </div>
    </li>`;
}

function Summary({ m, phases }) {
  const s = m.stats;
  const byAgent = AGENT_ORDER.filter(a => s.lookupsByAgent?.[a]).map(a => `${AGENTS[a].label} ${num(s.lookupsByAgent[a])}회`).join(' · ');
  const tools = phases.flatMap(p => p.items).filter(x => x.kind === 'tool');
  const rejSubmit = tools.filter(x => x.status === 'rejected' && x.submit).length;
  const rejLookup = tools.filter(x => x.status === 'rejected' && !x.submit).length;
  const rejNote = s.rejections
    ? [rejSubmit && `제출 ${num(rejSubmit)}건`, rejLookup && `조회 ${num(rejLookup)}건`].filter(Boolean).join(' · ')
    : (!m.running && tools.some(x => x.submit) ? '모든 제출이 한 번에 통과' : '');
  return html`
    <dl class="act-summary">
      <div><dt>${m.running ? '지금까지 걸린 시간' : '걸린 시간'}</dt><dd>${duration(s.durationSec)}</dd></div>
      <div><dt>에이전트가 스스로 고른 조회</dt><dd>${num(s.lookups)}회${byAgent && html`<small>${byAgent}</small>`}</dd></div>
      <div><dt>검증기가 돌려보낸 요청</dt><dd>${num(s.rejections)}건${rejNote && html`<small>${rejNote}</small>`}</dd></div>
      ${isNum(s.costUsd) && html`<div><dt>모델 비용</dt><dd>약 ${usdCents(s.costUsd)}<small>정가 환산</small></dd></div>`}
    </dl>`;
}

/** 실행 중: 새 기록을 따라 내려간다. 사용자가 위로 올리면 멈추고, 맨 아래로 오면 다시 따라간다. */
function useFollow(active, signature) {
  const tailRef = useRef(null);
  const follow = useRef(true);
  const [following, setFollowing] = useState(true);
  const set = v => { if (follow.current !== v) { follow.current = v; setFollowing(v); } };
  const toTail = () => {
    const el = tailRef.current;
    if (!el) return;
    const r = el.getBoundingClientRect();
    const delta = r.bottom - window.innerHeight + 112;                 // 멀리 뒤처졌으면 바로, 가까우면 부드럽게
    if (r.bottom > window.innerHeight - 24) window.scrollBy({ top: delta, behavior: delta > window.innerHeight * 0.6 ? 'auto' : 'smooth' });
  };
  useEffect(() => {
    if (!active) return undefined;
    let lastY = window.scrollY;
    const onScroll = () => {
      const y = window.scrollY, el = tailRef.current;
      if (el && el.getBoundingClientRect().top < window.innerHeight - 8) set(true);
      else if (y < lastY - 2) set(false);
      lastY = y;
    };
    window.addEventListener('scroll', onScroll, { passive: true });
    return () => window.removeEventListener('scroll', onScroll);
  }, [active]);
  useEffect(() => { if (active && follow.current) toTail(); }, [active, signature]);
  return { tailRef, following, jump: () => { set(true); toTail(); } };
}

/* ───────────────────────── 화면 ───────────────────────── */

const KIND_OPTIONS = [{ key: 'all', label: '전체' }, { key: 'say', label: '판단' }, { key: 'data', label: '자료 조회' }];
const AGENT_OPTIONS = [{ key: 'all', label: '전체' }, ...AGENT_ORDER.map(a => ({ key: a, label: AGENTS[a].label, tone: AGENTS[a].tone }))];

export function Activity({ m, ctx }) {
  const [agent, setAgent] = useState('all');
  const [kind, setKind] = useState('all');
  const [closed, setClosed] = useState(() => new Set());      // 접은 단계
  const [opened, setOpened] = useState(() => new Set());      // 펼친 긴 발화
  const { phases, signals, ended } = useMemo(() => prepare(m.activity), [m.activity]);
  const richCtx = useMemo(() => ({ onEvidence: ctx.openEvidence, assumptionById: m.assumptionById }), [ctx.openEvidence, m.assumptionById]);
  const live = Boolean(m.running);

  const total = phases.reduce((s, p) => s + p.items.length, 0);
  const settled = phases.reduce((s, p) => s + p.items.filter(x => x.kind === 'tool' && x.status !== 'running').length, 0);
  const { tailRef, following, jump } = useFollow(live, `${phases.length}:${total}:${settled}`);

  if (!phases.length) {
    return live
      ? html`<div class="act"><div class="act-wait"><span class="act-now-node tone-info"><i></i></span>
          <div><b>에이전트를 준비하고 있습니다</b><p>첫 기록이 곧 여기에 나타납니다.</p></div></div></div>`
      : html`<${Empty} icon="activity" title="조사 과정 기록이 없습니다">이 실행에는 에이전트의 활동 기록이 남아 있지 않습니다.</${Empty}>`;
  }

  const match = it => it.kind === 'error'
    || ((agent === 'all' || it.agent === agent)
      && (kind === 'all' || (kind === 'data' ? it.kind === 'tool' && !it.submit : it.kind !== 'tool' || it.submit)));
  const visible = phases.map(p => ({ ...p, shown: p.items.filter(match) }))
    .filter(p => (agent === 'all' && kind === 'all') || p.shown.length);
  const filtered = agent !== 'all' || kind !== 'all';
  const allClosed = visible.length > 0 && visible.every(p => closed.has(p.key));
  const toggle = (setter, key) => setter(prev => { const next = new Set(prev); next.has(key) ? next.delete(key) : next.add(key); return next; });

  // 지금 하는 일: 결과를 기다리는 조회가 있으면 그 조회, 없으면 생각하는 중
  const lastPhase = phases.at(-1);
  const pending = live ? phases.flatMap(p => p.items).filter(x => x.kind === 'tool' && x.status === 'running').at(-1) : null;
  const nowAgent = pending?.agent || lastPhase.items.at(-1)?.agent || lastPhase.agent || 'investigator';
  const nowAgentKey = AGENTS[nowAgent] && nowAgent !== 'harness' ? nowAgent : lastPhase.agent || 'investigator';
  const nowVerb = pending ? (TOOLS[pending.tool]?.verb || '자료를 조회하는 중') : '생각하는 중';

  const renderItem = it => (it.kind === 'say'
    ? html`<${SayItem} key=${it.key} it=${it} open=${opened.has(it.key)} onToggle=${() => toggle(setOpened, it.key)} richCtx=${richCtx} />`
    : it.kind === 'tool'
      ? (it.submit
        ? html`<${SubmitItem} key=${it.key} it=${it} m=${m} ctx=${ctx} richCtx=${richCtx} live=${live} signals=${signals} />`
        : html`<${LookupItem} key=${it.key} it=${it} m=${m} ctx=${ctx} richCtx=${richCtx} live=${live} />`)
      : html`<${NoticeItem} key=${it.key} it=${it} richCtx=${richCtx} />`);

  return html`
    <div class=${cx('act', live && 'is-live')}>
      <${Summary} m=${m} phases=${phases} />

      <div class="act-toolbar">
        <${Segmented} label="에이전트로 걸러 보기" value=${agent} options=${AGENT_OPTIONS} onChange=${setAgent} />
        <${Segmented} label="기록 종류로 걸러 보기" value=${kind} options=${KIND_OPTIONS} onChange=${setKind} />
        <span class="act-toolbar-end">
          ${live && html`<span class="act-live"><span class="dot dot-live tone-info"></span>실시간</span>`}
          <button type="button" class="btn btn-ghost btn-sm" onClick=${() => setClosed(allClosed ? new Set() : new Set(visible.map(p => p.key)))}>
            ${allClosed ? '모두 펼치기' : '모두 접기'}</button>
        </span>
      </div>

      ${!visible.length ? html`
        <div class="act-none"><b>조건에 맞는 기록이 없습니다</b>
          <button type="button" class="btn btn-sm" onClick=${() => { setAgent('all'); setKind('all'); }}>필터 지우기</button></div>` : html`
        <div class="act-timeline">
          ${visible.map(p => {
            const open = !closed.has(p.key);
            const current = live && p === visible.at(-1) && p.key === lastPhase.key;
            const a = p.agent ? agentDef(p.agent) : null;
            const span = isNum(p.t0) && isNum(p.t1) && p.t1 > p.t0 ? duration(p.t1 - p.t0) : null;
            return html`
              <section class=${cx('act-phase', current && 'is-current')} key=${p.key}>
                <button type="button" class="act-row act-phase-hd" aria-expanded=${open} onClick=${() => toggle(setClosed, p.key)}>
                  <span class="act-phase-n">${p.n ?? '·'}</span>
                  <span class="act-phase-main">
                    <span class="act-phase-label">${p.label}</span>
                    ${p.desc && html`<span class="act-phase-desc">${p.desc}</span>`}
                    <span class="act-phase-meta">
                      ${a && html`<span class=${'act-phase-agent tone-' + a.tone}><span class="dot"></span>${agentName(p.agent)}</span>`}
                      ${current ? html`<span>진행 중</span>` : span && html`<span>${span}</span>`}
                      <span>${p.lookups ? `조회 ${num(p.lookups)}회` : '조회 없음'}</span>
                      ${p.rejections > 0 && html`<span class="act-phase-rej">반려 ${num(p.rejections)}건</span>`}
                      <${Icon} name="chevronDown" class=${cx('act-chevron', !open && 'is-closed')} />
                    </span>
                  </span>
                </button>
                ${open && html`<ol class="act-items">
                  ${p.shown.map(renderItem)}
                  ${!p.shown.length && !current && html`<li class="act-row act-blank"><span class="act-body">${filtered ? '조건에 맞는 기록이 없습니다.' : '이 단계에는 기록이 없습니다.'}</span></li>`}
                </ol>`}
              </section>`;
          })}

          ${live ? html`
            <div class=${cx('act-row act-tail act-now', 'tone-' + agentDef(nowAgentKey).tone)} ref=${tailRef} role="status" aria-live="polite">
              <span class="act-node act-now-node"><i></i></span>
              <span class="act-body"><b>${agentName(nowAgentKey)}</b><span>${nowVerb}</span><${Dots} /></span>
            </div>`
          : m.status === 'completed' || (ended && m.status !== 'failed') ? html`
            <div class="act-row act-tail tone-good">
              <span class="act-node act-end-node"><${Icon} name="check" /></span>
              <span class="act-body"><b>점검 완료</b>${isNum(m.stats.durationSec) && html`<span>${duration(m.stats.durationSec)} 만에 브리프를 냈습니다</span>`}
                <button type="button" class="act-link" onClick=${() => ctx.setTab('brief')}>브리프 보기<${Icon} name="arrowRight" size=${14} /></button></span>
            </div>`
          : html`
            <div class=${cx('act-row act-tail', m.status === 'failed' ? 'tone-bad' : 'tone-warn')}>
              <span class="act-node act-end-node"><${Icon} name=${m.status === 'failed' ? 'x' : 'minus'} /></span>
              <span class="act-body"><b>${m.status === 'failed' ? '브리프를 내지 못하고 멈췄습니다' : '브리프 없이 끝났습니다'}</b></span>
            </div>`}
        </div>`}

      ${live && !following && html`<div class="act-follow"><button type="button" class="btn btn-primary btn-sm" onClick=${jump}>
        <${Icon} name="chevronDown" />최신으로 이동</button></div>`}
    </div>`;
}
