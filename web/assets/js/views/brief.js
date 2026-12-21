// 요약 보고서 탭: 반대 측 검증을 거쳐 남은 신호(담당자가 승인·기각), 버린 신호와 이유, 추가 질의로 가는 길.
// 신호 카드와 버린 신호에는 id="sig-<신호 번호>"가 붙는다(근거 서랍의 '인용한 곳'에서 ctx.setTab('brief', 'sig-S2')로 건너온다).
// 권고 카드는 run.js 가 탭 위에 이미 그린다. 여기서는 신호 하나하나의 논거를 5초에 훑고 30초에 읽을 수 있게 그린다.
import { html, cx, useState, useEffect } from '../lib.js';
import { Chip, EvidenceRefs, AssumptionTag, Icon, Skeleton } from '../ui.js';
import { Rich, inline, plain } from '../rich.js';
import { BulletBar, BarSeries, Sparkline, SplitBar, ChartKey } from '../charts.js';
import { AGENTS, DIRECTION, REDTEAM, REDTEAM_CHECKS, CHECK_STATUS, METRICS, MANDATE_RULES, SIGNAL_METRIC, optionName, magnitudeWord, confidenceWord, redteamCheck } from '../labels.js';
import { REMAINING_SIGNALS, directionSplit, signalKindLabel } from '../labels.js';
import { RECOMMENDATION, ASSUMPTION_STATUS, DISCARD_VERDICT, REASONING_FLAGS } from '../labels.js';
import { num, pct, usd, usdExact, quarter, quarterShort, quarterRange, periodLabel, periodShort, periodRange, dateTime, metricValue, measureTexts, passes, issuerName, issuerFull, josa, isNum, runIdTime } from '../format.js';
import { runPath } from '../routes.js';
import { decisionWord } from '../confirm.js';
import { READONLY, runAvailable, ARCHIVED_RUN, ARCHIVED_RUN_TIP } from '../mode.js';
import { FundPerformance } from './performance.js';  // 펀드 모드의 성과와 요인(성과 근거가 없으면 그리지 않는다)
import { FundComposition } from './composition.js';  // 펀드 모드의 구성 변화와 기여 종목(구성 변화 구획이 없는 예전 실행은 그리지 않는다)

/** 남은 신호의 방향별 개수: "어긋남 4 · 판단 보류 1" (방향 기록이 없는 예전 실행은 그리지 않는다). 권고 카드 타일(run.js)과 요약 보고서 머리가 쓴다. */
export function SignalSplit({ signals }) {
  const parts = directionSplit(signals);
  if (!parts.length) return null;
  return html`<span class="sig-split">${parts.map(p => html`<span class="sig-split-k" key=${p.key}><span class=${'dot tone-' + p.tone}></span>${p.label} <b class="num">${p.count}</b></span>`)}</span>`;
}

/* ── 신호 → 수치 ───────────────────────────────────────────────────────────────────── */

/** 신호의 사실 값이나 두 분기 비교에서 지표 값을 찾는다 */
function factValue(metric, facts, compare) {
  if (facts.metric === metric && isNum(facts.value)) return facts.value;
  if (MANDATE_RULES[facts.rule]?.metric === metric && facts.actual != null && typeof facts.actual !== 'boolean' && isNum(Number(facts.actual))) return Number(facts.actual);
  if (metric === 'filing_lag_days' && isNum(facts.lag_days)) return facts.lag_days;
  if (metric === 'n_equity_positions' && isNum(facts.n_new)) return facts.n_new;
  if (metric === 'max_position_weight' && isNum(facts.weight)) return facts.weight;
  if (metric === 'top10_weight' && isNum(facts.top10_new)) return facts.top10_new;
  if (metric === 'equity_value_change_pct' && isNum(facts.change_pct)) return facts.change_pct;
  if (metric === 'annualized_turnover' && isNum(facts.turnover)) return null;          // 신호의 값은 분기 회전율이다. 연환산 값은 비교 자료에서 읽는다.
  const c = compare?.[metric];
  if (isNum(c)) return c;
  if (isNum(c?.new)) return c.new;
  if (metric === 'max_position_weight' && isNum(compare?.max_position?.new?.weight)) return compare.max_position.new.weight;
  return null;
}

/** 이 지표를 무엇과 견주는지: 가정의 기준이 먼저, 없으면 신호가 가진 기준, 가이드라인 조항 */
function criterionFor(metric, a, facts) {
  if (a && a.operator && a.operator !== 'none') {
    return { crit: { metric, operator: a.operator, threshold: a.threshold, threshold_high: a.threshold_high }, word: '기준',
             proposed: Boolean(a.threshold_proposed), confirmed: a.threshold_origin === 'confirmed' };
  }
  if (facts.metric === metric) return { crit: { metric, operator: facts.operator, threshold: facts.threshold, threshold_high: facts.threshold_high }, word: '기준' };
  if (facts.rule === 'max_position_weight' && metric === 'max_position_weight' && isNum(facts.limit)) return { crit: { metric, operator: '<=', threshold: facts.limit }, word: '한도' };
  if (facts.rule === 'allow_options' && metric === 'option_rows') return { crit: { metric, operator: '==', threshold: 0 }, word: '기준' };
  return { crit: { metric }, word: '기준' };
}

