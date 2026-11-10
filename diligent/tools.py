"""에이전트 도구 계층. LLM 제공자와 무관한 순수 파이썬.

모든 도구는 dict 입력 → dict 출력이며, 만들어낸 사실·수치를 근거 저장소에 등록하고 근거 ID를 돌려준다.
제출(submit_*) 도구는 구조 검증(존재하지 않는 신호·근거 ID 인용 차단)과 수치 대조를 통과해야 접수된다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Callable

from . import edgar
from .analytics import THRESHOLDS, compare, filing_lag_days, position_detail, screen_flags
from .evidence import EvidenceStore
from .grounding import check_texts
from .sources import DataSource


class ToolInputError(ValueError):
    """에이전트에게 그대로 돌려줄 입력 오류."""


# 가정(assumption)이 참조할 수 있는 측정 지표 — 공개 데이터로 코드가 계산 가능한 것만
METRICS = {
    "n_equity_positions": "보유 주식 종목 수(13F, 옵션 제외)",
    "top10_weight": "상위 10종목 비중(0~1)",
    "max_position_weight": "단일 종목 최대 비중(0~1)",
    "annualized_turnover": "연환산 회전율 추정치(분기 회전율×4, 0~1 이상)",
    "net_flow_ratio": "분기 순매매 효과 ÷ 직전 분기 주식 보유액(음수=순매도, 자금 유출 가능성)",
    "equity_value_change_pct": "13F 주식 보유액 분기 변화율",
    "option_rows": "옵션(Put/Call) 포지션 수",
    "option_value_share": "옵션 기초자산 기준 비중(0~1)",
    "filing_lag_days": "분기말부터 13F 제출까지 경과일(법정 45일)",
    "adv_disclosures": "IAPD 징계·분쟁 공시 여부(있음=1)",
    "sec_registered": "SEC 등록 투자자문사 여부(등록=1)",
    "qualitative": "공개 데이터로 측정 불가 → 운용사 질의서로 확인",
}
OPS = ("<=", ">=", "between", "==", "none")

# 일반 신호 코드 → 같은 사실을 재는 가정 지표 (가정 이탈 신호 중복 방지용)
SIGNAL_METRICS = {
    "POSITION_COUNT_SHIFT": ("n_equity_positions",),
    "CONCENTRATION_UP": ("top10_weight",),
    "SINGLE_NAME_HEAVY": ("max_position_weight",),
    "TURNOVER_HIGH": ("annualized_turnover",),
    "AUM_DROP": ("equity_value_change_pct", "net_flow_ratio"),
    "AUM_SURGE": ("equity_value_change_pct", "net_flow_ratio"),
    "OPTIONS_USAGE": ("option_rows", "option_value_share"),
    "LATE_FILING": ("filing_lag_days",),
    "ADV_DISCLOSURES": ("adv_disclosures",),
    "NOT_SEC_REGISTERED": ("sec_registered",),
}
MANDATE_RULE_METRICS = {
    "allow_options": ("option_rows", "option_value_share"),
    "max_position_weight": ("max_position_weight",),
    "max_top10_weight": ("top10_weight",),
    "min_positions": ("n_equity_positions",),
    "max_positions": ("n_equity_positions",),
    "max_quarterly_turnover": ("annualized_turnover",),
}


def _signal_metrics(sig: dict) -> tuple:
    if sig["code"] == "MANDATE_BREACH":
        return MANDATE_RULE_METRICS.get(sig["facts"].get("rule"), ())
    return SIGNAL_METRICS.get(sig["code"], ())


def _r(x, n=4):
    return None if x is None else round(float(x), n)


@dataclass
class ToolSpec:
    name: str
    description: str
    schema: dict
    handler: Callable[[dict], dict]


def _obj(props: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


S_INT = {"type": "integer"}
S_STR = {"type": "string"}
S_NUM = {"type": "number"}
S_IDS = {"type": "array", "items": {"type": "string"}}


@dataclass
class Investigation:
    source: DataSource
    manager_query: str
    thesis: str
    as_of: date | None = None
    mandate: dict = field(default_factory=dict)
    store: EvidenceStore = None  # type: ignore[assignment]
    assumptions: list[dict] = field(default_factory=list)
    signals: dict[str, dict] = field(default_factory=dict)
    checks: list[dict] = field(default_factory=list)
    assessment: dict | None = None
    verdicts: dict | None = None
    brief: dict | None = None
    grounding: dict | None = None
    brief_attempts: int = 0
    focus: dict = field(default_factory=dict)  # 조사 에이전트가 판정에 쓴 운용사·분기
    _filings: dict = field(default_factory=dict)
    _holdings: dict = field(default_factory=dict)
    _cmp: dict = field(default_factory=dict)
    _profiles: dict = field(default_factory=dict)

    def __post_init__(self):
        if self.store is None:
            self.store = EvidenceStore(synthetic=self.source.synthetic)

    # ------------------------------------------------------------------ data
    def _quarters(self, cik: int) -> dict:
        if cik not in self._filings:
            fs = edgar.filter_as_of(self.source.list_13f_filings(cik), self.as_of)
            self._filings[cik] = edgar.select_quarter_filings(fs)
        return self._filings[cik]

    def _filing(self, cik: int, period: str):
        q = self._quarters(cik)
        if period not in q or q[period]["original"] is None:
            raise ToolInputError(f"{period} 분기 13F-HR이 없습니다(as_of 이전 접수분 기준). list_quarters로 확인하세요.")
        return q[period]["original"]

    def _holdings_ev(self, cik: int, period: str):
        f = self._filing(cik, period)
        if f.accession not in self._holdings:
            h = self.source.get_holdings(f)
            eid = self.store.add(
                "filing", f"13F-HR {period} 보유내역 ({f.accession})",
                {"period": period, "filing_date": f.filing_date, "rows": len(h.positions),
                 "total_reported_value_usd": round(sum(p.value_usd for p in h.positions))},
                url=f.index_url if not self.source.synthetic else h.source_url,
                fetched_at=h.fetched_at, key=f"13f:{f.accession}",
            )
            self._holdings[f.accession] = (h, eid)
        return self._holdings[f.accession]

    def _compare(self, cik: int, old: str, new: str):
        if old >= new:
            raise ToolInputError("period_old는 period_new보다 이전 분기여야 합니다.")
        k = (cik, old, new)
        if k not in self._cmp:
            (ho, eo), (hn, en) = self._holdings_ev(cik, old), self._holdings_ev(cik, new)
            c = compare(ho, hn)
            view = _cmp_view(c)
            view["option_positions_old"] = _options(ho)
            view["option_positions_new"] = _options(hn)
            eid = self.store.add("computed", f"{old} → {new} 분기 비교 (코드 계산)", view,
                                 derived_from=[eo, en], key=f"cmp:{cik}:{old}:{new}")
            self._cmp[k] = (c, view, eid)
        return self._cmp[k]

    def _profile(self, crd: int):
        if crd not in self._profiles:
            p = self.source.get_firm_profile(crd)
            data = {"crd": crd, "name": p.name, "sec_registered": int(p.sec_registered),
                    "adv_filing_date": p.adv_filing_date, "latest_brochure_date": p.latest_brochure_date,
                    "adv_disclosures": None if p.has_disclosures is None else int(p.has_disclosures),
                    "point_in_time": False}
            eid = self.store.add("adviser", f"IAPD 등록 정보 {p.name} (CRD {crd})", data,
                                 url=p.public_url, fetched_at=p.fetched_at, key=f"iapd:{crd}")
            self._profiles[crd] = (p, data, eid)
        return self._profiles[crd]

    # ------------------------------------------------------------------ tools
    def search_manager(self, a: dict) -> dict:
        name = a["name"]
        ents = []
        for e in self.source.search_entities(name)[:6]:
            n13f = len(edgar.filter_as_of(self.source.list_13f_filings(e.cik), self.as_of))
            ents.append({"cik": e.cik, "name": e.name, "filings_13f": n13f})
        firms = [{"crd": f.crd, "name": f.name, "sec_number": f.sec_number, "scope": f.scope}
                 for f in self.source.search_firms(name)[:5]]
        eid = self.store.add("search", f"운용사 검색: {name}", {"edgar_entities": ents, "iapd_firms": firms},
                             key=f"search:{name.lower()}")
        return {"evidence_id": eid, "edgar_entities": ents, "iapd_firms": firms,
                "hint": "13F를 실제로 제출하는 법인(filings_13f>0)과 IAPD 등록 법인을 이름으로 매칭하세요."}

    def list_quarters(self, a: dict) -> dict:
        cik = int(a["cik"])
        q = self._quarters(cik)
        rows = []
        for period, info in q.items():
            o = info["original"]
            rows.append({
                "period": period,
                "accession": o.accession if o else None,
                "filing_date": o.filing_date if o else None,
                "filing_lag_days": filing_lag_days(period, o.filing_date) if o else None,
                "amendments": [f.accession for f in info["amendments"]],
                "notice_filing": bool(info["notice"]),
            })
        eid = self.store.add("computed", f"CIK {cik} 13F 분기 목록 (as_of {self.as_of or '현재'})",
                             {"quarters": rows}, key=f"quarters:{cik}")
        return {"evidence_id": eid, "as_of": str(self.as_of) if self.as_of else None, "quarters": rows[:12]}

    def compare_quarters(self, a: dict) -> dict:
        c, view, eid = self._compare(int(a["cik"]), a["period_old"], a["period_new"])
        return {"evidence_id": eid, **view}

    def position_detail(self, a: dict) -> dict:
        c, _, ceid = self._compare(int(a["cik"]), a["period_old"], a["period_new"])
        r = position_detail(c, a["query"])
        if r is None:
            raise ToolInputError(f"'{a['query']}'에 해당하는 주식 종목이 두 분기 모두에 없습니다. "
                                 "옵션 포지션은 compare_quarters 결과의 option_positions_old/new를 보세요.")
        data = {k: (_r(v) if isinstance(v, float) else v) for k, v in r.items()}
        eid = self.store.add("computed", f"종목 상세 {r['issuer']} ({a['period_old']}→{a['period_new']})", data,
                             derived_from=[ceid], key=f"pos:{a['cik']}:{a['period_old']}:{a['period_new']}:{r['cusip']}")
        return {"evidence_id": eid, **data,
                "note": "price_effect+trade_effect=가치 변화. split_adjusted=True면 분할 기준으로 주식 수를 보정해 계산함."}

    def trend(self, a: dict) -> dict:
        cik, n = int(a["cik"]), max(2, min(int(a.get("n_quarters", 4)), 12))
        periods = [p for p, i in self._quarters(cik).items() if i["original"]][:n]
        periods.sort()
        rows, eids = [], []
        for old, new in zip(periods, periods[1:]):
            _, v, eid = self._compare(cik, old, new)
            eids.append(eid)
            rows.append({"period": new, "equity_value_usd": v["equity_value_usd"]["new"],
                         "n_equity_positions": v["n_equity_positions"]["new"],
                         "top10_weight": v["top10_weight"]["new"], "annualized_turnover": v["annualized_turnover"],
                         "net_flow_ratio": v["net_flow_ratio"], "option_rows": v["option_rows"]})
        eid = self.store.add("computed", f"CIK {cik} 최근 {len(periods)}개 분기 추이", {"rows": rows},
                             derived_from=eids, key=f"trend:{cik}:{','.join(periods)}")
        return {"evidence_id": eid, "rows": rows}

    def adviser_profile(self, a: dict) -> dict:
        p, data, eid = self._profile(int(a["crd"]))
        note = ("IAPD는 현재 시점 정보만 제공합니다. as_of 과거 시점 분석에서는 참고용이며 시점 정합성이 보장되지 않습니다."
                if self.as_of else None)
        return {"evidence_id": eid, **data, "note": note}

    def _measure(self, metric: str, view: dict, crd: int | None, new_period: str, cik: int):
        if metric == "n_equity_positions":
            return view["n_equity_positions"]["new"]
        if metric == "top10_weight":
            return view["top10_weight"]["new"]
        if metric == "max_position_weight":
            mp = view["max_position"]["new"]
            return mp["weight"] if mp else None
        if metric in ("annualized_turnover", "net_flow_ratio", "equity_value_change_pct", "option_rows",
                      "option_value_share"):
            return view[metric]
        if metric == "filing_lag_days":
            f = self._filing(cik, new_period)
            return filing_lag_days(f.period, f.filing_date)
        if metric in ("adv_disclosures", "sec_registered"):
            if crd is None:
                return None
            return self._profile(crd)[1][metric]
        return None

    def evaluate_assumptions(self, a: dict) -> dict:
        if not self.assumptions:
            raise ToolInputError("먼저 확정된 가정이 있어야 합니다.")
        cik, old, new = int(a["cik"]), a["period_old"], a["period_new"]
        crd = a.get("crd")
        _, view, ceid = self._compare(cik, old, new)
        derived = [ceid] + ([self._profile(int(crd))[2]] if crd else [])
        self.checks = []
        for asm in self.assumptions:
            metric, op = asm["metric"], asm["operator"]
            value = None if metric == "qualitative" else self._measure(metric, view, int(crd) if crd else None, new, cik)
            lo, hi = asm.get("threshold"), asm.get("threshold_high")
            if metric == "qualitative" or op == "none" or value is None or lo is None:
                status = "NOT_MEASURABLE"
            elif op == "<=":
                status = "PASS" if value <= lo else "FAIL"
            elif op == ">=":
                status = "PASS" if value >= lo else "FAIL"
            elif op == "==":
                status = "PASS" if abs(value - lo) < 1e-9 else "FAIL"
            else:  # between
                status = "PASS" if (hi is not None and lo <= value <= hi) else "FAIL"
            self.checks.append({"assumption_id": asm["id"], "metric": metric, "operator": op,
                                "threshold": lo, "threshold_high": hi, "value": _r(value), "status": status})
        eid = self.store.add("computed", f"가정 수치 점검 {old}→{new} (코드 계산)", {"checks": self.checks},
                             derived_from=derived, key=f"checks:{cik}:{old}:{new}:{crd}")
        return {"evidence_id": eid, "checks": self.checks}

    def screen_signals(self, a: dict) -> dict:
        cik, old, new = int(a["cik"]), a["period_old"], a["period_new"]
        crd = a.get("crd")
        c, view, ceid = self._compare(cik, old, new)
        self.focus = {"cik": cik, "period_old": old, "period_new": new, "crd": crd}
        q = self._quarters(cik)
        prof = self._profile(int(crd)) if crd else None
        raw = screen_flags(c, mandate=self.mandate or None, profile=prof[0] if prof else None,
                           quarter_info={p: q[p] for p in (old, new)}, as_of=self.as_of)
        eids = [ceid] + ([prof[2]] if prof else [])
        for f in raw:
            self._add_signal(f["code"], f["title"], f["severity_hint"], f["facts"], eids, origin="screen")
        for chk in self.checks:
            if chk["status"] == "FAIL":
                asm = next(x for x in self.assumptions if x["id"] == chk["assumption_id"])
                same = [s for s in self.signals.values() if chk["metric"] in _signal_metrics(s)]
                if same:  # 같은 사실을 가리키는 신호가 이미 있으면 새로 만들지 않고 가정을 연결
                    for s in same:
                        rel = s["facts"].setdefault("breached_assumptions", [])
                        if asm["id"] not in rel:
                            rel.append(asm["id"])
                        if asm.get("importance", 3) >= 4:
                            s["severity_hint"] = "high"
                    continue
                self._add_signal("ASSUMPTION_CHECK_FAIL", f"가정 {asm['id']} 수치 기준 이탈: {asm['statement']}",
                                 "high" if asm.get("importance", 3) >= 4 else "medium",
                                 {"metric": chk["metric"], "value": chk["value"], "operator": chk["operator"],
                                  "threshold": chk["threshold"], "threshold_high": chk["threshold_high"],
                                  "assumption_id": asm["id"]}, eids, origin="assumption")
        return {"signals": list(self.signals.values()), "thresholds": THRESHOLDS,
                "note": "후보 신호입니다. 각 신호가 어떤 가정을 지지/반박/무관한지 판정하고 필요하면 추가 조사하세요."}

    def _add_signal(self, code, title, hint, facts, eids, origin):
        key = f"{code}|{title}"
        for s in self.signals.values():
            if s["_key"] == key:
                return s["id"]
        sid = f"S{len(self.signals) + 1}"
        clean = {k: (_r(v) if isinstance(v, float) else v) for k, v in facts.items()}
        self.signals[sid] = {"id": sid, "code": code, "title": title, "severity_hint": hint, "facts": clean,
                             "evidence_ids": eids, "origin": origin, "_key": key}
        return sid

    # ------------------------------------------------------------------ submit
    def _check_ids(self, ids: list[str], what: str):
        bad = [i for i in ids if not self.store.exists(i)]
        if bad:
            raise ToolInputError(f"{what}: 존재하지 않는 근거 ID {bad}. 도구 결과의 evidence_id만 인용하세요.")

    def submit_assumptions(self, a: dict) -> dict:
        items = a["assumptions"]
        if not items:
            raise ToolInputError("가정이 하나 이상 필요합니다.")
        for i, x in enumerate(items, 1):
            if x["metric"] not in METRICS:
                raise ToolInputError(f"{x['id']}: 알 수 없는 metric '{x['metric']}'. 허용: {list(METRICS)}")
            if x["operator"] not in OPS:
                raise ToolInputError(f"{x['id']}: operator는 {OPS} 중 하나")
            if x["metric"] != "qualitative" and x["operator"] != "none" and x.get("threshold") is None:
                raise ToolInputError(f"{x['id']}: 측정 지표에는 threshold가 필요합니다(없으면 operator='none').")
        self.assumptions = items
        eid = self.store.add("computed", "선정 논리에서 분해한 가정", {"assumptions": items}, key="assumptions")
        return {"accepted": True, "evidence_id": eid, "count": len(items)}

    def submit_assessment(self, a: dict) -> dict:
        js = a["judgments"]
        seen = set()
        asm_ids = {x["id"] for x in self.assumptions}
        for j in js:
            if j["signal_id"] not in self.signals:
                raise ToolInputError(f"존재하지 않는 신호 {j['signal_id']}")
            bad = [x for x in j["assumption_ids"] if x not in asm_ids]
            if bad:
                raise ToolInputError(f"{j['signal_id']}: 존재하지 않는 가정 {bad}")
            self._check_ids(j["evidence_ids"], j["signal_id"])
            if j["label"] != "IRRELEVANT" and not j["evidence_ids"]:
                raise ToolInputError(f"{j['signal_id']}: 근거 ID가 필요합니다.")
            seen.add(j["signal_id"])
        missing = [s for s in self.signals if s not in seen]
        if missing:
            raise ToolInputError(f"판정하지 않은 신호가 있습니다: {missing}. 모든 후보 신호를 판정하세요(무관하면 IRRELEVANT).")
        self.assessment = a
        return {"accepted": True, "judged": len(js)}

    def submit_verdicts(self, a: dict) -> dict:
        need = {j["signal_id"] for j in (self.assessment or {}).get("judgments", []) if j["label"] != "IRRELEVANT"}
        got = set()
        for v in a["verdicts"]:
            if v["signal_id"] not in self.signals:
                raise ToolInputError(f"존재하지 않는 신호 {v['signal_id']}")
            self._check_ids(v["evidence_ids"], v["signal_id"])
            got.add(v["signal_id"])
        if need - got:
            raise ToolInputError(f"검증하지 않은 신호: {sorted(need - got)}")
        self.verdicts = a
        return {"accepted": True, "reviewed": len(got)}

    def submit_brief(self, a: dict) -> dict:
        asm_ids = {x["id"] for x in self.assumptions}
        for s in a["assumption_status"]:
            if s["assumption_id"] not in asm_ids:
                raise ToolInputError(f"존재하지 않는 가정 {s['assumption_id']}")
            self._check_ids(s["evidence_ids"], s["assumption_id"])
        if {s["assumption_id"] for s in a["assumption_status"]} != asm_ids:
            raise ToolInputError("모든 가정의 상태를 하나씩 보고하세요.")
        for t in a["top_signals"]:
            if t["signal_id"] not in self.signals:
                raise ToolInputError(f"존재하지 않는 신호 {t['signal_id']}")
            if not t["evidence_ids"]:
                raise ToolInputError(f"{t['signal_id']}: 근거 ID가 필요합니다.")
            self._check_ids(t["evidence_ids"], t["signal_id"])
        for d in a["discarded"]:
            if d["signal_id"] not in self.signals:
                raise ToolInputError(f"존재하지 않는 신호 {d['signal_id']}")
        fields = {"overall.summary": a["overall"]["summary"]}
        for s in a["assumption_status"]:
            fields[f"assumption[{s['assumption_id']}]"] = s["summary"]
        for t in a["top_signals"]:
            fields[f"signal[{t['signal_id']}].headline"] = t["headline"]
            fields[f"signal[{t['signal_id']}].why"] = t["why_it_matters"]
            fields[f"signal[{t['signal_id']}].redteam_note"] = t.get("redteam_note", "")
        for d in a["discarded"]:
            fields[f"discarded[{d['signal_id']}]"] = d["reason"]
        g = check_texts(fields, self.store.numbers(), self.store.strings())
        self.brief_attempts += 1
        if not g["pass"] and self.brief_attempts < 3:
            raise ToolInputError(
                "수치 대조 실패: 아래 숫자가 근거 데이터에서 확인되지 않습니다. 도구 결과의 수치로 고치거나 숫자를 빼고 다시 제출하세요: "
                + "; ".join(f"{u['field']} → '{u['text']}'" for u in g["unmatched"][:10])
            )
        self.brief = a
        self.grounding = g
        return {"accepted": True, "grounding": {k: g[k] for k in ("numbers_checked", "numbers_unmatched", "pass")}}

    # ------------------------------------------------------------------ specs
    def specs(self, role: str) -> list[ToolSpec]:
        cik_p = {"cik": S_INT, "period_old": S_STR, "period_new": S_STR}
        data_tools = {
            "search_manager": ToolSpec("search_manager", "운용사명으로 SEC EDGAR 법인(CIK, 13F 제출 건수)과 IAPD 등록 법인(CRD)을 찾는다.",
                                       _obj({"name": S_STR}, ["name"]), self.search_manager),
            "list_quarters": ToolSpec("list_quarters", "CIK의 13F 분기 목록(원본 공시, 제출일, 제출 경과일, 정정 공시)을 as_of 기준으로 보여준다.",
                                      _obj({"cik": S_INT}, ["cik"]), self.list_quarters),
            "compare_quarters": ToolSpec("compare_quarters", "두 분기 13F를 비교한다: 보유액 변화의 주가/매매 효과 분해, 회전율, 집중도, 신규·매도 종목, 분할 보정.",
                                         _obj(cik_p, list(cik_p)), self.compare_quarters),
            "position_detail": ToolSpec("position_detail", "두 분기 사이 특정 종목(CUSIP 또는 이름 일부)의 주식 수·가격·비중 변화와 주가/매매 효과.",
                                        _obj({**cik_p, "query": S_STR}, [*cik_p, "query"]), self.position_detail),
            "trend": ToolSpec("trend", "최근 n개 분기 지표 추이(보유액, 종목 수, 상위10 비중, 연환산 회전율, 순매매 비율, 옵션). 일시적 현상인지 추세인지 판단할 때.",
                              _obj({"cik": S_INT, "n_quarters": S_INT}, ["cik", "n_quarters"]), self.trend),
            "adviser_profile": ToolSpec("adviser_profile", "IAPD 등록 정보: SEC 등록 여부, Form ADV 제출일, 징계·분쟁 공시 여부.",
                                        _obj({"crd": S_INT}, ["crd"]), self.adviser_profile),
            "evaluate_assumptions": ToolSpec("evaluate_assumptions", "확정된 가정 각각을 코드로 측정해 PASS/FAIL/NOT_MEASURABLE을 낸다.",
                                             _obj({**cik_p, "crd": S_INT}, list(cik_p)), self.evaluate_assumptions),
            "screen_signals": ToolSpec("screen_signals", "공개 임계값 기반 후보 위험 신호 + 가정 기준 이탈 신호를 만든다(신호 ID S#).",
                                       _obj({**cik_p, "crd": S_INT}, list(cik_p)), self.screen_signals),
        }
        asm_item = _obj({
            "id": S_STR, "statement": S_STR, "metric": {"type": "string", "enum": list(METRICS)},
            "operator": {"type": "string", "enum": list(OPS)},
            "threshold": {"type": ["number", "null"]}, "threshold_high": {"type": ["number", "null"]},
            "importance": {"type": "integer", "minimum": 1, "maximum": 5}, "evidence_needed": S_STR,
        }, ["id", "statement", "metric", "operator", "threshold", "threshold_high", "importance", "evidence_needed"])
        judgment = _obj({
            "signal_id": S_STR, "assumption_ids": S_IDS,
            "label": {"type": "string", "enum": ["SUPPORTS", "CONTRADICTS", "IRRELEVANT", "UNCERTAIN"]},
            "magnitude": S_NUM, "confidence": S_NUM, "rationale": S_STR, "evidence_ids": S_IDS,
        }, ["signal_id", "assumption_ids", "label", "magnitude", "confidence", "rationale", "evidence_ids"])
        verdict = _obj({
            "signal_id": S_STR, "verdict": {"type": "string", "enum": ["UPHOLD", "DOWNGRADE", "DISMISS", "NEEDS_MORE"]},
            "checks_performed": S_IDS, "argument": S_STR, "evidence_ids": S_IDS,
        }, ["signal_id", "verdict", "checks_performed", "argument", "evidence_ids"])
        brief = _obj({
            "overall": _obj({"recommendation": {"type": "string", "enum": ["MAINTAIN", "WATCH", "REVIEW"]},
                             "summary": S_STR}, ["recommendation", "summary"]),
            "assumption_status": {"type": "array", "items": _obj({
                "assumption_id": S_STR, "status": {"type": "string", "enum": ["HOLDS", "WEAKENED", "BROKEN", "UNVERIFIABLE"]},
                "summary": S_STR, "evidence_ids": S_IDS}, ["assumption_id", "status", "summary", "evidence_ids"])},
            "top_signals": {"type": "array", "items": _obj({
                "signal_id": S_STR, "headline": S_STR, "assumption_ids": S_IDS,
                "direction": {"type": "string", "enum": ["CONTRADICTS", "SUPPORTS", "UNCERTAIN"]},
                "why_it_matters": S_STR, "evidence_ids": S_IDS,
                "redteam": {"type": "string", "enum": ["UPHOLD", "DOWNGRADE", "DISMISS", "NEEDS_MORE", "NOT_REVIEWED"]},
                "redteam_note": S_STR},
                ["signal_id", "headline", "assumption_ids", "direction", "why_it_matters", "evidence_ids", "redteam", "redteam_note"])},
            "discarded": {"type": "array", "items": _obj({"signal_id": S_STR, "reason": S_STR}, ["signal_id", "reason"])},
            "ddq_questions": {"type": "array", "items": _obj({"question": S_STR, "assumption_id": S_STR, "reason": S_STR},
                                                             ["question", "assumption_id", "reason"])},
        }, ["overall", "assumption_status", "top_signals", "discarded", "ddq_questions"])
        submit = {
            "submit_assumptions": ToolSpec("submit_assumptions", "선정 논리에서 분해한 가정 목록을 제출한다(마지막에 한 번).",
                                           _obj({"assumptions": {"type": "array", "items": asm_item}}, ["assumptions"]),
                                           self.submit_assumptions),
            "submit_assessment": ToolSpec("submit_assessment", "모든 후보 신호에 대한 (신호×가정) 판정을 제출한다.",
                                          _obj({"judgments": {"type": "array", "items": judgment},
                                                "investigation_summary": S_STR}, ["judgments", "investigation_summary"]),
                                          self.submit_assessment),
            "submit_verdicts": ToolSpec("submit_verdicts", "반대 측 검증 판정을 제출한다.",
                                        _obj({"verdicts": {"type": "array", "items": verdict}}, ["verdicts"]),
                                        self.submit_verdicts),
            "submit_brief": ToolSpec("submit_brief", "최종 브리프를 제출한다. 문장 속 숫자는 근거 데이터와 자동 대조된다.",
                                     brief, self.submit_brief),
        }
        roles = {
            "decomposer": ["submit_assumptions"],
            "investigator": ["search_manager", "list_quarters", "compare_quarters", "position_detail", "trend",
                             "adviser_profile", "evaluate_assumptions", "screen_signals", "submit_assessment",
                             "submit_brief"],
            "redteam": ["list_quarters", "compare_quarters", "position_detail", "trend", "adviser_profile",
                        "submit_verdicts"],
        }
        allt = {**data_tools, **submit}
        return [allt[n] for n in roles[role]]


def _options(h) -> list[dict]:
    """옵션 포지션(금액은 기초자산 기준) — 주식 집계에서 빠지므로 따로 보여준다."""
    rows = [p for p in h.positions if p.put_call]
    rows.sort(key=lambda p: p.value_usd, reverse=True)
    return [{"issuer": p.issuer, "cusip": p.cusip, "put_call": p.put_call, "underlying_value_usd": round(p.value_usd),
             "shares_underlying": p.shares} for p in rows[:10]]


def _cmp_view(c: dict) -> dict:
    mo, mn = c["metrics_old"], c["metrics_new"]

    def mp(m):
        x = m.get("max_position")
        return {"issuer": x["issuer"], "cusip": x["cusip"], "weight": _r(x["weight"])} if x else None

    def brief_rows(rows, keys):
        return [{k: (_r(r[k]) if isinstance(r[k], float) else r[k]) for k in keys} for r in rows[:5]]

    old_eq = mo["equity_value_usd"]
    to = c["turnover_estimate"]
    return {
        "period_old": c["period_old"],
        "period_new": c["period_new"],
        "equity_value_usd": {"old": round(old_eq), "new": round(mn["equity_value_usd"])},
        "equity_value_change_pct": _r(c["equity_value_change_pct"]),
        "price_effect_usd": round(c["price_effect_total_usd"]),
        "trade_effect_usd": round(c["trade_effect_total_usd"]),
        "net_flow_ratio": _r(c["trade_effect_total_usd"] / old_eq) if old_eq else None,
        "quarterly_turnover": _r(to),
        "annualized_turnover": _r(to * 4) if to is not None else None,
        "n_equity_positions": {"old": mo["n_equity_positions"], "new": mn["n_equity_positions"]},
        "top10_weight": {"old": _r(mo["top10_weight"]), "new": _r(mn["top10_weight"])},
        "max_position": {"old": mp(mo), "new": mp(mn)},
        "option_rows": mn["option_rows"],
        "option_value_share": _r(mn["option_value_share"]),
        "new_positions_count": sum(1 for r in c["_rows"] if r["status"] == "new"),
        "new_positions_total_weight": _r(sum(r["weight_new"] for r in c["_rows"] if r["status"] == "new")),
        "new_positions_top5": brief_rows(c["new_positions"], ["issuer", "cusip", "weight_new"]),
        "exited_positions_count": sum(1 for r in c["_rows"] if r["status"] == "exited"),
        "exited_positions_top5": brief_rows(c["exited_positions"], ["issuer", "cusip", "weight_old"]),
        "largest_weight_changes_top5": brief_rows(
            c["largest_weight_changes"],
            ["issuer", "cusip", "status", "weight_old", "weight_new", "price_effect_usd", "trade_effect_usd",
             "split_adjusted"]),
        "split_adjusted_positions": [{"issuer": r["issuer"], "ratio": r["split_ratio_guess"]} for r in c["split_suspects"]],
        "identity_residual_usd": _r(c["identity_residual_usd"], 2),
    }
