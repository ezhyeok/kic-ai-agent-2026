"""운용사 찾기(diligent/search.py)와 새 점검 화면용 API. 네트워크 없이 가짜 소스로 확인한다."""

import gzip
import json
import time
import zlib
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from diligent import adv, edgar, search, server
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

    def entities(self, q, *, network=True):
        self.calls.append(("entities", q.lower()))
        return self.ent.get(q.lower(), [])

    def firms(self, q, *, network=True):
        self.calls.append(("firms", q.lower()))
        return self.frm.get(q.lower(), [])

    def filings(self, cik, *, network=True, newer_than=None):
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


# ---------------------------------------------------------------- 로컬 색인: 최근 13F 제출 법인 → SEC 등록 자문사 → 그 밖
def adviser(crd, name, aum, legal=None, sec="801-11111"):
    return {"crd": crd, "name": name, "legal_name": legal or name, "sec_number": sec, "aum_usd": aum, "accounts": None,
            "employees": None, "adv_filing_date": "2026-03-30"}


class LocalStub(StubSource):
    """로컬 색인(13F 제출 법인 목록, Form ADV 자문사 목록)도 주는 가짜 소스.
    disk=False: 디스크 캐시가 비어 있는 것처럼 network=False 호출에 None. delay: SEC 에 묻는 호출(network=True)에 걸리는 시간."""

    def __init__(self, *, filers=(), advisers=None, disk=True, broken=False, **kw):
        super().__init__(**kw)
        self.filer_rows, self.adviser_rows, self.disk, self.broken = list(filers), advisers, disk, broken

    def filer_list(self):
        self.calls.append(("filer_list",))
        if self.broken:
            raise SecAccessError("분기 색인을 받지 못함")
        return {"filers": {str(cik): [name, filed, rows] for cik, name, filed, rows in self.filer_rows}}

    def adviser_list(self):
        return None if self.adviser_rows is None else {"file_id": 1, "file_date": "2026-11-02", "firms": list(self.adviser_rows)}

    def entities(self, q, *, network=True):
        if not network and not self.disk:
            return None
        if network and self.delay:
            time.sleep(self.delay)
        return super().entities(q, network=network)

    def filings(self, cik, *, network=True, newer_than=None):
        if not network and not self.disk:
            return None
        return super().filings(cik, network=network, newer_than=newer_than)


# 'duq' 의 EDGAR 이름 검색 첫 쪽(실제 응답, 2026-11-11): 개인·전력회사·펀드뿐이고 13F 를 내는 Duquesne Family Office(CIK 1536411)는
# 열한 번째 이후라 없다. IAPD 검색은 아무것도 주지 않는다(가족 사무소는 자문사 등록 면제).
DUQ_PAGE = [{"cik": 1084936, "name": "DUQUIN JAMES A"}, {"cik": 1185120, "name": "DUQUES HENRY C"},
            {"cik": 1141812, "name": "DUQUETTE DAVID"}, {"cik": 1633689, "name": "WI Duquesne, LLC"},
            {"cik": 917747, "name": "DUQUESNE FUND LP"}, {"cik": 30573, "name": "DUQUESNE LIGHT CO"},
            {"cik": 1439355, "name": "Duquette Donald R"}, {"cik": 1476806, "name": "Duquette Allison"},
            {"cik": 734753, "name": "DUQUESNE LIGHT CO                                       /TA"},
            {"cik": 922946, "name": "DUQUESNE CAPITAL L P"}]
DUQ_FILERS = [(1536411, "Duquesne Family Office LLC", "2026-08-14", 6), (1112520, "AKRE CAPITAL MANAGEMENT LLC", "2026-08-14", 4),
              (200217, "DODGE & COX", "2026-08-13", 31)]
DUQ_ADVISERS = [adviser(104596, "DODGE & COX", 466e9), adviser(777001, "DUQUE WEALTH ADVISORS, LLC", 3e8)]
DUQ_FILINGS = {1536411: summary(52, name="Duquesne Family Office LLC"), **{e["cik"]: summary(0) for e in DUQ_PAGE}}


