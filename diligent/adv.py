"""Form ADV Part 1: 운용사별 PDF(IAPD) 읽기, SEC 월간 공식 자료로 과거 시점 조회, 파생 지표.

- get_adv_part1: IAPD 가 제공하는 운용사별 Form ADV Part 1 PDF(가장 최근 제출분)를 읽는다.
- adv_snapshot / adv_history: SEC 가 매달 공개하는 'Investment Adviser Information Reports'
  (등록 운용사 전체 목록, 항목별 열)에서 특정 시점의 값을 읽는다. as_of 이후 자료는 쓰지 않는다.
- coverage_13f_ratio, raum_change, diff_owners: 순수 함수.

읽지 못한 값은 추정하지 않고 None 으로 두며, 이유를 parse_notes / notes 에 남긴다.
"""

from __future__ import annotations

import bisect
import calendar
import csv
import hashlib
import io
import json
import re
import sqlite3
import zipfile
import zlib
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Iterator

from lxml import etree
from pypdf import PdfReader

from .sec_client import SecAccessError, SecClient

ADV_PDF_URL = "https://reports.adviserinfo.sec.gov/reports/ADV/{crd}/PDF/{crd}.pdf"
ADV_REPORTS_INDEX = (
    "https://www.sec.gov/data-research/sec-markets-data/"
    "information-about-registered-investment-advisers-exempt-reporting-advisers"
)

# ---------------------------------------------------------------------------
# 1. PDF → 줄(항목과 가로 위치) 목록
# ---------------------------------------------------------------------------
# IAPD PDF 는 긴 화면을 쪽 단위로 잘라 보여 주는 구조다. 쪽마다 '여기까지의 글 전체'가 든 묶음(Form XObject)이
# 하나씩 있고(글은 누적), 선택 표시(라디오·체크박스)는 그 쪽에 보이는 것만 그림으로 들어 있다.
# 그래서 글은 각 화면의 마지막 묶음에서 한 번만 읽고, 선택 표시는 모든 쪽에서 모아 좌표로 줄에 붙인다.

RADIO_ON, RADIO_OFF, RADIO_UNKNOWN = "◉", "○", "◌"
BOX_ON, BOX_OFF, BOX_UNKNOWN = "☑", "☐", "▢"
_RADIOS = (RADIO_ON, RADIO_OFF, RADIO_UNKNOWN)
_BOXES = (BOX_ON, BOX_OFF, BOX_UNKNOWN)
_MARKS = frozenset(_RADIOS + _BOXES)

# 선택 표시 그림(JPEG 원문)의 SHA-1. 확인한 두 운용사 PDF(CRD 109242, 104596)에서 같았다.
_MARK_BY_SHA1 = {
    "b2f099dcdaedaa4dc625168c8c59f0ae52baa7d7": RADIO_ON,
    "fc6e9e36798464ec1b72d1872d145c9b7e509c2d": RADIO_OFF,
    "07f8c5a3a282f89458df56bd3d457225ac5a5b68": BOX_ON,
    "3073c33580dd99d9cbadd0dc83f1722462e4daea": BOX_OFF,
}
_MARK_BY_SIZE = {(17, 21): RADIO_UNKNOWN, (12, 12): BOX_UNKNOWN}  # 모르는 그림은 '알 수 없음'으로 둔다

_DRAW = re.compile(rb"(?<=\s)cm\s+/(\S+)\s+Do")  # 좌표 변환 뒤 바로 그리기
_DRAW_AT = re.compile(rb"([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+$")
_CM = re.compile(rb"(?<=\s)cm(?=\s)")
_LINE_TOL = 3.0  # 같은 줄로 보는 기준선 차이
_MARK_TOL = 9.0  # 선택 표시를 줄에 붙이는 거리 한도(줄 간격 18 의 절반)
_TEXT_MID = 4.0  # 12pt 글자의 기준선에서 글자 가운데까지

# 읽을 항목이 들어 있는 구간(시작 제목, 끝 제목). 수백 쪽짜리 문서에서 나머지 화면(사모펀드 목록 등)을 건너뛰는 데 쓴다.
_SECTIONS = (
    (b"Item 5 Information About Your Advisory Business", b"Item 6 Other Business Activities"),
    (b"Item 11 Disclosure Information", b"DRP Pages"),
)

Row = list[tuple[float, str]]  # 한 줄: (가로 위치, 글 또는 선택 표시) 를 왼쪽부터


@dataclass
class AdvPdfText:
    rows: list[Row]
    notes: list[str] = field(default_factory=list)
    has_marks: bool = True  # False 면 선택 표시(예/아니오)를 읽지 못한 것

    @property
    def lines(self) -> list[str]:
        return [_line(r) for r in self.rows]


def _line(row: Row) -> str:
    text = " ".join(t for _, t in row)
    return re.sub(r"\s+([?.,:;)])", r"\1", text)  # 정의어(기울임) 뒤 문장부호 앞에 생기는 빈칸 제거


def _draws(data: bytes) -> list[tuple[float, float, str]]:
    """그리기 명령 → (가로 이동, 세로 이동, 그린 것의 이름)."""
    out = []
    for m in _DRAW.finditer(data):
        at = _DRAW_AT.search(data, max(0, m.start() - 160), m.start())
        if at:
            out.append((float(at.group(5)), float(at.group(6)), m.group(1).decode("latin-1")))
    return out


def _form_marks(form, kinds: dict, notes: list[str]) -> list[tuple[float, float, float, str]]:
    """묶음 하나에 그려진 선택 표시 → (x, y, 높이, 표시). kinds 는 그림별 판정을 기억해 두는 곳."""
    data = form.get_data()
    draws = _draws(data)
    if not draws:
        return []
    if len(_CM.findall(data)) != len(draws):
        # 그림마다 좌표 변환이 하나씩이라는 전제가 깨지면 위치를 믿을 수 없다.
        notes.append("선택 표시 위치를 해석할 수 없는 쪽이 있어 그 쪽의 표시는 읽지 않음")
        return []
    images = (form.get("/Resources") or {}).get("/XObject") or {}
    out = []
    for x, y, name in draws:
        image = images.get("/" + name)
        if image is None or image.get("/Subtype") != "/Image":
            continue
        ref = getattr(image, "indirect_reference", None)
        key = ref.idnum if ref is not None else id(image)
        if key not in kinds:
            size = (int(image.get("/Width", 0)), int(image.get("/Height", 0)))
            mark = _MARK_BY_SHA1.get(hashlib.sha1(image.get_data()).hexdigest()) or _MARK_BY_SIZE.get(size)
            kinds[key] = (mark, float(size[1]))
        mark, height = kinds[key]
        if mark:
            out.append((x, y, height, mark))
    return out


def _form_runs(page, form) -> list[tuple[float, float, str]]:
    """묶음 하나의 글 조각 → (x, 기준선 y, 글)."""
    runs: list[tuple[float, float, str]] = []

    def visit(text, _cm, tm, _font, _size):
        if text and text.strip():
            runs.append((float(tm[4]), float(tm[5]), " ".join(text.split())))

    page.extract_xform_text(form, (0,), visitor_text=visit)
    return runs


def _to_rows(runs, marks) -> list[Row]:
    rows: list[tuple[float, Row]] = []
    for x, y, text in sorted(runs, key=lambda r: (-r[1], r[0])):
        if rows and abs(rows[-1][0] - y) <= _LINE_TOL:
            rows[-1][1].append((x, text))
        else:
            rows.append((y, [(x, text)]))
    depth = [-y for y, _ in rows]  # 위에서 아래로 커지는 값(이분 탐색용)
    alone: list[tuple[float, Row]] = []  # 글 없이 선택 표시만 있는 줄
    for x, y, height, mark in sorted(set(marks)):
        target = y + height / 2 - _TEXT_MID
        i = bisect.bisect_left(depth, -target)
        near = [rows[j] for j in (i - 1, i) if 0 <= j < len(rows)] + alone
        best = min(near, key=lambda r: abs(r[0] - target), default=None)
        if best is not None and abs(best[0] - target) <= _MARK_TOL:
            best[1].append((x, mark))
        else:
            alone.append((target, [(x, mark)]))
    return [sorted(items) for _, items in sorted(rows + alone, key=lambda r: -r[0])]


