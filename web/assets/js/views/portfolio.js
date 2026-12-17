// 운용사 현황(#/portfolio): 이 서버에서 점검한 운용사마다 최근 점검 한 줄.
// 권고, 가정 상태, 핵심 신호, 지난 점검 대비 변화, 새 13F 공시 여부를 한 표로 보고, 여러 운용사를 골라
// 최근 점검에서 확정한 입력(선정 논리·위탁 가이드라인·가정)으로 다시 점검한다(서버가 한 곳씩 차례로 돌린다).
// 13F 신선도는 서버가 EDGAR 를 불러야 하므로 표를 먼저 그리고 운용사마다 따로 받아 채운다.
import { html, cx, useState, useEffect, useMemo, useRef, useCallback } from '../lib.js';
import * as api from '../api.js';
import { Icon, Chip, Dot, Skeleton } from '../ui.js';
import { SegmentBar } from '../charts.js';
import { RECOMMENDATION, ASSUMPTION_STATUS, ASSUMPTION_STATUS_ORDER, REDTEAM, BATCH_STATUS, DIRECTION, metricShort } from '../labels.js';
import { num, quarter, periodLabel, periodRange, duration, dateTime, isNum, issuerFull } from '../format.js';
import { plain } from '../rich.js';
import { runPath } from '../routes.js';

const REC_KEYS = ['REVIEW', 'WATCH', 'MAINTAIN'];
const DIR_RANK = { worse: 4, mixed: 3, changed: 2, better: 1, same: 0, first: -1 };
const DIR_TONE = { worse: 'bad', mixed: 'warn', changed: 'neutral', better: 'good' };
const ACTIVE_JOB = new Set(['queued', 'running']);
const FINISHED_JOB = new Set(['done', 'unchanged', 'failed', 'cancelled', 'interrupted']);
const FRESH_CONCURRENCY = 3;      // 13F 신선도를 동시에 묻는 수
const FRESH_RETRY_MS = 120000;    // 확인하지 못한 운용사는 2분 뒤 다시 묻는다
const POLL_MS = 2500;             // 일괄 점검이 진행 중일 때 상태를 다시 받는 간격
const DISMISS_KEY = 'diligent.portfolio.dismissedBatch';
const SORTS = [['severity', '심각도순'], ['change', '변화 큰 순'], ['recent', '최근 점검순'], ['name', '이름순']];
/** 반대 측 검증 결과(표의 좁은 칸용) */
const RT_SHORT = { UPHOLD: '반박 후 유지', DOWNGRADE: '반박 후 하향', DISMISS: '반박 후 기각', NEEDS_MORE: '추가 조사 요청' };

/* ───────── 표기(공통으로 옮길 것: format.js) ───────── */

/** ISO 시각·날짜 → 보는 사람의 현지 날짜 "11월 11일"(올해가 아니면 "2025년 11월 11일") */
function monthDay(iso) {
  const s = String(iso || '');
  const d = s ? new Date(/^\d{4}-\d{2}-\d{2}$/.test(s) ? `${s}T00:00:00` : s) : null;
  if (!d || Number.isNaN(d.getTime())) return '';
  const md = `${d.getMonth() + 1}월 ${d.getDate()}일`;
  return d.getFullYear() === new Date().getFullYear() ? md : `${d.getFullYear()}년 ${md}`;
}
/** 좁은 칸용 날짜: 해가 달라도 월·일만("2월 16일"). 다가오는 기한처럼 해가 뻔한 곳에 쓴다(정확한 날짜는 툴팁) */
const shortDay = iso => { const m = /^\d{4}-(\d{2})-(\d{2})/.exec(String(iso || '')); return m ? `${Number(m[1])}월 ${Number(m[2])}일` : ''; };
/** 남은 날: 0 → "오늘", 5 → "5일 남음", −3 → "3일 지남" */
const daysLeft = n => (!isNum(n) ? '' : n === 0 ? '오늘 마감' : n > 0 ? `${num(n)}일 남음` : `${num(-n)}일 지남`);
/** 예상 시간(초) → "약 5분", "약 1시간 10분" */
function about(sec) {
  if (!isNum(sec) || sec <= 0) return '';
  const m = Math.max(1, Math.round(sec / 60));
  if (m < 60) return `약 ${m}분`;
  return `약 ${Math.floor(m / 60)}시간${m % 60 ? ` ${m % 60}분` : ''}`;
}
/** 점검이 본 시점: 과거 시점을 재현했으면 "2026-05-20 기준", 아니면 "11월 11일 점검" */
const reviewWhen = r => (r?.as_of ? `${r.as_of} 기준` : r?.created_at ? `${monthDay(r.created_at)} 점검` : '');
/** 이력용: 같은 날 점검이 여럿이어도 구분되게 시각까지("11월 11일 08:39") */
const reviewWhenLong = r => (r?.as_of || !r?.created_at ? reviewWhen(r) : `${monthDay(r.created_at)} ${dateTime(r.created_at).slice(11)}`);

/* ───────── 값 다루기 ───────── */

/** 에이전트가 쓴 신호 제목: 내부 표현은 말로 바꾸고 근거·신호 번호는 뺀다(표에서는 근거를 열 수 없다) */
const cleanHeadline = t => plain(t)
  .replace(/\s*\((?:[EAS]\d{1,3}(?:\s*[,·]\s*[EAS]\d{1,3})*)\)/g, '').replace(/\b[ES]\d{1,3}\b/g, '').replace(/\s{2,}/g, ' ').trim();
/** 가정의 짧은 이름(이름이 없던 예전 점검은 지표 이름이나 문장 앞부분) */
function asmLabel(it) {
  if (it.label) return it.label;
  if (it.metric && it.metric !== 'qualitative' && metricShort(it.metric) !== '기타 지표') return metricShort(it.metric);
  const s = String(it.statement || '').replace(/[.。]\s*$/, '');
  return s ? (s.length > 16 ? s.slice(0, 15) + '…' : s) : '가정';
}
const statusLabel = k => ASSUMPTION_STATUS[k]?.label || '상태 미상';
/** 가정 상태 변화를 동사 하나로: 새로 훼손, 새로 약화, 회복, 완화, 확인 불가, 유지로 확인 */
function changeVerb(it) {
  if (it.direction === 'worse') return { text: it.current === 'BROKEN' ? '새로 훼손' : '새로 약화', tone: it.current === 'BROKEN' ? 'bad' : 'warn' };
  if (it.direction === 'better') return { text: it.current === 'HOLDS' ? '회복' : '완화', tone: 'good' };
  return { text: it.current === 'UNVERIFIABLE' ? '확인 불가' : '유지로 확인', tone: 'neutral' };
}
const reviewDate = r => r?.latest?.as_of || String(r?.latest?.created_at || '').slice(0, 10);
const severity = r => (isNum(r.severity) ? r.severity : 0);
const changeRank = r => DIR_RANK[r.change?.direction] ?? 0;
const changeCount = r => (r.change?.assumptions || []).length;
const byName = (a, b) => rowName(a).localeCompare(rowName(b), 'ko');

function sortRows(rows, sort) {
  const out = rows.slice();
  if (sort === 'name') return out.sort(byName);
  if (sort === 'recent') return out.sort((a, b) => reviewDate(b).localeCompare(reviewDate(a)) || byName(a, b));
  if (sort === 'change') return out.sort((a, b) => changeRank(b) - changeRank(a) || changeCount(b) - changeCount(a) || severity(b) - severity(a) || byName(a, b));
  return out.sort((a, b) => severity(b) - severity(a) || changeRank(b) - changeRank(a) || changeCount(b) - changeCount(a) || byName(a, b));
}

/* ───────── 데이터 ───────── */

const memo = { data: null };      // 다른 화면에 다녀오면 받는 동안 이전 표를 그대로 보여 준다
/** 펀드 모드로 점검한 펀드·ETF 줄(시리즈 ID로 묶이고 신선도는 N-PORT로 본다) */
const isFund = r => r?.mode === 'fund' && Boolean(r.series_id);
const freshMemo = new Map();      // `${운용사}|${점검 분기}` → 13F 신선도 (서버도 한 시간 저장한다)
const fkey = r => `${r.key}|${r.latest?.period_new || ''}`;

/** 운용사마다 13F 신선도를 채운다. 서버가 표에 실어 준 값이 있으면 그대로, 없으면 몇 곳씩 나눠 묻는다.
 *  반환: key → 신선도(아직 모르면 undefined) */
