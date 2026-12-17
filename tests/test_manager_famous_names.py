"""널리 알려진 운용사 이름으로 찾기(diligent/search.py 의 널리 쓰는 이름 표·규모 순서, diligent/resolve.py 의 법인 정하기).

새 점검 화면에서 이름을 치고 Enter 를 누르면 서버가 법인 하나로 정한 후보(resolution resolved)만 고른다. 여기서는 그 판단을
네트워크 없이 가짜 소스로 확인한다. 가짜 색인의 CIK·이름·공시 수는 실제 분기 공시 색인(2026년 2·3분기)의 줄을 옮긴 것이다.
"""

import json
import os
import time
from pathlib import Path

import pytest

from diligent import resolve, search
from diligent.sec_client import Fetched, SecAccessError, SecClient
from test_manager_search import LocalStub, adviser, summary  # 같은 tests 폴더의 가짜 소스

ROOT = Path(__file__).resolve().parents[1]

# (CIK, EDGAR 이름, 마지막 13F 제출일, 최근 두 분기의 전체 공시 수)
FILERS = [
    (315066, "FMR LLC", "2026-08-13", 675),
    (1331875, "Fidelity National Financial, Inc.", "2026-08-07", 29),
    (1098151, "FIDELITY D & D BANCORP INC", "2026-08-06", 12),
    (902219, "WELLINGTON MANAGEMENT GROUP LLP", "2026-08-14", 200),
    (1506071, "Wellington Shields Capital Management, LLC", "2026-08-10", 3),
    (1506073, "Wellington Shields & Co., LLC", "2026-08-10", 3),
    (1422848, "Capital Research Global Investors", "2026-08-12", 79),
    (1422849, "Capital World Investors", "2026-08-12", 114),
    (1562230, "Capital International Investors", "2026-08-12", 82),
    (1857666, "Capital Group Private Client Services, Inc.", "2026-08-12", 3),
    (80255, "PRICE T ROWE ASSOCIATES INC /MD/", "2026-08-14", 149),
    (1897612, "T. Rowe Price Investment Management, Inc.", "2026-08-14", 121),
    (2026053, "PERSHING SQUARE INC.", "2026-08-14", 51),
    (1336528, "Pershing Square Capital Management, L.P.", "2026-05-15", 14),
    (1928668, "Samsung C&T Corp", "2026-08-14", 2),
    (1441689, "Korea Investment CORP", "2026-08-12", 3),
    (2000355, "KICKSTAND VENTURES, LLC.", "2026-07-30", 3),
    (1067983, "BERKSHIRE HATHAWAY INC", "2026-08-14", 53),
    (1312988, "Berkshire Partners LLC", "2026-08-14", 5),
    (949012, "BERKSHIRE ASSET MANAGEMENT LLC/PA", "2026-08-05", 5),
    (2100119, "VANGUARD CAPITAL MANAGEMENT LLC", "2026-08-13", 1515),
    (2100121, "VANGUARD PORTFOLIO MANAGEMENT LLC", "2026-08-13", 989),
    (947529, "VANGUARD ADVISERS INC", "2026-08-13", 12),
    (1399770, "Kohlberg Kravis Roberts & Co. L.P.", "2026-08-14", 5),
    (19617, "JPMORGAN CHASE & CO", "2026-08-12", 13326),
    (2012383, "BlackRock, Inc.", "2026-08-07", 1061),
    (1608046, "National Pension Service", "2026-08-13", 3),
    (1350694, "Bridgewater Associates, LP", "2026-08-14", 3),
    (1600319, "Bridgewater Advisors Inc.", "2026-08-05", 3),
    (1167557, "AQR CAPITAL MANAGEMENT LLC", "2026-08-14", 162),
    (1167456, "AQR Arbitrage LLC", "2026-08-14", 3),
    (1112520, "AKRE CAPITAL MANAGEMENT LLC", "2026-08-14", 4),
    (200217, "DODGE & COX", "2026-08-13", 31),
    (1036325, "DAVIS SELECTED ADVISERS", "2026-08-11", 8),
    (1034524, "POLEN CAPITAL MANAGEMENT LLC", "2026-08-04", 3),
    (860643, "GARDNER RUSSO & QUINN LLC", "2026-08-13", 3),
    (883965, "WEITZ INVESTMENT MANAGEMENT, INC.", "2026-08-12", 2),
    (886982, "GOLDMAN SACHS GROUP INC", "2026-08-14", 8483),
    (895421, "MORGAN STANLEY", "2026-08-14", 9227),
    (93751, "STATE STREET CORP", "2026-09-22", 360),
    (1393818, "Blackstone Inc.", "2026-08-14", 61),
    (1527166, "Carlyle Group Inc.", "2026-08-07", 55),
    (1449434, "Apollo Management Holdings, L.P.", "2026-08-14", 6),
    (1423053, "CITADEL ADVISORS LLC", "2026-09-02", 42),
    (38777, "FRANKLIN RESOURCES INC", "2026-08-13", 97),
    (1086619, "SCHRODER INVESTMENT MANAGEMENT GROUP", "2026-08-13", 7),
    (914208, "Invesco Ltd.", "2026-08-14", 143),
    (1374170, "NORGES BANK", "2026-08-12", 34),
    (1021944, "Temasek Holdings (Private) Ltd", "2026-08-07", 7),
    (919079, "CALIFORNIA PUBLIC EMPLOYEES RETIREMENT SYSTEM", "2026-08-14", 3),
    (1283718, "CANADA PENSION PLAN INVESTMENT BOARD", "2026-08-14", 19),
    (1569395, "Mirae Asset Global Investments Co., Ltd.", "2026-08-12", 4),
]
ADVISERS = [
    adviser(106595, "WELLINGTON MANAGEMENT COMPANY LLP", 1428e9),
    adviser(150529, "WELLINGTON SHIELDS CAPITAL MANAGEMENT, LLC", 1.2e9),
    adviser(149021, "WELLINGTON SHIELDS & CO., LLC", 0.5e9),
    adviser(108281, "FIDELITY MANAGEMENT & RESEARCH COMPANY LLC", 5685e9),
    adviser(312837, "CAPITAL GROUP PRIVATE CLIENT SERVICES, INC.", 48.4e9),
    adviser(105496, "T. ROWE PRICE ASSOCIATES, INC.", 2196.5e9),
    adviser(158319, "SAMSUNG ASSET MANAGEMENT COMPANY, LTD.", 300.8e9),
    adviser(133827, "SAMSUNG ASSET MANAGEMENT (NEW YORK), INC.", 8.2e9),
    adviser(160675, "BERKSHIRE PARTNERS LLC", 29e9),
    adviser(145463, "BERKSHIRE ASSET MANAGEMENT, LLC", 2.8e9),
    adviser(338002, "VANGUARD CAPITAL MANAGEMENT LLC", 8436.2e9),
    adviser(338003, "VANGUARD PORTFOLIO MANAGEMENT LLC", 2656.5e9),
    adviser(106715, "VANGUARD ADVISERS INC", 344.6e9),
    adviser(327022, "KICKSTAND VENTURES, LLC", 0.6e9),
    adviser(132982, "PERSHING SQUARE CAPITAL MANAGEMENT, L.P.", 25.1e9),
    adviser(104559, "PACIFIC INVESTMENT MANAGEMENT COMPANY LLC", 3666.9e9),
    adviser(105129, "BRIDGEWATER ASSOCIATES, LP", 150.2e9),
    adviser(109826, "BRIDGEWATER ADVISORS INC.", 2.6e9),
    adviser(111883, "AQR CAPITAL MANAGEMENT, LLC", 311.7e9),
    adviser(114626, "AQR ARBITRAGE, LLC", 4.4e9),
    adviser(106093, "POLEN CAPITAL MANAGEMENT, LLC", 24.1e9),
    adviser(108468, "POLEN CAPITAL CREDIT, LLC", 6.1e9),
    adviser(361, "GOLDMAN SACHS & CO. LLC", 133.6e9),
    adviser(107738, "GOLDMAN SACHS ASSET MANAGEMENT, L.P.", 2648.9e9),
    adviser(162053, "CARLYLE GLOBAL CREDIT INVESTMENT MANAGEMENT L.L.C.", 68.4e9),
    adviser(143161, "APOLLO CAPITAL MANAGEMENT, L.P.", 718.5e9),
]
SAMSUNG_NY = {"cik": 1535106, "name": "Samsung Asset Management (New York), Inc."}
ENTITIES = {
    "samsung asset management": [SAMSUNG_NY],
    "samsung": [{"cik": 873888, "name": "SAMSUNG CORP LTD /FI/"}, SAMSUNG_NY],
    "pimco": [{"cik": 1219360, "name": "PIMCO HIGH INCOME FUND"}, {"cik": 1510599, "name": "PIMCO Dynamic Income Fund"}],
    "gic": [{"cik": 2047042, "name": "GIC Taft LLC"}, {"cik": 936828, "name": "GIC Private Ltd"}],
}
FILINGS = {
    **{cik: summary(20, "2026-09-30", name=name) for cik, name, _, _ in FILERS},
    # 2026년 2분기부터 통지(13F-NT)만 낸다: 보유내역은 Pershing Square Inc. 의 보고에 들어 있다
    1336528: {**summary(82, "2026-03-31", notices=2), "latest_notice_period": "2026-06-30"},
    1535106: summary(20, "2016-09-30"),  # 마지막 13F 가 2016년 3분기
    1163368: {**summary(0, notices=12), "latest_notice_period": "2026-09-30"},  # PIMCO: 통지만 낸다
    936828: summary(0), 873888: summary(0), 1219360: summary(0), 1510599: summary(0), 2047042: summary(0),
}


