"""Choose the execution policy for a rendered job from its effective resources."""
from __future__ import annotations

from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
import re
import warnings

from takflow.jobs.scripts import _ecflow_invocation


class LifecycleConflict(ValueError):
    """A public job cannot safely combine the selected execution policies."""


@dataclass(frozen=True)
class Resources:
    carrier: str
    scheduler: str
    job_type: str


def header_layers(output: Path, sources, layers, entries, *, full=False) -> dict[str, str]:
    """Use actual copy origins, or resolve the same mappings for a separate job stage."""
    package = Path(str(files("takflow").joinpath("resources")))

    def owner(path):
        source = sources.get(str(output / path))
        if source:
            return source.get("layer", "generated")
        if not full:
            for layer, root in reversed(layers):
                for src, dest in reversed(entries):
                    if path.is_relative_to(dest) and (root / src / path.relative_to(dest)).is_file():
                        return layer
        return "unavailable"

    include = Path("ecflow/include")
    owners = {name: owner(include / "common" / f"{name}.h") for name in ("head", "tail")}
    if "takflow" in owners.values() and dict(layers).get("takflow") != package:
        raise LifecycleConflict("The takflow layer name is reserved for the packaged resources.")
    if owners["head"] == "takflow":
        # Never satisfy a full build with files left over from a previous run.
        for file in (package / include / "takflow").glob("*.h"):
            path = file.relative_to(package)
            if owner(path) != "takflow" or not (output / path).is_file():
                raise LifecycleConflict(f"Missing or overridden runtime {path}. "
                                        "Publish the complete ecflow/include directory from TakFlow.")
    return owners


# Only tokens emitted by the Jinja helpers are expanded. Inline contents stay
# opaque and a header assigned to an unused Jinja variable does not count.
_TOKEN = re.compile(r"\0takflow:(call|resource):(\d+)\0")


def _public_includes(text: str):
    """Read native directives outside literal blocks."""
    literal = False
    offset = 0
    for line in text.splitlines(keepends=True):
        words = line.split()
        if words[:1] == ["%end"]:
            literal = False
        elif words[:1] in (["%nopp"], ["%comment"], ["%manual"]):
            literal = True
        elif not literal and words[:1] == ["%include"] and len(words) == 2:
            yield words[1], offset
        offset += len(line)


class JobLifecycle:
    """One render, including nested resource templates and all business calls."""

    def __init__(self, config, owners):
        self.config = config
        self.owners = owners
        self.resources: list[Resources] = []
        self.calls: list[str] = []

    def resource(self, block: str, carrier: str, values) -> str:
        self.resources.append(Resources(carrier, values["scheduler"], values.get("job_type", "serial")))
        return f"\0takflow:resource:{len(self.resources) - 1}\0{block}"

    def invocation(self, command: str) -> str:
        self.calls.append(command)
        # Preserve a line break even when a following Jinja tag strips whitespace.
        token = f"\0takflow:call:{len(self.calls) - 1}\0"
        if self.config.workflow_mode != "ecflow" and self.config.script_invoke_mode != "inline":
            return token
        return token + "\n"

    def _foreground_reason(self, includes, calls, headers, resource):
        if not calls:
            return "no-invocation"
        if self.config.workflow_mode != "ecflow":
            return "non-ecflow"
        if resource is None:
            return "no-resource-declaration"
        if self.config.workload.submit_carrier != "orvix" or resource.carrier != "orvix":
            return "other-carrier"
        heads = [at for name, at in includes if name == "<common/head.h>"]
        tails = [at for name, at in includes if name == "<common/tail.h>"]
        if not heads or not tails:
            return "application-includes"
        if self.owners != {"head": "takflow", "tail": "takflow"}:
            return "application-resources"
        if not (len(heads) == len(tails) == 1
                and headers[0].start() < heads[0] < calls[0].start() < tails[0]
                and calls[-1].end() < tails[0]):
            raise LifecycleConflict("Use one resource declaration, one public head, the business calls and one tail, "
                                    "in that order. Use exit 0 in the business script to skip work.")
        return None

    def render(self, text: str):
        tokens = list(_TOKEN.finditer(text))
        headers = [m for m in tokens if m[1] == "resource"]
        calls = [m for m in tokens if m[1] == "call"]
        if len(headers) > 1 and calls:
            raise LifecycleConflict("Declare only one resource header for a job with business calls.")
        resource = self.resources[int(headers[0][2])] if headers else None
        includes = list(_public_includes(text)) if self.config.workflow_mode == "ecflow" else []
        reason = self._foreground_reason(includes, calls, headers, resource)
        if reason == "application-resources":
            warnings.warn(f"Application owns ecFlow callbacks for {self.owners}. "
                          "TakFlow process group cleanup is disabled for these resources.", stacklevel=2)
        record = {
            "mode": self.config.script_invoke_mode if calls else None,
            "calls": len(calls),
            "carrier": resource.carrier if resource else None,
            "scheduler": resource.scheduler if resource else None,
            "job_type": resource.job_type if resource else None,
            "header_layers": self.owners,
            "condition": None if reason else "always",
            "reason": reason,
        }
        if not reason:
            head = next(at for name, at in includes if name == "<common/head.h>")
            end = text.index("\n", head) + 1
            runtime = ["%include <takflow/group.h>"]
            if resource.job_type == "parallel":
                runtime.extend(("if [[ $ecf_backend == slurm ]]; then", "%include <takflow/mpi.h>", "fi"))
            text = text[:end] + "\n".join(runtime) + "\n" + text[end:]

        def expand(match: re.Match[str]) -> str:
            if match[1] == "resource":
                return ""
            command = self.calls[int(match[2])]
            if reason == "non-ecflow" and record["mode"] != "inline":
                return command
            if reason:
                return f"(\n:\n{command}\n)"
            # Bash 4 may otherwise leave a shell between the group leader and the script.
            if record["mode"] == "external":
                command = "exec " + command
            return _ecflow_invocation(command)

        return _TOKEN.sub(expand, text), record