function useFreshness(rows) {
  const [, bump] = useState(0);
  const sig = (rows || []).map(r => `${fkey(r)}:${r.freshness ? 1 : 0}`).join(',');
  useEffect(() => {
    if (!rows) return undefined;
    let alive = true;
    for (const r of rows) if (r.freshness) freshMemo.set(fkey(r), r.freshness);
    // 확인하지 못한 값(요청 실패, 서버도 공시 목록을 못 받음)은 2분 뒤 다시 묻는다
    const stale = f => !f || (f.status === 'unavailable' && Date.now() - (f._at || 0) > FRESH_RETRY_MS);
    const todo = rows.filter(r => (r.cik || isFund(r)) && stale(freshMemo.get(fkey(r))));
    let i = 0;
    const worker = async () => {
      while (alive && i < todo.length) {
        const r = todo[i++];
        let f;
        try { f = isFund(r) ? await api.getFundFreshness(r.series_id, r.synthetic) : await api.getFreshness(r.cik, r.synthetic); }
        catch { f = { status: 'unavailable', ...(isFund(r) ? { kind: 'nport' } : {}) }; }
        freshMemo.set(fkey(r), { ...f, _at: Date.now() });
        if (alive) bump(x => x + 1);
      }
    };
    for (let k = 0; k < FRESH_CONCURRENCY; k++) worker();
    bump(x => x + 1);
    return () => { alive = false; };
  }, [sig]);
  const out = {};
  for (const r of rows || []) out[r.key] = r.freshness || freshMemo.get(fkey(r));
  return out;
}

function readDismissed() { try { return localStorage.getItem(DISMISS_KEY) || ''; } catch { return ''; } }
function writeDismissed(id) { try { localStorage.setItem(DISMISS_KEY, id); } catch { /* 저장소를 쓸 수 없으면 이번 화면에서만 닫는다 */ } }

/** 진행 패널에 보일 점검: 아직 끝나지 않은 묶음 + 가장 최근 묶음(닫지 않았고 12시간 안에 끝났으면) */
function visibleJobs(jobs, dismissed) {
  if (!jobs?.length) return [];
  const show = new Set(jobs.filter(j => ACTIVE_JOB.has(j.status)).map(j => j.batch_id));
  const lastBatch = jobs[jobs.length - 1].batch_id;
  const ends = jobs.filter(j => j.batch_id === lastBatch).map(j => Date.parse(j.finished_at || j.created_at) || 0);
  if (lastBatch !== dismissed && Date.now() - Math.max(...ends) < 12 * 3600e3) show.add(lastBatch);
  return jobs.filter(j => show.has(j.batch_id));
}

function useTick(on, ms = 1000) {
  const [, set] = useState(0);
  useEffect(() => {
    if (!on) return undefined;
    const t = setInterval(() => set(x => x + 1), ms);
    return () => clearInterval(t);
  }, [on, ms]);
}

const stop = e => e.stopPropagation();

/* ───────── 요약 띠 ───────── */

function Summary({ rows, fresh, schedule, filter, setFilter, synthIncluded }) {
  const by = Object.fromEntries(REC_KEYS.map(k => [k, rows.filter(r => r.latest.recommendation === k).length]));
  const changed = rows.filter(r => r.change?.changed);
  const worse = changed.filter(r => r.change.direction === 'worse' || r.change.direction === 'mixed').length;
  const better = changed.filter(r => r.change.direction === 'better').length;
  const changeParts = [worse && html`<span class="tone-bad pf-tone-text">나빠짐 ${num(worse)}</span>`,
    better && html`<span class="tone-good pf-tone-text">나아짐 ${num(better)}</span>`].filter(Boolean);
  if (!changeParts.length && changed.length) changeParts.push(html`<span>확인 기준이 바뀐 가정</span>`);
  const pending = rows.filter(r => (r.cik || isFund(r)) && fresh[r.key] === undefined).length;
  const newer = rows.filter(r => fresh[r.key]?.new_filing).length;
  const synth = rows.filter(r => r.synthetic).length;
  const funds = rows.filter(isFund).length, managers = rows.length - funds;
  const segs = REC_KEYS.map(k => ({ label: RECOMMENDATION[k].label, value: by[k], tone: RECOMMENDATION[k].tone }));
  const toggle = only => setFilter({ only: filter.only === only ? null : only });
  return html`
    <section class="card pf-stats" aria-label="운용사 현황 요약">
      <div class="pf-stat">
        <span class="pf-stat-k">${funds ? '점검 대상' : '점검한 운용사'}</span>
        <span class="pf-stat-v num">${num(rows.length)}<small>곳</small></span>
        <span class="pf-stat-s">${[funds ? `운용사 ${num(managers)}곳 · 펀드 ${num(funds)}곳` : '',
          synthIncluded && synth ? `가상 데이터 ${num(synth)}곳 포함` : funds ? '' : 'SEC 공개 공시로 점검'].filter(Boolean).join(' · ')}</span>
      </div>
      <div class="pf-stat pf-stat-rec">
        <span class="pf-stat-k">최근 점검의 권고</span>
        <div class="pf-rec-bar">${rows.length ? html`<${SegmentBar} segments=${segs} legend=${false} height=${8} />` : html`<span class="pf-rec-empty"></span>`}</div>
        <div class="pf-rec-keys">${REC_KEYS.map(k => html`
          <button type="button" class=${cx('pf-rec-key', 'tone-' + RECOMMENDATION[k].tone, filter.rec === k && 'is-on')} aria-pressed=${filter.rec === k}
            title=${`${RECOMMENDATION[k].label} 권고만 보기`} onClick=${() => setFilter({ rec: filter.rec === k ? 'all' : k })}>
            <span class="dot"></span>${RECOMMENDATION[k].label}<b class="num">${num(by[k])}</b></button>`)}</div>
      </div>
      <button type="button" class=${cx('pf-stat pf-stat-btn', filter.only === 'changed' && 'is-on')} aria-pressed=${filter.only === 'changed'}
        title="지난 점검과 가정 상태나 권고가 달라진 운용사만 보기" onClick=${() => toggle('changed')}>
        <span class="pf-stat-k">지난 점검 대비 변화</span>
        <span class="pf-stat-v num">${num(changed.length)}<small>곳</small></span>
        <span class="pf-stat-s pf-parts">${changeParts.length ? changeParts : '달라진 운용사 없음'}</span>
      </button>
      <button type="button" class=${cx('pf-stat pf-stat-btn', filter.only === 'fresh' && 'is-on')} aria-pressed=${filter.only === 'fresh'}
        title=${funds ? '지난 점검 뒤에 새 분기 13F 또는 N-PORT가 공시된 곳만 보기' : '지난 점검 뒤에 새 분기 13F가 공시된 운용사만 보기'} onClick=${() => toggle('fresh')}>
        <span class="pf-stat-k">${funds ? '새 공시' : '새 13F 공시'}</span>
        <span class="pf-stat-v num">${num(newer)}<small>곳</small></span>
        <span class="pf-stat-s">${pending ? html`<span class="pf-checking"><span class="pf-spin pf-spin-xs" aria-hidden="true"></span>${num(pending)}곳 확인 중</span>`
          : newer ? (funds ? '지난 점검 뒤 새 13F·N-PORT' : '지난 점검 뒤 새 분기 공시') : '모두 최신 분기로 점검함'}</span>
      </button>
      <div class="pf-stat" title=${`13F는 분기말 45일 뒤까지 제출합니다(주말·미국 연방 공휴일이면 다음 영업일). 이때 위탁운용사 전체를 다시 점검합니다.${funds ? ' 펀드의 N-PORT는 회계 분기말 60일 뒤까지 공개되며, 펀드마다 다음 공개 예정일은 표의 최신 공시 칸에 있습니다.' : ''}`}>
        <span class="pf-stat-k">다음 13F 제출 기한</span>
        <span class="pf-stat-v">${schedule ? monthDay(schedule.deadline) : '—'}</span>
        <span class="pf-stat-s">${schedule ? `${quarter(schedule.period)} 보유내역 · ${daysLeft(schedule.days_left)}` : ''}</span>
      </div>
    </section>`;
}

/* ───────── 도구 띠 ───────── */