def famous(**kw):
    return LocalStub(filers=FILERS, advisers=ADVISERS, entities=ENTITIES, filings=FILINGS, **kw)


@pytest.fixture(autouse=True)
def fresh():
    search.set_source(famous(), budget=3.0, profile_wait=8.0)
    yield
    search.set_source(None, budget=3.0, profile_wait=8.0)


def find(q, limit=8):
    out = search.search(q, limit)
    for _ in range(40):  # 후보의 13F 확인이 뒤에서 끝나기를 기다린다
        if not out["pending"]:
            break
        time.sleep(0.05)
        out = search.search(q, limit)
    return out, resolve.from_search(out)


def filers(out):
    return [c["cik"] for c in out["candidates"] if c["group"] == "filer"]


# ---------------------------------------------------------------- 이름을 치고 Enter: 서버가 정하는 법인
@pytest.mark.parametrize("typed, cik", [
    ("Fidelity", 315066),  # FMR LLC(예전: Fidelity National Financial, 부동산 권원보험사)
    ("Wellington", 902219),  # Wellington Management Group LLP(예전: Wellington Shields Capital Management)
    ("T. Rowe Price", 80255),  # PRICE T ROWE ASSOCIATES INC(예전: T. Rowe Price Investment Management)
    ("Pershing Square", 2026053),  # 지금 13F 보유내역을 내는 법인
    ("KIC", 1441689),  # Korea Investment Corp(예전: Kickstand Ventures)
    ("Korea Investment Corp", 1441689),
    ("KKR", 1399770), ("JP Morgan", 19617), ("J.P. Morgan", 19617), ("Black Rock", 2012383), ("NPS", 1608046), ("AQR", 1167557),
    ("Akre", 1112520), ("Dodge & Cox", 200217), ("Polen", 1034524), ("Gardner Russo", 860643), ("Weitz", 883965),
    ("Davis Advisors", 1036325),
    # 지주회사가 13F 를 내는 큰 금융그룹: 같은 낱말로 시작하는 등록 자문사(자회사)가 있어도 그 지주회사로 정한다
    ("Goldman Sachs", 886982), ("Carlyle", 1527166), ("Apollo", 1449434), ("Franklin Templeton", 38777), ("Schroders", 1086619),
    ("CalPERS", 919079), ("CPPIB", 1283718), ("Norges", 1374170), ("Temasek", 1021944), ("Morgan Stanley", 895421),
])
def test_a_famous_name_resolves_to_its_13f_filer(typed, cik):
    out, res = find(typed)
    assert res["status"] == "resolved" and res["candidate"]["cik"] == cik
    assert out["candidates"][0]["cik"] == cik and out["candidates"][0]["selectable"]


