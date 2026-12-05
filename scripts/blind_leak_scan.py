"""운용사명을 가린 실행(--blind)의 누출 점검: 저장된 실행 파일에서 모델이 본 글(지시문·요청 글·도구 결과·반려 문구)을 모두 읽어
실제 운용사명·법인 번호(CIK·CRD)·SEC 파일번호·인물 이름·주소가 남았는지 찾는다. 모델은 부르지 않는다.

  uv run python scripts/blind_leak_scan.py runs/eval/blind_check/20261205-120000-abcdef.json
  uv run python scripts/blind_leak_scan.py runs/eval/blind_check/*.json --terms "아크레,Akre Focus"

찾을 말은 실행에 저장된 별칭표와, 근거 자료(운용사 검색·Form ADV·브로셔)에서 다시 뽑은 이름·번호다. --terms 로 더한다.
누출이 하나라도 있으면 종료 코드 1. 모델이 쓴 글(추론·도구 호출 인자)에 나온 실제 이름은 누출이 아니라 '알아본 흔적'으로 따로 센다.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from diligent import blind  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("runs", nargs="+", help="실행 결과 파일(runs/…/<run_id>.json)")
    ap.add_argument("--terms", default="", help="함께 찾을 말(쉼표로 구분). 한글 표기 등")
    ap.add_argument("--json", action="store_true", help="점검 결과 전체를 JSON 으로 출력")
    a = ap.parse_args(argv)
    extra = [t.strip() for t in a.terms.split(",") if t.strip()]
    failed = 0
    for path in a.runs:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
        scan = blind.scan_leaks(doc, extra_terms=extra)
        failed += not scan["pass"]
        if a.json:
            print(json.dumps({"run": path, **scan}, ensure_ascii=False, indent=1))
            continue
        print(f"{path}: {blind.leak_summary(scan)}")
        for x in scan["leaks"]:
            print(f"  누출 [{x['kind']}] '{x['text']}' ← {x['where']}")
        for x in scan["model_mentions"][:10]:
            print(f"  모델이 쓴 글 [{x['kind']}] '{x['text']}' ← {x['where']}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
