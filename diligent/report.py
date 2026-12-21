"""점검 결과 내보내기: 저장된 실행 문서(runs/<id>.json) → 점검 메모(Word .docx), 표(Excel .xlsx).

담당자가 바로 돌려 보고 고쳐 쓸 수 있는 문서를 만든다. 두 파일은 같은 '보기'(build_view)에서 그리므로 내용이 같다.
- 사람이 읽는 말은 diligent/labels.py(화면 labels.js·rich.js plain() 의 이식본) 한 곳에서 가져온다. 코드값·내부 필드
  이름은 내보내지 않고, 예전 실행의 에이전트 글은 화면과 같은 규칙(plain)으로 고친다.
- 지표 이름·값·기준 표기는 실행 결과에 적힌 것(metric_label, value_text, criterion_text)을 먼저 쓰고, 그것이 없던 예전
  실행은 서버 정의(analytics.METRIC_SPECS, check_wording)로 같은 표기를 만든다.
- 필드가 없는 예전 실행, 끝나지 않은 실행(요약 보고서 없음)도 깨지지 않는다.

글꼴: 문서 전체를 한 가족 '맑은 고딕'으로 쓴다. 받는 사람(기관 담당자)의 Windows·Office 에 기본으로 들어 있어 따로 설치하거나
문서에 넣지 않아도 같은 모양으로 열린다(글꼴을 문서에 넣으면 파일이 커지고, 맑은 고딕은 라이선스상 넣어 배포할 수 없다).
Word 글꼴 표에는 영문 이름(Malgun Gothic)을 함께 적어 영문판 Office 에서도 찾게 했다. 맑은 고딕이 없는 환경(리눅스 서버의
LibreOffice 변환 등)에서는 화면 글꼴인 Pretendard(SIL OFL)로 바꿔 그리도록 글꼴 설정(fontconfig 별칭)을 두는 것을 권한다.
"""

from __future__ import annotations

import io
import math
import re
from datetime import date, datetime, timezone
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_TAB_ALIGNMENT
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor
from lxml import etree
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from . import labels as L
from .analytics import METRIC_SPECS, check_wording
from .composition import month_span

KST = ZoneInfo("Asia/Seoul")
DASH = "—"
EXAMPLES = Path(__file__).resolve().parent.parent / "examples"  # 시연용 가상 선정 논리(실제 선정 사유 아님)

MEDIA_TYPES = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
FILE_PREFIX = {"docx": ("점검메모", "memo"), "xlsx": ("점검표", "table")}

# 보유내역으로 추정하는 지표(분기 중 매매가 빠진다는 한계를 적을 때 쓴다)
_HOLDINGS_METRICS = {"turnover_ttm", "annualized_turnover", "quarterly_turnover", "net_flow_ratio", "held_4q_share",
                     "held_8q_share", "holding_age_quarters"}


# ---------------------------------------------------------------- 작은 도우미
def _list(v) -> list:
    return v if isinstance(v, list) else []


def _dict(v) -> dict:
    return v if isinstance(v, dict) else {}