def test_fidelity_is_fmr_and_the_title_insurer_comes_after():
    out, _ = find("Fidelity")
    assert filers(out) == [315066, 1331875, 1098151]
    fmr = out["candidates"][0]
    assert (fmr["name"], fmr["match"], fmr["alias"]) == ("FMR LLC", 0, "Fidelity")
    # 13F 를 내지 않는 자문사 법인(Fidelity Management & Research)은 고를 수 없는 후보로 남는다
    fmrco = next(c for c in out["candidates"] if c["crd"] == 108281)
    assert fmrco["group"] == "adviser" and not fmrco["selectable"]
    assert find("Fidelity Management & Research")[1]["candidate"]["cik"] == 315066


def test_a_big_filer_without_an_adviser_link_is_not_hidden_by_small_advisers():
    """이름이 같은 정도로 맞으면 큰 제출 법인이 먼저다(예전: Form ADV 자문사와 이어진 작은 법인이 먼저)."""
    assert [search.size_step(n) for n in (0, 3, 9, 10, 31, 32, 99, 100, 315, 316, 13326)] == [0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4]
    out, res = find("wellington m")  # 널리 쓰는 이름과 정확히 같지 않은, 치는 중의 검색어
    assert filers(out)[0] == 902219 and out["candidates"][0]["crd"] is None
    out, res = find("Berkshire")
    assert filers(out) == [1067983, 1312988, 949012]  # Berkshire Hathaway(연결된 자문사 없음)가 Berkshire Partners 보다 먼저
    assert res["status"] == "ambiguous" and res["candidate"] is None
    out, res = find("Vanguard")
    assert filers(out) == [2100119, 2100121, 947529] and res["status"] == "ambiguous"
    out, res = find("Bridgewater")  # 규모 단계가 같으면 운용자산이 큰 쪽
    assert filers(out) == [1350694, 1600319] and res["status"] == "ambiguous"


