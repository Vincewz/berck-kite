"""
Fast GitHub Actions gate for YOLO inference.
Checks daylight locally before calling Open-Meteo or installing YOLO.
"""
import json
import os
import sys

import requests
from astral import Observer
from astral.sun import sunrise, sunset

from kite_conditions import (
    BERCK_LAT, BERCK_LON, PARIS_TZ, current_conditions, daylight_reason,
    is_daylight_window, is_festival, now_paris,
)


def set_output(key, value):
    github_output = os.environ.get("GITHUB_OUTPUT")
    if github_output:
        with open(github_output, "a", encoding="utf-8") as handle:
            handle.write(f"{key}={value}\n")
    if key != "weather_snapshot":
        print(f"  output: {key}={value}")


def skip_detection(reason):
    print(f"Conditions KO : {reason}")
    set_output("conditions_ok", "false")
    set_output("reason", reason)
    sys.exit(0)


now = now_paris()
print(f"Verification conditions ({now.isoformat()} Paris)...")
if is_festival(now):
    skip_detection("festival de cerfs-volants")

berck = Observer(latitude=BERCK_LAT, longitude=BERCK_LON)
dawn = sunrise(berck, date=now.date(), tzinfo=PARIS_TZ)
dusk = sunset(berck, date=now.date(), tzinfo=PARIS_TZ)
if not is_daylight_window(now, dawn, dusk):
    skip_detection(daylight_reason(dawn, dusk) + " ; Open-Meteo non sollicité")

try:
    conditions = current_conditions(now)
except requests.exceptions.RequestException:
    print("::error::Sources météo indisponibles : conditions inconnues, pas un succès sans détection.")
    set_output("conditions_ok", "false")
    set_output("reason", "API meteo indisponible")
    sys.exit(1)

print(
    f"  Vent : {conditions['wind_kt']:.1f}kt  "
    f"Dir : {conditions['wind_dir']}deg  "
    f"Temp : {conditions['temp_c']}C  "
    f"Pluie : {conditions['rain_mm']}mm"
)
print(
    f"  Lumiere : {conditions['sunrise'].strftime('%H:%M')}"
    f"-{conditions['sunset'].strftime('%H:%M')} +30min"
)

if not conditions["ok"]:
    skip_detection(conditions["reason"])

print("Conditions OK - lancement YOLO")
set_output("conditions_ok", "true")
set_output("reason", "ok")
set_output("weather_snapshot", json.dumps({
    "checked_at": now.isoformat(),
    "payload": conditions["payload"],
}, separators=(",", ":")))
