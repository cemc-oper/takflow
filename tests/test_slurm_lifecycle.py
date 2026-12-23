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
    text = "\n".join(["set -a", include("head"), body, include("tail")])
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
echo "$1" >> callbacks
""")
    client.chmod(0o700)
    scheduler = tmp_path / "scontrol"
    scheduler.write_text("""#!/bin/sh
echo called >> queries
if [ "$*" = "show config" ]; then
    echo "ProctrackType = ${TRACKER-proctrack/cgroup}"
    exit "${CONFIG_RC-0}"
fi
[ "$*" = "show job 17 -o" ] || exit 3
[ "${CONTROL_RC:-0}" = 0 ] || exit 2
echo "JobId=${JOB_ID-17} JobState=${JOB_STATE-RUNNING} Restarts=${RESTARTS-0} Command=${SCRIPT-$EXPECTED_JOB.submit}"
""")
    scheduler.chmod(0o700)
    env = {
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "SLURM_JOB_ID": "17",
        "SLURM_RESTART_COUNT": "0",
        "EXPECTED_JOB": str(job),
        **settings,
    }
    result = subprocess.run([executable, job], cwd=tmp_path, env=env, capture_output=True, timeout=10, check=False)
    assert SECRET.encode() not in result.stdout + result.stderr
    path = tmp_path / "callbacks"
    return result, path.read_text().splitlines() if path.exists() else []


@pytest.mark.parametrize("count", ["1", "2", "bad"])
def test_restart_stops_before_init_and_business(tmp_path, count):
    result, calls = run_job(tmp_path, body="touch ran", SLURM_RESTART_COUNT=count)
    assert result.returncode == 1
    assert b"refusing Slurm restart" in result.stderr
    assert not (tmp_path / "ran").exists()
    assert calls == []
    assert not (tmp_path / "queries").exists()


@pytest.mark.parametrize(("body", "rc"), [(":", 0), ("exit 7", 7), ('kill -TERM "$$"', 143)])
def test_serial_job_never_queries_scheduler_or_ecflow_state(tmp_path, body, rc):
    result, calls = run_job(tmp_path, body=body)
    assert result.returncode == rc
    assert calls == ["--init=17", "--abort=trap" if rc else "--complete"]
    assert not (tmp_path / "queries").exists()
