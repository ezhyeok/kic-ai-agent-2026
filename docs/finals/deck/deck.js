/* 결선 발표 자료: data.js(빌드가 facts.json·manual.json·시연 주소를 묶어 만든 window.DECK_DATA)로 숫자·그림·출처 줄을 채운다.
   다 그리면 window.__deckReport 에 채울 자리·빠진 값·빠진 캡처·넘친 요소·뺀 쪽·꺼 둔 자리를 적고 window.__deckReady = true 로 알린다(빌드가 읽는다).

   쪽을 넣고 빼는 규칙
   - <section data-needs="키 키">: 그 값이 아직 없거나 채울 자리이면 쪽을 뺀다(build.py --allow-placeholders --keep-optional 이면 options.keep_optional 로 채울 자리째 남긴다).
   - data-opt="키": 그 값이 아직 없으면 그 요소만 뺀다(작업본은 남긴다).
   - data-if="스위치" / data-if="!스위치": manual.json switches 의 on 값에 따라 요소를 남기거나 뺀다(아직 없는 화면 캡처 자리).
   - data-ref="쪽 이름": 그 쪽의 지금 번호('7쪽', '부록 2')를 적는다. 그 쪽이 빠졌으면 가장 가까운 data-ref-wrap(없으면 자신)을 뺀다.
   쪽 번호와 부록 번호는 남은 쪽 순서로 매긴다. */
