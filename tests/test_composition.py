"""펀드 모드 '구성 변화와 기여 종목'(diligent/composition.py), 같은 지수를 따르는 벤치마크(추적 차이), 지수 ETF 찾기(지수 이름·
N-PORT 를 내지 않는 ETF·공시 이력이 짧은 ETF).

손으로 만든 보유내역(같은 회사의 주식 종류, 종목코드 변경, 권리 증권), 개발용 가상 펀드(tests/fixtures/dev_fund, 실존 펀드와 무관),
가상 시리즈 목록으로 본다. 네트워크는 쓰지 않는다.
"""

import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from diligent import agents, analytics, composition as comp, grounding, nport, run
from diligent import fund_performance as fperf
from diligent.edgar import Filing13F, Position, build_holdings
from diligent.fund_review import FundInvestigation
from diligent.fund_source import FundSource, series_key
from diligent.tools import ToolInputError

FX = Path(__file__).parent / "fixtures" / "dev_fund"
ETF, GROWTH = "S000999501", "S000999502"
OLD, NEW = "2026-03-31", "2026-06-30"
ARGS = {"series_id": ETF, "period_old": OLD, "period_new": NEW}


def H(period: str, rows: list[tuple]):
    """rows: (cusip, 이름, 금액, 주식 수)."""
    f = Filing13F(cik=1, form="NPORT-P", accession=f"0000000001-26-{period.replace('-', '')[2:8]}", filing_date="2026-08-28",
                  period=period)
    pos = [Position(r[1], "COM", r[0], float(r[2]), float(r[3]), "SH", "", "SOLE") for r in rows]
    return build_holdings(f, pos, "test://", "2026-11-11T00:00:00+00:00")


# 직전 공시: Alphabet A·C, Microsoft, Carnival(옛 법인), Hologic, Fox A
OLD_H = H(OLD, [("02079K305", "ALPHABET INC-CL A", 1000, 100), ("02079K107", "ALPHABET INC-CL C", 900, 90),
                ("594918104", "MICROSOFT CORP", 2000, 50), ("143658300", "CARNIVAL CORP", 500, 100),
                ("436440101", "HOLOGIC INC", 300, 10), ("35137L105", "FOX CORP CL A", 300, 30)])
# 이번 공시: Alphabet A·C(값 증가), Microsoft(일부 매도), Carnival 새 법인(종목코드·이름 바뀜, 보유액 비슷), Marvell 새로 편입,
# Hologic 권리 증권(가격 0, CUSIP 없음), Fox B(같은 회사의 새 주식 종류)
NEW_H = H(NEW, [("02079K305", "ALPHABET INC-CL A", 1300, 100), ("02079K107", "ALPHABET INC-CL C", 1170, 90),
                ("594918104", "MICROSOFT CORP", 1600, 40), ("G2004J103", "CARNIVAL CORP LTD", 520, 100),
                ("573874104", "MARVELL TECHNOLOGY INC", 400, 8), ("~HOLCVR01", "HOLOGIC INC", 0, 10),
                ("35137L105", "FOX CORP CL A", 300, 30), ("35137L204", "FOX CORP CL B", 100, 10)])


def _built():
    cmp = analytics.compare(OLD_H, NEW_H)
    from diligent import performance as perf
    raw = perf.quarter_performance(OLD_H, NEW_H, cmp=cmp)
    return comp.build(cmp, raw, eo="E1", en="E2", series_id="S000000001")


def _ground(texts: list[str], data: dict) -> dict:
    """화면 문장을 그 근거 하나 안에서 대조(fund_review._ground_lines 와 같은 방법)."""
    ev = [{"id": "E9", "data": data}]
    out = []
    for t in texts:
        shadow = {"overall": {"headline": "", "summary": ""}, "top_signals": [], "discarded": [], "ddq_questions": [],
                  "assumption_status": [{"assumption_id": "_c", "status": "HOLDS", "summary": t, "evidence_ids": ["E9"]}]}
        out.append(grounding.check_brief_scoped(shadow, ev, [], {}))
    return {"pass": all(r["pass"] for r in out), "checked": sum(r["numbers_checked"] for r in out),
            "unmatched": [u for r in out for u in r["unmatched"]]}


