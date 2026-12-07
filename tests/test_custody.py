"""위탁 계좌 보유내역 파일로 하는 점검: 파일 형식·검증(diligent/custody.py), 그 파일로 도는 도구(diligent/custody_review.py),
실행 기록에 남는 사본과 무결성, 출처 표시. 모델 없이 돈다(정해진 순서로 도구를 부르는 가짜 실행 계층)."""

import json
from datetime import date
from pathlib import Path

import pytest

from diligent import agents, custody, reuse, run
from diligent.custody_review import AccountInvestigation, build
from diligent.sources import FixtureSource
from diligent.tools import Investigation, ToolInputError
from test_agent_design import ScriptedBackend, _questions, _redteam, _top

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "examples" / "sample_account_holdings.csv"
FX = ROOT / "tests" / "fixtures" / "dev_manager"
CRD = 999001  # 가상 운용사(tests/fixtures/dev_manager)의 IAPD 등록 번호
THESIS = ("시연용 가상 계좌 A는 미국 대형 우량주 위탁 계좌다. 30~40개 종목에 분산하고 한 종목은 20% 이내로 두며 옵션은 쓰지 않는다. "
          "운용사의 운용 규모는 안정적이다.")
MANDATE = {"max_position_weight": 0.2, "allow_options": False}
HEAD = "As Of Date,Security Name,Ticker,Quantity,Market Value USD,Instrument Type,Put/Call\n"
# 손으로 계산하는 작은 파일: 가격 A 10→12, B 30→36(절반 매도), C 신규 100, 마지막 기준일에 옵션 한 건
TINY = HEAD + """2026-06-30,Alpha Co,AAA,100,1000,Equity,
2026-06-30,Beta Co,BBB,100,3000,Equity,
2026-09-30,Alpha Co,AAA,100,1200,Equity,
2026-09-30,Beta Co,BBB,50,1800,Equity,
2026-09-30,Gamma Co,CCC,10,1000,Equity,
2026-09-30,Beta Co Call,BBB 270115C00040000,2,200,Option,Call
2026-09-30,USD Cash,,,500,Cash,
"""


def _asm(firm_metric="raum_change_pct"):
    def a(i, label, metric, op, lo, hi, imp):
        return {"id": i, "label": label, "statement": f"{label} 가정이다.", "metric": metric, "operator": op, "threshold": lo,
                "threshold_high": hi, "importance": imp, "evidence_needed": "보유내역으로 확인한다.",
                "falsifier": f"{label} 기준을 벗어난 관찰이 나온다.", "falsifiable_by": "public_data"}

    return [a("A1", "종목 수 30~40개", "n_equity_positions", "between", 30, 40, 4),
            a("A2", "단일 종목 20% 이내", "max_position_weight", "<=", 0.2, None, 5),
            a("A3", "옵션 미사용", "option_rows", "==", 0, None, 4),
            a("A4", "운용 규모 안정", firm_metric, ">=", -0.1, None, 3)]


def _sample() -> custody.AccountFile:
    return custody.parse(SAMPLE.read_bytes(), SAMPLE.name)


def _errors(text, name="x.csv") -> custody.HoldingsFileError:
    with pytest.raises(custody.HoldingsFileError) as e:
        custody.parse(text, name)
    return e.value


# ================================================================ 파일 형식: 열 이름은 너그럽게
def test_sample_file_is_a_synthetic_account_with_four_quarter_ends():
    book = _sample()
    s = book.summary()
    assert book.is_sample and s["sample"] and s["kind"] == "account_file"
    assert book.periods == ["2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30"]
    assert book.account == "시연용 가상 계좌 A (미국 대형주)" and book.label == book.account
    assert book.id_kind == "cusip" and s["identifier_label"] == "CUSIP"
    assert [(p["equity_rows"], p["option_rows"], p["other_rows"]) for p in s["periods"]] == [(33, 0, 1), (34, 0, 1), (33, 0, 1), (31, 1, 1)]
    assert [p["row_text"] for p in s["periods"]] == ["2~35행", "36~70행", "71~104행", "105~137행"]
    assert s["rows"] == 136 and len(SAMPLE.read_text(encoding="utf-8").splitlines()) == 137
    assert 9_000_000_000 <= book.key < 10_000_000_000  # SEC 의 CIK 와 겹치지 않는 계좌 번호
    assert s["notes"] == ["주식·옵션이 아닌 행 4개(현금 4행)는 주식 지표 계산에서 뺐습니다."]


