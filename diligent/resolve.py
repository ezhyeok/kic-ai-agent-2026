"""목록에서 고르지 않고 적은 운용사 이름 → 13F 를 내는 법인 하나로 정하기. 순서와 묶음은 diligent/search.py 의 것을 그대로 쓴다.

- resolved: 최근 13F 보유내역을 낸 법인(search 의 filer 묶음: 최근 끝난 두 분기에 13F-HR 을 낸 CIK) 가운데 이름이 정확히 같거나
  낱말 앞부분이 같은 곳이 하나뿐이다. 자동완성에서 고른 것처럼 그 법인의 CIK·CRD 를 manager_hint 로 넘긴다.
- ambiguous: 이름이 맞는 최근 13F 제출 법인이 여럿이거나 글자 앞부분만 맞는다(예: 'a16z' → a16z Capital Management,
  a16z Perennial Management / 'duq' → Duquesne Family Office). 화면이 담당자에게 고르게 한다.
- none: 이름이 맞는 최근 13F 제출 법인이 없다(영문이 아닌 이름 포함). 점검을 시작하지 않는다(화면·서버 모두). 이름이 맞는 법인은
  있는데 13F 보유내역을 내지 않는 곳이면 reason 에 까닭을 담는다: no_13f(13F 없음) / notice_only(통지만 제출) / stale(최근
  보고가 오래됨). 그때의 message 는 다시 찾으라고 하지 않고 이 방식으로 점검할 수 없다고 알린다(등록 펀드가 있으면 펀드 점검을 알린다).
  맞는 이름이 없어 철자가 비슷한 이름으로 찾은 후보(search 의 spelling)도 ambiguous 다: 하나뿐이어도 담당자가 고른다.
- pending: 13F 제출 법인 색인을 아직 만드는 중이거나(예전 방식) 후보의 13F 를 아직 확인하는 중이다.

화면(새 점검)은 GET /api/managers/search 응답의 resolution 으로, 서버는 실행을 시작할 때(POST /api/runs, gate) 같은 규칙으로 정한다.
명령줄·일괄 점검은 실행할 때(run.resolve_by_name) 하나로 정해지면 그 법인을 쓰고, 정해지지 않으면 조사 에이전트가 찾되 이름이 맞는
최근 13F 제출 법인이 여럿이면 하나를 고르지 않는다(tools.Investigation 의 법인 선택 확인).
"""

from __future__ import annotations

import re
import time

from . import search

CLEAR_MATCH = 1  # search.match_level: 0 정확히 같음, 1 낱말 앞부분이 같음('akre' → AKRE CAPITAL MANAGEMENT)
CHOICES_MAX = 5
NONE_SETTLE_S = 2.5  # 맞는 제출 법인이 없을 때 후보의 13F 확인이 끝나기를 기다리는 한도
ENGLISH = "영문 이름으로 찾아 주십시오. SEC 공시는 영문 이름만 씁니다."  # 자동완성 목록의 문구와 같다(newrun-picker.js)
MESSAGES = {
    "resolved": "이 이름과 맞는 최근 13F 제출 법인이 하나입니다.",
    "ambiguous": "이 이름과 맞는 13F 제출 법인이 여러 곳입니다. 점검할 법인을 골라 주십시오.",
    "partial": "이름의 앞부분만 맞는 13F 제출 법인이 있습니다. 맞는 법인인지 골라 주십시오.",
    "similar": "이 이름과 맞는 법인이 없습니다. 철자가 비슷한 이름의 13F 제출 법인이 있으니 맞는 법인인지 골라 주십시오.",
    "none": "이 이름과 맞는 최근 13F 제출 법인을 찾지 못했습니다. 운용사의 영문 법인명으로 찾아 목록에서 골라 주십시오.",
    # 이름이 맞는 법인은 있지만 13F 보유내역이 없다: 다시 찾으라고 하지 않는다
    "no_13f": "이 이름과 맞는 법인은 13F 보유내역 보고를 내지 않습니다. 13F 공시로 보는 이 점검은 할 수 없습니다.",
    "notice_only": "이 이름과 맞는 법인은 13F 통지만 냅니다. 보유내역은 다른 운용사의 보고에 들어 있어 이 법인으로는 점검할 수 없습니다.",
    "stale": "이 이름과 맞는 법인의 최근 13F 보유내역 보고는 {period}입니다. 최근 보고가 없어 지금의 운용은 이 점검으로 볼 수 없습니다.",
    "funds": " 이 운용사의 등록 펀드·ETF는 ‘펀드·ETF’ 점검에서 이름이나 티커로 찾을 수 있습니다.",
    "english": ENGLISH + " 운용사의 영문 법인명으로 찾아 목록에서 골라 주십시오.",
    "pending": "운용사 목록을 준비하고 있습니다. 잠시 뒤 다시 시도해 주십시오.",
}


