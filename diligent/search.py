"""운용사 찾기: 새 점검 화면의 자동완성, 최근 점검한 운용사, 선정 논리 작성 도우미의 '현재 특징'.

- search(q): SEC EDGAR 법인 검색과 IAPD 투자자문사 검색을 정규화한 이름으로 맞춰 합친 후보 목록.
  13F 보유내역을 실제로 내는 법인이 먼저, 이름이 정확히 같거나 앞부분이 같은 후보가 먼저 온다.
  후보마다 13F 제출 건수·최근 분기(EDGAR 공시 목록), 규제 기준 운용자산(이 서버의 Form ADV 월간 색인, 색인이
  없으면 생략), 최근 13F 보고 총액(표지가 이미 디스크 캐시에 있을 때만)을 붙인다.
  요청마다 시간 한도가 있다. 한도 안에 확인하지 못한 후보는 '확인 중'으로 돌려주고 확인은 뒤에서 이어 간다
  (다음 요청에서 채워진다). 같은 검색어·같은 법인은 프로세스 안에서 기억해 다시 묻지 않는다.
- suggestions(runs, path_of): 이 서버에서 점검을 마친 운용사와 최신 권고. 네트워크를 쓰지 않는다.
- profile(cik, crd): 공시로 계산한 지금의 특징. 숫자는 analytics 의 함수가 계산한다(에이전트의 가정 점검과 같은 정의).
  처음에는 최근 13개 분기 보유내역을 읽느라 시간이 걸리므로, 한도 안에 끝나지 않으면 '계산 중'과 진행 정도를 돌려준다.

모든 SEC 요청은 SecClient(요청 간격, 연락처 User-Agent, 디스크 캐시)를 거친다. 화면에 보일 문구는 한국어로만 내보낸다.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import time
import zlib
from collections import OrderedDict
from collections.abc import Callable, Iterable
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import wait as wait_futures
from datetime import date, datetime, timezone
from itertools import pairwise
from pathlib import Path
from urllib.parse import quote

from . import adv, edgar, iapd
from .analytics import HOLDING_AGE_WINDOW, compare, holding_age, portfolio_metrics, quarters_between, trailing_turnover
from .sec_client import SecAccessError, SecClient
from .sources import SecSource

QUERY_MIN, QUERY_MAX = 2, 60
LIMIT_DEFAULT, LIMIT_MAX = 8, 12
SECONDARY_MAX = 3  # EDGAR 결과에 없는 SEC 등록 자문사를 그 이름으로 EDGAR 에서 다시 찾는 최대 수
STALE_QUARTERS = 4  # 최근 13F 가 기대 분기보다 이만큼 이상 오래되면 '최근 제출 없음'
QUEUE_MAX = 48  # 뒤에서 이어 가는 확인 작업 수 한도(넘으면 새로 맡지 않고 '확인 중'으로 둔다)


class SearchError(Exception):
    """화면에 그대로 보여 줄 한국어 문구와 HTTP 상태."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


# ---------------------------------------------------------------- 이름 정규화와 일치 정도
_LEGAL = {"LLC", "LP", "LLP", "LLLP", "PLLC", "INC", "INCORPORATED", "CORP", "CORPORATION", "CO", "COMPANY", "LTD",
          "LIMITED", "PLC", "NV", "SA", "AG", "GMBH", "PC"}
_SYNONYMS = {"AND": "&", "ADVISORS": "ADVISERS", "MGMT": "MANAGEMENT", "INTL": "INTERNATIONAL"}


class Name:
    """비교용 이름. full: 문장부호·대소문자만 맞춘 것, core: 끝의 법인 형태(LLC, INC, L.P. 등)까지 뗀 것."""

    __slots__ = ("core", "full")

    def __init__(self, raw: str):
        s = (raw or "").upper()
        s = re.sub(r"\s*\([^)]*\)\s*$", "", s)  # EDGAR 검색 결과 끝의 '(AKR)' 같은 종목 기호
        s = re.sub(r"\s*/[A-Z]{1,6}/?(?=\s|$)", " ", s)  # EDGAR 이름의 '/DE/', '/ADV' 같은 표시
        s = s.replace(".", "").replace("'", "").replace("’", "").replace("&", " & ")
        words = [_SYNONYMS.get(w, w) for w in re.findall(r"[A-Z0-9]+|&", s)]
        joined: list[str] = []
        run = False  # 마지막 낱말이 한 글자 낱말을 이어 붙인 머리글자 묶음인지('L L C' → 'LLC', 'J P' → 'JP')
        for w in words:
            single = len(w) == 1 and w.isalpha()
            if single and run:
                joined[-1] += w
            else:
                joined.append(w)
                run = single
        core = list(joined)
        while core and (core[-1] in _LEGAL or core[-1] in ("&", "THE")
                        or (core[-1] in ("DEL", "NEW") and len(core) > 1 and core[-2] in _LEGAL)):  # 'L P DEL'
            core.pop()
        self.full = " ".join(joined)
        self.core = " ".join(core) or self.full

    def __repr__(self):  # pragma: no cover - 디버깅용
        return f"Name({self.full!r}, core={self.core!r})"