/** 지표 하나의 수치 카드 재료: 측정값, 기준, 분기 추이, 덧붙일 사실 */
function makeFigure(metric, a, facts, m) {
  const def = METRICS[metric];
  if (!def || def.unit === 'none') return null;
  const value = isNum(a?.check?.value) ? a.check.value : factValue(metric, facts, m.compare);
  if (!isNum(value)) return null;

  const { crit, word, proposed, confirmed } = criterionFor(metric, a, facts);
  const text = measureTexts(crit, value);                     // 20.0% 대 20.0% 처럼 겹치면 둘 다 한 자리 더
  const fmt = v => metricValue(def, v, { precise: text.precise });
  const ok = passes(crit, value);
  const status = CHECK_STATUS[a?.check?.status] || (ok == null ? null : CHECK_STATUS[ok ? 'PASS' : 'FAIL']);
  const failed = status === CHECK_STATUS.FAIL;
  const scalar = !['bool', 'yes'].includes(def.unit);
  const op = crit.operator, lo = crit.threshold, hi = crit.threshold_high;

  // 분기 추이(있을 때만). 기준을 벗어난 분기는 붉게. 범위 기준은 띠로, 한쪽 기준은 점선으로 그린다.
  let trend = null;
  const until = m.focus?.period_new;
  const rows = (m.trend || []).filter(r => isNum(r?.[metric]) && (!until || !r.period || r.period <= until)).slice(-8);
  if (scalar && rows.length >= 2) {
    const items = rows.map(r => ({ label: periodShort(r.period), title: periodLabel(r.period), value: r[metric], tone: passes(crit, r[metric]) === false ? 'bad' : 'neutral' }));
    const band = op === 'between' && isNum(lo) && isNum(hi) ? { low: lo, high: hi } : null;
    const line = !band && isNum(lo) && ['<=', '>=', '<', '>'].includes(op) ? { value: lo } : null;
    trend = { items, band, line, key: band ? `${word} ${text.criterion}` : line ? `${word} ${fmt(lo)}` : '',
      n: items.length, breached: items.filter(d => d.tone === 'bad').length };
  }

  // 덧붙일 사실: 판정에 쓴 두 분기 비교에서 가져온다
  const c = m.compare || {};
  const notes = [];
  let split = null;
  if (metric === 'max_position_weight') {
    const issuer = facts.issuer || c.max_position?.new?.issuer;
    if (issuer) notes.push({ label: '종목', value: issuerName(issuer), title: issuerFull(issuer) });
    if (isNum(c.max_position?.old?.weight)) notes.push({ label: '직전 분기', value: pct(c.max_position.old.weight) });
  }
  if (metric === 'option_rows') {
    const share = isNum(facts.option_value_share) ? facts.option_value_share : c.option_value_share;
    const pos = Array.isArray(c.option_positions_new) ? c.option_positions_new.filter(Boolean) : [];
    if (pos[0]?.issuer) notes.push({
      label: '보유 옵션', title: pos.map(o => optionName(issuerFull(o.issuer), o.put_call)).join('\n'),
      value: `${optionName(issuerName(pos[0].issuer), pos[0].put_call)}${pos.length > 1 ? ` 외 ${pos.length - 1}건` : ''}`,
    });
    if (isNum(share)) notes.push({ label: '기초자산 기준 비중', value: pct(share) });
  }
  if (metric === 'n_equity_positions') {
    const prev = isNum(facts.n_old) ? facts.n_old : c.n_equity_positions?.old;
    if (isNum(prev)) notes.push({ label: '직전 분기', value: `${num(prev)}개` });
  }
  if (metric === 'top10_weight' && isNum(c.top10_weight?.old)) notes.push({ label: '직전 분기', value: pct(c.top10_weight.old) });
  if (metric === 'annualized_turnover' && isNum(c.quarterly_turnover)) notes.push({ label: '연환산 전 분기 값', value: pct(c.quarterly_turnover) });
  if (metric === 'filing_lag_days' && facts.period) notes.push({ label: '대상 분기', value: quarter(facts.period) });
  if ((metric === 'net_flow_ratio' || metric === 'equity_value_change_pct') && isNum(c.price_effect_usd) && isNum(c.trade_effect_usd)) {
    split = [
      { label: '주가 효과', value: c.price_effect_usd, tone: 'neutral' },
      { label: '매매 효과', value: c.trade_effect_usd, tone: failed && c.trade_effect_usd < 0 ? 'bad' : 'neutral' },
    ];
  }
  if (metric === 'equity_value_change_pct' && isNum(c.equity_value_usd?.old) && isNum(c.equity_value_usd?.new)) {
    notes.push({ label: '주식 보유액', value: `${usd(c.equity_value_usd.old)} → ${usd(c.equity_value_usd.new)}`, title: `${usdExact(c.equity_value_usd.old)} → ${usdExact(c.equity_value_usd.new)}` });
  }

  return {
    key: metric, label: def.label, help: def.help, value: text.value, tone: failed ? 'bad' : null, status,
    basisLabel: word, basis: text.criterion, proposed: Boolean(proposed && text.criterion), confirmed: Boolean(confirmed && text.criterion),
    bullet: scalar && ['<=', '>=', '<', '>', 'between'].includes(op) && isNum(lo) && (op !== 'between' || isNum(hi))
      ? { value, threshold: lo, thresholdHigh: hi, operator: op, tone: failed ? 'bad' : 'good', format: fmt } : null,
    trend, format: fmt, split, notes,
  };
}

/** 지표로 잡히지 않는 신호의 사실(정정 공시 건수, 신규 편입 비중 등) */
function factFigure(raw) {
  const f = raw?.facts || {};
  if (raw?.code === 'AMENDED_FILING' && Array.isArray(f.amendments) && f.amendments.length) {
    return { key: 'amended', label: '정정 공시', value: `${num(f.amendments.length)}건`, notes: f.period ? [{ label: '대상 분기', value: quarter(f.period) }] : [] };
  }
  if (isNum(f.weight_new)) return { key: 'new-weight', label: '신규 편입 종목 비중', value: pct(f.weight_new), notes: f.issuer ? [{ label: '종목', value: issuerName(f.issuer), title: issuerFull(f.issuer) }] : [] };
  if (raw?.code === 'LARGE_EXIT' && isNum(f.weight_old)) return { key: 'exit-weight', label: '전량 매도 종목의 직전 비중', value: pct(f.weight_old), notes: f.issuer ? [{ label: '종목', value: issuerName(f.issuer), title: issuerFull(f.issuer) }] : [] };
  return null;
}

/** 신호에 붙일 수치 카드들(최대 3개). 신호가 직접 가리키는 지표가 먼저, 이어서 관련 가정의 지표. */
export function buildFigures(s, m) {
  const facts = s.raw?.facts || {};
  const linked = [facts.assumption_id, ...(s.assumptionIds || [])].map(id => m.assumptionById[id]).filter(Boolean);
  const byMetric = new Map();
  linked.forEach(a => { if (a.measurable && a.metricDef && !byMetric.has(a.metric)) byMetric.set(a.metric, a); });
  const order = [facts.metric, MANDATE_RULES[facts.rule]?.metric, SIGNAL_METRIC[s.raw?.code], ...byMetric.keys()].filter(Boolean);
  const figs = [...new Set(order)].map(k => makeFigure(k, byMetric.get(k), facts, m)).filter(Boolean);
  const own = factFigure(s.raw);                      // 신호 자체의 사실이 있으면 맨 앞에
  return (own ? [own, ...figs] : figs).slice(0, 3);
}

/* ── 부품 ──────────────────────────────────────────────────────────────────────────── */

const trendCaption = t => `최근 ${t.n}개 분기${t.breached ? ` · ${t.breached}개 분기 기준 이탈` : ''}`;

