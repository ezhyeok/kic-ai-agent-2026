"""수치 대조의 분기 대조: 같은 항목의 다른 분기 값을 문장이 말하는 분기의 값처럼 쓰면 반려한다(reason wrong_period).

주입 실험(docs/eval/grounding_injection.json)의 b3 — 인용 근거의 같은 필드, 다른 분기 값 — 를 잡으려고 넣었다. 근거 수치는 Akre
실데이터(2026Q1→Q2)를 줄여 옮겼다. 분기를 밝히거나 두 분기를 견주는 맞는 문장은 그대로 통과해야 한다.
"""

import glob
import json
from pathlib import Path

import pytest

from diligent.grounding import check_brief_scoped

ROOT = Path(__file__).resolve().parents[1]

TREND = [  # (분기말, 순매매 비율, 최근 4개 분기 회전율, 종목 수)
    ("2025-03-31", -0.1196, 0.074, 18), ("2025-06-30", 0.0461, 0.050, 19), ("2025-09-30", -0.022, 0.073, 19),
    ("2025-12-31", -0.0269, 0.134, 18), ("2026-03-31", -0.1577, 0.195, 19), ("2026-06-30", -0.1651, 0.205, 19),
]
EVIDENCE = [
    {"id": "E3", "type": "quarter_list", "data": {"quarters": [
        {"period": "2026-06-30", "filing_date": "2026-08-14", "filing_lag_days": 45},
        {"period": "2026-03-31", "filing_date": "2026-05-14", "filing_lag_days": 44},
        {"period": "2025-12-31", "filing_date": "2026-02-13", "filing_lag_days": 43},
    ]}},
    {"id": "E7", "type": "compare", "data": {
        "period_old": "2026-03-31", "period_new": "2026-06-30",
        "equity_value_usd": {"old": 6115870825, "new": 5106870308}, "trade_effect_usd": -1009936876,
        "n_equity_positions": {"old": 18, "new": 19},
        "max_position": {"old": {"issuer": "MASTERCARD INCORPORATED", "weight": 0.1864},
                         "new": {"issuer": "MASTERCARD INCORPORATED", "weight": 0.2001}}}},
    {"id": "E21", "type": "trend", "data": {
        "rows": [{"period": p, "net_flow_ratio": f, "turnover_ttm": t, "n_equity_positions": n} for p, f, t, n in TREND],
        "window": {"period_start": "2025-03-31", "period_end": "2026-06-30", "change_pct": -0.288}}},
    {"id": "E22", "type": "position", "data": {
        "period_old": "2026-03-31", "period_new": "2026-06-30", "issuer": "MASTERCARD INCORPORATED",
        "weight_old": 0.1864, "weight_new": 0.2001, "shares_old": 2281106, "shares_new": 1989906}},
]
ASSUMPTIONS = [
    {"id": "A1", "label": "종목 수 15~25개", "metric": "n_equity_positions", "operator": "between", "threshold": 15,
     "threshold_high": 25},
    {"id": "A2", "label": "최대 비중 20% 이하", "metric": "max_position_weight", "operator": "<=", "threshold": 0.2},
    {"id": "A3", "label": "회전율 20% 이하", "metric": "turnover_ttm", "operator": "<=", "threshold": 0.2},
    {"id": "A4", "label": "순매도 5% 이내", "metric": "net_flow_ratio", "operator": ">=", "threshold": -0.05},
    {"id": "A9", "label": "13F 기한 내 제출", "metric": "filing_lag_days", "operator": "<=", "threshold": 45},
]


def check(aid: str, text: str, ids=("E7", "E21", "E22", "E3")) -> dict:
    brief = {"overall": {"headline": "", "summary": ""}, "top_signals": [], "discarded": [], "ddq_questions": [],
             "assumption_status": [{"assumption_id": aid, "status": "HOLDS", "summary": text, "evidence_ids": list(ids)}]}
    return check_brief_scoped(brief, EVIDENCE, ASSUMPTIONS, {})


