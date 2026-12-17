// 새 점검 화면의 '계좌 보유내역 파일' 칸(위탁 계좌 파일 점검). 파일을 고르거나 예시 파일을 누르면 서버가 바로 검증한다
// (POST /api/holdings, diligent/custody.py). 통과하면 파일 요약(계좌 이름, 기준일별 행 수)을 보이고, 맞지 않으면 고칠 곳을 행·열로 보인다.
// 올린 파일은 서버 메모리에 30분만 남고, 점검을 시작하면 그 점검의 결과에만 사본으로 들어간다(점검 기록 목록에는 나오지 않는다).
// 상태(upload): { status: 'idle' } | { status: 'loading', name } | { status: 'ok', name, token, file, at }
//              | { status: 'error', name, errors[], total }
import { html, cx, useState, useRef } from '../lib.js';
import { Icon } from '../ui.js';
import { num, usd } from '../format.js';
import * as api from '../api.js';

export const MAX_BYTES = 2_000_000;       // 서버 custody.MAX_BYTES 와 같다(넘는 파일은 보내지 않는다)
export const UPLOAD_KEEP_MS = 30 * 60 * 1000;   // 서버가 올린 파일을 두는 시간(server.UPLOAD_TTL_S)
/** 올리기 칸 옆에 늘 보이는 안내 */
export const DEMO_NOTE = '이 서버는 공개 시연용입니다. 실제 계좌 자료는 올리지 마십시오.';
export const EMPTY_UPLOAD = { status: 'idle' };
/** 서버가 올린 파일을 더는 갖고 있지 않을 때의 응답(server.UPLOAD_MISSING)인지 */
export const uploadGone = err => err?.status === 400 && /올린 파일을 찾지 못했습니다/.test(err?.detail || '');

/** 올리기 실패 → 화면 상태. 서버가 고칠 곳 목록을 줬으면 그대로, 아니면 한 문장. */
export function uploadFailure(err, name = '') {
  const body = err?.body && typeof err.body === 'object' ? err.body : {};
  const errors = (Array.isArray(body.errors) ? body.errors : []).filter(x => typeof x === 'string' && x.trim());
  if (errors.length) return { status: 'error', name, errors, total: Number.isFinite(body.total) ? Math.max(body.total, errors.length) : errors.length };
  const text = typeof err?.status === 'number' && err.message ? err.message : '서버에 연결하지 못했습니다. 인터넷 연결을 확인하고 다시 올려 주십시오.';
  return { status: 'error', name, errors: [text], total: 1 };
}

/** 파일을 올려 검증받고 화면 상태를 돌려준다(실패도 상태로 돌려준다, 던지지 않는다). send: api.uploadHoldings(시험에서 바꿔 끼운다) */
export async function sendHoldings(data, name, send = api.uploadHoldings) {
  const size = typeof data?.size === 'number' ? data.size : data?.byteLength;
  if (typeof size === 'number' && size > MAX_BYTES) {
    return { status: 'error', name, total: 1, errors: [`파일이 ${(size / 1_000_000).toFixed(1)}MB로 2MB를 넘습니다. 기간을 줄이거나 계좌를 나눠 올려 주십시오.`] };
  }
  if (size === 0) return { status: 'error', name, total: 1, errors: ['빈 파일입니다. 보유내역이 든 CSV 파일을 올려 주십시오.'] };
  try {
    const res = await send(data, name);
    if (!res?.token || !res.file) throw new Error('응답에 파일 요약이 없습니다');
    return { status: 'ok', name: res.file.name || name, token: res.token, file: res.file, at: Date.now() };
  } catch (e) {
    return uploadFailure(e, name);
  }
}

/** 올린 파일을 지금도 점검에 쓸 수 있는지(검증을 통과했고 30분이 지나지 않았다) */
export const uploadReady = (up, now = Date.now()) => up?.status === 'ok' && Boolean(up.token) && now - (up.at || 0) < UPLOAD_KEEP_MS;

/** 기준 시점까지의 기준일 수(기준 시점이 없으면 전체) */
export const periodsUntil = (file, asOf) => (file?.periods || []).filter(p => !asOf || String(p.period) <= asOf).length;

