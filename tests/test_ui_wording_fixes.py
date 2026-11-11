"""QA 지적(2026-11-12) 가운데 화면·내보내기 표기를 고친 것: 분수 대신 말로 적은 숫자, 펀드 모드의 투자설명서 원문 제목,
공시 이름의 대소문자·꼬리표, 문장 속 대문자 회사 이름, 같은 운용사 점검 묶기, 저장하지 않은 검토의 임시 보관, 선정 논리 검사.
화면 함수는 node 로 부르고(브라우저 전역은 빈 값으로 둔다), 같은 규칙을 쓰는 파이썬(diligent/labels.py, report.py)과 맞는지 본다.
"""

import io
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from docx import Document

from diligent import labels as L
from diligent import report

ROOT = Path(__file__).resolve().parent.parent
JS = ROOT / "web" / "assets" / "js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(not NODE or not (JS / "format.js").exists(), reason="node 또는 web 화면이 없음")
STUB = ("globalThis.location = { search: '', hash: '', href: 'http://x/', pathname: '/', hostname: 'x' };"
        "globalThis.document = { querySelector: () => null, documentElement: { classList: { add() {} } } };")

NAMES = ["Cdw Corp", "Ishares Inc", "Stmicroelectronics N V", "Ypf Sociedad Anonima", "Taiwan Semiconductor Manufac",
         "POLEN CAPITAL CLO MANAGEMENT, LLC", "DUQUESNE LIGHT CO /TA", "CDW CORP/DE", "State Street(R) SPDR(R) Portfolio S&P 500(R) ETF",
         "iSHARES TRUST", "KKR & CO L P DEL", "MASTERCARD INCORPORATED", "Alphabet Inc"]
PROSE = ["10X GENOMICS INC(2.6%p), ADVANCED MICRO DEVICES INC(1.8%p)가 끌어올렸고 TESLA INC가 끌어내렸다(E15).",
         "가장 큰 사실은 SPACE EXPLORATION TECHNOLOGIES CORP를 새로 담은 것이며 S&P 500 ETF와 IWV를 견줬다.",
         "공개된 전년과 현재 브로셔 설명서의 명단을 비교했다."]


