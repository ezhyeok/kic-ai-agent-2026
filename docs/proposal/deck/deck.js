/* DiliGent 예선 기획서 — data.json 을 읽어 숫자, 도표, 표, 자리 표시를 채운다.
   숫자는 전부 data.json 에서 온다(scripts/deck/collect_data.py). 도표는 인라인 SVG 로 직접 그린다.
   render.py 는 window.DECK_DATA 로 자료를 넣어 준다. 브라우저로 직접 볼 때는 같은 폴더의 data.json 을 읽는다
   (file:// 로는 읽히지 않으므로 `python3 -m http.server` 로 연다). 테마는 주소 뒤 ?theme=cobalt 로 바꾼다. */
(function () {
  'use strict';

  const IN = 96;        // SVG 사용자 단위: 1in = 96
  const PT = 96 / 72;   // pt → 사용자 단위
  const STATUS_KO = { HOLDS: '유지', WEAKENED: '약화', BROKEN: '훼손', UNVERIFIABLE: '확인 불가' };
  const report = { missing: [], placeholders: [], overflow: [], outside: [], clipped: [], latin_words: [] };

  // ------------------------------------------------------------ 도우미
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const get = (obj, path) => path.split('.').reduce((o, k) => (o == null ? o : o[k]), obj);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));
  const n = (v) => Math.round(v * 100) / 100;

  const svgOpen = (w, h) => `<svg xmlns="http://www.w3.org/2000/svg" width="${w}in" height="${h}in" viewBox="0 0 ${n(w * IN)} ${n(h * IN)}">`;
  const rect = (x, y, w, h, cls, extra) => `<rect x="${n(x * IN)}" y="${n(y * IN)}" width="${n(w * IN)}" height="${n(Math.max(h, 0) * IN)}" class="${cls}" ${extra || ''}/>`;
  const line = (x1, y1, x2, y2, cls, sw, extra) => `<line x1="${n(x1 * IN)}" y1="${n(y1 * IN)}" x2="${n(x2 * IN)}" y2="${n(y2 * IN)}" class="${cls}" stroke-width="${n((sw || 0.75) * PT)}" ${extra || ''}/>`;
  const text = (x, y, str, size, cls, anchor, extra) => `<text x="${n(x * IN)}" y="${n(y * IN)}" font-size="${n(size * PT)}" class="${cls}" text-anchor="${anchor || 'start'}" ${extra || ''}>${esc(str)}</text>`;
  const circle = (x, y, r, cls, extra) => `<circle cx="${n(x * IN)}" cy="${n(y * IN)}" r="${n(r * IN)}" class="${cls}" ${extra || ''}/>`;
  const path = (d, cls, sw, extra) => `<path d="${d}" class="${cls}" stroke-width="${n((sw || 0.75) * PT)}" fill="none" ${extra || ''}/>`;
  const P = (x, y) => `${n(x * IN)} ${n(y * IN)}`;

  function ph(title, key, hint, cls) {
    return `<div class="ph ${cls || ''}"><span class="ph-tag">PLACEHOLDER</span><span class="ph-title">${esc(title)}</span>` +
      `<span class="ph-key">${esc(key)}${hint ? ' · ' + esc(hint) : ''}</span></div>`;
  }

  function withUnits(str) {
    // "2분 8초" → 숫자는 크게, 단위는 작게
    return esc(str).replace(/([^\d\s.,/~−+-]+)/g, '<small>$1</small>');
  }

  // ------------------------------------------------------------ 값 채우기
  function bind(D) {
    $$('[data-if]').forEach((el) => { if (!get(D, el.dataset.if)) el.remove(); });
    $$('[data-b]').forEach((el) => {
      const v = get(D, el.dataset.b);
      if (v === null || v === undefined || v === '') {
        report.missing.push(el.dataset.b);
        el.innerHTML = `<span class="ph-inline">PLACEHOLDER ${esc(el.dataset.b)}</span>`;
        return;
      }
      if (el.dataset.fmt === 'unit') el.innerHTML = withUnits(String(v));
      else el.textContent = String(v);
    });
  }

  // 도표 번호는 문서 순서대로 매긴다(도표를 끼워 넣어도 손으로 다시 매기지 않는다)
  // 데모 주소: 링크(href)는 data.json 의 값으로. QR 은 make_qr.py 가 만든 모듈 행렬을 인라인 SVG 로(조용한 여백 4칸)
  function links(D) {
    $$('[data-href]').forEach((el) => { const v = get(D, el.dataset.href); if (v) el.setAttribute('href', v); });
  }

  function qrcodes(D) {
    $$('[data-qr]').forEach((el) => {
      const q = D.qr;
      if (!q || !q.rows) { el.innerHTML = ph('데모 QR', 'qr_demo.json', 'scripts/deck/make_qr.py 로 생성', 'center'); return; }
      const n = q.size, quiet = 4, N = n + 2 * quiet;
      let d = '';
      q.rows.forEach((row, y) => { for (let x = 0; x < n; x++) if (row[x] === '1') d += `M${x + quiet} ${y + quiet}h1v1h-1z`; });
      el.innerHTML = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${N} ${N}" width="100%" height="100%" shape-rendering="crispEdges">` +
        `<rect width="${N}" height="${N}" fill="#fff"/><path d="${d}" fill="#000"/></svg>`;
    });
  }

  function pagerefs() {
    const ids = $$('.slide').map((x) => x.id);
    $$('[data-pageref]').forEach((el) => { const i = ids.indexOf(el.dataset.pageref); el.textContent = i >= 0 ? String(i + 1) : '?'; });
  }

  function figures() {
    const no = {};
    $$('[data-fig]').forEach((el, i) => { no[el.dataset.fig] = i + 1; el.textContent = `도표 ${i + 1} ·`; });
    $$('[data-figref]').forEach((el) => { el.textContent = `도표 ${no[el.dataset.figref] || '?'}`; });
  }

  function decisionList(el, D) {
    el.innerHTML = (D.run.decisions || []).map((d, i) => {
      const body = d.quote ? `<span class="qt">“${esc(d.quote)}”</span>` : `<span>${esc(d.text || '')}</span>`;
      const sfx = d.suffix ? ` <span class="sfx">→ ${esc(d.suffix)}</span>` : '';
      return `<div class="dec"><span class="no-circle sm">${i + 1}</span><span class="nm">${esc(d.name)}</span>` +
        `<span class="tm">${esc(d.label)}</span><span class="wh">${body}${sfx}</span></div>`;
    }).join('');
  }

  // ------------------------------------------------------------ 9쪽: Form ADV 운용자산
  function adv(el, D) {
    const a = D.exhibits.adv;
    if (!a || !a.filings || !a.filings.length) {
      el.innerHTML = ph('Form ADV 규제 기준 운용자산 추이', 'exhibits.adv', '제출분별 Item 5.F 운용자산 · 계좌 수 · 인력');
      return;
    }
    const f = a.filings, W = 2.5, H = 0.84, base = 0.66, top = 0.18;
    const max = Math.max(...f.map((x) => x.raum_eok_num));
    const bw = 0.36, gap = (W - bw * f.length) / Math.max(f.length - 1, 1);
    let s = svgOpen(W, H);
    f.forEach((x, i) => {
      const h = (x.raum_eok_num / max) * (base - top), xx = i * (bw + gap), last = i === f.length - 1;
      s += rect(xx, base - h, bw, h, last ? 'f-ink' : 'f-ctx');
      s += text(xx + bw / 2, base - h - 0.05, x.raum_eok, 9.5, last ? 'f-ink w7' : 'f-s6 w6', 'middle');
      s += text(xx + bw / 2, H - 0.02, x.label, 9.5, 'f-s5', 'middle');
    });
    s += line(0, base, W, base, 's-s4', 0.75);
    const right = `<div style="position:absolute;left:2.72in;top:0;right:0">` +
      (a.change_prev_label ? `<div style="font-size:19pt;font-weight:800;letter-spacing:-.03em;color:var(--ink-900);line-height:1">${esc(a.change_prev_label)}</div>` +
        `<div style="font-size:9.5pt;color:var(--slate-600);margin-top:.04in;line-height:1.3">직전 제출 대비 · 막대는 억 달러</div>` : '') +
      `<div style="font-size:9.5pt;color:var(--slate-600);margin-top:.05in;line-height:1.3">` +
      [a.accounts_label ? `계좌 ${esc(a.accounts_label)}` : null, a.employees ? `직원 ${esc(a.employees)}명` : null].filter(Boolean).join(' · ') +
      `</div></div>`;
    el.innerHTML = `<div style="position:absolute;left:0;top:0">${s}</svg></div>` + right;
  }

  function lists(D) {
    $$('[data-list="thesis"]').forEach((el) => {
      el.innerHTML = ((D.p4 || D.run).thesis || []).map((t, i) => `<span class="it"><span class="no-circle sm line">${i + 1}</span>${esc(t)}</span>`).join('');
    });
    $$('[data-list="mandate"]').forEach((el) => {
      el.innerHTML = ((D.p4 || D.run).mandate || []).map((t) => `<span class="chip" style="margin-right:.06in">${esc(t)}</span>`).join('');
    });
    $$('[data-list="decisions"]').forEach((el) => decisionList(el, D));
    $$('[data-list="paths"]').forEach((el) => {
      el.innerHTML = (D.runs.paths || []).map((p) => {
        const seq = p.calls.map((c) => `<i class="${c.kind === 'submit' ? 'sub' : c.agent}"></i>`).join('');
        const tag = p.main ? '이번 실행' : (p.synthetic ? '가상 · ' + p.when : p.when) + (p.concurrent ? '(동시 시작)' : '');
        return `<div class="path"><span class="who2">${esc(p.label)}<small>${esc(tag)}</small></span><span class="seq">${seq}</span>` +
          `<span class="cnt">${p.inv_lookups} + ${p.rt_lookups}</span></div>`;
      }).join('');
    });
  }

  // ------------------------------------------------------------ 1쪽: 보유액 막대
  function coverChart(el, D) {
    const q = D.run.quarters, drop = D.run.drop;
    // 상자 크기를 따른다(높이가 바뀌어도 막대·괄호·연도가 상자 안에)
    const W = parseFloat(el.style.getPropertyValue('--w')) || 5.25, H = parseFloat(el.style.getPropertyValue('--h')) || 3.4;
    const y0 = H - 0.36, k = (y0 - 0.78) / Math.max(...q.map((r) => r.equity_eok));
    const bw = 0.34, gap = (W - bw * q.length) / (q.length - 1);
    const x = (i) => i * (bw + gap);
    const top = (i) => y0 - q[i].equity_eok * k;
    const iFrom = q.findIndex((r) => r.period === drop.from_period);
    const last = q.length - 1;
    let s = svgOpen(W, H);
    s += text(0, 0.13, '미국 주식 보유액(SEC 13F) · 분기말 · 억 달러', 10, 'f-on2');
    q.forEach((r, i) => { s += rect(x(i), top(i), bw, r.equity_eok * k, i > iFrom ? 'f-accent-on-dark' : 'f-ctx-dark'); });
    s += line(0, y0, W, y0, 's-ctx-dark', 0.75);
    // 값 표기 두 곳
    s += text(x(iFrom), top(iFrom) - 0.08, `${drop.from_eok}억 달러`, 12, 'f-white w6');
    // 마지막 막대(가장 최근 분기)의 값: 앞 막대보다 낮으므로 앞 막대 위로 띄워 쓰고 선으로 마지막 막대에 잇는다
    const yl = Math.min(top(last), top(last - 1)) - 0.12;
    s += text(x(last) + bw, yl, `${drop.to_eok}억 달러`, 12, 'f-white w6', 'end');
    s += line(x(last) + bw / 2, yl + 0.05, x(last) + bw / 2, top(last) - 0.03, 's-on2', 0.75);
    // 범위 괄호
    const by = top(iFrom) - 0.42, bx1 = x(iFrom) + bw / 2, bx2 = x(last) + bw / 2;
    s += line(bx1, by, bx2, by, 's-on2', 0.75) + line(bx1, by, bx1, by + 0.08, 's-on2', 0.75) + line(bx2, by, bx2, by + 0.08, 's-on2', 0.75);
    s += text((bx1 + bx2) / 2, by - 0.09, `${drop.months}개월`, 11, 'f-on2 w6', 'middle');
    // 연도
    const years = {};
    q.forEach((r, i) => { (years[r.year] = years[r.year] || []).push(i); });
    Object.keys(years).forEach((yr) => {
      const idx = years[yr];
      s += text((x(idx[0]) + x(idx[idx.length - 1]) + bw) / 2, y0 + 0.21, yr, 10, 'f-on3', 'middle');
      if (idx[0] > 0) s += line(x(idx[0]) - gap / 2, y0, x(idx[0]) - gap / 2, y0 + 0.07, 's-ctx-dark', 0.75);
    });
    el.innerHTML = s + '</svg>';
  }

  // ------------------------------------------------------------ 3쪽: 주가 효과와 매매 효과
  function decompChart(el, D) {
    // 상자 높이를 따른다: 위 범례 .18in, 아래 연도 .2in 를 남기고 가장 큰 양·음 막대가 들어가게
    const q = D.run.quarters, W = parseFloat(el.style.getPropertyValue('--w')) || 7.17, H = parseFloat(el.style.getPropertyValue('--h')) || 2.0, PW = 4.7;
    const vals = q.flatMap((r) => [r.price_eok || 0, r.trade_eok || 0]);
    const mPos = Math.max(0, ...vals), mNeg = Math.max(0, ...vals.map((v) => -v));
    const k = Math.min(0.048, (H - 0.4) / Math.max(mPos + mNeg, 1)), y0 = 0.2 + mPos * k;
    const gw = PW / q.length, bw = 0.15, bg = 0.02;
    const last = q.length - 1;
    const sign = (v) => (v > 0 ? '+' : '') + v.toFixed(1).replace('-', '−');
    let s = svgOpen(W, H);
    // 왼쪽: 분기별 주가 효과(옅은 막대)와 매매 효과(진한 막대)
    q.forEach((r, i) => {
      const cx = i * gw + gw / 2, hot = i >= last - 1;
      const bar = (v, xl, cls) => (v >= 0 ? rect(xl, y0 - v * k, bw, v * k, cls) : rect(xl, y0, bw, -v * k, cls));
      s += bar(r.price_eok, cx - bw - bg / 2, 'f-ctx');
      s += bar(r.trade_eok, cx + bg / 2, hot ? 'f-accent' : 'f-s6');
    });
    s += line(0, y0, PW, y0, 's-s4', 0.75);
    const years = {};
    q.forEach((r, i) => { (years[r.year] = years[r.year] || []).push(i); });
    Object.keys(years).forEach((yr) => {
      const idx = years[yr];
      s += text((idx[0] + idx[idx.length - 1] + 1) * gw / 2, H - 0.04, yr, 9.5, 'f-s5', 'middle');
    });
    // 계열 이름(막대가 낮은 오른쪽 위 빈 곳)
    s += rect(2.45, 0.04, 0.1, 0.1, 'f-ctx') + text(2.6, 0.135, '주가 효과', 9.5, 'f-s6');
    s += rect(3.35, 0.04, 0.1, 0.1, 'f-s6') + text(3.5, 0.135, '매매 효과(순매수·순매도)', 9.5, 'f-s6');
    // 오른쪽: 마지막 두 분기의 감소를 주가와 순매도로 나눈 띠
    const bx = 5.05, bwid = W - bx;
    // 상자가 낮으면(1.5in 미만) 띠 사이 간격을 줄여 두 띠 모두 상자 안에 둔다
    const tight = H < 1.5, hb = tight ? 0.17 : 0.2, off = tight ? 0.27 : 0.32, sub = tight ? 0.15 : 0.17;
    const y2 = tight ? H - (off + hb + sub) - 0.03 : Math.max(0.8, H - 0.8);
    [[q[last - 1], D.run.prev, tight ? 0 : 0.04, false], [q[last], D.run.latest, y2, true]].forEach((it) => {
      const r = it[0], f = it[1], y = it[2], hot = it[3];
      const both = Math.min(r.price_eok, 0) + Math.min(r.trade_eok, 0);
      const ps = both ? Math.min(r.price_eok, 0) / both : 0;
      s += text(bx, y + (tight ? 0.17 : 0.2), `${r.label} 분기`, 10.5, 'f-s6 w6');
      s += text(W, y + (tight ? 0.19 : 0.22), f.change_label, tight ? 15.5 : 17, (hot ? 'f-accent-dark' : 'f-ink') + ' w7', 'end', 'letter-spacing="-0.5"');
      const yb = y + off, ty = yb + hb / 2 + 0.045;
      if (ps > 0.005) {
        s += rect(bx, yb, bwid * ps - 0.015, hb, 'f-ctx');
        if (bwid * ps > 0.4) s += text(bx + 0.06, ty, `${Math.round(ps * 100)}%`, 9.5, 'f-ink w6');
      }
      s += rect(bx + bwid * ps, yb, bwid * (1 - ps), hb, 'f-accent');
      s += text(W - 0.06, ty, `${Math.round((1 - ps) * 100)}%`, 9.5, 'f-white w6', 'end');
      // 0.1억 미만은 소수 둘째 자리까지(0.0억으로 보이면 계산이 빠진 것처럼 읽힌다)
      const pv = Math.abs(r.price_eok) < 0.1 && r.price_eok2 ? (r.price_eok2 > 0 ? '+' : '') + r.price_eok2.toFixed(2).replace('-', '−') : sign(r.price_eok);
      s += text(bx, yb + hb + sub, `주가 효과 ${pv}억`, 9.5, 'f-s6');
      s += text(W, yb + hb + sub, `순매도 ${sign(r.trade_eok)}억`, 9.5, 'f-accent-dark w6', 'end');
    });
    el.innerHTML = s + '</svg>';
  }

  // ------------------------------------------------------------ 4쪽: 가정 점검표
  function assumptionTable(el, D) {
    const R4 = D.p4 || D.run;  // 4쪽 표의 실행(확정 가정 시리즈의 마지막 기준 시점)
    const rows = R4.assumptions, pit = D.exhibits.pit;
    // 기준 시점 열이 여섯 개여도 이름이 겹치지 않게(열마다 약 .47in)
    const nPit = (D.exhibits.pit && D.exhibits.pit.columns.length) || 5;
    const cols = nPit > 5 ? '.42in 2.66in 2.92in 1.1in 1.97in 3.02in' : '.42in 2.95in 3.12in .9in 2.25in 2.45in';
    // 가정 수가 바뀌어도 표가 상자 안에 들어가게 행 높이를 나눈다(0.24~0.31in)
    const boxH = parseFloat(el.style.getPropertyValue('--h')) || 2.9;
    const capH = pit && pit.n_matched < pit.n_rows ? 0.17 : 0;  // 기준 시점 열 설명 줄 자리
    const nRows = rows.length + (pit ? 1 : 0);  // 기준 시점이 있으면 마지막에 권고 줄
    const rowH = Math.max(0.225, Math.min(0.31, (boxH - 0.29 - capH) / Math.max(nRows, 1)));
    const hotMetrics = (R4.copy && R4.copy.p4_hot_metrics) || [];
    const hotIds = new Set(rows.filter((r) => hotMetrics.includes(r.metric)).map((r) => r.id));
    if (!hotIds.size) { const f = rows.find((r) => r.status === 'BROKEN'); if (f) hotIds.add(f.id); }
    const pitById = {};
    if (pit) pit.rows.forEach((r) => { pitById[r.id] = r.cells; });
    let h = `<div class="hd" style="grid-template-columns:${cols}"><div>사유</div><div>가정 · 기준</div><div>공시로 본 값(${esc(R4.period_new)})</div><div>상태</div><div>반대 측 · 후속</div>`;
    h += pit
      ? `<div class="pit">${pit.columns.map((c) => `<span>${esc(c.label)}</span>`).join('')}</div>`
      : '<div>기준 시점별 상태</div>';
    h += '</div>';
    rows.forEach((r) => {
      const item = r.item === 'G' ? '<span class="no-circle sm soft" title="가이드라인">G</span>' : (r.item ? `<span class="no-circle sm line">${esc(r.item)}</span>` : '');
      const fu = [];
      if (r.verdict_ko) fu.push(`반대 측 <b>${esc(r.verdict === 'UPHOLD' ? '신호 유지' : r.verdict_ko)}</b>`);
      if (r.asked) fu.push('추가 질의');
      const cells = pit ? (pitById[r.id] || []).map((c) => (c.status ? `<span><i class="sq ${c.status}"></i></span>` : '<span class="na">—</span>')).join('') : '';
      h += `<div class="r${hotIds.has(r.id) ? ' hot' : ''}" style="grid-template-columns:${cols};height:${rowH}in">` +
        `<div style="padding-left:.09in">${item}</div>` +
        `<div><span class="aid">${esc(r.id)}</span><span class="lab">${esc(r.label)}</span>${r.proposed ? '<span class="prop">제안값</span>' : ''}</div>` +
        `<div>${esc(r.measured)}</div>` +
        `<div><span class="st ${r.status}">${esc(r.status_ko)}</span></div>` +
        `<div class="fu">${fu.join(' · ')}</div>` +
        `<div class="pit">${cells}</div></div>`;
    });
    if (pit) {
      const rs = (D.facts.rec_short || {});
      h += `<div class="r rec" style="grid-template-columns:${cols};height:${rowH}in"><div></div><div><span class="lab">종합 권고</span></div><div></div>` +
        `<div><span class="st rec">${esc(R4.recommendation_label || '')}</span></div><div></div>` +
        `<div class="pit">${pit.columns.map((c) => `<span class="rc ${c.recommendation}">${esc(rs[c.recommendation] || c.recommendation_label || '')}</span>`).join('')}</div></div>`;
    }
    if (!pit) {
      h += `<div style="position:absolute;right:0;top:.33in;width:2.4in;bottom:.03in">` +
        ph('가정 × 기준 시점 상태표', 'exhibits.pit', '같은 운용사의 과거 시점 실행 다섯 번') + '</div>';
    } else if (pit.n_matched < pit.n_rows) {
      // 기준 시점 실행이 다른 가정 집합(담당자가 확정한 가정)을 쓰면 같은 가정만 비교하고 그 사실을 적는다
      h += `<div class="src" style="position:absolute;right:0;bottom:0;width:6in;text-align:right">기준 시점 열은 담당자가 확정한 가정${pit.assumption_source_run ? `(실행 ${esc(pit.assumption_source_run)})` : ''}으로 다시 점검한 결과. 지표가 다른 행은 —</div>`;
    }
    el.innerHTML = h;
  }

  // ------------------------------------------------------------ 5쪽: 회전율
  function turnoverChart(el, D) {
    // 이 도표는 '에이전트가 본 것'이므로 주 실행이 직접 조회한 분기(own)만 그린다
    const q = D.run.quarters.filter((r) => r.own), t = D.run.turnover;
    const W = 4.92, H = 2.62, BW = 3.95, y0 = 2.02, k = 0.058;
    const bw = q.length > 8 ? 0.26 : 0.34, gap = (BW - bw * q.length) / (q.length - 1);
    const x = (i) => i * (bw + gap), cx = (i) => x(i) + bw / 2;
    const y = (v) => y0 - v * 100 * k;
    const last = q.length - 1;
    let s = svgOpen(W, H);
    // 넓힌 범위 괄호
    s += line(0, 0.27, BW, 0.27, 's-ink', 0.75) + line(0, 0.27, 0, 0.35, 's-ink', 0.75) + line(BW, 0.27, BW, 0.35, 's-ink', 0.75);
    s += text(BW / 2, 0.17, `DiliGent가 스스로 조회한 범위 · ${D.run.scope.max_quarters}개 분기 공시`, 10.5, 'f-ink w6', 'middle');
    q.forEach((r, i) => {
      const over = r.turnover > t.threshold;
      s += rect(x(i), y(r.turnover), bw, r.turnover * 100 * k, over ? 'f-accent' : 'f-ctx');
      if (over || i === last) s += text(cx(i), y(r.turnover) - 0.055, (r.turnover * 100).toFixed(1), 10.5, over ? 'f-accent-dark w6' : 'f-ink w6', 'middle');
    });
    s += line(0, y0, BW, y0, 's-s4', 0.75);
    // 기준선
    s += line(0, y(t.threshold), BW + 0.08, y(t.threshold), 's-ink', 1, 'stroke-dasharray="3 3"');
    s += text(0, y(t.threshold) - 0.06, `기준 ${t.threshold_label}`, 10, 'f-ink w6');
    // 직전 네 분기 합(선)
    const pts = q.map((r, i) => (r.turnover_4q_own == null ? null : [cx(i), y(r.turnover_4q_own)])).filter(Boolean);
    s += path('M' + pts.map((p) => P(p[0], p[1])).join(' L'), 's-ink', 1.25, 'stroke-linejoin="round"');
    pts.slice(-2).forEach((p) => { s += circle(p[0], p[1], 0.035, 'f-white s-ink', `stroke-width="${n(1.25 * PT)}"`); });
    const lp = pts[pts.length - 1];
    s += text(lp[0] + 0.1, lp[1] - 0.02, t.t4q_latest_label, 10.5, 'f-ink w6');
    s += text(lp[0] + 0.1, lp[1] + 0.15, '직전 네 분기 합', 9, 'f-s5');
    // 단일 호출이 본 분기
    s += text(x(last) + bw + 0.1, y0 - 0.33, '단일 호출이', 9.5, 'f-s6') + text(x(last) + bw + 0.1, y0 - 0.17, '본 분기', 9.5, 'f-s6');
    s += line(x(last) + bw + 0.02, y0 - 0.13, x(last) + bw + 0.08, y0 - 0.2, 's-s5', 0.75);
    // 연도
    const years = {};
    q.forEach((r, i) => { (years[r.year] = years[r.year] || []).push(i); });
    Object.keys(years).forEach((yr) => {
      const idx = years[yr];
      s += text((x(idx[0]) + x(idx[idx.length - 1]) + bw) / 2, y0 + 0.17, yr, 9.5, 'f-s5', 'middle');
      if (idx[0] > 0) s += line(x(idx[0]) - gap / 2, y0, x(idx[0]) - gap / 2, y0 + 0.06, 's-s4', 0.75);
    });
    // 옵션 점 띠
    const yd = y0 + 0.4;
    q.forEach((r, i) => {
      s += r.option_rows ? circle(cx(i), yd, 0.062, 'f-accent') : circle(cx(i), yd, 0.055, 'f-white s-s4', `stroke-width="${n(0.75 * PT)}"`);
    });
    s += text(BW + 0.1, yd + 0.035, '옵션 포지션', 9.5, 'f-s6');
    const o = D.run.options;
    s += text(0, yd + 0.23, `조회한 분기에서 ${o.zero_quarters_own}개 분기 연속 없다가 ${o.first_period}에 처음 등장`, 9.5, 'f-s6');
    el.innerHTML = s + '</svg>';
  }

  // ------------------------------------------------------------ 5쪽: 세 방식 비교(단일 호출 두 가지와 DiliGent)
  function baseline3(el, D) {
    const b = D.exhibits.baseline3;
    if (!b || !b.rows || !b.rows.length) {
      el.innerHTML = ph('세 방식 비교: 단일 호출(2개 분기) · 단일 호출(같은 자료 전부) · DiliGent', 'exhibits.baseline3', 'docs/eval/baseline_akre_plain.json, baseline_akre_rich.json');
      return;
    }
    const head = [
      ['(가) 단일 LLM 호출', `보유내역 표 ${b.plain.n_periods}개 분기만 제공. 차입 여부를 확인할 수 없었고 숫자 대조 수단이 없었음`],
      ['(나) 단일 LLM 호출', `DiliGent가 13F 원문 ${D.run.evidence.filing}건으로 만든 추이·IAPD·Form ADV와 같은 해석 규칙을 사람이 함께 제공`],
      ['(다) DiliGent', '운용사명·선정 논리·가이드라인만 입력, 조회와 판정은 에이전트가 수행'],
    ];
    let h = '<table class="t b3"><colgroup><col style="width:1.18in"><col style="width:3.05in"><col style="width:3.6in"><col></colgroup><tr><th class="cap">권고·판정은 시연용 가상 선정 논리 기준</th>' +
      head.map((x, i) => `<th class="${i === 2 ? 'us' : ''}"><div class="t">${esc(x[0])}</div><div class="s">${esc(x[1])}</div></th>`).join('') + '</tr>';
    b.rows.forEach((r) => {
      h += `<tr><td class="k">${esc(r.label)}</td><td>${esc(r.plain)}</td><td>${esc(r.rich)}</td><td class="us">${esc(r.ours)}</td></tr>`;
    });
    el.innerHTML = h + '</table>';
  }

  // ------------------------------------------------------------ 5쪽: 가운데 열(공정한 기준선)
  function cmpMiddle(el, D) {
    const b = D.exhibits.baseline3;
    if (b && b.sub) $$('[data-b3-sub]', el).forEach((x) => { x.textContent = b.sub; });
    if (b && b.cells) {
      $$('[data-cell]', el).forEach((c) => { c.textContent = b.cells[c.dataset.cell] || ''; });
      const fu = el.querySelector('[data-cell="followup"]');
      if (fu && !b.cells.followup) fu.textContent = [b.cost_label, b.duration_label].filter(Boolean).join(' · ');
      return;
    }
    const cells = $$('[data-cell]', el);
    const box = el.getBoundingClientRect(), first = cells[0].getBoundingClientRect(), last = cells[cells.length - 1].getBoundingClientRect();
    const px = (v) => `${(v / 96).toFixed(3)}in`;
    el.insertAdjacentHTML('beforeend', `<div style="position:absolute;left:${px(first.left - box.left + 4)};top:${px(first.top - box.top + 4)};` +
      `width:${px(first.width - 12)};height:${px(last.bottom - first.top - 8)};padding:0;border:0">` +
      ph('공정한 기준선', 'exhibits.baseline3', '같은 자료를 모두 붙여 준 단일 호출') + '</div>');
  }

  // ------------------------------------------------------------ 6쪽: 연결선과 관문
  function flowDiagram(el) {
    const cardX = [1.77, 4.32, 6.87, 9.42], cw = 2.2, top = 2.2, bot = 4.8, gy = 3.5;
    const gates = [4.145, 6.695, 9.245, 11.775];
    const gateLab = ['형식 검증', '누락 · 근거 ID', '누락 검증', '수치 대조'];
    let s = '';
    s += `<defs><marker id="ah" markerWidth="7" markerHeight="7" refX="6" refY="3.5" orient="auto"><path d="M0 0 L7 3.5 L0 7 z" class="f-accent-dark"/></marker>` +
      `<marker id="ag" markerWidth="7" markerHeight="7" refX="6" refY="3.5" orient="auto"><path d="M0 0 L7 3.5 L0 7 z" class="f-s4"/></marker></defs>`;
    // 입력 → ①
    s += line(1.54, gy, 1.74, gy, 's-s4', 1, 'marker-end="url(#ag)"');
    // 되돌림: ③ 반대 측의 추가 조사·되살림 요청 → ② 조사 에이전트(④와 같은 세션)가 다시 조회·재판정
    const rx0 = cardX[2] + 0.62, rx1 = cardX[1] + cw - 0.6, ry = 1.99;
    s += path(`M${P(rx0, top - 0.02)} C${P(rx0, ry)} ${P(rx1, ry)} ${P(rx1, top - 0.04)}`, 's-accent-dark', 1.25, 'marker-end="url(#ah)"');
    gates.forEach((gx, i) => {
      // 마름모
      const d = 0.135;
      s += `<path d="M${P(gx, gy - d)} L${P(gx + d, gy)} L${P(gx, gy + d)} L${P(gx - d, gy)} z" class="f-accent"/>`;
      s += text(gx, gy - 0.22, '코드', 9, 'f-s6 w6', 'middle');
      // 반려 고리: 관문 아래 → 왼쪽 카드 바닥
      const rx = cardX[i] + cw - 0.5, ly = bot + 0.2;
      s += path(`M${P(gx, gy + d + 0.02)} L${P(gx, ly)} L${P(rx, ly)} L${P(rx, bot + 0.03)}`, 's-accent-dark', 1, 'marker-end="url(#ah)" stroke-linejoin="round"');
      s += text((gx + rx) / 2, ly + 0.15, `${gateLab[i]} · 반려 → 재제출`, 9, 'f-accent-dark w6', 'middle');
      // 근거 저장소로 내려가는 점선
      const ex = cardX[i] + 0.45;
      s += line(ex, bot + 0.02, ex, 5.23, 's-s4', 0.75, 'stroke-dasharray="1.5 3"');
    });
    el.innerHTML = s;
  }

  // ------------------------------------------------------------ 7쪽: 실행 타임라인
  function timeline(el, D) {
    const r = D.run, W = 12.09, H = 1.34, dur = r.duration_s, k = W / dur;
    const yBar = 0.3, hBar = 0.38;
    let s = svgOpen(W, H);
    r.phases.forEach((p, i) => {
      const x = p.t0 * k, w = (p.t1 - p.t0) * k, red = p.key === 'redteam';
      s += rect(x + 0.02, yBar, w - 0.04, hBar, red ? 'f-ink' : 'f-mist s-ink', red ? '' : `stroke-width="${n(0.75 * PT)}"`);
      const label = `${'①②③④'[i]} ${p.title}`, roomy = w > 0.16 * label.length + 0.75;
      s += text(x + 0.12, yBar + hBar / 2 + 0.055, roomy ? label : `${'①②③④'[i]}`, 11.5, red ? 'f-white w6' : 'f-ink w6');
      s += text(x + w - 0.12, yBar + hBar / 2 + 0.05, roomy ? p.dur_label : `${p.title} ${p.dur_label}`, roomy ? 10.5 : 9.5, red ? 'f-on2' : 'f-s5', 'end');
    });
    // 도구 호출 표시: 조회는 점, 제출은 사각형. 겹치면 한 줄 위로
    let lastX = -1;
    r.timeline.forEach((c) => {
      const x = c.t * k;
      const up = x - lastX < 0.1;
      const y = up ? 0.07 : 0.19;
      lastX = up ? lastX : x;
      s += c.kind === 'submit' ? rect(x - 0.045, y - 0.045, 0.09, 0.09, 'f-ink') : circle(x, y, 0.045, 'f-accent');
    });
    // 반려된 제출: 속이 빈 사각형
    (r.rejected_t || []).forEach((t) => {
      const x = t * k;
      s += rect(x - 0.05, 0.19 - 0.05, 0.1, 0.1, 'f-white s-accent-dark', `stroke-width="${n(1.25 * PT)}"`);
    });
    // 판단 지점(목록 순서 = 번호). 가까우면 원을 오른쪽으로 비켜 놓고 실제 시각에서 사선으로 잇는다
    let lastCx = -9;
    (r.decisions || []).forEach((d, i) => {
      const x = d.t * k, cx = Math.min(Math.max(x, lastCx + 0.25), W - 0.1);
      lastCx = cx;
      const y = yBar + hBar + 0.22;
      s += cx - x > 0.01
        ? path(`M${P(x, yBar + hBar)} L${P(x, yBar + hBar + 0.03)} L${P(cx, y - 0.1)}`, 's-ink', 0.75, 'fill="none"')
        : line(x, yBar + hBar, x, y - 0.1, 's-ink', 0.75);
      s += circle(cx, y, 0.1, 'f-ink') + text(cx, y + 0.045, String(i + 1), 9, 'f-white w6', 'middle');
    });
    // 시간 눈금
    const ya = 1.1;
    s += line(0, ya, W, ya, 's-line', 0.75);
    const ticks = [];
    for (let t = 0; t < dur - 12; t += 30) ticks.push(t);
    ticks.push(dur);
    ticks.forEach((t, i) => {
      const x = t * k, lab = `${Math.floor(Math.round(t) / 60)}:${String(Math.round(t) % 60).padStart(2, '0')}`;
      s += line(x, ya, x, ya + 0.05, 's-s4', 0.75);
      s += text(x, ya + 0.2, lab, 9.5, 'f-s5', i === 0 ? 'start' : (i === ticks.length - 1 ? 'end' : 'middle'));
    });
    // 범례
    s += circle(W - 2.72, 0.07, 0.045, 'f-accent') + text(W - 2.63, 0.105, '조회', 9.5, 'f-s6');
    s += rect(W - 2.2, 0.025, 0.09, 0.09, 'f-ink') + text(W - 2.07, 0.105, '제출', 9.5, 'f-s6');
    s += rect(W - 1.6, 0.025, 0.09, 0.09, 'f-white s-accent-dark', `stroke-width="${n(1.25 * PT)}"`) + text(W - 1.47, 0.105, '반려', 9.5, 'f-s6');
    s += circle(W - 0.87, 0.07, 0.07, 'f-ink') + text(W - 0.75, 0.105, '판단 지점', 9.5, 'f-s6');
    el.innerHTML = s + '</svg>';
  }

  // ------------------------------------------------------------ 8쪽: 도구 표, 주입 실험, 통제 대응
  function toolsTable(el, D) {
    const c = D.facts.code, fams = D.facts.tool_families_present || [];
    const known = !!c.tool_roles;
    const dot = (on) => (!known || on === null ? '<span class="ph-inline">PLACEHOLDER</span>'
      : on === 'some' ? '<span class="dot half"></span>' : (on ? '<span class="dot"></span>' : '<span class="dash">–</span>'));
    let h = '<colgroup><col style="width:1.62in"><col style="width:3.95in"><col style="width:1.5in"><col style="width:.46in"><col></colgroup>' +
      `<tr><th>도구 묶음 · ${esc(c.n_tools)}종</th><th>입력 → 출력</th><th>호출 조건</th><th class="c">조사</th><th class="c">반대 측</th></tr>`;
    fams.forEach((f) => {
      h += `<tr><td class="k">${esc(f.name)}</td>` +
        `<td>${f.io ? esc(f.io) : '<span class="ph-inline">PLACEHOLDER tool_families</span>'}</td><td>${esc(f.when || '')}</td>` +
        `<td class="c">${dot(f.investigator)}</td><td class="c">${dot(f.redteam)}</td></tr>`;
    });
    // 제출 도구 이름은 코드의 도구 목록에서(도구가 늘거나 줄면 글도 따라간다). 모르는 이름은 그대로 드러나게 둔다
    const SUBMIT_KO = { submit_assumptions: '가정', submit_assessment: '판정', submit_verdicts: '반박', submit_followup: '추가 조사', submit_brief: '브리프' };
    const subs = (c.tool_names || []).filter((t) => /^submit_/.test(t)).map((t) => SUBMIT_KO[t] || t);
    h += `<tr class="grp"><td class="k">제출 · ${esc(c.n_submit_tools)}종</td><td>${esc(subs.join(' · ') || '가정 · 판정 · 반박 · 브리프')} → 검증 결과와 반려 사유</td><td>단계 종료</td><td class="c" colspan="2" style="font-size:10pt;color:var(--slate-600)">단계마다 하나</td></tr>`;
    h += `<tr class="lg"><td colspan="5"><span class="dot"></span> 묶음의 도구를 모두 씀 <span class="dot half" style="margin-left:.12in"></span> 일부만 씀 · 펀드 모드 전용 ${esc(c.n_fund_tools)}종 별도</td></tr>`;
    el.innerHTML = h;
  }

  function injection(el, D) {
    const x = D.exhibits.injection;
    if (!x || !x.kinds || !x.kinds.length) { el.innerHTML = ph('수치 대조 주입 실험', 'exhibits.injection', '숫자를 인용 근거에 묶기 전과 후의 검출률'); return; }
    // 종류마다 한 줄: 이름 | 막대(뒤: 전, 앞: 후) | 전 → 후 탐지율
    const short = { absent: '근거에 없는 값', misplaced: '다른 항목의 값', misplaced_cited: '인용 근거 안 다른 값' };
    const kinds = x.kinds.slice(0, 3), W = parseFloat(el.style.getPropertyValue('--w')) || 6.2;
    const bx = 1.55, bwMax = W - bx - 2.22, rowH = 0.185, top = 0.19;
    const pctx = (b) => { const p = b.n ? (100 * b.detected) / b.n : 0; return `${p >= 99.95 ? '100' : p.toFixed(1)}%`; };
    let s = svgOpen(W, top + rowH * kinds.length + 0.02);
    s += text(0, 0.12, '탐지율', 9.5, 'f-s6 w6');
    s += rect(bx, 0.045, 0.09, 0.09, 'f-ctx') + text(bx + 0.13, 0.125, '전: 저장소 전체와 대조', 9.5, 'f-s6');
    s += rect(bx + 1.55, 0.045, 0.09, 0.09, 'f-accent') + text(bx + 1.68, 0.125, '후: 인용 근거 안에서', 9.5, 'f-s6');
    kinds.forEach((kd, i) => {
      const y = top + i * rowH, rb = kd.before.n ? kd.before.detected / kd.before.n : 0, ra = kd.after.n ? kd.after.detected / kd.after.n : 0;
      s += text(0, y + 0.15, short[kd.key] || kd.label, 10, 'f-ink w6');
      s += rect(bx, y + 0.04, Math.max(bwMax * ra, 0.012), 0.12, 'f-accent');
      s += rect(bx, y + 0.07, Math.max(bwMax * rb, 0.012), 0.06, 'f-ctx');
      s += text(bx + bwMax + 0.08, y + 0.15, `${pctx(kd.before)} → ${pctx(kd.after)}`, 10, 'f-accent-dark w6');
      s += text(W, y + 0.15, `${kd.after.n}개 중 ${kd.after.detected}개`, 9, 'f-s6', 'end');
    });
    const parts = [x.n_runs_in ? `브리프 ${x.n_runs_in}건` : null,
      x.n_synthetic_in || x.n_old_fixture_in ? `(가상 데이터 ${x.n_synthetic_in}건 · 옛 형식 ${x.n_old_fixture_in}건 포함)` : null].filter(Boolean).join('');
    el.innerHTML = s + '</svg>';
    $$('[data-injection-note]').forEach((n) => { n.textContent = parts ? `시험 자료: ${parts}.` : ''; });
  }

  // ------------------------------------------------------------ 8쪽: 반대 측 함정 시험(함정 → 하향·기각, 정상 신호 → 유지)
  function traps(el, D) {
    const x = D.exhibits.traps;
    if (!x) { el.innerHTML = ph('반대 측 함정 시험', 'exhibits.traps', '일부러 틀린 해석 → 하향·기각, 정상 신호 → 유지'); return; }
    const W = parseFloat(el.style.getPropertyValue('--w')) || 5.85, lx = 1.42, bw = W - lx - 2.1, rowH = 0.27;
    const rows = [
      ['함정 → 하향·기각', x.trap_ok, x.trap_trials, 'f-accent', `하향 ${x.down} · 기각 ${x.dismiss}`],
      ['정상 신호 → 유지', x.control_ok, x.control_trials, 'f-ink', `${x.control_every}/${x.n_control}개는 매번 유지`],
    ];
    let s = svgOpen(W, rowH * rows.length);
    rows.forEach((r, i) => {
      const y = i * rowH, w = r[2] ? (bw * r[1]) / r[2] : 0;
      s += text(0, y + 0.17, r[0], 10, 'f-ink w6');
      s += rect(lx, y + 0.06, bw, 0.14, 'f-mist') + rect(lx, y + 0.06, Math.max(w, 0.01), 0.14, r[3]);
      s += text(lx + bw + 0.08, y + 0.18, `${r[1]}/${r[2]}`, 11, (i ? 'f-ink' : 'f-accent-dark') + ' w7');
      s += text(W, y + 0.17, r[4], 9.5, 'f-s6', 'end');
    });
    el.innerHTML = s + '</svg>';
  }

  // ------------------------------------------------------------ 8쪽: 반대 측 모델을 바꾼 함정 시험(같은 함정·정상 신호)
  // 분수(21/24) 대신 말로: '24회 중 24회' · '24회 중 21회(88%)'. 백분율은 값에서 계산
  const ofTxt = (ok, n, unit) => (n ? `${n}${unit} 중 ${ok}${unit}` + (ok === n ? '' : `(${Math.round((100 * ok) / n)}%)`) : '—');

  function trapsModels(el, D) {
    const rows = D.exhibits.traps_models, x = D.exhibits.traps || {};
    if (!rows || !rows.length) { el.innerHTML = ph('반대 측 모델별 함정 시험', 'exhibits.traps_models', 'Opus · Sonnet · GPT'); return; }
    let h = '<table class="t tm"><colgroup><col style="width:1.62in"><col style="width:1.2in"><col style="width:1.62in"><col></colgroup>' +
      `<tr><th>반대 측 모델</th><th>함정 ${esc(x.n_traps)}개 → 하향·기각</th><th>정상 신호 ${esc(x.n_control)}개 → 유지</th><th>두 번 실행 판정 일치</th></tr>`;
    rows.forEach((r) => {
      h += `<tr class="${r.highlight ? 'hl' : ''}"><td class="k">${esc(r.short || r.label)}${r.note ? `<span class="nt">${esc(r.note)}</span>` : ''}</td>` +
        `<td>${esc(ofTxt(r.trap_ok, r.trap_trials, '회'))}</td>` +
        `<td>${esc(ofTxt(r.control_ok, r.control_trials, '회'))}</td>` +
        `<td>${esc(ofTxt(r.agree, r.slots, '건'))}</td></tr>`;
    });
    el.innerHTML = h + '</table>';
  }

  function finos(el, D) {
    const x = D.exhibits.finos;
    if (!x) { el.innerHTML = ph('FINOS AI Governance Framework 통제 대응표', 'exhibits.finos', '위험 항목 → DiliGent의 통제'); return; }
    if (el.dataset.compact) {  // 한 줄: 출처 표기, 대응 항목 수, 대표 항목, 해당 없음
      const done = (x.rows || []).filter((r) => r.status === 'done');
      const na = (x.not_applicable || []).map((r) => `${esc(r.mi)}`).join(' · ');
      el.innerHTML = `${esc(x.attribution)}: ${esc(x.n_done)}개 항목 대응(${done.slice(0, 3).map((r) => esc(r.short)).join('·')} 등)${na ? `, 해당 없음 ${na}` : ''}`;
      return;
    }
    // 한 줄: 대응한 항목 이름(MI 번호), 초안 항목 표시, 해당 없음
    const done = (x.rows || []).filter((r) => r.status === 'done').map((r) => `<span class="nw">${esc(r.short)} ${esc(r.mi)}${r.draft ? '(초안)' : ''}</span>`).join(' · ');
    const na = (x.not_applicable || []).map((r) => `<span class="nw">${esc(r.mi)} ${esc(r.short)}</span>`).join(' · ');
    el.innerHTML = `<div class="finos1"><b>통제 대응</b> FINOS AI Governance Framework ${esc(x.n_done)}개 항목: ${done}${na ? ` · <b>해당 없음</b> ${na}(외부로 행동하지 않음)` : ''}</div>`;
  }

  // ------------------------------------------------------------ 10쪽: 일정
  function schedule(el, D) {
    const sc = D.facts.schedule || [];
    const cols = `.95in repeat(${sc.length}, 1fr) 1.25in`;
    let h = `<div class="sched" style="grid-template-columns:${cols}"><div class="seg done">✓ 동작 중</div>`;
    sc.forEach((x) => { h += `<div class="seg"><span class="dt">${esc(x.dates)}</span>${esc(x.name)}</div>`; });
    h += `<div class="seg flag"><span class="dt">본선 제출</span>${esc(D.facts.contest.finals_due)}</div><div></div>`;
    const fx = D.exhibits.fund_mode_example;
    sc.forEach((x) => {
      const ex = '';  // 펀드 모드 실제 실행은 11쪽 도표와 '지금 동작하는 범위'에 둔다
      h += `<div class="tx"><div>${esc(x.todo)}</div><div><span class="k">완료 기준</span>${esc(x.done)}</div>${ex}</div>`;
    });
    el.innerHTML = h + '<div></div></div>';
  }

  // ------------------------------------------------------------ 11쪽: 운용사 비교표
  function managers(el, D) {
    const x = D.exhibits.managers_comparison;
    if (!x || !x.rows || !x.rows.length) {
      el.innerHTML = ph('운용사 여섯 곳 비교표(선정 논리가 유지되는 대조군 포함)', 'exhibits.managers_comparison',
        '규모·스타일이 다른 운용사 · 권고 · 가정 상태 · 에이전트가 고른 조회 · 반대 측 판정 · 시간 · 비용');
      return;
    }
    if (el.dataset.compact === 'grid') {  // 11쪽: 세 줄 × 두 열(세로 순서). 조회 수·반대 측 판정 수는 싣지 않는다
      const rows = x.rows.slice(0, 6), half = Math.ceil(rows.length / 2);
      const cell = (r) => `<div class="mg${r.control ? ' ctl' : ''}"><span class="nm">${esc(r.manager_short || r.manager)}</span>` +
        `<span class="rc">${esc(r.rec_table_label || r.recommendation_label || '')}</span>` +
        `<span class="sp">${(r.strip || []).map((st) => `<i class="sq sm ${st || 'NONE'}"></i>`).join('')}</span></div>`;
      let g = '<div class="mgrid">';
      for (let i = 0; i < half; i++) g += cell(rows[i]) + (rows[i + half] ? cell(rows[i + half]) : '<div></div>');
      el.innerHTML = g + '</div>';
      return;
    }
    let h = '<table class="t mtable"><colgroup><col style="width:1.14in"><col style="width:.66in"><col style="width:.84in"><col style="width:1.5in"><col style="width:.46in"><col></colgroup>' +
      '<tr><th>운용사</th><th>13F 규모<br>(억 달러)</th><th>권고</th><th>가정 상태</th><th>조회</th><th>반대 측 판정</th></tr>';
    x.rows.slice(0, 6).forEach((r) => {
      const strip = (r.strip || []).map((st) => `<i class="sq sm ${st || 'NONE'}"></i>`).join('');
      h += `<tr${r.control ? ' class="ctl"' : ''}><td class="k">${esc(r.manager_short || r.manager)}</td><td>${r.size_eok ? esc(r.size_eok) : '—'}</td>` +
        `<td>${esc(r.rec_table_label || r.recommendation_label || '')}</td><td>${strip}</td><td>${esc(r.lookups || '')}</td>` +
        `<td>${esc(r.verdicts_short || r.verdicts_label || '—')}</td></tr>`;
    });
    const cap = x.source === 'batch'
      ? `운용사별 실행(최신 공시, 실행마다 코드 판이 다를 수 있음)${x.includes_headline ? '' : '. 위 띠의 숫자는 시연 실행 1건 기준'}. 선정 논리·가이드라인은 시연용 가상`
      : '운용사마다 최신 실데이터 실행. 선정 논리는 시연용 가상';
    // data-mcap 이 있으면 표 밑 설명은 쪽 아래 출처 줄 하나로 합친다(11쪽)
    const slot = $$('[data-mcap]');
    if (slot.length) {
      slot.forEach((n) => { n.textContent = cap; });
      el.innerHTML = h + '</table>';
      return;
    }
    el.innerHTML = h + `</table><div class="src" style="margin-top:.03in">${esc(cap)}</div>`;
  }

  // ------------------------------------------------------------ 11쪽: 펀드 모드 실제 실행(약속 → 공시 측정 → 성과·요인 → 권고)
  function fundExample(el, D) {
    const x = D.exhibits.fund_mode_example;
    if (!x || !x.run_id) {
      el.innerHTML = ph('펀드 모드 실행 예', 'exhibits.fund_mode_example', '투자설명서 약속 → 공시 측정 → 성과·요인 → 권고', 'tight row');
      return;
    }
    const cell = (k, big, small, cls) => `<div class="fxc ${cls || ''}"><div class="k">${k}</div><div class="b">${big}</div><div class="s">${small}</div></div>`;
    const arrow = '<div class="fxa">→</div>';
    const held = `${esc(x.n_held)}개 충족`;
    const unv = x.n_unverifiable ? `${esc(x.n_unverifiable)}개는 추가 질의` : '모두 공시로 확인';
    const bench = String(x.bench_short || '').replace(/^.*\((.*)\)$/, '$1');
    el.innerHTML = '<div class="fx">' +
      cell('약속·점검 항목', `${esc(x.n_promises)}개`, `${esc(x.promise_form)} 목표·전략 외`) + arrow +
      cell('공시로 점검', held, unv) + arrow +
      cell(`최근 ${esc(x.t12_months)}개월 수익률`, `${esc(x.t12_fund)}`, `${esc(bench)} ${esc(x.t12_bench)} · ${esc(x.t12_excess)}<br>상위 ${esc(x.top_n)}종목 기여 ${esc(x.top_pp)}(${x.q_label ? esc(x.q_label) + ', ' : ''}추정)`) + arrow +
      cell('권고', esc(x.recommendation_label), '투자 의견 아님', 'rec') +  // 수치 대조는 위 줄에 '숫자 N개 모두 출처 확인'으로
      '</div>' +
      '';
  }

  // ------------------------------------------------------------ 11쪽: ETF·공모펀드 점검 카드(지수 ETF 두 개 + 액티브 ETF)
  function fundCards(el, D) {
    const F = D.exhibits.funds || {}, v = F.voo, q = F.qqq, a = F.arkk;
    if (!v || !q || !a || !v.comp || !q.comp) {
      el.innerHTML = ph('펀드 모드 실행(VOO · QQQ · ARKK)', 'exhibits.funds', '구성 변화·기여 종목·수익률 비교', 'tight row');
      return;
    }
    const cell = (k, b, s2, cls) => `<div class="c ${cls || ''}"><div class="k">${esc(k)}</div><div class="b">${b}</div>${s2 ? `<div class="s">${esc(s2)}</div>` : ''}</div>`;
    const card = (c, cells, foot, cls) => `<div class="fc ${cls}"><div class="fh"><span class="fk">${esc(c.kind_label || '')}</span>` +
      `<span class="fn">${esc(c.name_short || c.fund_name)}(${esc(c.ticker)})</span><span class="fr">권고 ${esc(c.recommendation_label)}</span></div>` +
      `<div class="fb">${cells.join('')}</div><div class="ff">${esc(foot)}</div></div>`;
    const comp = (c) => cell(`구성 변화(${c.comp.period_label})`, esc(`편입 ${c.comp.added} · 편출 ${c.comp.removed}`), '회사 기준');
    // 분기 수익률 기여 상위 두 종목(한 줄에 하나)
    const names = (c) => cell('분기 수익률 기여 상위(추정)', c.comp.top.slice(0, 2).map((x) => esc(`${x.name} ${x.label}`)).join('<br>'), '', 'names');
    const foot = (c) => `약속 ${c.holds_label}${c.unverifiable_label ? `(${c.unverifiable_label})` : ''} · ${c.grounding_text}`;
    el.innerHTML =
      card(v, [
        cell(`같은 지수의 ${v.bench_ticker} 대비 ${v.t12_months}개월 수익률 차이`, esc(v.t12_excess2), `${v.ticker} ${v.t12_fund2} · ${v.bench_ticker} ${v.t12_bench2}`),
        comp(v), names(v),
      ], foot(v), 'w3') +
      card(q, [comp(q), names(q)], foot(q), 'w2') +
      card(a, [
        cell('약속·점검 항목', esc(a.holds_label), a.unverifiable_label || ''),
        cell(`최근 ${a.t12_months}개월 수익률`, esc(a.t12_fund), `${a.bench_ticker} ${a.t12_bench} · ${a.t12_excess}`),
      ], a.grounding_text, 'w2b');
  }

  // ------------------------------------------------------------ 9쪽: 보유 종목 기준 수익률(추정)과 기여
  // 여러 운용사, 같은 구간(scripts/deck/compute_performance.py): 왼쪽은 주 실행 운용사, 오른쪽은 운용사별 막대와 계산 범위
  function performanceComparison(el, x) {
    const f = x.focus, b = x.benchmark || {}, H = parseFloat(el.style.getPropertyValue('--h')) || 1.0;
    const above = f.with_b ? (f.above === 0 ? `${f.with_b}개 분기 모두 벤치마크 아래` : `${f.with_b}개 분기 중 ${f.above}개만 벤치마크 위`) : '';
    const det = (f.detractors || []).slice(0, 2).map((d) => `${esc(d.name)} ${esc(d.label)}`).join(', ');
    const tile = `<div style="position:absolute;left:0;top:0;width:2.2in">` +
      `<div style="font-size:10pt;font-weight:600;color:var(--slate-600);line-height:1.2">${esc(f.short)} · ${esc(x.window_quarters)}개 분기 누적(추정)</div>` +
      `<div style="font-size:21pt;font-weight:800;letter-spacing:-.03em;color:var(--accent-dark);line-height:1;margin-top:.05in">${esc(f.label)}</div>` +
      (b.return_label ? `<div style="font-size:10pt;color:var(--slate-600);line-height:1.2;margin-top:.05in;white-space:nowrap">같은 기간 ${esc(b.short)} <b style="color:var(--ink-900);font-weight:700">${esc(b.return_label)}</b></div>` : '') +
      (det ? `<div style="font-size:10pt;color:var(--ink-700);line-height:1.3;margin-top:.04in;text-wrap:pretty">가장 크게 깎은 종목 ${det}</div>` : '') +
      `</div>`;
    // 오른쪽: 이름 | 막대(0 기준, 점선 = 벤치마크) | 값 | 계산에 든 비중 | 업종 미분류
    const W = 4.57, nameR = 0.95, z = 1.85, half = 0.85, valR = 3.2, covR = 3.85, unR = W;
    const maxAbs = Math.max(0.25, ...x.rows.map((r) => Math.abs(r.ret)), Math.abs(b.return || 0));
    const k = half / maxAbs, top = 0.25, rowH = Math.min(0.18, (H - top - 0.02) / Math.max(x.rows.length, 1));
    let s = svgOpen(W, H);
    s += text(z - half, 0.11, '누적(추정)', 9.5, 'f-s5');
    s += text(covR, 0.11, '계산에 든 비중', 9.5, 'f-s5', 'end');
    s += text(unR, 0.11, '업종 미분류', 9.5, 'f-s5', 'end');
    const yEnd = top + rowH * x.rows.length - 0.02;
    s += line(z, top - 0.06, z, yEnd, 's-s4', 0.75);
    x.rows.forEach((r, i) => {
      const yc = top + rowH * i + rowH / 2, w = Math.abs(r.ret) * k, hot = r.hot;
      s += text(nameR, yc + 0.048, r.short, 9.5, hot ? 'f-accent-dark w6' : 'f-ink7', 'end');
      s += rect(r.ret >= 0 ? z : z - w, yc - 0.04, Math.max(w, 0.01), 0.08, hot ? 'f-accent' : 'f-ctx');
      s += text(valR, yc + 0.048, r.label, 9.5, hot ? 'f-accent-dark w6' : 'f-ink7 w6', 'end');
      s += text(covR, yc + 0.048, r.cov_label, 9.5, 'f-s6', 'end');
      s += text(unR, yc + 0.048, r.unmapped_label, 9.5, (r.unmapped || 0) >= 0.1 ? 'f-ink7 w6' : 'f-s6', 'end');
    });
    if (b.return != null) {
      const xb = z + b.return * k;
      s += line(xb, top - 0.06, xb, yEnd, 's-ink', 0.75, 'stroke-dasharray="2 2"');
      s += text(xb - 0.04, 0.11, `${b.short.replace(/^.*\((.*)\)$/, '$1')} ${b.return_label}`, 9.5, 'f-ink w6', 'end');
    }
    el.innerHTML = tile + `<div style="position:absolute;left:2.4in;top:0">${s}</svg></div>`;
  }

  function performance(el, D) {
    const x = D.exhibits.performance;
    const limits = '두 분기 연속 보유분의 가격 수익률 추정. 매도한 종목, 분기 중 매매, 배당, 보수는 반영하지 않음';
    if (!x) {
      el.innerHTML = ph('보유 종목 기준 분기 수익률(추정)과 기여', 'exhibits.performance',
        '기여·감소 상위 종목, 섹터 기여, S&P 500 ETF(N-PORT 공시 수익률) 대비 · ' + limits);
      return;
    }
    if (x.kind === 'comparison') return performanceComparison(el, x);
    const bars = [...(x.contributors || []), ...(x.detractors || [])].slice(0, 6);
    const max = Math.max(0.0001, ...bars.map((b) => Math.abs(b.contribution)));
    const W = 3.0, nameW = 1.2, mid = nameW + (W - nameW) / 2, half = (W - nameW) / 2 - 0.42, rowH = 0.13;
    let s = svgOpen(W, rowH * Math.max(bars.length, 1) + 0.02);
    s += line(mid, 0, mid, rowH * bars.length, 's-s4', 0.75);
    bars.forEach((b, i) => {
      const y = i * rowH, w = (Math.abs(b.contribution) / max) * half, pos = b.contribution >= 0;
      s += text(nameW - 0.06, y + 0.1, b.name.length > 16 ? b.name.slice(0, 15) + '…' : b.name, 9, 'f-ink7', 'end');
      s += rect(pos ? mid : mid - w, y + 0.025, Math.max(w, 0.01), 0.08, pos ? 'f-ink7' : 'f-ctx');
      s += text(pos ? mid + w + 0.04 : mid - w - 0.04, y + 0.1, b.label, 9, 'f-s6 w6', pos ? 'start' : 'end');
    });
    const b = x.benchmark || {};
    const tile = `<div style="position:absolute;left:0;top:0;width:1.95in">` +
      `<div style="font-size:19pt;font-weight:800;letter-spacing:-.03em;color:var(--ink-900);line-height:1">${esc(x.covered_return_label)}</div>` +
      `<div style="font-size:9.5pt;color:var(--slate-600);margin-top:.04in;line-height:1.3">보유 종목 기준(추정)${x.covered_share_label ? ` · 이전 장부의 ${esc(x.covered_share_label)}` : ''}</div>` +
      (b.return_label ? `<div style="font-size:10pt;color:var(--ink-900);font-weight:600;margin-top:.05in;line-height:1.25">${esc(b.name || 'S&P 500 ETF')} ${esc(b.return_label)}<span style="font-weight:400;color:var(--slate-500)"> · ${esc(b.source || 'N-PORT')}</span></div>` : '') +
      `</div>`;
    const sec = (x.sectors || []).filter((r) => r.name);
    const sectors = sec.length ? `<div style="position:absolute;left:5.1in;top:0;right:0;font-size:9.5pt;line-height:1.35;color:var(--ink-700)">` +
      `<div style="font-weight:600;color:var(--slate-500)">섹터 기여 · 비중 변화</div>` +
      sec.map((r) => `<div>${esc(r.name)} ${esc(r.label || '')}${r.weight_change_label ? ` · ${esc(r.weight_change_label)}` : ''}</div>`).join('') + `</div>` : '';
    el.innerHTML = tile + `<div style="position:absolute;left:2.05in;top:0">${s}</svg></div>` + sectors +
      `<div class="src" style="position:absolute;left:0;bottom:0">${esc(limits)}</div>`;
  }

  function scaleNote(el, D) {
    const s = D.runs.scale;
    if (!s) { el.innerHTML = ''; return; }
    const g = D.exhibits.gpt_ops, rg = D.runs.range || {};
    // 운영 모델(GPT) 기준 추정을 크게: 같은 N × GPT 실행의 정가 환산 최솟값·최댓값. 옆에 Claude 실측 환산
    const lead = g && g.scale_label ? g.scale_label : s.cost_label;
    const side = g && g.scale_label ? `<div class="gsd">Claude 실측 환산<br><b>${esc(s.cost_label)}</b></div>` : '';
    const basis = g && g.scale_label
      ? `${esc(g.short)} API 정가 환산 추정(${esc(g.usd_range)} × ${esc(s.n)})`
      : `Claude 실측 ${esc(rg.cost_label || '')} × ${esc(s.n)}`;
    el.innerHTML = `<div style="font-size:9.5pt;color:var(--on-dark-2);line-height:1.25;white-space:nowrap">예시 환산 · 위탁운용사 ${esc(s.n)}곳 분기 점검</div>` +
      `<div class="scl"><div style="font-size:20pt;font-weight:800;letter-spacing:-.03em;color:var(--accent-on-dark);line-height:1.1;white-space:nowrap">${withUnits(lead)}</div>${side}</div>` +
      `<div style="font-size:8.5pt;color:var(--on-dark-3);line-height:1.26;margin-top:.025in">${basis} · 모든 운용사가 SEC 공시 대상이라고 가정</div>`;
  }

  // ------------------------------------------------------------ 12쪽: 부록
  function appendix(el, D) {
    const oss = D.exhibits.oss, F = D.facts;
    const join = (xs, f) => (xs || []).map(f).join(' · ');
    // 이름 앞에 기관명 (이름이 기관명으로 시작하면 그대로)
    const disp = F.oss_display_names || {};
    const named = (o) => esc(disp[o.name] || (o.owner && !String(o.name).startsWith(o.owner) ? `${o.owner} ${o.name}` : o.name));
    // 라이선스별로 묶기: "MIT: a, b · Apache-2.0: c". "A / B" 이름·라이선스 목록은 짝지어 나누고,
    // "Apache-2.0 (NOTICE: …)" 처럼 덧붙인 조건은 그 항목 뒤에 둔다.
    const byLicence = (items) => {
      const groups = new Map();
      (items || []).forEach((o) => {
        const names = String(o.name).split(' / '), lics = String(o.license || '').split(' / ');
        names.forEach((n, i) => {
          const l0 = (lics.length === names.length ? lics[i] : o.license || '').trim();
          const m = l0.match(/^(.*?)\s*\((.*)\)$/);
          const base = m ? m[1] : l0, extra = m ? m[2] : '';
          if (!groups.has(base)) groups.set(base, []);
          groups.get(base).push(named({ ...o, name: n.trim() }) + (extra ? `(${esc(extra)})` : ''));
        });
      });
      // 항목 하나는 줄을 넘기지 않게, 라이선스 이름은 첫 항목과 붙여 둔다
      return [...groups].map(([l, ns]) => ns.map((n, i) =>
        `<span class="nw">${i ? '' : `<span class="lic">${esc(l)}</span> `}${n}</span>`).join(', ')).join(' · ');
    };
    const aiRow = (F.appendix || []).find((r) => /^AI/.test(r[0])) || [];
    let h = '<colgroup><col style="width:1.2in"><col style="width:7.05in"><col></colgroup><tr><th>구분</th><th>내용</th><th>이용 조건 · 비고</th></tr>';
    (F.appendix || []).forEach((r) => {
      if (r[0] === '@oss') {
        if (oss && oss.agent_material) {
          h += `<tr><td class="k">${F.oss_label || '에이전트 설계<br>참고 자료'}</td><td colspan="2">${byLicence(oss.agent_material)}` +
            `${F.oss_note ? `<div class="cond2">${esc(F.oss_note)}</div>` : ''}</td></tr>`;
          if (oss.design) {
            // 한 줄로: 목록 뒤에 조건을 괄호로 붙인다(칸을 나누면 목록이 두 줄이 된다)
            h += `<tr><td class="k">디자인 · 글꼴</td><td colspan="2">${byLicence(oss.design)} ` +
              `<span class="cond-in">(${esc(F.design_note || '') || join(oss.design, (o) => `${esc(o.name)}: ${esc(o.used_for)}`)})</span></td></tr>`;
          }
        } else {
          h += `<tr><td class="k">도입한 공개 자료</td><td colspan="2" style="padding-right:0"><div style="height:.4in">` +
            ph('도입한 공개 자료와 라이선스', 'exhibits.oss', 'Agent Skills 형식, CFA Institute 편향 분류, edgartools 13F 노트, FINOS 프레임워크', 'tight row') + '</div></td></tr>';
        }
        return;
      }
      if (r[0] === '@finos') {  // 8쪽에서 옮긴 통제 대응 상세: 대응 항목(MI 번호), 해당 없음
        const f = D.exhibits.finos;
        if (f) {
          const done = (f.rows || []).filter((x) => x.status === 'done').map((x) => `<span class="nw">${esc(x.short)} ${esc(x.mi)}${x.draft ? '(초안)' : ''}</span>`).join(' · ');
          const na = (f.not_applicable || []).map((x) => `${esc(x.mi)} ${esc(x.short)}`).join(' · ');
          const att = String(f.attribution || '').split(', ');  // 'FINOS AI Governance Framework v3 (2026-10-26)', 'CC BY 4.0'
          h += `<tr><td class="k">통제 대응</td><td>${esc(att[0].replace(' (', '('))} ${esc(f.n_done)}개 항목 대응: ${done}</td>` +
            `<td class="cond">${esc(att.slice(1).join(', '))}. 해당 없음: ${na}(외부로 행동하지 않음). 항목 이름만 인용</td></tr>`;
        }
        return;
      }
      if (r[0] === '오픈소스' && oss && oss.software) {
        // AI 모델·API 줄에 이미 적은 것(Claude Agent SDK)은 빼고 라이선스별로
        // AI 모델·API 줄에 이미 적은 것(Agent SDK)은 빼고 라이선스별로
        const sw = oss.software.filter((o) => !String(aiRow[1] || '').includes(o.name) && !(/Agent SDK/.test(o.name) && /Agent SDK/.test(String(aiRow[1] || ''))));
        h += `<tr><td class="k">오픈소스</td><td>${byLicence(sw)}</td><td class="cond">${esc(r[2])}</td></tr>`;
        return;
      }
      // 날짜(2019-09-24, 2026-11-10~11)는 줄 끝에서 끊기지 않게
      const cell = (x) => esc(x).replace(/\d{4}-\d{2}-\d{2}(?:~\d{1,2})?/g, (m) => `<span class="nw">${m}</span>`);
      h += `<tr><td class="k">${esc(r[0])}</td><td>${cell(r[1])}</td><td class="cond">${cell(r[2])}</td></tr>`;
    });
    el.innerHTML = h;
  }

  // ------------------------------------------------------------ 화면 캡처
  function shots(D) {
    $$('[data-shot]').forEach((el) => {
      const name = el.dataset.shot, wIn = parseFloat(el.style.getPropertyValue('--w'));
      const bar = `<div class="bar"><i></i><i></i><i></i><span>${esc(el.dataset.caption || '')}</span></div>`;
      if (D.shots && D.shots[name]) {
        // 표시점(shots/<이름>.json 의 marks): 그림 안 비율 위치에 번호 동그라미
        const mk = (D.shots[name] && D.shots[name].marks) || {};
        const order = [['evidence', 1], ['redteam', 2], ['decision', 3]];
        const dots = order.filter((o) => mk[o[0]]).map((o) => { const m = mk[o[0]];
          const above = true;  // 표시점은 대상 바로 위에(글자를 가리지 않게)
          const left = above ? `calc(${((m.x + m.w / 2) * 100).toFixed(2)}% - .1in)` : `calc(${(m.x * 100).toFixed(2)}% - .24in)`;
          const top = above ? `calc(${(m.y * 100).toFixed(2)}% - .24in)` : `calc(${((m.y + m.h / 2) * 100).toFixed(2)}% - .1in)`;
          return `<span class="mk" style="left:${left};top:${top}">${o[1]}</span>`; }).join('');
        el.innerHTML = bar + `<div class="view"><img src="shots/${esc(name)}.png" alt="">${dots}</div>`;
      } else {
        // 캡처 규칙: 슬라이드 위에서 UI 글자가 9.5pt 이상 → 뷰포트 너비 ≤ 72 × UI px × 놓는 너비 ÷ 9.5
        const vw = Math.floor((72 * 15 * wIn) / 9.5 / 10) * 10;
        el.innerHTML = bar + `<div class="view" style="padding:.1in">` +
          ph(el.dataset.want || '화면 캡처', `shots/${name}.png`, `UI 글자 15px 기준 캡처 뷰포트 너비 ${vw}px 이하, 주소창 없이`, 'center') + '</div>';
      }
    });
  }

  // ------------------------------------------------------------ 검수: 넘침과 안전 영역
  function audit() {
    // 라틴 낱말 목록(render.py 가 PDF 글자와 견줘 글자 사이 벌어짐을 잡는다)
    // 쪽마다 화면에 그려진 글(innerText: 'Dili'+'Gent' 처럼 요소가 나뉜 낱말도 붙여 읽음)과 SVG 글자에서 모은다
    const seen = new Set();
    const add = (t) => (String(t || '').match(/[A-Za-z][A-Za-z0-9.'-]{3,}/g) || []).forEach((w) => seen.add(w.replace(/[.'-]+$/, '')));
    $$('.slide').forEach((slide) => { add(slide.innerText); $$('svg text', slide).forEach((t) => add(t.textContent)); });
    report.latin_words = [...seen].filter((w) => w.length >= 4);
    $$('.slide').forEach((slide) => {
      const sr = slide.getBoundingClientRect();
      // 글자가 잘린 칸: 한 줄로 고정(nowrap)하고 넘침을 숨긴 칸인데 글이 칸보다 넓다(예: 표의 호출 조건 칸)
      $$('*', slide).forEach((el) => {
        if (el.closest('svg') || !el.textContent.trim()) return;
        const cs = getComputedStyle(el);
        if ((cs.overflowX === 'hidden' || cs.overflowX === 'clip') && /nowrap|pre/.test(cs.whiteSpace) && el.scrollWidth > el.clientWidth + 1.5) {
          report.clipped.push(`${slide.id}: “${el.textContent.trim().slice(0, 36)}” ${(el.scrollWidth / 96).toFixed(2)}in > ${(el.clientWidth / 96).toFixed(2)}in`);
        }
      });
      $$('.ph, .ph-inline', slide).forEach((p) => {
        const k = p.querySelector('.ph-key');
        report.placeholders.push(`${slide.id}: ${k ? k.textContent : p.textContent}`);
      });
      $$('.at', slide).forEach((el) => {
        const r = el.getBoundingClientRect();
        const inch = (v) => (v / 96).toFixed(2);
        const id = `${slide.id} (${inch(r.left - sr.left)}, ${inch(r.top - sr.top)}) ${(el.getAttribute('class') || '').replace('at ', '')}`;
        if (el.style.getPropertyValue('--h') && el.scrollHeight > el.clientHeight + 1.5 && !el.matches('svg,[data-chart],.band,.panel')) {
          report.overflow.push(`${id}: 내용 ${inch(el.scrollHeight)}in > 상자 ${inch(el.clientHeight)}in`);
        }
        if (el.scrollWidth > el.clientWidth + 1.5 && el.style.getPropertyValue('--w') && !el.matches('svg,[data-chart]')) {
          report.overflow.push(`${id}: 너비 넘침 ${inch(el.scrollWidth)}in > ${inch(el.clientWidth)}in`);
        }
        const right = (r.right - sr.left) / 96, bottom = (r.bottom - sr.top) / 96;
        if (right > 12.92 || bottom > 6.93 || (r.left - sr.left) / 96 < 0.4) {
          if (!el.matches('[data-diagram], .panel')) report.outside.push(`${id}: 오른쪽 ${right.toFixed(2)}in, 아래 ${bottom.toFixed(2)}in`);
        }
      });
    });
    return report;
  }

  // ------------------------------------------------------------ 시작
  async function main() {
    const D = window.DECK_DATA || (await fetch('data.json').then((r) => r.json()));
    const params = Object.assign(Object.fromEntries(new URLSearchParams(location.search)), window.DECK_PARAMS || {});
    if (params.theme) {
      document.documentElement.classList.remove('theme-orange', 'theme-cobalt');
      document.documentElement.classList.add('theme-' + params.theme);
    }
    bind(D);
    figures();
    pagerefs();
    links(D);
    qrcodes(D);
    lists(D);
    const charts = { cover: coverChart, decomp: decompChart, turnover: turnoverChart, timeline: timeline, scale: scaleNote };
    $$('[data-chart]').forEach((el) => charts[el.dataset.chart](el, D));
    $$('[data-table="assumptions"]').forEach((el) => assumptionTable(el, D));
    $$('[data-table="tools"]').forEach((el) => toolsTable(el, D));
    $$('[data-table="appendix"]').forEach((el) => appendix(el, D));
    $$('[data-cmp]').forEach((el) => cmpMiddle(el, D));
    $$('[data-diagram="flow"]').forEach((el) => flowDiagram(el));
    $$('[data-ex="injection"]').forEach((el) => injection(el, D));
    $$('[data-ex="traps"]').forEach((el) => traps(el, D));
    $$('[data-ex="traps-models"]').forEach((el) => trapsModels(el, D));
    $$('[data-ex="finos"]').forEach((el) => finos(el, D));
    $$('[data-ex="managers"]').forEach((el) => managers(el, D));
    $$('[data-ex="fund"]').forEach((el) => fundExample(el, D));
    $$('[data-ex="fund-cards"]').forEach((el) => fundCards(el, D));
    $$('[data-ex="adv"]').forEach((el) => adv(el, D));
    $$('[data-ex="performance"]').forEach((el) => performance(el, D));
    $$('[data-ex="baseline3"]').forEach((el) => baseline3(el, D));
    $$('[data-sched]').forEach((el) => schedule(el, D));
    shots(D);
    if (document.fonts && document.fonts.ready) await document.fonts.ready;
    await Promise.all($$('img').map((im) => (im.complete ? null : new Promise((res) => { im.onload = im.onerror = res; }))));
    window.DECK_REPORT = audit();
    window.DECK_READY = true;
  }

  main().catch((e) => {
    window.DECK_ERROR = String(e && e.stack ? e.stack : e);
    window.DECK_READY = true;
  });
})();
