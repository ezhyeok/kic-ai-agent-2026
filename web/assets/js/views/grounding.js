// 요약 보고서 숫자 대조: 권고 카드의 '요약 보고서 숫자, 근거와 일치' 타일과, 숫자마다 어디서 왔는지 보여 주는 서랍.
// 서버의 검증기는 요약 보고서 문장 속 숫자를 그 문장이 인용한 근거 안에서만 찾는다(grounding.scope = 'cited-evidence').
// 숫자마다 { field, text, value, unit, span, evidence_id, path, rule } 이 남는다. 화면은 이것을 사람이 읽는 말로 옮긴다:
//   field → 요약 보고서의 어느 자리(종합 요약, 가정 판정, 신호 S1 중요한 이유 …), span → 문장 속 그 숫자의 앞뒤,
//   path → 근거 안의 위치("rows[2].n_equity_positions" → "2025년 2분기 보유 종목 수"), rule → 맞춘 방식(값 그대로, 반올림, 두 값의 차이 …).
// 숫자별 내역이 없는 예전 실행은 요약 수치만 보여 준다.
// 서랍 안의 '숫자를 바꿔 직접 확인'(TryPanel): 요약 보고서 문장의 숫자 하나를 고쳐 서버의 같은 검사에 넣어 본다(POST …/grounding/try).
// 저장된 실행은 바뀌지 않는다. 서버가 없는 화면(읽기 전용 데모, 서버에 닿지 않아 사본으로 연 화면)에서는 이 구획을 그리지 않는다.
import { html, cx, useState, useEffect, useRef, useMemo } from '../lib.js';
import { Icon, Chip, AssumptionTag } from '../ui.js';
import { GROUNDING_RULES, GROUNDING_MISS, EVIDENCE_FIELDS, EVIDENCE_TYPES, METRICS, MANDATE_RULES, ASSUMPTION_STATUS, optionName, evidenceTypeDef } from '../labels.js';
import { num, pct, pp, usdExact, periodLabel, issuerName, issuerFull, josa, isNum, DASH } from '../format.js';
import { evidenceTitle } from './evidence.js';
import { SourceTree, hasSources } from './lineage.js';
import { plain } from '../rich.js';
import { READONLY } from '../mode.js';
import { tryGrounding } from '../api.js';

const list = v => (Array.isArray(v) ? v : []);

/* ───────────────────────── 요약 보고서의 자리(field) ───────────────────────── */

const SIGNAL_PARTS = { 제목: 'headline', '중요한 이유': 'why_it_matters', '반대 측 검증 메모': 'redteam_note' };

/** 서버의 자리 이름 → { kind, label, sub, text(그 자리의 문장), anchor: [탭, 자리] } */
function fieldInfo(field, m) {
  const b = m.brief || {};
  const f = String(field || '');
  let x;
  if (f === '종합 요약') return { kind: 'overall', label: '종합 요약', text: b.overall?.summary || '' };
  if (f === '한 줄 결론') return { kind: 'overall', label: '한 줄 결론', text: b.overall?.headline || '' };
  if ((x = /^가정 (A\d+) 상태 설명$/.exec(f))) {
    const s = list(b.assumption_status).find(y => y?.assumption_id === x[1]);
    return { kind: 'assumption', label: '가정 판정', a: m.assumptionById?.[x[1]] || null, aid: x[1], text: s?.summary || '', anchor: ['assumptions', 'asm-' + x[1]] };
  }
  if ((x = /^신호 (S\d+) (.+)$/.exec(f)) && SIGNAL_PARTS[x[2]]) {
    const t = list(b.top_signals).find(y => y?.signal_id === x[1]);
    const rank = list(m.topSignals).findIndex(y => y.id === x[1]) + 1;           // 요약 보고서 카드의 순위 번호
    const s = rank ? m.topSignals[rank - 1] : null;
    return { kind: 'signal', label: rank ? `신호 ${rank}` : `신호 ${x[1]}`, sid: rank ? x[1] : null, sub: x[2], tip: s?.headline || s?.title,
      text: (t && t[SIGNAL_PARTS[x[2]]]) || '', anchor: ['brief', 'sig-' + x[1]] };
  }
  if ((x = /^버린 신호 (S\d+) 사유$/.exec(f))) {
    const d = list(b.discarded).find(y => y?.signal_id === x[1]);
    return { kind: 'discarded', label: `버린 신호 ${x[1]}`, sub: '버린 이유', text: d?.reason || '', anchor: ['brief', 'sig-' + x[1]] };
  }
  if ((x = /^추가 질의 (\d+) (질문|사유)$/.exec(f))) {
    const q = list(b.ddq_questions)[Number(x[1]) - 1];
    const aid = q?.assumption_id && m.assumptionById?.[q.assumption_id] ? q.assumption_id : null;
    return { kind: 'question', label: `추가 질의 ${x[1]}`, sub: x[2] === '질문' ? '질문' : '이유', text: (q && (x[2] === '질문' ? q.question : q.reason)) || '',
      anchor: ['questions', aid ? 'q-' + aid : undefined] };
  }
  return { kind: 'other', label: /[가-힣]/.test(f) ? f.replace(/[A-Za-z_]+/g, '').trim() || '요약 보고서 문장' : '요약 보고서 문장', text: '' };
}

/** 문장 속 숫자의 앞뒤(근거 번호 괄호는 걷어 낸다): { before, hit, after } */
function snippet(text, item, room = 26) {
  const t = String(text || '');
  if (!t) return null;
  let [s, e] = Array.isArray(item.span) && item.span.length === 2 ? item.span : [-1, -1];
  if (!(s >= 0 && e > s && t.slice(s, e) === item.text)) {
    s = t.indexOf(item.text);
    e = s + String(item.text || '').length;
  }
  if (s < 0) return null;
  const clean = v => plain(v.replace(/\s*\((?:\s*E\d{1,3}\s*[,·]?\s*)+\)/g, '').replace(/\*\*/g, '')).replace(/\s+/g, ' ');
  let before = clean(t.slice(Math.max(0, s - room * 2), s)), after = clean(t.slice(e, e + room * 2));
  const cutB = before.length > room, cutA = after.length > room;
  if (cutB) before = before.slice(-room).replace(/^\S*\s/, '');
  if (cutA) after = after.slice(0, room).replace(/\s\S*$/, '');
  return { before: (cutB || s - room * 2 > 0 ? '…' : '') + before, hit: t.slice(s, e), after: after + (cutA || e + room * 2 < t.length ? '…' : '') };
}

/* ───────────────────────── 근거 안의 위치(path) ───────────────────────── */

/** "rows[2].n_equity_positions" → [{ key: 'rows', idx: '2' }, { key: 'n_equity_positions' }] */
function parsePath(path) {
  const out = [];
  const re = /([A-Za-z_][A-Za-z0-9_]*)|\[([^\]]*)\]/g;
  let x;
  while ((x = re.exec(String(path || '')))) {
    if (x[1]) out.push({ key: x[1] });
    else if (out.length) out[out.length - 1].idx = x[2];
  }
  return out;
}

