// 소개 화면(#/). 화면에 사실로 내보이는 수치와 사례는 전부 저장된 SEC 실데이터 점검 한 건에서
// 그 자리에서 계산한다(고정값 없음). 그런 실행이 없거나 불러오지 못하면 사례 자리만 일반 설명으로 바뀌고
// 화면은 그대로 완결된 모습을 유지한다.
import { html, cx, useState, useEffect, useMemo } from '../lib.js';
import * as api from '../api.js';
import { buildModel } from '../model.js';
import { Icon, Chip, Skeleton } from '../ui.js';
import { SegmentBar } from '../charts.js';
import { inline, plain } from '../rich.js';
import { RECOMMENDATION, ASSUMPTION_STATUS, ASSUMPTION_STATUS_ORDER, REDTEAM, REDTEAM_CHECKS, AGENTS, PHASES, STAGES, TOOLS, agentName, magnitudeWord } from '../labels.js';
import { REMAINING_SIGNALS, directionSplitText } from '../labels.js';
import { num, quarter, duration, metricValue, usdCents, isNum } from '../format.js';
import { DEMO_THESIS, DEMO_THESIS_PILL } from '../wording.js';
import { runPath, portfolioPath, HOW_PATH } from '../routes.js';
import { READONLY } from '../mode.js';
import { showcaseHint } from '../runload.js';
import { byReference } from './shell.js';
import { citationIndex } from './evidence.js';
import { hasSources } from './lineage.js';
import { activityTargets } from './activity.js';
import { canTryNumbers } from './grounding.js';

const DEMO_REPLAY_SPEED = 6;                  // '조사 과정 다시 보기' 링크의 배속(2~3분 기록을 30초 안팎에. 계획 변경·반대 측 검증 시작에서는 잠깐 멈춘다)
const models = new Map();   // 실행 번호 → 화면 모델. 소개 화면으로 돌아올 때 다시 받지 않는다.

/** 소개 화면에 쓸 실행: 끝난 SEC 실데이터 실행 가운데 시연용으로 지정된 것, 없으면 가장 최근 점검.
 *  시연용 가운데서는 운용사 점검(주 사용처)을 펀드 점검보다 먼저 고른다. 펀드 점검이 더 최근이어도 첫 화면은 운용사 점검.
 *  '최근'은 기준일 순서다(과거 시점으로 다시 본 점검은 그 기준 시점으로 센다, shell.byReference). */
export function pickShowcase(runs) {
  const ok = r => !r.synthetic && r.status === 'completed' && RECOMMENDATION[r.recommendation];
  const manager = r => (r.mode || 'manager') === 'manager';
  const ordered = (runs || []).slice().sort(byReference);
  return ordered.find(r => r.demo && manager(r) && ok(r))
    || ordered.find(r => r.demo && ok(r))
    || ordered.find(ok) || null;
}

// 배포한 화면: 실행 목록(서버 API)이 오기 전에 먼저 읽을 시연용 실행. 배포 때 pickShowcase 와 같은 규칙으로 골라 index.html 에 적는다(runload.js)
const HINT = READONLY ? null : showcaseHint();
const inflight = new Map();  // 실행 번호 → 받는 중인 화면 모델(목록이 와서 다시 고를 때 같은 실행을 두 번 받지 않게)

function loadModel(id) {
  if (!inflight.has(id)) {
    inflight.set(id, api.getSavedRun(id).then(doc => {      // 다시 보기 주소에서도 '실행 중'으로 꾸미지 않은 저장본
      const model = buildModel(doc);
      if (!RECOMMENDATION[model.recommendation]) throw new Error('no brief');
      models.set(id, model);
      return model;
    }).finally(() => inflight.delete(id)));
  }
  return inflight.get(id);
}

/** state: 'loading' | 'ready' | 'none'. 목록이 오기 전에는 미리 고른 시연용 실행(HINT)을 보여 주고, 목록이 오면 목록으로 고른 실행을 따른다(대개 같다). */
function useShowcase(runs) {
  const listed = runs != null;
  const pick = useMemo(() => pickShowcase(runs), [runs]);
  const id = listed ? pick?.run_id || null : HINT;
  const [m, setM] = useState(() => (id && models.get(id)) || null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (!id) return undefined;
    if (models.has(id)) { setM(models.get(id)); return undefined; }
    let alive = true;
    setFailed(false);
    loadModel(id).then(model => { if (alive) setM(model); }).catch(() => { if (alive) setFailed(true); });
    return () => { alive = false; };
  }, [id, listed]);
  const ready = m && m.id === id;
  const state = !listed ? (ready ? 'ready' : 'loading') : !id || failed ? 'none' : ready ? 'ready' : 'loading';
  // hypothetical: 이 실행의 선정 논리가 시연용 가상 글인지(시연용으로 지정된 실행이거나, 예시 글 그대로일 때). HINT 는 시연용 실행이다
  const hypothetical = Boolean(ready && ((listed ? pick?.demo : true) || String(m.thesis || '').trim() === DEMO_THESIS));
  return { state, id: state === 'none' ? null : id, m: state === 'ready' ? m : null, hypothetical };
}

const savedHref = (id, tab) => runPath(id, tab);
// 새 탭으로 열 때 쓰는 주소. 평범하게 누르면 주소에 ?replay 를 붙이지 않고 앱 안에서 다시 보기를 시작한다(api.startReplay)
const replayHref = id => `${location.pathname}?replay=${DEMO_REPLAY_SPEED}${runPath(id, 'activity')}`;
/** 링크를 평범하게 누르면 앱 안에서 이동하고, 새 탭 열기 등은 브라우저에 맡긴다 */
const inApp = go => e => {
  if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button) return;
  e.preventDefault();
  go();
};

/** 신호 제목: 에이전트가 쓴 제목, 없으면(버린 신호) 모델이 신호 종류와 사실 값으로 만든 제목 */
const signalTitle = s => s.headline || s.title || '신호';
const periods = m => (m.focus?.period_old && m.focus?.period_new ? `${quarter(m.focus.period_old)} → ${quarter(m.focus.period_new)}` : null);

/** 문장 속 숫자에 밑줄을 긋는다. 수치 대조가 세지 않는 것(날짜, 분기, 근거 번호, 13F 같은 이름 속 숫자)은 뺀다. 나머지는 inline 이 그린다. */
const NUM_TOKEN = new RegExp(
  '(\\d{4}-\\d{2}-\\d{2}|\\d{4}년|\\d{1,2}월|\\d{1,2}일|\\d+\\s*개?\\s*분기|상위\\s*\\d+|최근\\s*\\d+|\\b[EAS]\\d{1,3}\\b)'
  + '|([-−+]?\\d+(?:,\\d{3})*(?:\\.\\d+)?(?:%p|%|\\s?(?:조|억|만)(?:\\s?달러)?|\\s?달러|주|개|건|배)?)', 'g');
function withNumbers(text, rc) {
  const src = plain(text);
  const out = [];
  let buf = '', last = 0, t;
  NUM_TOKEN.lastIndex = 0;
  while ((t = NUM_TOKEN.exec(src))) {
    buf += src.slice(last, t.index);
    last = t.index + t[0].length;
    if (t[1] || /[A-Za-z]/.test(src[last] || '') || /[A-Za-z_]$/.test(buf)) { buf += t[0]; continue; }
    if (buf) { out.push(...inline(buf, rc)); buf = ''; }
    out.push(html`<span class="lp-num">${t[0]}</span>`);
  }
  buf += src.slice(last);
  if (buf) out.push(...inline(buf, rc));
  return out;
}