def off(g) -> list[str]:
    return [u["text"] for u in g["unmatched"] if u["reason"] == "wrong_period"]


# ---------------------------------------------------------------- 분기를 말하지 않으면 최신 분기 값이어야 한다

@pytest.mark.parametrize("aid, text, wrong", [
    ("A2", "Mastercard 비중은 20.0%로 한도를 소폭 넘었다.", []),
    ("A2", "Mastercard 비중은 18.6%로 한도 안이다.", ["18.6%"]),               # 직전 분기 값
    ("A1", "보유 종목 수는 19개로 범위 안이다.", []),
    ("A1", "보유 종목 수는 18개로 범위 안이다.", ["18"]),                       # 2026-03-31 값
    ("A3", "최근 4개 분기 회전율이 20.5%로 기준을 넘었다.", []),
    ("A3", "최근 4개 분기 회전율이 19.5%로 기준 안이다.", ["19.5%"]),
    ("A9", "13F를 45일 만에 제출했다.", []),
    ("A9", "13F를 44일 만에 제출했다.", ["44"]),
])
def test_number_without_a_period_is_the_latest_value(aid, text, wrong):
    assert off(check(aid, text)) == wrong


def test_rejection_says_which_quarter_and_the_latest_value():
    u = check("A2", "Mastercard 비중은 18.6%로 한도 안이다.")["unmatched"][0]
    assert u["reason"] == "wrong_period" and u["period"] == "2026-03-31"
    assert "2026-06-30" in u["note"] and "20.0%" in u["note"] and "분기를 밝혀" in u["note"]


def test_rejection_message_for_the_agent_carries_the_note():
    from diligent.tools import _unmatched_text
    msg = _unmatched_text(check("A2", "Mastercard 비중은 18.6%로 한도 안이다.")["unmatched"][0])
    assert msg.startswith("가정 A2 상태 설명의 '18.6%'(2026-03-31 분기 값") and "2026-06-30 값 20.0%" in msg


# ---------------------------------------------------------------- 분기를 밝히면 그 분기 값이어야 한다

@pytest.mark.parametrize("aid, text, wrong", [
    ("A2", "2026년 1분기 말 Mastercard 비중은 18.6%였다.", []),
    ("A2", "2026년 1분기 말 Mastercard 비중은 20.0%였다.", ["20.0%"]),
    ("A4", "2025년 3월 분기에는 순매매 비율이 -12.0%였다.", []),
    ("A4", "2025년 3월 분기에는 순매매 비율이 -15.8%였다.", ["-15.8%"]),
    ("A3", "2025년 4분기 회전율은 13.4%, 2026년 1분기 19.5%, 2분기 20.5%다.", []),   # 연도는 앞 표현에서 잇는다
    ("A3", "2025년 4분기 회전율은 13.4%, 2026년 1분기 20.5%, 2분기 19.5%다.", ["20.5%", "19.5%"]),
    ("A9", "2026-06-30 분기 13F를 45일 만에 제출했다.", []),
    ("A9", "2026-06-30 분기 13F를 44일 만에 제출했다.", ["44"]),
    ("A2", "직전 분기 Mastercard 비중은 18.6%였다.", []),
    ("A2", "직전 분기 Mastercard 비중은 20.0%였다.", ["20.0%"]),
    ("A2", "현재 Mastercard 비중은 18.6%다.", ["18.6%"]),
    ("A1", "보유 종목은 최근 공시 분기말 19개이며 직전에는 18개였다.", []),   # VOO 재점검(2026-12-05)의 문장 꼴
    ("A2", "Mastercard 비중은 직전에는 20.0%였다.", ["20.0%"]),
    ("A9", "이전 2개 분기는 44일, 43일로 기한을 지켰다.", []),
    ("A9", "이전 2개 분기는 45일, 43일로 기한을 지켰다.", ["45"]),
])
def test_stated_period_must_match(aid, text, wrong):
    assert off(check(aid, text)) == wrong


