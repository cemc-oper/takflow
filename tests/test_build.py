"""Public full/step generation, artifact ownership and failure semantics."""
import hashlib
from importlib.resources import files
import json
import os
from pathlib import Path
import re
import subprocess

import pytest
from jinja2 import TemplateNotFound, UndefinedError

from takflow.application import (
    Application, ApplicationBrand, ApplicationExtension, ComponentSelection,
    ResourceEntry, ResourceLayer, TemplateOutput,
)
from takflow.checks import check_artifacts
from takflow.build import build, run_stage, BuildError, STAGES
from takflow.build import manifest as manifest_module
from takflow.config import BaseWorkflowConfig
from takflow.config.credentials import register_credential_hook, render_credential_template, CredentialHookPoint
import takflow.build.pipeline as build_module
import takflow.build.assets as resource_module


SENTINEL = "credential-body-must-not-enter-reports"


def put(root, name, text, mode=0o644):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(mode)
    return path


@pytest.fixture
def resources(tmp_path):
    root = tmp_path / "resources"
    put(root, "config/config.sh.j2", "# {{ build_info | indent('# ') }}\nDOMAIN=ready\n")
    put(root, "scripts/on/task.sh", "#!/usr/bin/env bash\nprintf '%s' unchanged\n")
    put(root, "scripts/off/disabled.sh", "invalid disabled content\n", 0o000)
    put(root, "jobs/on/task.sh.j2", """#!/usr/bin/env bash
# {{ build_info | indent('# ') }}
{% if config.workflow_mode == 'ecflow' %}
%include <config.h>
{% else %}
. "{{ paths.config_file }}"
{% endif %}
{{ include_machine('env/runtime.sh') }}
{{ invoke_script('scripts/on/task.sh') }}
""")
    put(root, "jobs/off/broken.sh.j2", "{{ broken(\n")
    put(root, "templates/runner.sh.j2", '#!/usr/bin/env bash\n. "{{ paths.jobs_dir }}/on/task.sh"\n')
    put(root, "machine/site/env/runtime.sh", 'RUNTIME_VALUE=before\n')
    put(root, "machine/other/env/runtime.sh", 'OTHER_SITE=1\n')
    return root


def application(resources, **values):
    def suite_builder(config, engine):
        suite = engine.Suite(config.workflow_name)
        root = Path(config.output_repo_base_dir)
        suite.add_variables({"ECF_FILES": str(root / "jobs/on"), "ECF_INCLUDE": str(root / "config")})
        suite.add_task("task")
        return suite

    return Application(**{
        "config_type": BaseWorkflowConfig, "resources": resources,
        "suite_builder": suite_builder, "supported_modes": ("ecflow", "shell", "takler"),
        "shell_template": "templates/runner.sh.j2", "brand": ApplicationBrand("test-domain", "1.0"),
        "select_components": lambda config: ComponentSelection(frozenset({"on"}),
            lambda path: path.parts[1] if len(path.parts) > 1 and path.parts[0] == "scripts" else None,
            lambda path: path.parts[0] if len(path.parts) > 1 else None),
        **values,
    })


def data(output, mode="ecflow", invoke="inline", **values):
    return {"project_base_dir": "/program", "run_base_dir": "/run", "output_repo_base_dir": str(output),
            "workflow_name": "test_workflow", "workflow_mode": mode, "machine_name": "site",
            "script_invoke_mode": invoke, "workload": {"workload_type": "shell"}, **values}


def statuses(result):
    return {item.name: item.status for item in result.stages}


def enable_kill(context):
    from takflow.jobs.submission import set_runtime

    set_runtime(context.suite, context.config.workload, context.suite.engine)


@pytest.mark.parametrize("workload", [
    {"workload_type": "slurm", "project": "test"},
    {"workload_type": "slurm", "scheduler": "donau", "project": "test"},
    {"workload_type": "shell", "submit_carrier": "orvix"},
])
def test_kill_runs_from_build_output_without_takflow(tmp_path, resources, workload):
    output = tmp_path / "build with spaces"
    raw = data(output, workload=workload)
    with application(resources).prepare(raw) as context:
        result = build(context, before_save=enable_kill)
        manifest = json.loads(result.manifest_path.read_text())
        script = output / "utils/orvix_ecflow_kill.sh"
        (entry,) = [item for item in manifest["artifacts"] if item["path"] == str(script)]
        assert entry["stage"] == "workflow" and entry["kind"] == "copied"
        assert entry["sha256"] == hashlib.sha256(script.read_bytes()).hexdigest()
        assert not (output / "utils/ecflow").exists()
        script.write_text("stale")
        run_stage(context, "workflow", before_save=enable_kill)
        assert hashlib.sha256(script.read_bytes()).hexdigest() == entry["sha256"]
        script.unlink()
        build(context, before_save=enable_kill)

    subprocess.run(["bash", str(script), "--help"], cwd=tmp_path, check=True, capture_output=True)
    assert "python" not in script.read_text().lower()


def test_unused_kill_command_does_not_add_runtime_files(tmp_path, resources):
    def override(context):
        enable_kill(context)
        context.suite.children[0].add_variable("ECF_KILL_CMD", "other")

    output = tmp_path / "output"
    with application(resources).prepare(data(output, workload={"workload_type": "slurm", "project": "test"})) as ctx:
        build(ctx, before_save=override)
    assert not (output / "utils/orvix_ecflow_kill.sh").exists()


