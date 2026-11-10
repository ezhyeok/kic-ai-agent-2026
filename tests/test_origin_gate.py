from pathlib import Path

from fastapi.testclient import TestClient

from diligent import server

SECRET = "s" * 40


def _client(monkeypatch):
    monkeypatch.chdir(Path(__file__).parent.parent)
    return TestClient(server.app)  # TestClient 의 scope["server"] 는 ("testserver", 80)


def test_local_port_needs_no_secret(monkeypatch):
    monkeypatch.delenv("DILIGENT_PUBLIC_PORT", raising=False)
    assert _client(monkeypatch).get("/api/runs").status_code == 200
    monkeypatch.setenv("DILIGENT_PUBLIC_PORT", "8766")  # 다른 포트로 들어온 요청은 검사하지 않음
    monkeypatch.setenv("DILIGENT_ORIGIN_SECRET", SECRET)
    assert _client(monkeypatch).get("/api/runs").status_code == 200


def test_public_port_requires_matching_secret(monkeypatch):
    monkeypatch.setenv("DILIGENT_PUBLIC_PORT", "80")
    monkeypatch.setenv("DILIGENT_ORIGIN_SECRET", SECRET)
    c = _client(monkeypatch)
    assert c.get("/api/runs").status_code == 403
    assert c.get("/").status_code == 403
    assert c.get("/api/runs", headers={"x-origin-secret": "wrong"}).status_code == 403
    assert c.post("/api/runs", json={"manager": "x", "thesis": "y"}).status_code == 403
    assert c.get("/api/runs", headers={"x-origin-secret": SECRET}).status_code == 200


def test_public_port_without_configured_secret_rejects_everything(monkeypatch):
    monkeypatch.setenv("DILIGENT_PUBLIC_PORT", "80")
    monkeypatch.delenv("DILIGENT_ORIGIN_SECRET", raising=False)
    c = _client(monkeypatch)
    assert c.get("/api/runs").status_code == 403
    assert c.get("/api/runs", headers={"x-origin-secret": ""}).status_code == 403
