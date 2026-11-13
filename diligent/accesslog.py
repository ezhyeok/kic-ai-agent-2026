"""공개 주소 접속 기록: 언제 누가(가린 방문자 번호) 어떤 API 를 불렀고 어떤 화면을 열었는지, 화면에서 난 오류를 파일에 남긴다.

공개 사이트(https://diligent-ai.vercel.app)의 요청은 Vercel → Tailscale Funnel → 이 서버의 공개용 포트(DILIGENT_PUBLIC_PORT)로 온다.
uvicorn 의 접속 로그에는 주소가 모두 127.0.0.1(Funnel)로 찍혀 방문자를 가릴 수 없어서, 공개용 포트로 온 요청을 따로 적는다.

- 파일: <DILIGENT_ACCESS_LOG_DIR, 기본 runs/logs/access>/YYYY-MM-DD.jsonl. 한 줄에 한 건, 날짜는 한국 시간. runs/ 는 저장소에 올리지 않는다.
- 요청 기록(kind=http): 방법·경로·질의(접근 코드처럼 쓰이는 값은 가린다)·상태·걸린 시간(ms)·보낸 바이트·실행 번호.
- 화면 기록(kind=view|error): 화면이 POST /api/visit 로 보낸다(web/assets/js/telemetry.js). 연 화면 주소(#/…)·창 크기·화면 오류 문장.
- 방문자: IP 원문은 적지 않는다. HMAC-SHA256(소금, IP)의 앞 12자(v)만 적는다. 소금은 기록 폴더의 .salt(권한 600)에 두어 날이 바뀌어도
  같은 방문자는 같은 번호가 된다. 나라·도시는 Vercel 이 붙인 머리글(x-vercel-ip-country, x-vercel-ip-city)이 있으면 적는다.
- 브라우저: User-Agent 에서 기기(mobile·tablet·desktop·bot)·브라우저·운영체제를 가리고 원문은 앞 160자만 둔다.
- 시험 접속: User-Agent 에 DiliGentQA 가 있거나 머리글 x-dg-test 가 있으면 test=true. 집계(scripts/access_report.py)는 기본으로 뺀다.
- 기록에 실패해도 응답에는 영향이 없다(경고 로그만 남긴다).
- DILIGENT_ACCESS_LOG_ALL=1 이면 로컬 포트로 온 요청도 적는다(개발·시험용). DILIGENT_ACCESS_LOG=0 이면 아무것도 적지 않는다.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Mapping
from urllib.parse import parse_qsl, unquote, urlencode

from .public_limits import client_ip

log = logging.getLogger("diligent.accesslog")

KST = timezone(timedelta(hours=9))
VISIT_PATH = "/api/visit"
TEST_TOKEN = "DiliGentQA"
TEST_HEADER = "x-dg-test"
HIDDEN = "<hidden>"
SECRET_PARAMS = frozenset({"k", "code", "access", "access_code", "token"})  # 질의에 이 이름이 오면 값을 가린다
CLIENT_EVENTS_PER_DAY = 20000  # 화면 기록의 하루 상한(넘치면 버린다). 접근 코드가 있어야 닿는 경로라 넉넉히 둔다
_RUN_PATH = re.compile(r"^/api/runs/([A-Za-z0-9_-]+)")
_SID = re.compile(r"[A-Za-z0-9_-]{1,32}")


def enabled() -> bool:
    return os.environ.get("DILIGENT_ACCESS_LOG", "1") != "0"


def should_log(scope) -> bool:
    """공개용 포트로 온 요청인지(OriginGate 와 같은 판단: 헤더가 아니라 연결을 받은 소켓 주소로 본다). DILIGENT_ACCESS_LOG_ALL=1 이면 모두."""
    if not enabled():
        return False
    if os.environ.get("DILIGENT_ACCESS_LOG_ALL") == "1":
        return True
    port = int(os.environ.get("DILIGENT_PUBLIC_PORT", "0") or 0)
    server = scope.get("server")
    return bool(port and server and server[1] == port)


def headers_of(scope) -> dict[str, str]:
    """ASGI 머리글 → 소문자 이름의 dict(같은 이름이 여러 번 오면 쉼표로 잇는다)."""
    out: dict[str, str] = {}
    for name, value in scope.get("headers") or []:
        key, val = name.decode("latin-1").lower(), value.decode("latin-1")
        out[key] = f"{out[key]}, {val}" if key in out else val
    return out


def clean_query(raw: str, limit: int = 200) -> str:
    """질의 문자열에서 접근 코드처럼 쓰이는 값(k, code, access …)을 가리고 길이를 자른다."""
    if not raw:
        return ""
    pairs = [(k, HIDDEN if k.lower() in SECRET_PARAMS else v) for k, v in parse_qsl(raw, keep_blank_values=True)]
    return urlencode(pairs, safe="<>/,:")[:limit]


def clean_route(raw, limit: int = 200) -> str:
    """화면 주소(#/runs/…). 해시 앞부분(경로·질의)은 버리고, 해시 안의 질의도 가린다."""
    text = str(raw or "")
    if "#" in text:
        text = text[text.index("#"):]
    if "?" in text:
        head, _, query = text.partition("?")
        text = f"{head}?{clean_query(query)}" if query else head
    return _one_line(text, limit)


def _one_line(value, limit: int) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


_BOT = re.compile(r"bot\b|crawler|spider|slurp|curl/|wget/|python-|httpx|aiohttp|go-http|java/|okhttp|headless|"
                  r"facebookexternalhit|kakaotalk-scrap|slackbot|twitterbot|discordbot|telegrambot|preview|lighthouse", re.I)
_BROWSERS = (("KakaoTalk", r"KAKAOTALK"), ("Naver", r"NAVER\(|NaverApp|; NAVER"), ("Whale", r"Whale/"),
             ("Samsung", r"SamsungBrowser/"), ("Edge", r"Edg(?:e|A|iOS)?/"), ("Opera", r"OPR/|Opera"),
             ("Firefox", r"Firefox/|FxiOS/"), ("Chrome", r"Chrome/|CriOS/"), ("Safari", r"Safari/"))
_SYSTEMS = (("iOS", r"iPhone|iPad|iPod"), ("Android", r"Android"), ("Windows", r"Windows"),
            ("macOS", r"Mac OS X|Macintosh"), ("ChromeOS", r"CrOS"), ("Linux", r"Linux"))


def describe_agent(ua: str) -> dict:
    """User-Agent → {dev, br, os}. 모르면 'other'."""
    ua = ua or ""
    br = next((name for name, pat in _BROWSERS if re.search(pat, ua)), "other")
    system = next((name for name, pat in _SYSTEMS if re.search(pat, ua)), "other")
    if not ua or _BOT.search(ua):
        dev = "bot"
    elif re.search(r"iPad|Tablet", ua) or (system == "Android" and "Mobile" not in ua):
        dev = "tablet"
    elif re.search(r"Mobi|iPhone|iPod|Android", ua):
        dev = "mobile"
    else:
        dev = "desktop"
    return {"dev": dev, "br": br, "os": system}


class AccessLog:
    """날짜별 JSONL 파일에 한 줄씩 적는다. 여러 스레드에서 불러도 된다."""

    def __init__(self, directory: Path | str | None = None):
        self._fixed = Path(directory) if directory else None
        self._lock = threading.Lock()
        self._salt: tuple[Path, bytes] | None = None
        self._client_day: str | None = None
        self._client_count = 0

    @property
    def directory(self) -> Path:
        return self._fixed or Path(os.environ.get("DILIGENT_ACCESS_LOG_DIR") or "runs/logs/access")

    def _salt_bytes(self) -> bytes:
        d = self.directory
        if self._salt and self._salt[0] == d:
            return self._salt[1]
        path = d / ".salt"
        data = b""
        try:
            d.mkdir(parents=True, exist_ok=True)
            try:
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                data = path.read_bytes()
            else:
                data = secrets.token_bytes(32)
                with os.fdopen(fd, "wb") as f:
                    f.write(data)
        except OSError as e:
            log.warning("방문자 번호 소금을 파일에 두지 못함(이번 프로세스만 쓴다): %s", e)
        if len(data) < 16:
            data = secrets.token_bytes(32)
        self._salt = (d, data)
        return data

    def visitor(self, ip: str | None) -> str | None:
        if not ip:
            return None
        return hmac.new(self._salt_bytes(), ip.encode(), hashlib.sha256).hexdigest()[:12]

    def who(self, headers: Mapping[str, str]) -> dict:
        """방문자 칸: v(가린 번호), ip_src, cc·city(있으면), dev·br·os, ua(앞 160자), test."""
        ip, source = client_ip(headers)
        ua = headers.get("user-agent", "")
        rec = {"v": self.visitor(ip), "ip_src": source}
        country = headers.get("x-vercel-ip-country")
        if country:
            rec["cc"] = _one_line(country, 8)
        city = headers.get("x-vercel-ip-city")
        if city:
            rec["city"] = _one_line(unquote(city), 60)
        rec.update(describe_agent(ua))
        rec["ua"] = _one_line(ua, 160)
        rec["test"] = TEST_TOKEN in ua or bool(headers.get(TEST_HEADER))
        return rec

    def write(self, record: dict) -> None:
        now = datetime.now(KST)
        line = json.dumps({"ts": now.isoformat(timespec="seconds"), **record}, ensure_ascii=False, separators=(",", ":"))
        try:
            with self._lock:
                d = self.directory
                d.mkdir(parents=True, exist_ok=True)
                with open(d / f"{now:%Y-%m-%d}.jsonl", "a", encoding="utf-8") as f:
                    f.write(line + "\n")
        except OSError as e:
            log.warning("접속 기록을 쓰지 못함: %s", e)

    def _take_client_slot(self) -> bool:
        day = datetime.now(KST).strftime("%Y-%m-%d")
        with self._lock:
            if day != self._client_day:
                self._client_day, self._client_count = day, 0
            if self._client_count >= CLIENT_EVENTS_PER_DAY:
                return False
            self._client_count += 1
            return True

    def request(self, scope, status: int | None, ms: int, sent: int, error: str | None = None) -> None:
        headers = headers_of(scope)
        path = scope.get("path", "")
        rec = {"kind": "http", "m": scope.get("method", ""), "p": path[:200],
               "q": clean_query(scope.get("query_string", b"").decode("latin-1")),
               "s": status, "ms": ms, "b": sent}
        m = _RUN_PATH.match(path)
        if m:
            rec["run"] = m.group(1)
        if error:
            rec["err"] = error[:120]
        rec.update(self.who(headers))
        self.write(rec)

    def client_event(self, data, headers: Mapping[str, str]) -> bool:
        """화면이 보낸 기록 한 건을 다듬어 적는다. 모르는 종류이거나 하루 상한을 넘으면 버리고 False."""
        if not isinstance(data, dict) or data.get("kind") not in ("view", "error"):
            return False
        if not self._take_client_slot():
            return False
        rec: dict = {"kind": data["kind"]}
        sid = str(data.get("sid") or "")
        if _SID.fullmatch(sid):
            rec["sid"] = sid
        rec["route"] = clean_route(data.get("route"))
        for key in ("w", "h", "ms", "line", "col", "status", "n"):
            v = data.get(key)
            if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v:
                rec[key] = max(-1, min(int(v), 10**9))
        for key, limit in (("message", 300), ("source", 80), ("where", 40), ("ref", 120)):
            if data.get(key):
                rec[key] = _one_line(data[key], limit)
        rec.update(self.who(headers))
        self.write(rec)
        return True


RECORDER = AccessLog()


class AccessLogMiddleware:
    """공개용 포트로 온 HTTP 요청을 끝날 때 한 줄씩 적는다. 다른 미들웨어(비밀 헤더·접근 코드 검사)보다 바깥에 두어 403·401 도 적는다.
    화면 기록(POST /api/visit)은 그 처리 함수가 더 자세히 적으므로, 정상(204)으로 끝난 것은 여기서 다시 적지 않는다."""

    def __init__(self, app, recorder: AccessLog | None = None):
        self.app = app
        self.recorder = recorder

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not should_log(scope):
            await self.app(scope, receive, send)
            return
        recorder = self.recorder or RECORDER
        t0 = time.monotonic()
        state = {"status": None, "sent": 0}

        async def capture(message):
            if message["type"] == "http.response.start":
                state["status"] = message["status"]
            elif message["type"] == "http.response.body":
                state["sent"] += len(message.get("body") or b"")
            await send(message)

        error = None
        try:
            await self.app(scope, receive, capture)
        except Exception as e:  # 바깥(ServerErrorMiddleware)이 500 으로 바꾼다. 기록만 하고 그대로 올려 보낸다
            error = type(e).__name__
            raise
        finally:
            status = state["status"] if state["status"] is not None else (500 if error else None)
            if not (scope.get("path") == VISIT_PATH and status == 204):
                try:
                    recorder.request(scope, status, int((time.monotonic() - t0) * 1000), state["sent"], error)
                except Exception as e:  # noqa: BLE001 - 기록 실패가 응답을 바꾸지 않게
                    log.warning("접속 기록 실패: %s", e)
