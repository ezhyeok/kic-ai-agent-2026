"""EDGAR: 운용사 식별, 13F 공시 목록, 13F 표지(Cover/Summary)와 보유내역(Information Table) 파싱.

이 계층이 보장하는 것
- 표지(primary_doc.xml)의 합계와 실제로 읽은 행 수·금액을 대조한다(`Holdings.reconciled`).
- 분기 보유내역은 정정 공시를 반영한 '그 시점의 최신 상태'로 만들 수 있다(`get_quarter_holdings`).
  전체 재작성(RESTATEMENT)은 앞선 공시를 대체하고, 추가 보유(NEW HOLDINGS)는 더한다(SEC Form 13F FAQ 58).
- 제출 기한은 분기말 + 45일이며 주말·연방 공휴일이면 다음 영업일이다(Exchange Act Rule 0-3(a), FAQ 25).
- 금액 단위는 제출일 기준(2023-01-03 이전 '천 달러')으로 읽되, 공시마다 보통주의 주당 금액으로 단위를 확인한다
  (`check_value_unit`). 주당 금액이 분명히 반대 단위를 가리키고 표지 합계와도 어긋나지 않으면 그 단위로 고쳐 읽고
  (예: 2023년 이후에도 천 달러로 적은 공시는 ×1000), 판단과 근거를 `Holdings.value_unit_check` 와 주의 문구에 남긴다.
- 주식 수가 0이거나 금액이 없는 행은 `positions` 에 넣지 않고 `excluded_rows` 로 분리한다
  (주가를 계산할 수 없어 주가·매매 효과 분해가 깨지기 때문). 합계 대조에는 포함한다.
"""

from __future__ import annotations

import math
import re
import statistics
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from functools import lru_cache
from urllib.parse import quote

from lxml import etree

from .sec_client import SecAccessError, SecClient

ENTITY_SEARCH = "https://efts.sec.gov/LATEST/search-index?keysTyped={q}"
SUBMISSIONS = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
# 분기 전체 공시 색인(master.idx 의 gzip 판). 줄마다 'CIK|Company Name|Form Type|Date Filed|Filename'.
# 분기 동안 밤마다 다시 만들고, 분기 마지막 날 밤에 만든 것이 마지막이다.
FULL_INDEX = "https://www.sec.gov/Archives/edgar/full-index/{year}/QTR{qtr}/master.gz"
HOLDINGS_FORMS = ("13F-HR", "13F-HR/A")  # 보유내역 보고(원본·정정). 13F-NT(통지)는 보유내역이 없어 넣지 않는다
FILING_DIR = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc_nodash}/"
FILING_INDEX_PAGE = FILING_DIR + "{acc}-index.htm"
PRIMARY_DOC = "primary_doc.xml"

# 2023-01-03 이후 제출분부터 13F 금액 단위가 '천 달러'에서 '달러'로 바뀌었다.
VALUE_IN_DOLLARS_SINCE = date(2023, 1, 3)

# 표지의 정정 유형(amendmentInfo/amendmentType) 값
AMEND_RESTATEMENT = "RESTATEMENT"  # 전체 재작성: 앞선 공시를 대체
AMEND_NEW_HOLDINGS = "NEW HOLDINGS"  # 추가 보유: 앞선 공시에 더함

FILING_DEADLINE_DAYS = 45

# 금액 단위 판단(check_value_unit): 보통주 종목(같은 종목코드는 합산)의 주당 금액 = 공시에 적힌 금액 ÷ 주식 수.
# 천 달러로 적으면 주당 금액이 실제 주가의 1/1000(대개 0.01~0.5)이 된다. 기준값은 SEC 13F 자료 전체(2026년 6~8월 제출
# 9,900건, 2022년 10~12월 제출 7,206건)에서 종목코드마다 다른 공시들의 주당 금액(시장 가격)과 견주어 단위를 확인하고 정했다:
# 천 달러 공시의 중앙값은 최대 0.54, 달러 공시는 하위 1%가 8.3. 이 기준으로 고쳐 읽게 되는 정상 공시는 두 자료 모두 0건.
UNIT_CHECK_MIN_ROWS = 5  # 판단에 쓰는 보통주 종목이 이보다 적으면 판단하지 않는다
UNIT_THOUSANDS_BELOW = 1.0  # 주당 금액 중앙값이 1 미만이면 '천 달러'로 적은 공시
UNIT_DOLLARS_FROM = 5.0  # 5 이상이면 '달러'로 적은 공시. 그 사이는 판단하지 않는다
# 기준에서 반대쪽으로 10배 넘게 떨어진 종목(천 달러 판단이면 10 이상, 달러 판단이면 0.5 미만)이 max(1개, 10%)를 넘으면
# 판단하지 않는다: 단위가 섞인 공시, 워런트·초소형주가 많은 달러 공시를 거른다.
UNIT_FAR_SHARE = 0.10
# 고쳐 읽을 때 표지 합계 ÷ 보유내역 합계(적힌 숫자끼리)가 1배(같은 단위) 또는 1,000배·1/1,000배(표지만 제출일 규칙의
# 단위)에서 이 배수 안이어야 한다. 어느 쪽도 아니면(행과 금액 칸이 뒤바뀐 공시 등) 고쳐 쓰지 않고 알리기만 한다.
UNIT_COVER_BAND = 4.0
# 보통주가 아닌 행(워런트·권리·유닛·채권)은 주당 금액이 원래 1 안팎이어서 판단에서 뺀다(증권 종류 칸 titleOfClass 로 가린다).
_NOT_COMMON = re.compile(
    r"\b(WTS?|WARRANTS?|WARR|WRT|WRNT|RIGHTS?|RTS?|UNITS?|NOTES?|NTS?|BONDS?|BDS?|DEBT|DEBS?|DBCV|SDCV|CONV|MTNF?|FRNT"
    r"|BILLS?)\b|W EXP|EXP \d|%",
    re.IGNORECASE,
)

# '추가 보유'로 표시된 정정이 기존 표의 종목을 이 비율 이상 다시 담고 있으면 전체 재작성으로 본다.
FULL_TABLE_OVERLAP = 0.5
FULL_TABLE_MIN_KEYS = 3

CONFIDENTIAL_NOTE = (
    "표지에 비공개 처리(confidential treatment) 표시가 있음: 일부 보유 종목이 이 공시에서 빠져 있어 "
    "종목 수·집중도·매매 규모가 실제보다 작게 보일 수 있음"
)


class NoInfoTableError(ValueError):
    """공시에 보유내역 표(Information Table)가 없다(2013년 이전 텍스트 공시, 표지만 낸 정정 등)."""


@dataclass(frozen=True)
class Entity:
    cik: int
    name: str


