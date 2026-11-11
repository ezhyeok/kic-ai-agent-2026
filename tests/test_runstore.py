"""실행 기록 저장소와 응답 전달(diligent/runstore.py): 압축 협상, 스트림은 압축·모아 두기 없음, 목록 색인이 파일 변화를 따라가는지,
미리 압축한 응답, 캐시 머리글, 첫 화면용 가벼운 문서와 부분, 운용사 현황의 신선도를 저장값으로 먼저 답하기."""

import asyncio
import gzip
import hashlib
import json
import os
import sys
import threading
import time
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import diligent.server as server
from diligent import portfolio as P
from diligent import runstore
from diligent.edgar import Filing13F

SECRET = "s" * 40
BR = runstore.brotli is not None


def run_doc(run_id, *, rec="WATCH", manager="가상 운용사", prev=None, cik=9990001, events=None, evidence=None):
    pr = {"found": True, "run_id": prev, "reviewed_on": "2026-11-10"} if prev else {"found": False}
    return {"result": {"run_id": run_id, "created_at": "2026-11-11T10:00:00+09:00", "status": "completed",
                       "input": {"manager": manager, "as_of": None, "thesis": "선정 논리 " * 20}, "source": {"synthetic": True},
                       "focus": {"cik": cik, "period_old": "2026-03-31", "period_new": "2026-06-30"},
                       "brief": {"overall": {"recommendation": rec, "headline": f"{manager} 한 줄 결론 " * 4, "summary": "요약"},
                                 "assumption_status": [{"assumption_id": "A1", "status": "HOLDS"}]},
                       "assumptions": [{"id": "A1", "label": "종목 수", "statement": "종목 수 15~25개", "metric": "n"}],
                       "evidence": evidence if evidence is not None else [
                           {"id": "E1", "kind": "computed", "type": "trend", "title": "분기 추이", "data": {"rows": [1, 2, 3]},
                            "display": {"table": ["행 " * 200]}, "url": None, "fetched_at": None, "derived_from": [],
                            "synthetic": True},
                           {"id": "E2", "kind": "filing", "type": "filing", "title": "13F 공시", "data": {"n": 5},
                            "display": None, "url": "https://example.com", "fetched_at": "t", "derived_from": [],
                            "synthetic": True}],
                       "previous_review": pr},
            "events": events if events is not None else [
                {"t": 0, "agent": "harness", "kind": "phase", "title": "시작"},
                {"t": 1.5, "agent": "investigator", "kind": "tool_call", "tool": "get_trend", "input": {"cik": cik, "note": "x" * 300},
                 "output": {"evidence_id": "E1", "rows": list(range(200))}},
                {"t": 131.5, "agent": "harness", "kind": "phase", "title": "완료"}]}


def write(folder: Path, doc: dict) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / f"{doc['result']['run_id']}.json"
    p.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    return p


def rewrite(path: Path, doc: dict) -> None:
    """내용을 바꿔 다시 쓴다(수정 시각이 같은 틱에 머물지 않게 앞으로 민다)."""
    before = path.stat().st_mtime_ns
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    os.utime(path, ns=(before + 10_000_000, before + 10_000_000))


@pytest.fixture
def env(tmp_path, monkeypatch):
    runs, demo = tmp_path / "runs", tmp_path / "demo"
    runs.mkdir()
    demo.mkdir()
    monkeypatch.setattr(server, "RUNS", runs)
    monkeypatch.setattr(server, "DEMO_RUNS", demo)
    monkeypatch.setattr(server, "ACTIVE", {})
    monkeypatch.delenv("DILIGENT_PUBLIC_PORT", raising=False)
    for i in range(4):
        write(runs, run_doc(f"20261111-10000{i}-aaaaa{i}", manager=f"운용사 {i}"))
    return TestClient(server.app), runs, demo


# ---------------------------------------------------------------- 압축 협상
def test_negotiate_follows_accept_encoding(monkeypatch):
    n = runstore.negotiate
    assert n(None) is None and n("") is None and n("identity") is None
    assert n("gzip") == "gzip" and n("x-gzip") == "gzip" and n("gzip;q=0") is None
    assert n("br;q=0, gzip") == "gzip" and n("gzip;q=1.0, br;q=0.5") == "gzip"
    assert n("*;q=0") is None and n("deflate") is None
    if BR:
        assert n("gzip, deflate, br, zstd") == "br" and n("*") == "br" and n("br") == "br" and n("BR;Q=0.9") == "br"
    monkeypatch.setattr(runstore, "brotli", None)  # brotli 가 없으면 gzip 만
    assert n("br") is None and n("gzip, br") == "gzip" and n("*") == "gzip"


