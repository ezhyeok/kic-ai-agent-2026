"""역할별 첫 요청의 공통 앞부분(프롬프트 캐시) 오프라인 점검. 모델을 부르지 않는다.

Codex 실행(codex_backend.run_codex)을 가짜로 바꿔, 세션이 실제로 보낼 실행 인자와 표준 입력만 잡는다. 저장된 점검 두 건(같은
모드, 다른 운용사·펀드)으로 역할마다 첫 요청을 만들고, 두 요청이 처음부터 몇 글자(토큰)까지 같은지 잰다.

요청 하나 = 도구 정의(MCP tools/list. Codex 가 붙이는 이름 'mcp__diligent__…' 순서) + developer 지시문(실행 인자의
developer_instructions) + Codex 실행 환경 안내(environment_context, 켜져 있을 때. 작업 폴더 경로가 들어간다) + 표준 입력으로
보내는 글. 이 순서는 OpenAI 가 요청을 펼치는 순서를 짐작한 것이다(Codex 기본 지시문 → 도구 → developer 메시지 → 사용자 메시지).
Codex 기본 지시문과 Codex 자체 도구는 모든 요청에 같으므로 세지 않는다(실제 공통 앞부분은 그만큼 더 길다).

    .venv/bin/python scripts/prompt_prefix.py                         # 지금 코드
    .venv/bin/python scripts/prompt_prefix.py --baseline 93cd7a2      # 그 커밋의 코드와 나란히(git archive 로 임시 폴더에 푼다)
    .venv/bin/python scripts/prompt_prefix.py --baseline HEAD --json docs/eval/prompt_prefix.json

토큰 수는 o200k_base 어휘로 센 근사다(시스템 python3 의 tiktoken 과 어휘 파일이 있을 때만. --vocab, DILIGENT_O200K_VOCAB).
GPT 모델의 실제 토크나이저와 다를 수 있다. 없으면 글자 수만 낸다.
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
from datetime import date
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
PAIRS = {  # 저장소에 들어 있는 시연 점검(같은 모드, 다른 대상)
    "manager": ("demo_runs/20261111-101456-2d5ed2.json", "demo_runs/20261111-083402-80c727.json"),  # Akre, Polen
    "fund": ("demo_runs/20261111-134602-c8d215.json", "demo_runs/20261111-101253-a8f689.json"),  # VOO, ARKK
}
KINDS = ("decomposer", "investigator", "redteam", "brief")  # brief: 조사 세션의 두 번째 요청(최종 브리프)
KIND_LABEL = {"decomposer": "가정 분해 첫 요청", "investigator": "조사·판정 첫 요청", "redteam": "반대 측 첫 요청",
              "brief": "조사 세션 둘째 요청(브리프)"}
SECTIONS = ("tools", "developer", "env", "user")
SECTION_LABEL = {"tools": "도구 정의", "developer": "developer 지시문", "env": "실행 환경 안내", "user": "사용자 요청"}
# Codex 0.160 의 environment_context 와 같은 뼈대(정확한 글은 Codex 안에 있다). 공통 앞부분을 끊는 것은 작업 폴더 경로다.
ENV_TEMPLATE = ("<environment_context>\n  <cwd>{cwd}</cwd>\n  <approval_policy>never</approval_policy>\n"
                "  <sandbox_mode>read-only</sandbox_mode>\n  <network_access>restricted</network_access>\n"
                "  <shell>bash</shell>\n</environment_context>")
DEFAULT_VOCAB = "/usr/lib/code-server/lib/vscode/extensions/copilot/dist/o200k_base.tiktoken"


# ---------------------------------------------------------------- 저장된 점검 → 그 시점의 조사 상태
class _Store:
    """저장된 근거(evidence)를 반대 측 프롬프트가 읽는 모양(get(i).data, exists(i))으로."""

    def __init__(self, evidence: list[dict]):
        self.items = {e["id"]: e for e in evidence}

    def exists(self, eid: str) -> bool:
        return eid in self.items

    def get(self, eid: str):
        return SimpleNamespace(**self.items[eid])

    def all(self) -> list[dict]:
        return list(self.items.values())


def rebuild(doc: dict):
    """저장된 점검으로 조사 상태를 다시 만든다(네트워크 없이). 펀드는 저장된 펀드 정보로 대상 펀드를 정해 둔다."""
    from diligent.sec_client import SecClient
    from diligent.sources import SecSource
    from diligent.tools import Investigation

    r = doc["result"]
    inp = r["input"]
    as_of = date.fromisoformat(inp["as_of"]) if inp.get("as_of") else None
    if (inp.get("mode") or "manager") == "fund":
        from diligent import nport
        from diligent.fund_review import FundInvestigation
        from diligent.fund_source import FundSource

        f = inp["fund"]
        prof = next((e["data"] for e in r["evidence"] if e.get("type") == "fund_profile"), {})
        classes = tuple(nport.FundClass(c["class_id"], c.get("class_name") or "", c.get("ticker") or "")
                        for c in prof.get("classes") or []) or (nport.FundClass(f["class_id"], "", f.get("ticker") or ""),)
        series = nport.FundSeries(series_id=f["series_id"], name=f["name"], registrant_cik=f["registrant_cik"],
                                  registrant_name=f["registrant_name"], classes=classes)
        src = FundSource(f["query"], client=SecClient(offline=True), as_of=as_of)
        src._resolved = (series, next((c for c in classes if c.class_id == f.get("class_id")), None))
        inv = FundInvestigation(source=src, manager_query=inp["manager"], thesis=inp["thesis"], as_of=as_of,
                                mandate=inp.get("mandate") or {}, fund_query=f["query"], thesis_source=inp.get("thesis_source"))
        inv.brief_notes = lambda: []  # 펀드 참고 사항은 공시를 다시 읽어야 한다(여기서는 비교 대상이 아니다)
    else:
        inv = Investigation(source=SecSource(SecClient(offline=True)), manager_query=inp["manager"], thesis=inp["thesis"],
                            as_of=as_of, mandate=inp.get("mandate") or {}, manager_hint=inp.get("manager_hint") or {})
    inv.assumptions = r.get("assumptions") or []
    inv.thesis_bias_flags = r.get("thesis_bias_flags") or []
    inv.assumptions_source = r.get("assumptions_source") or {"kind": "decomposed"}
    inv.focus = dict(r.get("focus") or {})
    inv.signals = {s["id"]: {**s, "_key": s["id"]} for s in r.get("signals") or []}
    inv.assessment = r.get("assessment") or {"judgments": []}
    inv.verdicts = r.get("verdicts") or {"verdicts": []}
    inv.store = _Store(r.get("evidence") or [])
    return inv


def investigator_conversation(doc: dict) -> list[tuple[str, object]]:
    """조사 단계(② 조사·판정)에서 조사 에이전트가 한 발화와 도구 호출(입력·결과)을 순서대로. 브리프 요청의 앞선 대화가 된다."""
    events = doc["events"]
    start = next((i for i, e in enumerate(events) if e.get("kind") == "phase" and e.get("name") == "investigate"), 0)
    end = next((i for i, e in enumerate(events) if i > start and e.get("kind") == "phase" and e.get("name") == "redteam"),
               len(events))
    out, pending = [], []
    for e in events[start:end]:
        if e.get("agent") != "investigator":
            continue
        if e["kind"] == "text":
            out.append(("say", e.get("text") or ""))
        elif e["kind"] == "tool_call":
            pending.append(e.get("input"))
        elif e["kind"] == "tool_result":
            rec = {"tool": e.get("tool"), "input": pending.pop(0) if pending else None, "ok": bool(e.get("ok")),
                   "ms": e.get("ms") or 0}
            rec.update({"output": e.get("output")} if e.get("ok") else {"error": e.get("error")})
            out.append(("tool", rec))
    return out


# ---------------------------------------------------------------- 요청 하나 만들기(지금 불러온 코드로)
def render(doc: dict, kind: str, workroot: Path) -> dict:
    """그 역할의 첫 요청(kind=brief 면 조사 세션의 두 번째 요청)을 구획별 글로. Codex 는 실행하지 않는다.
    workroot 는 서버처럼 모든 세션이 함께 쓰는 작업 폴더의 상위(DILIGENT_CODEX_CWD 자리)다."""
    import diligent.codex_backend as cb
    from diligent import agents

    inv = rebuild(doc)
    mode = agents.mode_of(inv)
    role = "investigator" if kind == "brief" else kind
    s = cb.CodexAgentSession(agent=role, system=agents.SYSTEMS[mode][role], tools=inv.specs(role), emit=lambda *a, **k: None,
                             model="gpt-6.1-sol", effort="medium", cli="codex", workroot=workroot, timeout=60, max_calls=60)
    s.bridge.port = 9  # 다리 서버는 열지 않는다(실행 인자에 넣을 주소만 필요)
    captured: list[dict] = []
    feed = investigator_conversation(doc) if kind == "brief" else []

    async def fake_run(argv, prompt, *, cwd, env, timeout, on_event):
        captured.append({"argv": list(argv), "stdin": prompt, "cwd": str(cwd)})
        if len(captured) == 1:  # 조사 요청의 진행(발화, 도구 호출과 결과)을 세션 기록에 흘린다
            for what, item in feed:
                if what == "say":
                    on_event({"type": "item.completed", "item": {"type": "agent_message", "text": item}})
                else:
                    s._on_call(item)
        return cb.CodexRun(returncode=0)

    async def go():
        if kind == "brief":
            await s.send(agents.prompt_investigate(inv))
            await s.send(agents.prompt_brief(inv))
        else:
            fn = {"decomposer": agents.prompt_decompose, "investigator": agents.prompt_investigate,
                  "redteam": agents.prompt_redteam}[kind]
            await s.send(fn(inv))

    real = cb.run_codex
    cb.run_codex = fake_run
    try:
        asyncio.run(go())
    finally:
        cb.run_codex = real
    sent = captured[-1]
    argv = sent["argv"]
    developer = json.loads(next(a for a in argv if a.startswith("developer_instructions=")).split("=", 1)[1])
    env = "" if "include_environment_context=false" in argv else ENV_TEMPLATE.format(cwd=sent["cwd"])
    listed = asyncio.run(s.bridge._rpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}))["result"]["tools"]
    tools = "\n".join(json.dumps({"name": f"mcp__diligent__{t['name']}", "description": t["description"],
                                  "parameters": t["inputSchema"]}, ensure_ascii=False)
                      for t in sorted(listed, key=lambda t: t["name"]))
    return {"tools": tools, "developer": developer, "env": env, "user": sent["stdin"]}


def render_all(pairs: dict) -> dict:
    out = {}
    with tempfile.TemporaryDirectory(prefix="prefix-check-") as d:
        workroot = Path(d) / "codex"
        for mode, paths in pairs.items():
            docs = [json.loads((ROOT / p).read_text(encoding="utf-8")) for p in paths]
            out[mode] = {"runs": [x["result"]["run_id"] for x in docs],
                         "managers": [x["result"]["input"]["manager"] for x in docs],
                         "requests": [{k: render(x, k, workroot) for k in KINDS} for x in docs]}
    return out


# ---------------------------------------------------------------- 재기
def joined(parts: dict) -> tuple[str, list[tuple[str, int, int]]]:
    """구획을 이어 붙인 요청 글과 구획별 [시작, 끝) 위치."""
    text, spans = "", []
    for name in SECTIONS:
        if not parts.get(name):
            continue
        if text:
            text += "\n\n"
        spans.append((name, len(text), len(text) + len(parts[name])))
        text += parts[name]
    return text, spans


def common_prefix(a: str, b: str) -> int:
    n = min(len(a), len(b))
    i = 0
    while i < n and a[i] == b[i]:
        i += 1
    return i


def section_at(spans, pos: int) -> str:
    for name, s, e in spans:
        if s <= pos < e or (pos == e and name == spans[-1][0]):
            return name
    return spans[-1][0] if spans else "-"


class Tokens:
    """o200k_base 어휘로 토큰 수를 센다(근사). 시스템 python3 의 tiktoken 을 쓴다. 쓸 수 없으면 None."""

    def __init__(self, python: str, vocab: str | None):
        self.python, self.vocab, self.ok = python, vocab, bool(vocab and Path(vocab).is_file())

    PROGRAM = r"""
