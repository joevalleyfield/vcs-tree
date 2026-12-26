from __future__ import annotations

import os
import plistlib
import stat
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).parents[1]
INSTALL_SCRIPT = REPO_ROOT / "scripts" / "install-launchd.sh"
RUN_SCRIPT = REPO_ROOT / "scripts" / "run-pulse.sh"


def _write_executable(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def test_install_dry_run_renders_valid_plist_and_label(tmp_path: Path) -> None:
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    agents_dir = tmp_path / "agents"
    logs_dir = tmp_path / "logs"

    env = os.environ.copy()
    env.update(
        {
            "HOME": str(fake_home),
            "LAUNCHD_HOSTNAME": "My Host!",
            "LAUNCHD_USER": "Alice_01",
            "LAUNCHD_AGENTS_DIR": str(agents_dir),
            "LAUNCHD_LOGS_DIR": str(logs_dir),
        }
    )

    result = subprocess.run(
        [str(INSTALL_SCRIPT), "--dry-run"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )

    assert "# Label: local.my-host.alice_01.vcs-tree.pulse" in result.stdout
    xml_start = result.stdout.index("<?xml")
    plist_data = plistlib.loads(result.stdout[xml_start:].encode("utf-8"))

    assert plist_data["Label"] == "local.my-host.alice_01.vcs-tree.pulse"
    assert plist_data["ProgramArguments"] == ["/bin/bash", str(RUN_SCRIPT)]
    assert plist_data["WorkingDirectory"] == str(fake_home / "Documents")
    assert plist_data["StartCalendarInterval"] == {"Hour": 23, "Minute": 0}
    assert str(fake_home / ".local/bin") in plist_data["EnvironmentVariables"]["PATH"]
    assert plist_data["StandardOutPath"] == str(logs_dir / "vcs-tree-pulse.log")
    assert plist_data["StandardErrorPath"] == str(logs_dir / "vcs-tree-pulse.log")
    assert not agents_dir.exists()


def test_install_and_uninstall_are_idempotent_with_mock_launchctl(tmp_path: Path) -> None:
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    agents_dir = tmp_path / "agents"
    logs_dir = tmp_path / "logs"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    launchctl_log = tmp_path / "launchctl.log"

    _write_executable(
        bin_dir / "launchctl",
        f"""#!/usr/bin/env bash
echo "$*" >> "{launchctl_log}"
exit 0
""",
    )

    env = os.environ.copy()
    env.update(
        {
            "HOME": str(fake_home),
            "PATH": f"{bin_dir}:{env['PATH']}",
            "LAUNCHD_HOSTNAME": "testhost",
            "LAUNCHD_USER": "tim",
            "LAUNCHD_AGENTS_DIR": str(agents_dir),
            "LAUNCHD_LOGS_DIR": str(logs_dir),
        }
    )

    subprocess.run([str(INSTALL_SCRIPT)], env=env, check=True, capture_output=True, text=True)
    plist_path = agents_dir / "local.testhost.tim.vcs-tree.pulse.plist"
    assert plist_path.is_file()
    assert logs_dir.is_dir()

    subprocess.run([str(INSTALL_SCRIPT)], env=env, check=True, capture_output=True, text=True)
    subprocess.run(
        [str(INSTALL_SCRIPT), "--uninstall"],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    assert not plist_path.exists()

    calls = launchctl_log.read_text(encoding="utf-8").splitlines()
    assert any("bootstrap gui/" in line for line in calls)
    assert any("bootout gui/" in line for line in calls)


def test_install_rejects_conflicting_or_unknown_flags(tmp_path: Path) -> None:
    conflict = subprocess.run(
        [str(INSTALL_SCRIPT), "--dry-run", "--uninstall"],
        capture_output=True,
        text=True,
    )
    assert conflict.returncode == 2

    unknown = subprocess.run(
        [str(INSTALL_SCRIPT), "--bogus"],
        capture_output=True,
        text=True,
    )
    assert unknown.returncode == 2


def test_run_pulse_handles_exit_codes(tmp_path: Path) -> None:
    for simulated_rc, expected_rc, expected_fragment in [
        (0, 0, "Completed vcs-tree history pulse (exit 0)"),
        (3, 3, "warnings/partial status (exit 3)"),
        (2, 2, "Failed vcs-tree history pulse (exit 2)"),
    ]:
        stub = _write_executable(
            tmp_path / f"vcs-tree-{simulated_rc}",
            f"""#!/usr/bin/env bash
echo "ARGS:$*"
if [ "$2" = "prune" ]; then
  exit 0
fi
exit {simulated_rc}
""",
        )
        log_file = tmp_path / f"pulse-{simulated_rc}.log"
        env = os.environ.copy()
        env.update(
            {
                "VCS_TREE_BIN": str(stub),
                "VCS_TREE_ROOT": "/tmp/workspace",
                "VCS_TREE_STATE_ROOT": "/tmp/state",
                "VCS_TREE_LOG_FILE": str(log_file),
            }
        )
        proc = subprocess.run(
            [str(RUN_SCRIPT)],
            env=env,
            capture_output=True,
            text=True,
        )
        assert proc.returncode == expected_rc
        combined = proc.stdout + proc.stderr
        assert (
            "ARGS:history pulse /tmp/workspace --state-root /tmp/state "
            "--format summary --json-out /tmp/state/latest-pulse.json" in combined
        )
        assert expected_fragment in combined


def test_run_pulse_rotates_oversized_log_file(tmp_path: Path) -> None:
    stub = _write_executable(
        tmp_path / "vcs-tree-ok",
        """#!/usr/bin/env bash
exit 0
""",
    )
    log_file = tmp_path / "vcs-tree-pulse.log"
    log_file.write_text("0123456789abcdef", encoding="utf-8")
    env = os.environ.copy()
    env.update(
        {
            "VCS_TREE_BIN": str(stub),
            "VCS_TREE_ROOT": "/tmp/workspace",
            "VCS_TREE_STATE_ROOT": "/tmp/state",
            "VCS_TREE_LOG_FILE": str(log_file),
            "VCS_TREE_LOG_MAX_BYTES": "10",
        }
    )
    proc = subprocess.run([str(RUN_SCRIPT)], env=env, capture_output=True, text=True)
    assert proc.returncode == 0
    assert (tmp_path / "vcs-tree-pulse.log.1").read_text(encoding="utf-8") == "0123456789abcdef"
    assert log_file.read_text(encoding="utf-8") == ""
