import sys
import os
import requests
from pathlib import Path
from dotenv import load_dotenv

# Windows consoles default to a legacy codepage (cp1252) that cannot encode the
# emoji in this report, so an unguarded run dies on UnicodeEncodeError before
# printing anything useful -- including under cron, where no terminal is present.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

_SCRIPT_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _SCRIPT_DIR.parents[2]

# Repo-root .env holds credentials shared across skills; a skill-local .env
# overrides it. Both paths are gitignored.
load_dotenv(dotenv_path=_REPO_ROOT / ".env")
load_dotenv(dotenv_path=_SCRIPT_DIR / ".env", override=True)
sys.path.insert(0, str(_SCRIPT_DIR.parents[1] / "common"))

import googlemaps
from otto_utils import get_fl511_incidents

TIDE_STATION = "8724580"  # Key West Harbor
NWS_URL = "https://api.weather.gov/stations/KEYW/observations/latest"
COOPS_URL = "https://api.tidesandcurrents.noaa.gov/api/prod/datagetter"
ALERTS_URL = "https://api.weather.gov/alerts/active"
NDBC_URL = "https://www.ndbc.noaa.gov/data/realtime2/{station}.txt"
MARINE_URL = "https://marine-api.open-meteo.com/v1/marine"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
HEADERS = {"User-Agent": "KeyWestSurfReport/1.5 (Contact: steven@devops.local)"}

# Key West coordinates for Google Environmental APIs
LAT = 24.5551
LNG = -81.7800

# Water-temp sources, nearest first. CO-OPS only accepts 7-digit station IDs --
# NDBC identifiers (KYWF1, SANF1) are rejected outright, so they need the NDBC
# feed instead. Both are NOAA; Open-Meteo below is the independent fallback.
COOPS_TEMP_STATIONS = [
    ("8724580", "Key West Harbor"),
    ("8723970", "Vaca Key"),
    ("8723214", "Virginia Key"),
]
NDBC_TEMP_STATIONS = [
    ("KYWF1", "Key West NDBC"),
    ("VCAF1", "Vaca Key NDBC"),
]

# An observation older than this is treated as missing rather than reported as
# current -- a stale reading looks identical to a fresh one once printed.
MAX_OBS_AGE_HOURS = 2

# Key West monthly mean water temp (F), last-resort fallback only.
SEASONAL_WATER_TEMP = {
    1: 69.0, 2: 70.0, 3: 73.5, 4: 77.5, 5: 82.0, 6: 85.5,
    7: 87.5, 8: 88.0, 9: 87.0, 10: 83.0, 11: 77.0, 12: 72.0,
}

# NWS severity -> flag colour. Anything unlisted falls back to yellow.
SEVERITY_FLAG = {"Extreme": "🔴", "Severe": "🔴", "Moderate": "🟠", "Minor": "🟡"}
SEVERITY_ORDER = ["🔴", "🟠", "🟡"]  # most severe first

COMPASS = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
           "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]


def _is_fresh(observed_utc):
    """True if an observation timestamp is recent enough to report as current."""
    from datetime import datetime, timezone
    age = datetime.now(timezone.utc) - observed_utc.replace(tzinfo=timezone.utc)
    return 0 <= age.total_seconds() <= MAX_OBS_AGE_HOURS * 3600


def _coops_water_temp():
    """Primary: NOAA CO-OPS. Requested in GMT so staleness math needs no tz guess."""
    from datetime import datetime
    for station, label in COOPS_TEMP_STATIONS:
        params = {
            "date": "latest",
            "station": station,
            "product": "water_temperature",
            "units": "english",
            "time_zone": "gmt",
            "format": "json"
        }
        try:
            res = requests.get(COOPS_URL, params=params, headers=HEADERS, timeout=5).json()
            row = res.get("data", [{}])[0]
            observed = datetime.strptime(row["t"], "%Y-%m-%d %H:%M")
            if _is_fresh(observed):
                return float(row["v"]), label
        except Exception:
            continue
    return None