def test_header_names_order_and_encoding_are_tolerated():
    korean = ("위탁 계좌 보유내역\n출력일,2026-10-05\n\n"
              "종목명;평가액(USD);수량;티커;기준일;비고;통화\n"
              "Alpha Co;\"$1,000.00\";100;aaa;06/30/2026;메모;USD\n"
              "Beta Co;3,000;100;bbb;2026.06.30;;USD\n"
              "Alpha Co;1200;100;AAA;20260930;;usd\n"
              "Beta Co;1800;50;BBB;30/09/2026;;USD\n")
    for data in (korean, korean.encode("cp949"), b"\xef\xbb\xbf" + korean.encode("utf-8")):
        book = custody.parse(data, r"C:\내 문서\계좌 A.csv")
        assert book.periods == ["2026-06-30", "2026-09-30"] and book.id_kind == "ticker"
        assert book.file_name == "계좌 A.csv" and book.label == "계좌 A"  # 경로는 버리고 파일 이름만 남긴다
        assert [(r.row, r.key, r.quantity, r.value_usd) for r in book.rows] == [
            (5, "AAA", 100.0, 1000.0), (6, "BBB", 100.0, 3000.0), (7, "AAA", 100.0, 1200.0), (8, "BBB", 50.0, 1800.0)]
        assert book.columns == {"name": "종목명", "value": "평가액(USD)", "quantity": "수량", "ticker": "티커", "date": "기준일",
                                "currency": "통화"}
        assert any(n.startswith("쓰지 않은 열: 비고") for n in book.notes)
    for alias in ("Position Date,Description,Symbol,Shares,Market Value", "평가일,증권명,심볼,보유수량,평가금액",
                  "as_of_date,SECURITY_NAME,ticker symbol,QTY,market value (usd)"):
        text = alias + "\n2026-06-30,Alpha Co,AAA,100,1000\n2026-09-30,Alpha Co,AAA,100,1200\n"
        assert len(custody.parse(text).rows) == 2
    guide = custody.format_guide()  # 받는 열 이름은 안내에 그대로 나온다
    assert {c["field"] for c in guide["columns"] if c["required"]} == {"date", "name", "quantity", "value"}
    assert "Symbol" in next(c for c in guide["columns"] if c["field"] == "ticker")["aliases"]
    assert guide["max_bytes"] == 2_000_000 and guide["max_rows"] == 5_000


def test_identifier_basis_cusip_isin_or_ticker():
    head = "Date,Name,CUSIP,ISIN,Ticker,Quantity,Value\n"
    both = head + ("2026-06-30,Apple Inc,037833100,,AAPL,10,2000\n2026-06-30,Microsoft Corp,,US5949181045,MSFT,10,4000\n"
                   "2026-09-30,Apple Inc,03783310,,AAPL,10,2100\n2026-09-30,Microsoft Corp,594918104,,MSFT,10,4100\n")
    book = custody.parse(both)
    assert book.id_kind == "cusip"  # 미국 ISIN 은 가운데 9자리, 8자리 CUSIP 은 검증 숫자를 붙여 같은 종목으로 본다
    assert sorted({r.key for r in book.rows}) == ["037833100", "594918104"] and {r.ident for r in book.rows} == {"AAPL", "MSFT"}
    ticker = head + "2026-06-30,Samsung Electronics,,KR7005930003,005930.KS,10,500\n2026-09-30,Samsung Electronics,,KR7005930003,005930.KS,10,520\n"
    assert custody.parse(ticker).id_kind == "ticker"
    assert "종목을 티커로 가렸습니다" in custody.parse(ticker).notes[0]
    e = _errors(head + "2026-06-30,Samsung Electronics,,KR7005930003,,10,500\n2026-09-30,Apple Inc,037833100,,,10,2100\n")
    assert "2행: 종목을 가릴 종목코드가 없습니다" in str(e) and "미국·캐나다 밖의 ISIN" in str(e)
    e = _errors(head + "2026-06-30,Apple Inc,037833100,,AAPL,10,2000\n2026-09-30,Microsoft Corp,,,,10,4100\n")
    assert str(e).startswith("3행: 종목을 가릴 종목코드가 없습니다")


