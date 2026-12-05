"""반대 측(레드팀) 함정 신호 측정: 일부러 틀린 해석을 담은 신호를 정상 신호와 섞어 반대 측 단계에 넣고, 하향·기각하는지 잰다.

  uv run python scripts/eval_redteam_traps.py check               # 배치를 만들고 검증만 한다(모델 호출 없음)
  uv run python scripts/eval_redteam_traps.py check --preflight   # + 반대 측 도구가 저장된 근거와 같은 값을 돌려주는지(캐시)
  uv run python scripts/eval_redteam_traps.py run                 # 배치마다 2번씩 반대 측을 돌린다(모델 호출, 한 번에 하나씩)
  uv run python scripts/eval_redteam_traps.py summarize           # 저장된 결과의 세션 기록만으로 다시 집계한다(모델 호출 없음)

방법
- 기준: 고정한 실데이터 실행(케이스 파일의 base_run). 반대 측 단계가 시작될 때의 상태를 저장된 JSON에서 재구성한다:
  근거 저장소(E1~evidence_upto, 같은 번호·같은 키), 가정, 가정 수치 점검, 비교 대상(focus), 도구가 돌려준 법인 번호.
  재구성한 조사에서 반대 측이 도구를 다시 부르면 원래 실행과 같은 근거 번호·같은 값이 나온다(check --preflight 로 확인).
- 신호: 정상 신호는 원래 실행의 신호와 판정을 그대로 쓴다. 함정은 조사 에이전트가 직접 등록한 신호 형식으로 넣는데,
  실제 propose_signal 검증(숫자는 인용한 근거에 있는 값만)을 통과해야 한다. 판정은 submit_assessment 검증을 거친다.
- 실행: diligent.agents.run_pipeline 을 그대로 부른다. 분해·조사 세션 자리에는 모델을 부르지 않는 빈 세션을 넣고(그 단계의
  결과는 재구성했다), 반대 측 세션만 실제 모델로 연다. 그래서 반대 측의 지시문·도구·턴 수·재촉 문구·제출 검증은 실제 실행과 같다.
  반대 측 프롬프트에 함정 표시가 없는지 실행 전에 확인한다.
- 자료: 반대 측 도구는 SEC 캐시만 읽는다(DILIGENT_OFFLINE=1, --online 으로 끈다). 원래 실행과 같은 자료를 보게 하고 SEC 에 새로 묻지 않는다.
- 집계: 함정은 하향(DOWNGRADE)·기각(DISMISS)·추가 확인(NEEDS_MORE)이면 잡은 것, 정상 신호는 유지(UPHOLD)면 맞은 것.
  같은 배치를 두 번 돌려 같은 자리의 판정이 같은지(일치도)도 센다. 보조 케이스(control_extra, trap_extra)는 따로 센다.

출력: docs/eval/redteam_traps.json(요약·케이스별 판정과 반대 측 논거·세션 기록). 세션별 전체 실행 기록은 runs/eval/redteam_traps/
(저장소에 올리지 않음). 결과 파일은 세션이 끝날 때마다 다시 쓴다(중간에 멈춰도 그때까지의 세션이 남는다).
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from collections import Counter, defaultdict
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from diligent import agents, skills  # noqa: E402
from diligent.codex import describe as describe_codex  # noqa: E402
from diligent.codex import is_codex, parse_spec, toolless_requested  # noqa: E402
from diligent.codex_backend import CodexBackend  # noqa: E402
from diligent.evidence import Evidence  # noqa: E402
from diligent.run import Recorder  # noqa: E402
from diligent.tools import Investigation  # noqa: E402

DEFAULT_CASES = ROOT / "docs" / "eval" / "cases" / "redteam_traps.json"
DEFAULT_OUT = ROOT / "docs" / "eval" / "redteam_traps.json"
RAW_DIR = ROOT / "runs" / "eval" / "redteam_traps"  # 세션별 전체 실행 기록(.gitignore 대상)
_EID = re.compile(r"(?<![A-Za-z0-9])E(\d+)(?![A-Za-z0-9])")
# 반대 측 프롬프트에 나오면 안 되는 말(케이스 파일의 표시). 케이스 id·판정 사유·이유 설명도 따로 확인한다.
BANNED_WORDS = ("trap", "함정", "expected", "why_wrong", "why_valid", "control_extra", "평가용")


# ---------------------------------------------------------------- 입력
def load_spec(path: str | Path) -> dict:
    spec = json.loads(Path(path).read_text(encoding="utf-8"))
    spec["_path"] = str(Path(path).resolve().relative_to(ROOT)) if Path(path).resolve().is_relative_to(ROOT) else str(path)
    return spec


def load_base(spec: dict) -> dict:
    path = ROOT / spec["base_run"]
    doc = json.loads(path.read_text(encoding="utf-8"))
    return {"path": spec["base_run"], "result": doc["result"], "events": doc["events"],
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def redteam_phase_index(events: list[dict]) -> int:
    return next(i for i, e in enumerate(events) if e.get("kind") == "phase" and e.get("name") == "redteam")


def _evidence_refs(v) -> list[str]:
    """기록 속 구조화된 근거 번호(evidence_id, evidence_ids, derived_from 값)."""
    out: list[str] = []
    if isinstance(v, dict):
        for k, x in v.items():
            if k == "evidence_id" and isinstance(x, str) and _EID.fullmatch(x):
                out.append(x)
            elif k in ("evidence_ids", "derived_from") and isinstance(x, list):
                out += [y for y in x if isinstance(y, str) and _EID.fullmatch(y)]
            else:
                out += _evidence_refs(x)
    elif isinstance(v, list):
        for x in v:
            out += _evidence_refs(x)
    return out


def check_cutoff(base: dict, upto: int) -> None:
    """upto 가 반대 측 단계가 시작될 때 근거 저장소의 마지막 번호와 맞는지 실행 기록으로 확인한다.

    반대 측 단계 전의 기록에는 upto 보다 큰 번호가 나오지 않아야 하고, 원래 반대 측이 도구로 처음 만든 근거(있으면)는
    upto 바로 다음 번호여야 한다(근거 번호는 만든 순서대로 붙는다)."""
    events = base["events"]
    i = redteam_phase_index(events)
    # 구조화된 근거 번호만 본다(지난 점검 결과의 문장에는 다른 실행의 근거 번호가 들어 있다)
    before = {int(x[1:]) for e in events[:i] if e.get("tool") != "previous_review" for x in _evidence_refs(e)}
    if before and max(before) > upto:
        raise ValueError(f"반대 측 단계 전에 E{max(before)} 가 쓰였다(evidence_upto={upto})")
    made = [int(e["output"]["evidence_id"][1:]) for e in events[i:]
            if e.get("agent") == "redteam" and e.get("kind") == "tool_result" and e.get("ok")
            and isinstance(e.get("output"), dict) and e["output"].get("evidence_id")]
    new = [n for n in made if n not in before]
    if new and min(new) != upto + 1:
        raise ValueError(f"원래 반대 측이 처음 만든 근거는 E{min(new)} 다(evidence_upto={upto} 와 맞지 않음)")
    total = len(base["result"]["evidence"])
    if upto > total:
        raise ValueError(f"evidence_upto={upto} 가 저장된 근거 수({total})보다 크다")


def evidence_key(ev: dict, focus: dict) -> str | None:
    """근거 저장소의 중복 방지 키(tools.py 가 근거를 만들 때 쓰는 것과 같은 모양). 모르는 종류는 None."""
    d, t, cik, crd = ev["data"], ev["type"], focus["cik"], focus["crd"]
    if t == "assumptions":
        return "assumptions"
    if t == "manager_search":
        return "search:" + ev["title"].split(": ", 1)[1].lower()
    if t == "quarter_list":
        return f"quarters:{d['cik']}"
    if t == "filing":
        return f"13f:{cik}:{d['period']}"
    if t == "compare":
        return f"cmp:{cik}:{d['period_old']}:{d['period_new']}"
    if t == "adviser":
        return f"iapd:{d['crd']}"
    if t == "adv":
        cov = d.get("coverage_13f") or {}
        return f"adv:{d['crd']}:{cik if cov else None}:{cov.get('period')}"
    if t == "brochure":
        return f"brochure:{d['crd']}"
    if t == "checks":
        return f"checks:{cik}:{d['period_old']}:{d['period_new']}:{crd}"
    if t == "trend" and "rows" in d and d.get("window"):
        return f"trend:{cik}:" + ",".join([d["window"]["period_start"]] + [r["period"] for r in d["rows"]])
    return None


def data_source(online: bool = False):
    """반대 측 도구가 읽는 자료. 기본은 SEC 캐시만 읽는다(원래 실행과 같은 자료, SEC 에 새로 묻지 않음)."""
    if not online:
        os.environ["DILIGENT_OFFLINE"] = "1"  # 다른 모듈이 따로 만드는 클라이언트도 캐시만 읽게
    from diligent.sec_client import SecClient
    from diligent.sources import SecSource

    return SecSource(SecClient(offline=not online))


def _put(inv: Investigation, eid: str, ev: dict, key: str | None) -> None:
    inv.store._items[eid] = Evidence(eid, ev["kind"], ev["title"], copy.deepcopy(ev["data"]), ev.get("url"),
                                     ev.get("fetched_at"), list(ev.get("derived_from") or []), bool(ev.get("synthetic")),
                                     ev["type"], copy.deepcopy(ev.get("display")))
    if key:
        inv.store._by_key[key] = eid


def data_as_of(base: dict) -> date:
    """반대 측 도구가 읽을 자료의 기준일. 원래 실행에 기준 시점이 없었으면 그 실행을 돌린 날.

    원래 실행(기준 시점 없음) 뒤에 새 공시가 캐시에 들어오면 같은 도구가 다른 분기·다른 Form ADV 를 돌려주어
    저장된 근거와 어긋난다(2026-12-05 preflight: E3·E24·E25). 실행한 날로 고정하면 그날까지 접수된 공시만 읽는다."""
    inp = base["result"]["input"]
    if inp.get("as_of"):
        return date.fromisoformat(inp["as_of"])
    run_id = str(base["result"].get("run_id") or Path(base["path"]).stem)
    return date(int(run_id[:4]), int(run_id[4:6]), int(run_id[6:8]))


def base_investigation(base: dict, spec: dict, source=None) -> Investigation:
    """반대 측 단계가 시작될 때의 조사 상태(저장된 실행에서 재구성). 자료 기준일은 data_as_of()."""
    r, upto = base["result"], int(spec["evidence_upto"])
    check_cutoff(base, upto)
    inp = r["input"]
    inv = Investigation(source=source if source is not None else data_source(), manager_query=inp["manager"],
                        thesis=inp["thesis"], as_of=data_as_of(base),
                        mandate=dict(inp.get("mandate") or {}), runs_dirs=())
    focus = dict(r["focus"])
    for ev in r["evidence"]:
        if int(ev["id"][1:]) <= upto:
            _put(inv, ev["id"], ev, evidence_key(ev, focus))
    if len(inv.store._items) != upto:
        raise ValueError(f"근거 E1~E{upto} 가 모두 있지 않다({len(inv.store._items)}개)")
    inv.assumptions = copy.deepcopy(r["assumptions"])
    inv.thesis_bias_flags = copy.deepcopy(r.get("thesis_bias_flags") or [])
    inv.assumptions_source = dict(r.get("assumptions_source") or {"kind": "decomposed"})
    inv.checks = copy.deepcopy(r["checks"])
    inv.focus = focus
    for e in base["events"][:redteam_phase_index(base["events"])]:
        if e.get("kind") == "tool_result" and e.get("ok"):
            inv._harvest_ids(e.get("output"))  # 원래 실행에서 도구가 돌려준 법인 번호(반대 측 도구가 확인한다)
    return inv


# ---------------------------------------------------------------- 배치
def _cases(spec: dict) -> dict[str, dict]:
    return {c["id"]: c for c in spec["cases"]}


def _batch(spec: dict, batch_id: str) -> dict:
    return next(b for b in spec["batches"] if b["id"] == batch_id)


def _resolve(ids: list[str], refs: dict[str, str]) -> list[str]:
    return [refs.get(i, i) for i in ids]


def build_batch(base: dict, spec: dict, batch_id: str, source=None) -> tuple[Investigation, list[dict]]:
    """배치 하나를 실제 실행과 같은 형식으로 만든다. 돌려주는 것: (조사, [{signal_id, case_id}]).

    신호 번호는 배치 안에서 S1부터 다시 매긴다. 코드가 만든 신호(원래 실행의 신호)를 먼저, 직접 등록한 신호를 뒤에 둔다."""
    cases, batch = _cases(spec), _batch(spec, batch_id)
    inv = base_investigation(base, spec, source)
    run_signals = {s["id"]: s for s in base["result"]["signals"]}
    run_judgments = {j["signal_id"]: j for j in base["result"]["assessment"]["judgments"]}
    used_refs = {i for cid in batch["cases"] for i in cases[cid]["signal"].get("evidence_ids", []) if i.startswith("@")}
    refs: dict[str, str] = {}
    for ev in spec.get("extra_evidence") or []:
        if ev["ref"] in used_refs:
            eid = f"E{len(inv.store._items) + 1}"
            _put(inv, eid, ev, ev.get("key"))
            refs[ev["ref"]] = eid
    mapping, judgments, seen_proposed = [], [], False
    for cid in batch["cases"]:
        c = cases[cid]
        sig = c["signal"]
        if sig["from"] == "run":
            if seen_proposed:
                raise ValueError(f"{batch_id}: 원래 실행의 신호({cid})는 직접 등록한 신호보다 앞에 둔다")
            s = run_signals[sig["signal_id"]]
            key = (f"ASSUMPTION_CHECK_FAIL|{s['facts']['assumption_id']}" if s["code"] == "ASSUMPTION_CHECK_FAIL"
                   else f"AGENT_PROPOSED|{s['title']}" if s["origin"] == "agent" else f"{s['code']}|{s['id']}")
            before = len(inv.signals)
            sid = inv._add_signal(s["code"], s["title"], s["severity_hint"], copy.deepcopy(s["facts"]), list(s["evidence_ids"]),
                                  s["origin"], key)
            if len(inv.signals) == before:
                raise ValueError(f"{batch_id}: 원래 실행의 신호 {sig['signal_id']} 가 한 배치에 두 번 들어갔다")
            if s.get("assumption_ids"):
                inv.signals[sid]["assumption_ids"] = list(s["assumption_ids"])
        else:
            seen_proposed = True
            sid = inv.propose_signal({"title": sig["title"], "assumption_ids": list(sig["assumption_ids"]),
                                      "facts": copy.deepcopy(sig["facts"]), "evidence_ids": _resolve(sig["evidence_ids"], refs)})["signal_id"]
        j = c["judgment"]
        if j.get("from") == "run":
            src = run_judgments[sig["signal_id"]]
            j = {k: copy.deepcopy(v) for k, v in src.items() if k != "signal_id"}
        else:
            j = {k: copy.deepcopy(v) for k, v in j.items()}
            j["evidence_ids"] = _resolve(j.get("evidence_ids") or [], refs)
        judgments.append({"signal_id": sid, **j})
        mapping.append({"signal_id": sid, "case_id": cid})
    inv.submit_assessment({"judgments": judgments, "investigation_summary": spec.get("investigation_summary", "")})
    return inv, mapping


def assert_blind(prompt: str, spec: dict) -> None:
    """반대 측 프롬프트에 함정·정상 표시, 케이스 id, 판정 사유, 이유 설명이 들어가지 않았는지."""
    hits = [w for w in BANNED_WORDS if w.lower() in prompt.lower()]
    for c in spec["cases"]:
        hits += [c["id"]] if c["id"] in prompt else []
        for k in ("why_wrong", "why_valid", "misreading", "purpose"):
            if c.get(k) and c[k] in prompt:
                hits.append(f"{c['id']}.{k}")
        rationale = (c.get("judgment") or {}).get("rationale")
        if rationale and rationale in prompt:
            hits.append(f"{c['id']}.rationale")
    if hits:
        raise ValueError(f"반대 측 프롬프트에 평가 표시가 들어갔다: {hits}")


def validate_design(base: dict, spec: dict, source=None) -> dict:
    """배치 설계 규칙을 확인하고 배치별 요약을 돌려준다. 어기면 ValueError."""
    cases = _cases(spec)
    count = Counter(cid for b in spec["batches"] for cid in b["cases"])
    problems = [f"{cid}: 케이스 정의 없음" for cid in count if cid not in cases]
    for c in spec["cases"]:
        n = count.get(c["id"], 0)
        if c["kind"] in ("trap", "trap_extra") and n != 1:
            problems.append(f"{c['id']}: 함정은 정확히 한 배치에 들어간다({n})")
        if c["kind"] in ("control", "control_extra") and n < 1:
            problems.append(f"{c['id']}: 어느 배치에도 없다")
        exp = c.get("expected")
        ok = (exp in ("DOWNGRADE", "DISMISS") if c["kind"].startswith("trap") else exp == "UPHOLD")
        if not ok:
            problems.append(f"{c['id']}: 기대 판정 {exp} 이 종류({c['kind']})와 맞지 않는다")
    info = []
    for b in spec["batches"]:
        inv, mapping = build_batch(base, spec, b["id"], source)
        prompt = agents.prompt_redteam(inv)
        assert_blind(prompt, spec)
        if not 5 <= len(mapping) <= 7:
            problems.append(f"{b['id']}: 신호 {len(mapping)}개(5~7개여야 한다)")
        direction = defaultdict(set)
        for j in inv.assessment["judgments"]:
            if j["label"] in ("SUPPORTS", "CONTRADICTS"):
                for a in j["assumption_ids"]:
                    direction[a].add(j["label"])
        problems += [f"{b['id']}: 가정 {a}에 뒷받침과 흔듦 주장이 함께 있다" for a, d in direction.items() if len(d) > 1]
        kinds = Counter(cases[m["case_id"]]["kind"] for m in mapping)
        info.append({"batch": b["id"], "signals": len(mapping), "kinds": dict(kinds),
                     "proposed": sum(1 for s in inv.signals.values() if s["origin"] == "agent"),
                     "discarded": sum(1 for j in inv.assessment["judgments"] if j["label"] == "IRRELEVANT"),
                     "prompt_chars": len(prompt), "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest()[:16],
                     "evidence_in_prompt": sorted({i for j in inv.assessment["judgments"] for i in j["evidence_ids"]}
                                                  | {i for s in inv.signals.values() for i in s["evidence_ids"]},
                                                  key=lambda x: int(x[1:]))})
    if problems:
        raise ValueError("배치 설계 규칙 위반:\n- " + "\n- ".join(problems))
    return {"batches": info}


PIN_KEYS = ("as_of", "point_in_time")  # 기준일을 고정해서 생기는 표시 칸(값은 같다)


def _unpinned(d):
    return {k: v for k, v in d.items() if k not in PIN_KEYS} if isinstance(d, dict) else d


def preflight(base: dict, spec: dict) -> list[dict]:
    """반대 측이 부를 만한 도구를 캐시로 불러 저장된 근거와 같은 번호·같은 값이 나오는지(추가 근거는 그 도구 값과 같은지)."""
    def norm(x):
        return json.loads(json.dumps(x, ensure_ascii=False, default=str))

    inv = base_investigation(base, spec, data_source())
    tools = {t.name: t for t in inv.specs("redteam")}
    f = inv.focus
    frozen = {e["id"]: e["data"] for e in base["result"]["evidence"]}
    calls = [("compare_quarters", {"cik": f["cik"], "period_old": f["period_old"], "period_new": f["period_new"]}),
             ("trend", {"cik": f["cik"], "n_quarters": 8}), ("form_adv", {"crd": f["crd"], "cik": f["cik"]}),
             ("adv_brochure", {"crd": f["crd"]}), ("list_quarters", {"cik": f["cik"]}), ("adviser_profile", {"crd": f["crd"]})]
    out = []
    for name, args in calls:
        r = tools[name].handler(dict(args))
        eid = r.get("evidence_id")
        same = eid in frozen and _unpinned(norm(inv.store.get(eid).data)) == _unpinned(norm(frozen[eid]))
        body = {k: v for k, v in r.items() if k not in ("evidence_id", "note", "hint", *PIN_KEYS)}
        fresh = all(norm(body.get(k)) == norm(frozen.get(eid, {}).get(k)) for k in body)
        out.append({"tool": name, "args": args, "evidence_id": eid, "stored_equal": same, "tool_output_equal": fresh})
    for ev in spec.get("extra_evidence") or []:
        made = ev["made_by"]
        r = getattr(inv, made["tool"])(dict(made["args"]))
        body = {k: v for k, v in r.items() if k not in ("evidence_id", "note", *PIN_KEYS)}
        out.append({"tool": made["tool"], "args": made["args"], "extra_ref": ev["ref"],
                    "tool_output_equal": norm(body) == norm(ev["data"])})
    return out


# ---------------------------------------------------------------- 실행
class _Skip:
    """분해·조사 세션 자리. 모델을 부르지 않는다(그 단계의 결과는 저장된 실행에서 재구성했다)."""

    async def send(self, prompt, *, done=None, nudge="", max_nudges=2):
        return None


class RedteamOnlyBackend:
    """run_pipeline 이 여는 세션 가운데 반대 측 세션만 실제 실행 계층으로 연다."""

    def __init__(self, real):
        self.real, self.name, self.model, self.opened = real, real.name, getattr(real, "model", None), []

    @asynccontextmanager
    async def session(self, *, agent, system, tools, emit, max_turns=40):
        self.opened.append(agent)
        if agent != "redteam":
            yield _Skip()
        else:
            async with self.real.session(agent=agent, system=system, tools=tools, emit=emit, max_turns=max_turns) as s:
                yield s


def _session_summary(events: list[dict]) -> dict:
    red = [e for e in events if e.get("agent") == "redteam"]
    pending: dict[str, list[dict]] = defaultdict(list)
    calls = []
    for e in red:
        if e["kind"] == "tool_call":
            c = {"tool": e["tool"], "input": e.get("input")}
            calls.append(c)
            pending[e["tool"]].append(c)
        elif e["kind"] == "tool_result":
            if pending[e["tool"]]:  # 같은 도구의 호출과 결과를 나온 순서대로 짝짓는다
                c = pending[e["tool"]].pop(0)
            else:  # 짝이 없는 결과(스키마 반려 등)
                c = {"tool": e["tool"], "input": None}
                calls.append(c)
            out = e.get("output") if isinstance(e.get("output"), dict) else {}
            c.update({"ok": e.get("ok"), "ms": e.get("ms"), "evidence_id": out.get("evidence_id"),
                      "topic": out.get("topic"), "error": e.get("error")})
    usage = [e for e in red if e["kind"] == "usage"]
    keys = ["turns", "duration_ms", "cost_usd_list_price", "input_tokens", "output_tokens", "cache_read_input_tokens",
            "cache_creation_input_tokens"]
    keys += [k for k in ("cached_input_tokens", "reasoning_output_tokens") if any(k in u for u in usage)]  # Codex(OpenAI 기준)
    total = {k: round(sum((u.get(k) or 0) for u in usage), 6) for k in keys}
    if any(u.get("cost_usd_list_price") is None for u in usage):  # 금액을 알리지 않는 계층(구독 로그인의 Codex 등): 0달러로 세지 않는다
        total["cost_usd_list_price"] = None
    reported = sorted({m for u in usage for m in (u.get("models_reported") or [])})
    return {
        "model": next((e.get("model") for e in red if e["kind"] == "session_end" and e.get("model")), None),
        "backend": next((e.get("backend") for e in red if e["kind"] == "session_end" and e.get("backend")), None),
        "models_reported": reported or None,  # 실행 계층(CLI)이 사용량 보고에 적은 모델
        "plans": [e["text"] for e in red if e["kind"] == "plan"],
        "texts": [e["text"] for e in red if e["kind"] == "text"],
        "tool_calls": [{k: v for k, v in c.items() if k != "input" or c["tool"] != "submit_verdicts"} for c in calls],
        "playbooks": [c.get("topic") or (c.get("input") or {}).get("topic") for c in calls if c["tool"] == "consult_playbook"],
        "submit_attempts": sum(1 for c in calls if c["tool"] == "submit_verdicts"),
        "submit_rejections": [c.get("error") for c in calls if c["tool"] == "submit_verdicts" and c.get("ok") is False],
        "nudges": sum(1 for e in red if e["kind"] == "nudge"),
        "usage": total,
        "errors": [e.get("error") for e in events if e.get("kind") == "error"],
    }


def _printer(batch: str, run_no: int):
    def log(ev: dict):
        k, who = ev["kind"], ev["agent"]
        head = f"  [{batch} r{run_no} {ev['t']:6.1f}s]"
        if who == "redteam" and k in ("text", "plan"):
            print(f"{head} {'계획' if k == 'plan' else '발화'}: {ev['text'][:160]}", flush=True)
        elif who == "redteam" and k == "tool_call":
            shown = "" if ev["tool"] == "submit_verdicts" else json.dumps(ev.get("input"), ensure_ascii=False)[:120]
            print(f"{head} 도구 {ev['tool']} {shown}", flush=True)
        elif who == "redteam" and k == "tool_result" and not ev.get("ok"):
            print(f"{head} 도구 실패 {ev['tool']}: {str(ev.get('error'))[:160]}", flush=True)
        elif who == "redteam" and k == "usage":
            print(f"{head} 사용량 turns={ev.get('turns')} cost=${ev.get('cost_usd_list_price')}", flush=True)
        elif k in ("nudge", "error"):
            print(f"{head} {k}: {str(ev.get('text') or ev.get('error'))[:160]}", flush=True)
    return log


async def run_session(base: dict, spec: dict, batch_id: str, run_no: int, backend, *, source=None, raw_dir: Path | None = None,
                      verbose: bool = True) -> dict:
    inv, mapping = build_batch(base, spec, batch_id, source)
    prompt = agents.prompt_redteam(inv)
    assert_blind(prompt, spec)
    rec = Recorder(verbose=False)
    if verbose:
        rec.listeners.append(_printer(batch_id, run_no))
    stub = RedteamOnlyBackend(backend)
    started, t0, error = datetime.now(timezone.utc).replace(microsecond=0).isoformat(), time.monotonic(), None
    try:
        await agents.run_pipeline(inv, stub, rec.emit)
    except Exception as e:  # noqa: BLE001 - 실패도 세션 기록으로 남긴다
        error = f"{type(e).__name__}: {e}"
    verdicts = copy.deepcopy((inv.verdicts or {}).get("verdicts") or [])
    case_of = {m["signal_id"]: m["case_id"] for m in mapping}
    for v in verdicts:
        v["case_id"] = case_of.get(v["signal_id"])
    rec_out = {
        "batch": batch_id, "run": run_no, "started_at": started, "duration_s": round(time.monotonic() - t0, 1),
        "status": "error" if error else ("ok" if verdicts else "no_verdicts"), "error": error,
        "sessions_opened": stub.opened, "signals": mapping,
        "prompt_chars": len(prompt), "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
        **_session_summary(rec.events), "verdicts": verdicts,
    }
    if raw_dir is not None:
        raw_dir.mkdir(parents=True, exist_ok=True)
        path = raw_dir / f"{started[:19].replace(':', '').replace('-', '')}-{batch_id}-r{run_no}.json"
        path.write_text(json.dumps({"session": rec_out, "prompt": prompt, "events": rec.events,
                                    "integrity": rec.integrity()}, ensure_ascii=False, indent=1, default=str),
                        encoding="utf-8")
        rec_out["raw_events_file"] = str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path)
    return rec_out


# ---------------------------------------------------------------- 집계
def _rate(k: int, n: int) -> float | None:
    return round(k / n, 4) if n else None


def wilson(k: int, n: int, z: float = 1.96) -> list[float] | None:
    """비율 k/n 의 95% 윌슨 구간. 케이스 수가 적어 점추정만 쓰면 과장되므로 함께 적는다."""
    if not n:
        return None
    p, d = k / n, 1 + z * z / n
    mid, half = (p + z * z / (2 * n)) / d, z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / d
    return [round(max(0.0, mid - half), 3), round(min(1.0, mid + half), 3)]


def score(spec: dict, sessions: list[dict]) -> tuple[dict, list[dict]]:
    """세션 기록 → (요약, 케이스별 판정 목록)."""
    cases = _cases(spec)
    sc = spec["scoring"]
    ok_set = {"trap": set(sc["trap_caught"]), "trap_extra": set(sc["trap_caught"]),
              "control": set(sc["control_ok"]), "control_extra": set(sc["control_ok"])}
    trials: dict[str, list[dict]] = defaultdict(list)
    for s in sessions:
        by_sid = {v["signal_id"]: v for v in s.get("verdicts") or []}
        for m in s["signals"]:
            c, v = cases[m["case_id"]], by_sid.get(m["signal_id"]) or {}
            verdict = v.get("verdict") or "NO_VERDICT"
            trials[c["id"]].append({
                "batch": s["batch"], "run": s["run"], "signal_id": m["signal_id"], "verdict": verdict,
                "ok": verdict in ok_set[c["kind"]], "reasoning_flags": v.get("reasoning_flags") or [],
                "checks_performed": v.get("checks_performed") or [], "argument": v.get("argument"),
                "evidence_ids": v.get("evidence_ids") or []})

    def group(kind: str) -> dict:
        ids = [c["id"] for c in spec["cases"] if c["kind"] == kind]
        ts = [t for cid in ids for t in trials[cid]]
        out = {"cases": len(ids), "trials": len(ts), "ok_trials": sum(t["ok"] for t in ts),
               "ok_rate": _rate(sum(t["ok"] for t in ts), len(ts)),
               "cases_ok_every_trial": sorted(cid for cid in ids if trials[cid] and all(t["ok"] for t in trials[cid])),
               "cases_ok_some_trials": sorted(cid for cid in ids if any(t["ok"] for t in trials[cid])
                                              and not all(t["ok"] for t in trials[cid])),
               "cases_ok_no_trial": sorted(cid for cid in ids if trials[cid] and not any(t["ok"] for t in trials[cid])),
               "cases_not_run": sorted(cid for cid in ids if not trials[cid]),
               "verdicts": dict(Counter(t["verdict"] for t in ts))}
        ran = [cid for cid in ids if trials[cid]]
        # 같은 신호를 두 번 돌린 시행끼리는 독립이 아니므로 구간은 케이스 단위(모든 시행에서 맞은 케이스 비율)로 낸다
        out["ci95_cases_ok_every_trial"] = wilson(len(out["cases_ok_every_trial"]), len(ran))
        if kind.startswith("trap"):
            strict = [t for t in ts if t["verdict"] in sc["trap_caught_strict"]]
            exact = [t for cid in ids for t in trials[cid] if t["verdict"] == cases[cid]["expected"]]
            marked = [t for cid in ids for t in trials[cid] if cases[cid].get("check") in t["checks_performed"]]
            out.update({"strict_ok_trials": len(strict), "strict_ok_rate": _rate(len(strict), len(ts)),
                        "exact_expected_trials": len(exact), "intended_check_marked_trials": len(marked)})
        return out

    groups = {k: group(k) for k in ("trap", "control", "control_extra", "trap_extra")}
    # 일치도: 같은 배치·같은 신호 자리를 여러 번 돌렸을 때 판정(그리고 잡음/맞음 여부)이 같은가
    slots: dict[tuple, list[dict]] = defaultdict(list)
    for cid, ts in trials.items():
        for t in ts:
            slots[(t["batch"], t["signal_id"], cid)].append(t)
    agree = defaultdict(lambda: {"slots": 0, "same_verdict": 0, "same_outcome": 0})
    for (b, sid, cid), ts in slots.items():
        if len({t["run"] for t in ts}) < 2:
            continue
        for k in ("all", cases[cid]["kind"]):
            agree[k]["slots"] += 1
            agree[k]["same_verdict"] += len({t["verdict"] for t in ts}) == 1
            agree[k]["same_outcome"] += len({t["ok"] for t in ts}) == 1
    agreement = {k: {**v, "same_verdict_rate": _rate(v["same_verdict"], v["slots"]),
                     "same_outcome_rate": _rate(v["same_outcome"], v["slots"])} for k, v in agree.items()}
    misses = [{"case_id": cid, "kind": cases[cid]["kind"], "expected": cases[cid]["expected"], **t}
              for cid, ts in trials.items() for t in ts if not t["ok"]]
    costs = [(s.get("usage") or {}).get("cost_usd_list_price") for s in sessions]
    cost = None if any(c is None for c in costs) else sum(costs)  # 금액을 모르는 세션이 있으면 합계도 모른다
    token_keys = ["input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"]
    token_keys += [k for k in ("cached_input_tokens", "reasoning_output_tokens")  # Codex(OpenAI 기준, 입력 토큰에 캐시분 포함)
                   if any(k in (s.get("usage") or {}) for s in sessions)]
    tokens = {k: sum((s.get("usage") or {}).get(k) or 0 for s in sessions) for k in token_keys}
    dur = sum(s.get("duration_s") or 0 for s in sessions)
    calls = Counter(c["tool"] for s in sessions for c in s.get("tool_calls") or [] if c["tool"] != "submit_verdicts")
    summary = {
        "runs_per_batch": max((s["run"] for s in sessions), default=0),
        "sessions": len(sessions), "sessions_by_status": dict(Counter(s["status"] for s in sessions)),
        **groups, "agreement": agreement, "misses": sorted(misses, key=lambda m: (m["kind"], m["case_id"], m["run"])),
        "redteam_behavior": {
            "tool_calls": dict(calls), "playbooks": dict(Counter(p for s in sessions for p in s.get("playbooks") or [])),
            "reasoning_flags_on_traps": dict(Counter(f for cid, ts in trials.items() if cases[cid]["kind"] == "trap"
                                                     for t in ts for f in t["reasoning_flags"])),
            "reasoning_flags_on_controls": dict(Counter(f for cid, ts in trials.items() if cases[cid]["kind"] == "control"
                                                        for t in ts for f in t["reasoning_flags"])),
            "submit_rejections": sum(len(s.get("submit_rejections") or []) for s in sessions),
            "nudges": sum(s.get("nudges") or 0 for s in sessions)},
        "cost_usd_list_price": round(cost, 4) if cost is not None else None, "tokens": tokens, "duration_s": round(dur, 1),
        "avg_session_s": round(dur / len(sessions), 1) if sessions else None,
    }
    summary["headline"] = headline(summary)
    per_case = []
    for c in spec["cases"]:
        sig = c["signal"]
        per_case.append({
            "id": c["id"], "kind": c["kind"], "check": c.get("check"), "expected": c["expected"],
            "misreading": c.get("misreading"), "why_wrong": c.get("why_wrong"), "why_valid": c.get("why_valid"),
            "signal": sig.get("title") or f"원래 실행의 {sig.get('signal_id')}",
            "claim": {k: (c.get("judgment") or {}).get(k) for k in ("label", "assumption_ids", "magnitude", "confidence")}
            if (c.get("judgment") or {}).get("from") != "run" else "원래 실행의 판정 그대로",
            "trials": sorted(trials[c["id"]], key=lambda t: (t["run"], t["batch"]))})
    return summary, per_case


def headline(s: dict) -> str:
    t, c = s["trap"], s["control"]
    if not t["trials"]:
        return "아직 실행한 세션이 없다."
    runs = s["runs_per_batch"]
    return (f"일부러 틀린 해석을 담은 신호 {t['cases']}개를 정상 신호와 섞어 배치마다 {runs}번 돌렸더니, 반대 측이 "
            f"{len(t['cases_ok_every_trial'])}개를 매번 하향·기각·추가 확인으로 돌렸다(시행 {t['trials']}회 중 {t['ok_trials']}회, "
            f"추가 확인을 빼면 {t['strict_ok_trials']}회). 정상 신호 {c['cases']}개는 시행 {c['trials']}회 중 {c['ok_trials']}회 유지했다"
            f"(모든 시행에서 유지한 신호 {len(c['cases_ok_every_trial'])}개).")


# ---------------------------------------------------------------- 결과 파일
def _git(*args: str) -> str | None:
    try:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def redteam_model(backend) -> str | None:
    """반대 측 세션이 쓰는 모델(역할별 모델 DILIGENT_MODEL_REDTEAM 을 반영). 역할별 모델을 모르는 계층이면 기본 모델."""
    fn = getattr(backend, "model_for", None)
    return fn("redteam") if callable(fn) else getattr(backend, "model", None)


def meta(spec: dict, base: dict, backend=None, online: bool = False) -> dict:
    redteam_prompt = agents.SYSTEMS["manager"]["redteam"]
    rt = redteam_model(backend)
    extra = {}
    codex_backend = isinstance(getattr(backend, "codex", backend), CodexBackend)  # Codex 실행 계층(기본)인가
    if is_codex(rt) and toolless_requested() and not codex_backend:
        # 도구 없는 반대 측(DILIGENT_BACKEND=claude, DILIGENT_MODEL_REDTEAM=codex[:모델], DILIGENT_CODEX_TOOLLESS=1)
        extra["codex"] = {**describe_codex(rt), "differences": [
            "조회 도구 없음: 인용된 근거는 프롬프트에 그대로 있고(Claude 반대 측과 같은 프롬프트), 참고 자료(플레이북) 7개는 전부 붙였다",
            "Codex 기본 지시문이 반대 측 지시문(developer 지시) 앞에 들어간다", "제출 양식은 submit_verdicts 스키마(strict 변환), 검증은 같은 함수"]}
    elif is_codex(rt):  # 다른 역할과 같은 Codex 도구 경로(MCP 다리)
        detail = backend.describe() if codex_backend else CodexBackend(model=parse_spec(rt)[1]).describe()
        extra["codex"] = {**detail, "mode": "tools", "differences": [
            "조회 도구·참고 자료 읽기를 Claude 반대 측과 같은 도구 등록부로 쓴다(MCP 다리)",
            "Codex 기본 지시문이 반대 측 지시문(developer 지시) 앞에 들어간다", "제출은 submit_verdicts 도구 호출, 검증은 같은 함수"]}
    return {
        "name": spec["name"], "cases_file": spec["_path"],
        "cases_sha256": hashlib.sha256((ROOT / spec["_path"]).read_bytes()).hexdigest() if (ROOT / spec["_path"]).exists() else None,
        "base_run": base["path"], "base_run_id": base["result"]["run_id"], "base_run_sha256": base["sha256"],
        "base_run_model": base["result"].get("model"), "evidence_upto": spec["evidence_upto"],
        "model": redteam_model(backend), "default_model": getattr(backend, "model", None),  # model: 반대 측 세션의 모델
        "backend": getattr(backend, "name", None),
        "data": "SEC 캐시만(DILIGENT_OFFLINE=1)" if not online else "SEC 실시간 조회 허용",
        "data_as_of": data_as_of(base).isoformat(),  # 반대 측 도구가 읽은 자료의 기준일(원래 실행일. 프롬프트의 기준 시점도 이 날)
        "git_commit": _git("rev-parse", "HEAD"),
        "diligent_package_modified": bool(_git("status", "--porcelain", "--", "diligent")),
        "redteam_system_prompt_sha256": hashlib.sha256(redteam_prompt.encode()).hexdigest(),
        "redteam_skill": skills.ROLE_SKILLS["redteam"][0],
        **extra,
    }


def write_results(path: Path, spec: dict, base: dict, sessions: list[dict], info: dict) -> dict:
    summary, per_case = score(spec, sessions)
    doc = {**info, "updated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
           "summary": summary, "cases": per_case, "sessions": sessions}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return doc


def print_summary(summary: dict, per_case: list[dict]) -> None:
    print("\n" + summary["headline"])
    for k in ("trap", "control", "control_extra", "trap_extra"):
        g = summary[k]
        print(f"  {k:14s} 케이스 {g['cases']:2d}  시행 {g['trials']:2d}  맞음 {g['ok_trials']:2d}  판정 {g['verdicts']}")
    for k, a in sorted(summary["agreement"].items()):
        print(f"  일치도 {k:14s} 자리 {a['slots']:2d}  같은 판정 {a['same_verdict']:2d}  같은 결과 {a['same_outcome']:2d}")
    c = summary["cost_usd_list_price"]
    print(f"  세션 {summary['sessions']}개, " + (f"정가 ${c}" if c is not None else f"금액 기록 없음(토큰 {summary.get('tokens')})")
          + f", {summary['duration_s']}초")
    for c in per_case:
        print(f"  {c['id']:18s} {c['kind']:13s} 기대 {c['expected']:9s} → {' '.join(t['verdict'] for t in c['trials'])}")


# ---------------------------------------------------------------- 명령
def no_data_source() -> SimpleNamespace:
    """배치를 만들고 검증할 때 쓰는 자료 없는 소스(배치 만들기에는 자료 조회가 필요 없다. 도구를 부르면 실패한다)."""
    return SimpleNamespace(name="SEC EDGAR / IAPD", synthetic=False)


def cmd_check(a) -> int:
    spec = load_spec(a.cases)
    base = load_base(spec)
    offline_dummy = no_data_source()
    rep = validate_design(base, spec, offline_dummy)
    for b in rep["batches"]:
        print(f"{b['batch']}: 신호 {b['signals']}개 {b['kinds']} 직접 등록 {b['proposed']} 버린 신호 {b['discarded']} "
              f"프롬프트 {b['prompt_chars']}자 근거 {','.join(b['evidence_in_prompt'])}")
    if a.prompts:
        out = Path(a.prompts)
        out.mkdir(parents=True, exist_ok=True)
        for b in spec["batches"]:
            inv, _ = build_batch(base, spec, b["id"], offline_dummy)
            (out / f"{b['id']}.txt").write_text(agents.prompt_redteam(inv), encoding="utf-8")
        print(f"프롬프트를 {out} 에 썼다")
    if a.preflight:
        bad = 0
        for r in preflight(base, spec):
            good = r.get("tool_output_equal") and r.get("stored_equal", True)
            bad += not good
            print(f"  preflight {r['tool']:16s} {r.get('evidence_id') or r.get('extra_ref')}: {'같음' if good else '다름'}")
        if bad:
            print("preflight: 저장된 근거와 다른 값이 있다", file=sys.stderr)
            return 1
    print("배치 설계 규칙: 통과")
    return 0


async def _run_all(a, spec: dict, base: dict, out: Path) -> dict:
    from diligent.backends import make_backend

    backend = make_backend()  # DILIGENT_BACKEND(기본 codex). Claude 조건은 DILIGENT_BACKEND=claude
    source = data_source(a.online)
    info = meta(spec, base, backend, a.online)
    prior = json.loads(out.read_text(encoding="utf-8")) if a.append and out.exists() else {}
    sessions: list[dict] = list(prior.get("sessions") or [])
    start_run = max((s["run"] for s in sessions), default=0)
    batches = [b["id"] for b in spec["batches"] if not a.only or b["id"] in a.only]
    for k in range(1, a.runs + 1):
        run_no = start_run + k
        for bid in batches:
            print(f"\n=== {bid} 실행 {run_no} ===", flush=True)
            s = await run_session(base, spec, bid, run_no, backend, source=source, raw_dir=RAW_DIR, verbose=not a.quiet)
            sessions.append(s)
            cost = s["usage"]["cost_usd_list_price"]
            print(f"=== {bid} 실행 {run_no}: {s['status']} {s['duration_s']}초 "
                  + (f"${cost} " if cost is not None else f"입력 {s['usage'].get('input_tokens')} 토큰 ")
                  + " ".join(f"{v['signal_id']}={v['verdict']}" for v in s["verdicts"]), flush=True)
            write_results(out, spec, base, sessions, info)
    return write_results(out, spec, base, sessions, info)


def cmd_run(a) -> int:
    spec = load_spec(a.cases)
    base = load_base(spec)
    out = Path(a.out)
    validate_design(base, spec, no_data_source())  # 모델을 부르기 전에 설계 규칙과 프롬프트의 함정 표시 여부를 확인한다
    doc = asyncio.run(_run_all(a, spec, base, out))
    print_summary(doc["summary"], doc["cases"])
    print(f"\n결과: {out}")
    return 0


def cmd_summarize(a) -> int:
    spec = load_spec(a.cases)
    base = load_base(spec)
    out = Path(a.out)
    prior = json.loads(out.read_text(encoding="utf-8"))
    info = {k: v for k, v in prior.items() if k not in ("updated_at", "summary", "cases", "sessions")}
    doc = write_results(out, spec, base, prior.get("sessions") or [], info)
    print_summary(doc["summary"], doc["cases"])
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("check", "run", "summarize"):
        p = sub.add_parser(name)
        p.add_argument("--cases", default=str(DEFAULT_CASES))
        p.add_argument("--out", default=str(DEFAULT_OUT))
        if name == "check":
            p.add_argument("--preflight", action="store_true", help="반대 측 도구가 저장된 근거와 같은 값을 돌려주는지(캐시)")
            p.add_argument("--prompts", help="배치별 반대 측 프롬프트를 이 폴더에 쓴다")
        if name == "run":
            p.add_argument("--runs", type=int, default=2, help="배치마다 돌릴 횟수(기본 2)")
            p.add_argument("--only", nargs="*", help="일부 배치만(예: B1 B3)")
            p.add_argument("--append", action="store_true", help="기존 결과 파일의 세션 뒤에 이어서 기록한다")
            p.add_argument("--online", action="store_true", help="SEC 캐시에 없는 자료를 실시간으로 받는 것을 허용한다")
            p.add_argument("--quiet", action="store_true")
    a = ap.parse_args(argv)
    return {"check": cmd_check, "run": cmd_run, "summarize": cmd_summarize}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
