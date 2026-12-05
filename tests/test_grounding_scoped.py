"""인용 근거 범위 수치 대조(check_brief_scoped). 근거 수치는 Akre 실데이터 실행(5208ab)의 값을 줄여 옮겼다.

심사자 지적(3-2절): 옛 대조(check_texts)는 브리프 숫자가 근거 저장소 '어딘가'에 있으면 통과시켜
"Mastercard 비중은 25.5%다"(25.5%는 다른 분기 회전율)도 통과했다. 여기서는 항목이 인용한 근거 안에서,
문장이 말하는 지표·종목·자리(기준값/측정값)와 적힌 자릿수까지 맞아야 통과하는지 본다.
"""

import copy
import json
import random
from pathlib import Path

import pytest

from diligent.grounding import check_brief_scoped, check_texts, cited_scope

ROOT = Path(__file__).resolve().parents[1]
DEMO_RUN = ROOT / "tests" / "fixtures" / "old_runs" / "20261110-111535-5208ab.json"

TREND_7 = [  # 2024-12-31 ~ 2026-06-30 (E21)
    ("2024-12-31", 11561087092, 18, 0.0098, -0.0483, 0), ("2025-03-31", 10400552669, 18, 0.0223, -0.1196, 0),
    ("2025-06-30", 10210810464, 19, 0.1814, 0.0461, 0), ("2025-09-30", 10030655183, 19, 0.2082, -0.022, 0),
    ("2025-12-31", 9120742965, 18, 0.2547, -0.0269, 0), ("2026-03-31", 6115870825, 19, 0.2508, -0.1577, 1),
    ("2026-06-30", 5106870308, 19, 0.0379, -0.1651, 1),
]
TREND_11 = [  # 2023-12-31 ~ 2026-06-30 (E32)
    ("2023-12-31", 11884542493, 18, 0.0191, -0.074, 0), ("2024-03-31", 12087745994, 20, 0.0737, -0.0586, 0),
    ("2024-06-30", 11366082231, 19, 0.1236, -0.0287, 0), ("2024-09-30", 12017990024, 18, 0.0984, -0.0671, 0),
] + TREND_7


def _rows(rows):
    return [{"period": p, "equity_value_usd": v, "n_equity_positions": n, "top10_weight": 0.9,
             "annualized_turnover": t, "net_flow_ratio": f, "option_rows": o} for p, v, n, t, f, o in rows]


def _top(issuer, cusip, w_old, w_new, price, trade):
    return {"issuer": issuer, "cusip": cusip, "status": "held", "weight_old": w_old, "weight_new": w_new,
            "price_effect_usd": price, "trade_effect_usd": trade, "split_adjusted": False}


EVIDENCE = [
    {"id": "E3", "type": "quarter_list", "data": {"cik": 1112520, "as_of": None, "quarters": [
        {"period": "2026-06-30", "accession": "0001112520-26-000014", "filing_date": "2026-08-14", "filing_lag_days": 45},
        {"period": "2026-03-31", "accession": "0001112520-26-000009", "filing_date": "2026-05-14", "filing_lag_days": 44},
        {"period": "2025-12-31", "accession": "0001112520-26-000008", "filing_date": "2026-02-13", "filing_lag_days": 44},
    ]}},
    {"id": "E4", "type": "adviser", "data": {"crd": 109242, "name": "AKRE CAPITAL MANAGEMENT, LLC", "sec_registered": 1,
                                             "adv_filing_date": "2026-06-04", "adv_disclosures": 0}},
    {"id": "E7", "type": "compare", "data": {
        "period_old": "2026-03-31", "period_new": "2026-06-30",
        "equity_value_usd": {"old": 6115870825, "new": 5106870308}, "equity_value_change_pct": -0.165,
        "price_effect_usd": 936359, "trade_effect_usd": -1009936876, "net_flow_ratio": -0.1651,
        "quarterly_turnover": 0.0095, "annualized_turnover": 0.0379,
        "n_equity_positions": {"old": 19, "new": 19}, "top10_weight": {"old": 0.8771, "new": 0.8785},
        "max_position": {"old": {"issuer": "MASTERCARD INCORPORATED", "cusip": "57636Q104", "weight": 0.1864},
                         "new": {"issuer": "MASTERCARD INCORPORATED", "cusip": "57636Q104", "weight": 0.2001}},
        "option_rows": 1, "option_value_share": 0.0031, "new_positions_count": 0, "new_positions_total_weight": 0.0,
        "exited_positions_count": 0,
        "largest_weight_changes_top5": [
            _top("FAIR ISAAC CORP", "303250104", 0.0635, 0.0847, 46285458.4185, -2316678.4185),
            _top("OREILLY AUTOMOTIVE INC", "67103H107", 0.0587, 0.039, -854878.147, -158762699.853),
            _top("MASTERCARD INCORPORATED", "57636Q104", 0.1864, 0.2001, 31798618.0585, -149560320.0585),
            _top("VISA INC", "92826C839", 0.081, 0.0752, -3120000.0, -61000000.0),
        ],
        "option_positions_old": [{"issuer": "SALESFORCE INC", "cusip": "79466L302", "put_call": "Call",
                                  "underlying_value_usd": 18667000, "shares_underlying": 100000}],
        "option_positions_new": [{"issuer": "SALESFORCE INC", "cusip": "79466L302", "put_call": "Call",
                                  "underlying_value_usd": 15666000, "shares_underlying": 100000}],
    }},
    {"id": "E8", "type": "checks", "data": {"period_old": "2026-03-31", "period_new": "2026-06-30", "checks": [
        {"assumption_id": "A1", "metric": "n_equity_positions", "operator": "between", "threshold": 15,
         "threshold_high": 25, "value": 19.0, "value_text": "19개", "criterion_text": "15~25개"},
        {"assumption_id": "A2", "metric": "max_position_weight", "operator": "<=", "threshold": 0.2,
         "threshold_high": None, "value": 0.2001, "value_text": "20.01%", "criterion_text": "20.00% 이하"},
        {"assumption_id": "A3", "metric": "annualized_turnover", "operator": "<=", "threshold": 0.2,
         "threshold_high": None, "value": 0.0379, "value_text": "3.8%", "criterion_text": "20.0% 이하"},
        {"assumption_id": "A4", "metric": "net_flow_ratio", "operator": ">=", "threshold": -0.05,
         "threshold_high": None, "value": -0.1651, "value_text": "−16.5%", "criterion_text": "−5.0% 이상"},
        {"assumption_id": "A5", "metric": "option_rows", "operator": "==", "threshold": 0, "threshold_high": None,
         "value": 1.0, "value_text": "1건", "criterion_text": "0건"},
    ]}},
    {"id": "E21", "type": "trend", "data": {"rows": _rows(TREND_7)}},
    {"id": "E22", "type": "position", "data": {
        "period_old": "2026-03-31", "period_new": "2026-06-30", "cusip": "57636Q104", "issuer": "MASTERCARD INCORPORATED",
        "status": "held", "weight_old": 0.1864, "weight_new": 0.2001, "weight_change_pp": 0.0138,
        "value_old_usd": 1139777424, "value_new_usd": 1022015722, "shares_old": 2281106, "shares_new": 1989906,
        "price_effect_usd": 31798618, "trade_effect_usd": -149560320, "split_adjusted": False}},
    {"id": "E32", "type": "trend", "data": {"rows": _rows(TREND_11)}},
]
ASSUMPTIONS = [
    {"id": "A1", "label": "종목 수 15~25개", "metric": "n_equity_positions", "operator": "between", "threshold": 15,
     "threshold_high": 25, "importance": 5},
    {"id": "A2", "label": "최대 비중 20% 이하", "metric": "max_position_weight", "operator": "<=", "threshold": 0.2,
     "threshold_high": None, "importance": 4},
    {"id": "A3", "label": "회전율 20% 이하", "metric": "annualized_turnover", "operator": "<=", "threshold": 0.2,
     "threshold_high": None, "importance": 5},
    {"id": "A4", "label": "순매도 5% 이내", "metric": "net_flow_ratio", "operator": ">=", "threshold": -0.05,
     "threshold_high": None, "importance": 4},
    {"id": "A5", "label": "옵션 미사용", "metric": "option_rows", "operator": "==", "threshold": 0,
     "threshold_high": None, "importance": 4},
]
MANDATE = {"max_position_weight": 0.2, "allow_options": False}


def _evidence_numbers(items):
    out = []

    def walk(v):
        if isinstance(v, bool):
            return
        if isinstance(v, (int, float)):
            out.append(float(v))
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)

    for e in items:
        walk(e["data"])
    return out


ALL_NUMBERS = _evidence_numbers(EVIDENCE)  # 옛 대조가 보는 '근거 저장소 전체의 숫자'


def brief(summary="종합 요약이다(E7).", statuses=None, signals=None, discarded=None, questions=None,
          headline="한 줄 결론이다.", broken=()):
    st = {a["id"]: (f"{a['id']} 상태 설명이다.", ["E7"]) for a in ASSUMPTIONS}
    st.update(statuses or {})
    return {"overall": {"recommendation": "REVIEW", "headline": headline, "summary": summary},
            "assumption_status": [{"assumption_id": aid, "status": "BROKEN" if aid in broken else "WEAKENED",
                                   "summary": text, "evidence_ids": ids} for aid, (text, ids) in st.items()],
            "top_signals": signals or [], "discarded": discarded or [], "ddq_questions": questions or []}


def signal(sid, headline="신호 제목이다", why="중요한 이유다.", note="반대 측 메모다.", ids=("E7",), aids=("A2",)):
    return {"signal_id": sid, "headline": headline, "assumption_ids": list(aids), "direction": "CONTRADICTS",
            "why_it_matters": why, "evidence_ids": list(ids), "redteam": "UPHOLD", "redteam_note": note}


