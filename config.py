"""Configuration persistence for AudioPilot routing rules.

Stores per-process-to-device mappings in a JSON file under %APPDATA%\audiopilot\routes.json.
Rules are keyed by process name (e.g. 'spotify.exe') so they survive app restarts with different PIDs.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


@dataclass
class RoutingRule:
    """A single routing rule: one process → one device."""
    process_name: str
    device_id: str
    device_name: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "RoutingRule":
        return cls(
            process_name=d["process_name"],
            device_id=d["device_id"],
            device_name=d["device_name"],
        )


CONFIG_VERSION = 1
# Windows-friendly config path
_CONFIG_DIR = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "audiopilot"
CONFIG_PATH = _CONFIG_DIR / "routes.json"


def ensure_config_dir() -> None:
    """Create the config directory if it doesn't exist."""
    _CONFIG_DIR.mkdir(parents=True, exist_ok=True)


def load_config() -> list[RoutingRule]:
    """Load routing rules from JSON.

    Returns an empty list if the file doesn't exist or is malformed.
    """
    if not CONFIG_PATH.exists():
        return []
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return [RoutingRule.from_dict(r) for r in data.get("rules", [])]
    except (json.JSONDecodeError, KeyError, TypeError):
        return []


def save_config(rules: list[RoutingRule]) -> None:
    """Save routing rules to JSON. Creates directories as needed."""
    ensure_config_dir()
    data = {
        "version": CONFIG_VERSION,
        "updated": datetime.now(timezone.utc).isoformat(),
        "rules": [r.to_dict() for r in rules],
    }
    # Write atomically: write to temp then rename
    tmp_path = CONFIG_PATH.with_suffix(".tmp")
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    tmp_path.replace(CONFIG_PATH)


def merge_config(rules: list[RoutingRule]) -> list[RoutingRule]:
    """Merge new rules into existing config (by process_name).

    Returns the full merged list. Caller should save via save_config().
    """
    existing = load_config()
    existing_map = {r.process_name: r for r in existing}
    for rule in rules:
        existing_map[rule.process_name] = rule
    result = sorted(existing_map.values(), key=lambda r: r.process_name)
    save_config(result)
    return result


def get_rule_for(process_name: str) -> RoutingRule | None:
    """Look up a saved rule by process name, if one exists."""
    rules = load_config()
    for r in rules:
        if r.process_name == process_name:
            return r
    return None
