"""frame.pdf(공식 양식) + deck.html(내용) → 최종 PDF + 쪽별 PNG

    uv run --no-project --with pypdf --with playwright python scripts/deck/render.py \
        --frame work/frame.pdf --out proposal.pdf [--theme orange|cobalt] [--allow-placeholders]
        [--png-dir work/png] [--compare-theme cobalt --compare-pages 1-4]

하는 일
  1. deck.html 을 Chromium 으로 열어 data.json 을 넣고 PDF 로 찍는다(쪽마다 13.333 × 7.5in, 배경 투명, 글자는 벡터).
  2. 쪽마다 frame.pdf 위에 겹친다(pypdf).
  3. 검수: 12쪽, 960 × 540pt, 글꼴은 Pretendard 계열만, 20MB 이하, 주소는 접근 코드를 채운 기획서 링크 하나만.
     자리 표시가 남아 있으면 실패한다(--allow-placeholders 로만 통과). 두 가지로 본다: 화면(DOM)에 그려진 자리 표시 블록,
     그리고 PDF 에서 뽑은 글자의 PLACEHOLDER(글자 사이가 벌어져 뽑혀도 잡도록 공백을 무시하고 찾는다).
     실패하면 결과물을 <이름>.FAILED.pdf 로 남기고 --out 경로에는 두지 않는다.
  4. pdftoppm 으로 쪽별 PNG(80dpi)와 축소판(30dpi)을 만든다.
  5. --compare-theme 을 주면 그 테마로 일부 쪽을 한 번 더 찍어 나란히 놓은 비교 그림을 만든다.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

from pypdf import PageObject, PdfReader, PdfWriter, Transformation

import demo_link  # 같은 폴더(scripts/deck): 기획서 링크의 접근 코드 채우기·가리기

ROOT = Path(__file__).resolve().parents[2]
DECK = ROOT / "docs" / "proposal" / "deck"
FONT_URL = "https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/packages/pretendard/dist/public/static/alternative/Pretendard-{w}.ttf"
FONT_WEIGHTS = ("Regular", "Medium", "SemiBold", "Bold", "ExtraBold")
PAGES, PAGE_W, PAGE_H = 12, 960.0, 540.0
MAX_BYTES = 20 * 1024 * 1024


def ensure_fonts() -> None:
    """Chromium 은 TrueType 글꼴만 이름을 살려 PDF 에 넣는다(OTF/WOFF2 는 이름 없는 Type 3 가 된다).
    그래서 Pretendard 의 TTF 판을 deck/fonts 에 둔다. 없으면 내려받는다."""
    d = DECK / "fonts"
    d.mkdir(parents=True, exist_ok=True)
    for w in FONT_WEIGHTS:
        f = d / f"Pretendard-{w}.ttf"
        if f.exists() and f.stat().st_size > 1_000_000:
            continue
        url = FONT_URL.format(w=w)
        print(f"글꼴 내려받기: {url}")
        try:
            with urllib.request.urlopen(url, timeout=60) as r, open(f, "wb") as out:
                shutil.copyfileobj(r, out)
        except Exception as e:  # 오프라인이면 설치된 글꼴로 찍히지만 글꼴 검사에서 걸린다
            print(f"warn: 글꼴을 받지 못함({e}). 시스템에 설치된 Pretendard 로 대신 찍는다", file=sys.stderr)


def print_content(html: Path, data: dict, theme: str, out_pdf: Path) -> dict:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        # 글자 사이 벌어짐 방지: 리눅스 헤드리스 Chromium 은 글꼴 힌팅을 켠 채로 글자 폭을 화면 픽셀에 맞춰 반올림해 배치한다.
        # PDF 에는 힌팅 없는 글자 모양이 들어가므로 반올림 오차가 'Salesf orce' 같은 틈으로 보이고 pdftotext 도 낱말을 끊는다.
        # 힌팅을 끄면 글자 폭을 반올림하지 않는다(장치 배율과는 무관함을 시험으로 확인).
        browser = p.chromium.launch(args=["--font-render-hinting=none"])
        page = browser.new_page()
        page.add_init_script(f"window.DECK_DATA = {json.dumps(data, ensure_ascii=False)}; "
                             f"window.DECK_PARAMS = {json.dumps({'theme': theme})};")
        page.goto(html.resolve().as_uri())
        page.wait_for_function("window.DECK_READY === true", timeout=60_000)
        err = page.evaluate("window.DECK_ERROR || null")
        if err:
            browser.close()
            raise SystemExit(f"deck.js 오류:\n{err}")
        report = page.evaluate("window.DECK_REPORT")
        page.pdf(path=str(out_pdf), width="13.333in", height="7.5in", print_background=True, prefer_css_page_size=True)
        browser.close()
    return report


def overlay(frame_pdf: Path, content_pdf: Path, out_pdf: Path, pages: list[int] | None = None, author: str = "DiliGent") -> None:
    frame, content = PdfReader(str(frame_pdf)), PdfReader(str(content_pdf))
    if len(frame.pages) != len(content.pages):
        raise SystemExit(f"쪽 수가 다르다: 양식 {len(frame.pages)}쪽, 내용 {len(content.pages)}쪽")
    w = PdfWriter(clone_from=str(frame_pdf))
    for i, page in enumerate(w.pages):
        c = content.pages[i]
        sx = float(page.mediabox.width) / float(c.mediabox.width)
        sy = float(page.mediabox.height) / float(c.mediabox.height)
        page.merge_transformed_page(c, Transformation().scale(sx, sy))
    if pages:
        keep = set(pages)
        for i in reversed(range(len(w.pages))):
            if i + 1 not in keep:
                del w.pages[i]
    w.add_metadata({"/Title": "DiliGent 예선 기획서", "/Author": author or "DiliGent", "/Creator": "DiliGent",
                    "/Producer": "DiliGent deck pipeline (LibreOffice + Chromium + pypdf)"})
    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    with open(out_pdf, "wb") as f:
        w.write(f)


def lint_html(html: Path) -> list[str]:
    """HTML 에 손으로 적은 숫자가 있는지 본다. 숫자는 data-b 로 data.json 에서 가져와야 한다.
    허용: 서식 이름(13F, 13(f), Form ADV Part 1, Item 5.F), 단계 번호 원(no-circle) 안의 숫자."""
    from html.parser import HTMLParser

    class Scan(HTMLParser):
        def __init__(self):
            super().__init__()
            self.stack: list[tuple[str, str]] = []
            self.skip = 0
            self.hits: list[str] = []

        def handle_starttag(self, tag, attrs):
            self.stack.append((tag, dict(attrs).get("class") or ""))
            self.skip += tag in ("script", "style")

        def handle_endtag(self, tag):
            while self.stack:
                t, _ = self.stack.pop()
                self.skip -= t in ("script", "style")
                if t == tag:
                    break

        def handle_data(self, data):
            if self.skip or (self.stack and "no-circle" in self.stack[-1][1]):
                return
            if re.search(r"\d", re.sub(r"13F|13\(f\)|Part \d|Item \d+(?:\.[A-Z])?|N-PORT", "", data)):
                self.hits.append(f"{self.getpos()[0]}행: {data.strip()[:60]}")

    scan = Scan()
    scan.feed(html.read_text(encoding="utf-8"))
    return scan.hits


def font_names(pdf: Path) -> list[str] | None:
    if not shutil.which("pdffonts"):
        return None
    out = subprocess.run(["pdffonts", str(pdf)], capture_output=True, text=True, check=True).stdout.splitlines()[2:]
    return [ln[:37].strip() for ln in out if ln.strip()]


URL_RE = re.compile(r"(?:https?://)?(?:[a-z0-9-]+\.)+(?:app|com|kr|gov|io|net|org|dev|ai|co|me|sh|xyz|site|page|cloud)\b[^\s)]*"
                    r"|localhost(?::\d+)?|\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b", re.I)


def demo_link_info() -> dict:
    """기획서의 유일한 주소: facts.json demo.url 주소 틀을 .env·환경 변수의 접근 코드로 채운 것.
    {template, host, key, url(채운 주소 또는 None), problems}. 채운 주소는 로그에 쓰지 않는다(mask)."""
    try:
        demo = json.loads((DECK / "facts.json").read_text(encoding="utf-8")).get("demo") or {}
    except Exception:  # noqa: BLE001
        demo = {}
    url, problems = demo_link.resolve(demo.get("url"))
    return {"template": demo.get("url"), "host": (demo.get("host") or host_of(demo.get("url") or "")).lower(),
            "key": demo.get("query_key") or "k", "url": url, "problems": problems}


def url_ok(u: str, link: dict, *, exact_scheme: bool) -> bool:
    """허용: 이 호스트에 ?k=<접근 코드> 하나만 붙은 주소. 화면 글자는 https:// 를 빼고 써도 되고, 링크는 채운 주소와 글자까지 같아야 한다."""
    if not link.get("url"):
        return False
    s = (u or "").strip()
    if exact_scheme:
        return s == link["url"]
    s = re.sub(r"^https?://", "", s, flags=re.I).rstrip(".,;:·")
    return s.lower().startswith(link["host"]) and s == re.sub(r"^https?://", "", link["url"], flags=re.I)


