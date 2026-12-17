"""Vercel 화면 폴더(scripts/build_vercel_site.py)와 실행 사본을 먼저 읽는 화면(web/assets/js/runload.js, api.js).

- 사본 = 서버 응답: 가벼운 문서에 부분(실행 기록 전체, 근거 표시)을 합치면 서버가 GET /api/runs/<id> 로 주는 문서와 같다
  (요금제 한도 원값만 뺀다). 첫 화면이 쓰는 요약(걸린 시간, 조회 수, 토큰, 단계)은 가벼운 문서로도 같게 나온다.
- 내보내는 실행: 시연용 폴더(demo_runs/)의 완료 · 실데이터 · 숫자 대조 통과 실행만. index.html 에는 사본이 있는 실행 번호만 싣는다.
- index.html: 모든 화면 모듈의 modulepreload(import 를 따라가 만든다), 사본 표시, 소개 화면의 시연용 실행.
- 비밀값: .env 의 값이 사이트에 실리면 만들지 않는다. vercel.json 은 백엔드 주소만 허용한다.
- 화면: 사본이 있으면 사본, 없거나(404) 이상하면 서버 API. 부분을 받지 못하면 서버의 전체 문서로 바꾼다.
"""

import copy
import importlib.util
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import diligent.server as server
from diligent import snapshot

ROOT = Path(__file__).resolve().parent.parent
JS = ROOT / "web" / "assets" / "js"
NODE = shutil.which("node")
_spec = importlib.util.spec_from_file_location("build_vercel_site", ROOT / "scripts" / "build_vercel_site.py")
site = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(site)

AKRE, ARKK = "20261111-101456-2d5ed2", "20261111-101253-a8f689"   # 운용사 모드, 펀드 모드(성과 근거의 표시는 첫 화면에 남는다)
SYNTH = "20261110-094507-03b96d"                                   # 가상 데이터 실행(내보내지 않는다)
SECRET = "test-origin-secret-0123456789abcdef"
TOKEN = "Tq3-x_9LmZ-access"
BACKEND = "https://backend.example.test/diligent-api"
needs_node = pytest.mark.skipif(not NODE, reason="node 가 없음")


def _src(run_id: str) -> Path:
    for d in (ROOT / "runs", ROOT / "demo_runs", ROOT / "runs" / "archive"):  # 가상 데이터 실행은 목록에서 빼 archive 에 둔다
        if (d / f"{run_id}.json").exists():
            return d / f"{run_id}.json"
    pytest.skip(f"{run_id} 실행이 없음")


@pytest.fixture(scope="module")
def dirs(tmp_path_factory):
    """서버와 같은 두 폴더: runs(가상 데이터 실행, 숫자 대조에 떨어진 실행, Akre) · demo(ARKK, Akre 의 시연용 사본)."""
    base = tmp_path_factory.mktemp("vsite")
    runs, demo = base / "runs", base / "demo"
    runs.mkdir()
    demo.mkdir()
    for rid, where in ((AKRE, runs), (AKRE, demo), (ARKK, demo), (SYNTH, runs)):
        shutil.copy(_src(rid), where / f"{rid}.json")
    failed = json.loads(_src(AKRE).read_text(encoding="utf-8"))
    failed["result"]["run_id"] = "20261111-999999-failed"
    failed["result"]["grounding"]["pass"] = False
    (runs / "20261111-999999-failed.json").write_text(json.dumps(failed, ensure_ascii=False), encoding="utf-8")
    (runs / "baseline_akre.json").write_text('{"note": "실행 결과가 아닌 파일"}', encoding="utf-8")
    return runs, demo


@pytest.fixture(scope="module")
def built(dirs, tmp_path_factory):
    runs, demo = dirs
    base = tmp_path_factory.mktemp("vout")
    env = base / ".env"
    env.write_text(f"DILIGENT_ORIGIN_SECRET={SECRET}\nDILIGENT_ACCESS_TOKEN={TOKEN}\nDILIGENT_PUBLIC_BASE_URL={BACKEND}\n"
                   "SEC_USER_AGENT=Test Person test.person@example.com\n", encoding="utf-8")
    out = base / "site"
    summary = site.build(out, backend=BACKEND, run_dirs=(runs, demo), env_file=env)
    return out, env, summary


def _server(monkeypatch, dirs) -> TestClient:
    monkeypatch.setattr(server, "RUNS", dirs[0])
    monkeypatch.setattr(server, "DEMO_RUNS", dirs[1])
    return TestClient(server.app)


def _load(out: Path, rid: str) -> tuple[dict, dict]:
    light = json.loads((out / "data" / "runs" / f"{rid}.json").read_text(encoding="utf-8"))
    bodies = {name: json.loads((out / "data" / "runs" / rid / f"{name}.json").read_text(encoding="utf-8"))
              for name in (light.get("parts") or {})}
    return light, bodies


