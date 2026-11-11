"""데이터 소스 계층. 에이전트 도구는 이 인터페이스만 본다.

- SecSource: 실제 SEC EDGAR·IAPD (캐시·오프라인 스냅샷 지원)
- FixtureSource: 개발·테스트 전용 '가상' 운용사 데이터. 결과 화면에 항상 '가상 데이터' 표시가 붙는다.
"""

from __future__ import annotations

import json
from dataclasses import fields
from datetime import date
from pathlib import Path
from typing import Protocol

from . import adv, edgar, iapd
from . import sectors  # 보유 종목 기준 성과 분석의 업종 자료(OpenFIGI → SEC 회사 목록 → SIC)
from . import brochure, nport  # Form ADV Part 2(브로셔·핵심 인력), Form N-PORT(등록 펀드 순자산·자금 유출입·수익률)
from .adv import AdvPart1, AdvSnapshot
from .edgar import CoverPage, Entity, Filing13F, Holdings, Position
from .iapd import FirmHit, FirmProfile
from .sec_client import SecClient


class DataSource(Protocol):
    name: str
    synthetic: bool

    def search_entities(self, name: str) -> list[Entity]: ...
    def list_13f_filings(self, cik: int) -> list[Filing13F]: ...
    def get_holdings(self, filing: Filing13F) -> Holdings: ...
    def search_firms(self, name: str) -> list[FirmHit]: ...
    def get_firm_profile(self, crd: int, has_disclosures: bool | None = None) -> FirmProfile: ...

    # 아래 둘은 기본 구현이 있다. DataSource 를 상속한 소스는 get_holdings 만 있어도 동작한다.
    def get_cover_page(self, filing: Filing13F) -> CoverPage | None:
        """공시의 표지(보고 유형, 정정 유형, 합계). 표지가 없는 소스는 None."""
        return None

    def get_quarter_holdings(self, quarter_info: dict, as_of: date | str | None = None) -> Holdings:
        """한 분기의 보유내역을 as_of 시점 기준으로 정정 공시까지 반영해 돌려준다.

        quarter_info 는 edgar.select_quarter_filings() 의 한 분기 묶음. 규칙은 edgar.compose_quarter_holdings 참고.
        """
        return edgar.compose_quarter_holdings(quarter_info, as_of, self.get_holdings, self.get_cover_page)

    # Form ADV Part 1. 지원하지 않는 소스는 None / 빈 목록을 돌려준다.
    def get_adv_part1(self, crd: int, as_of: date | str | None = None) -> AdvPart1 | None:
        """운용사의 최신 Form ADV Part 1(규제 기준 운용자산, 직원 수, Item 11, 소유·임원 등).

        문서가 as_of 뒤에 제출된 것이면 값이 모두 None 이고 parse_notes 에 이유가 있다.
        """
        return None

    def adv_history(
        self, crd: int, dates: list[date | str] | None = None, as_of: date | str | None = None
    ) -> list[AdvSnapshot]:
        """기준일별(없으면 최근 8개 분기말) 규제 기준 운용자산·계좌 수를 오래된 순으로. as_of 뒤 자료는 쓰지 않는다."""
        return []

    # 보유 종목 기준 성과 분석(performance.py)이 쓰는 공개 자료. 지원하지 않는 소스는 빈 결과를 돌려준다.
    def security_info(self, cusips: list[str]) -> sectors.SectorMap:
        """종목코드 → 티커·CIK·SIC·넓은 업종(sectors.py). 지원하지 않으면 모두 '분류 불가'(이유와 함께)."""
        return sectors.unclassified_map(cusips, "이 데이터 소스는 업종 자료를 제공하지 않음")

    def benchmark_returns(self, fund_id: str, as_of: date | str | None = None):
        """벤치마크 펀드의 월간·분기 총수익률(nport.FundReturns 와 같은 모양). 없으면 None.

        실데이터 소스는 None 을 돌려주고 performance.load_benchmark 가 diligent.nport.fund_returns 를 직접 부른다."""
        return None

    # Form ADV Part 2 브로셔와 Form N-PORT(등록 펀드). 지원하지 않는 소스는 None / 빈 목록 / NportInputError.
    def get_brochure(self, crd: int, as_of: date | str | None = None) -> brochure.Brochure | None:
        """운용사 브로셔(Part 2A)·핵심 인력 설명서(Part 2B)와 1년 전 판과의 비교. 규칙은 brochure.compose."""
        return None

    def search_fund_series(self, query: str) -> list[nport.FundSeries]:
        """이름(운용사 브랜드·펀드 이름)·티커·시리즈 ID 로 등록 펀드 시리즈 후보."""
        return []

    def resolve_fund_series(self, key: str) -> tuple[nport.FundSeries, nport.FundClass | None]:
        """시리즈 ID·클래스 ID·티커·등록 법인 CIK → 시리즈. 하나로 정할 수 없으면 nport.NportInputError."""
        raise nport.NportInputError("이 데이터 소스는 등록 펀드(N-PORT) 자료를 제공하지 않습니다.")

    def list_nport_filings(self, series_id: str, as_of: date | str | None = None) -> list[nport.NportFiling]:
        """시리즈의 NPORT-P·NPORT-P/A(접수 시각 최신순, as_of 까지 접수분)."""
        return []

    def get_nport_report(self, filing: nport.NportFiling) -> nport.NportReport:
        raise nport.NportInputError("이 데이터 소스는 등록 펀드(N-PORT) 자료를 제공하지 않습니다.")

    def get_nport_positions(self, filing: nport.NportFiling) -> list[nport.FundPosition]:
        """그 공시의 보유 종목(Part C)."""
        return []

    def get_fund_strategy(self, series: nport.FundSeries, as_of: date | str | None = None) -> nport.FundStrategy | None:
        """펀드가 투자설명서에 밝힌 투자 목적·주요 투자 전략·운용역 문단(497K, 없으면 485BPOS). 없으면 None."""
        return None


