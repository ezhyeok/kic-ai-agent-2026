"""Form N-PORT(등록 펀드의 월간 포트폴리오 보고서) 공개분(NPORT-P): 펀드 찾기, 순자산·월별 자금 유출입·월간 수익률·보유 종목.

자료와 그 한계
- 펀드 찾기(search_series): SEC '투자회사 시리즈·클래스 정보'(연도별 CSV: 등록 법인, 시리즈, 클래스, 티커)에서 이름·티커로
  후보를 찾는다. 운용사(투자자문사)와 펀드를 잇는 공식 연결표가 아니다. 이름이 비슷한 남의 펀드가 섞일 수 있고, 다른 회사
  이름을 단 위탁(sub-advised) 펀드는 운용사 이름으로 찾을 수 없다. 그래서 후보를 보여 주기만 하고 고르는 것은 에이전트가 한다.
- 공시 목록(list_filings): EDGAR 의 시리즈별 공시 목록(NPORT-P, NPORT-P/A, 접수 시각 포함). as_of 가 있으면 그날까지 접수된
  공시만 쓴다. 공개되는 것은 회계 분기의 셋째 달 보고서이고(분기말 + 약 60일 뒤 공개), 그 안에 세 달치 값이 들어 있다.
- 한 공시(parse_report): 총자산·부채·순자산(Item B.1, 보고 기준일 = 분기 마지막 날), 클래스별 월간 총수익률(Item B.5, 세 달,
  1번째 달이 가장 이른 달), 월별 판매·재투자·환매 금액(Item B.6), 보유 종목(Part C).
- 같은 보고 기준일에 정정(NPORT-P/A)이 있으면 as_of 까지 접수된 것 가운데 가장 늦은 공시를 쓴다(정정은 보고서 전체를 다시 낸다).

계산
- 순유출입 = 판매 + 재투자 − 환매, 순유출입 비율 = 순유출입 ÷ 직전 분기말 순자산. 등록 펀드 한 개의 값이며 운용사의
  별도 운용 계좌(일임 계좌)나 사모펀드는 들어 있지 않다.
- 회계연도가 12월이 아닌 펀드는 공시 분기가 달력 분기와 다르다(예: 7월 결산이면 1·4·7·10월 말). 13F(달력 분기)와 견주도록
  월별 값을 달력 분기로 다시 묶은 값도 낸다. 그때 비율의 분모는 분기 시작 전 마지막으로 공개된 순자산이며 그 날짜를 함께 적는다.
- 수익률: 월간 총수익률(소수, 0.0534 = 5.34%)과 달력 분기 복리 수익률((1+r1)(1+r2)(1+r3) − 1, 세 달이 모두 있을 때만).

읽지 못한 값은 추정하지 않고 None 으로 두며 이유를 notes 에 남긴다.
"""

from __future__ import annotations

import base64
import calendar
import csv
import hashlib
import io
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from lxml import etree

from .edgar import Filing13F, Holdings, Position
from .sec_client import SecAccessError, SecClient

SERIES_CLASS_PAGE = "https://www.sec.gov/data-research/sec-markets-data/investment-company-series-class-information"
SERIES_FILINGS = ("https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={key}&type={form}&dateb=&owner=include"
                  "&start={start}&count=40&output=atom")
PRIMARY_DOC = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/primary_doc.xml"
NPORT_FORMS = ("NPORT-P", "NPORT-P/A")

LARGE_GROSS_FLOW = 0.25  # 한 달 판매 또는 환매가 분모 순자산의 이 비율 이상이면 펀드 합병·전환·대형 고객 이동을 의심해 알린다
LIST_MAX_AGE = timedelta(days=1)  # 공시 목록·시리즈 목록 캐시를 다시 받기 전까지 쓰는 기간
_ATOM = "{http://www.w3.org/2005/Atom}"
_SERIES_ID = re.compile(r"S\d{9}")
_CLASS_ID = re.compile(r"C\d{9}")


class NportInputError(ValueError):
    """펀드를 특정할 수 없음(없는 시리즈, 여러 시리즈가 있는 법인 번호 등). 메시지는 에이전트에게 그대로 보여 준다."""


class NportUnsupportedFund(NportInputError):
    """N-PORT 를 내지 않는 상품(단위형 투자신탁 ETF 등)이라 점검할 수 없음. 메시지에 같은 지수를 따르는 대안을 적는다."""


# ---------------------------------------------------------------------------
# 자료 모양
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class FundClass:
    class_id: str
    name: str = ""
    ticker: str = ""


@dataclass(frozen=True)
class FundSeries:
    series_id: str
    name: str
    registrant_cik: int
    registrant_name: str
    file_number: str = ""  # 811- 등록 번호
    classes: tuple[FundClass, ...] = ()

    def class_of(self, key: str | None) -> FundClass | None:
        """클래스 ID 나 티커로 클래스를 찾는다."""
        k = (key or "").strip().upper()
        return next((c for c in self.classes if k and k in (c.class_id.upper(), c.ticker.upper())), None)


@dataclass(frozen=True)
class NportFiling:
    series_id: str
    cik: int  # 제출 법인(등록 법인) CIK. 원문 폴더 경로에 쓴다
    form: str  # NPORT-P / NPORT-P/A
    accession: str
    filing_date: str
    accepted: str = ""  # SEC 접수 시각(ISO, 미 동부 시간 오프셋 포함)

    @property
    def accepted_date(self) -> str:
        return (self.accepted or self.filing_date)[:10]

    @property
    def is_amendment(self) -> bool:
        return self.form.endswith("/A")

    @property
    def url(self) -> str:
        return PRIMARY_DOC.format(cik=self.cik, acc=self.accession.replace("-", ""))

    @property
    def index_url(self) -> str:
        return f"https://www.sec.gov/Archives/edgar/data/{self.cik}/{self.accession.replace('-', '')}/{self.accession}-index.htm"


@dataclass
class NportReport:
    """NPORT-P 한 건의 펀드 단위 값. 금액은 달러, 수익률은 소수(0.0534 = 5.34%)."""

    filing: NportFiling
    series_id: str = ""
    series_name: str = ""
    registrant_name: str = ""
    period_end: str = ""  # repPdDate: 보고 기준일(회계 분기의 마지막 날)
    fiscal_year_end: str = ""  # repPdEnd
    is_final: bool | None = None  # 마지막 보고(펀드 청산·합병)
    total_assets_usd: float | None = None
    total_liabilities_usd: float | None = None
    net_assets_usd: float | None = None
    months: list[str] = field(default_factory=list)  # Item B.5·B.6 의 1·2·3번째 달(YYYY-MM, 1번째가 가장 이른 달)
    flows: list[dict | None] = field(default_factory=list)  # 달마다 {"sales_usd", "reinvestment_usd", "redemption_usd"}
    returns: dict[str, list[float | None]] = field(default_factory=dict)  # 클래스 ID → 세 달의 월간 총수익률
    class_ids: list[str] = field(default_factory=list)
    source_url: str = ""
    fetched_at: str = ""
    notes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class FundPosition(Position):
    """N-PORT 보유 종목 한 줄. edgar.Position 과 같은 자리에 쓸 수 있고(analytics.compare 등) N-PORT 고유 항목을 더 가진다.

    cusip: CUSIP 이 있으면 그대로. 없으면 미국·캐나다·역외 ISIN 에서 CUSIP·CINS 를 꺼내고(ISIN 3~11번째 자리), 그것도 없으면 '~'로
    시작하는 대체 키(ISIN·기타 식별자·이름의 해시)를 넣는다. 대체 키는 분기 사이 같은 종목을 맞추는 데만 쓰며 발행인
    코드(앞 6자리) 합산에는 의미가 없다. 어떤 근거로 만들었는지는 id_basis 에 있다.
    share_type: 주식 수(NS) 단위의 주식·우선주·등록 펀드는 'SH'(13F 의 주식과 같은 취급), 원금(PA)은 'PRN', 그 밖은 원문 단위
    (계약 수 NC, 단기 운용 수단 등 기타 주식 수 NS 는 'NS', 기타 OU). 그래서 analytics 의 주식 집계에는 'SH'만 들어간다.
    """

    asset_category: str = ""  # assetCat: EC 보통주, EP 우선주, RF 등록 펀드, STIV 단기 운용 수단, DBT 채권, DE·DFE·DIR 등 파생 …
    units: str = ""  # 원문 단위: NS 주식 수, PA 원금, NC 계약 수, OU 기타
    isin: str = ""
    other_id: str = ""
    lei: str = ""
    country: str = ""
    payoff_profile: str = ""  # Long / Short / N/A
    pct_of_net_assets: float | None = None  # 순자산 대비 비중(%)
    id_basis: str = "cusip"  # cusip / isin_cusip / isin / other / name


# ---------------------------------------------------------------------------
# 숫자·날짜
# ---------------------------------------------------------------------------
def _num(text) -> float | None:
    t = (text or "").strip().replace(",", "")
    if not t or t.upper() in ("N/A", "NA", "NONE"):
        return None
    try:
        d = Decimal(t)
    except InvalidOperation:
        return None
    return float(d) if d.is_finite() else None


def _pct_to_fraction(text) -> float | None:
    x = _num(text)
    return None if x is None else round(x / 100.0, 8)


def _iso(d: date | str | None) -> str | None:
    if d is None or d == "":
        return None
    if isinstance(d, datetime):
        return d.date().isoformat()
    if isinstance(d, date):
        return d.isoformat()
    return date.fromisoformat(str(d)[:10]).isoformat()


def _ym(d: str) -> tuple[int, int]:
    return int(d[:4]), int(d[5:7])


def _shift(ym: tuple[int, int], k: int) -> tuple[int, int]:
    n = ym[0] * 12 + (ym[1] - 1) + k
    return n // 12, n % 12 + 1


def _ym_text(ym: tuple[int, int]) -> str:
    return f"{ym[0]:04d}-{ym[1]:02d}"


def month_end(month: str) -> str:
    """'2026-04' → '2026-04-30'."""
    y, m = _ym(month)
    return date(y, m, calendar.monthrange(y, m)[1]).isoformat()


