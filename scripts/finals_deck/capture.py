"""결선 발표 자료의 제품 화면 캡처. 앱 루트(공용 체크아웃)에서 미리보기 서버를 잠깐 띄워 찍고 내린다. 모델 호출은 없다.

서버: DILIGENT_ACCESS_LOG=0 DILIGENT_PORT=8782 DILIGENT_PUBLIC_PORT=0 <앱 루트>/.venv/bin/python -m diligent.serve
(runs/·demo_runs/ 를 읽기만 한다. 공개 포트를 열지 않고, 미리 데우기·공시 새로 고침을 끈다.) 포트가 이미 쓰이고 있으면 남의 서버일 수
있으므로 멈추고 알린다. 띄운 서버는 이 스크립트가 끝날 때 그 프로세스 묶음만 내린다.

  uv run --no-project --with playwright python scripts/finals_deck/capture.py --out deploy/preview/finals/build/shots
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import CHROME, app_root  # noqa: E402

PORT = 8782
RUN = "20261205-162601-29f052"  # 시연용 Akre 점검


def port_busy(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


@contextmanager
def preview_server(app: Path, port: int):
    if port_busy(port):
        raise SystemExit(f"포트 {port} 가 이미 쓰이고 있다. 내 서버가 아니면 건드리지 않는다. 비운 뒤 다시 실행")
    env = dict(os.environ, DILIGENT_ACCESS_LOG="0", DILIGENT_PORT=str(port), DILIGENT_PUBLIC_PORT="0",
               DILIGENT_WARM="0", DILIGENT_FRESHNESS_REFRESH_S="0")
    log = open(ROOT / "deploy" / "preview" / "finals" / "serve.log", "w") if (ROOT / "deploy" / "preview" / "finals").is_dir() else subprocess.DEVNULL
    p = subprocess.Popen([str(app / ".venv" / "bin" / "python"), "-m", "diligent.serve"], cwd=app, env=env,
                         stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    try:
        for _ in range(120):
            if p.poll() is not None:
                raise SystemExit(f"미리보기 서버가 바로 끝났다(종료 코드 {p.returncode}). serve.log 확인")
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/runs", timeout=2) as r:
                    if r.status == 200:
                        break
            except Exception:
                time.sleep(0.5)
        else:
            raise SystemExit("미리보기 서버가 60초 안에 뜨지 않았다")
        print(f"미리보기 서버 pid {p.pid} (포트 {port})")
        yield f"http://127.0.0.1:{port}/"
    finally:
        try:
            os.killpg(p.pid, signal.SIGTERM)
            p.wait(timeout=15)
        except Exception:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except Exception:
                pass
        print(f"미리보기 서버 pid {p.pid} 내림")


def settle(pg, ms: int = 1800) -> None:
    pg.wait_for_load_state("networkidle")
    pg.evaluate("document.fonts.ready")
    pg.wait_for_timeout(ms)


def shoot(base: str, out: Path) -> list[dict]:
    from playwright.sync_api import sync_playwright
    out.mkdir(parents=True, exist_ok=True)
    made = []

    def save(name: str, target, what: str, **kw) -> None:
        path = out / f"{name}.png"
        target.screenshot(path=str(path), **kw)
        made.append({"name": name, "what": what})
        print(f"  {path.name}: {what}")

    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=CHROME, args=["--font-render-hinting=none"])
        pg = b.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=2)
        # 1 브리프: 판정 카드
        pg.goto(base + f"#/runs/{RUN}")
        settle(pg)
        save("brief", pg.locator("section.verdict").first, f"#/runs/{RUN} 판정 카드")
        # 3 근거 계보: E23 서랍
        pg.locator(".ref.ref-ev", has_text="E23").first.click()
        pg.wait_for_timeout(1500)
        save("lineage", pg.locator("aside.drawer.evd").first, f"#/runs/{RUN} 근거 E23 서랍")
        pg.keyboard.press("Escape")
        pg.wait_for_timeout(600)
        # 숫자 대조 내역 서랍(부록·대본용)
        pg.locator("text=내역 보기").first.click()
        pg.wait_for_timeout(1500)
        save("grounding", pg.locator("aside.drawer.grd").first, f"#/runs/{RUN} 숫자 대조 내역 서랍")
        pg.keyboard.press("Escape")
        pg.wait_for_timeout(600)
        # 5 내려받기 메뉴
        pg.evaluate("window.scrollTo(0, 0)")
        pg.locator("header.run-head .dl-trigger").first.click()
        pg.wait_for_timeout(800)
        m = pg.locator(".dl-menu").first.bounding_box()
        t = pg.locator("header.run-head .dl-trigger").first.bounding_box()
        x0, y0 = min(m["x"], t["x"]), min(m["y"], t["y"]) - 8
        x1, y1 = max(m["x"] + m["width"], t["x"] + t["width"]), m["y"] + m["height"]
        save("export", pg, "브리프 내려받기 메뉴", clip={"x": x0, "y": y0, "width": x1 - x0, "height": y1 - y0})
        pg.keyboard.press("Escape")
        # 2 가정 A2
        pg.goto(base + f"#/runs/{RUN}/assumptions")
        settle(pg)
        rows = pg.locator("article.asm-row")
        a2 = next(i for i in range(rows.count()) if "A2" in rows.nth(i).inner_text()[:40])
        save("assumption", rows.nth(a2), f"#/runs/{RUN}/assumptions 가정 A2 카드")
        # 2' 기준 확인·확정: 펼친 패널의 머리글과 위쪽 가정 4줄
        pg.get_by_text("기준 확인하기").first.click()
        pg.wait_for_timeout(1200)
        pg.evaluate("window.scrollTo(0, 0)")
        pg.wait_for_timeout(300)
        box = pg.locator("#asm-confirm").first.bounding_box()
        crow = pg.locator("#asm-confirm .cf-row")
        last = crow.nth(min(crow.count(), 4) - 1).bounding_box()
        save("confirm", pg, f"#/runs/{RUN}/assumptions 기준 확인·확정(머리글과 가정 4줄)", full_page=True,
             clip={"x": box["x"], "y": box["y"], "width": box["width"], "height": last["y"] + last["height"] - box["y"]})
        pg.close()
        # 4 운용사 현황(좁은 화면에서 표가 접히는 너비)
        pg = b.new_page(viewport={"width": 1180, "height": 900}, device_scale_factor=2)
        pg.goto(base + "#/portfolio")
        settle(pg, 2500)
        tbl = pg.locator(".pf-table").first.bounding_box()
        rows = pg.locator(".pf-table .pf-group")
        n = min(rows.count(), 4)
        last = rows.nth(n - 1).bounding_box()
        cut = pg.locator(".pf-table", has_text="지난 점검 대비").get_by_text("지난 점검 대비", exact=True).first.bounding_box()
        save("portfolio", pg, f"#/portfolio 운용사 현황 표(위쪽 {n}줄, 운용사·권고·핵심 신호 칸)", full_page=True,
             clip={"x": tbl["x"], "y": tbl["y"], "width": cut["x"] - tbl["x"] - 12, "height": last["y"] + last["height"] - tbl["y"]})
        b.close()
    return made


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--port", type=int, default=PORT)
    a = ap.parse_args()
    app = app_root()
    if not (app / ".venv" / "bin" / "python").exists():
        raise SystemExit(f"앱 루트 {app} 에 .venv 가 없다")
    out = Path(a.out).resolve()
    with preview_server(app, a.port) as base:
        made = shoot(base, out)
    (out / "shots.json").write_text(json.dumps({"captured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                                "server": f"diligent.serve @ 127.0.0.1:{a.port} (앱 루트, 읽기 전용)",
                                                "run": RUN, "shots": made}, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