def test_capital_group_lists_its_13f_filers_and_asks_which():
    out, res = find("Capital Group")
    assert filers(out) == [1422849, 1562230, 1422848, 1857666]  # Capital World · International · Research Global → Private Client
    assert [c["match"] for c in out["candidates"][:4]] == [0, 0, 0, 1]
    assert res["status"] == "ambiguous" and "여러 곳" in res["message"]
    assert [c["cik"] for c in res["candidates"][:3]] == [1422849, 1562230, 1422848]


def test_a_filer_that_switched_to_notices_cannot_be_picked():
    out, res = find("Pershing Square")
    by = {c["cik"]: c for c in out["candidates"]}
    assert by[2026053]["status"] == "ready" and by[1336528]["status"] == "notice_only" and not by[1336528]["selectable"]
    # 이름을 다 적어도 통지만 내는 법인으로는 정하지 않는다
    assert find("Pershing Square Capital Management")[1]["status"] != "resolved"
    switched = {**summary(40, "2025-12-31", notices=3), "latest_notice_period": "2026-09-30"}
    assert search.status_of(switched) == "notice_only"
    assert search.status_of({**switched, "latest_notice_period": "2025-09-30"}) != "notice_only"  # 예전에 통지를 낸 적이 있을 뿐
    sub = {"filings": {"recent": {"form": ["13F-NT", "13F-HR", "13F-NT/A"], "reportDate": ["2026-06-30", "2026-03-31", "2025-12-31"],
                                  "filingDate": ["2026-08-14", "2026-05-15", "2026-03-01"], "accessionNumber": ["a", "b", "c"]}}}
    assert search.summarize_13f(sub)["latest_notice_period"] == "2026-06-30"


def test_an_old_13f_is_not_chosen_and_the_message_says_how_old():
    out, res = find("Samsung Asset Management")
    old = next(c for c in out["candidates"] if c["cik"] == 1535106)
    assert old["status"] == "stale" and old["latest_13f_period"] == "2016-09-30"
    assert res["status"] == "none" and res["reason"] == "stale" and res["candidate"] is None
    assert "2016년 3분기" in res["message"] and "영문 법인명" not in res["message"]


