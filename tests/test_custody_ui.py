"""위탁 계좌 보유내역 파일로 한 점검의 화면 논리와 내보낸 파일의 표시.

- 새 점검 화면: 파일을 올려야 시작할 수 있고, 운용사는 고르지 않아도 된다(고르면 CRD 가 있어야 한다). 올리기 결과를 화면 상태로 바꾸는 규칙.
- 실행 화면 모델: 실행 방식 'account', 올린 파일 요약, 파일을 읽은 기록, 바꿔 읽는 말(화면 labels.js 와 서버 labels.py 가 같다).
- 내보낸 파일(Word·Excel): 자료 출처·근거·한계가 '위탁 계좌 자료(올린 파일)'로 적히고, 13F 수치로 읽히는 말이 없다.
화면 함수는 브라우저 없이 node 로 부른다(tests/test_ui_logic.py 와 같은 방식).
"""

import io
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from openpyxl import load_workbook

from diligent import custody, labels, report
from test_custody import _run
from test_report import docx_text

ROOT = Path(__file__).resolve().parent.parent
JS = ROOT / "web" / "assets" / "js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(not NODE or not (JS / "views" / "newrun-holdings.js").exists(), reason="node 또는 web 화면이 없음")
STUB = ("globalThis.location = new URL('http://127.0.0.1/');"
        "globalThis.document = { querySelector: () => null, documentElement: { classList: { add() {} } } };")
SOURCE = "위탁 계좌 자료(올린 파일)"


