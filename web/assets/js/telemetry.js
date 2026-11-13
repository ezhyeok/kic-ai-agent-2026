// 화면 사용 기록: 어떤 화면을 열었는지와 화면에서 난 오류를 서버에 남긴다(POST /api/visit → diligent/accesslog.py).
// - 접근 코드가 있을 때만 보낸다(코드 없이 연 화면은 서버가 실행 목록 요청의 401 로 이미 안다). 읽기 전용 데모에서는 보내지 않는다.
// - 보내는 것: 종류(view·error), 탭 번호(이 탭에서만 쓰는 임의 값), 화면 주소(#/…), 창 크기, 페이지를 연 뒤 지난 시간(ms),
//   첫 화면이면 어디서 왔는지(document.referrer 의 호스트), 오류면 문장·파일 이름·줄. 접근 코드나 입력한 선정 논리는 보내지 않는다.
// - 기록이 실패해도 화면에는 아무 영향이 없다. 한 탭에서 최대 MAX 건까지만 보낸다.
import { READONLY } from './mode.js';
import { accessToken, withAccess } from './access.js';

export const VISIT_PATH = '/api/visit';
const SID_KEY = 'diligent.sid';
const MAX = 300;
let sent = 0;
let sid = null;
let first = true;
let lastView = '';

function sessionId() {
  if (sid) return sid;
  try { sid = sessionStorage.getItem(SID_KEY); } catch { /* 저장소를 막은 브라우저 */ }
  if (!sid) {
    const bytes = new Uint8Array(8);
    try { crypto.getRandomValues(bytes); } catch { for (let i = 0; i < bytes.length; i++) bytes[i] = Math.floor(Math.random() * 256); }
    sid = Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('');
    try { sessionStorage.setItem(SID_KEY, sid); } catch { /* 이번 페이지에서만 쓴다 */ }
  }
  return sid;
}

function referrerHost() {
  try { return document.referrer ? new URL(document.referrer).host : ''; } catch { return ''; }
}

/** 기록 한 건을 보낸다. kind: 'view' | 'error'. extra: 오류 문장 등(서버가 길이를 자른다). */
export function beacon(kind, extra = {}) {
  if (READONLY || sent >= MAX || typeof location === 'undefined') return;
  const token = accessToken();
  if (!token) return;
  sent += 1;
  const body = {
    kind, sid: sessionId(), route: location.hash || '#/',
    w: window.innerWidth, h: window.innerHeight, ms: Math.round(performance.now()), n: sent, ...extra,
  };
  if (first) { body.ref = referrerHost(); first = false; }
  try {
    globalThis.fetch(VISIT_PATH, withAccess({
      method: 'POST', keepalive: true, headers: { 'content-type': 'application/json' }, body: JSON.stringify(body),
    }, token)).catch(() => { /* 기록이 실패해도 화면은 그대로 */ });
  } catch { /* fetch 가 없는 환경 */ }
}

/** 지금 화면을 적는다. 같은 화면을 이어서 두 번 적지 않는다(주소를 고쳐 쓴 경우). 접근 안내에서 코드를 넣고 들어온 뒤에도 부른다. */
export function view() {
  const route = location.hash || '#/';
  if (route === lastView || !accessToken()) return;
  lastView = route;
  beacon('view');
}

/** 첫 화면을 적고, 화면 주소가 바뀔 때와 처리하지 못한 오류가 날 때 적도록 건다. 한 번만 부른다. */
export function initTelemetry() {
  if (READONLY || typeof window === 'undefined') return;
  view();
  window.addEventListener('hashchange', view);
  window.addEventListener('error', e => {
    if (!e || !e.message) return;                    // 그림·스크립트 파일을 못 받은 경우(문장 없음)는 서버 로그로 본다
    beacon('error', { where: 'window', message: e.message, source: String(e.filename || '').split('/').pop(), line: e.lineno, col: e.colno });
  });
  window.addEventListener('unhandledrejection', e => {
    const r = e?.reason;
    beacon('error', { where: 'promise', message: (r && (r.message || String(r))) || '처리하지 못한 오류' });
  });
}
