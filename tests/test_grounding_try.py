"""브리프 문장 하나를 고쳐 수치 대조를 다시 해 보기(POST /api/runs/{id}/grounding/try, 화면의 '숫자를 바꿔 직접 확인').

저장된 시연 실행(demo_runs/)의 브리프와 근거로 돈다. 모델·SEC 를 부르지 않는다.
- 고치지 않은 문장은 통과하고, 인용한 근거에 없는 값으로 바꾸면 반려된다(사유 포함).
- 제출 때와 같은 검사(grounding.check_brief_scoped: tools.Investigation._ground_brief 가 부르는 함수)에 저장된 근거·가정·가이드라인을
  그대로 넘기고, 저장된 실행 파일은 바뀌지 않는다.
- 문장 하나가 아닌 본문은 4xx 와 화면에 보일 한국어 사유로 거절한다. 공개용 포트에서는 다른 API 와 같이 접근 코드를 본다.
"""

import copy
import hashlib
import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from diligent import grounding, server, tools
from diligent.public_limits import Throttle

ROOT = Path(__file__).resolve().parent.parent
RUN_ID = "20261205-162601-29f052"          # Akre Capital Management(위탁운용사 모드). 숫자 16개가 모두 근거와 맞은 실행
FIELD = "가정 A2 상태 설명"                  # "…최대 비중은 22.0%로 기준 20%를 넘었고…(E9, E23)"
SRC = ROOT / "demo_runs" / f"{RUN_ID}.json"

pytestmark = pytest.mark.skipif(not SRC.exists(), reason="시연 실행이 없음")


@pytest.fixture()
def site(tmp_path, monkeypatch):
    """시연 실행 하나를 임시 폴더에 두고 서버가 그 폴더만 보게 한다: (TestClient, 실행 파일 경로, 저장된 result)."""
    demo = tmp_path / "demo_runs"
    demo.mkdir()
    path = demo / SRC.name
    shutil.copy(SRC, path)
    monkeypatch.chdir(ROOT)
    monkeypatch.setattr(server, "RUNS", tmp_path / "runs")
    monkeypatch.setattr(server, "DEMO_RUNS", demo)
    monkeypatch.setattr(server, "ACTIVE", {})
    monkeypatch.delenv("DILIGENT_PUBLIC_PORT", raising=False)
    return TestClient(server.app), path, json.loads(path.read_text(encoding="utf-8"))["result"]


def _digest(path: Path) -> tuple[str, int]:
    return hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns


def _try(client, text, field=FIELD, run_id=RUN_ID, **kw):
    return client.post(f"/api/runs/{run_id}/grounding/try", json={"field": field, "text": text}, **kw)


def _korean(r) -> str:
    detail = r.json()["detail"]
    assert isinstance(detail, str) and any("가" <= ch <= "힣" for ch in detail), detail   # 화면(api.js)이 그대로 보여 주는 사유
    return detail


# ---------------------------------------------------------------- 통과와 반려
def test_unchanged_sentence_passes(site):
    client, _path, result = site
    original = grounding.field_text(result["brief"], FIELD)
    assert "22.0%" in original
    r = _try(client, original)
    assert r.status_code == 200
    body = r.json()
    assert body["pass"] is True and body["unchanged"] is True and body["unmatched"] == []
    assert body["field"] == FIELD and body["numbers_checked"] == 2
    stored = [m for m in result["grounding"]["matches"] if m["field"] == FIELD]
    assert [(m["text"], m["evidence_id"], m["path"], m["rule"]) for m in body["matches"]] == \
           [(m["text"], m["evidence_id"], m["path"], m["rule"]) for m in stored]   # 제출 때 남은 대조 내역과 같다
    assert body["cited"] == ["E9", "E23"]


