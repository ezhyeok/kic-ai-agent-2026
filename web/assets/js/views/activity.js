// 조사 과정: 세 에이전트(가정 분해, 조사, 반대 측)가 한 일과 코드 검사(제출물 검사)의 결과를 시간 순서대로 보여 준다.
// 도구 이름·입력·결과 원자료는 화면에 내보내지 않는다. 도구마다 "무엇을 봤고 무엇이 나왔는지"를 말로 요약한다.
import { html, cx, useState, useEffect, useRef, useMemo } from '../lib.js';
import { Icon, Empty, Segmented } from '../ui.js';
import { Rich, inline, plain } from '../rich.js';
import {
  AGENTS, AGENT_ORDER, PHASES, TOOLS, RECOMMENDATION, DIRECTION, REDTEAM, agentDef, agentName, PLAN_LABEL, toolDef, signalKindOf, phaseText,
} from '../labels.js';
import { num, pct, usd, usdCents, quarter, periodLabel, duration, issuerName, isNum, DASH, tokenCount, runIdTime, dateTime } from '../format.js';
import { signalTitle } from '../model.js';
import { errorText, nudgeText, failureText, returnedSubmit } from '../wording.js';
import { runPath } from '../routes.js';
import { canOpenRun, runAvailable, ARCHIVED_RUN, ARCHIVED_RUN_TIP } from '../mode.js';
import { evidenceSummary } from './evidence.js';
import { copyText } from './questions.js';

/* ───────────────────────── 기본 도우미 ───────────────────────── */

/** 지난 점검 조회 결과의 실행을 열 수 있는지. 끝난 실행은 서버가 읽을 때 붙인 available(m.previousReview)을 따르고,
 *  실행 중처럼 그 값이 없으면 실행 목록에 있는지 본다. true | false(보관됨) | null(아직 모름) */
function previousOpen(it, ctx, m) {
  const id = it.output?.found ? it.output.run_id : null;
  if (!id) return null;
  const known = m?.previousReview?.runId === id ? m.previousReview.available : null;
  return runAvailable(id, ctx?.runs, known);
}

const PHASE_AGENT = { decompose: 'decomposer', investigate: 'investigator', redteam: 'redteam', followup: 'investigator', brief: 'investigator' };
const isSubmit = tool => Boolean(TOOLS[tool]?.submit) || String(tool).startsWith('submit_');

/** 시작 후 경과 시각 "1:05" */
const clock = t => (isNum(t) ? `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, '0')}` : '');
const clockTitle = t => (isNum(t) ? `시작 후 ${duration(t)}` : undefined);

/** 요약 한 조각. k: 이름, v: 값, tone: 색(뜻이 있을 때만) */
const fact = (k, v, tone) => ({ k, v, tone });
const safe = fn => { try { return fn(); } catch { return null; } };

const SIGNAL_FIELD = { headline: '제목', why: '중요한 이유', redteam_note: '반대 측 검증 메모' };   // 서버의 새 문구와 같은 이름

/* ───────────────────────── 도구별 요약 ───────────────────────── */

const SEVERITY_RANK = { high: 0, medium: 1, low: 2 };

// 보고 기준일: 13F 는 달력 분기말이라 '2026년 2분기', N-PORT 회계 분기말은 '2026년 7월말'(periodLabel)
const periodPair = x => (x?.period_old && x?.period_new ? `${periodLabel(x.period_old)} → ${periodLabel(x.period_new)}` : '');
const valid = f => typeof f === 'string' ? Boolean(f) : f && f.v != null && f.v !== '' && f.v !== DASH;

const LOOKUPS = {
  search_manager: {
    icon: 'search',
    detail: it => it.input?.name || '',
    facts(o) {
      const ents = o.edgar_entities || [], firms = o.iapd_firms || [];
      if (o.source_kind === 'account_file') {                  // 계좌 파일 점검: 찾는 것이 아니라 점검 대상(올린 파일의 계좌)을 확인한다
        return [o.account?.name && fact('점검 대상 계좌', o.account.name), o.account?.file_name && fact('올린 파일', o.account.file_name),
          firms.length ? fact('담당자가 고른 등록 운용사', `${num(firms.length)}곳`) : '등록 운용사 고르지 않음'].filter(Boolean);
      }
      if (!ents.length && !firms.length) return ['이름이 일치하는 법인을 찾지 못했습니다'];
      const filers = ents.filter(e => e.filings_13f > 0);
      const out = [];
      if (!filers.length) out.push('13F를 제출하는 법인 없음');
      else if (ents.length > filers.length) out.push(fact(`후보 ${num(ents.length)}곳 중 13F 제출 법인`, `${num(filers.length)}곳`));
      else out.push(fact('13F 제출 법인', `${num(filers.length)}곳`));
      if (filers.length === 1 && isNum(filers[0].filings_13f)) out.push(fact('13F 공시', `${num(filers[0].filings_13f)}건`));
      out.push(firms.length ? fact('SEC 등록 투자자문사', `${num(firms.length)}곳`) : '등록 투자자문사 없음');
      return out;
    },
  },
  list_quarters: {
    icon: 'list',
    facts(o, it, m) {
      const fund = m?.mode === 'fund', form = fund ? 'N-PORT' : '13F';
      const q = (o.quarters || []).filter(x => x.period);
      if (o.source_kind === 'account_file') {                  // 계좌 파일 점검: 올린 파일에 든 기준일
        const days = q.map(x => x.period).sort();
        if (!days.length) return ['올린 파일에서 쓸 수 있는 기준일이 없습니다'];
        return [fact('계좌 보유내역 기준일', `${num(days.length)}개`), days.length > 1 ? `${periodLabel(days[0])} ~ ${periodLabel(days.at(-1))}` : periodLabel(days[0]),
          o.file_name && fact('올린 파일', o.file_name)].filter(Boolean);
      }
      if (!q.length) return [`제출된 ${form} 공시가 없습니다`];
      const periods = q.map(x => x.period).sort();
      const latest = q.find(x => x.period === periods.at(-1));
      const amended = q.filter(x => (x.amendments || []).length).length;
      return [
        fact(`${form} 공시`, `${num(q.length)}개 ${fund ? '공시 분기' : '분기'}`),
        periods.length > 1 ? `${periodLabel(periods[0])} ~ ${periodLabel(periods.at(-1))}` : periodLabel(periods[0]),
        isNum(latest?.filing_lag_days) && fact('최신 분기는 분기 말 뒤', `${num(latest.filing_lag_days)}일 만에 제출`),
        amended ? fact('정정 공시', `${num(amended)}개 분기`) : '정정 공시 없음',
      ];
    },
  },
  compare_quarters: {
    icon: 'split',
    detail: it => periodPair(it.output) || periodPair(it.input),
    facts(o) {
      const out = [
        fact('보유액', pct(o.equity_value_change_pct, { signed: true })),
        fact('순매매', pct(o.net_flow_ratio, { signed: true })),
        fact('회전율 추정', pct(o.annualized_turnover)),
      ];
      if (o.new_positions_count > 0) out.push(fact('신규 편입', `${num(o.new_positions_count)}종목`));
      if (o.exited_positions_count > 0) out.push(fact('전량 매도', `${num(o.exited_positions_count)}종목`));
      if (o.option_rows > 0) out.push(fact('옵션', `${num(o.option_rows)}건`));
      if ((o.split_adjusted_positions || []).length) out.push(fact('주식 분할 보정', `${num(o.split_adjusted_positions.length)}종목`));
      return out;
    },
  },
  position_detail: {
    icon: 'building',
    detail: it => (it.output?.issuer ? issuerName(it.output.issuer) : it.input?.query ? (it.status === 'rejected' ? `“${it.input.query}”` : issuerName(it.input.query)) : ''),
    facts(o) {
      if (o.status === 'new') return ['이번 분기 신규 편입', fact('비중', pct(o.weight_new)), fact('매수', usd(o.value_new_usd))];
      if (o.status === 'exited') return ['이번 분기 전량 매도', fact('직전 비중', pct(o.weight_old)), fact('매도', usd(o.value_old_usd))];
      const out = [];
      if (isNum(o.weight_old) && isNum(o.weight_new)) out.push(fact('비중', `${pct(o.weight_old)} → ${pct(o.weight_new)}`));
      if (isNum(o.shares_old) && isNum(o.shares_new) && o.shares_old > 0) {
        const ch = (o.shares_new - o.shares_old) / o.shares_old;
        out.push(Math.abs(ch) < 0.00005 ? '주식 수 변동 없음' : fact('주식 수', pct(ch, { signed: true })));
      }
      if (isNum(o.trade_effect_usd) && Math.abs(o.trade_effect_usd) >= 1) out.push(fact('매매 효과', usd(o.trade_effect_usd, { signed: true })));
      if (isNum(o.price_effect_usd) && Math.abs(o.price_effect_usd) >= 1) out.push(fact('주가 효과', usd(o.price_effect_usd, { signed: true })));
      if (o.split_adjusted) out.push('주식 분할 보정');
      return out;
    },
  },
  trend: {
    icon: 'activity',
    detail: it => (isNum(it.input?.n_quarters) ? `최근 ${num(it.input.n_quarters)}개 분기` : ''),
    facts(o) {
      const rows = o.rows || [];
      if (!rows.length) return ['비교할 분기가 부족합니다'];
      const sells = rows.filter(r => isNum(r.net_flow_ratio) && r.net_flow_ratio < -0.0005).length;
      const out = [sells ? `${num(rows.length)}개 분기 중 ${num(sells)}개 분기가 순매도` : `${num(rows.length)}개 분기 모두 순매도 없음`];
      const first = rows[0]?.equity_value_usd, last = rows.at(-1)?.equity_value_usd;
      if (rows.length > 1 && isNum(first) && isNum(last)) out.push(fact('보유액', `${usd(first).replace(/ 달러$/, '')} → ${usd(last)}`));
      const opt = rows.filter(r => r.option_rows > 0).length;
      if (opt) out.push(fact('옵션 보유', `${num(opt)}개 분기`));
      return out;
    },
  },
  adviser_profile: {
    icon: 'shield',
    detail: it => issuerName(it.output?.name),
    facts(o) {
      return [
        o.sec_registered ? 'SEC 등록' : fact('SEC 등록', '아님', 'bad'),
        o.adv_disclosures == null ? '징계·분쟁 공시 확인 불가' : o.adv_disclosures ? fact('징계·분쟁 공시', '있음', 'bad') : '징계·분쟁 공시 없음',
        o.adv_filing_date && fact('최근 등록 서류 제출', o.adv_filing_date),
      ];
    },
  },
  evaluate_assumptions: {
    icon: 'scale',
    detail: it => (it.input?.period_new ? `${periodLabel(it.input.period_new)} 기준` : ''),
    facts(o) {
      const c = { PASS: 0, FAIL: 0, NOT_MEASURABLE: 0 };
      (o.checks || []).forEach(x => { if (x.status in c) c[x.status] += 1; });
      return [
        c.PASS && fact('충족', num(c.PASS), 'good'),
        c.FAIL && fact('이탈', num(c.FAIL), 'bad'),
        c.NOT_MEASURABLE && fact('측정 불가', num(c.NOT_MEASURABLE), 'neutral'),
      ];
    },
  },
  screen_signals: {
    icon: 'flag',
    detail: it => periodPair(it.input),
    facts(o, it, m) {
      const sig = o.signals || [];
      if (!sig.length) return ['후보 신호 없음'];
      const kinds = new Map();
      sig.forEach(s => {
        const k = signalKindOf(s.code, m?.mode) || '그 밖의 신호', cur = kinds.get(k) || { n: 0, rank: 9 };
        kinds.set(k, { n: cur.n + 1, rank: Math.min(cur.rank, SEVERITY_RANK[s.severity_hint] ?? 3) });
      });
      const sorted = [...kinds].sort((a, b) => a[1].rank - b[1].rank || b[1].n - a[1].n);
      const shown = sorted.slice(0, 3), rest = sorted.slice(3).reduce((s, [, v]) => s + v.n, 0);
      return [fact('후보 신호', `${num(sig.length)}건`), ...shown.map(([k, v]) => fact(k, num(v.n))), rest && fact('그 밖', `${num(rest)}건`)];
    },
  },
  form_adv: {
    icon: 'building',
    detail: it => (it.input?.period ? `${quarter(it.input.period)} 기준` : it.output?.adv_filing_date ? `${it.output.adv_filing_date} 제출분` : ''),
    facts(o) {
      const out = [
        isNum(o.raum_total_usd) && fact('규제 기준 운용자산', usd(o.raum_total_usd)),
        isNum(o.raum_change?.change_pct) && fact('1년 변화', pct(o.raum_change.change_pct, { signed: true })),
        isNum(o.accounts_total) && fact('계좌', `${num(o.accounts_total)}개`),
        isNum(o.coverage_13f?.ratio) && fact('13F 포착 비율', pct(o.coverage_13f.ratio)),
      ];
      if (o.sma_borrowings === true) out.push(fact('별도 계좌 차입', '있음', 'bad'));
      else if (o.sma_borrowings === false) out.push('별도 계좌 차입 없음');
      if (o.sma_derivatives === true) out.push(fact('별도 계좌 파생상품', '있음', 'bad'));
      if (o.item11_any_yes === true) out.push(fact('징계 이력 질문', '해당 있음', 'bad'));
      return out;
    },
  },
  consult_playbook: {
    icon: 'book',
    who: true,                                        // 누가 읽었는지 카드에 밝힌다
    detail: it => String(it.output?.title || '').trim(),
    facts(o) { const when = playbookWhen(o.text); return when ? [`읽는 경우: ${when}`] : []; },
  },
  fund_profile: {
    icon: 'database',
    detail: it => it.output?.name || '',
    facts(o) {
      const mix = o.latest?.asset_mix || {};
      return [
        o.fund_type && fact('펀드 유형', o.fund_type),
        isNum(o.latest?.net_assets_usd) && fact('순자산', usd(o.latest.net_assets_usd)),
        (o.advisers || [])[0]?.name && fact('투자자문사', issuerName(o.advisers[0].name)),
        isNum(mix.equity_share) && fact('주식 비중', pct(mix.equity_share)),
      ];
    },
  },
  fund_performance: {
    icon: 'chart',
    detail: it => periodPair(it.output || it.input),
    facts(o) {
      const t = o.returns?.trailing_12m || {}, c = o.composition || {};
      const same = Boolean(o.benchmark?.same_index);   // 같은 지수를 따르는 ETF 와 견줬으면 차이는 추적 차이(이기고 진 것이 아니다)
      const diff = v => `${v >= 0 ? '+' : '−'}${(Math.abs(v) * 100).toFixed(same ? 2 : 1)}%p`;
      return [
        isNum(t.fund_return_pct) && fact('최근 1년', pct(t.fund_return_pct, { signed: true })),
        isNum(t.benchmark_return_pct) && fact(same ? '같은 지수 ETF' : '벤치마크', pct(t.benchmark_return_pct, { signed: true })),
        isNum(t.excess_return_pct) && (same ? fact('추적 차이', diff(t.excess_return_pct))
          : fact('차이', diff(t.excess_return_pct), t.excess_return_pct >= 0 ? 'good' : 'bad')),
        !same && isNum(t.months_compared) && fact('높았던 달', `${num(t.months_compared)}개월 중 ${num(t.months_beat)}개월`),
        isNum(c.added_count) && fact('편입·편출', `${num(c.added_count)}개 · ${num(c.removed_count)}개`),
      ];
    },
  },
  previous_review: {
    icon: 'history',
    detail: it => (!it.output?.found ? '' : it.output.as_of ? `${it.output.as_of} 기준 점검` : it.output.reviewed_on ? `${it.output.reviewed_on} 점검` : ''),
    facts(o) {
      if (!o.found) return ['지난 점검 기록이 없어 첫 점검으로 진행합니다'];
      // 선정 논리(또는 확정한 가정)가 다른 지난 점검: 권고·가정을 견주지 않는다(서버 previous_review.comparable = false)
      if (o.comparable === false) return [o.message || '지난 점검과 선정 논리가 달라 비교하지 않습니다'];
      const rec = RECOMMENDATION[o.recommendation];
      const open = Array.isArray(o.open_questions) ? o.open_questions.length : 0;
      return [
        rec && fact('권고', rec.label, rec.tone),
        periodPair(o) && `${periodPair(o)} 비교`,
        Array.isArray(o.assumptions) && o.assumptions.length > 0 && fact('가정', `${num(o.assumptions.length)}개`),
        open > 0 && fact('답을 받지 못한 추가 질의', `${num(open)}개`),
      ];
    },
    href: (it, ctx, m) => (previousOpen(it, ctx, m) === true ? runPath(it.output.run_id) : null),
    hrefLabel: '지난 점검 열기',
    note: (it, ctx, m) => (previousOpen(it, ctx, m) === false ? ARCHIVED_RUN : null),   // 보관 폴더로 옮긴 기록: 링크 대신 그렇다고만
    noteTitle: ARCHIVED_RUN_TIP,
  },
  propose_signal: {
    icon: 'sparkle',
    detail: it => (/^S\d+$/.test(it.output?.signal_id || '') ? it.output.signal_id : ''),
    facts(o, it, m) {
      const asms = (it.input?.assumption_ids || []).map(id => m.assumptionById?.[id]?.label).filter(Boolean);
      return [plain(String(it.input?.title || '').trim()), asms.length > 0 && fact('관련 가정', asms.join(', '))];
    },
    go: (it, m, ctx) => {
      const sid = it.output?.signal_id;
      if (!sid || !m.brief || !(m.topSignals.some(s => s.id === sid) || m.discarded.some(d => d.id === sid))) return null;
      return () => ctx.setTab('brief', 'sig-' + sid);
    },
    goLabel: '요약 보고서에서 보기',
  },
};
// 데이터 쪽에서 새로 붙는 조회 도구(운용 안내서, 공모펀드 자금 흐름·성과). 결과 모양이 정해지기 전이라 아는 항목만 골라 읽는다.
for (const tool of ['adv_brochure', 'fund_flows_search', 'fund_flows', 'performance', 'performance_trend']) {
  LOOKUPS[tool] = { icon: tool === 'adv_brochure' ? 'doc' : tool.startsWith('performance') ? 'chart' : 'activity', generic: true };
}