def check(b, evidence=EVIDENCE):
    return check_brief_scoped(b, evidence, ASSUMPTIONS, MANDATE)


def status(aid, text, ids):
    return check(brief(statuses={aid: (text, ids)}))


def bad(g, field=None):
    return [u["text"] for u in g["unmatched"] if field is None or u["field"] == field]


def rule_of(g, field, text):
    return next(m for m in g["matches"] if m["field"] == field and m["text"] == text)


# ---------------------------------------------------------------- 맞는 브리프는 통과하고, 숫자마다 근거 위치를 남긴다

def test_correct_brief_passes_and_every_number_has_a_source():
    b = brief(
        summary="순매매 비율은 두 분기 연속 -15.8%, -16.5%다(E7, E21). 주식 보유액은 115.6억 달러에서 51.1억 달러로 줄었다(E21).",
        statuses={
            "A1": ("보유 종목 수는 19개로 15~25개 범위 안에 있다. 최근 분기 추이도 18~19개로 안정적이다(E8, E21).", ["E8", "E21"]),
            "A2": ("Mastercard 비중이 20.0%로 한도 20%를 아주 조금 넘었다. 매매 효과는 -149,560,320달러로 순매도였다(E22). "
                   "직전 분기도 18.6%였다(E7).", ["E7", "E22"]),
            "A3": ("최신 분기 연환산 회전율은 3.8%로 기준을 통과했다. 그러나 세 분기 동안 20.8%, 25.5%, 25.1%로 기준 20%를 넘었다"
                   "(E7, E21).", ["E7", "E21"]),
            "A4": ("순매매 비율이 -15.8%, -16.5%로 기준 -5%를 크게 밑돌았다. 이번 분기 주가 효과는 94만 달러, 매매 효과는 "
                   "-10.1억 달러였다(E7, E21).", ["E7", "E21"]),
            "A5": ("Salesforce 콜옵션 1건(기초자산 10만 주, 1,567만 달러)이 공시됐다. 옵션 비중(기초자산 기준)은 0.3%다(E7).", ["E7"]),
        },
        signals=[signal("S1", headline="Mastercard 비중 20.0%로 한도 근접", ids=("E7", "E22"),
                        why="Mastercard도 매매 효과 -149,560,320달러로 순매도였다(E22).",
                        note="보유 주식이 228.1만 주에서 199.0만 주로 줄었다(E22).")],
        questions=[{"assumption_id": "A3", "question": "회전율이 높았던 이유는 무엇입니까?",
                    "reason": "세 분기 연환산 회전율이 20.8%, 25.5%, 25.1%로 기준 20%를 넘었습니다(E21)."}],
    )
    g = check(b)
    assert g["pass"], g["unmatched"]
    assert g["scope"] == "cited-evidence"
    assert {"numbers_checked", "numbers_unmatched", "unmatched", "pass", "matches", "scope"} <= set(g)
    assert g["numbers_checked"] == len(g["matches"]) >= 30
    for m in g["matches"]:
        assert {"field", "text", "value", "unit", "evidence_id", "path", "rule"} <= set(m)
    m = rule_of(g, "종합 요약", "-15.8%")
    assert (m["evidence_id"], m["path"], m["rule"]) == ("E21", "rows[5].net_flow_ratio", "direct")
    assert rule_of(g, "종합 요약", "115.6억")["path"] == "rows[0].equity_value_usd"
    assert rule_of(g, "가정 A2 상태 설명", "20%")["rule"] == "threshold"
    assert rule_of(g, "가정 A2 상태 설명", "18.6%")["path"] == "max_position.old.weight"  # 지표 낱말 없이 적어도 A2(최대 비중)로 본다
    assert rule_of(g, "가정 A5 상태 설명", "10만")["path"].endswith("[0].shares_underlying")  # 기초자산 주식 수(보유 주식 수가 아님)
    assert rule_of(g, "추가 질의 1 사유", "25.5%")["path"] == "rows[4].annualized_turnover"


# ---------------------------------------------------------------- 심사자의 반례

def test_real_number_moved_to_the_wrong_claim_is_rejected():
    # 25.5% 는 2025-12-31 분기 회전율(E21)이지 Mastercard 비중이 아니다. 옛 대조는 통과시켰다.
    assert check_texts({"a": "Mastercard 비중은 25.5%다"}, ALL_NUMBERS)["pass"]
    g = status("A2", "Mastercard 비중은 25.5%다(E7, E21).", ["E7", "E22"])
    assert bad(g) == ["25.5%"] and g["unmatched"][0]["reason"] == "wrong_field"
    g = status("A2", "Mastercard 비중은 25.5%다.", ["E7", "E22"])  # 회전율 근거를 인용하지도 않았다
    assert bad(g) == ["25.5%"] and g["unmatched"][0]["reason"] == "uncited"


def test_another_issuers_number_is_rejected():
    # 20.0% 는 Mastercard 비중이다. Visa 의 비중은 7.5%다.
    assert check_texts({"a": "Visa 비중이 20.0%다"}, ALL_NUMBERS)["pass"]
    assert bad(status("A2", "Visa 비중이 20.0%다(E7).", ["E7"])) == ["20.0%"]
    assert status("A2", "Visa 비중이 7.5%다(E7).", ["E7"])["pass"]
    assert status("A2", "Mastercard 비중이 20.0%다(E7).", ["E7"])["pass"]


def test_wrong_count_is_rejected():
    # 44 는 13F 제출 경과일(E3)이지 종목 수가 아니다.
    assert check_texts({"a": "종목 수는 44개다"}, ALL_NUMBERS)["pass"]
    assert bad(status("A1", "보유 종목 수는 44개다(E3, E7).", ["E3", "E7"])) == ["44"]
    assert status("A1", "보유 종목 수는 19개다(E3, E7).", ["E3", "E7"])["pass"]
    assert bad(status("A5", "옵션 포지션은 2건이다(E7).", ["E7"])) == ["2"]
    assert bad(status("A1", "징계·분쟁 공시는 1건이다(E4).", ["E4"])) == ["1"]  # sec_registered=1 은 개수가 아니다


def test_reviewer_examples_on_the_saved_real_run():
    r = json.loads(DEMO_RUN.read_text(encoding="utf-8"))["result"]
    ev, asm, mandate = r["evidence"], r["assumptions"], r["input"]["mandate"]
    g0 = check_brief_scoped(r["brief"], ev, asm, mandate)
    # 접수된 브리프에서 확인되지 않는 숫자는 하나: 반대 측 메모의 'magnitude 0.4'(판정 점수이지 근거 수치가 아님)
    assert [(u["field"], u["text"]) for u in g0["unmatched"]] == [("신호 S2 반대 측 검증 메모", "0.4")]
    for aid, sentence in (("A2", " Mastercard 비중은 25.5%다."), ("A2", " Visa 비중이 20.0%다."), ("A1", " 종목 수는 44개다.")):
        b = copy.deepcopy(r["brief"])
        s = next(x for x in b["assumption_status"] if x["assumption_id"] == aid)
        s["summary"] += sentence
        new = check_brief_scoped(b, ev, asm, mandate)
        assert any(u["field"] == f"가정 {aid} 상태 설명" for u in new["unmatched"]), sentence


def test_arbitrary_percentages_no_longer_pass():
    # 심사자 실험: 0.1~100.0% 임의 값의 49.2% 가 옛 대조를 통과했다. 인용 근거·지표를 맞추면 거의 통과하지 않는다.
    r = json.loads(DEMO_RUN.read_text(encoding="utf-8"))["result"]
    ev, asm, mandate = r["evidence"], r["assumptions"], r["input"]["mandate"]
    numbers = _evidence_numbers(ev)
    rng = random.Random(7)
    values = [round(rng.uniform(0.1, 100.0), 1) for _ in range(300)]
    a2 = next(x for x in r["brief"]["assumption_status"] if x["assumption_id"] == "A2")  # 인용 근거 E7, E22
    old = new = 0
    for v in values:
        sentence = f"Mastercard 비중은 {v}%다."
        old += check_texts({"a": sentence}, numbers)["pass"]
        b = {"overall": {"headline": "", "summary": ""}, "assumption_status": [{**a2, "summary": sentence}],
             "top_signals": [], "discarded": [], "ddq_questions": []}
        new += check_brief_scoped(b, ev, asm, mandate)["pass"]
    assert old / len(values) > 0.3
    assert new / len(values) < 0.02


# ---------------------------------------------------------------- 범위: 인용한 근거만

def test_only_cited_evidence_counts():
    assert status("A3", "연환산 회전율은 3.8%다(E7).", ["E7"])["pass"]
    g = status("A3", "연환산 회전율은 3.8%다.", ["E22"])  # 회전율이 없는 근거만 인용
    assert bad(g) == ["3.8%"] and g["unmatched"][0]["reason"] == "uncited"
    g = check(brief(discarded=[{"signal_id": "S9", "reason": "옵션 비중은 0.3%다."}]))
    assert bad(g) == ["0.3%"] and g["unmatched"][0]["reason"] == "no_citation"
    assert check(brief(discarded=[{"signal_id": "S9", "reason": "옵션 비중은 0.3%다(E7)."}]))["pass"]


