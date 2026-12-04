from wavewarn.utils.risk_unified import (
    combine_tiers, normalize_tier, tier_to_score, worse_tier, worse_aqi_tier,
    COMMON_ORDER,
)


def test_five_level_scale_is_shared_with_heat_engine():
    assert list(COMMON_ORDER)[1:] == ["safe", "caution", "moderate", "high", "extreme"]


def test_legacy_risk_label_means_high():
    assert normalize_tier("risk") == "high"


def test_aqi_vocabulary_is_understood():
    # Regression: AQI labels once scored 0 because they were looked up in the heat table.
    assert normalize_tier("good", is_aqi=True) == "safe"
    assert normalize_tier("moderate", is_aqi=True) == "caution"        # AQI 51-100
    assert normalize_tier("unhealthy_for_sensitive", is_aqi=True) == "moderate"
    assert normalize_tier("unhealthy", is_aqi=True) == "high"
    assert normalize_tier("hazardous", is_aqi=True) == "extreme"
    assert tier_to_score("unhealthy", is_aqi=True) == 80


def test_the_word_moderate_means_different_things_for_heat_and_aqi():
    assert normalize_tier("moderate") == "moderate"                    # heat tier
    assert normalize_tier("moderate", is_aqi=True) == "caution"        # AQI label
    # combine_tiers receives an AQI label as its 2nd argument:
    assert combine_tiers("unknown", "moderate")[1] == "caution"
    assert combine_tiers("moderate", "unknown")[1] == "moderate"


def test_bad_air_changes_the_result():
    clean_score, _ = combine_tiers("safe", "good")
    dirty_score, dirty_tier = combine_tiers("safe", "unhealthy")
    assert dirty_score > clean_score
    assert dirty_tier == "high"          # never below the worst single hazard


def test_dangerous_heat_is_not_diluted_by_clean_air():
    assert combine_tiers("high", "good")[1] == "high"
    assert combine_tiers("moderate", "good")[1] == "moderate"


def test_extreme_either_side_is_extreme():
    assert combine_tiers("extreme", "good")[1] == "extreme"
    assert combine_tiers("safe", "hazardous")[1] == "extreme"


def test_unknown_is_not_treated_as_safe():
    assert combine_tiers("high", "unknown") == (80, "high")
    assert combine_tiers("unknown", "unknown") == (0, "unknown")


def test_both_moderate_stays_moderate():
    assert combine_tiers("moderate", "unhealthy_for_sensitive") == (60, "moderate")


def test_weights_are_normalised():
    a = combine_tiers("caution", "unhealthy", w_heat=0.6, w_aqi=0.4)
    b = combine_tiers("caution", "unhealthy", w_heat=6.0, w_aqi=4.0)
    assert a == b
    assert combine_tiers("caution", "unhealthy", w_heat=0, w_aqi=0)[0] == round((40 + 80) / 2)


def test_worse_helpers():
    assert worse_tier("caution", "high") == "high"
    assert worse_tier("risk", "caution") == "high"                     # legacy alias
    assert worse_aqi_tier("good", "unhealthy") == "unhealthy"
    assert worse_aqi_tier("unknown", "good") == "good"
