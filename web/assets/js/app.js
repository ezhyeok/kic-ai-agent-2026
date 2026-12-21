// 앱 뼈대: 주소(해시) 라우팅, 실행 목록·실행 문서 불러오기, 실시간 구독, 근거 서랍, 담당자 검토 상태.
// 각 화면은 views/ 아래 모듈이 그리고, 여기서는 ctx 로 필요한 동작만 넘겨준다.
import { html, render, useState, useEffect, useLayoutEffect, useRef, useMemo, useCallback } from './lib.js';
import * as api from './api.js';
import { pendingParts, mergePart } from './runload.js';
import { readDraft, writeDraft, clearDraft, withDraft, hasChanges } from './drafts.js';
import { readReviewer, saveReviewer } from './confirm.js';
import { buildModel } from './model.js';
import { parseHash, runPath, targetKey } from './routes.js';
import { accessToken, onAccessDenied, saveToken } from './access.js';
import { Shell, Logo, PublicRunNotice } from './views/shell.js';
import { AccessGate } from './views/gate.js';
import { Home, HowPage } from './views/home.js';
import { NewRun } from './views/newrun.js';
import { RunView } from './views/run.js';
import { EvidenceDrawer } from './views/evidence.js';
import { Portfolio } from './views/portfolio.js';
import { READONLY } from './mode.js';
import { ReadonlyBanner, ReadonlyNotice } from './views/readonly.js';
import { initTelemetry, beacon, view as noteView } from './telemetry.js';

// 읽기 전용 데모: 안내 띠 높이에 맞춰 붙는 요소들(shell.css)이 이 표시를 본다
if (READONLY) document.documentElement.classList.add('is-readonly');

/** 탭 띠 아래(탭 내용의 처음)보다 더 내려가 있으면 그 자리로 올린다. 탭 띠가 아직 화면 위쪽에 붙지 않았으면 그대로 둔다. */
function toTabStart() {
  const body = document.querySelector('.tab-body');
  const tabs = document.querySelector('.tabs');
  if (!body || !tabs) return;
  const top = Math.max(0, Math.round(body.getBoundingClientRect().top + window.scrollY - tabs.offsetHeight));
  if (window.scrollY > top) window.scrollTo({ top });
}

/** 다른 화면에서 건너온 자리(신호 카드, 가정 줄, 질문)를 찾아 화면에 올리고 잠깐 짚어 준다.
 *  탭이 막 바뀐 뒤라 아직 그려지지 않았을 수 있어 잠시 기다리며 찾는다. 접힌 묶음 안에 있으면 펼친다. */
function revealAnchor(id, tries = 30) {
  const el = document.getElementById(id);
  if (!el) { if (tries > 0) setTimeout(() => revealAnchor(id, tries - 1), 40); return; }
  for (let p = el.parentElement; p; p = p.parentElement) if (p.tagName === 'DETAILS') p.open = true;
  el.scrollIntoView({ block: 'start', behavior: 'auto' });
  el.classList.remove('is-flash');
  void el.offsetWidth;                                   // 같은 자리를 다시 짚을 때도 움직임이 다시 시작되게
  el.classList.add('is-flash');
  setTimeout(() => el.classList.remove('is-flash'), 1900);
}

/* 화면을 옮길 때의 스크롤. 링크를 누르거나 코드가 주소를 바꿔 새 기록 칸이 생기면(소개 → 새 점검, 실행 → 소개, 다른 실행) 새 화면을
   맨 위에서 보여 준다. 브라우저의 뒤로·앞으로는 건드리지 않는다(브라우저가 그 칸의 스크롤 자리를 되돌린다).
   둘을 가르는 법: 이 앱이 한 번 본 기록 칸에는 history.state 에 표시(dgNav)를 남긴다. 주소가 바뀌었는데 표시가 없으면 새 칸이다. */
function entrySeen() {
  try { return Boolean(history.state && history.state.dgNav); } catch { return true; }
}
function markEntry() {
  try { if (!entrySeen()) history.replaceState({ ...(history.state || {}), dgNav: Date.now() }, ''); } catch { /* 표시하지 못하면 스크롤을 건드리지 않는다 */ }
}

/** 계좌 파일 점검 예시(저장소의 시연용 가상 계좌 점검): 실행 문서 → 점검 기록 목록에 고정해 보일 한 줄. 끝난 점검이 아니면 null */
function exampleRow(doc) {
  const m = doc ? buildModel(doc) : null;
  if (!m || !m.id || m.mode !== 'account' || m.status !== 'completed') return null;
  return { run_id: m.id, created_at: m.createdAt, status: m.status, mode: 'account', manager: m.account?.label || m.manager || '',
    recommendation: m.recommendation, headline: m.headline, sample: Boolean(m.account?.sample), example: true };
}

