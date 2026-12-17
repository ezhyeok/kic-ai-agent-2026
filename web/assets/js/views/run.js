// 실행 화면: 머리(운용사, 권고, 요약, 핵심 수치)와 탭. 탭 내용은 각 화면 모듈이 그린다.
import { html, cx, useState, useEffect } from '../lib.js';
import { Icon, Chip, Stat, Empty, Notice, Skeleton } from '../ui.js';
import { Rich, inline, plain } from '../rich.js';
import { SegmentBar } from '../charts.js';
import { RECOMMENDATION, ASSUMPTION_STATUS, ASSUMPTION_STATUS_ORDER, RUN_STATUS, PHASES, REMAINING_SIGNALS, directionSplit, ACCOUNT_SOURCE, phaseText } from '../labels.js';
import { periodLabel, dateTime, duration, num, issuerFull } from '../format.js';
import { failureText } from '../wording.js';
import { READONLY, canOpenRun } from '../mode.js';
import { Brief, SignalSplit } from './brief.js';
import { Assumptions } from './assumptions.js';
import { Activity } from './activity.js';
import { EvidenceList } from './evidence.js';
import { Questions } from './questions.js';
import { DownloadMenu } from './download.js';
import { GroundingStat } from './grounding.js';   // '브리프 숫자, 근거와 일치' 타일 + 숫자별 대조 서랍
import { nameKey } from './shell.js';

const TAB_DEFS = [
  { key: 'brief', label: '브리프', icon: 'flag', count: m => m.topSignals.length || null },
  { key: 'assumptions', label: '가정 점검', icon: 'scale', count: m => m.assumptions.length || null },
  { key: 'activity', label: '조사 과정', icon: 'activity', count: m => m.stats.toolCalls || null },
  { key: 'evidence', label: '근거 자료', icon: 'layers', count: m => m.evidenceList.length || null },
  { key: 'questions', label: '추가 질의', icon: 'help', count: m => m.ddq.length || null },
];

/** 실행 중일 때 흐르는 경과 시간 */
function Elapsed({ since }) {
  const [, tick] = useState(0);
  useEffect(() => { const t = setInterval(() => tick(x => x + 1), 1000); return () => clearInterval(t); }, []);
  const start = since ? new Date(since).getTime() : NaN;
  return Number.isNaN(start) ? null : html`<span class="num">${duration(Math.max(0, (Date.now() - start) / 1000))} 경과</span>`;
}

/** 다시 보기의 위치: 원래 기록의 몇 분 몇 초 지점인지(배속을 곱한 값)와 원래 걸린 시간 */
function ReplayClock({ info }) {
  const [, tick] = useState(0);
  useEffect(() => { const t = setInterval(() => tick(x => x + 1), 500); return () => clearInterval(t); }, []);
  const at = info.startedAt ? ((Date.now() - info.startedAt) / 1000) * info.speed : 0;
  const pos = info.total ? Math.min(at, info.total) : at;
  return html`<span class="num">${duration(pos)}${info.total ? ` / ${duration(info.total)}` : ''}</span>`;
}

function PhaseSteps({ m }) {
  const reached = new Set(m.activity.map(p => p.name));
  const current = m.activity.at(-1)?.name;
  // 추가 조사(optional)는 반대 측이 요청한 실행에만 단계로 보인다
  return html`<ol class="phase-steps">${Object.entries(PHASES).filter(([k, p]) => !p.optional || reached.has(k)).map(([k, p]) => html`
    <li class=${cx('phase-step', reached.has(k) && 'is-reached', m.running && current === k && 'is-current')}>
      <span class="phase-step-n">${reached.has(k) && !(m.running && current === k) ? html`<${Icon} name="check" size=${13} />` : p.n ?? html`<${Icon} name=${p.icon || 'refresh'} size=${13} />`}</span>
      <span class="phase-step-text"><b>${p.label}</b><span>${phaseText(k, p.desc, m.mode)}</span></span>
    </li>`)}</ol>`;
}

/** 한 줄 결론이 없는 예전 실행: 요약의 첫 문장을 결론 자리에 올린다(한글이나 닫는 괄호 뒤의 마침표에서만 끊는다). */
function splitLead(summary) {
  const text = String(summary || '').trim();
  const m = /^(.{12,96}?[가-힣)\]'"’”][.!?])\s+(?=\S)/s.exec(text);
  return m && !/\n/.test(m[1]) ? { lead: m[1], rest: text.slice(m[0].length) } : { lead: '', rest: text };
}

