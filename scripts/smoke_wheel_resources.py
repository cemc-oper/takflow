#!/usr/bin/env python3
"""Smoke-test packaged resources and generation from an installed takflow wheel."""
from __future__ import annotations

import importlib.util
from importlib.resources import files
from pathlib import Path
import re
import tempfile

import takflow
import takflow.flow.backends.ecflow  # noqa: F401
import takflow.flow.backends.takler  # noqa: F401
from takflow.application import Application, ApplicationBrand
from takflow.build import build, run_stage
from takflow.checks import GenerationCheckError, GenerationCheckReport, check_definition_output
from takflow.config import BaseWorkflowConfig, load_validated_config, validate_config
from takflow.flow.generate import generate_workflow
from takflow.spec.jobspec import contract_version, schema_keys, schema_path
from takflow.spec.jobspec.conformance import (
    CASES,
    LEADING_BLANK_CASES,
    SCHEDULERS,
    VECTOR_NAMES,
    build_script,
)
from _wheel_smoke import check_installed_package


def main() -> None:
    check_installed_package(takflow, "takflow")
    for dependency in ("takler", "ecflow"):
        if importlib.util.find_spec(dependency) is not None:
            raise SystemExit(f"wheel smoke requires a clean environment without {dependency}")

    root = files("takflow.spec.jobspec")
    vectors = [f"conformance/vectors/{name}.sh" for name in VECTOR_NAMES]
    goldens = [
        f"conformance/golden/{scheduler}/{name}.submit"
        for scheduler in SCHEDULERS
        for name in VECTOR_NAMES
    ]
    required = [
        "jobspec.schema.json",
        "VERSION",
        "ORVIX_VERSION",
        *vectors,
        *goldens,
    ]
    missing = [name for name in required if not root.joinpath(name).is_file()]
    if missing:
        raise SystemExit(
            "missing packaged jobspec resources: " + ", ".join(missing)
        )

    version = root.joinpath("VERSION").read_text(encoding="utf-8").strip()
    pin = root.joinpath("ORVIX_VERSION").read_text(encoding="utf-8").strip()
    assert Path(schema_path()).is_file()
    assert len(schema_keys()) == 19
    assert version and contract_version() == version
    assert pin
    takler_pin = files("takflow").joinpath("spec/takler/TAKLER_VERSION")
    assert takler_pin.is_file(), "missing packaged takler source pin"
    takler_revision = takler_pin.read_text(encoding="utf-8").strip()
    assert re.fullmatch(r"[0-9a-f]{40}", takler_revision), "takler source pin must be a full SHA"

    for name in sorted(CASES):
        vector = root.joinpath(f"conformance/vectors/{name}.sh").read_text(
            encoding="utf-8"
        )
        assert build_script(
            CASES[name], leading_blank=name in LEADING_BLANK_CASES
        ) == vector, f"installed renderer does not reproduce vector {name}"
    for name in goldens:
        assert root.joinpath(name).read_text(encoding="utf-8").strip(), name

    with tempfile.TemporaryDirectory(prefix="takflow-wheel-api-") as temporary:
        raw = {"project_base_dir": "/program", "run_base_dir": "/run",
               "output_repo_base_dir": temporary, "workflow_name": "original",
               "workflow_mode": "ecflow", "workload": {"workload_type": "shell"}}
        config = validate_config(raw, overrides={"workflow_name": "wheel_smoke"})
        assert isinstance(config, BaseWorkflowConfig)
        assert config.workflow_name == "wheel_smoke" and raw["workflow_name"] == "original"
        assert callable(load_validated_config) and issubclass(GenerationCheckError, ValueError)
        report = GenerationCheckReport()

        def build_suite(settings, engine):
            suite = engine.Suite(settings.workflow_name)
            output = Path(settings.output_repo_base_dir)
            suite.add_variables({"ECF_FILES": str(output / "jobs"),
                                 "ECF_INCLUDE": str(output / "ecflow/include")})
            suite.add_task("run")
            return suite

        result = generate_workflow(config, suite_builder=build_suite, check_report=report)
        assert result.output_path == Path(temporary) / "wheel_smoke.def"
        assert "task run" in result.output_path.read_text(encoding="utf-8")
        assert len(report.artifacts) == 1 and report.artifacts[0]["role"] == "definition"
        definition_report = check_definition_output(result.suite, result.output_path)
        checks = {(item.code, item.status) for item in definition_report.checks}
        assert ("GEN_SERIALIZER_VALID", "passed") in checks
        assert ("GEN_NATIVE_ECFLOW_UNAVAILABLE", "unchecked") in checks

        application = Application(
            config_type=BaseWorkflowConfig, resources=Path(temporary),
            suite_builder=build_suite, brand=ApplicationBrand("wheel-application", "candidate"),
        )
        with application.prepare(raw, overrides={"workflow_name": "prepared", "machine_name": "site"}) as context:
            assert context.paths.workflow_output == Path(temporary) / "prepared.def"
            assert context.paths.jobs_dir == Path(temporary) / "jobs"
            assert context.variables["MACHINE_DIR"] == str(Path(temporary) / "machine/site")
            assert "Generated by wheel-application" in context.build_info["info"]
            assert not context.paths.workflow_output.exists(), "prepare must not write artifacts"

        resources = Path(temporary) / "resources"
        for relative, text in {
            "config/config.sh.j2": "# installed config\n",
            "jobs/run.sh.j2": ("#!/bin/bash\n%include <common/head.h>\n"
                               "{{ include_machine('env/runtime.sh') }}\n%include <common/tail.h>\n"),
            "machine/site/env/runtime.sh": "SITE=installed\n",
        }.items():
            path = resources / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        application = Application(config_type=BaseWorkflowConfig, resources=resources, use_public_resources=True,
                                  suite_builder=build_suite, brand=ApplicationBrand("wheel-pipeline", "candidate"))
        with application.prepare(raw, output_repo_base=Path(temporary) / "pipeline", overrides={"machine_name": "site"}) as context:
            result = build(context)
            assert result.complete and result.manifest_path.is_file()
            assert result.generation.output_path == context.paths.workflow_output
            job = (context.paths.jobs_dir / "run.ecf").read_text()
            for name in ("head.h", "tail.h"):
                relative = f"ecflow/include/common/{name}"
                packaged = files("takflow").joinpath("resources", relative).read_bytes()
                assert packaged and (context.paths.output_root / relative).read_bytes() == packaged
                assert f"%include <common/{name}>" in job
            tree = Path(str(files("takflow").joinpath("resources/ecflow/include")))
            assert any(p.parent != tree / "common" for p in tree.rglob("*.h"))
            for source in tree.rglob("*.h"):
                assert (context.paths.ecflow_include / source.relative_to(tree)).read_bytes() == source.read_bytes()
            for relative in ("takler/include/head.sh", "takler/include/tail.sh",
                             "utils/logger.sh", "utils/orvix_functions.sh", "utils/run_functions.sh"):
                packaged = files("takflow").joinpath("resources", relative).read_bytes()
                assert packaged and (context.paths.output_root / relative).read_bytes() == packaged
            partial = run_stage(context, "config")
            assert not partial.complete and not result.manifest_path.exists()

    print(
        f"Wheel resources OK: schema/19 keys, VERSION={version}, "
        f"{len(vectors)} vectors, {len(goldens)} goldens; takler/ecflow absent"
    )
    print(f"Packaged dependency pins: orvix={pin}, takler={takler_revision}")
    print("Installed configuration, application-context, full/step pipeline and generation-check APIs passed")


if __name__ == "__main__":
    main()
