"""Form ADV Part 1 PDF 읽기. 실제 표본(Akre CRD 109242, Dodge & Cox CRD 104596)에서 뽑은 줄과 잘라 낸 PDF 로 검사한다."""

import io
import json
from dataclasses import asdict
from pathlib import Path

import pytest
from pypdf import PdfWriter

from diligent import adv
from diligent.sec_client import FetchedBytes, SecAccessError

FX = Path(__file__).parent / "fixtures" / "adv"
AKRE_PDF = FX / "akre_109242_adv_pages_8_31_32.pdf"  # 원문 36쪽 가운데 8, 31, 32쪽만 남긴 것


def rows_of(name: str) -> list:
    return json.loads((FX / name).read_text(encoding="utf-8"))["rows"]


def official(crd: int) -> dict:
    """같은 운용사의 SEC 월간 자료(2026-11) 한 줄: PDF 에서 읽은 값과 맞는지 대조할 기준."""
    f = json.loads((FX / "ia_registered_samples.json").read_text(encoding="utf-8"))["files"][0]
    assert (f["year"], f["month"]) == (2026, 11)
    row = next(r for r in f["rows"] if r[f["header"].index("Organization CRD#")].strip() == str(crd))
    return {k: v.strip() for k, v in zip(f["header"], row)}


@pytest.fixture(scope="module")
def akre() -> adv.AdvPart1:
    return adv.parse_adv_part1(rows_of("akre_109242_rows.json"), crd=109242, source_url="u", fetched_at="t")


@pytest.fixture(scope="module")
def dodge() -> adv.AdvPart1:
    return adv.parse_adv_part1(rows_of("dodge_cox_104596_rows.json"), crd=104596)


def test_akre_header_and_item5(akre):
    assert akre.name == "AKRE CAPITAL MANAGEMENT, LLC"
    assert akre.filing_type == "Other-Than-Annual Amendment - All Sections"
    assert (akre.filing_date, akre.filed_at, akre.form_revision) == ("2026-06-04", "2026-06-04T10:13:51", "10/2021")
    assert (akre.employees, akre.employees_investment) == (12, 3)
    assert (akre.raum_discretionary_usd, akre.raum_non_discretionary_usd, akre.raum_total_usd) == (
        11_821_915_481,
        0,
        11_821_915_481,
    )
    assert (akre.accounts_discretionary, akre.accounts_non_discretionary, akre.accounts_total) == (218, 0, 218)
    assert akre.raum_non_us_usd == 290_251_447
    assert (akre.source_url, akre.fetched_at) == ("u", "t")
    assert akre.parse_notes == []


def test_akre_client_types(akre):
    by_code = {c["code"]: c for c in akre.client_types}
    assert list(by_code) == list("abcdefghijklmn")
    assert by_code["d"] == {
        "code": "d",
        "label": "Investment companies",
        "clients": 1,
        "fewer_than_5": None,  # (d)~(f) 에는 '5곳 미만' 칸이 없다
        "raum_usd": 9_850_965_269,
    }
    assert by_code["g"]["fewer_than_5"] is True and by_code["a"]["fewer_than_5"] is False
    assert by_code["f"]["label"].endswith("business development companies)")  # 줄이 바뀐 이름을 이어 붙였는지
    assert sum(c["raum_usd"] for c in akre.client_types) == akre.raum_total_usd


def test_akre_separately_managed_accounts(akre):
    assert (akre.sma_has_assets, akre.sma_borrowings, akre.sma_derivatives) == (True, True, False)
    mix = akre.sma_asset_mix
    assert mix["table"] == "b" and mix["mid_year"] is None
    assert mix["end_of_year"]["exchange_traded_equity"] == 71
    assert mix["end_of_year"]["registered_funds"] == 21
    assert sum(mix["end_of_year"].values()) == 100
    assert akre.sma_exposure == [
        {"table": "b", "period": "end_of_year", "bucket": "<10%", "raum_usd": 710_001_693, "borrowings_usd": 235_287, "derivatives_pct": None},
        {"table": "b", "period": "end_of_year", "bucket": "10-149%", "raum_usd": 9_003_739, "borrowings_usd": 1_298_337, "derivatives_pct": None},
    ]
    assert akre.sma_exposure_narrative is None


