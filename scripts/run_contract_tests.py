#!/usr/bin/env python3
"""Run a declared CI contract suite and reject missing or disabled checks."""
from __future__ import annotations

import argparse
import importlib
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
REQUIRED = {
    "base": (
        "tests/test_bash_contract.py::test_deferred_header_must_select_bash",
        "tests/test_bash_contract.py::test_external_entry_preserves_interpreter_argv_and_exit[True-shell]",
        "tests/test_bash_contract.py::test_incompatible_fragment_names_both_inputs[invoke_script-ecflow]",
        "tests/test_job_execution.py::test_inline_is_a_subshell_not_a_function[return 0-2]",
        "tests/test_job_execution.py::test_inline_is_a_subshell_not_a_function[local hidden-1]",
        "tests/test_artifact_checks.py::test_checks_do_not_load_an_application_or_publish_a_manifest",
        "tests/test_artifact_checks.py::test_unavailable_engine_only_affects_selected_checks",
        "tests/test_artifact_checks.py::test_default_build_leaves_shell_and_definition_checks_to_the_caller",
        "tests/test_artifact_checks.py::test_check_distinguishes_syntax_from_tool_failure_without_writing[json]",
        "tests/test_artifact_checks.py::test_check_on_partial_output_does_not_upgrade_a_failed_build",
        "tests/test_extension_composition.py::test_composed_choices_and_extension_data_share_effective_config",
        "tests/test_extension_composition.py::test_extension_context_conflicts_restore_brand_without_exposing_values",
        "tests/test_extension_composition.py::test_composed_variables_cannot_replace_framework_values",
        "tests/test_extension_composition.py::test_extension_output_collisions_keep_sensitive_partial_results_private",
        "tests/test_optional_inputs.py::test_optional_declarations_share_one_effective_config",
        "tests/test_optional_inputs.py::test_optional_layers_receive_the_resolved_default_resource_factory",
        "tests/test_optional_inputs.py::test_later_selectors_receive_resolved_preceding_layer_fields",
        "tests/test_optional_inputs.py::test_selected_followup_layer_shares_final_sources_across_stages",
        "tests/test_optional_inputs.py::test_optional_layers_outputs_and_fragments_use_standard_stages",
        "tests/test_optional_inputs.py::test_required_layer_inputs_cannot_fall_back_to_another_layer_or_stale_output",
        "tests/test_optional_inputs.py::test_required_extra_config_outputs_are_stage_inputs",
        "tests/test_build.py::test_complete_pipeline_and_native_artifact_roles",
        "tests/test_generation_resource_checks.py::test_declared_mappings_copy_files_directories_and_exact_modes",
        "tests/test_generation_resource_checks.py::test_required_mapping_reports_missing_source_before_copying",
        "tests/test_build.py::test_full_build_cannot_reuse_a_script_removed_from_sources",
        "tests/test_build.py::test_rebuild_falls_back_to_packaged_files_one_at_a_time",
        "tests/test_build.py::test_broken_public_file_override_fails_instead_of_using_default",
        "tests/test_build.py::test_full_build_can_include_a_script_generated_by_config",
        "tests/test_build.py::test_required_resource_input_checks_current_layers_before_writing",
        "tests/test_application.py::test_configured_extension_root_uses_source_and_override_bases",
        "tests/test_build.py::test_required_machine_source_cannot_be_satisfied_by_stale_output",
        "tests/test_build.py::test_sourced_config_values_are_shell_literals",
        "tests/test_build.py::test_credential_selection_uses_effective_config",
        "tests/test_build.py::test_context_suite_builder_receives_the_prepared_context",
        "tests/test_flow_core.py::test_ecflow_script_command_quotes_a_real_local_filename",
        "tests/test_job_execution.py::test_arguments_are_literal_and_do_not_change_parent[external]",
        "tests/test_job_execution.py::test_shell_business_job[inline]",
        "tests/test_job_execution.py::test_shell_business_job[external]",
        "tests/test_cli.py::test_cli_and_python_full_build_are_equivalent[shell]",
        "tests/test_cli.py::test_controlled_failures_and_partial_results[partial]",
        "tests/test_cli.py::test_single_stages_share_preconditions_and_invalidate_manifest",
        "tests/test_cli.py::test_cli_reports_only_known_resource_migrations[text]",
        "tests/test_cli.py::test_config_failure_locates_the_field_and_preserves_previous_build[json]",
        "tests/test_build.py::test_complete_and_step_business_artifacts_are_equivalent[ecflow]",
        "tests/test_build.py::test_resource_copy_failure_retains_partial_output_and_stops",
        "tests/test_build.py::test_manifest_publish_failure_never_leaves_success",
        "tests/test_application.py::test_file_and_parameter_paths_use_different_bases",
        "tests/test_application.py::test_registries_restore_on_success_and_failure[validation]",
        "tests/test_application.py::test_registry_ownership_deduplicates_scopes_and_restores_base_exceptions",
        "tests/test_serialize_ecflow.py::test_suite_family_task_round_trip",
        "tests/test_jobspec.py::test_pydantic_fields_match_schema",
        "tests/test_runtime_orvix_variables.py::test_carrier_scope_and_explicit_local_declarations",
        "tests/test_config_validation.py::test_compatibility_ignores_extra_without_mutating_input",
        "tests/test_generation.py::test_definition_default_output_and_result[ecflow]",
        "tests/test_generation.py::test_missing_takler_dependency_is_not_wrapped",
        "tests/test_generation_checks.py::test_slsubmit6_generation_support_is_explicit[takler-slurm]",
        "tests/test_generation_checks.py::test_slsubmit6_generation_support_is_explicit[takler-donau]",
    ),
    "orvix": tuple(f"tests/test_conformance.py::{name}" for name in (
        "test_all_contract_vectors_are_exercised",
        "test_rendered_script_matches_committed_vector",
        "test_orvix_generate_matches_golden",
        "test_public_slurm_header_matches_orvix_conversion",
    )),
    "takler": ("tests/test_build_takler_contract.py::test_takler_pipeline_uses_real_native_json",
               "tests/test_build_takler_contract.py::test_native_takler_checks_isolate_explicit_job_paths_and_include_lookup") + tuple(f"tests/test_takler_current_contract.py::{name}" for name in (
        "test_backend_does_not_create_legacy_application_bunch",
        "test_suite_name_is_caller_supplied",
        "test_saved_suite_builds_and_loads_current_definition",
        "test_shared_resource_header_follows_takler_parent_edits",
        "test_built_takler_log_paths_follow_node_inheritance",
        "test_rendered_orvix_commands_bind_attempt_and_quote_paths",
        "test_takler_preprocesses_and_runs_business_job[inline]",
        "test_takler_preprocesses_and_runs_business_job[external]",
        "test_public_takler_lifecycle_uses_current_attempt[inline]",
        "test_public_takler_lifecycle_uses_current_attempt[external]",
        "test_real_orvix_generate_accepts_rendered_job_without_submit",
        "test_scheduler_orvix_commands_render_without_submission[slurm]",
        "test_scheduler_orvix_commands_render_without_submission[donau]",
        "test_direct_local_commands_run_current_job",
        "test_direct_slurm_is_rejected_before_setting_commands[serial]",
        "test_direct_slurm_is_rejected_before_setting_commands[parallel]",
        "test_unsupported_attributes_fail_with_stable_errors",
    )),
    "native": tuple(f"tests/test_native_ecflow_contract.py::{name}" for name in (
        "test_native_ecflow_parses_takflow_definition",
        "test_native_ecflow_checks_isolate_commands_includes_and_jobs",
        "test_native_ecflow_preprocesses_job_without_running_it",
        "test_native_ecflow_commands_use_current_try[orvix]",
        "test_native_ecflow_commands_use_current_try[slsubmit6]",
        "test_native_ecflow_commands_use_current_try[direct]",
        "test_native_ecflow_rejects_missing_job_include",
        "test_native_ecflow_executes_business_invocation[inline]",
        "test_native_ecflow_executes_business_invocation[external]",
        "test_native_serial_group_wait[inline]",
        "test_native_serial_group_wait[external]",
        *(f"test_native_shared_orvix_job[{scheduler}-{kind}-{mode}]"
          for scheduler in ("slurm", "donau") for kind in ("serial", "parallel") for mode in ("inline", "external")),
        "test_native_local_default_can_switch_to_either_queue",
        "test_native_bash_delivers_signals_during_invocation_and_wait[inline]",
        "test_native_bash_delivers_signals_during_invocation_and_wait[external]",
        "test_native_rebuild_reads_public_head_after_component_override_is_removed",
        "test_native_orvix_resource_variables_and_application_default",
        "test_native_orvix_placeholders_follow_task_and_family_edits",
        "test_native_shared_resource_header_follows_parent_edits[None]",
        "test_native_shared_resource_header_follows_parent_edits[False]",
        "test_native_shared_resource_header_follows_parent_edits[True]",
        "test_built_ecflow_log_paths_follow_node_inheritance[orvix]",
        "test_built_ecflow_log_paths_follow_node_inheritance[slsubmit6]",
        "test_native_pipeline_retains_machine_updates_without_regenerating_ecf",
    )),
}


