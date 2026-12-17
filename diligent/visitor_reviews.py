"""공개 주소로 저장한 담당자 검토는 방문자별로 따로 둔다.

공개 사이트에서는 여러 사람이 같은 시연용 점검을 연다. 검토(승인·기각·메모·검토자 이름)를 실행 파일에 쓰면 한 사람이 남긴 결정과
이름이 다음 사람 화면에 그대로 보인다. 그래서 공개용 포트로 온 검토 저장은 실행 파일을 고치지 않고, 방문자 번호(화면이 브라우저에
만들어 둔 임의 값, 머리글 x-dg-visitor)별 파일에 그 사람의 검토 상태와 검토 기록만 둔다. 로컬 포트의 저장은 전과 같이 실행 파일에 쓴다.

  <실행 폴더>/_visitor_reviews/<실행 번호>/<방문자 번호 SHA-256 의 앞 32자>.json
  {"review": {신호 번호: …}, "review_log": {…해시 체인…}, "saved_at": "…"}

- 방문자 번호 자체는 저장하지 않는다(해시만 파일 이름으로 쓴다).
- 검토 기록의 체인은 실행 기록의 무결성 해시에서 시작한다(diligent/review_log.py). 이 파일의 검토를 실행 문서에 얹으면(overlay)
  review_log.verify 로 그대로 확인된다.
- 실행 하나에 둘 수 있는 방문자 수와 파일 크기에 한도를 둔다(공개 주소라서).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

VISITOR_HEADER = "x-dg-visitor"
FOLDER = "_visitor_reviews"
MAX_VISITORS_PER_RUN = 500
MAX_BYTES = 256 * 1024
_VISITOR_ID = re.compile(r"[A-Za-z0-9_-]{16,64}")
_RUN_ID = re.compile(r"[A-Za-z0-9_-]{1,80}")


class VisitorLimit(RuntimeError):
    """화면에 그대로 보일 한국어 사유."""


def visitor_key(raw) -> str | None:
    """머리글 값 → 파일 이름에 쓸 해시. 형식이 맞지 않으면 None."""
    text = str(raw or "").strip()
    if not _VISITOR_ID.fullmatch(text):
        return None
    return hashlib.sha256(text.encode("ascii")).hexdigest()[:32]


def _file(runs_dir: Path, run_id: str, key: str) -> Path | None:
    if not _RUN_ID.fullmatch(str(run_id)) or not re.fullmatch(r"[0-9a-f]{32}", str(key)):
        return None
    return Path(runs_dir) / FOLDER / run_id / f"{key}.json"


def load(runs_dir: Path, run_id: str, key: str | None) -> dict | None:
    """이 방문자가 이 실행에 저장해 둔 검토. 없거나 읽지 못하면 None."""
    p = _file(runs_dir, run_id, key) if key else None
    if p is None or not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("review"), dict) or not isinstance(data.get("review_log"), dict):
        return None
    return data


def overlay(doc: dict, saved: dict | None) -> dict:
    """실행 문서에 방문자의 검토 상태와 검토 기록을 얹는다(문서를 고쳐서 돌려준다). saved 가 없으면 그대로."""
    if saved:
        doc["review"] = saved["review"]
        doc["review_log"] = saved["review_log"]
    return doc


def save(runs_dir: Path, run_id: str, key: str, doc: dict, at: str) -> None:
    """문서의 지금 검토 상태와 검토 기록을 이 방문자의 파일에 쓴다. 맞춰 본 결과(verified)는 남기지 않는다."""
    p = _file(runs_dir, run_id, key)
    if p is None:
        raise VisitorLimit("검토를 저장하지 못했습니다. 화면을 새로 고친 뒤 다시 시도해 주십시오.")
    log = {k: v for k, v in (doc.get("review_log") or {}).items() if k != "verified"}
    body = json.dumps({"review": doc.get("review") or {}, "review_log": log, "saved_at": at}, ensure_ascii=False)
    if len(body.encode("utf-8")) > MAX_BYTES:
        raise VisitorLimit("이 점검에 남길 수 있는 검토 기록의 양을 넘었습니다.")
    if not p.exists():
        try:
            count = sum(1 for _ in p.parent.glob("*.json"))
        except OSError:
            count = 0
        if count >= MAX_VISITORS_PER_RUN:
            raise VisitorLimit("이 점검은 공개 시연에서 저장할 수 있는 검토 수를 넘었습니다. 검토 내용은 이 브라우저에 임시로 남아 있습니다.")
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.tmp")
    tmp.write_text(body, encoding="utf-8")
    os.replace(tmp, p)
