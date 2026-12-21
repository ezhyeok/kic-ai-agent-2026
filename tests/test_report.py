"""점검 메모(Word)·표(Excel) 내보내기.

저장된 실행 문서로 만든 파일에 절이 다 있고, 코드값·내부 필드 이름·원자료 표기가 없고, 표의 숫자·날짜는 값 그대로인지 본다.
예전 형식의 시연용 실행(한 줄 결론·가정 이름 없음), 새 형식의 가상 실행, 끝나지 않은 실행을 모두 다룬다.
"""

import copy
import io
import json
import re
import shutil
import subprocess
import zipfile
from datetime import date, datetime
from pathlib import Path

import pytest
from docx import Document
from fastapi.testclient import TestClient
from openpyxl import load_workbook

import diligent.server as server
from diligent import labels as L
from diligent import report

ROOT = Path(__file__).resolve().parent.parent
DEMO_SEC = ROOT / "tests" / "fixtures" / "old_runs" / "20261110-111535-5208ab.json"  # SEC 실데이터 실행(예전 형식)
DEMO_SYN = ROOT / "tests" / "fixtures" / "old_runs" / "20261110-095440-b85908.json"  # 개발용 가상 데이터 실행(예전 형식)

# 문서에 나오면 안 되는 것: 코드값, 내부 필드·지표 이름, snake_case 이름, 원자료 표기
_TOKENS = sorted(set(L.CODE_WORDS) | set(L.KEY_WORDS) | set(L.METRICS) | set(L.REASONING_FLAGS)
                 | {"must", "should", "catch_all", "NOT_REVIEWED", "REINSTATE"}, key=len, reverse=True)
_CODE_RE = re.compile(r"(?<![A-Za-z0-9_])(" + "|".join(map(re.escape, _TOKENS)) + r")(?![A-Za-z0-9_])")
_SNAKE_RE = re.compile(r"(?<![A-Za-z0-9/.])[A-Za-z]+(?:_[A-Za-z0-9]+)+(?![A-Za-z0-9])")
_RAW_RE = re.compile(r"\b(?:null|None|undefined|NaN|true|false)\b|[{}]|fixture://")


def leaks(text: str) -> list[str]:
    text = re.sub(r"https?://\S+", " ", text)  # 출처 주소는 원문 그대로 둔다
    return sorted({m.group(0) for rx in (_CODE_RE, _SNAKE_RE, _RAW_RE) for m in rx.finditer(text)})


def docx_text(body: bytes) -> str:
    z = zipfile.ZipFile(io.BytesIO(body))
    parts = [n for n in z.namelist() if re.match(r"word/(document|header\d*|footer\d*)\.xml$", n)]
    return " ".join(t for n in parts for t in re.findall(r"<w:t(?: [^>]*)?>([^<]*)</w:t>", z.read(n).decode("utf-8")))


def headings(body: bytes) -> list[str]:
    return [p.text for p in Document(io.BytesIO(body)).paragraphs if p.style.name.startswith("Heading")]


def xlsx_strings(wb) -> str:
    return " ".join([ws.title for ws in wb.worksheets]
                    + [c.value for ws in wb.worksheets for row in ws.iter_rows() for c in row if isinstance(c.value, str)])


def sheet_rows(ws) -> list[dict]:
    head = [c.value for c in ws[1]]
    return [dict(zip(head, row)) for row in ws.iter_rows(min_row=2)]


