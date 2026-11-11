"""등록 펀드(ETF·공모펀드) 한 개를 데이터 소스(DataSource)로: SEC Form N-PORT 공개분(NPORT-P)과 Form N-CEN.

펀드 모드(diligent/fund_review.py)의 에이전트 도구는 운용사 13F 를 읽던 방식 그대로 이 소스를 읽는다. 13F 와 다른 점은 아래와 같다.

펀드 번호(Investigation 의 cik 자리)
- 조사 도구는 대상을 정수 'cik' 로 가리킨다. 펀드 모드에서는 그 자리에 시리즈 ID 의 숫자 부분을 쓴다(S000042977 → 42977).
  등록 법인(신탁) CIK 하나에 시리즈 수십~수백 개가 있어 CIK 로는 펀드 하나를 가리킬 수 없기 때문이다. 공시 원문 주소에는
  등록 법인 CIK 를 쓴다(Filing13F.cik). 에이전트에게는 시리즈 ID 문자열만 보인다(fund_review 가 바꿔 준다).

공시 목록(list_13f_filings)
- NPORT-P·NPORT-P/A 를 Filing13F 모양으로 돌려준다. form 은 원래 서식 이름, period 는 보고 기준일(회계 분기 마지막 날, 원문의
  repPdDate), accepted 는 SEC 접수 시각이다. 보고 기준일은 공시 목록에 없어 공시마다 원문 머리 부분을 읽어 정한다(원문은 SecClient 가
  캐시한다). 공개되는 것은 회계 분기 셋째 달 보고서뿐이고 분기말 60일 안에 낸다(nport_deadline).
- as_of 가 있으면 그날까지 접수된 공시만 쓰고, 그 가운데 최근 MAX_FILINGS 건까지만 읽는다(16개 분기 추이와 3년 보유 기간에 충분).
- 정정(NPORT-P/A)은 보고서 전체를 다시 낸다. 그래서 한 보고 기준일의 보유내역은 as_of 까지 접수된 가장 늦은 공시 하나로 만들고,
  앞선 공시는 '대체됨'으로 composition 에 남긴다(get_quarter_holdings). 13F 의 '추가 보유' 정정 같은 것은 없다.

보유 종목과 주식이 아닌 자산
- 보유내역은 nport.holdings_from_report 의 FundPosition 이다. 주식 수 단위의 보통주·우선주·등록 펀드만 share_type 'SH' 라서
  analytics.compare 의 주식 집계(equity_book)에는 그것만 들어가고, 채권·현금성·파생상품·구조화 채권은 빠진다. 평가액이 음수인 행
  (매도 옵션, 평가손 파생상품, 공매도)은 holdings_from_report 가 excluded_rows 로 뺀다. 그래서 analytics.compare 는 깨지지 않는다.
- 빠진 자산은 asset_mix() 로 따로 센다: 자산 분류(assetCat)별 순자산 대비 비중, 파생상품 포지션 수(매도 포지션 포함), 공정가치
  3단계(관찰할 수 없는 입력으로 평가) 자산과 처분 제한 증권의 비중. 펀드 모드의 지표·신호가 이 값을 쓴다. 주식 지표(보유 종목 수,
  상위 10종목 비중, 회전율)의 분모는 주식 보유액이고 순자산이 아니다.

운용사(투자자문사)
- N-CEN(연차 보고)의 시리즈별 투자자문사 항목(이름, SEC 등록 번호 801-, CRD, LEI)으로 찾는다. as_of 까지 접수된 가장 최근 N-CEN 을
  쓴다. CRD 가 적힌 투자자문사가 없으면 '찾지 못함'으로 두고 이름으로 IAPD 를 검색해 짝짓지 않는다(이름이 비슷한 남의 회사를 피한다).
  찾으면 IAPD·Form ADV 메서드가 그 투자자문사의 자료를 돌려주고, 못 찾으면 None / 빈 목록이다.

펀드의 약속(투자목적·주요 투자전략)
- strategy() 가 nport.fund_strategy_text 가 있으면 그것으로 요약 투자설명서의 문구와 출처(주소·제출일)를 돌려준다(없으면 None).
"""

from __future__ import annotations

import inspect
import io
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from lxml import etree

from . import adv, brochure, edgar, iapd, nport, sectors
from .edgar import Entity, Filing13F
from .iapd import FirmHit
from .sec_client import SecAccessError, SecClient
from .sources import DataSource, FixtureSource

NPORT_DEADLINE_DAYS = 60  # 회계 분기 마지막 날 + 60일(Form N-PORT 의 현재 공개분 제출 기한)
MAX_FILINGS = 24  # 공시 목록에서 원문을 읽을 최근 공시 수(정정 포함)
NCEN_FEED = ("https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik:010d}&type=N-CEN&dateb=&owner=include"
             "&start=0&count=40&output=atom")
NCEN_DOC = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/primary_doc.xml"
LIST_MAX_AGE = timedelta(days=1)
ETF_TYPE = "Exchange-Traded Fund"
_ATOM = "{http://www.w3.org/2005/Atom}"
_SERIES_ID = re.compile(r"S\d{9}")