def _needed_strips(texts: list[bytes]) -> set[int]:
    """항목이 든 화면 번호. 구간 제목을 하나라도 못 찾으면 전부 읽는다."""
    need = {0}  # 첫 화면: 머리글
    for start, stop in _SECTIONS:
        a = next((i for i, t in enumerate(texts) if start in t), None)
        b = next((i for i, t in enumerate(texts) if a is not None and i >= a and stop in t), None)
        if a is None or b is None:
            return set(range(len(texts)))
        need.update(range(a, b + 1))
    return need


def adv_pdf_text(pdf: bytes, *, sections_only: bool = False) -> AdvPdfText:
    """IAPD Form ADV PDF → 읽는 순서의 줄 목록. 선택 표시는 ◉ ○ ☑ ☐ 로 줄 안에 들어간다.

    sections_only 면 머리글, Item 5, Item 11 ~ Schedule B 가 든 화면만 읽는다(긴 문서에서 몇 배 빠르다).
    """
    reader = PdfReader(io.BytesIO(pdf))
    notes: list[str] = []
    strips: list[dict] = []  # 화면별: 묶음들(쪽 순서), 마지막 묶음이 있는 쪽
    last = None
    for page in reader.pages:
        contents = page.get_contents()
        xobjects = (page.get("/Resources") or {}).get("/XObject") or {}
        for _x, shift, name in _draws(contents.get_data() if contents is not None else b""):
            form = xobjects.get("/" + name)
            if form is None or form.get("/Subtype") != "/Form":
                continue
            here = (shift, [float(v) for v in form.get("/BBox", [])])
            # 같은 화면 안에서는 쪽이 넘어갈수록 세로 이동값이 커지고 화면 크기는 같다. 어긋나면 새 화면이 시작된 것.
            if last is None or here[0] < last[0] or here[1] != last[1]:
                strips.append({"forms": []})
            last = here
            strips[-1]["forms"].append(form)
            strips[-1]["page"] = page
    if not strips:
        # 예상한 구조가 아니면 글만 그대로 읽는다(선택 표시와 표의 열 위치는 알 수 없음).
        notes.append("PDF 구조가 예상과 달라 글만 읽음(예/아니오 선택 표시와 표는 읽지 못함)")
        rows = [[(0.0, ln.strip())] for p in reader.pages for ln in (p.extract_text() or "").splitlines() if ln.strip()]
        return AdvPdfText(rows=rows, notes=notes, has_marks=False)
    wanted = set(range(len(strips)))
    if sections_only and len(strips) > 2:
        wanted = _needed_strips([s["forms"][-1].get_data() for s in strips])
    rows: list[Row] = []
    kinds: dict = {}
    for i in sorted(wanted):
        forms = strips[i]["forms"]
        marks = [m for form in forms for m in _form_marks(form, kinds, notes)]
        rows.extend(_to_rows(_form_runs(strips[i]["page"], forms[-1]), marks))  # 글은 마지막 묶음에 다 들어 있다
    return AdvPdfText(rows=rows, notes=list(dict.fromkeys(notes)))


# ---------------------------------------------------------------------------
# 2. 줄 목록 → AdvPart1
# ---------------------------------------------------------------------------
@dataclass
class AdvOwner:
    name: str
    entity_type: str | None  # I(개인), DE(국내 법인), FE(해외 법인)
    title: str | None  # 직함 또는 지위
    date_acquired: str | None  # YYYY-MM
    ownership_code: str | None  # NA(<5%), A(5~10%), B(10~25%), C(25~50%), D(50~75%), E(75%+), F(기타: Schedule B)
    control_person: bool | None
    public_reporting: bool | None
    crd: int | None  # 개인의 CRD 번호. 가려진 번호(xxx-xx-xxxx)는 None
    owned_entity: str | None = None  # Schedule B 전용: 지분을 가진 대상 법인


@dataclass
class AdvPart1:
    crd: int
    source_url: str = ""
    fetched_at: str = ""
    name: str | None = None
    filing_type: str | None = None  # 예: "Annual Amendment - All Sections"
    filing_date: str | None = None  # ISO 날짜
    filed_at: str | None = None  # PDF 머리글의 제출 시각(시간대 표기 없음)
    form_revision: str | None = None  # 예: "10/2021"
    employees: int | None = None  # Item 5.A
    employees_investment: int | None = None  # Item 5.B.(1)
    raum_discretionary_usd: int | None = None  # Item 5.F.(2)(a)
    raum_non_discretionary_usd: int | None = None  # (b)
    raum_total_usd: int | None = None  # (c)
    accounts_discretionary: int | None = None  # (d)
    accounts_non_discretionary: int | None = None  # (e)
    accounts_total: int | None = None  # (f)
    raum_non_us_usd: int | None = None  # Item 5.F.(3)
    client_types: list[dict] | None = None  # Item 5.D: code, label, clients, fewer_than_5, raum_usd
    sma_has_assets: bool | None = None  # Item 5.K.(1)
    sma_borrowings: bool | None = None  # Item 5.K.(2)
    sma_derivatives: bool | None = None  # Item 5.K.(3)
    sma_asset_mix: dict | None = None  # Section 5.K.(1): table, mid_year, end_of_year(%), other_description
    sma_exposure: list[dict] | None = None  # Section 5.K.(2): table, period, bucket, raum_usd, borrowings_usd, derivatives_pct
    sma_exposure_narrative: str | None = None  # Section 5.K.(2) 서술(차입·파생 사용 방식)
    item11: dict[str, bool | None] | None = None  # 예: {"11A(1)": False, ...}. 열 이름은 SEC 월간 자료와 같다
    item11_yes: list[str] | None = None  # '예'로 답한 세부 항목
    owners: list[AdvOwner] | None = None  # Schedule A
    indirect_owners: list[AdvOwner] | None = None  # Schedule B
    parse_notes: list[str] = field(default_factory=list)


ITEM11_KEYS = (
    ["11", "11A(1)", "11A(2)", "11B(1)", "11B(2)"]
    + [f"11C({n})" for n in range(1, 6)]
    + [f"11D({n})" for n in range(1, 6)]
    + [f"11E({n})" for n in range(1, 5)]
    + ["11F", "11G", "11H(1)(a)", "11H(1)(b)", "11H(1)(c)", "11H(2)"]
)

SMA_ASSET_TYPES = {
    "i": "exchange_traded_equity",
    "ii": "non_exchange_traded_equity",
    "iii": "us_government_agency_bonds",
    "iv": "us_state_local_bonds",
    "v": "sovereign_bonds",
    "vi": "investment_grade_corporate_bonds",
    "vii": "non_investment_grade_corporate_bonds",
    "viii": "derivatives",
    "ix": "registered_funds",
    "x": "pooled_vehicles",
    "xi": "cash",
    "xii": "other",
}
_DERIVATIVE_TYPES = ("interest_rate", "foreign_exchange", "credit", "equity", "commodity", "other")
_BUCKETS = {"Less than 10%": "<10%", "10-149%": "10-149%", "150% or more": ">=150%"}


def _int(text: str | None) -> int | None:
    t = (text or "").replace("$", "").replace(",", "").strip()
    return int(t) if t.isdigit() else None


def _pct(text: str) -> float | None:
    t = text.replace("%", "").strip()
    try:
        return float(t) if t else None
    except ValueError:
        return None


def _find(lines: list[str], pattern: str, start: int = 0, stop: int | None = None) -> int | None:
    rx = re.compile(pattern)
    for i in range(start, len(lines) if stop is None else min(stop, len(lines))):
        if rx.search(lines[i]):
            return i
    return None


