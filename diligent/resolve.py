"""목록에서 고르지 않고 적은 운용사 이름 → 13F 를 내는 법인 하나로 정하기. 순서와 묶음은 diligent/search.py 의 것을 그대로 쓴다.

- resolved: 최근 13F 보유내역을 낸 법인(search 의 filer 묶음: 최근 끝난 두 분기에 13F-HR 을 낸 CIK) 가운데 이름이 정확히 같거나
  낱말 앞부분이 같은 곳이 하나뿐이다. 자동완성에서 고른 것처럼 그 법인의 CIK·CRD 를 manager_hint 로 넘긴다.
- ambiguous: 이름이 맞는 최근 13F 제출 법인이 여럿이거나 글자 앞부분만 맞는다(예: 'a16z' → a16z Capital Management,
  a16z Perennial Management / 'duq' → Duquesne Family Office). 화면이 담당자에게 고르게 한다.
- none: 이름이 맞는 최근 13F 제출 법인이 없다(조사 에이전트가 운용사 검색으로 찾는다. 끝까지 못 찾을 수 있다).
- pending: 13F 제출 법인 색인을 아직 만드는 중이거나(예전 방식) 후보의 13F 를 아직 확인하는 중이다.

화면(새 점검)은 GET /api/managers/search 응답의 resolution 으로, 서버는 실행을 시작할 때(run.execute) 같은 규칙으로 정한다.
"""

from __future__ import annotations

import time

from . import search

CLEAR_MATCH = 1  # search.match_level: 0 정확히 같음, 1 낱말 앞부분이 같음('akre' → AKRE CAPITAL MANAGEMENT)
CHOICES_MAX = 5
MESSAGES = {
    "resolved": "이 이름과 맞는 최근 13F 제출 법인이 하나입니다.",
    "ambiguous": "이 이름과 맞는 13F 제출 법인이 여러 곳입니다. 점검할 법인을 골라 주십시오.",
    "partial": "이름의 앞부분만 맞는 13F 제출 법인이 있습니다. 맞는 법인인지 골라 주십시오.",
    "none": "이 이름과 맞는 최근 13F 제출 법인을 찾지 못했습니다. 점검을 시작하면 에이전트가 SEC에서 다시 찾지만 끝까지 찾지 못할 수 있습니다.",
    "pending": "운용사 목록을 준비하고 있습니다. 잠시 뒤 다시 시도해 주십시오.",
}


def _out(status: str, candidates: list[dict], message_key: str | None = None) -> dict:
    return {"status": status, "candidate": candidates[0] if status == "resolved" else None,
            "candidates": candidates[:CHOICES_MAX], "message": MESSAGES[message_key or status]}


def from_search(out: dict) -> dict:
    """search.search 의 응답 → {status, candidate(resolved 일 때 그 후보), candidates(고를 후보, 최대 5), message}."""
    cands = [c for c in out.get("candidates") or [] if isinstance(c, dict) and c.get("cik")]
    notice = out.get("notice")
    if notice == "english":
        return _out("none", [])
    if notice in ("filer_index_building", "filer_index_unavailable"):  # 예전 방식: 13F 확인을 마친 '점검 가능' 법인만 본다
        filers = [c for c in cands if c.get("status") == "ready"]
        if not filers:
            waiting = notice == "filer_index_building" or any(c.get("status") == "pending" for c in cands)
            return _out("pending" if waiting else "none", [])
    else:
        filers = [c for c in cands if c.get("group") == "filer"]
        if not filers:
            return _out("none", [])
    best = min(int(c.get("match", 5)) for c in filers)
    top = [c for c in filers if int(c.get("match", 5)) == best]
    if best <= CLEAR_MATCH and len(top) == 1:
        return _out("resolved", top)
    return _out("ambiguous", filers, "ambiguous" if best <= CLEAR_MATCH else "partial")


def resolve_manager(name: str, *, wait_s: float = 8.0) -> dict:
    """이름 하나를 정한다(서버가 실행을 시작할 때). 색인을 만드는 중이면 wait_s 까지 기다린다. 검색 오류는 none 으로 본다."""
    deadline = time.monotonic() + wait_s
    while True:
        try:
            res = from_search(search.search(name, search.LIMIT_MAX))
        except search.SearchError:
            return _out("none", [])
        if res["status"] != "pending" or time.monotonic() >= deadline:
            return res
        time.sleep(0.5)


def hint_of(res: dict) -> dict | None:
    """resolved 결과 → manager_hint({cik, crd, by: 'name'}). 정하지 못했으면 None."""
    c = res.get("candidate") if res.get("status") == "resolved" else None
    if not c or not c.get("cik"):
        return None
    hint = {"cik": int(c["cik"]), "by": "name"}
    if c.get("crd"):
        hint["crd"] = int(c["crd"])
    return hint
