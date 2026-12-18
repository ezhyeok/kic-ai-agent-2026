"""결선 발표 자료의 제품 화면 캡처. 앱 루트(공용 체크아웃)에서 미리보기 서버를 잠깐 띄워 찍고 내린다. 모델 호출은 없다.

찍는 화면은 화면·시연 쪽의 시연 순서와 같다: 브리프 → 숫자의 근거(근거 서랍) → 숫자 바꿔 보기(반려 결과) → 반대 측 검증 →
기준 확인·확정 → 내려받기(메뉴와 Word 메모 첫 쪽). 에이전트의 판단 쪽에는 조사 과정 탭의 맨 위 한 줄과 계획 변경 앞뒤 기록을 찍는다.
칸의 가로세로 비에 맞춰 잘라 찍는다(발표 자료에서 글자가 크게 보이도록 좁은 화면 너비로 띄운다). Word 메모는 서버에서 내려받은 .docx 를
LibreOffice(soffice)로 PDF 로 바꿔 첫 쪽 위쪽을 그림으로 만든다. 숫자 바꿔 보기는 저장된 브리프의 문장 하나를 서버의 같은 대조에 넣어 보는
것이라 모델 호출도 파일 쓰기도 없다. 아직 없는 화면은 docs/finals/deck/data/manual.json 의 switches 에 찍는 법을 적고 on 을 true 로
바꾸면 같이 찍는다.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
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
MANUAL = ROOT / "docs" / "finals" / "deck" / "data" / "manual.json"
A_CELL = 549 / 690  # 화면 쪽(본문과 부록 화면) 한 줄 세 칸의 가로세로 비(deck.css .p5-one)


def port_busy(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


@contextmanager
def preview_server(app: Path, port: int, log_dir: Path | None = None):
    if port_busy(port):
        raise SystemExit(f"포트 {port} 가 이미 쓰이고 있다. 내 서버가 아니면 건드리지 않는다. 비운 뒤 다시 실행")
    env = dict(os.environ, DILIGENT_ACCESS_LOG="0", DILIGENT_PORT=str(port), DILIGENT_PUBLIC_PORT="0",
               DILIGENT_WARM="0", DILIGENT_FRESHNESS_REFRESH_S="0")
    log_dir = log_dir or ROOT / "deploy" / "preview" / "finals"
    log = open(log_dir / "serve.log", "w") if log_dir.is_dir() else subprocess.DEVNULL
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


def memo_page(base: str, out: Path) -> str:
    """서버에서 내려받은 Word 메모(.docx)의 첫 쪽 위쪽을 그림으로. LibreOffice 로 PDF 를 만들고 pdftoppm 으로 자른다."""
    if not shutil.which("soffice"):
        raise SystemExit("soffice(LibreOffice)가 없다. Word 메모 첫 쪽 그림을 만들 수 없다")
    tmp = out / "_memo"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    try:
        with urllib.request.urlopen(base + f"api/runs/{RUN}/export.docx", timeout=120) as r:
            (tmp / "memo.docx").write_bytes(r.read())
        subprocess.run(["soffice", f"-env:UserInstallation={(tmp / 'lo').as_uri()}", "--headless", "--convert-to", "pdf", "--outdir", str(tmp),
                        str(tmp / "memo.docx")], check=True, timeout=240, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        dpi, x, y, w = 192, 76, 84, 1436  # A4 한 쪽은 192dpi 에서 1588×2246px. 왼쪽·위 여백을 조금 잘라 낸다
        subprocess.run(["pdftoppm", "-png", "-r", str(dpi), "-f", "1", "-l", "1", "-singlefile", "-x", str(x), "-y", str(y), "-W", str(w),
                        "-H", str(round(w / A_CELL)), str(tmp / "memo.pdf"), str(out / "memo")], check=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return f"api/runs/{RUN}/export.docx 를 LibreOffice 로 연 첫 쪽 위쪽"


def shoot(base: str, out: Path) -> list[dict]:
    from playwright.sync_api import sync_playwright
    out.mkdir(parents=True, exist_ok=True)
    made = []

    def save(name: str, target, what: str, **kw) -> None:
        path = out / f"{name}.png"
        target.screenshot(path=str(path), **kw)
        made.append({"name": name, "what": what})
        print(f"  {path.name}: {what}")

    def top(box: dict, aspect: float, x0: float = 0, y0: float = 0, width: float | None = None) -> dict:
        """box 의 왼쪽 위(x0, y0 만큼 안쪽)에서 aspect 비로 자를 영역."""
        w = width or box["width"] - x0
        return {"x": box["x"] + x0, "y": box["y"] + y0, "width": w, "height": w / aspect}

    switches = (json.loads(MANUAL.read_text(encoding="utf-8")).get("switches") or {}) if MANUAL.exists() else {}
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=CHROME, args=["--font-render-hinting=none"])
        # 1 브리프: 판정 카드 위쪽(권고, 요약, 근거 번호). 좁은 화면 너비라 카드가 한 칸 너비에 가깝다
        pg = b.new_page(viewport={"width": 700, "height": 1100}, device_scale_factor=2)
        pg.goto(base + f"#/runs/{RUN}")
        settle(pg)
        pg.evaluate("window.scrollTo(0, 0)")
        pg.wait_for_timeout(300)
        save("brief", pg, f"#/runs/{RUN} 판정 카드 위쪽", full_page=True, clip=top(pg.locator("section.verdict").first.bounding_box(), A_CELL))
        pg.close()
        # 2 숫자의 근거: E23 서랍의 제목과 근거 계보(신호 → 가정 판정 → E23 → E9 → 13F 공시 원문)
        pg = b.new_page(viewport={"width": 1440, "height": 1100}, device_scale_factor=2)
        pg.goto(base + f"#/runs/{RUN}?ev=E23")          # 주소로 근거 서랍을 연다(E23 을 인용한 신호 카드는 접혀 있다)
        settle(pg)
        pg.locator("aside.drawer.evd .evd-title").first.wait_for(timeout=15000)
        pg.wait_for_timeout(1500)
        title = pg.locator("aside.drawer.evd .evd-title").first.bounding_box()
        drawer = pg.locator("aside.drawer.evd").first.bounding_box()
        save("lineage", pg, f"#/runs/{RUN} 근거 E23 서랍(제목과 근거 계보)",
             clip={"x": drawer["x"], "y": title["y"] - 22, "width": drawer["width"], "height": drawer["width"] / A_CELL})
        pg.keyboard.press("Escape")
        pg.wait_for_timeout(600)
        # 6 내려받기 메뉴
        pg.evaluate("window.scrollTo(0, 0)")
        pg.locator("header.run-head .dl-trigger").first.click()
        pg.wait_for_timeout(800)
        m = pg.locator(".dl-menu").first.bounding_box()
        t = pg.locator("header.run-head .dl-trigger").first.bounding_box()
        x0, y0 = min(m["x"], t["x"]), min(m["y"], t["y"]) - 8
        x1, y1 = max(m["x"] + m["width"], t["x"] + t["width"]), m["y"] + m["height"]
        save("export", pg, "브리프 내려받기 메뉴", clip={"x": x0 - 8, "y": y0, "width": x1 - x0 + 16, "height": y1 - y0 + 8})
        pg.keyboard.press("Escape")
        # 4 반대 측 검증: 운용자산 감소 신호(S5) 카드의 왼쪽 단(판정, 반대 측이 낮춘 이유, 짚은 추론 오류)
        pg.evaluate("window.scrollTo(0, 0)")
        pg.wait_for_timeout(300)
        pg.close()
        # 신호 카드는 첫 건만 펴져 있다. 주소의 ?at= 으로 S5 를 가리켜 펴고, 좁은 화면(한 줄씩 쌓이는 배치)에서 카드 위쪽을 찍는다
        pg = b.new_page(viewport={"width": 720, "height": 1100}, device_scale_factor=2)
        pg.goto(base + f"#/runs/{RUN}?at=sig-S5")
        settle(pg)
        pg.locator("#sig-S5 .bf-red").first.wait_for(timeout=15000)
        pg.evaluate("window.scrollTo(0, 0)")
        pg.wait_for_timeout(2200)                       # 가리킨 자리를 짚는 움직임이 끝난 뒤
        card = pg.locator("#sig-S5").first.bounding_box()
        save("redteam", pg, f"#/runs/{RUN} 신호 S5 카드(반대 측 검증)", full_page=True, clip=top(card, A_CELL))
        pg.close()
        # 3 숫자 바꿔 보기: 숫자 대조 내역 서랍의 '숫자를 바꿔 직접 확인'에서 예시 값을 눌러 반려 결과가 나온 상태
        pg = b.new_page(viewport={"width": 1440, "height": 1100}, device_scale_factor=2)
        pg.goto(base + f"#/runs/{RUN}?numbers=try")
        settle(pg)
        example = pg.locator(".grd-try .grd-try-link", has_text="예시")
        try:
            example.first.wait_for(timeout=15000)
        except Exception:
            raise SystemExit("숫자를 바꿔 직접 확인 구획에 예시 값이 없다(앱 루트가 그 화면이 들어간 커밋인지 확인)")
        example.first.click()
        badge = pg.locator(".grd-try-out .grd-try-badge").first
        badge.wait_for(timeout=15000)
        if "반려" not in badge.inner_text():
            raise SystemExit(f"예시 값의 대조 결과가 반려가 아니다: {badge.inner_text()!r}")
        pg.wait_for_timeout(500)
        sent = pg.locator(".grd-try .grd-try-sentence").first.bounding_box()
        drawer = pg.locator("aside.drawer.grd").first.bounding_box()
        clip = {"x": drawer["x"], "y": sent["y"] - 14, "width": drawer["width"], "height": drawer["width"] / A_CELL}
        if clip["y"] + clip["height"] > 1100:
            raise SystemExit("숫자 바꿔 보기 결과가 화면 아래로 넘어가 한 장에 찍을 수 없다")
        save("try", pg, f"#/runs/{RUN}?numbers=try 에서 예시 값을 눌러 반려된 결과", clip=clip)
        pg.close()
        # 5 기준 확인·확정: 좁은 화면(한 줄씩 쌓이는 배치)에서 펼친 패널의 머리글과 첫 가정, 그리고 맨 아래 확정 단추
        pg = b.new_page(viewport={"width": 640, "height": 900}, device_scale_factor=2)
        pg.goto(base + f"#/runs/{RUN}/assumptions")
        settle(pg)
        pg.get_by_text("기준 확인하기").first.click()
        pg.wait_for_timeout(1200)
        pg.evaluate("window.scrollTo(0, 0)")
        pg.wait_for_timeout(300)
        box = pg.locator("#asm-confirm").first.bounding_box()
        save("confirm", pg, f"#/runs/{RUN}/assumptions 기준 확인·확정(머리글과 첫 가정)", full_page=True, clip=top(box, A_CELL))
        go = pg.locator("#asm-confirm .cf-foot button").last.bounding_box()
        save("confirm_go", pg, f"#/runs/{RUN}/assumptions 기준 확인·확정의 확정 단추", full_page=True,
             clip={"x": go["x"] - 10, "y": go["y"] - 8, "width": go["width"] + 20, "height": go["height"] + 16})
        pg.close()
        # 에이전트의 판단 쪽: 조사 과정 탭의 맨 위 한 줄과, 계획을 바꾼 자리의 앞 두 줄·뒤 두 줄
        pg = b.new_page(viewport={"width": 1100, "height": 900}, device_scale_factor=2)
        pg.goto(base + f"#/runs/{RUN}/activity")
        settle(pg)
        pg.locator(".act .act-plan.is-change").first.wait_for(timeout=15000)
        pg.evaluate("window.scrollTo(0, 0)")
        pg.wait_for_timeout(400)
        save("decided", pg.locator(".act-decided").first, f"#/runs/{RUN}/activity 맨 위 한 줄(도구 호출, 계획 변경, 반대 측이 낮춘 신호)")
        around = pg.evaluate("""() => {
            const ch = document.querySelector('.act .act-plan.is-change');
            const rows = [...ch.parentElement.children];
            const i = rows.indexOf(ch);
            const a = rows[Math.max(0, i - 2)].getBoundingClientRect(), z = rows[Math.min(rows.length - 1, i + 2)].getBoundingClientRect();
            const box = ch.parentElement.getBoundingClientRect();
            return { x: box.left + scrollX, y: a.top + scrollY, width: box.width, height: z.bottom - a.top };
        }""")
        save("plan", pg, f"#/runs/{RUN}/activity 계획 변경과 그 앞뒤 두 줄", full_page=True,
             clip={"x": around["x"] - 4, "y": around["y"] - 8, "width": around["width"] + 8, "height": around["height"] + 16})
        pg.close()
        # 아직 없는 화면: manual.json 의 switches 에서 켠 것만
        for name, sw in switches.items():
            if not sw.get("on") or "capture" not in sw:  # 캡처가 없는 스위치(문구만 바꾸는 것)는 건너뛴다
                continue
            c = sw.get("capture") or {}
            if not (c.get("name") and c.get("selector")):
                raise SystemExit(f"manual.json switches[{name}] 가 켜져 있는데 capture 의 name·selector 가 비어 있다")
            pg = b.new_page(viewport={"width": int(c.get("viewport_width") or 1000), "height": 900}, device_scale_factor=2)
            pg.goto(base + (c.get("hash") or "").replace("{run}", RUN))
            settle(pg)
            if c.get("click"):
                pg.locator(c["click"]).first.click()
                pg.wait_for_timeout(1200)
            what = f"{(c.get('hash') or '').replace('{run}', RUN)} {c['selector']} · {sw.get('label') or name}"
            if c.get("until"):  # selector 의 위부터 until 의 아래까지(같은 너비)
                a, z = pg.locator(c["selector"]).first.bounding_box(), pg.locator(c["until"]).first.bounding_box()
                if not a or not z:
                    raise SystemExit(f"manual.json switches[{name}] 의 selector·until 요소를 화면에서 찾지 못했다")
                sy = pg.evaluate("window.scrollY")
                x0, x1 = min(a["x"], z["x"]), max(a["x"] + a["width"], z["x"] + z["width"])
                save(c["name"], pg, what + f" ~ {c['until']}", full_page=True,
                     clip={"x": x0 - 8, "y": a["y"] + sy - 8, "width": x1 - x0 + 16, "height": z["y"] + z["height"] - a["y"] + 16})
            else:
                save(c["name"], pg.locator(c["selector"]).first, what)
            pg.close()
        b.close()
    # 6 내려받은 Word 메모의 첫 쪽
    what = memo_page(base, out)
    made.append({"name": "memo", "what": what})
    print(f"  memo.png: {what}")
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
    with preview_server(app, a.port, out.parent.parent) as base:
        made = shoot(base, out)
    (out / "shots.json").write_text(json.dumps({"captured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                                "server": f"diligent.serve @ 127.0.0.1:{a.port} (앱 루트, 읽기 전용)",
                                                "run": RUN, "shots": made}, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