def test_a_single_word_that_only_starts_a_small_filers_name_is_not_decided():
    """'Samsung': 13F 제출 법인은 Samsung C&T 하나지만, 같은 낱말로 시작하고 운용자산이 훨씬 큰 등록 자문사(Samsung Asset
    Management)가 13F 를 내지 않는 쪽에 있다. 그 이름의 운용사라고 정하지 않는다."""
    out, res = find("Samsung")
    assert filers(out) == [1928668] and out["adviser_rival"]["aum_usd"] == 300.8e9 and out["candidates"][0]["size_step"] == 0
    assert res["status"] == "ambiguous" and "앞부분만" in res["message"]
    out, res = find("Goldman Sachs")  # 공시가 많은 지주회사(규모 단계 4)는 자회사 자문사가 있어도 그대로 정한다
    assert out["adviser_rival"]["name"] == "GOLDMAN SACHS & CO. LLC" and out["candidates"][0]["size_step"] == 4
    assert res["status"] == "resolved" and res["candidate"]["cik"] == 886982
    out, res = find("Polen")  # 제출 법인의 운용자산이 더 크면 그대로 정한다
    assert out["adviser_rival"]["name"] == "POLEN CAPITAL CREDIT, LLC" and res["status"] == "resolved"


# ---------------------------------------------------------------- 널리 쓰는 이름 표의 모든 이름
def _table():
    for cik, name, en, ko in search._BRANDS:
        for shown in (*en, *ko):
            yield cik, name, shown


@pytest.mark.parametrize("cik, name, shown", list(_table()))
def test_every_known_name_finds_its_entity(cik, name, shown):
    out, res = find(shown, 12)
    c = next(c for c in out["candidates"] if c["cik"] == cik)
    assert c["match"] == 0 and search.Name(c["name"]).core == search.Name(name).core
    same = sorted(k for k, _, en, ko in search._BRANDS if shown in (*en, *ko))
    if any(cik == f[0] for f in FILERS):  # 13F 제출 법인: 그 이름의 법인이 하나면 정하고, 여럿이면 그 법인들을 먼저 보인다
        assert c["group"] == "filer" and c["selectable"]
        assert sorted(filers(out)[:len(same)]) == same
        assert res["status"] == ("resolved" if len(same) == 1 else "ambiguous")
        if len(same) == 1:
            assert res["candidate"]["cik"] == cik
    else:  # 13F 보유내역을 내지 않는 곳: 고를 수 없고, 다시 찾으라고 하지 않는다
        assert c["group"] != "filer" and not c["selectable"]
        assert res["status"] == "none" and res["reason"] in ("no_13f", "notice_only") and "영문 법인명" not in res["message"]


@pytest.mark.parametrize("typed, cik, level, status", [
    ("블랙록", 2012383, 0, "resolved"), ("국민연금", 1608046, 0, "resolved"), ("한국투자공사", 1441689, 0, "resolved"),
    ("피델리티", 315066, 0, "resolved"), ("웰링턴", 902219, 0, "resolved"), ("브리지워터", 1350694, 0, "resolved"),
    ("버크셔 해서웨이", 1067983, 0, "resolved"),  # 빈칸은 무시한다
    ("국민연금공단", 1608046, 1, "resolved"),  # 이름 뒤에 말을 더 적었다
    ("한국투자", 1441689, 2, "ambiguous"),  # 치는 중(앞부분만): 정하지 않고 고르게 한다
    ("뱅가드", 2100119, 0, "ambiguous"), ("캐피탈그룹", 1422849, 0, "ambiguous"),
])
def test_korean_names_of_well_known_institutions(typed, cik, level, status):
    out, res = find(typed)
    assert out["notice"] is None and out["sources"]["edgar"] == "skipped"  # SEC 이름 검색에는 묻지 않는다
    first = out["candidates"][0]
    assert (first["cik"], first["match"], first["group"]) == (cik, level, "filer")
    assert res["status"] == status


def test_korean_names_outside_the_table_still_ask_for_the_english_name():
    for typed in ("삼성자산운용", "한화생명", "가나"):
        out = search.search(typed)
        assert out["notice"] == "english" and out["candidates"] == []
        assert resolve.from_search(out)["message"].startswith(resolve.ENGLISH)
    assert resolve.resolve_for_start("삼성자산운용")["message"].startswith(resolve.ENGLISH)
    assert resolve.resolve_for_start("국민연금")["candidate"]["cik"] == 1608046


