"""실행 기록 저장소와 응답 전달: 실행 목록 색인, 미리 압축해 둔 실행 응답, 응답 압축(br·gzip), 캐시 머리글.

공개 사이트는 Vercel → Tailscale Funnel → 이 서버를 거친다. 그 길은 요청 하나에 1초 안팎이 들고 대역이 좁아서(초당 수십~수백 KB)
보내는 바이트와 왕복 수가 화면 속도를 정한다. 그래서
- 응답은 이 서버에서 압축한다(CompressMiddleware: 요청의 Accept-Encoding 에 있으면 br, 없으면 gzip). Vercel 은 브라우저의
  Accept-Encoding 을 그대로 넘긴다. 실행 기록 스트림(text/event-stream)은 압축하지도 모아 두지도 않는다.
- 끝난 실행의 응답(GET /api/runs/{id}, ?parts=summary 와 그 부분, /evidence/{eid}, 끝난 실행의 /events)은 파일이 바뀌지 않으면
  같으므로 한 번 만들어 압축해 두고 그대로 보낸다(메모리, serve.py 가 켜면 디스크에도).
- 실행 목록(GET /api/runs)은 파일마다 목록 한 줄을 색인에 두고 수정 시각·크기가 바뀐 파일만 다시 읽는다(serve.py 가 켜면 디스크에 둔다).
- 판: rev = 파일 바이트의 sha256 앞 16자리(diligent/snapshot.file_rev 와 같은 값, 정적 사본과 견줄 때). v = 응답의 판(rev, 지난 점검
  링크를 지금 열 수 있는지, 응답을 만드는 코드의 지문). 캐시 열쇠와 ETag 는 v 다.
- 캐시 머리글: 끝난 실행을 ?v=<지금 v> 로 부르면 브라우저가 하루 동안 다시 묻지 않는다(private, max-age=86400, immutable). v 없이
  부르면 매번 확인한다(private, no-cache): 담당자 검토 저장(POST /review)이 같은 파일을 고치므로 하루 동안 붙들면 저장한 검토가 다시
  열 때 보이지 않는다. private 이므로 Vercel CDN 은 저장하지 않는다(접근 코드로 막은 응답이다). 진행 중인 실행과 목록은 no-store.
"""

from __future__ import annotations

import gzip
import hashlib
import inspect
import json
import logging
import os
import queue
import stat
import sys
import threading
import zlib
from collections import OrderedDict
from collections.abc import Callable, Iterable
from pathlib import Path

import anyio.to_thread
from starlette.responses import Response

try:  # 있으면 쓴다(지금은 설치하지 않았다: 캐시가 있으면 JSON 을 읽고 쓰는 일이 드물어 넣을 만큼 이득이 없다)
    import orjson  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - 설치 여부에 따른다
    orjson = None
try:
    import brotli  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    try:
        import brotlicffi as brotli  # type: ignore[import-not-found,no-redef]
    except ImportError:
        brotli = None

log = logging.getLogger("diligent.runstore")

BR_FAST, BR_BEST = 5, 11  # 그때그때 압축(수 ms)과 미리 압축(실행 문서 하나에 0.3초 안팎, 뒤에서 한 번)
GZIP_FAST, GZIP_BEST = 6, 9
MIN_SIZE = 512  # 이보다 작은 응답은 압축하지 않는다
THREAD_MIN = 128 * 1024  # 이보다 큰 본문은 이벤트 루프 밖에서 압축한다
CACHE_VERSIONED = "private, max-age=86400, immutable"  # ?v= 가 지금 판과 같을 때
CACHE_REVALIDATE = "private, no-cache"  # v 없이(또는 지난 v 로) 부른 끝난 실행
# 응답 종류: full(GET /api/runs/{id} 그대로), summary(첫 화면용 가벼운 문서, snapshot.split), part/events·part/evidence(그 부분),
# evidence/<eid>(근거 한 건), events(끝난 실행의 기록 스트림 본문). 디스크에는 앞의 넷만 둔다.
PERSISTED = ("full", "summary", "part/events", "part/evidence")
INDEX_FILE = "runs-index.v1.json"
INDEX_VERSION = 1
_COMPRESSIBLE = {"application/json", "application/javascript", "application/xml", "image/svg+xml"}


# ---------------------------------------------------------------- JSON
def loads(data: bytes):
    return orjson.loads(data) if orjson is not None else json.loads(data)


