"""지난 점검과 견줄 수 있을 때만 견준다(diligent/review_basis.py): 선정 논리가 다르면 '지난 점검 대비'·운용사 현황의 변화·나아짐을
말하지 않는다. 점검일은 한국 시각. 에이전트가 제안한 기준값 표시(threshold_proposed)와 실행 중단 사유(run.FAILURES)도 여기서 본다."""

import asyncio
import json
from pathlib import Path

import pytest

from diligent import agents, review_basis, reuse, run
from diligent import portfolio as P
from diligent.sec_client import SecAccessError
from diligent.sources import FixtureSource
from diligent.tools import Investigation, ToolInputError

FX = Path(__file__).parent / "fixtures" / "dev_manager"
CIK, CRD = 9990001, 999001
ARGS = {"cik": CIK, "period_old": "2026-03-31", "period_new": "2026-06-30", "crd": CRD}
THESIS = ("샘플 밸류 파트너스는 미국 대형 가치주 위탁운용사로 선정되었다. 선정 사유는 다음과 같다.\n"
          "(1) 40~60개 종목에 집중 투자하는 확신형 포트폴리오\n"
          "(3) 운용 규모가 안정적이어서 자금 유출에 따른 강제 매도 위험이 낮음\n"
          "(6) 창업자 겸 CIO가 직접 운용하는 안정적인 운용 인력")
OTHER = "집중 투자, 장기 보유, 레버리지 미사용"


def _asm():
    def a(i, label, metric, op, lo, hi, imp, by="public_data", statement=None):
        return {"id": i, "label": label, "statement": statement or f"{label} 가정이다.", "metric": metric, "operator": op,
                "threshold": lo, "threshold_high": hi, "importance": imp, "evidence_needed": "공시로 확인한다.",
                "falsifier": f"{label} 기준을 벗어난 관찰이 나온다.", "falsifiable_by": by}

    return [a("A1", "종목 수 40~60개", "n_equity_positions", "between", 40, 60, 4),
            a("A2", "순매도 10% 이내", "net_flow_ratio", ">=", -0.10, None, 4,
              statement="분기 순매도가 보유액의 10%를 넘지 않는다(기준 수치는 담당자 확인 필요)."),
            a("A3", "옵션 미사용", "option_rows", "==", 0, None, 3),
            a("A4", "핵심 운용역 유지", "qualitative", "none", None, None, 5, "manager_answer")]


def _ready(thesis=THESIS, **kw):
    inv = Investigation(source=FixtureSource(FX), manager_query="Sample Value", thesis=thesis, **kw)
    inv.submit_assumptions({"assumptions": _asm(), "thesis_bias_flags": []})
    tools = {t.name: t for t in inv.specs("investigator")}
    tools["search_manager"].handler({"name": "Sample Value"})
    tools["evaluate_assumptions"].handler(ARGS)
    signals = tools["screen_signals"].handler(ARGS)["signals"]
    return inv, tools, signals


def _questions():
    return [{"question": "핵심 운용 인력의 변동이 있었는지 알려 주십시오.", "priority": "must", "assumption_id": "A4",
             "signal_id": "", "reason": "공개 자료로 확인할 수 없다.", "catch_all": False},
            {"question": "이번 질문에서 다루지 않았지만 당사가 알아야 할 변화가 있으면 알려 주십시오.", "priority": "should",
             "assumption_id": "", "signal_id": "", "reason": "묻지 않은 것을 확인한다.", "catch_all": True}]


def _brief(eid, changes=None, **status):
    st = {"A1": "WEAKENED", "A2": "BROKEN", "A3": "BROKEN", "A4": "UNVERIFIABLE", **status}
    b = {"overall": {"recommendation": "REVIEW", "headline": "집중 포트폴리오 가정이 흔들려 심층 점검 상정을 권고한다.",
                     "summary": "요약이다."},
         "assumption_status": [{"assumption_id": k, "status": v, "summary": "상태 설명이다.", "evidence_ids": [eid]}
                               for k, v in st.items()],
         "top_signals": [], "discarded": [], "ddq_questions": _questions()}
    if changes is not None:
        b["changes_since_last"] = changes
    return b


