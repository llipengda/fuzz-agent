import json
from pathlib import Path
from typing import cast

from prompts import join_prompt_sections
from prompts import common as common_prompts
from prompts import datamodel as datamodel_prompts
from core.agent import build_agent_graph
from core.interaction import report_progress
from pipeline.peach_steps.common import PeachStepMixin
from core.ui import UI, ask_reuse_diagnosis


_PEACH_DSL_GUIDE = Path(__file__).resolve().parents[2] / "agent-reference" / "peach-dsl.md"
_PEACH_SDK_GUIDE = _PEACH_DSL_GUIDE.with_name("llm-peach-sdk.md")


def _diagnosis_issues(path: Path) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    raw: object = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or raw.get("status") != "ok" or not isinstance(raw.get("issues"), list):
        raise ValueError("DataModel diagnosis must contain status=ok and an issues array")
    custom: list[dict[str, object]] = []
    dsl: list[dict[str, object]] = []
    for value in raw["issues"]:
        if not isinstance(value, dict):
            raise ValueError("DataModel diagnosis issue must be an object")
        issue = cast(dict[str, object], value)
        kind = issue.get("error_type", "datamodel")  # Existing reports remain usable.
        if kind not in {"datamodel", "custom_data_element"}:
            raise ValueError(f"Unknown DataModel diagnosis error_type: {kind}")
        if issue.get("action") not in {"modify_existing", "add_packet_type"}:
            raise ValueError("Unknown DataModel diagnosis action")
        if kind == "custom_data_element" and issue["action"] != "modify_existing":
            raise ValueError("Custom DataElement repair must modify an existing implementation")
        (custom if kind == "custom_data_element" else dsl).append(issue)
    return custom, dsl


def _custom_repair_files(issues: list[dict[str, object]], source_dir: Path) -> tuple[Path, ...]:
    root = source_dir.resolve()
    files: list[Path] = []
    for issue in issues:
        locations = issue.get("locations")
        if not isinstance(locations, list) or not locations:
            raise ValueError("Custom DataElement diagnosis needs source locations")
        for location in locations:
            if not isinstance(location, dict) or not isinstance(location.get("source_file"), str):
                raise ValueError("Custom DataElement location needs source_file")
            path = Path(location["source_file"])
            if path.parent == Path("."):
                path = root / path
            path = path.resolve()
            if path.parent != root or path.suffix != ".cs" or not path.is_file():
                raise ValueError(f"Custom DataElement repair must target existing C# files in {root}: {path}")
            if path not in files:
                files.append(path)
    return tuple(files)


def _reusable_diagnosis(path: Path) -> bool:
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return False
    return (
        isinstance(report, dict)
        and report.get("status") == "ok"
        and not report.get("custom_type_repair_applied")
    )


def _validator_summary(output: str) -> str | None:
    return next(
        (
            line.strip()
            for line in reversed(output.splitlines())
            if "tests passed." in line
            and (
                line.strip().startswith("[PASS]")
                or line.strip().startswith("[FAIL]")
            )
        ),
        None,
    )


def _datamodel_repair_read_files(
    dsl_dir: Path, *additional_files: Path
) -> tuple[Path, ...]:
    """Return the exact files a Step 3 diagnosis or repair agent may read."""
    editable_modules = sorted(dsl_dir.glob("family_*.py"))
    candidates = (
        _PEACH_DSL_GUIDE,
        dsl_dir / "schema_manifest.json",
        dsl_dir / "shared_model.py",
        *editable_modules,
        *additional_files,
    )
    return tuple(dict.fromkeys(path.resolve() for path in candidates))


def _datamodel_diagnosis_read_files(
    dsl_dir: Path, *additional_files: Path
) -> tuple[Path, ...]:
    """Return diagnosis inputs, including the generated root as read-only context."""
    return _datamodel_repair_read_files(
        dsl_dir,
        dsl_dir / "root.py",
        _PEACH_SDK_GUIDE,
        dsl_dir.parent / "data_type_analysis.json",
        dsl_dir.parent / "DataElements" / "manifest.json",
        *sorted((dsl_dir.parent / "DataElements").glob("*.cs")),
        *additional_files,
    )


