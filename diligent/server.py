"""웹 서버: 실사 실행 시작, 실행 기록 실시간 스트리밍(SSE), 결과 조회, 담당자 승인/기각 저장.

실행: uv run python -m diligent.serve  (로컬 포트 + 선택적으로 공개용 포트, diligent/serve.py 참고)
"""

from __future__ import annotations

import asyncio
import hmac
import json
import os
import uuid
from datetime import date, datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from .run import Recorder, execute
from .sources import FixtureSource, SecSource
from .tools import Investigation

RUNS = Path(os.environ.get("DILIGENT_RUNS_DIR", "runs"))
DEMO_RUNS = Path("demo_runs")  # 저장소에 포함하는 시연용 실행 결과(스냅샷)
WEB = Path(__file__).resolve().parent.parent / "web"
FIXTURE_DIR = os.environ.get("DILIGENT_FIXTURE_DIR", "tests/fixtures/dev_manager")

app = FastAPI(title="DiliGent")
ACTIVE: dict[str, Recorder] = {}

ORIGIN_HEADER = b"x-origin-secret"


class OriginGate:
    """공개용 포트로 들어온 요청은 비밀 헤더가 맞아야 통과시킨다(프런트 프록시만 호출하도록).

    어느 포트로 들어왔는지는 요청 헤더가 아니라 연결이 수락된 소켓 주소(scope["server"])로 판단하므로
    호출자가 꾸밀 수 없다. 공개용 포트가 설정됐는데 비밀값이 없으면 전부 거부한다.
    """

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        port = int(os.environ.get("DILIGENT_PUBLIC_PORT", "0") or 0)
        server = scope.get("server")
        if port and scope["type"] in ("http", "websocket") and server and server[1] == port:
            secret = os.environ.get("DILIGENT_ORIGIN_SECRET", "").encode()
            got = dict(scope.get("headers") or []).get(ORIGIN_HEADER, b"")
            if not secret or not hmac.compare_digest(got, secret):
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 1008})
                else:
                    await JSONResponse({"detail": "forbidden"}, status_code=403)(scope, receive, send)
                return
        if scope["type"] == "http" and scope.get("path", "").startswith("/api/"):
            # API 응답은 앞단 프록시·CDN이 저장하지 못하게 한다(실행 목록·기록은 계속 바뀐다)
            async def send_no_store(message):
                if message["type"] == "http.response.start":
                    headers = [h for h in message.get("headers", []) if h[0].lower() != b"cache-control"]
                    message = {**message, "headers": headers + [(b"cache-control", b"no-store")]}
                await send(message)

            await self.inner(scope, receive, send_no_store)
            return
        await self.inner(scope, receive, send)


app.add_middleware(OriginGate)
PUBLIC_STARTS: dict[str, int] = {}  # 날짜 → 공개용 포트로 시작된 실행 수


class RunRequest(BaseModel):
    manager: str
    thesis: str
    as_of: date | None = None
    mandate: dict = Field(default_factory=dict)
    source: str = "sec"  # sec | fixture


class Review(BaseModel):
    decisions: dict[str, dict]  # signal_id -> {"decision": "approve"|"reject", "memo": str}


def _path(run_id: str) -> Path:
    for d in (RUNS, DEMO_RUNS):
        p = d / f"{run_id}.json"
        if p.exists():
            return p
    raise HTTPException(404, "run not found")


@app.get("/")
def index():
    return FileResponse(WEB / "index.html")


@app.get("/api/runs")
def list_runs():
    out = []
    for d in (RUNS, DEMO_RUNS):
        for p in sorted(d.glob("*.json"), reverse=True) if d.exists() else []:
            try:
                r = json.loads(p.read_text(encoding="utf-8"))["result"]
            except Exception:
                continue
            out.append({"run_id": r["run_id"], "created_at": r["created_at"], "status": r["status"],
                        "manager": r["input"]["manager"], "as_of": r["input"]["as_of"],
                        "synthetic": r["source"]["synthetic"], "demo": d == DEMO_RUNS,
                        "recommendation": (r.get("brief") or {}).get("overall", {}).get("recommendation")})
    for rid, rec in ACTIVE.items():
        out.insert(0, {"run_id": rid, "status": "running", "manager": rec.meta["manager"], "created_at": rec.meta["created_at"],
                       "as_of": rec.meta["as_of"], "synthetic": rec.meta["synthetic"], "demo": False, "recommendation": None})
    return out


