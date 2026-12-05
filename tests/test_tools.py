from datetime import date
from pathlib import Path

import re

import pytest

from diligent.evidence import FUND_TYPES, TYPES, EvidenceStore
from diligent.grounding import check_texts, count_sentences, extract_numbers
from diligent.sources import FixtureSource
from diligent.tools import LABEL_MAX, Investigation, ToolInputError

FX = Path(__file__).parent / "fixtures" / "dev_manager"
CIK, CRD = 9990001, 999001
ASSUMPTIONS = [
    {"id": "A1", "label": "종목 수 40~60개", "statement": "40~60종목 집중 포트폴리오", "metric": "n_equity_positions",
     "operator": "between", "threshold": 40, "threshold_high": 60, "importance": 4, "evidence_needed": "13F 종목 수"},
    {"id": "A2", "label": "회전율 15% 이하", "statement": "연 회전율 15% 이하", "metric": "turnover_ttm",
     "operator": "<=", "threshold": 0.15, "threshold_high": None, "importance": 4, "evidence_needed": "회전율"},
    {"id": "A3", "label": "옵션 미사용", "statement": "파생상품 미사용", "metric": "option_rows", "operator": "==",
     "threshold": 0, "threshold_high": None, "importance": 3, "evidence_needed": "옵션 포지션"},
    {"id": "A4", "label": "핵심 운용역 유지", "statement": "핵심 PM 유지", "metric": "qualitative", "operator": "none",
     "threshold": None, "threshold_high": None, "importance": 5, "evidence_needed": "인력 변동"},
]
for _a in ASSUMPTIONS:  # 반증 조건(가정의 필수 항목). 측정 불가 가정은 운용사 답변으로만 깨진다
    _a.setdefault("falsifier", f"{_a['label']} 기준을 벗어난 관찰이 나온다.")
    _a.setdefault("falsifiable_by", "manager_answer" if _a["metric"] == "qualitative" else "public_data")
ARGS = {"cik": CIK, "period_old": "2026-03-31", "period_new": "2026-06-30", "crd": CRD}
RAW_KEY = re.compile(r"[a-z]+_[a-z_]+")  # net_flow_ratio 같은 내부 필드 이름


def _fresh():
    return [dict(a) for a in ASSUMPTIONS]


def _brief(inv, cmp, **overall):
    e = cmp["evidence_id"]
    return {"overall": {"recommendation": "REVIEW", "headline": "집중 포트폴리오 가정이 흔들려 심층 점검 상정을 권고한다.",
                        "summary": "요약이다.", **overall},
            "assumption_status": [{"assumption_id": a["id"], "status": "WEAKENED", "summary": "s", "evidence_ids": [e]}
                                  for a in ASSUMPTIONS],
            "top_signals": [], "discarded": [], "ddq_questions": []}


@pytest.fixture
def inv():
    return Investigation(source=FixtureSource(FX), manager_query="Sample Value", thesis="t")


def test_search_marks_13f_filer(inv):
    r = inv.search_manager({"name": "Sample Value"})
    filer = [e for e in r["edgar_entities"] if e["filings_13f"] > 0]
    assert [e["cik"] for e in filer] == [CIK]
    assert r["iapd_firms"][0]["crd"] == CRD


def test_as_of_hides_future_filings():
    inv = Investigation(source=FixtureSource(FX), manager_query="x", thesis="t", as_of=date(2026, 6, 1))
    periods = [q["period"] for q in inv.list_quarters({"cik": CIK})["quarters"]]
    assert "2026-06-30" not in periods
    q1 = next(q for q in inv.list_quarters({"cik": CIK})["quarters"] if q["period"] == "2026-03-31")
    assert q1["amendments"] == []  # 정정 공시(6/2 접수)도 아직 보이면 안 됨
    with pytest.raises(ToolInputError):
        inv.compare_quarters({"cik": CIK, "period_old": "2026-03-31", "period_new": "2026-06-30"})


def test_assumption_checks_and_signals(inv):
    inv.submit_assumptions({"assumptions": ASSUMPTIONS})
    args = {"cik": CIK, "period_old": "2026-03-31", "period_new": "2026-06-30", "crd": CRD}
    checks = {c["assumption_id"]: c["status"] for c in inv.evaluate_assumptions(args)["checks"]}
    assert checks == {"A1": "FAIL", "A2": "FAIL", "A3": "FAIL", "A4": "NOT_MEASURABLE"}
    sig = inv.screen_signals(args)["signals"]
    codes = [s["code"] for s in sig]
    # A1(종목 수)은 기존 '보유 종목 수 급변' 신호에 연결되고, A2(회전율)·A3(옵션)은 별도 신호
    assert codes.count("ASSUMPTION_CHECK_FAIL") == 2 and "LATE_FILING" in codes
    # 같은 호출을 반복해도 신호가 중복되지 않음
    assert len(inv.screen_signals(args)["signals"]) == len(sig)


def test_submit_validation(inv):
    with pytest.raises(ToolInputError):
        inv.submit_assumptions({"assumptions": [{**ASSUMPTIONS[0], "metric": "sharpe_ratio"}]})
    inv.submit_assumptions({"assumptions": ASSUMPTIONS})
    args = {"cik": CIK, "period_old": "2026-03-31", "period_new": "2026-06-30", "crd": CRD}
    inv.evaluate_assumptions(args)
    sig = inv.screen_signals(args)["signals"]
    j = [{"signal_id": s["id"], "assumption_ids": ["A1"], "label": "CONTRADICTS", "magnitude": 0.5,
          "confidence": 0.5, "rationale": "r", "evidence_ids": ["E999"]} for s in sig]
    with pytest.raises(ToolInputError, match="존재하지 않는 근거"):
        inv.submit_assessment({"judgments": j, "investigation_summary": ""})
    for x in j:
        x["evidence_ids"] = sig[0]["evidence_ids"]
    with pytest.raises(ToolInputError, match="판정하지 않은 신호"):
        inv.submit_assessment({"judgments": j[:1], "investigation_summary": ""})
    assert inv.submit_assessment({"judgments": j, "investigation_summary": ""})["accepted"]


