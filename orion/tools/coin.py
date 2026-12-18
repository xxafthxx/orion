"""Random coin tosses for spoken decisions."""
from __future__ import annotations

import secrets

from . import Ctx, tool


@tool("flip_coin", "Flip a fair coin and say heads or tails. Use for 'flip a coin', 'toss a coin', 'heads or tails', "
      "'flip a coin three times'.",
      {"times": {"type": "integer", "description": "How many flips, default 1 (at most 20)"}}, label="coin flip")
def flip_coin(ctx: Ctx, times: int = 1) -> str:
    """A fresh, unbiased result every call (the model must not invent one), with a tally for several flips."""
    times = max(1, min(int(times or 1), 20))
    ctx.progress("Flipping a coin" if times == 1 else f"Flipping a coin {times} times")
    flips = [secrets.choice(("heads", "tails")) for _ in range(times)]
    if times == 1:
        return f"The coin landed on {flips[0]}."
    heads = flips.count("heads")
    return f"{times} flips: {', '.join(flips)}. That is {heads} heads and {times - heads} tails."


SELFTEST = [("flip_coin", {}), ("flip_coin", {"times": 3})]