@pytest.mark.parametrize("enc", ["br", "gzip", "identity"])
def test_json_responses_are_compressed_by_accept_encoding(env, enc):
    client, _runs, _demo = env
    if enc == "br" and not BR:
        pytest.skip("brotli 가 없음")
    plain = client.get("/api/runs", headers={"accept-encoding": "identity"})
    r = client.get("/api/runs", headers={"accept-encoding": enc})
    assert r.status_code == 200 and "accept-encoding" in r.headers["vary"].lower()
    assert r.json() == plain.json()
    if enc == "identity":
        assert "content-encoding" not in r.headers and r.num_bytes_downloaded == len(r.content)
    else:
        assert r.headers["content-encoding"] == enc and r.num_bytes_downloaded < len(r.content)
    small = client.get("/api/runs/no-such-run", headers={"accept-encoding": enc})  # 작은 응답은 그대로
    assert small.status_code == 404 and "content-encoding" not in small.headers


def test_static_files_are_compressed_with_a_weak_etag_and_still_revalidate(monkeypatch):
    monkeypatch.delenv("DILIGENT_PUBLIC_PORT", raising=False)
    c = TestClient(server.app)
    path = "/assets/vendor/htm-preact-standalone.module.js"
    r = c.get(path, headers={"accept-encoding": "gzip"})
    assert r.headers["content-encoding"] == "gzip" and r.headers["etag"].startswith('W/"')
    assert r.content == (server.WEB / path.lstrip("/")).read_bytes()
    assert c.get(path, headers={"accept-encoding": "gzip", "if-none-match": r.headers["etag"]}).status_code == 304
    head = c.head(path, headers={"accept-encoding": "gzip"})  # HEAD 는 압축하지 않는다(길이는 원래 파일)
    assert "content-encoding" not in head.headers and int(head.headers["content-length"]) == len(r.content)


def test_finished_run_payload_is_compressed_once_and_rebuilt_after_a_change(env):
    client, runs, _demo = env
    path = write(runs, run_doc("20261111-120000-bbbbbb"))
    enc = "br" if BR else "gzip"
    built = server.STORE.stats["built"]
    first = client.get("/api/runs/20261111-120000-bbbbbb", headers={"accept-encoding": enc})
    again = client.get("/api/runs/20261111-120000-bbbbbb", headers={"accept-encoding": enc})
    assert first.headers["content-encoding"] == enc and first.content == again.content
    assert server.STORE.stats["built"] == built + 1  # 두 번째는 압축해 둔 바이트 그대로
    gz = client.get("/api/runs/20261111-120000-bbbbbb", headers={"accept-encoding": "gzip"})
    raw = client.get("/api/runs/20261111-120000-bbbbbb", headers={"accept-encoding": "identity"})
    assert gz.json() == raw.json() == first.json() and server.STORE.stats["built"] == built + 1
    rewrite(path, run_doc("20261111-120000-bbbbbb", rec="REVIEW"))  # 담당자 검토 저장처럼 파일이 바뀌면 다시 만든다
    changed = client.get("/api/runs/20261111-120000-bbbbbb", headers={"accept-encoding": enc})
    assert changed.json()["result"]["brief"]["overall"]["recommendation"] == "REVIEW"
    assert changed.headers["etag"] != first.headers["etag"] and server.STORE.stats["built"] == built + 2


# ---------------------------------------------------------------- 실행 기록 스트림
class _Rec:
    def __init__(self, events):
        self.events = events
        self.meta = {"manager": "가상", "created_at": "2026-11-11T10:00:00+09:00", "as_of": None, "synthetic": True}


