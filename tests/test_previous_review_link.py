"""'지난 점검 열기' 링크: 서버가 실행 문서를 내줄 때 지난 점검(result.previous_review)이 가리키는 실행을 지금 열 수 있는지
(available)를 붙인다. 보관 폴더(runs/archive/)로 옮긴 실행은 열 수 없으므로 화면이 링크 대신 '지난 점검 기록(보관됨)'을 적는다.
값은 읽을 때마다 계산하고 파일에는 저장하지 않는다.
"""

import json
from pathlib import Path

from fastapi.testclient import TestClient

import diligent.server as server

ROOT = Path(__file__).resolve().parent.parent
ARKK = "20261111-101253-a8f689"            # 지난 점검(20261111-093215-852f6a)을 보관 폴더로 옮긴 시연 실행
ARKK_PREVIOUS = "20261111-093215-852f6a"


def _doc(run_id: str, previous: str | None) -> dict:
    pr = {"found": True, "run_id": previous, "reviewed_on": "2026-11-11", "recommendation": "MAINTAIN"} if previous else {"found": False}
    return {"result": {"run_id": run_id, "created_at": "2026-11-11T10:00:00+09:00", "status": "completed",
                       "input": {"manager": "가상 운용사", "as_of": None}, "source": {"synthetic": True}, "evidence": [],
                       "previous_review": pr}, "events": []}


def _client(tmp_path, monkeypatch):
    runs, demo = tmp_path / "runs", tmp_path / "demo"
    runs.mkdir()
    demo.mkdir()
    monkeypatch.setattr(server, "RUNS", runs)
    monkeypatch.setattr(server, "DEMO_RUNS", demo)
    monkeypatch.setattr(server, "ACTIVE", {})
    monkeypatch.delenv("DILIGENT_PUBLIC_PORT", raising=False)
    return TestClient(server.app), runs, demo


def _write(folder: Path, doc: dict) -> Path:
    p = folder / f"{doc['result']['run_id']}.json"
    p.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return p


def test_previous_review_is_unavailable_until_its_run_is_back(tmp_path, monkeypatch):
    client, runs, demo = _client(tmp_path, monkeypatch)
    path = _write(runs, _doc("20261111-120000-aaaaaa", "20261111-110000-bbbbbb"))
    before = path.read_bytes()
    get = lambda: client.get("/api/runs/20261111-120000-aaaaaa").json()["result"]["previous_review"]  # noqa: E731
    assert get()["available"] is False                                       # 보관 폴더로 옮긴 실행(어디에도 없음)
    (runs / "archive").mkdir()
    _write(runs / "archive", _doc("20261111-110000-bbbbbb", None))
    assert get()["available"] is False                                       # 보관 폴더는 열 수 있는 곳이 아니다
    _write(demo, _doc("20261111-110000-bbbbbb", None))
    assert get()["available"] is True                                        # 시연용 사본에 있으면 열린다
    (demo / "20261111-110000-bbbbbb.json").unlink()
    _write(runs, _doc("20261111-110000-bbbbbb", None))
    assert get()["available"] is True
    assert path.read_bytes() == before                                       # 읽을 때만 붙이고 파일에는 쓰지 않는다


def test_running_previous_review_counts_as_available_and_odd_ids_are_not_looked_up(tmp_path, monkeypatch):
    client, runs, _demo = _client(tmp_path, monkeypatch)
    _write(runs, _doc("20261111-120000-aaaaaa", "20261111-110000-cccccc"))
    monkeypatch.setitem(server.ACTIVE, "20261111-110000-cccccc", object())
    assert client.get("/api/runs/20261111-120000-aaaaaa").json()["result"]["previous_review"]["available"] is True
    (tmp_path / "secret.json").write_text("{}", encoding="utf-8")
    _write(runs, _doc("20261111-120000-dddddd", "../secret"))               # 실행 번호 글자가 아니면 파일을 찾지 않는다
    assert client.get("/api/runs/20261111-120000-dddddd").json()["result"]["previous_review"]["available"] is False


def test_first_review_has_no_availability_field(tmp_path, monkeypatch):
    client, runs, _demo = _client(tmp_path, monkeypatch)
    _write(runs, _doc("20261111-120000-aaaaaa", None))
    assert client.get("/api/runs/20261111-120000-aaaaaa").json()["result"]["previous_review"] == {"found": False}


def test_arkk_demo_run_points_to_an_archived_review(monkeypatch):
    if not (ROOT / "demo_runs" / f"{ARKK}.json").exists():
        import pytest
        pytest.skip("ARKK 시연 실행이 없음")
    monkeypatch.chdir(ROOT)
    monkeypatch.delenv("DILIGENT_PUBLIC_PORT", raising=False)
    monkeypatch.setattr(server, "RUNS", ROOT / "tests" / "fixtures" / "no_such_runs_dir")   # 시연 실행만 있는 서버
    monkeypatch.setattr(server, "DEMO_RUNS", ROOT / "demo_runs")
    pr = TestClient(server.app).get(f"/api/runs/{ARKK}").json()["result"]["previous_review"]
    assert pr["run_id"] == ARKK_PREVIOUS and pr["available"] is False
