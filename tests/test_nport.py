"""Form N-PORT: 공시 읽기(실제 공시를 줄인 표본), 정정·as_of, 자금 유출입 계산, 수익률, 보유 종목, 투자설명서 전략 문단."""

import json
from pathlib import Path

import httpx
import pytest

from diligent import analytics, nport
from diligent.sec_client import SecAccessError, SecClient
from diligent.sources import FixtureSource

FX = Path(__file__).parent / "fixtures"
NP = FX / "nport"


def _filing(series="S000011202", acc="0001193125-26-373257", form="NPORT-P", accepted="2026-08-28T12:21:33-04:00", cik=29440):
    return nport.NportFiling(series_id=series, cik=cik, form=form, accession=acc, filing_date=accepted[:10], accepted=accepted)


# ---------------------------------------------------------------- 실제 공시 표본 읽기
def test_parse_report_dodge_stock_fund_sample():
    rep = nport.parse_report((NP / "dodge_stock_S000011202_2026-06-30.xml").read_text(), _filing())
    assert (rep.series_id, rep.series_name, rep.registrant_name) == ("S000011202", "Dodge & Cox Stock Fund", "Dodge & Cox Funds")
    assert (rep.period_end, rep.fiscal_year_end, rep.is_final) == ("2026-06-30", "2026-12-31", False)
    assert rep.months == ["2026-04", "2026-05", "2026-06"]  # Item B.5·B.6 의 1번째 달이 가장 이른 달
    assert rep.net_assets_usd == pytest.approx(118_347_666_862.47)
    assert rep.flows[2] == {"sales_usd": pytest.approx(1_577_532_552.48), "reinvestment_usd": pytest.approx(368_815_192.42),
                            "redemption_usd": pytest.approx(2_651_766_301.77)}
    assert rep.returns == {"C000030875": [0.0534, 0.0, 0.002], "C000235734": [0.0534, 0.0, 0.0023]}  # 백분율 → 소수
    assert rep.class_ids == ["C000030875", "C000235734"] and rep.notes == []


def test_month_order_and_quarter_compounding_match_the_index_in_march_2020():
    """IVV(S&P 500 ETF) 2020-03-31 공시: 1·2·3번째 달 = 1·2·3월(−0.04%, −8.23%, −12.35%), 분기 복리 −19.60%."""
    f = _filing("S000004310", "0001752724-20-112027", accepted="2020-05-29T21:12:50-04:00", cik=1100663)
    rep = nport.parse_report((NP / "ivv_S000004310_2020-03-31.xml").read_text(), f)
    assert rep.returns["C000012040"] == [-0.0004, -0.0823, -0.1235]
    series = nport.FundSeries("S000004310", "iShares Core S&P 500 ETF", 1100663, "iSHARES TRUST",
                              classes=(nport.FundClass("C000012040", "iShares Core S&P 500 ETF", "IVV"),))
    r = nport.compose_returns(series, [f], lambda _: rep, quarters=1)
    assert [(m["month"], m["return"], m["accession"]) for m in r.monthly] == [
        ("2020-01", -0.0004, f.accession), ("2020-02", -0.0823, f.accession), ("2020-03", -0.1235, f.accession)]
    assert r.quarterly[0]["quarter_end"] == "2020-03-31" and r.quarterly[0]["ticker"] == "IVV"
    assert r.quarterly[0]["return"] == pytest.approx(0.9996 * 0.9177 * 0.8765 - 1) == pytest.approx(-0.19596, abs=1e-5)
    assert r.class_rows("IVV", quarterly=True) == r.quarterly
    # 같은 공시에 3월 판매·환매가 모두 0으로 적혀 있어도 고쳐 쓰지 않는다
    assert rep.flows[2] == {"sales_usd": 0.0, "reinvestment_usd": 0.0, "redemption_usd": 0.0}