def test_summary_uses_the_union_and_questions_inherit_the_status_scope():
    b = brief(summary="요약이다.", statuses={"A3": ("상태다.", ["E21"])}, signals=[signal("S1", ids=("E22",))],
              questions=[{"assumption_id": "A3", "question": "질문이다(E3)?", "reason": "사유다."}])
    sc = cited_scope(b, EVIDENCE, ASSUMPTIONS)
    assert set(sc["종합 요약"]) == {"E7", "E21", "E22"} and sc["종합 요약"] == sc["한 줄 결론"]
    assert sc["가정 A3 상태 설명"] == ["E21"]
    assert sc["추가 질의 1 질문"] == ["E3", "E21"] == sc["추가 질의 1 사유"]


# ---------------------------------------------------------------- 반올림: 적힌 자릿수만큼

@pytest.mark.parametrize("text,ok", [
    ("Mastercard 비중은 20.0%다.", True), ("Mastercard 비중은 20%다.", True), ("Mastercard 비중은 20.01%다.", True),
    ("Mastercard 비중은 20.1%다.", False), ("Mastercard 비중은 20.02%다.", False), ("Mastercard 비중은 19.9%다.", False),
])
def test_percent_rounding_matches_the_written_precision(text, ok):
    assert status("A2", text, ["E7", "E22"])["pass"] is ok


@pytest.mark.parametrize("text,ok", [
    ("주식 보유액은 51.1억 달러다.", True), ("주식 보유액은 51억 달러다.", True), ("주식 보유액은 51.2억 달러다.", False),
    ("매매 효과는 -10.1억 달러다.", True), ("매매 효과는 -10.0억 달러다.", False), ("매매 효과는 −10.1억 달러다.", True),
    ("주가 효과는 94만 달러다.", True), ("주가 효과는 93만 달러다.", False),
    ("주가 효과는 +936,359달러다.", True), ("주가 효과는 -936,359달러다.", False),
    ("순매매 비율은 16.5%다.", True), ("순매매 비율은 -16.5%다.", True), ("순매매 비율은 +16.5%다.", False),
])
def test_money_and_sign_rounding(text, ok):
    assert status("A4", text, ["E7", "E21"])["pass"] is ok


# ---------------------------------------------------------------- 근거 없이 허용되는 값: 기준 자리의 기준값, 식별자, 브리프 구조

def test_threshold_values_only_in_threshold_position():
    assert status("A4", "순매매 비율이 -16.5%로 기준 -5%를 밑돌았다(E7).", ["E7"])["pass"]
    assert bad(status("A4", "순매매 비율은 -5%다(E7).", ["E7"])) == ["-5%"]  # 측정값 자리에 기준값
    assert bad(status("A4", "순매매 비율이 -16.5%로 기준 -15.8%를 밑돌았다(E7, E21).", ["E7", "E21"])) == ["-15.8%"]
    assert status("A2", "Mastercard 비중이 20.01%로 한도 20%를 넘었다(E7).", ["E7"])["pass"]  # 가정·가이드라인 한도
    assert bad(status("A2", "Mastercard 비중이 20.01%로 한도 25%를 넘었다(E7).", ["E7"])) == ["25%"]
    assert bad(status("A3", "회전율이 3.8%로 기준 -5%를 넘지 않았다(E7).", ["E7"])) == ["-5%"]  # 다른 가정의 기준값


@pytest.mark.parametrize("text,bad_numbers", [
    ("보유 종목 수는 19개로 범위 15~25개 안이다(E8).", []),
    ("종목 수 15~25개(A1)는 유지된다(E8).", []),
    ("15~25개 집중 포트폴리오라는 선정 논리와 맞는다(E8).", []),
    ("보유 종목 수는 19개로 범위 25~25개 안이다(E8).", ["25"]),
    ("보유 종목 수는 19개로 범위 15~19개 안이다(E8).", ["19"]),
    ("종목 수 19~25개(A1)는 유지된다(E8).", ["19"]),
    ("보유 종목 수가 19개로 상한 15개를 넘지 않았다(E8).", ["15"]),
])
def test_threshold_ranges_keep_their_ends(text, bad_numbers):
    assert bad(status("A1", text, ["E8"])) == bad_numbers


def test_identifiers_dates_and_structural_counts():
    g = check(brief(summary="CRD 109242, CIK 1112520 운용사의 2026-06-30 분기 13F다(E4)."))
    assert g["pass"] and {m["rule"] for m in g["matches"]} == {"identifier"}
    assert bad(check(brief(summary="CRD 109243 운용사다(E4)."))) == ["109243"]
    b = brief(summary="핵심 신호 2건과 가정 5개 중 1개 훼손을 확인했다.", signals=[signal("S1"), signal("S2")], broken=("A4",))
    g = check(b)
    assert g["pass"] and {m["rule"] for m in g["matches"] if m["field"] == "종합 요약"} >= {"brief_count"}
    assert bad(check(brief(summary="핵심 신호 3건을 확인했다.", signals=[signal("S1"), signal("S2")]))) == ["3"]
    assert bad(check(brief(summary="가정 5개 중 2개가 훼손됐다.", broken=("A4",)))) == ["2"]
    assert check(brief(signals=[signal("S1", why="중요도 4인 가정이다.", aids=("A2",))]))["pass"]
    assert bad(check(brief(signals=[signal("S1", why="중요도 19인 가정이다.", aids=("A2",))]))) == ["19"]


# ---------------------------------------------------------------- 계산값: 인용 근거로 다시 계산될 때만, 규칙 이름과 함께

def test_difference_and_change_rate():
    g = status("A2", "Mastercard 주식 수는 228.1만 주에서 199.0만 주로 29.1만 주 줄었다(E22).", ["E22"])
    assert g["pass"] and rule_of(g, "가정 A2 상태 설명", "29.1만")["rule"] == "difference"
    assert bad(status("A2", "Mastercard 주식 수는 228.1만 주에서 199.0만 주로 29.3만 주 줄었다(E22).", ["E22"])) == ["29.3만"]
    # '…에서'(시작값) 자리의 숫자는 차이로 받지 않는다
    assert bad(status("A2", "Mastercard 주식 수는 29.1만 주에서 199.0만 주로 줄었다(E22).", ["E22"])) == ["29.1만"]
    g = status("A4", "주식 보유액은 2024-12-31 이후 55.8% 줄었다(E21).", ["E21"])
    assert g["pass"] and rule_of(g, "가정 A4 상태 설명", "55.8%")["rule"] == "change_rate"
    assert bad(status("A4", "주식 보유액은 2024-12-31 이후 57.8% 줄었다(E21).", ["E21"])) == ["57.8%"]
    g = status("A4", "주식 보유액이 10.1억 달러 줄었다(E7).", ["E7"])  # 보유액 old − new
    assert g["pass"] and rule_of(g, "가정 A4 상태 설명", "10.1억")["rule"] == "difference"


def test_multiple_and_sum():
    g = status("A3", "연환산 회전율 3.8%는 분기 0.95%에 4를 곱한 값이다(E7).", ["E7"])
    assert g["pass"] and rule_of(g, "가정 A3 상태 설명", "4")["rule"] == "multiple"
    assert bad(status("A3", "연환산 회전율 3.8%는 분기 0.95%에 5를 곱한 값이다(E7).", ["E7"])) == ["5"]
    # 심사자 제안 문구(F8): 직전 4개 분기 분기 회전율의 합 = 연환산 회전율 합 ÷ 4
    g = status("A3", "직전 4개 분기 분기 회전율의 합은 22.4%다(E21).", ["E21"])
    assert g["pass"] and rule_of(g, "가정 A3 상태 설명", "22.4%")["rule"] == "sum"
    assert status("A3", "최근 4개 분기 분기 회전율의 합은 18.8%다(E21).", ["E21"])["pass"]
    assert bad(status("A3", "직전 4개 분기 분기 회전율의 합은 27.0%다(E21).", ["E21"])) == ["27.0%"]


def test_counts_of_quarters_satisfying_a_condition():
    g = status("A4", "최근 11개 분기 중 10개 분기에서 순매도였다(E32).", ["E32"])
    assert g["pass"]
    assert rule_of(g, "가정 A4 상태 설명", "10")["rule"] == "count_rows(net_flow_ratio<0)"
    assert rule_of(g, "가정 A4 상태 설명", "11")["rule"] == "rows_total"
    assert bad(status("A4", "최근 11개 분기 중 9개 분기에서 순매도였다(E32).", ["E32"])) == ["9"]
    assert status("A4", "11개 분기 중 6개 분기에서 기준 -5%를 밑돌았다(E32).", ["E32"])["pass"]
    assert bad(status("A4", "11개 분기 중 7개 분기에서 기준 -5%를 밑돌았다(E32).", ["E32"])) == ["7"]
    g = status("A4", "순매매 비율이 2개 분기 연속 기준 -5%를 밑돌았다(E21).", ["E21"])
    assert g["pass"] and rule_of(g, "가정 A4 상태 설명", "2")["rule"].startswith("consecutive_rows")
    assert bad(status("A4", "순매매 비율이 3개 분기 연속 기준 -5%를 밑돌았다(E21).", ["E21"])) == ["3"]
    g = status("A4", "보유액이 18개월 사이 절반 이하로 줄었다(E21).", ["E21"])
    assert g["pass"] and rule_of(g, "가정 A4 상태 설명", "18")["rule"] == "period_span"
    assert bad(status("A4", "보유액이 24개월 사이 절반 이하로 줄었다(E21).", ["E21"])) == ["24"]


# ---------------------------------------------------------------- 추가 질의도 대조한다

