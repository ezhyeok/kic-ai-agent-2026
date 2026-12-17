// 새 점검 화면(#/new). 운용사를 찾아 고르고 선정 논리를 받아 점검을 시작한다.
// - 운용사: SEC EDGAR·IAPD 후보를 찾는 콤보박스(newrun-picker.js). 고르면 CIK·CRD도 함께 보낸다(manager_cik, manager_crd).
// - 선정 논리: 작성 도우미(newrun-helper.js)가 선정 메모 형식의 템플릿과 공시로 본 현재 특징을 준다. 실제 이유는 담당자의 선정 문서에서 온다.
// - 점검 대상: 위탁운용사(13F·Form ADV) 또는 펀드·ETF 한 개(N-PORT·투자설명서·N-CEN). 펀드는 newrun-fund.js 콤보박스로 고르고,
//   선정 논리를 비워 두면 서버가 투자설명서의 투자목적·주요 투자전략을 약속으로 쓴다(#/new/fund 로 바로 열 수 있다).
// - 위탁 계좌(파일): 13F 대신 담당자가 올린 계좌 보유내역 CSV 로 점검한다(newrun-holdings.js 가 올리고 검증 결과를 보인다).
//   운용사는 고르지 않아도 된다. 고르면(CRD 가 있는 등록 투자자문사) 운용사 단위 자료를 SEC 에서 함께 읽는다.
//   서버에는 운용사 점검과 같은 요청에 holdings_token 을 실어 보낸다. 이 점검은 점검 기록 목록에 나오지 않는다.
// 주소에 ?dev=1 이 있을 때만 개발용 가상 데이터를 고를 수 있다(기본은 SEC 실데이터).
// 공개 주소(GET /api/limits 의 public)에서는 시작 단추 아래에 '오늘 남은 실행 n회'를 보이고, 서버가 접근 코드를 요구하면
// (code_required) 접근 코드 칸을 둔다. 시작이 거절되면(429 실행 수·진행 중, 403 접근 코드) 다음에 할 일과 저장된 결과 링크를 보인다.
import { html, cx, useState, useEffect, useRef, useCallback } from '../lib.js';
import { Icon, Segmented } from '../ui.js';
import { PHASES, STAGES, agentName } from '../labels.js';
import { num, quarter } from '../format.js';
import { DEMO_THESIS, runsLeft, startFailure } from '../wording.js';
import { runPath } from '../routes.js';
import * as api from '../api.js';
import { pickShowcase } from './home.js';
import { ManagerPicker, SelectedLine, managerName, sameName, statusLine, freshFor } from './newrun-picker.js';
import { ThesisHelper } from './newrun-helper.js';
import { FundPicker, FundSelectedLine, fundName, fundTarget } from './newrun-fund.js';
import { HoldingsPanel, EMPTY_UPLOAD, uploadReady, uploadGone, periodsUntil, sendHoldings, uploadFailure,
         myAccountRuns, rememberAccountRun } from './newrun-holdings.js';

const DEV = new URLSearchParams(location.search).get('dev') === '1';

/** 예시. 선정 논리는 시연용 가상 글이다(실제 선정 사유가 아니다). */
const PRESETS = {
  akre: {
    button: '예시로 채우기', source: 'sec', manager: 'Akre Capital Management', limit: '20', noOptions: true,
    pick: { key: 'cik:1112520', cik: 1112520, crd: 109242, name: 'AKRE CAPITAL MANAGEMENT LLC', status: 'ready', selectable: true },
    summary: 'Akre Capital Management의 시연용 가상 선정 논리를 채웁니다.',
    notice: '시연용 가상 선정 논리를 채웠습니다. 조사는 실제 SEC 공시로 하지만, 이 선정 이유는 설명을 위해 지어낸 것이며 해당 운용사에 대한 실제 평가가 아닙니다.',
    thesis: DEMO_THESIS,
  },
  sample: {
    button: '가상 데이터 예시', source: 'fixture', manager: 'Sample Value Partners', limit: '10', noOptions: true,
    notice: '개발용 가상 운용사와 가상 선정 논리를 채웠습니다. 실존 운용사·종목과 무관하며, 데이터도 가상 데이터로 바꿨습니다.',
    thesis: `샘플 밸류 파트너스는 미국 대형 가치주 위탁운용사로 선정되었다. 선정 사유는 다음과 같다.
(1) 40~60개 종목에 집중 투자하는 확신형 포트폴리오
(2) 연 회전율 30% 이하의 장기 보유 철학
(3) 운용 규모가 안정적이어서 자금 유출에 따른 강제 매도 위험이 낮음
(4) 레버리지나 파생상품을 쓰지 않는 단순한 롱온리 운용
(5) 규제·법률 이슈가 없는 깨끗한 이력
(6) 창업자 겸 CIO가 직접 운용하는 안정적인 운용 인력`,
  },
};

/** 위탁 계좌(파일) 예시: 저장소의 시연용 예시 파일(가상 계좌)과 그 계좌의 가상 선정 논리. 숫자는 예시 파일에서 확인할 수 있는 약속으로 골랐다. */
export const ACCOUNT_PRESET = {
  limit: '20', noOptions: true,
  summary: '시연용 가상 계좌의 예시 파일과 가상 선정 논리를 채웁니다.',
  notice: '시연용 예시 파일과 가상 선정 논리를 채웠습니다. 지어낸 가상 계좌이며 실제 계좌나 실제 운용사에 대한 평가가 아닙니다.',
  thesis: `시연용 가상 계좌 A는 미국 대형주 위탁 계좌이다. 선정 당시 운용사가 약속한 내용은 다음과 같다.
(1) 30~40개 종목으로 분산한 포트폴리오
(2) 단일 종목 비중 20% 이내
(3) 분기 회전율 15% 이하의 장기 보유
(4) 옵션을 쓰지 않는 롱온리 운용
(5) 상위 10개 종목 비중 65% 이하`,
};

/** 위탁 가이드라인 자주 쓰는 조건 */
const MANDATE_PRESETS = [
  { key: 'focus', label: '집중형', desc: '단일 종목 20% · 옵션 금지', limit: '20', noOptions: true },
  { key: 'spread', label: '분산형', desc: '단일 종목 10% · 옵션 금지', limit: '10', noOptions: true },
  { key: 'none', label: '제한 없음', desc: '한도를 두지 않음', limit: '', noOptions: false },
];

const EMPTY = { mode: 'manager', manager: '', fund: '', thesis: '', limit: '', noOptions: false, asOf: '', source: 'sec' };
/** 펀드·ETF 모드 예시: 티커만 채운다(선정 논리는 비워 두면 투자설명서의 문구를 쓴다) */
const FUND_PRESET = { fund: 'ARKK', summary: 'ARK Innovation ETF(ARKK)를 채웁니다. 선정 논리를 비워 두면 투자설명서의 투자목적·전략으로 점검합니다.' };
/** 목록에서 고르지 않고 적은 펀드: 티커, 시리즈 ID(S…), 클래스 ID(C…)만 받는다(이름만으로는 펀드를 특정할 수 없다) */
const FUND_ID = /^(?:[A-Za-z][A-Za-z.]{0,5}|[Ss]\d{9}|[Cc]\d{9})$/;
const EMPTY_HELPER = { open: false, tpl: 'growth', values: {}, filled: [] };
let draft = null;   // 다른 화면에 다녀와도 쓰던 내용이 남는다(새로고침하면 사라진다)

