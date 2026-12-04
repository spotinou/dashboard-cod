"""Page « Bilan livraison/retour », shown instead of the usual tabs when the analysis date
is "Date de livraison/retour".

Why a page of its own: the usual tabs are built for orders RECEIVED in a period (confirmation,
cancellation, in-progress orders, COD funnel...). With finished orders only, those figures
would be misleading (100 % confirmed, 0 in progress...). This page shows only what makes sense.
"""
from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from ..bilan import bilan_metrics, bilan_table, coverage
from ..classification import TERMINEE_LE, finished_date_audit
from ..trends import auto_granularity, compute_trend, previous_period
from .components import cockpit_heading, render_data_table, render_section_kpis, tab_header
from .data_source import HISTORY_OPTIONS
from .filters import DELIVERY_DATE_TYPE, apply_date_filter, apply_filter_values, build_active_filters_summary
from .formatting import format_count, format_date, html_text, money, pct, tone_class

GRANULARITY_LABEL = {"Jour": "jour", "Semaine": "semaine", "Mois": "mois"}


def _delta(current, previous, kind: str) -> str:
    if previous is None or current is None or pd.isna(current) or pd.isna(previous):
        return ""
    if kind == "rate":
        diff = (current - previous) * 100
        return f"{'+' if diff >= 0 else ''}{diff:.1f} pt vs période précédente"
    if not previous:
        return ""
    change = (current - previous) / previous * 100
    return f"{'+' if change >= 0 else ''}{change:.0f} % vs période précédente"


def _previous_frame(loaded_df: pd.DataFrame, date_context: dict):
    window = previous_period(date_context.get("start_date"), date_context.get("end_date"))
    if not window:
        return None, None
    prev_df, _ = apply_date_filter(loaded_df, DELIVERY_DATE_TYPE, window[0], window[1])
    return apply_filter_values(prev_df, date_context.get("applied_filter_values")), window


def _render_banner(date_context: dict) -> None:
    start, end = date_context.get("start_date"), date_context.get("end_date")
    period = f"entre le {format_date(start)} et le {format_date(end)}" if start and end else "sur tout l'historique chargé"
    st.markdown(
        '<div class="filter-banner">'
        f"📦 <b>Vue Livraison/retour</b> : commandes <b>livrées ou retournées</b> {html_text(period)}, "
        "quel que soit leur jour de création. Pour juger tes pubs, ta confirmation ou tes commandes en cours, "
        "reviens sur <b>Date de création</b> dans la barre latérale."
        "</div>",
        unsafe_allow_html=True,
    )
    # Show the active filters on the page itself, so a filter is visibly taken into account.
    st.markdown(f'<div class="filter-banner">{html_text(build_active_filters_summary(date_context))}</div>', unsafe_allow_html=True)


def scoped_loaded_frame(loaded_df: pd.DataFrame, date_context: dict) -> pd.DataFrame:
    """All loaded orders (any date), restricted to the sidebar filters (shop, product, livreur...).

    The history check and the date audit look at every loaded order, not only the period,
    but they must follow the same filters as the figures: otherwise they stay frozen when
    a shop is chosen and the page looks as if the filter did nothing."""
    return apply_filter_values(loaded_df, date_context.get("applied_filter_values"))


def _history_advice(days: int | None) -> str:
    if days is None:
        return ""
    if days <= max(HISTORY_OPTIONS):
        return f"👉 Dans la barre latérale, choisis un **Historique chargé** d'au moins **{days} jours** (ou un export Excel plus long)."
    return (f"👉 Il faudrait {days} jours d'historique, plus que le maximum proposé ({max(HISTORY_OPTIONS)} jours) : "
            "choisis une **période plus courte ou plus récente** (ou un export Excel plus long).")


def _render_coverage(cov: dict, has_compare: bool) -> None:
    source = "mesuré sur tes commandes" if cov["margin_measured"] else "valeur par défaut, pas assez de commandes terminées pour le mesurer"
    if not cov["period_ok"]:
        st.error(
            f"⚠️ **Chiffres incomplets.** Les commandes terminées dans cette période ont pu être créées jusqu'à "
            f"{cov['margin_days']} jours avant ({source}). Les commandes chargées ne remontent qu'au "
            f"{format_date(cov['oldest_creation'])}, il faudrait remonter au {format_date(cov['needed_from'])}. "
            + _history_advice(cov["history_days_needed"])
        )
    elif has_compare and not cov["compare_ok"]:
        st.warning(
            "La comparaison avec la période précédente est masquée : l'historique chargé ne remonte pas assez loin "
            f"(il faudrait le {format_date(cov['compare_needed_from'])}). " + _history_advice(cov["compare_history_days_needed"])
        )
    st.caption(
        f"⏱️ Délai entre création et fin de commande : 99 % de tes commandes se terminent en moins de "
        f"{cov['margin_days']} jours ({source}). Commandes chargées depuis le {format_date(cov['oldest_creation'])}."
    )


