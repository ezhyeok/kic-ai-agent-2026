"""예선 기획서 작성: 공식 양식(PPTX, ②·③ 장을 한 번씩 복제한 상태)을 채운다.

uv run --no-project --with python-pptx --with lxml python scripts/build_proposal.py \
    <structured.pptx> <shots_dir> <out.pptx> --team 닉네임 --leader 성명

화면 캡처는 실제 MVP 실행 결과(Akre Capital Management, SEC 공개 공시)다.
기획서는 상호평가 때 다른 참가자에게 공개되므로 프롬프트·세부 로직은 넣지 않는다.
"""

from __future__ import annotations

import argparse
import copy
from pathlib import Path

from lxml import etree
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Inches, Pt

FONT = "Pretendard"
FONT_SB = "Pretendard SemiBold"

INK, INK2, INK3 = "18212F", "4A5566", "7B8696"
LINE, LINE2, BG = "D5DCE5", "E7ECF2", "F4F6F9"
BRAND, BRAND2, BRAND_SOFT = "0F3D5E", "1D6FA5", "E7F0F7"
RED, RED_SOFT = "B42318", "FDECEA"
AMBER, AMBER_SOFT = "B54708", "FEF3E2"
GREEN, GREEN_SOFT = "067647", "E7F6EE"
VIOLET, VIOLET_SOFT = "6941C6", "F1ECFB"
WHITE = "FFFFFF"

# 본문 프레임(양식의 회색 테두리 안)
X0, X1 = 1.03, 12.30
W_ALL = X1 - X0
Y_HEAD = 1.80  # 핵심 메시지
Y0, Y1 = 2.36, 6.32


def rgb(h: str) -> RGBColor:
    return RGBColor.from_string(h)


# ---------------------------------------------------------------- 글꼴·문단

def set_font(run, *, size=None, bold=None, color=None, italic=False, font=FONT):
    f = run.font
    f.name = font
    if size is not None:
        f.size = Pt(size)
    if bold is not None:
        f.bold = bold
    f.italic = italic
    if color:
        f.color.rgb = rgb(color)
    rpr = run._r.get_or_add_rPr()
    for tag in ("a:ea", "a:cs"):
        el = rpr.find(qn(tag))
        if el is None:
            el = etree.SubElement(rpr, qn(tag))
        el.set("typeface", font)


def _bullet(p, char="•", color=INK3, indent=0.16):
    ppr = p._p.get_or_add_pPr()
    ppr.set("marL", str(int(Inches(indent))))
    ppr.set("indent", str(-int(Inches(indent))))
    for tag in ("a:buNone", "a:buChar", "a:buAutoNum", "a:buClr", "a:buFont"):
        for el in ppr.findall(qn(tag)):
            ppr.remove(el)
    buclr = etree.SubElement(ppr, qn("a:buClr"))
    etree.SubElement(buclr, qn("a:srgbClr")).set("val", color)
    etree.SubElement(ppr, qn("a:buFont")).set("typeface", FONT)
    etree.SubElement(ppr, qn("a:buChar")).set("char", char)


def _no_bullet(p):
    ppr = p._p.get_or_add_pPr()
    if ppr.find(qn("a:buNone")) is None:
        etree.SubElement(ppr, qn("a:buNone"))


def fill_tf(tf, paras, *, size=11, color=INK, bold=False, align=None, spacing=1.12, after=2.0, font=FONT):
    """paras: [str | [seg...] | {"t": str|[seg...], "bullet": bool, "size":, "color":, "bold":, "after":, "align":}]
    seg: str | (text, {"b":bool, "c":hex, "s":pt, "f":font})"""
    tf.clear()
    first = True
    for para in paras:
        opts = para if isinstance(para, dict) else {"t": para}
        p = tf.paragraphs[0] if first else tf.add_paragraph()
        first = False
        segs = opts["t"]
        if isinstance(segs, str):
            segs = [segs]
        p.line_spacing = opts.get("spacing", spacing)
        p.space_after = Pt(opts.get("after", after))
        if opts.get("before"):
            p.space_before = Pt(opts["before"])
        p.alignment = opts.get("align", align) or PP_ALIGN.LEFT
        if opts.get("bullet"):
            _bullet(p, opts.get("char", "•"), opts.get("bcolor", INK3), opts.get("indent", 0.16))
        else:
            _no_bullet(p)
        for seg in segs:
            text, st = (seg, {}) if isinstance(seg, str) else seg
            r = p.add_run()
            r.text = text
            set_font(r, size=st.get("s", opts.get("size", size)), bold=st.get("b", opts.get("bold", bold)),
                     color=st.get("c", opts.get("color", color)), font=st.get("f", opts.get("font", font)))


def text(slide, x, y, w, h, paras, *, anchor="t", margin=(0.02, 0.02, 0.02, 0.02), name=None, **kw):
    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.auto_size = None
    l, t, r, b = margin
    tf.margin_left, tf.margin_top, tf.margin_right, tf.margin_bottom = Inches(l), Inches(t), Inches(r), Inches(b)
    tf.vertical_anchor = {"t": MSO_ANCHOR.TOP, "m": MSO_ANCHOR.MIDDLE, "b": MSO_ANCHOR.BOTTOM}[anchor]
    fill_tf(tf, paras, **kw)
    if name:
        tb.name = name
    return tb


def _strip_style(shape):
    st = shape._element.find(qn("p:style"))
    if st is not None:
        shape._element.remove(st)


def box(slide, x, y, w, h, *, fill=None, line=None, lw=0.75, radius=0.07, shape=MSO_SHAPE.ROUNDED_RECTANGLE,
        paras=None, anchor="t", pad=(0.12, 0.08, 0.12, 0.08), name=None, dash=False, **kw):
    s = slide.shapes.add_shape(shape, Inches(x), Inches(y), Inches(w), Inches(h))
    _strip_style(s)
    if shape == MSO_SHAPE.ROUNDED_RECTANGLE:
        s.adjustments[0] = min(0.5, radius / min(w, h))
    if fill:
        s.fill.solid()
        s.fill.fore_color.rgb = rgb(fill)
    else:
        s.fill.background()
    if line:
        s.line.color.rgb = rgb(line)
        s.line.width = Pt(lw)
        if dash:
            ln = s.line._get_or_add_ln()
            etree.SubElement(ln, qn("a:prstDash")).set("val", "dash")
    else:
        s.line.fill.background()
    tf = s.text_frame
    tf.word_wrap = True
    tf.auto_size = None
    l, t, r, b = pad
    tf.margin_left, tf.margin_top, tf.margin_right, tf.margin_bottom = Inches(l), Inches(t), Inches(r), Inches(b)
    tf.vertical_anchor = {"t": MSO_ANCHOR.TOP, "m": MSO_ANCHOR.MIDDLE, "b": MSO_ANCHOR.BOTTOM}[anchor]
    if paras is not None:
        fill_tf(tf, paras, **kw)
    if name:
        s.name = name
    return s


def badge(slide, x, y, d, label, *, fill=BRAND, color=WHITE, size=10.5):
    return box(slide, x, y, d, d, fill=fill, shape=MSO_SHAPE.OVAL, paras=[{"t": label, "align": PP_ALIGN.CENTER}],
               anchor="m", pad=(0, 0, 0, 0), size=size, color=color, bold=True, after=0)


def arrow(slide, x1, y1, x2, y2, *, color=INK3, w=1.25):
    c = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(x1), Inches(y1), Inches(x2), Inches(y2))
    _strip_style(c)
    c.line.color.rgb = rgb(color)
    c.line.width = Pt(w)
    ln = c.line._get_or_add_ln()
    tail = etree.SubElement(ln, qn("a:tailEnd"))
    tail.set("type", "triangle"); tail.set("w", "med"); tail.set("len", "med")
    return c


def hline(slide, x1, y, x2, *, color=LINE, w=0.75):
    c = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(x1), Inches(y), Inches(x2), Inches(y))
    _strip_style(c)
    c.line.color.rgb = rgb(color)
    c.line.width = Pt(w)
    return c


def picture(slide, path, x, y, *, w=None, h=None, border=LINE):
    pic = slide.shapes.add_picture(str(path), Inches(x), Inches(y), Inches(w) if w else None, Inches(h) if h else None)
    if border:
        pic.line.color.rgb = rgb(border)
        pic.line.width = Pt(0.75)
    return pic


