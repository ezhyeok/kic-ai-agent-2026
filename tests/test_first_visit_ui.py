"""처음 온 사람의 길: 소개 화면의 '처음이라면 이 순서로 보십시오' 링크, 그 링크가 쓰는 주소(#/runs/<id>[/탭]?ev·at·numbers),
조사 과정 맨 위 한 줄의 수, '숫자를 바꿔 직접 확인'이 내놓는 숫자. 화면의 순수 함수를 node 로 부른다(브라우저 없이).

- 예전 주소는 그대로 읽히고, 모르는 이름이나 규칙에 맞지 않는 값은 버린다.
- 시연용 실행의 링크는 그 실행에 실제로 있는 자리만 가리킨다. 가벼운 문서(첫 화면이 받는 것)로 만든 주소와 전체 문서로 만든 주소가 같다.
- 가리킬 자리가 없는 실행에서는 그 탭의 주소로 바꾸거나 링크를 뺀다. 읽기 전용 사본과 서버가 닿지 않을 때는 바꿔 보기 대신 대조 내역을 연다.
- 내놓는 숫자는 저장된 문장의 그 자리에 있고, 고치지 않은 문장은 서버의 대조를 통과한다.
"""

import copy
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from diligent import server

ROOT = Path(__file__).resolve().parent.parent
JS = ROOT / "web" / "assets" / "js"
NODE = shutil.which("node")
RUN_ID = "20261205-162601-29f052"          # 소개 화면이 시연용으로 고르는 실행(Akre Capital Management)
SRC = ROOT / "demo_runs" / f"{RUN_ID}.json"
RUN = f"#/runs/{RUN_ID}"

pytestmark = pytest.mark.skipif(not NODE or not SRC.exists() or not (JS / "views" / "home.js").exists(), reason="node, 화면 또는 시연 실행이 없음")


