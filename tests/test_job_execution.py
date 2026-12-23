"""Execute business invocations and verify the parent job receives the script status."""

import os
import shlex
import subprocess

import pytest

from takflow.config import BaseWorkflowConfig
from takflow.jobs.render import render_jobs_from_directory


def render(tmp_path, body, mode, *, workflow="ecflow", template=None, script_path="scripts/business.sh"):
    repo = tmp_path / "repo"
    output = tmp_path / "output with spaces"
    (repo / "jobs").mkdir(parents=True)
    script = output / script_path
    script.parent.mkdir(parents=True)
    script.write_text("#!/usr/bin/env bash\n" + body + "\n")
    script.chmod(0o755)
    (repo / "jobs/task.sh.j2").write_text(
        template or f"{{{{ invoke_script({script_path!r}) }}}}"
    )
    config = BaseWorkflowConfig(
        project_base_dir=str(tmp_path), run_base_dir=str(tmp_path / "run"),
        workload={"workload_type": "shell"}, workflow_mode=workflow,
        script_invoke_mode=mode,
    )
    render_jobs_from_directory(config, repo, str(output))
    suffix = "ecf" if workflow == "ecflow" else "sh"
    return (output / f"jobs/task.{suffix}").read_text(), output


def execute(tmp_path, rendered, output, *, expected_status=0):
    # These fixtures contain only nopp/end directives, not includes or variables.
    body = "\n".join(
        line for line in rendered.splitlines() if line not in ("%nopp", "%end")
    )
    wrapper = """set -eu
ecflow_client() { printf '%s\n' "$*" >> "$CALLBACK_LOG"; }
ERROR() { rc=$?; trap - 0; set +e; ecflow_client --abort=trap; exit "$rc"; }
trap ERROR 0
ecflow_client --init=test
parent_dir=$PWD
parent_value=original
set -- parent-argument
""" + body + """
test "$PWD" = "$parent_dir"
test "$parent_value" = original
test "$1" = parent-argument
ecflow_client --complete
trap - 0
exit 0
"""
    log = tmp_path / "callbacks"
    result = subprocess.run(
        ["bash"], input=wrapper, text=True, capture_output=True, timeout=10,
        cwd=tmp_path,
        env={**os.environ, "OUTPUT_REPO_BASE": str(output), "CALLBACK_LOG": str(log)},
    )
    assert result.returncode == expected_status, result.stderr
    return result, log.read_text().splitlines()


@pytest.mark.parametrize("mode", ["inline", "external"])
@pytest.mark.parametrize("body,rc", [
    ("", 0),
    ("exit 0", 0),
    ("exit 1", 1),
    ("exit 7", 7),
    ("echo business-done", 0),
    ("# Empty marker task", 0),
    ("set -e\nfalse\necho should-not-run", 1),
    ("set +e\nexit 7", 7),
    ("set +e\nfalse\nexit 0", 0),
    ("parent_value=changed\ncd /\nexit 0", 0),
])
def test_ecflow_callbacks(tmp_path, mode, body, rc):
    rendered, output = render(tmp_path, body, mode)
    result, calls = execute(tmp_path, rendered, output, expected_status=rc)
    assert calls == ["--init=test", "--complete" if rc == 0 else "--abort=trap"]
    assert "should-not-run" not in result.stdout


@pytest.mark.parametrize("body,rc", [("return 0", 2), ("local hidden", 1)])
def test_inline_is_a_subshell_not_a_function(tmp_path, body, rc):
    rendered, output = render(tmp_path, body, "inline")
    assert "KSH_VERSION" not in rendered
    result, calls = execute(tmp_path, rendered, output, expected_status=rc)
    assert calls == ["--init=test", "--abort=trap"]
    assert body.split()[0] in result.stderr


def test_inline_inherits_errexit(tmp_path):
    rendered, output = render(tmp_path, "false\necho should-not-run", "inline")
    result, calls = execute(tmp_path, rendered, output, expected_status=1)
    assert calls == ["--init=test", "--abort=trap"]
    assert "should-not-run" not in result.stdout