def dumps(obj) -> bytes:
    """FastAPI JSONResponse 와 같은 모양: UTF-8 그대로, 빈칸 없음, NaN 불가(브라우저가 읽지 못하는 JSON 을 내보내지 않게)."""
    if orjson is not None:
        return orjson.dumps(obj)
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")


def file_rev(data: bytes) -> str:
    """저장된 실행 파일의 판(snapshot.file_rev 와 같은 값: 파일 바이트의 sha256 앞 16자리)."""
    return hashlib.sha256(data).hexdigest()[:16]


def sse_text(events: list) -> str:
    """끝난 실행의 기록 스트림 본문: 이벤트마다 번호를 붙이고 끝 표시로 마친다(진행 중 스트림과 같은 글, server.stream)."""
    lines = [f"id: {i}\ndata: {json.dumps(e, ensure_ascii=False, default=str)}\n\n" for i, e in enumerate(events)]
    return "".join(lines) + "event: end\ndata: {}\n\n"


# ---------------------------------------------------------------- 압축
def negotiate(accept: str | None) -> str | None:
    """Accept-Encoding → 'br' | 'gzip' | None(압축하지 않음). q 값을 따르고 같으면 br. brotli 가 설치돼 있지 않으면 gzip 만."""
    if not accept:
        return None
    qs: dict[str, float] = {}
    for part in accept.split(","):
        token, _, params = part.partition(";")
        token = token.strip().lower()
        if not token:
            continue
        q = 1.0
        for p in params.split(";"):
            k, _, val = p.partition("=")
            if k.strip().lower() == "q":
                try:
                    q = float(val.strip())
                except ValueError:
                    q = 0.0
        token = "gzip" if token == "x-gzip" else token
        qs[token] = max(q, qs.get(token, q))
    star = qs.get("*", 0.0)
    best, best_q = None, 0.0
    for enc in (("br",) if brotli is not None else ()) + ("gzip",):
        q = qs.get(enc, star)
        if q > best_q:
            best, best_q = enc, q
    return best


def compress(data: bytes, enc: str, *, best: bool = False) -> bytes:
    if enc == "br":
        return brotli.compress(data, quality=BR_BEST if best else BR_FAST)
    if enc == "gzip":
        return gzip.compress(data, compresslevel=GZIP_BEST if best else GZIP_FAST, mtime=0)
    raise ValueError(enc)


def decompress(data: bytes, enc: str) -> bytes:
    if enc == "br":
        return brotli.decompress(data)
    if enc == "gzip":
        return gzip.decompress(data)
    raise ValueError(enc)


def compressible(content_type: str) -> bool:
    mt = content_type.partition(";")[0].strip().lower()
    if mt == "text/event-stream":  # 실시간 스트림은 압축하지 않는다(압축기가 모아 두면 화면에 늦게 닿는다)
        return False
    return mt.startswith("text/") or mt in _COMPRESSIBLE or mt.endswith("+json")


class _StreamCompressor:
    """여러 조각으로 오는 본문(정적 파일 등)을 조각마다 압축해 바로 내보낸다."""

    def __init__(self, enc: str):
        self.enc = enc
        if enc == "br":
            self._c = brotli.Compressor(quality=BR_FAST)
            self._feed = getattr(self._c, "process", None) or self._c.compress  # brotli: process, brotlicffi: compress
        else:
            self._c = zlib.compressobj(GZIP_FAST, zlib.DEFLATED, 16 + zlib.MAX_WBITS)

    def chunk(self, data: bytes, final: bool) -> bytes:
        if self.enc == "br":
            out = self._feed(data) if data else b""
            return out + (self._c.finish() if final else self._c.flush())
        out = self._c.compress(data)
        return out + (self._c.flush() if final else self._c.flush(zlib.Z_SYNC_FLUSH))


def _header(headers: list, name: bytes) -> bytes | None:
    return next((v for k, v in headers if k.lower() == name), None)


def _set_header(headers: list, name: bytes, value: bytes | None) -> list:
    out = [(k, v) for k, v in headers if k.lower() != name]
    return out + [(name, value)] if value is not None else out


