"""운용사 현황(diligent/portfolio.py, /api/portfolio): 운용사별 묶기, 최근·지난 점검 고르기, 변화 판단, 13F 신선도."""

import asyncio
import json
import time
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from diligent import portfolio as P
from diligent import server
from diligent.edgar import Filing13F

ROOT = Path(__file__).resolve().parent.parent
SECRET = "s" * 40


def asm(aid, label, metric="n_equity_positions", op="between", thr=15, high=25):
    return {"id": aid, "label": label, "statement": f"{label} 가정", "metric": metric, "operator": op,
            "threshold": thr, "threshold_high": high}


def run_doc(run_id, manager, *, cik=1112520, created="2026-11-11T00:00:00+00:00", as_of=None, synthetic=False,
            status="completed", rec="WATCH", statuses=None, assumptions=None, signals=None, csl=None, prev=None,
            period_new="2026-06-30", duration=200.0):
    assumptions = assumptions if assumptions is not None else [asm("A1", "종목 수 15~25개"),
                                                               asm("A2", "회전율 20% 이하", "turnover_ttm", "<=", 0.2, None)]
    statuses = statuses or {a["id"]: "HOLDS" for a in assumptions}
    brief = {"overall": {"recommendation": rec, "headline": f"{manager} 한 줄 결론", "summary": "요약"},
             "assumption_status": [{"assumption_id": k, "status": v} for k, v in statuses.items()],
             "top_signals": signals if signals is not None else [
                 {"signal_id": "S2", "headline": "옵션 포지션 공시", "redteam": "DOWNGRADE", "direction": "CONTRADICTS"},
                 {"signal_id": "S1", "headline": "회전율 기준 초과", "redteam": "UPHOLD", "direction": "CONTRADICTS"}],
             "discarded": [], "ddq_questions": []}
    if csl is not None:
        brief["changes_since_last"] = csl
    return {"result": {"run_id": run_id, "created_at": created, "status": status,
                       "input": {"manager": manager, "thesis": "선정 논리", "as_of": as_of, "mandate": {}},
                       "source": {"synthetic": synthetic, "name": "x"},
                       "focus": {"cik": cik, "crd": 1, "period_old": "2026-03-31", "period_new": period_new},
                       "assumptions": assumptions, "brief": brief if status == "completed" else None,
                       "previous_review": prev},
            "events": [{"t": 0, "agent": "harness", "kind": "phase"}, {"t": duration, "agent": "harness", "kind": "phase"}]}


def write(d: Path, doc: dict) -> None:
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{doc['result']['run_id']}.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")


@pytest.fixture(autouse=True)
def _clear_caches():
    P._FRESH.clear()
    P._SUMMARIES.clear()
    yield
    P._FRESH.clear()


# ---------------------------------------------------------------- 묶기
def test_groups_by_cik_then_name_and_keeps_synthetic_apart(tmp_path):
    runs = tmp_path / "runs"
    write(runs, run_doc("r1", "Akre Capital Management", created="2026-11-10T00:00:00+00:00"))
    write(runs, run_doc("r2", "akre  capital management, LLC", created="2026-11-11T00:00:00+00:00"))
    write(runs, run_doc("r3", "Beta Partners, L.P.", cik=None))
    write(runs, run_doc("r4", "beta partners", cik=None, created="2026-11-09T00:00:00+00:00"))
    write(runs, run_doc("r5", "Akre Capital Management LLC", cik=None, created="2026-11-08T00:00:00+00:00"))  # 이름이 같은 CIK 묶음으로
    write(runs, run_doc("r6", "Akre Capital Management", synthetic=True))  # 가상 데이터는 따로
    write(runs, run_doc("r7", "Akre Capital Management", status="failed"))  # 완료되지 않은 점검은 빼고
    (runs / "baseline.json").write_text(json.dumps({"periods": []}))  # 실행 결과가 아닌 파일은 무시
    groups = P.group_runs(P.load_summaries([runs]))
    assert sorted(groups) == ["fixture:cik:1112520", "sec:cik:1112520", "sec:name:beta partners"]
    assert [s["run_id"] for s in groups["sec:cik:1112520"]] == ["r2", "r1", "r5"]
    assert [s["run_id"] for s in groups["sec:name:beta partners"]] == ["r3", "r4"]


