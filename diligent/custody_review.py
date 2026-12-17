"""위탁 계좌 보유내역 파일로 하는 점검(운용사 점검의 한 갈래). tools.Investigation 을 그대로 쓰고 13F 에만 맞는 부분을 바꾼다.

같은 것: 종목 수, 단일 발행인 비중, 상위 10종목 비중, 회전율, 옵션 보유, 분기 비교, 가이드라인 견주기(analytics 의 같은 함수).
바꾸는 것:
- 보유내역의 출처와 근거: 13F 공시 대신 올린 파일의 기준일과 행 범위를 적는다(종목마다 파일의 행 번호).
- 13F 에만 있는 지표(제출 기한, 13F 포착 비율)와 보유 종목 기준 성과는 이 점검에서 재지 않는다(측정 불가).
- 신호 제목·도구 설명의 '운용사 전체 기준'을 '위탁 계좌 파일 기준'으로 적는다. 가이드라인 한도는 이 계좌에 바로 견준 값이다.
- 운용사 단위 자료(Form ADV·브로셔·IAPD)는 담당자가 등록 운용사를 함께 골랐을 때만 SEC 에서 읽는다. 고르지 않았으면 그 지표는
  측정 불가이고, 측정하지 못한 가정은 브리프에서 '유지'로 보고할 수 없다.
- 지난 점검과 견주지 않고(runs_dirs 를 비운다) 저장된 점검을 다시 쓰지 않는다: 올린 자료가 다른 실행에 보이지 않게 한다.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass

from . import brochure as _brochure
from . import custody, edgar
from .analytics import THRESHOLDS, filing_facts
from .tools import FORM_ADV_DESCRIPTION, MAX_TREND_QUARTERS, Investigation, ToolInputError, ToolSpec, _options, _top_holdings

SCOPE = "위탁 계좌 파일 기준"
ONLY_13F_METRICS = ("filing_days_late", "filing_lag_days", "coverage_13f_ratio")  # 13F 공시에만 있는 값
PERFORMANCE_METRICS = ("holdings_return_q", "sector_drift_q", "excess_return_q")  # 업종·벤치마크 자료가 필요하다(이 점검에서는 재지 않는다)
FIRM_METRICS = ("raum_change_pct", "adv_sma_borrowings", "adv_sma_derivatives", "adv_disclosures", "sec_registered",
                "key_person_departures", "fund_net_flow_ratio")  # 운용사 단위 자료(Form ADV·IAPD·브로셔·등록 펀드)
DROPPED_TOOLS = ("performance", "performance_trend")
NOT_MEASURED = {
    "13f": "13F 공시에만 있는 값이라 계좌 파일로는 잴 수 없음",
    "performance": "보유 종목 기준 성과는 계좌 파일 점검에서 재지 않음",
    "firm": "담당자가 등록 운용사를 고르지 않아 운용사 단위 자료(Form ADV·브로셔·IAPD)가 없음",
}
# 13F 공시에만 있는 항목: 계좌 보유내역 근거에서는 뺀다(제출·정정·표지 합계·금액 단위 점검)
_FILING_ONLY = ("filing_date", "form", "accession", "composition_label", "amendments", "original_filing_date", "deadline",
                "days_past_deadline", "deadline_status", "report_type", "other_managers_count", "confidential_omitted",
                "reconciled", "reconcile_note", "rows_parsed", "table_entry_total", "value_parsed_usd", "table_value_total_usd",
                "value_unit_note")
SCREEN_NOTE = ("후보 신호입니다. 각 신호가 어떤 가정을 지지/반박/무관한지 판정하고 필요하면 추가 조사하세요. 수치는 올린 위탁 계좌 파일의 "
               "보유내역 기준입니다(이 계좌 한 개의 값이고 운용사 전체 13F 수치와 다릅니다). 가이드라인 한도는 이 계좌 보유내역에 바로 견준 "
               "값입니다. 올린 파일이 수탁은행 원장과 같은지는 이 점검이 확인하지 않으므로, 한도를 넘는 값은 수탁은행 자료와 운용사 확인으로 "
               "확정합니다.")
CHECK_NOTE = ("보유내역 지표는 올린 위탁 계좌 파일의 값이다(이 계좌 한 개, 운용사 전체 13F 수치와 다르다). NOT_MEASURABLE 인 가정은 "
              "'유지'로 보고하지 않는다.")
ADV_NOTE = "운용사 전체 기준 자료이며 이 위탁 계좌만의 값이 아니다. 이 점검에서는 13F 를 읽지 않으므로 13F 포착 비율은 없다."
NO_FIRM_NOTE = ("담당자가 등록 운용사를 고르지 않은 점검이라 운용사 단위 자료(Form ADV·브로셔·IAPD)가 없다. 그 자료에 기대는 가정은 "
                "'공개 자료로 확인 불가'로 보고하고 운용사 추가 질의로 넘긴다.")
FIRM_TOOLS = ("form_adv", "adv_brochure", "adviser_profile")
DESCRIPTIONS = {
    "search_manager": "점검 대상을 확인한다. 올린 위탁 계좌 파일의 계좌(보유내역 도구의 cik 자리에 넣는 계좌 번호, 파일에 있는 기준일)와, "
                      "담당자가 등록 운용사를 함께 골랐으면 그 운용사의 IAPD 등록 번호(CRD)를 돌려준다.",
    "list_quarters": "계좌 번호(cik)의 보유내역 기준일 목록(분기말, 분석 기준 시점(as_of) 이전 기준일만): 기준일마다 올린 파일의 행 범위, "
                     "주식·옵션·그 밖의 행 수, 주식 평가액. 비교할 기준일을 고를 때 부른다. 올린 파일에는 제출 기한과 정정 공시가 없다.",
    "compare_quarters": "두 기준일의 계좌 보유내역을 비교한다. 돌려주는 것: 주식 보유액 변화의 주가 효과/매매 효과 분해, 순매매 비율, 분기 "
                        "회전율과 최근 4개 분기 회전율(turnover_ttm, 이어지는 다섯 분기말이 파일에 있을 때만), 상위 10종목 비중, 단일 발행인 "
                        "최대 비중, 신규·전량 매도 종목, 분할 보정, 종목코드 변경 의심. 모두 올린 파일의 이 계좌 한 개 기준이다(운용사 전체 "
                        "13F 수치와 다르다). 옵션 금액은 파일에 적힌 평가액이다.",
    "position_detail": "두 기준일 사이 특정 주식 종목(종목코드 또는 이름 일부)의 수량·가격·비중 변화와 주가/매매 효과(올린 계좌 파일 기준). "
                       "옵션 포지션은 조회되지 않는다(비교 결과의 옵션 포지션 목록을 본다).",
    "trend": "최근 n개 기준일(2~16, 분기말) 추이: 기준일별 주식 보유액, 주가 효과·매매 효과, 순매매 비율, 종목 수, 상위 10종목 비중, 단일 "
             "발행인 최대 비중, 분기 회전율, 최근 4개 분기 회전율, 옵션 건수. window 에는 구간 전체의 보유액 변화를 주가 효과와 순매매로 나눈 "
             "누적 합계가, holding_age 에는 지금 보유한 종목의 보유액 가중 보유 기간이 있다(파일에 있는 기준일 안에서 센다). 올린 파일의 이 "
             "계좌 한 개 기준이다. 일시적 현상인지 추세인지, 보유액 감소가 순매도 때문인지 주가 때문인지 판단할 때 부른다.",
    "form_adv": FORM_ADV_DESCRIPTION.split(" cik 를 주면")[0] + " 운용 규모가 안정적인가, 레버리지·파생상품을 쓰지 않는가, 징계 이력이 "
                "없는가, 핵심 인력·지배 구조가 유지되는가를 확인할 때 부른다. 운용사 전체 기준 자료이며 이 위탁 계좌만의 값이 아니다. 분석 기준 "
                "시점(as_of)이 있으면 그 뒤에 제출된 Part 1 문서는 쓰지 않는다.",
    "evaluate_assumptions": "확정된 가정 각각을 코드로 측정해 PASS/FAIL/NOT_MEASURABLE을 낸다. 보유내역 지표는 올린 계좌 파일의 period_new "
                            "기준일 값이다(최근 4개 분기 회전율과 보유 기간은 그 기준일로 끝나는 구간). Form ADV·IAPD 지표(규제 기준 운용자산 "
                            "변화, 별도 계좌 차입·파생상품, 징계·분쟁 공시)는 담당자가 등록 운용사를 골랐을 때 crd 를 넣어야 잴 수 있다. 13F "
                            "제출 기한, 13F 포착 비율, 보유 종목 기준 성과는 이 점검에서 측정 불가다.",
    "screen_signals": "공개 임계값 기반 후보 위험 신호 + 가정 기준 이탈 신호를 만든다(신호 ID S#). 수치는 올린 계좌 파일의 이 계좌 한 개 "
                      "기준이고, 위탁 가이드라인 한도는 이 계좌 보유내역에 바로 견준다.",
    "previous_review": "이 계좌의 지난 정기 점검 결과를 본다. 올린 파일로 한 점검은 다른 점검과 이어 두지 않으므로 지난 점검이 없다고 알려 준다.",
}
_TITLE_WORDS = (
    ("가이드라인 한도를 넘는 수준(운용사 전체 기준)", f"가이드라인 한도 초과({SCOPE})"),
    ("가이드라인 하한에 못 미치는 수준(운용사 전체 기준)", f"가이드라인 하한 미달({SCOPE})"),
    ("가이드라인 상한을 넘는 수준(운용사 전체 기준)", f"가이드라인 상한 초과({SCOPE})"),
    ("운용사 전체 기준", SCOPE),
    ("13F 주식 보유액", "계좌 주식 보유액"),
    ("기초자산 기준", "파일 평가액 기준"),
)


def account_title(title: str) -> str:
    """analytics.screen_flags 의 13F·운용사 전체 기준 제목을 위탁 계좌 파일 기준으로."""
    for old, new in _TITLE_WORDS:
        title = title.replace(old, new)
    return title


# 지표 이름·설명(analytics.METRIC_SPECS)과 경계값 안내(guardrails)의 13F·운용사 전체 표현 → 계좌 파일 표현. 화면과 내려받은 문서에
# 이 글이 그대로 나오므로, 계좌 파일로 잰 값에 '13F'·'운용사 전체'라는 말이 붙지 않게 한다
_METRIC_WORDS = (
    ("13F에 보고된 주식 현물 종목 수", "계좌 파일에 있는 주식 현물 종목 수"),
    ("13F에 보고된 옵션(Put/Call) 보유 포지션 수. 옵션 매도(발행) 포지션은 13F에 나오지 않는다.",
     "계좌 파일에 있는 옵션(Put/Call) 행 수. 매도(발행) 포지션도 파일에 있으면 센다."),
    ("13F 보고 금액 합계 가운데 옵션의 기초자산 금액이 차지하는 비중", "주식·옵션 평가액 합계 가운데 옵션 평가액이 차지하는 비중"),
    ("13F에 보이는 매매 규모이며", "분기말 보유내역으로 본 매매 규모이며"),
    ("13F 주식 보유액", "계좌 주식 보유액"),
    ("최근 3년(13개 분기말) 구간 안에서만", "파일에 있는 기준일(최대 13개 분기말) 안에서만"),
    ("운용사 전체 기준, 13(f) 증권만", "위탁 계좌 파일 기준(이 계좌 한 개의 주식·옵션 행)"),
    ("옵션 비중(기초자산 기준)", "옵션 비중(평가액 기준)"),
    ("(13F 지표는 분기 중 매매를 반영하지 못한 추정치) 이 정도 차이는 오차나 일시적 변동 안입니다.",
     "(올린 파일이 수탁은행 원장과 같은지 확인하지 않았습니다) 이 정도 차이는 일시적 변동 안입니다."),
    ("13F 지표는 분기 중 매매·배당·계좌 차이를 반영하지 못한 추정치라 이 정도 차이는 오차나 일시적 변동 안이다.",
     "올린 파일이 수탁은행 원장과 같은지 확인하지 않았으므로 이 정도 차이는 일시적 변동으로 본다."),
    ("위탁 계좌(수탁은행 보유내역)·펀드 자료로", "수탁은행 원장으로"),
)


def account_text(text):
    """13F 점검용으로 쓰인 지표 이름·설명·안내 문장을 계좌 파일 점검의 표현으로(글이 아니면 그대로)."""
    if not isinstance(text, str):
        return text
    for old, new in _METRIC_WORDS:
        text = text.replace(old, new)
    return text


def _why_not_measured(metric: str, has_firm: bool) -> str | None:
    if metric in ONLY_13F_METRICS:
        return NOT_MEASURED["13f"]
    if metric in PERFORMANCE_METRICS:
        return NOT_MEASURED["performance"]
    if metric in FIRM_METRICS and not has_firm:
        return NOT_MEASURED["firm"]
    return None


@dataclass
class AccountInvestigation(Investigation):
    """올린 위탁 계좌 보유내역 파일 하나의 점검. source 는 custody.CustodySource 여야 한다."""

    LAG_COMPANION_ON = False  # 13F 누적 순매매 보조 지표는 운용사 점검에만 쓴다(여기서는 계좌 자료를 본다)
    data_scope: str = custody.SOURCE_KIND

    def __post_init__(self):
        super().__post_init__()
        if not isinstance(self.source, custody.CustodySource):
            raise TypeError("AccountInvestigation 의 source 는 CustodySource 여야 합니다.")
        book = self.source.book
        self.runs_dirs = ()  # 지난 점검과 견주지 않는다(올린 자료가 다른 실행과 이어지지 않게)
        # 계좌 번호는 하네스가 올린 파일로 정했다(짐작한 번호가 아니다). 등록 운용사의 CRD 는 담당자가 골랐을 때만 있다
        crd = (self.manager_hint or {}).get("crd")
        self.manager_hint = {"cik": book.key, **({"crd": int(crd)} if crd and self.source.firm is not None else {}),
                             "name": book.label}
        self._known_ids["cik"].add(book.key)
        self.manager_query = self.manager_query or book.label

    @property
    def book(self) -> custody.AccountFile:
        return self.source.book

    # ------------------------------------------------------------------ 실행 기록에 남기는 것(run.py 가 부른다)
    def input_extras(self) -> dict:
        """실행 결과의 input 에 붙이는 것: 올린 파일의 사본(요약 + 읽은 행 전체 + 지문). 이 사본으로 같은 점검을 다시 만들 수 있다."""
        return {"holdings_file": self.book.to_stored()}

    def opening_events(self) -> list[tuple[str, dict]]:
        """실행 기록 맨 앞에 남기는 이벤트: 어떤 파일을 읽었는지(지문, 기준일, 행 수). 해시 체인 안에 들어간다."""
        s = self.book.summary()
        stored = self.book.to_stored()
        return [(custody.LOADED_EVENT, {
            "file_name": s["name"], "account": s["label"], "file_sha256": s["sha256"], "table_sha256": stored["table_sha256"],
            "rows": s["rows"], "periods": [p["period"] for p in s["periods"]], "sample": s["sample"],
            "text": f"올린 위탁 계좌 보유내역 파일({s['name']})을 읽었다: 기준일 {len(s['periods'])}개, {s['rows']:,}행."})]

    # ------------------------------------------------------------------ 보유내역(올린 파일)
    def _quarters(self, cik: int) -> dict:
        if cik not in self._filings:
            fs = edgar.filter_as_of(self.source.list_13f_filings(cik), self.as_of)
            self._filings[cik] = {f.period: {"original": f, "amendments": [], "notice": []}
                                  for f in sorted(fs, key=lambda f: f.period, reverse=True)}
        return self._filings[cik]

    def _filing(self, cik: int, period: str):
        q = self._quarters(cik)
        if period not in q:
            have = ", ".join(sorted(q)) or "없음"
            raise ToolInputError(f"{period} 기준일의 계좌 보유내역이 올린 파일에 없습니다(분석 기준 시점 이전 기준일만 씁니다). "
                                 f"쓸 수 있는 기준일: {have}")
        return q[period]["original"]

    def _holdings_ev(self, cik: int, period: str):
        """그 기준일의 계좌 보유내역과 근거 ID. 근거에는 파일 이름과 행 범위를, 종목마다 파일의 행 번호를 적는다."""
        k = (cik, period)
        if k not in self._holdings:
            original = self._filing(cik, period)
            h = self.source.get_holdings(original)
            book, facts = self.book, self.book.period_facts(period)
            data, extra = filing_facts(h, period, original)
            for key in _FILING_ONLY:
                data.pop(key, None)
            rows = book.rows_for(period)
            data.update({
                "source": custody.SOURCE_NAME, "source_kind": custody.SOURCE_KIND,
                "account": book.label, "file_name": book.file_name, "file_rows": book.row_text(period),
                "file_first_row": facts["first_row"], "file_last_row": facts["last_row"], "file_row_count": facts["rows"],
                "identifier": custody.ID_LABELS[book.id_kind],
                "equity_rows": facts["equity_rows"], "option_rows": facts["option_rows"],
                "other_rows": facts["other_rows"], "other_rows_by_type": facts["other_rows_by_type"],
                "other_value_usd": facts["other_value_usd"], "derivative_rows": facts["derivative_rows"],
                "value_basis": "파일에 적힌 평가액(달러). 옵션도 평가액이다(13F 처럼 기초자산 금액으로 적은 값이 아니다)",
                "notes": [*([book.other_note(period)] if book.other_note(period) else []), *book.notes],
            })
            where: dict[tuple, list[int]] = {}  # 종목 → 파일의 행 번호(주식은 종목코드로, 옵션은 이름·종목코드·구분으로 찾는다)
            shown: dict[str, str] = {}
            for r in rows:
                where.setdefault(("equity", r.key) if r.kind == "equity" else (r.kind, r.name, r.key, r.put_call), []).append(r.row)
                shown.setdefault(r.key, r.ident)

            def lineage(item: dict, kind: str) -> dict:
                code = item.get("cusip") or ""
                nums = where.get(("equity", code) if kind == "equity" else (kind, item.get("issuer"), code, item.get("put_call")), [])
                return {**item, "ident": shown.get(code, ""), "file_rows": nums[:8], "file_row": nums[0] if nums else None}

            display = {
                "top_holdings": [lineage(x, "equity") for x in _top_holdings(h)],
                "options": [lineage(x, "option") for x in _options(h, limit=50)],
                "top_issuers": extra["top_issuers"],
                "other_rows": [{"name": r.name, "type_label": r.type_label, "value_usd": round(r.value_usd), "file_row": r.row}
                               for r in sorted((r for r in rows if r.kind == "other"), key=lambda r: -abs(r.value_usd))[:20]],
            }
            eid = self.store.add("filing", f"{period} 기준 위탁 계좌 보유내역(올린 파일)", data, type="filing", display=display,
                                 fetched_at=h.fetched_at, key=f"account:{cik}:{period}")
            self._holdings[k] = (h, eid)
        return self._holdings[k]

    def _adv(self, crd: int, cik: int | None = None, period: str | None = None):
        return super()._adv(crd, None, None)  # 13F 포착 비율(13F 주식 보유액 ÷ 규제 기준 운용자산)은 계좌 보유액으로 재지 않는다

    # ------------------------------------------------------------------ 도구
    def search_manager(self, a: dict) -> dict:
        name = " ".join(str(a.get("name") or "").split())
        if not name:
            raise ToolInputError("찾을 이름이 비어 있습니다. 운용사 이름이나 계좌 이름을 넣으세요.")
        book = self.book
        account = {"cik": book.key, "name": book.label, "file_name": book.file_name, "periods": book.periods,
                   "identifier": custody.ID_LABELS[book.id_kind]}
        firms: list[dict] = []
        crd = (self.manager_hint or {}).get("crd")
        if self.source.firm is not None and crd:  # 담당자가 목록에서 고른 등록 운용사
            try:
                firm_name = self.source.get_firm_profile(int(crd)).name
            except Exception:  # noqa: BLE001 - 이름을 읽지 못해도 담당자가 고른 번호는 돌려준다
                firm_name = None
            firms = [{"crd": int(crd), "name": firm_name, "picked": True}]
        elif self.source.firm is not None:  # 이름만 적었다: IAPD 에서 이름으로 찾은 후보
            firms = [{"crd": f.crd, "name": f.name, "sec_number": f.sec_number, "scope": f.scope}
                     for f in self.source.search_firms(name)[:5]]
        data = {"source_kind": custody.SOURCE_KIND, "account": account, "edgar_entities": [], "iapd_firms": firms}
        hint = ("보유내역은 올린 위탁 계좌 파일에서 읽는다. 보유내역 도구의 cik 자리에 account.cik 를 넣는다(SEC 의 CIK 가 아니라 이 계좌에 "
                "붙인 번호다). 13F 공시는 이 점검에서 읽지 않는다. ")
        hint += ("운용사 단위 자료(Form ADV·브로셔·IAPD)는 iapd_firms 의 crd 로 조회한다." if firms else
                 "등록 운용사가 정해지지 않아 운용사 단위 자료(Form ADV·브로셔·IAPD)는 이 점검에 없다. 그 자료에 기대는 가정은 측정 "
                 "불가이므로 '공개 자료로 확인 불가'로 보고하고 운용사 추가 질의로 넘긴다.")
        eid = self.store.add("search", f"점검 대상 확인: {book.label}", data, type="manager_search", key=f"search:{name.lower()}")
        return {"evidence_id": eid, **data, "hint": hint}

    def list_quarters(self, a: dict) -> dict:
        cik = int(a["cik"])
        q = self._quarters(cik)
        rows = []
        for period in list(q)[:MAX_TREND_QUARTERS]:  # 최신 기준일부터
            f = self.book.period_facts(period)
            rows.append({"period": period, "file_rows": self.book.row_text(period), "rows": f["rows"],
                         "equity_rows": f["equity_rows"], "option_rows": f["option_rows"], "other_rows": f["other_rows"],
                         "equity_value_usd": f["equity_value_usd"]})
        data = {"cik": cik, "source": custody.SOURCE_NAME, "source_kind": custody.SOURCE_KIND, "account": self.book.label,
                "file_name": self.book.file_name, "as_of": str(self.as_of) if self.as_of else None, "quarters": rows,
                "quarters_total": len(q), "earliest_period": min(q) if q else None, "notes": list(self.book.notes)}
        eid = self.store.add("computed", "위탁 계좌 보유내역 기준일(올린 파일)", data, type="quarter_list", key=f"account-quarters:{cik}")
        return {"evidence_id": eid, **{k: v for k, v in data.items() if k != "cik"}}

    def trend(self, a: dict) -> dict:
        if len(self._periods(int(a["cik"]))) < 2:
            raise ToolInputError("추이를 볼 기준일이 두 개 이상 없습니다(분석 기준 시점 이전 기준일만 씁니다).")
        return super().trend(a)

    # 운용사 단위 자료. 담당자가 등록 운용사를 고르지 않았으면(firm 이 없으면) Form ADV 가 없는 데이터 소스와 같은 '자료 없음' 모양을 돌려준다
    def form_adv(self, a: dict) -> dict:
        if self.source.firm is None:
            data, eid = self._adv(None)
            if NOT_MEASURED["firm"] not in data["notes"]:
                data["notes"].insert(0, NOT_MEASURED["firm"])  # 근거에도 까닭을 남긴다
            return {"evidence_id": eid, **data, "note": f"이 운용사의 Form ADV 자료를 찾지 못했다. {NO_FIRM_NOTE}"}
        out = super().form_adv({"crd": a["crd"]})
        note = str(out.get("note") or "").split(" coverage_13f.ratio 는")[0]
        return {**out, "note": f"{ADV_NOTE} {note}".strip()}

    def adv_brochure(self, a: dict) -> dict:
        if self.source.firm is not None:
            return super().adv_brochure(a)
        if None not in self._brochures:
            data, display = _brochure.facts(None, None, str(self.as_of) if self.as_of else None)
            data["notes"] = [NOT_MEASURED["firm"]]
            eid = self.store.add("adviser", "운용사 브로셔·핵심 인력", data, type="brochure", display=display, key="brochure:none")
            self._brochures[None] = (data, eid)
        data, eid = self._brochures[None]
        return {"evidence_id": eid, **data, "note": f"이 운용사의 브로셔를 찾지 못했다(사유는 notes). {NO_FIRM_NOTE}"}

    def adviser_profile(self, a: dict) -> dict:
        if self.source.firm is None:
            raise ToolInputError(f"IAPD 등록 정보가 없습니다. {NO_FIRM_NOTE}")
        return super().adviser_profile(a)

    def _measure(self, metric: str, view: dict, crd, new_period: str, cik: int, used: list | None = None):
        if metric in ONLY_13F_METRICS or metric in PERFORMANCE_METRICS:
            return None
        if metric in FIRM_METRICS and self.source.firm is None:
            return None
        return super()._measure(metric, view, crd, new_period, cik, used)

    def _scope_gaps(self) -> list[str]:
        return []  # 운용사 전체 13F 값을 전략 단위 기준에 견줄 때의 주의다. 계좌 파일의 값은 이 계좌 한 개의 값이다

    def evaluate_assumptions(self, a: dict) -> dict:
        if self.source.firm is None:  # 운용사 단위 자료가 없다: CRD 로 조회하지 않는다
            a = {k: v for k, v in a.items() if k != "crd"}
        out = super().evaluate_assumptions(a)
        out["note"] = CHECK_NOTE
        for c in self.checks:  # 지표 이름·설명을 계좌 파일 표현으로(근거 '가정 수치 점검'에도 같은 글이 남는다)
            for key in ("metric_label", "metric_definition"):
                c[key] = account_text(c.get(key))
        if out.get("boundary"):
            out["boundary"] = {**out["boundary"], "note": account_text(out["boundary"].get("note"))}
        why = [{"assumption_id": c["assumption_id"], "reason": r} for c in self.checks
               if c["status"] == "NOT_MEASURABLE" and (r := _why_not_measured(c["metric"], self.source.firm is not None))]
        if why:  # 근거에는 남기지 않고 이번 응답에만 붙인다
            out["not_measurable"] = why
        return out

    def screen_signals(self, a: dict) -> dict:
        if self.source.firm is None:
            a = {k: v for k, v in a.items() if k != "crd"}
        super().screen_signals(a)
        for s in self.signals.values():
            s["title"] = account_title(s["title"])
        self.focus = {**self.focus, "name": self.book.label, "source_kind": custody.SOURCE_KIND}
        return {"signals": [{k: v for k, v in s.items() if k != "_key"} for s in self.signals.values()],
                "thresholds": THRESHOLDS, "note": SCREEN_NOTE}

    def submit_brief(self, a: dict) -> dict:
        held = {s.get("assumption_id") for s in a.get("assumption_status") or [] if s.get("status") == "HOLDS"}
        blocked = [(c["assumption_id"], r) for c in self.checks
                   if c["assumption_id"] in held and c["status"] == "NOT_MEASURABLE"
                   and (r := _why_not_measured(c["metric"], self.source.firm is not None))]
        if blocked:
            ids = ", ".join(i for i, _ in blocked)
            why = "; ".join(dict.fromkeys(r for _, r in blocked))
            raise ToolInputError(f"{ids}: 이 점검의 자료로는 잴 수 없는 가정입니다({why}). 측정하지 못한 가정은 '유지'(HOLDS)로 보고할 수 "
                                 "없습니다. '공개 자료로 확인 불가'(UNVERIFIABLE)로 보고하고 운용사 추가 질의에 넣으세요.")
        return super().submit_brief(a)

    def _check_guardrails(self, a: dict, status_of: dict[str, str]) -> None:
        try:
            super()._check_guardrails(a, status_of)
        except ToolInputError as e:  # 경계값 반려 문장의 13F 표현을 계좌 파일 표현으로
            raise ToolInputError(account_text(str(e))) from None

    # ------------------------------------------------------------------ 도구 등록부
    def specs(self, role: str) -> list[ToolSpec]:
        out = []
        for spec in super().specs(role):
            if spec.name in DROPPED_TOOLS:
                continue
            schema = spec.schema
            handler = spec.handler
            if spec.name == "form_adv":  # 13F 포착 비율을 재지 않는다
                schema = copy.deepcopy(schema)
                for key in ("cik", "period"):
                    schema["properties"].pop(key, None)
            if spec.name in FIRM_TOOLS and self.source.firm is None:
                # 등록 운용사를 고르지 않은 점검: 번호 없이 불러도 '자료 없음'을 돌려준다(조회할 운용사가 없으니 번호를 보지 않는다)
                schema = {**copy.deepcopy(schema), "required": []}

                def handler(a, inner=spec.handler):
                    return inner({k: v for k, v in a.items() if k != "crd"})
            if spec.name == "submit_assumptions":
                schema = copy.deepcopy(schema)
                item = schema["properties"]["assumptions"]["items"]["properties"]
                item["falsifiable_by"]["description"] = ("그 관찰의 출처. public_data=이 점검의 자료(올린 위탁 계좌 파일, 등록 운용사를 골랐으면 "
                                                         "IAPD·Form ADV), manager_answer=운용사 답변(이 경우 metric은 qualitative)")
            out.append(ToolSpec(spec.name, DESCRIPTIONS.get(spec.name, spec.description), schema, handler))
        return out


def build(book: custody.AccountFile, thesis: str, *, manager: str = "", manager_crd: int | None = None, firm=None,
          as_of=None, mandate: dict | None = None) -> AccountInvestigation:
    """올린 파일 → 점검. firm: 운용사 단위 자료를 읽을 소스(담당자가 등록 운용사를 골랐거나 이름을 적었을 때만 준다)."""
    return AccountInvestigation(source=custody.CustodySource(book, firm), manager_query=" ".join(manager.split()), thesis=thesis,
                                as_of=as_of, mandate=dict(mandate or {}),
                                manager_hint={"crd": int(manager_crd)} if manager_crd else {})
