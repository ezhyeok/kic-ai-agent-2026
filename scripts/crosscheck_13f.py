"""13F 교차 확인: 우리 파서(diligent/edgar.py)와 공개 파서 edgartools(MIT)가 같은 공시에서 같은 숫자를 읽는지 대조한다.

edgartools 는 서비스 의존성이 아니다(pyproject.toml·uv.lock 에 넣지 않는다). 이 평가에서만 임시 환경으로 불러 쓴다.

  uv run --no-project --with edgartools==6.5.0 --with lxml --with httpx python scripts/crosscheck_13f.py
  # 다른 체크아웃(작업 폴더)에서 돌릴 때: 기존 캐시는 읽기만 하고(없는 원문만 받아 --cache-dir 에 쓴다), .env 는 그쪽 것을 읽는다
  ... python scripts/crosscheck_13f.py --read-cache <기존 체크아웃>/data/cache --env-file <기존 체크아웃>/.env

대상: 저장소의 실데이터 운용사 6곳(docs/eval/cases/six_managers.json, demo_runs/)의 최근 13F-HR 보고 분기 8개.
  공시(접수번호)마다 두 도구가 따로 받아 읽는다. 우리 쪽은 SecClient 캐시(data/cache)의 원문, edgartools 는 자체 HTTP 클라이언트로
  SEC 에서 새로 받은 원문을 쓴다. 정정 공시가 있는 분기는 정정을 합친 분기 결과도 따로 대조한다.
  보조: 같은 6곳의 XML 시대(2013-05 이후 접수) 정정 공시가 있는 그 밖의 분기. 정정 처리 차이를 실제 공시로 보이려고 넣고
  본 집계와 따로 센다.

공시 단위 대조 항목(같은 접수번호)
  rows                 정보표(Information Table) 행 수: 우리 Holdings.rows_parsed ↔ len(ThirteenF.raw_infotable)
  total_value_usd      정보표 금액 합계(달러): 우리 Holdings.value_parsed_usd ↔ ThirteenF.infotable['Value'].sum()
  cover_rows / cover_total_value_usd  표지(primary_doc.xml) 합계: 우리 table_entry_total·table_value_total_usd
                       ↔ ThirteenF.total_holdings·total_value
  value_unit           금액 단위(천 달러/달러) 판단: 우리 value_unit_check['multiplier'] ↔ value_unit_resolution.multiplier
  securities           종목 단위: 키 (CUSIP, 옵션 구분, SH/PRN) 마다 행을 합친 금액·주식 수
  row_multiset         행 단위: (CUSIP, 옵션 구분, SH/PRN, 금액, 주식 수) 묶음이 순서와 무관하게 같은지
일치 기준: 행 수·종목 수는 같아야 하고, 금액은 0.5달러 미만, 주식 수는 1e-6 미만 차이만 같다고 본다(사실상 정확히 일치).

분기 단위 대조(정정을 합친 결과)
  우리: edgar.get_quarter_holdings (SecSource.get_quarter_holdings 가 그대로 부른다).
  edgartools 에는 분기를 합치는 함수가 없다. 그래서 두 가지로 견준다.
    (a) edgartools 문서 규칙: ThirteenF.amendment_type 설명대로 가장 늦은 RESTATEMENT 가 앞선 공시를 대체하고, 그 뒤의
        NEW HOLDINGS 는 더한다. 표시된 유형만 보고 내용은 보지 않는다. 이 스크립트가 edgartools 의 값으로 그대로 조립한다.
    (b) edgartools 기본 이력 함수: previous_holding_report·holding_history·compare_holdings 는 지난 분기를 찾을 때
        get_filings(amendments=False)로 원본 13F-HR 만 본다. 곧 원본 그대로다. 정정이 있는 분기마다 다음 분기 원본에서
        previous_holding_report() 를 실제로 불러 어느 공시를 돌려주는지 적는다.
  두 결과가 다르면 어느 규칙 때문인지 composition(우리)과 표시 유형(edgartools)으로 설명을 붙인다. 정정 처리 방식의 차이는
  불일치가 아니라 규칙의 차이로 따로 센다.

출력: docs/eval/crosscheck_13f.json. 모델(LLM)은 부르지 않는다. SEC 요청은 우리 쪽·edgartools 쪽을 차례로(동시에 하지 않음)
초당 4회 이하로 보낸다. SEC 가 요구하는 연락처(User-Agent)는 .env 의 SEC_USER_AGENT 를 프로세스 안에서만 쓴다
(edgartools 에는 EDGAR_IDENTITY 로 넘긴다). 출력·로그에 적지 않는다.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
import time
import warnings
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

DEFAULT_OUT = ROOT / "docs" / "eval" / "crosscheck_13f.json"
MANAGERS = [  # (CIK, 이름) — docs/eval/cases/six_managers.json 의 운용사, CIK 는 demo_runs/ 의 실행 기록에서 확인
    (1112520, "Akre Capital Management"),
    (1034524, "Polen Capital Management"),
    (1036325, "Davis Selected Advisers"),
    (200217, "Dodge & Cox"),
    (860643, "Gardner Russo & Quinn"),
    (883965, "Weitz Investment Management"),
]
N_PERIODS = 8
XML_ERA = "2013-05-20"  # 이 날부터 13F 정보표를 XML 로 낸다. 보조 분기는 이 날 이후 접수된 정정이 있는 분기만 고른다
REQUESTS_PER_SEC = 4
VALUE_TOL = 0.5  # 달러
SHARES_TOL = 1e-6
EDGARTOOLS_PIN = "6.5.0"

# ---------------------------------------------------------------- 비교 논리(네트워크 없이 시험한다)
# 행 = (CUSIP, 옵션 구분, SH/PRN, 금액(달러), 주식 수 또는 원금)


def norm_put_call(x) -> str:
    t = str(x or "").strip()
    return t.capitalize() if t and t.lower() != "nan" else ""


def norm_share_type(x) -> str:
    t = str(x or "").strip().upper()
    return {"SHARES": "SH", "PRINCIPAL": "PRN", "SH": "SH", "PRN": "PRN"}.get(t, "SH")  # 빈 칸은 두 도구 모두 주식으로 읽힌다


def rows_from_positions(positions) -> list[tuple]:
    """우리 Position 목록 → 행."""
    return [(p.cusip.strip().upper(), norm_put_call(p.put_call), norm_share_type(p.share_type), float(p.value_usd),
             float(p.shares)) for p in positions]


def rows_from_records(records) -> list[tuple]:
    """edgartools infotable(DataFrame.to_dict('records')) → 행."""
    return [(str(r.get("Cusip") or "").strip().upper(), norm_put_call(r.get("PutCall")), norm_share_type(r.get("Type")),
             float(r.get("Value") or 0), float(r.get("SharesPrnAmount") or 0)) for r in records]


def by_key(rows) -> dict[tuple, dict]:
    out: dict[tuple, dict] = {}
    for cusip, pc, st, value, shares in rows:
        b = out.setdefault((cusip, pc, st), {"value": 0.0, "shares": 0.0, "rows": 0})
        b["value"] += value
        b["shares"] += shares
        b["rows"] += 1
    return out


def _num_out(x):
    if x is None:
        return None
    x = float(x)
    return int(x) if x.is_integer() else round(x, 6)


def _same(a, b, tol) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return abs(float(a) - float(b)) < tol


def explain_number(field: str, ours: float, theirs: float) -> str:
    """같은 종목의 금액·주식 수 차이에 대한 기계적 설명. 설명할 수 없으면 빈 문자열."""
    if field == "금액" and ours and theirs and 900 <= ours / theirs <= 1100:
        return "금액 단위 판단이 다름(약 1,000배)"
    if field == "금액" and ours and theirs and 900 <= theirs / ours <= 1100:
        return "금액 단위 판단이 다름(약 1/1,000배)"
    if not float(ours).is_integer() and abs(ours - theirs) < 1:
        return f"원문 {field}에 소수점이 있음: edgartools 는 int(float(값))로 소수점 이하를 버리고 우리는 그대로 읽음"
    return ""


def compare_tables(ours: list[tuple], theirs: list[tuple]) -> dict:
    """두 도구가 같은 공시(또는 같은 분기)에서 읽은 행을 대조한다.

    반환: rows / total_value_usd / securities / row_multiset 의 값과 일치 여부, 그리고 mismatches(필드, 키, 두 값, 이유).
    """
    mism: list[dict] = []

    def add(field, key, a, b, reason=""):
        num = (lambda x: _num_out(x) if isinstance(x, (int, float)) else x)
        mism.append({"field": field, "key": list(key) if key else None, "ours": num(a), "edgartools": num(b),
                     "reason": reason or "설명 못 함"})

    n_o, n_t = len(ours), len(theirs)
    if n_o != n_t:
        add("rows", None, n_o, n_t)
    tv_o, tv_t = sum(r[3] for r in ours), sum(r[3] for r in theirs)
    total_ok = _same(tv_o, tv_t, VALUE_TOL)
    ko, kt = by_key(ours), by_key(theirs)
    exact = value_bad = shares_bad = 0
    for k in sorted(set(ko) | set(kt)):
        a, b = ko.get(k), kt.get(k)
        if a is None or b is None:
            add("security_only_" + ("edgartools" if a is None else "ours"), k, a and a["value"], b and b["value"])
            continue
        ok = True
        if not _same(a["value"], b["value"], VALUE_TOL):
            value_bad += 1
            ok = False
            add("security_value_usd", k, a["value"], b["value"], explain_number("금액", a["value"], b["value"]))
        if not _same(a["shares"], b["shares"], SHARES_TOL):
            shares_bad += 1
            ok = False
            add("security_shares", k, a["shares"], b["shares"], explain_number("주식 수", a["shares"], b["shares"]))
        if a["rows"] != b["rows"]:
            ok = False
            add("security_rows", k, a["rows"], b["rows"])
        exact += ok
    if not total_ok:
        reasons = sorted({m["reason"] for m in mism if m["field"].startswith("security_")} - {"설명 못 함"})
        add("total_value_usd", None, tv_o, tv_t, "; ".join(reasons) if reasons else "")
    multiset_ok = Counter(_round_row(r) for r in ours) == Counter(_round_row(r) for r in theirs)
    return {
        "rows": {"ours": n_o, "edgartools": n_t, "match": n_o == n_t},
        "total_value_usd": {"ours": _num_out(tv_o), "edgartools": _num_out(tv_t), "match": total_ok},
        "securities": {"ours": len(ko), "edgartools": len(kt), "compared": len(set(ko) & set(kt)),
                       "exact": exact, "value_mismatch": value_bad, "shares_mismatch": shares_bad,
                       "only_ours": len(set(ko) - set(kt)), "only_edgartools": len(set(kt) - set(ko))},
        "row_multiset_match": multiset_ok,
        "match": not mism and multiset_ok,
        "mismatches": mism,
    }


def _round_row(r: tuple) -> tuple:
    return (r[0], r[1], r[2], round(r[3], 2), round(r[4], 6))


def compose_by_amendment_type(filings: list[dict]) -> dict:
    """edgartools 가 ThirteenF.amendment_type 설명에 적은 규칙으로 한 분기를 조립한다(표시된 유형만 본다).

    filings: [{"accession", "form", "accepted", "amendment_type"}]. 가장 늦게 접수된 RESTATEMENT 가 기준이고(없으면 원본),
    기준 뒤에 접수된 NEW HOLDINGS 를 더한다. 유형을 알 수 없는 정정은 쓰지 않는다.
    반환: {"base": 접수번호, "used": [접수번호...], "replaced": [...], "unused": [...]}
    """
    order = sorted(filings, key=lambda f: (f.get("accepted") or "", f["accession"]))
    originals = [f for f in order if not f["form"].endswith("/A")]
    restatements = [f for f in order if f["form"].endswith("/A") and f.get("amendment_type") == "RESTATEMENT"]
    base = restatements[-1] if restatements else (originals[-1] if originals else None)
    if base is None:
        return {"base": None, "used": [], "replaced": [f["accession"] for f in order], "unused": []}
    bkey = (base.get("accepted") or "", base["accession"])
    used, replaced, unused = [base["accession"]], [], []
    for f in order:
        if f is base:
            continue
        key = (f.get("accepted") or "", f["accession"])
        if key < bkey:
            replaced.append(f["accession"])
        elif f["form"].endswith("/A") and f.get("amendment_type") == "NEW HOLDINGS":
            used.append(f["accession"])
        else:
            unused.append(f["accession"])
    return {"base": base["accession"], "used": used, "replaced": replaced, "unused": unused}


def diff_against(original: list[tuple], amendment: list[tuple]) -> dict:
    """정정 공시의 표를 원본과 종목 단위로 견준다: 같은 종목 수, 값이 바뀐 종목, 한쪽에만 있는 종목."""
    ko, ka = by_key(original), by_key(amendment)
    same = [k for k in set(ko) & set(ka) if _same(ko[k]["value"], ka[k]["value"], VALUE_TOL)
            and _same(ko[k]["shares"], ka[k]["shares"], SHARES_TOL)]
    only_a, only_o = sorted(set(ka) - set(ko)), sorted(set(ko) - set(ka))
    return {
        "original_securities": len(ko), "amendment_securities": len(ka), "identical": len(same),
        "changed": len(set(ko) & set(ka)) - len(same),
        "only_in_amendment": [list(k) for k in only_a], "only_in_original": [list(k) for k in only_o],
        "only_in_amendment_value_usd": _num_out(sum(ka[k]["value"] for k in only_a)),
    }


def explain_quarter(ours_comp: list[dict], et_rule: dict) -> str:
    """우리 분기 조립(composition)과 edgartools 문서 규칙의 조립이 다를 때 그 이유."""
    ours_used = [c["accession"] for c in ours_comp if c.get("used")]
    if sorted(ours_used) == sorted(et_rule["used"]):
        return ""
    reasons = []
    for c in ours_comp:
        if c.get("applied_as") == "RESTATEMENT" and c.get("amendment_type") == "NEW HOLDINGS":
            reasons.append(
                f"{c['accession']}는 표지에 '추가 보유(NEW HOLDINGS)'로 표시됐지만 앞선 표의 종목을 다시 담고 금액도 절반 이상이어서 "
                "우리는 전체 재작성으로 보고 원본을 대체한다(edgar.compose_quarter_holdings 규칙 4). edgartools 문서 규칙은 "
                "표시된 유형대로 원본에 더하므로 같은 종목이 두 번 들어간다")
        if c.get("role") == "skipped":
            reasons.append(f"{c['accession']}는 우리 쪽에서 반영하지 못함: {c.get('reason')}")
    return "; ".join(reasons) or "정정 반영 방식이 다름(설명 못 함)"


# ---------------------------------------------------------------- 실행 환경
def _load_identity(env_file: Path) -> str:
    ua = os.environ.get("SEC_USER_AGENT", "").strip()
    if not ua and env_file.is_file():
        for raw in env_file.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if line.startswith("SEC_USER_AGENT="):
                ua = line.split("=", 1)[1].strip().strip("'\"")
    if not ua or "@" not in ua:
        sys.exit("SEC_USER_AGENT(이름과 연락처 이메일)가 필요합니다: 환경변수 또는 --env-file")
    return ua


def _git(*args) -> str:
    try:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def _make_client(ua: str, cache_dir: Path, read_dirs: list[Path]):
    """우리 SecClient. read_dirs 의 캐시는 읽기만 하고, 없는 것만 받아 cache_dir 에 쓴다."""
    from diligent.sec_client import Fetched, SecClient

    class ReadThroughClient(SecClient):
        def _read_cache(self, url):
            hit = super()._read_cache(url)
            if hit is not None:
                return hit
            rel = self._cache_path(url).relative_to(self.cache_dir)
            for d in read_dirs:
                p = d / rel
                if p.exists():
                    rec = json.loads(p.read_text(encoding="utf-8"))
                    return Fetched(url=rec["url"], fetched_at=rec["fetched_at"], text=rec["body"], from_cache=True)
            return None

    return ReadThroughClient(user_agent=ua, cache_dir=cache_dir, offline=False, min_interval=1.0 / REQUESTS_PER_SEC)


# ---------------------------------------------------------------- 우리 쪽
def ours_side(client, log) -> dict:
    from diligent import edgar as dg

    out = {"managers": {}}
    for cik, name in MANAGERS:
        filings = dg.list_13f_filings(client, cik)
        quarters = dg.select_quarter_filings(filings)
        window = [p for p, q in quarters.items() if q["original"] is not None][:N_PERIODS]
        extra = [p for p, q in quarters.items() if p not in window and p < window[-1]
                 and any(a.filing_date >= XML_ERA for a in q["amendments"])]
        with_original = sorted(p for p, q in quarters.items() if q["original"] is not None)
        m = {"name": name, "window": window, "supplementary": extra, "filings": {}, "quarters": {},
             "listing": {p: sorted(f.accession for f in filings if f.period == p and f.form in dg.HOLDINGS_FORMS)
                         for p in window + extra},
             # 정정이 있는 분기 → 바로 다음 분기의 원본(edgartools 의 previous_holding_report 가 무엇을 돌려주는지 볼 출발점)
             "next_original": {p: quarters[nxt]["original"].accession for p in window + extra if quarters[p]["amendments"]
                               for nxt in [next((x for x in with_original if x > p), None)] if nxt}}
        for period in window + extra:
            q = quarters[period]
            for f in [q["original"], *q["amendments"]]:
                if f is None:
                    continue
                rec = {"accession": f.accession, "form": f.form, "period": f.period, "filing_date": f.filing_date,
                       "accepted": f.accepted}
                try:
                    h = _retry(lambda f=f: dg.get_holdings(client, f), no_retry=(dg.NoInfoTableError,))
                    rec.update(
                        ok=True, rows=rows_from_positions(h.positions + h.excluded_rows), rows_parsed=h.rows_parsed,
                        value_parsed_usd=h.value_parsed_usd, cover_rows=h.table_entry_total,
                        cover_value_usd=h.table_value_total_usd, reconciled=h.reconciled,
                        multiplier=h.value_unit_check.get("multiplier"), value_unit=h.value_unit_check.get("value_unit"),
                        amendment_type=(h.cover.amendment_type or None) if h.cover else None,
                        document=h.source_url.rsplit("/", 1)[-1], excluded_rows=len(h.excluded_rows))
                except Exception as e:  # noqa: BLE001 — 읽지 못한 공시도 결과로 남긴다
                    rec.update(ok=False, error=f"{type(e).__name__}: {e}")
                m["filings"][f.accession] = rec
            try:
                qh = _retry(lambda q=q: dg.get_quarter_holdings(client, q), no_retry=(dg.NoInfoTableError,))
                m["quarters"][period] = {
                    "ok": True, "rows": rows_from_positions(qh.positions + qh.excluded_rows),
                    "composition": [{k: c[k] for k in ("accession", "form", "amendment_type", "applied_as", "role", "used",
                                                       "reason", "accepted")} for c in qh.composition],
                    "label": qh.composition_label, "reconciled": qh.reconciled,
                }
            except Exception as e:  # noqa: BLE001 — NoInfoTableError(ValueError), SecAccessError 등
                m["quarters"][period] = {"ok": False, "error": f"{type(e).__name__}: {e}"}
            log(f"  우리 {name} {period}: 공시 {1 + len(q['amendments']) if q['original'] else len(q['amendments'])}건")
        out["managers"][cik] = m
    return out


# ---------------------------------------------------------------- edgartools 쪽
def edgartools_side(ours: dict, log) -> dict:
    from edgar import Company
    from edgar.thirteenf import ThirteenF

    out = {}
    for cik, m in ours["managers"].items():
        fs = Company(cik).get_filings(form=["13F-HR", "13F-HR/A"])
        meta = {r["accession_number"]: r for r in fs.to_pandas().to_dict("records")}
        by_acc = {f.accession_no: f for f in fs}
        periods = m["window"] + m["supplementary"]
        listing = {p: sorted(a for a, r in meta.items() if str(r.get("reportDate"))[:10] == p) for p in periods}
        res = {"listing": listing, "filings": {}}
        for acc in m["filings"]:
            rec = {"accession": acc}
            f = by_acc.get(acc)
            if f is None:
                rec.update(ok=False, error="edgartools 공시 목록에 없음")
                res["filings"][acc] = rec
                continue
            rec["accepted"] = str(meta[acc].get("acceptanceDateTime") or "")
            try:
                rec.update(_retry(lambda f=f: _read_edgartools(ThirteenF, f)), fetched_via="full_submission_txt")
            except Exception as e:  # noqa: BLE001 — 공개 파서의 실패도 결과로 남긴다
                first = f"{type(e).__name__}: {e}"
                try:  # 전체 제출 파일(.txt)을 SEC 가 내주지 않을 때(502 등): 공시 색인 페이지의 개별 문서로 같은 ThirteenF 를 만든다
                    rec.update(_retry(lambda f=f: _read_edgartools(ThirteenF, _IndexPageFiling(f))),
                               fetched_via="index_page_documents", full_submission_error=first)
                except Exception as e2:  # noqa: BLE001
                    rec.update(ok=False, error=f"{first}; 색인 페이지로도 실패: {type(e2).__name__}: {e2}")
            res["filings"][acc] = rec
        res["previous_report"] = {}
        for period, nxt in m["next_original"].items():  # 이력 함수가 정정이 있는 분기에서 어느 공시를 고르는지 실제로 부른다
            try:
                f_next = by_acc[nxt]
                prev = _retry(lambda f_next=f_next: ThirteenF(f_next).previous_holding_report())
                res["previous_report"][period] = {"called_on": nxt, "returned": prev.accession_number if prev else None,
                                                  "returned_form": prev.form if prev else None,
                                                  "returned_period": prev.report_period if prev else None}
            except Exception as e:  # noqa: BLE001
                res["previous_report"][period] = {"called_on": nxt, "error": f"{type(e).__name__}: {e}"}
        log(f"  edgartools {m['name']}: 공시 {len(res['filings'])}건")
        out[cik] = res
    return out


class _IndexPageFiling:
    """edgartools Filing 대신 넘기는 얇은 감싸개. ThirteenF 는 보통 전체 제출 파일(<접수번호>.txt, SGML)에서 첨부 목록과 표지
    XML 을 꺼내는데, SEC 가 그 파일에 502 를 돌려주는 공시가 있다. 그때만 edgartools 의 FilingHomepage(공시 색인 페이지)로
    첨부 목록을 만들고 표지(primary_doc.xml)를 받는다. 정보표를 고르고 읽는 일, 금액 단위 판단, 합계는 ThirteenF 그대로다."""

    def __init__(self, filing):
        self._filing = filing

    def __getattr__(self, name):
        return getattr(self._filing, name)

    @property
    def attachments(self):
        return self._filing.homepage.attachments

    def xml(self):
        for a in self.attachments:
            if a.document.lower() == "primary_doc.xml":
                return a.download()
        return None


def _read_edgartools(ThirteenF, f) -> dict:
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        t = ThirteenF(f)
        raw = t.raw_infotable
        it = t.infotable
        unit = t.value_unit_resolution
        total_value = t.total_value
    docs = [a.document for a in f.attachments
            if (a.document_type or "") == "INFORMATION TABLE" and a.document.lower().endswith(".xml")]
    rec = {
        "ok": it is not None,
        "rows": rows_from_records(it.to_dict("records")) if it is not None else [],
        "rows_raw": 0 if raw is None else len(raw),
        "cover_rows": t.total_holdings, "cover_value_usd": None if total_value is None else float(total_value),
        "multiplier": unit.multiplier, "unit_source": unit.source, "unit_ambiguous": unit.ambiguous,
        "amendment_type": t.amendment_type if t.is_amendment else None, "form": t.form, "report_period": t.report_period,
        "document": docs[0] if docs else ("(text)" if t.infotable_txt else None),
        "warnings": sorted({f"{w.category.__name__}: {w.message}" for w in caught}),
    }
    if it is None:
        rec["error"] = "정보표를 읽지 못함"
    return rec


def _retry(fn, *, no_retry=(), tries=3, waits=(5, 15)):
    """SEC 의 일시 오류(502, HTML 응답 등)는 잠시 뒤 다시 시도한다. no_retry 예외는 바로 올린다."""
    for i in range(tries):
        try:
            return fn()
        except no_retry:
            raise
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(waits[min(i, len(waits) - 1)])


# ---------------------------------------------------------------- 대조


def compare_filing(o: dict, t: dict) -> dict:
    rec = {"accession": o["accession"], "form": o["form"], "period": o["period"], "filing_date": o["filing_date"]}
    if not o.get("ok") or not t.get("ok"):
        rec.update(compared=False, ours_error=o.get("error"), edgartools_error=t.get("error"),
                   edgartools_rows=len(t.get("rows") or []) or None,
                   reason=("우리 파서는 XML 정보표만 읽는다(2013-05 이전 텍스트 공시는 NoInfoTableError). edgartools 는 텍스트 "
                           "정보표도 읽는다" if "NoInfoTable" in (o.get("error") or "") else ""))
        return rec
    cmp = compare_tables(o["rows"], t["rows"])
    extra = []
    if o["rows_parsed"] != t["rows_raw"]:
        extra.append({"field": "rows_raw", "ours": o["rows_parsed"], "edgartools": t["rows_raw"],
                      "reason": "edgartools 는 shrsOrPrnAmt 가 없는 행을 건너뛴다" if t["rows_raw"] < o["rows_parsed"] else ""})
    if o["cover_rows"] != t["cover_rows"]:
        extra.append({"field": "cover_rows", "ours": o["cover_rows"], "edgartools": t["cover_rows"], "reason": ""})
    if not _same(o["cover_value_usd"], t["cover_value_usd"], VALUE_TOL):
        extra.append({"field": "cover_total_value_usd", "ours": _num_out(o["cover_value_usd"]),
                      "edgartools": _num_out(t["cover_value_usd"]), "reason": ""})
    if float(o["multiplier"]) != float(t["multiplier"]):
        extra.append({"field": "value_unit", "ours": o["multiplier"], "edgartools": t["multiplier"], "reason": ""})
    if (o["amendment_type"] or None) != (t["amendment_type"] or None):
        extra.append({"field": "amendment_type", "ours": o["amendment_type"], "edgartools": t["amendment_type"], "reason": ""})
    if o["document"] != t["document"]:
        extra.append({"field": "info_table_document", "ours": o["document"], "edgartools": t["document"], "reason": ""})
    for e in extra:
        e["reason"] = e["reason"] or "설명 못 함"
    cmp["mismatches"] += extra
    cmp["match"] = cmp["match"] and not extra
    rec.update(
        compared=True,
        amendment_type=o["amendment_type"],
        info_table_document={"ours": o["document"], "edgartools": t["document"]},
        rows=cmp["rows"], total_value_usd=cmp["total_value_usd"],
        cover_rows={"ours": o["cover_rows"], "edgartools": t["cover_rows"], "match": o["cover_rows"] == t["cover_rows"]},
        cover_total_value_usd={"ours": _num_out(o["cover_value_usd"]), "edgartools": _num_out(t["cover_value_usd"]),
                               "match": _same(o["cover_value_usd"], t["cover_value_usd"], VALUE_TOL)},
        value_unit={"ours": {"multiplier": o["multiplier"], "value_unit": o["value_unit"]},
                    "edgartools": {"multiplier": t["multiplier"], "source": t["unit_source"], "ambiguous": t["unit_ambiguous"]},
                    "match": float(o["multiplier"]) == float(t["multiplier"])},
        securities=cmp["securities"], row_multiset_match=cmp["row_multiset_match"],
        ours_reconciled_with_cover=o["reconciled"], excluded_rows_ours=o["excluded_rows"],
        edgartools_warnings=t["warnings"], edgartools_fetched_via=t["fetched_via"],
        match=cmp["match"], mismatches=cmp["mismatches"],
    )
    return rec


def compare_quarter(period: str, o_q: dict, o_files: dict, t_files: dict, t_prev: dict | None = None) -> dict:
    rec = {"period": period}
    if not o_q.get("ok"):
        rec.update(compared=False, ours_error=o_q.get("error"))
        if "NoInfoTable" in (o_q.get("error") or ""):
            rec["reason"] = ("기준 공시가 2013-05 이전 텍스트 정보표라 우리 파서로는 분기를 만들 수 없다(NoInfoTableError). "
                             "edgartools 는 텍스트 정보표도 읽는다")
        return rec
    accs = [a for a, f in o_files.items() if f["period"] == period]
    failed = [a for a in accs if not t_files[a].get("ok")]
    if failed:
        rec.update(compared=False, edgartools_error="; ".join(f"{a}: {t_files[a].get('error')}" for a in failed))
        return rec
    et_parts = [{"accession": a, "form": t_files[a].get("form") or o_files[a]["form"],
                 "accepted": t_files[a].get("accepted") or o_files[a]["accepted"],
                 "amendment_type": t_files[a].get("amendment_type")} for a in accs]
    rule = compose_by_amendment_type(et_parts)
    et_rule_rows = [r for a in rule["used"] for r in (t_files[a].get("rows") or [])]
    originals = [p for p in et_parts if not p["form"].endswith("/A")]
    orig_acc = originals[-1]["accession"] if originals else None
    et_orig_rows = list(t_files[orig_acc].get("rows") or []) if orig_acc else []
    vs_rule = compare_tables(o_q["rows"], et_rule_rows)
    vs_orig = compare_tables(o_q["rows"], et_orig_rows)
    ours_used = [c["accession"] for c in o_q["composition"] if c["used"]]
    rec.update(
        compared=True,
        filings=len(accs),
        amendments=sum(1 for p in et_parts if p["form"].endswith("/A")),
        ours={"label": o_q["label"], "used": ours_used, "composition": o_q["composition"], "rows": len(o_q["rows"]),
              "total_value_usd": _num_out(sum(r[3] for r in o_q["rows"])), "reconciled_with_cover": o_q["reconciled"]},
        edgartools_rule={**rule, "rows": len(et_rule_rows), "total_value_usd": _num_out(sum(r[3] for r in et_rule_rows)),
                         "match": vs_rule["match"], "securities": vs_rule["securities"]},
        edgartools_original_only={"accession": orig_acc, "rows": len(et_orig_rows),
                                  "total_value_usd": _num_out(sum(r[3] for r in et_orig_rows)), "match": vs_orig["match"]},
    )
    if t_prev:
        rec["edgartools_previous_holding_report"] = {**t_prev, "returned_original": t_prev.get("returned") == orig_acc}
    if orig_acc:  # 정정마다 원본과 무엇이 다른지(edgartools 가 읽은 값으로)
        rec["amendment_contents"] = {p["accession"]: {"amendment_type": p["amendment_type"],
                                                      **diff_against(et_orig_rows, t_files[p["accession"]].get("rows") or [])}
                                     for p in et_parts if p["form"].endswith("/A")}
    if not vs_rule["match"]:
        why = explain_quarter(o_q["composition"], rule)
        rec["edgartools_rule"]["difference"] = why or "같은 공시를 썼지만 값이 다름(공시 단위 불일치를 보라)"
        rec["edgartools_rule"]["difference_kind"] = "amendment_rule" if why else "parse"
        rec["edgartools_rule"]["mismatches"] = vs_rule["mismatches"][:20]
    if not vs_orig["match"]:
        rec["edgartools_original_only"]["difference"] = (
            f"이 분기에는 정정 공시가 반영됐다({o_q['label']}). edgartools 의 이력 함수는 원본 13F-HR 만 보므로 원본 숫자 그대로다"
            if any(c["form"].endswith("/A") for c in o_q["composition"] if c["used"]) else "같은 원본인데 값이 다름")
    return rec


def run(args) -> dict:
    ua = _load_identity(args.env_file)
    os.environ["EDGAR_IDENTITY"] = ua  # edgartools 는 이 값을 User-Agent 로 쓴다. 출력하지 않는다
    os.environ["EDGAR_RATE_LIMIT_PER_SEC"] = str(REQUESTS_PER_SEC)
    args.edgar_data_dir.mkdir(parents=True, exist_ok=True)
    os.environ["EDGAR_LOCAL_DATA_DIR"] = str(args.edgar_data_dir)
    os.environ["EDGAR_CACHE_DIR"] = str(args.edgar_data_dir / "cache")
    log = (lambda s: print(s, file=sys.stderr)) if not args.quiet else (lambda s: None)

    client = _make_client(ua, args.cache_dir, args.read_cache)
    log("1/2 우리 파서(diligent/edgar.py)")
    ours = ours_side(client, log)
    log("2/2 edgartools")
    theirs = edgartools_side(ours, log)

    import importlib.metadata as md

    import pandas

    filings, quarters, supp_filings, supp_quarters, listing = [], [], [], [], []
    for cik, m in ours["managers"].items():
        t = theirs[cik]
        for p in m["window"] + m["supplementary"]:
            listing.append({"cik": cik, "manager": m["name"], "period": p, "ours": m["listing"][p],
                            "edgartools": t["listing"][p], "match": m["listing"][p] == t["listing"][p]})
        for acc, o in m["filings"].items():
            rec = {"cik": cik, "manager": m["name"], **compare_filing(o, t["filings"][acc])}
            (filings if o["period"] in m["window"] else supp_filings).append(rec)
        for p in m["window"] + m["supplementary"]:
            files = {a: f for a, f in m["filings"].items() if f["period"] == p}
            rec = {"cik": cik, "manager": m["name"],
                   **compare_quarter(p, m["quarters"][p], files, t["filings"], t["previous_report"].get(p))}
            (quarters if p in m["window"] else supp_quarters).append(rec)

    edgar_py = ROOT / "diligent" / "edgar.py"
    return {
        "name": "crosscheck_13f",
        "description": ("우리 13F 파서(diligent/edgar.py)와 공개 파서 edgartools 가 같은 공시에서 읽은 행 수·금액 합계·종목별 금액과 "
                        "주식 수를 대조한 결과. 두 도구는 원문도 따로 받는다(우리: SecClient 캐시, edgartools: 자체 클라이언트로 SEC 에서 "
                        "새로 받음). 정정을 합친 분기 결과도 따로 대조한다. 모델(LLM)은 쓰지 않는다."),
        "generated_by": "scripts/crosscheck_13f.py",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "criteria": {
            "filing_level": {
                "rows": "정보표 행 수: 우리 Holdings.rows_parsed(분석에서 뺀 행 포함) ↔ len(ThirteenF.infotable). 같아야 일치",
                "total_value_usd": "정보표 금액 합계(달러, 금액 단위 판단 반영): 우리 Holdings.value_parsed_usd ↔ "
                                   "ThirteenF.infotable['Value'].sum(). 차이 0.5달러 미만이면 일치",
                "securities": "종목 키 (CUSIP 대문자, 옵션 구분 Put/Call/빈칸, SH/PRN)마다 행을 합친 금액·주식 수·행 수. 금액 0.5달러 "
                              "미만, 주식 수 1e-6 미만 차이면 일치. 한쪽에만 있는 키도 불일치",
                "row_multiset": "행 (키, 금액, 주식 수)의 묶음이 순서와 무관하게 같은지",
                "cover": "표지 합계(행 수·금액): 우리 table_entry_total·table_value_total_usd ↔ ThirteenF.total_holdings·total_value",
                "value_unit": "금액 단위 배수(1 또는 1000): 우리 value_unit_check.multiplier ↔ value_unit_resolution.multiplier",
                "other": "표지의 정정 유형(amendmentType), 정보표로 고른 XML 파일 이름",
            },
            "quarter_level": {
                "ours": "edgar.get_quarter_holdings(as_of 없음, 지금 공개된 모든 공시). SecSource.get_quarter_holdings 가 그대로 부른다",
                "edgartools_rule": "edgartools 에는 분기를 합치는 함수가 없어, ThirteenF.amendment_type 설명(RESTATEMENT 는 대체, "
                                   "NEW HOLDINGS 는 원본에 더함)을 표시된 유형 그대로 이 스크립트가 edgartools 의 값으로 조립했다",
                "edgartools_original_only": "edgartools 의 previous_holding_report·holding_history·compare_holdings 는 "
                                            "get_filings(amendments=False)로 원본 13F-HR 만 찾는다. 그 결과와 같은 원본 숫자",
                "match": "공시 단위와 같은 기준(행 수, 금액 합계, 종목별 금액·주식 수, 행 묶음)",
                "difference_kind": "amendment_rule = 정정 처리 규칙의 차이(불일치가 아님, 이유를 적음) / parse = 같은 공시를 다르게 읽음",
            },
            "normalization": ["CUSIP 앞뒤 공백 제거·대문자", "옵션 구분은 첫 글자만 대문자(Put/Call), 없으면 빈칸",
                              "SH/PRN: edgartools 의 Shares/Principal 을 SH/PRN 으로, 빈 칸은 두 도구 모두 SH"],
            "window": f"운용사마다 원본 13F-HR 이 있는 최근 보고 분기 {N_PERIODS}개(우리 공시 목록 기준). 그 분기의 원본과 정정을 모두 대조",
            "supplementary": f"같은 운용사의 그 밖의 분기 가운데 {XML_ERA} 이후 접수된 정정 공시가 있는 분기. 본 집계와 따로 센다",
        },
        "tools": {
            "ours": {"module": "diligent/edgar.py", "functions": ["list_13f_filings", "select_quarter_filings", "get_holdings",
                                                                  "get_quarter_holdings"],
                     "git_commit": _git("rev-parse", "HEAD"),
                     "edgar_py_sha256": hashlib.sha256(edgar_py.read_bytes()).hexdigest(),
                     "edgar_py_modified": bool(_git("status", "--porcelain", "--", "diligent/edgar.py")),
                     "raw_source": "SecClient 캐시(data/cache)의 SEC 원문"},
            "edgartools": {"package": "edgartools", "version": md.version("edgartools"),
                           "license": md.metadata("edgartools").get("License-Expression") or "MIT",
                           "pinned_in_command": EDGARTOOLS_PIN,
                           "url": "https://github.com/dgunning/edgartools",
                           "api": ["Company(cik).get_filings(form=['13F-HR','13F-HR/A'])", "ThirteenF(filing)",
                                   ".raw_infotable", ".infotable", ".value_unit_resolution", ".total_holdings", ".total_value",
                                   ".amendment_type"],
                           "raw_source": "edgartools 자체 HTTP 클라이언트로 SEC 에서 받은 원문(우리 캐시를 쓰지 않음)",
                           "use": "평가 스크립트에서만 임시 환경(uv run --no-project --with edgartools)으로 씀. 서비스 의존성 아님"},
            "pandas": pandas.__version__, "python": platform.python_version(),
        },
        "inputs": {"managers": [{"cik": cik, "name": m["name"], "periods": m["window"],
                                 "supplementary_periods": m["supplementary"]} for cik, m in ours["managers"].items()]},
        "summary": summarize(filings, quarters, [x for x in listing if x["period"] in _window_periods(ours)]),
        "supplementary_summary": summarize(supp_filings, supp_quarters,
                                           [x for x in listing if x["period"] not in _window_periods(ours)]),
        "amendment_handling": AMENDMENT_NOTE,
        "listing": listing,
        "filings": filings,
        "quarters": quarters,
        "supplementary_filings": supp_filings,
        "supplementary_quarters": supp_quarters,
        "mismatches": collect_mismatches(filings, quarters),
        "amendment_rule_differences": collect_mismatches(filings, quarters, "amendment_rule"),
        "supplementary_mismatches": collect_mismatches(supp_filings, supp_quarters),
        "supplementary_amendment_rule_differences": collect_mismatches(supp_filings, supp_quarters, "amendment_rule"),
    }


def _window_periods(ours: dict) -> set:
    return {p for m in ours["managers"].values() for p in m["window"]}


AMENDMENT_NOTE = {
    "ours": ("edgar.compose_quarter_holdings: 접수 시각 순서로 가장 늦은 RESTATEMENT 가 앞선 공시를 대체하고, 그 뒤의 NEW HOLDINGS 를 "
             "더한다. 단 'NEW HOLDINGS'로 표시됐어도 앞선 표의 종목(CUSIP·옵션 구분) 절반 이상을 다시 담고 금액도 절반 이상이면 "
             "전체 재작성으로 보고 대체한다(규칙 4). 표지가 없어 유형을 모르는 정정은 반영하지 않고 기록한다. as_of 를 주면 그날까지 "
             "접수된 공시만 쓴다."),
    "edgartools": ("공시 한 건씩 읽는다(ThirteenF). 정정의 유형은 amendment_type 으로 알려 주고, 설명에 'RESTATEMENT 는 원본을 대체, "
                   "NEW HOLDINGS 는 원본과 합쳐야 한다'고 적지만 분기를 합치는 함수는 없다. 지난 분기를 찾는 함수"
                   "(previous_holding_report, holding_history, compare_holdings)는 원본 13F-HR 만 본다(amendments=False). "
                   "get_filings 의 기본값은 정정을 포함한다."),
    "differences": [
        ("표시 유형과 내용이 다른 정정: 'NEW HOLDINGS'로 표시하고 표 전체를 다시 낸 정정이 있다. edgartools 문서 규칙대로 표시 "
         "유형만 보고 원본에 더하면 같은 종목이 두 번 들어가 보유액이 약 두 배가 된다. 우리 규칙 4 는 이런 정정을 전체 재작성으로 "
         "보고 원본을 대체한다."),
        ("지난 분기 이력: edgartools 의 이력 함수는 정정을 보지 않아 정정이 있는 분기는 원본 숫자를 보여 준다. 우리는 정정을 반영한 "
         "분기 결과를 쓴다."),
        ("시점: 우리는 as_of(그날까지 SEC 에 접수된 공시)로 과거 시점 결과를 다시 만들 수 있다. edgartools 에는 이 기능이 없다. 이 "
         "대조는 as_of 없이(지금 공개된 모든 공시) 했다."),
    ],
}


def summarize(filings: list[dict], quarters: list[dict], listing: list[dict]) -> dict:
    done = [f for f in filings if f.get("compared")]
    sec = Counter()
    for f in done:
        for k, v in f["securities"].items():
            sec[k] += v
    reasons = Counter(m["reason"] for f in done for m in f["mismatches"])
    qdone = [q for q in quarters if q.get("compared")]
    with_amend = [q for q in qdone if q["amendments"]]
    rule_diff = [q for q in qdone if not q["edgartools_rule"]["match"]]
    return {
        "filings": len(filings),
        "filings_compared": len(done),
        "filings_not_compared": [{"accession": f["accession"], "ours_error": f.get("ours_error"),
                                  "edgartools_error": f.get("edgartools_error"), "reason": f.get("reason")}
                                 for f in filings if not f.get("compared")],
        "edgartools_index_page_fallback": [f["accession"] for f in done
                                           if f["edgartools_fetched_via"] != "full_submission_txt"],
        "filings_exact_match": sum(1 for f in done if f["match"]),
        "filings_with_mismatch": sum(1 for f in done if not f["match"]),
        "originals": sum(1 for f in filings if f["form"] == "13F-HR"),
        "amendments": sum(1 for f in filings if f["form"] == "13F-HR/A"),
        "rows_ours": sum(f["rows"]["ours"] for f in done),
        "rows_edgartools": sum(f["rows"]["edgartools"] for f in done),
        "rows_count_match_filings": sum(1 for f in done if f["rows"]["match"]),
        "row_multiset_match_filings": sum(1 for f in done if f["row_multiset_match"]),
        "total_value_match_filings": sum(1 for f in done if f["total_value_usd"]["match"]),
        "cover_match_filings": sum(1 for f in done if f["cover_rows"]["match"] and f["cover_total_value_usd"]["match"]),
        "value_unit_match_filings": sum(1 for f in done if f["value_unit"]["match"]),
        "total_value_usd_ours": _num_out(sum(f["total_value_usd"]["ours"] for f in done)),
        "total_value_usd_edgartools": _num_out(sum(f["total_value_usd"]["edgartools"] for f in done)),
        "securities": dict(sec),
        "mismatches": sum(len(f["mismatches"]) for f in done),
        "mismatch_reasons": dict(reasons),
        "listing_periods": len(listing),
        "listing_match_periods": sum(1 for x in listing if x["match"]),
        "quarters": len(quarters),
        "quarters_compared": len(qdone),
        "quarters_not_compared": [{"period": q["period"], "manager": q["manager"], "ours_error": q.get("ours_error"),
                                   "edgartools_error": q.get("edgartools_error"), "reason": q.get("reason")}
                                  for q in quarters if not q.get("compared")],
        "quarters_with_amendments": len(with_amend),
        "quarters_match_edgartools_rule": sum(1 for q in qdone if q["edgartools_rule"]["match"]),
        "quarters_differ_by_amendment_rule": sum(1 for q in rule_diff
                                                 if q["edgartools_rule"].get("difference_kind") == "amendment_rule"),
        "quarters_differ_by_parse": sum(1 for q in rule_diff if q["edgartools_rule"].get("difference_kind") == "parse"),
        "quarters_differ_from_original_only": sum(1 for q in qdone if not q["edgartools_original_only"]["match"]),
        "previous_holding_report_checked": sum(1 for q in qdone if "edgartools_previous_holding_report" in q),
        "previous_holding_report_returned_original": sum(
            1 for q in qdone if q.get("edgartools_previous_holding_report", {}).get("returned_original")),
    }


def collect_mismatches(filings: list[dict], quarters: list[dict], kind: str = "parse") -> list[dict]:
    """kind="parse": 같은 공시를 두 도구가 다르게 읽은 것(공시 단위 전부, 분기 단위 parse).
    kind="amendment_rule": 정정 처리 규칙이 달라 분기 결과가 다른 것(불일치가 아니라 규칙의 차이)."""
    out = []
    if kind == "parse":
        for f in filings:
            for m in f.get("mismatches") or []:
                out.append({"level": "filing", "manager": f["manager"], "period": f["period"], "accession": f["accession"],
                            **m})
    for q in quarters:
        r = q.get("edgartools_rule") or {}
        if q.get("compared") and not r.get("match") and r.get("difference_kind") == kind:
            out.append({"level": "quarter", "manager": q["manager"], "period": q["period"], "kind": kind,
                        "ours_used": q["ours"]["used"], "edgartools_rule_used": r["used"],
                        "ours": {"rows": q["ours"]["rows"], "total_value_usd": q["ours"]["total_value_usd"]},
                        "edgartools": {"rows": r["rows"], "total_value_usd": r["total_value_usd"]},
                        "amendment_contents": q.get("amendment_contents"), "reason": r.get("difference")})
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--cache-dir", type=Path, default=Path(os.environ.get("DILIGENT_CACHE_DIR", ROOT / "data" / "cache")),
                    help="우리 SecClient 캐시(없는 원문은 받아 여기에 쓴다)")
    ap.add_argument("--read-cache", type=Path, action="append", default=[],
                    help="읽기만 하는 다른 SecClient 캐시 폴더(여러 번 줄 수 있다)")
    ap.add_argument("--edgar-data-dir", type=Path, default=ROOT / "data" / "cache" / "edgartools",
                    help="edgartools 의 자료 폴더(EDGAR_LOCAL_DATA_DIR)")
    ap.add_argument("--env-file", type=Path, default=ROOT / ".env")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)
    result = run(args)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    s = result["summary"]
    print(f"공시 {s['filings_compared']}/{s['filings']}건 대조, 정확히 일치 {s['filings_exact_match']}건, "
          f"행 {s['rows_ours']}/{s['rows_edgartools']}, "
          f"종목 {s['securities'].get('exact', 0)}/{s['securities'].get('compared', 0)} 일치, "
          f"불일치 {s['mismatches']}건, 분기 {s['quarters_compared']}개 중 edgartools 규칙과 같음 {s['quarters_match_edgartools_rule']}개")
    print(f"→ {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
