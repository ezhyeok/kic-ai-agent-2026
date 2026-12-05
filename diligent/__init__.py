"""DiliGent 패키지. 프로젝트 루트의 .env 를 읽어 환경변수로 올린다(이미 설정된 값은 덮어쓰지 않음)."""

import os
from pathlib import Path


def parse_dotenv(path: Path) -> dict[str, str]:
    """.env 의 값(값이 빈 줄과 주석은 뺀다). 값을 감싼 따옴표 한 쌍은 벗긴다. 같은 이름이 두 번 나오면 앞의 것."""
    out: dict[str, str] = {}
    if not path.is_file():
        return out
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key, val = key.strip(), val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "'\"":
            val = val[1:-1]
        if key and val:
            out.setdefault(key, val)
    return out


def _load_dotenv(path: Path) -> None:
    for key, val in parse_dotenv(path).items():
        if key not in os.environ:
            os.environ[key] = val


_load_dotenv(Path(__file__).resolve().parent.parent / ".env")
