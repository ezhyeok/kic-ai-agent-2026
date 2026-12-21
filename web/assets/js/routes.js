// 주소(해시) 규칙. #/ 소개, #/how 작동 방식, #/new 새 점검(#/new/fund 는 펀드·ETF 모드로 열기), #/portfolio 운용사 현황, #/runs/<실행번호>[/탭]
// 실행 화면 주소 뒤에는 그 화면에서 바로 열 자리를 붙일 수 있다(소개 화면의 '처음이라면' 링크가 쓴다):
//   ?ev=<근거 번호>   그 근거의 서랍(근거 계보와 원자료)을 연다
//   ?at=<자리>        그 탭 안의 자리(조사 과정의 단계·계획, 요약 보고서의 신호 …)로 가서 잠깐 짚어 준다
//   ?numbers=1        숫자 대조 내역을 연다(numbers=try 는 그 안의 '숫자를 바꿔 직접 확인'으로 간다)
// 운용사 현황 주소 뒤에는 점검 이력을 펼쳐 둘 운용사를 붙일 수 있다(소개 화면의 '처음이라면' 다섯째 걸음이 쓴다):
//   #/portfolio?history=<실행 번호>   그 실행이 속한 운용사 줄의 점검 이력을 펼친다
// 붙지 않은 주소는 예전과 똑같이 읽고, 모르는 이름이나 규칙에 맞지 않는 값은 버린다.
export const TABS = ['brief', 'assumptions', 'activity', 'evidence', 'questions'];

const TARGETS = { ev: /^[A-Za-z0-9_.:-]{1,64}$/, at: /^[\w-]{1,80}$/, numbers: /^(?:1|try)$/ };
const RUN_ID = /^[\w-]{1,64}$/;

/** 주소 뒤의 질의 → 열 자리 { ev?, at?, numbers? } (없는 것은 넣지 않는다) */
function targetOf(query) {
  const out = {};
  if (!query) return out;
  let params;
  try { params = new URLSearchParams(query); } catch { return out; }
  for (const [name, rule] of Object.entries(TARGETS)) {
    const v = params.get(name);
    if (v && rule.test(v)) out[name] = v;
  }
  return out;
}

export function parseHash(hash = location.hash) {
  const full = hash.replace(/^#/, '');
  const cut = full.indexOf('?');
  const h = cut < 0 ? full : full.slice(0, cut);
  let m;
  if ((m = /^run=([\w-]+)$/.exec(h))) return { name: 'run', id: m[1], tab: 'brief' };            // 예전 주소
  if ((m = /^\/runs\/([\w-]+)(?:\/(\w+))?$/.exec(h))) {
    return { name: 'run', id: m[1], tab: TABS.includes(m[2]) ? m[2] : 'brief', ...targetOf(cut < 0 ? '' : full.slice(cut + 1)) };
  }
  if (h === '/how') return { name: 'how' };
  if (h === '/new' || h === '/new/fund') return { name: 'new', mode: h === '/new/fund' ? 'fund' : null };
  if (h === '/portfolio') {
    let history = null;
    try { history = cut < 0 ? null : new URLSearchParams(full.slice(cut + 1)).get('history'); } catch { history = null; }
    return history && RUN_ID.test(history) ? { name: 'portfolio', history } : { name: 'portfolio' };
  }
  return { name: 'home' };
}

/** 작동 방식 화면 주소 */
export const HOW_PATH = '#/how';

/** 운용사 현황 주소. runId 를 주면 그 실행이 속한 운용사의 점검 이력을 펼쳐 연다 */
export const portfolioPath = runId => (runId && RUN_ID.test(String(runId)) ? `#/portfolio?history=${runId}` : '#/portfolio');

/** 실행 화면 주소. target: 그 화면에서 열 자리 { ev, at, numbers } (규칙에 맞는 것만 붙인다) */
export function runPath(id, tab, target) {
  const base = `#/runs/${id}${tab && tab !== 'brief' ? '/' + tab : ''}`;
  const query = Object.keys(TARGETS).filter(name => target?.[name] && TARGETS[name].test(String(target[name])))
    .map(name => `${name}=${encodeURIComponent(target[name])}`).join('&');
  return query ? `${base}?${query}` : base;
}

/** 주소가 가리키는 열 자리를 한 줄로(같은 자리인지 견줄 때). 없으면 '' */
export const targetKey = route => (route?.name === 'run' && (route.ev || route.at || route.numbers)
  ? `${route.id}/${route.tab}?${route.ev || ''}&${route.at || ''}&${route.numbers || ''}` : '');
