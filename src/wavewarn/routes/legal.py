# src/wavewarn/routes/legal.py
"""Public pages the app stores need: a privacy policy and account deletion.

    GET /privacy          privacy policy (link it in Play Console and App Store)
    GET /delete-account   how to delete an account and data (Play requires a web link)

Set WAVEWARN_CONTACT_EMAIL to show a contact address on both pages.
Keep the text in step with the app's Privacy screen
(lib/presentation/privacy_screen/privacy_screen.dart).
"""
from __future__ import annotations

import html
import os

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

router = APIRouter(tags=["legal"])

UPDATED = "22 December 2026"

PRIVACY_SECTIONS = [
    ("What WaveWarn does", [
        "WaveWarn shows heatwave, cold-wave, heat-stress and air-quality forecasts "
        "and sends alerts for the places you choose. You can use it without an account.",
    ]),
    ("Kept on your phone", [
        "Your saved places, settings, profile (persona), plan checklist and alert history.",
        "Your last known position, used for Travel Alerts and Long Stay Alerts. "
        "Your exact position never leaves the phone.",
    ]),
    ("Sent to the WaveWarn server", [
        "The coordinates of places you look at, to fetch their forecast. For your "
        "current location in the background, coordinates are rounded to about 1 km first.",
        "If push alerts are on: a push token for this phone, your persona, your time "
        "zone and up to 10 saved places. The server forgets a phone that has not checked "
        "in for 60 days.",
        "Forecasts are logged with their place to measure how accurate they were. "
        "No name, email or account is stored with them.",
        "Server logs keep the request path and time for troubleshooting, and IP "
        "addresses only in memory for rate limiting.",
    ]),
    ("Watch over someone", [
        "If you add someone to watch over, the server keeps the first name or nickname "
        "you give, one place for them, rounded to about 1 km (to check their weather), their age group or heat "
        "limit if you set one, the check-in time, and the push tokens of your phone and "
        "theirs. No phone number, address or health details.",
        "Their daily answers (\"I'm okay\" or \"I need help\") are kept for 30 days so "
        "you can see the last week. Only phones holding the watch's secret key can see "
        "them.",
        "Only add someone who agrees to it. They can unlink their phone at any time, and "
        "you can delete the watch, which deletes everything about it at once.",
        "Check-ins help families notice trouble. They are not a medical alarm or an "
        "emergency service, and a push message can arrive late or not at all.",
    ]),
    ("Emergency and cool places", [
        "The emergency button calls your local emergency number from your own phone. "
        "\"Share my location\" sends your position only to the person you choose, "
        "using your own messaging app; it does not pass through the WaveWarn server.",
        "Cool places come from OpenStreetMap, looked up by the WaveWarn server with "
        "coordinates rounded to about 1 km.",
        "The heat map uses NASA satellite ground temperature, fetched by the WaveWarn "
        "server; the street map under it is loaded by your phone from OpenStreetMap.",
    ]),
    ("Other services", [
        "Weather and air quality: Open-Meteo, OpenWeather, WAQI, OpenAQ and official "
        "warning feeds, queried by the WaveWarn server with coordinates only.",
        "Place search and names: Open-Meteo geocoding and OpenStreetMap Nominatim, "
        "queried from the phone.",
        "Account: name, email and phone number are stored in Supabase, only if you sign up.",
        "Push alerts: Google Firebase Cloud Messaging delivers them.",
        "The server runs on Render. Each service has its own privacy policy.",
    ]),
    ("What WaveWarn does not do", [
        "No advertising, no selling or sharing of data for marketing, and no tracking "
        "across other apps or websites.",
        "Alerts are WaveWarn estimates from weather forecasts. They are not official "
        "warnings and not medical advice. Always follow your national weather service "
        "and local authorities.",
        "WaveWarn is not an emergency service. If someone is confused, faints, stops "
        "sweating or has very hot skin, call your local emergency number at once.",
    ]),
    ("Your choices", [
        "Turn off Push Notifications in Settings to remove this phone from the server.",
        "Delete a watch, or leave one you were added to, from the Watch over someone screen.",
        "Turn off Location Services or Background Location at any time.",
        "Delete Account in Settings removes your account and everything WaveWarn keeps "
        "on the phone. See /delete-account for details.",
        "Children: WaveWarn is a general-audience app and does not knowingly collect "
        "data from children under 13.",
    ]),
]

DELETE_SECTIONS = [
    ("Delete in the app", [
        "Open WaveWarn, go to Settings, then Account, then Delete Account, and confirm.",
        "This deletes your sign-in account, your profile (name, email, phone number), "
        "and on the phone your saved places, settings and alert history. Push "
        "registration for the phone is removed from the server at the same time.",
        "Watches you created are deleted with your account; delete them first from "
        "Watch over someone if you want your family to know.",
    ]),
    ("If you no longer have the app", [
        "Email the address below from the email you signed up with and ask for your "
        "account to be deleted. It is deleted within 30 days.",
    ]),
    ("What is kept", [
        "Forecast logs (place and forecast, no name or account) are kept to measure "
        "accuracy. Nothing in them links back to you.",
        "If you never made an account, there is nothing to delete on the server: turn "
        "off Push Notifications, then uninstall the app.",
    ]),
]


def _page(title: str, sections) -> str:
    contact = os.getenv("WAVEWARN_CONTACT_EMAIL", "").strip()
    body = []
    for heading, items in sections:
        lis = "".join(f"<li>{html.escape(i)}</li>" for i in items)
        body.append(f"<h2>{html.escape(heading)}</h2><ul>{lis}</ul>")
    if contact:
        e = html.escape(contact)
        body.append(f'<h2>Contact</h2><p><a href="mailto:{e}">{e}</a></p>')
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>WaveWarn: {html.escape(title)}</title>
<style>
:root {{ color-scheme: light dark; }}
body {{ font: 16px/1.55 system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
       max-width: 720px; margin: 0 auto; padding: 24px 16px 48px; }}
h1 {{ font-size: 1.6rem; margin-bottom: 4px; }}
h2 {{ font-size: 1.1rem; margin-top: 28px; }}
li {{ margin: 6px 0; }}
.muted {{ opacity: .7; font-size: .9rem; }}
</style></head><body>
<h1>WaveWarn: {html.escape(title)}</h1>
<p class="muted">Last updated {UPDATED}</p>
{''.join(body)}
</body></html>"""


@router.get("/privacy", response_class=HTMLResponse, include_in_schema=False)
def privacy() -> HTMLResponse:
    return HTMLResponse(_page("Privacy policy", PRIVACY_SECTIONS))


@router.get("/delete-account", response_class=HTMLResponse, include_in_schema=False)
def delete_account() -> HTMLResponse:
    return HTMLResponse(_page("Delete your account", DELETE_SECTIONS))
