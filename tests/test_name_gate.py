"""QA 2차 수정(2026-11-12): 이름만 적은 실데이터 점검의 시작 확인(POST /api/runs), 점검한 법인의 이름(result.focus.name, 실행 목록의
legal_name), 이름이 맞는 최근 13F 제출 법인이 여럿일 때 조사 에이전트가 고르지 않기, 비교 방식 미만·초과, 전략 단위 약속과 운용사 전체
13F, 13F 건수 기준, 펀드 모드의 종목 조회 문구. 모델·네트워크를 쓰지 않는다."""

import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from diligent import analytics, grounding, resolve, run, search
from diligent import server
from diligent.edgar import Filing13F
from diligent.sources import FixtureSource, SecSource
from diligent.tools import Investigation, ToolInputError, far_outside, judge, stated_operator

FX = Path(__file__).parent / "fixtures" / "dev_manager"
CIK, CRD = 9990001, 999001
ARGS = {"cik": CIK, "period_old": "2026-03-31", "period_new": "2026-06-30", "crd": CRD}
THESIS = "소수의 우량 성장주를 오래 보유하는 운용사라서 선정했다. 보유 종목은 30개 이하이고 상위 10종목 비중은 40% 미만이다."


def cand(cik, name, group, match, *, crd=None, status="ready"):
    return {"key": f"cik:{cik}", "cik": cik, "crd": crd, "name": name, "group": group, "match": match, "status": status,
            "selectable": status in ("ready", "stale"), "iapd_name": None, "registration": "sec" if crd else None,
            "sec_number": None, "alias": None, "filings_13f": 83, "latest_13f_period": "2026-06-30"}


def found(*cands, notice=None):
    return {"query": "q", "candidates": list(cands), "pending": False, "notice": notice, "sources": {}}


# ---------------------------------------------------------------- 서버의 시작 확인
@pytest.fixture()
def local(tmp_path, monkeypatch):
    """로컬 주소, 빈 실행 폴더. 실행 본체는 가짜(시작된 조사의 법인 번호만 기록한다)."""
    monkeypatch.delenv("DILIGENT_PUBLIC_PORT", raising=False)
    monkeypatch.setenv("DILIGENT_MAX_ACTIVE_RUNS", "10")
    monkeypatch.setattr(server, "RUNS", tmp_path)
    monkeypatch.setattr(server, "DEMO_RUNS", tmp_path / "none")
    monkeypatch.setattr(server, "ACTIVE", {})
    started = []

    async def fake_execute(inv, backend, rec, out_dir, run_id=None):
        started.append({"manager": inv.manager_query, "hint": dict(inv.manager_hint or {}), "meta": dict(rec.meta)})

    async def no_reuse(inv, backend):
        return None

    monkeypatch.setattr(server, "execute", fake_execute)
    monkeypatch.setattr(server, "_reusable", no_reuse)
    client = TestClient(server.app)
    client.started = started
    return client


RUN = {"manager": "Bridgewater", "thesis": "소수의 우량 성장주를 오래 보유하는 운용사라서 선정했다.", "source": "sec"}


def test_free_typed_name_that_resolves_to_one_filer_starts_with_that_filer(local, monkeypatch):
    monkeypatch.setattr(search, "search", lambda q, limit: found(
        cand(1350694, "Bridgewater Associates, LP", "filer", 0, crd=105129),
        cand(1, "BRIDGEWATER FUND", "other", 1, status="no_13f")))
    r = local.post("/api/runs", json={**RUN, "manager": "Bridgewater Associates"})
    assert r.status_code == 200 and r.json()["run_id"]
    for _ in range(50):
        if local.started:
            break
        time.sleep(0.01)
    hint = local.started[0]["hint"]
    assert hint == {"cik": 1350694, "crd": 105129, "by": "name", "name": "Bridgewater Associates, LP"}
    assert local.started[0]["meta"]["manager_hint"]["cik"] == 1350694


def test_free_typed_name_with_several_filers_is_refused_with_the_choices(local, monkeypatch):
    monkeypatch.setattr(search, "search", lambda q, limit: found(
        cand(1350694, "Bridgewater Associates, LP", "filer", 1, crd=105129),
        cand(1838615, "Bridgewater Advisors Inc.", "filer", 1, crd=160000)))
    r = local.post("/api/runs", json=RUN)
    body = r.json()
    assert r.status_code == 409 and body["code"] == "manager_ambiguous"
    assert "여러 곳" in body["detail"] and "Bridgewater Advisors Inc." in body["detail"]
    assert [c["cik"] for c in body["candidates"]] == [1350694, 1838615] and body["candidates"][0]["key"] == "cik:1350694"
    assert local.started == [] and server.ACTIVE == {}


