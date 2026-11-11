"""운영 서버용 배포 폴더(deploy/release/)를 지금 작업 트리에서 만든다.

운영 서버(diligent.service)는 저장소 대신 이 폴더에서 돈다. 저장소에서 코드를 고치는 중이어도 운영 서버는
마지막으로 만든 배포 폴더의 코드로만 동작한다(반쯤 고친 파일을 불러오지 않게).

- 코드(diligent/, scripts/, examples/, docs/, tests/fixtures 등)는 복사한다. 화면은 web_next/ 가 있으면 그것을 web/ 으로 복사한다.
- 실행 기록(runs), 원문 캐시(data), 시연 실행(demo_runs), 비밀값(.env), 파이썬 환경(.venv)은 저장소 것을 링크로 함께 쓴다.

  python3 scripts/make_release.py            # 만들기(이전 폴더는 deploy/release.prev 로 남긴다)
  systemctl --user restart diligent           # 운영 서버가 새 폴더로 다시 뜬다(서비스의 WorkingDirectory 가 deploy/release)
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DST = ROOT / "deploy" / "release"
PREV = ROOT / "deploy" / "release.prev"
SKIP_TOP = {"runs", "data", "demo_runs", ".env", ".venv", ".git", "node_modules", "deploy", "web", "web_next", ".pytest_cache", ".ruff_cache"}  # .env 는 복사하지 않고 링크
LINKS = ("runs", "data", "demo_runs", ".env", ".venv")


def _ignore(directory: str, names: list[str]) -> set[str]:
    out = {n for n in names if n == "__pycache__" or n.endswith(".pyc")}
    if Path(directory) == ROOT:
        out |= {n for n in names if n in SKIP_TOP or n.endswith(".zip")}
    return out


def main() -> int:
    tmp = ROOT / "deploy" / f"release.tmp{datetime.now():%H%M%S}"
    shutil.copytree(ROOT, tmp, ignore=_ignore, symlinks=True)
    web_src = ROOT / "web_next" if (ROOT / "web_next" / "index.html").exists() else ROOT / "web"
    shutil.copytree(web_src, tmp / "web", ignore=shutil.ignore_patterns("__pycache__"))
    for name in LINKS:
        if (ROOT / name).exists():
            (tmp / name).symlink_to(ROOT / name)
    head = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    dirty = bool(subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain"], capture_output=True, text=True).stdout.strip())
    (tmp / "RELEASE.txt").write_text(f"made_at={datetime.now().astimezone().isoformat(timespec='seconds')}\n"
                                     f"git_head={head}{' (+uncommitted changes)' if dirty else ''}\nweb_from={web_src.name}\n",
                                     encoding="utf-8")
    if PREV.exists():
        shutil.rmtree(PREV)
    if DST.exists():
        DST.rename(PREV)
    tmp.rename(DST)
    print((DST / "RELEASE.txt").read_text(encoding="utf-8").strip())
    return 0


if __name__ == "__main__":
    sys.exit(main())
