"""
validate_registry.py — CI validation for the ZeroClaw tool registry.

Checks that every tool registered in tool_registry.yaml:
  * has an existing directory with manifest.yaml, executor.py, requirements.txt
  * has a manifest that loads and declares the required keys
  * exposes exactly one concrete BaseTool subclass whose validate() passes

Run:  python tools/validate_registry.py
Exits non-zero on any problem.
"""

from __future__ import annotations

import importlib.util
import inspect
import sys
from pathlib import Path

import yaml

# Ensure the checkmark/cross glyphs print on legacy Windows consoles.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    except (AttributeError, ValueError):
        pass

REPO_ROOT = Path(__file__).resolve().parents[1]
REQUIRED_FILES = ("manifest.yaml", "executor.py", "requirements.txt")
REQUIRED_MANIFEST_KEYS = ("name", "version", "description", "entrypoint", "class")


def _load_base_tool():
    sys.path.insert(0, str(REPO_ROOT / "tools"))
    from base import BaseTool  # noqa

    return BaseTool


def _load_class(executor_path: Path, class_name: str, base_tool):
    module_name = f"zeroclaw_tool_{executor_path.parent.name}"
    spec = importlib.util.spec_from_file_location(module_name, executor_path)
    module = importlib.util.module_from_spec(spec)
    # Register before exec so inspect.getfile() (used by BaseTool.manifest)
    # can resolve the module's __file__.
    sys.modules[module_name] = module
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    cls = getattr(module, class_name, None)
    if cls is None:
        raise AttributeError(f"class '{class_name}' not found in {executor_path}")
    if not (inspect.isclass(cls) and issubclass(cls, base_tool)):
        raise TypeError(f"'{class_name}' is not a BaseTool subclass")
    return cls


def main() -> int:
    problems: list[str] = []
    base_tool = _load_base_tool()

    registry_path = REPO_ROOT / "tool_registry.yaml"
    registry = yaml.safe_load(registry_path.read_text(encoding="utf-8")) or {}
    entries = registry.get("tools", [])
    if not entries:
        print("No tools registered.")
        return 0

    for entry in entries:
        tool_id = entry.get("id", "<unknown>")
        if entry.get("status") == "planned":
            print(f"• {tool_id}: planned — skipped")
            continue

        tool_dir = REPO_ROOT / entry["path"]
        if not tool_dir.is_dir():
            problems.append(f"{tool_id}: missing directory {entry['path']}")
            continue

        for fname in REQUIRED_FILES:
            if not (tool_dir / fname).exists():
                problems.append(f"{tool_id}: missing {fname}")

        manifest_path = tool_dir / "manifest.yaml"
        if not manifest_path.exists():
            continue
        manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8")) or {}
        for key in REQUIRED_MANIFEST_KEYS:
            if not manifest.get(key):
                problems.append(f"{tool_id}: manifest missing '{key}'")

        executor_path = tool_dir / manifest.get("entrypoint", "executor.py")
        try:
            cls = _load_class(executor_path, manifest["class"], base_tool)
            issues = cls().validate()
            problems.extend(f"{tool_id}: {p}" for p in issues)
        except Exception as e:  # import/instantiation failure
            problems.append(f"{tool_id}: {type(e).__name__}: {e}")
        else:
            print(f"✓ {tool_id}: OK")

    if problems:
        print("\nVALIDATION FAILED:")
        for p in problems:
            print(f"  ✗ {p}")
        return 1

    print("\nAll registered tools valid.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