def test_live_event_stream_is_not_compressed(env):
    client, runs, _demo = env
    rid = "20261111-130000-cccccc"
    doc = run_doc(rid)
    server.ACTIVE[rid] = _Rec(doc["events"][:2])

    def finish():  # 실행이 끝난다: 파일을 쓰고 진행 중 목록에서 뺀다(스트림이 남은 기록과 끝 표시를 보내고 닫힌다)
        time.sleep(0.3)
        write(runs, doc)
        server.ACTIVE.pop(rid, None)

    threading.Thread(target=finish).start()
    r = client.get(f"/api/runs/{rid}/events", headers={"accept-encoding": "br, gzip"})
    assert r.headers["content-type"].startswith("text/event-stream") and "content-encoding" not in r.headers
    assert r.num_bytes_downloaded == len(r.content) and r.content.startswith(b"id: 0\ndata: ")
    assert r.text.count("\nid: ") + 1 == 3 and r.text.endswith("event: end\ndata: {}\n\n")


def test_middleware_passes_event_stream_chunks_through_without_holding_them():
    seen = []

    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200,
                    "headers": [(b"content-type", b"text/event-stream; charset=utf-8")]})
        assert [m["type"] for m in seen] == ["http.response.start"]  # 첫 조각을 보내기 전에 이미 넘어갔다
        await send({"type": "http.response.body", "body": b"id: 0\ndata: {}\n\n" * 50, "more_body": True})
        assert len(seen) == 2
        await send({"type": "http.response.body", "body": b"event: end\ndata: {}\n\n", "more_body": False})

    async def send(message):
        seen.append(message)

    scope = {"type": "http", "method": "GET", "headers": [(b"accept-encoding", b"br, gzip")]}
    asyncio.run(runstore.CompressMiddleware(app)(scope, None, send))
    assert [m.get("body", b"")[:5] for m in seen] == [b"", b"id: 0", b"event"]
    assert not any(k == b"content-encoding" for k, _ in seen[0]["headers"])


def test_finished_run_stream_is_one_precompressed_body_identical_to_the_live_format(env):
    client, runs, _demo = env
    doc = run_doc("20261111-140000-dddddd")
    write(runs, doc)
    r = client.get("/api/runs/20261111-140000-dddddd/events", headers={"accept-encoding": "gzip"})
    assert r.headers["content-encoding"] == "gzip" and r.headers["cache-control"] == "no-store"
    assert r.text == runstore.sse_text(doc["events"])
    tail = client.get("/api/runs/20261111-140000-dddddd/events", headers={"last-event-id": "1"}).text  # 이어 받기
    assert tail.startswith("id: 2\n") and tail.endswith("event: end\ndata: {}\n\n")
    assert client.get("/api/runs/20261111-140000-zzzzzz/events").status_code == 404


# ---------------------------------------------------------------- 목록 색인
def test_run_index_follows_file_changes(env):
    client, runs, demo = env
    ids = lambda: [r["run_id"] for r in client.get("/api/runs").json()]  # noqa: E731
    parsed = lambda: server.STORE.stats["index_parsed"]  # noqa: E731
    assert ids() == [f"20261111-10000{i}-aaaaa{i}" for i in (3, 2, 1, 0)]  # 파일 이름 역순(예전과 같다)
    n = parsed()
    ids()
    assert parsed() == n  # 바뀐 파일이 없으면 다시 읽지 않는다
    p = runs / "20261111-100001-aaaaa1.json"
    rewrite(p, run_doc("20261111-100001-aaaaa1", rec="REVIEW", manager="운용사 1"))
    item = next(r for r in client.get("/api/runs").json() if r["run_id"] == "20261111-100001-aaaaa1")
    assert item["recommendation"] == "REVIEW" and parsed() == n + 1
    (runs / "20261111-100002-aaaaa2.json").unlink()
    assert "20261111-100002-aaaaa2" not in ids()
    broken = runs / "20261111-100009-aaaaa9.json"
    broken.write_text('{"result": {"run_id": ', encoding="utf-8")  # 쓰는 중이거나 깨진 파일은 건너뛴다
    assert "20261111-100009-aaaaa9" not in ids()
    n = parsed()
    ids()
    assert parsed() == n  # 깨진 파일도 바뀌기 전까지 다시 읽지 않는다
    rewrite(broken, run_doc("20261111-100009-aaaaa9"))
    assert ids()[0] == "20261111-100009-aaaaa9"
    write(demo, run_doc("20261111-100003-aaaaa3", manager="운용사 3"))  # 시연 폴더에도 있으면 시연용으로 한 번만
    listed = client.get("/api/runs").json()
    assert [(r["run_id"], r["demo"]) for r in listed].count(("20261111-100003-aaaaa3", True)) == 1
    assert sum(r["run_id"] == "20261111-100003-aaaaa3" for r in listed) == 1