/** "2분 8초" → 숫자는 크게, 단위는 작게 */
const bigUnits = text => String(text).split(/(\d[\d,.]*)/).filter(Boolean).map(p => (/^\d/.test(p) ? p : html`<small>${p.trim()}</small>`));

/* ───────────── 첫 화면 ───────────── */

/** 첫 화면 카드에 보일 신호 두 건: 영향이 큰 순서의 앞 두 건. 반대 측 검증에서 영향을 낮춘 신호가 그 밖에 있으면 둘째 자리에 그 신호를
 *  보인다(카드만 보고 반대 측이 모든 판정을 그대로 둔 것으로 읽히지 않게). 순서는 요약 보고서의 순서 그대로다. */
export function previewSignals(m) {
  const all = m?.topSignals || [];
  const lowered = all.find(s => (REDTEAM[s.redteam] ? s.redteam : s.verdict?.verdict) === 'DOWNGRADE');
  return lowered && all.indexOf(lowered) > 1 ? [all[0], lowered] : all.slice(0, 2);
}

function Preview({ m, href, onOpen, rc }) {
  const rec = RECOMMENDATION[m.recommendation];
  const segs = ASSUMPTION_STATUS_ORDER.map(k => ({ label: ASSUMPTION_STATUS[k].label, tone: ASSUMPTION_STATUS[k].tone, value: m.counts[k] }));
  const top = previewSignals(m);
  const g = m.grounding;
  const span = periods(m);
  return html`
    <div class="pv-stage">
      <article class="pv" aria-label=${`${m.manager} 점검 결과 미리 보기`}>
        <header class="pv-top">
          <span class="pv-top-name"><${Icon} name="flag" size=${14} />점검 요약 보고서</span>
          <span class="pv-top-src"><${Icon} name="database" size=${13} />${m.sourceName || 'SEC EDGAR / IAPD'} 공개 공시</span>
        </header>
        <div class="pv-id">
          <div class="pv-id-text">
            <h2 class="pv-manager">${m.manager}</h2>
            ${span && html`<p class="pv-period">${span} 비교</p>`}
          </div>
          <div class=${'pv-rec tone-' + rec.tone}><span class="pv-rec-k">권고</span><span class="pv-rec-v">${rec.label}</span></div>
        </div>
        ${m.headline && html`<p class="pv-headline">${inline(plain(m.headline), rc)}</p>`}
        ${m.assumptions.length > 0 && html`<div class="pv-sec">
          <div class="pv-k"><span>가정 ${num(m.assumptions.length)}개의 상태</span></div>
          <${SegmentBar} segments=${segs} height=${8} />
        </div>`}
        <div class="pv-sec">
          <div class="pv-k"><span>${REMAINING_SIGNALS}${m.topSignals.length ? ` ${num(m.topSignals.length)}건` : ''}</span>
            ${directionSplitText(m.topSignals) && html`<span class="pv-k-n">${directionSplitText(m.topSignals)}</span>`}</div>
          ${top.length ? html`<ol class="pv-signals">${top.map(s => {
            const rt = REDTEAM[s.redteam];
            return html`<li class=${'pv-signal tone-' + (rt?.tone || 'neutral')}>
              <span class="pv-signal-bar"></span>
              <div>
                <p class="pv-signal-h">${inline(plain(signalTitle(s)), rc)}</p>
                ${rt && html`<p class="pv-signal-m"><span class="pv-rt"><${Icon} name="swords" size=${13} />반대 측 검증</span><${Chip} def=${rt} /></p>`}
              </div>
            </li>`;
          })}</ol>` : html`<p class="pv-none">${rec.blurb}</p>`}
        </div>
        <footer class="pv-foot">
          ${g && g.checked > 0 ? html`<span class=${cx('pv-ground', g.pass ? 'tone-good' : 'tone-warn')}>
              <${Icon} name=${g.pass ? 'shieldCheck' : 'alert'} size=${15} />${g.matched === g.checked
                ? html`숫자 <b class="num">${num(g.checked)}개</b> 모두 출처 확인`
                : html`숫자 <b class="num">${num(g.checked)}개 중 ${num(g.matched)}개</b> 출처 확인`}</span>`
            : html`<span class="pv-ground tone-neutral">근거 자료 ${num(m.evidenceList.length)}건</span>`}
          <a class="pv-open" href=${href} onClick=${onOpen}>전체 요약 보고서<${Icon} name="arrowRight" size=${14} /></a>
        </footer>
      </article>
    </div>`;
}

const PreviewSkeleton = () => html`
  <div class="pv-stage" aria-hidden="true">
    <div class="pv pv-loading">
      <div class="pv-top"><${Skeleton} w=${92} h=${12} /><${Skeleton} w=${150} h=${12} /></div>
      <div class="pv-id"><div class="pv-id-text"><${Skeleton} w=${230} h=${24} /><div style="height:8px"></div><${Skeleton} w=${170} h=${12} /></div><${Skeleton} w=${104} h=${52} /></div>
      <div class="pv-sec"><${Skeleton} w=${96} h=${12} /><div style="height:16px"></div><${Skeleton} h=${8} /><div style="height:12px"></div><${Skeleton} w=${250} h=${14} /></div>
      <div class="pv-sec"><${Skeleton} w=${130} h=${12} /><div style="height:16px"></div><${Skeleton} h=${76} /><div style="height:8px"></div><${Skeleton} h=${96} /></div>
      <div class="pv-foot"><${Skeleton} w=${170} h=${14} /><${Skeleton} w=${80} h=${14} /></div>
    </div>
  </div>`;

/** 실데이터 실행이 없을 때: 요약 보고서가 무엇으로 이루어지는지 보여 준다(숫자 없음) */
const PreviewAnatomy = () => html`
  <div class="pv-stage">
    <article class="pv" aria-label="점검 요약 보고서의 구성">
      <header class="pv-top">
        <span class="pv-top-name"><${Icon} name="flag" size=${14} />점검 요약 보고서의 구성</span>
        <span class="pv-top-src"><${Icon} name="database" size=${13} />SEC EDGAR / IAPD 공개 공시</span>
      </header>
      <dl class="pv-anatomy">
        <div><dt>권고</dt><dd>${Object.values(RECOMMENDATION).map(r => html`<${Chip} def=${r} />`)}</dd></div>
        <div><dt>가정별 상태</dt><dd>${ASSUMPTION_STATUS_ORDER.slice().reverse().map(k => html`<${Chip} def=${ASSUMPTION_STATUS[k]} dot />`)}</dd></div>
        <div><dt>반대 측 판정</dt><dd>${['UPHOLD', 'DOWNGRADE', 'DISMISS'].map(k => html`<${Chip} tone=${REDTEAM[k].tone}>${REDTEAM[k].label}</${Chip}>`)}</dd></div>
        <div><dt>수치 대조</dt><dd class="pv-anatomy-text">요약 보고서 문장 속 숫자를 근거 데이터와 대조한 결과</dd></div>
        <div><dt>추가 질의</dt><dd class="pv-anatomy-text">공시로 확인할 수 없는 것을 운용사 면담에서 물을 질문으로</dd></div>
      </dl>
      <footer class="pv-foot">
        <span class="pv-ground tone-neutral">${READONLY ? '저장된 점검 기록을 불러오면 실제 결과가 이 자리에 표시됩니다' : '첫 점검이 끝나면 실제 결과가 이 자리에 표시됩니다'}</span>
        ${!READONLY && html`<a class="pv-open" href="#/new">시작<${Icon} name="arrowRight" size=${14} /></a>`}
      </footer>
    </article>
  </div>`;