class DatamodelValidationSteps(PeachStepMixin):
    def verify_datamodel(self):
        report_progress(2, '正在使用数据包检查解析与还原结果…')
        cmd = [
            "./scripts/validation/validate_datamodel.sh",
            self.protocol_lower,
            self.seed_dir,
        ]
        result = UI.run_with_live_output(
            cmd, title="Running Datamodel Tests"
        )

        summary = _validator_summary(result.stdout)
        UI.panel(f"Result: [bold]{summary or 'validator failed'}[/bold]")

        if summary is not None and summary.startswith("[FAIL]"):
            return False, result.stdout
        if summary is not None and summary.startswith("[PASS]"):
            return True, result.stdout

        return (
            False,
            "Verification script did not complete as expected.\n" + result.stdout,
        )

    def diagnose_datamodel_failure(self, test_output: str) -> str:
        """Produce a small, actionable diagnosis from the DataModel and logs."""
        output_dir = Path("./llm/peach") / self.protocol_lower
        dsl_dir = output_dir / "datamodel_dsl"
        log_dir = output_dir / "dm_test_logs"
        converted_report_path = output_dir / "datamodel_error_report.txt"
        report_path = output_dir / "datamodel_diagnosis.json"
        report: dict[str, object] = {
            "status": "error",
            "summary": "Diagnosis has not completed.",
            "issues": [],
        }
        diagnosis_completed = False

        try:
            report_path.unlink(missing_ok=True)
            (output_dir / "datamodel_error_report.json").unlink(missing_ok=True)
            validator_summary = _validator_summary(test_output) or "validator failed"
            if not converted_report_path.is_file():
                raise RuntimeError(
                    "Datamodel test script did not generate the DSL error report: "
                    f"{converted_report_path}"
                )
            prompt = datamodel_prompts.diagnosis(
                protocol_name=self.protocol_name,
                validator_summary=validator_summary,
                converted_report_path=converted_report_path,
                log_dir=log_dir,
                dsl_dir=dsl_dir,
                report_path=report_path,
                protocol_lower=self.protocol_lower,
            )
            diagnosis_agent_graph = build_agent_graph(
                retriever=self.retriever,
                config=self.diagnosis_agent_config,
                tool_names={
                    "Read_File",
                    "Search_Files",
                    "RFC_Search",
                    "Search_Class",
                    "Write_File",
                },
                read_files=_datamodel_diagnosis_read_files(
                    dsl_dir, converted_report_path
                ),
                write_files=(report_path,),
            )
            self.call_agent(
                prompt,
                "Step 3: Datamodel Failure Diagnosis",
                agent_graph=diagnosis_agent_graph,
            )
            diagnosis = report_path.read_text(encoding="utf-8")
            _diagnosis_issues(report_path)
            diagnosis_completed = True
        except Exception as error:
            UI.warn(f"Datamodel LLM diagnosis failed: {error}")
            report["error"] = str(error)
            report_path.unlink(missing_ok=True)
            diagnosis = json.dumps(report, indent=2, ensure_ascii=False)

        if diagnosis_completed:
            UI.success(f"Datamodel diagnosis saved to {report_path}.")
        UI.panel(
            diagnosis,
            title="Datamodel LLM Diagnosis",
            border_style="cyan",
            expand=True,
        )
        if not diagnosis_completed:
            raise RuntimeError(
                "DataModel diagnosis agent did not write a diagnosis report"
            )
        return diagnosis

    def _repair_custom_data_elements(
        self, diagnosis_path: Path, issues: list[dict[str, object]], hint: str | None,
    ) -> None:
        from core.dotnet_tools import validate_custom_plugin

        analysis_path, source_dir, dll_path = self._data_type_paths()
        targets = _custom_repair_files(issues, source_dir)
        manifest_path = source_dir / "manifest.json"
        raw: object = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(raw, list) or not raw:
            raise ValueError("Custom DataElement manifest must be a nonempty array")
        expected: list[dict[str, str]] = []
        for entry in raw:
            keys = ("wire_type", "element_name", "class_name")
            if not isinstance(entry, dict) or not all(isinstance(entry.get(key), str) and entry[key] for key in keys):
                raise ValueError("Invalid custom DataElement manifest entry")
            expected.append({key: entry[key] for key in keys})
        selected_report = diagnosis_path.with_name("datamodel_custom_type_diagnosis.json")
        selected_report.write_text(json.dumps({"status": "ok", "issues": issues}, ensure_ascii=False, indent=2), encoding="utf-8")
        agent = build_agent_graph(
            retriever=self.retriever, config=self.datamodel_autofix_agent_config,
            tool_names={"Read_File", "Search_Files", "Search_Class", "Write_File", "Apply_Patch"},
            read_files=(_PEACH_SDK_GUIDE, selected_report, analysis_path, manifest_path,
                        *sorted(source_dir.glob("*.cs"))),
            write_files=targets, write_roots=(),
        )
        prompt = datamodel_prompts.custom_data_element_repair(
            protocol_name=self.protocol_name, diagnosis_path=selected_report,
            source_files=targets,
        )
        if hint:
            prompt = join_prompt_sections(prompt, common_prompts.user_guidance(hint=hint))
        compile_error = ""
        for attempt in range(4):
            self.call_agent(
                join_prompt_sections(prompt, compile_error),
                "Step 3: Custom DataElement Repair", agent_graph=agent,
            )
            try:
                self._compile_custom_data_elements(source_dir, dll_path)
                validate_custom_plugin(dll_path, expected)
                break
            except RuntimeError as error:
                if attempt == 3:
                    raise
                compile_error = "Host compilation/registration failed; correct only the diagnosed C# files:\n" + str(error)
        # Keep the evidence, but never reuse this pre-repair diagnosis on the
        # next failing verification. Cascading DSL symptoms must be re-diagnosed.
        report = json.loads(diagnosis_path.read_text(encoding="utf-8"))
        report["custom_type_repair_applied"] = True
        diagnosis_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    def step_3_datamodel_validation_and_fix(self):
        UI.title("Step 3: Datamodel Validation & Fix")

        def fix_fn(test_output: str, hint: str | None) -> None:
            diagnosis_path = (
                Path("./llm/peach")
                / self.protocol_lower
                / "datamodel_diagnosis.json"
            )
            reuse_diagnosis = _reusable_diagnosis(diagnosis_path) and ask_reuse_diagnosis(
                self.protocol_lower
            )
            if reuse_diagnosis:
                UI.success(
                    f"Reusing existing diagnosis from {diagnosis_path}."
                )
            if not reuse_diagnosis:
                UI.warning_rule("Step 3: Diagnosing Datamodel Failure")
                self.diagnose_datamodel_failure(test_output)

            custom_issues, dsl_issues = _diagnosis_issues(diagnosis_path)
            if custom_issues:
                UI.warning_rule("Step 3: Repairing Custom DataElements")
                self._repair_custom_data_elements(diagnosis_path, custom_issues, hint)
                return  # The existing loop re-verifies the complete DataModel.
            if not dsl_issues:
                raise RuntimeError("DataModel diagnosis contains no actionable issues")

            dsl_dir = diagnosis_path.parent / "datamodel_dsl"
            autofix_agent_graph = build_agent_graph(
                retriever=self.retriever,
                config=self.datamodel_autofix_agent_config,
                tool_names={
                    "Read_File",
                    "Search_Files",
                    "RFC_Search",
                    "Write_File",
                    "Apply_Patch",
                    "Validate_Peach_DSL_Module",
                },
                read_files=_datamodel_repair_read_files(
                    dsl_dir, diagnosis_path
                ),
                write_roots=(dsl_dir,),
            )

            UI.warning_rule("Step 3: Applying Datamodel Auto-fix")
            prompt = datamodel_prompts.repair(
                protocol_name=self.protocol_name,
                protocol_lower=self.protocol_lower,
            )
            if hint:
                prompt = join_prompt_sections(prompt, common_prompts.user_guidance(hint=hint))

            self.call_agent(
                prompt,
                "Step 3: Datamodel Validation & Fix",
                agent_graph=autofix_agent_graph,
            )
            # Validate the manifest, regenerate the derived root, compile the
            # complete DSL, and expose additions to all downstream steps.
            self._repair_datamodel_assembly(allow_packet_type_additions=True)

        self.fix_verify_loop(
            "Step 3: Datamodel Validation & Fix",
            self.verify_datamodel,
            fix_fn,
        )
