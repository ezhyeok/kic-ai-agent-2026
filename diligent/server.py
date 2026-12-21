"""웹 서버: 실사 실행 시작, 실행 기록 실시간 스트리밍(SSE), 결과 조회, 담당자 승인/기각 저장.

실행: uv run python -m diligent.serve  (로컬 포트 + 선택적으로 공개용 포트, diligent/serve.py 참고)
"""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Literal
from urllib.parse import unquote

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.requests import cookie_parser

from . import accesslog, custody, nport, resolve, reuse, review_log, runstore, visitor_reviews
from . import grounding as _grounding
from .backends import make_backend
from .custody_review import build as build_account
from . import search as manager_search
from .fund_source import FundSource
from .public_limits import LimitError, PublicLimits, Throttle
from .run import (Recorder, build_fund_investigation, execute, fund_input, load_confirmed, parse_confirmed,
                  staff_confirmation)
from .sec_client import SecAccessError
from .sources import FixtureSource, SecSource
from .tools import Investigation, ToolInputError

RUNS = Path(os.environ.get("DILIGENT_RUNS_DIR", "runs"))
DEMO_RUNS = Path("demo_runs")  # 저장소에 포함하는 시연용 실행 결과(스냅샷)
WEB = Path(os.environ.get("DILIGENT_WEB_DIR") or Path(__file__).resolve().parent.parent / "web").resolve()
FIXTURE_DIR = os.environ.get("DILIGENT_FIXTURE_DIR", "tests/fixtures/dev_manager")
FUND_FIXTURE_DIR = os.environ.get("DILIGENT_FUND_FIXTURE_DIR", "tests/fixtures/dev_fund")  # 펀드 모드의 가상 펀드 데이터

app = FastAPI(title="DiliGent")
ACTIVE: dict[str, Recorder] = {}
log = logging.getLogger("diligent.server")

ORIGIN_HEADER = b"x-origin-secret"
# 공개 사이트의 접근 코드(DILIGENT_ACCESS_TOKEN). 기획서의 링크(?k=…)로 연 화면이 API 요청마다 머리글로 보내고, 머리글을 달 수 없는
# 실행 기록 스트림(EventSource)을 위해 같은 값을 쿠키로도 둔다(web/assets/js/access.js). 둘 중 하나만 맞으면 된다.
ACCESS_HEADER = b"x-dg-access"
ACCESS_COOKIE = "dg_access"
ACCESS_REQUIRED = {"detail": "접근 코드가 필요합니다", "code_required": True}


def _has_access(headers, token: str) -> bool:
    """머리글 x-dg-access 나 쿠키 dg_access(화면이 퍼센트 인코딩해 둔 값을 되돌린다)가 접근 코드와 같은지. 상수 시간으로 비교한다."""
    want = token.encode()
    header, cookies = b"", []
    for name, value in headers:
        if name == ACCESS_HEADER:
            header = value.strip()
        elif name == b"cookie":
            cookies.append(value.decode("latin-1"))
    cookie = unquote(cookie_parser("; ".join(cookies)).get(ACCESS_COOKIE, "")).strip().encode()
    by_header = hmac.compare_digest(header, want)
    by_cookie = hmac.compare_digest(cookie, want)
    return by_header or by_cookie


def _access_ok(scope, public: bool) -> bool:
    """접근 코드 검사. DILIGENT_ACCESS_TOKEN 을 정했을 때 공개용 포트로 온 요청만 본다(로컬 포트는 열어 둔다). DILIGENT_ACCESS_ALL_PORTS=1
    이면 로컬 포트도 본다(화면에서 접근 안내를 미리 확인하는 용도). 화면 파일(/, /assets/…)은 보지 않는다: Vercel 이 누구에게나 내주는
    같은 파일이고, 이것까지 막으면 접근 안내 화면을 그릴 수 없다. 공개용 포트에서는 그 파일도 비밀 헤더가 있어야 한다(OriginGate)."""
    token = os.environ.get("DILIGENT_ACCESS_TOKEN", "").strip()
    if not token or not (public or os.environ.get("DILIGENT_ACCESS_ALL_PORTS") == "1"):
        return True
    path = scope.get("path", "")
    if scope["type"] == "http" and (path == "/" or path.startswith("/assets/")):
        return True
    return _has_access(scope.get("headers") or [], token)


class OriginGate:
    """공개용 포트로 들어온 요청은 비밀 헤더가 맞아야 통과시킨다(프런트 프록시만 호출하도록).
    접근 코드(DILIGENT_ACCESS_TOKEN)를 정했으면 그 다음에 접근 코드도 본다(_access_ok, 없거나 틀리면 401).

    어느 포트로 들어왔는지는 요청 헤더가 아니라 연결이 수락된 소켓 주소(scope["server"])로 판단하므로
    호출자가 꾸밀 수 없다. 공개용 포트가 설정됐는데 비밀값이 없으면 전부 거부한다.
    """

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        port = int(os.environ.get("DILIGENT_PUBLIC_PORT", "0") or 0)
        server = scope.get("server")
        public = bool(port and server and server[1] == port)
        if public and scope["type"] in ("http", "websocket"):
            secret = os.environ.get("DILIGENT_ORIGIN_SECRET", "").encode()
            got = dict(scope.get("headers") or []).get(ORIGIN_HEADER, b"")
            if not secret or not hmac.compare_digest(got, secret):
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 1008})
                else:
                    await JSONResponse({"detail": "forbidden"}, status_code=403)(scope, receive, send)
                return
        if scope["type"] in ("http", "websocket") and not _access_ok(scope, public):
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
            else:  # 화면은 code_required 를 보고 접근 안내를 띄운다(web/assets/js/access.js)
                await JSONResponse(ACCESS_REQUIRED, status_code=401, headers={"cache-control": "no-store"})(scope, receive, send)
            return
        if public and scope["type"] == "http" and not _owner_ok(scope):
            # 다른 방문자가 올린 파일로 한 점검: 없는 실행과 같은 답을 준다(/api/runs/<번호> 아래의 모든 경로)
            await JSONResponse({"detail": "run not found"}, status_code=404, headers={"cache-control": "no-store"})(scope, receive, send)
            return
        path = scope.get("path", "") if scope["type"] == "http" else ""
        if path.startswith("/api/") or path.startswith("/assets/") or path == "/":
            # API 응답은 앞단 프록시·CDN이 저장하지 못하게 하고, 화면 파일은 매번 최신인지 확인하게 한다.
            # 끝난 실행처럼 경로가 private 으로 정한 응답(브라우저만 저장, CDN 은 저장하지 않음, diligent/runstore.py)은 그대로 둔다.
            policy = b"no-store" if path.startswith("/api/") else b"no-cache"

            async def send_no_store(message):
                if message["type"] == "http.response.start":
                    headers = message.get("headers", [])
                    own = next((v for k, v in headers if k.lower() == b"cache-control"), b"")
                    if not (policy == b"no-store" and own.lower().startswith(b"private")):
                        headers = [h for h in headers if h[0].lower() != b"cache-control"]
                        message = {**message, "headers": headers + [(b"cache-control", policy)]}
                await send(message)

            await self.inner(scope, receive, send_no_store)
            return
        await self.inner(scope, receive, send)


app.add_middleware(OriginGate)
# 응답 압축(br, 없으면 gzip). OriginGate 바깥에 둔다(나중에 단 것이 바깥). 실행 기록 스트림은 압축하지 않는다(diligent/runstore.py)
app.add_middleware(runstore.CompressMiddleware)
# 공개 주소 접속 기록(diligent/accesslog.py). 맨 바깥에 두어 비밀 헤더·접근 코드 검사에서 막힌 요청(403·401)도 적는다
app.add_middleware(accesslog.AccessLogMiddleware)
PUBLIC_LIMITS = PublicLimits.from_env()  # 공개용 포트로 시작된 실행 수(하루 전체·접속 위치별, IP 는 소금 친 해시로만)


class RunRequest(BaseModel):
    manager: str = ""  # 운용사 모드에서 필수
    thesis: str = ""  # 운용사 모드에서 필수. 펀드 모드에서 비우면 펀드 투자설명서의 투자목적·주요 투자전략 문구를 쓴다
    mode: Literal["manager", "fund"] = "manager"  # manager: 위탁운용사(13F·Form ADV), fund: 등록 펀드·ETF 한 개(N-PORT·N-CEN)
    fund: str | None = None  # 펀드 모드의 대상: 티커, 시리즈 ID(S…), 클래스 ID(C…)
    as_of: date | None = None
    mandate: dict = Field(default_factory=dict)
    source: str = "sec"  # sec | fixture
    # 담당자가 확정한 가정(가정 목록, 또는 저장된 실행 결과). 주면 선정 논리 분해를 건너뛰고 이 가정으로 점검한다.
    assumptions: list | dict | None = None
    # 운용사 자동완성에서 후보를 골랐으면 그 법인 번호(같은 이름의 법인이 여럿일 때 식별을 고정한다)
    manager_cik: int | None = Field(default=None, ge=1)
    manager_crd: int | None = Field(default=None, ge=1)
    # 공개 주소의 접근 코드(DILIGENT_PUBLIC_RUN_CODE 를 정했을 때만 필요). 헤더 x-diligent-run-code 로도 받는다
    access_code: str | None = None
    # '다시 점검': 같은 입력·같은 공시로 끝난 점검이 있어도 새로 실행한다. 로컬 주소에서만 받는다(공개 주소에서는 403)
    force: bool = False
    # 담당자가 가정 점검 화면에서 기준을 확인·확정했다(assumptions 와 함께 보낸다). 수치 기준을 '담당자 확정'으로 남기고, 고치기 전
    # 가정(assumptions 의 run_id 가 가리키는 실행)과 견줘 바꾼 값·뺀 가정을 실행 결과(assumptions_source.staff)에 적는다
    confirmation: StaffConfirmation | None = None
    # 위탁 계좌 보유내역 파일로 점검(13F 대신 올린 파일의 보유내역을 읽는다, diligent/custody.py). holdings_token: POST /api/holdings 가
    # 돌려준 토큰. holdings_run: 앞서 이 파일로 한 점검의 실행 번호(그 실행에 저장된 사본으로 다시 점검한다, 기준 확정 뒤 다시 점검용)
    holdings_token: str | None = Field(default=None, max_length=200)
    holdings_run: str | None = Field(default=None, max_length=120)