def test_name_without_a_recent_13f_filer_is_refused(local, monkeypatch):
    monkeypatch.setattr(search, "search", lambda q, limit: found(cand(2, "SEQUOIA HERITAGE TRUST", "other", 1, status="no_13f")))
    r = local.post("/api/runs", json={**RUN, "manager": "Sequoia Heritage"})
    assert r.status_code == 422 and r.json()["code"] == "manager_not_found"
    assert "13F 보유내역 보고를 내지 않습니다" in r.json()["detail"]      # 맞는 법인은 있으나 13F 가 없다: 다시 적으라고 하지 않고 까닭을 알린다
    monkeypatch.setattr(search, "search", lambda q, limit: found())
    r = local.post("/api/runs", json={**RUN, "manager": "Zzyzx Partners"})   # 맞는 법인이 아예 없으면 영문 법인명으로 찾으라고 알린다
    assert r.status_code == 422 and "‘Zzyzx Partners’" in r.json()["detail"] and "영문 법인명" in r.json()["detail"]
    monkeypatch.setattr(search, "search", lambda q, limit: found(cand(2, "SEQUOIA HERITAGE TRUST", "other", 1, status="no_13f")))
    calls = []
    monkeypatch.setattr(search, "search", lambda q, limit: calls.append(q) or found(notice="english"))
    r = local.post("/api/runs", json={**RUN, "manager": "삼성자산운용"})  # 표에 없는 한글 이름은 찾지도 않는다
    assert r.status_code == 422 and r.json()["detail"].startswith(resolve.ENGLISH) and calls == []
    assert local.started == []


def test_index_still_building_is_a_retry_not_a_start(local, monkeypatch):
    monkeypatch.setattr(resolve.time, "sleep", lambda s: None)
    monkeypatch.setattr(search, "search", lambda q, limit: found(cand(1, "X", None, 0, status="pending"),
                                                                 notice="filer_index_building"))
    r = local.post("/api/runs", json=RUN)
    assert r.status_code == 503 and r.json()["code"] == "manager_index_pending" and local.started == []


def test_fixture_runs_and_requests_with_a_cik_are_not_resolved_by_name(local, monkeypatch):
    def boom(q, limit):
        raise AssertionError("이름으로 찾으면 안 된다")

    monkeypatch.setattr(search, "search", boom)
    assert local.post("/api/runs", json={**RUN, "source": "fixture", "manager": "Sample Value"}).status_code == 200
    assert local.post("/api/runs", json={**RUN, "manager_cik": 1350694, "manager_crd": 105129}).status_code == 200
    for _ in range(50):
        if len(local.started) == 2:
            break
        time.sleep(0.01)
    assert sorted(json.dumps(s["hint"], sort_keys=True) for s in local.started) == [
        json.dumps({"cik": 1350694, "crd": 105129}, sort_keys=True), "{}"]


# ---------------------------------------------------------------- 점검한 법인의 이름
def _doc(run_id, manager, *, focus, evidence=(), hint=None):
    return {"result": {"run_id": run_id, "created_at": "2026-11-12T00:00:00+00:00", "status": "completed",
                       "input": {"manager": manager, "as_of": None, "mode": "manager", "manager_hint": hint},
                       "source": {"synthetic": False}, "focus": focus, "evidence": list(evidence),
                       "brief": {"overall": {"recommendation": "WATCH"}}},
            "events": [{"t": 0, "agent": "harness", "kind": "phase", "title": "x"}]}


SEARCH_EV = {"id": "E1", "type": "manager_search", "kind": "search", "title": "운용사 검색: Bridgewater",
             "data": {"edgar_entities": [{"cik": 1350694, "name": "Bridgewater Associates, LP"},
                                         {"cik": 1838615, "name": "Bridgewater Advisors Inc."}]}}


def test_runs_list_and_run_document_carry_the_legal_name(local, tmp_path):
    focus = {"cik": 1350694, "period_old": "2026-03-31", "period_new": "2026-06-30", "crd": 105129}
    (tmp_path / "k1.json").write_text(json.dumps(_doc("k1", "브리지워터", focus=focus, evidence=[SEARCH_EV])))  # 예전 실행: 근거에서
    (tmp_path / "k2.json").write_text(json.dumps(_doc("k2", "Polen", focus={**focus, "cik": 1034524,
                                                                            "name": "POLEN CAPITAL MANAGEMENT LLC"})))
    (tmp_path / "k3.json").write_text(json.dumps(_doc("k3", "Polen Capital Management, LLC",
                                                      focus={**focus, "cik": 1034524, "name": "POLEN CAPITAL MANAGEMENT LLC"})))
    (tmp_path / "k4.json").write_text(json.dumps(_doc("k4", "Unknown", focus={**focus, "cik": 7})))
    rows = {r["run_id"]: r for r in local.get("/api/runs").json()}
    assert rows["k1"]["legal_name"] == "Bridgewater Associates, LP"
    assert rows["k2"]["legal_name"] == "POLEN CAPITAL MANAGEMENT LLC"
    assert rows["k3"]["legal_name"] is None  # 담당자가 적은 이름과 같다(대소문자·문장부호·법인 형태만 다름)
    assert rows["k4"]["legal_name"] is None  # 모른다
    assert local.get("/api/runs/k1").json()["result"]["focus"]["name"] == "Bridgewater Associates, LP"
    assert local.get("/api/runs/k1?parts=summary").json()["result"]["focus"]["name"] == "Bridgewater Associates, LP"