# ---------------------------------------------------------------- 사본 = 서버 응답
def test_light_copy_plus_parts_equals_the_server_response(built, dirs, monkeypatch):
    out, _env, summary = built
    client = _server(monkeypatch, dirs)
    assert summary["runs"] == 2                                      # Akre(runs/ 의 것), ARKK
    for rid in (AKRE, ARKK):
        light, bodies = _load(out, rid)
        assert set(light["parts"]) == {"events", "evidence"}
        assert light["parts"]["events"]["url"] == f"/data/runs/{rid}/events.json"
        merged = snapshot.merge_parts(light, bodies)
        assert "parts" not in merged and merged.pop("rev") == snapshot.file_rev(dirs[0] / f"{rid}.json" if rid == AKRE else dirs[1] / f"{rid}.json")
        served = client.get(f"/api/runs/{rid}").json()
        served.pop("rev", None)                                       # 서버가 판을 실어 주더라도 견주는 대상은 문서
        assert merged == snapshot.public_copy(served)
        assert len(json.dumps(light, ensure_ascii=False)) < 0.6 * len(json.dumps(served, ensure_ascii=False))


def test_only_finished_real_grounded_runs_are_exported_and_only_their_ids_are_listed(built):
    out, _env, _summary = built
    names = sorted(p.name for p in (out / "data" / "runs").iterdir())
    assert names == sorted([f"{AKRE}.json", AKRE, f"{ARKK}.json", ARKK])   # 가상 데이터·숫자 대조 실패·실행이 아닌 파일은 없다
    assert not (out / "data" / "runs.json").exists()
    for p in out.rglob("*"):                                         # 사본과 index.html 밖의 파일에는 실행 번호가 실리지 않는다
        if p.is_file() and "data" not in p.relative_to(out).parts and p.name != "index.html":
            assert AKRE not in p.read_text(encoding="utf-8", errors="ignore"), p
    index = (out / "index.html").read_text(encoding="utf-8")
    # index.html 에는 사본이 있는 실행(시연용으로 고정한 공개 실행) 번호만: 목록 표시와 먼저 받는 스크립트에 한 번씩,
    # 소개 화면의 시연용 실행(AKRE)은 그 표시와 스크립트에 한 번씩 더
    assert index.count(ARKK) == 2 and index.count(AKRE) == 4
    assert "999999-failed" not in index and SYNTH not in index


def test_slim_events_keep_what_the_first_view_counts():
    events = [{"kind": "phase", "name": "investigate", "t": 1.0},
              {"kind": "tool_call", "agent": "investigator", "tool": "compare_quarters", "t": 2.0,
               "input": {"cik": 1112520, "period_old": "2026-03-31", "rows": list(range(50)), "note": "가" * 500}},
              {"kind": "tool_result", "agent": "investigator", "tool": "compare_quarters", "t": 3.5, "ms": 1400, "ok": True,
               "output": {"evidence_id": "E9", "signal_id": "S2", "rows": [{"x": 1}] * 40, "title": "분기 비교"}},
              {"kind": "usage", "agent": "investigator", "t": 4.0, "input_tokens": 1200, "output_tokens": 300}]
    slim = [snapshot.slim_event(e) for e in events]
    assert slim[0] is events[0] and slim[3] is events[3]
    assert slim[1]["input"] == {"cik": 1112520, "period_old": "2026-03-31"}
    assert slim[2]["output"] == {"evidence_id": "E9", "signal_id": "S2", "title": "분기 비교"}
    assert {k: v for k, v in slim[2].items() if k != "output"} == {k: v for k, v in events[2].items() if k != "output"}


def test_fund_brief_keeps_the_display_it_draws_and_moves_the_rest():
    doc = server._fill_legacy_fields(json.loads(_src(ARKK).read_text(encoding="utf-8")))
    light, bodies = snapshot.split(doc, run_id=ARKK, rev="r", base="/data/runs/")
    kept = {e["id"] for e in light["result"]["evidence"] if "display" in e and e["display"] is not None}
    perf = [e["id"] for e in doc["result"]["evidence"] if e.get("type") == "fund_performance"]
    assert perf and perf[-1] in kept                                      # 브리프의 '성과와 요인'이 그리는 표시
    assert set(light["parts"]["evidence"]["ids"]) == set(bodies["evidence"]["display"])
    assert not kept & set(bodies["evidence"]["display"])


