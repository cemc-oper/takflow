#!/usr/bin/env python3
"""Cancel one serial ecFlow/Orvix Slurm attempt and reconcile missing callbacks."""

import json
import os
import re
import sys
import time

if __package__:
    from . import reconcile
else:
    import reconcile  # The build ships both scripts together under utils/ecflow.


class Kill(reconcile.Attempt):
    """Hold the same lock as manual reconciliation, including during cancellation."""

    def progress(self, phase, **extra):
        print(json.dumps(dict(self.audit, phase=phase, **extra), sort_keys=True), flush=True)

    def target(self, guard):
        args = self.args
        info = self.read_info()
        reconcile.check(reconcile.valid_job(info["cluster"], info["job_id"]), "invalid-job")
        args.cluster, args.job_id = info["cluster"], info["job_id"]
        self.audit.update(cluster=args.cluster, job_id=args.job_id)
        snapshot = self.snapshot()
        values, record, name = snapshot
        reconcile.check(
            record == info and values["ECF_TRYNO"] == args.try_no and args.rid in ("", args.job_id),
            "attempt-changed",
        )
        self.live_identity(values)
        self.check_cluster()
        queued = self.queued()
        if queued:
            # Guard against a reused Slurm ID before signalling a live job.
            job = self.request("scontrol", "show", "job", args.job_id, "-o")
            fields = dict(item.split("=", 1) for item in job.split() if "=" in item)
            reconcile.check(
                fields.get("JobId") == args.job_id
                and fields.get("UserId", "").split("(")[0] == self.owner
                and fields.get("JobName") == name
                and " Command=" + str(self.job) + ".submit " in " " + job + " ",
                "controller-mismatch",
            )
        reconcile.check(self.query("ECF_PASS") == values["ECF_PASS"], "obsolete-credential")
        reconcile.check(os.path.samestat(os.fstat(guard.fileno()), self.job.stat()), "file-replaced")
        reconcile.check(self.read_info() == record, "attempt-files-changed")
        return snapshot, queued

    def evaluate(self):
        with reconcile.original(self.job, lock=True) as guard:
            snapshot, verified_live = self.target(guard)
            self.progress("cancelling")
            try:
                # Orvix has its own grace period. Never retry the cancellation in the poll loop.
                self.request("orvix", "kill", str(self.job) + ".info.yaml", timeout=75)
            except reconcile.Decision:
                raise reconcile.Decision("failed", "cancel-failed") from None

            self.deadline = time.monotonic() + 45
            last_reason = None
            while True:
                try:
                    return self.reconcile(guard, snapshot)
                except reconcile.Decision as exc:
                    # A fresh sacct row can still contain placeholder submission fields.
                    # Only wait for it if scontrol identified this job before cancellation.
                    settling = verified_live and exc.reason == "submission-mismatch"
                    if exc.decision != "wait" and not settling:
                        raise
                    if exc.reason != last_reason:
                        self.progress("waiting", reason=exc.reason)
                        last_reason = exc.reason
                    time.sleep(reconcile.remaining(self.deadline, 2))
                    if time.monotonic() >= self.deadline:
                        raise


def main(argv=None):
    parser = reconcile.target_parser(__doc__)
    parser.add_argument("--try-no", required=True)
    parser.add_argument("--rid", required=True, help="Empty before the first init")
    parser.set_defaults(job_id=None, cluster=None, apply=True)
    args = parser.parse_args(argv)
    if not reconcile.valid_target(args) or not re.fullmatch(r"[1-9]\d*", args.try_no):
        parser.error("Invalid ecFlow identity")
    result = Kill(args).run()
    print(json.dumps(result, sort_keys=True))
    if result["reason"] == "attempt-locked":
        return 0
    return reconcile.CODES[result["decision"]]


if __name__ == "__main__":
    sys.exit(main())