def _node(script: str):
    out = subprocess.run([NODE, "--input-type=module", "-e", STUB + script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
    return json.loads(out.stdout)


def _imp(name: str) -> str:
    return json.dumps((JS / name).as_uri())


@needs_node
def test_names_and_prose_match_between_screen_and_memo():
    js = _node(f"""
      const F = await import({_imp('format.js')}); const R = await import({_imp('rich.js')});
      const names = {json.dumps(NAMES)}, prose = {json.dumps(PROSE, ensure_ascii=False)};
      console.log(JSON.stringify({{ full: names.map(F.issuerFull), short: names.map(F.issuerName), prose: prose.map(R.plain),
        usd: [808000000, -150000000, 5106870308].map(v => F.usd(v)) }}));""")
    assert js["full"] == [L.issuer_full(n) for n in NAMES]
    assert js["short"] == [L.issuer_name(n) for n in NAMES]
    assert js["prose"] == [L.plain(p) for p in PROSE]
    full = dict(zip(NAMES, js["full"]))
    assert full["Cdw Corp"] == "CDW Corp" and full["Ishares Inc"] == "iShares Inc" and full["iSHARES TRUST"] == "iShares Trust"
    assert full["Stmicroelectronics N V"] == "STMicroelectronics NV" and full["Taiwan Semiconductor Manufac"] == "Taiwan Semiconductor Manufacturing"
    assert full["POLEN CAPITAL CLO MANAGEMENT, LLC"] == "Polen Capital CLO Management, LLC"
    assert full["DUQUESNE LIGHT CO /TA"] == "Duquesne Light Co" and full["CDW CORP/DE"] == "CDW Corp"
    assert full["State Street(R) SPDR(R) Portfolio S&P 500(R) ETF"] == "State Street SPDR Portfolio S&P 500 ETF"
    assert "10X Genomics(2.6%p)" in js["prose"][0] and "Tesla가" in js["prose"][0] and "INC" not in js["prose"][0]
    assert "Space Exploration Technologies를" in js["prose"][1] and "S&P 500 ETF" in js["prose"][1]
    assert "핵심 인력 설명서" in js["prose"][2] and "브로셔 설명서" not in js["prose"][2]
    assert js["usd"] == ["8.1억 달러", "−1.5억 달러", "51.1억 달러"]       # 1억 이상은 소수 한 자리로 맞춘다


@needs_node
def test_sidebar_groups_one_manager_and_shows_short_names():
    runs = [
        {"run_id": "20261112-005330-aaaaaa", "manager": "Akre Capital Management LLC", "mode": "manager", "created_at": "2026-11-11T15:56:54+00:00", "status": "completed"},
        {"run_id": "20261111-202014-bbbbbb", "manager": "Akre Capital Management", "mode": "manager", "created_at": "2026-11-11T11:26:27+00:00", "status": "completed"},
        {"run_id": "20261111-101456-cccccc", "manager": "AKRE CAPITAL MANAGEMENT, L.L.C.", "mode": "manager", "created_at": "2026-11-11T01:18:34+00:00", "status": "completed"},
        {"run_id": "20261112-010549-dddddd", "manager": "Invesco NASDAQ 100 ETF(QQQM)", "mode": "fund", "created_at": "2026-11-11T16:09:36+00:00", "status": "completed"},
        {"run_id": "20261111-133800-eeeeee", "manager": "Invesco QQQ Trust, Series 1(QQQ)", "mode": "fund", "created_at": "2026-11-11T04:45:47+00:00", "status": "completed"},
        # 서버가 식별 번호를 주면 이름이 달라도 한 묶음(같은 CIK)
        {"run_id": "20261110-000000-ffffff", "manager": "Akre Capital Mgmt", "mode": "manager", "cik": 1112520, "created_at": "2026-11-10T01:00:00+00:00", "status": "completed"},
        {"run_id": "20261110-000001-gggggg", "manager": "Akre Capital Management", "mode": "manager", "cik": 1112520, "created_at": "2026-11-10T00:00:00+00:00", "status": "completed"},
    ]
    got = _node(f"""
      const S = await import({_imp('views/shell.js')});
      const g = S.groupByManager({json.dumps(runs)});
      console.log(JSON.stringify({{ sizes: g.map(x => [x[0].manager, x.length]), names: g.map(x => S.listName(x[0])) }}));""")
    sizes = dict(got["sizes"])
    assert sizes["Akre Capital Management LLC"] == 5 and len(got["sizes"]) == 3
    assert {"name": "Invesco QQQ Trust, Series 1", "ticker": "QQQ"} in got["names"]
    assert {"name": "Akre Capital Management", "ticker": None} in got["names"]


@needs_node
def test_unsaved_review_is_kept_per_run_and_thesis_filler_is_refused():
    got = _node(f"""
      const D = await import({_imp('drafts.js')}); const N = await import({_imp('views/newrun.js')});
      const saved = {{ S1: {{ decision: 'approve', memo: 'ok', at: 't' }} }};
      const now = {{ S1: {{ decision: 'approve', memo: 'ok ' }}, S2: {{ decision: 'reject', memo: '' }} }};
      console.log(JSON.stringify({{ changes: D.reviewChanges(now, saved), same: D.hasChanges({{ S1: {{ decision: 'approve', memo: 'ok' }} }}, saved),
        merged: D.withDraft(saved, {{ S2: {{ decision: 'reject', memo: 'x' }} }}),
        filler: N.thesisProblem('아'.repeat(21)), short: N.thesisProblem('장기 보유'),
        ok: N.thesisProblem('집중 투자, 장기 보유, 레버리지 미사용') }}));""")
    assert got["changes"] == {"S2": {"decision": "reject", "memo": ""}} and got["same"] is False
    assert got["merged"]["S1"]["decision"] == "approve" and got["merged"]["S2"] == {"decision": "reject", "memo": "x"}
    assert "되풀이" in got["filler"] and "20자 이상" in got["short"] and "지금 5자" in got["short"] and got["ok"] is None


def _docx_text(body: bytes) -> str:
    d = Document(io.BytesIO(body))
    return "\n".join([p.text for p in d.paragraphs] + [c.text for t in d.tables for r in t.rows for c in r.cells])


QQQM = ROOT / "tests" / "fixtures" / "fund_runs" / "20261112-010549-f2ed83.json"   # 선정 논리를 비워 투자설명서(497K) 원문으로 점검한 펀드 실행(저장소에 고정)


@pytest.mark.skipif(not QQQM.exists(), reason="펀드 실행이 없음")
def test_fund_memo_names_the_prospectus_text_and_writes_counts_in_words():
    doc = json.loads(QQQM.read_text(encoding="utf-8"))
    text = _docx_text(report.export(doc, "docx")[0])
    assert "투자설명서에 적힌 투자 목표·전략(497K)" in text and "담당자가 입력한 선정 논리" not in text
    assert "이하 주요 위험 설명은 싣지 않았습니다" in text
    assert "12개월 중 7개월" in text and "공시 분기 3개 중 2개" in text and "숫자 27개 모두 출처 확인" in text
    assert not re.search(r"(?<![\d.\-/])\d{1,3}/\d{1,3}(?:개월|개)?(?![\d/])", text)


def test_grounding_kpi_has_no_bare_fraction():
    assert report._grounding_kpi({"checked": 35, "matched": 35}) == ("100%", "숫자 35개 모두 출처 확인")
    assert report._grounding_kpi({"checked": 35, "matched": 33}) == ("94%", "숫자 35개 중 33개 출처 확인")
    assert report._grounding_kpi(None)[1] == "수치 대조 기록 없음"
