"""위탁 계좌 보유내역 파일 점검의 서버 경로: 파일 받기·검증(POST /api/holdings), 점검 시작(POST /api/runs 의 holdings_token),
저장 위치와 목록에서 빼기, 올린 파일끼리 섞이지 않는지, 접근 제한. 모델 없이 돈다(정해진 순서로 도구를 부르는 가짜 실행 계층)."""

import asyncio
import json
import time
from pathlib import Path
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

import diligent.server as server
from diligent import custody, reuse, run
from diligent.public_limits import PublicLimits
from test_agent_design import ScriptedBackend, _redteam
from test_custody import CRD, FX, MANDATE, SAMPLE, THESIS, TINY, _asm, _investigate, _write_brief

SECRET = "s3cret-origin"
ALICE, BOB = "visitor-alice-0123456789", "visitor-bob-9876543210"  # 방문자 번호(화면이 브라우저에 만들어 두는 임의 값)


def _backend():
    return ScriptedBackend({"investigator": [_investigate, _write_brief], "redteam": [_redteam]})


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "RUNS", tmp_path / "runs")
    monkeypatch.setattr(server, "DEMO_RUNS", tmp_path / "none")
    monkeypatch.setattr(server, "FIXTURE_DIR", str(FX))
    monkeypatch.setattr(server, "_BATCH_QUEUES", {})
    monkeypatch.setattr(server, "UPLOADS", {})
    monkeypatch.setattr(server, "make_backend", _backend)
    for name in ("DILIGENT_PUBLIC_PORT", "DILIGENT_MAX_ACTIVE_RUNS", "DILIGENT_ORIGIN_SECRET"):
        monkeypatch.delenv(name, raising=False)
    with TestClient(server.app) as c:
        yield c
    server.ACTIVE.clear()


def _upload(c, data=None, name="sample_account_holdings.csv", **headers):
    body = SAMPLE.read_bytes() if data is None else (data.encode("utf-8") if isinstance(data, str) else data)
    return c.post("/api/holdings", content=body, headers={"content-type": "text/csv", "x-file-name": quote(name), **headers})


def _body(token=None, **extra) -> dict:
    return {"thesis": THESIS, "mandate": MANDATE, "assumptions": _asm(), **({"holdings_token": token} if token else {}), **extra}


def _finish(c, run_id) -> dict:
    end = time.time() + 20
    while time.time() < end and run_id in server.ACTIVE:
        asyncio.run(asyncio.sleep(0.02))
    assert run_id not in server.ACTIVE
    return c.get(f"/api/runs/{run_id}").json()


def _stored(run_id) -> dict:
    return json.loads((server.RUNS / "account_files" / f"{run_id}.json").read_text(encoding="utf-8"))


# ================================================================ 파일 받기와 검증
def test_upload_validates_before_any_run_is_queued(api):
    ok = _upload(api)
    assert ok.status_code == 200
    body = ok.json()
    f = body["file"]
    assert len(body["token"]) >= 32 and body["expires_in_s"] == 1800
    assert (f["kind"], f["name"], f["rows"], f["sample"]) == ("account_file", "sample_account_holdings.csv", 136, True)
    assert [p["period"] for p in f["periods"]] == ["2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30"]
    assert "table" not in f and "account_key" not in f  # 요약만 돌려준다(읽은 행은 돌려주지 않는다)
    # 내용이 맞지 않는 파일: 400 과 고칠 곳(행·열)
    bad = _upload(api, "As Of Date,Security Name,Ticker,Quantity,Market Value USD\n2026-06-30,Alpha,AAA,백,10\n2026-09-30,Alpha,AAA,1,\n", "x.csv")
    assert bad.status_code == 400
    assert bad.json()["errors"] == ["2행 ‘Quantity’ 열: 숫자로 읽을 수 없습니다(‘백’).", "3행 ‘Market Value USD’ 열: 값이 비어 있습니다."]
    assert bad.json()["total"] == 2 and bad.json()["detail"].startswith("2행 ‘Quantity’ 열")
    one = _upload(api, "Date,Name,Ticker,Quantity,Value\n2026-09-30,Alpha,AAA,1,10\n", "one.csv")
    assert one.status_code == 400 and one.json()["detail"].startswith("기준일이 하나뿐입니다(2026-09-30).")
    assert _upload(api, b"PK\x03\x04", "book.xlsx").json()["detail"].startswith("엑셀 파일(.xlsx, .xls)은 받지 않습니다.")
    # 크기 상한: 2MB 를 넘는 본문은 읽다가 그만두고 413
    big = _upload(api, b"x" * (custody.MAX_BYTES + 1), "big.csv")
    assert big.status_code == 413 and "2MB를 넘습니다" in big.json()["detail"]
    assert len(server.UPLOADS) == 1 and not (server.RUNS / "account_files").exists()  # 통과한 파일만 메모리에, 디스크에는 쓰지 않는다
    assert api.post("/api/runs", json=_body("no-such-token")).json()["detail"] == server.UPLOAD_MISSING
    assert not server.ACTIVE


