"""같은 입력·같은 공시의 점검 다시 쓰기와 일괄 다시 점검의 '변경 없음'(diligent/reuse.py), 프롬프트 캐시를 위한 요청 순서.
모델·네트워크를 부르지 않는다(가상 데이터, 가짜 execute, Codex 는 실행하지 않는다)."""

import asyncio
import json
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from diligent import agents, codex_backend, reuse, server
from diligent import batch as B
from diligent import portfolio as P
from diligent import run as run_mod
from diligent.codex_backend import CodexAgentSession, CodexBackend
from diligent.edgar import Filing13F
from diligent.public_limits import PublicLimits
from diligent.sources import FixtureSource
from diligent.tools import Investigation

ROOT = Path(__file__).resolve().parent.parent
FX = ROOT / "tests" / "fixtures" / "dev_manager"
FUND_FX = ROOT / "tests" / "fixtures" / "dev_fund"
CIK, CRD, ETF = 9990001, 999001, "S000999501"
MANAGER = "Sample Value Partners"
THESIS = "샘플 밸류 파트너스는 미국 대형 가치주 위탁운용사로 선정되었다.\n(1) 40~60개 종목\n(2) 옵션을 쓰지 않는다\n"
SECRET = "s" * 40
ASM = [{"id": "A1", "label": "옵션 미사용", "statement": "옵션을 쓰지 않는다.", "metric": "option_rows", "operator": "==",
        "threshold": 0, "threshold_high": None, "importance": 3, "evidence_needed": "13F 옵션 행",
        "falsifier": "13F에 옵션 행이 나타난다.", "falsifiable_by": "public_data"}]


class ExtraAmendment(FixtureSource):
    """가상 데이터에 정정 공시가 하나 더 있는 소스(공시가 바뀐 경우)."""

    def list_13f_filings(self, cik):
        extra = Filing13F(cik=cik, form="13F-HR/A", accession="0009990001-26-000099", filing_date="2026-11-01",
                          period="2026-06-30", accepted="2026-11-01T21:00:00.000Z")
        return [extra, *super().list_13f_filings(cik)]


def _events(model="gpt-test", effort="low", roles=("decomposer", "redteam", "investigator")):
    return ([{"t": 0, "agent": "harness", "kind": "phase", "name": "decompose", "title": "①"}]
            + [{"t": 1, "agent": r, "kind": "session_end", "calls": 1, "model": model, "backend": "codex-cli",
                "reasoning_effort": effort} for r in roles])


def manager_doc(run_id, *, thesis=THESIS, mandate=None, created="2026-11-11T00:00:00+00:00", grounding=True,
                source=None, adviser=True, effort="low", status="completed"):
    """가상 운용사(Sample Value Partners)의 끝난 점검 한 건. 근거(13F 제출 이력, 투자자문사 등록 정보)는 실제 도구로 만든다."""
    inv = Investigation(source=source or FixtureSource(FX), manager_query=MANAGER, thesis=thesis, mandate=mandate or {})
    inv.list_quarters({"cik": CIK})
    if adviser:
        inv.adviser_profile({"crd": CRD})
    result = {"run_id": run_id, "created_at": created, "status": status, "error": None, "backend": "codex-cli",
              "source": {"name": inv.source.name, "synthetic": True},
              "input": {"manager": MANAGER, "thesis": thesis, "as_of": None, "mandate": mandate or {}, "mode": "manager",
                        "fund": None, "thesis_source": None, "manager_hint": None},
              "assumptions_source": {"kind": "decomposed"}, "assumptions": ASM, "thesis_bias_flags": [],
              "focus": {"cik": CIK, "crd": CRD, "period_old": "2026-03-31", "period_new": "2026-06-30"},
              "brief": {"overall": {"recommendation": "WATCH", "headline": "옵션이 나타났다.", "summary": "요약."},
                        "assumption_status": [{"assumption_id": "A1", "status": "BROKEN"}], "top_signals": [],
                        "discarded": [], "ddq_questions": []},
              "grounding": {"pass": grounding, "numbers_checked": 3, "numbers_unmatched": 0},
              "previous_review": None, "evidence": inv.store.all()}
    return {"result": result, "events": _events(effort=effort)}


def write(d: Path, doc: dict) -> Path:
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{doc['result']['run_id']}.json"
    p.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return p


