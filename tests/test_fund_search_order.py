"""펀드 찾기의 순서와 안내(diligent/nport.py match_series, diligent/server.py 의 /api/funds/search). 네트워크 없이 확인한다."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from diligent import nport, server
from diligent.nport import FundClass, FundSeries

JS = Path(__file__).resolve().parent.parent / "web" / "assets" / "js"
NODE = shutil.which("node")


def fund(sid, name, registrant, *tickers):
    return FundSeries(series_id=sid, name=name, registrant_cik=1, registrant_name=registrant,
                      classes=tuple(FundClass(f"C{sid[1:]}{i}", t, t) for i, t in enumerate(tickers)))


CATALOG = {s.series_id: s for s in [
    fund("S000002839", "Vanguard 500 Index Fund", "VANGUARD INDEX FUNDS", "VFINX", "VOO"),
    fund("S000029722", "Vanguard S&P 500 Growth Index Fund", "VANGUARD ADMIRAL FUNDS", "VOOG"),
    fund("S000029723", "Vanguard S&P 500 Value Index Fund", "VANGUARD ADMIRAL FUNDS", "VOOV"),
    fund("S000042977", "ARK Innovation ETF", "ARK ETF Trust", "ARKK"),
    fund("S000042978", "ARK Blockchain & Fintech Innovation ETF", "ARK ETF Trust", "ARKF"),
    fund("S000060001", "American Beacon ARK Transformational Innovation Fund", "AMERICAN BEACON FUNDS", "ADNIX"),
    fund("S000090001", "Defiance Daily Target 3X Long GLD ETF", "ETF Series Solutions"),
    fund("S000090002", "3x GLD ETF", "Volatility Shares Trust"),
    fund("S000026760", "Akre Focus Fund", "PROFESSIONALLY MANAGED PORTFOLIOS", "AKREX"),
]}


def names(q):
    return [s.name for s in nport.match_series(CATALOG, q)]


def test_the_closest_name_comes_first():
    assert names("Vanguard 500") == ["Vanguard 500 Index Fund", "Vanguard S&P 500 Growth Index Fund", "Vanguard S&P 500 Value Index Fund"]
    assert names("ark innovation") == ["ARK Innovation ETF", "ARK Blockchain & Fintech Innovation ETF",
                                       "American Beacon ARK Transformational Innovation Fund"]
    assert names("VOO") == ["Vanguard 500 Index Fund"] and names("arkk") == ["ARK Innovation ETF"]  # 티커는 정확히


def test_notes_for_a_ticker_that_is_not_a_registered_fund_and_for_korean_fund_names():
    note = server._fund_search_note("GLD", nport.match_series(CATALOG, "GLD"))
    assert "‘GLD’ 티커의 펀드는 SEC 투자회사 목록에 없습니다" in note and "아래는 이름에 ‘GLD’가 들어간 다른 펀드입니다" in note
    assert server._fund_search_note("gld", nport.match_series(CATALOG, "gld")) == note
    # 그 티커의 펀드가 있거나, 운용사·브랜드 이름으로 찾은 것이면 안내하지 않는다
    for q in ("VOO", "ARK", "Akre", "Vanguard 500", "zzzz"):
        assert server._fund_search_note(q, nport.match_series(CATALOG, q)) is None
    assert server._fund_search_note("삼성 KODEX 200", []) == server.FUND_KOREAN_NOTE
    assert "미국 SEC에 등록된 펀드·ETF만" in server.FUND_KOREAN_NOTE
    assert server._fund_search_note("나스닥100", [CATALOG["S000002839"]]) is None  # 지수 이름으로 대표 ETF 를 찾았다


def test_search_endpoint_carries_the_korean_note(monkeypatch):
    monkeypatch.delenv("DILIGENT_PUBLIC_PORT", raising=False)
    body = TestClient(server.app).get("/api/funds/search", params={"q": "삼성 KODEX 200", "source": "fixture"}).json()
    assert body["candidates"] == [] and body["notice"] == server.FUND_KOREAN_NOTE


@pytest.mark.skipif(not NODE, reason="node 가 없음")
def test_fund_picker_does_not_preselect_under_a_not_listed_note():
    script = f"""
      globalThis.location = new URL('http://127.0.0.1/');
      const F = await import({json.dumps((JS / 'views' / 'newrun-fund.js').as_uri())});
      const items = [{{ series_id: 'S1' }}, {{ series_id: 'S2' }}];
      console.log(JSON.stringify([F.firstPick({{ candidates: items }}, items), F.firstPick({{ notice: 'GLD 없음' }}, items),
        F.firstPick({{ notice: 'SPY 안내' }}, [{{ series_id: 'IVV', hint: 'SPY 대신' }}]), F.firstPick(null, [])]));"""
    out = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
    assert json.loads(out.stdout) == ["S1", None, "IVV", None]