/** 참고 자료 첫머리의 '읽을 때:' 문장. 영문 표기가 든 괄호는 뺀다. */
function playbookWhen(text) {
  const m = /읽을\s*때\s*[:：]\s*([^\n]+)/.exec(String(text || ''));
  if (!m) return '';
  const s = m[1].replace(/\s*\([^()]*[A-Za-z][^()]*\)/g, '').replace(/[.。]\s*$/, '').trim();
  return /[A-Za-z]{3,}/.test(s.replace(/\b(?:13F|Form ADV|SEC|IAPD|CIK|CRD)\b/g, '')) ? '' : s;
}

/* 결과 모양을 모르는 조회의 요약: 아는 이름의 값만 골라 말로 바꾼다(원자료 키·JSON은 보이지 않는다) */
const GENERIC_NAME = ['fund_name', 'series_name', 'name', 'title'];
const GENERIC_LISTS = [['funds', '펀드', '개'], ['series', '펀드', '개'], ['results', '결과', '건'], ['matches', '결과', '건'],
  ['rows', '기간', '개'], ['periods', '기간', '개'], ['months', '개월', ''], ['sections', '항목', '개']];
const GENERIC_MONEY = [['net_assets_usd', '순자산'], ['total_net_assets_usd', '순자산'], ['net_flow_usd', '순유입', true], ['net_flows_usd', '순유입', true],
  ['sales_usd', '판매'], ['redemptions_usd', '환매'], ['raum_total_usd', '규제 기준 운용자산'], ['aum_usd', '운용자산']];
const GENERIC_PCT = [['return_1y', '1년 수익률'], ['annual_return', '연 수익률'], ['total_return', '수익률'], ['return_pct', '수익률'],
  ['excess_return', '초과 수익률'], ['relative_return', '비교 지수 대비'], ['benchmark_return', '비교 지수 수익률'],
  ['net_flow_ratio', '순유입 비율'], ['flow_ratio', '순유입 비율'], ['change_pct', '변화율']];
const GENERIC_DATE = [['brochure_date', '안내서 기준일'], ['latest_brochure_date', '안내서 기준일'], ['filing_date', '제출일'], ['as_of_date', '기준일'], ['report_date', '기준일']];
function genericFacts(o) {
  if (!o || typeof o !== 'object' || Array.isArray(o)) return [];
  const out = [];
  for (const [k, label, unit] of GENERIC_LISTS) if (Array.isArray(o[k])) { out.push(fact(label, `${num(o[k].length)}${unit}`)); break; }
  for (const [k, label, signed] of GENERIC_MONEY) if (isNum(o[k])) out.push(fact(label, usd(o[k], { signed })));
  for (const [k, label] of GENERIC_PCT) if (isNum(o[k])) out.push(fact(label, pct(o[k], { signed: true })));
  for (const [k, label] of GENERIC_DATE) if (typeof o[k] === 'string' && /^\d{4}-\d{2}-\d{2}/.test(o[k])) { out.push(fact(label, o[k].slice(0, 10))); break; }
  if (!out.length && o.found === false) out.push('찾은 자료가 없습니다');
  return out.slice(0, 4);
}
const genericDetail = it => {
  const o = it.output || {}, i = it.input || {};
  const name = GENERIC_NAME.map(k => o[k]).find(v => typeof v === 'string' && v.trim()) || [i.name, i.query, i.fund].find(v => typeof v === 'string' && v.trim());
  return name ? issuerName(name) : '';
};

/** 도구 한 번의 호출을 사람이 읽는 제목·요약으로. 모르는 도구도 이름은 '자료 조회'로, 요약은 근거 화면의 것을 빌려 쓴다. */
function describeLookup(it, m, ctx) {
  const def = LOOKUPS[it.tool] || { generic: true };
  let facts = [];
  if (it.status === 'ok') {
    facts = (safe(() => (def.generic ? genericFacts(it.output) : def.facts?.(it.output || {}, it, m))) || []).filter(valid);
    if (!facts.length && it.evidenceId) {                      // 모르는 도구는 근거 화면의 요약을 빌려 쓴다
      facts = (safe(() => evidenceSummary(m.evidence[it.evidenceId], m)) || []).filter(x => typeof x === 'string' && x).slice(0, 4);
    }
  }
  return {
    icon: def.icon || 'database',
    label: toolDef(it.tool, m?.mode)?.label || '자료 조회',
    detail: safe(() => (def.generic ? genericDetail(it) : def.detail?.(it))) || '',
    facts,
    who: Boolean(def.who),
    href: it.status === 'ok' ? safe(() => def.href?.(it, ctx, m)) || null : null, hrefLabel: def.hrefLabel,
    note: it.status === 'ok' ? safe(() => def.note?.(it, ctx, m)) || null : null, noteTitle: def.noteTitle,
    go: it.status === 'ok' && ctx ? safe(() => def.go?.(it, m, ctx)) || null : null, goLabel: def.goLabel,
  };
}

const countBy = (list, key) => list.reduce((c, x) => (c[x[key]] = (c[x[key]] || 0) + 1, c), {});