@dataclass(frozen=True)
class Filing13F:
    cik: int
    form: str  # 13F-HR, 13F-HR/A, 13F-NT ...
    accession: str
    filing_date: str
    period: str  # reportDate (분기말)
    accepted: str = ""  # SEC 접수 시각(ISO, UTC) — 과거 시점(as_of) 필터 기준

    @property
    def is_amendment(self) -> bool:
        return self.form.endswith("/A")

    @property
    def acc_nodash(self) -> str:
        return self.accession.replace("-", "")

    @property
    def index_url(self) -> str:
        return FILING_INDEX_PAGE.format(cik=self.cik, acc_nodash=self.acc_nodash, acc=self.accession)

    @property
    def accepted_date(self) -> str:
        """SEC 접수일(YYYY-MM-DD). 접수 시각이 없으면 제출일."""
        return (self.accepted or self.filing_date)[:10]


@dataclass(frozen=True)
class CoverPage:
    """13F 표지·요약 페이지(primary_doc.xml). 값이 문서에 없으면 None 또는 빈 문자열."""

    report_type: str = ""  # 13F HOLDINGS REPORT / 13F COMBINATION REPORT / 13F NOTICE
    is_amendment: bool = False
    amendment_no: int | None = None
    amendment_type: str = ""  # RESTATEMENT / NEW HOLDINGS / ""(정정 아님)
    confidential_omitted: bool | None = None  # isConfidentialOmitted. 2023년 이전 양식에는 항목이 없어 None
    other_managers_count: int | None = None
    table_entry_total: int | None = None
    table_value_total: float | None = None  # 표지에 적힌 값 그대로(달러 환산은 Holdings.table_value_total_usd)
    schema_version: str = ""  # 예: X0202. 2023년 이전 양식에는 없음
    submission_type: str = ""  # 13F-HR, 13F-HR/A, 13F-NT ...
    period: str = ""  # reportCalendarOrQuarter (YYYY-MM-DD)
    conf_denied_expired: bool | None = None  # 비공개 처리 요청이 기각·만료되어 내는 정정인지
    date_denied_expired: str = ""
    reason_non_confidential: str = ""
    accession: str = ""
    source_url: str = ""
    fetched_at: str = ""


@dataclass(frozen=True)
class Position:
    issuer: str
    title_class: str
    cusip: str
    value_usd: float
    shares: float
    share_type: str  # SH(주식) / PRN(원금)
    put_call: str  # "" / "Put" / "Call"
    discretion: str


@dataclass
class Holdings:
    """한 공시(또는 정정을 반영한 한 분기)의 보유내역과 그 품질 점검 결과."""

    filing: Filing13F  # 정정을 반영한 경우 기준이 된 공시(원본 또는 전체 재작성 정정)
    positions: list[Position]  # 분석에 쓰는 행(공시에 적힌 행 단위, 주식 수 > 0 이고 금액이 있는 행만)
    source_url: str
    fetched_at: str
    notes: list[str] = field(default_factory=list)  # 담당자가 읽는 주의 문구
    # --- 표지 합계 대조 ---
    cover: CoverPage | None = None  # 기준 공시의 표지. 없으면 None
    rows_parsed: int | None = None  # 읽은 행 수(제외한 행 포함)
    table_entry_total: int | None = None  # 표지의 행 수
    value_parsed_usd: float | None = None  # 읽은 금액 합계(달러, 제외한 행 포함)
    table_value_total_usd: float | None = None  # 표지의 금액 합계(달러로 환산)
    reconciled: bool | None = None  # True 일치 / False 불일치 / None 표지가 없어 대조 못 함
    reconcile_note: str = ""
    # --- 데이터 품질 ---
    excluded_rows: list[Position] = field(default_factory=list)  # 주식 수 0 또는 금액 없음 → 분석 제외
    value_unit_check: dict = field(default_factory=dict)  # check_value_unit() 결과(금액 단위 판단과 근거, 고쳐 읽었는지)
    # --- 정정 반영 ---
    composition: list[dict] = field(default_factory=list)  # 어떤 공시를 어떻게 썼는지(get_quarter_holdings)
    as_of: str | None = None

    def __post_init__(self):
        if self.rows_parsed is None:
            self.rows_parsed = len(self.positions) + len(self.excluded_rows)
        if self.value_parsed_usd is None:
            self.value_parsed_usd = sum(p.value_usd for p in self.positions) + sum(
                p.value_usd for p in self.excluded_rows
            )

    @property
    def confidential_omitted(self) -> bool | None:
        """표지에 '비공개 처리로 일부 보유 종목을 뺐다'고 적혀 있는지."""
        return self.cover.confidential_omitted if self.cover else None

    @property
    def composition_label(self) -> str:
        """화면용 한 줄: '원본', '원본 + 정정 1건 반영', '정정 1건 반영(원본 대체)'."""
        return composition_label(self.composition)

    def aggregated(self) -> list[Position]:
        """같은 종목(CUSIP·옵션 구분·주식/원금 구분)을 한 행으로 합친 목록."""
        return aggregate_positions(self.positions)

    @property
    def n_securities(self) -> int:
        return len({_key(p) for p in self.positions})


# ---------------------------------------------------------------- 날짜·숫자 해석
def _to_date(d: str | date) -> date:
    if isinstance(d, datetime):
        return d.date()
    return d if isinstance(d, date) else date.fromisoformat(str(d)[:10])


def _num(text: str | None) -> float | None:
    t = (text or "").replace(",", "").strip()
    if not t:
        return None
    try:
        x = float(t)
    except ValueError:
        return None
    return x if math.isfinite(x) else None


def _int(text: str | None) -> int | None:
    x = _num(text)
    return int(x) if x is not None else None


def _bool(text: str | None) -> bool | None:
    t = (text or "").strip().lower()
    if t in ("true", "y", "yes", "1"):
        return True
    if t in ("false", "n", "no", "0"):
        return False
    return None


def _iso_date(text: str | None) -> str:
    """표지의 날짜(MM-DD-YYYY) → YYYY-MM-DD. 해석하지 못하면 원문 그대로."""
    t = (text or "").strip()
    parts = t.split("-")
    if len(parts) == 3 and len(parts[2]) == 4:
        return f"{parts[2]}-{parts[0].zfill(2)}-{parts[1].zfill(2)}"
    return t


def _usd(x: float) -> str:
    return f"${x:,.0f}"


def value_multiplier(filing_date: str | None) -> float:
    """제출일 기준 금액 단위: 2023-01-03 이전 제출분은 '천 달러'(×1000), 이후는 '달러'."""
    if filing_date and _to_date(filing_date) < VALUE_IN_DOLLARS_SINCE:
        return 1000.0
    return 1.0


# ---------------------------------------------------------------- 제출 기한
def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    d = date(year, month, 1)
    d += timedelta(days=(weekday - d.weekday()) % 7)
    return d + timedelta(weeks=n - 1)


def _last_weekday(year: int, month: int, weekday: int) -> date:
    d = date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)
    return d - timedelta(days=(d.weekday() - weekday) % 7)


