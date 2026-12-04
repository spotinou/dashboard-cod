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


def coverage(loaded_df: pd.DataFrame, start, end, compare_start=None) -> dict:
    """Is the period complete? Orders finished in it must have been CREATED after the
    oldest loaded creation date, so that date must come before (start - margin).

    The usual check "oldest date of the chosen column" is not enough here: one old
    delivery would be enough to make an incomplete period look covered."""
    margin, measured = margin_days(loaded_df)
    created = pd.to_datetime(loaded_df.get("Crée le"), errors="coerce").dropna() if not loaded_df.empty else pd.Series(dtype="datetime64[ns]")
    oldest = created.min().date() if not created.empty else None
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
        "period_ok": bool(oldest and oldest <= needed_period) if start else True,
        "needed_from": needed_period,
        "history_days_needed": days_back(needed_period),
        # the previous period, for the comparison
        "compare_ok": bool(oldest and needed_compare and oldest <= needed_compare),
        "compare_needed_from": needed_compare,
        "compare_history_days_needed": days_back(needed_compare),
    }
