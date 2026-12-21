// 실행 문서(/api/runs/{id}) → 화면이 쓰는 모델. 화면 코드는 원본 문서 대신 이 모델을 읽는다.
// 필드가 없는 예전 실행도 깨지지 않게 모든 접근에 기본값을 둔다.
import { METRICS, MANDATE_RULES, metricLabel, PHASES, signalKindOf, AGENT_ORDER, ACCOUNT_SCOPE, accountText, REDTEAM, REASONING_FLAGS } from './labels.js';
import { isNum, num, quarter, issuerName } from './format.js';
import { reviewLogOf, cleanReviewer } from './confirm.js';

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
 *  신호 종류와 사실 값으로 다시 만든다(운용사 전체 자료이므로 가이드라인을 어겼다고 쓰지 않는다).
 *  mode 가 'fund'(펀드 모드)이면 13F·운용사 전체 대신 N-PORT·펀드 기준으로 부른다. */
export function signalTitle(raw, assumptionById = {}, mode = 'manager') {
  if (!raw) return '후보 신호';
  const f = raw.facts || {};
  const kind = signalKindOf(raw.code, mode);
  // 펀드 모드 신호(FUND_*): 서버가 사실 값으로 만든 한국어 제목(내부 이름 없음)을 그대로 쓴다
  if (String(raw.code || '').startsWith('FUND_')) return String(raw.title || '').trim() || kind || '후보 신호';
  // 종목 이름: 사실 값에 없으면(예전 실행) 원제목의 쌍점 뒤에서 가져온다. 내부 이름이 섞인 꼬리는 쓰지 않는다.
  const tail = String(raw.title || '').split(':').slice(1).join(':').replace(/\s*\(.*$/, '').trim();
  const issuer = issuerName(f.issuer || (/^[A-Z0-9][A-Z0-9 &.,'/-]+$/.test(tail) ? tail : ''));
  switch (raw.code) {
    case 'ASSUMPTION_CHECK_FAIL':
      return `${kind}: ${assumptionById[f.assumption_id]?.label || f.assumption_label || METRICS[f.metric]?.short || METRICS[f.metric]?.label || '수치 기준'}`;
    case 'MANDATE_BREACH':
      return `${MANDATE_RULES[f.rule]?.label || '가이드라인 조항'} · ${mode === 'fund' ? '펀드 기준' : mode === 'account' ? ACCOUNT_SCOPE : '운용사 전체 기준'}`;
    case 'POSITION_COUNT_SHIFT':
      return isNum(f.n_old) && isNum(f.n_new) ? `${kind}: ${num(f.n_old)}개 → ${num(f.n_new)}개` : kind;
    case 'AMENDED_FILING': case 'LATE_FILING': case 'AMENDMENT_APPLIED':
      return f.period ? `${quarter(f.period)} ${kind}` : kind;
    case 'CONFIDENTIAL_OMITTED': case 'TOTALS_MISMATCH': case 'COMBINATION_REPORT': case 'OTHER_MANAGERS_INCLUDED':
      return periodsText(f.periods) ? `${kind}: ${periodsText(f.periods)}` : kind;
    case 'AGENT_PROPOSED':                                     // 에이전트가 직접 등록한 신호: 코드가 숫자를 근거와 대조한 제목을 그대로 쓴다
      return String(raw.title || '').trim() || kind;
    default:
      if (kind) return issuer ? `${kind}: ${issuer}` : kind;
      return '후보 신호';
  }
}

/** 화면에 보일 발화인지: 한국어가 있거나 영어 낱말이 없는 글. GPT(Codex)의 추론 요약은 "**Clarifying 13F count scope**" 같은
 *  영어 소제목뿐이라 담당자가 읽을 말이 아니다. 새 실행은 요약을 요청하지 않고(켜도 reasoning_summary 로 기록만 남는다),
 *  이 거름은 그 전에 저장된 실행과 혹시 영어로만 쓴 발화를 위한 것이다. */
export const readableSay = text => /[가-힣]/.test(String(text ?? '')) || !/[A-Za-z]{3,}/.test(String(text ?? ''));

/** 실행 기록 이벤트 → 단계별 활동 목록. 도구 호출과 그 결과를 한 항목으로 묶는다.
 *  기록에는 호출 번호가 없어, 같은 에이전트의 같은 도구 호출을 온 순서대로 줄 세워 결과와 짝짓는다.
 *  - 한꺼번에 나간 호출 여러 개(동시 호출)는 결과도 그 순서로 온다 → 앞에서부터 짝짓는다.
 *  - 결과 없이 묻힌 호출 뒤에 다시 호출한 경우, 결과는 실행을 시작한 시각에 가장 가까운(나중) 호출의 것이다.
 *    앞의 호출은 'unanswered'(결과가 기록되지 않음)로 둔다. */
export function buildActivity(events) {
  const phases = [];
  let cur = null;
  const pending = new Map(); // agent|tool → 아직 결과가 오지 않은 호출들(온 순서)
  const held = [];           // 첫 단계가 시작되기 전에 온 기록(올린 파일을 읽음): 첫 단계의 맨 위에 둔다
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
      cur = { name: e.name, title: e.title, n: PHASES[e.name]?.n, icon: PHASES[e.name]?.icon, label: PHASES[e.name]?.label || e.title, t0: e.t, items: held.splice(0) };
      phases.push(cur);
    } else if (e.kind === 'text' || e.kind === 'thinking') {
      if (readableSay(e.text)) push({ kind: 'say', t: e.t, agent: e.agent, text: e.text, thinking: e.kind === 'thinking' });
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
    } else if (e.kind === 'plan') {                              // 에이전트가 밝힌 조사·검증 계획(change: 계획을 바꿈)
      push({ kind: 'plan', t: e.t, agent: e.agent, text: e.text, change: Boolean(e.change) });
    } else if (e.kind === 'assumptions_loaded') {                // 담당자가 확정한 가정을 불러와 분해 단계를 건너뜀
      push({ kind: 'loaded', t: e.t, agent: e.agent, count: e.count, fromRun: e.from_run || null, text: e.text });
    } else if (e.kind === 'followup_requested') {                // 반대 측 추가 조사 요청 → 요약 보고서 전에 조사 에이전트가 다시 조회
      push({ kind: 'followup', stage: 'request', t: e.t, agent: e.agent, requests: list(e.requests), maxLookups: e.max_lookups, text: e.text });
    } else if (e.kind === 'followup_done') {                     // 다시 조회한 결과와 신호별로 다시 정한 판정
      push({ kind: 'followup', stage: 'done', t: e.t, agent: e.agent, status: e.status, items: list(e.items), lookups: e.lookups,
            tools: list(e.tools), changed: e.changed, text: e.text });
    } else if (e.kind === 'holdings_file_loaded') {              // 올린 위탁 계좌 보유내역 파일을 읽음(실행 기록의 맨 앞, 해시 체인 안)
      const item = { kind: 'file', t: e.t, agent: e.agent, fileName: e.file_name || '', account: e.account || '', rows: e.rows,
                     periods: list(e.periods), sample: Boolean(e.sample), sha256: e.file_sha256 || null };
      if (cur) push(item); else held.push(item);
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
  // 금액이 없는 기록(구독 크레딧으로 돈 실행 등)이 하나라도 있으면 합계를 알 수 없다. 0으로 치지 않는다.
  if (usage.some(u => !isNum(u.cost_usd_list_price))) return null;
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
    ...usageTotals(usage),            // tokens { input, output }, subscription (아래 덧붙인 구역)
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

/** 운용사명을 가린 평가용 실행(result.blind, diligent/blind.py): 별칭 → 실제 이름 표와 누출 점검 결과. 아니면 null */
function blindOf(b) {
  if (!b || typeof b !== 'object' || !b.enabled) return null;
  const scan = b.leak_scan && typeof b.leak_scan === 'object' ? b.leak_scan : null;
  return {
    aliases: list(b.aliases).filter(a => a && a.alias).map(a => ({ alias: String(a.alias), real: String(a.real ?? '') })),
    leakPass: scan ? scan.pass === true : null,
    leaks: scan && isNum(scan.leak_count) ? scan.leak_count : null,
    mentions: scan && isNum(scan.model_mention_count) ? scan.model_mention_count : null,
  };
}

const accountDef = def => ({ ...def, label: accountText(def.label), short: accountText(def.short), help: accountText(def.help) });

/** 올린 위탁 계좌 보유내역 파일의 요약(서버 custody.AccountFile.summary): 화면이 출처를 밝힐 때 쓴다. 읽은 행은 싣지 않는다. */
function accountOf(file, focus) {
  const f = file && typeof file === 'object' ? file : {};
  const periods = list(f.periods).filter(p => p && typeof p === 'object');
  return {
    fileName: typeof f.name === 'string' ? f.name : '', label: f.label || focus?.name || '', sample: Boolean(f.sample),
    rows: isNum(f.rows) ? f.rows : null, periods, notes: list(f.notes).filter(n => typeof n === 'string'),
    identifier: f.identifier_label || '', sha256: typeof f.sha256 === 'string' ? f.sha256 : '', bytes: isNum(f.bytes) ? f.bytes : null,
    firstPeriod: periods[0]?.period || null, lastPeriod: periods.at(-1)?.period || null,
  };
}

/** 반대 측 검증이 바꾼 것을 센다(실행 화면 머리의 한 줄). 남은 신호는 요약 보고서에 적힌 최종 결과(redteam)를, 없으면 반대 측 판정을 쓴다
 *  (신호 카드와 같은 기준). 버린 신호의 재검토(점검 항목 ⑨)는 따로 센다: '유지'는 버린 판단이 맞다는 뜻이다.
 *  반환: { parts: [{ key, label, count }](0인 것은 뺀다), text("하향 1건 · 추론 오류 지적 1건 · 버린 신호 확인 2건"),
 *          target(가서 볼 신호 번호: 영향을 낮춘 첫 신호, 없으면 추론 오류를 짚은 첫 신호, 그다음 재검토한 버린 신호 | null) } */
export function redteamSummary({ topSignals, discarded }) {
  const top = list(topSignals), out = list(discarded);
  const outcome = s => (REDTEAM[s.redteam] ? s.redteam : s.verdict?.verdict);
  const flagsOf = s => [...new Set(list(s.verdict?.reasoning_flags))].filter(f => REASONING_FLAGS[f]);
  const second = s => list(s.verdict?.checks_performed).includes('⑨');
  const lowered = top.filter(s => outcome(s) === 'DOWNGRADE');
  const dismissed = out.filter(s => s.verdict?.verdict === 'DISMISS');
  const flagged = [...top, ...out].filter(s => flagsOf(s).length);
  const confirmed = out.filter(s => second(s) && s.verdict?.verdict !== 'REINSTATE');
  const revived = [...top, ...out].filter(s => s.verdict?.verdict === 'REINSTATE');
  const parts = [
    { key: 'lowered', label: REDTEAM.DOWNGRADE.short, count: lowered.length },
    { key: 'dismissed', label: REDTEAM.DISMISS.short, count: dismissed.length },
    { key: 'flags', label: '추론 오류 지적', count: flagged.reduce((n, s) => n + flagsOf(s).length, 0) },
    { key: 'confirmed', label: '버린 신호 확인', count: confirmed.length },
    { key: 'revived', label: '버린 신호 되살림', count: revived.length },
  ].filter(x => x.count > 0);
  const first = lowered[0] || flagged[0] || revived[0] || dismissed[0] || confirmed[0] || null;
  return { parts, text: parts.map(x => `${x.label} ${num(x.count)}건`).join(' · '), target: first ? first.id : null };
}

export function buildModel(doc) {
  const activity = buildActivity(doc?.events);
  const r = hydrate(doc, activity);
  const input = r.input || {};
  // 실행 방식: 펀드 모드(N-PORT·펀드 기준) | 계좌 파일 점검(올린 위탁 계좌 보유내역 파일 기준, 13F 를 읽지 않았다) | 운용사(13F)
  const fromFile = r.source?.kind === 'account_file' || input.source_kind === 'account_file' || Boolean(input.holdings_file);
  const mode = input.mode === 'fund' || r.focus?.mode === 'fund' ? 'fund' : fromFile ? 'account' : 'manager';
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
      raw: a,                        // 저장된 가정 그대로(기준 확인·확정에서 다시 점검 요청에 싣는다)
      label: assumptionLabel(a),
      // 계좌 파일 점검: 지표 이름·설명의 13F·운용사 전체 표현을 계좌 파일 표현으로 읽는다
      metricDef: METRICS[a.metric] ? (mode === 'account' ? accountDef(METRICS[a.metric]) : METRICS[a.metric]) : null,
      metricLabel: mode === 'account' ? accountText(metricLabel(a.metric)) : metricLabel(a.metric),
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
      kind: signalKindOf(raw?.code, mode),    // 신호 종류 이름
      title: signalTitle(raw, assumptionById, mode),  // 코드가 고른 신호의 사람이 읽는 제목(내부 이름 없음)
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
  // 가벼운 문서(정적 사본, runload.js)에서 아직 받지 않은 부분. 그 부분이 필요한 곳(조사 과정·근거 자료 탭, 근거 서랍)은 자리 표시를 보여 준다
  const parts = doc?.parts && typeof doc.parts === 'object' ? doc.parts : {};
  return {
    id: r.run_id, status: r.status, running: r.status === 'running', error: r.error, createdAt: r.created_at || input.created_at,
    partial: { events: Boolean(parts.events), evidence: Boolean(parts.evidence) },
    pendingEvidence: new Set(parts.evidence ? list(parts.evidence.ids).map(String) : []),
    mode, fund: mode === 'fund' ? (input.fund || null) : null, thesisSource: input.thesis_source || null,
    account: mode === 'account' ? accountOf(input.holdings_file, r.focus) : null,   // 올린 계좌 보유내역 파일의 요약(아니면 null)
    manager: input.manager, thesis: input.thesis, asOf: input.as_of, mandate: input.mandate || {},
    managerHint: input.manager_hint && typeof input.manager_hint === 'object' ? input.manager_hint : null,
    synthetic: Boolean(r.source?.synthetic || input.synthetic),
    blind: blindOf(r.blind),          // 운용사명을 가린 평가용 실행: 별칭표와 누출 점검(아니면 null)
    sourceName: r.source?.name || null,
    focus,
    brief, recommendation: brief?.overall?.recommendation || null,
    headline: brief?.overall?.headline || null, summary: brief?.overall?.summary || '',
    assumptions, assumptionById, counts,
    topSignals, discarded,
    redteamSummary: redteamSummary({ topSignals, discarded }),   // 반대 측 검증이 바꾼 것(하향·기각·추론 오류 지적·버린 신호 재검토)
    ddq: list(brief?.ddq_questions),
    evidence, evidenceList,
    trend: trends[0] ? withMaxWeight(rowsOf(trends[0]), compares) : null, trendEvidenceId: trends[0]?.id || null,
    compare: compare?.data || null, compareEvidenceId: compare?.id || null,
    composition: mode === 'fund' && r.composition && typeof r.composition === 'object' ? r.composition : null,   // 펀드 모드: 구성 변화와 기여 종목
    grounding: g ? { checked: g.numbers_checked, unmatched: g.numbers_unmatched, pass: g.pass,
                     matched: (g.numbers_checked ?? 0) - (g.numbers_unmatched ?? 0) } : null,
    activity,
    stats: buildStats(doc?.events, activity),
    review: doc?.review || {},
    reviewLog: reviewLogOf(doc?.review_log),   // 담당자 검토 기록(저장할 때마다 덧붙인 해시 체인, 없으면 null)
    ...runExtras(r, activity, brief),   // 계획·확정된 가정·참고 자료·지난 점검·기록 무결성·모델 (아래 덧붙인 구역)
    ...traceExtras(r, activity),        // 선정 논리 편향 점검, 숫자 대조 내역 (맨 아래 덧붙인 구역)
  };
}

/* ───────── 판단 흐름의 새 항목 ─────────
   계획(plans), 확정된 가정(assumptions_source), 참고 자료(playbook_consultations), 지난 점검(previous_review)과 그 대비 변화
   (brief.changes_since_last), 직접 등록한 신호, 기록 무결성(integrity), 모델(model·backend), 사용량(토큰).
   모두 선택 항목이다. 예전 실행에는 없고(null·빈 목록), 실행 중에는 지금까지 온 실행 기록에서 되살린다. */
import { modelName } from './format.js';

/** 분기 목록 → "2026년 1·2분기" (해가 다르면 "2025년 4분기, 2026년 1분기"). 없으면 '' */
function periodsText(periods) {
  const byYear = new Map();
  for (const p of list(periods).map(String).filter(p => /^\d{4}-\d{2}-\d{2}/.test(p)).sort()) {
    const y = p.slice(0, 4), q = Math.ceil(Number(p.slice(5, 7)) / 3);
    if (!byYear.has(y)) byYear.set(y, []);
    if (!byYear.get(y).includes(q)) byYear.get(y).push(q);
  }
  return [...byYear].map(([y, qs]) => `${y}년 ${qs.join('·')}분기`).join(', ');
}

/** 사용량 합계. 구독 크레딧으로 돈 실행(cost_basis: 'subscription')은 금액 대신 토큰 수를 보여 준다.
 *  Claude 기록의 입력 토큰은 캐시 읽기·쓰기를 따로 적으므로 더하고, 구독 실행은 입력 토큰에 캐시분이 들어 있다고 본다.
 *  기록마다 따진다: 반대 측만 Codex(구독)로 돌린 실행처럼 역할마다 실행 계층이 다를 수 있다. */
function usageTotals(usage) {
  const subscription = usage.some(u => u?.cost_basis === 'subscription');
  let input = 0, output = 0, seen = false;
  for (const u of usage) {
    const ins = u?.cost_basis === 'subscription' ? [u?.input_tokens] : [u?.input_tokens, u?.cache_read_input_tokens, u?.cache_creation_input_tokens];
    for (const v of ins) if (isNum(v)) { input += v; seen = true; }
    if (isNum(u?.output_tokens)) { output += u.output_tokens; seen = true; }
  }
  return { tokens: seen ? { input, output } : null, subscription };
}

function runExtras(r, activity, brief) {
  const items = list(activity).flatMap(p => list(p?.items));
  const okCalls = tool => items.filter(x => x.kind === 'tool' && x.tool === tool && x.status === 'ok');

  // 계획: 끝난 실행은 저장된 목록, 실행 중에는 기록. 화면의 기록 위치(시각)를 함께 둔다.
  const planItems = items.filter(x => x.kind === 'plan' && x.text);
  const plans = list(r.plans).length
    ? list(r.plans).filter(p => p && p.text).map(p => {
        const at = planItems.find(x => x.agent === p.agent && String(x.text).trim() === String(p.text).trim());
        return { agent: p.agent || null, change: Boolean(p.change), text: String(p.text), t: at ? at.t : null };
      })
    : planItems.map(x => ({ agent: x.agent || null, change: Boolean(x.change), text: String(x.text), t: x.t }));

  // 가정의 출처: 이번에 나눈 가정(decomposed) / 담당자가 확정한 가정(confirmed)
  const loaded = items.find(x => x.kind === 'loaded');
  const src = r.assumptions_source && typeof r.assumptions_source === 'object' ? r.assumptions_source : null;
  const count = isNum(loaded?.count) ? loaded.count : null;
  const assumptionsSource = src?.kind ? { kind: src.kind, fromRun: src.from_run || loaded?.fromRun || null, count, staff: staffOf(src.staff) }
    : loaded ? { kind: 'confirmed', fromRun: loaded.fromRun || null, count, staff: null } : null;

  // 참고 자료(플레이북)를 읽은 기록
  const playbooks = Array.isArray(r.playbook_consultations)
    ? r.playbook_consultations.filter(p => p && (p.title || p.topic)).map(p => ({ agent: p.role || p.agent || null, topic: String(p.topic || ''), title: String(p.title || '') }))
    : okCalls('consult_playbook').map(x => ({ agent: x.agent || null, topic: String(x.input?.topic || x.output?.topic || ''), title: String(x.output?.title || '') }));

  // 지난 점검: null(기록 없음, 예전 실행) | { found: false } | { found: true, ... }
  // available: 그 실행을 지금 열 수 있는지(서버가 읽을 때 계산해 붙인다. 보관 폴더로 옮겼으면 false, 알 수 없으면 null)
  let pr = r.previous_review;
  if (pr === undefined) pr = okCalls('previous_review').at(-1)?.output;
  const previousReview = !pr || typeof pr !== 'object' ? null
    : pr.found ? { found: true, runId: pr.run_id || null, reviewedOn: pr.reviewed_on || null, asOf: pr.as_of || null,
                   periodOld: pr.period_old || null, periodNew: pr.period_new || null, recommendation: pr.recommendation || null,
                   available: typeof pr.available === 'boolean' ? pr.available : null }
    : { found: false };

  // 조사 에이전트가 직접 등록한 신호
  const proposed = new Set([
    ...list(r.signals).filter(s => s && (s.origin === 'agent' || s.code === 'AGENT_PROPOSED')).map(s => s.id),
    ...okCalls('propose_signal').map(x => x.output?.signal_id),
  ].filter(Boolean));

  const ig = r.integrity && typeof r.integrity === 'object' ? r.integrity : null;
  // 역할별 모델(models): 주 모델은 조사 에이전트의 것(없으면 기본 모델). 그와 다른 역할만 따로 적는다.
  // 모든 역할이 같은 모델이거나 예전 실행(models 없음)이면 others 가 비어 화면은 예전과 같다.
  const models = r.models && typeof r.models === 'object' ? r.models : {};
  const main = models.investigator || r.model || null;
  const others = AGENT_ORDER.filter(a => typeof models[a] === 'string' && models[a] && models[a] !== main)
    .map(a => ({ agent: a, model: models[a], name: modelName(models[a]) }));
  return {
    plans, assumptionsSource, playbooks, previousReview,
    changesSinceLast: list(brief?.changes_since_last).filter(c => c && c.assumption_id),
    proposedSignalIds: [...proposed],
    integrity: ig && typeof ig.head === 'string' && ig.head
      ? { algorithm: String(ig.algorithm || ''), events: isNum(ig.events) ? ig.events : null, head: ig.head } : null,
    llm: { model: main, backend: r.backend || null, name: modelName(main), others },
    planUsage: planUsage(r.usage),
    apiEstimate: apiEstimate(r.usage),
  };
}

/** 담당자가 가정 점검 화면에서 기준을 확인·확정한 기록(assumptions_source.staff) → { reviewer, at, changes[{ id, field, before, after }],
 *  excluded[{ id, label }], known(고치기 전 가정과 견줬는지) }. 없으면 null */
function staffOf(st) {
  if (!st || typeof st !== 'object') return null;
  return {
    reviewer: cleanReviewer(st.reviewer), at: st.confirmed_at || null, known: Array.isArray(st.changes),
    changes: list(st.changes).filter(c => c && c.id && c.field),
    excluded: list(st.excluded).filter(x => x && x.id),
  };
}

/** API 정가 환산 추정(Codex 구독 실행): 서버가 공식 가격표(diligent/pricing.py)로 계산해 둔 값만 쓴다. 화면에서 값을 만들지 않는다.
 *  표에 없는 모델이 섞였거나 값이 없으면 null. */
function apiEstimate(usage) {
  const e = usage?.api_estimate;
  if (!e || !isNum(e.usd)) return null;
  return { usd: e.usd, upper: isNum(e.usd_upper) && e.usd_upper > e.usd ? e.usd_upper : null };
}

/** 구독 요금제 한도 사용률(Codex 실행): 실행 앞뒤에 잰 5시간 창·주간 창 사용률의 차이(%p). 잴 수 없었던 창은 빠진다.
 *  계정 전체 사용률이라 같은 시간에 다른 작업이 돌면 섞인다. 없으면 null(예전 실행, Claude 실행). */
function planUsage(usage) {
  const delta = usage?.plan?.delta;
  if (!delta || typeof delta !== 'object') return null;
  const win = (key, label) => {
    const d = delta[key];
    return d && isNum(d.used_percent_delta) ? { label, delta: d.used_percent_delta, after: usage.plan?.after?.[key]?.used_percent ?? null } : null;
  };
  const windows = [win('primary', '5시간 한도'), win('secondary', '주간 한도')].filter(Boolean);
  return windows.length ? { windows } : null;
}

/* ───────── 선정 논리 편향 점검과 숫자 대조 내역 ─────────
   thesisBiasFlags: 담당자가 쓴 선정 논리에서 짚은 편향 표현 [{ bias, bias_label, quote, why, question }].
     null 이면 이 점검을 하지 않은 예전 실행이고, 빈 목록이면 점검했지만 짚을 표현이 없었다는 뜻이다.
     실행 중에는 가정 제출(submit_assumptions)에 실린 것을 쓴다.
   grounding: 위의 요약 수치에 숫자별 대조 내역을 더한다. scope 가 'cited-evidence' 면 문장이 인용한 근거 안에서만 대조한 것이다.
     matches [{ field, text, value, unit, span, evidence_id, path, rule }], misses [{ field, text, value, unit, span, reason, hint }]
     예전 실행에는 matches 가 없다(요약 수치만 있다). */
Object.assign(TOOL_EVIDENCE_TYPE, {                         // 실행 중 되살린 근거의 종류(서버 tools.py 가 근거에 붙이는 type 과 같다)
  form_adv: 'adv', adv_brochure: 'brochure', fund_flows_search: 'fund_search', fund_flows: 'nport',
  performance: 'performance', performance_trend: 'performance_trend',
});

function traceExtras(r, activity) {
  const flagsOf = v => list(v).filter(f => f && typeof f === 'object' && String(f.quote || '').trim());
  let flags = Array.isArray(r.thesis_bias_flags) ? flagsOf(r.thesis_bias_flags) : null;
  if (!flags && r.status === 'running') {
    const sub = list(activity).flatMap(p => list(p?.items))
      .filter(x => x.kind === 'tool' && x.tool === 'submit_assumptions' && x.status === 'ok').at(-1);
    if (sub && Array.isArray(sub.input?.thesis_bias_flags)) flags = flagsOf(sub.input.thesis_bias_flags);
  }
  const g = r.grounding && typeof r.grounding === 'object' ? r.grounding : null;
  const out = { thesisBiasFlags: flags };
  if (g) {
    out.grounding = {
      checked: g.numbers_checked, unmatched: g.numbers_unmatched, pass: g.pass,
      matched: (g.numbers_checked ?? 0) - (g.numbers_unmatched ?? 0),
      scope: typeof g.scope === 'string' ? g.scope : null,
      matches: Array.isArray(g.matches) ? g.matches.filter(x => x && typeof x === 'object') : null,
      misses: list(g.unmatched).filter(x => x && typeof x === 'object'),
    };
  }
  return out;
}
