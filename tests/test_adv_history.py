"""SEC 월간 공식 자료(Investment Adviser Information Reports)로 과거 시점 값을 읽는 부분.

네트워크 없이 검사한다. 월간 파일은 실제 파일에서 머리글과 두 운용사(Akre 109242, Dodge & Cox 104596) 줄만
남긴 표본(tests/fixtures/adv/ia_registered_samples.json)으로 같은 형식(ZIP 안 CSV, XLSX)을 다시 만들어 쓴다.
"""

import csv
import io
import json
import re
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path
from xml.sax.saxutils import escape

import pytest

from diligent import adv
from diligent.sec_client import Fetched, FetchedBytes, SecAccessError

FX = Path(__file__).parent / "fixtures" / "adv"
BASE = "https://www.sec.gov/files/investment/data/other/information-about-registered-investment-advisers-exempt-reporting-advisers/"
SAMPLES = {(f["year"], f["month"]): f for f in json.loads((FX / "ia_registered_samples.json").read_text(encoding="utf-8"))["files"]}
NOV26, SEP25 = SAMPLES[(2026, 11)], SAMPLES[(2025, 9)]  # 2026-11 은 ZIP 안 CSV, 2025-09 는 XLSX 원문 값
AKRE, DODGE = 109242, 104596


def write_csv_zip(path: Path, header, rows, made=(2026, 11, 2, 7, 8, 30), member="IA_SEC_-_FIRM_ROSTER_FOIA_DOWNLOAD.CSV", delimiter=","):
    text = io.StringIO()
    csv.writer(text, delimiter=delimiter).writerows([header, *rows])
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(zipfile.ZipInfo(member, date_time=made), text.getvalue().encode("cp1252"))
    return path


def xlsx_bytes(header, rows) -> bytes:
    """실제 파일처럼 글은 공유 문자열(t="s"), 숫자·날짜 일련번호는 숫자 칸으로 쓴 최소 XLSX."""
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    strings: dict[str, int] = {}

    def letters(col: int) -> str:
        out = ""
        col += 1
        while col:
            col, rem = divmod(col - 1, 26)
            out = chr(65 + rem) + out
        return out

    def cell(col: int, row: int, value: str) -> str:
        if value == "":
            return ""
        ref = f"{letters(col)}{row}"
        if re.fullmatch(r"-?\d+(\.\d+)?", value):
            return f'<c r="{ref}"><v>{value}</v></c>'
        return f'<c r="{ref}" t="s"><v>{strings.setdefault(value, len(strings))}</v></c>'

    body = "".join(
        f'<row r="{r}">' + "".join(cell(c, r, v) for c, v in enumerate(values)) + "</row>"
        for r, values in enumerate([header, *rows], start=1)
    )
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/workbook.xml", f"<workbook {ns}/>")
        z.writestr("xl/worksheets/sheet1.xml", f"<worksheet {ns}><sheetData>{body}</sheetData></worksheet>")
        z.writestr("xl/sharedStrings.xml", f"<sst {ns}>" + "".join(f"<si><t>{escape(s)}</t></si>" for s in strings) + "</sst>")
    return out.getvalue()


def as_csv_rows(sample) -> list[list[str]]:
    """XLSX 표본의 줄을 CSV 파일에 들어가는 모양으로(날짜 일련번호 → 월/일/연)."""
    col = sample["header"].index("Latest ADV Filing Date")
    out = []
    for row in sample["rows"]:
        row = list(row)
        y, m, d = adv._us_date(row[col]).split("-")
        row[col] = f"{m}/{d}/{y}"
        out.append(row)
    return out


def index_html(entries) -> str:
    """SEC 목록 페이지의 표와 같은 구조. entries: (제목의 달, 파일 이름, 형식)."""
    rows = [
        '<tr>\n  <td headers="view-field-display-title-table-column" class="views-field views-field-field-display-title">'
        f'  <a href="/files/investment/data/other/information-about-registered-investment-advisers-exempt-reporting-advisers/{name}" download>{kind} Investment Advisers, {title}</a>\n            </td>\n'
        f'  <td headers="view-extension-table-column" class="views-field views-field-extension">{fmt}             </td>\n'
        '  <td headers="view-filesize-table-column" class="views-field views-field-filesize">5.1 MB            </td>\n</tr>'
        for title, name, fmt in entries
        for kind in (("Exempt", "Registered") if fmt != "PDF" else ("Registered",))
    ]
    return "<table><tbody>" + "\n".join(rows) + "</tbody></table>"