def test_demo_copy_counts_once(tmp_path):
    runs, demo = tmp_path / "runs", tmp_path / "demo"
    write(runs, run_doc("r1", "Akre"))
    write(demo, run_doc("r1", "Akre"))
    rows = P.build_rows([runs, demo])
    assert len(rows) == 1 and rows[0]["reviews"] == 1 and rows[0]["latest"]["demo"] is True


def test_latest_is_ordered_by_reference_date_not_creation_time(tmp_path):
    runs = tmp_path / "runs"
    write(runs, run_doc("now", "Akre", created="2026-11-11T00:10:00+00:00", rec="REVIEW"))
    # 나중에 만들었지만 과거 시점(2025-05-20)을 재현한 점검: 최근 점검이 아니다
    write(runs, run_doc("pit", "Akre", created="2026-11-11T05:00:00+00:00", as_of="2025-05-20", rec="WATCH",
                        period_new="2025-03-31"))
    write(runs, run_doc("old", "Akre", created="2026-11-10T00:00:00+00:00", rec="REVIEW"))
    row = P.build_rows([runs])[0]
    assert row["latest"]["run_id"] == "now" and row["previous"]["run_id"] == "old"
    assert [(h["run_id"], h["as_of"]) for h in row["history"]] == [("now", None), ("old", None), ("pit", "2025-05-20")]


def test_previous_follows_the_run_the_brief_compared_against(tmp_path):
    runs = tmp_path / "runs"
    write(runs, run_doc("a", "Akre", created="2026-11-11T02:00:00+00:00",
                        prev={"found": True, "run_id": "c", "recommendation": "WATCH"}, csl=[]))
    write(runs, run_doc("b", "Akre", created="2026-11-11T01:00:00+00:00"))
    write(runs, run_doc("c", "Akre", created="2026-11-10T01:00:00+00:00"))
    row = P.build_rows([runs])[0]
    assert row["previous"]["run_id"] == "c" and row["change"]["basis"] == "brief"


# ---------------------------------------------------------------- 변화
def test_change_uses_brief_changes_since_last_when_it_compared_the_same_previous(tmp_path):
    runs = tmp_path / "runs"
    write(runs, run_doc("prev", "Akre", created="2026-11-10T00:00:00+00:00", statuses={"A1": "HOLDS", "A2": "WEAKENED"}))
    write(runs, run_doc("cur", "Akre", statuses={"A1": "HOLDS", "A2": "BROKEN"},
                        prev={"found": True, "run_id": "prev", "recommendation": "WATCH"},
                        csl=[{"assumption_id": "A2", "previous_assumption_id": "A2", "previous": "WEAKENED",
                              "current": "BROKEN", "note": "최근 4개 분기 회전율로 재어 반증 조건 충족"}]))
    ch = P.build_rows([runs])[0]["change"]
    assert ch["basis"] == "brief" and ch["direction"] == "worse" and ch["changed"]
    assert ch["assumptions"] == [{"assumption_id": "A2", "label": "회전율 20% 이하", "metric": "turnover_ttm",
                                  "statement": "회전율 20% 이하 가정", "previous": "WEAKENED", "current": "BROKEN",
                                  "note": "최근 4개 분기 회전율로 재어 반증 조건 충족", "direction": "worse"}]


