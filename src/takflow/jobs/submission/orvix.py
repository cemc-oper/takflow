"""Submission and cancellation commands for the orvix carrier."""
from __future__ import annotations

from contextvars import ContextVar
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from takflow.flow import WorkflowEngine

# The task can override the suite's scheduler without replacing either command.
# OUTPUT_REPO_BASE is already a shell literal in the generated definition.
_DIRECT_KILL = 'orvix kill "%ECF_JOB%.info.yaml"'
RECONCILED_KILL_CMD = (
    'case "%ORVIX_SCHEDULER%" in slurm|donau) '
    'bash %OUTPUT_REPO_BASE%/utils/orvix_ecflow_kill.sh --info "%ECF_JOB%.info.yaml" '
    '--host "%ECF_HOST%" --port "%ECF_PORT%" --task "%ECF_NAME%" '
    '--try-no "%ECF_TRYNO%" --scheduler "%ORVIX_SCHEDULER%" >> "%ECF_JOB%.kill" 2>&1 ;; '
    f'local) {_DIRECT_KILL} ;; *) exit 2 ;; esac'
)
# A standalone WorkflowEngine saves a definition without installing any runtime files.
_build_kill_script = ContextVar("takflow_build_kill_script", default=False)


def orvix_job(engine: WorkflowEngine, scheduler: str) -> dict[str, str]:
    """Return the ``orvix`` carrier submission/kill commands.

    The actual resource requirements live inside the script as ``#ORVIX``
    directives.
    """
    if engine.backend_type == "ecflow":
        return {
            "ECF_JOB_CMD": 'orvix submit --scheduler "%ORVIX_SCHEDULER%" "%ECF_JOB%"',
            "ECF_KILL_CMD": RECONCILED_KILL_CMD if _build_kill_script.get() else _DIRECT_KILL,
            "ORVIX_SCHEDULER": scheduler,
        }
    # takler
    return {
        "TAKLER_SHELL_JOB_CMD": "orvix submit --scheduler {{ ORVIX_SCHEDULER | shquote }} {{ TAKLER_JOB | shquote }}",
        "TAKLER_SHELL_KILL_CMD": 'orvix kill {{ (TAKLER_JOB ~ ".info.yaml") | shquote }}',
        "ORVIX_SCHEDULER": scheduler,
    }


__all__ = ["orvix_job"]
