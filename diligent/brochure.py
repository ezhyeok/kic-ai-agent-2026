"""Form ADV Part 2A(운용사 브로셔)와 Part 2B(핵심 인력 설명서): 변경 사항, 운용 규모, 투자 전략, 핵심 인력과 1년 전 대비 변화.

어디서 읽나
- 지금 공개된 브로셔 목록: IAPD 운용사 상세(brochures: 이름, 제출일). IAPD 화면의 브로셔 링크(files.adviserinfo.sec.gov)는
  브라우저가 아닌 프로그램 요청에 404 를 돌려주므로 쓰지 않는다(화면용 링크로만 남긴다).
- 브로셔 원문(PDF): IAPD 가 매달 공개하는 'Form ADV Part 2 Data Files'(reports.adviserinfo.sec.gov 의 FOIA 자료, 그달 제출된
  모든 브로셔 PDF 와 목록 CSV 를 묶은 ZIP, 달마다 수백 MB~수 GB). ZIP 의 목차와 필요한 파일만 HTTP 범위 요청으로 읽어 캐시한다.
  파일 이름은 '{CRD}_{브로셔 ID}_{판}_{제출일 YYYYMMDD}.pdf'. 그래서 과거 판도 읽을 수 있다(자료는 2025년 1월분부터).
- 시점: as_of 가 없으면 지금 공개된 브로셔, 있으면 그날까지 제출된 판 가운데 가장 늦은 것(point_in_time=True).
  기준일 이전 판을 월간 자료에서 찾지 못하면 값 없이 이유만 남긴다. 이번 달 제출분은 다음 달 초에 월간 자료로 공개된다.

무엇을 읽나(찾지 못하면 비워 두고 parse_notes 에 이유를 남긴다. 추정하지 않는다)
- 표지의 브로셔 날짜, Item 2(Material Changes) 본문, Item 4 의 운용 규모 문장(기준일, 금액, 일임·비일임), Item 8 앞부분.
- Part 2B(Brochure Supplement): 사람별 이름, 직함, 출생 연도, 입사 연도(문장에 분명히 있을 때). Part 2B 는 SEC 제출 의무가
  없어 브로셔에 넣지 않은 운용사가 많다(그때는 운용사에 요청해야 한다).
- 1년 전 판과 비교: 그때의 Part 2B 명단과 견준 추가·제외 인물, Item 8 문구의 유사도(0~1, 단어 순서 기준).
"""

from __future__ import annotations

import csv
import difflib
import io
import json
import re
import threading
import zipfile
from dataclasses import asdict, dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import Callable

from pypdf import PdfReader

from .sec_client import SecAccessError, SecClient

FOIA_META = "https://reports.adviserinfo.sec.gov/reports/foia/reports_metadata.json"
FOIA_FILE = "https://reports.adviserinfo.sec.gov/reports/foia/{section}/{year}/{name}"
IAPD_DETAIL = "https://api.adviserinfo.sec.gov/search/firm/{crd}?hl=true&nrows=12&query=&r=25&wt=json"
IAPD_BROCHURE_LINK = "https://files.adviserinfo.sec.gov/IAPD/Content/Common/crd_iapd_Brochure.aspx?BRCHR_VRSN_ID={vid}"
SECTION = "advBrochures"
BLOCK = 1 << 20  # 범위 요청 단위(1 MiB). 조각마다 캐시한다
MAX_PAGES = 120  # 이보다 긴 PDF 는 앞부분만 읽는다
EXCERPT = 1200  # 근거 data 에 넣는 발췌 길이(글자)
FULL = 8000  # 화면(display)에 넣는 본문 길이
LOOKBACK_MONTHS = 15  # 기준일 이전 판을 찾을 때 거슬러 올라가는 달 수
YEAR_AGO_DAYS = 365

_MONTHS = {m: i for i, m in enumerate(["January", "February", "March", "April", "May", "June", "July", "August", "September",
                                       "October", "November", "December"], 1)}
_DATE = re.compile(r"\b(" + "|".join(_MONTHS) + r")\s+(\d{1,2})\s*,?\s*((?:\d\s*){3}\d)\b")
_MEMBER = re.compile(r"(\d+)_(\d+)_(\d+)_(\d{8})\.pdf", re.I)


# ---------------------------------------------------------------------------
# 자료 모양
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ArchiveFile:
    """월간 브로셔 묶음(ZIP) 하나. 한 달이 두 파일로 나뉘기도 한다(예: '2026 March (1 of 2)')."""

    year: int
    month: int
    name: str
    url: str
    size: int
    uploaded_on: str = ""


@dataclass(frozen=True)
class BrochureFile:
    """묶음 안의 브로셔 PDF 하나."""

    crd: int
    brochure_id: int
    version: int
    filed_date: str  # 제출일(ISO)
    member: str
    archive: ArchiveFile
    name: str = ""  # 목록 CSV 의 브로셔 이름

    @property
    def source_url(self) -> str:
        return f"{self.archive.url}#{self.member}"


@dataclass
class Person:
    name: str
    title: str | None = None
    year_of_birth: int | None = None
    joined_year: int | None = None  # 문장에 '… joined the firm in 2009' 처럼 분명히 있을 때만
    document: str = ""  # 나온 문서(브로셔 이름 또는 파일)
    experience: str = ""  # Item 2(학력·경력) 앞부분(화면용)


@dataclass
class BrochureDoc:
    """브로셔 PDF 하나를 읽은 결과."""

    name: str
    filed_date: str | None
    source_url: str
    fetched_at: str = ""
    public_url: str | None = None
    pages: int = 0
    brochure_date: str | None = None  # 표지 날짜
    material_changes: str | None = None  # Item 2 본문(정리한 전체, 최대 FULL 글자)
    aum: dict | None = None  # {"as_of", "total_usd", "discretionary_usd", "non_discretionary_usd", "sentence"}
    strategy: str | None = None  # Item 8 본문(최대 FULL 글자)
    people: list[Person] = field(default_factory=list)
    has_part2a: bool = False
    has_part2b: bool = False
    part2b_on_request: bool = False  # '설명서(Part 2B)는 요청하면 준다'는 문장이 있음
    notes: list[str] = field(default_factory=list)


