"""Exercise the packaged Kill script without Python, jq, scheduler clients or a job file."""

from importlib.resources import files
import os
from pathlib import Path
import shutil
import subprocess

import pytest


SCRIPT = Path(str(files("takflow").joinpath("resources/ecflow/orvix_ecflow_kill.sh")))
CANCELLED = dict(scheduler="slurm", job_id="42", state="CANCELLED", terminal=True, started=False)
TASK = "/mcv/cleanup"
QUERY = f"--query trigger {TASK} {TASK} == submitted and {TASK}:ECF_TRYNO == 1"


def tsv(record):
    def value(v):
        if v is None:
            return "null"
        return str(v).lower() if isinstance(v, bool) else str(v)

    fields = ("job_id", "scheduler", "state", "terminal", "started")
    return "\t".join(value(record[key]) for key in fields if key in record)


def command(path, body):
    path.write_text("#!/bin/bash\nset -eu\n" + body)
    path.chmod(0o700)


@pytest.fixture
def invoke(tmp_path):
    tools = tmp_path / "bin"
    tools.mkdir()
    for name in ("bash", "timeout", "flock", "stat", "sleep", "cat", "mv"):
        path = shutil.which(name)
        if not path:
            pytest.skip(f"{name} unavailable")
        (tools / name).symlink_to(path)
    info = tmp_path / "with spaces/mcv/cleanup.job1.info.yaml"
    info.parent.mkdir(parents=True)
    info.write_text("job_id: '42'\n")
    command(tools / "orvix", r'''
case "$1" in
    kill)
        [[ $# == 2 && $2 == "$INFO" ]]
        echo kill >> calls
        if [[ $REPLACE == kill ]]; then echo "job_id: '43'" > "$INFO"; fi
        exit "$KILL_RC" ;;
    status)
        [[ $# == 4 && $2 == --format && $3 == tsv && $4 == "$INFO" ]]
        echo status >> calls
        if [[ -e first ]]; then cat first; mv first used; else cat result; fi
        exit "$STATUS_RC" ;;
    *) exit 90 ;;
esac
''')
    command(tools / "ecflow_client", r'''
[[ $1 == --host=login_1 && $2 == --port=31000 ]]
shift 2
echo "$*" >> calls
case "$1" in
    --query)
        if [[ $REPLACE == query ]]; then
            echo changed > new
            mv new "$INFO"
        fi
        echo "$MATCH"
        exit "$QUERY_RC" ;;
    --force=aborted) exit "$FORCE_RC" ;;
    *) exit 90 ;;
esac
''')
    args = [
        str(tools / "bash"), str(SCRIPT), "--task", TASK, "--try-no", "1",
        "--info", str(info), "--port", "31000", "--host", "login_1",
    ]

    def run(result=CANCELLED, *, first=None, extra=(), locked=False, **options):
        (tmp_path / "result").write_text(result if isinstance(result, str) else tsv(result))
        if first is not None:
            (tmp_path / "first").write_text(tsv(first))
        env = dict(PATH=str(tools), INFO=str(info), KILL_RC="0", STATUS_RC="0", QUERY_RC="0",
                   FORCE_RC="0", MATCH="true", REPLACE="")
        env.update(options)
        calls = tmp_path / "calls"
        calls.write_text("")
        with info.open() as guard:
            if locked:
                import fcntl
                fcntl.flock(guard.fileno(), fcntl.LOCK_EX)
            actual = subprocess.run([*args, *extra], cwd=tmp_path, env=env, capture_output=True,
                                    text=True, timeout=22)
        return actual, calls.read_text().splitlines()
    return run


@pytest.fixture(params=["slurm", "donau"])
def queued(invoke, request):
    scheduler = request.param

    def run(*, first=None, status=None, **options):
        record = dict(CANCELLED, scheduler=scheduler)
        return invoke(
            {**record, **(status or {})},
            first={**record, **first} if first is not None else None,
            extra=("--scheduler", scheduler),
            **options,
        )

    return run


def test_held_cancel_retries_only_status_then_queries_once(queued):
    result, calls = queued(first=dict(terminal=False, state="UNKNOWN", started=None))
    assert result.returncode == 0
    assert "phase=waiting" in result.stdout and "decision=applied" in result.stdout
    assert calls == ["kill", "status", "status", QUERY, f"--force=aborted {TASK}"]


