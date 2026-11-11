"""SEC(EDGAR, IAPD) HTTP 클라이언트.

- SEC 공정 접근 정책을 지킨다: 선언된 User-Agent, 초당 10회 미만 요청.
- 모든 응답을 data/cache 에 원문 그대로 저장한다(수집 URL·수집 시각 포함).
  → 기획서의 '수집일' 기재, 운영진 재현성 요청, 본선 스냅샷 시연에 그대로 쓰인다.
- DILIGENT_OFFLINE=1 이면 네트워크 없이 캐시만 사용한다.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import httpx

DEFAULT_UA = "DiliGent-Prototype/0.1 (research prototype)"
THROTTLE_FILE = ".sec-throttle"  # 캐시 폴더에 두는 마지막 요청 시각(이 서버의 모든 프로세스가 함께 쓴다)
_PROC_LOCK = threading.Lock()  # 같은 프로세스 안의 모든 SecClient 가 함께 쓰는 순서 잠금
_PROC_LAST = [0.0]  # 같은 프로세스의 마지막 요청 시각(파일을 못 쓸 때의 대비)


class SecAccessError(RuntimeError):
    """SEC 접근 실패(정책 차단, 오프라인 캐시 없음 등)."""


@dataclass(frozen=True)
class Fetched:
    url: str
    fetched_at: str  # ISO-8601 UTC
    text: str
    from_cache: bool

    def json(self):
        return json.loads(self.text)


@dataclass(frozen=True)
class FetchedBytes:
    """이진 원문(PDF, ZIP 등). 본문은 메모리에 올리지 않고 캐시 파일 경로로 돌려준다."""

    url: str
    fetched_at: str  # ISO-8601 UTC
    path: Path  # 캐시에 저장된 원문 파일
    size: int
    content_type: str | None
    from_cache: bool

    def read(self) -> bytes:
        return self.path.read_bytes()


class SecClient:
    def __init__(
        self,
        user_agent: str | None = None,
        cache_dir: str | Path | None = None,
        offline: bool | None = None,
        min_interval: float = 0.15,
        timeout: float = 30.0,
    ):
        self.user_agent = user_agent or os.environ.get("SEC_USER_AGENT") or DEFAULT_UA
        self.cache_dir = Path(cache_dir or os.environ.get("DILIGENT_CACHE_DIR", "data/cache"))
        self.offline = offline if offline is not None else os.environ.get("DILIGENT_OFFLINE") == "1"
        self.min_interval = min_interval
        self._lock = threading.Lock()
        self._last_request = 0.0
        self._http = httpx.Client(
            timeout=timeout,
            headers={"User-Agent": self.user_agent, "Accept-Encoding": "gzip, deflate"},
            follow_redirects=True,
        )

    # -- cache -----------------------------------------------------------------
    def _cache_path(self, url: str) -> Path:
        digest = hashlib.sha256(url.encode()).hexdigest()[:32]
        return self.cache_dir / digest[:2] / f"{digest}.json"

    def _read_cache(self, url: str) -> Fetched | None:
        path = self._cache_path(url)
        if not path.exists():
            return None
        rec = json.loads(path.read_text(encoding="utf-8"))
        return Fetched(url=rec["url"], fetched_at=rec["fetched_at"], text=rec["body"], from_cache=True)

    def _write_cache(self, fetched: Fetched) -> None:
        path = self._cache_path(fetched.url)
        path.parent.mkdir(parents=True, exist_ok=True)
        rec = {"url": fetched.url, "fetched_at": fetched.fetched_at, "body": fetched.text}
        path.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")

    # -- 요청 간격 ---------------------------------------------------------------
    def _wait_turn(self) -> None:
        """요청을 보내기 직전에 부른다. SEC 공정 접근 기준(초당 10회 미만)은 이 서버(IP) 전체에 걸리므로, 같은 프로세스의 다른
        클라이언트(실행·운용사 검색·프로필 계산)와 다른 프로세스(실행 배치, 분석 서버)가 캐시 폴더의 파일 하나로 마지막 요청
        시각을 나눠 요청 시작 간격을 min_interval 이상으로 벌린다. 요청 자체는 잠금을 놓은 뒤 보낸다."""
        with _PROC_LOCK:
            fh = None
            try:
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                fh = open(self.cache_dir / THROTTLE_FILE, "a+", encoding="ascii")
                fcntl.flock(fh, fcntl.LOCK_EX)
            except OSError:
                if fh is not None:
                    fh.close()
                fh = None  # 캐시 폴더를 쓸 수 없으면 프로세스 안에서만 간격을 지킨다
            try:
                last = _PROC_LAST[0]
                if fh is not None:
                    fh.seek(0)
                    try:
                        last = max(last, float(fh.read().strip() or 0))
                    except ValueError:
                        pass
                wait = self.min_interval - (time.time() - last)
                if wait > 0:
                    time.sleep(min(wait, self.min_interval))
                now = time.time()
                _PROC_LAST[0] = now
                if fh is not None:
                    fh.seek(0)
                    fh.truncate()
                    fh.write(f"{now:.6f}")
                    fh.flush()
            finally:
                if fh is not None:
                    fcntl.flock(fh, fcntl.LOCK_UN)
                    fh.close()

    # -- fetch -----------------------------------------------------------------
    def get(self, url: str, *, refresh: bool = False) -> Fetched:
        if not refresh:
            cached = self._read_cache(url)
            if cached is not None:
                return cached
        if self.offline:
            raise SecAccessError(f"오프라인 모드인데 캐시에 없음: {url}")

        with self._lock:
            self._wait_turn()
            self._last_request = time.monotonic()
            resp = self._http.get(url)

        if resp.status_code == 403 and "Undeclared Automated Tool" in resp.text:
            raise SecAccessError(
                "SEC가 요청을 차단했습니다. .env 의 SEC_USER_AGENT 에 '이름 연락처이메일' 형식으로 "
                "연락처를 넣어야 www.sec.gov 에 접근할 수 있습니다."
            )
        if resp.status_code == 404:
            raise SecAccessError(f"SEC에 해당 자료가 없음(404): {url}")
        resp.raise_for_status()

        fetched = Fetched(
            url=url,
            fetched_at=datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            text=resp.text,
            from_cache=False,
        )
        self._write_cache(fetched)
        return fetched

    # -- binary fetch ------------------------------------------------------------
    def _bytes_cache_path(self, url: str) -> Path:
        digest = hashlib.sha256(url.encode()).hexdigest()[:32]
        return self.cache_dir / digest[:2] / f"{digest}.bin"

    def get_bytes(self, url: str, *, refresh: bool = False) -> FetchedBytes:
        """이진 자료를 받아 캐시 파일(<digest>.bin + <digest>.bin.json)로 저장한다.

        get() 과 같은 요청 간격·오프라인 규칙을 따른다. 큰 파일도 메모리에 올리지 않도록 파일로 바로 쓴다.
        """
        path = self._bytes_cache_path(url)
        meta_path = path.with_name(path.name + ".json")
        if not refresh and path.exists() and meta_path.exists():
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            return FetchedBytes(
                url=meta["url"],
                fetched_at=meta["fetched_at"],
                path=path,
                size=meta["size"],
                content_type=meta.get("content_type"),
                from_cache=True,
            )
        if self.offline:
            raise SecAccessError(f"오프라인 모드인데 캐시에 없음: {url}")

        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.part")
        with self._lock:
            self._wait_turn()
            self._last_request = time.monotonic()
            try:
                with self._http.stream("GET", url) as resp:
                    if resp.status_code != 200:
                        body = resp.read().decode("utf-8", "replace")
                        if resp.status_code == 403 and "Undeclared Automated Tool" in body:
                            raise SecAccessError(
                                "SEC가 요청을 차단했습니다. .env 의 SEC_USER_AGENT 에 '이름 연락처이메일' 형식으로 "
                                "연락처를 넣어야 www.sec.gov 에 접근할 수 있습니다."
                            )
                        if resp.status_code == 404:
                            raise SecAccessError(f"SEC에 해당 자료가 없음(404): {url}")
                        resp.raise_for_status()
                        raise SecAccessError(f"예상하지 못한 응답({resp.status_code}): {url}")
                    size = 0
                    with tmp.open("wb") as out:
                        for chunk in resp.iter_bytes():
                            out.write(chunk)
                            size += len(chunk)
                    content_type = resp.headers.get("content-type")
            except BaseException:
                tmp.unlink(missing_ok=True)  # 받다 만 파일은 캐시에 남기지 않는다
                raise
            finally:
                self._last_request = time.monotonic()
        tmp.replace(path)
        meta = {
            "url": url,
            "fetched_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            "size": size,
            "content_type": content_type,
        }
        meta_path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        return FetchedBytes(path=path, from_cache=False, **meta)

    # -- ranged fetch ------------------------------------------------------------
    def get_range(self, url: str, start: int, end: int, *, total: int | None = None, refresh: bool = False) -> FetchedBytes:
        """원격 파일의 start~end 바이트(끝 포함)만 받아 캐시한다. 수 GB 짜리 압축 파일에서 목차와 파일 하나만 읽을 때 쓴다.

        total(전체 크기)을 주면 서버가 알려 준 크기와 맞는지 확인하고 캐시 키에도 넣는다(같은 주소의 파일이 바뀌면 옛 조각을 쓰지 않게).
        get() 과 같은 요청 간격·오프라인 규칙을 따른다.
        """
        if start < 0 or end < start:
            raise ValueError(f"잘못된 범위: {start}-{end}")
        key = f"{url}#bytes={start}-{end}" + (f"&total={total}" if total else "")
        path = self._bytes_cache_path(key).with_suffix(".rng")
        meta_path = path.with_name(path.name + ".json")
        if not refresh and path.exists() and meta_path.exists():
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            return FetchedBytes(url=url, fetched_at=meta["fetched_at"], path=path, size=meta["size"],
                                content_type=meta.get("content_type"), from_cache=True)
        if self.offline:
            raise SecAccessError(f"오프라인 모드인데 캐시에 없음: {url} ({start}-{end})")
        with self._lock:
            self._wait_turn()
            try:
                resp = self._http.get(url, headers={"Range": f"bytes={start}-{end}"})
            finally:
                self._last_request = time.monotonic()
        if resp.status_code == 404:
            raise SecAccessError(f"SEC에 해당 자료가 없음(404): {url}")
        if resp.status_code != 206:
            raise SecAccessError(f"부분 받기(Range)를 지원하지 않는 응답({resp.status_code}): {url}")
        got = resp.headers.get("content-range", "").strip()
        parts = got.removeprefix("bytes ").replace("/", "-").split("-")
        if len(parts) != 3 or not parts[0].isdigit() or int(parts[0]) != start:
            raise SecAccessError(f"요청한 범위와 다른 응답({got or '범위 표시 없음'}): {url}")
        if total and parts[2].isdigit() and int(parts[2]) != total:
            raise SecAccessError(f"원격 파일 크기({parts[2]})가 목록의 크기({total})와 다름(파일이 바뀌었을 수 있음): {url}")
        body = resp.content
        expected = (min(end, total - 1) if total else end) - start + 1
        if len(body) != expected and not (not total and len(body) < expected):
            raise SecAccessError(f"받은 길이({len(body)})가 요청한 범위와 다름: {url}")
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.part")
        tmp.write_bytes(body)
        tmp.replace(path)
        meta = {"url": url, "range": [start, end], "fetched_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
                "size": len(body), "content_type": resp.headers.get("content-type")}
        meta_path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        return FetchedBytes(url=url, fetched_at=meta["fetched_at"], path=path, size=len(body), content_type=meta["content_type"],
                            from_cache=False)
