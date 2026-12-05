"""저장된 실행 기록의 해시 체인을 확인한다(모델·네트워크 없음). 담당자 검토 기록(review_log)이 있으면 그 체인도 확인한다.

실행기는 발화·도구 호출·도구 결과·반려를 이벤트로 쌓으면서 SHA-256 해시 체인으로 잇고, 마지막 해시와 이벤트 수를 결과의
integrity 에 남긴다(diligent/run.py). 이 스크립트는 저장 파일의 이벤트로 체인을 다시 계산해 적힌 값과 견준다.

  uv run python scripts/verify_runs.py                      # 저장소에 커밋된 시연 실행(demo_runs/*.json) 전부
  uv run python scripts/verify_runs.py runs/2026*.json      # 파일을 지정
  uv run python scripts/verify_runs.py --tamper             # 이벤트 하나의 글자 하나를 바꾸면 불일치가 되는지도 보인다(파일은 바꾸지 않음)
"""

from __future__ import annotations

import argparse
import copy
import glob
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from diligent import review_log  # noqa: E402
from diligent.run import verify_integrity  # noqa: E402


def _tampered(events: list[dict]) -> list[dict] | None:
    """도구 결과나 발화 가운데 글이 있는 첫 이벤트의 숫자 하나(없으면 글자 하나)를 바꾼 사본."""
    out = copy.deepcopy(events)
    for ev in out:
        for key in ("output", "text", "content", "summary"):
            v = ev.get(key)
            if isinstance(v, str) and v:
                for i, ch in enumerate(v):
                    if ch.isdigit():
                        ev[key] = v[:i] + str((int(ch) + 1) % 10) + v[i + 1:]
                        return out
                ev[key] = v + "."
                return out
    return None


def check(path: str, tamper: bool) -> tuple[str, bool | None]:
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    r = doc.get("result") or {}
    events = doc.get("events") or []
    ok = verify_integrity(events, r.get("integrity"))
    who = (r.get("input") or {}).get("manager") or (r.get("input") or {}).get("fund") or ""
    status = {True: "일치", False: "불일치", None: "해시 기록 없음(옛 형식)"}[ok]
    line = f"{Path(path).name:32s} 이벤트 {len(events):4d}개  {status}  {who}"
    rv = review_log.verify(doc)
    if rv is not None:
        n = len(((doc.get("review_log") or {}).get("entries")) or [])
        line += f"  · 검토 기록 {n}건 {'일치' if rv else '불일치'}"
        ok = ok if rv else False
    if tamper and ok:
        t = _tampered(events)
        if t is not None:
            line += f"  · 한 글자 바꾸면 {'일치(검사 실패)' if verify_integrity(t, r.get('integrity')) else '불일치'}"
    return line, ok


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="저장된 실행 기록의 해시 체인 확인")
    ap.add_argument("files", nargs="*")
    ap.add_argument("--tamper", action="store_true", help="이벤트 하나를 바꾼 사본으로 불일치가 나는지도 확인")
    a = ap.parse_args(argv)
    files = a.files or sorted(glob.glob(str(ROOT / "demo_runs" / "*.json")))
    bad = 0
    counts = {True: 0, False: 0, None: 0}
    for f in files:
        line, ok = check(f, a.tamper)
        counts[ok] += 1
        bad += ok is False
        print(line)
    print(f"\n{len(files)}개 파일: 일치 {counts[True]}, 불일치 {counts[False]}, 해시 기록 없음 {counts[None]}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