import json, sys, tiktoken
data = open(sys.argv[1], "rb").read()
ranks, i = {}, 0
while i < len(data):
    n = data[i]; i += 1
    ranks[data[i:i + n]] = len(ranks); i += n
pat = "|".join([r"[^\r\n\p{L}\p{N}]?[\p{Lu}\p{Lt}\p{Lm}\p{Lo}\p{M}]*[\p{Ll}\p{Lm}\p{Lo}\p{M}]+(?i:'s|'t|'re|'ve|'m|'ll|'d)?",
                r"[^\r\n\p{L}\p{N}]?[\p{Lu}\p{Lt}\p{Lm}\p{Lo}\p{M}]+[\p{Ll}\p{Lm}\p{Lo}\p{M}]*(?i:'s|'t|'re|'ve|'m|'ll|'d)?",
                r"\p{N}{1,3}", r" ?[^\s\p{L}\p{N}]+[\r\n/]*", r"\s*[\r\n]+", r"\s+(?!\S)", r"\s+"])
enc = tiktoken.Encoding("o200k_base_local", pat_str=pat, mergeable_ranks=ranks, special_tokens={})
texts = json.load(open(sys.argv[2], encoding="utf-8"))
print(json.dumps([len(enc.encode_ordinary(t)) for t in texts]))
"""

    def count(self, texts: list[str]) -> list[int] | None:
        if not self.ok or not texts:
            return None
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "texts.json"
            p.write_text(json.dumps(texts, ensure_ascii=False), encoding="utf-8")
            try:
                r = subprocess.run([self.python, "-c", self.PROGRAM, self.vocab, str(p)], capture_output=True, text=True,
                                   timeout=600)
            except (OSError, subprocess.TimeoutExpired):
                return None
        if r.returncode != 0:
            return None
        try:
            return json.loads(r.stdout)
        except ValueError:
            return None


def measure(rendered: dict, tok: Tokens) -> dict:
    """같은 역할끼리(점검 두 건)와 역할끼리(첫 점검 안)의 공통 앞부분."""
    rows, texts = [], []
    for mode, block in rendered.items():
        a_reqs, b_reqs = block["requests"]
        for kind in KINDS:
            a, sa = joined(a_reqs[kind])
            b, _ = joined(b_reqs[kind])
            n = common_prefix(a, b)
            rows.append({"mode": mode, "kind": kind, "chars_a": len(a), "chars_b": len(b), "common_chars": n,
                         "ends_in": section_at(sa, n),
                         "fixed_chars": {name: e - s for name, s, e in sa}})
            texts += [a[:n], a]
        for x, y in (("decomposer", "investigator"), ("investigator", "redteam"), ("decomposer", "redteam")):
            a, sa = joined(a_reqs[x])
            b, _ = joined(a_reqs[y])
            n = common_prefix(a, b)
            dev = common_prefix(a_reqs[x]["developer"], a_reqs[y]["developer"])
            rows.append({"mode": mode, "kind": f"{x}~{y}", "cross_role": True, "common_chars": n,
                         "ends_in": section_at(sa, n), "developer_common_chars": dev})
            texts.append(a[:n])
    counts = tok.count(texts)
    if counts is not None:
        it = iter(counts)
        for r in rows:
            r["common_tokens"] = next(it)
            if not r.get("cross_role"):
                r["tokens_a"] = next(it)
    return {"rows": rows, "tokenizer": "o200k_base(근사)" if counts is not None else None,
            "pairs": {m: {"runs": b["runs"], "managers": b["managers"]} for m, b in rendered.items()}}


# ---------------------------------------------------------------- 기준 커밋의 코드로 돌리기
def baseline_render(ref: str) -> dict:
    """ref 커밋의 diligent 패키지를 임시 폴더에 풀고, 이 스크립트를 그 코드로 돌려 요청 글을 받는다."""
    raw = subprocess.run(["git", "-C", str(ROOT), "archive", ref, "diligent"], capture_output=True, check=True).stdout
    with tempfile.TemporaryDirectory(prefix="prefix-baseline-") as d:
        with tarfile.open(fileobj=io.BytesIO(raw)) as tar:
            tar.extractall(d, filter="data")
        out = Path(d) / "rendered.json"
        env = {**os.environ, "DILIGENT_OFFLINE": "1"}
        subprocess.run([sys.executable, str(Path(__file__).resolve()), "--render-only", str(out), "--code", d],
                       cwd=str(ROOT), env=env, check=True)
        return json.loads(out.read_text(encoding="utf-8"))


def fmt(n, t=None) -> str:
    return f"{n:,}자" + (f"({t:,}토큰)" if t is not None else "")


def report(label: str, m: dict) -> list[str]:
    lines = [f"## {label}" + (f"  · 토큰: {m['tokenizer']}" if m.get("tokenizer") else "  · 토큰: 세지 않음(글자 수만)")]
    for mode, p in m["pairs"].items():
        lines.append(f"- {mode}: {p['managers'][0]} ↔ {p['managers'][1]} ({', '.join(p['runs'])})")
    lines.append("")
    lines.append("| 모드 | 요청 | 공통 앞부분(점검 두 건) | 끝난 구획 | 요청 전체(첫 점검) |")
    lines.append("|---|---|---|---|---|")
    for r in m["rows"]:
        if r.get("cross_role"):
            continue
        lines.append(f"| {r['mode']} | {KIND_LABEL[r['kind']]} | {fmt(r['common_chars'], r.get('common_tokens'))} | "
                     f"{SECTION_LABEL[r['ends_in']]} | {fmt(r['chars_a'], r.get('tokens_a'))} |")
    lines.append("")
    lines.append("| 모드 | 역할끼리(첫 점검) | 공통 앞부분 | 끝난 구획 | developer 지시문끼리 |")
    lines.append("|---|---|---|---|---|")
    for r in m["rows"]:
        if r.get("cross_role"):
            lines.append(f"| {r['mode']} | {r['kind']} | {fmt(r['common_chars'], r.get('common_tokens'))} | "
                         f"{SECTION_LABEL[r['ends_in']]} | {r['developer_common_chars']:,}자 |")
    return lines


def main(argv: list[str] | None = None) -> dict:
    ap = argparse.ArgumentParser(description="역할별 첫 요청의 공통 앞부분(오프라인)")
    ap.add_argument("--baseline", help="견줄 기준 커밋(예: 93cd7a2, HEAD)")
    ap.add_argument("--json", help="결과를 이 파일에 JSON 으로 저장")
    ap.add_argument("--vocab", default=os.environ.get("DILIGENT_O200K_VOCAB") or DEFAULT_VOCAB,
                    help="o200k_base 어휘 파일(바이트 길이 + 바이트 형식). 없으면 글자 수만")
    ap.add_argument("--tokenizer-python", default="python3", help="tiktoken 이 있는 파이썬")
    ap.add_argument("--render-only", help=argparse.SUPPRESS)
    ap.add_argument("--code", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    os.environ.setdefault("DILIGENT_OFFLINE", "1")
    if a.code:
        sys.path.insert(0, a.code)
    if a.render_only:
        Path(a.render_only).write_text(json.dumps(render_all(PAIRS), ensure_ascii=False), encoding="utf-8")
        return {}
    sys.path.insert(0, str(ROOT))
    tok = Tokens(a.tokenizer_python, a.vocab)
    result = {"after": measure(render_all(PAIRS), tok)}
    if a.baseline:
        result["before"] = measure(baseline_render(a.baseline), tok)
        result["baseline"] = a.baseline
        print("\n".join(report(f"이전 코드({a.baseline})", result["before"])) + "\n")
    print("\n".join(report("지금 코드", result["after"])))
    if a.json:
        Path(a.json).write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return result


if __name__ == "__main__":
    main()
