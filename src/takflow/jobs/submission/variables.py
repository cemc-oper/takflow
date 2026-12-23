"""Shared resource variables for node declarations and job headers."""
from __future__ import annotations

import re
from collections.abc import Mapping
from typing import TYPE_CHECKING

from takflow.checks import GenerationCheckReport
from takflow.flow import NodeType
from takflow.jobspec import TaskResource

if TYPE_CHECKING:
    from takflow.config import BaseWorkflowConfig, SlurmWorkload
    from takflow.flow import Node

RESOURCE_VARIABLES = {
    "job_name": "JOB_NAME",
    "output": "JOB_OUTPUT",
    "error": "JOB_ERROR",
    "nodes": "NODES",
    "ntasks_per_node": "TASKS_PER_NODE",
    "time": "WALLTIME",
    "queue": "QUEUE",
    "project": "WCKEY",
    "application": "APPLICATION",
    "memory": "MEMORY",
    "requeue": "REQUEUE",
}

WORKFLOW_LOG_DEFAULTS = {
    "ecflow": {"output": "%ECF_JOBOUT%", "error": "%ECF_JOBOUT%.err"},
    "takler": {"output": "{{ TAKLER_JOBOUT }}", "error": "{{ TAKLER_JOBOUT }}.err"},
}


def workflow_log_variables(config: BaseWorkflowConfig) -> dict[str, str]:
    """Default log variables for workflows with scheduled resource declarations."""
    # Local workloads can supply their log paths directly in job templates.
    if config.workload.workload_type != "slurm":
        return {}
    defaults = WORKFLOW_LOG_DEFAULTS.get(config.workflow_mode, {})
    return {RESOURCE_VARIABLES[field]: value for field, value in defaults.items()}


# Do not consume the next placeholder's opening percent in %A_%a or %j%j.
_ECFLOW_LOG_TOKEN = re.compile(r"(%(?![aAbBJjNnstuXx]_*%)[A-Za-z_][A-Za-z0-9_]*(?::[^%]*)?%)|%")


def ecflow_log_value(value: str) -> str:
    """Keep named ecFlow references and pass Slurm filename patterns through job creation."""
    return _ECFLOW_LOG_TOKEN.sub(lambda match: match[1] or "%%", value)


def ecflow_resource_variables(
    variables: Mapping[str, str | int | float | bool | None],
) -> dict[str, str | int | float | bool]:
    """Encode scalar node edits for native ecFlow variable substitution."""
    edits = {name: value for name, value in variables.items() if value is not None}
    if isinstance(edits.get("REQUEUE"), bool):
        edits["REQUEUE"] = str(edits["REQUEUE"]).lower()
    for name in ("JOB_OUTPUT", "JOB_ERROR"):
        if name in edits:
            edits[name] = ecflow_log_value(str(edits[name]))
    return edits


def check_ecflow_requeue(task: Node, variables: Mapping[str, str]) -> None:
    """Report the declaring scope and affected Slurm task, including raw node edits."""
    if "REQUEUE" not in variables:
        return
    if (variables.get("ORVIX_SCHEDULER") != "slurm"
            and not variables.get("ECF_JOB_CMD", "").startswith("slsubmit6 ")):
        return
    # A false task override must not hide an obsolete suite or family policy.
    source = task
    while source is not None:
        if source.raw._variables.get("REQUEUE", "").strip().lower() not in ("", "false", "0", "no", "off"):
            GenerationCheckReport().fail(
                "GEN_SLURM_REQUEUE", "definition.save", task.path,
                f"REQUEUE declared at {source.path} conflicts with ecFlow retries. Set it to false or remove it.",
            )
        source = source.parent


def set_resource_variables(
    node: Node, resource: TaskResource, *, project: str | None = None,
    application: str | None = None,
) -> None:
    """Declare the supplied values here. Omitted values remain inheritable.

    Pass a local declaration, not the result of compiling a task against its
    workload. The caller chooses the scope, including equal-valued overrides.
    """
    values = resource.model_dump(include=set(RESOURCE_VARIABLES), exclude_none=True)
    if resource.job_type == "serial":
        values.pop("nodes", None)
        values.pop("ntasks_per_node", None)
    values.update(project=project, application=application)
    node.add_variables({RESOURCE_VARIABLES[field]: value for field, value in values.items()
                        if value is not None})


def configure_slurm_node(node: Node, workload: SlurmWorkload, resource: TaskResource | None,
                         commands: dict[str, str]) -> None:
    """Install a carrier at its scope, or declare resources for an inherited job."""
    if resource is None or node.node_type == NodeType.SUITE:
        node.add_variables(commands)
        set_resource_variables(node, TaskResource(queue=workload.default_serial_queue),
                               project=workload.project, application=workload.application)
    if resource is None:
        return

    # The combined job-type API selects the parallel queue on a mixed suite.
    # A homogeneous family can use set_resource_variables at either level.
    if resource.job_type == "parallel" and resource.queue is None:
        resource = resource.model_copy(update={"queue": workload.default_parallel_queue})
    set_resource_variables(node, resource)


__all__ = ["ecflow_resource_variables", "set_resource_variables"]