def test_new_runs_record_the_filer_name_in_focus():
    inv = Investigation(source=FixtureSource(FX), manager_query="샘플", thesis="t")
    inv.search_manager({"name": "Sample Value"})
    inv.screen_signals(ARGS)
    assert inv.focus["name"] and inv.focus["cik"] == CIK
    result = run.build_result(inv, "r1", "test", "completed", None)
    assert result["focus"]["name"] == inv.focus["name"] and resolve.legal_name(result) == inv.focus["name"]
    # 운용사 검색 없이 이름으로 정한 법인만 있으면 그 이름을 쓴다
    named = Investigation(source=FixtureSource(FX), manager_query="x", thesis="t",
                          manager_hint={"cik": CIK, "by": "name", "name": "SAMPLE VALUE PARTNERS LLC"})
    assert named.filer_name(CIK) == "SAMPLE VALUE PARTNERS LLC"


# ---------------------------------------------------------------- 법인이 정해지지 않았을 때 조사 에이전트
class TwoFilers(SecSource):
    def __init__(self):
        super().__init__(client=object())

    def list_13f_filings(self, cik):
        return [Filing13F(cik, "13F-HR", f"{cik}-1", "2026-08-10", "2026-06-30", "2026-08-10T10:00:00Z"),
                Filing13F(cik, "13F-HR/A", f"{cik}-2", "2026-08-20", "2026-06-30", "2026-08-20T10:00:00Z"),
                Filing13F(cik, "13F-HR", f"{cik}-0", "2026-05-12", "2026-03-31", "2026-05-12T10:00:00Z")]

    def search_firms(self, name):
        return []


def _two(q, limit):
    return found(cand(1350694, "Bridgewater Associates, LP", "filer", 1, crd=105129),
                 cand(1838615, "Bridgewater Advisors Inc.", "filer", 1))


def test_agent_does_not_pick_between_two_recent_filers_when_no_entity_was_fixed(monkeypatch):
    monkeypatch.setattr(search, "search", _two)
    inv = Investigation(source=TwoFilers(), manager_query="브리지워터", thesis="t")
    out = inv.search_manager({"name": "Bridgewater"})
    assert out["entity_choice_required"] is True and "하나를 골라 점검하지 않는다" in out["hint"]
    assert [e["filings_13f"] for e in out["edgar_entities"]] == [2, 2]  # 원본 13F-HR 만 센다(정정 제외)
    assert [x["cik"] for x in inv.entity_choice] == [1350694, 1838615]
    with pytest.raises(ToolInputError, match="하나를 골라 점검할 수 없습니다"):
        inv.screen_signals({"cik": 1350694, "period_old": "2026-03-31", "period_new": "2026-06-30"})
    with pytest.raises(ToolInputError, match="Bridgewater Advisors Inc."):
        inv._require_entity(1350694)  # 가정 수치 점검도 같은 확인을 거친다
    assert run.failure_code(RuntimeError("조사·판정 단계가 제출 없이 끝남"), inv) == "manager_ambiguous"
    assert "목록에서 점검할 법인을 골라" in run.FAILURES["manager_ambiguous"]
    fixed = Investigation(source=TwoFilers(), manager_query="Bridgewater", thesis="t", manager_hint={"cik": 1350694})
    assert "entity_choice_required" not in fixed.search_manager({"name": "Bridgewater"}) and fixed.entity_choice == []


def test_batch_rereview_keeps_the_filer_of_the_last_review():
    from diligent import batch

    doc = _doc("k1", "브리지워터", focus={"cik": 1350694, "crd": 105129, "period_old": "a", "period_new": "b"})
    doc["result"]["input"]["thesis"] = "t"
    assert batch.review_inputs(doc)["manager_hint"] == {"cik": 1350694, "crd": 105129}


