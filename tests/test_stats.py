"""Validate aggregate files and exercise the daily publisher with a local Git remote."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PUBLISHER = ROOT / "scripts" / "publish_stats.py"
spec = importlib.util.spec_from_file_location("publish_stats", PUBLISHER)
publisher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(publisher)


@pytest.mark.parametrize("path", sorted((ROOT / "stats").glob("*.json")), ids=lambda path: path.name)
def test_published_statistics(path):
    publisher.validate(path.read_text(encoding="utf-8"))


def snapshot():
    return {
        "date": "2026-12-25",
        "total": 9,
        "active_7d": 8,
        "active_30d": 9,
        "version": {"2026.12.0": 5, "other": 4},
        "channel": {},
        "platform": {},
        "arch": {},
        "os_id": {},
        "python": {},
        "features": {
            "total": 5,
            "adapters": {"knx": 5},
            "datapoints_bucket": {},
            "history_backend": {},
            "logic_graphs_bucket": {},
        },
    }


def test_validator_rejects_small_groups_and_installation_ids():
    stats = snapshot()
    assert publisher.validate(json.dumps(stats)) == "2026-12-25"
    stats["features"]["adapters"]["snmp"] = 1
    with pytest.raises(ValueError, match="adapters: group below minimum"):
        publisher.validate(json.dumps(stats))
    stats["id"] = "cea343f5-bff9-4b84-b9d5-497d5c1140da"
    with pytest.raises(ValueError, match="contains an installation ID"):
        publisher.validate(json.dumps(stats))


def test_publisher_validates_before_changing_files_or_pushing(tmp_path):
    remote = tmp_path / "origin.git"
    checkout = tmp_path / "checkout"
    checkout.mkdir()

    def git(*args):
        return subprocess.run(["git", *args], cwd=checkout, check=True, capture_output=True).stdout

    git("init", "--bare", str(remote))
    git("init", "-b", "main")
    git("config", "user.name", "Stats Test")
    git("config", "user.email", "stats@example.invalid")
    git("remote", "add", "origin", str(remote))
    scripts = checkout / "scripts"
    scripts.mkdir()
    (scripts / PUBLISHER.name).write_bytes(PUBLISHER.read_bytes())
    stats_dir = checkout / "stats"
    stats_dir.mkdir()
    latest = stats_dir / "latest.json"
    previous = snapshot()
    previous["date"] = "2026-12-24"
    latest.write_text(json.dumps(previous), encoding="utf-8")
    git("add", ".")
    git("commit", "-m", "Previous snapshot")
    git("push", "origin", "main")
    previous_head = git("rev-parse", "HEAD")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text('#!/bin/sh\ncat "$STATS_FIXTURE"\n', encoding="utf-8")
    docker.chmod(0o755)
    fixture = tmp_path / "producer.json"
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "STATS_FIXTURE": str(fixture)}
    command = [sys.executable, str(scripts / PUBLISHER.name)]

    stats = snapshot()
    stats["version"]["too-small"] = 1
    fixture.write_text(json.dumps(stats), encoding="utf-8")
    failed = subprocess.run(command, env=env, capture_output=True, text=True)
    assert failed.returncode == 1
    assert "group below minimum" in failed.stderr
    assert json.loads(latest.read_text(encoding="utf-8")) == previous
    assert not (stats_dir / "2026-12-25.json").exists()
    assert git("rev-parse", "HEAD") == previous_head
    assert git("--git-dir", str(remote), "rev-parse", "main") == previous_head

    stats = snapshot()
    fixture.write_text(json.dumps(stats), encoding="utf-8")
    subprocess.run(command, env=env, check=True, capture_output=True)
    assert json.loads(git("--git-dir", str(remote), "show", "main:stats/latest.json")) == stats
    assert json.loads(git("--git-dir", str(remote), "show", "main:stats/2026-12-25.json")) == stats

    published_head = git("--git-dir", str(remote), "rev-parse", "main")
    subprocess.run(command, env=env, check=True, capture_output=True)
    assert git("--git-dir", str(remote), "rev-parse", "main") == published_head
