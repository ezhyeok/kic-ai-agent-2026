// 서버 API. 화면은 이 모듈만 통해 서버와 이야기한다.
import { READONLY } from './mode.js';
import { accessToken, withAccess, isCodeRequired, accessDenied } from './access.js';
import { withVisitor } from './visitor.js';
import { fetchSnapshot, fetchPart, loadAllParts, fetchRunList, runsListUrl } from './runload.js';
import { parseHash } from './routes.js';

/** 이 모듈의 모든 API 요청이 거치는 곳. 접근 코드(access.js)를 머리글 x-dg-access 로 붙이고(읽기 전용 데모에서는 붙이지 않는다),
 *  서버가 접근 코드를 요구하면(401, code_required) 화면에 알린다(app.js 가 접근 안내로 바꾼다).
 *  이름을 fetch 로 둔 것은 아래 호출들을 고치지 않으려는 것이다(tests/test_readonly_site.py 가 fetch 호출에서 API 경로를 모은다). */
async function fetch(url, init = {}) {
  const token = accessToken();
  const res = await globalThis.fetch(url, withAccess(OWNED.test(url) ? withVisitor(init) : init, token));
  if (res.status === 401 && !READONLY) {
    let body = null;
    try { body = await res.clone().json(); } catch { /* 본문 없음 */ }
    if (isCodeRequired(res.status, body)) accessDenied(token);
  }
  return res;
}

/** 올린 계좌 보유내역 파일(/api/holdings)과 그 파일로 한 점검(실행 번호의 끝이 32자리)의 요청. 공개 주소의 서버는 이것을 올린
 *  방문자에게만 내주므로 방문자 번호(visitor.js)를 함께 보낸다. 그 밖의 요청에는 붙이지 않는다. */
export const OWNED = /^\/api\/(?:holdings|runs\/\d{8}-\d{6}-[0-9a-f]{32})(?:[/?]|$)/;

/** 읽기 전용 데모(정적 사본)에는 없는 경로: 서버에 쓰거나 공시를 새로 조회하는 요청. 그 데모에서는 보내지 않고 바로 실패시킨다
 *  (그 기능을 쓰는 화면은 숨겨 두므로 닿지 않는 것이 정상이다). 평소에는 받은 함수를 그대로 돌려준다. */
const live = fn => (READONLY
  ? () => Promise.reject(Object.assign(new Error('읽기 전용 데모에서는 쓸 수 없는 기능입니다.'), { status: 403 }))
  : fn);

/** 서버가 한국어 문장을 주지 않은 실패(앞단 프록시의 영문 응답, 본문 없음)에 대신 보여 줄 말. 상태 번호·영문 낱말은 보이지 않는다. */
function fallbackMessage(status) {
  if (status === 401) return '접근 코드가 필요합니다.';
  if (status === 403) return '이 주소에서는 이 기능을 쓸 수 없습니다.';
  if (status === 404) return '찾는 기록이 없습니다.';
  if (status === 429) return '요청이 많아 지금은 처리하지 못했습니다. 잠시 뒤 다시 시도해 주십시오.';
  if (status >= 500) return '서버가 응답하지 않습니다. 잠시 뒤 다시 시도해 주십시오.';
  return '요청을 처리하지 못했습니다. 잠시 뒤 다시 시도해 주십시오.';
}

/** 응답 → 본문. 실패하면 오류를 던진다: message(화면에 보일 한국어 문장), status, detail(서버가 준 한국어 문장, 없으면 ''),
 *  body(서버가 준 본문 객체. 예: 이름으로 법인을 정하지 못했을 때의 code·candidates. 없으면 null) */
async function json(res) {
  let body = null;
  try { body = await res.json(); } catch { /* 본문 없음 */ }
  if (!res.ok) {
    const detail = typeof body?.detail === 'string' && /[가-힣]/.test(body.detail) ? body.detail : '';
    throw Object.assign(new Error(detail || fallbackMessage(res.status)), { status: res.status, detail, body: body && typeof body === 'object' ? body : null });
  }
  return body;
}

/** 실행 목록. 같은 실행 번호가 두 번 오면(시연용 사본) 한 번만 남기고, 시연용 표시는 살린다.
 *  versions=1: 끝난 실행마다 판(rev: 실행 파일의 판, 정적 사본의 rev 와 같은 값)을 싣게 한다. app.js 가 정적 사본과 견준다.
 *  이를 모르는 서버·읽기 전용 데모(정적 runs.json)는 판 없이 같은 목록을 준다. */
