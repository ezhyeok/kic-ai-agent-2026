"""DiliGent 패키지. 프로젝트 루트의 .env 를 읽어 환경변수로 올린다(이미 설정된 값은 덮어쓰지 않음)."""

import os
from pathlib import Path


def _load_dotenv(path: Path) -> None:
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key, val = key.strip(), val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "'\"":
            val = val[1:-1]
        if key and val and key not in os.environ:
            os.environ[key] = val


_load_dotenv(Path(__file__).resolve().parent.parent / ".env")