# N-PORT 자산 분류(assetCat) → 펀드 모드의 넓은 자산 구분
ASSET_CLASS = {
    "EC": "equity", "EP": "equity", "RF": "registered_fund", "STIV": "cash_like", "RA": "cash_like",
    "DBT": "debt", "ABS-MBS": "debt", "ABS-ASBS": "debt", "ABS-CBDO": "debt", "ABS-O": "debt", "LON": "debt",
    "SN": "structured_note",
    "DCO": "derivative", "DCR": "derivative", "DE": "derivative", "DFE": "derivative", "DIR": "derivative", "DO": "derivative",
}
ASSET_CLASS_LABELS = {
    "equity": "주식(보통주·우선주)", "registered_fund": "등록 펀드(다른 ETF·펀드)", "cash_like": "현금성(단기 운용 수단·환매조건부채권)",
    "debt": "채권·대출", "structured_note": "구조화 채권(주가연계채권 등)", "derivative": "파생상품(평가액 기준)", "other": "기타",
}


# ---------------------------------------------------------------------------
# 펀드 번호, 제출 기한
# ---------------------------------------------------------------------------
def series_key(series_id: str) -> int:
    """시리즈 ID → 조사 도구가 쓰는 정수 번호(S000042977 → 42977)."""
    sid = str(series_id).strip().upper()
    if not _SERIES_ID.fullmatch(sid):
        raise nport.NportInputError(f"시리즈 ID 형식이 아닙니다: {series_id}")
    return int(sid[1:])


def series_id_of(key: int | str) -> str:
    """정수 번호 → 시리즈 ID(42977 → S000042977)."""
    return f"S{int(key):09d}"


def nport_deadline(period: str | date) -> date:
    """NPORT-P 제출 기한: 보고 기준일(회계 분기 마지막 날) + 60일, 그날이 주말·미국 연방 공휴일이면 다음 영업일.

    Form N-PORT 의 현재 규칙(분기마다 세 달치를 60일 안에 제출, 셋째 달 보고서만 공개)에 따른 값이다. 다음 영업일로 미루는 것은
    13F 와 같은 방식으로 맞춘 근사다.
    """
    d = edgar._to_date(period) + timedelta(days=NPORT_DEADLINE_DAYS)
    while not edgar.is_business_day(d):
        d += timedelta(days=1)
    return d


def nport_days_late(period: str | date, filing_date: str | date) -> int:
    """제출일 − N-PORT 제출 기한(일). 0 이하이면 기한 안에 냈다."""
    return (edgar._to_date(filing_date) - nport_deadline(period)).days


FILING_INDEX = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc_nodash}/{acc}-index.htm"
_PERIOD_OF_REPORT = re.compile(r"Period of Report</div>\s*<div class=\"info\">\s*(\d{4}-\d{2}-\d{2})\s*</div>")


def filing_period(client, filing) -> str | None:
    """공시의 보고 기준일: EDGAR 공시 색인 쪽(…-index.htm, 10KB 안팎)의 'Period of Report'. 보유 종목 원문을 받지 않고 기준일만
    알아낼 때 쓴다(운용사 현황의 N-PORT 신선도). 색인 쪽은 바뀌지 않아 SecClient 캐시를 그대로 쓴다. 찾지 못하면 None."""
    url = FILING_INDEX.format(cik=filing.cik, acc_nodash=filing.accession.replace("-", ""), acc=filing.accession)
    m = _PERIOD_OF_REPORT.search(client.get(url).text)
    return m.group(1) if m else None


def _accept_key(f) -> tuple[str, str]:
    return (f.accepted or f.filing_date, f.accession)


def _iso(d) -> str | None:
    if d is None or d == "":
        return None
    if isinstance(d, datetime):
        return d.date().isoformat()
    if isinstance(d, date):
        return d.isoformat()
    return str(d)[:10]


# ---------------------------------------------------------------------------
# 자료 모양
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class FundEntity(Entity):
    """펀드 후보(search_entities). cik 는 시리즈 번호(series_key)이고 등록 법인 CIK 는 registrant_cik 에 있다."""

    series_id: str = ""
    tickers: tuple[str, ...] = ()
    registrant_name: str = ""
    registrant_cik: int = 0


@dataclass(frozen=True)
class FundAdviser:
    name: str
    crd: int | None
    sec_file_no: str = ""  # 801- 투자자문사 등록 번호
    lei: str = ""
    role: str = "adviser"  # adviser(투자자문사) / sub_adviser(위탁 투자자문사)
    affiliated: bool | None = None


@dataclass
class AdviserLookup:
    """N-CEN 으로 찾은 펀드의 투자자문사. 찾지 못했으면 advisers 가 비어 있거나 CRD 가 없고 notes 에 이유가 있다."""

    series_id: str
    advisers: list[FundAdviser] = field(default_factory=list)
    fund_types: list[str] = field(default_factory=list)  # N-CEN 의 펀드 유형(예: Exchange-Traded Fund, Index Fund)
    form: str = "N-CEN"
    accession: str | None = None
    filing_date: str | None = None
    accepted: str | None = None
    source_url: str | None = None
    fetched_at: str | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def identified(self) -> bool:
        """CRD 가 적힌 투자자문사(위탁 투자자문사 제외)가 하나 이상 있다."""
        return any(a.crd for a in self.advisers if a.role == "adviser")

    @property
    def primary(self) -> FundAdviser | None:
        """CRD 가 적힌 투자자문사가 하나뿐이면 그 회사."""
        main = [a for a in self.advisers if a.role == "adviser" and a.crd]
        return main[0] if len(main) == 1 else None


# ---------------------------------------------------------------------------
# N-CEN: 시리즈별 투자자문사와 펀드 유형
# ---------------------------------------------------------------------------
def _local(tag) -> str:
    return etree.QName(tag).localname if isinstance(tag, str) else ""