def test_akre_item11_all_answered_no(akre):
    assert list(akre.item11) == adv.ITEM11_KEYS and len(akre.item11) == 25
    assert all(v is False for v in akre.item11.values())
    assert akre.item11_yes == []


def test_akre_owners(akre):
    assert len(akre.owners) == 10 and len(akre.indirect_owners) == 4
    first = akre.owners[0]
    assert (first.name, first.entity_type, first.title) == ("AKRE, CHARLES, THOMAS", "I", "TRUSTEE AND MANAGING MEMBER")
    assert (first.date_acquired, first.ownership_code, first.control_person, first.public_reporting, first.crd) == (
        "1999-12",
        "NA",
        True,
        False,
        2211,
    )
    trust = akre.owners[2]
    assert trust.name == "CHARLES T. AKRE, JR. REVOCABLE TRUST DATED DECEMBER 21, 2012"  # 두 줄에 걸친 이름
    assert (trust.entity_type, trust.ownership_code, trust.crd) == ("DE", "C", None)  # 가려진 번호는 None
    assert akre.indirect_owners[0].owned_entity == "CHARLES T. AKRE, JR. REVOCABLE TRUST DATED DECEMBER 21, 2012"
    assert akre.indirect_owners[0].ownership_code == "F"


def test_dodge_and_cox_parses_too(dodge):
    assert dodge.name == "DODGE & COX" and dodge.filing_date == "2026-04-17"
    assert (dodge.employees, dodge.employees_investment) == (336, 100)
    assert (dodge.raum_discretionary_usd, dodge.raum_non_discretionary_usd, dodge.raum_total_usd) == (
        465_578_143_930,
        984_899_133,
        466_563_043_063,
    )
    assert dodge.accounts_total == 740
    assert (dodge.sma_has_assets, dodge.sma_borrowings, dodge.sma_derivatives) == (True, False, True)
    # 100억 달러 이상이라 (a) 표를 쓴다: 기중·기말 두 열, 파생 유형별 비율
    assert dodge.sma_asset_mix["table"] == "a"
    assert (dodge.sma_asset_mix["mid_year"]["sovereign_bonds"], dodge.sma_asset_mix["end_of_year"]["sovereign_bonds"]) == (1, 0)
    assert dodge.sma_asset_mix["other_description"].startswith("OTHER COMPRISES PRIMARILY SECURITIZED DEBT")
    end = [e for e in dodge.sma_exposure if e["period"] == "end_of_year"]
    assert [(e["bucket"], e["raum_usd"], e["borrowings_usd"], e["derivatives_pct"]["interest_rate"]) for e in end] == [
        ("<10%", 112_435_844_249, None, 2.43),  # 차입 칸은 비어 있다. 옆 칸의 2.43% 를 금액으로 읽으면 안 된다
        ("10-149%", 13_070_558_405, None, 11.91),
    ]
    assert "HEDGE CURRENCY EXPOSURES" in dodge.sma_exposure_narrative
    assert dodge.item11_yes == [] and all(v is False for v in dodge.item11.values())
    assert len(dodge.owners) == 10 and dodge.indirect_owners == []
    assert dodge.owners[0].title == "CHIEF COMPLIANCE OFFICER, VP, & SHAREHOLDER"
    assert dodge.parse_notes == []


