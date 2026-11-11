"""Form ADV 에서 나오는 파생 지표(순수 함수)."""

from dataclasses import replace

import pytest

from diligent.adv import AdvOwner, AdvSnapshot, coverage_13f_ratio, diff_owners, raum_change


def test_coverage_13f_ratio():
    # Akre(CRD 109242): 2026-06-30 분기 13F 평가액 합계 ÷ 그 시점에 공개돼 있던 규제 기준 운용자산
    assert coverage_13f_ratio(5_122_536_308, 11_821_915_481) == pytest.approx(0.4333, abs=1e-4)
    assert coverage_13f_ratio(15_000_000_000, 10_000_000_000) == 1.5  # 1 을 넘을 수 있다(그대로 둔다)
    assert coverage_13f_ratio(0, 10) == 0


@pytest.mark.parametrize("equity,raum", [(None, 10), (10, None), (10, 0), (10, -5), (-1, 10)])
def test_coverage_13f_ratio_is_none_without_usable_inputs(equity, raum):
    assert coverage_13f_ratio(equity, raum) is None


def test_raum_change_with_amounts_and_snapshots():
    assert raum_change(100, 80) == {
        "earlier_usd": 100,
        "later_usd": 80,
        "change_usd": -20,
        "change_pct": -0.2,
        "earlier_filing_date": None,
        "later_filing_date": None,
        "same_filing": None,
    }
    assert raum_change(0, 50)["change_pct"] is None  # 0 에서 출발하면 비율은 없다
    assert raum_change(None, 50) is None and raum_change(50, None) is None

    a = AdvSnapshot(crd=1, requested_date="2025-09-30", raum_total_usd=200, adv_filing_date="2025-03-31")
    b = AdvSnapshot(crd=1, requested_date="2026-09-30", raum_total_usd=250, adv_filing_date="2026-03-30")
    change = raum_change(a, b)
    assert (change["change_usd"], change["change_pct"], change["same_filing"]) == (50, 0.25, False)
    assert raum_change(a, replace(a, requested_date="2025-12-31"))["same_filing"] is True
    assert raum_change(a, AdvSnapshot(crd=1, requested_date="2026-09-30")) is None  # 값이 없는 시점


def owner(name, crd=None, **kw) -> AdvOwner:
    base = dict(entity_type="I", title="MEMBER", date_acquired="2020-01", ownership_code="B", control_person=True, public_reporting=False)
    return AdvOwner(name=name, crd=crd, **{**base, **kw})


def test_diff_owners():
    before = [
        owner("DOE, JANE", 11, title="CHIEF EXECUTIVE OFFICER", ownership_code="D"),
        owner("ROE, RICHARD", 12, title="CHIEF COMPLIANCE OFFICER", ownership_code="NA"),
        owner("DOE FAMILY TRUST", entity_type="DE", ownership_code="C"),
    ]
    after = [
        owner("DOE, JANE A", 11, title="CHAIR", ownership_code="C"),  # 같은 사람(CRD): 이름 표기·직함·지분 구간 변경
        owner("doe  family trust", entity_type="DE", ownership_code="C"),  # CRD 가 없으면 이름으로 맞춘다(대소문자·빈칸 무시)
        owner("POE, EDGAR", 13, title="CHIEF COMPLIANCE OFFICER", ownership_code="NA", date_acquired="2026-02"),
    ]
    d = diff_owners(before, after)
    assert [o.name for o in d["added"]] == ["POE, EDGAR"]
    assert [o.name for o in d["removed"]] == ["ROE, RICHARD"]
    assert d["changed"] == [
        {
            "name": "DOE, JANE A",
            "changes": {
                "name": {"before": "DOE, JANE", "after": "DOE, JANE A"},
                "title": {"before": "CHIEF EXECUTIVE OFFICER", "after": "CHAIR"},
                "ownership_code": {"before": "D", "after": "C"},
            },
        },
        {"name": "doe  family trust", "changes": {"name": {"before": "DOE FAMILY TRUST", "after": "doe  family trust"}}},
    ]
    assert diff_owners(before, before) == {"added": [], "removed": [], "changed": []}
    assert diff_owners(None, after) is None and diff_owners(before, None) is None  # 한쪽 명단을 모르면 비교하지 않는다
