"""OpenAI API 정가(공식 가격표)로 Codex 실행의 토큰을 금액으로 환산한다. 추정값이다: ChatGPT 구독 로그인 실행은 요청별 청구가 없고,
API 키 실행(cost_basis 'api_key')의 실제 청구액은 OpenAI 대시보드의 사용량이 기준이다.

가격 출처: developers.openai.com/api/docs/pricing, 2026-11-11 확인(사용자 확인 값). Standard tier, 1M 토큰당 USD.
- 짧은 문맥(요청 하나의 입력 ≤ 272K 토큰)과 긴 문맥(> 272K) 가격이 다르다.
- 표에 없는 모델은 금액을 내지 않는다('공식 가격 없음'). 가격을 짐작해 넣지 않는다.

토큰을 세는 방법(Codex exec 의 turn.completed.usage)
- 캐시 안 된 입력 = input_tokens − cached_input_tokens, 캐시 입력 = cached_input_tokens, 출력 = output_tokens.
- 추론 토큰은 출력으로 청구된다. OpenAI API 의 output_tokens 에는 추론 토큰이 이미 들어 있다(reasoning_output_tokens 는 그
  가운데 몫). 그래서 output_tokens 만 출력으로 센다. 추론 토큰이 따로라고 보면 얼마가 더해지는지도 함께 적는다.
- 사용량은 턴(Codex 가 한 번 실행되는 동안의 요청 여러 개) 합계로만 보이고 요청 하나의 입력 크기는 보이지 않는다. 그래서 모두 짧은
  문맥 가격으로 세고, 턴 합계가 272K 를 넘어 요청 하나가 272K 를 넘었을 수 있는 턴은 표시하며, 그 턴 전체를 긴 문맥 가격으로 센
  상한을 함께 적는다.
"""

from __future__ import annotations

SOURCE = {
    "url": "https://developers.openai.com/api/docs/pricing",
    "checked_at": "2026-11-11",
    "tier": "standard",
    "unit": "USD per 1M tokens",
    "short_context_max_input_tokens": 272_000,
}
# 모델 → {"short": (입력, 캐시 입력, 출력), "long": (입력, 캐시 입력, 출력) 또는 None(받은 표에 없음)}
PRICES: dict[str, dict] = {
    "gpt-6.1-sol": {"short": (2.00, 0.10, 10.00), "long": (4.00, 0.20, 15.00)},
    "gpt-6.1-terra": {"short": (1.00, 0.05, 5.00), "long": (2.00, 0.10, 7.50)},
    "gpt-6-sol": {"short": (2.00, 0.20, 10.00), "long": (4.00, 0.40, 15.00)},
    "gpt-6-astra": {"short": (10.00, 1.00, 50.00), "long": (20.00, 2.00, 75.00)},
    "gpt-6-luna": {"short": (0.10, 0.01, 0.50), "long": (0.20, 0.02, 0.75)},
    "gpt-5.3-codex": {"short": (1.75, 0.175, 14.00), "long": None},
}
LONG_CONTEXT = SOURCE["short_context_max_input_tokens"]
CODEX_BASES = ("subscription", "api_key")  # Codex 사용량 기록의 cost_basis(구독 로그인, API 키)
NOTE_SUBSCRIPTION = "API 키로 돌렸다면의 추정(정가 환산). ChatGPT 구독 로그인 실행은 요청별 청구가 없다."
NOTE_API_KEY = "API 키 실행의 정가 환산 추정. 실제 청구액은 OpenAI 대시보드의 사용량이 기준이다."
ASSUMPTIONS = (
    "요청 하나의 입력 크기는 보이지 않아(턴 합계만 보임) 모두 짧은 문맥 가격으로 셈했다. 턴 합계가 272K 토큰을 넘은 턴은 "
    "요청 하나가 272K 를 넘었을 수 있어 표시하고, 그 턴 전체를 긴 문맥 가격으로 센 상한(usd_upper)을 함께 적는다.",
    "출력 토큰(output_tokens)에 추론 토큰이 들어 있다고 보았다(OpenAI API 기준). 추론 토큰을 따로 더하면 usd_if_reasoning_separate.",
)


def table() -> dict:
    """결과 파일에 함께 남기는 가격표(다시 계산할 수 있게)."""
    return {**SOURCE, "models": {m: {"short": list(p["short"]), "long": list(p["long"]) if p["long"] else None}
                                 for m, p in PRICES.items()}}


def _usd(prices: tuple, uncached: float, cached: float, output: float) -> float:
    pin, pcached, pout = prices
    return (uncached * pin + cached * pcached + output * pout) / 1e6


def estimate(usage: list[dict]) -> dict:
    """usage 이벤트(Codex 기록) → API 정가 환산 추정. 표에 없는 모델이 하나라도 있으면 usd 는 None(그 이름을 적는다)."""
    total = upper = extra = 0.0
    flagged: list[dict] = []
    unpriced: set[str] = set()
    no_long: set[str] = set()
    counted = 0
    api_key = False
    for u in usage:
        if u.get("cost_basis") not in CODEX_BASES:  # 금액이 따로 있는 기록(Claude 정가 환산 등)은 여기서 세지 않는다
            continue
        api_key = api_key or u.get("cost_basis") == "api_key"
        model = str(u.get("model") or "")
        price = PRICES.get(model)
        if price is None:
            unpriced.add(model or "?")
            continue
        ins = float(u.get("input_tokens") or 0)
        cached = float(u.get("cached_input_tokens") or 0)
        out = float(u.get("output_tokens") or 0)
        reasoning = float(u.get("reasoning_output_tokens") or 0)
        short = _usd(price["short"], ins - cached, cached, out)
        total += short
        extra += reasoning * price["short"][2] / 1e6
        counted += 1
        if ins > LONG_CONTEXT:
            flagged.append({"agent": u.get("agent"), "model": model, "turn_input_tokens": int(ins)})
            if price["long"] is None:
                no_long.add(model)
                upper += short
            else:
                upper += _usd(price["long"], ins - cached, cached, out)
        else:
            upper += short
    priced = not unpriced and counted > 0
    return {
        "usd": round(total, 4) if priced else None,
        "usd_upper": round(upper, 4) if priced and not no_long else None,
        "usd_if_reasoning_separate": round(total + extra, 4) if priced else None,
        "turns_over_272k": flagged,
        "unpriced_models": sorted(unpriced) or None,  # '공식 가격 없음'
        "no_long_context_price": sorted(no_long) or None,
        "assumptions": list(ASSUMPTIONS),
        "price_source": {k: SOURCE[k] for k in ("url", "checked_at", "tier")},
        "note": NOTE_API_KEY if api_key else NOTE_SUBSCRIPTION,
    }
