"""Vue « Livraison/retour » : figures and completeness check."""
from datetime import date, datetime, timedelta

import pandas as pd

from src.bilan import BILAN_GROUP_COLUMNS, DEFAULT_MARGIN_DAYS, bilan_metrics, bilan_table, coverage, margin_days
from src.ecomanager import orders_to_dataframe
from src.views.filters import DELIVERY_DATE_TYPE, apply_date_filter
from tests.test_ecomanager import doc_order

NOV = (date(2026, 11, 1), date(2026, 11, 30))


def month_orders():
    return orders_to_dataframe([
        # created in October, delivered in November -> November in this view
        doc_order(1, "Livrée", "2026-10-20 10:00:00", shipped_at="2026-10-22 09:00:00", delivered_at="2026-11-03 15:00:00", total="3000"),
        doc_order(2, "Encaissée", "2026-10-25 10:00:00", shipped_at="2026-10-26 09:00:00", paid_at="2026-11-09 12:00:00", total="2000"),
        doc_order(3, "Retournée", "2026-11-02 10:00:00", shipped_at="2026-11-03 09:00:00", returned_at="2026-11-12 10:00:00", total="2500"),
        # created in November, delivered in December -> NOT November in this view
        doc_order(4, "Livrée", "2026-11-28 10:00:00", shipped_at="2026-11-29 09:00:00", delivered_at="2026-12-02 10:00:00", total="1000"),
        # failed then still in delivery: not finished
        doc_order(5, "En livraison", "2026-11-10 10:00:00", shipped_at="2026-11-11 09:00:00", failed_at="2026-11-20 10:00:00"),
        doc_order(6, "En confirmation", "2026-11-15 10:00:00"),
        doc_order(7, "Annulée", "2026-11-16 10:00:00", canceled_at="2026-11-16 12:00:00"),
    ])


def november(df):
    filtered, _ = apply_date_filter(df, DELIVERY_DATE_TYPE, *NOV)
    return filtered


def test_a_month_counts_what_ended_in_it_whatever_the_creation_day():
    m = bilan_metrics(november(month_orders()))
    assert m["livrees"] == 2  # orders 1 and 2 (created in October)
    assert m["retours"] == 1  # order 3
    assert m["terminees"] == 3
    assert m["taux_livraison"] == 2 / 3
    assert m["ca_livre"] == 5000.0 and m["ca_retours"] == 2500.0
    assert m["panier_moyen_livre"] == 2500.0


def test_in_progress_cancelled_and_retry_orders_never_enter_the_view():
    ids = set(november(month_orders())["order_id"])
    assert ids == {"DEM1", "DEM2", "DEM3"}


def test_creation_view_of_the_same_month_gives_other_figures():
    """The two views answer two questions: the figures differ, and both are right."""
    created, _ = apply_date_filter(month_orders(), "Date de création", *NOV)
    assert set(created["order_id"]) == {"DEM3", "DEM4", "DEM5", "DEM6", "DEM7"}


def test_by_group_tables_keep_only_meaningful_columns():
    df = november(month_orders())
    for by in ("livreur", "produit", "wilaya"):
        table = bilan_table(df, by)
        assert list(table.columns) == [by, *BILAN_GROUP_COLUMNS]
        assert table["livrees"].sum() == 2 and table["retours"].sum() == 1


def test_empty_period_gives_empty_tables():
    assert bilan_table(november(month_orders()).iloc[0:0], "livreur").empty


# --- Completeness ----------------------------------------------------------------------

def orders_with_delay(n, delay_days, first=datetime(2026, 6, 1)):
    out = []
    for i in range(n):
        created = first + timedelta(days=i)
        out.append(doc_order(100 + i, "Livrée", created.strftime("%Y-%m-%d 10:00:00"),
                             shipped_at=created.strftime("%Y-%m-%d 12:00:00"),
                             delivered_at=(created + timedelta(days=delay_days)).strftime("%Y-%m-%d 10:00:00")))
    return orders_to_dataframe(out)


def test_margin_is_measured_on_real_delays_with_a_floor():
    assert margin_days(orders_with_delay(40, 10)) == (30, True)  # never under 30 days
    assert margin_days(orders_with_delay(40, 50)) == (50, True)  # slow returns -> bigger margin


def test_margin_falls_back_to_default_without_enough_orders():
    assert margin_days(orders_with_delay(5, 10)) == (DEFAULT_MARGIN_DAYS, False)


def test_short_history_is_flagged_even_if_one_old_delivery_exists():
    """Orders loaded from 20 October: November needs orders created from mid-September."""
    cov = coverage(month_orders(), *NOV)
    assert cov["oldest_creation"] == date(2026, 10, 20)
    assert cov["period_ok"] is False
    assert cov["needed_from"] == date(2026, 11, 1) - timedelta(days=DEFAULT_MARGIN_DAYS)


def test_long_history_is_complete_and_compare_needs_more():
    df = orders_with_delay(40, 10, first=datetime(2026, 9, 1))  # created from 1 September, margin 30 days
    cov = coverage(df, *NOV, compare_start=date(2026, 10, 2))
    assert cov["period_ok"] is True  # 1 Sept <= 1 Nov - 30 days
    assert cov["compare_ok"] is True  # 1 Sept <= 2 Oct - 30 days
    cov = coverage(df, *NOV, compare_start=date(2026, 9, 15))
    assert cov["compare_ok"] is False


def test_period_and_comparison_needs_are_reported_separately():
    """The error about the period must not ask for the history of the comparison."""
    df = orders_with_delay(40, 10, first=datetime(2026, 9, 1))  # margin 30 days
    cov = coverage(df, *NOV, compare_start=date(2026, 10, 2))
    assert cov["needed_from"] == date(2026, 10, 2)  # 1 Nov - 30 days
    assert cov["compare_needed_from"] == date(2026, 9, 2)  # 2 Oct - 30 days


def test_history_check_and_date_audit_follow_the_sidebar_filters():
    """Bug report: in the Livraison/retour view, choosing a shop seemed to change nothing.
    The date audit and the history check read ALL loaded orders, ignoring the filters."""
    from src.classification import finished_date_audit
    from src.ecomanager import shops_to_dataframe
    from src.views.bilan_view import scoped_loaded_frame

    shop_a = [doc_order(1, "Livrée", "2026-11-01 10:00:00", shipped_at="2026-11-02 09:00:00", delivered_at="2026-11-05 10:00:00"),
              doc_order(2, "Livrée", "2026-11-02 10:00:00")]  # no date: anomaly in shop A only
    shop_b = [doc_order(3, "Retournée", "2026-11-03 10:00:00", shipped_at="2026-11-04 09:00:00", returned_at="2026-11-20 10:00:00")]
    loaded = shops_to_dataframe([("Boutique A", shop_a), ("Boutique B", shop_b)])
    assert finished_date_audit(loaded)["total"] == 3

    only_b = scoped_loaded_frame(loaded, {"applied_filter_values": [("Boutique", ["Boutique B"])]})
    audit = finished_date_audit(only_b)
    assert audit["total"] == 1 and audit["sans_date"] == 0
    assert coverage(only_b, *NOV)["oldest_creation"] == date(2026, 11, 3)

    no_filter = scoped_loaded_frame(loaded, {})
    assert finished_date_audit(no_filter)["total"] == 3