NO_13F = ("no_13f", "notice_only", "no_edgar")  # 13F 보유내역이 없다고 확인된 상태(고를 수 없다)
_FUND_NAME = re.compile(r"\b(FUNDS?|ETFS?)\b")


def _out(status: str, candidates: list[dict], message_key: str | None = None) -> dict:
    return {"status": status, "candidate": candidates[0] if status == "resolved" else None,
            "candidates": candidates[:CHOICES_MAX], "message": MESSAGES[message_key or status], "reason": None}


def _quarter(period: str | None) -> str:
    """'2016-09-30' → '2016년 3분기'(화면의 분기 표기와 같다)."""
    m = re.fullmatch(r"(\d{4})-(\d{2})-\d{2}", str(period or ""))
    return f"{m.group(1)}년 {(int(m.group(2)) + 2) // 3}분기" if m else "오래전"


def _no_filer(out: dict) -> dict:
    """이름이 맞는 최근 13F 제출 법인이 없을 때. 이름이 분명히 맞는 법인(자문사·그 밖의 법인)이 있고 13F 가 없다고 확인됐으면 그 까닭을
    알린다. 아직 확인 중이거나 이름이 맞는 법인이 없으면 영문 법인명으로 찾으라는 기본 문구."""
    near = [c for c in out.get("candidates") or [] if isinstance(c, dict) and int(c.get("match", 5)) <= CLEAR_MATCH
            and c.get("status") != "pending"]
    old = next((c for c in near if c.get("status") == "stale"), None)
    reason = "stale" if old else "notice_only" if any(c.get("status") == "notice_only" for c in near) else \
        "no_13f" if any(c.get("status") in NO_13F for c in near) else None
    res = _out("none", [])
    if reason is None:
        return res
    text = MESSAGES[reason].format(period=_quarter((old or {}).get("latest_13f_period")))
    if any(c.get("funds") or _FUND_NAME.search(str(c.get("name") or "").upper()) for c in near):
        text += MESSAGES["funds"]  # 이 이름으로 등록 펀드를 운용한다: 펀드 점검으로는 볼 수 있다
    return {**res, "message": text, "reason": reason}


def from_search(out: dict) -> dict:
    """search.search 의 응답 → {status, candidate(resolved 일 때 그 후보), candidates(고를 후보, 최대 5), message,
    reason(none 인데 이름이 맞는 법인이 13F 를 내지 않을 때의 까닭, 그 밖에는 None)}."""
    cands = [c for c in out.get("candidates") or [] if isinstance(c, dict) and c.get("cik")]
    notice = out.get("notice")
    if notice == "english":
        return _out("none", [], "english")
    if notice in ("filer_index_building", "filer_index_unavailable"):  # 예전 방식: 13F 확인을 마친 '점검 가능' 법인만 본다
        filers = [c for c in cands if c.get("status") == "ready"]
        if not filers:
            waiting = notice == "filer_index_building" or any(c.get("status") == "pending" for c in cands)
            return _out("pending", []) if waiting else _no_filer(out)
    else:  # 최근 13F 제출 법인. 보유내역 보고를 그만두고 통지로 바꾼 곳(notice_only)은 뺀다
        filers = [c for c in cands if c.get("group") == "filer" and c.get("status") not in NO_13F]
        if not filers:
            return _no_filer(out)
    best = min(int(c.get("match", 5)) for c in filers)
    top = [c for c in filers if int(c.get("match", 5)) == best]
    if best <= CLEAR_MATCH and len(top) == 1:
        # 낱말 앞부분만 맞는 작은 법인 하나('Samsung' → Samsung C&T): 같은 정도로 이름이 맞고 운용자산이 더 큰 SEC 등록 자문사가
        # 13F 를 내지 않는 쪽에 있으면(Samsung Asset Management) 그 이름의 운용사라고 정하지 않고 담당자가 보고 고르게 한다.
        # 공시가 많은 큰 법인(규모 단계 1 이상: Goldman Sachs Group, Carlyle Group 같은 지주회사)은 그대로 정한다
        rival = out.get("adviser_rival") or {}
        if (best == CLEAR_MATCH and not top[0].get("size_step") and int(rival.get("match", 5)) <= best
                and (rival.get("aum_usd") or 0) > (top[0].get("aum_usd") or 0)):
            return _out("ambiguous", filers, "partial")
        return _out("resolved", top)
    return _out("ambiguous", filers, "ambiguous" if best <= CLEAR_MATCH else "similar" if out.get("spelling") else "partial")


def resolve_manager(name: str, *, wait_s: float = 8.0) -> dict:
    """이름 하나를 정한다(명령줄·일괄 점검이 실행할 때). 색인을 만드는 중이면 wait_s 까지 기다린다. 검색 오류는 none 으로 본다."""
    res = resolve_for_start(name, wait_s=wait_s)
    return _out("none", []) if res["status"] == "error" else res