def _xml_root(text: str | bytes):
    data = text.encode("utf-8") if isinstance(text, str) else text
    return etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True, recover=True))


def _child_value(el, suffix: str) -> str:
    for c in el:
        if _local(c.tag).endswith(suffix):
            return (c.text or "").strip()
    return ""


def _crd(text: str) -> int | None:
    t = (text or "").strip()
    return int(t) if t.isdigit() and int(t) > 0 else None


def parse_ncen(xml_text: str | bytes, series_id: str) -> tuple[list[FundAdviser], list[str], bool]:
    """N-CEN 원문 → (그 시리즈의 투자자문사·위탁 투자자문사, 펀드 유형, 시리즈를 찾았는지)."""
    root = _xml_root(xml_text)
    for q in root.iter():
        if _local(q.tag) != "managementInvestmentQuestion":
            continue
        if _child_value(q, "mgmtInvSeriesId").upper() != series_id.upper():
            continue
        types = [(t.text or "").strip() for t in q.iter() if _local(t.tag) == "fundType" and (t.text or "").strip()]
        out: list[FundAdviser] = []
        for el in q.iter():
            name = _local(el.tag)
            if name not in ("investmentAdviser", "subAdviser"):
                continue
            prefix = name
            affiliated = _child_value(el, "Affiliated").upper()
            out.append(FundAdviser(
                name=_child_value(el, f"{prefix}Name") or _child_value(el, "Name"),
                crd=_crd(_child_value(el, f"{prefix}CrdNo") or _child_value(el, "CrdNo")),
                sec_file_no=_child_value(el, f"{prefix}FileNo") or _child_value(el, "FileNo"),
                lei=_child_value(el, f"{prefix}Lei") or _child_value(el, "Lei"),
                role="adviser" if name == "investmentAdviser" else "sub_adviser",
                affiliated={"Y": True, "N": False}.get(affiliated)))
        return out, types, True
    return [], [], False


def parse_ncen_feed(xml_text: str | bytes) -> list[dict]:
    """browse-edgar atom 목록 → N-CEN·N-CEN/A 공시(접수 시각 최신순)."""
    data = xml_text.encode("latin-1", "replace") if isinstance(xml_text, str) else xml_text
    root = etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True, recover=True))
    out = []
    for e in root.iter(_ATOM + "entry"):
        ct = e.find(_ATOM + "content")
        if ct is None:
            continue
        form = (ct.findtext(_ATOM + "filing-type") or "").strip()
        if form not in ("N-CEN", "N-CEN/A"):
            continue
        m = re.search(r"/Archives/edgar/data/(\d+)/(\d+)/", ct.findtext(_ATOM + "filing-href") or "")
        if not m:
            continue
        out.append({"form": form, "accession": (ct.findtext(_ATOM + "accession-number") or "").strip(),
                    "filing_date": (ct.findtext(_ATOM + "filing-date") or "").strip(),
                    "accepted": (e.findtext(_ATOM + "updated") or "").strip(),
                    "doc_url": NCEN_DOC.format(cik=int(m.group(1)), acc=m.group(2))})
    out.sort(key=lambda f: (f["accepted"] or f["filing_date"], f["accession"]), reverse=True)
    return out


# ---------------------------------------------------------------------------
# 보유 종목: 공정가치 단계·처분 제한(nport.parse_holdings 가 읽지 않는 항목), 자산 구성
# ---------------------------------------------------------------------------
def parse_security_flags(xml_text: str | bytes) -> list[dict]:
    """NPORT-P Part C 의 행마다 {"fair_value_level", "restricted", "on_loan"}(원문 순서, nport.parse_holdings 와 같은 순서)."""
    out: list[dict] = []
    rec: dict | None = None
    depth = 0
    data = xml_text.encode("utf-8") if isinstance(xml_text, str) else xml_text
    for event, el in etree.iterparse(io.BytesIO(data), events=("start", "end"), resolve_entities=False, no_network=True,
                                     huge_tree=True, remove_comments=True):
        name = _local(el.tag)
        if event == "start":
            if name == "invstOrSec":
                rec, depth = {"fair_value_level": "", "restricted": None, "on_loan": None}, 0
            elif rec is not None:
                depth += 1
            continue
        if rec is None:
            continue
        if name == "invstOrSec":
            out.append(rec)
            rec = None
            el.clear()
            continue
        depth -= 1
        text = (el.text or "").strip()
        if depth == 0 and name == "fairValLevel":
            rec["fair_value_level"] = text
        elif depth == 0 and name == "isRestrictedSec":
            rec["restricted"] = {"Y": True, "N": False}.get(text.upper())
        elif name == "isLoanByFund":
            rec["on_loan"] = {"Y": True, "N": False}.get(text.upper())
    return out


def asset_class(p) -> str:
    """보유 종목 한 줄의 넓은 자산 구분. 옵션 표시가 있으면 파생상품."""
    if getattr(p, "put_call", ""):
        return "derivative"
    cat = (getattr(p, "asset_category", "") or "").upper()
    if cat in ASSET_CLASS:
        return ASSET_CLASS[cat]
    if cat.startswith("D") and cat != "DBT":
        return "derivative"
    return "other"


def _r4(x):
    return None if x is None else round(float(x), 4)