const LIST_TIMEOUT_MS = 12000;

/** 서버 목록을 기다리는 동안 왼쪽 목록을 먼저 그릴 시연용 목록(배포한 화면의 정적 파일). 접근 코드가 없거나 파일이 없으면 null.
 *  표시(preliminary)를 붙인다: app.js 는 이 목록으로 정적 사본의 판을 견주지 않는다(서버 목록이 오면 그때 견준다). */
export async function previewRuns() {
  if (READONLY || !runsListUrl() || !accessToken()) return null;
  const rows = await fetchRunList();
  if (!rows) return null;
  const out = rows.map(r => ({ ...r }));
  out.preliminary = true;
  return out;
}   // 시연용 목록(정적 파일)이 있을 때 서버 목록을 이만큼만 기다린다

export async function listRuns() {
  // 배포한 화면에는 시연용 실행 목록이 정적 파일로 있다(runsListUrl). 서버·터널이 응답하지 않거나(5xx, 연결 실패, 시간 초과)
  // 하면 그 목록을 쓰고 표시(offline)를 붙인다: 소개 화면과 시연용 점검은 사본으로 열린다. 접근 코드가 없거나 틀렸으면(401) 쓰지 않는다.
  const backup = !READONLY && runsListUrl() && accessToken();
  const ctrl = backup && typeof AbortController === 'function' ? new AbortController() : null;
  const timer = ctrl ? setTimeout(() => ctrl.abort(), LIST_TIMEOUT_MS) : null;
  let rows;
  let offline = false;
  try {
    rows = await fetch(READONLY ? '/api/runs' : '/api/runs?versions=1', ctrl ? { signal: ctrl.signal } : {}).then(json);
  } catch (e) {
    const saved = backup && e?.status !== 401 ? await fetchRunList() : null;
    if (!saved) throw e;
    rows = saved;
    offline = true;
  } finally {
    if (timer) clearTimeout(timer);
  }
  const seen = new Map();
  for (const r of Array.isArray(rows) ? rows : []) {
    if (!r || !r.run_id) continue;
    const prev = seen.get(r.run_id);
    if (!prev) seen.set(r.run_id, { ...r });
    else {
      if (r.demo) prev.demo = true;
      for (const k of ['headline', 'counts', 'duration_s', 'recommendation']) if (prev[k] == null && r[k] != null) prev[k] = r[k];
    }
  }
  const out = [...seen.values()];
  if (offline) out.offline = true;                 // 서버 대신 시연용 목록을 썼다(views/shell.js 가 알린다)
  return out;
}

/* ───────── 다시 보기 ─────────
   저장된 실행 하나의 기록을 방금 시작한 것처럼 배속으로 다시 흘려 보낸다. 모델을 다시 부르지 않는다(시연과 화면 점검용).
   - 소개 화면의 '조사 과정 다시 보기'는 앱 안에서 startReplay(실행 번호, 배속)를 부른다(주소에 ?replay 가 붙지 않는다).
   - 주소로 열 때(새 탭으로 연 링크): ?replay=배속#/runs/<실행 번호>. 그 주소가 가리키는 실행 하나만 다시 보여 준다.
   - 다시 보기가 끝나거나 다른 화면으로 옮기면 끝낸다(endReplay): 주소에서 ?replay 를 지우고(#… 화면 주소와 다른 쿼리는 그대로),
     그 뒤로는 어느 실행이든 저장된 결과를 바로 연다. 끝낸 실행을 다시 열어도 다시 보기를 되풀이하지 않는다.
   - 조사 계획을 바꾼 기록과 반대 측 검증 단계의 시작에서는 그 기록을 보여 준 뒤 잠깐 멈춘다(REPLAY_HOLD_MS). 보는 사람이
     멈췄다가 이어 볼 수 있다(pauseReplay · resumeReplay). */
const REPLAY_MAX = 1000;
const REPLAY_HOLD_MS = 1500;

/** 다시 보기에서 잠깐 멈출 기록인지: 'plan'(조사 계획을 바꿈) | 'redteam'(반대 측 검증 시작) | null */
export const replayHold = e => (e?.kind === 'plan' && e.change ? 'plan' : e?.kind === 'phase' && e.name === 'redteam' ? 'redteam' : null);

