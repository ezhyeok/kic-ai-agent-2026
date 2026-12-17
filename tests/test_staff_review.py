"""담당자 기준 확정(가정 점검 화면의 '기준 확인·확정' → 다시 점검)과 검토 기록(승인·기각의 해시 체인).

- 검토 기록(diligent/review_log.py): 저장할 때마다 덧붙이고 앞 항목은 고치지 않는다. 고치면 verify 가 False.
- 기준 확정(diligent/run.staff_confirmation): 바꾼 값·뺀 가정을 기록하고, 새 실행의 수치 기준은 '담당자 확정'으로 남는다.
- 서버: POST /api/runs 의 confirmation, POST /api/runs/{id}/review 의 reviewer. 모델은 부르지 않는다(execute·재사용을 바꿔 끼운다).
- 내보내기(Word·Excel)와 화면 순수 함수(web/assets/js/confirm.js)."""

import copy
import io
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

import diligent.server as server
from diligent import report, review_basis, review_log, reuse
from diligent.run import GENESIS, load_confirmed, parse_confirmed, staff_confirmation
from diligent.tools import Investigation, ToolInputError

ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / "demo_runs" / "20261205-162601-29f052.json"   # Akre 실데이터 점검(A4 는 에이전트가 제안한 기준)
JS = ROOT / "web" / "assets" / "js"
NODE = shutil.which("node")


def _demo() -> dict:
    return json.loads(DEMO.read_text(encoding="utf-8"))


def _doc(review=None, head="ab" * 32) -> dict:
    d = {"result": {"run_id": "r1", "status": "completed", "integrity": {"head": head}}}
    if review is not None:
        d["review"] = review
    return d


# ---------------------------------------------------------------- 검토 기록

def test_review_log_appends_and_verifies():
    doc = _doc()
    added = review_log.record(doc, {"S1": {"decision": "approve", "memo": "확인함"}}, reviewer=" 김  담당 ", at="2026-12-05T10:00:00+09:00")
    assert len(added) == 1 and added[0]["prev"] == "ab" * 32 and added[0]["reviewer"] == "김 담당"
    assert doc["review"]["S1"] == {"decision": "approve", "memo": "확인함", "at": "2026-12-05T10:00:00+09:00", "reviewer": "김 담당"}
    # 같은 상태는 다시 적지 않는다. 바꾸면 앞 항목은 그대로 두고 새 항목을 덧붙인다
    assert review_log.record(doc, {"S1": {"decision": "approve", "memo": "확인함"}}, reviewer="다른 사람", at="t2") == []
    first = copy.deepcopy(doc["review_log"]["entries"][0])
    review_log.record(doc, {"S1": {"decision": "reject", "memo": "분할 착시"}, "S2": {"memo": ""}}, reviewer="박검토", at="t3")
    log = doc["review_log"]
    assert [e["seq"] for e in log["entries"]] == [1, 2] and log["entries"][0] == first   # 빈 새 신호(S2)는 적지 않는다
    assert log["entries"][1]["prev"] == first["hash"] and log["head"] == log["entries"][1]["hash"] and log["count"] == 2
    assert doc["review"]["S1"]["decision"] == "reject" and doc["review"]["S1"]["reviewer"] == "박검토"
    assert review_log.verify(doc) is True
    # 결정을 거두면(결정 없이 메모만) 그것도 한 줄
    review_log.record(doc, {"S1": {"memo": "보류"}}, at="t4")
    assert "decision" not in doc["review"]["S1"] and doc["review_log"]["entries"][-1]["decision"] is None
    assert review_log.verify(doc) is True


@pytest.mark.parametrize("tamper", [
    lambda d: d["review_log"]["entries"][0].update(memo="고친 메모"),          # 앞 항목을 고침
    lambda d: d["review_log"]["entries"].pop(0),                               # 앞 항목을 지움
    lambda d: d["review"]["S1"].update(decision="approve"),                    # 지금 상태만 고침(기록과 다름)
    lambda d: d["result"]["integrity"].update(head="cd" * 32),                 # 다른 실행의 기록을 옮겨 붙임
    lambda d: d["review"].update(S9={"decision": "approve", "memo": ""}),      # 기록 없이 상태만 덧붙임
])
def test_review_log_detects_tampering(tamper):
    doc = _doc()
    review_log.record(doc, {"S1": {"decision": "approve", "memo": "a"}}, reviewer="김", at="t1")
    review_log.record(doc, {"S1": {"decision": "reject", "memo": "b"}}, reviewer="김", at="t2")
    assert review_log.verify(doc) is True
    tamper(doc)
    assert review_log.verify(doc) is False


