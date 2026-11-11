"""운용사 찾기(diligent/search.py)와 새 점검 화면용 API. 네트워크 없이 가짜 소스로 확인한다."""

import json
import time
import zlib
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from diligent import adv, search, server
from diligent.sec_client import Fetched, SecAccessError, SecClient
from diligent.sources import FixtureSource

HERE = Path(__file__).parent
DEV = HERE / "fixtures" / "dev_manager"


def summary(n, period="2026-06-30", *, notices=0, complete=True, name=None, accession="0000000001-26-000001"):
    return {"name": name, "filings_13f": n, "complete": complete, "notices_13f": notices,
            "latest_period": period if n else None, "latest_filed": "2026-08-14" if n else None,
            "latest_accession": accession if n else None}


def firm(crd, name, sec="801-11111", scope="ACTIVE", other=()):
    return {"crd": crd, "name": name, "sec_number": sec, "scope": scope, "other_names": list(other),
            "has_disclosures": False}


class StubSource:
    """search.SecSearchSource 와 같은 메서드를 가진 가짜 소스. 부른 기록을 calls 에 남긴다."""

    def __init__(self, entities=None, firms=None, filings=None, advs=None, covers=None, delay=0.0, data=None):
        self.ent, self.frm, self.fil = entities or {}, firms or {}, filings or {}
        self.advs, self.covers, self.delay = advs or {}, covers or {}, delay
        self.calls = []
        self.data = data or FixtureSource(DEV)

    def entities(self, q):
        self.calls.append(("entities", q.lower()))
        return self.ent.get(q.lower(), [])

    def firms(self, q):
        self.calls.append(("firms", q.lower()))
        return self.frm.get(q.lower(), [])

    def filings(self, cik, *, network=True):
        self.calls.append(("filings", cik, network))
        if network and self.delay:
            time.sleep(self.delay)
        v = self.fil.get(cik)
        if isinstance(v, Exception):
            raise v
        return v

    def cover_total(self, cik, accession, filing_date):
        return self.covers.get(cik)

    def adv(self, crds):
        return {c: self.advs[c] for c in crds if c in self.advs}


@pytest.fixture(autouse=True)
def fresh():
    search.set_source(None, budget=3.0, profile_wait=8.0)
    yield
    search.set_source(None, budget=3.0, profile_wait=8.0)


DODGE = StubSource(
    entities={"dodge": [{"cik": 2, "name": "DODGE & COX FUNDS"}, {"cik": 3, "name": "DODGE INDUSTRIES INC /DE/"},
                        {"cik": 1, "name": "DODGE & COX"}]},
    firms={"dodge": [firm(10, "DODGE & COX"), firm(11, "DODGE ASSET MANAGEMENT LLC", sec="", scope="ACTIVE")]},
    filings={1: summary(52, name="DODGE & COX"), 2: summary(0), 3: summary(0)},
    advs={10: {"aum_usd": 400_000_000_000, "adv_filing_date": "2026-03-27", "file_date": "2026-11-02", "accounts": 900,
               "employees": 400}},
    covers={1: 250_000_000_000.0},
)


# ---------------------------------------------------------------- 이름 정규화
@pytest.mark.parametrize("a, b", [
    ("AKRE CAPITAL MANAGEMENT LLC", "AKRE CAPITAL MANAGEMENT, LLC"),
    ("DAVIS SELECTED ADVISERS", "DAVIS SELECTED ADVISERS, L.P."),
    ("WEITZ INVESTMENT MANAGEMENT, INC.", "Weitz Investment Management Inc"),
    ("BERKSHIRE ASSET MANAGEMENT LLC/PA", "Berkshire Asset Management, LLC"),
    ("Dodge and Cox", "DODGE & COX"),
    ("KKR & CO L P DEL", "KKR & Co. L.P."),
    ("POLEN CAPITAL ADVISORS", "Polen Capital Advisers LLC"),
])
def test_names_that_mean_the_same_firm_normalize_equal(a, b):
    assert search.Name(a).core == search.Name(b).core


