"""Form ADV 를 데이터 소스 계층으로 내보내는 부분과 SecClient 의 이진 받기."""

from datetime import date
from pathlib import Path

import httpx

from diligent.sec_client import THROTTLE_FILE
import pytest

from diligent import adv
from diligent.sec_client import SecAccessError, SecClient
from diligent.sources import DataSource, FixtureSource, SecSource

FX = Path(__file__).parent / "fixtures"


# --- 가상 데이터 소스 ----------------------------------------------------------
@pytest.fixture
def fixture_source():
    return FixtureSource(FX / "dev_manager")


def test_fixture_part1(fixture_source):
    part = fixture_source.get_adv_part1(999001)
    assert isinstance(part, adv.AdvPart1) and part.crd == 999001
    assert (part.name, part.filing_date) == ("SAMPLE VALUE PARTNERS LLC", "2026-03-28")
    assert part.filing_date == fixture_source.get_firm_profile(999001).adv_filing_date
    assert part.raum_discretionary_usd + part.raum_non_discretionary_usd == part.raum_total_usd == 2_650_000_000
    assert (part.accounts_total, part.employees, part.employees_investment) == (64, 18, 7)
    assert (part.sma_borrowings, part.sma_derivatives, part.item11_yes) == (False, False, [])
    assert list(part.item11) == adv.ITEM11_KEYS
    assert [type(o) for o in part.owners] == [adv.AdvOwner] * 3 and part.owners[0].crd == 9990101
    assert part.source_url == "fixture://dev_manager/adv/999001" and part.fetched_at == "2026-11-10T00:00:00+00:00"
    assert sum(part.sma_asset_mix["end_of_year"].values()) == 100


def test_fixture_part1_respects_as_of(fixture_source):
    assert fixture_source.get_adv_part1(999001, as_of=date(2026, 3, 28)).raum_total_usd == 2_650_000_000
    early = fixture_source.get_adv_part1(999001, as_of="2026-03-27")
    assert early.raum_total_usd is None and early.owners is None and early.filing_date is None
    assert "2026-03-27" in early.parse_notes[0]


def test_fixture_history(fixture_source):
    hist = fixture_source.adv_history(999001)
    assert [s.requested_date for s in hist] == [d.isoformat() for d in adv.quarter_ends("2026-11-10")]
    assert all(isinstance(s, adv.AdvSnapshot) and s.in_file and s.file_date <= s.requested_date for s in hist)
    assert [s.raum_total_usd for s in hist] == [2_420_000_000] * 2 + [2_565_000_000] * 4 + [2_650_000_000] * 2
    assert [s.adv_filing_date for s in hist][-1] == "2026-03-28"

    # as_of: 그 뒤 자료는 쓰지 않는다. 자료가 없는 시점은 값 없이 사유만.
    past = fixture_source.adv_history(999001, ["2024-06-30", "2026-09-30"], as_of=date(2025, 5, 10))
    assert (past[0].in_file, past[0].raum_total_usd) == (False, None) and past[0].notes
    assert (past[1].file_date, past[1].adv_filing_date, past[1].raum_total_usd) == ("2025-03-01", "2024-03-27", 2_420_000_000)

    ratio = adv.coverage_13f_ratio(2_133_025_872, hist[-1].raum_total_usd)  # 가상 13F 평가액 ÷ 가상 RAUM
    assert ratio == pytest.approx(0.805, abs=1e-3)


def test_sources_without_adv_return_none_or_empty(fixture_source):
    assert fixture_source.get_adv_part1(123) is None and fixture_source.adv_history(123) == []
    other = FixtureSource(FX / "amend_manager") if (FX / "amend_manager" / "manifest.json").exists() else None
    if other is not None:  # adv.json 이 없는 가상 데이터 폴더
        assert other.get_adv_part1(999001) is None and other.adv_history(999001) == []

    class Minimal(DataSource):  # ADV 를 지원하지 않는 소스: 기본 구현
        name, synthetic = "minimal", True

    assert Minimal().get_adv_part1(1) is None and Minimal().adv_history(1) == []


def test_sec_source_delegates_to_adv(monkeypatch):
    calls = []
    monkeypatch.setattr(adv, "get_adv_part1", lambda client, crd, as_of=None: calls.append(("part1", crd, as_of)) or "P")
    monkeypatch.setattr(adv, "adv_history", lambda client, crd, dates=None, as_of=None: calls.append(("hist", crd, dates, as_of)) or ["H"])
    src = SecSource(client=object())
    assert src.get_adv_part1(109242, as_of="2026-06-30") == "P"
    assert src.adv_history(109242, ["2026-06-30"], as_of="2026-06-30") == ["H"]
    assert calls == [("part1", 109242, "2026-06-30"), ("hist", 109242, ["2026-06-30"], "2026-06-30")]


# --- SecClient.get_bytes -------------------------------------------------------
def client_with(tmp_path, handler, **kw) -> SecClient:
    c = SecClient(user_agent="test", cache_dir=tmp_path / "cache", offline=False, min_interval=0, **kw)
    c._http = httpx.Client(transport=httpx.MockTransport(handler))
    return c


def test_get_bytes_caches_raw_file(tmp_path):
    body = b"%PDF-1.4\n" + bytes(range(256)) * 40  # 글로 바꾸면 깨지는 바이트
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, content=body, headers={"content-type": "application/pdf"})

    c = client_with(tmp_path, handler)
    first = c.get_bytes("https://example.test/a.pdf")
    assert (first.from_cache, first.size, first.content_type, first.read()) == (False, len(body), "application/pdf", body)
    assert first.path.is_file() and first.path.parent.parent == tmp_path / "cache"
    again = c.get_bytes("https://example.test/a.pdf")
    assert (again.from_cache, again.fetched_at, again.read()) == (True, first.fetched_at, body)
    assert len(seen) == 1

    c.get_bytes("https://example.test/a.pdf", refresh=True)
    assert len(seen) == 2

    offline = SecClient(user_agent="test", cache_dir=tmp_path / "cache", offline=True)
    assert offline.get_bytes("https://example.test/a.pdf").read() == body
    with pytest.raises(SecAccessError):
        offline.get_bytes("https://example.test/other.pdf")
    assert not list((tmp_path / "cache").rglob("*.part"))


def test_get_bytes_errors_leave_no_cache(tmp_path):
    def handler(request):
        if request.url.path == "/missing":
            return httpx.Response(404, text="not found")
        if request.url.path == "/blocked":
            return httpx.Response(403, text="Your Request Originates from an Undeclared Automated Tool")
        return httpx.Response(503, text="busy")

    c = client_with(tmp_path, handler)
    with pytest.raises(SecAccessError, match="404"):
        c.get_bytes("https://example.test/missing")
    with pytest.raises(SecAccessError, match="SEC_USER_AGENT"):
        c.get_bytes("https://example.test/blocked")
    with pytest.raises(httpx.HTTPStatusError):
        c.get_bytes("https://example.test/busy")
    # 요청 간격 파일(.sec-throttle)은 캐시 항목이 아니다
    assert not [p for p in (tmp_path / "cache").rglob("*") if p.is_file() and p.name != THROTTLE_FILE]


def test_text_and_binary_caches_do_not_collide(tmp_path):
    c = client_with(tmp_path, lambda request: httpx.Response(200, content=b"hello"))
    assert c.get("https://example.test/x").text == "hello"
    assert c.get_bytes("https://example.test/x").read() == b"hello"
    assert c.get("https://example.test/x").from_cache and c.get_bytes("https://example.test/x").from_cache
