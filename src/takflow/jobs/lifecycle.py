"""Bind generated business invocations to TakFlow's public Slurm lifecycle."""
from __future__ import annotations

import re
from importlib.resources import files
from pathlib import Path


_HEAD = re.compile(r"^%include <common/head\.h>$", re.MULTILINE)
_TAIL = re.compile(r"^%include <common/tail\.h>$", re.MULTILINE)
_REQUEUE = "%include <common/slurm_requeue.h>"
_MPI = "%include <common/slurm_mpi.h>"
_CALL = re.compile(r"\0takflow:call:(\d+)\0")


def public_slurm_lifecycle(config, output: Path) -> bool:
    """A custom head or tail owns its traps. Do not combine two lifecycle implementations."""
    workload = config.workload
    if (config.workflow_mode != "ecflow" or workload.workload_type != "slurm"
            or workload.submit_carrier != "orvix" or workload.scheduler != "slurm"):
        return False
    common = "ecflow/include/common"
    public = files("takflow").joinpath("resources", common)
    for name in ("head.h", "tail.h"):
        path = output / common / name
        if not path.is_file() or path.read_bytes() != public.joinpath(name).read_bytes():
            return False
    return True


class SlurmLifecycle:
    """One Jinja render, including its nested resource and script templates."""

    def __init__(self):
        self.resources: list[tuple[str, str]] = []
        self.calls: list[str] = []

    def invocation(self, command: str) -> str:
        # Keep inline scripts opaque. Never interpret their contents as a job header,
        # an ecFlow include or a second invocation when deciding how to run them.
        self.calls.append(command)
        # Preserve the invocation's final newline even when a following Jinja
        # tag strips the template whitespace before a public include.
        return f"\0takflow:call:{len(self.calls) - 1}\0\n"

    def render(self, text: str) -> str:
        if not self.calls:
            return text
        # Native includes resolve after the task has inherited its scheduler. A
        # Local task may share its template with a Slurm task in the same suite.
        heads = list(_HEAD.finditer(text))
        tails = list(_TAIL.finditer(text))
        managed = (
            self.resources in ([("slurm", "serial")], [("slurm", "parallel")])
            and len(heads) == 1 and tails
            and "#ORVIX scheduler=slurm" in text[:heads[0].start()].splitlines()
            and heads[0].end() < text.find("\0takflow:call:")
            and text.rfind("\0takflow:call:") < tails[-1].start()
        )
        if managed:
            before, after = text[:heads[0].start()], text[heads[0].start():]
            required = [_REQUEUE]
            if self.resources[0][1] == "parallel":
                required.append(_MPI)
            missing = [line for line in required if line not in before.splitlines()]
            if missing:
                guard = ['if [ "%ORVIX_SCHEDULER:slurm%" = slurm ]; then', *missing, "fi"]
                text = before + "\n".join(guard) + "\n" + after

        def expand(match: re.Match[str]) -> str:
            command = self.calls[int(match[1])]
            if not managed:
                return f"(\n:\n{command}\n)"
            return (
                "%include <common/invoke-%ORVIX_SCHEDULER:slurm%.h>\n"
                f"{command}\n"
                "%include <common/wait-%ORVIX_SCHEDULER:slurm%.h>"
            )

        return _CALL.sub(expand, text)