def _observed(d: date) -> date:
    """토요일 공휴일은 금요일, 일요일 공휴일은 월요일에 쉰다."""
    if d.weekday() == 5:
        return d - timedelta(days=1)
    if d.weekday() == 6:
        return d + timedelta(days=1)
    return d


@lru_cache(maxsize=None)
def us_federal_holidays(year: int) -> frozenset[date]:
    """그 해 미국 연방 공휴일의 실제 휴무일(대체 휴무 반영). 1월 1일이 토요일이면 전년 12월 31일이 들어간다."""
    days = [
        date(year, 1, 1),  # New Year's Day
        _nth_weekday(year, 2, 0, 3),  # Washington's Birthday
        _last_weekday(year, 5, 0),  # Memorial Day
        date(year, 7, 4),  # Independence Day
        _nth_weekday(year, 9, 0, 1),  # Labor Day
        _nth_weekday(year, 10, 0, 2),  # Columbus Day
        date(year, 11, 11),  # Veterans Day
        _nth_weekday(year, 11, 3, 4),  # Thanksgiving
        date(year, 12, 25),  # Christmas
    ]
    if year >= 1986:
        days.append(_nth_weekday(year, 1, 0, 3))  # Martin Luther King Jr. Day
    if year >= 2021:
        days.append(date(year, 6, 19))  # Juneteenth
    return frozenset(_observed(d) for d in days)


def is_business_day(d: date) -> bool:
    if d.weekday() >= 5:
        return False
    return d not in us_federal_holidays(d.year) and d not in us_federal_holidays(d.year + 1)


def filing_deadline(period: str | date) -> date:
    """13F 제출 기한: 분기말 + 45일, 그날이 주말·연방 공휴일이면 다음 영업일.

    예) 2025-12-31 → 2026-02-14(토) → 2026-02-16(월, 공휴일) → 2026-02-17(화).
    연방 공휴일이 아닌 임시 휴무(국가 애도일 등)는 반영하지 않는다.
    """
    d = _to_date(period) + timedelta(days=FILING_DEADLINE_DAYS)
    while not is_business_day(d):
        d += timedelta(days=1)
    return d


def days_past_deadline(period: str | date, filing_date: str | date) -> int:
    """제출일 − 제출 기한(일). 0 이하이면 기한 안에 냈다."""
    return (_to_date(filing_date) - filing_deadline(period)).days


# ---------------------------------------------------------------- 공시 목록
def search_entities(client: SecClient, name: str, limit: int = 8) -> list[Entity]:
    data = client.get(ENTITY_SEARCH.format(q=quote(name))).json()
    out = []
    for hit in data.get("hits", {}).get("hits", [])[:limit]:
        out.append(Entity(cik=int(hit["_id"]), name=hit["_source"]["entity"]))
    return out


def get_submissions(client: SecClient, cik: int) -> dict:
    return client.get(SUBMISSIONS.format(cik=cik)).json()


def complete_quarters(today: date | None = None, n: int = 2) -> list[tuple[int, int]]:
    """오늘 이전에 끝난 최근 달력 분기 n 개, 최근 순: [(연도, 분기)]. 2026-11-12 → [(2026, 3), (2026, 2)]."""
    today = today or date.today()
    year, qtr = today.year, (today.month - 1) // 3 + 1  # 진행 중인 분기
    out = []
    for _ in range(n):
        year, qtr = (year - 1, 4) if qtr == 1 else (year, qtr - 1)
        out.append((year, qtr))
    return out


def quarter_last_day(year: int, qtr: int) -> date:
    return (date(year + 1, 1, 1) if qtr == 4 else date(year, 3 * qtr + 1, 1)) - timedelta(days=1)


def scan_form_index(lines: Iterable[str], forms: tuple[str, ...] = HOLDINGS_FORMS) -> tuple[dict[int, tuple[str, str]], dict[int, int]]:
    """분기 색인(master.idx) 줄 → ({그 양식을 낸 CIK: (가장 늦은 제출 때의 이름, 그 제출일)}, {CIK: 전체 공시 줄 수}).

    머리말 줄과 모양이 다른 줄은 건너뛴다. 제출일은 YYYY-MM-DD 로 맞춘다(오래된 색인의 YYYYMMDD 도 읽는다).
    """
    found: dict[int, tuple[str, str]] = {}
    counts: dict[int, int] = {}
    wanted = frozenset(forms)
    for line in lines:
        parts = line.rstrip("\r\n").split("|")
        if len(parts) != 5 or not parts[0].isdigit():
            continue
        cik = int(parts[0])
        counts[cik] = counts.get(cik, 0) + 1
        if parts[2] not in wanted:
            continue
        filed = parts[3].strip()
        if len(filed) == 8 and filed.isdigit():
            filed = f"{filed[:4]}-{filed[4:6]}-{filed[6:]}"
        if cik not in found or filed >= found[cik][1]:
            found[cik] = (" ".join(parts[1].split()), filed)
    return found, counts


def list_13f_filings(client: SecClient, cik: int) -> list[Filing13F]:
    """최근 공시 목록에서 13F 계열만 최신순으로 반환."""
    sub = get_submissions(client, cik)
    r = sub["filings"]["recent"]
    out = []
    for i, form in enumerate(r["form"]):
        if form.startswith("13F"):
            out.append(
                Filing13F(
                    cik=cik,
                    form=form,
                    accession=r["accessionNumber"][i],
                    filing_date=r["filingDate"][i],
                    period=r["reportDate"][i],
                    accepted=r.get("acceptanceDateTime", [""] * len(r["form"]))[i],
                )
            )
    return out


def filter_as_of(filings: list[Filing13F], as_of: date | None) -> list[Filing13F]:
    """as_of 날짜 당일까지 SEC에 접수된 공시만 남긴다(미래 정보 차단)."""
    if as_of is None:
        return filings
    return [f for f in filings if date.fromisoformat((f.accepted or f.filing_date)[:10]) <= as_of]


def select_quarter_filings(filings: list[Filing13F]) -> dict[str, dict]:
    """분기별로 원본 13F-HR 한 건과 정정(13F-HR/A) 목록을 묶는다."""
    by_period: dict[str, dict] = {}
    for f in filings:
        slot = by_period.setdefault(f.period, {"original": None, "amendments": [], "notice": None})
        if f.form == "13F-HR":
            if slot["original"] is None or f.filing_date > slot["original"].filing_date:
                slot["original"] = f
        elif f.form == "13F-HR/A":
            slot["amendments"].append(f)
        elif f.form.startswith("13F-NT"):
            slot["notice"] = f
    return dict(sorted(by_period.items(), reverse=True))


# ---------------------------------------------------------------- XML
def _xml_root(xml_text: str | bytes):
    parser = etree.XMLParser(resolve_entities=False, no_network=True)
    return etree.fromstring(xml_text.encode("utf-8") if isinstance(xml_text, str) else xml_text, parser)


def _local(tag) -> str:
    return etree.QName(tag).localname if isinstance(tag, str) else ""