# ================================================================ 발행인 단위 편입·편출과 비중 변화
def test_share_classes_merge_and_only_new_companies_count_as_added():
    d, disp = _built()
    assert [x["issuer"] for x in d["added"]] == ["MARVELL TECHNOLOGY INC"]  # Fox B 는 Fox(이미 보유)의 새 주식 종류
    assert [x["issuer"] for x in d["removed"]] == ["HOLOGIC INC"]
    assert (d["added_count"], d["removed_count"]) == (1, 1)
    total_new = 1300 + 1170 + 1600 + 520 + 400 + 0 + 300 + 100
    assert d["added"][0]["weight_new"] == pytest.approx(400 / total_new, abs=1e-6)
    assert d["removed"][0]["weight_old"] == pytest.approx(300 / 5000, abs=1e-6)
    # 같은 회사의 주식 종류(Alphabet A·C)는 한 종목: 비중은 두 종류의 합
    alpha = next(x for x in d["weight_increases"] if x["issuer"].startswith("ALPHABET"))
    assert alpha["weight_old"] == pytest.approx(1900 / 5000, abs=1e-6) and alpha["weight_new"] == pytest.approx(2470 / total_new, abs=1e-6)
    assert alpha["weight_change_pp"] == pytest.approx(alpha["weight_new"] - alpha["weight_old"], abs=2e-6)
    assert alpha["name"] == "Alphabet" and alpha["cause"] == "주가 움직임"
    msft = next(x for x in d["weight_decreases"] if x["issuer"] == "MICROSOFT CORP")
    assert msft["cause"] == "보유 주식 수 변화"  # 주식 수 50 → 40: 매매 효과가 주가 효과보다 크다
    # 항목마다 그 값이 나온 공시의 근거: 편입 = 이번, 편출 = 직전, 비중 변화 = 둘 다
    assert d["added"][0]["evidence_ids"] == ["E2"] and d["removed"][0]["evidence_ids"] == ["E1"]
    assert alpha["evidence_ids"] == ["E1", "E2"]
    # 보유 종목 수도 회사 기준: 직전 5개(Alphabet A·C 는 하나), 이번 5개(Fox A·B 는 하나, 가격 0 인 권리 증권은 세지 않음)
    assert disp["added_all"] == d["added"] and (d["n_issuers_old"], d["n_issuers_new"]) == (5, 5)


def test_code_changes_and_rights_are_not_counted_as_trades():
    d, _ = _built()
    # Carnival: 회사 이름(법인 접미사를 뗀 것)이 같고 보유액이 비슷 → 종목코드·법인 형태 변경
    assert [(x["issuer_before"], x["issuer"]) for x in d["code_changes"]] == [("CARNIVAL CORP", "CARNIVAL CORP LTD")]
    assert "CARNIVAL CORP LTD" not in [x["issuer"] for x in d["added"]]
    # Hologic 권리 증권(가격 0)은 0.005% 미만이라 편입 목록·개수에서 뺀다. Hologic 본주는 편출로 남는다(보유액이 크게 다름)
    assert d["tiny_items_excluded"] == 1
    assert (d["securities_new"], d["securities_exited"]) == (4, 2)  # 종목코드 기준: Carnival 새 코드·Marvell·권리 증권·Fox B
    assert any("종목코드나 법인 형태가 바뀐" in n for n in d["notes"]) and any("0.005% 미만" in n for n in d["notes"])
    assert comp._core("Carnival Corp. Ltd.") == comp._core("CARNIVAL CORP") == "CARNIVAL"


def test_contributors_come_from_the_price_estimate_and_cite_both_filings():
    d, _ = _built()
    c = d["contributors"]
    assert c["months"] == ["2026-04", "2026-05", "2026-06"]
    top = c["top"][0]
    assert top["issuer"].startswith("ALPHABET") and top["return_pct"] == pytest.approx(0.3, abs=1e-4)
    assert top["contribution_pp"] == pytest.approx(1900 / 5000 * 0.3, abs=1e-6) and top["evidence_ids"] == ["E1", "E2"]
    assert [x["issuer"] for x in c["bottom"]] == []  # Microsoft 주가는 그대로(40 → 40)


