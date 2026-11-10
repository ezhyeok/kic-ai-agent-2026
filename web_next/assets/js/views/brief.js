// 브리프 탭: 반대 측 검증을 거쳐 남은 신호(담당자가 승인·기각), 버린 신호와 이유, 추가 질의로 가는 길.
// 신호 카드와 버린 신호에는 id="sig-<신호 번호>"가 붙는다(근거 서랍의 '인용한 곳'에서 ctx.setTab('brief', 'sig-S2')로 건너온다).
// 권고 카드는 run.js 가 탭 위에 이미 그린다. 여기서는 신호 하나하나의 논거를 5초에 훑고 30초에 읽을 수 있게 그린다.
import { html, cx, useState } from '../lib.js';
import { Chip, EvidenceRefs, AssumptionTag, Icon, Skeleton } from '../ui.js';
import { Rich, inline, plain } from '../rich.js';
import { BulletBar, BarSeries, Sparkline, SplitBar, ChartKey } from '../charts.js';
import { AGENTS, DIRECTION, REDTEAM, REDTEAM_CHECKS, CHECK_STATUS, METRICS, MANDATE_RULES, SIGNAL_METRIC, optionKind, magnitudeWord, confidenceWord } from '../labels.js';
import { num, pct, usd, usdExact, quarter, quarterShort, dateTime, metricValue, measureTexts, passes, issuerName, issuerFull, josa, isNum } from '../format.js';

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
  if (a && a.operator && a.operator !== 'none') return { crit: { metric, operator: a.operator, threshold: a.threshold, threshold_high: a.threshold_high }, word: '기준' };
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

  const { crit, word } = criterionFor(metric, a, facts);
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
    const items = rows.map(r => ({ label: quarterShort(r.period), title: quarter(r.period), value: r[metric], tone: passes(crit, r[metric]) === false ? 'bad' : 'neutral' }));
    const band = op === 'between' && isNum(lo) && isNum(hi) ? { low: lo, high: hi } : null;
    const line = !band && isNum(lo) && (op === '<=' || op === '>=') ? { value: lo } : null;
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
      label: '보유 옵션', title: pos.map(o => `${issuerFull(o.issuer)} ${optionKind(o.put_call)}`).join('\n'),
      value: `${issuerName(pos[0].issuer)} ${optionKind(pos[0].put_call)}${pos.length > 1 ? ` 외 ${pos.length - 1}건` : ''}`,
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
    basisLabel: word, basis: text.criterion,
    bullet: scalar && ['<=', '>=', 'between'].includes(op) && isNum(lo) && (op !== 'between' || isNum(hi))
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
      ${f.basis && html`<span class="bf-fig-basis">${f.basisLabel} <b class="num">${f.basis}</b></span>`}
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

