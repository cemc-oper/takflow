"""Check one original ecFlow/Orvix attempt after an abnormal Slurm termination.

This file can also be deployed by itself on a Linux login node with Python 3.6+
and PyYAML. Never execute a job or send a callback using a replacement attempt.
"""

import argparse
import datetime as dt
import fcntl
import json
import os
import pwd
import re
import stat
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import yaml

ABNORMAL = {
    "PREEMPTED",
    "FAILED",
    "CANCELLED",
    "TIMEOUT",
    "NODE_FAIL",
    "OUT_OF_MEMORY",
    "BOOT_FAIL",
    "DEADLINE",
}
FIELDS = "JobIDRaw,User,Cluster,JobName,State,Submit,Start,End,ElapsedRaw,NodeList,AllocNodes,WorkDir"
CODES = {"eligible": 0, "applied": 0, "skip": 0, "wait": 2, "review": 3, "failed": 4}


class Decision(Exception):
    """Carry only a public decision and fixed reason, never command output."""

    def __init__(self, decision, reason):
        super().__init__(reason)
        self.decision = decision
        self.reason = reason


def check(condition, reason, decision="review"):
    if not condition:
        raise Decision(decision, reason)


@contextmanager
def original(path, lock=False):
    """Refuse links, shared writers and credentials accessible by other users."""
    uid = os.getuid()
    check(path.is_absolute() and path.resolve() == path, "noncanonical-file")
    private = False
    for parent in path.parents:
        info = parent.stat()
        check(info.st_uid == uid and not info.st_mode & 0o022, "unsafe-directory")
        if not info.st_mode & 0o077:
            private = True
            break
    fd = os.open(str(path), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, encoding="utf-8") as stream:
        info = os.fstat(fd)
        check(
            stat.S_ISREG(info.st_mode)
            and info.st_uid == uid
            and info.st_nlink == 1
            and not info.st_mode & 0o022
            and (private or not info.st_mode & 0o077),
            "unsafe-file",
        )
        if lock:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Decision("wait", "attempt-locked") from None
        yield stream
        check(os.path.samestat(path.stat(), info), "file-replaced")


def identity(text):
    """Parse literal exports only from the generated public head, without sourcing it."""
    marker = "include takflow:ecflow/include/common/head.h"
    start, end = "# BEGIN " + marker, "# END " + marker
    check(text.count(start) == text.count(end) == 1, "missing-head")
    block = text.partition(start)[2].partition(end)[0]
    fields = re.findall(r'^export (ECF_(?:HOST|PORT|NAME|TRYNO|PASS))="([^"\r\n]+)"$', block, re.MULTILINE)
    check(len(fields) == len(dict(fields)) == 5, "invalid-head")
    return dict(fields)


def remaining(deadline, limit):
    if deadline is None:
        return limit
    seconds = deadline - time.monotonic()
    check(seconds > 0, "verification-timeout", "wait")
    return min(limit, seconds)


def command(*args, **options):
    env = os.environ.copy()
    for name in (
        "ECF_PASS",
        "ECF_NAME",
        "ECF_TRYNO",
        "ECF_RID",
        "ECF_HOST",
        "ECF_PORT",
        "ECF_NODE",
        "ECF_DENIED",
        "ECF_DEBUG",
        "ECF_HOSTFILE",
        "SLURM_TIME_FORMAT",
        "SLURM_CLUSTERS",
    ):
        env.pop(name, None)
    for name in tuple(env):
        if name.startswith(("SQUEUE_", "SACCT_")):
            env.pop(name)
    env.update(LC_ALL="C", TZ="UTC", ECF_TIMEOUT="5", ECF_ZOMBIE_TIMEOUT="5")
    env.update(options.get("child", {}))
    try:
        timeout = remaining(options.get("deadline"), options.get("timeout", 12))
        result = subprocess.run(
            args, check=True, timeout=timeout, env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
        )
    except (subprocess.SubprocessError, OSError):
        if "child" in options:
            raise Decision("failed", "callback-unconfirmed") from None
        raise Decision("wait", "query-unavailable") from None
    return result.stdout.decode().strip()