class StaffConfirmation(BaseModel):
    reviewer: str | None = Field(default=None, max_length=200)  # 확정한 담당자 이름(선택, 화면이 이 브라우저에 기억해 둔 값)


RunRequest.model_rebuild()


class Review(BaseModel):
    decisions: dict[str, dict]  # signal_id -> {"decision": "approve"|"reject", "memo": str}
    reviewer: str | None = Field(default=None, max_length=200)  # 검토자 이름(선택). 검토 기록(review_log)에 함께 남는다


# ---------------------------------------------------------------- 위탁 계좌 보유내역 파일(올린 파일)로 하는 점검
# 올린 파일은 검증을 통과하면 메모리에만 잠깐 둔다(토큰으로 찾는다, 디스크에 쓰지 않는다). 점검을 시작하면 읽은 행 전체가 실행 결과에
# 사본으로 들어가고, 그 실행은 runs/account_files/ 에 따로 저장한다. 실행 목록·지난 점검·재사용·포트폴리오 화면·읽기 전용 사본은 실행
# 폴더의 바로 아래 파일만 읽으므로 이 폴더의 실행은 어디에도 나오지 않는다. 실행 번호(추측할 수 없는 값)를 아는 사람만 연다.
# 공개용 포트에서는 한 겹 더 둔다: 올린 파일(토큰)과 그 파일로 시작한 점검은 올린 방문자(머리글 x-dg-visitor 또는 쿠키 dg_visitor,
# 담당자 검토를 방문자별로 두는 것과 같은 값, diligent/visitor_reviews.py)에게만 내준다. 다른 방문자에게는 없는 실행과 같다(404).
# 로컬 포트나 명령줄로 시작한 점검은 주인이 없다: 운영자가 만든 것이므로 번호를 아는 사람에게 연다.
ACCOUNT_RUNS_DIR = "account_files"
UPLOAD_TTL_S = 30 * 60  # 올린 파일을 메모리에 두는 시간
UPLOAD_MAX_PENDING = 20  # 점검을 시작하지 않은 채 메모리에 둘 수 있는 올린 파일 수(넘으면 오래된 것부터 버린다)
UPLOAD_MAX_PER_VISITOR = 3  # 공개용 포트: 한 방문자가 점검을 시작하지 않은 채 둘 수 있는 올린 파일 수(다른 방문자의 파일을 밀어내지 않게)
UPLOADS: dict[str, tuple[float, custody.AccountFile, str | None]] = {}  # 토큰 → (올린 시각, 파일, 올린 방문자의 해시 또는 None)
UPLOAD_MISSING = "올린 파일을 찾지 못했습니다(올린 지 30분이 지났거나 서버가 다시 시작됐습니다). 파일을 다시 올려 주십시오."
VISITOR_MISSING = "이 브라우저를 구분하는 값을 받지 못했습니다. 화면을 새로 고친 뒤 다시 시도해 주십시오."
VISITOR_COOKIE = "dg_visitor"
ACCOUNT_OWNERS: dict[str, str] = {}  # 실행 번호 → 그 점검을 시작한 방문자의 해시(파일 <실행 번호>.owner 를 읽어 둔 것)
_OWNER_KEY = re.compile(r"[0-9a-f]{32}")
_RUN_PATH = re.compile(r"/api/runs/([^/]+)")


def _visitor_from(headers) -> str | None:
    """요청 머리글 → 방문자 번호의 해시. 머리글 x-dg-visitor 를 먼저 보고, 없으면 쿠키 dg_visitor(머리글을 달 수 없는 실행 기록
    스트림용, web/assets/js/visitor.js). 형식이 맞지 않으면 None."""
    header, cookies = "", []
    for name, value in headers or []:
        if name == visitor_reviews.VISITOR_HEADER.encode():
            header = value.decode("latin-1")
        elif name == b"cookie":
            cookies.append(value.decode("latin-1"))
    return (visitor_reviews.visitor_key(header)
            or visitor_reviews.visitor_key(unquote(cookie_parser("; ".join(cookies)).get(VISITOR_COOKIE, ""))))


def _run_owner(run_id: str) -> str | None:
    """올린 파일로 한 점검을 시작한 방문자의 해시. 주인이 없으면(다른 종류의 실행, 로컬 포트·명령줄로 시작한 점검) None.
    주인 파일이 있는데 읽을 수 없는 값이면 누구와도 맞지 않는 값을 돌려준다(열어 주지 않는다)."""
    if not _RUN_ID.fullmatch(str(run_id)):
        return None
    hit = ACCOUNT_OWNERS.get(run_id)
    if hit:
        return hit
    try:
        text = (_account_runs() / f"{run_id}.owner").read_text(encoding="ascii").strip()
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return "unreadable"
    if not _OWNER_KEY.fullmatch(text):
        return "unreadable"
    ACCOUNT_OWNERS[run_id] = text
    return text


def _owner_ok(scope) -> bool:
    """공개용 포트로 온 요청이 가리키는 실행을 이 방문자에게 내줘도 되는지(주인이 있는 실행은 주인에게만)."""
    m = _RUN_PATH.match(scope.get("path", ""))
    if not m:
        return True
    owner = _run_owner(m.group(1))
    return owner is None or hmac.compare_digest(owner, _visitor_from(scope.get("headers")) or "")


def _account_runs() -> Path:
    return RUNS / ACCOUNT_RUNS_DIR


def _run_dirs() -> tuple[Path, ...]:
    """실행 번호로 실행 파일을 찾는 폴더(목록에 나오는 두 폴더 + 올린 파일로 한 점검의 폴더 + 저장소에 넣어 둔 그 예시의 폴더)."""
    return (RUNS, DEMO_RUNS, _account_runs(), DEMO_RUNS / ACCOUNT_RUNS_DIR)


def _account_example() -> str | None:
    """저장소에 넣어 둔 계좌 파일 점검 예시(demo_runs/account_files/, 시연용 가상 계좌)의 실행 번호. 없으면 None.
    예시는 목록에 나오지 않고, 새 점검 화면의 '먼저 결과를 보고 싶다면'이 이 번호로 연다."""
    d = DEMO_RUNS / ACCOUNT_RUNS_DIR
    files = sorted(d.glob("*.json")) if d.is_dir() else []
    return files[0].stem if files else None


def _listed_active() -> dict[str, Recorder]:
    """목록·포트폴리오에 보이는 진행 중 실행(올린 파일로 하는 점검은 뺀다)."""
    return {rid: rec for rid, rec in ACTIVE.items() if not rec.meta.get("private")}


def _prune_uploads() -> None:
    now = time.monotonic()
    for token in [t for t, hit in UPLOADS.items() if now - hit[0] > UPLOAD_TTL_S]:
        UPLOADS.pop(token, None)
    oldest_first = sorted(UPLOADS, key=lambda t: UPLOADS[t][0])
    owner = {t: UPLOADS[t][2] for t in oldest_first}
    for visitor in set(owner.values()) - {None}:  # 한 방문자는 최근 몇 개만 남긴다
        mine = [t for t in oldest_first if owner[t] == visitor]
        for token in mine[:max(0, len(mine) - UPLOAD_MAX_PER_VISITOR)]:
            UPLOADS.pop(token, None)
    for token in [t for t in oldest_first if t in UPLOADS][:max(0, len(UPLOADS) - UPLOAD_MAX_PENDING)]:
        UPLOADS.pop(token, None)


def _find(run_id: str) -> Path | None:
    """이 서버가 내주는 실행 파일(runs/ 먼저, 다음 demo_runs/, 올린 파일로 한 점검). 없으면 None."""
    for d in _run_dirs():
        p = d / f"{run_id}.json"
        if p.exists():
            return p
    return None


def _path(run_id: str) -> Path:
    p = _find(run_id)
    if p is None:
        raise HTTPException(404, "run not found")
    return p


@app.get("/")
def index():
    return FileResponse(WEB / "index.html")


ASSUMPTION_STATUSES = ("HOLDS", "WEAKENED", "BROKEN", "UNVERIFIABLE")