/** 수치 카드. 첫 카드는 측정값·기준 막대·분기 추이를 모두, 나머지(compact)는 값과 작은 추세선만 보여 준다. */
function Figure({ f, compact }) {
  const top = html`
    <div class="bf-fig-top">
      <span class="bf-fig-label" title=${f.help}>${f.label}</span>
      ${f.status && html`<${Chip} def=${f.status} />`}
    </div>`;
  const main = html`
    <div class="bf-fig-main">
      <span class=${cx('bf-fig-value num', f.tone && 'tone-' + f.tone)}>${f.value}</span>
      ${f.basis && html`<span class="bf-fig-basis">${f.basisLabel} <b class="num">${f.basis}</b>${f.confirmed ? html`<span class="bf-fig-own is-staff" tabindex="0"
        title="담당자가 가정 점검 화면에서 확인해 확정한 기준입니다.">담당자 확정</span>` : f.proposed && html`<span class="bf-fig-own" tabindex="0"
        title="선정 논리·가이드라인에 수치가 없어 에이전트가 제안한 기준입니다. 담당자가 확인해 확정합니다.">에이전트 제안</span>`}</span>`}
    </div>`;
  if (compact) {
    return html`
      <div class="bf-fig bf-fig-compact">
        ${top}
        <div class="bf-fig-row">${main}
          ${f.trend && html`<span class="bf-fig-spark" title=${`최근 ${f.trend.n}개 분기 추이`}>
            <${Sparkline} values=${f.trend.items.map(d => d.value)} threshold=${f.trend.line?.value} band=${f.trend.band} tone=${f.tone || (f.trend.breached ? 'warn' : 'neutral')}
              width=${116} height=${36} title=${`${f.label} 최근 ${f.trend.n}개 분기 추이`} /></span>`}
        </div>
        ${f.trend && html`<div class="bf-fig-cap"><span>${trendCaption(f.trend)}</span></div>`}
      </div>`;
  }
  return html`
    <div class="bf-fig">
      ${top}
      ${main}
      ${f.bullet && html`<${BulletBar} value=${f.bullet.value} threshold=${f.bullet.threshold} thresholdHigh=${f.bullet.thresholdHigh}
        operator=${f.bullet.operator} tone=${f.bullet.tone} format=${f.bullet.format} width=${296} />`}
      ${f.trend && html`<div class="bf-fig-trend">
        <div class="bf-fig-cap"><span>${trendCaption(f.trend)}</span>
          ${f.trend.key && html`<${ChartKey} band=${Boolean(f.trend.band)}>${f.trend.key}<//>`}</div>
        <${BarSeries} items=${f.trend.items} height=${96} format=${f.format} threshold=${f.trend.line} band=${f.trend.band} valueLabels=${false} />
      </div>`}
      ${f.split && html`<div class="bf-fig-split">
        <div class="bf-fig-cap"><span>보유액 변화를 나눠 보면</span></div>
        <${SplitBar} parts=${f.split} format=${v => usd(v, { signed: true })} />
      </div>`}
      ${f.notes?.length > 0 && html`<dl class="bf-fig-notes">${f.notes.map(n => html`
        <div><dt>${n.label}</dt><dd class="num" title=${n.title}>${n.value}</dd></div>`)}</dl>`}
    </div>`;
}

/** 반대 측 검증: 결과, 짚은 추론 오류, 따져 본 반박, 한 줄 사유. 보라색이 반대 측의 색이다. */
function RedTeam({ s, richCtx, mode }) {
  const code = REDTEAM[s.redteam] ? s.redteam : s.verdict?.verdict;
  const outcome = REDTEAM[code] || null;
  const checks = (s.verdict?.checks_performed || []).filter(c => REDTEAM_CHECKS[c]);
  const flags = [...new Set(s.verdict?.reasoning_flags || [])].filter(f => REASONING_FLAGS[f]);
  const word = magnitudeWord(s.judgment?.magnitude);
  if (!outcome && !s.redteamNote && !checks.length && !flags.length) return null;
  return html`
    <section class=${'bf-red tone-' + AGENTS.redteam.tone} aria-label="반대 측 검증">
      <header class="bf-red-head">
        <span class="bf-red-title"><${Icon} name="swords" size=${14} />반대 측 검증</span>
        ${outcome && html`<${Chip} def=${outcome} dot class="bf-red-outcome" title=${outcome.blurb || undefined} />`}
        ${word && html`<span class="bf-impact" title="조사 에이전트가 매긴 영향 크기와 반대 측 검증 뒤의 결과">
          <span class="bf-impact-label">영향 크기</span>
          ${code === 'DOWNGRADE'
            ? html`<span class="bf-impact-before">${word}</span><${Icon} name="arrowRight" size=${12} /><b class="tone-warn">더 낮게</b>`
            : html`<b>${word}</b>${code === 'UPHOLD' && html`<span class="bf-impact-kept">그대로</span>`}`}
        </span>`}
      </header>
      ${s.redteamNote && html`<${Rich} text=${s.redteamNote} ctx=${richCtx} class="bf-red-note" />`}
      ${flags.length > 0 && html`<div class="bf-flags">
        <span class="bf-checks-label">조사 판단에서 짚은 추론 오류</span>
        <ul>${flags.map(f => html`<li key=${f}><span class="bf-flag" tabindex="0" title=${REASONING_FLAGS[f].help} aria-label=${`${REASONING_FLAGS[f].label}: ${REASONING_FLAGS[f].help}`}>
          <${Icon} name="alert" size=${12} />${REASONING_FLAGS[f].label}</span></li>`)}</ul>
      </div>`}
      ${checks.length > 0 && html`<div class="bf-checks">
        <span class="bf-checks-label">따져 본 반박 ${checks.length}가지</span>
        <ul>${checks.map(c => html`<li title="반대 측이 이 가능성을 따져 봤습니다"><${Icon} name="check" size=${12} />${redteamCheck(c, mode)}</li>`)}</ul>
      </div>`}
    </section>`;
}

/* ── 승인 전에 답해 볼 질문: 담당자가 그 근거를 열어 봤는지 이 브라우저에 기억한다(승인을 막지는 않는다) ── */
const OPENED_KEY = 'diligent:review-opened:';
const openedMem = new Map();            // 실행 번호 → 근거를 열어 본 신호 번호들
const nudgedOnce = new Set();           // 근거를 보지 않고 승인했을 때의 안내는 신호마다 한 번만
function openedSet(runId) {
  if (!openedMem.has(runId)) {
    let saved = [];
    try { saved = JSON.parse(localStorage.getItem(OPENED_KEY + runId) || '[]'); } catch { saved = []; }
    openedMem.set(runId, new Set(Array.isArray(saved) ? saved.filter(x => typeof x === 'string') : []));
  }
  return openedMem.get(runId);
}
function markOpened(runId, sid) {
  const set = openedSet(runId);
  if (set.has(sid)) return;
  set.add(sid);
  try { localStorage.setItem(OPENED_KEY + runId, JSON.stringify([...set])); } catch { /* 저장할 수 없으면 이 화면에서만 기억한다 */ }
}

function ReviewAsk({ q, evId, seen, nudge, onOpen, onDismiss, richCtx }) {
  return html`
    <div class=${cx('bf-ask', seen && 'is-seen')}>
      <div class="bf-ask-main">
        <span class="bf-ask-label"><${Icon} name="help" size=${13} />승인 전에 답해 볼 질문</span>
        <p class="bf-ask-q">${inline(plain(q), richCtx)}</p>
      </div>
      ${evId && html`<div class="bf-ask-side">
        <button type="button" class="btn btn-sm bf-ask-btn" onClick=${onOpen} title=${`질문의 답이 있는 근거 ${evId}${josa(evId, '를')} 엽니다`}>
          <${Icon} name="doc" size=${14} />근거 <span class="mono">${evId}</span> 열기</button>
        ${seen && html`<span class="bf-ask-seen" title="이 브라우저에서 이 근거를 열어 봤습니다"><${Icon} name="check" size=${13} />열어 봄</span>`}
      </div>`}
      ${nudge && html`<div class="bf-ask-nudge" role="status">
        <${Icon} name="info" size=${14} />
        <span>근거 ${evId}${josa(evId, '를')} 열어 보지 않고 승인했습니다. 승인은 그대로 두니, 질문의 답을 한 번 확인해 보시기 바랍니다.</span>
        <span class="bf-ask-nudge-act">
          <button type="button" class="btn btn-sm" onClick=${onOpen}>근거 열기</button>
          <button type="button" class="btn btn-ghost btn-sm bf-ask-x" onClick=${onDismiss} aria-label="안내 닫기" title="닫기"><${Icon} name="x" size=${14} /></button>
        </span>
      </div>`}
    </div>`;
}

