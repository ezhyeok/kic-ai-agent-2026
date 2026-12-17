"""운용사 찾기: 새 점검 화면의 자동완성, 최근 점검한 운용사, 선정 논리 작성 도우미의 '현재 특징'.

- search(q): 후보를 쓸모 순서로 줄 세운 뒤 자른다. 순서는 묶음 → 이름이 맞는 정도.
    1) 최근 13F 보유내역을 낸 법인(EDGAR 분기 공시 색인 master.idx 의 최근 끝난 두 분기에서 13F-HR·13F-HR/A 를 낸 CIK)
    2) 13F 를 내지 않는 SEC 등록 투자자문사(이 서버의 Form ADV 월간 색인)
    3) 그 밖의 법인·개인(EDGAR 이름 검색)
  묶음 안에서는 이름이 정확히 같거나 낱말 앞부분이 같은 후보가 먼저다. 이름이 같은 정도로 맞는 13F 제출 법인끼리는 큰 기관이
  먼저다(size_step: 분기 색인의 공시 수로 나눈 규모 단계 → Form ADV 자문사와 이어진 법인 → 운용자산). 공식 이름과 다르게 불리는 큰
  기관(Fidelity → FMR LLC, KKR, 국민연금 등)은 널리 쓰는 이름 표(_BRANDS)로 찾고, 그 이름은 정확히 같은 이름으로 센다.
  1)·2)는 메모리의 이름 색인(낱말 정렬 목록, bisect)에서
  찾으므로 짧은 검색어도 SEC 검색의 첫 쪽(10곳)에 갇히지 않는다. 첫 응답은 SEC 에 묻지 않는다: 로컬 색인과 디스크 캐시만 쓰고,
  나머지(EDGAR 이름 검색, 후보별 13F 요약)는 뒤에서 묻고 '확인 중'으로 돌려준다(다음 요청에서 채워진다). 상태는 순서에 쓰지 않아
  확인이 끝나도 후보의 자리는 그대로다. 색인은 처음 한 번 만들고(수 초) 하루에 한 번까지만 다시 확인한다.
  13F 제출 법인 색인을 만들지 못하면 예전 방식(SEC 이름 검색 + 후보별 확인, 시간 한도까지 기다림)으로 찾고 notice 에 알린다.
  후보마다 13F 제출 건수·최근 분기(EDGAR 공시 목록), 규제 기준 운용자산(Form ADV 월간 색인, 없으면 생략), 최근 13F 보고
  총액(표지: 디스크 캐시에 없으면 고를 수 있는 후보만 뒤에서 한 건씩 받는다)을 붙인다. 같은 검색어·같은 법인은 프로세스 안에서
  기억해 다시 묻지 않는다.
- suggestions(runs, path_of): 이 서버에서 점검을 마친 운용사와 최신 권고. 네트워크를 쓰지 않는다.
- profile(cik, crd): 공시로 계산한 지금의 특징. 숫자는 analytics 의 함수가 계산한다(에이전트의 가정 점검과 같은 정의).
  처음에는 최근 13개 분기 보유내역을 읽느라 시간이 걸리므로, 한도 안에 끝나지 않으면 '계산 중'과 진행 정도를 돌려준다.

모든 SEC 요청은 SecClient(요청 간격, 연락처 User-Agent, 디스크 캐시)를 거친다. 화면에 보일 문구는 한국어로만 내보낸다.
"""

from __future__ import annotations

import bisect
import difflib
import gzip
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
from datetime import date, datetime, timedelta, timezone
from itertools import pairwise
from pathlib import Path
from urllib.parse import quote

from . import adv, edgar, iapd, nport
from .analytics import HOLDING_AGE_WINDOW, compare, holding_age, portfolio_metrics, quarters_between, trailing_turnover
from .sec_client import SecAccessError, SecClient
from .sources import SecSource

QUERY_MIN, QUERY_MAX = 2, 60
LIMIT_DEFAULT, LIMIT_MAX = 8, 12
SECONDARY_MAX = 3  # EDGAR 결과에 없는 SEC 등록 자문사를 그 이름으로 EDGAR 에서 다시 찾는 최대 수
STALE_QUARTERS = 4  # 최근 13F 가 기대 분기보다 이만큼 이상 오래되면 '최근 제출 없음'
QUEUE_MAX = 48  # 뒤에서 이어 가는 확인 작업 수 한도(넘으면 새로 맡지 않고 '확인 중'으로 둔다)
FILER_QUARTERS = 2  # '최근 13F 제출 법인'을 정하는 끝난 분기 수
FILER_FILE = "filers_13f_v1.json"  # 분기 색인에서 뽑은 13F 제출 법인 목록(캐시 폴더). 색인 원문은 SecClient 캐시에 있다
LOCAL_REFRESH_S = 24 * 3600  # 로컬 색인(13F 제출 법인, Form ADV 자문사)을 다시 확인하는 간격: 하루에 한 번까지
LOCAL_RETRY_S = 600  # 색인을 만들지 못했으면 이만큼 뒤에 다시 시도한다
MATCH_LOCAL = 3  # 로컬 색인에서 후보로 넣는 일치 정도 상한(3: 검색어 낱말마다 이름 낱말의 앞부분). 4(글자 중간)는 넣지 않는다
SCAN_MAX = 4000  # 검색어 하나로 일치 정도를 따져 보는 로컬 이름 수 한도(두 글자 검색어 대비)
RESPELL_MIN, RESPELL_CUTOFF = 5, 0.8  # 철자가 비슷한 낱말로 다시 찾기: 낱말 길이 하한, 닮은 정도(difflib ratio) 하한
STATUS_DISK_S = 0.08  # 첫 응답에서 디스크 캐시의 13F 요약을 읽는 데 쓰는 시간 한도(넘으면 뒤에서 읽고 '확인 중')
GROUPS = ("filer", "adviser", "other")  # 후보 묶음(순서대로): 최근 13F 제출 법인, SEC 등록 투자자문사, 그 밖의 법인·개인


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
    """EDGAR 검색 결과의 이름에서 끝의 종목 기호 '(AKR)'만 떼고 겹친 빈칸을 하나로 줄인다(공식 이름은 그대로)."""
    return re.sub(r"\s*\([A-Z0-9.\-, ]{1,12}\)\s*$", "", " ".join((raw or "").split()))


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


