// 실행 문서(/api/runs/{id}) → 화면이 쓰는 모델. 화면 코드는 원본 문서 대신 이 모델을 읽는다.
// 필드가 없는 예전 실행도 깨지지 않게 모든 접근에 기본값을 둔다.
import { METRICS, MANDATE_RULES, SIGNAL_CODES, metricLabel, PHASES } from './labels.js';
import { isNum, num, quarter, issuerName } from './format.js';

const list = v => (Array.isArray(v) ? v : []);
const byId = (items, key = 'id') => Object.fromEntries(list(items).filter(x => x && x[key] != null).map(x => [x[key], x]));

/** 근거 자료의 종류. 서버가 type 을 주면 그대로, 없으면 데이터 모양으로 추정한다. */
export function evidenceType(e) {
  if (e?.type) return e.type;
  const d = e?.data || {};
  if (Array.isArray(d.assumptions)) return 'assumptions';
  if (d.edgar_entities || d.iapd_firms) return 'manager_search';
  if (Array.isArray(d.quarters)) return 'quarter_list';
  if (Array.isArray(d.checks)) return 'checks';
  if (Array.isArray(d.rows) && d.rows[0] && typeof d.rows[0] === 'object' && 'net_flow_ratio' in d.rows[0]) return 'trend';
  if ('price_effect_usd' in d && 'period_old' in d && !('cusip' in d)) return 'compare';
  if ('cusip' in d && 'weight_new' in d) return 'position';
  if ('crd' in d && 'sec_registered' in d) return 'adviser';
  if (e?.kind === 'filing') return 'filing';
  return 'other';
}

/** 가정의 짧은 이름: 서버가 label 을 주면 그대로, 없으면 지표 이름과 기준으로 만든다. */
function assumptionLabel(a) {
  if (a.label) return a.label;
  if (a.metric && a.metric !== 'qualitative' && METRICS[a.metric]) return METRICS[a.metric].short || METRICS[a.metric].label;
  const s = (a.statement || '').replace(/[.。]\s*$/, '');
  return s.length > 16 ? s.slice(0, 15) + '…' : s;
}

/** 후보 신호의 제목. 코드가 붙인 원제목은 예전 실행에서 내부 이름이나 단정하는 말이 섞여 있어,
 *  신호 종류와 사실 값으로 다시 만든다(운용사 전체 자료이므로 가이드라인을 어겼다고 쓰지 않는다). */