def test_parse_holdings_keys_share_types_and_missing_cusips():
    rows = nport.parse_holdings((NP / "dodge_stock_S000011202_2026-06-30.xml").read_text())
    by = {p.issuer: p for p in rows}
    adobe = by["Adobe, Inc."]
    assert (adobe.cusip, adobe.id_basis, adobe.share_type, adobe.asset_category, adobe.isin) == ("00724F101", "cusip", "SH", "EC", "US00724F1012")
    assert adobe.value_usd == pytest.approx(480_607_884.0) and adobe.shares == 2_344_200 and adobe.pct_of_net_assets == pytest.approx(0.4060983176)
    tsmc = by["Taiwan Semiconductor Manufacturing Co., Ltd."]
    assert tsmc.cusip.startswith("~") and tsmc.id_basis == "isin" and tsmc.isin == "TW0002330008" and tsmc.share_type == "SH"
    mmf = next(p for p in rows if p.asset_category == "STIV")
    assert mmf.share_type == "NS" and mmf.cusip.startswith("~")  # 단기 운용 수단은 주식 집계에 넣지 않는다
    repo = next(p for p in rows if p.asset_category == "RA")
    assert (repo.share_type, repo.units, repo.id_basis) == ("PRN", "PA", "other")
    assert set(analytics.equity_book(rows)) == {p.cusip for p in rows if p.asset_category == "EC"}
    # 대체 키는 원문이 같으면 늘 같다(분기 사이 같은 종목을 맞출 수 있음)
    assert nport.security_key("", "TW0002330008") == (tsmc.cusip, "isin")
    assert nport.security_key("", "BMG3223R1088") == ("G3223R108", "isin_cusip")  # 역외 발행인 ISIN 안의 CINS
    assert nport.security_key("N/A", "US0378331005") == ("037833100", "isin_cusip")
    assert nport.security_key("000000000", "", "", "CASH", "USD")[1] == "name"


def test_holdings_from_report_and_compare_with_13f_analytics():
    src = FixtureSource(FX / "dev_manager")
    series, _ = src.resolve_fund_series("S000999001")
    filings = src.list_nport_filings(series.series_id)
    old = nport.compose_holdings(series, filings, src.get_nport_report, src.get_nport_positions, "2026-03-31")
    new = nport.compose_holdings(series, filings, src.get_nport_report, src.get_nport_positions)  # 가장 최근
    assert (new.filing.period, new.filing.form, old.filing.form) == ("2026-06-30", "NPORT-P", "NPORT-P/A")  # 정정 공시를 쓴다
    assert [p.cusip for p in new.positions][:2] == ["FX0001109", "FX0002107"] and all(isinstance(p, nport.FundPosition) for p in new.positions)
    assert any("CUSIP 이 없는 행 3개" in n for n in new.notes) and new.reconcile_note.startswith("보유 종목 평가액 합계")
    c = analytics.compare(old, new)
    assert c["identity_residual_usd"] == pytest.approx(0, abs=1)
    assert c["metrics_new"]["n_equity_positions"] == 3  # 보통주 2 + 해외 보통주 1(대체 키), 단기 운용 수단·환매조건부채권 제외
    row = next(r for r in c["_rows"] if r["cusip"] == "FX0002107")
    assert row["trade_effect_usd"] < 0  # 주식 수 950,000 → 800,000
    with pytest.raises(nport.NportInputError, match="2024-12-31 기준 NPORT-P 공시가 없습니다"):
        nport.compose_holdings(series, filings, src.get_nport_report, src.get_nport_positions, "2024-12-31")


def test_parse_filing_feed_keeps_amendments_and_acceptance_time():
    fs = nport.parse_filing_feed((NP / "feed_S000004310.xml").read_bytes(), "S000004310")
    assert [f.form for f in fs][:2] == ["NPORT-P", "NPORT-P/A"]
    amend = fs[1]
    assert (amend.accession, amend.accepted_date, amend.cik) == ("0002071691-26-015790", "2026-07-13", 1100663)
    assert amend.url == "https://www.sec.gov/Archives/edgar/data/1100663/000207169126015790/primary_doc.xml"
    late = next(f for f in fs if f.accession == "0001752724-25-210389")
    assert late.filing_date == "2025-08-28" and late.accepted.startswith("2025-08-28T10:45")


# ---------------------------------------------------------------- 펀드 찾기
def _catalog():
    import csv

    rows = list(csv.DictReader((NP / "series_class_sample.csv").read_text().splitlines()))
    return nport.series_from_rows(rows)


