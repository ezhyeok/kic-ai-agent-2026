"""두 번째 QA 지적 사항의 회귀 시험.

- 다시 보기(api.js): 링크가 가리킨 실행만 배속으로 다시 보여 주고, 끝나거나 다른 실행으로 옮기면 주소의 ?replay 를 지운다.
- 남은 신호의 이름과 방향별 개수: 화면 타일·브리프 머리·Word·Excel 이 "반대 측 검증을 거쳐 남은 신호"와 "어긋남 4 · 판단 보류 1"을 쓴다.
- 운용사 현황의 핵심 신호: 관찰대상·심층 점검 권고면 선정 논리와 어긋나는 신호.
- 신호 종류의 중립 이름(뒷받침하는 신호, 기준을 충족한 수치), 에이전트 제안 기준, 법인명, 투자설명서 영문 인용.
- 펀드 내보내기: 공시 이력이 짧은 펀드는 점검 구간으로, 같은 지수 ETF 와 견주면 추적 차이로 적는다.
"""

import copy
import html
import io
import json
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest
from openpyxl import load_workbook

from diligent import labels as L
from diligent import portfolio, report

ROOT = Path(__file__).resolve().parent.parent
JS = ROOT / "web" / "assets" / "js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(not NODE or not (JS / "api.js").exists(), reason="node 또는 web 화면이 없음")
DEMO = ROOT / "demo_runs"
AKRE = DEMO / "20261111-101456-2d5ed2.json"     # 남은 신호 5건: 어긋남 4 · 판단 보류 1
AKRE_SUP = DEMO / "20261111-092402-17116d.json"  # S1 단일 종목 비중 신호가 선정 논리를 뒷받침
QQQ = DEMO / "20261111-133800-191903.json"       # 공시 이력이 짧아 최근 1년이 없는 펀드
VOO = DEMO / "20261111-134602-c8d215.json"       # 같은 지수(S&P 500)를 따르는 IVV 와 견준 펀드
needs_demo = pytest.mark.skipif(not all(p.exists() for p in (AKRE, AKRE_SUP, QQQ, VOO)), reason="시연 실행이 없음")


def _node(script: str):
    out = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
    return json.loads(out.stdout.strip().splitlines()[-1])


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _docx_text(body: bytes) -> str:
    z = zipfile.ZipFile(io.BytesIO(body))
    return html.unescape(" ".join(re.findall(r"<w:t(?: [^>]*)?>([^<]*)</w:t>", z.read("word/document.xml").decode("utf-8"))))


def _rows(ws) -> list[dict]:
    head = [c.value for c in ws[1]]
    return [dict(zip(head, (c.value for c in row))) for row in ws.iter_rows(min_row=2)]


# ---------------------------------------------------------------- 다시 보기
_REPLAY_STUB = """
  const calls = [], fetched = [];
  const setUrl = u => { globalThis.location = new URL(u, 'http://127.0.0.1'); };
  setUrl(%(url)s);
  globalThis.history = { state: null, replaceState(s, t, u) { calls.push(u); setUrl(u); } };
  const doc = id => ({ result: { run_id: id, status: 'completed', created_at: '2026-11-11T01:18:00+00:00',
                                 input: { manager: 'Akre', thesis: 't' }, brief: { overall: { recommendation: 'MAINTAIN' } } },
                       events: [{ t: 0.1, kind: 'phase', name: 'decompose' }, { t: 0.2, kind: 'text', agent: 'decomposer', text: '가정을 나눈다' }] });
  globalThis.fetch = async url => {
    fetched.push(String(url));
    const id = /\\/api\\/runs\\/([\\w-]+)/.exec(String(url))[1];
    return new Response(JSON.stringify(doc(id)), { status: 200, headers: { 'content-type': 'application/json' } });
  };
  const api = await import(%(api)s + '?' + Math.random());
"""


def _replay(url: str, body: str):
    return _node(_REPLAY_STUB % {"url": json.dumps(url), "api": json.dumps((JS / "api.js").as_uri())} + body)


