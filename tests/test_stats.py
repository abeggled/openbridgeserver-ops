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


def git(checkout, *args):
    return subprocess.run(["git", *args], cwd=checkout, check=True, capture_output=True).stdout


def set_git_identity(checkout):
    git(checkout, "config", "user.name", "Stats Test")
    git(checkout, "config", "user.email", "stats@example.invalid")


@pytest.fixture
def stats_repo(tmp_path):
    remote = tmp_path / "origin.git"
    git(tmp_path, "init", "--bare", "-b", "main", str(remote))
    checkout = tmp_path / "checkout"
    git(tmp_path, "clone", str(remote), str(checkout))
    set_git_identity(checkout)

    scripts = checkout / "scripts"
    scripts.mkdir()
    (scripts / PUBLISHER.name).write_bytes(PUBLISHER.read_bytes())
    stats_dir = checkout / "stats"
    stats_dir.mkdir()
    previous = snapshot() | {"date": "2026-12-24"}
    (stats_dir / "latest.json").write_text(json.dumps(previous), encoding="utf-8")
    git(checkout, "add", ".")
    git(checkout, "commit", "-m", "Previous snapshot")
    git(checkout, "push", "origin", "main")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text('#!/bin/sh\ncat "$STATS_FIXTURE"\n', encoding="utf-8")
    docker.chmod(0o755)
    fixture = tmp_path / "producer.json"
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "STATS_FIXTURE": str(fixture)}

    def run(stats):
        fixture.write_text(json.dumps(stats), encoding="utf-8")
        return subprocess.run(
            [sys.executable, str(scripts / PUBLISHER.name)], env=env, capture_output=True, text=True
        )

    return remote, checkout, run


def test_publisher_validates_before_changing_files_or_pushing(stats_repo):
    remote, checkout, run = stats_repo
    latest = checkout / "stats" / "latest.json"
    previous = latest.read_text(encoding="utf-8")
    previous_head = git(checkout, "rev-parse", "HEAD")

    stats = snapshot()
    stats["version"]["too-small"] = 1
    failed = run(stats)
    assert failed.returncode == 1
    assert "group below minimum" in failed.stderr
    assert latest.read_text(encoding="utf-8") == previous
    assert not (checkout / "stats" / "2026-12-25.json").exists()
    assert git(checkout, "rev-parse", "HEAD") == previous_head
    assert git(remote, "rev-parse", "main") == previous_head

    stats = snapshot()
    published = run(stats)
    assert published.returncode == 0, published.stderr
    assert json.loads(git(remote, "show", "main:stats/latest.json")) == stats
    assert json.loads(git(remote, "show", "main:stats/2026-12-25.json")) == stats

    published_head = git(remote, "rev-parse", "main")
    repeated = run(stats)
    assert repeated.returncode == 0, repeated.stderr
    assert git(remote, "rev-parse", "main") == published_head
    assert git(checkout, "rev-parse", "HEAD") == previous_head


@pytest.mark.parametrize("canary_update", [False, True])
def test_failed_stats_push_is_retried(stats_repo, tmp_path, canary_update):
    remote, checkout, run = stats_repo
    previous_head = git(remote, "rev-parse", "main")
    worktrees = git(checkout, "worktree", "list", "--porcelain")

    hook = remote / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)
    assert run(snapshot()).returncode != 0
    assert git(remote, "rev-parse", "main") == previous_head
    assert git(checkout, "rev-parse", "HEAD") == previous_head
    assert git(checkout, "worktree", "list", "--porcelain") == worktrees
    hook.unlink()

    if canary_update:
        canary = tmp_path / "canary"
        git(tmp_path, "clone", str(remote), str(canary))
        set_git_identity(canary)
        (canary / "canary-marker").write_text("new release", encoding="utf-8")
        git(canary, "add", "canary-marker")
        git(canary, "commit", "-m", "Canary update")
        git(canary, "push", "origin", "main")

    retry = run(snapshot())
    assert retry.returncode == 0, retry.stderr
    assert json.loads(git(remote, "show", "main:stats/latest.json")) == snapshot()
    assert json.loads(git(remote, "show", "main:stats/2026-12-25.json")) == snapshot()
    if canary_update:
        assert git(remote, "show", "main:canary-marker") == b"new release"