def quarter_end_of(month: str) -> str:
    """달이 속한 달력 분기의 마지막 날: '2026-05' → '2026-06-30'."""
    y, m = _ym(month)
    return month_end(_ym_text((y, ((m - 1) // 3 + 1) * 3)))


def report_months(period_end: str) -> list[str]:
    """보고 기준일이 든 달과 그 앞 두 달(1·2·3번째 달 순서)."""
    last = _ym(period_end)
    return [_ym_text(_shift(last, k)) for k in (-2, -1, 0)]


def _months_between(a: str, b: str) -> int:
    (ya, ma), (yb, mb) = _ym(a), _ym(b)
    return (yb - ya) * 12 + (mb - ma)


def _r(x, n: int = 4):
    return None if x is None else round(float(x), n)


def _usd(x):
    return None if x is None else round(float(x))


# ---------------------------------------------------------------------------
# 1. 펀드 찾기: SEC 투자회사 시리즈·클래스 정보(연도별 CSV)
# ---------------------------------------------------------------------------
# 운용사 이름에 흔히 붙지만 펀드 이름을 가르지 못하는 말. 검색어에서 빼고 남은 낱말이 모두 들어 있는 후보만 고른다.
_GENERIC = frozenset(
    "the and of & llc l.l.c. lp l.p. llp inc inc. co co. corp corporation company ltd limited capital management managers "
    "manager advisors advisers advisor adviser partners partner investment investments investors asset assets group "
    "global holdings trust funds fund series etf etfs".split()
)
_CATALOG_MEMO: dict[tuple[str, str], dict] = {}
_MEMO_LOCK = threading.Lock()

# 지수 이름으로 찾기: 검색어 전체(띄어쓰기·하이픈·점 무시)가 아래 지수 이름이면 그 지수를 따르는 대표 ETF(SEC 투자회사 목록에 시리즈가
# 있어 N-PORT 를 내는 것)를 티커가 같은 후보 다음, 이름으로 찾은 후보 앞에 둔다. 이름 검색은 영문 이름(name_query)으로 한다.
# (정규식, 화면 이름, 이름 검색어, 대표 ETF 티커)
INDEX_ALIASES = (
    (re.compile(r"(?:s&?p|snp|에스(?:앤|엔)피|스탠더드앤드푸어스)500(?:지수|index|etf|추종)*"), "S&P 500", "S&P 500",
     ("VOO", "IVV", "SPYM")),
    (re.compile(r"(?:nasdaq|나스닥)(?:100)?(?:지수|index|etf|추종)*"), "나스닥100", "Nasdaq 100", ("QQQ", "QQQM")),
)
# 단위형 투자신탁(UIT) ETF: 1940년 법상 개방형 펀드가 아니어서 SEC 투자회사 시리즈 목록에 없고 N-PORT 를 내지 않는다.
# 티커 → (상품 이름, 따르는 지수, 같은 지수를 따르고 N-PORT 를 내는 ETF)
UIT_ETFS = {
    "SPY": ("SPDR S&P 500 ETF Trust", "S&P 500", ("IVV", "VOO")),
    "MDY": ("SPDR S&P MidCap 400 ETF Trust", "S&P MidCap 400", ("IJH", "IVOO")),
    "DIA": ("SPDR Dow Jones Industrial Average ETF Trust", "다우존스 산업평균", ()),
}
# 티커로 찾았을 때 함께 보여 줄 같은 지수의 ETF(공시 이력이 더 긴 쪽). QQQ 는 2025-12-31 보고 기준일부터 새 시리즈(S000101292)로
# N-PORT 를 내기 시작해 공개 공시가 짧고(2026-11 현재 3건), 같은 Nasdaq-100 을 따르는 QQQM(S000069448)은 2020-11-30 보고
# 기준일부터 공시가 있다(첫 제출 2021-01-29, 24건).
TICKER_COMPANIONS = {"QQQ": (("QQQM",), "같은 나스닥100 지수 · 공시 이력이 더 김")}


def _alias_key(query: str) -> str:
    return re.sub(r"[\s\-_.·®™]+", "", (query or "").lower())


def index_alias(query: str) -> tuple[str, str, tuple[str, ...]] | None:
    """검색어가 지수 이름이면 (화면 이름, 이름 검색어, 대표 ETF 티커). 아니면 None."""
    key = _alias_key(query)
    for pat, label, name_query, tickers in INDEX_ALIASES:
        if key and pat.fullmatch(key):
            return label, name_query, tickers
    return None


def unsupported_message(ticker: str) -> str | None:
    """N-PORT 를 내지 않는 단위형 투자신탁 ETF 의 안내 문장(대안 ETF 포함). 해당하지 않으면 None."""
    key = (ticker or "").strip().upper()
    if key not in UIT_ETFS:
        return None
    name, index, alts = UIT_ETFS[key]
    text = f"{key}({name})는 단위형 투자신탁(UIT)이라 SEC에 N-PORT를 내지 않아 보유 종목·수익률 공시로 점검할 수 없습니다."
    if alts:
        alt = alts[0] if len(alts) == 1 else f"{', '.join(alts[:-1])}나 {alts[-1]}"
        text += f" 같은 {index} 지수를 따르는 {alt}로 점검해 보세요."
    return text


def search_hints(query: str) -> dict:
    """검색 화면에 붙일 말: notice(검색어 전체에 대한 안내, 예: SPY 는 N-PORT 를 내지 않음), hints(티커 → 그 후보에 붙일 짧은 말)."""
    key = (query or "").strip().upper()
    hints: dict[str, str] = {}
    alias = index_alias(query)
    if alias:
        hints.update({t: f"{alias[0]} 대표 추종 ETF" for t in alias[2]})
    if key in UIT_ETFS:
        _, index, alts = UIT_ETFS[key]
        hints.update({t: f"{key} 대신 볼 수 있는 {index} 추종 ETF" for t in alts})
    if key in TICKER_COMPANIONS:
        tickers, hint = TICKER_COMPANIONS[key]
        hints.update({t: hint for t in tickers})
    return {"notice": unsupported_message(key), "hints": hints, "alias": alias[0] if alias else None}


def _age(fetched_at: str) -> timedelta:
    try:
        when = datetime.fromisoformat(fetched_at.replace("Z", "+00:00"))
    except ValueError:
        return timedelta.max
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - when


def get_fresh(client: SecClient, url: str, max_age: timedelta = LIST_MAX_AGE, *, newer_than: str | None = None,
              binary: bool = False):
    """캐시가 있으면 쓰되, 받은 지 max_age 가 지났고 newer_than(날짜) 뒤에 받은 것이 아니면 다시 받는다(실패하면 캐시).
    binary=True 면 이진 원문(get_bytes: 캐시 파일 경로를 돌려준다)으로 받는다. 요청 간격·캐시 규칙은 같다."""
    fetch = client.get_bytes if binary else client.get
    cached = fetch(url)
    if client.offline or not cached.from_cache:
        return cached
    if newer_than and cached.fetched_at[:10] > newer_than:
        return cached  # as_of 다음 날 이후에 받은 목록이면 as_of 까지의 공시는 모두 들어 있다
    if _age(cached.fetched_at) <= max_age:
        return cached
    try:
        return fetch(url, refresh=True)
    except (SecAccessError, OSError, ValueError):  # 네트워크 실패: 가진 목록으로 진행
        return cached
    except Exception:  # noqa: BLE001  (httpx 오류 등)
        return cached


def _series_csv_urls(client: SecClient, *, refresh: bool = False) -> dict[int, str]:
    page = client.get(SERIES_CLASS_PAGE, refresh=refresh).text
    out: dict[int, str] = {}
    for href, year in re.findall(r'href="([^"]*series[-_]?class[-_]?(\d{4})\.csv)"', page):
        out[int(year)] = href if href.startswith("http") else "https://www.sec.gov" + href
    return out


def series_catalog(client: SecClient, *, refresh: bool = False) -> tuple[dict[str, "FundSeries"], str, str]:
    """가장 최근 연도 CSV 를 시리즈 ID 별 FundSeries 로. (목록, CSV 주소, 받은 시각)."""
    urls = _series_csv_urls(client)
    this_year = datetime.now(timezone.utc).year
    if this_year not in urls and not client.offline:
        try:
            urls = _series_csv_urls(client, refresh=True) or urls
        except Exception:  # noqa: BLE001
            pass
    if not urls:
        raise SecAccessError("SEC 투자회사 시리즈·클래스 목록 주소를 찾지 못함")
    url = urls[max(urls)]
    fetched = client.get(url, refresh=refresh)
    key = (url, fetched.fetched_at)
    with _MEMO_LOCK:
        catalog = _CATALOG_MEMO.get(key)
    if catalog is None:
        reader = csv.reader(io.StringIO(fetched.text.lstrip("﻿")))
        header = [h.strip().lstrip("﻿") for h in next(reader, [])]
        catalog = series_from_rows([dict(zip(header, (v.strip() for v in r))) for r in reader if r])
        with _MEMO_LOCK:
            _CATALOG_MEMO.clear()
            _CATALOG_MEMO[key] = catalog
    return catalog, url, fetched.fetched_at


def series_from_rows(rows: list[dict]) -> dict[str, FundSeries]:
    """CSV 줄(클래스 하나당 한 줄) → 시리즈 ID 별 FundSeries."""
    acc: dict[str, dict] = {}
    for r in rows:
        sid = r.get("Series ID", "")
        if not _SERIES_ID.fullmatch(sid):
            continue
        s = acc.setdefault(sid, {"series_id": sid, "name": r.get("Series Name", ""), "registrant_cik": int(r.get("CIK Number") or 0),
                                 "registrant_name": r.get("Entity Name", ""), "file_number": r.get("Reporting File Number", ""),
                                 "classes": []})
        cid = r.get("Class ID", "")
        if _CLASS_ID.fullmatch(cid) and all(c.class_id != cid for c in s["classes"]):
            s["classes"].append(FundClass(cid, r.get("Class Name", ""), r.get("Class Ticker", "")))
    return {sid: FundSeries(**{**v, "classes": tuple(v["classes"])}) for sid, v in acc.items()}


def query_words(query: str) -> list[str]:
    words = re.findall(r"[a-z0-9][a-z0-9.'&-]*", query.lower())
    kept = [w.strip(".'-") for w in words if w.strip(".'-") and w.strip(".'-") not in _GENERIC]
    return kept or [w.strip(".'-") for w in words if w.strip(".'-")]


def match_series(series: dict[str, FundSeries], query: str, limit: int = 15) -> list[FundSeries]:
    """시리즈 ID·클래스 ID·티커는 정확히, 이름은 낱말(흔한 말 제외)이 모두 들어 있는지로 고른다.

    순서: 식별자 일치 → 지수 이름(INDEX_ALIASES)·N-PORT 를 내지 않는 ETF(UIT_ETFS)·함께 볼 ETF(TICKER_COMPANIONS)의 대표 ETF →
    시리즈 이름에 모든 낱말 → 등록 법인 이름에만 있음. 대표 ETF 는 정해 둔 순서. 이름으로 찾은 후보는 검색어에 가까운 이름이 먼저다:
    검색어로 시작하는 이름('Vanguard 500' → Vanguard 500 Index Fund) → 검색어의 첫 낱말로 시작하는 이름 → 군말이 적은 이름 → 이름순.
    """
    q = query.strip()
    key = q.upper()
    # 식별자가 정확히 같은 후보를 먼저 두되, 이름으로 찾은 후보도 함께 보여 준다(예: 'Akre' 는 ETF 티커 AKRE 이자 브랜드 이름)
    exact = [s for s in series.values() if key == s.series_id or any(key in (c.class_id, c.ticker.upper()) for c in s.classes)]
    alias = index_alias(q)
    picks = list(alias[2]) if alias else []
    picks += list(UIT_ETFS.get(key, ("", "", ()))[2]) + list(TICKER_COMPANIONS.get(key, ((), ""))[0])
    by_ticker: dict[str, FundSeries] = {}
    if picks:
        for s in series.values():
            for c in s.classes:
                if c.ticker:
                    by_ticker.setdefault(c.ticker.upper(), s)
    pinned = [by_ticker[t] for t in picks if t in by_ticker]
    # 이름 검색어: 지수 이름이면 그 영문 이름을 먼저(한글·붙여 쓴 표기 'S&P500'도 'S&P 500'으로), 한글이 없으면 친 그대로도 본다
    queries = ([alias[1]] if alias else []) + ([] if re.search(r"[가-힣]", q) else [q])

    def by_name(text_of, words, seen) -> list[FundSeries]:
        def has_all(text: str) -> bool:
            t = " " + re.sub(r"[^a-z0-9&]+", " ", text.lower()) + " "
            return all(f" {re.sub(r'[^a-z0-9&]+', ' ', w).strip()} " in t for w in words)

        want = [re.sub(r"[^a-z0-9&]+", " ", w).strip() for w in words]

        def near(text: str) -> tuple:
            t = re.sub(r"[^a-z0-9&]+", " ", text.lower()).split()
            return (t[:len(want)] != want, t[:1] != want[:1], len(t) - len(want))

        return sorted((s for s in series.values() if words and s not in seen and has_all(text_of(s))),
                      key=lambda s: (*near(text_of(s)), s.registrant_name, s.name))

    in_name: list[FundSeries] = []
    for nq in dict.fromkeys(queries):
        in_name += by_name(lambda s: s.name, query_words(nq), set(in_name))
    in_reg: list[FundSeries] = []
    for nq in dict.fromkeys(queries):
        in_reg += by_name(lambda s: s.registrant_name, query_words(nq), set(in_name) | set(in_reg))
    return list(dict.fromkeys(exact + pinned + in_name + in_reg))[:limit]


def search_series(client: SecClient, query: str, limit: int = 15) -> list[FundSeries]:
    """이름(운용사 브랜드·펀드 이름), 티커, 시리즈·클래스 ID 로 펀드 시리즈 후보를 찾는다. 없으면 목록을 새로 받아 한 번 더 본다."""
    catalog, _, fetched_at = series_catalog(client)
    hits = match_series(catalog, query, limit)
    if not hits and not client.offline and _age(fetched_at) > LIST_MAX_AGE:
        hits = match_series(series_catalog(client, refresh=True)[0], query, limit)
    return hits


def resolve(series_or_cik, catalog: dict[str, FundSeries]) -> tuple[FundSeries, FundClass | None]:
    """시리즈 ID, 클래스 ID, 티커, 등록 법인 CIK 가운데 하나 → (시리즈, 요청한 클래스). 하나로 정할 수 없으면 NportInputError."""
    key = str(series_or_cik).strip().upper()
    if _SERIES_ID.fullmatch(key):
        s = catalog.get(key)
        if s is None:
            raise NportInputError(f"{key} 시리즈를 SEC 투자회사 목록에서 찾지 못했습니다. 펀드 후보 검색으로 시리즈 ID 를 확인하세요.")
        return s, None
    if key.isdigit() and len(key) <= 10:
        found = series_by_cik(catalog, int(key))
        if not found:
            raise NportInputError(f"CIK {int(key)} 로 등록된 펀드 시리즈를 찾지 못했습니다. 펀드 후보 검색으로 시리즈 ID 를 확인하세요.")
        if len(found) > 1:
            names = ", ".join(f"{s.series_id} {s.name}" for s in found[:12])
            more = f" 외 {len(found) - 12}개" if len(found) > 12 else ""
            raise NportInputError(f"CIK {int(key)} 에는 펀드 시리즈가 {len(found)}개 있습니다. 하나를 시리즈 ID 로 고르세요: {names}{more}")
        return found[0], None
    for s in catalog.values():
        c = s.class_of(key)
        if c is not None:
            return s, c
    uit = unsupported_message(key)
    if uit:
        raise NportUnsupportedFund(uit)
    raise NportInputError(f"'{series_or_cik}' 에 해당하는 펀드를 찾지 못했습니다. 시리즈 ID(S로 시작), 클래스 ID(C로 시작), 티커, "
                          "등록 법인 CIK 가운데 하나를 넣으세요.")


def series_by_cik(series: dict[str, FundSeries], cik: int) -> list[FundSeries]:
    return sorted((s for s in series.values() if s.registrant_cik == cik), key=lambda s: s.name)


# ---------------------------------------------------------------------------
# 2. 공시 목록: EDGAR 시리즈별 공시(atom)
# ---------------------------------------------------------------------------
def parse_filing_feed(xml_text: str | bytes, series_id: str, forms: tuple[str, ...] = NPORT_FORMS) -> list[NportFiling]:
    """browse-edgar atom 목록 → NportFiling(forms 에 든 서식만. 기본은 NPORT-P, NPORT-P/A)."""
    data = xml_text.encode("latin-1", "replace") if isinstance(xml_text, str) else xml_text
    root = etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True, recover=True))
    out = []
    for e in root.iter(_ATOM + "entry"):
        ct = e.find(_ATOM + "content")
        if ct is None:
            continue

        def g(tag: str) -> str:
            return (ct.findtext(_ATOM + tag) or "").strip()

        form = g("filing-type")
        if form not in forms:
            continue
        m = re.search(r"/Archives/edgar/data/(\d+)/", g("filing-href"))
        if not m:
            continue
        out.append(NportFiling(series_id=series_id, cik=int(m.group(1)), form=form, accession=g("accession-number"),
                               filing_date=g("filing-date"), accepted=(e.findtext(_ATOM + "updated") or "").strip()))
    return out


def is_feed(text: str) -> bool:
    """EDGAR 목록 검색(output=atom)의 응답이 Atom 목록인가. SEC 가 가끔 목록 대신 HTML 안내 페이지(Company Information)를 돌려주는데,
    그대로 읽으면 공시 0건으로 보여 '공시 없음'으로 잘못 판단한다(2026-12-05 일괄 재점검에서 QQQ·ARKK 가 이렇게 멈췄다)."""
    return "<feed" in text[:4000]


def list_filings(client: SecClient, series_id: str, *, as_of: date | str | None = None, max_pages: int = 6,
                 form: str = "NPORT-P", forms: tuple[str, ...] = NPORT_FORMS) -> list[NportFiling]:
    """시리즈의 공시(기본 NPORT-P·NPORT-P/A)를 접수 시각 최신순으로. as_of 가 있으면 그날까지 접수분만.

    form 은 EDGAR 목록 검색어(그 말로 시작하는 서식이 모두 나온다), forms 는 남길 서식.
    """
    limit = _iso(as_of)
    out: list[NportFiling] = []
    refreshed = False
    for page in range(max_pages):
        url = SERIES_FILINGS.format(key=series_id, form=form, start=page * 40)
        if page == 0:
            fetched = get_fresh(client, url, newer_than=limit)
            refreshed = not fetched.from_cache
        else:  # 첫 쪽을 새로 받았으면 쪽 경계가 밀렸을 수 있어 뒤쪽도 새로 받는다
            fetched = client.get(url, refresh=refreshed)
        if not is_feed(fetched.text) and not client.offline:
            fetched = client.get(url, refresh=True)  # 캐시에 남은 안내 페이지를 버리고 한 번 다시 받는다
            refreshed = True
        if not is_feed(fetched.text):
            raise SecAccessError(f"EDGAR 공시 목록 대신 다른 페이지를 받았습니다({series_id} {form}, {page + 1}쪽). 잠시 뒤 다시 실행하세요")
        out += parse_filing_feed(fetched.text, series_id, forms)
        if len(re.findall(r"<entry>", fetched.text)) < 40:
            break
    seen: set[str] = set()
    uniq = [f for f in out if not (f.accession in seen or seen.add(f.accession))]
    uniq.sort(key=lambda f: (f.accepted or f.filing_date, f.accession), reverse=True)
    return [f for f in uniq if limit is None or f.accepted_date <= limit]


# ---------------------------------------------------------------------------
# 3. NPORT-P 한 건 읽기
# ---------------------------------------------------------------------------
def _local(tag) -> str:
    return etree.QName(tag).localname if isinstance(tag, str) else ""


def _xml_bytes(xml_text: str | bytes) -> bytes:
    return xml_text.encode("utf-8") if isinstance(xml_text, str) else xml_text


def _iterparse(xml_text: str | bytes, events=("start", "end")):
    return etree.iterparse(io.BytesIO(_xml_bytes(xml_text)), events=events, resolve_entities=False, no_network=True,
                           huge_tree=True, remove_comments=True)


def parse_report(xml_text: str | bytes, filing: NportFiling, source_url: str = "", fetched_at: str = "") -> NportReport:
    """NPORT-P XML → 펀드 단위 값(보유 종목 앞부분만 읽고 멈춘다)."""
    rep = NportReport(filing=filing, source_url=source_url or filing.url, fetched_at=fetched_at)
    gen: dict[str, str] = {}
    fund: dict[str, str] = {}
    flows: dict[int, dict] = {}
    path: list[str] = []
    for event, el in _iterparse(xml_text):
        name = _local(el.tag)
        if event == "start":
            if name == "invstOrSecs":
                break
            path.append(name)
            continue
        path.pop() if path else None
        parent = path[-1] if path else ""
        if parent == "genInfo":
            gen[name] = (el.text or "").strip()
        elif parent == "fundInfo" and name in ("totAssets", "totLiabs", "netAssets"):
            fund[name] = (el.text or "").strip()
        elif parent == "seriesClassInfo" and name == "classId":
            rep.class_ids.append((el.text or "").strip())
        elif name == "monthlyTotReturn":
            cid = el.get("classId") or ""
            rep.returns[cid or f"class{len(rep.returns) + 1}"] = [_pct_to_fraction(el.get(f"rtn{i}")) for i in (1, 2, 3)]
        elif parent == "fundInfo" and name in ("mon1Flow", "mon2Flow", "mon3Flow"):
            flows[int(name[3])] = {"sales_usd": _num(el.get("sales")), "reinvestment_usd": _num(el.get("reinvestment")),
                                   "redemption_usd": _num(el.get("redemption"))}
    rep.series_id = gen.get("seriesId", "")
    rep.series_name = gen.get("seriesName", "")
    rep.registrant_name = gen.get("regName", "")
    rep.period_end = gen.get("repPdDate", "")
    rep.fiscal_year_end = gen.get("repPdEnd", "")
    rep.is_final = {"Y": True, "N": False}.get(gen.get("isFinalFiling", "").upper())
    rep.total_assets_usd = _num(fund.get("totAssets"))
    rep.total_liabilities_usd = _num(fund.get("totLiabs"))
    rep.net_assets_usd = _num(fund.get("netAssets"))
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", rep.period_end):
        rep.months = report_months(rep.period_end)
    else:
        rep.notes.append("보고 기준일(repPdDate)을 읽지 못해 달을 정할 수 없음")
    rep.flows = [flows.get(i) for i in (1, 2, 3)]
    if rep.series_id and filing.series_id and rep.series_id != filing.series_id:
        rep.notes.append(f"공시 안의 시리즈 ID({rep.series_id})가 요청한 시리즈({filing.series_id})와 다름")
    if rep.net_assets_usd is None:
        rep.notes.append("순자산(Item B.1)을 읽지 못함")
    if not any(rep.flows):
        rep.notes.append("월별 판매·환매(Item B.6)를 읽지 못함")
    return rep


_CUSIP_CHARS = re.compile(r"[0-9A-Z*@#]{9}")


def _cusip_ok(c: str) -> bool:
    """CUSIP 형식(9자리)과 검증 숫자. 자리 채움 값(000000000, N/A 등)은 아니라고 본다."""
    if not _CUSIP_CHARS.fullmatch(c) or len(set(c)) == 1 or not c[-1].isdigit():
        return False
    total = 0
    for i, ch in enumerate(c[:8]):
        v = int(ch) if ch.isdigit() else (ord(ch) - 55 if ch.isalpha() else {"*": 36, "@": 37, "#": 38}[ch])
        if i % 2:
            v *= 2
        total += v // 10 + v % 10
    return (10 - total % 10) % 10 == int(c[-1])


# ISIN 3~11번째 자리가 CUSIP(미국·캐나다) 또는 CINS(버뮤다·케이맨 등 역외 발행인)인 나라. 13F 의 CUSIP 과 맞출 수 있다.
_CUSIP_ISIN_COUNTRIES = ("US", "CA", "BM", "KY", "VG", "MH", "LR", "PA", "BS", "CW", "AN", "PR", "VI", "GU")


def security_key(cusip: str, isin: str = "", other_id: str = "", name: str = "", title: str = "") -> tuple[str, str]:
    """보유 종목의 비교 키와 그 근거: CUSIP → ISIN 안의 CUSIP·CINS(미국·캐나다·역외) → '~' 대체 키(ISIN, 기타 식별자, 이름의 해시)."""
    c = (cusip or "").strip().upper()
    if _cusip_ok(c):
        return c, "cusip"
    i = (isin or "").strip().upper()
    if len(i) == 12 and i[:2] in _CUSIP_ISIN_COUNTRIES and _cusip_ok(i[2:11]):
        return i[2:11], "isin_cusip"
    if len(i) == 12:
        basis, value = "isin", i
    elif (other_id or "").strip():
        basis, value = "other", other_id.strip().upper()
    else:
        basis, value = "name", f"{(name or '').strip().upper()}|{(title or '').strip().upper()}"
    digest = base64.b32encode(hashlib.sha1(value.encode()).digest()).decode()[:8]
    return "~" + digest, basis


_EQUITY_LIKE = ("EC", "EP", "RF")  # 13F 의 '주식'에 해당: 보통주, 우선주, 등록 펀드(ETF·폐쇄형 펀드 등)


def parse_holdings(xml_text: str | bytes) -> list[FundPosition]:
    """NPORT-P Part C 보유 종목 → FundPosition 목록(공시에 적힌 행 그대로, 금액은 달러)."""
    out: list[FundPosition] = []
    rec: dict | None = None
    depth = 0
    for event, el in _iterparse(xml_text):
        name = _local(el.tag)
        if event == "start":
            if name == "invstOrSec":
                rec, depth = {"ids": {}}, 0
            elif rec is not None:
                depth += 1
            continue
        if rec is None:
            continue
        if name == "invstOrSec":
            out.append(_position(rec))
            rec = None
            el.clear()
            continue
        depth -= 1
        text = (el.text or "").strip()
        if name in ("isin", "ticker") and el.get("value"):
            rec["ids"].setdefault(name, el.get("value"))
        elif name == "other" and el.get("value"):
            rec["ids"].setdefault("other", f"{el.get('otherDesc') or 'ID'}:{el.get('value')}")
        elif name == "putOrCall" and text:
            rec["put_call"] = text.capitalize()
        elif name == "writtenOrPur" and text:
            rec["written"] = text.lower().startswith("written")
        elif depth == 0 and name in ("name", "lei", "title", "cusip", "balance", "units", "curCd", "valUSD", "pctVal",
                                     "payoffProfile", "assetCat", "invCountry"):
            rec[name] = text
        elif depth == 0 and name == "assetConditional":
            rec["assetCat"] = el.get("assetCat") or rec.get("assetCat", "")
    return out


def _position(rec: dict) -> FundPosition:
    ids = rec.get("ids", {})
    isin = ids.get("isin", "")
    other = ids.get("other", "") or (f"TICKER:{ids['ticker']}" if ids.get("ticker") else "")
    key, basis = security_key(rec.get("cusip", ""), isin, other, rec.get("name", ""), rec.get("title", ""))
    units = (rec.get("units") or "").upper()
    cat = (rec.get("assetCat") or "").upper()
    if units == "NS" and cat in _EQUITY_LIKE:
        share_type = "SH"
    elif units == "PA":
        share_type = "PRN"
    else:
        share_type = units or "OU"
    return FundPosition(
        issuer=rec.get("name", ""),
        title_class=rec.get("title", ""),
        cusip=key,
        value_usd=_num(rec.get("valUSD")) or 0.0,
        shares=_num(rec.get("balance")) or 0.0,
        share_type=share_type,
        put_call=rec.get("put_call", ""),
        discretion="",
        asset_category=cat,
        units=units,
        isin=isin,
        other_id=other,
        lei=rec.get("lei", ""),
        country=rec.get("invCountry", ""),
        payoff_profile=rec.get("payoffProfile", ""),
        pct_of_net_assets=_num(rec.get("pctVal")),
        id_basis=basis,
    )


# ---------------------------------------------------------------------------
# 4. 공시 고르기(정정 반영, as_of)
# ---------------------------------------------------------------------------
Loader = Callable[[NportFiling], NportReport]


def pick_reports(filings: list[NportFiling], load: Loader, *, as_of: date | str | None = None, periods: int | None = None,
                 want: str | None = None) -> tuple[list[NportReport], list[dict]]:
    """보고 기준일마다 as_of 까지 접수된 가장 늦은 공시 하나(정정 포함)를, 최신 기준일부터 periods 개.

    공시는 접수 시각 최신순으로 읽는다(기준일은 원문을 읽어야 안다). 오래된 기준일의 정정이 늦게 접수될 수 있어, 기준일을
    periods 개 모은 뒤에도 '아직 읽지 않은 공시가 더 최근 기준일을 담을 수 없을 때'(그 공시의 접수일 ≤ 모은 기준일 가운데
    periods 번째로 최근 것)까지 읽는다. want(YYYY-MM-DD)가 있으면 그 기준일의 가장 늦은 공시 하나만 찾는다.
    돌려주는 두 번째 값: 쓰지 않은(정정으로 대체된) 공시 목록.
    """
    limit = _iso(as_of)
    chosen: dict[str, NportReport] = {}
    replaced: list[dict] = []
    ordered = sorted((f for f in filings if limit is None or f.accepted_date <= limit),
                     key=lambda f: (f.accepted or f.filing_date, f.accession), reverse=True)
    for f in ordered:
        if want is not None and (want in chosen or f.accepted_date <= want):
            break  # 찾았거나, 이보다 먼저 접수된 공시는 그 기준일을 담을 수 없다
        if periods is not None and len(chosen) >= periods and f.accepted_date <= sorted(chosen)[-periods]:
            break
        rep = load(f)
        p = rep.period_end
        if not p:
            replaced.append({"accession": f.accession, "form": f.form, "reason": "보고 기준일을 읽지 못함"})
            continue
        if want is not None and p != want:
            continue
        if p in chosen:
            later = chosen[p]
            if later.filing.series_id != f.series_id:
                raise NportInputError(f"두 시리즈({later.filing.series_id}, {f.series_id})가 같은 보고 기준일({p})을 보고합니다. 함께 넣을 수 "
                                      "있는 것은 한 펀드가 이어진 경우(전환·합병 전후)뿐입니다. 시리즈를 하나씩 조회하세요.")
            if later.net_assets_usd is None and rep.net_assets_usd is not None:  # 늦은 공시에 값이 없으면 앞선 공시를 쓴다
                replaced.append({"accession": later.filing.accession, "form": later.filing.form, "period_end": p,
                                 "reason": "순자산 값이 없음"})
                chosen[p] = replace(rep, notes=[*rep.notes, f"같은 기준일의 더 늦은 공시({later.filing.accession})에 순자산이 없어 이 공시를 씀"])
            else:
                replaced.append({"accession": f.accession, "form": f.form, "period_end": p,
                                 "reason": f"같은 기준일의 더 늦은 공시({later.filing.accession})가 대체"})
            continue
        chosen[p] = rep
    keep = sorted(chosen, reverse=True)[:periods] if periods is not None else sorted(chosen, reverse=True)
    return [chosen[p] for p in keep], replaced


def _filing_row(rep: NportReport) -> dict:
    f = rep.filing
    return {"period_end": rep.period_end, "accession": f.accession, "form": f.form, "accepted_date": f.accepted_date,
            "filing_date": f.filing_date, "url": rep.source_url or f.url}


# ---------------------------------------------------------------------------
# 5. 자금 유출입
# ---------------------------------------------------------------------------
@dataclass
class FundFlows:
    series: FundSeries  # 가장 최근 공시의 시리즈
    as_of: str | None
    quarters: list[dict]  # 펀드 공시 분기(공시 1건 = 세 달)별, 최신 분기가 마지막
    calendar_quarters: list[dict]  # 13F 와 같은 달력 분기로 다시 묶은 값, 최신 분기가 마지막
    months: list[dict]  # 달별 판매·재투자·환매(오래된 순)
    filings: list[dict]  # 쓴 공시
    replaced: list[dict]  # 쓰지 않은(정정으로 대체된) 공시
    notes: list[str]
    fetched_at: str | None = None
    series_chain: list[FundSeries] = field(default_factory=list)  # 함께 넣은 시리즈(전환·합병 전후), 오래된 순


def _month_table(reports: list[NportReport]) -> dict[str, dict]:
    """달 → 그 달의 판매·재투자·환매(최신 기준일 공시의 값을 우선)."""
    table: dict[str, dict] = {}
    for rep in sorted(reports, key=lambda r: r.period_end, reverse=True):
        for month, flow in zip(rep.months, rep.flows):
            if month in table or not flow:
                continue
            s, rv, rd = flow.get("sales_usd"), flow.get("reinvestment_usd"), flow.get("redemption_usd")
            net = None if None in (s, rv, rd) else s + rv - rd
            table[month] = {"month": month, "sales_usd": s, "reinvestment_usd": rv, "redemption_usd": rd, "net_flow_usd": net,
                            "period_end": rep.period_end, "accession": rep.filing.accession}
    return table


def _flow_notes(months: list[dict], base: float | None, fallback: float | None = None) -> list[str]:
    """한 달 판매나 환매가 순자산(분모, 없으면 그 분기말 순자산)의 25% 이상인 달을 알린다."""
    ref, label = (base, "분모 순자산") if base else (fallback, "분기말 순자산")
    notes = []
    if ref:
        big = [m["month"] for m in months
               if max(m.get("sales_usd") or 0, m.get("redemption_usd") or 0) >= LARGE_GROSS_FLOW * ref]
        if big:
            notes.append(f"한 달 판매 또는 환매가 {label}의 {int(LARGE_GROSS_FLOW * 100)}% 이상인 달({', '.join(big)}): 펀드 합병·"
                         "전환(예: 뮤추얼 펀드의 ETF 전환)·대형 고객 이동일 수 있어 운용사 확인 필요")
    return notes


def _sum(months: list[dict], key: str) -> float | None:
    vals = [m.get(key) for m in months]
    return None if not vals or None in vals else sum(vals)


def compose_flows(series: FundSeries | list[FundSeries], filings: list[NportFiling], load: Loader, *,
                  as_of: date | str | None = None, quarters: int = 4) -> FundFlows:
    """최근 quarters 개 공시 분기(+ 비율의 분모가 될 직전 분기)의 순자산과 자금 유출입.

    series 가 여럿이면 한 펀드가 이어진 경우(예: 뮤추얼 펀드 → ETF 전환)로 보고 공시를 이어 붙인다(filings 도 모두 넣는다).
    두 시리즈가 같은 보고 기준일을 보고하면 NportInputError.
    """
    chain = list(series) if isinstance(series, (list, tuple)) else [series]
    quarters = max(1, min(int(quarters), 20))
    reps, replaced = pick_reports(filings, load, as_of=as_of, periods=quarters + 1)
    notes: list[str] = []
    if not reps:
        notes.append("기준 시점까지 접수된 NPORT-P 공시가 없음" if as_of else "NPORT-P 공시가 없음")
    table = _month_table(reps)
    by_end = {r.period_end: r for r in reps}
    rows: list[dict] = []
    for rep in sorted(reps, key=lambda r: r.period_end)[-quarters:]:
        months = [table[m] for m in rep.months if m in table]
        prior = next((r for p, r in by_end.items() if p < rep.period_end and _months_between(p, rep.period_end) == 3), None)
        base = prior.net_assets_usd if prior else None
        sales, reinv, red = (_sum(months, k) for k in ("sales_usd", "reinvestment_usd", "redemption_usd"))
        net = _sum(months, "net_flow_usd") if len(months) == 3 else None
        row_notes = list(rep.notes)
        if len(months) != 3:
            row_notes.append("세 달 가운데 일부 달의 판매·환매 값이 없음")
        if prior is None:
            row_notes.append("직전 분기 공시가 없어 비율을 계산하지 않음(이 시리즈의 첫 공시이거나 기준 시점 이전 공시가 빠짐)")
        elif prior.filing.series_id != rep.filing.series_id:
            row_notes.append(f"분모는 이전 시리즈({prior.filing.series_id})의 마지막 순자산")
        if rep.filing.is_amendment:
            row_notes.append(f"정정 공시({rep.filing.accession})의 값")
        if rep.is_final:
            row_notes.append("마지막 보고(펀드 청산·합병)로 표시된 공시")
        if reinv:
            row_notes.append("재투자(분배금을 다시 사들인 금액)가 유입에 들어 있다. 판매 − 환매만 보려면 net_flow_ex_reinvestment_usd")
        row_notes += _flow_notes(months, base, rep.net_assets_usd)
        rows.append({
            "period_end": rep.period_end,
            "series_id": rep.filing.series_id,
            "months": list(rep.months),
            "net_assets_usd": _usd(rep.net_assets_usd),
            "prior_period_end": prior.period_end if prior else None,
            "prior_net_assets_usd": _usd(base),
            "sales_usd": _usd(sales),
            "reinvestment_usd": _usd(reinv),
            "redemption_usd": _usd(red),
            "net_flow_usd": _usd(net),
            "net_flow_ex_reinvestment_usd": _usd(sales - red) if len(months) == 3 and None not in (sales, red) else None,
            "net_flow_ratio": _r(net / base) if net is not None and base else None,
            "accession": rep.filing.accession,
            "form": rep.filing.form,
            "accepted_date": rep.filing.accepted_date,
            "notes": row_notes,
        })
    cal = calendar_quarter_flows(table, reps, limit=quarters)
    if rows and cal and any(not c["same_as_fund_quarter"] for c in cal):
        notes.append("이 펀드의 공시 분기는 달력 분기와 다르다(회계연도 말이 12월이 아님). 13F 와 견줄 때는 calendar_quarters 를 쓰고, "
                     "그 비율의 분모는 분기 시작 전 마지막으로 공개된 순자산(ratio_base_date)이다")
    if replaced:
        notes.append(f"정정으로 대체된 공시 {len(replaced)}건은 쓰지 않음")
    by_id = {s.series_id: s for s in chain}
    latest = max(reps, key=lambda r: r.period_end) if reps else None
    used = [by_id[i] for i in dict.fromkeys(r.filing.series_id for r in sorted(reps, key=lambda r: r.period_end)) if i in by_id]
    if len(chain) > 1:
        notes.append("여러 시리즈의 공시를 이어 붙였다(한 펀드의 전환·합병 전후로 본 것). 각 분기 줄의 series_id 가 그 값의 시리즈다")
    fetched = max((r.fetched_at for r in reps if r.fetched_at), default=None)
    return FundFlows(series=by_id.get(latest.filing.series_id, chain[-1]) if latest else chain[-1], as_of=_iso(as_of), quarters=rows,
                     calendar_quarters=cal, months=[table[m] for m in sorted(table)],
                     filings=[_filing_row(r) for r in sorted(reps, key=lambda r: r.period_end)], replaced=replaced, notes=notes,
                     fetched_at=fetched, series_chain=used or chain)


def calendar_quarter_flows(table: dict[str, dict], reports: list[NportReport], limit: int = 4) -> list[dict]:
    """달별 값을 달력 분기로 묶는다(세 달이 모두 있는 분기만). 분모는 분기 시작 전 마지막으로 공개된 순자산."""
    by_q: dict[str, list[dict]] = {}
    for m in sorted(table):
        by_q.setdefault(quarter_end_of(m), []).append(table[m])
    ends = {r.period_end: r for r in reports if r.net_assets_usd is not None}
    out = []
    for q_end in sorted(by_q):
        months = by_q[q_end]
        if len(months) != 3:
            continue
        q_start = date.fromisoformat(month_end(months[0]["month"])).replace(day=1)
        before = sorted(p for p in ends if p < q_start.isoformat())
        base_rep = ends[before[-1]] if before else None
        net = _sum(months, "net_flow_usd")
        lag = _months_between(base_rep.period_end, (q_start - timedelta(days=1)).isoformat()) if base_rep else None
        notes = []
        if base_rep is None:
            notes.append("분기 시작 전에 공개된 순자산이 없어 비율을 계산하지 않음")
        elif lag:
            notes.append(f"분모 순자산은 {base_rep.period_end} 기준(분기 시작보다 {lag}개월 앞섬)")
        after = [ends[p] for p in sorted(ends) if p >= q_start.isoformat()]
        notes += _flow_notes(months, base_rep.net_assets_usd if base_rep else None, after[0].net_assets_usd if after else None)
        out.append({
            "quarter_end": q_end,
            "months": [m["month"] for m in months],
            "sales_usd": _usd(_sum(months, "sales_usd")),
            "reinvestment_usd": _usd(_sum(months, "reinvestment_usd")),
            "redemption_usd": _usd(_sum(months, "redemption_usd")),
            "net_flow_usd": _usd(net),
            "ratio_base_date": base_rep.period_end if base_rep else None,
            "ratio_base_usd": _usd(base_rep.net_assets_usd) if base_rep else None,
            "net_flow_ratio": _r(net / base_rep.net_assets_usd) if base_rep and net is not None and base_rep.net_assets_usd else None,
            "same_as_fund_quarter": q_end in ends and lag == 0,  # 펀드 공시 분기와 같은 분기(값도 quarters 의 그 줄과 같다)
            "notes": notes,
        })
    return out[-limit:]


# ---------------------------------------------------------------------------
# 6. 수익률 (성과 분석·벤치마크용)
# ---------------------------------------------------------------------------
@dataclass
class FundReturns:
    """클래스별 월간 총수익률과 달력 분기 복리 수익률. 수익률은 소수(0.0534 = 5.34%).

    monthly 한 줄: month(YYYY-MM), month_end, class_id, ticker, return, period_end(그 값이 실린 공시의 보고 기준일), accession,
    form, accepted_date, source_url. quarterly 한 줄: quarter_end, class_id, ticker, return, months, accessions.
    """

    series: FundSeries
    as_of: str | None
    classes: list[dict]
    monthly: list[dict]
    quarterly: list[dict]
    notes: list[str]
    fetched_at: str | None = None

    def class_rows(self, class_or_ticker: str | None = None, *, quarterly: bool = False) -> list[dict]:
        """한 클래스(클래스 ID 또는 티커, 없으면 첫 클래스)의 줄만 오래된 순으로."""
        rows = self.quarterly if quarterly else self.monthly
        if not rows:
            return []
        key = (class_or_ticker or "").upper()
        cid = next((c["class_id"] for c in self.classes if key and key in (c["class_id"].upper(), (c["ticker"] or "").upper())), None)
        cid = cid or (self.classes[0]["class_id"] if self.classes else rows[0]["class_id"])
        return [r for r in rows if r["class_id"] == cid]


def compose_returns(series: FundSeries, filings: list[NportFiling], load: Loader, *, as_of: date | str | None = None,
                    quarters: int = 12) -> FundReturns:
    """최근 quarters 개 공시(약 quarters × 3개월)의 월간 수익률과 달력 분기 복리 수익률."""
    quarters = max(1, min(int(quarters), 40))
    reps, replaced = pick_reports(filings, load, as_of=as_of, periods=quarters)
    tickers = {c.class_id: c for c in series.classes}
    monthly: dict[tuple[str, str], dict] = {}
    for rep in sorted(reps, key=lambda r: r.period_end, reverse=True):  # 같은 달이 두 공시에 있으면 최신 기준일 공시의 값
        for cid, vals in rep.returns.items():
            for month, v in zip(rep.months, vals):
                if v is None or (month, cid) in monthly:
                    continue
                monthly[(month, cid)] = {
                    "month": month, "month_end": month_end(month), "class_id": cid,
                    "ticker": tickers[cid].ticker if cid in tickers else "", "return": v, "period_end": rep.period_end,
                    "accession": rep.filing.accession, "form": rep.filing.form, "accepted_date": rep.filing.accepted_date,
                    "source_url": rep.source_url or rep.filing.url,
                }
    rows = sorted(monthly.values(), key=lambda r: (r["class_id"], r["month"]))
    quarterly = []
    by_class_q: dict[tuple[str, str], list[dict]] = {}
    for r in rows:
        by_class_q.setdefault((r["class_id"], quarter_end_of(r["month"])), []).append(r)
    for (cid, q_end), ms in sorted(by_class_q.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        if len(ms) != 3:
            continue
        g = 1.0
        for m in ms:
            g *= 1 + m["return"]
        quarterly.append({"quarter_end": q_end, "class_id": cid, "ticker": ms[0]["ticker"], "return": round(g - 1, 8),
                          "months": [m["month"] for m in ms], "accessions": sorted({m["accession"] for m in ms})})
    seen = {r["class_id"] for r in rows}
    classes = [{"class_id": c.class_id, "class_name": c.name, "ticker": c.ticker} for c in series.classes if c.class_id in seen]
    classes += [{"class_id": cid, "class_name": "", "ticker": ""} for cid in sorted(seen - {c["class_id"] for c in classes})]
    notes = []
    if not reps:
        notes.append("기준 시점까지 접수된 NPORT-P 공시가 없음" if as_of else "NPORT-P 공시가 없음")
    if replaced:
        notes.append(f"정정으로 대체된 공시 {len(replaced)}건은 쓰지 않음")
    gaps = _gaps(sorted({r["month"] for r in rows}))
    if gaps:
        notes.append(f"수익률이 빠진 달: {', '.join(gaps)}")
    notes.append("월간 총수익률은 공시(Item B.5)에 백분율로 적힌 값을 소수로 바꾼 것이다(분배금 재투자 가정, 클래스별 보수 차감 후). "
                 "공시마다 적은 자릿수가 다르다(예전 공시는 소수 둘째 자리)")
    fetched = max((r.fetched_at for r in reps if r.fetched_at), default=None)
    return FundReturns(series=series, as_of=_iso(as_of), classes=classes, monthly=rows, quarterly=quarterly, notes=notes,
                       fetched_at=fetched)


def _gaps(months: list[str]) -> list[str]:
    out = []
    for a, b in zip(months, months[1:]):
        k = _months_between(a, b)
        out += [_ym_text(_shift(_ym(a), i)) for i in range(1, k)]
    return out


# ---------------------------------------------------------------------------
# 7. 보유 종목 → edgar.Holdings (analytics.compare 로 분기 비교 가능)
# ---------------------------------------------------------------------------
def holdings_from_report(rep: NportReport, positions: list[FundPosition]) -> Holdings:
    """N-PORT 보유 종목을 13F 와 같은 Holdings 로. 공시는 달러 단위라 금액 단위 점검·표지 대조는 하지 않는다."""
    f = rep.filing
    filing = Filing13F(cik=f.cik, form=f.form, accession=f.accession, filing_date=f.filing_date, period=rep.period_end,
                       accepted=f.accepted)
    usable = [p for p in positions if p.shares > 0 and p.value_usd >= 0]
    excluded = [p for p in positions if not (p.shares > 0 and p.value_usd >= 0)]
    notes = []
    basis: dict[str, int] = {}
    for p in positions:
        basis[p.id_basis] = basis.get(p.id_basis, 0) + 1
    if basis.get("isin_cusip"):
        notes.append(f"CUSIP 칸이 비어 ISIN 에서 CUSIP·CINS 를 꺼낸 행 {basis['isin_cusip']}개(미국·캐나다·역외 발행인)")
    other = sum(basis.get(k, 0) for k in ("isin", "other", "name"))
    if other:
        notes.append(f"CUSIP 이 없는 행 {other}개(ISIN {basis.get('isin', 0)}, 기타 식별자 {basis.get('other', 0)}, 이름만 "
                     f"{basis.get('name', 0)})는 '~'로 시작하는 대체 키로 분기 간 같은 종목을 맞춘다. 발행인 단위 합산에는 쓰지 않는다")
    if excluded:
        notes.append(f"수량이 0 이하이거나 평가액이 음수인 행 {len(excluded)}개(공매도·매도 포지션·파생상품 평가손 등, 평가액 합계 "
                     f"${sum(p.value_usd for p in excluded):,.0f})는 분석에서 제외함")
    non_sh = [p for p in usable if p.share_type != "SH"]
    if non_sh:
        notes.append(f"주식·등록 펀드가 아닌 행 {len(non_sh)}개(채권·단기 운용 수단·파생상품 등)는 주식 집계에서 빠진다")
    total = sum(p.value_usd for p in positions)
    note = "순자산을 읽지 못해 보유 종목 합계를 대조하지 못함"
    if rep.net_assets_usd:
        note = f"보유 종목 평가액 합계 ${total:,.0f} ÷ 순자산 ${rep.net_assets_usd:,.0f} = {total / rep.net_assets_usd:.4f}"
    return Holdings(filing=filing, positions=usable, source_url=rep.source_url or f.url, fetched_at=rep.fetched_at, notes=notes,
                    cover=None, excluded_rows=excluded, reconciled=None, reconcile_note=note,
                    value_unit_check={"assumed": "USD", "implied": None, "note": "N-PORT 는 달러 단위(valUSD)"},
                    as_of=None)


# ---------------------------------------------------------------------------
# 8. SEC 에서 바로 쓰는 함수(성과 분석 모듈 등이 부른다)
# ---------------------------------------------------------------------------
class SecNport:
    """SecClient 로 N-PORT 를 읽는 묶음. 공시 원문과 읽은 결과는 프로세스 안에서 기억한다."""

    def __init__(self, client: SecClient | None = None):
        self.client = client or SecClient()
        self._reports: dict[str, NportReport] = {}
        self._lock = threading.Lock()

    def search(self, query: str, limit: int = 15) -> list[FundSeries]:
        return search_series(self.client, query, limit)

    def series(self, series_id: str) -> FundSeries | None:
        catalog, _, fetched_at = series_catalog(self.client)
        if series_id not in catalog and not self.client.offline and _age(fetched_at) > LIST_MAX_AGE:
            catalog = series_catalog(self.client, refresh=True)[0]
        return catalog.get(series_id)

    def filings(self, series_id: str, as_of=None) -> list[NportFiling]:
        return list_filings(self.client, series_id, as_of=as_of)

    def report(self, filing: NportFiling) -> NportReport:
        with self._lock:
            got = self._reports.get(filing.accession)
        if got is None:
            fetched = self.client.get(filing.url)
            got = parse_report(fetched.text, filing, filing.url, fetched.fetched_at)
            with self._lock:
                self._reports[filing.accession] = got
        return got

    def holdings(self, filing: NportFiling) -> list[FundPosition]:
        return parse_holdings(self.client.get(filing.url).text)

    def strategy(self, series: FundSeries, as_of=None) -> "FundStrategy":
        """투자 목적·주요 투자 전략(497K, 없으면 485BPOS). 규칙은 compose_strategy."""
        filings = list_filings(self.client, series.series_id, as_of=as_of, form="497K", forms=("497K",))
        if not filings:
            filings = list_filings(self.client, series.series_id, as_of=as_of, form="485BPOS", forms=("485BPOS",))
        return compose_strategy(series, filings, lambda f: strategy_lines(self.client, f, series.name), as_of=as_of)

    def resolve(self, series_or_cik) -> tuple[FundSeries, FundClass | None]:
        catalog, _, fetched_at = series_catalog(self.client)
        try:
            return resolve(series_or_cik, catalog)
        except NportInputError:
            if self.client.offline or _age(fetched_at) <= LIST_MAX_AGE:
                raise
            return resolve(series_or_cik, series_catalog(self.client, refresh=True)[0])  # 새 펀드일 수 있어 목록을 새로 받아 본다


# ---------------------------------------------------------------------------
# 근거 자료의 모양(도구가 근거 저장소에 넣는 data / display)
# ---------------------------------------------------------------------------
SCOPE = "등록 펀드 한 개(이 시리즈)의 값. 운용사의 별도 운용 계좌(일임)·다른 펀드·사모펀드의 자금 흐름은 들어 있지 않다"
_Q_KEYS = ("period_end", "months", "net_assets_usd", "prior_period_end", "prior_net_assets_usd", "sales_usd", "reinvestment_usd",
           "redemption_usd", "net_flow_usd", "net_flow_ex_reinvestment_usd", "net_flow_ratio", "accession", "form", "accepted_date",
           "notes")
_C_KEYS = ("quarter_end", "months", "sales_usd", "reinvestment_usd", "redemption_usd", "net_flow_usd", "ratio_base_date",
           "ratio_base_usd", "net_flow_ratio", "same_as_fund_quarter", "notes")


def search_facts(query: str, hits: list[FundSeries]) -> dict:
    """펀드 후보 검색 → 근거 data."""
    return {"query": query,
            "candidates": [{"series_id": s.series_id, "series_name": s.name, "registrant_name": s.registrant_name,
                            "tickers": [c.ticker for c in s.classes if c.ticker], "classes": len(s.classes)} for s in hits],
            "source": "SEC 투자회사 시리즈·클래스 목록(이름·티커로 찾은 후보)"}


def flows_facts(ff: FundFlows) -> tuple[dict, dict]:
    """자금 유출입 → (근거 data, 화면 display). 달별 값과 쓴 공시 목록은 화면용."""
    chain = ff.series_chain or [ff.series]
    multi = len(chain) > 1
    quarters = [{**({"series_id": q["series_id"]} if multi else {}), **{k: q.get(k) for k in _Q_KEYS}} for q in ff.quarters]
    data = {
        "series_id": ff.series.series_id,
        "series_name": ff.series.name,
        "registrant_name": ff.series.registrant_name,
        "tickers": [c.ticker for c in ff.series.classes if c.ticker],
        "series_chain": [{"series_id": s.series_id, "series_name": s.name} for s in chain] if multi else None,
        "as_of": ff.as_of,
        "scope": SCOPE,
        "quarters": quarters,
        "calendar_quarters": [{k: c.get(k) for k in _C_KEYS} for c in ff.calendar_quarters],
        "notes": list(ff.notes),
    }
    display = {"months": [dict(m) for m in ff.months], "filings": [dict(f) for f in ff.filings], "replaced": [dict(r) for r in ff.replaced]}
    return data, display


def flow_ratio_for(data: dict, period: str) -> float | None:
    """근거 data 에서 그 달력 분기(분기말 날짜)의 순유출입 비율. 없으면 None."""
    row = next((c for c in data.get("calendar_quarters") or [] if c.get("quarter_end") == period), None)
    return row.get("net_flow_ratio") if row else None


class RecordsNport:
    """미리 정리해 둔 값(가상 데이터·저장해 둔 표본)으로 SecNport 와 같은 일을 한다.

    data: {"series": [FundSeries 값], "filings": [NportFiling 값], "reports": {접수번호: {"period_end", "fiscal_year_end",
    "net_assets_usd", "total_assets_usd", "total_liabilities_usd", "is_final", "class_ids", "flows": [[판매, 재투자, 환매] × 3],
    "returns": {클래스 ID: [r1, r2, r3]}, "holdings": [보유 종목 값]}}}
    """

    def __init__(self, data: dict, *, base_url: str, fetched_at: str = ""):
        self.base_url, self.fetched_at = base_url, fetched_at
        self.catalog = {s["series_id"]: FundSeries(**{**s, "classes": tuple(FundClass(**c) for c in s.get("classes") or [])})
                        for s in data.get("series") or []}
        self._filings = [NportFiling(**f) for f in data.get("filings") or []]
        self._reports = data.get("reports") or {}
        self.strategies = data.get("strategies") or {}

    def search(self, query: str, limit: int = 15) -> list[FundSeries]:
        return match_series(self.catalog, query, limit)

    def resolve(self, key) -> tuple[FundSeries, FundClass | None]:
        return resolve(key, self.catalog)

    def filings(self, series_id: str, as_of=None) -> list[NportFiling]:
        limit = _iso(as_of)
        fs = [f for f in self._filings if f.series_id == series_id and (limit is None or f.accepted_date <= limit)]
        return sorted(fs, key=lambda f: (f.accepted or f.filing_date, f.accession), reverse=True)

    def report(self, filing: NportFiling) -> NportReport:
        r = self._reports.get(filing.accession)
        if r is None:
            raise NportInputError(f"가상 데이터에 공시 {filing.accession} 의 값이 없음")
        series = self.catalog.get(filing.series_id)
        p = r["period_end"]
        flows = [None if f is None else {"sales_usd": f[0], "reinvestment_usd": f[1], "redemption_usd": f[2]} for f in r.get("flows") or []]
        return NportReport(filing=filing, series_id=filing.series_id, series_name=series.name if series else "",
                           registrant_name=series.registrant_name if series else "", period_end=p,
                           fiscal_year_end=r.get("fiscal_year_end", ""), is_final=r.get("is_final"),
                           total_assets_usd=r.get("total_assets_usd"), total_liabilities_usd=r.get("total_liabilities_usd"),
                           net_assets_usd=r.get("net_assets_usd"), months=report_months(p), flows=(flows + [None] * 3)[:3],
                           returns={k: list(v) for k, v in (r.get("returns") or {}).items()}, class_ids=list(r.get("class_ids") or []),
                           source_url=f"{self.base_url}/{filing.accession}", fetched_at=self.fetched_at)

    def holdings(self, filing: NportFiling) -> list[FundPosition]:
        out = []
        for h in (self._reports.get(filing.accession) or {}).get("holdings") or []:
            rec = {"name": h.get("name", ""), "title": h.get("title", ""), "cusip": h.get("cusip", ""), "valUSD": str(h.get("value_usd", "")),
                   "balance": str(h.get("balance", "")), "units": h.get("units", "NS"), "assetCat": h.get("asset_category", "EC"),
                   "pctVal": str(h.get("pct_of_net_assets", "")), "payoffProfile": h.get("payoff_profile", "Long"),
                   "invCountry": h.get("country", ""), "lei": h.get("lei", ""), "put_call": h.get("put_call", ""),
                   "ids": {k: v for k, v in (("isin", h.get("isin")), ("other", h.get("other_id"))) if v}}
            out.append(_position(rec))
        return out

    def strategy(self, series: FundSeries, as_of=None) -> "FundStrategy":
        """data["strategies"][시리즈 ID] = {form, accession, filing_date, accepted, investment_objective, principal_strategies, …}."""
        rec = self.strategies.get(series.series_id)
        limit = _iso(as_of)
        out = FundStrategy(series=series, as_of=limit)
        accepted = (rec or {}).get("accepted") or (rec or {}).get("filing_date") or ""
        if not rec or (limit and accepted[:10] > limit):
            out.notes.append("기준 시점까지 접수된 투자설명서의 투자 목적·전략이 없음")
            return out
        for k in ("form", "accession", "filing_date", "investment_objective", "principal_strategies", "portfolio_managers",
                  "portfolio_turnover_pct"):
            setattr(out, k, rec.get(k))
        out.accepted_date = accepted[:10] or None
        out.source_url, out.fetched_at = f"{self.base_url}/{rec.get('accession', 'strategy')}", self.fetched_at
        return out


def split_keys(series_or_cik) -> list[str]:
    """'S000026760,S000089351' 또는 목록 → 키 목록(최대 3개). 한 펀드가 이어진 경우(전환·합병 전후)에만 여럿을 넣는다."""
    keys = series_or_cik if isinstance(series_or_cik, (list, tuple)) else str(series_or_cik).split(",")
    keys = [str(k).strip() for k in keys if str(k).strip()]
    if not keys:
        raise NportInputError("펀드 시리즈 ID(또는 티커·클래스 ID·등록 법인 CIK)를 넣으세요.")
    if len(keys) > 3:
        raise NportInputError("이어 붙일 수 있는 시리즈는 3개까지입니다.")
    return keys


def fund_flows(series_or_cik, as_of: date | str | None = None, *, quarters: int = 4, client: SecClient | None = None) -> FundFlows:
    """등록 펀드의 분기별 순자산과 자금 유출입(판매 + 재투자 − 환매)과 그 비율.

    series_or_cik 에 쉼표로 시리즈를 여럿 넣으면(최대 3개) 한 펀드가 이어진 것으로 보고 공시를 이어 붙인다(예: 'S000026760,S000089351').
    """
    src = SecNport(client)
    chain = [src.resolve(k)[0] for k in split_keys(series_or_cik)]
    filings = [f for s in dict.fromkeys(chain) for f in src.filings(s.series_id, as_of)]
    return compose_flows(list(dict.fromkeys(chain)), filings, src.report, as_of=as_of, quarters=quarters)


def fund_returns(series_or_cik, as_of: date | str | None = None, *, quarters: int = 12, client: SecClient | None = None) -> FundReturns:
    """등록 펀드(ETF 포함)의 클래스별 월간 총수익률과 달력 분기 복리 수익률, 각 값이 실린 공시.

    series_or_cik: 시리즈 ID(S…), 클래스 ID(C…), 티커, 등록 법인 CIK(시리즈가 하나일 때). as_of 가 있으면 그날까지 접수된
    공시만 쓴다. quarters: 읽을 공시 수(공시 하나에 세 달). 벤치마크로 쓸 때는 지수 ETF 의 시리즈를 넣는다
    (예: iShares Core S&P 500 ETF = S000004310, 티커 IVV).
    """
    src = SecNport(client)
    series, _ = src.resolve(series_or_cik)
    return compose_returns(series, src.filings(series.series_id, as_of), src.report, as_of=as_of, quarters=quarters)


def compose_holdings(series: FundSeries, filings: list[NportFiling], load: Loader, load_positions: Callable[[NportFiling], list[FundPosition]],
                     period: str | None = None, *, as_of: date | str | None = None) -> Holdings:
    """보고 기준일(period, 없으면 가장 최근)의 보유 종목. 그 기준일 공시가 없으면 NportInputError."""
    want = _iso(period) if period else None
    reps, _ = pick_reports(filings, load, as_of=as_of, periods=None if want else 1, want=want)
    if not reps:
        recent, _ = pick_reports(filings, load, as_of=as_of, periods=4)
        have = ", ".join(r.period_end for r in recent) or "없음"
        raise NportInputError(f"{series.name} 의 {want or '최근'} 기준 NPORT-P 공시가 없습니다(기준 시점 이전 접수분 기준). "
                              f"최근 보고 기준일: {have}")
    return holdings_from_report(reps[0], load_positions(reps[0].filing))


def get_fund_holdings(series_or_cik, period: str | None = None, *, as_of: date | str | None = None,
                      client: SecClient | None = None) -> Holdings:
    """펀드의 보유 종목(Part C)을 edgar.Holdings(FundPosition)로. period 는 보고 기준일(YYYY-MM-DD), 없으면 가장 최근."""
    src = SecNport(client)
    series, _ = src.resolve(series_or_cik)
    return compose_holdings(series, src.filings(series.series_id, as_of), src.report, src.holdings, period, as_of=as_of)


# ---------------------------------------------------------------------------
# 9. 펀드가 밝힌 투자 목적·주요 투자 전략(요약 투자설명서 497K, 없으면 투자설명서 485BPOS)
# ---------------------------------------------------------------------------
STRATEGY_FORMS = ("497K", "485BPOS")
FILING_INDEX = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/index.json"
FILING_DOC = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/{name}"


@dataclass
class FundStrategy:
    """요약 투자설명서(Form N-1A Item 2~5)의 투자 목적, 주요 투자 전략, 운용역 문단과 공시된 포트폴리오 회전율."""

    series: FundSeries
    as_of: str | None
    form: str | None = None  # 497K(요약 투자설명서) / 485BPOS(투자설명서)
    accession: str | None = None
    filing_date: str | None = None
    accepted_date: str | None = None
    source_url: str | None = None  # 읽은 문서 주소
    investment_objective: str | None = None
    principal_strategies: str | None = None
    portfolio_managers: str | None = None  # 'Portfolio Manager' 문단(운용역 이름·담당 시작 연도)
    portfolio_turnover_pct: float | None = None  # '… portfolio turnover rate was 6% of the average value …'
    fetched_at: str = ""
    notes: list[str] = field(default_factory=list)


_BLOCK_END = re.compile(r"</(?:p|div|tr|li|h[1-6]|table|ul|ol|center|title)\s*>|<br\s*/?>|<(?:p|div|tr|li|h[1-6]|table)\b[^>]*>", re.I)


def html_lines(markup: str) -> list[str]:
    """HTML → 줄 목록(문단·표 칸 경계에서 줄을 나눈다). 스크립트·스타일·숨김 XBRL 머리는 버린다."""
    import html as _html

    t = re.sub(r"(?is)<(script|style|ix:header)\b.*?</\1\s*>", " ", markup)
    t = re.sub(r"(?s)<!--.*?-->", " ", t)
    t = _BLOCK_END.sub("\n", t)
    t = re.sub(r"(?i)</t[dh]\s*>", " ", t)
    t = re.sub(r"<[^>]+>", " ", t)
    t = _html.unescape(t).replace("\xa0", " ")
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in t.splitlines()]
    # 쪽 번호·쪽 머리글(예: '2', 'PAGE 4 ∎ DODGE & COX STOCK FUND')은 문단 사이에 끼어 문장을 끊으므로 버린다
    return [ln for ln in lines if ln and not re.fullmatch(r"(?i)\d{1,3}|page\s+\d{1,3}\b.{0,80}", ln)]


_HEADS = {
    "objective": r"(?:the\s+fund'?s?\s+|fund\s+)?investment\s+objectives?",
    "fees": r"(?:fund\s+)?fees\s+and\s+expenses(?:\s+of\s+the\s+fund)?|annual\s+fund\s+operating\s+expenses|shareholder\s+fees",
    "turnover": r"portfolio\s+turnover",
    "strategies": r"principal\s+investment\s+strateg(?:y|ies)(?:\s+of\s+the\s+fund)?",
    "risks": r"principal\s+(?:investment\s+)?risks?(?:\s+of\s+investing(?:\s+in\s+the\s+fund)?)?",
    "performance": r"performance(?:\s+information)?|past\s+performance",
    "management": r"(?:management(?:\s+of\s+the\s+fund)?|investment\s+advis[eo]r)",
    # 운용역 문단: 'Portfolio Manager(s)', 표 머리 'Investment Adviser Portfolio Managers', 'Fund Management'(위원회 명단) 등
    "managers": r"(?:investment\s+advis[eo]r\s+)?portfolio\s+managers?(?:\s+team)?|fund\s+management|management(?:\s+of\s+the\s+fund)?"
                r"|portfolio\s+management(?:\s+team)?",
    "purchase": r"purchase\s+and\s+sale\s+of\s+(?:fund\s+)?shares|tax\s+information|payments\s+to\s+broker.*"
                r"|summary\s+of\s+other\s+important\s+information.*",
}


def _is_head(line: str, key: str) -> bool:
    s = line.strip().rstrip(".:").strip()
    return len(s) <= 90 and bool(re.fullmatch(_HEADS[key], s, re.I))


def _block(lines: list[str], start_key: str, stop_keys: tuple[str, ...], begin: int = 0, end: int | None = None,
           inline: bool = False) -> tuple[str | None, int]:
    """start_key 제목 줄 다음부터 stop_keys 제목 줄 앞까지. inline 이면 '제목. 본문'처럼 같은 줄에 붙은 경우도 찾는다."""
    end = len(lines) if end is None else end
    for i in range(begin, end):
        ln = lines[i]
        head = _is_head(ln, start_key)
        rest = ""
        if not head and inline:
            m = re.match(rf"^\s*({_HEADS[start_key]})\s*[.:]\s+(.+)$", ln, re.I)
            if m:
                head, rest = True, m.group(2)
        if not head:
            continue
        j = i + 1
        while j < end and not any(_is_head(lines[j], k) for k in stop_keys) and not (
                inline and any(re.match(rf"^\s*({_HEADS[k]})\s*[.:]\s+", lines[j], re.I) for k in stop_keys)):
            j += 1
        body = " ".join([rest, *lines[i + 1:j]]).strip()
        body = re.sub(r"\s+([,.;:)])", r"\1", re.sub(r"\s+", " ", body))
        return (body or None), i
    return None, -1


def _fund_start(lines: list[str], series_name: str) -> int:
    """여러 펀드가 든 투자설명서에서 이 펀드의 요약이 시작되는 줄(펀드 이름 바로 뒤의 '투자 목적' 제목). 없으면 0."""
    key = re.sub(r"[^a-z0-9]+", " ", series_name.lower()).strip()
    for i, ln in enumerate(lines):
        if _is_head(ln, "objective") or re.match(rf"^\s*{_HEADS['objective']}\s*[.:]\s+", ln, re.I):
            before = re.sub(r"[^a-z0-9]+", " ", " ".join(lines[max(0, i - 6): i + 2]).lower())
            if key and key in before:
                return max(0, i - 1)
    return 0


def parse_strategy(lines: list[str], series_name: str = "") -> dict:
    """요약 투자설명서 줄 목록 → 투자 목적, 주요 투자 전략, 운용역 문단, 포트폴리오 회전율(%)."""
    start = _fund_start(lines, series_name)
    objective, i_obj = _block(lines, "objective", ("fees", "turnover", "strategies", "risks"), start, inline=True)
    base = i_obj if i_obj >= 0 else start
    strategies, i_str = _block(lines, "strategies", ("risks", "performance", "management", "managers"), base, inline=True)
    managers, _ = _block(lines, "managers", ("purchase",), max(base, i_str), inline=True)
    if managers and len(managers) > 1500:
        managers = managers[:1500].rsplit(" ", 1)[0] + " …"
    scope = " ".join(lines[base: (i_str if i_str > base else base + 200)])
    m = re.search(r"portfolio\s+turnover\s+rate\s+(?:was|of)\s+(\d+(?:\.\d+)?)\s*%", scope, re.I)
    return {"investment_objective": objective, "principal_strategies": strategies, "portfolio_managers": managers,
            "portfolio_turnover_pct": float(m.group(1)) if m else None}


def compose_strategy(series: FundSeries, filings: list[NportFiling], load_lines: Callable[[NportFiling], tuple[list[str], str, str]],
                     *, as_of: date | str | None = None) -> FundStrategy:
    """as_of 까지 접수된 가장 최근 497K(없으면 485BPOS)에서 읽는다. load_lines(공시) → (줄 목록, 문서 주소, 받은 시각)."""
    limit = _iso(as_of)
    out = FundStrategy(series=series, as_of=limit)
    visible = [f for f in filings if limit is None or f.accepted_date <= limit]
    for form in STRATEGY_FORMS:
        for f in sorted((x for x in visible if x.form == form), key=lambda x: (x.accepted or x.filing_date, x.accession), reverse=True)[:3]:
            lines, url, fetched_at = load_lines(f)
            got = parse_strategy(lines, series.name)
            if not got["investment_objective"] and not got["principal_strategies"]:
                out.notes.append(f"{form} {f.accession}: 투자 목적·주요 투자 전략 제목을 찾지 못함")
                continue
            out.form, out.accession, out.filing_date, out.accepted_date = f.form, f.accession, f.filing_date, f.accepted_date
            out.source_url, out.fetched_at = url, fetched_at
            out.investment_objective = got["investment_objective"]
            out.principal_strategies = got["principal_strategies"]
            out.portfolio_managers = got["portfolio_managers"]
            out.portfolio_turnover_pct = got["portfolio_turnover_pct"]
            if form != "497K":
                out.notes.append("요약 투자설명서(497K)가 없어 투자설명서(485BPOS)의 이 펀드 요약에서 읽음")
            for k, label in (("investment_objective", "투자 목적"), ("principal_strategies", "주요 투자 전략"),
                             ("portfolio_managers", "운용역 문단"), ("portfolio_turnover_pct", "포트폴리오 회전율")):
                if got[k] is None:
                    out.notes.append(f"{label}을(를) 찾지 못함")
            return out
    out.notes.append("기준 시점까지 접수된 요약 투자설명서(497K)·투자설명서(485BPOS)에서 투자 목적·전략을 찾지 못함")
    return out


_INDEX_ROW = re.compile(r"<tr[^>]*>(.*?)</tr>", re.I | re.S)
_ROW_DOC = re.compile(r'href="/Archives/edgar/data/\d+/\d+/([^"/?#]+)"', re.I)
_ROW_NUM = re.compile(r"<td[^>]*>\s*(\d+)\s*</td>", re.I)


def _documents_from_index_page(text: str) -> list[tuple[str, int]]:
    """공시 색인 페이지(-index.htm)의 문서 표: [(문서 이름, 크기)]. 크기 칸은 그 줄의 마지막 숫자 칸이다."""
    out = []
    for row in _INDEX_ROW.findall(text):
        m = _ROW_DOC.search(row)
        if m:
            nums = _ROW_NUM.findall(row)
            out.append((m.group(1), int(nums[-1]) if nums else 0))
    return out


def _filing_documents(client: SecClient, f: NportFiling) -> list[tuple[str, int]]:
    """공시 폴더의 HTML·텍스트 문서(크기 큰 순). 폴더 목록(index.json)을 받지 못하면 공시 색인 페이지에서 읽는다
    (SEC 가 index.json 을 한동안 404 로 주거나 특정 공시만 502 를 준 일이 있다. diligent/edgar.py 와 같은 대처)."""
    import httpx

    acc = f.accession.replace("-", "")
    try:
        idx = client.get(FILING_INDEX.format(cik=f.cik, acc=acc)).json()
        items = [(it.get("name", ""), int(it.get("size") or 0)) for it in idx.get("directory", {}).get("item", [])]
    except (SecAccessError, httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as first:
        try:
            page = client.get(f"https://www.sec.gov/Archives/edgar/data/{f.cik}/{acc}/{f.accession}-index.htm").text
        except (SecAccessError, httpx.HTTPError):
            raise first from None
        items = _documents_from_index_page(page)
        if not items:
            raise first from None
    out = [(name, size) for name, size in items
           if re.search(r"\.(?:htm|html|txt)$", name, re.I) and "index" not in name.lower() and not name.startswith(f.accession)]
    return sorted(out, key=lambda x: -x[1])


def strategy_lines(client: SecClient, f: NportFiling, series_name: str = "") -> tuple[list[str], str, str]:
    """공시의 문서 가운데 이 펀드 이름이 나오는 가장 큰 HTML 문서의 줄 목록(최대 3개 문서를 본다)."""
    docs = _filing_documents(client, f)
    key = re.sub(r"[^a-z0-9]+", " ", series_name.lower()).strip()
    first = None
    for name, _ in docs[:3]:
        url = FILING_DOC.format(cik=f.cik, acc=f.accession.replace("-", ""), name=name)
        fetched = client.get(url)
        lines = html_lines(fetched.text) if re.search(r"\.html?$", name, re.I) else [ln.strip() for ln in fetched.text.splitlines() if ln.strip()]
        if first is None:
            first = (lines, url, fetched.fetched_at)
        flat = re.sub(r"[^a-z0-9]+", " ", " ".join(lines[:400]).lower())
        if not key or key in flat:
            return lines, url, fetched.fetched_at
    return first or ([], "", "")


def fund_strategy_text(series_or_cik, as_of: date | str | None = None, *, client: SecClient | None = None) -> FundStrategy:
    """펀드가 투자설명서에 밝힌 투자 목적·주요 투자 전략(선정 논리의 출발점으로 쓴다), 운용역 문단, 공시된 포트폴리오 회전율.

    as_of 가 있으면 그날까지 접수된 공시만 쓴다. 요약 투자설명서(497K)를 먼저, 없으면 투자설명서(485BPOS)의 이 펀드 요약을 읽는다.
    """
    src = SecNport(client)
    return src.strategy(src.resolve(series_or_cik)[0], as_of)
