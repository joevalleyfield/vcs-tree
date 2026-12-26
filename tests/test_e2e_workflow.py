"""Black-box operator workflows through the installed package command."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


def run_cli(*arguments, cwd=None):
    environment = os.environ.copy()
    environment.setdefault("UV_CACHE_DIR", "/tmp/vcs-tree-uv-cache")
    environment["XDG_CACHE_HOME"] = "/tmp/vcs-tree-e2e-cache"
    entrypoint = Path(sys.executable).with_name("vcs-tree")
    command = (
        [str(entrypoint), *arguments]
        if entrypoint.exists()
        else ["uv", "run", "vcs-tree", *arguments]
    )
    return subprocess.run(
        command,
        cwd=cwd,
        env=environment,
        text=True,
        capture_output=True,
        check=False,
        timeout=30,
    )


def run_git(repository, *arguments):
    return subprocess.run(
        ["git", *arguments], cwd=repository, text=True, capture_output=True, check=True
    )


def make_git_fixture(tmp_path):
    repository = tmp_path / "git-fixture"
    repository.mkdir()
    run_git(repository, "init", "-q")
    run_git(repository, "config", "user.name", "vcs-tree test")
    run_git(repository, "config", "user.email", "vcs-tree@example.test")
    (repository / "README.md").write_text("first\n", encoding="utf-8")
    run_git(repository, "add", "README.md")
    run_git(repository, "commit", "-qm", "first")
    return repository


def make_nested_fixture(tmp_path):
    root = make_git_fixture(tmp_path)
    child = root / "child"
    child.mkdir()
    subprocess.run(["jj", "git", "init", "--colocate", str(child)], check=True, capture_output=True)
    sibling = root / "sibling"
    sibling.mkdir()
    run_git(sibling, "init", "-q")
    run_git(sibling, "config", "user.name", "vcs-tree test")
    run_git(sibling, "config", "user.email", "vcs-tree@example.test")
    (sibling / "README.md").write_text("sibling\n", encoding="utf-8")
    run_git(sibling, "add", "README.md")
    run_git(sibling, "commit", "-qm", "sibling")
    return root


def test_installed_cli_git_snapshot_delta_workflow_is_read_only(tmp_path):
    repository = make_git_fixture(tmp_path)
    state = tmp_path / "state"
    before_head = run_git(repository, "rev-parse", "HEAD").stdout.strip()

    initialized = run_cli(
        "history", "init", "--state-root", str(state), "--writer-id", "e2e-writer"
    )
    assert initialized.returncode == 0
    init_document = json.loads(initialized.stdout)
    assert init_document["writer_policy"] == "single_writer"
    assert any("cloud-synchronized" in warning for warning in init_document["warnings"])

    inspected = run_cli("history", "inspect", "--state-root", str(state))
    assert inspected.returncode == 0
    assert json.loads(inspected.stdout)["status"] == "ok"

    first = run_cli("history", "snapshot", "--state-root", str(state), str(repository))
    assert first.returncode == 0, first.stderr
    first_document = json.loads(first.stdout)
    first_id = first_document["snapshot_id"]
    assert run_git(repository, "rev-parse", "HEAD").stdout.strip() == before_head

    (repository / "README.md").write_text("second\n", encoding="utf-8")
    run_git(repository, "add", "README.md")
    run_git(repository, "commit", "-qm", "second")
    second = run_cli("history", "snapshot", "--state-root", str(state), str(repository))
    assert second.returncode == 0, second.stderr
    second_id = json.loads(second.stdout)["snapshot_id"]

    delta = run_cli(
        "history",
        "delta",
        "--format",
        "json",
        "--state-root",
        str(state),
        "--from",
        first_id,
        "--to",
        second_id,
    )
    assert delta.returncode == 0, delta.stderr
    events = json.loads(delta.stdout)["repository_deltas"][0]["events"]
    assert any(event["event"] == "ref_target_changed" for event in events)
    assert run_git(repository, "rev-parse", "HEAD").stdout.strip() != before_head

    summary = run_cli(
        "history",
        "delta",
        "--state-root",
        str(state),
        "--from",
        first_id,
        "--to",
        second_id,
    )
    assert summary.returncode == 0
    assert "ref_target_changed" in summary.stdout
    assert "[git]" in summary.stdout

    default_scan = run_cli(str(repository), "--text-symbols")
    assert default_scan.returncode == 0


def test_cli_reports_missing_and_corrupt_state_as_json(tmp_path):
    state = tmp_path / "state"
    missing = run_cli(
        "history",
        "delta",
        "--format",
        "json",
        "--state-root",
        str(state),
        "--from",
        "missing-a",
        "--to",
        "missing-b",
    )
    assert missing.returncode == 2
    assert json.loads(missing.stdout)["status"] == "error"

    initialized = run_cli("history", "init", "--state-root", str(state))
    assert initialized.returncode == 0
    (state / "manifest.json").write_text("corrupt", encoding="utf-8")
    corrupt = run_cli("history", "inspect", "--state-root", str(state))
    assert corrupt.returncode == 2
    corrupt_document = json.loads(corrupt.stdout)
    assert corrupt_document["status"] == "degraded"
    assert "error" in corrupt_document


@pytest.mark.skipif(shutil.which("jj") is None, reason="jj is not installed")
def test_cli_colocated_fixture_reports_complete_native_surfaces(tmp_path):
    repository = tmp_path / "colocated-fixture"
    repository.mkdir()
    subprocess.run(
        ["jj", "git", "init", "--colocate", str(repository)], check=True, capture_output=True
    )
    state = tmp_path / "state"
    assert run_cli("history", "init", "--state-root", str(state)).returncode == 0
    snapshot = run_cli("history", "snapshot", "--state-root", str(state), str(repository))
    assert snapshot.returncode == 0, snapshot.stderr
    native = json.loads(snapshot.stdout)["repositories"][0]
    assert native["mode"] == "colocated"
    for component in ("workspaces", "bookmarks", "visible_heads"):
        assert native["collection"][component]["state"] == "complete"


@pytest.mark.skipif(shutil.which("jj") is None, reason="jj is not installed")
def test_nested_cli_reports_parent_colocated_child_and_sibling(tmp_path):
    root = make_nested_fixture(tmp_path)
    state = tmp_path / "state"
    assert run_cli("history", "init", "--state-root", str(state)).returncode == 0
    before = run_git(root, "rev-parse", "HEAD").stdout.strip()
    first = run_cli("history", "snapshot", "--state-root", str(state), str(root))
    assert first.returncode == 0, first.stderr
    first_document = json.loads(first.stdout)
    records = first_document["repositories"]
    assert [(item["locations"][0]["relative_path"], item["mode"]) for item in records] == [
        (".", "git"),
        ("child", "colocated"),
        ("sibling", "git"),
    ]
    assert run_git(root, "rev-parse", "HEAD").stdout.strip() == before

    alias = tmp_path / "root-alias"
    alias.symlink_to(root, target_is_directory=True)
    second = run_cli("history", "snapshot", "--state-root", str(state), str(alias))
    assert second.returncode == 0, second.stderr
    second_document = json.loads(second.stdout)
    assert [item["repository_key"] for item in second_document["repositories"]] == [
        item["repository_key"] for item in records
    ]
    delta = run_cli(
        "history",
        "delta",
        "--format",
        "json",
        "--state-root",
        str(state),
        "--from",
        first_document["snapshot_id"],
        "--to",
        second_document["snapshot_id"],
    )
    assert delta.returncode == 0, delta.stderr
    assert len(json.loads(delta.stdout)["repository_deltas"]) == 3

    rendered = run_cli(str(root), "--text-symbols")
    assert rendered.returncode == 0
    assert "child" in rendered.stdout and "sibling" in rendered.stdout


def test_nested_cli_preserves_siblings_when_child_is_malformed(tmp_path):
    root = make_git_fixture(tmp_path)
    broken = root / "broken"
    (broken / ".git").mkdir(parents=True)
    boundary = root / "boundary-file"
    boundary.mkdir()
    (boundary / ".git").write_text("", encoding="utf-8")
    state = tmp_path / "state"
    assert run_cli("history", "init", "--state-root", str(state)).returncode == 0
    snapshot = run_cli("history", "snapshot", "--state-root", str(state), str(root))
    assert snapshot.returncode == 2, snapshot.stderr
    document = json.loads(snapshot.stdout)
    records = document["repositories"]
    assert len(records) == 1
    assert records[0]["locations"][0]["relative_path"] == "."
    assert records[0]["collection"]["identity"]["state"] == "complete"
    assert document["scan"]["outcome"]["state"] == "partial"
    assert document["scan"]["outcome"]["errors"][0]["kind"] == "malformed_marker"


@pytest.mark.skipif(shutil.which("jj") is None, reason="jj is not installed")
def test_cli_pulse_with_deleted_jj_bookmark_and_json_out(tmp_path):
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True, capture_output=True)
    repository = tmp_path / "repo"
    subprocess.run(
        ["jj", "git", "init", "--colocate", str(repository)], check=True, capture_output=True
    )
    run_git(repository, "config", "user.name", "vcs-tree test")
    run_git(repository, "config", "user.email", "vcs-tree@example.test")
    run_git(repository, "remote", "add", "origin", str(remote))
    (repository / "a.txt").write_text("one\n", encoding="utf-8")
    subprocess.run(["jj", "commit", "-m", "one"], cwd=repository, check=True, capture_output=True)
    subprocess.run(
        ["jj", "bookmark", "create", "topic", "-r", "@-"],
        cwd=repository,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["jj", "git", "push", "--bookmark", "topic"],
        cwd=repository,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["jj", "bookmark", "delete", "topic"], cwd=repository, check=True, capture_output=True
    )

    state = tmp_path / "state"
    json_out = state / "latest-pulse.json"
    assert run_cli("history", "init", "--state-root", str(state)).returncode == 0
    first = run_cli(
        "history",
        "pulse",
        "--state-root",
        str(state),
        "--format",
        "summary",
        "--json-out",
        str(json_out),
        str(repository),
    )
    assert first.returncode == 0, first.stderr
    subprocess.run(
        ["jj", "bookmark", "forget", "topic"], cwd=repository, check=True, capture_output=True
    )
    second = run_cli(
        "history",
        "pulse",
        "--state-root",
        str(state),
        "--format",
        "summary",
        "--json-out",
        str(json_out),
        str(repository),
    )
    assert second.returncode == 0, second.stderr
    pulse_doc = json.loads(json_out.read_text(encoding="utf-8"))
    assert pulse_doc["outcome"]["state"] == "complete"
    assert pulse_doc["summary"]["new_warnings"] == 0
