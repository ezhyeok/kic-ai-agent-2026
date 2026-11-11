"""실행 문서를 첫 화면용 가벼운 문서와 나중에 받는 부분(실행 기록 전체, 근거 표시)으로 나눈다.

배포 때 만드는 정적 사본(scripts/build_vercel_site.py)이 쓴다. 서버 API 가 같은 모양을 내줄 때도 이 함수를 쓰면 화면
(web/assets/js/runload.js)이 두 출처를 똑같이 다룬다.

가벼운 문서 = 서버가 GET /api/runs/<id> 로 주는 문서와 같되
  - events: 도구 호출의 입력(input)과 결과(output)에서 짧은 값(근거 번호, 신호 번호 등)만 남긴다. 단계·시각·에이전트·도구 이름·성공
    여부는 그대로라 화면의 요약(걸린 시간, 조회 수, 토큰, 단계별 조회 순서)은 원래 문서와 같게 나온다.
  - result.evidence[*].display: 브리프가 바로 그리는 근거(펀드 성과 근거, 구성 변화 근거)를 빼고는 옮긴다(키를 지운다).
  - parts: 옮긴 것을 받을 곳 { "events": { "url" }, "evidence": { "url", "ids" } }. 화면은 조사 과정 탭·근거 서랍·근거 자료 탭을
    열 때(그리고 첫 화면을 그린 뒤 한가할 때) 받아 합친다. 합치면 원래 문서와 같다(merge_parts).
  - rev: 저장된 실행 파일의 판(file_rev). 실행 목록이 같은 rev 를 알려 주면 화면은 사본이 지금 것과 같은지 안다
    (담당자 검토를 저장하면 파일이 바뀐다).
부분 문서: events → { "events": [...] }, evidence → { "display": { 근거 번호: display } }.
"""

from __future__ import annotations

import copy
import hashlib
from pathlib import Path

SLIM_TEXT = 120  # 가벼운 실행 기록에 남기는 문자열의 최대 길이(근거 번호, 신호 번호, 짧은 제목)


def file_rev(path: Path) -> str:
    """저장된 실행 파일의 판: 파일 바이트의 sha256 앞 16자리. 서버의 실행 목록이 같은 값을 rev 로 실으면 화면이 사본과 견준다."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16]


def _small(v) -> bool:
    return v is None or isinstance(v, (bool, int, float)) or (isinstance(v, str) and len(v) <= SLIM_TEXT)


def slim_payload(v):
    """도구 입력·결과 → 짧은 값만(사전이면 짧은 값인 항목만, 그 밖에는 짧은 값이면 그대로, 아니면 None)."""
    if isinstance(v, dict):
        return {k: x for k, x in v.items() if _small(x)}
    return v if _small(v) else None


def slim_event(e):
    if not isinstance(e, dict) or not ("input" in e or "output" in e):
        return e
    out = dict(e)
    for k in ("input", "output"):
        if k in out:
            out[k] = slim_payload(out[k])
    return out


def inline_display_ids(result: dict) -> set[str]:
    """첫 화면(브리프)이 표시(display)까지 쓰는 근거: 성과 해석이 인용한 근거, 마지막 펀드 성과 근거(인용이 없을 때 화면이 쓰는 것),
    구성 변화 구획의 근거(web/assets/js/views/performance.js·composition.js)."""
    keep: set[str] = set()
    brief = result.get("brief") if isinstance(result.get("brief"), dict) else {}
    perf = brief.get("performance") if isinstance(brief.get("performance"), dict) else {}
    keep.update(str(x) for x in perf.get("evidence_ids") or [] if x)
    fund_perf = [e["id"] for e in result.get("evidence") or [] if isinstance(e, dict) and e.get("id") and e.get("type") == "fund_performance"]
    if fund_perf:
        keep.add(str(fund_perf[-1]))
    comp = result.get("composition") if isinstance(result.get("composition"), dict) else {}
    keep.update(str(s["evidence_id"]) for s in comp.get("segments") or [] if isinstance(s, dict) and s.get("evidence_id"))
    return keep


def split(doc: dict, *, run_id: str, rev: str, base: str) -> tuple[dict, dict[str, dict]]:
    """실행 문서(서버가 내주는 모양) → (가벼운 문서, {부분 이름: 부분 문서}). base: 부분 파일의 주소 앞부분(예: "/data/runs/").
    도구 입출력이 없는 기록이나 옮길 표시가 없는 근거는 부분을 만들지 않는다."""
    light = copy.deepcopy(doc)
    parts: dict[str, dict] = {}
    bodies: dict[str, dict] = {}
    events = doc.get("events") or []
    if any(isinstance(e, dict) and ("input" in e or "output" in e) for e in events):
        light["events"] = [slim_event(e) for e in events]
        bodies["events"] = {"events": copy.deepcopy(events)}
        parts["events"] = {"url": f"{base}{run_id}/events.json"}
    result = light.get("result") if isinstance(light.get("result"), dict) else {}
    keep = inline_display_ids(result)
    moved: dict[str, object] = {}
    for e in result.get("evidence") or []:
        if isinstance(e, dict) and e.get("id") and e.get("display") is not None and str(e["id"]) not in keep:
            moved[str(e["id"])] = e.pop("display")
    if moved:
        bodies["evidence"] = {"display": moved}
        parts["evidence"] = {"url": f"{base}{run_id}/evidence.json", "ids": list(moved)}
    light["rev"] = rev
    if parts:
        light["parts"] = parts
    return light, bodies


def merge_parts(light: dict, bodies: dict[str, dict]) -> dict:
    """가벼운 문서에 받은 부분을 합친다(화면의 runload.js mergePart 와 같은 규칙). 모든 부분을 합치면 parts 가 빠진다."""
    doc = copy.deepcopy(light)
    parts = dict(doc.get("parts") or {})
    if "events" in bodies and "events" in parts:
        doc["events"] = copy.deepcopy(bodies["events"].get("events") or [])
        parts.pop("events")
    if "evidence" in bodies and "evidence" in parts:
        display = bodies["evidence"].get("display") or {}
        for e in (doc.get("result") or {}).get("evidence") or []:
            if isinstance(e, dict) and str(e.get("id")) in display:
                e["display"] = copy.deepcopy(display[str(e["id"])])
        parts.pop("evidence")
    if parts:
        doc["parts"] = parts
    else:
        doc.pop("parts", None)
    return doc


def public_copy(doc: dict) -> dict:
    """접근 코드 없이 받을 수 있는 사본에 싣지 않는 것을 뺀 문서: 모델 계정의 요금제 한도 원값(요금제 이름, 사용률, 초기화 시각).
    화면은 실행 앞뒤 차이(result.usage.plan.delta)만 보여 주므로 그것은 남긴다."""
    out = copy.deepcopy(doc)
    usage = (out.get("result") or {}).get("usage")
    plan = usage.get("plan") if isinstance(usage, dict) else None
    if isinstance(plan, dict):
        for k in [k for k in plan if k != "delta"]:
            plan.pop(k)
    return out