/* ───────────── 처음이라면 이 순서로 ───────────── */

/** 숫자의 출처를 따라가 볼 근거: 요약 보고서가 인용했고 계산에 쓴 자료(공시 원문까지)가 남아 있는 것. 종목 상세를 먼저 고른다(보유내역 공시의
 *  그 종목 줄로 이어진다). 없으면 null. */
function tracedEvidence(m) {
  const cited = Object.keys(citationIndex(m)).filter(id => m.evidence?.[id] && hasSources(id, m));
  const n = id => Number(String(id).replace(/\D/g, '')) || 0;
  return cited.sort((a, b) => n(a) - n(b)).find(id => m.evidence[id].type === 'position') || cited[0] || null;
}

/** 처음 온 사람이 볼 곳(한 점검 안의 네 곳과 운용사 현황): [{ key, title, line, links: [{ label, href }] }]. 주소는 시연용 실행의 그 자리를 바로 연다(routes.js 의 ?ev·?at·?numbers).
 *  다섯째는 운용사 현황(#/portfolio?history=)을 시연용 운용사의 점검 이력을 펼쳐 연다. 운용사 현황이 없는 화면(읽기 전용 데모, 서버에 닿지 않을 때)에서는 뺀다.
 *  m(시연용 실행의 화면 모델)이 아직 없으면 주소 없이 글만 준다. 그 실행에 가리킬 자리가 없으면(근거 계보, 반대 측 단계, 계획 변경,
 *  바꿔 볼 숫자) 그 탭의 주소로 바꾸거나 그 링크를 뺀다: 열리지 않는 링크는 만들지 않는다. */
export function firstVisitSteps(m, id, runs) {
  const to = (tab, target) => (m && id ? runPath(id, tab, target) : null);
  const ev = m ? tracedEvidence(m) : null;
  const act = m ? activityTargets(m) : { redteam: null, planChange: null };
  const tryable = m ? canTryNumbers(m, runs) : !READONLY;
  const broken = m ? (m.counts?.BROKEN > 0 ? '훼손' : m.counts?.WEAKENED > 0 ? '약화' : null) : '훼손';
  const steps = [
    { key: 'brief', title: '요약 보고서', line: broken ? `권고와, 어느 가정이 ${broken}됐는지` : '권고와 가정별 판정',
      links: [{ label: '요약 보고서 열기', href: to('brief') }] },
    { key: 'source', title: '숫자의 출처', line: !m || ev ? '요약 보고서의 숫자 하나가 어느 SEC 공시 원문에서 나왔는지' : '요약 보고서가 인용한 근거 자료',
      links: [{ label: !m || ev ? '근거 계보 열기' : '근거 자료 열기', href: to('evidence', ev ? { ev } : undefined) }] },
    { key: 'redteam', title: '반대 측 검증', line: !m || act.planChange ? '반대 측이 판정을 다시 따진 과정과, 조사 도중 계획을 바꾼 자리' : '반대 측이 판정을 다시 따진 과정',
      links: [{ label: !m || act.redteam ? '반대 측 검증 보기' : '조사 과정 열기', href: to('activity', act.redteam ? { at: act.redteam } : undefined) },
        (!m || act.planChange) && { label: '계획 변경 보기', href: to('activity', act.planChange ? { at: act.planChange } : undefined) }].filter(Boolean) },
    tryable ? { key: 'try', title: '직접 바꿔 보기', line: '요약 보고서의 숫자를 바꾸면 대조에서 반려되는지', links: [{ label: '숫자 바꿔 보기', href: to('brief', { numbers: 'try' }) }] }
      : !m || m.grounding ? { key: 'numbers', title: '숫자 대조', line: '요약 보고서의 숫자마다 어느 근거의 값과 맞췄는지', links: [{ label: '숫자 대조 내역 열기', href: to('brief', { numbers: '1' }) }] }
      : null,
    !READONLY && !runs?.offline ? { key: 'portfolio', title: '여러 운용사를 한 표로 보기', short: '운용사 현황', line: m ? `운용사별 최근 권고와 ${m.manager}의 점검 이력` : '운용사별 최근 권고와 한 운용사의 점검 이력',
      links: [{ label: '운용사 현황 열기', href: m && id ? portfolioPath(id) : null }] } : null,
  ];
  return steps.filter(Boolean);
}

/** 첫 화면 아래 한 줄: 처음 온 사람이 볼 곳을 순서대로 적는다. 걸음마다 링크 하나(그 걸음의 첫 링크)만 두고, 설명은 풍선 도움말로 준다.
 *  시연용 실행이 없으면 그리지 않는다. */
function FirstVisit({ show, ctx }) {
  const { state, id, m } = show;
  if (state === 'none') return null;
  const steps = firstVisitSteps(m, id, ctx.runs);
  return html`
    <nav class="lp-first" aria-labelledby="lp-first-title">
      <h2 class="lp-first-title" id="lp-first-title">처음이라면 이 순서로</h2>
      <ol class="lp-first-list">${steps.map((st, i) => {
        const l = st.links[0];
        return html`<li key=${st.key}>
          <a class=${cx('lp-first-step', !l.href && 'is-pending')} href=${l.href || undefined} title=${st.line}
            aria-disabled=${l.href ? undefined : 'true'} onClick=${l.href ? inApp(() => ctx.go(l.href)) : undefined}>
            <span class="lp-first-n num" aria-hidden="true">${i + 1}</span>${st.short || st.title}</a>
        </li>`;
      })}</ol>
    </nav>`;
}