def _list_item(doc: dict, demo: bool) -> dict:
    """실행 목록 한 줄. 예전에 저장된 실행에는 headline 등이 없을 수 있다(없으면 None)."""
    r = doc["result"]
    brief = r.get("brief") or {}
    overall = brief.get("overall") or {}
    statuses = [s.get("status") for s in brief.get("assumption_status") or []]
    events = doc.get("events") or []
    try:  # 같은 운용사·펀드의 점검을 이름 표기가 달라도 한 묶음으로 보이게: 운용사는 CIK·CRD, 펀드는 시리즈 번호
        target = reuse.stored_target(r)
    except Exception:  # noqa: BLE001 - 예전 형식의 실행: 번호 없이 이름으로 묶는다
        target = {}
    return {"run_id": r["run_id"], "created_at": r["created_at"], "status": r["status"],
            "manager": r["input"]["manager"], "as_of": r["input"]["as_of"],
            "mode": r["input"].get("mode") or "manager",  # 펀드 모드면 manager 자리에 펀드 이름(티커)이 있다
            "cik": target.get("cik"), "crd": target.get("crd"), "series_id": target.get("series_id"),
            # 판정에 쓴 13F 제출 법인의 이름(EDGAR). 담당자가 적은 이름과 다를 때만(예: '브리지워터' → 'Bridgewater Associates, LP')
            "legal_name": resolve.shown_legal_name(r),
            "synthetic": r["source"]["synthetic"], "demo": demo,
            "recommendation": overall.get("recommendation"),
            "headline": overall.get("headline"),
            # 가정의 최종 상태별 개수(요약 보고서가 없으면 None)
            "counts": {k: statuses.count(k) for k in ASSUMPTION_STATUSES} if brief else None,
            # 걸린 시간(초): 마지막 실행 기록의 시각
            "duration_s": events[-1].get("t") if events else None}


@app.get("/api/runs")
def list_runs(versions: bool = False):
    """실행 목록. 파일마다 목록 한 줄을 색인에 두고 수정 시각·크기가 바뀐 파일만 다시 읽는다(diligent/runstore.py).
    versions=1 이면 줄마다 판을 붙인다: rev(실행 파일의 판, 정적 사본의 rev 와 같은 값), v(GET /api/runs/{id}?v= 에 쓰는 응답 판).
    진행 중인 실행은 둘 다 None. 기본 응답 모양은 바꾸지 않는다(읽기 전용 사이트의 runs.json 과 같아야 한다)."""
    found: dict[bool, list[dict]] = {True: [], False: []}
    demo_ids: set[str] = set()
    # 시연용 실행을 먼저 읽는다. 같은 실행 번호가 runs/ 에도 있으면 시연용으로 한 번만 보여준다.
    for d, demo in ((DEMO_RUNS, True), (RUNS, False)):
        for item in STORE.list_dir(d, demo):
            if demo:
                demo_ids.add(item["run_id"])
            elif item["run_id"] in demo_ids:
                continue
            found[demo].append(item)
    STORE.flush()
    out = found[False] + found[True]
    if versions:  # 같은 번호가 두 폴더에 있으면 서버가 내주는 파일(_path: runs/ 먼저)의 판
        for item in out:
            rid = str(item["run_id"])
            item.update(STORE.versions(_find(rid) if _RUN_ID.fullmatch(rid) else None))
    for rid, rec in _listed_active().items():
        out.insert(0, {"run_id": rid, "status": "running", "manager": rec.meta["manager"], "created_at": rec.meta["created_at"],
                       "as_of": rec.meta["as_of"], "mode": rec.meta.get("mode", "manager"),
                       "cik": (rec.meta.get("manager_hint") or {}).get("cik"), "crd": (rec.meta.get("manager_hint") or {}).get("crd"),
                       "legal_name": _active_legal_name(rec.meta),
                       "series_id": (rec.meta.get("fund") or {}).get("series_id"),
                       "synthetic": rec.meta["synthetic"], "demo": False, "recommendation": None,
                       "headline": None, "counts": None, "duration_s": rec.events[-1]["t"] if rec.events else None,
                       **({"rev": None, "v": None} if versions else {})})
    return out


def _active_legal_name(meta: dict) -> str | None:
    """진행 중인 실행의 법인명: 서버가 이름으로 정한 법인(manager_hint.name)이 담당자가 적은 이름과 다를 때만."""
    return resolve.shown_legal_name({"input": {"mode": meta.get("mode") or "manager", "manager": meta.get("manager"),
                                               "manager_hint": meta.get("manager_hint") or {}},
                                     "focus": {"cik": (meta.get("manager_hint") or {}).get("cik")}})


# 근거 종류(type)가 없던 때 저장된 실행: 출처 구분과 제목으로 종류를 채워 화면이 한 가지 모양만 다루게 한다.
_LEGACY_TITLE_TYPES = (("분해한 가정", "assumptions"), ("분기 목록", "quarter_list"), ("가정 수치 점검", "checks"),
                       ("분기 추이", "trend"), ("종목 상세", "position"), ("분기 비교", "compare"))


def _fill_legacy_fields(doc: dict) -> dict:
    r = doc.get("result") or {}
    focus = r.get("focus")
    if isinstance(focus, dict) and focus.get("cik") and not focus.get("name"):  # 법인명(focus.name)이 없던 때의 실행: 근거에서
        name = resolve.legal_name(r)
        if name:
            focus["name"] = name
    for e in (doc.get("result") or {}).get("evidence") or []:
        if e.get("type"):
            continue
        by_kind = {"search": "manager_search", "adviser": "adviser", "filing": "filing"}.get(e.get("kind"))
        e["type"] = by_kind or next((t for needle, t in _LEGACY_TITLE_TYPES if needle in (e.get("title") or "")), None)
        e.setdefault("display", None)
    return doc


_RUN_ID = re.compile(r"[A-Za-z0-9_-]+")  # 실행 번호에 쓰는 글자(화면 주소 규칙 web/assets/js/routes.js 와 같다)


def _run_exists(run_id: str) -> bool:
    """이 서버에서 열 수 있는 실행인지: 진행 중이거나 runs/·demo_runs/(올린 파일로 한 점검은 runs/account_files/)에 있다. 보관 폴더
    (runs/archive/)로 옮긴 실행은 열 수 없다."""
    if run_id in ACTIVE:
        return True
    return bool(_RUN_ID.fullmatch(run_id)) and any((d / f"{run_id}.json").exists() for d in _run_dirs())


def _mark_previous_review(doc: dict, exists) -> dict:
    """지난 점검(result.previous_review)이 가리키는 실행을 지금 열 수 있는지 available 로 붙인다. 읽을 때마다 계산하고 파일에는
    저장하지 않는다(실행 기록은 나중에 보관 폴더로 옮겨질 수 있다). 화면은 열 수 없으면 링크 대신 '지난 점검 기록(보관됨)'을 적는다.
    exists: 실행 번호 → 열 수 있는지. 읽기 전용 사이트(scripts/make_readonly_site.py)는 사본에 넣은 실행으로 판단한다."""
    pr = (doc.get("result") or {}).get("previous_review")
    if isinstance(pr, dict) and pr.get("found") and pr.get("run_id"):
        pr["available"] = bool(exists(str(pr["run_id"])))
    return doc


def _served_doc(doc: dict, exists) -> dict:
    """GET /api/runs/{id} 가 내주는 끝난 실행 문서: 예전 형식 채우기 + 지난 점검을 지금 열 수 있는지 + 검토 기록을 맞춰 본 결과."""
    return review_log.served(_mark_previous_review(_fill_legacy_fields(doc), exists))


try:  # 첫 화면용 가벼운 문서와 나중에 받는 부분: 배포한 화면의 정적 사본과 같은 모양(diligent/snapshot.py, web/assets/js/runload.js)
    from . import snapshot as _snapshot
except ImportError:  # pragma: no cover - 없으면 ?parts=summary 와 부분 주소만 404
    _snapshot = None

# 실행 목록 색인과 미리 압축해 둔 끝난 실행의 응답(diligent/runstore.py). 함수는 부를 때 찾는다(시험이 RUNS 등을 바꿔 끼운다).
STORE = runstore.RunStore(
    list_item=lambda doc, demo: _list_item(doc, demo),
    transform=lambda doc, exists: _served_doc(doc, exists),
    exists=lambda run_id: _run_exists(run_id),
    split=(lambda doc, run_id, rev: _snapshot.split(doc, run_id=run_id, rev=rev, base="/api/runs/")) if _snapshot else None,
    code=(_list_item, _active_legal_name, _fill_legacy_fields, _mark_previous_review, _served_doc, resolve, review_log,
          *((_snapshot,) if _snapshot else ())))
_EVIDENCE_ID = re.compile(r"[A-Za-z0-9_.:-]{1,64}")


def _saved_response(run_id: str, variant: str, request: Request, v: str | None):
    """끝난 실행의 응답 하나(미리 압축해 둔 것, ETag·캐시 머리글은 runstore.RunStore.respond)."""
    if run_id in ACTIVE:
        raise HTTPException(409, "점검이 진행 중입니다. 끝난 뒤 볼 수 있습니다.")
    try:
        return STORE.respond(_path(run_id), variant, request.headers, v=v)
    except FileNotFoundError:
        raise HTTPException(404, "run not found") from None
    except runstore.NotFound:
        raise HTTPException(404, "이 실행에 없는 자료입니다.") from None


@app.get("/api/runs/{run_id}")
def get_run(run_id: str, request: Request, parts: str | None = None, v: str | None = None):
    """실행 문서. 끝난 실행은 미리 압축해 둔 응답을 보낸다(ETag. ?v=<목록의 v> 로 부르면 브라우저가 하루 동안 다시 묻지 않는다).
    parts=summary: 첫 화면용 가벼운 문서(정적 사본과 같은 모양: rev, parts). 남은 부분은 parts 에 적힌 주소에서 받는다."""
    if parts not in (None, "", "full", "summary"):
        raise HTTPException(400, "parts 는 summary 또는 full 입니다.")
    if run_id in ACTIVE:
        rec = ACTIVE[run_id]
        return {"result": {"run_id": run_id, "status": "running", "input": rec.meta}, "events": rec.events}
    return _saved_response(run_id, "summary" if parts == "summary" else "full", request, v)