def test_format_guide_and_sample_file(api):
    guide = api.get("/api/holdings/format").json()
    assert guide["max_bytes"] == 2_000_000 and guide["max_rows"] == 5_000 and guide["min_dates"] == 2
    assert [c["label"] for c in guide["columns"] if c["required"]] == ["기준일", "종목명", "수량", "평가액(달러)"]
    r = api.get("/api/holdings/sample")
    assert r.status_code == 200 and r.content == SAMPLE.read_bytes() and r.headers["content-type"].startswith("text/csv")
    assert "sample_account_holdings.csv" in r.headers["content-disposition"]
    assert _upload(api, r.content).status_code == 200  # 예시 파일은 받은 그대로 다시 올릴 수 있다


def test_uploads_expire_and_are_capped(api, monkeypatch):
    first = _upload(api).json()["token"]
    monkeypatch.setattr(server, "UPLOAD_MAX_PENDING", 2)
    second, third = _upload(api).json()["token"], _upload(api).json()["token"]
    assert list(server.UPLOADS) == [second, third] and first not in server.UPLOADS  # 오래된 것부터 버린다
    monkeypatch.setattr(server, "UPLOAD_TTL_S", -1)
    assert api.post("/api/runs", json=_body(third)).json()["detail"] == server.UPLOAD_MISSING and not server.UPLOADS


@pytest.mark.parametrize("change, status, text", [
    ({"thesis": " "}, 422, "선정 논리(thesis)가 필요합니다"),
    ({"manager": "Sample Value Partners"}, 422, "등록 운용사는 목록에서 골라 주십시오"),
    ({"mode": "fund", "fund": "SVPFX"}, 422, "계좌 보유내역 파일은 운용사 점검에서만 씁니다"),
    ({"as_of": "2026-01-15"}, 400, "분석 기준 시점(2026-01-15) 이전의 기준일이 두 개 이상 있어야 합니다"),
])
def test_start_refuses_bad_requests_and_keeps_the_upload(api, change, status, text):
    token = _upload(api).json()["token"]
    r = api.post("/api/runs", json={**_body(token), **change})
    assert r.status_code == status and text in r.json()["detail"]
    assert token in server.UPLOADS and not server.ACTIVE  # 반려된 요청은 올린 파일을 쓰지 않는다