def test_a_number_not_in_the_cited_evidence_is_rejected(site):
    client, _path, result = site
    original = grounding.field_text(result["brief"], FIELD)
    for changed, reasons in (("25.0%", {"uncited", "absent"}), ("22.1%", {"absent"})):
        r = _try(client, original.replace("22.0%", changed, 1))
        assert r.status_code == 200
        body = r.json()
        assert body["pass"] is False and body["unchanged"] is False
        (miss,) = body["unmatched"]
        assert miss["text"] == changed and miss["reason"] in reasons
        assert original.replace("22.0%", changed, 1)[miss["span"][0]:miss["span"][1]] == changed
        assert [m["text"] for m in body["matches"]] == ["20%"]                 # 손대지 않은 기준값은 그대로 맞는다
        assert "note" not in miss                                             # 조사 에이전트에게 주는 지시는 내보내지 않는다


def test_rounding_to_the_written_digits_still_passes(site):
    """근거의 값은 22.04%다: 적힌 자릿수만큼의 반올림(22%)은 받고, 다른 값(22.1%)은 받지 않는다(위 시험)."""
    client, _path, result = site
    original = grounding.field_text(result["brief"], FIELD)
    body = _try(client, original.replace("22.0%", "22%", 1)).json()
    assert body["pass"] is True and body["unchanged"] is False


# ---------------------------------------------------------------- 제출 때와 같은 검사, 저장된 실행은 그대로
def test_runs_the_same_check_as_submission_with_the_stored_inputs(site, monkeypatch):
    client, _path, result = site
    assert server._grounding.check_brief_scoped is tools._grounding.check_brief_scoped   # Investigation._ground_brief 가 부르는 함수
    calls = []
    real = grounding.check_brief_scoped

    def spy(brief, evidence, assumptions, mandate):
        calls.append((copy.deepcopy(brief), evidence, assumptions, mandate))
        return real(brief, evidence, assumptions, mandate)

    monkeypatch.setattr(grounding, "check_brief_scoped", spy)
    original = grounding.field_text(result["brief"], FIELD)
    edited = original.replace("22.0%", "25.0%", 1)
    assert _try(client, edited).status_code == 200
    ((brief, evidence, assumptions, mandate),) = calls
    assert evidence == result["evidence"] and assumptions == result["assumptions"]
    assert mandate == ((result.get("input") or {}).get("mandate") or {})
    assert grounding.field_text(brief, FIELD) == edited
    assert grounding.with_field_text(brief, FIELD, original) == result["brief"]      # 그 문장 말고는 저장된 브리프 그대로


def test_nothing_is_written_and_no_model_or_network_is_touched(site, tmp_path, monkeypatch):
    client, path, result = site
    before, listing = _digest(path), sorted(p.name for p in tmp_path.rglob("*"))

    def boom(*a, **k):
        raise AssertionError("대조해 보기는 모델·공시 조회를 부르지 않는다")

    monkeypatch.setattr(server, "make_backend", boom)
    monkeypatch.setattr(server, "execute", boom)
    monkeypatch.setattr(server, "SecSource", boom)
    monkeypatch.setattr(server, "FixtureSource", boom)
    import socket
    monkeypatch.setattr(socket.socket, "connect", boom)
    original = grounding.field_text(result["brief"], FIELD)
    for text in (original, original.replace("22.0%", "25.0%", 1)):
        assert _try(client, text).status_code == 200
    assert _digest(path) == before
    assert sorted(p.name for p in tmp_path.rglob("*")) == listing                    # 임시 파일도 만들지 않는다
    served = client.get(f"/api/runs/{RUN_ID}").json()["result"]
    assert served["brief"] == result["brief"] and served["grounding"] == result["grounding"]