def _child_text(el, name: str) -> str:
    for c in el.iter():
        if _local(c.tag) == name:
            return (c.text or "").strip()
    return ""


def _filing_base(filing: Filing13F) -> str:
    return FILING_DIR.format(cik=filing.cik, acc_nodash=filing.acc_nodash)


# 공시 폴더 목록(index.json)을 받지 못할 때 문서 이름을 읽는 곳(앞에서부터): 공시 색인 페이지의 문서 링크, 머리글 페이지와 전체 제출
# 원문(.txt)의 <FILENAME> 줄. SEC 가 index.json 을 한동안 404 로 주거나(2026-12-05 오전 UTC), 특정 공시만 계속 502 를 준 일이 있다.
_DOC_FALLBACKS = (
    ("{acc}-index.htm", re.compile(r'href="/Archives/edgar/data/\d+/\d+/([^"/?#]+)"', re.I)),
    ("{acc}-index-headers.html", re.compile(r"&lt;FILENAME&gt;\s*([^\s<&]+)", re.I)),
    ("{acc}.txt", re.compile(r"^<FILENAME>\s*(\S+)", re.I | re.M)),
)


def _filing_documents(client: SecClient, filing: Filing13F) -> list[str]:
    import httpx

    base = _filing_base(filing)
    try:
        index = client.get(base + "index.json").json()
        return [it["name"] for it in index["directory"]["item"]]
    except (SecAccessError, httpx.HTTPError, ValueError, KeyError, TypeError) as first:
        error = first
    for page, pattern in _DOC_FALLBACKS:
        try:
            names = list(dict.fromkeys(pattern.findall(client.get(base + page.format(acc=filing.accession)).text)))
        except (SecAccessError, httpx.HTTPError) as e:
            error = error or e
            continue
        if names:
            return names
    raise error


def find_info_table_url(client: SecClient, filing: Filing13F) -> str:
    names = _filing_documents(client, filing)
    xmls = [n for n in names if n.lower().endswith(".xml") and n.lower() != PRIMARY_DOC]
    if not xmls:
        raise NoInfoTableError(f"Information Table XML을 찾지 못함: {filing.index_url}")
    preferred = [n for n in xmls if "info" in n.lower() or "table" in n.lower()]
    return _filing_base(filing) + (preferred or xmls)[0]


# ---------------------------------------------------------------- 표지
def parse_cover_page(
    xml_text: str | bytes, *, accession: str = "", source_url: str = "", fetched_at: str = ""
) -> CoverPage:
    """primary_doc.xml → CoverPage. 네임스페이스 접두어 유무와 무관하게 동작."""
    root = _xml_root(xml_text)
    amendment_no = _int(_child_text(root, "amendmentNo"))
    amendment_type = " ".join(_child_text(root, "amendmentType").upper().split())
    is_amendment = _bool(_child_text(root, "isAmendment"))
    submission_type = _child_text(root, "submissionType")
    if is_amendment is None:  # 항목이 빠진 공시는 다른 표시로 판단
        is_amendment = bool(amendment_type) or amendment_no is not None or submission_type.endswith("/A")
    return CoverPage(
        report_type=" ".join(_child_text(root, "reportType").upper().split()),
        is_amendment=is_amendment,
        amendment_no=amendment_no,
        amendment_type=amendment_type,
        confidential_omitted=_bool(_child_text(root, "isConfidentialOmitted")),
        other_managers_count=_int(_child_text(root, "otherIncludedManagersCount")),
        table_entry_total=_int(_child_text(root, "tableEntryTotal")),
        table_value_total=_num(_child_text(root, "tableValueTotal")),
        schema_version=_child_text(root, "schemaVersion"),
        submission_type=submission_type,
        period=_iso_date(_child_text(root, "reportCalendarOrQuarter") or _child_text(root, "periodOfReport")),
        conf_denied_expired=_bool(_child_text(root, "confDeniedExpired")),
        date_denied_expired=_iso_date(_child_text(root, "dateDeniedExpired")),
        reason_non_confidential=_child_text(root, "reasonForNonConfidentiality"),
        accession=accession,
        source_url=source_url,
        fetched_at=fetched_at,
    )


def get_cover_page(client: SecClient, filing: Filing13F) -> CoverPage | None:
    """공시의 표지(primary_doc.xml)를 받아 해석한다.

    표지가 없거나(2013년 이전 텍스트 공시), 오프라인 캐시에 없거나, XML이 깨졌으면 None.
    """
    url = _filing_base(filing) + PRIMARY_DOC
    try:
        if PRIMARY_DOC not in [n.lower() for n in _filing_documents(client, filing)]:
            return None
        fetched = client.get(url)
        return parse_cover_page(fetched.text, accession=filing.accession, source_url=url, fetched_at=fetched.fetched_at)
    except (SecAccessError, etree.XMLSyntaxError, KeyError, ValueError):
        return None


# ---------------------------------------------------------------- 보유내역
def _key(p: Position) -> tuple[str, str, str]:
    return (p.cusip, p.put_call, p.share_type)


def aggregate_positions(positions: list[Position]) -> list[Position]:
    """같은 (CUSIP, 옵션 구분, 주식/원금 구분) 행을 하나로 합친다.

    금액과 수량은 더하고, 이름은 첫 행을 따른다. 재량 구분이 서로 다르면 'MIXED'.
    주식(SH)과 원금(PRN)은 수량의 뜻이 달라 합치지 않는다.
    """
    out: dict[tuple, Position] = {}
    for p in positions:
        a = out.get(_key(p))
        out[_key(p)] = p if a is None else replace(
            a,
            value_usd=a.value_usd + p.value_usd,
            shares=a.shares + p.shares,
            discretion=a.discretion if a.discretion == p.discretion else "MIXED",
        )
    return list(out.values())


def _row_usable(value: float | None, shares: float | None) -> bool:
    """주식 수가 0 이하이거나 없으면, 또는 금액이 없거나 음수이면 분석에 쓸 수 없다.

    금액 0(반올림으로 0이 된 소액 포지션)은 쓸 수 있다: 주가 0으로 계산될 뿐 나눗셈이 깨지지 않는다.
    """
    return shares is not None and shares > 0 and value is not None and value >= 0


def _parse_rows(xml_text: str | bytes, filing_date: str | None) -> list[tuple[Position, bool]]:
    """Information Table 의 모든 행을 (Position, 분석 가능 여부)로 돌려준다. 숫자가 비었거나 깨져도 멈추지 않는다."""
    root = _xml_root(xml_text)
    multiplier = value_multiplier(filing_date)
    out = []
    for el in root.iter():
        if _local(el.tag) != "infoTable":
            continue
        value, shares = _num(_child_text(el, "value")), _num(_child_text(el, "sshPrnamt"))
        out.append((
            Position(
                issuer=_child_text(el, "nameOfIssuer"),
                title_class=_child_text(el, "titleOfClass"),
                cusip=_child_text(el, "cusip").upper(),
                value_usd=(value or 0.0) * multiplier,
                shares=shares or 0.0,
                share_type=_child_text(el, "sshPrnamtType") or "SH",
                put_call=_child_text(el, "putCall").capitalize(),
                discretion=_child_text(el, "investmentDiscretion"),
            ),
            _row_usable(value, shares),
        ))
    return out


