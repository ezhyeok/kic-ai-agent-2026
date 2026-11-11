"""펀드 모드 점검이 다른 화면·기능과 만나는 곳: 운용사 현황(펀드 행, N-PORT 신선도), 일괄 다시 점검, 운용사 추천 목록, 내려받기.

모델·네트워크를 부르지 않는다(가상 펀드 데이터 tests/fixtures/dev_fund, 가짜 SEC 클라이언트, 가짜 실행기)."""

import asyncio
import json
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from diligent import batch as B
from diligent import portfolio as P
from diligent import search as S
from diligent import server
from diligent.fund_review import FundInvestigation
from diligent.fund_source import series_key

from test_portfolio import run_doc, write  # 같은 tests 폴더의 실행 문서 만들기 도우미

ROOT = Path(__file__).resolve().parent.parent
FUND_FIXTURE = ROOT / "tests/fixtures/dev_fund"
ARKK, SINV = "S000042977", "S000999501"
FUND_ASSUMPTION = {"id": "A1", "label": "주식 비중 65% 이상", "statement": "자산의 65% 이상을 주식에 투자한다.",
                   "metric": "fund_equity_share", "operator": ">=", "threshold": 0.65, "threshold_high": None,
                   "importance": 4, "evidence_needed": "N-PORT 자산 구성",
                   "falsifier": "N-PORT 주식 비중이 65% 아래로 내려간다.", "falsifiable_by": "public_data"}


def fund_doc(run_id, *, series=ARKK, label="ARK Innovation ETF(ARKK)", ticker="ARKK", synthetic=False,
             created="2026-11-11T00:00:00+00:00", period_new="2026-07-31", thesis_kind="prospectus", assumptions=None, rec="MAINTAIN"):
    doc = run_doc(run_id, label, cik=series_key(series), created=created, synthetic=synthetic, period_new=period_new,
                  assumptions=assumptions, rec=rec)
    r = doc["result"]
    r["input"].update(mode="fund", thesis="Investment Objective: … Principal Investment Strategies: …",
                      fund={"query": ticker, "label": label, "series_id": series, "name": label.split("(")[0],
                            "registrant_name": "Sample Trust", "registrant_cik": 1579982, "class_id": "C000133121",
                            "ticker": ticker},
                      thesis_source={"kind": thesis_kind, "form": "497K", "filing_date": "2025-11-28"})
    r["focus"].update(series_id=series, mode="fund", crd=169525)
    return doc


@pytest.fixture(autouse=True)
def _clear_caches():
    P._FRESH.clear()
    P._SUMMARIES.clear()
    P._PERIOD_BY_ACC.clear()
    yield
    P._FRESH.clear()


# ---------------------------------------------------------------- 운용사 현황: 펀드 행
def test_fund_runs_get_their_own_row_and_never_merge_with_a_manager_of_the_same_number(tmp_path):
    runs = tmp_path / "runs"
    write(runs, run_doc("m1", "Some Manager LLC", cik=42977))  # 우연히 시리즈 번호와 같은 CIK 를 가진 운용사
    write(runs, fund_doc("f1", created="2026-11-10T00:00:00+00:00"))
    write(runs, fund_doc("f2"))
    rows = {r["key"]: r for r in P.build_rows([runs])}
    assert sorted(rows) == ["sec:cik:42977", f"sec:fund:{ARKK}"]
    fund = rows[f"sec:fund:{ARKK}"]
    assert fund["mode"] == "fund" and fund["series_id"] == ARKK and fund["cik"] is None and fund["reviews"] == 2
    assert fund["fund"]["ticker"] == "ARKK" and fund["latest"]["run_id"] == "f2" and fund["previous"]["run_id"] == "f1"
    assert rows["sec:cik:42977"]["mode"] == "manager" and rows["sec:cik:42977"]["reviews"] == 1
    summary = P.build_portfolio([runs], today=date(2026, 11, 11))["summary"]
    assert (summary["managers"], summary["funds"], summary["total"]) == (1, 1, 2)