# ---------------------------------------------------------------- 새 형식의 가상 실행(에이전트 글에 내부 표현을 일부러 섞었다)
def synthetic_doc() -> dict:
    evidence = [
        {"id": "E1", "kind": "computed", "title": "담당자가 확정한 가정", "type": "assumptions", "url": None, "fetched_at": None,
         "derived_from": [], "synthetic": True, "data": {"assumptions": [{}, {}, {}, {}]}},
        {"id": "E2", "kind": "filing", "title": "2026-06-30 분기 13F 보유내역", "type": "filing",
         "url": "fixture://dev_manager/0009990001-26-000004", "fetched_at": "2026-11-10T00:00:00+00:00", "derived_from": [],
         "synthetic": True, "data": {"period": "2026-06-30", "filing_date": "2026-08-14"}},
        {"id": "E3", "kind": "computed", "title": "가정 수치 점검", "type": "checks", "url": None, "fetched_at": None,
         "derived_from": ["E2", "E4"], "synthetic": True,
         "data": {"period_old": "2026-03-31", "period_new": "2026-06-30", "checks": []}},
        {"id": "E4", "kind": "adviser", "title": "투자자문사 등록 정보: SAMPLE VALUE PARTNERS LLC", "type": "adviser",
         "url": "https://adviserinfo.sec.gov/firm/summary/999001", "fetched_at": "2026-11-10T01:02:03+00:00",
         "derived_from": [], "synthetic": True, "data": {"name": "SAMPLE VALUE PARTNERS LLC", "crd": 999001}},
    ]
    assumptions = [
        {"id": "A1", "label": "회전율 30% 이하", "statement": "최근 4개 분기 회전율이 30% 이하다.", "metric": "turnover_ttm",
         "operator": "<=", "threshold": 0.3, "threshold_high": None, "importance": 5},
        {"id": "A2", "label": "옵션 미사용", "statement": "13F에 옵션 포지션이 없다.", "metric": "option_rows", "operator": "==",
         "threshold": 0, "threshold_high": None, "importance": 4},
        {"id": "A3", "label": "핵심 운용역 유지", "statement": "핵심 운용역이 바뀌지 않았다.", "metric": "qualitative",
         "operator": "none", "threshold": None, "threshold_high": None, "importance": 5},
        {"id": "A4", "label": "종목 수 40~60개", "statement": "보유 종목 수가 40~60개다.", "metric": "n_equity_positions",
         "operator": "between", "threshold": 40, "threshold_high": 60, "importance": 4},
    ]
    checks = [
        {"assumption_id": "A1", "metric": "turnover_ttm", "operator": "<=", "threshold": 0.3, "threshold_high": None,
         "value": 0.3104, "status": "FAIL", "metric_label": "최근 4개 분기 회전율(보유내역 기반 추정)", "value_text": "31.0%",
         "criterion_text": "30.0% 이하", "evidence_ids": ["E2"]},
        {"assumption_id": "A2", "metric": "option_rows", "operator": "==", "threshold": 0, "threshold_high": None, "value": 1.0,
         "status": "FAIL"},
        {"assumption_id": "A3", "metric": "qualitative", "operator": "none", "threshold": None, "threshold_high": None,
         "value": None, "status": "NOT_MEASURABLE"},
        {"assumption_id": "A4", "metric": "n_equity_positions", "operator": "between", "threshold": 40, "threshold_high": 60,
         "value": 71.0, "status": "FAIL"},
    ]
    brief = {
        "overall": {"recommendation": "REVIEW", "headline": "옵션 포지션과 회전율 이탈로 심층 점검 상정을 권고한다.",
                    "summary": "회전율 30% 이하(A1)가 깨졌고 A2는 WEAKENED가 아니라 BROKEN이다(E3). net_flow_ratio가 낮고 "
                               "magnitude 0.6으로 봤다. 질의서로 확인하고 가이드라인 위반 여부는 수탁 자료로 본다(E2, E3)."},
        "assumption_status": [
            {"assumption_id": "A1", "status": "BROKEN", "summary": "회전율이 31.0%로 기준을 넘었다(E3).", "evidence_ids": ["E3"]},
            {"assumption_id": "A2", "status": "BROKEN", "summary": "옵션 1건이 보고됐다(E2).", "evidence_ids": ["E2"]},
            {"assumption_id": "A3", "status": "UNVERIFIABLE", "summary": "공개 자료로 알 수 없다.", "evidence_ids": []},
            {"assumption_id": "A4", "status": "WEAKENED", "summary": "한 분기만 범위를 벗어났다(E3).", "evidence_ids": ["E3"]},
        ],
        "top_signals": [{
            "signal_id": "S1", "headline": "최근 4개 분기 회전율 31.0%로 기준 초과", "assumption_ids": ["A1"],
            "direction": "CONTRADICTS", "why_it_matters": "장기 보유 가정(A1)의 핵심이다(E3).", "evidence_ids": ["E3"],
            "redteam": "UPHOLD", "redteam_note": "정정 공시가 없어 판정을 유지했다.",
            "review_question": "매수와 매도 가운데 어느 쪽이 회전율을 끌어올렸는가?", "review_evidence_id": "E3"}],
        "discarded": [{"signal_id": "S2", "reason": "공시 형식에 관한 사실이라 무관하다(E2)."}],
        "changes_since_last": [{"assumption_id": "A1", "previous_assumption_id": "A1", "previous": "WEAKENED",
                                "current": "BROKEN", "note": "기준을 넘는 분기가 이어졌다."}],
        "ddq_questions": [
            {"question": "회전율이 높아진 배경을 설명해 주십시오(E3).", "priority": "should", "assumption_id": "A1",
             "signal_id": "S1", "reason": "회전율 30% 이하(A1)의 이탈 배경을 확인한다.", "catch_all": False},
            {"question": "최근 운용역 변동이 있었는지 알려 주십시오.", "priority": "must", "assumption_id": "A3",
             "signal_id": "", "reason": "공개 자료로 확인할 수 없다.", "catch_all": False},
            {"question": "그 밖에 알려 주실 변화가 있으면 알려 주십시오.", "priority": "should", "assumption_id": "",
             "signal_id": "", "reason": "마무리 질문이다.", "catch_all": True},
        ],
    }
    return {
        "result": {
            "run_id": "20261111-090000-abc123", "created_at": "2026-11-11T00:00:00+00:00", "status": "completed",
            "error": None, "source": {"name": "가상 데이터(개발용)", "synthetic": True},
            "input": {"manager": "Sample Value Partners", "thesis": "가상 선정 논리\n(1) 회전율 30% 이하", "as_of": None,
                      "mandate": {"max_position_weight": 0.1, "allow_options": False}},
            "assumptions_source": {"kind": "confirmed", "from_run": "20261110-000000-aaaaaa"},
            "assumptions": assumptions, "checks": checks, "focus": {"cik": 9990001, "crd": 999001,
                                                                    "period_old": "2026-03-31", "period_new": "2026-06-30"},
            "signals": [
                {"id": "S1", "code": "ASSUMPTION_CHECK_FAIL", "title": "가정 기준 이탈", "facts": {"assumption_id": "A1",
                                                                                           "metric": "turnover_ttm"}},
                {"id": "S2", "code": "OTHER_MANAGERS_INCLUDED", "title": "다른 운용사 포함",
                 "facts": {"periods": ["2026-03-31", "2026-06-30"]}},
            ],
            "assessment": {"judgments": [
                {"signal_id": "S1", "assumption_ids": ["A1"], "label": "CONTRADICTS", "magnitude": 0.55, "confidence": 0.7},
                {"signal_id": "S2", "assumption_ids": [], "label": "IRRELEVANT", "magnitude": 0.05, "confidence": 0.8}]},
            "verdicts": {"verdicts": [
                {"signal_id": "S1", "verdict": "UPHOLD", "checks_performed": ["③", "⑧"], "reasoning_flags": ["ANCHORING"],
                 "argument": "유지한다.", "evidence_ids": ["E3"]},
                {"signal_id": "S2", "verdict": "UPHOLD", "checks_performed": ["⑨"], "argument": "버린 판단이 맞다.",
                 "evidence_ids": ["E2"]}]},
            "brief": brief,
            "grounding": {"numbers_checked": 12, "numbers_unmatched": 0, "unmatched": [], "pass": True,
                          "scope": "cited-evidence"},
            "previous_review": {"found": True, "run_id": "20261110-000000-aaaaaa", "reviewed_on": "2026-11-10",
                                "recommendation": "WATCH"},
            "evidence": evidence,
        },
        "events": [],
        "review": {"S1": {"decision": "approve", "memo": "수탁 자료로 확인", "at": "2026-11-11T01:00:00+00:00"}},
    }