@pytest.mark.parametrize("name,crd", [("akre_109242_rows.json", 109242), ("dodge_cox_104596_rows.json", 104596)])
def test_pdf_values_match_official_monthly_file(name, crd):
    part = adv.parse_adv_part1(rows_of(name), crd=crd)
    sec = official(crd)
    yn = {"Y": True, "N": False}
    assert part.filing_date == adv._us_date(sec["Latest ADV Filing Date"])
    assert (part.employees, part.employees_investment) == (int(sec["5A"]), int(sec["5B(1)"]))
    got = (
        part.raum_discretionary_usd,
        part.raum_non_discretionary_usd,
        part.raum_total_usd,
        part.accounts_discretionary,
        part.accounts_non_discretionary,
        part.accounts_total,
        part.raum_non_us_usd,
    )
    assert got == tuple(adv._number(sec[f"5F{k}"]) for k in ("(2)(a)", "(2)(b)", "(2)(c)", "(2)(d)", "(2)(e)", "(2)(f)", "(3)"))
    assert (part.sma_has_assets, part.sma_borrowings, part.sma_derivatives) == tuple(yn[sec[f"5K({n})"]] for n in (1, 2, 3))
    assert {k: v for k, v in part.item11.items() if k != "11"} == {k: yn[sec[k]] for k in adv.ITEM11_KEYS if k != "11"}
    for c in part.client_types:
        assert (c["clients"], c["raum_usd"]) == (adv._number(sec[f"5D({c['code']})(1)"]), adv._number(sec[f"5D({c['code']})(3)"]))
    table = part.sma_asset_mix["table"]
    for roman, slug in adv.SMA_ASSET_TYPES.items():
        assert part.sma_asset_mix["end_of_year"][slug] == float(sec[f"5.K.(1)({table})({roman}) end year percentage"])


# --- 추정하지 않는다 ---------------------------------------------------------
def test_wrong_document_is_not_read():
    part = adv.parse_adv_part1(rows_of("akre_109242_rows.json"), crd=104596)
    assert part.raum_total_usd is None and part.name is None and part.item11 is None and part.owners is None
    assert any("CRD(109242)" in n for n in part.parse_notes)


def test_missing_sections_leave_none_with_notes():
    rows = rows_of("akre_109242_rows.json")
    lines = [adv._line([(x, t) for x, t in r]) for r in rows]
    cut = next(i for i, ln in enumerate(lines) if ln.startswith("Item 5 Information About Your Advisory Business - Regulatory"))
    stop = next(i for i, ln in enumerate(lines) if ln.startswith("Item 10 Control Persons"))
    part = adv.parse_adv_part1(rows[:cut] + rows[stop:], crd=109242)
    assert (part.employees, part.employees_investment) == (12, 3)  # 남아 있는 부분은 그대로 읽는다
    assert part.raum_total_usd is None and part.accounts_total is None
    assert part.sma_borrowings is None and part.sma_asset_mix is None and part.sma_exposure is None
    assert any("5.F.(2)" in n for n in part.parse_notes)
    assert part.item11_yes == [] and len(part.owners) == 10


def test_unanswered_or_unknown_marks_are_none():
    rows = rows_of("akre_109242_rows.json")

    def swap(needle: str, new_marks: list[str]) -> list:
        out = []
        for r in rows:
            if needle in adv._line([(x, t) for x, t in r]):
                marks = iter(new_marks)
                r = [[x, next(marks) if t in adv._RADIOS else t] for x, t in r]
            out.append(r)
        return out

    yes = adv.parse_adv_part1(swap("been charged with any", [adv.RADIO_ON, adv.RADIO_OFF]), crd=109242)
    assert yes.item11["11A(2)"] is True and yes.item11_yes == ["11A(2)"]
    for marks in ([adv.RADIO_OFF, adv.RADIO_OFF], [adv.RADIO_ON, adv.RADIO_ON], [adv.RADIO_UNKNOWN, adv.RADIO_OFF]):
        part = adv.parse_adv_part1(swap("been charged with any", marks), crd=109242)
        assert part.item11["11A(2)"] is None and part.item11_yes == []
        assert any("11A(2)" in n for n in part.parse_notes)
    borrow = adv.parse_adv_part1(swap("Do you engage in borrowing transactions", [adv.RADIO_OFF, adv.RADIO_OFF]), crd=109242)
    assert borrow.sma_borrowings is None and borrow.sma_derivatives is False


