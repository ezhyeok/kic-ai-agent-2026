"""공개 시연에서 시작하는 실행 수 제한: 하루 전체 한도와 접속 위치(IP)별 하루 한도, 선택적 접근 코드.

공개용 포트(DILIGENT_PUBLIC_PORT)는 프런트(Vercel)의 비밀 헤더가 있어야 들어오므로(server.OriginGate), 사용자 IP 는 Vercel 이
붙인 헤더에서 읽는다: x-vercel-forwarded-for → x-real-ip → x-forwarded-for 의 첫 값. 앞의 것이 없거나 IP 가 아니면 다음 것을 본다.
어느 헤더에서 읽었는지(ip_source)는 GET /api/limits 로 확인할 수 있다(IP 값은 돌려주지 않는다).

개인정보: IP 원문은 저장·기록하지 않는다. 프로세스를 띄울 때 만든 난수 소금으로 HMAC-SHA256(소금, 날짜|IP) 의 앞 24자만
메모리에 날짜별로 센다. 날짜가 바뀌면 지운다. 서버를 다시 띄우면 소금이 바뀌므로 그날의 셈도 처음부터다.

설정
- DILIGENT_PUBLIC_DAILY_RUNS(기본 20): 공개용 포트로 하루에 시작할 수 있는 실행 수(전체).
- DILIGENT_PUBLIC_RUNS_PER_IP(기본 2): 같은 접속 위치에서 하루에 시작할 수 있는 실행 수. 0 이하이면 제한하지 않는다.
- DILIGENT_PUBLIC_RUN_CODE(기본 없음): 정하면 공개용 포트에서 실행을 시작할 때 이 접근 코드가 있어야 한다
  (요청 본문 access_code 또는 헤더 x-diligent-run-code).
  사이트 전체의 접근 코드(DILIGENT_ACCESS_TOKEN, diligent/server.py)를 쓰면 이 코드는 겹친다: 그 코드 없이는 공개 주소의 어떤
  API 에도 닿지 못하므로 실행 시작도 이미 막힌다. 그때는 비워 둔다(둘 다 정하면 화면이 '접근 코드'를 두 번 묻는다).
  둘러보기는 열어 두고 실행만 막고 싶을 때만 이 코드를 쓴다. 위의 하루 한도·접속 위치별 한도는 어느 경우에도 그대로 적용한다.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import os
import secrets
import threading
import time
from datetime import date
from typing import Callable, Mapping

IP_HEADERS = ("x-vercel-forwarded-for", "x-real-ip", "x-forwarded-for")
CODE_HEADER = "x-diligent-run-code"


class LimitError(Exception):
    """실행을 시작할 수 없음. status: HTTP 상태 코드(429 한도, 403 접근 코드)."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


