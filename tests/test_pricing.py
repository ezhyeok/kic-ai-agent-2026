"""API 정가 환산 추정(diligent/pricing.py): 공식 가격표의 모델만, 캐시 입력·출력 단가, 272K 초과 턴 표시와 상한, 표에 없는 모델."""

import pytest

from diligent import pricing


def _u(model, ins, cached, out, reasoning=0, basis="subscription"):
    return {"agent": "investigator", "kind": "usage", "model": model, "input_tokens": ins, "cached_input_tokens": cached,
            "output_tokens": out, "reasoning_output_tokens": reasoning, "cost_basis": basis}


def test_short_context_estimate_matches_hand_calculation():
    # gpt-6.1-sol, 턴 둘(각각 272K 이하): 캐시 안 된 입력 × $2 + 캐시 입력 × $0.10 + 출력 × $10 (1M 토큰당)
    est = pricing.estimate([_u("gpt-6.1-sol", 200_000, 150_000, 5_000, reasoning=1_000),
                            _u("gpt-6.1-sol", 100_000, 80_000, 2_000)])
    hand = (50_000 * 2 + 150_000 * 0.10 + 5_000 * 10) / 1e6 + (20_000 * 2 + 80_000 * 0.10 + 2_000 * 10) / 1e6
    assert est["usd"] == pytest.approx(hand, abs=1e-4)
    assert est["usd_upper"] == est["usd"] and est["turns_over_272k"] == []
    assert est["usd_if_reasoning_separate"] == pytest.approx(hand + 1_000 * 10 / 1e6, abs=1e-4)
    assert est["price_source"]["checked_at"] == "2026-11-11" and est["unpriced_models"] is None


def test_turns_over_272k_are_flagged_with_a_long_context_upper_bound():
    est = pricing.estimate([_u("gpt-6-astra", 300_000, 200_000, 1_000), _u("gpt-6-astra", 100_000, 50_000, 500)])
    short = (100_000 * 10 + 200_000 * 1 + 1_000 * 50) / 1e6 + (50_000 * 10 + 50_000 * 1 + 500 * 50) / 1e6
    long_first = (100_000 * 20 + 200_000 * 2 + 1_000 * 75) / 1e6
    assert est["usd"] == pytest.approx(short, abs=1e-4)
    assert est["usd_upper"] == pytest.approx(long_first + (50_000 * 10 + 50_000 * 1 + 500 * 50) / 1e6, abs=1e-4)
    assert est["turns_over_272k"] == [{"agent": "investigator", "model": "gpt-6-astra", "turn_input_tokens": 300_000}]


def test_models_not_in_the_official_table_get_no_price():
    est = pricing.estimate([_u("gpt-6.1-sol", 1000, 0, 10), _u("gpt-5.6-sol", 1000, 0, 10)])
    assert est["usd"] is None and est["unpriced_models"] == ["gpt-5.6-sol"]  # '공식 가격 없음': 짐작하지 않는다


def test_claude_records_are_not_priced_here_and_long_price_missing_is_reported():
    assert pricing.estimate([_u("claude-opus-5-5", 1000, 0, 10, basis="delta")])["usd"] is None
    est = pricing.estimate([_u("gpt-5.3-codex", 300_000, 0, 10)])
    assert est["usd"] is not None and est["usd_upper"] is None and est["no_long_context_price"] == ["gpt-5.3-codex"]


def test_price_table_is_kept_with_its_source():
    t = pricing.table()
    assert t["url"] == "https://developers.openai.com/api/docs/pricing" and t["short_context_max_input_tokens"] == 272_000
    assert t["models"]["gpt-6-luna"] == {"short": [0.10, 0.01, 0.50], "long": [0.20, 0.02, 0.75]}