def test_text_only_document_does_not_guess_marks():
    rows = [[[0.0, adv._line([(x, t) for x, t in r if t not in adv._MARKS])]] for r in rows_of("akre_109242_rows.json")]
    part = adv.parse_adv_part1(rows, crd=109242, has_marks=False)
    assert part.raum_total_usd == 11_821_915_481 and part.employees == 12  # 글만으로 분명한 값
    assert part.item11 is None and part.item11_yes is None
    assert part.sma_borrowings is None and part.client_types is None and part.owners is None
    assert part.parse_notes


def test_client_type_header_wrapped_over_two_rows(akre):
    # 폭이 넓은 문서에서는 '(3) Amount of Regulatory Assets' 머리글이 다음 줄로 내려간다(CRD 288041 에서 확인).
    rows = rows_of("akre_109242_rows.json")
    h = next(i for i, r in enumerate(rows) if any(t.startswith("(1) Number of") for _, t in r))
    moved = [item for item in rows[h] if item[1].startswith("(3) Amount")]
    rows[h] = [item for item in rows[h] if item not in moved]
    rows[h + 1] = rows[h + 1] + moved
    assert adv.parse_adv_part1(rows, crd=109242).client_types == akre.client_types


# --- PDF 층 ------------------------------------------------------------------
def test_only_screens_with_needed_sections_are_read():
    head = b"(Primary Business Name:) Tj"
    item5 = b"(Item 5 Information About Your Advisory Business - Employees, Clients, and Compensation) Tj"
    item6 = b"(Item 6 Other Business Activities) Tj"
    item11 = b"(Item 11 Disclosure Information) Tj"
    funds = b"(A. PRIVATE FUND) Tj"
    assert adv._needed_strips([head + item5, item6 + funds, funds, funds, item11, b"(DRP Pages) Tj"]) == {0, 1, 4, 5}
    assert adv._needed_strips([head, item5 + item6, funds, item11 + b"(DRP Pages) Tj", funds]) == {0, 1, 3}
    # 구간 제목을 하나라도 못 찾으면 건너뛰지 않고 전부 읽는다
    assert adv._needed_strips([head + item5, item6, funds, item11]) == {0, 1, 2, 3}
    assert adv._needed_strips([head, funds, item11, b"(DRP Pages) Tj"]) == {0, 1, 2, 3}

    pdf = AKRE_PDF.read_bytes()  # 화면이 둘뿐인 문서는 어느 쪽이든 결과가 같다
    assert adv.adv_pdf_text(pdf, sections_only=True).rows == adv.adv_pdf_text(pdf).rows


def test_real_pdf_pages_end_to_end():
    text = adv.adv_pdf_text(AKRE_PDF.read_bytes())
    assert text.has_marks and text.notes == []
    assert text.lines[2] == "Primary Business Name: AKRE CAPITAL MANAGEMENT, LLC CRD Number: 109242"
    # 쪽마다 앞쪽 글이 누적돼 있어도 한 번만 나와야 한다
    assert sum(ln.startswith("Discretionary: (a)") for ln in text.lines) == 1
    assert f"securities portfolios? {adv.RADIO_ON} {adv.RADIO_OFF}" in "\n".join(text.lines)

    part = adv.parse_adv_part1(text.rows, crd=109242, notes=text.notes, has_marks=text.has_marks)
    assert (part.filing_type, part.filing_date) == ("Other-Than-Annual Amendment - All Sections", "2026-06-04")
    assert (part.employees, part.employees_investment) == (12, 3)
    assert (part.raum_discretionary_usd, part.raum_total_usd, part.accounts_total) == (11_821_915_481, 11_821_915_481, 218)
    assert [c["raum_usd"] for c in part.client_types][:4] == [38_260_691, 233_426_563, 0, 9_850_965_269]
    assert len(part.item11) == 25 and all(v is False for v in part.item11.values())
    # 잘라 낸 쪽에 없는 부분은 None + 사유
    assert part.sma_borrowings is None and part.owners is None
    assert any("Schedule A" in n for n in part.parse_notes)