def _span(lines: list[str], start_pat: str, stop_pat: str, lo: int = 0, hi: int | None = None) -> tuple[int, int] | None:
    """start_pat 줄부터 그 뒤 처음 나오는 stop_pat 줄 앞까지."""
    i = _find(lines, start_pat, lo, hi)
    if i is None:
        return None
    j = _find(lines, stop_pat, i + 1, hi)
    return i, (j if j is not None else (len(lines) if hi is None else hi))


def _yes_no(row: Row) -> bool | None:
    """'예 아니오' 라디오 한 쌍(왼쪽이 예). 하나만 선택돼 있을 때만 답으로 본다."""
    radios = [t for _, t in row if t in _RADIOS]
    if len(radios) == 2 and sorted(radios) == sorted((RADIO_ON, RADIO_OFF)):
        return radios[0] == RADIO_ON
    return None


def _number_after(lines: list[str], i: int, limit: int = 3) -> int | None:
    """질문 줄 뒤에 오는 '숫자만 있는 줄'. 다음 질문이 먼저 나오면 답이 비어 있는 것."""
    for ln in lines[i + 1 : i + 1 + limit]:
        if re.fullmatch(r"\$?\s*[\d,]+", ln):
            return _int(ln)
        if re.match(r"(\(\d+\)|[A-Z]\.)\s", ln):
            return None
    return None


def _parse_header(lines: list[str], out: AdvPart1) -> int | None:
    shown_crd = None
    for ln in lines[:15]:
        if m := re.match(r"Primary Business Name:\s*(.*?)\s*CRD Number:\s*(\d+)\s*$", ln):
            out.name, shown_crd = (m.group(1) or None), int(m.group(2))
        elif m := re.match(r"(.+?)\s+Rev\.\s*(\d{1,2}/\d{4})\s*$", ln):
            out.filing_type, out.form_revision = m.group(1), m.group(2)
        elif re.fullmatch(r"\d{1,2}/\d{1,2}/\d{4}\s+\d{1,2}:\d{2}:\d{2}\s+[AP]M", ln):
            try:
                dt = datetime.strptime(" ".join(ln.split()), "%m/%d/%Y %I:%M:%S %p")
            except ValueError:
                continue
            out.filing_date, out.filed_at = dt.date().isoformat(), dt.isoformat()
    if out.filing_type is None:
        out.parse_notes.append("제출 유형을 머리글에서 찾지 못함")
    if out.filing_date is None:
        out.parse_notes.append("제출 일시를 머리글에서 찾지 못함")
    return shown_crd


def _parse_client_types(rows: list[Row], lines: list[str], lo: int, hi: int, out: AdvPart1) -> None:
    h = next((i for i in range(lo, hi) if any(t.startswith("(1) Number of") for _, t in rows[i])), None)
    if h is None:
        out.parse_notes.append("Item 5.D 표의 머리글을 찾지 못함")
        return
    # 머리글은 두세 줄에 걸친다(문서 폭에 따라 '(3) Amount…' 이 다음 줄로 넘어가기도 한다).
    heads = {"(1) Number of": None, "(2) Fewer than": None, "(3) Amount of Regulatory Assets": None}
    for row in rows[h : h + 3]:
        if any(re.match(r"\([a-n]\)(\s|$)", t) for _, t in row):
            break  # 고객 유형 줄이 시작됨
        for x, t in row:
            for start in heads:
                if t.startswith(start) and heads[start] is None:
                    heads[start] = x
    if None in heads.values():
        out.parse_notes.append("Item 5.D 표의 열 위치를 알 수 없음")
        return
    x1, x2, x3 = (x - 10 for x in heads.values())
    items: list[dict] = []
    for i in range(h + 1, hi):
        if lines[i].startswith("Compensation Arrangements") or re.match(r"E\.\s", lines[i]):
            break
        row = rows[i]
        label = _line([(x, t) for x, t in row if x < x1 and t not in _MARKS])
        m = re.match(r"\(([a-n])\)\s*(.*)", label)
        if m:
            counts = [t for x, t in row if x1 <= x < x2 and t not in _MARKS]
            boxes = [t for x, t in row if t in _BOXES]
            amounts = [t for x, t in row if x >= x3 and t.startswith("$")]
            items.append(
                {
                    "code": m.group(1),
                    "label": m.group(2),
                    "clients": _int(counts[0]) if len(counts) == 1 else None,
                    "fewer_than_5": {BOX_ON: True, BOX_OFF: False}.get(boxes[0]) if len(boxes) == 1 else None,
                    "raum_usd": _int(amounts[0]) if len(amounts) == 1 else None,
                }
            )
        elif items and label and all(x < x1 for x, _ in row):
            items[-1]["label"] = f"{items[-1]['label']} {label}"  # 줄이 바뀐 고객 유형 이름
    if not items:
        out.parse_notes.append("Item 5.D 표에서 고객 유형 줄을 찾지 못함")
        return
    if [it["code"] for it in items] != list("abcdefghijklmn"):
        out.parse_notes.append("Item 5.D 표의 고객 유형이 (a)~(n) 순서와 다름")
    out.client_types = items


def _parse_item5(rows: list[Row], lines: list[str], out: AdvPart1) -> None:
    note = out.parse_notes.append
    span = _span(lines, r"^Item 5 Information About Your Advisory Business", r"^Item 6 ")
    if span is None:
        note("Item 5 를 찾지 못함")
        return
    lo, hi = span

    i = _find(lines, r"^A\.\s+Approximately how many employees do you have\?", lo, hi)
    out.employees = _number_after(lines, i) if i is not None else None
    if out.employees is None:
        note("Item 5.A 직원 수를 읽지 못함")
    i = _find(lines, r"^B\.\s+\(1\)\s+Approximately how many of the employees reported in 5\.A\. perform investment advisory", lo, hi)
    out.employees_investment = _number_after(lines, i) if i is not None else None
    if out.employees_investment is None:
        note("Item 5.B.(1) 투자자문 인력 수를 읽지 못함")

    _parse_client_types(rows, lines, lo, hi, out)

    # Item 5.F
    i = _find(lines, r"^F\.\s+\(1\)\s+Do you provide continuous and regular supervisory or management services", lo, hi)
    manages = _yes_no(rows[i]) if i is not None else None
    fields = (
        ("Discretionary", "a", "d", "raum_discretionary_usd", "accounts_discretionary"),
        ("Non-Discretionary", "b", "e", "raum_non_discretionary_usd", "accounts_non_discretionary"),
        ("Total", "c", "f", "raum_total_usd", "accounts_total"),
    )
    for label, amount_key, count_key, amount_attr, count_attr in fields:
        j = _find(lines, rf"^{label}:\s*\({amount_key}\)", lo, hi)
        m = re.fullmatch(rf"{label}:\s*\({amount_key}\)\s*\$\s*([\d,]*)\s*\({count_key}\)\s*([\d,]*)", lines[j]) if j is not None else None
        if m:
            setattr(out, amount_attr, _int(m.group(1)))
            setattr(out, count_attr, _int(m.group(2)))
    if out.raum_total_usd is None:
        note("Item 5.F.(1) 답이 '아니오'라 규제 기준 운용자산이 없음" if manages is False else "Item 5.F.(2) 규제 기준 운용자산을 읽지 못함")
    elif None not in (out.raum_discretionary_usd, out.raum_non_discretionary_usd) and (
        out.raum_discretionary_usd + out.raum_non_discretionary_usd != out.raum_total_usd
    ):
        note("Item 5.F.(2): 일임 + 비일임 금액이 합계와 다름(원문 그대로 둠)")
    if out.client_types and out.raum_total_usd is not None:
        amounts = [c["raum_usd"] for c in out.client_types]
        if None not in amounts and sum(amounts) != out.raum_total_usd:
            note("Item 5.D.(3) 고객 유형별 금액 합이 Item 5.F.(2)(c) 합계와 다름(원문 그대로 둠)")
    i = _find(lines, r"^\(3\)\s+What is the approximate amount of your total regulatory assets under management", lo, hi)
    out.raum_non_us_usd = _number_after(lines, i) if i is not None else None

    # Item 5.K 질문
    k = _find(lines, r"^K\.\s+Separately Managed Account Clients", lo, hi)
    questions = (
        ("sma_has_assets", r"^\(1\)\s+Do you have regulatory assets under management attributable to clients other than"),
        ("sma_borrowings", r"^\(2\)\s+Do you engage in borrowing transactions on behalf of any of the separately managed"),
        ("sma_derivatives", r"^\(3\)\s+Do you engage in derivative transactions on behalf of any of the separately managed"),
    )
    for attr, pattern in questions:
        j = _find(lines, pattern, k, hi) if k is not None else None
        setattr(out, attr, _yes_no(rows[j]) if j is not None else None)
        if getattr(out, attr) is None:
            note(f"Item 5.K 질문({attr})의 예/아니오를 읽지 못함")

    _parse_sma_mix(rows, lines, lo, hi, out)
    _parse_sma_exposure(rows, lines, lo, hi, out)