def test_series_search_by_brand_ticker_and_resolve():
    cat = _catalog()
    akre = nport.match_series(cat, "Akre Capital Management, LLC")  # 흔한 말(capital, management, llc)은 빼고 찾는다
    assert [s.series_id for s in akre] == ["S000089351", "S000026760"]
    assert [c.ticker for c in akre[1].classes] == ["AKREX", "AKRIX", "AKRSX"] and akre[1].registrant_cik == 811030
    # 검색어에 가까운 이름(군말이 적은 이름)이 먼저다
    assert [s.name for s in nport.match_series(cat, "Dodge & Cox")] == ["Dodge & Cox Stock Fund", "Dodge & Cox International Stock Fund"]
    assert [s.series_id for s in nport.match_series(cat, "dodgx")] == ["S000011202"]
    # 'Akre' 는 ETF 의 티커(AKRE)이자 브랜드 이름: 티커가 같은 후보를 먼저 두고 이름으로 찾은 옛 펀드도 함께 보인다
    assert [s.series_id for s in nport.match_series(cat, "Akre")] == ["S000089351", "S000026760"]
    s, c = nport.resolve("AKRE", cat)
    assert (s.name, c.class_id) == ("Akre Focus ETF", "C000255872")
    assert nport.resolve("S000004310", cat)[0].name == "iShares Core S&P 500 ETF"
    with pytest.raises(nport.NportInputError, match="펀드 시리즈가 2개"):
        nport.resolve("811030", cat)  # 시리즈가 여럿인 등록 법인 CIK 는 고르게 한다
    with pytest.raises(nport.NportInputError, match="찾지 못했습니다"):
        nport.resolve("S999999999", cat)


# ---------------------------------------------------------------- 자금 유출입
def test_flows_arithmetic_amendment_and_calendar_quarters_on_fixture():
    src = FixtureSource(FX / "dev_manager")
    s, _ = src.resolve_fund_series("SVPFX")
    ff = nport.compose_flows(s, src.list_nport_filings(s.series_id), src.get_nport_report, quarters=4)
    rows = {q["period_end"]: q for q in ff.quarters}
    assert list(rows) == ["2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30"]
    q4 = rows["2025-12-31"]
    assert (q4["sales_usd"], q4["reinvestment_usd"], q4["redemption_usd"]) == (57_000_000, 40_000_000, 138_000_000)
    assert q4["net_flow_usd"] == 57_000_000 + 40_000_000 - 138_000_000 and q4["net_flow_ex_reinvestment_usd"] == -81_000_000
    assert q4["net_flow_ratio"] == round(-41_000_000 / 1_420_000_000, 4) == -0.0289
    assert any("재투자" in n for n in q4["notes"])
    q1 = rows["2026-03-31"]  # 같은 기준일의 정정(NPORT-P/A)이 원본을 대체
    assert (q1["form"], q1["net_flow_usd"], q1["net_flow_ratio"]) == ("NPORT-P/A", -120_000_000, round(-120 / 1400, 4))
    assert ff.replaced == [{"accession": "0009990002-26-000004", "form": "NPORT-P", "period_end": "2026-03-31",
                            "reason": "같은 기준일의 더 늦은 공시(0009990002-26-000005)가 대체"}]
    assert rows["2026-06-30"]["net_flow_ratio"] == round(-155 / 1300, 4) == -0.1192
    assert [c["quarter_end"] for c in ff.calendar_quarters] == list(rows)  # 12월 결산: 달력 분기와 같다
    assert all(c["same_as_fund_quarter"] for c in ff.calendar_quarters)
    assert [c["net_flow_ratio"] for c in ff.calendar_quarters] == [q["net_flow_ratio"] for q in ff.quarters]
    assert len(ff.months) == 15 and ff.months[-1]["month"] == "2026-06" and ff.months[-1]["net_flow_usd"] == -59_000_000
    assert nport.flow_ratio_for(nport.flows_facts(ff)[0], "2026-06-30") == -0.1192