def _isnum(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _grounding_kpi(g: dict | None) -> tuple[str, str]:
    """1쪽 숫자 칸의 수치 대조: (값, 설명). 화면(grounding.js 의 GroundingStat)처럼 비율과 말로 적고 분수(35/35)는 쓰지 않는다:
    ("100%", "숫자 35개 모두 출처 확인"), ("94%", "숫자 35개 중 33개 출처 확인")."""
    if not g:
        return DASH, "수치 대조 기록 없음"
    checked, matched = int(g.get("checked") or 0), int(g.get("matched") or 0)
    if not checked:
        return DASH, "요약 보고서에 대조할 숫자 없음"
    share = f"{matched * 100 // checked}%"
    if matched == checked:
        return share, f"숫자 {L.num(checked)}개 모두 출처 확인"
    return share, f"숫자 {L.num(checked)}개 중 {L.num(matched)}개 출처 확인"


def _by(items, key: str) -> dict:
    return {x[key]: x for x in _list(items) if isinstance(x, dict) and x.get(key) is not None}


def _local(iso) -> datetime | None:
    """ISO 시각 → 한국 시각(시간대 없는 값은 UTC 로 본다)."""
    if not iso:
        return None
    try:
        d = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(KST)


def _hm(d: datetime | None) -> str:
    return d.strftime("%Y-%m-%d %H:%M") if d else ""


def _day(iso) -> date | None:
    try:
        return date.fromisoformat(str(iso)[:10]) if iso else None
    except ValueError:
        return None


def _norm(s) -> str:
    return re.sub(r"\s+", "", str(s or ""))


@lru_cache(maxsize=1)
def _sample_theses() -> frozenset:
    if not EXAMPLES.is_dir():
        return frozenset()
    return frozenset(_norm(p.read_text(encoding="utf-8")) for p in EXAMPLES.glob("*.txt")
                     if not p.name.lower().startswith("readme"))


def _josa_tail() -> str:
    return r"(?:(으로|이라|이다|을|를|이|가|은|는|와|과|로|라|다)(?=[\s,.)!?·:;'\"」]|$))?"


_REF_GROUP = re.compile(r"\s*\(\s*([EA]\d{1,3}(?:\s*[,·]\s*[EA]\d{1,3})*)\s*\)", re.A)
_BARE_A = re.compile(r"(?<![A-Za-z0-9])(A\d{1,3})(?![A-Za-z0-9])" + _josa_tail(), re.A)
_ALL_REFS = re.compile(r"\s*\((?:[ESA]\d{1,3})(?:\s*,\s*[ESA]\d{1,3})*\)", re.A)
_SIGNAL_PREFIX = re.compile(r"^\s*S\d+(?:\s*,\s*S\d+)*\s*:\s*", re.A)


def _clean(text) -> str:
    """에이전트·코드가 쓴 글을 문서용으로: 화면과 같은 plain() 규칙 + 문서에 남으면 안 되는 원자료 표기를 뺀다."""
    s = L.plain(text)
    s = re.sub(r"\s*\(\s*(?:null|undefined|NaN)\s*\)", "", s, flags=re.A)
    s = re.sub(r"\b(?:null|undefined|NaN)\b", "값 없음", s, flags=re.A)
    s = re.sub(r"`([^`]+)`", r"\1", s)
    return s.strip()


class _Refs:
    """문장 속 가정 번호(A3)를 가정 이름으로 바꾼다(화면 rich.js inline() 과 같은 규칙).
    '회전율 20% 이하(A3)'처럼 이름 바로 뒤에 붙은 번호는 겹치므로 빼고, 홀로 나온 번호는 ‘가정 이름’으로 쓴다.
    근거 번호(E7)와 신호 번호(S2)는 문서의 근거 목록·신호 번호와 짝지어 읽도록 그대로 둔다."""

    def __init__(self, labels: dict[str, str]):
        self.labels = labels

    def _name(self, aid: str) -> str:
        return self.labels.get(aid, "")

    def prose(self, text) -> str:
        s = _clean(text)
        if not s:
            return ""
        out, last = [], 0
        for m in _REF_GROUP.finditer(s):
            ids = re.split(r"\s*[,·]\s*", m.group(1))
            before = s[last:m.start()]
            out.append(before)
            if all(i.startswith("E") for i in ids):
                out.append(m.group(0))
            else:
                name = self._name(ids[0]).rstrip("…") if len(ids) == 1 else ""
                if not (name and before.rstrip().endswith(name)):
                    out.append(m.group(0))
            last = m.end()
        out.append(s[last:])
        s = "".join(out)

        def bare(m: re.Match) -> str:
            label = self._name(m.group(1))
            if not label:
                return m.group(0)
            return f"‘{label}’{L.josa(label, m.group(2))}"

        return _BARE_A.sub(bare, s)

    def sending(self, text) -> str:
        """운용사에 보내는 글(추가 질의): 내부 번호를 모두 빼거나 이름으로 바꾼다(화면 questions.js forSending)."""
        s = _ALL_REFS.sub("", _clean(text))
        s = _SIGNAL_PREFIX.sub("", s)
        s = _BARE_A.sub(lambda m: (f"‘{self._name(m.group(1))}’{L.josa(self._name(m.group(1)), m.group(2))}"
                                   if self._name(m.group(1)) else m.group(0)), s)
        return re.sub(r"[ \t]+", " ", s).strip()


def _rule_check(overall: dict) -> str | None:
    """권고 기준표(diligent/guardrails.py)와 견준 한 줄. 서버가 rule_recommendation 을 붙인 실행만(예전 실행은 None)."""
    rule = overall.get("rule_recommendation")
    if not rule:
        return None
    if rule == overall.get("recommendation"):
        return "권고 기준표와 같은 권고"
    label = L.label_of(L.RECOMMENDATION, rule, "memo") or rule
    reason = " ".join(str(overall.get("rule_deviation_reason") or "").split())
    return f"권고 기준표로는 {label}. 다르게 권고한 이유: {reason}" if reason else f"권고 기준표로는 {label}"


def _split_lead(summary: str) -> tuple[str, str]:
    """한 줄 결론이 없는 예전 실행: 요약의 첫 문장을 결론 자리에 올린다(화면 run.js splitLead)."""
    text = (summary or "").strip()
    m = re.match(r"^(.{12,96}?[가-힣)\]'\"’”][.!?])\s+(?=\S)", text, re.S)
    if m and "\n" not in m.group(1):
        return m.group(1), text[m.end():]
    return "", text


# ---------------------------------------------------------------- 근거 자료
_LEGACY_TITLE_TYPES = (("분해한 가정", "assumptions"), ("확정한 가정", "assumptions"), ("분기 목록", "quarter_list"),
                       ("가정 수치 점검", "checks"), ("분기 추이", "trend"), ("종목 상세", "position"), ("분기 비교", "compare"))


def evidence_type(e: dict) -> str:
    """근거 종류. 서버가 type 을 준 실행은 그대로(화면이 아직 모르는 새 종류는 일반 근거로), 예전 실행은 출처 구분·데이터
    모양·제목으로 추정한다."""
    if e.get("type"):
        return e["type"] if e["type"] in L.EVIDENCE_TYPES else "other"
    by_kind = {"search": "manager_search", "adviser": "adviser", "filing": "filing"}.get(e.get("kind"))
    if by_kind:
        return by_kind
    d = _dict(e.get("data"))
    rows = d.get("rows")
    if isinstance(d.get("assumptions"), list):
        return "assumptions"
    if d.get("edgar_entities") or d.get("iapd_firms"):
        return "manager_search"
    if isinstance(d.get("quarters"), list):
        return "quarter_list"
    if isinstance(d.get("checks"), list):
        return "checks"
    if isinstance(rows, list) and rows and isinstance(rows[0], dict) and "net_flow_ratio" in rows[0]:
        return "trend"
    if "price_effect_usd" in d and "period_old" in d and "cusip" not in d:
        return "compare"
    if "cusip" in d and "weight_new" in d:
        return "position"
    title = e.get("title") or ""
    return next((t for needle, t in _LEGACY_TITLE_TYPES if needle in title), "other")


def _periods(e: dict, by_id: dict) -> tuple[str, str] | None:
    d = _dict(e.get("data"))
    if d.get("period_old") and d.get("period_new"):
        return d["period_old"], d["period_new"]
    for eid in _list(e.get("derived_from")):
        p = _dict(_dict(by_id.get(eid)).get("data"))
        if p.get("period_old") and p.get("period_new") and "price_effect_usd" in p:
            return p["period_old"], p["period_new"]
    found = re.findall(r"\d{4}-\d{2}-\d{2}", e.get("title") or "")
    return (found[0], found[1]) if len(found) >= 2 else None


def evidence_title(e: dict, kind: str, by_id: dict, manager: str, mode: str = "manager") -> str:
    """사람이 읽는 근거 제목(화면 evidence.js evidenceTitle 과 같은 규칙에 제출일 등을 덧붙임). 펀드 모드는 N-PORT 로 부른다."""
    d = _dict(e.get("data"))
    raw = _clean(e.get("title"))
    rng = _periods(e, by_id)
    rng_text = L.quarter_range(*rng) if rng else ""
    if kind == "assumptions":
        n = len(_list(d.get("assumptions")))
        base = raw if raw and "가정" in raw else "선정 논리에서 나눈 가정"
        return f"{base} {n}개" if n else base
    account = d.get("source_kind") == "account_file"  # 올린 계좌 보유내역 파일에서 온 근거: 파일 이름과 행 범위를 제목에 적는다
    if kind == "manager_search" and account:
        return f"점검 대상 계좌: {_dict(d.get('account')).get('name') or '이름 없는 계좌'}"
    if kind == "quarter_list" and account:
        return "계좌 보유내역 기준일(올린 파일" + (f" {d['file_name']}" if d.get("file_name") else "") + ")"
    if kind == "filing" and account:
        base = f"{L.quarter(d['period'])} 계좌 보유내역" if d.get("period") else "계좌 보유내역"
        where = ", ".join(str(x) for x in (d.get("file_name"), d.get("file_rows")) if x)
        return f"{base}(올린 파일 {where})" if where else f"{base}(올린 파일)"
    if kind == "manager_search":
        m = re.search(r":\s*(.+)$", e.get("title") or "")
        name = (m.group(1) if m else manager) or ""
        return f"‘{name.strip()}’ 운용사 검색 결과" if name.strip() else "운용사 검색 결과"
    if kind == "quarter_list":
        return "N-PORT 공개 공시 이력" if mode == "fund" else "13F 제출 이력"
    if kind == "filing":
        if mode == "fund" or str(d.get("form") or "").upper().startswith("NPORT"):
            base = f"{L.period_label(d['period'])} N-PORT 보유내역" if d.get("period") else (raw or "N-PORT 보유내역")
        else:
            base = f"{L.quarter(d['period'])} 13F 보유내역" if d.get("period") else (raw or "13F 보유내역")
        return f"{base} ({d['filing_date']} 제출)" if d.get("filing_date") else base
    if kind == "compare":
        return f"{rng_text} 분기 비교" if rng_text else "분기 비교"
    if kind == "checks":
        return f"가정 수치 점검 · {rng_text}" if rng_text else "가정 수치 점검"
    if kind == "position":
        name = L.issuer_name(d.get("issuer")) or "종목"
        return f"{name} 종목 상세 · {rng_text}" if rng_text else f"{name} 종목 상세"
    if kind == "trend":
        rows = [r for r in _list(d.get("rows")) if isinstance(r, dict)]
        if rows and rows[0].get("period") and rows[-1].get("period"):
            return f"최근 {len(rows)}개 분기 추이({L.quarter(rows[0]['period'])}~{L.quarter(rows[-1]['period'])})"
        return raw or "분기 추이"
    if kind == "adviser":
        name = L.issuer_name(d.get("name"))
        return f"{name} 투자자문사 등록 정보(IAPD)" if name else "투자자문사 등록 정보(IAPD)"
    if kind == "adv":
        name = L.issuer_name(d.get("name"))
        base = f"{name} Form ADV 등록 사항" if name else "Form ADV 등록 사항"
        return f"{base} ({d['adv_filing_date']} 제출분)" if d.get("adv_filing_date") else base
    return raw or "근거 자료"


def _mode(r: dict) -> str:
    """실행 방식: 'fund'(펀드 모드: 등록 펀드·ETF 한 개, N-PORT 기준), 'account'(위탁 계좌 한 개, 담당자가 올린 계좌 보유내역 파일
    기준. 13F 를 읽지 않았다), 그 밖에는 'manager'(위탁운용사, 13F 기준). 화면 model.js 의 mode 와 같다."""
    if (_dict(r.get("input")).get("mode") or _dict(r.get("focus")).get("mode")) == "fund":
        return "fund"
    inp = _dict(r.get("input"))
    if _dict(r.get("source")).get("kind") == "account_file" or inp.get("source_kind") == "account_file" or inp.get("holdings_file"):
        return "account"
    return "manager"


def _account_view(r: dict) -> dict:
    """계좌 파일 점검의 파일 요약: 계좌 이름, 파일 이름, 기준일·행 수, 예시 파일 여부, 담당자가 고른 등록 운용사(없으면 '')."""
    inp = _dict(r.get("input"))
    f = _dict(inp.get("holdings_file"))
    label = str(f.get("label") or _dict(r.get("focus")).get("name") or "").strip()
    periods = [p for p in _list(f.get("periods")) if isinstance(p, dict) and p.get("period")]
    typed = str(inp.get("manager") or "").strip()
    crd = _dict(inp.get("manager_hint")).get("crd")
    return {"label": label or "이름 없는 계좌", "file_name": str(f.get("name") or "").strip(), "rows": f.get("rows"),
            "periods": len(periods), "sample": bool(f.get("sample")), "sha256": str(f.get("sha256") or ""),
            "manager": typed if crd and typed and typed != label else "", "crd": crd if crd and typed and typed != label else None}


def _evidence_rows(r: dict, manager: str) -> list[dict]:
    mode = _mode(r)
    items = [e for e in _list(r.get("evidence")) if isinstance(e, dict) and e.get("id")]
    by_id = {e["id"]: e for e in items}
    out = []
    for e in items:
        kind = evidence_type(e)
        url = str(e.get("url") or "")
        derived = [x for x in _list(e.get("derived_from")) if isinstance(x, str)]
        if _dict(e.get("data")).get("source_kind") == "account_file":  # 올린 계좌 보유내역 파일에서 읽은 근거(SEC 공시가 아니다)
            source, link = L.ACCOUNT_SOURCE, None
        elif mode == "account" and derived and kind in L.ACCOUNT_WORDING["EVIDENCE_TYPES"]:
            source, link = L.ACCOUNT_WORDING["EVIDENCE_TYPES"][kind]["source"], None
        elif url.startswith("fixture://"):
            source, link = "개발용 가상 데이터", None
        elif url.startswith(("http://", "https://")):
            source, link = (L.wording("EVIDENCE_TYPES", kind, mode) or L.EVIDENCE_TYPES[kind])["source"] or "공개 공시", url
        elif derived:
            source, link = "코드 계산", None
        elif kind == "assumptions" and "확정" in (e.get("title") or ""):
            source, link = "담당자 확정", None
        else:
            source, link = L.EVIDENCE_TYPES[kind]["source"] or "코드 계산", None
        fetched = _local(e.get("fetched_at"))
        out.append({"id": e["id"], "kind": (L.wording("EVIDENCE_TYPES", kind, mode) or L.EVIDENCE_TYPES[kind])["label"],
                    "type": kind, "title": evidence_title(e, kind, by_id, manager, mode), "source": source, "url": link,
                    "fetched": fetched, "fetched_text": _hm(fetched), "derived_from": derived})
    return out


# ---------------------------------------------------------------- 가정·신호·질의
def _assumption_label(a: dict) -> str:
    """가정의 짧은 이름: 서버가 label 을 주면 그대로, 없으면 지표 이름이나 문장 앞부분(화면 model.js 와 같다)."""
    if a.get("label"):
        return _clean(a["label"])
    m = L.METRICS.get(a.get("metric"))
    if a.get("metric") and a.get("metric") != "qualitative" and m:
        return m.get("short") or m["label"]
    s = re.sub(r"[.。]\s*$", "", _clean(a.get("statement")))
    return s[:15] + "…" if len(s) > 16 else s


def _metric_label(metric, check: dict) -> str:
    """지표 이름: 화면과 같은 이름(labels.METRICS)을 먼저, 없으면 실행 결과·서버 정의의 이름."""
    m = L.METRICS.get(metric)
    if m and metric != "qualitative":
        return m["label"]
    if check.get("metric_label"):
        return _clean(check["metric_label"])
    return _dict(METRIC_SPECS.get(metric)).get("label") or "측정 지표"


def _account_text(text):
    """지표 이름·설명의 13F·운용사 전체 표현 → 계좌 파일 표현(diligent/custody_review.account_text, 화면 labels.js accountText)."""
    from .custody_review import account_text
    return account_text(text)


def _metric_definition(metric, check: dict) -> str:
    """지표 정의: 화면이 담당자에게 보여 주는 설명(help)을 먼저 쓴다. 없으면 서버 정의에서 에이전트용 안내(입력 양식)와
    0~1 소수 표기를 뺀 문장."""
    help_text = _dict(L.METRICS.get(metric)).get("help")
    if help_text:
        return help_text
    raw = str(check.get("metric_definition") or _dict(METRIC_SPECS.get(metric)).get("definition") or "")
    sentences = [x for x in re.split(r"(?<=[.다])\s+", raw.replace("(0~1)", "")) if x.strip()]
    keep = [x for x in sentences if not re.search(r"\b(?:operator|threshold|metric)\b", x, re.A)]
    return _clean(" ".join(keep))


def _excel_format(metric, precise: bool) -> str | None:
    """측정값·기준값 셀의 표시 형식(값은 숫자 그대로 두고, 보이는 모양만 화면 표기와 같게)."""
    m = L.METRICS.get(metric) or {}
    unit = m.get("unit")
    digits = "0.00" if precise else "0.0"
    if unit == "pct":
        return f"{digits}%"
    if unit == "pct_signed":
        return f"+{digits}%;−{digits}%;{digits}%"
    if unit == "pp":
        return f'+{digits}%"p";−{digits}%"p";{digits}%"p"'
    if unit == "count":
        return f'#,##0"{m.get("suffix") or "개"}"'
    if unit == "days":
        return '#,##0"일"'
    if unit == "quarters":
        return '0.0"분기"'
    if unit == "days_late":
        return '"기한 대비 "0"일 지연";"기한 "0"일 전 제출";"기한 당일 제출"'
    if unit == "bool":
        return '"해당 있음";"해당 있음";"해당 없음"'
    if unit == "yes":
        return '"등록됨";"등록됨";"미등록"'
    return None


_EXPECTED = {"PASS": "HOLDS", "FAIL": "BROKEN", "NOT_MEASURABLE": "UNVERIFIABLE"}


def _insight(measurable: bool, check_status, final_status, mode: str = "manager") -> str:
    """수치 점검과 최종 판정이 다를 때 그 차이를 짚는 한 줄(화면 assumptions.js insight 와 같다). 계좌 파일 점검은 판정 자료가 공시가
    아니라 올린 파일(과 고른 운용사의 등록 자료)이므로 그렇게 적는다."""
    text = _insight_text(measurable, check_status, final_status)
    if mode == "account":
        text = text.replace("공시만으로는", "이번 점검의 자료만으로는").replace("공시 수치로는", "이번 점검의 자료로는")
    return text


def _insight_text(measurable: bool, check_status, final_status) -> str:
    c = check_status if measurable else "NOT_MEASURABLE"
    label = L.label_of(L.ASSUMPTION_STATUS, final_status)
    if not c or not label or c not in _EXPECTED or _EXPECTED[c] == final_status:
        return ""
    if c == "PASS":
        return ("수치는 기준을 충족했지만, 공시만으로는 확인할 수 없다고 판정했습니다." if final_status == "UNVERIFIABLE"
                else f"수치는 기준을 충족했지만 최종 판정은 '{label}'입니다.")
    if c == "FAIL":
        if final_status == "WEAKENED":
            return "수치는 기준을 벗어났지만 최종 판정은 '훼손'이 아니라 '약화'입니다."
        if final_status == "UNVERIFIABLE":
            return "수치는 기준을 벗어났지만, 공시만으로는 결론을 내릴 수 없다고 판정했습니다."
        return f"수치는 기준을 벗어났지만 최종 판정은 '{label}'입니다."
    return f"공시 수치로는 잴 수 없지만, 조사에서 찾은 근거로 '{label}'{L.josa(label, '으로')} 판정했습니다."


def _measure(a: dict, c: dict, value) -> tuple[str, str, bool]:
    """(측정값, 기준, 한 자리 더 보였는지). 화면과 같은 표기(labels.measure_texts)를 쓰고, 화면이 모르는 지표는
    실행 결과에 적힌 표기, 그것도 없으면 서버 정의(check_wording)로 만든다."""
    metric, op, lo, hi = a.get("metric"), a.get("operator"), a.get("threshold"), a.get("threshold_high")
    if metric in L.METRICS:
        t = L.measure_texts({"metric": metric, "operator": op, "threshold": lo, "threshold_high": hi}, value)
        return (t["value"] if value is not None else DASH), (t["criterion"] or ""), t["precise"]
    if c.get("value_text") is not None:
        return _clean(c["value_text"]) or DASH, _clean(c.get("criterion_text") or ""), False
    if metric in METRIC_SPECS:
        v, crit = check_wording(metric, op, value, lo, hi)
        return (v if value is not None else DASH), crit, False
    return (f"{value:,.4g}" if value is not None else DASH), "", False


def _assumptions(r: dict, finals: dict, refs: _Refs) -> list[dict]:
    checks = _by(r.get("checks"), "assumption_id")
    out = []
    scoped = _account_text if _mode(r) == "account" else (lambda text: text)  # 계좌 파일 점검: 지표 이름·설명의 13F 표현을 계좌 파일 표현으로
    for a in _list(r.get("assumptions")):
        if not isinstance(a, dict) or not a.get("id"):
            continue
        aid, metric, op = a["id"], a.get("metric"), a.get("operator")
        c, f = _dict(checks.get(aid)), _dict(finals.get(aid))
        measurable = metric != "qualitative" and op not in (None, "none")
        value = c.get("value") if _isnum(c.get("value")) and c.get("status") != "NOT_MEASURABLE" else None
        if measurable:
            value_text, criterion, precise = _measure(a, c, value)
        else:
            value_text, criterion, precise = DASH, "운용사 답변으로 확인", False
        check_status = c.get("status") if c else None
        final_status = f.get("status")
        label, statement = _assumption_label(a), refs.prose(a.get("statement"))
        # 예전 실행은 짧은 이름이 없어 문장 앞부분을 잘라 쓴다. 그럴 때는 문장 자체를 제목으로 쓴다(화면과 같다).
        title = statement if label.endswith("…") and statement.startswith(label[:-1]) else label
        out.append({
            "id": aid, "label": label, "title": title, "statement": statement,
            "metric": metric, "metric_label": scoped(_metric_label(metric, c)) if measurable else "운용사 확인 항목",
            "definition": scoped(_metric_definition(metric, c)) if measurable else "",
            "measurable": measurable, "criterion": criterion or DASH, "value_text": value_text, "value": value,
            "threshold": a.get("threshold") if _isnum(a.get("threshold")) and measurable else None,
            "threshold_high": a.get("threshold_high") if _isnum(a.get("threshold_high")) and measurable else None,
            "number_format": _excel_format(metric, precise) if measurable else None,
            # 계좌 파일 점검: 잴 수 없는 까닭은 공시가 아니라 이번 점검의 자료다(화면 labels.js checkStatus)
            "check": (L.label_of(L.CHECK_STATUS, check_status if measurable else "NOT_MEASURABLE") or (DASH if not c else "")
                      ).replace("공시로 측정 불가", "이번 자료로 측정 불가" if _mode(r) == "account" else "공시로 측정 불가"),
            "check_tone": L.label_of(L.CHECK_STATUS, check_status if measurable else "NOT_MEASURABLE", "tone", "neutral"),
            "status_code": final_status, "status": L.label_of(L.ASSUMPTION_STATUS, final_status),
            "tone": L.label_of(L.ASSUMPTION_STATUS, final_status, "tone", "neutral"),
            "summary": refs.prose(f.get("summary")), "evidence_ids": [x for x in _list(f.get("evidence_ids")) if isinstance(x, str)],
            "importance": a.get("importance") if _isnum(a.get("importance")) else None,
            "insight": _insight(measurable, check_status, final_status, _mode(r)) if f else "",
            # 기준값을 누가 정했는지: 담당자가 가정 점검 화면에서 확정 / 선정 논리·가이드라인에 없어 에이전트가 제안(화면과 같은 표시)
            "criterion_origin": ("담당자 확정" if a.get("threshold_origin") == "confirmed"
                                 else "에이전트 제안" if a.get("threshold_proposed") else "") if measurable else "",
        })
    return out


_STAFF_FIELD = {"threshold": "기준", "threshold_high": "기준", "importance": "중요도"}


def _criterion_of(a: dict) -> str:
    return L.criterion_text({k: a.get(k) for k in ("metric", "operator", "threshold", "threshold_high")}) or DASH


def _staff_view(r: dict) -> dict | None:
    """담당자가 가정 점검 화면에서 기준을 확인·확정한 기록(assumptions_source.staff) → 메모·표에 적을 말. 없으면 None."""
    staff = _dict(_dict(r.get("assumptions_source")).get("staff"))
    if not staff:
        return None
    current = {a.get("id"): a for a in _list(r.get("assumptions")) if isinstance(a, dict)}
    changes = [c for c in _list(staff.get("changes")) if isinstance(c, dict)]
    lines, seen = [], set()
    for c in changes:
        aid, field = c.get("id"), _STAFF_FIELD.get(c.get("field"))
        if field is None or (aid, field) in seen:
            continue
        seen.add((aid, field))
        a = _dict(current.get(aid))
        name = f"{aid} {_assumption_label(a) if a else _clean(c.get('label'))}".strip()
        if field == "중요도":
            lines.append(f"{name}: 중요도 {c.get('before')} → {c.get('after')}")
            continue
        old = {**a, **{x["field"]: x.get("before") for x in changes
                       if x.get("id") == aid and x.get("field") in ("threshold", "threshold_high")}}
        lines.append(f"{name}: 기준 {_criterion_of(old)} → {_criterion_of(a)}")
    excluded = [f"{_dict(x).get('id')} {_clean(_dict(x).get('label'))}".strip() for x in _list(staff.get("excluded"))]
    return {"reviewer": " ".join(str(staff.get("reviewer") or "").split()), "at": _hm(_local(staff.get("confirmed_at"))),
            "changes": lines, "excluded": excluded, "known": staff.get("changes") is not None}


def _periods_text(periods) -> str:
    """분기 목록 → '2026년 1·2분기' (해가 다르면 '2025년 4분기, 2026년 1분기'). 화면 model.js periodsText."""
    by_year: dict[str, list[int]] = {}
    for p in sorted(str(x) for x in _list(periods) if re.match(r"^\d{4}-\d{2}-\d{2}", str(x))):
        q = (int(p[5:7]) + 2) // 3
        if q not in by_year.setdefault(p[:4], []):
            by_year[p[:4]].append(q)
    return ", ".join(f"{y}년 {'·'.join(map(str, qs))}분기" for y, qs in by_year.items())


def signal_title(raw: dict | None, labels: dict[str, str], mode: str = "manager") -> str:
    """버린 신호처럼 요약 보고서 제목이 없는 신호의 이름(화면 model.js signalTitle 과 같은 규칙). 펀드 모드는 N-PORT·펀드 기준."""
    if not raw:
        return "후보 신호"
    f, code = _dict(raw.get("facts")), raw.get("code")
    kind = L.wording("SIGNAL_CODES", code, mode)
    if str(code or "").startswith("FUND_"):  # 펀드 모드 신호: 서버가 사실 값으로 만든 한국어 제목
        return _clean(raw.get("title")) or kind or "후보 신호"
    tail = re.sub(r"\s*\(.*$", "", ":".join(str(raw.get("title") or "").split(":")[1:])).strip()
    issuer = L.issuer_name(f.get("issuer") or (tail if re.fullmatch(r"[A-Z0-9][A-Z0-9 &.,'/-]+", tail) else ""))
    if code == "ASSUMPTION_CHECK_FAIL":
        m = L.METRICS.get(f.get("metric")) or {}
        name = labels.get(f.get("assumption_id")) or f.get("assumption_label") or m.get("short") or m.get("label") or "수치 기준"
        return f"{kind}: {_clean(name)}"
    if code == "MANDATE_BREACH":
        return (f"{_dict(L.MANDATE_RULES.get(f.get('rule'))).get('label') or '가이드라인 조항'} · "
                + ("펀드 기준" if mode == "fund" else L.ACCOUNT_SCOPE if mode == "account" else "운용사 전체 기준"))
    if code == "POSITION_COUNT_SHIFT":
        return f"{kind}: {L.num(f['n_old'])}개 → {L.num(f['n_new'])}개" if _isnum(f.get("n_old")) and _isnum(f.get("n_new")) else kind
    if code in ("AMENDED_FILING", "LATE_FILING", "AMENDMENT_APPLIED"):
        return f"{L.quarter(f['period'])} {kind}" if f.get("period") else kind
    if code in ("CONFIDENTIAL_OMITTED", "TOTALS_MISMATCH", "COMBINATION_REPORT", "OTHER_MANAGERS_INCLUDED"):
        text = _periods_text(f.get("periods"))
        return f"{kind}: {text}" if text else kind
    if code == "AGENT_PROPOSED":  # 에이전트가 직접 등록한 신호: 코드가 숫자를 근거와 대조한 제목을 그대로 쓴다
        return _clean(raw.get("title")) or kind
    if kind:
        return f"{kind}: {issuer}" if issuer else kind
    return "후보 신호"


def _signal_kind(raw: dict | None, mode: str = "manager", neutral: bool = False) -> str:
    """신호 종류 이름. neutral 이면(선정 논리를 뒷받침하는 신호, 신호가 가리키는 수치가 기준을 충족) 문제를 단정하지 않는 이름
    ("단일 종목 비중 높음" 대신 "단일 종목 비중", 화면 brief.js signalKind 와 같은 규칙)."""
    return L.signal_kind_label(_dict(raw).get("code"), mode, neutral) or ""


def _kind_is_neutral(raw: dict | None, direction, linked: list[str], r: dict) -> bool:
    """신호 종류를 중립 이름으로 부를지: 선정 논리를 뒷받침하는 신호이거나, 신호가 가리키는 지표를 잰 관련 가정의 수치 점검이 기준 충족."""
    if direction == "SUPPORTS":
        return True
    raw = _dict(raw)
    f = _dict(raw.get("facts"))
    own = {x for x in (f.get("metric"), _dict(L.MANDATE_RULES.get(f.get("rule"))).get("metric"), L.SIGNAL_METRIC.get(raw.get("code"))) if x}
    if not own:
        return False
    metric_of = {a.get("id"): a.get("metric") for a in _list(r.get("assumptions")) if isinstance(a, dict)}
    checks = _by(r.get("checks"), "assumption_id")
    ids = [x for x in [f.get("assumption_id"), *linked] if isinstance(x, str)]
    return any(metric_of.get(a) in own and _dict(checks.get(a)).get("status") == "PASS" for a in ids)


_DECISION_WORD = {"approve": "승인", "reject": "기각"}


def _review(doc: dict, sid: str) -> dict:
    """신호 하나의 담당자 검토: 지금 상태(결정·메모·검토자·저장 시각)와 검토 기록(review_log)의 그 신호 항목들(오래된 것부터)."""
    rv = _dict(_dict(doc.get("review")).get(sid))
    decision = _DECISION_WORD.get(rv.get("decision"), "")
    history = [{"at": _hm(_local(e.get("at"))), "reviewer": _clean(e.get("reviewer")),
                "decision": _DECISION_WORD.get(e.get("decision"), "결정 없음"), "memo": str(e.get("memo") or "").strip()}
               for e in _list(_dict(doc.get("review_log")).get("entries")) if isinstance(e, dict) and e.get("signal_id") == sid]
    return {"decision": decision, "memo": str(rv.get("memo") or "").strip(), "at": _hm(_local(rv.get("at"))),
            "at_dt": _local(rv.get("at")), "reviewer": _clean(rv.get("reviewer")), "history": history}


def _review_log_view(doc: dict) -> dict | None:
    """검토 기록 전체(표의 '검토 기록' 시트)와 해시 체인을 맞춰 본 결과. 기록이 없는 실행은 None."""
    from .review_log import verify

    log = _dict(doc.get("review_log"))
    entries = [e for e in _list(log.get("entries")) if isinstance(e, dict)]
    if not entries:
        return None
    ok = verify(doc)
    return {"verified": ok, "count": len(entries),
            "text": f"{len(entries)}건 · " + ("해시 체인 확인됨(SHA-256)" if ok else "해시 체인이 맞지 않음(기록이 바뀌었을 수 있음)"),
            "rows": [{"seq": e.get("seq"), "at": _local(e.get("at")), "reviewer": _clean(e.get("reviewer")),
                      "signal_id": str(e.get("signal_id") or ""), "decision": _DECISION_WORD.get(e.get("decision"), "결정 없음"),
                      "memo": str(e.get("memo") or "").strip(),
                      "kind": "기록 전 저장분" if e.get("imported") else "저장",
                      "prev": str(e.get("prev") or "")[:16], "hash": str(e.get("hash") or "")[:16]} for e in entries]}


def _signals(doc: dict, r: dict, brief: dict, refs: _Refs, asm: dict) -> tuple[list[dict], list[dict]]:
    mode = _mode(r)
    raw = _by(r.get("signals"), "id")
    judgments = _by(_dict(r.get("assessment")).get("judgments"), "signal_id")
    verdicts = _by(_dict(r.get("verdicts")).get("verdicts"), "signal_id")
    top = []
    for rank, t in enumerate([x for x in _list(brief.get("top_signals")) if isinstance(x, dict) and x.get("signal_id")], 1):
        sid = t["signal_id"]
        jd, vd = _dict(judgments.get(sid)), _dict(verdicts.get(sid))
        code = t.get("redteam") if t.get("redteam") in L.REDTEAM else vd.get("verdict")
        outcome = L.REDTEAM.get(code) or {}
        word = L.magnitude_word(jd.get("magnitude"))
        impact = ""
        if word:
            impact = (f"영향 크기 '{word}' → 더 낮게" if code == "DOWNGRADE"
                      else f"영향 크기 '{word}' 그대로" if code == "UPHOLD" else f"영향 크기 '{word}'")
        ids = [a for a in _list(t.get("assumption_ids")) if isinstance(a, str)]
        top.append({
            "rank": rank, "id": sid, "headline": refs.prose(t.get("headline")) or signal_title(raw.get(sid), asm, mode),
            "kind": _signal_kind(raw.get(sid), mode, _kind_is_neutral(raw.get(sid), t.get("direction"), ids, r)),
            "direction_code": t.get("direction") if t.get("direction") in L.DIRECTION else None,
            "direction": L.label_of(L.DIRECTION, t.get("direction")),
            "direction_tone": L.label_of(L.DIRECTION, t.get("direction"), "tone", "neutral"),
            "assumptions": [asm[a] for a in ids if a in asm],
            "why": refs.prose(t.get("why_it_matters")),
            "redteam": outcome.get("label", ""), "redteam_tone": outcome.get("tone", "neutral"), "impact": impact,
            "redteam_note": refs.prose(t.get("redteam_note") or vd.get("argument")),
            "checks": [L.wording("REDTEAM_CHECKS", c, mode) for c in _list(vd.get("checks_performed")) if c in L.REDTEAM_CHECKS],
            "flags": [L.label_of(L.REASONING_FLAGS, x) for x in _list(vd.get("reasoning_flags")) if x in L.REASONING_FLAGS],
            "magnitude": word, "confidence": L.confidence_word(jd.get("confidence")),
            "review_question": refs.prose(t.get("review_question")),
            "review_evidence_id": t.get("review_evidence_id") if isinstance(t.get("review_evidence_id"), str) else "",
            "evidence_ids": [x for x in _list(t.get("evidence_ids")) if isinstance(x, str)],
            "review": _review(doc, sid),
        })
    discarded = []
    for d in [x for x in _list(brief.get("discarded")) if isinstance(x, dict) and x.get("signal_id")]:
        sid = d["signal_id"]
        jd, vd = _dict(judgments.get(sid)), _dict(verdicts.get(sid))
        discarded.append({
            "id": sid, "title": signal_title(raw.get(sid), asm, mode), "kind": _signal_kind(raw.get(sid), mode),
            "judgment": L.label_of(L.DIRECTION, jd.get("label")),
            "redteam": L.discard_verdict(vd.get("verdict"))["label"],
            "reason": refs.prose(d.get("reason")),
        })
    return top, discarded


def _questions(brief: dict, assumptions: list[dict], refs: _Refs) -> list[dict]:
    """추가 질의(화면 questions.js orderQuestions 와 같은 순서): 필수 → 권장, 같은 우선순위 안에서는 가정 상태가 나쁜 것부터,
    그다음은 에이전트가 낸 순서. 마무리 질문은 언제나 맨 끝."""
    by_id = {a["id"]: a for a in assumptions}
    status_rank = {k: i for i, k in enumerate(L.ASSUMPTION_STATUS_ORDER)}
    pri_rank = {k: i for i, k in enumerate(L.DDQ_PRIORITY_ORDER)}
    items = [(i, q) for i, q in enumerate(_list(brief.get("ddq_questions"))) if isinstance(q, dict) and q.get("question")]

    def key(x):
        i, q = x
        pri = 99 if q.get("catch_all") is True else pri_rank.get(q.get("priority"), len(pri_rank))
        st = status_rank.get(_dict(by_id.get(q.get("assumption_id"))).get("status_code"), len(status_rank))
        return pri, st, i

    out = []
    for n, (_, q) in enumerate(sorted(items, key=key), 1):
        a = by_id.get(q.get("assumption_id")) or {}
        catch_all = q.get("catch_all") is True
        sid = q.get("signal_id") if isinstance(q.get("signal_id"), str) and re.fullmatch(r"S\d+", q.get("signal_id")) else ""
        out.append({"n": n, "priority": "마무리 질문" if catch_all else L.label_of(L.DDQ_PRIORITY, q.get("priority")),
                    "must": q.get("priority") == "must" and not catch_all,
                    "question": refs.sending(q.get("question")), "reason": refs.prose(q.get("reason")),
                    "assumption": a.get("label", ""), "assumption_status": a.get("status", ""),
                    "assumption_tone": a.get("tone", "neutral"), "signal": sid, "catch_all": catch_all})
    return out


def _mandate(mandate: dict) -> list[str]:
    """위탁 가이드라인을 말로(화면 format.js mandateItems)."""
    out = []
    for key, rule in L.MANDATE_RULES.items():
        v = _dict(mandate).get(key)
        name = rule.get("short") or rule["label"]
        if rule["kind"] == "allow":
            if isinstance(v, bool):
                out.append(f"{name} {'허용' if v else '금지'}")
        elif _isnum(v):
            if rule["kind"] == "pct":
                x = v * 100
                out.append(f"{name} {x:.0f}%" if abs(x - round(x)) < 1e-6 else f"{name} {x:.1f}%")
            else:
                out.append(f"{name} {v:,.0f}개")
    return out


def _next_steps(brief: dict) -> list[str]:
    raw = brief.get("next_steps") or _dict(brief.get("overall")).get("next_steps") or []
    steps = []
    for s in raw if isinstance(raw, list) else [raw]:
        text = s if isinstance(s, str) else next((s.get(k) for k in ("text", "step", "action", "description")
                                                  if isinstance(s, dict) and isinstance(s.get(k), str)), "")
        if text and text.strip():
            steps.append(text)
    return steps


# ---------------------------------------------------------------- 보기(두 파일이 함께 쓰는 정리된 내용)
_LEGAL_TAIL = {"llc", "lp", "llp", "inc", "incorporated", "corp", "corporation", "co", "company", "ltd", "limited", "plc", "the"}


def _name_key(name) -> str:
    """이름 비교용 열쇠: 대소문자·문장부호·끝의 법인 형태를 무시한다(화면 shell.js nameKey)."""
    words = re.sub(r"[()\[\]/]", " ", re.sub(r"[.,'’\"]", "", str(name or "").lower())).split()
    while len(words) > 1 and words[-1] in _LEGAL_TAIL:
        words.pop()
    return " ".join(words)


def legal_name(r: dict) -> str:
    """운용사 점검이 남긴 13F 제출 법인의 정식 이름(result.focus.name, 대문자 표기는 읽기 좋게). 입력한 이름과 같거나, 펀드 점검이거나,
    예전 실행이라 없으면 ''(화면 run.js legalName 과 같은 규칙)."""
    r = _dict(r)
    raw = _dict(r.get("focus")).get("name")
    if not isinstance(raw, str) or not raw.strip() or _mode(r) == "fund":
        return ""
    name = L.issuer_full(raw.strip()) or raw.strip()
    return "" if _name_key(name) == _name_key(_dict(r.get("input")).get("manager")) else name


def build_view(doc: dict) -> dict:
    """실행 문서 → 문서에 그릴 내용. 모든 글은 사람이 읽는 말로 정리돼 있고, 숫자는 숫자 그대로 함께 둔다."""
    r = _dict(_dict(doc).get("result"))
    inp, focus = _dict(r.get("input")), _dict(r.get("focus"))
    brief = _dict(r.get("brief"))
    overall = _dict(brief.get("overall"))
    source = _dict(r.get("source"))
    synthetic = bool(source.get("synthetic") or inp.get("synthetic"))
    typed = str(inp.get("manager") or "").strip()
    legal = legal_name(r)  # 점검한 13F 제출 법인의 정식 이름(입력한 이름과 다를 때만, 화면 run.js legalName)
    manager = legal or typed
    thesis = str(inp.get("thesis") or "").strip()
    finals = _by(brief.get("assumption_status"), "assumption_id")
    mode = _mode(r)  # 펀드 모드: 대상은 등록 펀드·ETF 한 개, 자료는 N-PORT(focus.cik 자리의 숫자는 시리즈 번호라 CIK 로 쓰지 않는다)
    fund_mode = mode == "fund"
    fund = _dict(inp.get("fund"))
    account = _account_view(r) if mode == "account" else None  # 계좌 파일 점검: 대상은 계좌 한 개, 자료는 담당자가 올린 파일
    if account:
        manager, typed, legal = account["label"], "", None

    base_labels = {a["id"]: _assumption_label(a) for a in _list(r.get("assumptions")) if isinstance(a, dict) and a.get("id")}
    refs = _Refs(base_labels)
    assumptions = _assumptions(r, finals, refs)
    asm_names = {a["id"]: a["label"] for a in assumptions}
    top, discarded = _signals(doc, r, brief, refs, asm_names)
    questions = _questions(brief, assumptions, refs)
    evidence = _evidence_rows(r, manager)

    counts = {k: sum(1 for a in assumptions if a["status_code"] == k) for k in L.ASSUMPTION_STATUS_ORDER}
    rec = L.RECOMMENDATION.get(overall.get("recommendation")) or {}
    headline = refs.prose(overall.get("headline"))
    summary = refs.prose(overall.get("summary"))
    if brief and not headline:
        headline, summary = _split_lead(summary)

    g = _dict(r.get("grounding"))
    grounding = None
    if g and _isnum(g.get("numbers_checked")):
        checked = int(g["numbers_checked"])
        unmatched = int(g.get("numbers_unmatched") or 0)
        matched = checked - unmatched
        ok = bool(g.get("pass")) and unmatched == 0
        text = (f"요약 보고서 숫자 {checked}개, 근거와 일치" if ok and checked else
                "요약 보고서에 대조할 숫자가 없음" if not checked else f"요약 보고서 숫자 {checked}개 중 {matched}개 일치, {unmatched}개 불일치")
        grounding = {"checked": checked, "matched": matched, "unmatched": unmatched, "pass": ok, "text": text,
                     "scoped": g.get("scope") == "cited-evidence"}

    created = _local(r.get("created_at") or inp.get("created_at"))
    has_adv = any(e["type"] == "adv" for e in evidence)
    if account:
        facts = ", ".join(x for x in (account["file_name"], f"기준일 {account['periods']}개" if account["periods"] else "",
                                      f"{account['rows']:,}행" if _isnum(account["rows"]) else "") if x)
        data_source = (L.ACCOUNT_SOURCE + (f": {facts}" if facts else "") + (" · 시연용 예시 파일(가상 계좌)" if account["sample"] else "")
                       + (" · SEC IAPD · Form ADV(공개 공시, 운용사 단위 자료)" if account["manager"] else ""))
    elif synthetic:
        data_source = "개발용 가상 데이터(실존 운용사·종목 아님)"
    elif fund_mode:
        data_source = ("SEC EDGAR N-PORT(보유내역·월간 수익률·자금 흐름) · 투자설명서(497K) · Form N-CEN"
                       + (" · SEC IAPD" if any(e["type"] in ("adviser", "adv") for e in evidence) else "") + " (공개 공시)")
    else:
        data_source = "SEC EDGAR 13F 보유내역 · SEC IAPD" + (" · Form ADV" if has_adv else "") + " (공개 공시)"
    src = _dict(r.get("assumptions_source"))
    asm_source = {"confirmed": "담당자가 확정한 가정", "decomposed": "선정 논리에서 분해한 가정"}.get(src.get("kind"), "")
    prev = _dict(r.get("previous_review"))
    changes = []
    for c in _list(brief.get("changes_since_last")):
        if isinstance(c, dict) and c.get("assumption_id"):
            changes.append({"assumption": asm_names.get(c["assumption_id"], ""),
                            "previous": L.label_of(L.ASSUMPTION_STATUS, c.get("previous")),
                            "previous_tone": L.label_of(L.ASSUMPTION_STATUS, c.get("previous"), "tone", "neutral"),
                            "current": L.label_of(L.ASSUMPTION_STATUS, c.get("current")),
                            "current_tone": L.label_of(L.ASSUMPTION_STATUS, c.get("current"), "tone", "neutral"),
                            "note": refs.prose(c.get("note"))})
    status = r.get("status") or "incomplete"
    metrics_used = {a["metric"] for a in assumptions if a["measurable"]}
    hypothetical = synthetic or bool(account and account["sample"]) or (_norm(thesis) in _sample_theses() if thesis else False)
    # 펀드 모드에서 선정 논리를 비워 두면 투자설명서(497K, 없으면 485BPOS)의 투자 목표·전략 원문을 약속으로 쓴다(diligent/run.py).
    # 그 글은 담당자가 입력한 것이 아니므로 그렇게 부르지 않는다(화면 assumptions.js 와 같은 제목).
    tsrc = _dict(inp.get("thesis_source"))
    from_prospectus = fund_mode and tsrc.get("kind") == "prospectus"
    thesis_label = (f"투자설명서에 적힌 투자 목표·전략({tsrc.get('form') or '497K'})" if from_prospectus
                    else "담당자가 입력한 선정 논리")
    thesis_note = (" · ".join(x for x in (f"{tsrc['filing_date']} 제출" if tsrc.get("filing_date") else "", "SEC EDGAR 원문(영문)")
                              if x) if from_prospectus else "")
    composition = _composition_view(r) if fund_mode else None
    performance = _performance_view(r, brief, refs) if fund_mode else None
    if performance:  # 화면처럼: 기여·부진 종목은 '구성 변화와 기여 종목'이 같은 숫자를 더 자세히 싣는다(그 구획이 없는 예전 실행만 성과 쪽 표로)
        performance["movers_below"] = bool(composition and composition["has_contributors"])
    return {
        "run_id": r.get("run_id") or "", "status": status, "status_label": L.label_of(L.RUN_STATUS, status),
        "has_brief": bool(brief), "manager": manager or "운용사", "typed_name": typed if legal else "", "synthetic": synthetic,
        "hypothetical": hypothetical,
        "thesis": thesis, "thesis_label": thesis_label, "thesis_note": thesis_note, "thesis_from_prospectus": from_prospectus,
        "mandate": _mandate(inp.get("mandate")),
        "period_old": focus.get("period_old"), "period_new": focus.get("period_new"),
        "quarters": (L.period_range if fund_mode else L.quarter_range)(focus.get("period_old"), focus.get("period_new")),
        "mode": mode, "doc_title": "펀드 정기 점검 메모" if fund_mode else "위탁 계좌 정기 점검 메모" if account else "위탁운용사 정기 점검 메모",
        "subject_label": "대상 펀드" if fund_mode else "대상 계좌" if account else "대상 운용사",
        "account": account,
        "series_id": (fund.get("series_id") or focus.get("series_id")) if fund_mode else None,
        "registrant_cik": fund.get("registrant_cik") if fund_mode else None,
        "performance": performance, "composition": composition,
        "as_of": _day(inp.get("as_of")),
        "as_of_text": ((f"{inp['as_of']}까지의 기준일" if inp.get("as_of") else "파일의 최근 기준일") if account
                       else f"{inp['as_of']}까지 접수된 공시" if inp.get("as_of") else "최신 공시(실행 시점 기준)"),
        "created": created, "created_text": _hm(created),
        # 계좌 파일 점검: focus.cik 자리의 숫자는 계좌에 붙인 번호라 CIK 로 쓰지 않는다. CRD 는 담당자가 고른 운용사가 있을 때만
        "cik": None if fund_mode or account else focus.get("cik"), "crd": account["crd"] if account else focus.get("crd"),
        "data_source": data_source, "assumption_source": asm_source, "staff": _staff_view(r),
        "review_log": _review_log_view(doc),
        "recommendation": rec.get("memo", ""), "recommendation_tone": rec.get("tone", "neutral"),
        "recommendation_blurb": rec.get("blurb", ""), "headline": headline, "summary": summary,
        "rule_check": _rule_check(overall),
        "assumptions": assumptions, "counts": counts,
        "top_signals": top, "discarded": discarded, "questions": questions,
        "signal_split": L.direction_split_text([t["direction_code"] for t in top]),
        "changes": changes, "previous": ({"date": prev.get("reviewed_on"), "run_id": prev.get("run_id"),
                                          "recommendation": L.label_of(L.RECOMMENDATION, prev.get("recommendation"), "memo")}
                                         if prev.get("found") else None),
        "next_steps": [refs.prose(s) for s in _next_steps(brief)],
        "evidence": evidence, "grounding": grounding,
        "limits": (_fund_limits(grounding, bool(inp.get("as_of")), bool(performance and performance.get("same_index"))) if fund_mode
                   else _account_limits(grounding, account, metrics_used) if account
                   else _limits(grounding, has_adv, metrics_used, bool(inp.get("as_of")))),
        "disclaimer": _disclaimer(synthetic, hypothetical, account),
    }


def _limits(grounding: dict | None, has_adv: bool, metrics: set, past: bool) -> list[str]:
    out = [
        "13F 보유내역은 운용사가 재량권을 가진 모든 계좌를 합친 자료입니다. 위탁 계좌 하나의 수치가 아니므로, 위탁 가이드라인의 "
        "준수 여부는 수탁은행 보유내역으로 확인해야 합니다. 이 메모는 13F 수치로 계좌의 준수 여부를 판정하지 않습니다.",
        "13F에는 미국 상장주식 등 13(f) 증권의 롱 포지션만 나옵니다. 공매도·현금·비상장 자산과 옵션 매도 포지션은 보이지 않고, "
        "옵션 금액은 기초자산 기준입니다. 분기말 후 최대 45일 뒤에 공개되므로 지금의 포트폴리오보다 늦습니다.",
        "13F의 순매도는 고객 자금 유출과 같은 말이 아닙니다. 이 메모는 순매도를 '순매도(자금 유출 가능성)'로만 적습니다.",
    ]
    if metrics & _HOLDINGS_METRICS:
        out.append("회전율과 보유 기간은 분기말 보유내역의 변화로 추정한 값이라, 분기 중에 사고판 거래는 빠집니다.")
    adv = " Form ADV의 규제 기준 운용자산은 보통 연 1회 갱신됩니다." if has_adv else ""
    out.append("IAPD(투자자문사 등록 정보)는 조회한 날의 현재 정보만 보여 줍니다"
               + (". 과거 기준 시점으로 점검한 이번 결과에서는 시점이 맞지 않을 수 있습니다." if past else "."
                  " 과거 기준 시점으로 점검할 때는 시점이 맞지 않을 수 있습니다.") + adv)
    check = (f"수치 대조 결과: {grounding['text']}." if grounding else "이 실행에는 수치 대조 기록이 없습니다(요약 보고서가 만들어지지 않음).")
    out.append("모든 수치는 코드가 공시 원문에서 계산해 근거 번호(E#)로 저장했고, 에이전트는 근거 번호로만 인용합니다. "
               "요약 보고서 문장 속 숫자는 인용한 근거 데이터와 코드로 대조했습니다. " + check)
    return out


def _account_limits(grounding: dict | None, account: dict, metrics: set) -> list[str]:
    """계좌 파일 점검(담당자가 올린 계좌 보유내역 파일 기준)의 방법과 한계."""
    name = f"({account['file_name']})" if account.get("file_name") else ""
    out = [
        f"보유내역 수치는 담당자가 올린 계좌 보유내역 파일{name}에서 읽은 이 계좌 한 개의 값입니다. 13F(운용사 전체) 수치가 아니며, "
        "13F 공시는 읽지 않았습니다. 파일이 수탁은행 원장과 같은지는 이 점검이 확인하지 않았으므로, 가이드라인 준수 여부는 수탁은행 "
        "자료와 대조해 확정해야 합니다.",
        "지표에는 파일의 주식과 옵션 행만 넣었습니다. 현금·채권 등 그 밖의 행은 지표 계산에서 빠집니다. 옵션 금액은 파일에 적힌 "
        "평가액 기준입니다(13F의 기초자산 금액과 다릅니다).",
        "분기말 보유내역의 변화로 본 순매도는 위탁 자금 회수에 따른 매도와 운용사의 판단에 따른 매도를 구분하지 못합니다.",
        "13F 제출 기한, 13F 포착 비율, 보유 종목 기준 수익률, 업종 지표는 이 점검에서 재지 않았습니다.",
    ]
    if metrics & _HOLDINGS_METRICS:
        out.append("회전율과 보유 기간은 분기말 보유내역의 변화로 추정한 값이라, 분기 중에 사고판 거래는 빠집니다.")
    if account.get("manager"):
        out.append(f"운용사 단위 자료(Form ADV·IAPD)는 담당자가 고른 {account['manager']}의 SEC 공개 자료에서 읽었습니다. IAPD는 조회한 "
                   "날의 현재 정보만 보여 주고, Form ADV의 규제 기준 운용자산은 보통 연 1회 갱신됩니다.")
    else:
        out.append("등록 운용사를 고르지 않은 점검이라 운용사 단위 자료(Form ADV·IAPD)는 보지 않았습니다. 운용자산, 징계 이력, 핵심 "
                   "인력에 관한 가정은 운용사 답변으로 확인해야 합니다.")
    check = (f"수치 대조 결과: {grounding['text']}." if grounding else "이 실행에는 수치 대조 기록이 없습니다(요약 보고서가 만들어지지 않음).")
    out.append("모든 수치는 코드가 올린 파일에서 계산해 근거 번호(E#)로 저장했고, 에이전트는 근거 번호로만 인용합니다. 근거마다 "
               "파일 이름과 파일의 행을 적었습니다. 요약 보고서 문장 속 숫자는 인용한 근거 데이터와 코드로 대조했습니다. " + check)
    return out


def _fund_limits(grounding: dict | None, past: bool, same_index: bool = False) -> list[str]:
    """펀드 모드(N-PORT 기준) 점검의 방법과 한계. same_index: 벤치마크가 같은 지수를 따르는 ETF(차이는 추적 차이)."""
    compare = ("같은 지수를 따르는 다른 ETF와 견준 차이는 보수·운용 방식에서 생기는 추적 차이이며, 과거 수익률은 앞날을 뜻하지 않습니다."
               if same_index else "시장 비교이며 투자설명서의 약속이 아니고, 과거 수익률은 앞날을 뜻하지 않습니다.")
    out = [
        "N-PORT 보유내역은 이 펀드 한 개의 회계 분기 셋째 달 말 기준이며, 분기말 뒤 60일 안에 공개됩니다. 지금의 포트폴리오보다 "
        "늦고, 분기 중에 사고판 거래는 보이지 않습니다. 위탁 계좌가 가이드라인을 지켰는지는 수탁 자료로 확인해야 합니다.",
        "판매·환매(자금 흐름)는 펀드 전체 값입니다. ETF의 판매·환매는 지정 참가회사의 설정·환매이며 투자자가 거래소에서 사고판 "
        "금액이 아닙니다. 클래스가 여럿인 펀드는 모든 클래스를 합친 값입니다.",
        "수익률은 N-PORT에 공시된 월간 총수익률(보수 차감 후, 분배금 재투자)이고, 벤치마크는 지수 자체가 아니라 지수 ETF의 공시 "
        "수익률입니다. " + compare,
        "성과 요인(종목별 기여도, 업종 배분·종목 선택 효과)은 두 공시 분기말 보유 종목으로 추정한 값입니다. 보수·배당·분기 중 매매·"
        "현금·파생상품은 반영하지 않습니다.",
        "투자자문사는 Form N-CEN에 적힌 CRD로만 찾았습니다. IAPD는 조회한 날의 현재 정보만 보여 주므로"
        + (" 과거 기준 시점으로 점검한 이번 결과와 시점이 맞지 않을 수 있습니다." if past else " 과거 시점과 맞지 않을 수 있습니다."),
    ]
    check = (f"수치 대조 결과: {grounding['text']}." if grounding else "이 실행에는 수치 대조 기록이 없습니다(요약 보고서가 만들어지지 않음).")
    out.append("모든 수치는 코드가 공시 원문에서 계산해 근거 번호(E#)로 저장했고, 에이전트는 근거 번호로만 인용합니다. "
               "요약 보고서와 성과 해석 문장 속 숫자는 인용한 근거 데이터와 코드로 대조했습니다. " + check)
    return out


def _performance_view(r: dict, brief: dict, refs: _Refs) -> dict | None:
    """펀드 모드의 성과와 요인: 코드가 만든 성과 근거(result.performance)의 숫자와 에이전트의 해석. 없으면 None."""
    perf = _dict(r.get("performance"))
    d = _dict(perf.get("data"))
    if not d:
        return None
    names = _dict(_dict(perf.get("display")).get("names"))  # N-PORT 원문 이름 → SEC 공식 표기(있을 때만)
    rt = _dict(d.get("returns"))
    interp = _dict(perf.get("interpretation")) or _dict(brief.get("performance"))

    def movers(key: str) -> list[dict]:
        out = []
        for x in _list(_dict(d.get("drivers")).get(key)):
            if isinstance(x, dict) and x.get("issuer"):
                out.append({"issuer": L.issuer_name(names.get(x["issuer"]) or x["issuer"]), "ticker": x.get("ticker") or "",
                            "sector": x.get("sector") or "", "weight_old": x.get("weight_old"),
                            "return_pct": x.get("return_pct"), "contribution_pp": x.get("contribution_pp")})
        return out

    c, a, rve = _dict(d.get("concentration")), _dict(d.get("attribution")), _dict(d.get("reported_vs_estimate"))
    factors = []
    if _isnum(c.get("top_contribution_pp")):
        factors.append(f"직전 공시 분기 비중 상위 {c.get('top_n') or 10}개 종목(비중 {L.pct(c.get('top_weight_old'))})의 기여도는 "
                       f"{L.pp(c['top_contribution_pp'])}, 나머지 종목은 {L.pp(c.get('rest_contribution_pp'))}입니다.")
    if a.get("available"):
        factors.append(f"벤치마크와 견주면 업종 배분 효과 {L.pp(a.get('allocation_pp'))}, 종목 선택 효과 {L.pp(a.get('selection_pp'))}"
                       "입니다(둘 다 보유 종목 추정끼리의 차이).")
    elif a.get("reason"):
        factors.append(f"업종 배분·종목 선택 효과는 계산하지 않았습니다: {a['reason']}.")
    if _isnum(rve.get("estimated_return_pct")) and _isnum(rve.get("reported_return_pct")):
        factors.append(f"보유 종목으로 추정한 점검 구간 수익률은 {L.pct(rve['estimated_return_pct'], signed=True)}(보수 차감 전), "
                       f"공시 수익률은 {L.pct(rve['reported_return_pct'], signed=True)}(보수 차감 후)입니다.")
    bench, f = _dict(d.get("benchmark")), _dict(d.get("fund"))
    texts = [(name, refs.prose(interp.get(key))) for key, name in
             (("summary", "성과 요약"), ("drivers", "성과 요인"), ("promise_link", "약속과의 연결")) if interp.get(key)]
    label = bench.get("label") or "벤치마크"
    tk = re.search(r"\(([A-Z][A-Z.]{0,6})\)\s*$", label)
    index = re.sub(r"\s*Index$", " 지수", str(bench.get("index") or ""), flags=re.I).strip()
    return {"evidence_id": str(perf.get("evidence_id") or ""), "fund": f.get("ticker") or f.get("name") or "펀드",
            "benchmark": label, "selection": str(bench.get("selection") or ""),
            # 벤치마크가 이 펀드와 같은 지수를 따르는 ETF(예: IVV 와 VOO): 차이는 이기고 진 것이 아니라 추적 차이(화면 performance.js)
            "same_index": bool(bench.get("same_index")), "bench_short": tk.group(1) if tk else label,
            "index": index or "같은 지수", "tracking": _dict(rt.get("tracking")) or None, "history": _dict(d.get("history")) or None,
            "t12": _dict(rt.get("trailing_12m")) or None, "window": _dict(rt.get("window")) or None,
            "quarters_beat": rt.get("quarters_beat"), "quarters_compared": rt.get("quarters_compared"),
            "texts": texts, "top": movers("top_contributors"), "bottom": movers("top_detractors"), "factors": factors,
            "caveats": [str(x) for x in _list(d.get("caveats")) if x]}


def _prospectus_body(text: str) -> str:
    """투자설명서 원문은 투자 목표·주요 투자전략까지만 싣는다. 뒤의 주요 위험 설명("Summary of Principal Risks")은 제목과 맞지 않고
    몇 쪽을 차지한다. 위험 설명이 앞쪽 200자 안에서 시작하면 자르지 않는다(화면 assumptions.js prospectusText 와 같은 규칙)."""
    cut = re.search(r"\b(?:Summary\s+of\s+(?:the\s+)?)?Principal\s+Risks\b", text, re.I)
    if cut and cut.start() > 200:
        return text[:cut.start()].rstrip() + "\n(이하 주요 위험 설명은 싣지 않았습니다. 전문은 SEC EDGAR 원문에 있습니다.)"
    return text


def _month_text(m) -> str:
    """'2025-07' → '2025년 7월'(화면 performance.js monthText)"""
    m = str(m or "")
    return f"{m[:4]}년 {int(m[5:7])}월" if re.match(r"^\d{4}-\d{2}", m) else DASH


def _month_range(a, b) -> str:
    return (_month_text(a) if a == b else f"{_month_text(a)}~{_month_text(b)}") if a and b else DASH


def _signed_pct(v) -> str:
    """소수 첫째 자리에서 0이 되는 값은 부호 없이(화면 performance.js signedPct)"""
    return "0.0%" if _isnum(v) and abs(v) < 0.0005 else L.pct(v, signed=True)


def _pp1(v) -> str:
    return "0.0%p" if _isnum(v) and abs(v) < 0.0005 else L.pp(v)


def _pp_2(v) -> str:
    """같은 지수를 따르는 두 ETF 의 작은 차이: 소수 둘째 자리 %p(화면 performance.js pp2)"""
    return "0.00%p" if _isnum(v) and abs(v) < 0.00005 else L.pp(v, 2)


def _pp_abs2(v) -> str:
    return f"{abs(v * 100):.2f}%p" if _isnum(v) else DASH


def fund_kpis(p: dict) -> dict:
    """펀드 성과의 숫자 칸 네 개(화면 performance.js 의 칸과 같은 이름·값). 최근 1년이 없으면(공시 이력이 짧은 펀드, 예: 새 시리즈로 바뀐
    QQQ) 점검 구간 값을 그 이름으로 쓴다. 같은 지수를 따르는 ETF 와 견줄 때는 '추적 차이'로 부르고 이기고 진 달 수는 세지 않는다.
    반환: { period_label, use_window, k(쓴 구간 값), kpis[(label, value, sub, tone)], same_index }"""
    t12, win, hist = p.get("t12") or {}, p.get("window") or {}, p.get("history") or {}
    same, fund = bool(p.get("same_index")), p["fund"]
    use_win = not t12 and _isnum(win.get("fund_return_pct"))
    k = t12 or (win if use_win else {})
    period = "최근 1년" if t12 else "점검 구간"
    if hist.get("short"):
        n = L.num(hist.get("nport_filings"))
        why = (f"공개 공시 {n}건뿐이라 1년 비교 없음" if use_win
               else f"공개 공시 {n}건({L.period_label(hist.get('first_period'))}부터)뿐이라 1년 비교 없음")
    else:
        why = "비교할 12개월이 없음"
    rng = _month_range(k.get("start_month"), k.get("end_month")) if k else ""
    ex = k.get("excess_return_pct")
    kpis = [(f"{period} {fund}", _signed_pct(k.get("fund_return_pct")) if k else DASH,
             (f"{rng} · {why}" if use_win else rng) if k else why, None),
            (f"같은 기간 {p['bench_short']}" if same else "같은 기간 벤치마크",
             _signed_pct(k.get("benchmark_return_pct")) if _isnum(k.get("benchmark_return_pct")) else DASH, p["benchmark"], None)]
    if same:
        trk = p.get("tracking") or {}
        kpis.append(("두 ETF의 차이(추적 차이)", _pp_2(ex) if _isnum(ex) else DASH, f"같은 {p['index']} · 보수·운용 방식 차이", None))
        kpis.append(("달별 차이가 가장 컸던 달", _pp_abs2(trk.get("max_abs_monthly_difference_pct")) if trk else DASH,
                     (f"{_month_text(trk.get('max_month'))} · {L.num(trk.get('months_compared'))}개월 평균 "
                      f"{_pp_abs2(trk.get('mean_abs_monthly_difference_pct'))}") if trk else "", None))
    else:
        kpis.append(("벤치마크 대비 차이", _pp1(ex) if _isnum(ex) else DASH, "시장 비교 · 투자설명서의 약속이 아님",
                     ("good" if ex >= 0 else "bad") if _isnum(ex) else None))
        mc = k.get("months_compared")
        kpis.append(("벤치마크보다 높았던 기간", f"{L.num(mc)}개월 중 {L.num(k.get('months_beat') or 0)}개월" if _isnum(mc) else DASH,
                     f"공시 분기 {L.num(p['quarters_compared'])}개 중 {L.num(p.get('quarters_beat') or 0)}개"
                     if p.get("quarters_compared") else "", None))
    return {"period_label": period, "use_window": use_win, "k": k, "kpis": kpis, "same_index": same, "why": why}


def fund_window_text(p: dict) -> str:
    """점검 구간 한 줄(화면 performance.js 의 '점검 구간 …' 문장과 같은 표기). 점검 구간이 없으면 ''."""
    win, fund = p.get("window") or {}, p["fund"]
    if not win.get("start_month"):
        return ""
    same, short = bool(p.get("same_index")), p["bench_short"]
    head = f"점검 구간 {_month_range(win['start_month'], win.get('end_month'))}: {fund} {_signed_pct(win.get('fund_return_pct'))}"
    common = win.get("common") or {}
    if _isnum(win.get("benchmark_return_pct")):
        if same:
            return (f"{head}, {short} {_signed_pct(win['benchmark_return_pct'])}"
                    f"(차이 {_pp_2(win.get('excess_return_pct'))}, 같은 지수를 따르는 두 ETF의 추적 차이).")
        return f"{head}, 벤치마크 {_signed_pct(win['benchmark_return_pct'])}(차이 {_pp1(win.get('excess_return_pct'))})."
    if common.get("start_month"):
        diff = _pp_2(common.get("excess_return_pct")) if same else _pp1(common.get("excess_return_pct"))
        return (f"{head}. 벤치마크 수익률이 공개된 {_month_range(common['start_month'], common.get('end_month'))}만 견주면 {fund} "
                f"{_signed_pct(common.get('fund_return_pct'))}, 벤치마크 {_signed_pct(common.get('benchmark_return_pct'))}(차이 {diff}).")
    return f"{head}, 벤치마크 수익률은 아직 공개되지 않음."


# ---------------------------------------------------------------- 펀드 모드: 구성 변화와 기여 종목(화면 요약 보고서의 같은 이름 구획)
# 화면 web/assets/js/views/composition.js 와 같은 제목·설명·숫자 표기를 쓴다. 숫자는 코드가 만든 구성 변화 근거
# (type 'composition', diligent/composition.py)의 값 그대로이고, 요약 문장은 서버가 근거 대조를 통과시킨 것(segments[].lines)만 싣는다.
COMPOSITION_TITLE = "구성 변화와 기여 종목"


def _w2(v) -> str:
    """비중: 소수 둘째 자리 %(화면 composition.js 의 w2)."""
    return L.pct(v, 2)


def _pp2(v) -> str:
    """비중 변화·기여도: 소수 둘째 자리 %p, 0.005%p 미만은 '0.00%p'(화면 pp2)."""
    return "0.00%p" if _isnum(v) and abs(v) < 0.00005 else L.pp(v, 2)


def _signed1(v) -> str:
    """종목 수익률: 소수 첫째 자리, 양수에 '+'(화면 signed1)."""
    return "0.0%" if _isnum(v) and abs(v) < 0.0005 else L.pct(v, signed=True)


def _period_end(p) -> str:
    """보유 종목 기준 시점: '2026-09-30' → '2026년 3분기말', 달력 분기말이 아니면 '2026년 10월말'(화면 format.js periodEnd)."""
    m = re.match(r"^(\d{4})-(\d{2})-\d{2}", str(p or ""))
    if not m:
        return DASH
    return f"{L.quarter(p)}말" if int(m.group(2)) % 3 == 0 else L.period_label(p)


def _composition_view(r: dict) -> dict | None:
    """펀드 모드의 '구성 변화와 기여 종목': 비교한 두 공시(구간)마다 편입·편출 종목과 비중, 비중이 가장 크게 바뀐 종목, 수익률에 더하고
    뺀 종목, 공개 지연. 구성 변화 구획이 없는 예전 실행이면 None(화면 compositionSection 과 같은 조건)."""
    comp = _dict(r.get("composition"))
    raw = [s for s in _list(comp.get("segments")) if isinstance(s, dict)]
    unavailable = str(comp.get("unavailable") or "").strip()
    if not raw and not unavailable:
        return None
    by_id = _by(r.get("evidence"), "id")
    segments = []
    for seg in raw:
        ev = _dict(by_id.get(seg.get("evidence_id")))
        if _dict(ev.get("data")):
            segments.append(_composition_segment(seg, ev))
    return {"title": COMPOSITION_TITLE, "segments": segments,
            "unavailable": "" if segments else (unavailable or "두 공시를 견줄 자료가 없습니다."),
            "has_contributors": any(b["key"] in ("top", "bottom") for s in segments for b in s["blocks"])}


def _composition_segment(seg: dict, ev: dict) -> dict:
    d, disp = _dict(ev.get("data")), _dict(ev.get("display"))
    old, new = d.get("period_old"), d.get("period_new")
    months = [m for m in _list(d.get("months")) if isinstance(m, str) and re.match(r"^\d{4}-\d{2}", m)]
    word = "이번 분기" if len(months) <= 3 else "점검 구간"
    span = month_span(months)
    dis, c, g = _dict(d.get("disclosure")), _dict(d.get("contributors")), _dict(seg.get("grounding"))

    def item(x, *keys) -> dict:
        x = _dict(x)
        return {"name": str(x.get("name") or L.issuer_full(x.get("issuer") or "")), "ticker": str(x.get("ticker") or ""),
                "evidence_ids": [str(e) for e in _list(x.get("evidence_ids")) if e], **{k: x.get(k) for k in keys}}

    def full(key: str) -> list:  # 화면처럼 전체 목록(display)이 더 길면 그것을 싣는다(화면은 '더 보기'로 펼친다)
        rows, every = _list(d.get(key)), _list(disp.get(f"{key}_all"))
        return every if len(every) > len(rows) else rows

    move = ("weight_old", "weight_new", "weight_change_pp", "cause")
    contrib = ("weight_old", "return_pct", "contribution_pp")
    blocks = [
        {"key": "added", "title": "새로 편입된 종목", "count": d.get("added_count"),
         "caption": f"{L.period_label(new)} 공시에 처음 담긴 종목 · 이번 비중", "empty": "두 공시 사이 새로 담긴 종목이 없습니다.",
         "rows": [item(x, "weight_new") for x in full("added")]},
        {"key": "removed", "title": "편출된 종목", "count": d.get("removed_count"),
         "caption": f"{L.period_label(old)} 공시에 있었고 이번에 빠진 종목 · 직전 비중", "empty": "두 공시 사이 빠진 종목이 없습니다.",
         "rows": [item(x, "weight_old") for x in full("removed")]},
    ]
    ups, downs = _list(d.get("weight_increases")), _list(d.get("weight_decreases"))
    if ups or downs:
        blocks += [
            {"key": "increases", "title": "비중이 가장 크게 늘어난 종목", "count": None, "caption": "두 공시 모두 담은 종목 · 직전 → 이번 비중",
             "empty": "비중이 늘어난 종목이 없습니다.", "rows": [item(x, *move) for x in ups]},
            {"key": "decreases", "title": "비중이 가장 크게 줄어든 종목", "count": None, "caption": "두 공시 모두 담은 종목 · 직전 → 이번 비중",
             "empty": "비중이 줄어든 종목이 없습니다.", "rows": [item(x, *move) for x in downs]},
        ]
    if c:
        blocks += [
            {"key": "top", "title": f"{word} 수익률에 가장 크게 더한 종목", "count": None,
             "caption": f"{span} · 기여도 = 직전 비중 × 종목 수익률" if span else "", "empty": "수익률에 더한 종목이 없습니다.",
             "rows": [item(x, *contrib) for x in _list(c.get("top"))]},
            {"key": "bottom", "title": f"{word} 수익률에서 가장 크게 뺀 종목", "count": None,
             "caption": f"{span} · 보유 종목으로 추정, 보수 차감 전" if span else "", "empty": "수익률에서 뺀 종목이 없습니다.",
             "rows": [item(x, *contrib) for x in _list(c.get("bottom"))]},
        ]
    na, nr = d.get("added_count"), d.get("removed_count")
    kpis = [
        ("새로 편입", f"{L.num(na)}개", f"이번 비중 합계 {_w2(d.get('added_weight_total'))}" if na else "없음"),
        ("편출", f"{L.num(nr)}개", f"직전 비중 합계 {_w2(d.get('removed_weight_total'))}" if nr else "없음"),
        ("보유 종목 수", f"{L.num(d.get('n_issuers_old'))} → {L.num(d.get('n_issuers_new'))}개", "같은 회사의 주식 종류는 하나로 셈"),
        ("다음 공개", f"{dis['next_deadline']}까지" if dis.get("next_deadline") else DASH,
         f"{_period_end(dis['next_period'])} 보유 종목(제출 기한)" if dis.get("next_period") else ""),
    ]
    lag_sub = (f"최근 {L.num(dis['filings_counted'])}개 공시는 분기말 {L.num(dis.get('lag_days_min'))}~{L.num(dis.get('lag_days_max'))}일 뒤 공개."
               if _isnum(dis.get("filings_counted")) else "")
    caveats = [f"{d['basis']}." if d.get("basis") else "", *[str(t) for t in _list(d.get("notes")) if t],
               (f"종목코드 기준으로는 새로 나타난 종목코드 {L.num(d['securities_new'])}개, 사라진 종목코드 "
                f"{L.num(d.get('securities_exited'))}개입니다." if _isnum(d.get("securities_new")) else ""),
               f"{c['note']}." if c.get("note") else ""]
    checked = int(g["numbers_checked"]) if _isnum(g.get("numbers_checked")) and g["numbers_checked"] > 0 else 0
    unmatched = int(g["numbers_unmatched"]) if _isnum(g.get("numbers_unmatched")) else 0
    check_text = "" if not checked else (  # 화면의 '숫자 n개 근거와 일치' 표시와 그 설명
        f"숫자 {checked}개 근거와 일치 · 문장 속 숫자를 근거 자료의 값과 코드로 대조했습니다." if g.get("pass") and not unmatched
        else f"숫자 {checked}개 중 {checked - unmatched}개 근거와 일치 · 근거와 맞지 않은 문장은 싣지 않았습니다.")
    return {
        "label": str(seg.get("label") or ""), "evidence_id": str(ev.get("id") or ""),
        "period_old": old, "period_new": new, "range": L.period_range(old, new),
        "basis": f"N-PORT 공시 {L.period_range(old, new)} · 회사 기준(주식 종류 합산)",
        "period_label": str(seg.get("period_label") or ""), "months": span,
        "kpis": kpis, "blocks": blocks,
        "lines": [str(x.get("text")).strip() for x in _list(seg.get("lines")) if isinstance(x, dict) and str(x.get("text") or "").strip()],
        "check_text": check_text,
        "code_changes": [str(x.get("name") or L.issuer_full(x.get("issuer") or "")) for x in _list(d.get("code_changes"))
                         if isinstance(x, dict)],
        "lag": str(seg.get("lag_line") or "").strip(), "lag_sub": lag_sub,
        "caveats": [x for x in caveats if x],
        # Excel 표에 값 그대로 싣는 숫자
        "added_count": na, "added_weight_total": d.get("added_weight_total"), "removed_count": nr,
        "removed_weight_total": d.get("removed_weight_total"), "n_issuers_old": d.get("n_issuers_old"),
        "n_issuers_new": d.get("n_issuers_new"), "next_deadline": _day(dis.get("next_deadline")),
        "next_period": dis.get("next_period"), "lag_days": dis.get("lag_days_new"), "filing_date": _day(dis.get("filing_date_new")),
    }


def _disclaimer(synthetic: bool, hypothetical: bool, account: dict | None = None) -> str:
    basis = "담당자가 올린 계좌 보유내역 파일을" if account else "공개 공시를"
    parts = [f"이 메모는 {basis} 바탕으로 한 정기 점검 보조 자료이며 투자 권유나 투자 자문이 아닙니다.",
             "판정과 권고는 에이전트가 낸 초안이고, 최종 판단과 결정은 담당자가 합니다."]
    if account and account.get("sample"):
        parts.append("올린 파일은 시연용 예시 파일(가상 계좌)로, 실제 계좌와 무관합니다.")
    if hypothetical:
        parts.append("이 점검에 쓴 선정 논리는 시연을 위해 가상으로 작성한 것으로, 실제 기관의 선정 사유가 아닙니다.")
    else:
        parts.append("시연용으로 제공되는 예시 선정 논리는 모두 가상으로 작성한 것입니다.")
    if synthetic:
        parts.append("개발용 가상 데이터로 실행한 결과로, 실존 운용사·종목과 무관합니다.")
    return " ".join(parts)


# ---------------------------------------------------------------- 파일 이름
def export_filename(doc: dict, kind: str) -> tuple[str, str]:
    """(한국어 파일 이름, ASCII 대체 이름). 예: 점검메모_Akre_Capital_Management_2026-11-11.docx"""
    r = _dict(_dict(doc).get("result"))
    manager = legal_name(r) or str(_dict(r.get("input")).get("manager") or "").strip()
    safe = re.sub(r"\s+", "_", re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "", manager)).strip("._") or "운용사"
    created = _local(r.get("created_at"))
    day = (created.date() if created else datetime.now(KST).date()).isoformat()
    ko, en = FILE_PREFIX[kind]
    ascii_name = re.sub(r"_+", "_", re.sub(r"[^A-Za-z0-9._-]", "", safe)).strip("_")
    return f"{ko}_{safe}_{day}.{kind}", "_".join(x for x in ("DiliGent", en, ascii_name, day) if x) + f".{kind}"