def _clean_name(raw: str) -> str:
    """EDGAR 검색 결과의 이름에서 끝의 종목 기호 '(AKR)'만 뗀다(공식 이름은 그대로)."""
    return re.sub(r"\s*\([A-Z0-9.\-, ]{1,12}\)\s*$", "", (raw or "").strip())


MATCH_OTHER = 5


def match_level(names: Iterable[Name], q: Name) -> int:
    """검색어와 이름의 일치 정도(작을수록 잘 맞음).

    0 정확히 같음 · 1 낱말 단위로 앞부분이 같음('weitz' → WEITZ INVESTMENT) · 2 글자 단위로 앞부분이 같음
    ('weitz' → WEITZEL) · 3 검색어의 낱말마다 이름의 어느 낱말 앞부분과 같음 · 4 이름 안에 들어 있음 · 5 그 밖
    (EDGAR 가 종목 기호로, IAPD 가 다른 이름으로 찾은 것 등).
    """
    names = list(names)
    if any(q.core == n.core for n in names):
        return 0
    if any(n.full.startswith(q.full + " ") or n.core.startswith(q.core + " ") or n.full == q.full for n in names):
        return 1
    if any(n.full.startswith(q.full) or n.core.startswith(q.core) for n in names):
        return 2
    qw = q.full.split()
    if any(all(any(w.startswith(x) for w in n.full.split()) for x in qw) for n in names):
        return 3
    if any(q.full in n.full for n in names):
        return 4
    return MATCH_OTHER


# ---------------------------------------------------------------- 상태 판정
def registration(scope: str | None, sec_number: str | None) -> str | None:
    """IAPD 등록 구분: sec(SEC 등록) / era(보고 면제 자문사) / state(주 등록) / inactive(등록 종료) / None(자문사 등록 없음)."""
    if not scope:
        return None
    if scope != "ACTIVE":
        return "inactive"
    if (sec_number or "").startswith("801-"):
        return "sec"
    if (sec_number or "").startswith("802-"):
        return "era"
    return "state"


def expected_period(today: date | None = None) -> str:
    """오늘 이미 제출 기한(분기말 + 45일, 영업일 보정)이 지난 가장 최근 분기말."""
    today = today or date.today()
    for qe in reversed(adv.quarter_ends(today, 4)):
        if edgar.filing_deadline(qe) <= today:
            return qe.isoformat()
    return adv.quarter_ends(today, 4)[0].isoformat()


def summarize_13f(sub: dict) -> dict:
    """EDGAR 공시 목록(submissions JSON) → 13F 요약. 건수는 원본 보유내역 보고(13F-HR)만 센다."""
    filings = sub.get("filings") or {}
    r = filings.get("recent") or {}
    forms = r.get("form") or []
    periods, dates, accs = (r.get(k) or [""] * len(forms) for k in ("reportDate", "filingDate", "accessionNumber"))
    hr = [i for i, f in enumerate(forms) if f == "13F-HR"]
    latest = max(hr, key=lambda i: (periods[i] or "", dates[i] or "")) if hr else None
    return {
        "name": sub.get("name"),
        "filings_13f": len(hr),
        # 공시 목록이 여러 쪽으로 나뉘어 있으면(오래되고 공시가 많은 법인) 첫 쪽만 센 하한이다
        "complete": not filings.get("files"),
        "notices_13f": sum(1 for f in forms if f.startswith("13F-NT")),
        "latest_period": periods[latest] if latest is not None else None,
        "latest_filed": dates[latest] if latest is not None else None,
        "latest_accession": accs[latest] if latest is not None else None,
    }


def status_of(summary: dict | None, today: date | None = None) -> str:
    """ready(점검 가능) / stale(최근 제출 없음, 고를 수는 있음) / notice_only(통지만 제출) / no_13f(미제출)."""
    if not summary or not summary.get("filings_13f"):
        return "notice_only" if summary and summary.get("notices_13f") else "no_13f"
    latest = summary.get("latest_period")
    if latest and quarters_between(latest, expected_period(today)) >= STALE_QUARTERS:
        return "stale"
    return "ready"


SELECTABLE = {"ready", "stale", "unverified"}
_TIER = {"ready": 0, "stale": 1, "unverified": 1, "pending": 2, "notice_only": 3, "no_13f": 3, "no_edgar": 3}