@app.get("/api/runs/{run_id}/events.json")
def get_run_events_part(run_id: str, request: Request, v: str | None = None):
    """가벼운 문서의 부분: 실행 기록 전체 {"events": [...]}"""
    return _saved_response(run_id, "part/events", request, v)


@app.get("/api/runs/{run_id}/evidence.json")
def get_run_evidence_part(run_id: str, request: Request, v: str | None = None):
    """가벼운 문서의 부분: 옮겨 둔 근거 표시 {"display": {근거 번호: display}}"""
    return _saved_response(run_id, "part/evidence", request, v)


@app.get("/api/runs/{run_id}/evidence/{eid}")
def get_evidence(run_id: str, eid: str, request: Request, v: str | None = None):
    """근거 한 건(GET /api/runs/{id} 의 result.evidence[] 항목 그대로)."""
    if not _EVIDENCE_ID.fullmatch(eid):
        raise HTTPException(404, "이 실행에 없는 자료입니다.")
    return _saved_response(run_id, f"evidence/{eid}", request, v)


def _public_limits() -> PublicLimits:
    PUBLIC_LIMITS.refresh_from_env()  # 설정은 요청마다 다시 읽는다(셈은 그대로)
    return PUBLIC_LIMITS


@app.get("/api/limits")
def limits(request: Request):
    """오늘 남은 실행 수(공개 주소만 제한한다). IP 를 어느 헤더에서 읽었는지(ip_source)만 알려 주고 IP 값은 돌려주지 않는다."""
    if not _from_public_port(request):
        return {"public": False, "global_left": None, "per_ip_left": None, "ip_source": None, "code_required": False}
    return _public_limits().status(request.headers)


VISIT_BODY_LIMIT = 4096


@app.post(accesslog.VISIT_PATH, status_code=204)
async def visit(request: Request):
    """화면 사용 기록(web/assets/js/telemetry.js): 연 화면과 화면에서 난 오류. 공개 주소로 온 것만 적는다(diligent/accesslog.py).
    본문은 4KB 까지 받고, 읽지 못하거나 모르는 칸은 버린다. 화면이 기다리지 않도록 언제나 204 로 답한다."""
    body = await request.body()
    if accesslog.should_log(request.scope) and len(body) <= VISIT_BODY_LIMIT:
        try:
            data = json.loads(body or b"{}")
        except ValueError:
            data = None
        accesslog.RECORDER.client_event(data, accesslog.headers_of(request.scope))
    return Response(status_code=204)


FORCE_REFUSAL = "공개 주소에서는 '다시 점검'을 쓸 수 없습니다. 같은 입력·같은 공시의 점검은 저장된 결과를 보여 드립니다."


async def _reusable(inv, backend) -> dict | None:
    """같은 입력·같은 공시로 끝난 점검(완료·숫자 대조 통과). 찾다가 오류가 나면 없는 것으로 본다(새로 실행한다)."""
    try:
        return await reuse.find_reusable(inv, backend, (RUNS, DEMO_RUNS), fixture_dir=FIXTURE_DIR,
                                         fund_fixture_dir=FUND_FIXTURE_DIR)
    except Exception:  # noqa: BLE001
        log.exception("재사용할 점검을 찾지 못함")
        return None


def _name_refusal(name: str, res: dict) -> JSONResponse | None:
    """이름으로 법인을 정하지 못했을 때의 응답(정했으면 None). detail 은 화면이 그대로 보이는 한국어 문장이고, code·candidates 는 화면이
    고를 후보를 다시 보일 때 쓴다(409 의 candidates 는 GET /api/managers/search 의 후보와 같은 모양, 최대 5곳).
    - 409 manager_ambiguous: 이름이 맞는 13F 제출 법인이 여럿(또는 이름 앞부분만 맞음)
    - 422 manager_not_found: 이름이 맞는 최근 13F 제출 법인이 없음(영문이 아닌 이름 포함)
    - 503 manager_index_pending: 운용사 목록을 준비하는 중 / 검색 오류는 그 상태(400 은 422 로)"""
    status = res.get("status")
    if status == "resolved":
        return None
    shown = " ".join(str(name or "").split())
    if status == "ambiguous":
        cands = [resolve.choice(c) for c in res.get("candidates") or []]
        names = " · ".join(str(c.get("name")) for c in cands if c.get("name")).rstrip(".")
        return JSONResponse({"detail": f"{res['message']} 후보: {names}." if names else res["message"], "code": "manager_ambiguous",
                             "query": shown, "candidates": cands}, status_code=409)
    if status == "none":
        english = not re.search(r"[A-Za-z0-9]", shown)
        # 까닭이 따로 있으면(13F 통지만 내는 법인, 오래된 13F 등) 그 문장을 그대로 준다
        detail = res["message"] if english or res.get("reason") else f"‘{shown}’ 이름과 맞는 최근 13F 제출 법인을 찾지 못했습니다. " + \
            "운용사의 영문 법인명으로 찾아 목록에서 골라 주십시오."
        return JSONResponse({"detail": detail, "code": "manager_not_found", "query": shown, "candidates": []}, status_code=422)
    if status == "pending":
        return JSONResponse({"detail": res["message"], "code": "manager_index_pending", "query": shown, "candidates": []},
                            status_code=503, headers={"retry-after": "5"})
    code = int(res.get("http_status") or 503)  # 검색 오류: 이름이 너무 짧거나 길면 422, SEC 검색 서버 문제는 그 상태 그대로
    return JSONResponse({"detail": res.get("message") or resolve.MESSAGES["pending"], "code": "manager_search_failed",
                         "query": shown, "candidates": []}, status_code=422 if code == 400 else code)


async def _read_capped(request: Request, limit: int) -> bytes | None:
    """요청 본문을 limit 바이트까지만 읽는다. 넘으면 None(나머지는 읽지 않는다)."""
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        return None
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > limit:
            return None
    return bytes(body)


@app.post("/api/holdings")
async def upload_holdings(request: Request):
    """위탁 계좌 보유내역 CSV 를 받아 검증한다(diligent/custody.py). 본문은 파일 그대로(2MB 까지), 파일 이름은 머리글 x-file-name
    (퍼센트 인코딩. 주소에 넣지 않는 것은 접속 기록에 남지 않게 하려는 것이다). 통과하면 파일 요약과 토큰을 돌려준다: 토큰은 30분 동안,
    점검을 한 번 시작할 때까지 쓴다(POST /api/runs 의 holdings_token). 형식이 맞지 않으면 400 과 고칠 곳(행·열) 목록.
    공개용 포트에서는 토큰을 올린 방문자에게 묶는다(같은 방문자만 그 토큰으로 점검을 시작한다)."""
    visitor = _visitor_from(request.scope.get("headers")) if _from_public_port(request) else None
    if _from_public_port(request) and not visitor:
        raise HTTPException(400, VISITOR_MISSING)
    body = await _read_capped(request, custody.MAX_BYTES)
    if body is None:
        raise HTTPException(413, custody.too_big_message())
    name = unquote(request.headers.get("x-file-name", ""))
    try:
        book = await asyncio.to_thread(custody.parse, body, name)
    except custody.HoldingsFileError as e:
        return JSONResponse({"detail": str(e), "errors": e.messages, "total": e.total}, status_code=400)
    token = secrets.token_urlsafe(24)
    UPLOADS[token] = (time.monotonic(), book, visitor)
    _prune_uploads()
    return {"token": token, "expires_in_s": UPLOAD_TTL_S, "file": book.summary()}


@app.get("/api/holdings/format")
def holdings_format():
    """받는 파일 형식: 열과 받는 열 이름, 크기·행 수·기준일 수 상한, 내용 규칙(새 점검 화면의 형식 안내).
    example_run_id: 저장소에 넣어 둔 계좌 파일 점검 예시의 실행 번호(없으면 None)."""
    return {**custody.format_guide(), "example_run_id": _account_example()}


@app.get("/api/holdings/sample")
def holdings_sample():
    """시연용 예시 파일(가상 계좌, examples/sample_account_holdings.csv)."""
    if not custody.SAMPLE_PATH.is_file():
        raise HTTPException(404, "예시 파일이 없습니다.")
    return FileResponse(custody.SAMPLE_PATH, media_type="text/csv; charset=utf-8", filename=custody.SAMPLE_PATH.name)


def _account_book(req: RunRequest, visitor: str | None = None) -> custody.AccountFile:
    """점검할 계좌 보유내역: 방금 올린 파일(토큰), 또는 앞서 이 파일로 한 점검에 저장된 사본(실행 번호).
    visitor: 공개용 포트로 온 요청의 방문자 해시(로컬 포트는 None). 다른 방문자가 올린 파일과 그 점검의 사본은 찾지 못한 것으로 답한다."""
    if req.holdings_token:
        _prune_uploads()
        hit = UPLOADS.get(req.holdings_token)
        if hit is None or hit[2] != visitor:
            raise HTTPException(400, UPLOAD_MISSING)
        return hit[1]
    run_id = str(req.holdings_run or "")
    try:
        if not _RUN_ID.fullmatch(run_id):
            raise ValueError("실행 번호가 아님")
        if visitor is not None and _run_owner(run_id) not in (None, visitor):
            raise ValueError("다른 방문자의 점검")
        doc = json.loads((_account_runs() / f"{run_id}.json").read_text(encoding="utf-8"))
        return custody.AccountFile.from_stored(doc["result"]["input"]["holdings_file"])
    except (OSError, ValueError, KeyError, TypeError):
        raise HTTPException(400, "앞선 점검에 저장된 계좌 보유내역을 찾지 못했습니다. 파일을 다시 올려 주십시오.") from None


