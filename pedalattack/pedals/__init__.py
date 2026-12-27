"""Registry of known pedals: built-in profiles plus JSON profiles in ~/.config/llm-pedal-attack/pedals/."""
from __future__ import annotations

import json
from pathlib import Path

from ..pedal import Pedal, PedalError
from .nightsky import NIGHTSKY

USER_DIR = Path.home() / ".config" / "llm-pedal-attack" / "pedals"
DEFAULT_ID = NIGHTSKY.id

_REGISTRY: dict[str, Pedal] = {}
LOAD_ERRORS: list[str] = []


def register(pedal: Pedal) -> None:
    _REGISTRY[pedal.id] = pedal


def get(pedal_id: str | None) -> Pedal:
    return _REGISTRY.get(pedal_id or DEFAULT_ID, NIGHTSKY)


def available() -> list[Pedal]:
    return list(_REGISTRY.values())


def load_user_pedals(directory: Path = USER_DIR) -> list[str]:
    """Register every valid *.json profile in `directory`; returns messages for the ones that failed."""
    errors = []
    for path in sorted(p for p in directory.glob("*.json")):
        try:
            register(Pedal.from_dict(json.loads(path.read_text())))
        except (OSError, ValueError, PedalError) as exc:
            errors.append(f"{path.name}: {exc}")
    return errors


register(NIGHTSKY)
LOAD_ERRORS.extend(load_user_pedals())