# ---------------------------------------------------------------- 널리 쓰는 이름(브랜드·약칭·한글 이름)
# 공식 이름과 다르게 불리는 큰 기관의 13F 법인: (CIK, EDGAR 이름, 영문으로 불리는 이름, 한글 이름). 이름 검색으로는 닿지 않거나
# ('KKR' → Kohlberg Kravis Roberts & Co. L.P., 'Fidelity' → FMR LLC) 같은 낱말로 시작하는 작은 법인에 가려지는 곳만 적는다.
# 한글 이름은 SEC 자료에 없으므로 이 표에 있는 곳만 찾는다(빈칸은 무시하고, 앞부분만 쳐도 후보로 보인다).
# CIK 와 이름은 분기 공시 색인(2026년 2·3분기에 13F-HR 을 낸 법인 목록)과 EDGAR 공시 목록으로 확인했다(2026-12-17).
# - Vanguard Group Inc(CIK 102909)는 2026년 1분기 보고부터 13F 통지(13F-NT)만 내고, 같은 분기부터 Vanguard Capital
#   Management 와 Vanguard Portfolio Management 가 보유내역(13F-HR)을 낸다. Pershing Square Capital Management(CIK
#   1336528)는 2026년 2분기 보고부터 통지만 내고, 보유내역은 Pershing Square Inc.(옛 Pershing Square Holdco, CIK 2026053)가 낸다.
# - 색인에 없는 CIK(13F 보유내역을 내지 않는 PIMCO·GIC)는 고를 수 없는 후보로 보여 주고 까닭을 알린다. 이 표의 법인이 13F 를
#   그만 내면 색인에서 빠져 같은 식으로 보이므로, 표가 낡아도 13F 를 내지 않는 법인을 고르게 하지는 않는다.
_BRANDS: tuple[tuple[int, str, tuple[str, ...], tuple[str, ...]], ...] = (
    (315066, "FMR LLC", ("Fidelity", "Fidelity Investments", "Fidelity Management & Research"), ("피델리티",)),
    (902219, "WELLINGTON MANAGEMENT GROUP LLP", ("Wellington", "Wellington Management", "Wellington Management Company"),
     ("웰링턴",)),
    (1422849, "Capital World Investors", ("Capital Group", "The Capital Group", "American Funds"), ("캐피탈그룹", "캐피털그룹")),
    (1422848, "Capital Research Global Investors", ("Capital Group", "The Capital Group", "American Funds"),
     ("캐피탈그룹", "캐피털그룹")),
    (1562230, "Capital International Investors", ("Capital Group", "The Capital Group", "American Funds"),
     ("캐피탈그룹", "캐피털그룹")),
    (80255, "PRICE T ROWE ASSOCIATES INC /MD/", ("T. Rowe Price", "T. Rowe Price Associates", "T. Rowe Price Group"),
     ("티로프라이스", "티로우프라이스")),
    (1399770, "Kohlberg Kravis Roberts & Co. L.P.", ("KKR", "KKR & Co"), ("케이케이알",)),
    (19617, "JPMORGAN CHASE & CO", ("JP Morgan", "JP Morgan Chase", "JPM", "JP Morgan Asset Management"),
     ("JP모건", "JP모간", "제이피모건", "제이피모간")),
    (2012383, "BlackRock, Inc.", ("Black Rock",), ("블랙록",)),
    (2100119, "VANGUARD CAPITAL MANAGEMENT LLC", ("Vanguard Group", "The Vanguard Group"), ("뱅가드",)),
    (2100121, "VANGUARD PORTFOLIO MANAGEMENT LLC", ("Vanguard Group", "The Vanguard Group"), ("뱅가드",)),
    (1608046, "National Pension Service", ("NPS", "National Pension Service of Korea", "Korea National Pension Service"),
     ("국민연금",)),
    (1441689, "Korea Investment CORP", ("KIC", "Korea Investment Corporation"), ("한국투자공사",)),
    (1067983, "BERKSHIRE HATHAWAY INC", (), ("버크셔해서웨이", "버크셔헤서웨이")),
    (1350694, "Bridgewater Associates, LP", (), ("브리지워터", "브릿지워터")),
    (1167557, "AQR CAPITAL MANAGEMENT LLC", ("AQR",), ()),
    (2026053, "PERSHING SQUARE INC.", (), ("퍼싱스퀘어",)),
    (886982, "GOLDMAN SACHS GROUP INC", (), ("골드만삭스",)),
    (895421, "MORGAN STANLEY", (), ("모건스탠리", "모간스탠리")),
    (93751, "STATE STREET CORP", (), ("스테이트스트리트",)),
    (1393818, "Blackstone Inc.", (), ("블랙스톤",)),
    (1527166, "Carlyle Group Inc.", (), ("칼라일",)),
    (1449434, "Apollo Management Holdings, L.P.", ("Apollo", "Apollo Global Management"), ("아폴로",)),
    (1423053, "CITADEL ADVISORS LLC", (), ("시타델",)),
    (38777, "FRANKLIN RESOURCES INC", ("Franklin Templeton", "Franklin Templeton Investments"), ("프랭클린템플턴",)),
    (1086619, "SCHRODER INVESTMENT MANAGEMENT GROUP", ("Schroders",), ("슈로더",)),
    (914208, "Invesco Ltd.", (), ("인베스코",)),
    (1374170, "NORGES BANK", ("NBIM", "Norges Bank Investment Management"), ("노르웨이국부펀드", "노르웨이중앙은행")),
    (1021944, "Temasek Holdings (Private) Ltd", (), ("테마섹",)),
    (919079, "CALIFORNIA PUBLIC EMPLOYEES RETIREMENT SYSTEM", ("CalPERS",), ("캘퍼스",)),
    (1283718, "CANADA PENSION PLAN INVESTMENT BOARD", ("CPPIB", "CPP Investments"), ("캐나다연금",)),
    (1569395, "Mirae Asset Global Investments Co., Ltd.", (), ("미래에셋자산운용",)),
    # 시연용 선정 논리(examples/*_thesis_hypothetical.txt)의 운용사
    (1112520, "AKRE CAPITAL MANAGEMENT LLC", (), ("에이커", "아크레", "애커")),
    (200217, "DODGE & COX", (), ("닷지앤콕스", "닷지앤드콕스", "도지앤콕스")),
    (1036325, "DAVIS SELECTED ADVISERS", ("Davis Advisors",), ("데이비스",)),
    (1034524, "POLEN CAPITAL MANAGEMENT LLC", (), ("폴렌",)),
    (860643, "GARDNER RUSSO & QUINN LLC", (), ("가드너루소",)),
    (883965, "WEITZ INVESTMENT MANAGEMENT, INC.", (), ("와이츠",)),
    # 13F 보유내역을 내지 않는 곳(색인에 없다): PIMCO 는 통지(13F-NT)만 내고, GIC 는 13F 를 내지 않는다
    (1163368, "PACIFIC INVESTMENT MANAGEMENT CO LLC", ("PIMCO",), ("핌코",)),
    (936828, "GIC Private Ltd", ("GIC", "Government of Singapore Investment Corporation"), ("싱가포르투자청",)),
)
BRAND_FUNDS = frozenset({1163368})  # 등록 펀드·ETF 를 운용해 펀드 점검으로 볼 수 있는 곳(13F 가 없을 때 그쪽을 알린다)
_HANGUL = re.compile(r"[\u3131-\u318e\uac00-\ud7a3]")


def _hangul_key(s: str) -> str:
    return re.sub(r"[\s·.,&()\-]+", "", s or "").upper()


_BRAND_NAMES = [(cik, name, [(a, Name(a)) for a in en], [(k, _hangul_key(k)) for k in ko]) for cik, name, en, ko in _BRANDS]


def brand_hits(text: str) -> list[tuple[int, str, int, str]]:
    """널리 쓰는 이름 표에서 맞는 법인: [(일치 정도, 맞은 이름, CIK, EDGAR 이름)], 법인마다 가장 잘 맞은 이름 하나.

    한글이 든 검색어는 한글 이름과 견준다(빈칸 무시): 같으면 0, 그 이름으로 시작하면 1('국민연금공단'), 그 이름의 앞부분이면 2(치는 중).
    영문은 match_level 그대로(MATCH_LOCAL 까지).
    """
    out = []
    if _HANGUL.search(text or ""):
        q = _hangul_key(text)
        if len(q) < QUERY_MIN:
            return []
        for cik, name, _, ko in _BRAND_NAMES:
            got = [(0 if q == key else 1 if q.startswith(key) else 2, shown) for shown, key in ko
                   if q.startswith(key) or key.startswith(q)]
            if got:
                level, shown = min(got)
                out.append((level, shown, cik, name))
        return out
    qn = Name(text)
    if not qn.full:
        return []
    for cik, name, en, _ in _BRAND_NAMES:
        got = [(match_level([n], qn), i) for i, (_, n) in enumerate(en)]
        if got and min(got)[0] <= MATCH_LOCAL:
            level, i = min(got)
            out.append((level, en[i][0], cik, name))
    return out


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
    notices = [periods[i] for i, f in enumerate(forms) if f.startswith("13F-NT") and periods[i]]
    return {
        "name": sub.get("name"),
        "filings_13f": len(hr),
        # 공시 목록이 여러 쪽으로 나뉘어 있으면(오래되고 공시가 많은 법인) 첫 쪽만 센 하한이다
        "complete": not filings.get("files"),
        "notices_13f": sum(1 for f in forms if f.startswith("13F-NT")),
        "latest_notice_period": max(notices) if notices else None,
        "latest_period": periods[latest] if latest is not None else None,
        "latest_filed": dates[latest] if latest is not None else None,
        "latest_accession": accs[latest] if latest is not None else None,
    }