def test_flows_as_of_uses_only_filings_accepted_by_then():
    src = FixtureSource(FX / "dev_manager")
    s, _ = src.resolve_fund_series("S000999001")
    ff = nport.compose_flows(s, src.list_nport_filings(s.series_id, "2026-06-01"), src.get_nport_report, as_of="2026-06-01", quarters=2)
    assert [(q["period_end"], q["form"], q["net_flow_usd"]) for q in ff.quarters] == [
        ("2025-12-31", "NPORT-P", -41_000_000), ("2026-03-31", "NPORT-P", -117_000_000)]  # 6/15 정정과 8/27 공시는 아직 없다
    early = nport.compose_flows(s, src.list_nport_filings(s.series_id), src.get_nport_report, as_of="2025-08-01")
    assert early.quarters == [] and early.notes == ["기준 시점까지 접수된 NPORT-P 공시가 없음"]


def _records(periods, series="S000000001", name="Sample July FY Fund", first_acc=1, flows=None, na=None):
    """회계 분기 말(periods)마다 공시 하나인 가상 시리즈."""
    filings, reports = [], {}
    for k, p in enumerate(periods):
        acc = f"0000000001-26-{first_acc + k:06d}"
        y, m = int(p[:4]), int(p[5:7]) + 2
        accepted = f"{y + (m > 12)}-{(m - 1) % 12 + 1:02d}-28T12:00:00-04:00"
        filings.append({"series_id": series, "cik": 1, "form": "NPORT-P", "accession": acc, "filing_date": accepted[:10], "accepted": accepted})
        reports[acc] = {"period_end": p, "net_assets_usd": (na or {}).get(p, 1_000_000_000),
                        "flows": (flows or {}).get(p, [[10_000_000, 0, 20_000_000]] * 3), "returns": {"C1": [0.01, 0.02, -0.01]}}
    return {"series": [{"series_id": series, "name": name, "registrant_cik": 1, "registrant_name": "TRUST",
                        "classes": [{"class_id": "C1", "name": "A", "ticker": "TICK"}]}], "filings": filings, "reports": reports}


def test_july_fiscal_year_fund_is_regrouped_into_calendar_quarters_with_dated_denominator():
    rec = nport.RecordsNport(_records(["2025-10-31", "2026-01-31", "2026-04-30", "2026-07-31"],
                                      na={"2025-10-31": 1_200_000_000, "2026-01-31": 1_100_000_000}), base_url="x")
    s = rec.catalog["S000000001"]
    ff = nport.compose_flows(s, rec.filings(s.series_id), rec.report, quarters=3)
    assert [q["period_end"] for q in ff.quarters] == ["2026-01-31", "2026-04-30", "2026-07-31"]
    assert ff.quarters[0]["prior_net_assets_usd"] == 1_200_000_000 and ff.quarters[0]["net_flow_ratio"] == round(-30 / 1200, 4)
    cal = {c["quarter_end"]: c for c in ff.calendar_quarters}
    assert list(cal) == ["2025-12-31", "2026-03-31", "2026-06-30"]
    jun = cal["2026-06-30"]  # 4·5·6월: 4월은 4월 말 공시, 5·6월은 7월 말 공시의 값
    assert jun["months"] == ["2026-04", "2026-05", "2026-06"] and jun["net_flow_usd"] == -30_000_000
    assert (jun["ratio_base_date"], jun["ratio_base_usd"], jun["same_as_fund_quarter"]) == ("2026-01-31", 1_100_000_000, False)
    assert jun["net_flow_ratio"] == round(-30 / 1100, 4) and "분기 시작보다 2개월 앞섬" in jun["notes"][0]
    assert any("calendar_quarters" in n for n in ff.notes)