const SIDE = { old: 'old', new: 'new' };
/** 목록 이름 → 그 목록의 한 줄을 가리키는 말(앞에 붙인다) */
const LIST_WORDS = {
  new_positions_top5: '신규 편입 종목', exited_positions_top5: '전량 매도 종목', largest_weight_changes_top5: '비중 변화가 큰 종목',
  split_adjusted_positions: '분할 보정 종목', identifier_changes: '종목코드 변경 의심', edgar_entities: 'SEC EDGAR 법인', iapd_firms: 'IAPD 등록 법인',
  top_contributors: '기여 상위 발행인', top_detractors: '기여 하위 발행인', top_cumulative_contributors: '누적 기여 상위 발행인',
  top_cumulative_detractors: '누적 기여 하위 발행인', flagged_positions: '확인이 필요한 종목', candidates: '펀드 후보', key_personnel: '핵심 인력',
  client_types: '고객 유형', control_persons: '지배권자', amendments: '정정 공시', top_holdings: '보유 종목', top_issuers: '발행인',
};
/** 묶음 이름 → { 항목: 말 } (같은 항목 이름이라도 묶음에 따라 뜻이 다르다) */
const GROUP_WORDS = {
  raum_change: { change_pct: '규제 기준 운용자산 1년 변화율', change_usd: '규제 기준 운용자산 1년 변화액', from_usd: '1년 전 규제 기준 운용자산',
    to_usd: '최근 규제 기준 운용자산', from_date: '1년 변화율의 앞 시점', to_date: '1년 변화율의 뒤 시점' },
  coverage_13f: { ratio: '13F 포착 비율', equity_value_usd: '13F 포착 비율의 13F 주식 보유액', raum_usd: '13F 포착 비율의 규제 기준 운용자산', period: '13F 포착 비율의 기준 분기' },
  window: { change_pct: '구간 주식 보유액 변화율', change_usd: '구간 주식 보유액 변화', price_effect_usd: '구간 누적 주가 효과', trade_effect_usd: '구간 누적 매매 효과',
    equity_value_start_usd: '구간 시작 주식 보유액', equity_value_end_usd: '구간 끝 주식 보유액', net_selling_quarters: '구간의 순매도 분기 수',
    quarters: '구간의 분기 수', period_start: '구간 시작 분기', period_end: '구간 끝 분기', price_effect_share: '구간 변화 중 주가 효과의 몫',
    trade_effect_share: '구간 변화 중 매매 효과의 몫' },
  turnover_ttm: { value: '최근 4개 분기 회전율', buys_usd: '최근 4개 분기 매수 합계', sells_usd: '최근 4개 분기 매도 합계', avg_equity_value_usd: '다섯 분기말 평균 주식 보유액',
    value_ex_identifier_changes: '종목코드 변경을 뺀 최근 4개 분기 회전율' },
  holding_age: { period_start: '보유 기간을 센 첫 분기', period_end: '보유 기간을 센 마지막 분기', quarter_ends: '보유 기간을 센 분기말 수' },
  benchmark: { return_pct: '벤치마크 분기 총수익률', excess_return_pct: '벤치마크 대비 차이' },
  excluded: { exited_positions: '계산에서 뺀 전량 매도 종목 수', exited_weight: '계산에서 뺀 전량 매도 종목의 비중', new_positions: '계산에서 뺀 신규 편입 종목 수',
    new_weight: '계산에서 뺀 신규 편입 종목의 비중' },
  aum: { total_usd: '브로셔에 적힌 운용 규모', discretionary_usd: '브로셔에 적힌 재량 운용 규모' },
  unpriced_rows_excluded: { rows: '주가를 알 수 없어 뺀 행 수', value_usd: '주가를 알 수 없어 뺀 금액' },
  trailing_12m: { fund_return: '최근 12개월 펀드 수익률', benchmark_return: '같은 12개월 벤치마크 수익률', difference: '최근 12개월 벤치마크 대비 차이' },
  trailing_12m_fund: { fund_return: '펀드만의 최근 12개월 수익률' },
  prospectus: { portfolio_turnover_stated: '투자설명서의 포트폴리오 회전율' },
};
GROUP_WORDS.turnover_ttm_latest = GROUP_WORDS.turnover_ttm;
/** 분기 비교에서 앞에 분기를 붙이면 읽기 쉬운 항목(그 분기 한 시점의 값이거나 그 분기 동안의 값) */
const COMPARE_POINT = new Set(['option_rows', 'option_value_share', 'new_positions_count', 'exited_positions_count', 'new_positions_total_weight', 'net_flow_ratio',
  'quarterly_turnover', 'annualized_turnover', 'equity_value_change_pct', 'price_effect_usd', 'trade_effect_usd', 'quarterly_turnover_ex_identifier_changes']);

const keyWord = k => METRICS[k]?.short || METRICS[k]?.label || EVIDENCE_FIELDS[k] || null;
/** 날짜를 담은 항목: 이름 대신 목록의 줄(분기·시점)이 곧 위치다 */
const DATE_KEYS = new Set(['period', 'period_old', 'period_new', 'date', 'requested_date', 'period_end', 'quarter_end', 'filing_date', 'accepted_date']);

/** 목록의 한 줄을 가리키는 말: 분기, 시점, 가정, 종목 … */
function rowWords(listKey, idx, arr, e, m) {
  const rows = list(arr);
  const pick = r => {
    if (!r || typeof r !== 'object') return '';
    if (r.assumption_id) { const a = m.assumptionById?.[r.assumption_id]; return `가정 ${r.assumption_id}${a?.label ? `(${a.label})` : ''}`; }
    if (listKey === 'assumptions' && /^A\d+$/.test(r.id || '')) { const a = m.assumptionById?.[r.id]; return `가정 ${r.id}${a?.label ? `(${a.label})` : ''}`; }
    if (r.month) { const x = /^(\d{4})-(\d{2})/.exec(r.month); if (x) return `${x[1]}년 ${Number(x[2])}월`; }
    if (r.period) return periodLabel(r.period);
    if (r.date || r.requested_date) { const w = periodLabel(r.date || r.requested_date); return `${/말$/.test(w) ? w : w + '말'} 시점`; }
    if (r.quarter_end) return periodLabel(r.quarter_end);
    if (r.period_end) return periodLabel(r.period_end);
    if (r.issuer) return r.put_call ? optionName(issuerName(r.issuer), r.put_call) : issuerName(r.issuer);
    if (r.sector) return r.sector;
    if (r.series_name) return issuerFull(r.series_name);
    if (r.name) return issuerFull(r.name);
    if (r.code && listKey === 'client_types') return '';
    return '';
  };
  let x;
  const unit = listKey === 'history' ? '시점' : '분기';
  if (idx === '*') return { words: '', all: `모든 ${unit}`, each: `${unit}별 기록`, row: null };
  if ((x = /^-(\d+):$/.exec(idx))) return { words: '', all: `최근 ${x[1]}개 ${unit}`, each: `최근 ${x[1]}개 ${unit}의 기록`, row: null };
  if ((x = /^:(\d+)$/.exec(idx))) return { words: '', all: `처음 ${x[1]}개 ${unit}`, each: `처음 ${x[1]}개 ${unit}의 기록`, row: null };
  if ((x = /^(\d+)\.\.(\d+)$/.exec(idx))) {
    const a = pick(rows[Number(x[1])]), b = pick(rows[Number(x[2])]);
    const sameYear = /^\d{4}년/.test(a) && a.slice(0, 4) === b.slice(0, 4);
    return { words: a && b ? `${a}~${sameYear ? b.replace(/^\d{4}년\s*/, '') : b}` : `${Number(x[2]) - Number(x[1]) + 1}개 분기`, row: null };
  }
  if (/^A\d+$/.test(idx)) { const a = m.assumptionById?.[idx]; return { words: `가정 ${idx}${a?.label ? `(${a.label})` : ''}`, row: null }; }
  if (/^\d+$/.test(idx)) {
    const r = rows[Number(idx)];
    return { words: pick(r) || `${Number(idx) + 1}번째 항목`, row: r || null };
  }
  return { words: '', row: null };
}