def bad_urls(text: str, link: dict) -> list[str]:
    """글자 속 주소 가운데 허용하지 않는 것(다른 호스트, 접근 코드 없는 주소, 다른 경로·질의)."""
    return sorted({m.group(0) for m in URL_RE.finditer(text or "") if not url_ok(m.group(0), link, exact_scheme=False)})


def host_of(u: str) -> str:
    u = re.sub(r"^https?://", "", (u or "").strip(), flags=re.I)
    return u.split("/")[0].split("?")[0].rstrip(".,;:·").lower()


def attach_demo_link(data: dict, link: dict) -> list[str]:
    """빌드 때만: 링크 주소·화면 글자·QR 을 data 에 넣는다(data.json 파일은 그대로 둔다). 돌려주는 값은 문제 목록."""
    demo = (data.get("facts") or {}).setdefault("demo", {})
    problems = list(link["problems"])
    if link["url"]:
        demo["url"] = link["url"]
        demo["display"] = re.sub(r"^https?://", "", link["url"], flags=re.I)
    else:
        demo["url"] = None  # 링크를 달지 않는다
        demo["display"] = "PLACEHOLDER(접근 코드)"
    data["qr"] = None
    f = DECK / "qr_demo.json"
    if link["url"]:
        q = json.loads(f.read_text(encoding="utf-8")) if f.exists() else None
        if q and q.get("url_template") == link["template"] and q.get("url_sha256") == demo_link.digest(link["url"]):
            data["qr"] = q
        else:
            problems.append("qr_demo.json 이 없거나 지금 주소와 다름(make_qr.py 다시 실행)")
    return problems


