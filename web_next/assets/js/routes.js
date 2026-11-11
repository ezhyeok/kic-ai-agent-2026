// 주소(해시) 규칙. #/ 소개, #/new 새 점검(#/new/fund 는 펀드·ETF 모드로 열기), #/portfolio 운용사 현황, #/runs/<실행번호>[/탭]
export const TABS = ['brief', 'assumptions', 'activity', 'evidence', 'questions'];

export function parseHash(hash = location.hash) {
  const h = hash.replace(/^#/, '');
  let m;
  if ((m = /^run=([\w-]+)$/.exec(h))) return { name: 'run', id: m[1], tab: 'brief' };            // 예전 주소
  if ((m = /^\/runs\/([\w-]+)(?:\/(\w+))?$/.exec(h))) return { name: 'run', id: m[1], tab: TABS.includes(m[2]) ? m[2] : 'brief' };
  if (h === '/new' || h === '/new/fund') return { name: 'new', mode: h === '/new/fund' ? 'fund' : null };
  if (h === '/portfolio') return { name: 'portfolio' };
  return { name: 'home' };
}
export const runPath = (id, tab) => `#/runs/${id}${tab && tab !== 'brief' ? '/' + tab : ''}`;