# ---------------------------------------------------------------- 비교 방식 미만·초과
def test_strict_operators_are_judged_worded_and_grounded():
    assert judge("<", 0.40, 0.40) == "FAIL" and judge("<=", 0.40, 0.40) == "PASS"
    assert judge(">", 5, 5) == "FAIL" and judge(">", 6, 5) == "PASS" and judge("<", None, 1) == "NOT_MEASURABLE"
    assert analytics.criterion_text("top10_weight", "<", 0.4) == "40.0% 미만"
    assert analytics.criterion_text("n_equity_positions", ">", 30) == "30개 초과"
    assert analytics.check_wording("top10_weight", "<", 0.4005, 0.4) == ("40.05%", "40.00% 미만")  # 기준 0.1%p 안: 둘째 자리
    assert analytics.check_wording("top10_weight", "<=", 0.45, 0.4) == ("45.0%", "40.0% 이하")
    assert grounding._violates(0.40, "<", 0.40, None) is True and grounding._violates(0.41, ">", 0.40, None) is False
    assert grounding._side_ok("threshold", "<", "upper") and grounding._side_ok("threshold", ">", "lower")


def _asm(op, lo, label="상위 10종목 40% 미만", metric="top10_weight"):
    return [{"id": "A1", "label": label, "statement": "상위 10종목 비중은 40% 미만이다.", "metric": metric, "operator": op,
             "threshold": lo, "threshold_high": None, "importance": 4, "evidence_needed": "13F 로 본다.",
             "falsifier": "상위 10종목 비중이 40%에 닿는다.", "falsifiable_by": "public_data"}]


def test_decomposer_must_keep_the_operator_the_thesis_uses():
    assert stated_operator(THESIS, 0.40, "%") == "<" and stated_operator(THESIS, 30, "개") == "<="
    assert stated_operator("연 회전율은 25%를 넘지 않으며", 0.25, "%") == "<=" and stated_operator("40% 미만, 40% 이하", 0.4, "%") is None
    inv = Investigation(source=FixtureSource(FX), manager_query="x", thesis=THESIS)
    with pytest.raises(ToolInputError, match="'<'\\(미만\\)"):
        inv.submit_assumptions({"assumptions": _asm("<=", 0.40), "thesis_bias_flags": []})
    assert inv.submit_assumptions({"assumptions": _asm("<", 0.40), "thesis_bias_flags": []})["accepted"]
    count = _asm("<", 30, "보유 종목 30개 이하", "n_equity_positions")
    with pytest.raises(ToolInputError, match="'<='\\(이하\\)"):
        Investigation(source=FixtureSource(FX), manager_query="x", thesis=THESIS).submit_assumptions(
            {"assumptions": count, "thesis_bias_flags": []})
    # 담당자가 확정한 가정은 다시 따지지 않는다
    Investigation(source=FixtureSource(FX), manager_query="x", thesis=THESIS).load_confirmed_assumptions(_asm("<=", 0.40))


# ---------------------------------------------------------------- 전략 단위 약속과 운용사 전체 13F
def test_firm_wide_value_far_outside_a_strategy_promise_is_flagged_to_the_agent():
    assert far_outside("<=", 219, 30) and not far_outside("<=", 19, 15, None) and not far_outside("between", 19, 15, 25)
    assert far_outside(">=", 0.1, 0.4) and not far_outside("<=", 0.3618, 0.25)
    inv = Investigation(source=FixtureSource(FX), manager_query="Sample Value", thesis="보유 종목은 30개 이하다.")
    inv.load_confirmed_assumptions(_asm("<=", 30, "보유 종목 30개 이하", "n_equity_positions")
                                   + [{**_asm("<=", 0.25, "회전율 25% 이하", "turnover_ttm")[0], "id": "A2"}])
    out = inv.evaluate_assumptions(ARGS)  # 고정 자료: 보유 종목 71개(30개의 두 배 이상), 최근 4개 분기 회전율 20.7%
    assert out["firm_wide_scope"]["assumption_ids"] == ["A1"] and "전략" in out["firm_wide_scope"]["note"]
    assert "firm_wide_scope" not in json.dumps(inv.store.all(), ensure_ascii=False)  # 근거에는 남기지 않는다
    sig = inv.screen_signals(ARGS)
    tied = [s["id"] for s in sig["signals"]
            if s["facts"].get("assumption_id") == "A1" or "A1" in (s["facts"].get("breached_assumptions") or [])]
    assert tied and sig["firm_wide_scope"]["signal_ids"] == tied


# ---------------------------------------------------------------- 펀드 모드의 종목 조회 문구
def test_position_lookup_miss_uses_fund_wording_in_fund_mode():
    inv = Investigation(source=FixtureSource(FX), manager_query="x", thesis="t")
    with pytest.raises(ToolInputError, match="두 분기 모두에 없습니다"):
        inv.position_detail({**ARGS, "query": "Coinbase"})
    inv.mode = "fund"
    with pytest.raises(ToolInputError) as e:
        inv.position_detail({**ARGS, "query": "Coinbase"})
    assert "N-PORT 공시" in str(e.value) and "옵션 포지션" not in str(e.value) and "두 분기" not in str(e.value)
