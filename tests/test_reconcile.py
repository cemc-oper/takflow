"""A child abort requires evidence for the same submission in all three systems."""

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from takflow.jobs import reconcile

SECRET = "synthetic-original-credential"
TIME = "2026-12-21T05:37:10"
END = "2026-12-21T05:37:15"
MAIN = f"17|user|lab|clean|FAILED|{TIME}|{TIME}|{END}|5|n01|1|/work"
BATCH = f"17.batch||lab|batch|CANCELLED|{TIME}|{TIME}|{END}|5|n01|1|"
EXTERN = BATCH.replace("batch", "extern").replace("CANCELLED", "COMPLETED")
PENDING = f"17|user|lab|clean|CANCELLED by 101|{TIME}|{END}|{END}|0|None assigned|0|/work"


class Simulation:
    def __init__(self, root):
        job = root / "s/clean.job1"
        job.parent.mkdir(mode=0o700)
        self.args = SimpleNamespace(
            job=job, task="/s/clean", cluster="lab", host="node", port="32123", job_id="17", apply=True
        )
        self.source = job
        self.submit = Path(str(job) + ".submit")
        self.record = Path(str(job) + ".info.yaml")
        self.vars = {
            "ECF_HOST": "node",
            "ECF_PORT": "32123",
            "ECF_NAME": "/s/clean",
            "ECF_TRYNO": "1",
            "ECF_PASS": SECRET,
        }
        head = "# BEGIN include takflow:ecflow/include/common/head.h\n"
        head += "".join(f'export {k}="{v}"\n' for k, v in self.vars.items())
        head += "# END include takflow:ecflow/include/common/head.h\nexit 99\n"
        job.write_text(head)
        self.submit.write_text("#SBATCH --job-name=clean\n" + head)
        self.vars.update(ECF_JOB=str(job), ECF_RID="17")
        self.info = {
            "user": "user",
            "cluster": "lab",
            "job_id": "17",
            "script_source": str(job),
            "script_generated": str(self.submit),
            "scheduler": "slurm",
            "submit_dir": "/work",
            "submitted_at": "2026-12-21T13:37:10.234567846+08:00",
        }
        self.record.write_text(yaml.safe_dump(self.info))
        self.state = "active"
        self.cluster = "lab"
        self.rows = [MAIN, BATCH, EXTERN]
        self.queue = ""
        self.callbacks = []
        self.fail = False

    def command(self, *cmd, **kwargs):
        assert SECRET not in " ".join(cmd)
        if cmd[0] == "squeue":
            return self.queue
        if cmd[0] == "scontrol":
            if "job" in cmd:
                return getattr(self, "controller", "")
            return "ClusterName = " + self.cluster
        if cmd[0] == "sacct":
            assert "-D" in cmd
            return "\n".join(self.rows)
        assert cmd[0] == "ecflow_client"
        if "--query" in cmd:
            return self.state if cmd[-2] == "state" else self.vars[cmd[-1].split(":")[1]]
        self.callbacks.append((cmd, kwargs["child"]))
        if self.fail:
            raise reconcile.Decision("failed", "callback-unconfirmed")
        self.state = "aborted"

    def run(self):
        attempt = reconcile.Attempt(self.args)
        attempt.owner = "user"
        result = attempt.run()
        assert SECRET not in json.dumps(result)
        return result["decision"], result["reason"]


@pytest.fixture
def sim(tmp_path, monkeypatch):
    sim = Simulation(tmp_path)
    monkeypatch.setattr(reconcile, "command", sim.command)
    monkeypatch.setattr(reconcile.time, "sleep", lambda _: None)
    return sim


@pytest.mark.parametrize("submitted", [False, True])
def test_only_matching_attempt_can_abort_once(sim, submitted):
    if submitted:
        sim.rows = [PENDING]
        sim.vars["ECF_RID"] = ""
        sim.state = "submitted"
    sim.args.apply = False
    assert sim.run()[0] == "eligible"
    assert not sim.callbacks
    sim.args.apply = True
    assert sim.run()[0] == "applied"
    assert sim.run()[0] == "skip"
    ((cmd, env),) = sim.callbacks
    assert cmd == ("ecflow_client", "--abort=slurm-" + ("CANCELLED" if submitted else "FAILED"))
    assert env["ECF_RID"] == sim.vars["ECF_RID"]
    assert env["ECF_PASS"] == SECRET
    assert "ECF_JOB" not in env


