"""Exercise the ecFlow Kill entry against the same records as manual reconciliation."""

import json
from types import SimpleNamespace

import pytest
from test_reconcile import PENDING, SECRET, Simulation

from takflow.jobs import ecflow_kill, reconcile


@pytest.fixture
def case(tmp_path, monkeypatch):
    sim = Simulation(tmp_path)
    sim.kills = []
    sim.cancel = lambda: None
    sim.now = 0

    def command(*cmd, **kwargs):
        if cmd[0] != "orvix":
            return sim.command(*cmd, **kwargs)
        assert cmd == ("orvix", "kill", str(sim.record))
        sim.kills.append(cmd)
        sim.cancel()
        return ""

    def advance(seconds):
        sim.now += seconds

    def kill():
        args = SimpleNamespace(**vars(sim.args), try_no="1", rid="17" if sim.state != "submitted" else "")
        args.job_id = args.cluster = None
        attempt = ecflow_kill.Kill(args)
        attempt.owner = "user"
        return attempt.run()

    sim.kill = kill
    monkeypatch.setattr(reconcile, "command", command)
    monkeypatch.setattr(reconcile.time, "monotonic", lambda: sim.now)
    monkeypatch.setattr(reconcile.time, "sleep", advance)
    return sim


@pytest.mark.parametrize("pending", [True, False])
def test_kill_recovers_original_attempt_once(case, pending, capsys):
    if pending:
        case.state = "submitted"
        case.vars["ECF_RID"] = ""
        case.rows = [PENDING]
    result = case.kill()
    assert result["decision"] == "applied" and result["after"] == "aborted"
    assert result["job_id"] == "17" and result["cluster"] == "lab"
    assert case.callbacks[0][1]["ECF_RID"] == case.vars["ECF_RID"]
    assert case.kill()["decision"] == "skip"
    assert len(case.kills) == len(case.callbacks) == 1
    assert SECRET not in capsys.readouterr().out + json.dumps(result)


@pytest.mark.parametrize("state", ["complete", "aborted"])
def test_existing_callback_stops_kill_without_waiting_for_accounting(case, state):
    case.cancel = lambda: setattr(case, "state", state)
    case.rows = []
    assert case.kill()["decision"] == "skip"
    assert len(case.kills) == 1 and not case.callbacks and case.now == 0


def test_overlapping_kill_and_manual_reconciliation_do_not_cancel_twice(case):
    def during_cancel():
        assert case.kill()["reason"] == "attempt-locked"
        assert case.run() == ("wait", "attempt-locked")

    case.cancel = during_cancel
    assert case.kill()["decision"] == "applied"
    assert len(case.kills) == len(case.callbacks) == 1


def test_cancel_failure_stops_before_abort(case):
    def refuse():
        raise reconcile.Decision("wait", "query-unavailable")

    case.cancel = refuse
    assert case.kill()["reason"] == "cancel-failed"
    assert not case.callbacks and case.now == 0


@pytest.mark.parametrize("change", ["try", "pass", "cluster", "rid", "file", "owner"])
def test_untrusted_or_obsolete_request_does_not_cancel(case, change):
    if change == "try":
        case.vars["ECF_TRYNO"] = "2"
    if change == "pass":
        case.vars["ECF_PASS"] = "new"
    if change == "cluster":
        case.cluster = "other"
    if change == "rid":
        case.vars["ECF_RID"] = "55"
    if change == "file":
        case.record.chmod(0o666)
    if change == "owner":
        case.queue = "17"
        case.controller = "JobId=17 UserId=other(11) JobName=clean Command=" + str(case.submit)
    assert case.kill()["decision"] in ("skip", "review")
    assert not case.kills and not case.callbacks


def test_wait_is_bounded_and_does_not_repeat_cancel(case):
    case.cancel = lambda: setattr(case, "queue", "17")
    result = case.kill()
    assert result["decision"] == "wait" and result["reason"] == "still-queued"
    assert case.now == 45 and len(case.kills) == 1 and not case.callbacks


def test_delayed_accounting_does_not_require_another_kill(case, monkeypatch):
    rows = case.rows
    case.rows = []

    def delayed(seconds):
        case.now += seconds
        if case.now >= 6:
            case.rows = rows

    monkeypatch.setattr(reconcile.time, "sleep", delayed)
    assert case.kill()["decision"] == "applied"
    assert case.now == 8 and len(case.kills) == len(case.callbacks) == 1