def content_disposition(filename: str, fallback: str) -> str:
    """내려받기 머리글: 한국어 이름은 RFC 5987 filename*, 옛 브라우저용 ASCII 이름은 filename."""
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(filename, safe='')}"


def export(doc: dict, kind: str) -> tuple[bytes, str, str, str]:
    """(파일 내용, 파일 이름, ASCII 대체 이름, 미디어 형식)"""
    if kind not in MEDIA_TYPES:
        raise ValueError(f"unknown export kind: {kind}")
    view = build_view(doc)
    body = memo_docx(view) if kind == "docx" else workbook_xlsx(view)
    name, fallback = export_filename(doc, kind)
    return body, name, fallback, MEDIA_TYPES[kind]


# ================================================================ Word 메모

FONT, FONT_EN = "맑은 고딕", "Malgun Gothic"
INK, BODY, TEXT2, TEXT3 = "0A0B0D", "1E2025", "5B616E", "6F7480"
RULE, RULE_SOFT, FILL, FILL_SOFT, LINK, NAVY = "CED2DB", "E3E6EB", "EEF0F3", "F7F8F9", "005EA6", "001736"
TONE = {  # 글자, 옅은 바탕, 테두리·막대 (화면 tokens.css 와 같은 값)
    "good": ("006B48", "EAF5F2", "00875D"), "warn": ("9E4200", "FFECD9", "C75300"), "bad": ("BA1729", "FFECEA", "E52135"),
    "info": ("005EA6", "EAF6FF", "0078CF"), "accent": ("5A30AD", "F4E8FF", "8A55E9"), "neutral": ("464B55", "EEF0F3", "717886"),
}
TINT = {"good": "F3FAF7", "warn": "FFF6EE", "bad": "FFF5F4", "info": "F2F8FF", "accent": "FAF5FF", "neutral": "F5F6F8"}  # 큰 상자 바탕
WIDTH = 16.6  # 본문 폭(cm): A4 21.0 − 좌우 여백 2.2 × 2
_EV_GROUP = re.compile(r"(\s*\(\s*E\d{1,3}(?:\s*[,·]\s*E\d{1,3})*\s*\))", re.A)


