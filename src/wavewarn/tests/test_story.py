from wavewarn.heatwave.story import place_story


def _d(date, hi, lo, normal=None, hi_feel=None, tier="moderate", hour=14):
    return {"date": date, "max_temperature_c": hi, "min_temperature_c": lo,
            "max_heat_index_c": hi_feel, "daytime_peak_tier": tier, "peak_hour": hour,
            "heatwave": {"normal_max_c": normal}}


def test_two_places_read_differently():
    hot = [_d(f"2026-05-{10+i:02d}", 42 + i % 3, 29, normal=39, hi_feel=46, tier="extreme") for i in range(10)]
    mild = [_d(f"2026-12-{10+i:02d}", 24 - (i > 6) * 3, 13, normal=27) for i in range(10)]
    a, b = place_story(hot), place_story(mild)
    assert a != b
    assert "warmer than the usual 39°" in a and "Nights stay warm" in a and "feeling like 46°" in a
    assert "cooler than the usual 27°" in b
    assert "cools later" in b


def test_story_empty_without_data():
    assert place_story([]) == ""