def test_follow_up_questions_and_reasons_are_checked():
    q = [{"assumption_id": "A3", "question": "회전율이 높았던 이유는 무엇입니까?",
          "reason": "세 분기 연환산 회전율이 20.8%, 27.5%, 25.1%였습니다(E21)."}]
    g = check(brief(questions=q))
    assert [(u["field"], u["text"]) for u in g["unmatched"]] == [("추가 질의 1 사유", "27.5%")]
    q = [{"assumption_id": "A3", "question": "연환산 회전율이 25.5%였던 분기의 매매 배경은 무엇입니까?",
          "reason": "공개 자료로 확인할 수 없습니다."}]  # 질의에 근거를 적지 않으면 같은 가정 상태 설명의 근거로 본다
    assert check(brief(statuses={"A3": ("상태다.", ["E21"])}, questions=q))["pass"]
    assert not check(brief(statuses={"A3": ("상태다.", ["E7"])}, questions=q))["pass"]


# ---------------------------------------------------------------- 입력 다루기

def test_display_is_ignored_and_readable_numeric_strings_are_checked():
    ev = copy.deepcopy(EVIDENCE)
    ev[2]["display"] = {"positions": [{"issuer": "MASTERCARD INCORPORATED", "weight_new": 0.333}]}
    assert bad(check(brief(statuses={"A2": ("Mastercard 비중은 33.3%다(E7).", ["E7"])}), ev)) == ["33.3%"]
    # 근거 data 의 읽기용 문자열('3.8%')을 그대로 가리면 '13.8%'의 일부가 지워지고 그 숫자를 대조하지 않게 된다
    assert bad(status("A3", "연환산 회전율은 13.8%다(E8).", ["E8"])) == ["13.8%"]
    assert bad(status("A2", "Mastercard 비중은 3.8%다(E8).", ["E8"])) == ["3.8%"]


def test_pure_function_does_not_modify_inputs():
    b = brief(summary="순매매 비율은 -16.5%다(E7).")
    before = (copy.deepcopy(b), copy.deepcopy(EVIDENCE), copy.deepcopy(ASSUMPTIONS), dict(MANDATE))
    check(b)
    assert (b, EVIDENCE, ASSUMPTIONS, MANDATE) == before


# ---------------------------------------------------------------- 실제 실행에서 나온 오탐(회귀 방지)
# Form ADV 근거(type=adv)는 분기말 시점별 history[] 와 문자열 속 수치(지분 구간)를 담는다. 값은 Akre 실데이터 실행(78ec07)에서 옮겼다.
ADV = {"id": "E20", "type": "adv", "data": {
    "crd": 109242, "name": "AKRE CAPITAL MANAGEMENT, LLC", "adv_filing_date": "2025-04-28",
    "raum_total_usd": 14378542313, "accounts_total": 245, "accounts_discretionary": 245, "employees": 12,
    "employees_investment": 3, "sma_borrowings": True, "sma_derivatives": False, "item11_any_yes": False,
    "control_persons": [{"name": "SAMPLE, ALEX, A", "title": "MANAGING MEMBER, CIO", "date_acquired": "2009-06",
                         "ownership_band": "50% 이상 75% 미만"}],
    "history": [
        {"date": "2024-03-31", "file_date": "2024-03-01", "adv_filing_date": "2023-09-27", "raum_total_usd": 13714741365,
         "accounts_total": 293},
        {"date": "2024-12-31", "file_date": "2024-12-02", "adv_filing_date": "2024-03-19", "raum_total_usd": 14784344321,
         "accounts_total": 268},
        {"date": "2025-12-31", "file_date": "2025-12-01", "adv_filing_date": "2025-04-28", "raum_total_usd": 14378542313,
         "accounts_total": 245},
    ],
    "raum_change": {"from_date": "2024-12-31", "to_date": "2025-12-31", "from_usd": 14784344321, "to_usd": 14378542313,
                    "change_usd": -405802008, "change_pct": -0.0274},
    "coverage_13f": {"period": "2025-12-31", "equity_value_usd": 9120742965, "raum_usd": 14378542313, "ratio": 0.6343},
}}
HOLDING_AGE = {"id": "E19", "type": "trend", "data": {
    "period_start": "2023-06-30", "period_end": "2026-06-30", "quarter_ends": 13, "holding_age_quarters": 10.21,
    "held_4q_share": 0.952, "held_8q_share": 0.8233, "new_this_quarter_share": 0.0071}}
NEW_CHECKS = {"id": "E21", "type": "checks", "data": {"checks": [
    {"assumption_id": "A6", "label": "2년 보유 비중 60%↑", "metric": "held_8q_share", "operator": ">=", "threshold": 0.6,
     "threshold_high": None, "value": 0.84, "metric_label": "2년 이상 보유 비중", "metric_unit": "%",
     "value_text": "84.0%", "criterion_text": "60.0% 이상"},
    {"assumption_id": "A7", "label": "별도 계좌 차입 없음", "metric": "adv_sma_borrowings", "operator": "==",
     "threshold": 0, "threshold_high": None, "value": 1.0, "metric_label": "별도 계좌 차입 거래", "metric_unit": "여부",
     "value_text": "해당 있음", "criterion_text": "해당 없음"},
]}}
NEW_ASSUMPTIONS = ASSUMPTIONS + [
    {"id": "A6", "label": "2년 보유 비중 60%↑", "metric": "held_8q_share", "operator": ">=", "threshold": 0.6,
     "threshold_high": None, "importance": 4},
    {"id": "A7", "label": "별도 계좌 차입 없음", "metric": "adv_sma_borrowings", "operator": "==", "threshold": 0,
     "threshold_high": None, "importance": 4},
    {"id": "A8", "label": "운용자산 감소 20% 이내", "metric": "raum_change_pct", "operator": ">=", "threshold": -0.2,
     "threshold_high": None, "importance": 4},
]
WINDOW = {"id": "E23", "type": "trend", "data": {"window": {
    "period_start": "2024-09-30", "period_end": "2026-06-30", "quarters": 7, "equity_value_start_usd": 12017990024,
    "equity_value_end_usd": 5106870308, "change_usd": -6911119716, "change_pct": -0.5751,
    "price_effect_usd": -2485562613, "trade_effect_usd": -4425557103, "price_effect_share": 0.3596,
    "trade_effect_share": 0.6404, "net_selling_quarters": 6}}}
NEW_EVIDENCE = EVIDENCE + [ADV, HOLDING_AGE, NEW_CHECKS, WINDOW]


def new_status(aid, text, ids):
    st = {a["id"]: (f"{a['id']} 상태 설명이다.", ["E7"]) for a in NEW_ASSUMPTIONS}
    st[aid] = (text, ids)
    b = {"overall": {"recommendation": "REVIEW", "headline": "결론이다.", "summary": "요약이다(E7)."},
         "assumption_status": [{"assumption_id": k, "status": "WEAKENED", "summary": v[0], "evidence_ids": v[1]}
                               for k, v in st.items()],
         "top_signals": [], "discarded": [], "ddq_questions": []}
    return check_brief_scoped(b, NEW_EVIDENCE, NEW_ASSUMPTIONS, MANDATE)


def texts(g, field):
    return [m["text"] for m in g["matches"] if m["field"] == field]


@pytest.mark.parametrize("text", ["계좌 수는 293개에서 245개로 줄었다(E20).", "계좌 수는 293개→245개로 줄었다(E20)."])
def test_adv_account_counts_in_history_rows_are_found(text):
    g = new_status("A8", text, ["E20"])
    assert g["pass"], g["unmatched"]
    paths = {m["text"]: m["path"] for m in g["matches"]}
    assert paths["293"] == "history[0].accounts_total" and paths["245"] in ("accounts_total", "history[2].accounts_total")
    assert bad(new_status("A8", "계좌 수는 293개에서 240개로 줄었다(E20).", ["E20"])) == ["240"]
    assert bad(new_status("A8", "계좌 수는 293개에서 245개로 줄었다(E7).", ["E7"])) == ["293", "245"]  # ADV 를 인용하지 않음
    g = new_status("A8", "계좌 수는 293개에서 245개로 48개 줄었다(E20).", ["E20"])  # 분기말 시점별 행(date)의 차이
    assert g["pass"] and rule_of(g, "가정 A8 상태 설명", "48")["rule"] == "difference"


def test_adv_ownership_band_inside_a_string_is_evidence():
    assert new_status("A8", "CIO가 지분 50% 이상 75% 미만의 지배 주주로 올라 있다(E20).", ["E20"])["pass"]
    assert bad(new_status("A8", "CIO가 지분 50% 이상 80% 미만의 지배 주주로 올라 있다(E20).", ["E20"])) == ["80%"]


def test_adv_raum_change_and_coverage():
    assert new_status("A8", "규제 기준 운용자산 1년 변화율은 -2.7%로 기준 -20% 안이다(E20).", ["E20"])["pass"]
    assert new_status("A8", "규제 기준 운용자산은 2.7% 줄었다(E20).", ["E20"])["pass"]
    assert new_status("A8", "13F 주식 보유액은 규제 기준 운용자산의 63.4%다(E20).", ["E20"])["pass"]
    assert bad(new_status("A8", "규제 기준 운용자산 1년 변화율은 -3.7%다(E20).", ["E20"])) == ["-3.7%"]


@pytest.mark.parametrize("text", [
    "2년 이상 보유 비중은 84.0%로 기준 60%를 웃돈다(E21).",
    "현재 주식 보유액 가운데 2년 이상 빠짐없이 보유한 종목의 비중은 84.0%로 기준 60%를 웃돈다(E21).",
    "2년 보유 비중 60%↑(A6) 가정은 유지된다. 2년 이상 보유 비중은 84.0%다(E21).",
])
def test_numbers_inside_metric_and_assumption_names_are_not_numbers(text):
    g = new_status("A6", text, ["E21"])
    assert g["pass"], g["unmatched"]
    assert "2" not in texts(g, "가정 A6 상태 설명")
    assert bad(new_status("A6", "2년 이상 보유 비중은 86.0%다(E21).", ["E21"])) == ["86.0%"]


