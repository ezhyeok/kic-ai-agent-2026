// 실행 문서를 빨리 여는 방법. api.js 가 쓴다(fetch 는 넘겨받는다: 서버 API 는 접근 코드 머리글이 붙는 api.js 의 것).
// - 배포한 화면(Vercel)에는 끝난 실행의 정적 사본이 있다(scripts/build_vercel_site.py). 실행을 열 때 사본을 먼저 읽고, 없으면
//   (배포 뒤의 새 실행, 진행 중인 실행) 서버 API 로 간다. 사본이 있는지는 index.html 의 <meta name="dg-snapshots"> 가 알려 준다.
// - 사본은 첫 화면(요약 보고서)에 필요한 것만 담은 가벼운 문서다. 무거운 부분은 parts 에 적힌 곳에서 따로 받아 합친다(diligent/snapshot.py):
//     events    실행 기록 전체(도구 입력·결과). 가벼운 문서의 기록에는 짧은 값만 있다 → 조사 과정 탭
//     evidence  근거 표시(display). ids 에 적힌 근거에서 뺐다 → 근거 서랍, 근거 자료 탭
//   합친 문서는 서버가 한 번에 주는 문서와 같다. 서버 API 가 같은 모양(parts 가 있는 문서)을 내줘도 똑같이 다룬다.
// - rev: 사본을 만든 실행 파일의 판. 실행 목록이 rev 를 알려 주면 app.js 가 견줘 다르면 서버에서 다시 받는다.

const RUN_ID = /^[\w-]+$/;
const PART_URL = /^\/(?:data|api)\/[\w./-]+$/;      // 같은 사이트 안의 사본·API 주소만 따른다

/** 정적 사본 자리(예: "/data/runs/"). 배포한 화면의 index.html 에만 있고, 로컬 서버·읽기 전용 데모에는 없다(null). */
export function snapshotBase(doc = globalThis.document) {
  try {
    const v = doc?.querySelector?.('meta[name="dg-snapshots"]')?.getAttribute('content') || '';
    return /^\/[\w/-]*\/$/.test(v) ? v : null;
  } catch { return null; }
}

/** 사본이 있는 실행 번호(<meta name="dg-snapshot-ids" content="번호 번호 …">). 표시가 없으면(예전 빌드) null: 모든 실행에서 사본을 찾아본다. */
export function snapshotIds(doc = globalThis.document) {
  try {
    const el = doc?.querySelector?.('meta[name="dg-snapshot-ids"]');
    if (!el) return null;
    return new Set(String(el.getAttribute('content') || '').split(/\s+/).filter(x => RUN_ID.test(x)));
  } catch { return null; }
}

/** 소개 화면이 실행 목록을 기다리지 않고 먼저 읽을 시연용 실행(배포 때 home.js 의 pickShowcase 와 같은 규칙으로 고른 것).
 *  <meta name="dg-showcase" content="실행 번호">. 없으면 null. */
export function showcaseHint(doc = globalThis.document) {
  try {
    const v = doc?.querySelector?.('meta[name="dg-showcase"]')?.getAttribute('content') || '';
    return RUN_ID.test(v) ? v : null;
  } catch { return null; }
}

/** 서버·터널이 응답하지 않을 때 쓸 시연용 실행 목록의 주소(배포 때 만든 정적 파일, <meta name="dg-runs-list">). 없으면 null. */
export function runsListUrl(doc = globalThis.document) {
  try {
    const v = doc?.querySelector?.('meta[name="dg-runs-list"]')?.getAttribute('content') || '';
    return /^\/[\w/.-]+\.json$/.test(v) ? v : null;
  } catch { return null; }
}

