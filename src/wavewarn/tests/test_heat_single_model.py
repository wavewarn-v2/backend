"""
There must be ONE heat model. utils/heat_math.py is only a compatibility layer
over heatwave/heatwave_math.py. These tests fail if someone re-introduces a
second copy of the formulas or a different tier vocabulary.
"""
import pytest

from wavewarn.heatwave import heatwave_math as hm
from wavewarn.utils import heat_math as legacy

SAMPLES = [
    (20.0, 50.0), (27.0, 60.0), (30.0, 85.0), (33.0, 40.0),
    (35.0, 70.0), (38.0, 60.0), (40.0, 20.0), (44.0, 30.0), (46.0, 50.0),
]


@pytest.mark.parametrize("t,rh", SAMPLES)
def test_heat_index_comes_from_heatwave_math(t, rh):
    assert legacy.heat_index_c(t, rh) == hm.heat_index_c(t, rh)


@pytest.mark.parametrize("t,rh", SAMPLES)
def test_wbgt_comes_from_heatwave_math(t, rh):
    assert legacy.wbgt_shade_c(t, rh) == hm.wbgt_proxy_c(t, rh, None, None)


def test_wind_unit_is_converted_ms_to_kmh():
    # old signature takes m/s; heatwave_math takes km/h
    assert legacy.wbgt_shade_c(35.0, 60.0, wind_speed_m_s=5.0) == hm.wbgt_proxy_c(35.0, 60.0, 18.0, None)


@pytest.mark.parametrize("t,rh", SAMPLES)
def test_tier_is_the_stronger_of_the_two_indicators(t, rh):
    hi = legacy.heat_index_c(t, rh)
    wb = legacy.wbgt_shade_c(t, rh)
    expected = max(
        (hm.heat_index_tier(hi), hm.wbgt_proxy_tier(wb)),
        key=lambda tier: hm.TIER_ORDER[tier],
    )
    assert legacy.tier_from_heat(hi, wb) == expected


def test_only_the_shared_tier_names_are_ever_returned():
    allowed = set(hm.TIER_ORDER) | {"unknown"}
    for t, rh in SAMPLES:
        tier = legacy.tier_from_heat(legacy.heat_index_c(t, rh), legacy.wbgt_shade_c(t, rh))
        assert tier in allowed
    assert "risk" not in allowed


def test_missing_inputs_are_handled():
    assert legacy.heat_index_c(None, 50) is None
    assert legacy.heat_index_c(30, None) is None
    assert legacy.heat_index_c(float("nan"), 50) is None
    assert legacy.wbgt_shade_c(None, 50) is None
    assert legacy.tier_from_heat(None, None) == "unknown"
    assert legacy.tier_from_heat(45.0, None) == hm.heat_index_tier(45.0)
    assert legacy.tier_from_heat(None, 33.0) == hm.wbgt_proxy_tier(33.0)


def test_hot_humid_day_is_high_or_extreme_and_mild_day_is_safe():
    hot = legacy.tier_from_heat(legacy.heat_index_c(38, 60), legacy.wbgt_shade_c(38, 60))
    mild = legacy.tier_from_heat(legacy.heat_index_c(22, 50), legacy.wbgt_shade_c(22, 50))
    assert hot in ("high", "extreme")
    assert mild == "safe"


def test_unit_converters_still_available():
    assert legacy.c_to_f(100.0) == 212.0
    assert legacy.f_to_c(32.0) == 0.0
