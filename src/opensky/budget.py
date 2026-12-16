"""A ceiling on planner tokens, per task and per day.

Counted as the model providers report them; a provider that reports nothing
counts as nothing, and calls to the decision model are not included. Tokens,
not money: prices change, and OpenSky does not guess them.
"""

from __future__ import annotations

import datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .config import Config
    from .store import Store


def midnight() -> float:
    return datetime.datetime.combine(datetime.date.today(), datetime.time()).timestamp()


def used_today(store: Store) -> int:
    return store.tokens_since(midnight())


def checker(cfg: Config, store: Store | None, run_id: int | None):
    """What the brain asks before each turn: None to go on, else why not."""

    def check(brain) -> str | None:
        used = brain.tokens_in + brain.tokens_out
        if store is not None and run_id is not None:
            store.add_tokens(run_id, brain.tokens_in, brain.tokens_out)
            if cfg.max_daily_tokens and (today := used_today(store)) >= cfg.max_daily_tokens:
                return f"today's limit of {cfg.max_daily_tokens:,} tokens is used up ({today:,} used)"
        if cfg.max_task_tokens and used >= cfg.max_task_tokens:
            return f"this task reached its limit of {cfg.max_task_tokens:,} tokens"
        return None

    return check
