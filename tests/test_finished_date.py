"""Date « Terminée le » (future vue Livraison/retour).

Two promises are checked here:
1. the date follows the agreed rule, case by case;
2. adding the column changes NO figure of the dashboard (anti-regression).
"""
from datetime import date

import pandas as pd
import pytest

from src.classification import TERMINEE_LE, finished_date_audit
from src.ecomanager import orders_to_dataframe
from src.health import average_delivery_days, stuck_orders
from src.metrics import (
    compute_confirmation_metrics,
    compute_global_metrics,
    compute_livreur_metrics,
    compute_livreur_wilaya_alerts,
    compute_product_metrics,
    compute_product_wilaya_alerts,
    compute_wilaya_metrics,
)
from src.trends import compute_trend
from src.views.filters import DATE_TYPE_COLUMNS, DATE_TYPE_OPTIONS, apply_date_filter, available_date_bounds
from tests.test_ecomanager import doc_order


def finished(df: pd.DataFrame, order_id: int):
    value = df.loc[df["order_id"] == f"DEM{order_id}", TERMINEE_LE].iloc[0]
    return None if pd.isna(value) else pd.Timestamp(value).strftime("%Y-%m-%d")


@pytest.fixture
def cases() -> pd.DataFrame:
    two_items = [
        {"sku": "A", "title_fr": "Montre", "selling_price": "1000", "quantity": 1},
        {"sku": "B", "title_fr": "Bracelet", "selling_price": "500", "quantity": 1},
    ]
    orders = [
        doc_order(1, "Livrée", "2026-10-20 10:00:00", shipped_at="2026-10-22 09:00:00", delivered_at="2026-11-03 15:00:00"),
        doc_order(2, "Encaissée", "2026-10-25 10:00:00", shipped_at="2026-10-26 09:00:00", paid_at="2026-11-09 12:00:00"),
        doc_order(3, "Retournée", "2026-10-28 10:00:00", shipped_at="2026-10-29 09:00:00",
                  failed_at="2026-11-02 10:00:00", returned_at="2026-11-12 10:00:00"),
        doc_order(4, "En retour", "2026-11-01 10:00:00", shipped_at="2026-11-02 09:00:00", failed_at="2026-11-28 10:00:00"),
        doc_order(5, "En livraison", "2026-11-20 10:00:00", shipped_at="2026-11-21 09:00:00", failed_at="2026-11-28 10:00:00"),
        doc_order(6, "En livraison", "2026-11-25 10:00:00", shipped_at="2026-11-26 09:00:00"),
        doc_order(7, "Annulée", "2026-11-05 10:00:00", canceled_at="2026-11-05 12:00:00"),
        doc_order(8, "Livrée", "2026-11-06 10:00:00"),
        doc_order(9, "Livrée", "2026-11-07 10:00:00", shipped_at="2026-11-08 09:00:00",
                  failed_at="2026-11-10 10:00:00", delivered_at="2026-11-14 10:00:00", items=two_items),
        doc_order(10, "En confirmation", "2026-11-29 10:00:00"),
    ]
    return orders_to_dataframe(orders)


def test_delivered_uses_delivery_date_then_payment_date(cases):
    assert finished(cases, 1) == "2026-11-03"
    assert finished(cases, 2) == "2026-11-09"  # "Encaissée" without delivery date


def test_returned_uses_return_date_then_failure_date_only_when_going_back(cases):
    assert finished(cases, 3) == "2026-11-12"  # return date wins over the failure date
    assert finished(cases, 4) == "2026-11-28"  # "En retour": the failure is the end


def test_failed_attempt_still_in_delivery_is_not_an_end(cases):
    """Failure then delivered later: last month's figures must not change afterwards."""
    assert finished(cases, 5) is None
    assert finished(cases, 9) == "2026-11-14"  # failed once, then delivered: delivery date


