"""일괄 다시 점검 대기열(diligent/batch.py, /api/portfolio/reviews). 모델·네트워크를 부르지 않는 가짜 실행기로 확인한다."""

import asyncio
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from diligent import batch as B
from diligent import portfolio as P
from diligent import server

from test_portfolio import run_doc, write  # 같은 tests 폴더의 실행 문서 만들기 도우미

ROOT = Path(__file__).resolve().parent.parent
SECRET = "s" * 40


def seed(key, manager=None):
    return {"key": key, "manager": manager or key, "synthetic": False, "from_run": f"run-{key}", "assumptions": 3,
            "mode": "confirmed", "estimate_s": 120.0}


class FakeRunner:
    """시작 순서와 동시에 도는 수를 기록한다. gate 를 주면 그 이벤트가 열릴 때까지 점검이 끝나지 않는다."""

    def __init__(self, gate: asyncio.Event | None = None, result=None):
        self.order, self.running, self.max_running, self.gate = [], 0, 0, gate
        self.result = result or (lambda job: {"run_id": "new-" + job["key"], "status": "completed",
                                              "recommendation": "WATCH"})

    async def __call__(self, job, on_start):
        self.order.append(job["key"])
        self.running += 1
        self.max_running = max(self.max_running, self.running)
        on_start("new-" + job["key"], "confirmed")
        try:
            if self.gate:
                await self.gate.wait()
            await asyncio.sleep(0)
            return self.result(job)
        finally:
            self.running -= 1


def test_jobs_run_in_order_one_at_a_time(tmp_path):
    runner = FakeRunner()
    q = B.BatchQueue(tmp_path / "_batch" / "queue.json", runner, poll_s=0.01)

    async def go():
        created, skipped = q.enqueue([seed("a"), seed("b"), seed("c")])
        assert len(created) == 3 and not skipped
        await q.drain()

    asyncio.run(go())
    assert runner.order == ["a", "b", "c"] and runner.max_running == 1
    jobs = q.jobs()
    assert [j["status"] for j in jobs] == ["done"] * 3
    assert jobs[0]["run_id"] == "new-a" and jobs[0]["recommendation"] == "WATCH" and jobs[0]["finished_at"]
    assert len({j["batch_id"] for j in jobs}) == 1


def test_waits_while_another_run_is_active(tmp_path):
    busy = {"n": 3}
    runner = FakeRunner()

    def is_busy():
        busy["n"] -= 1
        return busy["n"] >= 0

    q = B.BatchQueue(tmp_path / "q.json", runner, is_busy=is_busy, poll_s=0.01)

    async def go():
        q.enqueue([seed("a")])
        await asyncio.sleep(0.015)
        assert runner.order == [] and q.jobs()[0]["status"] == "queued"  # 다른 실행이 끝날 때까지 시작하지 않는다
        await q.drain()

    asyncio.run(go())
    assert runner.order == ["a"] and q.jobs()[0]["status"] == "done"


def test_same_manager_is_not_queued_twice(tmp_path):
    q = B.BatchQueue(tmp_path / "q.json", FakeRunner(), is_busy=lambda: True)
    created, _ = q.enqueue([seed("a"), seed("b")])
    created2, skipped = q.enqueue([seed("a"), seed("c")])
    assert [j["key"] for j in created2] == ["c"]
    assert skipped == [{"key": "a", "manager": "a", "reason": "이미 대기열에 있습니다."}]


def test_cancel_affects_only_queued_jobs(tmp_path):
    async def go():
        gate = asyncio.Event()
        runner = FakeRunner(gate)
        q = B.BatchQueue(tmp_path / "q.json", runner, poll_s=0.01)
        q.enqueue([seed("a"), seed("b"), seed("c")])
        for _ in range(100):
            await asyncio.sleep(0.005)
            if runner.order:
                break
        assert q.cancel(next(j["id"] for j in q.jobs() if j["key"] == "c")) == 1
        assert q.cancel() == 1  # 남은 대기 중 b. 진행 중인 a 는 그대로
        gate.set()
        await q.drain()
        return q, runner

    q, runner = asyncio.run(go())
    assert runner.order == ["a"]
    assert {j["key"]: j["status"] for j in q.jobs()} == {"a": "done", "b": "cancelled", "c": "cancelled"}