def test_different_firms_stay_apart():
    assert search.Name("DODGE & COX FUNDS").core != search.Name("DODGE & COX").core
    assert search.Name("T. ROWE PRICE ASSOCIATES, INC.").core == "T ROWE PRICE ASSOCIATES"  # 한 글자 머리글자는 그대로


def test_match_levels():
    akre = [search.Name("AKRE CAPITAL MANAGEMENT LLC")]
    assert search.match_level(akre, search.Name("akre capital management llc")) == 0
    assert search.match_level(akre, search.Name("akre")) == 1  # 낱말 단위 앞부분
    assert search.match_level(akre, search.Name("akre cap")) == 2  # 글자 단위 앞부분(치는 중)
    assert search.match_level([search.Name("WEITZEL FINANCIAL SERVICES")], search.Name("weitz")) == 2
    assert search.match_level(akre, search.Name("capital akre")) == 3
    assert search.match_level([search.Name("ACADIA REALTY TRUST (AKR)")], search.Name("akr")) == search.MATCH_OTHER


def test_summarize_13f_counts_original_holdings_reports():
    sub = {"name": "AKRE CAPITAL MANAGEMENT LLC",
           "filings": {"recent": {"form": ["13F-HR", "13F-HR/A", "4", "13F-HR", "13F-NT"],
                                  "reportDate": ["2026-06-30", "2026-03-31", "", "2026-03-31", "2025-12-31"],
                                  "filingDate": ["2026-08-14", "2026-06-01", "2026-05-20", "2026-05-14", "2026-02-10"],
                                  "accessionNumber": ["a1", "a2", "a3", "a4", "a5"]},
                       "files": [{"name": "older.json"}]}}
    s = search.summarize_13f(sub)
    assert s["filings_13f"] == 2 and s["notices_13f"] == 1 and s["complete"] is False
    assert (s["latest_period"], s["latest_filed"], s["latest_accession"]) == ("2026-06-30", "2026-08-14", "a1")


def test_status_and_registration_words():
    today = date(2026, 11, 11)
    assert search.expected_period(today) == "2026-06-30"  # 3분기 13F 기한(2026-11-16)이 아직 오지 않음
    assert search.status_of(summary(10, "2026-06-30"), today) == "ready"
    assert search.status_of(summary(10, "2019-12-31"), today) == "stale"
    assert search.status_of(summary(0, notices=3), today) == "notice_only"
    assert search.status_of(summary(0), today) == "no_13f"
    assert [search.registration(*a) for a in [("ACTIVE", "801-1"), ("ACTIVE", "802-1"), ("ACTIVE", ""), ("INACTIVE", "801-1"), ("", "")]] \
        == ["sec", "era", "state", "inactive", None]


# ---------------------------------------------------------------- 합치기와 순서
def test_merge_puts_13f_filer_first_and_links_iapd_by_name():
    search.set_source(DODGE)
    r = search.search("dodge")
    first = r["candidates"][0]
    assert (first["cik"], first["crd"], first["status"], first["selectable"]) == (1, 10, "ready", True)
    assert first["registration"] == "sec" and first["filings_13f"] == 52 and first["latest_13f_period"] == "2026-06-30"
    assert first["aum_usd"] == 400_000_000_000 and first["aum_date"] == "2026-03-27" and first["value_13f_usd"] == 250e9
    rest = r["candidates"][1:]
    assert {c["cik"] for c in rest} == {2, 3}
    assert all(c["status"] == "no_13f" and not c["selectable"] for c in rest)
    # 주 등록 자문사(SEC 번호 없음)는 EDGAR 법인이 없으면 후보에 넣지 않는다
    assert all(c["crd"] != 11 for c in r["candidates"])
    assert r["pending"] is False and r["sources"] == {"edgar": "ok", "iapd": "ok"}


