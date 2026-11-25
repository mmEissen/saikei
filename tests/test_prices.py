import datetime

import pytest

from saikei import prices, transcript

_M = 1_000_000


def _cost(model: str, speed: str = "standard", **usage: int) -> float | None:
    message = transcript.Message(
        "m", datetime.datetime(2026, 11, 25), transcript.Usage(**usage), model, speed
    )
    return prices.message_cost(message)


class TestMessageCost:
    def test_opus_5_5_one_hour_cache(self) -> None:
        cost = _cost(
            "claude-opus-5-5",
            input=_M,
            cache_creation=_M,
            cache_creation_1h=_M,
            cache_read=_M,
            output=_M,
        )

        assert cost == pytest.approx(4 + 8 + 0.20 + 20)

    def test_five_minute_cache(self) -> None:
        cost = _cost(
            "claude-opus-5-5", input=_M, cache_creation=_M, cache_read=_M, output=_M
        )

        assert cost == pytest.approx(4 + 5 + 0.20 + 20)

    def test_fast_doubles(self) -> None:
        assert _cost("claude-opus-5-5", "fast", output=_M) == pytest.approx(40)

    def test_haiku_5_5_long_prompt(self) -> None:
        long = _cost("claude-haiku-5-5", input=100_001, output=_M)
        short = _cost("claude-haiku-5-5", input=100_000)

        assert long == pytest.approx(100_001 * 0.50 / _M + 2.50)
        assert short == pytest.approx(0.01)

    def test_long_prompt_counts_cache_tokens(self) -> None:
        cost = _cost("claude-haiku-5-5", cache_read=100_001)

        assert cost == pytest.approx(100_001 * 0.05 / _M)

    def test_date_suffix(self) -> None:
        assert _cost("claude-haiku-4-5-20251001", output=_M) == pytest.approx(5)

    def test_unknown_model_with_tokens_is_none(self) -> None:
        assert _cost("gpt-9", output=1) is None

    def test_zero_usage_is_zero(self) -> None:
        assert _cost("<synthetic>") == 0.0
