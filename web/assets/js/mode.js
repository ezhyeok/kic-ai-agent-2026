// 화면이 도는 방식. 읽기 전용 데모는 scripts/make_readonly_site.py 가 만든 정적 사본으로, 그 index.html 만
// window.DILIGENT_READONLY = true 를 켠다. 이때 화면은 저장된 실행 기록(demo_runs/)만 보여 주고, 서버에 쓰거나
// 공시를 새로 조회해야 하는 기능(새 점검, 운용사·펀드 찾기, 운용사 현황, 일괄 다시 점검, 담당자 검토 저장)은 숨긴다.
// 평소 화면(서버가 내주는 index.html)에서는 READONLY 가 false 이고 아무것도 바뀌지 않는다.
export const READONLY = typeof window !== 'undefined' && window.DILIGENT_READONLY === true;

/** 이 실행 기록을 열 수 있는지. 읽기 전용 데모에서는 사본에 든 실행만 열린다(목록을 아직 받지 못했으면 열 수 있다고 본다). */
export const canOpenRun = (id, runs) => !READONLY || !id || !Array.isArray(runs) || runs.some(r => r?.run_id === id);