def _prev_doc(run_id, created, *, thesis=THESIS, as_of=None, kind="decomposed", assumptions=None, rec="WATCH"):
    keep = ("id", "label", "metric", "operator", "threshold", "threshold_high")
    asm = assumptions if assumptions is not None else [{k: a[k] for k in keep} for a in _asm()]
    return {"result": {
        "run_id": run_id, "created_at": created, "status": "completed", "source": {"synthetic": True},
        "input": {"as_of": as_of, "thesis": thesis}, "assumptions_source": {"kind": kind},
        "focus": {"cik": CIK, "period_old": "2025-12-31", "period_new": "2026-03-31"}, "assumptions": asm,
        "brief": {"overall": {"recommendation": rec, "headline": "지난 결론"},
                  "assumption_status": [{"assumption_id": a["id"], "status": "HOLDS", "summary": "지난 설명"} for a in asm],
                  "ddq_questions": []}},
        "events": []}


def _write(folder: Path, *docs):
    folder.mkdir(exist_ok=True)
    for d in docs:
        (folder / f"{d['result']['run_id']}.json").write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")


# ---------------------------------------------------------------- 견줄 수 있는지
def test_basis_ignores_spacing_and_case_but_not_wording():
    assert review_basis.thesis_key("Akre  는\n15~25개") == review_basis.thesis_key("akre 는 15~25개")
    assert review_basis.thesis_key(THESIS) != review_basis.thesis_key(OTHER)
    a = review_basis.basis(THESIS, _asm(), "confirmed")
    b = review_basis.basis(THESIS, list(reversed(_asm())), "confirmed")  # 순서는 보지 않는다
    assert review_basis.comparable(a, b) == (True, None)
    changed = [dict(x, threshold=50) if x["id"] == "A1" else x for x in _asm()]
    assert review_basis.comparable(a, review_basis.basis(THESIS, changed, "confirmed")) == (False, "assumptions_changed")
    assert review_basis.comparable(a, review_basis.basis(THESIS, changed, "decomposed")) == (True, None)  # 한쪽만 확정 가정
    assert review_basis.comparable(a, review_basis.basis(OTHER, _asm(), "confirmed")) == (False, "thesis_changed")
    assert review_basis.comparable(a, {"thesis": None})[0] is False  # 선정 논리가 없는 기록과는 견주지 않는다


def test_review_day_is_korean_time():
    assert review_basis.kst_day("2026-11-11T15:45:00+00:00") == "2026-11-12"   # 한국 시각 11-12 00:45
    assert review_basis.kst_day("2026-11-11T10:00:00+00:00") == "2026-11-11"
    assert review_basis.review_day("2025-08-20", "2026-11-11T15:45:00+00:00") == "2025-08-20"
    assert P._review_date(None, "2026-11-11T15:45:00+00:00") == "2026-11-12"


# ---------------------------------------------------------------- 지난 점검 도구·브리프
def test_previous_review_with_a_different_thesis_is_reported_but_not_compared(tmp_path):
    _write(tmp_path, _prev_doc("other-thesis", "2026-11-11T15:45:00+00:00", thesis=OTHER, rec="REVIEW"))
    inv, tools, signals = _ready(runs_dirs=(tmp_path,))
    assert inv.find_previous_review(CIK) is None
    out = tools["previous_review"].handler({"cik": CIK})
    assert out["found"] is True and out["comparable"] is False and out["reason"] == "thesis_changed"
    assert out["recommendation"] is None and out["assumptions"] == [] and out["reviewed_on"] == "2026-11-12"
    assert out["message"] == "지난 점검과 선정 논리가 달라 비교하지 않음" and "견주지 않는다" in out["note"]
    assert inv.previous["comparable"] is False and inv.previous["recommendation"] is None
    assert "선정 논리가 달라 견주지 않는다" in agents.prompt_brief(inv)
    eid = signals[0]["evidence_ids"][0]
    change = {"assumption_id": "A1", "previous_assumption_id": "A1", "previous": "HOLDS", "current": "WEAKENED",
              "note": "보유 종목 수가 기준 범위를 벗어났다."}
    with pytest.raises(ToolInputError, match="선정 논리가 달라 견주지 않는다"):
        inv.submit_brief(_brief(eid, changes=[change]))
    assert inv.submit_brief(_brief(eid, changes=[]))["accepted"]
    assert inv.brief["changes_since_last"] == []
    assert inv.brief["since_last"] == {"comparable": False, "previous_run_id": "other-thesis", "reviewed_on": "2026-11-12",
                                       "as_of": None, "reason": "thesis_changed",
                                       "message": "지난 점검과 선정 논리가 달라 비교하지 않음"}


