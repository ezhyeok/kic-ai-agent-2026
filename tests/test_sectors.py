"""sectors.py: SIC → 넓은 업종 표, OpenFIGI 요청(10건 묶음·1분 25회 한도·영구 저장·보내는 값), 티커 → CIK → SIC 연결.

네트워크 없이 돈다: OpenFIGI 는 httpx.MockTransport, SEC 는 get() 만 흉내 내는 대역을 쓴다.
"""

import json

import httpx
import pytest

from diligent import sectors
from diligent.sec_client import Fetched, SecAccessError
from diligent.sectors import (FUND_KEY, OPENFIGI_URL, SECTORS, UNCLASSIFIED_KEY, OpenFigiClient, SecurityInfo,
                              SecurityMapper, _Throttle, classify, openfigi_job, sector_of_sic, ticker_key)


# ---------------------------------------------------------------- SIC → 넓은 업종
def test_sector_ranges_never_overlap_and_cover_every_sic_division():
    owner: dict[int, str] = {}
    for key, _, ranges, _ in SECTORS:
        for lo, hi in ranges:
            for code in range(lo, hi + 1):
                assert code not in owner, (code, key, owner.get(code))
                owner[code] = key
    # SIC 대분류 A~J 의 모든 코드(중분류 01~09, 10~17, 20~67, 70~89, 91~99)가 어느 한 업종에 들어간다
    for lo, hi in ((100, 999), (1000, 1799), (2000, 6799), (7000, 8999), (9100, 9999)):
        missing = [c for c in range(lo, hi + 1) if c not in owner]
        assert not missing, missing[:5]
    assert 6 <= len(SECTORS) <= 12  # 넓은 업종 열 개 안팎(+ 펀드·ETF, 분류 불가)


@pytest.mark.parametrize("sic,key", [
    ("2834", "health"), ("2836", "health"), ("3841", "health"), ("3851", "health"), ("8062", "health"),
    ("2821", "materials_mfg"), ("3312", "materials_mfg"), ("2911", "mining"), ("1311", "mining"),
    ("3571", "tech"), ("3674", "tech"), ("7372", "tech"), ("7370", "tech"),
    ("3711", "machinery_mfg"), ("3861", "machinery_mfg"), ("3829", "machinery_mfg"),
    ("2080", "consumer_mfg"), ("4911", "transport_utilities"), ("4813", "transport_utilities"),
    ("5812", "trade"), ("5961", "trade"), ("6021", "finance"), ("6798", "finance"), ("6770", "finance"),
    ("7389", "services"), ("8731", "services"), ("1531", "other"), ("9995", "other"), (100, "other"),
])
def test_sic_codes_map_to_documented_sectors(sic, key):
    assert sector_of_sic(sic)[0] == key


@pytest.mark.parametrize("sic", ["", None, "abc", "1850", "0050"])
def test_missing_or_unknown_sic_is_not_classified(sic):
    assert sector_of_sic(sic) is None


def test_sector_labels_are_korean_and_not_licensed_classification_names():
    labels = [label for _, label, _, _ in SECTORS] + [sectors.FUND_LABEL, sectors.UNCLASSIFIED_LABEL]
    assert len(set(labels)) == len(labels)
    for banned in ("에너지", "소재", "산업재", "경기소비재", "필수소비재", "헬스케어", "IT", "커뮤니케이션", "유틸리티",
                   "Energy", "Materials", "Industrials", "Consumer", "Health Care", "Information Technology", "Utilities"):
        assert not any(banned == label or banned in label.split("·") for label in labels), banned
    table = sectors.sector_table()
    assert table[-1]["key"] == UNCLASSIFIED_KEY and table[-2]["key"] == FUND_KEY
    assert all(r["basis"] for r in table) and table[0]["sic_ranges"] == ["1000-1499", "2900-2999"]


def test_classify_puts_funds_first_then_sic_then_unclassified_with_reason():
    assert classify(SecurityInfo("78462F103", security_type="ETP", sic="6726")).sector_key == FUND_KEY
    assert classify(SecurityInfo("X", security_type="Common Stock", sic="7372")).sector == "전자·컴퓨터·소프트웨어"
    no_sic = classify(SecurityInfo("X", cik=884394, sic=None))
    assert no_sic.sector_key == UNCLASSIFIED_KEY and "SIC 코드가 없음" in no_sic.reason
    assert "범위 밖" in classify(SecurityInfo("X", cik=1, sic="1850")).reason


# ---------------------------------------------------------------- OpenFIGI
def test_openfigi_job_sends_only_the_identifier():
    assert openfigi_job(" 037833100 ") == {"idType": "ID_CUSIP", "idValue": "037833100", "exchCode": "US"}
    assert openfigi_job("g1151c101") == {"idType": "ID_CINS", "idValue": "G1151C101", "exchCode": "US"}  # 미국 밖 발행인


