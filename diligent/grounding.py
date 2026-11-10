"""Grounding Checker: 리포트 문장 속 숫자가 근거 데이터에서 나온 것인지 코드로 대조한다."""

from __future__ import annotations

import re

# 숫자 + (선택) 단위. E3, S2, A1, Q2 같은 ID 내부 숫자는 앞 글자 조건으로 제외한다.
_NUM = re.compile(
    r"(?<![A-Za-z0-9_.])(-?\d{1,3}(?:,\d{3})+|-?\d+(?:\.\d+)?)\s*"
    r"(%p|%|pp|bp|조|억|만|십억|백만|bn|B|M|K|배)?(?![A-Za-z0-9])"
)
_DATE = re.compile(
    r"\d{4}[-./]\d{1,2}([-./]\d{1,2})?|\d{4}년|\d{1,2}월|\d{1,2}일|Q[1-4]|\d+\s*개?\s*분기"
    r"|상위\s*\d+|[Tt]op\s*\d+|×\s*\d+|최근\s*\d+"  # 구조적 표현(상위 10종목, ×4 등)
    r"|13\(?f\)?|13F(-HR)?(/A)?|Form\s*ADV|Part\s*\d"  # 공시 서식명
)

_SCALE = {"조": 1e12, "억": 1e8, "만": 1e4, "십억": 1e9, "백만": 1e6, "bn": 1e9, "B": 1e9, "M": 1e6, "K": 1e3}


def _candidates(value: float) -> set[float]:
    """근거 수치 하나가 문장에 나타날 수 있는 표현들 (비율→%, 금액→억·백만·십억 등)."""
    c = {value, abs(value)}
    if abs(value) <= 10:  # 비율(0.514 → 51.4%) 또는 연환산 배수
        c |= {value * 100, abs(value) * 100}
    return c


def _matches(x: float, pool: list[float]) -> bool:
    for c in pool:
        if abs(x - c) <= max(0.051, 0.015 * abs(c)):
            return True
    return False


def extract_numbers(text: str, quoted: list[str] | None = None) -> list[tuple[str, float, str]]:
    """문장에서 (원문 조각, 값, 단위) 추출. 날짜·연도·ID 숫자, 근거 속 문자열(종목명 등)을 그대로 인용한 부분은 제외."""
    masked = text
    for q in quoted or []:
        masked = re.sub(re.escape(q), lambda m: " " * len(m.group()), masked, flags=re.IGNORECASE)
    masked = _DATE.sub(lambda m: " " * len(m.group()), masked)
    out = []
    for m in _NUM.finditer(masked):
        raw, unit = m.group(1), (m.group(2) or "")
        value = float(raw.replace(",", ""))
        if not unit and 1900 <= value <= 2100 and raw.isdigit():
            continue  # 연도
        out.append((m.group(0).strip(), value, unit))
    return out


def check_texts(fields: dict[str, str], evidence_numbers: list[float], quoted: list[str] | None = None) -> dict:
    pool: list[float] = []
    for v in evidence_numbers:
        pool.extend(_candidates(v))
    checked, unmatched = 0, []
    for field, text in fields.items():
        for raw, value, unit in extract_numbers(text or "", quoted):
            scaled = value * _SCALE.get(unit, 1.0)
            # 금액은 반올림 표현(예: 24.6억 달러, $2.46B)을 허용하기 위해 상대오차 기준으로 대조
            ok = _matches(value, pool) or _matches(scaled, pool) or (
                unit in _SCALE and any(abs(scaled - c) <= 0.02 * abs(c) for c in pool if abs(c) > 1e3)
            )
            checked += 1
            if not ok:
                unmatched.append({"field": field, "text": raw, "value": value, "unit": unit})
    return {"numbers_checked": checked, "numbers_unmatched": len(unmatched), "unmatched": unmatched,
            "pass": not unmatched}