def test_queue_survives_restart_and_running_jobs_become_interrupted(tmp_path):
    path = tmp_path / "_batch" / "queue.json"
    q = B.BatchQueue(path, FakeRunner(), is_busy=lambda: True)
    q.enqueue([seed("a"), seed("b")])
    q._set(q.jobs()[0]["id"], status="running", run_id="r-a")  # 서버가 멈출 때 진행 중이던 점검
    runner = FakeRunner()
    q2 = B.BatchQueue(path, runner, poll_s=0.01)  # 다시 켜진 서버
    jobs = q2.jobs()
    assert [j["status"] for j in jobs] == ["interrupted", "queued"]
    assert jobs[0]["error"] == B.INTERRUPTED and jobs[0]["finished_at"]
    asyncio.run(q2.drain())
    assert runner.order == ["b"] and q2.jobs()[1]["status"] == "done"


def test_running_job_is_left_alone_while_another_process_holds_the_worker_lock(tmp_path):
    path = tmp_path / "queue.json"
    q = B.BatchQueue(path, FakeRunner(), is_busy=lambda: True)
    q.enqueue([seed("a")])
    q._set(q.jobs()[0]["id"], status="running")
    other = B.WorkerLock(path.with_name("worker.lock"))
    assert other.acquire()
    try:
        assert B.BatchQueue(path, FakeRunner()).jobs()[0]["status"] == "running"
    finally:
        other.release()


def test_failures_are_recorded_in_korean(tmp_path):
    async def boom_input(job, on_start):
        raise B.BatchInputError(B.NOT_FOUND)

    async def boom(job, on_start):
        raise RuntimeError("socket closed")

    async def failed_run(job, on_start):
        return {"run_id": "x", "status": "failed", "recommendation": None}

    for runner, text in ((boom_input, B.NOT_FOUND), (boom, B.START_FAILED), (failed_run, B.RUN_FAILED)):
        q = B.BatchQueue(tmp_path / f"{runner.__name__}.json", runner, poll_s=0.01)
        q.enqueue([seed("a")])
        asyncio.run(q.drain())
        job = q.jobs()[0]
        assert job["status"] == "failed" and job["error"] == text
        assert all(not k.startswith("_") for k in B.public_job(job))


def test_corrupted_queue_file_is_set_aside(tmp_path):
    path = tmp_path / "queue.json"
    path.write_text("{not json")
    q = B.BatchQueue(path, FakeRunner(), is_busy=lambda: True)
    assert q.jobs() == [] and (tmp_path / "queue.json.broken").exists()


# ---------------------------------------------------------------- 실제 실행기의 입력(모델 없이)
VALID_ASSUMPTION = {"id": "A1", "label": "종목 수 40~60개", "statement": "40~60개 종목에 집중 투자한다.",
                    "metric": "n_equity_positions", "operator": "between", "threshold": 40, "threshold_high": 60,
                    "importance": 4, "evidence_needed": "13F 보유 종목 수",
                    "falsifier": "13F 보유 종목 수가 두 분기 연속 40~60개를 벗어난다.", "falsifiable_by": "public_data"}


