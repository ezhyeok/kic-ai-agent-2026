// 추가 질의 탭: 공시로 확인할 수 없는 것을 운용사 면담에서 물을 질문 목록으로 정리한 문서. 그대로 복사하거나 글 파일로 받을 수 있다.
// 가정마다 첫 질문에 id="q-<가정 번호>"가 붙는다(가정 점검의 '관련 추가 질의'에서 건너온다).
import { html, cx, useState } from '../lib.js';
import { Chip, AssumptionTag, Icon, Skeleton } from '../ui.js';
import { Rich, inline, plain } from '../rich.js';
import { ASSUMPTION_STATUS, ASSUMPTION_STATUS_ORDER, DDQ_PRIORITY, DDQ_PRIORITY_ORDER, ACCOUNT_SOURCE } from '../labels.js';
import { quarter, periodLabel, dateOnly } from '../format.js';
import { downloadExport } from './download.js';

const REFS = '(?:[ESA]\\d{1,3})(?:\\s*,\\s*[ESA]\\d{1,3})*';
const SIGNAL_REFS = '(?:S\\d{1,3})(?:\\s*,\\s*S\\d{1,3})*';

/** 화면용: 이 탭에서는 가리킬 곳이 없는 신호 번호 표기만 뺀다(근거 번호는 눌러서 볼 수 있으므로 남긴다) */
const forScreen = t => plain(t)
  .replace(new RegExp(`\\s*\\(${SIGNAL_REFS}\\)`, 'g'), '')
  .replace(new RegExp(`^\\s*${SIGNAL_REFS}\\s*:\\s*`), '');

/** 내보내는 글용: 내부 번호(근거·신호·가정)를 모두 빼거나 이름으로 바꾼다 */
function forSending(t, m) {
  return plain(t)
    .replace(new RegExp(`\\s*\\(${REFS}\\)`, 'g'), '')
    .replace(new RegExp(`^\\s*${SIGNAL_REFS}\\s*:\\s*`), '')
    .replace(/\bA\d{1,3}\b/g, id => (m.assumptionById[id]?.label ? `'${m.assumptionById[id].label}'` : id))
    .replace(/[ \t]+/g, ' ').trim();
}

/** 우선순위(필수 → 권장)가 있으면 그 순서로, 같은 우선순위 안에서는 가정 상태가 나쁜 것부터(훼손 → 약화 → 확인 불가 → 유지),
 *  그다음은 에이전트가 낸 순서. 마무리 질문(catch_all)은 언제나 맨 끝. */
const PRIORITY_RANK = Object.fromEntries(DDQ_PRIORITY_ORDER.map((k, i) => [k, i]));
export function orderQuestions(m) {
  const rank = q => { const i = ASSUMPTION_STATUS_ORDER.indexOf(q.a?.status); return i < 0 ? ASSUMPTION_STATUS_ORDER.length : i; };
  const pri = q => (q.catchAll ? 99 : PRIORITY_RANK[q.priority] ?? DDQ_PRIORITY_ORDER.length);
  return (m.ddq || [])
    .map((q, i) => ({
      i, question: q?.question, reason: q?.reason, a: m.assumptionById[q?.assumption_id] || null,
      priority: DDQ_PRIORITY[q?.priority] ? q.priority : null,
      signalId: /^S\d+$/.test(String(q?.signal_id || '')) ? q.signal_id : null,
      catchAll: q?.catch_all === true,
    }))
    .filter(q => q.question)
    .sort((x, y) => pri(x) - pri(y) || rank(x) - rank(y) || x.i - y.i);
}

/** 질문이 가리키는 신호(요약 보고서의 남은 신호나 버린 신호) */
const signalOf = (m, id) => (id ? m.topSignals.find(s => s.id === id) || m.discarded.find(d => d.id === id) || null : null);

const today = () => dateOnly(new Date().toISOString());