function Hero({ show, ctx }) {
  const { state, id, m } = show;
  const open = inApp(() => ctx.openRun(id));
  const rc = { assumptionById: m?.assumptionById, onEvidence: () => ctx.openRun(id, 'evidence') };
  return html`
    <section class="lp-hero">
      <div class="lp-wrap lp-hero-grid">
        <div class="lp-hero-copy">
          <p class="lp-kicker"><span class="lp-kicker-dot"></span>위탁운용사 정기 점검 에이전트</p>
          <h1 class="lp-h1">선정 이유가 이번 분기에도<br />유효한지 점검합니다</h1>
          <p class="lp-lead">담당자가 쓴 선정 논리를 가정으로 나누고, 분기마다 SEC 공시로 가정 하나하나를 판정합니다.</p>
          ${state === 'none' && READONLY ? html`
            <p class="lp-replay lp-replay-note">저장된 점검 기록을 불러오지 못했습니다. 잠시 뒤 다시 열어 주십시오.</p>`
          : state === 'none' ? html`
            <div class="lp-cta">
              <a class="btn btn-lg lp-btn-solid" href="#/new" onClick=${inApp(() => ctx.go('#/new'))}>새 점검 시작<${Icon} name="arrowRight" /></a>
            </div>
            <p class="lp-replay lp-replay-note">${ctx.runs?.failed
              ? '점검 기록을 불러오지 못했습니다. 서버가 잠시 응답하지 않았을 수 있습니다. 조금 뒤 자동으로 다시 불러옵니다.'
              : '저장된 점검이 아직 없습니다. 첫 점검을 시작하면 결과가 이 화면에 나타납니다.'}</p>` : html`
            <div class="lp-cta">
              <a class=${cx('btn btn-lg lp-btn-solid', !id && 'is-pending')} href=${id ? savedHref(id) : undefined} onClick=${id ? open : undefined} aria-disabled=${id ? undefined : 'true'}>시연 결과 보기<${Icon} name="arrowRight" /></a>
              <a class=${cx('btn btn-lg lp-btn-line lp-btn-replay', !id && 'is-pending')} href=${id ? replayHref(id) : undefined} aria-disabled=${id ? undefined : 'true'} tabindex=${id ? undefined : -1}
                title=${m && isNum(m.stats.durationSec) ? `실제 기록 ${duration(m.stats.durationSec)}을 ${DEMO_REPLAY_SPEED}배속으로 보여 줍니다` : undefined}
                onClick=${id ? inApp(() => { api.startReplay(id, DEMO_REPLAY_SPEED); ctx.openRun(id, 'activity'); }) : undefined}>
                <span class="lp-replay-icon"><${Icon} name="play" size=${10} /></span>조사 과정 다시 보기</a>
            </div>`}
        </div>
        <div class="lp-hero-stage">
          ${state === 'ready' ? html`<${Preview} m=${m} href=${savedHref(id)} onOpen=${open} rc=${rc} />`
            : state === 'loading' ? html`<${PreviewSkeleton} />` : html`<${PreviewAnatomy} />`}
        </div>
        <${FirstVisit} show=${show} ctx=${ctx} />
      </div>
    </section>`;
}

/* ───────────── 측정값 ───────────── */

function Proof({ show, ctx }) {
  const { state, id, m } = show;
  if (state === 'none') {
    const rules = [
      { icon: 'chart', t: '숫자는 코드가 계산', d: '비중, 회전율, 주가 효과와 매매 효과를 공시 원문에서 계산합니다.' },
      { icon: 'swords', t: '모든 판정에 반대 측 검증', d: '조사 에이전트의 대화를 보지 않은 별도 에이전트가 다른 설명을 찾아 반박합니다.' },
      { icon: 'layers', t: '근거 번호로만 인용', d: '요약 보고서의 숫자는 근거 자료와 대조되고, 어긋나면 반려됩니다.' },
      { icon: 'user', t: '최종 판단은 담당자', d: '신호마다 승인하거나 기각하고 메모를 남깁니다.' },
    ];
    return html`<section class="lp-proof"><div class="lp-wrap">
      <ul class="lp-rules">${rules.map(r => html`<li><span class="lp-rule-icon"><${Icon} name=${r.icon} /></span><div><b>${r.t}</b><p>${r.d}</p></div></li>`)}</ul>
    </div></section>`;
  }
  if (state === 'loading') {
    return html`<section class="lp-proof" aria-hidden="true"><div class="lp-wrap">
      <div class="lp-proof-cap"><${Skeleton} w=${360} h=${13} /></div>
      <div class="lp-proof-grid">${[0, 1, 2, 3, 4, 5].map(() => html`<div class="lp-proof-item"><${Skeleton} w=${88} h=${34} /><div style="height:10px"></div><${Skeleton} w="80%" h=${12} /></div>`)}</div>
    </div></section>`;
  }
  const s = m.stats, g = m.grounding;
  const items = [
    isNum(s.durationSec) && { v: bigUnits(duration(s.durationSec)), l: '입력부터 요약 보고서까지' },
    g && g.checked > 0 && { v: [`${Math.floor((g.matched / g.checked) * 100)}`, html`<small>%</small>`],
                            l: g.matched === g.checked ? `숫자 출처 확인 · ${num(g.checked)}개 모두` : `숫자 출처 확인 · ${num(g.checked)}개 중 ${num(g.matched)}개` },
    s.lookups > 0 && { v: [num(s.lookups), html`<small>회</small>`], l: '에이전트가 고른 조회' },
    isNum(s.costUsd) && s.costUsd > 0 && { v: [html`<small class="lp-proof-pre">$</small>`, usdCents(s.costUsd).replace('$', '')], l: '모델 비용(정가 환산)' },
    m.trend && { v: [num(m.trend.length + 1), html`<small>개 분기</small>`], l: '살펴본 13F 보유내역' },
    m.ddq.length > 0 && { v: [num(m.ddq.length), html`<small>문항</small>`], l: '면담에서 물을 추가 질의' },
  ].filter(Boolean);
  if (!items.length) return null;
  const span = periods(m);
  return html`
    <section class="lp-proof">
      <div class="lp-wrap">
        <p class="lp-proof-cap">
          <span class="lp-proof-tag">실제 점검 한 건에서 측정</span>
          <span>${m.manager}${span ? ` · ${span} 비교` : ''}</span>
          ${id && html`<a class="lp-proof-link" href=${savedHref(id)} onClick=${inApp(() => ctx.openRun(id))}>이 점검 열기<${Icon} name="arrowRight" size=${13} /></a>`}
        </p>
        <dl class="lp-proof-grid" style=${`--cols:${items.length}`}>${items.map(it => html`
          <div class="lp-proof-item"><dd class="lp-proof-v">${it.v}</dd><dt class="lp-proof-l">${it.l}</dt></div>`)}</dl>
      </div>
    </section>`;
}

/* ───────────── 작동 방식 ───────────── */

const CODE_KEEPS = [
  '단계 순서와 단계별 통과 조건',
  '비중, 회전율, 주가 효과와 매매 효과 같은 모든 수치 계산',
  '존재하는 신호, 가정, 근거 번호만 인용했는지',
  '요약 보고서 문장 속 숫자가 근거 데이터에 있는지',
];
const AGENT_DECIDES = [
  '이름이 같은 여러 법인 가운데 어느 곳이 그 운용사인지',
  '어느 두 분기를 비교하고, 몇 분기 전까지 넓혀 볼지',
  '어떤 신호를 어떤 조회로 더 파고들지, 언제 충분한지',
  '공시로 잴 수 없는 가정을 추가 질의로 돌릴지',
];

function stageFacts(m) {
  const phase = k => m.activity.find(p => p.name === k);
  const took = k => { const p = phase(k); return p && isNum(p.t0) && isNum(p.t1) && p.t1 > p.t0 ? duration(p.t1 - p.t0) : null; };
  const lookups = k => (phase(k)?.items || []).filter(i => i.kind === 'tool' && TOOLS[i.tool] && !TOOLS[i.tool].submit).length;
  const verdicts = {};
  [...m.topSignals, ...m.discarded].forEach(s => { const v = s.verdict?.verdict; if (REDTEAM[v]) verdicts[v] = (verdicts[v] || 0) + 1; });
  const g = m.grounding;
  const row = (k, what) => [what, took(k)].filter(Boolean);
  return {
    decompose: row('decompose', m.assumptions.length ? `가정 ${num(m.assumptions.length)}개` : null),
    investigate: row('investigate', lookups('investigate') ? `조회 ${num(lookups('investigate'))}회` : null),
    redteam: row('redteam', Object.keys(REDTEAM).filter(k => verdicts[k]).map(k => `${REDTEAM[k].short} ${verdicts[k]}`).join(' · ') || null),
    brief: row('brief', g && g.checked > 0 ? (g.matched === g.checked ? `숫자 ${num(g.checked)}개 모두 출처 확인` : `숫자 ${num(g.checked)}개 중 ${num(g.matched)}개 출처 확인`) : null),
  };
}

