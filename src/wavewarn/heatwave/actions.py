"""
Fixed actions for each alert colour.

Every alert carries a short list of things to do now, the same list every
time for the same kind and colour, so people learn them (the Ahmedabad and
French heat plans work this way: a named level always means the same steps).

Colours:
  yellow - be aware: plan around the hot (or cold, or stormy) hours
  orange - be prepared: change your day
  red    - take action: stay safe, check on others, know the danger signs

The first action is the one the push message shows ("Now: ..."). Wording
gives permission rather than orders ("It's fine to ..."): people who are
told it is normal to switch the fan or AC on are more likely to do it.
"""

from __future__ import annotations

from typing import Dict, List, Optional

from .personas import emergency_number

LEVEL_NAMES = {
    "yellow": ("Yellow", "Be aware"),
    "orange": ("Orange", "Be prepared"),
    "red": ("Red", "Take action"),
}

HEAT = {
    "yellow": [
        "Drink a glass of water every hour, even if you are not thirsty",
        "Keep outdoor work and errands to the morning or evening",
        "Close curtains on sunny windows by 10 AM",
    ],
    "orange": [
        "It's fine to switch the fan, cooler or AC on now. Don't wait until you feel ill",
        "Stay out of the sun from noon to 4 PM",
        "Drink water every 30 minutes outside, and rest in shade",
        "Call an older relative or neighbour today",
    ],
    "red": [
        "Stay in the coolest room. Switch the fan, cooler or AC on now",
        "Cool down with a wet cloth on the neck and wrists, or a cool shower",
        "Call older people and anyone living alone, twice today",
        "Confusion, fainting or hot dry skin is an emergency: call {emergency}",
    ],
}

NIGHT = {
    "yellow": [
        "Open windows after dark if it is cooler outside",
        "Drink a glass of water before bed",
    ],
    "orange": [
        "It's fine to keep the fan or AC on through the night",
        "Sleep in the coolest room, with a damp sheet or wet cloth",
        "Check on older people in the morning",
    ],
    "red": [
        "Keep the fan or AC on all night",
        "Sleep in the coolest room, never in a hot top-floor room",
        "Check on older people first thing in the morning",
    ],
}

COLD = {
    "yellow": [
        "Wear layers and cover head, hands and feet",
        "Keep babies and older people warm at night",
    ],
    "orange": [
        "Stay indoors in the early morning",
        "Never sleep with a coal or wood heater burning in a closed room",
        "Check on older neighbours",
    ],
    "red": [
        "Avoid going out at night and early morning",
        "Shivering, numbness or confusion is an emergency: call {emergency}",
        "Never sleep with a coal or wood heater burning",
    ],
}

STORM = {
    "yellow": [
        "Plan travel around the storm hours",
        "Charge your phone",
    ],
    "orange": [
        "When you hear thunder, go inside a building or a closed car",
        "Don't shelter under trees, poles or tin roofs",
        "Riders: stop and wait it out, don't ride through lightning",
    ],
    "red": [
        "Stay indoors through the storm hours",
        "Unplug appliances and stay away from water and metal",
        "Don't shelter under trees, poles or tin roofs",
    ],
}

RAIN = {
    "yellow": [
        "Carry a raincoat and allow extra travel time",
        "Ride slowly: roads are slippery in the first rain",
    ],
    "orange": [
        "Avoid underpasses and low roads: they flood first",
        "Don't walk or ride through moving water",
        "Keep phone and documents in a plastic bag",
    ],
    "red": [
        "Stay off the roads if you can",
        "Never drive or ride through flood water",
        "Move to higher ground if water enters your home",
    ],
}

SNOW = {
    "yellow": [
        "Wear shoes with grip and walk carefully on icy paths",
        "Allow extra travel time",
    ],
    "orange": [
        "Avoid two-wheelers: roads can be icy",
        "Keep warm layers, a torch and a charged phone with you",
    ],
    "red": [
        "Stay off the roads if you can",
        "Keep your home heated safely: never use a charcoal stove in a closed room",
    ],
}

WIND = {
    "yellow": [
        "Tie down loose things on balconies and roofs",
    ],
    "orange": [
        "Keep away from trees, hoardings and weak walls",
        "Two-wheelers: slow down, gusts can push you sideways",
    ],
    "red": [
        "Stay indoors if you can",
        "Keep away from windows and power lines",
    ],
}

AIR = {
    "yellow": [
        "Sensitive people: keep outdoor exercise short",
    ],
    "orange": [
        "Avoid outdoor exercise",
        "Keep windows shut when the air is worst",
    ],
    "red": [
        "Stay indoors and keep windows shut",
        "Wear an N95 mask if you must go out",
    ],
}

BY_KIND = {
    "official": HEAT,
    "heatwave": HEAT,
    "personal_heat": HEAT,
    "heat_stress": HEAT,
    "warm_night": NIGHT,
    "hot_night": NIGHT,
    "cold_wave": COLD,
    "personal_cold": COLD,
    "storm": STORM,
    "heavy_rain": RAIN,
    "snow": SNOW,
    "wind": WIND,
    "air_quality": AIR,
}


def actions_for(kind: str, level: str, country_code: Optional[str] = None) -> List[str]:
    """The fixed steps for this kind of alert at this colour."""
    table = BY_KIND.get(kind, HEAT)
    steps = table.get(level) or table.get("yellow") or []
    number = emergency_number(country_code)
    return [s.replace("{emergency}", number) for s in steps]


def level_name(level: str) -> Dict[str, str]:
    name, meaning = LEVEL_NAMES.get(level, ("Green", "No warning"))
    return {"name": name, "meaning": meaning}


def guide(country_code: Optional[str] = None) -> Dict[str, object]:
    """Every colour with its meaning and steps, for the app's 'What the
    colours mean' page."""
    return {
        "levels": [
            {"level": lv, **level_name(lv),
             "heat": actions_for("heatwave", lv, country_code),
             "night": actions_for("warm_night", lv, country_code),
             "cold": actions_for("cold_wave", lv, country_code),
             "storm": actions_for("storm", lv, country_code),
             "rain": actions_for("heavy_rain", lv, country_code),
             "snow": actions_for("snow", lv, country_code),
             "wind": actions_for("wind", lv, country_code)}
            for lv in ("yellow", "orange", "red")
        ],
        "emergency_number": emergency_number(country_code),
    }
