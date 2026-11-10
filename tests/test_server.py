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
    assert r.json() == {"saved": 1}
    saved = json.loads((tmp_path / "r1.json").read_text())
    assert saved["review"]["S1"]["memo"] == "분할 착시"


def test_events_replay_finished_run(client):
    body = client.get("/api/runs/r1/events").text
    assert '"kind": "phase"' in body and "event: end" in body


def test_index_served(client):
    assert "DiliGent" in client.get("/").text