def _parse_sma_mix(rows: list[Row], lines: list[str], lo: int, hi: int, out: AdvPart1) -> None:
    span = _span(lines, r"^SECTION 5\.K\.\(1\) Separately Managed Accounts", r"^SECTION |^Item \d", lo, hi)
    if span is None:
        if out.sma_has_assets:
            out.parse_notes.append("Section 5.K.(1) 을 찾지 못함")
        return
    tables: dict[str, dict[str, list[float | None]]] = {"a": {}, "b": {}}
    described: dict[str, str] = {}
    table = None
    i = span[0]
    while i < span[1]:
        ln = lines[i]
        if m := re.match(r"\(([ab])\) Asset Type", ln):
            table = m.group(1)
        elif table and (m := re.match(r"\((i|ii|iii|iv|v|vi|vii|viii|ix|x|xi|xii)\)\s", ln)):
            tables[table][m.group(1)] = [_pct(t) for _, t in rows[i] if re.fullmatch(r"[\d.]*\s*%", t)]
        elif table and ln.startswith('Generally describe any assets included in "Other"'):
            text = []
            while i + 1 < span[1] and not re.match(r"\([ab]\) Asset Type", lines[i + 1]):
                i += 1
                text.append(lines[i])
            if text:
                described[table] = " ".join(text)
        i += 1
    width = {"a": 2, "b": 1}
    filled = [
        t
        for t in ("a", "b")
        if list(tables[t]) == list(SMA_ASSET_TYPES)
        and all(len(v) == width[t] for v in tables[t].values())
        and any(x is not None for v in tables[t].values() for x in v)
    ]
    if len(filled) != 1:
        if out.sma_has_assets or filled:
            out.parse_notes.append("Section 5.K.(1) 자산 구성 표를 읽지 못함(표가 비었거나 두 표가 모두 채워짐)")
        return
    t = filled[0]
    end = {SMA_ASSET_TYPES[k]: v[-1] for k, v in tables[t].items()}
    mid = {SMA_ASSET_TYPES[k]: v[0] for k, v in tables[t].items()} if t == "a" else None
    out.sma_asset_mix = {"table": t, "mid_year": mid, "end_of_year": end, "other_description": described.get(t)}
    total = sum(v for v in end.values() if v is not None)
    if not 99 <= total <= 101:
        out.parse_notes.append(f"Section 5.K.(1) 기말 비중 합이 100% 가 아님({total:g}%)")


def _parse_sma_exposure(rows: list[Row], lines: list[str], lo: int, hi: int, out: AdvPart1) -> None:
    span = _span(lines, r"^SECTION 5\.K\.\(2\) Separately Managed Accounts", r"^SECTION |^Item \d", lo, hi)
    if span is None:
        if out.sma_borrowings or out.sma_derivatives:
            out.parse_notes.append("Section 5.K.(2) 를 찾지 못함")
        return
    found: list[dict] = []
    narratives: list[str] = []
    where = None  # (표, 시점)
    bad = False
    i = span[0]
    while i < span[1]:
        ln = lines[i]
        if ln.startswith("(i) Mid-Year"):
            where = ("a", "mid_year")
        elif ln.startswith("(ii) End of Year"):
            where = ("a", "end_of_year")
        elif ln.startswith("(b) In the table below"):
            where = ("b", "end_of_year")
        elif where and (label := next((t for _, t in rows[i] if t in _BUCKETS), None)):
            cells = [t for _, t in rows[i] if t != label and t not in _MARKS]
            dollars = [t for t in cells if t.startswith("$")]
            pcts = [t for t in cells if t.endswith("%")]
            want_pct = 6 if where[0] == "a" else 0
            if len(dollars) != 2 or len(pcts) != want_pct or len(cells) != 2 + want_pct:
                bad = True
            else:
                rec = {
                    "table": where[0],
                    "period": where[1],
                    "bucket": _BUCKETS[label],
                    "raum_usd": _int(dollars[0]),
                    "borrowings_usd": _int(dollars[1]),
                    "derivatives_pct": dict(zip(_DERIVATIVE_TYPES, map(_pct, pcts))) if want_pct else None,
                }
                values = [rec["raum_usd"], rec["borrowings_usd"], *(rec["derivatives_pct"] or {}).values()]
                if any(v is not None for v in values):
                    found.append(rec)
        elif where and ln.startswith("management of the separately managed accounts that you advise."):
            text = []  # 표 아래 '선택 서술' 칸
            while i + 1 < span[1] and not lines[i + 1].startswith(("(ii) End of Year", "(b) In the table below")):
                i += 1
                text.append(lines[i])
            if text:
                narratives.append(" ".join(text))
        i += 1
    if bad:
        out.parse_notes.append("Section 5.K.(2) 표의 칸 수가 예상과 달라 읽지 않은 줄이 있음")
    out.sma_exposure = found
    out.sma_exposure_narrative = narratives[-1] if narratives else None
    if not found and (out.sma_borrowings or out.sma_derivatives):
        out.parse_notes.append("Item 5.K.(2)/(3) 은 '예'인데 Section 5.K.(2) 표에 값이 없음(보고 기준 미만일 수 있음)")


def _parse_item11(rows: list[Row], lines: list[str], out: AdvPart1) -> None:
    span = _span(lines, r"^Item 11 Disclosure Information", r"^Item 12 ")
    if span is None:
        out.parse_notes.append("Item 11 을 찾지 못함")
        return
    answers: dict[str, bool | None] = {}
    repeated: set[str] = set()
    letter = number = sub = None
    for i in range(span[0] + 1, span[1]):
        ln = lines[i]
        if m := re.match(r"([A-H])\.\s+(.*)", ln):
            letter, number, sub, ln = m.group(1), None, None, m.group(2)
        if letter and (m := re.match(r"\((\d)\)\s", ln)):
            number, sub = m.group(1), None
        elif letter and number and (m := re.match(r"\(([a-c])\)\s", ln)):
            sub = m.group(1)
        if sum(t in _RADIOS for _, t in rows[i]) != 2:
            continue
        key = "11" + (letter or "") + (f"({number})" if number else "") + (f"({sub})" if sub else "")
        if key in answers:
            repeated.add(key)
        answers[key] = _yes_no(rows[i])
    for key in repeated:
        answers[key] = None  # 같은 항목에 답이 두 번 잡히면 믿지 않는다
    extra = sorted(set(answers) - set(ITEM11_KEYS))
    out.item11 = {k: answers.get(k) for k in ITEM11_KEYS}
    unread = [k for k, v in out.item11.items() if v is None]
    if extra or unread:
        out.parse_notes.append(
            "Item 11 에서 읽지 못한 항목: " + ", ".join(unread or ["없음"]) + (f" / 예상 밖 항목: {', '.join(extra)}" if extra else "")
        )
    out.item11_yes = [k for k, v in out.item11.items() if v is True]