@pytest.mark.parametrize(
    ("rows", "decision"),
    [
        ([], "wait"),
        ([MAIN], "wait"),
        ([MAIN, BATCH.replace(END, "Unknown")], "wait"),
        ([MAIN, BATCH, EXTERN.replace("COMPLETED", "COMPLETING")], "wait"),
        ([MAIN, BATCH, EXTERN.replace("extern", "0").replace("COMPLETED", "RUNNING")], "wait"),
        ([MAIN.replace("FAILED", "REQUEUED"), BATCH], "wait"),
        ([MAIN, MAIN, BATCH], "review"),
        ([MAIN.replace("clean", "other"), BATCH], "review"),
        ([MAIN.replace("user", "someone"), BATCH], "review"),
        ([MAIN.replace("lab", "other"), BATCH], "review"),
        ([MAIN.replace("/work", "/other"), BATCH], "review"),
        ([MAIN.replace(TIME, "2026-12-20T05:37:10"), BATCH], "review"),
        ([MAIN.replace("FAILED", "COMPLETED"), BATCH], "review"),
        ([MAIN, BATCH.replace("CANCELLED", "COMPLETED")], "review"),
    ],
)
def test_ambiguous_or_incomplete_accounting(sim, rows, decision):
    sim.rows = rows
    assert sim.run()[0] == decision
    assert not sim.callbacks


@pytest.mark.parametrize(
    "rows",
    [
        [PENDING, BATCH],
        [MAIN],
        [PENDING.replace("None assigned", "n01")],
        [PENDING.replace("|0|/work", "|1|/work")],
    ],
)
def test_submitted_requires_no_allocation(sim, rows):
    sim.state = "submitted"
    sim.vars["ECF_RID"] = ""
    sim.rows = rows
    assert sim.run() == ("review", "cannot-prove-unstarted")
    assert not sim.callbacks


@pytest.mark.parametrize("state", ["complete", "aborted", "queued", "unknown"])
def test_skip_terminal_states_and_wait_for_unknown(sim, state):
    sim.state = state
    assert sim.run()[0] == ("wait" if state == "unknown" else "skip")
    assert not sim.callbacks


@pytest.mark.parametrize("key", ["ECF_TRYNO", "ECF_JOB", "ECF_RID", "ECF_PASS"])
def test_attempt_replaced_during_check(sim, monkeypatch, key):
    monkeypatch.setattr(reconcile.time, "sleep", lambda _: sim.vars.update({key: "new"}))
    assert sim.run()[0] == "review"
    assert not sim.callbacks


@pytest.mark.parametrize(
    "key", ["script_generated", "script_source", "user", "cluster", "job_id", "scheduler"]
)
def test_orvix_mismatch(sim, key):
    sim.info[key] = "other"
    sim.record.write_text(yaml.safe_dump(sim.info))
    assert sim.run() == ("review", "orvix-mismatch")
    assert not sim.callbacks


def test_in_queue_stale_account_or_changed_cluster(sim, monkeypatch):
    sim.cluster = "other"
    assert sim.run()[1] == "wrong-cluster"
    sim.cluster = "lab"
    sim.queue = "17\n18"
    assert sim.run()[1] == "still-queued"
    sim.queue = ""
    monkeypatch.setattr(reconcile.time, "sleep", lambda _: sim.rows.append(EXTERN.replace("extern", "0")))
    assert sim.run()[1] == "accounting-changed"
    assert not sim.callbacks


def test_unsafe_and_changed_files(sim):
    sim.submit.chmod(0o666)
    assert sim.run()[1] == "unsafe-file"
    sim.submit.chmod(0o600)
    sim.submit.write_text(sim.submit.read_text().replace(SECRET, "changed"))
    assert sim.run()[1] == "script-mismatch"
    sim.submit.unlink()
    sim.submit.symlink_to(sim.source)
    assert sim.run()[1] == "noncanonical-file"
    assert not sim.callbacks


def test_callback_failure_and_lock_contention(sim):
    with reconcile.original(sim.source, lock=True):
        assert sim.run() == ("wait", "attempt-locked")
    sim.fail = True
    assert sim.run() == ("failed", "callback-unconfirmed")
    assert len(sim.callbacks) == 1
    assert sim.state == "active"


def test_command_does_not_leak_child_context(monkeypatch):
    monkeypatch.setenv("ECF_PASS", SECRET)
    monkeypatch.setenv("SQUEUE_STATES", "running")
    monkeypatch.setenv("SLURM_CLUSTERS", "foreign")

    def run(cmd, **options):
        assert not {"ECF_PASS", "SQUEUE_STATES", "SLURM_CLUSTERS"} & set(options["env"])
        assert options["stderr"] == reconcile.subprocess.DEVNULL
        assert options["timeout"] > 0
        raise OSError(SECRET)

    monkeypatch.setattr(reconcile.subprocess, "run", run)
    with pytest.raises(reconcile.Decision, match="query-unavailable"):
        reconcile.command("squeue")
    assert os.environ["ECF_PASS"] == SECRET