def _cell_border(cell, sides, color, width=0.75):
    tcpr = cell._tc.get_or_add_tcPr()
    for side in ("L", "R", "T", "B"):
        tag = qn(f"a:ln{side}")
        for el in tcpr.findall(tag):
            tcpr.remove(el)
    # 스키마 순서: lnL, lnR, lnT, lnB 가 solidFill 등보다 앞
    insert_at = 0
    for side in ("L", "R", "T", "B"):
        ln = etree.Element(qn(f"a:ln{side}"))
        if side in sides:
            ln.set("w", str(int(Pt(width))))
            sf = etree.SubElement(ln, qn("a:solidFill"))
            etree.SubElement(sf, qn("a:srgbClr")).set("val", color)
        else:
            ln.set("w", "0")
            etree.SubElement(ln, qn("a:noFill"))
        tcpr.insert(insert_at, ln)
        insert_at += 1


def table(slide, x, y, w, col_w, rows, *, size=10, head_size=10, row_h=0.3, head_fill=BRAND, head_color=WHITE,
          hi_col=None, hi_fill=BRAND_SOFT, first_col_bold=True, valign="m", pad=0.06):
    n_r, n_c = len(rows), len(rows[0])
    gs = slide.shapes.add_table(n_r, n_c, Inches(x), Inches(y), Inches(w), Inches(row_h * n_r))
    tbl = gs.table
    tblpr = tbl._tbl.tblPr
    for attr in ("firstRow", "bandRow"):
        tblpr.set(attr, "0")
    sid = tblpr.find(qn("a:tableStyleId"))
    if sid is None:
        sid = etree.SubElement(tblpr, qn("a:tableStyleId"))
    sid.text = "{2D5ABB26-0587-4C30-8999-92F81FD0307C}"  # No Style, No Grid
    total = sum(col_w)
    for i, cw in enumerate(col_w):
        tbl.columns[i].width = Inches(w * cw / total)
    for ri, row in enumerate(rows):
        tbl.rows[ri].height = Inches(row_h)
        for ci, val in enumerate(row):
            cell = tbl.cell(ri, ci)
            cell.margin_left = cell.margin_right = Inches(pad)
            cell.margin_top = cell.margin_bottom = Inches(0.035)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE if valign == "m" else MSO_ANCHOR.TOP
            head = ri == 0
            paras = val if isinstance(val, list) else [val]
            if head:
                fill_tf(cell.text_frame, paras, size=head_size, bold=True, color=head_color, after=0, spacing=1.05)
                cell.fill.solid(); cell.fill.fore_color.rgb = rgb(head_fill)
            else:
                b = first_col_bold and ci == 0
                c = BRAND if (hi_col is not None and ci == hi_col) else INK
                fill_tf(cell.text_frame, paras, size=size, bold=b, color=c, after=0, spacing=1.08)
                if hi_col is not None and ci == hi_col:
                    cell.fill.solid(); cell.fill.fore_color.rgb = rgb(hi_fill)
                else:
                    cell.fill.background()
            _cell_border(cell, "B", LINE if not head else head_fill, 0.75)
    return gs


# ---------------------------------------------------------------- 양식 손질

def remove_guide(slide):
    for sh in list(slide.shapes):
        if sh.has_text_frame and sh.text_frame.text.strip().startswith("[작성방법]"):
            sh._element.getparent().remove(sh._element)


def set_section_title(slide, title):
    for sh in slide.shapes:
        t = sh.text_frame.text.strip() if sh.has_text_frame else ""
        if t and t[0] in "①②③④⑤⑥⑦⑧":
            sh.width = Inches(10.5)
            p = sh.text_frame.paragraphs[0]
            runs = p.runs
            runs[0].text = title
            for r in runs[1:]:
                r._r.getparent().remove(r._r)
            return sh
    raise ValueError("section title not found")


def headline(slide, msg, *, sub=None):
    paras = [{"t": msg, "size": 15, "bold": True, "color": BRAND, "after": 0}]
    text(slide, X0, Y_HEAD, W_ALL, 0.42, paras, anchor="m")
    if sub:
        text(slide, X0, Y_HEAD + 0.38, W_ALL, 0.22, [{"t": sub, "size": 9.5, "color": INK3}])


def caption(slide, x, y, w, msg, *, h=0.22, size=8.5, color=INK3, align=None):
    return text(slide, x, y, w, h, [{"t": msg, "size": size, "color": color, "align": align}])


def set_cell(cell, value, *, color=INK, size=None):
    tf = cell.text_frame
    p = tf.paragraphs[0]
    runs = p.runs
    proto = copy.deepcopy(runs[0]._r) if runs else None
    for r in list(p.runs):
        r._r.getparent().remove(r._r)
    for extra in tf.paragraphs[1:]:
        extra._p.getparent().remove(extra._p)
    r = p.add_run()
    r.text = value
    set_font(r, size=size, bold=False, color=color)


# ---------------------------------------------------------------- 장별 내용

def s_cover(s, team, leader):
    tbl = next(sh for sh in s.shapes if sh.has_table).table
    set_cell(tbl.cell(0, 1), team, color=INK, size=12)
    set_cell(tbl.cell(1, 1), leader, color=INK, size=12)
    set_cell(tbl.cell(2, 1), "— (개인 참가)", color=INK3, size=12)
    text(s, 1.64, 3.72, 10.05, 0.5, [{"t": [("DiliGent", {"b": True, "c": BRAND, "s": 20}),
                                             ("   반대 측 검증을 거친 위탁운용사 실사 에이전트", {"c": INK2, "s": 15})],
                                       "align": PP_ALIGN.CENTER}], anchor="m")


def s_summary(s, m, shots):
    gf = next(sh for sh in s.shapes if sh.has_table)
    tbl = gf.table
    rows = [
        [("DiliGent", {"b": True, "c": BRAND, "s": 14}),
         ("  —  반대 측 검증을 거친 위탁운용사 실사(Manager Due Diligence) 에이전트", {"b": True, "s": 12})],
        ["KIC의 위탁운용 자산은 745.8억 달러이고 약 98%를 해외 운용사가 맡는다(2025년 8월, 부록 출처). ",
         ("위탁운용 담당자", {"b": True}),
         "는 분기마다 \"이 운용사를 고른 이유가 아직 유효한가\"를 점검해야 하지만, 공시는 흩어져 있고 숫자 해석에는 함정이 있으며, "
         "선정한 쪽의 확증 편향과 판단 근거의 기록 부재가 남는다."],
        ["선정 논리를 ", ("점검 가능한 가정", {"b": True}), "으로 분해 → SEC 공시를 스스로 조사해 신호가 어느 가정을 건드리는지 판정 → ",
         ("별도 컨텍스트의 반대 측 에이전트가 반박", {"b": True}),
         " → 살아남은 신호·버린 신호·운용사 질의서(DDQ) 초안을 근거 ID와 함께 제출, 담당자가 승인·기각. "
         "숫자는 코드가 계산하고, 판단은 에이전트가 하며, 그 판단은 반대 측이 검증한다."],
        "__DATA_TECH__",
        [("SEC 실데이터로 동작(실측)", {"b": True}),
         f": Akre Capital Management 1건에 {m['dur']}·약 {m['cost']}, 브리프 숫자 {m['gnd']} 근거 일치. "
         "같은 모델의 단일 호출과 비교하면, 스스로 12개 분기와 IAPD까지 조사해 회전율 기준 초과와 옵션 사용 시작 시점을 더 찾았다. "
         "확장: 위탁운용사 전체 일괄 점검, 수탁 보유내역·사내 문서 연동."],
    ]
    data_tech = [{"t": [("데이터  ", {"b": True}), "SEC EDGAR(13F 보유내역·공시 목록·접수 시각), SEC IAPD(등록·징계 공시)"]},
                 {"t": [("기술  ", {"b": True}), "Claude Opus 5.5 + Claude Agent SDK, 도구 12종(조회 8·제출 4), "
                                               "근거 저장소(E# ID 인용), 제출 구조 검증, 브리프 수치 대조기, 과거 시점(as_of) 필터"]}]
    row_h = 0.71
    for i, segs in enumerate(rows):
        tbl.rows[i].height = Inches(row_h)
        cell = tbl.cell(i, 1)
        cell.margin_left = Inches(0.15)
        cell.margin_right = Inches(0.12)
        cell.margin_top = cell.margin_bottom = Inches(0.03)
        paras = data_tech if segs == "__DATA_TECH__" else [{"t": segs}]
        fill_tf(cell.text_frame, paras, size=10.5, color=INK, spacing=1.12, after=1)
    for i in range(5):
        c0 = tbl.cell(i, 0)
        for p in c0.text_frame.paragraphs:
            for r in p.runs:
                set_font(r, size=13, bold=True, color=BRAND)
    # 표 아래: 흐름 + 실측 수치 + 실제 화면
    x0 = gf.left / 914400
    w_all = gf.width / 914400
    y = gf.top / 914400 + row_h * 5 + 0.12
    y_end = 6.36
    pw = 3.0
    lw = w_all - pw - 0.2
    flow = [("선정 논리", BG, INK), ("① 가정 분해", BRAND, WHITE), ("② 조사·판정", BRAND, WHITE), ("③ 반대 측 검증", VIOLET, WHITE),
            ("④ 브리프·수치 대조", BRAND, WHITE), ("담당자 승인", GREEN_SOFT, GREEN)]
    gap = 0.2
    fw = (lw - gap * (len(flow) - 1)) / len(flow)
    for i, (t, f, c) in enumerate(flow):
        cx = x0 + i * (fw + gap)
        box(s, cx, y, fw, 0.36, fill=f, radius=0.05, anchor="m", pad=(0.02, 0, 0.02, 0),
            paras=[{"t": t, "align": PP_ALIGN.CENTER}], size=9.5, bold=True, color=c, after=0)
        if i < len(flow) - 1:
            arrow(s, cx + fw + 0.03, y + 0.18, cx + fw + gap - 0.03, y + 0.18, color=INK3, w=1.25)
    kp = [(m["dur"], "운용사 1곳 실사 브리프"), (m["gnd"], "브리프 숫자 근거 일치"), ("12개 분기", "에이전트가 스스로 넓힌 조사 범위"),
          (m["cost"], "실행당 모델 비용(정가 환산)")]
    ky = y + 0.46
    kh = y_end - ky
    kw = (lw - 0.1 * 3) / 4
    for i, (v, l) in enumerate(kp):
        cx = x0 + i * (kw + 0.1)
        box(s, cx, ky, kw, kh, fill=BRAND_SOFT, radius=0.06)
        text(s, cx + 0.12, ky + 0.04, kw - 0.2, kh * 0.55, [{"t": v, "size": 17, "bold": True, "color": BRAND}], anchor="m")
        text(s, cx + 0.12, ky + kh * 0.56, kw - 0.2, kh * 0.4, [{"t": l, "size": 8.5, "color": INK2}], anchor="m")
    px = x0 + lw + 0.2
    pic = picture(s, shots / "p4_brief_composite.png", px, y, w=pw)
    ph = pic.height / 914400
    caption(s, px, y + ph + 0.01, pw, "실제 화면: SEC 실데이터 실행 결과(선정 논리는 시연용 가상)", size=7.5)