def _encoded(headers: list, enc: str) -> list:
    """압축해 보내는 응답의 머리글: Content-Encoding 을 달고, 강한 ETag(정적 파일)는 약한 것으로 바꾼다(인코딩마다 바이트가 다르다.
    nginx 와 같은 처리. Starlette 의 304 판단은 W/ 를 떼고 견주므로 다시 확인은 그대로 된다)."""
    etag = _header(headers, b"etag")
    if etag is not None and not etag.startswith(b"W/"):
        headers = _set_header(headers, b"etag", b"W/" + etag)
    return _set_header(headers, b"content-encoding", enc.encode())


def _with_vary(headers: list) -> list:
    vary = _header(headers, b"vary")
    if vary is None:
        return headers + [(b"vary", b"Accept-Encoding")]
    low = vary.lower()
    if b"accept-encoding" in low or b"*" in low:
        return headers
    return _set_header(headers, b"vary", vary + b", Accept-Encoding")


async def _maybe_thread(fn, *args):
    if sum(len(a) for a in args if isinstance(a, (bytes, bytearray))) >= THREAD_MIN:
        return await anyio.to_thread.run_sync(fn, *args)
    return fn(*args)


class CompressMiddleware:
    """JSON·글 응답을 요청의 Accept-Encoding 에 맞춰 압축한다(br, 없으면 gzip). 경로가 이미 압축해 둔 응답(Content-Encoding 이
    있음), text/event-stream(실행 기록 스트림), 압축된 파일(docx·xlsx 등), 작은 응답, HEAD 는 그대로 보낸다. 스트림은 시작 머리글과
    조각을 받는 대로 넘긴다(모아 두지 않는다)."""

    def __init__(self, app, minimum_size: int = MIN_SIZE):
        self.app = app
        self.minimum_size = minimum_size

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("method") == "HEAD":
            await self.app(scope, receive, send)
            return
        accept = ",".join(v.decode("latin-1") for k, v in scope.get("headers") or [] if k == b"accept-encoding")
        await self.app(scope, receive, _Responder(send, negotiate(accept), self.minimum_size))


class _Responder:
    def __init__(self, send, enc: str | None, minimum_size: int):
        self.send, self.enc, self.minimum_size = send, enc, minimum_size
        self.start: dict | None = None  # 압축 여부를 첫 본문까지 보고 정하려고 미뤄 둔 시작 메시지
        self.mode = "pass"  # pass: 그대로 / hold: 시작을 미뤄 둠 / stream: 조각마다 압축
        self.stream: _StreamCompressor | None = None

    @staticmethod
    def _eligible(status: int, headers: list) -> bool:
        if status < 200 or status in (204, 206, 304):
            return False
        if _header(headers, b"content-encoding") is not None:
            return False
        if not compressible((_header(headers, b"content-type") or b"").decode("latin-1")):
            return False
        return b"no-transform" not in (_header(headers, b"cache-control") or b"").lower()

    async def __call__(self, message):
        kind = message["type"]
        if kind == "http.response.start":
            headers = list(message.get("headers") or [])
            if not self._eligible(message["status"], headers):
                await self.send(message)
                return
            message = {**message, "headers": _with_vary(headers)}
            if self.enc is None:
                await self.send(message)
                return
            self.start, self.mode = message, "hold"
            return
        if self.mode == "pass":
            await self.send(message)
            return
        if kind != "http.response.body":  # pathsend·trailers 등: 미뤄 둔 시작을 그대로 보내고 넘긴다
            if self.mode == "hold":
                await self.send(self.start)
                self.mode = "pass"
            await self.send(message)
            return
        body, more = message.get("body", b""), message.get("more_body", False)
        if self.mode == "hold":
            headers = self.start["headers"]
            if not more:
                self.mode = "pass"
                if len(body) < self.minimum_size:
                    await self.send(self.start)
                    await self.send(message)
                    return
                data = await _maybe_thread(compress, body, self.enc)
                headers = _encoded(headers, self.enc)
                length = None if self.start.get("trailers") else str(len(data)).encode()
                await self.send({**self.start, "headers": _set_header(headers, b"content-length", length)})
                await self.send({**message, "body": data})
                return
            self.stream, self.mode = _StreamCompressor(self.enc), "stream"
            await self.send({**self.start, "headers": _encoded(_set_header(headers, b"content-length", None), self.enc)})
        data = await _maybe_thread(self.stream.chunk, body, not more)
        await self.send({**message, "body": data, "more_body": more})