ENTRIES = [
    ("November 2026", "ia110226-registered.zip", "ZIP"),
    ("September 2026", "ia09012026-registered.zip", "ZIP"),
    ("December 2025", "ia122025.zip", "ZIP"),
    ("November 2025", "ia-no-data-110125.pdf", "PDF"),
    ("October 2025", "ia-no-data-100125.pdf", "PDF"),
    ("September 2025", "ia09022025.xlsx", "XLSX"),
]


class FakeClient:
    """SecClient 대신 쓰는 것: 목록 페이지와 월간 파일을 임시 폴더에서 준다."""

    offline = False

    def __init__(self, tmp_path: Path, entries=ENTRIES):
        self.cache_dir = tmp_path / "cache"
        self.index = index_html(entries)
        self.newer_index = None
        self.index_fetched_at = "2026-11-10T00:00:00+00:00"
        self.refreshes = 0
        self.fetched: list[str] = []
        files = tmp_path / "files"
        files.mkdir()
        self.files = {
            BASE + "ia110226-registered.zip": write_csv_zip(files / "nov26.zip", NOV26["header"], NOV26["rows"]),
            BASE + "ia09012026-registered.zip": write_csv_zip(files / "sep26.zip", NOV26["header"], NOV26["rows"], made=(2026, 9, 1, 7, 1, 56)),
            BASE + "ia122025.zip": write_csv_zip(files / "dec25.zip", SEP25["header"], as_csv_rows(SEP25), made=(2025, 12, 1, 7, 7, 58)),
            BASE + "ia09022025.xlsx": files / "sep25.xlsx",
        }
        (files / "sep25.xlsx").write_bytes(xlsx_bytes(SEP25["header"], SEP25["rows"]))

    def get(self, url, *, refresh=False):
        assert url == adv.ADV_REPORTS_INDEX
        if refresh:
            self.refreshes += 1
            self.index = self.newer_index or self.index
        return Fetched(url=url, fetched_at=self.index_fetched_at, text=self.index, from_cache=not refresh)

    def get_bytes(self, url, *, refresh=False):
        self.fetched.append(url.rsplit("/", 1)[-1])
        if url not in self.files:
            raise SecAccessError(f"오프라인 모드인데 캐시에 없음: {url}")
        path = self.files[url]
        return FetchedBytes(url=url, fetched_at="2026-11-10T01:00:00+00:00", path=path, size=path.stat().st_size, content_type=None, from_cache=False)


@pytest.fixture
def client(tmp_path):
    return FakeClient(tmp_path)


def test_list_adv_reports_registered_only_newest_first(client):
    files = adv.list_adv_reports(client)
    assert [(f.year, f.month, f.format) for f in files] == [
        (2026, 11, "ZIP"),
        (2026, 9, "ZIP"),
        (2025, 12, "ZIP"),
        (2025, 11, "PDF"),
        (2025, 10, "PDF"),
        (2025, 9, "XLSX"),
    ]
    assert files[0].url == BASE + "ia110226-registered.zip"  # 'Exempt' 줄은 들어가지 않는다