def test_change_is_computed_by_matching_assumptions_when_the_brief_has_no_record():
    prev = P.summarize(run_doc("p", "Akre", rec="REVIEW", assumptions=[
        asm("A1", "종목 수 15~25개"), asm("A2", "회전율 20% 이하", "turnover_ttm", "<=", 0.2, None),
        asm("A3", "옵션 미사용", "option_rows", "==", 0, None), asm("A4", "징계 없음", "adv_disclosures", "==", 0, None)],
        statuses={"A1": "BROKEN", "A2": "WEAKENED", "A3": "UNVERIFIABLE", "A4": "HOLDS"}))
    # 번호가 바뀌어도 같은 이름 → 같은 기준 → 같은 번호·지표 순으로 짝짓는다
    cur = P.summarize(run_doc("c", "Akre", rec="WATCH", assumptions=[
        asm("A2", "종목 수 15~25개"), asm("A1", "회전율 연 20% 이하", "turnover_ttm", "<=", 0.2, None),
        asm("A3", "옵션 0건", "option_rows", "==", 0, None), asm("A4", "징계·분쟁 없음", "adv_disclosures", "==", 0, None)],
        statuses={"A2": "WEAKENED", "A1": "HOLDS", "A3": "BROKEN", "A4": "UNVERIFIABLE"}))
    ch = P.compare_reviews(cur, prev)
    got = {(i["label"], i["previous"], i["current"], i["direction"]) for i in ch["assumptions"]}
    assert got == {("종목 수 15~25개", "BROKEN", "WEAKENED", "better"), ("회전율 연 20% 이하", "WEAKENED", "HOLDS", "better"),
                   ("옵션 0건", "UNVERIFIABLE", "BROKEN", "worse"), ("징계·분쟁 없음", "HOLDS", "UNVERIFIABLE", "changed")}
    assert ch["assumptions"][0]["direction"] == "worse"  # 나빠진 것이 먼저
    assert ch["basis"] == "computed" and (ch["worse"], ch["better"], ch["other"]) == (1, 2, 1)
    assert ch["recommendation"] == {"previous": "REVIEW", "current": "WATCH", "changed": True, "direction": "better"}
    assert ch["direction"] == "better"  # 권고가 바뀌면 권고의 방향을 따른다


def test_status_direction_rules():
    assert P.status_direction("HOLDS", "WEAKENED") == "worse"
    assert P.status_direction("BROKEN", "WEAKENED") == "better"
    assert P.status_direction("UNVERIFIABLE", "WEAKENED") == "worse"  # 새로 약화로 판정됨
    assert P.status_direction("UNVERIFIABLE", "HOLDS") == "changed"
    assert P.status_direction("BROKEN", "UNVERIFIABLE") == "changed"


def test_first_review_and_unchanged_review():
    one = P.summarize(run_doc("a", "Akre"))
    assert P.compare_reviews(one, None)["direction"] == "first"
    same = P.compare_reviews(P.summarize(run_doc("b", "Akre")), one)
    assert same["direction"] == "same" and not same["changed"] and same["basis"] == "computed"


def test_default_sort_is_severity_then_change(tmp_path):
    runs = tmp_path / "runs"
    write(runs, run_doc("m1", "Maintain Co", cik=1, rec="MAINTAIN"))
    write(runs, run_doc("w1", "Watch Two", cik=2, rec="WATCH", statuses={"A1": "BROKEN", "A2": "HOLDS"}))
    write(runs, run_doc("w2", "Watch One", cik=3, rec="WATCH", statuses={"A1": "BROKEN", "A2": "HOLDS"}))
    write(runs, run_doc("w2-old", "Watch One", cik=3, created="2026-11-01T00:00:00+00:00", rec="WATCH"))  # 나빠짐
    write(runs, run_doc("r1", "Review Co", cik=4, rec="REVIEW"))
    assert [r["manager"] for r in P.build_rows([runs])] == ["Review Co", "Watch One", "Watch Two", "Maintain Co"]


def test_top_signal_prefers_one_that_survived_the_red_team(tmp_path):
    runs = tmp_path / "runs"
    write(runs, run_doc("a", "Akre"))
    latest = P.build_rows([runs])[0]["latest"]
    assert latest["top_signal"]["headline"] == "회전율 기준 초과" and latest["signals_total"] == 2


# ---------------------------------------------------------------- 13F 기한·신선도
def f13(period, filed, form="13F-HR", cik=1):
    return Filing13F(cik=cik, form=form, accession=f"{form}-{period}-{filed}", filing_date=filed, period=period)