def test_public_copy_drops_plan_usage_but_keeps_the_shown_change():
    doc = {"result": {"usage": {"tokens": {"input": 1}, "plan": {"before": {"plan_type": "plus", "primary": {"used_percent": 34}},
                                                                 "after": {"primary": {"used_percent": 44}},
                                                                 "delta": {"primary": {"used_percent_delta": 10}}}}}}
    out = snapshot.public_copy(doc)
    assert out["result"]["usage"]["plan"] == {"delta": {"primary": {"used_percent_delta": 10}}}
    assert doc["result"]["usage"]["plan"]["before"]["plan_type"] == "plus"     # 원본은 그대로


def test_snapshot_rev_matches_the_server_list_version(built, dirs, monkeypatch):
    """화면은 실행 목록(GET /api/runs?versions=1)의 rev 와 사본의 rev 가 같으면 사본을 그대로 쓴다. 두 쪽이 같은 값을 내야 한다."""
    out, _env, _summary = built
    rows = {r["run_id"]: r for r in _server(monkeypatch, dirs).get("/api/runs?versions=1").json()}
    if "rev" not in rows.get(AKRE, {}):
        pytest.skip("서버가 아직 실행 목록에 판(rev)을 싣지 않음")
    for rid in (AKRE, ARKK):
        assert rows[rid]["rev"] == _load(out, rid)[0]["rev"], rid


def test_runs_outside_the_demo_folder_are_not_exported(dirs, tmp_path):
    """정적 사본은 접근 코드 없이 열린다. 그래서 시연용으로 고정한 실행만 나가고, 방문자가 새로 돌린 점검(runs/ 에만 있는 완료 실행)은
    조건(완료·실데이터·숫자 대조 통과)을 채워도 사본을 만들지 않는다."""
    runs, demo = dirs
    mine = tmp_path / "runs"
    shutil.copytree(runs, mine)
    visitor = json.loads((demo / f"{ARKK}.json").read_text(encoding="utf-8"))
    visitor["result"]["run_id"] = "20261112-010101-vis1t0"
    (mine / "20261112-010101-vis1t0.json").write_text(json.dumps(visitor, ensure_ascii=False), encoding="utf-8")
    assert site.eligible(visitor)
    exported, _show = site.export_runs(tmp_path / "site", dirs=(mine, demo))
    assert "20261112-010101-vis1t0" not in exported and set(exported) == {AKRE, ARKK}
    assert not (tmp_path / "site" / "data" / "runs" / "20261112-010101-vis1t0.json").exists()


# ---------------------------------------------------------------- index.html · vercel.json · 비밀값
def test_modulepreload_lists_every_screen_module(built):
    out, _env, summary = built
    index = (out / "index.html").read_text(encoding="utf-8")
    listed = re.findall(r'<link rel="modulepreload" href="([^"]+)">', index)
    assert listed[0] == "assets/js/app.js" and summary["modules"] == len(listed) == len(set(listed))
    assert all((ROOT / "web" / m).is_file() for m in listed)
    assert {"assets/js/api.js", "assets/js/runload.js", "assets/js/model.js", "assets/js/views/run.js",
            "assets/js/views/brief.js", "assets/vendor/htm-preact-standalone.module.js"} <= set(listed)
    # 어느 모듈이 가져다 쓰는 파일은 모두 목록에 있다(여러 줄 import·export … from 도 놓치지 않는다)
    used = {Path(s).name for m in listed for s in re.findall(r"""\bfrom\s*['"](\.{1,2}/[^'"]+)['"]""", (ROOT / "web" / m).read_text(encoding="utf-8"))}
    on_disk = [p.relative_to(ROOT / "web").as_posix() for p in (ROOT / "web" / "assets").rglob("*.js")]
    assert not [p for p in on_disk if Path(p).name in used and p not in listed]
    assert '<meta name="dg-snapshots" content="/data/runs/">' in index
    ids = re.search(r'<meta name="dg-snapshot-ids" content="([^"]*)">', index).group(1).split()   # 사본이 있는 실행(시연용)만
    assert set(ids) == {AKRE, ARKK} and f"{json.dumps(ids, separators=(',', ':'))}.indexOf(id)<0" in index.replace(" ", "")
    assert f'<meta name="dg-showcase" content="{AKRE}">' in index            # 시연용 운용사 점검(펀드 점검보다 먼저)
    assert "modulepreload" not in (ROOT / "web" / "index.html").read_text(encoding="utf-8")   # 원본은 손대지 않는다


