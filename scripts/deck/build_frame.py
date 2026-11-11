"""공식 양식(12장) → frame.pptx

양식에서 남기는 것: 머리글과 머리 줄, 오른쪽 위 대회명, 바닥 줄, 쪽 번호, KIC 로고(마스터), 섹션 제목 글상자,
표지의 대회명·문서명·팀 표. 걷어내는 것: [작성방법] 상자, 안쪽 회색 테두리, 섹션 제목 아래 굵은 줄, Summary의 5행 표
(다섯 항목 이름은 deck.html 이 같은 순서로 다시 그린다).

남은 글자는 전부 Pretendard 로 지정한다(서버에 양식 원래 글꼴이 없어 LibreOffice 가 다른 글꼴로 바꿔 찍는 것을 막는다).
강조색은 프레임에 쓰지 않는다. 색 테마는 deck.css 한 곳에서만 바뀐다.

    uv run --no-project --with python-pptx --with lxml python scripts/deck/build_frame.py \
        --template docs/proposal/template_structured.pptx --out frame.pptx --team 닉네임 --leader 성명
"""

from __future__ import annotations

import argparse
import re
import shutil
import zipfile
from pathlib import Path

from lxml import etree
from pptx import Presentation
from pptx.oxml.ns import qn
from pptx.util import Emu, Inches, Pt

FONT = "Pretendard"
FONT_MD = "Pretendard Medium"
FONT_SB = "Pretendard SemiBold"

INK_900 = "0B1220"
INK_700 = "1D2939"
SLATE_600 = "475467"
SLATE_500 = "667085"
SLATE_400 = "98A2B3"
LINE = "E4E7EC"

# 안전 영역 왼쪽 끝과 섹션 꼬리표 위치(인치). deck.css 의 --x0, --y-label 과 같은 값이다.
X0 = 0.62
Y_LABEL = 0.84

# 쪽 번호(1부터) → (원 숫자, 섹션 이름, 덧붙이는 말)
SECTION_LABELS = {
    3: ("①", "문제 정의", ""),
    4: ("②", "서비스 제안 및 차별성", "· 1/2"),
    5: ("②", "서비스 제안 및 차별성", "· 2/2 — 단일 LLM 호출과의 실측 비교"),
    6: ("③", "Agent 역할 및 Workflow", "· 1/2"),
    7: ("③", "Agent 역할 및 Workflow", "· 2/2 — 스스로 판단하는 지점"),
    8: ("④", "AI 기술·Tool/API 구성", ""),
    9: ("⑤", "데이터 활용 계획", ""),
    10: ("⑥", "MVP 개발 계획", ""),
    11: ("⑦", "기대효과 및 확장성", ""),
    12: ("⑧", "부록", "· 출처 및 AI 활용 내역"),
}

REMOVE_NAMES = {"직사각형 5", "직선 연결선 3"}

# a:rPr 안에서 latin/ea/cs 보다 앞에 와야 하는 요소(스키마 순서)
_BEFORE_FONT = ("ln", "noFill", "solidFill", "gradFill", "blipFill", "pattFill", "grpFill", "effectLst", "effectDag",
                "highlight", "uLnTx", "uLn", "uFillTx", "uFill")


# ---------------------------------------------------------------- 글꼴

def set_typeface(rpr, face: str = FONT) -> None:
    for tag in ("a:latin", "a:ea", "a:cs", "a:sym"):
        for el in rpr.findall(qn(tag)):
            rpr.remove(el)
    idx = 0
    for i, child in enumerate(rpr):
        if etree.QName(child).localname in _BEFORE_FONT:
            idx = i + 1
    for off, tag in enumerate(("a:latin", "a:ea", "a:cs")):
        el = etree.Element(qn(tag))
        el.set("typeface", face)
        rpr.insert(idx + off, el)


def force_font(root, face: str = FONT) -> None:
    """요소 아래의 모든 글자 속성에 Pretendard 를 지정한다. 속성이 없는 run 에는 새로 만든다."""
    for tag in ("a:r", "a:fld"):
        for r in root.iter(qn(tag)):
            if r.find(qn("a:rPr")) is None:
                r.insert(0, etree.Element(qn("a:rPr")))
    for tag in ("a:rPr", "a:endParaRPr", "a:defRPr"):
        for el in root.iter(qn(tag)):
            set_typeface(el, face)