# ---------------------------------------------------------------- Word 메모
def test_memo_for_new_format_synthetic_run():
    body, name, fallback, media = report.export(synthetic_doc(), "docx")
    assert media.endswith("wordprocessingml.document") and body[:2] == b"PK"
    assert name == "점검메모_Sample_Value_Partners_2026-11-11.docx"
    assert fallback == "DiliGent_memo_Sample_Value_Partners_2026-11-11.docx"
    assert headings(body) == ["1. 점검 결론", "2. 가정 점검", "가정별 판정 사유", "3. 반대 측 검증을 거쳐 남은 신호", "4. 버린 신호",
                              "5. 지난 점검 대비 변화", "6. 추가 질의", "7. 방법과 한계", "부록 1. 근거 자료", "부록 2. 지표 정의"]
    text = docx_text(body)
    for want in ("위탁운용사 정기 점검 메모", "2026년 1분기 → 2분기", "심층 점검 상정", "20261111-090000-abc123",
                 "개발용 가상 데이터로 실행한 결과입니다", "담당자가 확정한 가정 4개로 점검했습니다",
                 "최근 4개 분기 회전율(보유내역 기반 추정)", "31.0%", "30.0% 이하", "없어야 함", "40~60개",
                 "운용사 답변으로 확인", "반박되지 않음 · 신호 유지", "영향 크기 '중간' 그대로", "기준점 고정", "정정 공시가 있었는가",
                 "승인 · 수탁 자료로 확인", "다른 운용사 포함 보고: 2026년 1·2분기", "버린 판단이 맞음", "약화", "훼손",
                 "[필수]", "[권장]", "[마무리 질문]", "요약 보고서 숫자 12개, 근거와 일치", "13F 보유내역은 운용사가 재량권을 가진 모든 계좌",
                 "45일", "IAPD", "순매도(자금 유출 가능성)", "투자 권유나 투자 자문이 아닙니다", "최종 판단과 결정은 담당자가 합니다",
                 "가상으로 작성", "adviserinfo.sec.gov/firm/summary/999001", "코드 계산 · E2, E4에서 계산", "2026-11-10 10:02"):
        assert want in text, want
    # 에이전트 글에 섞인 내부 표현은 화면과 같은 말로 바뀐다
    assert "'약화'가 아니라 '훼손'이다" in text and "순매매 비율" in text and "영향 크기 '중간'" in text
    assert "추가 질의로 확인하고 가이드라인 이탈 여부" in text and "위반" not in text
    assert "회전율 30% 이하(A1)" not in text and "회전율 30% 이하가 깨졌고" in text      # 이름 뒤 번호는 뺀다
    assert "‘옵션 미사용’은" in text                                                   # 홀로 나온 번호는 가정 이름(조사 맞춤)
    assert leaks(text) == []
    # 질문 순서는 화면과 같다: 필수 → 권장 → 마무리 질문, 보내는 질문에는 내부 번호가 없다
    assert text.index("최근 운용역 변동") < text.index("회전율이 높아진 배경") < text.index("그 밖에 알려 주실")
    assert "설명해 주십시오(E3)" not in text


