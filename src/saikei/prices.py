"""API-equivalent cost of Claude API messages, from Anthropic's list prices.

Prices are first-party API rates in dollars per million tokens (Claude API pricing table,
2026-11). A model missing here has no cost: add it and release.
"""

import dataclasses
import re

from saikei import transcript

_MILLION = 1_000_000
_FAST = 2
"""Fast mode costs twice the standard price."""
_LONG_PROMPT = 100_000
"""Prompt tokens above which a model with ``long_prompt`` prices bills them."""


@dataclasses.dataclass(frozen=True)
class Price:
    """Dollars per million tokens."""

    input: float
    output: float
    cache_read: float
    long_prompt: float = 1
    """Factor on every price for prompts over ``_LONG_PROMPT`` tokens."""

    @property
    def cache_write_5m(self) -> float:
        return self.input * 1.25

    @property
    def cache_write_1h(self) -> float:
        return self.input * 2


_FABLE_5_2 = Price(8, 40, 0.20)
_FABLE_5_1 = Price(10, 50, 0.25)
_OPUS_5 = Price(5, 25, 0.50)

PRICES: dict[str, Price] = {
    "claude-fable-5-2": _FABLE_5_2,
    "claude-mythos-5-2": _FABLE_5_2,
    "claude-fable-5-1": _FABLE_5_1,
    "claude-mythos-5-1": _FABLE_5_1,
    "claude-fable-5": Price(10, 50, 1.00),
    "claude-opus-5-5": Price(4, 20, 0.20),
    "claude-opus-5": _OPUS_5,
    "claude-opus-4-8": _OPUS_5,
    "claude-opus-4-7": _OPUS_5,
    "claude-opus-4-6": _OPUS_5,
    "claude-sonnet-5-5": Price(2, 10, 0.10),
    "claude-sonnet-5": Price(2, 10, 0.20),
    "claude-sonnet-4-6": Price(3, 15, 0.30),
    "claude-haiku-5-5": Price(0.10, 0.50, 0.01, long_prompt=5),
    "claude-haiku-4-5": Price(1, 5, 0.10),
}

_DATE_SUFFIX = re.compile(r"-\d{8}$")


def message_cost(message: transcript.Message) -> float | None:
    """The message's cost in dollars; ``None`` if it used tokens of a model without a price."""
    usage = message.usage
    if usage == transcript.Usage():
        return 0.0
    price = PRICES.get(_DATE_SUFFIX.sub("", message.model))
    if price is None:
        return None
    five_minute = usage.cache_creation - usage.cache_creation_1h
    per_million = (
        usage.input * price.input
        + five_minute * price.cache_write_5m
        + usage.cache_creation_1h * price.cache_write_1h
        + usage.cache_read * price.cache_read
        + usage.output * price.output
    )
    if usage.input + usage.cache_creation + usage.cache_read > _LONG_PROMPT:
        per_million *= price.long_prompt
    if message.speed == "fast":
        per_million *= _FAST
    return per_million / _MILLION