class SecSource(DataSource):
    name = "SEC EDGAR / IAPD"
    synthetic = False

    def __init__(self, client: SecClient | None = None):
        self.client = client or SecClient()

    def search_entities(self, name):
        return edgar.search_entities(self.client, name)

    def list_13f_filings(self, cik):
        return edgar.list_13f_filings(self.client, cik)

    def get_holdings(self, filing):
        return edgar.get_holdings(self.client, filing)

    def get_cover_page(self, filing):
        return edgar.get_cover_page(self.client, filing)

    def get_quarter_holdings(self, quarter_info, as_of=None):
        return edgar.get_quarter_holdings(self.client, quarter_info, as_of)

    def search_firms(self, name):
        return iapd.search_firms(self.client, name)

    def get_firm_profile(self, crd, has_disclosures=None):
        return iapd.get_firm_profile(self.client, crd, has_disclosures)

    def get_adv_part1(self, crd, as_of=None):
        return adv.get_adv_part1(self.client, crd, as_of)

    def adv_history(self, crd, dates=None, as_of=None):
        return adv.adv_history(self.client, crd, dates, as_of=as_of)

    def security_info(self, cusips):
        if getattr(self, "_security_mapper", None) is None:  # 티커 목록·SIC 를 실행 동안 기억한다
            self._security_mapper = sectors.SecurityMapper(self.client)
        return self._security_mapper.map(cusips)

    def get_brochure(self, crd, as_of=None):
        return brochure.get_brochure(self.client, crd, as_of)

    def _nport(self) -> nport.SecNport:
        if getattr(self, "_nport_reader", None) is None:  # 읽은 N-PORT 공시를 실행 동안 기억한다
            self._nport_reader = nport.SecNport(self.client)
        return self._nport_reader

    def search_fund_series(self, query):
        return self._nport().search(query)

    def resolve_fund_series(self, key):
        return self._nport().resolve(key)

    def list_nport_filings(self, series_id, as_of=None):
        return self._nport().filings(series_id, as_of)

    def get_nport_report(self, filing):
        return self._nport().report(filing)

    def get_nport_positions(self, filing):
        return self._nport().holdings(filing)

    def get_fund_strategy(self, series, as_of=None):
        return self._nport().strategy(series, as_of)


_COVER_FIELDS = {f.name for f in fields(CoverPage)}