# ================================================================ 점검 시작, 저장, 목록에서 빼기
def test_run_from_upload_is_stored_apart_and_never_listed(api):
    token = _upload(api).json()["token"]
    started = api.post("/api/runs", json=_body(token))
    assert started.status_code == 200 and started.json()["reused"] is False
    run_id = started.json()["run_id"]
    assert len(run_id) == len("20261207-101500-") + 32  # 추측할 수 없는 실행 번호
    doc = _finish(api, run_id)
    r = doc["result"]
    assert r["status"] == "completed", r.get("error")
    assert r["source"] == {"name": "위탁 계좌 자료(올린 파일)", "synthetic": False, "kind": "account_file"}
    assert r["input"]["holdings_file"]["name"] == "sample_account_holdings.csv" and r["previous_review"] is None
    assert doc["events"][0]["kind"] == "holdings_file_loaded"
    # 저장 위치: runs/account_files/. 실행 폴더 바로 아래에는 아무것도 없다
    assert (server.RUNS / "account_files" / f"{run_id}.json").is_file() and not list(server.RUNS.glob("*.json"))
    saved = _stored(run_id)
    assert run.verify_integrity(saved["events"], saved["result"]["integrity"]) is True
    assert custody.verify_stored(saved["result"], saved["events"]) is True
    # 어디에도 나오지 않는다: 실행 목록, 포트폴리오, 재사용 후보, 지난 점검 후보
    assert api.get("/api/runs").json() == [] and api.get("/api/runs?versions=1").json() == []
    assert run_id not in json.dumps(api.get("/api/portfolio").json())
    assert list(reuse.stored_runs((server.RUNS, server.DEMO_RUNS))) == []
    # 실행 번호를 아는 사람은 열고, 검토를 저장하고, 내려받는다
    assert "event: end" in api.get(f"/api/runs/{run_id}/events").text
    sid = r["signals"][0]["id"]
    review = api.post(f"/api/runs/{run_id}/review", json={"decisions": {sid: {"decision": "approve", "memo": "확인"}}})
    assert review.status_code == 200 and review.json()["added"] == 1
    assert api.get(f"/api/runs/{run_id}/export.docx").status_code == 200
    assert api.get(f"/api/runs/{run_id}/export.xlsx").status_code == 200
    assert api.get(f"/api/runs/{run_id[:22]}").status_code == 404  # 번호의 앞부분만으로는 열 수 없다
    # 토큰은 한 번 쓰면 끝난다. 같은 파일을 다시 올려 시작한 점검은 앞의 점검을 다시 쓰지 않고 새로 돈다
    assert api.post("/api/runs", json=_body(token)).json()["detail"] == server.UPLOAD_MISSING
    again = api.post("/api/runs", json=_body(_upload(api).json()["token"])).json()
    assert again["reused"] is False and again["run_id"] != run_id
    _finish(api, again["run_id"])


def test_running_upload_run_is_hidden_from_lists(api, monkeypatch):
    gate = {}

    async def execute(inv, backend, rec, runs, run_id=None):
        gate["dir"] = runs
        gate["event"] = asyncio.Event()
        await gate["event"].wait()

    monkeypatch.setattr(server, "execute", execute)
    run_id = api.post("/api/runs", json=_body(_upload(api).json()["token"])).json()["run_id"]
    for _ in range(100):
        if "event" in gate:
            break
        asyncio.run(asyncio.sleep(0.01))
    assert run_id in server.ACTIVE and gate["dir"] == server.RUNS / "account_files"
    assert api.get("/api/runs").json() == []
    assert run_id not in json.dumps(api.get("/api/portfolio").json())
    assert api.get("/api/portfolio/reviews").json()["waiting_for"] is None
    live = api.get(f"/api/runs/{run_id}").json()["result"]  # 실행 번호로는 진행 상황을 본다(파일 요약만, 읽은 행은 없다)
    assert live["status"] == "running" and live["input"]["holdings_file"]["rows"] == 136 and "table" not in live["input"]["holdings_file"]
    assert live["input"]["manager"] == "시연용 가상 계좌 A (미국 대형주)" and live["input"]["source_kind"] == "account_file"
    # 다른 실행이 진행 중이면 반려하고(429), 올린 파일은 그대로 둔다
    token = _upload(api).json()["token"]
    busy = api.post("/api/runs", json=_body(token))
    assert busy.status_code == 429 and token in server.UPLOADS
    api.portal.call(gate["event"].set)
    _finish(api, run_id)


def test_two_uploads_do_not_mix(api):
    a = _upload(api).json()
    b = _upload(api, TINY.replace("Alpha Co", "Zeta Holdings"), "other_account.csv").json()
    assert a["token"] != b["token"] and b["file"]["label"] == "other_account"
    asm = [{**_asm()[0], "threshold": 2, "threshold_high": 5}, *_asm()[1:]]
    other_thesis = "다른 계좌는 소수 종목에 집중한다. 한 종목은 20% 이내로 두고 옵션은 쓰지 않는다."
    run_b = api.post("/api/runs", json=_body(b["token"], assumptions=asm, thesis=other_thesis)).json()["run_id"]
    doc_b = _finish(api, run_b)
    text_b = json.dumps(_stored(run_b), ensure_ascii=False)
    assert doc_b["result"]["status"] == "completed", doc_b["result"].get("error")
    assert "Zeta Holdings" in text_b and "other_account.csv" in text_b
    for word in ("NVIDIA", "시연용 가상 계좌 A (미국 대형주)", "sample_account_holdings", "67066G104"):
        assert word not in text_b, word
    assert a["token"] in server.UPLOADS  # 다른 올린 파일은 그대로 남아 있다
    run_a = api.post("/api/runs", json=_body(a["token"])).json()["run_id"]
    text_a = json.dumps(_stored(_finish(api, run_a)["result"]["run_id"]), ensure_ascii=False)
    assert "NVIDIA" in text_a
    for word in ("Zeta Holdings", "other_account", "다른 계좌는", run_b):
        assert word not in text_a, word
    assert _stored(run_a)["result"]["focus"]["cik"] != _stored(run_b)["result"]["focus"]["cik"]
    assert _stored(run_a)["result"]["previous_review"] is None and not server.UPLOADS