/* 재사용한 점검: 같은 입력·같은 공시로 이미 끝난 점검을 서버가 돌려준 경우 { 실행 번호: { reason, basis, payload } }.
   실행 화면의 안내와 '다시 점검'(같은 입력으로 새로 실행)에 쓴다. 이 탭 안에서만 기억한다(새로 고쳐도 남게 sessionStorage). */
const REUSED_KEY = 'diligent.reused';
function readReused() {
  try { return JSON.parse(sessionStorage.getItem(REUSED_KEY) || '{}') || {}; } catch { return {}; }
}
function writeReused(map) {
  try { sessionStorage.setItem(REUSED_KEY, JSON.stringify(map)); } catch { /* 저장하지 못해도 이번 화면에서는 보인다 */ }
}

function App() {
  const [route, setRoute] = useState(parseHash());
  // 공개 주소의 실행 수 제한(GET /api/limits): { public, global_left, per_ip_left, per_ip_limit, code_required, ... }.
  // null = 아직 모름(읽지 못했으면 공개 주소로 보고 로컬 전용 기능을 숨긴다). 읽기 전용 데모에서는 묻지 않는다.
  const [limits, setLimits] = useState(null);
  const local = limits?.public === false;          // 로컬 주소(공개 주소가 아님)일 때만 '다시 점검'을 보여 준다
  const [reused, setReused] = useState(readReused);
  const [runs, setRuns] = useState(null);          // null = 불러오는 중
  const [doc, setDoc] = useState(null);            // 현재 실행 문서
  const [loadError, setLoadError] = useState(null);
  const [evidenceId, setEvidenceId] = useState(null);
  const [review, setReview] = useState({});
  const [reviewer, setReviewerState] = useState(() => (READONLY ? '' : readReviewer()));   // 검토자 이름(이 브라우저에 기억)
  const [toast, setToast] = useState(null);
  const [anchor, setAnchor] = useState(null);      // { id, seq } 탭을 옮기며 가리킨 자리
  const [numbers, setNumbers] = useState(null);    // 숫자 대조 내역 서랍: null(닫힘) | { focus: 'try' | null, seq }
  // 접근 코드(access.js): 서버가 요구하면 화면 전체를 접근 안내로 바꾼다. null | 'missing'(코드 없음) | 'wrong'(코드가 맞지 않음).
  const [gate, setGate] = useState(null);
  // 코드 없이 연 주소는 첫 응답(실행 목록)을 받은 뒤에 그린다: 코드가 필요한 공개 주소에서 소개 화면이 잠깐 보였다 바뀌지 않게.
  // 코드가 있거나(링크로 들어옴) 읽기 전용 데모면 바로 그린다.
  const [booted, setBooted] = useState(() => READONLY || Boolean(accessToken()));
  const [epoch, setEpoch] = useState(0);           // 접근 안내에서 코드를 넣어 들어오면 늘려, 지금 화면의 자료를 다시 불러온다
  const [replayCut, setReplayCut] = useState(0);   // '결과 바로 보기'로 다시 보기를 끝내면 늘려, 저장된 결과를 다시 연다
  const [replayTick, setReplayTick] = useState(0); // 다시 보기를 멈추거나 이어 볼 때 늘려, 화면이 지금 상태를 다시 읽게 한다
  const [replayDone, setReplayDone] = useState(null);   // 다시 보기가 끝까지 흐른 실행 번호(조사 과정에 머물며 '요약 보고서 보기'를 내놓는다)
  // 계좌 파일 점검 예시: 서버가 알려 준 실행 번호(GET /api/holdings/format 의 example_run_id)의 점검을 목록 한 줄로. 열 수 없으면 null
  const [accountExample, setAccountExample] = useState(null);
  const stopFollow = useRef(null);
  const docRef = useRef(null);
  docRef.current = doc;
  const loads = useRef(new Map());   // `${실행 번호}:${부분 | 'server'}` → 받는 중인 요청(같은 것을 두 번 받지 않는다)
  const synced = useRef(null);       // 정적 사본으로 연 실행 가운데 서버와 맞춰 보기 시작한 것
  const reviewRun = useRef(null);    // 지금 담당자 검토(review)가 어느 실행의 것인지(저장하지 않은 변경을 그 실행 이름으로 남긴다)
  // 공개 주소에서는 검토가 방문자별로 저장된다(visitor.js, 서버 diligent/visitor_reviews.py). 이 방문자가 저장해 둔 검토를 받아 두고,
  // 실행 문서를 새로 받을 때마다(정적 사본 → 서버 문서) 그 위에 얹는다. 로컬 주소에서는 비어 있다(실행 문서의 검토가 모두의 검토다).
  const mine = useRef(null);         // { id, review, review_log } | null
  const [reviewScope, setReviewScope] = useState(null);
  const withMine = d => (d && mine.current && mine.current.id === d.result?.run_id
    ? { ...d, review: mine.current.review, ...(mine.current.review_log ? { review_log: mine.current.review_log } : {}) } : d);
  const adoptMine = (id, r) => {
    if (r?.scope) setReviewScope(r.scope);
    if (!r?.mine || !r.review || typeof r.review !== 'object') return;
    mine.current = { id, review: r.review, review_log: r.review_log || null };
    setDoc(d => (d?.result?.run_id === id ? withMine(d) : d));
    if (reviewRun.current === id) setReview(withDraft(r.review, READONLY ? null : readDraft(id)));
  };

  const routeRef = useRef(route);
  const toTop = useRef(false);       // 새 화면을 그린 뒤 맨 위로 올릴지
  useEffect(() => {
    markEntry();                     // 처음 연 칸
    const on = () => {
      const next = parseHash(), prev = routeRef.current;
      const fresh = !entrySeen();    // 링크·코드로 새로 생긴 칸(뒤로·앞으로 간 칸에는 표시가 있다)
      markEntry();
      if (fresh && (next.name !== prev.name || (next.id || null) !== (prev.id || null))) toTop.current = true;
      routeRef.current = next;
      setRoute(next);
    };
    window.addEventListener('hashchange', on);
    return () => window.removeEventListener('hashchange', on);
  }, []);
  // 새 화면을 그린 직후(칠하기 전)에 올린다. 주소가 가리키는 자리(?at=)는 그 뒤에 revealAnchor 가 찾아간다.
  useLayoutEffect(() => {
    routeRef.current = route;
    if (!toTop.current) return;
    toTop.current = false;
    window.scrollTo(0, 0);
  }, [route]);
  useEffect(() => (READONLY ? undefined : onAccessDenied(setGate)), []);

  const retryRuns = useRef(null);   // 서버 대신 시연용 목록을 썼을 때 다시 물을 예약
  const refreshRuns = useCallback(() => api.listRuns().then(rows => {
    setRuns(rows);
    clearTimeout(retryRuns.current);
    if (rows?.offline) retryRuns.current = setTimeout(() => refreshRuns(), 30000);   // 서버가 돌아오면 전체 목록으로 바꾼다
  }).catch(e => {
    if (e?.status !== 401) beacon('error', { where: 'runs', message: e?.message || '', status: e?.status ?? -1 });   // 접근 코드 안내(401)는 오류가 아니다
    setRuns(Object.assign([], { failed: e?.status !== 401 }));   // 목록을 받지 못했다(소개 화면이 '아직 없습니다'로 말하지 않게)
    if (e?.status !== 401) { clearTimeout(retryRuns.current); retryRuns.current = setTimeout(() => refreshRuns(), 15000); }
  }).finally(() => setBooted(true)), []);
  useEffect(() => {
    // 터널을 거치는 서버 목록은 1~수 초 걸린다. 그동안 시연용 목록(정적 파일)으로 왼쪽 목록을 먼저 그리고, 서버 목록이 오면 바꾼다.
    api.previewRuns().then(rows => { if (rows) setRuns(cur => cur ?? rows); }).catch(() => { /* 서버 목록을 기다린다 */ });
    refreshRuns();
  }, []);
  // 공개 주소인지와 오늘 남은 실행 수. 새 점검 화면이 열릴 때와 시작이 거절됐을 때 다시 묻는다. 읽지 못하면 지난 값을 둔다.
  const refreshLimits = useCallback(() => (READONLY ? Promise.resolve(null)
    : api.getLimits().then(b => { const next = b && typeof b === 'object' ? b : null; setLimits(next); return next; }).catch(() => null)), []);
  // 코드 없이 연 주소는 실행 목록 한 번으로 접근 코드가 필요한지 먼저 안다. 그 전에는(그리고 접근 안내를 띄운 동안에는) 다른 API 를
  // 부르지 않는다: 접근 안내 화면에서 거절된 요청(401)이 여러 개 쌓이지 않게.
  useEffect(() => { if (booted && !gate) refreshLimits(); }, [epoch, booted, gate]);
  // 계좌 파일 점검 예시. 번호를 받지 못하거나 그 점검을 열 수 없으면 아무것도 보이지 않는다.
  useEffect(() => {
    if (READONLY || !booted || gate) return undefined;
    let alive = true;
    api.holdingsFormat().then(g => (g?.example_run_id ? api.getSavedRun(String(g.example_run_id)) : null))
      .then(d => { if (alive) setAccountExample(exampleRow(d)); })
      .catch(() => { if (alive) setAccountExample(null); });
    return () => { alive = false; };
  }, [epoch, booted, gate]);

  /** 접근 안내에서 코드를 넣었을 때: 저장하고 실행 목록을 다시 받아 본다. 들어가면 null, 아니면 'wrong'(코드가 틀림) 또는 보여 줄 문장. */
  const unlock = useCallback(async code => {
    saveToken(code);
    try {
      const rows = await api.listRuns();
      setRuns(rows);
      setGate(null);
      setBooted(true);
      setEpoch(n => n + 1);
      noteView();                                     // 접근 안내를 지나 처음 연 화면을 적는다
      return null;
    } catch (e) {
      if (e?.status === 401) return 'wrong';
      return typeof e?.status === 'number' && e.message ? e.message : '서버에 연결하지 못했습니다. 잠시 뒤 다시 시도해 주십시오.';
    }
  }, []);

  const notify = useCallback((text, tone = 'neutral') => {
    setToast({ text, tone, at: Date.now() });
    setTimeout(() => setToast(t => (t && Date.now() - t.at >= 2600 ? null : t)), 2700);
  }, []);

  // '뒤로'·'앞으로': 그 기록 칸에 근거 서랍·숫자 대조 내역이 열려 있었으면 열고, 아니면 닫는다
  useEffect(() => {
    const onPop = () => {
      const st = history.state || {};
      setEvidenceId(st.dgEvidence || null);
      setNumbers(cur => (st.dgNumbers ? cur || { focus: st.dgNumbers === 'try' ? 'try' : null, seq: Date.now() } : null));
    };
    window.addEventListener('popstate', onPop);
    return () => window.removeEventListener('popstate', onPop);
  }, []);

  // 실행 불러오기 + 실행 중이면 실시간 구독
  const runId = route.name === 'run' ? route.id : null;
  useEffect(() => {
    if (stopFollow.current) { stopFollow.current(); stopFollow.current = null; }
    setEvidenceId(runId ? history.state?.dgEvidence || null : null);   // 새로 고친 화면: 서랍을 열어 둔 기록 칸이면 그 근거를 다시 연다
    setAnchor(null);
    setNumbers(runId && history.state?.dgNumbers ? { focus: history.state.dgNumbers === 'try' ? 'try' : null, seq: Date.now() } : null);
    synced.current = null;
    setReplayDone(null);
    if (mine.current?.id !== runId) mine.current = null;
    if (!runId) { api.endReplay(); setDoc(null); setLoadError(null); return; }   // 다른 화면으로 옮기면 다시 보기는 끝난다
    let alive = true;
    setDoc(d => (d?.result?.run_id === runId ? d : null));
    setLoadError(null);
    // ended: 지켜보던 실행이 방금 끝났다(실시간 구독의 끝). 요약 보고서가 나왔으면 요약 보고서를 연다(실행 중 안내의 "끝나면 요약 보고서가 열립니다").
    const load = (ended = false) => api.getRun(runId).then(d => {
      if (!alive) return;
      reviewRun.current = runId;
      setReview(withDraft(d.review, READONLY ? null : readDraft(runId)));   // 이 브라우저에 남겨 둔 저장하지 않은 검토를 얹는다
      if (d.result.status !== 'running') {
        setDoc(withMine(d));
        if (!READONLY) api.myReview(runId).then(r => { if (alive) adoptMine(runId, r); }).catch(() => { /* 실행 문서의 검토를 그대로 쓴다 */ });
        const now = parseHash();
        if (ended && api.replayEnded(runId)) {
          // 다시 보기가 끝까지 흘렀다: 보던 화면(조사 과정)에 머문다. 요약 보고서는 끝 줄의 '요약 보고서 보기'로 연다(views/activity.js)
          setReplayDone(runId);
          notify('다시 보기가 끝났습니다', 'good');
        } else if (ended && d.result.status === 'completed' && d.result.brief && now.name === 'run' && now.id === runId && now.tab !== 'brief') {
          location.hash = runPath(runId);
          requestAnimationFrame(() => window.scrollTo({ top: 0 }));   // 조사 과정에서 내려가 있던 자리 대신 권고부터 보이게
          notify('점검이 끝나 요약 보고서를 열었습니다', 'good');
        }
        return;
      }
      const events = [];
      setDoc({ ...d, events });
      let scheduled = false;
      stopFollow.current = api.followRun(runId, {
        onEvent: e => {
          events.push(e);
          if (scheduled) return;                       // 한 화면 갱신에 여러 이벤트를 묶는다
          scheduled = true;
          requestAnimationFrame(() => { scheduled = false; if (alive) setDoc(prev => ({ ...prev, events: events.slice() })); });
        },
        onEnd: () => { stopFollow.current = null; if (alive) { load(true); refreshRuns(); } },
      });
    }).catch(err => {
      if (!alive) return;
      setLoadError(err.message || '실행을 불러오지 못했습니다');
      if (err?.status !== 401) beacon('error', { where: 'run', message: err?.message || '', status: err?.status ?? -1 });
    });
    load();
    return () => { alive = false; if (stopFollow.current) { stopFollow.current(); stopFollow.current = null; } };
  }, [runId, epoch, replayCut]);

  /** 서버가 준 같은 실행의 문서로 바꾼다(정적 사본이 지금 것과 다르거나 사본의 부분을 받지 못했을 때). 담당자가 아직 손대지 않은
   *  검토는 서버에 저장된 값으로 맞추고, 손대고 있던 검토는 그대로 둔다. */
  const adopt = useCallback((id, full) => {
    const prev = docRef.current;
    if (prev?.result?.run_id !== id || !full?.result || full.result.run_id !== id || full.result.status === 'running') return;
    const next = withMine(full);
    setDoc(next);
    // 저장된 검토와 다른 것이 없으면(손대지 않았으면) 서버에 저장된 검토로 맞추고, 손대고 있었으면(이 브라우저의 임시 변경 포함) 그대로 둔다
    setReview(cur => (hasChanges(cur, prev.review) ? cur : withDraft(next.review, null)));
  }, []);
  const once = (key, start) => {
    if (loads.current.has(key)) return;
    loads.current.set(key, start().catch(() => { /* 다음에 필요할 때 다시 받는다 */ }).finally(() => loads.current.delete(key)));
  };
  const fromServer = useCallback(id => once(`${id}:server`, () => api.getServerRun(id, { fresh: true }).then(full => adopt(id, full))), [adopt]);
  /** 가벼운 문서의 남은 부분 하나를 받아 합친다. 받지 못하면 서버의 전체 문서로 바꾼다. */
  const loadPart = useCallback((id, name) => {
    const d = docRef.current;
    if (d?.result?.run_id !== id || !d.parts?.[name]) return;
    once(`${id}:${name}`, () => api.getRunPart(d, name)
      .then(body => setDoc(prev => (prev?.result?.run_id === id ? mergePart(prev, name, body) : prev)))
      .catch(() => fromServer(id)));
  }, [fromServer]);

  // 가벼운 문서(정적 사본)의 남은 부분: 지금 화면이 쓰는 부분은 바로 받는다(조사 과정 탭 → 실행 기록·근거 표시, 근거 자료 탭·근거 서랍 →
  // 근거 표시). 나머지는 첫 화면을 그린 뒤 한가할 때 받아 둔다(탭을 열 때 기다리지 않게).
  const pending = pendingParts(doc).join(',');
  const docId = doc?.result?.run_id || null;
  useEffect(() => {
    if (!docId || !pending) return undefined;
    const now = route.tab === 'activity' ? ['events', 'evidence'] : route.tab === 'evidence' || evidenceId ? ['evidence'] : [];
    now.forEach(n => loadPart(docId, n));
    const later = () => pendingParts(docRef.current).forEach(n => loadPart(docId, n));
    if (typeof window.requestIdleCallback === 'function') {
      const h = window.requestIdleCallback(later, { timeout: 1500 });
      return () => window.cancelIdleCallback(h);
    }
    const t = setTimeout(later, 200);
    return () => clearTimeout(t);
  }, [docId, pending, route.tab, evidenceId]);

  // 정적 사본으로 연 실행이 지금 서버의 것과 같은지 맞춰 본다. 실행 목록이 판(rev)을 알려 주고 사본의 판과 같으면 그대로 둔다.
  // 다르거나 목록에 판이 없으면(판을 알려 주기 전의 서버) 서버 문서를 뒤에서 받아 바꾼다(사본을 만든 뒤 담당자 검토를 저장했을 수 있다).
  // 목록에 없는 실행(보관 폴더로 옮김)은 사본 그대로 둔다.
  useEffect(() => {
    if (doc?.from !== 'snapshot' || !Array.isArray(runs) || runs.preliminary) return;   // 먼저 그린 시연용 목록으로는 견주지 않는다
    const entry = runs.find(r => r?.run_id === docId);
    if (!entry || synced.current === docId) return;
    synced.current = docId;
    if (typeof entry.rev === 'string' && entry.rev === doc.rev) return;
    fromServer(docId);
  }, [runs, doc]);

  const model = useMemo(() => (doc ? buildModel(doc) : null), [doc]);

  // 담당자 검토의 저장하지 않은 변경(승인·기각·메모)은 실행마다 이 브라우저에 임시로 둔다(drafts.js): 다른 화면에 다녀오거나 새로 고쳐도
  // 다시 열면 남아 있다. 그래도 서버에는 저장되지 않았으므로, 남은 변경이 있는 동안 창을 닫거나 새로 고치려 하면 브라우저가 한 번 묻는다.
  useEffect(() => {
    const id = reviewRun.current;
    if (READONLY || !id || docRef.current?.result?.run_id !== id) return;
    writeDraft(id, review, docRef.current.review);
  }, [review]);
  const unsaved = !READONLY && Boolean(doc) && reviewRun.current === docId && hasChanges(review, doc.review);
  useEffect(() => {
    if (!unsaved) return undefined;
    const warn = e => { e.preventDefault(); e.returnValue = ''; };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [unsaved]);

  // 주소에 붙은 열 자리(routes.js: ?ev= 근거 서랍, ?at= 탭 안의 자리, ?numbers= 숫자 대조 내역). 소개 화면의 '처음이라면' 링크와
  // 뒤로·앞으로 가기로 그 주소에 닿았을 때, 실행 문서와 그 탭의 자료가 온 뒤 한 번 적용한다. 그 실행에 없는 근거이거나 숫자 대조
  // 기록이 없으면 서랍을 열지 않고 주소에서 그 표시만 지운다(탭은 그대로 열린다).
  const wanted = targetKey(route);
  const applied = useRef('');
  /** 주소로 연 서랍의 표시(ev, numbers)를 지금 화면에 맞춘다. 주소에 그 표시가 있을 때만 고치고, 뒤로 가기 기록은 늘리지 않는다
   *  (서랍을 닫으면 지우고, 서랍 안에서 다른 근거로 옮기면 그 번호로 바꾼다). */
  const retarget = useCallback((name, value) => {
    const now = parseHash();
    if (now.name !== 'run' || !now[name] || now[name] === value) return;
    const next = runPath(now.id, now.tab, { ev: now.ev, at: now.at, numbers: now.numbers, [name]: value || undefined });
    try { history.replaceState(history.state, '', location.pathname + location.search + next); } catch { return; }
    const route2 = parseHash();
    applied.current = targetKey(route2);               // 남은 표시는 이미 적용한 것이다(다시 적용하지 않는다)
    setRoute(route2);
  }, []);
  useEffect(() => {
    if (!wanted) { applied.current = ''; return; }
    if (applied.current === wanted || !model || model.id !== route.id || model.running) return;
    const tabWaits = route.tab === 'activity' ? model.partial?.events || model.partial?.evidence : route.tab === 'evidence' && model.partial?.evidence;
    if (route.at && tabWaits) return;                    // 자리는 그 탭이 그려진 뒤에 찾는다
    applied.current = wanted;
    if (route.ev) { if (model.evidence[route.ev]) setEvidenceId(route.ev); else retarget('ev', null); }
    if (route.numbers) { if (model.grounding) setNumbers({ focus: route.numbers === 'try' ? 'try' : null, seq: Date.now() }); else retarget('numbers', null); }
    if (route.at) setAnchor({ id: route.at, seq: Date.now() });
  }, [wanted, model]);

  // 가리킨 자리로 이동(탭이 그려진 뒤)
  useEffect(() => { if (anchor?.id) revealAnchor(anchor.id); }, [anchor]);

  const ctx = useMemo(() => ({
    route, runs, refreshRuns, notify, anchor,
    go: path => { location.hash = path; },
    openRun: (id, tab) => { location.hash = runPath(id, tab); },
    /** 탭을 바꾼다. anchorId 를 주면 그 탭 안의 해당 자리(sig-S2, asm-A3, q-A3)로 이동해 잠깐 짚어 준다. */
    setTab: (tab, anchorId) => {
      if (!runId) return;
      location.hash = runPath(runId, tab);
      setAnchor(anchorId ? { id: anchorId, seq: Date.now() } : null);
      // 가리키는 자리 없이 탭만 바꿀 때는 새 탭의 처음을 보인다(앞 탭에서 내려가 있던 만큼 새 탭도 내려가 있지 않게)
      if (!anchorId) requestAnimationFrame(() => requestAnimationFrame(toTabStart));
    },
    /** 다시 보기 중인 실행이면 { speed, total, paused, hold, pos, … }(api.replayInfo). 화면이 그릴 때마다 지금 상태를 읽는다. */
    replayOf: id => api.replayInfo(id),
    /** 다시 보기를 멈춘다 · 이어 본다 */
    pauseReplay: () => { if (api.pauseReplay()) setReplayTick(n => n + 1); },
    resumeReplay: () => { if (api.resumeReplay()) setReplayTick(n => n + 1); },
    /** 이 실행의 다시 보기가 방금 끝까지 흘렀는지(조사 과정의 끝 줄이 '요약 보고서 보기' 단추를 내놓는다) */
    replayDone: Boolean(runId) && replayDone === runId,
    /** 계좌 파일 점검 예시의 목록 한 줄({ run_id, manager, recommendation, sample, … }). 없으면 null */
    accountExample,
    /** 다시 보기를 끝내고 저장된 결과(요약 보고서)를 바로 연다 */
    endReplay: () => {
      api.endReplay();
      if (runId) location.hash = runPath(runId);
      setReplayCut(n => n + 1);
    },
    // 근거 서랍은 브라우저 기록에 한 칸을 둔다: 서랍을 연 채 '뒤로'를 누르면 화면을 떠나지 않고 서랍만 닫힌다(휴대폰의 뒤로 단추).
    // 서랍 안에서 다른 근거로 옮길 때는 그 칸의 번호만 바꾼다. 주소로 연 서랍(?ev=)은 주소의 표시만 고치고 기록을 늘리지 않는다.
    openEvidence: id => {
      if (id) {
        if (parseHash().ev) retarget('ev', id);
        else {
          try {
            if (history.state?.dgEvidence) history.replaceState({ ...history.state, dgEvidence: id }, '');
            else history.pushState({ ...(history.state || {}), dgEvidence: id }, '');
          } catch { /* 기록에 남기지 못해도 서랍은 연다 */ }
        }
      }
      setEvidenceId(id);
    },
    closeEvidence: () => {
      if (history.state?.dgEvidence) { try { history.back(); return; } catch { /* 아래에서 닫는다 */ } }
      setEvidenceId(null);
      retarget('ev', null);
    },
    /** 숫자 대조 내역 서랍(views/grounding.js). focus 'try': 그 안의 '숫자를 바꿔 직접 확인'으로 간다. 근거 서랍처럼 '뒤로'로 닫힌다 */
    numbers,
    openNumbers: focus => {
      if (!parseHash().numbers && !history.state?.dgNumbers) {
        try { history.pushState({ ...(history.state || {}), dgNumbers: focus === 'try' ? 'try' : '1' }, ''); } catch { /* 기록 없이 연다 */ }
      }
      setNumbers({ focus: focus || null, seq: Date.now() });
    },
    closeNumbers: () => {
      if (history.state?.dgNumbers) { try { history.back(); return; } catch { /* 아래에서 닫는다 */ } }
      setNumbers(null);
      retarget('numbers', null);
    },
    review,
    /** 검토가 누구에게 보이는지: 'shared'(실행 문서에 저장, 모두에게) | 'visitor'(공개 주소: 이 브라우저의 방문자에게만) | null(아직 모름) */
    reviewScope,
    /** 검토자 이름: 검토 저장과 기준 확정에 함께 남는다. 이 브라우저에 기억한다(confirm.js) */
    reviewer,
    setReviewer: name => setReviewerState(saveReviewer(name)),
    setDecision: (signalId, patch) => setReview(r => ({ ...r, [signalId]: { ...(r[signalId] || {}), ...patch } })),
    /** 담당자 검토를 저장한다. 저장했으면 true, 저장할 것이 없거나 실패했으면 false 로 끝난다(오류를 던지지 않는다). */
    saveReview: async who => {
      if (!runId) return false;
      const name = typeof who === 'string' ? saveReviewer(who) : reviewer;   // 검토 띠의 이름 칸에 방금 적은 값을 바로 쓴다
      const saved = docRef.current?.review || {};
      const payload = {};
      for (const [signalId, d] of Object.entries(review)) {
        const decision = d?.decision === 'approve' || d?.decision === 'reject' ? d.decision : null;
        const memo = String(d?.memo || '').trim();
        if (decision) payload[signalId] = { decision, memo };
        // 결정을 거뒀으면 결정 없이 메모만 보낸다. 저장돼 있던 결정도 이것으로 지워진다.
        else if (memo || saved[signalId]?.decision || saved[signalId]?.memo) payload[signalId] = { memo };
      }
      if (!Object.keys(payload).length) { notify('저장할 검토 내용이 없습니다'); return false; }
      try {
        const res = await api.saveReview(runId, payload, name);
        if (name !== reviewer) setReviewerState(name);
        if (res?.scope) setReviewScope(res.scope);
        if (res?.scope === 'visitor' && res.review && typeof res.review === 'object') mine.current = { id: runId, review: res.review, review_log: res.review_log || null };
        const at = new Date().toISOString();
        // 서버가 돌려준 지금 상태와 검토 기록(덧붙인 항목 포함)을 그대로 쓴다. 예전 서버(기록 없음)면 보낸 값으로 고친다
        setDoc(d => (d && d.result?.run_id === runId
          ? res && typeof res.review === 'object' && res.review
            ? { ...d, review: res.review, ...(res.review_log ? { review_log: res.review_log } : {}) }
            : { ...d, review: { ...(d.review || {}), ...Object.fromEntries(Object.entries(payload).map(([k, v]) => [k, { ...v, at }])) } }
          : d));
        clearDraft(runId);                             // 이 브라우저에 남겨 둔 임시 변경은 이제 필요 없다
        notify('검토 내용을 저장했습니다', 'good');
        refreshRuns();                                 // 실행 목록의 판(rev)이 바뀐다: 다시 열 때 정적 사본 대신 서버 문서를 받게
        return true;
      } catch (e) {
        notify(typeof e?.status === 'number' && e.message ? e.message : '검토 내용을 저장하지 못했습니다. 잠시 뒤 다시 시도해 주십시오.', 'bad');
        return false;
      }
    },
    /** 점검 시작. opts.code: 공개 주소의 접근 코드(payload 와 따로 보내 '다시 점검'용으로 기억하는 입력에 남지 않는다) */
    startRun: async (payload, opts = {}) => {
      const r = await api.startRun(payload, opts);
      await refreshRuns();
      if (r.reused) {                                  // 모델을 부르지 않고 끝난 점검을 돌려받았다: 결과(요약 보고서)를 바로 연다
        const { force, ...again } = payload;           // '다시 점검'은 같은 입력에 force 만 붙여 보낸다
        setReused(prev => { const next = { ...prev, [r.run_id]: { reason: r.reason, basis: r.basis || null, payload: again } }; writeReused(next); return next; });
        location.hash = runPath(r.run_id);
      } else location.hash = runPath(r.run_id, 'activity');
      return r;
    },
    local,
    limits, refreshLimits,
    /** 공개 시연 사이트 안내(views/shell.js). 새 점검 화면이 시작 단추 근처에 그린다: <${ctx.PublicNotice} limits=${ctx.limits} /> */
    PublicNotice: PublicRunNotice,
    /** 이 실행이 재사용한 점검이면 { reason, basis, payload } */
    reusedInfo: id => (id ? reused[id] || null : null),
    /** '다시 점검': 같은 입력으로 새로 실행한다(로컬 주소에서만. 서버도 공개 주소에서는 받지 않는다) */
    rerun: payload => api.startRun({ ...payload, force: true }).then(async r => {
      await refreshRuns();
      location.hash = runPath(r.run_id, 'activity');
      return r;
    }),
  }), [route, runs, review, reviewer, runId, anchor, numbers, limits, reused, replayTick, replayDone, accountExample]);

  if (gate && !READONLY) return html`<${AccessGate} reason=${gate} onSubmit=${unlock} />`;
  if (!booted) return html`<div class="boot" aria-busy="true"><${Logo} /></div>`;

  let page;
  if (route.name === 'home') page = html`<${Home} ctx=${ctx} />`;
  else if (route.name === 'how') page = html`<${HowPage} ctx=${ctx} />`;
  else if (READONLY && (route.name === 'new' || route.name === 'portfolio')) page = html`<${ReadonlyNotice} what=${route.name} ctx=${ctx} />`;
  else if (route.name === 'new') page = html`<${NewRun} ctx=${ctx} initialMode=${route.mode} />`;
  else if (route.name === 'portfolio') page = html`<${Portfolio} ctx=${ctx} />`;
  else page = html`<${RunView} m=${model} tab=${route.tab} error=${loadError} ctx=${ctx} />`;
  if (READONLY) page = html`<${ReadonlyBanner} />${page}`;

  const evidence = evidenceId && model ? model.evidence[evidenceId] : null;
  return html`
    <${Shell} ctx=${ctx} currentRunId=${runId}>${page}<//>
    <${EvidenceDrawer} e=${evidence} missingId=${evidenceId && !evidence ? evidenceId : null} m=${model} ctx=${ctx} />
    ${toast && html`<div class=${'toast tone-' + toast.tone} role="status">${toast.text}</div>`}`;
}

initTelemetry();   // 화면 사용 기록(telemetry.js): 연 화면·화면 오류. 접근 코드가 있을 때만 보낸다
const root = document.getElementById('app');
root.textContent = '';   // index.html 이 화면 모듈을 받는 동안 보여 주던 자리 표시를 지우고 그린다
render(html`<${App} />`, root);