def duq_source(**kw):
    return LocalStub(entities={"duq": DUQ_PAGE}, filers=DUQ_FILERS, advisers=DUQ_ADVISERS, filings=DUQ_FILINGS, **kw)


def test_short_query_ranks_the_recent_13f_filer_first_even_when_name_search_misses_it():
    search.set_source(duq_source())
    r = search.search("duq")
    cands = r["candidates"]
    assert r["notice"] is None and len(cands) == 8
    first = cands[0]
    assert (first["cik"], first["group"], first["status"], first["selectable"]) == (1536411, "filer", "ready", True)
    assert first["filings_13f"] == 52 and first["name"] == "Duquesne Family Office LLC"
    # 그다음 13F 를 내지 않는 SEC 등록 자문사, 그 뒤에 개인·회사(이름이 맞는 정도 → EDGAR 이름 검색이 준 순서)
    assert [c["group"] for c in cands] == ["filer", "adviser"] + ["other"] * 6
    assert (cands[1]["crd"], cands[1]["status"], cands[1]["selectable"]) == (777001, "no_edgar", False)
    assert [c["cik"] for c in cands[2:]] == [1084936, 1185120, 1141812, 917747, 30573, 1439355]  # 'WI Duquesne'(둘째 낱말)는 뒤로
    assert all(c["status"] == "no_13f" and not c["selectable"] for c in cands[2:])
    assert all(c["name"] == " ".join(c["name"].split()) for c in cands)


def test_without_the_filer_index_search_falls_back_to_name_search_and_says_so():
    search.set_source(duq_source(broken=True))
    r = search.search("duq")
    assert r["notice"] == "filer_index_unavailable" and r["pending"] is False
    cands = r["candidates"]
    assert len(cands) == 8 and all(c["group"] is None for c in cands)
    # 예전 방식의 한계(이 수정 전의 결과): 이름 검색 첫 쪽에 없는 13F 제출 법인은 후보에 오르지 못한다
    assert 1536411 not in [c["cik"] for c in cands] and all(c["status"] == "no_13f" for c in cands)


def test_first_response_uses_only_local_data_and_statuses_fill_in_without_moving_candidates():
    search.set_source(duq_source(disk=False, delay=0.3), budget=3.0)
    search.search("akre")  # 색인을 만든다(첫 요청은 색인이 끝나기를 기다린다)
    t = time.monotonic()
    r = search.search("duq")
    assert time.monotonic() - t < 0.25  # 시간 한도(3초)까지 SEC 를 기다리지 않는다
    assert r["pending"] is True and r["sources"]["edgar"] == "pending"
    first = [c["key"] for c in r["candidates"]]
    assert first == ["cik:1536411", "crd:777001"]  # 로컬 색인만으로 먼저: 13F 제출 법인, SEC 등록 자문사
    assert r["candidates"][0]["status"] == "pending" and not r["candidates"][0]["selectable"]
    for _ in range(60):  # 이름 검색과 13F 확인은 뒤에서 이어 간다
        time.sleep(0.1)
        r = search.search("duq")
        if not r["pending"]:
            break
    keys = [c["key"] for c in r["candidates"]]
    assert r["pending"] is False and len(keys) == 8
    assert keys[:2] == first  # 확인이 끝나도 먼저 보인 후보의 자리는 그대로(상태는 순서에 쓰지 않는다)
    assert r["candidates"][0]["status"] == "ready" and r["candidates"][0]["selectable"]


