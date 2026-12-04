"""Safety check for the "Date de livraison/retour" analysis date.

With this date, the usual tabs are shown exactly as with any other date. The only thing
added is a warning, shown ONLY when something is wrong: orders that ended in the period
may have been created long before it, so if the loaded history is too short some of them
are missing and every figure is underestimated, without any other sign.
"""
from __future__ import annotations

import pandas as pd
import streamlit as st

from ..bilan import coverage
from ..trends import previous_period
from .data_source import HISTORY_OPTIONS
from .filters import apply_filter_values
from .formatting import format_date


def scoped_loaded_frame(loaded_df: pd.DataFrame, date_context: dict) -> pd.DataFrame:
    """All loaded orders (any date), restricted to the sidebar filters (shop, product...)."""
    return apply_filter_values(loaded_df, date_context.get("applied_filter_values"))


def _history_advice(days: int | None) -> str:
    if days is None:
        return ""
    if days <= max(HISTORY_OPTIONS):
        return f"👉 Dans la barre latérale, choisis un **Historique chargé** d'au moins **{days} jours** (ou un export Excel plus long)."
    return (f"👉 Il faudrait {days} jours d'historique, plus que le maximum proposé ({max(HISTORY_OPTIONS)} jours) : "
            "choisis une **période plus courte ou plus récente** (ou un export Excel plus long).")


def render_delivery_history_warning(loaded_df: pd.DataFrame, date_context: dict) -> None:
    """Nothing when the history is long enough; a warning otherwise."""
    start, end = date_context.get("start_date"), date_context.get("end_date")
    window = previous_period(start, end)
    cov = coverage(scoped_loaded_frame(loaded_df, date_context), start, end, window[0] if window else None)
    if cov["oldest_creation"] is None:
        return  # no creation date at all: nothing can be checked, so no (false) alarm
    if not cov["period_ok"]:
        st.error(
            f"⚠️ **Chiffres incomplets (date de livraison/retour).** Les commandes livrées ou retournées dans cette période "
            f"ont pu être créées jusqu'à {cov['margin_days']} jours avant. Les commandes chargées ne remontent qu'au "
            f"{format_date(cov['oldest_creation'])}, il faudrait remonter au {format_date(cov['needed_from'])}. "
            + _history_advice(cov["history_days_needed"])
        )
    elif window and not cov["compare_ok"]:
        st.warning(
            "La comparaison avec la période précédente peut être sous-estimée : l'historique chargé ne remonte pas assez loin "
            f"(il faudrait le {format_date(cov['compare_needed_from'])}). " + _history_advice(cov["compare_history_days_needed"])
        )