def test_ticker_key_matches_openfigi_and_sec_share_class_spelling():
    assert ticker_key("BRK/B") == ticker_key("BRK-B") == ticker_key("brk.b") == "BRK-B"


class Clock:
    def __init__(self):
        self.now, self.slept = 1000.0, []

    def __call__(self):
        return self.now

    def sleep(self, s):
        self.slept.append(s)
        self.now += s


def _entry(cusip):
    return {"figi": "BBG" + cusip, "name": f"COMPANY {cusip}", "ticker": "T" + cusip[:4], "exchCode": "US",
            "securityType": "Common Stock", "marketSector": "Equity", "securityType2": "Common Stock"}


def _figi(tmp_path, handler, *, limit=25, offline=False):
    clock = Clock()
    http = httpx.Client(transport=httpx.MockTransport(handler), headers={"User-Agent": sectors.GENERIC_USER_AGENT})
    client = OpenFigiClient(tmp_path, offline=offline, http=http, clock=clock, sleep=clock.sleep, throttle=_Throttle(limit))
    return client, clock


def test_openfigi_batches_ten_jobs_sends_nothing_personal_and_caches_forever(tmp_path, monkeypatch):
    monkeypatch.setenv("SEC_USER_AGENT", "Example Person person@example.com")
    seen = []

    def handler(request: httpx.Request):
        jobs = json.loads(request.content)
        seen.append((request.method, str(request.url), jobs, dict(request.headers)))
        return httpx.Response(200, json=[{"data": [_entry(j["idValue"])]} if j["idValue"] != "000000000"
                                         else {"warning": "No identifier found."} for j in jobs])

    client, _ = _figi(tmp_path, handler)
    cusips = [f"{i:06d}104" for i in range(1, 23)] + ["000000000"]
    out = client.map(cusips)
    assert [len(jobs) for _, _, jobs, _ in seen] == [10, 10, 3]
    for method, url, jobs, headers in seen:
        assert method == "POST" and url == OPENFIGI_URL
        assert all(set(j) == {"idType", "idValue", "exchCode"} for j in jobs)
        assert "person@example.com" not in json.dumps(headers) and headers["user-agent"] == sectors.GENERIC_USER_AGENT
    assert out["000001104"]["response"]["data"][0]["ticker"] == "T0000"
    assert out["000000000"]["response"] == {"warning": "No identifier found."}  # '찾지 못함'도 저장한다
    assert (tmp_path / "openfigi" / "000000000.json").exists()
    again = client.map(cusips)  # 저장된 응답만 쓴다
    assert len(seen) == 3 and again == out and client.stats["cached"] == len(cusips)


def test_default_openfigi_client_uses_a_generic_user_agent(tmp_path, monkeypatch):
    monkeypatch.setenv("SEC_USER_AGENT", "Example Person person@example.com")
    ua = OpenFigiClient(tmp_path, offline=True)._http.headers["User-Agent"]
    assert ua == sectors.GENERIC_USER_AGENT and "@" not in ua


def test_openfigi_throttle_keeps_25_requests_per_minute(tmp_path):
    calls = []

    def handler(request):
        calls.append(clock())
        return httpx.Response(200, json=[{"data": [_entry(j["idValue"])]} for j in json.loads(request.content)])

    client, clock = _figi(tmp_path, handler, limit=2)
    client.map([f"{i:06d}104" for i in range(30)])  # 3건의 요청, 한도 2회/60초 → 세 번째는 60초 창이 지난 뒤
    assert len(calls) == 3 and calls[2] - calls[0] >= 60 and clock.slept


def test_openfigi_waits_once_on_429_then_retries(tmp_path):
    answers = [httpx.Response(429, headers={"ratelimit-reset": "7"}, json={"error": "Too Many Requests"}),
               httpx.Response(200, json=[{"data": [_entry("037833100")]}])]
    client, clock = _figi(tmp_path, lambda request: answers.pop(0))
    out = client.map(["037833100"])
    assert 7 in clock.slept and out["037833100"]["response"]["data"][0]["figi"] == "BBG037833100"


def test_openfigi_failure_is_reported_but_never_cached(tmp_path):
    def down(request):
        raise httpx.ConnectError("no route")

    client, _ = _figi(tmp_path, down)
    out = client.map(["037833100", "594918104"])
    assert all("연결하지 못함" in r["unavailable"] for r in out.values())
    assert not (tmp_path / "openfigi").exists() or not list((tmp_path / "openfigi").iterdir())
    client2, _ = _figi(tmp_path, lambda r: httpx.Response(200, json=[{"data": [_entry(j["idValue"])]}
                                                                      for j in json.loads(r.content)]))
    assert "response" in client2.map(["037833100"])["037833100"]  # 다음 호출 때 다시 묻는다


def test_openfigi_offline_mode_uses_only_saved_answers(tmp_path):
    def must_not_call(request):
        raise AssertionError("오프라인인데 요청함")

    client, _ = _figi(tmp_path, must_not_call, offline=True)
    assert "오프라인" in client.map(["037833100"])["037833100"]["unavailable"]


