"""13F 표지(primary_doc.xml) 해석 — 실제 공시 표본으로 항목 이름을 확인한다."""

from test_edgar_support import (AKRE_2021_RESTATEMENT, AKRE_2024_MISLABELLED, AKRE_2024_ORIGINAL, ARCHIVES,
                                BRK_NEW_HOLDINGS, BRK_ORIGINAL, PERSHING_NOTICE, FileClient, filing)

from diligent.edgar import CoverPage, Filing13F, get_cover_page, parse_cover_page
from diligent.sources import SecSource


def cover(accession: str) -> CoverPage:
    c = get_cover_page(FileClient(), filing(accession))
    assert c is not None
    return c


def test_original_with_confidential_omission():
    c = cover(BRK_ORIGINAL)
    assert c.report_type == "13F HOLDINGS REPORT"
    assert c.submission_type == "13F-HR"
    assert c.is_amendment is False and c.amendment_no is None and c.amendment_type == ""
    assert c.confidential_omitted is True
    assert c.other_managers_count == 14
    assert c.table_entry_total == 110
    assert c.table_value_total == 258_701_144_516
    assert c.schema_version == "X0202"
    assert c.period == "2025-03-31"
    # 출처 정보는 요청한 공시에서 채운다
    assert c.accession == BRK_ORIGINAL
    assert c.source_url == f"{ARCHIVES}1067983/000095012325005701/primary_doc.xml"
    assert c.fetched_at


def test_new_holdings_amendment():
    c = cover(BRK_NEW_HOLDINGS)
    assert c.submission_type == "13F-HR/A"
    assert c.is_amendment is True and c.amendment_no == 1
    assert c.amendment_type == "NEW HOLDINGS"
    assert c.confidential_omitted is False
    assert c.other_managers_count == 2
    assert (c.table_entry_total, c.table_value_total) == (4, 1_106_550_356)
    assert c.conf_denied_expired is True
    assert c.date_denied_expired == "2025-08-14"
    assert c.reason_non_confidential == "Confidential Treatment Expired"


def test_pre_2023_restatement_has_no_schema_version_or_confidential_flag():
    c = cover(AKRE_2021_RESTATEMENT)
    assert c.amendment_type == "RESTATEMENT" and c.is_amendment is True and c.amendment_no == 1
    assert c.schema_version == ""  # 2023년 이전 양식에는 schemaVersion 이 없다
    assert c.confidential_omitted is None  # 항목 자체가 없다
    assert (c.table_entry_total, c.table_value_total) == (24, 14_686_334)  # 표지 금액은 적힌 그대로(천 달러)
    assert c.period == "2021-03-31"


def test_confidential_flag_is_optional_in_current_schema():
    # 최신 양식(X0202)에서도 표시하지 않은 운용사의 표지에는 isConfidentialOmitted 가 아예 없다
    for acc in (AKRE_2024_ORIGINAL, AKRE_2024_MISLABELLED):
        c = cover(acc)
        assert c.schema_version == "X0202" and c.confidential_omitted is None


def test_notice_has_no_table_totals():
    c = cover(PERSHING_NOTICE)
    assert c.report_type == "13F NOTICE" and c.submission_type == "13F-NT"
    assert c.table_entry_total is None and c.table_value_total is None


def test_missing_cover_returns_none():
    absent = Filing13F(cik=1, form="13F-HR", accession="0000000001-26-000001", filing_date="2026-05-14",
                       period="2026-03-31")
    assert get_cover_page(FileClient(), absent) is None


def test_source_method_matches_module_function():
    assert SecSource(client=FileClient()).get_cover_page(filing(BRK_ORIGINAL)) == cover(BRK_ORIGINAL)


def test_parse_is_namespace_agnostic_and_tolerates_missing_fields():
    xml = """<?xml version="1.0"?>
    <t:edgarSubmission xmlns:t="http://www.sec.gov/edgar/thirteenffiler">
      <t:headerData><t:submissionType>13F-HR/A</t:submissionType></t:headerData>
      <t:formData>
        <t:coverPage>
          <t:reportCalendarOrQuarter>12-31-2025</t:reportCalendarOrQuarter>
          <t:amendmentInfo><t:amendmentType> restatement </t:amendmentType></t:amendmentInfo>
          <t:reportType>13F COMBINATION REPORT</t:reportType>
        </t:coverPage>
        <t:summaryPage><t:tableValueTotal>1,234</t:tableValueTotal></t:summaryPage>
      </t:formData>
    </t:edgarSubmission>"""
    c = parse_cover_page(xml)
    assert c.report_type == "13F COMBINATION REPORT"
    assert c.amendment_type == "RESTATEMENT"
    assert c.is_amendment is True  # isAmendment 가 빠져도 정정 유형·제출 유형으로 판단
    assert c.amendment_no is None and c.table_entry_total is None and c.other_managers_count is None
    assert c.table_value_total == 1234
    assert c.period == "2025-12-31"