/** 근거 하나 안의 위치를 말로. e 가 없으면(가정 기준값처럼 근거 밖의 값) 가정·가이드라인으로 푼다. */
function placeWords(e, path, m) {
  const p = String(path || '').trim();
  if (!p) return '';
  if (/[가-힣]/.test(p) && !/[\[\]_]/.test(p)) return p;                                  // 이미 사람이 읽는 말(법정 기한 등)
  let x;
  if ((x = /^"(.+)"$/.exec(p))) return `‘${issuerFull(x[1])}’ 속 번호`;
  if ((x = /^assumptions\[(A\d+)\]\.(threshold_high|threshold|importance)$/.exec(p))) {
    return `가정 ${x[1]}의 ${x[2] === 'importance' ? '중요도' : x[2] === 'threshold_high' ? '기준 상한' : '기준값'}`;
  }
  if ((x = /^mandate\.(\w+)$/.exec(p))) return `위탁 가이드라인 · ${MANDATE_RULES[x[1]]?.label || '조항'}`;
  if (p.startsWith('brief.')) {
    if (/top_signals|discarded/.test(p)) return '요약 보고서의 신호 수';
    if (/ddq_questions/.test(p)) return '요약 보고서의 추가 질의 수';
    if ((x = /assumption_status\[status=(\w+)\]/.exec(p))) return `'${ASSUMPTION_STATUS[x[1]]?.label || '해당'}' 판정 가정 수`;
    if (/assumption_status/.test(p)) return '요약 보고서의 가정 수';
    return '요약 보고서의 항목 수';
  }
  const segs = parsePath(p);
  if (!segs.length) return '근거의 한 값';
  const d = e?.data && typeof e.data === 'object' ? e.data : {};
  const type = e?.type;
  // 목록의 한 줄(가장 안쪽 목록)
  let node = d, ctxWords = '', listWord = '', row = null, span = null;
  const keys = [];
  for (const s of segs) {
    keys.push(s.key);
    const next = node && typeof node === 'object' ? node[s.key] : undefined;
    if (s.idx != null) {
      const r = rowWords(s.key, s.idx, next, e, m);
      const os = /^option_positions_(old|new)$/.exec(s.key);                        // 옵션 목록: 그 분기를 앞에
      ctxWords = r.words; row = r.row; span = r.all ? r : null;
      listWord = os && d['period_' + os[1]] ? `${periodLabel(d['period_' + os[1]])} 옵션` : LIST_WORDS[s.key] || '';
      node = r.row;
    } else node = next;
  }
  // 옛·새 쪽(old/new, _old/_new)
  let side = keys.find(k => SIDE[k]) || null;
  let base = keys.filter(k => !SIDE[k]);
  let leaf = base.at(-1);
  let sx;
  if (!side && (sx = /^(.+)_(old|new)(_usd)?$/.exec(leaf || ''))) side = sx[2];
  const parent = base.length > 1 ? base.at(-2) : null;
  // 항목 이름
  let word;
  if (parent && GROUP_WORDS[parent]?.[leaf]) word = GROUP_WORDS[parent][leaf];
  else if (leaf === 'weight' && base.includes('max_position')) word = METRICS.max_position_weight.label;
  else if (leaf === 'value' && parent === 'turnover_ttm') word = GROUP_WORDS.turnover_ttm.value;
  else if ((leaf === 'value' || leaf === 'value_text') && type === 'checks') word = '측정값';
  else if (leaf === 'criterion_text' && type === 'checks') word = '기준';
  else if (segs.at(-1).idx != null) word = '';                                           // 목록 자체(행 수를 셀 때)
  else word = keyWord(leaf) || (sx ? keyWord(sx[1]) : null) || (DATE_KEYS.has(leaf) ? (ctxWords ? '' : '기준일') : '근거의 한 값');
  // 앞에 붙일 말: 목록의 줄 → 근거 종류별 맥락
  const periodOf = s => (s === 'old' ? d.period_old : s === 'new' ? d.period_new : null);
  const bits = [];
  if (ctxWords) bits.push(listWord ? `${listWord} ${ctxWords}` : ctxWords);
  if (type === 'position' && d.issuer && !ctxWords) bits.push(issuerName(d.issuer));
  if (side && periodOf(side)) bits.push(periodLabel(periodOf(side)));
  else if (type === 'compare' && !ctxWords && COMPARE_POINT.has(leaf) && d.period_new) bits.push(periodLabel(d.period_new));
  else if (type === 'filing' && d.period && !ctxWords) bits.push(`${periodLabel(d.period)} ${/^NPORT/i.test(d.form || '') ? 'N-PORT' : d.source_kind === 'account_file' ? '계좌 보유내역' : '13F'}`);
  else if (type === 'fund_profile' && keys[0] === 'latest' && d.latest?.period) bits.push(`${periodLabel(d.latest.period)} N-PORT`);
  else if (type === 'quarter_list' && ctxWords && !/13F|N-PORT/.test(ctxWords)) {
    bits[bits.length - 1] = `${bits.at(-1)} ${(Array.isArray(d.quarters) ? d.quarters : []).some(q => /^NPORT/i.test(q?.form || '')) ? 'N-PORT' : '13F'}`;
  }
  else if (type === 'performance' && !ctxWords && d.period_new && /return|contribution|drift/.test(leaf)) bits.push(periodLabel(d.period_new));
  if (span) return word ? `${span.all}의 ${[...bits, word].filter(Boolean).join(' ')}` : [...bits, span.each].filter(Boolean).join(' ');
  return [...bits, word].filter(Boolean).join(' ');
}

/** "E9:path" 또는 "E3+E7:path" → { eids, path } (근거 번호가 없으면 home 근거) */
function splitRef(ref, home) {
  const x = /^((?:E\d+)(?:\+E\d+)*):(.+)$/.exec(String(ref || '').trim());
  return x ? { eids: x[1].split('+'), path: x[2] } : { eids: home ? [home] : [], path: String(ref || '').trim() };
}

/** 대조 위치(path)를 말로. 계산 규칙의 식("A − B", "A ÷ B − 1", "a → b", "a + b")도 풀어 쓴다.
 *  반환: { text, eids(위치에 나온 다른 근거들) } */
function locationWords(item, m) {
  const home = item.evidence_id || null;
  const expr = String(item.path || '');
  const parts = expr.split(/(\s[−÷+→×]\s)/);
  const eids = new Set(home ? [home] : []);
  const words = parts.map(part => {
    const op = /^\s([−÷+→×])\s$/.exec(part);
    if (op) return { op: op[1] };
    const t = part.trim();
    if (/^-?\d+(?:\.\d+)?$/.test(t)) return { text: t };
    const r = splitRef(t, home);
    r.eids.forEach(id => eids.add(id));
    const e = r.eids.length ? m.evidence?.[r.eids[0]] : null;
    const w = placeWords(e, r.path, m);
    return { text: r.eids.length > 1 ? `${r.eids.join('·')}의 ${w}` : r.eids[0] && r.eids[0] !== home ? `${r.eids[0]}의 ${w}` : w };
  });
  // "a → b"(두 시점 사이 기간): 두 날짜를 찾아 '언제부터 언제까지 몇 개월'로
  if (words.length === 3 && words[1].op === '→') {
    const dates = [parts[0], parts[2]].map(t => splitRef(t.trim(), home))
      .map(r => getIn(m.evidence?.[r.eids[0]]?.data, r.path)).filter(v => typeof v === 'string' && /^\d{4}-\d{2}/.test(v)).sort();
    if (dates.length === 2) {
      const months = (Number(dates[1].slice(0, 4)) - Number(dates[0].slice(0, 4))) * 12 + Number(dates[1].slice(5, 7)) - Number(dates[0].slice(5, 7));
      return { text: `${periodLabel(dates[0])}말부터 ${periodLabel(dates[1])}말까지 · ${num(months)}개월`, eids: [...eids] };
    }
    return { text: `${words[0].text}부터 ${words[2].text}까지`, eids: [...eids] };
  }
  return { text: words.map(w => (w.op ? ` ${w.op} ` : w.text)).join('').replace(/\s{2,}/g, ' ').trim(), eids: [...eids] };
}

