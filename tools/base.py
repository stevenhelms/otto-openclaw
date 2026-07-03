"""
base.py — Abstract base class for ZeroClaw tools.

Every ZeroClaw tool lives in its own directory under ``tools/`` and ships
three files:

    tools/<tool_name>/
        manifest.yaml       # metadata, schedule, runtime + env requirements
        executor.py         # a subclass of BaseTool implementing run()
        requirements.txt    # pinned Python dependencies for this tool

The registry (``tool_registry.yaml``) discovers tools by their manifest.
An executor is expected to expose a single concrete subclass of ``BaseTool``.
"""

from __future__ import annotations

import inspect
import sys
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path

import yaml


@dataclass
class ToolResult:
    """Uniform return value for every tool run."""

    success: bool
    output: str = ""
    data: dict = field(default_factory=dict)
    error: str | None = None

    def __str__(self) -> str:  # pragma: no cover - convenience only
        if self.success:
            return self.output
        return f"[FAILED] {self.error or 'unknown error'}\n{self.output}".rstrip()


class BaseTool(ABC):
    """
    Abstract base class all ZeroClaw tools inherit from.

    Subclasses must implement :meth:`run`. The manifest is loaded lazily from
    the ``manifest.yaml`` that sits alongside the subclass's source file, so
    tools never have to hard-code their own metadata.
    """

    def __init__(self, config: dict | None = None) -> None:
        self.config = config or {}
        self._manifest: dict | None = None

    # -- Manifest ---------------------------------------------------------

    @property
    def tool_dir(self) -> Path:
        """Directory containing the concrete tool (where manifest.yaml lives)."""
        return Path(inspect.getfile(self.__class__)).resolve().parent

    @property
    def manifest(self) -> dict:
        if self._manifest is None:
            manifest_path = self.tool_dir / "manifest.yaml"
            if not manifest_path.exists():
                raise FileNotFoundError(f"Missing manifest: {manifest_path}")
            with open(manifest_path, "r", encoding="utf-8") as fh:
                self._manifest = yaml.safe_load(fh) or {}
        return self._manifest

    @property
    def name(self) -> str:
        return self.manifest.get("name", self.__class__.__name__)

    @property
    def version(self) -> str:
        return str(self.manifest.get("version", "0.0.0"))

    @property
    def description(self) -> str:
        return self.manifest.get("description", "")

    # -- Contract ---------------------------------------------------------

    @abstractmethod
    def run(self) -> ToolResult:
        """Execute the tool and return a :class:`ToolResult`."""
        raise NotImplementedError

    def validate(self) -> list[str]:
        """
        Lightweight self-check used by CI. Returns a list of problems
        (empty list == healthy). Subclasses may extend this.
        """
        problems: list[str] = []
        required = ("name", "version", "description", "entrypoint")
        for key in required:
            if not self.manifest.get(key):
                problems.append(f"manifest missing required key: {key}")
        return problems

    # -- CLI helper -------------------------------------------------------

    @classmethod
    def cli(cls) -> None:
        """Run the tool from the command line and print its output."""
        # Reports are emoji-heavy; force UTF-8 on legacy consoles (e.g. Windows cp1252).
        try:
            sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass
        result = cls().run()
        print(result)
        raise SystemExit(0 if result.success else 1)