def test_memo_for_old_demo_runs():
    for path in (DEMO_SEC, DEMO_SYN):
        doc = json.loads(path.read_text(encoding="utf-8"))
        body, *_ = report.export(doc, "docx")
        text = docx_text(body)
        assert {"1. 점검 결론", "2. 가정 점검", "3. 반대 측 검증을 거쳐 남은 신호", "4. 버린 신호", "5. 추가 질의",
                "6. 방법과 한계", "부록 1. 근거 자료"} <= set(headings(body))
        assert "심층 점검 상정" in text and "투자 권유나 투자 자문이 아닙니다" in text
        assert "질의서" not in text and "magnitude" not in text and "위반" not in text
        assert leaks(text) == [], path.name
    text = docx_text(report.export(json.loads(DEMO_SEC.read_text(encoding="utf-8")), "docx")[0])
    # 한 줄 결론이 없던 실행: 요약의 첫 문장이 결론 자리에 오고, 예전 지표는 서버와 같은 이름으로
    assert "선정 논리의 핵심이 흔들리고 있다." in text and "분기 회전율(연환산)" in text
    assert "요약 보고서 숫자 38개, 근거와 일치" in text and "2026년 1분기 → 2분기" in text


def test_memo_for_unfinished_run_without_brief():
    doc = synthetic_doc()
    doc["result"].update(status="failed", brief=None, grounding=None, error="RuntimeError: boom")
    body, *_ = report.export(doc, "docx")
    text = docx_text(body)
    assert "끝까지 진행되지 않았습니다" in text and "요약 보고서가 만들어지지 않아 권고가 없습니다" in text
    assert "수치 대조 기록이 없습니다" in text and leaks(text) == []


def test_minimal_old_document_does_not_break():
    doc = {"result": {"run_id": "r1", "created_at": "2026-11-10T00:00:00+00:00", "status": "completed",
                      "input": {"manager": "M", "as_of": None}, "source": {"synthetic": True},
                      "brief": {"overall": {"recommendation": "WATCH"}}}, "events": []}
    for kind in ("docx", "xlsx"):
        body, name, *_ = report.export(doc, kind)
        assert body[:2] == b"PK" and name.endswith(f"_M_2026-11-10.{kind}")
    assert "관찰대상 편입 검토" in docx_text(report.export(doc, "docx")[0])