def test_series_chain_and_conversion_month_flag_and_overlap_rejected():
    old = _records(["2025-04-30", "2025-07-31"], series="S000000001", name="Fund", first_acc=1, na={"2025-07-31": 12_000_000_000})
    new = _records(["2025-10-31", "2026-01-31"], series="S000000002", name="Fund ETF", first_acc=10,
                   flows={"2025-10-31": [[10_000_000, 0, 20_000_000], [10_000_000, 0, 20_000_000], [4_800_000_000, 0, 5_300_000_000]]})
    rec = nport.RecordsNport({k: old[k] + new[k] for k in ("series", "filings")} | {"reports": old["reports"] | new["reports"]}, base_url="x")
    chain = [rec.catalog["S000000001"], rec.catalog["S000000002"]]
    filings = rec.filings("S000000001") + rec.filings("S000000002")
    ff = nport.compose_flows(chain, filings, rec.report, quarters=3)
    first_etf = next(q for q in ff.quarters if q["period_end"] == "2025-10-31")
    assert first_etf["series_id"] == "S000000002" and first_etf["prior_net_assets_usd"] == 12_000_000_000
    assert any("이전 시리즈(S000000001)" in n for n in first_etf["notes"])
    assert any("25% 이상인 달(2025-10)" in n for n in first_etf["notes"])  # 전환 달의 대규모 판매·환매
    assert ff.series.series_id == "S000000002" and [s.series_id for s in ff.series_chain] == ["S000000001", "S000000002"]
    data, display = nport.flows_facts(ff)
    assert data["series_chain"] and data["quarters"][0]["series_id"] and set(display) == {"months", "filings", "replaced"}
    # 같은 보고 기준일을 두 시리즈가 보고하면(서로 다른 펀드) 이어 붙이지 않는다
    other = _records(["2026-01-31"], series="S000000003", name="Other", first_acc=50)
    rec2 = nport.RecordsNport({"series": new["series"] + other["series"], "filings": new["filings"] + other["filings"],
                               "reports": new["reports"] | other["reports"]}, base_url="x")
    with pytest.raises(nport.NportInputError, match="같은 보고 기준일"):
        nport.compose_flows([rec2.catalog["S000000002"], rec2.catalog["S000000003"]],
                            rec2.filings("S000000002") + rec2.filings("S000000003"), rec2.report)


def test_late_amendment_of_an_old_period_does_not_crowd_out_recent_periods():
    data = _records(["2025-06-30", "2025-09-30", "2025-12-31", "2026-03-31"])
    old_acc = data["filings"][0]["accession"]
    data["filings"].append({"series_id": "S000000001", "cik": 1, "form": "NPORT-P/A", "accession": "0000000001-26-000099",
                            "filing_date": "2026-07-01", "accepted": "2026-07-01T09:00:00-04:00"})  # 2025-06-30 분기를 1년 뒤 정정
    data["reports"]["0000000001-26-000099"] = {**data["reports"][old_acc], "net_assets_usd": 999_000_000}
    rec = nport.RecordsNport(data, base_url="x")
    reps, replaced = nport.pick_reports(rec.filings("S000000001"), rec.report, periods=2)
    assert [r.period_end for r in reps] == ["2026-03-31", "2025-12-31"]
    reps, replaced = nport.pick_reports(rec.filings("S000000001"), rec.report, periods=4)
    assert reps[-1].filing.form == "NPORT-P/A" and reps[-1].net_assets_usd == 999_000_000
    assert replaced and replaced[0]["accession"] == old_acc


def test_returns_compounding_on_fixture_and_class_rows():
    src = FixtureSource(FX / "dev_manager")
    s, _ = src.resolve_fund_series("S000999001")
    r = nport.compose_returns(s, src.list_nport_filings(s.series_id), src.get_nport_report, quarters=8)
    q = {x["quarter_end"]: x for x in r.class_rows("SVPFX", quarterly=True)}
    assert q["2026-06-30"]["return"] == pytest.approx(1.0412 * 1.0123 * 0.9913 - 1, abs=1e-8)
    assert q["2026-03-31"]["accessions"] == ["0009990002-26-000005"]  # 정정 공시의 값
    assert [c["ticker"] for c in r.classes] == ["SVPFX", "SVPIX"] and len(r.class_rows("SVPIX")) == 15
    assert r.class_rows("SVPFX")[0]["month"] == "2025-04" and r.class_rows("SVPFX")[-1]["source_url"].endswith("0009990002-26-000007")
    asof = nport.compose_returns(s, src.list_nport_filings(s.series_id, "2026-03-01"), src.get_nport_report, as_of="2026-03-01")
    assert max(m["month"] for m in asof.monthly) == "2025-12"


