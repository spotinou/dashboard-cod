"""Date « livraison/retour » : the usual figures on finished orders, and the history check."""
from datetime import date, datetime, timedelta


from src.bilan import DEFAULT_MARGIN_DAYS, coverage, margin_days
from src.metrics import compute_global_metrics, compute_livreur_metrics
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
    """The usual calculations, applied to the orders finished in November."""
    m = compute_global_metrics(november(month_orders()))
    assert m["orders_delivered"] == 2  # orders 1 and 2 (created in October)
    assert m["orders_returned_failed"] == 1  # order 3
    assert m["delivery_finalized_rate"] == 2 / 3
    assert m["ca_delivered"] == 5000.0 and m["ca_returned_failed"] == 2500.0
    assert m["orders_received"] == 3  # shown as is, even if it reads differently from the creation view


def test_in_progress_cancelled_and_retry_orders_never_enter_the_view():
    ids = set(november(month_orders())["order_id"])
    assert ids == {"DEM1", "DEM2", "DEM3"}


def test_creation_view_of_the_same_month_gives_other_figures():
    """The two views answer two questions: the figures differ, and both are right."""
    created, _ = apply_date_filter(month_orders(), "Date de création", *NOV)
    assert set(created["order_id"]) == {"DEM3", "DEM4", "DEM5", "DEM6", "DEM7"}


def test_usual_tables_work_on_finished_orders():
    table = compute_livreur_metrics(november(month_orders()))
    assert table["livrees"].sum() == 2 and table["retours"].sum() == 1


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


def test_history_check_follows_the_sidebar_filters():
    """The history check reads all loaded orders, restricted to the same filters as the figures."""
    from src.ecomanager import shops_to_dataframe
    from src.views.delivery_check import scoped_loaded_frame

    shop_a = [doc_order(1, "Livrée", "2026-09-01 10:00:00", shipped_at="2026-09-02 09:00:00", delivered_at="2026-09-05 10:00:00")]
    shop_b = [doc_order(3, "Retournée", "2026-11-03 10:00:00", shipped_at="2026-11-04 09:00:00", returned_at="2026-11-20 10:00:00")]
    loaded = shops_to_dataframe([("Boutique A", shop_a), ("Boutique B", shop_b)])
    assert coverage(scoped_loaded_frame(loaded, {}), *NOV)["oldest_creation"] == date(2026, 9, 1)
    only_b = scoped_loaded_frame(loaded, {"applied_filter_values": [("Boutique", ["Boutique B"])]})
    assert coverage(only_b, *NOV)["oldest_creation"] == date(2026, 11, 3)


def test_no_creation_date_means_no_alarm():
    """Nothing to check -> the page must not show a false 'incomplete figures' alert."""
    empty = month_orders().iloc[0:0]
    assert coverage(empty, *NOV)["oldest_creation"] is None


def test_auto_history_covers_period_comparison_and_margin():
    from src.bilan import auto_history_days
    options = [35, 65, 95, 125, 185]
    today = date(2026, 12, 4)
    # November: comparison from 2 Oct, minus 45 days -> 18 Aug -> 109 days -> 125
    assert auto_history_days(*NOV, 45, today, options) == 125
    # Last 7 days: comparison from 21 Nov, minus 30 days -> 22 Oct -> 44 days -> 65
    assert auto_history_days(date(2026, 11, 28), today, 30, today, options) == 65
    # Too far back: the largest choice
    assert auto_history_days(date(2026, 6, 1), date(2026, 6, 30), 45, today, options) == 185
    assert auto_history_days(None, None, 45, today, options) == 185