@needs_node
def test_replay_plan_and_address_cleanup_helpers():
    got = _replay("http://127.0.0.1/", """
      console.log(JSON.stringify({
        plan: api.replayPlan('https://x.app/?replay=20&dev=1#/runs/r1/activity'),
        home: api.replayPlan('https://x.app/?replay=20#/'),
        bad: api.replayPlan('https://x.app/?replay=abc#/runs/r1'),
        none: api.replayPlan('https://x.app/#/runs/r1'),
        clean: api.withoutReplay('https://x.app/?replay=20&dev=1#/runs/r1/activity'),
        cleanOnly: api.withoutReplay('https://x.app/?replay=20#/runs/r1'),
        nothing: api.withoutReplay('https://x.app/?dev=1#/runs/r1'),
      }));""")
    assert got["plan"] == {"speed": 20, "target": "r1"}
    assert got["home"] == {"speed": 0, "target": None} and got["bad"] == {"speed": 0, "target": None}
    assert got["none"] is None
    assert got["clean"] == "/?dev=1#/runs/r1/activity" and got["cleanOnly"] == "/#/runs/r1" and got["nothing"] is None


@needs_node
def test_replay_plays_only_the_linked_run_and_clears_the_address_when_it_ends():
    got = _replay("http://127.0.0.1/?replay=1000&dev=1#/runs/r1/activity", """
      const first = await api.getRun('r1');
      const seen = [];
      const ended = new Promise(res => api.followRun('r1', { onEvent: e => seen.push(e.kind), onEnd: res }));
      const during = api.replayInfo('r1');
      const urlDuring = location.href;
      await ended;
      const n = fetched.length;
      const after = await api.getRun('r1');
      console.log(JSON.stringify({
        firstStatus: first.result.status, firstEvents: first.events.length, during, urlDuring,
        seen, calls, ended: api.replayEnded('r1'), info: api.replayInfo('r1'),
        afterStatus: after.result.status, refetched: fetched.length > n, fullFetch: fetched[0],
      }));""")
    assert got["firstStatus"] == "running" and got["firstEvents"] == 0
    assert got["during"]["speed"] == 1000 and got["during"]["createdAt"] == "2026-11-11T01:18:00+00:00"
    assert "replay=1000" in got["urlDuring"]                       # 다시 보는 동안은 주소를 그대로 둔다(새로 고치면 다시 본다)
    assert got["seen"] == ["phase", "text"]
    assert got["calls"] == ["/?dev=1#/runs/r1/activity"]            # 끝나면 ?replay 만 지운다(다른 쿼리와 화면 주소는 그대로)
    assert got["ended"] is True and got["info"] is None
    assert got["afterStatus"] == "completed" and got["refetched"] is False   # 받아 둔 저장본을 바로 연다
    assert "parts=summary" not in got["fullFetch"]                 # 다시 보기는 실행 기록 전체를 받는다


@needs_node
def test_opening_another_run_ends_the_replay_and_opens_the_saved_result_at_once():
    got = _replay("http://127.0.0.1/?replay=20#/runs/r1/activity", """
      const other = await api.getRun('r2');
      const back = await api.getRun('r1');
      api.startReplay('r3', 20);                                     // 소개 화면의 링크: 주소를 바꾸지 않고 앱 안에서
      const r3 = await api.getRun('r3');
      const r4 = await api.getRun('r4');
      console.log(JSON.stringify({ other: other.result.status, back: back.result.status, calls, fetched,
                                   r3: r3.result.status, r4: r4.result.status, info3: api.replayInfo('r3') }));""")
    assert got["other"] == "completed" and got["back"] == "completed"   # 다른 실행도, 돌아온 실행도 '실행 중'으로 꾸미지 않는다
    assert got["calls"] == ["/#/runs/r1/activity"]
    assert got["fetched"][0].endswith("/api/runs/r2?parts=summary")     # 다른 실행은 가벼운 문서로 바로 연다(기록 전체를 받지 않는다)
    assert got["r3"] == "running" and got["r4"] == "completed" and got["info3"] is None


@needs_node
def test_replay_address_without_a_run_is_cleared_on_load():
    got = _replay("http://127.0.0.1/?replay=20#/", """
      const r = await api.getRun('r1');
      console.log(JSON.stringify({ calls, status: r.result.status }));""")
    assert got == {"calls": ["/#/"], "status": "completed"}


