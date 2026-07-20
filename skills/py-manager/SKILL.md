# py-manager

**Version:** 1.0.3
**Category:** System & Execution
**Tags:** python, execution, wrapper, sandbox, landlock

## Overview
The `py-manager` skill acts as the universal execution router for Python-based tasks within the OpenClaw/ZeroClaw environment. It leverages a centralized virtual environment (`/data/otto-openclaw/.venv`) to execute scripts safely while remaining compliant with kernel-level Landlock sandbox restrictions.

By using this manager, agents do not need direct access to package managers or system-level Python binaries. 

## How It Works
When invoked, `py-manager` passes the target script and any associated arguments to `wrapper.sh`, which activates the centralized `.venv` and executes the script. This ensures all dependencies are resolved dynamically from the central pool without requiring per-script environment configurations.

## Parameters

*   **`script_path`** *(string, required)*: The absolute path to the `.py` script to be executed. 
    *   *Example:* `/data/otto-openclaw/skills/key-west-morning-report/scripts/fetch_morning_report.py`
*   **`args`** *(string, optional)*: A space-separated list of arguments to pass directly to the target script during execution. Default is an empty string.

## Usage Guidelines for Agents

1.  **Absolute Paths Only:** Always provide the full absolute path to the target script. Relative paths will fail sandbox resolution.
2.  **Arguments Formatting:** If the target script requires flags (e.g., `--verbose` or `-t 24`), string them together in the `args` parameter exactly as they would appear in a standard shell environment.
3.  **Environment Isolation:** Assume that the script will execute with the dependencies installed in the central `.venv`. Do not attempt to run `pip` or other python commands prior to invoking this skill.

## Example Invocation

To retrieve the daily coastal conditions using the morning report script, the tool call should be formatted as follows:

```json
{
  "tool": "py-manager",
  "parameters": {
    "script_path": "/data/otto-openclaw/skills/key-west-morning-report/scripts/fetch_morning_report.py",
    "args": "--location 'Key West'"
  }
}