/** 주소 → 다시 보기 계획 { speed, target }. ?replay 가 없으면 null. 배속이 이상하거나 실행 화면 주소가 아니면 speed 0 · target null. */
export function replayPlan(href) {
  let url;
  try { url = new URL(href); } catch { return null; }
  if (!url.searchParams.has('replay')) return null;
  const speed = Number(url.searchParams.get('replay'));
  const route = parseHash(url.hash);
  const ok = Number.isFinite(speed) && speed > 0 && route.name === 'run';
  return { speed: ok ? Math.min(speed, REPLAY_MAX) : 0, target: ok ? route.id : null };
}

/** 주소 → ?replay 를 뺀 주소(경로 + 나머지 쿼리 + 해시). 뺄 것이 없으면 null. 접근 코드(k)는 access.js 가 먼저 지운다. */
export function withoutReplay(href) {
  let url;
  try { url = new URL(href); } catch { return null; }
  if (!url.searchParams.has('replay')) return null;
  url.searchParams.delete('replay');
  return url.pathname + url.search + url.hash;
}

// 다시 보기 상태. state: 'off'(다시 보기 없음) | 'pending'(아직 열지 않음) | 'playing' | 'done'(끝남: 저장본을 바로 연다)
// paused: 보는 사람이 멈춤, hold: 지금 잠깐 멈춘 자리('plan' | 'redteam' | null), clock: 기록의 시각(초)을 화면 시계로 옮기는 구간,
// pause · resume: 흘려 보내는 중일 때만 있는 동작(followRun 이 넣는다)
const replay = { speed: 0, target: null, state: 'off', doc: null, startedAt: 0, total: null, createdAt: null,
  paused: false, pausedAt: 0, hold: null, clock: null, pause: null, resume: null };

function clearReplayParam() {
  if (typeof location === 'undefined' || typeof history === 'undefined') return;
  const clean = withoutReplay(location.href);
  if (clean === null) return;
  try { history.replaceState(history.state, '', clean); } catch { /* 주소를 못 바꿔도 화면은 그대로 열린다 */ }
}

/** 실행 하나를 다시 보기로 연다(소개 화면의 링크). 이어서 그 실행의 조사 과정 주소로 옮기면 된다. */
export function startReplay(id, speed) {
  const s = Number(speed);
  if (!id || !Number.isFinite(s) || s <= 0) return;
  const keep = replay.target === id ? replay.doc : null;     // 같은 실행을 다시 보면 받아 둔 문서를 쓴다
  Object.assign(replay, { speed: Math.min(s, REPLAY_MAX), target: id, state: 'pending', doc: keep, startedAt: 0, total: null,
    paused: false, pausedAt: 0, hold: null, clock: null, pause: null, resume: null });
}

/** 다시 보기를 끝낸다(끝까지 흘렸거나, 다른 실행·화면으로 옮겼거나, '결과 바로 보기'). 주소의 ?replay 도 지운다. */
export function endReplay() {
  if (replay.state === 'pending' || replay.state === 'playing') replay.state = 'done';
  Object.assign(replay, { paused: false, hold: null, clock: null, pause: null, resume: null });
  clearReplayParam();
}

/** 다시 보기가 지금 보여 주는 기록의 시각(초). 멈춘 동안과 잠깐 멈춘 자리에서는 흐르지 않는다. */
function replayPosition() {
  const c = replay.clock;
  if (!c) return 0;
  const now = replay.paused ? replay.pausedAt : Date.now();
  const k = c.ms > 0 ? Math.min(1, Math.max(0, (now - c.start) / c.ms)) : now >= c.start ? 1 : 0;
  return c.from + (c.to - c.from) * k;
}

/** 이 실행을 지금 다시 보기로 흘리고 있으면 { speed, startedAt(다시 보기를 시작한 ms), total(원래 걸린 초 | null), createdAt(원래 실행 시각),
 *  paused(보는 사람이 멈춤), hold(잠깐 멈춘 자리: 'plan' | 'redteam' | null), pos(지금 보여 주는 기록의 시각, 초) }, 아니면 null */
export function replayInfo(id) {
  return id && replay.target === id && replay.state === 'playing'
    ? { speed: replay.speed, startedAt: replay.startedAt, total: replay.total, createdAt: replay.createdAt,
        paused: replay.paused, hold: replay.paused ? null : replay.hold, pos: replayPosition() } : null;
}