function Toolbar({ rows, filter, setFilter, q, setQ, sort, setSort, synthCount, withSynth, setWithSynth }) {
  const n = k => (k === 'all' ? rows.length : rows.filter(r => r.latest.recommendation === k).length);
  return html`
    <div class="pf-tools">
      <div class="pf-pills" role="group" aria-label="권고로 거르기">
        ${['all', ...REC_KEYS].map(k => html`
          <button type="button" class=${cx('pf-pill', filter.rec === k && 'is-active')} aria-pressed=${filter.rec === k} onClick=${() => setFilter({ rec: k })}>
            ${k !== 'all' && html`<span class=${'dot tone-' + RECOMMENDATION[k].tone}></span>`}${k === 'all' ? '전체' : RECOMMENDATION[k].label}
            <span class="pf-pill-n num">${num(n(k))}</span></button>`)}
        ${filter.only && html`
          <button type="button" class="pf-pill is-filter" onClick=${() => setFilter({ only: null })} title="이 조건 지우기">
            ${filter.only === 'changed' ? '변화 있음' : '새 공시'}<${Icon} name="x" size=${12} /></button>`}
      </div>
      <div class="pf-tools-r">
        ${synthCount > 0 && html`
          <button type="button" role="switch" aria-checked=${withSynth ? 'true' : 'false'} class=${cx('pf-switch', withSynth && 'is-on')}
            onClick=${() => setWithSynth(!withSynth)} title="개발용 가상 데이터로 점검한 운용사도 보기">
            <span class="pf-switch-knob" aria-hidden="true"></span>가상 데이터 ${num(synthCount)}곳</button>`}
        <label class="pf-search">
          <${Icon} name="search" size=${15} />
          <input type="search" placeholder="운용사·펀드 검색" value=${q} onInput=${e => setQ(e.target.value)} aria-label="운용사·펀드 검색" />
        </label>
        <label class="pf-sort">
          <span class="sr-only">정렬</span>
          <select value=${sort} onChange=${e => setSort(e.target.value)} aria-label="정렬">
            ${SORTS.map(([k, label]) => html`<option value=${k}>${label}</option>`)}
          </select>
          <${Icon} name="chevronDown" size=${14} />
        </label>
      </div>
    </div>`;
}

/* ───────── 표 ───────── */

const Check = ({ checked, indeterminate, disabled, onChange, label, title }) => html`
  <label class="pf-check" title=${title} onClick=${stop}>
    <input type="checkbox" checked=${checked} disabled=${disabled} onChange=${onChange} aria-label=${label}
      ref=${el => { if (el) el.indeterminate = Boolean(indeterminate); }} />
    <span class="pf-check-box" aria-hidden="true"><${Icon} name=${indeterminate ? 'minus' : 'check'} size=${12} /></span>
  </label>`;

function Head({ rows, sel, busyKeys, onAll }) {
  const pickable = rows.filter(r => !busyKeys.has(r.key));
  const n = pickable.filter(r => sel.has(r.key)).length;
  return html`
    <div class="pf-tr pf-thead" role="row">
      <div class="pf-c pf-c-cb" role="columnheader">
        <${Check} checked=${pickable.length > 0 && n === pickable.length} indeterminate=${n > 0 && n < pickable.length}
          disabled=${!pickable.length} onChange=${onAll} label="보이는 운용사 모두 고르기" />
      </div>
      <div class="pf-c pf-c-name" role="columnheader">운용사</div>
      <div class="pf-c pf-c-rec" role="columnheader">권고</div>
      <div class="pf-c pf-c-asm" role="columnheader">가정 상태</div>
      <div class="pf-c pf-c-sig" role="columnheader">핵심 신호</div>
      <div class="pf-c pf-c-recent" role="columnheader">최근 점검</div>
      <div class="pf-c pf-c-chg" role="columnheader">지난 점검 대비</div>
      <div class="pf-c pf-c-fresh" role="columnheader">최신 공시</div>
    </div>`;
}

function NameCell({ row, job, open, onHistory }) {
  const running = row.running || job?.status === 'running';
  return html`
    <div class="pf-c pf-c-name" role="cell">
      <a class="pf-name" href=${runPath(row.latest.run_id)} onClick=${stop}
        title=${rowName(row) !== row.manager && row.manager ? `${rowName(row)} 최근 점검 열기\n입력한 이름: ${row.manager}` : `${rowName(row)} 최근 점검 열기`}>${rowName(row) || '이름 없는 운용사'}</a>
      <div class="pf-meta">
        ${isFund(row) && html`<span class="pf-tag is-fund" title=${`펀드 모드 점검(N-PORT 기준) · 시리즈 ID ${row.series_id}`}>펀드·ETF</span>`}
        ${row.synthetic && html`<span class="pf-tag">가상 데이터</span>`}
        <button type="button" class=${cx('pf-hist-btn', open && 'is-open')} aria-expanded=${open ? 'true' : 'false'}
          onClick=${e => { e.stopPropagation(); onHistory(); }} title="점검 이력 보기">
          점검 ${num(row.reviews)}회<${Icon} name="chevronDown" size=${12} /></button>
        ${running ? html`<span class="pf-state tone-info"><${Dot} tone="info" live />점검 중</span>`
          : job?.status === 'queued' ? html`<span class="pf-state"><${Icon} name="clock" size=${12} />다시 점검 대기</span>` : null}
      </div>
      <span class="pf-fold">${[row.latest.period_new && periodLabel(row.latest.period_new), reviewWhen(row.latest)].filter(Boolean).join(' · ')}</span>
    </div>`;
}

const asmSegments = counts => ASSUMPTION_STATUS_ORDER.map(k => ({ label: statusLabel(k), value: (counts || {})[k] || 0, tone: ASSUMPTION_STATUS[k].tone }));

function RecCell({ latest }) {
  const rec = RECOMMENDATION[latest.recommendation];
  return html`<div class="pf-c pf-c-rec" role="cell">
    ${rec ? html`<${Chip} def=${rec} dot title=${rec.blurb} />` : html`<span class="pf-muted">권고 없음</span>`}
    <span class="pf-fold pf-fold-bar"><${SegmentBar} segments=${asmSegments(latest.counts)} legend=${false} height=${5} /></span>
  </div>`;
}

function AsmCell({ latest }) {
  const c = latest.counts || {};
  const total = ASSUMPTION_STATUS_ORDER.reduce((s, k) => s + (c[k] || 0), 0);
  if (!total) return html`<div class="pf-c pf-c-asm" role="cell"><span class="pf-muted">가정 없음</span></div>`;
  const segs = asmSegments(c);
  const tip = `가정 ${num(total)}개: ${ASSUMPTION_STATUS_ORDER.filter(k => c[k]).map(k => `${statusLabel(k)} ${num(c[k])}`).join(', ')}`;
  // 한 줄에: 훼손·약화가 있으면 그것만, 없으면 유지 수(확인 불가는 막대와 툴팁으로)
  const bad = ['BROKEN', 'WEAKENED'].filter(k => c[k]);
  const parts = bad.length ? bad : [c.HOLDS ? 'HOLDS' : 'UNVERIFIABLE'];
  return html`
    <div class="pf-c pf-c-asm" role="cell" title=${tip}>
      <${SegmentBar} segments=${segs} legend=${false} height=${6} />
      <div class="pf-asm-n">${parts.map(k => html`<span class=${'pf-asm-k tone-' + ASSUMPTION_STATUS[k].tone}><span class="dot"></span>${statusLabel(k)}<b class="num">${num(c[k])}</b></span>`)}</div>
    </div>`;
}

/** 표의 핵심 신호. 관찰대상·심층 점검 권고면 선정 논리와 어긋나는 신호(반대 측 반박에도 유지된 것이 먼저)를 고른다: 권고의 까닭을
 *  보여 줄 자리에 뒷받침·판단 보류 신호가 오지 않게. 서버(diligent/portfolio.py _top_signal)도 같은 규칙이고, 예전 서버가 준 값도 여기서 바로잡는다.
 *  어긋나는 신호가 없거나 유지 권고면 서버가 고른 신호. */
export function keySignal(latest) {
  const list = (Array.isArray(latest?.signals) ? latest.signals : []).filter(s => s && s.id);
  const top = latest?.top_signal || null;
  if ((latest?.recommendation === 'WATCH' || latest?.recommendation === 'REVIEW') && top?.direction !== 'CONTRADICTS') {
    const contra = list.filter(s => s.direction === 'CONTRADICTS');
    const pick = contra.find(s => s.redteam === 'UPHOLD') || contra[0];
    if (pick) return pick;
  }
  return top || list[0] || null;
}