def test_brief_grounding_rejects_made_up_numbers(inv):
    inv.submit_assumptions({"assumptions": ASSUMPTIONS})
    args = {"cik": CIK, "period_old": "2026-03-31", "period_new": "2026-06-30", "crd": CRD}
    cmp = inv.compare_quarters(args)
    inv.evaluate_assumptions(args)
    inv.screen_signals(args)
    e = cmp["evidence_id"]
    status = [{"assumption_id": a["id"], "status": "WEAKENED", "summary": "s", "evidence_ids": [e]} for a in ASSUMPTIONS]
    n_new = cmp["n_equity_positions"]["new"]
    brief = {"overall": {"recommendation": "REVIEW", "headline": "최근 4개 분기 회전율 상승으로 심층 점검 상정을 권고한다.",
                         "summary": f"보유 종목이 {n_new}개로 늘고 회전율이 87.3%로 급등"},
             "assumption_status": status, "top_signals": [], "discarded": [], "ddq_questions": []}
    with pytest.raises(ToolInputError, match="87.3%"):
        inv.submit_brief(brief)
    ttm = round(cmp["turnover_ttm"]["value"] * 100, 1)
    brief["overall"]["summary"] = f"보유 종목이 {n_new}개로 늘고 최근 4개 분기 회전율이 {ttm}%로 올랐다(상위 10종목 비중 하락)"
    r = inv.submit_brief(brief)
    assert r["accepted"] and r["grounding"]["pass"]


def test_extract_numbers_skips_ids_dates_structural():
    nums = [v for _, v, _ in extract_numbers("E3과 S12에 따르면 2026-06-30 분기 상위 10종목 비중은 32.9%, 2분기 연속, 71종목")]
    assert nums == [32.9, 71.0]


def test_check_texts_money_units():
    g = check_texts({"a": "보유액이 24.6억 달러에서 $2.11B로"}, [2_460_000_000.0, 2_113_000_000.0])
    assert g["pass"], g


def test_compare_lists_option_positions(inv):
    v = inv.compare_quarters({"cik": CIK, "period_old": "2026-03-31", "period_new": "2026-06-30"})
    assert v["option_positions_old"] == []
    assert v["option_positions_new"][0]["put_call"] == "Put"


def test_assumption_fail_links_to_existing_signal_instead_of_duplicating(inv):
    inv.mandate = {"allow_options": False}
    inv.submit_assumptions({"assumptions": ASSUMPTIONS})
    args = {"cik": CIK, "period_old": "2026-03-31", "period_new": "2026-06-30", "crd": CRD}
    inv.evaluate_assumptions(args)
    sig = inv.screen_signals(args)["signals"]
    pos = [s for s in sig if s["code"] == "POSITION_COUNT_SHIFT"][0]
    assert pos["facts"]["breached_assumptions"] == ["A1"] and pos["severity_hint"] == "high"
    opt = [s for s in sig if s["code"] == "MANDATE_BREACH" and s["facts"]["rule"] == "allow_options"][0]
    assert opt["facts"]["breached_assumptions"] == ["A3"]
    fails = [s for s in sig if s["code"] == "ASSUMPTION_CHECK_FAIL"]
    assert [s["facts"]["assumption_id"] for s in fails] == ["A2"]  # 회전율은 일반 신호(35%/분기) 미달이라 별도 신호


def test_form_names_are_not_numbers():
    assert extract_numbers("13F-HR과 13(f) 증권, Form ADV Part 2 기준 보유 71종목") == [("71", 71.0, "")]


def test_quoted_evidence_strings_are_not_checked():
    g = check_texts({"a": "FICTIONAL HOLDINGS 48 INC 비중 4.9%"}, [0.049], ["FICTIONAL HOLDINGS 48 INC"])
    assert g["pass"] and g["numbers_checked"] == 1
    assert not check_texts({"a": "FICTIONAL HOLDINGS 48 INC 비중 4.9%"}, [0.049])["pass"]


# ---------------------------------------------------------------- 근거 종류·화면용 자료·제목
def _investigated():
    inv = Investigation(source=FixtureSource(FX), manager_query="Sample Value", thesis="t",
                        mandate={"max_position_weight": 0.10, "allow_options": False})
    inv.submit_assumptions({"assumptions": _fresh()})
    out = {
        "search": inv.search_manager({"name": "Sample Value"}),
        "quarters": inv.list_quarters({"cik": CIK}),
        "compare": inv.compare_quarters(ARGS),
        "profile": inv.adviser_profile({"crd": CRD}),
        "checks": inv.evaluate_assumptions(ARGS),
        "signals": inv.screen_signals(ARGS),
        "trend": inv.trend({"cik": CIK, "n_quarters": 4}),
        "position": inv.position_detail({**ARGS, "query": "FX0001109"}),
        "adv": inv.form_adv({"crd": CRD, "cik": CIK}),
        "performance": inv.performance({"cik": CIK, "period_old": "2026-03-31", "period_new": "2026-06-30"}),
        "performance_trend": inv.performance_trend({"cik": CIK, "n_quarters": 4}),
        "brochure": inv.adv_brochure({"crd": CRD}),
        "fund_search": inv.fund_flows_search({"name": "Sample Value"}),
    }
    out["nport"] = inv.fund_flows({"series": "S000999001", "quarters": 4})
    return inv, out


def test_every_evidence_has_type_and_plain_korean_title():
    inv, out = _investigated()
    ev = inv.store.all()
    assert {e["type"] for e in ev} == set(TYPES) - set(FUND_TYPES)  # 펀드 모드 근거는 tests/test_fund_mode.py 에서 본다
    by_id = {e["id"]: e for e in ev}
    titles = {k: by_id[v["evidence_id"]]["title"] for k, v in out.items() if "evidence_id" in v}
    assert titles == {
        "search": "운용사 검색: Sample Value",
        "quarters": "13F 제출 이력",
        "compare": "2026-03-31 → 2026-06-30 분기 비교",
        "profile": "투자자문사 등록 정보: SAMPLE VALUE PARTNERS LLC",
        "checks": "가정 수치 점검",
        "trend": "최근 4개 분기 추이",
        "position": "종목 상세: FICTIONAL HOLDINGS 01 INC",
        "adv": "Form ADV 등록 사항: SAMPLE VALUE PARTNERS LLC",
        "performance": "2026-03-31 → 2026-06-30 보유 종목 기준 수익률(추정)",
        "performance_trend": "최근 4개 분기 보유 종목 기준 수익률(추정)",
        "brochure": "운용사 브로셔·핵심 인력: SAMPLE VALUE PARTNERS LLC",
        "fund_search": "등록 펀드 검색: Sample Value",
        "nport": "등록 펀드 자금 유출입: Sample Value Fund",
    }
    for e in ev:  # 제목에 내부 식별자(법인 번호, 공시 접수번호, 계산 표시)가 없다
        assert not re.search(r"CIK|CRD|\d{10}-\d{2}-\d{6}|코드 계산|as_of", e["title"]), e["title"]
    assert [e["title"] for e in ev if e["type"] == "filing"][:2] == ["2026-03-31 분기 13F 보유내역", "2026-06-30 분기 13F 보유내역"]


def test_store_rejects_unknown_evidence_type():
    with pytest.raises(ValueError):
        EvidenceStore().add("computed", "제목", {}, type="misc")