@pytest.mark.parametrize("kind", [
    "serial", "parallel", "local", "donau", "slsubmit6", "custom_head", "custom_tail",
    "other_include", "commented_head", "no_header", "no_call",
    "trimmed_tail", "spaced", "unused_header", "modified_header", "literal",
])
def test_managed_job_requires_public_orvix_lifecycle(tmp_path, resources, kind):
    output = tmp_path / "workflow"
    workload = {"workload_type": "slurm", "project": "test"}
    if kind == "donau":
        workload["scheduler"] = "donau"
    if kind == "slsubmit6":
        workload["submit_carrier"] = "slsubmit6"
    if kind.startswith("custom_"):
        put(resources, f"ecflow/include/common/{kind[7:]}.h", "# custom lifecycle\n")
    header = '{{ render_orvix_resource_block(job_type="serial") }}'
    if kind == "parallel":
        header = header.replace("serial", "parallel")
    if kind == "local":
        header = '{{ render_orvix_resource_block(scheduler="local") }}'
    if kind == "no_header":
        header = ""
    if kind == "unused_header":
        header = '{% set unused = render_orvix_resource_block() %}#ORVIX scheduler=slurm'
    if kind == "modified_header":
        header = '{{ render_orvix_resource_block() | replace("scheduler=", "scheduler= ") }}'
    call = '{{ invoke_script("scripts/on/task.sh") }}'
    if kind == "no_call":
        call = ":"
    head = "%include <common/head.h>" if kind != "other_include" else "%include <custom/head.h>"
    if kind == "commented_head":
        head = "# " + head
    tail = "%include <common/tail.h>\n"
    if kind == "spaced":
        head += "  "
        tail = tail.rstrip() + " \t\n"
    if kind == "literal":
        head += "\n%nopp\n%include <common/head.h>\n%end"
    if kind == "trimmed_tail":
        # TYM trims the template whitespace between the invocation and the public tail.
        tail = "{%- if config.workflow_mode == 'ecflow' %}\n" + tail + "{%- endif %}"
    put(resources, "jobs/on/task.sh.j2", f"{header}\n{head}\n{call}\n{call}\n{tail}")
    # These bytes live inside the protected business script, never in the job wrapper.
    put(resources, "scripts/on/task.sh", "#!/bin/bash\n%include <common/head.h>\nexit 7\n")
    with application(resources, use_public_resources=True).prepare(data(output, workload=workload)) as ctx:
        result = build(ctx)
        manifest = json.loads(result.manifest_path.read_text())
        record = manifest["job_lifecycles"]["jobs/on/task.ecf"]
        assert run_stage(ctx, "job").job_lifecycles == manifest["job_lifecycles"]
    text = (output / "jobs/on/task.ecf").read_text()
    enabled = kind in ("serial", "parallel", "local", "donau", "trimmed_tail", "spaced", "modified_header", "literal")
    assert "\0" not in text
    assert "%include <takflow/end-" not in text
    assert record["condition"] == ("always" if enabled else None)
    assert text.count("%include <takflow/group.h>") == int(enabled)
    assert text.count("%include <takflow/mpi.h>") == int(kind == "parallel")
    assert (record["reason"] is None) == enabled
    assert record["calls"] == (0 if kind == "no_call" else 2)
    if kind.startswith("custom_"):
        assert record["header_layers"][kind[7:]] == "base"
        assert record["reason"] == "application-resources"
    if kind == "unused_header":
        assert record["reason"] == "no-resource-declaration"
    if enabled:
        assert record["mode"] == "inline"
        assert record["job_type"] == ("parallel" if kind == "parallel" else "serial")
    assert text.count("exit 7\n") == (0 if kind == "no_call" else 2)


@pytest.mark.parametrize("variant", ["override", "stale", "removed"])
def test_packaged_head_needs_its_own_runtime(tmp_path, resources, variant):
    output = tmp_path / "out"
    runtime = "ecflow/include/takflow/group.h"
    app = application(resources, use_public_resources=True)
    with app.prepare(data(output)) as ctx:
        build(ctx)
        if variant == "override":
            put(resources, runtime, "# site version\n")
        elif variant == "removed":
            (output / runtime).unlink()
    if variant == "stale":
        app = application(resources, use_public_resources=True, resource_entries=(
            ResourceEntry("scripts", "scripts"), ResourceEntry("ecflow/include/common", "ecflow/include/common"),
        ))
    with app.prepare(data(output)) as ctx, pytest.raises(BuildError) as error:
        if variant == "removed":
            run_stage(ctx, "job")
        else:
            build(ctx)
    assert error.value.original.diagnostic.code == "GEN_LIFECYCLE_CONFLICT"
    assert "Publish the complete ecflow/include" in str(error.value.original)


def test_head_override_depends_on_source_even_when_content_is_identical(tmp_path, resources):
    output = tmp_path / "workflow"
    name = "ecflow/include/common/head.h"
    copy = put(resources, name, files("takflow").joinpath("resources", name).read_text())
    put(resources, "jobs/on/task.sh.j2", """{{ render_orvix_resource_block() }}
%include <common/head.h>
{{ invoke_script("scripts/on/task.sh") }}
%include <common/tail.h>
""")
    app = application(resources, use_public_resources=True)
    with app.prepare(data(output, workload={"workload_type": "slurm", "project": "test"})) as ctx:
        with pytest.warns(UserWarning, match="Application owns ecFlow callbacks"):
            assert build(ctx).job_lifecycles["jobs/on/task.ecf"]["reason"] == "application-resources"
        copy.unlink()
        run_stage(ctx, "resource")
        with (output / name).open("a") as stream:
            stream.write("# local comment\n")
        assert run_stage(ctx, "job").job_lifecycles["jobs/on/task.ecf"]["reason"] is None


@pytest.mark.parametrize("before", [
    "{{ render_orvix_resource_block() }}\n{{ render_orvix_resource_block() }}\n%include <common/head.h>",
    "%include <common/head.h>\n{{ render_orvix_resource_block() }}",
    "{{ render_orvix_resource_block() }}\n%include <common/head.h>\n%include <common/tail.h>",
    "{{ render_orvix_resource_block() }}\n%include <common/head.h>\n%include <common/head.h>",
])
def test_inconsistent_public_job_is_a_build_error(tmp_path, resources, before):
    put(resources, "jobs/on/task.sh.j2", before + '\n{{ invoke_script("scripts/on/task.sh") }}\n%include <common/tail.h>\n')
    raw = data(tmp_path / "out", workload={"workload_type": "slurm", "project": "test"})
    with application(resources, use_public_resources=True).prepare(raw) as ctx, pytest.raises(BuildError) as error:
        build(ctx)
    assert error.value.original.diagnostic.code == "GEN_LIFECYCLE_CONFLICT"
    assert error.value.original.diagnostic.object == "jobs/on/task.sh.j2"


