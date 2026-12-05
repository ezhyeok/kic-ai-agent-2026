"""scripts/crosscheck_13f.py 의 비교 논리(네트워크·edgartools 없이)."""

import importlib.util
from pathlib import Path

from diligent.edgar import Position

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("crosscheck_13f", ROOT / "scripts" / "crosscheck_13f.py")
cc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cc)


def pos(cusip, value, shares, put_call="", share_type="SH"):
    return Position("X", "COM", cusip, value, shares, share_type, put_call, "SOLE")


def rec(cusip, value, shares, put_call="", typ="Shares"):
    return {"Cusip": cusip, "Value": value, "SharesPrnAmount": shares, "PutCall": put_call, "Type": typ}


def test_same_rows_in_any_order_match_exactly():
    ours = cc.rows_from_positions([pos("037833100", 1_000, 10), pos("594918104", 2_000, 5)])
    theirs = cc.rows_from_records([rec("594918104", 2_000, 5), rec("037833100", 1_000, 10)])
    r = cc.compare_tables(ours, theirs)
    assert r["match"] and r["row_multiset_match"] and r["mismatches"] == []
    assert r["rows"] == {"ours": 2, "edgartools": 2, "match": True}
    assert r["securities"]["exact"] == 2 and r["total_value_usd"]["ours"] == 3_000


def test_rows_of_one_security_are_summed_per_key_and_options_stay_apart():
    ours = cc.rows_from_positions([pos("037833100", 600, 6), pos("037833100", 400, 4), pos("037833100", 50, 1, "Call")])
    theirs = cc.rows_from_records([rec("037833100", 1_000, 10), rec("037833100", 50, 1, "CALL")])
    r = cc.compare_tables(ours, theirs)
    # 종목 금액·주식 수는 같지만 행 수가 다르다(우리 2행, edgartools 1행)
    assert r["securities"]["value_mismatch"] == r["securities"]["shares_mismatch"] == 0
    assert {m["field"] for m in r["mismatches"]} == {"rows", "security_rows"}
    assert r["match"] is False


def test_lowercase_cusip_and_principal_are_normalised():
    ours = cc.rows_from_positions([pos("00206RAA0", 990, 1_000, share_type="PRN")])
    theirs = cc.rows_from_records([rec("00206raa0", 990, 1_000, typ="Principal")])
    assert cc.compare_tables(ours, theirs)["match"]


def test_fractional_amount_truncated_by_edgartools_is_explained():
    ours = cc.rows_from_positions([pos("037833100", 1_000, 10.5)])
    theirs = cc.rows_from_records([rec("037833100", 1_000, 10)])
    r = cc.compare_tables(ours, theirs)
    (m,) = r["mismatches"]
    assert m["field"] == "security_shares" and m["ours"] == 10.5 and m["edgartools"] == 10
    assert "소수점" in m["reason"]


def test_thousandfold_gap_is_named_as_a_unit_difference():
    r = cc.compare_tables(cc.rows_from_positions([pos("037833100", 1_000_000, 10)]),
                          cc.rows_from_records([rec("037833100", 1_000, 10)]))
    reasons = {m["field"]: m["reason"] for m in r["mismatches"]}
    assert "1,000배" in reasons["security_value_usd"] and "1,000배" in reasons["total_value_usd"]


def test_security_on_one_side_only_is_a_mismatch():
    r = cc.compare_tables(cc.rows_from_positions([pos("037833100", 1, 1), pos("594918104", 2, 2)]),
                          cc.rows_from_records([rec("037833100", 1, 1)]))
    assert r["securities"]["only_ours"] == 1
    assert any(m["field"] == "security_only_ours" and m["key"][0] == "594918104" for m in r["mismatches"])


def f(acc, form, accepted, amendment_type=None):
    return {"accession": acc, "form": form, "accepted": accepted, "amendment_type": amendment_type}


def test_documented_rule_restatement_replaces_and_later_new_holdings_add():
    parts = [f("O", "13F-HR", "2024-05-10"), f("N1", "13F-HR/A", "2024-05-20", "NEW HOLDINGS"),
             f("R", "13F-HR/A", "2024-06-01", "RESTATEMENT"), f("N2", "13F-HR/A", "2024-07-01", "NEW HOLDINGS")]
    r = cc.compose_by_amendment_type(parts)
    assert r["base"] == "R" and r["used"] == ["R", "N2"] and sorted(r["replaced"]) == ["N1", "O"]


def test_documented_rule_adds_a_new_holdings_amendment_whatever_it_contains():
    r = cc.compose_by_amendment_type([f("O", "13F-HR", "2024-05-10"), f("A", "13F-HR/A", "2024-05-23", "NEW HOLDINGS")])
    assert r == {"base": "O", "used": ["O", "A"], "replaced": [], "unused": []}
    # 유형을 모르는 정정은 쓰지 않는다
    r = cc.compose_by_amendment_type([f("O", "13F-HR", "2024-05-10"), f("A", "13F-HR/A", "2024-05-23", None)])
    assert r["used"] == ["O"] and r["unused"] == ["A"]


def test_quarter_difference_from_a_relabelled_amendment_is_explained():
    ours_comp = [
        {"accession": "O", "form": "13F-HR", "amendment_type": None, "applied_as": None, "role": "replaced", "used": False},
        {"accession": "A", "form": "13F-HR/A", "amendment_type": "NEW HOLDINGS", "applied_as": "RESTATEMENT", "role": "base",
         "used": True},
    ]
    why = cc.explain_quarter(ours_comp, {"used": ["O", "A"]})
    assert "규칙 4" in why and "두 번" in why
    assert cc.explain_quarter(ours_comp, {"used": ["A"]}) == ""


def test_amendment_contents_against_the_original():
    original = cc.rows_from_records([rec("A", 10, 1), rec("B", 20, 2)])
    amendment = cc.rows_from_records([rec("A", 10, 1), rec("B", 25, 2), rec("C", 5, 1)])
    d = cc.diff_against(original, amendment)
    assert (d["identical"], d["changed"], d["only_in_amendment"], d["only_in_original"]) == (1, 1, [["C", "", "SH"]], [])
    assert d["only_in_amendment_value_usd"] == 5