def test_fund_filing_state_uses_the_quarter_end_plus_60_days_public_rule():
    today = date(2026, 11, 11)
    st = P.fund_filing_state({"2026-07-31": "2026-09-22", "2026-04-30": "2026-06-25"}, today)
    assert st["kind"] == "nport" and "60일" in st["rule"] and st["latest_period"] == "2026-07-31"
    assert st["latest_filed"] == "2026-09-22" and st["overdue"] is None
    assert st["next_due"] == {"period": "2026-10-31", "deadline": "2026-12-30", "days_left": 49}
    # 2026-09-30 + 60일 = 11/29(일) → 다음 영업일 11/30
    assert P.fund_filing_state({"2026-06-30": "2026-08-27"}, today)["next_due"]["deadline"] == "2026-11-30"
    late = P.fund_filing_state({"2026-04-30": "2026-06-25"}, today)  # 7월말 분기의 공개 기한(9/29)이 지났다
    assert late["overdue"] == {"period": "2026-07-31", "deadline": "2026-09-29", "days_past": 43}
    assert late["next_due"]["period"] == "2026-10-31"
    fr = P.with_review(st, "2026-04-30")
    assert fr["new_filing"] and fr["newer_periods"] == ["2026-07-31"] and not P.with_review(st, "2026-07-31")["new_filing"]
    assert P.fund_filing_state({}, today)["latest_period"] is None


ATOM = """<?xml version="1.0" encoding="ISO-8859-1" ?>
<feed xmlns="http://www.w3.org/2005/Atom">{entries}</feed>"""
ENTRY = """<entry><content type="text/xml"><accession-number>{acc}</accession-number><filing-date>{filed}</filing-date>
<filing-href>https://www.sec.gov/Archives/edgar/data/1579982/{nodash}/{acc}-index.htm</filing-href>
<filing-type>{form}</filing-type></content><updated>{filed}T16:00:00-04:00</updated></entry>"""
INDEX = '<div class="infoHead">Period of Report</div>\n<div class="info">{period}</div>'


class FakeSec:
    """SecClient 자리: 공시 목록(atom)과 공시 색인 쪽을 돌려주고 받은 주소를 적어 둔다."""

    def __init__(self, filings, offline=False):
        self.offline, self.urls = offline, []
        self.pages = {}
        entries = ""
        for acc, form, filed, period in filings:
            entries += ENTRY.format(acc=acc, nodash=acc.replace("-", ""), filed=filed, form=form)
            self.pages[f"{acc}-index.htm"] = INDEX.format(period=period)
        self.feed = ATOM.format(entries=entries)

    def get(self, url, refresh=False):
        self.urls.append(url)
        text = self.feed if "browse-edgar" in url else next(v for k, v in self.pages.items() if url.endswith(k))
        return type("F", (), {"text": text, "from_cache": False, "fetched_at": "2026-11-11T00:00:00+00:00"})()


def test_fund_sec_state_reads_report_periods_from_the_filing_index_not_the_holdings(monkeypatch):
    sec = FakeSec([("0000940400-26-037955", "NPORT-P", "2026-09-22", "2026-07-31"),
                   ("0000940400-26-020001", "NPORT-P/A", "2026-08-01", "2026-04-30"),  # 정정은 새 분기가 아니다
                   ("0000940400-26-025000", "NPORT-P", "2026-06-25", "2026-04-30"),
                   ("0000940400-26-010000", "NPORT-P", "2026-03-27", "2026-01-30")])
    monkeypatch.setattr(P, "_CLIENTS", {"live": sec, "offline": sec})
    st = P._fund_sec_state(ARKK, date(2026, 11, 11), reviewed="2026-04-30")
    assert st["status"] == "ok" and st["source"] == "sec" and st["latest_period"] == "2026-07-31"
    assert st["periods"] == ["2026-07-31", "2026-04-30"]  # 지난 점검의 분기까지 오면 더 오래된 공시는 읽지 않는다
    assert not any("primary_doc" in u for u in sec.urls) and not any("010000" in u for u in sec.urls)
    assert P.with_review(st, "2026-04-30")["newer_periods"] == ["2026-07-31"]


