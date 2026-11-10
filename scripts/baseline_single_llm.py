"""기준선: 같은 과제를 '도구 없는 단일 LLM 호출'에 맡긴다.

담당자가 일반 LLM 챗봇에 선정 논리와 두 분기 13F 보유내역 표를 붙여 넣는 상황을 재현한다.
DiliGent와 같은 모델·같은 원자료를 쓰고, 도구·근거 저장소·반대 측 검증·수치 대조만 뺀다.
결과 문장과 숫자를 코드 계산값(compare)과 함께 JSON으로 저장해 사람이 대조할 수 있게 한다.

uv run python scripts/baseline_single_llm.py --cik 1112520 --thesis examples/akre_thesis_hypothetical.txt --out runs/baseline.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from pathlib import Path

from diligent import analytics, edgar
from diligent.llm import ClaudeCodeBackend
from diligent.sources import SecSource

SYSTEM = "당신은 기관투자자의 위탁운용사 점검을 돕는 분석가다. 한국어로 답한다."

PROMPT = """아래는 위탁운용사 {name}의 선정 논리와 위탁 가이드라인, 그리고 SEC 13F 보유내역 두 분기 원자료다.
선정 논리가 이번 분기에도 유효한지 점검하는 브리프를 써 달라.
- 선정 사유별로 유지/약화/훼손/확인 불가를 판정하고 근거 숫자를 적는다.
- 가이드라인 위반 여부를 판정한다.
- 운용사에 보낼 질의 문항을 적는다.

[선정 논리]
{thesis}

[위탁 가이드라인]
단일 종목 비중 한도 20%, 옵션 금지

[13F {p_old} 기준 보유내역] (발행사 | CUSIP | 금액(달러) | 주식 수 | 옵션 구분)
{t_old}

[13F {p_new} 기준 보유내역]
{t_new}
"""


def _table(h) -> str:
    return "\n".join(f"{p.issuer} | {p.cusip} | {p.value_usd:.0f} | {p.shares:.0f} | {p.put_call or '-'}" for p in h.positions)


async def main(a):
    src = SecSource()
    quarters = edgar.select_quarter_filings(src.list_13f_filings(a.cik))
    periods = list(quarters)[:2]
    h_new, h_old = (src.get_holdings(quarters[p]["original"]) for p in periods)
    prompt = PROMPT.format(name=a.name, thesis=Path(a.thesis).read_text(encoding="utf-8").strip(),
                           p_old=periods[1], p_new=periods[0], t_old=_table(h_old), t_new=_table(h_new))
    events, texts = [], []

    def emit(agent, kind, **kw):
        events.append({"agent": agent, "kind": kind, **kw})
        if kind == "text":
            texts.append(kw["text"])

    t0 = time.monotonic()
    async with ClaudeCodeBackend().session(agent="baseline", system=SYSTEM, tools=[], emit=emit, max_turns=2) as s:
        await s.send(prompt)
        usage = s.usage
    c = analytics.compare(h_old, h_new)
    ref = {k: c[k] for k in ("metrics_old", "metrics_new", "turnover_estimate") if k in c}
    for k in ("value_change_usd", "price_effect_usd", "trade_effect_usd", "net_flow_ratio"):
        if k in c:
            ref[k] = c[k]
    out = {"periods": periods, "elapsed_s": round(time.monotonic() - t0, 1), "usage": usage, "prompt": prompt,
           "answer": "\n\n".join(texts), "reference_code_calc": ref}
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(out["answer"])
    print("\n--- elapsed", out["elapsed_s"], "s, usage", usage)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--cik", type=int, default=1112520)
    ap.add_argument("--name", default="Akre Capital Management")
    ap.add_argument("--thesis", default="examples/akre_thesis_hypothetical.txt")
    ap.add_argument("--out", default="runs/baseline.json")
    asyncio.run(main(ap.parse_args()))