def test_screen_lines_are_plain_korean_and_pass_the_grounding_checker():
    d, _ = _built()
    lines = comp.lines(d)
    texts = [x["text"] for x in lines]
    assert [x["key"] for x in lines] == ["counts", "added", "removed", "moves", "contributors"]
    assert texts[0].startswith("두 공시(2026-03-31 → 2026-06-30) 사이 새로 편입된 종목은 1개, 편출된 종목은 1개입니다.")
    assert "Marvell Technology(7.42%)" in texts[1] and "Hologic(6.00%)" in texts[2]  # 400 ÷ 5,390, 300 ÷ 5,000
    assert "이번 분기(2026년 4월~6월) 수익률에 가장 크게 더한 종목은 Alphabet(+11.40%p)" in texts[4]
    assert not any(ch.isascii() and ch.isalpha() and "_" in t for t in texts for ch in t)  # 내부 필드 이름 없음
    g = _ground(texts, d)
    assert g["pass"] and g["checked"] == 9, g["unmatched"]  # 개수 2, 비중 합계 2, 편입 1, 편출 1, 비중 변화 2, 기여도 1
    # 근거에 없는 숫자는 대조에서 걸린다(문장을 고쳐 쓰면 화면에 내지 않는다)
    bad = _ground([texts[1].replace("7.42%", "8.12%")], d)
    assert not bad["pass"] and bad["unmatched"][0]["text"] == "8.12%"


def test_names_with_digits_use_the_full_name_so_they_are_not_read_as_numbers():
    d = {"period_old": OLD, "period_new": NEW, "months": ["2026-04", "2026-05", "2026-06"], "added_count": 1,
         "added_weight_total": 0.0123, "removed_count": 0, "removed_weight_total": 0.0,
         "added": [{"issuer": "3M CO", "name": "3M", "ticker": "MMM", "weight_new": 0.0123, "evidence_ids": ["E2"]}],
         "removed": [], "weight_increases": [], "weight_decreases": [], "contributors": None}
    texts = [x["text"] for x in comp.lines(d)]
    assert "3M Co(1.23%)" in texts[1]
    assert _ground(texts, d)["pass"]
    assert comp.display_name("CAMPBELL'S COMPANY/THE") == "Campbell's" and comp.display_name("Campbell's Company/The") == "Campbell's"


def test_no_change_and_only_detractor_wording():
    d = {"period_old": OLD, "period_new": NEW, "months": ["2026-04", "2026-05", "2026-06"], "added_count": 0, "removed_count": 0,
         "added": [], "removed": [], "weight_increases": [], "weight_decreases": [],
         "contributors": {"top": [], "bottom": [{"issuer": "BETA CORP", "name": "Beta", "contribution_pp": -0.0042}]}}
    texts = [x["text"] for x in comp.lines(d)]
    assert texts[0] == "두 공시(2026-03-31 → 2026-06-30) 사이 새로 편입되거나 편출된 종목은 없습니다."
    assert texts[1] == "이번 분기(2026년 4월~6월) 수익률에 더한 종목은 없고, 가장 크게 뺀 종목은 Beta(−0.42%p)입니다."
    assert comp.period_phrase({"months": fperf.months_after("2025-06-30", "2026-06-30")}) == "점검 구간(2025년 7월~2026년 6월)"
    assert comp.month_span(["2025-12", "2026-01", "2026-02"]) == "2025년 12월~2026년 2월"