# ---------------------------------------------------------------- 'X에서 Y로': X는 앞 분기, Y는 최신 분기

@pytest.mark.parametrize("text, wrong", [
    ("보유 주식이 228.1만 주에서 199.0만 주로 줄었다.", []),
    ("보유 주식이 199.0만 주에서 228.1만 주로 줄었다.", ["199.0만", "228.1만"]),
    ("보유 주식이 199.0만 주에서 199.0만 주로 줄었다.", ["199.0만"]),
    ("Mastercard 비중이 18.6%에서 20.0%로 올랐다.", []),
    ("최신 분기 Mastercard 비중이 18.6%에서 20.0%로 올랐다.", []),
    ("Mastercard 비중이 20.0%에서 분기마다 올랐다.", ["20.0%"]),
])
def test_from_to_pairs(text, wrong):
    assert off(check("A2", text)) == wrong


# ---------------------------------------------------------------- 여러 분기를 말하는 맞는 문장은 그대로 통과한다

@pytest.mark.parametrize("aid, text", [
    ("A4", "순매매 비율이 -15.8%, -16.5%로 두 분기 연속 기준을 밑돌았다."),
    ("A4", "순매매 비율은 최근 6개 분기 동안 -16.5%에서 4.6% 사이였다."),
    ("A3", "회전율이 5.0%에서 7.3%, 13.4%, 19.5%로 이어 오른 뒤 20.5%가 됐다."),
    ("A3", "회전율이 7.3%에서 19.5%를 거쳐 20.5%로 올랐다."),
    ("A3", "최근 4개 분기 회전율은 20.5%로 기준을 넘었고 직전 값은 19.5%였다."),
    ("A3", "회전율은 가장 높았던 분기에 20.5%, 가장 낮았던 분기에 5.0%였다."),
    ("A1", "최근 6개 분기 종목 수는 18~19개였다."),
    ("A2", "그 분기 Mastercard 비중은 18.6%였다."),
    ("A2", "12월말에는 18.6%, 이번에는 20.0%다."),
    ("A2", "주식 보유액은 2026년 1분기 말 61.2억 달러에서 51.1억 달러로 줄었다."),
    ("A2", "Mastercard 비중은 직전 분기 대비 1.4%p 올랐다."),
])
def test_multi_period_sentences_are_not_constrained(aid, text):
    g = check(aid, text)
    assert off(g) == [], g["unmatched"]


def test_values_without_another_period_in_the_cited_evidence_are_accepted():
    # E22 만 인용하면 2026-06-30 값과 2026-03-31 값이 모두 있다. E3(제출 이력) 없이 '44일'은 분기를 견줄 값이 없어 분기 대조를 하지 않는다.
    assert off(check("A2", "Mastercard 비중은 18.6%다.", ids=("E22",))) == ["18.6%"]
    assert off(check("A9", "13F를 44일 만에 제출했다.", ids=("E7",))) == []
    # 여러 분기에 걸친 구간 값(window)은 분기를 정하지 않는다
    assert off(check("A2", "주식 보유액은 28.8% 줄었다.", ids=("E21",))) == []


# ---------------------------------------------------------------- 저장된 실행: 접수된 브리프에서 새로 반려되는 숫자가 없다

RUN_FILES = sorted(glob.glob(str(ROOT / "demo_runs" / "*.json")) + glob.glob(str(ROOT / "tests" / "fixtures" / "old_runs" / "*.json")))


@pytest.mark.parametrize("path", RUN_FILES, ids=[Path(p).stem for p in RUN_FILES])
def test_saved_briefs_have_no_wrong_period_numbers(path):
    r = json.loads(Path(path).read_text(encoding="utf-8")).get("result") or {}
    if not r.get("brief"):
        pytest.skip("브리프가 없는 실행")
    g = check_brief_scoped(r["brief"], r["evidence"], r.get("assumptions") or [], (r.get("input") or {}).get("mandate"))
    assert [u for u in g["unmatched"] if u["reason"] == "wrong_period"] == []
