"""Remembers ports, knob positions and attack settings between runs."""
from __future__ import annotations

import json
from pathlib import Path

PATH = Path.home() / ".config" / "llm-pedal-attack" / "config.json"


def load(path: Path = PATH) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def save(data: dict, path: Path = PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2))