def test_run_index_is_saved_and_reused_across_restarts(tmp_path):
    runs = tmp_path / "runs"
    for i in range(3):
        write(runs, run_doc(f"20261111-11000{i}-eeeee{i}"))

    def store(*extra):
        return runstore.RunStore(list_item=server._list_item, transform=server._served_doc, exists=lambda _rid: False,
                                 code=(server._list_item, *extra))

    first = store()
    first.enable_persistence(tmp_path / "cache")
    listed = first.list_dir(runs, False)
    first.flush()
    assert len(listed) == 3 and first.stats["index_parsed"] == 3 and (tmp_path / "cache" / runstore.INDEX_FILE).exists()
    second = store()  # 다시 켠 서버: 저장된 색인을 쓰고 파일을 다시 읽지 않는다
    second.enable_persistence(tmp_path / "cache")
    assert second.list_dir(runs, False) == listed and second.stats["index_parsed"] == 0
    rewrite(runs / "20261111-110001-eeeee1.json", run_doc("20261111-110001-eeeee1", rec="MAINTAIN"))
    again = second.list_dir(runs, False)
    assert second.stats["index_parsed"] == 1 and again[1]["recommendation"] == "MAINTAIN"
    other = store("코드가 바뀜")  # 목록 모양을 정하는 코드가 바뀌면 저장된 색인을 버린다
    other.enable_persistence(tmp_path / "cache")
    other.list_dir(runs, False)
    assert other.stats["index_parsed"] == 3


def test_precompressed_payloads_survive_a_restart_on_disk(tmp_path):
    runs = tmp_path / "runs"
    path = write(runs, run_doc("20261111-150000-ffffff"))

    def store():
        s = runstore.RunStore(list_item=server._list_item, transform=server._served_doc, exists=lambda _rid: False,
                              split=None, code=("고정",))
        s.enable_persistence(tmp_path / "cache")
        return s

    a = store()
    out = a.warm([runs], variants=("full",))
    assert out["payloads"] == 1 and a.stats["built"] == 1
    b = store()
    body, enc = b.payload(b.prepare(path), "full", "br" if BR else "gzip")
    assert b.stats["built"] == 0 and b.stats["disk_hits"] == 1  # 디스크에서 읽었다
    assert json.loads(runstore.decompress(body, enc)) == server._served_doc(json.loads(path.read_text()), lambda _r: False)
    rewrite(path, run_doc("20261111-150000-ffffff", rec="REVIEW"))
    b.warm([runs], variants=("full",))
    assert len(list((tmp_path / "cache" / "payloads").glob("*-full-*.*"))) == 1  # 지난 판은 지웠다


# ---------------------------------------------------------------- 캐시 머리글
def test_cache_headers(env):
    client, runs, _demo = env
    rid = "20261111-100000-aaaaa0"
    assert client.get("/api/runs").headers["cache-control"] == "no-store"
    listed = {r["run_id"]: r for r in client.get("/api/runs", params={"versions": 1}).json()}
    v, rev = listed[rid]["v"], listed[rid]["rev"]
    done = client.get(f"/api/runs/{rid}")
    assert done.headers["cache-control"] == "private, no-cache" and done.headers["etag"] == f'W/"{v}"'
    assert done.headers["vercel-cdn-cache-control"] == "no-store"
    assert client.get(f"/api/runs/{rid}", params={"v": v}).headers["cache-control"] == "private, max-age=86400, immutable"
    assert client.get(f"/api/runs/{rid}", params={"v": "old"}).headers["cache-control"] == "private, no-cache"
    not_modified = client.get(f"/api/runs/{rid}", headers={"if-none-match": done.headers["etag"]})
    assert not_modified.status_code == 304 and not_modified.content == b""
    assert rev == hashlib.sha256((runs / f"{rid}.json").read_bytes()).hexdigest()[:16]  # 정적 사본의 rev 와 같은 규칙
    snapshot = sys.modules.get("diligent.snapshot")
    if snapshot is not None:
        assert rev == snapshot.file_rev(runs / f"{rid}.json")
    server.ACTIVE["20261111-160000-gggggg"] = _Rec([{"t": 0, "agent": "harness", "kind": "phase"}])
    running = client.get("/api/runs/20261111-160000-gggggg")
    assert running.json()["result"]["status"] == "running" and running.headers["cache-control"] == "no-store"
    assert client.get("/api/runs", params={"versions": 1}).json()[0] == {**client.get("/api/runs").json()[0], "rev": None, "v": None}
    # 담당자 검토를 저장하면 판이 바뀐다: 지난 v 로는 더 이상 하루 캐시를 주지 않는다
    assert client.post(f"/api/runs/{rid}/review", json={"decisions": {"S1": {"decision": "approve", "memo": ""}}}).status_code == 200
    new = {r["run_id"]: r for r in client.get("/api/runs", params={"versions": 1}).json()}[rid]
    assert new["v"] != v and new["rev"] != rev
    stale = client.get(f"/api/runs/{rid}", params={"v": v})
    assert stale.headers["cache-control"] == "private, no-cache" and stale.json()["review"]["S1"]["decision"] == "approve"


