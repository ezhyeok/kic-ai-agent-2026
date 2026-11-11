"""기획서 링크(facts.json 의 demo.url 주소 틀을 채운 주소)의 QR 코드를 이 컴퓨터에서 만든다(온라인 QR 서비스 안 씀).

주소 틀의 {DILIGENT_ACCESS_TOKEN} 은 환경 변수나 .env 에서 읽는다(scripts/deck/demo_link.py). 값이 없으면 QR 을 만들지 않고
옛 QR 도 지운다(작업본은 자리 표시, 제출용 엄격 빌드는 render.py 에서 실패).

결과: docs/proposal/deck/qr_demo.json {url_template, url_sha256, version, error, size, rows: ["0101…", …]}
  저장소에 올리지 않는 파일이다(.gitignore). 채운 주소는 적지 않고 지문(sha256)만 둔다. 그래도 rows 를 읽으면 주소가 나오므로 올리지 않는다.
render.py 가 빌드 때 이 파일을 읽어 deck.js 에 넘기고, deck.js 가 rows 로 인라인 SVG 를 그린다(조용한 여백은 그릴 때 더한다).
data.json(저장소에 올라감)에는 QR 을 넣지 않는다.

실행: uv run --no-project --with segno python scripts/deck/make_qr.py
"""
import json
from pathlib import Path

import segno

from demo_link import digest, resolve

ROOT = Path(__file__).resolve().parents[2]
DECK = ROOT / "docs" / "proposal" / "deck"


def main() -> int:
    facts = json.loads((DECK / "facts.json").read_text(encoding="utf-8"))
    template = (facts.get("demo") or {}).get("url")
    out_file = DECK / "qr_demo.json"
    if not template:
        print("facts.json 에 demo.url 이 없어 QR 을 만들지 않음")
        return 0
    url, problems = resolve(template)
    if not url:
        if out_file.exists():
            out_file.unlink()
        print("warn: QR 을 만들지 않음 — " + "; ".join(problems))
        return 0
    q = segno.make(url, error="m", micro=False)
    rows = ["".join("1" if c else "0" for c in row) for row in q.matrix]
    out = {"url_template": template, "url_sha256": digest(url), "version": q.version, "error": q.error,
           "size": len(rows), "rows": rows}
    out_file.write_text(json.dumps(out, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"saved {out_file} (버전 {q.version}, 오류 정정 {q.error}, {len(rows)}×{len(rows)} 모듈, 접근 코드 포함 주소)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
