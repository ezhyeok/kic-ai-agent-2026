"""읽기 전용 시연 사이트(scripts/make_readonly_site.py).

정적 파일이 서버가 같은 실행에 내주는 응답과 같은지, vercel.json 규칙이 화면이 부르는 경로를 모두 덮는지(외부 주소 없이),
화면이 부르는 API 가운데 사이트에 없는 것은 읽기 전용 화면에서 숨기는 것뿐인지, .env 의 값이 실리면 만들지 않는지 본다.
"""

import importlib.util
import json
import re
import shutil
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import diligent.server as server

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("make_readonly_site", ROOT / "scripts" / "make_readonly_site.py")
site = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(site)

SECRET = "test-origin-secret-0123456789abcdef"


def _sample_runs() -> list[Path]:
    """시연 실행 가운데 운용사 모드 한 건과 펀드 모드 한 건(내려받기 파일까지 만들므로 둘만 쓴다)."""
    picks: dict[str, Path] = {}
    for p in sorted((ROOT / "demo_runs").glob("*.json"), reverse=True):
        mode = (json.loads(p.read_text(encoding="utf-8"))["result"].get("input") or {}).get("mode") or "manager"
        picks.setdefault(mode, p)
    return list(picks.values())


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    runs = _sample_runs()
    if not runs:
        pytest.skip("demo_runs 에 시연 실행이 없음")
    base = tmp_path_factory.mktemp("readonly")
    demo = base / "demo"
    demo.mkdir()
    for p in runs:
        shutil.copy(p, demo / p.name)
    env = base / ".env"
    env.write_text(f"DILIGENT_ORIGIN_SECRET={SECRET}\nSEC_USER_AGENT=Test Person test.person@example.com\n", encoding="utf-8")
    out = base / "site"
    summary = site.build(out, demo, env_file=env)
    return out, demo, [p.stem for p in runs], summary


def test_static_files_match_server_responses(built, tmp_path, monkeypatch):
    out, demo, ids, summary = built
    monkeypatch.setattr(server, "RUNS", tmp_path)            # 시연 실행만 있는 서버
    monkeypatch.setattr(server, "DEMO_RUNS", demo)
    client = TestClient(server.app)
    assert summary["runs"] == len(ids)
    listing = json.loads((out / "data" / "runs.json").read_text(encoding="utf-8"))
    assert listing == client.get("/api/runs").json() and all(r["demo"] for r in listing)
    config = json.loads((out / "vercel.json").read_text(encoding="utf-8"))
    for rid in ids:
        assert json.loads((out / "data" / "runs" / f"{rid}.json").read_text(encoding="utf-8")) == client.get(f"/api/runs/{rid}").json()
        assert (out / "data" / "runs" / rid / "events.txt").read_text(encoding="utf-8") == client.get(f"/api/runs/{rid}/events").text
        for kind in ("docx", "xlsx"):
            res = client.get(f"/api/runs/{rid}/export.{kind}")
            target, headers = site.resolve(out, config, f"/api/runs/{rid}/export.{kind}")
            assert ("Content-Disposition", res.headers["content-disposition"]) in headers
            assert zipfile.is_zipfile(target) and target.stat().st_size > 1000