def test_picked_manager_brings_firm_facts_and_recheck_reuses_the_stored_copy(api):
    token = _upload(api).json()["token"]
    first = api.post("/api/runs", json=_body(token, manager="Sample Value Partners", manager_crd=CRD, source="fixture")).json()["run_id"]
    r = _finish(api, first)["result"]
    assert r["status"] == "completed", r.get("error")
    assert r["input"]["manager"] == "Sample Value Partners" and r["focus"]["name"] == "시연용 가상 계좌 A (미국 대형주)"
    assert r["input"]["manager_hint"]["crd"] == CRD and r["source"]["kind"] == "account_file"
    # 담당자가 기준을 확정해 다시 점검: 파일을 다시 올리지 않고 앞선 실행에 저장된 사본으로 돈다
    edited = [{**a, "threshold": 0.25} if a["id"] == "A2" else a for a in r["assumptions"]]
    body = _body(None, holdings_run=first, assumptions={"run_id": first, "assumptions": edited}, confirmation={"reviewer": "김담당"})
    second = api.post("/api/runs", json=body).json()["run_id"]
    r2 = _finish(api, second)["result"]
    assert r2["status"] == "completed" and second != first
    assert r2["input"]["holdings_file"]["sha256"] == r["input"]["holdings_file"]["sha256"]
    staff = r2["assumptions_source"]["staff"]
    assert staff["reviewer"] == "김담당" and [(c["id"], c["field"], c["after"]) for c in staff["changes"]] == [("A2", "threshold", 0.25)]
    assert {c["assumption_id"]: c["status"] for c in r2["checks"]}["A2"] == "PASS"  # 21.9% ≤ 25%
    for bad in ("nope", "../" + first, first[:20]):
        refused = api.post("/api/runs", json=_body(None, holdings_run=bad))
        assert refused.status_code in (400, 422) and "계좌 보유내역" in json.dumps(refused.json(), ensure_ascii=False)


# ================================================================ 접근 제한: 공개 주소의 규칙을 그대로 따른다
def test_public_port_gate_and_limits_apply(api, monkeypatch):
    monkeypatch.setenv("DILIGENT_PUBLIC_PORT", "80")  # 시험 클라이언트의 요청은 80번 포트로 들어온 것으로 보인다
    monkeypatch.setenv("DILIGENT_ORIGIN_SECRET", SECRET)
    assert _upload(api).status_code == 403 and api.get("/api/holdings/sample").status_code == 403
    monkeypatch.setenv("DILIGENT_ACCESS_TOKEN", "letmein")
    assert _upload(api, **{"x-origin-secret": SECRET}).status_code == 401
    nobody = _upload(api, **{"x-origin-secret": SECRET, "x-dg-access": "letmein"})  # 방문자 번호가 없으면 받지 않는다
    assert nobody.status_code == 400 and nobody.json()["detail"] == server.VISITOR_MISSING and not server.UPLOADS
    ok = _upload(api, **{"x-origin-secret": SECRET, "x-dg-access": "letmein", "x-dg-visitor": ALICE})
    assert ok.status_code == 200
    # 하루 실행 횟수와 접근 코드는 13F 점검과 같은 자리에서 본다
    monkeypatch.setattr(server, "_public_limits", lambda: PublicLimits(code="open-sesame"))
    head = {"x-origin-secret": SECRET, "x-dg-access": "letmein", "x-dg-visitor": ALICE}
    denied = api.post("/api/runs", json=_body(ok.json()["token"]), headers=head)
    assert denied.status_code == 403 and "접근 코드" in denied.json()["detail"] and not server.ACTIVE
    monkeypatch.setattr(server, "_public_limits", lambda: PublicLimits(daily=0))
    full = api.post("/api/runs", json=_body(ok.json()["token"]), headers=head)
    assert full.status_code == 429 and not server.ACTIVE and ok.json()["token"] in server.UPLOADS