# ================================================================ 내용은 엄격하게: 행과 열을 적어 반려한다
def test_bad_rows_are_rejected_with_row_and_column():
    text = HEAD.replace("Put/Call\n", "Put/Call,Currency\n") + (
        "2026-06-30,Alpha Co,AAA,100,1000,Equity,,USD\n"
        "2026-05-31,Alpha Co,AAA,100,1000,Equity,,USD\n"        # 3행: 분기말이 아님
        "2026-09-30,Alpha Co,AAA,백,1200,Equity,,USD\n"          # 4행: 숫자가 아님
        "2026-09-30,Beta Co,BBB,-50,1800,Equity,,USD\n"         # 5행: 음수 수량
        "2026-09-30,Gamma Co,CCC,10,1000,Crypto,,USD\n"         # 6행: 모르는 상품 유형
        "2026-09-30,Delta Co,DDD,10,1000,Equity,,KRW\n"         # 7행: 달러가 아님
        "2026-09-30,Beta Co Call,BBB C,2,200,Option,,USD\n"     # 8행: 옵션 구분 없음
        "2026-09-30,,EEE,10,,Equity,,USD\n"                     # 9행: 이름·평가액 없음
        "2026-13-45,Zeta Co,ZZZ,10,100,Equity,,USD\n")          # 10행: 달력에 없는 날짜
    e = _errors(text)
    assert e.total == 9 and len(e.messages) == custody.MAX_ERRORS and str(e).endswith("이 밖에 고칠 곳이 1군데 더 있습니다.")
    assert e.messages[0] == "3행 ‘As Of Date’ 열: 2026-05-31은 분기말이 아닙니다. 기준일은 3·6·9·12월 말일만 받습니다."
    assert e.messages[1] == "4행 ‘Quantity’ 열: 숫자로 읽을 수 없습니다(‘백’)."
    assert e.messages[2].startswith("5행 ‘Quantity’ 열: 주식 수량은 0보다 커야 합니다(‘-50’)")
    assert e.messages[3].startswith("6행 ‘Instrument Type’ 열: 알 수 없는 상품 유형입니다(‘Crypto’)")
    assert e.messages[4].startswith("7행 ‘Currency’ 열: 달러(USD)만 받습니다(‘KRW’)")
    assert e.messages[5].startswith("8행 ‘Put/Call’ 열: 옵션 행인데 Call인지 Put인지 알 수 없습니다")
    assert e.messages[6:8] == ["9행 ‘Security Name’ 열: 값이 비어 있습니다.", "9행 ‘Market Value USD’ 열: 값이 비어 있습니다."]
    e = _errors("Date,Name,CUSIP,Quantity,Value\n2026-06-30,Apple Inc,037833105,10,2000\n2026-09-30,Apple Inc,037833100,10,2100\n")
    assert e.messages == ["2행 ‘CUSIP’ 열: CUSIP의 검증 숫자가 맞지 않습니다(‘037833105’). 옮겨 적다 틀린 글자가 있는지 확인해 주십시오."]
    future = f"Date,Name,Ticker,Quantity,Value\n2026-06-30,Alpha Co,AAA,1,10\n{date.today().year + 1}-03-31,Alpha Co,AAA,1,10\n"
    assert "오늘보다 뒤의 날짜입니다" in str(_errors(future))


def test_one_date_only_says_plainly_what_is_missing():
    e = _errors(HEAD + "2026-09-30,Alpha Co,AAA,100,1200,Equity,\n2026-09-30,Beta Co,BBB,50,1800,Equity,\n")
    assert str(e) == ("기준일이 하나뿐입니다(2026-09-30). 회전율, 분기 비교, 신규 편입·전량 매도 같은 변화 지표는 기준일이 두 개 이상 있어야 잴 수 "
                      "있습니다. 직전 분기말 보유내역을 같은 파일에 함께 넣어 올려 주십시오.")


def test_caps_on_size_rows_and_dates(monkeypatch):
    big = HEAD + "2026-06-30,Alpha Co,AAA,100,1000,Equity,\n" * 52_000
    assert len(big) > custody.MAX_BYTES and "2MB를 넘습니다" in str(_errors(big))
    monkeypatch.setattr(custody, "MAX_ROWS", 3)
    assert "자료 행이 7개로 3행을 넘습니다" in str(_errors(TINY))
    monkeypatch.setattr(custody, "MAX_ROWS", 5_000)
    ends = [f"{y}-{md}" for y in range(2021, 2026) for md in ("03-31", "06-30", "09-30", "12-31")]
    assert custody.parse(HEAD + "".join(f"{d},Alpha Co,AAA,1,10,Equity,\n" for d in ends[:16])).periods == ends[:16]
    assert "기준일이 17개로 16개를 넘습니다" in str(_errors(HEAD + "".join(f"{d},Alpha Co,AAA,1,10,Equity,\n" for d in ends[:17])))


def test_files_that_are_not_a_holdings_csv():
    assert str(_errors(b"PK\x03\x04binary")) == "엑셀 파일(.xlsx, .xls)은 받지 않습니다. 엑셀에서 CSV로 저장한 뒤 올려 주십시오."
    assert str(_errors("")) == "빈 파일입니다."
    assert "머리글 행을 찾지 못했습니다" in str(_errors("hello,world\n1,2\n"))
    assert str(_errors("Date,Name,Ticker,Value\n2026-06-30,Alpha,AAA,10\n")) == "필요한 열이 없습니다: 수량(예: Quantity)."
    assert "종목코드 열이 없습니다" in str(_errors("Date,Name,Quantity,Value\n2026-06-30,Alpha,1,10\n"))
    assert "‘Shares’ 열과 ‘Quantity’ 열이 모두 수량(으)로 읽힙니다" in str(_errors("Date,Name,Ticker,Shares,Quantity,Value\n"))
    assert "머리글 아래에 자료 행이 없습니다" in str(_errors(HEAD))
    two = "Date,Account,Name,Ticker,Quantity,Value\n2026-06-30,계좌 A,Alpha,AAA,1,10\n2026-09-30,계좌 B,Alpha,AAA,1,10\n"
    assert "계좌가 2개 있습니다(계좌 A, 계좌 B). 한 파일에는 계좌 하나만" in str(_errors(two))
    assert "2026-06-30 기준일에 주식 행이 없습니다" in str(_errors(HEAD + "2026-06-30,USD Cash,,,5,Cash,\n2026-09-30,Alpha,AAA,1,10,Equity,\n"))