@pytest.mark.parametrize("mode", ["inline", "external"])
@pytest.mark.parametrize("rc", [0, 7])
def test_multiple_calls_continue_only_after_success(tmp_path, mode, rc):
    template = """{{ invoke_script('scripts/business.sh', 'first') }}
{{ invoke_script('scripts/business.sh', 'second') }}"""
    body = f'echo "business:$1"\nexit {rc}'
    rendered, output = render(tmp_path, body, mode, template=template)
    count = 2 if mode == "inline" else 0
    assert rendered.count("# BEGIN script [build] output:scripts/business.sh\n") == count
    assert rendered.count("# END script [build] output:scripts/business.sh\n") == count
    result, calls = execute(tmp_path, rendered, output, expected_status=rc)
    assert result.stdout.splitlines() == (
        ["business:first", "business:second"] if rc == 0 else ["business:first"]
    )
    assert calls == ["--init=test", "--complete" if rc == 0 else "--abort=trap"]


@pytest.mark.parametrize("mode", ["inline", "external"])
def test_arguments_are_literal_and_do_not_change_parent(tmp_path, mode):
    script = 'scripts/business "step".sh'
    argument = "space ' quote; $(touch UNEXPECTED)"
    template = f"{{{{ invoke_script({script!r}, {argument!r}) }}}}"
    rendered, output = render(tmp_path, 'printf "%s\\n" "$1"', mode, template=template, script_path=script)
    result, calls = execute(tmp_path, rendered, output)
    assert result.stdout.strip() == argument
    assert not (tmp_path / "UNEXPECTED").exists()
    assert calls == ["--init=test", "--complete"]


@pytest.mark.parametrize("workflow", ["shell", "takler"])
def test_external_script_path_is_one_argument_in_legacy_renderer(tmp_path, workflow):
    rendered, output = render(tmp_path, "echo business", "external", workflow=workflow,
                              script_path='scripts/model "step".sh')
    result = subprocess.run(["bash"], input=rendered, text=True, capture_output=True,
                            env={**os.environ, "OUTPUT_REPO_BASE": str(output)}, timeout=10)
    assert result.returncode == 0, result.stderr
    assert result.stdout == "business\n"


def test_include_raw_keeps_same_shell_semantics(tmp_path):
    template = "{{ include_raw('scripts/business.sh') }}\ntest \"$loaded\" = yes"
    payload = "cat <<'PAYLOAD'\n# literal payload\n{{ not_jinja }}\nPAYLOAD\nloaded=yes"
    rendered, output = render(tmp_path, payload, "inline", template=template)
    assert "# BEGIN include [build] output:scripts/business.sh\n" in rendered
    assert "# END include [build] output:scripts/business.sh\n" in rendered
    assert payload in rendered
    result, calls = execute(tmp_path, rendered, output)
    assert result.stdout == "# literal payload\n{{ not_jinja }}\n"
    assert calls == ["--init=test", "--complete"]


BUSINESS_SCRIPT = "scripts/on/model's step.sh"
BUSINESS_ARGUMENT = "two words ' $(printf expanded) {{ RUN_TAG }}"


