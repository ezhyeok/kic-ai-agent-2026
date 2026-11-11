// 담당자 검토의 저장하지 않은 변경(승인·기각·메모)을 실행마다 이 브라우저에 임시로 둔다(localStorage).
// 다른 화면에 다녀오거나 새로 고쳐도 다시 열면 그대로 이어서 고칠 수 있고, '검토 저장'을 누르면 지운다.
// 저장소를 쓸 수 없는 브라우저(사이트 데이터 차단, 사생활 보호 창)에서는 조용히 아무것도 하지 않는다: 화면이 떠 있는 동안만 남는다.
const KEY = 'diligent:review-draft:';

const decisionOf = d => (d?.decision === 'approve' || d?.decision === 'reject' ? d.decision : null);
const memoOf = d => String(d?.memo ?? '');

/** 서버에 저장된 검토(saved)와 다른 신호만: { 신호 번호: { decision, memo } }. 메모는 앞뒤 공백을 빼고 견준다(검토 띠와 같은 규칙). */
export function reviewChanges(now, saved) {
  const out = {};
  for (const id of new Set([...Object.keys(now || {}), ...Object.keys(saved || {})])) {
    const a = now?.[id], b = saved?.[id];
    if (decisionOf(a) !== decisionOf(b) || memoOf(a).trim() !== memoOf(b).trim()) out[id] = { decision: decisionOf(a), memo: memoOf(a) };
  }
  return out;
}

/** 저장하지 않은 변경이 있는지 */
export const hasChanges = (now, saved) => Object.keys(reviewChanges(now, saved)).length > 0;

/** 이 실행의 임시 변경(없으면 null) */
export function readDraft(runId) {
  if (!runId) return null;
  try {
    const v = JSON.parse(localStorage.getItem(KEY + runId) || 'null');
    return v && typeof v.changes === 'object' && v.changes ? v.changes : null;
  } catch { return null; }
}

/** 지금 검토 가운데 저장된 것과 다른 부분만 남긴다. 다른 것이 없으면 지운다. */
export function writeDraft(runId, now, saved) {
  if (!runId) return;
  const changes = reviewChanges(now, saved);
  try {
    if (Object.keys(changes).length) localStorage.setItem(KEY + runId, JSON.stringify({ at: new Date().toISOString(), changes }));
    else localStorage.removeItem(KEY + runId);
  } catch { /* 저장소를 쓸 수 없으면 이 화면에서만 기억한다 */ }
}

export function clearDraft(runId) {
  try { if (runId) localStorage.removeItem(KEY + runId); } catch { /* 위와 같다 */ }
}

/** 화면을 열 때의 검토: 서버에 저장된 검토 위에 이 브라우저의 임시 변경을 얹는다(서로 다른 신호는 그대로 둔다). */
export function withDraft(saved, draft) {
  const out = JSON.parse(JSON.stringify(saved || {}));
  for (const [id, d] of Object.entries(draft || {})) {
    if (!/^[\w-]{1,40}$/.test(id) || !d || typeof d !== 'object') continue;
    out[id] = { ...(out[id] || {}), decision: decisionOf(d), memo: memoOf(d) };
  }
  return out;
}