def test_adviser_missing_from_edgar_results_is_found_by_its_iapd_name():
    src = StubSource(
        entities={"akr": [{"cik": 9, "name": "Akram Omar"}, {"cik": 8, "name": "ACADIA REALTY TRUST (AKR)"}],
                  "akre capital management": [{"cik": 1112520, "name": "AKRE CAPITAL MANAGEMENT LLC"}]},
        firms={"akr": [firm(5, "AKRAM M. OMARI, CPA", sec=""), firm(109242, "AKRE CAPITAL MANAGEMENT, LLC")]},
        filings={1112520: summary(103), 9: summary(0), 8: summary(0)},
    )
    search.set_source(src)
    r = search.search("akr")
    first = r["candidates"][0]
    assert (first["cik"], first["crd"], first["status"]) == (1112520, 109242, "ready")
    assert ("entities", "akre capital management") in src.calls
    names = [c["name"] for c in r["candidates"]]
    assert "ACADIA REALTY TRUST" in names  # 끝의 종목 기호는 뗀다
    assert all(c["crd"] != 5 for c in r["candidates"])


def test_exact_and_prefix_matches_rank_higher_among_filers():
    src = StubSource(
        entities={"polen capital management": [{"cik": 2, "name": "GLOBAL POLEN CAPITAL MANAGEMENT PARTNERS"},
                                               {"cik": 1, "name": "POLEN CAPITAL MANAGEMENT LLC"}]},
        filings={1: summary(40), 2: summary(90)},
    )
    search.set_source(src)
    r = search.search("polen capital management")
    assert [c["cik"] for c in r["candidates"]] == [1, 2]
    assert [c["match"] for c in r["candidates"]] == [0, 3]  # 정확 / 낱말마다 앞부분


def test_former_name_never_links_an_adviser_to_a_person_and_whole_words_rank_first():
    """IAPD 의 이전 이름 'WEITZ WALLACE R & CO' 가 EDGAR 의 개인 'WEITZ WALLACE R' 과 법인 형태만 다르다(실제 사례)."""
    src = StubSource(
        entities={"weitz": [{"cik": 1468979, "name": "Weitz Mark"}, {"cik": 911742, "name": "WEITZ WALLACE R"},
                            {"cik": 1257927, "name": "WEITZ FUNDS"}],
                  "weitzel financial services": [{"cik": 1846789, "name": "Weitzel Financial Services, Inc."}],
                  "weitz investment management": [{"cik": 883965, "name": "WEITZ INVESTMENT MANAGEMENT INC"}]},
        firms={"weitz": [firm(27346, "WEITZEL FINANCIAL SERVICES, INC."),
                         firm(105088, "WEITZ INVESTMENT MANAGEMENT, INC.",
                              other=["WALLACE R. WEITZ & COMPANY", "WEITZ WALLACE R & CO"]),
                         firm(116083, "FORTITUDE ADVISORY GROUP L.L.C.", other=["WEITZ FINANCIAL"])]},
        filings={1468979: summary(0), 911742: summary(0), 1257927: summary(0), 1846789: summary(24, "2026-06-30"),
                 883965: summary(90, "2026-06-30")},
    )
    search.set_source(src)
    cands = search.search("weitz")["candidates"]
    first = cands[0]
    assert (first["cik"], first["crd"], first["status"], first["match"]) == (883965, 105088, "ready", 1)
    assert cands[1]["cik"] == 1846789 and cands[1]["match"] == 2  # WEITZEL: 글자 단위 앞부분이라 뒤로
    person = next(c for c in cands if c["cik"] == 911742)
    assert person["crd"] is None and person["status"] == "no_13f"
    # 다른 이름으로만 걸린 자문사는 따로 EDGAR 를 찾지도, 후보로 보여 주지도 않는다
    assert ("entities", "fortitude advisory group") not in src.calls
    assert all(c["crd"] != 116083 for c in cands)