/** 조건을 만족하는 분기 수를 셀 때의 조건 → 말 */
function conditionWords(cond) {
  const c = String(cond || '').trim();
  let x;
  if (c === 'net_flow_ratio<0') return '순매도(순매매 비율이 0 미만)였던 분기';
  if (c === 'net_flow_ratio>0') return '순매수였던 분기';
  if (c === 'option_rows>0') return '옵션을 보유한 분기';
  if (c === 'option_rows==0') return '옵션이 없던 분기';
  if ((x = /^filing_lag_days(<=|>)(\d+)$/.exec(c))) return x[1] === '>' ? `분기말 후 ${x[2]}일을 넘겨 제출한 분기` : `분기말 후 ${x[2]}일 안에 제출한 분기`;
  if ((x = /^\w+ 기준\((A\d+)\) (이탈|충족)$/.exec(c))) return `가정 ${x[1]}의 기준을 ${x[2] === '이탈' ? '벗어난' : '충족한'} 분기`;
  if ((x = /^(\w+)(>=|<=|>|<)(-?[\d.]+)$/.exec(c))) {
    const lab = METRICS[x[1]]?.short || METRICS[x[1]]?.label || '값';
    const v = Number(x[3]);
    return `${lab}${josa(lab, '이')} ${pct(v, { digits: Math.abs(v * 100 - Math.round(v * 100)) < 1e-9 ? 0 : 1 })} ${{ '>': '초과', '>=': '이상', '<=': '이하', '<': '미만' }[x[2]]}인 분기`;
  }
  return '조건에 맞는 분기';
}

/* ───────────────────────── 맞춘 방식(rule)과 근거 값 ───────────────────────── */

const SCALE = { 조: 1e12, 억: 1e8, 만: 1e4, 십억: 1e9, 백만: 1e6, bn: 1e9, B: 1e9, M: 1e6, K: 1e3 };

function getIn(data, path) {
  let node = data;
  for (const s of parsePath(path)) {
    if (!node || typeof node !== 'object') return undefined;
    node = node[s.key];
    if (s.idx != null) {
      if (!/^\d+$/.test(s.idx) || !Array.isArray(node)) return undefined;
      node = node[Number(s.idx)];
    }
  }
  return node;
}

/** 단순 위치(값 하나)를 가리키는 대조의 근거 값: { raw, text, exact } */
function rawValue(item, m) {
  const path = String(item.path || '');
  if (/[\s→÷−+]|\[\*|\.\.|:\]/.test(path)) return null;
  let raw;
  let x;
  if ((x = /^assumptions\[(A\d+)\]\.(threshold_high|threshold|importance)$/.exec(path))) raw = m.assumptionById?.[x[1]]?.[x[2]];
  else if ((x = /^mandate\.(\w+)$/.exec(path))) raw = m.mandate?.[x[1]];
  else if (item.evidence_id) raw = getIn(m.evidence?.[item.evidence_id]?.data, path);
  if (!isNum(raw)) return null;
  const unit = String(item.unit || '');
  const written = Number(item.value);
  const leaf = parsePath(path).at(-1)?.key || '';
  let text, scaled;
  if (unit === '%' || unit === '%p' || unit === 'pp') {
    const ratio = Math.abs(raw) <= 5;                                // 근거의 비율은 0~1(퍼센트로 적힌 값은 드물다)
    text = ratio ? (unit === '%' ? pct(raw, { digits: 2 }) : pp(raw, 2)) : `${num(raw, 2)}%`;
    scaled = ratio ? written / 100 : written;
  } else if (SCALE[unit]) {
    text = /shares/.test(leaf) ? `${num(raw)}주` : usdExact(raw);
    scaled = written * SCALE[unit];
  } else if (unit === 'bp') {
    text = pct(raw, { digits: 2 }); scaled = written / 10000;
  } else {
    text = num(raw, Number.isInteger(raw) ? 0 : 2);
    scaled = written;
  }
  const unsigned = !/^[+\-−]/.test(String(item.text || '').trim());
  const a = unsigned ? Math.abs(scaled) : scaled, b = unsigned ? Math.abs(raw) : raw;
  const exact = isNum(scaled) && Math.abs(a - b) <= Math.max(1e-9, Math.abs(b) * 1e-9);
  return { raw, text, exact };
}

/** 맞춘 방식의 이름: { key, label, cond } */
function ruleOf(item, raw) {
  const r = String(item.rule || '');
  const x = /^(\w+)(?:\((.*)\))?$/.exec(r);
  const base = x ? x[1] : r;
  if (base === 'direct' && raw && !raw.exact) return { key: 'rounded', label: GROUNDING_RULES.rounded };
  if (base === 'rows_total' && /^history\b/.test(String(item.path || ''))) return { key: base, label: '시점 수', cond: '' };
  return { key: base, label: GROUNDING_RULES[base] || '근거와 대조', cond: x?.[2] ? conditionWords(x[2]) : '' };
}

const RULE_GROUP = { direct: 'exact', rounded: 'rounded', threshold: 'basis', mandate: 'basis', importance: 'basis', constant: 'basis', identifier: 'basis', brief_count: 'basis' };
const GROUP_LABEL = { exact: '값 그대로', rounded: '반올림', basis: '기준값·규정', calc: '근거로 다시 계산' };

/* ───────────────────────── 부품 ───────────────────────── */

const FOCUSABLE = 'a[href], button:not([disabled]), [tabindex]:not([tabindex="-1"])';
function trapFocus(ev, root) {
  if (!root) return;
  const items = [...root.querySelectorAll(FOCUSABLE)].filter(el => el.offsetParent !== null);
  if (!items.length) { ev.preventDefault(); return; }
  const first = items[0], last = items.at(-1), act = document.activeElement;
  if (!root.contains(act)) { ev.preventDefault(); first.focus(); }
  else if (ev.shiftKey && (act === first || act === root)) { ev.preventDefault(); last.focus(); }
  else if (!ev.shiftKey && act === last) { ev.preventDefault(); first.focus(); }
}

const EvChip = ({ id, m, ctx }) => {
  const e = m.evidence?.[id];
  return html`<button type="button" class="ref ref-ev" title=${e ? `${evidenceTypeDef(e.type, m.mode)?.label || '근거 자료'} · ${evidenceTitle(e, m)}` : '근거 자료 열기'}
    onClick=${ev => { ev.stopPropagation(); ctx.openEvidence(id); }}>${id}</button>`;
};

const Snip = ({ s }) => (!s ? null : html`<p class="grd-snip"><span>${s.before}</span><mark>${s.hit}</mark><span>${s.after}</span></p>`);