/** 한 단계에서 에이전트가 고른 조회 순서(같은 조회가 이어지면 묶는다) */
function trace(m, phaseName) {
  const out = [];
  for (const it of m.activity.find(p => p.name === phaseName)?.items || []) {
    if (it.kind !== 'tool' || !TOOLS[it.tool] || TOOLS[it.tool].submit) continue;
    const label = TOOLS[it.tool].label, lastItem = out.at(-1);
    if (lastItem && lastItem.label === label) lastItem.n += 1; else out.push({ label, n: 1 });
  }
  return out;
}

/** 단계 그림. compact(소개 화면)이면 그림 한 장과 작동 방식 화면으로 가는 줄만 싣고, 풀어 쓴 설명과 두 목록, 조회 순서는 작동 방식 화면에 둔다. */
function How({ show, compact, ctx }) {
  const m = show.m;
  const facts = m ? stageFacts(m) : null;
  const traces = m && !compact ? [['investigator', trace(m, 'investigate')], ['redteam', trace(m, 'redteam')]].filter(([, t]) => t.length) : [];
  return html`
    <section class=${cx('lp-sec lp-how', compact && 'is-compact')}>
      <div class="lp-wrap">
        ${!compact && html`<p class="lp-eyebrow">작동 방식</p>`}
        <h2 class="lp-h2">다섯 단계마다 코드가 제출물을 검사합니다.</h2>
        ${!compact && html`<p class="lp-sub">각 단계의 제출물은 코드가 검사하고, 통과해야 다음 단계가 열립니다. 어떤 공시를 열어 볼지, 어디를 더 파고들지는 단계 안에서 에이전트 판단에 맡깁니다.</p>`}
        <ol class="lp-flow card">
          ${STAGES.map(st => html`
            <li class="lp-step">
              <div class="lp-step-rail"><span class="lp-step-n">${PHASES[st.key].n}</span></div>
              <h3 class="lp-step-t">${PHASES[st.key].label}</h3>
              <p class="lp-step-who">${st.agents.map(a => html`<span class=${'lp-who tone-' + AGENTS[a].tone}><span class="dot"></span>${agentName(a, { long: true })}</span>`)}</p>
              <p class="lp-step-line">${st.line}</p>
              <p class="lp-step-gate"><span class="lp-step-gate-k"><${Icon} name="shieldCheck" size=${13} />통과 조건</span>${st.gate}</p>
              ${facts && facts[st.key].length > 0 && html`<p class="lp-step-fact"><span class="lp-step-fact-k">이 점검</span><span class="num">${facts[st.key].join(' · ')}</span></p>`}
            </li>`)}
          <li class="lp-step lp-step-human">
            <div class="lp-step-rail"><span class="lp-step-n"><${Icon} name="user" size=${14} /></span></div>
            <h3 class="lp-step-t">담당자 검토</h3>
            <p class="lp-step-who"><span class="lp-who lp-who-human"><span class="dot"></span>사람</span></p>
            <p class="lp-step-line">요약 보고서와 근거를 보고 신호마다 승인하거나 기각하고, 메모를 남깁니다.</p>
            <p class="lp-step-gate"><span class="lp-step-gate-k"><${Icon} name="check" size=${13} />최종 판단</span>권고는 참고 의견이고, 결정은 담당자가 합니다</p>
          </li>
        </ol>
        ${compact ? html`<p class="lp-how-more"><span>어떤 공시를 열어 볼지, 어디를 더 파고들지는 단계 안에서 에이전트가 정합니다.</span>
          <a href=${HOW_PATH} onClick=${inApp(() => ctx.go(HOW_PATH))}>작동 방식 자세히 보기<${Icon} name="arrowRight" size=${13} /></a></p>` : html`
        <div class="lp-split">
          <div class="lp-split-col">
            <h3 class="lp-split-t"><span class="lp-split-icon"><${Icon} name="shieldCheck" /></span>코드로 고정한 것</h3>
            <ul class="lp-list">${CODE_KEEPS.map(t => html`<li>${t}</li>`)}</ul>
          </div>
          <div class="lp-split-col">
            <h3 class="lp-split-t"><span class="lp-split-icon"><${Icon} name="sparkle" /></span>에이전트 판단에 맡긴 것</h3>
            <ul class="lp-list">${AGENT_DECIDES.map(t => html`<li>${t}</li>`)}</ul>
          </div>
          ${traces.length > 0 && html`<div class="lp-trace">
            <p class="lp-trace-cap">이 점검에서 에이전트가 고른 조회 순서<span>${m.manager}</span></p>
            ${traces.map(([agent, steps]) => html`<div class="lp-trace-row">
              <span class=${'lp-who tone-' + AGENTS[agent].tone}><span class="dot"></span>${AGENTS[agent].label}</span>
              <ol class="lp-trace-steps">${steps.map((st, i) => html`<li>${i > 0 && html`<span class="lp-trace-to" aria-hidden="true"><${Icon} name="arrowRight" size=${11} /></span>`}<span class="lp-trace-step">${st.label}${st.n > 1 && html`<b class="num">×${st.n}</b>`}</span></li>`)}</ol>
            </div>`)}
          </div>`}
        </div>`}
      </div>
    </section>`;
}

/* ───────────── 점검 기준과 검증(세 가지 원칙과 그 사례) ───────────── */

const PILLARS = [
  { key: 'thesis', title: '선정 논리를 점검할 가정으로 나눕니다',
    body: '회전율 25%가 점검할 변화인지는 운용사를 선정한 이유에 따라 달라집니다. 장기 보유를 이유로 선정한 운용사라면 선정 논리와 어긋나는 신호입니다. DiliGent는 담당자가 쓴 선정 이유를 점검할 수 있는 가정으로 나누고, 공시의 변화가 그 가정에 닿을 때 신호로 올립니다.' },
  { key: 'redteam', title: '반대 측 에이전트가 판정마다 다른 설명을 찾습니다',
    body: '반대 측 에이전트는 조사 에이전트의 대화를 넘겨받지 않습니다. 판정과 인용된 근거만 받아 공시를 직접 다시 조회하고, 주가 효과인지, 13F의 한계인지, 한 분기만의 일인지 따집니다. 낮추거나 버린 신호도 이유와 함께 남깁니다.' },
  { key: 'numbers', title: '요약 보고서의 숫자를 모두 근거 값과 맞춰 봅니다',
    body: '요약 보고서의 숫자는 공시 원문에서 코드로 계산해 저장한 값만 씁니다. 문장 속 숫자가 근거에 없으면 요약 보고서가 반려됩니다. 공시로 알 수 없는 것은 운용사 면담에서 물을 추가 질의로 넘깁니다.' },
];