# ---------------------------------------------------------------- 데이터 소스
def adv_lookup(cache_dir: str | Path, crds: Iterable[int]) -> dict[int, dict]:
    """이 서버의 Form ADV 월간 색인(adv.py 가 data/cache 에 만든 SQLite)에서 가장 최근 파일의 값을 읽는다.

    색인이 없으면 빈 결과(받거나 만들지 않는다). 읽기 전용으로 연다.
    """
    crds = sorted({int(c) for c in crds if c})
    path = Path(cache_dir) / f"adv_reports_v{adv._INDEX_VERSION}.sqlite"
    if not crds or not path.exists():
        return {}
    out: dict[int, dict] = {}
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2)
    except sqlite3.Error:
        return {}
    try:
        row = con.execute("SELECT id, url, file_date, date_basis, fetched_at, columns FROM files WHERE usable = 1 "
                          "ORDER BY file_date DESC LIMIT 1").fetchone()
        if not row:
            return {}
        file_id, url, file_date, basis, fetched_at, columns = row
        meta = {"file_date": file_date, "date_basis": basis, "fetched_at": fetched_at}
        names = json.loads(columns)
        for crd in crds:
            got = con.execute("SELECT data FROM firms WHERE crd = ? AND file = ?", (crd, file_id)).fetchone()
            if not got:
                continue
            values = json.loads(zlib.decompress(got[0]))
            data = {k: v for k, v in zip(names, values) if v}
            snap = adv._snapshot_from(crd, file_date, meta, url, data)
            out[crd] = {"aum_usd": snap.raum_total_usd, "accounts": snap.accounts_total, "employees": snap.employees,
                        "employees_investment": snap.employees_investment, "adv_filing_date": snap.adv_filing_date,
                        "file_date": snap.file_date, "name": snap.name}
    except (sqlite3.Error, ValueError, zlib.error):
        pass
    finally:
        con.close()
    return out


class SecSearchSource:
    """실제 SEC EDGAR·IAPD. 테스트는 같은 메서드를 가진 가짜 소스를 넣는다(set_source)."""

    def __init__(self, client: SecClient | None = None):
        self.client = client or SecClient()  # EDGAR(www.sec.gov, efts, data.sec.gov): 요청 간격을 이 클라이언트 하나로 지킨다
        same = {"user_agent": self.client.user_agent, "cache_dir": self.client.cache_dir}
        # IAPD(api.adviserinfo.sec.gov)는 다른 서버라 따로 줄을 세운다(EDGAR 검색과 동시에 묻는다). 요청 간격·캐시 규칙은 같다
        self.iapd_client = SecClient(**same, offline=self.client.offline)
        # 디스크 캐시에 있는 것만 읽는 클라이언트(같은 캐시 폴더, 네트워크를 쓰지 않음)
        self.cached = SecClient(**same, offline=True)
        self.data = SecSource(self.client)  # 현재 특징(profile) 계산용 데이터 소스

    def entities(self, q: str) -> list[dict]:
        return [{"cik": e.cik, "name": e.name} for e in edgar.search_entities(self.client, q, limit=10)]

    def firms(self, q: str) -> list[dict]:
        data = self.iapd_client.get(iapd.SEARCH.format(q=quote(q), n=10)).json()
        out = []
        for hit in (data.get("hits") or {}).get("hits") or []:
            s = hit.get("_source") or {}
            if not str(s.get("firm_source_id", "")).isdigit():
                continue
            out.append({"crd": int(s["firm_source_id"]), "name": s.get("firm_name") or "",
                        "sec_number": s.get("firm_ia_full_sec_number") or "", "scope": s.get("firm_ia_scope") or "",
                        "other_names": [n for n in s.get("firm_other_names") or [] if isinstance(n, str)],
                        "has_disclosures": s.get("firm_ia_disclosure_fl") == "Y"})
        return out

    def filings(self, cik: int, *, network: bool = True) -> dict | None:
        """13F 요약. network=False 면 디스크 캐시에 있을 때만(없으면 None)."""
        try:
            sub = edgar.get_submissions(self.client if network else self.cached, cik)
        except SecAccessError:
            if network:
                raise
            return None
        return summarize_13f(sub)

    def cover_total(self, cik: int, accession: str, filing_date: str) -> float | None:
        """최근 13F 표지의 보고 총액(달러). 표지가 디스크 캐시에 있을 때만 읽는다(보유내역을 받지 않는다)."""
        url = edgar.FILING_DIR.format(cik=cik, acc_nodash=accession.replace("-", "")) + edgar.PRIMARY_DOC
        try:
            cover = edgar.parse_cover_page(self.cached.get(url).text)
        except Exception:  # noqa: BLE001 - 캐시에 없거나(SecAccessError) 깨진 표지는 건너뛴다
            return None
        if cover.table_value_total is None:
            return None
        return cover.table_value_total * edgar.value_multiplier(filing_date)

    def adv(self, crds: Iterable[int]) -> dict[int, dict]:
        return adv_lookup(self.client.cache_dir, crds)


# ---------------------------------------------------------------- 기억해 두기, 뒤에서 이어 가기, 요청 한도
class _Memo:
    """키마다 한 번만 계산한다. 진행 중이면 같은 작업을 기다리고, 끝난 결과는 ttl 동안 기억한다(오래 안 쓴 것부터 버림)."""

    def __init__(self, maxsize: int, ttl: float, error_ttl: float = 30.0):
        self.maxsize, self.ttl, self.error_ttl = maxsize, ttl, error_ttl
        self._items: OrderedDict = OrderedDict()  # key -> (만료 시각, Future)
        self._lock = threading.Lock()

    def get(self, key, start: Callable[[], Future | None] | None = None) -> Future | None:
        now = time.monotonic()
        with self._lock:
            hit = self._items.get(key)
            if hit and hit[0] > now:
                self._items.move_to_end(key)
                return hit[1]
            if start is None:
                return None
            fut = start()
            if fut is None:
                return None
            self._items[key] = (float("inf"), fut)
            self._items.move_to_end(key)
            while len(self._items) > self.maxsize:
                self._items.popitem(last=False)
        fut.add_done_callback(lambda f: self._settle(key, f))
        return fut

    def fresh_done(self, key) -> bool:
        with self._lock:
            hit = self._items.get(key)
            return bool(hit and hit[0] > time.monotonic() and hit[1].done() and not hit[1].exception())

    def _settle(self, key, fut: Future) -> None:
        with self._lock:
            hit = self._items.get(key)
            if hit and hit[1] is fut:
                ttl = self.error_ttl if fut.exception() else self.ttl
                self._items[key] = (time.monotonic() + ttl, fut)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