def submitted_epoch(timestamp):
    # Orvix records RFC3339 with optional fractional seconds and a local offset.
    raw = re.sub(r"\.\d+", "", timestamp).replace("Z", "+0000")
    raw = re.sub(r"([+-]\d\d):(\d\d)$", r"\1\2", raw)
    return dt.datetime.strptime(raw, "%Y-%m-%dT%H:%M:%S%z").timestamp()


def never_started(job, steps):
    # Slurm can set Start=End when cancelling a never-dispatched job.
    return (
        not steps
        and job["State"] == "CANCELLED"
        and job["AllocNodes"] == "0"
        and job["ElapsedRaw"] == "0"
        and job["NodeList"] == "None assigned"
        and job["Start"] in ("Unknown", job["End"])
    )


def verify_restarts(args, history, deadline=None):
    """Distinguish a completed requeue chain from an unrelated recycled ID."""
    for index, (next_job, _) in enumerate(history[1:]):
        previous, steps = history[index]
        # The main record can end seconds before batch cleanup and re-submission.
        next_start = next_job["End"] if next_job["Start"] == "Unknown" else next_job["Start"]
        check(
            previous["State"] in ("REQUEUED", "PREEMPTED")
            and previous["End"] <= next_job["Submit"] <= next_start <= next_job["End"]
            and all(step["End"] <= next_start for step in steps),
            "discontinuous-requeue",
        )
    # Fail closed after the controller forgets the job. Accounting alone does
    # not give us the Slurm restart count or the original batch command.
    record = command("scontrol", "show", "job", args.job_id, "-o", deadline=deadline)
    attributes = dict(item.split("=", 1) for item in record.split() if "=" in item)
    final = history[-1][0]
    check(
        attributes.get("JobId") == args.job_id
        and attributes.get("Restarts") == str(len(history) - 1)
        and attributes.get("JobName") == final["JobName"]
        and attributes.get("UserId", "").split("(")[0] == final["User"]
        and attributes.get("Command") == str(args.job) + ".submit"
        and attributes.get("SubmitTime") == final["Submit"]
        and attributes.get("JobState") == final["State"],
        "restart-mismatch",
    )


def accounting(text, args, info, name, state, deadline=None):
    history = []
    for line in text.splitlines():
        fields = line.split("|")
        check(len(fields) == len(FIELDS.split(",")), "incomplete-accounting", "wait")
        row = dict(zip(FIELDS.split(","), fields))
        check(
            row["JobIDRaw"].split(".")[0] == args.job_id and row["Cluster"] == args.cluster,
            "unexpected-accounting-id",
        )
        row["State"] = row["State"].partition(" ")[0]
        check(
            row["State"] in ABNORMAL | {"COMPLETED", "REQUEUED"}
            and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d", row["End"]),
            "unfinished-step",
            "wait",
        )
        if row["JobIDRaw"] == args.job_id:
            check(
                row["User"] == info["user"]
                and row["JobName"] == name
                and row["WorkDir"] == info["submit_dir"],
                "submission-mismatch",
            )
            history.append((row, []))
        else:
            check(history and row["State"] != "REQUEUED", "ambiguous-step", "wait")
            history[-1][1].append(row)
    check(history, "no-accounting", "wait")
    first, last = history[0][0], history[-1][0]
    stamp = dt.datetime.strptime(first["Submit"], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=dt.timezone.utc)
    check(-2 <= stamp.timestamp() - submitted_epoch(info["submitted_at"]) <= 30, "submit-time-mismatch")
    check(last["State"] != "REQUEUED", "still-requeued", "wait")
    check(last["State"] in ABNORMAL, "normal-slurm-exit")
    if len(history) > 1 or last["State"] == "PREEMPTED":
        verify_restarts(args, history, deadline)
    if state == "submitted":
        check(len(history) == 1 and never_started(*history[0]), "cannot-prove-unstarted")
    else:
        for job, steps in history:
            if job is last and len(history) > 1 and never_started(job, steps):
                continue  # Cancelled while waiting for its next restart.
            batch = [r for r in steps if r["JobIDRaw"] == args.job_id + ".batch"]
            check(len(batch) == 1, "missing-or-ambiguous-batch", "wait")
            check(
                batch[0]["State"] in ABNORMAL
                and int(job["AllocNodes"]) > 0
                and job["Start"] <= batch[0]["Start"] <= job["End"]
                and batch[0]["Start"] <= batch[0]["End"],
                "batch-state-conflict",
            )
    return last["State"]