/** 행 이름: 점검한 13F 제출 법인의 정식 이름(서버가 주면, EDGAR 의 대문자 표기는 읽기 좋게), 없으면 입력한 이름 */
export function rowName(row) {
  const legal = row?.mode !== 'fund' ? String(row?.legal_name || row?.latest?.legal_name || '').trim() : '';
  return legal ? issuerFull(legal) || legal : String(row?.manager || '').trim();
}

function SignalCell({ latest }) {
  const s = keySignal(latest);
  if (!s) return html`<div class="pf-c pf-c-sig" role="cell"><span class="pf-muted">남은 신호 없음</span></div>`;
  const rt = REDTEAM[s.redteam];
  const dir = s.direction && s.direction !== 'CONTRADICTS' ? DIRECTION[s.direction] : null;   // 어긋나는 신호가 아니면 그렇다고 적는다
  const text = cleanHeadline(s.headline) || '신호';
  const more = (latest.signals_total || 0) - 1;
  return html`
    <div class="pf-c pf-c-sig" role="cell">
      <p class="pf-sig-h" title=${text}>${text}</p>
      <p class="pf-sig-m">
        ${dir && html`<span class=${'pf-dir tone-' + dir.tone} title=${dir.label}><span class="dot"></span>${dir.short}</span>`}
        ${rt && html`<span class=${'pf-rt tone-' + rt.tone} title=${`반대 측 검증: ${rt.label}`}><${Icon} name="swords" size=${12} />${RT_SHORT[s.redteam] || rt.short}</span>`}
        ${more > 0 && html`<span class="pf-sig-more">신호 ${num(more)}건 더</span>`}
      </p>
    </div>`;
}

function RecentCell({ latest }) {
  return html`
    <div class="pf-c pf-c-recent" role="cell">
      <span class="pf-strong">${latest.period_new ? periodLabel(latest.period_new) : '분기 미상'}</span>
      <span class=${cx('pf-sub', latest.as_of && 'is-asof')}>${reviewWhen(latest)}</span>
    </div>`;
}

function ChangeCell({ row }) {
  const ch = row.change || {};
  const prev = row.previous;
  // 지난 점검이 있지만 선정 논리(또는 확정한 가정)가 달라 견주지 않았다(서버 change.basis = 'not_comparable', 변화 수에 세지 않는다)
  if (ch.basis === 'not_comparable') {
    const skipped = ch.skipped;
    const why = ch.reason === 'assumptions_changed' ? '확정한 가정이 다름' : '선정 논리가 다름';
    return html`<div class="pf-c pf-c-chg" role="cell" title=${ch.message || ''}><span class="pf-muted">비교하지 않음</span>
      ${skipped?.run_id ? html`<a class="pf-sub pf-prev" href=${runPath(skipped.run_id)} onClick=${stop} title=${`${ch.message || ''}. 지난 점검 열기(${reviewWhen(skipped)})`}>${why}</a>`
        : html`<span class="pf-sub">${why}</span>`}</div>`;
  }
  if (ch.first || !prev) {
    return html`<div class="pf-c pf-c-chg" role="cell"><span class="pf-muted">첫 점검</span><span class="pf-sub">비교할 지난 점검 없음</span></div>`;
  }
  const items = ch.assumptions || [];
  const rec = ch.recommendation || {};
  // 둘째 줄: 비교한 지난 점검으로 가는 링크. 권고가 바뀌었으면 그 변화를 적는다
  const prevLink = html`
    <a class="pf-sub pf-prev" href=${runPath(prev.run_id)} onClick=${stop} title=${`비교한 지난 점검 열기(${reviewWhen(prev)})`}>
      ${rec.changed && items.length ? `권고 ${RECOMMENDATION[rec.previous]?.label} → ${RECOMMENDATION[rec.current]?.label}` : `${reviewWhen(prev)} 대비`}</a>`;
  if (!items.length && !rec.changed) {
    return html`<div class="pf-c pf-c-chg" role="cell"><span class="pf-same"><${Icon} name="minus" size=${12} />변화 없음</span>${prevLink}</div>`;
  }
  const tip = [
    rec.changed && `권고: ${RECOMMENDATION[rec.previous]?.label || '없음'} → ${RECOMMENDATION[rec.current]?.label || '없음'}`,
    ...items.map(it => `${asmLabel(it)}: ${statusLabel(it.previous)} → ${statusLabel(it.current)}${it.note ? `\n  ${plain(it.note)}` : ''}`),
  ].filter(Boolean).join('\n');
  let main;
  if (items.length) {
    const it = items[0], v = changeVerb(it);
    main = html`<b class=${'pf-chg-verb tone-' + v.tone}>${v.text}</b><span class="pf-chg-label">${asmLabel(it)}</span>
      ${items.length > 1 && html`<span class="pf-chg-more">외 ${num(items.length - 1)}</span>`}`;
  } else {
    main = html`<b class=${'pf-chg-verb tone-' + (rec.direction === 'worse' ? 'bad' : 'good')}>권고 변경</b>
      <span class="pf-chg-label">${RECOMMENDATION[rec.previous]?.label} → ${RECOMMENDATION[rec.current]?.label}</span>`;
  }
  return html`
    <div class="pf-c pf-c-chg" role="cell" title=${tip}>
      <div class="pf-chg-main"><span class=${'pf-chg-dot tone-' + (DIR_TONE[ch.direction] || 'neutral')} aria-hidden="true"></span>${main}</div>
      ${prevLink}
    </div>`;
}

/** 펀드(N-PORT 공개 공시): 최근 공개 분기와 지난 점검 분기, 다음 공개 예정일(회계 분기말 + 60일, f.rule) */
function NportCell({ f }) {
  const rule = f.rule ? `\n규칙: ${f.rule}` : '';
  const checked = f.checked_at ? `\n확인: ${dateTime(f.checked_at)}${f.status === 'stale' ? ' (저장해 둔 공시 목록 기준)' : ''}` : '';
  if (f.status === 'unavailable') {
    return html`<div class="pf-c pf-c-fresh" role="cell" title=${`펀드는 13F가 아니라 N-PORT 공개 공시로 봅니다. 공시 목록은 잠시 뒤 다시 확인합니다.${rule}`}>
      <span class="pf-muted">N-PORT 기준</span><span class="pf-sub">공시 목록 확인 전</span></div>`;
  }
  const reviewed = f.reviewed_period ? `지난 점검: ${periodLabel(f.reviewed_period)}` : '';
  if (f.new_filing) {
    const first = f.newer_periods?.[0];
    const more = (f.newer_periods?.length || 1) - 1;
    return html`<div class="pf-c pf-c-fresh" role="cell" title=${`${reviewed} 뒤에 ${periodLabel(first)} N-PORT가 공개됐습니다${f.latest_filed ? `(${monthDay(f.latest_filed)} 제출)` : ''}. 다시 점검하면 최신 공시로 점검합니다.${rule}${checked}`}>
      <span class="pf-badge tone-info"><span class="dot"></span>새 N-PORT</span>
      <span class="pf-sub">${periodLabel(first)}${more > 0 ? ` 외 ${num(more)}개` : ''}</span></div>`;
  }
  if (f.overdue) {
    return html`<div class="pf-c pf-c-fresh" role="cell" title=${`${periodLabel(f.overdue.period)} N-PORT의 공개 기한(${monthDay(f.overdue.deadline)})이 지났는데 EDGAR에 공개분이 없습니다.${rule}${checked}`}>
      <span class="pf-badge tone-warn"><span class="dot"></span>공개 늦음</span>
      <span class="pf-sub">${periodLabel(f.overdue.period)} 미공개</span></div>`;
  }
  if (!f.latest_period) {
    return html`<div class="pf-c pf-c-fresh" role="cell" title=${`EDGAR에 이 펀드의 N-PORT 공개분이 없습니다.${rule}${checked}`}><span class="pf-muted">N-PORT 공시 없음</span></div>`;
  }
  const nd = f.next_due;
  return html`<div class="pf-c pf-c-fresh" role="cell" title=${`${reviewed}. EDGAR의 가장 최근 N-PORT 공개분도 ${periodLabel(f.latest_period)}입니다.${nd ? ` 다음 공개 예정일은 ${monthDay(nd.deadline)}(${periodLabel(nd.period)} 보고분)입니다.` : ''}${rule}${checked}`}>
    <span class="pf-ok"><${Icon} name="check" size=${13} />최신 N-PORT</span>
    <span class="pf-sub">${nd ? `다음 공개 ${shortDay(nd.deadline)}` : periodLabel(f.latest_period)}</span></div>`;
}