def test_harness_records_the_skipped_previous_review_even_if_the_agent_did_not_look(tmp_path):
    _write(tmp_path, _prev_doc("other-thesis", "2026-11-10T00:00:00+00:00", thesis=OTHER))
    inv, tools, signals = _ready(runs_dirs=(tmp_path,))
    assert inv.submit_brief(_brief(signals[0]["evidence_ids"][0], changes=[]))["accepted"]
    assert inv.previous == {"found": True, "cik": CIK, "run_id": "other-thesis", "reviewed_on": "2026-11-10", "as_of": None,
                            "period_old": "2025-12-31", "period_new": "2026-03-31", "recommendation": None,
                            "comparable": False, "reason": "thesis_changed",
                            "message": "지난 점검과 선정 논리가 달라 비교하지 않음"}


def test_older_review_with_the_same_thesis_is_compared_instead_of_a_newer_different_one(tmp_path):
    _write(tmp_path, _prev_doc("same-old", "2026-11-01T00:00:00+00:00"),
           _prev_doc("other-new", "2026-11-05T00:00:00+00:00", thesis=OTHER))
    inv, tools, signals = _ready(runs_dirs=(tmp_path,))
    out = tools["previous_review"].handler({"cik": CIK})
    assert out["comparable"] is True and out["run_id"] == "same-old" and out["recommendation"] == "WATCH"
    assert inv.submit_brief(_brief(signals[0]["evidence_ids"][0], changes=[
        {"assumption_id": "A1", "previous_assumption_id": "A1", "previous": "HOLDS", "current": "WEAKENED", "note": "범위를 벗어났다."},
        {"assumption_id": "A2", "previous_assumption_id": "A2", "previous": "HOLDS", "current": "BROKEN", "note": "순매도가 커졌다."},
        {"assumption_id": "A3", "previous_assumption_id": "A3", "previous": "HOLDS", "current": "BROKEN", "note": "옵션이 생겼다."},
        {"assumption_id": "A4", "previous_assumption_id": "A4", "previous": "HOLDS", "current": "UNVERIFIABLE",
         "note": "공개 자료로 확인할 수 없었다."},
    ]))["accepted"]
    assert inv.brief["since_last"]["comparable"] is True and inv.brief["since_last"]["previous_run_id"] == "same-old"


def test_both_confirmed_with_different_assumptions_are_not_compared(tmp_path):
    other = [dict(a, threshold=30) if a["id"] == "A1" else a for a in _asm()]
    _write(tmp_path, _prev_doc("confirmed-other", "2026-11-01T00:00:00+00:00", kind="confirmed", assumptions=other))
    inv = Investigation(source=FixtureSource(FX), manager_query="x", thesis=THESIS, runs_dirs=(tmp_path,))
    inv.load_confirmed_assumptions(_asm())
    prev = inv.previous_context(CIK)
    assert prev["comparable"] is False and prev["reason"] == "assumptions_changed"
    assert prev["message"] == "지난 점검과 확정한 가정이 달라 비교하지 않음"


# ---------------------------------------------------------------- 운용사 현황
def _pf_doc(run_id, created, thesis, rec, prev=None, statuses=None):
    asm = [{"id": "A1", "label": "상위 10종목 50% 이상", "statement": "s", "metric": "top10_weight", "operator": ">=",
            "threshold": 0.5, "threshold_high": None}]
    brief = {"overall": {"recommendation": rec, "headline": "h", "summary": "s"},
             "assumption_status": [{"assumption_id": "A1", "status": (statuses or {}).get("A1", "HOLDS")}],
             "top_signals": [], "discarded": [], "ddq_questions": [], "changes_since_last": []}
    return {"result": {"run_id": run_id, "created_at": created, "status": "completed",
                       "input": {"manager": "Duquesne Family Office LLC", "thesis": thesis, "as_of": None, "mandate": {}},
                       "source": {"synthetic": False, "name": "x"},
                       "focus": {"cik": 1536411, "crd": None, "period_old": "2026-03-31", "period_new": "2026-06-30"},
                       "assumptions": asm, "brief": brief, "previous_review": prev},
            "events": [{"t": 0, "agent": "harness", "kind": "phase"}]}


