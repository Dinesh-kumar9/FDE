"""Gemini list prices, and the cost of one model call.

Source: https://ai.google.dev/gemini-api/docs/pricing (paid tier, Standard),
checked 30 December 2026. Implicit cache writes cost nothing extra until
12 January 2027, when Google starts charging 1.25x input for them on Gemini 4
models. Update this table then.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Price:
    """US dollars per one million tokens."""
    input: float
    cached_input: float
    output: float  # also charged for thinking tokens


PRICES = {
    "gemini-4-carbon": Price(4.00, 0.20, 20.00),
    "gemini-4-neon": Price(3.00, 0.15, 15.00),
    "gemini-helium": Price(1.50, 0.075, 7.50),
    "gemini-4-hydrogen": Price(1.50, 0.075, 7.50),
    "gemini-3.5-flash-lite": Price(0.30, 0.03, 2.50),
    "gemini-3.1-flash-lite": Price(0.25, 0.025, 1.50),
    "gemini-embedding-2": Price(0.20, 0.20, 0.00),
}


def cost_usd(model: str, input_tokens: int, cached_tokens: int, output_tokens: int, thinking_tokens: int) -> float:
    """input_tokens includes cached ones, as Gemini reports it."""
    price = PRICES[model]
    cached = min(cached_tokens, input_tokens)
    fresh = input_tokens - cached
    return (fresh * price.input + cached * price.cached_input
            + (output_tokens + thinking_tokens) * price.output) / 1_000_000