def _parse_owners(rows: list[Row], lines: list[str], span: tuple[int, int] | None, name: str, out: AdvPart1) -> list[AdvOwner] | None:
    if span is None:
        out.parse_notes.append(f"{name} 를 찾지 못함")
        return None
    lo, hi = span
    h = _find(lines, r"^FULL LEGAL NAME", lo, hi)
    if h is None:
        if _find(lines, r"^No Information Filed", lo, hi) is not None:
            return []
        out.parse_notes.append(f"{name} 표의 머리글을 찾지 못함")
        return None
    # 머리글은 문서마다 줄바꿈 위치가 달라 첫 낱말로만 열을 알아본다.
    heads = (
        ("name", "FULL LEGAL NAME"),
        ("type", "DE/FE/I"),
        ("entity", "Entity"),
        ("title", "Title"),
        ("title", "Status"),
        ("date", "Date"),
        ("code", "Ownership"),
        ("control", "Control"),
        ("pr", "PR"),
        ("id", "CRD"),
    )
    cols: dict[str, float] = {}
    for x, t in rows[h]:
        key = next((k for k, start in heads if t.startswith(start)), None)
        if key:
            cols.setdefault(key, x)
    need = {"name", "type", "title", "date", "code", "control", "pr", "id"}
    if not need <= set(cols):
        out.parse_notes.append(f"{name} 표의 열 위치를 알 수 없음")
        return None
    order = sorted(cols.items(), key=lambda kv: kv[1])

    def cells(row: Row) -> dict[str, str]:
        got: dict[str, list[str]] = {}
        for x, t in row:
            key = next((k for k, cx in reversed(order) if x >= cx - 3), order[0][0])
            got.setdefault(key, []).append(t)
        return {k: " ".join(v) for k, v in got.items()}

    records: list[dict[str, str]] = []
    for i in range(h + 1, hi):
        c = cells(rows[i])
        if c.get("type") in ("I", "DE", "FE"):
            records.append(c)
        elif records and set(c) <= {"name", "title", "entity"}:
            for k, v in c.items():  # 칸 안에서 줄이 바뀐 이름·직함
                records[-1][k] = f"{records[-1].get(k, '')} {v}".strip()
    owners = []
    for c in records:
        m = re.fullmatch(r"(\d{2})/(\d{4})", c.get("date", ""))
        owners.append(
            AdvOwner(
                name=c.get("name", ""),
                entity_type=c.get("type"),
                title=c.get("title"),
                date_acquired=f"{m.group(2)}-{m.group(1)}" if m else None,
                ownership_code=c.get("code"),
                control_person={"Y": True, "N": False}.get(c.get("control", "")),
                public_reporting={"Y": True, "N": False}.get(c.get("pr", "")),
                crd=int(c["id"]) if c.get("id", "").isdigit() else None,
                owned_entity=c.get("entity"),
            )
        )
    return owners


def parse_adv_part1(
    rows: list[Row],
    *,
    crd: int,
    source_url: str = "",
    fetched_at: str = "",
    notes: list[str] | None = None,
    has_marks: bool = True,
) -> AdvPart1:
    """adv_pdf_text 의 줄 목록에서 항목을 읽는다. 위치를 분명히 찾지 못한 값은 None 이다."""
    rows = [[(float(x), str(t)) for x, t in row] for row in rows]
    lines = [_line(r) for r in rows]
    out = AdvPart1(crd=crd, source_url=source_url, fetched_at=fetched_at, parse_notes=list(notes or []))
    shown_crd = _parse_header(lines, out)
    if shown_crd != crd:
        # 다른 운용사의 문서일 수 있으면 아무 값도 쓰지 않는다.
        blank = AdvPart1(crd=crd, source_url=source_url, fetched_at=fetched_at, parse_notes=out.parse_notes)
        blank.parse_notes.append(f"문서 머리글의 CRD({shown_crd})가 요청한 CRD({crd})와 달라 읽지 않음")
        return blank
    _parse_item5(rows, lines, out)
    if has_marks:
        _parse_item11(rows, lines, out)
    else:
        out.parse_notes.append("선택 표시를 읽지 못해 Item 11 은 비워 둠")
    out.owners = _parse_owners(rows, lines, _span(lines, r"^Schedule A$", r"^Schedule B$"), "Schedule A", out)
    out.indirect_owners = _parse_owners(
        rows, lines, _span(lines, r"^Schedule B$", r"^Schedule D - Miscellaneous|^Schedule R$|^DRP Pages$"), "Schedule B", out
    )
    return out


def _iso(d: date | str | None) -> str | None:
    if d is None:
        return None
    return d.isoformat()[:10] if isinstance(d, (date, datetime)) else date.fromisoformat(str(d)[:10]).isoformat()


def part1_as_of(part: AdvPart1, as_of: date | str | None) -> AdvPart1:
    """as_of 가 있고 문서의 제출일이 그 뒤(또는 알 수 없음)이면 값을 모두 비운 사본을 돌려준다."""
    limit = _iso(as_of)
    if not limit or (part.filing_date is not None and part.filing_date <= limit):
        return part
    note = f"최신 Form ADV 는 기준일({limit}) 이후 제출분이거나 제출일을 알 수 없어 쓰지 않음. 과거 시점 값은 adv_history 사용"
    return AdvPart1(crd=part.crd, source_url=part.source_url, fetched_at=part.fetched_at, parse_notes=[note])


def adv_part1_from_dict(rec: dict) -> AdvPart1:
    """dataclasses.asdict(AdvPart1) 형태의 dict → AdvPart1 (저장해 둔 값이나 가상 데이터를 되살릴 때)."""
    rec = dict(rec)
    for key in ("owners", "indirect_owners"):
        if rec.get(key) is not None:
            rec[key] = [o if isinstance(o, AdvOwner) else AdvOwner(**o) for o in rec[key]]
    return AdvPart1(**rec)


def get_adv_part1(client: SecClient, crd: int, as_of: date | str | None = None, *, refresh: bool = False) -> AdvPart1:
    """IAPD 의 운용사별 Form ADV Part 1 PDF(가장 최근 제출분)를 받아 읽는다.

    IAPD 는 현재 시점 문서만 준다. as_of 가 있고 문서의 제출일이 그 뒤(또는 알 수 없음)이면 값을 쓰지 않는다.
    """
    url = ADV_PDF_URL.format(crd=crd)
    try:
        fetched = client.get_bytes(url, refresh=refresh)
    except SecAccessError as e:
        if "404" not in str(e):
            raise
        return AdvPart1(crd=crd, source_url=url, parse_notes=["IAPD 에 이 운용사의 Form ADV PDF 가 없음(404)"])
    for rec in _saved(client, crd):
        if rec.get("parser") == _PARSER_VERSION and rec["part"].get("fetched_at") == fetched.fetched_at:
            return part1_as_of(adv_part1_from_dict(rec["part"]), as_of)  # 같은 원문을 이미 읽어 둔 것
    pdf = fetched.read()
    if not pdf.startswith(b"%PDF"):
        return AdvPart1(crd=crd, source_url=url, fetched_at=fetched.fetched_at, parse_notes=["받은 자료가 PDF 가 아님"])
    text = adv_pdf_text(pdf, sections_only=True)
    part = parse_adv_part1(
        text.rows, crd=crd, source_url=url, fetched_at=fetched.fetched_at, notes=text.notes, has_marks=text.has_marks
    )
    if part.filing_date:
        # IAPD 는 새 제출분이 나오면 같은 주소의 PDF 를 바꾼다. 읽은 결과를 제출일별로 남겨 두어 나중에 비교할 수 있게 한다.
        path = _saved_dir(client, crd) / f"{part.filing_date}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"parser": _PARSER_VERSION, "part": asdict(part)}, ensure_ascii=False), encoding="utf-8")
    return part1_as_of(part, as_of)