# ---------------------------------------------------------------- Excel 표
def test_workbook_types_formats_and_sheets():
    body, name, _, media = report.export(synthetic_doc(), "xlsx")
    assert media.endswith("spreadsheetml.sheet") and name == "점검표_Sample_Value_Partners_2026-11-11.xlsx"
    wb = load_workbook(io.BytesIO(body))
    assert wb.sheetnames == ["요약", "가정 점검", "신호", "추가 질의", "근거"]
    assert all(ws.freeze_panes for ws in wb.worksheets)
    assert all(wb[n].auto_filter.ref for n in ("가정 점검", "신호", "추가 질의", "근거"))
    assert leaks(xlsx_strings(wb)) == []

    summary = {r["항목"].value: r["내용"] for r in sheet_rows(wb["요약"])}
    assert summary["권고"].value == "심층 점검 상정" and summary["가정 수"].value == 4
    assert isinstance(summary["점검 실행(한국 시각)"].value, datetime) and summary["점검 실행(한국 시각)"].value.hour == 9
    assert isinstance(summary["앞 분기말"].value, (datetime, date)) and summary["앞 분기말"].number_format == "yyyy-mm-dd"
    assert summary["요약 보고서 숫자(대조한 수)"].value == 12 and summary["최종 판정: 훼손"].value == 2

    rows = {r["번호"].value: r for r in sheet_rows(wb["가정 점검"])}
    a1, a2, a3, a4 = rows["A1"], rows["A2"], rows["A3"], rows["A4"]
    assert isinstance(a1["측정값"].value, float) and a1["측정값"].value == pytest.approx(0.3104)
    assert a1["측정값"].number_format == "0.0%" and a1["기준값"].value == pytest.approx(0.3)
    assert a2["측정값"].value == 1 and a2["측정값"].number_format == '#,##0"건"' and a2["기준"].value == "없어야 함"
    assert a4["기준값"].value == 40 and a4["기준 상한"].value == 60 and a4["측정값"].number_format == '#,##0"개"'
    assert a3["측정값"].value is None and a3["수치 점검"].value == "공시로 측정 불가" and a3["최종 판정"].value == "확인 불가"
    assert a1["지표"].value == "최근 4개 분기 회전율(보유내역 기반 추정)" and a1["중요도(1~5)"].value == 5

    sig = sheet_rows(wb["신호"])
    assert [r["구분"].value for r in sig] == ["남은 신호", "버린 신호"] and sig[0]["순위"].value == 1
    assert sig[0]["담당자 검토"].value == "승인" and sig[1]["반대 측 판정"].value == "버린 판단이 맞음"

    qs = sheet_rows(wb["추가 질의"])
    assert [r["번호"].value for r in qs] == [1, 2, 3] and [r["우선순위"].value for r in qs] == ["필수", "권장", "마무리 질문"]

    ev = {r["번호"].value: r for r in sheet_rows(wb["근거"])}
    assert isinstance(ev["E4"]["수집 시각(한국)"].value, datetime) and ev["E4"]["수집 시각(한국)"].value.hour == 10
    assert ev["E4"]["출처 주소"].hyperlink.target == "https://adviserinfo.sec.gov/firm/summary/999001"
    assert ev["E2"]["출처"].value == "개발용 가상 데이터" and ev["E2"]["출처 주소"].value is None
    assert ev["E3"]["계산에 쓴 근거"].value == "E2, E4"


def test_workbook_for_demo_run_has_numeric_values():
    wb = load_workbook(io.BytesIO(report.export(json.loads(DEMO_SEC.read_text(encoding="utf-8")), "xlsx")[0]))
    rows = {r["번호"].value: r for r in sheet_rows(wb["가정 점검"])}
    assert rows["A2"]["측정값"].value == pytest.approx(0.2001) and rows["A2"]["측정값"].number_format == "0.00%"  # 기준과 붙어 한 자리 더
    assert rows["A4"]["측정값"].value == pytest.approx(-0.1651) and rows["A4"]["측정값"].number_format.startswith("+0.0%")
    assert rows["A1"]["측정값"].value == 19 and rows["A7"]["측정값"].number_format == '"해당 있음";"해당 있음";"해당 없음"'
    assert leaks(xlsx_strings(wb)) == []