def s_problem(s):
    remove_guide(s)
    headline(s, "운용사 점검의 본질은 숫자 수집이 아니라 '선정 논리가 아직 맞는가'를 판단하는 일입니다")
    # 업무 상황 띠
    y = Y0
    box(s, X0, y, W_ALL, 0.7, fill=BRAND_SOFT, radius=0.06, anchor="m", pad=(0.18, 0.04, 0.18, 0.04), paras=[
        {"t": [("규모  ", {"b": True, "c": BRAND}),
               "KIC 운용자산 2,320억 달러(2025년 말). 위탁운용 자산 745.8억 달러, 그중 약 98%가 해외 운용사(2025년 8월, 부록 출처)."],
         "after": 4},
        {"t": [("사용자  ", {"b": True, "c": BRAND}), "위탁운용 담당자·리스크 담당      ",
               ("시점  ", {"b": True, "c": BRAND}), "분기 13F 공개 직후, 운용사 미팅·계약 갱신 전      ",
               ("질문  ", {"b": True, "c": BRAND}), "이 운용사를 고른 이유가 이번 분기에도 유효한가?"]}], size=10.5, after=0)
    # 문제 카드 2x2
    probs = [
        ("1", "흩어진 공시", "미국 주식을 1억 달러 이상 운용하는 기관은 분기마다 SEC에 13F를 공시한다. 그러나 보유내역(XML), "
                         "정정 공시, IAPD 등록 정보가 서로 다른 곳에 다른 형식으로 있어 분기마다 내려받아 엑셀로 맞춘다."),
        ("2", "숫자 해석의 함정", "보유액 감소가 주가 하락인지 순매도인지, 주식 수 증가가 매수인지 분할인지 나누지 않으면 결론이 뒤집힌다. "
                            "실례: Booking Holdings 25:1 분할(2026년 2분기)을 보정하지 않으면 Dodge & Cox의 순매수가 "
                            "약 1억 달러가 아닌 44억 달러로 계산된다."),
        ("3", "확증 편향", "한 번 선정한 운용사에는 유리한 해석을 먼저 찾게 된다. 반대 논리를 체계적으로 세워 보는 절차가 없다."),
        ("4", "판단 근거 기록 부재", "어떤 데이터에서 어떤 판단을 거쳐 결론이 나왔는지 남지 않아 재검토·감사·인수인계가 어렵다."),
    ]
    cw, gx, gy = 3.42, 0.18, 0.16
    top = y + 0.86
    ch_top = 1.62
    ch_bot = Y1 - top - gy - ch_top
    for i, (n, t, d) in enumerate(probs):
        cx = X0 + (i % 2) * (cw + gx)
        cy = top if i < 2 else top + ch_top + gy
        ch = ch_top if i < 2 else ch_bot
        box(s, cx, cy, cw, ch, fill=BG, radius=0.08)
        badge(s, cx + 0.14, cy + 0.14, 0.32, n, fill=RED, size=10.5)
        text(s, cx + 0.55, cy + 0.13, cw - 0.65, 0.34, [{"t": t, "size": 12.5, "bold": True}], anchor="m")
        text(s, cx + 0.16, cy + 0.52, cw - 0.3, ch - 0.56, [{"t": d, "size": 10, "color": INK2}], spacing=1.13)
    # 현행 흐름
    fx = X0 + 2 * cw + gx + 0.42
    fw = X1 - fx
    text(s, fx, top - 0.02, fw, 0.3, [{"t": "현행(As-Is) 분기 점검 흐름", "size": 11.5, "bold": True, "color": INK}])
    steps = [("공시 검색·다운로드", "EDGAR·IAPD를 오가며 수집", "1"),
             ("엑셀 정리·분기 비교", "단위·분할·옵션을 손으로 맞춤", "2"),
             ("이상치 해석·판단", "담당자 혼자, 반대 논리 없이", "3"),
             ("메모·보고, 운용사 질의", "근거 연결 없이 결론만 남음", "4")]
    sy = top + 0.34
    sh_h, sgap = 0.5, 0.15
    for i, (t, d, n) in enumerate(steps):
        yy = sy + i * (sh_h + sgap)
        box(s, fx, yy, fw - 0.5, sh_h, fill=WHITE, line=LINE, radius=0.06, pad=(0.14, 0.05, 0.1, 0.05), anchor="m",
            paras=[{"t": t, "size": 11, "bold": True, "after": 1}, {"t": d, "size": 9.5, "color": INK3}])
        badge(s, fx + fw - 0.36, yy + (sh_h - 0.3) / 2, 0.3, n, fill=RED_SOFT, color=RED, size=10)
        if i < len(steps) - 1:
            arrow(s, fx + (fw - 0.5) / 2, yy + sh_h + 0.02, fx + (fw - 0.5) / 2, yy + sh_h + sgap - 0.02)
    caption(s, fx, sy + 4 * (sh_h + sgap) - 0.12, fw - 0.5, "오른쪽 원 숫자 = 왼쪽 문제 번호", size=8.5)