def test_snapshot_from_zip_csv(client):
    snap = adv.adv_snapshot(client, AKRE, "2026-11-05", as_of="2026-11-10")
    assert (snap.requested_date, snap.file_date, snap.in_file) == ("2026-11-05", "2026-11-02", True)
    assert (snap.source_url, snap.fetched_at) == (BASE + "ia110226-registered.zip", "2026-11-10T01:00:00+00:00")
    assert (snap.name, snap.adv_filing_date) == ("AKRE CAPITAL MANAGEMENT, LLC", "2026-06-04")
    assert (snap.raum_discretionary_usd, snap.raum_non_discretionary_usd, snap.raum_total_usd) == (11_821_915_481, 0, 11_821_915_481)
    assert (snap.accounts_discretionary, snap.accounts_non_discretionary, snap.accounts_total) == (218, 0, 218)
    assert (snap.employees, snap.employees_investment) == (12, 3)
    assert (snap.sma_borrowings, snap.sma_derivatives, snap.item11_yes) == (True, False, [])
    assert snap.columns["5.K.(2)(b)(2) 10-149"] == "1,298,337.00"  # 색인해 둔 원문 열
    assert snap.columns["Latest ADV Filing Date"] == "2026-06-04"


def test_snapshot_from_xlsx_converts_serial_dates_and_numbers(client):
    snap = adv.adv_snapshot(client, DODGE, "2025-09-30", as_of="2026-11-10")
    assert (snap.file_date, snap.source_url) == ("2025-09-02", BASE + "ia09022025.xlsx")
    assert snap.adv_filing_date == "2025-03-31"  # 엑셀 일련번호 45747
    assert (snap.raum_discretionary_usd, snap.raum_total_usd, snap.accounts_total) == (399_131_253_146, 400_289_337_103, 735)
    assert (snap.employees, snap.sma_borrowings, snap.sma_derivatives, snap.item11_yes) == (326, False, True, [])
    assert client.fetched == ["ia09022025.xlsx"]  # 기준일보다 뒤 달의 파일은 건드리지 않는다


def test_as_of_never_uses_a_later_file(client):
    # 2026-11 파일의 기준일은 11-02. as_of 가 11-01 이면 그 파일은 쓰면 안 되고, 받지도 않는다.
    snap = adv.adv_snapshot(client, AKRE, "2026-11-30", as_of="2026-11-01")
    assert snap.requested_date == "2026-11-30"
    assert snap.file_date == "2026-09-01" and snap.file_date <= "2026-11-01"
    assert snap.source_url == BASE + "ia09012026-registered.zip"
    assert "as_of(2026-11-01)" in snap.notes[0]
    assert "ia110226-registered.zip" not in client.fetched

    # 기준일이 과거면 as_of 가 없어도 그 날짜 이전 파일만 쓴다
    past = adv.adv_snapshot(client, AKRE, "2025-12-31")
    assert (past.file_date, past.adv_filing_date, past.raum_total_usd, past.accounts_total) == ("2025-12-01", "2025-04-28", 14_378_542_313, 245)


def test_no_data_months_are_skipped_with_a_note(client):
    snap = adv.adv_snapshot(client, AKRE, "2025-11-20", as_of="2026-11-10")
    assert (snap.file_date, snap.raum_total_usd) == ("2025-09-02", 14_378_542_313)
    assert [n[:7] for n in snap.notes if "건너뜀" in n] == ["2025-11", "2025-10"]
    assert client.fetched == ["ia09022025.xlsx"]  # 안내문 PDF 는 받지 않는다


def test_history_default_quarter_ends_and_change(client):
    hist = adv.adv_history(client, AKRE, as_of="2026-11-10", quarters=5)
    assert [s.requested_date for s in hist] == ["2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30"]
    assert [s.file_date for s in hist] == ["2025-09-02", "2025-12-01", "2025-12-01", "2025-12-01", "2026-09-01"]
    assert [s.raum_total_usd for s in hist] == [14_378_542_313] * 4 + [11_821_915_481]
    assert [s.accounts_total for s in hist] == [245] * 4 + [218]
    assert all(s.file_date <= s.requested_date and s.adv_filing_date <= s.file_date for s in hist)

    change = adv.raum_change(hist[0], hist[-1])
    assert change["change_usd"] == 11_821_915_481 - 14_378_542_313
    assert change["change_pct"] == pytest.approx(-0.1778, abs=1e-4)
    assert (change["earlier_filing_date"], change["later_filing_date"], change["same_filing"]) == ("2025-04-28", "2026-06-04", False)
    assert adv.raum_change(hist[0], hist[1])["same_filing"] is True  # 같은 제출분: 변화 없음이 '안정'을 뜻하지 않는다


