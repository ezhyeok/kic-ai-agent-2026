"""데모 주소(facts.json 의 demo.url)의 QR 코드를 이 컴퓨터에서 만든다(온라인 QR 서비스 안 씀).

결과: docs/proposal/deck/qr_demo.json {url, version, error, size, rows: ["0101…", …]}
deck.js 가 rows 로 인라인 SVG 를 그린다(조용한 여백은 그릴 때 더한다).

실행: uv run --no-project --with segno python scripts/deck/make_qr.py
"""
import json
from pathlib import Path

import segno

ROOT = Path(__file__).resolve().parents[2]
DECK = ROOT / "docs" / "proposal" / "deck"


def main() -> int:
    facts = json.loads((DECK / "facts.json").read_text(encoding="utf-8"))
    url = (facts.get("demo") or {}).get("url")
    if not url:
        print("facts.json 에 demo.url 이 없어 QR 을 만들지 않음")
        return 0
    q = segno.make(url, error="m", micro=False)
    rows = ["".join("1" if c else "0" for c in row) for row in q.matrix]
    out = {"url": url, "version": q.version, "error": q.error, "size": len(rows), "rows": rows}
    (DECK / "qr_demo.json").write_text(json.dumps(out, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"saved {DECK / 'qr_demo.json'} (버전 {q.version}, 오류 정정 {q.error}, {len(rows)}×{len(rows)} 모듈)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