def _ndbc_water_temp():
    """Secondary: NDBC buoy feed. Fixed-width text, timestamps already UTC."""
    from datetime import datetime
    for station, label in NDBC_TEMP_STATIONS:
        try:
            res = requests.get(NDBC_URL.format(station=station), headers=HEADERS, timeout=5)
            rows = [line for line in res.text.splitlines() if line.strip()]
            # Row 0 is the header (leading '#'), row 1 is units, row 2 is latest.
            fields = dict(zip(rows[0].lstrip("#").split(), rows[2].split()))
            celsius = fields.get("WTMP", "MM")
            if celsius == "MM":  # NDBC's missing-data marker
                continue
            observed = datetime(
                int(fields["YY"]), int(fields["MM"]), int(fields["DD"]),
                int(fields["hh"]), int(fields["mm"]),
            )
            if _is_fresh(observed):
                return float(celsius) * 9 / 5 + 32, label
        except Exception:
            continue
    return None


def _open_meteo_water_temp():
    """Tertiary: the only source here that isn't NOAA, so it survives a NOAA outage."""
    params = {
        "latitude": LAT,
        "longitude": LNG,
        "current": "sea_surface_temperature",
        "temperature_unit": "fahrenheit",
    }
    try:
        res = requests.get(MARINE_URL, params=params, headers=HEADERS, timeout=5).json()
        value = res.get("current", {}).get("sea_surface_temperature")
        if value is not None:
            return float(value), "Open-Meteo (model)"
    except Exception:
        pass
    return None


def get_water_temp():
    """Layered fallback: CO-OPS -> NDBC -> Open-Meteo -> seasonal average.

    Every live source is age-checked, so an outage degrades to the next source
    instead of silently reporting a reading from hours ago.
    """
    from datetime import datetime
    for source in (_coops_water_temp, _ndbc_water_temp, _open_meteo_water_temp):
        result = source()
        if result:
            return result
    month = datetime.now().month
    return SEASONAL_WATER_TEMP[month], "Inferred (Seasonal Avg)"


def get_tide_data():
    """Fetches high and low tides for today."""
    today = (
        __import__("datetime").datetime.now().strftime("%Y%m%d")
    )
    url = "https://api.tidesandcurrents.noaa.gov/api/prod/datagetter"
    params = {
        "begin_date": today,
        "range": "24",
        "station": TIDE_STATION,
        "product": "predictions",
        "datum": "MLLW",
        "time_zone": "lst_ldt",
        "interval": "hilo",
        "units": "english",
        "format": "json"
    }
    try:
        from datetime import datetime as _dt
        res = requests.get(url, params=params, headers=HEADERS, timeout=5).json()
        if "predictions" in res:
            tides = []
            for p in res["predictions"]:
                t_type = "High" if p["type"] == "H" else "Low"
                t_time = _dt.strptime(p["t"], "%Y-%m-%d %H:%M").strftime("%I:%M %p")
                tides.append(f"{t_type} at {t_time} ({p['v']} ft)")
            return " | ".join(tides)
    except Exception:
        pass
    return "Tide data unavailable"


# Multipliers to mph, keyed by the unit portion of a wmoUnit code. Codes carry an
# exponent suffix ("wmoUnit:km_h-1"), which is stripped before lookup.
_MPH_PER = {
    "km_h": 0.621371,
    "m_s": 2.236936,
    "kt": 1.150779,
    "mi_h": 1.0,
}


def _format_wind(measurement):
    """Converts an observation windSpeed measurement to a '## mph' string.

    Observations report a bare number plus a unitCode, unlike the forecast
    endpoint which hands back a ready-made string. main() parses this back out
    with isdigit(), so the 'mph' suffix has to stay.

    Returns None if the value is missing or the unit is one we can't convert --
    an unrecognized unit must not be silently relabeled as mph, since a
    plausible-looking wrong speed would skew the flag status unnoticed.
    """
    measurement = measurement or {}
    value = measurement.get("value")
    if value is None:
        return None
    unit = measurement.get("unitCode", "").split(":")[-1].split("-")[0]
    factor = _MPH_PER.get(unit)
    if factor is None:
        return None
    return f"{round(value * factor)} mph"