// 권고 기준표(diligent/guardrails.py)와 같은 말. 서버가 rule_recommendation 을 붙인 실행에만 보인다(예전 실행은 없다).
const RULE_HELP_13F = '권고 기준표: 중요도 4 이상인 가정이 훼손이면 심층 점검 상정, 그 밖에 약화나 훼손이 있으면 관찰대상 편입 검토, '
  + '둘 다 없으면 유지. 기준 경계 값과 운용사 전체 값으로만 본 전략 약속의 훼손은 심층 점검의 근거로 세지 않습니다. '
  + '에이전트는 한 단계까지 다르게 권고할 수 있고, 그때는 이유를 남깁니다.';

/** 규칙 기준 권고: 같으면 한 줄 표시, 다르면 규칙 기준 권고와 에이전트가 남긴 이유 */
function RuleCheck({ m }) {
  const ov = m.brief?.overall || {};
  const rule = RECOMMENDATION[ov.rule_recommendation];
  if (!rule) return null;
  const same = ov.rule_recommendation === m.recommendation;
  // 계좌 파일 점검의 수치는 이 계좌 한 개의 값이다(운용사 전체 값으로만 본 약속이라는 예외가 없다)
  const RULE_HELP = m.mode === 'account' ? RULE_HELP_13F.replace('기준 경계 값과 운용사 전체 값으로만 본 전략 약속의 훼손은', '기준 경계 값의 훼손은') : RULE_HELP_13F;
  return same
    ? html`<p class="verdict-rule" title=${RULE_HELP}><${Icon} name="shieldCheck" size=${13} />권고 기준표와 같은 권고입니다</p>`
    : html`<p class="verdict-rule is-diff" title=${RULE_HELP}><${Icon} name="info" size=${13} />
        <span><b>권고 기준표로는 ${rule.label}</b>${ov.rule_deviation_reason ? html` · 다르게 권고한 이유: ${plain(ov.rule_deviation_reason)}` : ''}</span></p>`;
}

function Verdict({ m, ctx }) {
  const rec = RECOMMENDATION[m.recommendation];
  if (!rec) return null;
  const g = m.grounding;
  const segs = ASSUMPTION_STATUS_ORDER.map(k => ({ label: ASSUMPTION_STATUS[k].label, value: m.counts[k], tone: ASSUMPTION_STATUS[k].tone }));
  const richCtx = { onEvidence: ctx.openEvidence, assumptionById: m.assumptionById };
  const { lead, rest } = m.headline ? { lead: '', rest: m.summary } : splitLead(m.summary);
  return html`
    <section class=${'verdict card tone-' + rec.tone} aria-label="권고와 요약">
      <div class="verdict-main">
        <div class="verdict-badge"><span class="verdict-badge-label">권고</span><span class="verdict-badge-value">${rec.label}</span></div>
        <div class="verdict-text">
          ${m.headline ? html`<p class="verdict-headline">${inline(plain(m.headline), richCtx)}</p>`
            : lead ? html`<p class="verdict-headline is-lead">${inline(plain(lead), richCtx)}</p>` : null}
          ${rest ? html`<${Rich} text=${rest} ctx=${richCtx} class="verdict-summary" />`
            : !m.headline && !lead && html`<p class="verdict-summary">${rec.blurb}</p>`}
          <${RuleCheck} m=${m} />
        </div>
      </div>
      <div class="verdict-kpis">
        <div class="verdict-kpi verdict-kpi-wide">
          <div class="stat-label">가정 ${m.assumptions.length}개의 상태</div>
          <${SegmentBar} segments=${segs} />
        </div>
        <${Stat} value=${m.topSignals.length} label=${REMAINING_SIGNALS} sub=${directionSplit(m.topSignals).length ? html`<${SignalSplit} signals=${m.topSignals} />` : null} class="verdict-kpi verdict-kpi-sig" />
        <${GroundingStat} m=${m} ctx=${ctx} />
        <${Stat} value=${m.ddq.length} label=${m.mode === 'fund' ? '투자자문사에 물을 추가 질의' : '운용사에 물을 추가 질의'} class="verdict-kpi" />
      </div>
    </section>`;
}