def test_history_is_extended_only_with_the_delivery_date():
    from src.views.data_source import DELIVERY_MARGIN_KEY, effective_history_days
    from src.views.filters import ANALYSIS_DATE_TYPE_KEY, ANALYSIS_PERIOD_VALUE_KEY
    today = date(2026, 12, 4)
    november = {ANALYSIS_PERIOD_VALUE_KEY: NOV}
    # usual dates: the user's choice, unchanged
    assert effective_history_days(65, {**november, ANALYSIS_DATE_TYPE_KEY: "Date de création"}, today) == 65
    # delivery date: extended for November (margin 45 by default)
    state = {**november, ANALYSIS_DATE_TYPE_KEY: DELIVERY_DATE_TYPE}
    assert effective_history_days(65, state, today) == 125
    # never shorter than the user's choice
    assert effective_history_days(185, state, today) == 185
    # a larger measured margin asks for more
    assert effective_history_days(65, {**state, DELIVERY_MARGIN_KEY: 70}, today) == 185
    # first visit, no period yet: last 30 days -> comparison + margin
    assert effective_history_days(35, {ANALYSIS_DATE_TYPE_KEY: DELIVERY_DATE_TYPE}, today) == 125


def test_automatic_reload_is_bounded_and_api_only():
    from src.views.data_source import DELIVERY_MARGIN_KEY, HISTORY_LOADED_KEY
    from src.views.delivery_check import needs_more_history
    from src.views.filters import ANALYSIS_DATE_TYPE_KEY, ANALYSIS_PERIOD_VALUE_KEY
    state = {ANALYSIS_DATE_TYPE_KEY: DELIVERY_DATE_TYPE, ANALYSIS_PERIOD_VALUE_KEY: (date.today() - timedelta(days=29), date.today()),
             HISTORY_LOADED_KEY: 125}
    # Excel: never reloads
    assert needs_more_history(dict(state), {"margin_days": 90}, ("fichier.xlsx", 100)) is False
    # API, measured margin bigger than expected -> reload once with more history
    s = dict(state)
    assert needs_more_history(s, {"margin_days": 90}, ("api", 65)) is True
    assert s[DELIVERY_MARGIN_KEY] == 90
    # the margin never goes down (no back and forth)
    needs_more_history(s, {"margin_days": 30}, ("api", 65))
    assert s[DELIVERY_MARGIN_KEY] == 90
    # already at the largest choice -> no more reload
    s[HISTORY_LOADED_KEY] = 185
    assert needs_more_history(s, {"margin_days": 120}, ("api", 65)) is False


def test_api_history_start_avoids_a_false_alarm():
    """API read every order created since 2 June: a first order on 1 August is not a gap."""
    df = orders_with_delay(40, 10, first=datetime(2026, 8, 1))  # margin 30 days
    assert coverage(df, *NOV, compare_start=date(2026, 8, 3))["compare_ok"] is False
    cov = coverage(df, *NOV, compare_start=date(2026, 8, 3), loaded_from=date(2026, 6, 2))
    assert cov["period_ok"] is True and cov["compare_ok"] is True
    assert cov["loaded_from"] == date(2026, 6, 2)


def test_api_history_start_is_only_known_for_the_api():
    from src.views.data_source import HISTORY_LOADED_KEY
    from src.views.delivery_check import api_history_start
    state = {HISTORY_LOADED_KEY: 185}
    assert api_history_start(state, ("fichier.xlsx", 100)) is None
    assert api_history_start(state, ("api", 65)) == date.today() - timedelta(days=185)
    assert api_history_start({}, ("api", 65)) is None


def test_calendar_draft_is_brought_back_inside_new_bounds():
    """Back to 'Date de création' after a long period in the delivery view: no crash."""
    from src.views.filters import ANALYSIS_PERIOD_DRAFT_KEY, initialize_analysis_period_selector
    lo, hi = date(2026, 9, 30), date(2026, 12, 3)
    state = {}
    initialize_analysis_period_selector(state, ("api", 65), date(2026, 6, 2), hi)
    state[ANALYSIS_PERIOD_DRAFT_KEY] = (date(2026, 9, 5), hi)
    initialize_analysis_period_selector(state, ("api", 65), lo, hi)
    start, end = state[ANALYSIS_PERIOD_DRAFT_KEY]
    assert lo <= start <= end <= hi
    # a range being picked (one date) inside the bounds is left alone
    state[ANALYSIS_PERIOD_DRAFT_KEY] = (date(2026, 10, 10),)
    initialize_analysis_period_selector(state, ("api", 65), lo, hi)
    assert state[ANALYSIS_PERIOD_DRAFT_KEY] == (date(2026, 10, 10),)
