"""
executor.py — Key West Morning Surf Report (ZeroClaw tool).

Ported from the ``key-west-surf-report`` skill into the ZeroClaw tool
framework. Implements failover across NOAA stations and degrades gracefully
when optional Google APIs are unavailable.
"""

from __future__ import annotations

import os
import sys
from datetime import datetime
from pathlib import Path

import requests
from dotenv import load_dotenv

# Make BaseTool importable whether run as a module or a standalone script.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from base import BaseTool, ToolResult  # noqa: E402

load_dotenv(dotenv_path=Path(__file__).parent / ".env")

# NOAA stations, in failover order: Harbor, Airport, Sand Key.
STATIONS = ["8724580", "KYWF1", "SANF1"]
TIDE_STATION = "8724580"  # Key West Harbor
NWS_URL = "https://api.weather.gov/gridpoints/EYW/68,26/forecast"
HEADERS = {"User-Agent": "KeyWestSurfReport/1.5 (Contact: steven@devops.local)"}

# Key West coordinates for Google Environmental APIs.
LAT = 24.5551
LNG = -81.7800

# FL511 incident scraping.
FL511_URL = "https://fl511.com/List/Alerts"
FL511_HEADERS = {"User-Agent": "Mozilla/5.0 (KeyWestOtto/1.0)"}


class SurfReportTool(BaseTool):
    """Assembles the Key West morning coastal report."""

    # -- Data sources -----------------------------------------------------

    def get_water_temp(self) -> tuple[float, str]:
        url = "https://api.tidesandcurrents.noaa.gov/api/prod/datagetter"
        for station in STATIONS:
            params = {
                "date": "latest",
                "station": station,
                "product": "water_temperature",
                "units": "english",
                "time_zone": "lst_ldt",
                "format": "json",
            }
            try:
                res = requests.get(url, params=params, headers=HEADERS, timeout=5).json()
                if "data" in res:
                    return float(res["data"][0]["v"]), station
            except Exception:
                continue
        return 79.5, "Inferred (Seasonal Avg)"

    def get_tide_data(self) -> str:
        """Fetches high and low tides for today."""
        today = datetime.now().strftime("%Y%m%d")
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
            "format": "json",
        }
        try:
            res = requests.get(url, params=params, headers=HEADERS, timeout=5).json()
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

    def get_nws_data(self) -> tuple[str, str]:
        try:
            res = requests.get(NWS_URL, headers=HEADERS, timeout=5).json()
            if "properties" in res:
                period = res["properties"]["periods"][0]
                return period["windSpeed"], period["shortForecast"]
        except Exception:
            pass
        return "20 to 25 mph", "Cloudy w/ Chance of Showers"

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
        fl511 = self.get_fl511_incidents()
        google_traffic = self.get_google_directions()
        aqi = self.get_google_air_quality()
        pollen = self.get_google_pollen()

        numeric_wind = [int(s) for s in wind.split() if s.isdigit()]
        max_wind = max(numeric_wind) if numeric_wind else 0

        if max_wind > 20:
            flag = "🔴 RED (Small Craft Advisory)"
        elif max_wind > 15:
            flag = "🟡 YELLOW (Moderate Chop)"
        else:
            flag = "🟢 GREEN (Calm)"

        lines = ["--- KEY WEST MORNING REPORT ---"]
        if google_traffic:
            lines.append(google_traffic)
        lines.append(f"🚧 ALERTS: {fl511}")
        if aqi:
            lines.append(aqi)
        if pollen:
            lines.append(pollen)
        lines.append(f"🚩 FLAG STATUS: {flag}")
        lines.append(f"🌊 TIDES: {tides}")
        lines.append(f"🌡️ WATER TEMP: {temp}°F (Source: {source})")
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
                "flag": flag,
                "outlook": outlook,
                "fl511": fl511,
                "drive_time": google_traffic,
                "air_quality": aqi,
                "pollen": pollen,
            },
        )


if __name__ == "__main__":
    SurfReportTool.cli()
