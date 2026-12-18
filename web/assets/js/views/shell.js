// 전체 틀: 왼쪽 사이드바(로고, 새 점검, 점검 기록)와 본문 영역.
// 점검 기록은 운용사별로 묶는다: 운용사마다 최신 점검 하나를 보여 주고, 앞선 점검은 '이전 점검 N건'으로 접어 둔다.
// 지금 연 점검이 앞선 점검이면 그 묶음을 펼쳐 둔다(바로가기 주소로 들어와도 어느 점검인지 보이게).
// 묶음의 순서(orderGroups): 운용사 점검이 펀드·ETF 점검보다 위, 그 안에서는 권고가 무거운 순서, 같으면 최근 순서.
// 계좌 파일 점검 예시(ctx.accountExample)는 목록 맨 위에 고정해 보인다(서버의 실행 목록에는 없는 점검이다).
import { html, cx, useEffect, useRef } from '../lib.js';
import { Icon, Dot } from '../ui.js';
import { RECOMMENDATION, RUN_STATUS } from '../labels.js';
import { plain } from '../rich.js';
import { dateTime, dateOnly, duration, isNum, issuerFull } from '../format.js';
import { runPath } from '../routes.js';
import { READONLY } from '../mode.js';

export const Logo = ({ onDark }) => html`
  <span class=${cx('logo', onDark && 'logo-dark')}>
    <svg viewBox="0 0 32 32" class="logo-mark" aria-hidden="true"><rect width="32" height="32" rx="8" fill="currentColor"/>
      <path d="M9 8h7.2c4.9 0 8.3 3.2 8.3 8s-3.4 8-8.3 8H9V8zm4 3.6v8.8h3c2.6 0 4.3-1.7 4.3-4.4s-1.7-4.4-4.3-4.4h-3z" class="logo-d"/>
      <circle cx="23.5" cy="9" r="3" class="logo-dot"/></svg>
    <span class="logo-word">DiliGent</span>
  </span>`;

const runTime = r => Date.parse(r.created_at) || 0;
const isRunning = r => r.status === 'running';

/** 점검의 기준일('YYYY-MM-DD'): 과거 시점으로 다시 본 점검은 그 기준 시점(as_of), 아니면 실행한 날(현지 날짜).
 *  '최신 점검'은 늦게 실행한 점검이 아니라 기준일이 가장 최근인 점검이다(오늘 만든 2026-05-20 기준 점검이 오늘의 점검을 밀어내지 않게). */
export const referenceDate = r => (/^\d{4}-\d{2}-\d{2}/.test(String(r?.as_of || '')) ? String(r.as_of).slice(0, 10) : dateOnly(r?.created_at));
/** 기준일이 최근인 순서. 같으면 나중에 실행한 점검이 먼저. */
export const byReference = (a, b) => referenceDate(b).localeCompare(referenceDate(a)) || runTime(b) - runTime(a);
/** 과거 시점으로 다시 본 점검(기준 시점이 실행한 날보다 앞선다) */
export const isPastDated = r => Boolean(r?.as_of) && referenceDate(r) < dateOnly(r.created_at);

// 이름 끝의 법인 형태(LLC, L.L.C., Inc., L.P. …). 같은 운용사를 목록에서 고른 정식 이름("… LLC")과 적은 이름("…")으로 점검해도 한 묶음이 되게 뗀다
const LEGAL_TAIL = new Set(['llc', 'lp', 'llp', 'inc', 'incorporated', 'corp', 'corporation', 'co', 'company', 'ltd', 'limited', 'plc', 'the']);