def test_real_runner_reuses_thesis_mandate_and_confirmed_assumptions(tmp_path, monkeypatch):
    from diligent import run as run_mod

    monkeypatch.delenv("DILIGENT_FAKE_BATCH", raising=False)
    runs = tmp_path / "runs"
    doc = run_doc("prev", "Sample Value Partners", cik=9990001, synthetic=True, assumptions=[VALID_ASSUMPTION])
    doc["result"]["input"]["mandate"] = {"max_position_weight": 0.1}
    write(runs, doc)
    seen, active = {}, {}

    async def fake_execute(inv, backend, rec, out_dir, run_id=None):
        seen.update(source=inv.source.name, thesis=inv.thesis, mandate=inv.mandate, as_of=inv.as_of,
                    assumptions=[a["id"] for a in inv.assumptions], kind=inv.assumptions_source, active=list(active),
                    meta=rec.meta)
        return {"status": "completed", "brief": {"overall": {"recommendation": "MAINTAIN"}}}

    monkeypatch.setattr(run_mod, "execute", fake_execute)
    runner = B.make_runner(active=active, runs_dir=lambda: runs, demo_dir=lambda: tmp_path / "none",
                           fixture_dir=ROOT / "tests/fixtures/dev_manager", backend_factory=lambda: object())
    started = []
    out = asyncio.run(runner({"from_run": "prev"}, lambda *a: started.append(a)))
    assert out["status"] == "completed" and out["recommendation"] == "MAINTAIN" and active == {}
    assert seen["assumptions"] == ["A1"] and seen["kind"] == {"kind": "confirmed", "from_run": "prev"}
    assert seen["mandate"] == {"max_position_weight": 0.1} and seen["thesis"] == "선정 논리" and seen["as_of"] is None
    assert seen["active"] == [out["run_id"]] and seen["meta"]["manager"] == "Sample Value Partners"
    assert started == [(out["run_id"], "confirmed", None)]


def test_real_runner_falls_back_to_thesis_only(tmp_path, monkeypatch):
    from diligent import run as run_mod

    monkeypatch.delenv("DILIGENT_FAKE_BATCH", raising=False)
    runs = tmp_path / "runs"
    write(runs, run_doc("prev", "Sample Value Partners", cik=9990001, synthetic=True,
                        assumptions=[{**VALID_ASSUMPTION, "metric": "no_such_metric"}]))  # 이제는 쓸 수 없는 가정
    seen = {}

    async def fake_execute(inv, backend, rec, out_dir, run_id=None):
        seen.update(assumptions=list(inv.assumptions), kind=inv.assumptions_source)
        return {"status": "completed", "brief": None}

    monkeypatch.setattr(run_mod, "execute", fake_execute)
    runner = B.make_runner(active={}, runs_dir=lambda: runs, demo_dir=lambda: tmp_path / "none",
                           fixture_dir=ROOT / "tests/fixtures/dev_manager", backend_factory=lambda: object())
    started = []
    asyncio.run(runner({"from_run": "prev"}, lambda *a: started.append(a)))
    assert seen["assumptions"] == [] and seen["kind"] == {"kind": "decomposed"}
    assert started[0][1:] == ("thesis_only", B.ASSUMPTIONS_REJECTED)
    # 확정 가정 기능이 없는 버전: 선정 논리만 넘긴다
    monkeypatch.setattr(B, "confirmed_supported", lambda: False)
    row = {"key": "k", "manager": "M", "synthetic": True, "latest": {"run_id": "prev", "assumptions": 3}, "estimate_s": 1}
    assert B.job_seed(row)["mode"] == "thesis_only"


