// 접근 코드: 공개 사이트는 기획서의 링크·QR로 들어온 사람에게만 열린다. 그 링크는 주소에 코드를 싣는다(https://<사이트>/?k=<코드>).
// - 처음 열 때 주소의 k 를 꺼내 이 브라우저에 저장하고(localStorage, 안 되면 sessionStorage) 주소창에서는 지운다. #… 화면 주소는 그대로 둔다.
// - API 요청마다 머리글 x-dg-access 로 보낸다(api.js). 실행 기록 스트림(EventSource)은 머리글을 달 수 없어 같은 코드를 쿠키 dg_access 로도 둔다.
// - 서버(diligent/server.py 의 OriginGate)는 DILIGENT_ACCESS_TOKEN 을 정했을 때 공개 주소로 온 요청만 본다. 코드가 없거나 틀리면
//   401 과 { code_required: true } 를 돌려주고, 화면은 접근 안내(views/gate.js)로 바뀐다. 로컬 주소는 코드를 보지 않는다.
// - 읽기 전용 데모(mode.js 의 READONLY)는 정적 사본이다: 머리글·쿠키를 보내지 않고 접근 안내도 띄우지 않는다. 주소의 k 는 지우고
//   저장만 해 둔다(같은 주소가 나중에 실제 서비스로 바뀌어도 링크로 들어온 사람은 바로 열리게).
import { READONLY } from './mode.js';

export const ACCESS_PARAM = 'k';
export const ACCESS_HEADER = 'x-dg-access';
export const ACCESS_COOKIE = 'dg_access';
const STORE_KEY = 'diligent.access';
const COOKIE_MAX_AGE = 365 * 24 * 3600;
const HEADER_SAFE = /^[\x21-\x7e]+$/;           // 머리글에 실을 수 있는 값(눈에 보이는 ASCII). 아니면 쿠키로만 보낸다

/** 받은 값 → 접근 코드(앞뒤 공백을 뗀다). 비었거나 지나치게 길면 null. */
export function cleanToken(raw) {
  const t = String(raw ?? '').trim();
  return t && t.length <= 256 ? t : null;
}

/** 주소 → { token: 주소에 실린 접근 코드(없으면 null), clean: k 를 뺀 주소(경로 + 나머지 쿼리 + 해시). 뺄 k 가 없으면 null } */
export function takeFromUrl(href) {
  let url;
  try { url = new URL(href); } catch { return { token: null, clean: null }; }
  if (!url.searchParams.has(ACCESS_PARAM)) return { token: null, clean: null };
  const token = cleanToken(url.searchParams.get(ACCESS_PARAM));
  url.searchParams.delete(ACCESS_PARAM);
  return { token, clean: url.pathname + url.search + url.hash };
}

/** 저장소 후보: localStorage, 다음이 sessionStorage. 사이트 데이터를 막은 브라우저는 읽기만 해도 오류를 던져 하나씩 감싼다. */
function defaultStores() {
  const out = [];
  for (const name of ['localStorage', 'sessionStorage']) {
    try { if (globalThis[name]) out.push(globalThis[name]); } catch { /* 이 저장소는 쓸 수 없다 */ }
  }
  return out;
}

/** 저장해 둔 접근 코드(없으면 null). 앞의 저장소부터 본다. */
export function readToken(stores = defaultStores()) {
  for (const s of stores) {
    try { const t = cleanToken(s.getItem(STORE_KEY)); if (t) return t; } catch { /* 다음 저장소 */ }
  }
  return null;
}

/** 앞의 저장소부터 써 보고 처음 성공한 곳에 둔다. 하나도 못 쓰면 false(이 화면이 떠 있는 동안만 기억한다). */
export function storeToken(token, stores = defaultStores()) {
  for (const s of stores) {
    try { s.setItem(STORE_KEY, token); return true; } catch { /* 다음 저장소 */ }
  }
  return false;
}

/** document.cookie 에 넣을 문자열. 값은 퍼센트 인코딩한다(서버가 되돌린다). https 에서는 Secure 를 붙인다. */
export function cookieString(token, { secure = false } = {}) {
  return `${ACCESS_COOKIE}=${encodeURIComponent(token)}; Path=/; Max-Age=${COOKIE_MAX_AGE}; SameSite=Lax${secure ? '; Secure' : ''}`;
}

function writeCookie(token) {
  try { document.cookie = cookieString(token, { secure: location.protocol === 'https:' }); } catch { /* 쿠키를 못 쓰면 머리글만 간다 */ }
}

let current = null;   // 지금 쓰는 접근 코드. 저장소를 못 써도 이 화면이 떠 있는 동안은 기억한다

/** 지금 쓰는 접근 코드(없으면 null) */
export const accessToken = () => current;

/** 접근 코드를 정한다(접근 안내에 적은 코드, 주소의 코드): 저장하고, 읽기 전용 데모가 아니면 쿠키도 맞춘다. 반환: 정한 코드 또는 null. */
export function saveToken(raw) {
  const t = cleanToken(raw);
  if (!t) return null;
  current = t;
  storeToken(t);
  if (!READONLY) writeCookie(t);
  return t;
}

/** fetch 의 두 번째 인자에 접근 코드 머리글을 더한 새 값. 코드가 없거나 읽기 전용 데모면 받은 값을 그대로 돌려준다. */
export function withAccess(init = {}, token = current) {
  if (READONLY || !token || !HEADER_SAFE.test(token)) return init;
  const headers = new Headers(init.headers || undefined);
  headers.set(ACCESS_HEADER, token);
  return { ...init, headers };
}

/** 서버가 접근 코드를 요구한 응답인지: 401 이고 본문에 code_required 가 참 */
export const isCodeRequired = (status, body) => status === 401 && body?.code_required === true;

const listeners = new Set();

/** 서버가 접근 코드를 요구할 때 부를 함수를 등록한다. fn(reason): 'missing'(코드 없음) | 'wrong'(보낸 코드가 맞지 않음).
 *  반환값을 부르면 등록을 푼다. */
export function onAccessDenied(fn) {
  listeners.add(fn);
  return () => { listeners.delete(fn); };
}

/** api.js 가 접근 코드를 요구받으면 부른다. sent: 그 요청에 실어 보낸 코드. 그 사이 코드를 새로 넣었으면(지난 요청의 늦은 응답) 알리지 않는다. */
export function accessDenied(sent) {
  if (READONLY || (sent ?? null) !== current) return;
  const reason = sent ? 'wrong' : 'missing';
  for (const fn of [...listeners]) {
    try { fn(reason); } catch { /* 다른 구독자는 계속 받는다 */ }
  }
}

/** 처음 열 때: 주소의 k 를 꺼내 저장하고 주소창에서 지운다. 주소에 없으면 저장해 둔 코드를 쓰고 쿠키를 다시 맞춘다(쿠키만 지워졌을 수 있다). */
export function initAccess() {
  if (typeof location === 'undefined') return;     // 브라우저 밖(node 시험)
  const { token, clean } = takeFromUrl(location.href);
  if (clean !== null) {
    try { history.replaceState(history.state, '', clean); } catch { /* 주소를 못 바꿔도 화면은 열린다 */ }
  }
  if (token) { saveToken(token); return; }
  current = readToken();
  if (current && !READONLY) writeCookie(current);
}

initAccess();