function FreshCell({ f }) {
  if (f === undefined) {
    return html`<div class="pf-c pf-c-fresh" role="cell" aria-label="최신 공시 확인 중"><${Skeleton} w=${58} h=${18} /><${Skeleton} w=${84} h=${11} /></div>`;
  }
  if (f?.kind === 'nport') return html`<${NportCell} f=${f} />`;
  const checked = f.checked_at ? `\n확인: ${dateTime(f.checked_at)}${f.status === 'stale' ? ' (저장해 둔 공시 목록 기준)' : ''}` : '';
  if (!f || f.status === 'unavailable') {
    return html`<div class="pf-c pf-c-fresh" role="cell" title="EDGAR 공시 목록을 가져오지 못했습니다. 잠시 뒤 다시 확인합니다.">
      <span class="pf-muted">확인하지 못함</span><span class="pf-sub">잠시 뒤 다시 확인</span></div>`;
  }
  const reviewed = f.reviewed_period ? `지난 점검: ${quarter(f.reviewed_period)}` : '';
  if (f.new_filing) {
    const first = f.newer_periods?.[0];
    const more = (f.newer_periods?.length || 1) - 1;
    const tip = `${reviewed} 뒤에 ${quarter(first)} 13F가 공시됐습니다${f.latest_filed ? `(${monthDay(f.latest_filed)} 제출)` : ''}. 다시 점검하면 최신 분기로 점검합니다.${checked}`;
    return html`<div class="pf-c pf-c-fresh" role="cell" title=${tip}>
      <span class="pf-badge tone-info"><span class="dot"></span>새 13F</span>
      <span class="pf-sub">${quarter(first)}${more > 0 ? ` 외 ${num(more)}개 분기` : ''}</span></div>`;
  }
  if (f.overdue) {
    const tip = `${quarter(f.overdue.period)} 13F 제출 기한(${monthDay(f.overdue.deadline)})이 지났는데 EDGAR에 보유내역이 없습니다.${checked}`;
    return html`<div class="pf-c pf-c-fresh" role="cell" title=${tip}>
      <span class="pf-badge tone-warn"><span class="dot"></span>기한 지남</span>
      <span class="pf-sub">${quarter(f.overdue.period)} 미제출</span></div>`;
  }
  if (!f.latest_period) {
    return html`<div class="pf-c pf-c-fresh" role="cell" title=${`EDGAR에 이 운용사의 13F 보유내역이 없습니다.${checked}`}>
      <span class="pf-muted">13F 공시 없음</span></div>`;
  }
  const nd = f.next_due;
  const tip = `${reviewed}. EDGAR의 가장 최근 13F도 ${quarter(f.latest_period)}입니다.${nd ? ` 다음 제출 기한은 ${monthDay(nd.deadline)}(${quarter(nd.period)})입니다.` : ''}${checked}`;
  return html`<div class="pf-c pf-c-fresh" role="cell" title=${tip}>
    <span class="pf-ok"><${Icon} name="check" size=${13} />최신</span>
    <span class="pf-sub">${nd ? `다음 기한 ${shortDay(nd.deadline)}` : quarter(f.latest_period)}</span></div>`;
}

function History({ row }) {
  const list = row.history || [];
  return html`
    <div class="pf-hist" role="row">
      <div class="pf-hist-in" role="cell">
        <p class="pf-hist-cap"><b>점검 이력</b><span>${row.reviews > list.length ? `${num(row.reviews)}회 중 최근 ${num(list.length)}회` : `${num(row.reviews)}회`} · 기준 시점이 늦은 순</span></p>
        <ol class="pf-hist-list">${list.map((h, i) => {
          const rec = RECOMMENDATION[h.recommendation];
          const segs = asmSegments(h.counts);
          return html`<li key=${h.run_id}>
            <a class="pf-hist-item" href=${runPath(h.run_id)}>
              <span class=${cx('pf-hist-when', h.as_of && 'is-asof')}>${reviewWhenLong(h)}
                ${i === 0 && html`<span class="pf-hist-tag">최근</span>`}
                ${h.run_id === row.previous?.run_id && html`<span class="pf-hist-tag is-prev">비교 대상</span>`}</span>
              <span class="pf-hist-period">${h.period_old && h.period_new ? `${periodRange(h.period_old, h.period_new)} 비교` : periodLabel(h.period_new)}</span>
              <span class="pf-hist-bar"><${SegmentBar} segments=${segs} legend=${false} height=${5} /></span>
              <span class="pf-hist-rec">${rec ? html`<${Chip} def=${rec} dot />` : html`<span class="pf-muted">권고 없음</span>`}</span>
              <${Icon} name="chevronRight" size=${14} class="pf-hist-go" />
            </a></li>`;
        })}</ol>
      </div>
    </div>`;
}

function Row({ row, f, job, selected, onSelect, open, onHistory, ctx }) {
  const busy = Boolean(job && ACTIVE_JOB.has(job.status));
  const openRun = e => {
    if (e.target.closest('a, button, input, label, select')) return;
    ctx.openRun(row.latest.run_id);
  };
  return html`
    <div class=${cx('pf-group', open && 'is-open')} role="rowgroup" id=${'pf-row-' + row.key}>
      <div class=${cx('pf-tr pf-row', selected && 'is-selected', busy && 'is-busy')} role="row" onClick=${openRun}>
        <div class="pf-c pf-c-cb" role="cell">
          <${Check} checked=${selected} disabled=${busy} onChange=${() => onSelect(row.key)} label=${`${rowName(row)} 고르기`}
            title=${busy ? '이미 다시 점검 대기열에 있습니다' : '다시 점검할 운용사로 고르기'} />
        </div>
        <${NameCell} row=${row} job=${job} open=${open} onHistory=${onHistory} />
        <${RecCell} latest=${row.latest} />
        <${AsmCell} latest=${row.latest} />
        <${SignalCell} latest=${row.latest} />
        <${RecentCell} latest=${row.latest} />
        <${ChangeCell} row=${row} />
        <${FreshCell} f=${f} />
      </div>
      ${open && html`<${History} row=${row} />`}
    </div>`;
}

/* ───────── 선택 띠·확인 창 ───────── */

function SelectionBar({ rows, policy, onClear, onRun }) {
  const est = rows.reduce((s, r) => s + (r.estimate_s || 0), 0);
  const allowed = policy?.allowed !== false;
  return html`
    <div class="pf-bar" role="region" aria-label="고른 운용사">
      <span class="pf-bar-n"><b class="num">${num(rows.length)}</b>곳 고름</span>
      <span class="pf-bar-info">${allowed
        ? html`<${Icon} name="clock" size=${14} />차례로 점검 · 예상 ${about(est)}`
        : html`<${Icon} name="info" size=${14} />${policy.reason}`}</span>
      <span class="pf-bar-actions">
        <button type="button" class="btn btn-ghost btn-sm" onClick=${onClear}>선택 해제</button>
        <button type="button" class="btn btn-primary btn-sm" disabled=${!allowed} onClick=${onRun} title=${allowed ? undefined : policy.reason}>
          <${Icon} name="refresh" size=${14} />다시 점검</button>
      </span>
    </div>`;
}