@pytest.mark.parametrize("settles", [True, False])
def test_cancelled_pending_record_must_settle_before_abort(case, monkeypatch, settles):
    case.state = "submitted"
    case.vars["ECF_RID"] = ""
    case.queue = "17"
    case.controller = f"JobId=17 UserId=user(11) JobName=clean Command={case.submit}"
    case.cancel = lambda: setattr(case, "queue", "")
    case.rows = []

    def delayed(seconds):
        assert not case.callbacks
        case.now += seconds
        case.rows = [PENDING if settles and case.now >= 4 else PENDING.replace("clean", "allocation")]

    monkeypatch.setattr(reconcile.time, "sleep", delayed)
    result = case.kill()
    assert len(case.kills) == 1
    if settles:
        assert result["decision"] == "applied" and len(case.callbacks) == 1 and case.now == 6
    else:
        assert result["decision"] == "review" and result["reason"] == "submission-mismatch"
        assert not case.callbacks and case.now == 45


def test_old_job_with_conflicting_accounting_stops_immediately(case):
    case.rows[0] = case.rows[0].replace("clean", "other")
    result = case.kill()
    assert result["decision"] == "review" and result["reason"] == "submission-mismatch"
    assert not case.callbacks and case.now == 0


def test_changed_attempt_after_cancellation_must_not_be_aborted(case):
    case.cancel = lambda: case.vars.update(ECF_TRYNO="2")
    assert case.kill()["reason"] == "attempt-changed"
    assert len(case.kills) == 1 and not case.callbacks


def test_unconfirmed_abort_is_never_retried(case):
    case.fail = True
    assert case.kill()["reason"] == "callback-unconfirmed"
    assert len(case.kills) == len(case.callbacks) == 1


def test_cli_busy_then_active_job(case, monkeypatch, capsys):
    monkeypatch.setattr(reconcile.pwd, "getpwuid", lambda uid: SimpleNamespace(pw_name="user"))
    args = [
        "--host",
        "node",
        "--port",
        "32123",
        "--task",
        "/s/clean",
        "--job",
        str(case.source),
        "--try-no",
        "1",
        "--rid",
        "17",
    ]
    case.queue = "17"
    case.controller = f"JobId=17 UserId=user(11) JobName=clean Command={case.submit}"
    case.cancel = lambda: setattr(case, "queue", "")
    with reconcile.original(case.source, lock=True):
        assert ecflow_kill.main(args) == 0
    assert not case.kills
    assert ecflow_kill.main(args) == 0
    lines = [json.loads(s) for s in capsys.readouterr().out.splitlines()]
    assert lines[0]["reason"] == "attempt-locked"
    assert lines[1]["phase"] == "cancelling"
    assert lines[-1]["decision"] == "applied"
    assert SECRET not in str(lines)


def test_cli_refuses_reused_paths_even_if_current_server_matches_files(case, monkeypatch):
    monkeypatch.setattr(reconcile.pwd, "getpwuid", lambda uid: SimpleNamespace(pw_name="user"))
    args = ["--host", "node", "--port", "32123", "--task", "/s/clean", "--job", str(case.source)]
    for attempt, rid in (("2", "17"), ("1", "19")):
        assert ecflow_kill.main([*args, "--try-no", attempt, "--rid", rid]) == 3
    assert not case.kills and not case.callbacks


def test_late_file_replacement_blocks_abort(case):
    case.cancel = lambda: case.source.write_text(case.source.read_text().replace(SECRET, "replaced"))
    assert case.kill()["decision"] == "review"
    assert len(case.kills) == 1 and not case.callbacks


def test_deadline_limits_external_commands(monkeypatch):
    monkeypatch.setattr(reconcile.time, "monotonic", lambda: 12.5)
    timeouts = []

    def run(cmd, **options):
        timeouts.append(options["timeout"])
        return SimpleNamespace(stdout=b"test")

    monkeypatch.setattr(reconcile.subprocess, "run", run)
    assert reconcile.command("squeue", deadline=13) == "test"
    with pytest.raises(reconcile.Decision, match="verification-timeout"):
        reconcile.command("squeue", deadline=12)
    assert timeouts == [0.5]