# ================================================================ 공개 지연(제출일 − 보고 기준일)
def test_disclosure_lag_uses_original_filing_dates_and_the_next_deadline():
    f = lambda d: SimpleNamespace(filing_date=d)  # noqa: E731
    q = {"2025-09-30": {"original": f("2025-11-25"), "amendments": []}, "2025-12-31": {"original": f("2026-02-26"), "amendments": []},
         "2026-03-31": {"original": f("2026-05-28"), "amendments": [f("2026-07-13")]}, NEW: {"original": f("2026-08-28"), "amendments": []}}
    d = comp.disclosure_facts(q, NEW)
    assert (d["lag_days_new"], d["lag_days_min"], d["lag_days_max"], d["filings_counted"]) == (59, 56, 59, 4)
    assert (d["next_period"], d["next_deadline"]) == ("2026-09-30", "2026-11-30")  # 11-29 는 일요일
    assert comp.next_period("2026-08-31") == "2026-11-30" and comp.next_period("2026-11-30") == "2027-02-28"
    line = comp.lag_line({"disclosure": d})
    assert line == ("보유 종목은 분기말 기준이라 공개까지 약 두 달이 걸립니다: 이번 자료는 2026-06-30 기준으로 2026-08-28에 공개됐고"
                    "(59일 뒤), 그 뒤의 편입·편출은 아직 반영되지 않았습니다.")
    assert _ground([line], {"disclosure": d})["pass"]


# ================================================================ 펀드 모드 조사에 붙인 모습(가상 펀드)
def _inv(as_of=None, strategy_text=None, monkeypatch=None) -> FundInvestigation:
    src = FundSource.fixture(FX, "SINV", as_of)
    st = src.strategy()
    if strategy_text is not None:
        monkeypatch.setattr(src, "strategy", lambda: {**st, "text": strategy_text})
    return FundInvestigation(source=src, manager_query=src.fund_label(), thesis=st["text"] if st else "투자 논리",
                             thesis_source={"kind": "user"}, as_of=date.fromisoformat(as_of) if as_of else None)


def _tools(inv, role="investigator"):
    return {t.name: t for t in inv.specs(role)}


def test_fund_performance_returns_a_composition_summary_with_its_own_evidence():
    inv = _inv()
    out = _tools(inv)["fund_performance"].handler(ARGS)
    c = out["composition"]
    e = inv.store.get(c["evidence_id"])
    assert e.type == "composition" and e.title == f"구성 변화와 기여 종목: {OLD} → {NEW}"
    q = inv._quarters(series_key(ETF))
    assert e.derived_from == [inv._holdings_ev(series_key(ETF), OLD)[1], inv._holdings_ev(series_key(ETF), NEW)[1]]
    assert (c["added_count"], c["removed_count"]) == (2, 1) and "evidence_id 를 인용" in c["note"]
    assert [x["issuer"] for x in c["added"]] == ["FICTIONAL INNOVATION 15 INC", "FICTIONAL PRIVATE ROBOTICS CORP SERIES B"]
    assert e.data["disclosure"]["filing_date_new"] == q[NEW]["original"].filing_date
    assert "composition" in out["note"] and out["benchmark"]["same_index"] is False and "benchmark_note" not in out


def test_composition_section_covers_latest_filings_and_a_different_review_window():
    inv = _inv()
    t = _tools(inv)
    t["fund_performance"].handler(ARGS)
    assert inv.composition_section() is None  # 브리프가 없으면 만들지 않는다
    inv.brief = {"overall": {}}
    inv.focus = {"mode": "fund", "period_old": OLD, "period_new": NEW}
    sec = inv.composition_section()
    assert [s["key"] for s in sec["segments"]] == ["latest"] and sec["history"]["short"] is False
    seg = sec["segments"][0]
    assert seg["grounding"]["pass"] and seg["grounding"]["numbers_checked"] >= 10 and not seg["dropped_lines"]
    assert seg["period_label"] == "이번 분기(2026년 4월~6월)" and seg["lag_line"].endswith("아직 반영되지 않았습니다.")
    # 점검 구간이 최근 두 공시와 다르면(여러 분기) 그 구간도 따로 견준다
    inv.focus = {"mode": "fund", "period_old": "2025-06-30", "period_new": NEW}
    sec2 = inv.composition_section()
    assert [(s["key"], s["period_old"]) for s in sec2["segments"]] == [("latest", OLD), ("review", "2025-06-30")]
    review = inv.store.get(sec2["segments"][1]["evidence_id"]).data
    assert review["months"][0] == "2025-07" and sec2["segments"][1]["period_label"].startswith("점검 구간(2025년 7월")
    assert all(s["grounding"]["pass"] for s in sec2["segments"])