/** 법인명: 실행이 점검한 13F 제출 법인의 정식 이름(result.focus.name)이 입력한 이름과 다를 때만. 펀드 점검·예전 실행은 null. */
export function legalName(m) {
  const raw = typeof m?.focus?.name === 'string' ? m.focus.name.trim() : '';
  if (!raw || m?.mode === 'fund') return null;
  const legal = issuerFull(raw) || raw;                     // EDGAR 의 대문자 표기("BRIDGEWATER ASSOCIATES, LP")를 읽기 좋게
  return nameKey(legal) === nameKey(m.manager) ? null : legal;
}

/** 계좌 파일 점검에서 담당자가 함께 고른 등록 운용사의 이름(고르지 않았으면 null). 입력의 manager 가 계좌 이름과 같으면 고르지 않은 것이다. */
export function accountManager(m) {
  const name = typeof m?.manager === 'string' ? m.manager.trim() : '';
  return m?.mode === 'account' && m.managerHint?.crd && name && name !== m.account?.label ? name : null;
}

/** 계좌 파일 점검의 출처 안내: 수치가 어디서 왔는지와 무엇을 확인하지 않았는지. 모든 탭 위에 보인다. */
function AccountNotice({ m }) {
  const a = m.account || {};
  const span = a.firstPeriod && a.lastPeriod ? `${a.firstPeriod}부터 ${a.lastPeriod}까지 기준일 ${a.periods.length}개` : '';
  return html`<${Notice} tone=${a.sample ? 'warn' : 'info'} icon="doc">
    <b>${ACCOUNT_SOURCE}로 점검한 결과입니다.</b> 보유 종목 수, 비중, 회전율, 옵션은 올린 파일${a.fileName ? `(${a.fileName}${span ? `, ${span}` : ''})` : ''}의
    이 계좌 한 개 수치입니다. 13F(운용사 전체) 수치와 다르고, 13F 공시는 읽지 않았습니다. 파일이 수탁은행 원장과 같은지는 이 점검이 확인하지 않았습니다.
    ${a.sample ? ' 이 파일은 시연용 예시 파일이며 실제 계좌가 아닙니다.' : ''}
    ${accountManager(m) ? ` 운용사 단위 자료(Form ADV·IAPD)는 ${accountManager(m)}의 SEC 공개 자료에서 읽었습니다.` : ' 등록 운용사를 고르지 않아 운용사 단위 자료(Form ADV·IAPD)는 보지 않았습니다.'}
  </${Notice}>`;
}

