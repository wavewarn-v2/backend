"""
Persona presets: who the user is changes when WaveWarn should warn them and
what it tells them to do.

A persona sets:
* heatwave_min_level - lowest IMD-style colour that triggers an alert
  (yellow for people at higher risk, orange for everyone else),
* heat_stress_min_score - hourly heat-stress score (0-100) that triggers an
  alert, judged only during the persona's exposure hours,
* exposure_hours - the hours of the day this person is usually exposed,
* aq_min_tier - the US EPA tier (used for every AQI scale, so it works with
  India NAQI too) from which air quality triggers an alert,
* warm_nights - whether nights that stay hot are worth an alert,
* advice - what to do at each colour.

These are general guidance presets, not medical advice. The numbers are
starting points to tune with users, following the same idea as
heat-health action plans (lower thresholds and earlier warnings for older
adults, outdoor workers and children).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Dict, List, Tuple

LEVEL_RANK = {"green": 0, "yellow": 1, "orange": 2, "red": 3}
AQ_TIER_RANK = {
    "good": 0,
    "moderate": 1,
    "unhealthy_for_sensitive": 2,
    "unhealthy": 3,
    "very_unhealthy": 4,
    "hazardous": 5,
}
HEAT_STRESS_TIERS: List[Tuple[int, str]] = [
    (80, "extreme"), (60, "high"), (40, "moderate"), (20, "caution"), (0, "safe"),
]


def heat_stress_tier(score: float) -> str:
    for floor, tier in HEAT_STRESS_TIERS:
        if score >= floor:
            return tier
    return "safe"


@dataclass(frozen=True)
class Persona:
    id: str
    label: str
    description: str
    heatwave_min_level: str
    heat_stress_min_score: int
    exposure_hours: Tuple[Tuple[int, int], ...]  # [start, end) in local hours
    exposure_label: str
    aq_min_tier: str
    warm_nights: bool
    advice: Dict[str, str] = field(default_factory=dict)

    def in_exposure(self, hour: int) -> bool:
        return any(a <= hour < b for a, b in self.exposure_hours)

    def to_dict(self) -> Dict:
        d = asdict(self)
        d["exposure_hours"] = [list(x) for x in self.exposure_hours]
        return d


_COMMON_RED = "Stay out of the sun from 11 AM to 4 PM. Drink water every 20-30 minutes even if not thirsty. Check on people living alone."

PERSONAS: Dict[str, Persona] = {
    p.id: p
    for p in [
        Persona(
            id="general",
            label="General",
            description="Healthy adult with a mix of indoor and outdoor time.",
            heatwave_min_level="orange",
            heat_stress_min_score=80,
            exposure_hours=((10, 18),),
            exposure_label="daytime",
            aq_min_tier="unhealthy",
            warm_nights=False,
            advice={
                "green": "No heatwave. Drink water through the day.",
                "yellow": "Hot spell. Carry water, wear light loose clothes and take breaks in shade.",
                "orange": "Heatwave. Avoid the sun from noon to 4 PM, drink plenty of water and keep rooms cool.",
                "red": "Severe heatwave. " + _COMMON_RED,
            },
        ),
        Persona(
            id="outdoor_worker",
            label="Outdoor worker",
            description="Construction, delivery, farm, street vending or other work outside.",
            heatwave_min_level="yellow",
            heat_stress_min_score=60,
            exposure_hours=((8, 18),),
            exposure_label="work hours",
            aq_min_tier="unhealthy",
            warm_nights=False,
            advice={
                "green": "Normal day. Keep water close and rest in shade during breaks.",
                "yellow": "Start early and do the heaviest work before 11 AM. Rest in shade 10 minutes every hour and drink a glass of water every 20 minutes.",
                "orange": "Move heavy work to early morning or evening. Rest in shade every 30-45 minutes, drink water and ORS, and stop if you feel dizzy or stop sweating.",
                "red": "Avoid hard work outside from 11 AM to 4 PM. Work in pairs, rest often in shade and drink ORS. Dizziness, confusion or no sweating is an emergency: call {emergency}.",
            },
        ),
        Persona(
            id="older_adult",
            label="Older adult (60+)",
            description="Aged 60 or more, or living with heart, lung, kidney or diabetes conditions.",
            heatwave_min_level="yellow",
            heat_stress_min_score=60,
            exposure_hours=((10, 20),),
            exposure_label="daytime and evening",
            aq_min_tier="unhealthy_for_sensitive",
            warm_nights=True,
            advice={
                "green": "Normal day. Drink water regularly, even if not thirsty.",
                "yellow": "Stay indoors in the hottest hours, drink water often and keep a cool, wet cloth handy. Ask your doctor if your medicines are affected by heat.",
                "orange": "Stay in the coolest room from noon to 5 PM, drink water every hour and ask someone to check on you twice a day.",
                "red": "Do not go out in the afternoon. Keep cool with fans, wet cloths and cool baths, and have someone check on you. Confusion, fainting or chest pain is an emergency: call {emergency}.",
            },
        ),
        Persona(
            id="student",
            label="Student or child",
            description="School or college hours, sports and the trip there and back. Parents can use this for children.",
            heatwave_min_level="yellow",
            heat_stress_min_score=60,
            exposure_hours=((7, 16),),
            exposure_label="school hours",
            aq_min_tier="unhealthy_for_sensitive",
            warm_nights=False,
            advice={
                "green": "Normal day. Carry a water bottle.",
                "yellow": "Carry water and a cap, and play sports in the morning or evening rather than at midday.",
                "orange": "No outdoor sports from 11 AM to 4 PM. Carry water, wear a cap and rest in shade on the way home.",
                "red": "Avoid outdoor activity and long walks in the afternoon. Drink water every break. Tell a teacher or parent if you feel dizzy or sick.",
            },
        ),
        Persona(
            id="commuter",
            label="Commuter",
            description="Office or indoor work, but travels by foot, two-wheeler or public transport.",
            heatwave_min_level="orange",
            heat_stress_min_score=60,
            exposure_hours=((8, 11), (17, 21)),
            exposure_label="commute times",
            aq_min_tier="unhealthy",
            warm_nights=False,
            advice={
                "green": "Normal day. Carry water for the journey.",
                "yellow": "Carry water and cover your head on the way. Avoid waiting in direct sun.",
                "orange": "Travel early or late if you can, carry water and cover your head. Avoid midday errands.",
                "red": "Avoid travel from noon to 5 PM. Carry water and ORS, and wait in shade or air-conditioned places.",
            },
        ),
        Persona(
            id="indoor",
            label="Mostly indoors",
            description="Works or stays at home most of the day.",
            heatwave_min_level="orange",
            heat_stress_min_score=80,
            exposure_hours=((11, 18),),
            exposure_label="afternoon",
            aq_min_tier="unhealthy",
            warm_nights=True,
            advice={
                "green": "Normal day. Drink water regularly.",
                "yellow": "Keep curtains closed in the afternoon and open windows at night when it is cooler.",
                "orange": "Keep rooms cool: close curtains by day, use fans and wet cloths, and drink water often. Hot rooms at night are a risk too.",
                "red": "Severe heatwave. Spend the afternoon in the coolest room, drink water often and sleep in the coolest place. Check on neighbours who live alone.",
            },
        ),
    ]
}

DEFAULT_PERSONA = "general"


def get_persona(persona_id: str | None) -> Persona:
    return PERSONAS.get((persona_id or "").strip().lower(), PERSONAS[DEFAULT_PERSONA])


# Ambulance / emergency numbers, worldwide. 112 works on any mobile phone in
# most of the world, so it is the fallback where a country is not listed.
EMERGENCY_NUMBERS = {
    "IN": "108 or 112", "PK": "1122 or 115", "BD": "999", "LK": "1990 or 110",
    "NP": "102", "AE": "998 or 999", "SA": "997 or 911", "QA": "999", "KW": "112",
    "OM": "9999", "BH": "999", "EG": "123", "MA": "15 or 112", "DZ": "14",
    "NG": "112", "KE": "999 or 112", "ZA": "10177 or 112", "GH": "112",
    "US": "911", "CA": "911", "MX": "911", "BR": "192", "AR": "107", "CL": "131",
    "CO": "123", "PE": "106", "GB": "999 or 112", "IE": "112 or 999",
    "FR": "15 or 112", "ES": "112", "IT": "118 or 112", "PT": "112", "DE": "112",
    "GR": "112 or 166", "TR": "112", "RU": "103 or 112", "CN": "120", "JP": "119",
    "KR": "119", "TW": "119", "HK": "999", "SG": "995", "MY": "999", "TH": "1669",
    "VN": "115", "PH": "911", "ID": "118 or 112", "AU": "000", "NZ": "111",
}


def emergency_number(country_code: str | None = None) -> str:
    return EMERGENCY_NUMBERS.get((country_code or "").strip().upper(), "112")


def advice_for(persona: Persona, level: str, country_code: str | None = None) -> str:
    """Advice text for a colour, with the right emergency number filled in."""
    text = persona.advice.get(level) or persona.advice.get("green", "")
    return text.replace("{emergency}", emergency_number(country_code))