def test_statuses_for_notice_only_stale_iapd_only_and_unreachable():
    src = StubSource(
        entities={"sample": [{"cik": 1, "name": "SAMPLE NOTICE LLC"}, {"cik": 2, "name": "SAMPLE OLD LLC"},
                             {"cik": 3, "name": "SAMPLE DOWN LLC"}, {"cik": 4, "name": "SAMPLE GONE LLC"}]},
        firms={"sample": [firm(77, "SAMPLE ADVISERS, LLC")]},
        filings={1: summary(0, notices=4), 2: summary(30, "2018-12-31"), 3: SecAccessError("timeout"),
                 4: SecAccessError("SEC에 해당 자료가 없음(404): x")},
    )
    search.set_source(src)
    by = {c["key"]: c for c in search.search("sample")["candidates"]}
    assert by["cik:1"]["status"] == "notice_only" and not by["cik:1"]["selectable"]
    assert by["cik:2"]["status"] == "stale" and by["cik:2"]["selectable"]
    assert by["cik:3"]["status"] == "unverified" and by["cik:3"]["selectable"]
    assert by["cik:4"]["status"] == "no_13f"
    assert by["crd:77"]["status"] == "no_edgar" and not by["crd:77"]["selectable"] and by["crd:77"]["cik"] is None
    order = [c["key"] for c in search.search("sample")["candidates"]]
    assert order.index("cik:2") < order.index("cik:1") and order.index("cik:3") < order.index("crd:77")


# ---------------------------------------------------------------- 입력 검사, 기억, 시간 한도, 요청 한도
def test_query_length_rules_and_non_english_queries():
    search.set_source(DODGE)
    with pytest.raises(search.SearchError) as e:
        search.search(" a ")
    assert e.value.status == 400 and "두 글자" in e.value.message
    with pytest.raises(search.SearchError) as e:
        search.search("x" * 61)
    assert e.value.status == 400
    r = search.search("아크레 캐피탈")
    assert r["notice"] == "english" and r["candidates"] == []


def test_repeated_query_is_served_from_memory():
    src = StubSource(entities=DODGE.ent, firms=DODGE.frm, filings=DODGE.fil)
    search.set_source(src)
    first = search.search("dodge")
    n = len(src.calls)
    again = search.search("Dodge")  # 대소문자만 다른 같은 검색어
    assert len(src.calls) == n and again["candidates"] == first["candidates"]


def test_time_budget_returns_partial_results_and_finishes_in_background():
    src = StubSource(entities=DODGE.ent, firms=DODGE.frm, filings=DODGE.fil, delay=0.5)
    search.set_source(src, budget=0.15)
    t = time.monotonic()
    r = search.search("dodge")
    assert time.monotonic() - t < 0.45
    assert r["pending"] is True and {c["status"] for c in r["candidates"]} == {"pending"}
    assert not any(c["selectable"] for c in r["candidates"])
    for _ in range(40):  # 확인은 뒤에서 이어 간다
        time.sleep(0.1)
        r = search.search("dodge")
        if not r["pending"]:
            break
    assert r["pending"] is False and r["candidates"][0]["status"] == "ready"


def test_rate_limit_spares_queries_already_in_memory(monkeypatch):
    search.set_source(DODGE)
    search.search("dodge")
    monkeypatch.setattr(search, "SEARCH_LIMIT", search.RateLimit(2, 0.0001))
    search.search("dodge co")
    search.search("dodge cox")
    with pytest.raises(search.SearchError) as e:
        search.search("dodge & cox")
    assert e.value.status == 429
    assert search.search("dodge")["candidates"]  # 기억해 둔 검색어는 한도를 쓰지 않는다


# ---------------------------------------------------------------- 로컬 자료만 읽는 보강
def test_adv_lookup_reads_the_local_monthly_index_and_never_creates_it(tmp_path):
    assert search.adv_lookup(tmp_path, [109242]) == {}
    assert not list(tmp_path.iterdir())  # 색인이 없으면 만들지 않는다
    con = adv._db(SecClient(cache_dir=tmp_path, offline=True))
    cols = ["Organization CRD#", "Primary Business Name", "Latest ADV Filing Date", "5F(2)(c)", "5F(2)(f)", "5A", "5B(1)"]
    with con:
        for fid, day, raum in ((1, "2026-06-01", "100"), (2, "2026-11-02", "11821915481")):
            con.execute("INSERT INTO files (id, url, usable, file_date, date_basis, fetched_at, columns) VALUES (?,?,?,?,?,?,?)",
                        (fid, f"https://x/{fid}", 1, day, "파일 이름", "2026-11-10T00:00:00+00:00", json.dumps(cols)))
            row = ["109242", "AKRE CAPITAL MANAGEMENT, LLC", "2026-06-04", raum, "123", "45", "12"]
            con.execute("INSERT INTO firms (crd, file, data) VALUES (?,?,?)", (109242, fid, zlib.compress(json.dumps(row).encode())))
    con.close()
    got = search.adv_lookup(tmp_path, [109242, 1])
    assert set(got) == {109242}
    a = got[109242]
    assert (a["aum_usd"], a["accounts"], a["employees"], a["employees_investment"]) == (11821915481, 123, 45, 12)
    assert (a["adv_filing_date"], a["file_date"]) == ("2026-06-04", "2026-11-02")