/* 이 브라우저에서 시작한 계좌 파일 점검: 그 점검은 점검 기록 목록에 나오지 않으므로, 실행 번호와 계좌 이름만 이 브라우저에 적어 두고
   새 점검 화면 옆에 다시 여는 링크로 보인다(올린 내용은 적지 않는다). */
const MINE_KEY = 'diligent.accountRuns';
const MINE_MAX = 8;
const RUN_ID = /^[A-Za-z0-9_-]{1,80}$/;
const localStore = () => { try { return globalThis.localStorage || null; } catch { return null; } };

export function myAccountRuns(store = localStore()) {
  try {
    const rows = JSON.parse(store?.getItem(MINE_KEY) || '[]');
    return (Array.isArray(rows) ? rows : []).filter(r => r && RUN_ID.test(String(r.id || ''))).slice(0, MINE_MAX)
      .map(r => ({ id: String(r.id), label: typeof r.label === 'string' ? r.label.slice(0, 80) : '', at: typeof r.at === 'string' ? r.at : '' }));
  } catch { return []; }
}

export function rememberAccountRun(id, file, store = localStore(), now = new Date()) {
  if (!RUN_ID.test(String(id || ''))) return;
  const local = new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 16);   // 이 브라우저의 시각(연-월-일T시:분)
  const rows = [{ id: String(id), label: String(file?.label || '').slice(0, 80), at: local }, ...myAccountRuns(store).filter(r => r.id !== id)];
  try { store?.setItem(MINE_KEY, JSON.stringify(rows.slice(0, MINE_MAX))); } catch { /* 저장소를 못 쓰면 적지 않는다 */ }
}

const quarterEnd = p => String(p || '');

function Summary({ up, onReplace, onClear, busy }) {
  const f = up.file || {};
  const periods = Array.isArray(f.periods) ? f.periods : [];
  const notes = (Array.isArray(f.notes) ? f.notes : []).filter(n => typeof n === 'string' && n.trim());
  const anyOption = periods.some(p => p.option_rows > 0), anyOther = periods.some(p => p.other_rows > 0);
  return html`
    <div class="hf-ok" id="nr-file-ok">
      <div class="hf-ok-head">
        <span class="hf-ok-icon" aria-hidden="true"><${Icon} name="doc" size=${18} /></span>
        <div class="hf-ok-name">
          <b>${f.label || '이름 없는 계좌'}</b>
          <span>${up.name || '이름 없는 파일'}</span>
        </div>
        <span class="hf-ok-btns">
          <button type="button" class="btn btn-sm" onClick=${onReplace} disabled=${busy}>다른 파일</button>
          <button type="button" class="btn btn-ghost btn-sm" onClick=${onClear} disabled=${busy}>지우기</button>
        </span>
      </div>
      <p class="hf-ok-facts">
        <span class="hf-pass"><${Icon} name="check" size=${13} />형식 확인을 통과했습니다</span>
        ${f.sample && html`<span class="chip tone-warn">시연용 예시 파일</span>`}
        <span>기준일 <b class="num">${num(periods.length)}</b>개</span>
        <span>모두 <b class="num">${num(f.rows)}</b>행</span>
        ${f.identifier_label && html`<span>종목 구분 ${f.identifier_label}</span>`}
      </p>
      <div class="hf-table-wrap">
        <table class="hf-table">
          <thead><tr><th scope="col">기준일</th><th scope="col" class="is-num">주식</th>${anyOption && html`<th scope="col" class="is-num">옵션</th>`}
            ${anyOther && html`<th scope="col" class="is-num hf-wide">그 밖</th>`}<th scope="col" class="is-num hf-wide">주식 평가액</th><th scope="col">파일의 행</th></tr></thead>
          <tbody>${periods.map(p => html`<tr key=${p.period}>
            <th scope="row" class="num">${quarterEnd(p.period)}</th>
            <td class="is-num num">${num(p.equity_rows)}종목</td>
            ${anyOption && html`<td class=${cx('is-num num', p.option_rows > 0 && 'is-flag')}>${p.option_rows > 0 ? `${num(p.option_rows)}건` : '없음'}</td>`}
            ${anyOther && html`<td class="is-num num hf-wide">${p.other_rows > 0 ? `${num(p.other_rows)}행` : '없음'}</td>`}
            <td class="is-num num hf-wide">${usd(p.equity_value_usd)}</td>
            <td class="num">${p.row_text || ''}</td>
          </tr>`)}</tbody>
        </table>
      </div>
      ${notes.length > 0 && html`<ul class="hf-notes">${notes.map(n => html`<li key=${n}>${n}</li>`)}</ul>`}
    </div>`;
}