def test_fund_freshness_is_cached_and_falls_back_to_unavailable_with_a_neutral_kind(monkeypatch):
    class Down:
        offline = False

        def get(self, url, **_):
            raise OSError("down")

    monkeypatch.setattr(P, "_CLIENTS", {"live": Down(), "offline": Down()})
    st = P._fund_sec_state(ARKK, date(2026, 11, 11))
    assert st["status"] == "unavailable" and st["kind"] == "nport" and "60일" in st["rule"]
    out = asyncio.run(P.fund_freshness(SINV, True, "2026-03-31", fixture_dir=FUND_FIXTURE, budget_s=5,
                                       today=date(2026, 11, 11)))
    assert out["source"] == "fixture" and out["latest_period"] == "2026-06-30" and out["newer_periods"] == ["2026-06-30"]
    assert out["next_due"] == {"period": "2026-09-30", "deadline": "2026-11-30", "days_left": 19}
    assert P.cached_state(P.fund_key(True, SINV))["latest_period"] == "2026-06-30"


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.chdir(ROOT)
    for k in ("DILIGENT_PUBLIC_PORT", "DILIGENT_ALLOW_PUBLIC_BATCH", "DILIGENT_MAX_ACTIVE_RUNS"):
        monkeypatch.delenv(k, raising=False)
    runs = tmp_path / "runs"
    monkeypatch.setattr(server, "RUNS", runs)
    monkeypatch.setattr(server, "DEMO_RUNS", tmp_path / "none")
    monkeypatch.setattr(server, "FUND_FIXTURE_DIR", str(FUND_FIXTURE))
    monkeypatch.setattr(server, "_BATCH_QUEUES", {})
    write(runs, run_doc("m1", "Akre Capital Management", rec="REVIEW"))
    write(runs, fund_doc("f1", series=SINV, label="Sample Innovation ETF(SINV)", ticker="SINV", synthetic=True,
                         period_new="2026-03-31", assumptions=[FUND_ASSUMPTION]))
    write(runs, fund_doc("f2"))
    return runs


def test_portfolio_api_counts_managers_and_funds_apart_and_serves_nport_freshness(api, monkeypatch):
    monkeypatch.setattr(P, "_sec_state", lambda *a, **k: pytest.fail("운용사 현황은 EDGAR 를 부르지 않는다"))
    c = TestClient(server.app)
    d = c.get("/api/portfolio").json()
    assert (d["summary"]["managers"], d["summary"]["funds"], d["summary"]["synthetic"]) == (1, 1, 1)
    fund = next(m for m in d["managers"] if m["key"] == f"sec:fund:{ARKK}")
    assert fund["mode"] == "fund" and fund["cik"] is None and fund["freshness"] is None  # 화면이 따로 묻는다
    r = c.get("/api/portfolio/freshness", params={"series": SINV, "synthetic": True})
    assert r.status_code == 200
    body = r.json()
    assert body["kind"] == "nport" and body["source"] == "fixture" and body["new_filing"] is True
    assert body["reviewed_period"] == "2026-03-31" and body["newer_periods"] == ["2026-06-30"] and body["next_due"]
    assert c.get("/api/portfolio/freshness", params={"series": "S000000001"}).status_code == 404
    assert c.get("/api/portfolio/freshness", params={"series": "42977"}).status_code == 400
    assert c.get("/api/portfolio/freshness").status_code == 400
    # 시리즈 번호를 CIK 로 물어도 펀드 행이 13F 로 잡히지 않는다
    assert c.get("/api/portfolio/freshness", params={"cik": 42977}).status_code == 404
    again = next(m for m in c.get("/api/portfolio").json()["managers"] if m["key"] == f"fixture:fund:{SINV}")
    assert again["freshness"]["kind"] == "nport"  # 한 시간 저장해 둔 값이 표에 실린다