def parse_info_table(
    xml_text: str | bytes, filing_date: str | None = None, *, include_unusable: bool = False
) -> list[Position]:
    """13F Information Table XML → Position 목록. 네임스페이스 접두어 유무와 무관하게 동작.

    기본값으로는 분석에 쓸 수 있는 행만 돌려준다(주식 수 > 0, 금액 있음).
    include_unusable=True 이면 공시에 적힌 모든 행을 돌려준다(빈 숫자는 0).
    """
    return [p for p, ok in _parse_rows(xml_text, filing_date) if ok or include_unusable]


_UNIT_WORDS = {"USD": "달러", "USD_THOUSANDS": "천 달러"}
_VALUE_UNITS = {(1.0, False): "dollars", (1000.0, False): "thousands",  # 제출일 규칙 그대로
                (1000.0, True): "thousands_detected", (1.0, True): "dollars_detected"}  # 주당 금액으로 고쳐 읽음


def _is_common_stock(p: Position) -> bool:
    """주당 금액으로 단위를 판단할 수 있는 행: 주식(SH) 현물, 주식 수·금액 > 0, 워런트·권리·유닛·채권이 아님."""
    return (p.share_type == "SH" and not p.put_call and p.shares > 0 and p.value_usd > 0
            and not _NOT_COMMON.search(p.title_class or ""))


def _near(ratio: float, target: float) -> bool:
    return target / UNIT_COVER_BAND <= ratio <= target * UNIT_COVER_BAND


def _price_text(x: float) -> str:
    """주당 가격 → '0.0884달러', '88.4달러', '69,785달러'."""
    if x >= 1000:
        return f"{x:,.0f}달러"
    text = f"{x:,.2f}" if x >= 1 else f"{x:.4f}" if x >= 0.001 else f"{x:.7f}"
    return text.rstrip("0").rstrip(".") + "달러"


def check_value_unit(
    positions: list[Position],
    filing_date: str | None,
    schema_version: str = "",
    *,
    cover_total: float | None = None,
    rows_total_usd: float | None = None,
) -> dict:
    """금액 단위 판단. 제출일 규칙으로 읽은 단위가 맞는지 공시 자신의 주당 금액으로 확인하고, 분명히 반대이면 고쳐 읽는다.

    positions 의 금액은 제출일 규칙으로 환산한 달러다(_parse_rows). 보통주 종목(같은 종목코드는 합산)마다
    적힌 금액 ÷ 주식 수(주당 금액)를 구해 그 중앙값으로 판단한다(기준값과 근거는 이 파일 머리의 UNIT_* 설명).
    - 1 미만이고 10 이상인 종목이 max(1개, 10%) 이하 → '천 달러'로 적은 공시(USD_THOUSANDS)
    - 5 이상이고 0.5 미만인 종목이 max(1개, 10%) 이하 → '달러'로 적은 공시(USD)
    - 그 밖은 판단 보류(AMBIGUOUS). 보통주 종목이 5개 미만이면 판단하지 않는다(None)
    판단이 제출일 규칙과 다르면 표지 합계(cover_total, 표지에 적힌 숫자)와 보유내역 합계(rows_total_usd, 제외한 행까지
    모든 행, 제출일 규칙의 달러)를 견준다. 같은 단위(약 1배)이거나 표지만 제출일 규칙의 단위(약 1,000배·1/1,000배)이면
    고쳐 읽고(applied), 어느 쪽도 아니면 고쳐 쓰지 않고 suspect 로 알린다. 표지 합계가 없으면 주당 금액만으로 고쳐 읽는다.

    반환(JSON 으로 옮길 수 있는 값만)
      assumed / implied: 제출일 규칙의 단위 / 주당 금액이 가리키는 단위
      value_unit: 최종 단위 "dollars" | "thousands"(제출일 규칙 그대로) | "thousands_detected" | "dollars_detected"(고쳐 읽음)
      applied, multiplier(적힌 금액 → 달러), cover_multiplier(표지 합계 → 달러), factor(제출일 규칙으로 읽은 금액에 곱할 수)
      priceable_rows(판단에 쓴 보통주 종목 수), share_below_1, median_price_as_filed(적힌 숫자 그대로의 주당 금액 중앙값)
      median_price_before / median_price_after: 제출일 규칙으로 / 최종 단위로 읽었을 때의 주당 가격 중앙값(달러)
      cover_ratio(표지 합계 ÷ 보유내역 합계, 적힌 숫자끼리), suspect, note(고쳐 읽었거나 확인이 필요할 때의 담당자용 문구)
    """
    mult = value_multiplier(filing_date)
    assumed = "USD_THOUSANDS" if mult == 1000.0 else "USD"
    book: dict[str, list[float]] = {}
    for p in positions:
        if _is_common_stock(p):
            b = book.setdefault(p.cusip, [0.0, 0.0])
            b[0] += p.value_usd / mult
            b[1] += p.shares
    prices = sorted(v / s for v, s in book.values())
    n = len(prices)
    median = statistics.median(prices) if n else None
    implied = None
    if n >= UNIT_CHECK_MIN_ROWS:
        allow = max(1.0, UNIT_FAR_SHARE * n)
        if median < UNIT_THOUSANDS_BELOW and sum(x >= 10 * UNIT_THOUSANDS_BELOW for x in prices) <= allow:
            implied = "USD_THOUSANDS"
        elif median >= UNIT_DOLLARS_FROM and sum(x < UNIT_DOLLARS_FROM / 10 for x in prices) <= allow:
            implied = "USD"
        else:
            implied = "AMBIGUOUS"
    raw_total = (sum(p.value_usd for p in positions) if rows_total_usd is None else rows_total_usd) / mult
    cover_ratio = cover_total / raw_total if cover_total and raw_total > 0 else None
    table_mult = cover_mult = mult
    applied = suspect = False
    if implied in _UNIT_WORDS and implied != assumed:
        new_mult = 1000.0 if implied == "USD_THOUSANDS" else 1.0
        if cover_ratio is None or _near(cover_ratio, 1.0):  # 표지도 같은 단위로 적었다(또는 표지 합계가 없다)
            table_mult = cover_mult = new_mult
            applied = True
        elif _near(cover_ratio, new_mult / mult):  # 표지 합계만 제출일 규칙의 단위로 적었다
            table_mult = new_mult
            applied = True
        else:
            suspect = True
    before = median * mult if median is not None else None
    after = median * table_mult if median is not None else None
    note = ""
    if applied:
        basis = f"주당 가격 중앙값 {_price_text(before)} → {_price_text(after)}, 보통주 {n}종목 기준"
        if table_mult == 1000.0:
            note = f"이 공시는 금액을 천 달러 단위로 적은 것으로 보여 1,000배로 환산했다({basis})"
        else:
            note = (f"이 공시는 2023-01-03 이전 제출분이지만 금액을 달러 단위로 적은 것으로 보여 천 달러 단위 규칙(×1,000)을 "
                    f"적용하지 않았다({basis})")
        if cover_mult != table_mult:
            cover_word = _UNIT_WORDS["USD_THOUSANDS" if cover_mult == 1000.0 else "USD"]
            note += f". 표지 합계는 {cover_word} 단위로 적혀 있어 그 단위로 대조했다"
    elif suspect:
        note = (f"금액 단위 확인 필요: 제출일({filing_date}) 기준 '{_UNIT_WORDS[assumed]}' 단위로 읽었으나 보통주 {n}종목의 "
                f"주당 가격 중앙값이 {_price_text(before)}여서 '{_UNIT_WORDS[implied]}' 단위로 적은 공시로 보임. 표지 합계와 "
                "보유내역 합계가 어느 단위로도 맞지 않아 금액은 고쳐 쓰지 않았음(실제 금액과 1,000배 다를 수 있음)")
    return {
        "assumed": assumed,
        "implied": implied,
        "value_unit": _VALUE_UNITS[(table_mult, applied)],
        "applied": applied,
        "multiplier": table_mult,
        "cover_multiplier": cover_mult,
        "factor": table_mult / mult,
        "priceable_rows": n,
        "share_below_1": (sum(1 for x in prices if x < 1.0) / n) if n else None,
        "median_price_as_filed": median,
        "median_price_before": before,
        "median_price_after": after,
        "cover_ratio": cover_ratio,
        "schema_version": schema_version,
        "suspect": suspect,
        "note": note,
    }


