"""데이터 소스 계층. 에이전트 도구는 이 인터페이스만 본다.

- SecSource: 실제 SEC EDGAR·IAPD (캐시·오프라인 스냅샷 지원)
- FixtureSource: 개발·테스트 전용 '가상' 운용사 데이터. 결과 화면에 항상 '가상 데이터' 표시가 붙는다.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Protocol

from . import edgar, iapd
from .edgar import Entity, Filing13F, Holdings, Position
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


class SecSource:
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

    def search_firms(self, name):
        return iapd.search_firms(self.client, name)

    def get_firm_profile(self, crd, has_disclosures=None):
        return iapd.get_firm_profile(self.client, crd, has_disclosures)


class FixtureSource:
    """manifest.json + holdings/<accession>.json 형식의 가상 데이터."""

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

    def get_holdings(self, filing):
        rec = json.loads((self.root / "holdings" / f"{filing.accession}.json").read_text(encoding="utf-8"))
        return Holdings(
            filing=filing,
            positions=[Position(**p) for p in rec["positions"]],
            source_url=f"fixture://{self.root.name}/{filing.accession}",
            fetched_at=self.m["generated_at"],
        )

    def search_firms(self, name):
        q = name.lower()
        return [FirmHit(**f) for f in self.m["firms"] if any(w in f["name"].lower() for w in q.split())]

    def get_firm_profile(self, crd, has_disclosures=None):
        p = dict(self.m["profiles"][str(crd)])
        return FirmProfile(**p)