def test_portfolio_does_not_count_a_change_between_different_theses(tmp_path):
    runs = tmp_path / "runs"
    _write(runs, _pf_doc("long", "2026-11-11T15:45:00+00:00", "소비재 집중, 회전율 15% 이하", "REVIEW"),
           # 예전 실행: 지난 점검을 찾을 때 선정 논리를 보지 않아 다른 선정 논리의 점검을 가리킨다
           _pf_doc("short", "2026-11-11T15:59:00+00:00", OTHER, "WATCH",
                   prev={"found": True, "run_id": "long", "reviewed_on": "2026-11-11", "recommendation": "REVIEW"}))
    row = P.build_rows([runs])[0]
    ch = row["change"]
    assert ch["basis"] == "not_comparable" and ch["direction"] == "not_comparable" and not ch["changed"]
    assert ch["recommendation"] is None and ch["assumptions"] == [] and ch["skipped"]["run_id"] == "long"
    assert ch["message"] == "지난 점검과 선정 논리가 달라 비교하지 않음" and row["previous"] is None
    summary = P.build_portfolio([runs])["summary"]
    assert summary["changed"] == 0 and summary["worse"] == 0


def test_portfolio_compares_with_the_latest_review_of_the_same_thesis(tmp_path):
    runs = tmp_path / "runs"
    _write(runs, _pf_doc("same-old", "2026-11-09T00:00:00+00:00", OTHER, "MAINTAIN"),
           _pf_doc("different", "2026-11-10T00:00:00+00:00", "소비재 집중, 회전율 15% 이하", "REVIEW"),
           _pf_doc("now", "2026-11-11T00:00:00+00:00", OTHER, "WATCH", statuses={"A1": "WEAKENED"}))
    row = P.build_rows([runs])[0]
    assert row["previous"]["run_id"] == "same-old" and row["change"]["basis"] == "computed"
    assert row["change"]["direction"] == "worse" and row["change"]["changed"]


# ---------------------------------------------------------------- 에이전트가 제안한 기준값
def test_threshold_origin_marks_values_the_agent_proposed():
    inv = Investigation(source=FixtureSource(FX), manager_query="x", thesis=THESIS, mandate={"max_position_weight": 0.2})
    extra = {"id": "A5", "label": "단일 종목 20% 이하", "statement": "한 종목 비중은 20%를 넘지 않는다.",
             "metric": "max_position_weight", "operator": "<=", "threshold": 0.2, "threshold_high": None, "importance": 3,
             "evidence_needed": "e", "falsifier": "한 종목이 20%를 넘는다.", "falsifiable_by": "public_data"}
    marker = {**extra, "id": "A6", "label": "보유 비중 5% 이상", "metric": "held_8q_share", "operator": ">=", "threshold": 0.05}
    inv.submit_assumptions({"assumptions": [*_asm(), extra, marker], "thesis_bias_flags": []})
    origin = {a["id"]: (a.get("threshold_origin"), a.get("threshold_proposed")) for a in inv.assumptions}
    assert origin["A1"] == ("thesis", False)      # '40~60개'
    assert origin["A2"] == ("proposed", True)     # 가정 분해 단계가 '(기준 수치는 담당자 확인 필요)'를 붙였다
    assert origin["A3"] == ("implied", False)     # '옵션 미사용': 말로 정해진 조건
    assert origin["A4"] == (None, None)           # 측정 불가 가정에는 붙이지 않는다
    assert origin["A5"] == ("mandate", False)     # 위탁 가이드라인 한도
    assert origin["A6"] == ("proposed", True)     # 5%는 선정 논리에 없다(항목 번호 '(3)'·'(6)'은 숫자로 보지 않는다)
    assert "threshold_proposed가 true인 가정" in agents.prompt_investigate(inv)