def test_metric_spec_labels_are_masked():
    g = new_status("A3", "최근 4개 분기 회전율(보유내역 기반 추정)은 기준 20%를 넘지 않았다(E8).", ["E8"])
    assert g["pass"] and texts(g, "가정 A3 상태 설명") == ["20%"]


@pytest.mark.parametrize("ref", ["Item 5.K.(2)", "Item 11", "Part 2A", "Section 7.B.(1)", "Schedule A", "Item 5.F"])
def test_form_item_references_are_identifiers(ref):
    g = new_status("A7", f"Form ADV {ref}에 별도 운용 계좌 고객을 위한 차입 거래가 해당 있음으로 보고됐다(E20).", ["E20", "E21"])
    assert g["pass"] and g["numbers_checked"] == 0, (ref, g["unmatched"])


def test_decimal_quarter_counts_are_checked_not_split():
    g = new_status("A6", "평균 보유 기간도 약 10.21개 분기로 길다(E19).", ["E19"])
    assert g["pass"] and texts(g, "가정 A6 상태 설명") == ["10.21"]
    assert bad(new_status("A6", "평균 보유 기간도 약 10.5개 분기로 길다(E19).", ["E19"])) == ["10.5"]
    assert new_status("A6", "2024년 2분기 15.7%부터 꾸준히 올랐다(E21).", ["E21"])["numbers_checked"] == 1  # '2분기'는 날짜


def test_unknown_evidence_types_are_handled():
    perf = {"id": "E40", "type": "performance", "data": {"period": "2026-06-30", "return_1y_pct": 12.3, "funds": 4,
                                                          "mystery_metric": 7, "notes": ["벤치마크 대비 -1.5%p"]}}
    b = {"overall": {"recommendation": "REVIEW", "headline": "결론이다.",
                     "summary": "1년 수익률은 12.3%이고 펀드 4개를 운용한다. 지표 값은 7이다(E40)."},
         "assumption_status": [], "top_signals": [], "discarded": [], "ddq_questions": []}
    g = check_brief_scoped(b, EVIDENCE + [perf], ASSUMPTIONS, MANDATE)
    assert g["pass"], g["unmatched"]
    b["overall"]["summary"] = "1년 수익률은 13.3%이고 펀드 5개를 운용한다(E40)."
    assert bad(check_brief_scoped(b, EVIDENCE + [perf], ASSUMPTIONS, MANDATE)) == ["13.3%", "5"]


def test_bare_weight_word_in_a_holding_age_item_means_that_metric():
    # 실제 실행(78ec07): '2년 이상'을 쓰지 않고 '장기간 … 비중'이라고만 적었다. 항목의 가정(A6)이 2년 이상 보유 비중이다.
    g = new_status("A6", "현재 주식 보유액 가운데 장기간 빠짐없이 보유해 온 종목의 비중은 84.0%로 기준 60%를 웃돈다(E21).", ["E21"])
    assert g["pass"], g["unmatched"]
    assert bad(new_status("A6", "장기간 보유해 온 종목의 비중은 20.0%다(E7, E21).", ["E7", "E21"])) == ["20.0%"]  # 최대 비중 값


def test_share_named_with_a_period_word_is_a_ratio():
    # 실제 실행(5c8264): 'new_this_quarter_share' 를 분기 수로 잘못 분류하면 '0.7%'를 찾지 못한다
    assert new_status("A6", "이번 분기 신규 편입 비중은 0.7% 수준으로 작다(E19).", ["E19"])["pass"]
    assert bad(new_status("A6", "이번 분기 신규 편입 비중은 1.7% 수준으로 작다(E19).", ["E19"])) == ["1.7%"]


def test_new_trend_window_and_holding_age_wording():
    # 실제 실행(60866b·cb1f79·29f010)에서 본 문장: 13F 보유액의 여러 분기 변화율과 매매·주가 효과의 몫, 보유 기간 비중
    assert new_status("A8", "13F 주식 보유액은 일곱 분기 동안 57.5% 줄었다(E23).", ["E23"])["pass"]
    assert bad(new_status("A8", "13F 주식 보유액은 일곱 분기 동안 64.0% 줄었다(E23).", ["E23"])) == ["64.0%"]  # 매매 효과의 몫
    assert new_status("A8", "감소분의 64.0%가 매매 효과였다(E23).", ["E23"])["pass"]
    assert new_status("A6", "보유액의 95.2%가 4개 분기 이상 연속 보유 종목이다(E19).", ["E19"])["pass"]
    assert bad(new_status("A6", "보유액의 82.3%가 4개 분기 이상 연속 보유 종목이다(E19).", ["E19"])) == ["82.3%"]  # 2년 이상 값
    assert new_status("A8", "운용자산 값은 연 1회 갱신된다(E20).", ["E20"])["numbers_checked"] == 0  # 지표 설명의 갱신 주기
    assert new_status("A8", "규제 기준 운용자산은 147.8억 달러에서 143.8억 달러로 -2.7%여서 기준 안이다(E20).", ["E20"])["pass"]
    assert bad(new_status("A8", "규제 기준 운용자산은 147.8억 달러에서 143.8억 달러로 -57.5%다(E20, E23).",
                          ["E20", "E23"])) == ["-57.5%"]  # 13F 보유액의 변화율을 운용자산 변화율 자리에


def test_planned_evidence_types_degrade_gracefully():
    # nport·brochure·fund_search·performance_trend 모양을 가정한 근거: 처음 보는 키도 종류를 짐작해 대조하고, 틀린 값은 반려한다
    ev = [
        {"id": "E30", "type": "nport", "data": {"series_id": "S000012345", "period": "2026-06-30", "net_assets_usd": 2500000000,
                                                "holdings": [{"name": "APPLE INC", "pct_of_net_assets": 5.21, "value_usd": 130250000},
                                                             {"name": "VISA INC", "pct_of_net_assets": 0.85, "value_usd": 21250000}]}},
        {"id": "E31", "type": "brochure", "data": {"sections": [{"item": "Item 5", "title": "Fees and Compensation",
                                                                 "text": "운용 보수는 연 1.0%이며 최소 계좌 규모는 500만 달러다."}]}},
        {"id": "E32", "type": "fund_search", "data": {"funds": [{"name": "AKRE FOCUS FUND", "series_id": "S000027381",
                                                                 "share_classes": 3}]}},
        {"id": "E33", "type": "performance_trend", "data": {"rows": [
            {"period": "2025-12-31", "return_1y": 0.123, "benchmark_return_1y": 0.141},
            {"period": "2026-06-30", "return_1y": -0.052, "benchmark_return_1y": 0.031}]}},
    ]
    b = {"overall": {"recommendation": "REVIEW", "headline": "결론이다.", "summary":
                     "펀드 순자산은 25억 달러이고 Apple 비중은 5.21%, Visa 비중은 0.85%다(E30). Form ADV Part 2A Item 5에 따르면 "
                     "운용 보수는 연 1.0%이고 최소 계좌 규모는 500만 달러다(E31). 주식 종류는 3개다(E32). "
                     "1년 수익률은 -5.2%로 벤치마크 3.1%를 밑돌았다(E33)."},
         "assumption_status": [], "top_signals": [], "discarded": [], "ddq_questions": []}
    g = check_brief_scoped(b, ev, [], {})
    assert g["pass"], g["unmatched"]
    b["overall"]["summary"] = "Visa 비중은 0.95%이고 1년 수익률은 -4.2%다(E30, E33)."
    assert bad(check_brief_scoped(b, ev, [], {})) == ["0.95%", "-4.2%"]


# ---------------------------------------------------------------- 브로셔·N-PORT·펀드 검색·성과 근거(v2 실행에서 본 문장과 그 변형)
NPORT = {"id": "E50", "type": "nport", "data": {
    "series_id": "S000026760", "series_name": "Akre Focus Fund", "tickers": ["AKREX", "AKRIX", "AKRSX"],
    "series_chain": [{"series_id": "S000026760", "series_name": "Akre Focus Fund"},
                     {"series_id": "S000089351", "series_name": "Akre Focus ETF"}],
    "quarters": [
        {"period_end": "2024-07-31", "net_assets_usd": 12977917628, "prior_period_end": "2024-04-30",
         "prior_net_assets_usd": 12129123463, "sales_usd": 797148496, "reinvestment_usd": 0, "redemption_usd": 665123346,
         "net_flow_usd": 132025150, "net_flow_ex_reinvestment_usd": 132025150, "net_flow_ratio": 0.0109},
        {"period_end": "2024-10-31", "net_assets_usd": 12662625829, "prior_period_end": "2024-07-31",
         "prior_net_assets_usd": 12977917628, "sales_usd": 514246449, "reinvestment_usd": 0, "redemption_usd": 1008858260,
         "net_flow_usd": -494611811, "net_flow_ex_reinvestment_usd": -494611811, "net_flow_ratio": -0.0381},
        {"period_end": "2025-01-31", "net_assets_usd": 12687242019, "prior_period_end": "2024-10-31",
         "prior_net_assets_usd": 12662625829, "sales_usd": 691281557, "reinvestment_usd": 468048835,
         "redemption_usd": 1544303350, "net_flow_usd": -384972958, "net_flow_ex_reinvestment_usd": -853021793,
         "net_flow_ratio": -0.0304,
         "notes": ["재투자(분배금을 다시 사들인 금액)가 유입에 들어 있다. 판매 − 환매만 보려면 net_flow_ex_reinvestment_usd"]},
    ],
    "calendar_quarters": [
        {"quarter_end": "2024-03-31", "net_flow_usd": 509355627, "ratio_base_date": None, "ratio_base_usd": None,
         "net_flow_ratio": None, "notes": ["분기 시작 전에 공개된 순자산이 없어 비율을 계산하지 않음"]},
        {"quarter_end": "2024-06-30", "net_flow_usd": -630105061, "ratio_base_date": "2024-01-31",
         "ratio_base_usd": 12939541669, "net_flow_ratio": -0.0487, "notes": ["분모 순자산은 2024-01-31 기준(분기 시작보다 2개월 앞섬)"]},
        {"quarter_end": "2024-09-30", "net_flow_usd": -635186823, "ratio_base_date": "2024-04-30",
         "ratio_base_usd": 12129123463, "net_flow_ratio": -0.0524, "notes": ["분모 순자산은 2024-04-30 기준(분기 시작보다 2개월 앞섬)"]},
        {"quarter_end": "2024-12-31", "net_flow_usd": -107826215, "ratio_base_date": "2024-07-31",
         "ratio_base_usd": 12977917628, "net_flow_ratio": -0.0083, "notes": ["분모 순자산은 2024-07-31 기준(분기 시작보다 2개월 앞섬)"]},
    ]}}