/** 면담에 들고 갈 추가 질의 목록(일반 텍스트) */
const targetName = m => (m.mode === 'account' ? m.account?.label || m.manager || '위탁 계좌' : m.manager || (m.mode === 'fund' ? '펀드' : '운용사'));
export function buildLetter(m, items, { withReason = true } = {}) {
  const account = m.mode === 'account';   // 계좌 파일 점검: 대상은 계좌, 자료는 담당자가 올린 계좌 보유내역 파일
  const lines = ['추가 질의 목록', '', m.mode === 'fund' ? `펀드: ${m.manager || '펀드'}` : account ? `계좌: ${targetName(m)}` : `운용사: ${m.manager || '운용사'}`, `작성일: ${today()}`];
  if (m.focus?.period_new) lines.push(m.mode === 'fund'
    ? `대상 공시: ${periodLabel(m.focus.period_new)} N-PORT 보유내역(직전 공시 대비), 투자설명서, 투자자문사 등록 정보`
    : account ? `대상 자료: ${quarter(m.focus.period_new)} 계좌 보유내역(${ACCOUNT_SOURCE}, 직전 기준일 대비)`
    : `대상 공시: ${quarter(m.focus.period_new)} 13F 보유내역(직전 분기 대비), 투자자문사 등록 정보`);
  lines.push('', account ? '정기 점검에서 올린 계좌 자료만으로 확인할 수 없었던 사항입니다. 운용사 면담에서 확인합니다.'
    : '정기 점검에서 공개 공시만으로 확인할 수 없었던 사항입니다. 운용사 면담에서 확인합니다.', '');
  items.forEach((q, n) => {
    const tag = q.catchAll ? '[마무리 질문] ' : q.priority ? `[${DDQ_PRIORITY[q.priority].label}] ` : '';
    lines.push(`${n + 1}. ${tag}${forSending(q.question, m)}`);
    if (q.a?.label) lines.push(`   관련 항목: ${q.a.label.endsWith('…') && q.a.statement ? q.a.statement : q.a.label}`);
    if (withReason && q.reason) lines.push(`   질의 배경: ${forSending(q.reason, m)}`);
    lines.push('');
  });
  const byPriority = items.some(q => q.priority) ? [
    ...DDQ_PRIORITY_ORDER.map(k => [DDQ_PRIORITY[k].label, items.filter(q => !q.catchAll && q.priority === k).length]),
    ['마무리 질문', items.filter(q => q.catchAll).length],
  ].filter(([, c]) => c > 0) : [];
  lines.push(`이상 ${items.length}문항${byPriority.length ? `(${byPriority.map(([l, c]) => `${l} ${c}`).join(', ')})` : ''}.`);
  return lines.join('\n');
}

export async function copyText(text) {
  try { if (navigator.clipboard?.writeText) { await navigator.clipboard.writeText(text); return true; } } catch { /* 아래 방법으로 다시 */ }
  try {
    const ta = document.createElement('textarea');
    ta.value = text; ta.setAttribute('readonly', ''); ta.style.cssText = 'position:fixed;top:0;left:0;opacity:0';
    document.body.appendChild(ta); ta.select();
    const ok = document.execCommand('copy');
    ta.remove();
    return ok;
  } catch { return false; }
}