def status_of(summary: dict | None, today: date | None = None) -> str:
    """ready(점검 가능) / stale(최근 제출 없음, 고를 수는 있음) / notice_only(통지만 제출) / no_13f(미제출).

    보유내역 보고를 내다가 통지로 바꾼 법인(마지막 통지의 분기가 마지막 보유내역 보고보다 뒤)도 notice_only 다: 그 뒤의 보유내역은 다른
    운용사의 보고에 들어 있다(예: 2026년의 Vanguard Group Inc, Pershing Square Capital Management).
    """
    if not summary or not summary.get("filings_13f"):
        return "notice_only" if summary and summary.get("notices_13f") else "no_13f"
    latest = summary.get("latest_period")
    if latest and (summary.get("latest_notice_period") or "") > latest:
        return "notice_only"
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


def load_13f_filers(client: SecClient, today: date | None = None) -> dict:
    """최근 끝난 분기 FILER_QUARTERS 개의 EDGAR 분기 공시 색인에서 13F 보유내역 보고(13F-HR, 13F-HR/A)를 낸 법인.

    반환: {quarters, sources[{url, fetched_at, final}], built_at, filers: {CIK(문자): [이름, 마지막 제출일, 그 기간 전체 공시 수]}}.
    색인 원문(분기당 약 4MB gzip)은 SecClient 로 받는다(요청 간격, User-Agent, 디스크 캐시). 분기가 끝난 다음 날 뒤에 받은 색인은
    마지막 판이라 다시 받지 않고, 그 전에 받은 것은 받은 지 하루가 지나면 다시 받는다(nport.get_fresh). 뽑은 목록은 캐시 폴더의
    FILER_FILE 에 두어, 같은 분기들이고 모두 마지막 판이면 원문을 다시 읽지 않는다.
    """
    quarters = edgar.complete_quarters(today, FILER_QUARTERS)
    tags = [f"{y}Q{q}" for y, q in quarters]
    path = Path(client.cache_dir) / FILER_FILE
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = None
    if saved and saved.get("quarters") == tags and saved.get("sources") and all(s.get("final") for s in saved["sources"]):
        return saved
    found: dict[int, tuple[str, str]] = {}
    counts: dict[int, int] = {}
    sources = []
    for year, qtr in quarters:
        url = edgar.FULL_INDEX.format(year=year, qtr=qtr)
        final_after = (edgar.quarter_last_day(year, qtr) + timedelta(days=1)).isoformat()
        got = nport.get_fresh(client, url, newer_than=final_after, binary=True)
        with gzip.open(got.path, "rt", encoding="utf-8", errors="replace") as fh:
            part, part_counts = edgar.scan_form_index(fh)
        for cik, (name, filed) in part.items():
            if cik not in found or filed >= found[cik][1]:
                found[cik] = (name, filed)
        for cik, n in part_counts.items():
            counts[cik] = counts.get(cik, 0) + n
        sources.append({"url": url, "fetched_at": got.fetched_at, "final": got.fetched_at[:10] > final_after})
    if not found:
        raise SecAccessError(f"분기 공시 색인에서 13F 보유내역 보고를 찾지 못함: {', '.join(tags)}")
    out = {"version": 1, "quarters": tags, "forms": list(edgar.HOLDINGS_FORMS), "sources": sources,
           "built_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
           "filers": {str(cik): [name, filed, counts.get(cik, 0)] for cik, (name, filed) in found.items()}}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.part")
        tmp.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass  # 목록을 저장하지 못해도 이번에는 쓴다(다음에 다시 뽑는다)
    return out


def adv_firms(cache_dir: str | Path) -> dict | None:
    """이 서버의 Form ADV 월간 색인(adv.py 의 SQLite)에서 가장 최근 파일의 SEC 등록 투자자문사 전체(이름 찾기·운용자산).

    색인이 없으면 None(받거나 만들지 않는다). 읽기 전용으로 연다. 반환: {file_id, file_date, firms[{crd, name, legal_name,
    sec_number, aum_usd, accounts, employees, adv_filing_date}]}.
    """
    path = Path(cache_dir) / f"adv_reports_v{adv._INDEX_VERSION}.sqlite"
    if not path.exists():
        return None
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2)
    except sqlite3.Error:
        return None
    try:
        row = con.execute("SELECT id, file_date, columns FROM files WHERE usable = 1 ORDER BY file_date DESC LIMIT 1").fetchone()
        if not row:
            return None
        file_id, file_date, columns = row
        names = json.loads(columns)

        def col(pattern: str) -> int | None:
            return next((i for i, n in enumerate(names) if re.fullmatch(pattern, n)), None)

        at = {"name": col(r"Primary Business Name"), "legal": col(r"Legal Name"), "sec": col(r"SEC\s*#"),
              "aum": col(r"5F\(2\)\(c\)"), "accounts": col(r"5F\(2\)\(f\)"), "employees": col(r"5A"),
              "filed": col(r"Latest ADV Filing Date")}
        firms = []
        for crd, data in con.execute("SELECT crd, data FROM firms WHERE file = ?", (file_id,)):
            values = json.loads(zlib.decompress(data))

            def get(k, values=values):
                i = at[k]
                return values[i] if i is not None and i < len(values) else ""

            name = get("name") or get("legal")
            if not name:
                continue
            firms.append({"crd": int(crd), "name": name, "legal_name": get("legal"), "sec_number": get("sec"),
                          "aum_usd": adv._number(get("aum")), "accounts": adv._number(get("accounts")),
                          "employees": adv._number(get("employees")), "adv_filing_date": get("filed") or None})
        return {"file_id": file_id, "file_date": file_date, "firms": firms}
    except (sqlite3.Error, ValueError, zlib.error):
        return None
    finally:
        con.close()