def test_in_progress_and_cancelled_orders_have_no_date(cases):
    assert finished(cases, 6) is None
    assert finished(cases, 7) is None
    assert finished(cases, 10) is None


def test_every_line_of_an_order_gets_the_same_date(cases):
    lines = cases[cases["order_id"] == "DEM9"]
    assert len(lines) == 2 and lines[TERMINEE_LE].nunique() == 1


def test_audit_counts_orders_not_lines(cases):
    assert finished_date_audit(cases) == {
        "total": 10,
        "terminees_datees": 5,  # orders 1, 2, 3, 4, 9
        "en_cours": 2,  # orders 6, 10
        "annulees": 1,  # order 7
        "nouvelle_tentative": 1,  # order 5
        "sans_date": 1,  # order 8: "Livrée" without any date -> anomaly to show
    }


def test_audit_of_empty_table():
    empty = orders_to_dataframe([doc_order(1, "Livrée", "2026-11-01 10:00:00", delivered_at="2026-11-02 10:00:00")]).iloc[0:0]
    assert finished_date_audit(empty)["total"] == 0


# --- Anti-regression: the new column must not change any figure -------------------------

def _fingerprint(df: pd.DataFrame) -> dict:
    out = {
        "global": compute_global_metrics(df),
        "confirmation": compute_confirmation_metrics(df),
        "livreurs": compute_livreur_metrics(df),
        "produits": compute_product_metrics(df, 1),
        "wilayas": compute_wilaya_metrics(df, 1),
        "produit_wilaya": compute_product_wilaya_alerts(df, 1),
        "livreur_wilaya": compute_livreur_wilaya_alerts(df, 1),
        "bornes": available_date_bounds(df),
        "bloquees": stuck_orders(df, date(2026, 12, 3)),
        "delais": average_delivery_days(df),
    }
    for label in DATE_TYPE_COLUMNS:  # the four usual dates
        filtered, context = apply_date_filter(df, label, date(2026, 11, 1), date(2026, 11, 30))
        out[f"filtre {label}"] = (sorted(filtered["order_id"].unique()), context["kept_rows"], context["missing_date_count"])
        out[f"tendance {label}"] = compute_trend(df, context["date_column"], "Jour", date(2026, 11, 1), date(2026, 11, 30))
    return out


def _assert_same(a, b, path="") -> None:
    if isinstance(a, pd.DataFrame):
        pd.testing.assert_frame_equal(a.reset_index(drop=True), b.reset_index(drop=True), obj=path)
    elif isinstance(a, dict):
        assert a.keys() == b.keys(), path
        for key in a:
            _assert_same(a[key], b[key], f"{path}/{key}")
    elif isinstance(a, (list, tuple)):
        assert len(a) == len(b), path
        for i, (x, y) in enumerate(zip(a, b)):
            _assert_same(x, y, f"{path}[{i}]")
    else:
        assert a == b or (pd.isna(a) and pd.isna(b)), f"{path}: {a!r} != {b!r}"


def test_new_column_changes_no_figure(cases):
    _assert_same(_fingerprint(cases), _fingerprint(cases.drop(columns=[TERMINEE_LE])))


def test_usual_date_types_and_calendar_columns_are_unchanged():
    """The four usual dates keep their columns; the calendar bounds and the date audit
    still use only them, so the usual views are computed exactly as before."""
    from src.views.filters import DATE_TYPE_COLUMNS, DELIVERY_DATE_TYPE, MENU_DATE_COLUMNS
    assert DATE_TYPE_OPTIONS[:4] == ["Date de création", "Date d'affectation", "Date de confirmation", "Date d'expédition"]
    assert DATE_TYPE_OPTIONS[0] == "Date de création"  # still the default
    assert list(DATE_TYPE_COLUMNS.values()) == ["Crée le", "Affectée le", "Confirmée le", "Expédiée le"]
    assert MENU_DATE_COLUMNS[DELIVERY_DATE_TYPE] == TERMINEE_LE
