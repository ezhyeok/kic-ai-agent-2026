"""test_edgar_*.py 가 함께 쓰는 도우미(테스트는 없음).

tests/fixtures/sec/<cik>/<접수번호>/ 에는 SEC EDGAR 에서 받은 실제 공시 원문의 작은 표본이 있다
(primary_doc.xml, Information Table XML, 문서 목록 index.json). FileClient 는 SecClient.get 을 흉내 내어
같은 주소를 이 파일들로 돌려주므로 테스트는 네트워크 없이 돈다.
"""

import json
from pathlib import Path

from diligent.edgar import Filing13F, select_quarter_filings
from diligent.sec_client import Fetched, SecAccessError

FX = Path(__file__).parent / "fixtures"
SEC_FX = FX / "sec"
ARCHIVES = "https://www.sec.gov/Archives/edgar/data/"

# 표본 공시의 접수번호
BRK_ORIGINAL = "0000950123-25-005701"  # Berkshire Hathaway 2025-03-31 원본(비공개 처리 표시)
BRK_NEW_HOLDINGS = "0000950123-25-008361"  # 같은 분기 NEW HOLDINGS 정정(4행)
AKRE_2024_ORIGINAL = "0001112520-24-000010"  # Akre Capital 2024-03-31 원본(20행)
AKRE_2024_MISLABELLED = "0001112520-24-000012"  # 'NEW HOLDINGS' 표시지만 표 전체(21행)를 다시 낸 정정
AKRE_2021_ORIGINAL = "0001112520-21-000012"  # Akre Capital 2021-03-31 원본(천 달러 단위, 29행)
AKRE_2021_RESTATEMENT = "0001112520-21-000016"  # 같은 분기 RESTATEMENT 정정(24행)
BAUPOST_THOUSANDS = "0001061768-26-000010"  # Baupost 2026-06-30: 2023년 이후에도 천 달러로 적은 공시
PERSHING_NOTICE = "0001172661-26-003777"  # Pershing Square 2026-06-30 13F-NT(표지만)

_FILINGS = json.loads((SEC_FX / "filings.json").read_text(encoding="utf-8"))


class FileClient:
    """SecClient 대역: www.sec.gov/Archives/edgar/data/ 아래 주소를 표본 파일로 돌려준다."""

    def __init__(self):
        self.requested: list[str] = []

    def get(self, url: str, *, refresh: bool = False) -> Fetched:
        self.requested.append(url)
        path = SEC_FX / url.removeprefix(ARCHIVES)
        if not url.startswith(ARCHIVES) or not path.is_file():
            raise SecAccessError(f"표본에 없음: {url}")
        return Fetched(url=url, fetched_at="2026-11-11T00:00:00+00:00", text=path.read_text(encoding="utf-8"),
                       from_cache=True)


def filing(accession: str) -> Filing13F:
    return Filing13F(**_FILINGS[accession])


def quarter(*accessions: str) -> dict:
    """표본 공시들로 한 분기 묶음({"original", "amendments", "notice"})을 만든다."""
    slots = select_quarter_filings([filing(a) for a in accessions])
    assert len(slots) == 1, "한 분기의 공시만 넣어야 한다"
    return next(iter(slots.values()))