def _rgb(hexstr: str) -> RGBColor:
    return RGBColor.from_string(hexstr)


def _set_fonts(rpr, name: str = FONT) -> None:
    """글꼴을 한 가족으로: 라틴·한글·복합 문자 모두 같은 이름. 테마 글꼴 지정은 지운다(테마가 이름보다 앞서므로)."""
    rf = rpr.find(qn("w:rFonts"))
    if rf is None:
        rf = OxmlElement("w:rFonts")
        first = rpr[0] if len(rpr) else None
        if first is not None and first.tag == qn("w:rStyle"):
            first.addnext(rf)
        else:
            rpr.insert(0, rf)
    for att in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
        rf.attrib.pop(qn(att), None)
    for att in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
        rf.set(qn(att), name)


def _el(tag: str, **attrs) -> OxmlElement:
    e = OxmlElement(tag)
    for k, v in attrs.items():
        e.set(qn(f"w:{k}"), str(v))
    return e


# OOXML 은 속성 요소의 순서가 정해져 있다(어기면 Word 가 파일을 손상됐다고 본다). 넣을 때 이 순서를 지킨다.
_ORDER = {
    "pPr": ("pStyle", "keepNext", "keepLines", "pageBreakBefore", "framePr", "widowControl", "numPr", "suppressLineNumbers",
            "pBdr", "shd", "tabs", "suppressAutoHyphens", "kinsoku", "wordWrap", "overflowPunct", "topLinePunct",
            "autoSpaceDE", "autoSpaceDN", "bidi", "adjustRightInd", "snapToGrid", "spacing", "ind", "contextualSpacing",
            "mirrorIndents", "suppressOverlap", "jc", "textDirection", "textAlignment", "textboxTightWrap", "outlineLvl",
            "divId", "cnfStyle", "rPr", "sectPr", "pPrChange"),
    "tblPr": ("tblStyle", "tblpPr", "tblOverlap", "bidiVisual", "tblStyleRowBandSize", "tblStyleColBandSize", "tblW", "jc",
              "tblCellSpacing", "tblInd", "tblBorders", "shd", "tblLayout", "tblCellMar", "tblLook", "tblCaption",
              "tblDescription", "tblPrChange"),
    "tcPr": ("cnfStyle", "tcW", "gridSpan", "hMerge", "vMerge", "tcBorders", "shd", "noWrap", "tcMar", "textDirection",
             "tcFitText", "vAlign", "hideMark", "headers", "cellIns", "cellDel", "cellMerge", "tcPrChange"),
    "trPr": ("cnfStyle", "divId", "gridBefore", "gridAfter", "wBefore", "wAfter", "cantSplit", "trHeight", "tblHeader",
             "tblCellSpacing", "jc", "hidden", "ins", "del", "trPrChange"),
}