function pickAssumptions(m) {
  const pool = m.assumptions.filter(a => ASSUMPTION_STATUS[a.status]);
  const picks = [];
  const take = fn => { const a = pool.find(x => !picks.includes(x) && fn(x)); if (a) picks.push(a); };
  const measured = a => a.measurable && a.check?.value != null;
  take(a => a.status === 'BROKEN' && measured(a));
  take(a => a.status === 'HOLDS' && measured(a));
  take(a => a.status === 'UNVERIFIABLE');
  pool.forEach(a => { if (picks.length < 3 && !picks.includes(a)) picks.push(a); });
  return picks.slice(0, 3);
}

function ExThesis({ m, hypothetical }) {
  const picks = pickAssumptions(m);
  if (!picks.length) return null;
  const measurable = m.assumptions.filter(a => a.measurable).length;
  return html`
    <div class="lp-ex">
      ${m.thesis && html`<figure class="lp-ex-card lp-quote">
        <figcaption><span>담당자가 쓴 선정 논리</span>${hypothetical && html`<span class="lp-quote-tag">${DEMO_THESIS_PILL}</span>`}</figcaption>
        <blockquote>${plain(m.thesis).trim()}</blockquote>
      </figure>`}
      <p class="lp-ex-arrow"><${Icon} name="arrowRight" size=${14} />가정 ${num(m.assumptions.length)}개로 분해
        <span>수치로 점검 ${num(measurable)}개 · 운용사에 확인 ${num(m.assumptions.length - measurable)}개</span></p>
      <ul class="lp-ex-card lp-asm">${picks.map(a => html`
        <li>
          <p class="lp-asm-s">${plain(a.statement)}</p>
          <p class="lp-asm-m">
            ${a.measurable && a.check?.value != null
              ? html`<span class="lp-asm-v"><span>코드 측정</span><b class="num">${metricValue(a.metricDef, a.check.value)}</b></span>`
              : html`<span class="lp-asm-v"><span>공시로 측정 불가</span></span>`}
            <${Chip} def=${ASSUMPTION_STATUS[a.status]} dot />
          </p>
        </li>`)}</ul>
    </div>`;
}

function ExRedteam({ m, rc }) {
  const all = [...m.topSignals, ...m.discarded].filter(s => REDTEAM[s.verdict?.verdict]);
  const s = all.find(x => x.verdict.verdict === 'DOWNGRADE') || all.find(x => x.verdict.verdict === 'DISMISS') || all[0];
  if (!s) return null;
  const v = REDTEAM[s.verdict.verdict];
  const note = s.redteamNote || s.reason || s.verdict.argument;
  const checks = (s.verdict.checks_performed || []).map(c => REDTEAM_CHECKS[c]).filter(Boolean);
  const counts = Object.keys(REDTEAM).map(k => [k, all.filter(x => x.verdict.verdict === k).length]).filter(([, n]) => n);
  const lookups = m.stats.lookupsByAgent?.redteam || 0;
  const mag = s.judgment ? magnitudeWord(s.judgment.magnitude) : '';
  return html`
    <div class="lp-ex">
      <div class="lp-ex-card lp-duel">
        <p class="lp-duel-h"><span>신호</span>${inline(plain(signalTitle(s)), rc)}</p>
        ${s.judgment?.rationale && html`<div class=${'lp-duel-side tone-' + AGENTS.investigator.tone}>
          <p class="lp-duel-who"><span class="dot"></span>${agentName('investigator')}${mag && html`<span class="lp-duel-tag">영향 크기 ${mag}</span>`}</p>
          <p class="lp-duel-text lp-clamp-3">${inline(plain(s.judgment.rationale), rc)}</p>
        </div>`}
        <div class=${'lp-duel-side tone-' + AGENTS.redteam.tone}>
          <p class="lp-duel-who"><span class="dot"></span>${agentName('redteam')}<${Chip} def=${v} /></p>
          <p class="lp-duel-text">${inline(plain(note), rc)}</p>
          ${checks.length > 0 && html`<p class="lp-duel-checks"><span>따져 본 것</span>${checks.slice(0, 3).map(c => html`<span class="lp-check">${c}</span>`)}
            ${checks.length > 3 && html`<span class="lp-check lp-check-more">외 ${checks.length - 3}개</span>`}</p>`}
        </div>
      </div>
      <p class="lp-ex-foot">이 점검의 신호 ${num(all.length)}건: ${counts.map(([k, n]) => `${REDTEAM[k].short} ${n}`).join(' · ')}${lookups > 0 ? ` · 반대 측이 직접 한 조회 ${num(lookups)}회` : ''}</p>
    </div>`;
}

function ExNumbers({ m, rc }) {
  const g = m.grounding;
  const hasNumber = t => /\d/.test(String(t || '').replace(/\d{4}-\d{2}-\d{2}|[EAS]\d+/g, ''));
  const byStatus = k => m.assumptions.find(a => a.status === k && hasNumber(a.final?.summary));
  const a = byStatus('BROKEN') || byStatus('WEAKENED') || m.assumptions.find(x => hasNumber(x.final?.summary));
  const sentence = a?.final?.summary || m.topSignals.find(s => hasNumber(s.why))?.why || null;
  const unverifiable = new Set(m.assumptions.filter(x => x.status === 'UNVERIFIABLE').map(x => x.id));
  const q = m.ddq.find(x => unverifiable.has(x.assumption_id)) || m.ddq[0];
  if (!sentence && !q) return null;
  return html`
    <div class="lp-ex">
      ${sentence && html`<div class="lp-ex-card lp-ground">
        <p class="lp-ground-k">요약 보고서에 실린 문장${a && html`<span class="ref ref-asm">${a.label}</span>`}</p>
        <p class="lp-ground-text">${withNumbers(sentence, rc)}</p>
        <p class="lp-ground-foot">
          ${g && g.checked > 0 && html`<span class=${cx('lp-ground-seal', g.pass ? 'tone-good' : 'tone-warn')}><${Icon} name=${g.pass ? 'shieldCheck' : 'alert'} size=${14} />${g.matched === g.checked
            ? `요약 보고서 숫자 ${num(g.checked)}개 모두 출처 확인` : `요약 보고서 숫자 ${num(g.checked)}개 중 ${num(g.matched)}개 출처 확인`}</span>`}
          <span>밑줄 친 숫자는 제출할 때 코드가 근거 데이터와 대조합니다</span>
        </p>
      </div>`}
      ${q && html`<div class="lp-ex-card lp-q">
        <p class="lp-ground-k">공시로 알 수 없어 추가 질의로 바꾼 것${m.ddq.length > 1 && html`<span class="lp-q-n">${num(m.ddq.length)}문항 중 하나</span>`}</p>
        <p class="lp-q-text">${inline(plain(q.question), rc)}</p>
        ${q.reason && html`<p class="lp-q-why">${inline(plain(q.reason), rc)}</p>`}
      </div>`}
    </div>`;
}

