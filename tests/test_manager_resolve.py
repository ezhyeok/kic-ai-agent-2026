"""목록에서 고르지 않고 적은 운용사 이름(diligent/resolve.py), 조사 에이전트의 운용사 검색(tools.search_manager)이 자동완성과 같은
순서(diligent/search.py: 최근 13F 제출 법인 → SEC 등록 투자자문사 → 이름이 맞는 정도)를 쓰는지."""

import asyncio
from pathlib import Path

from fastapi.testclient import TestClient

from diligent import agents, resolve, run, search
from diligent.edgar import Filing13F
from diligent.iapd import FirmHit
from diligent.sources import FixtureSource, SecSource
from diligent.tools import Investigation

FX = Path(__file__).parent / "fixtures" / "dev_manager"


def cand(cik, name, group, match, *, crd=None, status="ready", iapd_name=None, registration=None):
    return {"key": f"cik:{cik}" if cik else f"crd:{crd}", "cik": cik, "crd": crd, "name": name, "group": group,
            "match": match, "status": status, "selectable": status in ("ready", "stale"), "iapd_name": iapd_name,
            "registration": registration, "sec_number": "801-1" if crd else None, "alias": None,
            "filings_13f": None, "latest_13f_period": None}


def found(*cands, notice=None):
    return {"query": "q", "candidates": list(cands), "pending": False, "notice": notice, "sources": {}}


# ---------------------------------------------------------------- 이름 하나를 정하기
def test_resolution_rules():
    one = found(cand(1536411, "Duquesne Family Office LLC", "filer", 1),
                cand(917747, "DUQUESNE FUND LP", "other", 1, status="no_13f"),
                cand(1008925, "DUQUESNE CAPITAL MANAGEMENT L L C", "other", 1, status="stale"))
    r = resolve.from_search(one)
    assert r["status"] == "resolved" and r["candidate"]["cik"] == 1536411
    assert resolve.hint_of(r) == {"cik": 1536411, "by": "name", "name": "Duquesne Family Office LLC"}
    two = found(cand(1540358, "a16z Capital Management, L.L.C.", "filer", 1, crd=160489),
                cand(2009275, "a16z Perennial Management, L.P.", "filer", 1, crd=324429))
    r = resolve.from_search(two)
    assert r["status"] == "ambiguous" and [c["cik"] for c in r["candidates"]] == [1540358, 2009275]
    assert r["candidate"] is None and resolve.hint_of(r) is None and "여러 곳" in r["message"]
    exact = found(cand(1569205, "Fundsmith LLP", "filer", 0, crd=160365),
                  cand(1868537, "FUNDSMITH INVESTMENT SERVICES LTD.", "filer", 1, crd=310498))
    assert resolve.hint_of(resolve.from_search(exact)) == {"cik": 1569205, "crd": 160365, "by": "name", "name": "Fundsmith LLP"}
    partial = found(cand(1536411, "Duquesne Family Office LLC", "filer", 2))  # 'duq': 글자 앞부분만 맞는다
    r = resolve.from_search(partial)
    assert r["status"] == "ambiguous" and "앞부분만" in r["message"]
    assert resolve.from_search(found(cand(30573, "DUQUESNE LIGHT CO", "other", 0, status="no_13f")))["status"] == "none"
    assert resolve.from_search(found(notice="english"))["status"] == "none"
    building = found(cand(1, "X", None, 0, status="pending"), notice="filer_index_building")
    assert resolve.from_search(building)["status"] == "pending"
    legacy = found(cand(1, "X Capital", None, 0, status="ready"), notice="filer_index_unavailable")
    assert resolve.from_search(legacy)["status"] == "resolved"


def test_search_response_carries_the_resolution(monkeypatch):
    import diligent.server as server

    monkeypatch.delenv("DILIGENT_PUBLIC_PORT", raising=False)
    monkeypatch.setattr(server.manager_search, "search", lambda q, limit: found(
        cand(1540358, "a16z Capital Management, L.L.C.", "filer", 1), cand(2009275, "a16z Perennial Management, L.P.", "filer", 1)))
    body = TestClient(server.app).get("/api/managers/search?q=a16z").json()
    assert len(body["candidates"]) == 2 and body["resolution"]["status"] == "ambiguous"


# ---------------------------------------------------------------- 서버가 실행을 시작할 때
def test_server_resolves_a_free_typed_name_before_the_run(monkeypatch):
    calls = []

    def fake(name, **kw):
        calls.append(name)
        return resolve.from_search(found(cand(1536411, "Duquesne Family Office LLC", "filer", 1)))

    monkeypatch.setattr(resolve, "resolve_manager", fake)
    inv = Investigation(source=SecSource(client=object()), manager_query="Duquesne", thesis="t")
    asyncio.run(run.resolve_by_name(inv))
    assert inv.manager_hint == {"cik": 1536411, "by": "name", "name": "Duquesne Family Office LLC"} and calls == ["Duquesne"]
    assert "[이름으로 정한 법인] Duquesne Family Office LLC (CIK 1536411)" in agents._manager_hint(inv)
    picked = Investigation(source=SecSource(client=object()), manager_query="Akre", thesis="t", manager_hint={"cik": 1112520})
    asyncio.run(run.resolve_by_name(picked))  # 목록에서 고른 번호는 그대로
    assert picked.manager_hint == {"cik": 1112520} and calls == ["Duquesne"]
    fixture = Investigation(source=FixtureSource(FX), manager_query="Sample Value", thesis="t")
    asyncio.run(run.resolve_by_name(fixture))  # 가상 데이터는 SEC 에서 찾지 않는다
    assert fixture.manager_hint == {} and calls == ["Duquesne"]
    monkeypatch.setattr(resolve, "resolve_manager", lambda name, **kw: resolve.from_search(found(
        cand(1, "A Capital", "filer", 1), cand(2, "A Capital Partners", "filer", 1))))
    many = Investigation(source=SecSource(client=object()), manager_query="A Capital", thesis="t")
    asyncio.run(run.resolve_by_name(many))  # 여럿이면 정하지 않는다(조사 에이전트가 찾는다)
    assert many.manager_hint == {}