FUND_SEARCH = {"id": "E51", "type": "fund_search", "data": {"query": "Akre Focus", "candidates": [
    {"series_id": "S000089351", "series_name": "Akre Focus ETF", "tickers": ["AKRE"], "classes": 1},
    {"series_id": "S000026760", "series_name": "Akre Focus Fund", "tickers": ["AKREX", "AKRIX", "AKRSX"], "classes": 3}]}}
BROCHURE = {"id": "E52", "type": "brochure", "data": {
    "crd": 109242, "strategy_similarity": 0.99, "aum": {"as_of": "2024-12-31", "total_usd": 14300000000},
    "key_personnel": [{"name": "John Neff", "joined_year": 2009}, {"name": "Charles T. Akre, Jr", "joined_year": 1989}],
    "previous": {"filed_date": "2024-03-19", "key_personnel": ["John Neff", "Charles T. Akre, Jr"]}}}
PERF_TREND = {"id": "E53", "type": "performance_trend", "data": {
    "period_start": "2024-06-30", "period_end": "2026-06-30", "n_quarters": 8,
    "rows": [{"period": p, "covered_return_pct": 0.02, "benchmark_return_pct": 0.02 - x, "excess_return_pct": x}
             for p, x in (("2024-09-30", 0.01), ("2024-12-31", -0.02), ("2025-03-31", 0.03), ("2025-06-30", 0.005),
                          ("2025-09-30", -0.01), ("2025-12-31", 0.02), ("2026-03-31", -0.004), ("2026-06-30", 0.012))],
    "n_quarters_with_benchmark": 8, "n_quarters_above_benchmark": 5}}
V2_ASSUMPTIONS = ASSUMPTIONS + [{"id": "A9", "label": "핵심 운용역 유지", "metric": "qualitative", "operator": "none",
                                 "threshold": None, "threshold_high": None}]
V2_EVIDENCE = EVIDENCE + [NPORT, FUND_SEARCH, BROCHURE, PERF_TREND, WINDOW]


def v2_status(aid, text, ids):
    b = {"overall": {"recommendation": "WATCH", "headline": "결론이다.", "summary": "요약이다(E7)."},
         "assumption_status": [{"assumption_id": aid, "status": "HOLDS", "summary": text, "evidence_ids": ids}],
         "top_signals": [], "discarded": [], "changes_since_last": [], "ddq_questions": []}
    return check_brief_scoped(b, V2_EVIDENCE, V2_ASSUMPTIONS, MANDATE)


@pytest.mark.parametrize("text,bad_numbers", [
    ("2025-01-31 분기 판매 − 환매는 -8.5억 달러다(E50).", []),
    ("판매 6.9억 달러에서 환매 15.4억 달러를 빼면 -8.5억 달러다(E50).", []),
    ("분배금 재투자 4.7억 달러를 넣으면 순유출은 3.8억 달러다(E50).", []),
    ("순유출은 순자산 대비 -3.0%다(E50).", []),
    ("비율의 분모는 분기 시작 두 달 전 순자산이다(E50).", []),
    ("비율의 분모는 분기 시작 2개월 전 순자산이다(E50).", []),   # 메모 '분기 시작보다 2개월 앞섬'
    ("2024년 2분기 비율의 분모 순자산은 129.4억 달러다(E50).", []),
    ("분모 순자산은 129.4억 달러다(E50).", ["129.4억"]),  # 분기를 말하지 않으면 최신 분기(2024-12-31) 분모 129.8억이어야 한다
    ("순자산은 126.6억 달러에서 126.9억 달러로 0.2억 달러 늘었다(E50).", []),  # prior_net_assets → net_assets
    ("3개 분기 연속 순유출이다(E50).", []),                        # 첫 분기 비율이 비어 있어도 센다
    ("전환 전후 시리즈 2개를 이어 붙인 값이다(E50).", []),           # 목록의 원소 수
    ("판매 − 환매는 -9.5억 달러다(E50).", ["-9.5억"]),
    ("순유출은 순자산 대비 -14.3%다(E50).", ["-14.3%"]),
    ("비율의 분모는 분기 시작 5개월 전 순자산이다(E50).", ["5"]),
    ("5개 분기 연속 순유출이다(E50).", ["5"]),
    ("전환 전후 시리즈 3개를 이어 붙인 값이다(E50).", ["3"]),
])
def test_nport_flow_wording(text, bad_numbers):
    assert bad(v2_status("A4", text, ["E50"])) == bad_numbers


@pytest.mark.parametrize("text,ids,bad_numbers", [
    ("펀드 후보 2개 가운데 Akre Focus Fund를 골랐다(E51).", ["E51"], []),
    ("펀드 후보는 2개다(E51).", ["E51"], []),
    ("Akre Focus Fund는 주식 클래스 3개를 둔다(E51).", ["E51"], []),
    ("펀드 후보 5개 가운데 하나를 골랐다(E51).", ["E51"], ["5"]),
    ("전략 문구 유사도 0.99로 1년 전 판과 거의 같다(E52).", ["E52"], []),
    ("전략 문구 유사도는 99%다(E52).", ["E52"], []),
    ("전략 문구 유사도 0.89로 1년 전 판과 다르다(E52).", ["E52"], ["0.89"]),
    ("핵심 인력 2명이 1년 전 브로셔와 같다(E52).", ["E52"], []),
    ("핵심 인력 3명이 1년 전 브로셔와 같다(E52).", ["E52"], ["3"]),
    ("8개 분기 중 5개 분기에서 벤치마크를 웃돌았다(E53).", ["E53"], []),
    ("8개 분기 중 6개 분기에서 벤치마크를 웃돌았다(E53).", ["E53"], ["6"]),
])
def test_fund_search_brochure_and_performance_wording(text, ids, bad_numbers):
    assert bad(v2_status("A9", text, ids)) == bad_numbers


def test_money_subject_right_before_a_percent_is_its_metric():
    # 실제 실행(6733ed): '순매도'가 앞에 있어도 % 바로 앞의 '보유액이'가 그 %의 대상(보유액 변화율)이다
    assert v2_status("A4", "순매도로 13F 주식 보유액이 57.5% 줄었다(E23).", ["E23"])["pass"]
    assert bad(v2_status("A4", "순매도로 13F 주식 보유액이 64.0% 줄었다(E23).", ["E23"])) == ["64.0%"]
    # 실제 실행(852f6a): '(주식 보유액 대비)'는 분모라서 대상이 아니다
    assert v2_status("A2", "상위 10종목 비중(주식 보유액 대비)은 87.9%다(E7).", ["E7"])["pass"]
    assert bad(v2_status("A2", "상위 10종목 비중(주식 보유액 대비)은 57.5%다(E7, E23).", ["E7", "E23"])) == ["57.5%"]


PERFORMANCE = {"id": "E60", "type": "performance", "data": {
    "period_old": "2026-03-31", "period_new": "2026-06-30", "measure": "보유 종목 기준 분기 수익률(추정)",
    "covered_return_pct": 0.0523, "covered_weight": 0.921, "contribution_total_pp": 0.0481, "positions_covered": 18,
    "n_issuers_covered": 17, "excluded": {"new_positions": 1, "new_weight": 0.022},
    "top_contributors": [{"issuer": "MASTERCARD INCORPORATED", "ticker": "MA", "sector": "Financials", "weight_old": 0.1864,
                          "return_pct": 0.1234, "contribution_pp": 0.023}],
    "sectors": [{"sector": "Financials", "weight_old": 0.352, "weight_new": 0.383, "weight_change_pp": 0.031,
                 "covered_weight": 0.35, "return_pct": 0.071, "contribution_pp": 0.025}],
    "sector_drift_pct": 0.045, "benchmark": {"name": "S&P 500", "return_pct": 0.031, "excess_return_pct": 0.0213}}}