(function () {
  const D = window.DECK_DATA || { facts: { facts: {} }, manual: { facts: {} } };
  const FACTS = (D.facts && D.facts.facts) || {};
  const MAN = D.manual || {};
  const MANUAL = MAN.facts || {};
  const SW = MAN.switches || {};
  const MOPT = MAN.options || {};
  const OPT = D.options || {};
  const report = { placeholders: [], missing: [], shots_missing: [], overflow: [], stale: [], optional: [], switches: [] };
  const ST_KO = { HOLDS: '유지', WEAKENED: '약화', BROKEN: '훼손', UNVERIFIABLE: '확인 불가' };
  const ST_TONE = { HOLDS: 'good', WEAKENED: 'warn', BROKEN: 'bad', UNVERIFIABLE: 'neutral' };
  const REC_KO = { MAINTAIN: '유지', WATCH: '관찰대상 편입 검토', REVIEW: '심층 점검 상정' };
  const REC_TONE = { MAINTAIN: 'good', WATCH: 'warn', REVIEW: 'bad' };
  const css = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const clock = (t) => { t = Math.floor(t); return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, '0')}`; };

  function fact(key) {
    const m = MANUAL[key], f = FACTS[key];
    if (m && !(m.placeholder && f)) return m;  // 채울 자리는 코드가 그 값을 모으기 시작하면 자리를 내준다
    return f;
  }
  const ready = (key) => { const f = fact(key); return !!f && !f.placeholder; };
  function val(key) { const f = fact(key); return f ? f.value : undefined; }
  function disp(key) { const f = fact(key); return f ? (f.display ?? String(f.value)) : '?' + key; }
  function used(slide, key) { (slide.__keys = slide.__keys || new Set()).add(key); }
  /* 스위치와 아직 값이 없는 쪽 정리(숫자를 채우기 전에) */
  function prune() {
    document.querySelectorAll('[data-if]').forEach((el) => {
      const raw = el.dataset.if, neg = raw.startsWith('!'), name = neg ? raw.slice(1) : raw;
      const on = !!(SW[name] && SW[name].on);
      if (on === neg) el.remove();
    });
    Object.entries(SW).forEach(([name, s]) => report.switches.push({ name, on: !!s.on, label: s.label || name }));
    document.querySelectorAll('.slide[data-needs]').forEach((s) => {
      const unmet = s.dataset.needs.split(/\s+/).filter((k) => k && !ready(k));
      if (!unmet.length) return;
      const dropped = !OPT.keep_optional;
      report.optional.push({ slide: s.dataset.title, unmet, dropped });
      if (dropped) s.remove();
    });
    document.querySelectorAll('[data-opt]').forEach((el) => { if (!ready(el.dataset.opt) && !OPT.keep_optional) el.remove(); });
  }

  /* 쪽 번호·부록 번호·쪽 참조 */
  const PAGE = {};  // 쪽 이름 → { n, appx }
  function number(slides) {
    let a = 0;
    slides.forEach((s, i) => {
      const appx = s.classList.contains('appx') ? ++a : 0;
      PAGE[s.dataset.title] = { n: i + 1, appx };
      const no = s.querySelector('.kicker .no');
      if (appx && no) no.textContent = `부록 ${appx}`;
    });
    document.querySelectorAll('[data-ref]').forEach((el) => {
      const p = PAGE[el.dataset.ref];
      if (p) el.textContent = p.appx ? `부록 ${p.appx}` : `${p.n}쪽`;
      else (el.closest('[data-ref-wrap]') || el).remove();
    });
  }

  /* 숫자 채우기 */
  function fill(slide) {
    slide.querySelectorAll('[data-f]').forEach((el) => {
      const key = el.dataset.f;
      const f = fact(key);
      used(slide, key);
      if (!f) { el.innerHTML = `<span class="miss">?${esc(key)}</span>`; report.missing.push(key); return; }
      if (f.placeholder) {
        el.innerHTML = `<span class="ph">PLACEHOLDER · ${esc(f.label || key)}</span>`;
        report.placeholders.push({ key, label: f.label, slide: slide.dataset.title });
        return;
      }
      if (f.stale) report.stale.push(key);
      el.textContent = f.display != null ? f.display : String(f.value);
    });
  }

  /* 화면 캡처 */
  function shots(slide) {
    slide.querySelectorAll('[data-shot]').forEach((el) => {
      const name = el.dataset.shot;
      const img = new Image();
      img.alt = name;
      img.onerror = () => { el.innerHTML = `<div class="missing-shot">캡처 없음: shots/${esc(name)}.png</div>`; report.shots_missing.push(name); };
      img.src = `shots/${name}.png`;
      el.appendChild(img);
      slide.__shots = true;
    });
  }

  /* ---------------- 그림 ---------------- */
  const CH = {};

  CH.turnover = (el, slide) => {
    const rows = ['polen', 'dodge'].map((k) => {
      ['name', 'value', 'limit', 'status', 'run_id'].forEach((x) => used(slide, `turn.${k}.${x}`));
      return { name: (fact(`turn.${k}.name`) || {}).display, v: val(`turn.${k}.value`), lim: val(`turn.${k}.limit`),
               st: val(`turn.${k}.status`), vd: (fact(`turn.${k}.value`) || {}).display, ld: (fact(`turn.${k}.limit`) || {}).display };
    });
    const W = el.clientWidth || 960, L = 250, R = 40, rowH = 132, top = 44, max = 0.35;
    const x = (v) => L + (W - L - R) * (v / max);
    const H = top + rows.length * rowH + 44;
    let s = `<svg class="chart" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}">`;
    // 눈금
    [0, 0.1, 0.2, 0.3].forEach((t) => {
      s += `<line x1="${x(t)}" x2="${x(t)}" y1="${top}" y2="${top + rows.length * rowH}" stroke="${css('--n-100')}" stroke-width="1"/>`;
      s += `<text x="${x(t)}" y="${top + rows.length * rowH + 30}" font-size="17" fill="${css('--text-3')}" text-anchor="middle">${t * 100}%</text>`;
    });
    // 일률 경보선(예시)
    s += `<line x1="${x(0.25)}" x2="${x(0.25)}" y1="${top}" y2="${top + rows.length * rowH}" stroke="${css('--n-500')}" stroke-width="1.5"/>`;
    s += `<line x1="${x(0.25)}" x2="${x(0.25)}" y1="${top - 30}" y2="${top}" stroke="${css('--n-500')}" stroke-width="1.5"/>`;
    s += `<text x="${x(0.25) + 10}" y="${top - 14}" font-size="17" font-weight="600" fill="${css('--n-700')}">일률 경보선 25%(예시)</text>`;
    rows.forEach((r, i) => {
      const y0 = top + i * rowH, yb = y0 + 82;
      const tone = r.st === 'WEAKENED' ? 'warn' : r.st === 'BROKEN' ? 'bad' : 'good';
      s += `<text x="0" y="${y0 + 66}" font-size="27" font-weight="700" fill="${css('--ink')}">${esc(r.name)}</text>`;
      const lab = ST_KO[r.st];
      const cw = 22 + lab.length * 19;
      s += `<g transform="translate(0 ${y0 + 84})"><rect width="${cw}" height="30" rx="15" fill="${css(`--${tone}-bg`)}" stroke="${css(`--${tone}-border`)}"/>`
        + `<circle cx="14" cy="15" r="4" fill="${css(`--${tone}-fg`)}"/><text x="24" y="21" font-size="17" font-weight="600" fill="${css(`--${tone}-fg`)}">${lab}</text></g>`;
      s += `<rect x="${x(0)}" y="${yb - 15}" width="${x(r.v) - x(0)}" height="30" rx="4" fill="${css('--n-800')}"/>`;
      s += `<text x="${x(r.v) - 12}" y="${yb + 6}" font-size="17" font-weight="700" fill="#fff" text-anchor="end">${esc(r.vd)}</text>`;
      // 선정 기준
      s += `<line x1="${x(r.lim)}" x2="${x(r.lim)}" y1="${yb - 30}" y2="${yb + 30}" stroke="${css('--brand-solid')}" stroke-width="4" stroke-linecap="round"/>`;
      s += `<text x="${x(r.lim)}" y="${yb - 40}" font-size="18" font-weight="600" fill="${css('--brand')}" text-anchor="middle">선정 기준 ${esc(r.ld)} 이하</text>`;
    });
    el.innerHTML = s + '</svg>';
  };

  CH['status-bar'] = (el, slide) => {
    const order = ['HOLDS', 'WEAKENED', 'BROKEN', 'UNVERIFIABLE'];
    const n = {};
    order.forEach((k) => { used(slide, `akre.n_${k.toLowerCase()}`); n[k] = val(`akre.n_${k.toLowerCase()}`) || 0; });
    const tot = order.reduce((a, k) => a + n[k], 0);
    let bar = '<div style="display:flex;gap:3px;height:30px">', lab = '<div style="display:flex;gap:3px;margin-top:10px">';
    order.filter((k) => n[k]).forEach((k) => {
      bar += `<div style="flex:${n[k]};background:${css(`--${ST_TONE[k]}-solid`)};border-radius:5px"></div>`;
      lab += `<div style="flex:${n[k]};font-size:19px;font-weight:600;white-space:nowrap;color:${css(`--${ST_TONE[k]}-fg`)}">${ST_KO[k]} ${n[k]}개</div>`;
    });
    el.innerHTML = bar + '</div>' + lab + '</div>' + (n.WEAKENED ? '' : `<div class="xs muted" style="margin-top:6px">약화 0개 · 전체 ${tot}개</div>`);
  };

  /* 사례: 분기말 13F 주식 보유액(막대)과 그 아래 같은 칸에 맞춘 과거 시점 점검(권고, 약화·훼손이 나온 가정) */
  CH.case = (el, slide) => {
    ['case.quarters', 'pit.columns', 'pit.rows'].forEach((k) => used(slide, k));
    const qs = val('case.quarters') || [], cols = val('pit.columns') || [], rows = val('pit.rows') || [];
    const N = qs.length, BAR_H = +(el.dataset.barH || 150);
    const at = {};
    qs.forEach((q, i) => { at[q.period] = i; });
    const colAt = cols.map((c) => at[c.periods[c.periods.length - 1]]);  // 점검 기준일을 그 점검이 본 마지막 분기 칸에 놓는다
    const recOnly = el.dataset.rows === 'rec';  // 본문 쪽: 권고 줄까지만 그린다(가정별 판정은 부록 과거 시점의 표에 있다)
    const flagged = recOnly ? [] : rows.filter((r) => r.cells.some((c) => c.status === 'WEAKENED' || c.status === 'BROKEN'));
    const max = Math.max(...qs.map((q) => q.equity_value_usd));
    const firstReview = cols.findIndex((c) => c.recommendation === 'REVIEW');
    const first = Math.min(...colAt), last = Math.max(...colAt);
    const gc = (i, span) => `grid-column:${i + 2}${span > 1 ? ` / span ${span}` : ''}`;
    const R = 4 + flagged.length;  // 막대, 분기말, 기준일, 권고, 가정들
    let h = `<div class="cs" style="grid-template-columns:${+(el.dataset.labelW || 214)}px repeat(${N}, 1fr);grid-template-rows:auto auto auto auto repeat(${flagged.length}, auto)">`;
    if (firstReview >= 0) h += `<div class="cs-hl" style="${gc(colAt[firstReview], 1)};grid-row:2 / ${R + 1}"></div>`;
    h += `<div class="cs-l" style="grid-row:1;align-self:end">13F 주식 보유액<small>운용사 전체 · 억 달러</small></div>`;
    qs.forEach((q, i) => {
      const edge = i === 0 || i === N - 1;
      h += `<div class="cs-bar" style="${gc(i, 1)};grid-row:1"><b${edge ? ' class="edge"' : ''}>${Math.round(q.equity_value_usd / 1e8)}</b><i style="height:${(q.equity_value_usd / max * BAR_H).toFixed(1)}px"></i></div>`;
    });
    h += `<div class="cs-l" style="grid-row:2">13F 분기말</div>`;
    qs.forEach((q, i) => { h += `<div class="cs-q" style="${gc(i, 1)};grid-row:2">${q.period}</div>`; });
    h += `<div class="cs-l" style="grid-row:3">점검 기준일</div>`;
    cols.forEach((c, j) => { h += `<div class="cs-d" style="${gc(colAt[j], 1)};grid-row:3">${c.as_of}</div>`; });
    h += `<div class="cs-l" style="grid-row:4">권고</div>`;
    for (let j = 0; j < cols.length;) {  // 같은 권고가 이어지는 구간을 띠 하나로
      let k = j;
      while (k + 1 < cols.length && cols[k + 1].recommendation === cols[j].recommendation) k += 1;
      h += `<div class="cs-rec ${REC_TONE[cols[j].recommendation]}" style="${gc(colAt[j], colAt[k] - colAt[j] + 1)};grid-row:4">${REC_KO[cols[j].recommendation]}</div>`;
      j = k + 1;
    }
    flagged.forEach((r, i) => {
      h += `<div class="cs-l" style="grid-row:${5 + i}">${esc(r.label)}</div>`;
      r.cells.forEach((c, j) => { h += `<div class="cs-c ${ST_TONE[c.status] || 'neutral'}" style="${gc(colAt[j], 1)};grid-row:${5 + i}">${ST_KO[c.status] || c.status}</div>`; });
    });
    if (first > 0) {
      used(slide, 'pit.n_dates'); used(slide, 'pit.model');
      h += `<div class="cs-side" style="${gc(0, first)};grid-row:3 / ${R + 1}"><b>과거 시점 점검 ${esc(disp('pit.n_dates'))}</b><span>${esc(disp('pit.model'))}</span>`
        + (recOnly ? '' : `<span class="cs-key"><i class="good"></i>유지<i class="warn"></i>약화<i class="bad"></i>훼손</span>`) + '</div>';
    }
    if (last < N - 1) h += `<div class="cs-side next" style="${gc(last + 1, N - 1 - last)};grid-row:3 / ${R + 1}"><b>이번 분기 점검</b><span>다음 쪽</span></div>`;
    el.innerHTML = h + '</div>';
  };

  /* 호출 기록. data-plans 가 있으면 계획 이벤트(처음 계획, 계획 변경, 반대 측 계획)를 호출 사이에 끼워 그린다 */
  CH.timeline = (el, slide) => {
    const withPlans = el.dataset.plans != null;
    ['akre.calls', 'akre.phases'].forEach((k) => used(slide, k));
    if (withPlans) ['akre.plans', 'akre.rt_uphold', 'akre.rt_downgrade'].forEach((k) => used(slide, k));
    const calls = val('akre.calls') || [], phases = val('akre.phases') || [], plans = withPlans ? (val('akre.plans') || []) : [];
    let h = '';
    {  // 단계 막대
      const segs = phases.filter((p, i) => i + 1 < phases.length && p.name !== 'done')
        .map((p) => ({ name: p.name, title: p.title, t0: p.t, t1: phases[phases.indexOf(p) + 1].t }));
      const toneOf = (n) => n === 'redteam' ? ['--accent-bg', '--accent-fg', '--accent-border'] : n === 'brief' ? ['--n-100', '--n-700', '--n-200'] : ['--info-bg', '--info-fg', '--info-border'];
      h += '<div style="display:flex;gap:3px;margin:4px 0 14px">';
      segs.forEach((g) => {
        const [bg, fg, bd] = toneOf(g.name);
        const zero = g.t1 - g.t0 < 1;
        h += `<div style="${zero ? 'flex:none' : `flex:${g.t1 - g.t0}`};background:${css(zero ? '--n-50' : bg)};border:1px solid ${css(zero ? '--n-200' : bd)};color:${css(zero ? '--n-700' : fg)};border-radius:8px;padding:6px 12px;font-size:17px;font-weight:600;white-space:nowrap;overflow:hidden">${esc(g.title)} <span style="font-weight:500;opacity:.8">${zero ? '0초' : Math.round(g.t1 - g.t0) + '초'}</span></div>`;
      });
      h += '</div>';
    }
    // 동시 호출 묶음
    const groups = [];
    calls.forEach((c) => {
      const g = groups[groups.length - 1];
      if (g && g.agent === c.agent && Math.abs(c.t - g.t) < 1) g.tools.push(c); else groups.push({ t: c.t, agent: c.agent, tools: [c] });
    });
    const items = groups.map((g) => ({ t: g.t, g })).concat(plans.map((p) => ({ t: p.t, p }))).sort((a, b) => a.t - b.t);
    const change = plans.find((p) => p.change);
    const afterChange = change ? groups.find((g) => g.t > change.t) : null;
    const who = (agent) => agent === 'redteam' ? '<span class="who rt">반대 측</span>' : '<span class="who">조사</span>';
    h += `<div class="tl${withPlans ? ' with-plans' : ''}">`;
    items.forEach((it) => {
      if (it.p) {
        const p = it.p;
        const name = p.change ? '계획 변경' : p.agent === 'redteam' ? '반대 측 계획' : '조사 계획';
        h += `<div class="tl-row is-plan${p.change ? ' is-change' : ''}${p.agent === 'redteam' ? ' rt' : ''}"><span class="tm">${clock(p.t)}</span>${who(p.agent)}`
          + `<span class="plan"><b>${name}</b>${esc(p.change ? p.text : p.first)}</span></div>`;
        return;
      }
      const g = it.g;
      const gate = g.tools.find((c) => c.tool.startsWith('submit_'));
      const names = {};
      g.tools.forEach((c) => { const k = c.label || c.tool; names[k] = (names[k] || 0) + 1; });
      const chips = Object.entries(names).map(([k, v]) => `<span class="tc${gate ? ' gate' : ''}">${esc(k)}${v > 1 ? ` ×${v}` : ''}</span>`).join('');
      let out = '';
      if (gate && gate.out) {
        const o = gate.out;
        if (gate.tool === 'submit_assessment') out = `제출 검증 통과 · 판정 신호 ${o.judged}개, 제외 ${o.discarded}개`;
        else if (gate.tool === 'submit_verdicts') out = withPlans ? `검토 ${o.reviewed}개 · 유지 ${val('akre.rt_uphold')}개, 영향 하향 ${val('akre.rt_downgrade')}개` : `제출 검증 통과 · 검토 ${o.reviewed}개`;
        else if (gate.tool === 'submit_brief' && o.grounding) out = `숫자 대조 ${o.grounding.numbers_checked}개 중 불일치 ${o.grounding.numbers_unmatched}개`;
      }
      const titles = withPlans ? g.tools.filter((c) => c.title).map((c) => `<span class="sig">${esc(c.title)}</span>`).join('') : '';
      const tag = withPlans && g === afterChange ? '<span class="par follow">변경 직후 호출</span>' : g.tools.length > 1 && !gate && !titles ? `<span class="par">동시 ${g.tools.length}건</span>` : '';
      h += `<div class="tl-row${gate ? ' is-gate' : ''}${withPlans && g === afterChange ? ' is-follow' : ''}"><span class="tm">${clock(g.t)}</span>${who(g.agent)}<span class="tools">${chips}${titles}${tag}</span>${out ? `<span class="out">${out}</span>` : ''}</div>`;
    });
    el.innerHTML = h + '</div>';
  };

  CH.injection = (el, slide) => {
    used(slide, 'num.inj_kinds');
    const kinds = val('num.inj_kinds') || [];
    const old = '#9aa1ad', neu = css('--brand-solid');
    let h = `<div class="legend-row" style="margin-bottom:16px"><span><i style="background:${old};border-color:${old}"></i>옛 대조 · 근거 저장소 전체의 숫자와 대조</span><span><i style="background:${neu};border-color:${neu}"></i>지금 대조 · 인용한 근거 안에서 항목·분기까지 맞춤</span></div>`;
    const W = (el.clientWidth || 900), L = 0, R = 210;
    kinds.forEach((k) => {
      h += `<div style="margin:30px 0 0"><div style="font-size:22px;font-weight:600;margin-bottom:10px">${esc(k.label)} <span class="muted" style="font-weight:500">· ${k.n.toLocaleString()}건</span></div>`;
      [['old', old], ['new', neu]].forEach(([key, col]) => {
        const r = k[key] / k.n, w = Math.max(3, (W - L - R) * r);
        h += `<div style="display:flex;align-items:center;gap:12px;height:36px;margin-top:6px"><div style="width:${w}px;height:26px;background:${col};border-radius:0 4px 4px 0"></div><div style="font-size:19px;font-weight:${key === 'new' ? 700 : 500};color:${key === 'new' ? css('--ink') : css('--text-2')};white-space:nowrap">${k[key].toLocaleString()}건 · ${(r * 100).toFixed(1)}%</div></div>`;
      });
      h += '</div>';
    });
    el.innerHTML = h;
  };

  /* 비율 막대: data-num, data-den 두 값의 비 */
  CH.ratio = (el, slide) => {
    const nk = el.dataset.num, dk = el.dataset.den;
    used(slide, nk); used(slide, dk);
    const n = +val(nk), d = +val(dk), tone = el.dataset.tone || 'brand';
    el.innerHTML = `<div class="ratio"><i style="width:${d ? (n / d * 100).toFixed(2) : 0}%;background:${css(`--${tone}-solid`)}"></i></div>`;
  };

  /* 실행 기록 해시 체인: 원본과 한 글자 바꾼 사본을 칸 하나씩 */
  CH.chain = (el, slide) => {
    ['ops.verify_files', 'ops.verify_match', 'ops.verify_tamper_caught'].forEach((k) => used(slide, k));
    const n = +val('ops.verify_files') || 0, ok = +val('ops.verify_match') || 0, caught = +val('ops.verify_tamper_caught') || 0;
    const row = (label, hit, tone, text) => `<div class="chain-row"><span class="chain-l">${label}</span><span class="chain-b">${Array.from({ length: n }, (_, i) => `<i class="${i < hit ? tone : 'off'}"></i>`).join('')}</span><span class="chain-v ${tone}">${text}</span></div>`;
    el.innerHTML = row('원본', ok, 'good', `${esc(disp('ops.verify_match'))} 일치`) + row('한 글자 바꾼 사본', caught, 'bad', `${esc(disp('ops.verify_tamper_caught'))} 불일치`);
  };

  CH['hit-funnel'] = (el, slide) => {
    const k = ['hit.candidates', 'hit.cutoff', 'hit.screened', 'hit.events', 'hit.controls', 'hit.borderline', 'hit.cases', 'hit.cases_event', 'hit.cases_control', 'hit.cases_borderline'];
    k.forEach((x) => used(slide, x));
    const d = (x) => esc((fact(x) || {}).display || '?');
    const box = (big, small) => `<div class="fn"><div class="fn-v">${big}</div><div class="fn-d">${small}</div></div>`;
    el.innerHTML = `<div class="funnel">${box(`후보 ${d('hit.candidates')}`, '13F·Form ADV를 내는 미국 주식 운용사')}<span class="fa">→</span>`
      + `${box(`${d('hit.screened')}`, `${d('hit.cutoff')}까지 자료로 거름`)}<span class="fa">→</span>`
      + `${box(`사건 ${d('hit.events')} · 대조 ${d('hit.controls')}`, `경계 ${d('hit.borderline')} 추가. 사건은 운용자산 이탈, 징계, 핵심 운용역 변동`)}<span class="fa">→</span>`
      + `${box(`점검 ${d('hit.cases')}`, `사건 ${d('hit.cases_event')}, 대조 ${d('hit.cases_control')}, 경계 ${d('hit.cases_borderline')}`)}</div>`;
  };

  const HIT_TYPE = { aum: '운용자산 이탈', disciplinary: '징계', key_person: '핵심 운용역' };
  const day = (s) => new Date(s + 'T00:00:00Z').getTime();

  CH['hit-grid'] = (el, slide) => {
    used(slide, 'hit.event_rows'); used(slide, 'hit.grid');
    const rows = val('hit.event_rows') || [];
    const grid = (val('hit.grid') || []).slice();
    const PH = { before_public: ['#00457e', '사건 공개 전'], after_public_before_agent_data: ['#2f7fc6', '공개 후 · 자료 반영 전'], after_agent_data: ['#8ab8e6', '자료 반영 후'] };
    const W = el.clientWidth || 1000, L = 300, R = 20, rowH = 30, top = 32;
    const t0 = day('2025-03-15'), t1 = day('2026-12-20');
    const x = (s) => L + (W - L - R) * (day(s) - t0) / (t1 - t0);
    const H = top + rows.length * rowH + 40;
    let s = `<svg class="chart" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}">`;
    grid.forEach((g) => {
      s += `<line x1="${x(g)}" x2="${x(g)}" y1="${top - 6}" y2="${top + rows.length * rowH}" stroke="${css('--n-100')}"/>`;
      s += `<text x="${x(g)}" y="${top - 14}" font-size="15" fill="${css('--text-3')}" text-anchor="middle">${g.slice(2, 7).replace('-', '.')}</text>`;
    });
    rows.forEach((r, i) => {
      const y = top + i * rowH + rowH / 2;
      const nm = r.short || r.manager;
      s += `<text x="0" y="${y + 6}" font-size="17" font-weight="600" fill="${css('--ink')}">${esc(nm)}</text>`;
      s += `<text x="${L - 14}" y="${y + 6}" font-size="15" fill="${css('--text-3')}" text-anchor="end">${HIT_TYPE[r.event_type] || r.event_type}${r.group === 'borderline' ? ' · 경계' : ''}</text>`;
      r.cases.forEach((c) => {
        const [col] = PH[c.phase] || ['#ccc'];
        s += `<rect x="${x(c.as_of) - 26}" y="${y - 9}" width="52" height="18" rx="4" fill="${col}"/>`;
      });
      const px = x(r.public_date);
      s += `<path d="M${px} ${y - 12} l7 12 l-7 12 l-7 -12z" fill="${css('--ink')}" stroke="#fff" stroke-width="2"/>`;
    });
    // 범례
    let lx = 0; const ly = top + rows.length * rowH + 30;
    Object.values(PH).forEach(([col, lab]) => {
      s += `<rect x="${lx}" y="${ly - 13}" width="26" height="16" rx="3" fill="${col}"/><text x="${lx + 34}" y="${ly}" font-size="16" fill="${css('--text-2')}">${lab}</text>`;
      lx += 34 + [...lab].reduce((w, ch) => w + (/[가-힣]/.test(ch) ? 16 : ch === ' ' ? 4.5 : 8), 0) + 32;
    });
    s += `<path d="M${lx + 7} ${ly - 15} l7 10 l-7 10 l-7 -10z" fill="${css('--ink')}"/><text x="${lx + 22}" y="${ly}" font-size="16" fill="${css('--text-2')}">사건 공개일</text>`;
    el.innerHTML = s + '</svg>';
  };

  /* 사후 적중 시험의 사례: manual.json options.hit_cases 로 고른 사건 운용사를 시간축 위에 한 줄씩 */
  CH['hit-cases'] = (el, slide) => {
    used(slide, 'hit.event_rows');
    const all = val('hit.event_rows') || [];
    const pick = (MOPT.hit_cases || []).map((id) => all.find((r) => r.id === id)).filter(Boolean);
    const rows = pick.length ? pick : all.slice(0, 2);
    const OUT = { early: (r) => `공개 ${r.lead_days}일 전 기준일에 짚음`, after: () => '공개 뒤 기준일에 짚음', missed: () => '짚지 못함', missing_item: () => '가정 분해에서 빠짐', incomplete: () => '채점 전' };
    const OUT_TONE = { early: 'good', after: 'warn', missed: 'bad', missing_item: 'bad', incomplete: 'neutral' };
    const W = el.clientWidth || 1100, L = 30, R = 30, H = 132, yb = 52;
    const t0 = day('2025-04-01'), t1 = day('2026-06-30');
    const x = (s) => L + (W - L - R) * Math.min(1, Math.max(0, (day(s) - t0) / (t1 - t0)));
    let h = '';
    rows.forEach((r) => {
      const tone = OUT_TONE[r.outcome] || 'neutral';
      let s = `<svg class="chart" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}">`;
      s += `<line x1="${L}" x2="${W - R}" y1="${yb}" y2="${yb}" stroke="${css('--n-200')}" stroke-width="2"/>`;
      const px = x(r.public_date);
      s += `<line x1="${px}" x2="${px}" y1="${yb - 34}" y2="${yb + 30}" stroke="${css('--ink')}" stroke-width="2"/>`;
      s += `<path d="M${px} ${yb - 12} l9 12 l-9 12 l-9 -12z" fill="${css('--ink')}" stroke="#fff" stroke-width="2"/>`;
      s += `<text x="${px + 14}" y="${yb - 20}" font-size="18" font-weight="700" fill="${css('--ink')}">사건 공개 ${r.public_date}</text>`;
      if (r.agent_visible_date && r.agent_visible_date !== r.public_date) {
        const ax = x(r.agent_visible_date);
        s += `<line x1="${ax}" x2="${ax}" y1="${yb - 34}" y2="${yb + 30}" stroke="${css('--n-500')}" stroke-width="2" stroke-dasharray="5 5"/>`;
        s += `<text x="${ax + 10}" y="${yb - 20}" font-size="17" fill="${css('--text-2')}">공시 자료에 반영 ${r.agent_visible_date}</text>`;
      }
      r.cases.forEach((c) => {
        const cx = x(c.as_of), t = ST_TONE[c.verdict];
        s += t ? `<circle cx="${cx}" cy="${yb}" r="13" fill="${css(`--${t}-solid`)}" stroke="#fff" stroke-width="3"/>`
               : `<circle cx="${cx}" cy="${yb}" r="12" fill="#fff" stroke="${css('--n-400')}" stroke-width="2.5" stroke-dasharray="4 4"/>`;
        s += `<text x="${cx}" y="${yb + 44}" font-size="17" font-weight="600" fill="${css('--text-2')}" text-anchor="middle">${c.as_of}</text>`;
        s += `<text x="${cx}" y="${yb + 68}" font-size="18" font-weight="700" fill="${t ? css(`--${t}-fg`) : css('--text-3')}" text-anchor="middle">${t ? ST_KO[c.verdict] : '채점 전'}</text>`;
      });
      s += '</svg>';
      h += `<div class="hc"><div class="hc-h"><b>${esc(r.manager)}</b><span class="chip plain neutral">${HIT_TYPE[r.event_type] || r.event_type}</span><span class="hc-w">${esc(r.what || '')}</span>`
        + `<span class="chip ${tone} hc-o">${(OUT[r.outcome] || OUT.incomplete)(r)}</span></div>${s}</div>`;
    });
    el.innerHTML = h;
  };

  CH.pit = (el, slide) => {
    used(slide, 'pit.columns'); used(slide, 'pit.rows');
    const cols = val('pit.columns') || [], rows = val('pit.rows') || [];
    const fmt = (m, v) => {
      if (v == null) return '–';
      if (['max_position_weight', 'turnover_ttm', 'held_8q_share', 'raum_change_pct'].includes(m)) return `${(v * 100).toFixed(1)}%`;
      if (m === 'n_equity_positions') return `${v}개`;
      if (m === 'adv_sma_borrowings') return v ? '보고' : '없음';
      if (m === 'option_rows' || m === 'adv_disclosures') return `${v}건`;
      if (m === 'key_person_departures') return `${v}명`;
      return String(v);
    };
    let h = `<table class="pit"><colgroup><col style="width:270px">${cols.map(() => '<col>').join('')}</colgroup><thead><tr><th></th>${cols.map((c) => `<th><div class="d">${c.as_of}</div><div class="p">13F ${c.periods[c.periods.length - 1]}</div><span class="chip plain ${REC_TONE[c.recommendation]}">${REC_KO[c.recommendation]}</span></th>`).join('')}</tr></thead><tbody>`;
    rows.forEach((r) => {
      h += `<tr><td class="rl"><span class="id">${r.id}</span>${esc(r.label)}</td>`;
      r.cells.forEach((c) => {
        const tone = ST_TONE[c.status] || 'neutral';
        h += `<td><div class="cell ${tone}"><b>${fmt(r.metric, c.value)}</b><span>${ST_KO[c.status] || c.status}</span></div></td>`;
      });
      h += '</tr>';
    });
    el.innerHTML = h + '</tbody></table>';
  };

  CH.repeat = (el, slide) => {
    used(slide, 'judge.repeat_review'); used(slide, 'judge.repeat_watch'); used(slide, 'judge.repeat_n');
    const nr = +val('judge.repeat_review'), nw = +val('judge.repeat_watch');
    const cells = [...Array(nr).fill('REVIEW'), ...Array(nw).fill('WATCH')];
    const tone = { REVIEW: 'bad', WATCH: 'warn' };
    let h = `<div class="label" style="margin-bottom:8px">Akre 같은 입력 ${esc(disp('judge.repeat_n'))} 반복의 권고</div><div style="display:flex;gap:2px">`;
    cells.forEach((c) => {
      h += `<div style="flex:1;height:18px;border-radius:4px;background:${css(`--${tone[c]}-solid`)}"></div>`;
    });
    h += `</div><div style="display:flex;gap:2px;margin-top:6px;font-size:18px;font-weight:600">`;
    h += `<div style="flex:${nr};color:${css('--bad-fg')}">${REC_KO.REVIEW} ${esc(disp('judge.repeat_review'))}</div>`;
    h += `<div style="flex:${nw};color:${css('--warn-fg')};white-space:nowrap;text-align:right">${REC_KO.WATCH} ${esc(disp('judge.repeat_watch'))}</div></div>`;
    el.innerHTML = h;
  };

  CH['pit-notes'] = (el, slide) => {
    used(slide, 'pit.columns'); used(slide, 'pit.rows');
    const rows = val('pit.rows') || [];
    const pctf = (v) => `${(v * 100).toFixed(1)}%`;
    const items = ['turnover_ttm', 'max_position_weight'].map((m) => {
      const r = rows.find((x) => x.metric === m);
      if (!r) return '';
      const a = r.cells[0], b = r.cells[r.cells.length - 1];
      return `<li><b>${r.id} ${esc(r.label)}</b><br>${pctf(a.value)} → ${pctf(b.value)}, 마지막 점검에서 ${ST_KO[b.status]}</li>`;
    });
    el.innerHTML = `<ul class="dots small">${items.join('')}</ul>`;
  };

  CH.batch = (el, slide) => {
    used(slide, 'batch.rows');
    const rows = val('batch.rows') || [];
    const W = el.clientWidth || 1000, L = 190, R = 270, rowH = 36, top = 10;
    const end = Math.max(...rows.map((r) => r.end_s || 0));
    const max = Math.ceil(end / 600) * 600;
    const x = (s) => L + (W - L - R) * s / max;
    const H = top + rows.length * rowH + 44;
    const mmss = (t) => { t = Math.round(t); return t >= 60 ? `${Math.floor(t / 60)}분 ${t % 60}초` : `${t}초`; };
    let s = `<svg class="chart" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}">`;
    for (let m = 0; m <= max; m += 600) {
      s += `<line x1="${x(m)}" x2="${x(m)}" y1="${top}" y2="${top + rows.length * rowH}" stroke="${css('--n-100')}"/>`;
      s += `<text x="${x(m)}" y="${top + rows.length * rowH + 28}" font-size="16" fill="${css('--text-3')}" text-anchor="middle">${m / 60}분</text>`;
    }
    const firstRe = rows.findIndex((r) => r.batch !== rows[0].batch);
    rows.forEach((r, i) => {
      const y = top + i * rowH + rowH / 2;
      if (i === firstRe) s += `<line x1="0" x2="${W}" y1="${y - rowH / 2}" y2="${y - rowH / 2}" stroke="${css('--n-200')}"/>`;
      s += `<text x="0" y="${y + 6}" font-size="17" font-weight="600" fill="${css('--ink')}">${esc(r.short || r.name)}${r.batch !== rows[0].batch ? '<tspan font-weight="500" fill="' + css('--text-3') + '"> · 다시 실행</tspan>' : ''}</text>`;
      const col = r.status === 'failed' ? css('--bad-solid') : r.batch !== rows[0].batch ? css('--brand-solid') : css('--n-800');
      if (r.status === 'unchanged') {
        s += `<circle cx="${x(r.start_s)}" cy="${y}" r="6" fill="#fff" stroke="${css('--n-500')}" stroke-width="2"/>`;
      } else {
        s += `<rect x="${x(r.start_s)}" y="${y - 9}" width="${Math.max(4, x(r.end_s) - x(r.start_s))}" height="18" rx="4" fill="${col}"/>`;
      }
      const rec = r.status === 'failed' ? '실패' : r.status === 'unchanged' ? '새 공시 없음 · 지난 점검 사용' : `${mmss(r.end_s - r.start_s)} · ${REC_KO[r.recommendation] || ''}`;
      s += `<text x="${W - R + 16}" y="${y + 6}" font-size="16" fill="${r.status === 'failed' ? css('--bad-fg') : css('--text-2')}" font-weight="${r.status === 'failed' ? 600 : 500}">${rec}</text>`;
    });
    el.innerHTML = s + '</svg>';
  };

  CH.coverage = (el, slide) => {
    ['akre.coverage_ratio', 'akre.coverage_13f_usd', 'akre.coverage_raum_usd', 'akre.coverage_period', 'akre.coverage_raum_adv_date'].forEach((k) => used(slide, k));
    const r = val('akre.coverage_ratio') || 0;
    const d = (k) => esc((fact(k) || {}).display || '?');
    el.innerHTML = `<div style="display:flex;gap:3px;height:44px">`
      + `<div style="flex:${r};background:${css('--brand-solid')};border-radius:6px;color:#fff;font-weight:700;font-size:20px;display:flex;align-items:center;padding-left:16px">13F 주식 ${d('akre.coverage_13f_usd')} · ${d('akre.coverage_ratio')}</div>`
      + `<div style="flex:${1 - r};background:${css('--n-150')};border-radius:6px;color:${css('--text-2')};font-weight:600;font-size:20px;display:flex;align-items:center;padding-left:16px">13F에 나오지 않는 나머지</div></div>`
      + `<div class="xs muted" style="margin-top:10px">규제 기준 운용자산 ${d('akre.coverage_raum_usd')}(Form ADV ${d('akre.coverage_raum_adv_date')} 제출) 대비 13F ${d('akre.coverage_period')} 분기말 주식 보유액. 위탁 가이드라인의 단일 종목 한도는 KIC 계좌 기준이라 13F 값은 대리 지표다.</div>`;
  };

  /* 현황 쪽: 위탁운용사 한 곳을 네모 하나로(국내 운용사는 다른 색) */
  CH.kicdots = (el, slide) => {
    ['kic.ext_managers', 'kic.ext_domestic'].forEach((k) => used(slide, k));
    const n = val('kic.ext_managers') || 0, dom = val('kic.ext_domestic') || 0;
    let s = '<div class="kd">';
    for (let i = 0; i < n; i += 1) s += `<i${i >= n - dom ? ' class="d"' : ''}></i>`;
    el.innerHTML = s + '</div>';
  };

  /* 현황 쪽: 총 운용자산과 위탁운용 자산을 같은 눈금의 막대 둘로(기준 시점을 막대마다 적는다) */
  CH.kicbars = (el, slide) => {
    ['kic.ext_aum', 'kic.aum', 'kic.ext_asof', 'kic.aum_asof'].forEach((k) => used(slide, k));
    const ext = val('kic.ext_aum') || 0, all = val('kic.aum') || 0;
    const r = all > 0 ? Math.min(1, ext / all) : 0;
    const d = (k) => esc((fact(k) || {}).display || '?');
    el.innerHTML = `<div class="kb"><div class="kb-row"><div class="kb-bar all" style="width:100%"><span>KIC 총 운용자산 · ${d('kic.aum_asof')}</span><b>${d('kic.aum')}</b></div></div>`
      + `<div class="kb-row"><div class="kb-bar ext" style="width:${(r * 100).toFixed(2)}%"><span>위탁운용 · ${d('kic.ext_asof')}</span></div><b class="kb-out">${d('kic.ext_aum')}</b></div></div>`;
  };

  /* 현황 쪽: KIC 총 운용자산 가운데 위탁운용 자산 */
  CH.kicshare = (el, slide) => {
    ['kic.ext_aum', 'kic.aum', 'kic.ext_asof', 'kic.aum_asof'].forEach((k) => used(slide, k));
    const ext = val('kic.ext_aum') || 0, all = val('kic.aum') || 0;
    const r = all > 0 ? Math.min(1, ext / all) : 0;
    const d = (k) => esc((fact(k) || {}).display || '?');
    const hgt = Number(el.dataset.h) || 64;
    el.innerHTML = `<div style="display:flex;gap:4px;height:${hgt}px">`
      + `<div style="flex:${r};background:${css('--brand-solid')};border-radius:8px;color:#fff;font-weight:700;font-size:24px;display:flex;align-items:center;padding-left:22px;white-space:nowrap">위탁운용 ${d('kic.ext_aum')}</div>`
      + `<div style="flex:${1 - r};background:${css('--n-150')};border-radius:8px;color:${css('--text-2')};font-weight:600;font-size:24px;display:flex;align-items:center;padding-left:22px;white-space:nowrap">그 밖의 운용자산</div></div>`;
  };

  /* 표 */
  const TB = {};
  TB.traps = (el, slide) => {
    used(slide, 'judge.traps');
    el.innerHTML = (val('judge.traps') || []).map((t) => `<tr><td>${esc(t.model)}</td><td>${esc(t.author)}</td><td class="r">${t.trap_trials}번 중 ${t.trap_ok}번</td><td class="r">${t.ctrl_trials}번 중 ${t.ctrl_ok}번</td></tr>`).join('');
  };
  TB['hit-unflagged'] = (el, slide) => {
    used(slide, 'hit.fu_rows');
    const pc = (x) => (x == null ? '-' : `${x < 0 ? '−' : '+'}${Math.abs(x * 100).toFixed(1)}%`);
    el.innerHTML = (val('hit.fu_rows') || []).map((r) => `<tr><td>${esc(r.name)}</td><td>${esc(r.as_of)}</td><td class="r">${pc(r.net)}</td><td class="r">${pc(r.raum)}</td></tr>`).join('');
  };
  TB['hit2-events'] = (el, slide) => {  // 사건 운용사별 1차·2차 결과와 처음 짚은 기준일
    used(slide, 'hit2.rows');
    const tone = (t) => (t === '공개 전' ? 'good' : t === '놓침' ? 'bad' : 'warn');
    el.innerHTML = (val('hit2.rows') || []).map((r) => `<tr><td>${esc(r.name)}</td><td class="xs">${esc(r.type)}</td><td>${esc(r.public_date)}</td>`
      + `<td><span class="chip plain ${tone(r.r1)}">${esc(r.r1)}</span></td><td><span class="chip plain ${tone(r.r2)}">${esc(r.r2)}</span></td>`
      + `<td>${r.first ? esc(r.first) : '-'}</td><td class="r">${r.lead == null ? '-' : `${r.lead}일`}</td></tr>`).join('');
  };
  TB['hit2-alarms'] = (el, slide) => {  // 대조군에서 약화 이상으로 판정된 기준일
    used(slide, 'hit2.fa_rows');
    const pc = (x) => (x == null ? '-' : `${x < 0 ? '−' : '+'}${Math.abs(x * 100).toFixed(1)}%`);
    el.innerHTML = (val('hit2.fa_rows') || []).map((r) => `<tr><td>${esc(r.name)}</td><td>${esc(r.as_of)}</td><td>${esc(r.r1)} → ${esc(r.r2)}</td>`
      + `<td class="r">${pc(r.net)}</td><td class="r">${pc(r.raum)}</td></tr>`).join('');
  };
  TB['eval-index'] = (el, slide) => {  // 쪽 이름을 지금 쪽 번호로 바꿔 적는다. 가리키는 쪽이 모두 빠진 줄은 싣지 않는다
    used(slide, 'appx.eval_index');
    el.innerHTML = (val('appx.eval_index') || []).map((r) => {
      const at = (r.slides || []).map((t) => PAGE[t]).filter(Boolean).map((p) => (p.appx ? `부록 ${p.appx}` : String(p.n)));
      if (!at.length) return '';
      return `<tr><td class="pgs">${at.join(' · ')}</td><td>${esc(r.what)}</td><td class="xs">${r.files.map(esc).join(' · ')}</td><td class="xs">${esc(r.script)}</td></tr>`;
    }).join('');
  };
  function oss(el, slide) {
    const groups = [['software', '소프트웨어'], ['design', '디자인'], ['agent_material', '에이전트 참고 자료'], ['data', '자료']];
    const col = (gs) => gs.map(([k, t]) => { used(slide, `oss.${k}`); return `<div class="oss-group"><h3>${t}</h3><ul>${(val(`oss.${k}`) || []).map((x) => `<li><span>${esc(x.name)}${x.used_for ? `<small>${esc(String(x.used_for).split(/[.。]/)[0].slice(0, 60))}</small>` : ''}</span><span>${esc(x.license.split('(')[0].split(',')[0].trim())}</span></li>`).join('')}</ul></div>`; }).join('<div style="height:24px"></div>');
    el.innerHTML = `<div>${col([groups[0]])}</div><div>${col([groups[2]])}</div><div>${col([groups[1], groups[3]])}</div>`;
  }

  /* 시연 주소·QR(빌드 때만 들어온다) */
  function demo(slide) {
    const boxes = slide.querySelectorAll('[data-demo]');
    if (!boxes.length) return;
    const has = D.demo && D.demo.url;
    boxes.forEach((box) => {
      const a = box.querySelector('[data-demo-link]'), q = box.querySelector('[data-demo-qr]');
      if (has) {
        if (a) { a.href = D.demo.url; a.textContent = D.demo.url; }
        if (q) q.innerHTML = D.demo.qr_svg || '';
      } else {
        if (a) { a.removeAttribute('href'); a.textContent = '시연 주소는 빌드 때 .env 의 접근 코드로 채운다'; }
        if (q) q.innerHTML = '<span class="ph">PLACEHOLDER · 시연 QR</span>';
      }
    });
    if (!has) report.placeholders.push({ key: 'demo.url', label: '시연 주소와 QR', slide: slide.dataset.title });
  }

  /* 쪽 아래 출처 */
  function sources(slide) {
    const foot = slide.querySelector('.foot');
    if (!foot) return;
    foot.querySelector('.pg').textContent = String(PAGE[slide.dataset.title].n);
    const files = [];
    const add = (s) => { if (s && !files.includes(s)) files.push(s); };
    (slide.__keys || new Set()).forEach((k) => {
      const f = fact(k);
      if (!f || f.placeholder || !f.source) return;
      if (f.cite) { add(f.cite); return; }  // 손으로 채운 값: 문서 이름만 싣는다(주소는 manual.json 에)
      String(f.source).split(' + ').forEach((part, i) => {
        let s = part.split('#')[0].trim().replace(/^runs\(앱 루트, 저장소 밖\)\//, 'runs/');
        const tok = s.split(/\s+/)[0];
        if (/[\/]/.test(tok) && /\.(json|jsonl|py|md|txt)$|\/$|\*/.test(tok)) add(tok);
        else if (i === 0) add(s.split('(')[0].trim());
      });
    });
    const extra = foot.querySelector('.src').dataset.srcExtra;
    if (extra) files.push(extra);
    if (slide.__shots) files.push('화면: 빌드 때 미리보기 서버에서 찍은 캡처');
    const outside = files.some((s) => s.startsWith('runs/'));
    foot.querySelector('.src').innerHTML = files.length ? `<b>자료</b> ${files.map(esc).join(' · ')}${outside ? ' (runs/ 는 서버의 실행 기록, 저장소 밖)' : ''}` : '';
  }

  /* 넘침 검사 */
  function overflow(slide) {
    const foot = slide.querySelector('.foot');
    const limit = foot ? foot.getBoundingClientRect().top : slide.getBoundingClientRect().bottom;
    const sr = slide.getBoundingClientRect();
    slide.querySelectorAll('.body *, h1, .lead, .kicker').forEach((e) => {
      if (e.closest('.foot')) return;
      const r = e.getBoundingClientRect();
      if (r.height === 0) return;
      if (r.bottom > limit + 1 || r.right > sr.right - 40 + 1) report.overflow.push({ slide: slide.dataset.title, el: e.className || e.tagName, bottom: Math.round(r.bottom - sr.top), right: Math.round(r.right - sr.left) });
    });
    slide.querySelectorAll('.card, .shot').forEach((e) => {
      if (e.scrollHeight > e.clientHeight + 2 || e.scrollWidth > e.clientWidth + 2) report.overflow.push({ slide: slide.dataset.title, el: 'inner:' + e.className, sh: e.scrollHeight, ch: e.clientHeight });
    });
  }

  async function main() {
    prune();
    const slides = [...document.querySelectorAll('.slide')];
    number(slides);
    slides.forEach((s) => { fill(s); shots(s); demo(s); });
    try { await document.fonts.ready; } catch (e) { /* */ }
    slides.forEach((s) => {
      s.querySelectorAll('[data-chart]').forEach((el) => { const f = CH[el.dataset.chart]; if (f) f(el, s); else report.missing.push('chart:' + el.dataset.chart); });
      s.querySelectorAll('[data-table]').forEach((el) => { const f = TB[el.dataset.table]; if (f) f(el, s); });
      s.querySelectorAll('[data-oss]').forEach((el) => oss(el, s));
    });
    await Promise.all([...document.images].map((im) => im.complete ? 0 : new Promise((r) => { im.addEventListener('load', r); im.addEventListener('error', r); })));
    slides.forEach((s) => sources(s));
    await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
    slides.forEach(overflow);
    report.stale = [...new Set(report.stale)];
    report.pages = slides.length;
    report.titles = slides.map((s) => s.dataset.title);
    window.__deckReport = report;
    window.__deckReady = true;
  }
  main();
})();