# ---------------------------------------------------------------- 실행 기록 저장소
def fingerprint(*parts) -> str:
    """응답을 만드는 코드의 지문(소스 해시). 코드가 바뀌면 판(v)이 바뀌어 저장해 둔 응답·색인을 쓰지 않는다."""
    h = hashlib.blake2b(digest_size=8)
    for p in parts:
        try:
            src = p if isinstance(p, str) else inspect.getsource(p)
        except (OSError, TypeError):
            src = getattr(p, "__qualname__", repr(p))
        h.update(src.encode("utf-8", "surrogatepass"))
        h.update(b"\0")
    return h.hexdigest()


def _digest(text: str, size: int = 8) -> str:
    return hashlib.blake2b(text.encode("utf-8", "surrogatepass"), digest_size=size).hexdigest()


def _abs(path: Path) -> Path:
    p = Path(path)
    return p.parent.resolve() / p.name


def _size(ent: dict) -> int:
    return sum(len(v) for v in ent.values() if isinstance(v, (bytes, bytearray)))


def _etag_matches(if_none_match: str | None, v: str) -> bool:
    if not if_none_match:
        return False
    for tag in if_none_match.split(","):
        tag = tag.strip()
        if tag == "*" or tag.removeprefix("W/").strip('"') == v:
            return True
    return False


class NotFound(LookupError):
    """이 실행에 없는 근거·부분(경로가 404 로 바꾼다)."""


class _Ver:
    __slots__ = ("path", "st", "v", "rev", "prev", "avail")

    def __init__(self, path, st, v, rev, prev, avail):
        self.path, self.st, self.v, self.rev, self.prev, self.avail = path, st, v, rev, prev, avail