# ---------------------------------------------------------------- 투자설명서의 투자 목적·전략
def test_strategy_sections_from_trimmed_summary_prospectus_lines():
    akre = json.loads((NP / "strategy_akre_etf_497k_2025-10-16.json").read_text())
    got = nport.parse_strategy(akre["lines"], akre["series_name"])
    assert got["investment_objective"] == "The Akre Focus ETF (the “Fund”) seeks to achieve long-term capital appreciation."
    assert got["principal_strategies"].startswith("The Fund is an actively-managed exchange-traded fund (“ETF”)")
    assert "John H. Neff" in got["portfolio_managers"] and "since 2014" in got["portfolio_managers"]
    assert got["portfolio_turnover_pct"] == 6.0
    dodge = json.loads((NP / "strategy_dodge_stock_497k_2026-04-30.json").read_text())
    got = nport.parse_strategy(dodge["lines"], dodge["series_name"])
    assert got["investment_objective"].startswith("The Fund seeks long-term growth of principal and income.")
    assert "David C. Hoeft" in got["portfolio_managers"] and "U.S. Equity Investment Committee" in got["portfolio_managers"]
    assert got["portfolio_turnover_pct"] == 20.0


def test_strategy_html_lines_and_compose_picks_latest_497k_before_as_of():
    html = ("<html><body><p>Example Fund</p><p><b>Investment Objective</b></p><p>The Fund seeks income.</p><div>2</div>"
            "<p>Portfolio Turnover</p><p>the Fund’s portfolio turnover rate was 12% of the average value of its portfolio.</p>"
            "<p>Principal Investment Strategies</p><p>The Fund buys bonds.</p><p>Principal Risks</p><p>Risky.</p>"
            "<p>Portfolio Managers</p><p>Jane Doe has managed the Fund since 2019.</p><p>Purchase and Sale of Fund Shares</p></body></html>")
    lines = nport.html_lines(html)
    assert "2" not in lines and lines[1] == "Investment Objective"  # 쪽 번호 줄은 버린다
    series = nport.FundSeries("S000000009", "Example Fund", 1, "TRUST")
    f_old = nport.NportFiling("S000000009", 1, "497K", "0000000001-25-000001", "2025-04-01", "2025-04-01T10:00:00-04:00")
    f_new = nport.NportFiling("S000000009", 1, "497K", "0000000001-26-000001", "2026-04-01", "2026-04-01T10:00:00-04:00")
    seen = []

    def load(f):
        seen.append(f.accession)
        return lines, f"https://example.test/{f.accession}", "2026-11-10T00:00:00+00:00"

    s = nport.compose_strategy(series, [f_old, f_new], load, as_of="2025-12-31")
    assert (s.accession, s.investment_objective, s.principal_strategies) == ("0000000001-25-000001", "The Fund seeks income.", "The Fund buys bonds.")
    assert (s.portfolio_managers, s.portfolio_turnover_pct, s.notes) == ("Jane Doe has managed the Fund since 2019.", 12.0, [])
    assert seen == ["0000000001-25-000001"]
    none = nport.compose_strategy(series, [f_new], load, as_of="2025-12-31")
    assert none.form is None and none.notes
    fx = FixtureSource(FX / "dev_manager")
    st = fx.get_fund_strategy(fx.resolve_fund_series("S000999001")[0])
    assert st.portfolio_turnover_pct == 18.0 and fx.get_fund_strategy(fx.resolve_fund_series("S000999001")[0], "2026-01-01").form is None


# ---------------------------------------------------------------- SecClient 범위 요청
def _range_client(tmp_path, blob: bytes, seen: list):
    def handler(request):
        seen.append(request.headers.get("range"))
        a, b = map(int, request.headers["range"].removeprefix("bytes=").split("-"))
        part = blob[a: b + 1]
        return httpx.Response(206, content=part, headers={"content-range": f"bytes {a}-{a + len(part) - 1}/{len(blob)}"})

    c = SecClient(user_agent="test", cache_dir=tmp_path / "cache", offline=False, min_interval=0)
    c._http = httpx.Client(transport=httpx.MockTransport(handler))
    return c


def test_get_range_caches_each_piece_and_checks_total_size(tmp_path):
    blob, seen = bytes(range(256)) * 10, []
    c = _range_client(tmp_path, blob, seen)
    got = c.get_range("https://example.test/big.zip", 10, 19, total=len(blob))
    assert (got.read(), got.from_cache, got.size) == (blob[10:20], False, 10)
    again = c.get_range("https://example.test/big.zip", 10, 19, total=len(blob))
    assert (again.read(), again.from_cache, len(seen)) == (blob[10:20], True, 1)
    with pytest.raises(SecAccessError, match="목록의 크기"):
        c.get_range("https://example.test/big.zip", 0, 9, total=len(blob) + 1)
    offline = SecClient(user_agent="test", cache_dir=tmp_path / "cache", offline=True)
    assert offline.get_range("https://example.test/big.zip", 10, 19, total=len(blob)).read() == blob[10:20]
    with pytest.raises(SecAccessError, match="오프라인"):
        offline.get_range("https://example.test/big.zip", 20, 29, total=len(blob))