@pytest.fixture(autouse=True)
def _codex_env(monkeypatch):
    """기본 실행 계층(Codex)의 모델·추론 노력을 고정한다(저장된 점검의 기록과 견준다)."""
    for k in ("DILIGENT_BACKEND", "DILIGENT_MODEL", "DILIGENT_MODEL_DECOMPOSER", "DILIGENT_MODEL_INVESTIGATOR",
              "DILIGENT_MODEL_REDTEAM", "DILIGENT_CODEX_EFFORT_DECOMPOSER", "DILIGENT_CODEX_EFFORT_INVESTIGATOR",
              "DILIGENT_CODEX_EFFORT_REDTEAM", "DILIGENT_CODEX_ENV_CONTEXT", "DILIGENT_FAKE_BATCH"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("DILIGENT_CODEX_MODEL", "gpt-test")
    monkeypatch.setenv("DILIGENT_CODEX_EFFORT", "low")
    P._FRESH.clear()
    yield
    P._FRESH.clear()


# ---------------------------------------------------------------- 요청 열쇠
def test_key_normalizes_thesis_whitespace_and_mandate_order_but_not_meaning():
    base = dict(mode="manager", synthetic=False, as_of=None, confirmed=False, assumptions=None, bias_flags=None,
                backend={"investigator": {"backend": "codex-cli", "model": "m", "effort": "medium"}})
    a = reuse.input_parts(thesis="옵션을  쓰지 않는다.\n(1) 15~25개", mandate={"a": 0.2, "b": False}, **base)
    b = reuse.input_parts(thesis=" 옵션을 쓰지 않는다. (1) 15～25개 ", mandate={"b": False, "a": 0.2}, **base)  # 전각 물결표
    assert reuse.digest(a) == reuse.digest(b)
    for change in ({"thesis": "옵션을 쓴다."}, {"mandate": {"a": 0.1, "b": False}}):
        assert reuse.digest(reuse.input_parts(**{**dict(thesis="옵션을 쓰지 않는다. (1) 15~25개", mandate={"a": 0.2, "b": False}),
                                                 **change}, **base)) != reuse.digest(a)
    assert reuse.digest(reuse.input_parts(thesis="x", mandate={}, **{**base, "as_of": "2026-05-20"})) != \
        reuse.digest(reuse.input_parts(thesis="x", mandate={}, **base))
    confirmed = reuse.input_parts(thesis="x", mandate={}, **{**base, "confirmed": True, "assumptions": ASM})
    assert reuse.digest(confirmed) != reuse.digest(reuse.input_parts(thesis="x", mandate={}, **base))


def test_backend_signature_per_role_and_unknown_backends(tmp_path, monkeypatch):
    monkeypatch.setenv("DILIGENT_CODEX_EFFORT_REDTEAM", "high")
    sig = reuse.backend_signature(CodexBackend(workdir=tmp_path), reuse.ROLES)
    assert sig["investigator"] == {"backend": "codex-cli", "model": "gpt-test", "effort": "low"}
    assert sig["redteam"]["effort"] == "high"
    assert reuse.backend_signature(object(), reuse.ROLES) is None  # 시험용 가짜 실행 계층: 재사용하지 않는다
    events = _events(roles=("investigator",)) + [{"agent": "redteam", "kind": "session_end", "model": "gpt-test",
                                                   "backend": "codex-cli"},
                                                  {"agent": "redteam", "kind": "usage", "reasoning_effort": "high"}]
    assert reuse.signature_from_events(events)["redteam"]["effort"] == "high"  # 예전 기록: usage 의 추론 노력
    old_claude = [{"agent": "investigator", "kind": "session_end", "calls": 2}]  # 역할별 모델을 남기기 전의 Claude 실행
    assert reuse.signature_from_events(old_claude, default_model="claude-opus-5-5",
                                       backend_name="claude-code (Claude Agent SDK)") == {
        "investigator": {"backend": "claude-code", "model": "claude-opus-5-5", "effort": None}}


def test_confirmed_runs_skip_the_decomposer_in_the_key():
    inv = Investigation(source=FixtureSource(FX), manager_query=MANAGER, thesis=THESIS)
    assert reuse.roles_to_run(inv) == reuse.ROLES
    inv.load_confirmed_assumptions(ASM)
    assert reuse.roles_to_run(inv) == ("investigator", "redteam")


# ---------------------------------------------------------------- 공시 지문
def test_fingerprint_from_evidence_matches_the_one_computed_from_the_source():
    doc = manager_doc("r1")
    stored = reuse.fingerprint_from_result(doc["result"])
    now = reuse.current_fingerprint(FixtureSource(FX), mode="manager", target=stored["target"], crd=CRD)
    assert stored["filings"]["form"] == "13F" and stored["filings"]["quarters"] >= 2
    assert stored["adviser"]["crd"] == CRD and reuse.same_data(stored, now)
    assert reuse.basis_text(now).startswith("13F 2026-")


def test_new_filing_or_missing_evidence_means_not_the_same_data():
    stored = reuse.fingerprint_from_result(manager_doc("r1")["result"])
    changed = reuse.current_fingerprint(ExtraAmendment(FX), mode="manager", target=stored["target"], crd=CRD)
    assert not reuse.same_data(stored, changed)  # 정정 공시가 새로 나왔다
    no_adviser = reuse.fingerprint_from_result(manager_doc("r2", adviser=False)["result"])
    now = reuse.current_fingerprint(FixtureSource(FX), mode="manager", target=stored["target"], crd=CRD)
    assert no_adviser["adviser"] is None and not reuse.same_data(no_adviser, now)  # 운용사는 Form ADV 를 확인해야 한다
    doc = manager_doc("r3")
    doc["result"]["evidence"] = [e for e in doc["result"]["evidence"] if e["type"] != "quarter_list"]
    assert reuse.fingerprint_from_result(doc["result"])["filings"] is None
    unknown = reuse.current_fingerprint(FixtureSource(FX), mode="manager", target={"cik": 123}, crd=None)
    assert unknown["filings"] is None and not reuse.same_data(stored, unknown)  # 공시가 하나도 없는 법인


def test_fund_fingerprint_uses_nport_quarters_adviser_and_prospectus():
    from diligent.fund_source import FundSource, series_key

    inv = run_mod.build_fund_investigation("SINV", None, source="fixture", fixture_dir=FUND_FX)
    inv.list_quarters({"cik": series_key(ETF)})
    inv.adviser_profile({"crd": 999501})
    result = {"input": {"mode": "fund", "as_of": None, "fund": run_mod.fund_input(inv), "thesis_source": inv.thesis_source},
              "focus": {"cik": series_key(ETF), "series_id": ETF, "crd": 999501}, "evidence": inv.store.all()}
    stored = reuse.fingerprint_from_result(result)
    assert stored["filings"]["form"] == "N-PORT" and stored["prospectus"]["accession"] == "0009990501-25-000400"
    now = reuse.current_fingerprint(FundSource.fixture(FUND_FX, ETF), mode="fund", target=stored["target"], crd=999501,
                                    prospectus=True)
    assert reuse.same_data(stored, now)
    now["prospectus"] = {"accession": "0009990501-26-000999"}  # 투자설명서가 새로 나왔다
    assert not reuse.same_data(stored, now)


# ---------------------------------------------------------------- 서버: 재사용
@pytest.fixture
def srv(tmp_path, monkeypatch):
    monkeypatch.chdir(ROOT)
    for k in ("DILIGENT_PUBLIC_PORT", "DILIGENT_PUBLIC_DAILY_RUNS", "DILIGENT_PUBLIC_RUNS_PER_IP", "DILIGENT_PUBLIC_RUN_CODE"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("DILIGENT_MAX_ACTIVE_RUNS", "10")
    runs = tmp_path / "runs"
    monkeypatch.setattr(server, "RUNS", runs)
    monkeypatch.setattr(server, "DEMO_RUNS", tmp_path / "none")
    monkeypatch.setattr(server, "FIXTURE_DIR", str(FX))
    monkeypatch.setattr(server, "ACTIVE", {})
    monkeypatch.setattr(server, "PUBLIC_LIMITS", PublicLimits.from_env())
    started = []

    async def fake_execute(inv, backend, rec, out_dir, run_id=None):
        started.append((inv.thesis, type(backend).__name__))

    monkeypatch.setattr(server, "execute", fake_execute)
    c = TestClient(server.app)
    c.runs, c.started = runs, started
    return c


RUN = {"manager": MANAGER, "thesis": THESIS, "source": "fixture"}


def _public(monkeypatch, per_ip="1"):
    monkeypatch.setenv("DILIGENT_PUBLIC_PORT", "80")  # TestClient 의 요청은 80 번 포트로 들어온 것으로 보인다
    monkeypatch.setenv("DILIGENT_ORIGIN_SECRET", SECRET)
    monkeypatch.setenv("DILIGENT_PUBLIC_RUNS_PER_IP", per_ip)
    monkeypatch.setattr(server, "PUBLIC_LIMITS", PublicLimits.from_env())
    return {"x-origin-secret": SECRET, "x-vercel-forwarded-for": "203.0.113.7"}


def test_same_request_returns_the_finished_run_without_starting_one(srv):
    write(srv.runs, manager_doc("r-old", created="2026-11-10T00:00:00+00:00"))
    write(srv.runs, manager_doc("r-new", created="2026-11-11T00:00:00+00:00"))
    r = srv.post("/api/runs", json={**RUN, "thesis": THESIS.replace("\n", "  \n")})  # 공백만 다른 선정 논리
    body = r.json()
    assert r.status_code == 200 and body["reused"] is True and body["run_id"] == "r-new"  # 가장 최근 점검
    assert body["reason"] == "같은 입력·같은 공시로 이미 끝난 점검" and body["basis"]["form"] == "13F"
    assert srv.started == [] and server.ACTIVE == {}


def test_reuse_needs_same_inputs_backend_grounding_and_data(srv, monkeypatch):
    write(srv.runs, manager_doc("r-fail", grounding=False))
    write(srv.runs, manager_doc("r-effort", effort="high", created="2026-11-11T01:00:00+00:00"))
    write(srv.runs, manager_doc("r-data", source=ExtraAmendment(FX), created="2026-11-11T02:00:00+00:00"))
    write(srv.runs, manager_doc("r-mandate", mandate={"max_position_weight": 0.1}, created="2026-11-11T03:00:00+00:00"))
    r = srv.post("/api/runs", json=RUN)
    assert r.status_code == 200 and r.json()["reused"] is False and len(srv.started) == 1
    r = srv.post("/api/runs", json={**RUN, "mandate": {"max_position_weight": 0.1}})
    assert r.json() == {**r.json(), "reused": True, "run_id": "r-mandate"}
    monkeypatch.setenv("DILIGENT_CODEX_EFFORT", "high")  # 추론 노력이 같아지면 그 점검을 쓴다
    assert srv.post("/api/runs", json=RUN).json()["run_id"] == "r-effort"


def test_force_runs_again_locally_and_is_refused_on_the_public_port(srv, monkeypatch):
    write(srv.runs, manager_doc("r1"))
    r = srv.post("/api/runs", json={**RUN, "force": True})
    assert r.status_code == 200 and r.json()["reused"] is False and len(srv.started) == 1
    h = _public(monkeypatch)
    r = srv.post("/api/runs", json={**RUN, "force": True}, headers=h)
    assert r.status_code == 403 and r.json()["detail"] == server.FORCE_REFUSAL and len(srv.started) == 1


def test_reused_runs_do_not_count_against_public_limits(srv, monkeypatch):
    write(srv.runs, manager_doc("r1"))
    h = _public(monkeypatch, per_ip="1")
    for _ in range(3):
        r = srv.post("/api/runs", json=RUN, headers=h)
        assert r.status_code == 200 and r.json()["reused"] is True
    assert srv.get("/api/limits", headers=h).json()["per_ip_left"] == 1 and srv.started == []
    other = {**RUN, "thesis": "다른 선정 논리다."}
    assert srv.post("/api/runs", json=other, headers=h).status_code == 200 and len(srv.started) == 1  # 세는 실행
    assert srv.post("/api/runs", json={**other, "thesis": "또 다른 논리."}, headers=h).status_code == 429
    r = srv.post("/api/runs", json=RUN, headers=h)  # 한도를 다 썼어도 끝난 점검은 돌려준다
    assert r.status_code == 200 and r.json()["reused"] is True
    assert srv.get("/api/limits", headers=h).json()["per_ip_left"] == 0 and len(srv.started) == 1


def test_busy_server_still_returns_a_finished_run(srv, monkeypatch):
    write(srv.runs, manager_doc("r1"))
    monkeypatch.setenv("DILIGENT_MAX_ACTIVE_RUNS", "1")
    monkeypatch.setitem(server.ACTIVE, "busy", object())
    assert srv.post("/api/runs", json=RUN).json()["run_id"] == "r1"
    r = srv.post("/api/runs", json={**RUN, "thesis": "다른 선정 논리다."})
    assert r.status_code == 429 and "진행 중" in r.json()["detail"]
    assert srv.post("/api/runs", json={**RUN, "force": True}).status_code == 429


def test_new_runs_record_their_key_and_fingerprint(tmp_path):
    from contextlib import asynccontextmanager

    class Fake:
        name, model = "fake", None

        @asynccontextmanager
        async def session(self, **kw):
            raise RuntimeError("모델 없음")
            yield  # pragma: no cover

    inv = Investigation(source=FixtureSource(FX), manager_query=MANAGER, thesis=THESIS)
    inv.list_quarters({"cik": CIK})
    rec = run_mod.Recorder(verbose=False)
    result = asyncio.run(run_mod.execute(inv, Fake(), rec, tmp_path, run_id="r-x"))
    saved = json.loads((tmp_path / "r-x.json").read_text(encoding="utf-8"))["result"]
    assert result["status"] == "failed" and saved["reuse_key"]["input_hash"] and saved["reuse_key"]["version"] == 1
    assert saved["data_fingerprint"]["v"] == reuse.FINGERPRINT_VERSION


# ---------------------------------------------------------------- 명령줄
def test_cli_returns_the_finished_run_unless_fresh(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)  # demo_runs 가 없는 곳에서
    runs = tmp_path / "runs"
    write(runs, manager_doc("r1"))
    calls = []

    async def fake_execute(inv, backend, rec, out_dir, run_id=None):
        calls.append(inv.thesis)
        return {"run_id": "r2", "status": "completed", "grounding": {"pass": True}}

    monkeypatch.setattr(run_mod, "execute", fake_execute)
    argv = ["--source", "fixture", "--fixture-dir", str(FX), "--manager", MANAGER, "--thesis", THESIS, "--out", str(runs)]
    out = run_mod.main(argv, backend=CodexBackend(workdir=tmp_path))
    assert out["reused"] is True and out["run_id"] == "r1" and calls == []
    assert "같은 입력·같은 공시로 이미 끝난 점검: run_id=r1" in capsys.readouterr().out
    assert run_mod.main([*argv, "--fresh"], backend=CodexBackend(workdir=tmp_path))["run_id"] == "r2" and calls == [THESIS]


# ---------------------------------------------------------------- 일괄 다시 점검: 변경 없음
def _runner(tmp_path, runs, started):
    async def fake_execute(inv, backend, rec, out_dir, run_id=None):
        started.append(run_id)
        return {"status": "completed", "brief": {"overall": {"recommendation": "MAINTAIN"}}}

    return fake_execute, B.make_runner(active={}, runs_dir=lambda: runs, demo_dir=lambda: tmp_path / "none", fixture_dir=FX,
                                       backend_factory=lambda: object())


def test_batch_keeps_the_last_review_when_filings_did_not_change(tmp_path, monkeypatch):
    runs, started = tmp_path / "runs", []
    write(runs, manager_doc("prev"))
    fake_execute, runner = _runner(tmp_path, runs, started)
    monkeypatch.setattr(run_mod, "execute", fake_execute)
    q = B.BatchQueue(tmp_path / "_batch" / "queue.json", runner, poll_s=0.01)

    async def go():
        q.enqueue([{"key": "fixture:cik:9990001", "manager": MANAGER, "synthetic": True, "from_run": "prev"}])
        await q.drain()

    asyncio.run(go())
    job = q.jobs()[0]
    assert started == [] and job["status"] == "unchanged" and job["run_id"] == "prev"
    assert job["recommendation"] == "WATCH" and job["note"].startswith("지난 점검과 같은 공시: 13F")
    assert job["status"] in B.FINAL_STATES and job["error"] is None


def test_batch_runs_when_filings_changed_or_when_forced(tmp_path, monkeypatch):
    runs, started = tmp_path / "runs", []
    write(runs, manager_doc("prev", source=ExtraAmendment(FX)))  # 그때 공시와 지금 공시가 다르다
    write(runs, manager_doc("same", thesis="다른 논리.", created="2026-11-10T00:00:00+00:00"))
    fake_execute, runner = _runner(tmp_path, runs, started)
    monkeypatch.setattr(run_mod, "execute", fake_execute)
    out = asyncio.run(runner({"from_run": "prev"}, lambda *a: None))
    assert out["status"] == "completed" and len(started) == 1
    out = asyncio.run(runner({"from_run": "same", "force": True}, lambda *a: None))  # 공시는 같지만 담당자가 다시 점검을 골랐다
    assert out["status"] == "completed" and len(started) == 2
    assert asyncio.run(runner({"from_run": "same"}, lambda *a: None))["status"] == "unchanged" and len(started) == 2


def test_batch_force_flag_is_local_only(tmp_path, monkeypatch):
    monkeypatch.chdir(ROOT)
    monkeypatch.setenv("DILIGENT_FAKE_BATCH", "1")
    monkeypatch.setenv("DILIGENT_FAKE_BATCH_SECONDS", "0")
    monkeypatch.setenv("DILIGENT_BATCH_POLL_S", "0.02")
    monkeypatch.delenv("DILIGENT_MAX_ACTIVE_RUNS", raising=False)
    runs = tmp_path / "runs"
    write(runs, manager_doc("prev"))
    monkeypatch.setattr(server, "RUNS", runs)
    monkeypatch.setattr(server, "DEMO_RUNS", tmp_path / "none")
    monkeypatch.setattr(server, "FIXTURE_DIR", str(FX))
    monkeypatch.setattr(server, "_BATCH_QUEUES", {})
    P._SUMMARIES.clear()
    with TestClient(server.app) as c:
        body = c.post("/api/portfolio/reviews", json={"managers": ["fixture:cik:9990001"], "force": True}).json()
        assert body["created"][0]["force"] is True
        end = time.time() + 5
        while time.time() < end and c.get("/api/portfolio/reviews").json()["jobs"][0]["status"] in ("queued", "running"):
            time.sleep(0.02)
        job = c.get("/api/portfolio/reviews").json()["jobs"][0]
        assert job["status"] == "done" and job["run_id"] != "prev"  # 가짜 실행기가 새 점검을 남겼다
        c.post("/api/portfolio/reviews", json={"managers": ["fixture:cik:9990001"]})
        end = time.time() + 5
        while time.time() < end and c.get("/api/portfolio/reviews").json()["jobs"][-1]["status"] in ("queued", "running"):
            time.sleep(0.02)
        last = c.get("/api/portfolio/reviews").json()["jobs"][-1]
        assert last["status"] == "unchanged" and last["run_id"] == job["run_id"]  # 방금 다시 점검한 것이 지난 점검이 된다
    monkeypatch.setenv("DILIGENT_PUBLIC_PORT", "80")
    monkeypatch.setenv("DILIGENT_ORIGIN_SECRET", SECRET)
    monkeypatch.setenv("DILIGENT_ALLOW_PUBLIC_BATCH", "1")
    r = TestClient(server.app).post("/api/portfolio/reviews", json={"managers": ["fixture:cik:9990001"], "force": True},
                                    headers={"x-origin-secret": SECRET})
    assert r.status_code == 403 and r.json()["detail"] == server.FORCE_REFUSAL


# ---------------------------------------------------------------- 프롬프트 캐시: 요청 앞부분을 같게
def _inv(manager=MANAGER, thesis=THESIS):
    inv = Investigation(source=FixtureSource(FX), manager_query=manager, thesis=thesis)
    inv.load_confirmed_assumptions(ASM)
    return inv


def test_prompts_keep_their_text_and_carry_the_fixed_instructions_separately():
    p = agents.prompt_investigate(_inv())
    assert isinstance(p, agents.Prompt) and isinstance(p, str)
    assert str(p).endswith(agents.INVESTIGATE_HEAD) and p.body.startswith("[대상 운용사] Sample Value Partners")
    assert str(p).startswith(p.body) and str(p)[len(p.body):].strip() == p.head  # 자료 → 지시문(Claude 경로가 보내는 글 그대로)
    d = agents.prompt_decompose(_inv())
    assert d.head.startswith("이 선정 논리를") and d.lead.startswith("아래 선정 논리를")  # 앞에 둘 때만 위치를 가리키는 말이 다르다
    inv = _inv()
    inv.verdicts, inv.assessment = {"verdicts": []}, {"judgments": []}
    b = agents.prompt_brief(inv)
    assert b.head.endswith(agents.SYSTEMS["manager"]["brief"]) and b.lead.startswith("요청 끝의 [반대 측 검증 결과]")
    with pytest.raises(ValueError):
        agents.Prompt("자료", "끝에 없는 지시문")


def _session(tmp_path, agent="investigator"):
    return CodexAgentSession(agent=agent, system=agents.SYSTEMS["manager"][agent], tools=[], emit=lambda *a, **k: None,
                             model="gpt-test", effort="low", cli="codex", workroot=tmp_path, timeout=60)


def test_codex_sends_fixed_instructions_before_run_data(tmp_path):
    a = _session(tmp_path).compose(agents.prompt_investigate(_inv()))
    b = _session(tmp_path).compose(agents.prompt_investigate(_inv("Other Partners", "다른 선정 논리.")))
    lead = agents.INVESTIGATE_HEAD
    assert a.startswith(lead) and b.startswith(lead) and a[:len(lead) + 2] == b[:len(lead) + 2]
    assert "[대상 운용사] Sample Value Partners" in a
    s = _session(tmp_path)
    s.history = [{"role": "user", "text": "앞선 요청"}, {"role": "assistant", "text": "조사 계획: 먼저 본다."}]
    inv = _inv()
    inv.verdicts, inv.assessment = {"verdicts": []}, {"judgments": []}
    second = s.compose(agents.prompt_brief(inv))
    assert second.startswith("[이번 요청의 지침]\n요청 끝의 [반대 측 검증 결과]")
    assert second.index("[이 세션의 앞선 대화]") < second.index("[이번 요청]\n[반대 측 검증 결과]")
    assert second.rstrip().endswith(codex_backend.LEAD_REMINDER)
    assert s.compose("아직 제출되지 않았다. 제출하라.").endswith("[이번 요청]\n아직 제출되지 않았다. 제출하라.\n")  # 재촉은 그대로


def test_developer_text_is_identical_across_roles_until_the_role_line():
    x = codex_backend.developer_text("decomposer", "A")
    y = codex_backend.developer_text("redteam", "B")
    common = next(i for i, (p, q) in enumerate(zip(x, y)) if p != q)
    assert common > 250 and x[:common].endswith("이 세션의 역할: ")


def test_codex_argv_drops_the_environment_context_and_uses_one_empty_folder(tmp_path, monkeypatch):
    argv = codex_backend.codex_argv("codex", tmp_path, model="m", effort="low", developer="d")
    assert "include_environment_context=false" in argv
    monkeypatch.setenv("DILIGENT_CODEX_ENV_CONTEXT", "1")
    assert "include_environment_context=false" not in codex_backend.codex_argv("codex", tmp_path, model="m", effort="low",
                                                                               developer="d")
    with codex_backend.exec_dir(tmp_path) as a, codex_backend.exec_dir(tmp_path) as b:
        assert a == b == tmp_path / codex_backend.EMPTY_DIR  # 실행마다 같은 경로(실행 환경 안내가 바뀌지 않게)
    (tmp_path / codex_backend.EMPTY_DIR / "stray.txt").write_text("x")
    with codex_backend.exec_dir(tmp_path) as c:  # 누가 파일을 남겼으면 빈 임시 폴더로
        assert c != a and c.parent == tmp_path and not any(c.iterdir())


def test_prompt_prefix_check_runs_offline_on_the_demo_runs():
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import prompt_prefix as pp
    finally:
        sys.path.remove(str(ROOT / "scripts"))

    rendered = pp.render_all({"manager": pp.PAIRS["manager"]})
    m = pp.measure(rendered, pp.Tokens("python3", None))
    rows = {r["kind"]: r for r in m["rows"] if r["mode"] == "manager" and not r.get("cross_role")}
    for kind in ("decomposer", "investigator", "redteam", "brief"):
        assert rows[kind]["ends_in"] == "user", kind  # 실행 환경 안내 없이 요청 글까지 같다
    first = rendered["manager"]["requests"][0]["investigator"]
    assert first["env"] == "" and first["user"].startswith(agents.INVESTIGATE_HEAD)
    assert rows["brief"]["common_chars"] > rows["investigator"]["common_chars"] + 3000  # 브리프 지침까지 같다