const pad2 = n => String(n).padStart(2, '0');
const todayIso = () => { const d = new Date(); return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`; };
/** 숫자만 치면 2025-08-15 꼴로 맞춘다 */
const asDate = v => { const d = v.replace(/\D/g, '').slice(0, 8); return d.slice(0, 4) + (d.length > 4 ? '-' + d.slice(4, 6) : '') + (d.length > 6 ? '-' + d.slice(6, 8) : ''); };
function validDate(v) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(v);
  if (!m) return false;
  const d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  return d.getFullYear() === Number(m[1]) && d.getMonth() === Number(m[2]) - 1 && d.getDate() === Number(m[3]);
}
const asPercent = v => { const t = v.replace(/[^\d.]/g, ''); const i = t.indexOf('.'); return i < 0 ? t.slice(0, 3) : t.slice(0, i + 1) + t.slice(i + 1).replace(/\./g, '').slice(0, 2); };

const THESIS_MIN = 20;
/** 선정 논리로 점검을 시작할 수 없는 까닭(괜찮으면 null): 20자 미만이거나, 같은 글자만 되풀이한 글("아아아…", "테스트 테스트 …") */
export function thesisProblem(text) {
  const t = String(text || '').trim();
  if (t.length < THESIS_MIN) return `고른 이유를 ${THESIS_MIN}자 이상 적어 주십시오(지금 ${t.length}자).`;
  if (new Set(t.replace(/[\s\p{P}\p{S}\d]/gu, '')).size < 6) return '같은 글자를 되풀이한 글로는 점검할 수 없습니다. 고른 이유를 문장으로 적어 주십시오.';
  return null;
}

/** 목록에서 고르지 않고 적은 이름을 서버가 어떻게 정할지(GET /api/managers/search 의 resolution, diligent/resolve.py):
 *  resolved(최근 13F 제출 법인 하나 → 고른 것처럼 보낸다) | ambiguous(여럿 → 담당자가 고른다) | none(시작하지 않는다) | pending.
 *  묻지 못하면 null(그때는 서버가 시작할 때 같은 규칙으로 다시 확인한다: 여럿이면 409, 없으면 422) */
async function resolveTyped(q, lastRes) {
  if (lastRes?.resolution && freshFor(lastRes, q) && lastRes.resolution.status !== 'pending') return lastRes.resolution;
  try { return (await api.searchManagers(q))?.resolution || null; } catch { return null; }
}
const PENDING_TRIES = 6, PENDING_MS = 1200;   // 서버가 운용사 목록을 준비하는 중(pending)이면 이만큼 다시 묻고, 그래도 준비 중이면 시작하지 않는다
const sleep = ms => new Promise(r => setTimeout(r, ms));

/** 자동완성 목록이 영문이 아닌 이름에 보이는 문장(newrun-picker.js, diligent/resolve.py 의 ENGLISH)과 같다 */
export const ENGLISH_ONLY = '영문 이름으로 찾아 주십시오. SEC 공시는 영문 이름만 씁니다.';
const notFound = q => `‘${q}’ 이름과 맞는 최근 13F 제출 법인을 찾지 못했습니다. 영문 법인명의 앞부분으로 찾아 목록에서 골라 주십시오. 예: Dodge & Cox → dodge`;

/** 목록에서 고르지 않고 이름만 적었을 때 점검을 시작할 수 없는 까닭(괜찮으면 null): 영문 글자가 없는 이름(예: '브리지워터'), 지금 적은
 *  이름으로 받은 resolution 이 none(맞는 최근 13F 제출 법인이 없다). 여럿(ambiguous)·확인 중(pending)은 시작할 때 고르게 하거나 기다린다. */
export function typedNameProblem(text, lastRes) {
  const q = String(text || '').trim();
  if (!q) return null;
  const r = freshFor(lastRes, q) ? lastRes?.resolution : null;
  // 한글 이름: 널리 쓰는 이름으로 법인을 찾았으면(예: 국민연금) 그대로 두고, 못 찾았으면 영문 이름을 청한다
  if (!/[A-Za-z]/.test(q)) return r && (r.status === 'resolved' || r.status === 'ambiguous') ? null : `${ENGLISH_ONLY} 예: Bridgewater, Dodge & Cox`;
  // 맞는 법인은 있으나 13F 보유내역을 내지 않는 경우(예: 13F 통지만 내는 법인)는 서버가 준 까닭을 그대로 보인다
  if (r?.status === 'none') return r.reason && r.message ? r.message : notFound(q);
  return null;
}
/** 고를 후보 한 줄의 사실: 13F 건수·최근 분기, IAPD 등록 */
const choiceFacts = c => [c.filings_13f > 0 ? `13F ${num(c.filings_13f)}건` : '최근 13F 제출 법인',
  c.latest_13f_period && `최근 ${quarter(c.latest_13f_period)}`, c.crd && 'SEC 등록 투자자문사'].filter(Boolean);

/** 이름만 적고 고르지 않았는데, 그 이름이 13F 보유내역이 없는 법인과 같으면 그 후보 */
function blockedBy(text, sel, lastRes) {
  if (sel || !text.trim()) return null;
  return (lastRes?.candidates || []).find(c => !c.selectable && c.status !== 'pending' && (sameName(managerName(c), text) || sameName(c.name, text))) || null;
}

export function validate(f, sel, lastRes, fsel = null, up = null) {
  const e = {};
  const manager = f.manager.trim(), thesis = f.thesis.trim(), limit = f.limit.trim(), asOf = f.asOf.trim();
  if (f.mode === 'account') {                               // 위탁 계좌(파일): 파일과 선정 논리는 필수, 운용사는 선택(고르면 CRD 가 있어야 한다)
    if (up?.status === 'loading') e.file = '파일을 확인하고 있습니다. 확인이 끝나면 시작할 수 있습니다.';
    else if (up?.status === 'error') e.file = '올린 파일에 고칠 곳이 있습니다. 고친 파일을 다시 올려 주십시오.';
    else if (up?.status === 'ok' && !uploadReady(up)) e.file = '파일을 올린 지 30분이 지났습니다. 파일을 다시 올려 주십시오.';
    else if (!uploadReady(up)) e.file = '계좌 보유내역 파일을 올려 주십시오. 예시 파일로 해 볼 수도 있습니다.';
    if (manager && !sel) e.manager = '등록 운용사는 목록에서 골라 주십시오. 고르지 않으려면 칸을 비워 두십시오.';
    else if (sel && !sel.crd) e.manager = 'SEC 등록 투자자문사 번호(CRD)가 없는 법인입니다. 다른 법인을 고르거나 칸을 비워 두십시오.';
    if (!thesis) e.thesis = '선정 논리를 적어 주십시오.';
    else if (thesisProblem(thesis)) e.thesis = thesis.length < THESIS_MIN ? `${thesisProblem(thesis)} 한두 문장이면 됩니다.` : thesisProblem(thesis);
    if (limit && !(Number(limit) > 0 && Number(limit) <= 100)) e.limit = '0보다 크고 100 이하인 숫자로 적어 주십시오.';
    if (asOf && !validDate(asOf)) e.asOf = '2025-08-15처럼 연-월-일로 적어 주십시오.';
    else if (asOf && asOf > todayIso()) e.asOf = '오늘보다 뒤의 날짜는 쓸 수 없습니다.';
    else if (asOf && up?.status === 'ok' && periodsUntil(up.file, asOf) < 2) {
      e.asOf = `이 날짜까지의 기준일이 두 개 이상 있어야 합니다. 파일의 기준일: ${(up.file?.periods || []).map(p => p.period).join(', ')}`;
    }
    return e;
  }
  if (f.mode === 'fund') {                                  // 펀드·ETF: 펀드는 필수, 선정 논리·가이드라인은 선택
    const fund = (f.fund || '').trim();
    if (!fund) e.fund = '펀드를 찾아 고르거나 티커·시리즈 ID를 적어 주십시오.';
    else if (!fsel && !FUND_ID.test(fund)) e.fund = '목록에서 펀드를 고르거나 티커(예: ARKK)나 시리즈 ID(예: S000042977)를 적어 주십시오.';
    if (thesis && thesisProblem(thesis)) e.thesis = `${thesisProblem(thesis)} 비워 두면 투자설명서의 문구를 씁니다.`;
    if (asOf && !validDate(asOf)) e.asOf = '2025-08-15처럼 연-월-일로 적어 주십시오.';
    else if (asOf && asOf > todayIso()) e.asOf = '오늘보다 뒤의 날짜는 쓸 수 없습니다.';
    return e;
  }
  const blocked = blockedBy(f.manager, sel, lastRes);
  const typed = !sel && !(DEV && f.source === 'fixture') ? typedNameProblem(manager, lastRes) : null;   // 가상 데이터는 찾지 않는다
  if (!manager) e.manager = '운용사를 찾아 고르거나 영문 이름을 적어 주십시오.';
  else if (manager.length < 2) e.manager = '운용사 이름을 두 글자 이상 적어 주십시오.';
  else if (blocked) e.manager = `${managerName(blocked)}: ${statusLine(blocked)}. 목록에서 13F를 내는 운용사를 고르십시오.`;
  else if (typed) e.manager = typed;
  if (!thesis) e.thesis = "선정 논리를 적어 주십시오. 선정 문서가 없으면 이 칸 오른쪽의 '작성 도우미'로 초안을 만들 수 있습니다.";
  else if (thesisProblem(thesis)) e.thesis = thesis.length < THESIS_MIN ? `${thesisProblem(thesis)} 한두 문장이면 됩니다.` : thesisProblem(thesis);
  if (limit && !(Number(limit) > 0 && Number(limit) <= 100)) e.limit = '0보다 크고 100 이하인 숫자로 적어 주십시오.';
  if (asOf && !validDate(asOf)) e.asOf = '2025-08-15처럼 연-월-일로 적어 주십시오.';
  else if (asOf && asOf > todayIso()) e.asOf = '오늘보다 뒤의 날짜는 쓸 수 없습니다.';
  return e;
}

export function toPayload(f, sel, fsel = null, up = null) {
  if (f.mode === 'account') {                               // 운용사 점검과 같은 요청에 올린 파일의 토큰을 싣는다(13F 를 읽지 않는다)
    const mandate = {};
    if (f.limit.trim()) mandate.max_position_weight = Math.round(Number(f.limit) * 100) / 10000;
    if (f.noOptions) mandate.allow_options = false;
    return { manager: sel?.crd ? managerName(sel) : '', thesis: f.thesis.trim(), as_of: f.asOf.trim() || null, mandate, source: 'sec',
             holdings_token: up?.token || '', ...(sel?.crd ? { manager_crd: sel.crd } : {}) };
  }
  if (f.mode === 'fund') {
    const target = fsel ? fundTarget(fsel, f.fundQuery || '') : null;
    return { mode: 'fund', fund: target?.fund || (f.fund || '').trim(), thesis: f.thesis.trim(), as_of: f.asOf.trim() || null,
             mandate: {}, source: DEV && f.source === 'fixture' ? 'fixture' : 'sec' };
  }
  const mandate = {};
  if (f.limit.trim()) mandate.max_position_weight = Math.round(Number(f.limit) * 100) / 10000;
  if (f.noOptions) mandate.allow_options = false;
  const out = { manager: f.manager.trim(), thesis: f.thesis.trim(), as_of: f.asOf.trim() || null, mandate,
                source: DEV && f.source === 'fixture' ? 'fixture' : 'sec' };
  if (sel && out.source === 'sec') {                       // 목록에서 고른 법인(서버가 모르는 항목이면 무시한다)
    if (sel.cik) out.manager_cik = sel.cik;
    if (sel.crd) out.manager_crd = sel.crd;
  }
  return out;
}

const Row = ({ title, optional, desc, aside, children, id }) => html`
  <div class="nr-row" id=${id}>
    <div class="nr-row-label">
      <div class="nr-row-copy">
        <h2>${title}${optional && html`<span class="nr-opt">선택</span>`}</h2>
        ${desc && html`<p>${desc}</p>`}
      </div>
      ${aside && html`<div class="nr-row-aside">${aside}</div>`}
    </div>
    <div class="nr-row-body">${children}</div>
  </div>`;

/** 펀드·ETF 모드에서 바꿔 읽는 단계 설명 */
const FUND_STAGE_LINES = {
  decompose: '투자설명서의 투자목적·주요 투자전략(또는 담당자가 쓴 선정 논리)을 수치로 점검할 수 있는 가정으로 나눕니다.',
  investigate: 'N-PORT 보유 종목·월간 수익률·자금 흐름을 조회해 신호를 찾고, 성과와 그 요인을 계산해 가정에 연결합니다.',
};
/** 위탁 계좌(파일) 점검에서 바꿔 읽는 단계 설명 */
const ACCOUNT_STAGE_LINES = {
  investigate: '올린 계좌 보유내역을 기준일별로 조회해 신호를 찾고, 그 신호가 어느 가정을 건드리는지 판정합니다.',
};
function Steps({ lines = null }) {
  return html`
    <ol class="nr-steps">
      ${STAGES.map(st => html`<li>
        <span class="nr-steps-n">${PHASES[st.key].n}</span>
        <div><b>${PHASES[st.key].label}</b><span class="nr-steps-who">${st.agents.map(a => agentName(a, { long: true })).join(' · ')}</span><p>${lines?.[st.key] || st.line}</p></div>
      </li>`)}
      <li class="is-human">
        <span class="nr-steps-n"><${Icon} name="user" size=${13} /></span>
        <div><b>담당자 검토</b><span class="nr-steps-who">사람</span><p>신호마다 승인하거나 기각하고 메모를 남깁니다. 결정은 담당자가 합니다.</p></div>
      </li>
    </ol>`;
}

export function NewRun({ ctx, initialMode = null }) {
  const [f, setF] = useState(() => ({ ...EMPTY, ...(draft?.f || {}), ...(initialMode ? { mode: initialMode } : {}) }));
  const [sel, setSel] = useState(() => draft?.sel || null);          // 목록에서 고른 운용사 후보
  const [fsel, setFsel] = useState(() => draft?.fsel || null);       // 목록에서 고른 펀드 후보
  const [up, setUp] = useState(() => (draft?.up?.status === 'ok' ? draft.up : EMPTY_UPLOAD));   // 올린 계좌 보유내역 파일(검증 결과와 토큰)
  const [mine] = useState(() => myAccountRuns());                    // 이 브라우저에서 시작한 계좌 파일 점검(목록에 나오지 않는 점검을 다시 여는 길)
  const [helper, setHelper] = useState(() => draft?.helper || EMPTY_HELPER);
  const [inserted, setInserted] = useState(() => draft?.inserted || '');   // 도우미가 넣은 글(고치지 않았는지 보려고)
  const [lastRes, setLastRes] = useState(null);                      // 가장 최근 검색 응답(이름만 적은 경우 검사용)
  const [choices, setChoices] = useState(null);   // 이름만 적고 시작했는데 맞는 13F 제출 법인이 여럿일 때 { message, candidates }
  const [nameErr, setNameErr] = useState(null);   // 시작할 때 이름으로 법인을 정하지 못한 까닭(맞는 법인 없음, 목록 준비 중, 서버의 422)
  const [before, setBefore] = useState(null);     // 예시로 덮어쓰기 전 내용(되돌리기용)
  const [touched, setTouched] = useState({});
  const [tried, setTried] = useState(false);
  const [busy, setBusy] = useState(false);
  const [fail, setFail] = useState(null);         // startFailure() 의 { kind, title, text, field }
  const [code, setCode] = useState(() => draft?.code || '');   // 공개 주소의 접근 코드(이 탭의 메모리에만, 시작하면 지운다)
  const [codeErr, setCodeErr] = useState(null);
  const [codeShown, setCodeShown] = useState(false);
  const [codeAsked, setCodeAsked] = useState(false);   // 서버가 접근 코드를 요구했다(제한 정보를 다시 받기 전에도 칸을 보인다)
  const picker = useRef(null);
  useEffect(() => { draft = { f, sel, fsel, helper, inserted, code, up }; }, [f, sel, fsel, helper, inserted, code, up]);
  useEffect(() => { ctx.refreshLimits?.(); }, []);     // 화면을 열 때마다 오늘 남은 실행 수를 새로 받는다
  const fundMode = f.mode === 'fund';
  const accountMode = f.mode === 'account';                  // 위탁 계좌(파일): 올린 계좌 보유내역으로 점검
  const pub = ctx.limits?.public === true ? ctx.limits : null;   // 공개 주소일 때만(로컬 주소는 제한이 없다)
  const left = runsLeft(pub);
  const needCode = Boolean(pub?.code_required) || codeAsked;
  // 주소가 #/new/fund 로 바뀌면(같은 화면 안에서 옮겨 와도) 펀드·ETF 모드로 연다
  useEffect(() => { if (initialMode && initialMode !== f.mode) setF(prev => ({ ...prev, mode: initialMode })); }, [initialMode]);
  const setMode = k => {
    setF(prev => ({ ...prev, mode: k }));
    setTouched({}); setTried(false); setFail(null);
    try { history.replaceState(null, '', k === 'fund' ? '#/new/fund' : '#/new'); } catch { /* 주소를 바꾸지 못해도 화면은 바뀐다 */ }
  };

  const set = patch => { setF(prev => ({ ...prev, ...patch })); setFail(null); };
  const touch = name => () => setTouched(t => ({ ...t, [name]: true }));
  const errors = validate(f, sel, lastRes, fsel, up);
  if (!fundMode && !accountMode && !errors.manager && nameErr) errors.manager = nameErr;
  const err = name => ((tried || touched[name]) ? errors[name] : null);
  const field = name => ({ id: 'nr-' + name, 'aria-invalid': err(name) ? 'true' : undefined, 'aria-describedby': err(name) ? `nr-${name}-err` : undefined, onBlur: touch(name) });
  const errLine = name => err(name) && html`<p class="nr-err" id=${`nr-${name}-err`} role="alert"><${Icon} name="alert" size=${13} />${err(name)}</p>`;
  const fixture = DEV && f.source === 'fixture' && !accountMode;
  const onUpload = next => { setUp(next); setFail(null); if (next.status !== 'loading') setTouched(t => ({ ...t, file: true })); };

  // 예시로 고른 법인처럼 후보 정보가 덜 채워져 있으면 같은 이름으로 찾아 채운다(13F 건수·운용자산). 서버가 13F 를 아직
  // 확인하는 중('확인 중')이면 잠시 뒤 다시 묻고, 끝내 확인되지 않으면 고른 그대로 둔다.
  useEffect(() => {
    if (!sel?.cik || sel.filings_13f !== undefined || fixture) return undefined;
    let alive = true, tries = 0, timer = 0;
    const look = () => api.searchManagers(managerName(sel)).then(b => {
      const full = (b?.candidates || []).find(c => c.cik === sel.cik);
      if (!alive || !full) return;
      if (full.status === 'pending') { if (tries++ < 6) timer = setTimeout(look, 800); return; }
      setSel(s => (s && s.cik === full.cik ? { ...full, ...(s.recommendation ? { recommendation: s.recommendation } : {}) } : s));
    }).catch(() => {});
    look();
    return () => { alive = false; clearTimeout(timer); };
  }, [sel?.cik, sel?.filings_13f]);

  const used = Object.values(PRESETS).find(p => f.thesis.trim() === p.thesis && f.manager.trim() === (p.pick ? managerName(p.pick) : p.manager)) || null;
  const fill = key => {
    const p = PRESETS[key];
    const hadContent = f.manager.trim() || f.thesis.trim();
    setBefore(hadContent && !used ? { f, sel } : null);
    setF({ ...EMPTY, manager: p.pick ? managerName(p.pick) : p.manager, thesis: p.thesis, limit: p.limit, noOptions: p.noOptions, asOf: f.asOf, source: DEV ? p.source : 'sec' });
    setSel(p.pick && !(DEV && p.source === 'fixture') ? { ...p.pick } : null);
    setInserted('');
    setTouched({}); setTried(false); setFail(null);
  };
  const unfill = () => { setF(before?.f || EMPTY); setSel(before?.sel || null); setBefore(null); setTouched({}); setTried(false); setFail(null); };
  // 위탁 계좌(파일) 예시: 예시 파일을 받아 올리고(검증은 올린 파일과 같은 길), 가상 선정 논리와 가이드라인을 채운다
  const accountUsed = accountMode && up.status === 'ok' && Boolean(up.file?.sample) && f.thesis.trim() === ACCOUNT_PRESET.thesis;
  const fillAccount = async () => {
    setF(prev => ({ ...prev, manager: '', thesis: ACCOUNT_PRESET.thesis, limit: ACCOUNT_PRESET.limit, noOptions: ACCOUNT_PRESET.noOptions, asOf: '' }));
    setSel(null); setInserted(''); setTouched({}); setTried(false); setFail(null);
    setUp({ status: 'loading', name: 'sample_account_holdings.csv' });
    try {
      const { name, data } = await api.holdingsSample();
      setUp(await sendHoldings(data, name));
    } catch (ex) { setUp(uploadFailure(ex, 'sample_account_holdings.csv')); }
  };
  const unfillAccount = () => { setF(prev => ({ ...EMPTY, mode: prev.mode })); setSel(null); setUp(EMPTY_UPLOAD); setTouched({}); setTried(false); setFail(null); };

  const onText = useCallback(v => {
    setF(prev => ({ ...prev, manager: v }));
    setFail(null);
    setChoices(null);
    setNameErr(null);
    setSel(s => (s && managerName(s) !== v ? null : s));            // 고른 뒤에 글을 고치면 고른 것을 푼다
  }, []);
  const onSelect = useCallback(c => {
    setSel(c);
    setChoices(null);
    setNameErr(null);
    setF(prev => ({ ...prev, manager: managerName(c) }));
    setTouched(t => ({ ...t, manager: true }));
    setFail(null);
  }, []);
  const onResults = useCallback(b => setLastRes(b), []);
  const onFundText = useCallback(v => {
    setF(prev => ({ ...prev, fund: v }));
    setFail(null);
    setFsel(s => (s && fundName(s) !== v ? null : s));            // 고른 뒤에 글을 고치면 고른 것을 푼다
  }, []);
  const onFundSelect = useCallback((c, q) => {
    setFsel(c);
    setF(prev => ({ ...prev, fund: fundName(c), fundQuery: q || '' }));
    setTouched(t => ({ ...t, fund: true }));
    setFail(null);
  }, []);
  const fillFund = () => { setF(prev => ({ ...prev, fund: FUND_PRESET.fund, fundQuery: '' })); setFsel(null); setTouched({}); setTried(false); setFail(null); };

  const insertThesis = (text, mode) => {
    const next = mode === 'append' && f.thesis.trim() ? `${f.thesis.replace(/\s+$/, '')}\n\n${text}` : text;
    set({ thesis: next });
    setInserted(text);
    setHelper(h => ({ ...h, open: false }));
    setTimeout(() => { const el = document.getElementById('nr-thesis'); el?.focus(); el?.scrollIntoView({ block: 'center', behavior: 'smooth' }); }, 30);
  };
  const untouchedTemplate = inserted && f.thesis.trim() === inserted.trim();

  const submit = async e => {
    e.preventDefault();
    if (busy) return;
    setTried(true);
    const first = (fundMode ? ['fund', 'thesis', 'asOf'] : accountMode ? ['file', 'manager', 'thesis', 'limit', 'asOf'] : ['manager', 'thesis', 'limit', 'asOf']).find(k => errors[k]);
    if (first === 'file') { document.getElementById('nr-file-row')?.scrollIntoView({ block: 'center', behavior: 'smooth' }); document.getElementById('nr-file')?.focus(); return; }
    if (first) { document.getElementById('nr-' + first)?.focus(); return; }
    setBusy(true); setFail(null); setCodeErr(null);
    // 목록에서 고르지 않고 이름만 적었으면 서버의 운용사 찾기로 정한다: 하나면 고른 것처럼 보내고, 여럿이면 고르게 하고, 없으면
    // 시작하지 않는다(맞는 법인이 없는 이름으로 시작하면 조사 에이전트가 법인을 대신 고르게 된다). 목록을 준비하는 중이면 잠시 기다린다.
    let pick = sel, form = f;
    const refuse = text => {
      setNameErr(text); setBusy(false);
      setTimeout(() => { const el = document.getElementById('nr-manager'); el?.focus(); el?.scrollIntoView({ block: 'center', behavior: 'smooth' }); }, 30);
    };
    if (!fundMode && !accountMode && !sel && !fixture) {
      const name = f.manager.trim();
      let r = await resolveTyped(name, lastRes);
      for (let i = 0; r?.status === 'pending' && i < PENDING_TRIES; i += 1) { await sleep(PENDING_MS); r = await resolveTyped(name, null); }
      if (r?.status === 'resolved' && r.candidate?.cik) {
        pick = r.candidate; form = { ...f, manager: managerName(pick) };
        onSelect(pick);
      } else if (r?.status === 'ambiguous' && r.candidates?.length) {
        setChoices({ message: r.message, candidates: r.candidates });
        setBusy(false);
        setTimeout(() => document.getElementById('nr-choices')?.scrollIntoView({ block: 'center', behavior: 'smooth' }), 30);
        return;
      } else if (r?.status === 'none') {
        refuse(r.reason && r.message ? r.message : /[A-Za-z]/.test(name) ? notFound(name) : `${ENGLISH_ONLY} 예: Bridgewater, Dodge & Cox`);
        return;
      } else if (r?.status === 'pending') {
        refuse(r.message || '운용사 목록을 준비하고 있습니다. 잠시 뒤 다시 시도해 주십시오.');
        return;
      }
    }
    try {
      const started = await ctx.startRun(toPayload(form, pick, fsel, up), needCode && code.trim() ? { code: code.trim() } : {});
      if (accountMode && started?.run_id) rememberAccountRun(started.run_id, up.file);   // 목록에 나오지 않는 점검이라 이 브라우저에 적어 둔다
      draft = null;                                   // 성공하면 그 점검의 조사 과정 화면으로 넘어간다
    } catch (ex) {
      if (accountMode && uploadGone(ex)) {            // 서버가 올린 파일을 더는 갖고 있지 않다(30분 경과, 서버 다시 시작): 다시 올리게 한다
        setUp({ status: 'error', name: up.name || '', errors: [ex.detail], total: 1 });
        setBusy(false);
        setTimeout(() => document.getElementById('nr-file-row')?.scrollIntoView({ block: 'center', behavior: 'smooth' }), 30);
        return;
      }
      // 서버가 이름으로 법인을 정하지 못해 돌려보냄(POST /api/runs: 409 여럿, 422 없음). 응답의 후보가 있으면 고르게 한다
      const body = ex?.body && typeof ex.body === 'object' ? ex.body : {};
      const nameCode = String(body.code || '').startsWith('manager_') ? body.code
        : !fundMode && [409, 422].includes(ex?.status) && /13F 제출 법인|영문 이름/.test(ex?.detail || '') ? (ex.status === 409 ? 'manager_ambiguous' : 'manager_not_found') : null;
      if (!fundMode && nameCode === 'manager_ambiguous' && Array.isArray(body.candidates) && body.candidates.length) {
        setChoices({ message: ex.detail || '이 이름과 맞는 13F 제출 법인이 여러 곳입니다. 점검할 법인을 골라 주십시오.', candidates: body.candidates });
        setBusy(false);
        setTimeout(() => document.getElementById('nr-choices')?.scrollIntoView({ block: 'center', behavior: 'smooth' }), 30);
        return;
      }
      if (!fundMode && (nameCode === 'manager_ambiguous' || nameCode === 'manager_not_found') && ex?.detail) { refuse(ex.detail); return; }
      const fx = startFailure(ex, { perIp: pub?.per_ip_limit ?? null });
      setFail(fx);
      if (fx.field === 'code') {                      // 접근 코드 칸을 보이고 짚는다
        setCodeAsked(true);
        setCodeErr(code.trim() ? '접근 코드가 맞지 않습니다. 다시 확인해 주십시오.' : '접근 코드를 적어 주십시오.');
        setTimeout(() => { const el = document.getElementById('nr-code'); el?.focus(); el?.scrollIntoView({ block: 'center', behavior: 'smooth' }); }, 40);
      }
      setBusy(false);
      ctx.refreshRuns();
      if (ex?.status === 429 || ex?.status === 403) ctx.refreshLimits?.();   // 남은 실행 수·접근 코드 요구를 새로 받는다
    }
  };

  const openPicker = () => {
    const el = picker.current;
    if (!el) return;
    try { el.showPicker(); } catch { el.focus(); }
  };
  // 먼저 볼 결과: 펀드·ETF 모드면 이 서버의 펀드 점검(실데이터) 가운데 가장 최근 것
  const fundDemo = (ctx.runs || []).find(r => r.mode === 'fund' && r.status === 'completed' && !r.synthetic && r.recommendation);
  // 위탁 계좌(파일) 모드면 저장소에 넣어 둔 시연용 가상 계좌의 점검 결과(서버가 번호를 알려 준다. 없으면 운용사 시연 결과)
  const [accountDemo, setAccountDemo] = useState(null);
  useEffect(() => {
    if (f.mode !== 'account' || accountDemo !== null) return;
    api.holdingsFormat().then(g => setAccountDemo(g?.example_run_id || '')).catch(() => setAccountDemo(''));
  }, [f.mode]);
  const demo = f.mode === 'fund' && fundDemo ? fundDemo
    : f.mode === 'account' && accountDemo ? { run_id: accountDemo, manager: '시연용 가상 계좌' }
    : pickShowcase(ctx.runs);
  const running = (ctx.runs || []).find(r => r.status === 'running');
  // 아무것도 건드리지 않은 처음 화면에서는 '제한 없음'을 고른 것처럼 보이지 않게 한다
  const mandateSet = touched.limit || f.limit.trim() || f.noOptions;
  const mandatePreset = mandateSet ? MANDATE_PRESETS.find(p => p.limit === f.limit.trim() && p.noOptions === f.noOptions)?.key || null : null;
  const freeText = !sel && !fixture && f.manager.trim().length >= 2 && !err('manager');
  const managerHelp = err('manager') ? 'nr-manager-err' : sel ? 'nr-manager-ok' : choices ? 'nr-choices-msg' : freeText ? 'nr-manager-free' : undefined;
  const fundFree = fundMode && !fsel && (f.fund || '').trim() && !err('fund');
  const fundHelp = err('fund') ? 'nr-fund-err' : fsel ? 'nr-fund-ok' : fundFree ? 'nr-fund-free' : undefined;
  // 시작이 거절됐을 때 다음에 할 일: 진행 중인 점검 보기, 저장된 점검 결과 보기
  const failLinks = !fail ? [] : [
    fail.kind === 'busy' && running && { href: runPath(running.run_id, 'activity'), label: '진행 중인 점검 보기' },
    ['busy', 'quota', 'code', 'forbidden'].includes(fail.kind) && demo && { href: runPath(demo.run_id), label: '저장된 점검 결과 보기' },
  ].filter(Boolean);
  const failTone = fail?.kind === 'busy' || fail?.kind === 'quota' ? 'warn' : 'bad';
  // 남은 실행 수의 내역(접속 위치별·전체)과 재사용 안내: 시작 단추 아래 표시에 마우스를 올리면 보인다
  const quotaTip = pub ? `${[
    typeof pub.per_ip_left === 'number' && `이 접속 위치에서 오늘 ${num(pub.per_ip_left)}회 더 시작할 수 있습니다`,
    typeof pub.global_left === 'number' && `공개 시연 전체로는 ${num(pub.global_left)}회 남았습니다`,
  ].filter(Boolean).join('. ')}.${accountMode ? '' : ' 입력과 공시가 같은 점검이 이미 끝났으면 실행 수를 쓰지 않고 저장된 결과를 엽니다.'}` : undefined;

  return html`
    <div class="page nr">
      <header class="nr-head">
        <p class="eyebrow">새 점검</p>
        <h1 class="nr-title">${fundMode ? '점검할 펀드·ETF를 골라 주십시오' : accountMode ? '위탁 계좌의 보유내역 파일과 고른 이유를 알려 주십시오' : '점검할 운용사와 고른 이유를 알려 주십시오'}</h1>
        <p class="nr-sub">${fundMode
          ? '에이전트가 투자설명서의 약속을 점검할 수 있는 가정으로 나누고, N-PORT 공시로 지금도 그렇게 운용되는지와 성과·성과 요인을 확인합니다.'
          : accountMode ? '에이전트가 그 이유를 점검할 수 있는 가정으로 나누고, 올린 계좌 보유내역으로 지금도 유효한지 하나씩 확인합니다. 13F에 나오지 않는 계좌와 13F를 내지 않는 운용사도 점검할 수 있습니다.'
          : '에이전트가 그 이유를 점검할 수 있는 가정으로 나누고, SEC 공시를 조사해 지금도 유효한지 하나씩 확인합니다.'}</p>
      </header>
      <div class="nr-grid">
        <form class="card nr-form" onSubmit=${submit} novalidate>
          <div class="nr-mode">
            <span class="nr-mode-k" id="nr-mode-label">점검 대상</span>
            <${Segmented} label="점검 대상" radio size="lg" value=${f.mode} onChange=${setMode}
              options=${[{ key: 'manager', label: '위탁운용사' }, { key: 'fund', label: '펀드·ETF' }, { key: 'account', label: '위탁 계좌(파일)' }]} />
            <p class="nr-mode-hint">${fundMode ? '등록 펀드·ETF 한 개를 투자설명서의 약속과 N-PORT 공시로 점검합니다.'
              : accountMode ? '위탁 계좌 한 개를 선정 논리와 올린 계좌 보유내역 파일로 점검합니다.'
              : '위탁운용사를 선정 논리와 13F·Form ADV 공시로 점검합니다.'}</p>
          </div>
          ${fundMode ? html`
            <div class="nr-preset">
              <span class="nr-preset-icon"><${Icon} name="sparkle" /></span>
              <p><b>처음이라면 예시로 시작해 보십시오.</b><span>${FUND_PRESET.summary}</span></p>
              <span class="nr-preset-btns"><button type="button" class="btn btn-sm" onClick=${fillFund} disabled=${busy}>예시로 채우기</button></span>
            </div>` : accountMode ? (accountUsed ? html`
            <div class="nr-preset is-used" role="status">
              <span class="nr-preset-icon"><${Icon} name="info" /></span>
              <p>${ACCOUNT_PRESET.notice}</p>
              <button type="button" class="btn btn-sm" onClick=${unfillAccount} disabled=${busy}>비우기</button>
            </div>` : html`
            <div class="nr-preset">
              <span class="nr-preset-icon"><${Icon} name="sparkle" /></span>
              <p><b>처음이라면 예시로 시작해 보십시오.</b><span>${ACCOUNT_PRESET.summary}</span></p>
              <span class="nr-preset-btns"><button type="button" class="btn btn-sm" onClick=${fillAccount} disabled=${busy || up.status === 'loading'}>예시로 채우기</button></span>
            </div>`) : used ? html`
            <div class="nr-preset is-used" role="status">
              <span class="nr-preset-icon"><${Icon} name="info" /></span>
              <p>${used.notice}</p>
              <button type="button" class="btn btn-sm" onClick=${unfill} disabled=${busy}>${before ? '이전 내용으로' : '비우기'}</button>
            </div>` : html`
            <div class="nr-preset">
              <span class="nr-preset-icon"><${Icon} name="sparkle" /></span>
              <p><b>처음이라면 예시로 시작해 보십시오.</b><span>${PRESETS.akre.summary}</span></p>
              <span class="nr-preset-btns">
                <button type="button" class="btn btn-sm" onClick=${() => fill('akre')} disabled=${busy}>${PRESETS.akre.button}</button>
                ${DEV && html`<button type="button" class="btn btn-sm" onClick=${() => fill('sample')} disabled=${busy}>${PRESETS.sample.button}</button>`}
              </span>
            </div>`}
          <fieldset class="nr-fields" disabled=${busy}>
            ${fundMode && html`<${Row} title="펀드·ETF" desc=${fixture ? '개발용 가상 펀드 목록에서 찾습니다.'
              : 'SEC에 N-PORT를 내는 등록 펀드·ETF를 이름이나 티커로 찾아 고릅니다. 시리즈 ID(S…)로도 찾습니다.'}>
              <label class="sr-only" for="nr-fund">펀드·ETF</label>
              <${FundPicker} id="nr-fund" text=${f.fund || ''} selected=${fsel} onText=${onFundText} onSelect=${onFundSelect}
                onBlur=${touch('fund')} invalid=${Boolean(err('fund'))} describedBy=${fundHelp} source=${fixture ? 'fixture' : 'sec'} />
              ${err('fund') ? errLine('fund')
                : fsel ? html`<${FundSelectedLine} c=${fsel} target=${fundTarget(fsel, f.fundQuery || '')} id="nr-fund-ok" />`
                : fundFree ? html`<p class="nr-hint nr-free" id="nr-fund-free"><${Icon} name="info" size=${13} />목록에서 고르지 않았습니다. 점검을 시작하면 서버가 이 티커·시리즈 ID로 펀드를 찾습니다.</p>` : null}
            <//>`}
            ${accountMode && html`<${Row} title="계좌 보유내역 파일" id="nr-file-row"
              desc="위탁 계좌 한 개의 분기말 보유내역을 CSV 파일로 올립니다. 13F 대신 이 파일의 수치로 점검합니다.">
              <${HoldingsPanel} upload=${up} onChange=${onUpload} error=${err('file')} notify=${ctx.notify} disabled=${busy} />
            <//>`}
            ${accountMode && html`<${Row} title="운용사" optional
              desc="이 계좌를 맡은 운용사가 SEC 등록 투자자문사이면 고르십시오. 운용자산, 징계 이력 같은 운용사 단위 자료(Form ADV·IAPD)를 함께 읽습니다. 비워 두면 계좌 보유내역만 점검합니다.">
              <label class="sr-only" for="nr-manager">운용사</label>
              <${ManagerPicker} id="nr-manager" text=${f.manager} selected=${sel} onText=${onText} onSelect=${onSelect} onResults=${onResults}
                onBlur=${touch('manager')} invalid=${Boolean(err('manager'))} describedBy=${err('manager') ? 'nr-manager-err' : sel ? 'nr-manager-ok' : undefined} byCrd />
              ${err('manager') ? errLine('manager') : sel ? html`<${SelectedLine} c=${sel} id="nr-manager-ok" byCrd />` : null}
            <//>`}
            ${!fundMode && !accountMode && html`<${Row} title="운용사" desc=${fixture ? '가상 데이터에서는 운용사를 찾지 않습니다. 가상 운용사 이름을 적어 주십시오.'
              : 'SEC에 13F를 내는 운용사를 영문 이름으로 찾아 고릅니다. EDGAR 공시 법인과 IAPD 등록 정보를 함께 확인합니다.'}>
              <label class="sr-only" for="nr-manager">운용사</label>
              <${ManagerPicker} id="nr-manager" text=${f.manager} selected=${sel} onText=${onText} onSelect=${onSelect} onResults=${onResults}
                onBlur=${touch('manager')} invalid=${Boolean(err('manager'))} describedBy=${managerHelp} searchable=${!fixture} />
              ${err('manager') ? errLine('manager')
                : sel ? html`<${SelectedLine} c=${sel} id="nr-manager-ok" />`
                : choices ? html`<div class="nr-choices" id="nr-choices" role="group" aria-labelledby="nr-choices-msg">
                    <p class="nr-err" id="nr-choices-msg" role="alert"><${Icon} name="alert" size=${13} />${choices.message}</p>
                    <div class="nr-choices-list">${choices.candidates.map(c => html`<button type="button" class="mgr-opt nr-choice" key=${c.key || c.cik}
                      onClick=${() => onSelect(c)}><span class="mgr-mono" aria-hidden="true"><${Icon} name="building" size=${15} /></span>
                      <span class="mgr-opt-main"><span class="mgr-opt-name">${managerName(c)}</span>
                        <span class="mgr-opt-meta">${choiceFacts(c).map(t => html`<span>${t}</span>`)}</span></span>
                      <span class="nr-choice-go">고르기</span></button>`)}</div>
                  </div>`
                : freeText ? html`<p class="nr-hint nr-free" id="nr-manager-free"><${Icon} name="info" size=${13} />목록에서 고르지 않았습니다. 점검을 시작하면 이 이름과 맞는 최근 13F 제출 법인을 찾아 정하고, 여러 곳이 맞으면 고르도록 묻습니다. 맞는 법인이 없으면 점검을 시작하지 않습니다.</p>` : null}
            <//>`}
            <${Row} title="선정 논리" optional=${fundMode} desc=${fundMode
              ? '비워 두면 펀드의 요약 투자설명서(497K)에 적힌 투자목적·주요 투자전략을 약속으로 써서 점검합니다. 이 펀드를 고른 이유가 따로 있으면 적으십시오.'
              : accountMode ? '이 계좌를 맡긴 이유와 선정 당시 약속받은 내용. 점검은 이 글에서 출발합니다. 선정 문서의 내용을 옮겨 적으십시오.'
              : "이 운용사를 고른 이유. 점검은 이 글에서 출발합니다. 선정 문서의 내용을 옮겨 적으십시오. 선정 문서가 없으면 '작성 도우미'가 공시 수치로 초안을 만들어 줍니다."}
              aside=${fundMode || accountMode ? null : html`<button type="button" class=${cx('btn btn-sm nr-helper-btn', helper.open && 'is-on')} aria-expanded=${helper.open ? 'true' : 'false'}
                aria-controls="nr-helper" onClick=${() => setHelper(h => ({ ...h, open: !h.open }))}>
                <${Icon} name="pencil" size=${14} />작성 도우미<${Icon} name="chevronDown" size=${14} class="nr-helper-chev" /></button>`}>
              ${helper.open && !fundMode && !accountMode && html`<${ThesisHelper} id="nr-helper" manager=${fixture ? null : sel} state=${helper}
                setState=${patch => setHelper(h => ({ ...h, ...patch }))} hasThesis=${Boolean(f.thesis.trim())}
                onInsert=${insertThesis} onClose=${() => setHelper(h => ({ ...h, open: false }))} />`}
              <label class="sr-only" for="nr-thesis">선정 논리</label>
              <textarea class="textarea nr-thesis" rows="9" ...${field('thesis')} value=${f.thesis}
                placeholder=${fundMode ? '비워 두면 투자설명서의 투자목적·주요 투자전략을 씁니다.\n예:\n(1) 혁신 주제 종목에 자산의 65% 이상 투자\n(2) 상위 10종목 비중 40% 이상의 집중 투자'
                  : '예:\n(1) 15~25개 종목에 집중하는 확신형 포트폴리오\n(2) 연 회전율 20% 이하의 장기 보유\n(3) 옵션·레버리지를 쓰지 않는 롱온리 운용'}
                onInput=${e => set({ thesis: e.target.value })}></textarea>
              <div class="nr-under">${errLine('thesis')}<span class="nr-count num">${num(f.thesis.trim().length)}자</span></div>
              ${untouchedTemplate && html`<p class="nr-tpl-warn" role="status"><${Icon} name="alert" size=${13} />
                <span><b>템플릿 문구를 그대로 쓰고 있습니다.</b> 실제 선정 문서의 이유와 선정 당시 약속받은 숫자로 고쳐 주십시오.</span></p>`}
              ${fundMode ? html`<ul class="nr-tips">
                <li><b>비워 두어도 됩니다.</b> 투자설명서의 문구와 출처(제출일·주소)가 결과에 함께 남습니다.</li>
                <li><b>성과도 함께 봅니다.</b> N-PORT 월간 수익률을 투자설명서가 정한 비교 지수의 ETF와 견주고, 종목·업종별 요인을 계산합니다.</li>
              </ul>` : accountMode ? html`<ul class="nr-tips">
                <li><b>이유를 항목으로 나눠 적습니다.</b> 한 항목이 가정 하나가 됩니다.</li>
                <li><b>숫자가 있으면 그대로 적습니다.</b> 종목 수 범위, 단일 종목 비중, 회전율 상한 같은 숫자는 점검 기준이 됩니다.</li>
                <li><b>파일로 볼 수 없는 이유도 적습니다.</b> 운용역, 운용 철학 같은 항목은 운용사 면담에서 물을 추가 질의가 됩니다.</li>
              </ul>` : html`<ul class="nr-tips">
                <li><b>이유를 항목으로 나눠 적습니다.</b> 한 항목이 가정 하나가 됩니다.</li>
                <li><b>숫자가 있으면 그대로 적습니다.</b> 종목 수 범위, 회전율 상한 같은 숫자는 점검 기준이 됩니다.</li>
                <li><b>공시로 볼 수 없는 이유도 적습니다.</b> 운용역, 운용 철학 같은 항목은 운용사 면담에서 물을 추가 질의가 됩니다.</li>
              </ul>`}
            <//>
            ${!fundMode && html`<${Row} title="위탁 가이드라인" optional desc=${accountMode ? '위탁 계약에서 정한 제한. 적으면 이 계좌의 수치가 한도 안인지 함께 봅니다.'
              : '위탁 계약에서 정한 제한. 적으면 공시 수치가 이 한도 수준인지 함께 봅니다.'}>
              <div class="nr-mpresets" role="group" aria-label="자주 쓰는 조건">
                <span class="nr-mpresets-k">자주 쓰는 조건</span>
                ${MANDATE_PRESETS.map(p => html`<button type="button" key=${p.key} class=${cx('nr-mpreset', mandatePreset === p.key && 'is-on')}
                  aria-pressed=${mandatePreset === p.key ? 'true' : 'false'} onClick=${() => { set({ limit: p.limit, noOptions: p.noOptions }); setTouched(t => ({ ...t, limit: true })); }}>
                  <b>${p.label}</b><span>${p.desc}</span></button>`)}
              </div>
              <div class="nr-guides">
                <div class="nr-guide">
                  <label for="nr-limit"><b>단일 종목 한도</b><span>한 종목이 차지할 수 있는 최대 비중</span></label>
                  <span class=${cx('nr-affix', err('limit') && 'is-invalid')}>
                    <input class="input" type="text" inputmode="decimal" ...${field('limit')} value=${f.limit} placeholder="20" autocomplete="off"
                      onInput=${e => set({ limit: asPercent(e.target.value) })} /><span aria-hidden="true">%</span></span>
                </div>
                ${errLine('limit')}
                <div class="nr-guide">
                  <span id="nr-noopt-label"><b>옵션 사용 금지</b><span>${accountMode ? '켜면 계좌 파일에 옵션 포지션이 있는지 봅니다' : '켜면 13F에 옵션 포지션이 있는지 봅니다'}</span></span>
                  <button type="button" role="switch" aria-checked=${f.noOptions ? 'true' : 'false'} aria-labelledby="nr-noopt-label"
                    class=${cx('nr-switch', f.noOptions && 'is-on')} onClick=${() => set({ noOptions: !f.noOptions })}><span class="nr-switch-knob"></span></button>
                </div>
              </div>
              <p class="nr-hint">${accountMode ? '올린 파일은 이 계좌 한 개의 보유내역이어서 한도와 바로 견줍니다. 파일이 수탁은행 원장과 같은지는 이 점검이 확인하지 않습니다.'
                : '13F는 운용사의 모든 계좌를 합친 자료입니다. 위탁 계좌가 가이드라인을 지켰는지는 수탁 자료로 확인해야 합니다.'}</p>
            <//>`}
            <${Row} title="기준 시점" optional desc=${accountMode ? '파일에서 이 날짜까지의 기준일만 사용합니다. 과거 시점을 재현할 때 씁니다.'
              : '이 날짜까지 SEC에 접수된 공시만 사용합니다. 과거 시점을 재현할 때 씁니다.'}>
              <label class="sr-only" for="nr-asOf">기준 시점</label>
              <div class="nr-date">
                <input class="input" type="text" inputmode="numeric" ...${field('asOf')} value=${f.asOf} placeholder="예: 2025-08-15" autocomplete="off" maxlength="10"
                  onInput=${e => set({ asOf: asDate(e.target.value) })} />
                <span class="nr-date-pick">
                  <button type="button" class="btn nr-date-btn" onClick=${openPicker} aria-label="달력에서 날짜 고르기" title="달력에서 고르기"><${Icon} name="calendar" /></button>
                  <input ref=${picker} class="nr-date-native" type="date" tabindex="-1" aria-hidden="true" max=${todayIso()} value=${validDate(f.asOf) ? f.asOf : ''}
                    onChange=${e => { set({ asOf: e.target.value }); setTouched(t => ({ ...t, asOf: true })); }} />
                </span>
                ${f.asOf && html`<button type="button" class="btn btn-ghost btn-sm" onClick=${() => set({ asOf: '' })}>지우기</button>`}
              </div>
              ${err('asOf') ? errLine('asOf') : html`<p class="nr-hint">${accountMode ? (f.asOf && validDate(f.asOf) ? `파일에서 ${f.asOf}까지의 기준일만 사용합니다.` : '비워 두면 파일의 가장 최근 기준일까지 사용합니다.')
                : f.asOf && validDate(f.asOf) ? `${f.asOf}까지 접수된 공시만 사용합니다.` : '비워 두면 가장 최근 공시까지 사용합니다.'}</p>`}
            <//>
            ${needCode && html`<${Row} title="접근 코드" id="nr-code-row"
              desc="공개 시연에서 새 점검을 시작하려면 운영자에게 받은 접근 코드가 필요합니다. 이미 끝난 점검과 입력·공시가 같으면 코드 없이도 저장된 결과를 엽니다.">
              <label class="sr-only" for="nr-code">접근 코드</label>
              <div class="nr-code">
                <input class="input" id="nr-code" type=${codeShown ? 'text' : 'password'} value=${code} placeholder="운영자에게 받은 코드"
                  autocomplete="off" autocapitalize="off" spellcheck="false" maxlength="128"
                  aria-invalid=${codeErr ? 'true' : undefined} aria-describedby=${codeErr ? 'nr-code-err' : undefined}
                  onInput=${e => { setCode(e.target.value); setCodeErr(null); setFail(null); }} />
                <button type="button" class="btn btn-ghost btn-sm nr-code-eye" aria-controls="nr-code" aria-pressed=${codeShown ? 'true' : 'false'}
                  onClick=${() => setCodeShown(s => !s)}><${Icon} name="eye" size=${14} />${codeShown ? '가리기' : '보기'}</button>
              </div>
              ${codeErr && html`<p class="nr-err" id="nr-code-err" role="alert"><${Icon} name="alert" size=${13} />${codeErr}</p>`}
            <//>`}
            ${DEV && !accountMode && html`<${Row} title="데이터" desc="개발 확인용 선택지입니다. 일반 화면에는 나오지 않습니다.">
              <${Segmented} label="데이터" radio size="lg" value=${f.source} onChange=${k => { set({ source: k }); if (k === 'fixture') setSel(null); }}
                options=${[{ key: 'sec', label: 'SEC 실데이터' }, { key: 'fixture', label: '개발용 가상 데이터' }]} />
              <p class="nr-hint">${fixture ? '실존하지 않는 가상 운용사 데이터로 실행합니다. 결과 화면에 가상 데이터임이 표시됩니다.' : 'SEC EDGAR와 IAPD의 공개 공시로 실행합니다.'}</p>
            <//>`}
          </fieldset>
          <footer class="nr-foot">
            ${fail && html`<div class=${cx('nr-fail notice', 'tone-' + failTone)} role="alert"><${Icon} name="alert" />
              <div>${fail.title && html`<p class="nr-fail-title">${fail.title}</p>`}<p>${fail.text}</p>
                ${failLinks.length > 0 && html`<p class="nr-fail-links">${failLinks.map(l => html`<a href=${l.href} key=${l.label}>${l.label}<${Icon} name="arrowRight" size=${13} /></a>`)}</p>`}
              </div></div>`}
            <div class="nr-foot-row">
              <ul class="nr-next">
                <li><${Icon} name="clock" size=${14} />보통 3~5분 걸립니다</li>
                <li><${Icon} name="activity" size=${14} />조사 과정을 실시간으로 볼 수 있습니다</li>
                <li><${Icon} name="layers" size=${14} />결과는 근거 자료와 함께 나옵니다</li>
              </ul>
              <div class="nr-go">
                <button type="submit" class="btn btn-primary btn-lg nr-submit" disabled=${busy} aria-busy=${busy ? 'true' : undefined}
                  aria-describedby=${left !== null ? 'nr-quota' : undefined}>
                  ${busy ? html`<span class="nr-spin" aria-hidden="true"></span>점검을 시작하는 중` : html`점검 시작<${Icon} name="arrowRight" />`}</button>
                ${left !== null && html`<p class=${cx('nr-quota', left > 0 ? 'tone-good' : 'tone-warn')} id="nr-quota" title=${quotaTip}>
                  <span class="dot" aria-hidden="true"></span><span>오늘 남은 실행 <b class="num">${num(left)}회</b></span></p>`}
              </div>
            </div>
            ${left === 0 && !fail && html`<p class="nr-quota-out"><${Icon} name="info" size=${14} />
              <span>오늘 공개 시연에서 시작할 수 있는 실행을 모두 썼습니다. 새 점검은 내일 시작할 수 있고, 입력과 공시가 같은 점검이 이미 끝났으면 저장된 결과를 엽니다.
                ${demo && html` <a href=${runPath(demo.run_id)}>저장된 점검 결과 보기<${Icon} name="arrowRight" size=${13} /></a>`}</span></p>`}
            ${ctx.PublicNotice && html`<${ctx.PublicNotice} limits=${ctx.limits} />`}
          </footer>
        </form>
        <aside class="nr-side">
          <section class="card nr-side-card">
            <h2 class="nr-side-t">이렇게 진행됩니다</h2>
            <${Steps} lines=${fundMode ? FUND_STAGE_LINES : accountMode ? ACCOUNT_STAGE_LINES : null} />
          </section>
          <section class="nr-side-note">
            <p><${Icon} name="database" size=${14} /><span>${fixture ? '개발용 가상 데이터로 실행합니다.' : fundMode
              ? 'SEC EDGAR의 N-PORT(보유 종목·월간 수익률·자금 흐름), 투자설명서, N-CEN 공개 공시만 사용합니다.'
              : accountMode ? '보유내역은 올린 파일만 사용합니다. 운용사를 고르면 SEC의 Form ADV와 IAPD 등록 정보를 함께 읽습니다. 13F는 읽지 않습니다.'
              : 'SEC EDGAR의 13F 보유내역과 IAPD 등록 정보, 공개 공시만 사용합니다.'}</span></p>
            <p><${Icon} name="info" size=${14} /><span>투자 의견이 아닙니다. 권고는 참고 의견이고 최종 판단은 담당자가 합니다.</span></p>
            ${accountMode && html`<p><${Icon} name="lock" size=${14} /><span>올린 파일로 한 점검은 점검 기록 목록에 나오지 않습니다. 공개 시연에서는 점검을 시작한 브라우저에서만 결과 화면의 주소로 다시 열립니다.</span></p>`}
          </section>
          ${mine.length > 0 && html`<section class="card nr-side-card nr-mine">
            <h2 class="nr-side-t">이 브라우저에서 시작한 계좌 파일 점검</h2>
            <ul class="nr-mine-list">${mine.map(r => html`<li key=${r.id}><a href=${runPath(r.id)}>
              <b>${r.label || '이름 없는 계좌'}</b><span class="num">${r.at ? String(r.at).slice(0, 16).replace('T', ' ') : ''}</span><${Icon} name="arrowRight" size=${13} /></a></li>`)}</ul>
          </section>`}
          ${demo && html`<a class="card nr-side-demo" href=${runPath(demo.run_id)}>
            <span>먼저 결과를 보고 싶다면</span>
            <b>${demo.manager} 점검 결과<${Icon} name="arrowRight" size=${14} /></b>
          </a>`}
        </aside>
      </div>
    </div>`;
}