def get_nws_data():
    try:
        res = requests.get(NWS_URL, headers=HEADERS, timeout=5).json()
        props = res.get("properties")
        if props:
            wind = _format_wind(props.get("windSpeed"))
            outlook = props.get("textDescription")
            if wind and outlook:
                return wind, outlook
    except Exception:
        pass
    return "20 to 25 mph", "Cloudy w/ Chance of Showers"


def get_nws_alerts():
    """Active NWS advisories for the Key West point.

    Returns a list of (event, severity) -- empty means 'checked, nothing active'.
    Returns None when the check itself failed, which is a different thing and
    must not be rendered as 'all clear'.
    """
    try:
        res = requests.get(
            ALERTS_URL, params={"point": f"{LAT},{LNG}"}, headers=HEADERS, timeout=10
        ).json()
        if "features" not in res:
            return None
        return [
            (f["properties"]["event"], f["properties"].get("severity", "Unknown"))
            for f in res["features"]
            if f.get("properties", {}).get("event")
        ]
    except Exception:
        return None


def describe_advisories(alerts):
    if alerts is None:
        return "⚪ ADVISORIES: Unavailable (could not reach NWS)"
    if not alerts:
        return "🟢 ADVISORIES: None active"
    # Red sorts first in SEVERITY_ORDER, so the worst flag is the minimum.
    worst = min((SEVERITY_FLAG.get(sev, "🟡") for _, sev in alerts), key=SEVERITY_ORDER.index)
    listed = ", ".join(f"{event} ({sev})" for event, sev in alerts)
    return f"{worst} ADVISORIES: {listed}"


def describe_chop(max_wind):
    """Wind-derived sea state. Explicitly an estimate -- not an NWS product."""
    if max_wind > 20:
        return f"🟠 CHOP (est. from {max_wind} mph wind): Rough"
    if max_wind > 15:
        return f"🟡 CHOP (est. from {max_wind} mph wind): Moderate"
    return f"🟢 CHOP (est. from {max_wind} mph wind): Calm"


def get_wave_data():
    """Model-derived wave state -- there is no nearshore wave buoy at Key West.

    The three usable NDBC stations (SANF1/VCAF1/KYWF1) all report WVHT as 'MM',
    so this is forecast output, labelled as such.
    """
    params = {
        "latitude": LAT,
        "longitude": LNG,
        "current": "wave_height,wave_period,wave_direction",
        "length_unit": "imperial",
    }
    try:
        current = requests.get(MARINE_URL, params=params, headers=HEADERS, timeout=5).json().get("current", {})
        height, period = current.get("wave_height"), current.get("wave_period")
        if height is None:
            return None
        direction = current.get("wave_direction")
        line = f"🌊 WAVES: {height:.1f} ft"
        if period is not None:
            line += f" @ {period:.0f}s"
        if direction is not None:
            line += f" from {COMPASS[round(direction / 22.5) % 16]}"
        return line + " (model)"
    except Exception:
        return None


def get_uv_index():
    """Current UV plus today's peak -- the peak is what actually drives burn risk."""
    params = {
        "latitude": LAT,
        "longitude": LNG,
        "current": "uv_index",
        "daily": "uv_index_max",
        "timezone": "America/New_York",
        "forecast_days": 1,
    }
    try:
        res = requests.get(FORECAST_URL, params=params, headers=HEADERS, timeout=5).json()
        now = res.get("current", {}).get("uv_index")
        peak = (res.get("daily", {}).get("uv_index_max") or [None])[0]
        if now is None and peak is None:
            return None
        parts = []
        if now is not None:
            parts.append(f"{now:.0f} now ({_uv_category(now)})")
        if peak is not None:
            parts.append(f"peak {peak:.0f} today ({_uv_category(peak)})")
        return "☀️ UV INDEX: " + " | ".join(parts)
    except Exception:
        return None


