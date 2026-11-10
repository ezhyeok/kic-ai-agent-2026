"""서버 실행: 로컬 포트와 공개용 포트를 한 프로세스에서 함께 연다.

  uv run python -m diligent.serve

- DILIGENT_PORT(기본 8767): 로컬 전용. 비밀 헤더 없이 쓴다(개발, 화면 확인).
- DILIGENT_PUBLIC_PORT(선택): 터널·프록시가 붙는 포트. 이 포트로 온 요청은 x-origin-secret 헤더가
  DILIGENT_ORIGIN_SECRET 과 같아야 한다(diligent/server.py 의 OriginGate).
두 포트 모두 127.0.0.1 에만 바인딩한다. 외부 공개는 터널이 공개용 포트로 넘겨 주는 방식으로만 한다.
"""

from __future__ import annotations

import os
import socket

import uvicorn

from .server import app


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
    uvicorn.Server(uvicorn.Config(app, log_level="info", proxy_headers=False)).run(sockets=socks)


if __name__ == "__main__":
    main()