def test_lines_that_fail_grounding_are_not_shown(monkeypatch):
    inv = _inv()
    inv.brief = {"overall": {}}
    real = comp.lines
    monkeypatch.setattr(comp, "lines", lambda d: real(d) + [{"key": "bad", "text": "편입 종목은 99개입니다."}])
    seg = inv.composition_section()["segments"][0]
    assert "편입 종목은 99개입니다." in seg["dropped_lines"] and all(x["key"] != "bad" for x in seg["lines"])
    assert seg["grounding"]["pass"] is False


def test_run_result_includes_the_composition_section_and_its_evidence():
    inv = _inv()
    _tools(inv)["fund_performance"].handler(ARGS)
    inv.brief = {"overall": {}}
    r = run.build_result(inv, "run-1", "scripted", "completed", None)
    sec = r["composition"]
    ids = {e["id"] for e in r["evidence"]}
    assert sec["segments"] and sec["segments"][0]["evidence_id"] in ids
    assert json.loads(json.dumps(r, ensure_ascii=False, default=str))["composition"]["segments"][0]["lines"]


def test_one_filing_only_says_why_there_is_nothing_to_compare():
    inv = _inv(as_of="2025-03-01")  # 2024-12-31 공시만 보인다
    inv.brief = {"overall": {}}
    sec = inv.composition_section()
    assert sec["segments"] == [] and "1건뿐" in sec["unavailable"] and sec["history"]["short"] is True


def test_short_history_is_flagged_in_profile_and_performance_caveats():
    inv = _inv(as_of="2025-07-01")  # 2024-12-31, 2025-03-31 두 공시만
    t = _tools(inv)
    prof = t["fund_profile"].handler({"series_id": ETF})
    assert "공개된 N-PORT 공시가 2건(2024-12-31 기준부터)" in prof["history_note"]
    out = t["fund_performance"].handler({"series_id": ETF, "period_old": "2024-12-31", "period_new": "2025-03-31"})
    assert out["history"]["short"] is True and any("공시는 2건" in c for c in out["caveats"])
    inv.brief = {"overall": {}}
    assert any("12개월" in n for n in inv.brief_notes()) or out["returns"]["trailing_12m"]


def test_longer_history_alternative_is_named_for_qqq():
    assert fperf.LONGER_HISTORY["QQQ"] == ("QQQM", "Nasdaq-100 Index")
    assert fperf.INDEX_OF_TICKER["QQQM"] == fperf.INDEX_OF_TICKER["QQQ"] == "Nasdaq-100 Index"


# ================================================================ 같은 지수를 따르는 벤치마크(추적 차이)
TRACK_SP500 = ("Investment Objective: The Fund seeks to track the investment results of an index composed of large-capitalization "
               "U.S. equities. Principal Investment Strategies: The Fund seeks to track the investment results of the S&P 500 "
               "(the Underlying Index).")


def test_tracked_index_reads_the_index_named_after_track_wording():
    assert fperf.tracked_index(TRACK_SP500) == "S&P 500 Index"
    assert fperf.tracked_index("designed to track the performance of the S&P 500 Index (the Target Index)") == "S&P 500 Index"
    assert fperf.tracked_index("seeks to track the investment results, before fees and expenses, of the Nasdaq-100 Index") == \
        "Nasdaq-100 Index"
    assert fperf.tracked_index("The fund's goal is to track as closely as possible, before fees and expenses, the total return of "
                               "the Dow Jones U.S. Dividend 100 Index.") == "Dow Jones U.S. Dividend 100 Index"
    assert fperf.tracked_index("seeks to track the investment results of the S&P 500 Growth Index") == "S&P 500 Growth Index"
    assert fperf.tracked_index("designed to track the performance of the Standard & Poor's 500 Index") == "S&P 500 Index"
    assert fperf.tracked_index("The Fund seeks long-term growth of capital. It does not seek to track the S&P 500 Index.") is None
    assert fperf.tracked_index("") is None