def test_field_names_stay_in_step_with_the_check(site):
    """고칠 수 있는 필드 이름은 검사가 쓰는 이름(_brief_items)과 같아야 한다: 이름이 어긋나면 화면이 고른 문장을 서버가 찾지 못한다."""
    _client, _path, result = site
    brief = result["brief"]
    known = {e["id"] for e in result["evidence"]}
    asm = {a["id"] for a in result["assumptions"]}
    items = {field: text for field, text, _scope, _aids in grounding._brief_items(brief, known, asm)}
    assert set(grounding._field_slots(brief)) == set(items)
    assert all(grounding.field_text(brief, f) == t for f, t in items.items())
    assert grounding.field_text(brief, "없는 문장") is None and grounding.with_field_text(brief, "없는 문장", "x") is None
    edited = grounding.with_field_text(brief, FIELD, "바꾼 문장")
    assert grounding.field_text(edited, FIELD) == "바꾼 문장" and grounding.field_text(brief, FIELD) != "바꾼 문장"


# ---------------------------------------------------------------- 거절
def test_too_long_text_is_refused(site):
    client, path, _result = site
    before = _digest(path)
    r = _try(client, "가" * (server.TRY_TEXT_MAX + 1))
    assert r.status_code == 422 and str(server.TRY_TEXT_MAX) in _korean(r)
    assert _try(client, "가" * server.TRY_TEXT_MAX).status_code == 200                # 한도까지는 받는다
    r = client.post(f"/api/runs/{RUN_ID}/grounding/try", content=b'{"field":"' + b"x" * server.TRY_BODY_LIMIT + b'","text":"1"}',
                    headers={"content-type": "application/json"})
    assert r.status_code == 413 and _korean(r)
    assert _digest(path) == before


@pytest.mark.parametrize("payload", [
    {"field": FIELD},                                            # 문장이 없다
    {"text": "22.0%"},                                           # 어느 문장인지 없다
    {"field": FIELD, "text": "22.0%", "evidence": []},           # 문장 말고 다른 것을 함께 보냈다
    {"field": FIELD, "text": "22.0%", "brief": {"overall": {}}},
    {"field": FIELD, "text": ["22.0%"]},
    {"field": FIELD, "text": {"a": 1}},
    {"field": FIELD, "text": 22},
    {"field": ["가정 A2 상태 설명"], "text": "22.0%"},
    {"field": "", "text": "22.0%"},
    {"field": "가" * 200, "text": "22.0%"},
    {"field": FIELD, "text": "   "},
    {"field": FIELD, "text": "22.0%\x00"},
    [FIELD, "22.0%"],
    "22.0%",
])
def test_anything_but_one_sentence_is_refused(site, payload):
    client, path, _result = site
    before = _digest(path)
    r = client.post(f"/api/runs/{RUN_ID}/grounding/try", json=payload)
    assert r.status_code == 422 and _korean(r)
    assert _digest(path) == before


def test_unreadable_body_is_refused(site):
    client, _path, _result = site
    for raw in (b"", b"{", b"\xff\xfe", b"field=x&text=y"):
        r = client.post(f"/api/runs/{RUN_ID}/grounding/try", content=raw, headers={"content-type": "application/json"})
        assert r.status_code == 400 and _korean(r), raw


def test_unknown_field_and_unknown_run(site):
    client, _path, result = site
    original = grounding.field_text(result["brief"], FIELD)
    r = _try(client, original, field="가정 A99 상태 설명")
    assert r.status_code == 422 and "없는 문장" in _korean(r)
    for run_id in ("20990101-000000-abcdef", "no-such-run", "..%2F..%2Fetc%2Fpasswd", "a.b"):
        r = _try(client, original, run_id=run_id)
        assert r.status_code == 404, run_id
        if run_id != "..%2F..%2Fetc%2Fpasswd":                                     # 주소가 맞지 않으면 프레임워크의 404
            assert "찾을 수 없습니다" in _korean(r)