def test_brief_says_agent_proposed_criterion_and_stored_marks_reload(tmp_path):
    inv, tools, signals = _ready()
    eid = signals[0]["evidence_ids"][0]
    b = _brief(eid)
    b["assumption_status"][2]["summary"] = "에이전트 제안 기준으로 본 A3 설명이다."
    assert inv.submit_brief(b)["accepted"]
    by_id = {s["assumption_id"]: s["summary"] for s in inv.brief["assumption_status"]}
    assert by_id["A2"] == "에이전트 제안 기준: 상태 설명이다."   # 제안 기준 가정에만, 한 번만
    assert by_id["A1"] == "상태 설명이다."
    assert b["assumption_status"][1]["summary"] == "상태 설명이다."  # 받은 제출은 고치지 않는다(실행 기록의 해시 체인)
    # 저장된 가정(표시가 붙은 것)을 확정 가정으로 다시 불러와도 양식 검사를 통과하고, 재사용 열쇠는 표시와 무관하다
    again = Investigation(source=FixtureSource(FX), manager_query="x", thesis=THESIS)
    again.load_confirmed_assumptions(inv.assumptions)
    assert [a.get("threshold_proposed") for a in again.assumptions] == [a.get("threshold_proposed") for a in inv.assumptions]
    plain = reuse.input_parts(mode="manager", synthetic=True, thesis=THESIS, mandate={}, as_of=None, confirmed=True,
                              assumptions=_asm(), bias_flags=[], backend=None)
    marked = reuse.input_parts(mode="manager", synthetic=True, thesis=THESIS, mandate={}, as_of=None, confirmed=True,
                               assumptions=inv.assumptions, bias_flags=[], backend=None)
    assert [{k: v for k, v in a.items() if k in ("id", "threshold")} for a in plain["assumptions"]["items"]] == \
        [{k: v for k, v in a.items() if k in ("id", "threshold")} for a in marked["assumptions"]["items"]]
    assert not any("threshold_proposed" in a for a in marked["assumptions"]["items"])


# ---------------------------------------------------------------- 실행 중단 사유
class _Fails:
    name = "fake"
    model = None

    def __init__(self, exc):
        self.exc = exc

    def session(self, **kw):
        raise self.exc


def test_failure_reasons_are_plain_korean_and_the_raw_error_stays_in_the_log(tmp_path, caplog):
    inv = Investigation(source=FixtureSource(FX), manager_query="Sample Value", thesis=THESIS)
    assert run.failure_code(RuntimeError("조사·판정 단계가 제출 없이 끝남"), inv) == "manager_not_found"
    inv.focus = {"cik": CIK}
    assert run.failure_code(RuntimeError("조사·판정 단계가 제출 없이 끝남"), inv) == "investigation_incomplete"
    assert run.failure_code(RuntimeError("가정 분해 실패"), inv) == "decompose_failed"
    assert run.failure_code(RuntimeError("Codex 실행 실패(종료 코드 1): You've hit your usage limit."), inv) == "model_quota"
    assert run.failure_code(RuntimeError("Codex CLI 로그인이 필요하거나 만료됐습니다"), inv) == "model_login"
    assert run.failure_code(SecAccessError("HTTP 500 https://efts.sec.gov/"), inv) == "sec_unavailable"
    assert run.failure_code(TimeoutError(), inv) == "timeout"
    assert run.failure_code(RuntimeError("stream disconnected before completion"), inv) == "network"
    assert run.failure_code(KeyError("x"), inv) == "unexpected"
    inv = Investigation(source=FixtureSource(FX), manager_query="Sample Value", thesis=THESIS)
    inv.load_confirmed_assumptions(_asm())  # 분해 단계를 건너뛰고 조사 세션에서 바로 멈춘다
    caplog.set_level("WARNING", logger="diligent.run")
    result = asyncio.run(run.execute(inv, _Fails(RuntimeError("조사·판정 단계가 제출 없이 끝남")), run.Recorder(verbose=False),
                                     tmp_path))
    assert result["status"] == "failed" and result["error"] == run.FAILURES["manager_not_found"]
    assert result["failure"] == {"code": "manager_not_found", "message": run.FAILURES["manager_not_found"]}
    saved = json.loads((tmp_path / f"{result['run_id']}.json").read_text(encoding="utf-8"))
    assert "RuntimeError" not in json.dumps(saved, ensure_ascii=False)       # 프로그램 오류 원문은 실행 기록에 없다
    assert any("RuntimeError" in r.getMessage() for r in caplog.records)   # 서버 기록에만 남는다(로거와 실행 기록 폴더의 파일)
    logged = (tmp_path / run.FAILURE_LOG).read_text(encoding="utf-8")
    assert f"run={result['run_id']} code=manager_not_found" in logged and "RuntimeError: 조사·판정 단계가 제출 없이 끝남" in logged
    assert run.failure_code(FileNotFoundError(2, "No such file or directory", "codex"), inv) == "agent_environment"
    assert run.failure_code(RuntimeError("Codex 실행 실패(종료 코드 1): 사유 없음"), inv) == "agent_environment"