def test_filing_schedule_is_45_days_after_quarter_end_on_a_business_day():
    assert P.filing_schedule(date(2026, 11, 11)) == {"period": "2026-09-30", "deadline": "2026-11-16", "days_left": 5,
                                                    "quarter_closed": True}
    assert P.filing_schedule(date(2026, 11, 16))["days_left"] == 0
    # 2026-12-31 + 45일 = 2027-02-14(일) → 2/15(월, 연방 공휴일) → 2/16(화)
    assert P.filing_schedule(date(2026, 11, 17))["deadline"] == "2027-02-16"
    assert P.filing_schedule(date(2026, 11, 17))["period"] == "2026-12-31"


def test_filing_state_latest_new_quarters_next_due_and_overdue():
    today = date(2026, 11, 11)
    filings = [f13("2026-06-30", "2026-08-14"), f13("2026-06-30", "2026-09-01", "13F-HR/A"),
               f13("2026-03-31", "2026-05-15"), f13("2025-12-31", "2026-02-13")]
    st = P.filing_state(filings, today)
    assert (st["latest_period"], st["latest_filed"], st["latest_form"]) == ("2026-06-30", "2026-08-14", "13F-HR")
    assert st["next_due"] == {"period": "2026-09-30", "deadline": "2026-11-16", "days_left": 5} and st["overdue"] is None
    fr = P.with_review(st, "2025-12-31")
    assert fr["new_filing"] and fr["newer_periods"] == ["2026-06-30", "2026-03-31"] and "periods" not in fr
    assert not P.with_review(st, "2026-06-30")["new_filing"]
    # 이미 낸 분기는 건너뛴다: 다음 기한은 그다음 분기
    done = P.filing_state(filings + [f13("2026-09-30", "2026-11-05")], today)
    assert done["next_due"]["period"] == "2026-12-31" and done["latest_period"] == "2026-09-30"
    # 기한(2026-08-14)이 지났는데 2분기 보유내역이 없다
    late = P.filing_state(filings[2:], today)
    assert late["overdue"] == {"period": "2026-06-30", "deadline": "2026-08-14", "days_past": 89}
    # 13F-NT(다른 운용사가 보고)도 제출로 본다
    assert P.filing_state(filings[2:] + [f13("2026-06-30", "2026-08-10", "13F-NT")], today)["overdue"] is None
    assert P.filing_state([], today)["latest_period"] is None


def test_freshness_is_cached_for_an_hour(monkeypatch):
    calls = []

    def fake_state(cik, today, *, stored_only=False):
        calls.append(stored_only)
        return {**P.filing_state([f13("2026-09-30", "2026-11-05", cik=cik)], date(2026, 11, 11)), "status": "ok",
                "source": "sec", "checked_at": "2026-11-11T00:00:00+00:00"}

    monkeypatch.setattr(P, "_sec_state", fake_state)

    async def go():
        a = await P.freshness(7, False, "2026-06-30", fixture_dir="x", budget_s=2)
        b = await P.freshness(7, False, "2026-09-30", fixture_dir="x", budget_s=2)
        return a, b

    a, b = asyncio.run(go())
    assert calls == [False]  # 두 번째는 저장해 둔 값
    assert a["new_filing"] and a["newer_periods"] == ["2026-09-30"] and not b["new_filing"]
    assert P.cached_state((False, 7))["status"] == "ok"
    P._FRESH[(False, 7)]["at"] -= P.FRESH_TTL_S + 1  # 한 시간이 지나면 다시 묻는다
    asyncio.run(P.freshness(7, False, None, fixture_dir="x", budget_s=2))
    assert calls == [False, False]