def asset_mix(rows: list[tuple], net_assets: float | None) -> dict:
    """[(FundPosition, flags)] → 순자산 대비 자산 구성. 평가액이 음수인 행(매도 옵션 등)도 넣는다(파생상품은 순평가액)."""
    value = {k: 0.0 for k in ASSET_CLASS_LABELS}
    count = {k: 0 for k in ASSET_CLASS_LABELS}
    level3 = restricted = 0.0
    negative = on_loan = 0
    flags_known = False
    for p, fl in rows:
        k = asset_class(p)
        value[k] += p.value_usd
        count[k] += 1
        if p.value_usd < 0 or p.shares < 0:
            negative += 1
        fl = fl or {}
        if fl.get("fair_value_level") or fl.get("restricted") is not None:
            flags_known = True
        if str(fl.get("fair_value_level") or "") == "3":
            level3 += p.value_usd
        if fl.get("restricted"):
            restricted += p.value_usd
        if fl.get("on_loan"):
            on_loan += 1

    def share(v):
        return _r4(v / net_assets) if net_assets else None

    return {
        "net_assets_usd": round(net_assets) if net_assets else None,
        "basis": "보유 종목 평가액 ÷ 순자산(N-PORT 보고 기준일)",
        "equity_share": share(value["equity"]),
        "registered_fund_share": share(value["registered_fund"]),
        "cash_like_share": share(value["cash_like"]),
        "debt_share": share(value["debt"]),
        "structured_note_share": share(value["structured_note"]),
        "derivative_net_share": share(value["derivative"]),
        "other_share": share(value["other"]),
        "derivative_positions": count["derivative"],
        "negative_value_rows": negative,
        "level3_share": share(level3) if flags_known else None,
        "restricted_share": share(restricted) if flags_known else None,
        "securities_on_loan_rows": on_loan if flags_known else None,
        "rows": sum(count.values()),
        "rows_by_class": {k: v for k, v in count.items() if v},
    }


# ---------------------------------------------------------------------------
# 펀드의 약속(투자목적·주요 투자전략) 문구: nport.fund_strategy_text 가 있으면 쓴다
# ---------------------------------------------------------------------------
def _get(raw, key, default=None):
    if isinstance(raw, Mapping):
        return raw.get(key, default)
    return getattr(raw, key, default)


def normalize_strategy(raw) -> dict | None:
    """투자목적·전략 문구(문자열, dict, 객체 어느 모양이든) → {"text", "source_url", "filing_date", "form", "accession", ...}."""
    if raw is None:
        return None
    if isinstance(raw, str):
        return {"kind": "prospectus", "text": raw.strip()} if raw.strip() else None
    text = str(_get(raw, "text") or _get(raw, "thesis") or "").strip()
    objective = str(_get(raw, "objective") or _get(raw, "investment_objective") or "").strip()
    strategies = _get(raw, "strategies") or _get(raw, "principal_strategies") or _get(raw, "strategy") or ""
    if isinstance(strategies, (list, tuple)):
        strategies = "\n".join(str(s).strip() for s in strategies if str(s).strip())
    strategies = str(strategies or "").strip()
    if not text:
        parts = []
        if objective:
            parts.append(f"Investment Objective: {objective}")
        if strategies:
            parts.append(f"Principal Investment Strategies: {strategies}")
        text = "\n\n".join(parts)
    if not text:
        return None
    out = {"kind": "prospectus", "text": text,
           "source_url": _get(raw, "source_url") or _get(raw, "url"),
           "filing_date": _iso(_get(raw, "filing_date") or _get(raw, "filed") or _get(raw, "date")),
           "accepted_date": _iso(_get(raw, "accepted_date")),
           "form": _get(raw, "form"), "accession": _get(raw, "accession"),
           "fetched_at": _get(raw, "fetched_at")}
    return {k: v for k, v in out.items() if v not in (None, "")}


def _call_strategy(fn, key: str, as_of, client):
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        params = {}
    kw = {}
    if "as_of" in params:
        kw["as_of"] = as_of
    if "client" in params and client is not None:
        kw["client"] = client
    return fn(key, **kw)