def s_service(s):
    remove_guide(s)
    headline(s, "선정 논리를 가정으로 나누고, 공시 신호가 어느 가정을 건드리는지 판정해, 반박을 통과한 것만 올립니다")
    y, h = Y0, 3.0
    wi, wa, wo, g = 3.05, 4.55, 3.05, 0.31
    xi, xa = X0, X0 + wi + g
    xo = xa + wa + g
    # 입력
    box(s, xi, y, wi, h, fill=BG, radius=0.08)
    text(s, xi + 0.16, y + 0.12, wi - 0.3, 0.3, [{"t": "입력 (담당자)", "size": 12, "bold": True, "color": BRAND}])
    text(s, xi + 0.16, y + 0.48, wi - 0.3, h - 0.55, [
        {"t": [("운용사명  ", {"b": True}), "Akre Capital Management"], "bullet": True},
        {"t": [("선정 논리(자연어)  ", {"b": True}), "\"15~25개 종목 집중, 연 회전율 20% 이하, 운용 규모 안정, 옵션 미사용, "
                                              "깨끗한 규제 이력, 핵심 운용역 연속성\""], "bullet": True},
        {"t": [("위탁 가이드라인  ", {"b": True}), "단일 종목 한도 20%, 옵션 금지"], "bullet": True},
        {"t": [("기준 시점(as_of, 선택)  ", {"b": True}), "그날까지 SEC에 접수된 공시만 사용"], "bullet": True},
    ], size=10, after=4, spacing=1.13)
    # 에이전트
    box(s, xa, y, wa, h, fill=BRAND, radius=0.08)
    text(s, xa + 0.18, y + 0.12, wa - 0.3, 0.3, [{"t": "DiliGent 에이전트", "size": 12, "bold": True, "color": WHITE}])
    steps = [("①", "가정 분해", "선정 사유 → 지표·기준·중요도를 가진 가정(예: 6개 사유 → 9개)"),
             ("②", "조사·판정", "운용사 식별 → 분기 비교 → 가정 수치 점검 → 확대 조사 → (신호 × 가정) 판정"),
             ("③", "반대 측 검증", "별도 컨텍스트에서 주가 효과·분할·정정 공시·13F 한계·일시 현상을 따져 유지/하향/기각"),
             ("④", "브리프·검증", "반박 반영 브리프 → 코드가 숫자를 근거와 대조 → 담당자 승인/기각")]
    sy = y + 0.5
    for i, (n, t, d) in enumerate(steps):
        yy = sy + i * 0.6
        box(s, xa + 0.16, yy, wa - 0.32, 0.52, fill="174E75", radius=0.06)
        text(s, xa + 0.26, yy + 0.04, 0.3, 0.44, [{"t": n, "size": 13, "bold": True, "color": WHITE}], anchor="m")
        text(s, xa + 0.58, yy + 0.03, wa - 0.85, 0.48, [
            {"t": [(t + "  ", {"b": True, "c": WHITE, "s": 10.5}), (d, {"c": "D6E4F0", "s": 9.5})]}], anchor="m",
            spacing=1.08, after=0)
    # 출력
    box(s, xo, y, wo, h, fill=BG, radius=0.08)
    text(s, xo + 0.16, y + 0.12, wo - 0.3, 0.3, [{"t": "출력 (브리프)", "size": 12, "bold": True, "color": BRAND}])
    text(s, xo + 0.16, y + 0.48, wo - 0.3, h - 0.55, [
        {"t": [("가정별 상태  ", {"b": True}), "유지·약화·훼손·확인 불가"], "bullet": True},
        {"t": [("핵심 신호  ", {"b": True}), "근거 ID, 반대 측 판정과 사유"], "bullet": True},
        {"t": [("버린 신호  ", {"b": True}), "버린 이유까지 공개"], "bullet": True},
        {"t": [("운용사 질의서(DDQ) 초안  ", {"b": True}), "공시로 확인할 수 없는 가정을 질문으로"], "bullet": True},
        {"t": [("실행 기록  ", {"b": True}), "발화·도구 호출·결과·반려 전부"], "bullet": True},
    ], size=10, after=4, spacing=1.13)
    arrow(s, xi + wi + 0.04, y + h / 2, xa - 0.04, y + h / 2, color=BRAND2, w=2)
    arrow(s, xa + wa + 0.04, y + h / 2, xo - 0.04, y + h / 2, color=BRAND2, w=2)
    # 핵심 통찰
    iy = y + h + 0.2
    box(s, X0, iy, W_ALL, Y1 - iy, fill=WHITE, line=BRAND2, lw=1, radius=0.08)
    text(s, X0 + 0.2, iy + 0.1, 1.55, Y1 - iy - 0.2, [{"t": "핵심 통찰", "size": 12, "bold": True, "color": BRAND2}],
         anchor="m")
    text(s, X0 + 1.7, iy + 0.08, W_ALL - 1.9, Y1 - iy - 0.16, [
        {"t": "신호의 중요도는 숫자의 크기가 아니라 선정 논리의 어느 가정을 건드리느냐로 정해진다.", "size": 11.5, "bold": True,
         "after": 3},
        {"t": "Akre의 분기 보유액 -16.5%는 DiliGent의 고정 임계값 스크리닝(-25%)에는 걸리지 않았지만, \"운용 규모가 안정적\"이라는 "
              "선정 사유에는 정면으로 반한다. 두 분기 연속 순매도이고 주가 효과는 거의 0이다(SEC 13F 실데이터).",
         "size": 10, "color": INK2},
    ], anchor="m")


def s_diff(s, shots, m):
    remove_guide(s)
    set_section_title(s, "② 서비스 제안 및 차별성 — 단일 LLM 호출과의 실측 비교")
    headline(s, "같은 모델에 같은 자료를 주고 비교했습니다. 차이는 스스로 넓혀 조사하는 것과 검증 가능성입니다")
    rows = [
        ["구분", "단일 LLM 호출 (도구 없음)", "DiliGent"],
        ["입력 준비", "두 분기 보유내역 표를 사람이 구해 붙여 넣음", "운용사명과 선정 논리만 입력"],
        ["조사 범위", "붙여 넣은 2개 분기", "스스로 12개 분기와 IAPD로 확대. 보유액이 18개월 사이 절반 이하로 준 것까지 확인"],
        ["회전율 20% 이하", "'유지' (이번 분기 4.4%)", "'약화' (직전 3개 분기 20.8·25.5·25.1%로 기준 초과)"],
        ["옵션 사용 시점", "\"선정 실사 때 누락됐을 수 있다\"고 추정", "2026-03-31 첫 등장, 그 전 9개 분기는 0건 → 행동 변화로 판정"],
        ["규제 이력", "확인 불가", "IAPD 징계·분쟁 공시 0건 확인"],
        ["숫자·근거 검증", "대조 수단 없음. 기억에 의존한 서술 1건", f"브리프 숫자 {m['gnd']} 자동 대조, 문장마다 근거 ID·원문 URL"],
    ]
    tw = 6.75
    rh = 0.42
    table(s, X0, Y0, tw, [1.15, 2.55, 3.05], rows, size=9, head_size=9, row_h=rh, hi_col=2)
    ny = Y0 + rh * len(rows) + 0.12
    box(s, X0, ny, tw, Y1 - ny, fill=BG, radius=0.07, pad=(0.16, 0.06, 0.16, 0.06), anchor="m", paras=[
        {"t": [("비교 조건  ", {"b": True, "c": BRAND}),
               ("같은 모델(Claude Opus 5.5), 같은 SEC 원자료, 각 1회 실행(Akre Capital Management). ", {}),
               ("이번 분기의 핵심 결론 세 가지(순매도, 옵션 보유, Mastercard 한도 경계)는 단일 호출도 같게 냈다. ", {"b": True}),
               ("차이는 붙여 준 자료 밖을 스스로 조사하는 것과, 결과를 사람이 다시 계산하지 않아도 되는 검증 장치에서 났다. "
                "고정 임계값 경보 도구는 선정 논리를 모르므로 앞 장의 -16.5%를 놓친다.", {"c": INK2})]}],
        size=9, spacing=1.13)
    px = X0 + tw + 0.2
    pw = X1 - px
    pic = picture(s, shots / "p4_brief_composite.png", px, Y0, w=pw)
    ph = pic.height / 914400
    caption(s, px, Y0 + ph + 0.02, pw, "실제 화면: Akre Capital Management, SEC 13F 2026-03-31→06-30 (선정 논리는 시연용 가상)",
            size=7.5)
    cy = Y0 + ph + 0.3
    text(s, px, cy, pw, 0.24, [{"t": "이 실행에서 반대 측 에이전트가 한 일", "size": 10, "bold": True, "color": VIOLET}])
    cards = [
        ("하향", AMBER, AMBER_SOFT, "Mastercard 20.01% 한도 초과",
         "1.5억 달러 순매도 중이고 콜옵션을 분모에 넣으면 19.95% → '한도 근접'"),
        ("유지", RED, RED_SOFT, "두 분기 연속 순매도",
         "12개 분기를 조회해 11개 분기 중 10개가 순매도임을 확인"),
        ("유지", RED, RED_SOFT, "Salesforce 콜옵션 보유",
         "13F는 매수 옵션만 보여 준다는 한계를 짚고 매도 옵션은 질의서로"),
    ]
    ty = cy + 0.28
    gap = 0.07
    ch = (Y1 - ty - gap * 2) / 3
    for i, (v, c, cs, t, d) in enumerate(cards):
        yy = ty + i * (ch + gap)
        box(s, px, yy, pw, ch, fill=VIOLET_SOFT, radius=0.06)
        box(s, px + 0.1, yy + (ch - 0.24) / 2, 0.44, 0.24, fill=cs, radius=0.05, paras=[{"t": v, "align": PP_ALIGN.CENTER}],
            anchor="m", pad=(0, 0, 0, 0), size=9, bold=True, color=c, after=0)
        text(s, px + 0.62, yy + 0.02, pw - 0.7, ch - 0.04, [
            {"t": t, "size": 9.5, "bold": True, "after": 1}, {"t": d, "size": 8.5, "color": INK2}], anchor="m", spacing=1.05)