class Attempt:
    deadline = None

    def __init__(self, args):
        self.args = args
        self.job = args.job
        self.owner = pwd.getpwuid(os.getuid()).pw_name
        self.client = ("ecflow_client", "--host=" + args.host, "--port=" + args.port)
        self.audit = {
            "task": args.task,
            "job_id": args.job_id,
            "cluster": args.cluster,
            "apply": args.apply,
            "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }

    def request(self, *args, **options):
        return command(*args, deadline=self.deadline, **options)

    def query(self, variable=None):
        if variable:
            return self.request(*self.client, "--query", "variable", self.args.task + ":" + variable)
        return self.request(*self.client, "--query", "state", self.args.task)

    def read_info(self):
        with original(Path(str(self.job) + ".info.yaml")) as record:
            return yaml.load(record, Loader=yaml.BaseLoader)

    def snapshot(self):
        args = self.args
        info = self.read_info()
        generated = Path(str(self.job) + ".submit")
        check(
            info["scheduler"] == "slurm"
            and info["cluster"] == args.cluster
            and info["user"] == self.owner
            and info["job_id"] == args.job_id
            and info["script_source"] == str(self.job)
            and info["script_generated"] == str(generated),
            "orvix-mismatch",
        )
        with original(self.job) as source, original(generated) as submit:
            values = identity(source.read())
            script = submit.read()
            check(identity(script) == values, "script-mismatch")
        attempt = values["ECF_TRYNO"]
        check(
            values["ECF_NAME"] == args.task
            and values["ECF_HOST"] == args.host
            and values["ECF_PORT"] == args.port
            and re.fullmatch(r"[1-9]\d*", attempt)
            and str(self.job).endswith(args.task + ".job" + attempt),
            "job-mismatch",
        )
        self.audit["try"] = attempt
        names = re.findall(r"^#SBATCH --job-name=(\S+)$", script, re.MULTILINE)
        check(len(names) == 1, "ambiguous-job-name")
        return values, info, names[0]

    def live_identity(self, values):
        state = self.query()
        self.audit["state"] = (
            state if state in ("complete", "aborted", "queued", "active", "submitted") else "unknown"
        )
        if state in ("complete", "aborted", "queued"):
            raise Decision("skip", "inactive-task")
        check(state in ("active", "submitted"), "unknown-task", "wait")
        check(
            self.query("ECF_JOB") == str(self.job)
            and self.query("ECF_TRYNO") == values["ECF_TRYNO"]
            and self.query("ECF_RID") == (self.args.job_id if state == "active" else ""),
            "attempt-changed",
        )
        return state

    def check_cluster(self):
        config = self.request("scontrol", "show", "config")
        clusters = re.findall(r"^ClusterName\s*=\s*(\S+)", config, re.MULTILINE)
        check(clusters == [self.args.cluster], "wrong-cluster")

    def queued(self):
        queue = self.request("squeue", "-h", "-u", self.owner, "-o", "%i")
        return self.args.job_id in queue.split()

    def scheduler(self, info, name, state):
        self.check_cluster()
        rows = self.request("sacct", "-D", "-n", "-P", "-j", self.args.job_id, "-o", FIELDS)
        check(not self.queued(), "still-queued", "wait")
        result = accounting(rows, self.args, info, name, state, self.deadline)
        self.audit["slurm"] = result
        return rows

    def evaluate(self):
        with original(self.job, lock=self.args.apply) as guard:
            return self.reconcile(guard, self.snapshot())

    def reconcile(self, guard, snapshot):
        """Check and optionally abort the attempt captured under the original file lock."""
        values, info, name = snapshot
        state = self.live_identity(values)
        rows = self.scheduler(info, name, state)
        # No callback on a moving accounting record or changed job, even if the ID was reused.
        time.sleep(remaining(self.deadline, 2))
        check(self.scheduler(info, name, state) == rows, "accounting-changed", "wait")
        check(self.snapshot() == (values, info, name), "attempt-files-changed")
        check(os.path.samestat(os.fstat(guard.fileno()), self.job.stat()), "file-replaced")
        check(self.live_identity(values) == state, "state-changed")
        # Compare in memory only. Use the original file's credential for the child command.
        check(self.query("ECF_PASS") == values["ECF_PASS"], "obsolete-credential")
        if not self.args.apply:
            return "eligible", "abnormal-terminal"
        child = dict(values, ECF_RID=self.args.job_id if state == "active" else "")
        self.request("ecflow_client", "--abort=slurm-" + self.audit["slurm"], child=child)
        # A server may acknowledge a stale child without changing the task.
        # A new attempt, on the other hand, may already have been scheduled.
        try:
            after = self.query()
            number = self.query("ECF_TRYNO") if after != "aborted" else ""
            advanced = (
                after in ("queued", "submitted", "active", "complete")
                and number.isdecimal()
                and int(number) > int(values["ECF_TRYNO"])
            )
        except Decision:
            raise Decision("failed", "callback-unconfirmed") from None
        check(after == "aborted" or advanced, "callback-unconfirmed", "failed")
        self.audit["after"] = "new-attempt" if advanced else "aborted"
        return "applied", "child-abort"

    def run(self):
        try:
            decision, reason = self.evaluate()
        except Decision as exc:
            decision, reason = exc.decision, exc.reason
        except (
            OSError,
            KeyError,
            ValueError,
            TypeError,
            AttributeError,
            RuntimeError,
            OverflowError,
            yaml.YAMLError,
        ):
            # Never print command output, YAML excerpts or the generated script.
            decision, reason = "review", "unreadable-evidence"
        return dict(self.audit, decision=decision, reason=reason)


def target_parser(description):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--job", type=Path, required=True, help="Absolute path to the original ECF_JOB")
    for name in ("host", "port", "task"):
        parser.add_argument("--" + name, required=True)
    return parser


def valid_target(args):
    return (
        re.fullmatch(r"[1-9]\d{0,4}", args.port)
        and 0 < int(args.port) <= 65535
        and re.fullmatch(r"[A-Za-z0-9_.-]+", args.host)
        and re.fullmatch(r"(?:/[A-Za-z0-9_][A-Za-z0-9_.-]*)+", args.task)
    )


def valid_job(cluster, job_id):
    return re.fullmatch(r"[1-9]\d*", job_id) and re.fullmatch(r"[A-Za-z0-9_.-]+", cluster)


def main(argv=None):
    parser = target_parser(__doc__)
    for name in ("cluster", "job-id"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument(
        "--apply", action="store_true", help="Send an authenticated abort if still eligible"
    )
    args = parser.parse_args(argv)
    if not valid_target(args) or not valid_job(args.cluster, args.job_id):
        parser.error("Invalid Slurm or ecFlow identity")
    audit = Attempt(args).run()
    print(json.dumps(audit, sort_keys=True))
    return CODES[audit["decision"]]


if __name__ == "__main__":
    sys.exit(main())