/** 접어 둔 전문: 조사 에이전트의 판정 사유와 반대 측 반박 전문 */
function FullReasoning({ s, ctx, richCtx }) {
  const rationale = s.judgment?.rationale;
  const argument = s.verdict?.argument && s.verdict.argument !== s.redteamNote ? s.verdict.argument : null;
  if (!rationale && !argument) return null;
  const conf = confidenceWord(s.judgment?.confidence);
  return html`
    <details class="bf-more">
      <summary><${Icon} name="chevronRight" size=${14} />조사 판정과 반박 전문 보기</summary>
      <div class="bf-more-body">
        ${rationale && html`<div class="bf-more-part">
          <div class=${'bf-more-label tone-' + AGENTS.investigator.tone}><span class="dot"></span>조사 에이전트의 판정${conf && html`<span class="bf-more-sub">확신도 ${conf}</span>`}</div>
          <${Rich} text=${rationale} ctx=${richCtx} />
        </div>`}
        ${argument && html`<div class="bf-more-part">
          <div class=${'bf-more-label tone-' + AGENTS.redteam.tone}><span class="dot"></span>반대 측 반박 전문</div>
          <${Rich} text=${argument} ctx=${richCtx} />
          <${EvidenceRefs} ids=${s.verdict.evidence_ids} text=${argument} ctx=${ctx} label="그 밖에 본 근거" />
        </div>`}
      </div>
    </details>`;
}

/** 기각했는데 사유(메모)를 적지 않은 신호 번호들. 저장하기 전에 사유를 받는다. */
export const rejectsWithoutReason = (signals, review) => (signals || [])
  .filter(s => review?.[s.id]?.decision === 'reject' && !String(review[s.id].memo || '').trim()).map(s => s.id);

/** 담당자 검토: 승인·기각(다시 누르면 취소)과 메모. onApprove 는 승인으로 바꿀 때 한 번 불린다.
 *  needReason: 저장하려 했을 때 기각 사유가 비어 있던 신호(그 칸 아래에 안내를 적는다. 사유를 적거나 기각을 거두면 사라진다).
 *  읽기 전용 데모에서는 저장할 수 없으므로 그리지 않는다(목록 아래 ReviewOff 가 까닭을 적는다). */
function ReviewControls({ s, ctx, onApprove, needReason }) {
  if (READONLY) return null;
  const r = ctx.review?.[s.id] || {};
  const missing = Boolean(needReason) && r.decision === 'reject' && !String(r.memo || '').trim();
  const pick = d => {
    if (d === 'approve' && r.decision !== 'approve' && onApprove) onApprove();
    ctx.setDecision(s.id, { decision: r.decision === d ? null : d });
  };
  return html`
    <div class="bf-review" role="group" aria-label="담당자 검토">
      <div class="bf-toggle">
        <button type="button" class=${cx('btn btn-sm bf-toggle-btn', r.decision === 'approve' && 'is-on tone-good')}
          aria-pressed=${r.decision === 'approve'} onClick=${() => pick('approve')}><${Icon} name="check" size=${14} />승인</button>
        <button type="button" class=${cx('btn btn-sm bf-toggle-btn', r.decision === 'reject' && 'is-on tone-bad')}
          aria-pressed=${r.decision === 'reject'} onClick=${() => pick('reject')}><${Icon} name="x" size=${14} />기각</button>
      </div>
      <input class="input bf-memo" type="text" aria-label=${r.decision === 'reject' ? '기각 사유' : '검토 메모'} value=${r.memo || ''}
        placeholder=${r.decision === 'reject' ? '기각 사유를 적어 주십시오' : '메모 (선택)'}
        aria-invalid=${missing ? 'true' : undefined} aria-describedby=${missing ? `bf-memo-need-${s.id}` : undefined}
        onInput=${e => ctx.setDecision(s.id, { memo: e.target.value })} />
      ${missing && html`<p class="bf-memo-need" id=${`bf-memo-need-${s.id}`} role="alert"><${Icon} name="alert" size=${13} />기각 사유를 적어야 저장할 수 있습니다.</p>`}
    </div>`;
}

/** 검토 시각: 같은 해면 "12-05 17:39", 아니면 "2025-12-05 17:39" */
const shortTime = iso => { const t = dateTime(iso) || ''; return t.startsWith(String(new Date().getFullYear())) ? t.slice(5) : t; };

/** 신호 하나의 검토 기록(저장할 때마다 덧붙인 항목, 오래된 것부터). 마지막 저장을 한 줄로 보이고, 두 번 이상 저장했으면 앞의 기록을 펼쳐 볼 수 있다. */
function ReviewHistory({ entries }) {
  if (!entries?.length) return null;
  const last = entries.at(-1);
  const line = e => [shortTime(e.at), e.reviewer || '검토자 미기재', decisionWord(e.decision)].filter(Boolean).join(' · ');
  const head = html`<span class="bf-hist-last"><${Icon} name="history" size=${13} /><span>마지막 저장 <span class="num">${line(last)}</span></span></span>`;
  if (entries.length < 2) return html`<div class="bf-hist">${head}</div>`;
  return html`
    <details class="bf-hist">
      <summary>${head}<span class="bf-hist-more"><span>검토 기록 <b class="num">${entries.length}</b>건</span><${Icon} name="chevronDown" size=${13} /></span></summary>
      <ol class="bf-hist-list">${[...entries].reverse().map(e => html`<li key=${e.seq}>
        <span class="bf-hist-when num">${shortTime(e.at) || '시각 없음'}</span>
        <span class="bf-hist-who">${e.reviewer || html`<span class="faint">검토자 미기재</span>`}</span>
        <span class=${cx('bf-hist-dec', e.decision && 'is-' + e.decision)}>${decisionWord(e.decision)}</span>
        <span class="bf-hist-memo">${e.memo || html`<span class="faint">메모 없음</span>`}${e.imported && html`<span class="bf-hist-tag" title="검토 기록을 남기기 전에 저장한 검토입니다. 처음 기록을 만들 때 옮겨 적었습니다.">기록 전 저장분</span>`}</span>
      </li>`)}</ol>
    </details>`;
}