function RunHeader({ m, ctx }) {
  const st = RUN_STATUS[m.status] || RUN_STATUS.incomplete;
  const s = m.stats;
  const replay = m.running && ctx.replayOf ? ctx.replayOf(m.id) : null;   // 저장된 기록을 배속으로 다시 보는 중
  const legal = legalName(m);
  return html`
    <header class="run-head">
      <div class="run-head-eyebrow">
        <span class="eyebrow">${m.mode === 'fund' ? '펀드·ETF 정기 점검' : m.mode === 'account' ? '위탁 계좌 정기 점검' : '위탁운용사 정기 점검'}</span>
        ${m.mode === 'account' ? html`<${Chip} tone="accent" title="보유내역 수치는 담당자가 올린 계좌 보유내역 파일에서 읽었습니다. 13F(운용사 전체) 수치가 아닙니다."><${Icon} name="doc" size=${12} /> ${ACCOUNT_SOURCE}</${Chip}>
          ${m.account?.sample && html`<${Chip} tone="warn" title="저장소에 든 시연용 예시 파일입니다. 실제 계좌가 아닙니다.">시연용 예시 파일</${Chip}>`}`
          : m.synthetic ? html`<${Chip} tone="warn">가상 데이터</${Chip}>` : html`<${Chip} tone="neutral"><${Icon} name="database" size=${12} /> ${m.sourceName || (m.mode === 'fund' ? 'SEC EDGAR N-PORT·N-CEN' : 'SEC EDGAR / IAPD')} 공개 공시</${Chip}>`}
        ${m.blind && html`<${Chip} tone="info" title="평가용 실행: 에이전트는 운용사명·법인 번호·인물 이름을 별칭으로만 봤습니다">운용사명 가림</${Chip}>`}
        ${replay ? html`<${Chip} tone="accent" dot class="chip-live chip-replay" title="저장된 점검 기록을 배속으로 다시 보여 줍니다. 모델을 다시 부르지 않습니다.">다시 보기 · ${num(replay.speed)}배속</${Chip}>`
          : m.running ? html`<${Chip} tone="info" dot class="chip-live">실행 중</${Chip}>` : m.status !== 'completed' ? html`<${Chip} def=${st} />` : null}
        <${DownloadMenu} m=${m} ctx=${ctx} />
      </div>
      ${m.mode === 'account'
        ? html`<h1 class="run-title">${m.account?.label || m.manager || '이름 없는 계좌'}</h1>
          <p class="run-alias"><span class="run-alias-k">올린 파일</span><span class="run-alias-typed">${m.account?.fileName || '이름 없는 파일'}</span>
            ${accountManager(m) ? html`<span class="run-alias-k">운용사</span><span>${accountManager(m)}</span>${m.managerHint?.crd && html`<span class="run-alias-id num">IAPD CRD ${m.managerHint.crd}</span>`}`
              : html`<span class="run-alias-id">등록 운용사를 고르지 않은 점검</span>`}</p>`
        : legal
        ? html`<h1 class="run-title">${legal}</h1>
          <p class="run-alias"><span class="run-alias-k">입력한 이름</span><span class="run-alias-typed">${m.manager}</span><${Icon} name="arrowRight" size=${13} /><span>${legal}</span>
            ${m.focus?.cik && html`<span class="run-alias-id num">SEC CIK ${m.focus.cik}</span>`}</p>`
        : html`<h1 class="run-title">${m.manager || '이름 없는 점검'}</h1>`}
      <dl class="run-meta">
        ${m.focus?.period_new && html`<div><dt>${m.mode === 'fund' ? '비교 공시' : '비교 분기'}</dt><dd>${periodLabel(m.focus.period_old)} → ${periodLabel(m.focus.period_new)}</dd></div>`}
        ${m.mode === 'fund' && m.fund?.series_id && html`<div><dt>시리즈 ID</dt><dd class="num">${m.fund.series_id}</dd></div>`}
        ${m.mode === 'account' && m.account?.rows != null && html`<div><dt>올린 파일</dt><dd>기준일 <span class="num">${m.account.periods.length}</span>개 · <span class="num">${num(m.account.rows)}</span>행</dd></div>`}
        <div><dt>기준 시점</dt><dd>${m.mode === 'account' ? (m.asOf ? m.asOf + '까지의 기준일' : '파일의 최근 기준일') : m.asOf ? m.asOf + '까지 접수된 공시' : '최신 공시'}</dd></div>
        ${(replay?.createdAt || m.createdAt) && html`<div><dt>실행</dt><dd class="num">${dateTime(replay?.createdAt || m.createdAt)}</dd></div>`}
        ${replay ? html`<div><dt>다시 보기</dt><dd><${ReplayClock} info=${replay} /></dd></div>`
          : m.running ? html`<div><dt>진행</dt><dd><${Elapsed} since=${m.createdAt} /></dd></div>`
          : s.durationSec != null && html`<div><dt>걸린 시간</dt><dd class="num">${duration(s.durationSec)}</dd></div>`}
        ${!m.running && s.lookups > 0 && html`<div><dt>에이전트 조회</dt><dd class="num">${s.lookups}회</dd></div>`}
        ${m.assumptionsSource?.kind === 'confirmed' && html`<div><dt>가정</dt><dd>${m.assumptionsSource.fromRun && canOpenRun(m.assumptionsSource.fromRun, ctx.runs)
          ? html`<a href=${'#/runs/' + m.assumptionsSource.fromRun} title="가정을 확정한 점검 열기">확정된 가정으로 점검<${Icon} name="arrowUpRight" size=${12} /></a>`
          : '확정된 가정으로 점검'}</dd></div>`}
      </dl>
    </header>`;
}

/** 기준 공시: ["13F 2026년 2분기", "Form ADV 2026-06-04 제출"] (조각마다 줄을 바꾸지 않는다) */
function basisParts(b) {
  if (!b?.form) return [];
  const filings = b.form === '13F' ? `13F ${periodLabel(b.latest_period)}` : `${b.form} ${periodLabel(b.latest_period)} 기준`;
  return b.adv_filing_date ? [filings, `Form ADV ${b.adv_filing_date} 제출`] : [filings];
}