export function signalTitle(raw, assumptionById = {}) {
  if (!raw) return '후보 신호';
  const f = raw.facts || {};
  const kind = SIGNAL_CODES[raw.code];
  // 종목 이름: 사실 값에 없으면(예전 실행) 원제목의 쌍점 뒤에서 가져온다. 내부 이름이 섞인 꼬리는 쓰지 않는다.
  const tail = String(raw.title || '').split(':').slice(1).join(':').replace(/\s*\(.*$/, '').trim();
  const issuer = issuerName(f.issuer || (/^[A-Z0-9][A-Z0-9 &.,'/-]+$/.test(tail) ? tail : ''));
  switch (raw.code) {
    case 'ASSUMPTION_CHECK_FAIL':
      return `${kind}: ${assumptionById[f.assumption_id]?.label || f.assumption_label || METRICS[f.metric]?.short || METRICS[f.metric]?.label || '수치 기준'}`;
    case 'MANDATE_BREACH':
      return `${MANDATE_RULES[f.rule]?.label || '가이드라인 조항'} · 운용사 전체 기준`;
    case 'POSITION_COUNT_SHIFT':
      return isNum(f.n_old) && isNum(f.n_new) ? `${kind}: ${num(f.n_old)}개 → ${num(f.n_new)}개` : kind;
    case 'AMENDED_FILING': case 'LATE_FILING':
      return f.period ? `${quarter(f.period)} ${kind}` : kind;
    default:
      if (kind) return issuer ? `${kind}: ${issuer}` : kind;
      return '후보 신호';
  }
}

/** 실행 기록 이벤트 → 단계별 활동 목록. 도구 호출과 그 결과를 한 항목으로 묶는다.
 *  기록에는 호출 번호가 없어, 같은 에이전트의 같은 도구 호출을 온 순서대로 줄 세워 결과와 짝짓는다.
 *  - 한꺼번에 나간 호출 여러 개(동시 호출)는 결과도 그 순서로 온다 → 앞에서부터 짝짓는다.
 *  - 결과 없이 묻힌 호출 뒤에 다시 호출한 경우, 결과는 실행을 시작한 시각에 가장 가까운(나중) 호출의 것이다.
 *    앞의 호출은 'unanswered'(결과가 기록되지 않음)로 둔다. */
export function buildActivity(events) {
  const phases = [];
  let cur = null;
  const pending = new Map(); // agent|tool → 아직 결과가 오지 않은 호출들(온 순서)
  const push = item => { if (!cur) { cur = { name: 'start', title: '', t0: 0, items: [] }; phases.push(cur); } cur.items.push(item); };
  const abandon = agent => {
    for (const [key, q] of pending) {
      if (agent && !key.startsWith(agent + '|')) continue;
      q.forEach(x => { x.status = 'unanswered'; });
      pending.delete(key);
    }
  };
  for (const e of list(events)) {
    if (!e || typeof e !== 'object') continue;
    if (e.kind === 'phase') {
      abandon(null);                                           // 단계가 넘어가면 남은 호출은 결과가 오지 않는다
      if (cur) cur.t1 = e.t;
      cur = { name: e.name, title: e.title, n: PHASES[e.name]?.n, label: PHASES[e.name]?.label || e.title, t0: e.t, items: [] };
      phases.push(cur);
    } else if (e.kind === 'text' || e.kind === 'thinking') {
      push({ kind: 'say', t: e.t, agent: e.agent, text: e.text, thinking: e.kind === 'thinking' });
    } else if (e.kind === 'tool_call') {
      const item = { kind: 'tool', t: e.t, agent: e.agent, tool: e.tool, input: e.input || {}, status: 'running' };
      const key = `${e.agent}|${e.tool}`;
      if (!pending.has(key)) pending.set(key, []);
      pending.get(key).push(item);
      push(item);
    } else if (e.kind === 'tool_result') {
      const key = `${e.agent}|${e.tool}`;
      const q = pending.get(key) || [];
      const patch = { status: e.ok ? 'ok' : 'rejected', ms: e.ms, output: e.output, error: e.error,
                      evidenceId: e.output?.evidence_id || null, t1: e.t };
      if (!q.length) { push({ kind: 'tool', t: e.t, agent: e.agent, tool: e.tool, input: {}, ...patch }); continue; }
      const started = (isNum(e.t) ? e.t : Infinity) - (isNum(e.ms) ? e.ms / 1000 : 0);      // 실행을 시작한 시각
      let at = 0;
      q.forEach((x, i) => { if (isNum(x.t) && x.t <= started + 0.05) at = i; });           // 그 시각까지 나간 마지막 호출
      while (at > 0 && isNum(q[at].t) && isNum(q[at - 1].t) && q[at].t - q[at - 1].t <= 0.3) at -= 1;   // 같이 나간 묶음의 맨 앞
      q.splice(0, at).forEach(x => { x.status = 'unanswered'; });
      Object.assign(q.shift(), patch);
      if (!q.length) pending.delete(key);
    } else if (e.kind === 'session_end') {
      abandon(e.agent);
    } else if (e.kind === 'nudge') {
      push({ kind: 'nudge', t: e.t, agent: e.agent, text: e.text });
    } else if (e.kind === 'error') {
      push({ kind: 'error', t: e.t, agent: e.agent, text: e.error });
    } else if (e.kind === 'usage') {
      if (cur) (cur.usage ||= []).push(e);
    }
  }
  const last = list(events).at(-1);
  if (cur && cur.t1 == null && last) cur.t1 = last.t;
  return phases;
}

/** 모델 비용 합계. 새 실행은 요청마다 늘어난 금액을 기록한다(cost_basis: 'delta').
 *  예전 실행은 세션 누적값을 기록했으므로, 에이전트별로 가장 큰 값 하나만 더한다(그대로 더하면 이중 합산). */
function runCost(usage) {
  if (usage.some(u => u.cost_basis === 'delta')) return usage.reduce((s, u) => s + (u.cost_usd_list_price || 0), 0);
  const byAgent = {};
  for (const u of usage) byAgent[u.agent] = Math.max(byAgent[u.agent] || 0, u.cost_usd_list_price || 0);
  return Object.values(byAgent).reduce((s, v) => s + v, 0);
}

/** 실행 통계: 걸린 시간, 모델 비용(정가 환산), 도구 호출 수. 호출 수는 화면의 활동 목록(activity)과 같은 기준으로 센다. */
export function buildStats(events, activity = buildActivity(events)) {
  const ev = list(events);
  const usage = ev.filter(e => e?.kind === 'usage');
  const tools = activity.flatMap(p => p.items).filter(x => x.kind === 'tool');
  const lookups = tools.filter(x => !String(x.tool).startsWith('submit_'));
  return {
    durationSec: ev.length && isNum(ev.at(-1)?.t) ? ev.at(-1).t : null,
    costUsd: usage.length ? runCost(usage) : null,
    toolCalls: tools.length,
    lookups: lookups.length,
    lookupsByAgent: lookups.reduce((m, x) => (m[x.agent] = (m[x.agent] || 0) + 1, m), {}),
    rejections: tools.filter(x => x.status === 'rejected').length,
  };
}

const TOOL_EVIDENCE_TYPE = {
  search_manager: 'manager_search', list_quarters: 'quarter_list', compare_quarters: 'compare', position_detail: 'position',
  trend: 'trend', adviser_profile: 'adviser', evaluate_assumptions: 'checks',
};
const NOT_DATA = new Set(['evidence_id', 'hint', 'note', 'as_of']);

/** 실행 중에는 결과 문서가 비어 있다. 지금까지 흘러온 실행 기록에서 가정·점검·신호·판정·근거를 되살려
 *  화면이 진행 상황을 그대로 보여 줄 수 있게 한다. 끝난 실행은 저장된 값을 그대로 쓴다. */
export function hydrate(doc, activity = buildActivity(doc?.events)) {
  const r = { ...(doc?.result || {}) };
  if (r.status !== 'running') return r;
  const evidence = new Map();
  for (const it of activity.flatMap(p => p.items)) {
    if (it.kind !== 'tool' || it.status !== 'ok') continue;
    const input = it.input || {}, out = it.output || {};
    if (it.tool === 'submit_assumptions') r.assumptions = list(input.assumptions);
    if (it.tool === 'evaluate_assumptions') r.checks = list(out.checks);
    if (it.tool === 'screen_signals') {
      r.signals = list(out.signals);
      r.focus = { cik: input.cik, crd: input.crd, period_old: input.period_old, period_new: input.period_new };
    }
    if (it.tool === 'submit_assessment') r.assessment = input;
    if (it.tool === 'submit_verdicts') r.verdicts = input;
    if (out.evidence_id && !evidence.has(out.evidence_id)) {
      const data = it.tool === 'submit_assumptions' ? { assumptions: list(input.assumptions) }
        : Object.fromEntries(Object.entries(out).filter(([k]) => !NOT_DATA.has(k)));
      evidence.set(out.evidence_id, { id: out.evidence_id, kind: 'computed', title: '', data, derived_from: [],
        type: it.tool === 'submit_assumptions' ? 'assumptions' : TOOL_EVIDENCE_TYPE[it.tool] });
    }
  }
  r.evidence = [...evidence.values()];
  return r;
}

/** 분기 추이 행에 최대 종목 비중을 채운다. 추이 자료에는 없고 분기 비교 자료들에 흩어져 있다. */
function withMaxWeight(rows, compares) {
  const byPeriod = new Map();
  for (const e of compares) {
    const d = e.data || {};
    for (const [key, side] of [['period_old', 'old'], ['period_new', 'new']]) {
      const w = d.max_position?.[side]?.weight;
      if (d[key] && isNum(w)) byPeriod.set(d[key], w);
    }
  }
  return rows.map(row => (isNum(row.max_position_weight) || !byPeriod.has(row.period) ? row : { ...row, max_position_weight: byPeriod.get(row.period) }));
}

export function buildModel(doc) {
  const activity = buildActivity(doc?.events);
  const r = hydrate(doc, activity);
  const input = r.input || {};
  const brief = r.brief || null;
  const checks = byId(r.checks, 'assumption_id');
  const finals = byId(brief?.assumption_status, 'assumption_id');
  const judgments = byId(r.assessment?.judgments, 'signal_id');
  const verdicts = byId(r.verdicts?.verdicts, 'signal_id');
  const rawSignals = byId(r.signals);

  const evidenceList = list(r.evidence).filter(e => e && e.id).map(e => ({ ...e, type: evidenceType(e) }));
  const evidence = byId(evidenceList);

  const assumptions = list(r.assumptions).filter(a => a && a.id).map(a => {
    const c = checks[a.id] || null, f = finals[a.id] || null;
    return {
      ...a,
      label: assumptionLabel(a),
      metricDef: METRICS[a.metric] || null,
      metricLabel: metricLabel(a.metric),
      measurable: a.metric !== 'qualitative' && a.operator !== 'none',
      check: c,                      // { value, status } 코드가 계산한 값
      final: f,                      // { status, summary, evidence_ids } 에이전트의 최종 판정
      status: f?.status || null,
    };
  });
  const assumptionById = byId(assumptions);
  const counts = { HOLDS: 0, WEAKENED: 0, BROKEN: 0, UNVERIFIABLE: 0 };
  assumptions.forEach(a => { if (a.status in counts) counts[a.status] += 1; });

  const toSignal = (sid, extra = {}) => {
    const raw = rawSignals[sid] || null;
    return {
      id: sid,
      raw,                                    // 코드가 고른 후보 신호 { code, title, severity_hint, facts }
      kind: SIGNAL_CODES[raw?.code] || null,  // 신호 종류 이름
      title: signalTitle(raw, assumptionById),  // 코드가 고른 신호의 사람이 읽는 제목(내부 이름 없음)
      judgment: judgments[sid] || null,       // 조사 에이전트 판정 { label, magnitude, confidence, rationale }
      verdict: verdicts[sid] || null,         // 반대 측 판정 { verdict, checks_performed, argument }
      ...extra,
    };
  };
  const topSignals = list(brief?.top_signals).filter(t => t && t.signal_id).map(t => toSignal(t.signal_id, {
    headline: t.headline, why: t.why_it_matters, direction: t.direction,
    assumptionIds: list(t.assumption_ids), evidenceIds: list(t.evidence_ids),
    redteam: t.redteam, redteamNote: t.redteam_note || verdicts[t.signal_id]?.argument || '',
  }));
  const discarded = list(brief?.discarded).filter(d => d && d.signal_id).map(d => {
    const s = toSignal(d.signal_id, { reason: d.reason });
    return { ...s, headline: s.title };
  });

  // 차트용: 가장 긴 분기 추이와, 판정에 쓴 두 분기 비교
  const rowsOf = e => list(e.data?.rows).filter(row => row && typeof row === 'object');
  const trends = evidenceList.filter(e => e.type === 'trend' && rowsOf(e).length).sort((a, b) => rowsOf(b).length - rowsOf(a).length);
  const compares = evidenceList.filter(e => e.type === 'compare' && e.data && typeof e.data === 'object');
  const focus = r.focus || {};
  const compare = compares.find(e => e.data.period_old === focus.period_old && e.data.period_new === focus.period_new) || null;

  const g = r.grounding || null;
  return {
    id: r.run_id, status: r.status, running: r.status === 'running', error: r.error, createdAt: r.created_at || input.created_at,
    manager: input.manager, thesis: input.thesis, asOf: input.as_of, mandate: input.mandate || {},
    synthetic: Boolean(r.source?.synthetic || input.synthetic),
    sourceName: r.source?.name || null,
    focus,
    brief, recommendation: brief?.overall?.recommendation || null,
    headline: brief?.overall?.headline || null, summary: brief?.overall?.summary || '',
    assumptions, assumptionById, counts,
    topSignals, discarded,
    ddq: list(brief?.ddq_questions),
    evidence, evidenceList,
    trend: trends[0] ? withMaxWeight(rowsOf(trends[0]), compares) : null, trendEvidenceId: trends[0]?.id || null,
    compare: compare?.data || null, compareEvidenceId: compare?.id || null,
    grounding: g ? { checked: g.numbers_checked, unmatched: g.numbers_unmatched, pass: g.pass,
                     matched: (g.numbers_checked ?? 0) - (g.numbers_unmatched ?? 0) } : null,
    activity,
    stats: buildStats(doc?.events, activity),
    review: doc?.review || {},
  };
}
