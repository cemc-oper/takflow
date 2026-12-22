"""Exercise the MPI path of the public job wrapper with a fake Slurm controller."""
from importlib.resources import files

import pytest

from test_slurm_lifecycle import run_job


def parallel(tmp_path, *, shell="bash", finish='kill -TERM "$$"', **env):
    for name, script in {
        "squeue": r"""
[ "$*" = '--steps --jobs=17 --noheader --format=%i' ] || exit 9
[ "$LIVE" != error ] || exit 1
[ "$LIVE" != empty ] || exit 0
echo 17.batch
echo 17.extern
case "$LIVE" in
    foreign) echo 18.0 ;;
    malformed) echo 17.1+2 ;;
    hung) echo 17.0 ;;
    delayed) if [ ! -f released ]; then touch released; echo 17.0; fi ;;
esac
""",
        "scancel": r"""
echo "$*" >> sent
[ "$LIVE" != repeat ] || kill -TERM "$BATCH_PID"
[ "$LIVE" != hung ]
""",
        "sacct": r"""
[ "$*" = '-nP -j 17 -o JobIDRaw,State,End' ] || exit 9
[ "$HISTORY" != error ] || exit 1
echo '17|RUNNING|Unknown'
echo '17.batch|RUNNING|Unknown'
echo '17.extern|RUNNING|Unknown'
case "$HISTORY" in
    none) exit 0 ;;
    foreign) echo '18.0|FAILED|2026-01-02T00:00:00'; exit 0 ;;
    requeued) echo '17|REQUEUED|2026-01-02T00:00:00' ;;
    running) echo '17.0|RUNNING|Unknown'; exit 0 ;;
    incomplete) echo '17.0|FAILED|Unknown'; exit 0 ;;
    delayed) if [ ! -f pending ]; then touch pending; echo '17.0|RUNNING|Unknown'; exit 0; fi ;;
esac
echo '17.0|CANCELLED by 1234|2026-01-02T00:00:01'
""",
    }.items():
        path = tmp_path / name
        path.write_text("#!/bin/sh\nset -eu\n" + script)
        path.chmod(0o700)
    common = files("takflow").joinpath("resources/ecflow/include/common")
    body = "\n".join([
        common.joinpath("process_group.h").read_text(),
        common.joinpath("slurm_mpi.h").read_text().replace("%%i", "%i"),
        """ecf_managed=1
export BATCH_PID=$$
(exit 0) &
ecf_child=$!
wait "$ecf_child"
ecf_group_alive() { return 1; }
tick=0
ecf_clock() { ecf_now=$tick; }
sleep() { tick=$((tick + 1)); }
""",
        finish,
    ])
    settings = dict(SLURM_RESTART_COUNT="0", RESTARTS="0", EFFECTIVE="0", LIVE="idle", HISTORY="ended")
    result, calls = run_job(tmp_path, shell=shell, body=body, **(settings | env))
    sent = tmp_path / "sent"
    return result, calls, sent.read_text().splitlines() if sent.exists() else []


@pytest.mark.parametrize("shell", ["bash", "ksh93"])
@pytest.mark.parametrize("live", ["idle", "delayed", "repeat"])
def test_mpi_term_signals_whole_job_once_then_waits_for_remote_exit(tmp_path, shell, live):
    result, calls, sent = parallel(tmp_path, shell=shell, LIVE=live, HISTORY="delayed")
    assert result.returncode == 143
    assert b"Slurm MPI stopped" in result.stderr
    assert calls == ["--init=17", "--abort=trap"]
    assert sent == ["--signal=TERM 17"]


@pytest.mark.parametrize("change", [
    {"LIVE": v} for v in ("foreign", "malformed", "error", "empty", "hung")
] + [
    {"HISTORY": v} for v in ("none", "foreign", "requeued", "error", "running", "incomplete")
])
def test_unconfirmed_mpi_exit_never_retries_or_sends_job_kill(tmp_path, change):
    result, calls, sent = parallel(tmp_path, **change)
    assert result.returncode == 143
    assert b"cannot confirm MPI exit" in result.stderr
    assert calls == ["--init=17"]
    assert sent == ["--signal=TERM 17"]


@pytest.mark.parametrize("change", [
    "SCRIPT=/other", "RESTARTS=1", "ECF_RID=18", "JOB_ID=18", "EFFECTIVE=unknown",
])
def test_mpi_unknown_attempt_never_signals_or_aborts(tmp_path, change):
    result, calls, sent = parallel(tmp_path, finish=change + '; kill -TERM "$$"')
    assert result.returncode == 143
    assert b"cannot confirm MPI exit" in result.stderr
    assert calls == ["--init=17"] and not sent


@pytest.mark.parametrize("live", ["idle", "hung", "error"])
def test_normal_branch_can_skip_mpi_but_cannot_complete_over_live_ranks(tmp_path, live):
    result, calls, sent = parallel(tmp_path, finish="ecf_release_group", LIVE=live, HISTORY="none")
    assert (result.returncode == 0) == (live == "idle")
    assert calls == ["--init=17"] + (["--complete"] if live == "idle" else [])
    assert not sent


def test_mpi_nonzero_status_survives_accounting_lag(tmp_path):
    result, calls, sent = parallel(tmp_path, finish="exit 7", HISTORY="delayed")
    assert result.returncode == 7
    assert calls == ["--init=17", "--abort=trap"] and not sent


@pytest.mark.parametrize("shell", ["bash", "ksh93"])
@pytest.mark.parametrize("change", [
    {"TRACKER": "proctrack/pgid"},
    {"TRACKER": "proctrack/linuxproc"},
    {"TRACKER": ""},
    {"TRACKER": "proctrack/cgroup\nProctrackType = proctrack/cgroup"},
    {"CONFIG_RC": "1"},
])
def test_mpi_end_record_alone_cannot_prove_rank_exit(tmp_path, shell, change):
    result, calls, sent = parallel(tmp_path, shell=shell, **change)
    assert result.returncode == 143
    assert b"cannot verify Slurm MPI tracking" in result.stderr
    assert b"cannot confirm MPI exit" in result.stderr
    assert calls == ["--init=17"] and sent == ["--signal=TERM 17"]


def test_success_does_not_need_failure_tracking_query(tmp_path):
    result, calls, sent = parallel(tmp_path, finish="ecf_release_group", CONFIG_RC="1")
    assert result.returncode == 0
    assert calls == ["--init=17", "--complete"] and not sent


@pytest.mark.parametrize("state", ["TIMEOUT", "CANCELLED", "COMPLETING"])
def test_mpi_already_cancelling_does_not_get_another_signal(tmp_path, state):
    result, calls, sent = parallel(tmp_path, JOB_STATE=state)
    assert result.returncode == 143
    assert calls == ["--init=17", "--abort=trap"] and not sent


def test_mpi_requeue_does_not_trigger_ecflow_retry(tmp_path):
    result, calls, sent = parallel(tmp_path, EFFECTIVE="1", JOB_STATE="REQUEUED")
    assert result.returncode == 143
    assert b"abort deferred: requeue=1" in result.stderr
    assert calls == ["--init=17"] and not sent