/** 같은 입력·같은 공시로 이미 끝난 점검을 서버가 돌려줬을 때(모델을 다시 부르지 않았다). 로컬 주소에서만 '다시 점검'. */
function ReusedNotice({ info, m, ctx }) {
  const [busy, setBusy] = useState(false);
  const basis = basisParts(info.basis);
  const rerun = async () => {
    setBusy(true);
    try { await ctx.rerun(info.payload); } catch (e) {
      ctx.notify(typeof e?.status === 'number' && e.message ? e.message : '다시 점검을 시작하지 못했습니다. 잠시 뒤 다시 시도해 주십시오.', 'bad');
      setBusy(false);
    }
  };
  return html`<${Notice} tone="info" icon="history">
    <div class="reuse-note">
      <p class="reuse-note-text"><b>같은 입력·같은 공시로 이미 끝난 점검입니다.</b> 모델을 다시 부르지 않고${m.createdAt ? ` ${dateTime(m.createdAt)}에` : ''} 끝난 결과를 열었습니다.${basis.length > 0 && html`<span class="reuse-note-basis"> 기준 공시: ${basis.map((t, i) => html`${i > 0 && ' · '}<span class="nowrap">${t}</span>`)}</span>`}</p>
      ${ctx.local && info.payload && html`<button type="button" class="btn btn-sm reuse-note-btn" onClick=${rerun} disabled=${busy}
        aria-busy=${busy ? 'true' : undefined} title="같은 입력으로 새로 점검합니다(모델을 다시 부릅니다)"><${Icon} name="refresh" size=${14} />${busy ? '시작하는 중' : '다시 점검'}</button>`}
    </div>
  </${Notice}>`;
}

/** 운용사명을 가린 평가용 실행: 무엇을 가렸는지, 누출 점검 결과, 별칭과 실제 이름(펼쳐 보기). */
function BlindNotice({ b }) {
  const scan = b.leakPass == null ? '누출 점검 기록은 없습니다.'
    : b.leakPass ? '누출 점검에서 에이전트가 본 글에 실제 이름·번호가 없었습니다.'
    : `누출 점검에서 에이전트가 본 글에 실제 이름·번호 ${num(b.leaks)}건이 남아 있었습니다.`;
  const guess = b.mentions > 0 ? ` 에이전트가 쓴 글에 실제 이름이 ${num(b.mentions)}번 나옵니다.` : '';
  return html`<${Notice} tone="info" icon="info">
    <b>운용사명을 가린 평가용 점검입니다.</b> 에이전트에게는 운용사를 「운용사 A」, 법인 번호를 「CIK-A」, 인물을 「운용역 가」처럼 별칭으로만
    보여 줬고, 브리프도 별칭으로 썼습니다. 보유 종목과 숫자는 가리지 않았습니다. ${scan}${guess}
    ${b.aliases.length > 0 && html`<details class="notice-more"><summary><${Icon} name="chevronRight" />별칭과 실제 이름</summary>
      <dl class="kv blind-aliases">${b.aliases.map(a => html`<dt key=${'t' + a.alias}>${a.alias}</dt><dd key=${'d' + a.alias}>${a.real}</dd>`)}</dl></details>`}
  </${Notice}>`;
}

/** 실행이 중단됐을 때: 사람이 읽는 한 문장. 프로그램이 남긴 원문은 '자세히' 안에 둔다. */
function FailedNotice({ m }) {
  const f = failureText(m.error);
  return html`<${Notice} tone="bad" icon="alert">
    <b>점검이 중단됐습니다.</b> ${f.text} 어디까지 진행됐는지는 조사 과정에서 볼 수 있습니다.
    ${f.detail && html`<details class="notice-more"><summary><${Icon} name="chevronRight" />자세히</summary>
      <div class="notice-more-body">${f.detail}</div></details>`}
  </${Notice}>`;
}

/** 좁은 화면에서 탭 띠가 옆으로 넘칠 때: 지금 탭이 띠 안에 보이게 띠만 옆으로 민다(화면의 세로 위치는 건드리지 않는다). */
function showTab(el) {
  const strip = el?.parentElement;
  if (!strip || strip.scrollWidth <= strip.clientWidth) return;
  strip.scrollLeft = Math.max(0, el.offsetLeft - (strip.clientWidth - el.offsetWidth) / 2);
}