def test_kill_cannot_overwrite_an_application_resource(tmp_path, resources):
    output = tmp_path / "output"
    put(resources, "utils/orvix_ecflow_kill.sh", "application-owned")
    raw = data(output, workload={"workload_type": "slurm", "project": "test"})
    with application(resources).prepare(raw) as context, pytest.raises(BuildError) as caught:
        build(context, before_save=enable_kill)
    assert any(d["code"] == "BUILD_OUTPUT_COLLISION" for d in caught.value.result.diagnostics)
    assert (output / "utils/orvix_ecflow_kill.sh").read_text() == "application-owned"
    assert not (output / "generation_manifest.json").exists()


@pytest.mark.parametrize("invoke", ["inline", "external"])
def test_full_build_cannot_reuse_a_script_removed_from_sources(tmp_path, resources, invoke):
    output = tmp_path / "output"
    app = application(resources)
    raw = data(output, invoke=invoke)
    with app.prepare(raw) as context:
        build(context)
    source = resources / "scripts/on/task.sh"
    copied = output / "scripts/on/task.sh"
    previous = copied.read_bytes()
    source.unlink()
    with app.prepare(raw) as context, pytest.raises(BuildError) as caught:
        build(context)
    assert statuses(caught.value.result)["job"] == "failed"
    assert statuses(caught.value.result)["workflow"] == "not_run"
    assert any(item["code"] == "BUILD_SCRIPT_INPUT_NOT_PREPARED" for item in caught.value.result.diagnostics)
    assert not (output / "generation_manifest.json").exists()
    assert copied.read_bytes() == previous
    # A deliberate single-stage call may consume already prepared inputs.
    with app.prepare(raw) as context:
        result = run_stage(context, "job")
    assert result.scope == "stage" and statuses(result)["job"] == "passed"
    assert str(copied) not in {item.path for item in result.artifacts}


def test_build_info_in_namelist_output(tmp_path, resources):
    put(resources, "config/input.nml.j2", "! {{ build_info | indent('! ') }}\n&model\n/\n")
    app = application(resources, outputs=(TemplateOutput("config/input.nml.j2", "config/input.nml"),))
    with app.prepare(data(tmp_path / "out", mode="shell")) as context:
        run_stage(context, "config")
        warning, detail = context.build_info["warning"], context.build_info["info"]
        assert context.template_context()["build_info"] == f"{warning}\n{detail}"
        assert (context.paths.config_dir / "input.nml").read_text() == f"! {warning}\n! {detail}\n&model\n/\n"


def test_full_build_can_include_a_script_generated_by_config(tmp_path, resources):
    put(resources, "templates/generated.sh.j2", "#!/usr/bin/env bash\necho generated-script\n")
    template = resources / "jobs/on/task.sh.j2"
    template.write_text(template.read_text().replace("scripts/on/task.sh", "config/generated.sh"))
    app = application(resources, outputs=(TemplateOutput("templates/generated.sh.j2", "config/generated.sh", mode=0o755),))
    with app.prepare(data(tmp_path / "out")) as context:
        result = build(context)
    assert result.complete
    assert "echo generated-script" in (tmp_path / "out/jobs/on/task.ecf").read_text()


@pytest.mark.parametrize("mode", ["ecflow", "shell"])
@pytest.mark.parametrize("invoke", ["inline", "external"])
def test_complete_pipeline_and_native_artifact_roles(tmp_path, resources, mode, invoke):
    output = tmp_path / "output"
    stale = put(output, "stale.txt", "old")
    with application(resources).prepare(data(output, mode, invoke)) as context:
        result = build(context)
        assert context.checks.artifacts == []
    assert result.complete and result.manifest_path == output / "generation_manifest.json"
    assert statuses(result) == {name: "skipped" if name == "credential" else "passed" for name in STAGES}
    manifest = json.loads(result.manifest_path.read_text())
    assert manifest["complete"] and manifest["schema_version"] == 1
    assert manifest["build_id"] == result.build_id
    assert manifest["config_fingerprint"]["scope"] == "public-generation-options"
    for name in ("build/pipeline.py", "build/result.py", "build/manifest.py",
                 "jobs/render.py", "jobs/scripts.py", "jobs/headers.py", "jobs/provenance.py", "build_info.py"):
        assert manifest["implementation_sha256"][name] == hashlib.sha256(files("takflow").joinpath(name).read_bytes()).hexdigest()
    assert {item.kind for item in result.artifacts} == {"generated", "copied", "reference"}
    assert str(stale) not in {item.path for item in result.artifacts}
    assert not (output / "scripts/off").exists() and not (output / "machine/other").exists()
    assert any(item.mutable and item.kind == "reference" for item in result.artifacts)
    job = output / ("jobs/on/task.ecf" if mode == "ecflow" else "jobs/on/task.sh")
    assert job.stat().st_mode & 0o777 == 0o755
    assert (output / "scripts/on/task.sh").stat().st_mode & 0o777 == 0o755
    assert (output / "machine/site/env/runtime.sh").stat().st_mode & 0o777 == 0o644
    assert context.paths.config_file.stat().st_mode & 0o777 == 0o644
    assert context.paths.workflow_output.stat().st_mode & 0o777 == (0o755 if mode == "shell" else 0o644)
    assert result.manifest_path.stat().st_mode & 0o777 == 0o644
    assert ("%includenopp <" in job.read_text()) == (mode == "ecflow")
    assert "RUNTIME_VALUE=before" not in job.read_text(), "machine content must remain referenced"


def comparable(root):
    result = {}
    for path in root.rglob("*"):
        if path.is_file() and path.name != "generation_manifest.json":
            content = path.read_bytes().replace(str(root).encode(), b"<OUTPUT>")
            content = re.sub(rb"at \d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", b"at <BUILD_TIME>", content)
            result[str(path.relative_to(root))] = (content, path.stat().st_mode & 0o777)
    return result