/** 시연용 실행 목록(서버 GET /api/runs?versions=1 과 같은 줄 모양). 주소가 없거나 받지 못하면 null. 접근 코드는 보내지 않는다. */
export async function fetchRunList({ url = runsListUrl(), fetchImpl = globalThis.fetch } = {}) {
  if (!url) return null;
  try {
    const res = await fetchImpl(url);
    if (!res.ok) return null;
    const rows = await res.json();
    return Array.isArray(rows) ? rows.filter(r => r && RUN_ID.test(String(r.run_id || ''))) : null;
  } catch { return null; }
}

/** 끝난 실행의 정적 사본. 없거나(404) 받은 것이 그 실행의 끝난 문서가 아니면 null(서버 API 로 간다).
 *  받은 문서에는 from: 'snapshot' 을 붙인다(화면 안에서만 쓰는 표시: 서버와 맞춰 볼 문서). */
export async function fetchSnapshot(id, { base = snapshotBase(), ids = snapshotIds(), fetchImpl = globalThis.fetch } = {}) {
  if (!base || !RUN_ID.test(String(id || ''))) return null;
  if (ids && !ids.has(id)) return null;     // 사본이 없는 실행(방문자가 돌린 점검 등): 찾지 않고 바로 서버 API 로
  try {
    const res = await fetchImpl(`${base}${id}.json`);
    if (!res.ok) return null;
    const doc = await res.json();
    if (doc?.result?.run_id !== id || doc.result.status === 'running') return null;
    return { ...doc, from: 'snapshot' };
  } catch { return null; }
}

/** 아직 받지 않은 부분의 이름 */
export const pendingParts = doc => Object.keys((doc && typeof doc.parts === 'object' && doc.parts) || {});

/** 받은 부분이 쓸 수 있는 모양인지 */
function validPart(name, body) {
  if (name === 'events') return Array.isArray(body?.events);
  if (name === 'evidence') return Boolean(body && typeof body.display === 'object' && body.display && !Array.isArray(body.display));
  return false;
}

/** 부분 하나를 받는다. 주소가 이상하거나, 받지 못했거나, 모양이 다르면 오류를 던진다(부르는 쪽이 서버의 전체 문서로 바꾼다).
 *  apiFetch: /api/ 주소에 쓸 fetch(접근 코드 머리글을 붙이는 것). 사본(/data/)은 그냥 받는다. */
export async function fetchPart(doc, name, { apiFetch = globalThis.fetch, fetchImpl = globalThis.fetch } = {}) {
  const url = doc?.parts?.[name]?.url;
  if (typeof url !== 'string' || !PART_URL.test(url) || url.includes('..')) throw new Error(`no part ${name}`);
  const res = await (url.startsWith('/api/') ? apiFetch : fetchImpl)(url);
  if (!res.ok) throw Object.assign(new Error(`part ${name}: ${res.status}`), { status: res.status });
  const body = await res.json();
  if (!validPart(name, body)) throw new Error(`part ${name}: unexpected body`);
  return body;
}

/** 받은 부분을 합친 새 문서(받은 문서는 고치지 않는다). 이미 합친 부분이면 그대로 돌려준다. */
export function mergePart(doc, name, body) {
  if (!doc?.parts?.[name] || !validPart(name, body)) return doc;
  const out = { ...doc };
  if (name === 'events') out.events = body.events;
  else {
    const display = body.display;
    out.result = { ...out.result, evidence: (out.result?.evidence || []).map(e => (e && Object.hasOwn(display, e.id) ? { ...e, display: display[e.id] } : e)) };
  }
  const parts = { ...doc.parts };
  delete parts[name];
  if (Object.keys(parts).length) out.parts = parts; else delete out.parts;
  return out;
}

/** 남은 부분을 모두 받아 합친다(다시 보기처럼 기록 전체가 필요한 곳). 하나라도 받지 못하면 오류를 던진다. */
export async function loadAllParts(doc, opts = {}) {
  const names = pendingParts(doc);
  const bodies = await Promise.all(names.map(n => fetchPart(doc, n, opts)));
  return names.reduce((d, n, i) => mergePart(d, n, bodies[i]), doc);
}
