import json
from pathlib import Path

from fastapi.testclient import TestClient

from diligent import server

RUN_ID = "20261110-111535-5208ab"


def _events(text):
    out = []
    for block in text.strip().split("\n\n"):
        lines = dict(l.split(": ", 1) for l in block.split("\n") if ": " in l)
        out.append(lines)
    return out


def test_stream_resumes_after_last_event_id(monkeypatch):
    monkeypatch.chdir(Path(__file__).parent.parent)
    saved = json.loads(Path("demo_runs", f"{RUN_ID}.json").read_text(encoding="utf-8"))["events"]
    c = TestClient(server.app)
    full = _events(c.get(f"/api/runs/{RUN_ID}/events").text)
    assert [e["id"] for e in full[:-1]] == [str(i) for i in range(len(saved))]
    assert full[-1].get("event") == "end"
    part = _events(c.get(f"/api/runs/{RUN_ID}/events", headers={"Last-Event-ID": "9"}).text)
    assert part[0]["id"] == "10" and json.loads(part[0]["data"]) == saved[10]
    assert len(part) == len(full) - 10