def test_path_like_names_cannot_reach_other_folders(api, tmp_path):
    (server.RUNS / "account_files").mkdir(parents=True)
    (server.RUNS / "secret.json").write_text(json.dumps({"result": {"input": {"holdings_file": {}}}}), encoding="utf-8")
    for name in ("../secret", "account_files/x", "..%2Fsecret"):
        assert api.post("/api/runs", json=_body(None, holdings_run=name)).status_code == 400
    assert Path(custody.parse(SAMPLE.read_bytes(), "../../etc/passwd.csv").file_name).name == "passwd.csv"


# ================================================================ 공개용 포트: 방문자별로 따로
def test_public_uploads_and_their_runs_belong_to_the_visitor(api, monkeypatch):
    monkeypatch.setenv("DILIGENT_PUBLIC_PORT", "80")
    monkeypatch.setenv("DILIGENT_ORIGIN_SECRET", SECRET)
    monkeypatch.setattr(server, "_public_limits", lambda: PublicLimits())
    alice, bob = ({"x-origin-secret": SECRET, "x-dg-visitor": v} for v in (ALICE, BOB))
    token = _upload(api, **alice).json()["token"]
    # 다른 방문자는 그 토큰으로 점검을 시작하지 못하고(찾지 못한 것과 같은 답), 올린 파일은 그대로 남는다
    other = api.post("/api/runs", json=_body(token), headers=bob)
    assert other.status_code == 400 and other.json()["detail"] == server.UPLOAD_MISSING and not server.ACTIVE
    assert api.post("/api/runs", json=_body(token), headers={"x-origin-secret": SECRET}).json()["detail"] == server.VISITOR_MISSING
    assert token in server.UPLOADS
    run_id = api.post("/api/runs", json=_body(token), headers=alice).json()["run_id"]
    paths = [f"/api/runs/{run_id}", f"/api/runs/{run_id}/events", f"/api/runs/{run_id}/events.json",
             f"/api/runs/{run_id}/evidence.json", f"/api/runs/{run_id}/review", f"/api/runs/{run_id}/export.docx",
             f"/api/runs/{run_id}/export.xlsx"]
    # 진행 중에도, 끝난 뒤에도 다른 방문자에게는 없는 실행이다(실행 번호를 알아도)
    assert api.get(paths[0], headers=bob).status_code == 404
    end = time.time() + 20
    while time.time() < end and run_id in server.ACTIVE:
        asyncio.run(asyncio.sleep(0.02))
    assert run_id not in server.ACTIVE
    for path in paths:
        assert api.get(path, headers=bob).status_code == 404, path
        assert api.get(path, headers={"x-origin-secret": SECRET}).status_code == 404, path
        assert api.get(path, headers=alice).status_code == 200, path
    mine = api.get(paths[0], headers=alice).json()["result"]
    assert mine["status"] == "completed" and mine["source"]["kind"] == "account_file"
    assert "owner" not in json.dumps(mine) and ALICE not in json.dumps(mine)  # 방문자 번호는 실행 문서에 남지 않는다
    # 머리글을 달 수 없는 실행 기록 스트림은 쿠키로 같은 값을 보낸다
    by_cookie = {"x-origin-secret": SECRET, "cookie": f"dg_visitor={ALICE}"}
    assert api.get(paths[1], headers=by_cookie).status_code == 200
    assert api.get(paths[1], headers={"x-origin-secret": SECRET, "cookie": f"dg_visitor={BOB}"}).status_code == 404
    # 검토 저장, 저장된 사본으로 다시 점검도 주인만 한다
    review = {"decisions": {"S1": {"decision": "approve", "memo": ""}}}
    assert api.post(f"/api/runs/{run_id}/review", json=review, headers=bob).status_code == 404
    again = api.post("/api/runs", json=_body(None, holdings_run=run_id), headers=bob)
    assert again.status_code == 400 and "찾지 못했습니다" in again.json()["detail"] and not server.ACTIVE
    assert api.post("/api/runs", json=_body(None, holdings_run=run_id), headers=alice).status_code == 200
    # 서버가 다시 시작돼도(메모리의 주인 표가 비어도) 주인 파일로 같은 답을 준다. 주인 파일이 깨졌으면 아무에게도 열지 않는다
    server.ACTIVE.clear()
    server.ACCOUNT_OWNERS.clear()
    assert api.get(paths[0], headers=bob).status_code == 404 and api.get(paths[0], headers=alice).status_code == 200
    server.ACCOUNT_OWNERS.clear()
    (server.RUNS / "account_files" / f"{run_id}.owner").write_text("???", encoding="ascii")
    assert api.get(paths[0], headers=alice).status_code == 404
    # 목록에는 누구에게도 나오지 않는다
    assert api.get("/api/runs", headers=alice).json() == []