/** 다시 보기를 멈춘다 · 이어 본다(흘려 보내는 중일 때만). 바뀌었으면 true */
export function pauseReplay() {
  if (replay.state !== 'playing' || replay.paused || !replay.pause) return false;
  replay.pause();
  return true;
}
export function resumeReplay() {
  if (replay.state !== 'playing' || !replay.paused || !replay.resume) return false;
  replay.resume();
  return true;
}

/** 이 실행의 다시 보기가 방금 끝났는지(끝난 뒤 안내 문구를 고를 때) */
export const replayEnded = id => Boolean(id) && replay.target === id && replay.state === 'done';

// 주소로 연 다시 보기: 실행 화면 주소가 함께 있을 때만 그 실행을 다시 보고, 아니면 ?replay 를 바로 지운다
{
  const plan = typeof location !== 'undefined' ? replayPlan(location.href) : null;
  if (plan?.target) startReplay(plan.target, plan.speed);
  else if (plan) clearReplayParam();
}

/** 저장된 실행 문서 그대로(다시 보기 중에도 '실행 중'으로 꾸미지 않는다). 소개 화면처럼 결과만 필요한 곳에서도 쓴다.
 *  배포한 화면은 끝난 실행의 정적 사본(첫 화면용 가벼운 문서, runload.js)을 먼저 읽고, 없으면 서버에 묻는다.
 *  full: 남은 부분(실행 기록 전체, 근거 표시)까지 받아 합친다. 부분을 받지 못하면 서버의 전체 문서로 바꾼다. */
export async function getSavedRun(id, { full = false } = {}) {
  const doc = (!READONLY && await fetchSnapshot(id)) || await getServerRun(id, { light: !full && !READONLY });
  return full ? loadAllParts(doc, { apiFetch: fetch }).catch(() => getServerRun(id, { fresh: true })) : doc;
}

/** 서버의 실행 문서(정적 사본을 거치지 않는다). fresh: 브라우저에 저장해 둔 응답이 있어도 서버에 다시 확인한다(사본과 맞춰 볼 때).
 *  light: 끝난 실행이면 첫 화면용 가벼운 문서(parts 가 있는 문서, runload.js)를 달라고 묻는다(?parts=summary). 이를 모르는 서버는
 *  전체 문서를 주고, 화면은 어느 쪽이든 같이 다룬다. */
export const getServerRun = (id, { fresh = false, light = false } = {}) =>
  fetch(`/api/runs/${encodeURIComponent(id)}${light ? '?parts=summary' : ''}`, fresh ? { cache: 'no-cache' } : {}).then(json);

/** 가벼운 문서의 남은 부분 하나('events' | 'evidence', runload.js). 받은 본문을 돌려준다(합치기는 runload.mergePart). */
export const getRunPart = (doc, name) => fetchPart(doc, name, { apiFetch: fetch });

/** 실행 화면이 여는 문서. 다시 보기 중인 실행이면 '실행 중' 문서(기록은 followRun 이 배속으로 흘린다)를, 아니면 저장본을 준다.
 *  다른 실행을 열면 다시 보기를 끝낸다(주소의 ?replay 를 지우고, 그 실행은 기다리지 않고 바로 열린다). */
export async function getRun(id) {
  if (replay.target && replay.target !== id) endReplay();
  if (replay.target !== id || replay.state === 'off') return getSavedRun(id);
  if (replay.state === 'done') {                                   // 방금 끝난 다시 보기: 받아 둔 저장본을 한 번 쓰고 놓는다
    const saved = replay.doc;
    replay.doc = null;
    return saved || getSavedRun(id);
  }
  const d = replay.doc || await getSavedRun(id, { full: true });   // 다시 보기는 실행 기록 전체를 흘려 보낸다
  if (replay.target !== id || replay.state === 'done') return d;  // 받는 사이 다른 화면으로 옮겼다
  replay.doc = d;
  if (d?.result?.status === 'running') { endReplay(); return d; }  // 진행 중인 실행은 다시 보기 대상이 아니다
  replay.state = 'playing';
  replay.createdAt = d.result.created_at || d.result.input?.created_at || null;
  // '실행 중' 문서의 시작 시각은 지금이다(조사 과정의 흐르는 시간이 기록의 시각을 따라가게). 원래 실행 시각과 걸린 시간은
  // replayInfo 가 알려 주고, 실행 화면 머리는 그것으로 '다시 보기 · 20배속'과 원래 실행 시각을 적는다
  const now = new Date().toISOString();
  return { result: { run_id: id, status: 'running', created_at: now,
    input: { ...d.result.input, synthetic: d.result.source?.synthetic, created_at: now } }, events: [] };
}
/** 점검 시작. 같은 입력·같은 공시로 이미 끝난 점검이 있으면 서버가 새로 돌리지 않고 그 점검을 돌려준다:
 *  { run_id, reused: true, reason, created_at, basis }. payload.force=true 면 그래도 새로 돌린다('다시 점검', 로컬 주소에서만).
 *  code: 공개 주소의 접근 코드(서버가 DILIGENT_PUBLIC_RUN_CODE 를 정했을 때만 필요). 본문의 access_code 로 보낸다.
 *  payload 와 따로 받는 것은 '다시 점검'용으로 기억해 두는 입력(payload)에 코드가 남지 않게 하려는 것이다. */