@pytest.mark.parametrize("text,bad_numbers", [
    ("보유 종목 기준 분기 수익률(추정)은 5.2%로 벤치마크 3.1%를 2.1%p 웃돌았다(E60).", []),  # 벤치마크와의 비교는 기준 자리가 아니다
    ("커버리지는 92.1%다(E60).", []),
    ("계산에 들어간 종목 비중은 92.1%다(E60).", []),
    ("계산에 들어간 종목은 보유액의 92.1%다(E60).", []),
    ("기여도 1위는 Mastercard로 수익률 12.3%, 기여도 2.3%p다(E60).", []),
    ("금융 업종 비중은 35.2%에서 38.3%로 3.1%p 늘었다(E60).", []),
    ("커버리지는 82.1%다(E60).", ["82.1%"]),
    ("Mastercard 비중은 92.1%다(E60).", ["92.1%"]),  # 계산에 들어간 비중을 한 종목의 비중 자리에
    ("보유 종목 기준 분기 수익률(추정)은 5.2%로 벤치마크 3.5%를 웃돌았다(E60).", ["3.5%"]),
])
def test_performance_wording(text, bad_numbers):
    b = {"overall": {"recommendation": "WATCH", "headline": "결론이다.", "summary": "요약이다(E7)."},
         "assumption_status": [{"assumption_id": "A9", "status": "HOLDS", "summary": text, "evidence_ids": ["E60"]}],
         "top_signals": [], "discarded": [], "changes_since_last": [], "ddq_questions": []}
    assert bad(check_brief_scoped(b, EVIDENCE + [PERFORMANCE], V2_ASSUMPTIONS, MANDATE)) == bad_numbers


@pytest.mark.parametrize("text,ids,bad_numbers", [
    # 실제 실행(6c5272): '범위'가 붙어도 두 끝이 모두 인용 근거의 측정값이면 기준값이 아니라 측정 범위다
    ("보유 종목 수는 8개 분기 동안 18~19개 범위를 지켰다(E21).", ["E21"], []),
    ("보유 종목 수는 19개로 범위 15~19개 안이다(E8, E21).", ["E8", "E21"], ["19"]),  # 기준 범위(15~25)의 끝을 바꾼 경우는 그대로 잡는다
])
def test_live_measured_range_case(text, ids, bad_numbers):
    assert bad(v2_status("A1", text, ids)) == bad_numbers


@pytest.mark.parametrize("text,bad_numbers", [
    # 실제 실행(a5206d): 숫자 뒤의 '1년 이상 보유'가 그 %의 지표다('1'에서 끊지 않는다)
    ("지금 보유액의 95.2%가 1년 이상 보유 종목이다(E19).", []),
    ("지금 보유액의 82.3%가 1년 이상 보유 종목이다(E19).", ["82.3%"]),
])
def test_live_post_label_case(text, bad_numbers):
    assert bad(new_status("A6", text, ["E19"])) == bad_numbers


@pytest.mark.parametrize("text,bad_numbers", [
    # 실제 실행(47dca1·cbe127): '순매도(…)로', '순매도(…) 속에'는 원인·배경이고 %는 보유액의 변화율이다
    ("13F 주식 보유액이 순매도(자금 유출 가능성)로 57.5% 줄었다(E23).", []),
    ("13F 주식 보유액은 순매도(자금 유출 가능성) 속에 57.5% 줄었다(E23).", []),
    ("13F 주식 보유액은 순매도(자금 유출 가능성) 속에 64.0% 줄었다(E23).", ["64.0%"]),
])
def test_flow_word_as_cause_is_not_the_metric(text, bad_numbers):
    assert bad(v2_status("A4", text, ["E23"])) == bad_numbers


# 실제 실행(852f6a·70da5a)의 첫 제출에서 반려된 문장
THEME_EVIDENCE = [
    {"id": "E5", "type": "nport", "data": {"asset_mix": {"level3_share": 0.027}}},
    {"id": "E6", "type": "nport", "data": {"asset_mix": {"level3_share": 0.031}}},
    {"id": "E15", "type": "position", "data": {"issuer": "SPACE EXPLORATION TECHNOLOGIES CORP", "status": "new",
                                               "shares_new": 2502000, "value_new_usd": 270000000, "price_effect_usd": 0,
                                               "trade_effect_usd": 270000000}},
    {"id": "E22", "type": "trend", "data": {"rows": [
        {"period": "2024-12-31", "max_position_weight": 0.1687, "max_position_issuer": "MASTERCARD INCORPORATED"},
        {"period": "2026-06-30", "max_position_weight": 0.2001, "max_position_issuer": "MASTERCARD INCORPORATED"}]}},
]
THEME_ASSUMPTIONS = [
    {"id": "A1", "label": "주제 관련 주식 65% 이상", "statement": "주제 관련 주식이 순자산의 65% 이상이다.",
     "metric": "qualitative", "operator": "none", "threshold": None, "threshold_high": None},
    {"id": "A2", "label": "최대 비중 20% 이하", "statement": "단일 종목 최대 비중이 한도 20% 이하다.",
     "metric": "max_position_weight", "operator": "<=", "threshold": 0.2, "threshold_high": None},
]


def theme_status(aid, text, ids):
    b = {"overall": {"recommendation": "WATCH", "headline": "결론이다.", "summary": "요약이다."},
         "assumption_status": [{"assumption_id": aid, "status": "HOLDS", "summary": text, "evidence_ids": ids}],
         "top_signals": [], "discarded": [], "changes_since_last": [], "ddq_questions": []}
    return check_brief_scoped(b, THEME_EVIDENCE, THEME_ASSUMPTIONS, {})


@pytest.mark.parametrize("aid,text,ids,bad_numbers", [
    ("A1", "공정가치 3단계 자산 비중이 2.7%에서 3.1%로 올랐다(E5, E6).", ["E5", "E6"], []),   # '3단계'는 용어
    ("A1", "공정가치 3단계 자산 비중이 2.7%에서 3.1%로 올랐다(E6).", ["E6"], ["2.7%"]),      # E5 를 인용하지 않으면 반려(참 오류)
    ("A1", "반대 측은 12개 공시 분기 추이로 추세임을 확인했다(E5).", ["E5"], []),
    ("A1", "주제 관련 주식이 순자산의 65% 이상인지는 공개 자료로 잴 수 없다(E5).", ["E5"], []),  # 가정 문장의 수치
    ("A1", "한 종목으로 65% 합계를 확인할 수는 없다(E5).", ["E5"], []),
    ("A1", "주제 관련 주식이 순자산의 75% 이상인지는 공개 자료로 잴 수 없다(E5).", ["E5"], ["75%"]),
    ("A2", "기술주 비중은 20%다(E15).", ["E15"], ["20%"]),  # 기준 수치가 있는 가정의 문장 수치(20%)는 측정값 자리에서 받지 않는다
    ("A1", "새로 편입한 SpaceX는 250.2만 주, 2.7억 달러어치로 주가 효과 없이 모두 매매 효과다(E15).", ["E15"], []),
    ("A2", "Mastercard는 매수 없이 오른 비중이지만, 2024년 말 16.9%부터 집중도가 커지는 흐름이다(E22).", ["E22"], []),
    ("A2", "순매도 국면에서 2024년 말 16.9%부터 집중도가 꾸준히 커지고 있다(E22).", ["E22"], []),
    ("A2", "순매도 국면에서 2024년 말 18.9%부터 집중도가 꾸준히 커지고 있다(E22).", ["E22"], ["18.9%"]),
])
def test_live_first_submission_cases(aid, text, ids, bad_numbers):
    assert bad(theme_status(aid, text, ids)) == bad_numbers


@pytest.mark.parametrize("text,ids,bad_numbers", [
    # N-PORT 펀드 자금 흐름은 13F 매매 효과·운용자산과 다른 값이다(v2 주입 실험에서 본 놓침)
    ("매매 효과는 -10.1억 달러다(E7, E50).", ["E7", "E50"], []),
    ("매매 효과는 -8.5억 달러다(E7, E50).", ["E7", "E50"], ["-8.5억"]),        # 펀드 순유출(판매 − 환매) 값
    ("Akre Focus Fund 순유출은 8.5억 달러다(E50).", ["E50"], []),
    ("펀드 순자산은 126.9억 달러다(E50).", ["E50"], []),
    ("Akre Focus Fund도 2024년 2~4분기 순유출이었다(E50).", ["E50"], []),       # '2~4분기'는 날짜
])
def test_fund_flows_are_their_own_metric(text, ids, bad_numbers):
    assert bad(v2_status("A4", text, ids)) == bad_numbers


def test_raum_change_holding_age_and_other_managers_wording():
    assert new_status("A8", "규제 기준 운용자산 1년 변화율은 -2.7%다(E20, E23).", ["E20", "E23"])["pass"]
    assert bad(new_status("A8", "규제 기준 운용자산 1년 변화율은 -57.5%다(E20, E23).", ["E20", "E23"])) == ["-57.5%"]
    assert new_status("A6", "현재 주식 보유액의 82.3%가 8개 분기 전부터 빠짐없이 보유한 종목이다(E19).", ["E19"])["pass"]
    assert bad(new_status("A6", "현재 주식 보유액의 95.2%가 8개 분기 전부터 빠짐없이 보유한 종목이다(E19).",
                          ["E19"])) == ["95.2%"]  # 1년 이상 보유 비중 값
    cover = {"id": "E70", "type": "filing", "data": {"rows": 18, "other_managers_count": 1}}
    b = {"overall": {"recommendation": "WATCH", "headline": "결론이다.", "summary": "요약이다."},
         "assumption_status": [], "top_signals": [], "changes_since_last": [], "ddq_questions": [],
         "discarded": [{"signal_id": "S2", "reason": "13F 표지에 투자 재량을 공유하는 다른 운용사 1곳이 함께 적혔다(E70)."}]}
    assert check_brief_scoped(b, EVIDENCE + [cover], ASSUMPTIONS, MANDATE)["pass"]
    b["discarded"][0]["reason"] = "13F 표지에 투자 재량을 공유하는 다른 운용사 18곳이 함께 적혔다(E70)."
    assert bad(check_brief_scoped(b, EVIDENCE + [cover], ASSUMPTIONS, MANDATE)) == ["18"]  # 보유 종목 행 수