def test_private_cache_header_survives_the_public_port_gate(env, monkeypatch):
    client, _runs, _demo = env
    monkeypatch.setenv("DILIGENT_PUBLIC_PORT", "80")
    monkeypatch.setenv("DILIGENT_ORIGIN_SECRET", SECRET)
    h = {"x-origin-secret": SECRET}
    assert client.get("/api/runs/20261111-100000-aaaaa0", headers=h).headers["cache-control"] == "private, no-cache"
    assert client.get("/api/runs", headers=h).headers["cache-control"] == "no-store"
    assert client.get("/api/portfolio", headers=h).headers["cache-control"] == "no-store"
    assert client.get("/api/runs/20261111-100000-aaaaa0").status_code == 403  # 비밀 헤더 검사는 그대로


def test_previous_review_availability_is_part_of_the_version(env):
    client, runs, demo = env
    write(runs, run_doc("20261111-170000-hhhhhh", prev="20261111-090000-iiiiii"))
    get = lambda: client.get("/api/runs/20261111-170000-hhhhhh")  # noqa: E731
    a = get()
    assert a.json()["result"]["previous_review"]["available"] is False
    write(demo, run_doc("20261111-090000-iiiiii"))  # 지난 점검이 열 수 있는 곳에 생겼다(파일 자체는 그대로)
    b = get()
    assert b.json()["result"]["previous_review"]["available"] is True and b.headers["etag"] != a.headers["etag"]


# ---------------------------------------------------------------- 가벼운 문서와 부분
def test_summary_and_parts_merge_back_into_the_full_document(env):
    snapshot = pytest.importorskip("diligent.snapshot")  # 화면 쪽 모듈(정적 사본과 같은 모양). 없으면 서버도 이 주소를 404 로 둔다
    client, _runs, _demo = env
    rid = "20261111-100000-aaaaa0"
    full = client.get(f"/api/runs/{rid}").json()
    light = client.get(f"/api/runs/{rid}", params={"parts": "summary"}).json()
    assert light["parts"]["events"]["url"] == f"/api/runs/{rid}/events.json"
    assert light["parts"]["evidence"] == {"url": f"/api/runs/{rid}/evidence.json", "ids": ["E1"]}
    assert "display" not in light["result"]["evidence"][0] and light["events"][1]["input"] == {"cik": 9990001}
    bodies = {name: client.get(light["parts"][name]["url"]).json() for name in light["parts"]}
    rev = client.get("/api/runs", params={"versions": 1}).json()[-1]["rev"]
    assert snapshot.merge_parts(light, bodies) == {**full, "rev": rev}
    one = client.get(f"/api/runs/{rid}/evidence/E1")
    assert one.json() == full["result"]["evidence"][0] and one.headers["cache-control"] == "private, no-cache"
    assert client.get(f"/api/runs/{rid}/evidence/E9").status_code == 404
    assert client.get(f"/api/runs/{rid}", params={"parts": "everything"}).status_code == 400


def test_parts_that_were_not_split_off_are_404(env):
    if server._snapshot is None:
        pytest.skip("diligent/snapshot.py 가 없음")
    client, runs, _demo = env
    write(runs, run_doc("20261111-180000-jjjjjj", events=[{"t": 0, "agent": "harness", "kind": "phase"}], evidence=[]))
    light = client.get("/api/runs/20261111-180000-jjjjjj", params={"parts": "summary"}).json()
    assert "parts" not in light and light["rev"]
    assert client.get("/api/runs/20261111-180000-jjjjjj/events.json").status_code == 404
    assert client.get("/api/runs/20261111-180000-jjjjjj/evidence.json").status_code == 404