/** 반대 측 검증: 결과, 따져 본 반박, 한 줄 사유. 보라색이 반대 측의 색이다. */
function RedTeam({ s, richCtx }) {
  const code = REDTEAM[s.redteam] ? s.redteam : s.verdict?.verdict;
  const outcome = REDTEAM[code] || null;
  const checks = (s.verdict?.checks_performed || []).filter(c => REDTEAM_CHECKS[c]);
  const word = magnitudeWord(s.judgment?.magnitude);
  if (!outcome && !s.redteamNote && !checks.length) return null;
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
      ${checks.length > 0 && html`<div class="bf-checks">
        <span class="bf-checks-label">따져 본 반박 ${checks.length}가지</span>
        <ul>${checks.map(c => html`<li title="반대 측이 이 가능성을 따져 봤습니다"><${Icon} name="check" size=${12} />${REDTEAM_CHECKS[c]}</li>`)}</ul>
      </div>`}
    </section>`;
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

/** 담당자 검토: 승인·기각(다시 누르면 취소)과 메모 */
function ReviewControls({ s, ctx }) {
  const r = ctx.review?.[s.id] || {};
  const pick = d => ctx.setDecision(s.id, { decision: r.decision === d ? null : d });
  return html`
    <div class="bf-review" role="group" aria-label="담당자 검토">
      <div class="bf-toggle">
        <button type="button" class=${cx('btn btn-sm bf-toggle-btn', r.decision === 'approve' && 'is-on tone-good')}
          aria-pressed=${r.decision === 'approve'} onClick=${() => pick('approve')}><${Icon} name="check" size=${14} />승인</button>
        <button type="button" class=${cx('btn btn-sm bf-toggle-btn', r.decision === 'reject' && 'is-on tone-bad')}
          aria-pressed=${r.decision === 'reject'} onClick=${() => pick('reject')}><${Icon} name="x" size=${14} />기각</button>
      </div>
      <input class="input bf-memo" type="text" aria-label="검토 메모" value=${r.memo || ''}
        placeholder=${r.decision === 'reject' ? '기각 사유를 남겨 주세요' : '메모 (선택)'}
        onInput=${e => ctx.setDecision(s.id, { memo: e.target.value })} />
    </div>`;
}

function SignalCard({ s, rank, m, ctx }) {
  const richCtx = { onEvidence: ctx.openEvidence, assumptionById: m.assumptionById };
  const dir = DIRECTION[s.direction];
  const kind = s.kind;
  const asms = (s.assumptionIds || []).map(id => m.assumptionById[id]).filter(Boolean);
  const figs = buildFigures(s, m);
  const firmWide = s.raw?.code === 'MANDATE_BREACH' || Boolean(s.raw?.facts?.rule);   // 가이드라인 한도와 견준 신호
  const decision = ctx.review?.[s.id]?.decision;
  return html`
    <li class=${cx('bf-sig card', decision === 'reject' && 'is-rejected', decision === 'approve' && 'is-approved')} id=${'sig-' + s.id}>
      <header class="bf-sig-head">
        <span class="bf-rank num" aria-label=${`${rank}순위`}>${rank}</span>
        <div class="bf-sig-title">
          <div class="bf-kicker">${/^S\d+$/.test(s.id) && html`<span class="mono" title="신호 번호">${s.id}</span>`}${kind && html`<span>${kind}</span>`}</div>
          <h3 class="bf-headline">${inline(plain(s.headline || kind || '신호'), richCtx)}</h3>
          <div class="bf-tags">
            ${dir && html`<${Chip} def=${dir} dot />`}
            ${asms.length > 0 && html`<span class="bf-tags-asm"><span class="bf-tags-label">관련 가정</span>${asms.map(a => html`<${AssumptionTag} a=${a} onOpen=${() => ctx.setTab('assumptions', 'asm-' + a.id)} />`)}</span>`}
          </div>
        </div>
      </header>

      <div class=${cx('bf-body', !figs.length && 'no-figs')}>
        <div class="bf-main">
          ${s.why && html`<section class="bf-why">
            <div class="bf-label">왜 중요한가</div>
            <${Rich} text=${s.why} ctx=${richCtx} />
          </section>`}
          <${RedTeam} s=${s} richCtx=${richCtx} />
          <${FullReasoning} s=${s} ctx=${ctx} richCtx=${richCtx} />
        </div>
        ${figs.length > 0 && html`<aside class="bf-figs" aria-label="코드가 계산한 수치">
          <div class="bf-figs-cap"><span><${Icon} name="shieldCheck" size=${13} />코드가 계산한 수치</span>
            ${m.focus?.period_new && html`<span class="num">${quarter(m.focus.period_new)}</span>`}</div>
          ${figs.map((f, i) => html`<${Figure} f=${f} compact=${i > 0} key=${f.key} />`)}
          ${firmWide && html`<p class="bf-figs-note">13F는 운용사 전체 계좌를 합친 수치입니다. 위탁 계좌 기준은 수탁 자료로 확인합니다.</p>`}
        </aside>`}
      </div>

      <footer class="bf-foot">
        <${EvidenceRefs} ids=${s.evidenceIds} ctx=${ctx} label="근거 자료" />
        <${ReviewControls} s=${s} ctx=${ctx} />
      </footer>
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
          const rt = REDTEAM[d.verdict?.verdict] || REDTEAM.NOT_REVIEWED;
          return html`<li class="bf-discard-item" key=${d.id} id=${'sig-' + d.id}>
            <div class="bf-discard-head">
              ${/^S\d+$/.test(d.id) && html`<span class="mono bf-discard-id" title="신호 번호">${d.id}</span>`}
              <span class="bf-discard-name">${d.headline}</span>
            </div>
            <div class="bf-discard-chips">
              ${jd && html`<span class="bf-pair"><span class=${'bf-pair-label tone-' + AGENTS.investigator.tone}>조사 판정</span><${Chip} def=${jd} /></span>`}
              <span class="bf-pair"><span class=${'bf-pair-label tone-' + AGENTS.redteam.tone}>반대 측</span><${Chip} def=${rt} /></span>
            </div>
            ${d.reason && html`<div class="bf-discard-reason"><span class="bf-label">버린 이유</span><${Rich} text=${d.reason} ctx=${richCtx} /></div>`}
          </li>`;
        })}
      </ul>
    </details>`;
}

/** 검토 현황과 저장 */
function ReviewBar({ m, ctx }) {
  const [saving, setSaving] = useState(false);
  const picks = m.topSignals.map(s => ctx.review?.[s.id]?.decision);
  const approved = picks.filter(d => d === 'approve').length, rejected = picks.filter(d => d === 'reject').length;
  const decided = approved + rejected, total = m.topSignals.length;
  const savedAt = Object.values(m.review || {}).map(r => r?.at).filter(Boolean).sort().at(-1);
  const dirty = m.topSignals.some(s => {
    const now = ctx.review?.[s.id] || {}, was = m.review?.[s.id] || {};
    return (now.decision || null) !== (was.decision || null) || String(now.memo || '').trim() !== String(was.memo || '').trim();
  });
  const save = async () => { setSaving(true); try { await ctx.saveReview(); } finally { setSaving(false); } };
  return html`
    <section class="bf-savebar card" aria-label="담당자 검토 현황">
      <div class="bf-savebar-text">
        <div class="bf-savebar-title"><${Icon} name="user" size=${15} />담당자 검토
          <span class="bf-pips" aria-hidden="true">${picks.map(d => html`<i class=${cx(d === 'approve' && 'is-approve', d === 'reject' && 'is-reject')}></i>`)}</span>
        </div>
        <div class="bf-savebar-sub">
          <span>신호 <b class="num">${total}</b>건 중 <b class="num">${decided}</b>건을 결정했습니다</span>
          ${decided > 0 && html`<span class="bf-savebar-split num">승인 ${approved} · 기각 ${rejected}</span>`}
          ${savedAt && html`<span class="bf-savebar-split num">마지막 저장 ${dateTime(savedAt)}</span>`}
          ${dirty && html`<span class="bf-savebar-split bf-savebar-dirty">저장하지 않은 변경이 있습니다</span>`}
        </div>
      </div>
      <button type="button" class="btn btn-primary" onClick=${save} disabled=${saving || !dirty} aria-busy=${saving ? 'true' : undefined}>
        ${saving ? '저장하는 중' : !dirty && savedAt ? html`<${Icon} name="check" />저장됨` : '검토 저장'}</button>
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
          <h3>브리프를 준비하고 있습니다</h3>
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
          <h3>브리프가 만들어지지 않았습니다</h3>
          <p>실행이 끝까지 진행되지 않아 신호를 정리하지 못했습니다. 어디까지 진행됐는지는 조사 과정에서 볼 수 있습니다.</p>
        </div>
        <button type="button" class="btn" onClick=${() => ctx.setTab('activity')}>조사 과정 보기<${Icon} name="arrowRight" /></button>
      </section>
    </div>`;
}

export function Brief({ m, ctx }) {
  if (m.running) return html`<${Waiting} m=${m} ctx=${ctx} />`;
  if (!m.brief) return html`<${NoBrief} m=${m} ctx=${ctx} />`;
  const total = m.topSignals.length;
  return html`
    <div class="bf">
      <h2 class="section-title bf-title">
        <span>선정 논리와 어긋나는 신호</span>${total > 0 && html`<span class="count num">${total}</span>`}
        ${total > 0 && html`<span class="bf-title-note">반대 측 검증을 거쳐 남은 신호 · 영향이 큰 순서</span>`}
      </h2>

      ${total > 0 ? html`
        <ol class="bf-list">
          ${m.topSignals.map((s, i) => html`<${SignalCard} s=${s} rank=${i + 1} m=${m} ctx=${ctx} key=${s.id} />`)}
        </ol>
        <${ReviewBar} m=${m} ctx=${ctx} />`
      : html`
        <section class="bf-state card">
          <span class="bf-state-mark tone-good"><${Icon} name="shieldCheck" size=${20} /></span>
          <div class="bf-state-text">
            <h3>선정 논리와 어긋나는 신호가 없습니다</h3>
            <p>반대 측 검증을 거쳐 남은 신호가 없습니다. 가정별 판정은 가정 점검에서 볼 수 있습니다.</p>
          </div>
          <button type="button" class="btn" onClick=${() => ctx.setTab('assumptions')}>가정 점검 보기<${Icon} name="arrowRight" /></button>
        </section>`}

      <${Discarded} m=${m} ctx=${ctx} />

      ${m.ddq.length > 0 && html`
        <button type="button" class="bf-next card" onClick=${() => ctx.setTab('questions')}>
          <span class="bf-next-icon"><${Icon} name="help" size=${18} /></span>
          <span class="bf-next-text">
            <b>추가 질의 ${m.ddq.length}건</b>
            <span>공시로 확인할 수 없는 것은 운용사 면담에서 물을 추가 질의로 정리했습니다.</span>
          </span>
          <span class="bf-next-go">추가 질의 보기<${Icon} name="arrowRight" /></span>
        </button>`}
    </div>`;
}