class RateLimit:
    """프로세스 전체 요청 한도(토큰 통): capacity 번까지 몰아서, 그 뒤로는 초당 rate 번."""

    def __init__(self, capacity: float, rate: float):
        self.capacity, self.rate = capacity, rate
        self._tokens, self._at = capacity, time.monotonic()
        self._lock = threading.Lock()

    def allow(self) -> bool:
        with self._lock:
            now = time.monotonic()
            self._tokens = min(self.capacity, self._tokens + (now - self._at) * self.rate)
            self._at = now
            if self._tokens < 1:
                return False
            self._tokens -= 1
            return True


# 검색(EDGAR·IAPD 이름 검색)은 앞에서, 후보별 13F 확인은 뒤에서 돈다. 뒤의 확인 작업은 앞의 검색이 끝날 때까지 기다려
# 새로 친 검색어가 지난 검색어의 확인 작업 뒤에 줄 서지 않게 한다.
_FG_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="manager-search")
_BG_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="manager-13f")
_PROFILE_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="manager-profile")
_fg = threading.Condition()
_counts = {"fg": 0, "bg": 0}


def _fg_submit(fn: Callable) -> Future:
    with _fg:
        _counts["fg"] += 1

    def run():
        try:
            return fn()
        finally:
            with _fg:
                _counts["fg"] -= 1
                _fg.notify_all()

    return _FG_POOL.submit(run)


def _bg_submit(fn: Callable) -> Future | None:
    """뒤에서 돌릴 확인 작업. 밀린 작업이 한도를 넘으면 맡지 않는다(None)."""
    with _fg:
        if _counts["bg"] >= QUEUE_MAX:
            return None
        _counts["bg"] += 1

    def run():
        try:
            with _fg:
                _fg.wait_for(lambda: _counts["fg"] == 0, timeout=3.0)
            return fn()
        finally:
            with _fg:
                _counts["bg"] -= 1

    return _BG_POOL.submit(run)


_state: dict = {"source": None, "budget": float(os.environ.get("DILIGENT_SEARCH_BUDGET_S", "1.5")),
                "profile_wait": float(os.environ.get("DILIGENT_PROFILE_WAIT_S", "8"))}
_EDGAR = _Memo(512, 30 * 60)  # 검색어(소문자) → EDGAR 법인 목록
_IAPD = _Memo(512, 30 * 60)  # 검색어(소문자) → IAPD 자문사 목록
_FILINGS = _Memo(4096, 30 * 60)  # CIK → 13F 요약
_PROFILES = _Memo(128, 12 * 3600, error_ttl=20.0)  # (CIK, CRD, 최근 분기) → 현재 특징
_PROGRESS: dict = {}
SEARCH_LIMIT = RateLimit(20, 2.0)
PROFILE_LIMIT = RateLimit(4, 0.1)
_focus_cache: dict[str, tuple[float, dict]] = {}


def set_source(source=None, *, budget: float | None = None, profile_wait: float | None = None) -> None:
    """데이터 소스를 바꾸고(테스트용 가짜 소스) 기억해 둔 결과와 한도를 모두 비운다."""
    _state["source"] = source
    if budget is not None:
        _state["budget"] = budget
    if profile_wait is not None:
        _state["profile_wait"] = profile_wait
    for memo in (_EDGAR, _IAPD, _FILINGS, _PROFILES):
        memo.clear()
    _PROGRESS.clear()
    _focus_cache.clear()
    for lim in (SEARCH_LIMIT, PROFILE_LIMIT):
        lim._tokens, lim._at = lim.capacity, time.monotonic()


def _source():
    if _state["source"] is None:
        _state["source"] = SecSearchSource()
    return _state["source"]


def _wait(futs: Iterable[Future | None], deadline: float) -> None:
    pending = [f for f in futs if f is not None and not f.done()]
    if pending:
        wait_futures(pending, timeout=max(0.0, deadline - time.monotonic()))


def _value(fut: Future | None):
    """(결과, 상태): 상태는 ok / error / pending."""
    if fut is None or not fut.done():
        return None, "pending"
    if fut.exception() is not None:
        return None, "error"
    return fut.result(), "ok"


# ---------------------------------------------------------------- 검색
def _query_text(q: str) -> str:
    text = " ".join(str(q or "").split())
    if len(text) < QUERY_MIN:
        raise SearchError(400, "두 글자 이상 입력해 주십시오.")
    if len(text) > QUERY_MAX:
        raise SearchError(400, f"검색어는 {QUERY_MAX}자 이하로 입력해 주십시오.")
    return text