def _node(script: str, payload=None, readonly: bool = False):
    head = f"""
      globalThis.location = new URL('http://127.0.0.1/');
      {"globalThis.window = { DILIGENT_READONLY: true };" if readonly else ""}
      const load = name => import(new URL(name, {json.dumps(JS.as_uri() + "/")}).href);
      let raw = '';
      for await (const chunk of process.stdin) raw += chunk;
      const input = raw ? JSON.parse(raw) : null;"""
    out = subprocess.run([NODE, "--input-type=module", "-e", head + script], input=json.dumps(payload) if payload is not None else "",
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr[-2000:]
    return json.loads(out.stdout)


STEPS = """
      const M = await load('model.js'); const H = await load('views/home.js'); const A = await load('views/activity.js');
      const out = {};
      for (const [name, doc] of Object.entries(input.docs)) {
        const m = M.buildModel(doc);
        const runs = Object.assign([{ run_id: m.id }], { offline: Boolean(input.offline) });
        out[name] = { steps: H.firstVisitSteps(m, m.id, runs).map(s => ({ key: s.key, title: s.title, line: s.line, links: s.links.map(l => [l.label, l.href]) })),
          targets: A.activityTargets(m), facts: A.activityFacts(m) };
      }
      out.loading = H.firstVisitSteps(null, null, null).map(s => [s.key, s.links.map(l => l.href)]);
      console.log(JSON.stringify(out));"""


@pytest.fixture(scope="module")
def docs(tmp_path_factory):
    """시연용 실행의 전체 문서와, 화면이 첫 화면용으로 받는 가벼운 문서(GET /api/runs/{id}?parts=summary)."""
    base = tmp_path_factory.mktemp("first-visit")
    demo = base / "demo_runs"
    demo.mkdir()
    shutil.copy(SRC, demo / SRC.name)
    mp = pytest.MonkeyPatch()
    mp.chdir(ROOT)
    mp.setattr(server, "RUNS", base / "runs")
    mp.setattr(server, "DEMO_RUNS", demo)
    mp.setattr(server, "ACTIVE", {})
    mp.delenv("DILIGENT_PUBLIC_PORT", raising=False)
    try:
        client = TestClient(server.app)
        full = client.get(f"/api/runs/{RUN_ID}").json()
        light = client.get(f"/api/runs/{RUN_ID}?parts=summary").json()
        yield {"full": full, "light": light, "client": client}
    finally:
        mp.undo()


def _bare(doc: dict) -> dict:
    """가리킬 자리가 없는 실행: 수치 대조 내역, 근거의 계산 출처, 반대 측 검증 단계, 계획 변경이 없다."""
    d = copy.deepcopy(doc)
    d["result"].pop("grounding", None)
    for e in d["result"]["evidence"]:
        e.pop("derived_from", None)
    d["events"] = [dict(e, change=False) if e.get("kind") == "plan" else e for e in d["events"]
                   if e.get("agent") != "redteam" and not (e.get("kind") == "phase" and e.get("name") == "redteam")]
    return d


# ---------------------------------------------------------------- 주소
def test_old_addresses_read_as_before_and_targets_round_trip():
    got = _node("""
      const R = await load('routes.js');
      const parse = Object.fromEntries(input.hashes.map(h => [h, R.parseHash(h)]));
      const paths = [R.runPath('r1'), R.runPath('r1', 'brief'), R.runPath('r1', 'evidence'), R.runPath('r1', 'evidence', { ev: 'E23' }),
        R.runPath('r1', 'activity', { at: 'act-phase-redteam' }), R.runPath('r1', 'brief', { numbers: 'try' }),
        R.runPath('r1', 'activity', { ev: 'E9', at: 'act-plan-1-16', numbers: '1' }),
        R.runPath('r1', 'evidence', { ev: '<b>', at: 'a b', numbers: 'yes', other: 'x' }), R.runPath('r1', 'evidence', {}), R.runPath('r1', 'evidence', null)];
      console.log(JSON.stringify({ parse, paths, back: paths.map(p => R.parseHash(p)),
        keys: [R.targetKey(R.parseHash('#/runs/r1')), R.targetKey(R.parseHash('#/runs/r1/evidence?ev=E23')), R.targetKey(R.parseHash('#/')), R.targetKey(null)] }));""",
                {"hashes": ["", "#/", "#/new", "#/new/fund", "#/portfolio", "#/portfolio?history=r1", "#/portfolio?history=%3Cb%3E", "#run=r1", "#/runs/r1", "#/runs/r1/activity", "#/runs/r1/nope", "#/nothing",
                            "#/runs/r1/evidence?ev=E23", "#/runs/r1/activity?at=act-phase-redteam", "#/runs/r1?numbers=try", "#/runs/r1?numbers=1",
                            "#/runs/r1/activity?ev=E9&at=act-plan-1-16&numbers=1", "#/runs/r1?numbers=2&ev=%3Cb%3E&at=a%20b&x=1", "#/runs/r1/evidence?", "#run=r1?ev=E1"]})
    run = lambda tab="brief", **target: {"name": "run", "id": "r1", "tab": tab, **target}  # noqa: E731
    p = got["parse"]
    # 예전과 같은 주소는 예전과 같은 값(열 자리 이름이 붙지 않는다)
    assert p[""] == p["#/"] == p["#/nothing"] == {"name": "home"}
    assert p["#/new"] == {"name": "new", "mode": None} and p["#/new/fund"] == {"name": "new", "mode": "fund"}
    assert p["#/portfolio"] == {"name": "portfolio"}
    # 운용사 현황 주소 뒤의 history: 점검 이력을 펼칠 운용사를 실행 번호로 가리킨다(규칙에 맞지 않으면 버린다)
    assert p["#/portfolio?history=r1"] == {"name": "portfolio", "history": "r1"} and p["#/portfolio?history=%3Cb%3E"] == {"name": "portfolio"}
    assert p["#run=r1"] == p["#/runs/r1"] == p["#/runs/r1/nope"] == run()
    assert p["#/runs/r1/activity"] == run("activity") and p["#/runs/r1/evidence?"] == run("evidence")
    # 열 자리
    assert p["#/runs/r1/evidence?ev=E23"] == run("evidence", ev="E23")
    assert p["#/runs/r1/activity?at=act-phase-redteam"] == run("activity", at="act-phase-redteam")
    assert p["#/runs/r1?numbers=try"] == run(numbers="try") and p["#/runs/r1?numbers=1"] == run(numbers="1")
    assert p["#/runs/r1/activity?ev=E9&at=act-plan-1-16&numbers=1"] == run("activity", ev="E9", at="act-plan-1-16", numbers="1")
    assert p["#/runs/r1?numbers=2&ev=%3Cb%3E&at=a%20b&x=1"] == run()             # 규칙에 맞지 않는 값과 모르는 이름은 버린다
    assert p["#run=r1?ev=E1"] == run()                                           # 예전 주소에는 붙이지 않는다
    assert got["paths"] == ["#/runs/r1", "#/runs/r1", "#/runs/r1/evidence", "#/runs/r1/evidence?ev=E23", "#/runs/r1/activity?at=act-phase-redteam",
                            "#/runs/r1?numbers=try", "#/runs/r1/activity?ev=E9&at=act-plan-1-16&numbers=1",
                            "#/runs/r1/evidence", "#/runs/r1/evidence", "#/runs/r1/evidence"]
    assert got["back"][3] == run("evidence", ev="E23") and got["back"][6] == run("activity", ev="E9", at="act-plan-1-16", numbers="1")
    assert got["keys"][0] == got["keys"][2] == got["keys"][3] == "" and got["keys"][1]


# ---------------------------------------------------------------- 소개 화면의 네 걸음
def test_first_visit_links_point_at_places_the_showcase_run_has(docs):
    got = _node(STEPS, {"docs": {"full": docs["full"], "light": docs["light"]}})
    full = got["full"]
    assert [s["key"] for s in full["steps"]] == ["brief", "source", "redteam", "try", "portfolio"]
    links = {s["key"]: s["links"] for s in full["steps"]}
    assert links["brief"] == [["요약 보고서 열기", RUN]]
    assert links["source"] == [["근거 계보 열기", f"{RUN}/evidence?ev=E23"]]            # Mastercard 종목 상세: 분기 비교 → 13F 공시 원문
    assert links["redteam"] == [["반대 측 검증 보기", f"{RUN}/activity?at=act-phase-redteam"], ["계획 변경 보기", f"{RUN}/activity?at=act-plan-1-16"]]
    assert links["try"] == [["숫자 바꿔 보기", f"{RUN}?numbers=try"]]
    assert links["portfolio"] == [["운용사 현황 열기", f"#/portfolio?history={RUN_ID}"]]      # 다섯째: 운용사 현황을 이 운용사의 점검 이력을 펼쳐 연다
    assert full["targets"] == {"redteam": "act-phase-redteam", "planChange": "act-plan-1-16"}
    # 가리키는 것이 실행에 실제로 있다
    result, events = docs["full"]["result"], docs["full"]["events"]
    e23 = next(e for e in result["evidence"] if e["id"] == "E23")
    assert e23["type"] == "position" and e23["derived_from"] and "E23" in json.dumps(result["brief"], ensure_ascii=False)
    assert any(e.get("kind") == "phase" and e.get("name") == "redteam" for e in events)
    assert [e["agent"] for e in events if e.get("kind") == "plan" and e.get("change")] == ["investigator"]
    # 첫 화면이 받는 가벼운 문서로도 같은 주소가 나온다(자리 이름은 기록의 순서로만 정한다)
    assert set(docs["light"]["parts"]) == {"events", "evidence"} and len(json.dumps(docs["light"])) < len(json.dumps(docs["full"])) * 0.6
    assert got["light"]["steps"] == full["steps"] and got["light"]["targets"] == full["targets"]
    # 아직 실행을 받지 못했으면 글만 있고 주소는 없다
    assert got["loading"] == [["brief", [None]], ["source", [None]], ["redteam", [None, None]], ["try", [None]], ["portfolio", [None]]]
    # 한 줄 설명에 내부 이름이 나오지 않는다
    for s in full["steps"]:
        assert not any(w in s["title"] + s["line"] for w in ("redteam", "grounding", "evidence", "act-")), s


def test_first_visit_degrades_to_tab_links_when_the_run_lacks_the_place(docs):
    got = _node(STEPS, {"docs": {"bare": _bare(docs["full"])}})["bare"]
    assert got["targets"] == {"redteam": None, "planChange": None}
    assert [(s["key"], s["links"]) for s in got["steps"]] == [
        ("brief", [["요약 보고서 열기", RUN]]),
        ("source", [["근거 자료 열기", f"{RUN}/evidence"]]),
        ("redteam", [["조사 과정 열기", f"{RUN}/activity"]]),                         # 계획 변경 링크는 없다
        ("portfolio", [["운용사 현황 열기", f"#/portfolio?history={RUN_ID}"]]),        # 숫자 대조가 없는 실행: 넷째 걸음(숫자)이 없다
    ]
    for s in got["steps"]:
        assert "계획을 바꾼" not in s["line"] and "공시 원문" not in s["line"]


# ---------------------------------------------------------------- 줄인 소개 화면: 세 장과 작동 방식 화면
def test_home_cards_point_at_the_showcase_run_and_how_page_has_its_own_address(docs):
    got = _node("""
      const M = await load('model.js'); const H = await load('views/home.js'); const R = await load('routes.js');
      const m = M.buildModel(input.full); const bare = M.buildModel(input.bare);
      const pick = c => ({ key: c.key, title: c.title, body: c.body, fact: c.fact, go: c.go, href: c.href });
      console.log(JSON.stringify({ cards: H.basisCards(m, m.id).map(pick), bare: H.basisCards(bare, bare.id).map(pick), none: H.basisCards(null, null).map(pick),
        how: R.parseHash(R.HOW_PATH), path: R.HOW_PATH }));""", {"full": docs["full"], "bare": _bare(docs["full"])})
    cards = {c["key"]: c for c in got["cards"]}
    assert list(cards) == ["thesis", "redteam", "numbers"]
    # 카드마다 설명은 두 문장 이내이고, 시연 점검에서 센 값과 그 점검의 해당 화면 주소가 붙는다
    for c in got["cards"]:
        assert len(c["body"]) <= 70 and c["body"].count(".") <= 2, c
    assert cards["thesis"]["fact"] == "가정 10개 · 훼손 4 · 확인 불가 2" and cards["thesis"]["href"] == f"{RUN}/assumptions"
    assert cards["redteam"]["fact"] == "신호 7건 검증 · 1건 낮추거나 버림" and cards["redteam"]["href"] == f"{RUN}/activity?at=act-phase-redteam"
    assert cards["numbers"]["fact"] == "숫자 16개 모두 출처 확인" and cards["numbers"]["href"] == f"{RUN}?numbers=1"
    # 가리킬 자리가 없는 실행: 탭 주소로 바꾸고, 값이 없는 칸은 비운다. 실행이 아직 없으면 글만 있다
    bare = {c["key"]: c for c in got["bare"]}
    assert bare["redteam"]["href"] == f"{RUN}/activity"          # 반대 측 단계 기록이 없으면 조사 과정 탭까지만
    assert bare["numbers"]["fact"] is None and bare["numbers"]["href"] == RUN
    assert all(c["fact"] is None and c["href"] is None for c in got["none"])
    # 작동 방식 화면의 주소
    assert got["path"] == "#/how" and got["how"] == {"name": "how"}


@pytest.mark.parametrize("how", ["readonly", "offline"])
def test_first_visit_opens_the_stored_number_check_where_trying_is_unavailable(docs, how):
    got = _node(STEPS, {"docs": {"full": docs["full"]}, "offline": how == "offline"}, readonly=how == "readonly")["full"]
    last = got["steps"][-1]
    assert [s["key"] for s in got["steps"]] == ["brief", "source", "redteam", "numbers"]
    assert last["title"] == "숫자 대조" and last["links"] == [["숫자 대조 내역 열기", f"{RUN}?numbers=1"]]


# ---------------------------------------------------------------- 조사 과정 맨 위 한 줄
def test_activity_facts_are_counted_from_the_run_events(docs):
    got = _node(STEPS, {"docs": {"full": docs["full"], "bare": _bare(docs["full"])}})
    events, facts = docs["full"]["events"], got["full"]["facts"]
    calls = [e for e in events if e.get("kind") == "tool_call"]
    assert facts["tools"] == len(calls) == 26 and facts["lookups"] + facts["submits"] == facts["tools"] and facts["submits"] == 3
    assert facts["planChanges"] == ["act-plan-1-16"]
    verdicts = next(e for e in reversed(calls) if "submit_verdicts" in json.dumps(e, ensure_ascii=False))
    assert '"DOWNGRADE"' in json.dumps(verdicts, ensure_ascii=False)
    assert facts["lowered"] == 1 and facts["dismissed"] == 0 and facts["verdictsAt"].startswith("act-verdicts-")
    bare = got["bare"]["facts"]
    assert bare["planChanges"] == [] and bare["lowered"] == bare["dismissed"] == 0 and bare["verdictsAt"] is None
    assert 0 < bare["tools"] < facts["tools"]


# ---------------------------------------------------------------- 숫자를 바꿔 직접 확인
def test_try_choices_sit_in_stored_sentences_that_pass_unchanged(docs):
    got = _node("""
      const M = await load('model.js'); const G = await load('views/grounding.js');
      const m = M.buildModel(input.doc), bare = M.buildModel(input.bare);
      const runs = [{ run_id: m.id }];
      console.log(JSON.stringify({
        choices: G.tryChoices(m).map(c => ({ field: c.field, text: c.item.text, start: c.start, end: c.end, sentence: c.info.text, evidence: c.item.evidence_id })),
        can: [G.canTryNumbers(m, runs), G.canTryNumbers(m, Object.assign([], { offline: true })), G.canTryNumbers(bare, runs), G.canTryNumbers(null, runs),
              G.canTryNumbers({ ...m, running: true }, runs)],
        none: G.tryChoices(bare).length,
        examples: ['22.0%', '1,204개', '9,998', '15.9억', '-2.7%', '20', '없음'].map(t => G.exampleValue(t)), next: G.exampleValue('7.3%', 7),
        shown: G.exampleCandidates('22.0%', G.evidenceNumbers(m)).slice(0, 2), known: [G.inEvidence('25.0%', G.evidenceNumbers(m)), G.inEvidence('27.3%', G.evidenceNumbers(m))],
      }));""", {"doc": docs["full"], "bare": _bare(docs["full"])})
    assert got["can"] == [True, False, False, False, False] and got["none"] == 0
    assert got["examples"] == ["25.0%", "1,207개", "10,001", "18.9억", "-5.7%", "23", None] and got["next"] == "14.3%"
    choices = got["choices"]
    assert 1 <= len(choices) <= 5 and choices[0]["text"] == "22.0%" and choices[0]["field"] == "가정 A2 상태 설명"
    assert len({c["text"] for c in choices}) == len(choices)
    for c in choices:
        assert c["sentence"][c["start"]:c["end"]] == c["text"] and c["evidence"] and len(c["sentence"]) <= server.TRY_TEXT_MAX
        r = docs["client"].post(f"/api/runs/{RUN_ID}/grounding/try", json={"field": c["field"], "text": c["sentence"]})
        assert r.status_code == 200 and r.json()["pass"] is True and r.json()["unchanged"] is True, c
    # 첫 숫자에 3을 더한 값은 서버가 반려한다
    first = choices[0]
    edited = first["sentence"][:first["start"]] + got["examples"][0] + first["sentence"][first["end"]:]
    r = docs["client"].post(f"/api/runs/{RUN_ID}/grounding/try", json={"field": first["field"], "text": edited})
    assert r.status_code == 200 and r.json()["pass"] is False and r.json()["unmatched"][0]["text"] == "25.0%"
    # 화면이 내놓는 예시는 이 실행의 근거 자료 어디에도 없는 값이다(25 는 다른 근거에 있다): 반려 사유가 '근거 자료에서 찾지 못했다'로 나온다
    assert got["known"] == [True, False] and got["shown"][0] == "27.3%"
    edited = first["sentence"][:first["start"]] + got["shown"][0] + first["sentence"][first["end"]:]
    r = docs["client"].post(f"/api/runs/{RUN_ID}/grounding/try", json={"field": first["field"], "text": edited})
    assert r.status_code == 200 and r.json()["pass"] is False and r.json()["unmatched"][0].get("reason") in (None, "absent")