def _put(parent, child):
    """child 를 정해진 순서 자리에 넣는다. 같은 요소가 이미 있으면 바꾼다."""
    order = _ORDER[etree.QName(parent).localname]
    old = parent.find(child.tag)
    if old is not None:
        parent.replace(old, child)
        return child
    later = {qn("w:" + n) for n in order[order.index(etree.QName(child).localname) + 1:]}
    for el in parent:
        if el.tag in later:
            el.addprevious(child)
            return child
    parent.append(child)
    return child


def _short_url(url: str, limit: int = 64) -> str:
    """인쇄용 링크 글: 주소가 길면 'www.sec.gov/…/0001112520-25-000029-index.htm'처럼 줄인다(링크는 전체 주소)."""
    bare = re.sub(r"^https?://", "", url).rstrip("/")
    if len(bare) <= limit:
        return bare
    host, _, rest = bare.partition("/")
    return f"{host}/…/{rest.rsplit('/', 1)[-1]}"


class _Memo:
    def __init__(self, view: dict):
        self.v = view
        self.doc = Document()
        self._setup()

    # ---------------------------------------------------------- 문서 틀: 쪽, 글꼴, 스타일, 머리말·꼬리말
    def _setup(self) -> None:
        doc, v = self.doc, self.v
        sec = doc.sections[0]
        sec.page_width, sec.page_height = Cm(21.0), Cm(29.7)
        sec.left_margin = sec.right_margin = Cm(2.2)
        sec.top_margin, sec.bottom_margin = Cm(2.0), Cm(1.9)
        sec.header_distance, sec.footer_distance = Cm(1.0), Cm(0.9)

        styles = doc.styles
        # 문서 기본값: 맑은 고딕 9.5pt, 한국어, 한글 단어 단위 줄바꿈, 한글·영문 사이 자동 간격 없음
        defaults = styles.element.find(qn("w:docDefaults"))
        rpr = defaults.find(qn("w:rPrDefault")).find(qn("w:rPr"))
        _set_fonts(rpr)
        lang = rpr.find(qn("w:lang"))
        if lang is None:
            lang = OxmlElement("w:lang")
            rpr.append(lang)
        lang.set(qn("w:val"), "ko-KR")
        lang.set(qn("w:eastAsia"), "ko-KR")
        normal = styles["Normal"]
        normal.font.size = Pt(9.5)
        normal.font.color.rgb = _rgb(BODY)
        _set_fonts(normal.element.get_or_add_rPr())
        pf = normal.paragraph_format
        pf.space_before, pf.space_after, pf.line_spacing = Pt(0), Pt(4), 1.3
        ppr = normal.element.get_or_add_pPr()
        for tag in ("w:wordWrap", "w:autoSpaceDE", "w:autoSpaceDN"):
            _put(ppr, _el(tag, val=0))

        def para_style(name, size, *, bold=False, color=BODY, before=0, after=3, line=1.3, base="Normal"):
            st = styles[name] if name in styles else styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH)
            st.base_style = styles[base]
            st.font.size, st.font.bold = Pt(size), bold
            st.font.color.rgb = _rgb(color)
            st.font.italic = False
            _set_fonts(st.element.get_or_add_rPr())
            f = st.paragraph_format
            f.space_before, f.space_after, f.line_spacing = Pt(before), Pt(after), line
            return st

        h1 = para_style("Heading 1", 12.5, bold=True, color=INK, before=16, after=7, line=1.2)
        h1.paragraph_format.keep_with_next = True
        _put(h1.element.get_or_add_pPr(), self._border_xml("bottom", 6, RULE, space=3))
        h2 = para_style("Heading 2", 10.5, bold=True, color=INK, before=10, after=4, line=1.2)
        h2.paragraph_format.keep_with_next = True
        para_style("표 본문", 8.5, after=0, line=1.2)
        para_style("표 머리", 8, bold=True, color=TEXT2, after=0, line=1.15)
        para_style("주석", 8, color=TEXT3, after=2, line=1.25)
        self._font_table()

        cp = doc.core_properties
        cp.title = f"{v['doc_title']} — {v['manager']}"
        cp.subject = f"{v['quarters']} 정기 점검" if v["quarters"] else "정기 점검"
        cp.author = cp.last_modified_by = "DiliGent"
        cp.category, cp.language = v["doc_title"].replace(" 메모", ""), "ko-KR"
        cp.keywords = "DiliGent, 정기 점검, " + ("N-PORT, 펀드" if v["mode"] == "fund" else "위탁 계좌 자료" if v["mode"] == "account" else "13F")
        cp.comments = f"실행 번호 {v['run_id']}"
        now = datetime.now(timezone.utc).replace(microsecond=0, tzinfo=None)
        cp.created = cp.modified = now
        cp.revision = 1

        sec.different_first_page_header_footer = True
        sec.first_page_header.paragraphs[0].style = styles["주석"]  # 첫 쪽은 제목이 있으므로 머리말을 비운다
        head = sec.header.paragraphs[0]
        head.style = styles["주석"]
        head.paragraph_format.tab_stops.add_tab_stop(Cm(WIDTH), WD_TAB_ALIGNMENT.RIGHT)
        self._run(head, f"{v['doc_title']} · {v['manager']}", size=7.5, color=TEXT3)
        self._run(head, "\t내부 검토용", size=7.5, color=TEXT3, bold=True)
        _put(head._p.get_or_add_pPr(), self._border_xml("bottom", 4, RULE_SOFT, space=4))
        for footer in (sec.footer, sec.first_page_footer):
            p = footer.paragraphs[0]
            p.style = styles["주석"]
            p.paragraph_format.tab_stops.add_tab_stop(Cm(WIDTH), WD_TAB_ALIGNMENT.RIGHT)
            made = datetime.now(KST).date().isoformat()
            self._run(p, f"DiliGent · 실행 번호 {v['run_id']} · {made} 작성", size=7.5, color=TEXT3)
            self._run(p, "\t", size=7.5)
            self._field(p, "PAGE")
            self._run(p, " / ", size=7.5, color=TEXT3)
            self._field(p, "NUMPAGES")

    def _font_table(self) -> None:
        """글꼴 표에 맑은 고딕(영문 이름 Malgun Gothic, 한글 문자 집합)을 적어 영문판 Office 에서도 같은 글꼴을 찾게 한다."""
        part = self.doc.part
        ft = next((rel.target_part for rel in part.rels.values() if rel.reltype == RT.FONT_TABLE), None)
        if ft is None or not hasattr(ft, "_blob"):
            return
        root = etree.fromstring(ft.blob)
        w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
        font = etree.SubElement(root, f"{{{w}}}font", {f"{{{w}}}name": FONT})
        for tag, val in (("altName", FONT_EN), ("panose1", "020B0503020000020004"), ("charset", "81"),
                         ("family", "swiss"), ("pitch", "variable")):
            etree.SubElement(font, f"{{{w}}}{tag}", {f"{{{w}}}val": val})
        ft._blob = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)

    @staticmethod
    def _border_xml(side: str, size: int, color: str, space: int = 1):
        pbdr = OxmlElement("w:pBdr")
        pbdr.append(_el(f"w:{side}", val="single", sz=size, space=space, color=color))
        return pbdr

    # ---------------------------------------------------------- 글자
    def _run(self, p, text: str, *, size=None, color=None, bold=None, italic=None):
        r = p.add_run(text)
        if size is not None:
            r.font.size = Pt(size)
        if color:
            r.font.color.rgb = _rgb(color)
        if bold is not None:
            r.font.bold = bold
        if italic is not None:
            r.font.italic = italic
        return r

    def _rich(self, p, text: str, *, size=None, color=None, bold=False) -> None:
        """에이전트 글: **굵게**는 굵게, 근거 번호 묶음 (E21, E22)은 작고 옅게(근거 목록과 짝지어 읽는 표식)."""
        ev_size = (size or 9.5) - 1.5
        for part in re.split(r"(\*\*[^*]+\*\*)", text or ""):
            if not part:
                continue
            b = bold
            if part.startswith("**") and part.endswith("**") and len(part) > 4:
                part, b = part[2:-2], True
            for seg in _EV_GROUP.split(part):
                if not seg:
                    continue
                if _EV_GROUP.fullmatch(seg):
                    self._run(p, seg, size=ev_size, color=TEXT3)
                else:
                    self._run(p, seg, size=size, color=color, bold=b or None)

    def _field(self, p, instr: str) -> None:
        r = self._run(p, "", size=7.5, color=TEXT3)
        for el in (_el("w:fldChar", fldCharType="begin"), None, _el("w:fldChar", fldCharType="separate"), "1",
                   _el("w:fldChar", fldCharType="end")):
            if el is None:
                t = OxmlElement("w:instrText")
                t.set(qn("xml:space"), "preserve")
                t.text = f" {instr} "
                r._r.append(t)
            elif isinstance(el, str):
                t = OxmlElement("w:t")
                t.text = el
                r._r.append(t)
            else:
                r._r.append(el)

    def _link(self, p, url: str, text: str, size: float = 7.5) -> None:
        r_id = p.part.relate_to(url, RT.HYPERLINK, is_external=True)
        h = OxmlElement("w:hyperlink")
        h.set(qn("r:id"), r_id)
        r = OxmlElement("w:r")
        rpr = OxmlElement("w:rPr")
        rpr.append(_el("w:color", val=LINK))
        rpr.append(_el("w:sz", val=int(size * 2)))
        r.append(rpr)
        t = OxmlElement("w:t")
        t.text = text
        t.set(qn("xml:space"), "preserve")
        r.append(t)
        h.append(r)
        p._p.append(h)

    def para(self, text: str = "", style: str | None = None, *, size=None, color=None, bold=False, rich=True,
             after=None, before=None, keep=False, indent=None, align=None):
        p = self.doc.add_paragraph(style=style)
        if text:
            (self._rich if rich else self._run)(p, text, size=size, color=color, bold=bold)
        f = p.paragraph_format
        if after is not None:
            f.space_after = Pt(after)
        if before is not None:
            f.space_before = Pt(before)
        if keep:
            f.keep_with_next = True
        if indent is not None:
            f.left_indent = Cm(indent)
        if align:
            p.alignment = align
        return p

    def heading(self, text: str, level: int = 1):
        return self.doc.add_paragraph(text, style=f"Heading {level}")

    def spacer(self, pt: float = 4):
        """정확히 pt 높이의 빈 줄. 표와 표 사이에 꼭 둔다(붙어 있으면 Word 가 한 표로 합쳐 그린다)."""
        p = self.doc.add_paragraph()
        f = p.paragraph_format
        f.space_before = f.space_after = Pt(0)
        f.line_spacing = Pt(pt)
        return p

    # ---------------------------------------------------------- 표
    def table(self, widths: list[float], *, header: list[str] | None = None, rules=True, inner=True, box=None,
              fill=None, left_bar=None, pad=(70, 110)):
        """선만 가는 기관 문서 표: 위 굵은 선, 아래 선, 행 사이 옅은 선, 세로선 없음. box 를 주면 사방 테두리 상자,
        left_bar 를 주면 왼쪽에 굵은 색 막대(권고·알림 상자)."""
        t = self.doc.add_table(rows=1 if header else 0, cols=len(widths))
        t.alignment = WD_TABLE_ALIGNMENT.LEFT
        t.autofit = False
        tbl_pr = t._tbl.tblPr
        _put(tbl_pr, _el("w:tblW", w=int(sum(widths) * 567), type="dxa"))

        def edge(side, sz, color):
            return _el(f"w:{side}", val="single", sz=sz, space=0, color=color)

        def none(side):
            return _el(f"w:{side}", val="nil")

        if box:
            sides = {s: edge(s, 4, box) for s in ("top", "left", "bottom", "right")}
        else:
            sides = {"top": edge("top", 8, INK) if rules else none("top"), "left": none("left"),
                     "bottom": edge("bottom", 6, RULE) if rules else none("bottom"), "right": none("right")}
        sides["insideH"] = edge("insideH", 4, RULE_SOFT) if inner and not box else none("insideH")
        sides["insideV"] = none("insideV")
        if left_bar:
            sides["left"] = edge("left", 24, left_bar)
        borders = OxmlElement("w:tblBorders")
        for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
            borders.append(sides[side])
        _put(tbl_pr, borders)
        mar = OxmlElement("w:tblCellMar")
        for side, val in (("top", pad[0]), ("left", pad[1]), ("bottom", pad[0]), ("right", pad[1])):
            mar.append(_el(f"w:{side}", w=val, type="dxa"))
        _put(tbl_pr, mar)
        grid = t._tbl.tblGrid
        for i, gc in enumerate(grid.findall(qn("w:gridCol"))):
            gc.set(qn("w:w"), str(int(widths[i] * 567)))
        self._widths = widths
        self._fill = fill
        if header:
            row = t.rows[0]
            self._row_props(row, header=True)
            for i, text in enumerate(header):
                c = row.cells[i]
                self._cell_setup(c, i, FILL)
                c.paragraphs[0].style = self.doc.styles["표 머리"]
                self._run(c.paragraphs[0], text)
        return t

    def _row_props(self, row, header=False, cant_split=True) -> None:
        tr_pr = row._tr.get_or_add_trPr()
        if cant_split:
            _put(tr_pr, _el("w:cantSplit"))
        if header:
            _put(tr_pr, _el("w:tblHeader"))

    def _cell_setup(self, cell, i: int, fill: str | None = None) -> None:
        cell.width = Cm(self._widths[i])
        cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.TOP
        fill = fill or self._fill
        if fill:
            _put(cell._tc.get_or_add_tcPr(), _el("w:shd", val="clear", color="auto", fill=fill))

    def row(self, t, cells: list, *, fills: dict | None = None, cant_split=True):
        """cells: 글(str) 또는 칸에 그리는 함수(cell → None)"""
        row = t.add_row()
        self._row_props(row, cant_split=cant_split)
        for i, val in enumerate(cells):
            c = row.cells[i]
            self._cell_setup(c, i, (fills or {}).get(i))
            p = c.paragraphs[0]
            p.style = self.doc.styles["표 본문"]
            if callable(val):
                val(c)
            elif val:
                self._rich(p, str(val))
        return row

    # ---------------------------------------------------------- 본문
    def build(self) -> bytes:
        v = self.v
        self._title()
        n = 0

        def section(title):
            nonlocal n
            n += 1
            self.heading(f"{n}. {title}")

        section("점검 결론")
        self._conclusion()
        if v.get("performance"):
            section("성과와 요인")
            self._performance()
        if v.get("composition"):
            section(COMPOSITION_TITLE)
            self._composition()
        section("가정 점검")
        self._assumptions()
        section("반대 측 검증을 거쳐 남은 신호")
        self._signals()
        section("버린 신호")
        self._discarded()
        if v["changes"]:
            section("지난 점검 대비 변화")
            self._changes()
        section("추가 질의")
        self._questions()
        if v["next_steps"]:
            section("다음 단계")
            for s in v["next_steps"]:
                self._bullet(s)
        section("방법과 한계")
        self._limits()
        self.doc.add_page_break()
        self.heading("부록 1. 근거 자료")
        self._evidence()
        if any(a["definition"] for a in v["assumptions"]):
            self.heading("부록 2. 지표 정의")
            self._definitions()
        buf = io.BytesIO()
        self.doc.save(buf)
        return buf.getvalue()

    def _title(self) -> None:
        v = self.v
        fund = v.get("mode") == "fund"
        p = self.para(after=2)
        self._run(p, v["doc_title"], size=18, bold=True, color=INK)
        sub = " · ".join(x for x in (v["manager"], v["quarters"]) if x)
        p = self.para(after=8)
        self._run(p, sub, size=11, color=TEXT2)
        _put(p._p.get_or_add_pPr(), self._border_xml("bottom", 12, NAVY, space=6))

        def period(cell):
            p = cell.paragraphs[0]
            self._run(p, v["quarters"] or "확인되지 않음")
            if v["quarters"]:
                q = cell.add_paragraph(style="표 본문")
                self._run(q, f"{v['period_old']} → {v['period_new']} {'보고 기준일' if fund else '분기말'}", size=7.5, color=TEXT3)

        rows = [(v["subject_label"], v["manager"], "비교 공시" if fund else "비교 분기", period),
                ("기준 시점", v["as_of_text"], "점검 실행", f"{v['created_text']} (한국 시각)" if v["created_text"] else DASH),
                ("실행 번호", v["run_id"] or DASH, "자료 출처", v["data_source"])]
        ids = " · ".join(x for x in ((f"시리즈 ID {v['series_id']}" if v.get("series_id") else "",
                                      f"등록 법인 CIK {v['registrant_cik']}" if v.get("registrant_cik") else "",
                                      f"투자자문사 CRD {v['crd']}" if v["crd"] else "") if fund else
                                     (f"SEC CIK {v['cik']}" if v["cik"] else "", f"IAPD CRD {v['crd']}" if v["crd"] else "")) if x)
        t = self.table([2.3, 5.6, 2.2, 6.5], rules=False, inner=False, pad=(30, 0))
        for a, b, c, d in rows:
            self.row(t, [lambda cell, a=a: self._run(cell.paragraphs[0], a, color=TEXT3), b,
                         lambda cell, c=c: self._run(cell.paragraphs[0], c, color=TEXT3), d])
        extra = [("위탁 가이드라인", " · ".join(v["mandate"]) or "입력 없음")]
        if v.get("account"):  # 계좌 파일 점검: 담당자가 함께 고른 등록 운용사(없으면 그렇게 적는다)
            extra.insert(0, ("운용사", v["account"]["manager"] or "고르지 않음(운용사 단위 자료 없이 점검)"))
        if v.get("typed_name"):
            extra.insert(0, ("입력한 이름", f"{v['typed_name']} → {v['manager']}(점검한 13F 제출 법인)"))
        if ids:
            extra.append(("식별 번호", ids))
        for a, b in extra:
            r = self.row(t, [lambda cell, a=a: self._run(cell.paragraphs[0], a, color=TEXT3), b, "", ""])
            r.cells[1].merge(r.cells[3])
        if v.get("account"):
            self._notice(f"{L.ACCOUNT_SOURCE}로 점검한 결과입니다. 보유내역 수치는 담당자가 올린 파일의 이 계좌 한 개 값이며, "
                         "13F(운용사 전체) 수치가 아닙니다. 파일이 수탁은행 원장과 같은지는 이 점검이 확인하지 않았습니다."
                         + (" 올린 파일은 시연용 예시 파일(가상 계좌)입니다." if v["account"]["sample"] else ""),
                         "warn" if v["account"]["sample"] else "info")
        if v["synthetic"]:
            self._notice("개발용 가상 데이터로 실행한 결과입니다. 실존 운용사·종목과 무관합니다.", "warn")
        if v["status"] != "completed":
            self._notice(f"이 점검은 끝까지 진행되지 않았습니다({v['status_label'] or '미완료'}). 요약 보고서가 없을 수 있으며, "
                         "아래에는 그때까지 모은 가정·수치·근거를 담았습니다.", "bad")

    def _notice(self, text: str, tone: str, bold: bool = True) -> None:
        fg, _, bar = TONE[tone]
        self.spacer(6)
        t = self.table([WIDTH], rules=False, inner=False, fill=TINT[tone], left_bar=bar, pad=(80, 140))
        self.row(t, [lambda c: self._run(c.paragraphs[0], text, size=8.5, color=fg, bold=bold)])
        self.spacer(2)

    def _conclusion(self) -> None:
        v = self.v
        if not v["has_brief"]:
            self.para("요약 보고서가 만들어지지 않아 권고가 없습니다. 실행이 끝까지 진행되지 않았습니다.", color=TEXT2)
            return
        fg, _, bar = TONE[v["recommendation_tone"]]
        t = self.table([WIDTH], rules=False, inner=False, fill=TINT[v["recommendation_tone"]], left_bar=bar, pad=(110, 200))

        def body(cell):
            p = cell.paragraphs[0]
            p.paragraph_format.space_after = Pt(4)
            self._run(p, "권고  ", size=8.5, color=fg, bold=True)
            self._run(p, v["recommendation"] or "권고 없음", size=15, color=fg, bold=True)
            if v["headline"]:
                p = cell.add_paragraph(style="Normal")
                p.paragraph_format.space_after = Pt(4)
                self._rich(p, v["headline"], size=11, color=INK, bold=True)
            for chunk in [x for x in re.split(r"\n\s*\n|\n", v["summary"]) if x.strip()] or [v["recommendation_blurb"]]:
                p = cell.add_paragraph(style="Normal")
                p.paragraph_format.space_after = Pt(2)
                self._rich(p, chunk.strip(), size=9.5, color=BODY)
            if v.get("rule_check"):
                p = cell.add_paragraph(style="Normal")
                p.paragraph_format.space_before = Pt(4)
                self._run(p, v["rule_check"], size=8.5, color=fg if "다르게" in v["rule_check"] else BODY)

        self.row(t, [body])
        self.spacer(8)
        c, top, g = v["counts"], v["top_signals"], v["grounding"]
        kpis = [(f"{len(v['assumptions'])}개", "가정의 최종 판정"),
                (f"{len(top)}건", L.REMAINING_SIGNALS),
                _grounding_kpi(g),
                (f"{len(v['questions'])}건", "투자자문사에 물을 추가 질의" if v.get("mode") == "fund" else "운용사에 물을 추가 질의")]
        t = self.table([5.6, 3.6, 3.8, 3.6], rules=True, inner=False, pad=(70, 110))

        def kpi(value, label, tally=False, sub=""):
            def draw(cell):
                p = cell.paragraphs[0]
                self._run(p, value, size=13, bold=True, color=INK)
                q = cell.add_paragraph(style="표 본문")
                self._run(q, label, size=7.5, color=TEXT3)
                if sub:  # 남은 신호의 방향별 개수(화면 권고 카드 타일과 같은 표기)
                    self._run(cell.add_paragraph(style="표 본문"), sub, size=7.5, color=TEXT2)
                if tally:  # 상태별 개수: 0이 아닌 나쁜 상태만 색으로
                    q = cell.add_paragraph(style="표 본문")
                    for i, k in enumerate(L.ASSUMPTION_STATUS_ORDER):
                        st = L.ASSUMPTION_STATUS[k]
                        hot = bool(c[k]) and k != "HOLDS"
                        if i:
                            self._run(q, " · ", size=7.5, color=TEXT3)
                        self._run(q, f"{st['label']} {c[k]}", size=7.5, color=TONE[st["tone"]][0] if hot else TEXT2, bold=hot)
            return draw

        self.row(t, [kpi(*kpis[0], tally=True), kpi(*kpis[1], sub=v.get("signal_split") or "")] + [kpi(a, b) for a, b in kpis[2:]])

    def _performance(self) -> None:
        """펀드 모드: 코드가 만든 성과(최근 1년, 없으면 점검 구간 · 벤치마크 대비)와 요인, 에이전트의 해석. 숫자 칸은 화면 performance.js 와
        같은 이름·값이다(fund_kpis): 최근 1년이 없는 펀드는 점검 구간으로, 같은 지수를 따르는 ETF 와 견주면 추적 차이로 적는다."""
        p = self.v["performance"]
        fk = fund_kpis(p)
        t = self.table([4.15, 4.15, 4.15, 4.15], rules=True, inner=False, pad=(70, 110))

        def kpi(label, value, sub, tone):
            def draw(cell):
                self._run(cell.paragraphs[0], value, size=13, bold=True, color=TONE[tone][0] if tone else INK)
                self._run(cell.add_paragraph(style="표 본문"), label, size=7.5, color=TEXT3)
                if sub:
                    self._run(cell.add_paragraph(style="표 본문"), sub, size=7, color=TEXT3)
            return draw

        self.row(t, [kpi(*x) for x in fk["kpis"]])
        basis = (f"{p['fund']} · 같은 {p['index']}를 따르는 {p['bench_short']}와 비교" if fk["same_index"]
                 else f"{p['fund']} · {p['benchmark']}와 비교") + " · 보수 차감 후 총수익률"
        self.para(basis, "주석", before=3)
        line = fund_window_text(p)
        if line:
            self.para(line, size=9, color=TEXT2, before=6, after=1)
        if p["selection"]:
            self.para(f"벤치마크를 고른 이유: {p['selection']}.", "주석")
        if p["texts"]:
            self.heading("에이전트의 해석", 2)
            for name, text in p["texts"]:
                self._run(self.para(keep=True, after=1, before=3), name, bold=True, color=INK)
                self.para(text, size=9, indent=0.5, after=2)
        # 기여·부진 종목은 다음 절(구성 변화와 기여 종목)이 같은 숫자를 더 자세히 싣는다. 그 절이 없는 예전 실행만 여기에 표로
        rows = [] if p.get("movers_below") else [("상위", x) for x in p["top"]] + [("하위", x) for x in p["bottom"]]
        if rows:
            self.heading("기여도 상위·하위 종목", 2)
            t = self.table([1.2, 5.4, 3.8, 2.0, 2.0, 2.2], header=["구분", "종목", "업종", "직전 비중", "수익률", "기여도"])
            for side, x in rows:
                self.row(t, [side, f"{x['issuer']} {x['ticker']}".strip(), x["sector"] or DASH, L.pct(x["weight_old"]),
                             L.pct(x["return_pct"], signed=True), L.pp(x["contribution_pp"])])
            self.spacer(4)
        for f in p["factors"]:
            self._bullet(f)

    def _composition(self) -> None:
        """펀드 모드: 두 공시 사이 새로 편입·편출된 종목, 비중이 가장 크게 바뀐 종목, 수익률에 더하고 뺀 종목, 공개 지연
        (화면 요약 보고서의 '구성 변화와 기여 종목'과 같은 제목·숫자). 비교한 구간이 여럿이면 구간마다 소제목을 단다."""
        cv = self.v["composition"]
        if not cv["segments"]:
            self.para(cv["unavailable"], color=TEXT2)
            return
        many = len(cv["segments"]) > 1

        def sub(text: str, before: float = 8) -> None:  # 구간이 하나면 소제목, 여럿이면 구간 소제목 아래의 굵은 줄
            if many:
                self._run(self.para(keep=True, before=before, after=1), text, size=10, bold=True, color=INK)
            else:
                self.heading(text, 2)

        for seg in cv["segments"]:
            if many:
                self.heading(" · ".join(x for x in (seg["label"], seg["range"]) if x), 2)
            self.para(seg["basis"] + (f" · 근거 {seg['evidence_id']}" if seg["evidence_id"] else ""), "주석", after=4)
            t = self.table([4.15, 4.15, 4.15, 4.15], rules=True, inner=False, pad=(70, 110))

            def kpi(label, value, note):
                def draw(cell):
                    self._run(cell.paragraphs[0], value, size=12, bold=True, color=INK)
                    self._run(cell.add_paragraph(style="표 본문"), label, size=7.5, color=TEXT3)
                    if note:
                        self._run(cell.add_paragraph(style="표 본문"), note, size=7.5, color=TEXT2)
                return draw

            self.row(t, [kpi(*k) for k in seg["kpis"]])
            if seg["lines"]:
                sub("한눈에 보기")
                if seg["check_text"]:
                    self.para(seg["check_text"], "주석", keep=True, after=2)
                for line in seg["lines"]:
                    self._bullet(line)
            for b in seg["blocks"]:
                sub(b["title"] + (f" {L.num(b['count'])}개" if _isnum(b.get("count")) else ""))
                if b["caption"]:
                    self.para(b["caption"], "주석", keep=bool(b["rows"]), after=3)
                if not b["rows"]:
                    self.para(b["empty"], size=9, color=TEXT3)
                    continue
                self._composition_table(b)
            if seg["code_changes"]:
                self.para("종목코드나 법인 형태가 바뀐 것으로 보여 편입·편출로 세지 않은 종목: " + ", ".join(seg["code_changes"]),
                          "주석", before=4)
            if seg["lag"]:
                self._notice(" ".join(x for x in (seg["lag"], seg["lag_sub"]) if x), "info", bold=False)
            if seg["caveats"]:
                sub("계산 방법과 한계", before=6)
                for text in seg["caveats"]:
                    self._bullet(text, size=8.5, color=TEXT2)

    def _composition_table(self, b: dict) -> None:
        """구성 변화 한 덩어리의 표. 비중 변화·기여도는 화면처럼 늘거나 더하면 초록, 줄거나 빼면 빨강."""
        def signed(v, fmt):
            tone = None if not _isnum(v) or abs(v) < 0.00005 else ("good" if v > 0 else "bad")
            return lambda c: self._run(c.paragraphs[0], fmt(v), bold=True, color=TONE[tone][0] if tone else INK)

        name = lambda x: (lambda c: self._run(c.paragraphs[0], x["name"] or DASH, color=INK))  # noqa: E731
        key = b["key"]
        if key in ("added", "removed"):
            field, head = ("weight_new", "이번 비중") if key == "added" else ("weight_old", "직전 비중")
            t = self.table([11.0, 2.4, 3.2], header=["종목", "티커", head])
            for x in b["rows"]:
                self.row(t, [name(x), x["ticker"] or DASH, _w2(x.get(field))])
        elif key in ("increases", "decreases"):
            t = self.table([5.6, 1.7, 2.1, 2.1, 2.1, 3.0], header=["종목", "티커", "직전 비중", "이번 비중", "비중 변화", "원인"])
            for x in b["rows"]:
                self.row(t, [name(x), x["ticker"] or DASH, _w2(x.get("weight_old")), _w2(x.get("weight_new")),
                             signed(x.get("weight_change_pp"), _pp2), x.get("cause") or DASH])
        else:
            t = self.table([7.4, 1.8, 2.4, 2.5, 2.5], header=["종목", "티커", "직전 비중", "종목 수익률", "기여도"])
            for x in b["rows"]:
                self.row(t, [name(x), x["ticker"] or DASH, _w2(x.get("weight_old")), _signed1(x.get("return_pct")),
                             signed(x.get("contribution_pp"), _pp2)])
        self.spacer(4)

    def _assumptions(self) -> None:
        v = self.v
        if v["thesis"]:
            t = self.table([WIDTH], rules=False, inner=False, box=RULE_SOFT, fill=FILL_SOFT, pad=(90, 160))

            def thesis(cell):
                p = cell.paragraphs[0]
                p.paragraph_format.space_after = Pt(3)
                self._run(p, v.get("thesis_label") or "담당자가 입력한 선정 논리", size=8, bold=True, color=TEXT2)
                if v.get("thesis_note"):
                    self._run(p, f"   {v['thesis_note']}", size=7.5, color=TEXT3)
                if v["hypothetical"]:
                    self._run(p, "   시연용 가상 작성", size=7.5, bold=True, color=TONE["warn"][0])
                body = _prospectus_body(v["thesis"]) if v.get("thesis_from_prospectus") else v["thesis"]
                for line in [x for x in body.splitlines() if x.strip()]:
                    q = cell.add_paragraph(style="표 본문")
                    q.paragraph_format.space_after = Pt(1)
                    self._run(q, line.strip(), size=8.5, color=BODY)

            self.row(t, [thesis])
        n = len(v["assumptions"])
        if not n:
            self.para("이 실행에는 선정 논리를 나눈 가정이 기록되지 않았습니다.", color=TEXT2, before=6)
            return
        st = v.get("staff")
        who = f"({st['reviewer']})" if st and st["reviewer"] else ""
        lead = (f"담당자{who}가 기준을 확인해 확정한 가정 {n}개로 점검했습니다." if st
                else f"담당자가 확정한 가정 {n}개로 점검했습니다." if v["assumption_source"] == "담당자가 확정한 가정"
                else f"투자설명서의 투자 목표·전략을 점검할 수 있는 가정 {n}개로 나눴습니다." if v.get("thesis_from_prospectus")
                else f"선정 논리를 점검할 수 있는 가정 {n}개로 나눴습니다.")
        scope = "이 펀드의 N-PORT" if v.get("mode") == "fund" else "운용사 전체"
        figures = "올린 계좌 파일의 수치(이 계좌 한 개)" if v.get("mode") == "account" else f"공시 수치({scope})"
        self.para(lead + f" 수치 점검은 코드가 {figures}를 가정의 기준과 비교한 결과이고, 최종 판정은 에이전트가 "
                  "조사와 반대 측 검증을 거쳐 내린 결론입니다.", before=8, after=5, color=TEXT2, size=9)
        if st and (st["changes"] or st["excluded"]):
            t = self.table([2.7, 13.9], rules=True, inner=True, pad=(60, 100))

            def label(text):
                return lambda c: self._run(c.paragraphs[0], text, size=8, bold=True, color=TEXT2)

            if st["changes"]:
                self.row(t, [label("담당자가 바꾼 값"), "\n".join(st["changes"])])
            if st["excluded"]:
                self.row(t, [label("담당자가 뺀 가정"), ", ".join(st["excluded"])])
            if st["at"]:
                self.row(t, [label("확정 시각"), st["at"] + (f" · {st['reviewer']}" if st["reviewer"] else "")])
            self.spacer(4)
        t = self.table([1.0, 5.6, 4.2, 2.0, 1.9, 1.9], header=["번호", "가정", "지표 · 기준", "측정값", "수치 점검", "최종 판정"])
        for a in v["assumptions"]:
            def name(cell, a=a):
                p = cell.paragraphs[0]
                self._run(p, a["title"], bold=True, color=INK)
                if a["statement"] and a["statement"] != a["title"]:
                    q = cell.add_paragraph(style="표 본문")
                    self._rich(q, a["statement"], size=7.5, color=TEXT2)

            def crit(cell, a=a):
                p = cell.paragraphs[0]
                self._run(p, a["metric_label"], size=7.5, color=TEXT2)
                q = cell.add_paragraph(style="표 본문")
                self._run(q, a["criterion"])
                if a["criterion_origin"]:
                    tone = "good" if a["criterion_origin"] == "담당자 확정" else "warn"
                    self._run(q, f"  {a['criterion_origin']}", size=7.5, bold=True, color=TONE[tone][0])

            def status(text, tone, bold):
                return lambda cell: self._run(cell.paragraphs[0], text or DASH, color=TONE[tone][0], bold=bold)

            fills = {5: TONE[a["tone"]][1]} if a["status_code"] in ("BROKEN", "WEAKENED", "UNVERIFIABLE") else None
            self.row(t, [lambda c, a=a: self._run(c.paragraphs[0], a["id"], color=TEXT3), name, crit,
                         lambda c, a=a: self._run(c.paragraphs[0], a["value_text"], bold=True, color=INK),
                         status(a["check"], a["check_tone"], False), status(a["status"], a["tone"], True)], fills=fills)

        self.heading("가정별 판정 사유", 2)
        rank = {k: i for i, k in enumerate(L.ASSUMPTION_STATUS_ORDER)}
        for a in sorted(v["assumptions"], key=lambda a: rank.get(a["status_code"], 9)):
            p = self.para(keep=True, after=1, before=3)
            self._run(p, f"{a['id']}  ", size=8.5, color=TEXT3)
            self._run(p, a["title"], bold=True, color=INK)
            if a["status"]:
                self._run(p, f"  {a['status']}", bold=True, color=TONE[a["tone"]][0])
            if a["summary"]:
                self.para(a["summary"], size=9, indent=0.5, after=1)
            elif not a["status"]:
                self.para("최종 판정이 없습니다.", size=9, color=TEXT3, indent=0.5, after=1)
            if a["insight"]:
                self.para(a["insight"], "주석", indent=0.5, after=3)

    def _signals(self) -> None:
        v = self.v
        if not v["has_brief"]:
            self.para("요약 보고서가 없어 정리된 신호가 없습니다.", color=TEXT2)
            return
        if not v["top_signals"]:
            self.para("반대 측 검증을 거쳐 남은 신호가 없습니다. 가정별 판정은 2장에 있습니다.", color=TEXT2)
            return
        limit = "N-PORT의 한계" if v.get("mode") == "fund" else "계좌 파일의 한계" if v.get("mode") == "account" else "13F의 한계"
        split = f"({v['signal_split']})" if v.get("signal_split") else ""
        self.para(f"반대 측 에이전트가 판정마다 다른 설명(주가 효과, 분할, 정정 공시, {limit}, 일시 현상 등)을 따져 본 뒤 남은 "
                  f"신호 {len(v['top_signals'])}건입니다{split}. 어긋나는 신호뿐 아니라 뒷받침하거나 판단을 보류한 신호도 방향과 함께 "
                  "남깁니다. 영향이 큰 순서로 놓았습니다.", size=9, color=TEXT2, after=4)
        for s in v["top_signals"]:
            p = self.para(keep=True, before=8, after=1)
            self._run(p, f"{s['rank']}  ", size=11, bold=True, color=TEXT3)
            self._rich(p, s["headline"], size=11, bold=True, color=INK)
            meta = [x for x in (s["id"], s["kind"]) if x]
            p = self.para(keep=True, after=4, indent=0.55)
            self._run(p, " · ".join(meta), size=8, color=TEXT3)
            if s["direction"]:
                self._run(p, "   " + s["direction"], size=8, bold=True, color=TONE[s["direction_tone"]][0])
            if s["assumptions"]:
                self._run(p, "   관련 가정 ", size=8, color=TEXT3)
                self._run(p, ", ".join(s["assumptions"]), size=8, color=BODY)
            t = self.table([2.7, 13.9], rules=True, inner=True, pad=(60, 100))
            label = lambda text: (lambda c: self._run(c.paragraphs[0], text, size=8, bold=True, color=TEXT2))  # noqa: E731
            if s["why"]:
                self.row(t, [label("왜 중요한가"), s["why"]], cant_split=False)

            def red(cell, s=s):
                p = cell.paragraphs[0]
                fg = TONE["accent"][0]
                head = [x for x in (s["redteam"], s["impact"]) if x]
                if head:
                    self._run(p, " · ".join(head), bold=True, color=fg)
                    p = cell.add_paragraph(style="표 본문")
                if s["redteam_note"]:
                    self._rich(p, s["redteam_note"])
                if s["checks"]:
                    q = cell.add_paragraph(style="표 본문")
                    q.paragraph_format.space_before = Pt(2)
                    self._run(q, f"따져 본 반박 {len(s['checks'])}가지: ", size=7.5, bold=True, color=TEXT3)
                    self._run(q, " · ".join(s["checks"]), size=7.5, color=TEXT3)
                if s["flags"]:
                    q = cell.add_paragraph(style="표 본문")
                    self._run(q, "찾은 추론 오류: ", size=7.5, bold=True, color=TEXT3)
                    self._run(q, " · ".join(s["flags"]), size=7.5, color=TEXT3)

            if s["redteam"] or s["redteam_note"] or s["checks"]:
                self.row(t, [label("반대 측 검증"), red], cant_split=False)
            if s["review_question"]:
                q = s["review_question"] + (f" (근거 {s['review_evidence_id']})" if s["review_evidence_id"] else "")
                self.row(t, [label("승인 전 확인할 질문"), q])
            if s["evidence_ids"]:
                self.row(t, [label("근거 자료"), ", ".join(s["evidence_ids"])])
            rv = s["review"]
            if rv["decision"] or rv["memo"]:
                saved = " ".join(x for x in (rv["at"], rv["reviewer"], "저장") if x) if rv["at"] or rv["reviewer"] else ""
                text = " · ".join(x for x in (rv["decision"], rv["memo"], saved) if x)

                def review_cell(cell, text=text, rv=rv):
                    self._rich(cell.paragraphs[0], text)
                    if len(rv["history"]) > 1:  # 결정·메모를 바꾼 적이 있으면 앞의 기록도 짧게 남긴다(검토 기록 전체는 표에 있다)
                        q = cell.add_paragraph(style="표 본문")
                        steps = " → ".join(" ".join(x for x in (h["at"][5:], h["reviewer"], h["decision"]) if x)
                                           for h in rv["history"])
                        self._run(q, f"검토 기록 {len(rv['history'])}건: {steps}", size=7.5, color=TEXT3)

                self.row(t, [label("담당자 검토"), review_cell])

    def _discarded(self) -> None:
        v = self.v
        if not v["discarded"]:
            self.para("이번 점검에서 버린 신호는 없습니다." if v["has_brief"] else "요약 보고서가 없어 정리된 신호가 없습니다.", color=TEXT2)
            return
        self.para("조사 에이전트가 선정 논리와 무관하다고 보거나 반대 측 검증에서 걸러진 신호입니다. 숨기지 않고 이유와 함께 남깁니다.",
                  size=9, color=TEXT2, after=4)
        t = self.table([1.1, 4.6, 3.3, 7.6], header=["번호", "신호", "판정", "버린 이유"])
        for d in v["discarded"]:
            def verdicts(cell, d=d):
                p = cell.paragraphs[0]
                self._run(p, "조사 ", size=7.5, color=TEXT3)
                self._run(p, d["judgment"] or DASH)
                q = cell.add_paragraph(style="표 본문")
                self._run(q, "반대 측 ", size=7.5, color=TEXT3)
                self._run(q, d["redteam"] or DASH)

            self.row(t, [lambda c, d=d: self._run(c.paragraphs[0], d["id"], color=TEXT3),
                         lambda c, d=d: self._run(c.paragraphs[0], d["title"], bold=True, color=INK), verdicts, d["reason"]],
                     cant_split=False)

    def _changes(self) -> None:
        v = self.v
        prev = v["previous"]
        if prev and prev.get("date"):
            rec = f", 권고 {prev['recommendation']}" if prev.get("recommendation") else ""
            self.para(f"지난 점검: {prev['date']}(실행 번호 {prev['run_id']}{rec}). 상태가 바뀐 가정만 적습니다.",
                      size=9, color=TEXT2, after=4)
        t = self.table([4.4, 3.6, 8.6], header=["가정", "지난 점검 → 이번", "무엇이 달라졌나"])
        for c in v["changes"]:
            def move(cell, c=c):
                p = cell.paragraphs[0]
                self._run(p, c["previous"] or DASH, color=TONE[c["previous_tone"]][0])
                self._run(p, " → ", color=TEXT3)
                self._run(p, c["current"] or DASH, bold=True, color=TONE[c["current_tone"]][0])

            self.row(t, [lambda cell, c=c: self._run(cell.paragraphs[0], c["assumption"] or DASH, bold=True, color=INK), move, c["note"]])

    def _questions(self) -> None:
        v = self.v
        qs = v["questions"]
        if not qs:
            self.para("운용사에 물을 추가 질의가 없습니다." if v["has_brief"] else "요약 보고서가 없어 정리된 추가 질의가 없습니다.",
                      color=TEXT2)
            return
        must = sum(1 for q in qs if q["must"])
        basis = "올린 계좌 자료만으로" if v.get("mode") == "account" else "공시만으로"
        lead = f"{basis} 확인할 수 없는 것을 운용사 면담에서 물을 질문 {len(qs)}개로 정리했습니다"
        lead += f"(필수 {must}개)." if must else "."
        self.para(lead + " 답변을 받으면 해당 가정의 판정을 다시 확인합니다.", size=9, color=TEXT2, after=5)
        for q in qs:
            p = self.para(keep=True, after=1, before=4)
            f = p.paragraph_format
            f.left_indent, f.first_line_indent = Cm(0.8), Cm(-0.8)
            f.tab_stops.add_tab_stop(Cm(0.8))
            self._run(p, f"{q['n']}\t", bold=True, color=TEXT3)
            if q["priority"]:  # 우선순위는 색 대신 굵기로(필수는 진하게, 권장·마무리 질문은 옅게)
                self._run(p, f"[{q['priority']}] ", size=8.5, bold=True, color=INK if q["must"] else TEXT3)
            self._rich(p, q["question"], color=INK)
            if q["reason"]:
                p = self.para(size=8.5, indent=0.8, after=1, keep=bool(q["assumption"] or q["signal"]))
                self._run(p, "질의 배경  ", size=7.5, bold=True, color=TEXT3)
                self._rich(p, q["reason"], size=8.5, color=TEXT2)
            tags = []
            if q["assumption"]:
                tags.append(f"관련 가정 {q['assumption']}" + (f"({q['assumption_status']})" if q["assumption_status"] else ""))
            if q["signal"]:
                tags.append(f"관련 신호 {q['signal']}")
            if tags:
                self.para(" · ".join(tags), "주석", indent=0.8, after=3)

    def _bullet(self, text: str, size=9.0, color=BODY, style=None) -> None:
        p = self.para(style=style, after=2)
        f = p.paragraph_format
        f.left_indent, f.first_line_indent = Cm(0.45), Cm(-0.3)
        self._run(p, "•  ", size=size, color=TEXT3)
        self._rich(p, text, size=size, color=color)

    def _limits(self) -> None:
        v = self.v
        t = self.table([WIDTH], rules=False, inner=False, box=RULE, fill=FILL_SOFT, pad=(100, 170))

        def box(cell):
            first = True
            for line in v["limits"]:
                p = cell.paragraphs[0] if first else cell.add_paragraph(style="표 본문")
                first = False
                f = p.paragraph_format
                f.left_indent, f.first_line_indent, f.space_after = Cm(0.4), Cm(-0.3), Pt(3)
                self._run(p, "•  ", size=8.5, color=TEXT3)
                self._run(p, line, size=8.5, color=BODY)

        self.row(t, [box])
        p = self.para(before=10, after=0)
        _put(p._p.get_or_add_pPr(), self._border_xml("top", 4, RULE_SOFT, space=6))
        self._run(p, "고지  ", size=7.5, bold=True, color=TEXT3)
        self._run(p, v["disclaimer"], size=7.5, color=TEXT3)

    def _evidence(self) -> None:
        v = self.v
        rows = v["evidence"]
        if not rows:
            self.para("이 실행에는 저장된 근거 자료가 없습니다.", color=TEXT2)
            return
        self.para("본문의 (E번호)는 이 목록의 근거 자료를 가리킵니다. 코드가 계산한 자료는 어떤 자료에서 계산했는지 함께 적었습니다. "
                  "수집 시각은 한국 시각입니다.", size=8.5, color=TEXT2, after=4)
        t = self.table([1.1, 2.6, 9.8, 3.1], header=["번호", "종류", "자료와 출처", "수집 시각"], pad=(50, 90))
        for e in rows:
            def what(cell, e=e):
                p = cell.paragraphs[0]
                self._run(p, e["title"], color=INK)
                q = cell.add_paragraph(style="표 본문")
                if e["url"]:
                    self._run(q, f"{e['source']}  ", size=7.5, color=TEXT3)
                    self._link(q, e["url"], _short_url(e["url"]))
                elif e["derived_from"]:
                    self._run(q, f"{e['source']} · {', '.join(e['derived_from'])}에서 계산", size=7.5, color=TEXT3)
                else:
                    self._run(q, e["source"], size=7.5, color=TEXT3)

            self.row(t, [lambda c, e=e: self._run(c.paragraphs[0], e["id"], color=TEXT3),
                         lambda c, e=e: self._run(c.paragraphs[0], e["kind"], size=8, color=TEXT2), what,
                         lambda c, e=e: self._run(c.paragraphs[0], e["fetched_text"] or DASH, size=8, color=TEXT2)])

    def _definitions(self) -> None:
        seen, rows = set(), []
        for a in self.v["assumptions"]:
            if a["definition"] and a["metric"] not in seen:
                seen.add(a["metric"])
                rows.append((a["metric_label"], a["definition"]))
        t = self.table([4.6, 12.0], header=["지표", "정의"], pad=(50, 90))
        for name, text in rows:
            self.row(t, [lambda c, name=name: self._run(c.paragraphs[0], name, bold=True, color=INK), text])