# ---------------------------------------------------------------- 13F 보유내역을 내지 않는 운용사
def test_a_manager_without_13f_holdings_gets_a_plain_reason_instead_of_a_retype_request():
    out, res = find("PIMCO")
    first = out["candidates"][0]
    assert (first["cik"], first["crd"], first["group"], first["status"]) == (1163368, 104559, "adviser", "notice_only")
    assert first["aum_usd"] == 3666.9e9 and first["alias"] == "PIMCO" and not any(c["selectable"] for c in out["candidates"])
    assert len([c for c in out["candidates"] if c["cik"] == 1163368]) == 1
    assert res["status"] == "none" and res["reason"] == "notice_only"
    assert "13F 통지만" in res["message"] and "‘펀드·ETF’ 점검" in res["message"] and "영문 법인명" not in res["message"]
    out, res = find("GIC")
    assert out["candidates"][0]["cik"] == 936828 and out["candidates"][0]["status"] == "no_13f"
    assert res["reason"] == "no_13f" and "13F 보유내역 보고를 내지 않습니다" in res["message"] and "펀드·ETF" not in res["message"]
    out, res = find("Zzyzx Partners")  # 이름이 맞는 법인이 없으면 예전 문구 그대로
    assert out["candidates"] == [] and res["reason"] is None and "영문 법인명" in res["message"]


def test_resolution_reasons_from_candidate_statuses():
    def c(status, match=0, **kw):
        return {"key": "k", "cik": 1, "name": "X ADVISERS", "group": "adviser", "match": match, "status": status,
                "selectable": status == "stale", **kw}

    def reason(*cands, pending=False):
        return resolve.from_search({"candidates": list(cands), "pending": pending, "notice": None})["reason"]

    assert reason(c("no_edgar")) == "no_13f" and reason(c("no_13f")) == "no_13f" and reason(c("notice_only")) == "notice_only"
    assert reason(c("no_13f"), c("stale", latest_13f_period="2019-12-31")) == "stale"
    assert reason(c("no_13f", match=2)) is None  # 이름의 앞부분만 맞는 법인으로는 까닭을 말하지 않는다
    assert reason(c("pending")) is None  # 아직 확인 중
    fund = resolve.from_search({"candidates": [{**c("no_13f"), "name": "ACME INCOME FUND", "group": "other"}], "notice": None})
    assert fund["message"].endswith(resolve.MESSAGES["funds"])
    # 통지만 내는 제출 법인 하나뿐이면 맞는 13F 제출 법인이 없는 것으로 본다
    only = resolve.from_search({"candidates": [{**c("notice_only"), "group": "filer"}], "notice": None})
    assert (only["status"], only["reason"]) == ("none", "notice_only")


# ---------------------------------------------------------------- 철자가 틀린 이름
@pytest.mark.parametrize("typed, used, cik", [
    ("Blakrock", "BLACKROCK", 2012383), ("Welington Management", "WELLINGTON MANAGEMENT", 902219),
    ("Fidelty", "FIDELITY", 315066), ("Bridgwater", "BRIDGEWATER", 1350694), ("Goldmann Sachs", "GOLDMAN SACHS", 886982),
])
def test_a_misspelled_name_offers_the_closest_filers_without_choosing(typed, used, cik):
    out, res = find(typed)
    assert out["spelling"] == {"typed": typed, "used": used}
    assert out["candidates"][0]["cik"] == cik and all(c["match"] >= 2 for c in out["candidates"])
    assert res["status"] == "ambiguous" and res["candidate"] is None and res["message"] == resolve.MESSAGES["similar"]


def test_spelling_is_only_tried_when_nothing_matches():
    search.set_source(LocalStub(filers=FILERS, advisers=ADVISERS, filings={**FILINGS, 77: summary(0)},
                                entities={**ENTITIES, "marlinn": [{"cik": 77, "name": "MARLINN HOLDINGS INC"}]}))
    out, _ = find("Marlinn")  # EDGAR 에 그 이름의 법인이 있으면 고치지 않는다
    assert "spelling" not in out and [c["cik"] for c in out["candidates"]] == [77]
    for typed in ("Zzyzx Partners", "Duquin", "Akre", "Wellington", "Qwrt"):  # 비슷한 낱말이 없거나, 이미 맞는 이름이 있다
        assert "spelling" not in find(typed)[0]
    t = time.monotonic()
    local = search._local["index"]
    assert local.respell(search.Name("Blakrock")) == "BLACKROCK" and local.respell(search.Name("Akre")) is None
    assert time.monotonic() - t < 0.3