function Different({ show, ctx }) {
  const { state, id, m } = show;
  const rc = m ? { assumptionById: m.assumptionById, onEvidence: () => ctx.openRun(id, 'evidence') } : null;
  const example = key => {
    if (state === 'loading') return html`<div class="lp-ex" aria-hidden="true"><div class="lp-ex-card lp-ex-loading"><${Skeleton} w="40%" h=${12} /><${Skeleton} h=${14} /><${Skeleton} w="86%" h=${14} /><${Skeleton} w="62%" h=${14} /></div></div>`;
    if (!m) return null;
    return key === 'thesis' ? html`<${ExThesis} m=${m} hypothetical=${show.hypothetical} />` : key === 'redteam' ? html`<${ExRedteam} m=${m} rc=${rc} />` : html`<${ExNumbers} m=${m} rc=${rc} />`;
  };
  return html`
    <section class="lp-sec lp-diff">
      <div class="lp-wrap">
        <p class="lp-eyebrow">점검 기준과 검증</p>
        <h2 class="lp-h2">점검 기준은 담당자가 운용사를 고른 이유입니다.</h2>
        ${m && html`<p class="lp-sub">아래 사례는 모두 ${m.manager} 점검 한 건에서 가져왔습니다. 근거 번호를 누르면 그 점검의 근거 자료가 열립니다.</p>`}
        <div class=${cx('lp-pillars', state === 'none' && 'is-plain')}>
          ${PILLARS.map((p, i) => html`
            <article class="lp-pillar">
              <div class="lp-pillar-copy">
                <p class="lp-pillar-n num">0${i + 1}</p>
                <h3 class="lp-pillar-t">${p.title}</h3>
                <p class="lp-pillar-b">${p.body}</p>
              </div>
              ${example(p.key)}
            </article>`)}
        </div>
      </div>
    </section>`;
}

/* ───────────── 데이터와 한계 ───────────── */

function DataLimits({ show }) {
  const m = show.m;
  const reviewed = m ? [...m.topSignals, ...m.discarded].filter(s => s.verdict) : [];
  const limitChecked = reviewed.filter(s => (s.verdict.checks_performed || []).includes('④')).length;
  const limits = [
    { t: '운용사 전체를 합친 자료입니다', d: '13F는 운용사가 굴리는 모든 계좌를 합친 수치입니다.',
      how: `13F 수치만으로는 위탁 계좌가 가이드라인을 지켰는지 알 수 없습니다. 운용사 전체 기준의 신호로 보고, 반대 측이 '${REDTEAM_CHECKS['④']}'를 따집니다. 계좌 기준은 수탁 자료로 확인해야 합니다.`,
      fact: limitChecked > 0 ? `신호 ${num(reviewed.length)}건 중 ${num(limitChecked)}건에서 반대 측이 이 점을 점검` : null },
    { t: '13(f) 증권의 롱 포지션만 보입니다', d: '공매도, 현금, 비상장 자산, 장외파생은 나오지 않습니다. 순매도가 보여도 그 이유는 공시만으로 알 수 없습니다.',
      how: `공시로 확인할 수 없는 가정은 '${ASSUMPTION_STATUS.UNVERIFIABLE.label}'로 둡니다. 순매도의 이유처럼 공시가 답하지 못하는 것은 운용사 면담에서 물을 추가 질의로 넘깁니다.`,
      fact: m && m.counts.UNVERIFIABLE > 0 ? `확인 불가 ${num(m.counts.UNVERIFIABLE)}개 · 추가 질의 ${num(m.ddq.length)}문항` : null },
    { t: '분기 말에서 최대 45일 뒤에 공개됩니다', d: '가장 최근 공시도 지난 분기 말의 모습입니다.',
      how: '기준 시점을 정하면 그 날짜까지 SEC에 접수된 공시만 씁니다. 과거 시점을 재현해도 그 뒤의 공시가 섞이지 않습니다.',
      fact: m?.focus?.period_new ? `${quarter(m.focus.period_new)} 공시까지 사용` : null },
    { t: '등록 정보는 조회한 날 기준입니다', d: 'IAPD는 과거 어느 날의 등록 상태를 따로 제공하지 않습니다.',
      how: '등록·징계 근거 자료에 조회일 현재 정보임을 표시합니다. 과거 기준 시점으로 점검할 때는 그 시점의 SEC 월간 투자자문사 자료로 바꿉니다(징계 공시는 Form ADV Item 11 답변).', fact: null },
  ];
  return html`
    <section class="lp-sec lp-data">
      <div class="lp-wrap">
        <p class="lp-eyebrow">데이터와 한계</p>
        <h2 class="lp-h2">공개 공시로 운용사 전체의 변화를 봅니다.</h2>
        <p class="lp-sub">모든 계좌를 합친 순매도, 달라지는 운용 방식, 등록 정보의 변경은 위탁 계좌 자료만으로는 보이지 않습니다. DiliGent는 그 부분을 공개 공시로 보고, 공시로 알 수 없는 것은 그렇다고 적습니다.</p>
      </div>
      <div class="lp-wrap lp-data-grid">
        <div class="lp-data-copy">
          <h3 class="lp-data-t">사용하는 공시</h3>
          <ul class="lp-sources">
            <li><span class="lp-source-icon"><${Icon} name="doc" /></span><div><b>Form 13F 보유내역</b><span>SEC EDGAR · 분기별 보유 종목과 금액, 제출 이력</span></div></li>
            <li><span class="lp-source-icon"><${Icon} name="building" /></span><div><b>투자자문사 등록 정보</b><span>SEC IAPD · 등록 상태, 징계·분쟁 공시 여부</span></div></li>
            <li><span class="lp-source-icon"><${Icon} name="layers" /></span><div><b>펀드·ETF의 N-PORT 공시</b><span>SEC EDGAR · 분기말 보유 종목, 월간 수익률, 자금 유출입</span></div></li>
            <li><span class="lp-source-icon"><${Icon} name="doc" /></span><div><b>투자설명서(497K)·Form N-CEN</b><span>SEC EDGAR · 펀드가 밝힌 투자 목표·전략, 투자자문사</span></div></li>
          </ul>
          <p class="lp-data-note">SEC의 공정 접근 정책에 맞춰 요청자를 밝히고 초당 10회 미만으로 요청합니다.</p>
        </div>
        <div class="lp-limits card">
          <div class="lp-limits-hd"><span>공시의 한계</span><span>DiliGent가 다루는 방법</span></div>
          ${limits.map(l => html`
            <div class="lp-limit">
              <div class="lp-limit-what"><b>${l.t}</b><p>${l.d}</p></div>
              <div class="lp-limit-how"><p>${l.how}</p>${l.fact && html`<p class="lp-limit-fact"><span>이 점검</span>${l.fact}</p>`}</div>
            </div>`)}
        </div>
      </div>
    </section>`;
}

/* ───────────── 소개 화면의 세 장(점검 기준, 반대 측 검증, 숫자 대조) ───────────── */

/** 소개 화면에 싣는 세 장. 풀어 쓴 설명과 사례는 '작동 방식' 화면(HowPage)에 있다.
 *  [{ key, title, body, fact, href }] — fact 는 시연용 실행에서 센 값(없으면 null), href 는 그 실행의 해당 화면 */