/** 이름 비교용 열쇠: 대소문자·문장부호·끝의 법인 형태를 무시한다. "Akre Capital Management, L.L.C." → "akre capital management" */
export function nameKey(name) {
  const words = String(name || '').toLowerCase().replace(/[.,'’"]/g, '').replace(/[()[\]/]/g, ' ').split(/\s+/).filter(Boolean);
  while (words.length > 1 && LEGAL_TAIL.has(words.at(-1))) words.pop();
  return words.join(' ');
}

/** 실행 목록 한 줄이 알려 주는 대상 식별 번호(서버가 주면): 펀드는 시리즈 ID, 운용사는 CIK(없으면 CRD) */
const idKey = r => (r.series_id ? `series:${r.series_id}` : r.cik ? `cik:${r.cik}` : r.crd ? `crd:${r.crd}` : null);

/** 같은 운용사(펀드)의 점검끼리 묶는다. 식별 번호(CIK·CRD·시리즈 ID)가 있으면 그것으로, 없으면 정리한 이름으로 묶는다.
 *  번호가 없는 점검(예전 서버, 실행 중인 점검)도 같은 이름의 다른 점검이 번호를 알려 주면 그 묶음에 들어간다.
 *  묶음 안은 기준일이 최근인 순서, 묶음끼리는 대표 점검의 기준일 순서(실행 중인 점검이 있는 묶음이 맨 앞). */
export function groupByManager(runs) {
  const list = runs || [];
  const mode = r => (r.mode === 'fund' ? 'fund' : 'manager');
  const byName = new Map();                                  // 이름 열쇠 → 같은 이름의 점검이 알려 준 식별 번호
  for (const r of list) {
    const id = idKey(r), nk = nameKey(r.manager);
    if (id && nk && !byName.has(`${mode(r)}|${nk}`)) byName.set(`${mode(r)}|${nk}`, id);
  }
  const key = r => {
    const nk = nameKey(r.manager);
    return `${mode(r)}|${idKey(r) || byName.get(`${mode(r)}|${nk}`) || (nk ? `name:${nk}` : r.run_id)}`;
  };
  const live = g => g.some(isRunning);
  const map = new Map();
  for (const r of list) {
    const k = key(r);
    if (!map.has(k)) map.set(k, []);
    map.get(k).push(r);
  }
  return [...map.values()].map(g => g.slice().sort(byReference))
    .sort((a, b) => live(b) - live(a) || byReference(a[0], b[0]));
}

const SEVERITY = { REVIEW: 0, WATCH: 1, MAINTAIN: 2 };

/** 목록에 보일 묶음의 순서. 실행 중인 점검이 있는 묶음이 맨 앞, 다음은 운용사 점검, 그다음 펀드·ETF 점검.
 *  그 안에서는 권고가 무거운 순서(심층 점검 상정 → 관찰대상 편입 검토 → 유지 → 권고 없음), 같으면 시연 점검이 있는 묶음, 그다음 기준일이 최근인 순서.
 *  권고는 묶음에서 권고가 있는 가장 최근 점검의 것으로 본다(최근 점검이 중단됐어도 그 운용사의 자리가 바뀌지 않게). */
export function orderGroups(groups) {
  const live = g => g.some(isRunning);
  const kind = g => (g[0]?.mode === 'fund' ? 1 : 0);
  const severity = g => SEVERITY[(g.find(r => RECOMMENDATION[r.recommendation]) || g[0])?.recommendation] ?? 3;
  const shown = g => (g[0]?.demo ? 0 : 1);  // 같은 권고면 소개 화면이 여는 시연 점검이 있는 묶음을 앞에
  return (groups || []).slice().sort((a, b) => live(b) - live(a) || kind(a) - kind(b) || severity(a) - severity(b)
    || shown(a) - shown(b) || byReference(a[0], b[0]));
}

/** 같은 운용사(펀드)의 점검 가운데 이 점검보다 기준일이 최근인 끝난 점검(권고가 있는 것). 없으면 null. 실행 화면이 알린다. */
export function newerRun(runId, runs) {
  const group = groupByManager(runs).find(g => g.some(r => r.run_id === runId));
  if (!group) return null;
  const cur = group.find(r => r.run_id === runId);
  return group.find(r => r.run_id !== runId && r.status === 'completed' && RECOMMENDATION[r.recommendation] && byReference(r, cur) < 0) || null;
}

/** 운용사 점검의 법인명: 서버가 실행 목록에 점검한 13F 제출 법인의 정식 이름(legal_name)을 실어 주면 그것(대문자 표기는 읽기 좋게).
 *  입력한 이름과 같거나, 펀드 점검이거나, 예전 서버·예전 실행이라 없으면 null. */
export function legalNameOf(r) {
  const raw = typeof r?.legal_name === 'string' ? r.legal_name.trim() : '';
  if (!raw || r?.mode === 'fund') return null;
  const legal = issuerFull(raw) || raw;
  return nameKey(legal) === nameKey(r.manager) ? null : legal;
}

/** 목록에 보일 이름: 펀드는 끝의 "(티커)"를 떼어 따로(아랫줄에 적는다), 운용사는 끝의 법인 형태를 뗀다(정식 이름은 툴팁과 실행 화면에).
 *  운용사 점검에 법인명(legalNameOf)이 있으면 입력한 이름 대신 그것을 쓴다("브리지워터" → "Bridgewater Associates").
 *  "Invesco QQQ Trust, Series 1(QQQ)" → { name: "Invesco QQQ Trust, Series 1", ticker: "QQQ" },
 *  "Duquesne Family Office LLC" → { name: "Duquesne Family Office", ticker: null } */
export function listName(r) {
  const full = String(legalNameOf(r) || r?.manager || '').trim();
  if (r?.mode === 'fund') {
    const m = /^(.*\S)\s*\(([A-Z][A-Z0-9.]{0,9})\)$/.exec(full);
    return m ? { name: m[1], ticker: m[2] } : { name: full, ticker: null };
  }
  const words = full.split(/\s+/).filter(Boolean);
  while (words.length > 2 && LEGAL_TAIL.has(words.at(-1).toLowerCase().replace(/[.,]/g, ''))) words.pop();
  return { name: words.join(' ').replace(/,$/, ''), ticker: null };
}

/** 점검 한 건. compact 는 묶음 안의 앞선 점검: 운용사 이름 대신 실행 시각을 앞에 둔다.
 *  과거 시점으로 다시 본 점검은 실행 시각 대신 기준 시점("2026-05-20 기준")을 적는다. */
function RunItem({ r, active, compact, class: cls }) {
  const rec = RECOMMENDATION[r.recommendation];
  const st = RUN_STATUS[r.status] || RUN_STATUS.incomplete;
  const running = isRunning(r);
  const when = dateTime(r.created_at);                 // "2026-11-11 02:19"
  const past = isPastDated(r);
  const stamp = past ? `${referenceDate(r)} 기준` : when.slice(5);
  const verdict = running ? '실행 중' : rec?.label || st.label;
  // 서버가 한 줄 결론·걸린 시간을 주면 툴팁에 보탠다(예전 서버는 주지 않는다)
  const legal = legalNameOf(r);
  const tip = [legal ? `${legal}\n입력한 이름: ${r.manager}` : r.manager, r.example && (r.sample ? '시연용 예시 파일로 한 계좌 파일 점검입니다. 실제 계좌가 아닙니다.' : '계좌 보유내역 파일로 한 점검의 예시입니다.'),
    r.headline && plain(r.headline), past && `기준 시점 ${referenceDate(r)}(과거 시점 점검)`, when && `${when} 실행`,
    !running && isNum(r.duration_s) && `${duration(r.duration_s)} 걸림`].filter(Boolean).join('\n');
  const dot = running ? html`<${Dot} tone="info" live />` : html`<${Dot} tone=${rec?.tone || st.tone} />`;
  const shown = listName(r);
  // 아랫줄의 종류 표시: 운용사 점검(대부분)은 적지 않고, 펀드(티커)·계좌 파일·가상 데이터만 적는다. 실행 시각의 시·분은 툴팁과 실행 화면에 있다
  const kind = r.synthetic ? html`<span>가상</span>` : shown.ticker ? html`<span class="run-item-tk" title="티커">${shown.ticker}</span>`
    : r.mode === 'account' ? html`<span>계좌 파일</span>` : r.mode === 'fund' ? html`<span>펀드</span>` : null;
  return html`
    <a class=${cx('run-item', compact && 'is-compact', active && 'is-active', cls)} href=${runPath(r.run_id)} title=${tip || undefined} aria-current=${active ? 'page' : undefined}>
      ${compact ? html`
        <span class="run-item-top">${dot}<span class="run-item-when num">${stamp || '시각 미상'}</span><span class="run-item-verdict">${verdict}</span></span>` : html`
        <span class="run-item-top">${dot}<span class="run-item-name">${shown.name || '이름 없는 점검'}</span></span>
        <span class="run-item-meta">
          <span>${verdict}</span>
          ${kind && html`<span aria-hidden="true">·</span>${kind}`}
          ${stamp && html`<span aria-hidden="true">·</span><span class="num">${past ? stamp : stamp.slice(0, 5)}</span>`}
        </span>
        ${r.example && html`<span class="run-item-flag"><span class="run-item-tag">${r.sample ? '시연용 예시 파일' : '계좌 파일 점검 예시'}</span></span>`}`}
    </a>`;
}

/** 운용사 하나의 점검 묶음 */
function RunGroup({ runs, currentRunId }) {
  const [latest, ...older] = runs;
  const activeOlder = older.find(r => r.run_id === currentRunId) || null;
  return html`
    <div class=${cx('run-group', activeOlder && 'has-active-older')}>
      <${RunItem} r=${latest} active=${latest.run_id === currentRunId} class="run-latest" />
      ${older.length > 0 && html`
        <details class="run-older" open=${activeOlder || older.some(isRunning) ? true : undefined}>
          <summary><${Icon} name="chevronRight" size=${12} />이전 점검 ${older.length}건</summary>
          <div class="run-older-list">${older.map(r => html`<${RunItem} r=${r} active=${r.run_id === currentRunId} compact key=${r.run_id} />`)}</div>
        </details>`}
      ${activeOlder && html`<${RunItem} r=${activeOlder} active class="run-mobile-only" />`}
    </div>`;
}

/** 공개 시연 사이트 안내(새 점검 화면의 시작 단추 근처). 공개 주소(GET /api/limits 의 public: true)에서만 그린다.
 *  입력한 선정 논리와 점검 결과는 접근 코드를 가진 다른 방문자도 볼 수 있으므로, 실제 내부 문서의 문장을 넣지 않게 알린다. */
export function PublicRunNotice({ limits }) {
  if (READONLY || limits?.public !== true) return null;
  return html`<p class="public-note" role="note"><${Icon} name="info" size=${14} />
    <span>공개 시연 사이트입니다. 입력한 선정 논리와 점검 결과는 접근 코드를 가진 다른 방문자도 볼 수 있습니다. 실제 내부 문서의 문장은 넣지 마십시오.</span></p>`;
}

/** 본문으로 건너뛰기: 주소(해시)를 바꾸지 않고 본문으로 초점을 옮긴다(해시는 화면 주소로 쓴다) */
function skipToMain(e) {
  e.preventDefault();
  const main = document.getElementById('main');
  if (!main) return;
  main.focus({ preventScroll: true });
  main.scrollIntoView({ block: 'start' });
}

export function Shell({ ctx, currentRunId, children }) {
  const runs = ctx.runs;
  const real = orderGroups(groupByManager((runs || []).filter(r => !r.synthetic)));
  const synthRuns = (runs || []).filter(r => r.synthetic);
  const synth = groupByManager(synthRuns);
  // 계좌 파일 점검 예시: 서버 목록에 이미 있으면 따로 그리지 않는다
  const example = ctx.accountExample && !(runs || []).some(r => r.run_id === ctx.accountExample.run_id) ? ctx.accountExample : null;
  // 지금 연 점검이 목록에서 보이게 목록만 민다(넓은 화면은 세로, 좁은 화면은 가로. 본문의 스크롤은 건드리지 않는다)
  const listRef = useRef(null);
  const listed = Array.isArray(runs) ? runs.length : -1;
  useEffect(() => {
    const box = listRef.current;
    if (!box || !currentRunId) return;
    const el = [...box.querySelectorAll('.run-item.is-active')].find(x => x.getClientRects().length > 0);
    if (!el) return;
    const b = box.getBoundingClientRect(), r = el.getBoundingClientRect();
    if (r.top < b.top || r.bottom > b.bottom) box.scrollTop += r.top - b.top - (b.height - r.height) / 2;
    if (r.left < b.left || r.right > b.right) box.scrollLeft += r.left - b.left - (b.width - r.width) / 2;
  }, [currentRunId, listed, Boolean(example)]);
  return html`
    <a class="skip-link" href="#main" onClick=${skipToMain}>본문으로 건너뛰기</a>
    <div class="shell">
      <aside class="sidebar">
        <a class="sidebar-brand" href="#/" aria-label="DiliGent 소개"><${Logo} /></a>
        ${!READONLY && html`<a class="btn btn-primary sidebar-new" href="#/new"><${Icon} name="plus" />새 점검 시작</a>`}
        <nav class="sidebar-nav">
          <a class=${cx('nav-item', ctx.route.name === 'home' && 'is-active')} href="#/"><${Icon} name="home" />소개</a>
          <a class=${cx('nav-item', ctx.route.name === 'how' && 'is-active')} href="#/how" aria-current=${ctx.route.name === 'how' ? 'page' : undefined}><${Icon} name="route" />작동 방식</a>
          ${!READONLY && html`<a class=${cx('nav-item', ctx.route.name === 'portfolio' && 'is-active')} href="#/portfolio" aria-current=${ctx.route.name === 'portfolio' ? 'page' : undefined}><${Icon} name="building" />운용사 현황</a>`}
        </nav>
        <div class="sidebar-scroll" ref=${listRef}>
          ${!READONLY && html`<a class=${cx('pf-mobile-entry', ctx.route.name === 'portfolio' && 'is-active')} href="#/portfolio"><${Icon} name="building" size=${15} />운용사 현황</a>`}
          <div class="sidebar-label">점검 기록</div>
          ${runs == null && html`<div class="sidebar-empty">불러오는 중입니다.</div>`}
          ${runs?.offline && html`<div class="sidebar-offline" role="status"><${Icon} name="alert" size=${13} /><span>서버에 연결하지 못해 시연용 점검만 보여 드립니다. 새 점검은 잠시 뒤 다시 시도해 주십시오.</span></div>`}
          ${runs?.failed ? html`<div class="sidebar-offline" role="status"><${Icon} name="alert" size=${13} /><span>점검 기록을 불러오지 못했습니다. 조금 뒤 자동으로 다시 불러옵니다.</span></div>`
            : runs && !runs.length && !example && html`<div class="sidebar-empty">아직 점검 기록이 없습니다.</div>`}
          ${example && html`<div class="run-group run-pinned"><${RunItem} r=${example} active=${example.run_id === currentRunId} class="run-latest" /></div>`}
          ${real.map(g => html`<${RunGroup} runs=${g} currentRunId=${currentRunId} key=${g[0].run_id} />`)}
          ${synthRuns.length > 0 && html`<details class="sidebar-more" open=${synthRuns.some(r => r.run_id === currentRunId) || undefined}>
            <summary><${Icon} name="chevronRight" size=${12} />가상 데이터 점검 ${synthRuns.length}건</summary>
            ${synth.map(g => html`<${RunGroup} runs=${g} currentRunId=${currentRunId} key=${g[0].run_id} />`)}</details>`}
        </div>
        <div class="sidebar-foot">
          <span><${Icon} name="database" /> SEC 공개 공시 · 13F·N-PORT·IAPD</span>
          <span class="faint">투자 의견이 아닙니다. 최종 판단은 담당자가 합니다.</span>
        </div>
      </aside>
      <main class="main" id="main" tabindex="-1">${children}</main>
    </div>`;
}