_PARSER_VERSION = 1  # 읽는 규칙을 바꾸면 올린다(저장해 둔 결과를 다시 읽게 됨)


def _saved_dir(client: SecClient, crd: int) -> Path:
    return Path(client.cache_dir) / "adv_part1" / str(crd)


def _saved(client: SecClient, crd: int) -> list[dict]:
    out = []
    for path in sorted(_saved_dir(client, crd).glob("*.json")):
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if isinstance(rec, dict) and isinstance(rec.get("part"), dict):
            out.append(rec)
    return out


def saved_adv_part1(client: SecClient, crd: int) -> list[AdvPart1]:
    """지금까지 받아 읽어 둔 제출분들을 제출일 순으로. 소유·임원 명단 비교(diff_owners)처럼 두 시점이 필요할 때 쓴다.

    이 컴퓨터에서 받은 적이 있는 제출분만 있으므로, 그 사이에 다른 제출분이 있었을 수 있다.
    """
    return [adv_part1_from_dict(rec["part"]) for rec in _saved(client, crd)]


# ---------------------------------------------------------------------------
# 3. SEC 월간 공식 자료(Investment Adviser Information Reports) → 과거 시점 값
# ---------------------------------------------------------------------------
# 매달 한 파일(등록 운용사 전체, 운용사당 한 줄, Form ADV 항목별 열). 시기에 따라 ZIP 안의 CSV,
# ZIP 안의 XLSX, XLSX 단독으로 올라와 있다. 내려받은 원문은 캐시에 두고, 필요한 열만 뽑아
# data/cache/adv_reports_v<판>.sqlite 에 색인해 둔다(운용사 한 곳을 찾으려고 수십 MB 를 매번 다시 읽지 않도록).

_INDEX_VERSION = 2
_MONTHS = {m: i for i, m in enumerate(calendar.month_name) if m}
_REPORT_LINK = re.compile(
    r'<a href="([^"]+)"[^>]*>\s*Registered Investment Advisers,\s*([A-Za-z]+)\s+(\d{4})\s*</a>\s*</td>\s*<td[^>]*>\s*([A-Z]+)\s*</td>'
)
_KEEP_COLUMN = re.compile(
    r"^(Organization CRD\s*#|SEC\s*#|Primary Business Name|Legal Name|Latest ADV Filing Date|Form Version|SEC Current Status"
    r"|5A|5B\(1\)|5F.*|5D\([a-n]\)\(\d\)|5K\(\d\)|5\.K\..*|11.*|Count of 11.*)$"
)
_XLSX_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_EXCEL_DAY0 = date(1899, 12, 30)


@dataclass(frozen=True)
class AdvReportFile:
    year: int  # 목록에 적힌 연·월
    month: int
    url: str
    format: str  # ZIP, XLSX, PDF(자료 없음 안내문)


@dataclass
class AdvSnapshot:
    crd: int
    requested_date: str  # 요청한 기준일
    file_date: str | None = None  # 사용한 월간 파일의 기준일(이 날짜까지 제출된 ADV 가 반영됨)
    source_url: str | None = None  # 사용한 월간 파일 주소
    fetched_at: str | None = None
    in_file: bool = False  # 그 파일에 이 운용사가 있었는지
    name: str | None = None
    adv_filing_date: str | None = None  # 그 시점 최신 Form ADV 제출일
    raum_discretionary_usd: int | None = None
    raum_non_discretionary_usd: int | None = None
    raum_total_usd: int | None = None
    accounts_discretionary: int | None = None
    accounts_non_discretionary: int | None = None
    accounts_total: int | None = None
    employees: int | None = None
    employees_investment: int | None = None
    sma_borrowings: bool | None = None  # 5K(2)
    sma_derivatives: bool | None = None  # 5K(3)
    item11_yes: list[str] | None = None  # '예'인 Item 11 세부 항목(열 이름 그대로)
    columns: dict[str, str] = field(default_factory=dict)  # 색인해 둔 원문 열(이름 → 값)
    notes: list[str] = field(default_factory=list)


def _report_files(html: str) -> list[AdvReportFile]:
    files = []
    for href, month, year, fmt in _REPORT_LINK.findall(html):
        if month in _MONTHS:
            url = href if href.startswith("http") else "https://www.sec.gov" + href
            files.append(AdvReportFile(year=int(year), month=_MONTHS[month], url=url, format=fmt))
    return sorted(files, key=lambda f: (f.year, f.month), reverse=True)


def list_adv_reports(client: SecClient, *, refresh: bool = False) -> list[AdvReportFile]:
    """SEC 목록 페이지에서 '등록 운용사' 월간 파일을 최신순으로."""
    return _report_files(client.get(ADV_REPORTS_INDEX, refresh=refresh).text)


def _reports_for(client: SecClient, target: date) -> list[AdvReportFile]:
    page = client.get(ADV_REPORTS_INDEX)
    files = _report_files(page.text)
    newest = (files[0].year, files[0].month) if files else (0, 0)
    if newest < (target.year, target.month) and not client.offline:
        # 캐시된 목록에 필요한 달이 없고 받은 지 하루가 넘었으면 목록만 다시 받는다(실패하면 가진 목록으로 진행).
        try:
            age = datetime.now(timezone.utc) - datetime.fromisoformat(page.fetched_at.replace("Z", "+00:00"))
            if age > timedelta(days=1):
                files = _report_files(client.get(ADV_REPORTS_INDEX, refresh=True).text)
        except Exception:  # noqa: BLE001
            pass
    return [f for f in files if (f.year, f.month) <= (target.year, target.month)]


def _number(text: str | None) -> int | None:
    t = (text or "").replace(",", "").replace("$", "").strip()
    if not t:
        return None
    try:
        d = Decimal(t)
    except InvalidOperation:
        return None
    return int(d) if d == d.to_integral_value() else None


def _us_date(text: str | None) -> str | None:
    """'06/04/2026' 또는 엑셀 날짜 일련번호 → ISO."""
    t = (text or "").strip()
    if re.fullmatch(r"\d{4,6}(\.0+)?", t):
        return (_EXCEL_DAY0 + timedelta(days=int(float(t)))).isoformat()
    for fmt in ("%m/%d/%Y", "%m/%d/%y"):
        try:
            return datetime.strptime(t, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _xlsx_rows(zf: zipfile.ZipFile, keep) -> Iterator[dict[int, str]]:
    """XLSX 첫 시트의 줄을 {열 번호: 값} 으로. 첫 줄(머리글)은 전부, 그 뒤는 keep(열 번호) 이 True 인 열만."""
    shared: list[str] = []
    if "xl/sharedStrings.xml" in zf.namelist():
        with zf.open("xl/sharedStrings.xml") as fh:
            for _, el in etree.iterparse(fh, tag=_XLSX_NS + "si"):
                shared.append("".join(t.text or "" for t in el.iter(_XLSX_NS + "t")))
                el.clear()
    sheets = sorted(n for n in zf.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n))
    if not sheets:
        return
    col_of: dict[str, int] = {}
    first = True
    with zf.open(sheets[0]) as fh:
        for _, el in etree.iterparse(fh, tag=_XLSX_NS + "row"):
            vals: dict[int, str] = {}
            for n, cell in enumerate(el):
                letters = (cell.get("r") or "").rstrip("0123456789")
                col = col_of.get(letters)
                if col is None:
                    col = n
                    if letters:
                        col = 0
                        for ch in letters:
                            col = col * 26 + ord(ch) - 64
                        col -= 1
                        col_of[letters] = col
                if not first and not keep(col):
                    continue
                kind = cell.get("t")
                v = cell.find(_XLSX_NS + "v")
                if kind == "s" and v is not None and v.text is not None:
                    vals[col] = shared[int(v.text)]
                elif kind == "inlineStr":
                    vals[col] = "".join(t.text or "" for t in cell.iter(_XLSX_NS + "t"))
                elif kind != "e" and v is not None and v.text is not None:
                    vals[col] = v.text
            first = False
            yield vals
            el.clear()
            while el.getprevious() is not None:
                del el.getparent()[0]