# ---------------------------------------------------------------- 일괄 다시 점검: 펀드는 펀드 모드로
def test_batch_re_reviews_a_fund_in_fund_mode_with_the_current_prospectus(tmp_path, monkeypatch):
    from diligent import run as run_mod

    monkeypatch.delenv("DILIGENT_FAKE_BATCH", raising=False)
    runs = tmp_path / "runs"
    write(runs, fund_doc("prev", series=SINV, label="Sample Innovation ETF(SINV)", ticker="SINV", synthetic=True,
                         period_new="2026-03-31", assumptions=[FUND_ASSUMPTION]))
    seen, active = {}, {}

    async def fake_execute(inv, backend, rec, out_dir, run_id=None):
        seen.update(cls=type(inv), series=inv.target_series_id, thesis=inv.thesis, kind=inv.assumptions_source,
                    assumptions=[a["id"] for a in inv.assumptions], meta=dict(rec.meta), active=list(active),
                    source=(inv.thesis_source or {}).get("kind"))
        return {"status": "completed", "brief": {"overall": {"recommendation": "WATCH"}}}

    monkeypatch.setattr(run_mod, "execute", fake_execute)
    runner = B.make_runner(active=active, runs_dir=lambda: runs, demo_dir=lambda: tmp_path / "none",
                           fixture_dir=ROOT / "tests/fixtures/dev_manager", fund_fixture_dir=FUND_FIXTURE,
                           backend_factory=lambda: object())
    started = []
    out = asyncio.run(runner({"from_run": "prev"}, lambda *a: started.append(a)))
    assert out["status"] == "completed" and out["recommendation"] == "WATCH" and active == {}
    assert seen["cls"] is FundInvestigation and seen["series"] == SINV and seen["active"] == [out["run_id"]]
    assert seen["source"] == "prospectus" and "Investment Objective" in seen["thesis"]  # 지금의 투자설명서를 다시 읽었다
    assert seen["assumptions"] == ["A1"] and seen["kind"] == {"kind": "confirmed", "from_run": "prev"}
    assert seen["meta"]["mode"] == "fund" and seen["meta"]["fund"]["series_id"] == SINV
    assert started == [(out["run_id"], "confirmed", None)]


def test_batch_fund_seed_and_failure_messages(tmp_path, monkeypatch):
    monkeypatch.delenv("DILIGENT_FAKE_BATCH", raising=False)
    runs = tmp_path / "runs"
    write(runs, fund_doc("gone", series="S000000001", label="없는 펀드", synthetic=True))
    rows = P.build_rows([runs])
    assert B.job_seed(rows[0])["target"] == "fund"
    runner = B.make_runner(active={}, runs_dir=lambda: runs, demo_dir=lambda: tmp_path / "none",
                           fixture_dir="x", fund_fixture_dir=FUND_FIXTURE, backend_factory=lambda: object())
    with pytest.raises(B.BatchInputError, match=B.FUND_PREP_FAILED):
        asyncio.run(runner({"from_run": "gone"}, lambda *a: None))
    doc = fund_doc("nofund")
    doc["result"]["input"]["fund"] = {}
    doc["result"]["focus"].pop("series_id")
    with pytest.raises(B.BatchInputError, match="시리즈 ID"):
        B.review_inputs(doc)
    user = fund_doc("user", thesis_kind="user")  # 담당자가 적은 약속 문구는 그대로 다시 쓴다
    assert B.review_inputs(user)["fund_thesis"] == user["result"]["input"]["thesis"]
    assert B.review_inputs(fund_doc("p"))["fund_thesis"] is None


def test_batch_api_queues_fund_rows_too(api, monkeypatch):
    monkeypatch.setenv("DILIGENT_FAKE_BATCH", "1")
    monkeypatch.setenv("DILIGENT_FAKE_BATCH_SECONDS", "0")
    monkeypatch.setenv("DILIGENT_BATCH_POLL_S", "0.02")
    with TestClient(server.app) as c:
        body = c.post("/api/portfolio/reviews", json={"managers": [f"sec:fund:{ARKK}"]}).json()
        assert body["created"][0]["target"] == "fund" and body["created"][0]["manager"] == "ARK Innovation ETF(ARKK)"
        for _ in range(200):
            jobs = c.get("/api/portfolio/reviews").json()["jobs"]
            if jobs and jobs[0]["status"] == "done":
                break
            asyncio.run(asyncio.sleep(0.02))
        assert jobs[0]["status"] == "done"
        fund = next(m for m in c.get("/api/portfolio").json()["managers"] if m["key"] == f"sec:fund:{ARKK}")
        assert fund["reviews"] == 2 and fund["latest"]["run_id"] == jobs[0]["run_id"]