def test_run_without_evidence_or_brief_is_refused(site):
    client, path, result = site
    doc = json.loads(path.read_text(encoding="utf-8"))
    original = grounding.field_text(result["brief"], FIELD)
    for name, change in (("no-evidence", lambda r: r.update(evidence=[])), ("evidence-missing", lambda r: r.pop("evidence")),
                         ("no-brief", lambda r: r.update(brief=None))):
        other = copy.deepcopy(doc)
        change(other["result"])
        other["result"]["run_id"] = name
        (path.parent / f"{name}.json").write_text(json.dumps(other, ensure_ascii=False), encoding="utf-8")
        r = _try(client, original, run_id=name)
        assert r.status_code == 409 and "근거 자료" in _korean(r), name


def test_running_run_is_refused(site, monkeypatch):
    client, _path, result = site
    monkeypatch.setattr(server, "ACTIVE", {RUN_ID: object()})
    r = _try(client, grounding.field_text(result["brief"], FIELD))
    assert r.status_code == 409 and "진행 중" in _korean(r)


# ---------------------------------------------------------------- 공개용 포트: 접근 코드와 요청 수
SECRET, TOKEN = "s" * 40, "Tq3-x_9LmZ"


@pytest.fixture()
def public(site, monkeypatch):
    """TestClient 의 요청은 80 번 포트로 들어온 것으로 보인다: 80 을 공개용 포트로 둔다(tests/test_access_token.py 와 같다)."""
    client, path, result = site
    monkeypatch.setenv("DILIGENT_PUBLIC_PORT", "80")
    monkeypatch.setenv("DILIGENT_ORIGIN_SECRET", SECRET)
    monkeypatch.setenv("DILIGENT_ACCESS_TOKEN", TOKEN)
    return client, path, grounding.field_text(result["brief"], FIELD)


def test_public_port_needs_the_access_code_like_other_api_routes(public):
    client, path, original = public
    before = _digest(path)
    r = _try(client, original, headers={"x-origin-secret": SECRET})
    assert r.status_code == 401 and r.json() == {"detail": "접근 코드가 필요합니다", "code_required": True}
    assert _try(client, original).status_code == 403                                   # 프런트 프록시의 비밀 헤더가 없다
    assert _try(client, original, headers={"x-origin-secret": SECRET, "x-dg-access": "nope"}).status_code == 401
    r = _try(client, original, headers={"x-origin-secret": SECRET, "x-dg-access": TOKEN})
    assert r.status_code == 200 and r.json()["pass"] is True
    assert _digest(path) == before


def test_public_port_requests_are_throttled_per_visitor(public, monkeypatch):
    client, _path, original = public
    monkeypatch.setattr(server, "TRY_THROTTLE", Throttle(limit=2, window_s=60.0))
    h = {"x-origin-secret": SECRET, "x-dg-access": TOKEN, "x-real-ip": "203.0.113.7"}
    assert [_try(client, original, headers=h).status_code for _ in range(3)] == [200, 200, 429]
    assert "잠시 뒤" in _korean(_try(client, original, headers=h))
    assert _try(client, original, headers={**h, "x-real-ip": "203.0.113.8"}).status_code == 200   # 다른 접속 위치는 따로 센다


def test_local_port_is_not_throttled(site, monkeypatch):
    client, _path, result = site
    monkeypatch.setattr(server, "TRY_THROTTLE", Throttle(limit=1, window_s=60.0))
    original = grounding.field_text(result["brief"], FIELD)
    assert [_try(client, original).status_code for _ in range(3)] == [200, 200, 200]


def test_throttle_window_slides_and_keeps_no_ip():
    now = [0.0]
    t = Throttle(limit=2, window_s=60.0, clock=lambda: now[0])
    h = {"x-real-ip": "203.0.113.7"}
    assert [t.allow(h), t.allow(h), t.allow(h)] == [True, True, False]
    now[0] = 61.0
    assert t.allow(h) is True                                                          # 창이 지나면 다시 받는다
    assert all("203.0.113.7" not in key for key in t._hits)                            # IP 원문은 두지 않는다
    assert Throttle(limit=0).allow(h) is True                                          # 0 이하이면 제한하지 않는다