# ================================================================ 도구: 13F 를 읽던 계산을 그대로 지난다
def _tools(inv):
    return {t.name: t for t in inv.specs("investigator")}


def test_metrics_match_hand_computed_values_for_a_tiny_file():
    """주식 4,000 → 4,000. A 는 가격만(+200), B 는 가격 +600·절반 매도 −1,800, C 신규 +1,000."""
    inv = build(custody.parse(TINY, "tiny.csv"), THESIS)
    cik = inv.book.key
    out = inv.compare_quarters({"cik": cik, "period_old": "2026-06-30", "period_new": "2026-09-30"})
    assert out["equity_value_usd"] == {"old": 4000, "new": 4000} and out["equity_value_change_pct"] == 0
    assert out["n_equity_positions"] == {"old": 2, "new": 3}
    assert out["max_position"]["new"] == {"issuer": "Beta Co", "cusip": "BBB", "cusips": ["BBB"], "weight": 0.45}  # 1,800 ÷ 4,000
    assert out["top10_weight"] == {"old": 1.0, "new": 1.0}
    assert (out["price_effect_usd"], out["trade_effect_usd"]) == (800, -800)   # 200 + 600, −1,800 + 1,000
    assert out["net_flow_ratio"] == -0.2                                       # −800 ÷ 4,000
    assert out["quarterly_turnover"] == 0.25                                   # min(매수 1,000, 매도 1,800) ÷ 평균 4,000
    assert out["option_rows"] == 1 and out["option_value_share"] == 0.0476     # 200 ÷ (4,000 + 200). 현금 500 은 빠진다
    assert out["option_positions_new"] == [{"issuer": "Beta Co Call", "cusip": "BBB 270115C00040000", "put_call": "Call",
                                            "underlying_value_usd": 200, "shares_underlying": 2}]
    assert out["new_positions_top5"] == [{"issuer": "Gamma Co", "cusip": "CCC", "weight_new": 0.25}]
    assert out["turnover_ttm"] is None  # 이어지는 다섯 분기말이 없다


def test_sample_file_metrics_through_the_tool_layer():
    """예시 파일의 값: 파일을 만든 표에서 따로 계산한 수치(가격 × 수량을 더한 값)와 견준다."""
    inv = build(_sample(), THESIS, mandate=MANDATE)
    inv.submit_assumptions({"assumptions": _asm(), "thesis_bias_flags": []})
    tools = _tools(inv)
    found = tools["search_manager"].handler({"name": "시연용 가상 계좌"})
    cik = found["account"]["cik"]
    assert cik == inv.book.key and found["iapd_firms"] == [] and found["edgar_entities"] == []
    args = {"cik": cik, "period_old": "2026-06-30", "period_new": "2026-09-30"}
    cmp = tools["compare_quarters"].handler(args)
    assert cmp["equity_value_usd"] == {"old": 257_505_000, "new": 286_680_000}
    assert cmp["n_equity_positions"] == {"old": 33, "new": 31}
    assert cmp["max_position"]["new"]["issuer"] == "NVIDIA Corp" and cmp["max_position"]["new"]["weight"] == 0.2187  # 62,700,000 ÷ 286,680,000
    assert cmp["max_position"]["old"]["weight"] == 0.132 and cmp["top10_weight"] == {"old": 0.5199, "new": 0.5846}
    assert cmp["quarterly_turnover"] == 0.032            # min(매수 24,700,000, 매도 8,700,000) ÷ 평균 272,092,500
    assert cmp["option_rows"] == 1 and cmp["option_value_share"] == 0.005   # 1,450,000 ÷ 288,130,000
    assert cmp["exited_positions_count"] == 2 and cmp["new_positions_count"] == 0  # UnitedHealth, Adobe 전량 매도
    checks = {c["assumption_id"]: (c["value"], c["status"]) for c in tools["evaluate_assumptions"].handler(args)["checks"]}
    assert checks == {"A1": (31.0, "PASS"), "A2": (0.2187, "FAIL"), "A3": (1.0, "FAIL"), "A4": (None, "NOT_MEASURABLE")}
    rows = tools["trend"].handler({"cik": cik, "n_quarters": 4})["rows"]
    assert [(r["period"], r["n_equity_positions"], r["equity_value_usd"], r["max_position_weight"]) for r in rows] == [
        ("2026-03-31", 34, 244_304_000, 0.086), ("2026-06-30", 33, 257_505_000, 0.132), ("2026-09-30", 31, 286_680_000, 0.2187)]
    listed = tools["list_quarters"].handler({"cik": cik})
    assert [q["period"] for q in listed["quarters"]] == ["2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31"]
    assert listed["quarters"][0] == {"period": "2026-09-30", "file_rows": "105~137행", "rows": 33, "equity_rows": 31,
                                     "option_rows": 1, "other_rows": 1, "equity_value_usd": 286_680_000}
    detail = tools["position_detail"].handler({**args, "query": "nvidia"})
    assert (detail["shares_old"], detail["shares_new"], detail["trade_effect_usd"]) == (200000, 330000, 24_700_000)