# ---------------------------------------------------------------- 운용사 추천 목록
def test_manager_suggestions_leave_out_fund_runs(tmp_path, monkeypatch):
    runs = tmp_path / "runs"
    write(runs, run_doc("m1", "Akre Capital Management", rec="REVIEW"))
    write(runs, fund_doc("f1"))
    items = []
    for p in sorted(runs.glob("*.json")):
        r = json.loads(p.read_text(encoding="utf-8"))["result"]
        items.append({"run_id": r["run_id"], "status": r["status"], "manager": r["input"]["manager"],
                      "created_at": r["created_at"], "synthetic": False, "recommendation": "WATCH",
                      "mode": r["input"].get("mode") or "manager"})

    class NoNet:
        def filings(self, cik, network=True):
            return None

        def adv(self, crds):
            return {}

        def cover_total(self, *a):
            return None

    monkeypatch.setattr(S, "_source", lambda: NoNet())
    got = S.suggestions(items, lambda rid: runs / f"{rid}.json")["suggestions"]
    assert [s["manager"] for s in got] == ["Akre Capital Management"]
    items[1].pop("mode")  # 실행 목록에 mode 가 없던 기록도 실행 기록의 focus 로 걸러 낸다
    assert [s["manager"] for s in S.suggestions(items, lambda rid: runs / f"{rid}.json")["suggestions"]] == \
        ["Akre Capital Management"]


# ---------------------------------------------------------------- 내려받기(Word·Excel)
def _fund_export_doc():
    doc = fund_doc("x1", assumptions=[FUND_ASSUMPTION])
    r = doc["result"]
    r["focus"]["period_old"] = "2026-04-30"
    r["evidence"] = [
        {"id": "E1", "type": "quarter_list", "kind": "computed", "title": "N-PORT 공개 공시 이력",
         "data": {"quarters": [{"period": "2026-07-31", "form": "NPORT-P"}]}},
        {"id": "E2", "type": "filing", "kind": "filing", "title": "2026-07-31 기준 N-PORT 보유내역",
         "url": "https://www.sec.gov/Archives/edgar/data/1579982/x/primary_doc.xml",
         "data": {"period": "2026-07-31", "form": "NPORT-P", "filing_date": "2026-09-22"}},
    ]
    r["signals"] = [{"id": "S1", "code": "FUND_NET_OUTFLOW", "title": "2026-07-31 공시 분기 설정·환매 순유출: 직전 분기말 순자산의 −9.4%",
                     "facts": {}},
                    {"id": "S2", "code": "MANDATE_BREACH", "title": "x", "facts": {"rule": "max_position_weight"}}]
    r["brief"]["discarded"] = [{"signal_id": "S1", "reason": "참고"}, {"signal_id": "S2", "reason": "참고"}]
    r["verdicts"] = {"verdicts": [{"signal_id": "S1", "verdict": "UPHOLD", "checks_performed": ["④"]}]}
    r["brief"]["top_signals"] = [{"signal_id": "S1", "headline": "순유출", "redteam": "UPHOLD", "direction": "CONTRADICTS"}]
    r["performance"] = {
        "evidence_id": "E3", "title": "성과와 요인",
        "data": {"fund": {"ticker": "ARKK"}, "benchmark": {"label": "iShares Core S&P 500 ETF(IVV)", "selection": "투자설명서의 비교 지수"},
                 "returns": {"trailing_12m": {"start_month": "2025-07", "end_month": "2026-06", "fund_return_pct": 0.1481,
                                              "benchmark_return_pct": 0.2229, "excess_return_pct": -0.0748, "months_beat": 5,
                                              "months_compared": 12},
                             "window": {"start_month": "2026-05", "end_month": "2026-07", "fund_return_pct": -0.0601,
                                        "benchmark_return_pct": None, "common": {"start_month": "2026-05", "end_month": "2026-06",
                                                                                 "fund_return_pct": 0.0658, "benchmark_return_pct": 0.0426,
                                                                                 "excess_return_pct": 0.0233}},
                             "quarters_beat": 1, "quarters_compared": 3},
                 "drivers": {"top_contributors": [{"issuer": "TEMPUS AI INC", "ticker": "TEM", "sector": "전자·컴퓨터·소프트웨어",
                                                   "weight_old": 0.05, "return_pct": 0.2, "contribution_pp": 0.01}],
                             "top_detractors": [{"issuer": "TESLA INC", "ticker": "TSLA", "sector": "기계·운송장비 제조",
                                                 "weight_old": 0.097, "return_pct": -0.184, "contribution_pp": -0.018}]},
                 "concentration": {"top_n": 10, "top_weight_old": 0.482, "top_contribution_pp": -0.0447, "rest_contribution_pp": 0.0127},
                 "attribution": {"available": False, "reason": "벤치마크 보유 종목 기준일이 달라 계산하지 않음"},
                 "reported_vs_estimate": {"estimated_return_pct": -0.0344, "reported_return_pct": -0.0601}},
        "display": {"names": {"TESLA INC": "Tesla, Inc."}},
        "interpretation": {"summary": "최근 12개월 수익률은 벤치마크보다 7.5%p 낮았다(E3).", "drivers": "Tesla가 끌어내렸다(E3).",
                           "promise_link": "주제 종목 안에서 나온 결과다(E3)."}}
    return doc


