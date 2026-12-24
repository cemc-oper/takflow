"""ORVIX resource variables must remain adjustable through ecFlow inheritance."""

import pytest

from takflow.config import SlurmWorkload
from takflow.flow import WorkflowEngine
from takflow.flow.backends.ecflow.backend import EcflowBackend
from takflow.jobs.submission import RECONCILED_KILL_CMD, set_runtime
from takflow.jobs.submission.variables import (
    ecflow_resource_variables,
    set_resource_variables,
)
from takflow.jobspec import TaskResource


def test_ecflow_resource_edits_contain_only_supplied_scalars():
    assert ecflow_resource_variables({
        "QUEUE": "normal", "WCKEY": "project", "APPLICATION": None, "MEMORY": "0",
        "NODES": 4, "TASKS_PER_NODE": 64, "REQUEUE": False, "JOB_NAME": "trial forecast",
        "JOB_OUTPUT": "%ECF_JOBOUT%.%j", "JOB_ERROR": "/log/%A_%a.err", "HH": "00",
    }) == {
        "QUEUE": "normal", "WCKEY": "project", "MEMORY": "0", "NODES": 4,
        "TASKS_PER_NODE": 64, "REQUEUE": "false", "JOB_NAME": "trial forecast",
        "JOB_OUTPUT": "%ECF_JOBOUT%.%%j", "JOB_ERROR": "/log/%%A_%%a.err", "HH": "00",
    }


@pytest.mark.parametrize("scheduler", ["slurm", "donau"])
@pytest.mark.parametrize("application", [None, "GRAPES"])
@pytest.mark.parametrize(("job_type", "queue", "expected_queue"), [
    ("serial", None, None),
    ("parallel", None, "parallel_queue"),
    ("serial", "custom", "custom"),
    ("parallel", "largemem", "largemem"),
])
def test_ecflow_resource_defaults_and_task_overrides(
    tmp_path, scheduler, application, job_type, queue, expected_queue,
):
    engine = WorkflowEngine(EcflowBackend())
    workload = SlurmWorkload(
        wckey="105-00-01", application=application, scheduler=scheduler,
        default_serial_queue="serial_queue", default_parallel_queue="parallel_queue",
    )
    suite = engine.Suite("s")
    set_runtime(suite, workload, engine)
    task = suite.add_task("t")
    set_runtime(task, workload, engine, TaskResource(
        job_type=job_type, queue=queue, time="01:00:00", nodes=2, ntasks_per_node=8,
    ))
    output = tmp_path / "s.def"
    engine.save_suite(suite, output)

    defaults, task_definition = output.read_text().split("task t\n", 1)
    assert "edit QUEUE 'serial_queue'" in defaults
    assert "edit WCKEY '105-00-01'" in defaults
    if expected_queue is None:
        assert "edit QUEUE " not in task_definition
    else:
        assert f"edit QUEUE '{expected_queue}'" in task_definition
    assert f"edit ORVIX_SCHEDULER '{scheduler}'" in defaults
    # A standalone definition has no output tree or bundled runtime.
    assert """edit ECF_KILL_CMD 'orvix kill "%ECF_JOB%.info.yaml"'""" in defaults
    assert "edit ECF_KILL_CMD " not in task_definition
    assert "edit ORVIX_SCHEDULER " not in task_definition
    assert "edit ECF_JOB_CMD " not in task_definition
    assert "edit WALLTIME '01:00:00'" in task_definition
    if job_type == "parallel":
        assert "edit NODES '2'" in task_definition
        assert "edit TASKS_PER_NODE '8'" in task_definition
    else:
        assert "edit NODES " not in task_definition
        assert "edit TASKS_PER_NODE " not in task_definition
    assert "edit WCKEY " not in task_definition
    assert "edit APPLICATION " not in task_definition
    if application is None:
        assert "edit APPLICATION " not in defaults
    else:
        assert "edit APPLICATION 'GRAPES'" in defaults


def test_unset_task_resources_preserve_inherited_or_script_defaults(tmp_path):
    engine = WorkflowEngine(EcflowBackend())
    suite = engine.Suite("s")
    set_runtime(suite, SlurmWorkload(wckey="project"), engine, TaskResource())
    output = tmp_path / "s.def"
    engine.save_suite(suite, output)
    text = output.read_text()
    assert "edit ECF_JOB_CMD " in text
    assert "edit WCKEY 'project'" in text
    for variable in ("WALLTIME", "NODES", "TASKS_PER_NODE"):
        assert f"edit {variable} " not in text


@pytest.mark.parametrize("carrier", ["orvix", "slsubmit6"])
def test_carrier_scope_and_explicit_local_declarations(tmp_path, carrier):
    engine = WorkflowEngine(EcflowBackend())
    suite = engine.Suite("suite")
    set_runtime(suite, SlurmWorkload(project="forecast", submit_carrier=carrier), engine)
    family = suite.add_family("model")
    set_resource_variables(family, TaskResource(
        job_type="parallel", queue="batch", nodes=4, ntasks_per_node=32,
        time="02:00:00", memory="8G",
    ))
    set_resource_variables(family.add_task("inherited"), TaskResource(time="00:40:00", memory=None))
    set_resource_variables(family.add_task("fixed"), TaskResource(
        job_type="parallel", queue="batch", nodes=4, requeue=False,
    ))
    path = tmp_path / "suite.def"
    engine.save_suite(suite, path)
    parents, children = path.read_text().split("task inherited\n")
    inherited, fixed = children.split("task fixed\n")
    assert "edit ECF_JOB_CMD " in parents and "edit WCKEY 'forecast'" in parents
    assert "edit QUEUE 'batch'" in parents and "edit MEMORY '8G'" in parents
    assert "edit WALLTIME '00:40:00'" in inherited
    assert "edit QUEUE 'batch'" in fixed and "edit NODES '4'" in fixed
    assert "edit REQUEUE 'false'" in fixed and "edit REQUEUE " not in inherited
    for key in ("QUEUE", "MEMORY", "NODES", "TASKS_PER_NODE"):
        assert f"edit {key} " not in inherited
    for key in ("ECF_JOB_CMD", "ECF_KILL_CMD", "WCKEY", "ORVIX_SCHEDULER"):
        assert f"edit {key} " not in children