def _node(script: str):
    out = subprocess.run([NODE, "--input-type=module", "-e", STUB + script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
    return json.loads(out.stdout)


def _imp(name: str) -> str:
    return json.dumps((JS / name).as_uri())


@pytest.fixture
def doc(tmp_path, monkeypatch):
    """예시 파일로 끝까지 돈 점검의 저장 문서(각본 백엔드, 모델 없음)."""
    result, saved = _run(tmp_path, monkeypatch)
    assert result["status"] == "completed", result["error"]
    return saved


# ================================================================ 새 점검 화면
@needs_node
def test_form_needs_a_validated_file_and_takes_the_manager_only_when_picked():
    summary = custody.parse(custody.SAMPLE_PATH.read_bytes(), "sample_account_holdings.csv").summary()
    got = _node(f"""
      const N = await import({_imp('views/newrun.js')});
      const H = await import({_imp('views/newrun-holdings.js')});
      const file = {json.dumps(summary, ensure_ascii=False)};
      const ok = {{ status: 'ok', name: file.name, token: 'tok-1', file, at: Date.now() }};
      const form = {{ mode: 'account', manager: '', thesis: N.ACCOUNT_PRESET.thesis, limit: '20', noOptions: true, asOf: '', source: 'sec' }};
      const adviser = {{ key: 'crd:109242', crd: 109242, name: 'AKRE CAPITAL MANAGEMENT LLC', selectable: false, status: 'no_13f' }};
      const v = (f, sel, up) => N.validate(f, sel, null, null, up);
      console.log(JSON.stringify({{
        none: v(form, null, H.EMPTY_UPLOAD), loading: v(form, null, {{ status: 'loading' }}).file,
        bad: v(form, null, {{ status: 'error', errors: ['x'], total: 1 }}).file,
        old: v(form, null, {{ ...ok, at: Date.now() - H.UPLOAD_KEEP_MS - 1000 }}).file,
        ready: v(form, null, ok), picked: v({{ ...form, manager: 'Akre Capital Management LLC' }}, adviser, ok),
        typed: v({{ ...form, manager: 'Akre' }}, null, ok).manager, noCrd: v({{ ...form, manager: 'X' }}, {{ cik: 1, name: 'X' }}, ok).manager,
        thesis: v({{ ...form, thesis: '' }}, null, ok).thesis,
        asOfEarly: v({{ ...form, asOf: '2026-01-15' }}, null, ok).asOf, asOfFine: v({{ ...form, asOf: '2026-07-01' }}, null, ok).asOf || null,
        payload: N.toPayload(form, null, null, ok),
        payloadPicked: N.toPayload({{ ...form, manager: 'Akre Capital Management LLC', asOf: '2026-07-01' }}, adviser, null, ok),
        pickable: [H.uploadReady(ok), H.uploadReady(H.EMPTY_UPLOAD), H.periodsUntil(file, '2026-07-01'), H.periodsUntil(file, '')],
        note: H.DEMO_NOTE, presetThesis: N.ACCOUNT_PRESET.thesis,
      }}));""")
    assert got["none"] == {"file": "계좌 보유내역 파일을 올려 주십시오. 예시 파일로 해 볼 수도 있습니다."}
    assert "확인하고 있습니다" in got["loading"] and "고칠 곳이 있습니다" in got["bad"] and "30분이 지났습니다" in got["old"]
    assert got["ready"] == {} and got["picked"] == {}  # 운용사는 고르지 않아도 되고, 13F 가 없어도 CRD 가 있으면 고른다
    assert got["typed"].startswith("등록 운용사는 목록에서 골라 주십시오") and "CRD" in got["noCrd"]
    assert got["thesis"] == "선정 논리를 적어 주십시오."
    assert got["asOfEarly"].startswith("이 날짜까지의 기준일이 두 개 이상 있어야 합니다") and "2025-12-31" in got["asOfEarly"]
    assert got["asOfFine"] is None
    assert got["payload"] == {"manager": "", "thesis": got["presetThesis"], "as_of": None, "source": "sec", "holdings_token": "tok-1",
                              "mandate": {"max_position_weight": 0.2, "allow_options": False}}
    assert got["payloadPicked"]["manager"] == "Akre Capital Management LLC" and got["payloadPicked"]["manager_crd"] == 109242
    assert "manager_cik" not in got["payloadPicked"] and got["payloadPicked"]["as_of"] == "2026-07-01"
    assert got["pickable"] == [True, False, 3, 4]
    assert got["note"] == "이 서버는 공개 시연용입니다. 실제 계좌 자료는 올리지 마십시오."
    # 화면의 예시 선정 논리는 저장소의 예시 글과 같다(명령줄 시연과 같은 입력. 내보낸 파일이 '가상 선정 논리'로 알아본다)
    assert got["presetThesis"] == (ROOT / "examples" / "sample_account_thesis_hypothetical.txt").read_text(encoding="utf-8").strip()


@needs_node
def test_upload_results_become_screen_states_and_only_account_requests_carry_the_visitor():
    bad = None
    try:
        custody.parse("As Of Date,Security Name,Ticker,Quantity,Market Value USD\n2026-06-30,APPLE INC,AAPL,10,abc\n", "x.csv")
    except custody.HoldingsFileError as e:
        bad = {"detail": str(e), "errors": e.messages, "total": e.total}
    got = _node(f"""
      const H = await import({_imp('views/newrun-holdings.js')});
      const A = await import({_imp('api.js')});
      const V = await import({_imp('visitor.js')});
      const P = await import({_imp('views/newrun-picker.js')});
      const fail = body => Object.assign(new Error(body.detail), {{ status: 400, detail: body.detail, body }});
      let sent = 0;
      const store = (() => {{ const m = new Map(); return {{ getItem: k => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, String(v)) }}; }})();
      H.rememberAccountRun('20261217-101500-' + 'a'.repeat(32), {{ label: '계좌 가' }}, store, new Date(2026, 11, 17, 10, 15));
      H.rememberAccountRun('../etc', {{ label: 'x' }}, store);
      console.log(JSON.stringify({{
        ok: await H.sendHoldings({{ size: 10 }}, 'a.csv', async () => ({{ token: 't', file: {{ name: 'a.csv', periods: [] }} }})),
        bad: await H.sendHoldings({{ size: 10 }}, 'x.csv', async () => {{ throw fail({json.dumps(bad, ensure_ascii=False)}); }}),
        big: await H.sendHoldings({{ size: 2500000 }}, 'big.csv', async () => {{ sent += 1; }}), sent,
        empty: await H.sendHoldings({{ size: 0 }}, 'e.csv', async () => {{ sent += 1; }}),
        offline: await H.sendHoldings({{ size: 10 }}, 'n.csv', async () => {{ throw new TypeError('fetch failed'); }}),
        gone: [H.uploadGone({{ status: 400, detail: {json.dumps(_missing(), ensure_ascii=False)} }}), H.uploadGone({{ status: 400, detail: '다른 말' }})],
        owned: ['/api/holdings', '/api/holdings/sample', '/api/runs/20261217-101500-' + 'a'.repeat(32), '/api/runs/20261217-101500-' + 'a'.repeat(32) + '/events',
                '/api/runs/20261217-101500-2d5ed2', '/api/runs', '/api/limits'].map(u => A.OWNED.test(u)),
        cookie: V.visitorCookie('abcDEF0123456789abcdef', {{ secure: true }}),
        mine: H.myAccountRuns(store),
        byCrd: [P.pickable({{ crd: 7, selectable: false }}, false, true), P.pickable({{ selectable: true }}, false, true), P.pickable({{ crd: 7 }}, true, true)],
      }}));""")
    assert got["ok"]["status"] == "ok" and got["ok"]["token"] == "t" and got["ok"]["name"] == "a.csv"
    assert got["bad"]["status"] == "error" and got["bad"]["errors"] == bad["errors"] and "2행" in got["bad"]["errors"][0]
    assert got["big"]["status"] == "error" and "2MB를 넘습니다" in got["big"]["errors"][0] and got["sent"] == 0  # 큰 파일은 보내지 않는다
    assert got["empty"]["status"] == "error" and got["offline"]["errors"] == ["서버에 연결하지 못했습니다. 인터넷 연결을 확인하고 다시 올려 주십시오."]
    assert got["gone"] == [True, False]
    assert got["owned"] == [True, True, True, True, False, False, False]  # 방문자 번호는 올린 파일과 그 점검의 요청에만 붙는다
    assert got["cookie"] == "dg_visitor=abcDEF0123456789abcdef; Path=/; Max-Age=31536000; SameSite=Lax; Secure"
    assert got["mine"] == [{"id": "20261217-101500-" + "a" * 32, "label": "계좌 가", "at": "2026-12-17T10:15"}]
    assert got["byCrd"] == [True, False, False]


def _missing() -> str:
    import diligent.server as server
    return server.UPLOAD_MISSING


# ================================================================ 실행 화면
@needs_node
def test_run_screen_model_names_the_uploaded_file_as_the_source(doc, tmp_path):
    path = tmp_path / "doc.json"
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    got = _node(f"""
      import {{ readFileSync }} from 'node:fs';
      const M = await import({_imp('model.js')});
      const L = await import({_imp('labels.js')});
      const C = await import({_imp('confirm.js')});
      const doc = JSON.parse(readFileSync({json.dumps(str(path))}, 'utf8'));
      const m = M.buildModel(doc);
      const live = M.buildModel({{ result: {{ run_id: 'r', status: 'running', input: {{ ...doc.result.input, source_kind: 'account_file' }} }}, events: doc.events.slice(0, 2) }});
      const first = m.activity[0].items[0];
      const rv = C.reviewDraft ? C.reviewDraft(m.assumptions, C.initialDraft(m.assumptions)) : null;
      console.log(JSON.stringify({{
        mode: m.mode, synthetic: m.synthetic, source: m.sourceName, account: m.account, liveMode: live.mode, liveFile: live.account.fileName,
        first: {{ kind: first.kind, fileName: first.fileName, rows: first.rows, periods: first.periods.length, sample: first.sample }},
        words: [L.ACCOUNT_SOURCE, L.ACCOUNT_SCOPE, L.wording('EVIDENCE_TYPES', 'filing', 'account').label, L.wording('EVIDENCE_TYPES', 'filing', 'manager').label,
                L.wording('TOOLS', 'list_quarters', 'account').label, L.wording('REDTEAM_CHECKS', '④', 'account'), L.wording('SIGNAL_CODES', 'MANDATE_BREACH', 'account'),
                L.checkStatus('NOT_MEASURABLE', 'account').label, L.checkStatus('NOT_MEASURABLE', 'manager').label, L.falsifiableBy('public_data', 'account').label,
                L.phaseText('investigate', L.PHASES.investigate.desc, 'account')],
        table: L.ACCOUNT_WORDING,
        help: m.assumptions.map(a => a.metricDef?.help || '').join(' '),
        title: M.signalTitle({{ code: 'MANDATE_BREACH', facts: {{ rule: 'max_position_weight' }} }}, {{}}, 'account'),
        recheck: rv ? C.confirmRequest(m, rv, {{ reviewer: '' }}) : null, label: C.confirmLabel(m),
      }}));""")
    assert got["mode"] == "account" and got["synthetic"] is False and got["source"] == SOURCE == custody.SOURCE_NAME
    assert got["liveMode"] == "account" and got["liveFile"] == "sample_account_holdings.csv"  # 진행 중에도(결과가 없어도) 출처를 안다
    a = got["account"]
    assert (a["fileName"], a["label"], a["sample"], a["rows"]) == ("sample_account_holdings.csv", "시연용 가상 계좌 A (미국 대형주)", True, 136)
    assert (a["firstPeriod"], a["lastPeriod"], len(a["periods"])) == ("2025-12-31", "2026-09-30", 4)
    assert got["first"] == {"kind": "file", "fileName": "sample_account_holdings.csv", "rows": 136, "periods": 4, "sample": True}
    assert got["words"] == [SOURCE, "위탁 계좌 파일 기준", "계좌 보유내역", "13F 공시 원문", "계좌 보유내역 기준일 확인", "계좌 파일의 한계 때문인가",
                            "가이드라인 조항 저촉(위탁 계좌 파일 기준)", "이번 자료로 측정 불가", "공시로 측정 불가", "점검 자료로 판정",
                            "올린 계좌 보유내역을 조사해 신호를 가정에 연결"]
    # 화면과 내보낸 파일이 같은 말을 쓴다
    assert got["table"] == labels.ACCOUNT_WORDING and labels.ACCOUNT_SOURCE == SOURCE
    assert labels.wording("EVIDENCE_TYPES", "filing", "account")["label"] == "계좌 보유내역" and labels.wording("TOOLS", "trend", "manager")["label"]
    assert "13F" not in got["help"] and "계좌 주식 보유액" in got["help"]
    assert got["title"] == "단일 종목 비중 한도 · 위탁 계좌 파일 기준"
    # 기준을 확정해 다시 점검: 올린 파일은 이 점검에 저장된 사본을 다시 쓴다(13F 법인 번호를 보내지 않는다)
    assert got["recheck"] is not None
    if got["recheck"]:
        r = got["recheck"]
        assert r["holdings_run"] == doc["result"]["run_id"] and r["manager"] == "" and "manager_cik" not in r and "manager_crd" not in r
    assert got["label"] == "확정하고 같은 파일로 다시 점검"


# ================================================================ 내보낸 파일
def test_exports_say_the_numbers_come_from_the_uploaded_account_file(doc):
    v = report.build_view(doc)
    assert v["mode"] == "account" and v["doc_title"] == "위탁 계좌 정기 점검 메모" and v["subject_label"] == "대상 계좌"
    assert v["manager"] == "시연용 가상 계좌 A (미국 대형주)" and v["cik"] is None and v["crd"] is None and v["synthetic"] is False
    assert v["data_source"] == f"{SOURCE}: sample_account_holdings.csv, 기준일 4개, 136행 · 시연용 예시 파일(가상 계좌)"
    assert v["as_of_text"] == "파일의 최근 기준일"
    assert "13F(운용사 전체) 수치가 아니며" in v["limits"][0] and "수탁은행 원장과 같은지는 이 점검이 확인하지 않았으므로" in v["limits"][0]
    assert any("등록 운용사를 고르지 않은 점검" in x for x in v["limits"])
    assert v["disclaimer"].startswith("이 메모는 담당자가 올린 계좌 보유내역 파일을 바탕으로 한") and "시연용 예시 파일(가상 계좌)" in v["disclaimer"]
    # 근거: 종류·출처·제목(파일 이름과 파일의 행)
    ev = {e["id"]: e for e in v["evidence"]}
    filings = [e for e in ev.values() if e["type"] == "filing"]
    assert filings and all(e["kind"] == "계좌 보유내역" and e["source"] == SOURCE and e["url"] is None for e in filings)
    assert {e["title"] for e in filings} == {"2026년 2분기 계좌 보유내역(올린 파일 sample_account_holdings.csv, 71~104행)",
                                             "2026년 3분기 계좌 보유내역(올린 파일 sample_account_holdings.csv, 105~137행)"}
    assert [e["source"] for e in ev.values() if e["type"] == "compare"] == ["올린 파일 · 코드 계산"]
    assert [e["title"] for e in ev.values() if e["type"] == "manager_search"] == ["점검 대상 계좌: 시연용 가상 계좌 A (미국 대형주)"]
    assert not [e for e in ev.values() if "SEC" in e["source"]]
    assert all("위탁 계좌 파일 기준" in s["kind"] for s in [*v["top_signals"], *v["discarded"]] if "가이드라인" in s["kind"])

    text = docx_text(report.export(doc, "docx")[0])
    assert f"{SOURCE}로 점검한 결과입니다" in text and "올린 파일은 시연용 예시 파일(가상 계좌)입니다" in text
    assert "위탁 계좌 정기 점검 메모" in text and "sample_account_holdings.csv" in text and "105~137행" in text
    assert "운용사 전체 기준" not in text.replace("운용사 전체 기준이고", "") and "SEC CIK" not in text and "개발용 가상 데이터" not in text
    # 13F 는 '이 수치는 13F 가 아니다'라고 밝히는 문장에만 나온다
    for m in re.finditer("13F", text):
        near = text[max(0, m.start() - 60):m.end() + 40]
        assert any(w in near for w in ("수치가 아", "읽지 않았습니다", "기초자산 금액과 다릅니다", "재지 않았습니다", "13F 제출 기한", "13F 포착 비율")), near

    wb = load_workbook(io.BytesIO(report.export(doc, "xlsx")[0]))
    summary = {row[0].value: row[1].value for row in wb["요약"].iter_rows(min_row=2) if row[0].value}
    assert summary["계좌"] == "시연용 가상 계좌 A (미국 대형주)" and summary["올린 파일"] == "sample_account_holdings.csv"
    assert summary["자료 출처"].startswith(SOURCE) and summary["운용사"].startswith("고르지 않음") and summary["문서"] == "위탁 계좌 정기 점검 결과"
    cells = [str(c.value) for ws in wb for row in ws.iter_rows() for c in row if c.value is not None]
    assert any(c == SOURCE for c in cells) and not [c for c in cells if "13F" in c and "수치가 아" not in c and "읽지 않았습니다" not in c
                                                    and "다릅니다" not in c and "재지 않았습니다" not in c]
    name, fallback = report.export_filename(doc, "docx")
    assert name.startswith("점검메모_시연용_가상_계좌_A") and fallback.startswith("DiliGent_")


def test_13f_runs_keep_their_wording(doc):
    """계좌 파일 점검의 말은 그 점검에만 쓴다: 13F 점검의 문서는 그대로다."""
    r = json.loads(json.dumps(doc["result"]))
    r["source"] = {"name": "SEC EDGAR / IAPD", "synthetic": False}
    r["input"].pop("holdings_file")
    assert report._mode(r) == "manager" and report._mode(doc["result"]) == "account"
    assert report._mode({"input": {"source_kind": "account_file"}}) == "account"  # 진행 중 문서(결과가 없을 때)
    assert labels.wording("EVIDENCE_TYPES", "filing", "manager")["label"] == "13F 공시 원문"
    assert labels.wording("SIGNAL_CODES", "MANDATE_BREACH", None) == "가이드라인 한도 수준(운용사 전체 기준)"
    assert report._insight(True, "PASS", "UNVERIFIABLE") == "수치는 기준을 충족했지만, 공시만으로는 확인할 수 없다고 판정했습니다."
    assert report._insight(True, "PASS", "UNVERIFIABLE", "account") == "수치는 기준을 충족했지만, 이번 점검의 자료만으로는 확인할 수 없다고 판정했습니다."
