"""SEC(EDGAR, IAPD) HTTP 클라이언트.

- SEC 공정 접근 정책을 지킨다: 선언된 User-Agent, 초당 10회 미만 요청.
- 모든 응답을 data/cache 에 원문 그대로 저장한다(수집 URL·수집 시각 포함).
  → 기획서의 '수집일' 기재, 운영진 재현성 요청, 본선 스냅샷 시연에 그대로 쓰인다.
- DILIGENT_OFFLINE=1 이면 네트워크 없이 캐시만 사용한다.
"""

from __future__ import annotations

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

    # -- fetch -----------------------------------------------------------------
    def get(self, url: str, *, refresh: bool = False) -> Fetched:
        if not refresh:
            cached = self._read_cache(url)
            if cached is not None:
                return cached
        if self.offline:
            raise SecAccessError(f"오프라인 모드인데 캐시에 없음: {url}")

        with self._lock:
            wait = self.min_interval - (time.monotonic() - self._last_request)
            if wait > 0:
                time.sleep(wait)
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
