"""공시 폴더 목록(index.json)을 받지 못할 때 문서 이름을 다른 페이지에서 읽는다(diligent/edgar.py, 네트워크 없음).

SEC 는 index.json 을 한동안 404 로 주거나(2026-12-05 오전 UTC), 특정 공시(Giverny 2025년 1분기 정정 13F)만 계속 502 를 준 일이 있다.
"""

import httpx
import pytest

from diligent import edgar
from diligent.sec_client import Fetched, SecAccessError
from tests.test_edgar_support import AKRE_2024_ORIGINAL, ARCHIVES, FileClient, filing

BASE = ARCHIVES + "1112520/000111252024000010/"
INDEX_HTM = """<table class="tableFile" summary="Document Format Files">
<tr><td>1</td><td></td><td><a href="/Archives/edgar/data/1112520/000111252024000010/xslForm13F_X02/primary_doc.xml">primary_doc.html</a></td></tr>
<tr><td>2</td><td></td><td><a href="/Archives/edgar/data/1112520/000111252024000010/primary_doc.xml">primary_doc.xml</a></td></tr>
<tr><td>3</td><td></td><td><a href="/Archives/edgar/data/1112520/000111252024000010/infotable.xml">infotable.xml</a></td></tr>
<tr><td>4</td><td></td><td><a href="/Archives/edgar/data/1112520/000111252024000010/0001112520-24-000010.txt">0001112520-24-000010.txt</a></td></tr>
</table>"""
HEADERS_HTML = "<pre>&lt;DOCUMENT&gt;\n&lt;TYPE&gt;13F-HR\n&lt;FILENAME&gt;primary_doc.xml\n&lt;/DOCUMENT&gt;\n" \
               "&lt;DOCUMENT&gt;\n&lt;TYPE&gt;INFORMATION TABLE\n&lt;FILENAME&gt;infotable.xml\n&lt;/DOCUMENT&gt;</pre>"
FULL_TXT = "<SEC-DOCUMENT>\n<DOCUMENT>\n<TYPE>13F-HR\n<SEQUENCE>1\n<FILENAME>primary_doc.xml\n<TEXT>\n<XML>...</XML>\n" \
           "</DOCUMENT>\n<DOCUMENT>\n<TYPE>INFORMATION TABLE\n<SEQUENCE>2\n<FILENAME>infotable.xml\n<TEXT>\n</DOCUMENT>\n"


def _status_error(url: str, code: int) -> httpx.HTTPStatusError:
    req = httpx.Request("GET", url)
    return httpx.HTTPStatusError(f"Server error '{code}'", request=req, response=httpx.Response(code, request=req))


class BrokenIndexClient(FileClient):
    """표본 공시를 돌려주되 index.json 은 실패시키고, 대신 읽을 페이지(pages)만 준다. 나머지 대체 페이지는 404."""

    def __init__(self, index_error: str = "502", pages: dict[str, str] | None = None):
        super().__init__()
        self.index_error = index_error
        self.pages = pages or {}

    def get(self, url: str, *, refresh: bool = False) -> Fetched:
        if url.endswith("/index.json"):
            self.requested.append(url)
            if self.index_error == "502":
                raise _status_error(url, 502)
            if self.index_error == "html":  # 목록 대신 안내 페이지(200)를 준 경우
                return Fetched(url=url, fetched_at="2026-12-05T00:00:00+00:00", text="<html>Directory listing is Not "
                               "Available</html>", from_cache=False)
            raise SecAccessError(f"SEC에 해당 자료가 없음(404): {url}")
        name = url.removeprefix(BASE)
        if name in self.pages:
            self.requested.append(url)
            return Fetched(url=url, fetched_at="2026-12-05T00:00:00+00:00", text=self.pages[name], from_cache=False)
        if name.startswith("0001112520-24-000010"):
            self.requested.append(url)
            raise SecAccessError(f"SEC에 해당 자료가 없음(404): {url}")
        return super().get(url, refresh=refresh)


def test_index_json_502_reads_the_filing_index_page_and_parses_holdings():
    client = BrokenIndexClient("502", {"0001112520-24-000010-index.htm": INDEX_HTM})
    f = filing(AKRE_2024_ORIGINAL)
    assert edgar.find_info_table_url(client, f) == BASE + "infotable.xml"
    h = edgar.get_holdings(client, f)
    assert len(h.positions) == 20 and h.cover is not None  # 표지(primary_doc.xml)도 찾았다
    # 색인 페이지의 보기용 링크(xslForm13F_X02/…)는 문서 이름으로 넣지 않는다
    assert edgar._filing_documents(client, f) == ["primary_doc.xml", "infotable.xml", "0001112520-24-000010.txt"]


@pytest.mark.parametrize("index_error", ["404", "html"])
def test_falls_back_to_the_headers_page_when_the_index_page_is_also_missing(index_error):
    client = BrokenIndexClient(index_error, {"0001112520-24-000010-index-headers.html": HEADERS_HTML})
    assert edgar._filing_documents(client, filing(AKRE_2024_ORIGINAL)) == ["primary_doc.xml", "infotable.xml"]
    tried = [u.removeprefix(BASE) for u in client.requested]
    assert tried == ["index.json", "0001112520-24-000010-index.htm", "0001112520-24-000010-index-headers.html"]


def test_falls_back_to_the_full_submission_text():
    client = BrokenIndexClient("502", {"0001112520-24-000010.txt": FULL_TXT})
    assert edgar._filing_documents(client, filing(AKRE_2024_ORIGINAL)) == ["primary_doc.xml", "infotable.xml"]


def test_raises_the_original_error_when_no_fallback_works():
    client = BrokenIndexClient("502")
    with pytest.raises(httpx.HTTPStatusError):
        edgar._filing_documents(client, filing(AKRE_2024_ORIGINAL))


def test_working_index_json_is_used_without_extra_requests():
    client = FileClient()
    assert {"infotable.xml", "primary_doc.xml"} <= set(edgar._filing_documents(client, filing(AKRE_2024_ORIGINAL)))
    assert client.requested == [BASE + "index.json"]