def check(pdf: Path, allow_placeholders: bool, report: dict, link: dict) -> tuple[list[str], list[str]]:
    fatal, warn = [], []
    r = PdfReader(str(pdf))
    if len(r.pages) != PAGES:
        fatal.append(f"쪽 수 {len(r.pages)} (12쪽이어야 함)")
    for i, pg in enumerate(r.pages, start=1):
        w, h = float(pg.mediabox.width), float(pg.mediabox.height)
        if abs(w - PAGE_W) > 0.5 or abs(h - PAGE_H) > 0.5:
            fatal.append(f"{i}쪽 크기 {w:.1f} × {h:.1f}pt (960 × 540 이어야 함)")
    texts = [pg.extract_text() or "" for pg in r.pages]
    ph_word = re.compile(r"\s*".join("PLACEHOLDER"))
    ph_pages = [i for i, t in enumerate(texts, start=1) if ph_word.search(t)]
    if ph_pages:
        msg = f"PDF 글자에 PLACEHOLDER 가 남은 쪽: {', '.join(map(str, ph_pages))}"
        (warn if allow_placeholders else fatal).append(msg)
    if report.get("placeholders"):
        msg = f"그려진 자리 표시 {len(report['placeholders'])}곳(아래 목록)"
        (warn if allow_placeholders else fatal).append(msg)
    # 주소: facts.json demo.url 을 접근 코드로 채운 주소(사용자 승인, 실제 서비스) 하나만 허용. 같은 호스트라도 접근 코드가 없거나
    # 다른 경로·질의가 붙으면 실패. 다른 주소는 글자든 링크든 실패. 메시지의 접근 코드는 가린다
    for i, t in enumerate(texts, start=1):
        bad = bad_urls(t, link)
        if bad:
            fatal.append(f"{i}쪽에 허용하지 않은 주소: {', '.join(bad)}")
    n_links = 0
    for i, pg in enumerate(r.pages, start=1):
        for a in pg.get("/Annots") or []:
            a = a.get_object()
            uri = ((a.get("/A") or {}).get("/URI")) if a.get("/A") else None
            if uri is None:
                continue
            n_links += 1
            if not url_ok(str(uri), link, exact_scheme=True):
                fatal.append(f"{i}쪽 링크 주소가 허용 목록 밖: {uri}")
    if link.get("url") and not n_links:
        warn.append("PDF 에 링크가 하나도 없음(2쪽 링크·10쪽 QR 확인)")
    names = font_names(pdf)
    if names is None:
        warn.append("pdffonts 가 없어 글꼴 검사를 건너뜀")
    else:
        bad = sorted({nm for nm in names if "Pretendard" not in nm})
        if bad:
            fatal.append(f"Pretendard 가 아닌 글꼴: {', '.join(bad)}")
    size = pdf.stat().st_size
    if size > MAX_BYTES:
        fatal.append(f"파일 크기 {size / 1e6:.1f}MB (20MB 이하여야 함)")
    if report.get("missing"):
        fatal.append("data.json 에 없는 값: " + ", ".join(sorted(set(report["missing"]))))
    # 화면(DOM)에 있는 라틴 낱말이 PDF 글자에서 그대로 나오는지: 끊겨 나오면 글자 배치가 어긋난 것(위 힌팅 설정 확인)
    words = set(report.get("latin_words") or [])
    if words:
        pdf_words = set(re.findall(r"[A-Za-z][A-Za-z0-9.'-]{3,}", " ".join(texts)))
        # 화면 쪽 낱말은 끝의 마침표·따옴표·붙임표를 떼고 모은다(deck.js). PDF 쪽도 같게 해야 'pytest.' 같은 문장 끝 낱말이 잘못 걸리지 않는다
        pdf_words |= {w.rstrip(".'-") for w in pdf_words}
        split = sorted(w for w in words if w not in pdf_words)
        if split:
            fatal.append(f"PDF 글자에서 끊긴 라틴 낱말 {len(split)}개(글자 사이 벌어짐): {', '.join(split[:12])}")
    for k, label in (("overflow", "넘침"), ("outside", "안전 영역 밖"), ("clipped", "글자 잘림")):
        for item in report.get(k, []):
            warn.append(f"{label}: {item}")
    return fatal, warn