def _text_rows(fh, keep) -> Iterator[dict[int, str]]:
    text = io.TextIOWrapper(fh, encoding="cp1252", errors="replace", newline="")
    head = text.readline()
    delimiter = max(",|\t", key=head.count)
    header = next(csv.reader([head], delimiter=delimiter))
    yield dict(enumerate(header))
    for row in csv.reader(text, delimiter=delimiter):
        yield {i: v for i, v in enumerate(row) if keep(i)}


def _open_report(path: Path, keep) -> tuple[str | None, date | None, Iterator[dict[int, str]] | None]:
    """월간 파일 → (안의 파일 이름, 안의 파일이 만들어진 날짜, 줄 반복자). 표가 아니면 반복자는 None."""
    if not zipfile.is_zipfile(path):
        return None, None, None
    zf = zipfile.ZipFile(path)
    names = zf.namelist()
    if "xl/workbook.xml" in names:
        return None, None, _xlsx_rows(zf, keep)
    tables = [i for i in zf.infolist() if i.filename.lower().endswith((".csv", ".txt", ".xlsx"))]
    if len(tables) != 1:
        return None, None, None
    info = tables[0]
    made = date(*info.date_time[:3]) if info.date_time[0] > 1980 else None
    if info.filename.lower().endswith(".xlsx"):
        inner = zipfile.ZipFile(io.BytesIO(zf.read(info)))
        return info.filename, made, _xlsx_rows(inner, keep)
    return info.filename, made, _text_rows(zf.open(info), keep)


def _name_date(f: AdvReportFile) -> date | None:
    """파일 이름의 날짜(ia110226 → 2026-11-02). 목록의 연·월과 맞을 때만 쓴다."""
    m = re.match(r"ia(\d{8}|\d{6})(?!\d)", f.url.rsplit("/", 1)[-1].lower())
    if not m:
        return None
    digits = m.group(1)
    if len(digits) == 6 and digits[2:] == str(f.year):
        return None  # 'mmyyyy' 일 수 있어 날짜로 볼 수 없다
    year = int(digits[4:]) if len(digits) == 8 else 2000 + int(digits[4:])
    try:
        d = date(year, int(digits[:2]), int(digits[2:4]))
    except ValueError:
        return None
    return d if (d.year, d.month) == (f.year, f.month) else None


def _db(client: SecClient) -> sqlite3.Connection:
    Path(client.cache_dir).mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(Path(client.cache_dir) / f"adv_reports_v{_INDEX_VERSION}.sqlite", timeout=120)
    con.execute(
        "CREATE TABLE IF NOT EXISTS files (id INTEGER PRIMARY KEY, url TEXT UNIQUE, usable INTEGER, file_date TEXT, "
        "date_basis TEXT, member TEXT, firms INTEGER, max_filing_date TEXT, fetched_at TEXT, note TEXT, columns TEXT)"
    )
    con.execute("CREATE TABLE IF NOT EXISTS firms (crd INTEGER, file INTEGER, data BLOB, PRIMARY KEY (crd, file)) WITHOUT ROWID")
    return con


def _index_report(client: SecClient, f: AdvReportFile, con: sqlite3.Connection) -> dict:
    """월간 파일 하나를 (없으면 받아서) 색인하고 그 파일의 정보를 돌려준다."""
    fields = ("id", "usable", "file_date", "date_basis", "member", "firms", "max_filing_date", "fetched_at", "note", "columns")
    got = con.execute(f"SELECT {', '.join(fields)} FROM files WHERE url = ?", (f.url,)).fetchone()
    if got:
        return dict(zip(fields, got))

    meta = dict.fromkeys(fields)
    header: dict[int, str] = {}
    records = []
    max_filing = member = made = rows = None
    if f.format != "PDF":  # PDF 는 '그 달 자료 없음' 안내문이라 받지 않는다
        fetched = client.get_bytes(f.url)
        meta["fetched_at"] = fetched.fetched_at
        member, made, rows = _open_report(fetched.path, lambda col: col in header)
    meta.update(usable=0, member=member, firms=0)
    if rows is None:
        meta["note"] = "표 자료가 아님(SEC 가 그 달 자료를 내지 않았거나 형식을 알 수 없음)"
    else:
        names = {i: (v or "").strip() for i, v in next(rows, {}).items()}
        crd_col = next((i for i, n in names.items() if re.fullmatch(r"Organization CRD\s*#", n)), None)
        header.update({i: n for i, n in names.items() if _KEEP_COLUMN.match(n)})
        if crd_col is None or not any(n.startswith("5F(2)") for n in header.values()):
            meta["note"] = "CRD 또는 Item 5.F 열이 없는 형식"
        else:
            kept = sorted(header)  # 운용사 줄은 이 열 순서의 값 목록으로 저장한다(열 이름은 파일당 한 번만)
            filed_col = next((i for i in kept if header[i] == "Latest ADV Filing Date"), None)
            for row in rows:
                crd = _number(row.get(crd_col))
                if crd is None:
                    continue
                if filed_col is not None:
                    row[filed_col] = _us_date(row.get(filed_col)) or ""
                    if row[filed_col]:
                        max_filing = max(max_filing or row[filed_col], row[filed_col])
                values = [(row.get(i) or "").strip() for i in kept]
                records.append((crd, zlib.compress(json.dumps(values, ensure_ascii=False).encode())))
            meta.update(usable=1, firms=len(records), max_filing_date=max_filing)
            meta["columns"] = json.dumps([header[i] for i in kept], ensure_ascii=False)

    # 파일 기준일: 안의 파일이 만들어진 날과 파일 이름의 날짜 가운데 늦은 쪽(없으면 그 달 말일).
    # 파일 안에 그보다 늦은 ADV 제출일이 있으면 그 날짜로 늦춘다. 기준일을 늦게 잡는 쪽이 안전하다.
    basis = {"파일 안 자료의 작성일": made, "파일 이름": _name_date(f)}
    known = {k: v for k, v in basis.items() if v}
    if known:
        label, file_date = max(known.items(), key=lambda kv: kv[1])
    else:
        label, file_date = "목록의 달 말일", date(f.year, f.month, calendar.monthrange(f.year, f.month)[1])
    if max_filing and max_filing > file_date.isoformat():
        label, file_date = "파일 안 가장 늦은 ADV 제출일", date.fromisoformat(max_filing)
    meta.update(file_date=file_date.isoformat(), date_basis=label)

    with con:  # 한 번에 기록한다. 같은 파일을 다른 실행이 먼저 색인했으면 그 결과를 쓴다.
        cur = con.execute(
            f"INSERT OR IGNORE INTO files (url, {', '.join(fields[1:])}) VALUES (?, {', '.join('?' * (len(fields) - 1))})",
            (f.url, *(meta[k] for k in fields[1:])),
        )
        if cur.rowcount:
            meta["id"] = cur.lastrowid
            con.executemany("INSERT OR REPLACE INTO firms (crd, file, data) VALUES (?, ?, ?)", [(c, meta["id"], d) for c, d in records])
    return meta if meta["id"] else dict(zip(fields, con.execute(f"SELECT {', '.join(fields)} FROM files WHERE url = ?", (f.url,)).fetchone()))