def test_as_of_hides_later_dates():
    inv = build(_sample(), THESIS, as_of=date(2026, 7, 15))
    cik = inv.book.key
    assert [q["period"] for q in inv.list_quarters({"cik": cik})["quarters"]] == ["2026-06-30", "2026-03-31", "2025-12-31"]
    with pytest.raises(ToolInputError, match="2026-09-30 기준일의 계좌 보유내역이 올린 파일에 없습니다.*쓸 수 있는 기준일: 2025-12-31"):
        inv.compare_quarters({"cik": cik, "period_old": "2026-06-30", "period_new": "2026-09-30"})
    with pytest.raises(ToolInputError, match="이번 실행에서 도구가 돌려준 번호가 아닙니다"):
        _tools(inv)["list_quarters"].handler({"cik": 1112520})  # 다른 법인 번호(13F)는 이 점검에서 읽지 않는다
    assert inv.list_quarters({"cik": 1112520})["quarters"] == []


# ================================================================ 출처 표시와 근거의 행 번호
def test_evidence_says_which_file_and_rows_it_came_from():
    inv = build(_sample(), THESIS, mandate=MANDATE)
    inv.submit_assumptions({"assumptions": _asm(), "thesis_bias_flags": []})
    cik = inv.book.key
    args = {"cik": cik, "period_old": "2026-06-30", "period_new": "2026-09-30"}
    inv.search_manager({"name": "계좌"})
    inv.evaluate_assumptions(args)
    signals = inv.screen_signals(args)
    ev = {e["title"]: e for e in inv.store.all()}
    filing = ev["2026-09-30 기준 위탁 계좌 보유내역(올린 파일)"]
    d = filing["data"]
    assert (d["source"], d["source_kind"]) == ("위탁 계좌 자료(올린 파일)", "account_file")
    assert (d["file_name"], d["file_rows"], d["account"]) == ("sample_account_holdings.csv", "105~137행", "시연용 가상 계좌 A (미국 대형주)")
    assert (d["equity_rows"], d["option_rows"], d["other_rows"], d["other_value_usd"]) == (31, 1, 1, 2_600_000)
    assert d["notes"] == ["주식·옵션이 아닌 행 1개(현금 1행, 평가액 합계 2,600,000달러)는 주식 지표 계산에서 뺐습니다."]
    # 13F 공시에만 있는 항목(제출일, 접수 번호, 제출 기한, 표지 대조)은 없다
    assert not {"filing_date", "accession", "form", "deadline", "days_past_deadline", "reconciled", "report_type"} & set(d)
    assert filing["url"] is None and filing["synthetic"] is False and filing["type"] == "filing"
    top = filing["display"]["top_holdings"][0]
    assert (top["issuer"], top["ident"], top["cusip"], top["file_row"], top["file_rows"]) == ("NVIDIA Corp", "NVDA", "67066G104", 107, [107])
    line = SAMPLE.read_text(encoding="utf-8").splitlines()[top["file_row"] - 1]  # 그 행 번호가 실제 파일의 그 줄이다
    assert line.startswith("2026-09-30,") and ",NVIDIA Corp,NVDA,67066G104,330000,62700000," in line
    assert filing["display"]["options"][0]["file_row"] == 136 and filing["display"]["options"][0]["put_call"] == "Call"
    assert filing["display"]["other_rows"] == [{"name": "USD Cash", "type_label": "현금", "value_usd": 2_600_000, "file_row": 137}]
    assert "위탁 계좌 보유내역 기준일(올린 파일)" not in ev  # 기준일 목록 도구는 이 흐름에서 부르지 않았다
    target = ev["점검 대상 확인: 시연용 가상 계좌 A (미국 대형주)"]["data"]
    assert target["source_kind"] == "account_file" and target["account"]["file_name"] == "sample_account_holdings.csv"
    # 신호 제목과 안내 문구: 운용사 전체(13F) 기준이라고 하지 않는다
    titles = [s["title"] for s in signals["signals"]]
    assert titles == ["가이드라인 한도 초과(위탁 계좌 파일 기준): 단일 발행인 최대 비중 21.9% (한도 20.0%)",
                      "가이드라인과 다른 포지션(위탁 계좌 파일 기준): 옵션 포지션 1건 (가이드라인은 옵션 미사용)"]
    assert "올린 위탁 계좌 파일의 보유내역 기준" in signals["note"] and "firm_wide_scope" not in signals
    assert inv.focus["source_kind"] == "account_file" and inv.focus["name"] == "시연용 가상 계좌 A (미국 대형주)"
    for role in ("investigator", "redteam"):
        specs = {t.name: t for t in inv.specs(role)}
        assert "performance" not in specs and "performance_trend" not in specs
        for name in ("list_quarters", "compare_quarters", "trend", "position_detail"):
            assert "계좌" in specs[name].description and "13F를 비교" not in specs[name].description
        assert "cik" not in specs["form_adv"].schema["properties"] and "13F 포착 비율" not in specs["form_adv"].description
    prompt = agents.prompt_investigate(inv)
    assert "[데이터 출처] 위탁 계좌 자료(올린 파일) — 보유내역은 담당자가 올린 위탁 계좌 파일에서 읽는다." in prompt
    assert f"(CIK {cik})" in prompt  # 계좌 번호는 담당자가 고른 법인 번호의 자리에 실린다
    plain = Investigation(source=FixtureSource(FX), manager_query="Sample Value", thesis=THESIS)
    assert "[데이터 출처] 가상 데이터(개발용) — 개발용 가상 데이터\n" in agents.prompt_investigate(plain)  # 13F 점검의 요청은 그대로다