/** 카드 머리의 신호 종류 이름. 신호가 선정 논리를 뒷받침하거나 신호가 가리키는 수치가 기준을 충족했으면 중립 이름을 쓴다
 *  ("단일 종목 비중 높음" 대신 "단일 종목 비중": 아래 수치 카드가 '기준 충족'인데 위에서 높다고 단정하지 않게). */
export function signalKind(s, figs, mode) {
  const code = s?.raw?.code;
  if (!code) return s?.kind || null;
  const f = s.raw?.facts || {};
  const own = new Set([f.metric, MANDATE_RULES[f.rule]?.metric, SIGNAL_METRIC[code]].filter(Boolean));
  const passed = (figs || []).some(x => own.has(x.key) && x.status === CHECK_STATUS.PASS);
  return signalKindLabel(code, mode, s.direction === 'SUPPORTS' || passed) || s.kind || null;
}

/** 조사 에이전트가 직접 찾아 등록한 신호인지(코드의 후보 신호 선별에 없던 신호) */
const isProposed = (s, m) => s?.raw?.origin === 'agent' || s?.raw?.code === 'AGENT_PROPOSED' || (m.proposedSignalIds || []).includes(s?.id);
const OwnBadge = () => html`<span class="bf-own" tabindex="0"
  title="코드의 후보 신호 선별에 잡히지 않아 조사 에이전트가 근거를 붙여 직접 등록한 신호입니다. 제목과 사실의 숫자는 인용한 근거와 코드로 대조했습니다.">
  <${Icon} name="sparkle" size=${12} />에이전트가 직접 찾은 신호</span>`;

/** 신호 카드. 첫 신호만 펴서 보이고, 나머지는 제목·판정·수치 한 줄로 접어 둔다(머리를 누르면 펴진다).
 *  다른 화면에서 이 신호를 가리켜 왔을 때(ctx.anchor)와 기각 사유를 적어야 할 때(needReason)는 저절로 편다. */
function SignalCard({ s, rank, m, ctx, needReason }) {
  const [open, setOpen] = useState(rank === 1);
  useEffect(() => { if (ctx.anchor?.id === 'sig-' + s.id) setOpen(true); }, [ctx.anchor?.seq]);
  useEffect(() => { if (needReason) setOpen(true); }, [needReason]);
  const dir = DIRECTION[s.direction];
  const proposed = isProposed(s, m);
  const asms = (s.assumptionIds || []).map(id => m.assumptionById[id]).filter(Boolean);
  const figs = buildFigures(s, m);
  const kind = signalKind(s, figs, m.mode);
  const firmWide = s.raw?.code === 'MANDATE_BREACH' || Boolean(s.raw?.facts?.rule);   // 가이드라인 한도와 견준 신호
  const decision = ctx.review?.[s.id]?.decision;
  // 승인 전에 답해 볼 질문과 그 답이 있는 근거. 카드 안 어디서든 그 근거를 열면 '열어 봄'으로 기억한다.
  const top = (m.brief?.top_signals || []).find(x => x && x.signal_id === s.id) || {};
  const ask = String(top.review_question || '').trim();
  const askEv = /^E\d+$/.test(String(top.review_evidence_id || '')) ? top.review_evidence_id : null;
  const [seen, setSeen] = useState(() => openedSet(m.id).has(s.id));
  const [nudge, setNudge] = useState(false);
  const openEv = id => {
    if (askEv && id === askEv) { markOpened(m.id, s.id); setSeen(true); setNudge(false); }
    ctx.openEvidence(id);
  };
  const onApprove = () => {
    const key = `${m.id}|${s.id}`;
    if (ask && askEv && !seen && !nudgedOnce.has(key)) { nudgedOnce.add(key); setNudge(true); }
  };
  const cardCtx = { ...ctx, openEvidence: openEv };
  const richCtx = { onEvidence: openEv, assumptionById: m.assumptionById };
  const rtCode = REDTEAM[s.redteam] ? s.redteam : s.verdict?.verdict;
  const rt = REDTEAM[rtCode] || null;
  const lead = figs[0] || null;                          // 접힌 줄에 보일 수치 하나
  // 머리의 빈 곳을 누르면 접고 편다(그 안의 근거 번호·가정 표시 같은 누르는 것은 제 할 일을 한다)
  const toggleByHead = e => {
    const hit = e.target.closest('button, a, [tabindex], input, textarea');
    if (!hit || !e.currentTarget.contains(hit)) setOpen(o => !o);      // 머리 밖의 조상(본문 영역의 tabindex)은 세지 않는다
  };
  return html`
    <li class=${cx('bf-sig card', !open && 'is-collapsed', decision === 'reject' && 'is-rejected', decision === 'approve' && 'is-approved')} id=${'sig-' + s.id}>
      <header class="bf-sig-head" onClick=${toggleByHead}>
        <span class="bf-rank num" aria-label=${`${rank}순위`}>${rank}</span>
        <div class="bf-sig-title">
          <div class="bf-kicker">${/^S\d+$/.test(s.id) && html`<span class="mono" title="신호 번호">${s.id}</span>`}${proposed ? html`<${OwnBadge} />` : kind && html`<span>${kind}</span>`}</div>
          <h3 class="bf-headline">${inline(plain(s.headline || kind || '신호'), richCtx)}</h3>
          <div class="bf-tags">
            ${dir && html`<${Chip} def=${dir} dot />`}
            ${asms.length > 0 && html`<span class="bf-tags-asm"><span class="bf-tags-label">관련 가정</span>${asms.map(a => html`<${AssumptionTag} a=${a} onOpen=${() => ctx.setTab('assumptions', 'asm-' + a.id)} />`)}</span>`}
            ${!open && rt && html`<span class=${'bf-tags-red tone-' + AGENTS.redteam.tone}><${Icon} name="swords" size=${13} />반대 측 검증<${Chip} def=${rt} /></span>`}
            ${!open && decision && html`<span class=${cx('bf-tags-done', decision === 'reject' && 'is-reject')}>${decision === 'approve' ? '승인함' : '기각함'}</span>`}
          </div>
        </div>
        ${!open && lead && html`<div class="bf-sig-lead">
          <span class="bf-sig-lead-k">${lead.label}</span>
          <span class=${cx('bf-sig-lead-v num', lead.tone && 'tone-' + lead.tone)}>${lead.value}</span>
        </div>`}
        <button type="button" class="bf-fold" aria-expanded=${open ? 'true' : 'false'} aria-controls=${'sig-body-' + s.id} onClick=${() => setOpen(o => !o)}>
          ${open ? '접기' : '펼치기'}<${Icon} name="chevronDown" size=${14} /></button>
      </header>

      ${open && html`<div id=${'sig-body-' + s.id}>
      <div class=${cx('bf-body', !figs.length && 'no-figs')}>
        <div class="bf-main">
          ${s.why && html`<section class="bf-why">
            <div class="bf-label">왜 중요한가</div>
            <${Rich} text=${s.why} ctx=${richCtx} />
          </section>`}
          <${RedTeam} s=${s} richCtx=${richCtx} mode=${m.mode} />
          <${FullReasoning} s=${s} ctx=${cardCtx} richCtx=${richCtx} />
        </div>
        ${figs.length > 0 && html`<aside class="bf-figs" aria-label="코드가 계산한 수치">
          <div class="bf-figs-cap"><span><${Icon} name="shieldCheck" size=${13} />코드가 계산한 수치</span>
            ${m.focus?.period_new && html`<span class="num">${periodLabel(m.focus.period_new)}</span>`}</div>
          ${figs.map((f, i) => html`<${Figure} f=${f} compact=${i > 0} key=${f.key} />`)}
          ${firmWide && html`<p class="bf-figs-note">${m.mode === 'fund' ? 'N-PORT는 이 펀드 한 개의 분기말 보유내역입니다. 위탁 계좌 기준은 수탁 자료로 확인합니다.'
            : m.mode === 'account' ? '올린 계좌 보유내역 파일로 계산한 이 계좌 한 개의 수치입니다. 13F(운용사 전체) 수치가 아닙니다.'
            : '13F는 운용사 전체 계좌를 합친 수치입니다. 위탁 계좌 기준은 수탁 자료로 확인합니다.'}
            ${m.mode === 'manager' && ctx.accountExample && html` <a class="bf-figs-link" href=${runPath(ctx.accountExample.run_id)}>계좌 파일로 점검한 예시 보기<${Icon} name="arrowRight" size=${12} /></a>`}</p>`}
        </aside>`}
      </div>

      <footer class=${cx('bf-foot', ask && 'has-ask')}>
        ${ask && html`<${ReviewAsk} q=${ask} evId=${askEv} seen=${seen} nudge=${nudge} onOpen=${() => openEv(askEv)} onDismiss=${() => setNudge(false)} richCtx=${richCtx} />`}
        <${EvidenceRefs} ids=${s.evidenceIds} ctx=${cardCtx} label="근거 자료" />
        <${ReviewControls} s=${s} ctx=${ctx} onApprove=${onApprove} needReason=${needReason} />
        <${ReviewHistory} entries=${m.reviewLog?.bySignal?.[s.id]} />
      </footer>
      </div>`}
    </li>`;
}