def test_vercel_rules_cover_ui_paths_without_external_backend(built):
    out, _demo, ids, _summary = built
    raw = (out / "vercel.json").read_text(encoding="utf-8")
    config = json.loads(raw)
    assert "http" not in raw and "routes" not in config                  # 외부 서버로 넘기는 규칙이 없다
    rid = ids[0]
    for path in ("/api/runs", f"/api/runs/{rid}", f"/api/runs/{rid}/events", f"/api/runs/{rid}/export.docx", f"/api/runs/{rid}/export.xlsx"):
        target, _ = site.resolve(out, config, path)
        assert target is not None and target.is_file(), path
    _, headers = site.resolve(out, config, f"/api/runs/{rid}/events")
    assert ("Content-Type", "text/event-stream; charset=utf-8") in headers
    for path in ("/api/runs/no-such-run", "/api/portfolio", "/api/managers/search", "/api/runs/x/review"):
        assert site.resolve(out, config, path)[0] is None, path
    index = (out / "index.html").read_text(encoding="utf-8")
    assert site.FLAG in index and site.FLAG not in (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    assert not site.find_leaks(out, None) and not (out / ".env").exists()


# 화면이 부르는 API 경로(쿼리 제외, ${…} 는 <x>) 가운데 정적 사이트에 없는 것. 읽기 전용 화면은 이 기능을 숨긴다(web/assets/js/mode.js).
LIVE_ONLY = {"/api/managers/search", "/api/managers/suggestions", "/api/managers/profile", "/api/funds/search",
             "/api/portfolio", "/api/portfolio/freshness", "/api/portfolio/reviews", "/api/runs/<x>/review",
             "/api/runs/<x>/grounding/try",  # 숫자를 바꿔 직접 확인: 서버가 다시 대조한다. 읽기 전용 화면은 그 구획을 그리지 않는다
             "/api/limits",  # 로컬 주소인지('다시 점검'을 보여 줄지). 읽기 전용 데모에서는 보내지 않는다(live)
             # 위탁 계좌 보유내역 파일 올리기·형식 안내·예시 파일: 새 점검 화면에서만 쓴다(읽기 전용 화면에는 새 점검이 없다)
             "/api/holdings", "/api/holdings/format", "/api/holdings/sample"}


def test_every_ui_api_path_is_exported_or_hidden(built):
    out, _demo, ids, _summary = built
    config = json.loads((out / "vercel.json").read_text(encoding="utf-8"))
    paths = set()
    for js in (ROOT / "web" / "assets" / "js").rglob("*.js"):
        for m in re.finditer(r"(?:fetch|EventSource)\(\s*[`'\"](/api/[^`'\"?]*)", js.read_text(encoding="utf-8")):
            paths.add(re.sub(r"\$\{[^}]*\}", "<x>", m.group(1)).split("$")[0])
    assert paths, "화면 코드에서 API 경로를 찾지 못함"
    for path in sorted(paths - LIVE_ONLY):
        sample = path.replace("<x>", ids[0])
        sample = sample.replace(f"export.{ids[0]}", "export.docx")               # export.${kind}
        assert site.resolve(out, config, sample)[0] is not None, f"정적 사이트에 없고 읽기 전용 화면에서 숨기지도 않는 경로: {path}"
    api = (ROOT / "web" / "assets" / "js" / "api.js").read_text(encoding="utf-8")
    for name in ("startRun", "saveReview", "myReview", "searchManagers", "searchFunds", "managerSuggestions", "managerProfile",
                 "getPortfolio", "getFreshness", "getFundFreshness", "listBatch", "startBatch", "cancelBatch", "getLimits",
                 "tryGrounding"):
        assert re.search(rf"export const {name} = live\(", api), f"{name} 는 읽기 전용 데모에서 요청을 보내지 않아야 한다"


def test_previous_review_links_open_only_runs_in_the_copy(tmp_path, monkeypatch):
    """지난 점검을 열 수 있는지(available)는 사본에 넣은 실행으로 정한다: Akre 의 지난 점검은 함께 넣었으니 열리고, 그 지난 점검의
    지난 점검과 ARKK 의 지난 점검(보관 폴더로 옮김)은 사본에 없으니 화면이 '보관됨'으로 적는다. 서버 응답과도 같아야 한다."""
    akre, akre_prev, arkk = "20261111-101456-2d5ed2", "20261111-100651-77d978", "20261111-101253-a8f689"
    if not all((ROOT / "demo_runs" / f"{r}.json").exists() for r in (akre, akre_prev, arkk)):
        pytest.skip("시연 실행이 없음")
    demo = tmp_path / "demo"
    demo.mkdir()
    for r in (akre, akre_prev, arkk):
        shutil.copy(ROOT / "demo_runs" / f"{r}.json", demo / f"{r}.json")
    out = tmp_path / "site"
    site.build(out, demo, env_file=None)
    static = {r: json.loads((out / "data" / "runs" / f"{r}.json").read_text(encoding="utf-8")) for r in (akre, akre_prev, arkk)}
    pr = {r: d["result"]["previous_review"] for r, d in static.items()}
    assert pr[akre]["run_id"] == akre_prev and pr[akre]["available"] is True
    assert pr[akre_prev]["available"] is False and pr[arkk]["available"] is False
    monkeypatch.setattr(server, "RUNS", tmp_path / "empty")
    monkeypatch.setattr(server, "DEMO_RUNS", demo)
    client = TestClient(server.app)
    for r, d in static.items():
        assert d == client.get(f"/api/runs/{r}").json()


def test_build_refuses_env_values_and_keeps_previous_site(built, tmp_path):
    out, demo, ids, _summary = built
    leaky = tmp_path / "demo"
    leaky.mkdir()
    doc = json.loads((demo / f"{ids[0]}.json").read_text(encoding="utf-8"))
    doc["result"]["input"]["thesis"] += f" {SECRET}"
    (leaky / f"{ids[0]}.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    env = tmp_path / ".env"
    env.write_text(f"DILIGENT_ORIGIN_SECRET={SECRET}\n", encoding="utf-8")
    before = (out / "data" / "runs.json").read_bytes()
    with pytest.raises(SystemExit, match="DILIGENT_ORIGIN_SECRET"):
        site.build(out, leaky, env_file=env)
    assert (out / "data" / "runs.json").read_bytes() == before                   # 앞서 만든 사이트는 그대로
    assert not list(out.parent.glob(f".{out.name}-*"))                            # 임시 폴더도 남기지 않는다
