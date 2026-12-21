// 내려받기: 점검 메모(Word)와 표(Excel). 서버가 저장된 실행으로 파일을 만든다(GET /api/runs/{id}/export.docx|xlsx).
// 실행 머리의 '내려받기' 메뉴와 추가 질의 탭 바닥의 바로가기가 함께 쓴다. 실행 중에는 받을 수 없다(서버도 409).
import { html, cx, useState, useEffect, useRef } from '../lib.js';
import { Icon } from '../ui.js';
import { fetchExport } from '../api.js';
import { compositionSection } from './composition.js';
import { performanceEvidence } from './performance.js';

/** 표 모양 아이콘(icons.js 에 아직 없어 여기 둔다) */
const GridIcon = () => html`<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 5h16v14H4zM4 10h16M4 15h16M10 5v14" /></svg>`;

export const EXPORTS = [
  { key: 'docx', label: '점검 메모 (Word)', desc: '권고·가정·신호·추가 질의를 정리한 회람용 문서', icon: () => html`<${Icon} name="doc" />`,
    done: '점검 메모를 내려받았습니다' },
  { key: 'xlsx', label: '표 (Excel)', desc: '가정·신호·추가 질의·근거를 시트별로 담은 표', icon: GridIcon,
    done: '점검 표를 내려받았습니다' },
];

/** 이 실행의 파일에 담기는 것. 펀드 모드는 성과와 요인, 구성 변화와 기여 종목(요약 보고서의 같은 구획)도 두 파일에 들어간다. */
export function exportDesc(x, m) {
  if (m?.mode !== 'fund') return x.desc;
  const extra = [performanceEvidence(m)?.data && '성과', compositionSection(m) && '구성 변화'].filter(Boolean);
  if (!extra.length) return x.desc;
  return x.key === 'docx' ? `권고·${extra.join('·')}·가정·신호·추가 질의를 정리한 회람용 문서`
    : `${extra.join('·')}·가정·신호·추가 질의·근거를 시트별로 담은 표`;
}

const FAIL = { 401: '접근 코드가 필요합니다.', 404: '점검 기록을 찾지 못했습니다.', 409: '점검이 진행 중입니다. 끝난 뒤 내려받을 수 있습니다.' };

/** Content-Disposition 의 filename*(RFC 5987)에서 한국어 파일 이름을 꺼낸다 */
function fileName(header) {
  const star = /filename\*\s*=\s*UTF-8''([^;]+)/i.exec(header || '');
  if (star) { try { return decodeURIComponent(star[1].trim()); } catch { /* 아래 이름으로 */ } }
  const plainName = /filename\s*=\s*"?([^";]+)"?/i.exec(header || '');
  return plainName ? plainName[1] : '';
}

/** 파일을 받아 저장한다. 성공하면 true. 실패하면 사용자용 문구로 알린다(notify(text, tone)). */
export async function downloadExport(runId, kind, notify) {
  const x = EXPORTS.find(e => e.key === kind);
  try {
    const res = await fetchExport(runId, kind);          // 접근 코드 머리글은 api.js 가 붙인다
    if (!res.ok) throw new Error(FAIL[res.status] || '파일을 만들지 못했습니다. 잠시 뒤 다시 시도해 주십시오.');
    const url = URL.createObjectURL(await res.blob());
    const a = document.createElement('a');
    a.href = url;
    a.download = fileName(res.headers.get('content-disposition')) || `점검_${runId}.${kind}`;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1500);
    notify?.(x.done, 'good');
    return true;
  } catch (e) {
    notify?.(e instanceof TypeError ? '서버에 연결하지 못했습니다. 잠시 뒤 다시 시도해 주십시오.' : e.message, 'bad');
    return false;
  }
}

/** 실행 머리의 '내려받기' 메뉴. 실행 중(다시 보기 포함)에는 누를 수 없다. */
export function DownloadMenu({ m, ctx }) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(null);
  const root = useRef(null);
  const disabled = Boolean(m.running) || !m.id;
  useEffect(() => { if (disabled) setOpen(false); }, [disabled]);
  useEffect(() => {
    if (!open) return undefined;
    const items = () => [...(root.current?.querySelectorAll('.dl-item') || [])];
    items()[0]?.focus();
    const onDown = e => { if (!root.current?.contains(e.target)) setOpen(false); };
    const onKey = e => {
      if (e.key === 'Escape') { setOpen(false); root.current?.querySelector('.dl-trigger')?.focus(); }
      else if (e.key === 'Tab') setOpen(false);
      else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        const list = items(), i = list.indexOf(document.activeElement);
        list[(i + (e.key === 'ArrowDown' ? 1 : list.length - 1) + list.length) % list.length]?.focus();
      }
    };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => { document.removeEventListener('mousedown', onDown); document.removeEventListener('keydown', onKey); };
  }, [open]);
  const pick = async x => {
    setOpen(false);
    setBusy(x.key);
    await downloadExport(m.id, x.key, ctx.notify);
    setBusy(null);
  };
  return html`
    <div class="dl" ref=${root} title=${disabled ? '점검이 끝나면 내려받을 수 있습니다' : undefined}>
      <button type="button" class="btn btn-sm dl-trigger" aria-haspopup="menu" aria-expanded=${open ? 'true' : 'false'}
        aria-busy=${busy ? 'true' : undefined} disabled=${disabled || Boolean(busy)} onClick=${() => setOpen(o => !o)}>
        <${Icon} name="download" /><span class="dl-label">${busy ? '파일을 만드는 중' : '내려받기'}</span><${Icon} name="chevronDown" class=${cx('dl-caret', open && 'is-open')} />
      </button>
      ${open && html`<div class="dl-menu" role="menu" aria-label="내려받기">
        ${EXPORTS.map(x => html`<button type="button" role="menuitem" class="dl-item" key=${x.key} onClick=${() => pick(x)}>
          <span class="dl-item-icon"><${x.icon} /></span>
          <span class="dl-item-text"><b>${x.label}</b><span>${exportDesc(x, m)}</span></span>
        </button>`)}
        <p class="dl-note">${m?.mode === 'account' ? '올린 계좌 보유내역 파일로 만든 점검 보조 자료입니다. 파일에도 위탁 계좌 자료(올린 파일)라고 적힙니다.' : '공개 공시로 만든 점검 보조 자료입니다.'}</p>
      </div>`}
    </div>`;
}