/** 숫자 하나: 문장 속 자리, 근거와 그 안의 위치, 맞춘 방식 */
function MatchRow({ item, info, m, ctx }) {
  const [trace, setTrace] = useState(false);                          // 근거에서 공시 원문까지 펼쳐 보기
  const raw = useMemo(() => rawValue(item, m), [item, m]);
  const rule = ruleOf(item, raw);
  const loc = useMemo(() => locationWords(item, m), [item, m]);
  const s = snippet(info.text, item);
  const ev = item.evidence_id ? m.evidence?.[item.evidence_id] : null;
  const asmRef = !item.evidence_id && /^assumptions\[(A\d+)\]/.exec(String(item.path || ''));
  const a = asmRef ? m.assumptionById?.[asmRef[1]] : null;
  const others = loc.eids.filter(id => id !== item.evidence_id);
  return html`
    <li class="grd-row">
      <span class="grd-num num">${item.text}</span>
      <div class="grd-main">
        ${s ? html`<${Snip} s=${s} />` : null}
        <div class="grd-src">
          ${item.evidence_id ? html`<${EvChip} id=${item.evidence_id} m=${m} ctx=${ctx} />`
            : a ? html`<${AssumptionTag} a=${a} onOpen=${() => ctx.setTab('assumptions', 'asm-' + a.id)} />` : html`<span class="grd-nosrc">근거 밖 기준</span>`}
          ${ev && html`<span class="grd-src-type">${evidenceTypeDef(ev.type, m.mode)?.label || '근거 자료'}</span>`}
          <span class="grd-where">${loc.text}${rule.cond ? html`<span class="grd-cond"> · ${rule.cond}</span>` : null}</span>
          ${others.length > 0 && html`<span class="grd-also">${others.map(id => html`<${EvChip} key=${id} id=${id} m=${m} ctx=${ctx} />`)}</span>`}
          ${item.evidence_id && hasSources(item.evidence_id, m) && html`<button type="button" class="grd-trace" aria-expanded=${trace} onClick=${() => setTrace(!trace)}
            title="이 근거를 계산한 자료와 공시 원문 보기">원문까지<${Icon} name="chevronDown" size=${12} class=${trace ? 'is-flipped' : ''} /></button>`}
        </div>
      </div>
      <span class=${'grd-rule is-' + (RULE_GROUP[rule.key] || 'calc')} title=${raw ? `근거 값 ${raw.text}` : undefined}>
        ${rule.label}${raw && !raw.exact && html`<small class="num">${raw.text}</small>`}</span>
      ${trace && html`<div class="grd-lin"><${SourceTree} id=${item.evidence_id} m=${m} onOpen=${id => ctx.openEvidence(id)} /></div>`}
    </li>`;
}

/** 근거와 맞지 않은 숫자 하나 */
function MissRow({ item, m, ctx }) {
  const info = fieldInfo(item.field, m);
  const s = snippet(info.text, item);
  const hint = item.hint ? splitRef(String(item.hint), null) : null;
  const hintEv = hint?.eids[0] ? m.evidence?.[hint.eids[0]] : null;
  return html`
    <li class="grd-miss">
      <span class="grd-num num">${item.text}</span>
      <div class="grd-main">
        <div class="grd-miss-where">${info.label}${info.sub ? ` · ${info.sub}` : ''}</div>
        ${s ? html`<${Snip} s=${s} />` : null}
        <p class="grd-miss-why">${GROUNDING_MISS[item.reason] || '근거 자료에서 이 숫자를 찾지 못했습니다.'}</p>
        ${hint?.eids[0] && html`<div class="grd-src"><span class="faint">가까운 값</span><${EvChip} id=${hint.eids[0]} m=${m} ctx=${ctx} />
          <span class="grd-where">${placeWords(hintEv, hint.path, m)}</span></div>`}
      </div>
    </li>`;
}

/** 자리 하나(종합 요약, 가정 판정 …)의 숫자들 */
function FieldGroup({ field, items, m, ctx, onGo }) {
  const info = fieldInfo(field, m);
  const st = info.a ? ASSUMPTION_STATUS[info.a.status] : null;
  return html`
    <section class="grd-group">
      <header class="grd-group-hd">
        <span class="grd-group-title" title=${info.tip || undefined}>
          ${info.kind === 'assumption' && info.a ? html`<span class="grd-group-kind">가정 판정</span><span class="ref ref-asm">${info.a.label}</span>${st && html`<${Chip} def=${st} dot class="grd-tag" />`}`
            : html`<span>${info.label}</span>${info.sid && html`<span class="grd-sid mono" title="신호 번호">${info.sid}</span>`}${info.sub && html`<span class="grd-group-sub">${info.sub}</span>`}`}
        </span>
        <span class="grd-group-n num">${items.length}개</span>
        ${info.anchor && html`<button type="button" class="grd-go" onClick=${() => onGo(info.anchor)} title="이 문장이 있는 자리로 가기">보기<${Icon} name="chevronRight" size=${12} /></button>`}
      </header>
      <ul class="grd-rows">${items.map((it, i) => html`<${MatchRow} key=${i} item=${it} info=${info} m=${m} ctx=${ctx} />`)}</ul>
    </section>`;
}

/* ───────────────────────── 숫자를 바꿔 직접 확인 ───────────────────────── */

const TRY_MAX = 600;        // 서버가 받는 문장 길이(diligent/server.py TRY_TEXT_MAX)
const TRY_VALUE_MAX = 24;   // 고친 값의 길이
const TRY_CHOICES = 5;      // 고를 수 있는 숫자 수
// 예시 값 후보: 적힌 숫자에 더할 수("22.0%" → 27.3%, 31.7%, …). 이 실행의 근거 자료 어디에도 없는 값을 먼저 고른다: 다른 근거에 우연히
// 있는 값(예: Form ADV 의 구간 숫자 25)을 예시로 내면 반려 사유가 '인용하지 않은 근거에만 있는 값'처럼 엉뚱하게 읽힌다.
const TRY_EXAMPLE_STEPS = [5.3, 9.7, 16.9, 23.1, 31.7, 44.9];
const TRY_EXAMPLE_TRIES = 4;            // 서버에 대조해 볼 후보 수

/** 바꿔 볼 숫자 후보: 근거의 값과 바로 맞춘(값 그대로·반올림) 숫자 가운데, 그 문장의 숫자가 모두 근거와 맞았던 것.
 *  [{ item(저장된 대조 내역), info(문장이 있는 자리), field, start, end }]. 같은 숫자는 한 번만, 소수점이 있는 비율을 앞에 둔다. */
export function tryChoices(m) {
  const g = m?.grounding || {};
  const missed = new Set(list(g.misses).map(x => String(x.field || '')));
  const seen = new Set(), out = [];
  for (const it of list(g.matches)) {
    if (it.rule !== 'direct' || !it.evidence_id || !it.text || missed.has(String(it.field || '')) || seen.has(it.text)) continue;
    const info = fieldInfo(it.field, m);
    const [start, end] = Array.isArray(it.span) ? it.span : [];
    if (info.kind === 'other' || !info.text || info.text.length > TRY_MAX - TRY_VALUE_MAX || info.text.slice(start, end) !== it.text) continue;
    seen.add(it.text);
    out.push({ item: it, info, field: String(it.field), start, end });
  }
  const rank = c => (c.item.unit === '%' ? 0 : 2) + (/\./.test(c.item.text) ? 0 : 1) + (c.info.kind === 'assumption' ? 0 : 0.5);
  return out.map((c, i) => ({ c, i })).sort((a, b) => rank(a.c) - rank(b.c) || a.i - b.i).slice(0, TRY_CHOICES).map(x => x.c);
}

/** 근거에 없을 만한 예시 값: 적힌 숫자에 step(기본 3)을 더한다(자릿수·단위는 그대로). "22.0%" → "25.0%", "1,204개" → "1,207개" */
export function exampleValue(text, step = 3) {
  const t = String(text ?? '');
  const x = /\d[\d,]*(?:\.\d+)?/.exec(t);
  if (!x) return null;
  const digits = (x[0].split('.')[1] || '').length;
  const v = Number(x[0].replace(/,/g, ''));
  if (!Number.isFinite(v)) return null;
  const [whole, frac] = (v + step).toFixed(digits).split('.');
  const shown = (x[0].includes(',') ? whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',') : whole) + (frac ? '.' + frac : '');
  return t.slice(0, x.index) + shown + t.slice(x.index + x[0].length);
}