def s_workflow(s):
    remove_guide(s)
    headline(s, "단계 사이의 관문만 코드가 지키고, 각 단계에서 무엇을 조회하고 어떻게 판정할지는 에이전트가 정합니다")
    cols = [
        ("①", "가정 분해", "Decomposer", BRAND,
         [("목표", "선정 논리 → 측정 가능한 가정"), ("도구", "가정 제출"), ("산출", "가정 10개 이내(지표·기준·중요도·확인 필요 항목)"),
          ("자율", "사유를 몇 개 가정으로 나눌지, 어떤 지표와 기준을 쓸지"), ("종료", "지표 목록·형식 검증 통과")]),
        ("②", "조사·판정", "Investigator", BRAND,
         [("목표", "신호를 찾아 가정에 연결"), ("도구", "운용사 검색, 분기 목록·비교, 종목 상세, 추이, IAPD, 가정 점검, 신호 선별"),
          ("산출", "(신호 × 가정) 판정: 지지·반박·무관·불확실, 크기·확신도, 근거 ID"),
          ("자율", "도구 순서와 횟수, 비교 범위, 확대 조사 대상"), ("종료", "모든 후보 신호 판정, 근거 ID 유효")]),
        ("③", "반대 측 검증", "Red Team · 별도 컨텍스트", VIOLET,
         [("목표", "판정을 깨는 다른 설명 찾기"), ("도구", "같은 조회 도구(가정 점검·신호 선별 제외)"),
          ("점검", "①주가 효과 ②분할 ③정정 공시 ④13F 한계 ⑤일시 현상 ⑥가정 관련성 ⑦크기 과장"),
          ("자율", "어느 점검을 어떤 추가 조회로 확인할지"), ("종료", "관련 신호 전부 유지·하향·기각·추가조사 판정")]),
        ("④", "브리프", "Investigator · 같은 세션", BRAND,
         [("목표", "반박을 반영한 최종 판단"), ("도구", "브리프 제출"), ("산출", "가정별 상태, 핵심·버린 신호, 질의서"),
          ("자율", "반박을 받아들일지, 가정 상태, 질의 문항"), ("종료", "구조 검증과 수치 대조 통과. 불일치하면 반려(최대 2회)")]),
    ]
    n = len(cols)
    gap = 0.34
    cw = (W_ALL - 1.55 - gap * (n - 1)) / n
    hy = Y0
    for i, (num, t, en, col, items) in enumerate(cols):
        cx = X0 + i * (cw + gap)
        box(s, cx, hy, cw, 0.62, fill=col, radius=0.07)
        text(s, cx + 0.12, hy + 0.05, 0.36, 0.52, [{"t": num, "size": 16, "bold": True, "color": WHITE}], anchor="m")
        text(s, cx + 0.5, hy + 0.05, cw - 0.56, 0.52, [{"t": t, "size": 12.5, "bold": True, "color": WHITE, "after": 0},
                                                      {"t": en, "size": 8.5, "color": "D6E4F0"}], anchor="m",
             spacing=1.0)
        if i < n - 1:
            arrow(s, cx + cw + 0.04, hy + 0.31, cx + cw + gap - 0.04, hy + 0.31, color=INK3, w=1.5)
        by = hy + 0.74
        box(s, cx, by, cw, 2.22, fill=BG if col == BRAND else VIOLET_SOFT, radius=0.07)
        paras = []
        for k, v in items:
            kc = AMBER if k == "자율" else col
            paras.append({"t": [(k + "  ", {"b": True, "c": kc}), (v, {})], "size": 9.5, "after": 3})
        text(s, cx + 0.12, by + 0.1, cw - 0.22, 2.05, paras, spacing=1.1)
    # 오른쪽 끝: 수치 대조 → 담당자
    rx = X0 + n * (cw + gap) - gap + 0.22
    rw = X1 - rx
    box(s, rx, hy, rw, 0.62, fill=WHITE, line=BRAND2, lw=1.25, radius=0.07, anchor="m",
        paras=[{"t": "수치 대조", "size": 11, "bold": True, "color": BRAND2, "align": PP_ALIGN.CENTER, "after": 0},
               {"t": "코드", "size": 8.5, "color": INK3, "align": PP_ALIGN.CENTER}], pad=(0.04, 0.02, 0.04, 0.02),
        spacing=1.0)
    arrow(s, rx - gap + 0.12 + 0.04 - 0.1, hy + 0.31, rx - 0.04, hy + 0.31, color=INK3, w=1.5)
    box(s, rx, hy + 0.74, rw, 0.62, fill=GREEN_SOFT, radius=0.07, anchor="m",
        paras=[{"t": "담당자", "size": 11, "bold": True, "color": GREEN, "align": PP_ALIGN.CENTER, "after": 0},
               {"t": "승인·기각·메모", "size": 8.5, "color": INK2, "align": PP_ALIGN.CENTER}], pad=(0.04, 0.02, 0.04, 0.02),
        spacing=1.0)
    arrow(s, rx + rw / 2, hy + 0.64, rx + rw / 2, hy + 0.72, color=INK3, w=1.5)
    text(s, rx, hy + 1.48, rw, 1.6, [{"t": "불일치하면 ④로 반려, 에이전트가 고쳐 다시 제출", "size": 8.5, "color": INK3}],
         spacing=1.1)
    # 하단: 메모리와 종료 조건
    ly = hy + 0.74 + 2.22 + 0.16
    lh = Y1 - ly
    half = (W_ALL - 0.2) / 2
    box(s, X0, ly, half, lh, fill=WHITE, line=LINE, radius=0.07, pad=(0.16, 0.08, 0.16, 0.06), anchor="m", paras=[
        {"t": "공유 메모리: 근거 저장소", "size": 10.5, "bold": True, "color": BRAND, "after": 2},
        {"t": "모든 도구 결과는 근거 ID(E#)로 저장되고 원문 URL·수집 시각이 붙는다. 세 에이전트는 이 ID로만 숫자를 인용한다. "
              "반대 측은 조사 에이전트의 대화가 아니라 신호·판정·근거만 받아 독립적으로 본다.", "size": 9.5, "color": INK2}],
        spacing=1.12)
    box(s, X0 + half + 0.2, ly, half, lh, fill=WHITE, line=LINE, radius=0.07, pad=(0.16, 0.08, 0.16, 0.06), anchor="m",
        paras=[
            {"t": "종료 조건과 안전장치", "size": 10.5, "bold": True, "color": BRAND, "after": 2},
            {"t": "각 단계는 제출 도구가 검증을 통과해야 끝난다. 제출하지 않으면 하네스가 최대 2회 다시 요청하고, 단계별 턴 상한"
                  "(8·60·40)으로 무한 반복을 막는다. 최종 결정은 언제나 담당자가 내린다.", "size": 9.5, "color": INK2}],
        spacing=1.12)