def matches(nodeid: str, required: str) -> bool:
    return nodeid == required or nodeid.startswith(required + "[")


class ContractGate:
    """A green pytest exit is insufficient when required tests did not pass."""

    def __init__(self, required, *, allow_optional_skips=False, expected_count=None):
        self.required = tuple(required)
        self.allow_optional_skips = allow_optional_skips
        self.expected_count = expected_count
        self.passed = set()
        self.disabled = set()
        self.collected = 0
        self.deselected = 0
        self.errors = []

    def pytest_collection_finish(self, session):
        self.collected = len(session.items)
        ids = [item.nodeid for item in session.items]
        self.errors.extend(f"required test not collected: {name}" for name in self.required
                           if not any(matches(nodeid, name) for nodeid in ids))
        if self.expected_count is not None and self.collected != self.expected_count:
            self.errors.append(f"expected {self.expected_count} cases, collected {self.collected}")

    def pytest_deselected(self, items):
        self.deselected += len(items)

    def pytest_collectreport(self, report):
        if report.skipped:
            self.disabled.add(report.nodeid)

    def pytest_runtest_logreport(self, report):
        if report.skipped or hasattr(report, "wasxfail"):
            self.disabled.add(report.nodeid)
        elif report.when == "call" and report.passed:
            self.passed.add(report.nodeid)

    def pytest_sessionfinish(self, session, exitstatus):
        self.errors.extend(f"required test did not pass: {name}" for name in self.required
                           if not any(matches(nodeid, name) for nodeid in self.passed))
        self.errors.extend(f"required test was disabled: {nodeid}" for nodeid in sorted(self.disabled)
                           if any(matches(nodeid, name) for name in self.required))
        if not self.allow_optional_skips and self.disabled:
            self.errors.append("required suite contains skipped or xfailed checks: " + ", ".join(sorted(self.disabled)))
        if not self.collected or self.deselected:
            self.errors.append(f"invalid collection: {self.collected} collected, {self.deselected} deselected")
        if self.errors and exitstatus == pytest.ExitCode.OK:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED

    def pytest_terminal_summary(self, terminalreporter):
        for error in self.errors:
            terminalreporter.write_line("CONTRACT GATE FAILED: " + error, red=True)
        if not self.errors:
            terminalreporter.write_line(
                f"Contract gate: {len(self.required)} required checks passed; "
                f"{self.collected} collected; {len(self.disabled)} optional skips/xfails recorded"
            )