def test_freshness_answers_from_the_stored_list_when_edgar_is_slow(monkeypatch):
    def slow_state(cik, today, *, stored_only=False):
        if not stored_only:
            time.sleep(0.5)
            return {**P.filing_state([f13("2026-09-30", "2026-11-05")]), "status": "ok", "source": "sec", "checked_at": "t"}
        return {**P.filing_state([f13("2026-06-30", "2026-08-14")]), "status": "stale", "source": "sec", "checked_at": "s"}

    monkeypatch.setattr(P, "_sec_state", slow_state)

    async def go():
        out = await P.freshness(8, False, "2026-06-30", fixture_dir="x", budget_s=0.05)
        await asyncio.sleep(0.7)  # 늦게 온 응답은 저장해 두었다가 다음에 쓴다
        return out

    out = asyncio.run(go())
    assert out["status"] == "stale" and out["latest_period"] == "2026-06-30" and not out["new_filing"]
    assert P.cached_state((False, 8))["latest_period"] == "2026-09-30"


def test_sec_state_falls_back_to_the_stored_copy_and_reports_unavailable(monkeypatch, tmp_path):
    from diligent.sec_client import SecAccessError

    class Down:
        offline = False

        def get(self, url, **_):
            raise SecAccessError("down")

    monkeypatch.setattr(P, "_CLIENTS", {"live": Down(), "offline": Down()})
    assert P._sec_state(1112520, date(2026, 11, 11))["status"] == "unavailable"


# ---------------------------------------------------------------- API
@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.chdir(ROOT)
    monkeypatch.delenv("DILIGENT_PUBLIC_PORT", raising=False)
    runs = tmp_path / "runs"
    monkeypatch.setattr(server, "RUNS", runs)
    monkeypatch.setattr(server, "DEMO_RUNS", tmp_path / "none")
    write(runs, run_doc("r1", "Akre Capital Management", created="2026-11-10T00:00:00+00:00", rec="REVIEW"))
    write(runs, run_doc("r2", "Akre Capital Management", rec="WATCH", statuses={"A1": "HOLDS", "A2": "WEAKENED"}))
    write(runs, run_doc("s1", "Sample Value Partners", cik=9990001, synthetic=True, rec="REVIEW"))
    return TestClient(server.app)


def test_portfolio_endpoint_lists_managers_without_calling_edgar(client, monkeypatch):
    monkeypatch.setattr(P, "_sec_state", lambda *a, **k: pytest.fail("EDGAR 를 부르면 안 된다"))
    d = client.get("/api/portfolio").json()
    assert [m["manager"] for m in d["managers"]] == ["Sample Value Partners", "Akre Capital Management"]
    akre = d["managers"][1]
    assert akre["key"] == "sec:cik:1112520" and akre["reviews"] == 2 and akre["freshness"] is None
    assert akre["change"]["direction"] == "better" and akre["previous"]["run_id"] == "r1"
    assert not any(k.startswith("_") for k in akre)
    assert d["summary"]["managers"] == 1 and d["summary"]["synthetic"] == 1
    assert d["batch"]["allowed"] is True and d["schedule"]["deadline"]


def test_portfolio_carries_cached_freshness(client):
    P._remember((False, 1112520), {**P.filing_state([f13("2026-09-30", "2026-11-05")]), "status": "ok",
                                   "source": "sec", "checked_at": "t"})
    akre = next(m for m in client.get("/api/portfolio").json()["managers"] if m["cik"] == 1112520)
    assert akre["freshness"]["new_filing"] is True and akre["freshness"]["reviewed_period"] == "2026-06-30"


def test_freshness_endpoint_only_for_reviewed_managers(client):
    assert client.get("/api/portfolio/freshness", params={"cik": 123}).status_code == 404
    r = client.get("/api/portfolio/freshness", params={"cik": 9990001, "synthetic": True})  # 가상 데이터는 네트워크 없이
    assert r.status_code == 200 and r.json()["source"] == "fixture" and r.json()["latest_period"]


def test_public_port_reports_batch_as_not_allowed(client, monkeypatch):
    monkeypatch.setenv("DILIGENT_PUBLIC_PORT", "80")
    monkeypatch.setenv("DILIGENT_ORIGIN_SECRET", SECRET)
    d = client.get("/api/portfolio", headers={"x-origin-secret": SECRET}).json()
    assert d["batch"]["allowed"] is False and "공개 시연" in d["batch"]["reason"]