def build_business_workflow(tmp_path, workflow, mode):
    from takflow.build import build
    from test_build import application, data, put

    source = tmp_path / "resources"
    output = tmp_path / "workflow output"
    put(source, BUSINESS_SCRIPT, """#!/bin/bash -f
if [[ $BUSINESS_STATUS == recover ]]; then
    [[ ! -o errexit && ! -o nounset && ! -o pipefail ]] || exit 8
    false
    BUSINESS_STATUS=0
fi
set -e
files=(one two)
if [[ -o noglob ]]; then echo shebang-flag; fi
echo "$BUSINESS_INPUT | ${#files[@]} | {{ RUN_TAG }}"
if (( $# )); then
    [[ $# == 2 && -z $2 ]]
    echo "$1"
fi
cd /
export BUSINESS_INPUT=changed
set -- changed
set +u
trap 'echo child-exit' EXIT
if [[ $BUSINESS_STATUS == errexit ]]; then
    (exit 9)
fi
exit "$BUSINESS_STATUS"
""")
    if workflow == "takler":
        put(source, "takler/include/env.sh", 'export BUSINESS_INPUT="{{ RUN_TAG }}"\n')
        setup = '{% include "env.sh" %}\n'
    else:
        setup = 'export BUSINESS_INPUT="$RUN_TAG"\n'
    put(source, "scripts/on/setup.sh", setup)
    put(source, "config/config.sh.j2", "# domain configuration\n")
    put(source, "templates/runner.sh.j2", '#!/bin/bash\nexec "{{ paths.jobs_dir }}/on/task.sh"\n')
    put(source, "jobs/on/task.sh.j2", f"""#!/bin/bash
# stdout: {{{{ output_std_log_path }}}}
# stderr: {{{{ output_stderr_log_path }}}}
set -eu
set +f
trap 'echo parent-exit:$?' EXIT
. "{{{{ paths.config_file }}}}"
{{{{ include_raw('scripts/on/setup.sh') }}}}
if [[ $BUSINESS_STATUS == recover ]]; then
    set +eu
    set +o pipefail
fi
parent_dir=$PWD
parent_options=$-
{{{{ invoke_script({BUSINESS_SCRIPT!r}) }}}}
echo next-step
set -- owner
{{{{ invoke_script({BUSINESS_SCRIPT!r}, {BUSINESS_ARGUMENT!r}, '') }}}}
[[ $PWD == "$parent_dir" && $- == "$parent_options" ]]
[[ $BUSINESS_INPUT == "$RUN_TAG" && $# == 1 && $1 == owner ]]
echo done
""")

    def suite_builder(config, engine):
        suite = engine.Suite(config.workflow_name)
        suite.add_variables({"TAKLER_HOME": str(output / "home"),
                             "TAKLER_INCLUDE": str(output / "takler/include")})
        suite.add_task("run").add_variable("TAKLER_SCRIPT", str(output / "jobs/on/task.sh"))
        return suite

    app = application(source, suite_builder=suite_builder, variables=lambda config: {"RUN_TAG": "from-suite"})
    with app.prepare(data(output, workflow, mode, workflow_name="suite", machine_name=None)) as context:
        return build(context).workflow_output


def check_business_job(tmp_path, job, mode):
    script = tmp_path / "workflow output" / BUSINESS_SCRIPT
    line = "from-suite | 2 | {{ RUN_TAG }}"
    called = (["shebang-flag"] if mode == "external" else []) + [line]
    for status, rc in (("0", 0), ("7", 7), ("errexit", 9), ("recover", 0)):
        env = {**os.environ, "BUSINESS_STATUS": status}
        direct = subprocess.run([script], cwd=tmp_path, env={**env, "BUSINESS_INPUT": "from-suite"},
                                text=True, capture_output=True, timeout=10)
        assert direct.returncode == rc, direct.stderr
        assert direct.stdout.splitlines() == ["shebang-flag", line, "child-exit"]

        run = subprocess.run([job], cwd=tmp_path, env=env, text=True, capture_output=True, timeout=10)
        assert run.returncode == rc, run.stderr
        continued = ["next-step", *called, BUSINESS_ARGUMENT, "child-exit", "done"] if rc == 0 else []
        assert run.stdout.splitlines() == [*called, "child-exit", *continued, f"parent-exit:{rc}"]


@pytest.mark.parametrize("mode", ["inline", "external"])
def test_shell_business_job(tmp_path, mode):
    runner = build_business_workflow(tmp_path, "shell", mode)
    output = runner.parent
    script = output / BUSINESS_SCRIPT
    job = output / "jobs/on/task.sh"
    rendered = job.read_text()
    external_call = '"${OUTPUT_REPO_BASE}"/' + shlex.quote(BUSINESS_SCRIPT)
    assert (script.read_text() in rendered) == (mode == "inline")
    assert (external_call in rendered) == (mode == "external")
    assert f"# stdout: {output / 'logs/task.out'}" in rendered.splitlines()
    assert f"# stderr: {output / 'logs/task.err'}" in rendered.splitlines()
    for path in (runner, job, script):
        assert path.stat().st_mode & 0o777 == 0o755
    check_business_job(tmp_path, runner, mode)


def test_process_group_remains_explicit_outside_public_slurm_jobs(tmp_path):
    for workflow in ("ecflow", "shell"):
        for mode in ("inline", "external"):
            template = "{{ invoke_script('scripts/business.sh', process_group=true) }}"
            rendered, _ = render(tmp_path / workflow / mode, "exit 7", mode,
                                 workflow=workflow, template=template)
            default, _ = render(tmp_path / "default" / workflow / mode, "exit 7", mode,
                                workflow=workflow)
            assert "process_group.h" not in default
            if workflow == "ecflow":
                assert "%include <takflow/group.h>" in rendered
                assert 'wait "$ecf_child" || exit "$?"' in rendered
            else:
                assert rendered == default