# ---------------------------------------------------------------- API
@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.chdir(ROOT)
    for k in ("DILIGENT_PUBLIC_PORT", "DILIGENT_ALLOW_PUBLIC_BATCH", "DILIGENT_MAX_ACTIVE_RUNS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("DILIGENT_FAKE_BATCH", "1")
    monkeypatch.setenv("DILIGENT_FAKE_BATCH_SECONDS", "0")
    monkeypatch.setenv("DILIGENT_BATCH_POLL_S", "0.02")
    runs = tmp_path / "runs"
    monkeypatch.setattr(server, "RUNS", runs)
    monkeypatch.setattr(server, "DEMO_RUNS", tmp_path / "none")
    monkeypatch.setattr(server, "_BATCH_QUEUES", {})
    P._SUMMARIES.clear()
    write(runs, run_doc("r1", "Akre Capital Management", rec="REVIEW", created="2026-11-01T00:00:00+00:00"))
    write(runs, run_doc("s1", "Sample Value Partners", cik=9990001, synthetic=True, created="2026-11-01T00:00:00+00:00"))
    return runs


def _wait_done(c, n, timeout=5.0, headers=None):
    end = time.time() + timeout
    while time.time() < end:
        jobs = c.get("/api/portfolio/reviews", headers=headers).json()["jobs"]
        if len(jobs) >= n and all(j["status"] not in ("queued", "running") for j in jobs):
            return jobs
        time.sleep(0.02)
    raise AssertionError(jobs)


def test_batch_api_queues_and_fake_runner_completes(api):
    with TestClient(server.app) as c:
        r = c.post("/api/portfolio/reviews", json={"managers": ["sec:cik:1112520", "fixture:cik:9990001", "nope"]})
        assert r.status_code == 200
        body = r.json()
        assert [j["manager"] for j in body["created"]] == ["Akre Capital Management", "Sample Value Partners"]
        assert body["skipped"][0]["key"] == "nope" and body["batch"]["allowed"] is True
        assert body["created"][0]["mode"] == "confirmed" and body["created"][0]["estimate_s"] == 200.0
        jobs = _wait_done(c, 2)
        assert [j["status"] for j in jobs] == ["done", "done"]
        new = json.loads((api / f"{jobs[0]['run_id']}.json").read_text(encoding="utf-8"))
        assert new["result"]["backend"] == "fake-batch"
        assert new["result"]["assumptions_source"] == {"kind": "confirmed", "from_run": "r1"}
        akre = next(m for m in c.get("/api/portfolio").json()["managers"] if m["cik"] == 1112520)
        assert akre["reviews"] == 2 and akre["latest"]["run_id"] == jobs[0]["run_id"]
        assert c.post("/api/portfolio/reviews", json={"managers": []}).status_code == 400
    assert json.loads((api / "_batch" / "queue.json").read_text())["jobs"][0]["status"] == "done"


def test_batch_waits_for_an_active_run(api, monkeypatch):
    monkeypatch.setitem(server.ACTIVE, "busy", type("R", (), {"meta": {"manager": "Polen"}})())
    with TestClient(server.app) as c:
        body = c.post("/api/portfolio/reviews", json={"managers": ["sec:cik:1112520"]}).json()
        time.sleep(0.1)
        state = c.get("/api/portfolio/reviews").json()
        assert state["jobs"][0]["status"] == "queued" and state["waiting_for"] == {"run_id": "busy", "manager": "Polen"}
        assert c.delete("/api/portfolio/reviews").json()["cancelled"] == 1
        assert body["created"][0]["status"] == "queued"


def test_batch_is_refused_on_the_public_port(api, monkeypatch):
    monkeypatch.setenv("DILIGENT_PUBLIC_PORT", "80")  # TestClient 의 요청은 80 번 포트로 들어온 것으로 보인다
    monkeypatch.setenv("DILIGENT_ORIGIN_SECRET", SECRET)
    c = TestClient(server.app)
    h = {"x-origin-secret": SECRET}
    r = c.post("/api/portfolio/reviews", json={"managers": ["sec:cik:1112520"]}, headers=h)
    assert r.status_code == 403 and r.json()["detail"] == B.PUBLIC_REFUSAL
    assert c.delete("/api/portfolio/reviews", headers=h).status_code == 403
    assert not (api / "_batch" / "queue.json").exists()
    state = c.get("/api/portfolio/reviews", headers=h).json()
    assert state["batch"] == {"allowed": False, "reason": B.PUBLIC_REFUSAL, "assumptions": True}
    monkeypatch.setenv("DILIGENT_ALLOW_PUBLIC_BATCH", "1")  # 운영자가 명시적으로 켜면 허용
    with TestClient(server.app) as c2:
        assert c2.post("/api/portfolio/reviews", json={"managers": ["sec:cik:1112520"]}, headers=h).status_code == 200
        _wait_done(c2, 1, headers=h)