def test_fund_runs_export_with_nport_wording_series_ids_and_the_performance_section():
    import io
    import re
    import zipfile

    from diligent import report

    doc = _fund_export_doc()
    v = report.build_view(doc)
    assert v["mode"] == "fund" and v["cik"] is None and v["series_id"] == ARKK and v["registrant_cik"] == 1579982
    assert v["doc_title"] == "펀드 정기 점검 메모" and v["quarters"] == "2026년 4월말 → 7월말"  # 회계 분기말은 달로 적는다
    assert "N-PORT" in v["data_source"] and "13F" not in v["data_source"]
    titles = {e["type"]: (e["kind"], e["title"]) for e in v["evidence"]}
    assert titles["quarter_list"] == ("N-PORT 공시 이력", "N-PORT 공개 공시 이력")
    assert titles["filing"] == ("N-PORT 보유내역", "2026년 7월말 N-PORT 보유내역 (2026-09-22 제출)")
    assert v["top_signals"][0]["checks"] == ["N-PORT의 한계 때문인가"]
    assert v["discarded"][0]["title"].startswith("2026-07-31 공시 분기 설정·환매 순유출")  # FUND_* 는 서버의 한국어 제목
    assert v["discarded"][1]["title"].endswith("· 펀드 기준")
    p = v["performance"]
    assert p["fund"] == "ARKK" and [x["issuer"] for x in p["top"] + p["bottom"]] == ["Tempus AI", "Tesla"]
    assert any("계산하지 않았습니다" in f for f in p["factors"]) and len(p["texts"]) == 3
    for kind in ("docx", "xlsx"):
        data, *_ = report.export(doc, kind)
        z = zipfile.ZipFile(io.BytesIO(data))
        text = re.sub(r"<[^>]+>", " ", " ".join(z.read(n).decode("utf-8", "ignore") for n in z.namelist() if n.endswith(".xml")))
        assert "13F" not in text and "운용사 전체" not in text and "CIK 42977" not in text, kind
        assert "N-PORT" in text and "펀드 정기 점검" in text and "Tempus AI" in text, kind
        assert ("시리즈 ID S000042977" in text) if kind == "docx" else ("S000042977" in text)
    names = zipfile.ZipFile(io.BytesIO(report.export(doc, "xlsx")[0])).read("xl/workbook.xml").decode()
    assert "성과" in names and "성과 요인" in names