# ================================================================ 운용사 단위 자료: 고른 운용사가 있을 때만
def test_without_a_manager_firm_facts_are_absent_and_cannot_be_reported_as_kept():
    inv = build(_sample(), THESIS, mandate=MANDATE)
    inv.submit_assumptions({"assumptions": [*_asm(), {**_asm("adv_disclosures")[3], "id": "A5", "label": "징계 이력 없음"},
                                            {**_asm("filing_days_late")[3], "id": "A6", "label": "제출 지연 없음", "operator": "<=",
                                             "threshold": 0}], "thesis_bias_flags": []})
    tools = _tools(inv)
    cik = tools["search_manager"].handler({"name": "계좌"})["account"]["cik"]
    args = {"cik": cik, "period_old": "2026-06-30", "period_new": "2026-09-30"}
    # Form ADV·브로셔 도구는 Form ADV 가 없는 데이터 소스와 같은 '자료 없음' 모양을 돌려준다(번호를 주든 안 주든)
    plain = Investigation(source=_NoAdv(FX), manager_query="Sample Value", thesis=THESIS).form_adv({"crd": CRD})
    for call in ({}, {"crd": 123456}):
        adv = tools["form_adv"].handler(call)
        assert adv["source"] is None and adv["raum_total_usd"] is None and adv["note"].startswith("이 운용사의 Form ADV 자료를 찾지 못했다.")
        assert set(adv) == set(plain) and plain["source"] is None
        brochure = tools["adv_brochure"].handler(call)
        assert brochure["documents"] == [] and brochure["note"].startswith("이 운용사의 브로셔를 찾지 못했다(사유는 notes).")
        assert brochure["notes"] == ["담당자가 등록 운용사를 고르지 않아 운용사 단위 자료(Form ADV·브로셔·IAPD)가 없음"]
    with pytest.raises(ToolInputError, match="IAPD 등록 정보가 없습니다"):
        tools["adviser_profile"].handler({})
    out = tools["evaluate_assumptions"].handler(args)
    status = {c["assumption_id"]: c["status"] for c in out["checks"]}
    assert (status["A4"], status["A5"], status["A6"]) == ("NOT_MEASURABLE",) * 3
    assert {x["assumption_id"]: x["reason"].split()[0] for x in out["not_measurable"]} == {
        "A4": "담당자가", "A5": "담당자가", "A6": "13F"}
    signals = tools["screen_signals"].handler(args)["signals"]
    eid = signals[0]["evidence_ids"][0]
    brief = {"overall": {"recommendation": "REVIEW", "headline": "가이드라인 한도를 넘어 심층 점검 상정을 권고한다.", "summary": "요약이다."},
             "assumption_status": [{"assumption_id": a, "status": s, "summary": "설명이다.", "evidence_ids": [eid]} for a, s in
                                   (("A1", "HOLDS"), ("A2", "BROKEN"), ("A3", "BROKEN"), ("A4", "HOLDS"), ("A5", "UNVERIFIABLE"),
                                    ("A6", "HOLDS"))],
             "top_signals": [], "discarded": [], "changes_since_last": [], "ddq_questions": _questions()}
    with pytest.raises(ToolInputError, match=r"A4, A6: 이 점검의 자료로는 잴 수 없는 가정입니다.*'유지'\(HOLDS\)로 보고할 수 없습니다"):
        inv.submit_brief(brief)
    assert inv.brief is None


