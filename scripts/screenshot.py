"""기획서·README용 화면 캡처. 서버가 떠 있어야 한다.

uv run --with playwright python scripts/screenshot.py http://127.0.0.1:8000 <run_id> docs/screenshots
"""

from __future__ import annotations

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

TABS = [("brief", "브리프"), ("assumptions", "가정 점검"), ("trace", "실행 기록"), ("evidence", "근거"), ("discarded", "버린 신호")]


def main(base: str, run_id: str, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=2)
        page.goto(base)
        page.wait_for_selector(f'.run-item[data-id="{run_id}"]')
        page.click(f'.run-item[data-id="{run_id}"]')
        page.wait_for_selector(".tabs")
        for key, label in TABS:
            page.click(f'.tab[data-tab="{key}"]')
            page.wait_for_timeout(300)
            page.screenshot(path=str(out / f"{key}.png"), full_page=True)
            print("saved", out / f"{key}.png")
        b.close()


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], Path(sys.argv[3]))
