// 새 점검 화면(#/new). 운용사명과 선정 논리를 받아 점검을 시작한다.
// 주소에 ?dev=1 이 있을 때만 개발용 가상 데이터를 고를 수 있다(기본은 SEC 실데이터).
import { html, cx, useState, useEffect, useRef } from '../lib.js';
import { Icon, Segmented } from '../ui.js';
import { PHASES, STAGES, agentName } from '../labels.js';
import { num } from '../format.js';
import { DEMO_THESIS } from '../wording.js';
import { runPath } from '../routes.js';
import { pickShowcase } from './home.js';

const DEV = new URLSearchParams(location.search).get('dev') === '1';

/** 예시. 선정 논리는 시연용 가상 글이다(실제 선정 사유가 아니다). */
const PRESETS = {
  akre: {
    button: '예시로 채우기', source: 'sec', manager: 'Akre Capital Management', limit: '20', noOptions: true,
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

const EMPTY = { manager: '', thesis: '', limit: '', noOptions: false, asOf: '', source: 'sec' };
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

function validate(f) {
  const e = {};
  const manager = f.manager.trim(), thesis = f.thesis.trim(), limit = f.limit.trim(), asOf = f.asOf.trim();
  if (!manager) e.manager = '운용사명을 적어 주십시오.';
  else if (manager.length < 2) e.manager = '운용사명을 두 글자 이상 적어 주십시오.';
  if (!thesis) e.thesis = '선정 논리를 적어 주십시오.';
  else if (thesis.length < 20) e.thesis = '고른 이유를 조금 더 적어 주십시오. 한두 문장이면 됩니다.';
  if (limit && !(Number(limit) > 0 && Number(limit) <= 100)) e.limit = '0보다 크고 100 이하인 숫자로 적어 주십시오.';
  if (asOf && !validDate(asOf)) e.asOf = '2025-08-15처럼 연-월-일로 적어 주십시오.';
  else if (asOf && asOf > todayIso()) e.asOf = '오늘보다 뒤의 날짜는 쓸 수 없습니다.';
  return e;
}

function toPayload(f) {
  const mandate = {};
  if (f.limit.trim()) mandate.max_position_weight = Math.round(Number(f.limit) * 100) / 10000;
  if (f.noOptions) mandate.allow_options = false;
  return { manager: f.manager.trim(), thesis: f.thesis.trim(), as_of: f.asOf.trim() || null, mandate,
           source: DEV && f.source === 'fixture' ? 'fixture' : 'sec' };
}

const Row = ({ title, optional, desc, children }) => html`
  <div class="nr-row">
    <div class="nr-row-label">
      <h2>${title}${optional && html`<span class="nr-opt">선택</span>`}</h2>
      ${desc && html`<p>${desc}</p>`}
    </div>
    <div class="nr-row-body">${children}</div>
  </div>`;

function Steps() {
  return html`
    <ol class="nr-steps">
      ${STAGES.map(st => html`<li>
        <span class="nr-steps-n">${PHASES[st.key].n}</span>
        <div><b>${PHASES[st.key].label}</b><span class="nr-steps-who">${st.agents.map(a => agentName(a, { long: true })).join(' · ')}</span><p>${st.line}</p></div>
      </li>`)}
      <li class="is-human">
        <span class="nr-steps-n"><${Icon} name="user" size=${13} /></span>
        <div><b>담당자 검토</b><span class="nr-steps-who">사람</span><p>신호마다 승인하거나 기각하고 메모를 남깁니다. 결정은 담당자가 합니다.</p></div>
      </li>
    </ol>`;
}

export function NewRun({ ctx }) {
  const [f, setF] = useState(() => draft || EMPTY);
  const [before, setBefore] = useState(null);     // 예시로 덮어쓰기 전 내용(되돌리기용)
  const [touched, setTouched] = useState({});
  const [tried, setTried] = useState(false);
  const [busy, setBusy] = useState(false);
  const [fail, setFail] = useState(null);         // { text, busyElsewhere }
  const picker = useRef(null);
  useEffect(() => { draft = f; }, [f]);

  const set = patch => { setF(prev => ({ ...prev, ...patch })); setFail(null); };
  const touch = name => () => setTouched(t => ({ ...t, [name]: true }));
  const errors = validate(f);
  const err = name => ((tried || touched[name]) ? errors[name] : null);
  const field = name => ({ id: 'nr-' + name, 'aria-invalid': err(name) ? 'true' : undefined, 'aria-describedby': err(name) ? `nr-${name}-err` : undefined, onBlur: touch(name) });
  const errLine = name => err(name) && html`<p class="nr-err" id=${`nr-${name}-err`} role="alert"><${Icon} name="alert" size=${13} />${err(name)}</p>`;

  const used = Object.values(PRESETS).find(p => f.thesis.trim() === p.thesis && f.manager.trim() === p.manager) || null;
  const fill = key => {
    const p = PRESETS[key];
    const hadContent = f.manager.trim() || f.thesis.trim();
    setBefore(hadContent && !used ? f : null);
    setF({ ...EMPTY, manager: p.manager, thesis: p.thesis, limit: p.limit, noOptions: p.noOptions, asOf: f.asOf, source: DEV ? p.source : 'sec' });
    setTouched({}); setTried(false); setFail(null);
  };
  const unfill = () => { setF(before || EMPTY); setBefore(null); setTouched({}); setTried(false); setFail(null); };

  const submit = async e => {
    e.preventDefault();
    if (busy) return;
    setTried(true);
    const first = ['manager', 'thesis', 'limit', 'asOf'].find(k => errors[k]);
    if (first) { document.getElementById('nr-' + first)?.focus(); return; }
    setBusy(true); setFail(null);
    try {
      await ctx.startRun(toPayload(f));
      draft = null;                                   // 성공하면 그 점검의 조사 과정 화면으로 넘어간다
    } catch (ex) {
      const known = typeof ex?.status === 'number' && ex.message;
      setFail({ text: known ? ex.message : '서버에 연결하지 못했습니다. 잠시 뒤 다시 시도해 주십시오.', limited: ex?.status === 429 });
      setBusy(false);
      ctx.refreshRuns();
    }
  };

  const openPicker = () => {
    const el = picker.current;
    if (!el) return;
    try { el.showPicker(); } catch { el.focus(); }
  };
  const demo = pickShowcase(ctx.runs);
  const running = (ctx.runs || []).find(r => r.status === 'running');
  const fixture = DEV && f.source === 'fixture';

  return html`
    <div class="page nr">
      <header class="nr-head">
        <p class="eyebrow">새 점검</p>
        <h1 class="nr-title">운용사를 고른 이유를 적어 주십시오</h1>
        <p class="nr-sub">에이전트가 그 이유를 점검할 수 있는 가정으로 나누고, SEC 공시를 조사해 지금도 유효한지 하나씩 확인합니다.</p>
      </header>
      <div class="nr-grid">
        <form class="card nr-form" onSubmit=${submit} novalidate>
          ${used ? html`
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
            <${Row} title="운용사명" desc="SEC에 13F를 제출하는 운용사의 영문 이름. 에이전트가 EDGAR와 IAPD에서 해당 법인을 찾습니다.">
              <label class="sr-only" for="nr-manager">운용사명</label>
              <input class="input" type="text" ...${field('manager')} value=${f.manager} placeholder="예: Akre Capital Management" autocomplete="off" spellcheck=${false}
                onInput=${e => set({ manager: e.target.value })} />
              ${errLine('manager')}
            <//>
            <${Row} title="선정 논리" desc="이 운용사를 고른 이유. 점검은 이 글에서 출발합니다.">
              <label class="sr-only" for="nr-thesis">선정 논리</label>
              <textarea class="textarea nr-thesis" rows="9" ...${field('thesis')} value=${f.thesis}
                placeholder=${'예:\n(1) 15~25개 종목에 집중하는 확신형 포트폴리오\n(2) 연 회전율 20% 이하의 장기 보유\n(3) 옵션·레버리지를 쓰지 않는 롱온리 운용'}
                onInput=${e => set({ thesis: e.target.value })}></textarea>
              <div class="nr-under">${errLine('thesis')}<span class="nr-count num">${num(f.thesis.trim().length)}자</span></div>
              <ul class="nr-tips">
                <li><b>이유를 항목으로 나눠 적습니다.</b> 한 항목이 가정 하나가 됩니다.</li>
                <li><b>숫자가 있으면 그대로 적습니다.</b> 종목 수 범위, 회전율 상한 같은 숫자는 점검 기준이 됩니다.</li>
                <li><b>공시로 볼 수 없는 이유도 적습니다.</b> 운용역, 운용 철학 같은 항목은 운용사 면담에서 물을 추가 질의가 됩니다.</li>
              </ul>
            <//>
            <${Row} title="위탁 가이드라인" optional desc="위탁 계약에서 정한 제한. 적으면 공시 수치가 이 한도 수준인지 함께 봅니다.">
              <div class="nr-guides">
                <div class="nr-guide">
                  <label for="nr-limit"><b>단일 종목 한도</b><span>한 종목이 차지할 수 있는 최대 비중</span></label>
                  <span class=${cx('nr-affix', err('limit') && 'is-invalid')}>
                    <input class="input" type="text" inputmode="decimal" ...${field('limit')} value=${f.limit} placeholder="20" autocomplete="off"
                      onInput=${e => set({ limit: asPercent(e.target.value) })} /><span aria-hidden="true">%</span></span>
                </div>
                ${errLine('limit')}
                <div class="nr-guide">
                  <span id="nr-noopt-label"><b>옵션 사용 금지</b><span>켜면 13F에 옵션 포지션이 있는지 봅니다</span></span>
                  <button type="button" role="switch" aria-checked=${f.noOptions ? 'true' : 'false'} aria-labelledby="nr-noopt-label"
                    class=${cx('nr-switch', f.noOptions && 'is-on')} onClick=${() => set({ noOptions: !f.noOptions })}><span class="nr-switch-knob"></span></button>
                </div>
              </div>
              <p class="nr-hint">13F는 운용사의 모든 계좌를 합친 자료입니다. 위탁 계좌가 가이드라인을 지켰는지는 수탁 자료로 확인해야 합니다.</p>
            <//>
            <${Row} title="기준 시점" optional desc="이 날짜까지 SEC에 접수된 공시만 사용합니다. 과거 시점을 재현할 때 씁니다.">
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
              ${err('asOf') ? errLine('asOf') : html`<p class="nr-hint">${f.asOf && validDate(f.asOf) ? `${f.asOf}까지 접수된 공시만 사용합니다.` : '비워 두면 가장 최근 공시까지 사용합니다.'}</p>`}
            <//>
            ${DEV && html`<${Row} title="데이터" desc="개발 확인용 선택지입니다. 일반 화면에는 나오지 않습니다.">
              <${Segmented} label="데이터" radio size="lg" value=${f.source} onChange=${k => set({ source: k })}
                options=${[{ key: 'sec', label: 'SEC 실데이터' }, { key: 'fixture', label: '개발용 가상 데이터' }]} />
              <p class="nr-hint">${fixture ? '실존하지 않는 가상 운용사 데이터로 실행합니다. 결과 화면에 가상 데이터임이 표시됩니다.' : 'SEC EDGAR와 IAPD의 공개 공시로 실행합니다.'}</p>
            <//>`}
          </fieldset>
          <footer class="nr-foot">
            ${fail && html`<div class="nr-fail notice tone-bad" role="alert"><${Icon} name="alert" />
              <div><p>${fail.text}</p>
                ${fail.limited && (running || demo) && html`<p class="nr-fail-links">
                  ${running && html`<a href=${runPath(running.run_id, 'activity')}>진행 중인 점검 보기</a>`}
                  ${demo && html`<a href=${runPath(demo.run_id)}>저장된 시연 결과 보기</a>`}</p>`}
              </div></div>`}
            <div class="nr-foot-row">
              <ul class="nr-next">
                <li><${Icon} name="clock" size=${14} />2~5분쯤 걸립니다</li>
                <li><${Icon} name="activity" size=${14} />조사 과정을 실시간으로 볼 수 있습니다</li>
                <li><${Icon} name="layers" size=${14} />결과는 근거 자료와 함께 나옵니다</li>
              </ul>
              <button type="submit" class="btn btn-primary btn-lg nr-submit" disabled=${busy} aria-busy=${busy ? 'true' : undefined}>
                ${busy ? html`<span class="nr-spin" aria-hidden="true"></span>점검을 시작하는 중` : html`점검 시작<${Icon} name="arrowRight" />`}</button>
            </div>
          </footer>
        </form>
        <aside class="nr-side">
          <section class="card nr-side-card">
            <h2 class="nr-side-t">이렇게 진행됩니다</h2>
            <${Steps} />
          </section>
          <section class="nr-side-note">
            <p><${Icon} name="database" size=${14} /><span>${fixture ? '개발용 가상 데이터로 실행합니다.' : 'SEC EDGAR의 13F 보유내역과 IAPD 등록 정보, 공개 공시만 사용합니다.'}</span></p>
            <p><${Icon} name="info" size=${14} /><span>투자 의견이 아닙니다. 권고는 참고 의견이고 최종 판단은 담당자가 합니다.</span></p>
          </section>
          ${demo && html`<a class="card nr-side-demo" href=${runPath(demo.run_id)}>
            <span>먼저 결과를 보고 싶다면</span>
            <b>${demo.manager} 점검 결과<${Icon} name="arrowRight" size=${14} /></b>
          </a>`}
        </aside>
      </div>
    </div>`;
}