class _Client:
    offline = False

    def __init__(self, path: Path | None, cache_dir: Path):
        self.path = path
        self.cache_dir = cache_dir
        self.calls = []

    def get_bytes(self, url, *, refresh=False):
        self.calls.append(url)
        if self.path is None:
            raise SecAccessError(f"SEC에 해당 자료가 없음(404): {url}")
        return FetchedBytes(url=url, fetched_at="2026-11-10T00:00:00+00:00", path=self.path, size=self.path.stat().st_size, content_type=None, from_cache=True)


def test_get_adv_part1_fetches_and_respects_as_of(tmp_path):
    client = _Client(AKRE_PDF, tmp_path)
    part = adv.get_adv_part1(client, 109242)
    assert client.calls == ["https://reports.adviserinfo.sec.gov/reports/ADV/109242/PDF/109242.pdf"]
    assert (part.source_url, part.fetched_at) == (client.calls[0], "2026-11-10T00:00:00+00:00")
    assert part.raum_total_usd == 11_821_915_481

    assert adv.get_adv_part1(client, 109242, as_of="2026-06-04").raum_total_usd == 11_821_915_481
    early = adv.get_adv_part1(client, 109242, as_of="2026-06-03")  # 문서가 기준일 뒤에 제출됨
    assert early.raum_total_usd is None and early.filing_date is None and early.item11 is None
    assert "2026-06-03" in early.parse_notes[0]


def test_get_adv_part1_without_pdf_or_with_other_layout(tmp_path):
    missing = adv.get_adv_part1(_Client(None, tmp_path), 1)
    assert missing.raum_total_usd is None and "404" in missing.parse_notes[0]

    blank = io.BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    writer.write(blank)
    path = tmp_path / "blank.pdf"
    path.write_bytes(blank.getvalue())
    other = adv.get_adv_part1(_Client(path, tmp_path), 109242)
    assert other.raum_total_usd is None and other.item11 is None
    assert any("구조가 예상과 달라" in n for n in other.parse_notes)
    assert adv.saved_adv_part1(_Client(path, tmp_path), 109242) == []  # 읽지 못한 문서는 남기지 않는다


def test_read_filings_are_kept_by_filing_date_for_later_comparison(tmp_path, akre, monkeypatch):
    client = _Client(AKRE_PDF, tmp_path)
    assert adv.saved_adv_part1(client, 109242) == []
    current = adv.get_adv_part1(client, 109242, as_of="2026-01-01")  # 기준일 때문에 값은 못 써도 읽은 결과는 남는다
    assert current.raum_total_usd is None
    assert [p.filing_date for p in adv.saved_adv_part1(client, 109242)] == ["2026-06-04"]
    monkeypatch.setattr(adv, "adv_pdf_text", None)  # 같은 원문은 다시 읽지 않고 남겨 둔 결과를 쓴다
    assert adv.get_adv_part1(client, 109242).raum_total_usd == 11_821_915_481

    # 이전 제출분을 받아 둔 적이 있으면(여기서는 명단을 바꾼 사본을 직접 넣는다) 두 시점의 명단을 비교할 수 있다
    older = adv.adv_part1_from_dict({**asdict(akre), "filing_date": "2025-04-28", "owners": [asdict(o) for o in akre.owners[:-1]]})
    path = tmp_path / "adv_part1" / "109242" / "2025-04-28.json"
    path.write_text(json.dumps({"parser": 0, "part": asdict(older)}, ensure_ascii=False), encoding="utf-8")
    saved = adv.saved_adv_part1(client, 109242)
    assert [p.filing_date for p in saved] == ["2025-04-28", "2026-06-04"]
    assert saved[0] == older and isinstance(saved[0].owners[0], adv.AdvOwner)
    diff = adv.diff_owners(saved[0].owners, akre.owners)
    assert [o.name for o in diff["added"]] == ["THE MILLETTE FAMILY TRUST"] and diff["removed"] == [] and diff["changed"] == []