def test_index_fund_tracking_the_benchmark_index_reads_differences_as_tracking(monkeypatch):
    inv = _inv(strategy_text=TRACK_SP500, monkeypatch=monkeypatch)
    inv.submit_assumptions({"assumptions": [
        {"id": "A1", "label": "주식 80% 이상", "statement": "주식 80% 이상 가정이다.", "metric": "fund_equity_share", "operator": ">=",
         "threshold": 0.8, "threshold_high": None, "importance": 5, "evidence_needed": "N-PORT 공시로 확인한다.",
         "falsifier": "주식 비중이 80% 아래로 내려간다.", "falsifiable_by": "public_data"}], "thesis_bias_flags": []})
    t = _tools(inv)
    cfg = inv._benchmark_config()  # 투자설명서 비교 지수 S&P 500 → 기본 벤치마크(S&P 500 지수 ETF)와 같은 지수
    assert cfg["relation"] == "same_index" and cfg["tracked_index"] == cfg["benchmark_index"] == "S&P 500 Index"
    assert "추적 차이" in cfg["selection"]
    out = t["fund_performance"].handler(ARGS)
    b = out["benchmark"]
    assert b["same_index"] is True and b["index"] == "S&P 500 Index" and "추적 차이" in out["benchmark_note"]
    assert out["attribution"]["available"] is False and "같은 S&P 500 Index를 따르는 ETF" in out["attribution"]["reason"]
    assert out["returns"]["tracking"]["months_compared"] >= 1
    assert any("시장보다 잘했거나 못했다는 뜻이 아니다" in c for c in out["caveats"])
    rets = inv.fund_returns({"series_id": ETF, "n_quarters": 4})
    assert rets["benchmark"]["same_index"] is True and "추적 차이" in rets["benchmark"]["note"]
    # 12개월 −27.9%p 차이가 나도 같은 지수를 따르는 ETF 와의 차이라 '벤치마크보다 낮은 수익률' 신호를 만들지 않는다
    t["fund_profile"].handler({"series_id": ETF})
    sig = {s["code"] for s in t["screen_signals"].handler({**ARGS, "crd": 999501})["signals"]}
    assert "FUND_UNDERPERFORMANCE" not in sig and "FUND_DERIVATIVES" in sig
    notes = inv.brief_notes()
    assert notes and "추적 차이" in notes[0] and "높았다·낮았다" in notes[0]
    inv.verdicts, inv.assessment = {"verdicts": []}, {"judgments": []}
    p = agents.prompt_brief(inv)
    assert "[이 펀드의 참고 사항]" in p and p.index("[이 펀드의 참고 사항]") < p.index("검증 결과를 반영해")


def test_market_benchmark_is_unchanged_for_an_active_fund():
    inv = _inv()
    cfg = inv._benchmark_config()
    assert cfg["relation"] == "market" and cfg["tracked_index"] is None
    assert inv.brief_notes() == []


def test_fund_that_is_the_benchmark_is_compared_with_another_etf_on_the_same_index(monkeypatch):
    inv = _inv(strategy_text=TRACK_SP500, monkeypatch=monkeypatch)
    peer = inv.source.series(GROWTH)
    monkeypatch.setattr(inv.source, "resolve_fund_series",
                        lambda key: (inv.source.fund, None) if key == "IVV" else (peer, None))
    cfg = inv._index_relation({"id": ETF, "class": "IVV", "label": None, "matched_index": None, "selection": "기본 벤치마크"},
                              {"id": "S000004310", "class": "IVV", "label": None})
    assert cfg["relation"] == "same_index" and cfg["id"] == GROWTH and cfg["class"] == "VOO"
    assert cfg["label"] == f"{peer.name}(VOO)" and "자체라 같은 S&P 500 Index를 따르는" in cfg["selection"]
    assert "iShares Core S&P 500 ETF(IVV) 자체라" in cfg["selection"]

    def nothing(key):
        raise nport.NportInputError("없음")

    monkeypatch.setattr(inv.source, "resolve_fund_series", nothing)
    alone = inv._index_relation({"id": ETF, "class": "IVV", "label": None, "matched_index": None, "selection": "기본"},
                                {"id": "S000004310", "class": "IVV", "label": None})
    assert alone["relation"] == "same_fund" and alone["id"] == ETF and "이 펀드 자신" in alone["selection"]