def s_judgment(s, shots, m):
    remove_guide(s)
    set_section_title(s, "③ Agent 역할 및 Workflow — 스스로 판단하는 지점")
    headline(s, "에이전트가 스스로 정하는 여섯 지점과, 그 판단이 실제 실행에 남긴 기록")
    rows = [
        ["판단 지점", "에이전트가 하는 일", "Akre 실행에서 실제로 한 일"],
        ["운용사 법인 식별", "검색 후보 중 CIK·CRD를 맞추고 근거를 남김", "EDGAR·IAPD 각각 단일 후보, 이름 일치 → 확정"],
        ["비교 분기·범위", "최신 두 분기 기본, 필요하면 추이로 확대", "순매도 지속 여부를 보려 8분기 추이 조회"],
        ["확대 조사 대상", "어떤 신호를 어떤 도구로 파고들지 결정", "Mastercard·Salesforce 종목 상세 조회"],
        ["측정 불가 가정", "추측하지 않고 질의서로 전환", "레버리지·운용역 연속성 → 질의서"],
        ["반박 반영", "반대 측 판정을 받아들이거나 근거로 재반박", "Mastercard를 '한도 근접'으로 낮춤"],
        ["종료 시점", "근거가 충분하면 제출, 부족하면 더 조회", f"조회 도구 {m['inv_calls']}회 후 판정 제출"],
    ]
    table(s, X0, Y0, 6.45, [1.25, 2.4, 2.8], rows, size=9.5, head_size=9.5, row_h=0.4, valign="m")
    ny = Y0 + 0.4 * 7 + 0.16
    box(s, X0, ny, 6.45, Y1 - ny, fill=AMBER_SOFT, radius=0.07, pad=(0.16, 0.06, 0.16, 0.06), anchor="m", paras=[
        {"t": [("반려 → 재작성 ", {"b": True, "c": AMBER}),
               ("개발용 가상 데이터 시험 실행에서 첫 브리프가 근거에 없는 숫자로 반려되었고, 에이전트가 문장을 고쳐 다시 제출해 숫자 59개가 "
                "모두 근거와 일치했다. 실데이터 실행 두 번은 첫 제출에 통과(28/28, 38/38).", {"c": INK2})]}],
        size=9.5, spacing=1.12)
    px, pw = X0 + 6.65, W_ALL - 6.65
    text(s, px, Y0 - 0.02, pw, 0.26, [{"t": "실행 기록(실제 화면) — 반대 측 검증 구간", "size": 10, "bold": True, "color": VIOLET}])
    pic = picture(s, shots / "p6_trace_redteam.png", px, Y0 + 0.28, w=pw)
    ph = pic.height / 914400
    by = max(ny, Y0 + 0.28 + ph + 0.12)
    box(s, px, by, pw, Y1 - by, fill=VIOLET_SOFT, radius=0.07, pad=(0.16, 0.06, 0.16, 0.06), anchor="m", paras=[
        {"t": "반대 측 에이전트가 정정 공시부터 확인하고, 순매도가 추세인지 보려고 조회 기간을 12분기로 넓힌 뒤 판정을 제출했다. "
              "발화·도구 호출·결과가 시간순으로 남아 담당자는 결론뿐 아니라 판단 과정을 검토할 수 있다.", "size": 9.5,
         "color": INK2}], spacing=1.12)


def s_tech(s):
    remove_guide(s)
    headline(s, "Claude Opus 5.5와 Claude Agent SDK 위에 도구 12종을 얹고, 환각은 세 겹으로 막습니다")
    lw = 4.05
    items = [
        ("모델", "Claude Opus 5.5(claude-opus-5-5). 세 역할이 같은 모델을 쓰되 시스템 지시·허용 도구·컨텍스트를 분리"),
        ("Agent Framework", "Claude Agent SDK(Python). 도구를 프로세스 안 MCP 서버로 제공하고, 단계·종료·재요청은 자체 하네스가 관리"),
        ("검색 구조", "벡터 RAG 대신 도구 기반 조회. 공시 원문을 구조화해 필요한 분기·종목만 정확히 가져온다(숫자는 유사도 검색보다 정확 조회가 맞다)"),
        ("Memory", "실행 안: 근거 저장소(E#). 실행 간: 실행 기록 JSON 저장. 본선: 같은 운용사의 이전 브리프를 불러와 변화 추적"),
        ("실행 환경", "화면은 Vercel, 분석은 자체 서버(요청 전달 시 비밀 헤더 검사). 지금은 서버의 Claude Code 로그인으로 구동하고 본선 공개 시연은 API 키 인증으로 전환"),
    ]
    y = Y0
    ih = (Y1 - Y0 + 0.08) / len(items)
    for k, v in items:
        box(s, X0, y, lw, ih - 0.07, fill=BG, radius=0.06, pad=(0.12, 0.04, 0.1, 0.04), anchor="m", paras=[
            {"t": k, "size": 10.5, "bold": True, "color": BRAND, "after": 1}, {"t": v, "size": 9, "color": INK2}],
            spacing=1.1)
        y += ih
    tx = X0 + lw + 0.22
    tw = X1 - tx
    rows = [
        ["도구", "입력 → 출력", "호출 조건 · 사용 역할"],
        ["search_manager", "운용사명 → EDGAR·IAPD 후보", "조사 시작 · 조사"],
        ["list_quarters", "CIK → 분기별 13F·정정·지연 여부", "비교 분기 선택 · 조사·반대"],
        ["compare_quarters", "두 분기 → 주가/매매 효과, 집중도, 회전율", "핵심 비교 · 조사·반대"],
        ["position_detail", "종목 → 주식 수·가격·분할 보정", "신호 확대 조사 · 조사·반대"],
        ["trend", "N분기 → 규모·순매매·회전율 추이", "일시/추세 판단 · 조사·반대"],
        ["adviser_profile", "CRD → 등록·ADV 제출일·징계 공시", "규제 이력 · 조사·반대"],
        ["evaluate_assumptions", "가정 → 측정값·충족/이탈", "가정 점검 · 조사"],
        ["screen_signals", "비교 결과 → 후보 신호(중복 병합)", "신호 후보 · 조사"],
        ["submit_* (4종)", "가정·판정·반박·브리프 → 검증 결과", "단계 종료 · 역할별 1종"],
    ]
    table(s, tx, Y0, tw, [1.55, 2.6, 2.0], rows, size=8.5, head_size=9, row_h=0.248, valign="m")
    gy = Y0 + 0.248 * 10 + 0.14
    gh = Y1 - gy
    text(s, tx, gy - 0.01, tw, 0.24, [{"t": "신뢰성 확보: 환각을 막는 세 겹 + 예외 처리", "size": 10.5, "bold": True, "color": BRAND}])
    g = [("1", "코드가 계산", "수치는 공시 원문에서 코드가 계산(분해 항등식 잔차 0 확인). 에이전트는 근거 ID로만 인용"),
         ("2", "제출 검증", "없는 신호·가정·근거 ID 인용, 판정 누락 → 반려 후 재제출"),
         ("3", "수치 대조", "브리프 숫자를 근거 데이터와 대조, 불일치 시 반려(최대 2회)")]
    cw = (tw - 0.2) / 3
    cy = gy + 0.27
    for i, (n, t, d) in enumerate(g):
        cx = tx + i * (cw + 0.1)
        box(s, cx, cy, cw, gh - 0.27 - 0.26, fill=GREEN_SOFT, radius=0.06, pad=(0.1, 0.05, 0.08, 0.04), paras=[
            {"t": [(n + "  " + t, {"b": True, "c": GREEN, "s": 9.5})], "after": 1},
            {"t": d, "size": 8.5, "color": INK2}], spacing=1.08)
    text(s, tx, Y1 - 0.25, tw, 0.25, [{"t": "예외 처리: SEC 요청 간격 제한·원문 캐시, 도구 오류는 메시지로 돌려 다른 경로 시도, 미제출 시 재요청, 턴 상한",
                                        "size": 8.5, "color": INK3}], anchor="m")