@dataclass
class Brochure:
    crd: int
    as_of: str | None
    point_in_time: bool  # 돌려준 판이 기준일(없으면 오늘)에 공개돼 있던 판인지
    firm_name: str | None = None
    documents: list[BrochureDoc] = field(default_factory=list)  # 읽은 브로셔(주 문서가 먼저)
    previous: BrochureDoc | None = None  # 1년 전에 공개돼 있던 판(주 문서와 같은 운용사의 가장 가까운 판)
    personnel_changes: dict | None = None  # {"compared_with", "added", "removed", "unchanged"}
    strategy_similarity: float | None = None  # Item 8 문구 유사도(1년 전 판 대비)
    listed: list[dict] = field(default_factory=list)  # IAPD 에 지금 올라 있는 브로셔 목록(이름, 제출일)
    source_url: str = ""  # 주 문서 원문 위치(월간 묶음 주소#파일 이름)
    fetched_at: str = ""
    parse_notes: list[str] = field(default_factory=list)

    @property
    def main(self) -> BrochureDoc | None:
        return self.documents[0] if self.documents else None

    @property
    def key_personnel(self) -> list[Person]:
        seen, out = set(), []
        for d in self.documents:
            for p in d.people:
                k = name_key(p.name)
                if k not in seen:
                    seen.add(k)
                    out.append(p)
        return out


# ---------------------------------------------------------------------------
# 1. 글 정리·날짜
# ---------------------------------------------------------------------------
def _iso(d) -> str | None:
    if d is None or d == "":
        return None
    if isinstance(d, datetime):
        return d.date().isoformat()
    if isinstance(d, date):
        return d.isoformat()
    return date.fromisoformat(str(d)[:10]).isoformat()


def parse_date(text: str) -> str | None:
    """'March 30, 2026' 또는 PDF 에서 숫자가 갈라진 'December 31, 202 5' → ISO. 없으면 None."""
    m = _DATE.search(text or "")
    if not m:
        return None
    try:
        return date(int(re.sub(r"\s", "", m.group(3))), _MONTHS[m.group(1)], int(m.group(2))).isoformat()
    except ValueError:
        return None


def clean(text: str) -> str:
    """줄바꿈·겹친 빈칸·하이픈 줄바꿈 정리."""
    t = re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", text)
    t = re.sub(r"\s+", " ", t)
    t = re.sub(r"\s+([,.;:)])", r"\1", t)
    t = re.sub(r"([($])\s+", r"\1", t)
    return t.strip()


