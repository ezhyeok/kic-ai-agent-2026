"""공개 주소 접속 기록(diligent/accesslog.py, POST /api/visit, scripts/access_report.py)."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from diligent import accesslog, server

SECRET = "s" * 40
TOKEN = "open-sesame-code"
IPHONE = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
          "Version/18.1 Mobile/15E148 Safari/604.1")
ROOT = Path(__file__).parent.parent


@pytest.fixture
def public(monkeypatch, tmp_path):
    """TestClient 의 소켓 주소는 ("testserver", 80): 공개용 포트를 80 으로 두면 공개 주소로 온 요청이 된다."""
    monkeypatch.chdir(ROOT)
    monkeypatch.setenv("DILIGENT_PUBLIC_PORT", "80")
    monkeypatch.setenv("DILIGENT_ORIGIN_SECRET", SECRET)
    monkeypatch.setenv("DILIGENT_ACCESS_TOKEN", TOKEN)
    monkeypatch.setenv("DILIGENT_ACCESS_LOG_DIR", str(tmp_path))
    monkeypatch.delenv("DILIGENT_ACCESS_LOG_ALL", raising=False)
    monkeypatch.delenv("DILIGENT_ACCESS_LOG", raising=False)
    return TestClient(server.app), tmp_path


def records(d: Path) -> list[dict]:
    return [json.loads(line) for f in sorted(d.glob("*.jsonl")) for line in f.read_text().splitlines()]


def headers(**extra):
    return {"x-origin-secret": SECRET, "x-dg-access": TOKEN, "x-vercel-forwarded-for": "203.0.113.7",
            "x-vercel-ip-country": "KR", "x-vercel-ip-city": "Seoul", "user-agent": IPHONE, **extra}


def test_public_request_is_logged_without_ip_or_access_code(public):
    c, d = public
    assert c.get("/api/runs?versions=1&k=" + TOKEN, headers=headers()).status_code == 200
    (rec,) = records(d)
    assert rec["kind"] == "http" and rec["m"] == "GET" and rec["p"] == "/api/runs" and rec["s"] == 200
    assert rec["q"] == "versions=1&k=<hidden>"
    assert rec["v"] and len(rec["v"]) == 12 and rec["ip_src"] == "x-vercel-forwarded-for"
    assert (rec["cc"], rec["city"], rec["dev"], rec["br"], rec["os"]) == ("KR", "Seoul", "mobile", "Safari", "iOS")
    assert rec["test"] is False and isinstance(rec["ms"], int) and rec["b"] > 0
    raw = "".join(f.read_text() for f in d.glob("*.jsonl"))
    assert "203.0.113.7" not in raw and TOKEN not in raw          # IP 원문과 접근 코드는 파일에 남지 않는다
    salt = d / ".salt"
    assert salt.exists() and (salt.stat().st_mode & 0o777) == 0o600


def test_blocked_requests_are_logged_and_local_port_is_not(public, monkeypatch):
    c, d = public
    assert c.get("/api/runs", headers={"x-origin-secret": "wrong", "user-agent": IPHONE}).status_code == 403
    assert c.get("/api/runs", headers={"x-origin-secret": SECRET, "user-agent": IPHONE}).status_code == 401
    assert [r["s"] for r in records(d)] == [403, 401]
    monkeypatch.setenv("DILIGENT_PUBLIC_PORT", "8766")          # 다른 포트(로컬)로 온 요청: 적지 않는다
    assert c.get("/api/runs").status_code == 200
    assert len(records(d)) == 2


def test_run_paths_record_the_run_id(public):
    c, d = public
    c.get("/api/runs/20261111-101456-2d5ed2?parts=summary", headers=headers())
    (rec,) = records(d)
    assert rec["run"] == "20261111-101456-2d5ed2" and rec["s"] == 200


def test_visit_endpoint_records_views_and_errors_once(public):
    c, d = public
    view = {"kind": "view", "sid": "a1b2c3d4", "route": "#/runs/20261111-101456-2d5ed2/brief", "w": 390, "h": 844, "ms": 812,
            "n": 1, "ref": "daker.ai", "extra": "버린다"}
    assert c.post("/api/visit", json=view, headers=headers()).status_code == 204
    err = {"kind": "error", "where": "window", "message": "x" * 1000, "source": "run.js", "line": 12, "col": 3,
           "route": "https://diligent-ai.vercel.app/?k=" + TOKEN + "#/new?k=" + TOKEN}
    assert c.post("/api/visit", json=err, headers=headers()).status_code == 204
    assert c.post("/api/visit", json={"kind": "spam"}, headers=headers()).status_code == 204          # 모르는 종류: 버린다
    assert c.post("/api/visit", content=b"not json", headers=headers()).status_code == 204
    assert c.post("/api/visit", content=b"{" + b" " * 5000 + b"}", headers=headers()).status_code == 204  # 4KB 넘음: 버린다
    recs = records(d)
    assert [r["kind"] for r in recs] == ["view", "error"]                    # 처리 함수가 적은 두 건만(미들웨어가 또 적지 않는다)
    v, e = recs
    assert v["route"] == "#/runs/20261111-101456-2d5ed2/brief" and v["w"] == 390 and v["ref"] == "daker.ai"
    assert "extra" not in v and v["sid"] == "a1b2c3d4" and v["dev"] == "mobile"
    assert len(e["message"]) == 300 and e["route"] == "#/new?k=<hidden>" and e["line"] == 12
    assert TOKEN not in "".join(f.read_text() for f in d.glob("*.jsonl"))


def test_visit_without_code_is_refused_and_logged(public):
    c, d = public
    h = headers()
    h.pop("x-dg-access")
    assert c.post("/api/visit", json={"kind": "view", "route": "#/"}, headers=h).status_code == 401
    (rec,) = records(d)
    assert rec["kind"] == "http" and rec["p"] == "/api/visit" and rec["s"] == 401


def test_test_traffic_is_marked(public):
    c, d = public
    c.get("/api/limits", headers=headers(**{"user-agent": "Mozilla/5.0 HeadlessChrome DiliGentQA"}))
    c.get("/api/limits", headers=headers(**{"x-dg-test": "1"}))
    assert [r["test"] for r in records(d)] == [True, True]


def test_same_ip_gets_the_same_visitor_number_across_restarts(tmp_path):
    a, b = accesslog.AccessLog(tmp_path), accesslog.AccessLog(tmp_path)
    assert a.visitor("198.51.100.4") == b.visitor("198.51.100.4") != a.visitor("198.51.100.5")
    assert accesslog.AccessLog(tmp_path / "other").visitor("198.51.100.4") != a.visitor("198.51.100.4")


def test_logging_can_be_turned_off(public, monkeypatch):
    c, d = public
    monkeypatch.setenv("DILIGENT_ACCESS_LOG", "0")
    c.get("/api/runs", headers=headers())
    assert records(d) == []


@pytest.mark.parametrize("ua,want", [
    (IPHONE, ("mobile", "Safari", "iOS")),
    ("Mozilla/5.0 (Linux; Android 15; SM-S928N) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36",
     ("mobile", "Chrome", "Android")),
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 KAKAOTALK 10.8.5",
     ("mobile", "KakaoTalk", "iOS")),
    ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36 Edg/131.0",
     ("desktop", "Edge", "Windows")),
    ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Safari/605.1.15",
     ("desktop", "Safari", "macOS")),
    ("Mozilla/5.0 (iPad; CPU OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1",
     ("tablet", "Safari", "iOS")),
    ("python-requests/2.32", ("bot", "other", "other")),
    ("", ("bot", "other", "other")),
])
def test_describe_agent(ua, want):
    got = accesslog.describe_agent(ua)
    assert (got["dev"], got["br"], got["os"]) == want


def test_access_report_summarizes_and_skips_test_traffic(public, capsys):
    import importlib.util
    c, d = public
    c.get("/api/runs?versions=1", headers=headers())
    c.post("/api/visit", json={"kind": "view", "route": "#/runs/20261111-101456-2d5ed2", "ref": "daker.ai"}, headers=headers())
    c.post("/api/visit", json={"kind": "error", "where": "run", "message": "찾는 기록이 없습니다.", "status": 404}, headers=headers())
    c.get("/api/runs", headers={"x-origin-secret": SECRET, "user-agent": IPHONE, "x-vercel-forwarded-for": "203.0.113.9"})
    c.get("/api/runs?versions=1", headers=headers(**{"user-agent": "DiliGentQA-health/1.0", "x-vercel-forwarded-for": "198.51.100.1"}))
    c.get("/api/runs?versions=1", headers={"x-origin-secret": SECRET, "x-vercel-forwarded-for": "198.51.100.77",   # 배포 미리보기 캡처
                                           "user-agent": "Mozilla/5.0 (X11; Linux x86_64) HeadlessChrome/153.0 Safari/537.36"})
    spec = importlib.util.spec_from_file_location("access_report", ROOT / "scripts" / "access_report.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.main(["--dir", str(d)]) == 0
    out = capsys.readouterr().out
    day_line = next(line for line in out.splitlines() if line[:4].isdigit())
    assert day_line.split()[1:] == ["2", "1", "1", "0", "1", "1"]   # 방문자 2(시험 접속 제외), 로드 1, 화면 1, 시작 0, 코드 없이 1, 오류 1
    assert "열어 본 점검: 20261111-101456-2d5ed2" in out and "들어온 곳: daker.ai" in out and "찾는 기록이 없습니다." in out
    assert mod.main(["--dir", str(d), "--test"]) == 0
    day_line = next(line for line in capsys.readouterr().out.splitlines() if line[:4].isdigit())
    assert day_line.split()[1] == "3"
    assert mod.main(["--dir", str(d), "--test", "--bots"]) == 0
    day_line = next(line for line in capsys.readouterr().out.splitlines() if line[:4].isdigit())
    assert day_line.split()[1] == "4"


def test_other_tests_do_not_write_to_the_production_log():
    """tests/conftest.py 가 시험마다 접속 기록을 끈다: 공개용 포트를 흉내 내는 다른 시험이 runs/logs/access 에 줄을 남기지 않게."""
    import os
    assert os.environ.get("DILIGENT_ACCESS_LOG") == "0" and not accesslog.enabled()