function Problems({ up, onReplace, busy }) {
  const more = Math.max(0, (up.total || 0) - up.errors.length);
  return html`
    <div class="hf-bad" id="nr-file-bad" role="alert">
      <p class="hf-bad-title"><${Icon} name="alert" size=${15} />
        <span><b>이 파일로는 점검을 시작할 수 없습니다.</b>${up.name ? html` <span class="hf-bad-name">${up.name}</span>` : ''}
          ${up.total > 1 ? html` 고칠 곳이 <b class="num">${num(up.total)}</b>군데 있습니다.` : ''}</span></p>
      <ul class="hf-bad-list">${up.errors.map((t, i) => html`<li key=${i}>${t}</li>`)}</ul>
      ${more > 0 && html`<p class="hf-bad-more">위는 먼저 찾은 ${num(up.errors.length)}군데입니다. 고친 뒤 다시 올리면 나머지를 보여 줍니다.</p>`}
      <p class="hf-bad-foot"><button type="button" class="btn btn-sm" onClick=${onReplace} disabled=${busy}><${Icon} name="upload" size=${14} />고친 파일 다시 올리기</button></p>
    </div>`;
}

/** 받는 파일 형식(펼쳐 보기): 규칙과 열마다 받는 이름. 처음 펼칠 때 서버에서 받는다(GET /api/holdings/format). */
function FormatGuide({ onSample }) {
  const [guide, setGuide] = useState(null);
  const [failed, setFailed] = useState(false);
  const load = e => {
    if (!e.currentTarget.open || guide) return;
    setFailed(false);
    api.holdingsFormat().then(setGuide).catch(() => setFailed(true));
  };
  const cols = Array.isArray(guide?.columns) ? guide.columns : [];
  return html`
    <details class="hf-format" onToggle=${load}>
      <summary><${Icon} name="chevronRight" size=${13} />파일 형식 보기</summary>
      <div class="hf-format-body">
        ${!guide && !failed && html`<p class="nr-hint">형식 안내를 불러오는 중입니다.</p>`}
        ${failed && html`<p class="nr-hint">형식 안내를 불러오지 못했습니다. 예시 파일을 내려받아 같은 열 구성으로 만들어 주십시오.</p>`}
        ${guide && html`
          <ul class="hf-rules">${(guide.rules || []).map(r => html`<li key=${r}>${r}</li>`)}
            <li>파일 크기 ${num(Math.round((guide.max_bytes || MAX_BYTES) / 1_000_000))}MB, ${num(guide.max_rows)}행, 기준일 ${num(guide.max_dates)}개까지 받습니다</li>
            <li>열 순서는 상관없고, 열 이름은 아래 가운데 하나면 됩니다(대소문자·띄어쓰기 무시). 그 밖의 열은 읽지 않습니다</li></ul>
          <div class="hf-table-wrap"><table class="hf-table hf-cols">
            <thead><tr><th scope="col">항목</th><th scope="col">필수</th><th scope="col">받는 열 이름</th></tr></thead>
            <tbody>${cols.map(c => html`<tr key=${c.field}>
              <th scope="row">${c.label}</th>
              <td>${c.required ? '필수' : c.one_of_ids ? '셋 중 하나 이상' : '선택'}</td>
              <td class="hf-aliases">${(c.aliases || []).join(', ')}</td></tr>`)}</tbody>
          </table></div>`}
        <p class="hf-format-foot"><button type="button" class="btn btn-ghost btn-sm" onClick=${onSample}><${Icon} name="download" size=${14} />예시 파일 내려받기</button></p>
      </div>
    </details>`;
}

/** 예시 파일을 이 브라우저에 내려받는다(형식을 보고 같은 열 구성으로 만들 수 있게) */
async function saveSample(notify) {
  try {
    const { name, data } = await api.holdingsSample();
    const url = URL.createObjectURL(data);
    const a = Object.assign(document.createElement('a'), { href: url, download: name });
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
  } catch (e) {
    notify && notify(typeof e?.status === 'number' && e.message ? e.message : '예시 파일을 내려받지 못했습니다. 잠시 뒤 다시 시도해 주십시오.', 'bad');
  }
}