# ---------------------------------------------------------------- 티커 → CIK → SIC
class StubSec:
    """SecClient.get 대역: company_tickers.json 과 submissions JSON 을 돌려준다."""

    def __init__(self, tickers: dict, subs: dict, cache_dir=None):
        self.tickers, self.subs, self.cache_dir, self.offline = tickers, subs, cache_dir, False
        self.requested: list[str] = []

    def get(self, url, *, refresh=False):
        self.requested.append(url)
        if url == sectors.COMPANY_TICKERS_URL:
            body = self.tickers
        else:
            cik = int(url.rsplit("CIK", 1)[1][:10])
            if cik not in self.subs:
                raise SecAccessError(f"SEC에 해당 자료가 없음(404): {url}")
            body = self.subs[cik]
        return Fetched(url=url, fetched_at="2026-11-11T00:00:00+00:00", text=json.dumps(body), from_cache=False)


class StubFigi:
    def __init__(self, records):
        self.records, self.stats = records, {"requests": 0}

    def map(self, cusips):
        return {c: self.records.get(c, {"cusip": c, "unavailable": "OpenFIGI에 연결하지 못함: ConnectError"}) for c in cusips}


def _rec(cusip, ticker, security_type="Common Stock", name="X"):
    return {"cusip": cusip, "fetched_at": "2026-11-11T00:00:00+00:00",
            "response": {"data": [{"ticker": ticker, "exchCode": "US", "securityType": security_type,
                                   "securityType2": "Mutual Fund" if security_type == "ETP" else security_type,
                                   "marketSector": "Equity", "name": name}]}}


TICKERS = {"0": {"cik_str": 1067983, "ticker": "BRK-B", "title": "BERKSHIRE HATHAWAY INC"},
           "1": {"cik_str": 1141391, "ticker": "MA", "title": "Mastercard Inc"},
           "2": {"cik_str": 999, "ticker": "GONE", "title": "Gone Corp"}}
SUBS = {1067983: {"name": "BERKSHIRE HATHAWAY INC", "sic": "6331", "sicDescription": "Fire, Marine & Casualty Insurance"},
        1141391: {"name": "Mastercard Inc", "sic": "7389", "sicDescription": "Services-Business Services, NEC"}}
FIGI = {"084670702": _rec("084670702", "BRK/B"), "57636Q104": _rec("57636Q104", "MA"),
        "78462F103": _rec("78462F103", "SPY", "ETP"), "641069406": _rec("641069406", "NSRGY", "ADR"),
        "000000000": {"cusip": "000000000", "fetched_at": "t", "response": {"warning": "No identifier found."}},
        "111111111": _rec("111111111", "GONE")}


def test_mapper_links_openfigi_ticker_to_sec_cik_and_sic(tmp_path):
    sec = StubSec(TICKERS, SUBS, cache_dir=tmp_path)
    m = SecurityMapper(sec, figi=StubFigi(FIGI)).map(list(FIGI) + ["222222222"])
    brk = m.get("084670702")
    assert (brk.ticker, brk.cik, brk.sic, brk.sector) == ("BRK/B", 1067983, "6331", "금융·보험·부동산")
    assert m.get("57636Q104").sector == "기타 서비스" and m.get("57636Q104").company == "Mastercard Inc"
    assert m.get("78462F103").sector_key == FUND_KEY and m.get("78462F103").cik is None  # ETF 는 SEC 조회 없이 펀드·ETF
    assert "SEC 회사 목록에 없음" in m.get("641069406").reason  # SEC 에 등록하지 않은 장외 예탁증서
    assert "OpenFIGI에서 종목코드를 찾지 못함" in m.get("000000000").reason
    assert "SEC 회사 정보를 받지 못함" in m.get("111111111").reason
    assert "연결하지 못함" in m.get("222222222").reason and any("연결하지 못함" in n for n in m.notes)
    names = [s["name"] for s in m.sources]
    assert names[0].startswith("Bloomberg OpenFIGI") and "퍼블릭 도메인" in names[0]
    assert any("company_tickers" in n for n in names) and any("GICS" in n for n in names)
    # 회사별 SIC 는 작은 파일로 저장해, 새 실행에서는 submissions 원문을 다시 받지 않는다
    sec2 = StubSec(TICKERS, SUBS, cache_dir=tmp_path)
    SecurityMapper(sec2, figi=StubFigi(FIGI)).map(["084670702", "57636Q104"])
    assert sec2.requested == [sectors.COMPANY_TICKERS_URL]


def test_map_from_records_uses_the_same_sector_table():
    m = sectors.map_from_records(["A", "B"], {"A": {"ticker": "AA", "sic": "2834", "cik": 5}}, source_name="가상 업종 자료")
    assert m.get("A").sector == "의약품·의료" and m.get("A").cik == 5
    assert m.get("B").sector_key == UNCLASSIFIED_KEY and "가상 업종 자료에 없는 종목" in m.get("B").reason
