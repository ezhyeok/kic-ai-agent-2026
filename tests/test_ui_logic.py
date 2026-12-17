"""화면의 순수 함수(브라우저 없이 node 로 부른다): 공개 주소의 남은 실행 수, 점검 시작이 거절됐을 때의 안내, 다른 실행으로 건너가는
링크를 달지(보관된 지난 점검). 거절 문구는 서버가 실제로 보내는 문장(diligent/public_limits.py, diligent/server.py)으로 시험한다:
서버 문구가 바뀌어 화면이 알아보지 못하면 여기서 걸린다.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import diligent.server as server
from diligent.public_limits import LimitError, PublicLimits

ROOT = Path(__file__).resolve().parent.parent
JS = ROOT / "web" / "assets" / "js"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE or not (JS / "wording.js").exists(), reason="node 또는 web 화면이 없음")


def _node(script: str):
    out = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
    return json.loads(out.stdout)


def _limit_message(limits: PublicLimits, code=None) -> tuple[int, str]:
    try:
        limits.check({}, code)
    except LimitError as e:
        return e.status, e.message
    raise AssertionError("거절되지 않음")


def _server_messages(monkeypatch) -> dict:
    per_ip = PublicLimits(daily=10, per_ip=2)
    per_ip.take({})
    per_ip.take({})
    monkeypatch.chdir(ROOT)
    monkeypatch.delenv("DILIGENT_PUBLIC_PORT", raising=False)
    monkeypatch.delenv("DILIGENT_MAX_ACTIVE_RUNS", raising=False)
    monkeypatch.setattr(server, "ACTIVE", {"busy": object()})
    busy = TestClient(server.app).post("/api/runs", json={"manager": "x", "thesis": "y", "source": "fixture"})
    assert busy.status_code == 429
    return {
        "code_missing": _limit_message(PublicLimits(code="open-sesame")),
        "code_wrong": _limit_message(PublicLimits(code="open-sesame"), "wrong"),
        "daily": _limit_message(PublicLimits(daily=0)),
        "per_ip": _limit_message(per_ip),
        "busy": (429, busy.json()["detail"]),
        "gate": (403, "forbidden"),                      # 앞단 비밀 헤더 검사(OriginGate)의 영문 응답
        "server_error": (502, ""),
        "bad_input": (400, "SPY는 N-PORT를 내지 않는 단위형 투자신탁입니다. IVV나 VOO를 고르십시오."),
    }


def test_start_failures_become_korean_next_steps(monkeypatch):
    msgs = _server_messages(monkeypatch)
    cases = {k: {"status": s, "detail": d if any("가" <= ch <= "힣" for ch in d) else ""} for k, (s, d) in msgs.items()}
    cases["network"] = {}                                 # 연결 실패(fetch 가 던진 오류에는 상태가 없다)
    got = _node(f"""
      const W = await import({json.dumps((JS / 'wording.js').as_uri())});
      const cases = {json.dumps(cases, ensure_ascii=False)};
      console.log(JSON.stringify(Object.fromEntries(Object.entries(cases).map(([k, e]) => [k, W.startFailure(e, {{ perIp: 2 }})]))));""")
    kinds = {k: v["kind"] for k, v in got.items()}
    assert kinds == {"code_missing": "code", "code_wrong": "code", "daily": "quota", "per_ip": "quota", "busy": "busy",
                     "gate": "forbidden", "server_error": "network", "bad_input": "other", "network": "network"}
    assert got["code_missing"]["field"] == "code" and got["code_missing"]["title"] == "접근 코드가 필요합니다."
    assert got["code_wrong"]["title"] == "접근 코드가 맞지 않습니다."
    assert "하루 2회" in got["per_ip"]["text"] and "저장된 점검 결과는 계속 볼 수 있습니다." in got["per_ip"]["text"]
    assert got["daily"]["title"] == "오늘 공개 시연의 실행 횟수를 모두 썼습니다."
    assert got["bad_input"]["text"] == msgs["bad_input"][1] and got["bad_input"]["title"] == ""
    for k, v in got.items():                              # 영문 응답·상태 번호는 보이지 않는다
        shown = v["title"] + " " + v["text"]
        assert "forbidden" not in shown and not any(str(n) in shown for n in (403, 429, 502)), k
        assert any("가" <= ch <= "힣" for ch in shown), k


def test_runs_left_and_run_links():
    got = _node(f"""
      const W = await import({json.dumps((JS / 'wording.js').as_uri())});
      const M = await import({json.dumps((JS / 'mode.js').as_uri())});
      const runs = [{{ run_id: 'r1' }}];
      console.log(JSON.stringify({{
        left: [null, {{ public: false, global_left: null }}, {{ public: true, global_left: 18, per_ip_left: 2 }},
               {{ public: true, global_left: 0, per_ip_left: 2 }}, {{ public: true, global_left: 5, per_ip_left: null }}].map(W.runsLeft),
        available: [M.runAvailable('r1', null), M.runAvailable('r1', []), M.runAvailable('r1', runs),
                    M.runAvailable('r1', runs, false), M.runAvailable('r2', [], true), M.runAvailable(null, runs)],
        open: [M.canOpenRun('r1', null), M.canOpenRun('r1', runs), M.canOpenRun('r2', runs)],
        archived: M.ARCHIVED_RUN,
      }}));""")
    assert got["left"] == [None, None, 2, 0, 5]
    # 서버가 알려 준 값(available)이 먼저, 없으면 실행 목록. 목록을 받는 중이면 모른다(null)
    assert got["available"] == [None, False, True, False, True, False]
    assert got["open"] == [True, True, False]
    assert got["archived"] == "지난 점검 기록(보관됨)"


def test_manager_picker_keeps_shown_candidates_in_place_while_statuses_fill_in():
    """운용사 찾기: 첫 응답(로컬 색인)에 보인 후보는 13F 확인이 끝나 다시 받은 응답에서도 제자리에 둔다. 뒤늦게 온 후보는 자기 묶음 끝에."""
    got = _node(f"""
      globalThis.location = new URL('http://127.0.0.1/');            // api.js 가 주소의 replay 값을 읽는다
      const P = await import({json.dumps((JS / 'views' / 'newrun-picker.js').as_uri())});
      const first = {{ query: 'duq', candidates: [
        {{ key: 'cik:1536411', group: 'filer', status: 'pending', selectable: false }},
        {{ key: 'crd:7', group: 'adviser', status: 'no_edgar', selectable: false }}] }};
      const later = {{ query: 'DUQ', candidates: [                     // 서버가 뒤늦게 찾은 제출 법인을 앞에 두었다
        {{ key: 'cik:99', group: 'filer', status: 'ready', selectable: true }},
        {{ key: 'cik:1536411', group: 'filer', status: 'ready', selectable: true }},
        {{ key: 'crd:7', group: 'adviser', status: 'no_edgar', selectable: false }},
        {{ key: 'cik:5', group: 'other', status: 'no_13f', selectable: false }}] }};
      const byName = {{ query: 'duq', candidates: [{{ key: 'a', group: null, status: 'no_13f', selectable: false }},
                                                 {{ key: 'b', group: null, status: 'pending', selectable: false }},
                                                 {{ key: 'c', group: null, status: 'ready', selectable: true }}] }};
      console.log(JSON.stringify({{
        kept: P.keepOrder(first, later).candidates.map(c => c.key + ' ' + c.status),
        otherQuery: P.keepOrder({{ ...first, query: 'duqu' }}, later).candidates.map(c => c.key),
        groups: P.candidateGroups(later.candidates).map(g => [g.id, g.label, g.items.length]),
        byName: P.candidateGroups(byName.candidates).map(g => [g.id, g.items.map(c => c.key)]),
      }}));""")
    assert got["kept"] == ["cik:1536411 ready", "cik:99 ready", "crd:7 no_edgar", "cik:5 no_13f"]
    assert got["otherQuery"] == ["cik:99", "cik:1536411", "crd:7", "cik:5"]  # 다른 검색어의 응답은 서버 순서 그대로
    assert got["groups"] == [["filer", "13F를 내는 운용사", 2], ["adviser", "SEC 등록 투자자문사(최근 13F 없음)", 1],
                             ["other", "그 밖의 법인·개인", 1]]
    assert got["byName"] == [["ok", ["c"]], ["wait", ["b"]], ["no", ["a"]]]  # 예전 방식 응답(group 없음)은 상태로 묶는다


def test_manager_picker_stale_options_and_typed_names_that_cannot_start():
    """운용사 찾기: 글을 고친 뒤 새 응답이 오기 전에는 지난 검색어의 후보를 고를 수 없다(빠른 Enter 로 엉뚱한 법인을 고르지 않게).
    새 점검: 목록에서 고르지 않은 이름이 영문 글자가 없거나 맞는 최근 13F 제출 법인이 없으면(resolution none) 시작하지 않는다."""
    got = _node(f"""
      globalThis.location = new URL('http://127.0.0.1/');
      const P = await import({json.dumps((JS / 'views' / 'newrun-picker.js').as_uri())});
      const N = await import({json.dumps((JS / 'views' / 'newrun.js').as_uri())});
      const weitz = {{ query: 'Weitz', candidates: [{{ key: 'cik:1', selectable: true }}] }};
      const form = {{ mode: 'manager', manager: '', thesis: '소수의 우량 성장주를 오래 보유하는 운용사라서 선정했다.', limit: '', asOf: '', source: 'sec' }};
      const none = {{ query: 'Sequoia  Heritage', candidates: [], resolution: {{ status: 'none' }} }};
      console.log(JSON.stringify({{
        fresh: [P.freshFor(weitz, 'weitz'), P.freshFor(weitz, ' WEITZ '), P.freshFor(weitz, 'gardner'), P.freshFor(null, 'x')],
        pickable: [P.pickable(weitz.candidates[0]), P.pickable(weitz.candidates[0], true), P.pickable({{ selectable: false }})],
        korean: N.validate({{ ...form, manager: '브리지워터' }}, null, null).manager || null,
        none: N.validate({{ ...form, manager: 'Sequoia Heritage' }}, null, none).manager || null,
        noneOtherQuery: N.validate({{ ...form, manager: 'Sequoia Heritage Fund' }}, null, none).manager || null,
        picked: N.validate({{ ...form, manager: '브리지워터' }}, {{ cik: 1, name: 'X' }}, null).manager || null,
        pending: N.typedNameProblem('Bridgewater', {{ query: 'Bridgewater', resolution: {{ status: 'pending' }} }}),
        english: N.ENGLISH_ONLY,
      }}));""")
    assert got["fresh"] == [True, True, False, False]
    assert got["pickable"] == [True, False, False]
    assert got["korean"].startswith("영문 이름으로 찾아 주십시오. SEC 공시는 영문 이름만 씁니다.")
    assert got["english"] == server.resolve.ENGLISH                          # 서버의 422 문구와 같은 문장
    assert "‘Sequoia Heritage’ 이름과 맞는 최근 13F 제출 법인을 찾지 못했습니다" in got["none"]
    assert got["noneOtherQuery"] is None and got["picked"] is None and got["pending"] is None


def test_manager_picker_enter_picks_only_the_resolved_entity_and_never_submits_the_form():
    """운용사 찾기: Enter 로 바로 고를 후보는 서버가 이 이름을 법인 하나로 정했을 때만 미리 강조한다. 이름이 맞는 법인이 여럿이거나
    13F 가 오래된 법인만 있으면 강조하지 않는다. 입력칸의 Enter 는 어느 상태에서도 양식을 내지 않는다(고른 뒤 한 번 더 눌러도)."""
    got = _node(f"""
      globalThis.location = new URL('http://127.0.0.1/');
      const P = await import({json.dumps((JS / 'views' / 'newrun-picker.js').as_uri())});
      const c = (key, status = 'ready', more = {{}}) => ({{ key, group: 'filer', status, selectable: status === 'ready' || status === 'stale', ...more }});
      const list = [c('cik:315066'), c('cik:1331875')];
      const resolved = {{ query: 'fidelity', candidates: list, resolution: {{ status: 'resolved', candidate: list[0], message: 'R' }} }};
      const several = {{ query: 'capital group', candidates: list, resolution: {{ status: 'ambiguous', candidate: null, message: '여러 곳' }} }};
      const old = [c('crd:1', 'no_edgar', {{ group: 'adviser' }}), c('cik:1535106', 'stale', {{ group: 'adviser' }})];
      const none = {{ query: 'samsung asset management', candidates: old, resolution: {{ status: 'none', reason: 'stale', message: '오래됨' }} }};
      const checking = [c('cik:315066', 'pending')];
      const wait = {{ query: 'fidelity', candidates: checking, pending: true, resolution: {{ status: 'resolved', candidate: checking[0] }} }};
      let prevented = 0;
      const enter = state => P.onEnter({{ key: 'Enter', preventDefault() {{ prevented += 1; }} }}, state);
      const states = [{{ open: false, hasList: true, activeIndex: 0 }},        // 후보를 고른 뒤: 목록이 닫혀 있다
        {{ open: true, hasList: false, activeIndex: -1 }},                    // 후보가 없다
        {{ open: true, hasList: true, stale: true, activeIndex: 0 }},         // 새 검색어의 후보가 오기 전
        {{ open: true, hasList: true, activeIndex: -1 }},                     // 강조한 후보가 없다(여러 곳)
        {{ open: true, hasList: true, activeIndex: 1 }}];
      console.log(JSON.stringify({{
        auto: [P.autoPick(resolved, list), P.autoPick(several, list), P.autoPick(none, old), P.autoPick(wait, checking),
               P.autoPick(resolved, list, true), P.autoPick({{ candidates: list }}, list)],
        enter: states.map(enter), prevented, states: states.length,
        note: [P.listNote(none), P.listNote({{ ...none, pending: true }}), P.listNote(several), P.listNote(several, true),
               P.listNote(resolved), P.listNote(wait, true), P.listNote(null, true)],
        size: [P.sizeOf({{ value_13f_usd: 7e11, aum_usd: 5e12, latest_13f_period: '2026-09-30', aum_date: '2026-03-30' }}),
               P.sizeOf({{ aum_usd: 3e11, aum_date: '2026-03-30' }}), P.sizeOf({{}})],
        meta: [P.metaParts({{ cik: 1, crd: 2, value_13f_usd: 7e11, aum_usd: 5e12 }}), P.metaParts({{ cik: 1, aum_usd: 5e12 }})],
      }}));""")
    assert got["auto"] == ["cik:315066", None, None, None, None, None]
    assert got["enter"] == [None, None, None, "ask", "choose"] and got["prevented"] == got["states"] == 5
    assert got["note"] == ["오래됨", None, None, "여러 곳", None, "13F 제출 여부를 확인하고 있습니다. 잠시 뒤 다시 눌러 주십시오.", None]
    assert got["size"][0] == {"kind": "13f", "value": 7e11, "label": "13F 보고액, 2026년 3분기"}
    assert got["size"][1] == {"kind": "aum", "value": 3e11, "label": "운용자산, 2026-03 기준"} and got["size"][2] is None
    assert got["meta"] == [["CIK 1", "CRD 2", "운용자산 5.00조 달러"], ["CIK 1"]]  # 오른쪽에 13F 보고액을 보일 때만 운용자산을 옮겨 적는다
    # 펀드 찾기도 같은 함수로 Enter 를 받는다(펀드만 골라도 양식이 채워지므로 Enter 두 번에 점검이 시작되면 안 된다)
    fund = (JS / "views" / "newrun-fund.js").read_text(encoding="utf-8")
    assert fund.count("e.key === 'Enter'") == 1 and "if (onEnter(e, { open, hasList, activeIndex }) === 'choose')" in fund


def test_manager_names_read_as_legal_names():
    """법인 형태는 Corp·Inc·Ltd·LLC·LP 로, 약칭(AQR, KKR, FMR, PIMCO, GIC, NPS 등과 모음이 없는 2~4글자 낱말)은 대문자로."""
    names = {
        "Korea Investment CORP": "Korea Investment Corp",
        "AQR CAPITAL MANAGEMENT LLC": "AQR Capital Management LLC",
        "PIMCO HIGH INCOME FUND": "PIMCO High Income Fund",
        "FMR LLC": "FMR LLC",
        "Kohlberg Kravis Roberts & Co. L.P.": "Kohlberg Kravis Roberts & Co. L.P.",
        "KKR & CO L P DEL": "KKR & Co LP",
        "ACCEL-KKR": "Accel-KKR",
        "PERSHING SQUARE INC.": "Pershing Square Inc.",
        "WELLINGTON MANAGEMENT GROUP LLP": "Wellington Management Group LLP",
        "PRICE T ROWE ASSOCIATES INC /MD/": "Price T Rowe Associates Inc",
        "VANGUARD ASSET MANAGEMENT, Ltd": "Vanguard Asset Management, Ltd",
        "GIC Private Ltd": "GIC Private Ltd",
        "NPS HOLDCO INC": "NPS Holdco Inc",
        "UBS GROUP AG": "UBS Group AG",
        "WELLINGTON-ALTUS USA INC.": "Wellington-Altus USA Inc.",
        "ARK ETF TRUST": "ARK ETF Trust",
        "PGGM INVESTMENTS": "PGGM Investments",
        "BNY MELLON CORP": "BNY Mellon Corp",
        "US BANCORP \\DE\\": "US Bancorp",
        "SKY HARBOUR CAPITAL": "Sky Harbour Capital",
        "Samsung C&T Corp": "Samsung C&T Corp",
        "BlackRock, Inc.": "BlackRock, Inc.",
        "BLACKROCK FUND ADVISORS": "BlackRock Fund Advisors",
        "JPMORGAN CHASE & CO": "JPMorgan Chase & Co",
        "St. James's Place Wealth Management Plc": "St. James's Place Wealth Management plc",
        "Wellington Grp LLC": "Wellington Grp LLC",
        "AKRE CAPITAL MANAGEMENT LLC": "Akre Capital Management LLC",
        "DODGE & COX": "Dodge & Cox",
    }
    got = _node(f"""
      globalThis.location = new URL('http://127.0.0.1/');
      const P = await import({json.dumps((JS / 'views' / 'newrun-picker.js').as_uri())});
      const names = {json.dumps(list(names))};
      console.log(JSON.stringify(names.map(n => P.managerName({{ name: n }}))));""")
    assert dict(zip(names, got)) == names


def test_manager_picker_says_when_results_come_from_a_similar_spelling():
    """맞는 이름이 없어 서버가 철자가 비슷한 이름으로 찾았으면(spelling) 목록 위에 알리고, Enter 로 고를 후보를 미리 강조하지 않는다."""
    got = _node(f"""
      globalThis.location = new URL('http://127.0.0.1/');
      const P = await import({json.dumps((JS / 'views' / 'newrun-picker.js').as_uri())});
      const list = [{{ key: 'cik:2012383', group: 'filer', status: 'ready', selectable: true, match: 2 }}];
      const res = {{ query: 'Blakrock', candidates: list, spelling: {{ typed: 'Blakrock', used: 'BLACKROCK' }},
                    resolution: {{ status: 'ambiguous', candidate: null, message: 'M' }} }};
      console.log(JSON.stringify({{ note: P.listNote(res), auto: P.autoPick(res, list) }}));""")
    assert got == {"note": "‘Blakrock’와 맞는 이름이 없어 철자가 비슷한 이름(BlackRock)으로 찾은 결과입니다.", "auto": None}