def test_cover_total_is_read_only_from_the_disk_cache(tmp_path):
    src = search.SecSearchSource(SecClient(cache_dir=tmp_path, offline=True))
    acc, filed = "0001112520-24-000010", "2024-05-14"
    assert src.cover_total(1112520, acc, filed) is None
    url = "https://www.sec.gov/Archives/edgar/data/1112520/000111252024000010/primary_doc.xml"
    xml = (HERE / "fixtures/sec/1112520/000111252024000010/primary_doc.xml").read_text(encoding="utf-8")
    src.client._write_cache(Fetched(url=url, fetched_at="2026-11-10T00:00:00+00:00", text=xml, from_cache=False))
    assert src.cover_total(1112520, acc, filed) == 12087745994.0


# ---------------------------------------------------------------- 현재 특징
def test_profile_uses_the_analytics_definitions(monkeypatch):
    src = StubSource(filings={9990001: summary(5, name="SAMPLE VALUE PARTNERS LLC")},
                     advs={999001: {"aum_usd": 2_650_000_000, "accounts": 64, "employees": 18,
                                    "adv_filing_date": "2026-03-28", "file_date": "2026-11-02"}})
    search.set_source(src)
    p = search.profile("9990001", "999001")
    assert p["status"] == "ready" and p["period"] == "2026-06-30" and p["name"] == "SAMPLE VALUE PARTNERS LLC"
    m = p["metrics"]
    assert isinstance(m["n_equity_positions"]["value"], int) and m["n_equity_positions"]["period"] == "2026-06-30"
    assert 0 < m["top10_weight"]["value"] <= 1 and m["max_issuer_weight"]["issuer"]
    assert m["turnover_ttm"]["period_start"] == "2025-06-30" and m["turnover_ttm"]["period_end"] == "2026-06-30"
    assert [x["period"] for x in m["net_flow"]] == ["2026-03-31", "2026-06-30"]
    assert m["holding_age"]["quarter_ends"] == 5
    assert p["adv"]["aum_usd"] == 2_650_000_000
    # 같은 분기·같은 운용사는 다시 계산하지 않는다
    monkeypatch.setattr(search, "_compute_profile", lambda *a, **k: pytest.fail("다시 계산함"))
    assert search.profile(9990001, 999001)["computed_at"] == p["computed_at"]


def test_profile_reports_progress_while_computing():
    class Slow(FixtureSource):
        def get_quarter_holdings(self, quarter_info, as_of=None):
            time.sleep(0.15)
            return super().get_quarter_holdings(quarter_info, as_of)

    search.set_source(StubSource(data=Slow(DEV)), profile_wait=0.05)
    p = search.profile(9990001)
    assert p["status"] == "pending" and p["progress"]["total"] == 5
    for _ in range(40):
        time.sleep(0.1)
        p = search.profile(9990001)
        if p["status"] == "ready":
            break
    assert p["status"] == "ready" and p["crd"] is None and p["adv"] is None


def test_profile_input_errors():
    search.set_source(StubSource())
    for bad in ("", "abc", "-1"):
        with pytest.raises(search.SearchError) as e:
            search.profile(bad)
        assert e.value.status == 400
    with pytest.raises(search.SearchError) as e:
        search.profile(9990002)  # 13F 보유내역이 없는 법인
    assert e.value.status == 404


