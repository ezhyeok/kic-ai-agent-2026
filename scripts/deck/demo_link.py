"""기획서 링크·QR 의 주소 틀(facts.json demo.url)을 빌드 때 채운다.

주소 틀의 {DILIGENT_ACCESS_TOKEN} 같은 이름은 환경 변수나 저장소 밖 .env 에서만 읽는다.
채운 주소(접근 코드 포함)는 PDF 와 저장소에 올리지 않는 qr_demo.json 에만 들어가고, 로그에는 mask() 로 가려서 쓴다.
data.json(저장소에 올라감)에는 주소 틀만 남는다.
"""
from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VAR_RE = re.compile(r"\{([A-Z][A-Z0-9_]*)\}")
SAFE_RE = re.compile(r"[A-Za-z0-9_-]+")  # 주소에 그대로 넣을 수 있는 글자만(퍼센트 인코딩 없이 QR·링크·화면 글자가 같게)


def env_value(name: str) -> str | None:
    """환경 변수가 있으면 그 값(빈 값이면 없는 것으로: 접근 코드 없는 빌드 시험용), 없으면 .env."""
    if name in os.environ:
        return os.environ[name].strip() or None
    f = ROOT / ".env"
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


def resolve(template: str | None) -> tuple[str | None, list[str]]:
    """주소 틀 → (채운 주소, 문제 목록). 값이 없거나 주소에 그대로 못 넣는 글자가 있으면 주소는 None."""
    problems: list[str] = []

    def sub(m: re.Match) -> str:
        v = env_value(m.group(1))
        if not v:
            problems.append(f"{m.group(1)} 값이 없음(.env 또는 환경 변수)")
            return m.group(0)
        if not SAFE_RE.fullmatch(v):
            problems.append(f"{m.group(1)} 에 주소에 그대로 넣을 수 없는 글자가 있음")
            return m.group(0)
        return v

    url = VAR_RE.sub(sub, template or "")
    return (None if problems or not url else url), problems


def secrets(template: str | None) -> list[str]:
    return [v for n in VAR_RE.findall(template or "") if (v := env_value(n))]


def mask(text: str, template: str | None = None) -> str:
    """로그용: 접근 코드와 ?k= 값을 *** 로."""
    out = str(text)
    for s in secrets(template):
        out = out.replace(s, "***")
    return re.sub(r"([?&]k=)[^&\s)]+", r"\1***", out)


def digest(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()