def test_filing_and_compare_display_shapes():
    inv, out = _investigated()
    ev = inv.store.all()
    filing = next(e for e in ev if e["type"] == "filing" and e["data"]["period"] == "2026-06-30")
    top = filing["display"]["top_holdings"]
    assert len(top) == 15 and set(top[0]) == {"issuer", "cusip", "value_usd", "weight", "shares"}
    assert [r["value_usd"] for r in top] == sorted((r["value_usd"] for r in top), reverse=True)
    assert top[0] == {"issuer": "FICTIONAL HOLDINGS 01 INC", "cusip": "FX0001109", "value_usd": 92382906,
                      "weight": 0.0504, "shares": 1665267}
    assert filing["display"]["options"] == [{"issuer": "FICTIONAL MARKET INDEX ETF", "cusip": "FXETF9P01", "put_call": "Put",
                                             "underlying_value_usd": 95000000, "shares_underlying": 200000}]
    cmp = next(e for e in ev if e["id"] == out["compare"]["evidence_id"])
    rows = cmp["display"]["positions"]
    assert len(rows) == 60 and cmp["display"]["positions_total"] == 71
    assert set(rows[0]) == {"issuer", "cusip", "status", "weight_old", "weight_new", "value_old_usd", "value_new_usd",
                            "price_effect_usd", "trade_effect_usd", "split_adjusted", "identifier_change_suspect"}
    moves = [abs(r["weight_new"] - r["weight_old"]) for r in rows]
    assert all(a >= b - 2.1e-4 for a, b in zip(moves, moves[1:]))  # 비중 변화가 큰 순서(표시값은 소수 넷째 자리 반올림)
    assert {r["status"] for r in rows} <= {"held", "new", "exited"}
    # 화면용 자료가 없는 종류는 display 가 None
    assert next(e for e in ev if e["type"] == "checks")["display"] is None
    # 공시 화면 자료: 정정 반영 내역, 분석에서 뺀 행, 발행인 단위 상위 보유(같은 발행인의 주식 종류 합산)
    assert set(filing["display"]) == {"top_holdings", "options", "composition", "excluded_rows", "top_issuers"}
    pair = next(g for g in filing["display"]["top_issuers"] if g["issuer_code"] == "FX0046")
    assert pair["issuer"] == "FICTIONAL HOLDINGS 46 INC" and sorted(pair["cusips"]) == ["FX0046104", "FX0046203"]
    trend = next(e for e in ev if e["type"] == "trend")
    assert set(trend["display"]) == {"holding_age_positions", "turnover_ttm"}
    adv = next(e for e in ev if e["type"] == "adv")
    assert {"client_types", "owners", "item11", "history", "sma_asset_mix"} <= set(adv["display"])


def test_display_is_not_returned_to_agent_nor_used_for_grounding():
    inv, out = _investigated()
    assert all("display" not in v for v in out.values())
    assert "top_holdings" not in out["compare"] and "positions" not in out["compare"]
    # 보유내역 표에만 있는 수치(15위 종목의 보유액)와 문자열(CUSIP)은 수치 대조 재료에 들어가지 않는다
    filing = next(e for e in inv.store.all() if e["type"] == "filing" and e["data"]["period"] == "2026-06-30")
    only_in_display = filing["display"]["top_holdings"][14]
    assert float(only_in_display["value_usd"]) not in inv.store.numbers()
    assert only_in_display["cusip"] not in inv.store.strings()
    g = check_texts({"a": f"15위 종목 보유액은 {only_in_display['value_usd']:,}달러"}, inv.store.numbers(), inv.store.strings())
    assert not g["pass"]


def test_checks_carry_label_and_readable_wording():
    inv, out = _investigated()
    rows = {c["assumption_id"]: c for c in out["checks"]["checks"]}
    assert (rows["A1"]["label"], rows["A1"]["metric_label"], rows["A1"]["value_text"], rows["A1"]["criterion_text"]) == (
        "종목 수 40~60개", "보유 종목 수", "71개", "40~60개")
    assert (rows["A2"]["metric_label"], rows["A2"]["value_text"], rows["A2"]["criterion_text"]) == (
        "최근 4개 분기 회전율(보유내역 기반 추정)", "20.7%", "15.0% 이하")
    assert rows["A2"]["metric_unit"] == "%" and "다섯 분기말" in rows["A2"]["metric_definition"]
    assert (rows["A3"]["value_text"], rows["A3"]["criterion_text"]) == ("1건", "0건")
    assert (rows["A4"]["value_text"], rows["A4"]["criterion_text"]) == ("측정 불가", None)


# ---------------------------------------------------------------- 가정 label
def test_assumption_label_is_required_short_and_unique(inv):
    def submit(**change):
        items = _fresh()
        items[0].update(change)
        return inv.submit_assumptions({"assumptions": items})

    missing = _fresh()
    del missing[0]["label"]
    with pytest.raises(ToolInputError, match=r"짧은 이름\(label\)이 필요"):
        inv.submit_assumptions({"assumptions": missing})
    with pytest.raises(ToolInputError, match=r"짧은 이름\(label\)이 필요"):
        submit(label="   ")
    long = "보유 종목 수 40~60개 범위로 유지"
    assert len(long) == LABEL_MAX + 1 == 21
    with pytest.raises(ToolInputError, match=r"A1: 짧은 이름\(label\)이 21자로 20자를 넘습니다"):
        submit(label=long)
    with pytest.raises(ToolInputError, match="A3: A1에 이미 쓴 짧은 이름"):
        submit(label="옵션 미사용")
    assert not inv.assumptions  # 반려된 제출은 반영되지 않는다
    # 예전 상한(14자)에 걸리던 이름이 이제는 통과한다: GPT 가 자주 쓰는 '1년 이상 보유 80% 이상'(15자) 같은 이름
    assert submit(label="  보유 종목 수 40~60개 범위 ")["accepted"]  # 앞뒤 공백을 뺀 17자
    assert inv.assumptions[0]["label"] == "보유 종목 수 40~60개 범위"
    assert inv.store.get("E1").data["assumptions"][0]["label"] == "보유 종목 수 40~60개 범위"
    assert submit(label="보유 종목 수 40~60개 범위 유지")["accepted"]  # 공백 포함 정확히 20자


def test_label_schema_is_required_for_the_decomposer(inv):
    spec = next(t for t in inv.specs("decomposer") if t.name == "submit_assumptions")
    item = spec.schema["properties"]["assumptions"]["items"]
    assert "label" in item["required"] and "label" in item["properties"]