def _firm_names(f: dict) -> list[Name]:
    return [Name(n) for n in [f["name"], *f.get("other_names", [])] if n]


def _filings_future(src, cik: int) -> Future | None:
    return _FILINGS.get(cik, lambda: _bg_submit(lambda: src.filings(cik)))


_FIRM_WORDS = {"CAPITAL", "MANAGEMENT", "ADVISERS", "ADVISORY", "PARTNERS", "INVESTMENT", "INVESTMENTS", "ASSET", "ASSETS",
               "FUND", "FUNDS", "GROUP", "HOLDINGS", "TRUST", "WEALTH", "COUNSEL", "SECURITIES", "BANK", "FINANCIAL", "GLOBAL"}


def _looks_like_firm(n: Name) -> bool:
    """이름에 법인 형태나 운용사다운 낱말이 있는가(없으면 EDGAR 의 개인 보고자일 가능성이 높다 → 13F 확인을 뒤로)."""
    words = set(n.full.split())
    return bool(words & _FIRM_WORDS) or n.core != n.full


def _apply_filings(c: dict, fut: Future | None, today: date) -> None:
    summary, state = _value(fut)
    if state == "pending":
        c["status"] = "pending"
        return
    if state == "error":
        err = fut.exception()
        # 공시 목록이 없는 CIK(404)는 13F 미제출로, 연결 실패는 '확인 못 함'(고를 수는 있음)으로 둔다
        c["status"] = "no_13f" if isinstance(err, SecAccessError) and "404" in str(err) else "unverified"
        return
    c["status"] = status_of(summary, today)
    c.update(filings_13f=summary.get("filings_13f"), filings_13f_complete=summary.get("complete", True),
             latest_13f_period=summary.get("latest_period"), latest_13f_filed=summary.get("latest_filed"))
    c["_accession"] = summary.get("latest_accession")
    if summary.get("name"):
        c["name"] = summary["name"]  # EDGAR 의 현재 공식 이름(검색 색인보다 최신)


def _blank(key: str, name: str, order: int) -> dict:
    return {"key": key, "name": name, "cik": None, "crd": None, "sec_number": None, "iapd_name": None,
            "registration": None, "has_disclosures": None, "status": "pending", "selectable": False,
            "filings_13f": None, "filings_13f_complete": None, "latest_13f_period": None, "latest_13f_filed": None,
            "value_13f_usd": None, "aum_usd": None, "aum_date": None, "aum_file_date": None, "accounts": None,
            "employees": None, "match": MATCH_OTHER, "alias": None, "_order": order}


def _link_firm(c: dict, f: dict) -> None:
    c.update(crd=f["crd"], sec_number=f.get("sec_number") or None, iapd_name=f["name"],
             registration=registration(f.get("scope"), f.get("sec_number")), has_disclosures=f.get("has_disclosures"))


def _enrich(src, cands: list[dict]) -> None:
    """규제 기준 운용자산(로컬 색인)과 최근 13F 보고 총액(캐시된 표지)을 붙인다. 네트워크를 쓰지 않는다."""
    for crd, a in src.adv([c["crd"] for c in cands if c.get("crd")]).items():
        for c in cands:
            if c.get("crd") == crd:
                c.update(aum_usd=a.get("aum_usd"), aum_date=a.get("adv_filing_date") or a.get("file_date"),
                         aum_file_date=a.get("file_date"), accounts=a.get("accounts"), employees=a.get("employees"))
    for c in cands:
        if c.get("_accession") and c.get("latest_13f_filed") and c.get("cik"):
            c["value_13f_usd"] = src.cover_total(c["cik"], c["_accession"], c["latest_13f_filed"])


def _public(c: dict) -> dict:
    c["selectable"] = c["status"] in SELECTABLE
    return {k: v for k, v in c.items() if not k.startswith("_")}