# ---------------------------------------------------------------- API
RUN = {"result": {"run_id": "", "created_at": "", "status": "completed", "input": {"manager": "Akre Capital Management", "as_of": None},
                  "source": {"synthetic": False}, "focus": {"cik": 1112520, "crd": 109242},
                  "brief": {"overall": {"recommendation": "REVIEW"}}}, "events": []}


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.delenv("DILIGENT_PUBLIC_PORT", raising=False)
    monkeypatch.setattr(server, "RUNS", tmp_path)
    monkeypatch.setattr(server, "DEMO_RUNS", tmp_path / "none")
    return TestClient(server.app)


def _save_run(folder: Path, run_id: str, created: str, rec: str, *, synthetic=False, manager="Akre Capital Management"):
    doc = json.loads(json.dumps(RUN))
    doc["result"].update(run_id=run_id, created_at=created)
    doc["result"]["input"]["manager"] = manager
    doc["result"]["source"]["synthetic"] = synthetic
    doc["result"]["brief"]["overall"]["recommendation"] = rec
    (folder / f"{run_id}.json").write_text(json.dumps(doc), encoding="utf-8")


def test_search_endpoint(api):
    search.set_source(DODGE)
    r = api.get("/api/managers/search", params={"q": "a"})
    assert r.status_code == 400 and "두 글자" in r.json()["detail"]
    body = api.get("/api/managers/search", params={"q": "dodge", "limit": "2"}).json()
    assert len(body["candidates"]) == 2 and body["candidates"][0]["cik"] == 1
    assert api.get("/api/managers/search", params={"q": "dodge"}).headers["cache-control"] == "no-store"


def test_suggestions_endpoint_lists_reviewed_managers_with_latest_recommendation(api, tmp_path):
    _save_run(tmp_path, "20261110-111535-aaaaaa", "2026-11-10T11:15:35+09:00", "REVIEW")
    _save_run(tmp_path, "20261111-081952-bbbbbb", "2026-11-11T08:19:52+09:00", "WATCH")
    _save_run(tmp_path, "20261111-090000-cccccc", "2026-11-11T09:00:00+09:00", "MAINTAIN", synthetic=True, manager="Sample")
    search.set_source(StubSource(filings={1112520: summary(103, name="AKRE CAPITAL MANAGEMENT LLC")},
                                 advs={109242: {"aum_usd": 11_821_915_481, "adv_filing_date": "2026-06-04", "file_date": "2026-11-02"}}))
    items = api.get("/api/managers/suggestions").json()["suggestions"]
    assert len(items) == 1
    s = items[0]
    assert (s["cik"], s["crd"], s["recommendation"], s["reviews"]) == (1112520, 109242, "WATCH", 2)
    assert s["run_id"] == "20261111-081952-bbbbbb" and s["name"] == "AKRE CAPITAL MANAGEMENT LLC"
    assert s["selectable"] and s["aum_usd"] == 11_821_915_481 and s["filings_13f"] == 103


def test_suggestions_do_not_touch_the_network(api, tmp_path):
    _save_run(tmp_path, "20261110-111535-aaaaaa", "2026-11-10T11:15:35+09:00", "REVIEW")
    src = StubSource(filings={1112520: summary(103)})
    search.set_source(src)
    api.get("/api/managers/suggestions")
    assert all(call[2] is False for call in src.calls if call[0] == "filings")


def test_profile_endpoint(api):
    search.set_source(StubSource(filings={9990001: summary(5)}))
    assert api.get("/api/managers/profile", params={"cik": "x"}).status_code == 400
    r = api.get("/api/managers/profile", params={"cik": "9990001", "crd": "999001"})
    assert r.status_code == 200 and r.json()["metrics"]["option_rows"]["period"] == "2026-06-30"


def test_manager_endpoints_need_the_secret_on_the_public_port(monkeypatch):
    monkeypatch.setenv("DILIGENT_PUBLIC_PORT", "80")
    monkeypatch.setenv("DILIGENT_ORIGIN_SECRET", "s" * 40)
    search.set_source(DODGE)
    c = TestClient(server.app)
    for path in ("/api/managers/search?q=dodge", "/api/managers/suggestions", "/api/managers/profile?cik=1"):
        assert c.get(path).status_code == 403
    assert c.get("/api/managers/search?q=dodge", headers={"x-origin-secret": "s" * 40}).status_code == 200
