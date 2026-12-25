"""Collect, validate and publish the daily OBS telemetry aggregates."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

REPO_DIR = Path(__file__).resolve().parents[1]
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)
MIN_GROUP = 5
BASIC_GROUPS = ("version", "channel", "platform", "arch", "os_id", "python")
FEATURE_GROUPS = ("adapters", "datapoints_bucket", "history_backend", "logic_graphs_bucket")
BASIC_TOTALS = ("total", "active_7d", "active_30d")


def validate(text: str) -> str:
    """Return the canonical snapshot date, or reject the export before it can be published."""
    stats = json.loads(text)
    if UUID.search(json.dumps(stats)):
        raise ValueError("contains an installation ID")
    if not isinstance(stats, dict) or stats.keys() != {"date", "features", *BASIC_TOTALS, *BASIC_GROUPS}:
        raise ValueError("unexpected statistics fields")
    features = stats["features"]
    if not isinstance(features, dict) or features.keys() != {"total", *FEATURE_GROUPS}:
        raise ValueError("unexpected feature fields")

    day = stats["date"]
    if not isinstance(day, str) or date.fromisoformat(day).isoformat() != day:
        raise ValueError("expected a YYYY-MM-DD date")
    for total in (*(stats[name] for name in BASIC_TOTALS), features["total"]):
        if type(total) is not int or total < 0:
            raise ValueError("invalid statistics total")
    for snapshot, groups in ((stats, BASIC_GROUPS), (features, FEATURE_GROUPS)):
        for name in groups:
            counts = snapshot[name]
            if not isinstance(counts, dict):
                raise ValueError(f"{name}: expected grouped counts")
            for label, count in counts.items():
                if type(count) is not int or count < 0:
                    raise ValueError(f"{name}: invalid group count")
                if label != "other" and count < MIN_GROUP:
                    raise ValueError(f"{name}: group below minimum size of {MIN_GROUP}")
    return day


def git(*args: str, cwd: Path = REPO_DIR, capture_output: bool = False) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=capture_output)


def publish(snapshot: bytes, day: str) -> None:
    git("fetch", "origin", "refs/heads/main:refs/remotes/origin/main")
    with TemporaryDirectory(prefix="obs-stats-") as tmp:
        checkout = Path(tmp) / "publish"
        git("worktree", "add", "--detach", str(checkout), "refs/remotes/origin/main")
        try:
            paths = ["stats/latest.json", f"stats/{day}.json"]
            for path in paths:
                (checkout / path).write_bytes(snapshot)
            git("add", "--", *paths, cwd=checkout)
            if not git("diff", "--cached", "--name-only", "--", *paths, cwd=checkout, capture_output=True).stdout:
                print(f"Statistics for {day} are already published.")
                return
            git("commit", "-m", f"chore(stats): telemetry statistics {day}", cwd=checkout)
            git("push", "origin", "HEAD:main", cwd=checkout)
        finally:
            # Discard an unpublished commit without changing the deployment checkout.
            git("worktree", "remove", "--force", str(checkout))


def main() -> int:
    # Retention runs even if validation or publishing later fails.
    container = os.environ.get("TELEMETRY_CONTAINER", "telemetry")
    result = subprocess.run(["docker", "exec", container, "python", "-m", "app.daily"], check=True, stdout=subprocess.PIPE)
    try:
        day = validate(result.stdout.decode("utf-8"))
    except ValueError as exc:
        print(f"Statistics rejected: {exc}", file=sys.stderr)
        return 1

    publish(result.stdout, day)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