def memo_docx(view: dict) -> bytes:
    """점검 메모(Word). view 는 build_view 의 결과."""
    return _Memo(view).build()


# ================================================================ Excel 표

_XF = Font(name=FONT, size=10, color="FF" + BODY)
_XH = Font(name=FONT, size=10, bold=True, color="FF" + INK)
_XFILL = PatternFill("solid", fgColor="FF" + FILL)
_XBORDER = Border(bottom=Side(style="thin", color="FF" + RULE))
_WRAP = Alignment(wrap_text=True, vertical="top")
_TOP = Alignment(vertical="top")


class _Sheet:
    def __init__(self, ws, columns: list[tuple[str, float]], freeze: str = "A2"):
        self.ws = ws
        self.wrap = set()
        for i, (name, width) in enumerate(columns, 1):
            c = ws.cell(row=1, column=i, value=name)
            c.font, c.fill, c.border = _XH, _XFILL, _XBORDER
            c.alignment = Alignment(vertical="center", wrap_text=True)
            ws.column_dimensions[get_column_letter(i)].width = width
            if width >= 24:
                self.wrap.add(i)
        ws.freeze_panes = freeze
        ws.row_dimensions[1].height = 22
        ws.sheet_view.zoomScale = 100
        ws.page_setup.orientation = "landscape"
        ws.page_setup.paperSize = ws.PAPERSIZE_A4
        ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.print_title_rows = "1:1"
        self.n = len(columns)

    def add(self, values: list, formats: dict | None = None, colors: dict | None = None, fills: dict | None = None,
            links: dict | None = None):
        r = self.ws.max_row + 1
        for i, val in enumerate(values, 1):
            if isinstance(val, str):
                val = val.replace("**", "")
                val = val if val.strip() else None
            c = self.ws.cell(row=r, column=i, value=val)
            c.font = _XF
            c.alignment = _WRAP if i in self.wrap else _TOP
            if formats and i in formats and formats[i]:
                c.number_format = formats[i]
            if colors and colors.get(i):
                c.font = Font(name=FONT, size=10, bold=True, color="FF" + colors[i])
            if fills and fills.get(i):
                c.fill = PatternFill("solid", fgColor="FF" + fills[i])
            if links and links.get(i):
                c.hyperlink = links[i]
                c.font = Font(name=FONT, size=10, color="FF" + LINK, underline="single")
                c.alignment = _TOP  # 주소는 줄을 바꾸지 않는다
        return r

    def finish(self):
        if self.ws.max_row > 1:
            self.ws.auto_filter.ref = f"A1:{get_column_letter(self.n)}{self.ws.max_row}"