# ---------------------------------------------------------------- 신호 제목
def test_signal_titles_are_plain_korean():
    inv, out = _investigated()
    titles = {s["code"]: s["title"] for s in out["signals"]["signals"]}
    assert titles["MANDATE_BREACH"] == "가이드라인과 다른 포지션(운용사 전체 기준): 옵션 포지션 1건 (가이드라인은 옵션 미사용)"
    # 연간 회전율 가정은 최근 4개 분기 회전율(매수·매도 합계 중 작은 쪽 ÷ 다섯 분기말 평균)로 잰다
    assert titles["ASSUMPTION_CHECK_FAIL"] == "가정 기준 이탈: 최근 4개 분기 회전율(보유내역 기반 추정) 20.7% (기준 15.0% 이하)"
    assert titles["POSITION_COUNT_SHIFT"] == "보유 종목 수 급변: 45개 → 71개"
    # 제출 기한: 2026-06-30 + 45일 = 2026-08-14(금). 2026-08-20 제출은 6일 지연
    assert titles["LATE_FILING"] == "2026-06-30 분기 13F 지연 제출: 기한 대비 6일 지연 (제출 기한 2026-08-14)"
    for s in out["signals"]["signals"]:
        assert not RAW_KEY.search(s["title"]) and not re.search(r"\bA\d+\b", s["title"]), s["title"]
        assert "위반" not in s["title"]
        assert "_key" not in s  # 내부 중복 판별 값은 에이전트에게 돌려주지 않는다
    fail = next(s for s in out["signals"]["signals"] if s["code"] == "ASSUMPTION_CHECK_FAIL")
    assert fail["facts"]["assumption_id"] == "A2" and fail["facts"]["assumption_label"] == "회전율 15% 이하"


def test_guideline_signal_title_is_firm_wide_level_not_a_breach():
    inv = Investigation(source=FixtureSource(FX), manager_query="x", thesis="t", mandate={"max_position_weight": 0.10})
    inv.submit_assumptions({"assumptions": _fresh()})
    older = {"cik": CIK, "period_old": "2025-12-31", "period_new": "2026-03-31"}
    inv.evaluate_assumptions(older)
    out = inv.screen_signals(older)
    assert "가이드라인 한도를 넘는 수준(운용사 전체 기준): 단일 발행인 최대 비중 10.3% (한도 10.0%)" in [s["title"] for s in out["signals"]]
    assert "운용사 전체 기준" in out["note"] and "수탁은행" in out["note"]


def test_net_selling_assumption_signal_title_and_iapd_flag_wording():
    inv = Investigation(source=FixtureSource(FX), manager_query="x", thesis="t")
    items = _fresh() + [
        {"id": "A5", "label": "순매도 10% 이내", "statement": "대규모 순매도가 없다", "metric": "net_flow_ratio",
         "operator": ">=", "threshold": -0.10, "threshold_high": None, "importance": 4, "evidence_needed": "순매매 비율",
         "falsifier": "순매매 비율이 -10%를 밑돈다.", "falsifiable_by": "public_data"},
        {"id": "A6", "label": "징계·분쟁 공시 없음", "statement": "징계·분쟁 공시 해당 없음", "metric": "adv_disclosures",
         "operator": "==", "threshold": 0, "threshold_high": None, "importance": 4, "evidence_needed": "IAPD",
         "falsifier": "IAPD에 징계·분쟁 공시가 해당 있음으로 나온다.", "falsifiable_by": "public_data"},
    ]
    inv.submit_assumptions({"assumptions": items})
    rows = {c["assumption_id"]: c for c in inv.evaluate_assumptions(ARGS)["checks"]}
    # 징계·분쟁 공시는 건수('0건')가 아니라 해당 여부로 적는다
    assert (rows["A6"]["status"], rows["A6"]["value_text"], rows["A6"]["criterion_text"]) == ("PASS", "해당 없음", "해당 없음")
    titles = [s["title"] for s in inv.screen_signals(ARGS)["signals"]]
    assert "가정 기준 이탈: 순매매 비율 −15.9% (기준 −10.0% 이상)" in titles
    assert "건수가 아니라 해당 여부" in inv.adviser_profile({"crd": CRD})["note"]


# ---------------------------------------------------------------- 브리프 한 줄 결론·요약
def test_brief_headline_and_summary_validation(inv):
    inv.submit_assumptions({"assumptions": _fresh()})
    cmp = inv.compare_quarters(ARGS)
    no_headline = _brief(inv, cmp)
    del no_headline["overall"]["headline"]
    with pytest.raises(ToolInputError, match="한 줄 결론"):
        inv.submit_brief(no_headline)
    with pytest.raises(ToolInputError, match="60자 이내"):
        inv.submit_brief(_brief(inv, cmp, headline="가" * 61))
    with pytest.raises(ToolInputError, match="한 문장"):
        inv.submit_brief(_brief(inv, cmp, headline="가정이 흔들렸다. 심층 점검 상정을 권고한다."))
    with pytest.raises(ToolInputError, match="근거 ID"):
        inv.submit_brief(_brief(inv, cmp, headline="집중 포트폴리오 가정이 흔들렸다(E6)"))
    with pytest.raises(ToolInputError, match="5문장"):
        inv.submit_brief(_brief(inv, cmp, summary="하나다. 둘이다(E6). 셋이다. 넷이다. 다섯이다."))
    assert inv.brief is None and inv.brief_attempts == 0  # 형식 반려는 수치 대조 횟수에 넣지 않는다
    r = inv.submit_brief(_brief(inv, cmp, headline="가" * 60, summary="하나다. 둘이다(E6). 셋이다. 넷이다."))
    assert r["accepted"] and inv.brief["overall"]["headline"] == "가" * 60


def test_brief_headline_is_grounding_checked(inv):
    inv.submit_assumptions({"assumptions": _fresh()})
    cmp = inv.compare_quarters(ARGS)
    with pytest.raises(ToolInputError, match="한 줄 결론의 '87.3%'"):
        inv.submit_brief(_brief(inv, cmp, headline="최근 4개 분기 회전율이 87.3%여서 심층 점검 상정을 권고한다."))
    r = inv.submit_brief(_brief(inv, cmp, headline="최근 4개 분기 회전율이 20.7%여서 심층 점검 상정을 권고한다."))
    assert r["accepted"] and r["grounding"]["numbers_checked"] == 1
    assert inv.grounding["pass"]


def test_brief_schema_requires_headline(inv):
    spec = next(t for t in inv.specs("investigator") if t.name == "submit_brief")
    overall = spec.schema["properties"]["overall"]
    assert overall["required"] == ["recommendation", "headline", "summary"]


def test_count_sentences():
    assert count_sentences("") == 0
    assert count_sentences("순매도(자금 유출 가능성)가 이어져 심층 점검 상정을 권고한다") == 1
    assert count_sentences("순매매 비율은 -16.5%다(E7, E21). 옵션도 새로 생겼다.") == 2
    # 소수점, 영문 약어, 근거 인용 뒤 마침표를 문장 끝으로 잘못 세지 않는다
    assert count_sentences("MASTERCARD INC. 비중은 20.0%로 한도 20.0%에 닿았다(E7).") == 1
    assert count_sentences("비중이 18.6%에서 20.0%로 올랐다. 다만 매수는 없었다. 확인이 필요하다!") == 3