/** 버린 신호: 숨기지 않고 이유와 함께 남긴다 */
function Discarded({ m, ctx }) {
  const richCtx = { onEvidence: ctx.openEvidence, assumptionById: m.assumptionById };
  if (!m.discarded.length) {
    return html`<p class="bf-quiet"><${Icon} name="minus" size=${14} />이번 점검에서 버린 신호는 없습니다. 버린 신호가 생기면 이유와 함께 여기에 남깁니다.</p>`;
  }
  return html`
    <details class="bf-discard card">
      <summary>
        <${Icon} name="chevronRight" size=${16} class="bf-discard-caret" />
        <span class="bf-discard-title">버린 신호 <span class="count num">${m.discarded.length}</span></span>
        <span class="bf-discard-sub">버린 신호와 이유를 남깁니다.</span>
        <span class="bf-discard-toggle"><span class="when-closed">펼치기</span><span class="when-open">접기</span></span>
      </summary>
      <ul class="bf-discard-list">
        ${m.discarded.map(d => {
          const jd = DIRECTION[d.judgment?.label];
          // 버린 신호에서 반대 측의 '유지'는 '버린 판단이 맞다'는 뜻이다(신호를 유지한다는 뜻이 아니다)
          const rt = DISCARD_VERDICT[d.verdict?.verdict] || REDTEAM[d.verdict?.verdict] || REDTEAM.NOT_REVIEWED;
          return html`<li class="bf-discard-item" key=${d.id} id=${'sig-' + d.id}>
            <div class="bf-discard-head">
              ${/^S\d+$/.test(d.id) && html`<span class="mono bf-discard-id" title="신호 번호">${d.id}</span>`}
              <span class="bf-discard-name">${plain(d.headline)}</span>
              ${isProposed(d, m) && html`<${OwnBadge} />`}
            </div>
            <div class="bf-discard-chips">
              ${jd && html`<span class="bf-pair"><span class=${'bf-pair-label tone-' + AGENTS.investigator.tone}>조사 판정</span><${Chip} def=${jd} /></span>`}
              <span class="bf-pair"><span class=${'bf-pair-label tone-' + AGENTS.redteam.tone}>반대 측</span><${Chip} def=${rt} title=${rt.blurb || undefined} /></span>
            </div>
            ${d.reason && html`<div class="bf-discard-reason"><span class="bf-label">버린 이유</span><${Rich} text=${d.reason} ctx=${richCtx} /></div>`}
          </li>`;
        })}
      </ul>
    </details>`;
}

/** 검토 현황과 저장 */
function ReviewBar({ m, ctx, onNeedReason }) {
  const [saving, setSaving] = useState(false);
  const picks = m.topSignals.map(s => ctx.review?.[s.id]?.decision);
  const approved = picks.filter(d => d === 'approve').length, rejected = picks.filter(d => d === 'reject').length;
  const decided = approved + rejected, total = m.topSignals.length;
  const savedAt = Object.values(m.review || {}).map(r => r?.at).filter(Boolean).sort().at(-1);
  const own = ctx.reviewScope === 'visitor';   // 공개 주소: 검토가 이 방문자에게만 보인다
  const dirty = m.topSignals.some(s => {
    const now = ctx.review?.[s.id] || {}, was = m.review?.[s.id] || {};
    return (now.decision || null) !== (was.decision || null) || String(now.memo || '').trim() !== String(was.memo || '').trim();
  });
  const [name, setName] = useState(ctx.reviewer || '');
  const save = async () => {
    // 기각에는 사유를 받는다: 비어 있으면 저장하지 않고 그 칸으로 간다
    const need = rejectsWithoutReason(m.topSignals, ctx.review);
    if (need.length) { onNeedReason(need); return; }
    setSaving(true);
    try { await ctx.saveReview(name); } finally { setSaving(false); }
  };
  const log = m.reviewLog;
  return html`
    <section class="bf-savebar card" id="bf-review" aria-label="담당자 검토 현황">
      <div class="bf-savebar-text">
        <div class="bf-savebar-title"><${Icon} name="user" size=${15} />담당자 검토
          <span class="bf-pips" aria-hidden="true">${picks.map(d => html`<i class=${cx(d === 'approve' && 'is-approve', d === 'reject' && 'is-reject')}></i>`)}</span>
        </div>
        <div class="bf-savebar-sub">
          <span>신호 <b class="num">${total}</b>건 중 <b class="num">${decided}</b>건을 결정했습니다</span>
          ${decided > 0 && html`<span class="bf-savebar-split num">승인 ${approved} · 기각 ${rejected}</span>`}
          ${savedAt && html`<span class="bf-savebar-split num">마지막 저장 ${dateTime(savedAt)}</span>`}
          ${dirty && html`<span class="bf-savebar-split bf-savebar-dirty" title=${own
            ? '다른 화면에 다녀와도 이 브라우저에 남아 있습니다. 저장하면 검토 기록에 남고 내려받는 파일에 실립니다.'
            : '다른 화면에 다녀와도 이 브라우저에 남아 있습니다. 저장해야 다른 담당자도 볼 수 있습니다.'}>저장하지 않은 변경이 있습니다 · 이 브라우저에 임시 보관 중</span>`}
        </div>
        ${own && html`<div class="bf-savebar-scope">공개 시연에서는 저장한 검토와 검토자 이름이 이 브라우저에서만 보입니다. 다른 방문자에게는 보이지 않습니다.</div>`}
        ${log && html`<div class=${cx('bf-savebar-log', log.verified === false && 'is-bad')}
          title="검토를 저장할 때마다 시각·검토자·결정·메모를 한 줄씩 덧붙이고, 앞 줄의 해시를 이어 받아 SHA-256 해시를 매깁니다. 앞의 기록을 고치면 해시가 맞지 않습니다.">
          <${Icon} name=${log.verified === false ? 'alert' : 'shieldCheck'} size=${13} />
          <span>검토 기록 <b class="num">${log.count}</b>건 · ${log.verified === false ? '해시 체인이 맞지 않습니다. 저장된 기록이 바뀌었을 수 있습니다.'
            : log.verified ? '해시 체인 확인됨' : '저장할 때마다 덧붙여 남깁니다'}</span></div>`}
      </div>
      <div class="bf-savebar-act">
        <label class="bf-reviewer">
          <span class="bf-reviewer-k">검토자</span>
          <input class="input" type="text" maxlength="40" value=${name} placeholder="이름 (선택)" autocomplete="name"
            title="검토 기록과 내보낸 파일에 함께 남습니다. 이 브라우저에 기억합니다."
            onInput=${e => setName(e.target.value)} onChange=${e => ctx.setReviewer(e.target.value)} onBlur=${e => ctx.setReviewer(e.target.value)} />
        </label>
        <button type="button" class="btn btn-primary" onClick=${save} disabled=${saving || !dirty} aria-busy=${saving ? 'true' : undefined}>
          ${saving ? '저장하는 중' : !dirty && savedAt ? html`<${Icon} name="check" />저장됨` : '검토 저장'}</button>
      </div>
    </section>`;
}