# ---------------------------------------------------------------------------
# 데이터 소스
# ---------------------------------------------------------------------------
class FundSource(DataSource):
    """등록 펀드 시리즈 하나(fund)를 위한 데이터 소스. 다른 시리즈도 번호로 읽을 수 있지만 운용사·약속 문구는 대상 펀드의 것이다.

    api: nport.SecNport 와 같은 메서드(search, resolve, filings, report, holdings)를 가진 객체. 없으면 SecNport(client).
    fixture: 가상 데이터일 때 IAPD·Form ADV·업종·벤치마크를 읽는 FixtureSource. records: 가상 데이터의 N-PORT 기록(N-CEN·약속 문구 포함).
    """

    mode = "fund"

    def __init__(self, fund: str | None = None, client: SecClient | None = None, *, api=None, as_of: date | str | None = None,
                 synthetic: bool = False, name: str | None = None, fixture: FixtureSource | None = None,
                 records: dict | None = None):
        self.client = client if client is not None else (None if api is not None else SecClient())
        self.api = api if api is not None else nport.SecNport(self.client)
        self.fund_query = (fund or "").strip() or None
        self.as_of = _iso(as_of)
        self.synthetic = synthetic
        self.name = name or ("가상 펀드 데이터(개발용)" if synthetic else "SEC EDGAR N-PORT·N-CEN / IAPD")
        self._fixture = fixture
        self._records = records or {}
        self.notes: list[str] = []  # 공시를 읽지 못해 뺀 것 등(조사 도구가 근거 notes 에 싣는다)
        self._resolved: tuple | None = None
        self._filings: dict[tuple, list] = {}
        self._by_acc: dict[str, nport.NportFiling] = {}
        self._reports: dict[str, nport.NportReport] = {}
        self._positions: dict[str, list] = {}
        self._mix: dict[str, dict] = {}
        self._advisers: dict[str, AdviserLookup] = {}
        self._strategy: dict | None = None
        self._strategy_done = False
        self._mapper = None

    @classmethod
    def fixture(cls, root: str | Path, fund: str | None = None, as_of: date | str | None = None) -> FundSource:
        """가상 펀드 데이터: <root>/nport.json(nport.RecordsNport 형식 + "ncen", "strategy")과 FixtureSource 형식의 manifest.json
        (투자자문사 IAPD 기록), adv.json, benchmark.json, sectors.json."""
        root = Path(root)
        records = json.loads((root / "nport.json").read_text(encoding="utf-8"))
        fx = FixtureSource(root)
        api = nport.RecordsNport(records, base_url=f"fixture://{root.name}/nport", fetched_at=fx.m.get("generated_at", ""))
        return cls(fund, api=api, as_of=as_of, synthetic=True, fixture=fx, records=records)

    # ------------------------------------------------------------------ 대상 펀드
    def resolve(self) -> tuple[nport.FundSeries, nport.FundClass | None]:
        """대상 펀드(시리즈 ID·클래스 ID·티커·시리즈가 하나인 등록 법인 CIK) → (시리즈, 클래스). 이름이면 NportInputError."""
        if self._resolved is None:
            if not self.fund_query:
                raise nport.NportInputError("대상 펀드(티커 또는 시리즈 ID)가 없습니다.")
            self._resolved = self.api.resolve(self.fund_query)
        return self._resolved

    @property
    def fund(self) -> nport.FundSeries | None:
        try:
            return self.resolve()[0]
        except (nport.NportInputError, SecAccessError):
            return None

    @property
    def fund_class(self) -> nport.FundClass | None:
        try:
            return self.resolve()[1]
        except (nport.NportInputError, SecAccessError):
            return None

    def fund_label(self) -> str:
        """화면·프롬프트용 이름: 'ARK Innovation ETF(ARKK)'."""
        s, c = self.fund, self.fund_class
        if s is None:
            return self.fund_query or ""
        ticker = (c.ticker if c else "") or next((x.ticker for x in s.classes if x.ticker), "")
        return f"{s.name}({ticker})" if ticker else s.name

    def series(self, series_id: str) -> nport.FundSeries | None:
        getter = getattr(self.api, "series", None)
        if callable(getter):
            return getter(series_id)
        try:
            return self.api.resolve(series_id)[0]
        except nport.NportInputError:
            return None

    # ------------------------------------------------------------------ DataSource: 법인(펀드) 검색, 공시 목록, 보유내역
    def search_entities(self, name):
        hits = self.api.search(name, 8)
        return [FundEntity(cik=series_key(s.series_id), name=s.name, series_id=s.series_id,
                           tickers=tuple(c.ticker for c in s.classes if c.ticker), registrant_name=s.registrant_name,
                           registrant_cik=s.registrant_cik) for s in hits]

    def nport_filings(self, series_id: str, as_of=None) -> list[nport.NportFiling]:
        """시리즈의 NPORT-P·NPORT-P/A(접수 시각 최신순). 소스의 as_of 와 주어진 as_of 가운데 이른 날까지 접수분."""
        limit = min(x for x in (self.as_of, _iso(as_of), "9999-12-31") if x)
        limit = None if limit == "9999-12-31" else limit
        k = (series_id, limit)
        if k not in self._filings:
            fs = self.api.filings(series_id, limit)
            self._filings[k] = sorted((f for f in fs if limit is None or f.accepted_date <= limit), key=_accept_key, reverse=True)
            for f in self._filings[k]:
                self._by_acc.setdefault(f.accession, f)
        return self._filings[k]

    def report(self, filing: nport.NportFiling) -> nport.NportReport:
        if filing.accession not in self._reports:
            self._reports[filing.accession] = self.api.report(filing)
        return self._reports[filing.accession]

    def _nport_filing(self, filing) -> nport.NportFiling:
        nf = self._by_acc.get(filing.accession)
        if nf is None:  # 목록을 거치지 않고 받은 공시: 원문 주소만 맞으면 된다
            nf = nport.NportFiling(series_id="", cik=filing.cik, form=filing.form, accession=filing.accession,
                                   filing_date=filing.filing_date, accepted=filing.accepted)
            self._by_acc[filing.accession] = nf
        return nf

    def report_for(self, accession: str) -> nport.NportReport | None:
        nf = self._by_acc.get(accession)
        return self.report(nf) if nf is not None else None

    def list_13f_filings(self, cik):
        """시리즈 번호(series_key)의 N-PORT 공개 공시를 Filing13F 모양으로(접수 시각 최신순, as_of 까지, 최근 MAX_FILINGS 건)."""
        sid = series_id_of(cik)
        out = []
        for nf in self.nport_filings(sid)[:MAX_FILINGS]:
            try:
                rep = self.report(nf)
            except (SecAccessError, nport.NportInputError, etree.XMLSyntaxError, ValueError, OSError) as e:
                self._note(f"N-PORT 공시 {nf.accession}({nf.filing_date} 제출)를 읽지 못해 목록에서 뺐다: {e}")
                continue
            if not rep.period_end:
                self._note(f"N-PORT 공시 {nf.accession}의 보고 기준일을 읽지 못해 목록에서 뺐다")
                continue
            out.append(Filing13F(cik=nf.cik, form=nf.form, accession=nf.accession, filing_date=nf.filing_date,
                                 period=rep.period_end, accepted=nf.accepted))
        return out

    def _note(self, text: str) -> None:
        if text not in self.notes:
            self.notes.append(text)

    def positions(self, filing) -> list:
        nf = self._nport_filing(filing)
        if nf.accession not in self._positions:
            self._positions[nf.accession] = list(self.api.holdings(nf))
        return self._positions[nf.accession]

    def get_holdings(self, filing):
        nf = self._nport_filing(filing)
        rep = self.report(nf)
        return nport.holdings_from_report(rep, self.positions(nf))

    def get_cover_page(self, filing):
        return None  # N-PORT 에는 13F 같은 표지(합계)가 없다. 합계 대조는 보유 종목 합계 ÷ 순자산으로 한다(holdings_from_report)

    def get_quarter_holdings(self, quarter_info, as_of=None):
        """한 보고 기준일의 보유내역: as_of 까지 접수된 원본·정정 가운데 가장 늦게 접수된 공시 하나(정정은 보고서 전체를 다시 낸다)."""
        limit = _iso(as_of)
        cands = [f for f in [quarter_info.get("original"), *(quarter_info.get("amendments") or [])] if f is not None]
        visible = sorted((f for f in cands if limit is None or f.accepted_date <= limit), key=_accept_key)
        if not visible:
            period = next((f.period for f in cands), "")
            raise ValueError(f"{period} 기준 N-PORT 공시가 없음(as_of 이전 접수분 기준)")
        base = visible[-1]
        h = self.get_holdings(base)
        comp = []
        for f in visible:
            used = f is base
            comp.append({
                "accession": f.accession, "form": f.form,
                "amendment_type": "RESTATEMENT" if f.is_amendment else None,  # N-PORT 정정은 늘 보고서 전체
                "amendment_no": None,
                "applied_as": ("RESTATEMENT" if f.is_amendment else "ORIGINAL") if used else None,
                "role": "base" if used else "replaced", "used": used,
                "reason": "" if used else f"이후 접수된 공시({base.accession})가 보고서 전체를 다시 내 대체",
                "accepted": f.accepted or f.filing_date, "accepted_date": f.accepted_date, "filing_date": f.filing_date,
                "rows": h.rows_parsed if used else None, "value_usd": h.value_parsed_usd if used else None,
                "reconciled": None, "index_url": f.index_url,
            })
        notes = list(h.notes)
        if base.is_amendment:
            notes.append(f"이 기준일 보유내역은 정정 공시 {base.accession}({base.accepted_date} 접수)의 값이다. N-PORT 정정은 보고서 "
                         "전체를 다시 내므로 앞선 공시를 대체했다")
        return replace(h, composition=comp, notes=notes, as_of=limit)

    def asset_mix_for(self, filing) -> dict:
        """그 공시의 자산 구성(asset_mix). 공정가치 단계·처분 제한은 원문(또는 가상 기록)에서 읽는다."""
        nf = self._nport_filing(filing)
        if nf.accession not in self._mix:
            rep = self.report(nf)
            pos = self.positions(nf)
            flags = self._security_flags(nf)
            if len(flags) != len(pos):
                flags = [{} for _ in pos]
            self._mix[nf.accession] = asset_mix(list(zip(pos, flags)), rep.net_assets_usd)
        return self._mix[nf.accession]

    def _security_flags(self, nf) -> list[dict]:
        rec = (self._records.get("reports") or {}).get(nf.accession)
        if rec is not None:  # 가상 기록: 보유 종목 줄의 fair_value_level·restricted
            return [{"fair_value_level": str(h.get("fair_value_level") or ""), "restricted": h.get("restricted"),
                     "on_loan": h.get("on_loan")} for h in rec.get("holdings") or []]
        if self.client is None:
            return []
        try:
            return parse_security_flags(self.client.get(nf.url).text)
        except (SecAccessError, etree.XMLSyntaxError, ValueError, OSError):
            return []

    # ------------------------------------------------------------------ DataSource: 등록 펀드(N-PORT) 메서드
    def search_fund_series(self, query):
        return self.api.search(query, 15)

    def resolve_fund_series(self, key):
        return self.api.resolve(key)

    def list_nport_filings(self, series_id, as_of=None):
        return self.nport_filings(series_id, as_of)

    def get_nport_report(self, filing):
        return self.report(filing)

    def get_nport_positions(self, filing):
        return self.positions(filing)

    def flows(self, series_id: str, quarters: int = 4) -> nport.FundFlows:
        s = self.series(series_id)
        if s is None:
            raise nport.NportInputError(f"{series_id} 시리즈를 찾지 못했습니다.")
        return nport.compose_flows(s, self.nport_filings(series_id), self.report, as_of=self.as_of, quarters=quarters)

    def returns(self, series_id: str, quarters: int = 8) -> nport.FundReturns:
        s = self.series(series_id)
        if s is None:
            raise nport.NportInputError(f"{series_id} 시리즈를 찾지 못했습니다.")
        return nport.compose_returns(s, self.nport_filings(series_id), self.report, as_of=self.as_of, quarters=quarters)

    # ------------------------------------------------------------------ 운용사(투자자문사): N-CEN
    def adviser_lookup(self, series_id: str | None = None) -> AdviserLookup:
        sid = series_id or (self.fund.series_id if self.fund else "")
        if sid not in self._advisers:
            self._advisers[sid] = self._lookup(sid) if sid else AdviserLookup(series_id="", notes=["대상 펀드가 정해지지 않음"])
        return self._advisers[sid]

    def _lookup(self, sid: str) -> AdviserLookup:
        if self.synthetic or "ncen" in self._records:
            return self._lookup_records(sid)
        series = self.series(sid)
        if series is None:
            return AdviserLookup(series_id=sid, notes=["시리즈를 SEC 목록에서 찾지 못해 N-CEN 을 볼 수 없음"])
        try:
            feed = self._fresh(NCEN_FEED.format(cik=series.registrant_cik))
            filings = parse_ncen_feed(feed.text)
        except (SecAccessError, etree.XMLSyntaxError, ValueError, OSError) as e:
            return AdviserLookup(series_id=sid, notes=[f"N-CEN 공시 목록을 받지 못함: {e}"])
        visible = [f for f in filings if self.as_of is None or (f["accepted"] or f["filing_date"])[:10] <= self.as_of]
        if not visible:
            return AdviserLookup(series_id=sid, notes=["기준 시점까지 접수된 N-CEN 이 없음" if self.as_of else "N-CEN 공시가 없음"])
        for f in visible[:2]:  # 가장 최근 N-CEN 에 이 시리즈가 없으면(새 펀드 등) 그 앞의 것까지 본다
            try:
                doc = self.client.get(f["doc_url"])
                advisers, types, found = parse_ncen(doc.text, sid)
            except (SecAccessError, etree.XMLSyntaxError, ValueError, OSError) as e:
                return AdviserLookup(series_id=sid, notes=[f"N-CEN 원문({f['accession']})을 읽지 못함: {e}"])
            if not found:
                continue
            look = AdviserLookup(series_id=sid, advisers=advisers, fund_types=types, form=f["form"], accession=f["accession"],
                                 filing_date=f["filing_date"], accepted=f["accepted"], source_url=f["doc_url"],
                                 fetched_at=doc.fetched_at)
            if not look.identified:
                look.notes.append("N-CEN 에 CRD 가 적힌 투자자문사가 없어 운용사를 특정하지 않음(이름으로 짝짓지 않는다)")
            return look
        return AdviserLookup(series_id=sid, notes=["최근 N-CEN 에 이 시리즈 항목이 없음"])

    def _lookup_records(self, sid: str) -> AdviserLookup:
        rows = [r for r in (self._records.get("ncen") or {}).get(sid) or []
                if self.as_of is None or (r.get("accepted") or r.get("filing_date") or "")[:10] <= self.as_of]
        if not rows:
            return AdviserLookup(series_id=sid, notes=["기준 시점까지 접수된 N-CEN 이 없음(가상 데이터)"])
        r = max(rows, key=lambda x: (x.get("accepted") or x.get("filing_date") or "", x.get("accession") or ""))
        look = AdviserLookup(series_id=sid, fund_types=list(r.get("fund_types") or []), accession=r.get("accession"),
                             filing_date=r.get("filing_date"), accepted=r.get("accepted"),
                             source_url=r.get("source_url") or f"fixture://ncen/{r.get('accession')}",
                             fetched_at=(self._fixture.m.get("generated_at") if self._fixture else None),
                             advisers=[FundAdviser(name=a["name"], crd=_crd(str(a.get("crd") or "")), sec_file_no=a.get("sec_file_no", ""),
                                                   lei=a.get("lei", ""), role=a.get("role", "adviser"), affiliated=a.get("affiliated"))
                                       for a in r.get("advisers") or []])
        if not look.identified:
            look.notes.append("N-CEN 에 CRD 가 적힌 투자자문사가 없어 운용사를 특정하지 않음(이름으로 짝짓지 않는다)")
        return look

    def _fresh(self, url: str):
        """목록은 하루가 지났으면 다시 받는다(as_of 다음 날 이후에 받은 목록이면 그대로 쓴다). 받지 못하면 캐시."""
        cached = self.client.get(url)
        if self.client.offline or not cached.from_cache:
            return cached
        if self.as_of and cached.fetched_at[:10] > self.as_of:
            return cached
        try:
            when = datetime.fromisoformat(cached.fetched_at.replace("Z", "+00:00"))
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            if datetime.now(timezone.utc) - when <= LIST_MAX_AGE:
                return cached
            return self.client.get(url, refresh=True)
        except Exception:  # noqa: BLE001 - 네트워크 실패면 가진 목록으로 진행
            return cached

    def fund_type(self, series_id: str | None = None) -> tuple[str | None, str]:
        """('ETF' | 'open_end' | None, 근거). N-CEN 펀드 유형이 우선이고, 없으면 이름에 'ETF'가 있는지 본다."""
        look = self.adviser_lookup(series_id)
        s = self.series(look.series_id) if look.series_id else None
        if look.accession:
            kind = "ETF" if ETF_TYPE in look.fund_types else "open_end"
            return kind, f"{look.form} {look.filing_date} 제출분의 펀드 유형"
        if s is not None and re.search(r"\bETF\b", s.name, re.I):
            return "ETF", "펀드 이름(N-CEN 없음)"
        return None, "N-CEN 이 없어 판단하지 않음"

    def is_etf(self, series_id: str | None = None) -> bool:
        return self.fund_type(series_id)[0] == "ETF"

    def _adviser_crds(self) -> set[int]:
        look = self.adviser_lookup()
        return {a.crd for a in look.advisers if a.crd}

    # ------------------------------------------------------------------ DataSource: IAPD·Form ADV(대상 펀드의 투자자문사)
    def search_firms(self, name):
        """대상 펀드의 N-CEN 에 적힌 투자자문사(CRD 가 있는 것). 이름(name)으로 IAPD 를 검색해 짝짓지 않는다."""
        look = self.adviser_lookup()
        out = []
        for a in look.advisers:
            if not a.crd:
                continue
            hit = None
            if self._fixture is not None:
                hit = next((FirmHit(**f) for f in self._fixture.m.get("firms") or [] if f["crd"] == a.crd), None)
            elif self.client is not None:
                try:
                    hit = next((h for h in iapd.search_firms(self.client, a.name, n=10) if h.crd == a.crd), None)
                except (SecAccessError, ValueError, KeyError, OSError):
                    hit = None
            out.append(hit or FirmHit(crd=a.crd, name=a.name, sec_number=a.sec_file_no, scope="", has_disclosures=False))
        return out

    def get_firm_profile(self, crd, has_disclosures=None):
        if self._fixture is not None:
            return self._fixture.get_firm_profile(crd, has_disclosures)
        return iapd.get_firm_profile(self.client, crd, has_disclosures)

    def get_adv_part1(self, crd, as_of=None):
        if int(crd) not in self._adviser_crds():
            return None
        if self._fixture is not None:
            return self._fixture.get_adv_part1(crd, as_of)
        return adv.get_adv_part1(self.client, crd, as_of)

    def adv_history(self, crd, dates=None, as_of=None):
        if int(crd) not in self._adviser_crds():
            return []
        if self._fixture is not None:
            return self._fixture.adv_history(crd, dates, as_of)
        return adv.adv_history(self.client, crd, dates, as_of=as_of)

    def get_brochure(self, crd, as_of=None):
        if int(crd) not in self._adviser_crds():
            return None
        if self._fixture is not None:
            getter = getattr(self._fixture, "get_brochure", None)
            return getter(crd, as_of) if callable(getter) else None
        return brochure.get_brochure(self.client, crd, as_of)

    # ------------------------------------------------------------------ DataSource: 업종·벤치마크(performance.py 가 부른다)
    def security_info(self, cusips):
        if self._fixture is not None:
            return self._fixture.security_info(cusips)
        if self._mapper is None:
            self._mapper = sectors.SecurityMapper(self.client)
        return self._mapper.map(cusips)

    def benchmark_returns(self, fund_id, as_of=None):
        if self._fixture is not None:
            return self._fixture.benchmark_returns(fund_id, as_of)
        return None  # 실데이터: performance.load_benchmark 가 nport.fund_returns(client=self.client)를 부른다

    # ------------------------------------------------------------------ 펀드의 약속(투자목적·주요 투자전략)
    def get_fund_strategy(self, series, as_of=None):
        """투자설명서(497K, 없으면 485BPOS)의 투자 목적·주요 투자 전략·운용역 문단(nport.FundStrategy). 읽는 기능이 없으면 None."""
        getter = getattr(self.api, "strategy", None)
        if callable(getter):
            return getter(series, _iso(as_of) or self.as_of)
        fn = getattr(nport, "fund_strategy_text", None)
        if callable(fn) and self.client is not None:
            return _call_strategy(fn, series.series_id, _iso(as_of) or self.as_of, self.client)
        return None

    def strategy_record(self):
        """대상 펀드의 nport.FundStrategy(읽지 못했으면 None). strategy() 가 먼저 읽어 둔다."""
        self.strategy()
        return getattr(self, "_strategy_raw", None)

    def prospectus_indexes(self) -> list[str]:
        """투자설명서의 성과 비교 표에 나온 지수 이름(나온 순서, fund_performance.INDEX_ETFS 가 아는 것만). 읽지 못하면 빈 목록."""
        from .fund_performance import prospectus_indexes

        s = self.fund
        if s is None:
            return []
        rec = (self._records.get("strategies") or {}).get(s.series_id)
        if rec is not None:  # 가상 데이터: 투자설명서 기록에 benchmark_indexes 를 적어 둔다
            return list(rec.get("benchmark_indexes") or [])
        st = self.strategy_record()
        url = getattr(st, "source_url", None) if st is not None else None
        if not url or self.client is None:
            return []
        try:
            return prospectus_indexes(" ".join(nport.html_lines(self.client.get(url).text)))
        except (SecAccessError, ValueError, OSError):
            return []

    def strategy(self) -> dict | None:
        """대상 펀드의 투자목적·주요 투자전략 문구와 출처({"kind": "prospectus", "text", "form", "filing_date", "source_url", ...}).
        찾지 못하면 None(이유는 notes)."""
        if not self._strategy_done:
            self._strategy_done = True
            s = self.fund
            if s is None:
                return None
            try:
                raw = self.get_fund_strategy(s, self.as_of)
            except (nport.NportInputError, SecAccessError, ValueError, OSError) as e:
                self._note(f"투자목적·전략 문구를 받지 못함: {e}")
                raw = None
            self._strategy_raw = raw
            self._strategy = normalize_strategy(raw)
            if raw is None:
                self._note("투자목적·전략 문구를 읽는 기능이 없거나 투자설명서를 찾지 못함")
            elif self._strategy is None:
                for n in _get(raw, "notes") or []:
                    self._note(f"투자설명서: {n}")
        return self._strategy