# ---------------------------------------------------------------- 읽기 쉬운 단위와 수치 대조
EXACT = [5_106_870_308.0, 11_561_087_092.0, -149_560_320.0, 31_798_618.0, 15_666_000.0, 936_359.0,
         -1_009_936_876.0, -338_482_253.0, 2_281_106.0, 1_989_906.0, 0.2001, -0.1648]


@pytest.mark.parametrize("text", [
    "주식 보유액은 51.1억 달러다",
    "보유액이 115.6억 달러에서 51.1억 달러로 줄었다",
    "매매 효과는 -1.5억 달러였다",
    "매매 효과는 −1.5억 달러였다",          # U+2212 음수 부호
    "순매도 규모는 1.5억 달러다",
    "주가 효과는 +3,180만 달러다",
    "콜옵션 기초자산 금액은 1,567만 달러다",
    "주가 효과는 94만 달러로 거의 없다",
    "매매 효과 -10.1억 달러가 감소를 대부분 설명한다",
    "매매 효과는 -3억 3,848만 달러였다",     # 억과 만을 이어 쓴 금액
    "보유액은 115억 6,109만 달러였다",
    "주식 수는 228.1만 주에서 199만 주로 줄었다",
    "비중은 20.0%이고 순매매 비율은 -16.5%다",
    "비중은 20.01%로 한도를 넘었다",
])
def test_readable_units_pass_grounding_against_exact_numbers(text):
    g = check_texts({"a": text}, EXACT)
    assert g["pass"] and g["numbers_checked"] >= 1, g


@pytest.mark.parametrize("text", [
    "주식 보유액은 52.3억 달러다",            # 근거는 51.07억
    "매매 효과는 -2억 달러였다",              # 근거는 -1.5억: 정수 반올림으로도 설명되지 않는다
    "매매 효과는 -3억 9,848만 달러였다",       # 이어 쓴 금액도 합쳐서 대조한다
    "콜옵션 기초자산 금액은 1,967만 달러다",
    "주식 수는 250만 주다",
])
def test_wrong_amounts_in_readable_units_still_fail_grounding(text):
    assert not check_texts({"a": text}, EXACT)["pass"]


def test_one_decimal_rounding_of_small_amounts_is_accepted_but_bounded():
    # 1.04억 → "1.0억"(반올림 오차 3.8%)은 표기 자릿수 안의 반올림이라 통과
    assert check_texts({"a": "매도 규모는 1.0억 달러다"}, [104_000_000.0])["pass"]
    # 1.6억을 "2억"이라고 쓰면(25% 차이) 반올림 폭이 5% 한도를 넘어 반려
    assert not check_texts({"a": "매도 규모는 2억 달러다"}, [160_000_000.0])["pass"]


def test_compound_korean_amount_is_one_number():
    assert extract_numbers("매매 효과는 -3억 3,848만 달러, 주가 효과는 3,688만 달러") == [
        ("-3억 3,848만", -338_480_000.0, ""), ("3,688만", 3688.0, "만")]
    # 쉼표로 끊긴 두 금액은 합치지 않는다
    assert [v for _, v, _ in extract_numbers("3억, 5만")] == [3.0, 5.0]


def test_brief_in_readable_units_passes_against_fixture_evidence(inv):
    inv.submit_assumptions({"assumptions": _fresh()})
    cmp = inv.compare_quarters(ARGS)
    pos = inv.position_detail({**ARGS, "query": "FX0001109"})
    c, p = cmp["evidence_id"], pos["evidence_id"]
    # 근거: 주식 보유액 2,133,025,872 → 1,831,420,090달러, 매매 효과 -338,482,253달러, 주가 효과 36,876,471달러,
    #       FICTIONAL HOLDINGS 01 주식 수 4,163,168 → 1,665,267주, 최근 4개 분기 회전율 0.2073
    brief = _brief(inv, cmp, headline="18.3억 달러로 줄어든 보유액과 순매도로 심층 점검 상정을 권고한다.", summary=(
        f"주식 보유액이 21.3억 달러에서 18.3억 달러로 줄었다({c}). 매매 효과는 -3.4억 달러, 주가 효과는 3,688만 달러다({c}). "
        f"FICTIONAL HOLDINGS 01 INC는 416.3만 주에서 166.5만 주로 줄었다({p}). 회전율 15% 이하(A2)는 20.7%로 기준을 "
        f"벗어났다({c})."))
    r = inv.submit_brief(brief)
    # 브리프 수치 대조는 인용 범위 검사(grounding.check_brief_scoped)를 쓴다. 이 검사는 가정 이름 속 기준값('15% 이하')도
    # 기준값과 맞는 숫자로 세므로 전체 대조 방식(8개)보다 하나 많을 수 있다. 읽기 쉬운 단위 8개가 모두 통과하는 것이 요점이다.
    assert r["accepted"] and r["grounding"]["pass"] and r["grounding"]["numbers_unmatched"] == 0
    assert r["grounding"]["numbers_checked"] >= 8


# ---------------------------------------------------------------- 프롬프트
def test_all_agents_share_the_writing_rules():
    from diligent import agents

    for system in (agents.DECOMPOSER, agents.INVESTIGATOR, agents.REDTEAM):
        assert agents.WRITING in system and agents.DOMAIN in system and agents.POSITIONING in system
    # 위탁운용 실무자 검토 반영: 정기 점검, 운용사 전체 기준, 순매도≠자금 유출, 분기 회전율(연환산), 해당 여부, 추가 질의
    for must in ("운용사 전체 기준", "수탁은행 보유내역", "매수 없이 오른 비중", "순매도(자금 유출 가능성)", "분기 회전율(연환산)",
                 "징계·분쟁 공시 해당 없음(IAPD 기준, 조회일 현재)", "추가 질의", "관찰대상(Watch List) 편입 검토", "심층 점검 상정"):
        assert must in agents.DOMAIN, must
    assert "정기 점검(사후관리)" in agents.POSITIONING
    for must in ("담당자", "옵션 미사용(A5)", "51.1억 달러", "'중간'에서 '작음'으로", "마크다운"):
        assert must in agents.WRITING
    assert "label" in agents.DECOMPOSER and "14자 안팎" in agents.DECOMPOSER and "20자를 넘으면 반려" in agents.DECOMPOSER
    inv = Investigation(source=FixtureSource(FX), manager_query="x", thesis="t")
    inv.verdicts = {"verdicts": []}
    brief_prompt = agents.prompt_brief(inv)
    assert "overall.headline" in brief_prompt and "60자" in brief_prompt and "네 문장" in brief_prompt
    for must in ("추가 질의", "중립적인 열린 질문", "심층 점검 상정", "관찰대상(Watch List) 편입 검토", "수탁은행 보유내역"):
        assert must in brief_prompt, must