function downloadText(text, filename) {
  const url = URL.createObjectURL(new Blob(['﻿' + text], { type: 'text/plain;charset=utf-8' }));
  const a = document.createElement('a');
  a.href = url; a.download = filename;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function State({ tone = 'neutral', icon, live, title, children, action }) {
  return html`
    <section class="bf-state card">
      <span class=${'bf-state-mark tone-' + tone}>${live ? html`<span class="dot dot-live"></span>` : html`<${Icon} name=${icon} size=${20} />`}</span>
      <div class="bf-state-text"><h3>${title}</h3><p>${children}</p></div>
      ${action}
    </section>`;
}

export function Questions({ m, ctx }) {
  const [withReason, setWithReason] = useState(true);
  const [copied, setCopied] = useState(false);
  const [memoBusy, setMemoBusy] = useState(false);
  const toActivity = html`<button type="button" class="btn" onClick=${() => ctx.setTab('activity')}>조사 과정 보기<${Icon} name="arrowRight" /></button>`;

  if (m.running) {
    return html`<div class="qs">
      <${State} tone="info" live title="추가 질의는 조사가 끝나면 정리됩니다" action=${toActivity}>
        ${m.mode === 'account' ? '올린 계좌 자료로' : '공시로'} 확인할 수 없는 가정을 운용사 면담에서 물을 질문으로 바꿔 여기에 정리합니다.</${State}>
      <div class="qs-doc qs-ghost card" aria-hidden="true">
        <${Skeleton} w=${120} h=${10} /><${Skeleton} w=${'46%'} h=${24} /><${Skeleton} w=${'88%'} h=${10} /><${Skeleton} w=${'70%'} h=${10} />
      </div>
    </div>`;
  }
  if (!m.brief) {
    return html`<div class="qs"><${State} icon="doc" title="추가 질의가 만들어지지 않았습니다" action=${toActivity}>
      실행이 끝까지 진행되지 않아 질문을 정리하지 못했습니다. 어디까지 진행됐는지는 조사 과정에서 볼 수 있습니다.</${State}></div>`;
  }
  const items = orderQuestions(m);
  if (!items.length) {
    return html`<div class="qs"><${State} tone="good" icon="shieldCheck" title="운용사에 물을 추가 질의가 없습니다"
      action=${html`<button type="button" class="btn" onClick=${() => ctx.setTab('assumptions')}>가정 점검 보기<${Icon} name="arrowRight" /></button>`}>
      이번 점검에서는 ${m.mode === 'account' ? '올린 계좌 자료만으로' : '공시만으로'} 가정을 모두 확인했습니다.</${State}></div>`;
  }

  const richCtx = { onEvidence: ctx.openEvidence, assumptionById: m.assumptionById };
  const letter = () => buildLetter(m, items, { withReason });
  const onCopy = async () => {
    const ok = await copyText(letter());
    if (ok) { setCopied(true); setTimeout(() => setCopied(false), 2000); ctx.notify(`추가 질의 ${items.length}건을 복사했습니다`, 'good'); }
    else ctx.notify('복사하지 못했습니다. 글 파일로 받아 주십시오.', 'bad');
  };
  const onDownload = () => {
    const name = String(m.manager || '운용사').trim().replace(/[\\/:*?"<>|]+/g, '').replace(/\s+/g, '-');
    downloadText(letter(), `추가질의_${name}_${today()}.txt`);
    ctx.notify('글 파일로 내려받았습니다', 'good');
  };
  const tally = ASSUMPTION_STATUS_ORDER
    .map(k => ({ def: ASSUMPTION_STATUS[k], n: items.filter(q => q.a?.status === k).length }))
    .filter(t => t.n > 0);
  // 우선순위가 있는 새 실행: 필수 → 권장으로 묶고, 마무리 질문은 맨 끝에 따로 둔다. 번호는 이어서 매긴다.
  const ranked = items.some(q => q.priority);
  const body = items.filter(q => !q.catchAll), closing = items.filter(q => q.catchAll);
  const groups = ranked
    ? [...DDQ_PRIORITY_ORDER.map(k => ({ key: k, def: DDQ_PRIORITY[k], list: body.filter(q => q.priority === k) })),
       { key: 'other', def: null, list: body.filter(q => !q.priority) }].filter(g => g.list.length)
    : [{ key: 'all', def: null, list: body }];
  const number = q => items.indexOf(q) + 1;
  const priorityTally = [
    ...DDQ_PRIORITY_ORDER.map(k => ({ k, def: DDQ_PRIORITY[k], n: body.filter(q => q.priority === k).length })),
    { k: 'closing', def: { label: '마무리' }, n: closing.length },
  ].filter(t => t.n > 0);

  const Item = (q, closingItem = false) => {
    const n = number(q);
    const st = ASSUMPTION_STATUS[q.a?.status];
    const sig = signalOf(m, q.signalId);
    const first = q.a && items.findIndex(x => x.a === q.a) === n - 1;      // 가정 점검에서 건너올 자리: 그 가정의 첫 질문
    return html`<li class=${cx('qs-item', closingItem && 'qs-closing')} key=${q.i} id=${first ? 'q-' + q.a.id : undefined}>
      <span class="qs-n num" aria-hidden="true">${n}</span>
      <div class="qs-main">
        ${closingItem && html`<span class="qs-closing-label">마무리 질문</span>`}
        <p class="qs-question">${inline(forScreen(q.question), richCtx)}</p>
        ${q.reason && html`<div class=${cx('qs-reason', !withReason && 'is-off')}>
          <span class="qs-reason-label">질문 이유</span>
          <${Rich} text=${forScreen(q.reason)} ctx=${richCtx} />
        </div>`}
      </div>
      ${(q.a || st || sig) && html`<div class="qs-side">
        ${q.a && html`<span class="qs-side-label">관련 가정</span>
          <${AssumptionTag} a=${q.a} onOpen=${a => ctx.setTab('assumptions', 'asm-' + a.id)} />`}
        ${st && html`<${Chip} def=${st} dot />`}
        ${sig && html`<span class="qs-side-label">관련 신호</span>
          <button type="button" class="qs-sig" title=${`${plain(sig.headline || sig.title || '')}\n눌러서 요약 보고서의 이 신호 보기`}
            onClick=${() => ctx.setTab('brief', 'sig-' + sig.id)}><span class="mono">${sig.id}</span><span class="qs-sig-text">${plain(sig.headline || sig.title || '신호')}</span></button>`}
      </div>`}
    </li>`;
  };

  return html`
    <div class="qs">
      <article class="qs-doc card">
        <header class="qs-head">
          <div class="qs-head-text">
            <div class="qs-eyebrow">운용사 면담용 초안 · 고쳐서 쓸 수 있습니다</div>
            <h2 class="qs-title">추가 질의</h2>
            <p class="qs-intro">${m.mode === 'account' ? '올린 계좌 자료만으로는' : '공시만으로는'} 확인할 수 없는 것을 운용사 면담에서 물을 질문으로 정리했습니다. ${ranked
              ? '꼭 물어야 할 필수 질문부터, 같은 우선순위 안에서는 가정의 상태가 나쁜 것부터 놓았습니다.'
              : '가정의 상태가 나쁜 것부터 놓았습니다.'}</p>
          </div>
          <div class="qs-actions">
            <div class="qs-buttons">
              <button type="button" class="btn" onClick=${onCopy}><${Icon} name=${copied ? 'check' : 'copy'} />${copied ? '복사했습니다' : '전체 복사'}</button>
              <button type="button" class="btn btn-primary" onClick=${onDownload}><${Icon} name="download" />글 파일로 받기</button>
            </div>
            <label class="qs-opt"><input type="checkbox" checked=${withReason} onChange=${e => setWithReason(e.target.checked)} />복사·파일에 질문 이유 포함</label>
          </div>
        </header>

        <dl class="qs-meta">
          <div><dt>${m.mode === 'fund' ? '펀드' : m.mode === 'account' ? '계좌' : '운용사'}</dt><dd>${targetName(m)}</dd></div>
          <div><dt>작성일</dt><dd class="num">${today()}</dd></div>
          ${m.focus?.period_new && html`<div><dt>${m.mode === 'account' ? '대상 자료' : '대상 공시'}</dt><dd>${m.mode === 'fund' ? `${periodLabel(m.focus.period_new)} N-PORT · 투자설명서`
            : m.mode === 'account' ? `${quarter(m.focus.period_new)} 계좌 보유내역 · ${ACCOUNT_SOURCE}` : `${quarter(m.focus.period_new)} 13F · 등록 정보`}</dd></div>`}
          <div><dt>문항</dt><dd><span class="num">${items.length}</span>개
            ${ranked ? html`<span class="qs-tally">${priorityTally.map(t => html`<span class=${'qs-tally-item qs-tally-' + t.k}><span class="dot"></span>${t.def.label} <span class="num">${t.n}</span></span>`)}</span>`
              : tally.length > 0 && html`<span class="qs-tally">${tally.map(t => html`<span class=${'qs-tally-item tone-' + t.def.tone}><span class="dot"></span>${t.def.label} <span class="num">${t.n}</span></span>`)}</span>`}</dd></div>
        </dl>

        ${groups.map(g => html`<section class=${cx('qs-group', g.def && 'is-ranked')} key=${g.key} aria-label=${g.def ? `${g.def.label} 질문` : '질문'}>
          ${ranked && html`<h3 class="qs-group-hd">
            ${g.def ? html`<span class=${'qs-pri qs-pri-' + g.key}>${g.def.label}</span><span class="qs-group-sub">${g.def.long}</span>`
              : html`<span class="qs-pri">그 밖의 질문</span>`}
            <span class="qs-group-n num">${g.list.length}</span>
          </h3>`}
          <ol class="qs-list">${g.list.map(q => Item(q))}</ol>
        </section>`)}
        ${closing.length > 0 && html`<ol class="qs-list qs-list-closing">${closing.map(q => Item(q, true))}</ol>`}

        <footer class="qs-foot"><${Icon} name="info" size=${14} />
          <span>답변을 받으면 해당 가정의 판정을 다시 확인합니다. 최종 판단은 담당자가 합니다.</span>
          <button type="button" class="qs-foot-link" disabled=${memoBusy} title="추가 질의와 권고·가정·신호·근거를 한 문서로 받습니다"
            onClick=${async () => { setMemoBusy(true); await downloadExport(m.id, 'docx', ctx.notify); setMemoBusy(false); }}>
            <${Icon} name="download" size=${14} />${memoBusy ? '점검 메모를 만드는 중' : '점검 메모(Word)로 받기'}</button></footer>
      </article>
    </div>`;
}
