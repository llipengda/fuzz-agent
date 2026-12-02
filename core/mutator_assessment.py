"""Review packet-local semantic value before creating managed mutator sources."""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import tempfile
from typing import cast

from prompts import mutators as mutators_prompts
from core.mutator_codegen import MutatorPlan, PacketMutatorPlan


SEMANTIC_VALUE_CRITERION = mutators_prompts.SEMANTIC_VALUE_CRITERION
_ROOT = Path(__file__).resolve().parents[1]
RANDOM_BASELINE_DOCUMENT = _ROOT / "agent-reference" / "random-mutation-baseline.md"


@dataclass(frozen=True)
class FieldAssessment:
    path: str
    operation: str
    generate: bool
    reason: str


@dataclass(frozen=True)
class PacketAssessment:
    packet_type: str
    fields: tuple[FieldAssessment, ...]


def assessment_path(packet: PacketMutatorPlan) -> Path:
    return packet.generated_file.with_name(
        packet.generated_file.name.removesuffix(".g.cs") + ".assessment.json"
    )


def assessment_prompt(plan: MutatorPlan, packet: PacketMutatorPlan) -> str:
    prefix = ""
    if packet.mutators:
        first = packet.mutators[0].path
        parent, separator, tail = first.partition(".packet_union.")
        alternative, dot, _ = tail.partition(".")
        if separator and dot:
            prefix = parent + separator + alternative + "."
    candidates = "\n".join(
        f"{index}|{spec.path.removeprefix(prefix) if prefix else spec.path}|{spec.operation}"
        for index, spec in enumerate(packet.mutators)
    )
    return mutators_prompts.assessment(
        plan_protocol=plan.protocol,
        packet_packet_type=packet.packet_type,
        plan_dsl_dir=plan.dsl_dir,
        packet_path_prefix=prefix or '(paths below are already rooted)',
        candidates=candidates,
    )


def _object(value: object, label: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a JSON object")
    record = cast(dict[object, object], value)
    if any(not isinstance(key, str) for key in record):
        raise ValueError(f"{label} must be a JSON object with string keys")
    return cast(dict[str, object], record)


def _text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a nonempty string")
    return value.strip()


def parse_assessment(text: str, packet: PacketMutatorPlan) -> PacketAssessment:
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = re.sub(r"^```(?:json)?\s*", "", stripped)
        stripped = re.sub(r"\s*```$", "", stripped)
    data = _object(json.loads(stripped), "assessment")
    raw_fields = data.get("decisions")
    if not isinstance(raw_fields, list):
        raise ValueError("assessment decisions must be a JSON array")
    candidates = packet.mutators
    decisions: dict[int, FieldAssessment] = {}
    for raw_field in cast(list[object], raw_fields):
        if not isinstance(raw_field, list):
            raise ValueError("each decision must be [candidate id, boolean, brief reason]")
        row = cast(list[object], raw_field)
        if len(row) != 3:
            raise ValueError("each decision must be [candidate id, boolean, brief reason]")
        index, generate, reason = row
        if type(index) is not int or index < 0 or index >= len(candidates) or index in decisions:
            raise ValueError(f"unexpected or duplicate candidate id: {index}")
        if not isinstance(generate, bool):
            raise ValueError(f"generate must be a JSON boolean for candidate {index}")
        decisions[index] = FieldAssessment(candidates[index].path, candidates[index].operation, generate, _text(reason, "reason"))
    missing = set(range(len(candidates))) - decisions.keys()
    if missing:
        raise ValueError("assessment omitted candidate ids: " + ", ".join(map(str, sorted(missing))))
    return PacketAssessment(packet.packet_type, tuple(decisions[index] for index in range(len(candidates))))


def filter_packet(packet: PacketMutatorPlan, assessment: PacketAssessment) -> PacketMutatorPlan:
    retained = {(field.path, field.operation) for field in assessment.fields if field.generate}
    specs = tuple(spec for spec in packet.mutators if (spec.path, spec.operation) in retained)
    if specs == packet.mutators:
        return packet
    return PacketMutatorPlan(packet.packet_type, packet.generated_file, packet.semantic_file,
                             packet.output_dll, specs)


def save_assessment(plan: MutatorPlan, packet: PacketMutatorPlan, assessment: PacketAssessment) -> Path:
    destination = assessment_path(packet)
    data = {
        "version": 2, "protocol": plan.protocol, "packet_type": assessment.packet_type,
        "criterion": SEMANTIC_VALUE_CRITERION,
        "fields": [{
            "path": field.path, "generate": field.generate, "reason": field.reason,
            "operation": field.operation,
        } for field in assessment.fields],
    }
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=destination.parent,
                                     prefix=destination.name + ".", delete=False) as stream:
        temporary = Path(stream.name)
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    try:
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)
    return destination


def assessment_notes(packet: PacketMutatorPlan) -> str:
    """Pass retained operation reasons, including legacy field-level reports."""
    path = assessment_path(packet)
    if not path.is_file():
        return ""
    data = _object(json.loads(path.read_text(encoding="utf-8")), "saved assessment")
    retained = {(spec.path, spec.operation) for spec in packet.mutators}
    fields = data.get("fields")
    if not isinstance(fields, list):
        raise ValueError("saved assessment fields must be a JSON array")
    notes: list[str] = []
    for raw_field in cast(list[object], fields):
        field = _object(raw_field, "saved field assessment")
        target = _text(field.get("path"), "path")
        # Version 1 stored one decision for all operations at a path.
        operations = ([field["operation"]] if data.get("version") == 2
                      else field.get("operations", []))
        if not isinstance(operations, list):
            raise ValueError("saved assessment operations must be a JSON array")
        for operation in operations:
            operation = _text(operation, "operation")
            if field.get("generate") is True and (target, operation) in retained:
                notes.append(f"{target} [{operation}]: {_text(field.get('reason'), 'reason')}")
    return "\n".join(notes)
