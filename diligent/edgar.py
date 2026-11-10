"""EDGAR: 운용사 식별, 13F 공시 목록, 13F 보유내역(Information Table) 파싱."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from urllib.parse import quote

from lxml import etree

from .sec_client import SecClient

ENTITY_SEARCH = "https://efts.sec.gov/LATEST/search-index?keysTyped={q}"
SUBMISSIONS = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
FILING_DIR = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc_nodash}/"
FILING_INDEX_PAGE = FILING_DIR + "{acc}-index.htm"

# 2023-01-03 이후 제출분부터 13F 금액 단위가 '천 달러'에서 '달러'로 바뀌었다.
VALUE_IN_DOLLARS_SINCE = date(2023, 1, 3)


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
    filing: Filing13F
    positions: list[Position]
    source_url: str
    fetched_at: str
    notes: list[str] = field(default_factory=list)


def search_entities(client: SecClient, name: str, limit: int = 8) -> list[Entity]:
    data = client.get(ENTITY_SEARCH.format(q=quote(name))).json()
    out = []
    for hit in data.get("hits", {}).get("hits", [])[:limit]:
        out.append(Entity(cik=int(hit["_id"]), name=hit["_source"]["entity"]))
    return out


def get_submissions(client: SecClient, cik: int) -> dict:
    return client.get(SUBMISSIONS.format(cik=cik)).json()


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


def find_info_table_url(client: SecClient, filing: Filing13F) -> str:
    base = FILING_DIR.format(cik=filing.cik, acc_nodash=filing.acc_nodash)
    index = client.get(base + "index.json").json()
    names = [it["name"] for it in index["directory"]["item"]]
    xmls = [n for n in names if n.lower().endswith(".xml") and n.lower() != "primary_doc.xml"]
    if not xmls:
        raise ValueError(f"Information Table XML을 찾지 못함: {filing.index_url}")
    preferred = [n for n in xmls if "info" in n.lower() or "table" in n.lower()]
    return base + (preferred or xmls)[0]


def _local(tag) -> str:
    return etree.QName(tag).localname if isinstance(tag, str) else ""


def _child_text(el, name: str) -> str:
    for c in el.iter():
        if _local(c.tag) == name:
            return (c.text or "").strip()
    return ""


def parse_info_table(xml_text: str, filing_date: str | None = None) -> list[Position]:
    """13F Information Table XML → Position 목록. 네임스페이스 접두어 유무와 무관하게 동작."""
    root = etree.fromstring(xml_text.encode("utf-8") if isinstance(xml_text, str) else xml_text)
    multiplier = 1.0
    if filing_date and date.fromisoformat(filing_date) < VALUE_IN_DOLLARS_SINCE:
        multiplier = 1000.0
    out = []
    for el in root.iter():
        if _local(el.tag) != "infoTable":
            continue
        out.append(
            Position(
                issuer=_child_text(el, "nameOfIssuer"),
                title_class=_child_text(el, "titleOfClass"),
                cusip=_child_text(el, "cusip").upper(),
                value_usd=float(_child_text(el, "value") or 0) * multiplier,
                shares=float(_child_text(el, "sshPrnamt") or 0),
                share_type=_child_text(el, "sshPrnamtType") or "SH",
                put_call=_child_text(el, "putCall").capitalize(),
                discretion=_child_text(el, "investmentDiscretion"),
            )
        )
    return out


def get_holdings(client: SecClient, filing: Filing13F) -> Holdings:
    url = find_info_table_url(client, filing)
    fetched = client.get(url)
    positions = parse_info_table(fetched.text, filing.filing_date)
    return Holdings(filing=filing, positions=positions, source_url=url, fetched_at=fetched.fetched_at)