# ---------------------------------------------------------------- 조사 에이전트의 운용사 검색
class FakeSec(SecSource):
    """실데이터 소스 자리(네트워크 없음): 13F 공시 목록과 IAPD 이름 검색만."""

    def __init__(self):
        super().__init__(client=object())

    def list_13f_filings(self, cik):
        if cik == 1034524:
            return [Filing13F(cik, "13F-HR", "0001-26-1", "2026-08-10", "2026-06-30", "2026-08-10T10:00:00Z"),
                    Filing13F(cik, "13F-HR", "0001-26-0", "2026-05-12", "2026-03-31", "2026-05-12T10:00:00Z")]
        if cik == 1010422:
            return [Filing13F(cik, "13F-HR", "0002-08-1", "2008-11-10", "2008-09-30", "2008-11-10T10:00:00Z")]
        return []

    def search_firms(self, name):
        return [FirmHit(crd=108468, name="POLEN CAPITAL CREDIT, LLC", sec_number="801-2", scope="ACTIVE", has_disclosures=False),
                FirmHit(crd=330470, name="POLEN CAPITAL CLO MANAGEMENT, LLC", sec_number="801-3", scope="ACTIVE",
                        has_disclosures=False),
                FirmHit(crd=999, name="UNRELATED ADVISERS LLC", sec_number="801-9", scope="ACTIVE", has_disclosures=False),
                FirmHit(crd=7939, name="POLEN SECURITIES, LLC", sec_number="", scope="", has_disclosures=False)]


def test_agent_search_puts_the_recent_13f_filer_first_and_keeps_unrelated_firms_apart(monkeypatch):
    monkeypatch.setattr(search, "search", lambda q, limit: found(
        cand(1034524, "POLEN CAPITAL MANAGEMENT LLC", "filer", 1, crd=106093, iapd_name="POLEN CAPITAL MANAGEMENT, LLC",
             registration="sec"),
        cand(1010422, "Polen Capital Credit, LLC", "adviser", 1, crd=108468, status="stale", registration="sec",
             iapd_name="POLEN CAPITAL CREDIT, LLC"),
        cand(1641139, "Polen Victor A.", "other", 1, status="no_13f")))
    inv = Investigation(source=FakeSec(), manager_query="Polen", thesis="t")
    out = inv.search_manager({"name": "Polen"})
    assert [(e["cik"], e["filings_13f"], e["latest_13f_period"], e["recent_13f_filer"]) for e in out["edgar_entities"]] == [
        (1034524, 2, "2026-06-30", True)]
    assert [(e["cik"], e["latest_13f_period"]) for e in out["other_entities"]] == [(1010422, "2008-09-30"), (1641139, None)]
    assert [(f["crd"], f["cik"]) for f in out["iapd_firms"]] == [(106093, 1034524)]  # 그 13F 제출 법인과 이어진 자문사만
    # 이름만 비슷한 자문사는 따로(IAPD 이름 검색에서 이름이 검색어와 맞지 않거나 투자자문사 등록이 없는 법인은 뺀다)
    assert [f["crd"] for f in out["other_firms"]] == [108468, 330470]
    assert out["best_match"] == {"cik": 1034524, "name": "POLEN CAPITAL MANAGEMENT LLC", "crd": 106093}
    assert "recent_13f_filer" in out["hint"]
    tools = {t.name: t for t in inv.specs("investigator")}
    tools["search_manager"].handler({"name": "Polen"})
    assert 1034524 in inv._known_ids["cik"] and 106093 in inv._known_ids["crd"]


def test_past_dated_review_judges_recency_at_the_reference_date(monkeypatch):
    from datetime import date

    monkeypatch.setattr(search, "search", lambda q, limit: found(
        cand(1010422, "Polen Capital Credit, LLC", "adviser", 1, crd=108468, status="stale")))
    inv = Investigation(source=FakeSec(), manager_query="Polen", thesis="t", as_of=date(2008, 12, 31))
    out = inv.search_manager({"name": "Polen Capital Credit"})
    assert out["edgar_entities"][0]["recent_13f_filer"] is True  # 2008년 말 기준으로는 최근 13F 제출 법인이다


def test_fixture_runs_keep_the_source_search():
    inv = Investigation(source=FixtureSource(FX), manager_query="Sample Value", thesis="t")
    out = inv.search_manager({"name": "Sample Value"})
    assert [e["cik"] for e in out["edgar_entities"] if e["filings_13f"] > 0] == [9990001] and "other_entities" not in out
