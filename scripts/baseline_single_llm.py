"""기준선: 같은 과제를 '도구 없는 단일 LLM 호출'에 맡긴다.

두 가지 조건을 지원한다.
- plain(기본): 담당자가 일반 LLM 챗봇에 선정 논리와 두 분기 13F 보유내역 표를 붙여 넣는 상황.
- rich(--from-run): 공정한 비교용. DiliGent 실행이 모은 자료(여러 분기 추이, 13F 제출 이력, IAPD 등록 정보,
  Form ADV 정보)를 사람이 미리 다 모아 붙여 준 상황. 해석 규칙도 DiliGent 에이전트와 같은 것을 준다.
  남는 차이는 반대 측 검증, 근거 번호와 수치 대조, 조사 범위를 스스로 정하는지다.

결과 문장과 프롬프트, 걸린 시간, 비용을 JSON으로 저장한다. 답변 속 숫자가 자료에 있는지도 대조해 기록한다.

  uv run python scripts/baseline_single_llm.py --out docs/eval/baseline_akre_single_llm.json
  uv run python scripts/baseline_single_llm.py --from-run runs/<id>.json --out docs/eval/baseline_akre_rich.json
  DILIGENT_OFFLINE=1 uv run python scripts/baseline_single_llm.py --periods 2025-06-30,2025-03-31 --out runs/baseline_split.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from pathlib import Path

from diligent import edgar
from diligent.backends import make_backend
from diligent.sources import SecSource

SYSTEM = "당신은 국부펀드에서 이미 선정한 위탁운용사의 정기 점검을 돕는 분석가다. 한국어로 답한다."

TASK = """아래는 위탁운용사 {name}의 선정 논리와 위탁 가이드라인, 그리고 SEC 공시 자료다.
선정 논리가 이번 분기에도 유효한지 점검하는 브리프를 써 달라.
- 선정 사유별로 유지/약화/훼손/확인 불가를 판정하고 근거 숫자를 적는다.
- 가이드라인과 관련된 수준을 점검한다.
- 운용사 면담에서 물을 추가 질의를 적는다.
- 마지막에 권고를 하나 고른다: 유지 / 관찰대상 편입 검토 / 심층 점검 상정.
"""


def _mandate_text(m: dict) -> str:
    parts = []
    if m.get("max_position_weight") is not None:
        parts.append(f"단일 종목 비중 한도 {m['max_position_weight'] * 100:.0f}%")
    if m.get("allow_options") is False:
        parts.append("옵션 사용 금지")
    if m.get("min_positions") is not None:
        parts.append(f"최소 종목 수 {m['min_positions']}개")
    return ", ".join(parts) or "없음"


def _holdings_table(h) -> str:
    return "\n".join(f"{p.issuer} | {p.cusip} | {p.value_usd:.0f} | {p.shares:.0f} | {p.put_call or '-'}" for p in h.positions)


def _rows_table(rows: list[dict]) -> str:
    if not rows:
        return "(없음)"
    keys = list(rows[0].keys())
    return "\n".join([" | ".join(keys)] + [" | ".join("" if r.get(k) is None else str(r.get(k)) for k in keys) for r in rows])


def _evidence_by_type(result: dict) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for e in result.get("evidence") or []:
        t = e.get("type") or ""
        out.setdefault(t, []).append(e)
    return out


def _rich_sections(result: dict) -> tuple[str, list[str]]:
    """DiliGent 실행이 모은 자료를 사람이 붙여 넣는 형태의 글로 만든다. 반환: (본문, 쓴 근거 번호)."""
    ev = _evidence_by_type(result)
    used, parts = [], []
    trends = sorted(ev.get("trend", []), key=lambda e: len((e.get("data") or {}).get("rows") or []), reverse=True)
    if trends:
        t = trends[0]
        used.append(t["id"])
        parts.append("[여러 분기 추이] (코드 계산: 분기말 13F 기준. net_flow_ratio = 매매 효과 ÷ 직전 분기 보유액, 회전율은 분기 값)\n"
                     + _rows_table(t["data"]["rows"]))
    ql = ev.get("quarter_list", [])
    if ql:
        used.append(ql[0]["id"])
        parts.append("[13F 제출 이력]\n" + _rows_table(ql[0]["data"].get("quarters", [])[:12]))
    for e in ev.get("adviser", [])[:1]:
        used.append(e["id"])
        parts.append("[IAPD 등록 정보]\n" + json.dumps(e["data"], ensure_ascii=False))
    for e in ev.get("adv", [])[:1]:
        used.append(e["id"])
        parts.append("[Form ADV Part 1 정보]\n" + json.dumps(e["data"], ensure_ascii=False))
    return "\n\n".join(parts), used


def _domain_rules() -> str:
    try:  # DiliGent 에이전트와 같은 해석 규칙(있으면)
        from diligent.agents import DOMAIN, POSITIONING
        return POSITIONING + "\n\n" + DOMAIN
    except Exception:
        return ""


def _numbers_check(answer: str, result: dict | None) -> dict | None:
    """답변 속 숫자가 자료(실행의 근거 데이터) 어딘가에 있는지 대조한다. 기준선은 근거 번호를 달지 않으므로 전체 자료 기준."""
    if not result:
        return None
    try:
        from diligent.evidence import EvidenceStore
        from diligent.grounding import check_texts
    except Exception:
        return None
    store = EvidenceStore()
    for e in result.get("evidence") or []:
        store.add(e.get("kind") or "computed", e.get("title") or "", e.get("data") or {}, type=e.get("type") or "other")
    return check_texts({"answer": answer}, store.numbers(), store.strings())


async def main(a):
    src = SecSource()
    thesis = Path(a.thesis).read_text(encoding="utf-8").strip()
    mandate = json.loads(a.mandate) if a.mandate else {"max_position_weight": 0.2, "allow_options": False}
    run_result = None
    quarters = edgar.select_quarter_filings(src.list_13f_filings(a.cik))
    if a.from_run:
        run_result = json.loads(Path(a.from_run).read_text(encoding="utf-8"))["result"]
        focus = run_result.get("focus") or {}
        periods = [focus["period_new"], focus["period_old"]]
        thesis = run_result["input"]["thesis"].strip()
        mandate = run_result["input"].get("mandate") or mandate
    elif a.periods:
        periods = [p.strip() for p in a.periods.split(",")]
        missing = [p for p in periods if p not in quarters]
        if len(periods) != 2 or missing:
            raise SystemExit(f"--periods 는 '새 분기,이전 분기' 두 개이고 13F 분기 목록에 있어야 합니다(없음: {missing})")
    else:
        periods = list(quarters)[:2]
    h_new, h_old = (src.get_holdings(quarters[p]["original"]) for p in periods)
    sections = [TASK.format(name=a.name),
                f"[선정 논리]\n{thesis}",
                f"[위탁 가이드라인]\n{_mandate_text(mandate)}",
                f"[13F {periods[1]} 기준 보유내역] (발행사 | CUSIP | 금액(달러) | 주식 수 | 옵션 구분)\n{_holdings_table(h_old)}",
                f"[13F {periods[0]} 기준 보유내역]\n{_holdings_table(h_new)}"]
    system, used = SYSTEM, []
    if run_result is not None:
        extra, used = _rich_sections(run_result)
        sections.append(extra)
        rules = _domain_rules()
        if rules:
            system = SYSTEM + "\n\n" + rules
    prompt = "\n\n".join(sections)
    events, texts = [], []

    def emit(agent, kind, **kw):
        events.append({"agent": agent, "kind": kind, **kw})
        if kind == "text":
            texts.append(kw["text"])

    t0 = time.monotonic()
    async with make_backend().session(agent="baseline", system=system, tools=[], emit=emit, max_turns=2) as s:
        await s.send(prompt)
        usage = s.usage
    answer = "\n\n".join(texts)
    backend = make_backend()
    out = {"mode": "rich" if run_result is not None else "plain", "manager": a.name, "periods": periods,
           "from_run": run_result.get("run_id") if run_result else None, "evidence_used": used,
           "model": getattr(backend, "model", None), "elapsed_s": round(time.monotonic() - t0, 1), "usage": usage,
           "cost_usd": round(sum((u.get("cost_usd_list_price") or 0) for u in usage), 4),
           "system": system, "prompt": prompt, "answer": answer,
           "numbers_vs_data": _numbers_check(answer, run_result)}
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(answer)
    print("\n--- mode", out["mode"], "elapsed", out["elapsed_s"], "s, cost", out["cost_usd"], "numbers", out["numbers_vs_data"] and
          {k: out["numbers_vs_data"][k] for k in ("numbers_checked", "numbers_unmatched")})


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--cik", type=int, default=1112520)
    ap.add_argument("--name", default="Akre Capital Management")
    ap.add_argument("--thesis", default="examples/akre_thesis_hypothetical.txt")
    ap.add_argument("--mandate", help='JSON, 예: {"max_position_weight":0.2,"allow_options":false}')
    ap.add_argument("--from-run", help="DiliGent 실행 파일. 주면 rich 조건(같은 자료·같은 해석 규칙)으로 돌린다")
    ap.add_argument("--periods", help="plain 조건에서 비교할 두 분기말, '새 분기,이전 분기'(예: 2025-06-30,2025-03-31). 없으면 최근 두 분기")
    ap.add_argument("--out", default="runs/baseline.json")
    asyncio.run(main(ap.parse_args()))
