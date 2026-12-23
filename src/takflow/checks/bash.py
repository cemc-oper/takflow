"""Bash declarations for wrappers and fragments executed in the same interpreter."""
from __future__ import annotations

from pathlib import Path
import re
import shlex

from takflow.checks.diagnostics import GenerationCheckReport


_MACHINE_HEADER = re.compile(r"%include(?:nopp|once)?\s+<(?:[^>]*/)?shebang_([^/>]+)>")


def bash_declaration(text: str, subject: str, report: GenerationCheckReport, *,
                     stage: str = "job.render", ecflow: bool = False) -> list[str]:
    """Check an explicit interpreter without running it or echoing its arguments.

    A fragment with no declaration inherits Bash. An ecFlow machine header is
    expanded only when the concrete job is created.
    """
    first = text.lstrip().partition("\n")[0]
    machine = _MACHINE_HEADER.fullmatch(first) if ecflow else None
    if machine:
        if Path(machine[1]).stem == "bash":
            return ["bash"]
    elif not first.startswith("#!"):
        return []
    else:
        try:
            words = shlex.split(first[2:])
        except ValueError:
            words = []
        if words and Path(words[0]).name == "env":
            words = words[1:]
            if words[:1] == ["-S"]:
                words = words[1:]
        if words and Path(words[0]).name == "bash":
            return words
    report.fail("GEN_BASH_REQUIRED", stage, subject,
                "Use Bash for the job, its inline scripts and sourced fragments. "
                "Run other interpreters as executable programs with script_invoke_mode=external.")


def bash_wrapper(text: str, source: str, report: GenerationCheckReport, *, ecflow: bool = False) -> str:
    """Always place the literal or deferred shebang at byte zero."""
    if bash_declaration(text, source, report, ecflow=ecflow):
        return text.lstrip()
    return "#!/usr/bin/env bash\n" + text