/**
 * props: upload(위 상태), onChange(새 상태), error(검사 문구: 파일을 올리지 않고 시작하려 했을 때 등. 고칠 곳 목록이 떠 있으면 그리지 않는다),
 *        notify(알림 띄우기), disabled
 * 파일을 고르면 바로 올려 검증한다. '예시 파일로 해 보기'는 저장소의 시연용 예시 파일(가상 계좌)을 받아 같은 길로 올린다.
 */
export function HoldingsPanel({ upload, onChange, error, notify, disabled }) {
  const up = upload || EMPTY_UPLOAD;
  const invalid = Boolean(error), shownError = error && up.status !== 'error' ? error : null;
  const input = useRef(null);
  const [over, setOver] = useState(false);
  const busy = up.status === 'loading' || Boolean(disabled);
  const send = async (data, name) => {
    onChange({ status: 'loading', name });
    onChange(await sendHoldings(data, name));
  };
  const pick = () => { if (!busy) input.current?.click(); };
  const onFile = e => {
    const file = e.target.files?.[0];
    e.target.value = '';                                    // 같은 파일을 고쳐 다시 골라도 change 가 나게
    if (file) send(file, file.name);
  };
  const useSample = async () => {
    if (busy) return;
    onChange({ status: 'loading', name: 'sample_account_holdings.csv' });
    try {
      const { name, data } = await api.holdingsSample();
      onChange(await sendHoldings(data, name));
    } catch (e) {
      onChange(uploadFailure(e, 'sample_account_holdings.csv'));
    }
  };
  const onDrop = e => {
    e.preventDefault(); setOver(false);
    const file = e.dataTransfer?.files?.[0];
    if (file && !busy) send(file, file.name);
  };
  return html`
    <div class=${cx('hf', invalid && 'is-invalid')}>
      <input ref=${input} class="sr-only" type="file" accept=".csv,text/csv,text/plain" tabindex="-1" aria-hidden="true" onChange=${onFile} />
      ${up.status === 'ok' ? html`<${Summary} up=${up} onReplace=${pick} onClear=${() => onChange(EMPTY_UPLOAD)} busy=${busy} />`
        : html`<div class=${cx('hf-drop', over && 'is-over', up.status === 'loading' && 'is-loading')}
            onDragOver=${e => { e.preventDefault(); if (!busy) setOver(true); }} onDragLeave=${() => setOver(false)} onDrop=${onDrop}>
            ${up.status === 'loading' ? html`<p class="hf-drop-wait" role="status"><span class="nr-spin hf-spin" aria-hidden="true"></span>파일을 확인하고 있습니다</p>` : html`
              <span class="hf-drop-icon" aria-hidden="true"><${Icon} name="upload" size=${20} /></span>
              <div class="hf-drop-copy">
                <b>기준일마다 포지션을 한 줄씩 적은 CSV 파일</b>
                <span>분기말 기준일 두 개 이상 · 2MB, 5,000행까지 · 여기에 끌어다 놓아도 됩니다</span>
              </div>
              <div class="hf-drop-btns">
                <button type="button" class="btn btn-sm" id="nr-file" onClick=${pick} disabled=${busy}
                  aria-invalid=${invalid ? 'true' : undefined} aria-describedby=${shownError ? 'nr-file-err' : up.status === 'error' ? 'nr-file-bad' : undefined}><${Icon} name="upload" size=${14} />파일 고르기</button>
                <button type="button" class="btn btn-sm hf-sample-btn" onClick=${useSample} disabled=${busy}
                  title="저장소에 든 시연용 예시 파일(가상 계좌)을 올립니다"><${Icon} name="sparkle" size=${14} />예시 파일로 해 보기</button>
              </div>`}
          </div>`}
      ${up.status === 'error' && html`<${Problems} up=${up} onReplace=${pick} busy=${busy} />`}
      ${shownError && html`<p class="nr-err hf-err" id="nr-file-err" role="alert"><${Icon} name="alert" size=${13} />${shownError}</p>`}
      <p class="hf-demo"><${Icon} name="lock" size=${13} /><span>${DEMO_NOTE}</span></p>
      <${FormatGuide} onSample=${() => saveSample(notify)} />
    </div>`;
}
