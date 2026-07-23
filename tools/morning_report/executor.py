"""
executor.py — Key West Morning Report (ZeroClaw tool).

Ported from the ``key-west-morning-report`` skill into the ZeroClaw tool
framework. Implements layered failover for water temperature, reports NWS
advisories rather than inferring them, and degrades gracefully when optional
Google APIs are unavailable.

Key West has no meaningful surf, so wave data here is model output, not an
observation -- there is no nearshore wave buoy to read.
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import requests
from dotenv import load_dotenv

# Make BaseTool importable whether run as a module or a standalone script.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from base import BaseTool, ToolResult  # noqa: E402

_TOOL_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _TOOL_DIR.parents[1]

# Repo-root .env holds credentials shared across tools; a tool-local .env
# overrides it. Only the tool-local path exists inside the container image.
load_dotenv(dotenv_path=_REPO_ROOT / ".env")
load_dotenv(dotenv_path=_TOOL_DIR / ".env", override=True)

TIDE_STATION = "8724580"  # Key West Harbor
NWS_URL = "https://api.weather.gov/stations/KEYW/observations/latest"
COOPS_URL = "https://api.tidesandcurrents.noaa.gov/api/prod/datagetter"
ALERTS_URL = "https://api.weather.gov/alerts/active"
NDBC_URL = "https://www.ndbc.noaa.gov/data/realtime2/{station}.txt"
MARINE_URL = "https://marine-api.open-meteo.com/v1/marine"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
HEADERS = {"User-Agent": "KeyWestMorningReport/2.0 (Contact: steven@devops.local)"}

# Key West coordinates for Google Environmental APIs.
LAT = 24.5551
LNG = -81.7800

# FL511 incident scraping.
FL511_URL = "https://fl511.com/List/Alerts"
FL511_HEADERS = {"User-Agent": "Mozilla/5.0 (KeyWestOtto/1.0)"}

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

# Wind unit multipliers to mph, keyed by the unit portion of a wmoUnit code.
# Codes carry an exponent suffix ("wmoUnit:km_h-1"), stripped before lookup.
MPH_PER = {"km_h": 0.621371, "m_s": 2.236936, "kt": 1.150779, "mi_h": 1.0}

# NWS severity -> flag colour. Anything unlisted falls back to yellow.
SEVERITY_FLAG = {"Extreme": "🔴", "Severe": "🔴", "Moderate": "🟠", "Minor": "🟡"}
SEVERITY_ORDER = ["🔴", "🟠", "🟡"]  # most severe first

COMPASS = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
           "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]


class MorningReportTool(BaseTool):
    """Assembles the Key West morning coastal report."""

    # -- Water temperature ------------------------------------------------

    @staticmethod
    def _is_fresh(observed_utc: datetime) -> bool:
        """True if an observation timestamp is recent enough to report as current."""
        age = datetime.now(timezone.utc) - observed_utc.replace(tzinfo=timezone.utc)
        return 0 <= age.total_seconds() <= MAX_OBS_AGE_HOURS * 3600

    def _coops_water_temp(self) -> tuple[float, str] | None:
        """Primary: NOAA CO-OPS. Requested in GMT so staleness needs no tz guess."""
        for station, label in COOPS_TEMP_STATIONS:
            params = {
                "date": "latest",
                "station": station,
                "product": "water_temperature",
                "units": "english",
                "time_zone": "gmt",
                "format": "json",
            }
            try:
                res = requests.get(COOPS_URL, params=params, headers=HEADERS, timeout=5).json()
                row = res.get("data", [{}])[0]
                observed = datetime.strptime(row["t"], "%Y-%m-%d %H:%M")
                if self._is_fresh(observed):
                    return float(row["v"]), label
            except Exception:
                continue
        return None

    def _ndbc_water_temp(self) -> tuple[float, str] | None:
        """Secondary: NDBC buoy feed. Fixed-width text, timestamps already UTC."""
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
                if self._is_fresh(observed):
                    return float(celsius) * 9 / 5 + 32, label
            except Exception:
                continue
        return None

    def _open_meteo_water_temp(self) -> tuple[float, str] | None:
        """Tertiary: the only source here that isn't NOAA, so it survives an outage."""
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

    def get_water_temp(self) -> tuple[float, str]:
        """Layered fallback: CO-OPS -> NDBC -> Open-Meteo -> seasonal average.

        Every live source is age-checked, so an outage degrades to the next
        source instead of silently reporting a reading from hours ago.
        """
        for source in (self._coops_water_temp, self._ndbc_water_temp, self._open_meteo_water_temp):
            result = source()
            if result:
                return result
        return SEASONAL_WATER_TEMP[datetime.now().month], "Inferred (Seasonal Avg)"

    # -- Tides / wind -----------------------------------------------------

    def get_tide_data(self) -> str:
        """Fetches high and low tides for today."""
        today = datetime.now().strftime("%Y%m%d")
        params = {
            "begin_date": today,
            "range": "24",
            "station": TIDE_STATION,
            "product": "predictions",
            "datum": "MLLW",
            "time_zone": "lst_ldt",
            "interval": "hilo",
            "units": "english",
            "format": "json",
        }
        try:
            res = requests.get(COOPS_URL, params=params, headers=HEADERS, timeout=5).json()
            if "predictions" in res:
                tides = []
                for p in res["predictions"]:
                    t_type = "High" if p["type"] == "H" else "Low"
                    t_time = datetime.strptime(p["t"], "%Y-%m-%d %H:%M").strftime("%I:%M %p")
                    tides.append(f"{t_type} at {t_time} ({p['v']} ft)")
                return " | ".join(tides)
        except Exception:
            pass
        return "Tide data unavailable"

    @staticmethod
    def _format_wind(measurement: dict | None) -> str | None:
        """Converts an observation windSpeed measurement to a '## mph' string.

        Observations report a bare number plus a unitCode, unlike the forecast
        endpoint which hands back a ready-made string. run() parses this back
        out with isdigit(), so the 'mph' suffix has to stay.

        Returns None if the value is missing or the unit is one we can't
        convert -- an unrecognized unit must not be silently relabeled as mph,
        since a plausible-looking wrong speed would skew the report unnoticed.
        """
        measurement = measurement or {}
        value = measurement.get("value")
        if value is None:
            return None
        unit = measurement.get("unitCode", "").split(":")[-1].split("-")[0]
        factor = MPH_PER.get(unit)
        if factor is None:
            return None
        return f"{round(value * factor)} mph"

    def get_nws_data(self) -> tuple[str, str]:
        try:
            res = requests.get(NWS_URL, headers=HEADERS, timeout=5).json()
            props = res.get("properties")
            if props:
                wind = self._format_wind(props.get("windSpeed"))
                outlook = props.get("textDescription")
                if wind and outlook:
                    return wind, outlook
        except Exception:
            pass
        return "20 to 25 mph", "Cloudy w/ Chance of Showers"

    # -- Advisories / waves / UV ------------------------------------------

    def get_nws_alerts(self) -> list[tuple[str, str]] | None:
        """Active NWS advisories for the Key West point.

        Returns a list of (event, severity) -- empty means 'checked, nothing
        active'. Returns None when the check itself failed, which is a
        different thing and must not be rendered as 'all clear'.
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

    @staticmethod
    def describe_advisories(alerts: list[tuple[str, str]] | None) -> str:
        if alerts is None:
            return "⚪ ADVISORIES: Unavailable (could not reach NWS)"
        if not alerts:
            return "🟢 ADVISORIES: None active"
        # Red sorts first in SEVERITY_ORDER, so the worst flag is the minimum.
        worst = min((SEVERITY_FLAG.get(sev, "🟡") for _, sev in alerts), key=SEVERITY_ORDER.index)
        listed = ", ".join(f"{event} ({sev})" for event, sev in alerts)
        return f"{worst} ADVISORIES: {listed}"

    @staticmethod
    def describe_chop(max_wind: int) -> str:
        """Wind-derived sea state. Explicitly an estimate -- not an NWS product."""
        if max_wind > 20:
            return f"🟠 CHOP (est. from {max_wind} mph wind): Rough"
        if max_wind > 15:
            return f"🟡 CHOP (est. from {max_wind} mph wind): Moderate"
        return f"🟢 CHOP (est. from {max_wind} mph wind): Calm"

    def get_wave_data(self) -> str | None:
        """Model-derived wave state -- there is no nearshore wave buoy at Key West.

        The usable NDBC stations (SANF1/VCAF1/KYWF1) all report WVHT as 'MM',
        so this is forecast output, labelled as such.
        """
        params = {
            "latitude": LAT,
            "longitude": LNG,
            "current": "wave_height,wave_period,wave_direction",
            "length_unit": "imperial",
        }
        try:
            current = requests.get(
                MARINE_URL, params=params, headers=HEADERS, timeout=5
            ).json().get("current", {})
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

    @staticmethod
    def _uv_category(value: float) -> str:
        if value < 3:
            return "Low"
        if value < 6:
            return "Moderate"
        if value < 8:
            return "High"
        if value < 11:
            return "Very High"
        return "Extreme"

    def get_uv_index(self) -> str | None:
        """Current UV plus today's peak -- the peak is what drives burn risk."""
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
                parts.append(f"{now:.0f} now ({self._uv_category(now)})")
            if peak is not None:
                parts.append(f"peak {peak:.0f} today ({self._uv_category(peak)})")
            return "☀️ UV INDEX: " + " | ".join(parts)
        except Exception:
            return None

    # -- Roads / Google ---------------------------------------------------

    def get_fl511_incidents(self) -> str:
        """Scrapes FL511 for active Monroe County / US-1 / Key West incidents."""
        from bs4 import BeautifulSoup

        try:
            res = requests.get(FL511_URL, headers=FL511_HEADERS, timeout=10)
            soup = BeautifulSoup(res.text, "html.parser")
            alerts = soup.find_all(
                string=lambda t: t and ("Monroe" in t or "Key West" in t or "US-1" in t)
            )
            if alerts:
                unique = list(set(a.strip() for a in alerts[:2]))
                return " | ".join(unique)
            return "✅ No major incidents reported on US-1."
        except Exception:
            return "⚠️ FL511 Scraper Offline"

    def get_google_directions(self) -> str | None:
        api_key = os.getenv("GOOGLE_PLACES_API_KEY")
        if not api_key:
            return None
        try:
            import googlemaps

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

    def get_google_air_quality(self) -> str | None:
        api_key = os.getenv("GOOGLE_PLACES_API_KEY")
        if not api_key:
            return None
        url = "https://airquality.googleapis.com/v1/currentConditions:lookup"
        params = {"key": api_key}
        try:
            res = requests.post(
                url,
                params=params,
                headers=HEADERS,
                json={"location": {"latitude": LAT, "longitude": LNG}},
                timeout=5,
            ).json()
            indexes = res.get("indexes", [])
            if indexes:
                # Prefer the dedicated 'aqi' index; fall back to the first available.
                idx = next((i for i in indexes if i.get("code") == "aqi"), indexes[0])
                return f"🍃 AIR QUALITY: {idx['aqi']} AQI ({idx['category']})"
        except Exception as e:
            return f"⚠️ AQI Error: {e}"
        return "🍃 AIR QUALITY: Unavailable right now"

    def get_google_pollen(self) -> str | None:
        api_key = os.getenv("GOOGLE_PLACES_API_KEY")
        if not api_key:
            return None
        url = "https://pollen.googleapis.com/v1/forecast:lookup"
        params = {
            "key": api_key,
            "location.latitude": LAT,
            "location.longitude": LNG,
            "days": 1,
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

    # -- Contract ---------------------------------------------------------

    def run(self) -> ToolResult:
        temp, source = self.get_water_temp()
        tides = self.get_tide_data()
        wind, outlook = self.get_nws_data()
        alerts = self.get_nws_alerts()
        waves = self.get_wave_data()
        uv = self.get_uv_index()
        fl511 = self.get_fl511_incidents()
        google_traffic = self.get_google_directions()
        aqi = self.get_google_air_quality()
        pollen = self.get_google_pollen()

        numeric_wind = [int(s) for s in wind.split() if s.isdigit()]
        max_wind = max(numeric_wind) if numeric_wind else 0

        advisories = self.describe_advisories(alerts)
        chop = self.describe_chop(max_wind)

        lines = ["--- KEY WEST MORNING REPORT ---"]
        if google_traffic:
            lines.append(google_traffic)
        lines.append(f"🚧 ROADS: {fl511}")
        if aqi:
            lines.append(aqi)
        if pollen:
            lines.append(pollen)
        if uv:
            lines.append(uv)
        lines.append(advisories)
        lines.append(chop)
        if waves:
            lines.append(waves)
        lines.append(f"🌊 TIDES: {tides}")
        lines.append(f"🌡️ WATER TEMP: {temp:.1f}°F (Source: {source})")
        lines.append(f"💨 WIND: {wind}")
        lines.append(f"🌦️ OUTLOOK: {outlook}")

        return ToolResult(
            success=True,
            output="\n".join(lines),
            data={
                "water_temp_f": temp,
                "water_temp_source": source,
                "tides": tides,
                "wind": wind,
                "max_wind_mph": max_wind,
                # None = advisory check failed; [] = checked and clear.
                "advisories": None if alerts is None else [
                    {"event": e, "severity": s} for e, s in alerts
                ],
                "advisory_line": advisories,
                "chop": chop,
                "waves": waves,
                "uv": uv,
                "outlook": outlook,
                "fl511": fl511,
                "drive_time": google_traffic,
                "air_quality": aqi,
                "pollen": pollen,
            },
        )


if __name__ == "__main__":
    MorningReportTool.cli()