def quarter_ends(ref: date | str, n: int = 8) -> list[date]:
    """ref 이전(당일 포함)의 최근 분기말 n 개를 오래된 순으로."""
    ref = date.fromisoformat(_iso(ref))
    out: list[date] = []
    year, month = ref.year, ((ref.month - 1) // 3 + 1) * 3
    while len(out) < n:
        end = date(year, month, calendar.monthrange(year, month)[1])
        if end <= ref:
            out.append(end)
        month -= 3
        if month < 1:
            year, month = year - 1, 12
    return out[::-1]


def _snapshot_from(crd: int, requested: str, meta: dict, url: str, data: dict | None) -> AdvSnapshot:
    snap = AdvSnapshot(crd=crd, requested_date=requested, file_date=meta["file_date"], source_url=url, fetched_at=meta["fetched_at"])
    snap.notes.append(f"파일 기준일 근거: {meta['date_basis']}")
    if data is None:
        snap.notes.append("이 시점 파일에 해당 CRD 가 없음(당시 SEC 등록 운용사가 아니었을 수 있음)")
        return snap
    yn = {"Y": True, "N": False}
    snap.in_file = True
    snap.columns = data
    snap.name = data.get("Primary Business Name") or data.get("Legal Name")
    snap.adv_filing_date = data.get("Latest ADV Filing Date")
    for attr, col in (
        ("raum_discretionary_usd", "5F(2)(a)"),
        ("raum_non_discretionary_usd", "5F(2)(b)"),
        ("raum_total_usd", "5F(2)(c)"),
        ("accounts_discretionary", "5F(2)(d)"),
        ("accounts_non_discretionary", "5F(2)(e)"),
        ("accounts_total", "5F(2)(f)"),
        ("employees", "5A"),
        ("employees_investment", "5B(1)"),
    ):
        setattr(snap, attr, _number(data.get(col)))
    snap.sma_borrowings = yn.get(data.get("5K(2)", ""))
    snap.sma_derivatives = yn.get(data.get("5K(3)", ""))
    answers = {k: data.get(k) for k in ITEM11_KEYS if k != "11"}
    if all(v in yn for v in answers.values()):
        snap.item11_yes = [k for k, v in answers.items() if v == "Y"]
    else:
        snap.notes.append("이 파일에는 Item 11 답이 모두 들어 있지 않음")
    if snap.raum_total_usd is None:
        snap.notes.append("Item 5.F.(2)(c) 값이 비어 있음")
    return snap


def adv_snapshot(client: SecClient, crd: int, on: date | str | None = None, *, as_of: date | str | None = None) -> AdvSnapshot:
    """기준일(on) 에 공개돼 있던 Form ADV 값: 기준일 이전(당일 포함) 가장 최근 월간 파일에서 읽는다.

    as_of 가 있으면 그 뒤 파일은 쓰지 않는다(기준일이 as_of 보다 늦으면 as_of 로 당긴다).
    """
    today = datetime.now(timezone.utc).date()
    limit = date.fromisoformat(_iso(as_of)) if as_of else today
    requested = date.fromisoformat(_iso(on)) if on else limit
    target = min(requested, limit)
    blank = AdvSnapshot(crd=crd, requested_date=requested.isoformat())
    if target < requested:
        blank.notes.append(f"기준일이 {'as_of' if as_of else '오늘'}({limit.isoformat()}) 뒤라 그 날짜 기준 자료를 씀")
    con = _db(client)
    try:
        skipped = 0
        for f in _reports_for(client, target):
            if skipped >= 4:  # 쓸 수 없는 파일이 이어지면 더 거슬러 올라가지 않는다
                break
            named = _name_date(f)
            if named and named > target:  # 파일 이름의 날짜만으로 기준일 뒤임이 분명하면 받지도 않는다
                skipped += 1
                continue
            try:
                meta = _index_report(client, f, con)
            except SecAccessError as e:
                blank.notes.append(f"{f.year}-{f.month:02d} 파일을 쓸 수 없음: {e}")
                skipped += 1
                continue
            if not meta["usable"] or meta["file_date"] > target.isoformat():
                if not meta["usable"]:
                    blank.notes.append(f"{f.year}-{f.month:02d} 파일 건너뜀: {meta['note']}")
                skipped += 1
                continue
            got = con.execute("SELECT data FROM firms WHERE crd = ? AND file = ?", (crd, meta["id"])).fetchone()
            data = None
            if got:
                values = json.loads(zlib.decompress(got[0]))
                data = {k: v for k, v in zip(json.loads(meta["columns"]), values) if v}
            snap = _snapshot_from(crd, requested.isoformat(), meta, f.url, data)
            snap.notes[:0] = blank.notes
            return snap
    finally:
        con.close()
    blank.notes.append("기준일 이전에 쓸 수 있는 월간 파일을 찾지 못함")
    return blank


def adv_history(
    client: SecClient,
    crd: int,
    dates: list[date | str] | None = None,
    *,
    as_of: date | str | None = None,
    quarters: int = 8,
) -> list[AdvSnapshot]:
    """여러 기준일의 규제 기준 운용자산·계좌 수 등을 오래된 순으로. dates 가 없으면 최근 분기말 quarters 개."""
    if dates is None:
        dates = quarter_ends(_iso(as_of) or datetime.now(timezone.utc).date(), quarters)
    return [adv_snapshot(client, crd, d, as_of=as_of) for d in sorted(_iso(d) for d in dates)]


# ---------------------------------------------------------------------------
# 4. 파생 지표(순수 함수)
# ---------------------------------------------------------------------------
def coverage_13f_ratio(equity_value_usd: float | None, raum_usd: float | None) -> float | None:
    """13F 에 보이는 주식 평가액 ÷ 규제 기준 운용자산. 13F 가 운용사의 얼마를 보여 주는지의 척도.

    두 값의 기준일이 다를 수 있고(13F 는 분기말, RAUM 은 ADV 기준일) 1 을 넘을 수도 있다.
    """
    if equity_value_usd is None or raum_usd is None or raum_usd <= 0 or equity_value_usd < 0:
        return None
    return equity_value_usd / raum_usd


def _raum_of(x) -> float | None:
    return x if isinstance(x, (int, float)) or x is None else getattr(x, "raum_total_usd", None)


def raum_change(earlier, later) -> dict | None:
    """두 시점의 규제 기준 운용자산 변화. 인자는 금액 또는 AdvSnapshot/AdvPart1.

    same_filing 이 True 면 두 시점 값이 같은 ADV 제출분에서 나온 것이라 변화 없음이 '안정'을 뜻하지 않는다.
    """
    a, b = _raum_of(earlier), _raum_of(later)
    if a is None or b is None:
        return None
    filed = [getattr(x, "adv_filing_date", None) or getattr(x, "filing_date", None) for x in (earlier, later)]
    return {
        "earlier_usd": a,
        "later_usd": b,
        "change_usd": b - a,
        "change_pct": (b - a) / a if a > 0 else None,
        "earlier_filing_date": filed[0],
        "later_filing_date": filed[1],
        "same_filing": filed[0] == filed[1] if None not in filed else None,
    }


def diff_owners(before: list[AdvOwner] | None, after: list[AdvOwner] | None) -> dict | None:
    """두 시점 Schedule A(또는 B) 명단의 차이: 새로 들어온 사람, 빠진 사람, 직함·지분 구간 등이 바뀐 사람."""
    if before is None or after is None:
        return None

    def key(o: AdvOwner):
        return ("crd", o.crd) if o.crd is not None else ("name", " ".join(o.name.upper().split()), o.owned_entity)

    old, new = {key(o): o for o in before}, {key(o): o for o in after}
    watched = ("name", "title", "date_acquired", "ownership_code", "control_person", "owned_entity")
    changed = []
    for k in old.keys() & new.keys():
        delta = {f: {"before": getattr(old[k], f), "after": getattr(new[k], f)} for f in watched if getattr(old[k], f) != getattr(new[k], f)}
        if delta:
            changed.append({"name": new[k].name, "changes": delta})
    return {
        "added": [new[k] for k in new.keys() - old.keys()],
        "removed": [old[k] for k in old.keys() - new.keys()],
        "changed": sorted(changed, key=lambda c: c["name"]),
    }