@pytest.mark.parametrize("mode", ["inline", "external"])
@pytest.mark.parametrize("behavior,rc", [
    ("ok", 0), ("fail", 7), ("flush", 143), ("ignore", 143), ("orphan", 7),
])
def test_serial_process_group_shutdown(tmp_path, mode, behavior, rc):
    """The old worker must not observe the next attempt after the abort callback."""
    import signal
    import time
    from importlib.resources import files

    worker = tmp_path / "worker.py"
    worker.write_text("""import os, signal, time
from pathlib import Path

def mark(event):
    with open("events", "a") as stream:
        print(event, file=stream, flush=True)

def terminate(*_):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    mark("term")
    if os.environ["BEHAVIOR"] == "ignore":
        return
    time.sleep(.25)
    mark("flushed")
    raise SystemExit(143)

signal.signal(signal.SIGTERM, terminate)
Path("group").write_text(str(os.getpgrp()))
mark("ready")
for _ in range(1800):
    if Path("retry").exists():
        mark("overlap")
        break
    time.sleep(.01)
""")
    body = '''
case "$BEHAVIOR" in
  ok) exit 0 ;;
  fail) exit 7 ;;
  orphan)
    python3 "$WORKER" &
    while [ ! -s group ]; do sleep .01; done
    exit 7 ;;
  *) python3 "$WORKER" ;;
esac
'''
    rendered, output = render(
        tmp_path, body, mode, template="{{ invoke_script('scripts/business.sh', process_group=true) }}"
    )
    headers = files("takflow").joinpath("resources/ecflow/include")
    job = tmp_path / "job"
    source = "\n".join([headers.joinpath("common/head.h").read_text().replace(
                            "%include <takflow/attempt.h>", headers.joinpath("takflow/attempt.h").read_text()),
                        rendered.replace("%include <takflow/group.h>",
                                         headers.joinpath("takflow/group.h").read_text()),
                        headers.joinpath("common/tail.h").read_text()])
    job.write_text("\n".join(line for line in source.splitlines() if line not in ("%nopp", "%end")))
    client = tmp_path / "ecflow_client"
    client.write_text("""#!/bin/sh
echo "${1%%=*}" >> events
if [ "$1" = --abort=trap ]; then
    if [ -s group ] && /bin/kill -0 -- "-$(cat group)" 2>/dev/null; then
        echo live-at-abort >> events
    fi
    touch retry
fi
""")
    client.chmod(0o755)
    event_file = tmp_path / "events"
    env = dict(os.environ, PATH=f"{tmp_path}:{os.environ['PATH']}", BEHAVIOR=behavior,
               WORKER=str(worker), OUTPUT_REPO_BASE=str(output))
    with (tmp_path / "trace").open("w") as log, subprocess.Popen(
        ["bash", job], cwd=tmp_path, env=env, stdout=log, stderr=log, start_new_session=True
    ) as proc:
        try:
            if behavior in ("flush", "ignore"):
                until = time.monotonic() + 6
                while not (event_file.exists() and "ready" in event_file.read_text()):
                    assert proc.poll() is None and time.monotonic() < until
                    time.sleep(.01)
                proc.send_signal(signal.SIGTERM)
                time.sleep(.08)
                proc.send_signal(signal.SIGTERM)
            assert proc.wait(timeout=10) == rc, (tmp_path / "trace").read_text()
        finally:
            if proc.poll() is None:
                proc.kill()
                if (tmp_path / "group").exists():
                    pgid = int((tmp_path / "group").read_text())
                    try:
                        if pgid > 1 and os.getsid(pgid) == proc.pid:
                            os.killpg(pgid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
    events = event_file.read_text().splitlines()
    assert [e for e in events if e.startswith("--")] == [
        "--init", "--abort" if rc else "--complete"
    ]
    assert "overlap" not in events and "live-at-abort" not in events
    if behavior in ("flush", "orphan"):
        assert events.index("flushed") < events.index("--abort")
    if behavior == "ignore":
        assert "term" in events and "flushed" not in events