@pytest.mark.parametrize("mode", ["ecflow", "shell"])
def test_complete_and_step_business_artifacts_are_equivalent(tmp_path, resources, mode):
    app = application(resources)
    with app.prepare(data(tmp_path / "full", mode)) as context:
        full = build(context)
    with app.prepare(data(tmp_path / "steps", mode)) as context:
        for stage in STAGES[:5]:
            result = run_stage(context, stage)
            assert not result.complete and result.manifest_path is None
            assert statuses(result)[stage] in ("passed", "skipped")
            assert all(item.status == "not_run" for item in result.stages if item.name != stage)
        assert all(item.stage == "workflow" for item in result.artifacts)
        assert "check" not in statuses(result)
    assert full.complete
    assert comparable(tmp_path / "full") == comparable(tmp_path / "steps")


def test_step_rewrite_invalidates_previous_success(tmp_path, resources):
    with application(resources).prepare(data(tmp_path / "out")) as context:
        previous = build(context)
        result = run_stage(context, "config")
    assert not previous.manifest_path.exists()
    assert not result.complete
    assert {item.role for item in result.artifacts} == {"config"}


def test_single_stage_does_not_implicitly_run_prerequisites(tmp_path, resources):
    output = tmp_path / "out"
    with application(resources).prepare(data(output)) as context:
        with pytest.raises(BuildError) as captured:
            run_stage(context, "job")
    error = captured.value
    assert statuses(error.result)["job"] == "failed"
    assert statuses(error.result)["resource"] == "not_run"
    assert not (output / "scripts").exists()


@pytest.mark.parametrize("mask", [0o000, 0o077])
def test_exact_permissions_on_existing_files_and_directories(tmp_path, resources, mask):
    output = tmp_path / "out"
    put(output, "config/config.h", "old", 0o777)
    put(output, "jobs/on/task.ecf", "old", 0o777)
    (output / "config").chmod(0o700)
    old = os.umask(mask)
    try:
        with application(resources).prepare(data(output)) as context:
            build(context)
    finally:
        os.umask(old)
    assert (output / "config").stat().st_mode & 0o777 == 0o755
    assert (output / "config/config.h").stat().st_mode & 0o777 == 0o644
    assert (output / "jobs/on/task.ecf").stat().st_mode & 0o777 == 0o755


def test_layered_resources_and_templates_share_final_precedence(tmp_path, resources):
    extension = tmp_path / "extension"
    put(extension, "scripts/on/task.sh", "#!/bin/bash\nprintf override\n")
    put(extension, "config/config.sh.j2", "# override config\n")
    put(extension, "jobs/on/task.sh.j2", "#!/bin/bash\n{{ invoke_script('scripts/on/task.sh') }}\n")
    # An obsolete shadowed base template cannot cause a render failure.
    put(resources, "jobs/on/task.sh.j2", "{{ invalid(\n")
    app = application(resources, resource_layers=(ResourceLayer("oper", extension),))
    output = tmp_path / "out"
    with app.prepare(data(output)) as context:
        result = build(context)
    assert "override config" in context.paths.config_file.read_text()
    job = output / "jobs/on/task.ecf"
    rendered = job.read_text()
    assert rendered.splitlines()[:3] == [
        "#!/bin/bash", "# JOB oper:jobs/on/task.sh.j2", "# BUILD OUTPUT jobs/on/task.ecf",
    ]
    assert "# BEGIN script [build] oper:scripts/on/task.sh\n" in rendered
    assert "# END script [build] oper:scripts/on/task.sh\n" in rendered
    artifact = next(item for item in result.artifacts if item.path.endswith("scripts/on/task.sh"))
    assert [source["layer"] for source in artifact.sources] == ["base", "oper"]
    with app.prepare(data(output)) as context:
        run_stage(context, "job")
    assert job.read_text() == rendered

    # A standalone job run can embed a prepared output when the source layer
    # no longer agrees with its contents.
    (output / "scripts/on/task.sh").write_text("echo edited prerequisite\n")
    with app.prepare(data(output)) as context:
        run_stage(context, "job")
    assert "# BEGIN script [build] output:scripts/on/task.sh\n" in job.read_text()


@pytest.mark.parametrize("invoke", ["inline", "external"])
def test_rebuild_falls_back_to_packaged_files_one_at_a_time(tmp_path, resources, invoke):
    head = "ecflow/include/common/head.h"
    tail = "ecflow/include/common/tail.h"
    defaults = files("takflow").joinpath("resources")
    public_head = defaults.joinpath(head).read_text()
    public_tail = defaults.joinpath(tail).read_text()

    # An explicit workflow root replaces the application's packaged business inputs.
    original = tmp_path / "app-package"
    put(original, head, "# unselected app-package head\n")
    put(original, "scripts/on/unselected.sh", "exit 1\n")
    base_head = put(resources, head, "# component head\n")
    extension = tmp_path / "extension"
    extension_head = put(extension, head, "# extension head\n")
    script = "scripts/on/task.sh"
    put(extension, script, "#!/bin/bash\necho retained-extension-script\n")
    put(resources, "jobs/on/task.sh.j2", f"""#!/bin/bash
{{% include '{head}' %}}
{{{{ invoke_script('{script}') }}}}
{{% include '{tail}' %}}
""")
    app = application(original, use_public_resources=True, extensions=(
        ApplicationExtension("component", resource_layers=(ResourceLayer("component", extension),)),
    ))
    output = tmp_path / "out"
    user_file = put(output, "ecflow/include/common/site-local.h", "# user file\n")

    def check_build(expected_head, selected_layer):
        with app.prepare(data(output, invoke=invoke), workflow_repo_base=resources) as context:
            result = build(context)
        assert result.complete
        assert (output / head).read_text() == expected_head
        assert (output / tail).read_text() == public_tail
        job = (output / "jobs/on/task.ecf").read_text()
        assert expected_head.strip() in job and public_tail.strip() in job
        assert "unselected app-package" not in job
        assert not (output / "scripts/on/unselected.sh").exists()
        assert (output / script).read_bytes() == (extension / script).read_bytes()
        if invoke == "inline":
            assert "echo retained-extension-script" in job
        else:
            assert '"${OUTPUT_REPO_BASE}"/scripts/on/task.sh' in job
            assert subprocess.check_output([output / script], text=True) == "retained-extension-script\n"
        copied = {item.path: item.sources[-1]["layer"] for item in result.artifacts if item.kind == "copied"}
        assert copied[str(output / head)] == selected_layer
        assert copied[str(output / tail)] == "takflow"
        assert copied[str(output / script)] == "component"
        assert user_file.read_text() == "# user file\n" and str(user_file) not in copied

    check_build(extension_head.read_text(), "component")
    extension_head.unlink()
    check_build(base_head.read_text(), "base")
    base_head.unlink()
    check_build(public_head, "takflow")


