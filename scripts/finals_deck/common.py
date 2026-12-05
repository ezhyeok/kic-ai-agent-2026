"""결선 발표 자료 빌드 스크립트들이 같이 쓰는 것: Chromium 경로, 앱 루트, .env 값 읽기(출력하지 않는다)."""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CHROME = os.environ.get("DILIGENT_CHROME", "/home/opc/.cache/ms-playwright/chromium-1254/chrome-linux-arm64/chrome")
VAR_RE = re.compile(r"\{([A-Z][A-Z0-9_]*)\}")
SAFE_RE = re.compile(r"[A-Za-z0-9_-]+")  # 주소에 그대로 넣을 수 있는 글자만(QR·링크·화면 글자가 같게)


def app_root() -> Path:
    """실행 기록(runs/)·.env·.venv 가 있는 공용 체크아웃. 작업 트리면 git common dir 의 부모, 아니면 저장소 자신."""
    try:
        common = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--path-format=absolute", "--git-common-dir"],
                                capture_output=True, text=True, check=True).stdout.strip()
        return Path(common).parent
    except Exception:
        return ROOT


def env_value(name: str, app: Path | None = None) -> str | None:
    """환경 변수가 있으면 그 값, 없으면 앱 루트 .env. 값은 돌려주기만 하고 출력하지 않는다."""
    if name in os.environ:
        return os.environ[name].strip() or None
    f = (app or app_root()) / ".env"
    if not f.exists():
        return None
    for line in f.read_text(encoding="utf-8").splitlines():
        m = re.match(rf"\s*(?:export\s+)?{re.escape(name)}\s*=\s*(.*)$", line)
        if m:
            v = m.group(1).strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            return v.strip() or None
    return None


def resolve_url(template: str, app: Path | None = None) -> tuple[str | None, list[str]]:
    """주소 틀의 {이름} 을 .env 값으로 채운다. 반환: (주소 또는 None, 문제 목록)."""
    problems: list[str] = []

    def sub(m: re.Match) -> str:
        v = env_value(m.group(1), app)
        if not v:
            problems.append(f"{m.group(1)} 값이 없음(.env 또는 환경 변수)")
            return m.group(0)
        if not SAFE_RE.fullmatch(v):
            problems.append(f"{m.group(1)} 에 주소에 그대로 넣을 수 없는 글자가 있음")
            return m.group(0)
        return v

    url = VAR_RE.sub(sub, template)
    return (None if problems else url), problems


def mask(text: str) -> str:
    return re.sub(r"([?&]k=)[^&\s)\"']+", r"\1***", str(text))
