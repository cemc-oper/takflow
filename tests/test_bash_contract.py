"""Only an external executable may select its own interpreter."""
import os
import shutil
import subprocess

import pytest

from takflow.build import build, BuildError
from takflow.checks import GenerationCheckError
from test_build import application, data, put, resources as resources
from test_generation_job_checks import config, jobs, render


@pytest.mark.parametrize("workflow", ["ecflow", "takler", "shell"])
@pytest.mark.parametrize("helper", ["include_raw", "invoke_script"])
def test_incompatible_fragment_names_both_inputs(tmp_path, workflow, helper):
    root = jobs(tmp_path / "repo", {"work.sh.j2": "{{ " + helper + "('lib/a.sh') }}"})
    output = tmp_path / "out"
    put(output, "lib/a.sh", "#!/bin/ksh\nprint secret-value\n")
    with pytest.raises(GenerationCheckError) as caught:
        render(root, output, settings=config(workflow_mode=workflow, script_invoke_mode="inline"))
    error = str(caught.value)
    assert "GEN_BASH_REQUIRED" in error and "jobs/work.sh.j2" in error and "lib/a.sh" in error
    assert "script_invoke_mode=external" in error and "secret-value" not in error


@pytest.mark.parametrize("template", ["jobs/on/task.sh.j2", "templates/runner.sh.j2",
                                      "machine/site/env/runtime.sh", "config/config.sh.j2"])
def test_reject_incompatible_wrapper_runner_and_sourced_files(tmp_path, resources, template):  # noqa: F811
    put(resources, template, "#!/usr/bin/env sh\n:\n")
    with application(resources).prepare(data(tmp_path / "out", "shell")) as context:
        with pytest.raises(BuildError) as caught:
            build(context)
    assert any(item["code"] == "GEN_BASH_REQUIRED" and template in item["object"]
               for item in caught.value.result.diagnostics)


def test_deferred_header_must_select_bash(tmp_path):
    root = jobs(tmp_path / "repo", {"work.sh.j2": "%includenopp <modules/shebang_ksh.h>\n:"})
    with pytest.raises(GenerationCheckError, match="GEN_BASH_REQUIRED"):
        render(root, tmp_path / "out", settings=config(workflow_mode="ecflow"))


@pytest.mark.parametrize("workflow", ["ecflow", "takler", "shell"])
@pytest.mark.parametrize("binary", [False, True])
def test_external_entry_preserves_interpreter_argv_and_exit(tmp_path, workflow, binary):
    argument = "a b; $(echo expanded)"
    root = jobs(tmp_path / "repo", {"work.sh.j2": "{{ invoke_script('bin/command', " + repr(argument) + ") }}"})
    output = tmp_path / "out"
    command = put(output, "bin/command", '#!/bin/sh\nprintf "%s\\n" "$1"\nexit 7\n', 0o755)
    if binary:
        shutil.copyfile(shutil.which("echo"), command)
    render(root, output, settings=config(workflow_mode=workflow, script_invoke_mode="external"))
    job = output / ("jobs/work.ecf" if workflow == "ecflow" else "jobs/work.sh")
    assert job.read_text().startswith("#!/usr/bin/env bash\n")
    if workflow == "takler":
        from jinja2 import Template
        job.write_text(Template(job.read_text()).render())
    result = subprocess.run(["bash", job], env=dict(os.environ, OUTPUT_REPO_BASE=str(output)),
                            capture_output=True, text=True, timeout=5)
    assert result.stdout.splitlines() == [argument]
    assert result.returncode == (0 if binary else 7)