# ================================================================ 지수 ETF 찾기
def _catalog():
    def s(sid, name, reg, *tickers):
        return nport.FundSeries(sid, name, 1, reg, classes=tuple(nport.FundClass(f"C{sid[1:]}{i}", t or "", t) for i, t in
                                                                   enumerate(tickers or ("",))))
    rows = [s("S000101292", "Invesco QQQ Trust, Series 1", "INVESCO QQQ TRUST, SERIES 1", "QQQ"),
            s("S000069448", "Invesco NASDAQ 100 ETF", "Invesco Exchange-Traded Fund Trust II", "QQQM"),
            s("S000002839", "Vanguard 500 Index Fund", "VANGUARD INDEX FUNDS", "VFIAX", "VOO"),
            s("S000004310", "iShares Core S&P 500 ETF", "iSHARES TRUST", "IVV"),
            s("S000006983", "SPDR Portfolio S&P 500 ETF", "SPDR SERIES TRUST", "SPYM"),
            s("S000024919", "ProShares UltraPro QQQ", "ProShares Trust", "TQQQ"),
            s("S000104206", "Direxion Daily QQQ Bull 4X ETF", "Direxion Shares ETF Trust"),
            s("S000027821", "INVESCO S&P 500 INDEX FUND", "AIM COUNSELOR SERIES TRUST", "SPIAX"),
            s("S000006821", "ProShares Ultra S&P500", "ProShares Trust", "SSO"),
            s("S000069698", "Invesco Nasdaq 100 Index Fund", "Invesco Exchange-Traded Self-Indexed Fund Trust"),
            s("S000030012", "Vanguard S&P 500 Growth Index Fund", "VANGUARD ADMIRAL FUNDS", "VOOG")]
    return {x.series_id: x for x in rows}


def _ids(query, limit=6):
    return [s.classes[-1].ticker or s.name for s in nport.match_series(_catalog(), query, limit)]


def test_exact_ticker_comes_first_and_qqq_brings_the_longer_history_etf():
    ids = _ids("QQQ")
    assert ids[:2] == ["QQQ", "QQQM"] and set(ids[2:4]) == {"TQQQ", "Direxion Daily QQQ Bull 4X ETF"}  # 이름 검색은 그 뒤
    assert _ids("qqq")[:2] == ["QQQ", "QQQM"]
    for t in ("VOO", "IVV", "QQQM", "SPYM"):
        assert _ids(t)[0] == t
    assert nport.search_hints("QQQ")["hints"] == {"QQQM": "같은 나스닥100 지수 · 공시 이력이 더 김"}


@pytest.mark.parametrize("query", ["S&P 500", "S&P500", "s&p 500", "SP500", "에스앤피500", "에스앤피 500", "S&P 500 지수"])
def test_sp500_aliases_put_the_main_trackers_first(query):
    assert _ids(query)[:3] == ["VOO", "IVV", "SPYM"]
    h = nport.search_hints(query)
    assert h["alias"] == "S&P 500" and h["hints"]["VOO"] == "S&P 500 대표 추종 ETF" and h["notice"] is None


@pytest.mark.parametrize("query", ["나스닥100", "나스닥 100", "Nasdaq-100", "NASDAQ100", "nasdaq 100"])
def test_nasdaq100_aliases_put_qqq_and_qqqm_first(query):
    ids = _ids(query)
    assert ids[:2] == ["QQQ", "QQQM"] and "Invesco Nasdaq 100 Index Fund" in ids  # 이름 검색은 영문 이름으로
    assert nport.search_hints(query)["alias"] == "나스닥100"


def test_alias_needs_the_whole_query_so_narrower_indexes_search_by_name():
    assert nport.index_alias("S&P 500 Growth") is None
    assert _ids("S&P 500 Growth")[0] == "VOOG"
    assert nport.index_alias("Vanguard 500") is None