def test_one_visitor_cannot_crowd_out_other_uploads(api, monkeypatch):
    monkeypatch.setenv("DILIGENT_PUBLIC_PORT", "80")
    monkeypatch.setenv("DILIGENT_ORIGIN_SECRET", SECRET)
    alice, bob = ({"x-origin-secret": SECRET, "x-dg-visitor": v} for v in (ALICE, BOB))
    kept = _upload(api, **bob).json()["token"]
    tokens = [_upload(api, **alice).json()["token"] for _ in range(server.UPLOAD_MAX_PER_VISITOR + 2)]
    assert kept in server.UPLOADS and [t for t in tokens if t in server.UPLOADS] == tokens[-server.UPLOAD_MAX_PER_VISITOR:]
    # 여러 방문자가 저마다 한도를 넘겨도(어느 순서로 정리하든) 저마다 최근 것만 남는다
    for who in ("visitor-carol-0000000001", "visitor-dave-00000000002", "visitor-erin-00000000003"):
        mine = [_upload(api, **{"x-origin-secret": SECRET, "x-dg-visitor": who}).json()["token"] for _ in range(server.UPLOAD_MAX_PER_VISITOR + 1)]
        assert [t for t in mine if t in server.UPLOADS] == mine[1:]
    assert kept in server.UPLOADS and len(server.UPLOADS) == 1 + 4 * server.UPLOAD_MAX_PER_VISITOR


def test_local_runs_open_by_link_and_local_uploads_stay_local(api, monkeypatch):
    token = _upload(api).json()["token"]  # 로컬 포트로 올린 파일
    monkeypatch.setenv("DILIGENT_PUBLIC_PORT", "80")
    monkeypatch.setenv("DILIGENT_ORIGIN_SECRET", SECRET)
    monkeypatch.setattr(server, "_public_limits", lambda: PublicLimits())
    head = {"x-origin-secret": SECRET, "x-dg-visitor": BOB}
    assert api.post("/api/runs", json=_body(token), headers=head).json()["detail"] == server.UPLOAD_MISSING
    monkeypatch.delenv("DILIGENT_PUBLIC_PORT")
    run_id = api.post("/api/runs", json=_body(token)).json()["run_id"]
    _finish(api, run_id)
    assert not (server.RUNS / "account_files" / f"{run_id}.owner").exists()
    monkeypatch.setenv("DILIGENT_PUBLIC_PORT", "80")  # 운영자가 로컬에서 만든 점검은 번호를 아는 방문자에게 연다
    assert api.get(f"/api/runs/{run_id}", headers=head).status_code == 200


def test_committed_account_example_opens_by_number_and_stays_out_of_the_list(api, monkeypatch):
    """저장소에 넣어 둔 계좌 파일 점검 예시(demo_runs/account_files/): 형식 안내가 번호를 알려 주고, 그 번호로 열리며, 목록에는 나오지 않는다."""
    from diligent.run import verify_integrity

    assert api.get("/api/holdings/format").json()["example_run_id"] is None      # 예시 폴더가 없으면 번호도 없다
    repo = Path(server.__file__).resolve().parent.parent
    monkeypatch.setattr(server, "DEMO_RUNS", repo / "demo_runs")
    example = api.get("/api/holdings/format").json()["example_run_id"]
    files = sorted((repo / "demo_runs" / "account_files").glob("*.json"))
    assert files and example == files[0].stem
    doc = api.get(f"/api/runs/{example}").json()
    assert doc["result"]["status"] == "completed" and doc["result"]["input"]["holdings_file"]["kind"] == "account_file"
    assert doc["result"]["grounding"]["pass"] is True
    assert verify_integrity(doc["events"], doc["result"]["integrity"]) is True
    assert example not in [r["run_id"] for r in api.get("/api/runs").json()]