export function RunView({ m, tab, error, ctx }) {
  if (error && READONLY) return html`<div class="page"><${Empty} icon="info" title="이 점검 기록을 열 수 없습니다">
    읽기 전용 데모에는 저장된 시연 점검만 들어 있습니다. 점검 기록 목록에서 다른 점검을 골라 주십시오. <a href="#/">처음으로 돌아가기</a></${Empty}></div>`;
  if (error) return html`<div class="page"><${Empty} icon="alert" title="점검 기록을 불러오지 못했습니다">
    주소가 맞지 않거나 서버가 잠시 응답하지 않았을 수 있습니다.
    <button type="button" class="btn btn-sm" style="margin:0 8px" onClick=${() => location.reload()}>다시 불러오기</button><a href="#/">처음으로 돌아가기</a></${Empty}></div>`;
  if (!m) return html`<div class="page"><div class="run-skeleton"><${Skeleton} w=${180} h=${14} /><${Skeleton} w=${420} h=${34} /><${Skeleton} h=${140} /><${Skeleton} h=${260} /></div></div>`;
  // 가벼운 문서로 연 실행: 조사 과정은 실행 기록 전체와 근거 표시를, 근거 자료는 근거 표시를 받은 뒤에 그린다(app.js 가 탭을 열면 바로 받는다)
  const waiting = tab === 'activity' ? m.partial?.events || m.partial?.evidence : tab === 'evidence' && m.partial?.evidence;
  const body = waiting ? html`<div class="run-skeleton tab-wait" aria-busy="true" aria-label="불러오는 중"><${Skeleton} w=${260} h=${16} /><${Skeleton} h=${96} /><${Skeleton} h=${96} /><${Skeleton} h=${96} /></div>`
    : tab === 'assumptions' ? html`<${Assumptions} m=${m} ctx=${ctx} />`
    : tab === 'activity' ? html`<${Activity} m=${m} ctx=${ctx} />`
    : tab === 'evidence' ? html`<${EvidenceList} m=${m} ctx=${ctx} />`
    : tab === 'questions' ? html`<${Questions} m=${m} ctx=${ctx} />`
    : html`<${Brief} m=${m} ctx=${ctx} />`;
  const reusedInfo = !m.running && ctx.reusedInfo ? ctx.reusedInfo(m.id) : null;
  const replay = m.running && ctx.replayOf ? ctx.replayOf(m.id) : null;   // 저장된 기록을 배속으로 다시 보는 중
  return html`
    <div class="page page-run">
      <${RunHeader} m=${m} ctx=${ctx} />
      ${reusedInfo && html`<${ReusedNotice} info=${reusedInfo} m=${m} ctx=${ctx} />`}
      ${m.mode === 'account' && html`<${AccountNotice} m=${m} />`}
      ${m.synthetic && html`<${Notice} tone="warn" icon="alert">개발용 가상 데이터로 실행한 결과입니다. 실존 운용사·종목과 무관합니다.</${Notice}>`}
      ${m.blind && html`<${BlindNotice} b=${m.blind} />`}
      ${m.status === 'failed' && html`<${FailedNotice} m=${m} />`}
      ${m.running ? html`<section class="card run-progress"><${PhaseSteps} m=${m} />
          ${replay ? html`<div class="run-replay-note">
              <p class="muted">저장된 점검 기록을 ${num(replay.speed)}배속으로 다시 보여 주고 있습니다. 모델을 다시 부르지 않으며, 끝나면 브리프가 열립니다.</p>
              <button type="button" class="btn btn-sm" onClick=${() => ctx.endReplay && ctx.endReplay()}>결과 바로 보기<${Icon} name="arrowRight" size=${14} /></button>
            </div>`
          : html`<p class="muted">${m.mode === 'account' ? '에이전트가 올린 계좌 보유내역을 조사하고 있습니다.' : '에이전트가 공시를 조사하고 있습니다.'} 「조사 과정」에서 판단을 실시간으로 볼 수 있고, 끝나면 브리프가 열립니다.</p>`}</section>`
        : html`<${Verdict} m=${m} ctx=${ctx} />`}
      <nav class="tabs" role="tablist" aria-label="점검 결과">
        ${TAB_DEFS.map(t => html`<button type="button" role="tab" aria-selected=${tab === t.key} class=${cx('tab', tab === t.key && 'is-active')}
          ref=${tab === t.key ? showTab : undefined} onClick=${() => ctx.setTab(t.key)}>
          <${Icon} name=${t.icon} />${t.label}${t.count(m) != null && html`<span class="tab-count num">${t.count(m)}</span>`}</button>`)}
      </nav>
      <div class="tab-body" role="tabpanel">${body}</div>
    </div>`;
}