def s_data(s):
    remove_guide(s)
    headline(s, "SEC 공개 공시로 시작하고, 13F의 한계를 먼저 밝힌 뒤 그 한계를 검증 절차에 넣었습니다")
    rows = [
        ["데이터", "출처 · 수집 방법", "활용 목적", "갱신 · 전처리"],
        ["13F 보유내역", "SEC EDGAR Archives(Information Table XML)", "분기 보유 종목·금액·주식 수, 옵션",
         "분기(분기말 후 45일 내). 2023년 이전 천 달러 → 달러, CUSIP 합산, 옵션 분리, 분할 보정"],
        ["공시 목록·접수 시각", "data.sec.gov Submissions API", "분기 선택, 정정(13F-HR/A)·지연 제출, as_of",
         "실행 시 수집. 접수 시각 기준으로 미래 공시 차단"],
        ["법인 검색", "EDGAR 법인 검색", "운용사 CIK 식별", "실행 시 수집"],
        ["투자자문사 등록", "SEC IAPD(adviserinfo.sec.gov)", "SEC 등록, ADV 제출일, 징계·분쟁 공시 여부",
         "실행 시 수집. 현재 시점 정보만 제공"],
        ["선정 논리·가이드라인", "담당자 입력", "가정과 한도 기준", "실행마다"],
    ]
    table(s, X0, Y0, W_ALL, [1.6, 2.9, 3.0, 3.8], rows, size=9.5, head_size=9.5, row_h=0.325)
    by = Y0 + 0.325 * 6 + 0.16
    bh = Y1 - by
    lw = 5.05
    box(s, X0, by, lw, bh, fill=BG, radius=0.07, pad=(0.16, 0.08, 0.14, 0.06), paras=[
        {"t": "왜 공개 공시인가, 어떻게 수집하나", "size": 10.5, "bold": True, "color": BRAND, "after": 4},
        {"t": [("선정 전  ", {"b": True}), "후보 운용사는 계좌 자료가 없다. 공개 공시가 유일한 정량 근거다."], "bullet": True},
        {"t": [("선정 후  ", {"b": True}), "계좌 자료에 보이지 않는 운용사 전체의 변화(자금 유출, 다른 계좌의 옵션 사용)를 본다."],
         "bullet": True},
        {"t": [("운영 단계  ", {"b": True}), "수탁 보유내역과 DDQ 답변을 같은 도구 구조에 연결해 계좌 단위로 넓힌다."], "bullet": True},
        {"t": [("이용 조건  ", {"b": True}), "SEC 공시는 공공 정보다. 공정 접근 정책(연락처 선언, 초당 10회 미만)을 지키고 "
                                         "원문을 URL·수집 시각과 함께 보관한다."], "bullet": True},
    ], size=9.5, after=3, spacing=1.12)
    rx = X0 + lw + 0.2
    rw = X1 - rx
    box(s, rx, by, rw, bh, fill=WHITE, line=LINE, radius=0.07)
    text(s, rx + 0.16, by + 0.1, rw - 0.3, 0.26, [{"t": "13F의 한계 → 대응", "size": 10.5, "bold": True, "color": BRAND}])
    lim = [("롱 포지션만 공개(현금·공매도·매도 옵션 없음)", "반대 측 점검 항목 + 질의서"),
           ("운용사 전체 계좌 합산(위탁 계좌 단위 아님)", "위탁 계좌 기준 수치를 질의"),
           ("분기말 후 최대 45일 뒤에 공개", "기준 시점 표시, 지연 제출 신호"),
           ("IAPD는 현재 시점 정보만 제공", "과거 시점 분석 시 경고 표시")]
    yy = by + 0.42
    rh = (bh - 0.5) / len(lim)
    for a_, b_ in lim:
        text(s, rx + 0.16, yy, 3.3, rh, [{"t": a_, "size": 9.5}], anchor="m")
        arrow(s, rx + 3.5, yy + rh / 2, rx + 3.78, yy + rh / 2, color=INK3)
        text(s, rx + 3.85, yy, rw - 3.93, rh, [{"t": b_, "size": 9.5, "color": GREEN, "bold": True}], anchor="m")
        yy += rh


def s_mvp(s, m):
    remove_guide(s)
    headline(s, "핵심 기능은 이미 SEC 실데이터로 동작하고 공개 주소에도 올라가 있습니다. 남은 일은 평가와 일괄 점검입니다")
    lw = 4.0
    box(s, X0, Y0, lw, Y1 - Y0, fill=GREEN_SOFT, radius=0.08)
    text(s, X0 + 0.16, Y0 + 0.1, lw - 0.3, 0.3, [{"t": "지금 동작하는 범위 (2026-11-11)", "size": 11, "bold": True, "color": GREEN}])
    done = ["4단계 에이전트(가정 분해·조사·반대 측·브리프)와 하네스",
            "도구 12종, 근거 저장소, 제출 검증, 수치 대조",
            "SEC EDGAR·IAPD 수집, 원문 캐시, as_of 필터",
            "13F 분석: 주가·매매 효과 분해, 분할 보정, 집중도·회전율",
            "웹 화면: 브리프·가정 점검·실시간 실행 기록·근거·담당자 승인/기각",
            f"단위 테스트 {m['tests']}개, 실데이터 실행 검증(Akre: {m['dur']}, 숫자 {m['gnd']} 일치)",
            "실데이터로 찾아 고친 오류: 분할 비율 반올림, 병합 오탐, 징계 공시 누락, 중복 신호",
            "단일 LLM 호출 기준선 스크립트와 비교 1건",
            "공개 배포: Vercel 화면 + 분석 서버 연결, 그 주소에서 실행 1건 검증(279초, 끊김 없음)"]
    text(s, X0 + 0.16, Y0 + 0.46, lw - 0.3, Y1 - Y0 - 0.55,
         [{"t": d, "bullet": True, "char": "✓", "bcolor": GREEN, "indent": 0.2} for d in done], size=9.5, after=3,
         spacing=1.12)
    # 일정
    tx = X0 + lw + 0.22
    tw = X1 - tx
    text(s, tx, Y0 - 0.02, tw, 0.28, [{"t": [("개발 일정과 완료 기준", {}), ("   본선 제출 12/22. 공개 시연 안정화는 예선 심사 기간에 끝낸다", {"b": False, "c": INK3, "s": 9})], "size": 11, "bold": True, "color": BRAND}])
    weeks = [("~12/2", "공개 시연 안정화", "API 키 인증으로 전환, 스냅샷 데이터 모드, 실행 횟수 제한 조정(화면 배포와 서버 연결은 완료)",
              "API 키로 데모 URL 전체 실행"),
             ("12/3~9", "평가", "운용사 10곳 이상 × 과거 시점 실행, 단일 LLM 기준선과 같은 조건으로 비교", "수치 일치율·판정 차이 보고서"),
             ("12/10~16", "일괄 점검", "여러 운용사 동시 점검, 이전 실행 대비 변화 표시, 질의서 내보내기", "운용사 10곳 일괄 실행"),
             ("12/17~22", "시연 완성", "시연 시나리오와 영상, 발표 자료, 안정화", "시연 3회 연속 무중단")]
    ww = (tw - 0.3) / 4
    wy = Y0 + 0.3
    for i, (w, t, d, c) in enumerate(weeks):
        cx = tx + i * (ww + 0.1)
        box(s, cx, wy, ww, 0.36, fill=BRAND, radius=0.05, anchor="m", pad=(0.08, 0, 0.08, 0),
            paras=[{"t": [(w + "  ", {"b": True, "c": "BFD3E6"}), (t, {"b": True, "c": WHITE})]}], size=10, after=0)
        box(s, cx, wy + 0.42, ww, 1.28, fill=BG, radius=0.05, pad=(0.09, 0.06, 0.08, 0.05), paras=[
            {"t": d, "size": 9, "color": INK2, "after": 4},
            {"t": [("완료 기준 ", {"b": True, "c": BRAND}), (c, {})], "size": 8.5}], spacing=1.1)
    # 시연·리스크
    ry = wy + 0.42 + 1.28 + 0.18
    rh = Y1 - ry
    half = (tw - 0.15) / 2
    box(s, tx, ry, half, rh, fill=WHITE, line=LINE, radius=0.07, pad=(0.14, 0.08, 0.12, 0.06), paras=[
        {"t": "데모 시나리오", "size": 10.5, "bold": True, "color": BRAND, "after": 3},
        {"t": "선정 논리 붙여넣기 → 실시간 실행 기록", "bullet": True},
        {"t": "브리프: 순매도·옵션 유지, Mastercard 하향", "bullet": True},
        {"t": "담당자 승인·기각과 메모, 질의서 내보내기", "bullet": True},
        {"t": "기준 시점을 과거로 돌려 '그때 알 수 있었던 것' 비교", "bullet": True},
        {"t": "같은 과제를 단일 LLM 호출에 시킨 결과와 나란히 비교", "bullet": True},
    ], size=9, after=2, spacing=1.1)
    rows = [["리스크", "대응"],
            ["SEC 접속 제한·지연", "원문 캐시, 스냅샷 모드"],
            ["LLM 비용·지연", f"실측 실행당 약 {m['cost']}·{m['dur']}, 결과 캐시"],
            ["환각·과잉 판정", "세 겹 검증 + 반대 측 + 담당자"],
            ["13F 한계로 인한 오판", "측정 불가 → 질의서, 한계 명시"],
            ["프록시 연결 끊김", "실행 기록 이어받기 구현, 279초 실행 검증"]]
    table(s, tx + half + 0.15, ry, half, [1.35, 1.9], rows, size=8.5, head_size=9, row_h=(rh) / 6)