def search(q: str, limit: int | str = LIMIT_DEFAULT) -> dict:
    """운용사 후보. 반환: {query, candidates[], pending, sources{edgar, iapd}, notice, elapsed_ms}."""
    t0 = time.monotonic()
    text = _query_text(q)
    try:
        limit = max(1, min(int(limit), LIMIT_MAX))
    except (TypeError, ValueError):
        limit = LIMIT_DEFAULT
    base = {"query": text, "candidates": [], "pending": False, "sources": {"edgar": "ok", "iapd": "ok"}, "notice": None}
    if not re.search(r"[A-Za-z0-9]", text):  # SEC 자료는 영문 이름만 쓴다
        return {**base, "notice": "english", "elapsed_ms": 0}
    key = text.lower()
    if not (_EDGAR.fresh_done(key) and _IAPD.fresh_done(key)) and not SEARCH_LIMIT.allow():
        raise SearchError(429, "검색 요청이 많습니다. 잠시 뒤 다시 시도해 주십시오.")

    src, today = _source(), date.today()
    deadline = t0 + _state["budget"]
    fe = _EDGAR.get(key, lambda: _fg_submit(lambda: src.entities(text)))
    fi = _IAPD.get(key, lambda: _fg_submit(lambda: src.firms(text)))
    _wait([fe, fi], deadline)
    ents, e_state = _value(fe)
    firms, i_state = _value(fi)
    ents, firms = ents or [], firms or []
    if e_state == "error" and i_state == "error":
        raise SearchError(502, "SEC 검색 서버에 연결하지 못했습니다. 잠시 뒤 다시 시도해 주십시오.")
    qn = Name(text)
    adviser = [f for f in firms if registration(f.get("scope"), f.get("sec_number")) in ("sec", "era")]
    primary = {f["crd"]: Name(f["name"]) for f in firms}

    # EDGAR 결과에 대표 이름이 없는 SEC 등록 자문사는 그 이름으로 EDGAR 를 한 번 더 찾는다(짧은 검색어에서 EDGAR 는
    # 개인 보고자·상장사를 먼저 준다). 검색어와 대표 이름이 잘 맞는 자문사부터, 다른 이름으로만 걸린 자문사는 빼고.
    ent_cores = {Name(e["name"]).core for e in ents}
    need = sorted((f for f in adviser if primary[f["crd"]].core not in ent_cores
                   and match_level([primary[f["crd"]]], qn) < MATCH_OTHER),
                  key=lambda f: match_level([primary[f["crd"]]], qn))[:SECONDARY_MAX]
    second = {}
    for f in need:
        core = primary[f["crd"]].core
        second[f["crd"]] = _EDGAR.get(core.lower(), lambda core=core: _fg_submit(lambda: src.entities(core)))
    _wait(second.values(), deadline)
    extra = []
    for f in need:
        found, _ = _value(second[f["crd"]])
        extra += [e for e in found or [] if Name(e["name"]).core == primary[f["crd"]].core]

    cands: dict[str, dict] = {}
    for i, e in enumerate([*ents, *extra]):
        k = f"cik:{int(e['cik'])}"
        if k not in cands:
            c = cands[k] = _blank(k, _clean_name(e["name"]), i)
            c["cik"] = int(e["cik"])
    # 13F 확인: IAPD 자문사와 이름이 같은 법인 → 법인다운 이름 → 이름이 잘 맞는 순서로 맡긴다(한도를 넘긴 것은 뒤에서 이어 간다)
    adviser_cores = {primary[f["crd"]].core for f in adviser}
    order = sorted(cands.values(), key=lambda c: (Name(c["name"]).core not in adviser_cores, not _looks_like_firm(Name(c["name"])),
                                                   match_level([Name(c["name"])], qn), c["_order"]))
    futs = {c["cik"]: _filings_future(src, c["cik"]) for c in order}
    _wait(futs.values(), deadline)
    for c in cands.values():
        _apply_filings(c, futs.get(c["cik"]), today)

    # IAPD 자문사를 EDGAR 법인에 잇는다: 대표 이름이 같으면(법인 형태 표기 차이는 무시) 잇고, 이전·다른 이름은 글자까지 같고
    # 13F 미제출로 확인되지 않은 법인에만 잇는다(예: 'WEITZ WALLACE R & CO' 는 개인 'WEITZ WALLACE R' 과 다르다).
    def link_kind(c, f):
        n = Name(c["name"])
        if n.core == primary[f["crd"]].core:
            return 0
        if c["status"] not in ("no_13f", "notice_only") and any(n.full == Name(a).full for a in f.get("other_names", [])):
            return 1
        return None

    linked = set()
    for f in firms:
        matches = [(k, c) for c in cands.values() if c["crd"] is None and (k := link_kind(c, f)) is not None]
        if matches:
            _, best = min(matches, key=lambda kc: (kc[0], _TIER[kc[1]["status"]], kc[1]["_order"]))
            _link_firm(best, f)
            best["_firm"] = f
            linked.add(f["crd"])
    # EDGAR 법인을 찾지 못한 SEC 등록 자문사도 보여 준다(13F 법인 미확인 표시). 다른 이름으로만 걸린 자문사는 뺀다
    for j, f in enumerate(adviser):
        if f["crd"] in linked or match_level([primary[f["crd"]]], qn) == MATCH_OTHER:
            continue
        k = f"crd:{f['crd']}"
        c = cands[k] = _blank(k, f["name"], 100 + j)
        _link_firm(c, f)
        c["_firm"] = f
        c["status"] = "no_edgar"

    for c in cands.values():  # 대표 이름으로 잰 일치 정도. 다른 이름으로만 맞으면 한 단계 낮추고 그 이름을 알려 준다
        f = c.get("_firm")
        level = match_level([Name(c["name"])] + ([primary[f["crd"]]] if f else []), qn)
        aliases = [a for a in (f or {}).get("other_names", []) if Name(a).core != primary[f["crd"]].core] if f else []
        alias_level = min((match_level([Name(a)], qn) for a in aliases), default=MATCH_OTHER)
        if alias_level + 1 < level:
            level = alias_level + 1
            c["alias"] = next(a for a in aliases if match_level([Name(a)], qn) == alias_level)
        c["match"] = level

    def rank(c):  # 13F 를 내는 법인 → 이름이 잘 맞는 것 → IAPD 와 이어진 것 → 최근 분기가 늦은 것 → 건수가 많은 것
        latest = int((c.get("latest_13f_period") or "0").replace("-", "") or 0)
        return (_TIER[c["status"]], c["match"], c["crd"] is None, -latest, -(c.get("filings_13f") or 0), c["_order"])

    top = sorted(cands.values(), key=rank)[:limit]
    _enrich(src, top)
    out = [_public(c) for c in top]
    pending = any(c["status"] == "pending" for c in out) or "pending" in (e_state, i_state) or any(
        _value(f)[1] == "pending" for f in second.values())
    return {**base, "candidates": out, "pending": pending, "sources": {"edgar": e_state, "iapd": i_state},
            "elapsed_ms": int((time.monotonic() - t0) * 1000)}