def _account_investigation(req: RunRequest, visitor: str | None = None):
    """올린 위탁 계좌 보유내역 파일로 하는 점검. 운용사는 고르지 않아도 된다: 목록에서 고른 등록 운용사(manager_crd)가 있을 때만
    운용사 단위 자료(Form ADV·브로셔·IAPD)를 SEC 에서 읽고, 없으면 그 자료 없이 점검한다(그 자료에 기대는 가정은 측정 불가)."""
    if not req.thesis.strip():
        raise HTTPException(422, "계좌 보유내역 파일로 점검하려면 선정 논리(thesis)가 필요합니다.")
    if req.manager.strip() and not req.manager_crd:
        # 이름만 적은 운용사: 어느 등록 운용사인지 서버가 정하지 않는다(조사 에이전트가 대신 고르지 않게)
        raise HTTPException(422, "등록 운용사는 목록에서 골라 주십시오. 고르지 않으려면 운용사 칸을 비워 두십시오(운용사 단위 자료 없이 "
                                 "계좌 보유내역만 점검합니다).")
    book = _account_book(req, visitor)
    if req.as_of and sum(1 for p in book.periods if p <= req.as_of.isoformat()) < custody.MIN_DATES:
        raise HTTPException(400, f"분석 기준 시점({req.as_of}) 이전의 기준일이 두 개 이상 있어야 합니다. 파일의 기준일: "
                                 f"{', '.join(book.periods)}.")
    firm = None
    if req.manager_crd:
        firm = FixtureSource(FIXTURE_DIR) if req.source == "fixture" else SecSource()
    return build_account(book, req.thesis, manager=req.manager, manager_crd=req.manager_crd, firm=firm, as_of=req.as_of,
                         mandate=req.mandate)


@app.post("/api/runs")
async def start_run(req: RunRequest, request: Request):
    public = _from_public_port(request)
    if req.force and public:
        raise HTTPException(403, FORCE_REFUSAL)
    if req.mode == "fund" and (req.holdings_token or req.holdings_run):
        raise HTTPException(422, "계좌 보유내역 파일은 운용사 점검에서만 씁니다. 펀드·ETF 점검은 SEC 공시(N-PORT)로 합니다.")
    # 새 실행을 시작할 수 없는 이유. 같은 입력·같은 공시로 끝난 점검이 있으면 모델을 부르지 않고 그것을 돌려주므로(실행 수에 세지
    # 않는다) 바로 반려하지 않고 재사용할 점검을 찾은 뒤에 반려한다. '다시 점검'은 재사용하지 않으니 준비 전에 바로 반려한다.
    # - 이 서버의 모델 로그인(Codex CLI 의 ChatGPT 계정)은 다른 서비스와 함께 쓴다. 동시에 도는 실행 수를 묶어 한도를 독차지하지 않게 한다.
    # - 공개 주소로 들어온 실행은 하루 횟수(전체·접속 위치별)와 접근 코드(설정했으면)를 본다. 세는 것은 시작 직전에 한다.
    def busy() -> HTTPException | None:
        if len(ACTIVE) >= int(os.environ.get("DILIGENT_MAX_ACTIVE_RUNS", "1")):
            return HTTPException(429, "다른 실행이 진행 중입니다. 끝난 뒤 다시 시작해 주세요.")
        return None

    blocked = busy()
    if blocked is None and public:
        try:
            _public_limits().check(request.headers, req.access_code)
        except LimitError as e:
            blocked = HTTPException(e.status, e.message)
    if blocked is not None and req.force:
        raise blocked
    if req.mode == "fund":  # 펀드를 찾고 약속 문구를 읽는 데 SEC 요청이 들어가므로 이벤트 루프 밖에서 한다
        try:
            inv = await asyncio.to_thread(build_fund_investigation, req.fund or "", req.thesis.strip() or None,
                                          source=req.source, fixture_dir=FUND_FIXTURE_DIR, as_of=req.as_of,
                                          mandate=req.mandate, runs_dirs=(RUNS, DEMO_RUNS))
        except ToolInputError as e:
            raise HTTPException(400, str(e)) from None
        source = inv.source
    elif req.holdings_token or req.holdings_run:  # 올린 위탁 계좌 보유내역 파일로 점검(13F 를 읽지 않는다)
        visitor = _visitor_from(request.scope.get("headers")) if public else None
        if public and not visitor:  # 공개용 포트: 이 점검을 누구에게 내줄지 정할 수 없으면 시작하지 않는다
            raise HTTPException(400, VISITOR_MISSING)
        inv = _account_investigation(req, visitor)
        source = inv.source
    else:
        if not req.manager.strip() or not req.thesis.strip():
            raise HTTPException(422, "운용사 모드에는 운용사명(manager)과 선정 논리(thesis)가 필요합니다.")
        hint = {k: v for k, v in (("cik", req.manager_cik), ("crd", req.manager_crd)) if v}
        if req.source != "fixture" and not req.manager_cik:
            # 목록에서 고르지 않고 이름만 적은 실데이터 점검: 시작하기 전에 13F 제출 법인 하나로 정한다(diligent/resolve.py). 여럿이면
            # 담당자가 고르게(409), 없으면 영문 법인명으로 찾게(422) 돌려보내고 실행하지 않는다(조사 에이전트가 대신 고르지 않게)
            gate = await asyncio.to_thread(resolve.resolve_for_start, req.manager)
            refused = _name_refusal(req.manager, gate)
            if refused is not None:
                return refused
            hint = {**({"crd": req.manager_crd} if req.manager_crd else {}), **(resolve.hint_of(gate) or {})}
        source = FixtureSource(FIXTURE_DIR) if req.source == "fixture" else SecSource()
        inv = Investigation(source=source, manager_query=req.manager, thesis=req.thesis, as_of=req.as_of, mandate=req.mandate,
                            runs_dirs=(RUNS, DEMO_RUNS), manager_hint=hint)
    if req.confirmation is not None and req.assumptions is None:
        raise HTTPException(400, "확정할 가정이 없습니다.")
    if req.assumptions is not None:  # 확정 가정은 모델을 부르기 전에 submit_assumptions 와 같은 검증을 거친다
        try:
            confirmed, staff = parse_confirmed(req.assumptions), None
            if req.confirmation is not None:  # 담당자가 가정 점검 화면에서 기준을 확인·확정했다
                confirmed, staff = staff_confirmation(confirmed, _stored_assumptions(confirmed.from_run),
                                                      reviewer=req.confirmation.reviewer, at=_now())
            load_confirmed(inv, confirmed, staff=staff)
        except ToolInputError as e:
            raise HTTPException(400, str(e)) from None
    try:
        backend = make_backend()  # DILIGENT_BACKEND(기본 codex). 재사용 판단(역할별 모델·추론 노력)과 실행이 같은 것을 쓴다
    except ValueError as e:
        raise HTTPException(500, str(e)) from None
    account = isinstance(source, custody.CustodySource)  # 올린 파일로 하는 점검은 다시 쓰지 않는다(올린 자료가 다른 요청에 딸려 나가지 않게)
    if not req.force and not account:
        hit = await _reusable(inv, backend)
        if hit is not None:
            return reuse.reused_response(hit)
    blocked = blocked or busy()  # 준비하는 동안 다른 실행이 시작됐을 수 있다. 여기서부터 실행 등록까지는 기다리지 않는다
    if blocked is not None:
        raise blocked
    # 공개 주소로 들어온 실행은 하루 횟수를 센다(누구나 누를 수 있는 버튼이 로그인 사용량을 다 쓰지 않게). 앞의 확인 뒤에
    # 준비하는 동안 다른 요청이 한도를 채웠을 수 있으므로, 확인과 셈을 한 번에 다시 한다.
    if public:
        try:
            _public_limits().take(request.headers, req.access_code)
        except LimitError as e:
            raise HTTPException(e.status, e.message) from None

    # 올린 파일로 하는 점검은 실행 번호를 추측할 수 없게 길게 만든다(목록에 나오지 않으니 번호가 곧 여는 열쇠다)
    run_id = datetime.now().strftime("%Y%m%d-%H%M%S-") + (secrets.token_hex(16) if account else uuid.uuid4().hex[:6])
    rec = Recorder(verbose=False)
    rec.meta = {"manager": inv.manager_query, "thesis": inv.thesis, "as_of": str(req.as_of) if req.as_of else None,
                "mandate": req.mandate, "synthetic": source.synthetic, "mode": req.mode, "fund": fund_input(inv),
                "thesis_source": getattr(inv, "thesis_source", None),
                "manager_hint": dict(getattr(inv, "manager_hint", None) or {}),
                "created_at": datetime.now().astimezone().replace(microsecond=0).isoformat()}
    out_dir = RUNS
    if account:  # 진행 중 화면이 출처를 알 수 있게 파일 요약을 싣고(행은 싣지 않는다), 목록에 나오지 않게 표시한다
        rec.meta.update({"private": True, "source_kind": custody.SOURCE_KIND, "holdings_file": source.book.summary()})
        out_dir = _account_runs()
        if req.holdings_token:
            UPLOADS.pop(req.holdings_token, None)  # 토큰은 점검을 한 번 시작하면 끝난다
        if public:  # 공개용 포트로 시작한 점검은 시작한 방문자에게만 내준다(_owner_ok). 서버가 다시 시작돼도 남게 파일로도 둔다
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / f"{run_id}.owner").write_text(visitor, encoding="ascii")
            ACCOUNT_OWNERS[run_id] = visitor
    ACTIVE[run_id] = rec

    async def go():
        try:
            await execute(inv, backend, rec, out_dir, run_id=run_id)
        finally:
            ACTIVE.pop(run_id, None)

    asyncio.create_task(go())
    return {"run_id": run_id, "reused": False}


