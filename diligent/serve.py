"""서버 실행: 로컬 포트와 공개용 포트를 한 프로세스에서 함께 연다.

  uv run python -m diligent.serve

- DILIGENT_PORT(기본 8767): 로컬 전용. 비밀 헤더 없이 쓴다(개발, 화면 확인).
- DILIGENT_PUBLIC_PORT(선택): 터널·프록시가 붙는 포트. 이 포트로 온 요청은 x-origin-secret 헤더가
  DILIGENT_ORIGIN_SECRET 과 같아야 한다(diligent/server.py 의 OriginGate).
- DILIGENT_ACCESS_TOKEN(선택): 공개 사이트의 접근 코드. 정하면 공개용 포트로 온 요청(화면 파일 제외)은 이 코드도 가져와야 한다
  (머리글 x-dg-access 또는 쿠키 dg_access, 없거나 틀리면 401). 기획서의 링크가 주소에 싣는다(https://<사이트>/?k=<코드>).
  주소·머리글·쿠키에 그대로 실리도록 영문·숫자·-_ 로 만든다(예: python -c "import secrets; print(secrets.token_urlsafe(12))").
  로컬 포트는 보지 않는다. DILIGENT_ACCESS_ALL_PORTS=1 이면 로컬 포트도 본다(접근 안내 화면을 미리 확인할 때만).
두 포트 모두 127.0.0.1 에만 바인딩한다. 외부 공개는 터널이 공개용 포트로 넘겨 주는 방식으로만 한다.
"""

from __future__ import annotations

import logging
import os
import re
import socket

import uvicorn

from .search import warm_up as warm_up_manager_search
from .server import app


class HideAccessCode(logging.Filter):
    """접속 기록(uvicorn.access)의 요청 줄에서 화면 주소의 접근 코드(?k=…, 기획서 링크)를 가린다. 그 링크로 이 서버의 화면을 직접
    열어도(로컬 포트 등) 코드가 기록에 남지 않게. 서버 코드는 접근 코드를 기록하지 않는다(머리글·쿠키 값은 요청 줄에 없다)."""

    _K = re.compile(r"([?&]k=)[^&#\s]*")

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(self._K.sub(r"\1***", a) if isinstance(a, str) else a for a in record.args)
        return True


def _bind(port: int) -> socket.socket:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("127.0.0.1", port))
    return s


def main():
    local = int(os.environ.get("DILIGENT_PORT", "8767"))
    public = int(os.environ.get("DILIGENT_PUBLIC_PORT", "0") or 0)
    socks = [_bind(local)]
    if public:
        if len(os.environ.get("DILIGENT_ORIGIN_SECRET", "")) < 32:
            raise SystemExit("DILIGENT_PUBLIC_PORT 를 쓰려면 DILIGENT_ORIGIN_SECRET(32자 이상)이 필요합니다")
        if public == local:
            raise SystemExit("DILIGENT_PUBLIC_PORT 는 DILIGENT_PORT 와 달라야 합니다")
        socks.append(_bind(public))
    # proxy_headers=False: 프록시가 보낸 X-Forwarded-* 로 요청 정보를 바꾸지 않는다
    config = uvicorn.Config(app, log_level="info", proxy_headers=False)
    logging.getLogger("uvicorn.access").addFilter(HideAccessCode())  # 로그 설정(Config 를 만들 때)이 끝난 뒤에 단다
    if os.environ.get("DILIGENT_ACCESS_TOKEN", "").strip():  # 켜졌는지만 남긴다(코드 값은 남기지 않는다)
        where = "모든 포트" if os.environ.get("DILIGENT_ACCESS_ALL_PORTS") == "1" else f"공개용 포트({public})" if public else "없음(공개용 포트 꺼짐)"
        logging.getLogger("uvicorn.error").info("접근 코드 검사: %s", where)
    # 운용사 찾기의 로컬 색인(13F 제출 법인, Form ADV 자문사)을 뒤에서 미리 만든다. 첫 검색이 색인을 기다리지 않게(실패해도 서버는 뜬다)
    warm_up_manager_search()
    warm_up_runs()
    uvicorn.Server(config).run(sockets=socks)


def warm_up_runs() -> None:
    """실행 기록 캐시와 운용사 현황의 신선도를 뒤에서 미리 채운다(첫 요청이 기다리지 않게. 실패해도 서버는 뜬다).
    - 실행 목록 색인과 미리 압축한 끝난 실행 응답을 디스크에도 둔다: DILIGENT_CACHE_DIR(기본 <실행 기록 폴더>/_cache). 다시 켜도
      파일을 다시 읽거나 압축하지 않는다(diligent/runstore.py).
    - 신선도(13F·N-PORT)는 켤 때 저장해 둔 공시 목록으로 먼저 채우고, DILIGENT_FRESHNESS_REFRESH_S(기본 600초, 0 이면 끔)마다
      기한이 다가온 것을 SEC 에서 새로 받는다(diligent/portfolio.py FreshnessRefresher).
    DILIGENT_WARM=0 이면 아무것도 하지 않는다(요청이 올 때 메모리에서만 캐시)."""
    if os.environ.get("DILIGENT_WARM", "1") == "0":
        return
    from pathlib import Path

    from . import portfolio, server

    log = logging.getLogger("uvicorn.error")
    try:
        cache = Path(os.environ.get("DILIGENT_CACHE_DIR") or server.RUNS / "_cache").resolve()
        if server.RUNS.is_dir():
            server.STORE.enable_persistence(cache)
        server.STORE.start_background()
        server.STORE.submit(lambda: log.info("실행 기록 캐시 준비: %s", server.STORE.warm([server.RUNS, server.DEMO_RUNS])))
        interval = float(os.environ.get("DILIGENT_FRESHNESS_REFRESH_S", "600") or 0)
        if interval > 0:
            portfolio.start_refresher(lambda: (server.RUNS, server.DEMO_RUNS), fixture_dir=server.FIXTURE_DIR,
                                      fund_fixture_dir=server.FUND_FIXTURE_DIR, interval_s=interval)
    except Exception:  # noqa: BLE001 - 캐시는 없어도 서버는 돈다
        log.exception("실행 기록 캐시를 준비하지 못함")


if __name__ == "__main__":
    main()