# ---------------------------------------------------------------- 실행 기록: 스키마 검증에서 걸린 도구 호출
def test_schema_rejected_tool_call_is_recorded_as_rejection():
    import asyncio

    from claude_agent_sdk import AssistantMessage, ToolResultBlock, ToolUseBlock, UserMessage

    from diligent.llm import PREFIX, AgentSession, schema_rejection

    assert schema_rejection("Input validation error: 'evidence_ids' is a required property") == (
        "입력 형식 오류로 접수되지 않았습니다: 필수 항목이 빠졌습니다(evidence_ids)")
    assert schema_rejection("Input validation error: Additional properties are not allowed ('signal_id_note' was unexpected)") == (
        "입력 형식 오류로 접수되지 않았습니다: 정해진 양식에 없는 항목이 들어 있습니다(signal_id_note)")
    assert schema_rejection("Input validation error: '0.5' is not of type 'number'").startswith(
        "입력 형식 오류로 접수되지 않았습니다: 입력 형식이 정해진 양식과 맞지 않습니다(")
    assert schema_rejection([{"type": "text", "text": "입력 오류: 존재하지 않는 신호 S9"}]) is None  # 도구가 직접 남긴 반려
    assert schema_rejection(None) is None

    class FakeClient:
        async def receive_response(self):
            yield AssistantMessage(content=[ToolUseBlock(id="t1", name=PREFIX + "submit_verdicts", input={"verdicts": []})],
                                   model="m")
            yield UserMessage(content=[ToolResultBlock(
                tool_use_id="t1", content="Input validation error: 'evidence_ids' is a required property", is_error=True)])
            yield AssistantMessage(content=[ToolUseBlock(id="t2", name=PREFIX + "submit_verdicts", input={"verdicts": []})],
                                   model="m")
            yield UserMessage(content=[ToolResultBlock(tool_use_id="t2", content="입력 오류: 검증하지 않은 신호: ['S1']",
                                                       is_error=True)])

    events = []
    session = AgentSession(FakeClient(), "redteam", lambda agent, kind, **data: events.append({"kind": kind, **data}))
    asyncio.run(session._drain())
    # 첫 호출: 도구까지 오지 못했으므로 여기서 반려 기록을 남긴다. 둘째 호출: 도구 래퍼가 남기므로 중복 기록하지 않는다.
    assert [(e["kind"], e["tool"]) for e in events] == [
        ("tool_call", "submit_verdicts"), ("tool_result", "submit_verdicts"), ("tool_call", "submit_verdicts")]
    assert events[1]["ok"] is False and "evidence_ids" in events[1]["error"]


# ---------------------------------------------------------------- 데이터 도구: 정정 반영·제출 기한·회전율·발행인·Form ADV
AM = Path(__file__).parent / "fixtures" / "amend_manager"


def _asm(aid, metric, operator, threshold, label=None):
    """측정만 확인하려는 가정(분해 단계의 제출 검증은 거치지 않는다)."""
    return {"id": aid, "label": label or f"가정 {aid}", "statement": "s", "metric": metric, "operator": operator,
            "threshold": threshold, "threshold_high": None, "importance": 3, "evidence_needed": "e"}


def test_metric_list_offers_trailing_turnover_not_one_quarter_times_four():
    from diligent.tools import METRICS

    assert METRICS["turnover_ttm"].startswith("최근 4개 분기 회전율(보유내역 기반 추정) — 비율(0~1 소수).")
    for gone in ("annualized_turnover", "quarterly_turnover", "filing_lag_days"):  # 참고 수치는 가정 지표로 고를 수 없다
        assert gone not in METRICS
    for key in ("filing_days_late", "raum_change_pct", "coverage_13f_ratio", "adv_sma_borrowings", "adv_sma_derivatives",
                "holding_age_quarters", "held_4q_share", "held_8q_share"):
        assert key in METRICS
    assert "단일 발행인" in METRICS["max_position_weight"] and "운용사 전체 기준, 13(f) 증권만" in METRICS["max_position_weight"]
    assert "건수가 아니며" in METRICS["adv_disclosures"]


def test_compare_view_has_trailing_turnover_issuer_weight_and_filing_quality(inv):
    v = inv.compare_quarters({"cik": CIK, "period_old": "2026-03-31", "period_new": "2026-06-30"})
    t = v["turnover_ttm"]
    assert t["periods"] == ["2025-06-30", "2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30"]
    assert t["value"] == round(min(t["buys_usd"], t["sells_usd"]) / t["avg_equity_value_usd"], 4) == 0.2073
    assert (v["quarterly_turnover"], v["annualized_turnover"]) == (0.1856, 0.7422)  # 참고 수치는 이름을 붙여 남긴다
    assert "연간 회전율이 아님" in v["turnover_note"]
    assert v["max_position"]["new"] == {"issuer": "FICTIONAL HOLDINGS 01 INC", "cusip": "FX0001109", "cusips": ["FX0001109"],
                                        "weight": 0.0504}
    assert v["max_position_cusip"]["new"]["weight"] == 0.0504
    assert v["filings"]["new"]["deadline_status"] == "기한 대비 6일 지연"
    assert v["filings"]["old"]["composition_label"] == "원본, 정정 1건 미반영"
    filings = [e["id"] for e in inv.store.all() if e["type"] == "filing"]
    assert len(filings) == 5 and set(inv.store.get(v["evidence_id"]).derived_from) == set(filings)
    older = inv.compare_quarters({"cik": CIK, "period_old": "2025-12-31", "period_new": "2026-03-31"})
    assert older["turnover_ttm"] is None and "잴 수 없다" in older["turnover_note"]  # 이어지는 다섯 분기말이 없다


def test_list_quarters_rows_have_exact_deadline_and_amendment_types(inv):
    r = inv.list_quarters({"cik": CIK})
    rows = {q["period"]: q for q in r["quarters"]}
    assert (r["quarters_total"], r["earliest_period"]) == (5, "2025-06-30")
    assert (rows["2026-06-30"]["deadline"], rows["2026-06-30"]["days_past_deadline"],
            rows["2026-06-30"]["deadline_status"]) == ("2026-08-14", 6, "기한 대비 6일 지연")
    # 2025-12-31 분기의 기한은 2026-02-17(2/14 토요일, 2/16 연방 공휴일): 2026-02-12 제출은 기한 5일 전
    assert (rows["2025-12-31"]["deadline"], rows["2025-12-31"]["days_past_deadline"]) == ("2026-02-17", -5)
    assert rows["2026-03-31"]["amendment_types"] == [{"accession": "0009990001-26-000003", "accepted_date": "2026-06-02",
                                                      "amendment_type": None, "type_label": "유형 미확인"}]
    amended = Investigation(source=FixtureSource(AM), manager_query="x", thesis="t").list_quarters({"cik": 9990003})
    assert [a["type_label"] for a in amended["quarters"][0]["amendment_types"]] == ["유형 미확인", "추가 보유", "전체 재작성"]


