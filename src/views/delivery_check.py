"""Safety check for the "Date de livraison/retour" analysis date.

With this date, the usual tabs are shown exactly as with any other date. The only thing
added is a warning, shown ONLY when something is wrong: orders that ended in the period
may have been created long before it, so if the loaded history is too short some of them
are missing and every figure is underestimated, without any other sign.
"""
from __future__ import annotations

from datetime import date

import pandas as pd
import streamlit as st

from ..bilan import coverage
from ..classification import finished_date_audit
from ..ecomanager import history_start
from ..trends import previous_period
from .data_source import DELIVERY_MARGIN_KEY, HISTORY_LOADED_KEY, HISTORY_OPTIONS, effective_history_days
from .filters import apply_filter_values
from .formatting import format_count, format_date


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


def finished_date_audit_table(df: pd.DataFrame) -> pd.DataFrame:
    """Rows for the "Validation chiffres" tab, in the same format as the other date audits."""
    a = finished_date_audit(df)
    missing = a["sans_date"]
    rows = [
        ("Livrées ou retournées avec une date", a["terminees_datees"], "-", "OK", "comptées avec la date de livraison/retour"),
        ("Encore en cours", a["en_cours"], "-", "OK", "comptées quand elles seront livrées ou retournées"),
        ("Nouvelle tentative après un échec", a["nouvelle_tentative"], "-", "OK", "pas encore terminées"),
        ("Annulées", a["annulees"], "-", "OK", "jamais livrées"),
        ("Livrées ou retournées SANS date", missing, "0", "OK" if missing == 0 else "A auditer",
         "absentes de la date de livraison/retour : date manquante dans EcoManager" if missing else "aucune commande oubliée"),
    ]
    return pd.DataFrame(rows, columns=["controle", "valeur", "attendu", "statut", "details"])


def _is_api(file_signature) -> bool:
    return isinstance(file_signature, tuple) and bool(file_signature) and file_signature[0] == "api"


def api_history_start(state, file_signature) -> date | None:
    """API: the day from which every order was read (Excel: unknown, None)."""
    loaded = int(state.get(HISTORY_LOADED_KEY, 0) or 0)
    return history_start(loaded).date() if _is_api(file_signature) and loaded else None


def needs_more_history(state, cov: dict, file_signature) -> bool:
    """API only: remember the measured margin (it only grows during the session, so the
    automatic history can only grow too: no back and forth) and tell whether a longer
    history would now be loaded. Bounded: the history stops at the largest choice."""
    if not _is_api(file_signature):
        return False
    state[DELIVERY_MARGIN_KEY] = max(int(state.get(DELIVERY_MARGIN_KEY, 0)), int(cov["margin_days"]))
    loaded = int(state.get(HISTORY_LOADED_KEY, 0) or 0)
    return bool(loaded) and effective_history_days(int(file_signature[1]), state) > loaded


def render_delivery_history_warning(loaded_df: pd.DataFrame, date_context: dict, file_signature=None) -> None:
    """Nothing when everything is fine; a warning when orders are missing from this view."""
    start, end = date_context.get("start_date"), date_context.get("end_date")
    window = previous_period(start, end)
    scoped = scoped_loaded_frame(loaded_df, date_context)
    missing = finished_date_audit(scoped)["sans_date"]
    if missing:
        st.warning(
            f"⚠️ **{format_count(missing)} commande(s) livrée(s) ou retournée(s) sans date** dans EcoManager : elles ne peuvent "
            "être placées dans aucune période, donc elles manquent dans ces chiffres. "
            "La liste est dans l'onglet **Validation chiffres**."
        )
    cov = coverage(scoped, start, end, window[0] if window else None, loaded_from=api_history_start(st.session_state, file_signature))
    if cov["oldest_creation"] is None:
        return  # no creation date at all: nothing can be checked, so no (false) alarm
    if needs_more_history(st.session_state, cov, file_signature):
        st.rerun()  # load the longer history now instead of showing incomplete figures
    if not cov["period_ok"]:
        st.error(
            f"⚠️ **Chiffres incomplets (date de livraison/retour).** Les commandes livrées ou retournées dans cette période "
            f"ont pu être créées jusqu'à {cov['margin_days']} jours avant. Les commandes chargées ne remontent qu'au "
            f"{format_date(cov['loaded_from'])}, il faudrait remonter au {format_date(cov['needed_from'])}. "
            + _history_advice(cov["history_days_needed"])
        )
    elif window and not cov["compare_ok"]:
        st.warning(
            "La comparaison avec la période précédente peut être sous-estimée : l'historique chargé ne remonte pas assez loin "
            f"(il faudrait le {format_date(cov['compare_needed_from'])}). " + _history_advice(cov["compare_history_days_needed"])
        )
