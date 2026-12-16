"""The published usage statistics are aggregates: no IDs, no small groups."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

STATS_DIR = Path(__file__).resolve().parents[1] / "stats"
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)
MIN_GROUP = 5


def problems(text: str) -> list[str]:
    stats = json.loads(text)
    found = ["contains an installation ID"] if UUID.search(text) else []
    groups = {**stats, **stats["features"]}
    for name, counts in groups.items():
        if name != "features" and isinstance(counts, dict):
            found += [f"{name}: {value} has only {n}" for value, n in counts.items() if n < MIN_GROUP and value != "other"]
    return found


@pytest.mark.parametrize("path", sorted(STATS_DIR.glob("*.json")), ids=lambda path: path.name)
def test_published_statistics(path):
    assert problems(path.read_text(encoding="utf-8")) == []


def test_the_check_notices_both():
    stats = {"total": 9, "version": {"2026.12.0": 5, "other": 4}, "features": {"total": 1, "adapters": {"knx": 5}}}
    assert problems(json.dumps(stats)) == []
    stats["features"]["adapters"]["snmp"] = 1
    stats["id"] = "cea343f5-bff9-4b84-b9d5-497d5c1140da"
    assert problems(json.dumps(stats)) == ["contains an installation ID", "adapters: snmp has only 1"]
