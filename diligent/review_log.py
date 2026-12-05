"""담당자 검토 기록: 신호마다 내린 승인·기각과 메모를 덮어쓰지 않고 차례로 쌓는 해시 체인.

실행 파일(runs/<실행 번호>.json)에 두 가지를 둔다.
- review: 신호별 지금 상태 {신호 번호: {decision?, memo, at, reviewer}}. 예전부터 있던 칸이고 화면·내보내기가 그대로 읽는다.
- review_log: 바꿀 때마다 한 줄씩 덧붙이는 기록. 항목 = {seq, at, reviewer, signal_id, decision, memo, prev, hash}.
  hash = SHA-256(항목에서 hash 를 뺀 정규화 JSON, diligent/run.canonical_event 와 같은 규칙). prev 는 바로 앞 항목의 hash 이고, 첫
  항목의 prev 는 genesis 다. genesis 는 실행 기록 해시 체인의 마지막 값(result.integrity.head)이라 이 기록이 어느 실행의 것인지 묶인다
  (무결성 기록이 없는 예전 실행은 0 64개).

나중에 결정이나 메모를 바꾸면 앞 항목을 고치지 않고 새 항목을 덧붙인다. 기록이 생기기 전에 저장된 검토(review 만 있는 예전 실행)는
처음 덧붙일 때 그 상태를 imported 항목으로 먼저 옮겨 적는다. verify 는 체인과 지금 상태(review)가 기록의 마지막 항목과 맞는지 본다.
"""

from __future__ import annotations

import hashlib
import re

from .run import GENESIS, INTEGRITY_ALGORITHM, canonical_event

ALGORITHM = INTEGRITY_ALGORITHM  # "sha256-chain"
DECISIONS = ("approve", "reject")
REVIEWER_MAX = 40
MEMO_MAX = 2000
SIGNAL_ID = re.compile(r"[A-Za-z0-9_-]{1,32}")


class ReviewInputError(ValueError):
    """화면에 그대로 보일 한국어 사유."""


def clean_reviewer(raw) -> str | None:
    """검토자 이름: 공백을 한 칸으로, 최대 REVIEWER_MAX 자. 비면 None."""
    text = " ".join(str(raw or "").split())[:REVIEWER_MAX].strip()
    return text or None


def entry_hash(entry: dict) -> str:
    body = {k: v for k, v in entry.items() if k != "hash"}
    return hashlib.sha256(canonical_event(body).encode("utf-8")).hexdigest()


def anchor(doc: dict) -> str:
    """기록의 첫 prev: 실행 기록 해시 체인의 마지막 값(없으면 GENESIS)."""
    head = ((doc.get("result") or {}).get("integrity") or {}).get("head")
    return head if isinstance(head, str) and head else GENESIS


def _state(rv) -> tuple:
    rv = rv if isinstance(rv, dict) else {}
    decision = rv.get("decision") if rv.get("decision") in DECISIONS else None
    return decision, str(rv.get("memo") or "").strip()


def _append(log: dict, **fields) -> dict:
    entries = log["entries"]
    entry = {"seq": len(entries) + 1, **fields, "prev": log["head"]}
    entry["hash"] = entry_hash(entry)
    entries.append(entry)
    log["head"], log["count"] = entry["hash"], len(entries)
    return entry


def _start(doc: dict) -> dict:
    """기록이 없으면 만든다. 기록 전에 저장된 검토(review)는 저장 시각 순서로 imported 항목이 된다."""
    log = doc.get("review_log")
    if isinstance(log, dict) and isinstance(log.get("entries"), list):
        return log
    genesis = anchor(doc)
    log = {"algorithm": ALGORITHM, "genesis": genesis, "entries": [], "head": genesis, "count": 0}
    old = doc.get("review") if isinstance(doc.get("review"), dict) else {}
    for sid, rv in sorted(old.items(), key=lambda kv: (str((kv[1] or {}).get("at") or ""), kv[0])):
        decision, memo = _state(rv)
        _append(log, at=(rv or {}).get("at"), reviewer=clean_reviewer((rv or {}).get("reviewer")), signal_id=str(sid),
                decision=decision, memo=memo, imported=True)
    doc["review_log"] = log
    return log


def record(doc: dict, decisions: dict, *, reviewer=None, at: str) -> list[dict]:
    """검토 저장 한 번: 바뀐 신호마다 기록 한 줄을 덧붙이고 지금 상태(review)를 고친다. 덧붙인 항목을 돌려준다.
    decisions: {신호 번호: {decision: 'approve' | 'reject' | 없음, memo}}. 지금 상태와 같은 것은 적지 않는다."""
    if not isinstance(decisions, dict):
        raise ReviewInputError("검토 내용의 형식이 맞지 않습니다.")
    for sid in decisions:
        if not SIGNAL_ID.fullmatch(str(sid)):
            raise ReviewInputError("신호 번호의 형식이 맞지 않습니다.")
    who = clean_reviewer(reviewer)
    log = _start(doc)
    review = doc.setdefault("review", {})
    out = []
    for sid, d in decisions.items():
        d = d if isinstance(d, dict) else {}
        decision = d.get("decision") if d.get("decision") in DECISIONS else None
        memo = str(d.get("memo") or "").strip()[:MEMO_MAX]
        if sid in review and _state(review[sid]) == (decision, memo):
            continue
        if sid not in review and decision is None and not memo:
            continue
        out.append(_append(log, at=at, reviewer=who, signal_id=sid, decision=decision, memo=memo))
        review[sid] = {**({"decision": decision} if decision else {}), "memo": memo, "at": at, "reviewer": who}
    return out


def verify(doc: dict) -> bool | None:
    """검토 기록이 체인으로 이어지고(항목마다 해시·prev·순번, 첫 prev 는 이 실행의 무결성 해시), 지금 상태(review)가 신호별 마지막
    항목과 같은지. 기록이 없는 실행은 None."""
    log = doc.get("review_log")
    if not isinstance(log, dict) or log.get("algorithm") != ALGORITHM or not isinstance(log.get("entries"), list):
        return None
    head = anchor(doc)
    if log.get("genesis") != head:
        return False
    last: dict[str, tuple] = {}
    for i, e in enumerate(log["entries"], 1):
        if not isinstance(e, dict) or e.get("seq") != i or e.get("prev") != head or entry_hash(e) != e.get("hash"):
            return False
        head = e["hash"]
        last[str(e.get("signal_id"))] = (e.get("decision"), str(e.get("memo") or ""))
    if head != log.get("head") or len(log["entries"]) != log.get("count"):
        return False
    review = doc.get("review") if isinstance(doc.get("review"), dict) else {}
    return set(review) == set(last) and all(_state(rv) == last[sid] for sid, rv in review.items())


def served(doc: dict) -> dict:
    """화면이 받는 문서: 기록을 맞춰 본 결과(verified)를 붙인다. 파일에는 저장하지 않는다."""
    log = doc.get("review_log")
    if isinstance(log, dict):
        log["verified"] = verify(doc)
    return doc