def to_png(pdf: Path, out_dir: Path, prefix: str, dpi: int) -> None:
    if not shutil.which("pdftoppm"):
        print("warn: pdftoppm 이 없어 PNG 를 만들지 않음", file=sys.stderr)
        return
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob(f"{prefix}-*.png"):
        old.unlink()
    subprocess.run(["pdftoppm", "-png", "-r", str(dpi), str(pdf), str(out_dir / prefix)], check=True)


def side_by_side(a_pdf: Path, b_pdf: Path, out_pdf: Path, gap: float = 24.0) -> None:
    """두 PDF 의 같은 쪽을 좌우로 나란히 놓는다(테마 비교용)."""
    a, b = PdfReader(str(a_pdf)), PdfReader(str(b_pdf))
    w = PdfWriter()
    for pa, pb in zip(a.pages, b.pages):
        pw, ph = float(pa.mediabox.width), float(pa.mediabox.height)
        sheet = PageObject.create_blank_page(width=pw * 2 + gap, height=ph)
        sheet.merge_transformed_page(pa, Transformation().translate(0, 0))
        sheet.merge_transformed_page(pb, Transformation().translate(pw + gap, 0))
        w.add_page(sheet)
    with open(out_pdf, "wb") as f:
        w.write(f)


def parse_pages(spec: str) -> list[int]:
    out: list[int] = []
    for part in spec.split(","):
        if "-" in part:
            a, b = part.split("-")
            out += list(range(int(a), int(b) + 1))
        elif part.strip():
            out.append(int(part))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--frame", required=True, help="양식에서 만든 frame.pdf")
    ap.add_argument("--out", required=True, help="최종 PDF")
    ap.add_argument("--html", default=str(DECK / "deck.html"))
    ap.add_argument("--data", default=str(DECK / "data.json"))
    ap.add_argument("--theme", default="orange", choices=["orange", "cobalt"])
    ap.add_argument("--allow-placeholders", action="store_true")
    ap.add_argument("--png-dir", default=None, help="쪽별 PNG 를 둘 폴더(기본: 최종 PDF 옆 png/)")
    ap.add_argument("--compare-theme", default=None, choices=["orange", "cobalt"])
    ap.add_argument("--compare-pages", default="1-4")
    ap.add_argument("--strict", action="store_true", help="넘침·안전 영역 경고도 실패로 처리")
    ap.add_argument("--author", default="DiliGent", help="PDF 메타데이터의 작성자(제출용은 표지 팀명). 기본 DiliGent")
    a = ap.parse_args()

    out = Path(a.out).resolve()
    work = out.parent / (out.stem + "_work")
    work.mkdir(parents=True, exist_ok=True)
    png_dir = Path(a.png_dir).resolve() if a.png_dir else out.parent / "png"
    data = json.loads(Path(a.data).read_text(encoding="utf-8"))
    ensure_fonts()
    # 기획서 링크·QR: 주소 틀을 접근 코드로 채워 이번 빌드의 data 에만 넣는다(data.json 은 그대로, 접근 코드는 로그에 쓰지 않음)
    link = demo_link_info()
    link_problems = attach_demo_link(data, link)
    hide = lambda x: demo_link.mask(x, link.get("template"))  # noqa: E731

    content = work / f"content_{a.theme}.pdf"
    report = print_content(Path(a.html), data, a.theme, content)
    tmp = work / "merged.pdf"
    overlay(Path(a.frame), content, tmp, author=a.author)

    fatal, warn = check(tmp, a.allow_placeholders, report, link)
    for msg in link_problems:  # 접근 코드·QR 이 없으면 제출용 빌드는 실패, 작업본은 자리 표시로
        (warn if a.allow_placeholders else fatal).append(f"기획서 링크·QR: {msg}")
    if a.strict and any(w.startswith(("넘침", "안전 영역")) for w in warn):
        fatal.append("--strict: 넘침 또는 안전 영역 경고가 있다")
    for hit in lint_html(Path(a.html)):
        warn.append(f"HTML 에 손으로 적은 숫자: {hit}")
    for w in warn:
        print("warn:", hide(w))
    if report.get("placeholders"):
        print(f"자리 표시 {len(report['placeholders'])}곳:")
        for p in report["placeholders"]:
            print("   ", hide(p))
    failed = out.with_name(out.stem + ".FAILED.pdf")
    if fatal:
        shutil.copyfile(tmp, failed)
        if out.exists():
            out.unlink()
        for f in fatal:
            print("FAIL:", hide(f), file=sys.stderr)
        raise SystemExit(f"실패. 확인용 결과물: {failed}")
    if failed.exists():
        failed.unlink()
    shutil.copyfile(tmp, out)
    to_png(out, png_dir, "p", 80)
    to_png(out, png_dir, "t", 30)
    print(f"saved {out} ({out.stat().st_size / 1e6:.2f}MB, {PAGES}쪽) · PNG: {png_dir}")

    if a.compare_theme and a.compare_theme != a.theme:
        pages = parse_pages(a.compare_pages)
        alt_content = work / f"content_{a.compare_theme}.pdf"
        print_content(Path(a.html), data, a.compare_theme, alt_content)
        main_sub = work / f"{a.theme}_sub.pdf"
        alt_sub = work / f"{a.compare_theme}_sub.pdf"
        overlay(Path(a.frame), content, main_sub, pages)
        overlay(Path(a.frame), alt_content, alt_sub, pages)
        alt_out = out.with_name(f"{out.stem}.{a.compare_theme}.p{a.compare_pages}.pdf")
        shutil.copyfile(alt_sub, alt_out)
        cmp_pdf = work / "compare.pdf"
        side_by_side(main_sub, alt_sub, cmp_pdf)
        to_png(alt_sub, png_dir, a.compare_theme, 80)
        to_png(cmp_pdf, png_dir, f"compare_{a.theme}_vs_{a.compare_theme}", 60)
        print(f"saved {alt_out} · 비교 그림: {png_dir}/compare_{a.theme}_vs_{a.compare_theme}-*.png (왼쪽 {a.theme}, 오른쪽 {a.compare_theme})")


if __name__ == "__main__":
    main()