def test_groups_come_first_then_match_quality_then_registered_size():
    src = LocalStub(
        entities={"polar": [{"cik": 9, "name": "POLAR POWER INC"}, {"cik": 8, "name": "Polaris Inc."}]},
        filers=[(1, "POLARIS CAPITAL MANAGEMENT LLC", "2026-08-01", 3), (2, "POLAR ASSET MANAGEMENT PARTNERS INC", "2026-08-14", 49),
                (3, "Polar Capital Holdings Plc", "2026-08-14", 8), (4, "ARCTIC POLAR FUND LLC", "2026-08-10", 2)],
        advisers=[adviser(11, "POLARIS CAPITAL MANAGEMENT, LLC", 5e9), adviser(12, "POLAR ASSET MANAGEMENT PARTNERS INC.", 38e9),
                  adviser(13, "POLAR CAPITAL", 43e9, legal="POLAR CAPITAL LLP"), adviser(14, "POLARITY WEALTH LLC", 1e8)],
        filings={k: summary(8) for k in (1, 2, 3, 4)} | {9: summary(0), 8: summary(0)},
    )
    search.set_source(src)
    got = [(c["group"], c["match"], c["cik"] or c["crd"]) for c in search.search("polar")["candidates"]]
    assert got == [("filer", 1, 2),  # 낱말이 같고, Form ADV 자문사와 이어진 법인(운용자산이 보인다)
                   ("filer", 1, 3),  # 낱말이 같은 법인이 글자 앞부분만 같은 법인보다 먼저(규모와 상관없이)
                   ("filer", 2, 1), ("filer", 3, 4),
                   ("adviser", 1, 13), ("adviser", 2, 14),  # 13F 를 내지 않는 등록 자문사
                   ("other", 1, 9), ("other", 2, 8)]
    by = {c["cik"]: c for c in search.search("polar")["candidates"] if c["cik"]}
    assert (by[2]["crd"], by[2]["aum_usd"], by[2]["registration"]) == (12, 38e9, "sec") and by[3]["crd"] is None


def test_local_search_never_refuses_for_the_request_limit(monkeypatch):
    search.set_source(duq_source(disk=False))
    search.search("dodge")  # 색인을 만든다
    monkeypatch.setattr(search, "SEARCH_LIMIT", search.RateLimit(0, 0.0001))
    r = search.search("duq")  # SEC 이름 검색은 묻지 않고(한도) 로컬 후보만 준다
    assert r["sources"]["edgar"] == "skipped" and [c["key"] for c in r["candidates"]] == ["cik:1536411", "crd:777001"]


MASTER_Q3 = """Description:           Master Index of EDGAR Dissemination Feed
Last Data Received:    September 30, 2026

CIK|Company Name|Form Type|Date Filed|Filename
--------------------------------------------------------------------------------
1536411|Duquesne Family Office LLC|13F-HR|2026-08-14|edgar/data/1536411/0001536411-26-000004.txt
1536411|Duquesne Family Office LLC|SC 13G|2026-08-20|edgar/data/1536411/0001536411-26-000005.txt
1112520|AKRE CAPITAL MANAGEMENT LLC|13F-HR/A|2026-09-02|edgar/data/1112520/0001112520-26-000010.txt
1112520|AKRE CAPITAL MGMT LLC|13F-HR|2026-08-14|edgar/data/1112520/0001112520-26-000009.txt
30573|DUQUESNE LIGHT CO|10-Q|2026-08-01|edgar/data/30573/0000030573-26-000012.txt
999|NOTICE ONLY ADVISERS LLC|13F-NT|2026-08-14|edgar/data/999/0000000999-26-000001.txt
"""
MASTER_Q2 = """CIK|Company Name|Form Type|Date Filed|Filename
--------------------------------------------------------------------------------
1536411|DUQUESNE FAMILY OFFICE LLC|13F-HR|2026-05-15|edgar/data/1536411/0001536411-26-000002.txt
424242|OLD QUARTER PARTNERS LP|13F-HR|20260514|edgar/data/424242/0000424242-26-000001.txt
"""


def test_scan_form_index_keeps_holdings_reports_with_the_latest_name():
    found, counts = edgar.scan_form_index(MASTER_Q3.splitlines(keepends=True))
    assert found == {1536411: ("Duquesne Family Office LLC", "2026-08-14"), 1112520: ("AKRE CAPITAL MANAGEMENT LLC", "2026-09-02")}
    assert counts[1536411] == 2 and counts[30573] == 1 and 999 not in found  # 13F-NT(통지)는 보유내역 보고가 아니다
    assert edgar.scan_form_index(MASTER_Q2.splitlines())[0][424242] == ("OLD QUARTER PARTNERS LP", "2026-05-14")


