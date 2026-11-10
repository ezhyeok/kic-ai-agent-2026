"""IAPD(Investment Adviser Public Disclosure): 운용사 등록 정보·징계 공시 여부."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import quote

from .sec_client import SecClient

SEARCH = (
    "https://api.adviserinfo.sec.gov/search/firm?query={q}&hl=true&nrows={n}"
    "&start=0&r=25&sort=score%2Bdesc&wt=json"
)
DETAIL = "https://api.adviserinfo.sec.gov/search/firm/{crd}?hl=true&nrows=12&query=&r=25&wt=json"
PUBLIC_PAGE = "https://adviserinfo.sec.gov/firm/summary/{crd}"


@dataclass(frozen=True)
class FirmHit:
    crd: int
    name: str
    sec_number: str
    scope: str
    has_disclosures: bool


@dataclass
class FirmProfile:
    crd: int
    name: str
    scope: str
    sec_registered: bool
    registration: list[dict]
    adv_filing_date: str | None  # ISO
    latest_brochure_date: str | None  # ISO
    office: dict
    has_disclosures: bool | None
    source_url: str
    public_url: str
    fetched_at: str


def _iso(us_date: str | None) -> str | None:
    if not us_date:
        return None
    for fmt in ("%m/%d/%Y", "%m/%d/%y"):
        try:
            return datetime.strptime(us_date, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def search_firms(client: SecClient, name: str, n: int = 5) -> list[FirmHit]:
    data = client.get(SEARCH.format(q=quote(name), n=n)).json()
    out = []
    for hit in data.get("hits", {}).get("hits", []):
        s = hit["_source"]
        out.append(
            FirmHit(
                crd=int(s["firm_source_id"]),
                name=s.get("firm_name", ""),
                sec_number=s.get("firm_ia_full_sec_number", ""),
                scope=s.get("firm_ia_scope", ""),
                has_disclosures=s.get("firm_ia_disclosure_fl") == "Y",
            )
        )
    return out


def get_firm_profile(client: SecClient, crd: int, has_disclosures: bool | None = None) -> FirmProfile:
    url = DETAIL.format(crd=crd)
    fetched = client.get(url)
    hit = fetched.json()["hits"]["hits"][0]["_source"]
    c = json.loads(hit["iacontent"])
    basic = c.get("basicInformation", {})
    brochures = (c.get("brochures") or {}).get("brochuredetails") or []
    brochure_dates = sorted(filter(None, (_iso(b.get("dateSubmitted")) for b in brochures)))
    flags = c.get("orgScopeStatusFlags", {})
    name = basic.get("firmName", "")
    if has_disclosures is None and name:
        # 상세 응답에는 징계·분쟁 공시 여부가 없다 → 검색 응답(firm_ia_disclosure_fl)에서 같은 CRD를 찾아 채운다.
        match = next((h for h in search_firms(client, name, n=10) if h.crd == crd), None)
        if match is not None:
            has_disclosures = match.has_disclosures
    return FirmProfile(
        crd=crd,
        name=name,
        scope=basic.get("iaScope", ""),
        sec_registered=flags.get("isSECRegistered") == "Y",
        registration=c.get("registrationStatus", []),
        adv_filing_date=_iso(basic.get("advFilingDate")),
        latest_brochure_date=brochure_dates[-1] if brochure_dates else None,
        office=(c.get("iaFirmAddressDetails") or {}).get("officeAddress", {}),
        has_disclosures=has_disclosures,
        source_url=url,
        public_url=PUBLIC_PAGE.format(crd=crd),
        fetched_at=fetched.fetched_at,
    )