def test_broken_public_file_override_fails_instead_of_using_default(tmp_path, resources):
    head = "ecflow/include/common/head.h"
    override = resources / head
    override.parent.mkdir(parents=True)
    override.symlink_to("missing-head.h")
    app = application(resources, use_public_resources=True,
                      resource_entries=(ResourceEntry(head, head, required=True),))
    with app.prepare(data(tmp_path / "out")) as context, pytest.raises(BuildError) as caught:
        run_stage(context, "resource")
    assert statuses(caught.value.result)["resource"] == "failed"
    assert str(override) in str(caught.value.original)
    override.unlink()
    with app.prepare(data(tmp_path / "out")) as context:
        run_stage(context, "resource")
    assert (tmp_path / "out" / head).is_file()
    assert not (tmp_path / "out/ecflow/include/common/tail.h").exists()


@pytest.mark.parametrize("broken", ["invalid-template", "dangling-link"])
def test_selected_template_override_does_not_fall_back_on_error(tmp_path, resources, broken):
    head = "ecflow/include/common/head.h"
    override = resources / head
    override.parent.mkdir(parents=True)
    if broken == "dangling-link":
        override.symlink_to("missing-head.h")
    else:
        override.write_text("{{ invalid(\n")
    app = application(resources, use_public_resources=True,
                      outputs=(TemplateOutput(head, "config/selected-head.h"),))
    with app.prepare(data(tmp_path / "out")) as context, pytest.raises(BuildError) as caught:
        run_stage(context, "config")
    assert statuses(caught.value.result)["config"] == "failed"
    assert not (tmp_path / "out/config/selected-head.h").exists()


@pytest.mark.parametrize("overlap", ["source-directory", "hardlink"])
def test_public_layer_cannot_overwrite_an_override_source(tmp_path, resources, overlap):
    head = "ecflow/include/common/head.h"
    original = "# application override\n"
    source = put(resources, head, original)
    output = resources if overlap == "source-directory" else tmp_path / "out"
    if overlap == "hardlink":
        target = output / head
        target.parent.mkdir(parents=True)
        os.link(source, target)
    app = application(resources, use_public_resources=True)
    with app.prepare(data(output)) as context, pytest.raises(BuildError):
        run_stage(context, "resource")
    assert source.read_text() == original


@pytest.mark.parametrize("missing", ["config/config.sh.j2", "scripts/on/task.sh", "machine/site/env/runtime.sh"])
def test_missing_required_inputs_fail_at_responsible_stage(tmp_path, resources, missing):
    (resources / missing).unlink()
    output = tmp_path / "out"
    put(output, "generation_manifest.json", '{"complete": true}')
    with application(resources).prepare(data(output)) as context:
        with pytest.raises(BuildError) as captured:
            build(context)
    assert not (output / "generation_manifest.json").exists()
    expected = "config" if missing.startswith("config") else "job"
    assert statuses(captured.value.result)[expected] == "failed"
    assert statuses(captured.value.result)["report"] == "not_run"


def test_strict_undefined_and_optional_extra_outputs(tmp_path, resources):
    app = application(resources, outputs=(TemplateOutput("absent.j2", "optional.txt", required=False),))
    with app.prepare(data(tmp_path / "out")) as context:
        result = build(context)
    assert result.stages[1].skipped_outputs == [str(tmp_path / "out/optional.txt")]
    put(resources, "config/config.sh.j2", "{{ missing_domain_value }}")
    with app.prepare(data(tmp_path / "bad")) as context:
        with pytest.raises(BuildError) as captured:
            build(context)
    assert isinstance(captured.value.original, UndefinedError)
    assert statuses(captured.value.result)["config"] == "failed"


def credentials(resources, error=None):
    def initialize():
        def fragment(context):
            if error is not None:
                raise error
            return render_credential_template(str(resources), context.credential, context.config)
        register_credential_hook(CredentialHookPoint.RENDER)(fragment)
    return ApplicationExtension("credentials", initialize)


def test_credentials_are_private_and_never_hashed_in_reports(tmp_path, resources):
    put(resources, "config/credential_workflow.sh.j2", "export TOKEN='{{ credential.token }}'\n")
    credential = put(tmp_path, "credential.yaml", f"token: {SENTINEL}\n", 0o600)
    app = application(resources, credential_enabled=True, extensions=(credentials(resources),))
    with app.prepare(data(tmp_path / "out")) as context:
        result = build(context, credential_file=credential)
    artifact = next(item for item in result.artifacts if item.role == "credential")
    assert artifact.mode == "0o600" and artifact.sha256 is None and artifact.sensitive
    assert SENTINEL in Path(artifact.path).read_text()
    rendered = result.manifest_path.read_text() + json.dumps(result.as_dict())
    assert SENTINEL not in rendered
    assert hashlib.sha256(Path(artifact.path).read_bytes()).hexdigest() not in rendered
    assert "sha256" not in next(item for item in json.loads(result.manifest_path.read_text())["artifacts"] if item["role"] == "credential")