# ---------------------------------------------------------------- 남은 신호: 이름과 방향별 개수
@needs_node
def test_remaining_signal_split_and_neutral_kind_names_match_python():
    got = _node(f"""
      globalThis.location = new URL('http://127.0.0.1/');
      const L = await import({json.dumps((JS / 'labels.js').as_uri())});
      const B = await import({json.dumps((JS / 'views' / 'brief.js').as_uri())});
      const sig = (code, direction) => ({{ raw: {{ code, facts: {{}} }}, direction, kind: L.signalKindOf(code, 'manager') }});
      const pass = [{{ key: 'max_position_weight', status: L.CHECK_STATUS.PASS }}];
      const fail = [{{ key: 'max_position_weight', status: L.CHECK_STATUS.FAIL }}];
      const dirs = ['CONTRADICTS', 'UNCERTAIN', 'CONTRADICTS', 'SUPPORTS', null, 'CONTRADICTS', 'CONTRADICTS'];
      console.log(JSON.stringify({{
        remaining: L.REMAINING_SIGNALS, category: L.SIGNAL_CATEGORY, metric: L.SIGNAL_METRIC,
        split: L.directionSplit(dirs.map(direction => ({{ direction }}))).map(p => [p.label, p.count, p.tone]),
        text: L.directionSplitText(dirs.map(direction => ({{ direction }}))), none: L.directionSplitText([{{}}]),
        supports: B.signalKind(sig('SINGLE_NAME_HEAVY', 'SUPPORTS'), [], 'manager'),
        passed: B.signalKind(sig('SINGLE_NAME_HEAVY', 'UNCERTAIN'), pass, 'manager'),
        failed: B.signalKind(sig('SINGLE_NAME_HEAVY', 'CONTRADICTS'), fail, 'manager'),
        fundLate: L.signalKindLabel('LATE_FILING', 'fund', true), mandate: B.signalKind(sig('MANDATE_BREACH', 'SUPPORTS'), [], 'manager'),
      }}));""")
    assert got["remaining"] == L.REMAINING_SIGNALS == "반대 측 검증을 거쳐 남은 신호"
    assert got["category"] == L.SIGNAL_CATEGORY and got["metric"] == L.SIGNAL_METRIC
    assert got["split"] == [["어긋남", 4, "bad"], ["판단 보류", 1, "warn"], ["뒷받침", 1, "good"]]
    assert got["text"] == "어긋남 4 · 판단 보류 1 · 뒷받침 1" == L.direction_split_text(
        ["CONTRADICTS", "UNCERTAIN", "CONTRADICTS", "SUPPORTS", None, "CONTRADICTS", "CONTRADICTS"])
    assert got["none"] == "" == L.direction_split_text([None])
    assert got["supports"] == got["passed"] == "단일 종목 비중" and got["failed"] == "단일 종목 비중 높음"
    assert got["fundLate"] == L.signal_kind_label("LATE_FILING", "fund", True) == "N-PORT 제출 시기"
    assert got["mandate"] == "가이드라인 한도 수준(운용사 전체 기준)"   # 이름이 이미 중립인 종류는 그대로


@needs_node
def test_portfolio_key_signal_is_a_contradicting_one_for_watch_and_review_rows():
    s = lambda i, d, rt="UPHOLD": {"id": i, "headline": i, "direction": d, "redteam": rt}  # noqa: E731
    sup, con_down, con_up, unc = s("S1", "SUPPORTS"), s("S2", "CONTRADICTS", "DOWNGRADE"), s("S3", "CONTRADICTS"), s("S4", "UNCERTAIN")
    rows = {
        "watch": {"recommendation": "WATCH", "signals": [sup, con_down], "top_signal": sup},       # 예전 서버가 고른 뒷받침 신호
        "review": {"recommendation": "REVIEW", "signals": [con_down, con_up, sup], "top_signal": con_down},
        "maintain": {"recommendation": "MAINTAIN", "signals": [unc, sup], "top_signal": unc},
        "watch_none": {"recommendation": "WATCH", "signals": [unc], "top_signal": unc},
    }
    got = _node(f"""
      globalThis.location = new URL('http://127.0.0.1/');
      const P = await import({json.dumps((JS / 'views' / 'portfolio.js').as_uri())});
      const rows = {json.dumps(rows)};
      console.log(JSON.stringify({{
        key: Object.fromEntries(Object.entries(rows).map(([k, r]) => [k, P.keySignal(r)?.id])),
        names: [P.rowName({{ manager: '브리지워터', legal_name: 'BRIDGEWATER ASSOCIATES, LP' }}), P.rowName({{ manager: 'Akre' }}),
                P.rowName({{ manager: 'QQQ', mode: 'fund', legal_name: 'X' }})],
      }}));""")
    assert got["key"] == {"watch": "S2", "review": "S2", "maintain": "S4", "watch_none": "S4"}
    assert got["names"] == ["Bridgewater Associates, LP", "Akre", "QQQ"]
    # 서버도 같은 규칙: 관찰·심층 권고면 반박에도 유지된 어긋나는 신호가 먼저, 없으면 첫 어긋나는 신호
    assert portfolio._top_signal([sup, con_down], "WATCH")["id"] == "S2"
    assert portfolio._top_signal([con_down, con_up, sup], "REVIEW")["id"] == "S3"
    assert portfolio._top_signal([unc, sup], "MAINTAIN")["id"] == "S4"
    assert portfolio._top_signal([unc], "WATCH")["id"] == "S4"