def excerpt(text: str | None, limit: int = EXCERPT) -> str | None:
    """앞에서 limit 글자 안쪽의 마지막 문장 끝에서 자른다. 잘랐으면 끝에 '…'."""
    if not text:
        return None
    if len(text) <= limit:
        return text
    cut = text[:limit]
    end = max(cut.rfind(". "), cut.rfind("; "))
    return (cut[: end + 1] if end > limit // 2 else cut).rstrip() + " …"


_PAGE_NO = re.compile(r"^\s*(?:page\s+)?(\d{1,3}|[ivxlc]{1,6})(?:\s+of\s+\d{1,3})?\s*$", re.I)
_TOC_LINE = re.compile(r"(\.{4,}|…{2,}|(?:\s\.){3,}|_{4,})")


def pdf_pages(pdf: bytes, max_pages: int = MAX_PAGES) -> tuple[list[str], list[str]]:
    """PDF → 쪽별 글. (쪽 목록, 메모)."""
    notes: list[str] = []
    reader = PdfReader(io.BytesIO(pdf))
    pages = []
    for i, page in enumerate(reader.pages):
        if i >= max_pages:
            notes.append(f"PDF 가 {len(reader.pages)}쪽이라 앞 {max_pages}쪽만 읽음")
            break
        try:
            pages.append(page.extract_text() or "")
        except Exception as e:  # noqa: BLE001  (깨진 쪽이 있어도 나머지는 읽는다)
            pages.append("")
            notes.append(f"{i + 1}쪽 글을 읽지 못함({type(e).__name__})")
    if pages and sum(len(p.strip()) for p in pages) < 200:
        notes.append("PDF 에 글이 거의 없음(스캔한 그림 문서일 수 있음)")
    return pages, notes


def _lines(pages: list[str]) -> list[str]:
    """쪽 번호만 있는 줄을 뺀 줄 목록(쪽 경계는 빈 줄)."""
    out: list[str] = []
    for p in pages:
        for ln in p.splitlines():
            if _PAGE_NO.match(ln):
                continue
            out.append(ln.rstrip())
        out.append("")
    return out


# ---------------------------------------------------------------------------
# 2. Part 2A 항목 찾기
# ---------------------------------------------------------------------------
# 항목 번호 없이 제목만 쓰는 브로셔(예: Dodge & Cox)도 있어 제목 낱말로도 찾는다. 값은 Part 2A 의 공식 항목 제목.
_ITEM_TITLES = {
    2: r"(?:summary\s+of\s+)?material\s+changes",
    3: r"table\s+of\s+contents",
    4: r"advisory\s+business",
    5: r"fees\s+and\s+compensation",
    8: r"methods\s+of\s+analysis[\s,]*(?:investment\s+strateg(?:y|ies)[\s,]*)?(?:and\s+)?(?:risks?\s+of\s+loss)?",
    9: r"disciplinary\s+information",
}
_ITEM_WORDS = {2: r"material", 4: r"advisory", 8: r"method|strateg|analysis"}  # 'Item N' 뒤에 글이 있으면 이 낱말이 있어야 한다


def _is_heading(line: str, item: int) -> bool:
    s = line.strip()
    if not s or _TOC_LINE.search(s) or len(s) > 140:
        return False
    m = re.match(rf"item\s*{item}\b(?!\.\d)\s*[.:–—-]?\s*(.*)$", s, re.I)
    if m:
        rest = m.group(1)
        if re.search(r"\s\d{1,3}\s*$", s) and len(s) >= 12:
            return False  # 목차 줄(끝에 쪽 번호)
        return not rest or not _ITEM_WORDS.get(item) or bool(re.search(_ITEM_WORDS[item], rest, re.I))
    title = _ITEM_TITLES.get(item)
    return bool(title and re.fullmatch(rf"{title}\s*[:.]?", s, re.I))


def _part2b_start(lines: list[str]) -> int:
    """Part 2B(Brochure Supplement)가 시작되는 줄. 없으면 끝."""
    for i, ln in enumerate(lines):
        s = ln.strip()
        if (re.fullmatch(r"(?:form\s+adv\s+part\s+2b\s*[-–:]?\s*)?brochure\s+supplement(?:\s*\(form\s+adv\s+part\s+2b\))?", s, re.I)
                or re.search(r"this\s+brochure\s+supplement\s+provides", s, re.I)):
            return i
    return len(lines)


def section(lines: list[str], item: int, *, stop_items: tuple[int, ...] | None = None) -> str | None:
    """Part 2A 의 Item 번호(또는 제목) 제목 줄부터 다음 항목 제목 앞까지.

    Part 2B(설명서)에도 'Item 2' 가 있어 Part 2B 시작 전까지만 본다. 목차 줄은 건너뛰고, 본문이 40자 이상인 첫 후보를 쓴다
    (없으면 가장 긴 후보).
    """
    lines = lines[: _part2b_start(lines)]
    found = []
    for i, ln in enumerate(lines):
        if not _is_heading(ln, item):
            continue
        j = i + 1
        while j < len(lines) and not _stops(lines[j], item, stop_items):
            j += 1
        head = re.sub(rf"^\s*item\s*{item}\b\s*[.:–—-]?\s*", "", lines[i], flags=re.I)
        title = _ITEM_TITLES.get(item)
        if title:
            head = re.sub(rf"^\s*{title}\s*[:.–—-]?\s*", "", head, flags=re.I)
        found.append(clean("\n".join([head, *lines[i + 1:j]])))
    if not found:
        return None
    return next((b for b in found if len(b) >= 40), max(found, key=len)) or None


def _stops(line: str, item: int, stop_items: tuple[int, ...] | None) -> bool:
    s = line.strip()
    if not s or _TOC_LINE.search(s):
        return False
    m = re.match(r"item\s*(\d{1,2})\b(?!\.\d)", s, re.I)
    if m and int(m.group(1)) != item and len(s) < 140:
        return stop_items is None or int(m.group(1)) in stop_items
    if re.match(r"brochure\s+supplement\b", s, re.I) and len(s) < 60:
        return True
    for n, title in _ITEM_TITLES.items():
        if n != item and (stop_items is None or n in stop_items) and re.fullmatch(rf"{title}\s*[:.]?", s, re.I):
            return True
    return bool(re.fullmatch(r"table\s+of\s*", s, re.I))


_AMOUNT = re.compile(r"\$\s?((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*(billion|million|thousand)?", re.I)
_SCALE = {"billion": 1e9, "million": 1e6, "thousand": 1e3}


def parse_aum(text: str | None) -> dict | None:
    """'As of December 31, 2025, … approximately $11.8 billion … assets under management' 같은 문장 → 기준일과 금액.

    금액 뒤 70자 안에 'non-discretionary'·'discretionary' 가 있으면 그 구분으로, 아니면 합계로 본다. 일임·비일임만 적혀 있으면
    total_usd 는 둘의 합이다. 문장을 찾지 못하면 None.
    """
    if not text:
        return None
    for sent in re.split(r"(?<=[a-z0-9)])\.\s+(?=[A-Z])", text):
        if not re.search(r"\bas of\b", sent, re.I) or "$" not in sent:
            continue
        if not re.search(r"assets under management|managed|under (?:our )?management|regulatory assets", sent, re.I):
            continue
        as_of = parse_date(sent)
        out = {"as_of": as_of, "total_usd": None, "discretionary_usd": None, "non_discretionary_usd": None, "sentence": clean(sent)[:400]}
        amounts = list(_AMOUNT.finditer(sent))
        for k, m in enumerate(amounts):
            value = round(float(m.group(1).replace(",", "")) * _SCALE.get((m.group(2) or "").lower(), 1))
            stop = amounts[k + 1].start() if k + 1 < len(amounts) else len(sent)
            tail = sent[m.end(): min(stop, m.end() + 70)].lower()  # 다음 금액의 설명이 섞이지 않게 다음 금액 앞에서 끊는다
            if re.search(r"non[\s-]*discretionary", tail):
                out["non_discretionary_usd"] = out["non_discretionary_usd"] or value
            elif "discretionary" in tail and not re.search(r"all of which", tail):
                out["discretionary_usd"] = out["discretionary_usd"] or value
            elif out["total_usd"] is None:
                out["total_usd"] = value
        if out["total_usd"] is None and out["discretionary_usd"] is not None and out["non_discretionary_usd"] is not None:
            out["total_usd"] = out["discretionary_usd"] + out["non_discretionary_usd"]
        if any(out[k] is not None for k in ("total_usd", "discretionary_usd", "non_discretionary_usd")) and as_of:
            return out
    return None


# ---------------------------------------------------------------------------
# 3. Part 2B(핵심 인력 설명서)
# ---------------------------------------------------------------------------
_ABOUT = re.compile(r"provides\s+information\s+about\s+(.{3,90}?)\s*,?\s+(?:that|which)\s+supplements", re.I | re.S)
_TITLE_WORDS = re.compile(r"officer|manager|partner|director|president|analyst|member|chair|principal|founder|portfolio|"
                          r"chief|head|strategist|trader|economist|counsel|\bCIO\b|\bCEO\b", re.I)
_YOB = re.compile(r"\((?:YOB|year of birth|born)[:\s]*((?:19|20)\d{2})\)|(?:year of birth|born(?: in)?)[:\s]+((?:19|20)\d{2})", re.I)
_JOINED = re.compile(
    r"(?:join(?:ed|ing)|came to)\s+(?:the\s+(?:firm|adviser|advisor|company)|us|[A-Z][\w&.,' -]{1,60}?)\s+in\s+((?:19|20)\d{2})"
    r"|(?:has been|been)\s+(?:with|at|employed by)\s+(?:the\s+(?:firm|adviser|advisor|company)|[A-Z][\w&.,' -]{1,60}?)\s+since\s+((?:19|20)\d{2})"
    r"|(?:established|founded)\s+the\s+(?:firm|adviser|advisor|company)\s+in\s+((?:19|20)\d{2})", re.S)


def name_key(name: str) -> str:
    """사람 이름 비교용: 대문자, 문장부호·Jr./Sr./III·가운데 이니셜 제거."""
    t = re.sub(r"[^A-Za-z ]", " ", name).upper().split()
    t = [w for w in t if w not in ("JR", "SR", "II", "III", "IV", "CFA", "CPA", "MR", "MS", "DR") and len(w) > 1]
    return " ".join(t)


def parse_supplements(lines: list[str], document: str = "") -> list[Person]:
    """'This brochure supplement provides information about X that supplements …' 를 기준으로 사람을 찾는다."""
    text = "\n".join(lines)
    people: list[Person] = []
    hits = list(_ABOUT.finditer(text))
    for k, m in enumerate(hits):
        name = clean(m.group(1)).strip(" ,.;:")
        if not name or len(name.split()) > 7 or not re.search(r"[A-Z]", name):
            continue
        chunk = text[m.end(): hits[k + 1].start() if k + 1 < len(hits) else len(text)]
        body = _supplement_item2(chunk)
        person = Person(name=name, document=document)
        if body:
            y = _YOB.search(body)
            person.year_of_birth = int(y.group(1) or y.group(2)) if y else None
            person.title = _title_after_name(body, name)
            j = _JOINED.search(clean(body))
            person.joined_year = int(next(g for g in j.groups() if g)) if j else None
            person.experience = excerpt(clean(body), 600) or ""
        if all(name_key(p.name) != name_key(name) for p in people):
            people.append(person)
    return people


def _supplement_item2(chunk: str) -> str | None:
    m = re.search(r"item\s*2\b[^\n]*(?:educational|education|background|business experience)[^\n]*\n", chunk, re.I)
    if not m:
        return None
    end = re.search(r"\n\s*item\s*3\b", chunk[m.end():], re.I)
    return chunk[m.end(): m.end() + end.start()] if end else chunk[m.end(): m.end() + 3000]


def _title_after_name(body: str, name: str) -> str | None:
    """Item 2 첫머리의 '이름 (YOB …)' 줄 바로 다음의 짧은 줄들(최대 3줄, 마침표로 끝나지 않음)이 직함 낱말을 담으면 직함.

    'Chairman and Managing' / 'Member' 처럼 직함이 여러 줄로 나뉜 경우를 잇는다. 문장이 시작되면 멈춘다.
    """
    lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
    last = name_key(name).split()[-1] if name_key(name) else ""
    for i, ln in enumerate(lines[:4]):
        if not (last and last in name_key(ln) and len(ln) < 80):
            continue
        parts = []
        for nxt in lines[i + 1: i + 4]:
            if len(nxt) > 60 or nxt.endswith(".") or re.search(r"\b(?:is|has|was|joined|serves)\b", nxt):
                break
            parts.append(nxt)
        title = clean(" ".join(parts))
        return title if title and _TITLE_WORDS.search(title) else None
    return None


# ---------------------------------------------------------------------------
# 4. 문서 하나 읽기
# ---------------------------------------------------------------------------
def parse_document(pages: list[str], *, name: str = "", filed_date: str | None = None, source_url: str = "",
                   fetched_at: str = "", public_url: str | None = None, notes: list[str] | None = None) -> BrochureDoc:
    lines = _lines(pages)
    doc = BrochureDoc(name=name, filed_date=filed_date, source_url=source_url, fetched_at=fetched_at, public_url=public_url,
                      pages=len(pages), notes=list(notes or []))
    first = "\n".join(pages[:2])
    doc.brochure_date = parse_date(pages[0] if pages else "") or parse_date(first)
    whole = "\n".join(lines)
    doc.has_part2a = bool(re.search(r"material\s+changes|advisory\s+business|form\s+adv\s*,?\s*part\s*2\s*a", whole, re.I))
    doc.material_changes = excerpt(section(lines, 2, stop_items=(3, 4, 5)), FULL)
    item4 = section(lines, 4, stop_items=(5, 6, 7))
    doc.aum = parse_aum(item4) or parse_aum(clean(whole[:60000]))
    doc.strategy = excerpt(section(lines, 8, stop_items=(9, 10)), FULL)
    doc.people = parse_supplements(lines, name)
    doc.has_part2b = bool(doc.people) or bool(re.search(r"^\s*brochure\s+supplement\s*$", whole, re.I | re.M) and
                                               re.search(r"educational\s+background", whole, re.I))
    doc.part2b_on_request = bool(re.search(r"brochure\s+supplement[^.]{0,120}(?:available|provided)\s+(?:upon|on)\s+request", whole, re.I))
    if doc.has_part2a and doc.material_changes is None:
        doc.notes.append("Item 2(Material Changes)를 찾지 못함")
    if doc.has_part2a and doc.aum is None:
        doc.notes.append("Item 4 에서 운용 규모 문장(기준일과 금액)을 찾지 못함")
    if doc.has_part2a and doc.strategy is None:
        doc.notes.append("Item 8(투자 전략·위험)을 찾지 못함")
    if doc.brochure_date is None:
        doc.notes.append("표지에서 브로셔 날짜를 찾지 못함")
    if not doc.people:
        doc.notes.append("Part 2B(Brochure Supplement)의 인물을 찾지 못함" +
                         ("(브로셔에 '요청하면 제공'이라고 적혀 있음)" if doc.part2b_on_request else ""))
    return doc


def strategy_similarity(a: str | None, b: str | None, words: int = 3000) -> float | None:
    """두 Item 8 본문의 단어 순서 유사도(0~1). 어느 한쪽이 없으면 None."""
    if not a or not b:
        return None
    wa = re.findall(r"[a-z0-9]+", a.lower())[:words]
    wb = re.findall(r"[a-z0-9]+", b.lower())[:words]
    if not wa or not wb:
        return None
    return round(difflib.SequenceMatcher(None, wa, wb, autojunk=False).ratio(), 4)


def compare_people(current: list[Person], earlier: list[Person]) -> dict:
    cur = {name_key(p.name): p.name for p in current}
    old = {name_key(p.name): p.name for p in earlier}
    return {"added": [cur[k] for k in cur if k not in old], "removed": [old[k] for k in old if k not in cur],
            "unchanged": [cur[k] for k in cur if k in old]}


# ---------------------------------------------------------------------------
# 5. 월간 브로셔 묶음(ZIP)을 범위 요청으로 읽기
# ---------------------------------------------------------------------------
class RangeFile(io.RawIOBase):
    """원격 파일을 BLOCK 단위 범위 요청으로 읽는 파일 객체(zipfile 이 목차와 파일 하나만 읽게 한다)."""

    def __init__(self, client: SecClient, url: str, size: int, block: int = BLOCK):
        super().__init__()
        self.client, self.url, self.size, self.block = client, url, size, block
        self.pos = 0
        self._blocks: dict[int, bytes] = {}
        self.fetched_at = ""

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.pos

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        self.pos = {io.SEEK_SET: offset, io.SEEK_CUR: self.pos + offset, io.SEEK_END: self.size + offset}[whence]
        return self.pos

    def _get(self, i: int) -> bytes:
        if i not in self._blocks:
            a = i * self.block
            got = self.client.get_range(self.url, a, min(self.size, a + self.block) - 1, total=self.size)
            self._blocks[i] = got.read()
            self.fetched_at = max(self.fetched_at, got.fetched_at)
        return self._blocks[i]

    def read(self, n: int = -1) -> bytes:
        if n is None or n < 0:
            n = self.size - self.pos
        n = max(0, min(n, self.size - self.pos))
        out = bytearray()
        while n > 0:
            i, off = divmod(self.pos, self.block)
            chunk = self._get(i)[off: off + n]
            if not chunk:
                break
            out += chunk
            self.pos += len(chunk)
            n -= len(chunk)
        return bytes(out)

    def readinto(self, b) -> int:
        data = self.read(len(b))
        b[: len(data)] = data
        return len(data)


_MONTH_NAMES = {m.lower(): i for m, i in _MONTHS.items()}


def archive_files(meta: dict) -> list[ArchiveFile]:
    """FOIA 목록(reports_metadata.json)의 'Form ADV Part 2 Data Files' → 월간 묶음 목록(최신 달부터)."""
    out = []
    sec = meta.get(SECTION) or {}
    for year, v in sec.items():
        if not str(year).isdigit():
            continue
        for f in (v or {}).get("files", []):
            m = re.match(r"\s*([A-Za-z]+)", f.get("displayName", ""))
            month = _MONTH_NAMES.get(m.group(1).lower()) if m else None
            if not month or not f.get("fileName"):
                continue
            out.append(ArchiveFile(year=int(year), month=month, name=f["fileName"],
                                   url=FOIA_FILE.format(section=SECTION, year=year, name=f["fileName"]),
                                   size=int(f.get("size") or 0), uploaded_on=f.get("uploadedOn", "")))
    return sorted(out, key=lambda a: (a.year, a.month, a.name), reverse=True)


class Archive:
    """월간 브로셔 묶음을 읽는 도구. ZIP 목차·목록 CSV 는 프로세스 안에서 기억한다(범위 조각은 디스크 캐시)."""

    def __init__(self, client: SecClient):
        self.client = client
        self._zips: dict[str, tuple[zipfile.ZipFile, RangeFile]] = {}
        self._names: dict[str, dict[str, str]] = {}
        self._lock = threading.Lock()

    def files(self, *, refresh: bool = False) -> list[ArchiveFile]:
        fetched = self.client.get(FOIA_META, refresh=refresh)
        return archive_files(fetched.json())

    def files_for(self, year: int, month: int) -> list[ArchiveFile]:
        files = [a for a in self.files() if (a.year, a.month) == (year, month)]
        if not files and not self.client.offline and date(year, month, 1) <= date.today():
            try:  # 목록을 받은 뒤에 새 달 자료가 올라왔을 수 있다
                files = [a for a in self.files(refresh=True) if (a.year, a.month) == (year, month)]
            except Exception:  # noqa: BLE001
                files = []
        return files

    def _zip(self, a: ArchiveFile) -> tuple[zipfile.ZipFile, RangeFile]:
        with self._lock:
            got = self._zips.get(a.url)
            if got is None:
                rf = RangeFile(self.client, a.url, a.size)
                got = self._zips[a.url] = (zipfile.ZipFile(rf), rf)
            return got

    def members(self, a: ArchiveFile, crd: int) -> list[BrochureFile]:
        z, _ = self._zip(a)
        out = []
        for info in z.infolist():
            m = _MEMBER.fullmatch(info.filename.rsplit("/", 1)[-1])
            if m and int(m.group(1)) == crd:
                d = m.group(4)
                out.append(BrochureFile(crd=crd, brochure_id=int(m.group(2)), version=int(m.group(3)),
                                        filed_date=f"{d[:4]}-{d[4:6]}-{d[6:]}", member=info.filename, archive=a))
        return out

    def names(self, files: list[ArchiveFile], crd: int) -> dict[str, str]:
        """그달 목록 CSV 에서 이 운용사 파일의 브로셔 이름(파일 이름 → 브로셔 이름)."""
        key = f"{'|'.join(a.url for a in files)}#{crd}"
        if key in self._names:
            return self._names[key]
        out: dict[str, str] = {}
        for a in files:
            z, _ = self._zip(a)
            for info in z.infolist():
                if not re.search(r"mapping.*\.csv$", info.filename, re.I):
                    continue
                text = z.read(info).decode("utf-8-sig", "replace")
                for row in csv.DictReader(io.StringIO(text)):
                    if str(row.get("CRDNumber", "")).strip() == str(crd):
                        out[(row.get("PDFFileName") or "").strip()] = (row.get("BrochureName") or "").strip()
        self._names[key] = out
        return out

    def read(self, f: BrochureFile) -> tuple[bytes, str]:
        z, rf = self._zip(f.archive)
        data = z.read(f.member)
        return data, rf.fetched_at

    def month_files(self, year: int, month: int, crd: int) -> list[BrochureFile]:
        """그달 제출된 이 운용사의 브로셔 파일(이름은 그달 목록 CSV 에서)."""
        files = self.files_for(year, month)
        found = [m for a in files for m in self.members(a, crd)]
        if found:
            names = self.names(files, crd)
            found = [replace(m, name=names.get(m.member.rsplit("/", 1)[-1], "")) for m in found]
        return sorted(found, key=lambda m: (m.filed_date, m.brochure_id, m.version))


MonthFiles = Callable[[int, int], list]  # (연, 월) → 그달 제출된 이 운용사의 브로셔 파일(BrochureFile 과 같은 모양)


def in_effect(month_files: MonthFiles, on: str, *, months: int = LOOKBACK_MONTHS) -> list:
    """그날까지 제출된 판 가운데 가장 늦게 제출된 날의 파일들(그날 함께 낸 여러 브로셔 포함). 그 달부터 거슬러 찾는다.

    과거 시점에 어떤 브로셔들이 함께 공개돼 있었는지는 알 수 없어(IAPD 는 지금 목록만 준다) 가장 늦은 제출일의 묶음으로 본다.
    """
    d = date.fromisoformat(on)
    y, m = d.year, d.month
    for _ in range(months):
        got = [f for f in month_files(y, m) if f.filed_date <= on]
        if got:
            last = max(f.filed_date for f in got)
            return sorted((f for f in got if f.filed_date == last), key=lambda f: (f.brochure_id, f.version))
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    return []


def _norm_name(s: str) -> str:
    return " ".join(re.sub(r"[^A-Z0-9]+", " ", (s or "").upper()).split())


def match_listed(month_files: MonthFiles, listed: list[dict]) -> tuple[list, list[dict]]:
    """IAPD 에 지금 올라 있는 브로셔를 월간 자료의 파일과 제출일(같은 날이 여럿이면 이름)로 맞춘다. (찾은 파일, 못 찾은 브로셔)."""
    found, missing = [], []
    for b in listed:
        d = b.get("filed_date")
        if not d:
            missing.append(b)
            continue
        same = [f for f in month_files(int(d[:4]), int(d[5:7])) if f.filed_date == d]
        named = [f for f in same if _norm_name(f.name) == _norm_name(b.get("name", ""))] or (same if len(same) == 1 else [])
        if named:
            found.append(max(named, key=lambda f: (f.version, f.brochure_id)))
        else:
            missing.append(b)
    uniq = list({f.member: f for f in found}.values())
    return uniq, missing


# ---------------------------------------------------------------------------
# 6. 운용사의 브로셔(SEC)
# ---------------------------------------------------------------------------
def listed_brochures(client: SecClient, crd: int) -> tuple[list[dict], str | None, bool | None]:
    """IAPD 에 지금 올라 있는 브로셔(이름, 제출일, 화면 링크), 운용사 이름, Part 2 제출 면제 여부."""
    from .nport import get_fresh  # 받은 지 하루가 지난 목록은 다시 받는다(새 브로셔를 놓치지 않게)

    detail = get_fresh(client, IAPD_DETAIL.format(crd=crd)).json()
    hits = (detail.get("hits") or {}).get("hits") or []
    if not hits:
        return [], None, None
    content = json.loads(hits[0]["_source"].get("iacontent") or "{}")
    br = content.get("brochures") or {}
    out = []
    for b in br.get("brochuredetails") or []:
        filed = None
        try:
            filed = datetime.strptime(b.get("dateSubmitted", ""), "%m/%d/%Y").date().isoformat()
        except ValueError:
            pass
        out.append({"name": b.get("brochureName", ""), "filed_date": filed, "version_id": b.get("brochureVersionID"),
                    "public_url": IAPD_BROCHURE_LINK.format(vid=b.get("brochureVersionID")) if b.get("brochureVersionID") else None})
    name = (content.get("basicInformation") or {}).get("firmName")
    exempt = {"Y": True, "N": False}.get(br.get("part2ExemptFlag", ""))
    return out, name, exempt


PARSER_VERSION = 1  # 읽는 규칙을 바꾸면 올린다(디스크에 저장한 읽은 결과를 다시 만든다)


def doc_from_dict(rec: dict) -> BrochureDoc:
    rec = dict(rec)
    rec["people"] = [Person(**p) for p in rec.get("people") or []]
    return BrochureDoc(**rec)


def _read_doc(archive: Archive, f: BrochureFile, public_url: str | None = None) -> BrochureDoc:
    """월간 묶음 속 PDF 하나를 읽는다. 읽은 결과는 data/cache/brochure_docs 에 남겨 다음에는 PDF 를 다시 읽지 않는다."""
    saved = archive.client.cache_dir / "brochure_docs" / str(f.crd) / f"{f.member.rsplit('/', 1)[-1]}.json"
    if saved.exists():
        try:
            rec = json.loads(saved.read_text(encoding="utf-8"))
            if rec.get("parser") == PARSER_VERSION and rec.get("source_url") == f.source_url:
                doc = doc_from_dict(rec["doc"])
                doc.public_url = public_url or doc.public_url
                return doc
        except (ValueError, KeyError, TypeError):
            pass
    pdf, fetched_at = archive.read(f)
    if not pdf.startswith(b"%PDF"):
        return BrochureDoc(name=f.name or f.member, filed_date=f.filed_date, source_url=f.source_url, fetched_at=fetched_at,
                           public_url=public_url, notes=["받은 파일이 PDF 가 아님"])
    pages, notes = pdf_pages(pdf)
    doc = parse_document(pages, name=f.name or f.member, filed_date=f.filed_date, source_url=f.source_url, fetched_at=fetched_at,
                         public_url=public_url, notes=notes)
    saved.parent.mkdir(parents=True, exist_ok=True)
    saved.write_text(json.dumps({"parser": PARSER_VERSION, "source_url": f.source_url, "doc": asdict(doc)}, ensure_ascii=False),
                     encoding="utf-8")
    return doc


def compose(crd: int, as_of: str | None, listed: list[dict], firm_name: str | None, month_files: MonthFiles,
            read: Callable[[object, str | None], BrochureDoc], *, today: str | None = None, compare_year_ago: bool = True) -> Brochure:
    """브로셔 결과를 만든다(데이터 소스와 무관한 규칙).

    listed: 지금 IAPD 에 올라 있는 브로셔(이름, 제출일, 화면 링크). month_files(연, 월): 그달 제출된 이 운용사의 브로셔 파일.
    read(파일, 화면 링크): 문서 하나를 읽는다.
    - 기준일(as_of, 없으면 오늘)에 IAPD 의 지금 목록이 모두 공개돼 있었으면 그 목록의 파일을 읽는다.
    - 아니면(과거 시점) 기준일까지 제출된 가장 늦은 판을 월간 자료에서 찾는다.
    - 1년 전에 공개돼 있던 판과 Part 2B 인물·Item 8 문구를 비교한다.
    """
    today = today or date.today().isoformat()
    on = as_of or today
    out = Brochure(crd=crd, as_of=as_of, point_in_time=False, firm_name=firm_name,
                   listed=[{k: b.get(k) for k in ("name", "filed_date")} for b in listed])
    dated = [b for b in listed if b.get("filed_date")]
    current = [b for b in dated if b["filed_date"] <= on]
    files: list = []
    if dated and len(current) == len(dated):
        files, missing = match_listed(month_files, current)
        if missing:
            names = ", ".join(f"{b.get('name') or '이름 없음'}({b.get('filed_date') or '제출일 없음'})" for b in missing)
            out.parse_notes.append(f"IAPD 에 올라 있는 브로셔 가운데 월간 자료에서 찾지 못한 것: {names}"
                                   + (" — 이번 달 제출분은 다음 달 초에 공개됨" if any((b.get('filed_date') or '')[:7] == today[:7] for b in missing) else ""))
    elif as_of and current != dated:
        out.parse_notes.append(f"지금 IAPD 에 올라 있는 브로셔 가운데 기준일({as_of}) 뒤에 제출된 것은 쓰지 않고, 그때 공개돼 있던 판을 월간 자료에서 찾음")
    if not files:
        files = in_effect(month_files, on)
        if files and dated and not as_of:
            out.parse_notes.append(f"지금 목록의 브로셔를 찾지 못해 월간 자료에서 가장 최근 판({files[0].filed_date} 제출)을 읽음")
    if not files:
        out.parse_notes.append(f"{on} 까지 제출된 브로셔를 IAPD 월간 브로셔 자료(2025년 1월분부터, 최근 {LOOKBACK_MONTHS}개월 안)에서 찾지 못함")
        return out
    links = {b["filed_date"]: b.get("public_url") for b in dated}
    docs = [read(f, links.get(f.filed_date)) for f in files[:3]]
    if len(files) > 3:
        out.parse_notes.append(f"함께 공개된 브로셔 {len(files)}건 가운데 앞 3건만 읽음")
    docs.sort(key=lambda d: (not d.has_part2a, d.name))
    out.documents = docs
    out.point_in_time = True
    out.source_url = docs[0].source_url
    out.fetched_at = max((d.fetched_at for d in docs), default="")
    if compare_year_ago:
        ref = min(f.filed_date for f in files)
        earlier_on = (date.fromisoformat(ref) - timedelta(days=YEAR_AGO_DAYS)).isoformat()
        earlier = in_effect(month_files, earlier_on)
        if earlier:
            olds = sorted((read(f, None) for f in earlier[:3]), key=lambda d: (not d.has_part2a, d.name))
            prev = olds[0]  # Part 2A 문서를 비교 기준으로(따로 낸 Part 2B 문서의 인물은 합친다)
            for extra in olds[1:]:
                prev.people += [p for p in extra.people if all(name_key(p.name) != name_key(q.name) for q in prev.people)]
            out.previous = prev
            cur_people = out.key_personnel
            if cur_people and prev.people:
                out.personnel_changes = {"compared_with": prev.filed_date, **compare_people(cur_people, prev.people)}
            elif cur_people or prev.people:
                out.parse_notes.append("한쪽 판에만 Part 2B 인물이 있어 핵심 인력 변화를 비교하지 않음")
            out.strategy_similarity = strategy_similarity(docs[0].strategy, prev.strategy)
        else:
            out.parse_notes.append(f"1년 전({earlier_on}) 공개돼 있던 판을 월간 자료에서 찾지 못해 비교하지 않음")
    return out


def get_brochure(client: SecClient, crd: int, as_of: date | str | None = None, *, compare_year_ago: bool = True) -> Brochure:
    """운용사(CRD)의 Form ADV Part 2A·2B 를 읽는다. 규칙은 모듈 설명과 compose 참고."""
    as_of_s = _iso(as_of)
    try:
        listed, name, exempt = listed_brochures(client, crd)
    except SecAccessError as e:
        listed, name, exempt = [], None, None
        note = f"IAPD 운용사 정보를 받지 못함: {e}"
    else:
        note = None
    archive = Archive(client)
    memo: dict[tuple[int, int], list[BrochureFile]] = {}

    def month_files(year: int, month: int) -> list[BrochureFile]:
        if (year, month) not in memo:
            memo[(year, month)] = archive.month_files(year, month, crd)
        return memo[(year, month)]

    out = compose(crd, as_of_s, listed, name, month_files, lambda f, link: _read_doc(archive, f, link),
                  compare_year_ago=compare_year_ago)
    if note:
        out.parse_notes.insert(0, note)
    if exempt:
        out.parse_notes.insert(0, "IAPD 에 Part 2 브로셔 제출 면제로 표시된 운용사")
    return out


def brochure_to_dict(b: Brochure) -> dict:
    """저장·화면용 dict(사람·문서 포함)."""
    return asdict(b)


IAPD_FIRM_PAGE = "https://adviserinfo.sec.gov/firm/summary/{crd}"


def _people_brief(people: list[Person]) -> list[dict]:
    return [{"name": p.name, "title": p.title, "year_of_birth": p.year_of_birth, "joined_year": p.joined_year} for p in people]


def _aum_brief(aum: dict | None) -> dict | None:
    return {k: aum.get(k) for k in ("as_of", "total_usd", "discretionary_usd", "non_discretionary_usd")} if aum else None


def facts(b: Brochure | None, crd: int, as_of: str | None = None) -> tuple[dict, dict]:
    """브로셔 결과 → (근거 data, 화면 display). data 는 에이전트가 보고 수치 대조에 쓰인다. 긴 본문은 display 로 보낸다."""
    if b is None or not b.documents:
        notes = list(b.parse_notes) if b else ["이 데이터 소스에는 이 운용사의 브로셔 자료가 없음"]
        data = {"crd": crd, "firm_name": b.firm_name if b else None, "as_of": as_of, "point_in_time": False, "brochure_date": None,
                "filed_date": None, "brochure_name": None, "material_changes": None, "aum": None, "part2b_included": None,
                "part2b_on_request": None, "key_personnel": [], "key_personnel_count": None, "previous": None, "personnel_changes": None,
                "key_person_departures": None, "strategy_similarity": None, "documents": [], "notes": notes}
        return data, {"listed": list(b.listed) if b else [], "documents": [], "people": [], "previous": None}
    main = b.main
    people = b.key_personnel
    notes = list(b.parse_notes) + [f"{d.name or '브로셔'}: {n}" for d in b.documents for n in d.notes]
    if not any(d.has_part2b for d in b.documents):
        notes.append("공개 브로셔에 Part 2B(핵심 인력 설명서)가 없음. Part 2B 는 SEC 제출 의무가 없어 핵심 인력은 운용사에 요청해야 함")
    changes = None
    if b.personnel_changes:
        changes = {k: b.personnel_changes.get(k) for k in ("compared_with", "added", "removed")}
        if changes["removed"]:
            notes.append("1년 전 Part 2B 에 있던 인물이 지금 판에 없음: 퇴사인지 역할 변경인지 운용사 확인 필요")
    prev = b.previous
    data = {
        "crd": crd,
        "firm_name": b.firm_name,
        "as_of": b.as_of,
        "point_in_time": b.point_in_time,
        "brochure_date": main.brochure_date,
        "filed_date": main.filed_date,
        "brochure_name": main.name,
        "material_changes": excerpt(main.material_changes),
        "aum": _aum_brief(main.aum),
        "part2b_included": any(d.has_part2b for d in b.documents),
        "part2b_on_request": any(d.part2b_on_request for d in b.documents),
        "key_personnel": _people_brief(people),
        "key_personnel_count": len(people),  # 'Part 2B 핵심 인력 2명'처럼 문장에 쓰는 인원 수(수치 대조용)
        "previous": {"filed_date": prev.filed_date, "brochure_date": prev.brochure_date, "aum": _aum_brief(prev.aum),
                     "key_personnel": [p.name for p in prev.people], "key_personnel_count": len(prev.people)} if prev else None,
        "personnel_changes": changes,
        "key_person_departures": len(changes["removed"]) if changes else None,
        "strategy_similarity": b.strategy_similarity,
        "documents": [{"name": d.name, "filed_date": d.filed_date, "brochure_date": d.brochure_date, "part2a": d.has_part2a,
                       "part2b": d.has_part2b} for d in b.documents],
        "notes": notes,
    }

    def doc_view(d: BrochureDoc) -> dict:
        return {"name": d.name, "filed_date": d.filed_date, "brochure_date": d.brochure_date, "pages": d.pages,
                "source_url": d.source_url, "public_url": d.public_url, "fetched_at": d.fetched_at, "notes": list(d.notes)}

    display = {
        "material_changes_full": main.material_changes,
        "strategy_excerpt": excerpt(main.strategy, 3000),
        "aum_sentence": (main.aum or {}).get("sentence"),
        "people": [asdict(p) for p in people],
        "documents": [doc_view(d) for d in b.documents],
        "previous": {**doc_view(prev), "material_changes": prev.material_changes, "strategy_excerpt": excerpt(prev.strategy, 3000),
                     "aum_sentence": (prev.aum or {}).get("sentence"), "people": [asdict(p) for p in prev.people]} if prev else None,
        "listed": list(b.listed),
    }
    return data, display


def evidence_url(b: Brochure | None, crd: int) -> str:
    """사람이 열어 볼 주소: 지금 IAPD 에 올라 있는 판이면 IAPD 브로셔 화면, 아니면 IAPD 운용사 화면(원문 위치는 display 에 있다)."""
    main = b.main if b else None
    return (main.public_url if main and main.public_url else None) or IAPD_FIRM_PAGE.format(crd=crd)


def from_records(crd: int, as_of: date | str | None, firm: dict, *, base_url: str, fetched_at: str = "", today: str | None = None,
                 compare_year_ago: bool = True) -> Brochure:
    """미리 뽑아 둔 글(쪽 목록)로 만든 브로셔(가상 데이터·저장해 둔 표본용). 규칙은 SEC 경로와 같다(compose).

    firm: {"name", "listed": [{"name", "filed_date"}], "files": [{"filed_date", "name", "brochure_id", "version", "pages": [...]}]}
    """
    records = list(firm.get("files") or [])
    by_member: dict[str, dict] = {}
    files: list[BrochureFile] = []
    for r in records:
        d = r["filed_date"]
        member = f"{crd}_{r.get('brochure_id', 0)}_{r.get('version', 1)}_{d.replace('-', '')}.pdf"
        arch = ArchiveFile(year=int(d[:4]), month=int(d[5:7]), name="records", url=base_url, size=0)
        files.append(BrochureFile(crd=crd, brochure_id=int(r.get("brochure_id", 0)), version=int(r.get("version", 1)), filed_date=d,
                                  member=member, archive=arch, name=r.get("name", "")))
        by_member[member] = r

    def month_files(year: int, month: int) -> list[BrochureFile]:
        return sorted((f for f in files if (int(f.filed_date[:4]), int(f.filed_date[5:7])) == (year, month)),
                      key=lambda f: (f.filed_date, f.brochure_id, f.version))

    def read(f: BrochureFile, link: str | None) -> BrochureDoc:
        r = by_member[f.member]
        return parse_document(list(r.get("pages") or []), name=f.name or f.member, filed_date=f.filed_date, source_url=f.source_url,
                              fetched_at=fetched_at, public_url=link)

    return compose(crd, _iso(as_of), list(firm.get("listed") or []), firm.get("name"), month_files, read, today=today,
                   compare_year_ago=compare_year_ago)