def resolve_for_start(name: str, *, wait_s: float = 8.0) -> dict:
    """새 점검을 시작하기 전의 확인(POST /api/runs). resolve_manager 와 같되 검색 오류를 따로 돌려준다:
    {status: 'error', http_status, message}(검색어가 너무 짧거나 길면 400, SEC 검색 서버 문제·요청 과다는 502·429)."""
    text = " ".join(str(name or "").split())
    # SEC 자료는 영문 이름만 쓴다(검색하지 않고 바로). 한글 이름은 널리 쓰는 이름 표에 있는 곳만 찾는다(search.brand_hits)
    if text and not re.search(r"[A-Za-z0-9]", text) and not search.brand_hits(text):
        return _out("none", [], "english")
    start = time.monotonic()
    deadline = start + wait_s
    while True:
        try:
            out = search.search(text, search.LIMIT_MAX)
        except search.SearchError as e:
            return {"status": "error", "candidate": None, "candidates": [], "message": e.message, "http_status": e.status}
        res = from_search(out)
        now = time.monotonic()
        # 맞는 제출 법인이 없는데 후보의 13F 를 아직 확인하는 중이면 잠깐 더 기다린다(까닭을 '13F 없음'·'통지만 제출'로 알리려고)
        settling = res["status"] == "none" and out.get("pending") and now < start + min(wait_s, NONE_SETTLE_S)
        if (res["status"] != "pending" and not settling) or now >= deadline:
            return res
        time.sleep(0.5)


def hint_of(res: dict) -> dict | None:
    """resolved 결과 → manager_hint({cik, crd, by: 'name', name: 그 법인의 EDGAR 이름}). 정하지 못했으면 None."""
    c = res.get("candidate") if res.get("status") == "resolved" else None
    if not c or not c.get("cik"):
        return None
    hint = {"cik": int(c["cik"]), "by": "name"}
    if c.get("crd"):
        hint["crd"] = int(c["crd"])
    if c.get("name"):
        hint["name"] = " ".join(str(c["name"]).split())
    return hint


def choice(c: dict) -> dict:
    """고를 후보 한 곳(409 응답의 candidates): 자동완성 후보와 같은 열쇠만 추린다(화면이 고른 것처럼 manager_cik 로 보낸다)."""
    keys = ("key", "cik", "crd", "name", "group", "status", "selectable", "match", "filings_13f", "filings_13f_complete",
            "latest_13f_period", "registration", "aum_usd", "aum_date", "value_13f_usd", "iapd_name")
    return {k: c.get(k) for k in keys if k in c}


# ---------------------------------------------------------------- 점검한 법인의 이름(화면의 '입력한 이름 → 법인명')
def _plain(name) -> str:
    """이름 비교용: 소문자, 문장부호·법인 형태 제거, 공백 하나('Polen Capital Management, LLC' == 'POLEN CAPITAL MANAGEMENT LLC')."""
    s = re.sub(r"[.,&'’()/-]+", " ", str(name or "").lower())
    s = re.sub(r"\b(llc|l\s?l\s?c|inc|incorporated|lp|l\s?p|llp|ltd|limited|co|corp|corporation|company|plc)\b", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def legal_name(result: dict) -> str | None:
    """실행 결과 → 판정에 쓴 13F 제출 법인의 EDGAR 이름. result.focus.name(새 실행), 없으면 그 실행의 운용사 검색 근거에서 focus.cik 와
    같은 법인의 이름, 없으면 이름으로 정한 법인(input.manager_hint.name). 펀드 모드·모르면 None."""
    if not isinstance(result, dict) or ((result.get("input") or {}).get("mode") or "manager") != "manager":
        return None
    focus = result.get("focus") or {}
    if focus.get("name"):
        return " ".join(str(focus["name"]).split())
    cik = str(focus.get("cik") or "")
    if not cik.isdigit():
        return None
    for e in result.get("evidence") or []:
        d = e.get("data") if isinstance(e, dict) and e.get("type") == "manager_search" else None
        if not isinstance(d, dict):
            continue
        for r in [d.get("best_match") or {}, *(d.get("edgar_entities") or []), *(d.get("other_entities") or [])]:
            if isinstance(r, dict) and str(r.get("cik")) == cik and r.get("name"):
                return " ".join(str(r["name"]).split())
    hint = (result.get("input") or {}).get("manager_hint") or {}
    if str(hint.get("cik")) == cik and hint.get("name"):
        return " ".join(str(hint["name"]).split())
    return None


def shown_legal_name(result: dict) -> str | None:
    """실행 목록에 붙이는 법인명: 담당자가 적은 이름(input.manager)과 다를 때만(대소문자·문장부호·법인 형태만 다르면 None)."""
    name = legal_name(result)
    typed = (result.get("input") or {}).get("manager") if isinstance(result, dict) else None
    return name if name and _plain(name) != _plain(typed) else None
