// 가정 기준 확인·확정(가정 점검 탭의 '기준 확인·확정')과 검토자 이름. 화면 없이 부를 수 있는 순수 함수만 둔다(tests/test_staff_confirm.py).
// - 입력 칸은 지표 단위로 보인다: 비율은 %(저장 값 0.2 → 칸 20), 개수는 개·건, 날짜는 일, 보유 기간은 분기. 서버에는 저장 단위로 보낸다.
// - 고칠 수 있는 것: 수치 기준(한쪽 기준 이하·이상·미만·초과, 범위의 하한·상한), 중요도(1~5), 가정 빼기. 지표·비교 방식·문장은 고치지
//   않는다(문장 속 기준 숫자는 서버가 새 값으로 바꾼다, diligent/run.staff_confirmation). 여부·'정확히 n' 기준은 말로 정해진 조건이라
//   숫자로 고치지 않는다. 공시로 잴 수 없는 가정(운용사 확인 항목)은 보기만 한다.
import { METRICS } from './labels.js';
import { criterionText, isNum } from './format.js';

/* ───────── 검토자 이름: 이 브라우저에 기억한다(승인·기각 저장과 기준 확정에 함께 남는다) ───────── */
const REVIEWER_KEY = 'diligent.reviewer';
export const REVIEWER_MAX = 40;

export const cleanReviewer = raw => String(raw ?? '').replace(/\s+/g, ' ').trim().slice(0, REVIEWER_MAX);

export function readReviewer() {
  try { return cleanReviewer(globalThis.localStorage?.getItem(REVIEWER_KEY) || ''); } catch { return ''; }
}

export function saveReviewer(raw) {
  const name = cleanReviewer(raw);
  try {
    if (name) globalThis.localStorage?.setItem(REVIEWER_KEY, name);
    else globalThis.localStorage?.removeItem(REVIEWER_KEY);
  } catch { /* 저장소를 쓸 수 없으면 이 화면에서만 기억한다 */ }
  return name;
}

/* ───────── 단위 ───────── */

const RANGE_OPS = new Set(['<=', '>=', '<', '>', 'between']);
export const OP_WORDS = { '<=': '이하', '>=': '이상', '<': '미만', '>': '초과' };

/** 지표의 입력 단위: { suffix, scale(저장 값 × scale = 칸의 값), signed(음수 허용), integer } | null(숫자로 고치지 않는 지표) */
export function editUnit(metric) {
  const def = METRICS[metric];
  switch (def?.unit) {
    case 'pct': return { suffix: '%', scale: 100, signed: false, integer: false };
    case 'pct_signed': return { suffix: '%', scale: 100, signed: true, integer: false };
    case 'pp': return { suffix: '%p', scale: 100, signed: true, integer: false };
    case 'count': return { suffix: def.suffix || '개', scale: 1, signed: false, integer: true };
    case 'days': return { suffix: '일', scale: 1, signed: false, integer: true };
    case 'days_late': return { suffix: '일', scale: 1, signed: true, integer: true };
    case 'quarters': return { suffix: '분기', scale: 1, signed: false, integer: false };
    default: return null;
  }
}

/** 가정을 어떻게 고칠 수 있는지: 'number'(기준값을 숫자로) | 'fixed'(말로 정해진 조건: 중요도·빼기만) | 'qual'(보기만) */
export function editKind(a) {
  if (!a || a.metric === 'qualitative' || !a.operator || a.operator === 'none' || !isNum(a.threshold)) return 'qual';
  return editUnit(a.metric) && RANGE_OPS.has(a.operator) && (a.operator !== 'between' || isNum(a.threshold_high)) ? 'number' : 'fixed';
}

const round = (v, n) => Number(Number(v).toFixed(n));

/** 저장 값 → 칸에 보일 글(0.2 → "20", -0.1 → "-10", 25 → "25") */
export const toInput = (v, unit) => (isNum(v) && unit ? String(round(v * unit.scale, 4)) : '');

/** 칸의 글 → { value(저장 값) } 또는 { error(한국어 사유) }. 끝의 단위(%, 개 등)와 천 단위 쉼표는 떼고 읽는다. */
export function fromInput(text, unit) {
  const s = String(text ?? '').trim().replace(/[−–]/g, '-').replace(/,/g, '').replace(/\s*(%p|%|퍼센트|개|건|종목|일|분기)$/, '');
  if (!s) return { error: '기준값을 적어 주십시오.' };
  if (!/^-?\d+(\.\d+)?$/.test(s)) return { error: '숫자로 적어 주십시오.' };
  const n = Number(s);
  if (!unit.signed && n < 0) return { error: '0 이상으로 적어 주십시오.' };
  if (unit.integer && !Number.isInteger(n)) return { error: '정수로 적어 주십시오.' };
  return { value: round(n / unit.scale, 8) };
}

