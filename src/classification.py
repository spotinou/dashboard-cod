from __future__ import annotations

import pandas as pd

CONFIRMED_STATUSES = {
    "en_confirmation",
    "preparation",
    "dispatch",
    "en_livraison",
    "livree",
    "encaissee",
    "en_retour",
    "retournee",
}
SENT_STATUSES = {"dispatch", "en_livraison", "livree", "encaissee", "en_retour", "retournee"}
KNOWN_STATUSES = {"annulee", *CONFIRMED_STATUSES}

LIVREE_LE = "Livr\u00e9e le"
ENCAISSEE_LE = "Encaiss\u00e9e le"
ECHOUEE_LE = "Echou\u00e9e le"
RETOURNEE_LE = "Retourn\u00e9e le"
EXPEDIEE_LE = "Exp\u00e9di\u00e9e le"


def add_classification_columns(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()

    out["is_status_known"] = out["status_norm"].isin(KNOWN_STATUSES)
    out["is_cancelled"] = out["status_norm"] == "annulee"
    out["is_confirmed_net"] = ~out["is_cancelled"]
    out["is_in_confirmation"] = out["is_status_known"] & (~out["is_cancelled"]) & (out["status_norm"] == "en_confirmation")
    out["is_dispatch"] = out["is_status_known"] & (~out["is_cancelled"]) & (out["status_norm"] == "dispatch")
    out["is_delivered"] = out["is_status_known"] & (~out["is_cancelled"]) & (
        out["status_norm"].isin({"livree", "encaissee"})
        | out[LIVREE_LE].notna()
        | out[ENCAISSEE_LE].notna()
    )
    out["is_return_or_failed"] = out["is_status_known"] & (~out["is_cancelled"]) & (~out["is_delivered"]) & (
        out["status_norm"].isin({"en_retour", "retournee"})
        | out[ECHOUEE_LE].notna()
        | out[RETOURNEE_LE].notna()
    )
    out["is_preparation"] = out["is_status_known"] & (~out["is_cancelled"]) & (
        (out["status_norm"] == "preparation")
        | (
            out["is_confirmed_net"]
            & out[EXPEDIEE_LE].isna()
            & ~out["is_in_confirmation"]
            & ~out["status_norm"].isin(SENT_STATUSES)
            & ~out["is_delivered"]
            & ~out["is_return_or_failed"]
        )
    )
    out["is_sent"] = out["is_status_known"] & (~out["is_cancelled"]) & (~out["is_preparation"]) & (
        out[EXPEDIEE_LE].notna() | out["status_norm"].isin(SENT_STATUSES)
    )
    out["is_in_delivery"] = out["is_sent"] & (out["status_norm"] == "en_livraison") & ~out["is_delivered"] & ~out["is_return_or_failed"]
    out["is_non_finalized_sent"] = out["is_sent"] & ~out["is_delivered"] & ~out["is_return_or_failed"]
    out["is_unclassified"] = out["is_confirmed_net"] & ~out["is_in_confirmation"] & ~out["is_preparation"] & ~out["is_sent"]
    out["is_delivery_finalized"] = out["is_delivered"] | out["is_return_or_failed"]
    out["ca_total"] = out["Total commande"].astype(float)
    out["ca_delivered"] = out["ca_total"].where(out["is_delivered"], 0.0)
    out["ca_in_confirmation"] = out["ca_total"].where(out["is_in_confirmation"], 0.0)
    out["ca_dispatch"] = out["ca_total"].where(out["is_dispatch"], 0.0)
    out["ca_in_delivery"] = out["ca_total"].where(out["is_in_delivery"], 0.0)
    out["ca_preparation"] = out["ca_total"].where(out["is_preparation"], 0.0)
    out["ca_returned_failed"] = out["ca_total"].where(out["is_return_or_failed"], 0.0)
    return out

# --- Date « Terminée le » (vue Livraison/retour) ------------------------------------------
# Day an order ended: delivered or returned. Computed once here, from the flags above, so
# every screen reads the same date. It never changes a flag or an amount: it only tells
# which orders end inside a period.
TERMINEE_LE = "Terminée le"
RETURN_STATUSES = {"en_retour", "retournee"}


def add_finished_date(df: pd.DataFrame) -> pd.DataFrame:
    """Add "Terminée le".

    - delivered: "Livrée le", else "Encaissée le";
    - returned: "Retournée le", else "Echouée le" only when the order is really going back
      (status "En retour" / "Retournée"). A failed attempt on an order still "En livraison"
      is a new attempt, not an end, so it gets no date (otherwise last month's figures
      would change once the order is finally delivered);
    - anything else (in progress, cancelled): empty."""
    out = df.copy()
    delivered_date = out[LIVREE_LE].fillna(out[ENCAISSEE_LE])
    going_back = out["status_norm"].isin(RETURN_STATUSES)
    return_date = out[RETOURNEE_LE].fillna(out[ECHOUEE_LE].where(going_back))
    finished = pd.Series(pd.NaT, index=out.index, dtype="datetime64[ns]")
    finished = finished.mask(out["is_delivered"], pd.to_datetime(delivered_date, errors="coerce"))
    finished = finished.mask(out["is_return_or_failed"], pd.to_datetime(return_date, errors="coerce"))
    out[TERMINEE_LE] = finished
    return out



# --- Contrôle : commandes terminées sans date ------------------------------------------------
# An order counted as delivered or returned but with no usable date cannot be placed in any
# period, so it is missing from the "Date de livraison/retour" view. These helpers make
# those orders visible instead of letting them disappear silently.
AUDIT_DETAIL_COLUMNS = ["Référence commande", "Boutique", "Statut commande", "Livreur", "Crée le"]


def _finished_date_flags(df: pd.DataFrame) -> pd.DataFrame:
    """One row per order: finished?, has a date?, failed attempt now re-delivered?"""
    keys = ["is_cancelled", "is_delivered", "is_return_or_failed"]
    grouped = df.assign(_has_date=df[TERMINEE_LE].notna(), _going_back=df["status_norm"].isin(RETURN_STATUSES) | df[RETOURNEE_LE].notna())
    o = grouped.groupby("order_id", dropna=False)[[*keys, "_has_date", "_going_back"]].max()
    o["finished"] = o["is_delivered"] | o["is_return_or_failed"]
    o["retry"] = o["is_return_or_failed"] & ~o["is_delivered"] & ~o["_going_back"] & ~o["_has_date"]
    o["missing_date"] = o["finished"] & ~o["_has_date"] & ~o["retry"]
    return o


def finished_date_audit(df: pd.DataFrame) -> dict:
    """Orders (not rows) split by why they have, or lack, a "Terminée le" date.
    `sans_date` is the only anomaly."""
    if df.empty:
        return {"total": 0, "terminees_datees": 0, "en_cours": 0, "annulees": 0, "nouvelle_tentative": 0, "sans_date": 0}
    o = _finished_date_flags(df)
    return {
        "total": int(len(o)),
        "terminees_datees": int((o["finished"] & o["_has_date"]).sum()),
        "en_cours": int((~o["finished"] & ~o["is_cancelled"]).sum()),
        "annulees": int((o["is_cancelled"] & ~o["finished"]).sum()),
        "nouvelle_tentative": int(o["retry"].sum()),
        "sans_date": int(o["missing_date"].sum()),
    }


def orders_without_finished_date(df: pd.DataFrame) -> pd.DataFrame:
    """The anomalous orders themselves, one row each, to look them up in EcoManager."""
    if df.empty:
        return pd.DataFrame(columns=AUDIT_DETAIL_COLUMNS)
    o = _finished_date_flags(df)
    ids = o.index[o["missing_date"]]
    cols = [c for c in AUDIT_DETAIL_COLUMNS if c in df.columns]
    detail = df[df["order_id"].isin(ids)].groupby("order_id", dropna=False)[cols].first().reset_index(drop=True)
    return detail.sort_values(cols[-1], ascending=False).reset_index(drop=True) if len(detail) else detail
