"""종목코드(CUSIP) → 넓은 업종. 공개 자료만 쓰고, 받은 자료는 디스크에 남긴다.

경로
1. CUSIP → 티커: Bloomberg 가 운영하는 OpenFIGI v3 매핑 API(POST https://api.openfigi.com/v3/mapping, 키 없이 사용).
   - 키 없이는 1분에 25회, 요청 한 번에 10건까지다. 10건씩 묶고, 최근 60초 요청 수를 세어 간격을 지킨다.
   - 미국 종합 시세(exchCode "US") 항목만 묻는다. 첫 글자가 영문인 종목코드(CINS, 미국 밖 발행인)는 ID_CINS 로 묻는다.
   - 응답은 종목코드마다 파일로 영구 저장한다(찾지 못했다는 응답도 저장, 연결 실패는 저장하지 않음).
   - 보내는 것은 종목코드뿐이다. User-Agent 는 일반 이름이며 SEC 연락처(.env)를 보내지 않는다.
   - OpenFIGI 이용 약관(https://www.openfigi.com/docs/terms-of-service, 2026-11-11 확인): FIGI 식별자는 퍼블릭 도메인으로
     공개돼 상업적 이용·재배포가 허용되고 출처 표시 의무는 없다. 'FIGI'·'OPENFIGI' 상표는 Bloomberg 의 보증을 암시하지 않게만 쓴다.
2. 티커 → CIK: SEC company_tickers.json (SecClient: 선언된 User-Agent, 원문 캐시).
3. CIK → SIC: data.sec.gov/submissions (SecClient). 고른 값(SIC, 회사명)은 작은 파일로 따로 저장해 다시 읽는다
   (원문은 회사에 따라 수 MB라 매번 해석하지 않으려고).
4. SIC → 넓은 업종: 아래 SECTORS 표. 미국 표준산업분류(SIC)의 대분류(Division)·중분류(Major Group) 구조를 따라
   DiliGent 가 정한 표이며, GICS 같은 사용권이 필요한 분류는 쓰지 않는다.

한계
- OpenFIGI 는 지금 거래되는 증권만 찾는다. 상장 폐지·합병으로 사라진 종목, SEC 에 등록하지 않은 장외 예탁증서(ADR) 등은
  '분류 불가'로 남고, 결과에 이유와 비중을 함께 적는다.
- 업종은 조회일 현재 SEC 에 등록된 SIC 다. 과거 시점 분석에서도 지금의 분류를 쓴다.
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path

import httpx

OPENFIGI_URL = "https://api.openfigi.com/v3/mapping"
OPENFIGI_JOBS_PER_REQUEST = 10  # 키 없이 요청 한 번에 담을 수 있는 건수
OPENFIGI_REQUESTS_PER_MINUTE = 25  # 키 없이 1분에 보낼 수 있는 요청 수
OPENFIGI_EXCH_CODE = "US"  # 미국 종합 시세
GENERIC_USER_AGENT = "DiliGent-Prototype/0.1 (research prototype)"  # 개인 정보 없는 일반 이름
COMPANY_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"

OPENFIGI_SOURCE = "Bloomberg OpenFIGI v3 매핑 API(키 없이 사용, FIGI 식별자는 퍼블릭 도메인)"
TICKERS_SOURCE = "SEC company_tickers.json(티커 → CIK)"
SIC_SOURCE = "SEC data.sec.gov submissions(CIK → SIC)"
TABLE_SOURCE = "SIC → 넓은 업종: DiliGent가 SIC 대분류·중분류 구조를 따라 정한 표(GICS 등 사용권이 필요한 분류가 아님)"

# ---------------------------------------------------------------- SIC → 넓은 업종
# (키, 이름, SIC 범위들(양 끝 포함), 근거). 범위는 서로 겹치지 않는다(tests/test_sectors.py 가 확인).
# 대분류 A~J 를 기본으로 하되, 제조업(D)과 서비스업(I)은 너무 넓어 중분류로 나누고, 의약품·의료와 전자·소프트웨어는
# 대분류를 넘어 묶었다. 작은 대분류(A 농림어업, C 건설, J 공공)는 하나로 합쳤다.
SECTORS: tuple[tuple[str, str, tuple[tuple[int, int], ...], str], ...] = (
    ("mining", "광업·석유정제", ((1000, 1499), (2900, 2999)),
     "대분류 B 광업(원유·가스 채굴 포함), 중분류 29 석유 정제"),
    ("consumer_mfg", "식품·생활용품 제조", ((2000, 2399), (2500, 2599), (2700, 2799), (3100, 3199), (3900, 3999)),
     "중분류 20 식품, 21 담배, 22 섬유, 23 의류, 25 가구, 27 인쇄·출판, 31 가죽, 39 기타 제조"),
    ("materials_mfg", "화학·금속 제조", ((2400, 2499), (2600, 2699), (2800, 2829), (2840, 2899), (3000, 3099),
                                   (3200, 3399)),
     "중분류 24 목재, 26 종이, 28 화학(소분류 283 의약품 제외), 30 고무·플라스틱, 32 요업·유리, 33 1차 금속"),
    ("health", "의약품·의료", ((2830, 2839), (3840, 3851), (8000, 8099)),
     "소분류 283 의약품, 384 의료기기, 3851 안과용품, 중분류 80 보건 서비스"),
    ("tech", "전자·컴퓨터·소프트웨어", ((3570, 3579), (3600, 3699), (7370, 7379)),
     "소분류 357 컴퓨터·사무기기, 중분류 36 전자·전기 장비(반도체 포함), 소분류 737 소프트웨어·정보처리 서비스"),
    ("machinery_mfg", "기계·운송장비 제조", ((3400, 3569), (3580, 3599), (3700, 3839), (3852, 3899)),
     "중분류 34 금속 가공, 35 기계(357 제외), 37 운송장비, 38 계측·광학기기(384, 3851 제외)"),
    ("transport_utilities", "운수·통신·전기가스", ((4000, 4999),),
     "대분류 E 운수·통신·전기·가스·위생 서비스"),
    ("trade", "도소매·음식점", ((5000, 5999),), "대분류 F 도매, G 소매(음식점 포함)"),
    ("finance", "금융·보험·부동산", ((6000, 6799),), "대분류 H 금융·보험·부동산(리츠 포함)"),
    ("services", "기타 서비스", ((7000, 7369), (7380, 7999), (8100, 8999)),
     "대분류 I 서비스(소분류 737, 중분류 80 제외)"),
    ("other", "농림어업·건설·공공", ((100, 999), (1500, 1799), (9100, 9999)),
     "대분류 A 농림어업, C 건설, J 공공 행정·분류 불가 사업체"),
)
FUND_KEY, FUND_LABEL = "fund", "펀드·ETF"
FUND_BASIS = "OpenFIGI 증권 종류가 상장지수상품(ETP)이나 펀드인 종목(여러 업종이 섞여 있어 업종으로 나누지 않음)"
UNCLASSIFIED_KEY, UNCLASSIFIED_LABEL = "unclassified", "분류 불가"
UNCLASSIFIED_BASIS = "공개 자료로 업종을 찾지 못한 종목(이유는 종목별로 적음)"
# OpenFIGI securityType / securityType2 가 이 값이면 펀드·ETF 로 본다(SIC 보다 먼저)
FUND_SECURITY_TYPES = frozenset({"ETP", "CLOSED-END FUND", "OPEN-END FUND", "MUTUAL FUND", "UNIT INV TST", "UNIT TRUST",
                                 "FUND OF FUNDS", "ETF"})

SECTOR_LABELS = {key: label for key, label, _, _ in SECTORS} | {FUND_KEY: FUND_LABEL,
                                                                  UNCLASSIFIED_KEY: UNCLASSIFIED_LABEL}
SECTOR_ORDER = [key for key, _, _, _ in SECTORS] + [FUND_KEY, UNCLASSIFIED_KEY]


def sector_table() -> list[dict]:
    """화면·문서용 업종 정의표: 이름, SIC 범위, 근거."""
    rows = [{"key": key, "label": label, "sic_ranges": [f"{lo:04d}-{hi:04d}" for lo, hi in ranges], "basis": basis}
            for key, label, ranges, basis in SECTORS]
    rows.append({"key": FUND_KEY, "label": FUND_LABEL, "sic_ranges": [], "basis": FUND_BASIS})
    rows.append({"key": UNCLASSIFIED_KEY, "label": UNCLASSIFIED_LABEL, "sic_ranges": [], "basis": UNCLASSIFIED_BASIS})
    return rows


def sector_of_sic(sic) -> tuple[str, str] | None:
    """SIC 코드(문자열·숫자) → (업종 키, 이름). 비었거나 표에 없으면 None."""
    try:
        code = int(str(sic).strip())
    except (TypeError, ValueError):
        return None
    for key, label, ranges, _ in SECTORS:
        if any(lo <= code <= hi for lo, hi in ranges):
            return key, label
    return None


def is_fund_type(*security_types: str | None) -> bool:
    return any((t or "").strip().upper() in FUND_SECURITY_TYPES for t in security_types)


# ---------------------------------------------------------------- 결과 모양
@dataclass(frozen=True)
class SecurityInfo:
    """종목코드 하나의 공개 식별 정보와 넓은 업종."""

    cusip: str
    ticker: str | None = None
    name: str | None = None  # OpenFIGI 이름
    security_type: str | None = None  # OpenFIGI securityType (Common Stock, ADR, ETP, REIT ...)
    security_type2: str | None = None
    cik: int | None = None
    company: str | None = None  # SEC 등록 회사명
    sic: str | None = None
    sic_description: str | None = None
    sector_key: str = UNCLASSIFIED_KEY
    sector: str = UNCLASSIFIED_LABEL
    reason: str = ""  # 분류 불가일 때 이유(담당자용 한국어)

    @property
    def classified(self) -> bool:
        return self.sector_key != UNCLASSIFIED_KEY


@dataclass
class SectorMap:
    """여러 종목코드의 업종과 자료 출처."""

    securities: dict[str, SecurityInfo] = field(default_factory=dict)
    sources: list[dict] = field(default_factory=list)  # {"name", "url", "fetched_at", "detail"}
    notes: list[str] = field(default_factory=list)
    stats: dict = field(default_factory=dict)  # 요청 수·캐시 사용 수 등

    def get(self, cusip: str) -> SecurityInfo:
        c = (cusip or "").strip().upper()
        return self.securities.get(c) or SecurityInfo(c, reason="업종 자료를 조회하지 않음")


def classify(info: SecurityInfo) -> SecurityInfo:
    """SecurityInfo 의 증권 종류·SIC 로 업종을 정한다(펀드·ETF → SIC 표 → 분류 불가)."""
    if is_fund_type(info.security_type, info.security_type2):
        return replace(info, sector_key=FUND_KEY, sector=FUND_LABEL, reason="")
    hit = sector_of_sic(info.sic)
    if hit:
        return replace(info, sector_key=hit[0], sector=hit[1], reason="")
    reason = info.reason
    if not reason:
        reason = "SEC에 등록된 SIC 코드가 없음" if info.cik and not (info.sic or "").strip() else \
            f"SIC 코드 {info.sic}가 업종표 범위 밖" if info.sic else "업종을 찾지 못함"
    return replace(info, sector_key=UNCLASSIFIED_KEY, sector=UNCLASSIFIED_LABEL, reason=reason)


def unclassified_map(cusips: Iterable[str], reason: str) -> SectorMap:
    """모든 종목이 분류 불가인 결과(업종 자료를 주지 않는 데이터 소스용)."""
    return SectorMap({c: SecurityInfo(c, reason=reason) for c in _clean(cusips)}, notes=[reason])


def map_from_records(cusips: Iterable[str], records: dict, *, source_name: str, url: str | None = None,
                     fetched_at: str | None = None) -> SectorMap:
    """저장해 둔 종목 정보(가상 데이터 등) {cusip: {ticker, name, security_type, cik, company, sic, sic_description}} → SectorMap."""
    out: dict[str, SecurityInfo] = {}
    for c in _clean(cusips):
        rec = records.get(c)
        if rec is None:
            out[c] = SecurityInfo(c, reason=f"{source_name}에 없는 종목")
            continue
        known = {k: rec.get(k) for k in ("ticker", "name", "security_type", "security_type2", "company",
                                         "sic_description")}
        out[c] = classify(SecurityInfo(c, cik=int(rec["cik"]) if rec.get("cik") else None,
                                       sic=str(rec["sic"]) if rec.get("sic") not in (None, "") else None,
                                       reason=rec.get("reason") or "", **known))
    return SectorMap(out, sources=[{"name": source_name, "url": url, "fetched_at": fetched_at}])


def _clean(cusips: Iterable[str]) -> list[str]:
    return sorted({(c or "").strip().upper() for c in cusips if (c or "").strip()})


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


# ---------------------------------------------------------------- OpenFIGI
class OpenFigiError(RuntimeError):
    """OpenFIGI 요청 실패(연결, 한도 초과가 이어짐, 예상하지 못한 응답)."""


class _Throttle:
    """최근 window 초 안에 보낸 요청이 limit 개 미만이 되도록 기다린다(같은 프로세스 안에서 공유)."""

    def __init__(self, limit: int, window: float = 60.0):
        self.limit, self.window = limit, window
        self._sent: deque[float] = deque()
        self._lock = threading.Lock()

    def wait(self, clock: Callable[[], float], sleep: Callable[[float], None]) -> None:
        with self._lock:
            while True:
                now = clock()
                while self._sent and now - self._sent[0] >= self.window:
                    self._sent.popleft()
                if len(self._sent) < self.limit:
                    self._sent.append(now)
                    return
                sleep(self.window - (now - self._sent[0]) + 0.05)


_OPENFIGI_THROTTLE = _Throttle(OPENFIGI_REQUESTS_PER_MINUTE)  # 한도는 접속 주소 단위라 프로세스 전체가 나눠 쓴다


def openfigi_job(cusip: str) -> dict:
    """OpenFIGI 매핑 요청 한 건. 종목코드 외에는 아무것도 보내지 않는다."""
    c = cusip.strip().upper()
    return {"idType": "ID_CINS" if c[:1].isalpha() else "ID_CUSIP", "idValue": c, "exchCode": OPENFIGI_EXCH_CODE}


def pick_entry(response: dict) -> dict | None:
    """OpenFIGI 한 건의 응답에서 쓸 항목: 미국 종합 시세(US) → 주식 시장 구분 → 첫 항목."""
    data = response.get("data") or []
    for pred in (lambda d: d.get("exchCode") == OPENFIGI_EXCH_CODE, lambda d: d.get("marketSector") == "Equity",
                 lambda d: True):
        hit = next((d for d in data if pred(d)), None)
        if hit:
            return hit
    return None


class OpenFigiClient:
    """OpenFIGI v3 매핑(키 없이). 10건씩 묶어 보내고, 1분 25회 한도를 지키며, 종목코드별 응답을 영구 저장한다."""

    def __init__(self, cache_dir: str | Path | None = None, *, offline: bool | None = None,
                 http: httpx.Client | None = None, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep, throttle: _Throttle | None = None,
                 jobs_per_request: int = OPENFIGI_JOBS_PER_REQUEST, timeout: float = 30.0):
        base = Path(cache_dir or os.environ.get("DILIGENT_CACHE_DIR", "data/cache"))
        self.cache_dir = base / "openfigi"
        self.offline = offline if offline is not None else os.environ.get("DILIGENT_OFFLINE") == "1"
        self._http = http or httpx.Client(timeout=timeout, headers={"User-Agent": GENERIC_USER_AGENT})
        self._clock, self._sleep = clock, sleep
        self._throttle = throttle or _OPENFIGI_THROTTLE
        self.jobs_per_request = jobs_per_request
        self.stats = {"requests": 0, "cached": 0, "fetched": 0, "unavailable": 0}

    def _path(self, cusip: str) -> Path:
        return self.cache_dir / f"{cusip}.json"

    def cached(self, cusip: str) -> dict | None:
        path = self._path(cusip)
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def _save(self, rec: dict) -> None:
        path = self._path(rec["cusip"])
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.part")
        tmp.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)

    def _post(self, jobs: list[dict]) -> list:
        for attempt in range(2):
            self._throttle.wait(self._clock, self._sleep)
            self.stats["requests"] += 1
            try:
                resp = self._http.post(OPENFIGI_URL, json=jobs)
            except httpx.HTTPError as e:
                raise OpenFigiError(f"OpenFIGI에 연결하지 못함: {type(e).__name__}") from e
            if resp.status_code == 429 and attempt == 0:  # 다른 프로세스와 한도를 나눠 쓴 경우: 한 번 기다렸다 다시
                try:
                    wait = float(resp.headers.get("ratelimit-reset") or resp.headers.get("retry-after") or 60)
                except ValueError:
                    wait = 60.0
                self._sleep(min(max(wait, 1.0), 61.0))
                continue
            if resp.status_code != 200:
                raise OpenFigiError(f"OpenFIGI 응답 {resp.status_code}")
            try:
                items = resp.json()
            except ValueError as e:
                raise OpenFigiError("OpenFIGI 응답을 해석하지 못함") from e
            if not isinstance(items, list) or len(items) != len(jobs):
                raise OpenFigiError("OpenFIGI 응답 건수가 요청과 다름")
            return items
        raise OpenFigiError("OpenFIGI 요청 한도 초과가 이어짐")

    def map(self, cusips: Iterable[str]) -> dict[str, dict]:
        """CUSIP → 저장 기록 {"cusip", "job", "response", "fetched_at", "url"} 또는 실패 기록 {"cusip", "unavailable": 이유}."""
        out: dict[str, dict] = {}
        todo: list[str] = []
        for c in _clean(cusips):
            rec = self.cached(c)
            if rec is not None:
                out[c] = rec
                self.stats["cached"] += 1
            else:
                todo.append(c)
        if todo and self.offline:
            for c in todo:
                out[c] = {"cusip": c, "unavailable": "오프라인 모드라 OpenFIGI에 묻지 않음(저장된 응답 없음)"}
            self.stats["unavailable"] += len(todo)
            return out
        failure = None
        for i in range(0, len(todo), self.jobs_per_request):
            batch = todo[i:i + self.jobs_per_request]
            if failure is None:
                jobs = [openfigi_job(c) for c in batch]
                try:
                    items = self._post(jobs)
                except OpenFigiError as e:
                    failure = str(e)  # 연결이 안 되면 나머지는 묻지 않는다(다음 호출 때 다시 묻는다)
                else:
                    fetched_at = _now()
                    for c, job, item in zip(batch, jobs, items):
                        if not isinstance(item, dict) or not ({"data", "warning", "error"} & set(item)):
                            out[c] = {"cusip": c, "unavailable": "OpenFIGI 응답 형식을 해석하지 못함"}
                            continue
                        rec = {"cusip": c, "job": job, "response": item, "fetched_at": fetched_at, "url": OPENFIGI_URL}
                        self._save(rec)
                        out[c] = rec
                        self.stats["fetched"] += 1
                    continue
            for c in batch:
                out[c] = {"cusip": c, "unavailable": failure}
            self.stats["unavailable"] += len(batch)
        return out


# ---------------------------------------------------------------- SEC: 티커 → CIK → SIC
def ticker_key(ticker: str) -> str:
    """티커 비교용: OpenFIGI 'BRK/B' 와 SEC 'BRK-B' 를 같게 본다."""
    return (ticker or "").strip().upper().replace("/", "-").replace(".", "-").replace(" ", "-")


class SecurityMapper:
    """CUSIP → 티커(OpenFIGI) → CIK(SEC 회사 목록) → SIC(SEC submissions) → 넓은 업종.

    client: SecClient(또는 같은 get() 을 가진 대역). figi: OpenFigiClient. 없으면 client 의 캐시 폴더·오프라인 설정으로 만든다.
    """

    def __init__(self, client, figi: OpenFigiClient | None = None):
        self.client = client
        cache_dir = getattr(client, "cache_dir", None)
        self.figi = figi or OpenFigiClient(cache_dir, offline=getattr(client, "offline", None))
        self._sic_dir = Path(cache_dir) / "sec_sic" if cache_dir else None
        self._tickers: dict[str, tuple[int, str]] | None = None
        self._tickers_meta: dict = {}
        self._sic_memo: dict[int, dict] = {}
        self.stats = {"sic_fetched": 0, "sic_cached": 0, "sic_failed": 0}

    # -- 티커 → CIK
    def _ticker_table(self) -> dict[str, tuple[int, str]]:
        if self._tickers is None:
            fetched = self.client.get(COMPANY_TICKERS_URL)
            table: dict[str, tuple[int, str]] = {}
            for row in (fetched.json() or {}).values():
                key = ticker_key(str(row.get("ticker") or ""))
                if key and key not in table:
                    table[key] = (int(row["cik_str"]), str(row.get("title") or ""))
            self._tickers = table
            self._tickers_meta = {"url": COMPANY_TICKERS_URL, "fetched_at": fetched.fetched_at}
        return self._tickers

    # -- CIK → SIC
    def _sic(self, cik: int) -> dict:
        """{"sic", "sic_description", "company", "url", "fetched_at"}. 받지 못하면 {"error": 이유}."""
        if cik in self._sic_memo:
            return self._sic_memo[cik]
        path = self._sic_dir / f"{cik}.json" if self._sic_dir else None
        rec = None
        if path is not None and path.exists():
            try:
                rec = json.loads(path.read_text(encoding="utf-8"))
                self.stats["sic_cached"] += 1
            except (OSError, ValueError):
                rec = None
        if rec is None:
            url = SUBMISSIONS_URL.format(cik=cik)
            try:
                fetched = self.client.get(url)
                sub = fetched.json()
            except Exception as e:  # noqa: BLE001 - SEC 접근 실패·형식 오류는 '분류 불가'의 이유로 남긴다
                self.stats["sic_failed"] += 1
                rec = {"error": f"SEC 회사 정보를 받지 못함({type(e).__name__})"}
                self._sic_memo[cik] = rec
                return rec
            rec = {"cik": cik, "sic": str(sub.get("sic") or "").strip() or None,
                   "sic_description": (sub.get("sicDescription") or "").strip() or None,
                   "company": sub.get("name"), "url": url, "fetched_at": fetched.fetched_at}
            self.stats["sic_fetched"] += 1
            if path is not None:
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.part")
                tmp.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
                tmp.replace(path)
        self._sic_memo[cik] = rec
        return rec

    def map(self, cusips: Iterable[str]) -> SectorMap:
        wanted = _clean(cusips)
        figi = self.figi.map(wanted)
        notes: list[str] = []
        try:
            tickers = self._ticker_table()
        except Exception as e:  # noqa: BLE001
            tickers = {}
            notes.append(f"SEC 회사 목록(company_tickers.json)을 받지 못해 티커로 CIK를 찾지 못함({type(e).__name__})")
        out: dict[str, SecurityInfo] = {}
        sic_times: list[str] = []
        for c in wanted:
            rec = figi.get(c) or {}
            if "unavailable" in rec:
                out[c] = SecurityInfo(c, reason=rec["unavailable"])
                continue
            entry = pick_entry(rec.get("response") or {})
            if entry is None:
                why = (rec.get("response") or {}).get("warning") or (rec.get("response") or {}).get("error") or ""
                out[c] = SecurityInfo(c, reason="OpenFIGI에서 종목코드를 찾지 못함(상장 폐지·합병·종목코드 변경으로 지금은 "
                                                "쓰이지 않는 종목코드일 수 있음)"
                                      + (f": {why}" if why and "No identifier" not in why else ""))
                continue
            info = SecurityInfo(c, ticker=entry.get("ticker"), name=entry.get("name"),
                                security_type=entry.get("securityType"), security_type2=entry.get("securityType2"))
            if is_fund_type(info.security_type, info.security_type2):
                out[c] = classify(info)
                continue
            hit = tickers.get(ticker_key(info.ticker or ""))
            if hit is None:
                why = "티커가 SEC 회사 목록에 없음(SEC에 등록하지 않은 장외 예탁증서 등)" if tickers else \
                    "SEC 회사 목록을 받지 못함"
                out[c] = classify(replace(info, reason=why))
                continue
            cik, title = hit
            sic = self._sic(cik)
            if "error" in sic:
                out[c] = classify(replace(info, cik=cik, company=title, reason=sic["error"]))
                continue
            if sic.get("fetched_at"):
                sic_times.append(sic["fetched_at"])
            out[c] = classify(replace(info, cik=cik, company=sic.get("company") or title, sic=sic.get("sic"),
                                      sic_description=sic.get("sic_description")))
        figi_times = sorted(r["fetched_at"] for r in figi.values() if r.get("fetched_at"))
        sources = [
            {"name": OPENFIGI_SOURCE, "url": OPENFIGI_URL,
             "fetched_at": (f"{figi_times[0]} ~ {figi_times[-1]}" if len(set(figi_times)) > 1 else
                            figi_times[0] if figi_times else None),
             "detail": "종목코드만 보냄(일반 User-Agent). 종목코드별 응답을 영구 저장"},
            {"name": TICKERS_SOURCE, "url": self._tickers_meta.get("url", COMPANY_TICKERS_URL),
             "fetched_at": self._tickers_meta.get("fetched_at")},
            {"name": SIC_SOURCE, "url": "https://data.sec.gov/submissions/",
             "fetched_at": (f"{min(sic_times)} ~ {max(sic_times)}" if len(set(sic_times)) > 1 else
                            sic_times[0] if sic_times else None)},
            {"name": TABLE_SOURCE, "url": None, "fetched_at": None},
        ]
        unavailable = sorted({i.reason for i in out.values() if i.reason.startswith(("OpenFIGI에 연결", "OpenFIGI 응답",
                                                                                     "OpenFIGI 요청", "오프라인"))})
        notes += [f"일부 종목은 업종을 조회하지 못함: {r}" for r in unavailable]
        return SectorMap(out, sources=sources, notes=notes, stats={**self.figi.stats, **self.stats})