class FixtureSource(DataSource):
    """manifest.json + holdings/<accession>.json 형식의 가상 데이터.

    holdings/<accession>.json 은 {"positions": [...]} 이고, 선택 항목 "cover" 에 표지 값을 둘 수 있다
    (예: {"amendment_type": "RESTATEMENT", "table_entry_total": 45, "table_value_total": 2133025872}).
    표지가 없는 공시는 합계 대조를 건너뛰고(reconciled=None), 표지가 없는 정정 공시는 유형을 알 수 없어
    분기 보유내역(get_quarter_holdings)에 반영하지 않는다.
    """

    name = "가상 데이터(개발용)"
    synthetic = True

    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.m = json.loads((self.root / "manifest.json").read_text(encoding="utf-8"))

    def search_entities(self, name):
        q = name.lower()
        return [Entity(**e) for e in self.m["entities"] if any(w in e["name"].lower() for w in q.split())]

    def list_13f_filings(self, cik):
        fs = [Filing13F(**f) for f in self.m["filings"] if f["cik"] == cik]
        return sorted(fs, key=lambda f: f.filing_date, reverse=True)

    def _record(self, filing) -> dict | None:
        path = self.root / "holdings" / f"{filing.accession}.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    def _cover(self, filing, rec: dict | None) -> CoverPage | None:
        raw = (rec or {}).get("cover")
        if not raw:
            return None
        known = {k: v for k, v in raw.items() if k in _COVER_FIELDS}
        known.setdefault("accession", filing.accession)
        known.setdefault("source_url", f"fixture://{self.root.name}/{filing.accession}")
        known.setdefault("fetched_at", self.m["generated_at"])
        return CoverPage(**known)

    def get_holdings(self, filing):
        rec = self._record(filing)
        if rec is None:
            raise edgar.NoInfoTableError(f"가상 데이터에 보유내역이 없음: {filing.accession}")
        return edgar.build_holdings(
            filing,
            [Position(**p) for p in rec.get("positions", [])],
            f"fixture://{self.root.name}/{filing.accession}",
            self.m["generated_at"],
            self._cover(filing, rec),
        )

    def get_cover_page(self, filing):
        return self._cover(filing, self._record(filing))

    def search_firms(self, name):
        q = name.lower()
        return [FirmHit(**f) for f in self.m["firms"] if any(w in f["name"].lower() for w in q.split())]

    def get_firm_profile(self, crd, has_disclosures=None):
        p = dict(self.m["profiles"][str(crd)])
        return FirmProfile(**p)

    # 가상 Form ADV: adv.json 의 {"part1": {crd: AdvPart1 값}, "history": {crd: [시점별 값, ...]}}. 없으면 None / 빈 목록.
    def _adv(self, section: str, crd: int):
        path = self.root / "adv.json"
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        return data.get(section, {}).get(str(crd))

    def get_adv_part1(self, crd, as_of=None):
        rec = self._adv("part1", crd)
        if rec is None:
            return None
        base = {"crd": crd, "source_url": f"fixture://{self.root.name}/adv/{crd}", "fetched_at": self.m["generated_at"]}
        return adv.part1_as_of(adv.adv_part1_from_dict({**base, **rec}), as_of)

    def adv_history(self, crd, dates=None, as_of=None):
        points = self._adv("history", crd)
        if points is None:
            return []
        limit = str(as_of)[:10] if as_of else self.m["generated_at"][:10]
        out = []
        for d in sorted(str(d)[:10] for d in (dates or adv.quarter_ends(limit))):
            known = [p for p in points if p["file_date"] <= min(d, limit)]
            snap = AdvSnapshot(crd=crd, requested_date=d)
            if known:
                snap = AdvSnapshot(
                    crd=crd,
                    requested_date=d,
                    source_url=f"fixture://{self.root.name}/adv/{crd}",
                    fetched_at=self.m["generated_at"],
                    in_file=True,
                    **max(known, key=lambda p: p["file_date"]),
                )
            else:
                snap.notes.append("기준일 이전 가상 자료가 없음")
            out.append(snap)
        return out

    # 가상 업종 자료: sectors.json 의 {"securities": {cusip: {ticker, name, security_type, cik, company, sic, ...}}}.
    def security_info(self, cusips):
        path = self.root / "sectors.json"
        if not path.exists():
            return sectors.unclassified_map(cusips, "가상 데이터에 업종 자료가 없음")
        data = json.loads(path.read_text(encoding="utf-8"))
        return sectors.map_from_records(cusips, data.get("securities") or {}, source_name="가상 업종 자료(개발용)",
                                        url=f"fixture://{self.root.name}/sectors.json", fetched_at=self.m["generated_at"])

    # 가상 벤치마크: benchmark.json 은 nport.FundReturns 와 같은 모양({"series", "classes", "monthly", ...}). 없으면 None.
    def benchmark_returns(self, fund_id, as_of=None):
        path = self.root / "benchmark.json"
        if not path.exists():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        if as_of:  # 기준 시점 뒤에 접수된 달은 쓰지 않는다
            limit = str(as_of)[:10]
            data["monthly"] = [r for r in data.get("monthly") or [] if (r.get("accepted_date") or "") <= limit]
            data.pop("quarterly", None)
        return data

    # 가상 브로셔: brochure.json 의 {"firms": {crd: {"name", "listed": [...], "files": [{filed_date, name, pages: [...]}]}}}.
    def get_brochure(self, crd, as_of=None):
        path = self.root / "brochure.json"
        firm = (json.loads(path.read_text(encoding="utf-8")).get("firms") or {}).get(str(crd)) if path.exists() else None
        if firm is None:
            return None
        return brochure.from_records(crd, as_of, firm, base_url=f"fixture://{self.root.name}/brochure/{crd}",
                                     fetched_at=self.m["generated_at"], today=self.m["generated_at"][:10])

    # 가상 등록 펀드: nport.json 은 nport.RecordsNport 의 형식({"series", "filings", "reports"}). 없으면 빈 결과.
    def _nport(self) -> nport.RecordsNport | None:
        if not hasattr(self, "_nport_records"):
            path = self.root / "nport.json"
            self._nport_records = (nport.RecordsNport(json.loads(path.read_text(encoding="utf-8")),
                                                      base_url=f"fixture://{self.root.name}/nport", fetched_at=self.m["generated_at"])
                                   if path.exists() else None)
        return self._nport_records

    def search_fund_series(self, query):
        return self._nport().search(query) if self._nport() else []

    def resolve_fund_series(self, key):
        if self._nport() is None:
            return super().resolve_fund_series(key)
        return self._nport().resolve(key)

    def list_nport_filings(self, series_id, as_of=None):
        return self._nport().filings(series_id, as_of) if self._nport() else []

    def get_nport_report(self, filing):
        if self._nport() is None:
            return super().get_nport_report(filing)
        return self._nport().report(filing)

    def get_nport_positions(self, filing):
        return self._nport().holdings(filing) if self._nport() else []

    def get_fund_strategy(self, series, as_of=None):
        return self._nport().strategy(series, as_of) if self._nport() else None