class SecSearchSource:
    """실제 SEC EDGAR·IAPD. 테스트는 같은 메서드를 가진 가짜 소스를 넣는다(set_source)."""

    def __init__(self, client: SecClient | None = None):
        self.client = client or SecClient()  # EDGAR 이름 검색(efts.sec.gov)
        same = {"user_agent": self.client.user_agent, "cache_dir": self.client.cache_dir}
        offline = self.client.offline
        # SecClient 하나는 요청을 하나씩 보낸다(받는 동안 잠금을 쥔다). 자동완성이 오래 받는 작업(분기 색인, 보유내역) 뒤에 줄 서지
        # 않도록 쓰임새마다 클라이언트를 따로 둔다. 요청 시작 간격(초당 10회 미만)은 모든 클라이언트가 캐시 폴더의 파일 하나로
        # 함께 지킨다(잠금은 간격을 재는 동안만 쥔다). IAPD(api.adviserinfo.sec.gov)는 EDGAR 이름 검색과 동시에 묻는다.
        self.iapd_client = SecClient(**same, offline=offline)
        self.status_client = SecClient(**same, offline=offline)  # 후보별 공시 목록(data.sec.gov submissions)
        self.index_client = SecClient(**same, offline=offline)  # 분기 공시 색인(www.sec.gov full-index)
        # 디스크 캐시에 있는 것만 읽는 클라이언트(같은 캐시 폴더, 네트워크를 쓰지 않음)
        self.cached = SecClient(**same, offline=True)
        self.data = SecSource(SecClient(**same, offline=offline))  # 현재 특징(profile) 계산용 데이터 소스

    def entities(self, q: str, *, network: bool = True) -> list[dict] | None:
        """EDGAR 이름 검색의 첫 쪽(최대 10곳). network=False 면 디스크 캐시에 있을 때만(없으면 None)."""
        try:
            found = edgar.search_entities(self.client if network else self.cached, q, limit=10)
        except SecAccessError:
            if network:
                raise
            return None
        return [{"cik": e.cik, "name": e.name} for e in found]

    def firms(self, q: str, *, network: bool = True) -> list[dict] | None:
        """IAPD 투자자문사 검색(최대 10곳). network=False 면 디스크 캐시에 있을 때만(없으면 None)."""
        try:
            data = (self.iapd_client if network else self.cached).get(iapd.SEARCH.format(q=quote(q), n=10)).json()
        except SecAccessError:
            if network:
                raise
            return None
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

    def filings(self, cik: int, *, network: bool = True, newer_than: str | None = None) -> dict | None:
        """13F 요약과 공시 목록을 받은 시각(fetched_at). network=False 면 디스크 캐시에 있을 때만(없으면 None).

        newer_than(날짜, 분기 색인에 있는 이 법인의 마지막 13F 제출일): 캐시가 그날 뒤에 받은 것이 아니고 받은 지 하루가
        지났으면 다시 받는다(nport.get_fresh). 오래전에 받아 둔 공시 목록이 최근 제출을 빠뜨리지 않게.
        """
        url = edgar.SUBMISSIONS.format(cik=cik)
        try:
            if not network:
                got = self.cached.get(url)
            elif newer_than:
                got = nport.get_fresh(self.status_client, url, newer_than=newer_than)
            else:
                got = self.status_client.get(url)
        except SecAccessError:
            if network:
                raise
            return None
        return {**summarize_13f(got.json()), "fetched_at": got.fetched_at}

    def filer_list(self) -> dict:
        """최근 13F 제출 법인(분기 공시 색인). 처음에는 색인을 받느라 수 초 걸린다."""
        return load_13f_filers(self.index_client)

    def adviser_list(self) -> dict | None:
        """SEC 등록 투자자문사 전체(이 서버의 Form ADV 월간 색인). 색인이 없으면 None."""
        return adv_firms(self.client.cache_dir)

    def cover_total(self, cik: int, accession: str, filing_date: str) -> float | None:
        """최근 13F 표지의 보고 총액(달러). 표지가 디스크 캐시에 있을 때만 읽는다(보유내역을 받지 않는다).

        보유내역 표도 캐시에 있으면 그 표로 금액 단위를 판단한다(2023년 이후에도 천 달러로 적은 공시 등, edgar.cover_total_usd).
        """
        filing = edgar.Filing13F(cik=cik, form="13F-HR", accession=accession, filing_date=filing_date, period="")
        try:
            return edgar.cover_total_usd(self.cached, filing)
        except Exception:  # noqa: BLE001 - 캐시에 없거나(SecAccessError) 깨진 표지는 건너뛴다
            return None

    def fetch_cover(self, cik: int, accession: str, filing_date: str) -> float | None:
        """최근 13F 표지(primary_doc.xml 한 건)를 SEC 에서 받아 보고 총액(달러)을 읽는다. 보유내역 표는 받지 않는다.
        같은 접수번호의 표지는 바뀌지 않으므로 한 번 받으면 디스크 캐시에서 읽는다(cover_total)."""
        filing = edgar.Filing13F(cik=cik, form="13F-HR", accession=accession, filing_date=filing_date, period="")
        self.status_client.get(edgar._filing_base(filing) + edgar.PRIMARY_DOC)
        return edgar.cover_total_usd(self.cached, filing)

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


def _bg_submit(fn: Callable, *, wait_fg: bool = True) -> Future | None:
    """뒤에서 돌릴 확인 작업. 밀린 작업이 한도를 넘으면 맡지 않는다(None).
    wait_fg: 앞의 이름 검색이 끝날 때까지 기다린다(예전 방식). 로컬 색인으로 찾을 때는 후보의 13F 확인이 더 급해 기다리지 않는다."""
    with _fg:
        if _counts["bg"] >= QUEUE_MAX:
            return None
        _counts["bg"] += 1

    def run():
        try:
            if wait_fg:
                with _fg:
                    _fg.wait_for(lambda: _counts["fg"] == 0, timeout=3.0)
            return fn()
        finally:
            with _fg:
                _counts["bg"] -= 1

    return _BG_POOL.submit(run)


def _done(value) -> Future:
    """이미 가진 값(디스크 캐시에서 읽은 것)을 기억해 두는 데 쓰는 끝난 Future."""
    fut: Future = Future()
    fut.set_result(value)
    return fut


_state: dict = {"source": None, "budget": float(os.environ.get("DILIGENT_SEARCH_BUDGET_S", "1.5")),
                "profile_wait": float(os.environ.get("DILIGENT_PROFILE_WAIT_S", "8"))}
_EDGAR = _Memo(512, 30 * 60)  # 검색어(소문자) → EDGAR 법인 목록
_IAPD = _Memo(512, 30 * 60)  # 검색어(소문자) → IAPD 자문사 목록
_FILINGS = _Memo(4096, 30 * 60)  # CIK(예전 방식) 또는 ("local", CIK, 분기 색인의 마지막 13F 제출일) → 13F 요약
_COVERS = _Memo(4096, 12 * 3600, error_ttl=600.0)  # (CIK, 접수번호) → 최근 13F 표지의 보고 총액(달러). 표지는 바뀌지 않는다
_PROFILES = _Memo(128, 12 * 3600, error_ttl=20.0)  # (CIK, CRD, 최근 분기) → 현재 특징
_PROGRESS: dict = {}
SEARCH_LIMIT = RateLimit(20, 2.0)
PROFILE_LIMIT = RateLimit(4, 0.1)
_focus_cache: dict[str, tuple[float, dict]] = {}


def set_source(source=None, *, budget: float | None = None, profile_wait: float | None = None) -> None:
    """데이터 소스를 바꾸고(테스트용 가짜 소스) 기억해 둔 결과와 한도, 로컬 색인을 모두 비운다."""
    _state["source"] = source
    if budget is not None:
        _state["budget"] = budget
    if profile_wait is not None:
        _state["profile_wait"] = profile_wait
    for memo in (_EDGAR, _IAPD, _FILINGS, _COVERS, _PROFILES):
        memo.clear()
    _PROGRESS.clear()
    _focus_cache.clear()
    for lim in (SEARCH_LIMIT, PROFILE_LIMIT):
        lim._tokens, lim._at = lim.capacity, time.monotonic()
    with _LOCAL_LOCK:
        _local.update(src=None, index=None, future=None, failed_at=None, next_check=0.0)


def _source():
    if _state["source"] is None:
        _state["source"] = SecSearchSource()
    return _state["source"]


# ---------------------------------------------------------------- 로컬 이름 색인(첫 응답은 SEC 에 묻지 않는다)
class NameIndex:
    """이름 앞부분으로 찾는 메모리 색인. 이름마다 낱말(끝의 법인 형태를 뗀 core 의 낱말)을 (낱말, 번호)로 정렬해 두고, 검색어
    낱말과 앞부분이 같은 낱말의 범위를 bisect 로 찾는다. items[i] 는 후보 한 곳, names[i] 는 그 이름들(대표 이름이 먼저)."""

    def __init__(self, items: list[dict], names: list[list[str]]):
        self.items = items
        self.names = [[Name(n) for n in ns if n] for ns in names]
        pairs = sorted({(w, i) for i, ns in enumerate(self.names) for n in ns for w in n.core.split()})
        self._words = [w for w, _ in pairs]
        self._ids = [i for _, i in pairs]
        self.by_core: dict[str, list[int]] = {}
        for i, ns in enumerate(self.names):
            for n in ns:
                if i not in self.by_core.setdefault(n.core, []):
                    self.by_core[n.core].append(i)

    def find(self, q: Name) -> list[tuple[int, int]]:
        """[(일치 정도, 번호)]: 검색어 낱말마다 앞부분이 같은 낱말을 가진 이름 가운데 일치 정도가 MATCH_LOCAL 이하인 것."""
        ids: set[int] | None = None
        for x in sorted(set(q.core.split()), key=len, reverse=True):  # 긴 낱말이 범위가 좁다
            lo = bisect.bisect_left(self._words, x)
            hi = bisect.bisect_left(self._words, x + "\uffff", lo)
            got = set(self._ids[lo:hi])
            ids = got if ids is None else ids & got
            if not ids:
                return []
        out = []
        for i in sorted(ids or ())[:SCAN_MAX]:
            level = match_level(self.names[i], q)
            if level <= MATCH_LOCAL:
                out.append((level, i))
        return out