@app.get("/api/runs/{run_id}/events")
async def stream(run_id: str, request: Request):
    # 프록시(예: 120초 제한)나 네트워크가 스트림을 끊으면 브라우저가 Last-Event-ID 와 함께 다시 연결한다.
    # 그 번호 다음 이벤트부터 이어 보내 중복 없이 계속한다.
    last = request.headers.get("last-event-id", "")
    start = int(last) + 1 if last.isdigit() else 0
    if start == 0 and run_id not in ACTIVE:
        # 끝난 실행: 저장된 기록 전체와 끝 표시를 한 번에 보낸다(미리 만들어 압축해 둔 본문). 진행 중인 실행은 아래처럼 흘려 보낸다
        # (압축하지도 모아 두지도 않는다).
        path = _path(run_id)
        try:
            return await asyncio.to_thread(STORE.respond, path, "events", request.headers, cache=False,
                                           media_type="text/event-stream")
        except FileNotFoundError:
            raise HTTPException(404, "run not found") from None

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


def _now() -> str:
    return datetime.now().astimezone().replace(microsecond=0).isoformat()


def _stored_assumptions(run_id: str | None) -> list | None:
    """저장된 실행의 가정(담당자가 고치기 전 값). 없거나 읽지 못하면 None."""
    p = _find(run_id) if run_id and _RUN_ID.fullmatch(str(run_id)) else None
    if p is None:
        return None
    try:
        out = (json.loads(p.read_text(encoding="utf-8")).get("result") or {}).get("assumptions")
    except (OSError, ValueError, AttributeError):
        return None
    return out if isinstance(out, list) else None


_REVIEW_LOCK = threading.Lock()  # 검토 저장은 실행 파일을 읽고 고쳐 쓴다: 동시에 온 저장이 서로의 기록을 지우지 않게 한 번에 하나씩


def _review_scope(request: Request) -> tuple[bool, str | None]:
    """(공개용 포트로 온 요청인지, 방문자 번호의 해시). 공개용 포트의 검토는 방문자별로 따로 둔다(diligent/visitor_reviews.py)."""
    if not _from_public_port(request):
        return False, None
    return True, visitor_reviews.visitor_key(request.headers.get(visitor_reviews.VISITOR_HEADER))


@app.post("/api/runs/{run_id}/review")
def save_review(run_id: str, review: Review, request: Request):
    """담당자 검토 저장: 신호별 지금 상태(review)를 고치고, 바뀐 것마다 검토 기록(review_log, 해시 체인)에 한 줄씩 덧붙인다.
    앞의 기록은 고치지 않는다(diligent/review_log.py). 파일은 같은 폴더의 임시 파일에 쓴 뒤 바꿔 끼운다.
    공개용 포트로 온 저장은 실행 파일을 고치지 않고 방문자별 파일에 쓴다: 한 사람의 결정과 이름이 다른 사람에게 보이지 않는다."""
    if run_id in ACTIVE:
        raise HTTPException(409, "점검이 진행 중입니다. 끝난 뒤 검토를 저장할 수 있습니다.")
    p = _path(run_id)
    public, visitor = _review_scope(request)
    if public and not visitor:
        raise HTTPException(400, "이 브라우저를 구분하는 값을 받지 못했습니다. 화면을 새로 고친 뒤 다시 저장해 주십시오.")
    with _REVIEW_LOCK:
        doc = json.loads(p.read_text(encoding="utf-8"))
        if public:
            visitor_reviews.overlay(doc, visitor_reviews.load(RUNS, run_id, visitor))
        at = _now()
        try:
            added = review_log.record(doc, review.decisions, reviewer=review.reviewer, at=at)
        except review_log.ReviewInputError as e:
            raise HTTPException(400, str(e)) from None
        if added and public:
            try:
                visitor_reviews.save(RUNS, run_id, visitor, doc, at)
            except visitor_reviews.VisitorLimit as e:
                raise HTTPException(429, str(e)) from None
        elif added:
            tmp = p.with_name(f".{p.name}.tmp")
            tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, p)
    review_log.served(doc)
    return {"saved": len(review.decisions), "added": len(added), "review": doc.get("review") or {},
            "review_log": doc.get("review_log"), "scope": "visitor" if public else "shared"}


@app.get("/api/runs/{run_id}/review")
def get_review(run_id: str, request: Request):
    """이 요청자에게 보일 검토. scope: 'shared'(로컬 포트: 실행 문서의 검토가 곧 모두의 검토다) | 'visitor'(공개용 포트: 방문자별).
    mine 이 참이면 이 방문자가 저장해 둔 검토와 검토 기록을 함께 준다(화면이 실행 문서의 것 대신 쓴다). 없으면 실행 문서의 것을 그대로 쓴다."""
    public, visitor = _review_scope(request)
    scope = "visitor" if public else "shared"
    if run_id in ACTIVE:
        return {"scope": scope, "mine": False}
    p = _path(run_id)  # 없는 실행은 404
    saved = visitor_reviews.load(RUNS, run_id, visitor) if public and visitor else None
    if not saved:
        return {"scope": scope, "mine": False}
    doc = visitor_reviews.overlay(json.loads(p.read_text(encoding="utf-8")), saved)
    review_log.served(doc)
    return {"scope": scope, "mine": True, "review": doc.get("review") or {}, "review_log": doc.get("review_log")}


TRY_TEXT_MAX = 600      # 다시 대조해 볼 문장의 글자 수 한도
TRY_BODY_LIMIT = 8192   # 본문 한도(바이트): 한글 600자(1,800바이트)와 필드 이름을 담고 남는다
TRY_FIELD_MAX = 80
TRY_THROTTLE = Throttle(limit=30, window_s=60.0)  # 공개 주소에서 접속 위치별 1분 30회(로컬 주소는 세지 않는다)
_TRY_LOCK = threading.Lock()  # 대조는 한 번에 하나씩 계산한다(0.1~0.3초. 한꺼번에 몰려도 진행 중인 점검과 CPU 를 한 개만 나눠 쓴다)
_TRY_MATCH_KEYS = ("text", "value", "unit", "span", "evidence_id", "path", "rule")
_TRY_MISS_KEYS = ("text", "value", "unit", "span", "reason", "hint", "period", "expected")


async def _body_within(request: Request, limit: int) -> bytes | None:
    """요청 본문을 limit 바이트까지만 읽는다. 넘으면 None(나머지는 읽지 않는다)."""
    try:
        if int(request.headers.get("content-length") or 0) > limit:
            return None
    except ValueError:
        return None
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk
        if len(buf) > limit:
            return None
    return bytes(buf)


def _try_input(body: bytes | None) -> tuple[str, str]:
    """본문 → (필드 이름, 고친 문장). 문장 하나가 아니면 4xx 와 화면에 그대로 보일 사유."""
    if body is None:
        raise HTTPException(413, "보낸 내용이 너무 깁니다. 문장 하나만 보내 주십시오.")
    try:
        data = json.loads(body)
    except ValueError:  # 잘못된 JSON, 잘못된 UTF-8
        raise HTTPException(400, "요청을 읽지 못했습니다. 문장 하나를 다시 보내 주십시오.") from None
    if not isinstance(data, dict) or set(data) != {"field", "text"}:
        raise HTTPException(422, "대조할 문장 하나만 보낼 수 있습니다.")
    field, text = data["field"], data["text"]
    if not isinstance(field, str) or not isinstance(text, str) or not 0 < len(field) <= TRY_FIELD_MAX:
        raise HTTPException(422, "대조할 문장 하나만 보낼 수 있습니다.")
    if not text.strip():
        raise HTTPException(422, "대조할 문장을 입력해 주십시오.")
    if len(text) > TRY_TEXT_MAX:
        raise HTTPException(422, f"문장은 {TRY_TEXT_MAX}자까지 대조할 수 있습니다.")
    if any(ord(c) < 32 and c not in "\n\r\t" for c in text):
        raise HTTPException(422, "대조할 수 없는 글자가 들어 있습니다.")
    return field, text


def _try_grounding(run_id: str, field: str, text: str) -> dict:
    """저장된 실행의 요약 보고서에서 field 문장만 text 로 바꿔 수치 대조를 다시 한다. 파일은 읽기만 한다."""
    p = _find(run_id) if _RUN_ID.fullmatch(run_id) else None
    if p is None:
        raise HTTPException(404, "이 점검을 찾을 수 없습니다.")
    try:
        result = runstore.loads(p.read_bytes()).get("result") or {}
    except (OSError, ValueError, AttributeError):
        raise HTTPException(404, "이 점검을 찾을 수 없습니다.") from None
    brief, evidence = result.get("brief"), result.get("evidence")
    if not isinstance(brief, dict) or not isinstance(evidence, list) or not evidence:
        raise HTTPException(409, "이 점검에는 대조할 요약 보고서와 근거 자료가 저장돼 있지 않습니다.")
    original = _grounding.field_text(brief, field)
    if original is None:
        raise HTTPException(422, "이 요약 보고서에 없는 문장입니다.")
    edited = _grounding.with_field_text(brief, field, text)
    assumptions = result.get("assumptions") if isinstance(result.get("assumptions"), list) else []
    mandate = (result.get("input") or {}).get("mandate") or {}
    # 제출 때와 같은 검사, 같은 인자: tools.Investigation._ground_brief 가 부르는 함수에 저장된 근거·가정·가이드라인을 넘긴다
    with _TRY_LOCK:
        g = _grounding.check_brief_scoped(edited, evidence, assumptions, mandate)
    rows = {kind: [{k: u[k] for k in keys if k in u} for u in g.get(kind) or [] if u.get("field") == field]
            for kind, keys in (("matches", _TRY_MATCH_KEYS), ("unmatched", _TRY_MISS_KEYS))}
    return {"field": field, "pass": not rows["unmatched"], "numbers_checked": len(rows["matches"]) + len(rows["unmatched"]),
            "matches": rows["matches"], "unmatched": rows["unmatched"],
            "cited": _grounding.cited_scope(edited, evidence, assumptions).get(field, []),
            "unchanged": text == original}


