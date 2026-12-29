"""The channel manifests on main follow the rules of openbridgeserver#1639."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

spec = importlib.util.spec_from_file_location("rollback", ROOT / "scripts" / "rollback.py")
rollback = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rollback)


def test_there_is_exactly_one_file_per_channel():
    assert sorted(path.stem for path in (ROOT / "channels").glob("*.json")) == sorted(rollback.CHANNEL_KIND)


@pytest.mark.parametrize("channel", sorted(rollback.CHANNEL_KIND))
def test_each_channel_holds_only_its_kind_of_build(channel):
    manifest = json.loads((ROOT / "channels" / f"{channel}.json").read_text(encoding="utf-8"))

    assert set(manifest) == set(rollback.FIELDS)
    if rollback.is_empty(manifest):
        assert manifest["channel"] == channel
        return
    # Between the docker and the lxc write of a build the file is half written; that is allowed here.
    rollback.check(manifest, channel)