@needs_node
def test_legal_name_prospectus_cut_and_quote_split():
    statement = ('S&P 500 지수의 투자 성과를 추종한다. "The Fund seeks to track the investment results of the S&P 500 '
                 '(the “ Underlying Index ”)." (기준 수치는 담당자 확인 필요)')
    thesis = "Investment Objective: track the index. " * 8 + "\n\nSummary of Principal Risks: Market Risk. Index Risk."
    got = _node(f"""
      globalThis.location = new URL('http://127.0.0.1/');
      const R = await import({json.dumps((JS / 'views' / 'run.js').as_uri())});
      const S = await import({json.dumps((JS / 'views' / 'shell.js').as_uri())});
      const A = await import({json.dumps((JS / 'views' / 'assumptions.js').as_uri())});
      console.log(JSON.stringify({{
        legal: R.legalName({{ manager: '브리지워터', focus: {{ name: 'BRIDGEWATER ASSOCIATES, LP' }} }}),
        same: R.legalName({{ manager: 'Akre Capital Management', focus: {{ name: 'AKRE CAPITAL MANAGEMENT LLC' }} }}),
        old: R.legalName({{ manager: 'Akre', focus: {{}} }}), fund: R.legalName({{ manager: 'QQQ', mode: 'fund', focus: {{ name: 'X' }} }}),
        list: S.listName({{ manager: '브리지워터', legal_name: 'BRIDGEWATER ASSOCIATES, LP' }}).name,
        listOld: S.listName({{ manager: 'Akre Capital Management, L.L.C.' }}).name,
        split: A.splitQuote({json.dumps(statement, ensure_ascii=False)}),
        korean: A.splitQuote('운용사는 "장기 보유를 중시한다고 여러 번 설명한" 곳이다'),
        cut: A.prospectusText({json.dumps(thesis)}), short: A.prospectusText('Principal Risks: early.'),
      }}));""")
    assert got["legal"] == "Bridgewater Associates, LP"
    assert got["same"] is None and got["old"] is None and got["fund"] is None
    assert got["list"] == "Bridgewater Associates" and got["listOld"] == "Akre Capital Management"
    assert got["split"] == {"text": "S&P 500 지수의 투자 성과를 추종한다. (기준 수치는 담당자 확인 필요)",
                            "quote": "The Fund seeks to track the investment results of the S&P 500 (the “ Underlying Index ”)."}
    assert got["korean"] is None
    assert got["cut"]["cut"] is True and "Principal Risks" not in got["cut"]["text"] and got["cut"]["text"].endswith("track the index.")
    body = report.build_view({"result": {"input": {"mode": "fund", "thesis": thesis, "manager": "IVV",
                                                   "thesis_source": {"kind": "prospectus"}}}})["thesis"]
    assert body == thesis                                                      # Word 는 그릴 때 같은 자리에서 자른다(_prospectus_body)
    assert report._prospectus_body(thesis).startswith(got["cut"]["text"] + "\n(이하 주요 위험 설명은 싣지 않았습니다.")
    assert got["short"] == {"text": "Principal Risks: early.", "cut": False}      # 위험 설명이 맨 앞이면 자르지 않는다(Word 와 같다)


# ---------------------------------------------------------------- Word·Excel
@needs_demo
def test_exports_name_remaining_signals_with_the_direction_split():
    doc = _load(AKRE)
    text = _docx_text(report.export(doc, "docx")[0])
    assert "반대 측 검증을 거쳐 남은 신호" in text and "어긋남 4 · 판단 보류 1" in text
    assert "선정 논리와 어긋나는 신호" not in text
    wb = load_workbook(io.BytesIO(report.export(doc, "xlsx")[0]))
    summary = {r["항목"]: r["내용"] for r in _rows(wb["요약"])}
    assert summary["반대 측 검증을 거쳐 남은 신호"] == 5 and summary["남은 신호의 방향"] == "어긋남 4 · 판단 보류 1"