def preflight(suite):
    if suite == "base":
        for module in ("takler", "ecflow"):
            if importlib.util.find_spec(module) is not None:
                raise RuntimeError(f"base suite requires {module} to be absent")
    if suite in ("orvix", "takler"):
        binary = shutil.which(os.environ.get("ORVIX_BIN", "orvix"))
        if binary is None:
            raise RuntimeError("required orvix executable is unavailable; set ORVIX_BIN")
        os.environ["ORVIX_BIN"] = str(Path(binary).resolve())
        print(f"Required orvix binary: {os.environ['ORVIX_BIN']}", flush=True)
    if suite == "takler":
        repository = os.environ.get("TAKLER_REPO")
        if not repository:
            raise RuntimeError("set TAKLER_REPO to the checkout installed with its locked dependencies")
        repository = Path(repository).resolve()
        pin = (ROOT / "src/takflow/spec/takler/TAKLER_VERSION").read_text().strip()
        revision = subprocess.check_output(["git", "-C", str(repository), "rev-parse", "HEAD"], text=True).strip()
        if revision != pin:
            raise RuntimeError(f"takler checkout does not match TAKLER_VERSION: {revision}")
        if subprocess.check_output(["git", "-C", str(repository), "status", "--porcelain", "--untracked-files=no"], text=True):
            raise RuntimeError("takler checkout contains tracked changes")
        takler = importlib.import_module("takler")
        importlib.import_module("takler.server.scheduler")
        if not Path(takler.__file__).resolve().is_relative_to(repository / "src"):
            raise RuntimeError("imported takler does not originate from TAKLER_REPO")
        print(f"Required takler revision: {revision}; import: {takler.__file__}", flush=True)
    if suite == "native":
        ecflow = importlib.import_module("ecflow")
        if ecflow.__version__ != "5.12.0":
            raise RuntimeError(f"native suite requires ecFlow 5.12.0, got {ecflow.__version__}")
        print(f"Required native ecFlow: {ecflow.__file__}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("suite", choices=REQUIRED)
    args = parser.parse_args()
    os.chdir(ROOT)
    try:
        preflight(args.suite)
        required = REQUIRED[args.suite]
        for name in required:
            if not (ROOT / name.split("::", 1)[0]).is_file():
                raise RuntimeError(f"required test file is missing: {name}")
    except (ImportError, OSError, RuntimeError, subprocess.CalledProcessError) as error:
        print(f"CONTRACT DEPENDENCY FAILED: {error}", file=sys.stderr)
        return 2
    expected = None
    if args.suite == "orvix":
        from takflow.spec.jobspec.conformance import CASES, SCHEDULERS, VECTOR_NAMES
        # Vector inventory, model rendering, backend translations and three requeue policies.
        expected = 1 + len(CASES) + len(VECTOR_NAMES) * len(SCHEDULERS) + 3
    elif args.suite in ("takler", "native"):
        expected = len(required)
    targets = ["tests"] if args.suite == "base" else sorted({name.split("::", 1)[0] for name in required})
    gate = ContractGate(required, allow_optional_skips=args.suite == "base", expected_count=expected)
    return int(pytest.main([*targets, "-v", "-ra"], plugins=[gate]))


if __name__ == "__main__":
    raise SystemExit(main())