@pytest.mark.parametrize("as_of, label, equity, excluded, applied", [
    (date(2026, 5, 20), "원본", 3_500_000, 1, None),
    (date(2026, 6, 15), "정정 1건 반영(원본 대체)", 3_600_000, 0, "2026-03-31 분기 13F 정정 공시 반영: 전체 재작성 1건"),
    (None, "정정 2건 반영(원본 대체), 정정 1건 미반영", 4_000_000, 0,
     "2026-03-31 분기 13F 정정 공시 반영: 전체 재작성 1건, 추가 보유 1건"),
])
def test_tools_use_amended_point_in_time_holdings(as_of, label, equity, excluded, applied):
    inv = Investigation(source=FixtureSource(AM), manager_query="x", thesis="t", as_of=as_of)
    args = {"cik": 9990003, "period_old": "2025-12-31", "period_new": "2026-03-31"}
    v = inv.compare_quarters(args)
    assert v["filings"]["new"]["composition_label"] == label and v["equity_value_usd"]["new"] == equity
    filing = next(e for e in inv.store.all() if e["type"] == "filing" and e["data"]["period"] == "2026-03-31")
    data = filing["data"]
    assert (data["excluded_rows"], data["confidential_omitted"], data["reconciled"], data["report_type"]) == (
        excluded, True, True, "13F HOLDINGS REPORT")
    assert data["reconcile_note"].startswith(("표지 합계와 일치", "공시 2건 모두 표지 합계와 일치"))
    assert data["value_unit_note"].startswith("금액 단위 달러") and data["original_filing_date"] == "2026-05-14"
    if excluded:  # 주식 수 0인 행은 보유액·회전율 계산에서 빠지고 그 사실이 비교 결과에 남는다
        assert v["unpriced_rows_excluded"]["new"] == {"rows": 1, "value_usd": 250000}
    signals = {s["code"]: s for s in inv.screen_signals(args)["signals"]}
    assert signals["CONFIDENTIAL_OMITTED"]["title"].startswith("13F에 비공개 처리로 빠진 보유 종목 있음: 2026-03-31 분기")
    assert filing["id"] in signals["CONFIDENTIAL_OMITTED"]["evidence_ids"]
    assert (signals.get("AMENDMENT_APPLIED") or {}).get("title") == applied
    assert ("AMENDED_FILING" in signals) == (as_of is None)  # 유형을 모르는 정정(8/3 접수)은 반영하지 않았다고 알린다


def test_trend_has_issuer_weight_trailing_turnover_window_split_and_holding_age(inv):
    t = inv.trend({"cik": CIK, "n_quarters": 40})  # 최대 16개 분기. 가상 데이터에는 5개 분기가 있다
    assert [r["period"] for r in t["rows"]] == ["2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30"]
    last = t["rows"][-1]
    assert (last["max_position_weight"], last["turnover_ttm"], last["quarterly_turnover"]) == (0.0504, 0.2073, 0.1856)
    assert [r["turnover_ttm"] for r in t["rows"][:-1]] == [None, None, None]
    assert "annualized_turnover" not in last
    w = t["window"]
    assert (w["period_start"], w["period_end"], w["quarters"], w["net_selling_quarters"]) == ("2025-06-30", "2026-06-30", 4, 3)
    assert abs(w["equity_value_end_usd"] - w["equity_value_start_usd"] - w["change_usd"]) <= 1
    assert abs(w["change_usd"] - w["price_effect_usd"] - w["trade_effect_usd"]) <= 1  # 구간 합계도 항등식이 성립
    assert abs(w["trade_effect_usd"] - sum(r["trade_effect_usd"] for r in t["rows"])) <= len(t["rows"])
    age = t["holding_age"]
    assert (age["quarter_ends"], age["held_8q_share"]) == (5, None) and 0 < age["held_4q_share"] < 1
    assert t["turnover_ttm_latest"]["value"] == 0.2073
    ev = inv.store.get(t["evidence_id"])
    held = {r["issuer_code"]: r for r in ev.display["holding_age_positions"]}
    assert (held["FX0046"]["quarters_held"], held["FX0046"]["held_since"]) == (2, "2025-12-31")  # CL A·CL B를 한 발행인으로
    assert held["FX0048"]["quarters_held"] == 0
    assert "holding_age_positions" not in t


def test_form_adv_facts_and_measurable_adv_assumptions(inv):
    a = inv.form_adv({"crd": CRD, "cik": CIK})
    assert (a["raum_total_usd"], a["accounts_total"], a["employees"], a["employees_investment"]) == (2_650_000_000, 64, 18, 7)
    assert (a["sma_borrowings"], a["sma_derivatives"], a["item11_any_yes"], a["item11_yes"]) == (False, False, False, [])
    assert a["adv_filing_date"] == "2026-03-28" and a["source"].startswith("IAPD Form ADV Part 1")
    assert a["raum_change"] == {"from_date": "2025-09-30", "to_date": "2026-09-30", "from_usd": 2_565_000_000,
                                "to_usd": 2_650_000_000, "change_usd": 85_000_000, "change_pct": 0.0331,
                                "from_adv_filing_date": "2025-03-27", "to_adv_filing_date": "2026-03-28", "same_filing": False}
    assert a["coverage_13f"] == {"period": "2026-06-30", "equity_value_usd": 1_831_420_090, "raum_usd": 2_650_000_000,
                                 "raum_file_date": "2026-06-01", "raum_adv_filing_date": "2026-03-28", "ratio": 0.6911}
    assert [p["name"] for p in a["control_persons"]] == ["SAMPLE, ALEX, A", "SAMPLE, JORDAN, B", "SAMPLE, CASEY, C"]
    assert "display" not in a and "client_types" not in a and "item11" not in a
    ev = inv.store.get(a["evidence_id"])
    assert ev.type == "adv" and ev.url == "fixture://dev_manager/adv/999001" and ev.display["client_types"]
    inv.assumptions = [_asm("A5", "raum_change_pct", ">=", -0.10), _asm("A6", "adv_sma_borrowings", "==", 0),
                       _asm("A7", "coverage_13f_ratio", ">=", 0.80), _asm("A8", "adv_disclosures", "==", 0),
                       _asm("A9", "held_4q_share", ">=", 0.70), _asm("A10", "held_8q_share", ">=", 0.50),
                       _asm("A11", "filing_days_late", "<=", 0)]
    rows = {c["assumption_id"]: c for c in inv.evaluate_assumptions(ARGS)["checks"]}
    assert [(k, rows[k]["status"], rows[k]["value_text"], rows[k]["criterion_text"]) for k in rows] == [
        ("A5", "PASS", "3.3%", "−10.0% 이상"), ("A6", "PASS", "해당 없음", "해당 없음"), ("A7", "FAIL", "69.1%", "80.0% 이상"),
        ("A8", "PASS", "해당 없음", "해당 없음"), ("A9", "PASS", "77.0%", "70.0% 이상"), ("A10", "NOT_MEASURABLE", "측정 불가", "50.0% 이상"),
        ("A11", "FAIL", "기한 대비 6일 지연", "기한 내 제출")]
    assert a["evidence_id"] in rows["A5"]["evidence_ids"] and rows["A9"]["evidence_ids"][1] != a["evidence_id"]
    assert inv.store.get(rows["A9"]["evidence_ids"][1]).title == "최근 5개 분기말 보유 기간"
    signals = inv.screen_signals(ARGS)["signals"]
    cov = next(s for s in signals if s["code"] == "ASSUMPTION_CHECK_FAIL")
    assert cov["title"] == "가정 기준 이탈: 13F 포착 비율 69.1% (기준 80.0% 이상)" and a["evidence_id"] in cov["evidence_ids"]
    late = next(s for s in signals if s["code"] == "LATE_FILING")
    assert late["facts"]["breached_assumptions"] == ["A11"]  # 같은 사실(제출 지연)은 새 신호 대신 기존 신호에 연결
    # crd 가 없으면 Form ADV 지표는 잴 수 없다
    no_crd = {k: v for k, v in ARGS.items() if k != "crd"}
    assert {c["assumption_id"]: c["status"] for c in inv.evaluate_assumptions(no_crd)["checks"]}["A5"] == "NOT_MEASURABLE"