/** 읽기 전용 데모에서 검토 저장 띠 자리: 담당자 검토가 무엇인지와, 이 데모에서는 꺼 두었다는 것만 알린다 */
const ReviewOff = () => html`
  <section class="bf-savebar card bf-savebar-off" aria-label="담당자 검토">
    <div class="bf-savebar-text">
      <div class="bf-savebar-title"><${Icon} name="user" size=${15} />담당자 검토</div>
      <div class="bf-savebar-sub"><span>운영 화면에서는 담당자가 신호마다 승인하거나 기각하고 메모를 남깁니다. 이 읽기 전용 데모에서는 검토 기능을 꺼 두었습니다.</span></div>
    </div>
  </section>`;

/** 지난 점검 대비: 권고와, 상태가 바뀐 가정(전 → 지금, 바뀐 까닭). 지난 점검이 없으면 조용한 한 줄.
 *  지난 점검 기록 자체가 없는 예전 실행에는 그리지 않는다(첫 점검인지 알 수 없다). */
function SinceLast({ m, ctx }) {
  const pr = m.previousReview;
  if (!pr) return null;
  if (!pr.found) {
    return html`<p class="bf-quiet bf-first"><${Icon} name="history" size=${14} />첫 점검입니다. 다음 점검부터 지난 점검과 달라진 점을 여기에 함께 보여 줍니다.</p>`;
  }
  const richCtx = { onEvidence: ctx.openEvidence, assumptionById: m.assumptionById };
  const changes = m.changesSinceLast || [];
  const was = RECOMMENDATION[pr.recommendation], now = RECOMMENDATION[m.recommendation];
  // 점검일은 한국 시각: 실행 번호(서버 현지 시각 KST)로 정한다. 예전 기록의 reviewed_on 은 UTC 날짜였다
  const day = runIdTime(pr.runId).slice(0, 10) || pr.reviewedOn;
  // 과거 시점으로 다시 본 점검이면 그 기준 시점이 점검한 날보다 뜻이 있다
  const when = [pr.asOf ? `${pr.asOf} 기준 점검` : day && `${day} 점검`, periodRange(pr.periodOld, pr.periodNew)].filter(Boolean).join(' · ');
  const status = (code, past) => (ASSUMPTION_STATUS[code] ? html`<${Chip} def=${ASSUMPTION_STATUS[code]} dot outline=${past} />` : html`<span class="faint">기록 없음</span>`);
  // 지난 점검 기록이 보관 폴더로 옮겨졌으면(서버가 available: false 로 알린다) 링크 대신 그렇다고만 적는다. 아직 모르면 둘 다 그리지 않는다
  const open = pr.runId ? runAvailable(pr.runId, ctx.runs, pr.available) : null;
  // 선정 논리(또는 확정한 가정)가 다른 지난 점검: 권고·가정 상태를 견주지 않는다(서버 brief.since_last.comparable = false)
  const skip = m.brief?.since_last?.comparable === false ? m.brief.since_last : null;
  return html`
    <section class="bf-since card" aria-label="지난 점검 대비">
      <header class="bf-since-hd">
        <span class="bf-since-title"><${Icon} name="history" size=${15} />지난 점검 대비</span>
        ${when && html`<span class="bf-since-when num">${when}</span>`}
        ${open === true ? html`<a class="bf-since-open" href=${runPath(pr.runId)} title="지난 점검을 이 화면에서 엽니다">지난 점검${day ? `(${day.slice(5)})` : ''} 열기<${Icon} name="arrowRight" size=${13} /></a>`
          : open === false && html`<span class="bf-since-archived" title=${ARCHIVED_RUN_TIP}>${ARCHIVED_RUN}</span>`}
      </header>
      ${skip ? html`<ul class="bf-since-list"><li class="bf-since-row is-none">
          <span class="bf-since-k"><span class="bf-since-name">비교</span></span>
          <span class="bf-since-note">${skip.reason === 'assumptions_changed'
            ? '지난 점검과 가정의 기준(기준값이나 점검한 가정)이 달라 권고와 가정 상태를 견주지 않았습니다. 이번 결과는 이번에 확정한 기준으로만 판단했습니다.'
            : `${skip.message || '지난 점검과 선정 논리가 달라 비교하지 않음'}. 권고와 가정 상태는 이번 선정 논리로만 판단했습니다.`}</span>
        </li></ul>` : html`<ul class="bf-since-list">
        ${was && now && html`<li class="bf-since-row">
          <span class="bf-since-k"><span class="bf-since-name">권고</span></span>
          <span class="bf-since-move"><${Chip} def=${was} outline /><${Icon} name="arrowRight" size=${13} /><${Chip} def=${now} /></span>
          <span class="bf-since-note">${was === now ? '지난 점검과 같습니다.' : '권고가 바뀌었습니다.'}</span>
        </li>`}
        ${changes.map(c => {
          const a = m.assumptionById[c.assumption_id];
          return html`<li class="bf-since-row" key=${c.assumption_id}>
            <span class="bf-since-k">${a ? html`<${AssumptionTag} a=${a} onOpen=${() => ctx.setTab('assumptions', 'asm-' + a.id)} />` : html`<span class="bf-since-name">가정</span>`}</span>
            <span class="bf-since-move">${status(c.previous, true)}<${Icon} name="arrowRight" size=${13} />${status(c.current, false)}</span>
            <span class="bf-since-note">${c.note ? inline(plain(c.note), richCtx) : ''}</span>
          </li>`;
        })}
        ${!changes.length && html`<li class="bf-since-row is-none">
          <span class="bf-since-k"><span class="bf-since-name">가정</span></span>
          <span class="bf-since-note">상태가 바뀐 가정은 없습니다.</span>
        </li>`}
      </ul>`}
    </section>`;
}