# ---------------------------------------------------------------- 운용사 현황: 저장한 신선도로 먼저 답하고 뒤에서 새로 받기
def _f13(period, filed, cik=1):
    return Filing13F(cik=cik, form="13F-HR", accession=f"13F-HR-{period}-{filed}", filing_date=filed, period=period)


def _ok_state(status="ok"):
    return {**P.filing_state([_f13("2026-09-30", "2026-11-05")], date(2026, 11, 11)), "status": status, "source": "sec",
            "checked_at": "2026-11-11T00:00:00+00:00"}


@pytest.fixture
def fresh_env(tmp_path, monkeypatch):
    monkeypatch.setattr(P, "_FRESH", {})
    monkeypatch.setattr(P, "_SUMMARIES", {})
    monkeypatch.setattr(P, "_REFRESHER", None)
    runs = tmp_path / "runs"
    doc = run_doc("20261111-190000-kkkkkk", manager="Akre Capital Management", cik=1112520)
    doc["result"]["source"]["synthetic"] = False
    write(runs, doc)
    monkeypatch.setattr(server, "RUNS", runs)
    monkeypatch.setattr(server, "DEMO_RUNS", tmp_path / "none")
    monkeypatch.delenv("DILIGENT_PUBLIC_PORT", raising=False)
    return runs


def test_portfolio_first_response_carries_saved_freshness_even_after_it_expired(fresh_env, monkeypatch):
    monkeypatch.setattr(P, "_sec_state", lambda *a, **k: pytest.fail("EDGAR 를 부르면 안 된다"))
    P._remember((False, 1112520), _ok_state())
    P._FRESH[(False, 1112520)]["at"] -= P.FRESH_TTL_S + 1
    row = TestClient(server.app).get("/api/portfolio").json()["managers"][0]
    assert row["freshness"]["checked_at"] == "2026-11-11T00:00:00+00:00" and row["freshness"]["new_filing"] is True


def test_refresher_fills_from_stored_lists_then_from_edgar(fresh_env, monkeypatch):
    calls = []

    def fake_state(cik, today, *, stored_only=False):
        calls.append(stored_only)
        return _ok_state("stale" if stored_only else "ok")

    monkeypatch.setattr(P, "_sec_state", fake_state)
    r = P.FreshnessRefresher(lambda: (fresh_env,), fixture_dir="x", fund_fixture_dir="y", interval_s=600)
    assert r.run_once(prime=True) == 1
    assert calls == [True, False] and P.cached_state((False, 1112520))["status"] == "ok"
    assert r.run_once() == 0 and calls == [True, False]  # 아직 새 값이면 다시 받지 않는다
    P._FRESH[(False, 1112520)]["at"] -= P.FRESH_TTL_S - 599  # 다음 차례(10분) 전에 기한이 지난다 → 미리 받는다
    assert r.run_once() == 1 and calls == [True, False, False]


def test_freshness_answers_from_the_expired_value_while_the_refresher_runs(fresh_env, monkeypatch):
    nudged = []

    class Dummy:
        def nudge(self):
            nudged.append(1)

    monkeypatch.setattr(P, "_REFRESHER", Dummy())
    monkeypatch.setattr(P, "_sec_state", lambda *a, **k: pytest.fail("기다리지 않고 저장값으로 답해야 한다"))
    P._remember((False, 1112520), _ok_state())
    P._FRESH[(False, 1112520)]["at"] -= P.FRESH_TTL_S + 1
    out = asyncio.run(P.freshness(1112520, False, "2026-06-30", fixture_dir="x", budget_s=2))
    assert out["latest_period"] == "2026-09-30" and out["new_filing"] is True and nudged
    TestClient(server.app).get("/api/portfolio")  # 값이 없는 줄이 없으면 깨우지 않는다
    assert len(nudged) == 1


def test_gzip_bodies_are_deterministic():
    assert runstore.compress(b"x" * 1000, "gzip") == runstore.compress(b"x" * 1000, "gzip")
    assert gzip.decompress(runstore.compress(b"abc" * 400, "gzip", best=True)) == b"abc" * 400
