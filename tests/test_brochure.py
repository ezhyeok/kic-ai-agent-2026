"""Form ADV Part 2A·2B 브로셔: 실제 브로셔를 줄인 글 표본 읽기, 시점 규칙, 1년 전 판 비교, 월간 묶음(ZIP) 범위 읽기."""

import io
import json
import zipfile
from pathlib import Path

import httpx

from diligent import brochure
from diligent.sec_client import SecClient
from diligent.sources import FixtureSource

FX = Path(__file__).parent / "fixtures"
BR = FX / "brochure"


def _sample(name):
    rec = json.loads((BR / name).read_text())
    return brochure.parse_document(rec["pages"], name="sample", source_url=rec["source_url"])


# ---------------------------------------------------------------- 실제 브로셔 표본
def test_akre_brochure_sample_items_and_part2b_people():
    d = _sample("akre_109242_2026-03-31.json")
    assert d.brochure_date == "2026-03-30" and d.has_part2a and d.has_part2b and not d.part2b_on_request
    assert d.material_changes == ("Since the Adviser’s last annual update of the brochure, which was filed on March 28, 2025, the Adviser "
                                  "has made routine updates and clarifying changes to the brochure.")  # 목차 줄이 아니라 본문
    assert {k: d.aum[k] for k in ("as_of", "total_usd", "discretionary_usd")} == {"as_of": "2025-12-31", "total_usd": 11_800_000_000,
                                                                               "discretionary_usd": None}
    assert d.strategy.startswith("The Adviser utilizes a variety of methods and strategies")
    assert [(p.name, p.title, p.year_of_birth, p.joined_year) for p in d.people] == [
        ("John Neff", "Chief Executive Officer and Chief Investment Officer", 1971, 2009),
        ("Charles T. Akre, Jr", "Chairman and Managing Member", 1942, 1989)]  # 두 줄로 나뉜 직함을 잇는다
    assert d.notes == []


def test_dodge_brochure_sample_named_headings_split_year_and_no_part2b():
    d = _sample("dodge_104596_2026-04-17.json")
    assert d.brochure_date == "2026-04-17"
    assert d.material_changes.startswith("None of the changes in this Brochure since the annual update to the Brochure, dated March 31, "
                                         "2026, are believed by us to be material.")
    # 'December 31, 202 5' 처럼 PDF 글에서 갈라진 연도, 일임·비일임 두 금액
    assert {k: d.aum[k] for k in ("as_of", "discretionary_usd", "non_discretionary_usd", "total_usd")} == {
        "as_of": "2025-12-31", "discretionary_usd": 465_578_143_930, "non_discretionary_usd": 984_899_132,
        "total_usd": 465_578_143_930 + 984_899_132}
    assert d.people == [] and not d.has_part2b and d.part2b_on_request
    assert any("Part 2B" in n and "요청하면 제공" in n for n in d.notes)
    assert d.strategy and "investment" in d.strategy.lower()


def test_dates_names_and_similarity_helpers():
    assert brochure.parse_date("As of December 31, 202 5, Dodge") == "2025-12-31"
    assert brochure.parse_date("no date here") is None
    assert brochure.name_key("Charles  T. Akre, Jr.") == brochure.name_key("CHARLES AKRE") == "CHARLES AKRE"
    assert brochure.strategy_similarity("We buy compounders and hold.", "We buy compounders and hold.") == 1.0
    assert brochure.strategy_similarity("a b c d", None) is None
    ch = brochure.compare_people([brochure.Person("John Neff")], [brochure.Person("John Neff"), brochure.Person("Chris Cerrone")])
    assert ch == {"added": [], "removed": ["Chris Cerrone"], "unchanged": ["John Neff"]}
    assert brochure.parse_aum("As of June 30, 2026, we managed $1,234,567 in client assets.")["total_usd"] == 1_234_567
    assert brochure.excerpt("Short.") == "Short." and brochure.excerpt("A" * 50 + ". " + "B" * 50, 60).endswith("…")


def test_archive_file_list_from_official_metadata_sample():
    files = brochure.archive_files(json.loads((BR / "foia_meta_advBrochures.json").read_text()))
    march = [f for f in files if (f.year, f.month) == (2026, 3)]
    assert sorted(f.name for f in march) == ["ADV_Brochures_2026_March_1_of_2.zip", "ADV_Brochures_2026_March_2_of_2.zip"]
    assert march[0].url.startswith("https://reports.adviserinfo.sec.gov/reports/foia/advBrochures/2026/ADV_Brochures_2026_March_")
    assert all(f.size > 0 for f in files) and (files[0].year, files[0].month) >= (2026, 10)


