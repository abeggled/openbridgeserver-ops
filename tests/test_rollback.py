from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load_rollback_module():
    path = ROOT / "scripts" / "rollback.py"
    spec = importlib.util.spec_from_file_location("rollback", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


rollback = _load_rollback_module()

IMAGE = "ghcr.io/open-bridge-project/openbridgeserver"


def manifest(channel, version, docker=None, lxc=None):
    """A manifest; docker/lxc default to *version*, False leaves the block out."""
    docker = version if docker is None else docker
    lxc = version if lxc is None else lxc
    return {
        "channel": channel,
        "version": version,
        "docker": {"image": IMAGE, "digest": f"sha256:{docker}", "version": docker} if docker else None,
        "lxc": {"version": lxc, "asset_url": f"https://example.invalid/{lxc}.tar.gz", "sha256": "d" * 64} if lxc else None,
        "promoted_at": "2026-12-28T03:00:00Z",
        "promoted_by": "github-actions[bot]",
    }


EMPTY = {"channel": "stable", "version": None, "docker": None, "lxc": None, "promoted_at": None, "promoted_by": None}


# ── the rules ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("channel", "version"), [("canary", "nightly-20261228"), ("staging", "2027.1.0-RC3"), ("stable", "2027.1.0")])
def test_each_channel_takes_its_kind_of_build(channel, version):
    rollback.check(manifest(channel, version), channel, complete=True)


@pytest.mark.parametrize(
    ("channel", "version"),
    [
        ("stable", "2027.1.0-RC3"),
        ("stable", "nightly-20261228"),
        ("staging", "nightly-20261228"),
        ("staging", "2027.1.0"),
        ("canary", "2027.1.0-RC3"),
        ("stable", None),
    ],
)
def test_a_build_of_another_kind_is_refused(channel, version):
    with pytest.raises(rollback.ManifestError, match="does not belong"):
        rollback.check(manifest(channel, version, docker=False, lxc=False), channel)


def test_a_manifest_of_another_channel_is_refused():
    with pytest.raises(rollback.ManifestError, match="names the channel 'staging'"):
        rollback.check(manifest("staging", "2027.1.0"), "stable")


def test_a_half_written_manifest_is_valid_on_main_but_no_rollback_target():
    """The docker block of tonight's nightly is written, the lxc block is still last night's."""
    half = manifest("canary", "nightly-20261229", lxc="nightly-20261228")

    rollback.check(half, "canary")
    with pytest.raises(rollback.ManifestError, match="incomplete"):
        rollback.check(half, "canary", complete=True)
    with pytest.raises(rollback.ManifestError, match="incomplete"):
        rollback.check(manifest("canary", "nightly-20261229", lxc=False), "canary", complete=True)


@pytest.mark.parametrize(
    ("docker", "message"),
    [("2027.1.0-RC3", "docker block is no release"), ("2026.12.0", "no block holds the version 2027.1.0")],
)
def test_the_blocks_must_fit_the_channel_and_hold_its_version(docker, message):
    with pytest.raises(rollback.ManifestError, match=message):
        rollback.check(manifest("stable", "2027.1.0", docker=docker, lxc=False), "stable")


def test_a_block_without_version_is_refused():
    broken = manifest("stable", "2027.1.0")
    del broken["docker"]["version"]

    with pytest.raises(rollback.ManifestError, match="docker block"):
        rollback.check(broken, "stable")


def test_kind_of():
    assert [rollback.kind_of(v) for v in ("nightly-20261228", "2027.1.0-RC3", "2027.1.0-RC", "2027.1.0", "x", None)] == [
        "nightly",
        "rc",
        "rc",
        "release",
        None,
        None,
    ]


def test_is_empty():
    assert rollback.is_empty(EMPTY)
    assert not rollback.is_empty(manifest("stable", "2027.1.0"))


def test_restamp_keeps_the_build_and_stamps_who_rolled_back():
    source = manifest("stable", "2026.12.0")

    result = rollback.restamp(source, channel="stable", actor="starwarsfan", now="2026-12-28T12:00:00Z")

    assert result == {**source, "promoted_at": "2026-12-28T12:00:00Z", "promoted_by": "starwarsfan"}
    assert source["promoted_by"] == "github-actions[bot]"


# ── picking the target ───────────────────────────────────────────────────


def test_the_target_is_the_newest_complete_build_with_another_version():
    current = manifest("canary", "nightly-20261229")
    history = [
        ("c4", current),
        ("c3", manifest("canary", "nightly-20261229", lxc="nightly-20261228")),  # the docker write of tonight
        ("c2", manifest("canary", "nightly-20261228")),
        ("c1", manifest("canary", "nightly-20261227")),
    ]

    assert rollback.pick_target(history, current, "canary")[0] == "c2"


def test_without_an_earlier_complete_build_there_is_no_target():
    current = manifest("staging", "2027.1.0-RC3")
    history = [("c2", current), ("c1", {**EMPTY, "channel": "staging"})]

    with pytest.raises(rollback.ManifestError, match="no earlier complete revision"):
        rollback.pick_target(history, current, "staging")


# ── the CLI against a real repository ────────────────────────────────────


def git(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


def commit(repo, channel, content, message):
    path = repo / "channels" / f"{channel}.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(content, indent=2) + "\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.name", "test")
    git(tmp_path, "config", "user.email", "test@example.invalid")
    return tmp_path


def stable_history(repo):
    commit(repo, "stable", EMPTY, "empty")
    first = commit(repo, "stable", manifest("stable", "2026.12.0", lxc=False), "docker 2026.12.0")
    complete = commit(repo, "stable", manifest("stable", "2026.12.0"), "lxc 2026.12.0")
    commit(repo, "stable", manifest("stable", "2027.1.0", lxc="2026.12.0"), "docker 2027.1.0")
    commit(repo, "stable", manifest("stable", "2027.1.0"), "lxc 2027.1.0")
    (repo / "notes.txt").write_text("unrelated\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "unrelated")
    return first, complete


def run(repo, *args):
    return rollback.main(["--repo", str(repo), "--actor", "starwarsfan", *args])


def test_cli_rolls_back_to_the_previous_complete_build(repo, capsys):
    _first, complete = stable_history(repo)

    assert run(repo, "--channel", "stable") == 0

    written = json.loads((repo / "channels" / "stable.json").read_text())
    assert written["version"] == written["docker"]["version"] == written["lxc"]["version"] == "2026.12.0"
    assert written["promoted_by"] == "starwarsfan"
    assert f"back to 2026.12.0 (from {complete})" in capsys.readouterr().out


def test_cli_restores_a_given_ref_only_if_it_is_complete(repo, capsys):
    first, complete = stable_history(repo)

    assert run(repo, "--channel", "stable", "--ref", first) == 1
    assert "incomplete" in capsys.readouterr().err
    assert run(repo, "--channel", "stable", "--ref", complete) == 0


def test_cli_refuses_an_unreadable_ref(repo, capsys):
    stable_history(repo)

    assert run(repo, "--channel", "stable", "--ref", "does-not-exist") == 1
    assert "cannot be read" in capsys.readouterr().err


def test_cli_without_an_earlier_build(repo, capsys):
    commit(repo, "staging", {**EMPTY, "channel": "staging"}, "empty")
    commit(repo, "staging", manifest("staging", "2027.1.0-RC3"), "rc3")
    (repo / "channels" / "broken.json").write_text("{")  # not the channel's file, ignored

    assert run(repo, "--channel", "staging") == 1
    assert "no earlier complete revision" in capsys.readouterr().err


def test_revisions_skip_a_revision_that_is_no_json_object(repo, capsys):
    good = commit(repo, "canary", manifest("canary", "nightly-20261227"), "good")
    no_object = commit(repo, "canary", "placeholder", "json, but no object")
    (repo / "channels" / "canary.json").write_text("{broken")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "broken")

    assert rollback.revisions("channels/canary.json", cwd=repo) == [(good, manifest("canary", "nightly-20261227"))]
    # A ref that is JSON but no manifest is refused, not a crash.
    commit(repo, "canary", manifest("canary", "nightly-20261228"), "current")
    assert run(repo, "--channel", "canary", "--ref", no_object) == 1
    assert "is no manifest" in capsys.readouterr().err


def test_the_script_runs_standalone(repo):
    stable_history(repo)

    result = subprocess.run(
        ["python3", str(ROOT / "scripts" / "rollback.py"), "--channel", "stable", "--actor", "a", "--repo", str(repo)],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