def test_form_adv_respects_as_of_and_missing_data():
    past = Investigation(source=FixtureSource(FX), manager_query="x", thesis="t", as_of=date(2025, 11, 20))
    p = past.form_adv({"crd": CRD, "cik": CIK})
    # 최신 Part 1(2026-03-28 제출)은 쓰지 않고, 기준 시점 이전 월간 자료의 값을 쓴다
    assert (p["source"], p["adv_filing_date"], p["raum_total_usd"]) == ("SEC 월간 등록 투자자문사 자료", "2025-03-27", 2_565_000_000)
    assert p["coverage_13f"]["period"] == "2025-09-30" and p["control_persons"] is None
    assert p["notes"][0].startswith("최신 Form ADV Part 1 문서는 분석 기준 시점 뒤에") and not any("adv_history" in n for n in p["notes"])
    none = Investigation(source=FixtureSource(AM), manager_query="x", thesis="t").form_adv({"crd": 999001})
    assert none["source"] is None and none["raum_total_usd"] is None and none["note"].startswith("이 운용사의 Form ADV 자료를 찾지 못했다")


def test_compare_view_flags_identifier_change_and_unpriced_rows():
    from diligent.analytics import compare as raw_compare
    from diligent.edgar import Filing13F, Holdings, Position
    from diligent.tools import _cmp_view

    def h(period, rows):
        f = Filing13F(cik=1, form="13F-HR", accession=f"a-{period}", filing_date=period, period=period)
        return Holdings(filing=f, positions=[Position(f"ISSUER {c[:6]}", "COM", c, s * p, s, "SH", "", "SOLE")
                                             for c, s, p in rows], source_url="x", fetched_at="t")

    others = [(f"Y{i:05d}101", 100, 10) for i in range(9)]
    view = _cmp_view(raw_compare(h("2026-03-31", [("XXXXXX101", 100, 10), ("ZZZZZZ101", 0, 10)] + others),
                                 h("2026-06-30", [("XXXXXX200", 100, 10)] + others)))
    assert view["identifier_changes"] == [{"issuer": "ISSUER XXXXXX", "basis": "발행인 코드(종목코드 앞 6자리)가 같음",
                                           "exited_cusips": ["XXXXXX101"], "new_cusips": ["XXXXXX200"],
                                           "shares_unchanged": True, "matched_usd": 1000}]
    assert (view["quarterly_turnover"], view["quarterly_turnover_ex_identifier_changes"]) == (0.1, 0.0)
    assert view["unpriced_rows_excluded"] == {"old": {"rows": 1, "value_usd": 0}, "new": {"rows": 0, "value_usd": 0}}
    assert view["identity_residual_usd"] == 0


def test_adviser_profile_as_of_uses_point_in_time_adv_not_current_iapd(monkeypatch):
    """과거 시점 분석: IAPD 의 조회일 현재 값(징계 공시·등록·최근 제출일) 대신 그 시점 월간 Form ADV 자료를 쓴다(미래 사건 누설 차단)."""
    from dataclasses import replace

    src = FixtureSource(FX)
    real = src.get_firm_profile
    # 오늘의 IAPD 는 '징계 공시 있음'이라고 답한다고 하자(기준 시점 뒤에 생긴 사건)
    monkeypatch.setattr(src, "get_firm_profile", lambda crd, h=None: replace(real(crd), has_disclosures=True))
    now = Investigation(source=src, manager_query="x", thesis="t")
    assert now.adviser_profile({"crd": CRD})["adv_disclosures"] == 1
    past = Investigation(source=src, manager_query="x", thesis="t", as_of=date(2025, 11, 20))
    p = past.adviser_profile({"crd": CRD})
    assert (p["adv_disclosures"], p["sec_registered"], p["point_in_time"]) == (0, 1, True)
    assert p["adv_filing_date"] == "2025-03-27" and p["latest_brochure_date"] is None  # 2026-03-28 제출분은 기준 시점 뒤
    assert "Item 11" in p["note"]
    # 그 시점 자료가 없으면 값을 비운다(오늘 값으로 채우지 않는다) → 신호도 만들지 않는다
    early = Investigation(source=src, manager_query="x", thesis="t", as_of=date(2020, 1, 1))
    e = early.adviser_profile({"crd": CRD})
    assert (e["adv_disclosures"], e["sec_registered"], e["adv_filing_date"]) == (None, None, None)
    from diligent.analytics import screen_flags  # noqa: F401 - 신호 규칙은 아래 screen_signals 로 확인
    past.load_confirmed_assumptions(_fresh())
    codes = {s["code"] for s in past.screen_signals({**ARGS, "period_old": "2025-06-30", "period_new": "2025-09-30"})["signals"]}
    assert "ADV_DISCLOSURES" not in codes and "NOT_SEC_REGISTERED" not in codes
