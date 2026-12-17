// 방문자 번호: 공개 사이트에서 담당자 검토를 방문자별로 따로 두는 데 쓴다(서버: diligent/visitor_reviews.py).
// - 이 브라우저에서 처음 필요할 때 임의 값(22자)을 만들어 저장한다(localStorage, 안 되면 sessionStorage, 그것도 안 되면 화면이 떠 있는 동안만).
// - 검토 저장, 내 검토 받기, 내려받기 요청에만 머리글 x-dg-visitor 로 보낸다. 서버는 이 값의 해시만 파일 이름으로 쓴다.
// - 올린 계좌 보유내역 파일과 그 파일로 한 점검의 요청에도 보낸다(api.js). 공개 주소의 서버는 그것을 올린 방문자에게만 내준다.
//   머리글을 달 수 없는 실행 기록 스트림(EventSource)에도 같은 값이 가도록 쿠키 dg_visitor 로도 둔다.
// - 로컬 주소의 서버는 이 값을 보지 않는다(검토를 실행 파일에 쓴다). 읽기 전용 데모는 보내지 않는다.
import { READONLY } from './mode.js';

export const VISITOR_HEADER = 'x-dg-visitor';
export const VISITOR_COOKIE = 'dg_visitor';
const COOKIE_MAX_AGE = 60 * 60 * 24 * 365;

/** document.cookie 에 넣을 문자열(값은 영문자·숫자·-·_ 뿐이라 그대로 쓴다). https 에서는 Secure 를 붙인다. */
export function visitorCookie(id, { secure = false } = {}) {
  return `${VISITOR_COOKIE}=${id}; Path=/; Max-Age=${COOKIE_MAX_AGE}; SameSite=Lax${secure ? '; Secure' : ''}`;
}
function writeCookie(id) {
  try { document.cookie = visitorCookie(id, { secure: location.protocol === 'https:' }); } catch { /* 쿠키를 못 쓰면 머리글만 간다 */ }
}
const STORE_KEY = 'diligent.visitor';
const VALID = /^[A-Za-z0-9_-]{16,64}$/;
let memory = null;

function stores() {
  const out = [];
  for (const name of ['localStorage', 'sessionStorage']) {
    try { if (globalThis[name]) out.push(globalThis[name]); } catch { /* 이 저장소는 쓸 수 없다 */ }
  }
  return out;
}

/** 임의 값 22자(128비트, base64url). crypto 가 없으면 Math.random 으로 만든다(구분용 값이지 비밀이 아니다). */
export function newVisitorId(random = globalThis.crypto) {
  const bytes = new Uint8Array(16);
  if (random && typeof random.getRandomValues === 'function') random.getRandomValues(bytes);
  else for (let i = 0; i < bytes.length; i += 1) bytes[i] = Math.floor(Math.random() * 256);
  const chars = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_';
  let out = '';
  for (let i = 0; i < bytes.length; i += 3) {
    const n = (bytes[i] << 16) | ((bytes[i + 1] || 0) << 8) | (bytes[i + 2] || 0);
    out += chars[(n >> 18) & 63] + chars[(n >> 12) & 63] + chars[(n >> 6) & 63] + chars[n & 63];
  }
  return out.slice(0, 22);
}

/** 이 브라우저의 방문자 번호. 저장해 둔 것이 있으면 그것, 없으면 만들어 저장한다. */
export function visitorId(list = stores()) {
  if (memory) return memory;
  for (const s of list) {
    try { const v = s.getItem(STORE_KEY); if (v && VALID.test(v)) { memory = v; writeCookie(v); return v; } } catch { /* 다음 저장소 */ }
  }
  memory = newVisitorId();
  for (const s of list) {
    try { s.setItem(STORE_KEY, memory); break; } catch { /* 다음 저장소 */ }
  }
  writeCookie(memory);
  return memory;
}

/** 요청 설정에 방문자 번호 머리글을 붙인다(읽기 전용 데모에서는 그대로). */
export function withVisitor(init = {}) {
  if (READONLY) return init;
  const headers = new Headers(init.headers || undefined);
  headers.set(VISITOR_HEADER, visitorId());
  return { ...init, headers };
}