def patch_theme_fonts(pptx_path: Path) -> None:
    """테마의 기본 글꼴(제목·본문, 라틴·동아시아·복합 문자)을 Pretendard 로 바꾼다."""
    tmp = pptx_path.with_suffix(".tmp.pptx")
    with zipfile.ZipFile(pptx_path) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if re.fullmatch(r"ppt/theme/theme\d+\.xml", item.filename):
                root = etree.fromstring(data)
                for scheme in root.iter(qn("a:majorFont"), qn("a:minorFont")):
                    for el in scheme:
                        if el.get("typeface") is not None:
                            el.set("typeface", FONT)
                data = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
            zout.writestr(item, data)
    shutil.move(tmp, pptx_path)


# ---------------------------------------------------------------- 글상자

def _clear_children(el, *tags):
    for tag in tags:
        for child in el.findall(qn(tag)):
            el.remove(child)


def set_body(shape, *, anchor="t", wrap="none"):
    """안쪽 여백을 0 으로, 자동 맞춤을 끈다. 글자가 상자의 왼쪽 위 모서리에서 정확히 시작한다."""
    body = shape._element.find(qn("p:txBody")).find(qn("a:bodyPr"))
    for k in ("lIns", "tIns", "rIns", "bIns"):
        body.set(k, "0")
    body.set("anchor", anchor)
    body.set("wrap", wrap)
    _clear_children(body, "a:spAutoFit", "a:normAutofit", "a:noAutofit")
    etree.SubElement(body, qn("a:noAutofit"))


def set_runs(paragraph, segs, *, align="l"):
    """segs: [(글, 글꼴, pt, 색)] 로 문단을 다시 쓴다."""
    p = paragraph._p
    for child in list(p):
        if etree.QName(child).localname in ("r", "fld", "br", "endParaRPr"):
            p.remove(child)
    ppr = p.find(qn("a:pPr"))
    if ppr is None:
        ppr = etree.Element(qn("a:pPr"))
        p.insert(0, ppr)
    ppr.set("algn", align)
    ppr.set("marL", "0")
    ppr.set("indent", "0")
    for text, face, size, color in segs:
        r = etree.SubElement(p, qn("a:r"))
        rpr = etree.SubElement(r, qn("a:rPr"))
        rpr.set("lang", "ko-KR")
        rpr.set("sz", str(int(size * 100)))
        rpr.set("b", "0")
        rpr.set("i", "0")
        fill = etree.SubElement(rpr, qn("a:solidFill"))
        etree.SubElement(fill, qn("a:srgbClr")).set("val", color)
        set_typeface(rpr, face)
        etree.SubElement(r, qn("a:t")).text = text


def place(shape, x, y, w, h):
    shape.left, shape.top, shape.width, shape.height = Inches(x), Inches(y), Inches(w), Inches(h)


def remove(shape):
    shape._element.getparent().remove(shape._element)


def shape_text(shape) -> str:
    return shape.text_frame.text.strip() if shape.has_text_frame else ""


# ---------------------------------------------------------------- 표(표지의 팀 표)

def _cell_line(tcpr, side, color, width_pt):
    tag = {"L": "a:lnL", "R": "a:lnR", "T": "a:lnT", "B": "a:lnB"}[side]
    for el in tcpr.findall(qn(tag)):
        tcpr.remove(el)
    ln = etree.Element(qn(tag))
    if color is None:
        ln.set("w", "0")
        etree.SubElement(ln, qn("a:noFill"))
    else:
        ln.set("w", str(int(width_pt * 12700)))
        ln.set("cap", "flat")
        ln.set("cmpd", "sng")
        ln.set("algn", "ctr")
        fill = etree.SubElement(ln, qn("a:solidFill"))
        etree.SubElement(fill, qn("a:srgbClr")).set("val", color)
        etree.SubElement(ln, qn("a:prstDash")).set("val", "solid")
    # 스키마 순서: lnL, lnR, lnT, lnB, (채움)
    order = ["lnL", "lnR", "lnT", "lnB"]
    pos = 0
    for i, child in enumerate(tcpr):
        name = etree.QName(child).localname
        if name in order and order.index(name) < order.index(tag[2:]):
            pos = i + 1
    tcpr.insert(pos, ln)