class LocalIndex:
    """최근 13F 제출 법인(분기 공시 색인)과 SEC 등록 투자자문사(Form ADV 월간 색인)의 이름 색인, 둘을 잇는 표, 검색어별 기억."""

    HITS_MAX = 256  # 검색어별 로컬 일치 결과를 기억해 두는 수(같은 앞부분을 지웠다 다시 칠 때)

    def __init__(self, filers: dict, advisers: dict | None):
        rows = sorted((int(cik), v) for cik, v in (filers.get("filers") or {}).items())
        self.quarters = list(filers.get("quarters") or [])
        self.filers = NameIndex([{"cik": cik, "name": v[0], "filed": v[1], "rows": v[2] if len(v) > 2 else 0} for cik, v in rows],
                                [[v[0]] for _, v in rows])
        self.filer_at = {f["cik"]: i for i, f in enumerate(self.filers.items)}
        firms = sorted((advisers or {}).get("firms") or [], key=lambda a: -(a.get("aum_usd") or 0))
        self.adv_file_date = (advisers or {}).get("file_date")
        self.advisers = NameIndex(firms, [[a["name"]] + ([a["legal_name"]] if a.get("legal_name") not in (None, "", a["name"]) else [])
                                          for a in firms]) if advisers else None
        # 자문사 ↔ 13F 제출 법인: 이름(법인 형태 표기 차이는 무시)이 같으면 한 쌍으로 잇는다. 운용자산이 큰 자문사부터, 같은 이름의
        # 제출 법인이 여럿이면 공시가 많은 쪽과
        self.adviser_of: dict[int, int] = {}  # CIK → 자문사 번호
        self.filer_of: dict[int, int] = {}  # 자문사 번호 → CIK
        for i, names in enumerate(self.advisers.names if self.advisers else []):
            for n in names:
                options = [self.filers.items[j] for j in self.filers.by_core.get(n.core, [])
                           if self.filers.items[j]["cik"] not in self.adviser_of]
                if options:
                    cik = max(options, key=lambda f: (f["rows"], f["filed"]))["cik"]
                    self.adviser_of[cik], self.filer_of[i] = i, cik
                    break
        self._hits: OrderedDict = OrderedDict()
        self._lock = threading.Lock()
        # 철자가 틀린 검색어를 고쳐 볼 낱말: 13F 제출 법인 이름과 널리 쓰는 이름의 낱말(첫 글자별로 나눠 둔다)
        words = set(self.filers._words) | {w for _, _, en, _ in _BRAND_NAMES for _, n in en for w in n.core.split()}
        self.vocab: dict[str, list[str]] = {}
        for w in sorted(words):
            if len(w) >= RESPELL_MIN and w.isalpha():
                self.vocab.setdefault(w[0], []).append(w)

    def respell(self, q: Name) -> str | None:
        """맞는 이름이 하나도 없는 검색어에서, 색인에 없는 낱말을 철자가 가장 비슷한 낱말로 바꾼 검색어(바꿀 것이 없으면 None).
        첫 글자가 같은 낱말끼리만 견준다(수백 개라 1ms 안팎). 예: 'Blakrock' → 'BLACKROCK', 'Welington Management'."""
        out, changed = [], False
        for w in q.core.split():
            near = self.vocab.get(w[:1], []) if w.isalpha() else []
            i = bisect.bisect_left(near, w)
            if len(w) < RESPELL_MIN or (i < len(near) and near[i].startswith(w)) or self.filers.find(Name(w)):
                out.append(w)  # 색인에 있는 낱말(또는 그 앞부분)이거나 고쳐 보기에는 너무 짧다
                continue
            close = difflib.get_close_matches(w, [x for x in near if abs(len(x) - len(w)) <= 2], n=1, cutoff=RESPELL_CUTOFF)
            if not close:
                return None
            out.append(close[0])
            changed = True
        return " ".join(out) if changed else None

    def filer(self, cik: int) -> dict | None:
        i = self.filer_at.get(cik)
        return None if i is None else self.filers.items[i]

    def adviser_by_name(self, n: Name) -> int | None:
        ids = self.advisers.by_core.get(n.core) if self.advisers else None
        return ids[0] if ids else None

    def find(self, q: Name) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
        """(13F 제출 법인 일치, 자문사 일치). 같은 검색어는 기억해 둔 결과를 쓴다."""
        with self._lock:
            hit = self._hits.get(q.full)
            if hit is not None:
                self._hits.move_to_end(q.full)
                return hit
        hit = (self.filers.find(q), self.advisers.find(q) if self.advisers else [])
        with self._lock:
            self._hits[q.full] = hit
            while len(self._hits) > self.HITS_MAX:
                self._hits.popitem(last=False)
        return hit


_INDEX_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="manager-index")
_LOCAL_LOCK = threading.Lock()
# src: 색인을 만든 소스, index: LocalIndex, future: 만드는 중인 작업, failed_at: 마지막 실패 시각, next_check: 다시 확인할 시각
_local: dict = {"src": None, "index": None, "future": None, "failed_at": None, "next_check": 0.0}


def _build_local(src) -> LocalIndex:
    try:
        index = LocalIndex(src.filer_list(), src.adviser_list() if hasattr(src, "adviser_list") else None)
    except BaseException:
        with _LOCAL_LOCK:
            if _local["src"] is src:
                now = time.monotonic()
                _local.update(failed_at=now, next_check=now + LOCAL_RETRY_S)
        raise
    with _LOCAL_LOCK:
        if _local["src"] is src:
            _local.update(index=index, failed_at=None, next_check=time.monotonic() + LOCAL_REFRESH_S)
    return index


def _local_index(src, *, start: bool = True) -> tuple[LocalIndex | None, str | None]:
    """(색인, 없을 때의 까닭 'building' | 'unavailable'). 없거나 확인할 때가 되면(하루, 분기가 바뀜) 뒤에서 만든다.
    다시 만드는 동안과 다시 만들지 못했을 때는 가진 색인을 그대로 쓴다."""
    if not hasattr(src, "filer_list"):
        return None, "unavailable"
    now = time.monotonic()
    with _LOCAL_LOCK:
        if _local["src"] is not src:
            _local.update(src=src, index=None, future=None, failed_at=None, next_check=0.0)
        index, fut = _local["index"], _local["future"]
        running = fut is not None and not fut.done()
        due = now >= _local["next_check"]
        if (index is not None and not due and index.quarters
                and index.quarters != [f"{y}Q{q}" for y, q in edgar.complete_quarters(None, FILER_QUARTERS)]):
            due = _local["failed_at"] is None or now - _local["failed_at"] >= LOCAL_RETRY_S  # 새 분기가 끝났다
        if start and due and not running:
            _local["future"] = _INDEX_POOL.submit(_build_local, src)
            running = True
    if index is not None:
        return index, None
    return None, "building" if running else "unavailable"