# ---------------------------------------------------------------- 내려받기 API
@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "RUNS", tmp_path)
    monkeypatch.setattr(server, "DEMO_RUNS", tmp_path / "none")
    monkeypatch.delenv("DILIGENT_PUBLIC_PORT", raising=False)
    doc = synthetic_doc()
    (tmp_path / "20261111-090000-abc123.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return TestClient(server.app)


def test_export_endpoints(client, monkeypatch):
    r = client.get("/api/runs/20261111-090000-abc123/export.docx")
    assert r.status_code == 200 and r.content[:2] == b"PK"
    assert r.headers["content-type"] == report.MEDIA_TYPES["docx"]
    assert r.headers["cache-control"] == "no-store"
    cd = r.headers["content-disposition"]
    assert cd.startswith('attachment; filename="DiliGent_memo_Sample_Value_Partners_2026-11-11.docx"')
    assert "filename*=UTF-8''%EC%A0%90%EA%B2%80%EB%A9%94%EB%AA%A8_Sample_Value_Partners_2026-11-11.docx" in cd
    r = client.get("/api/runs/20261111-090000-abc123/export.xlsx")
    assert r.status_code == 200 and r.headers["content-type"] == report.MEDIA_TYPES["xlsx"]
    assert "%EC%A0%90%EA%B2%80%ED%91%9C_" in r.headers["content-disposition"]
    assert client.get("/api/runs/nope/export.docx").status_code == 404
    monkeypatch.setitem(server.ACTIVE, "busy-run", object())
    r = client.get("/api/runs/busy-run/export.xlsx")
    assert r.status_code == 409 and "진행 중" in r.json()["detail"]


def test_export_endpoint_respects_origin_gate(client, monkeypatch):
    monkeypatch.setenv("DILIGENT_PUBLIC_PORT", "80")  # TestClient 는 80번 포트로 들어온 것으로 보인다
    monkeypatch.setenv("DILIGENT_ORIGIN_SECRET", "s" * 40)
    assert client.get("/api/runs/20261111-090000-abc123/export.docx").status_code == 403
    r = client.get("/api/runs/20261111-090000-abc123/export.docx", headers={"x-origin-secret": "s" * 40})
    assert r.status_code == 200


def test_content_disposition_and_filenames():
    doc = copy.deepcopy(synthetic_doc())
    doc["result"]["input"]["manager"] = '샘플 밸류/파트너스: "가상"'
    name, fallback = report.export_filename(doc, "docx")
    assert name == "점검메모_샘플_밸류파트너스_가상_2026-11-11.docx" and fallback == "DiliGent_memo_2026-11-11.docx"
    cd = report.content_disposition(name, fallback)
    assert cd.startswith('attachment; filename="DiliGent_memo_2026-11-11.docx"; filename*=UTF-8\'\'') and " " not in cd.split("''")[1]


# ---------------------------------------------------------------- 화면과 같은 말(node 가 있으면 labels.js·rich.js·format.js 와 대조)
NODE = shutil.which("node")
WEB = ROOT / "web" / "assets" / "js"


@pytest.mark.skipif(not NODE or not (WEB / "labels.js").exists(), reason="node 또는 web 화면이 없음")
def test_labels_plain_and_measure_texts_match_the_ui():
    samples = [
        "최신 13F(2026-06-30)를 보면 옵션 금지 가이드라인을 형식상 위반했다(E7). 질의서 답변을 받은 뒤 정한다.",
        "두 분기 연속 공시된 행동 변화다. magnitude 0.6→0.3으로 낮췄고 confidence 0.8이다.",
        "A3는 HOLDS(유지)이고 WEAKENED로 바뀌었다. direction은 UNCERTAIN이다. net_flow_ratio가 -16%다.",
        "레드팀은 UPHOLD 판정을 냈고 compare_quarters를 다시 불렀다. notice_filing 은 없음. REINSTATE 도 봤다.",
        "CIK 1112520 13F 분기 목록 (as_of 현재), turnover_ttm 과 OTHER_MANAGERS_INCLUDED, `max_position_weight`",
    ]
    cases = [
        {"metric": "max_position_weight", "operator": "<=", "threshold": 0.2, "value": 0.2001},
        {"metric": "option_rows", "operator": "==", "threshold": 0, "value": 1},
        {"metric": "adv_sma_borrowings", "operator": "==", "threshold": 0, "value": 1},
        {"metric": "n_equity_positions", "operator": "between", "threshold": 15, "threshold_high": 25, "value": 18},
        {"metric": "raum_change_pct", "operator": ">=", "threshold": -0.2, "value": -0.0274},
        {"metric": "sec_registered", "operator": "==", "threshold": 1, "value": 1},
        {"metric": "filing_days_late", "operator": "<=", "threshold": 0, "value": 3},
        {"metric": "holding_age_quarters", "operator": ">=", "threshold": 8, "value": 10.25},
    ]
    names = ["RECOMMENDATION", "ASSUMPTION_STATUS", "CHECK_STATUS", "DIRECTION", "REDTEAM", "REDTEAM_CHECKS", "DISCARD_VERDICT",
             "REASONING_FLAGS", "DDQ_PRIORITY", "RUN_STATUS", "METRICS", "OPERATORS", "MANDATE_RULES", "EVIDENCE_TYPES", "TOOLS",
             "SIGNAL_CODES", "FIELD_WORDS", "FUND_WORDING"]
    script = f"""
      const L = await import({json.dumps((WEB / 'labels.js').as_uri())});
      const R = await import({json.dumps((WEB / 'rich.js').as_uri())});
      const F = await import({json.dumps((WEB / 'format.js').as_uri())});
      const tables = Object.fromEntries({json.dumps(names)}.map(n => [n, L[n]]));
      const plain = {json.dumps(samples, ensure_ascii=False)}.map(R.plain);
      const measure = {json.dumps(cases)}.map(c => F.measureTexts(c, c.value));
      console.log(JSON.stringify({{ tables, plain, measure }}));"""
    out = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
    js = json.loads(out.stdout)
    for n in names:
        py = getattr(L, n)
        if n == "RECOMMENDATION":  # memo(문서용 실무 단계 이름)는 파이썬에만 있다
            py = {k: {kk: vv for kk, vv in v.items() if kk != "memo"} for k, v in py.items()}
        diff = sorted(k for k in set(py) | set(js["tables"][n]) if py.get(k) != js["tables"][n].get(k))
        assert not diff, f"labels.js 의 {n} 가 diligent/labels.py 와 다릅니다(같이 고치십시오): {diff}"
    assert [L.plain(s) for s in samples] == js["plain"]
    for c, m in zip(cases, js["measure"]):
        t = L.measure_texts(c, c["value"])
        assert (t["value"], t["criterion"], t["precise"]) == (m["value"], m["criterion"], m["precise"]), c


# ---------------------------------------------------------------- 펀드 모드: 구성 변화와 기여 종목(화면 요약 보고서의 같은 구획)
DEMO_QQQ = ROOT / "demo_runs" / "20261111-133800-191903.json"   # 구성 변화 구획이 있는 펀드 실행(Invesco QQQ)
DEMO_VOO = ROOT / "demo_runs" / "20261111-134602-c8d215.json"   # 같은 구획(Vanguard 500 Index Fund, 티커 없는 종목 포함)
DEMO_ARKK = ROOT / "demo_runs" / "20261111-101253-a8f689.json"  # 구성 변화 구획이 생기기 전의 펀드 실행
_needs_fund_demo = pytest.mark.skipif(not (DEMO_QQQ.exists() and DEMO_VOO.exists()), reason="펀드 시연 실행이 없음")


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


@_needs_fund_demo
@pytest.mark.parametrize("path, want", [
    (DEMO_QQQ, ["새로 편입된 종목 8개", "Sandisk", "SNDK", "1.46%", "편출된 종목 7개", "Insmed", "0.20%",
                "비중이 가장 크게 늘어난 종목", "Micron Technology", "+3.49%p", "비중이 가장 크게 줄어든 종목", "−1.29%p",
                "보유 주식 수 변화", "이번 분기 수익률에 가장 크게 더한 종목", "+5.20%p", "+241.7%",
                "이번 분기 수익률에서 가장 크게 뺀 종목", "Netflix", "−0.59%p", "100 → 101개", "2026-11-30까지",
                "최근 3개 공시는 분기말 58~59일 뒤 공개."]),
    (DEMO_VOO, ["새로 편입된 종목 6개", "Marvell Technology", "0.41%", "편출된 종목 5개", "Hologic", "Campbell's",
                "+1.34%p", "Exxon Mobil", "−0.25%p", "501 → 503개", "최근 8개 공시는 분기말 56~59일 뒤 공개."]),
])
def test_fund_memo_has_the_composition_section_with_ui_labels(path, want):
    body, *_ = report.export(_load(path), "docx")
    hs = headings(body)
    assert hs[:4] == ["1. 점검 결론", "2. 성과와 요인", "에이전트의 해석", "3. 구성 변화와 기여 종목"]
    assert "기여도 상위·하위 종목" not in hs           # 화면처럼 기여·부진 종목은 구성 변화 절에만(같은 숫자를 두 번 싣지 않는다)
    text = docx_text(body)
    common = ["N-PORT 공시 2026년 1분기 → 2분기 · 회사 기준(주식 종류 합산)", "한눈에 보기", "근거와 일치",
              "2026년 2분기 공시에 처음 담긴 종목 · 이번 비중", "2026년 1분기 공시에 있었고 이번에 빠진 종목 · 직전 비중",
              "두 공시 모두 담은 종목 · 직전 → 이번 비중", "2026년 4월~6월 · 기여도 = 직전 비중 × 종목 수익률",
              "2026년 4월~6월 · 보유 종목으로 추정, 보수 차감 전", "2026년 3분기말 보유 종목(제출 기한)",
              "이번 자료는 2026-06-30 기준으로 2026-08-28에 공개됐고(59일 뒤)", "계산 방법과 한계",
              "같은 회사의 주식 종류는 하나로 셈"]
    for w in common + want:
        assert w in text, w
    assert leaks(text) == []


@_needs_fund_demo
def test_fund_workbook_has_composition_sheets_with_values():
    doc = _load(DEMO_QQQ)
    wb = load_workbook(io.BytesIO(report.export(doc, "xlsx")[0]))
    assert wb.sheetnames == ["요약", "성과", "성과 요인", "구성 변화", "구성 변화 종목", "가정 점검", "신호", "추가 질의", "근거"]
    assert leaks(xlsx_strings(wb)) == []
    summary = {r["항목"].value: r for r in sheet_rows(wb["구성 변화"])}
    assert summary["비교한 두 공시"]["값"].value == "2026년 1분기 → 2분기"
    assert summary["기여도 기간"]["값"].value == "이번 분기(2026년 4월~6월)"
    assert summary["새로 편입"]["값"].value == 8 and summary["새로 편입"]["설명"].value == "이번 비중 합계 3.45%"
    assert summary["새로 편입 종목의 이번 비중 합계"]["값"].value == pytest.approx(0.034514)
    assert summary["새로 편입 종목의 이번 비중 합계"]["값"].number_format == "0.00%"
    assert summary["보유 종목 수(이번 공시)"]["값"].value == 101
    assert summary["다음 공개"]["값"].value.date() == date(2026, 11, 30) and summary["다음 공개"]["값"].number_format == "yyyy-mm-dd"
    assert summary["공개 지연"]["값"].value == 59 and "2026-08-28에 공개됐고" in summary["공개 지연"]["설명"].value
    assert all(r["구간"].value == "최근 두 공시" for r in summary.values())

    rows = sheet_rows(wb["구성 변화 종목"])
    kinds = [r["구분"].value for r in rows]
    assert list(dict.fromkeys(kinds)) == ["새로 편입된 종목", "편출된 종목", "비중이 가장 크게 늘어난 종목", "비중이 가장 크게 줄어든 종목",
                                          "이번 분기 수익률에 가장 크게 더한 종목", "이번 분기 수익률에서 가장 크게 뺀 종목"]
    assert kinds.count("새로 편입된 종목") == 8 and kinds.count("편출된 종목") == 7
    first = rows[0]
    assert (first["종목"].value, first["티커"].value) == ("Sandisk", "SNDK") and first["직전 비중"].value is None
    assert first["이번 비중"].value == pytest.approx(0.014594) and first["이번 비중"].number_format == "0.00%"
    up = next(r for r in rows if r["구분"].value == "비중이 가장 크게 늘어난 종목")
    assert up["비중 변화"].value == pytest.approx(0.034893) and up["비중 변화"].number_format.startswith('+0.00%"p"')
    assert up["원인"].value == "주가 움직임" and up["근거"].value == "E5, E2"
    down = next(r for r in rows if r["구분"].value == "이번 분기 수익률에서 가장 크게 뺀 종목")
    assert down["기여도"].value == pytest.approx(-0.005916) and down["종목 수익률"].value == pytest.approx(-0.2574)


def test_runs_without_a_composition_section_keep_their_old_shape():
    if DEMO_ARKK.exists():   # 구성 변화 구획이 없는 펀드 실행: 절·시트가 없고, 기여·부진 종목은 성과 쪽 표에 그대로
        body = report.export(_load(DEMO_ARKK), "docx")[0]
        assert "기여도 상위·하위 종목" in headings(body) and "구성 변화와 기여 종목" not in " ".join(headings(body))
        assert "구성 변화" not in load_workbook(io.BytesIO(report.export(_load(DEMO_ARKK), "xlsx")[0])).sheetnames
    body = report.export(synthetic_doc(), "docx")[0]    # 운용사 모드에는 없다
    assert "구성 변화와 기여 종목" not in docx_text(body)


@_needs_fund_demo
def test_composition_with_two_segments_or_none_does_not_break():
    doc = _load(DEMO_QQQ)
    comp = doc["result"]["composition"]
    seg = copy.deepcopy(comp["segments"][0])
    ev = copy.deepcopy(next(e for e in doc["result"]["evidence"] if e["id"] == seg["evidence_id"]))
    ev["id"] = "E99"
    ev["data"]["contributors"]["top"] = []                                   # 더한 종목이 없는 구간
    ev["data"]["months"] = ["2026-01", "2026-02", "2026-03", "2026-04", "2026-05", "2026-06"]
    doc["result"]["evidence"].append(ev)
    comp["segments"].append({**seg, "key": "review", "label": "점검 구간", "evidence_id": "E99", "lines": []})
    body = report.export(doc, "docx")[0]
    hs = headings(body)
    assert "최근 두 공시 · 2026년 1분기 → 2분기" in hs and "점검 구간 · 2026년 1분기 → 2분기" in hs
    text = docx_text(body)
    assert "수익률에 더한 종목이 없습니다." in text and "점검 구간 수익률에 가장 크게 더한 종목" in text and leaks(text) == []
    wb = load_workbook(io.BytesIO(report.export(doc, "xlsx")[0]))
    assert {r["구간"].value for r in sheet_rows(wb["구성 변화 종목"])} == {"최근 두 공시", "점검 구간"}

    doc["result"]["composition"] = {"series_id": "S000101292", "segments": [], "unavailable": "구성 변화를 계산하지 못했습니다: 공시가 하나뿐"}
    text = docx_text(report.export(doc, "docx")[0])
    assert "3. 구성 변화와 기여 종목" in text and "구성 변화를 계산하지 못했습니다: 공시가 하나뿐" in text
    wb = load_workbook(io.BytesIO(report.export(doc, "xlsx")[0]))
    assert [r["설명"].value for r in sheet_rows(wb["구성 변화"])] == ["구성 변화를 계산하지 못했습니다: 공시가 하나뿐"]
    assert sheet_rows(wb["구성 변화 종목"]) == []