def test_module_graph_stops_on_a_missing_import(tmp_path):
    (tmp_path / "assets" / "js").mkdir(parents=True)
    (tmp_path / "assets" / "js" / "app.js").write_text("import { a } from './gone.js';\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="gone.js"):
        site.module_graph(tmp_path)


def test_vercel_json_routes_api_to_the_backend_and_nothing_secret_ships(built):
    out, env, _summary = built
    config = json.loads((out / "vercel.json").read_text(encoding="utf-8"))
    assert config["routes"][0]["dest"] == f"{BACKEND}/api/$1"
    assert (out / ".vercelignore").read_text(encoding="utf-8").startswith(".env*")
    assert site.find_leaks(out, env, BACKEND) == []
    for p in out.rglob("*"):                                        # 비밀값·접근 코드·연락처는 어느 파일에도 없다
        if p.is_file():
            blob = p.read_bytes()
            assert not any(v.encode() in blob for v in (SECRET, TOKEN, "test.person@example.com")), p


def test_secret_in_vercel_json_or_a_run_is_refused(built, dirs, tmp_path):
    out, env, _summary = built
    leaky = tmp_path / "leaky"
    shutil.copytree(out, leaky)
    (leaky / "vercel.json").write_text((leaky / "vercel.json").read_text(encoding="utf-8").replace("$DILIGENT_ORIGIN_SECRET", SECRET), encoding="utf-8")
    assert site.find_leaks(leaky, env, BACKEND) == ["vercel.json(DILIGENT_ORIGIN_SECRET)"]
    runs = tmp_path / "runs"
    runs.mkdir()
    doc = json.loads((dirs[1] / f"{ARKK}.json").read_text(encoding="utf-8"))
    doc["result"]["input"]["thesis"] += f" {TOKEN}"
    (runs / f"{ARKK}.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    demo = tmp_path / "demo"                                       # 사본은 시연용 폴더에 있는 실행만 나간다
    demo.mkdir()
    shutil.copy(runs / f"{ARKK}.json", demo / f"{ARKK}.json")
    before = (out / "index.html").read_bytes()
    with pytest.raises(SystemExit, match="DILIGENT_ACCESS_TOKEN"):
        site.build(out, backend=BACKEND, run_dirs=(runs, demo), env_file=env)
    assert (out / "index.html").read_bytes() == before and not list(out.parent.glob(f".{out.name}-*"))


def test_build_keeps_the_project_link_and_refuses_unknown_folders(built, tmp_path, dirs):
    out, env, _summary = built
    (out / ".vercel").mkdir(exist_ok=True)
    (out / ".vercel" / "project.json").write_text("{}", encoding="utf-8")
    site.build(out, backend=BACKEND, run_dirs=dirs, env_file=env)
    assert (out / ".vercel" / "project.json").exists()
    other = tmp_path / "notes"
    other.mkdir()
    (other / "keep.txt").write_text("x", encoding="utf-8")
    with pytest.raises(SystemExit, match="화면 폴더로 보이지 않습니다"):
        site.build(other, backend=BACKEND, run_dirs=dirs, env_file=env)
    with pytest.raises(SystemExit, match="쓸 수 없는 곳"):
        site.build(ROOT / "web" / "x", backend=BACKEND, run_dirs=dirs, env_file=env)


def test_deploy_script_builds_with_the_env_backend_before_deploying():
    sh = (ROOT / "scripts" / "deploy_vercel.sh").read_text(encoding="utf-8")
    assert subprocess.run(["bash", "-n", str(ROOT / "scripts" / "deploy_vercel.sh")]).returncode == 0
    build = sh.index("build_vercel_site.py --web \"$WEB_DIR\" --out \"$SITE\" --backend-from-env")
    assert build < sh.index("deploy --prod") and "sed " not in sh


# ---------------------------------------------------------------- 화면(node)
def _node(script: str):
    out = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
    return json.loads(out.stdout)


@needs_node
def test_first_view_from_the_light_copy_matches_the_full_document(built, tmp_path):
    out, _env, _summary = built
    for rid in (AKRE, ARKK):
        light, bodies = _load(out, rid)
        (tmp_path / "light.json").write_text(json.dumps(light, ensure_ascii=False), encoding="utf-8")
        (tmp_path / "full.json").write_text(json.dumps(snapshot.merge_parts(light, bodies), ensure_ascii=False), encoding="utf-8")
        got = _node(f"""
          import {{ readFileSync }} from 'node:fs';
          const {{ buildModel }} = await import({json.dumps((JS / 'model.js').as_uri())});
          const pick = m => ({{ stats: m.stats, phases: m.activity.map(p => [p.name, p.t0, p.t1, p.items.length,
                                p.items.map(i => [i.kind, i.tool || null, i.status || null, i.evidenceId || null])]),
            plans: m.plans, proposed: m.proposedSignalIds, counts: m.counts, top: m.topSignals.map(s => [s.id, s.title]),
            grounding: m.grounding, llm: m.llm, planUsage: m.planUsage, trend: m.trend, compare: m.compare,
            previous: m.previousReview, partial: m.partial, pending: [...m.pendingEvidence] }});
          const light = buildModel(JSON.parse(readFileSync({json.dumps(str(tmp_path / 'light.json'))}, 'utf8')));
          const full = buildModel(JSON.parse(readFileSync({json.dumps(str(tmp_path / 'full.json'))}, 'utf8')));
          console.log(JSON.stringify({{ light: pick(light), full: pick(full) }}));""")
        lp, fp = got["light"], got["full"]
        assert lp.pop("partial") == {"events": True, "evidence": True} and fp.pop("partial") == {"events": False, "evidence": False}
        assert lp.pop("pending") and fp.pop("pending") == []
        assert lp == fp, rid
        assert lp["stats"]["toolCalls"] > 0 and lp["stats"]["durationSec"] > 0


FAKE = """
const mem = () => { const m = new Map(); return { getItem: k => (m.has(k) ? m.get(k) : null), setItem: (k, v) => { m.set(k, String(v)); } }; };
globalThis.localStorage = mem(); globalThis.sessionStorage = mem();
globalThis.location = new URL('https://diligent-ai.vercel.app/#/runs/r1');
globalThis.history = { state: null, replaceState() {} };
const metas = META;
globalThis.document = { cookie: '', querySelector: sel => { const k = Object.keys(metas).find(n => sel.includes(n)); return k ? { getAttribute: () => metas[k] } : null; } };
localStorage.setItem('diligent.access', 'Tq3-x_9LmZ');
const files = FILES;                 // 주소 → [상태, 본문]
const seen = [];
globalThis.fetch = async (url, init = {}) => {
  seen.push({ url, access: new Headers(init.headers).get('x-dg-access'), cache: init.cache || null });
  const hit = files[url];
  return hit ? new Response(JSON.stringify(hit[1]), { status: hit[0], headers: { 'content-type': 'application/json' } })
             : new Response('The page could not be found', { status: 404 });
};
"""


def _browser(files: dict, body: str, metas=None):
    metas = {"dg-snapshots": "/data/runs/"} if metas is None else metas
    pre = FAKE.replace("META", json.dumps(metas)).replace("FILES", json.dumps(files, ensure_ascii=False))
    return _node(pre + f"""
      const api = await import({json.dumps((JS / 'api.js').as_uri())});
      const R = await import({json.dumps((JS / 'runload.js').as_uri())});
      {body}""")


def _doc(rid="r1", **extra):
    return {"result": {"run_id": rid, "status": "completed", "evidence": [{"id": "E1", "data": {"a": 1}}, {"id": "E2", "data": {}, "display": None}]},
            "events": [{"kind": "tool_call", "tool": "t", "input": {}}], "review": {}, **extra}


LIGHT = _doc(rev="abc", parts={"events": {"url": "/data/runs/r1/events.json"}, "evidence": {"url": "/data/runs/r1/evidence.json", "ids": ["E1"]}})
EVENTS = {"events": [{"kind": "tool_call", "tool": "t", "input": {"rows": [1, 2, 3]}}]}
EVIDENCE = {"display": {"E1": {"rows": [9]}}}


@needs_node
def test_run_opens_from_the_copy_then_parts_merge_into_the_full_document():
    got = _browser({"/data/runs/r1.json": [200, LIGHT], "/data/runs/r1/events.json": [200, EVENTS], "/data/runs/r1/evidence.json": [200, EVIDENCE]}, """
      const light = await api.getSavedRun('r1');
      const first = seen.map(s => s.url);
      const ev = await api.getRunPart(light, 'events');
      const merged = R.mergePart(R.mergePart(light, 'events', ev), 'evidence', await api.getRunPart(light, 'evidence'));
      const full = await api.getSavedRun('r1', { full: true });
      console.log(JSON.stringify({ first, from: light.from, pending: R.pendingParts(light), merged, full, seen, again: R.mergePart(merged, 'events', ev) === merged }));""")
    assert got["first"] == ["/data/runs/r1.json"]                       # 서버 API 에 묻지 않는다
    assert got["from"] == "snapshot" and got["pending"] == ["events", "evidence"]
    for d in (got["merged"], got["full"]):
        assert "parts" not in d and d["events"] == EVENTS["events"]
        assert d["result"]["evidence"] == [{"id": "E1", "data": {"a": 1}, "display": {"rows": [9]}}, {"id": "E2", "data": {}, "display": None}]
    assert all(s["access"] is None for s in got["seen"])                 # 정적 사본에는 접근 코드를 보내지 않는다
    assert got["again"] is True


@needs_node
def test_missing_or_wrong_copy_falls_back_to_the_api():
    running = _doc(); running["result"]["status"] = "running"
    cases = {"none": {}, "other": {"/data/runs/r1.json": [200, _doc("r2")]}, "running": {"/data/runs/r1.json": [200, running]},
             "html": {"/data/runs/r1.json": [200, "<!doctype html>"]}}
    for name, files in cases.items():
        got = _browser({**files, "/api/runs/r1?parts=summary": [200, _doc()]}, """
          const d = await api.getSavedRun('r1');
          console.log(JSON.stringify({ urls: seen.map(s => s.url), access: seen.at(-1).access, from: d.from || null, id: d.result.run_id }));""")
        assert got["urls"] == ["/data/runs/r1.json", "/api/runs/r1?parts=summary"], name   # 가벼운 문서를 모르는 서버는 전체 문서를 준다
        assert got["access"] == "Tq3-x_9LmZ" and got["from"] is None and got["id"] == "r1", name


@needs_node
def test_without_the_marker_the_screen_asks_the_server_directly():
    for metas in ({}, {"dg-snapshots": "https://elsewhere.example/"}):
        got = _browser({"/api/runs/r1?parts=summary": [200, _doc()], "/data/runs/r1.json": [200, LIGHT]}, """
          await api.getSavedRun('r1');
          console.log(JSON.stringify(seen.map(s => s.url)));""", metas=metas)
        assert got == ["/api/runs/r1?parts=summary"]                                     # 로컬 서버·읽기 전용 데모, 다른 사이트를 가리키는 표시는 쓰지 않는다


@needs_node
def test_broken_part_falls_back_to_a_fresh_server_document():
    got = _browser({"/data/runs/r1.json": [200, LIGHT], "/data/runs/r1/events.json": [200, {"rows": []}],
                    "/data/runs/r1/evidence.json": [200, EVIDENCE], "/api/runs/r1": [200, _doc(review={"S1": {"decision": "approve"}})]}, """
      const full = await api.getSavedRun('r1', { full: true });
      let err = null;
      try { await api.getRunPart(R.mergePart(JSON.parse(JSON.stringify(full)), 'x', {}), 'events'); } catch (e) { err = e.message; }
      const bad = { ...R.mergePart({ parts: { events: { url: 'https://evil.example/x.json' } } }, 'x', {}) };
      let refused = null;
      try { await R.fetchPart(bad, 'events'); } catch (e) { refused = e.message; }
      console.log(JSON.stringify({ full, last: seen.at(-1), err, refused }));""")
    assert got["full"]["review"] == {"S1": {"decision": "approve"}} and "parts" not in got["full"]   # 서버의 전체 문서
    assert got["last"] == {"url": "/api/runs/r1", "access": "Tq3-x_9LmZ", "cache": "no-cache"}        # 브라우저 저장본을 쓰지 않고 다시 확인
    assert got["err"] == "no part events" and got["refused"] == "no part events"


@needs_node
def test_showcase_hint_is_read_only_when_it_is_a_run_id():
    got = _browser({}, """
      const ok = R.showcaseHint();
      const bad = R.showcaseHint({ querySelector: () => ({ getAttribute: () => '../x" onload=1' }) });
      const none = R.showcaseHint({ querySelector: () => null });
      console.log(JSON.stringify({ ok, bad, none }));""", metas={"dg-snapshots": "/data/runs/", "dg-showcase": AKRE})
    assert got == {"ok": AKRE, "bad": None, "none": None}


@needs_node
def test_light_view_from_the_api_loads_its_parts_through_the_api():
    """서버가 ?parts=summary 에 가벼운 문서를 주면(diligent.snapshot.split(…, base="/api/runs/")) 부분도 접근 코드를 붙여 API 로 받는다."""
    light = _doc(rev="abc", parts={"events": {"url": "/api/runs/r1/events.json"}, "evidence": {"url": "/api/runs/r1/evidence.json", "ids": ["E1"]}})
    got = _browser({"/api/runs/r1?parts=summary": [200, light], "/api/runs/r1/events.json": [200, EVENTS],
                    "/api/runs/r1/evidence.json": [200, EVIDENCE]}, """
      const light = await api.getSavedRun('r1');
      const full = R.mergePart(R.mergePart(light, 'events', await api.getRunPart(light, 'events')), 'evidence', await api.getRunPart(light, 'evidence'));
      console.log(JSON.stringify({ full, seen }));""")
    assert [s["url"] for s in got["seen"]] == ["/data/runs/r1.json", "/api/runs/r1?parts=summary", "/api/runs/r1/events.json", "/api/runs/r1/evidence.json"]
    assert all(s["access"] == "Tq3-x_9LmZ" for s in got["seen"][1:]) and "parts" not in got["full"]


@needs_node
def test_early_fetch_starts_the_copy_named_by_the_address(built):
    """index.html 의 짧은 스크립트: 실행 주소면 그 실행의 사본을, 소개 화면이면 시연용 실행의 사본을 화면 모듈보다 먼저 받는다."""
    out, _env, _summary = built
    script = re.search(r"<script>(\(function\(\)\{var h=location\.hash.*?)</script>", (out / "index.html").read_text(encoding="utf-8")).group(1)
    cases = {"": None, "#/": None, "#": None, f"#/runs/{ARKK}/activity": None, f"#run={AKRE}": None, "#/runs/r-1/activity": None,
             "#/new": None, "#/portfolio": None}
    got = _node(f"""
      const out = {{}};
      for (const hash of {json.dumps(list(cases))}) {{
        const added = [];
        globalThis.location = {{ hash }};
        globalThis.document = {{ createElement: () => ({{}}), head: {{ appendChild: l => added.push({{ rel: l.rel, as: l.as, cors: l.crossOrigin, href: l.href }}) }} }};
        (0, eval)({json.dumps(script)});
        out[hash] = added;
      }}
      console.log(JSON.stringify(out));""")
    link = lambda rid: [{"rel": "preload", "as": "fetch", "cors": "anonymous", "href": f"/data/runs/{rid}.json"}]  # noqa: E731
    assert got[""] == got["#/"] == got["#"] == link(AKRE)
    assert got[f"#/runs/{ARKK}/activity"] == link(ARKK) and got[f"#run={AKRE}"] == link(AKRE)
    assert got["#/runs/r-1/activity"] == []                      # 사본이 없는 실행(방문자가 돌린 점검 등)은 미리 받지 않는다
    assert got["#/new"] == got["#/portfolio"] == []


@needs_node
def test_runs_without_a_snapshot_go_straight_to_the_api():
    """사본 목록(<meta name="dg-snapshot-ids">)에 없는 실행은 사본을 찾지 않는다(404 를 내지 않고 바로 서버 API 로).
    목록 표시가 없는 예전 빌드에서는 전처럼 모든 실행에서 사본을 찾아본다."""
    got = _node(f"""
      import {{ fetchSnapshot, snapshotIds }} from '{(JS / "runload.js").as_posix()}';
      const calls = [];
      const fetchImpl = async url => {{ calls.push(url); return {{ ok: true, json: async () => ({{ result: {{ run_id: url.split('/').pop().replace('.json', ''), status: 'completed' }} }}) }}; }};
      const doc = meta => ({{ querySelector: sel => (sel.includes('dg-snapshot-ids') && meta != null ? {{ getAttribute: () => meta }} : null) }});
      const listed = snapshotIds(doc('{AKRE} {ARKK}'));
      const a = await fetchSnapshot('{AKRE}', {{ base: '/data/runs/', ids: listed, fetchImpl }});
      const b = await fetchSnapshot('20261112-022700-da91cd', {{ base: '/data/runs/', ids: listed, fetchImpl }});
      const c = await fetchSnapshot('20261112-022700-da91cd', {{ base: '/data/runs/', ids: snapshotIds(doc(null)), fetchImpl }});
      console.log(JSON.stringify({{ a: a?.from, b, c: c?.from, calls, size: listed.size, none: snapshotIds(doc(null)) }}));""")
    assert got["a"] == "snapshot" and got["b"] is None and got["c"] == "snapshot" and got["size"] == 2 and got["none"] is None
    assert got["calls"] == [f"/data/runs/{AKRE}.json", "/data/runs/20261112-022700-da91cd.json"]   # 목록에 없는 실행은 요청하지 않았다


# ---------------------------------------------------------------- 서버에 닿지 못할 때의 시연용 목록
def test_static_run_list_holds_only_the_exported_demo_runs_with_their_snapshot_rev(built):
    """data/runs-list.json: 사본으로 내보낸 실행(시연용으로 고정한 공개 실행)의 목록 줄만, 서버 목록과 같은 모양에 사본의 판(rev)."""
    out, _env, _summary = built
    rows = json.loads((out / "data" / "runs-list.json").read_text(encoding="utf-8"))
    assert sorted(r["run_id"] for r in rows) == sorted([AKRE, ARKK])          # 방문자 점검·가상 데이터·숫자 대조 실패는 없다
    for r in rows:
        assert r["demo"] is True and r["status"] == "completed" and r["recommendation"] and r["v"] is None
        assert r["rev"] == _load(out, r["run_id"])[0]["rev"]
    index = (out / "index.html").read_text(encoding="utf-8")
    assert '<meta name="dg-runs-list" content="/data/runs-list.json">' in index


def test_no_static_run_list_marker_without_exported_runs():
    html = '<html><head></head><body><script type="module" src="assets/js/app.js"></script></body></html>'
    assert "dg-runs-list" not in site.prepare_index(html, [], None, [])
    assert '<meta name="dg-runs-list" content="/data/runs-list.json">' in site.prepare_index(html, [], None, [], runs_list="/data/runs-list.json")


LISTED = [{"run_id": "r1", "status": "completed", "demo": True, "rev": "abc", "manager": "Akre Capital Management"}]
WITH_LIST = {"dg-snapshots": "/data/runs/", "dg-runs-list": "/data/runs-list.json"}


@needs_node
def test_run_list_falls_back_to_the_demo_list_when_the_server_does_not_answer():
    """서버·터널이 5xx 를 주거나 연결이 끊기면 시연용 목록을 쓰고 offline 을 붙인다. 접근 코드가 틀렸으면(401) 쓰지 않는다."""
    got = _browser({"/api/runs?versions=1": [502, {"detail": "bad gateway"}], "/data/runs-list.json": [200, LISTED]}, """
      const rows = await api.listRuns();
      console.log(JSON.stringify({ ids: rows.map(r => r.run_id), offline: rows.offline === true, rev: rows[0].rev,
                                   seen: seen.map(s => [s.url, s.access]) }));""", WITH_LIST)
    assert got["ids"] == ["r1"] and got["offline"] is True and got["rev"] == "abc"
    assert got["seen"] == [["/api/runs?versions=1", "Tq3-x_9LmZ"], ["/data/runs-list.json", None]]   # 정적 목록에는 코드를 보내지 않는다


@needs_node
def test_run_list_does_not_fall_back_on_a_wrong_code_or_without_a_code():
    got = _browser({"/api/runs?versions=1": [401, {"detail": "접근 코드가 필요합니다", "code_required": True}],
                    "/data/runs-list.json": [200, LISTED]}, """
      let wrong = null;
      try { await api.listRuns(); } catch (e) { wrong = e.status; }
      localStorage.setItem('diligent.access', '');
      console.log(JSON.stringify({ wrong, seen: seen.map(s => s.url) }));""", WITH_LIST)
    assert got["wrong"] == 401 and got["seen"] == ["/api/runs?versions=1"]


@needs_node
def test_run_list_uses_the_server_when_it_answers_and_has_no_offline_mark():
    got = _browser({"/api/runs?versions=1": [200, LISTED + [{"run_id": "r2", "status": "completed"}]],
                    "/data/runs-list.json": [200, LISTED]}, """
      const rows = await api.listRuns();
      console.log(JSON.stringify({ ids: rows.map(r => r.run_id), offline: rows.offline === true, seen: seen.map(s => s.url) }));""", WITH_LIST)
    assert got["ids"] == ["r1", "r2"] and got["offline"] is False and got["seen"] == ["/api/runs?versions=1"]


@needs_node
def test_network_failure_also_falls_back_and_missing_list_rethrows():
    got = _browser({"/data/runs-list.json": [200, LISTED]}, """
      const real = globalThis.fetch;
      globalThis.fetch = async (url, init) => { if (String(url).startsWith('/api/')) throw new TypeError('Failed to fetch'); return real(url, init); };
      const rows = await api.listRuns();
      let err = null;
      globalThis.fetch = async (url, init) => { if (String(url).startsWith('/api/')) throw new TypeError('Failed to fetch'); return new Response('nope', { status: 404 }); };
      try { await api.listRuns(); } catch (e) { err = e.name || 'error'; }
      console.log(JSON.stringify({ ids: rows.map(r => r.run_id), offline: rows.offline === true, err }));""", WITH_LIST)
    assert got["ids"] == ["r1"] and got["offline"] is True and got["err"] == "TypeError"


@needs_node
def test_preview_list_paints_first_and_is_marked_preliminary():
    """서버 목록을 기다리는 동안 그릴 시연용 목록: 정적 파일에서 읽고(접근 코드를 보내지 않음) preliminary 를 붙인다.
    접근 코드가 없거나 목록 표시가 없으면 null."""
    got = _browser({"/data/runs-list.json": [200, LISTED]}, """
      const a = await api.previewRuns();
      localStorage.setItem('diligent.access', '');
      console.log(JSON.stringify({ ids: a.map(r => r.run_id), pre: a.preliminary === true, offline: a.offline === true,
                                   seen: seen.map(s => [s.url, s.access]) }));""", WITH_LIST)
    assert got["ids"] == ["r1"] and got["pre"] is True and got["offline"] is False
    assert got["seen"] == [["/data/runs-list.json", None]]
    none = _browser({"/data/runs-list.json": [200, LISTED]}, """
      const a = await api.previewRuns();
      console.log(JSON.stringify({ a, n: seen.length }));""", {"dg-snapshots": "/data/runs/"})
    assert none == {"a": None, "n": 0}