/** 이 실행의 근거 자료에 든 숫자 전부(값, 그리고 글 속의 숫자). 예시 값이 근거 어디에도 없는지 볼 때 쓴다. */
export function evidenceNumbers(m) {
  const out = [];
  const walk = (v, depth) => {
    if (typeof v === 'number') { if (Number.isFinite(v)) out.push(v); return; }
    if (typeof v === 'string') { for (const t of v.match(/\d[\d,]*(?:\.\d+)?/g) || []) { const n = Number(t.replace(/,/g, '')); if (Number.isFinite(n)) out.push(n); } return; }
    if (!v || typeof v !== 'object' || depth > 8) return;
    for (const x of Array.isArray(v) ? v : Object.values(v)) walk(x, depth + 1);
  };
  for (const e of list(m?.evidenceList)) walk(e?.data, 0);
  return out;
}

// 근거의 값은 비율(0.273)·달러 원 단위로 저장되고 문장에는 %·억·조·만 단위로 적힌다: 같은 값으로 볼 배율을 넓게 잡는다
const TRY_SCALES = [1, 100, 0.01, 1e-3, 1e-4, 1e-6, 1e-8, 1e-9, 1e-12];

/** 적힌 값("27.3%")이 근거의 숫자 가운데 있는지: 적힌 자릿수로 반올림해 같으면 있는 것으로 본다(단위 환산 포함, 넉넉하게 본다) */
export function inEvidence(text, numbers) {
  const x = /\d[\d,]*(?:\.\d+)?/.exec(String(text ?? ''));
  if (!x) return false;
  const digits = (x[0].split('.')[1] || '').length;
  const v = Number(x[0].replace(/,/g, '')), tol = 0.5 * 10 ** -digits;
  return list(numbers).some(n => TRY_SCALES.some(k => Math.abs(Math.abs(n) * k - v) < tol));
}

/** 예시로 내놓을 값의 후보(순서대로): 근거 자료 어디에도 없는 값이 앞에 온다. 모두 근거에 있으면 만든 순서 그대로 */
export function exampleCandidates(text, numbers) {
  const all = [...new Set(TRY_EXAMPLE_STEPS.map(step => exampleValue(text, step)).filter(v => v && v !== text && v.length <= TRY_VALUE_MAX))];
  const absent = all.filter(v => !inEvidence(v, numbers));
  return [...absent, ...all.filter(v => !absent.includes(v))];
}

/** 서버가 이 화면에서 대조해 줄 수 없다는 실패(연결 실패, 없는 경로, 서버 오류 …). 이때는 구획을 감춘다. 나머지는 사유를 보여 준다. */
const tryUnavailable = e => typeof e?.status !== 'number' || ![400, 413, 422, 429].includes(e.status);

/** 대조 결과 한 줄에 적는 근거의 값: 근거 번호, 그 안의 위치, 값 */
function TrySource({ item, m, ctx, label }) {
  const raw = rawValue(item, m);
  const loc = locationWords(item, m);
  const asmRef = !item.evidence_id && /^assumptions\[(A\d+)\]/.exec(String(item.path || ''));
  const a = asmRef ? m.assumptionById?.[asmRef[1]] : null;
  return html`<div><dt>${label}</dt><dd>
    ${item.evidence_id ? html`<${EvChip} id=${item.evidence_id} m=${m} ctx=${ctx} />` : a ? html`<span class="ref ref-asm">${a.label}</span>` : null}
    <span class="grd-where">${loc.text}</span>${raw && html`<b class="num">${raw.text}</b>`}</dd></div>`;
}