@pytest.mark.parametrize("file_kind", ["unconfigured", "missing"])
def test_enabled_credentials_distinguish_unconfigured_and_missing(tmp_path, resources, file_kind):
    app = application(resources, credential_enabled=True, extensions=(credentials(resources),))
    with app.prepare(data(tmp_path / "out")) as context:
        with pytest.raises(BuildError) as captured:
            build(context, credential_file=None if file_kind == "unconfigured" else tmp_path / "absent.yaml")
    codes = {item["code"] for item in captured.value.result.diagnostics}
    assert ("BUILD_CREDENTIAL_UNCONFIGURED" if file_kind == "unconfigured" else "GEN_INPUT_MISSING") in codes
    assert statuses(captured.value.result)["credential"] == "failed"
    assert statuses(captured.value.result)["job"] == "not_run"


def test_credential_failure_preserves_original_without_logging_body(tmp_path, resources, caplog):
    original = RuntimeError(SENTINEL)
    credential = put(tmp_path, "credential.yaml", "token: unused\n")
    app = application(resources, credential_enabled=True, extensions=(credentials(resources, original),))
    with app.prepare(data(tmp_path / "out")) as context:
        with pytest.raises(BuildError) as captured:
            build(context, credential_file=credential)
    assert captured.value.original is original and captured.value.__cause__ is original
    assert SENTINEL not in str(captured.value) + caplog.text + json.dumps(captured.value.result.as_dict())
    assert statuses(captured.value.result)["credential"] == "failed"


def test_resource_copy_failure_retains_partial_output_and_stops(tmp_path, resources, monkeypatch):
    original = OSError("copy failed")
    def fail(source, target):
        Path(target).write_text("partial")
        raise original
    monkeypatch.setattr(resource_module.shutil, "copy2", fail)
    output = tmp_path / "out"
    put(output, "generation_manifest.json", "old success")
    with application(resources).prepare(data(output)) as context:
        with pytest.raises(BuildError) as captured:
            build(context)
    assert captured.value.original is original
    assert not (output / "generation_manifest.json").exists()
    assert any(Path(item.path).read_text() == "partial" for item in captured.value.result.artifacts)
    assert statuses(captured.value.result)["resource"] == "failed"
    assert statuses(captured.value.result)["config"] == "not_run"


@pytest.mark.parametrize(("stage", "invoke", "relative", "role"), [
    ("config", "inline", "config/config.h", "config"),
    ("job", "inline", "jobs/on/task.ecf", "job"),
    ("job", "external", "jobs/on/task.ecf", "job"),
    ("workflow", "inline", "run_workflow.sh", "shell_runner"),
])
def test_write_failures_preserve_partial_artifacts(tmp_path, resources, monkeypatch, stage, invoke, relative, role):
    import takflow._files as files

    output = tmp_path / "out"
    target = output / relative
    original = OSError("write failed")
    real_write = files.write_text

    def fail(path, text, mode, root):
        if path == target:
            files.make_parents(path, root)
            path.write_text("partial output")
            raise original
        return real_write(path, text, mode, root)

    monkeypatch.setattr(files, "write_text", fail)
    monkeypatch.setattr(build_module, "write_text", fail)
    mode = "shell" if stage == "workflow" else "ecflow"
    with application(resources).prepare(data(output, mode, invoke)) as context:
        with pytest.raises(BuildError) as captured:
            build(context)
    result = captured.value.result
    assert captured.value.original is original
    assert statuses(result)[stage] == "failed"
    assert not result.complete and result.manifest_path is None
    assert not (output / "generation_manifest.json").exists()
    artifact, = [item for item in result.artifacts if item.path == str(target)]
    assert (artifact.stage, artifact.role) == (stage, role)
    assert target.read_text() == "partial output"


@pytest.mark.parametrize("point", ["before", "after"])
def test_save_callback_order_and_original_failure(tmp_path, resources, point):
    events = []
    original = RuntimeError("callback failed")
    def before(context):
        events.append("before")
        if point == "before":
            raise original
    def after(context):
        events.append("after")
        context.output_path.write_text("partial definition")
        raise original
    with application(resources).prepare(data(tmp_path / "out")) as context:
        with pytest.raises(BuildError) as captured:
            build(context, before_save=before, after_save=after)
    assert captured.value.original is original
    assert events == (["before"] if point == "before" else ["before", "after"])
    assert context.paths.workflow_output.exists() == (point == "after")
    assert not (tmp_path / "out/generation_manifest.json").exists()


def test_independent_integrity_check_rejects_changed_job(tmp_path, resources):
    output = tmp_path / "out"
    def tamper(context):
        (output / "jobs/on/task.ecf").write_text("changed after render")
    with application(resources).prepare(data(output)) as context:
        result = build(context, after_save=tamper)
    assert result.complete and "check" not in statuses(result)
    checked = check_artifacts(manifest=result.manifest_path, integrity=True)
    assert not checked.passed and checked.checks[0]["status"] == "failed"
    assert "task.ecf" in checked.checks[0]["reason"]
    assert result.manifest_path.exists()


def test_mutable_machine_reference_changes_are_allowed_by_integrity_check(tmp_path, resources):
    output = tmp_path / "out"
    def update(context):
        (output / "machine/site/env/runtime.sh").write_text("RUNTIME_VALUE=after\n")
    with application(resources).prepare(data(output)) as context:
        result = build(context, after_save=update)
    assert result.complete
    assert not result.diagnostics
    assert check_artifacts(manifest=result.manifest_path, integrity=True).passed
    assert "%includenopp" in (output / "jobs/on/task.ecf").read_text()


def test_failed_manifest_invalidation_keeps_previous_build(tmp_path, resources, monkeypatch):
    from test_artifact_checks import snapshot
    app = application(resources)
    with app.prepare(data(tmp_path / "out")) as ctx:
        first = build(ctx)
        previous = snapshot(first.output_root)
        unlink = Path.unlink
        def deny_manifest(path, **kwargs):
            if path == first.manifest_path:
                raise PermissionError("private filesystem message")
            return unlink(path, **kwargs)
        monkeypatch.setattr(Path, "unlink", deny_manifest)
        with pytest.raises(BuildError) as caught:
            run_stage(ctx, "config")
    assert caught.value.result.artifacts == [] and not caught.value.result.complete
    issue = next(d for d in caught.value.result.diagnostics if d["code"] == "BUILD_MANIFEST_INVALIDATE")
    assert issue["object"] == str(first.manifest_path) and "private" not in issue["reason"]
    assert snapshot(first.output_root) == previous


