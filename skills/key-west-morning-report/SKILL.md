---
name: key-west-morning-report
description: Resilient Key West morning conditions report — NOAA water temps and tides, NWS observations and active advisories, modelled wave/UV data, roads, and air quality.
---

# Key West Morning Report

## Instructions
Use this skill when Steve asks for the "Morning Report," "Beach Conditions," or
"How's the water in Key West?"

Despite the original name, Key West has no meaningful surf — this is a general
morning conditions report covering weather, ocean state, roads, and air quality.

Water temperature uses a layered fallback, and every live source is rejected if
its observation is more than two hours old:

1. NOAA CO-OPS — Key West Harbor → Vaca Key → Virginia Key
2. NDBC buoy feed — KYWF1 → VCAF1
3. Open-Meteo sea-surface temperature (the only non-NOAA source, so it survives
   a NOAA-wide outage)
4. Month-keyed seasonal average, clearly labelled as inferred

The Google-backed sections (drive time, AQI, pollen) are silently skipped when
no API key is set.

## Optimization
Schedule as a cron job at 7:00 AM ET (`0 7 * * *`) to pre-fetch the report and store it
so the morning's first message costs zero API round-trips and reduced session context.

## Usage

"execution": {
    "command": "/data/otto-openclaw/skills/py-manager/wrapper.sh",
    "args": [
      "/data/otto-openclaw/skills/key-west-morning-report/scripts/fetch_morning_report.py",
      "{{location}}"
    ]
}

## Logic & Tone
- **Advisories are authoritative.** The `ADVISORIES` line comes from the NWS
  active-alerts feed. If it names a Small Craft Advisory, say plainly that it's a
  "No-Go" for light boat activity. If it names a Rip Current Statement, flag it
  before recommending any swim.
- **`ADVISORIES: Unavailable` is not the same as `None active`.** It means the
  NWS check failed — say conditions could not be verified rather than implying
  all-clear.
- **`CHOP` is an estimate, not an advisory.** It is derived from wind speed only.
  Use it for paddleboarding and harbor comfort, never as a safety authority.
- **Strategic Advice:** With an active advisory or rough chop, suggest avoiding
  the Atlantic side (Smathers Beach) in favour of the Gulf side or a pool.
- **Snorkel Alert:** If there are no advisories and Water Temp is >78°F,
  encourage a trip to the reef.
- **Waves are modelled**, not observed — there is no nearshore wave buoy at Key
  West. Treat the figure as a forecast. Period matters as much as height: 2 ft at
  4s is wind chop, 2 ft at 12s is real swell.
- **UV peak drives burn risk**, not the current reading. Steve is outdoors often;
  call out a peak of 8+ explicitly.

## Contextual Note
Key West conditions are governed by the reef. Even with no advisories in effect,
check the `WIND` and `CHOP` lines to determine if the harbor will be choppy for
paddleboarding.