export function basisCards(m, id) {
  const to = (tab, target) => (m && id ? runPath(id, tab, target) : null);
  const reviewed = m ? [...m.topSignals, ...m.discarded].filter(s => REDTEAM[s.verdict?.verdict]) : [];
  const changed = reviewed.filter(s => s.verdict.verdict !== 'UPHOLD').length;
  const g = m?.grounding;
  const counts = m ? ASSUMPTION_STATUS_ORDER.filter(k => m.counts[k] > 0 && k !== 'HOLDS').map(k => `${ASSUMPTION_STATUS[k].label} ${num(m.counts[k])}`) : [];
  const act = m ? activityTargets(m) : { redteam: null };
  return [
    { key: 'thesis', icon: 'flag', title: '선정 이유가 점검 기준입니다',
      body: '장기 보유를 이유로 고른 운용사라면 회전율 상승이 신호가 됩니다. 선정 논리를 수치 가정으로 나눠 공시와 맞춰 봅니다.',
      fact: m && m.assumptions.length ? [`가정 ${num(m.assumptions.length)}개`, ...counts].join(' · ') : null, go: '가정 점검 보기', href: to('assumptions') },
    { key: 'redteam', icon: 'swords', title: '판정마다 반대 측이 반박합니다',
      body: '조사 대화를 넘겨받지 않은 별도 에이전트가 공시를 다시 조회해 다른 설명을 찾고, 판정을 낮추거나 버립니다.',
      fact: reviewed.length ? `신호 ${num(reviewed.length)}건 검증 · ${changed > 0 ? `${num(changed)}건 낮추거나 버림` : '모두 유지'}` : null,
      go: '반대 측 검증 보기', href: to('activity', act.redteam ? { at: act.redteam } : undefined) },
    { key: 'numbers', icon: 'shieldCheck', title: '숫자는 모두 근거 값과 대조합니다',
      body: '요약 보고서의 숫자는 공시에서 코드로 계산한 값만 씁니다. 문장 속 숫자가 근거에 없으면 요약 보고서가 반려됩니다.',
      fact: g && g.checked > 0 ? (g.matched === g.checked ? `숫자 ${num(g.checked)}개 모두 출처 확인` : `숫자 ${num(g.checked)}개 중 ${num(g.matched)}개 출처 확인`) : null,
      go: '숫자 대조 내역 보기', href: g ? to('brief', { numbers: '1' }) : to('brief') },
  ];
}

function Basis({ show, ctx }) {
  const { id, m } = show;
  const cards = basisCards(m, id);
  return html`
    <section class="lp-sec lp-basis">
      <div class="lp-wrap">
        <h2 class="lp-h2">점검 기준은 담당자가 운용사를 고른 이유입니다.</h2>
        <ul class="lp-cards">${cards.map(c => html`
          <li class="lp-card card" key=${c.key}>
            <span class="lp-card-icon"><${Icon} name=${c.icon} /></span>
            <h3 class="lp-card-t">${c.title}</h3>
            <p class="lp-card-b">${c.body}</p>
            ${c.fact && html`<p class="lp-card-fact"><span>이 점검</span><b class="num">${c.fact}</b></p>`}
            ${c.href && html`<a class="lp-card-go" href=${c.href} onClick=${inApp(() => ctx.go(c.href))}>${c.go}<${Icon} name="arrowRight" size=${13} /></a>`}
          </li>`)}</ul>
      </div>
    </section>`;
}

/* ───────────── 다른 점검 대상과 맺음 ───────────── */

function Scope({ ctx }) {
  const account = ctx.accountExample || null;     // 계좌 파일 점검 예시(서버가 알려 준 실행). 없으면 그 칸을 그리지 않는다
  return html`
    <section class="lp-scope">
      <div class="lp-wrap">
        <h2 class="lp-h2">${account ? '펀드·ETF와 위탁 계좌도 점검합니다.' : '펀드·ETF도 점검합니다.'}</h2>
        <ul class="lp-scope-list">
          <li><b>펀드·ETF</b><span>투자설명서에 적힌 약속을 N-PORT 보유내역과 대조합니다.</span>
            ${!READONLY && html`<a href="#/new/fund" onClick=${inApp(() => ctx.go('#/new/fund'))}>펀드 점검 시작<${Icon} name="arrowRight" size=${12} /></a>`}</li>
          ${account && html`<li><b>위탁 계좌</b><span>보유내역 파일을 올리면 그 계좌의 수치로 가이드라인을 점검합니다.</span>
            <a href=${savedHref(account.run_id)} onClick=${inApp(() => ctx.openRun(account.run_id))}>${account.sample ? '시연용 예시 파일 결과 보기' : '계좌 파일 점검 결과 보기'}<${Icon} name="arrowRight" size=${12} /></a></li>`}
        </ul>
      </div>
    </section>`;
}

/** 맺음 칸: 새 점검을 시작하는 단추와 시연 결과로 가는 단추. 읽기 전용 사본에서는 시연 결과 단추만 둔다. */
function Closing({ show, ctx }) {
  const { id } = show;
  return html`
    <section class="lp-end">
      <div class="lp-wrap">
        <div class="lp-end-in card">
          <div>
            <h2 class="lp-end-t">${READONLY ? '저장된 점검 기록을 열어 볼 수 있습니다.' : '선정 논리 한 편이면 시작할 수 있습니다.'}</h2>
            <p class="lp-end-s">${READONLY
              ? '이 데모에서는 새 점검을 시작할 수 없습니다. 실제로 실행한 점검의 요약 보고서와 근거, 조사 과정을 그대로 볼 수 있습니다.'
              : '운용사명과 고른 이유를 적으면, 보통 3~5분 뒤 근거가 붙은 요약 보고서와 운용사 면담에서 물을 추가 질의가 나옵니다.'}</p>
          </div>
          <div class="lp-end-cta">
            ${!READONLY && html`<a class="btn btn-primary btn-lg" href="#/new" onClick=${inApp(() => ctx.go('#/new'))}>새 점검 시작<${Icon} name="arrowRight" /></a>`}
            ${id && (READONLY
              ? html`<a class="btn btn-primary btn-lg" href=${savedHref(id)} onClick=${inApp(() => ctx.openRun(id))}>시연 결과 보기<${Icon} name="arrowRight" /></a>`
              : html`<a class="btn btn-lg" href=${savedHref(id)} onClick=${inApp(() => ctx.openRun(id))}>시연 결과 보기</a>`)}
          </div>
        </div>
        <${Disclaimer} />
      </div>
    </section>`;
}

const Disclaimer = () => html`<p class="lp-disclaimer"><${Icon} name="info" size=${15} /><span>DiliGent는 투자 의견을 내지 않습니다. 시연에 쓴 선정 논리는 설명을 위해 가상으로 쓴 것이며, 해당 운용사에 대한 실제 평가가 아닙니다. 최종 판단은 담당자가 합니다.</span></p>`;

export function Home({ ctx }) {
  const show = useShowcase(ctx.runs);
  return html`
    <div class="lp">
      <${Hero} show=${show} ctx=${ctx} />
      <${Proof} show=${show} ctx=${ctx} />
      <${Basis} show=${show} ctx=${ctx} />
      <${How} show=${show} ctx=${ctx} compact />
      <${Scope} ctx=${ctx} />
      <${Closing} show=${show} ctx=${ctx} />
    </div>`;
}

/** 작동 방식 화면(#/how): 단계별 검사, 세 가지 원칙과 그 사례, 데이터와 한계. 소개 화면에서 옮겨 온 설명이다. */
export function HowPage({ ctx }) {
  const show = useShowcase(ctx.runs);
  return html`
    <div class="lp lp-howpage">
      <${How} show=${show} />
      <${Different} show=${show} ctx=${ctx} />
      <${DataLimits} show=${show} />
      <section class="lp-end"><div class="lp-wrap"><${Disclaimer} /></div></section>
    </div>`;
}
