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
    uvicorn.Server(config).run(sockets=socks)


if __name__ == "__main__":
    main()