def test_complete_quarters():
    assert edgar.complete_quarters(date(2026, 11, 12)) == [(2026, 3), (2026, 2)]
    assert edgar.complete_quarters(date(2026, 1, 2)) == [(2025, 4), (2025, 3)]
    assert edgar.complete_quarters(date(2026, 3, 31), 1) == [(2025, 4)]  # 그날 끝나는 분기는 아직 끝나지 않았다
    assert (edgar.quarter_last_day(2026, 1), edgar.quarter_last_day(2026, 4)) == (date(2026, 3, 31), date(2026, 12, 31))


def _seed_bytes(client, url, data, fetched_at):
    path = client._bytes_cache_path(url)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    meta = {"url": url, "fetched_at": fetched_at, "size": len(data), "content_type": "application/x-gzip"}
    path.with_name(path.name + ".json").write_text(json.dumps(meta), encoding="utf-8")


def test_filer_list_comes_from_the_last_two_complete_quarters_and_is_kept_on_disk(tmp_path):
    client = SecClient(cache_dir=tmp_path, offline=True)
    _seed_bytes(client, edgar.FULL_INDEX.format(year=2026, qtr=3), gzip.compress(MASTER_Q3.encode()), "2026-11-11T15:46:59+00:00")
    _seed_bytes(client, edgar.FULL_INDEX.format(year=2026, qtr=2), gzip.compress(MASTER_Q2.encode()), "2026-11-11T15:47:00+00:00")
    got = search.load_13f_filers(client, today=date(2026, 11, 12))
    assert got["quarters"] == ["2026Q3", "2026Q2"] and all(s["final"] for s in got["sources"])
    assert got["filers"]["1536411"] == ["Duquesne Family Office LLC", "2026-08-14", 3]  # 가장 늦은 제출의 이름, 두 분기 공시 수
    assert set(got["filers"]) == {"1536411", "1112520", "424242"}
    for p in tmp_path.rglob("*.bin"):  # 같은 분기들의 목록은 디스크에 둔 것을 쓴다(색인 원문을 다시 읽지 않는다)
        p.unlink()
    assert search.load_13f_filers(client, today=date(2026, 11, 12))["filers"] == got["filers"]
    with pytest.raises(SecAccessError):  # 새 분기가 끝나면 그 분기 색인이 있어야 한다(없으면 예전 방식으로 찾는다)
        search.load_13f_filers(client, today=date(2027, 1, 5))
    index = search.LocalIndex(got, None)
    hits, _ = index.find(search.Name("duq"))
    assert [index.filers.items[i]["cik"] for _, i in hits] == [1536411]


def test_cached_submissions_are_trusted_only_if_fetched_after_the_last_13f_in_the_index(tmp_path):
    src = search.SecSearchSource(SecClient(cache_dir=tmp_path, offline=True))
    sub = {"name": "Duquesne Family Office LLC", "filings": {"recent": {"form": ["13F-HR"], "reportDate": ["2026-03-31"],
                                                                         "filingDate": ["2026-05-15"], "accessionNumber": ["a1"]}}}
    url = edgar.SUBMISSIONS.format(cik=1536411)
    src.cached._write_cache(Fetched(url=url, fetched_at="2026-06-01T00:00:00+00:00", text=json.dumps(sub), from_cache=False))
    assert search._disk_summary(src, 1536411, None)["filings_13f"] == 1  # 색인에 없는 법인은 캐시를 그대로 쓴다
    assert search._disk_summary(src, 1536411, "2026-05-15")["fetched_at"].startswith("2026-06-01")
    assert search._disk_summary(src, 1536411, "2026-08-14") is None  # 색인에 더 늦은 13F 가 있다: 뒤에서 다시 받는다
    assert search._disk_summary(src, 4242, None) is None  # 캐시에 없음


# ---------------------------------------------------------------- 입력 검사, 기억, 시간 한도, 요청 한도
def test_query_length_rules_and_non_english_queries():
    search.set_source(DODGE)
    with pytest.raises(search.SearchError) as e:
        search.search(" a ")
    assert e.value.status == 400 and "두 글자" in e.value.message
    with pytest.raises(search.SearchError) as e:
        search.search("x" * 61)
    assert e.value.status == 400
    r = search.search("삼성자산운용")  # 널리 쓰는 이름 표에 없는 한글 이름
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