/** 제출(가정, 판정, 반대 측 판정, 요약 보고서)을 사람이 읽는 제목·요약으로 */
const SUBMITS = {
  submit_assumptions(it) {
    const list = it.input?.assumptions || [];
    const n = isNum(it.output?.count) ? it.output.count : list.length;
    const measurable = list.filter(a => a.metric !== 'qualitative' && a.operator !== 'none').length;
    return {
      title: n ? `가정 ${num(n)}개 제출` : '가정 제출',
      pass: '형식 검증 통과', passTitle: '지표·비교 방식·기준값이 정해진 형식에 맞는지 코드로 확인했습니다',
      facts: list.length ? [fact('수치로 점검', `${num(measurable)}개`), fact('추가 질의로 확인', `${num(list.length - measurable)}개`)] : [],
    };
  },
  submit_assessment(it) {
    const js = it.input?.judgments || [];
    const c = countBy(js, 'label');
    return {
      title: '신호 판정 제출',
      pass: '인용 근거 검증 통과', passTitle: '모든 후보 신호를 판정했는지, 인용한 근거가 실제로 있는지 코드로 확인했습니다',
      facts: [
        js.length && fact('판정', `${num(js.length)}건`),
        ...Object.keys(DIRECTION).filter(k => c[k]).map(k => fact(DIRECTION[k].label, num(c[k]), DIRECTION[k].tone)),
      ],
    };
  },
  submit_verdicts(it) {
    const all = (it.input?.verdicts || []).filter(v => v && typeof v === 'object');
    // 조사 에이전트가 버린 신호의 재검토(⑨): 같은 '유지'라도 '버린 판단이 맞다'는 뜻이라 따로 센다
    const second = all.filter(v => (v.checks_performed || []).includes('⑨'));
    const c = countBy(all.filter(v => !second.includes(v)), 'verdict');
    const kept = second.filter(v => v.verdict !== 'REINSTATE').length, back = second.filter(v => v.verdict === 'REINSTATE').length;
    const flags = all.reduce((n, v) => n + (Array.isArray(v.reasoning_flags) ? v.reasoning_flags.length : 0), 0);
    return {
      title: '반대 측 판정 제출',
      pass: '인용 근거 검증 통과', passTitle: '검토 대상 신호를 모두 다뤘는지, 인용한 근거가 실제로 있는지 코드로 확인했습니다',
      facts: [
        ...Object.keys(REDTEAM).filter(k => c[k]).map(k => fact(REDTEAM[k].short, num(c[k]), REDTEAM[k].tone)),
        kept > 0 && fact('버린 판단 확인', num(kept), 'neutral'),
        back > 0 && fact('버린 신호 되살림', num(back), 'bad'),
        flags > 0 && fact('추론 오류 지적', `${num(flags)}건`, 'accent'),
      ],
    };
  },
  submit_followup(it) {
    const all = (it.input?.followups || []).filter(x => x && typeof x === 'object');
    const again = all.filter(x => x.outcome === 'RECHECKED').length, unavailable = all.length - again;
    const changed = isNum(it.output?.changed) ? it.output.changed : 0;
    return {
      title: all.length ? `추가 조사 결과 ${num(all.length)}건 제출` : '추가 조사 결과 제출',
      pass: again > 0 ? '조회 근거 검증 통과' : '사유·질문 검증 통과',
      passTitle: again > 0
        ? '다시 조회했다고 적은 결과가 이번 단계에서 조회한 근거를 인용하는지, 판단을 보류하면 운용사 질문이 있는지 코드로 확인했습니다'
        : '공개 자료로 답할 수 없는 이유와 운용사에 보낼 질문이 있는지, 문장 속 숫자가 근거에 있는지 코드로 확인했습니다',
      facts: [
        again > 0 && fact('다시 조회로 판정', `${num(again)}건`),
        unavailable > 0 && fact('공개 자료로 확인 불가', `${num(unavailable)}건`, 'neutral'),
        changed > 0 && fact('판정 바뀜', `${num(changed)}건`, 'accent'),
      ],
    };
  },
  submit_brief(it) {
    const i = it.input || {}, g = it.output?.grounding;
    const rec = RECOMMENDATION[i.overall?.recommendation];
    const out = { title: '요약 보고서 제출', facts: [
      rec && fact('권고', rec.label, rec.tone),
      (i.top_signals || []).length ? fact('남은 신호', `${num(i.top_signals.length)}건`) : null,
      (i.discarded || []).length ? fact('버린 신호', `${num(i.discarded.length)}건`) : null,
      (i.ddq_questions || []).length ? fact('추가 질의', `${num(i.ddq_questions.length)}개`) : null,
    ] };
    if (g && isNum(g.numbers_checked)) {
      const bad = g.numbers_unmatched || 0;
      out.pass = bad ? `숫자 ${num(g.numbers_checked)}개 중 ${num(bad)}개 불일치` : `숫자 ${num(g.numbers_checked)}개 근거와 일치`;
      out.passTone = bad ? 'warn' : 'good';
      out.passTitle = '요약 보고서 문장에 나온 숫자를 근거 자료의 값과 하나씩 코드로 대조했습니다';
    }
    return out;
  },
};
function describeSubmit(it) {
  const d = safe(() => SUBMITS[it.tool]?.(it)) || { title: TOOLS[it.tool]?.label || '제출', facts: [] };
  return { ...d, label: TOOLS[it.tool]?.label || '제출', facts: (d.facts || []).filter(valid) };
}

/* ───────────────────────── 화면용 구조 ───────────────────────── */

const PLAN_PREFIX = /(?:^|\n)[ \t]*(?:조사|검증|분해)?[ \t]*계획(?:[ \t]*변경)?[ \t]*[:：][ \t]*$/;

/** 에이전트는 계획을 말로 밝히고("조사 계획: …"), 같은 내용이 계획 기록으로도 온다. 계획은 계획 항목으로만 보이게 하고,
 *  발화에는 계획 밖의 말만 남긴다(남는 말이 없으면 발화를 뺀다). 계획 항목은 그 발화 자리로 올린다. */
function foldPlans(items) {
  const out = items.slice();
  for (let j = 0; j < out.length; j += 1) {
    const p = out[j];
    if (p.kind !== 'plan' || !p.text) continue;
    for (let i = j - 1; i >= 0 && j - i <= 3; i -= 1) {
      const s = out[i];
      if (s.kind !== 'say' || s.agent !== p.agent || (isNum(s.t) && isNum(p.t) && Math.abs(s.t - p.t) > 2)) continue;
      const text = String(s.text || ''), plan = String(p.text).trim();
      const at = plan ? text.indexOf(plan) : -1;
      if (at < 0) continue;
      const before = text.slice(0, at).replace(PLAN_PREFIX, '').trim();
      const rest = [before, text.slice(at + plan.length).replace(/^[\s.。]+/, '')].filter(x => x.trim()).join('\n\n').trim();
      out.splice(j, 1);
      if (rest) { out.splice(i, 0, p); out[i + 1] = { ...s, text: rest }; }
      else { out.splice(i, 1, p); j -= 1; }
      break;
    }
  }
  return out;
}

// 제출이 접수된 뒤 에이전트가 남기는 확인 한 문장("가정 7개를 제출했다.")은 바로 위 제출 카드와 같은 말이라 따로 보이지 않는다
const ACK = /^\s*(?:가정|판정|검증 결과|추가 조사 결과|최종 브리프|브리프|최종 요약 보고서|요약 보고서)(?:\s*[\d,]+\s*(?:개|건))?(?:을|를)?\s*(?:모두\s*)?제출했(?:다|습니다)[.!]?\s*$/;
function foldAcks(items) {
  return items.filter((x, i) => {
    if (x.kind !== 'say' || x.thinking || !ACK.test(String(x.text || ''))) return true;
    const prev = items.slice(0, i).reverse().find(y => y.kind === 'tool' && y.agent === x.agent);
    return !(prev?.submit && prev.status === 'ok');
  });
}

/** Codex(GPT) 실행: 한 에이전트의 도구 호출은 MCP 다리에서 하나씩 차례로 실행된다. 한꺼번에 나간 호출의 기록 시간(ms)에는 앞 호출을
 *  기다린 시간이 들어 있어(참고 자료 읽기가 '3.6초'로 보이는 식), 앞 결과가 나온 뒤부터 이 결과까지만 실행 시간(runMs)으로 센다. */
function serialDurations(items) {
  const byAgent = new Map();
  for (const x of items) {
    if (x.kind !== 'tool' || !isNum(x.ms) || !isNum(x.t) || !isNum(x.t1)) continue;
    if (!byAgent.has(x.agent)) byAgent.set(x.agent, []);
    byAgent.get(x.agent).push(x);
  }
  for (const list of byAgent.values()) {
    let prevEnd = -Infinity;
    list.slice().sort((a, b) => a.t1 - b.t1).forEach(x => {          // 같은 시각의 결과는 호출 순서대로(다리는 먼저 온 호출부터 실행)
      x.runMs = Math.min(x.ms, Math.max(0, Math.round((x.t1 - Math.max(x.t, prevEnd)) * 1000)));
      prevEnd = Math.max(prevEnd, x.t1);
    });
  }
}

/** 모델의 단계별 활동에 화면 전용 정보(재제출 순서, 단계별 집계, 신호 목록, 계획의 앞뒤)를 덧붙인다.
 *  serial: 도구 호출이 하나씩 차례로 실행된 실행(Codex)이면 조회마다 실제 실행 시간을 따로 센다. */
function prepare(activity, { serial = false } = {}) {
  const phases = [], signals = {}, submits = {}, plans = [], lastPlan = {};
  const named = new Set();                                         // 자리 이름(act-phase-<단계>)을 이미 준 단계
  let ended = false;
  (activity || []).forEach((p, pi) => {
    if (p.name === 'done') { ended = true; return; }
    const items = foldAcks(foldPlans((p.items || []).map((it, ii) => {
      const x = { ...it, key: `${pi}-${ii}`, submit: it.kind === 'tool' && isSubmit(it.tool) };
      if (x.submit) {
        const list = (submits[`${it.agent}|${it.tool}`] ||= []);
        x.attempt = list.length + 1;
        list.push(x);
        if (it.tool === 'submit_verdicts') x.anchor = 'act-verdicts-' + x.key;   // 맨 위 한 줄의 '판정 보기'가 가리키는 자리
      }
      if (it.kind === 'tool' && it.tool === 'screen_signals') (it.output?.signals || []).forEach(s => { signals[s.id] = s; });
      return x;
    })));
    items.filter(x => x.kind === 'plan').forEach(x => {          // 계획 변경에는 바꾸기 전 계획을 붙인다
      x.anchor = 'act-plan-' + x.key;
      x.prev = x.change ? lastPlan[x.agent] || null : null;
      lastPlan[x.agent] = x;
      plans.push(x);
    });
    const loaded = items.some(x => x.kind === 'loaded');           // 확정된 가정을 불러온 단계(분해를 건너뜀)
    const tools = items.filter(x => x.kind === 'tool');
    const anchor = PHASES[p.name] && !named.has(p.name) ? 'act-phase-' + p.name : null;   // 같은 단계가 또 나오면 처음 것만 가리킨다
    named.add(p.name);
    phases.push({
      ...p, key: String(pi), items, loaded, anchor,
      label: loaded ? '확정된 가정 불러오기' : p.label || PHASES[p.name]?.label || '준비',
      desc: loaded ? '담당자가 확정한 가정으로 시작' : PHASES[p.name]?.desc || '',
      agent: loaded ? null : items.find(x => AGENTS[x.agent] && x.agent !== 'harness')?.agent || PHASE_AGENT[p.name] || null,
      lookups: tools.filter(x => !x.submit).length,
      returned: tools.filter(x => x.submit && x.status === 'rejected'),     // 코드 검사에서 반려된 제출(아래에서 고쳐 통과했는지 붙인다)
    });
  });
  // 돌려보낸 제출마다: 바로 다음 제출(next)과, 뒤에 고쳐 낸 제출 가운데 통과한 것이 있는지(fixed)
  Object.values(submits).forEach(list => list.forEach((x, i) => {
    x.next = list[i + 1] || null;
    x.fixed = x.status === 'rejected' && list.slice(i + 1).some(y => y.status === 'ok');
  }));
  if (serial) serialDurations(phases.flatMap(p => p.items));
  return { phases, signals, ended, plans };
}

/* ───────────────────────── 부품 ───────────────────────── */

// 조각 사이의 가운뎃점은 같은 줄에 있을 때만 보인다(줄이 바뀌면 CSS 가 잘라 낸다)
const Facts = ({ facts }) => (facts?.length ? html`
  <span class="act-facts"><span class="act-facts-in">${facts.map(f => (typeof f === 'string'
    ? html`<span class="act-fact">${f}</span>`
    : html`<span class=${cx('act-fact', f.tone && 'tone-' + f.tone)}>${f.tone && html`<span class="dot"></span>`}<span class="act-fact-k">${f.k}</span> <b class="num">${f.v}</b></span>`))}
  </span></span>` : null);

const Dots = () => html`<span class="act-dots" aria-hidden="true"><i></i><i></i><i></i></span>`;

const EvidenceMark = ({ id }) => html`<span class="ref ref-ev act-ev">${id}</span>`;