export const startRun = live((payload, { code } = {}) => {
  const init = {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(code && String(code).trim() ? { ...payload, access_code: String(code).trim() } : payload),
  };
  // 올린 계좌 보유내역 파일로 하는 점검: 공개 주소의 서버가 올린 방문자와 시작하는 방문자가 같은지 본다
  return fetch('/api/runs', payload?.holdings_token || payload?.holdings_run ? withVisitor(init) : init).then(json);
});

/* ───────── 위탁 계좌 보유내역 파일로 점검(새 점검 화면, 서버 diligent/custody.py) ─────────
   올린 파일은 서버가 검증한 뒤 메모리에만 잠깐 둔다. 응답의 token 을 점검 시작(startRun 의 holdings_token)에 한 번 쓴다. */

/** 계좌 보유내역 CSV 를 올려 검증받는다. data: 파일(File·Blob) 또는 바이트, name: 파일 이름(주소가 아니라 머리글로 보낸다: 접속 기록에
 *  남지 않게). 응답: { token, expires_in_s, file(파일 요약: 계좌 이름, 기준일별 행 수, 알림) }.
 *  형식이 맞지 않으면 400 으로 실패하고 err.body 에 errors(고칠 곳 목록, 행·열을 짚은 문장)와 total(전체 건수)이 온다. */
export const uploadHoldings = live((data, name) => fetch('/api/holdings', {
  method: 'POST', headers: { 'Content-Type': 'text/csv', 'x-file-name': encodeURIComponent(String(name || '').slice(0, 200)) }, body: data,
}).then(json));

/** 받는 파일 형식: { columns[{ field, label, aliases[], required, one_of_ids }], max_bytes, max_rows, max_dates, min_dates, rules[] } */
export const holdingsFormat = live(() => fetch('/api/holdings/format').then(json));

/** 시연용 예시 파일(가상 계좌)의 내용과 이름: { name, data(Blob) } */
export const holdingsSample = live(async () => {
  const res = await fetch('/api/holdings/sample');
  if (!res.ok) await json(res);                       // 실패하면 한국어 문장을 실은 오류를 던진다
  return { name: 'sample_account_holdings.csv', data: await res.blob() };
});

/** 공개 주소의 실행 수 제한: { public, global_left, global_limit, per_ip_left, per_ip_limit, code_required }.
 *  public 이 false 면 로컬 주소다(제한이 없고, '다시 점검'처럼 로컬에서만 쓰는 기능을 보여 준다). */
export const getLimits = live(() => fetch('/api/limits').then(json));

/** 운용사 찾기(새 점검 화면의 자동완성): 최근 13F 제출 법인 → SEC 등록 투자자문사 → 그 밖의 법인·개인 순서의 후보. signal 로 지난 요청을 끊는다.
 *  응답: { query, candidates[{ key, group('filer' | 'adviser' | 'other', 예전 방식이면 null), status, selectable, … }],
 *          pending(확인 중인 후보가 있으면 true, 잠시 뒤 다시 물으면 채워짐), sources,
 *          notice('english' | 'filer_index_building' | 'filer_index_unavailable' | null) } */
export const searchManagers = live((q, { signal } = {}) =>
  fetch(`/api/managers/search?q=${encodeURIComponent(q)}`, { signal }).then(json));

/** 펀드 찾기(새 점검 화면의 펀드·ETF 자동완성): SEC 투자회사 시리즈·클래스 목록에서 이름·티커로 찾은 후보.
 *  응답: { query, synthetic, source, candidates[{ series_id, name, registrant_name, registrant_cik, tickers[], classes[] }] } */