def style_team_table(gf, team: str, leader: str, member: str):
    tbl = gf.table
    place(gf, X0, 5.56, 4.60, 1.02)
    tbl.columns[0].width = Inches(0.95)
    tbl.columns[1].width = Inches(3.65)
    values = [team, leader, member]
    n = len(tbl.rows)
    for i, row in enumerate(tbl.rows):
        row.height = Inches(0.34)
        for j, cell in enumerate(row.cells):
            tf = cell.text_frame
            for extra in tf.paragraphs[1:]:
                extra._p.getparent().remove(extra._p)
            if j == 0:
                label = tf.paragraphs[0].text.strip()
                set_runs(tf.paragraphs[0], [(label, FONT_SB, 11.5, SLATE_500)])
            else:
                set_runs(tf.paragraphs[0], [(values[i], FONT_MD, 11.5, INK_900)])
            cell.margin_left = Inches(0.0 if j == 0 else 0.10)
            cell.margin_right = Inches(0.05)
            cell.margin_top = cell.margin_bottom = Inches(0.03)
            tcpr = cell._tc.get_or_add_tcPr()
            tcpr.set("anchor", "ctr")
            _cell_line(tcpr, "L", None, 0)
            _cell_line(tcpr, "R", None, 0)
            _cell_line(tcpr, "T", LINE, 0.75)
            _cell_line(tcpr, "B", LINE if i == n - 1 else None, 0.75)
            for el in tcpr.findall(qn("a:solidFill")):
                tcpr.remove(el)
            etree.SubElement(tcpr, qn("a:noFill"))


# ---------------------------------------------------------------- 쪽별 손질

def dedupe_slide_numbers(slide):
    seen = False
    for sh in list(slide.shapes):
        if sh.is_placeholder and sh.placeholder_format.type is not None and "SLIDE_NUMBER" in str(sh.placeholder_format.type):
            if seen:
                remove(sh)
            seen = True


def strip_guides(slide):
    for sh in list(slide.shapes):
        if sh.name in REMOVE_NAMES or shape_text(sh).startswith("[작성방법]"):
            remove(sh)


def style_header(slide):
    """머리글(왼쪽 위)과 대회명(오른쪽 위): 글자는 그대로, 글꼴만 Pretendard SemiBold.
    머리글 앞의 작은 사각형은 머리 줄의 왼쪽 끝(0.42)에 맞춘다."""
    for sh in slide.shapes:
        if sh.name == "Google Shape;101;p2":
            sh.left = Inches(0.42)
            continue
        t = shape_text(sh)
        if not t:
            continue
        if t.startswith("예선 제출물") or t.startswith("부록"):
            set_runs(sh.text_frame.paragraphs[0], [(t, FONT_SB, 12.5, INK_900)])
            # 글자가 안전 영역 왼쪽 끝(X0)에서 시작하도록: 왼쪽 여백을 없애고 상자를 옮긴다
            sh._element.find(qn("p:txBody")).find(qn("a:bodyPr")).set("lIns", "0")
            sh.left = Inches(X0)
        elif t.startswith("국부펀드") and sh.top < Inches(0.6):
            set_runs(sh.text_frame.paragraphs[0], [(t, FONT_SB, 10, SLATE_400)], align="r")
            body = sh._element.find(qn("p:txBody")).find(qn("a:bodyPr"))
            _clear_children(body, "a:spAutoFit", "a:normAutofit", "a:noAutofit")
            etree.SubElement(body, qn("a:noAutofit"))
            body.set("rIns", "0")
            body.set("wrap", "none")
            # 오른쪽 끝을 머리 줄의 오른쪽 끝(12.90)에 맞춘다
            sh.left = Inches(12.90) - sh.width