# ---------------------------------------------------------------- 공시 목록 대신 받은 안내 페이지
HTML_PAGE = "<!DOCTYPE HTML><html><head><title>Company Information:</title></head><body>No matching</body></html>"


def _feed_client(tmp_path, pages: list[str], seen: list):
    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, text=pages[min(len(seen), len(pages)) - 1])

    c = SecClient(user_agent="test", cache_dir=tmp_path / "cache", offline=False, min_interval=0)
    c._http = httpx.Client(transport=httpx.MockTransport(handler))
    return c


def test_list_filings_refetches_html_page_instead_of_reading_it_as_no_filings(tmp_path):
    """SEC 가 목록 대신 HTML 안내 페이지를 주면(캐시에 남아 있어도) 한 번 다시 받는다. 2026-12-05 QQQ·ARKK 재점검이 '공시 없음'으로 멈춘 원인."""
    feed = (NP / "feed_S000004310.xml").read_text(encoding="utf-8", errors="replace")
    seen: list = []
    c = _feed_client(tmp_path, [HTML_PAGE, feed], seen)
    c.get(nport.SERIES_FILINGS.format(key="S000004310", form="NPORT-P", start=0))  # 안내 페이지가 캐시에 남는다
    fs = nport.list_filings(c, "S000004310", max_pages=1)
    assert fs and len(seen) == 2


def test_list_filings_raises_when_sec_keeps_sending_a_page_that_is_not_a_list(tmp_path):
    c = _feed_client(tmp_path, [HTML_PAGE], [])
    with pytest.raises(SecAccessError, match="공시 목록 대신"):
        nport.list_filings(c, "S000004310", max_pages=1)


# ---------------------------------------------------------------- 공시 폴더 목록(index.json)을 받지 못할 때
INDEX_PAGE = """<table class="tableFile" summary="Document Format Files">
<tr><th>Seq</th><th>Description</th><th>Document</th><th>Type</th><th>Size</th></tr>
<tr><td>1</td><td>497K</td><td><a href="/Archives/edgar/data/36405/000168386326000123/d123497k.htm">d123497k.htm</a></td><td>497K</td><td>48213</td></tr>
<tr><td>2</td><td></td><td><a href="/Archives/edgar/data/36405/000168386326000123/small.htm">small.htm</a></td><td>497K</td><td>1200</td></tr>
<tr><td>3</td><td></td><td><a href="/Archives/edgar/data/36405/000168386326000123/0001683863-26-000123.txt">0001683863-26-000123.txt</a></td><td></td><td>99999</td></tr>
</table>"""


def _index_client(tmp_path, index_status: int, seen: list):
    def handler(request):
        url = str(request.url)
        seen.append(url.rsplit("/", 1)[-1])
        if url.endswith("/index.json"):
            return httpx.Response(index_status, text="not found")
        if url.endswith("-index.htm"):
            return httpx.Response(200, text=INDEX_PAGE)
        return httpx.Response(404)

    c = SecClient(user_agent="test", cache_dir=tmp_path / "cache", offline=False, min_interval=0)
    c._http = httpx.Client(transport=httpx.MockTransport(handler))
    return c


@pytest.mark.parametrize("status", [404, 502])
def test_filing_documents_fall_back_to_the_index_page_when_index_json_fails(tmp_path, status):
    from diligent.nport import NportFiling, _filing_documents

    seen: list = []
    f = NportFiling("S000004310", 36405, "497K", "0001683863-26-000123", "2026-04-28")
    docs = _filing_documents(_index_client(tmp_path, status, seen), f)
    assert docs == [("d123497k.htm", 48213), ("small.htm", 1200)]  # 크기 큰 순, 전체 제출 원문(.txt)은 뺀다
    assert seen[-1] == "0001683863-26-000123-index.htm"