@app.post("/api/runs/{run_id}/grounding/try")
async def grounding_try(run_id: str, request: Request):
    """요약 보고서의 문장 하나를 고쳐 수치 대조를 다시 해 본다(화면의 '숫자를 바꿔 직접 확인').

    본문은 {"field": 요약 보고서 필드 이름, "text": 고친 문장} 뿐이다(문장 600자, 본문 8KB 까지. 그 밖의 모양은 4xx).
    저장된 실행의 요약 보고서에서 그 문장만 바꾼 사본을, 제출 때와 같은 검사(grounding.check_brief_scoped)에 저장된 근거·가정·
    가이드라인과 함께 넘긴다. 모델도 네트워크도 부르지 않고, 파일에 쓰지 않으며, 저장된 실행은 바뀌지 않는다.
    응답: 그 문장의 숫자만. pass, numbers_checked, matches[], unmatched[](reason 포함), cited(문장이 인용한 근거), unchanged."""
    if _from_public_port(request) and not TRY_THROTTLE.allow(request.headers):
        raise HTTPException(429, "대조 요청이 많습니다. 잠시 뒤에 다시 눌러 주십시오.")
    field, text = _try_input(await _body_within(request, TRY_BODY_LIMIT))
    if run_id in ACTIVE:
        raise HTTPException(409, "점검이 진행 중입니다. 끝난 뒤 대조해 볼 수 있습니다.")
    return await asyncio.to_thread(_try_grounding, run_id, field, text)


# 새 점검 화면: 운용사 찾기(자동완성), 최근 점검한 운용사, 선정 논리 작성 도우미의 '현재 특징'(diligent/search.py)
@app.get("/api/managers/search")
def managers_search(q: str = "", limit: str = "8"):
    """후보 목록 + resolution: 목록에서 고르지 않고 이 이름으로 시작했을 때 서버가 정할 법인(diligent/resolve.py).
    resolved(최근 13F 제출 법인 하나 → candidate 를 고른 것처럼 manager_cik·manager_crd 로 보낸다) | ambiguous(candidates 가운데
    담당자가 고른다) | none(맞는 최근 13F 제출 법인 없음 → 시작하지 않는다) | pending(색인 준비 중). POST /api/runs 가 같은 규칙으로
    다시 확인한다(_name_refusal)."""
    from . import resolve

    try:
        out = manager_search.search(q, limit)
    except manager_search.SearchError as e:
        raise HTTPException(e.status, e.message) from None
    return {**out, "resolution": resolve.from_search(out)}


@app.get("/api/managers/suggestions")
def managers_suggestions():
    return manager_search.suggestions(list_runs(), _path)


@app.get("/api/managers/profile")
def managers_profile(cik: str = "", crd: str = ""):
    try:
        out = manager_search.profile(cik, crd)
    except manager_search.SearchError as e:
        raise HTTPException(e.status, e.message) from None
    return JSONResponse(out, status_code=202 if out["status"] == "pending" else 200)


# 새 점검 화면의 펀드 모드: 펀드 찾기(티커·시리즈 ID·클래스 ID는 정확히, 이름은 낱말로). SEC 투자회사 시리즈·클래스 목록에서 찾은
# 후보다(diligent/nport.py). 고른 후보의 series_id(또는 티커)를 POST /api/runs 의 fund 에 넣고 mode 를 "fund" 로 보낸다.
_FUND_FINDERS: dict[str, FundSource] = {}
FUND_KOREAN_NOTE = ("미국 SEC에 등록된 펀드·ETF만 찾을 수 있습니다. 한국에 상장된 펀드는 SEC에 N-PORT를 내지 않아 이 점검으로 볼 수 없습니다. "
                    "미국 펀드는 영문 이름이나 티커로 찾아 주십시오.")


def _fund_search_note(q: str, hits: list) -> str | None:
    """펀드 찾기 결과 위에 붙일 안내(없으면 None).
    - 한글 이름인데 맞는 펀드가 없다: 미국 SEC 등록 펀드만 찾는다고 알린다(지수 이름 '나스닥100' 등은 대표 ETF 를 찾으므로 해당 없음).
    - 티커처럼 보이는 한 낱말인데 그 티커의 펀드는 없고, 다른 펀드의 이름 가운데에만 그 글자가 있다(예: GLD → 'Defiance Daily
      Target 3X Long GLD ETF'): 그 티커의 상품은 목록에 없고 아래는 이름에 그 글자가 든 다른 펀드라고 알린다."""
    if re.search(r"[가-힣]", q):
        return None if hits else FUND_KOREAN_NOTE
    key = q.upper()
    if not hits or not re.fullmatch(r"[A-Z]{2,5}", key):
        return None
    if any(key == s.series_id or any(key in (c.class_id, c.ticker.upper()) for c in s.classes) for s in hits):
        return None
    firsts = {(re.findall(r"[A-Za-z0-9&]+", s.name) or [""])[0].upper() for s in hits}
    if key in firsts or not all(re.search(rf"\b{key}\b", s.name.upper()) for s in hits):
        return None  # 펀드 이름이 그 낱말로 시작하면 운용사·브랜드 이름으로 찾은 것이다(ARK, Akre)
    return (f"‘{key}’ 티커의 펀드는 SEC 투자회사 목록에 없습니다. 투자회사로 등록하지 않은 상품(실물 금 신탁, 개별 주식 등)은 N-PORT를 "
            f"내지 않아 이 점검으로 볼 수 없습니다. 아래는 이름에 ‘{key}’가 들어간 다른 펀드입니다.")


@app.get("/api/funds/search")
async def funds_search(q: str = "", limit: int = 8, source: str = "sec"):
    q = q.strip()
    if len(q) < 2:
        return {"query": q, "candidates": []}
    kind = "fixture" if source == "fixture" else "sec"

    ctx = nport.search_hints(q)

    def find():
        if kind not in _FUND_FINDERS:
            _FUND_FINDERS[kind] = FundSource.fixture(FUND_FIXTURE_DIR) if kind == "fixture" else FundSource()
        src = _FUND_FINDERS[kind]
        hits = src.search_fund_series(q)[:max(1, min(int(limit), 20))]
        # 티커가 같은 후보와 지수 이름으로 고른 대표 ETF 는 공개 공시 이력(건수·첫 제출일)을 붙인다(목록 한 쪽, 하루 동안 캐시)
        key = q.upper()
        lead = [s for s in hits if key == s.series_id or any(key == c.ticker.upper() or c.ticker.upper() in ctx["hints"]
                                                               for c in s.classes if c.ticker)][:4]
        return hits, {s.series_id: _filing_history(src, s.series_id) for s in lead}

    try:
        hits, history = await asyncio.to_thread(find)
    except SecAccessError as e:
        raise HTTPException(503, f"SEC 펀드 목록을 받지 못했습니다(일시적 접근 실패일 수 있음): {e}") from None

    def hint_ticker(s) -> str | None:  # 지수 이름·대안으로 고른 클래스(예: Vanguard 500 Index Fund 의 VOO)
        return next((c.ticker for c in s.classes if c.ticker and c.ticker.upper() in ctx["hints"]), None)

    def hint_of(s) -> str | None:
        t = hint_ticker(s)
        return ctx["hints"][t.upper()] if t else None

    return {"query": q, "synthetic": kind == "fixture", "source": "SEC 투자회사 시리즈·클래스 목록(이름·티커로 찾은 후보)",
            "notice": ctx["notice"] or (None if ctx["alias"] else _fund_search_note(q, hits)), "alias": ctx["alias"],
            "candidates": [{"series_id": s.series_id, "name": s.name, "registrant_name": s.registrant_name,
                            "registrant_cik": s.registrant_cik, "tickers": [c.ticker for c in s.classes if c.ticker],
                            "classes": [{"class_id": c.class_id, "name": c.name, "ticker": c.ticker} for c in s.classes],
                            "hint": hint_of(s), "hint_ticker": hint_ticker(s), "history": history.get(s.series_id)}
                           for s in hits]}


SHORT_HISTORY_FILINGS = 4  # 공개 N-PORT 공시가 이만큼 이하이면 화면에 '공시 이력이 짧음'을 알린다(최근 1년 비교가 어렵다)


def _filing_history(src: FundSource, series_id: str) -> dict | None:
    """시리즈의 공개 N-PORT 원본 공시 수와 첫·마지막 제출일(공시 목록만 읽는다, 보유 종목 원문은 받지 않는다). 못 읽으면 None."""
    try:  # 소스의 공시 목록 캐시(실행 동안 유지)를 거치지 않는다: 검색용 소스는 서버가 도는 내내 살아 있다. SEC 목록은 하루 캐시
        fs = [f for f in src.api.filings(series_id) if not f.is_amendment]
    except (SecAccessError, nport.NportInputError, OSError, ValueError):
        return None
    if not fs:
        return {"filings": 0, "short": True}
    dates = sorted(f.filing_date for f in fs)
    return {"filings": len(fs), "first_filed": dates[0], "last_filed": dates[-1], "short": len(fs) <= SHORT_HISTORY_FILINGS}


