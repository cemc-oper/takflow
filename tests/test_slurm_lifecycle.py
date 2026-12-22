"""Verify the Slurm startup and termination rules without a scheduler."""

import os
import shutil
import subprocess
from importlib.resources import files

import pytest

SECRET = "synthetic-child-credential"


def run_job(tmp_path, *, shell="bash", body=":", **settings):
    executable = shutil.which(shell)
    if not executable:
        pytest.skip(f"{shell} is unavailable")
    common = files("takflow").joinpath("resources/ecflow/include/common")

    def include(name):
        return common.joinpath(name + ".h").read_text()

    job = tmp_path / "test.job1"
    text = "\n".join(["set -a", include("slurm_requeue"), include("head"), body, include("tail")])
    values = {
        "NAME": "/s/task",
        "TRYNO": "1",
        "JOB": str(job),
        "PORT": "31000",
        "HOST": "localhost",
        "PASS": SECRET,
        "JOBOUT": str(tmp_path / "out"),
    }
    for key, value in values.items():
        text = text.replace("%ECF_" + key + "%", value)
    job.write_text(text)
    client = tmp_path / "ecflow_client"
    client.write_text("""#!/bin/sh
if [ "$1" = --query ]; then
    case "$3" in
      /s/task) echo "${STATE-active}" ;;
      /s/task:ECF_JOB) echo "${JOB-$EXPECTED_JOB}" ;;
      /s/task:ECF_TRYNO) echo "${TRY-1}" ;;
      /s/task:ECF_RID) echo "${RID-17}" ;;
      /s/task:ECF_PASS) echo "${CURRENT_PASS-$ECF_PASS}" ;;
      *) exit 2 ;;
    esac
    exit 0
fi
echo "$1" >> callbacks
""")
    client.chmod(0o700)
    scheduler = tmp_path / "scontrol"
    scheduler.write_text("""#!/bin/sh
if [ "$*" = "show config" ]; then
    echo "ProctrackType = ${TRACKER-proctrack/cgroup}"
    exit "${CONFIG_RC-0}"
fi
[ "$*" = "show job 17 -o" ] || exit 3
if [ -e changed ]; then EFFECTIVE=$UPDATED; fi
[ "$EFFECTIVE" != unknown ] || exit 2
echo "JobId=${JOB_ID-17} JobState=${JOB_STATE-RUNNING} Requeue=$EFFECTIVE Restarts=${RESTARTS-1} Command=${SCRIPT-$EXPECTED_JOB.submit}"
""")
    scheduler.chmod(0o700)
    env = {
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "SLURM_JOB_ID": "17",
        "SLURM_RESTART_COUNT": "1",
        "EFFECTIVE": "1",
        "EXPECTED_JOB": str(job),
        **settings,
    }
    result = subprocess.run([executable, job], cwd=tmp_path, env=env, capture_output=True, timeout=10, check=False)
    assert SECRET.encode() not in result.stdout + result.stderr
    path = tmp_path / "callbacks"
    return result, path.read_text().splitlines() if path.exists() else []


@pytest.mark.parametrize("shell", ["bash", "ksh93"])
@pytest.mark.parametrize(
    ("state", "rid", "expected"),
    [
        ("active", "17", ["--complete"]),
        ("submitted", "", ["--init=17", "--complete"]),
    ],
)
def test_same_job_restart(tmp_path, shell, state, rid, expected):
    result, calls = run_job(tmp_path, shell=shell, STATE=state, RID=rid)
    assert result.returncode == 0
    assert calls == expected


@pytest.mark.parametrize(
    "change",
    [
        {"STATE": "aborted"},
        {"STATE": "complete"},
        {"STATE": "submitted"},
        {"RID": "18"},
        {"TRY": "2"},
        {"JOB": "/other.job1"},
        {"CURRENT_PASS": "replacement"},
        {"SCRIPT": "/other.submit"},
        {"SLURM_RESTART_COUNT": "2"},
        {"SLURM_RESTART_COUNT": "0"},
        {"SLURM_RESTART_COUNT": "bad"},
        {"SLURM_JOB_ID": ""},
        {"SLURM_JOB_ID": "0"},
        {"SLURM_JOB_ID": "missing"},
        {"JOB_ID": "18"},
        {"EFFECTIVE": "unknown"},
    ],
)
def test_stale_restart_does_not_run_or_report(tmp_path, change):
    result, calls = run_job(tmp_path, body="touch ran", **change)
    assert result.returncode != 0
    assert b"cannot verify Slurm restart" in result.stderr
    assert not (tmp_path / "ran").exists()
    assert calls == []


@pytest.mark.parametrize(
    ("initial", "updated", "abort"),
    [
        ("1", "1", False),
        ("0", "0", True),
        ("1", "0", True),
        ("0", "1", False),
        ("0", "unknown", False),
    ],
)
def test_term_obeys_current_job_policy(tmp_path, initial, updated, abort):
    result, calls = run_job(
        tmp_path,
        EFFECTIVE=initial,
        UPDATED=updated,
        RESTARTS="0",
        SLURM_RESTART_COUNT="0",
        body='touch changed\nkill -TERM "$$"',
    )
    assert result.returncode == 143
    assert calls == ["--init=17"] + (["--abort=trap"] if abort else [])
    assert (b"ecFlow abort deferred" in result.stderr) != abort


def test_requeue_does_not_suppress_program_error(tmp_path):
    result, calls = run_job(tmp_path, body="exit 7", SLURM_RESTART_COUNT="0", RESTARTS="0")
    assert result.returncode == 7
    assert calls == ["--init=17", "--abort=trap"]