@pytest.mark.parametrize("state, terminal", [
    ("RUNNING", False), ("PENDING", False), ("CANCELLED", True), ("TIMEOUT", True),
    ("FAILED", True), ("COMPLETED", True),
])
def test_already_started_never_queries_ecflow(queued, state, terminal):
    result, calls = queued(status=dict(state=state, terminal=terminal, started=True))
    assert result.returncode == 0 and "reason=started" in result.stdout
    assert calls == ["kill", "status"]


@pytest.mark.parametrize("result", [
    dict(CANCELLED, state="COMPLETED"), dict(CANCELLED, state="FAILED"),
    dict(CANCELLED, scheduler="donau"), dict(CANCELLED, job_id=""), "bad tsv", dict(CANCELLED, started="FALSE"),
    dict(CANCELLED, started="false\textra"), dict(CANCELLED, terminal="1"),
    {key: value for key, value in CANCELLED.items() if key != "started"},
    "\t" + tsv(CANCELLED), tsv(CANCELLED) + "\t",
    tsv(CANCELLED).replace("\tslurm", "\t\tslurm"),
    tsv(CANCELLED) + "\n" + tsv(CANCELLED),
])
def test_no_ecflow_on_untrusted_or_unrelated_result(invoke, result):
    actual, calls = invoke(result)
    assert calls == ["kill", "status"]
    assert "decision=applied" not in actual.stdout


def test_never_treat_null_as_false(queued):
    result, calls = queued(status=dict(started=None))
    assert result.returncode == 3 and "decision=review" in result.stdout
    assert calls[0] == "kill" and set(calls[1:]) == {"status"}


@pytest.mark.parametrize("first", [
    dict(CANCELLED, terminal=False),
    dict(CANCELLED, state="PENDING", terminal=False),
])
def test_uncertain_status_can_resolve_as_started(invoke, first):
    result, calls = invoke(dict(CANCELLED, started=True), first=first)
    assert result.returncode == 0
    assert calls == ["kill", "status", "status"]


def test_job_id_changed_between_polls(queued):
    result, calls = queued(first=dict(job_id="41", started=None))
    assert result.returncode == 3 and "job-changed" in result.stdout
    assert calls == ["kill", "status", "status"]


@pytest.mark.parametrize("options,rc,reason,commands", [
    ({"KILL_RC": "9"}, 4, "cancel-failed", ["kill"]),
    ({"MATCH": "false"}, 0, "attempt-changed", ["kill", "status", QUERY]),
    ({"MATCH": "invalid"}, 3, "invalid-query", ["kill", "status", QUERY]),
    ({"QUERY_RC": "2"}, 4, "query-failed", ["kill", "status", QUERY]),
    ({"FORCE_RC": "1"}, 4, "force-failed", ["kill", "status", QUERY, f"--force=aborted {TASK}"]),
    ({"REPLACE": "kill"}, 3, "info-changed", ["kill"]),
    ({"REPLACE": "query"}, 3, "info-changed", ["kill", "status", QUERY]),
    ({"locked": True}, 0, "attempt-locked", []),
])
def test_stop_conditions(queued, options, rc, reason, commands):
    result, calls = queued(**options)
    assert result.returncode == rc and f"reason={reason}" in result.stdout
    assert calls == commands


@pytest.mark.parametrize("extra", [
    ("--task", "/mcv/other"), ("--try-no", "2"), ("--try-no", "1 or 1"),
    ("--scheduler", "local"), ("--scheduler", "unknown"),
    ("--port", "70000"), ("--host",), ("--host", ""), ("--rid", "42"), ("arg",),
])
def test_invalid_request_cannot_cancel(invoke, extra):
    result, calls = invoke(extra=extra)
    assert result.returncode == 2 and not calls


def test_donau_rejects_wrong_scheduler_after_pending(invoke):
    result, calls = invoke(
        first=dict(CANCELLED, scheduler="donau", state="PENDING", terminal=False),
        extra=("--scheduler", "donau"),
    )
    assert result.returncode == 3 and "reason=invalid-status" in result.stdout
    assert calls == ["kill", "status", "status"]


def test_donau_without_started_cannot_force(invoke):
    old = dict(CANCELLED, scheduler="donau")
    del old["started"]
    result, calls = invoke(old, extra=("--scheduler", "donau"))
    assert result.returncode == 3 and "reason=invalid-status" in result.stdout
    assert calls == ["kill", "status"]


@pytest.mark.parametrize("state", ["COMPLETED", "FAILED", "TIMEOUT"])
def test_other_terminal_state_does_not_authorize_force(queued, state):
    result, calls = queued(status=dict(state=state))
    assert result.returncode == 0 and "reason=other-terminal" in result.stdout
    assert calls == ["kill", "status"]