# ---------------------------------------------------------------- 최근 점검한 운용사
def _focus(run_id: str, path_of: Callable[[str], Path]) -> dict:
    """실행 기록에서 조사 에이전트가 판정에 쓴 CIK·CRD(파일이 바뀌지 않았으면 다시 읽지 않는다)."""
    try:
        p = Path(path_of(run_id))
        mtime = p.stat().st_mtime
    except Exception:  # noqa: BLE001 - 사라진 기록은 건너뛴다
        return {}
    hit = _focus_cache.get(run_id)
    if hit and hit[0] == mtime:
        return hit[1]
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
        focus = (doc.get("result") or {}).get("focus") or {}
    except (OSError, ValueError):
        focus = {}
    _focus_cache[run_id] = (mtime, focus)
    return focus


def suggestions(runs: list[dict], path_of: Callable[[str], Path], limit: int = 6) -> dict:
    """점검을 마친 운용사(가상 데이터 실행 제외), 운용사마다 최신 점검 한 건과 권고. 네트워크를 쓰지 않는다.
    펀드 모드 점검은 넣지 않는다(펀드 이름이 운용사로 보이고, focus.cik 자리의 숫자는 CIK 가 아니라 시리즈 번호다)."""
    src, today = _source(), date.today()
    picked: dict[str, dict] = {}
    counts: dict[str, int] = {}
    for r in runs:
        if r.get("status") != "completed" or r.get("synthetic") or not r.get("recommendation"):
            continue
        if (r.get("mode") or "manager") == "fund":
            continue
        focus = _focus(r["run_id"], path_of)
        if focus.get("mode") == "fund":  # 실행 목록에 mode 가 없던 기록도 걸러 낸다
            continue
        cik, crd = focus.get("cik"), focus.get("crd")
        key = f"cik:{int(cik)}" if cik else f"name:{Name(r.get('manager') or '').core}"
        counts[key] = counts.get(key, 0) + 1
        prev = picked.get(key)
        if prev is None or (r.get("created_at") or "") > (prev["reviewed_at"] or ""):
            c = _blank(key, r.get("manager") or "", len(picked))
            c.update(cik=int(cik) if cik else None, crd=int(crd) if crd else None, manager=r.get("manager"),
                     recommendation=r["recommendation"], reviewed_at=r.get("created_at"), run_id=r["run_id"],
                     status="ready")
            picked[key] = c
    out = sorted(picked.values(), key=lambda c: c["reviewed_at"] or "", reverse=True)[:limit]
    for c in out:
        c["reviews"] = counts.get(c["key"], 1)
        c["match"] = 0
        if c["cik"]:
            try:
                summary = src.filings(c["cik"], network=False)
            except Exception:  # noqa: BLE001 - 캐시를 읽지 못하면 요약 없이 보여 준다
                summary = None
            if summary:
                c["status"] = status_of(summary, today)
                c.update(filings_13f=summary.get("filings_13f"), filings_13f_complete=summary.get("complete", True),
                         latest_13f_period=summary.get("latest_period"), latest_13f_filed=summary.get("latest_filed"))
                c["_accession"] = summary.get("latest_accession")
                c["name"] = summary.get("name") or c["name"]
    _enrich(src, out)
    return {"suggestions": [_public(c) for c in out]}


# ---------------------------------------------------------------- 현재 특징(선정 논리 작성 도우미)
def _id(raw, what: str, optional: bool = False) -> int | None:
    s = str(raw if raw is not None else "").strip()
    if not s and optional:
        return None
    if not s.isdigit() or not 0 < int(s) < 10**10:
        raise SearchError(400, f"{what} 번호가 올바르지 않습니다.")
    return int(s)


def _r(x, n: int = 4):
    return None if x is None else round(float(x), n)


def _chain(periods: list[str]) -> list[str]:
    """가장 최근 분기에서 거슬러 올라가며 빠짐없이 이어지는 분기(최대 13개, 오래된 순)."""
    chain = periods[-1:]
    for p in reversed(periods[:-1]):
        if len(chain) >= HOLDING_AGE_WINDOW or quarters_between(p, chain[0]) != 1:
            break
        chain.insert(0, p)
    return chain