def _render_kpis(m: dict, prev: dict | None, thresholds: dict) -> None:
    p = prev or {}
    render_section_kpis([
        ("Livrées", format_count(m["livrees"]), _delta(m["livrees"], p.get("livrees"), "count") or "commandes livrées dans la période", "good"),
        ("Retours", format_count(m["retours"]), _delta(m["retours"], p.get("retours"), "count") or "retournées ou en retour", "bad" if m["retours"] else "neutral"),
        ("Taux de livraison", pct(m["taux_livraison"]), _delta(m["taux_livraison"], p.get("taux_livraison"), "rate") or "livrées ÷ (livrées + retours)", tone_class(m["taux_livraison"], "delivery", thresholds)),
        ("CA livré", money(m["ca_livre"]), _delta(m["ca_livre"], p.get("ca_livre"), "count") or "montant des commandes livrées", "good"),
        ("Perte CA retours", money(m["ca_retours"]), _delta(m["ca_retours"], p.get("ca_retours"), "count") or "montant des commandes retournées", "bad" if m["ca_retours"] else "neutral"),
    ])
    st.caption(f"Panier moyen livré : {money(m['panier_moyen_livre'])}. Le CA livré n'est pas encore l'argent encaissé : l'encaissement arrive souvent quelques jours après la livraison.")


def _render_trend(df: pd.DataFrame, date_context: dict) -> None:
    start, end = date_context.get("start_date"), date_context.get("end_date")
    granularity = auto_granularity(start, end)
    trend = compute_trend(df, TERMINEE_LE, granularity, start, end)
    if trend.empty:
        return
    cockpit_heading(f"Livrées et retours par {GRANULARITY_LABEL.get(granularity, 'période')}", "Chaque commande est placée au jour où elle s'est terminée.")
    # A period cut by the start or end of the analysis window looks low only because it is partial.
    opacity = [0.35 if cut else 1.0 for cut in trend["periode_incomplete"]]
    fig = go.Figure()
    fig.add_bar(x=trend["periode"], y=trend["livrees"], name="Livrées", marker_color="#16a34a", marker_opacity=opacity)
    fig.add_bar(x=trend["periode"], y=trend["retours"], name="Retours", marker_color="#dc2626", marker_opacity=opacity)
    fig.update_layout(barmode="stack", height=300, margin=dict(l=10, r=10, t=10, b=10), legend=dict(orientation="h", y=1.1), plot_bgcolor="white")
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})
    if trend["periode_incomplete"].any():
        st.caption("Les barres pâles sont des périodes coupées par le début ou la fin de ta sélection : elles ne sont pas complètes.")


def _render_audit(loaded_df: pd.DataFrame) -> None:
    a = finished_date_audit(loaded_df)
    with st.expander(f"🔍 Contrôle des dates ({format_count(a['total'])} commandes chargées, avec tes filtres)", expanded=bool(a["sans_date"])):
        st.markdown(
            f"- ✅ **{format_count(a['terminees_datees'])}** terminées avec une date : elles peuvent apparaître dans cette vue\n"
            f"- ⏳ **{format_count(a['en_cours'])}** encore en cours : normal, elles apparaîtront quand elles seront livrées ou retournées\n"
            f"- 🔁 **{format_count(a['nouvelle_tentative'])}** en nouvelle tentative de livraison après un échec : pas encore terminées\n"
            f"- ❌ **{format_count(a['annulees'])}** annulées : jamais livrées, donc hors de cette vue"
        )
        if a["sans_date"]:
            st.warning(
                f"⚠️ **{format_count(a['sans_date'])} commande(s) livrée(s) ou retournée(s) sans date de livraison/retour** "
                "dans EcoManager. Elles ne peuvent pas être placées dans un mois, donc elles sont absentes de cette vue. "
                "À vérifier dans EcoManager."
            )


def render_bilan_page(df: pd.DataFrame, loaded_df: pd.DataFrame, date_context: dict, thresholds: dict) -> None:
    tab_header("Bilan livraison / retour", "Ce qui s'est terminé dans la période : livré ou retourné.")
    _render_banner(date_context)
    prev_df, window = _previous_frame(loaded_df, date_context)
    scoped = scoped_loaded_frame(loaded_df, date_context)
    cov = coverage(scoped, date_context.get("start_date"), date_context.get("end_date"), window[0] if window else None)
    _render_coverage(cov, has_compare=window is not None)
    if df.empty:
        st.info("Aucune commande livrée ou retournée sur cette période avec ces filtres.")
        _render_audit(scoped)
        return
    m = bilan_metrics(df)
    prev = bilan_metrics(prev_df) if prev_df is not None and cov["compare_ok"] and not prev_df.empty else None
    _render_kpis(m, prev, thresholds)
    if prev is not None:
        st.caption(f"Période précédente : {format_date(window[0])} – {format_date(window[1])}.")
    _render_trend(df, date_context)
    volume = int(thresholds.get("volume_sent", 1))
    for by, title, subtitle in [
        ("livreur", "Par livreur", "Qui livre le mieux, au moment où il livre."),
        ("produit", "Par produit", "Une commande à 2 produits compte pour les deux ; les montants sont partagés."),
        ("wilaya", "Par wilaya", "Où se concentrent les retours."),
    ]:
        cockpit_heading(title, subtitle)
        table = bilan_table(df, by, volume)
        render_data_table(table, list(table.columns), thresholds, "Aucune donnée.", sort_by="livrees")
    _render_audit(scoped)
