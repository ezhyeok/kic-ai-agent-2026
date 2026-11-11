"""수치 대조: 브로셔 문장의 기간 표현('1년 전 판'), 인원 수('핵심 인력 2명'), 관용 표현('1명도')은 잘못 반려하지 않고,
틀린 값은 그대로 잡는다(Akre 시점별 재실행에서 본 반려)."""

from diligent.grounding import check_brief_scoped

EV = [{"id": "E1", "type": "brochure", "kind": "official", "title": "운용 안내서",
       "data": {"crd": 1, "aum": {"as_of": "2024-12-31", "total_usd": 14_300_000_000},
                "key_personnel": [{"name": "A", "joined_year": 2009}, {"name": "B", "joined_year": 1989}],
                "key_personnel_count": 2, "key_person_departures": 0,
                "previous": {"filed_date": "2024-03-19", "key_personnel": ["A", "B"], "key_personnel_count": 2}}}]
ASM = [{"id": "A10", "label": "핵심 운용역 유지", "metric": "qualitative", "operator": "none", "threshold": None,
        "threshold_high": None}]


def _unmatched(text: str) -> list:
    brief = {"overall": {"recommendation": "WATCH", "headline": "h", "summary": "s"},
             "assumption_status": [{"assumption_id": "A10", "status": "HOLDS", "summary": text, "evidence_ids": ["E1"]}],
             "top_signals": [], "discarded": [], "changes_since_last": [], "ddq_questions": []}
    return [u.get("text") for u in check_brief_scoped(brief, EV, ASM, {}).get("unmatched", [])]


def test_period_phrases_are_not_values():
    assert _unmatched("브로셔를 1년 전 판과 비교해 빠진 핵심 인력이 없다 (E1).") == []
    assert _unmatched("1년 전 브로셔 대비 운용자산이 줄지 않았다 (E1).") == []


def test_personnel_count_and_idiom():
    assert _unmatched("Part 2B에 적힌 핵심 인력 2명이 1년 전과 같다 (E1).") == []
    assert _unmatched("핵심 인력 1명도 빠지지 않았다 (E1).") == []


def test_wrong_values_still_rejected():
    assert _unmatched("핵심 인력 3명이 그대로다 (E1).") == ["3"]
    assert _unmatched("운용자산은 150억 달러다 (E1).") == ["150억"]
    assert _unmatched("운용자산은 143억 달러다 (E1).") == []
