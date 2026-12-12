from wavewarn.heatwave.briefing import day_plan
from wavewarn.heatwave.heat_profile import BASE_LIMIT_C, compute_limit, parse_health


def test_default_is_base_limit():
    lim = compute_limit()
    assert lim.limit_c == BASE_LIMIT_C and lim.reasons == []


def test_two_people_same_city_get_different_limits():
    local = compute_limit(age="adult", routine="indoor", cooling="ac", home_summer_high_c=41)
    visitor = compute_limit(age="older", health=parse_health("heart,bp"), routine="outdoor",
                            cooling="fan", home_summer_high_c=27, home_month_high_c=24,
                            place_high_c=42, days_here=2)
    assert local.limit_c >= 40
    assert visitor.limit_c <= 33
    texts = " ".join(r["text"] for r in visitor.reasons)
    assert "mild summers" in texts and "2 weeks" in texts and "Health" in texts


def test_newcomer_adjusts_over_two_weeks():
    kw = dict(home_month_high_c=25, place_high_c=41)
    d1 = compute_limit(days_here=0, **kw).limit_c
    d10 = compute_limit(days_here=10, **kw).limit_c
    d20 = compute_limit(days_here=20, **kw).limit_c
    assert d1 < d10 <= d20 == BASE_LIMIT_C


def test_parse_health_ignores_unknown():
    assert parse_health("heart, junk,LUNG,heart") == ["heart", "lung"]


def _rows(feels):
    return [{"hour": h, "feels": f} for h, f in feels]


def test_day_plan_words():
    lim = compute_limit()  # 39
    rows = _rows([(h, 30 + (h - 6) * 1.5 if h < 15 else 44 - (h - 15) * 2.5) for h in range(0, 24)])
    p = day_plan(rows, lim)
    assert p["status"] == "avoid"
    assert p["text"].startswith("Fine until") and "Avoid" in p["text"] and "Fine after" in p["text"]
    assert p["hours_over"] > 0 and p["over_by_c"] > 0


def test_day_plan_all_fine():
    p = day_plan(_rows([(h, 25) for h in range(6, 21)]), compute_limit())
    assert p["text"] == "Fine for you all day" and p["status"] == "ok"
