"""Conformance cases shared between vector reproduction and tests.

Each renderable case is a :class:`~takflow.jobspec.model.ResourceSpec` describing generic,
scheduler-neutral resources (``scheduler`` is left at the default so it is not
pinned in the vector — the backend is chosen by ``orvix generate --scheduler``).

The contract artifacts (``vectors/`` and ``golden/``) are **vendored read-only
from the orvix repo** (``spec/jobspec/conformance/`` there), pinned via the
``../ORVIX_VERSION`` file; do not edit them here — sync with
``scripts/sync_jobspec.py``. This module is the Python renderer harness:

- the render-stability test proves ``build_script(CASES[name])`` still
  reproduces the vendored vector byte for byte (i.e. takflow's renderer keeps
  honoring the contract's canonical vectors);
- the conformance test pipes the vendored vector through the pinned
  ``orvix generate --scheduler X`` and diffs against the vendored golden.
"""
from __future__ import annotations

from typing import Dict

from takflow.jobspec import to_orvix_directives
from takflow.jobspec.model import ResourceSpec

#: Schedulers exercised by the conformance harness.
SCHEDULERS = ("slurm", "donau", "local")

SHEBANG = "#!/bin/bash"

#: A trivial body appended after the directive block, shared by all cases.
BODY = 'echo "running ${0##*/}"\n'

#: name -> ResourceSpec. Covers the keys actually used by mcv / gfs / meso:
#: job_name, nodes, ntasks_per_node, time, queue, project, application, memory,
#: requeue.
CASES: Dict[str, ResourceSpec] = {
    "batch_job_id": ResourceSpec(output="forecast.%j.out", error="forecast.%j.err"),
    # Parallel forecast task (mcv-style).
    "fcst_parallel": ResourceSpec(
        job_name="mcv_fcst",
        nodes="24",
        ntasks_per_node="64",
        time="00:30:00",
        queue="normal",
        project="op_mcv",
        application="mcv",
        memory="25G",
        requeue=False,
    ),
    # Serial post-processing task.
    "post_serial": ResourceSpec(
        job_name="mcv_post",
        time="00:15:00",
        queue="serial",
        project="op_mcv",
        application="mcv",
    ),
    # Memory-heavy graphics task (meso-style).
    "graph_mem": ResourceSpec(
        job_name="meso_graph",
        time="01:30:00",
        queue="normal",
        project="op_meso",
        application="op_grapes_meso_3km",
        memory="70G",
        requeue=False,
    ),
    # Regression (mcv 2.5 HPC run): ecFlow-created job files may start with
    # blank line(s) before the shebang — orvix must still hoist the shebang
    # ahead of the scheduler preamble. Serial task, mcv-style short walltime.
    "serial_leading_blank": ResourceSpec(
        time="5:00",
        queue="serial",
        project="op_mcv",
        application="mcv",
    ),
}

# Raw script vectors include assignments that are intentionally not valid
# ResourceSpec inputs. Only Orvix translates them, after engine expansion.
VECTOR_NAMES = sorted(CASES.keys() | {"conditional_values", "empty_assignments"})

#: Cases whose vector starts with blank line(s) before the shebang.
LEADING_BLANK_CASES = frozenset({"serial_leading_blank"})


def build_script(spec: ResourceSpec, leading_blank: bool = False) -> str:
    """Render a full vector script (shebang + #ORVIX block + body) for ``spec``.

    ``leading_blank=True`` prepends a blank line before the shebang, mimicking
    ecFlow-created job files.
    """
    lines = [SHEBANG, *to_orvix_directives(spec), "", BODY.rstrip("\n"), ""]
    if leading_blank:
        lines.insert(0, "")
    return "\n".join(lines)


__all__ = ["SCHEDULERS", "CASES", "VECTOR_NAMES", "build_script", "SHEBANG", "BODY", "LEADING_BLANK_CASES"]
