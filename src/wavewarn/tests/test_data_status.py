from wavewarn.utils.data_status import (
    ALL_STATUSES, EXTRAPOLATED, FORECAST, MISSING, OBSERVED, STALE, weakest_status,
)


def test_all_seven_statuses_exist():
    assert set(ALL_STATUSES) == {
        "observed", "forecast", "derived", "modelled", "extrapolated", "stale", "missing",
    }


def test_least_certain_component_wins():
    assert weakest_status(FORECAST, OBSERVED) == FORECAST
    assert weakest_status(FORECAST, EXTRAPOLATED) == EXTRAPOLATED
    assert weakest_status(OBSERVED, OBSERVED) == OBSERVED
    assert weakest_status(EXTRAPOLATED, STALE) == STALE


def test_missing_components_are_ignored_unless_everything_is_missing():
    assert weakest_status(FORECAST, MISSING) == FORECAST
    assert weakest_status(MISSING, MISSING) == MISSING
    assert weakest_status() == MISSING