def test_explicit_dates_are_returned_oldest_first(client):
    hist = adv.adv_history(client, DODGE, [date(2026, 11, 5), "2025-09-15"], as_of=date(2026, 11, 10))
    assert [(s.requested_date, s.raum_total_usd) for s in hist] == [("2025-09-15", 400_289_337_103), ("2026-11-05", 466_563_043_063)]


def test_firm_missing_from_file(client):
    snap = adv.adv_snapshot(client, 1, "2026-11-05", as_of="2026-11-10")
    assert (snap.in_file, snap.file_date, snap.raum_total_usd, snap.item11_yes) == (False, "2026-11-02", None, None)
    assert any("CRD 가 없음" in n for n in snap.notes)


def test_file_is_indexed_once(client):
    adv.adv_snapshot(client, AKRE, "2026-11-05", as_of="2026-11-10")
    adv.adv_snapshot(client, DODGE, "2026-11-05", as_of="2026-11-10")
    adv.adv_snapshot(FakeClientSameCache(client), AKRE, "2026-11-05", as_of="2026-11-10")  # 새 실행(프로세스)에서도
    assert client.fetched == ["ia110226-registered.zip"]


class FakeClientSameCache:
    """같은 캐시 폴더를 쓰지만 파일을 받으려 하면 실패하는 클라이언트."""

    offline = True

    def __init__(self, other: FakeClient):
        self.cache_dir, self.get = other.cache_dir, other.get

    def get_bytes(self, url, *, refresh=False):
        raise AssertionError("색인이 있으면 원문을 다시 읽지 않는다")


def test_file_dated_by_latest_filing_inside_it(tmp_path):
    # 이름은 2025-06-02 인데 안에 2026 년 제출분이 들어 있으면, 그 파일은 2026 년 자료로 본다(과거 시점에 쓰지 않음).
    c = FakeClient(tmp_path, entries=[("June 2025", "ia060225.xlsx", "XLSX")])
    path = tmp_path / "files" / "jun25.xlsx"
    rows = [list(r) for r in SEP25["rows"]]
    rows[0][SEP25["header"].index("Latest ADV Filing Date")] = "46177"  # 2026-06-04
    path.write_bytes(xlsx_bytes(SEP25["header"], rows))
    c.files[BASE + "ia060225.xlsx"] = path
    early = adv.adv_snapshot(c, AKRE, "2025-06-30", as_of="2026-11-10")
    assert early.in_file is False and early.raum_total_usd is None and early.file_date is None
    later = adv.adv_snapshot(c, AKRE, "2026-06-30", as_of="2026-11-10")
    assert later.file_date == "2026-06-04" and "가장 늦은 ADV 제출일" in later.notes[0]


def test_other_containers_and_old_layout(tmp_path):
    c = FakeClient(tmp_path, entries=[("May 2023", "ia051023_1.zip", "ZIP"), ("February 2008", "ia020108.zip", "ZIP")])
    nested = tmp_path / "files" / "may23.zip"  # 2012~2023 년 방식: ZIP 안에 XLSX
    with zipfile.ZipFile(nested, "w") as z:
        z.writestr(zipfile.ZipInfo("ia051023.xlsx", date_time=(2023, 5, 10, 15, 7, 8)), xlsx_bytes(SEP25["header"], SEP25["rows"]))
    c.files[BASE + "ia051023_1.zip"] = nested
    old = write_csv_zip(  # 2008 년 방식: '|' 로 나뉜 글, Item 5.F 열이 없다
        tmp_path / "files" / "feb08.zip",
        ["SEC Region Name", "Organization CRD #", "Primary Business Name"],
        [["X", "109242", "AKRE CAPITAL MANAGEMENT, LLC"]],
        made=(2008, 2, 1, 9, 52, 26),
        member="4228370.txt",
        delimiter="|",
    )
    c.files[BASE + "ia020108.zip"] = old
    snap = adv.adv_snapshot(c, AKRE, "2026-01-31", as_of="2026-11-10")
    assert (snap.file_date, snap.raum_total_usd) == ("2025-04-28", 14_378_542_313)  # 표본 줄의 제출일이 2023-05-10 보다 늦어 그 날짜로 밀린다
    none = adv.adv_snapshot(c, AKRE, "2008-02-29", as_of="2026-11-10")
    assert none.raum_total_usd is None and none.in_file is False
    assert any("Item 5.F 열이 없는 형식" in n for n in none.notes)