@needs_demo
def test_exports_use_a_neutral_kind_for_a_supporting_signal():
    doc = _load(AKRE_SUP)
    wb = load_workbook(io.BytesIO(report.export(doc, "xlsx")[0]))
    kinds = {r["번호"]: r["신호 종류"] for r in _rows(wb["신호"]) if r["구분"] == "남은 신호"}
    assert kinds["S1"] == "단일 종목 비중"                         # 선정 논리를 뒷받침하는 신호
    assert "단일 종목 비중 높음" not in _docx_text(report.export(doc, "docx")[0])


@needs_demo
def test_exports_use_the_legal_name_when_it_differs_from_the_typed_name():
    doc = copy.deepcopy(_load(AKRE))
    doc["result"]["input"]["manager"] = "아크레"
    doc["result"].setdefault("focus", {})["name"] = "AKRE CAPITAL MANAGEMENT LLC"
    view = report.build_view(doc)
    assert view["manager"] == "Akre Capital Management LLC" and view["typed_name"] == "아크레"
    text = _docx_text(report.export(doc, "docx")[0])
    assert "대상 운용사 Akre Capital Management LLC" in text and "입력한 이름 아크레 → Akre Capital Management LLC" in text
    wb = load_workbook(io.BytesIO(report.export(doc, "xlsx")[0]))
    summary = {r["항목"]: r["내용"] for r in _rows(wb["요약"])}
    assert summary["운용사"] == "Akre Capital Management LLC" and summary["입력한 이름"] == "아크레"
    assert report.export(doc, "docx")[1].startswith("점검메모_Akre_Capital_Management_LLC_")
    # 입력한 이름과 같은 법인(법인 형태·대소문자만 다름)이거나 예전 실행이면 그대로
    same = copy.deepcopy(_load(AKRE))
    same["result"].setdefault("focus", {})["name"] = "AKRE CAPITAL MANAGEMENT LLC"
    assert report.build_view(same)["typed_name"] == "" and report.build_view(same)["manager"] == same["result"]["input"]["manager"]


@needs_demo
def test_fund_exports_fall_back_to_the_review_window_when_a_year_is_missing():
    doc = _load(QQQ)
    text = _docx_text(report.export(doc, "docx")[0])
    for want in ("점검 구간 QQQ", "+27.6%", "공개 공시 3건뿐이라 1년 비교 없음", "벤치마크 대비 차이", "3개월 중 3개월", "공시 분기 3개 중 2개"):
        assert want in text, want
    assert "최근 1년 QQQ" not in text and "None" not in text
    wb = load_workbook(io.BytesIO(report.export(doc, "xlsx")[0]))
    perf = {r["항목"]: r for r in _rows(wb["성과"])}
    assert perf["점검 구간 QQQ 수익률"]["값"] == pytest.approx(0.2764)
    assert perf["점검 구간 QQQ 수익률"]["설명"].startswith("2026년 4월~2026년 6월 · 공개 공시 3건뿐이라 1년 비교 없음")
    assert perf["벤치마크보다 높았던 달"]["값"] == 3 and perf["벤치마크보다 높았던 달"]["설명"] == "비교한 달 3개"
    strings = " ".join(str(v) for r in perf.values() for v in r.values() if v is not None)
    assert "None" not in strings and "~ ·" not in strings and not strings.startswith("~")


@needs_demo
def test_fund_exports_call_a_same_index_comparison_a_tracking_difference():
    doc = _load(VOO)
    body = report.export(doc, "docx")[0]
    text = _docx_text(body)
    for want in ("최근 1년 VOO", "같은 기간 IVV", "두 ETF의 차이(추적 차이)", "같은 S&P 500 지수 · 보수·운용 방식 차이",
                 "달별 차이가 가장 컸던 달", "2026년 3월 · 12개월 평균 0.00%p", "같은 지수를 따르는 두 ETF의 추적 차이"):
        assert want in text, want
    for gone in ("벤치마크 대비 차이(시장 비교)", "벤치마크보다 높았던", "시장 비교 · 투자설명서의 약속이 아님"):
        assert gone not in text, gone
    wb = load_workbook(io.BytesIO(report.export(doc, "xlsx")[0]))
    perf = {r["항목"]: r for r in _rows(wb["성과"])}
    assert "두 ETF의 차이(추적 차이)" in perf and "달별 차이가 가장 컸던 달" in perf
    assert not any("벤치마크보다 높았던" in k or "높았던 분기" in k for k in perf)
    assert perf["두 ETF의 차이(추적 차이)"]["값"].__abs__() < 0.001
