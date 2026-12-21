"""결선 발표 자료 빌드: 화면 캡처 → 숫자·시연 주소 묶기 → Chromium 으로 PDF(1920×1080) → 검사 → 쪽마다 PNG.

  uv run --no-project --with playwright --with segno --with pypdf python scripts/finals_deck/build.py [--allow-placeholders]
      [--keep-optional] [--no-capture] [--collect] [--out 폴더] [--port 번호]

기본은 엄격 빌드다. 채울 자리(data/manual.json 의 placeholder)가 남았거나, 빠진 숫자·캡처, 쪽 밖으로 넘친 요소, Pretendard 가 아닌 글꼴,
허용하지 않은 주소가 있으면 멈춘다. --allow-placeholders 는 채울 자리를 주황 점선 칸으로 그린 작업본을 만든다(다른 검사는 그대로).
--collect 는 먼저 숫자를 다시 모은다(scripts/finals_deck/collect_facts.py, 앱 루트의 .venv 로). --no-capture 는 지난 캡처를 다시 쓴다.
--out 은 결과 폴더, --port 는 화면 캡처용 미리보기 서버 포트를 바꾼다(기본은 capture.py 의 값).

값이 아직 없는 쪽: deck.html 에서 data-needs 로 필요한 값을 밝힌 쪽(사후 적중 시험)은 그 값이 채울 자리로 남아 있으면 빠지고
쪽 번호·부록 번호·평가 색인이 남은 쪽 순서로 매겨진다(엄격 빌드와 작업본 모두). 값이 채워지면 다음 빌드에서 그 쪽이 들어온다.
--allow-placeholders --keep-optional 은 그 쪽을 채울 자리째 남겨 미리 본다. 뺀 쪽과 꺼 둔 캡처 자리(manual.json 의 switches)는
build_report.json 에 적는다.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from common import CHROME, ROOT, app_root, mask, resolve_url  # noqa: E402

DECK = ROOT / "docs" / "finals" / "deck"
SOURCES = [DECK, HERE]  # 저장소에 올리는 발표 자료 소스(유출 검사 대상)
FONT_URL = "https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/packages/pretendard/dist/public/static/alternative/Pretendard-{w}.ttf"
FONT_WEIGHTS = ("Regular", "Medium", "SemiBold", "Bold", "ExtraBold")
W, H = 1920, 1080


def fonts(dst: Path, app: Path) -> None:
    """Chromium 은 TrueType 글꼴만 이름을 살려 PDF 에 넣는다. 앱 루트의 기획서 글꼴을 쓰고 없으면 내려받는다."""
    dst.mkdir(parents=True, exist_ok=True)
    for w in FONT_WEIGHTS:
        name = f"Pretendard-{w}.ttf"
        if (dst / name).exists():
            continue
        for cand in (ROOT / "docs" / "proposal" / "deck" / "fonts" / name, app / "docs" / "proposal" / "deck" / "fonts" / name):
            if cand.exists():
                shutil.copy2(cand, dst / name)
                break
        else:
            print(f"글꼴 내려받기: {FONT_URL.format(w=w)}")
            with urllib.request.urlopen(FONT_URL.format(w=w), timeout=60) as r, open(dst / name, "wb") as f:
                shutil.copyfileobj(r, f)


def demo_block(manual: dict, app: Path) -> tuple[dict | None, list[str]]:
    import segno
    d = manual.get("demo") or {}
    url, problems = resolve_url(d.get("url", ""), app)
    if not url:
        return None, problems
    qr = segno.make(url, error="m")
    svg = qr.svg_inline(scale=10, border=0, dark="#0a0b0d", omitsize=True)  # viewBox 만 둔다: 쪽마다 CSS 로 정한 크기에 맞춰 통째로 줄어든다
    return {"url": url, "qr_svg": svg, "host": d.get("host")}, []


def stage(build: Path, app: Path, demo: dict | None, options: dict) -> None:
    build.mkdir(parents=True, exist_ok=True)
    for f in ("deck.html", "deck.css", "deck.js"):
        shutil.copy2(DECK / f, build / f)
    shutil.copy2(ROOT / "web" / "assets" / "css" / "tokens.css", build / "tokens.css")
    fonts(build / "fonts", app)
    facts = json.loads((DECK / "data" / "facts.json").read_text(encoding="utf-8"))
    manual = json.loads((DECK / "data" / "manual.json").read_text(encoding="utf-8"))
    manual.pop("demo", None)  # 주소 틀은 빌드 결과에 싣지 않는다(채운 주소만 demo 로)
    data = {"facts": facts, "manual": manual, "demo": demo, "options": options}
    (build / "data.js").write_text("window.DECK_DATA = " + json.dumps(data, ensure_ascii=False) + ";\n", encoding="utf-8")
    html = (build / "deck.html").read_text(encoding="utf-8")
    (build / "deck.html").write_text(html.replace('<script src="deck.js"></script>', '<script src="data.js"></script>\n<script src="deck.js"></script>'), encoding="utf-8")


def render(build: Path, pdf: Path) -> dict:
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=CHROME, args=["--font-render-hinting=none", "--allow-file-access-from-files"])
        pg = b.new_page(viewport={"width": W, "height": H})
        msgs: list[str] = []
        pg.on("console", lambda m: msgs.append(f"{m.type}: {m.text}") if m.type in ("error", "warning") else None)
        pg.on("pageerror", lambda e: msgs.append(f"pageerror: {e}"))
        pg.goto((build / "deck.html").as_uri())
        pg.wait_for_function("window.__deckReady === true", timeout=60000)
        rep = pg.evaluate("window.__deckReport")
        pg.emulate_media(media="print")
        pg.pdf(path=str(pdf), width=f"{W}px", height=f"{H}px", print_background=True, prefer_css_page_size=True)
        b.close()
    rep["console"] = msgs
    return rep


def pdf_checks(pdf: Path, demo: dict | None) -> list[str]:
    from pypdf import PdfReader
    errs: list[str] = []
    r = PdfReader(str(pdf))
    for i, page in enumerate(r.pages, 1):
        mb = page.mediabox
        if abs(float(mb.width) - W * 0.75) > 1 or abs(float(mb.height) - H * 0.75) > 1:
            errs.append(f"{i}쪽 크기 {float(mb.width)}×{float(mb.height)}pt(1920×1080px 가 아님)")
    # 글꼴: Pretendard 만
    out = subprocess.run(["pdffonts", str(pdf)], capture_output=True, text=True).stdout.splitlines()[2:]
    names = sorted({ln.split()[0] for ln in out if ln.strip()})
    bad = [n for n in names if "Pretendard" not in n]
    if bad:
        errs.append(f"Pretendard 가 아닌 글꼴: {bad}")
    # 주소: 시연 주소(접근 코드 포함)만
    allowed = {demo["url"]} if demo else set()
    uris = set()
    for page in r.pages:
        for a in page.get("/Annots") or []:
            o = a.get_object()
            act = o.get("/A")
            if act and act.get_object().get("/URI"):
                uris.add(str(act.get_object()["/URI"]))
    text = subprocess.run(["pdftotext", "-layout", str(pdf), "-"], capture_output=True, text=True).stdout
    flat = re.sub(r"\s+", "", text)
    url_re = r"https?://[A-Za-z0-9._~:/?#\[\]@!$&*+,;=%-]+"
    in_lines = set(re.findall(url_re, text))               # 줄 안에서 공백으로 끊긴 그대로의 주소
    glued = set(re.findall(url_re, flat))                  # 줄바꿈된 주소도 잇되 한글에서 끊는다
    for u in sorted(uris | in_lines | glued):
        if u in allowed:
            continue
        # 공백을 지우며 주소 뒤에 다음 줄의 영문 글자가 붙은 것(예: 주소 바로 아래가 'DiliGent'): 한 줄에 온전한 허용 주소가 따로 있으면 같은 주소다
        if u in glued and any(u.startswith(a) and a in in_lines for a in allowed):
            continue
        # 줄이 바뀌며 앞부분만 남은 허용 주소
        if u in in_lines and any(a.startswith(u) for a in allowed) and any(g in allowed or any(g.startswith(a) for a in allowed) for g in glued):
            continue
        errs.append(f"허용하지 않은 주소: {mask(u)}")
    return errs + [f"_TEXT_PLACEHOLDER:{flat.count('PLACEHOLDER')}"]


def leak_check(app: Path) -> list[str]:
    """저장소에 올리는 발표 자료 소스에서 .env 값이나 금지 낱말이 나온 곳(값은 적지 않는다)."""
    sys.path.insert(0, str(ROOT / "scripts"))
    from make_readonly_site import FORBIDDEN, sensitive_values
    needles = {v.encode(): k for v, k in sensitive_values(app / ".env").items()}
    needles.update({w.encode(): w for w in FORBIDDEN})
    hits = []
    for base in SOURCES:
        for p in sorted(base.rglob("*")):
            if not p.is_file() or "__pycache__" in p.parts:
                continue
            blob = p.read_bytes()
            for n, k in needles.items():
                if n in blob:
                    hits.append(f"{p.relative_to(ROOT)} ({k})")
    return hits


def pngs(pdf: Path, out: Path) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("slide-*.png"):
        old.unlink()
    subprocess.run(["pdftoppm", "-png", "-r", "96", str(pdf), str(out / "slide")], check=True)
    files = sorted(out.glob("slide-*.png"))
    return files


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--allow-placeholders", action="store_true")
    ap.add_argument("--keep-optional", action="store_true", help="작업본에서 값이 아직 없는 쪽(data-needs)을 채울 자리째 남겨 미리 본다")
    ap.add_argument("--no-capture", action="store_true")
    ap.add_argument("--collect", action="store_true")
    ap.add_argument("--out")
    ap.add_argument("--port", type=int, help="화면 캡처용 미리보기 서버 포트(기본은 capture.py 의 값)")
    a = ap.parse_args()
    if a.keep_optional and not a.allow_placeholders:
        ap.error("--keep-optional 은 --allow-placeholders 와 함께 쓴다(엄격 빌드에는 채울 자리가 남을 수 없다)")
    app = app_root()
    out = Path(a.out).resolve() if a.out else app / "deploy" / "preview" / "finals"
    out.mkdir(parents=True, exist_ok=True)
    build = out / "build"
    if a.collect:
        subprocess.run([str(app / ".venv" / "bin" / "python"), str(HERE / "collect_facts.py")], cwd=ROOT, check=True)
    manual = json.loads((DECK / "data" / "manual.json").read_text(encoding="utf-8"))
    demo, problems = demo_block(manual, app)
    if problems:
        print("시연 주소:", "; ".join(problems))
        if not a.allow_placeholders:
            print("엄격 빌드는 시연 주소가 있어야 한다", file=sys.stderr)
            return 2
    shots = build / "shots"
    if a.no_capture:
        if not shots.is_dir():
            print("--no-capture 인데 지난 캡처가 없다", file=sys.stderr)
            return 2
        keep = out / ".shots_keep"
        shutil.rmtree(keep, ignore_errors=True)
        shutil.copytree(shots, keep)
    shutil.rmtree(build, ignore_errors=True)
    stage(build, app, demo, {"keep_optional": a.allow_placeholders and a.keep_optional})
    if a.no_capture:
        shutil.copytree(out / ".shots_keep", shots)
        shutil.rmtree(out / ".shots_keep", ignore_errors=True)
    else:
        subprocess.run([sys.executable, str(HERE / "capture.py"), "--out", str(shots)] + (["--port", str(a.port)] if a.port else []), check=True)
    name = "DiliGent_결선발표.pdf" if not a.allow_placeholders else "DiliGent_결선발표_작업본.pdf"
    pdf = out / name
    rep = render(build, pdf)
    errs: list[str] = []
    warn: list[str] = []
    if rep["missing"]:
        errs.append(f"빠진 숫자: {sorted(set(rep['missing']))}")
    if rep["shots_missing"]:
        errs.append(f"빠진 캡처: {rep['shots_missing']}")
    if rep["overflow"]:
        (errs if not a.allow_placeholders else warn).append(f"넘친 요소 {len(rep['overflow'])}개: {rep['overflow'][:8]}")
    if rep["console"]:
        warn.append(f"브라우저 경고: {rep['console'][:5]}")
    if rep["stale"]:
        warn.append(f"지난 값으로 남은 숫자: {rep['stale']}")
    checks = pdf_checks(pdf, demo)
    n_text_ph = int(checks.pop().split(":")[1])
    errs += checks
    phs = rep["placeholders"]
    if (phs or n_text_ph) and not a.allow_placeholders:
        errs.append(f"채울 자리 {len(phs)}개(PDF 글자 PLACEHOLDER {n_text_ph}개)")
    leaks = leak_check(app)
    if leaks:
        errs.append(f".env 값이 저장소 소스에 있음: {leaks}")
    files = pngs(pdf, out / "png")
    if errs and not a.allow_placeholders:  # 검사를 통과하지 못한 최종본 이름의 PDF 는 남기지 않는다(쪽 그림은 확인용으로 둔다)
        pdf.unlink(missing_ok=True)
    dropped = [o for o in rep.get("optional") or [] if o["dropped"]]
    kept = [o for o in rep.get("optional") or [] if not o["dropped"]]
    off = [w for w in rep.get("switches") or [] if not w["on"]]
    summary = {"built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "pdf": str(pdf) if pdf.exists() else None, "pages": rep["pages"],
               "slides": rep.get("titles"), "optional": rep.get("optional") or [], "switches": rep.get("switches") or [],
               "strict": not a.allow_placeholders, "placeholders": phs, "pdf_text_placeholders": n_text_ph,
               "overflow": rep["overflow"], "warnings": warn, "errors": errs, "png": [str(f) for f in files],
               "demo_link": mask(demo["url"]) if demo else None, "leak_check": "ok" if not leaks else leaks}
    (out / "build_report.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"PDF: {pdf} ({rep['pages']}쪽)" if pdf.exists() else f"PDF: 검사 실패로 {pdf.name} 을 지웠다(쪽 그림은 남김)")
    print(f"PNG: {out / 'png'} ({len(files)}장)")
    print(f"시연 주소: {summary['demo_link']}")
    print(f"유출 검사(저장소 소스 {', '.join(str(s.relative_to(ROOT)) for s in SOURCES)}): {'통과' if not leaks else '실패'}")
    for o in dropped:
        print(f"뺀 쪽: [{o['slide']}] 아직 없는 값 {', '.join(o['unmet'])}")
    for o in kept:
        print(f"값이 없어도 남긴 쪽(작업본): [{o['slide']}] 아직 없는 값 {', '.join(o['unmet'])}")
    for w in off:
        print(f"꺼 둔 자리: {w['label']} ({w['name']})")
    if phs:
        print(f"채울 자리 {len(phs)}개:")
        for p in phs:
            print(f"  - [{p['slide']}] {p['label']} ({p['key']})")
    for w in warn:
        print("주의:", w)
    for e in errs:
        print("오류:", e, file=sys.stderr)
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