def _compute_profile(src, cik: int, crd: int | None, quarters: dict, chain: list[str], progress: dict) -> dict:
    data = src.data
    loaded: dict = {}
    for p in reversed(chain):  # 최근 분기부터(회전율·순매매에 필요한 다섯 분기를 먼저)
        try:
            loaded[p] = data.get_quarter_holdings(quarters[p])
        except (ValueError, SecAccessError):
            if not loaded:
                raise SearchError(502, f"최근 분기 13F 보유내역을 읽지 못했습니다({p}).") from None
            break  # 이어지는 구간이 끊긴 곳까지만 쓴다
        progress["done"] = len(loaded)
    chain = [p for p in chain if p in loaded]
    hs = [loaded[p] for p in chain]
    m = portfolio_metrics(hs[-1])
    cmps = [compare(a, b) for a, b in pairwise(hs[-5:])]  # 최근 다섯 분기 → 이어지는 네 번의 분기 비교
    ttm = trailing_turnover(cmps) if len(cmps) == 4 else None
    age = holding_age(hs)
    latest = chain[-1]
    mi = m.get("max_issuer")
    notes = []
    if ttm is None:
        notes.append("최근 4개 분기 회전율은 빠짐없이 이어지는 다섯 분기 보유내역이 있어야 계산합니다.")
    if len(chain) < HOLDING_AGE_WINDOW:
        notes.append(f"보유 기간은 이어지는 {len(chain)}개 분기 안에서 셌습니다.")
    summary = None
    try:
        summary = src.filings(cik, network=False)
    except Exception:  # noqa: BLE001
        summary = None
    adv_now = src.adv([crd]).get(crd) if crd else None
    if crd and adv_now is None:
        notes.append("이 서버의 Form ADV 월간 자료에서 운용자산을 찾지 못했습니다.")
    return {
        "status": "ready",
        "cik": cik, "crd": crd, "name": (summary or {}).get("name"), "period": latest,
        "metrics": {
            "n_equity_positions": {"value": m["n_equity_positions"], "period": latest},
            "top10_weight": {"value": _r(m["top10_weight"]), "period": latest},
            "max_issuer_weight": ({"value": _r(mi["weight"]), "issuer": mi["issuer"], "period": latest} if mi else None),
            "option_rows": {"value": m["option_rows"], "period": latest},
            "equity_value_usd": {"value": round(m["equity_value_usd"]), "period": latest},
            "turnover_ttm": ({"value": _r(ttm["turnover"]), "period_start": ttm["periods"][0],
                              "period_end": ttm["periods"][-1]} if ttm else None),
            "net_flow": [{"period": c["period_new"],
                          "value": _r(c["trade_effect_total_usd"] / c["metrics_old"]["equity_value_usd"])}
                         for c in cmps[-2:] if c["metrics_old"]["equity_value_usd"]],
            "holding_age": ({"value": _r(age["value_weighted_quarters"], 2), "held_4q_share": _r(age["held_4q_share"]),
                             "held_8q_share": _r(age["held_8q_share"]), "period_start": age["period_start"],
                             "period_end": age["period_end"], "quarter_ends": age["quarter_ends"]} if age else None),
        },
        "adv": adv_now,
        "notes": notes,
        "computed_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
    }


def profile(cik_raw, crd_raw=None) -> dict:
    """현재 특징. 끝났으면 {status: 'ready', ...}, 아직 계산 중이면 {status: 'pending', progress: {done, total}}."""
    cik, crd = _id(cik_raw, "CIK"), _id(crd_raw, "CRD", optional=True)
    src = _source()
    try:
        filings = src.data.list_13f_filings(cik)
    except SecAccessError as e:
        if "404" in str(e):
            raise SearchError(404, "SEC EDGAR에서 이 법인의 공시 목록을 찾지 못했습니다.") from None
        raise SearchError(502, "SEC 공시 서버에서 자료를 가져오지 못했습니다. 잠시 뒤 다시 시도해 주십시오.") from None
    quarters = edgar.select_quarter_filings(filings)
    periods = sorted(p for p, i in quarters.items() if i["original"])
    if not periods:
        raise SearchError(404, "이 법인은 13F 보유내역 공시가 없어 현재 특징을 계산할 수 없습니다.")
    key = (cik, crd, periods[-1])
    fut = _PROFILES.get(key)
    if fut is None:
        if not PROFILE_LIMIT.allow():
            raise SearchError(429, "현재 특징 계산 요청이 많습니다. 잠시 뒤 다시 시도해 주십시오.")
        chain = _chain(periods)

        def start():  # 같은 키의 계산이 없을 때 한 번만 불린다
            progress = _PROGRESS[key] = {"done": 0, "total": len(chain)}
            return _PROFILE_POOL.submit(_compute_profile, src, cik, crd, quarters, chain, progress)

        fut = _PROFILES.get(key, start)
    _wait([fut], time.monotonic() + _state["profile_wait"])
    value, state = _value(fut)
    if state == "pending":
        p = _PROGRESS.get(key) or {}
        return {"status": "pending", "cik": cik, "crd": crd, "period": periods[-1],
                "progress": {"done": p.get("done", 0), "total": p.get("total", 0)}}
    if state == "error":
        err = fut.exception()
        if isinstance(err, SearchError):
            raise err
        raise SearchError(502, "SEC 공시 서버에서 보유내역을 가져오지 못했습니다. 잠시 뒤 다시 시도해 주십시오.")
    _PROGRESS.pop(key, None)
    return value