/** 에이전트 발화 */
function SayItem({ it, open, onToggle, richCtx }) {
  const a = agentDef(it.agent);
  const text = useMemo(() => plain(it.text), [it.text]);
  const long = text.length > 340 || text.split('\n').length > 6 || /\n\s*\|/.test(text);
  return html`
    <li class=${cx('act-row act-say', 'tone-' + a.tone)}>
      <span class="act-time" title=${clockTitle(it.t)}>${clock(it.t)}</span>
      <span class="act-node act-node-dot" aria-hidden="true"></span>
      <div class="act-body">
        <div class="act-who">${a.label}</div>
        <div class=${cx('act-text', long && !open && 'is-clamped')}><${Rich} text=${text} ctx=${richCtx} /></div>
        ${long && html`<button type="button" class=${cx('act-more', open && 'is-open')} aria-expanded=${open} onClick=${onToggle}>
          ${open ? '접기' : '더 보기'}<${Icon} name="chevronDown" size=${14} /></button>`}
      </div>
    </li>`;
}

/** 자료 조회 한 번 */
function LookupItem({ it, m, ctx, richCtx, live }) {
  const a = agentDef(it.agent);
  const d = describeLookup(it, m, ctx);
  const running = it.status === 'running', failed = it.status === 'rejected';
  const silent = it.status === 'unanswered' || (running && !live);        // 결과가 기록되지 않은 호출
  const ms = isNum(it.runMs) ? it.runMs : it.ms;                          // Codex: 앞 호출을 기다린 시간은 빼고 실제로 실행된 시간
  const took = isNum(ms) && ms >= 1000 ? `${(ms / 1000).toFixed(1)}초` : null;
  const clickable = it.status === 'ok' && it.evidenceId;
  const go = !clickable && d.go;                                          // 근거 대신 다른 화면으로 건너가는 조회(직접 등록한 신호 → 요약 보고서)
  const who = d.who && AGENTS[it.agent] && it.agent !== 'harness';
  // 결과가 없거나 받아들여지지 않은 조회: 에이전트가 읽고 다음 조회로 넘어가는 평범한 단계라 빨간 오류로 보이지 않는다
  const why = failed ? errorText(it.error) : '';
  const missing = failed && /없습니다|찾지 못|없음|아닙니다/.test(why);
  const inner = html`
    <span class="act-card-main">
      <span class="act-card-title"><b>${d.label}</b>${d.detail && html`<span class="act-card-detail">${d.detail}</span>`}</span>
      ${silent ? html`<span class="act-facts">결과가 기록되지 않았습니다.</span>`
        : running ? html`<span class="act-pending">결과를 기다리는 중<${Dots} /></span>`
        : failed ? html`<span class="act-error">${inline(why, { onEvidence: richCtx.onEvidence })}</span>`
        : d.facts.length ? html`<${Facts} facts=${d.facts} />` : html`<span class="act-facts">조회를 마쳤습니다</span>`}
    </span>
    ${(took || failed || clickable || who || d.href || d.note || go) && html`<span class="act-card-side">
      ${who && html`<span class=${'act-who-tag tone-' + a.tone} title=${`${agentName(it.agent)}가 읽었습니다`}><span class="dot"></span>${a.label}</span>`}
      ${took && html`<span class="act-ms" title="조회에 걸린 시간">${took}</span>`}
      ${failed && html`<span class=${cx('chip chip-outline', missing ? 'tone-neutral' : 'tone-warn')}
        title="에이전트가 이 결과를 읽고 다음 조회를 정합니다">${missing ? '결과 없음' : '조회 안 됨'}</span>`}
      ${clickable && html`<${EvidenceMark} id=${it.evidenceId} />`}
      ${d.href && html`<a class="act-open" href=${d.href}>${d.hrefLabel || '열기'}<${Icon} name="arrowRight" size=${13} /></a>`}
      ${d.note && html`<span class="act-note" title=${d.noteTitle || undefined}>${d.note}</span>`}
      ${go && html`<span class="act-open">${d.goLabel || '보기'}<${Icon} name="arrowRight" size=${13} /></span>`}
    </span>`}`;
  return html`
    <li class=${cx('act-row act-tool', 'tone-' + a.tone, failed && 'is-failed', running && live && 'is-running')}>
      <span class="act-time" title=${clockTitle(it.t)}>${clock(it.t)}</span>
      <span class=${cx('act-node act-node-icon', failed && 'tone-neutral')} title=${agentName(it.agent)}>
        ${running && live ? html`<span class="act-spin"></span>` : html`<${Icon} name=${failed ? 'minus' : d.icon} />`}</span>
      <div class="act-body">
        ${clickable
          ? html`<button type="button" class="act-card is-link" title=${`근거 자료 ${it.evidenceId} 열기`} onClick=${() => ctx.openEvidence(it.evidenceId)}>${inner}</button>`
          : go ? html`<button type="button" class="act-card is-link" title=${d.goLabel} onClick=${go}>${inner}</button>`
          : html`<div class="act-card">${inner}</div>`}
      </div>
    </li>`;
}

/** 계획 글의 가정 번호를 다듬는다. "종목 수(A1)"처럼 가정 이름의 앞부분 뒤에 붙은 번호는 그 말과 합쳐 가정 이름 표식 하나로,
 *  그 밖의 괄호 속 가정 번호는 괄호 없이 표식으로 둔다(표식은 inline 이 그린다). 모르는 번호는 그대로 둔다. */