/* ───────── 고치는 중인 값 ───────── */

/** 처음 값: 가정마다 { include, lo, hi, importance } (칸의 글, 지금 기준 그대로) */
export function initialDraft(assumptions) {
  const out = {};
  for (const a of assumptions || []) {
    if (!a?.id) continue;
    const unit = editKind(a) === 'number' ? editUnit(a.metric) : null;
    out[a.id] = { include: true, lo: toInput(a.threshold, unit), hi: toInput(a.threshold_high, unit), importance: isNum(a.importance) ? a.importance : 3 };
  }
  return out;
}

const same = (x, y) => (isNum(x) && isNum(y) ? Math.abs(x - y) < 1e-9 : x === y);

/** 가정마다 지금 기준과 고친 값을 견준다. 반환: { rows[{ a, kind, unit, include, importance, threshold, threshold_high, errors{lo,hi},
 *  changed{threshold, importance}, before(지금 기준 말), after(고친 기준 말) }], changed(값을 바꾼 가정 수), excluded(뺀 가정 수),
 *  invalid(고칠 것이 남은 가정 수), included(점검할 가정 수) } */
export function reviewDraft(assumptions, draft) {
  const rows = (assumptions || []).filter(a => a?.id).map(a => {
    const d = draft?.[a.id] || {};
    const kind = editKind(a);
    const unit = kind === 'number' ? editUnit(a.metric) : null;
    const include = kind === 'qual' ? true : d.include !== false;
    const importance = kind === 'qual' ? a.importance : (isNum(d.importance) ? d.importance : a.importance);
    let threshold = a.threshold, high = a.threshold_high;
    const errors = {};
    if (unit && include) {
      const lo = fromInput(d.lo ?? toInput(a.threshold, unit), unit);
      if (lo.error) errors.lo = lo.error; else threshold = lo.value;
      if (a.operator === 'between') {
        const hi = fromInput(d.hi ?? toInput(a.threshold_high, unit), unit);
        if (hi.error) errors.hi = hi.error; else high = hi.value;
        if (!errors.lo && !errors.hi && threshold > high) errors.hi = '상한은 하한보다 크거나 같아야 합니다.';
      }
    }
    const changed = {
      threshold: kind === 'number' && include && !errors.lo && !errors.hi && (!same(threshold, a.threshold) || !same(high, a.threshold_high)),
      importance: kind !== 'qual' && include && !same(importance, a.importance),
    };
    const crit = (lo, hi) => criterionText({ metric: a.metric, operator: a.operator, threshold: lo, threshold_high: hi });
    return { a, kind, unit, include, importance, threshold, threshold_high: high, errors, changed,
             before: crit(a.threshold, a.threshold_high), after: crit(threshold, high) };
  });
  return {
    rows,
    changed: rows.filter(r => r.changed.threshold || r.changed.importance).length,
    excluded: rows.filter(r => !r.include).length,
    invalid: rows.filter(r => Object.keys(r.errors).length > 0).length,
    included: rows.filter(r => r.include).length,
  };
}

/** 기준값이 어디서 왔는지(고치기 전): 화면의 작은 표시 */
export function originWord(a) {
  const o = a?.threshold_origin;
  if (o === 'confirmed') return '담당자 확정';
  if (a?.threshold_proposed || o === 'proposed') return '에이전트 제안';
  if (o === 'thesis') return '선정 논리';
  if (o === 'mandate') return '위탁 가이드라인';
  if (o === 'implied') return '말로 정한 조건';
  return '';
}

/* ───────── 다시 점검 요청 ───────── */

// 가정 양식(서버 tools.ASSUMPTION_KEYS). 코드가 붙인 표시(기준의 출처 등)는 보내지 않는다(서버가 다시 붙인다)
const ASSUMPTION_KEYS = ['id', 'label', 'statement', 'metric', 'operator', 'threshold', 'threshold_high', 'importance',
  'evidence_needed', 'falsifier', 'falsifiable_by'];

/** 확정한 가정으로 다시 점검하는 요청 본문(POST /api/runs). 같은 운용사(점검한 법인 번호)·선정 논리·위탁 가이드라인·기준 시점에
 *  확정한 가정과 편향 표시를 싣는다. m: 실행 화면의 모델(model.js buildModel), review: reviewDraft 의 결과. */