def warm_up() -> None:
    """서버를 켤 때 부른다: 로컬 색인을 뒤에서 만들어 첫 검색이 기다리지 않게 한다(처음에는 분기 색인을 받는다)."""
    try:
        _local_index(_source())
    except Exception:  # noqa: BLE001 - 미리 만들지 못해도 첫 검색에서 다시 시도한다
        pass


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
    if not summary:  # 공시 목록이 비어 있다(13F 를 낸 적이 없는 법인)
        c["status"] = "no_13f"
        return
    c["status"] = status_of(summary, today)
    c.update(filings_13f=summary.get("filings_13f"), filings_13f_complete=summary.get("complete", True),
             latest_13f_period=summary.get("latest_period"), latest_13f_filed=summary.get("latest_filed"))
    c["_accession"] = summary.get("latest_accession")
    if summary.get("name"):
        c["name"] = " ".join(summary["name"].split())  # EDGAR 의 현재 공식 이름(검색 색인보다 최신). 겹친 빈칸만 줄인다


SIZE_STEPS = (10, 32, 100, 316)  # 분기 공시 색인의 공시 수로 나눈 규모 단계의 경계(반 자릿수 간격)


def size_step(rows: int) -> int:
    """13F 제출 법인의 규모 단계(0~4). 로컬 색인에는 13F 보고 총액이 없어, 최근 두 분기에 EDGAR 에 낸 공시 수로 가늠한다: 주식을 많이
    가진 큰 기관은 대량보유 보고(13G·13D)와 정정 공시가 많고, 작은 자문사는 분기마다 13F 한두 건뿐이라 대부분 0 단계다. 같은 낱말로
    시작하는 작은 자문사가 큰 제출 법인을 가리지 않게 하는 데만 쓰므로 단계로만 나눈다(공시 한두 건 차이로 순서를 바꾸지 않는다).
    후보마다의 실제 13F 보고 총액은 표지에서 읽어 따로 보여 준다(value_13f_usd)."""
    return bisect.bisect_right(SIZE_STEPS, rows or 0)


def _blank(key: str, name: str, order: int) -> dict:
    return {"key": key, "name": name, "group": None, "cik": None, "crd": None, "sec_number": None, "iapd_name": None,
            "registration": None, "has_disclosures": None, "status": "pending", "selectable": False,
            "filings_13f": None, "filings_13f_complete": None, "latest_13f_period": None, "latest_13f_filed": None,
            "value_13f_usd": None, "aum_usd": None, "aum_date": None, "aum_file_date": None, "accounts": None,
            "employees": None, "match": MATCH_OTHER, "alias": None, "size_step": None, "_order": order}


def _link_firm(c: dict, f: dict) -> None:
    c.update(crd=f["crd"], sec_number=f.get("sec_number") or None, iapd_name=f["name"],
             registration=registration(f.get("scope"), f.get("sec_number")), has_disclosures=f.get("has_disclosures"))


def _link_adviser(c: dict, a: dict, file_date: str | None) -> None:
    """Form ADV 월간 색인의 SEC 등록 투자자문사를 후보에 붙인다(운용자산·계좌·직원 수는 그 파일의 값)."""
    c.update(crd=a["crd"], sec_number=a.get("sec_number") or None, iapd_name=a["name"],
             registration=registration("ACTIVE", a.get("sec_number")), aum_usd=a.get("aum_usd"),
             aum_date=a.get("adv_filing_date") or file_date, aum_file_date=file_date, accounts=a.get("accounts"),
             employees=a.get("employees"))
    c["_adv"] = a


def _cover_future(src, cik: int, accession: str, filed: str, fetch: bool) -> Future | None:
    """최근 13F 표지의 보고 총액: 기억해 둔 것 → 디스크 캐시 → (fetch 면) 뒤에서 SEC 에 표지 한 건을 묻는다. 없으면 None."""
    key = (cik, accession)
    fut = _COVERS.get(key)
    if fut is None:
        value = src.cover_total(cik, accession, filed)
        if value is not None:
            fut = _COVERS.get(key, lambda: _done(value))
        elif fetch and hasattr(src, "fetch_cover"):
            fut = _COVERS.get(key, lambda: _bg_submit(lambda: src.fetch_cover(cik, accession, filed), wait_fg=False))
    return fut


def _enrich(src, cands: list[dict]) -> bool:
    """규제 기준 운용자산(로컬 색인)과 최근 13F 보고 총액(표지)을 붙인다. 운용자산은 네트워크를 쓰지 않는다. 표지는 캐시에 없으면
    고를 수 있는 후보에 한해 뒤에서 받고 기다리지 않는다(다음 요청에서 채워진다). 반환: 아직 받는 중인 표지가 있는지."""
    for crd, a in src.adv([c["crd"] for c in cands if c.get("crd") and c.get("aum_usd") is None]).items():
        for c in cands:
            if c.get("crd") == crd:
                c.update(aum_usd=a.get("aum_usd"), aum_date=a.get("adv_filing_date") or a.get("file_date"),
                         aum_file_date=a.get("file_date"), accounts=a.get("accounts"), employees=a.get("employees"))
    waiting = False
    for c in cands:
        if c.get("_accession") and c.get("latest_13f_filed") and c.get("cik"):
            fut = _cover_future(src, c["cik"], c["_accession"], c["latest_13f_filed"], c["status"] in ("ready", "stale"))
            value, state = _value(fut) if fut is not None else (None, "none")
            c["value_13f_usd"] = value
            waiting = waiting or state == "pending"
    return waiting


def _public(c: dict) -> dict:
    c["selectable"] = c["status"] in SELECTABLE
    return {k: v for k, v in c.items() if not k.startswith("_")}


def search(q: str, limit: int | str = LIMIT_DEFAULT) -> dict:
    """운용사 후보. 반환: {query, candidates[], pending, sources{edgar, iapd}, notice, elapsed_ms}.

    후보마다 group(filer: 최근 13F 제출 법인, adviser: 13F 를 내지 않는 SEC 등록 투자자문사, other: 그 밖의 법인·개인)이
    붙고 그 순서로 온다. 예전 방식으로 찾았으면 group 은 None 이다. 널리 쓰는 이름(_BRANDS)으로 맞은 후보는 alias 에 그 이름이
    들어 있다. 13F 제출 법인 후보에는 size_step(규모 단계 0~4)이 붙는다. spelling: 맞는 이름이 없어 철자가 비슷한 이름으로
    찾았을 때 {typed, used}. adviser_rival: 이름이 가장 잘 맞는 '13F 를 내지 않는 SEC 등록 자문사'({name, match, aum_usd}, 없으면 None).
    notice: 'english'(영문 이름이 아니고 널리 쓰는 한글 이름도 아님),
    'filer_index_building'(13F 제출 법인 색인을 처음 만드는 중이라 예전 방식으로 찾음, pending 이 켜져 다시 물으면 바뀜),
    'filer_index_unavailable'(색인을 만들지 못해 예전 방식으로 찾음).
    """
    t0 = time.monotonic()
    text = _query_text(q)
    try:
        limit = max(1, min(int(limit), LIMIT_MAX))
    except (TypeError, ValueError):
        limit = LIMIT_DEFAULT
    base = {"query": text, "candidates": [], "pending": False, "sources": {"edgar": "ok", "iapd": "ok"}, "notice": None}
    # SEC 자료는 영문 이름만 쓴다. 한글 이름은 널리 쓰는 이름 표(_BRANDS)에 있는 곳만 찾는다
    if (_HANGUL.search(text) or not re.search(r"[A-Za-z0-9]", text)) and not brand_hits(text):
        return {**base, "notice": "english", "elapsed_ms": 0}
    src, today = _source(), date.today()
    local, why = _local_index(src)
    if local is None and why == "building":  # 디스크에서 다시 만드는 중이면 곧 끝난다(처음 받을 때만 수 초)
        with _LOCAL_LOCK:
            fut = _local["future"]
        _wait([fut], t0 + _state["budget"])
        local, why = _local_index(src, start=False)
    if local is not None:
        return _search_local(src, local, text, limit, t0, today, base)
    out = _search_by_name(src, text, limit, t0, today, base)
    out["notice"] = "filer_index_building" if why == "building" else "filer_index_unavailable"
    out["pending"] = out["pending"] or why == "building"
    return out