function tidyPlan(text, byId = {}) {
  const src = String(text || '');
  const re = /\s*\(\s*(A\d{1,3}(?:\s*[,·]\s*A\d{1,3})*)\s*\)/g;
  let out = '', last = 0, g;
  while ((g = re.exec(src))) {
    const before = out + src.slice(last, g.index);
    const ids = g[1].split(/\s*[,·]\s*/);
    last = g.index + g[0].length;
    if (!ids.every(id => byId[id])) { out = before + g[0]; continue; }
    if (ids.length > 1) { out = `${before} ${ids.join(', ')}`; continue; }
    const label = String(byId[ids[0]].label || '').replace(/…$/, '');
    let cut = 0;
    for (let k = Math.min(label.length, before.length); k >= 2; k -= 1) {
      const head = label.slice(0, k);
      if ((k === label.length || label[k] === ' ') && before.endsWith(head)
        && (before.length === k || /[\s(「'"‘“·,]/.test(before[before.length - k - 1]))) { cut = k; break; }
    }
    out = cut ? before.slice(0, -cut) + ids[0] : `${before} ${ids[0]}`;
  }
  return out + src.slice(last);
}

/** 에이전트가 밝힌 계획. 계획을 바꿨으면 바꾸기 전 계획을 접어 둔다. */
function PlanItem({ it, richCtx }) {
  const a = agentDef(it.agent);
  const name = PLAN_LABEL[it.agent] || '계획';
  const byId = richCtx.assumptionById || {};
  return html`
    <li class=${cx('act-row act-plan', 'tone-' + a.tone, it.change && 'is-change')} id=${it.anchor}>
      <span class="act-time" title=${clockTitle(it.t)}>${clock(it.t)}</span>
      <span class="act-node act-node-icon act-plan-node" title=${agentName(it.agent)}><${Icon} name=${it.change ? 'refresh' : 'route'} /></span>
      <div class="act-body">
        <div class="act-plan-card">
          <div class="act-plan-hd">
            <b>${it.change ? '계획 변경' : name}</b>
            <span class="act-plan-who">${agentName(it.agent)}</span>
          </div>
          <${Rich} text=${tidyPlan(it.text, byId)} ctx=${richCtx} class="act-plan-text" />
          ${it.change && it.prev && html`<details class="act-plan-prev">
            <summary><${Icon} name="chevronRight" size=${12} />바꾸기 전 ${name}</summary>
            <${Rich} text=${tidyPlan(it.prev.text, byId)} ctx=${richCtx} />
          </details>`}
        </div>
      </div>
    </li>`;
}

/** 실행 번호 → "11-11 08:19 점검"(목록에 있으면 그 실행의 시각) */
function runLabel(id, runs) {
  const r = (runs || []).find(x => x.run_id === id);
  const when = r?.created_at ? dateTime(r.created_at) : runIdTime(id);
  return when ? `${when.slice(5)} 점검` : '앞선 점검';
}

/** 올린 계좌 보유내역 파일을 읽음(계좌 파일 점검의 첫 기록. 이 점검의 보유내역 수치가 어디서 왔는지) */
function FileItem({ it }) {
  const days = (Array.isArray(it.periods) ? it.periods : []).map(String).sort();
  const facts = [it.account, days.length > 0 && `기준일 ${num(days.length)}개(${days[0]} ~ ${days.at(-1)})`, isNum(it.rows) && `${num(it.rows)}행`,
    it.sample && '시연용 예시 파일'].filter(Boolean);
  return html`
    <li class="act-row act-tool act-mile act-loaded tone-neutral">
      <span class="act-time" title=${clockTitle(it.t)}>${clock(it.t)}</span>
      <span class="act-node act-node-icon" title="담당자가 올린 파일"><${Icon} name="doc" /></span>
      <div class="act-body">
        <div class="act-card">
          <span class="act-card-main">
            <span class="act-card-title"><b>올린 계좌 보유내역 파일을 읽음</b>${it.fileName && html` <span class="act-file-name">${it.fileName}</span>`}</span>
            <span class="act-facts">${facts.join(' · ')}${facts.length ? '. ' : ''}이 점검의 보유내역 수치는 이 파일에서 읽습니다. 13F 공시는 읽지 않습니다.</span>
          </span>
        </div>
      </div>
    </li>`;
}

/** 담당자가 확정한 가정을 불러옴(선정 논리 분해를 건너뜀) */
function LoadedItem({ it, m, ctx }) {
  const n = isNum(it.count) ? it.count : m.assumptions.length;
  return html`
    <li class="act-row act-tool act-mile act-loaded tone-neutral">
      <span class="act-time" title=${clockTitle(it.t)}>${clock(it.t)}</span>
      <span class="act-node act-node-icon" title="담당자가 확정한 가정"><${Icon} name="user" /></span>
      <div class="act-body">
        <div class="act-card">
          <span class="act-card-main">
            <span class="act-card-title"><b>${n ? `확정된 가정 ${num(n)}개 불러옴` : '확정된 가정 불러옴'}</b></span>
            <span class="act-facts">담당자가 확정한 가정으로 점검합니다. 선정 논리를 다시 나누는 단계는 건너뜁니다.</span>
          </span>
          ${it.fromRun && canOpenRun(it.fromRun, ctx.runs) && html`<span class="act-card-side">
            <a class="act-open" href=${runPath(it.fromRun)} title="가정을 확정한 점검을 이 화면에서 엽니다">${runLabel(it.fromRun, ctx.runs)}의 가정<${Icon} name="arrowRight" size=${13} /></a>
          </span>`}
        </div>
      </div>
    </li>`;
}

/** 요약 보고서 수치 대조에서 걸린 곳(문장 위치 → 숫자. 숫자에 마우스를 올리면 사유) */
function GroundingRows({ rows, m, signals, richCtx }) {
  const groups = [...rows.reduce((g, r) => g.set(r.field, [...(g.get(r.field) || []), r]), new Map())];
  const shown = groups.slice(0, 6), hidden = groups.slice(6).reduce((s, [, t]) => s + t.length, 0);
  const where = field => {
    let x;
    if ((x = /^assumption\[(\w+)\]$/.exec(field))) {
      const a = m.assumptionById?.[x[1]];
      return html`${a ? html`<span class="ref ref-asm" title=${a.statement}>${a.label}</span>` : `가정 ${x[1]}`} 상태 설명`;
    }
    if ((x = /^signal\[(\w+)\]\.(\w+)$/.exec(field))) return html`<span title=${signals[x[1]] ? signalTitle(signals[x[1]], m.assumptionById, m.mode) : undefined}>신호 ${x[1]}</span> ${SIGNAL_FIELD[x[2]] || '설명'}`;
    if ((x = /^discarded\[(\w+)\]$/.exec(field))) return html`<span title=${signals[x[1]] ? signalTitle(signals[x[1]], m.assumptionById, m.mode) : undefined}>버린 신호 ${x[1]}</span> 사유`;
    if (field === 'overall.summary') return '종합 요약';
    // 새 문구는 이미 한국어다("가정 A4 상태 설명"). 가정 번호는 짧은 이름 표식으로 바뀐다.
    return /[가-힣]/.test(field) ? inline(plain(field).replace(/^가정 (?=A\d+\b)/, ''), richCtx) : '요약 보고서 문장';
  };
  return html`
    <ul class="act-err-list">
      ${shown.map(([field, list]) => html`<li><span class="act-err-where">${where(field)}</span>
        <span class="act-err-nums">${list.map(r => html`<span class="act-quote" title=${r.reason || undefined}>${r.text}</span>`)}</span></li>`)}
      ${hidden > 0 && html`<li class="faint">그 밖에 ${hidden}곳</li>`}
    </ul>`;
}

/** 돌려보낸 제출 뒤의 흐름: 에이전트가 사유를 읽고 고쳐 다시 냈는지, 그 제출이 통과했는지 */
function returnedOutcome(it, live) {
  if (it.next?.status === 'ok') return { key: 'fixed', icon: 'check', text: '반려 사유를 반영해 고친 제출이 다시 들어왔고, 통과했습니다.' };
  if (it.next?.status === 'rejected') {
    return it.fixed ? { key: 'fixed', icon: 'refresh', text: '고쳐 다시 냈지만 한 번 더 돌려보냈고, 그다음 제출에서 통과했습니다.' }
      : { key: 'again', icon: 'refresh', text: '고쳐 다시 냈지만 한 번 더 돌려보냈습니다.' };
  }
  if (live) {
    return it.next ? { key: 'fixing', icon: 'refresh', text: '고쳐 다시 제출했습니다. 제출을 검사하는 중입니다.' }
      : { key: 'fixing', icon: 'refresh', text: '에이전트가 사유를 읽고 고치는 중입니다.' };
  }
  return { key: 'open', icon: 'minus', text: it.next ? '다시 제출했지만 제출 검사 결과가 기록되지 않았습니다.' : '다시 제출한 기록이 없습니다.' };
}
const RETURNED_CHIP = { fixed: ['good', '고쳐서 통과'], again: ['neutral', '다시 돌려보냄'], fixing: ['info', '고치는 중'], open: ['warn', '통과 전에 멈춤'] };

/** 코드 검사에서 반려된 제출: 고장이 아니라 점검의 한 단계다. 어느 점검에서 왜 돌려보냈는지 한 줄, 에이전트가 고쳐 다시 낸 결과,
 *  반려 사유 전문은 '자세히'에 둔다. 가정 번호는 이름표로 바꾸지 않는다(돌려보낼 때의 이름이 고친 뒤와 다를 수 있다). */
function ReturnedItem({ it, m, richCtx, live, signals }) {
  const d = describeSubmit(it);
  const r = useMemo(() => returnedSubmit(it.error), [it.error]);
  const textCtx = useMemo(() => ({ onEvidence: richCtx.onEvidence }), [richCtx.onEvidence]);
  const [open, setOpen] = useState(false);
  const out = returnedOutcome(it, live);
  const [chipTone, chipText] = RETURNED_CHIP[out.key];
  const more = r.rows || r.detail;
  return html`
    <li class=${cx('act-row act-tool act-mile act-ret', 'is-' + out.key, 'tone-' + (out.key === 'open' ? 'warn' : 'neutral'))}>
      <span class="act-time" title=${clockTitle(it.t)}>${clock(it.t)}</span>
      <span class="act-node act-node-icon" title="코드 검사에서 반려된 제출"><${Icon} name="refresh" /></span>
      <div class="act-body">
        <div class="act-card">
          <div class="act-card-main">
            <span class="act-card-title"><b>${d.label}</b><span class="act-card-detail">${r.check}에서 돌려보냄${it.attempt > 1 ? ` · ${it.attempt}번째 제출` : ''}</span></span>
            <span class="act-ret-reason">${inline(r.reason, textCtx)}${r.rows && html`<span class="act-err-nums">${r.rows.slice(0, 3).map(x => html`<span class="act-quote" title=${x.reason || undefined}>${x.text}</span>`)}</span>`}</span>
            <span class="act-ret-foot">
              <span class=${'act-after tone-' + (out.key === 'fixed' ? 'neutral' : chipTone)}><${Icon} name=${out.icon} size=${13} />${out.text}</span>
              ${more && html`<button type="button" class=${cx('act-ret-toggle', open && 'is-open')} aria-expanded=${open} onClick=${() => setOpen(v => !v)}>
                ${open ? '접기' : '자세히'}<${Icon} name="chevronDown" size=${13} /></button>`}
            </span>
            ${more && open && html`<div class="act-ret-more">
              ${r.rows ? html`<${GroundingRows} rows=${r.rows} m=${m} signals=${signals} richCtx=${richCtx} />
                  <p class="act-ret-note">요약 보고서 문장의 숫자를 근거 자료의 값과 하나씩 대조했습니다. 숫자 대조에서는 두 번까지 돌려보내고${r.round ? `(이번이 ${r.round.split('/')[0]}번째)` : ''}, 세 번째 제출은 맞지 않는 숫자를 ‘근거 미확인 수치’로 표시한 채 받습니다.</p>`
                : html`<p class="act-ret-detail"><span class="act-ret-k">반려 사유</span>${inline(r.detail, textCtx)}</p>`}
            </div>`}
          </div>
          <span class="act-card-side">
            <span class=${'chip chip-outline tone-' + chipTone}>${out.key === 'fixed' && html`<${Icon} name="check" size=${13} />`}${chipText}</span>
          </span>
        </div>
      </div>
    </li>`;
}

/** 제출: 단계의 매듭 */
function SubmitItem({ it, m, ctx, richCtx, live, signals }) {
  const a = agentDef(it.agent);
  const d = describeSubmit(it);
  const running = it.status === 'running';
  if (it.status === 'rejected') return html`<${ReturnedItem} it=${it} m=${m} richCtx=${richCtx} live=${live} signals=${signals} />`;
  const silent = it.status === 'unanswered' || (running && !live);        // 제출 검사 결과가 기록되지 않은 제출
  const retried = it.attempt > 1;
  const title = retried && it.status === 'ok' ? d.title.replace(/제출$/, '다시 제출') : d.title;
  return html`
    <li class=${cx('act-row act-tool act-mile', 'tone-' + a.tone, silent && 'is-silent')} id=${it.anchor || undefined}>
      <span class="act-time" title=${clockTitle(it.t)}>${clock(it.t)}</span>
      <span class="act-node act-node-icon" title=${agentName(it.agent)}>
        ${running && live ? html`<span class="act-spin"></span>` : html`<${Icon} name=${silent ? 'minus' : 'check'} />`}</span>
      <div class="act-body">
        <div class="act-card">
          <div class="act-card-main">
            <span class="act-card-title"><b>${running || silent ? d.label : title}</b></span>
            ${silent ? html`<span class="act-facts">제출 검사 결과가 기록되지 않았습니다.${it.next ? ' 에이전트가 다시 제출했습니다.' : ''}</span>`
              : running ? html`<span class="act-pending">제출을 검사하는 중<${Dots} /></span>`
              : html`<${Facts} facts=${d.facts} />`}
          </div>
          <span class="act-card-side">
            ${it.status === 'ok' && d.pass && html`<span class=${'chip tone-' + (d.passTone || 'good')} title=${d.passTitle}><${Icon} name="shieldCheck" size=${13} />${d.pass}</span>`}
            ${it.status === 'ok' && it.evidenceId && html`<button type="button" class="ref ref-ev act-ev" title=${`근거 자료 ${it.evidenceId} 열기`}
              onClick=${() => ctx.openEvidence(it.evidenceId)}>${it.evidenceId}</button>`}
          </span>
        </div>
      </div>
    </li>`;
}

/** 제출 재요청, 실행 오류 */
function NoticeItem({ it, richCtx }) {
  const error = it.kind === 'error';
  return html`
    <li class=${cx('act-row act-tool act-notice', error ? 'tone-bad' : 'tone-warn')}>
      <span class="act-time" title=${clockTitle(it.t)}>${clock(it.t)}</span>
      <span class="act-node act-node-icon"><${Icon} name=${error ? 'alert' : 'refresh'} /></span>
      <div class="act-body">
        <div class="act-card">
          <span class="act-card-main">
            <span class="act-card-title"><b>${error ? '실행이 중단됐습니다' : '제출을 다시 요청했습니다'}</b>
              ${!error && AGENTS[it.agent] && it.agent !== 'harness' && html`<span class="act-card-detail">${agentName(it.agent)}에게</span>`}</span>
            <span class="act-error">${inline(error ? failureText(it.text).text : nudgeText(it.text), richCtx)}</span>
          </span>
        </div>
      </div>
    </li>`;
}

/** 반대 측 추가 조사 요청 → 다시 조회 → 판정 갱신(③과 ④ 사이). 요청 카드(반대 측이 무엇을 물었나)와 결과 카드(무엇을 다시 봤고
 *  판정이 어떻게 됐나) 두 장으로 보인다. 그 사이에는 조사 에이전트의 발화·조회·제출이 평소처럼 놓인다. */
const dirOf = k => DIRECTION[k] || { label: '판정 없음', tone: 'neutral' };
const DirChip = ({ k }) => html`<span class=${'chip tone-' + dirOf(k).tone}><span class="dot"></span>${dirOf(k).label}</span>`;
const toolNames = (tools, mode) => (tools || []).map(t => toolDef(t, mode)?.label || '자료 조회');

function FollowupItem({ it, m, richCtx }) {
  const request = it.stage === 'request';
  const done = !request && it.status === 'submitted';
  const rows = request ? it.requests || [] : it.items || [];
  const changed = rows.filter(x => x.changed).length;
  const unavailable = rows.filter(x => x.outcome === 'PUBLIC_DATA_UNAVAILABLE').length;
  const kept = rows.filter(x => x.outcome === 'RECHECKED' && !x.changed).length;
  const tone = request ? agentDef('redteam').tone : done ? agentDef('investigator').tone : 'warn';
  // 결과 제목: 판정이 바뀐 것, 다시 조회했지만 그대로인 것, 공개 자료로 답할 수 없어 운용사 질의로 넘긴 것(조회하지 않음)
  const title = request ? `반대 측 추가 조사 요청 ${num(rows.length)}건`
    : !done ? '추가 조사 결과가 제출되지 않았습니다'
    : [changed && `판정 갱신 ${num(changed)}건`, kept && `다시 조회 뒤 판정 유지 ${num(kept)}건`,
      unavailable && `공개 자료로 확인 불가 ${num(unavailable)}건`].filter(Boolean).join(' · ') || '추가 조사 결과';
  const looked = toolNames(it.tools, m?.mode);
  // 다시 조회하지 않은 것은 실패가 아니다: 공개 자료로 답할 수 없는 요청은 조회 대신 운용사 질의로 넘긴다
  const detail = request ? '조사 에이전트가 요약 보고서 전에 한 번 더 조회합니다'
    : it.lookups ? `다시 조회 ${num(it.lookups)}회${looked.length ? ` · ${looked.join(', ')}` : ''}`
    : done && unavailable === rows.length ? '조회 대신 운용사 질의로' : done ? '다시 조회하지 않음' : '';
  return html`
    <li class=${cx('act-row act-tool act-mile act-fu', 'tone-' + tone)}>
      <span class="act-time" title=${clockTitle(it.t)}>${clock(it.t)}</span>
      <span class="act-node act-node-icon" title=${request ? '반대 측 에이전트의 요청' : '추가 조사 결과'}><${Icon} name=${request ? 'swords' : 'refresh'} /></span>
      <div class="act-body">
        <div class="act-card">
          <div class="act-card-main">
            <span class="act-card-title"><b>${title}</b>${detail && html`<span class="act-card-detail">${detail}</span>`}</span>
            ${!request && !done && html`<span class="act-error">${plain(it.text || '')}</span>`}
            <ul class="act-fu-list">${rows.map(x => html`
              <li key=${x.signal_id}>
                <span class="act-fu-sig">${x.signal_id}</span>
                <div class="act-fu-body">
                  ${request ? html`
                    ${x.title && html`<p class="act-fu-title">${plain(x.title)}</p>`}
                    <p class="act-fu-line"><span class="act-fu-k">요청</span><span>${inline(plain(x.request || ''), richCtx)}</span></p>
                    ${x.label_before && html`<p class="act-fu-line"><span class="act-fu-k">조사 단계 판정</span><span><${DirChip} k=${x.label_before} /></span></p>`}`
                  : html`
                    <p class="act-fu-change">${x.changed
                      ? html`<${DirChip} k=${x.label_before} /><${Icon} name="arrowRight" size=${13} /><${DirChip} k=${x.label_after} />`
                      : html`<${DirChip} k=${x.label_after} /><span class="act-fu-same">판정 유지</span>`}</p>
                    <p class="act-fu-line"><span class="act-fu-k">${x.outcome === 'RECHECKED' ? '다시 조회' : '공개 자료로 확인 불가'}</span>
                      <span>${x.outcome === 'RECHECKED' ? (toolNames(x.tools, m?.mode).join(', ') || '이번 단계에서 조회한 근거') : '조회하지 않고 운용사 질의로 넘깁니다'}
                        ${x.outcome === 'RECHECKED' && (x.evidence_ids || []).length > 0 && inline(` (${x.evidence_ids.join(', ')})`, richCtx)}</span></p>
                    ${x.finding && html`<p class="act-fu-text">${inline(plain(x.finding), richCtx)}</p>`}
                    ${x.manager_question && html`<p class="act-fu-line"><span class="act-fu-k">운용사 질의</span><span>${plain(x.manager_question)}</span></p>`}`}
                </div>
              </li>`)}</ul>
          </div>
          ${request && isNum(it.maxLookups) && html`<span class="act-card-side"><span class="chip chip-outline tone-neutral">조회 최대 ${num(it.maxLookups)}회</span></span>`}
        </div>
      </div>
    </li>`;
}

/** 조사 과정의 자리 이름(다른 화면이 주소 ?at= 으로 가리킨다): 반대 측 검증 단계, 조사 에이전트가 계획을 바꾼 첫 자리. 없으면 null.
 *  가벼운 문서(실행 기록의 도구 입출력을 줄인 것)로 불러도 같은 이름이 나온다: 이름은 단계와 기록의 순서로만 정한다. */
export function activityTargets(m) {
  const { phases, plans } = prepare(m?.activity || []);
  const changes = plans.filter(x => x.change && x.anchor);
  return {
    redteam: phases.find(x => x.name === 'redteam')?.anchor || null,
    planChange: (changes.find(x => x.agent === 'investigator') || changes[0])?.anchor || null,
  };
}

/** 조사 과정 맨 위 한 줄: 이 점검에서 있었던 일을 실행 기록에서 센 수로만 적고, 그 자리로 가는 단추를 붙인다. 0인 것은 적지 않는다.
 *  공시·자료를 조회한 횟수와 결과를 제출한 횟수, 계획 변경 수(변경마다 그 자리로), 반대 측 검증에서 영향을 낮추거나 기각한 신호 수(판정 제출 자리로). */
function decided(phases, plans) {
  const tools = phases.flatMap(p => p.items).filter(x => x.kind === 'tool');
  const judged = tools.filter(x => x.tool === 'submit_verdicts' && x.status === 'ok').at(-1);
  // 조사 에이전트가 버린 신호의 재검토(⑨)는 뺀다: 남은 신호에 대한 판정만 센다
  const verdicts = (judged?.input?.verdicts || []).filter(v => v && typeof v === 'object' && !(v.checks_performed || []).includes('⑨'));
  return {
    tools, judged, submits: tools.filter(x => x.submit).length, changes: plans.filter(x => x.change && x.anchor),
    down: verdicts.filter(v => v.verdict === 'DOWNGRADE').length, out: verdicts.filter(v => v.verdict === 'DISMISS').length,
  };
}

/** 그 한 줄의 수만(시험용): { tools, lookups, submits, planChanges: [자리 이름], lowered, dismissed, verdictsAt } */
export function activityFacts(m) {
  const { phases, plans } = prepare(m?.activity || []);
  const d = decided(phases, plans);
  return { tools: d.tools.length, lookups: d.tools.length - d.submits, submits: d.submits, planChanges: d.changes.map(x => x.anchor),
    lowered: d.down, dismissed: d.out, verdictsAt: d.judged?.anchor || null };
}

function Decided({ phases, plans, onJump }) {
  const { tools, submits, changes, judged, down, out } = decided(phases, plans);
  if (!tools.length && !changes.length && !down && !out) return null;
  return html`
    <ul class="act-decided" aria-label="이 점검에서 있었던 일">
      ${tools.length > submits && html`<li>공시·자료 조회 <b class="num">${num(tools.length - submits)}회</b></li>`}
      ${submits > 0 && html`<li>결과 제출 <b class="num">${num(submits)}회</b></li>`}
      ${changes.length > 0 && html`<li>계획 변경 <b class="num">${num(changes.length)}회</b>
        <span class="act-decided-go">${changes.map(x => html`<button type="button" class="act-plans-at" key=${x.key} title="조사 과정에서 이 계획 변경 보기"
          onClick=${() => onJump(x)}>${clock(x.t)}<${Icon} name="chevronDown" size=${12} /></button>`)}</span></li>`}
      ${down + out > 0 && html`<li>반대 측 검증에서 낮추거나 기각한 신호 <b class="num">${num(down + out)}건</b>
        <small>${[down && `${REDTEAM.DOWNGRADE.short} ${num(down)}건`, out && `${REDTEAM.DISMISS.short} ${num(out)}건`].filter(Boolean).join(' · ')}</small>
        ${judged.anchor && html`<span class="act-decided-go"><button type="button" class="act-plans-at act-decided-link" title="조사 과정에서 반대 측 판정 제출 보기"
          onClick=${() => onJump(judged)}>판정 보기<${Icon} name="chevronDown" size=${12} /></button></span>`}</li>`}
    </ul>`;
}

function Summary({ m, phases, live, ctx }) {
  const local = !!ctx?.local;   // 구독·요금제 한도 같은 운영 정보는 로컬 주소(운영자)에서만 보인다
  const s = m.stats;
  const byAgent = AGENT_ORDER.filter(a => s.lookupsByAgent?.[a]).map(a => `${AGENTS[a].label} ${num(s.lookupsByAgent[a])}회`).join(' · ');
  const tools = phases.flatMap(p => p.items).filter(x => x.kind === 'tool');
  const returned = tools.filter(x => x.status === 'rejected' && x.submit);
  const rejLookup = tools.filter(x => x.status === 'rejected' && !x.submit).length;
  // 반려된 제출은 고쳐 다시 내는 평범한 단계다: 모두 고쳐 통과했으면 그렇게 적는다. 결과를 얻지 못한 조회는 따로 적는다
  const fixedAll = returned.length > 0 && returned.every(x => x.fixed);
  const rejNote = [fixedAll && '모두 고쳐 다시 제출해 통과', rejLookup && `결과를 얻지 못한 조회 ${num(rejLookup)}건`].filter(Boolean).join(' · ');
  const llm = m.llm || {};
  // 금액을 아는 실행은 정가 환산 비용을 여기에 적는다. 토큰 수·요금제 한도·기록 무결성은 맨 아래 '기술 정보'에 접어 둔다(TechInfo)
  const cost = isNum(s.costUsd) ? html`<div><dt>모델 비용</dt><dd>약 ${usdCents(s.costUsd)}<small>정가 환산</small></dd></div>` : null;
  return html`
    <dl class="act-summary">
      <div><dt>${live ? '지금까지 걸린 시간' : '걸린 시간'}</dt><dd>${live ? html`<${LiveDuration} since=${m.createdAt} floor=${s.durationSec} />` : duration(s.durationSec)}</dd></div>
      <div><dt>에이전트가 고른 조회</dt><dd>${num(s.lookups)}회${byAgent && html`<small>${byAgent}</small>`}</dd></div>
      <div><dt>코드 검사에서 반려된 제출</dt><dd>${num(returned.length)}건${rejNote && html`<small>${rejNote}</small>`}</dd></div>
      ${llm.name && html`<div><dt>모델</dt><dd>${llm.name}${llm.others?.length ? html`<small>${llm.others.map(o => `${AGENTS[o.agent]?.label || o.agent} ${o.name}`).join(' · ')}</small>` : null}</dd></div>`}
      ${cost}
    </dl>`;
}

/** 기술 정보(맨 아래에 접어 둔다): 모델 사용량(토큰 수), 요금제 한도 사용(운영자 화면에서만), 기록 무결성(해시).
 *  점검 결과를 읽는 데는 필요하지 않은 값이라 펼쳐야 보인다. 적을 것이 없으면 그리지 않는다. */
function TechInfo({ m, live, ctx }) {
  const local = !!ctx?.local;   // 구독·요금제 한도 같은 운영 정보는 로컬 주소(운영자)에서만 보인다
  const s = m.stats;
  // 금액을 모르는 실행(구독으로 돈 실행: Codex 등)은 토큰 수를 적는다. 0달러나 빈 칸으로 보이지 않게 한다.
  const usage = isNum(s.costUsd) ? null
    : s.tokens ? html`<div><dt>모델 사용량(토큰)</dt><dd><span><span class="nowrap">입력 ${tokenCount(s.tokens.input)}</span> · <span class="nowrap">출력 ${tokenCount(s.tokens.output)}</span></span><small>${s.subscription ? (local ? '구독 사용(비용 없음)' : '') : '금액 기록 없음'}${m.apiEstimate ? html`${s.subscription && !local ? null : ' · '}<span>API 정가 환산 약 <span class="nowrap">${usdCents(m.apiEstimate.usd)}(추정)</span></span>` : null}</small></dd></div>`
    : s.subscription && local ? html`<div><dt>모델 사용량</dt><dd>구독 사용(비용 없음)</dd></div>` : null;
  // 구독 요금제 한도: 실행 앞뒤 사용률 차이(계정 전체 값, 정수 %라 1%p 미만은 0으로 나온다)
  const plan = local && m.planUsage?.windows?.length ? html`<div><dt>요금제 한도 사용</dt><dd><span>${m.planUsage.windows.map((w, i) => html`${i ? ' · ' : ''}<span class="nowrap">${w.label} +${num(w.delta)}%p</span>`)}</span><small>실행 앞뒤 차이(계정 전체)</small></dd></div>` : null;
  const ig = !live && m.integrity?.head ? m.integrity : null;
  if (!usage && !plan && !ig) return null;
  return html`
    <details class="act-tech">
      <summary><${Icon} name="chevronRight" size=${13} />기술 정보</summary>
      <div class="act-tech-body">
        ${(usage || plan) && html`<dl class="act-tech-list">${usage}${plan}</dl>`}
        ${ig && html`<${Integrity} ig=${ig} ctx=${ctx} />`}
      </div>
    </details>`;
}

/** 참고 자료를 주제별로 묶는다: [{ title, agents[] }] */
function groupPlaybooks(list) {
  const map = new Map();
  for (const p of list || []) {
    const key = p.topic || p.title;
    if (!key || !p.title) continue;
    if (!map.has(key)) map.set(key, { title: p.title, agents: [] });
    if (p.agent && !map.get(key).agents.includes(p.agent)) map.get(key).agents.push(p.agent);
  }
  return [...map.values()];
}

/** 조사 과정 맨 위: 에이전트가 세운 계획(바꿨으면 그 횟수와 마지막 변경), 확정된 가정, 읽은 참고 자료, 직접 찾은 신호 */
function PlanSummary({ m, ctx, plans, onJump, richCtx }) {
  const rows = AGENT_ORDER.map(agent => {
    const mine = plans.filter(p => p.agent === agent);
    return { agent, first: mine.find(p => !p.change) || mine[0], changes: mine.filter(p => p.change) };
  }).filter(r => r.first);
  const books = groupPlaybooks(m.playbooks);
  const titles = new Map();                                        // 직접 등록한 신호의 제목(실행 기록에서)
  for (const it of m.activity.flatMap(p => p.items)) {
    if (it.kind === 'tool' && it.tool === 'propose_signal' && it.status === 'ok' && it.output?.signal_id) titles.set(it.output.signal_id, String(it.input?.title || ''));
  }
  const proposed = (m.proposedSignalIds || []).map(id => ({ id, title: titles.get(id) || m.topSignals.find(s => s.id === id)?.raw?.title || m.discarded.find(d => d.id === id)?.raw?.title || '' }));
  const src = m.assumptionsSource?.kind === 'confirmed' ? m.assumptionsSource : null;
  // 반대 측 추가 조사 요청 → 다시 조회 → 판정 갱신(요청이 있었던 실행만)
  const fuItems = m.activity.flatMap(p => p.items).filter(x => x.kind === 'followup');
  const fuReq = fuItems.find(x => x.stage === 'request'), fuDone = fuItems.find(x => x.stage === 'done');
  const fuUnavailable = (fuDone?.items || []).filter(x => x.outcome === 'PUBLIC_DATA_UNAVAILABLE').length;
  const fuLine = fuReq && [
    `반대 측 요청 ${num((fuReq.requests || []).length)}건`,
    fuDone ? `다시 조회 ${num(fuDone.lookups || 0)}회` : '다시 조회하는 중',
    fuDone?.status === 'submitted' ? `판정 갱신 ${num(fuDone.changed || 0)}건` : fuDone ? '결과 제출 없음' : null,
  ].filter(Boolean).join(' → ') + (fuUnavailable ? ` · 공개 자료로 확인 불가 ${num(fuUnavailable)}건(운용사 질의로)` : '');
  if (!rows.length && !books.length && !proposed.length && !src && !fuLine) return null;
  const inBrief = id => Boolean(m.brief) && (m.topSignals.some(s => s.id === id) || m.discarded.some(d => d.id === id));
  const n = src && (isNum(src.count) ? src.count : m.assumptions.length);
  return html`
    <section class="act-plans card" aria-label="에이전트가 세운 계획">
      ${rows.length > 0 && html`
        <header class="act-plans-hd">
          <span class="act-plans-title"><${Icon} name="route" size=${15} />에이전트가 세운 계획</span>
          <span class="act-plans-sub">조사 전에 무엇을 먼저 왜 확인할지 밝히고, 순서를 바꾸면 이유를 남깁니다.</span>
        </header>
        <ol class="act-plans-list">${rows.map(r => html`
          <li class=${'act-plans-row tone-' + agentDef(r.agent).tone} key=${r.agent}>
            <span class="act-plans-who"><span class="dot"></span>${PLAN_LABEL[r.agent] || '계획'}</span>
            <div class="act-plans-body">
              <p class="act-plans-text">${inline(plain(tidyPlan(r.first.text, m.assumptionById)), richCtx)}</p>
              ${r.changes.length > 0 && html`<p class="act-plans-change"><${Icon} name="refresh" size=${12} />
                <span><b>계획 변경${r.changes.length > 1 ? ` ${num(r.changes.length)}회` : ''}</b> ${inline(plain(tidyPlan(r.changes.at(-1).text, m.assumptionById)), richCtx)}</span></p>`}
            </div>
            ${r.first.anchor && html`<button type="button" class="act-plans-at" title="조사 과정에서 이 계획 보기" onClick=${() => onJump(r.first)}>
              ${clock(r.first.t)}<${Icon} name="chevronDown" size=${12} /></button>`}
          </li>`)}
        </ol>`}
      ${(src || books.length > 0 || proposed.length > 0 || fuLine) && html`
        <dl class=${cx('act-plans-ft', !rows.length && 'is-alone')}>
          ${fuLine && html`<div>
            <dt><${Icon} name="refresh" size=${13} /><span>추가 조사</span></dt>
            <dd>${fuLine}</dd>
          </div>`}
          ${src && html`<div>
            <dt><${Icon} name="user" size=${13} /><span>가정</span></dt>
            <dd>담당자가 확정한 가정${n ? ` ${num(n)}개` : ''}로 시작했습니다.
              ${src.fromRun && canOpenRun(src.fromRun, ctx.runs) && html`<a class="act-open" href=${runPath(src.fromRun)}>${runLabel(src.fromRun, ctx.runs)}의 가정<${Icon} name="arrowRight" size=${13} /></a>`}</dd>
          </div>`}
          ${books.length > 0 && html`<div>
            <dt><${Icon} name="book" size=${13} /><span>참고 자료 <span class="num">${num(books.length)}</span>건</span></dt>
            <dd><ul class="act-plans-items">${books.map(b => html`<li key=${b.title}>${b.title}
              ${b.agents.length > 0 && html`<span class="act-plans-by">${b.agents.map(a => html`<span class=${'act-plans-agent tone-' + agentDef(a).tone}><span class="dot"></span>${agentDef(a).label}</span>`)}</span>`}</li>`)}</ul></dd>
          </div>`}
          ${proposed.length > 0 && html`<div>
            <dt><${Icon} name="sparkle" size=${13} /><span>직접 찾은 신호 <span class="num">${num(proposed.length)}</span>건</span></dt>
            <dd><ul class="act-plans-items">${proposed.map(p => html`<li key=${p.id}>
              ${inBrief(p.id) ? html`<button type="button" class="act-plans-sig" title="요약 보고서에서 이 신호 보기" onClick=${() => ctx.setTab('brief', 'sig-' + p.id)}>${p.id}</button>`
                : html`<span class="act-plans-sig is-static">${p.id}</span>`}${p.title ? plain(p.title) : '조사 에이전트가 등록한 신호'}</li>`)}</ul>
              <span class="act-plans-note">코드의 후보 신호 선별에 잡히지 않은 사실을 조사 에이전트가 근거와 함께 등록했습니다.</span></dd>
          </div>`}
        </dl>`}
    </section>`;
}

/** 기록 무결성: 실행 기록의 이벤트를 앞 이벤트와 이어 해시로 묶은 결과 */
function Integrity({ ig, ctx }) {
  const [copied, setCopied] = useState(false);
  if (!ig?.head) return null;
  const sha = /sha-?256/i.test(ig.algorithm || '');
  const onCopy = async () => {
    const ok = await copyText(ig.head);
    if (ok) { setCopied(true); setTimeout(() => setCopied(false), 2000); ctx.notify('기록 해시를 복사했습니다', 'good'); }
    else ctx.notify('복사하지 못했습니다', 'bad');
  };
  return html`
    <footer class="act-integrity" aria-label="기록 무결성">
      <div class="act-integrity-row">
        <span class="act-integrity-k"><${Icon} name="link" size=${13} />기록 무결성</span>
        ${isNum(ig.events) && html`<span>이벤트 <span class="num">${num(ig.events)}</span>건</span>`}
        <span class="act-integrity-hash"><span class="faint">마지막 해시</span>
          <code class="mono" title=${ig.head}>${ig.head.slice(0, 10)}…${ig.head.slice(-6)}</code>
          <button type="button" class="act-copy" onClick=${onCopy} aria-label="기록 해시 전체 복사" title="해시 전체 복사"><${Icon} name=${copied ? 'check' : 'copy'} size=${13} /></button>
        </span>
      </div>
      <p class="act-integrity-note">실행 기록의 이벤트마다 앞 이벤트의 해시를 이어 ${sha ? 'SHA-256으로 ' : ''}묶어 두었기 때문에, 나중에 한 줄이라도 고치면 드러납니다.</p>
    </footer>`;
}

/** 실행 중: 새 기록을 따라 내려간다. 사용자가 위로 올리면 멈추고, 맨 아래로 오면 다시 따라간다. */
function useFollow(active, signature) {
  const tailRef = useRef(null);
  const follow = useRef(true);
  const [following, setFollowing] = useState(true);
  const set = v => { if (follow.current !== v) { follow.current = v; setFollowing(v); } };
  const toTail = () => {
    const el = tailRef.current;
    if (!el) return;
    const r = el.getBoundingClientRect();
    const delta = r.bottom - window.innerHeight + 112;                 // 멀리 뒤처졌으면 바로, 가까우면 부드럽게
    if (r.bottom > window.innerHeight - 24) window.scrollBy({ top: delta, behavior: delta > window.innerHeight * 0.6 ? 'auto' : 'smooth' });
  };
  useEffect(() => {
    if (!active) return undefined;
    let lastY = window.scrollY;
    // 위로 올린 것이 사용자인지 본다: 위쪽 내용의 높이가 줄어(줄 바꿈이 달라지는 등) 브라우저가 자리를 맞추며 올린 것은 멈출 까닭이 아니다
    let touched = 0;
    const onInput = () => { touched = Date.now(); };
    const onScroll = () => {
      const y = window.scrollY, el = tailRef.current;
      if (el && el.getBoundingClientRect().top < window.innerHeight - 8) set(true);
      else if (y < lastY - 2 && Date.now() - touched < 1500) set(false);
      lastY = y;
    };
    const inputs = ['wheel', 'touchmove', 'keydown', 'pointerdown'];
    inputs.forEach(n => window.addEventListener(n, onInput, { passive: true }));
    window.addEventListener('scroll', onScroll, { passive: true });
    return () => { window.removeEventListener('scroll', onScroll); inputs.forEach(n => window.removeEventListener(n, onInput)); };
  }, [active]);
  useEffect(() => { if (active && follow.current) toTail(); }, [active, signature]);
  return { tailRef, following, jump: () => { set(true); toTail(); } };
}

/** 실행 중에만 1초마다 다시 그린다(이 훅을 쓰는 작은 부품만 다시 그려진다) */
function useTicker(active) {
  const [, setN] = useState(0);
  useEffect(() => {
    if (!active) return undefined;
    const t = setInterval(() => setN(n => n + 1), 1000);
    return () => clearInterval(t);
  }, [active]);
}

/** 실행 중 '지금까지 걸린 시간': 마지막 기록의 시각에 멈춰 있지 않게, 실행을 시작한 때부터 흐르는 시간(머리의 경과 시간과 같은 기준) */
function LiveDuration({ since, floor }) {
  useTicker(true);
  const start = Date.parse(since || '');
  const sec = Number.isFinite(start) ? Math.max(floor || 0, (Date.now() - start) / 1000) : floor;
  return html`${duration(sec)}`;
}

/** 끝 줄의 '새 기록 없이 지난 시간': GPT 가 긴 글(요약 보고서)을 쓰는 동안 화면이 멈춘 것처럼 보이지 않게 한다(10초부터) */
function QuietFor({ since }) {
  useTicker(true);
  const sec = (Date.now() - since) / 1000;
  return sec >= 10 ? html`<span class="act-quiet" title="마지막 기록 뒤로 지난 시간">${duration(sec)}째</span>` : null;
}

/* ───────────────────────── 화면 ───────────────────────── */

const KIND_OPTIONS = [{ key: 'all', label: '전체' }, { key: 'say', label: '판단' }, { key: 'data', label: '자료 조회' }];
const AGENT_OPTIONS = [{ key: 'all', label: '전체' }, ...AGENT_ORDER.map(a => ({ key: a, label: AGENTS[a].label, tone: AGENTS[a].tone }))];

/** 단계 머리의 '돌려보냄' 표시: 모두 고쳐 통과했으면 조용히 '다시 제출 N회', 고치는 중이면 그렇게, 끝내 통과하지 못했으면 주의 */
function PhaseReturned({ list, live }) {
  if (!list?.length) return null;
  const open = list.filter(x => !x.fixed).length;
  const tip = '코드 검사(형식·근거·숫자)에서 반려된 제출입니다. 반려 사유를 반영해 고친 제출이 다시 들어옵니다.';
  if (!open) return html`<span class="act-phase-ret" title=${tip}>다시 제출 ${num(list.length)}회</span>`;
  return live ? html`<span class="act-phase-ret tone-info" title=${tip}>돌려보냄 ${num(list.length)}건 · 고치는 중</span>`
    : html`<span class="act-phase-ret tone-warn" title=${tip}>돌려보냄 ${num(list.length)}건</span>`;
}

export function Activity({ m, ctx }) {
  const [agent, setAgent] = useState('all');
  const [kind, setKind] = useState('all');
  const [closed, setClosed] = useState(() => new Set());      // 접은 단계
  const [opened, setOpened] = useState(() => new Set());      // 펼친 긴 발화
  // 도구 호출을 하나씩 차례로 실행하는 실행 계층(Codex 의 MCP 다리)인지: 끝난 실행은 실행 계층 이름, 실행 중에는 사용량 기록으로 안다
  const serial = /codex/i.test(m.llm?.backend || '') || (m.activity || []).some(p => (p.usage || []).some(u => /codex/i.test(String(u.backend || ''))));
  const { phases, signals, ended, plans } = useMemo(() => prepare(m.activity, { serial }), [m.activity, serial]);
  const richCtx = useMemo(() => ({ onEvidence: ctx.openEvidence, assumptionById: m.assumptionById }), [ctx.openEvidence, m.assumptionById]);
  const live = Boolean(m.running);

  const total = phases.reduce((s, p) => s + p.items.length, 0);
  const settled = phases.reduce((s, p) => s + p.items.filter(x => x.kind === 'tool' && x.status !== 'running').length, 0);
  const signature = `${phases.length}:${total}:${settled}`;
  const changedAt = useMemo(() => Date.now(), [signature]);    // 새 기록이 마지막으로 들어온 때(이 브라우저 시계)
  const { tailRef, following, jump } = useFollow(live, signature);
  // 다시 보기가 끝까지 흐르면 이 화면에 머문다. 머리(권고 카드)가 바뀌며 밀린 끝 줄('요약 보고서 보기')이 다시 보이게 올린다(따라 내려가던 때만)
  const endRef = useRef(null);
  useEffect(() => {
    if (ctx.replayDone && following && endRef.current) endRef.current.scrollIntoView({ block: 'center', behavior: 'auto' });
  }, [ctx.replayDone]);

  if (!phases.length) {
    return live
      ? html`<div class="act"><div class="act-wait"><span class="act-now-node tone-info"><i></i></span>
          <div><b>에이전트를 준비하고 있습니다</b><p>첫 기록이 곧 여기에 나타납니다.</p></div></div></div>`
      : html`<${Empty} icon="activity" title="조사 과정 기록이 없습니다">이 실행에는 에이전트의 활동 기록이 남아 있지 않습니다.</${Empty}>`;
  }

  // 가정 분해 기록이 없는 점검(담당자가 확정한 가정으로 시작해 분해를 건너뜀, 예전 실행): '가정 분해' 거르기를 내놓지 않는다.
  // 막 시작한 점검은 첫 기록이 오기 전이라 그대로 둔다. 확정한 가정으로 시작했으면 그 자리에 어디서 가져왔는지 한 줄로 적는다
  const decomposed = phases.some(p => p.items.some(x => x.agent === 'decomposer'));
  const skipped = !decomposed && (!live || phases.some(p => p.loaded));
  const agentOptions = skipped ? AGENT_OPTIONS.filter(o => o.key !== 'decomposer') : AGENT_OPTIONS;
  const src = skipped && m.assumptionsSource?.kind === 'confirmed' ? m.assumptionsSource : null;
  const srcRun = src?.fromRun && src.fromRun !== m.id && canOpenRun(src.fromRun, ctx.runs) ? src.fromRun : null;
  const srcDay = srcRun ? runIdTime(srcRun).slice(5, 10) : '';
  const replay = live && ctx.replayOf ? ctx.replayOf(m.id) : null;     // 저장된 기록을 배속으로 다시 보는 중

  const match = it => it.kind === 'error'
    || ((agent === 'all' || it.agent === agent)
      && (kind === 'all' || (kind === 'data' ? it.kind === 'tool' && !it.submit : it.kind !== 'tool' || it.submit)));
  const visible = phases.map(p => ({ ...p, shown: p.items.filter(match) }))
    .filter(p => (agent === 'all' && kind === 'all') || p.shown.length);
  const filtered = agent !== 'all' || kind !== 'all';
  const allClosed = visible.length > 0 && visible.every(p => closed.has(p.key));
  const toggle = (setter, key) => setter(prev => { const next = new Set(prev); next.has(key) ? next.delete(key) : next.add(key); return next; });

  // 지금 하는 일: 결과를 기다리는 조회가 있으면 그 조회, 없으면 생각하는 중
  const lastPhase = phases.at(-1);
  const pending = live ? phases.flatMap(p => p.items).filter(x => x.kind === 'tool' && x.status === 'running').at(-1) : null;
  const nowAgent = pending?.agent || lastPhase.items.at(-1)?.agent || lastPhase.agent || 'investigator';
  const nowAgentKey = AGENTS[nowAgent] && nowAgent !== 'harness' ? nowAgent : lastPhase.agent || 'investigator';
  // 반려된 제출을 아직 다시 내지 않았으면 그 일을 하는 중이라고 밝힌다(멈춘 것처럼 보이지 않게)
  const fixing = live && !pending && lastPhase.items.some(x => x.submit && x.status === 'rejected' && !x.next && x.agent === nowAgentKey);
  const nowVerb = pending ? (toolDef(pending.tool, m.mode)?.verb || '자료를 조회하는 중') : fixing ? '돌려받은 제출을 고치는 중' : '생각하는 중';

  const renderItem = it => (it.kind === 'say'
    ? html`<${SayItem} key=${it.key} it=${it} open=${opened.has(it.key)} onToggle=${() => toggle(setOpened, it.key)} richCtx=${richCtx} />`
    : it.kind === 'plan' ? html`<${PlanItem} key=${it.key} it=${it} richCtx=${richCtx} />`
    : it.kind === 'loaded' ? html`<${LoadedItem} key=${it.key} it=${it} m=${m} ctx=${ctx} />`
    : it.kind === 'file' ? html`<${FileItem} key=${it.key} it=${it} />`
    : it.kind === 'followup' ? html`<${FollowupItem} key=${it.key} it=${it} m=${m} richCtx=${richCtx} />`
    : it.kind === 'tool'
      ? (it.submit
        ? html`<${SubmitItem} key=${it.key} it=${it} m=${m} ctx=${ctx} richCtx=${richCtx} live=${live} signals=${signals} />`
        : html`<${LookupItem} key=${it.key} it=${it} m=${m} ctx=${ctx} richCtx=${richCtx} live=${live} />`)
      : html`<${NoticeItem} key=${it.key} it=${it} richCtx=${richCtx} />`);

  // 맨 위 한 줄·계획 요약에서 그 계획(또는 판정 제출)이 놓인 자리로: 필터와 접힘을 풀고 화면 가운데로 올려 잠깐 짚어 준다
  const jumpToPlan = p => {
    if (!p?.anchor) return;
    setAgent('all'); setKind('all'); setClosed(new Set());
    setTimeout(() => {
      const el = document.getElementById(p.anchor);
      if (!el) return;
      el.scrollIntoView({ block: 'center', behavior: 'smooth' });
      el.classList.remove('is-flash'); void el.offsetWidth; el.classList.add('is-flash');
      setTimeout(() => el.classList.remove('is-flash'), 1900);
    }, 60);
  };

  return html`
    <div class=${cx('act', live && 'is-live')}>
      <${Decided} phases=${phases} plans=${plans} onJump=${jumpToPlan} />
      <${Summary} m=${m} phases=${phases} live=${live} ctx=${ctx} />
      <${PlanSummary} m=${m} ctx=${ctx} plans=${plans.length ? plans : (m.plans || [])} onJump=${jumpToPlan} richCtx=${richCtx} />

      <div class="act-toolbar">
        <${Segmented} label="에이전트로 걸러 보기" value=${agent} options=${agentOptions} onChange=${setAgent} />
        <${Segmented} label="기록 종류로 걸러 보기" value=${kind} options=${KIND_OPTIONS} onChange=${setKind} />
        <span class="act-toolbar-end">
          ${live && html`<span class=${cx('act-live', replay?.paused && 'is-paused')}><span class=${cx('dot tone-info', !replay?.paused && 'dot-live')}></span>${replay
            ? `다시 보기 · ${replay.paused ? '멈춤' : replay.hold === 'plan' ? '계획 변경에서 잠시 멈춤' : replay.hold === 'redteam' ? '반대 측 검증 시작에서 잠시 멈춤' : `${num(replay.speed)}배속`}` : '실시간'}</span>`}
          ${replay && html`<button type="button" class="btn btn-sm act-replay-btn" aria-pressed=${replay.paused ? 'true' : 'false'}
            onClick=${() => (replay.paused ? ctx.resumeReplay && ctx.resumeReplay() : ctx.pauseReplay && ctx.pauseReplay())}>
            <${Icon} name=${replay.paused ? 'play' : 'pause'} size=${13} />${replay.paused ? '이어 보기' : '일시 정지'}</button>`}
          <button type="button" class="btn btn-ghost btn-sm" onClick=${() => setClosed(allClosed ? new Set() : new Set(visible.map(p => p.key)))}>
            ${allClosed ? '모두 펼치기' : '모두 접기'}</button>
        </span>
      </div>
      ${src && html`<p class="act-skipped"><${Icon} name="user" size=${13} /><span>${srcDay ? `가정은 지난 점검(${srcDay})에서 확정한 것을 그대로 썼습니다` : '가정은 담당자가 확정한 것을 그대로 썼습니다'}${srcRun && html` · <a href=${runPath(srcRun)}>그 점검 열기<${Icon} name="arrowRight" size=${12} /></a>`}</span></p>`}

      ${!visible.length ? html`
        <div class="act-none"><b>조건에 맞는 기록이 없습니다</b>
          <button type="button" class="btn btn-sm" onClick=${() => { setAgent('all'); setKind('all'); }}>필터 지우기</button></div>` : html`
        <div class="act-timeline">
          ${visible.map(p => {
            const open = !closed.has(p.key);
            const current = live && p === visible.at(-1) && p.key === lastPhase.key;
            const a = p.agent ? agentDef(p.agent) : null;
            const span = isNum(p.t0) && isNum(p.t1) && p.t1 > p.t0 ? duration(p.t1 - p.t0) : null;
            return html`
              <section class=${cx('act-phase', current && 'is-current')} key=${p.key}>
                <button type="button" class="act-row act-phase-hd" id=${p.anchor || undefined} aria-expanded=${open} onClick=${() => toggle(setClosed, p.key)}>
                  <span class="act-phase-n">${p.n ?? (p.icon ? html`<${Icon} name=${p.icon} size=${13} />` : '·')}</span>
                  <span class="act-phase-main">
                    <span class="act-phase-label">${p.label}</span>
                    ${p.desc && html`<span class="act-phase-desc">${phaseText(p.name, p.desc, m.mode)}</span>`}
                    <span class="act-phase-meta">
                      ${a && html`<span class=${'act-phase-agent tone-' + a.tone}><span class="dot"></span>${agentName(p.agent)}</span>`}
                      ${current ? html`<span>진행 중</span>` : span && html`<span>${span}</span>`}
                      ${p.lookups > 0 && html`<span>조회 ${num(p.lookups)}회</span>`}
                      <${PhaseReturned} list=${p.returned} live=${live} />
                      <${Icon} name="chevronDown" class=${cx('act-chevron', !open && 'is-closed')} />
                    </span>
                  </span>
                </button>
                ${open && html`<ol class="act-items">
                  ${p.shown.map(renderItem)}
                  ${!p.shown.length && !current && html`<li class="act-row act-blank"><span class="act-body">${filtered ? '조건에 맞는 기록이 없습니다.' : '이 단계에는 기록이 없습니다.'}</span></li>`}
                </ol>`}
              </section>`;
          })}

          ${live ? html`
            <div class=${cx('act-row act-tail act-now', 'tone-' + agentDef(nowAgentKey).tone)} ref=${tailRef} role="status" aria-live="polite">
              <span class="act-node act-now-node"><i></i></span>
              <span class="act-body"><b>${agentName(nowAgentKey)}</b><span>${nowVerb}</span><${Dots} /><${QuietFor} key=${changedAt} since=${changedAt} /></span>
            </div>`
          : m.status === 'completed' || (ended && m.status !== 'failed') ? html`
            <div class="act-row act-tail tone-good" ref=${endRef}>
              <span class="act-node act-end-node"><${Icon} name="check" /></span>
              <span class="act-body"><b>${ctx.replayDone ? '다시 보기 끝 · 점검 완료' : '점검 완료'}</b>${isNum(m.stats.durationSec) && html`<span>${duration(m.stats.durationSec)} 만에 요약 보고서를 냈습니다</span>`}
                ${!ctx.replayDone && html`<button type="button" class="act-link" onClick=${() => ctx.setTab('brief')}>요약 보고서 보기<${Icon} name="arrowRight" size=${14} /></button>`}</span>
            </div>`
          : html`
            <div class=${cx('act-row act-tail', m.status === 'failed' ? 'tone-bad' : 'tone-warn')}>
              <span class="act-node act-end-node"><${Icon} name=${m.status === 'failed' ? 'x' : 'minus'} /></span>
              <span class="act-body"><b>${m.status === 'failed' ? '요약 보고서를 내지 못하고 멈췄습니다' : '요약 보고서 없이 끝났습니다'}</b></span>
            </div>`}
        </div>`}

      ${live && !following && html`<div class="act-follow"><button type="button" class="btn btn-primary btn-sm" onClick=${jump}>
        <${Icon} name="chevronDown" />최신으로 이동</button></div>`}
      ${!live && ctx.replayDone && m.brief && html`<div class="act-follow"><button type="button" class="btn btn-primary btn-sm act-tail-btn" onClick=${() => ctx.setTab('brief')}>
        요약 보고서 보기<${Icon} name="arrowRight" /></button></div>`}
      <${TechInfo} m=${m} live=${live} ctx=${ctx} />
    </div>`;
}