# ---------------------------------------------------------------- 후보마다의 13F 보고 총액
def test_cover_totals_are_fetched_in_the_background_for_pickable_candidates_only():
    class Covers(LocalStub):
        def fetch_cover(self, cik, accession, filing_date):
            self.calls.append(("fetch_cover", cik))
            time.sleep(0.15)
            return {1422849: 700e9, 1422848: 500e9}.get(cik)

    src = Covers(filers=FILERS, advisers=ADVISERS, entities=ENTITIES, filings=FILINGS, covers={1562230: 160e9})
    search.set_source(src)
    first = search.search("Capital Group")
    by = {c["cik"]: c for c in first["candidates"]}
    assert first["pending"] is True and by[1562230]["value_13f_usd"] == 160e9 and by[1422849]["value_13f_usd"] is None
    out, _ = find("Capital Group")
    by = {c["cik"]: c for c in out["candidates"]}
    assert (by[1422849]["value_13f_usd"], by[1422848]["value_13f_usd"]) == (700e9, 500e9)
    assert [c["key"] for c in out["candidates"]] == [c["key"] for c in first["candidates"]]  # 총액이 와도 순서는 그대로
    out, _ = find("Pershing Square")
    fetched = [c[1] for c in src.calls if c[0] == "fetch_cover"]
    assert 2026053 in fetched and 1336528 not in fetched  # 고를 수 없는 법인(통지만 제출)의 표지는 받지 않는다
    assert len(fetched) == len(set(fetched))  # 같은 표지를 두 번 받지 않는다


def test_fetch_cover_reads_one_cover_page_and_fails_quietly_offline(tmp_path):
    src = search.SecSearchSource(SecClient(cache_dir=tmp_path, offline=True))
    acc, filed = "0001112520-24-000010", "2024-05-14"
    with pytest.raises(SecAccessError):  # 캐시에도 없고 SEC 에도 묻지 못한다
        src.fetch_cover(1112520, acc, filed)
    c = {"cik": 1112520, "status": "ready", "_accession": acc, "latest_13f_filed": filed, "crd": None}
    search.set_source(src)
    assert search._enrich(src, [c]) is True  # 뒤에서 받는 중
    for _ in range(40):
        if not search._enrich(src, [c]):
            break
        time.sleep(0.05)
    assert c["value_13f_usd"] is None and search._enrich(src, [c]) is False  # 받지 못했으면 비워 두고, 곧바로 다시 묻지 않는다
    url = "https://www.sec.gov/Archives/edgar/data/1112520/000111252024000010/primary_doc.xml"
    xml = (ROOT / "tests/fixtures/sec/1112520/000111252024000010/primary_doc.xml").read_text(encoding="utf-8")
    src.client._write_cache(Fetched(url=url, fetched_at="2026-11-10T00:00:00+00:00", text=xml, from_cache=False))
    assert src.fetch_cover(1112520, acc, filed) == 12087745994.0


# ---------------------------------------------------------------- 표의 CIK 가 실제 색인과 맞는지(SEC 캐시가 있을 때만)
def test_brand_table_matches_the_real_filer_index():
    cache = Path(os.environ.get("DILIGENT_TEST_CACHE_DIR") or ROOT / "data" / "cache")
    path = cache / search.FILER_FILE
    if not path.exists():
        pytest.skip("SEC 캐시(data/cache)의 13F 제출 법인 색인이 없음")
    real = json.loads(path.read_text(encoding="utf-8"))["filers"]
    ciks = [cik for cik, *_ in search._BRANDS]
    assert len(ciks) == len(set(ciks))
    for cik, name, _, _ in search._BRANDS:
        if str(cik) in real:  # 색인에 있는 법인은 이름이 같아야 한다(다른 법인의 번호를 적지 않았는지)
            assert search.Name(real[str(cik)][0]).core == search.Name(name).core, (cik, name, real[str(cik)][0])