def style_section_label(slide, page: int):
    num, title, suffix = SECTION_LABELS[page]
    for sh in slide.shapes:
        t = shape_text(sh)
        if t and t[0] in "①②③④⑤⑥⑦⑧":
            place(sh, X0, Y_LABEL, 11.0, 0.28)
            set_body(sh)
            segs = [(num + " ", FONT_SB, 13, INK_900), (title, FONT_SB, 13, SLATE_600)]
            if suffix:
                segs.append((" " + suffix, FONT, 13, SLATE_500))
            set_runs(sh.text_frame.paragraphs[0], segs)
            return
    raise ValueError(f"{page}쪽에서 섹션 제목 글상자를 찾지 못함")


def style_cover(slide, team: str, leader: str, member: str):
    for sh in list(slide.shapes):
        t = shape_text(sh)
        if sh.has_table:
            style_team_table(sh, team, leader, member)
        elif t.startswith("국부펀드"):
            place(sh, X0, 0.98, 5.8, 0.30)
            set_body(sh)
            set_runs(sh.text_frame.paragraphs[0], [(t, FONT_SB, 14, INK_900)])
        elif t.startswith("예선"):
            place(sh, X0, 1.30, 5.8, 0.26)
            set_body(sh)
            set_runs(sh.text_frame.paragraphs[0], [(t, FONT, 12, SLATE_500)])
        elif sh.name == "Google Shape;94;p1":
            # 대회명 아래의 굵은 줄 → 짧은 잉크 줄
            sh.left, sh.top, sh.width, sh.height = Inches(X0), Inches(1.70), Inches(0.50), Emu(0)
            sp_pr = sh._element.find(qn("p:spPr"))
            for el in sp_pr.findall(qn("a:ln")):
                sp_pr.remove(el)
            ln = etree.SubElement(sp_pr, qn("a:ln"))
            ln.set("w", str(int(1.5 * 12700)))
            fill = etree.SubElement(ln, qn("a:solidFill"))
            etree.SubElement(fill, qn("a:srgbClr")).set("val", INK_900)
            style = sh._element.find(qn("p:style"))
            if style is not None:
                sh._element.remove(style)


def build(template: Path, out: Path, team: str, leader: str, member: str):
    prs = Presentation(str(template))
    slides = list(prs.slides)
    if len(slides) != 12:
        raise SystemExit(f"양식은 12장이어야 한다(②·③ 복제본). 지금 {len(slides)}장")
    for page, slide in enumerate(slides, start=1):
        dedupe_slide_numbers(slide)
        strip_guides(slide)
        if page == 1:
            style_cover(slide, team, leader, member)
            force_font_keep_weights(slide)
            continue
        if page == 2:
            for sh in list(slide.shapes):
                if sh.has_table:
                    remove(sh)
        style_header(slide)
        if page in SECTION_LABELS:
            style_section_label(slide, page)
        force_font_keep_weights(slide)
    for layout in prs.slide_layouts:
        force_font(layout._element)
    for master in prs.slide_masters:
        force_font(master._element)
    out.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(out))
    patch_theme_fonts(out)
    print("saved", out)


def force_font_keep_weights(slide):
    """이미 Pretendard 계열을 지정한 run 은 그대로 두고, 나머지에만 기본 글꼴을 넣는다."""
    root = slide._element
    for tag in ("a:r", "a:fld"):
        for r in root.iter(qn(tag)):
            if r.find(qn("a:rPr")) is None:
                r.insert(0, etree.Element(qn("a:rPr")))
    for tag in ("a:rPr", "a:endParaRPr", "a:defRPr"):
        for el in root.iter(qn(tag)):
            latin = el.find(qn("a:latin"))
            if latin is not None and (latin.get("typeface") or "").startswith(FONT):
                continue
            set_typeface(el, FONT)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--template", default="docs/proposal/template_structured.pptx")
    ap.add_argument("--out", required=True)
    ap.add_argument("--team", default="(닉네임)")
    ap.add_argument("--leader", default="(성명)")
    ap.add_argument("--member", default="— (개인 참가)")
    a = ap.parse_args()
    build(Path(a.template), Path(a.out), a.team, a.leader, a.member)


if __name__ == "__main__":
    main()