def test_manifest_publish_failure_never_leaves_success(tmp_path, resources, monkeypatch):
    original = OSError("replace failed")
    def fail(*args):
        raise original
    monkeypatch.setattr(manifest_module.os, "replace", fail)
    output = tmp_path / "out"
    put(output, "generation_manifest.json", "old success")
    with application(resources).prepare(data(output)) as context:
        with pytest.raises(BuildError) as captured:
            build(context)
    assert captured.value.original is original
    assert statuses(captured.value.result)["report"] == "failed"
    assert not captured.value.result.complete
    assert not (output / "generation_manifest.json").exists()
    assert not list(output.glob(".generation_manifest.*"))


def test_external_machine_is_referenced_without_copy_or_fallback(tmp_path, resources):
    with application(resources).prepare(data(tmp_path / "out", machine_dir="/remote/not-mounted/site")) as context:
        result = build(context)
    assert result.complete and result.diagnostics == []
    assert not (tmp_path / "out/machine").exists()
    assert any(item.kind == "reference" and item.sha256 is None and item.mode is None for item in result.artifacts)


def test_shell_variable_channel_quotes_values_and_reads_updated_machine(tmp_path, resources):
    output = tmp_path / "out with spaces"
    value = "space ' quote $HOME `touch should-not-execute`"
    app = application(resources, variables=lambda config: {"DOMAIN_VALUE": value})
    with app.prepare(data(output, "shell", "external")) as context:
        build(context)
    command = '. "$1"; . "$MACHINE_DIR/env/runtime.sh"; printf "%s\\n%s" "$DOMAIN_VALUE" "$RUNTIME_VALUE"'
    first = subprocess.check_output(["bash", "-c", command, "bash", str(output / "config/config.sh")], text=True)
    assert first == value + "\nbefore"
    (output / "machine/site/env/runtime.sh").write_text("RUNTIME_VALUE=after\n")
    second = subprocess.check_output(["bash", "-c", command, "bash", str(output / "config/config.sh")], text=True)
    assert second == value + "\nafter"
    assert not (Path.cwd() / "should-not-execute").exists()


def test_reserved_output_and_input_aliases_fail_before_overwrite(tmp_path, resources):
    app = application(resources, outputs=(TemplateOutput("config/config.sh.j2", "config/config.h"),))
    with app.prepare(data(tmp_path / "out")) as context:
        with pytest.raises(BuildError) as captured:
            build(context)
    assert statuses(captured.value.result)["config"] == "failed"
    assert not (tmp_path / "out/config/config.h").exists()


def test_credential_step_preserves_private_existing_directory(tmp_path, resources):
    put(resources, "config/credential_workflow.sh.j2", "export TOKEN='{{ credential.token }}'\n")
    credential = put(tmp_path, "credential.yaml", f"token: {SENTINEL}\n")
    output = tmp_path / "out"
    put(output, "config/credential.sh", "old", 0o755)
    (output / "config").chmod(0o700)
    app = application(resources, credential_enabled=True, extensions=(credentials(resources),))
    with app.prepare(data(output)) as context:
        result = run_stage(context, "credential", credential_file=credential)
    assert (output / "config").stat().st_mode & 0o777 == 0o700
    assert (output / "config/credential.sh").stat().st_mode & 0o777 == 0o600
    assert result.artifacts[0].sha256 is None


def test_sensitive_additional_output_uses_same_no_digest_policy(tmp_path, resources):
    put(resources, "config/sensitive.j2", SENTINEL)
    app = application(resources, outputs=(TemplateOutput("config/sensitive.j2", "config/private.sh", mode=0o600),))
    with app.prepare(data(tmp_path / "out")) as context:
        result = build(context)
    artifact = next(item for item in result.artifacts if item.path.endswith("private.sh"))
    assert artifact.sensitive and artifact.sha256 is None and artifact.mode == "0o600"
    assert SENTINEL not in result.manifest_path.read_text()


def test_registered_source_and_output_hardlink_is_rejected(tmp_path, resources):
    output = tmp_path / "out"
    target = output / "config/config.h"
    target.parent.mkdir(parents=True)
    original = resources / "config/config.sh.j2"
    os.link(original, target)
    before = original.read_bytes()
    with application(resources).prepare(data(output)) as context:
        with pytest.raises(BuildError) as captured:
            build(context)
    assert original.read_bytes() == before
    assert statuses(captured.value.result)["config"] == "failed"


def test_empty_selected_resource_directory_is_preserved(tmp_path, resources):
    (resources / "utils/empty").mkdir(parents=True)
    with application(resources).prepare(data(tmp_path / "out")) as context:
        run_stage(context, "resource")
    assert (tmp_path / "out/utils/empty").is_dir()
    assert (tmp_path / "out/utils/empty").stat().st_mode & 0o777 == 0o755


def test_invalid_stage_does_not_modify_previous_success(tmp_path, resources):
    output = tmp_path / "out"
    marker = put(output, "generation_manifest.json", "previous success")
    with application(resources).prepare(data(output)) as context:
        with pytest.raises(ValueError, match="Unknown generation stage"):
            run_stage(context, "misspelled")
    assert marker.read_text() == "previous success"


def test_explicit_definition_output_cannot_overwrite_copied_source(tmp_path, resources):
    source = resources / "scripts/on/task.sh"
    original = source.read_bytes()
    with application(resources).prepare(data(tmp_path / "out"), output=source) as context:
        with pytest.raises(BuildError) as captured:
            build(context)
    assert source.read_bytes() == original
    assert statuses(captured.value.result)["workflow"] == "failed"


def test_standard_slurm_shell_log_directory_permissions(tmp_path, resources):
    old = os.umask(0o077)
    try:
        with application(resources).prepare(data(tmp_path / "out", "shell", workload={"workload_type": "slurm", "submit_carrier": "orvix", "wckey": "test-account"})) as context:
            build(context)
    finally:
        os.umask(old)
    assert (tmp_path / "out/logs").stat().st_mode & 0o777 == 0o755