@pytest.mark.parametrize(
    ("after", "attempt", "decision"),
    [
        ("active", "1", "failed"),
        ("submitted", "2", "applied"),
        ("unknown", "", "failed"),
    ],
)
def test_confirm_child_response(sim, monkeypatch, after, attempt, decision):
    def command(*args, **kwargs):
        result = sim.command(*args, **kwargs)
        if "child" in kwargs:
            sim.state = after
            sim.vars["ECF_TRYNO"] = attempt
        return result

    monkeypatch.setattr(reconcile, "command", command)
    assert sim.run()[0] == decision
    assert len(sim.callbacks) == 1


def test_cli_defaults_to_read_only(sim, monkeypatch, capsys):
    monkeypatch.setattr(reconcile.pwd, "getpwuid", lambda uid: SimpleNamespace(pw_name="user"))
    assert (
        reconcile.main(
            [
                "--cluster",
                "lab",
                "--job",
                str(sim.source),
                "--task",
                "/s/clean",
                "--job-id",
                "17",
                "--host",
                "node",
                "--port",
                "32123",
            ]
        )
        == 0
    )
    raw = capsys.readouterr().out
    assert SECRET not in raw
    assert json.loads(raw)["decision"] == "eligible"
    assert not sim.callbacks


@pytest.mark.parametrize("final", ["running-cancel", "pending-cancel", "preempted"])
def test_confirmed_terminal_after_requeue_or_preemption(sim, final):
    sim.controller = f"JobId=17 JobName=clean UserId=user(7) Command={sim.submit}"
    if final == "preempted":
        sim.rows = [MAIN.replace("FAILED", "PREEMPTED"), BATCH]
        sim.controller += f" Restarts=0 JobState=PREEMPTED SubmitTime={TIME}"
    else:
        sim.rows = [MAIN.replace("FAILED", "REQUEUED"), BATCH, EXTERN]
        sim.controller += f" Restarts=1 JobState=CANCELLED SubmitTime={END}"
        if final == "pending-cancel":
            sim.rows.append(PENDING.replace(TIME, END))
        else:
            sim.rows.extend(
                [
                    MAIN.replace("FAILED", "CANCELLED").replace(TIME, END),
                    BATCH.replace(TIME, END),
                ]
            )
    assert sim.run()[0] == "applied"
    assert sim.run()[0] == "skip"
    assert len(sim.callbacks) == 1


@pytest.mark.parametrize(
    "change",
    [
        "Restarts=0",
        "JobState=RUNNING",
        "Command=/other",
        "JobId=18",
        "UserId=other",
        "JobName=other",
        "SubmitTime=other",
    ],
)
def test_requeue_requires_same_controller_record(sim, change):
    sim.rows = [MAIN.replace("FAILED", "REQUEUED"), BATCH, PENDING.replace(TIME, END)]
    sim.controller = f"JobId=17 JobName=clean UserId=user(7) Command={sim.submit} Restarts=1 JobState=CANCELLED SubmitTime={END} {change}"
    assert sim.run() == ("review", "restart-mismatch")
    assert not sim.callbacks


def test_reject_discontinuous_requeues_or_unfinished_older_steps(sim):
    sim.rows = [MAIN.replace("FAILED", "REQUEUED"), BATCH, PENDING]
    assert sim.run()[1] == "discontinuous-requeue"
    sim.rows[1] = BATCH.replace(END, "Unknown")
    assert sim.run() == ("wait", "unfinished-step")
    assert not sim.callbacks


def test_requeue_can_be_submitted_after_old_batch_finishes(sim):
    cleanup = "2026-12-21T05:37:17"
    submit = "2026-12-21T05:37:18"
    start = "2026-12-21T05:39:19"
    finish = "2026-12-21T05:39:20"
    sim.controller = f"JobId=17 JobName=clean UserId=user(7) Command={sim.submit} Restarts=1 JobState=CANCELLED SubmitTime={submit}"
    sim.rows = [
        MAIN.replace("FAILED", "REQUEUED"),
        BATCH.replace(END, cleanup),
        EXTERN,
        MAIN.replace("FAILED", "CANCELLED")
        .replace(TIME, submit, 1)
        .replace(TIME, start)
        .replace(END, finish),
        BATCH.replace(TIME, start).replace(END, finish),
    ]
    sim.args.apply = False
    assert sim.run()[0] == "eligible"
    sim.rows[1] = BATCH.replace(END, finish)
    assert sim.run() == ("review", "discontinuous-requeue")