def test_spy_is_a_unit_investment_trust_and_suggests_ivv_or_voo():
    msg = nport.unsupported_message("spy")
    assert msg == ("SPY(SPDR S&P 500 ETF Trust)는 단위형 투자신탁(UIT)이라 SEC에 N-PORT를 내지 않아 보유 종목·수익률 공시로 점검할 수 "
                   "없습니다. 같은 S&P 500 지수를 따르는 IVV나 VOO로 점검해 보세요.")
    assert _ids("SPY")[:2] == ["IVV", "VOO"]
    assert nport.search_hints("SPY")["notice"] == msg and nport.search_hints("SPY")["hints"]["IVV"].startswith("SPY 대신")
    with pytest.raises(nport.NportUnsupportedFund, match="IVV나 VOO"):
        nport.resolve("SPY", _catalog())
    assert "IJH나 IVOO" in nport.unsupported_message("MDY")
    assert nport.unsupported_message("DIA").endswith("점검할 수 없습니다.")  # N-PORT 를 내는 대안을 정해 두지 않았다
    assert nport.unsupported_message("VOO") is None


def test_run_start_with_spy_explains_instead_of_falling_back_to_a_name_search():
    with pytest.raises(ToolInputError) as e:
        run.build_fund_investigation("SPY", "S&P 500 지수를 따른다", source="fixture", fixture_dir=FX)
    assert "IVV나 VOO" in str(e.value) and "이름으로 점검하려면" not in str(e.value)


def test_server_search_returns_notice_hints_and_filing_history(monkeypatch):
    from fastapi.testclient import TestClient

    import diligent.server as server

    monkeypatch.setattr(server, "FUND_FIXTURE_DIR", str(FX))
    monkeypatch.setattr(server, "_FUND_FINDERS", {})
    monkeypatch.delenv("DILIGENT_PUBLIC_PORT", raising=False)
    c = TestClient(server.app)
    spy = c.get("/api/funds/search", params={"q": "SPY", "source": "fixture"}).json()
    assert "IVV나 VOO" in spy["notice"] and spy["alias"] is None
    sinv = c.get("/api/funds/search", params={"q": "SINV", "source": "fixture"}).json()
    top = sinv["candidates"][0]
    assert top["series_id"] == ETF and top["history"] == {"filings": 7, "first_filed": top["history"]["first_filed"],
                                                          "last_filed": "2026-08-26", "short": False}
    assert top["hint"] is None and top["hint_ticker"] is None and sinv["notice"] is None
    sp = c.get("/api/funds/search", params={"q": "S&P 500", "source": "fixture"}).json()
    assert sp["alias"] == "S&P 500"


def test_index_names_with_digits_are_names_not_numbers():
    # 'Nasdaq-100', '나스닥100', 'Russell 2000', 'S&P MidCap 400' 의 숫자는 지수 이름이다(근거와 대조하지 않는다)
    for text in ("Nasdaq-100 지수를 따른다", "NASDAQ 100 지수", "나스닥100 구성 종목", "Russell 2000 지수", "S&P MidCap 400 지수",
                 "S&P 500 지수", "Dow Jones U.S. Dividend 100 지수"):
        assert grounding.scan_numbers(text) == [] and grounding.extract_numbers(text) == [], text
    # 이름 밖의 숫자는 그대로 대조한다
    assert [t.raw for t in grounding.scan_numbers("Nasdaq-100 지수의 100개 종목 가운데 3개")] == ["100", "3"]


def test_grounding_reads_pyeonchul_as_exited_count():
    ev = [{"id": "E1", "data": {"exited_positions_count": 3, "n_equity_positions": {"old": 20, "new": 19}}}]

    def check(text):
        brief = {"overall": {"headline": "", "summary": ""}, "top_signals": [], "discarded": [], "ddq_questions": [],
                 "assumption_status": [{"assumption_id": "A1", "status": "HOLDS", "summary": text, "evidence_ids": ["E1"]}]}
        return grounding.check_brief_scoped(brief, ev, [], {})

    assert check("편출 종목은 3개다.")["pass"]
    assert not check("편출 종목은 19개다.")["pass"]  # 19는 보유 종목 수다