function TryPanel({ m, ctx }) {
  const choices = useMemo(() => tryChoices(m), [m.grounding, m.brief]);
  const numbers = useMemo(() => evidenceNumbers(m), [m.evidenceList]);
  const [pick, setPick] = useState(0);
  const [value, setValue] = useState('');
  const [state, setState] = useState({ phase: 'idle' });      // idle | busy | done | hint | error | gone
  const [example, setExample] = useState(null);                // { value, res }: 서버가 반려한 것을 확인한 예시 값
  const turn = useRef(0);
  const c = choices[Math.min(pick, Math.max(0, choices.length - 1))] || null;
  const usable = !READONLY && !ctx.runs?.offline && !m.running && Boolean(c);

  const withValue = (cur, v) => cur.info.text.slice(0, cur.start) + v + cur.info.text.slice(cur.end);
  const check = (cur, v) => {
    const typed = String(v ?? '').trim();
    const text = withValue(cur, typed);
    if (!/\d/.test(typed)) { setState({ phase: 'hint', message: '숫자를 넣어 주십시오.' }); return; }
    if (text.length > TRY_MAX) { setState({ phase: 'hint', message: '값이 너무 깁니다. 숫자와 단위만 적어 주십시오.' }); return; }
    const mine = ++turn.current;
    setState(prev => ({ phase: 'busy', last: prev.phase === 'done' ? prev : prev.last }));
    tryGrounding(m.id, cur.field, text).then(res => {
      if (mine === turn.current) setState({ phase: 'done', value: typed, res });
    }).catch(e => {
      if (mine !== turn.current) return;
      setState(tryUnavailable(e) ? { phase: 'gone' } : { phase: 'error', message: e.message });
    });
  };
  // 서랍을 열거나 다른 숫자를 고르면 요약 보고서에 적힌 값 그대로 한 번 대조한다(서버가 닿는지도 이때 안다).
  // 예시로 내놓을 값도 이때 대조해 둔다: 서버가 '근거 자료에서 찾지 못했다'고 반려한 첫 후보를 내놓고, 누르면 그 결과를 바로 보여 준다.
  // 그런 후보가 없으면 다른 사유로 반려된 첫 후보를 쓴다
  useEffect(() => {
    if (!usable) return undefined;
    let current = true;
    setValue(c.item.text);
    setState({ phase: 'idle' });
    setExample(null);
    check(c, c.item.text);
    (async () => {
      let other = null;
      for (const v of exampleCandidates(c.item.text, numbers).slice(0, TRY_EXAMPLE_TRIES)) {
        const res = await tryGrounding(m.id, c.field, withValue(c, v)).catch(() => null);
        if (!current || !res) return;
        if (res.pass) continue;
        const why = (list(res.unmatched).find(u => u.span?.[0] === c.start) || list(res.unmatched)[0])?.reason;
        if (!why || why === 'absent') { setExample({ value: v, res }); return; }
        other = other || { value: v, res };
      }
      if (current && other) setExample(other);
    })();
    return () => { current = false; turn.current += 1; };
  }, [m.id, usable, c?.field, c?.start]);

  if (!usable || state.phase === 'gone') return null;
  const typed = value.trim();
  const edited = typed !== c.item.text;
  const done = state.phase === 'done' ? state : state.phase === 'busy' ? state.last : null;
  const res = done?.res;
  const miss = res && !res.pass ? (list(res.unmatched).find(u => u.span?.[0] === c.start) || res.unmatched[0]) : null;
  const hit = res?.pass ? list(res.matches).find(x => x.span?.[0] === c.start) : null;
  const hitRule = hit ? ruleOf({ ...hit, field: c.field }, rawValue(hit, m)) : null;
  const hint = miss?.hint ? splitRef(String(miss.hint), null) : null;                    // 같은 숫자나 가까운 값이 있는 곳
  const hintEv = hint?.eids[0] ? m.evidence?.[hint.eids[0]] : null;
  const hintWords = hintEv ? placeWords(hintEv, hint.path, m) : '';
  const hintWhere = /[가-힣]/.test(hintWords) && !/[A-Za-z_]{3,}/.test(hintWords) ? hintWords : '';   // 말로 풀지 못한 위치는 적지 않는다
  const hintLabel = !hintEv ? null : miss.reason === 'uncited' ? '이 숫자가 있는 근거' : hintWhere ? '가까운 값' : null;
  const run = v => { setValue(v); check(c, v); };
  const showExample = () => { turn.current += 1; setValue(example.value); setState({ phase: 'done', value: example.value, res: example.res }); };
  const st = c.info.a ? ASSUMPTION_STATUS[c.info.a.status] : null;

  return html`
    <section class="grd-try" id="grd-try" aria-labelledby="grd-try-title">
      <header class="grd-try-hd">
        <h3 class="grd-try-title" id="grd-try-title"><${Icon} name="pencil" size=${15} />숫자를 바꿔 직접 확인</h3>
        <p class="grd-try-lead">요약 보고서 문장의 숫자 하나를 고쳐, 점검 때와 같은 대조에 넣어 볼 수 있습니다. 저장된 요약 보고서는 바뀌지 않습니다.</p>
      </header>
      ${choices.length > 1 && html`<div class="grd-try-picks">
        <span class="grd-try-k" id="grd-try-picks">바꿔 볼 숫자</span>
        <div class="seg seg-sm grd-try-seg" role="group" aria-labelledby="grd-try-picks">${choices.map((x, i) => html`
          <button type="button" key=${x.field + x.start} class=${cx('seg-btn num', x === c && 'is-on')} aria-pressed=${x === c}
            title=${`${x.info.label}${x.info.a ? ` · ${x.info.a.label}` : x.info.sub ? ` · ${x.info.sub}` : ''}`} onClick=${() => setPick(i)}>${x.item.text}</button>`)}</div>
      </div>`}
      <div class="grd-try-sentence">
        <div class="grd-try-where">${c.info.kind === 'assumption' && c.info.a
          ? html`<span>가정 판정</span><span class="ref ref-asm">${c.info.a.label}</span>${st && html`<${Chip} def=${st} dot class="grd-tag" />`}`
          : html`<span>${c.info.label}</span>${c.info.sub && html`<span class="grd-group-sub">${c.info.sub}</span>`}`}</div>
        <p class="grd-try-text">${plain(c.info.text.slice(0, c.start).replace(/\*\*/g, ''))}<mark class=${cx(edited && 'is-edited')}>${typed || c.item.text}</mark>${plain(c.info.text.slice(c.end).replace(/\*\*/g, ''))}</p>
      </div>
      <form class="grd-try-form" onSubmit=${ev => { ev.preventDefault(); check(c, value); }}>
        <label class="grd-try-k" for="grd-try-in">고친 값</label>
        <input id="grd-try-in" class="input grd-try-in num" type="text" value=${value} maxlength=${TRY_VALUE_MAX} autocomplete="off" autocapitalize="off" spellcheck=${false}
          aria-describedby="grd-try-out" onInput=${ev => setValue(ev.currentTarget.value)} />
        <button type="submit" class="btn btn-primary btn-sm" disabled=${state.phase === 'busy'}>대조하기</button>
        <span class="grd-try-quick">
          ${example && example.value !== typed && html`<button type="button" class="grd-try-link" onClick=${showExample}
            title="인용한 근거에 없는 값으로 바꿔 대조합니다">예시: <span class="num">${c.item.text} → ${example.value}</span></button>`}
          ${edited && html`<button type="button" class="grd-try-link" onClick=${() => run(c.item.text)}>원래 값으로</button>`}
        </span>
      </form>
      <div class=${cx('grd-try-out', state.phase === 'busy' && 'is-busy', res ? (res.pass ? 'tone-good' : 'tone-bad') : state.phase === 'error' ? 'tone-warn' : 'tone-neutral')}
        id="grd-try-out" role="status" aria-live="polite">
        ${state.phase === 'hint' || state.phase === 'error' ? html`<p class="grd-try-msg"><${Icon} name="info" size=${14} />${state.message}</p>`
        : !res ? html`<p class="grd-try-msg">요약 보고서에 적힌 값을 대조하는 중입니다.</p>`
        : res.pass ? html`
          <div class="grd-try-verdict">
            <span class="grd-try-badge"><${Icon} name="check" size=${13} />통과</span>
            <span class="grd-try-said"><b class="num">${done.value}</b>${res.unchanged ? '요약 보고서에 적힌 값입니다. 근거와 맞습니다.'
              : hitRule?.key === 'rounded' ? '근거의 값을 적힌 자릿수로 반올림한 값과 같습니다.' : '근거와 맞습니다.'}</span>
          </div>
          ${hit && html`<dl class="grd-try-facts"><${TrySource} item=${{ ...hit, field: c.field }} m=${m} ctx=${ctx} label="맞춘 근거" /></dl>`}`
        : html`
          <div class="grd-try-verdict">
            <span class="grd-try-badge"><${Icon} name="x" size=${13} />반려</span>
            <span class="grd-try-said"><b class="num">${miss?.text || done.value}</b>${GROUNDING_MISS[miss?.reason] || GROUNDING_MISS.absent}</span>
          </div>
          <dl class="grd-try-facts">
            ${list(res.cited).length > 0 && html`<div><dt>문장이 인용한 근거</dt><dd>${res.cited.map(id => html`<${EvChip} key=${id} id=${id} m=${m} ctx=${ctx} />`)}</dd></div>`}
            <${TrySource} item=${c.item} m=${m} ctx=${ctx} label="근거의 값" />
            ${hintLabel && html`<div><dt>${hintLabel}</dt>
              <dd><${EvChip} id=${hint.eids[0]} m=${m} ctx=${ctx} />${hintWhere ? html`<span class="grd-where">${hintWhere}</span>`
                : html`<span class="grd-src-plain">${evidenceTypeDef(hintEv.type, m.mode)?.label || '근거 자료'} · 이 문장이 인용하지 않은 근거</span>`}</dd></div>`}
          </dl>
          <p class="grd-try-note">점검 중에 요약 보고서에 이런 숫자가 있으면 제출이 반려되고, 고친 요약 보고서가 다시 제출됩니다.</p>`}
      </div>
    </section>`;
}

/** 이 화면에서 '숫자를 바꿔 직접 확인'을 쓸 수 있는지(소개 화면의 링크가 묻는다). 서버가 닿는지는 열어 봐야 안다. */
export const canTryNumbers = (m, runs) => !READONLY && !runs?.offline && Boolean(m) && !m.running && tryChoices(m).length > 0;

/* ───────────────────────── 서랍 ───────────────────────── */