def test_optional_template_does_not_hide_missing_nested_dependency(tmp_path, resources):
    put(resources, "config/optional.j2", "{% include 'missing-required.j2' %}")
    app = application(resources, outputs=(TemplateOutput("config/optional.j2", "optional.txt", required=False),))
    with app.prepare(data(tmp_path / "out")) as context:
        with pytest.raises(BuildError) as captured:
            build(context)
    assert isinstance(captured.value.original, TemplateNotFound)
    assert statuses(captured.value.result)["config"] == "failed"


def test_disabled_component_does_not_require_its_declared_resource(tmp_path, resources):
    app = application(resources, resource_entries=(
        ResourceEntry("scripts/on", "scripts/on", executable=True, required=True),
        ResourceEntry("scripts/off-missing", "scripts/off-missing", required=True),
    ))
    with app.prepare(data(tmp_path / "out")) as context:
        result = build(context)
    assert result.complete
    assert not (tmp_path / "out/scripts/off-missing").exists()




def test_context_suite_builder_receives_the_prepared_context(tmp_path, resources):
    calls = []
    def builder(context, engine):
        calls.append(context)
        suite = engine.Suite(context.config.workflow_name)
        suite.add_variables({"ECF_FILES": str(context.paths.jobs_dir / "on"),
                             "ECF_INCLUDE": str(context.paths.config_dir)})
        suite.add_task("task")
        return suite
    app = application(resources, suite_builder=None, context_suite_builder=builder)
    with app.prepare(data(tmp_path / "old"), output_repo_base=tmp_path / "effective") as context:
        result = build(context)
        single = run_stage(context, "workflow")
        assert calls == [context, context]
        assert all(value is context for value in calls)
        assert result.complete and not single.complete
        assert str(context.paths.jobs_dir / "on") in context.paths.workflow_output.read_text()


def test_config_and_context_suite_builders_are_mutually_exclusive(resources):
    from takflow.config import ConfigValidationError
    with pytest.raises(ConfigValidationError) as error:
        application(resources, context_suite_builder=lambda context, engine: None)
    assert error.value.diagnostics[0].code == "APPLICATION_BUILDER_CONFLICT"


@pytest.mark.parametrize("mode", ["ecflow", "shell"])
def test_machine_fragment_whitespace_has_an_explicit_native_boundary(tmp_path, resources, mode):
    put(resources, "machine/site/env/with space.sh", "VALUE=ready\n")
    job = resources / "jobs/on/task.sh.j2"
    job.write_text(job.read_text().replace("env/runtime.sh", "env/with space.sh"))
    with application(resources).prepare(data(tmp_path / "output", mode)) as context:
        if mode == "ecflow":
            with pytest.raises(BuildError) as error:
                build(context)
            assert error.value.original.diagnostic.code == "BUILD_MACHINE_REFERENCE"
            assert not (context.paths.output_root / "generation_manifest.json").exists()
        else:
            assert build(context).complete


@pytest.mark.parametrize('enabled', [False, True])
def test_credential_selection_uses_effective_config(tmp_path, resources, enabled):
    from takflow.config import BaseWorkflowConfig

    class CredentialConfig(BaseWorkflowConfig):
        enable_credential: bool = False

    put(resources, 'config/credential_workflow.sh.j2', 'export TOKEN=unused\n')
    credential = put(tmp_path, 'credential.yaml', 'token: synthetic\n', 0o600)
    app = application(resources, config_type=CredentialConfig,
                      credential_enabled=lambda config: config.enable_credential,
                      extensions=(credentials(resources),))
    with app.prepare(data(tmp_path / 'out', enable_credential=enabled)) as context:
        result = build(context, credential_file=credential if enabled else None)
    assert statuses(result)['credential'] == ('passed' if enabled else 'skipped')
    assert (tmp_path / 'out/config/credential.sh').exists() == enabled


def test_required_machine_source_cannot_be_satisfied_by_stale_output(tmp_path, resources):
    app = application(resources, required_machine_fragments=('env/runtime.sh',))
    with app.prepare(data(tmp_path / 'out')) as context:
        build(context)
    (resources / 'machine/site/env/runtime.sh').unlink()
    assert (tmp_path / 'out/machine/site/env/runtime.sh').exists()
    with app.prepare(data(tmp_path / 'out')) as context, pytest.raises(BuildError) as caught:
        build(context)
    assert statuses(caught.value.result)['resource'] == 'failed'
    assert statuses(caught.value.result)['config'] == 'not_run'
    assert not (tmp_path / 'out/generation_manifest.json').exists()
    assert any(item['code'] == 'BUILD_MACHINE_FRAGMENT_REQUIRED' for item in caught.value.result.diagnostics)


@pytest.mark.parametrize('mode', ['shell', 'takler'])
def test_sourced_config_values_are_shell_literals(tmp_path, resources, mode):
    import subprocess
    literal = "space ' dollar $literal"
    app = application(resources, supported_modes=('shell', 'ecflow', 'takler'), variables=lambda config: {'VALUE': literal})
    with app.prepare(data(tmp_path / 'out', mode=mode)) as context:
        run_stage(context, 'config')
        output = subprocess.check_output(['bash', '-c', context.paths.config_file.read_text() + '\nprintf "%s" "$VALUE"'], text=True)
    assert output == literal


def test_required_resource_input_checks_current_layers_before_writing(tmp_path, resources):
    app = application(resources, required_resource_inputs=lambda config: ('jobs/on/task.sh.j2',))
    with app.prepare(data(tmp_path / 'out')) as context:
        build(context)
    (resources / 'jobs/on/task.sh.j2').unlink()
    with app.prepare(data(tmp_path / 'out')) as context, pytest.raises(BuildError) as caught:
        build(context)
    assert statuses(caught.value.result)['resource'] == 'failed'
    assert statuses(caught.value.result)['config'] == 'not_run'
    assert any(item['code'] == 'BUILD_RESOURCE_INPUT_REQUIRED' for item in caught.value.result.diagnostics)
    assert not (tmp_path / 'out/generation_manifest.json').exists()