def test_review_log_imports_legacy_review_and_handles_old_runs():
    assert review_log.verify(_doc()) is None                                   # 기록이 없는 실행
    legacy = {"S2": {"decision": "reject", "memo": "옛 메모", "at": "2026-11-20T09:00:00+09:00"},
              "S1": {"decision": "approve", "memo": "", "at": "2026-11-19T09:00:00+09:00"}}
    doc = {"result": {"run_id": "old"}, "review": copy.deepcopy(legacy)}      # 무결성 기록도 없는 예전 실행
    review_log.record(doc, {"S2": {"decision": "approve", "memo": "다시 봄"}}, reviewer="김", at="2026-12-05T10:00:00+09:00")
    entries = doc["review_log"]["entries"]
    assert doc["review_log"]["genesis"] == GENESIS
    assert [(e["signal_id"], e.get("imported", False)) for e in entries] == [("S1", True), ("S2", True), ("S2", False)]
    assert entries[1]["memo"] == "옛 메모" and entries[1]["at"] == legacy["S2"]["at"]
    assert review_log.verify(doc) is True
    with pytest.raises(review_log.ReviewInputError):
        review_log.record(doc, {"../x": {"decision": "approve"}}, at="t")


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "RUNS", tmp_path)
    monkeypatch.setattr(server, "DEMO_RUNS", tmp_path / "none")
    monkeypatch.delenv("DILIGENT_PUBLIC_PORT", raising=False)
    doc = _demo()
    doc["result"]["run_id"] = "r1"
    (tmp_path / "r1.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return TestClient(server.app)


def test_review_endpoint_keeps_audited_history(client, tmp_path):
    r = client.post("/api/runs/r1/review", json={"decisions": {"S6": {"decision": "approve", "memo": "근거 확인"}}, "reviewer": "김담당"})
    assert r.status_code == 200
    body = r.json()
    assert body["saved"] == 1 and body["added"] == 1 and body["review"]["S6"]["reviewer"] == "김담당"
    assert body["review_log"]["verified"] is True and body["review_log"]["entries"][0]["reviewer"] == "김담당"
    client.post("/api/runs/r1/review", json={"decisions": {"S6": {"decision": "reject", "memo": "다시 보니 일시적"}}, "reviewer": "박팀장"})
    saved = json.loads((tmp_path / "r1.json").read_text(encoding="utf-8"))
    assert [e["decision"] for e in saved["review_log"]["entries"]] == ["approve", "reject"]
    assert "verified" not in saved["review_log"]                              # 맞춰 본 결과는 파일에 남기지 않는다
    assert saved["review_log"]["genesis"] == saved["result"]["integrity"]["head"]
    got = client.get("/api/runs/r1").json()
    assert got["review_log"]["verified"] is True and got["review"]["S6"]["decision"] == "reject"
    assert not list(tmp_path.glob(".*.tmp"))                                  # 임시 파일을 남기지 않는다
    # 바깥에서 파일의 앞 기록을 고치면 화면이 받는 문서에 그렇게 나온다
    saved["review_log"]["entries"][0]["memo"] = "고침"
    (tmp_path / "r1.json").write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
    assert client.get("/api/runs/r1").json()["review_log"]["verified"] is False
    assert client.post("/api/runs/r1/review", json={"decisions": {"S 1": {"memo": "x"}}}).status_code == 400


def test_review_endpoint_accepts_old_payload_without_reviewer(client):
    r = client.post("/api/runs/r1/review", json={"decisions": {"S3": {"memo": "메모만"}}})
    assert r.status_code == 200 and r.json()["review"]["S3"] == {"memo": "메모만", "at": r.json()["review"]["S3"]["at"], "reviewer": None}


# ---------------------------------------------------------------- 기준 확정

def _edited(doc: dict) -> dict:
    """화면이 보내는 확정 가정: A4 기준을 -10% → -15%, A3 중요도 5 → 3, A10 을 뺀다."""
    items = []
    for a in doc["result"]["assumptions"]:
        if a["id"] == "A10":
            continue
        x = {k: a[k] for k in ("id", "label", "statement", "metric", "operator", "threshold", "threshold_high", "importance",
                               "evidence_needed", "falsifier", "falsifiable_by")}
        if a["id"] == "A4":
            x["threshold"] = -0.15
        if a["id"] == "A3":
            x["importance"] = 3
        items.append(x)
    return {"run_id": doc["result"]["run_id"], "assumptions": items, "thesis_bias_flags": doc["result"].get("thesis_bias_flags") or []}


def test_staff_confirmation_records_changes_and_rewrites_numbers():
    doc = _demo()
    confirmed, staff = staff_confirmation(parse_confirmed(_edited(doc)), doc["result"]["assumptions"], reviewer="김담당",
                                          at="2026-12-05T17:00:00+09:00")
    assert staff["reviewer"] == "김담당" and staff["confirmed_at"] == "2026-12-05T17:00:00+09:00"
    assert {(c["id"], c["field"], c["before"], c["after"]) for c in staff["changes"]} == {
        ("A4", "threshold", -0.1, -0.15), ("A3", "importance", 5, 3)}
    assert staff["excluded"] == [{"id": "A10", "label": "핵심 운용역 유지"}]
    a4 = next(a for a in confirmed.assumptions if a["id"] == "A4")
    assert a4["label"] == "운용자산 감소 15% 이내"
    assert a4["statement"] == "규제 기준 운용자산의 1년 감소율은 15% 이내다."           # 숫자를 바꾸고 '담당자 확인 필요' 덧말은 뗀다
    assert "15% 넘게" in a4["falsifier"]
    # 고치기 전 가정을 모르면(보관된 실행) 바꾼 값을 세지 않는다
    _, unknown = staff_confirmation(parse_confirmed(_edited(doc)), None, at="t")
    assert unknown["changes"] is None and unknown["excluded"] is None and unknown["reviewer"] is None


@pytest.mark.parametrize("patch, reason", [
    ({"threshold": "열"}, "숫자로"),
    ({"threshold": 30, "threshold_high": 20}, "하한이 상한보다"),
])
def test_staff_confirmation_rejects_bad_criteria(patch, reason):
    doc = _demo()
    body = _edited(doc)
    next(a for a in body["assumptions"] if a["id"] == "A1").update(patch)
    with pytest.raises(ToolInputError, match=reason):
        staff_confirmation(parse_confirmed(body), doc["result"]["assumptions"], at="t")


def _inv():
    from diligent.sources import FixtureSource

    return Investigation(source=FixtureSource(ROOT / "tests" / "fixtures" / "dev_manager"), manager_query="Akre", thesis="t")


def test_load_confirmed_marks_staff_criteria_and_carries_them_forward():
    doc = _demo()
    confirmed, staff = staff_confirmation(parse_confirmed(_edited(doc)), doc["result"]["assumptions"], reviewer="김", at="t")
    inv = _inv()
    load_confirmed(inv, confirmed, staff=staff)
    origins = {a["id"]: a.get("threshold_origin") for a in inv.assumptions}
    assert origins["A4"] == "confirmed" and origins["A1"] == "confirmed" and origins["A7"] is None
    assert not any(a.get("threshold_proposed") for a in inv.assumptions)
    assert inv.assumptions_source == {"kind": "confirmed", "from_run": "20261205-162601-29f052", "staff": staff}
    # 담당자가 확정한 실행의 가정을 그대로 다시 쓰면(일괄 점검·다시 점검) '담당자 확정' 표시가 이어진다
    again = _inv()
    load_confirmed(again, parse_confirmed({"result": {"run_id": "x", "assumptions": inv.assumptions}}))
    assert {a["id"]: a.get("threshold_origin") for a in again.assumptions} == origins
    assert "staff" not in again.assumptions_source
    # 재사용 열쇠: 같은 가정이라도 담당자가 확정했는지 다르면 다른 입력이다
    plain_inv = _inv()
    load_confirmed(plain_inv, parse_confirmed(_edited(doc)))
    def key(i):
        return reuse.input_parts(mode="manager", synthetic=False, thesis="t", mandate={}, as_of=None, confirmed=True,
                                 assumptions=i.assumptions, bias_flags=[], backend=None)["assumptions"]

    assert key(inv)["staff_confirmed"] == [f"A{n}" for n in (1, 2, 3, 4, 5, 6, 8)] and "staff_confirmed" not in key(plain_inv)


def test_comparison_refuses_when_staff_changed_criteria():
    doc = _demo()
    old = copy.deepcopy(doc["result"])
    confirmed, staff = staff_confirmation(parse_confirmed(_edited(doc)), doc["result"]["assumptions"], at="t")
    inv = _inv()
    load_confirmed(inv, confirmed, staff=staff)
    new = {**copy.deepcopy(old), "assumptions": inv.assumptions, "assumptions_source": inv.assumptions_source}
    assert review_basis.comparable(review_basis.basis_of(new), review_basis.basis_of(old)) == (False, "assumptions_changed")
    assert review_basis.NOT_COMPARABLE["assumptions_changed"] == "지난 점검과 확정한 가정이 달라 비교하지 않음"
    # 기준을 그대로 확정했으면(중요도만 바꿈) 그대로 견준다
    same = _edited(doc)
    same["assumptions"] = [dict(a, threshold=-0.1) if a["id"] == "A4" else a for a in same["assumptions"]]
    same["assumptions"].append(next(a for a in doc["result"]["assumptions"] if a["id"] == "A10"))
    confirmed, staff = staff_confirmation(parse_confirmed(same), doc["result"]["assumptions"], at="t")
    inv = _inv()
    load_confirmed(inv, confirmed, staff=staff)
    kept = {**copy.deepcopy(old), "assumptions": inv.assumptions, "assumptions_source": inv.assumptions_source}
    assert review_basis.comparable(review_basis.basis_of(kept), review_basis.basis_of(old))[0] is True


@pytest.fixture
def start(tmp_path, monkeypatch):
    """모델을 부르지 않는 점검 시작: 재사용 판단 자리에서 준비된 점검(inv)을 붙잡고, 실행은 바로 끝난다."""
    monkeypatch.setattr(server, "RUNS", tmp_path)
    monkeypatch.setattr(server, "DEMO_RUNS", ROOT / "demo_runs")
    monkeypatch.delenv("DILIGENT_PUBLIC_PORT", raising=False)
    monkeypatch.delenv("DILIGENT_MAX_ACTIVE_RUNS", raising=False)
    seen = {}

    async def reusable(inv, backend):
        seen["inv"] = inv
        return None

    async def execute(inv, backend, rec, runs, run_id=None):
        seen["executed"] = run_id

    monkeypatch.setattr(server, "_reusable", reusable)
    monkeypatch.setattr(server, "execute", execute)
    monkeypatch.setattr(server, "make_backend", lambda: object())
    yield TestClient(server.app), seen
    server.ACTIVE.clear()


def _payload(doc, **extra) -> dict:
    inp = doc["result"]["input"]
    return {"manager": inp["manager"], "thesis": inp["thesis"], "as_of": inp["as_of"], "mandate": inp["mandate"], "source": "sec",
            "manager_cik": inp["manager_hint"]["cik"], "manager_crd": inp["manager_hint"]["crd"],
            "assumptions": _edited(doc), "confirmation": {"reviewer": "김담당"}, **extra}


def test_start_run_with_staff_confirmation(start):
    client, seen = start
    doc = _demo()
    r = client.post("/api/runs", json=_payload(doc))
    assert r.status_code == 200 and r.json()["reused"] is False
    inv = seen["inv"]
    staff = inv.assumptions_source["staff"]
    assert inv.assumptions_source["kind"] == "confirmed" and inv.assumptions_source["from_run"] == doc["result"]["run_id"]
    assert staff["reviewer"] == "김담당" and staff["excluded"] == [{"id": "A10", "label": "핵심 운용역 유지"}]
    assert {(c["id"], c["field"]) for c in staff["changes"]} == {("A4", "threshold"), ("A3", "importance")}
    assert [a["id"] for a in inv.assumptions] == [f"A{i}" for i in range(1, 10)]
    assert next(a for a in inv.assumptions if a["id"] == "A4")["threshold_origin"] == "confirmed"
    assert inv.manager_hint == {"cik": 1112520, "crd": 109242}


@pytest.mark.parametrize("change, status, text", [
    ({"confirmation": {"reviewer": "김"}, "assumptions": None}, 400, "확정할 가정"),
    ({"assumptions": {"run_id": "x", "assumptions": [{"id": "A1", "metric": "n_equity_positions", "operator": "between",
                                                      "threshold": 30, "threshold_high": 20}]}}, 400, "하한이 상한보다"),
])
def test_start_run_refuses_bad_confirmation(start, change, status, text):
    client, seen = start
    body = {**_payload(_demo()), **change}
    r = client.post("/api/runs", json=body)
    assert r.status_code == status and text in r.json()["detail"] and "inv" not in seen


def test_start_run_with_confirmation_keeps_public_limits(start, monkeypatch):
    """공개 주소: 접근 코드를 요구하는 서버면 기준 확정으로 다시 점검할 때도 같은 403 문구로 반려한다."""
    from diligent.public_limits import PublicLimits

    client, seen = start
    monkeypatch.setattr(server, "_from_public_port", lambda request: True)
    monkeypatch.setattr(server, "_public_limits", lambda: PublicLimits(code="open-sesame"))
    r = client.post("/api/runs", json=_payload(_demo()))
    assert r.status_code == 403 and "접근 코드" in r.json()["detail"] and "executed" not in seen


# ---------------------------------------------------------------- 내보내기

def _staff_doc() -> dict:
    doc = _demo()
    confirmed, staff = staff_confirmation(parse_confirmed(_edited(doc)), doc["result"]["assumptions"], reviewer="김담당",
                                          at="2026-12-05T17:00:00+09:00")
    inv = _inv()
    load_confirmed(inv, confirmed, staff=staff)
    doc["result"]["assumptions"] = inv.assumptions
    doc["result"]["assumptions_source"] = inv.assumptions_source
    review_log.record(doc, {"S6": {"decision": "approve", "memo": "근거 확인"}}, reviewer="김담당", at="2026-12-05T17:10:00+09:00")
    review_log.record(doc, {"S6": {"decision": "reject", "memo": "일시적 변화"}}, reviewer="박팀장", at="2026-12-05T17:20:00+09:00")
    return doc


def test_exports_show_staff_criteria_and_reviewers():
    doc = _staff_doc()
    v = report.build_view(doc)
    assert {a["id"]: a["criterion_origin"] for a in v["assumptions"]}["A4"] == "담당자 확정"
    assert v["staff"]["reviewer"] == "김담당" and any("A4" in x and "15%" in x for x in v["staff"]["changes"])
    s6 = next(s for s in v["top_signals"] if s["id"] == "S6")
    assert s6["review"]["reviewer"] == "박팀장" and [h["decision"] for h in s6["review"]["history"]] == ["승인", "기각"]

    data, *_ = report.export(doc, "xlsx")
    wb = load_workbook(io.BytesIO(data))
    assert "검토 기록" in wb.sheetnames

    def table(name):
        ws = wb[name]
        head = [c.value for c in ws[1]]
        return [dict(zip(head, [c.value for c in row])) for row in ws.iter_rows(min_row=2)]

    sig = next(r for r in table("신호") if r["번호"] == "S6")
    assert sig["담당자 검토"] == "기각" and sig["검토자"] == "박팀장" and sig["검토 기록"] == 2
    assert sig["검토 시각(한국)"].strftime("%Y-%m-%d %H:%M") == "2026-12-05 17:20"
    log = table("검토 기록")
    assert [(r["검토자"], r["결정"], r["신호"]) for r in log] == [("김담당", "승인", "S6"), ("박팀장", "기각", "S6")]
    asm = {r["번호"]: r for r in table("가정 점검")}
    assert asm["A4"]["기준 출처"] == "담당자 확정" and asm["A7"]["기준 출처"] in (None, "") and "A10" not in asm
    summary = {r[0].value: r[1].value for r in wb["요약"].iter_rows() if r[0].value}
    assert "김담당" in summary["기준 확정"] and "바꾼 값 2개, 뺀 가정 1개" in summary["기준 확정"]
    assert summary["검토 기록"].startswith("2건 · 해시 체인 확인됨")

    data, *_ = report.export(doc, "docx")
    from docx import Document

    text = "\n".join(c.text for t in Document(io.BytesIO(data)).tables for row in t.rows for c in row.cells)
    text += "\n".join(p.text for p in Document(io.BytesIO(data)).paragraphs)
    assert "담당자 확정" in text and "에이전트 제안" not in text.split("담당자가 바꾼 값")[0][-200:]
    assert "담당자(김담당)가 기준을 확인해 확정한 가정 9개로 점검했습니다." in text
    assert "박팀장" in text and "검토 기록 2건" in text


def test_exports_without_staff_or_log_are_unchanged():
    doc = _demo()
    v = report.build_view(doc)
    assert v["staff"] is None and v["review_log"] is None
    assert {a["id"]: a["criterion_origin"] for a in v["assumptions"]}["A4"] == "에이전트 제안"
    data, *_ = report.export(doc, "xlsx")
    assert "검토 기록" not in load_workbook(io.BytesIO(data)).sheetnames


# ---------------------------------------------------------------- 화면 순수 함수(confirm.js)

needs_node = pytest.mark.skipif(not NODE or not (JS / "confirm.js").exists(), reason="node 또는 web 화면이 없음")


def _node(script: str, doc: dict, tmp_path: Path):
    """화면 모듈을 node 로 부른다. 실행 문서는 파일로 넘긴다(명령 줄에 싣기에는 크다): 스크립트 안에서 DOC 로 읽는다."""
    src = tmp_path / "doc.json"
    src.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    head = f"import {{ readFileSync }} from 'node:fs';\nconst DOC = JSON.parse(readFileSync({json.dumps(str(src))}, 'utf8'));\n"
    out = subprocess.run([NODE, "--input-type=module", "-e", head + script], capture_output=True, text=True, timeout=60, cwd=JS)
    assert out.returncode == 0, out.stderr[-2000:]
    return json.loads(out.stdout)


@needs_node
def test_confirm_units_diff_and_payload(tmp_path):
    doc = _demo()
    script = f"""
import * as C from './confirm.js';
import {{ buildModel }} from './model.js';
const m = buildModel(DOC);
const pct = C.editUnit('turnover_ttm'), cnt = C.editUnit('n_equity_positions'), signed = C.editUnit('raum_change_pct');
const draft = C.initialDraft(m.assumptions);
const start = {{ a4: draft.A4, a1: draft.A1, a5kind: C.editKind(m.assumptionById.A5), a7kind: C.editKind(m.assumptionById.A7) }};
draft.A4 = {{ ...draft.A4, lo: '-15' }};
draft.A3 = {{ ...draft.A3, importance: 3 }};
draft.A10 = {{ ...draft.A10, include: false }};
const rv = C.reviewDraft(m.assumptions, draft);
const bad = C.reviewDraft(m.assumptions, {{ ...draft, A1: {{ ...draft.A1, lo: '30', hi: '20' }}, A2: {{ ...draft.A2, lo: '이십' }} }});
const body = C.confirmRequest(m, rv, {{ reviewer: '  김담당 ' }});
const a4 = rv.rows.find(r => r.a.id === 'A4');
console.log(JSON.stringify({{
  units: [pct.suffix, cnt.suffix, signed.signed, C.toInput(0.2, pct), C.toInput(-0.1, signed), C.fromInput('25 %', pct), C.fromInput('-5', pct),
          C.fromInput('1.5', cnt), C.fromInput('', cnt)],
  start, changed: rv.changed, excluded: rv.excluded, included: rv.included, invalid: rv.invalid,
  a4: {{ before: a4.before, after: a4.after, threshold: a4.threshold, changed: a4.changed }},
  badErrors: bad.rows.filter(r => Object.keys(r.errors).length).map(r => [r.a.id, r.errors]),
  body: {{ ...body, assumptions: {{ run_id: body.assumptions.run_id, ids: body.assumptions.assumptions.map(a => a.id),
          a4: body.assumptions.assumptions.find(a => a.id === 'A4'), a3: body.assumptions.assumptions.find(a => a.id === 'A3') }} }},
  label: C.confirmLabel(m), labelAsOf: C.confirmLabel({{ asOf: '2025-06-30' }}),
}}));
"""
    out = _node(script, doc, tmp_path)
    assert out["units"][:5] == ["%", "개", True, "20", "-10"]
    assert out["units"][5] == {"value": 0.25} and "0 이상" in out["units"][6]["error"]
    assert "정수" in out["units"][7]["error"] and out["units"][8]["error"] == "기준값을 적어 주십시오."
    assert out["start"]["a4"]["lo"] == "-10" and out["start"]["a1"] == {"include": True, "lo": "15", "hi": "25", "importance": 5}
    assert out["start"]["a5kind"] == "fixed" and out["start"]["a7kind"] == "qual"
    assert (out["changed"], out["excluded"], out["included"], out["invalid"]) == (2, 1, 9, 0)
    assert out["a4"] == {"before": "−10.0% 이상", "after": "−15.0% 이상", "threshold": -0.15,   # 화면 표기는 유니코드 빼기표
                         "changed": {"threshold": True, "importance": False}}
    assert dict((k, sorted(v)) for k, v in out["badErrors"]) == {"A1": ["hi"], "A2": ["lo"]}
    body = out["body"]
    assert body["manager"] == "Akre Capital Management" and body["manager_cik"] == 1112520 and body["manager_crd"] == 109242
    assert body["thesis"] == doc["result"]["input"]["thesis"] and body["as_of"] is None and body["source"] == "sec"
    assert body["mandate"] == {"max_position_weight": 0.2, "allow_options": False}
    assert body["confirmation"] == {"reviewer": "김담당"}
    assert body["assumptions"]["run_id"] == "20261205-162601-29f052" and "A10" not in body["assumptions"]["ids"]
    assert body["assumptions"]["a4"]["threshold"] == -0.15 and "threshold_origin" not in body["assumptions"]["a4"]
    assert body["assumptions"]["a3"]["importance"] == 3
    assert out["label"] == "확정하고 최신 공시로 다시 점검" and out["labelAsOf"] == "확정하고 같은 기준 시점으로 다시 점검"


@needs_node
def test_confirm_payload_passes_server_validation(start, tmp_path):
    """화면이 만든 요청 본문을 서버가 그대로 받는다(모델은 부르지 않는다)."""
    client, seen = start
    doc = _demo()
    script = f"""
import * as C from './confirm.js';
import {{ buildModel }} from './model.js';
const m = buildModel(DOC);
const d = C.initialDraft(m.assumptions);
d.A1 = {{ ...d.A1, hi: '30' }};
console.log(JSON.stringify(C.confirmRequest(m, C.reviewDraft(m.assumptions, d), {{ reviewer: '김담당' }})));
"""
    body = _node(script, doc, tmp_path)
    r = client.post("/api/runs", json=body)
    assert r.status_code == 200, r.text
    staff = seen["inv"].assumptions_source["staff"]
    assert staff["changes"] == [{"id": "A1", "label": "종목 수 15~30개", "field": "threshold_high", "before": 25, "after": 30}]
    a1 = next(a for a in seen["inv"].assumptions if a["id"] == "A1")
    assert a1["statement"] == "운용사 전체의 주식 현물 보유 종목 수는 15~30개다." and a1["threshold_origin"] == "confirmed"


@needs_node
def test_review_log_and_staff_lines_for_screen(tmp_path):
    doc = _staff_doc()
    review_log.served(doc)
    script = f"""
import * as C from './confirm.js';
import {{ buildModel }} from './model.js';
const m = buildModel(DOC);
const lines = C.staffLines(m.assumptionsSource.staff, m.assumptionById);
console.log(JSON.stringify({{ log: {{ count: m.reviewLog.count, verified: m.reviewLog.verified,
  s6: m.reviewLog.bySignal.S6.map(e => [e.reviewer, C.decisionWord(e.decision)]) }}, lines,
  staff: {{ reviewer: m.assumptionsSource.staff.reviewer, known: m.assumptionsSource.staff.known }},
  origin: C.originWord(m.assumptionById.A4), none: C.reviewLogOf(null) }}));
"""
    out = _node(script, doc, tmp_path)
    assert out["log"] == {"count": 2, "verified": True, "s6": [["김담당", "승인"], ["박팀장", "기각"]]}
    assert out["lines"]["changes"] == [
        {"id": "A3", "label": "회전율 20% 이하", "before": "중요도 5", "after": "중요도 3"},
        {"id": "A4", "label": "운용자산 감소 15% 이내", "before": "−10.0% 이상", "after": "−15.0% 이상"}]
    assert out["lines"]["excluded"] == [{"id": "A10", "label": "핵심 운용역 유지"}]
    assert out["staff"] == {"reviewer": "김담당", "known": True} and out["origin"] == "담당자 확정" and out["none"] is None


# ---------------------------------------------------------------- 공개 주소: 방문자별 검토

VISITOR_A = {"x-dg-visitor": "a" * 22, "x-origin-secret": "s3cret"}
VISITOR_B = {"x-dg-visitor": "b" * 22, "x-origin-secret": "s3cret"}


@pytest.fixture
def public_client(client, monkeypatch):
    """TestClient 의 요청은 80 번 포트로 들어온 것으로 보인다: 80 을 공개용 포트로 둔다."""
    monkeypatch.setenv("DILIGENT_PUBLIC_PORT", "80")
    monkeypatch.setenv("DILIGENT_ORIGIN_SECRET", "s3cret")
    monkeypatch.delenv("DILIGENT_ACCESS_TOKEN", raising=False)
    return client


def test_public_reviews_are_kept_per_visitor_and_leave_the_run_file_alone(public_client, tmp_path):
    before = (tmp_path / "r1.json").read_bytes()
    body = {"decisions": {"S6": {"decision": "approve", "memo": "근거 확인"}}, "reviewer": "심사위원 가"}
    r = public_client.post("/api/runs/r1/review", json=body, headers=VISITOR_A)
    assert r.status_code == 200 and r.json()["scope"] == "visitor" and r.json()["review_log"]["verified"] is True
    assert (tmp_path / "r1.json").read_bytes() == before                      # 실행 파일은 그대로다
    assert "review" not in public_client.get("/api/runs/r1", headers=VISITOR_B).json() or not public_client.get(
        "/api/runs/r1", headers=VISITOR_B).json().get("review")                # 실행 문서에는 누구의 검토도 실리지 않는다
    mine = public_client.get("/api/runs/r1/review", headers=VISITOR_A).json()
    assert mine["scope"] == "visitor" and mine["mine"] is True and mine["review"]["S6"]["reviewer"] == "심사위원 가"
    assert mine["review_log"]["verified"] is True and mine["review_log"]["count"] == 1
    other = public_client.get("/api/runs/r1/review", headers=VISITOR_B).json()
    assert other == {"scope": "visitor", "mine": False}                        # 다른 방문자에게는 보이지 않는다
    # 다른 방문자가 같은 신호를 반대로 정해도 서로 섞이지 않고, 각자의 기록이 따로 이어진다
    public_client.post("/api/runs/r1/review", json={"decisions": {"S6": {"decision": "reject", "memo": ""}}, "reviewer": "심사위원 나"},
                       headers=VISITOR_B)
    public_client.post("/api/runs/r1/review", json={"decisions": {"S6": {"decision": "approve", "memo": "다시 확인"}}}, headers=VISITOR_A)
    a = public_client.get("/api/runs/r1/review", headers=VISITOR_A).json()
    b = public_client.get("/api/runs/r1/review", headers=VISITOR_B).json()
    assert [e["memo"] for e in a["review_log"]["entries"]] == ["근거 확인", "다시 확인"] and a["review_log"]["verified"] is True
    assert b["review"]["S6"]["decision"] == "reject" and b["review_log"]["count"] == 1 and b["review_log"]["verified"] is True
    files = sorted((tmp_path / "_visitor_reviews" / "r1").glob("*.json"))
    assert len(files) == 2 and all("a" * 22 not in f.name and "b" * 22 not in f.name for f in files)   # 방문자 번호는 해시로만 남는다
    assert "verified" not in json.loads(files[0].read_text(encoding="utf-8"))["review_log"]


def test_public_review_needs_a_visitor_value_and_local_port_is_unchanged(public_client, tmp_path, monkeypatch):
    body = {"decisions": {"S6": {"decision": "approve", "memo": ""}}}
    for headers in ({"x-origin-secret": "s3cret"}, {"x-origin-secret": "s3cret", "x-dg-visitor": "short"},
                    {"x-origin-secret": "s3cret", "x-dg-visitor": "../../etc/passwd-0000"}):
        r = public_client.post("/api/runs/r1/review", json=body, headers=headers)
        assert r.status_code == 400 and "새로 고친" in r.json()["detail"]
    assert not (tmp_path / "_visitor_reviews").exists()
    assert public_client.get("/api/runs/none/review", headers=VISITOR_A).status_code == 404
    monkeypatch.delenv("DILIGENT_PUBLIC_PORT")                                 # 로컬 포트: 전과 같이 실행 파일에 쓴다
    r = public_client.post("/api/runs/r1/review", json=body, headers=VISITOR_A)
    assert r.status_code == 200 and r.json()["scope"] == "shared"
    assert json.loads((tmp_path / "r1.json").read_text(encoding="utf-8"))["review"]["S6"]["decision"] == "approve"
    assert public_client.get("/api/runs/r1/review").json() == {"scope": "shared", "mine": False}
    assert not (tmp_path / "_visitor_reviews").exists()


def test_public_exports_carry_only_this_visitors_review(public_client, monkeypatch):
    from diligent import report

    seen = []

    def fake_export(doc, kind):
        seen.append({k: (v.get("decision"), v.get("reviewer")) for k, v in (doc.get("review") or {}).items()})
        return b"x", "점검.docx", "review.docx", "application/octet-stream"

    monkeypatch.setattr(report, "export", fake_export)
    public_client.post("/api/runs/r1/review", json={"decisions": {"S6": {"decision": "reject", "memo": ""}}, "reviewer": "가"}, headers=VISITOR_A)
    assert public_client.get("/api/runs/r1/export.docx", headers=VISITOR_A).status_code == 200
    assert public_client.get("/api/runs/r1/export.docx", headers=VISITOR_B).status_code == 200
    assert seen == [{"S6": ("reject", "가")}, {}]


def test_visitor_review_limits(tmp_path):
    from diligent import visitor_reviews as vr

    assert vr.visitor_key("a" * 22) and vr.visitor_key("a" * 15) is None and vr.visitor_key("한글" * 10) is None and vr.visitor_key(None) is None
    doc = {"review": {"S1": {"decision": "approve", "memo": "", "at": "t", "reviewer": None}}, "review_log": {"entries": [], "verified": True}}
    for i in range(vr.MAX_VISITORS_PER_RUN):
        vr.save(tmp_path, "r1", f"{i:032x}", doc, "t")
    with pytest.raises(vr.VisitorLimit):
        vr.save(tmp_path, "r1", "f" * 32, doc, "t")
    vr.save(tmp_path, "r1", f"{0:032x}", doc, "t2")                           # 이미 있는 방문자는 계속 저장할 수 있다
    assert vr.load(tmp_path, "r1", f"{0:032x}")["saved_at"] == "t2" and vr.load(tmp_path, "r1", "e" * 32) is None
    assert vr.load(tmp_path, "../x", "f" * 32) is None and vr.load(tmp_path, "r1", "../../x") is None
    big = {"review": {}, "review_log": {"entries": [{"memo": "가" * vr.MAX_BYTES}]}}
    with pytest.raises(vr.VisitorLimit):
        vr.save(tmp_path, "r2", "f" * 32, big, "t")