export const searchFunds = live((q, { signal, source } = {}) =>
  fetch(`/api/funds/search?q=${encodeURIComponent(q)}&limit=12${source === 'fixture' ? '&source=fixture' : ''}`, { signal }).then(json));

/** 이 서버에서 점검을 마친 운용사(운용사마다 최신 점검의 권고). 응답: { suggestions[] } */
export const managerSuggestions = live(() => fetch('/api/managers/suggestions').then(json));

/** 공시로 계산한 운용사의 현재 특징. 처음에는 계산 중일 수 있다: { status: 'pending', progress: { done, total } } */
export const managerProfile = live((cik, crd, { signal } = {}) =>
  fetch(`/api/managers/profile?cik=${encodeURIComponent(cik)}${crd ? `&crd=${encodeURIComponent(crd)}` : ''}`, { signal }).then(json));

/** 담당자 검토 저장. decisions: { 신호 번호: { decision: 'approve' | 'reject', memo } | { memo } }.
 *  결정이 없는 항목에 decision: null 을 실어 보내지 않는다(무엇을 보낼지는 app.js 가 정한다). */
export const saveReview = live((id, decisions, reviewer = '') => {
  const clean = {};
  for (const [signalId, d] of Object.entries(decisions || {})) {
    if (!d || typeof d !== 'object') continue;
    const entry = { memo: String(d.memo || '').trim() };
    if (d.decision === 'approve' || d.decision === 'reject') entry.decision = d.decision;
    clean[signalId] = entry;
  }
  return fetch(`/api/runs/${encodeURIComponent(id)}/review`, withVisitor({
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ decisions: clean, ...(reviewer ? { reviewer } : {}) }),
  })).then(json);
});

/** 이 브라우저에 보일 검토. 응답: { scope: 'shared' | 'visitor', mine, review?, review_log? }.
 *  공개 주소(scope 'visitor')에서는 검토가 방문자별로 따로 저장된다(visitor.js). mine 이 참이면 이 방문자가 저장해 둔 검토와 검토 기록이
 *  함께 온다: 실행 문서의 것 대신 쓴다. 로컬 주소(scope 'shared')는 실행 문서의 검토가 곧 모두의 검토다. */
export const myReview = live(id => fetch(`/api/runs/${encodeURIComponent(id)}/review`, withVisitor()).then(json));

/** 요약 보고서의 문장 하나를 고쳐 숫자 대조를 다시 해 본다(views/grounding.js 의 '숫자를 바꿔 직접 확인'). 서버가 저장된 실행의 근거로 점검 때와
 *  같은 검사를 돌리고 그 문장의 결과만 준다: { pass, numbers_checked, matches[], unmatched[](reason), cited[], unchanged }.
 *  저장된 실행은 바뀌지 않는다. 읽기 전용 데모에는 없는 경로다(그 화면은 이 구획을 그리지 않는다). */
export const tryGrounding = live((id, field, text) => fetch(`/api/runs/${encodeURIComponent(id)}/grounding/try`, {
  method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ field, text }),
}).then(json));

/** 내려받기 파일(점검 메모 Word·표 Excel)의 응답 그대로(views/download.js 가 저장한다). 읽기 전용 데모도 같은 경로에 사본이 있다. */
export const fetchExport = (id, kind) => fetch(`/api/runs/${encodeURIComponent(id)}/export.${kind}`, withVisitor());   // 공개 주소: 내 검토만 실린다

/** 실행 기록 실시간 구독. 연결이 끊기면 브라우저가 마지막 번호 다음부터 다시 받는다. 반환값을 호출하면 구독을 끝낸다.
 *  EventSource 는 머리글을 달 수 없어 접근 코드는 쿠키(dg_access, access.js)로 간다. */