export function confirmRequest(m, review, { reviewer = '' } = {}) {
  const items = review.rows.filter(r => r.include).map(r => {
    const raw = r.a.raw || r.a;
    const x = {};
    for (const k of ASSUMPTION_KEYS) if (k in raw) x[k] = raw[k];
    if (r.kind === 'number') { x.threshold = r.threshold; x.threshold_high = r.threshold_high ?? null; }
    if (r.kind !== 'qual') x.importance = r.importance;
    return x;
  });
  const flags = Array.isArray(m.thesisBiasFlags) ? m.thesisBiasFlags : [];
  const body = {
    thesis: m.thesis || '', as_of: m.asOf || null, mandate: m.mandate || {}, source: m.synthetic ? 'fixture' : 'sec',
    assumptions: { run_id: m.id, assumptions: items, thesis_bias_flags: flags },
    confirmation: { reviewer: cleanReviewer(reviewer) || null },
  };
  if (m.mode === 'fund') {
    const f = m.fund || {};
    // 투자설명서 원문을 약속으로 쓴 점검은 선정 논리를 비워 보낸다(서버가 같은 투자설명서를 다시 읽는다)
    return { ...body, mode: 'fund', fund: f.query || f.class_id || f.series_id || m.manager || '',
             thesis: m.thesisSource?.kind === 'prospectus' ? '' : body.thesis };
  }
  if (m.mode === 'account') {
    // 계좌 파일 점검: 올린 파일은 이 점검에 저장된 사본을 다시 쓴다(서버 holdings_run). 운용사는 담당자가 골랐을 때만 싣는다
    const picked = m.managerHint?.crd && m.manager && m.manager !== m.account?.label ? Number(m.managerHint.crd) : null;
    return { ...body, source: 'sec', manager: picked ? m.manager : '', holdings_run: m.id, ...(picked ? { manager_crd: picked } : {}) };
  }
  const hint = m.managerHint || {};
  const cik = hint.cik || (!m.synthetic && m.focus?.cik) || null;
  const crd = hint.crd || (!m.synthetic && m.focus?.crd) || null;
  return { ...body, manager: m.manager || '', ...(cik ? { manager_cik: Number(cik) } : {}), ...(crd ? { manager_crd: Number(crd) } : {}) };
}

/** 다시 점검 단추의 말: 기준 시점이 있으면 같은 기준 시점으로, 없으면 최신 공시로 */
export const confirmLabel = m => (m?.mode === 'account' ? '확정하고 같은 파일로 다시 점검'
  : m?.asOf ? '확정하고 같은 기준 시점으로 다시 점검' : '확정하고 최신 공시로 다시 점검');

/* ───────── 검토 기록(review_log) ───────── */

const DECISION_WORDS = { approve: '승인', reject: '기각' };
export const decisionWord = d => DECISION_WORDS[d] || '결정 취소';

/** 실행 문서의 검토 기록 → { entries(오래된 것부터), bySignal{ 신호 번호: [항목…] }, verified(true | false | null), count } | null */
export function reviewLogOf(log) {
  if (!log || typeof log !== 'object' || !Array.isArray(log.entries) || !log.entries.length) return null;
  const entries = log.entries.filter(e => e && typeof e === 'object' && e.signal_id).map(e => ({
    seq: e.seq, at: e.at || null, reviewer: cleanReviewer(e.reviewer), signalId: String(e.signal_id),
    decision: e.decision === 'approve' || e.decision === 'reject' ? e.decision : null, memo: String(e.memo || ''),
    imported: Boolean(e.imported), hash: String(e.hash || ''),
  }));
  const bySignal = {};
  for (const e of entries) (bySignal[e.signalId] ||= []).push(e);
  return { entries, bySignal, verified: typeof log.verified === 'boolean' ? log.verified : null, count: entries.length };
}

/** 담당자 확정 기록(model.js assumptionsSource.staff) → 화면에 적을 줄: { changes[{ id, label, before, after }], excluded[{ id, label }] }.
 *  기준값은 지금 가정의 지표·비교 방식으로 고치기 전·후 기준 말을 만든다(범위의 하한·상한을 고친 것은 한 줄로). */
export function staffLines(staff, byId) {
  if (!staff) return { changes: [], excluded: [] };
  const all = Array.isArray(staff.changes) ? staff.changes : [];
  const seen = new Set();
  const changes = [];
  for (const c of all) {
    const field = c.field === 'importance' ? 'importance' : c.field === 'threshold' || c.field === 'threshold_high' ? 'threshold' : null;
    if (!field || seen.has(`${c.id}:${field}`)) continue;
    seen.add(`${c.id}:${field}`);
    const a = byId?.[c.id];
    const label = a?.label || String(c.label || '');
    if (field === 'importance') { changes.push({ id: c.id, label, before: `중요도 ${c.before}`, after: `중요도 ${c.after}` }); continue; }
    if (!a) continue;
    const old = { metric: a.metric, operator: a.operator, threshold: a.threshold, threshold_high: a.threshold_high };
    for (const x of all) if (x.id === c.id && (x.field === 'threshold' || x.field === 'threshold_high')) old[x.field] = x.before;
    changes.push({ id: c.id, label, before: criterionText(old), after: criterionText(a) });
  }
  const excluded = (Array.isArray(staff.excluded) ? staff.excluded : []).map(x => ({ id: x.id, label: String(x.label || '') }));
  return { changes, excluded };
}