def test_older_live_first_submission_cases():
    # 80c727: 제목처럼 조사 없이 쓴 '13F 보유액 57.5% 감소'도 보유액의 변화율이다
    assert v2_status("A4", "순매도 지속, 13F 보유액 57.5% 감소(E23).", ["E23"])["pass"]
    # cb1f79: 옵션 가정 항목에서 '비중'만 적으면 옵션 비중(기초자산 기준)이다
    assert status("A5", "옵션 미사용은 가이드라인과 직결되는 가정이다. 비중은 0.3%로 작지만 반증 조건이다(E7).", ["E7"])["pass"]
    assert bad(status("A5", "옵션 미사용은 가이드라인과 직결되는 가정이다. 비중은 20.0%로 작지 않다(E7).", ["E7"])) == ["20.0%"]
    # b57948: '계좌 245개 기준이어서'는 셈의 바탕이지 기준값이 아니다
    assert new_status("A7", "이 답은 운용사 전체 일임 계좌 245개 기준이어서 위탁 계좌 해당 여부는 알 수 없다(E20).", ["E20"])["pass"]
    assert bad(new_status("A7", "이 답은 운용사 전체 일임 계좌 300개 기준이어서 위탁 계좌 해당 여부는 알 수 없다(E20).",
                          ["E20"])) == ["300"]
    # 9e8266·74364b: 쉼표로 묶은 수의 소수부('4,665.6억')
    adv = {"id": "E11", "type": "adv", "data": {"raum_total_usd": 466563043063,
                                               "raum_change": {"change_pct": 0.1656, "from_usd": 400289337103}}}
    b = {"overall": {"recommendation": "WATCH", "headline": "결론이다.", "summary": "요약이다."},
         "assumption_status": [{"assumption_id": "A1", "status": "HOLDS", "evidence_ids": ["E11"],
                                "summary": "규제 기준 운용자산은 1년 전 공개값보다 16.6% 늘어 4,665.6억 달러다(E11)."}],
         "top_signals": [], "discarded": [], "changes_since_last": [], "ddq_questions": []}
    assert check_brief_scoped(b, EVIDENCE + [adv], ASSUMPTIONS, MANDATE)["pass"]
    b["assumption_status"][0]["summary"] = "규제 기준 운용자산은 466.6억 달러다(E11)."
    assert bad(check_brief_scoped(b, EVIDENCE + [adv], ASSUMPTIONS, MANDATE)) == ["466.6억"]


def test_coverage_written_as_capture_weight():
    # test_performance 에서 본 문장: '포착 비중'도 커버리지(계산에 들어간 보유 비중)다
    b = {"overall": {"recommendation": "WATCH", "headline": "결론이다.", "summary": "요약이다."},
         "assumption_status": [{"assumption_id": "A9", "status": "HOLDS", "evidence_ids": ["E60"],
                                "summary": "보유 종목 기준 분기 수익률(추정)은 5.2%이고 포착 비중은 92.1%다(E60)."}],
         "top_signals": [], "discarded": [], "changes_since_last": [], "ddq_questions": []}
    assert check_brief_scoped(b, EVIDENCE + [PERFORMANCE], V2_ASSUMPTIONS, MANDATE)["pass"]
    b["assumption_status"][0]["summary"] = "보유 종목 기준 분기 수익률(추정)은 5.2%이고 포착 비중은 20.0%다(E7, E60)."
    assert bad(check_brief_scoped(b, EVIDENCE + [PERFORMANCE], V2_ASSUMPTIONS, MANDATE)) == ["20.0%"]


# 펀드 모드 실제 실행(VUG d59a06·ARKK a8f689)에서 반려된 문장. 근거 모양은 fund_performance(수익률은 비율로 저장)와
# 보유 종목 비교. 'S&P Global Inc'는 지수 이름 'S&P 500'과 앞부분이 같고, 'Tesla Inc'는 'TESLA INC'와 대소문자만 다르다.
FUND_PERF = {"id": "E80", "type": "fund_performance", "data": {
    "fund": {"name": "Sample Growth ETF", "ticker": "SGE"},
    "benchmark": {"label": "iShares Core S&P 500 ETF(IVV)", "available": True},
    "returns": {"window": {"months": 3, "fund_return_pct": 0.187, "benchmark_return_pct": 0.1519,
                           "excess_return_pct": 0.0351, "months_beat": 2}},
    "drivers": {
        "top_contributors": [{"issuer": "10X GENOMICS INC", "ticker": "TXG", "weight_old": 0.0231, "return_pct": 1.1438,
                              "contribution_pp": 0.0264}],
        "top_detractors": [{"issuer": "TESLA INC", "ticker": "TSLA", "weight_old": 0.0973, "return_pct": -0.1845,
                            "contribution_pp": -0.018},
                           {"issuer": "Intuit Inc", "ticker": "INTU", "weight_old": 0.0041, "return_pct": -0.3964,
                            "contribution_pp": -0.0016}],
        "sectors": [{"sector": "전자·컴퓨터·소프트웨어", "weight_old": 0.3289, "contribution_pp": 0.142}]}}}
FUND_HOLDINGS = {"id": "E81", "type": "compare", "data": {
    "exited_positions_top5": [{"issuer": "S&P Global Inc", "cusip": "78409V104", "weight_old": 0.0022},
                              {"issuer": "ROKU INC", "cusip": "77543R102", "weight_old": 0.0433}],
    "positions": [{"issuer": "Tesla Inc", "cusip": "88160R101", "weight_new": 0.0974}],
    "n_equity_positions": 46, "asset_mix": {"equity_share": 1.0}}}


def fund_summary(text):
    b = {"overall": {"recommendation": "WATCH", "headline": "결론이다.", "summary": text},
         "assumption_status": [{"assumption_id": "A1", "status": "HOLDS", "summary": "유지된다.",
                                "evidence_ids": ["E80", "E81"]}],
         "top_signals": [], "discarded": [], "changes_since_last": [], "ddq_questions": []}
    return check_brief_scoped(b, [FUND_PERF, FUND_HOLDINGS], [], {})


@pytest.mark.parametrize("text,bad_numbers", [
    # 1) 'S&P 500'은 지수다. 보유 종목 S&P Global 의 언급으로 보지 않는다
    ("펀드 수익률은 18.7%로 S&P 500 지수 ETF(IVV)의 15.2%보다 높았다(E80).", []),
    ("펀드 수익률은 18.7%로 IVV 15.2%보다 3.5%p 높았다(E80).", []),
    ("S&P Global(0.2%)은 전량 매도했다(E81).", []),
    ("S&P Global 비중은 2.6%였다(E80, E81).", ["2.6%"]),            # 이름을 다 적으면 그대로 종목에 묶인다
    # 2) 앞 문장의 종목이 뒤의 업종 숫자를 붙잡지 않는다
    ("Intuit가 부진했으며, 업종은 전자·컴퓨터·소프트웨어가 14.2%p를 기여했다(E80).", []),
    ("Intuit는 14.2%p를 깎았다(E80).", ["14.2%p"]),                   # 사이에 다른 대상이 없으면 종목의 값이어야 한다
    # 3) 목록의 둘째 종목('TESLA INC' = 'Tesla Inc')도 자기 값에 묶인다
    ("10X GENOMICS INC(2.6%p)가 기여했고 TESLA INC(−1.8%p)가 끌어내렸다(E80).", []),
    ("10X GENOMICS INC(2.6%p)가 기여했고 Tesla(−1.8%p)가 끌어내렸다(E80).", []),
    ("10X GENOMICS INC(−1.8%p)가 끌어내렸고 TESLA INC(2.6%p)가 기여했다(E80).", ["-1.8%p", "2.6%p"]),  # 바꿔 적으면 둘 다 반려
    # 펀드가 기여의 대상('펀드 수익률을')이면 종목의 기여도, 주어('펀드 수익률은')면 펀드 전체의 값
    ("TESLA INC는 펀드 수익률을 1.8%p 끌어내렸다(E80).", []),
    ("TESLA INC는 펀드 수익률을 2.6%p 끌어내렸다(E80).", ["2.6%p"]),
    ("TESLA INC가 부진했지만 펀드 수익률은 18.7%였다(E80).", []),
    # 실제 실행(a8f689): 종목 매도 뒤 펀드 전체의 보유 종목 수·주식 비중
    ("ROKU INC(직전 비중 4.3%) 전량 매도는 주제 종목 사이의 교체이며, 매도 뒤에도 보유 종목 수 46개와 "
     "주식 비중 100.0%가 유지돼 기준을 건드리지 않는다(E81).", []),
    ("ROKU INC 비중은 100.0%였다(E81).", ["100.0%"]),
])
def test_fund_mode_issuer_scoping(text, bad_numbers):
    assert bad(fund_summary(text)) == bad_numbers


def test_firm_metric_after_an_issuer_is_not_the_issuers_value():
    # 실제 실행(77d978): 'Mastercard 비중 20.01%, 규제 기준 운용자산 -17.8% 감소'의 %는 운용자산의 변화율이다
    b = {"overall": {"recommendation": "WATCH", "headline": "결론이다.",
                     "summary": "Mastercard 비중 20.01%, 규제 기준 운용자산 -2.7% 감소는 영향이 낮다(E7, E20)."},
         "assumption_status": [], "top_signals": [], "discarded": [], "changes_since_last": [], "ddq_questions": []}
    assert check_brief_scoped(b, NEW_EVIDENCE, NEW_ASSUMPTIONS, MANDATE)["pass"]
    b["overall"]["summary"] = "Mastercard 비중 20.01%, 규제 기준 운용자산 -3.7% 감소는 영향이 낮다(E7, E20)."
    assert bad(check_brief_scoped(b, NEW_EVIDENCE, NEW_ASSUMPTIONS, MANDATE)) == ["-3.7%"]
