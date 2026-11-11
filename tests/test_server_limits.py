"""공개 주소의 실행 수 제한(서버): GET /api/limits, 접속 위치(IP)별 하루 한도, 접근 코드, 실행 계층 고르기.
모델을 부르지 않는다(실행 본체 execute 를 가짜로 바꾼다)."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from diligent import server
from diligent.public_limits import PublicLimits

SECRET = "s" * 40
ROOT = Path(__file__).resolve().parent.parent
RUN = {"manager": "Sample Value", "thesis": "옵션을 쓰지 않는 운용사다.", "source": "fixture"}


@pytest.fixture()
def public(monkeypatch):
    """TestClient 의 요청은 80 번 포트로 들어온 것으로 보인다: 80 을 공개용 포트로 둔다."""
    monkeypatch.chdir(ROOT)
    monkeypatch.setenv("DILIGENT_PUBLIC_PORT", "80")
    monkeypatch.setenv("DILIGENT_ORIGIN_SECRET", SECRET)
    monkeypatch.setenv("DILIGENT_MAX_ACTIVE_RUNS", "10")
    for k in ("DILIGENT_PUBLIC_DAILY_RUNS", "DILIGENT_PUBLIC_RUNS_PER_IP", "DILIGENT_PUBLIC_RUN_CODE"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(server, "PUBLIC_LIMITS", PublicLimits.from_env())
    monkeypatch.setattr(server, "ACTIVE", {})
    started = []

    async def fake_execute(inv, backend, rec, out_dir, run_id=None):
        started.append((inv.manager_query, type(backend).__name__))

    monkeypatch.setattr(server, "execute", fake_execute)
    client = TestClient(server.app)
    client.started = started
    return client


def _h(ip=None, **extra):
    h = {"x-origin-secret": SECRET, **extra}
    if ip:
        h["x-vercel-forwarded-for"] = ip
    return h


def test_limits_endpoint_on_the_local_port(monkeypatch):
    monkeypatch.chdir(ROOT)
    monkeypatch.delenv("DILIGENT_PUBLIC_PORT", raising=False)
    r = TestClient(server.app).get("/api/limits")
    assert r.status_code == 200 and r.json()["public"] is False


def test_limits_endpoint_reports_what_is_left_and_which_header_without_the_ip(public):
    r = public.get("/api/limits", headers=_h("203.0.113.7", **{"x-forwarded-for": "198.51.100.2"}))
    body = r.json()
    assert r.status_code == 200 and body == {"public": True, "global_left": 20, "global_limit": 20, "per_ip_left": 2,
                                             "per_ip_limit": 2, "ip_source": "x-vercel-forwarded-for", "code_required": False}
    assert "203.0.113.7" not in r.text and "198.51.100.2" not in r.text
    assert public.get("/api/limits").status_code == 403  # 비밀 헤더 없이는 공개 주소의 어느 것도 열리지 않는다


def test_per_ip_daily_cap_on_public_runs(public):
    for _ in range(2):
        assert public.post("/api/runs", json=RUN, headers=_h("203.0.113.7")).status_code == 200
    r = public.post("/api/runs", json=RUN, headers=_h("203.0.113.7"))
    assert r.status_code == 429 and "이 접속 위치" in r.json()["detail"]
    assert public.post("/api/runs", json=RUN, headers=_h("203.0.113.8")).status_code == 200
    assert public.get("/api/limits", headers=_h("203.0.113.7")).json()["per_ip_left"] == 0
    assert public.get("/api/limits", headers=_h("203.0.113.8")).json()["global_left"] == 17
    assert len(public.started) == 3 and all(b == "CodexBackend" for _, b in public.started)  # 기본 실행 계층은 Codex
    assert "203.0.113.7" not in repr(vars(server.PUBLIC_LIMITS))


def test_per_ip_cap_follows_the_setting(public, monkeypatch):
    monkeypatch.setenv("DILIGENT_PUBLIC_RUNS_PER_IP", "1")
    assert public.post("/api/runs", json=RUN, headers=_h("203.0.113.7")).status_code == 200
    assert public.post("/api/runs", json=RUN, headers=_h("203.0.113.7")).status_code == 429


def test_rejected_requests_are_not_counted(public):
    bad = {**RUN, "thesis": ""}  # 운용사 모드에 선정 논리가 없으면 422
    assert public.post("/api/runs", json=bad, headers=_h("203.0.113.7")).status_code == 422
    assert public.get("/api/limits", headers=_h("203.0.113.7")).json()["per_ip_left"] == 2


def test_access_code_when_configured(public, monkeypatch):
    monkeypatch.setenv("DILIGENT_PUBLIC_RUN_CODE", "kic-2026")
    assert public.get("/api/limits", headers=_h("203.0.113.7")).json()["code_required"] is True
    r = public.post("/api/runs", json=RUN, headers=_h("203.0.113.7"))
    assert r.status_code == 403 and "접근 코드" in r.json()["detail"]
    assert public.post("/api/runs", json={**RUN, "access_code": "nope"}, headers=_h("203.0.113.7")).status_code == 403
    assert public.post("/api/runs", json={**RUN, "access_code": "kic-2026"}, headers=_h("203.0.113.7")).status_code == 200
    assert public.post("/api/runs", json=RUN, headers=_h("203.0.113.7", **{"x-diligent-run-code": "kic-2026"})).status_code == 200
    assert len(public.started) == 2


def test_local_port_is_not_limited(monkeypatch):
    monkeypatch.chdir(ROOT)
    monkeypatch.delenv("DILIGENT_PUBLIC_PORT", raising=False)
    monkeypatch.setenv("DILIGENT_PUBLIC_RUNS_PER_IP", "1")
    monkeypatch.setenv("DILIGENT_MAX_ACTIVE_RUNS", "10")
    monkeypatch.setattr(server, "PUBLIC_LIMITS", PublicLimits.from_env())
    monkeypatch.setattr(server, "ACTIVE", {})

    async def fake_execute(*a, **k):
        return None

    monkeypatch.setattr(server, "execute", fake_execute)
    c = TestClient(server.app)
    for _ in range(3):
        assert c.post("/api/runs", json=RUN).status_code == 200