def _reconcile(rows_parsed: int, value_parsed_usd: float, cover: CoverPage | None, multiplier: float,
               rounding: float | None = None):
    """표지 합계와 대조 → (표지 행 수, 표지 금액(달러), 일치 여부, 설명).

    multiplier: 표지 합계에 곱해 달러로 바꾸는 수. rounding: 행마다 허용하는 반올림 단위(없으면 multiplier).
    """
    if cover is None or (cover.table_entry_total is None and cover.table_value_total is None):
        return None, None, None, "표지 합계가 없어 대조하지 못함"
    entry_total = cover.table_entry_total
    value_total = cover.table_value_total * multiplier if cover.table_value_total is not None else None
    rows_ok = entry_total is None or entry_total == rows_parsed
    # 행마다 반올림 차이를 1단위(달러 또는 천 달러)까지 허용
    unit = multiplier if rounding is None else rounding
    value_ok = value_total is None or abs(value_parsed_usd - value_total) <= max(rows_parsed, 1) * unit
    if rows_ok and value_ok:
        return entry_total, value_total, True, f"표지 합계와 일치: {rows_parsed}개 행, {_usd(value_parsed_usd)}"
    parts = []
    if not rows_ok:
        parts.append(f"행 수 {rows_parsed}개(표지 {entry_total}개)")
    if not value_ok:
        parts.append(f"금액 {_usd(value_parsed_usd)}(표지 {_usd(value_total)})")
        ratio = value_parsed_usd / value_total if value_total else 0
        if 900 <= ratio <= 1100 or (ratio and 900 <= 1 / ratio <= 1100):
            parts.append("금액이 약 1,000배 차이로, 표지와 보유내역의 금액 단위가 서로 다르게 적혔을 수 있음")
    return entry_total, value_total, False, "표지 합계와 불일치: " + ", ".join(parts)


def build_holdings(
    filing: Filing13F,
    rows: list[Position],
    source_url: str,
    fetched_at: str,
    cover: CoverPage | None = None,
    usable: list[bool] | None = None,
) -> Holdings:
    """공시에 적힌 모든 행(rows, 금액은 제출일 규칙으로 환산한 달러)으로 Holdings 를 만든다:
    금액 단위 판단(필요하면 고쳐 읽음), 분석 불가 행 분리, 표지 대조.

    usable 을 주지 않으면 주식 수 > 0 이고 금액 ≥ 0 인 행을 분석 가능으로 본다.
    """
    if usable is None:
        usable = [_row_usable(p.value_usd, p.shares) for p in rows]
    unit = check_value_unit([p for p, ok in zip(rows, usable) if ok], filing.filing_date,
                            cover.schema_version if cover else "", cover_total=cover.table_value_total if cover else None,
                            rows_total_usd=sum(p.value_usd for p in rows))
    if unit["applied"]:  # 주당 금액으로 단위를 고쳐 읽는다(천 달러로 적은 공시 ×1000, 2023년 이전 달러 공시 ÷1000)
        mult = value_multiplier(filing.filing_date)
        rows = [replace(p, value_usd=p.value_usd * unit["multiplier"] / mult) for p in rows]
    positions = [p for p, ok in zip(rows, usable) if ok]
    excluded = [p for p, ok in zip(rows, usable) if not ok]
    rows_parsed = len(rows)
    value_parsed = sum(p.value_usd for p in rows)
    entry_total, value_total, reconciled, reconcile_note = _reconcile(
        rows_parsed, value_parsed, cover, unit["cover_multiplier"], max(unit["multiplier"], unit["cover_multiplier"])
    )
    notes = []
    if reconciled is False:
        notes.append(reconcile_note)
    if excluded:
        notes.append(
            f"주식 수가 0이거나 금액이 없는 행 {len(excluded)}개(금액 합계 {_usd(sum(p.value_usd for p in excluded))})는 "
            "주가를 계산할 수 없어 분석에서 제외함"
        )
    if unit["note"]:  # 단위를 고쳐 읽었거나(applied) 확인이 필요할 때(suspect)
        notes.append(unit["note"])
    if cover is not None:
        if cover.confidential_omitted:
            notes.append(CONFIDENTIAL_NOTE)
        if cover.report_type == "13F COMBINATION REPORT":
            notes.append("보고 유형이 '13F COMBINATION REPORT': 보유 종목의 일부는 다른 운용사의 13F에 보고됨")
    return Holdings(
        filing=filing,
        positions=positions,
        source_url=source_url,
        fetched_at=fetched_at,
        notes=notes,
        cover=cover,
        rows_parsed=rows_parsed,
        table_entry_total=entry_total,
        value_parsed_usd=value_parsed,
        table_value_total_usd=value_total,
        reconciled=reconciled,
        reconcile_note=reconcile_note,
        excluded_rows=excluded,
        value_unit_check=unit,
    )


def holdings_from_xml(
    filing: Filing13F, xml_text: str | bytes, source_url: str, fetched_at: str, cover: CoverPage | None = None
) -> Holdings:
    """Information Table XML 원문 → Holdings (분석 불가 행 분리, 표지 대조, 단위 점검 포함)."""
    parsed = _parse_rows(xml_text, filing.filing_date)
    return build_holdings(
        filing, [p for p, _ in parsed], source_url, fetched_at, cover, usable=[ok for _, ok in parsed]
    )