def test_unreachable_file_falls_back_to_an_older_one_with_a_note(client):
    del client.files[BASE + "ia110226-registered.zip"]
    snap = adv.adv_snapshot(client, AKRE, "2026-11-05", as_of="2026-11-10")
    assert snap.file_date == "2026-09-01" and any(n.startswith("2026-11 파일을 쓸 수 없음") for n in snap.notes)


def test_index_is_refreshed_only_when_a_needed_month_is_missing(client):
    client.index_fetched_at = "2026-11-01T00:00:00+00:00"  # 받은 지 하루 넘은 목록
    adv.adv_snapshot(client, AKRE, "2026-11-05", as_of="2026-11-10")
    assert client.refreshes == 0  # 필요한 달이 목록에 있으면 다시 받지 않는다

    client.newer_index = index_html([("December 2026", "ia120126-registered.zip", "ZIP"), *ENTRIES])
    client.files[BASE + "ia120126-registered.zip"] = write_csv_zip(
        client.cache_dir.parent / "files" / "dec26.zip", NOV26["header"], NOV26["rows"], made=(2026, 12, 1, 7, 0, 0)
    )
    client.index_fetched_at = datetime.now(timezone.utc).isoformat()  # 방금 받은 목록이면 다시 받지 않는다
    assert adv.adv_snapshot(client, AKRE, "2026-12-15", as_of="2026-12-15").file_date == "2026-11-02"
    assert client.refreshes == 0

    client.index_fetched_at = "2026-11-01T00:00:00+00:00"
    snap = adv.adv_snapshot(client, AKRE, "2026-12-15", as_of="2026-12-15")
    assert client.refreshes == 1 and snap.file_date == "2026-12-01"


def test_quarter_ends():
    assert adv.quarter_ends("2026-11-11", 3) == [date(2026, 3, 31), date(2026, 6, 30), date(2026, 9, 30)]
    assert adv.quarter_ends(date(2026, 9, 30), 2) == [date(2026, 6, 30), date(2026, 9, 30)]  # 당일이 분기말이면 포함
    assert adv.quarter_ends("2026-01-15", 2) == [date(2025, 9, 30), date(2025, 12, 31)]
    assert len(adv.quarter_ends("2026-11-11")) == 8


@pytest.mark.parametrize(
    "name,year,month,expected",
    [
        ("ia110226-registered.zip", 2026, 11, date(2026, 11, 2)),
        ("ia09012026-registered.zip", 2026, 9, date(2026, 9, 1)),
        ("ia060126_0.zip", 2026, 6, date(2026, 6, 1)),
        ("ia042125.xlsx", 2025, 4, date(2025, 4, 21)),
        ("ia122025.zip", 2025, 12, None),  # '12/2025' 일 수 있어 날짜로 보지 않는다
        ("ia-no-data-110125.pdf", 2025, 11, None),
        ("ia130126.zip", 2026, 1, None),  # 없는 달
        ("ia050126.zip", 2026, 6, None),  # 목록의 달과 다르면 믿지 않는다
    ],
)
def test_date_in_file_name(name, year, month, expected):
    assert adv._name_date(adv.AdvReportFile(year, month, BASE + name, "ZIP")) == expected


def test_value_conversions():
    assert adv._us_date("06/04/2026") == "2026-06-04" and adv._us_date("8/21/2000") == "2000-08-21"
    assert adv._us_date("45775") == "2025-04-28" and adv._us_date("") is None and adv._us_date("N/A") is None
    assert adv._number("        11,821,915,481.00") == 11_821_915_481
    assert adv._number("                       .00") == 0 and adv._number("1.4378542313E10") == 14_378_542_313
    assert adv._number("") is None and adv._number("6-10") is None and adv._number("12.5") is None