# ---------------------------------------------------------------- 시점 규칙·1년 전 비교(가상 데이터)
def test_fixture_brochure_current_point_in_time_and_year_ago_comparison():
    src = FixtureSource(FX / "dev_manager")
    b = src.get_brochure(999001)
    assert b.point_in_time and b.main.filed_date == "2026-03-28" and b.main.brochure_date == "2026-03-28"
    assert [p.name for p in b.key_personnel] == ["Alex A. Sample", "Casey C. Sample"]
    assert b.previous.filed_date == "2025-03-27" and len(b.previous.people) == 3
    assert b.personnel_changes == {"compared_with": "2025-03-27", "added": [], "removed": ["Riley D. Sample"],
                                   "unchanged": ["Alex A. Sample", "Casey C. Sample"]}
    assert b.strategy_similarity == 1.0 and b.parse_notes == []
    assert b.main.aum["total_usd"] == 2_650_000_000 and b.previous.aum["total_usd"] == 2_445_000_000
    # 기준일이 지금 판보다 앞서면 그때 공개돼 있던 판(2025-03-27 제출)을 쓰고, 그 1년 전 판은 자료에 없다
    past = src.get_brochure(999001, "2025-12-31")
    assert past.point_in_time and past.main.filed_date == "2025-03-27" and past.previous is None
    assert any("기준일(2025-12-31) 뒤에 제출된 것은 쓰지 않고" in n for n in past.parse_notes)
    assert any("1년 전(2024-03-27)" in n for n in past.parse_notes)
    too_early = src.get_brochure(999001, "2024-06-30")
    assert not too_early.point_in_time and too_early.documents == [] and any("찾지 못함" in n for n in too_early.parse_notes)
    assert src.get_brochure(123) is None


def test_facts_shape_for_evidence():
    src = FixtureSource(FX / "dev_manager")
    b = src.get_brochure(999001)
    data, display = brochure.facts(b, 999001)
    assert data["key_person_departures"] == 1 and data["personnel_changes"]["removed"] == ["Riley D. Sample"]
    assert data["key_personnel"][0] == {"name": "Alex A. Sample", "title": "Chief Investment Officer", "year_of_birth": 1968, "joined_year": 2009}
    assert data["aum"] == {"as_of": "2025-12-31", "total_usd": 2_650_000_000, "discretionary_usd": 2_600_000_000, "non_discretionary_usd": 50_000_000}
    assert data["previous"]["key_personnel"] == ["Alex A. Sample", "Riley D. Sample", "Casey C. Sample"]
    assert data["material_changes"].startswith("Since our last annual update") and data["part2b_included"] is True
    assert set(display) == {"material_changes_full", "strategy_excerpt", "aum_sentence", "people", "documents", "previous", "listed"}
    assert "Alex joined the firm in 2009" in display["people"][0]["experience"]  # Part 2B Item 2 본문(화면용)
    empty, _ = brochure.facts(None, 5)
    assert empty["documents"] == [] and empty["key_person_departures"] is None and empty["notes"]
    assert brochure.evidence_url(None, 5) == "https://adviserinfo.sec.gov/firm/summary/5"


# ---------------------------------------------------------------- 월간 묶음(ZIP)을 범위 요청으로 읽기(모의 서버)
def _pdf(lines: list[str]) -> bytes:
    """글줄이 든 한 쪽짜리 PDF(시험용). 줄마다 아래로 내려 쓴다."""
    def esc(s):
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    body = "BT /F1 10 Tf 50 760 Td 12 TL " + " ".join(f"({esc(t)}) Tj T*" for t in lines) + " ET"
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>\nstream\n" % len(body) + body.encode("latin-1") + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offs = bytearray(b"%PDF-1.4\n"), []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % o for o in offs)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return bytes(out)


