---
name: key-west-surf-report
description: Resilient coastal monitoring for Key West using NOAA Harbor/Sand Key sensors and NWS Marine forecasts.
---

# Key West Surf Report

## Instructions
Use this skill when Steve asks for the "Surf Report," "Beach Conditions," or "How's the water in Key West?" 

This skill implements a failover logic: if the primary Key West Harbor station is reporting suspect data, it automatically pivots to secondary offshore sensors (Sand Key/Peterson Key).

Implements multi-station failover: primary Key West Harbor → secondary Airport → Sand Key offshore.
The Google-backed sections (drive time, AQI, pollen) are silently skipped when no API key is set.

## Optimization
Schedule as a cron job at 7:00 AM ET (`0 7 * * *`) to pre-fetch the report and store it
so the morning's first message costs zero API round-trips and reduced session context.

## Usage

"execution": {
    "command": "/data/otto-openclaw/skills/py-manager/wrapper.sh",
    "args": [
      "/data/otto-openclaw/skills/key-west-surf-report/scripts/fetch_surf_report.py",
      "{{location}}" 
    ]
}

## Logic & Tone
- **Strategic Advice:** If the Flag Status is 🔴 RED, advise Steven to avoid the Atlantic side (Smathers Beach) and perhaps stick to the Gulf side or a pool.
- **Snorkel Alert:** If the Flag is 🟢 GREEN and Water Temp is >78°F, encourage a trip to the reef.
- **Small Craft Awareness:** If the report mentions a "Small Craft Advisory," explicitly mention that it's a "No-Go" for light boat activity.

## Contextual Note
Key West conditions are governed by the reef. Even if the 'Flag' is Green, always check the 'Wind' speed in the output to determine if the harbor will be choppy for paddleboarding.