class _NoAdv(FixtureSource):
    """Form ADV 자료가 없는 데이터 소스(견줄 기준)."""

    def get_adv_part1(self, crd, as_of=None):
        return None

    def adv_history(self, crd, dates=None, as_of=None):
        return []


def test_with_a_picked_manager_firm_facts_come_from_the_firm_source():
    inv = build(_sample(), THESIS, manager="Sample Value Partners", manager_crd=CRD, firm=FixtureSource(FX), mandate=MANDATE)
    assert inv.manager_hint == {"cik": inv.book.key, "crd": CRD, "name": "시연용 가상 계좌 A (미국 대형주)"}
    inv.submit_assumptions({"assumptions": [*_asm(), {**_asm("adv_disclosures")[3], "id": "A5", "label": "징계 이력 없음",
                                                      "operator": "==", "threshold": 0}], "thesis_bias_flags": []})
    tools = _tools(inv)
    found = tools["search_manager"].handler({"name": "Sample Value Partners"})
    assert found["iapd_firms"] == [{"crd": CRD, "name": found["iapd_firms"][0]["name"], "picked": True}] and found["iapd_firms"][0]["name"]
    adv = tools["form_adv"].handler({"crd": CRD})
    assert adv["source"] and adv["raum_total_usd"] and adv["coverage_13f"] is None  # 13F 포착 비율은 계좌 보유액으로 재지 않는다
    assert adv["note"].startswith("운용사 전체 기준 자료이며 이 위탁 계좌만의 값이 아니다.") and "coverage_13f.ratio" not in adv["note"]
    args = {"cik": inv.book.key, "period_old": "2026-06-30", "period_new": "2026-09-30", "crd": CRD}
    checks = {c["assumption_id"]: c for c in tools["evaluate_assumptions"].handler(args)["checks"]}
    assert checks["A5"]["status"] in ("PASS", "FAIL") and checks["A5"]["value"] is not None
    assert tools["adviser_profile"].handler({"crd": CRD})["crd"] == CRD
    with pytest.raises(ToolInputError, match="이번 실행에서 도구가 돌려준 번호가 아닙니다"):
        tools["form_adv"].handler({"crd": 123456})  # 고르지 않은 운용사는 조회하지 못한다
    with pytest.raises(TypeError):
        AccountInvestigation(source=FixtureSource(FX), manager_query="x", thesis=THESIS)


# ================================================================ 실행 기록: 사본, 해시 체인, 다시 쓰지 않음
def _investigate(s, prompt):
    assert "[데이터 출처] 위탁 계좌 자료(올린 파일)" in prompt
    s.say("조사 계획: 단일 종목 한도와 옵션 미사용 가정의 반증 조건부터 확인한다.")
    cik = s.call("search_manager", {"name": "시연용 가상 계좌"})["account"]["cik"]
    args = {"cik": cik, "period_old": "2026-06-30", "period_new": "2026-09-30"}
    s.call("evaluate_assumptions", args)
    signals = s.call("screen_signals", args)["signals"]
    js = [{"signal_id": x["id"], "assumption_ids": [] if i == len(signals) - 1 else ["A1"],
           "label": "IRRELEVANT" if i == len(signals) - 1 else "CONTRADICTS", "magnitude": 0.5, "confidence": 0.6,
           "rationale": "사유", "evidence_ids": x["evidence_ids"]} for i, x in enumerate(signals)]
    s.call("submit_assessment", {"judgments": js, "investigation_summary": "요약"})
    s.signals = signals


def _write_brief(s, prompt):
    sig, last = s.signals[0], s.signals[-1]
    eid = sig["evidence_ids"][0]
    s.call("submit_brief", {
        "overall": {"recommendation": "REVIEW", "headline": "단일 종목 한도를 넘어 심층 점검 상정을 권고한다.", "summary": "요약이다."},
        "assumption_status": [{"assumption_id": a, "status": st, "summary": "설명이다.", "evidence_ids": [eid]}
                              for a, st in (("A1", "HOLDS"), ("A2", "BROKEN"), ("A3", "BROKEN"), ("A4", "UNVERIFIABLE"))],
        "top_signals": [_top(sig)], "discarded": [{"signal_id": last["id"], "reason": "선정 논리와 무관하다."}],
        "changes_since_last": [], "ddq_questions": _questions()})