def get_holdings(client: SecClient, filing: Filing13F) -> Holdings:
    """한 공시의 보유내역(그 공시에 적힌 그대로). 정정을 반영한 분기 보유내역은 get_quarter_holdings()."""
    url = find_info_table_url(client, filing)
    fetched = client.get(url)
    cover = get_cover_page(client, filing)
    h = holdings_from_xml(filing, fetched.text, url, fetched.fetched_at, cover)
    if cover is None:
        h.notes.append("표지(primary_doc.xml)를 읽지 못해 행 수·금액 합계를 대조하지 못함")
    return h


_COVER_TOTALS: dict[tuple[str, str], float] = {}  # (캐시 폴더, 접수번호) → 보유내역 표로 단위를 판단한 표지 총액(달러)


def cover_total_usd(client: SecClient, filing: Filing13F) -> float | None:
    """공시 표지(primary_doc.xml)의 보고 총액(달러). 합계 칸이 비었으면 None, 표지를 읽지 못하면 예외.

    보유내역 표까지 읽을 수 있으면 그 표로 판단한 금액 단위(check_value_unit)를 따르고, 읽지 못하면(오프라인 캐시에 아직
    없음 등) 제출일 규칙으로 환산한다. 표로 판단한 값은 공시마다 기억한다(같은 접수번호의 원문은 바뀌지 않는다).
    """
    key = (str(getattr(client, "cache_dir", "")), filing.accession)
    if key in _COVER_TOTALS:
        return _COVER_TOTALS[key]
    cover = parse_cover_page(client.get(_filing_base(filing) + PRIMARY_DOC).text)
    if cover.table_value_total is None:
        return None
    try:
        url = find_info_table_url(client, filing)
        h = holdings_from_xml(filing, client.get(url).text, url, "", cover)
    except (SecAccessError, etree.XMLSyntaxError, KeyError, ValueError):  # NoInfoTableError 도 ValueError
        return cover.table_value_total * value_multiplier(filing.filing_date)
    _COVER_TOTALS[key] = h.table_value_total_usd
    return h.table_value_total_usd


# ---------------------------------------------------------------- 정정 공시 반영
def _accept_key(f: Filing13F) -> tuple[str, str]:
    return (f.accepted or f.filing_date, f.accession)


def _visible(f: Filing13F, as_of: date | None) -> bool:
    return as_of is None or _to_date(f.accepted_date) <= as_of


def _looks_like_full_table(current: list[Position], amendment: list[Position]) -> bool:
    """정정 공시가 추가분만이 아니라 표 전체를 다시 낸 것인가.

    기존 표의 종목(CUSIP·옵션 구분) 절반 이상이 정정에 다시 나오고, 정정의 금액 합계도 기존 표의 절반 이상일 때만
    그렇게 본다. 기존 종목이 3개 미만이면 판단하지 않는다(표시된 유형을 따른다).
    """
    cur, new = {_key(p) for p in current}, {_key(p) for p in amendment}
    if len(cur) < FULL_TABLE_MIN_KEYS or len(cur & new) / len(cur) < FULL_TABLE_OVERLAP:
        return False
    return sum(p.value_usd for p in amendment) >= FULL_TABLE_OVERLAP * sum(p.value_usd for p in current)


def composition_label(composition: list[dict]) -> str:
    """화면용 한 줄: '원본', '원본 + 정정 1건 반영', '정정 1건 반영(원본 대체)' (+ ', 정정 1건 미반영')."""
    used = [c for c in composition if c.get("used")]
    if not used:
        return ""
    n_amend = sum(1 for c in used if c["form"].endswith("/A"))
    base = next((c for c in used if c["role"] == "base"), used[0])
    if n_amend == 0:
        text = "원본"
    elif base["form"].endswith("/A"):
        text = f"정정 {n_amend}건 반영(원본 대체)"
    else:
        text = f"원본 + 정정 {n_amend}건 반영"
    skipped = sum(1 for c in composition if c["role"] == "skipped")
    return text + (f", 정정 {skipped}건 미반영" if skipped else "")