def s_effect(s, m):
    remove_guide(s)
    headline(s, "분기 점검을 '자료 수집'에서 '반박을 거친 판단 검토'로 바꿉니다")
    kpis = [(m["dur"], "운용사 1곳 실사 브리프 생성", "실측"), (m["cost"], "실행당 모델 비용(정가 환산)", "실측"),
            (m["gnd"], "브리프 숫자 근거 일치", "실측"), (f"{m['n_ddq']}문항", "공시로 못 보는 항목을 질의서로", "실측")]
    kw = (W_ALL - 0.3) / 4
    for i, (v, l, tag) in enumerate(kpis):
        cx = X0 + i * (kw + 0.1)
        box(s, cx, Y0, kw, 1.0, fill=BRAND_SOFT, radius=0.08)
        text(s, cx + 0.16, Y0 + 0.08, kw - 0.3, 0.5, [{"t": v, "size": 24, "bold": True, "color": BRAND}], anchor="m")
        text(s, cx + 0.16, Y0 + 0.6, kw - 0.3, 0.3, [{"t": [(l, {}), (f"  {tag}", {"c": GREEN, "b": True, "s": 8.5})],
                                                     "size": 9.5, "color": INK2}], anchor="m")
    caption(s, X0, Y0 + 1.03, W_ALL, "실측: Akre Capital Management, SEC 13F 2026-03-31→06-30 실행 1회 기준. 비용은 Claude Opus 5.5 정가 환산.",
            size=8)
    # 효과 3열
    ey = Y0 + 1.33
    eh = 1.55
    ew = (W_ALL - 0.3) / 3
    eff = [("시간·비용", "공시 수집·엑셀 비교·메모를 에이전트가 약 2분에 끝내고, 담당자는 근거 링크를 따라 결론을 검토한다. "
            "실측을 그대로 환산하면 운용사 50곳 일괄 점검의 모델 비용은 약 40달러다.",
            "수작업 대비 절감 폭은 본선 평가에서 측정(추정치를 미리 쓰지 않음)"),
           ("품질", "반대 측 반박을 통과한 신호만 상단에 올리고, 버린 신호도 이유와 함께 공개해 과잉 경보와 놓친 신호를 함께 줄인다.",
            "실례: 한도 '위반' 1건을 '근접'으로 바로잡음. 단일 호출이 못 본 회전율 초과 3개 분기 발견"),
           ("신뢰성·감사", "모든 문장이 근거 ID로 원문 URL·수집 시각에 연결되고, 판단 과정이 실행 기록으로 남아 감사·인수인계에 쓰인다.",
            "담당자 승인·기각과 메모도 함께 저장")]
    for i, (t, d, note) in enumerate(eff):
        cx = X0 + i * (ew + 0.15)
        box(s, cx, ey, ew, eh, fill=BG, radius=0.08, pad=(0.16, 0.1, 0.14, 0.08), paras=[
            {"t": t, "size": 12, "bold": True, "color": BRAND, "after": 3},
            {"t": d, "size": 9.5, "color": INK, "after": 4},
            {"t": note, "size": 8.5, "color": INK3}], spacing=1.12)
    # 확장 경로
    ry = ey + eh + 0.2
    text(s, X0, ry, W_ALL, 0.26, [{"t": "운영 적용과 확장 경로", "size": 11, "bold": True, "color": BRAND}])
    road = [("파일럿", "담당 팀의 위탁운용사 10~20곳 분기 점검에 병행 적용, 담당자 승인·기각 기록으로 정밀도 측정"),
            ("정례화", "13F 공개 시점(분기말 후 45일)에 위탁운용사 전체 일괄 실행, 변화가 큰 운용사만 알림"),
            ("확장", "수탁 보유내역·사내 문서(DDQ 답변·미팅 메모) 연동, 펀드 공시(N-PORT) 추가, 사내 모델로 교체")]
    rw = (W_ALL - 0.6) / 3
    yy = ry + 0.32
    rh = Y1 - yy
    for i, (t, d) in enumerate(road):
        cx = X0 + i * (rw + 0.3)
        box(s, cx, yy, rw, rh, fill=WHITE, line=LINE, radius=0.07, pad=(0.14, 0.06, 0.12, 0.06), anchor="m", paras=[
            {"t": [(f"{i + 1}. {t}  ", {"b": True, "c": BRAND, "s": 10.5}), (d, {"c": INK2, "s": 9})]}], spacing=1.1)
        if i < 2:
            arrow(s, cx + rw + 0.04, yy + rh / 2, cx + rw + 0.26, yy + rh / 2, color=BRAND2, w=1.5)


def s_appendix(s):
    remove_guide(s)
    rows = [
        ["구분", "내용", "이용 조건 · 비고"],
        ["데이터", "SEC EDGAR: data.sec.gov Submissions API, EDGAR 법인 검색, 13F Information Table(Archives)\n"
                 "SEC IAPD: api.adviserinfo.sec.gov", "미국 SEC 공개 정보(복제·배포 허용), EDGAR 공정 접근 정책 준수, 수집일 2026-11-10"],
        ["AI 모델·API", "Anthropic Claude Opus 5.5(claude-opus-5-5): 에이전트 실행 모델\nClaude Agent SDK(Python, claude-agent-sdk): 에이전트 실행·도구 연결",
         "Anthropic 이용 약관. 예선 시연은 서버의 Claude Code 로그인, 공개 배포는 API 키"],
        ["오픈소스", "FastAPI, Pydantic, pytest, python-pptx (MIT) · Uvicorn, httpx, lxml (BSD-3) · Playwright (Apache-2.0, 화면 캡처) · "
                   "Pretendard 글꼴 (SIL OFL 1.1)", "각 라이선스 고지 준수, 외부 코드 복제 없음"],
        ["이미지·도표", "기획서의 화면은 모두 본 MVP 실행 결과, 도표는 직접 작성", "외부 이미지 없음"],
        ["시연 사례", "Akre Capital Management 사례는 SEC 공개 공시 실데이터에 시연용 가상의 선정 논리를 적용한 결과. "
                   "단일 LLM 비교는 같은 모델·같은 원자료로 각 1회 실행", "실제 기관의 선정 사유나 투자 의견이 아님"],
        ["참고자료", "KIC 운용자산 2,320억 달러(2025년 말): 아시아경제 2026-02-23 보도 · 위탁운용 자산 745.8억 달러, 국내 운용사 비중 1.6%"
                   "(2025년 8월): 조세금융신문 2025-10-27 보도(국회 제출 자료 인용)", "언론 보도 인용. 두 수치의 기준 시점이 다름"],
        ["기존·신규 구분", "기존 공개 서비스를 기반으로 하지 않음. 에이전트·도구·분석·화면은 대회 기간 신규 개발",
         "모델·SDK·공개 API는 기존 서비스 활용"],
        ["생성형 AI 활용", "Claude Code(Claude Opus 5.5): 코드 작성·리뷰·테스트, 설계 문서와 기획서 초안, 화면 캡처 자동화",
         "주제 선정·최종 판단·검수는 참가자"],
        ["민감정보", "API 키·개인정보 미포함. SEC 연락처는 환경변수로만 관리하고 저장소·기획서에 넣지 않음", "—"],
    ]
    table(s, X0, 1.86, W_ALL, [1.35, 6.3, 3.6], rows, size=9, head_size=9.5, row_h=0.44)


# ---------------------------------------------------------------- 실행

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("deck")
    ap.add_argument("shots")
    ap.add_argument("out")
    ap.add_argument("--team", default="(닉네임)")
    ap.add_argument("--leader", default="(성명)")
    ap.add_argument("--dur", default="2분 8초")
    ap.add_argument("--cost", default="0.8달러")
    ap.add_argument("--gnd", default="38/38")
    ap.add_argument("--n-asm", default="9")
    ap.add_argument("--n-top", default="3")
    ap.add_argument("--n-ddq", default="6")
    ap.add_argument("--inv-calls", default="9")
    ap.add_argument("--tests", default="32")
    a = ap.parse_args()
    m = {"dur": a.dur, "cost": a.cost, "gnd": a.gnd, "n_asm": a.n_asm, "n_top": a.n_top, "n_ddq": a.n_ddq,
         "inv_calls": a.inv_calls, "tests": a.tests}
    shots = Path(a.shots)
    prs = Presentation(a.deck)
    sl = list(prs.slides)
    assert len(sl) == 12, len(sl)
    s_cover(sl[0], a.team, a.leader)
    s_summary(sl[1], m, shots)
    s_problem(sl[2])
    s_service(sl[3])
    s_diff(sl[4], shots, m)
    s_workflow(sl[5])
    s_judgment(sl[6], shots, m)
    s_tech(sl[7])
    s_data(sl[8])
    s_mvp(sl[9], m)
    s_effect(sl[10], m)
    s_appendix(sl[11])
    prs.save(a.out)
    print("saved", a.out)


if __name__ == "__main__":
    main()