/* ── 상태별 화면 ──────────────────────────────────────────────────────────────────── */

function Waiting({ m, ctx }) {
  const phase = m.activity.at(-1)?.label;
  const facts = [
    m.assumptions.length > 0 && `가정 ${m.assumptions.length}개`,
    m.evidenceList.length > 0 && `근거 자료 ${m.evidenceList.length}건`,
  ].filter(Boolean);
  return html`
    <div class="bf">
      <section class="bf-state card">
        <span class="bf-state-mark tone-info"><span class="dot dot-live"></span></span>
        <div class="bf-state-text">
          <h3>요약 보고서를 준비하고 있습니다</h3>
          <p>조사와 반대 측 검증이 끝나면 살아남은 신호가 여기에 정리됩니다.
            ${phase && html` 지금은 <b>${phase}</b> 단계입니다.`}${facts.length > 0 && html` 지금까지 ${facts.join(', ')}${josa(facts.at(-1), '을')} 모았습니다.`}</p>
        </div>
        <button type="button" class="btn" onClick=${() => ctx.setTab('activity')}>조사 과정 보기<${Icon} name="arrowRight" /></button>
      </section>
      <div class="bf-ghosts" aria-hidden="true">
        ${[0, 1].map(i => html`<div class="bf-ghost card" key=${i}>
          <${Skeleton} w=${32} h=${32} />
          <div class="bf-ghost-lines"><${Skeleton} w=${'22%'} h=${10} /><${Skeleton} w=${i ? '48%' : '62%'} h=${18} /><${Skeleton} w=${'90%'} h=${10} /><${Skeleton} w=${'74%'} h=${10} /></div>
        </div>`)}
      </div>
    </div>`;
}

function NoBrief({ m, ctx }) {
  return html`
    <div class="bf">
      <section class="bf-state card">
        <span class="bf-state-mark tone-neutral"><${Icon} name="doc" size=${20} /></span>
        <div class="bf-state-text">
          <h3>요약 보고서가 만들어지지 않았습니다</h3>
          <p>실행이 끝까지 진행되지 않아 신호를 정리하지 못했습니다. 어디까지 진행됐는지는 조사 과정에서 볼 수 있습니다.</p>
        </div>
        <button type="button" class="btn" onClick=${() => ctx.setTab('activity')}>조사 과정 보기<${Icon} name="arrowRight" /></button>
      </section>
    </div>`;
}

export function Brief({ m, ctx }) {
  // 저장하려 했을 때 기각 사유가 비어 있던 신호: 그 칸에 안내를 적고 첫 칸으로 초점을 옮긴다
  const [needReason, setNeedReason] = useState(null);       // null | { ids, seq }
  useEffect(() => {
    if (!needReason) return;
    let timer = null;
    const find = tries => {                               // 접혀 있던 카드는 펴진 뒤에 사유 칸이 생긴다
      const el = document.querySelector(`#sig-${needReason.ids[0]} .bf-memo`);
      if (!el) { if (tries > 0) timer = setTimeout(() => find(tries - 1), 40); return; }
      el.scrollIntoView({ block: 'center', behavior: 'smooth' });
      el.focus({ preventScroll: true });
    };
    find(10);
    return () => clearTimeout(timer);
  }, [needReason]);
  if (m.running) return html`<${Waiting} m=${m} ctx=${ctx} />`;
  if (!m.brief) return html`<${NoBrief} m=${m} ctx=${ctx} />`;
  const total = m.topSignals.length;
  const askReason = ids => { setNeedReason({ ids, seq: Date.now() }); ctx.notify('기각한 신호의 사유를 적어 주십시오', 'bad'); };
  return html`
    <div class="bf">
      <${SinceLast} m=${m} ctx=${ctx} />
      <${FundPerformance} m=${m} ctx=${ctx} />
      <${FundComposition} m=${m} ctx=${ctx} />
      <h2 class="section-title bf-title">
        <span>${REMAINING_SIGNALS}</span>${total > 0 && html`<span class="count num">${total}</span>`}
        ${total > 0 && html`<span class="bf-title-note"><${SignalSplit} signals=${m.topSignals} /><span>영향이 큰 순서</span></span>`}
      </h2>

      ${total > 0 ? html`
        <ol class="bf-list">
          ${m.topSignals.map((s, i) => html`<${SignalCard} s=${s} rank=${i + 1} m=${m} ctx=${ctx} key=${s.id} needReason=${Boolean(needReason?.ids.includes(s.id))} />`)}
        </ol>
        ${READONLY ? html`<${ReviewOff} />` : html`<${ReviewBar} m=${m} ctx=${ctx} onNeedReason=${askReason} />`}`
      : html`
        <section class="bf-state card">
          <span class="bf-state-mark tone-good"><${Icon} name="shieldCheck" size=${20} /></span>
          <div class="bf-state-text">
            <h3>${REMAINING_SIGNALS}가 없습니다</h3>
            <p>버린 신호와 그 이유는 아래에 있고, 가정별 판정은 가정 점검에서 볼 수 있습니다.</p>
          </div>
          <button type="button" class="btn" onClick=${() => ctx.setTab('assumptions')}>가정 점검 보기<${Icon} name="arrowRight" /></button>
        </section>`}

      <${Discarded} m=${m} ctx=${ctx} />

      ${m.ddq.length > 0 && html`
        <button type="button" class="bf-next card" onClick=${() => ctx.setTab('questions')}>
          <span class="bf-next-icon"><${Icon} name="help" size=${18} /></span>
          <span class="bf-next-text">
            <b>추가 질의 ${m.ddq.length}건${m.ddq.some(q => q?.priority === 'must') ? html`<span class="bf-next-must"> · 필수 ${m.ddq.filter(q => q?.priority === 'must').length}건</span>` : ''}</b>
            <span>${m.mode === 'account' ? '올린 계좌 자료로 확인할 수 없는 것은 운용사 면담에서 물을 추가 질의로 정리했습니다.' : '공시로 확인할 수 없는 것은 운용사 면담에서 물을 추가 질의로 정리했습니다.'}</span>
          </span>
          <span class="bf-next-go">추가 질의 보기<${Icon} name="arrowRight" /></span>
        </button>`}
    </div>`;
}