def test_built_local_tasks_switch_to_direct_orvix_kill_under_parallel_family(tmp_path):
    from takflow.build import build
    from takflow.config import ShellWorkload
    from test_build import application, data, put

    def build_suite(config, engine):
        suite = engine.Suite(config.workflow_name)
        set_runtime(suite, config.workload, engine)
        family = suite.add_family("model")
        set_runtime(family, config.workload, engine, TaskResource(job_type="parallel"))
        set_runtime(family.add_task("prepare"), ShellWorkload(submit_carrier="orvix"), engine)
        family.add_task("forecast")
        return suite

    source = tmp_path / "src"
    put(source, "config/config.sh.j2", "# test\n")
    put(source, "jobs/on/task.sh.j2", "# test\n")
    raw = data(tmp_path / "out", machine_name=None, workload={"workload_type": "slurm", "project": "test"})
    with application(source, suite_builder=build_suite).prepare(raw) as ctx:
        path = build(ctx).workflow_output
    parents, tasks = path.read_text().split("task prepare\n")
    local, parallel = tasks.split("task forecast\n")
    assert parents.count(RECONCILED_KILL_CMD) == 1
    assert "edit ORVIX_SCHEDULER 'local'" in local
    assert RECONCILED_KILL_CMD in local
    assert "edit ECF_KILL_CMD" not in parallel
    # The standard build must not affect the next independent engine.
    standalone = build_suite(ctx.config, WorkflowEngine(EcflowBackend()))
    assert standalone.raw._variables["ECF_KILL_CMD"] == 'orvix kill "%ECF_JOB%.info.yaml"'


@pytest.mark.parametrize("backend,scheduler,carrier,enabled", [
    ("ecflow", "slurm", "orvix", True),
    ("ecflow", "donau", "orvix", True),
    ("ecflow", "slurm", "slsubmit6", False),
    ("ecflow", "local", "orvix", True),
    ("takler", "slurm", "orvix", False),
])
def test_reconciled_kill_is_a_scoped_ecflow_orvix_override(backend, scheduler, carrier, enabled):
    from types import SimpleNamespace

    from takflow.config import ShellWorkload
    from takflow.jobs.submission import set_reconciled_kill

    edits = {}
    node = SimpleNamespace(engine=SimpleNamespace(backend_type=backend), add_variable=edits.__setitem__)
    workload = (
        ShellWorkload(submit_carrier=carrier) if scheduler == "local" else
        SlurmWorkload(project="test", submit_carrier=carrier, scheduler=scheduler)
    )
    set_reconciled_kill(node, workload)
    if not enabled:
        assert edits == {}
        return
    assert list(edits) == ["ECF_KILL_CMD"]
    command = edits["ECF_KILL_CMD"]
    assert command.startswith('case "%ORVIX_SCHEDULER%" in slurm|donau) ')
    assert 'bash %OUTPUT_REPO_BASE%/utils/orvix_ecflow_kill.sh --info "%ECF_JOB%.info.yaml"' in command
    assert '>> "%ECF_JOB%.kill" 2>&1 ;; local) orvix kill "%ECF_JOB%.info.yaml"' in command
    assert '--scheduler "%ORVIX_SCHEDULER%"' in command
    assert all(item not in command for item in ("ECF_PASS", "ECF_RID", "--force", "python"))
    for field in ("NAME", "TRYNO", "HOST", "PORT"):
        assert f'"%ECF_{field}%"' in command

@pytest.mark.parametrize("carrier", ["orvix", "slsubmit6"])
@pytest.mark.parametrize("scope", ["suite", "family", "task", "conflict"])
def test_no_requeue_checks_the_declaring_scope_and_task(tmp_path, carrier, scope):
    engine = WorkflowEngine(EcflowBackend())
    suite = engine.Suite("suite")
    set_runtime(suite, SlurmWorkload(project="forecast", submit_carrier=carrier), engine)
    family = suite.add_family("model")
    task = family.add_task("forecast")
    origin = {"suite": suite, "family": family, "task": task, "conflict": family}[scope]
    if scope == "conflict":
        origin.add_variable("REQUEUE", "true")
        task.add_variable("REQUEUE", "false")
    else:
        set_resource_variables(origin, TaskResource(requeue=True))
    output = tmp_path / "suite.def"
    with pytest.raises(ValueError, match="GEN_SLURM_REQUEUE") as failure:
        engine.save_suite(suite, output)
    assert f"REQUEUE declared at {origin.path} " in str(failure.value)
    assert task.path in str(failure.value)
    assert not output.exists()


def test_donau_does_not_inherit_the_slurm_restriction(tmp_path):
    engine = WorkflowEngine(EcflowBackend())
    suite = engine.Suite("s")
    set_runtime(suite, SlurmWorkload(project="p", scheduler="donau"), engine)
    set_resource_variables(suite.add_task("d"), TaskResource(requeue=True))
    engine.save_suite(suite, tmp_path / "s.def")
