import json

import pytest
from fastapi.testclient import TestClient

import diligent.server as server


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "RUNS", tmp_path)
    monkeypatch.setattr(server, "DEMO_RUNS", tmp_path / "none")
    doc = {"result": {"run_id": "r1", "created_at": "2026-11-10T00:00:00+00:00", "status": "completed",
                      "input": {"manager": "M", "as_of": None}, "source": {"synthetic": True},
                      "brief": {"overall": {"recommendation": "WATCH"}}},
           "events": [{"t": 0, "agent": "harness", "kind": "phase", "title": "x"}]}
    (tmp_path / "r1.json").write_text(json.dumps(doc))
    return TestClient(server.app)


def test_list_get_review(client, tmp_path):
    runs = client.get("/api/runs").json()
    assert runs[0]["run_id"] == "r1" and runs[0]["recommendation"] == "WATCH"
    assert client.get("/api/runs/r1").json()["result"]["status"] == "completed"
    assert client.get("/api/runs/nope").status_code == 404
    r = client.post("/api/runs/r1/review", json={"decisions": {"S1": {"decision": "reject", "memo": "분할 착시"}}})
    assert r.json()["saved"] == 1 and r.json()["added"] == 1 and r.json()["review_log"]["verified"] is True
    saved = json.loads((tmp_path / "r1.json").read_text())
    assert saved["review"]["S1"]["memo"] == "분할 착시"


def test_events_replay_finished_run(client):
    body = client.get("/api/runs/r1/events").text
    assert '"kind": "phase"' in body and "event: end" in body


def test_index_served(client):
    assert "DiliGent" in client.get("/").text


NEW_DOC = {
    "result": {"run_id": "r2", "created_at": "2026-11-11T00:00:00+00:00", "status": "completed",
               "input": {"manager": "M", "as_of": None}, "source": {"synthetic": False},
               "brief": {"overall": {"recommendation": "REVIEW", "headline": "두 분기 연속 순매도가 확인되어 심층 점검 상정을 권고한다.",
                                     "summary": "요약"},
                         "assumption_status": [{"assumption_id": "A1", "status": "HOLDS"},
                                               {"assumption_id": "A2", "status": "BROKEN"},
                                               {"assumption_id": "A3", "status": "BROKEN"},
                                               {"assumption_id": "A4", "status": "UNVERIFIABLE"}]}},
    "events": [{"t": 0, "agent": "harness", "kind": "phase", "title": "x"},
               {"t": 131.5, "agent": "harness", "kind": "phase", "title": "완료"}],
}


def test_list_items_carry_headline_counts_and_duration(client, tmp_path):
    (tmp_path / "r2.json").write_text(json.dumps(NEW_DOC))
    runs = {r["run_id"]: r for r in client.get("/api/runs").json()}
    assert runs["r2"]["headline"] == "두 분기 연속 순매도가 확인되어 심층 점검 상정을 권고한다."
    assert runs["r2"]["counts"] == {"HOLDS": 1, "WEAKENED": 0, "BROKEN": 2, "UNVERIFIABLE": 1}
    assert runs["r2"]["duration_s"] == 131.5 and runs["r2"]["recommendation"] == "REVIEW"
    # 새 필드가 없던 때 저장된 실행도 목록에 나온다(없는 값은 None)
    assert runs["r1"]["headline"] is None and runs["r1"]["duration_s"] == 0
    assert runs["r1"]["counts"] == {"HOLDS": 0, "WEAKENED": 0, "BROKEN": 0, "UNVERIFIABLE": 0}


def test_list_item_without_brief_or_events(client, tmp_path):
    doc = json.loads(json.dumps(NEW_DOC))
    doc["result"].update(run_id="r3", status="failed", brief=None)
    doc["events"] = []
    (tmp_path / "r3.json").write_text(json.dumps(doc))
    item = next(r for r in client.get("/api/runs").json() if r["run_id"] == "r3")
    assert item["headline"] is None and item["counts"] is None and item["duration_s"] is None


def test_run_in_both_folders_is_listed_once_as_demo(client, tmp_path, monkeypatch):
    demo = tmp_path / "demo"
    demo.mkdir()
    monkeypatch.setattr(server, "DEMO_RUNS", demo)
    (tmp_path / "r2.json").write_text(json.dumps(NEW_DOC))
    (demo / "r2.json").write_text(json.dumps(NEW_DOC))
    runs = client.get("/api/runs").json()
    assert [(r["run_id"], r["demo"]) for r in runs] == [("r1", False), ("r2", True)]


def test_saved_demo_runs_without_new_fields_still_load(monkeypatch):
    """저장소의 시연용 실행(가정 label, 한 줄 결론, 근거 종류가 없던 때의 형식)이 API로 그대로 열린다."""
    from pathlib import Path

    monkeypatch.chdir(Path(__file__).parent.parent)
    monkeypatch.setattr(server, "RUNS", Path("no-such-folder"))
    monkeypatch.setattr(server, "DEMO_RUNS", Path("tests", "fixtures", "old_runs"))  # 예전 형식 실행 모음
    c = TestClient(server.app)
    listed = c.get("/api/runs").json()
    assert listed and all(r["demo"] for r in listed)
    assert len({r["run_id"] for r in listed}) == len(listed)
    for item in listed:
        assert item["headline"] is None and item["duration_s"] > 0
        assert sum(item["counts"].values()) > 0
        doc = c.get(f"/api/runs/{item['run_id']}").json()
        r = doc["result"]
        assert r["status"] == "completed" and r["brief"]["overall"]["summary"]
        assert "label" not in r["assumptions"][0] and "headline" not in r["brief"]["overall"]
        # 근거 종류는 예전 제목·출처 구분에서 채워 준다(파일은 고치지 않는다)
        types = [e["type"] for e in r["evidence"]]
        assert all(types) and {"assumptions", "manager_search", "quarter_list", "filing", "compare", "checks",
                               "trend", "position", "adviser"} >= set(types)
        assert r["evidence"][0]["type"] == "assumptions" and all(e["display"] is None for e in r["evidence"])
    saved = json.loads(Path("tests", "fixtures", "old_runs", f"{listed[0]['run_id']}.json").read_text(encoding="utf-8"))
    assert "type" not in saved["result"]["evidence"][0]