def _staff_line(st: dict) -> str:
    """표 요약의 '기준 확정' 한 줄: 누가 언제, 바꾼 값·뺀 가정 수."""
    parts = [f"담당자 {st['reviewer']}" if st["reviewer"] else "담당자", st["at"],
             f"바꾼 값 {len(st['changes'])}개, 뺀 가정 {len(st['excluded'])}개" if st["known"] else ""]
    return " · ".join(x for x in parts if x)


def _xdt(d: datetime | None):
    return d.replace(tzinfo=None) if d else None


def workbook_xlsx(view: dict) -> bytes:
    """점검 결과 표(Excel): 요약, 가정 점검, 신호, 추가 질의, 근거. 숫자·날짜는 값 그대로 두고 표시 형식만 붙인다."""
    v = view
    wb = Workbook()
    wb.properties.title = f"{v['doc_title'].replace(' 메모', '')} — {v['manager']}"
    wb.properties.creator = wb.properties.lastModifiedBy = "DiliGent"
    wb.properties.subject = f"{v['quarters']} 정기 점검" if v["quarters"] else "정기 점검"
    tone_fg = lambda t: TONE[t][0]  # noqa: E731

    # 요약
    ws = wb.active
    ws.title = "요약"
    s = _Sheet(ws, [("항목", 24), ("내용", 96)])
    g, c = v["grounding"], v["counts"]
    rows = [
        ("문서", v["doc_title"].replace(" 메모", " 결과"), None),
        ("펀드" if v["mode"] == "fund" else "계좌" if v["mode"] == "account" else "운용사", v["manager"], None),
        *([("올린 파일", v["account"]["file_name"] or "이름 없는 파일", None),
           ("운용사", v["account"]["manager"] or "고르지 않음(운용사 단위 자료 없이 점검)", None)] if v.get("account") else []),
        *([("입력한 이름", v["typed_name"], None)] if v.get("typed_name") else []),
        *([("시리즈 ID", v["series_id"], None)] if v.get("series_id") else []),
        ("비교 공시" if v["mode"] == "fund" else "비교 분기", v["quarters"] or "확인되지 않음", None),
        ("앞 보고 기준일" if v["mode"] == "fund" else "앞 분기말", _day(v["period_old"]), "yyyy-mm-dd"),
        ("뒤 보고 기준일" if v["mode"] == "fund" else "뒤 분기말", _day(v["period_new"]), "yyyy-mm-dd"),
        ("기준 시점", v["as_of"] or ("파일의 최근 기준일" if v["mode"] == "account" else "최신 공시(실행 시점 기준)"), "yyyy-mm-dd" if v["as_of"] else None),
        ("점검 실행(한국 시각)", _xdt(v["created"]), "yyyy-mm-dd hh:mm"),
        ("실행 번호", v["run_id"], None),
        ("실행 상태", v["status_label"], None),
        ("자료 출처", v["data_source"], None),
        ("위탁 가이드라인", " · ".join(v["mandate"]) or "입력 없음", None),
        ("권고", v["recommendation"] or "권고 없음", None),
        ("한 줄 결론", v["headline"], None),
        ("요약", v["summary"], None),
        *([("권고 기준표 대조", v["rule_check"], None)] if v.get("rule_check") else []),
        ("가정 수", len(v["assumptions"]), '0"개"'),
        *[(f"최종 판정: {L.ASSUMPTION_STATUS[k]['label']}", c[k], '0"개"') for k in L.ASSUMPTION_STATUS_ORDER],
        (L.REMAINING_SIGNALS, len(v["top_signals"]), '0"건"'),
        *([("남은 신호의 방향", v["signal_split"], None)] if v.get("signal_split") else []),
        ("버린 신호", len(v["discarded"]), '0"건"'),
        ("추가 질의", len(v["questions"]), '0"건"'),
        ("요약 보고서 숫자(대조한 수)", g["checked"] if g else None, '0"개"'),
        ("요약 보고서 숫자(근거와 일치)", g["matched"] if g else None, '0"개"'),
        ("수치 대조 결과", g["text"] if g else "기록 없음", None),
        *([("기준 확정", _staff_line(v["staff"]), None)] if v.get("staff") else []),
        *([("검토 기록", v["review_log"]["text"], None)] if v.get("review_log") else []),
        ("고지", v["disclaimer"], None),
    ]
    for label, value, fmt in rows:
        r = s.add([label, value], formats={2: fmt})
        ws.cell(row=r, column=1).font = Font(name=FONT, size=10, color="FF" + TEXT2)
        ws.cell(row=r, column=2).alignment = Alignment(wrap_text=True, vertical="top", horizontal="left")
        if label == "권고" and v["recommendation"]:
            ws.cell(row=r, column=2).font = Font(name=FONT, size=11, bold=True, color="FF" + tone_fg(v["recommendation_tone"]))

    # 성과와 요인(펀드 모드): 값은 비율 그대로 두고 표시 형식만 붙인다
    p = v.get("performance")
    if p:
        pct_f, pp_f = '+0.0%;-0.0%;0.0%', '+0.0%"p";-0.0%"p";0.0%"p"'
        pp2_f, abs2_f = '+0.00%"p";-0.00%"p";0.00%"p"', '0.00%"p"'
        win = p["window"] or {}
        fk = fund_kpis(p)  # 화면·Word 와 같은 칸: 최근 1년이 없으면 점검 구간, 같은 지수 ETF 와 견주면 추적 차이
        k, period, same = fk["k"], fk["period_label"], fk["same_index"]
        trk = p.get("tracking") or {}
        rng = _month_range(k.get("start_month"), k.get("end_month")) if k else ""
        s = _Sheet(wb.create_sheet("성과"), [("항목", 30), ("값", 16), ("설명", 90)])
        rows = [
            (f"{period} {p['fund']} 수익률", k.get("fund_return_pct"), pct_f,
             " · ".join(x for x in (rng, fk["why"] if fk["use_window"] or not k else "",
                                    "보수 차감 후 총수익률(N-PORT 월간 수익률을 이어 붙임)") if x)),
            (f"같은 기간 {p['bench_short']} 수익률" if same else "같은 기간 벤치마크 수익률", k.get("benchmark_return_pct"), pct_f, p["benchmark"]),
        ]
        if same:
            rows += [("두 ETF의 차이(추적 차이)", k.get("excess_return_pct"), pp2_f, f"같은 {p['index']} · 보수·운용 방식 차이"),
                     ("달별 차이가 가장 컸던 달", abs(trk["max_abs_monthly_difference_pct"]) if _isnum(trk.get("max_abs_monthly_difference_pct")) else None,
                      abs2_f, (f"{_month_text(trk.get('max_month'))} · {L.num(trk.get('months_compared'))}개월 평균 "
                               f"{_pp_abs2(trk.get('mean_abs_monthly_difference_pct'))}") if trk else "")]
        else:
            rows.append(("벤치마크 대비 차이", k.get("excess_return_pct"), pp_f, "시장 비교 · 투자설명서의 약속이 아님"))
            if _isnum(k.get("months_compared")):
                rows.append(("벤치마크보다 높았던 달", k.get("months_beat") or 0, '0"개월"', f"비교한 달 {L.num(k['months_compared'])}개"))
            if p.get("quarters_compared"):
                rows.append(("공시 분기 비교에서 높았던 분기", p.get("quarters_beat") or 0, '0"개"', f"비교한 공시 분기 {L.num(p['quarters_compared'])}개"))
        if win.get("start_month") and not fk["use_window"]:  # 숫자 칸이 이미 점검 구간이면 되풀이하지 않는다
            rows += [(f"점검 구간 {p['fund']} 수익률", win.get("fund_return_pct"), pct_f, _month_range(win["start_month"], win.get("end_month"))),
                     (f"점검 구간 {p['bench_short']} 수익률" if same else "점검 구간 벤치마크 수익률", win.get("benchmark_return_pct"), pct_f,
                      p["benchmark"] if _isnum(win.get("benchmark_return_pct")) else "벤치마크의 일부 달이 아직 공개되지 않음")]
            if _isnum(win.get("excess_return_pct")):
                rows.append(("점검 구간 추적 차이", win["excess_return_pct"], pp2_f, "같은 지수를 따르는 두 ETF의 차이") if same
                            else ("점검 구간 벤치마크 대비 차이", win["excess_return_pct"], pp_f, "시장 비교 · 투자설명서의 약속이 아님"))
        for label, value, fmt, note in [
            *rows,
            ("벤치마크를 고른 이유", None, None, p["selection"]),
            *[(name, None, None, text) for name, text in p["texts"]],
            *[("성과 요인(코드 계산)", None, None, f) for f in p["factors"]],
        ]:
            s.add([label, value, note], formats={2: fmt})
        s.finish()
        s = _Sheet(wb.create_sheet("성과 요인"), [("구분", 8), ("종목", 30), ("티커", 9), ("업종", 24), ("직전 비중", 11),
                                                ("수익률", 11), ("기여도", 11)], freeze="C2")
        for side, rows in (("상위", p["top"]), ("하위", p["bottom"])):
            for x in rows:
                s.add([side, x["issuer"], x["ticker"], x["sector"], x["weight_old"], x["return_pct"], x["contribution_pp"]],
                      formats={5: "0.0%", 6: pct_f, 7: pp_f})
        s.finish()

    # 구성 변화와 기여 종목(펀드 모드): 구간별 요약과 종목 표. 비중·기여도는 비율 그대로 두고 화면처럼 소수 둘째 자리로 보인다
    cv = v.get("composition")
    if cv:
        w_f, pp2_f, r_f = "0.00%", '+0.00%"p";-0.00%"p";0.00%"p"', '+0.0%;-0.0%;0.0%'
        s = _Sheet(wb.create_sheet("구성 변화"), [("구간", 14), ("항목", 26), ("값", 20), ("설명", 90)], freeze="C2")
        if not cv["segments"]:
            s.add([None, COMPOSITION_TITLE, None, cv["unavailable"]])
        for seg in cv["segments"]:
            where = seg["label"] or seg["range"]  # 화면의 구간 이름(최근 두 공시, 점검 구간). 기간은 '비교한 두 공시' 줄에
            kp = {k[0]: k[2] for k in seg["kpis"]}
            contrib = any(b["key"] == "top" for b in seg["blocks"])
            for label, value, fmt, note in [
                ("비교한 두 공시", seg["range"], None, seg["basis"] + (f" · 근거 {seg['evidence_id']}" if seg["evidence_id"] else "")),
                ("직전 보고 기준일", _day(seg["period_old"]), "yyyy-mm-dd", ""),
                ("이번 보고 기준일", _day(seg["period_new"]), "yyyy-mm-dd", ""),
                *([("기여도 기간", seg["period_label"] or seg["months"], None,
                    "기여도 = 직전 비중 × 종목 수익률 · 보유 종목으로 추정, 보수 차감 전")] if contrib else []),
                ("새로 편입", seg["added_count"], '0"개"', kp.get("새로 편입", "")),
                ("새로 편입 종목의 이번 비중 합계", seg["added_weight_total"], w_f, ""),
                ("편출", seg["removed_count"], '0"개"', kp.get("편출", "")),
                ("편출 종목의 직전 비중 합계", seg["removed_weight_total"], w_f, ""),
                ("보유 종목 수(직전 공시)", seg["n_issuers_old"], '0"개"', kp.get("보유 종목 수", "")),
                ("보유 종목 수(이번 공시)", seg["n_issuers_new"], '0"개"', kp.get("보유 종목 수", "")),
                ("다음 공개", seg["next_deadline"], "yyyy-mm-dd", kp.get("다음 공개", "")),
                ("공개 지연", seg["lag_days"], '0"일"', " ".join(x for x in (seg["lag"], seg["lag_sub"]) if x)),
                *[("한눈에 보기", None, None, line) for line in seg["lines"]],
                *([("종목코드·법인 형태 변경", None, None, "편입·편출로 세지 않은 종목: " + ", ".join(seg["code_changes"]))]
                  if seg["code_changes"] else []),
                *[("계산 방법과 한계", None, None, text) for text in seg["caveats"]],
            ]:
                s.add([where, label, value, note], formats={3: fmt})
        s.finish()
        s = _Sheet(wb.create_sheet("구성 변화 종목"), [
            ("구간", 14), ("구분", 30), ("종목", 30), ("티커", 9), ("직전 비중", 11), ("이번 비중", 11), ("비중 변화", 11),
            ("원인", 16), ("종목 수익률", 12), ("기여도", 11), ("근거", 10)], freeze="D2")
        for seg in cv["segments"]:
            where = seg["label"] or seg["range"]
            for b in seg["blocks"]:
                for x in b["rows"]:
                    s.add([where, b["title"], x["name"], x["ticker"] or None, x.get("weight_old"), x.get("weight_new"),
                           x.get("weight_change_pp"), x.get("cause"), x.get("return_pct"), x.get("contribution_pp"),
                           ", ".join(x["evidence_ids"])],
                          formats={5: w_f, 6: w_f, 7: pp2_f, 9: r_f, 10: pp2_f})
        s.finish()

    # 가정 점검
    s = _Sheet(wb.create_sheet("가정 점검"), [
        ("번호", 7), ("가정", 22), ("내용", 44), ("지표", 30), ("기준", 16), ("기준값", 10), ("기준 상한", 10), ("측정값", 10),
        ("수치 점검", 14), ("최종 판정", 11), ("중요도(1~5)", 11), ("판정 사유", 70), ("근거", 14), ("지표 정의", 60),
        ("기준 출처", 12)], freeze="C2")
    for a in v["assumptions"]:
        fmt = a["number_format"]
        s.add([a["id"], a["label"], a["statement"], a["metric_label"], a["criterion"], a["threshold"], a["threshold_high"],
               a["value"], a["check"], a["status"] or None, int(a["importance"]) if a["importance"] is not None else None,
               a["summary"], ", ".join(a["evidence_ids"]), a["definition"], a["criterion_origin"]],
              formats={6: fmt, 7: fmt, 8: fmt},
              colors={9: tone_fg(a["check_tone"]) if a["check"] else None, 10: tone_fg(a["tone"]) if a["status"] else None},
              fills={10: TONE[a["tone"]][1] if a["status_code"] in ("BROKEN", "WEAKENED", "UNVERIFIABLE") else None})
    s.finish()

    # 신호
    s = _Sheet(wb.create_sheet("신호"), [
        ("구분", 10), ("순위", 7), ("번호", 7), ("신호", 44), ("신호 종류", 22), ("방향", 18), ("관련 가정", 24),
        ("반대 측 판정", 18), ("영향 크기", 10), ("확신도", 9), ("왜 중요한가 · 버린 이유", 70), ("반대 측 메모", 70),
        ("따져 본 반박", 40), ("승인 전 확인할 질문", 44), ("근거", 14), ("담당자 검토", 11), ("검토 메모", 30),
        ("검토자", 12), ("검토 시각(한국)", 17), ("검토 기록", 10)], freeze="D2")
    for t in v["top_signals"]:
        rv = t["review"]
        s.add(["남은 신호", t["rank"], t["id"], t["headline"], t["kind"], t["direction"], ", ".join(t["assumptions"]),
               t["redteam"], t["magnitude"], t["confidence"], t["why"], t["redteam_note"], " · ".join(t["checks"]),
               t["review_question"], ", ".join(t["evidence_ids"]), rv["decision"], rv["memo"], rv["reviewer"] or None,
               _xdt(rv["at_dt"]) if rv["decision"] or rv["memo"] else None, len(rv["history"]) or None],
              formats={19: "yyyy-mm-dd hh:mm", 20: '0"건"'},
              colors={6: tone_fg(t["direction_tone"]) if t["direction"] else None, 8: TONE["accent"][0] if t["redteam"] else None})
    for d in v["discarded"]:
        s.add(["버린 신호", None, d["id"], d["title"], d["kind"], d["judgment"], None, d["redteam"], None, None, d["reason"]])
    s.finish()

    # 추가 질의
    s = _Sheet(wb.create_sheet("추가 질의"), [
        ("번호", 7), ("우선순위", 10), ("질문", 70), ("질의 배경", 60), ("관련 가정", 24), ("가정 상태", 11), ("관련 신호", 10)],
        freeze="C2")
    for q in v["questions"]:
        s.add([q["n"], q["priority"], q["question"], q["reason"], q["assumption"], q["assumption_status"], q["signal"]],
              colors={2: INK if q["must"] else None,
                      6: tone_fg(q["assumption_tone"]) if q["assumption_status"] else None})
    s.finish()

    # 검토 기록(담당자 검토를 저장할 때마다 덧붙인 해시 체인, diligent/review_log.py). 기록이 있는 실행만
    lg = v.get("review_log")
    if lg:
        s = _Sheet(wb.create_sheet("검토 기록"), [
            ("순번", 7), ("시각(한국)", 17), ("검토자", 14), ("신호", 8), ("결정", 10), ("메모", 50), ("구분", 14),
            ("이전 해시(앞 16자리)", 20), ("해시(앞 16자리)", 20)], freeze="B2")
        for e in lg["rows"]:
            s.add([e["seq"], _xdt(e["at"]), e["reviewer"] or None, e["signal_id"], e["decision"], e["memo"], e["kind"], e["prev"],
                   e["hash"]], formats={2: "yyyy-mm-dd hh:mm"})
        s.finish()

    # 근거
    s = _Sheet(wb.create_sheet("근거"), [
        ("번호", 8), ("종류", 18), ("자료", 50), ("출처", 22), ("수집 시각(한국)", 18), ("계산에 쓴 근거", 28), ("출처 주소", 70)],
        freeze="C2")
    for e in v["evidence"]:
        s.add([e["id"], e["kind"], e["title"], e["source"], _xdt(e["fetched"]), ", ".join(e["derived_from"]), e["url"]],
              formats={5: "yyyy-mm-dd hh:mm"}, links={7: e["url"]})
    s.finish()

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