function ConfirmSheet({ rows, policy, canForce, onClose, onConfirm }) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);
  const [force, setForce] = useState(false);       // 공시가 바뀌지 않은 곳도 다시 점검(로컬 주소에서만 고를 수 있다)
  const primary = useRef(null);
  useEffect(() => { primary.current?.focus(); }, []);
  useEffect(() => {
    const onKey = e => { if (e.key === 'Escape' && !busy) onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [busy]);
  const total = rows.reduce((s, r) => s + (r.estimate_s || 0), 0);
  const confirmed = policy?.assumptions !== false;
  const go = async () => {
    setBusy(true); setErr(null);
    try { await onConfirm(canForce && force); } catch (e) {
      setErr(typeof e?.status === 'number' && e.message ? e.message : '대기열에 넣지 못했습니다. 잠시 뒤 다시 시도해 주십시오.');
      setBusy(false);
    }
  };
  return html`
    <div class="pf-sheet-backdrop" onClick=${() => { if (!busy) onClose(); }}>
      <div class="pf-sheet" role="dialog" aria-modal="true" aria-labelledby="pf-sheet-t" onClick=${stop}>
        <header class="pf-sheet-head">
          <span class="pf-sheet-icon" aria-hidden="true"><${Icon} name="refresh" size=${18} /></span>
          <div class="pf-sheet-titles">
            <h2 id="pf-sheet-t">${rows.some(isFund) ? `${num(rows.length)}곳을 다시 점검합니다` : `운용사 ${num(rows.length)}곳을 다시 점검합니다`}</h2>
            <p>운용사마다 최근 점검에서 확정한 입력을 그대로 써서, 가장 최근 공시로 다시 점검합니다.</p>
          </div>
          <button type="button" class="pf-sheet-x" onClick=${onClose} aria-label="닫기" disabled=${busy}><${Icon} name="x" /></button>
        </header>
        <div class="pf-sheet-body">
          <ul class="pf-reuse">
            <li><span class="pf-reuse-i"><${Icon} name="doc" size=${14} /></span><div><b>선정 논리와 위탁 가이드라인</b><p>최근 점검에 쓴 글과 한도를 그대로 씁니다.</p></div></li>
            ${confirmed ? html`
              <li><span class="pf-reuse-i"><${Icon} name="scale" size=${14} /></span><div><b>확정된 가정</b><p>최근 점검의 가정 목록으로 점검하고 가정 분해 단계를 건너뜁니다. 지난 점검과 같은 기준으로 견줄 수 있습니다.</p></div></li>` : html`
              <li><span class="pf-reuse-i"><${Icon} name="scale" size=${14} /></span><div><b>가정은 다시 나눕니다</b><p>이 서버는 확정된 가정을 다시 쓰지 못해, 선정 논리에서 가정을 새로 나눕니다.</p></div></li>`}
            <li><span class="pf-reuse-i"><${Icon} name="calendar" size=${14} /></span><div><b>가장 최근 공시까지</b><p>기준 시점 없이 오늘까지 SEC에 접수된 공시를 씁니다.</p></div></li>
            ${rows.some(isFund) && html`
              <li><span class="pf-reuse-i"><${Icon} name="layers" size=${14} /></span><div><b>펀드는 펀드 모드로</b><p>펀드·ETF는 N-PORT로 다시 점검합니다. 약속 문구를 투자설명서에서 읽었던 펀드는 지금의 투자설명서를 다시 읽습니다.</p></div></li>`}
            <li class=${cx(force && 'is-off')}><span class="pf-reuse-i"><${Icon} name="history" size=${14} /></span><div><b>공시가 그대로인 곳은 건너뜁니다</b><p>${force
              ? '이번에는 공시가 바뀌지 않은 곳도 모두 다시 점검합니다.'
              : `최근 점검 뒤 ${rows.some(isFund) ? '13F·N-PORT' : '13F'} 공시와 Form ADV 제출일이 바뀌지 않았으면 모델을 부르지 않고 지난 점검을 그대로 둡니다(변경 없음 · 지난 점검 유지).`}</p></div></li>
          </ul>
          ${canForce && html`
            <label class="pf-force">
              <span class="pf-check"><input type="checkbox" checked=${force} disabled=${busy} onChange=${e => setForce(e.currentTarget.checked)} />
                <span class="pf-check-box" aria-hidden="true"><${Icon} name="check" size=${12} /></span></span>
              <span class="pf-force-text"><b>공시가 바뀌지 않았어도 다시 점검</b><span>지시문이나 모델을 바꾼 뒤 결과를 새로 보려면 고릅니다. 이 서버에서만 보이는 선택입니다.</span></span>
            </label>`}
          <ol class="pf-sheet-list">${rows.map((r, i) => html`
            <li key=${r.key}>
              <span class="pf-sheet-n num">${i + 1}</span>
              <div class="pf-sheet-m"><b>${rowName(r)}</b>
                <span>${[confirmed && r.latest.assumptions ? `가정 ${num(r.latest.assumptions)}개` : null, reviewWhen(r.latest),
                  RECOMMENDATION[r.latest.recommendation]?.label].filter(Boolean).join(' · ')}</span></div>
              <span class="pf-sheet-est num">${about(r.estimate_s)}</span>
            </li>`)}</ol>
          <div class="pf-sheet-note">
            <${Icon} name="clock" size=${15} />
            <p>한 번에 한 곳씩 차례로 점검합니다. 다른 점검이 진행 중이면 그 점검이 끝난 뒤 시작합니다.
              모두 마치는 데 <b>${about(total)}</b> 걸릴 것으로 봅니다(운용사별 지난 점검에 걸린 시간 기준).</p>
          </div>
          ${err && html`<div class="notice tone-bad pf-sheet-err" role="alert"><${Icon} name="alert" /><div>${err}</div></div>`}
        </div>
        <footer class="pf-sheet-foot">
          <span class="pf-sheet-foot-note">진행 상황은 이 화면 위쪽에 나타납니다.</span>
          <button type="button" class="btn" onClick=${onClose} disabled=${busy}>취소</button>
          <button type="button" class="btn btn-primary" ref=${primary} onClick=${go} disabled=${busy || policy?.allowed === false}
            aria-busy=${busy ? 'true' : undefined}>${busy ? '대기열에 넣는 중' : `${num(rows.length)}곳 다시 점검`}</button>
        </footer>
      </div>
    </div>`;
}

/* ───────── 진행 패널 ───────── */

const JOB_ICON = { done: 'check', unchanged: 'history', failed: 'alert', cancelled: 'minus', interrupted: 'alert' };
const jobIcon = status => (status === 'running' ? html`<span class="pf-spin" aria-hidden="true"></span>`
  : JOB_ICON[status] ? html`<${Icon} name=${JOB_ICON[status]} size=${13} />` : html`<span class="pf-job-ring" aria-hidden="true"></span>`);

function JobRow({ j, policy, onCancel }) {
  const st = BATCH_STATUS[j.status] || BATCH_STATUS.queued;
  const rec = RECOMMENDATION[j.recommendation];
  const t0 = Date.parse(j.started_at), t1 = Date.parse(j.finished_at);
  let time = '';
  if (j.status === 'running' && t0) time = `${duration(Math.max(0, (Date.now() - t0) / 1000))} 경과`;
  else if (j.status === 'queued' && j.estimate_s) time = `예상 ${about(j.estimate_s)}`;
  else if (j.status === 'done' && t0 && t1) time = `${duration((t1 - t0) / 1000)} 걸림`;
  const link = !j.run_id ? null
    : j.status === 'running' ? { href: runPath(j.run_id, 'activity'), label: '진행 보기' }
      : j.status === 'done' ? { href: runPath(j.run_id), label: '결과 열기' }
        : j.status === 'unchanged' ? { href: runPath(j.run_id), label: '지난 점검 열기' }
          : j.status === 'failed' && j.run_status ? { href: runPath(j.run_id, 'activity'), label: '기록 보기' } : null;
  const why = j.error || (j.status !== 'queued' ? j.note : null);
  return html`
    <li class=${'pf-job is-' + j.status}>
      <span class=${'pf-job-icon tone-' + st.tone}>${jobIcon(j.status)}</span>
      <span class="pf-job-name">${j.manager || '이름 없는 운용사'}${j.target === 'fund' && html`<span class="pf-tag is-fund">펀드·ETF</span>`}${j.synthetic && html`<span class="pf-tag">가상</span>`}</span>
      <span class="pf-job-st">
        <span class=${'pf-job-label tone-' + st.tone}>${st.label}</span>
        ${rec && (j.status === 'done' || j.status === 'unchanged') && html`<${Chip} def=${rec} dot />`}
        ${why && html`<span class="pf-job-why" title=${why}>${why}</span>`}
      </span>
      <span class="pf-job-time num">${time}</span>
      <span class="pf-job-act">
        ${link && html`<a class="pf-job-link" href=${link.href}>${link.label}<${Icon} name="arrowRight" size=${13} /></a>`}
        ${j.status === 'queued' && policy?.allowed !== false && html`<button type="button" class="pf-job-cancel" onClick=${() => onCancel(j.id)}>취소</button>`}
      </span>
    </li>`;
}

function QueuePanel({ jobs, waiting, policy, onCancel, onDismiss }) {
  const active = jobs.some(j => ACTIVE_JOB.has(j.status));
  useTick(active);
  const finished = jobs.filter(j => FINISHED_JOB.has(j.status)).length;
  const queued = jobs.filter(j => j.status === 'queued');
  const running = jobs.find(j => j.status === 'running');
  const elapsed = running?.started_at ? (Date.now() - Date.parse(running.started_at)) / 1000 : 0;
  const remain = queued.reduce((s, j) => s + (j.estimate_s || 0), 0) + (running ? Math.max(30, (running.estimate_s || 0) - elapsed) : 0);
  const count = status => jobs.filter(j => j.status === status).length;
  const failed = count('failed') + count('interrupted');
  const done = count('done');
  const unchanged = count('unchanged');
  const tone = active ? 'info' : failed ? 'warn' : 'good';
  return html`
    <section class=${cx('card pf-queue', active && 'is-active')} aria-label="일괄 점검 진행 상황">
      <header class="pf-queue-head">
        <span class=${'pf-queue-icon tone-' + tone} aria-hidden="true">${active ? html`<span class="pf-spin"></span>` : html`<${Icon} name=${failed ? 'alert' : 'check'} size=${16} />`}</span>
        <div class="pf-queue-titles" aria-live="polite">
          <h2>${active ? '일괄 점검 진행 중' : '일괄 점검을 마쳤습니다'}</h2>
          <p class="num">${[`${num(jobs.length)}곳 중 ${num(finished)}곳 끝남`, active && remain > 0 && `남은 시간 ${about(remain)}`,
            !active && (done > 0 || !unchanged) && `완료 ${num(done)}곳`, unchanged > 0 && `변경 없음 ${num(unchanged)}곳`,
            !active && count('failed') && `실패 ${num(count('failed'))}곳`,
            !active && count('interrupted') && `중단 ${num(count('interrupted'))}곳`,
            !active && count('cancelled') && `취소 ${num(count('cancelled'))}곳`].filter(Boolean)
            .map((t, i) => html`${i > 0 && ' · '}<span class="nowrap">${t}</span>`)}</p>
        </div>
        <div class="pf-queue-actions">
          ${queued.length > 0 && policy?.allowed !== false && html`<button type="button" class="btn btn-sm" onClick=${() => onCancel()}>대기 중인 ${num(queued.length)}곳 취소</button>`}
          ${!active && html`<button type="button" class="btn btn-ghost btn-sm" onClick=${onDismiss}>닫기</button>`}
        </div>
      </header>
      <div class="pf-queue-track" aria-hidden="true">${jobs.map(j => html`<span key=${j.id} class=${'pf-queue-seg is-' + j.status}></span>`)}</div>
      ${waiting && html`<p class="pf-queue-wait"><${Icon} name="clock" size=${14} />진행 중인 다른 점검${waiting.manager ? `(${waiting.manager})` : ''}이 끝나면 시작합니다.</p>`}
      <ol class="pf-jobs">${jobs.map(j => html`<${JobRow} key=${j.id} j=${j} policy=${policy} onCancel=${onCancel} />`)}</ol>
    </section>`;
}

/* ───────── 불러오는 중·빈 화면 ───────── */

const LoadingView = () => html`
  <div class="pf-loading" aria-busy="true" aria-label="운용사 현황을 불러오는 중">
    <div class="card pf-stats">${[0, 1, 2, 3, 4].map(i => html`
      <div class="pf-stat" key=${i}><${Skeleton} w=${88} h=${12} /><${Skeleton} w=${i === 1 ? 180 : 58} h=${i === 1 ? 8 : 26} /><${Skeleton} w=${i === 1 ? 210 : 112} h=${11} /></div>`)}
    </div>
    <div class="pf-table">
      <div class="pf-tr pf-thead"><div class="pf-c"></div></div>
      ${[0, 1, 2, 3, 4].map(i => html`
        <div class="pf-tr pf-row is-skel" key=${i}>
          <div class="pf-c pf-c-cb"><${Skeleton} w=${16} h=${16} /></div>
          <div class="pf-c pf-c-name"><${Skeleton} w=${150} h=${14} /><${Skeleton} w=${60} h=${11} /></div>
          <div class="pf-c pf-c-rec"><${Skeleton} w=${72} h=${22} /></div>
          <div class="pf-c pf-c-asm"><${Skeleton} w=${96} h=${6} /><${Skeleton} w=${80} h=${11} /></div>
          <div class="pf-c pf-c-sig"><${Skeleton} w="90%" h=${13} /><${Skeleton} w=${90} h=${11} /></div>
          <div class="pf-c pf-c-recent"><${Skeleton} w=${80} h=${13} /><${Skeleton} w=${64} h=${11} /></div>
          <div class="pf-c pf-c-chg"><${Skeleton} w=${120} h=${13} /><${Skeleton} w=${90} h=${11} /></div>
          <div class="pf-c pf-c-fresh"><${Skeleton} w=${56} h=${18} /><${Skeleton} w=${70} h=${11} /></div>
        </div>`)}
    </div>
  </div>`;

const EmptyView = () => html`
  <div class="card pf-empty">
    <span class="pf-empty-icon"><${Icon} name="building" size=${22} /></span>
    <h2>아직 점검한 운용사가 없습니다</h2>
    <p>운용사를 한 곳 점검하면 최근 점검의 권고와 가정 상태, 지난 점검 대비 변화, 새 13F 공시 여부가 이 화면에 모입니다.</p>
    <a class="btn btn-primary" href="#/new"><${Icon} name="plus" />새 점검 시작</a>
  </div>`;

/* ───────── 화면 ───────── */

export function Portfolio({ ctx }) {
  const [data, setData] = useState(memo.data);
  const [error, setError] = useState(null);
  const [batch, setBatch] = useState(null);
  const [sel, setSel] = useState(() => new Set());
  const [filter, setFilterState] = useState({ rec: 'all', only: null });
  const [q, setQ] = useState('');
  const [sort, setSort] = useState('severity');
  const [withSynth, setWithSynth] = useState(false);
  const [sheet, setSheet] = useState(false);
  const [openKey, setOpenKey] = useState(null);
  const [dismissed, setDismissed] = useState(readDismissed);
  const setFilter = patch => setFilterState(f => ({ ...f, ...patch }));
  // 주소가 가리킨 운용사(#/portfolio?history=<실행 번호>, 소개 화면의 '처음이라면' 링크): 그 실행이 속한 줄의 점검 이력을 펼치고
  // 그 줄을 화면에 올려 잠깐 짚어 준다. 표를 받은 뒤 한 번만 한다(그 뒤에는 보는 사람이 접고 펼친다).
  const wantHistory = ctx.route?.history || null;
  const shownHistory = useRef(null);
  useEffect(() => {
    if (!wantHistory || !data || shownHistory.current === wantHistory) return;
    shownHistory.current = wantHistory;
    const row = (data.managers || []).find(r => r.latest?.run_id === wantHistory || (r.history || []).some(h => h.run_id === wantHistory));
    if (!row) return;
    if (row.synthetic) setWithSynth(true);
    setFilterState({ rec: 'all', only: null });
    setQ('');
    setOpenKey(row.key);
    setTimeout(() => {                                   // 펼친 줄이 그려진 뒤(표를 다시 받아 그려도 그대로 간다)
      const el = document.getElementById('pf-row-' + row.key);
      if (!el) return;
      el.scrollIntoView({ block: 'start', behavior: 'auto' });
      el.classList.remove('is-flash'); void el.offsetWidth; el.classList.add('is-flash');
      setTimeout(() => el.classList.remove('is-flash'), 1900);
    }, 80);
  }, [wantHistory, data]);

  const load = useCallback(() => api.getPortfolio()
    .then(d => { memo.data = d; setData(d); setError(null); })
    .catch(e => setError(typeof e?.status === 'number' && e.status !== 404 && e.message ? e.message : '운용사 현황을 불러오지 못했습니다. 잠시 뒤 다시 시도해 주십시오.')), []);
  const loadBatch = useCallback(() => api.listBatch().then(s => { setBatch(s); return s; }).catch(() => null), []);
  useEffect(() => { loadBatch(); }, []);

  // 점검이 끝나 실행 목록이 바뀌면 표를 다시 받는다(처음 그릴 때도 한 번)
  const runsSig = (ctx.runs || []).filter(r => r.status !== 'running').map(r => r.run_id).join();
  useEffect(() => { load(); }, [runsSig]);

  // 일괄 점검이 진행 중이면 상태를 다시 받고, 점검이 시작·끝나면 표와 사이드바를 새로 고친다
  const jobs = batch?.jobs || [];
  const jobsActive = jobs.some(j => ACTIVE_JOB.has(j.status));
  useEffect(() => {
    if (!jobsActive) return undefined;
    const t = setInterval(loadBatch, POLL_MS);
    return () => clearInterval(t);
  }, [jobsActive]);
  const jobSig = jobs.map(j => `${j.id}:${j.status}`).join();
  const prevSig = useRef(null);
  useEffect(() => {
    if (prevSig.current != null && prevSig.current !== jobSig) { load(); ctx.refreshRuns(); }
    prevSig.current = jobSig;
  }, [jobSig]);

  const all = data?.managers || [];
  const real = all.filter(r => !r.synthetic);
  const hasFunds = all.some(isFund);
  const synthCount = all.length - real.length;
  const synthIncluded = withSynth || !real.length;
  const scoped = synthIncluded ? all : real;
  const fresh = useFreshness(data ? all : null);
  const policy = batch?.batch || data?.batch || null;
  const jobByKey = useMemo(() => {
    const m = new Map();
    for (const j of jobs) if (ACTIVE_JOB.has(j.status)) m.set(j.key, j);
    return m;
  }, [jobSig]);
  const busyKeys = useMemo(() => new Set(jobByKey.keys()), [jobByKey]);

  const rows = useMemo(() => {
    let out = scoped;
    if (filter.rec !== 'all') out = out.filter(r => r.latest.recommendation === filter.rec);
    if (filter.only === 'changed') out = out.filter(r => r.change?.changed);
    if (filter.only === 'fresh') out = out.filter(r => fresh[r.key]?.new_filing);
    const s = q.trim().toLowerCase();
    if (s) out = out.filter(r => r.manager.toLowerCase().includes(s) || rowName(r).toLowerCase().includes(s) || String(r.cik || '').includes(s)
      || String(r.series_id || '').toLowerCase().includes(s) || String(r.fund?.ticker || '').toLowerCase().includes(s));
    return sortRows(out, sort);
  }, [scoped, filter, q, sort, fresh]);

  const selected = all.filter(r => sel.has(r.key) && !busyKeys.has(r.key));
  const freshPickable = scoped.filter(r => fresh[r.key]?.new_filing && !busyKeys.has(r.key));
  const toggle = key => setSel(s => { const n = new Set(s); if (n.has(key)) n.delete(key); else n.add(key); return n; });
  const toggleAll = () => setSel(s => {
    const pickable = rows.filter(r => !busyKeys.has(r.key));
    const allOn = pickable.length && pickable.every(r => s.has(r.key));
    const n = new Set(s);
    pickable.forEach(r => (allOn ? n.delete(r.key) : n.add(r.key)));
    return n;
  });
  const clearFilters = () => { setFilterState({ rec: 'all', only: null }); setQ(''); };

  const start = async force => {
    const res = await api.startBatch(selected.map(r => r.key), { force: Boolean(force) });
    setBatch(res);
    setSel(new Set());
    setSheet(false);
    const n = res.created?.length || 0;
    ctx.notify(n ? `운용사 ${num(n)}곳을 다시 점검 대기열에 넣었습니다` : '고른 운용사는 이미 대기열에 있습니다', n ? 'good' : 'neutral');
    window.scrollTo({ top: 0, behavior: 'smooth' });
  };
  const cancel = id => api.cancelBatch(id).then(setBatch)
    .catch(e => ctx.notify(typeof e?.status === 'number' && e.message ? e.message : '취소하지 못했습니다. 잠시 뒤 다시 시도해 주십시오.', 'bad'));
  const shownJobs = visibleJobs(jobs, dismissed);
  const dismiss = () => { const id = jobs[jobs.length - 1]?.batch_id || ''; writeDismissed(id); setDismissed(id); };

  return html`
    <div class=${cx('page pf-page', selected.length > 0 && 'has-bar')}>
      <header class="pf-head">
        <div class="pf-head-text">
          <p class="eyebrow">정기 점검</p>
          <h1 class="pf-title">운용사 현황</h1>
          <p class="pf-lede">${hasFunds ? '점검한 운용사와 펀드의 최근 점검을 한 표로 봅니다. 13F나 N-PORT가 새로 공시되면 여러 곳을 골라 확정된 가정으로 한 번에 다시 점검합니다.'
            : '점검한 운용사의 최근 점검을 한 표로 봅니다. 13F가 새로 공시되면 여러 운용사를 골라 확정된 가정으로 한 번에 다시 점검합니다.'}</p>
        </div>
        ${freshPickable.length > 0 && html`
          <div class="pf-head-actions">
            <button type="button" class="btn" onClick=${() => setSel(new Set(freshPickable.map(r => r.key)))} title="지난 점검 뒤에 새 공시가 나온 곳을 모두 고릅니다">
              <${Icon} name="refresh" size=${15} />${freshPickable.some(isFund) ? `새 공시 ${num(freshPickable.length)}곳 고르기` : `새 13F 운용사 ${num(freshPickable.length)}곳 고르기`}</button>
          </div>`}
      </header>

      <div class="pf-body">
        ${shownJobs.length > 0 && html`<${QueuePanel} jobs=${shownJobs} waiting=${batch?.waiting_for} policy=${policy} onCancel=${cancel} onDismiss=${dismiss} />`}
        ${error && !data ? html`
          <div class="notice tone-bad pf-error" role="alert"><${Icon} name="alert" />
            <div><p>${error}</p><button type="button" class="btn btn-sm" onClick=${load}>다시 불러오기</button></div></div>`
          : !data ? html`<${LoadingView} />`
          : !all.length ? html`<${EmptyView} />`
          : html`
            <${Summary} rows=${scoped} fresh=${fresh} schedule=${data.schedule} filter=${filter} setFilter=${setFilter} synthIncluded=${synthIncluded} />
            <${Toolbar} rows=${scoped} filter=${filter} setFilter=${setFilter} q=${q} setQ=${setQ} sort=${sort} setSort=${setSort}
              synthCount=${real.length ? synthCount : 0} withSynth=${withSynth} setWithSynth=${setWithSynth} />
            <div class="pf-table" role="table" aria-label="운용사별 최근 점검">
              <${Head} rows=${rows} sel=${sel} busyKeys=${busyKeys} onAll=${toggleAll} />
              ${rows.length ? rows.map(r => html`<${Row} key=${r.key} row=${r} f=${fresh[r.key]} job=${jobByKey.get(r.key)} ctx=${ctx}
                  selected=${sel.has(r.key) && !busyKeys.has(r.key)} onSelect=${toggle}
                  open=${openKey === r.key} onHistory=${() => setOpenKey(k => (k === r.key ? null : r.key))} />`)
                : html`<div class="pf-none" role="row"><div role="cell">
                    <${Icon} name="search" size=${18} /><b>조건에 맞는 운용사가 없습니다</b>
                    <button type="button" class="btn btn-sm" onClick=${clearFilters}>조건 지우기</button></div></div>`}
            </div>
            <p class="pf-foot"><${Icon} name="info" size=${13} />${hasFunds
              ? '운용사 줄의 권고와 신호는 운용사의 모든 계좌를 합친 13F 기준이고, 펀드 줄은 그 펀드 한 개의 N-PORT 기준입니다. 위탁 계좌 기준은 수탁 자료로 확인합니다.'
              : '권고와 신호는 운용사의 모든 계좌를 합친 13F 기준입니다. 위탁 계좌 기준은 수탁 자료로 확인합니다.'}</p>`}
      </div>

      ${selected.length > 0 && html`<${SelectionBar} rows=${selected} policy=${policy} onClear=${() => setSel(new Set())} onRun=${() => setSheet(true)} />`}
      ${sheet && selected.length > 0 && html`<${ConfirmSheet} rows=${selected} policy=${policy} canForce=${ctx.local && policy?.allowed !== false}
        onClose=${() => setSheet(false)} onConfirm=${start} />`}
    </div>`;
}