export function GroundingPanel({ m, ctx, onClose, focus }) {
  const panel = useRef(null);
  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {
    const onKey = ev => {
      if (document.querySelector('.evd')) return;                         // 근거 서랍이 위에 열려 있으면 그쪽이 먼저 받는다
      if (ev.key === 'Escape') { ev.preventDefault(); close.current(); }
      else if (ev.key === 'Tab') trapFocus(ev, panel.current);
    };
    document.addEventListener('keydown', onKey);
    if (panel.current) panel.current.focus({ preventScroll: true });
    return () => document.removeEventListener('keydown', onKey);
  }, []);
  // 주소로 '숫자를 바꿔 직접 확인'을 가리켜 열었으면 그 구획을 서랍 위쪽으로 올려 잠깐 짚어 준다
  useEffect(() => {
    if (focus !== 'try') return undefined;
    const t = setTimeout(() => {
      const el = panel.current?.querySelector('#grd-try');
      if (!el) return;
      el.scrollIntoView({ block: 'start', behavior: 'auto' });
      el.classList.add('is-flash');
      setTimeout(() => el.classList.remove('is-flash'), 1900);
    }, 220);
    return () => clearTimeout(t);
  }, [focus]);

  const g = m.grounding || {};
  const matches = list(g.matches);
  const misses = list(g.misses);
  const detailed = Array.isArray(g.matches);
  const groups = useMemo(() => {
    const map = new Map();
    for (const it of matches) {
      const k = String(it.field || '');
      if (!map.has(k)) map.set(k, []);
      map.get(k).push(it);
    }
    return [...map];
  }, [g]);
  const mix = useMemo(() => {
    const c = { exact: 0, rounded: 0, basis: 0, calc: 0 };
    for (const it of matches) c[RULE_GROUP[ruleOf(it, rawValue(it, m)).key] || 'calc'] += 1;
    return c;
  }, [g, m]);
  const go = ([tab, anchor]) => { close.current(); ctx.setTab(tab, anchor); };
  const scoped = g.scope === 'cited-evidence';
  const checked = isNum(g.checked) ? g.checked : matches.length + misses.length;
  const bad = isNum(g.unmatched) ? g.unmatched : misses.length;

  return html`
    <div class="drawer-backdrop grd-backdrop" onClick=${() => close.current()}>
      <aside class="drawer grd" ref=${panel} role="dialog" aria-modal="true" aria-labelledby="grd-title" tabindex="-1" onClick=${ev => ev.stopPropagation()}>
        <header class="drawer-head grd-head">
          <div class="grd-head-id"><span class="grd-head-icon"><${Icon} name="scanCheck" size=${15} /></span><span class="grd-head-type">코드 검사</span></div>
          <button type="button" class="btn btn-ghost btn-sm grd-close" onClick=${() => close.current()} aria-label="숫자 대조 내역 닫기" title="닫기 (Esc)"><${Icon} name="x" /></button>
        </header>
        <div class="drawer-body grd-body">
          <div class="grd-intro">
            <h2 class="grd-title" id="grd-title">요약 보고서 숫자 대조</h2>
            <p class="grd-lead">요약 보고서 문장에 나온 숫자 ${num(checked)}개를 ${scoped ? '그 문장이 인용한 근거 자료 안에서' : '근거 자료의 값과'} 하나씩 코드로 대조했습니다.</p>
            <div class=${cx('grd-score', bad ? 'tone-bad' : 'tone-good')}>
              <span class="grd-score-icon"><${Icon} name=${bad ? 'alert' : 'shieldCheck'} size=${18} /></span>
              <span class="grd-score-main">${bad
                ? html`<b class="num">${num(checked)}개 중 ${num(checked - bad)}개</b><span>출처 확인 · 근거와 맞지 않은 숫자 ${num(bad)}개</span>`
                : html`<b class="num">${num(checked)}개 모두</b><span>숫자 출처 확인(근거와 일치)</span>`}</span>
              ${detailed && matches.length > 0 && html`<span class="grd-mix">${Object.entries(mix).filter(([, v]) => v > 0).map(([k, v]) => html`
                <span class=${'grd-mix-item is-' + k} key=${k}><i></i>${GROUP_LABEL[k]} <b class="num">${v}</b></span>`)}</span>`}
            </div>
            ${scoped && html`<p class="grd-how">숫자마다 같은 문장이 인용한 근거 안에서, 문장이 말하는 지표·종목의 값과 맞춥니다. 적힌 자릿수만큼의 반올림만 허용하고, 차이·비율·분기 수 같은 계산값은 근거로 다시 계산해 봅니다.</p>`}
          </div>
          ${detailed && scoped && html`<${TryPanel} m=${m} ctx=${ctx} />`}
          ${misses.length > 0 && html`<section class="grd-misses" aria-label="근거와 맞지 않은 숫자">
            <h3 class="grd-misses-title"><${Icon} name="alert" size=${15} />근거와 맞지 않은 숫자 ${num(misses.length)}개</h3>
            <ul class="grd-miss-list">${misses.map((it, i) => html`<${MissRow} key=${i} item=${it} m=${m} ctx=${ctx} />`)}</ul>
          </section>`}
          ${detailed
            ? (groups.length ? groups.map(([field, items]) => html`<${FieldGroup} key=${field} field=${field} items=${items} m=${m} ctx=${ctx} onGo=${go} />`)
              : html`<p class="grd-empty">요약 보고서 문장에 대조할 숫자가 없었습니다.</p>`)
            : html`<div class="grd-old"><${Icon} name="info" size=${16} /><div>
                <p><b>이 실행은 숫자별 대조 내역을 남기지 않았습니다.</b></p>
                <p>예전 방식(근거 자료 전체에서 같은 값을 찾는 방식)으로 대조해 합계만 기록했습니다. 숫자마다 어느 근거의 어떤 값과 맞췄는지는 새로 실행한 점검부터 볼 수 있습니다.</p>
              </div></div>`}
        </div>
      </aside>
    </div>`;
}

/* ───────────────────────── 권고 카드의 타일 ───────────────────────── */

/** '요약 보고서 숫자, 근거와 일치' 타일. 누르면 숫자별 대조 내역 서랍이 열린다(실행 중이거나 대조 기록이 없으면 누를 수 없다). */
export function GroundingStat({ m, ctx }) {
  const btn = useRef(null);
  const g = m.grounding;
  const open = Boolean(ctx.numbers);                                    // 서랍 상태는 app.js 가 든다(주소의 ?numbers= 로도 연다)
  const shut = () => { ctx.closeNumbers(); if (btn.current) btn.current.focus({ preventScroll: true }); };
  return html`
    <div class="stat verdict-kpi gr-kpi">
      <button type="button" class="gr-kpi-btn" ref=${btn} disabled=${!g} aria-haspopup="dialog" onClick=${() => ctx.openNumbers()}
        title=${g ? '숫자마다 어느 근거의 어떤 값과 맞췄는지 보기' : undefined}>
        <span class="stat-value">${g ? (g.checked > 0 ? `${Math.floor((g.matched / g.checked) * 100)}%` : DASH) : DASH}</span>
        <span class="stat-label">${g && g.checked > 0
          ? (g.matched === g.checked ? `숫자 출처 확인 · ${num(g.checked)}개 모두` : `숫자 출처 확인 · ${num(g.checked)}개 중 ${num(g.matched)}개`)
          : '숫자 출처 확인'}</span>
        ${g && html`<span class="stat-sub">${g.pass
          ? html`<span class="gr-kpi-pass"><${Icon} name="shieldCheck" size=${13} />코드 대조 통과</span>`
          : html`<span class="gr-kpi-fail"><${Icon} name="alert" size=${13} />불일치 ${num(g.unmatched)}개</span>`}<span class="gr-kpi-more">내역 보기<${Icon} name="chevronRight" size=${12} /></span></span>`}
      </button>
    </div>
    ${open && g && html`<${GroundingPanel} m=${m} ctx=${ctx} focus=${ctx.numbers.focus} onClose=${shut} />`}`;
}

/** 숫자 하나의 대조 내역을 말로(다른 화면·점검 도구가 쓸 수 있게 내보낸다): { where, rule, raw } */
export function describeMatch(item, m) {
  const raw = rawValue(item, m);
  const rule = ruleOf(item, raw);
  return { where: locationWords(item, m).text, rule: rule.label + (rule.cond ? ` · ${rule.cond}` : ''), raw: raw?.text || null, field: fieldInfo(item.field, m).label };
}
