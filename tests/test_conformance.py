"""Conformance tests: takflow-rendered #ORVIX scripts vs orvix output.

The contract artifacts (``vectors/`` and ``golden/``) are vendored read-only
from the orvix repo, pinned via ``src/takflow/spec/jobspec/ORVIX_VERSION``
(CI verifies the vendored copy matches orvix @ that pin). The two test layers
are the consumer-side acceptance gate:

  1. render stability — ``build_script(CASES[name])`` must reproduce the model-backed
     vendored ``vectors/<name>.sh`` byte for byte (takflow's renderer still
     honors the contract's canonical vectors);
  2. translation conformance — the pinned ``orvix generate --scheduler X``
     on the vendored vector must equal the vendored
     ``golden/X/<name>.submit``.

Requires an ``orvix`` binary (``ORVIX_BIN`` env var or on ``PATH``) for layer 2;
CI builds it from the pinned ref. If none is found, the orvix-dependent tests
are skipped (not failed) so the suite still runs in environments without orvix.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from takflow.spec.jobspec.conformance import (
    CASES,
    LEADING_BLANK_CASES,
    SCHEDULERS,
    VECTOR_NAMES,
    build_script,
)

HERE = Path(__file__).resolve()
CONF_DIR = (
    HERE.parents[1]
    / "src" / "takflow" / "spec" / "jobspec" / "conformance"
)
VECTORS_DIR = CONF_DIR / "vectors"
GOLDEN_DIR = CONF_DIR / "golden"


def _find_orvix() -> str | None:
    return os.environ.get("ORVIX_BIN") or shutil.which("orvix")


orvix_required = pytest.mark.skipif(
    _find_orvix() is None,
    reason="orvix binary not found (set ORVIX_BIN or add to PATH)",
)

def test_all_contract_vectors_are_exercised():
    assert VECTOR_NAMES == sorted(p.stem for p in VECTORS_DIR.glob("*.sh"))


@pytest.mark.parametrize("name", sorted(CASES))
def test_rendered_script_matches_committed_vector(name):
    """The committed vector must equal what build_script() produces now."""
    committed = (VECTORS_DIR / f"{name}.sh").read_text(encoding="utf-8")
    assert build_script(CASES[name], leading_blank=name in LEADING_BLANK_CASES) == committed


@orvix_required
@pytest.mark.parametrize("requeue", [None, False, True])
def test_public_slurm_header_matches_orvix_conversion(tmp_path, requeue):
    from takflow.jobs.headers import render_orvix_resource_block, render_slurm_resource_block

    fields = dict(job_type="parallel", queue="qc", nodes=3, ntasks_per_node=11, memory="48G",
                  time="02:37:00", project="weather", application="forecast group", job_name="model check",
                  output="/log path/%j.out", error="/log path/%j.err", exclusive=True, requeue=requeue)
    src = tmp_path / "orvix.job"
    src.write_text("#!/bin/bash\n" + render_orvix_resource_block(**fields) + "\nset -e\n")
    native = tmp_path / "native.job"
    native.write_text("#!/bin/bash\n" + render_slurm_resource_block(**fields) + "\nset -e\n")
    submit = tmp_path / "converted.submit"
    subprocess.run([_find_orvix(), "generate", "--scheduler", "slurm", "--output-script", submit, src],
                   check=True, capture_output=True)
    policies = [line for line in src.read_text().splitlines() if line.startswith("#ORVIX requeue=")]
    assert policies == ([] if requeue is None else [f"#ORVIX requeue={str(requeue).lower()}"])
    direct = [line for line in native.read_text().splitlines() if line.startswith("#SBATCH ")]
    assert direct == [line for line in submit.read_text().splitlines() if line.startswith("#SBATCH ")]
    assert len(direct) == len(set(direct)) == 11 + int(requeue is False)
    assert direct.count("#SBATCH --no-requeue") == int(requeue is False)
    assert "#SBATCH --requeue" not in direct


@orvix_required
@pytest.mark.parametrize("scheduler", SCHEDULERS)
@pytest.mark.parametrize("name", VECTOR_NAMES)
def test_orvix_generate_matches_golden(name, scheduler):
    orvix = _find_orvix()
    vector = VECTORS_DIR / f"{name}.sh"
    golden = (GOLDEN_DIR / scheduler / f"{name}.submit").read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "out.submit"
        proc = subprocess.run(
            [orvix, "generate", "--scheduler", scheduler,
             "--output-script", str(out), str(vector)],
            capture_output=True, text=True,
        )
        assert proc.returncode == 0, proc.stderr
        produced = out.read_text(encoding="utf-8")
    assert produced == golden, (
        f"orvix output drifted from golden for {name}/{scheduler}.\n"
        f"--- golden ---\n{golden}\n--- produced ---\n{produced}"
    )
