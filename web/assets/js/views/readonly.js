// 읽기 전용 데모(mode.js 의 READONLY)에서만 쓰는 화면: 본문 위의 안내 띠와, 꺼 둔 기능의 주소로 들어왔을 때의 안내.
import { html, useEffect, useRef } from '../lib.js';
import { Icon } from '../ui.js';
import { runPath } from '../routes.js';
import { pickShowcase } from './home.js';

/** 본문 위 안내 띠. 넓은 화면에서는 위에 붙어 따라오고(shell.css), 그 높이를 --ro-h 로 알려 실행 화면의 탭 띠가 그 아래에 붙게 한다. */
export function ReadonlyBanner() {
  const ref = useRef(null);
  useEffect(() => {
    const el = ref.current;
    if (!el) return undefined;
    const root = document.documentElement;
    const set = () => root.style.setProperty('--ro-h', getComputedStyle(el).position === 'sticky' ? `${el.offsetHeight}px` : '0px');
    set();
    const ro = typeof ResizeObserver === 'function' ? new ResizeObserver(set) : null;
    ro?.observe(el);
    window.addEventListener('resize', set);           // 좁은 화면에서는 띠가 붙지 않는다(높이가 그대로여도 다시 잰다)
    return () => { ro?.disconnect(); window.removeEventListener('resize', set); };
  }, []);
  return html`
    <aside class="ro-banner" ref=${ref} aria-label="읽기 전용 데모 안내">
      <span class="ro-banner-tag"><${Icon} name="eye" size=${13} />읽기 전용 데모</span>
      <span class="ro-banner-text">
        <span>저장된 실제 실행 기록만 보여 줍니다</span><span class="ro-banner-sep" aria-hidden="true">·</span><span>선정 논리는 시연용 가상이며 투자 의견이 아닙니다</span>
      </span>
    </aside>`;
}

const BLOCKED = {
  new: { icon: 'plus', title: '새 점검은 이 데모에서 시작할 수 없습니다' },
  portfolio: { icon: 'building', title: '운용사 현황은 이 데모에서 볼 수 없습니다' },
};

/** 꺼 둔 기능(#/new, #/portfolio)의 주소로 들어왔을 때. 저장된 시연 결과로 안내한다. */
export function ReadonlyNotice({ what, ctx }) {
  const b = BLOCKED[what] || BLOCKED.new;
  const demo = pickShowcase(ctx.runs);
  return html`
    <div class="page ro-page">
      <section class="card ro-card">
        <span class="ro-card-icon" aria-hidden="true"><${Icon} name=${b.icon} size=${20} /></span>
        <h1 class="ro-card-t">${b.title}</h1>
        <p class="ro-card-s">이 사이트는 저장된 실제 점검 기록만 보여 주는 읽기 전용 데모입니다. 공시를 새로 조회하거나 기록을 저장하는 기능(새 점검, 운용사·펀드 찾기, 운용사 현황, 일괄 다시 점검, 담당자 검토 저장)은 꺼 두었습니다.</p>
        <p class="ro-card-s">점검 기록 목록에서 운용사와 펀드별 점검 결과를 모두 열어 볼 수 있습니다.</p>
        <div class="ro-card-cta">
          ${demo && html`<a class="btn btn-primary" href=${runPath(demo.run_id)}>시연 결과 보기<${Icon} name="arrowRight" /></a>`}
          <a class="btn" href="#/">처음으로</a>
        </div>
      </section>
    </div>`;
}