def _zip(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in members.items():
            z.writestr(name, data)
    return buf.getvalue()


def _brochure_pdf(date: str, people: list[str], aum: str) -> bytes:
    lines = ["TEST ADVISERS LLC", date, "Item 2 Material Changes", f"Annual update. {people[-1]} joined the team.",
             "Item 4 Advisory Business", f"As of December 31, 2025, we managed approximately ${aum} billion of client assets under management.",
             "Item 8 Methods of Analysis, Investment Strategies and Risk of Loss", "We buy quality companies and hold them for years.",
             "Item 9 Disciplinary Information", "None."]
    for p in people:
        lines += ["Brochure Supplement", p, f"This brochure supplement provides information about {p} that supplements the brochure.",
                  "Item 2 Educational Background and Business Experience", f"{p} (YOB 1970)", "Portfolio Manager",
                  f"{p.split()[0]} joined the firm in 2010.", "Item 3 Disciplinary Information", "None."]
    return _pdf(lines)


def test_get_brochure_reads_only_needed_parts_of_monthly_archives(tmp_path):
    crd = 999
    mapping = "FirmName,SECNumber,CRDNumber,FilingID,BrochureName,BrochureID,BrochureVersion,DateFiled,PDFFileName\n"
    z26 = _zip({f"{crd}_10_2_20260330.pdf": _brochure_pdf("March 30, 2026", ["Ann Lee"], "2.0"),
                "777_5_1_20260330.pdf": b"%PDF-1.4 other firm",
                "ADV_Brochure_Mapping_20260301_20260331.csv": (mapping + f'"TEST ADVISERS LLC","801-1",{crd},1,"TEST BROCHURE",10,2,'
                                                               f'"03/30/2026","{crd}_10_2_20260330.pdf"\n').encode()})
    z25 = _zip({f"{crd}_10_1_20250328.pdf": _brochure_pdf("March 28, 2025", ["Ann Lee", "Bob Kim"], "1.5"),
                "ADV_Brochure_Mapping_20250301_20250331.csv": (mapping + f'"TEST ADVISERS LLC","801-1",{crd},1,"TEST BROCHURE",10,1,'
                                                               f'"03/28/2025","{crd}_10_1_20250328.pdf"\n').encode()})
    blobs = {"ADV_Brochures_2026_March.zip": z26, "ADV_Brochures_2025_March.zip": z25}
    meta = {"advBrochures": {"2026": {"files": [{"displayName": "March", "fileName": "ADV_Brochures_2026_March.zip", "size": len(z26)}]},
                             "2025": {"files": [{"displayName": "March", "fileName": "ADV_Brochures_2025_March.zip", "size": len(z25)}]}}}
    detail = {"hits": {"hits": [{"_source": {"iacontent": json.dumps({
        "basicInformation": {"firmName": "TEST ADVISERS LLC"},
        "brochures": {"part2ExemptFlag": "N", "brochuredetails": [
            {"brochureVersionID": 4242, "brochureName": "TEST BROCHURE", "dateSubmitted": "3/30/2026"}]}})}}]}}
    seen = []

    def handler(request):
        url = str(request.url)
        seen.append((url.rsplit("/", 1)[-1], request.headers.get("range")))
        if "api.adviserinfo.sec.gov" in url:
            return httpx.Response(200, json=detail)
        if url.endswith("reports_metadata.json"):
            return httpx.Response(200, json=meta)
        blob = blobs[url.rsplit("/", 1)[-1]]
        a, b = map(int, request.headers["range"].removeprefix("bytes=").split("-"))
        part = blob[a: b + 1]
        return httpx.Response(206, content=part, headers={"content-range": f"bytes {a}-{a + len(part) - 1}/{len(blob)}"})

    c = SecClient(user_agent="test", cache_dir=tmp_path / "cache", offline=False, min_interval=0)
    c._http = httpx.Client(transport=httpx.MockTransport(handler))
    b = brochure.get_brochure(c, crd)
    assert (b.firm_name, b.point_in_time, b.main.name, b.main.filed_date) == ("TEST ADVISERS LLC", True, "TEST BROCHURE", "2026-03-30")
    assert b.main.source_url.endswith("ADV_Brochures_2026_March.zip#999_10_2_20260330.pdf")
    assert b.main.public_url.endswith("BRCHR_VRSN_ID=4242")  # 사람이 여는 IAPD 링크는 남기되 원문은 월간 묶음에서 읽는다
    assert b.main.aum["total_usd"] == 2_000_000_000 and b.main.material_changes.startswith("Annual update.")
    assert [(p.name, p.title, p.year_of_birth, p.joined_year) for p in b.key_personnel] == [("Ann Lee", "Portfolio Manager", 1970, 2010)]
    assert b.personnel_changes == {"compared_with": "2025-03-28", "added": [], "removed": ["Bob Kim"], "unchanged": ["Ann Lee"]}
    assert b.previous.aum["total_usd"] == 1_500_000_000 and b.strategy_similarity == 1.0
    zips = [r for name, r in seen if name.endswith(".zip")]
    assert zips and all(r and r.startswith("bytes=") for r in zips)  # 묶음은 범위 요청으로만 읽는다
    n = len(seen)
    again = brochure.get_brochure(c, crd)  # 캐시(원문 조각·읽은 결과)만으로 다시 만든다
    assert len(seen) == n and again.personnel_changes == b.personnel_changes
    offline = SecClient(user_agent="test", cache_dir=tmp_path / "cache", offline=True)
    assert brochure.get_brochure(offline, crd).main.filed_date == "2026-03-30"
    # 기준일이 지금 판보다 앞서고 월간 자료에 그 전 판이 있으면 그 판을 쓴다
    past = brochure.get_brochure(c, crd, "2025-12-31")
    assert past.main.filed_date == "2025-03-28" and [p.name for p in past.key_personnel] == ["Ann Lee", "Bob Kim"]
