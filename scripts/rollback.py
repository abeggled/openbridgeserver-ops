#!/usr/bin/env python3
"""Roll a channel manifest back to an earlier revision, and check channel manifests.

One channel per kind of build (openbridgeserver#1639):

    canary  <- nightly-YYYYMMDD
    staging <- YYYY.M.P-RC<n>
    stable  <- YYYY.M.P

The build workflows of openbridgeserver write the manifests; this script is
used by .github/workflows/rollback.yml to put a channel back on an earlier
build, and by the tests to check the files in channels/.

Each build writes its channel twice (docker block, then lxc block), so the
previous commit of a file is mostly a half-written state of the same build.
Without --ref the rollback therefore takes the newest earlier revision that is
complete (both blocks of the same version) and names another version.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

NIGHTLY_RE = re.compile(r"^nightly-\d{8}$")
RELEASE_RE = re.compile(r"^\d+\.\d+\.\d+(?:-RC(\d*))?$")

CHANNEL_KIND = {"canary": "nightly", "staging": "rc", "stable": "release"}
BLOCKS = ("docker", "lxc")
FIELDS = ("channel", "version", *BLOCKS, "promoted_at", "promoted_by")


class ManifestError(ValueError):
    pass


def kind_of(version: object) -> str | None:
    """nightly, rc or release; None for anything else."""
    if not isinstance(version, str):
        return None
    if NIGHTLY_RE.match(version):
        return "nightly"
    match = RELEASE_RE.match(version)
    if match:
        return "rc" if match.group(1) is not None else "release"
    return None


def is_empty(manifest: dict) -> bool:
    """A channel that has never been filled: every field but the channel is null."""
    return all(manifest.get(field) is None for field in FIELDS if field != "channel")


def check(manifest: dict, channel: str, *, complete: bool = False) -> None:
    """Raise ManifestError unless *manifest* belongs into *channel*.

    A manifest on main may be half written (one block of the new build, the
    other of the previous one): the top-level version is the one of the last
    write. A rollback target must be *complete*: both blocks of its version.
    """
    expected = CHANNEL_KIND[channel]
    if manifest.get("channel") != channel:
        raise ManifestError(f"names the channel {manifest.get('channel')!r}, not {channel!r}")
    version = manifest.get("version")
    if kind_of(version) != expected:
        raise ManifestError(f"version {version!r} is no {expected} build and does not belong into {channel}")
    blocks = {block: manifest.get(block) for block in BLOCKS}
    for block, value in blocks.items():
        if value is None:
            continue
        if not isinstance(value, dict) or kind_of(value.get("version")) != expected:
            raise ManifestError(f"the {block} block is no {expected} build")
    present = [value["version"] for value in blocks.values() if value is not None]
    if version not in present:
        raise ManifestError(f"no block holds the version {version}")
    if complete and present != [version] * len(BLOCKS):
        raise ManifestError(f"incomplete: not every block holds {version}")


def restamp(source: dict, *, channel: str, actor: str, now: str) -> dict:
    """*source* checked as a complete manifest of *channel*, with a new promoted_at/by."""
    check(source, channel, complete=True)
    return {**source, "promoted_at": now, "promoted_by": actor}


def _git(*args: str, cwd: Path) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def revisions(path: str, *, cwd: Path) -> list[tuple[str, dict]]:
    """(sha, manifest) of every committed revision of *path*, newest first; one that is no JSON object is skipped."""
    result = []
    for sha in _git("log", "--format=%H", "--", path, cwd=cwd).split():
        try:
            content = json.loads(_git("show", f"{sha}:{path}", cwd=cwd))
        except (subprocess.CalledProcessError, json.JSONDecodeError):
            continue
        if isinstance(content, dict):
            result.append((sha, content))
    return result


def pick_target(history: list[tuple[str, dict]], current: dict, channel: str) -> tuple[str, dict]:
    """The newest complete revision of *channel* that names another version than *current*."""
    for sha, manifest in history:
        if manifest.get("version") == current.get("version"):
            continue
        try:
            check(manifest, channel, complete=True)
        except ManifestError:
            continue
        return sha, manifest
    raise ManifestError(f"no earlier complete revision of {channel} with another version than {current.get('version')}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--channel", required=True, choices=sorted(CHANNEL_KIND))
    parser.add_argument("--ref", default="", help="git ref/SHA to restore channels/<channel>.json from; empty: the newest complete earlier build")
    parser.add_argument("--actor", required=True)
    parser.add_argument("--repo", default=".", help="the ops repository checkout")
    args = parser.parse_args(argv)

    repo = Path(args.repo)
    relative = f"channels/{args.channel}.json"
    path = repo / relative
    current = json.loads(path.read_text(encoding="utf-8"))
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    try:
        if args.ref:
            try:
                source = json.loads(_git("show", f"{args.ref}:{relative}", cwd=repo))
            except (subprocess.CalledProcessError, json.JSONDecodeError) as exc:
                raise ManifestError(f"{relative} at {args.ref!r} cannot be read") from exc
            if not isinstance(source, dict):
                raise ManifestError(f"{relative} at {args.ref!r} is no manifest")
            ref = args.ref
        else:
            ref, source = pick_target(revisions(relative, cwd=repo), current, args.channel)
        result = restamp(source, channel=args.channel, actor=args.actor, now=now)
    except ManifestError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"Rolled {relative} back to {result['version']} (from {ref})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