def _lookup_now(memo: _Memo, key: str, call: Callable[[bool], list | None]) -> tuple[list, str]:
    """이름 검색 결과를 기다리지 않고 얻는다: 기억해 둔 것 → 디스크 캐시 → 뒤에서 SEC 에 묻기(요청 한도 안에서).
    (결과, 상태): ok / pending(묻는 중, 다음 요청에서 채워짐) / error / skipped(요청 한도를 넘어 묻지 않음)."""
    fut = memo.get(key)
    if fut is None:
        try:
            cached = call(False)
        except Exception:  # noqa: BLE001 - 캐시를 읽지 못하면 SEC 에 묻는다
            cached = None
        if cached is not None:
            fut = memo.get(key, lambda: _done(cached))
        elif SEARCH_LIMIT.allow():
            fut = memo.get(key, lambda: _fg_submit(lambda: call(True)))
        else:
            return [], "skipped"
    value, state = _value(fut)
    return value or [], state


def _disk_summary(src, cik: int, newer: str | None) -> dict | None:
    """디스크 캐시에 있는 13F 요약(SEC 에 묻지 않는다). 분기 색인이 알려 준 마지막 13F 제출일(newer) 이전에 받았고 받은 지
    하루가 지난 공시 목록이면 None(뒤에서 다시 받는다: nport.get_fresh 와 같은 기준)."""
    try:
        s = src.filings(cik, network=False)
    except Exception:  # noqa: BLE001 - 캐시를 읽지 못하면 뒤에서 받는다
        return None
    got = (s or {}).get("fetched_at")
    if s is None or (newer and got and got[:10] <= newer and nport._age(got) > nport.LIST_MAX_AGE):
        return None
    return s


def _status_future(src, cik: int, newer: str | None) -> Future | None:
    return _FILINGS.get(("local", cik, newer), lambda: _bg_submit(lambda: src.filings(cik, newer_than=newer), wait_fg=False))


def _statuses(src, cands: list[dict], today: date) -> None:
    """자른 후보마다 13F 요약을 붙인다: 기억해 둔 것 → 디스크 캐시(첫 응답에서 STATUS_DISK_S 까지) → 뒤에서 SEC 에 묻기('확인 중').
    분기 색인에 있는 법인은 그 마지막 13F 제출일 뒤에 받은 공시 목록만 그대로 쓴다."""
    disk_until = time.monotonic() + STATUS_DISK_S
    for c in cands:
        if not c.get("cik"):
            continue
        cik, newer = c["cik"], (c.get("_filer") or {}).get("filed")
        fut = _FILINGS.get(("local", cik, newer))
        if fut is None and time.monotonic() < disk_until:
            summary = _disk_summary(src, cik, newer)
            if summary is not None:
                fut = _FILINGS.get(("local", cik, newer), lambda s=summary: _done(s))
        if fut is None:
            fut = _status_future(src, cik, newer)
        _apply_filings(c, fut, today)