class RunStore:
    """실행 기록 폴더의 색인과 응답 캐시.

    list_item(doc, demo) → 목록 한 줄(server._list_item), transform(doc, exists) → 내줄 문서(예전 형식 채우기·지난 점검 링크),
    exists(run_id) → 그 실행을 지금 열 수 있는지(server._run_exists), split(doc, run_id, rev) → (가벼운 문서, {부분: 본문})
    (snapshot.split). code: 응답 모양을 정하는 그 밖의 코드(지문에 넣는다). 운영·개발 서버가 같은 폴더를 함께 읽을 수 있다: 디스크
    캐시는 원자적으로 바꿔 쓰고, 쓸 때마다 수정 시각·크기로 맞는지 확인한다."""

    def __init__(self, *, list_item: Callable, transform: Callable, exists: Callable, split: Callable | None = None,
                 code: Iterable = ()):
        self._list_item, self._transform, self._exists, self._split = list_item, transform, exists, split
        self.code_fp = fingerprint(sys.modules[__name__], *code)
        self._lock = threading.RLock()
        self._index: dict[str, tuple[int, int, dict | None]] = {}  # 파일 → (수정 시각 ns, 크기, 색인 항목 | None)
        self._dirty = False
        self._mem: OrderedDict[tuple, dict] = OrderedDict()  # (파일, 응답 종류, v) → {"br", "br_best", "gzip", "raw"}
        self._latest: dict[tuple, str] = {}  # (파일, 응답 종류) → 메모리에 둔 v(지난 판은 바로 버린다)
        self._mem_bytes = 0
        self.max_bytes = 64 << 20
        self.cache_dir: Path | None = None
        self._jobs: queue.Queue | None = None
        self.stats = {"index_parsed": 0, "built": 0, "disk_hits": 0}

    # ------------------------------------------------------------ 설정(serve.py)
    def enable_persistence(self, cache_dir: Path) -> None:
        """색인과 미리 압축한 응답을 디스크에도 둔다(다시 켠 뒤 첫 요청부터 빠르게). 저장된 색인을 읽어 둔다."""
        self.cache_dir = Path(cache_dir)
        try:
            data = loads((self.cache_dir / INDEX_FILE).read_bytes())
            if data.get("version") == INDEX_VERSION and data.get("code") == self.code_fp:
                with self._lock:
                    for k, (m, s, e) in data["entries"].items():
                        self._index.setdefault(k, (int(m), int(s), e))
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            pass

    def start_background(self) -> None:
        """뒤에서 도는 작업자(가장 작게 다시 압축, 미리 데우기). 작업자가 없으면 처음부터 가장 작게 압축한다."""
        with self._lock:
            if self._jobs is not None:
                return
            self._jobs = queue.Queue()
        threading.Thread(target=self._work, name="runstore", daemon=True).start()

    def submit(self, fn: Callable) -> None:
        if self._jobs is None:
            fn()
        else:
            self._jobs.put(fn)

    def _work(self) -> None:
        while True:
            job = self._jobs.get()
            try:
                job()
            except Exception:  # noqa: BLE001 - 뒤에서 하는 일은 서버를 멈추지 않는다
                log.exception("실행 기록 캐시 작업 실패")

    # ------------------------------------------------------------ 색인(실행 목록)
    def scan(self, d: Path) -> list[tuple[Path, os.stat_result]]:
        """폴더의 *.json 파일(파일 이름 역순: sorted(d.glob('*.json'), reverse=True) 와 같은 순서). 하위 폴더는 보지 않는다."""
        try:
            base = Path(d).resolve()
            it = os.scandir(base)
        except OSError:
            return []
        out = []
        with it:
            for e in it:
                if not e.name.endswith(".json"):
                    continue
                try:
                    st = e.stat()
                except OSError:
                    continue
                if stat.S_ISREG(st.st_mode):
                    out.append((base / e.name, st))
        out.sort(key=lambda x: x[0].name, reverse=True)
        return out

    def entry(self, path: Path, st: os.stat_result) -> dict | None:
        """파일의 색인 항목 {item: 목록 한 줄, prev: 지난 점검 번호, rev: 판}. 수정 시각·크기가 그대로면 색인에서, 아니면 다시 읽는다.
        실행 문서가 아니거나 읽지 못하면 None(쓰는 중이던 파일은 크기·시각이 바뀌면 다시 읽는다)."""
        key = str(path)
        hit = self._index.get(key)
        if hit is not None and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
            return hit[2]
        try:
            data = path.read_bytes()
            doc = loads(data)
            item = self._list_item(doc, False)
            pr = (doc.get("result") or {}).get("previous_review")
            prev = str(pr["run_id"]) if isinstance(pr, dict) and pr.get("found") and pr.get("run_id") else None
            ent = {"item": item, "prev": prev, "rev": file_rev(data)}
        except Exception:  # noqa: BLE001 - 깨진 파일·쓰는 중인 파일·실행 문서가 아닌 파일(목록에서 빠진다)
            ent = None
        with self._lock:
            self._index[key] = (st.st_mtime_ns, st.st_size, ent)
            self._dirty = True
            self.stats["index_parsed"] += 1
        return ent

    def list_dir(self, d: Path, demo: bool) -> list[dict]:
        """폴더의 실행 목록(파일 이름 역순, server._list_item 의 줄). 읽지 못하는 파일은 건너뛴다. 지운 파일은 색인에서도 지운다."""
        scanned = self.scan(d)
        out = []
        for path, st in scanned:
            ent = self.entry(path, st)
            if ent is None:
                continue
            item = dict(ent["item"])
            item["demo"] = demo
            if isinstance(item.get("counts"), dict):
                item["counts"] = dict(item["counts"])
            out.append(item)
        try:
            prefix = str(Path(d).resolve()) + os.sep
        except OSError:
            return out
        seen = {str(p) for p, _ in scanned}
        with self._lock:
            gone = [k for k in self._index if k.startswith(prefix) and os.sep not in k[len(prefix):] and k not in seen]
            for k in gone:
                del self._index[k]
            self._dirty = self._dirty or bool(gone)
        return out

    def flush(self) -> None:
        """바뀐 색인을 디스크에 쓴다(enable_persistence 를 했을 때만)."""
        if self.cache_dir is None or not self._dirty:
            return
        with self._lock:
            data = {"version": INDEX_VERSION, "code": self.code_fp,
                    "entries": {k: [m, s, e] for k, (m, s, e) in self._index.items()}}
            self._dirty = False
        try:
            self._atomic_write(self.cache_dir / INDEX_FILE, dumps(data))
        except (OSError, TypeError, ValueError):
            log.warning("실행 목록 색인을 저장하지 못함", exc_info=True)

    # ------------------------------------------------------------ 판과 응답
    def prepare(self, path: Path) -> _Ver:
        """파일의 지금 판. 파일이 없으면 OSError."""
        path = _abs(path)
        st = path.stat()
        ent = self.entry(path, st) or {}
        prev = ent.get("prev")
        avail = bool(self._exists(prev)) if prev else None
        rev = ent.get("rev") or f"{st.st_mtime_ns:x}-{st.st_size:x}"  # 실행 문서가 아닌 파일은 수정 시각·크기로
        return _Ver(path, st, _digest(f"{rev}\0{avail}\0{self.code_fp}"), rev, prev, avail)

    def versions(self, path: Path | None) -> dict:
        """목록에 붙이는 판 {rev, v}. 파일이 없으면 둘 다 None."""
        try:
            ver = self.prepare(path) if path is not None else None
        except OSError:
            ver = None
        return {"rev": ver.rev if ver else None, "v": ver.v if ver else None}

    def _build(self, ver: _Ver, variant: str) -> bytes:
        data = ver.path.read_bytes()
        doc = loads(data)
        self.stats["built"] += 1
        if variant == "events":
            return sse_text(doc.get("events") or []).encode("utf-8")
        prev, avail = ver.prev, ver.avail
        doc = self._transform(doc, lambda rid: avail if prev is not None and rid == prev else bool(self._exists(rid)))
        if variant == "full":
            return dumps(doc)
        if variant.startswith("evidence/"):
            eid = variant.split("/", 1)[1]
            for e in (doc.get("result") or {}).get("evidence") or []:
                if isinstance(e, dict) and str(e.get("id")) == eid:
                    return dumps(e)
            raise NotFound(eid)
        if variant == "summary" or variant.startswith("part/"):
            if self._split is None:
                raise NotFound(variant)
            light, bodies = self._split(doc, ver.path.stem, file_rev(data))
            if variant == "summary":
                return dumps(light)
            name = variant.split("/", 1)[1]
            if name not in bodies:
                raise NotFound(variant)
            return dumps(bodies[name])
        raise ValueError(variant)

    def payload(self, ver: _Ver, variant: str, enc: str | None, *, best: bool = False) -> tuple[bytes, str | None]:
        """(본문, Content-Encoding). 메모리 → 디스크 → 새로 만들기 순으로 찾는다. br 은 처음에 빠르게 압축해 보내고 뒤에서 가장 작게
        다시 압축해 바꿔 둔다(작업자가 없거나 best 면 바로 가장 작게)."""
        if enc == "br" and brotli is None:
            enc = None
        key = (str(ver.path), variant, ver.v)
        with self._lock:
            ent = self._mem.get(key)
            if ent is not None:
                self._mem.move_to_end(key)
        if ent is None and self.cache_dir is not None and variant in PERSISTED:
            loaded = self._disk_load(key)  # 디스크에는 가장 작게 압축한 것만 둔다
            if loaded:
                self.stats["disk_hits"] += 1
                for slot_name, data in loaded.items():
                    self._put(key, slot_name, data, best=True, persist=False)
                with self._lock:
                    ent = self._mem.get(key)
        slot = enc or "raw"
        if ent and ent.get(slot) is not None and not (best and enc == "br" and not ent.get("br_best")):
            return ent[slot], enc
        raw = ent.get("raw") if ent else None
        if raw is None and ent:
            have = next((k for k in ("br", "gzip") if ent.get(k) is not None), None)
            raw = decompress(ent[have], have) if have else None
        if raw is None:
            raw = self._build(ver, variant)
        if enc is None:
            self._put(key, "raw", raw, best=True, persist=False)
            return raw, None
        final = best or enc == "gzip" or self._jobs is None
        data = compress(raw, enc, best=final)
        self._put(key, enc, data, best=final, persist=variant in PERSISTED)
        if not final:
            self.submit(lambda: self._upgrade(key, variant))
        return data, enc

    def respond(self, path: Path, variant: str, headers, *, v: str | None = None, cache: bool = True,
                media_type: str = "application/json") -> Response:
        """끝난 실행의 응답. cache=True: ETag(v). ?v= 가 지금 판이면 하루 동안 브라우저 캐시, 아니면 매번 확인(If-None-Match 가 맞으면
        304). cache=False: no-store(실행 기록 스트림). 파일이 없으면 OSError, 없는 근거·부분이면 NotFound."""
        ver = self.prepare(path)
        h = {"vary": "Accept-Encoding"}
        if cache:
            h["etag"] = f'W/"{ver.v}"'
            h["cache-control"] = CACHE_VERSIONED if v and v == ver.v else CACHE_REVALIDATE
            h["vercel-cdn-cache-control"] = "no-store"  # private 과 같은 뜻을 Vercel 에 한 번 더(이 머리글은 Vercel 이 쓰고 지운다)
            if _etag_matches(headers.get("if-none-match"), ver.v):
                return Response(status_code=304, headers=h)
        else:
            h["cache-control"] = "no-store"
        body, used = self.payload(ver, variant, negotiate(headers.get("accept-encoding")))
        if used:
            h["content-encoding"] = used
        return Response(body, media_type=media_type, headers=h)

    def warm(self, dirs: Iterable[Path], variants: Iterable[str] = PERSISTED) -> dict:
        """서버를 켤 때(serve.py, 뒤에서): 색인을 채우고 끝난 실행의 응답을 가장 작게 압축해 둔다(디스크에 있으면 읽기만 한다).
        없어진 실행의 디스크 캐시는 지운다."""
        enc = "br" if brotli is not None else "gzip"
        n, keep = 0, set()
        for d in dirs:
            for path, st in self.scan(Path(d)):
                keep.add(_digest(str(path), 6))
                if self.entry(path, st) is None:
                    continue
                for variant in variants:
                    try:
                        self.payload(self.prepare(path), variant, enc, best=True)
                        n += 1
                    except NotFound:
                        pass  # 옮길 부분이 없는 실행
                    except Exception:  # noqa: BLE001
                        log.warning("미리 압축하지 못함: %s %s", path.name, variant, exc_info=True)
        self.flush()
        if self.cache_dir is not None:
            for f in (self.cache_dir / "payloads").glob("*-*-*.*"):
                if not f.name.startswith(".") and f.name.split("-", 1)[0] not in keep:  # '.'으로 시작하면 쓰는 중인 임시 파일
                    f.unlink(missing_ok=True)
        return {"payloads": n}

    # ------------------------------------------------------------ 메모리·디스크
    def _put(self, key: tuple, slot: str, data: bytes, *, best: bool, persist: bool) -> None:
        with self._lock:
            ent = self._mem.get(key)
            if ent is None:
                old = self._latest.get(key[:2])
                if old is not None and old != key[2]:
                    dropped = self._mem.pop((*key[:2], old), None)
                    self._mem_bytes -= _size(dropped) if dropped else 0
                self._latest[key[:2]] = key[2]
                ent = self._mem[key] = {}
            else:
                self._mem.move_to_end(key)
            self._mem_bytes += len(data) - len(ent.get(slot) or b"")
            ent[slot] = data
            if slot == "br":
                ent["br_best"] = best
            while self._mem_bytes > self.max_bytes and len(self._mem) > 1:
                k, e = self._mem.popitem(last=False)
                self._mem_bytes -= _size(e)
                if self._latest.get(k[:2]) == k[2]:
                    del self._latest[k[:2]]
        if persist and best and self.cache_dir is not None:
            self._disk_save(key, slot, data)

    def _upgrade(self, key: tuple, variant: str) -> None:
        with self._lock:
            ent = self._mem.get(key)
            cur = ent.get("br") if ent is not None and not ent.get("br_best") else None
        if cur is None:
            return
        self._put(key, "br", compress(decompress(cur, "br"), "br", best=True), best=True, persist=variant in PERSISTED)

    def _disk_name(self, key: tuple, slot: str) -> Path:
        path, variant, v = key
        name = f"{_digest(path, 6)}-{variant.replace('/', '_')}-{v}.{'br' if slot == 'br' else 'gz'}"
        return self.cache_dir / "payloads" / name

    def _disk_load(self, key: tuple) -> dict:
        ent = {}
        for slot in ("br", "gzip"):
            try:
                ent[slot] = self._disk_name(key, slot).read_bytes()
            except OSError:
                pass
        if "br" in ent and brotli is None:
            del ent["br"]
        return ent

    def _disk_save(self, key: tuple, slot: str, data: bytes) -> None:
        if slot not in ("br", "gzip"):
            return
        target = self._disk_name(key, slot)
        try:
            self._atomic_write(target, data)
            stem = target.name.rsplit("-", 1)[0]  # 파일·응답 종류가 같은 지난 판은 지운다
            for old in target.parent.glob(f"{stem}-*{target.suffix}"):
                if old.name != target.name:
                    old.unlink(missing_ok=True)
        except OSError:
            log.warning("미리 압축한 응답을 저장하지 못함", exc_info=True)

    @staticmethod
    def _atomic_write(target: Path, data: bytes) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(f".{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_bytes(data)
        os.replace(tmp, target)
