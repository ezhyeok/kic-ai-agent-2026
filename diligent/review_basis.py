"""지난 점검과 이번 점검을 견줄 수 있는지(같은 선정 논리·같은 확정 가정), 점검일(한국 시각).

- 견줄 수 있다 = 선정 논리 글이 같고(유니코드 호환 정규화 뒤 대소문자·공백 차이는 무시한 SHA-256), 두 점검이 모두 확정한 가정
  (assumptions_source.kind == 'confirmed')으로 점검했다면 그 가정의 기준(지표·비교 방식·기준값, 측정 불가 가정은 짧은 이름)도 같다.
  한쪽만 확정 가정이면 선정 논리로 정한다(같은 선정 논리를 다시 나눈 가정은 이름·기준값이 조금 달라도 같은 선정 논리를 잰 것이다).
  다만 어느 한쪽이 담당자가 가정 점검 화면에서 기준을 확정한 점검(threshold_origin 'confirmed')이면 상대가 분해한 가정이어도 기준을
  견준다: 담당자가 기준을 바꿨다면 가정 상태가 달라져도 운용사가 달라진 것인지 기준이 달라진 것인지 가릴 수 없다.
- 선정 논리가 다르면 지난 점검 대비 변화·권고 변화를 말하지 않는다. 다른 이유로 고른 점검끼리의 차이는 운용사의 변화가 아니다
  (예: 같은 운용사를 '집중 투자, 장기 보유'로 본 점검과 '소비재 집중, 회전율 15% 이하'로 본 점검).
- 점검일은 실행을 만든 시각(created_at, UTC 로 저장)을 한국 시각(Asia/Seoul)으로 바꾼 날짜다. 과거 시점 분석이면 그 기준일.

tools(지난 점검 찾기), portfolio(운용사 현황의 지난 점검 대비 변화)가 같은 규칙을 쓴다.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from datetime import datetime
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")
# 견주지 않는 까닭 → 화면·브리프에 그대로 쓰는 문장
NOT_COMPARABLE = {
    "thesis_changed": "지난 점검과 선정 논리가 달라 비교하지 않음",
    "assumptions_changed": "지난 점검과 확정한 가정이 달라 비교하지 않음",
}


def _plain(text) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(text or "")).casefold())


def thesis_key(text) -> str | None:
    """선정 논리 비교용 지문(16자리). 글이 비어 있으면 None(어떤 점검과도 견주지 않는다)."""
    s = _plain(text)
    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:16] if s else None


def _num(v):
    if v is None or isinstance(v, bool):
        return v
    try:
        return round(float(v), 6)
    except (TypeError, ValueError):
        return str(v)


def criteria_key(assumptions) -> str | None:
    """가정 묶음의 기준 지문: 수치 가정은 (지표, 비교 방식, 기준값, 상한), 측정 불가 가정은 짧은 이름. 순서·번호는 보지 않는다."""
    items = []
    for a in assumptions or []:
        if not isinstance(a, dict):
            continue
        if a.get("metric") == "qualitative" or a.get("operator") == "none":
            items.append(("q", _plain(a.get("label") or a.get("statement"))))
        else:
            items.append(("m", str(a.get("metric")), str(a.get("operator")), _num(a.get("threshold")),
                          _num(a.get("threshold_high"))))
    if not items:
        return None
    return hashlib.sha256(repr(sorted(items, key=repr)).encode("utf-8")).hexdigest()[:16]


def basis(thesis, assumptions, source_kind) -> dict:
    """점검의 비교 기준: {thesis: 선정 논리 지문, confirmed: 확정한 가정의 기준 지문(확정 가정이 아니면 None),
    criteria: 가정의 기준 지문(분해한 가정도), staff: 담당자가 기준을 확정한 점검인지}."""
    crit = criteria_key(assumptions)
    staff = source_kind == "confirmed" and any(isinstance(a, dict) and a.get("threshold_origin") == "confirmed"
                                               for a in assumptions or [])
    return {"thesis": thesis_key(thesis), "confirmed": crit if source_kind == "confirmed" else None, "criteria": crit,
            "staff": staff}


def basis_of(result: dict) -> dict:
    """저장된 실행 결과(result) → 비교 기준."""
    inp = result.get("input") if isinstance(result.get("input"), dict) else {}
    src = result.get("assumptions_source") if isinstance(result.get("assumptions_source"), dict) else {}
    return basis(inp.get("thesis"), result.get("assumptions"), src.get("kind"))


def comparable(cur: dict | None, prev: dict | None) -> tuple[bool, str | None]:
    """(견줄 수 있는지, 견줄 수 없으면 그 까닭: 'thesis_changed' | 'assumptions_changed')."""
    cur, prev = cur or {}, prev or {}
    if not cur.get("thesis") or cur.get("thesis") != prev.get("thesis"):
        return False, "thesis_changed"
    if cur.get("confirmed") and prev.get("confirmed") and cur["confirmed"] != prev["confirmed"]:
        return False, "assumptions_changed"
    if (cur.get("staff") or prev.get("staff")) and cur.get("criteria") and prev.get("criteria") \
            and cur["criteria"] != prev["criteria"]:
        return False, "assumptions_changed"  # 담당자가 확정한 기준이 상대 점검의 기준과 다르다
    return True, None


def kst_day(created_at) -> str:
    """실행 시각(ISO) → 한국 시각 날짜 'YYYY-MM-DD'. 시간대가 없는 값은 서버 현지 시각으로 보고 날짜만 뗀다."""
    s = str(created_at or "").strip()
    if not s:
        return ""
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return s[:10]
    return (dt.astimezone(KST) if dt.tzinfo else dt).date().isoformat()


def review_day(as_of, created_at) -> str:
    """점검의 기준일: 과거 시점 분석이면 그 시점, 아니면 한국 시각 실행일."""
    return str(as_of)[:10] if as_of else kst_day(created_at)