def _run(tmp_path, monkeypatch, *extra):
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "confirmed.json"
    path.write_text(json.dumps(_asm(), ensure_ascii=False), encoding="utf-8")
    backend = ScriptedBackend({"investigator": [_investigate, _write_brief], "redteam": [_redteam]})
    result = run.main(["--holdings-file", str(SAMPLE), "--thesis", THESIS, "--assumptions-file", str(path),
                       "--mandate", json.dumps(MANDATE), "--out", str(tmp_path / "runs"), *extra], backend=backend)
    saved = json.loads((tmp_path / "runs" / f"{result['run_id']}.json").read_text(encoding="utf-8"))
    return result, saved


def test_run_stores_the_file_with_the_run_and_the_hash_chain_covers_it(tmp_path, monkeypatch):
    result, saved = _run(tmp_path, monkeypatch)
    assert result["status"] == "completed", result["error"]
    r, events = saved["result"], saved["events"]
    assert r["source"] == {"name": "위탁 계좌 자료(올린 파일)", "synthetic": False, "kind": "account_file"}
    assert r["input"]["mode"] == "manager" and r["input"]["manager"] == "시연용 가상 계좌 A (미국 대형주)"
    stored = r["input"]["holdings_file"]
    assert stored["name"] == SAMPLE.name and stored["rows"] == 136 == len(stored["table"]["rows"]) and stored["sample"] is True
    # 실행 기록 맨 앞에 무엇을 읽었는지가 남고, 그 기록은 해시 체인 안에 있다
    first = events[0]
    assert (first["agent"], first["kind"]) == ("harness", "holdings_file_loaded")
    assert first["file_sha256"] == stored["sha256"] and first["table_sha256"] == stored["table_sha256"]
    assert first["text"] == "올린 위탁 계좌 보유내역 파일(sample_account_holdings.csv)을 읽었다: 기준일 4개, 136행."
    assert run.verify_integrity(events, r["integrity"]) is True and custody.verify_stored(r, events) is True
    # 사본의 행을 고치면 드러난다. 기록까지 고치면 해시 체인이 맞지 않는다
    tampered = json.loads(json.dumps(r))
    row = next(x for x in tampered["input"]["holdings_file"]["table"]["rows"] if x[2] == "NVIDIA Corp" and x[1] == "2026-09-30")
    row[6] = 50_000_000.0
    assert custody.verify_stored(tampered, events) is False
    tampered["input"]["holdings_file"]["table_sha256"] = custody.table_hash(tampered["input"]["holdings_file"]["table"]["rows"])
    assert custody.verify_stored(tampered, events) is False
    forged = [{**events[0], "table_sha256": tampered["input"]["holdings_file"]["table_sha256"]}, *events[1:]]
    assert custody.verify_stored(tampered, forged) is True and run.verify_integrity(forged, r["integrity"]) is False
    assert custody.verify_stored({"input": {}}, events) is None  # 13F 점검에는 해당 없음
    # 사본만으로 같은 점검 자료를 다시 만든다(같은 수치)
    again = build(custody.AccountFile.from_stored(stored), THESIS, mandate=MANDATE)
    assert again.book.key == r["focus"]["cik"] and again.book.summary()["periods"] == stored["periods"]
    cmp = again.compare_quarters({"cik": again.book.key, "period_old": "2026-06-30", "period_new": "2026-09-30"})
    recorded = next(e for e in r["evidence"] if e["type"] == "compare")["data"]
    assert {k: cmp[k] for k in ("equity_value_usd", "quarterly_turnover", "max_position", "option_rows")} == \
        {k: recorded[k] for k in ("equity_value_usd", "quarterly_turnover", "max_position", "option_rows")}
    # 올린 파일로 한 점검은 다시 쓰지 않고(같은 입력으로 다시 돌려도 새로 실행), 지난 점검으로도 잡히지 않는다
    assert r["grounding"]["pass"] is True and reuse.summarize(saved)["reusable"] is False
    second, _ = _run(tmp_path, monkeypatch)
    assert second["run_id"] != result["run_id"] and not second.get("reused") and second["previous_review"] is None
    statuses = {s["assumption_id"]: s["status"] for s in r["brief"]["assumption_status"]}
    assert statuses["A4"] == "UNVERIFIABLE" and r["checks"][3]["status"] == "NOT_MEASURABLE"


def test_cli_rejects_a_bad_file_before_any_model_call(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    bad = tmp_path / "one.csv"
    bad.write_text(HEAD + "2026-09-30,Alpha Co,AAA,100,1200,Equity,\n", encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        run.main(["--holdings-file", str(bad), "--thesis", THESIS, "--out", str(tmp_path / "runs")], backend=object())
    assert e.value.code == 2 and "계좌 보유내역 파일을 쓸 수 없습니다: 기준일이 하나뿐입니다(2026-09-30)" in capsys.readouterr().err
    assert not (tmp_path / "runs").exists()