# 화면의 스크립트·스타일·글꼴(없으면 건너뜀). 모든 API 경로 뒤에 둔다.
app.mount("/assets", StaticFiles(directory=WEB / "assets", check_dir=False), name="assets")


# ---------------------------------------------------------------- 운용사 현황과 일괄 다시 점검
# 운용사별 최근 점검·변화·13F 신선도는 diligent/portfolio.py, 대기열은 diligent/batch.py. (/assets 와 경로가 겹치지 않는다)
from . import batch as _batch  # noqa: E402
from . import portfolio as _portfolio  # noqa: E402

_BATCH_QUEUES: dict[str, _batch.BatchQueue] = {}


def _batch_queue() -> _batch.BatchQueue:
    """실행 기록 폴더마다 대기열 하나(파일은 그 폴더의 _batch/queue.json). 다른 실행이 진행 중이면 시작하지 않는다."""
    key = str(RUNS.resolve())
    if key not in _BATCH_QUEUES:
        _BATCH_QUEUES[key] = _batch.BatchQueue(
            RUNS / "_batch" / "queue.json",
            _batch.make_runner(active=ACTIVE, runs_dir=lambda: RUNS, demo_dir=lambda: DEMO_RUNS, fixture_dir=FIXTURE_DIR,
                               fund_fixture_dir=FUND_FIXTURE_DIR),
            is_busy=lambda: len(ACTIVE) > 0 or len(ACTIVE) >= int(os.environ.get("DILIGENT_MAX_ACTIVE_RUNS", "1")),
            poll_s=float(os.environ.get("DILIGENT_BATCH_POLL_S", "2")))
    return _BATCH_QUEUES[key]


def _from_public_port(request: Request) -> bool:
    port = int(os.environ.get("DILIGENT_PUBLIC_PORT", "0") or 0)
    srv = request.scope.get("server")
    return bool(port and srv and srv[1] == port)


def _batch_policy(request: Request) -> dict:
    """이 요청으로 일괄 점검을 시작·취소할 수 있는지. 공개용 포트에서는 DILIGENT_ALLOW_PUBLIC_BATCH=1 일 때만."""
    allowed = not _from_public_port(request) or os.environ.get("DILIGENT_ALLOW_PUBLIC_BATCH") == "1"
    return {"allowed": allowed, "reason": None if allowed else _batch.PUBLIC_REFUSAL,
            "assumptions": _batch.confirmed_supported()}


def _batch_state(request: Request) -> dict:
    jobs = _batch_queue().jobs()
    waiting = None  # 대기 중인 점검이 다른 실행 때문에 시작을 기다리는 중이면 그 실행
    if ACTIVE and any(j["status"] == "queued" for j in jobs) and not any(j["status"] == "running" for j in jobs):
        rid, rec = next(iter(dict(ACTIVE).items()))
        waiting = {"run_id": rid, "manager": getattr(rec, "meta", {}).get("manager")}
        if getattr(rec, "meta", {}).get("private"):  # 올린 파일로 하는 점검: 실행 번호와 이름을 다른 화면에 내보이지 않는다
            waiting = {"run_id": None, "manager": None}
    return {"jobs": [_batch.public_job(j) for j in jobs], "waiting_for": waiting, "batch": _batch_policy(request)}


@app.get("/api/portfolio")
def portfolio(request: Request):
    """운용사별 한 줄(최근 점검, 지난 점검 대비 변화, 저장해 둔 13F 신선도). EDGAR 를 부르지 않는다."""
    data = _portfolio.build_portfolio((RUNS, DEMO_RUNS), active=_listed_active())
    data["batch"] = _batch_policy(request)
    return data


@app.get("/api/portfolio/freshness")
async def portfolio_freshness(cik: int | None = None, synthetic: bool = False, series: str | None = None):
    """한 운용사의 13F 신선도(EDGAR 최신 공시 목록, 한 시간 저장). 이 서버에서 점검한 운용사만 묻는다.
    series(시리즈 ID)를 주면 펀드의 N-PORT 공개 공시 신선도(다음 공개 예정일은 회계 분기말 + 60일 규칙)."""
    if series is not None:
        if not re.fullmatch(r"S\d{9}", series):
            raise HTTPException(400, "시리즈 ID는 S로 시작하는 10자리입니다(예: S000042977).")
        row = await asyncio.to_thread(_portfolio.find_row, (RUNS, DEMO_RUNS), series_id=series, synthetic=synthetic)
        if row is None:
            raise HTTPException(404, "이 서버에서 점검한 펀드가 아닙니다.")
        return await _portfolio.fund_freshness(series, synthetic, row["latest"]["period_new"], fixture_dir=FUND_FIXTURE_DIR)
    if cik is None:
        raise HTTPException(400, "운용사 CIK 또는 펀드 시리즈 ID가 필요합니다.")
    row = await asyncio.to_thread(_portfolio.find_row, (RUNS, DEMO_RUNS), cik=cik, synthetic=synthetic)
    if row is None:
        raise HTTPException(404, "이 서버에서 점검한 운용사가 아닙니다.")
    return await _portfolio.freshness(cik, synthetic, row["latest"]["period_new"], fixture_dir=FIXTURE_DIR)


class BatchRequest(BaseModel):
    managers: list[str] = Field(default_factory=list, max_length=200)  # 운용사 현황의 key
    # 공시가 바뀌지 않은 곳도 다시 점검한다(로컬 주소에서만). 기본은 '변경 없음 · 지난 점검 유지'로 두고 모델을 부르지 않는다
    force: bool = False


@app.get("/api/portfolio/reviews")
async def portfolio_reviews(request: Request):
    await _resume_batch_queue()  # 대기 중인 점검이 남아 있는데 돌리는 작업이 없으면 이어서 돌린다
    return _batch_state(request)


@app.post("/api/portfolio/reviews")
async def portfolio_reviews_start(req: BatchRequest, request: Request):
    """고른 운용사마다 최근 점검의 입력(선정 논리·가이드라인·가정)으로 다시 점검을 대기열에 넣는다."""
    policy = _batch_policy(request)
    if not policy["allowed"]:
        raise HTTPException(403, policy["reason"])
    if req.force and _from_public_port(request):
        raise HTTPException(403, FORCE_REFUSAL)
    keys = list(dict.fromkeys(k for k in req.managers if k))
    if not keys:
        raise HTTPException(400, "다시 점검할 운용사를 하나 이상 고르십시오.")
    rows = {r["key"]: r for r in await asyncio.to_thread(_portfolio.build_rows, (RUNS, DEMO_RUNS))}
    seeds = [_batch.job_seed(rows[k], force=req.force) for k in keys if k in rows]
    missing = [{"key": k, "manager": None, "reason": "이 서버에서 점검한 운용사를 찾지 못했습니다."} for k in keys if k not in rows]
    created, duplicates = _batch_queue().enqueue(seeds)
    return {"created": [_batch.public_job(j) for j in created], "skipped": missing + duplicates, **_batch_state(request)}


@app.delete("/api/portfolio/reviews")
async def portfolio_reviews_cancel(request: Request, id: str | None = None):  # noqa: A002
    """대기 중인 점검 취소(id 가 없으면 대기 중인 것 전부). 진행 중인 점검은 취소하지 않는다."""
    policy = _batch_policy(request)
    if not policy["allowed"]:
        raise HTTPException(403, policy["reason"])
    return {"cancelled": _batch_queue().cancel(id), **_batch_state(request)}


async def _resume_batch_queue():
    """서버가 다시 켜지면: 진행 중이던 점검은 '중단됨'(대기열을 만들 때), 대기 중인 점검은 이어서 돌린다."""
    q = _batch_queue()
    if any(j.get("status") == "queued" for j in q.jobs()):
        q.ensure_worker()


app.router.on_startup.append(_resume_batch_queue)


# ---------------------------------------------------------------- 내려받기: 점검 메모(Word)와 표(Excel)
def _export(run_id: str, kind: str, request: Request):
    """저장된 실행을 문서로 내보낸다(diligent/report.py). 진행 중이면 409, 없는 실행은 404.
    파일 이름은 한국어(RFC 5987 filename*)와 ASCII 대체 이름을 함께 준다. 캐시 금지는 OriginGate 가 붙인다."""
    from fastapi.responses import Response

    from . import report

    if run_id in ACTIVE:
        raise HTTPException(409, "점검이 진행 중입니다. 끝난 뒤 내려받을 수 있습니다.")
    doc = json.loads(_path(run_id).read_text(encoding="utf-8"))
    public, visitor = _review_scope(request)
    if public and visitor:  # 공개 주소: 이 방문자가 저장한 검토를 문서에 싣는다(다른 방문자의 검토는 싣지 않는다)
        visitor_reviews.overlay(doc, visitor_reviews.load(RUNS, run_id, visitor))
    body, name, fallback, media = report.export(doc, kind)
    return Response(body, media_type=media, headers={"Content-Disposition": report.content_disposition(name, fallback)})


@app.get("/api/runs/{run_id}/export.docx")
def export_docx(run_id: str, request: Request):
    return _export(run_id, "docx", request)


@app.get("/api/runs/{run_id}/export.xlsx")
def export_xlsx(run_id: str, request: Request):
    return _export(run_id, "xlsx", request)