@app.get("/api/runs/{run_id}")
def get_run(run_id: str):
    if run_id in ACTIVE:
        rec = ACTIVE[run_id]
        return {"result": {"run_id": run_id, "status": "running", "input": rec.meta}, "events": rec.events}
    return json.loads(_path(run_id).read_text(encoding="utf-8"))


@app.post("/api/runs")
async def start_run(req: RunRequest, request: Request):
    from .llm import ClaudeCodeBackend

    # 이 서버의 Claude 로그인은 다른 서비스와 함께 쓴다. 동시에 도는 실행 수를 묶어 한도를 독차지하지 않게 한다.
    limit = int(os.environ.get("DILIGENT_MAX_ACTIVE_RUNS", "1"))
    if len(ACTIVE) >= limit:
        raise HTTPException(429, "다른 실행이 진행 중입니다. 끝난 뒤 다시 시작해 주세요.")
    # 공개 주소로 들어온 실행은 하루 횟수도 제한한다(누구나 누를 수 있는 버튼이 로그인 사용량을 다 쓰지 않게).
    public_port = int(os.environ.get("DILIGENT_PUBLIC_PORT", "0") or 0)
    server = request.scope.get("server")
    if public_port and server and server[1] == public_port:
        today = date.today().isoformat()
        if PUBLIC_STARTS.get(today, 0) >= int(os.environ.get("DILIGENT_PUBLIC_DAILY_RUNS", "20")):
            raise HTTPException(429, "오늘 공개 시연에서 시작할 수 있는 실행 수를 모두 썼습니다. 저장된 실행 결과는 계속 볼 수 있습니다.")
        count = PUBLIC_STARTS.get(today, 0) + 1
        PUBLIC_STARTS.clear()
        PUBLIC_STARTS[today] = count

    source = FixtureSource(FIXTURE_DIR) if req.source == "fixture" else SecSource()
    inv = Investigation(source=source, manager_query=req.manager, thesis=req.thesis, as_of=req.as_of, mandate=req.mandate)
    run_id = datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    rec = Recorder(verbose=False)
    rec.meta = {"manager": req.manager, "thesis": req.thesis, "as_of": str(req.as_of) if req.as_of else None,
                "mandate": req.mandate, "synthetic": source.synthetic,
                "created_at": datetime.now().astimezone().replace(microsecond=0).isoformat()}
    ACTIVE[run_id] = rec

    async def go():
        try:
            await execute(inv, ClaudeCodeBackend(), rec, RUNS, run_id=run_id)
        finally:
            ACTIVE.pop(run_id, None)

    asyncio.create_task(go())
    return {"run_id": run_id}


@app.get("/api/runs/{run_id}/events")
async def stream(run_id: str, request: Request):
    # 프록시(예: 120초 제한)나 네트워크가 스트림을 끊으면 브라우저가 Last-Event-ID 와 함께 다시 연결한다.
    # 그 번호 다음 이벤트부터 이어 보내 중복 없이 계속한다.
    last = request.headers.get("last-event-id", "")
    start = int(last) + 1 if last.isdigit() else 0

    async def gen():
        sent = start
        while True:
            rec = ACTIVE.get(run_id)
            events = rec.events if rec else json.loads(_path(run_id).read_text(encoding="utf-8"))["events"]
            while sent < len(events):
                yield f"id: {sent}\ndata: {json.dumps(events[sent], ensure_ascii=False, default=str)}\n\n"
                sent += 1
            if rec is None:
                yield "event: end\ndata: {}\n\n"
                return
            await asyncio.sleep(0.5)

    return StreamingResponse(gen(), media_type="text/event-stream")


@app.post("/api/runs/{run_id}/review")
def save_review(run_id: str, review: Review):
    p = _path(run_id)
    doc = json.loads(p.read_text(encoding="utf-8"))
    doc.setdefault("review", {}).update(
        {k: {**v, "at": datetime.now().astimezone().replace(microsecond=0).isoformat()} for k, v in review.decisions.items()})
    p.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"saved": len(review.decisions)}
