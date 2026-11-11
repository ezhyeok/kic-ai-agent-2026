// 화면이 도는 방식. 읽기 전용 데모는 scripts/make_readonly_site.py 가 만든 정적 사본으로, 그 index.html 만
// window.DILIGENT_READONLY = true 를 켠다. 이때 화면은 저장된 실행 기록(demo_runs/)만 보여 주고, 서버에 쓰거나
// 공시를 새로 조회해야 하는 기능(새 점검, 운용사·펀드 찾기, 운용사 현황, 일괄 다시 점검, 담당자 검토 저장)은 숨긴다.
// 평소 화면(서버가 내주는 index.html)에서는 READONLY 가 false 이고 아무것도 바뀌지 않는다.
export const READONLY = typeof window !== 'undefined' && window.DILIGENT_READONLY === true;

/** 다른 실행 기록(지난 점검, 가정을 확정한 점검)으로 건너가는 링크를 달 수 있는지.
 *  known: 서버가 알려 준 값(지난 점검의 available). 있으면 그대로 따른다(보관 폴더로 옮긴 실행은 false).
 *  없으면 실행 목록(GET /api/runs, 읽기 전용 데모는 사본에 든 실행)에 있는지 본다.
 *  반환: true(열 수 있음) | false(보관됐거나 없음) | null(아직 모름: 목록을 받는 중) */
export function runAvailable(id, runs, known) {
  if (!id) return false;
  if (typeof known === 'boolean') return known;
  if (!Array.isArray(runs)) return null;
  return runs.some(r => r?.run_id === id);
}

/** 이 실행 기록을 열 수 있는지(링크를 달지). 목록을 아직 받지 못했으면 열 수 있다고 본다. */
export const canOpenRun = (id, runs) => runAvailable(id, runs) !== false;

/** 열 수 없는 지난 점검을 링크 대신 적는 말과 그 설명 */
export const ARCHIVED_RUN = '지난 점검 기록(보관됨)';
export const ARCHIVED_RUN_TIP = READONLY
  ? '이 데모에 넣지 않은 점검 기록이라 열 수 없습니다. 지난 점검과 견준 결과는 이 화면에 그대로 있습니다.'
  : '이 점검이 견준 지난 점검 기록은 보관 처리되어 여기서 열 수 없습니다. 견준 결과는 이 화면에 그대로 있습니다.';