def _int_env(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


def _ip(value: str | None) -> str | None:
    """헤더 값 하나 → 정규화한 IP(쉼표 목록이면 첫 값, 대괄호·포트는 뗀다). IP 가 아니면 None."""
    if not value:
        return None
    first = value.split(",")[0].strip().strip('"')
    if first.startswith("[") and "]" in first:  # [IPv6]:port
        first = first[1:first.index("]")]
    elif first.count(":") == 1:  # IPv4:port
        first = first.split(":")[0]
    try:
        return ipaddress.ip_address(first).compressed
    except ValueError:
        return None


def client_ip(headers: Mapping[str, str]) -> tuple[str | None, str | None]:
    """(IP, 읽은 헤더 이름). 헤더 이름은 소문자로 찾는다(Starlette 의 headers 는 대소문자를 가리지 않는다)."""
    for name in IP_HEADERS:
        ip = _ip(headers.get(name))
        if ip:
            return ip, name
    return None, None


class PublicLimits:
    def __init__(self, *, daily: int = 20, per_ip: int = 2, code: str | None = None, salt: bytes | None = None,
                 today: Callable[[], date] = date.today):
        self.daily, self.per_ip, self.code = daily, per_ip, (code or None)
        self._salt = salt or secrets.token_bytes(32)
        self._today = today
        self._day: str | None = None
        self._total = 0
        self._by_ip: dict[str, int] = {}
        self._lock = threading.Lock()

    @classmethod
    def from_env(cls) -> "PublicLimits":
        return cls(daily=_int_env("DILIGENT_PUBLIC_DAILY_RUNS", 20), per_ip=_int_env("DILIGENT_PUBLIC_RUNS_PER_IP", 2),
                   code=(os.environ.get("DILIGENT_PUBLIC_RUN_CODE") or "").strip() or None)

    def refresh_from_env(self) -> None:
        """설정만 다시 읽는다(셈은 그대로). 서버가 요청마다 불러 환경 변수 변경을 바로 따른다."""
        fresh = PublicLimits.from_env()
        self.daily, self.per_ip, self.code = fresh.daily, fresh.per_ip, fresh.code

    # ------------------------------------------------------------ 셈
    def _roll(self) -> str:
        day = self._today().isoformat()
        if day != self._day:
            self._day, self._total, self._by_ip = day, 0, {}
        return day

    def _key(self, day: str, ip: str | None) -> str:
        return hmac.new(self._salt, f"{day}|{ip or 'unknown'}".encode(), hashlib.sha256).hexdigest()[:24]

    def status(self, headers: Mapping[str, str]) -> dict:
        """화면과 점검용: 남은 횟수와 IP 를 읽은 헤더 이름(IP 값은 넣지 않는다)."""
        ip, source = client_ip(headers)
        with self._lock:
            day = self._roll()
            used_ip = self._by_ip.get(self._key(day, ip), 0)
            return {
                "public": True,
                "global_left": max(0, self.daily - self._total),
                "global_limit": self.daily,
                "per_ip_left": None if self.per_ip <= 0 else max(0, self.per_ip - used_ip),
                "per_ip_limit": None if self.per_ip <= 0 else self.per_ip,
                "ip_source": source,
                "code_required": bool(self.code),
            }

    def _check_code(self, headers: Mapping[str, str], code: str | None) -> None:
        if not self.code:
            return
        given = (code or headers.get(CODE_HEADER) or "").strip()
        if not given:
            raise LimitError(403, "공개 시연에서 실행을 시작하려면 접근 코드가 필요합니다.")
        if not hmac.compare_digest(given.encode(), self.code.encode()):
            raise LimitError(403, "접근 코드가 맞지 않습니다.")

    def _check_counts(self, key: str) -> None:  # self._lock 안에서 부른다
        if self._total >= self.daily:
            raise LimitError(429, "오늘 공개 시연에서 시작할 수 있는 실행 수를 모두 썼습니다. 저장된 실행 결과는 계속 볼 수 있습니다.")
        if self.per_ip > 0 and self._by_ip.get(key, 0) >= self.per_ip:
            raise LimitError(429, f"오늘 이 접속 위치에서 시작할 수 있는 실행 수({self.per_ip}회)를 모두 썼습니다. "
                                  "저장된 실행 결과는 계속 볼 수 있습니다.")

    def check(self, headers: Mapping[str, str], code: str | None = None) -> None:
        """시작할 수 있는지 미리 본다(세지 않는다). 무거운 준비(펀드 찾기 등) 전에 부른다. 안 되면 LimitError."""
        self._check_code(headers, code)
        ip, _ = client_ip(headers)
        with self._lock:
            self._check_counts(self._key(self._roll(), ip))

    def take(self, headers: Mapping[str, str], code: str | None = None) -> None:
        """확인하고 하나 센다(한 잠금 안에서: 동시에 들어온 요청이 함께 통과하지 않게). 실행을 실제로 시작하기 직전에 부른다."""
        self._check_code(headers, code)
        ip, _ = client_ip(headers)
        with self._lock:
            key = self._key(self._roll(), ip)
            self._check_counts(key)
            self._total += 1
            self._by_ip[key] = self._by_ip.get(key, 0) + 1


class Throttle:
    """짧은 시간 창의 접속 위치별 요청 수 제한. 실행을 시작하지 않는 가벼운 계산 요청(브리프 문장 하나의 숫자 대조)에 쓴다.
    PublicLimits 와 같이 IP 원문은 두지 않고 소금 친 해시별로 요청 시각만 메모리에 둔다(창이 지나면 지운다)."""

    def __init__(self, limit: int, window_s: float = 60.0, *, salt: bytes | None = None,
                 clock: Callable[[], float] = time.monotonic, max_keys: int = 4096):
        self.limit, self.window_s = limit, window_s
        self._salt = salt or secrets.token_bytes(32)
        self._clock, self._max_keys = clock, max_keys
        self._hits: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def allow(self, headers: Mapping[str, str]) -> bool:
        """이 접속 위치의 요청을 하나 세고, 창 안의 요청 수가 한도 안이면 True. 한도가 0 이하이면 제한하지 않는다."""
        if self.limit <= 0:
            return True
        ip, _ = client_ip(headers)
        key = hmac.new(self._salt, (ip or "unknown").encode(), hashlib.sha256).hexdigest()[:24]
        now = self._clock()
        with self._lock:
            if len(self._hits) > self._max_keys:  # 지난 창의 접속 위치를 비운다
                self._hits = {k: v for k, v in self._hits.items() if v and now - v[-1] < self.window_s}
            recent = [t for t in self._hits.get(key, []) if now - t < self.window_s]
            if len(recent) >= self.limit:
                self._hits[key] = recent
                return False
            recent.append(now)
            self._hits[key] = recent
            return True