def compose_quarter_holdings(
    quarter_info: dict,
    as_of: date | str | None,
    load_holdings: Callable[[Filing13F], Holdings],
    load_cover: Callable[[Filing13F], CoverPage | None] | None = None,
) -> Holdings:
    """한 분기의 보유내역을 as_of 시점에 공개돼 있던 공시만으로 만든다(데이터 소스와 무관한 공통 규칙).

    quarter_info: select_quarter_filings() 가 돌려준 한 분기 묶음({"original", "amendments", "notice"}).
    규칙(접수 시각 순서로 적용)
    1. as_of 당일까지 접수된 공시만 쓴다.
    2. 가장 늦게 접수된 전체 재작성(RESTATEMENT) 정정이 그 이전의 원본·정정을 모두 대체한다. 없으면 원본이 기준.
    3. 기준 공시 이후에 접수된 추가 보유(NEW HOLDINGS) 정정의 행을 더한다. positions 는 공시에 적힌 행 단위로
       이어 붙이며, 종목 단위 합산은 Holdings.aggregated() 또는 analytics.equity_book() 이 한다.
    4. '추가 보유'로 표시됐지만 기존 표의 종목 절반 이상을 다시 담고 금액도 기존 표의 절반 이상인 정정은
       전체 재작성으로 보고 대체한다(그대로 더하면 보유액이 두 배가 된다. 실제 사례: CIK 1112520, 2024-03-31 분기).
       composition 에는 표시된 유형(amendment_type)과 처리한 방식(applied_as)을 둘 다 남긴다.
    5. 표지가 없어 유형을 알 수 없는 정정은 반영하지 않고 composition 과 notes 에 남긴다.
    기준이 될 공시가 없으면 ValueError.
    """
    as_of_d = _to_date(as_of) if as_of else None
    original = quarter_info.get("original")
    if original is not None and not _visible(original, as_of_d):
        original = None
    amendments = sorted((f for f in quarter_info.get("amendments") or [] if _visible(f, as_of_d)), key=_accept_key)
    covers = {f.accession: (load_cover(f) if load_cover else None) for f in amendments}
    filed_type = {acc: (c.amendment_type if c else "") for acc, c in covers.items()}

    restatements = [f for f in amendments if filed_type[f.accession] == AMEND_RESTATEMENT]
    base = restatements[-1] if restatements else original
    if base is None:
        period = next((f.period for f in [quarter_info.get("notice"), *amendments] if f), "")
        why = "13F-NT(다른 운용사가 보고)만 있음" if quarter_info.get("notice") else "원본 13F-HR이 없음"
        raise ValueError(f"{period} 분기 보유내역을 만들 수 없음: {why}(as_of 이전 접수분 기준)")

    comp: dict[str, dict] = {}

    def record(f: Filing13F, role: str, applied_as: str | None, reason: str = "", h: Holdings | None = None):
        cover = covers.get(f.accession) or (h.cover if h else None)
        comp[f.accession] = {
            "accession": f.accession,
            "form": f.form,
            "amendment_type": filed_type.get(f.accession) or None,  # 표지에 적힌 유형(원본은 None)
            "amendment_no": cover.amendment_no if cover else None,
            "applied_as": applied_as,  # ORIGINAL / RESTATEMENT / NEW HOLDINGS / None(쓰지 않음)
            "role": role,  # base(기준) / added(더함) / replaced(대체됨) / skipped(반영 못 함)
            "used": role in ("base", "added"),
            "reason": reason,
            "accepted": f.accepted or f.filing_date,
            "accepted_date": f.accepted_date,
            "filing_date": f.filing_date,
            "rows": h.rows_parsed if h else None,
            "value_usd": h.value_parsed_usd if h else None,
            "reconciled": h.reconciled if h else None,
            "index_url": f.index_url,
        }

    notes: list[str] = []  # 정정 반영 과정에서 생긴 주의 문구
    replaced_reason = f"이후 접수된 전체 재작성 정정({base.accession})이 대체"
    if original is not None and base is not original:
        record(original, "replaced", None, replaced_reason)
    for f in amendments:
        if _accept_key(f) < _accept_key(base):
            record(f, "replaced", None, replaced_reason)

    base_h = load_holdings(base)
    parts: list[tuple[Filing13F, Holdings]] = [(base, base_h)]
    record(base, "base", "ORIGINAL" if base is original else AMEND_RESTATEMENT, h=base_h)
    if original is not None and base is not original and load_cover:
        # 전체 재작성이라고 표시하고 몇 행만 담은 정정은 그대로 쓰면 보유액이 급감한 것처럼 보인다 → 알리기만 한다.
        oc = load_cover(original)
        if oc and oc.table_entry_total and (base_h.rows_parsed or 0) < 0.5 * oc.table_entry_total:
            notes.append(
                f"전체 재작성 정정 {base.accession}의 행 수({base_h.rows_parsed}개)가 원본({oc.table_entry_total}개)의 "
                "절반에 못 미침: 일부만 담은 정정일 수 있어 확인 필요"
            )

    for f in amendments:
        if _accept_key(f) <= _accept_key(base):
            continue
        if filed_type[f.accession] != AMEND_NEW_HOLDINGS:
            record(f, "skipped", None, "정정 유형을 확인하지 못함(표지 없음 또는 유형 미기재)")
            notes.append(f"정정 공시 {f.accession}({f.accepted_date} 접수)는 유형을 확인하지 못해 반영하지 않음")
            continue
        try:
            h = load_holdings(f)
        except NoInfoTableError:
            record(f, "skipped", None, "보유내역 표가 없는 정정")
            notes.append(f"정정 공시 {f.accession}({f.accepted_date} 접수)에는 보유내역 표가 없어 반영하지 않음")
            continue
        current = [p for _, x in parts for p in x.positions]
        if _looks_like_full_table(current, h.positions):
            for pf, ph in parts:
                record(pf, "replaced", None, f"이후 접수된 정정({f.accession})이 표 전체를 다시 담아 대체", ph)
            parts = [(f, h)]
            record(f, "base", AMEND_RESTATEMENT, "'추가 보유'로 표시됐지만 표 전체를 다시 담고 있어 전체 재작성으로 처리", h)
            notes.append(
                f"정정 공시 {f.accession}({f.accepted_date} 접수)는 '추가 보유(NEW HOLDINGS)'로 표시됐지만 "
                "기존 표의 종목을 다시 담고 있어 전체 재작성으로 보고 앞선 공시를 대체함(더하면 보유액이 중복됨)"
            )
        else:
            parts.append((f, h))
            record(f, "added", AMEND_NEW_HOLDINGS, h=h)

    head_f, head = parts[0]
    composition = sorted(comp.values(), key=lambda c: (c["accepted"], c["accession"]))
    merged_notes = list(head.notes)
    if len(parts) > 1 and CONFIDENTIAL_NOTE in merged_notes:
        merged_notes[merged_notes.index(CONFIDENTIAL_NOTE)] = (
            "기준 공시 표지에 비공개 처리(confidential treatment) 표시가 있음: 이후 공개된 추가 보유 공시 "
            f"{len(parts) - 1}건을 반영했지만, 아직 공개되지 않은 종목이 남아 있을 수 있음"
        )
    for f, h in parts[1:]:
        merged_notes += [f"[{f.accession}] {n}" for n in h.notes if n != CONFIDENTIAL_NOTE]
    merged_notes += notes
    n_amend = sum(1 for c in composition if c["used"] and c["form"].endswith("/A"))
    if n_amend:
        merged_notes.append(f"이 분기 보유내역은 정정 공시를 반영함: {composition_label(composition)}")

    recs = [h.reconciled for _, h in parts]
    reconciled = False if False in recs else (None if None in recs else True)
    entry_totals = [h.table_entry_total for _, h in parts]
    value_totals = [h.table_value_total_usd for _, h in parts]
    rows_parsed = sum(h.rows_parsed or 0 for _, h in parts)
    value_parsed = sum(h.value_parsed_usd or 0.0 for _, h in parts)
    if len(parts) == 1:
        reconcile_note = head.reconcile_note
    elif reconciled is True:
        reconcile_note = f"공시 {len(parts)}건 모두 표지 합계와 일치: {rows_parsed}개 행, {_usd(value_parsed)}"
    elif reconciled is False:
        bad = [f.accession for f, h in parts if h.reconciled is False]
        reconcile_note = "표지 합계와 불일치하는 공시: " + ", ".join(bad)
    else:
        reconcile_note = "일부 공시에 표지 합계가 없어 대조하지 못함"

    return replace(
        head,
        filing=head_f,
        positions=[p for _, h in parts for p in h.positions],
        fetched_at=max(h.fetched_at for _, h in parts),
        notes=merged_notes,
        rows_parsed=rows_parsed,
        table_entry_total=None if None in entry_totals else sum(entry_totals),
        value_parsed_usd=value_parsed,
        table_value_total_usd=None if None in value_totals else sum(value_totals),
        reconciled=reconciled,
        reconcile_note=reconcile_note,
        excluded_rows=[p for _, h in parts for p in h.excluded_rows],
        composition=composition,
        as_of=str(as_of_d) if as_of_d else None,
    )


def get_quarter_holdings(client: SecClient, quarter_info: dict, as_of: date | str | None = None) -> Holdings:
    """한 분기의 보유내역을 as_of 시점 기준으로 정정 공시까지 반영해 돌려준다(규칙은 compose_quarter_holdings)."""
    return compose_quarter_holdings(
        quarter_info, as_of, lambda f: get_holdings(client, f), lambda f: get_cover_page(client, f)
    )