def _search_local(src, local: LocalIndex, text: str, limit: int, t0: float, today: date, base: dict, *, respell: bool = True) -> dict:
    """로컬 색인으로 후보를 모아 줄 세우고 자른 뒤 13F 요약을 붙인다. SEC 에 묻는 일은 뒤에서 하고 기다리지 않는다.
    맞는 이름이 하나도 없으면 철자가 비슷한 낱말로 한 번 다시 찾는다(spelling: {typed, used}). 그 후보는 이름이 분명히 맞는 것으로
    세지 않는다(match 2 이상): 담당자가 보고 고른다."""
    qn, key = Name(text), text.lower()
    korean = bool(_HANGUL.search(text))  # 한글 이름: 널리 쓰는 이름 표로만 찾는다(SEC 이름 색인·EDGAR 이름 검색은 영문뿐)
    filer_hits, adviser_hits = ([], []) if korean else local.find(qn)
    cands: dict[str, dict] = {}

    def add_filer(f: dict) -> dict:
        k = f"cik:{f['cik']}"
        if k not in cands:
            c = cands[k] = _blank(k, f["name"], len(cands))
            c.update(cik=f["cik"], group="filer", size_step=size_step(f["rows"]))
            c["_filer"] = f
            i = local.adviser_of.get(f["cik"])
            if i is not None:
                _link_adviser(c, local.advisers.items[i], local.adv_file_date)
        return cands[k]

    def add_adviser(k: str, name: str) -> dict:
        c = cands[k] = _blank(k, name, len(cands))
        c["group"], c["status"] = "adviser", "no_edgar"  # 같은 이름의 최근 13F 제출 법인이 없다
        return c

    def add_known(cik: int, name: str) -> dict:
        """널리 쓰는 이름 표의 법인인데 최근 13F 제출 법인 색인에 없다(13F 보유내역을 내지 않거나 그만 낸 곳). 같은 이름의 SEC 등록
        자문사가 있으면 그 후보에 CIK 를 붙이고, 없으면 그 밖의 법인으로 둔다. 13F 상태는 다른 후보처럼 공시 목록으로 확인한다."""
        got = next((c for c in cands.values() if c["cik"] == cik), None)
        if got is not None:
            return got
        i = local.adviser_by_name(Name(name))
        if i is not None and i not in local.filer_of:
            a = local.advisers.items[i]
            c = cands.get(f"crd:{a['crd']}") or add_adviser(f"crd:{a['crd']}", a["name"])
            if c["crd"] is None:
                _link_adviser(c, a, local.adv_file_date)
            c.update(cik=cik, status="pending")
            return c
        c = cands[f"cik:{cik}"] = _blank(f"cik:{cik}", name, len(cands))
        c.update(cik=cik, group="other")
        return c

    for level, shown, cik, name in brand_hits(text):  # 널리 쓰는 이름(브랜드·약칭·한글)으로 맞은 법인
        c = add_filer(local.filer(cik)) if local.filer(cik) else add_known(cik, name)
        c["_brand"] = (level, shown)
        if cik in BRAND_FUNDS:
            c["funds"] = True
    for _, i in filer_hits:
        add_filer(local.filers.items[i])
    for _, i in adviser_hits:
        if i in local.filer_of:  # 13F 를 내는 자문사: 제출 법인 후보 하나로 합친다
            add_filer(local.filer(local.filer_of[i]))
            continue
        a = local.advisers.items[i]
        if f"crd:{a['crd']}" not in cands:
            _link_adviser(add_adviser(f"crd:{a['crd']}", a["name"]), a, local.adv_file_date)

    # 13F 제출 법인과 자문사로 자리가 차면 EDGAR 이름 검색(개인·일반 회사)은 묻지 않는다
    ents, e_state = ([], "skipped") if korean or len(cands) >= limit else _lookup_now(
        _EDGAR, key, lambda net: src.entities(text, network=net))
    firms, i_state = [], "local"
    if local.advisers is None and not korean:  # Form ADV 월간 색인이 없는 서버: 자문사는 IAPD 검색으로 찾는다
        firms, i_state = _lookup_now(_IAPD, key, lambda net: src.firms(text, network=net))
    for f in firms:
        n = Name(f["name"])
        if registration(f.get("scope"), f.get("sec_number")) not in ("sec", "era") or match_level([n], qn) == MATCH_OTHER:
            continue  # 주 등록·등록 종료, 다른 이름으로만 걸린 자문사는 뺀다
        same = [local.filers.items[j] for j in local.filers.by_core.get(n.core, [])]
        c = add_filer(max(same, key=lambda x: x["rows"])) if same else cands.get(f"crd:{f['crd']}") or add_adviser(f"crd:{f['crd']}", f["name"])
        if c["crd"] is None:
            _link_firm(c, f)
            c["_firm"] = f
    for j, e in enumerate(ents):
        cik, name = int(e["cik"]), _clean_name(e["name"])
        if f"cik:{cik}" in cands:
            cands[f"cik:{cik}"].setdefault("_efts", j)
            continue
        if local.filer(cik) is not None:  # 이름이 아닌 것(종목 기호 등)으로 걸린 13F 제출 법인
            add_filer(local.filer(cik))["_efts"] = j
            continue
        known = next((c for c in cands.values() if c["cik"] == cik), None)
        if known is not None:  # 널리 쓰는 이름으로 이미 넣은 법인(자문사 후보에 CIK 를 붙인 것)
            known.setdefault("_efts", j)
            continue
        n = Name(name)
        twin = next((c for c in cands.values() if c["group"] == "adviser" and c["cik"] is None
                     and Name(c["iapd_name"] or c["name"]).core == n.core), None)
        if twin is not None:  # 이름이 같은 SEC 등록 자문사의 EDGAR 법인: 자문사 후보에 CIK 를 붙인다(후보 자리는 그대로)
            twin.update(cik=cik, status="pending")
            twin["_efts"] = j
            continue
        c = cands[f"cik:{cik}"] = _blank(f"cik:{cik}", name, len(cands))
        c.update(cik=cik, group="other")
        c["_efts"] = j

    if respell and not cands and not korean and "pending" not in (e_state, i_state):
        used = local.respell(qn)
        if used:  # 철자가 비슷한 이름으로 다시 찾는다(한 번만)
            out = _search_local(src, local, used, limit, t0, today, base, respell=False)
            if out["candidates"]:
                for c in out["candidates"]:
                    c["match"] = max(c["match"], 2)
                return {**out, "adviser_rival": None, "spelling": {"typed": text, "used": used}}

    for c in cands.values():  # 대표 이름으로 잰 일치 정도. 다른 이름(법적 이름, IAPD 의 이전 이름)으로만 맞으면 한 단계 낮춘다
        a, f = c.get("_adv") or {}, c.get("_firm") or {}
        primary = [Name(c["name"])] + [Name(x) for x in (a.get("name"), f.get("name")) if x]
        level = MATCH_OTHER if korean else match_level(primary, qn)
        aliases = [x for x in (a.get("legal_name"), *f.get("other_names", [])) if x and all(Name(x).core != p.core for p in primary)]
        alias_level = MATCH_OTHER if korean else min((match_level([Name(x)], qn) for x in aliases), default=MATCH_OTHER)
        if alias_level + 1 < level:
            level = alias_level + 1
            c["alias"] = next(x for x in aliases if match_level([Name(x)], qn) == alias_level)
        brand = c.get("_brand")  # 널리 쓰는 이름은 대표 이름처럼 센다(낮추지 않는다): 'Fidelity' 는 FMR LLC 와 정확히 같은 이름이다
        if brand and brand[0] < level:
            level, c["alias"] = brand
        c["match"] = level

    def rank(c):
        group, aum = GROUPS.index(c["group"]), (c.get("_adv") or {}).get("aum_usd") or 0
        if c["group"] == "filer":  # 규모 단계(큰 기관이 먼저) → 등록 자문사와 이어진 법인(운용자산·조직을 볼 수 있음) → 운용자산
            rows = c["_filer"]["rows"]
            return (group, c["match"], -size_step(rows), c["crd"] is None, -aum, -rows, c["name"].upper())
        if c["group"] == "adviser":
            return (group, c["match"], -aum, c["name"].upper())
        return (group, c["match"], c.get("_efts", len(ents)), c["name"].upper())  # EDGAR 이름 검색이 준 순서

    ranked = sorted(cands.values(), key=rank)
    top = ranked[:limit]
    _statuses(src, top, today)
    waiting = _enrich(src, top)
    out = [_public(c) for c in top]
    pending = any(c["status"] == "pending" for c in out) or "pending" in (e_state, i_state) or waiting
    # 이름이 가장 잘 맞는, 13F 를 내지 않는 SEC 등록 자문사 가운데 운용자산이 가장 큰 곳(자르기 전 목록에서). 낱말 앞부분만 맞는
    # 13F 제출 법인 하나를 그 이름의 운용사로 정해도 되는지 볼 때 쓴다(diligent/resolve.py: 'Samsung' → Samsung C&T)
    advisers = [c for c in ranked if c["group"] == "adviser"]
    rival = min(advisers, key=lambda c: (c["match"], -(c.get("aum_usd") or 0)), default=None)
    return {**base, "candidates": out, "pending": pending, "sources": {"edgar": e_state, "iapd": i_state},
            "adviser_rival": rival and {"name": rival["name"], "match": rival["match"], "aum_usd": rival.get("aum_usd")},
            "elapsed_ms": int((time.monotonic() - t0) * 1000)}


def _search_by_name(src, text: str, limit: int, t0: float, today: date, base: dict) -> dict:
    """예전 방식(13F 제출 법인 색인이 없을 때): SEC 이름 검색 첫 쪽 + IAPD 검색을 합쳐 후보마다 13F 를 확인하고(시간 한도까지
    기다림) 상태 순서로 줄 세운다."""
    key = text.lower()
    korean = bool(_HANGUL.search(text))  # 한글 이름: SEC 이름 검색에 묻지 않고 널리 쓰는 이름 표의 법인만 확인한다
    if not korean and not (_EDGAR.fresh_done(key) and _IAPD.fresh_done(key)) and not SEARCH_LIMIT.allow():
        raise SearchError(429, "검색 요청이 많습니다. 잠시 뒤 다시 시도해 주십시오.")
    deadline = t0 + _state["budget"]
    fe = _done([]) if korean else _EDGAR.get(key, lambda: _fg_submit(lambda: src.entities(text)))
    fi = _done([]) if korean else _IAPD.get(key, lambda: _fg_submit(lambda: src.firms(text)))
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
    brands = {cik: (level, shown) for level, shown, cik, _ in brand_hits(text)}  # 널리 쓰는 이름(브랜드·약칭·한글)으로 맞은 법인
    known = [{"cik": cik, "name": name} for _, _, cik, name in brand_hits(text)]
    for i, e in enumerate([*known, *ents, *extra]):
        k = f"cik:{int(e['cik'])}"
        if k not in cands:
            c = cands[k] = _blank(k, _clean_name(e["name"]), i)
            c["cik"] = int(e["cik"])
            if c["cik"] in BRAND_FUNDS and c["cik"] in brands:
                c["funds"] = True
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
        level = MATCH_OTHER if korean else match_level([Name(c["name"])] + ([primary[f["crd"]]] if f else []), qn)
        aliases = [a for a in (f or {}).get("other_names", []) if Name(a).core != primary[f["crd"]].core] if f else []
        alias_level = min((match_level([Name(a)], qn) for a in aliases), default=MATCH_OTHER)
        if alias_level + 1 < level:
            level = alias_level + 1
            c["alias"] = next(a for a in aliases if match_level([Name(a)], qn) == alias_level)
        brand = brands.get(c["cik"])
        if brand and brand[0] < level:
            level, c["alias"] = brand
        c["match"] = level

    def rank(c):  # 13F 를 내는 법인(오래된 13F 는 뒤) → 이름이 잘 맞는 것 → 최근 분기가 늦은 것 → 건수가 많은 것 → IAPD 와 이어진 것
        latest = int((c.get("latest_13f_period") or "0").replace("-", "") or 0)
        return (_TIER[c["status"]], c["match"], -latest, -(c.get("filings_13f") or 0), c["crd"] is None, c["_order"])

    top = sorted(cands.values(), key=rank)[:limit]
    waiting = _enrich(src, top)
    out = [_public(c) for c in top]
    pending = any(c["status"] == "pending" for c in out) or "pending" in (e_state, i_state) or waiting or any(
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
