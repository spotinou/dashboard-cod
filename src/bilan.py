"""Date « livraison/retour » : is the loaded history long enough for a period?

Orders that ENDED in a period (delivered or returned) may have been created long before
it. This module measures that delay on the user's own orders and tells whether the loaded
orders go back far enough. It computes no dashboard figure.
"""
from __future__ import annotations

from datetime import date, timedelta

import pandas as pd

from .classification import TERMINEE_LE

# Margin used when there are too few finished orders to measure the real delay.
DEFAULT_MARGIN_DAYS = 45
MIN_MARGIN_DAYS = 30
MIN_ORDERS_FOR_DELAY = 30
DELAY_QUANTILE = 0.99


def finish_delays(df: pd.DataFrame) -> pd.Series:
    """Days between creation and end, one value per finished order."""
    if df.empty or TERMINEE_LE not in df.columns:
        return pd.Series(dtype=float)
    o = df.groupby("order_id", dropna=False).agg(created=("Crée le", "min"), finished=(TERMINEE_LE, "max"))
    created = pd.to_datetime(o["created"], errors="coerce")
    finished = pd.to_datetime(o["finished"], errors="coerce")
    days = (finished.dt.normalize() - created.dt.normalize()).dt.days
    return days[days.notna() & (days >= 0)].astype(float)


def margin_days(loaded_df: pd.DataFrame) -> tuple[int, bool]:
    """Days to load before a period so that its orders can all be there.

    Measured on the user's own orders (99 % of them end within this delay), never under
    MIN_MARGIN_DAYS. Returns (days, measured) where `measured` is False when the default
    is used for lack of finished orders."""
    delays = finish_delays(loaded_df)
    if len(delays) < MIN_ORDERS_FOR_DELAY:
        return DEFAULT_MARGIN_DAYS, False
    return max(int(-(-delays.quantile(DELAY_QUANTILE) // 1)), MIN_MARGIN_DAYS), True


def coverage(loaded_df: pd.DataFrame, start, end, compare_start=None, loaded_from: date | None = None) -> dict:
    """Is the period complete? Orders finished in it must have been CREATED after the
    first day the orders were read from, so that day must come before (start - margin).

    `loaded_from` is that first day when it is known (API: the history start). Without
    it (Excel), the oldest loaded creation date is used. The usual check "oldest date of
    the chosen column" is not enough here: one old delivery would be enough to make an
    incomplete period look covered."""
    margin, measured = margin_days(loaded_df)
    created = pd.to_datetime(loaded_df.get("Crée le"), errors="coerce").dropna() if not loaded_df.empty else pd.Series(dtype="datetime64[ns]")
    oldest = created.min().date() if not created.empty else None
    # The API read every order created since loaded_from: a quiet first week is not a gap.
    reference = min(oldest, loaded_from) if (oldest and loaded_from) else oldest
    def needed(first_day):
        return (first_day - timedelta(days=margin)) if first_day else None

    def days_back(day):
        return ((date.today() - day).days + 1) if day else None

    needed_period, needed_compare = needed(start), needed(compare_start)
    return {
        "margin_days": margin,
        "margin_measured": measured,
        "oldest_creation": oldest,
        # the period itself
        "loaded_from": reference,
        "period_ok": bool(reference and reference <= needed_period) if start else True,
        "needed_from": needed_period,
        "history_days_needed": days_back(needed_period),
        # the previous period, for the comparison
        "compare_ok": bool(reference and needed_compare and reference <= needed_compare),
        "compare_needed_from": needed_compare,
        "compare_history_days_needed": days_back(needed_compare),
    }


def auto_history_days(start, end, margin: int, today: date, options: list[int]) -> int:
    """Smallest history choice (days) that covers the period, the previous period used for
    the comparison, and the margin before them. The largest choice if none is enough.

    Example: today 4 Dec, period November, margin 45 days -> comparison starts 2 Oct,
    orders needed from 18 Aug -> 109 days -> 125."""
    from .trends import previous_period  # local import: trends is heavier and unrelated otherwise

    if start is None:
        return max(options)
    window = previous_period(start, end)
    first_day = window[0] if window else start
    needed = (today - (first_day - timedelta(days=margin))).days + 1
    for days in sorted(options):
        if days >= needed:
            return days
    return max(options)