export function followRun(id, { onEvent, onEnd, onError }) {
  if (replay.target === id && replay.state === 'playing' && replay.doc) {
    // 기록을 시각 순서대로 하나씩 흘린다(다음 기록까지의 간격 ÷ 배속). 타이머는 하나만 둔다: 멈추면 남은 시간을 기억했다가 이어 간다.
    const events = Array.isArray(replay.doc.events) ? replay.doc.events : [];
    const speed = replay.speed;
    const sec = e => Number(e?.t) || 0;
    const last = sec(events.at(-1));
    let i = 0, timer = null, stopped = false, left = 0, dueAt = 0;
    const arm = ms => { left = ms; dueAt = Date.now() + ms; timer = setTimeout(fire, ms); };
    const span = (from, to, wait) => {                      // 기록의 시각 from → to 를 wait(ms) 뒤부터 흘린다
      const ms = Math.max(0, ((to - from) * 1000) / speed);
      replay.clock = { from, to, start: Date.now() + wait, ms };
      arm(wait + ms);
    };
    function fire() {
      timer = null;
      if (stopped) return;
      replay.hold = null;
      if (i >= events.length) { stopped = true; endReplay(); onEnd && onEnd(); return; }
      const e = events[i];
      i += 1;
      onEvent(e);
      const hold = replayHold(e);                          // 이 기록을 보여 준 뒤 잠깐 멈춘다
      replay.hold = hold;
      if (i < events.length) span(sec(e), Math.max(sec(e), sec(events[i])), hold ? REPLAY_HOLD_MS : 0);
      else { replay.clock = { from: sec(e), to: sec(e), start: Date.now(), ms: 0 }; arm(600); }
    }
    replay.startedAt = Date.now();
    replay.total = last > 0 ? last : null;
    Object.assign(replay, { paused: false, pausedAt: 0, hold: null });
    replay.pause = () => {
      if (stopped || replay.paused) return;
      replay.paused = true;
      replay.pausedAt = Date.now();
      if (timer) { clearTimeout(timer); timer = null; left = Math.max(0, dueAt - replay.pausedAt); }
    };
    replay.resume = () => {
      if (stopped || !replay.paused) return;
      if (replay.clock) replay.clock.start += Date.now() - replay.pausedAt;
      replay.paused = false;
      arm(left);
    };
    if (events.length) span(0, sec(events[0]), 0); else arm(600);
    return () => { stopped = true; if (timer) clearTimeout(timer); timer = null; replay.pause = null; replay.resume = null; };
  }
  const es = new EventSource(`/api/runs/${encodeURIComponent(id)}/events`);
  es.onmessage = m => { try { onEvent(JSON.parse(m.data)); } catch { /* 깨진 한 줄은 건너뜀 */ } };
  es.addEventListener('end', () => { es.close(); onEnd && onEnd(); });
  es.onerror = () => { onError && onError(); };
  return () => es.close();
}

/* ───────── 운용사 현황(#/portfolio)과 일괄 다시 점검 ───────── */

/** 운용사별 최근 점검 한 줄. 13F 신선도는 서버가 저장해 둔 값만 실린다(없으면 null → getFreshness 로 따로 묻는다). */
export const getPortfolio = live(() => fetch('/api/portfolio').then(json));
/** 한 운용사의 13F 신선도(EDGAR 최신 공시 목록과 지난 점검 분기 비교, 다음 제출 기한) */
export const getFreshness = live((cik, synthetic) =>
  fetch(`/api/portfolio/freshness?cik=${encodeURIComponent(cik)}${synthetic ? '&synthetic=true' : ''}`).then(json));
/** 한 펀드의 N-PORT 공개 공시 신선도(최근 공개 분기와 지난 점검 분기 비교, 다음 공개 예정일: 회계 분기말 + 60일) */
export const getFundFreshness = live((series, synthetic) =>
  fetch(`/api/portfolio/freshness?series=${encodeURIComponent(series)}${synthetic ? '&synthetic=true' : ''}`).then(json));
/** 일괄 다시 점검 대기열: { jobs, waiting_for, batch: { allowed, reason, assumptions } } */
export const listBatch = live(() => fetch('/api/portfolio/reviews').then(json));
/** 고른 운용사(운용사 현황의 key 목록)를 최근 점검의 입력으로 다시 점검하도록 대기열에 넣는다. 공시가 바뀌지 않은 곳은
 *  서버가 '변경 없음 · 지난 점검 유지'로 끝낸다. force=true 면 그래도 다시 점검한다(로컬 주소에서만). */
export const startBatch = live((managers, { force = false } = {}) => fetch('/api/portfolio/reviews', {
  method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(force ? { managers, force: true } : { managers }),
}).then(json));
/** 대기 중인 점검 취소(id 가 없으면 대기 중인 것 전부) */
export const cancelBatch = live(id => fetch(`/api/portfolio/reviews${id ? `?id=${encodeURIComponent(id)}` : ''}`, { method: 'DELETE' }).then(json));