def _uv_category(value):
    if value < 3:
        return "Low"
    if value < 6:
        return "Moderate"
    if value < 8:
        return "High"
    if value < 11:
        return "Very High"
    return "Extreme"


def get_google_directions():
    api_key = os.getenv("GOOGLE_PLACES_API_KEY")
    if not api_key:
        return None
    from datetime import datetime
    try:
        gmaps = googlemaps.Client(key=api_key)
        directions = gmaps.directions(
            "Stock Island, FL",
            "Florida Keys Aqueduct Authority, 1100 Kennedy Dr, Key West, FL 33040",
            mode="driving",
            departure_time=datetime.now(),
        )
        if directions:
            leg = directions[0]["legs"][0]
            duration = leg.get("duration_in_traffic", leg["duration"])["text"]
            return f"🚗 DRIVE TIME: {duration} via US-1 (Stock Island -> FKAA)"
    except Exception as e:
        return f"⚠️ Directions API Error: {e}"
    return None


def get_google_air_quality():
    api_key = os.getenv("GOOGLE_PLACES_API_KEY")
    if not api_key:
        return None
    url = "https://airquality.googleapis.com/v1/currentConditions:lookup"
    params = {"key": api_key}
    try:
        res = requests.post(url, params=params, headers=HEADERS, json={"location": {"latitude": LAT, "longitude": LNG}}, timeout=5).json()
        indexes = res.get("indexes", [])
        if indexes:
            # Prefer the dedicated 'aqi' index; fall back to the first available index
            idx = next((i for i in indexes if i.get("code") == "aqi"), indexes[0])
            return f"🍃 AIR QUALITY: {idx['aqi']} AQI ({idx['category']})"
    except Exception as e:
        return f"⚠️ AQI Error: {e}"
    return "🍃 AIR QUALITY: Unavailable right now"



def get_google_pollen():
    api_key = os.getenv("GOOGLE_PLACES_API_KEY")
    if not api_key:
        return None
    url = "https://pollen.googleapis.com/v1/forecast:lookup"
    params = {
        "key": api_key,
        "location.latitude": LAT,
        "location.longitude": LNG,
        "days": 1
    }
    try:
        res = requests.get(url, params=params, headers=HEADERS, timeout=5).json()
        if "dailyInfo" in res:
            active = [
                f"{p.get('displayName')} ({p.get('indexInfo', {}).get('value', 0)})"
                for p in res["dailyInfo"][0].get("pollenTypeInfo", [])
                if p.get("indexInfo", {}).get("value", 0) > 0
            ]
            if active:
                return "🤧 POLLEN: Active (" + ", ".join(active) + ")"
            return "🤧 POLLEN: Low/None today"
    except Exception as e:
        return f"⚠️ Pollen Error: {e}"
    return "🤧 POLLEN: Unavailable right now"


def main():
    temp, source = get_water_temp()
    tides = get_tide_data()
    wind, outlook = get_nws_data()
    alerts = get_nws_alerts()
    waves = get_wave_data()
    uv = get_uv_index()
    fl511 = get_fl511_incidents()
    google_traffic = get_google_directions()
    aqi = get_google_air_quality()
    pollen = get_google_pollen()

    numeric_wind = [int(s) for s in wind.split() if s.isdigit()]
    max_wind = max(numeric_wind) if numeric_wind else 0

    print("--- KEY WEST MORNING REPORT ---")
    if google_traffic:
        print(google_traffic)
    print(f"🚧 ROADS: {fl511}")
    if aqi:
        print(aqi)
    if pollen:
        print(pollen)
    if uv:
        print(uv)
    print(describe_advisories(alerts))
    print(describe_chop(max_wind))
    if waves:
        print(waves)
    print(f"🌊 TIDES: {tides}")
    print(f"🌡️ WATER TEMP: {temp:.1f}°F (Source: {source})")
    print(f"💨 WIND: {wind}")
    print(f"🌦️ OUTLOOK: {outlook}")


if __name__ == "__main__":
    main()
