"""Model instructions for datamodel tasks."""

from pathlib import Path

from prompts import join_prompt_sections


DSL_MODEL_RULES = """\
DataModel structural, fixed-value, and generalization rules:
- Model RFC-defined length and count relationships whenever the documented DSL
  can express them. Connect a length/count field to the data it governs with
  `Blob[length]`, `String[length]`, `Block[length]`, `Array[element, count]`, or
  a supported field expression as appropriate. Prefer these relationships over
  an unrelated scalar plus an unbounded `Blob` or `Array`; do not leave a known
  relationship implicit merely because the supplied seeds still crack.
- Small, deterministic, side-effect-free helper functions may be defined at
  module scope when they reduce repeated declarations or substantially shorten
  the generated DSL. Do not define them as members of a `Schema` class. Give
  their parameters and return values Pyright-compatible type annotations.
  Helpers may construct DSL declarations, but must not perform I/O, mutate global
  state, dynamically evaluate code, or import non-DSL modules.
- DSL `fixed(value)` is allowed when, and only when, the RFC requires one exact
  wire value and matching that value is needed to crack the correct model or
  Choice branch. Typical valid cases are protocol magic/literals, packet type
  or opcode discriminators, and reserved bits or fixed flags that the RFC says
  MUST have one value. A fixed protocol version may be a token only when this
  model intentionally supports exactly that version.
- Every fixed value must be justified by RFC evidence. Put it
  on the smallest discriminating scalar/string in the packet-specific model.
  Do not tokenize a container or a larger byte region merely because it happens
  to distinguish the supplied samples.
- Do NOT use `fixed(...)` for lengths/counts, identifiers, sequence numbers,
  timestamps, checksums, payload data, optional content, variable flags, or an
  enum/version field with multiple valid values. If several exact alternatives
  require distinct cracking branches, model the alternatives explicitly and
  fix only each branch's true discriminator. A fixed value is not a substitute
  for a length reference, Optional, repetition, or a semantic constraint.
- The RFC defines the accepted wire-language; seeds are only examples and
  regression inputs. The DataModel must accept valid unseen packets, including
  other legal values, lengths, counts, option combinations, repetitions, and
  payload sizes for every requested packet type.
- Never copy a seed-observed value into `fixed(...)`, infer a fixed size or
  occurrence bound from the largest sample, remove an RFC-defined optional or
  alternate branch because no seed exercises it, or replace known structure
  with Blob just to make current seeds crack.
- During repair, fix the general RFC-level structural rule causing the failure
  and preserve all valid variants. Passing the supplied seeds is necessary but
  not sufficient; reject any repair that merely special-cases seed bytes,
  filenames, observed lengths, or the current corpus distribution.
""".strip()


DSL_SOURCE_STYLE = """\
DSL source style rules:
- Keep generated DSL modules compact and code-focused. Do not write module,
  class, or helper-function docstrings; section banners; separator lines; RFC
  summaries; or multi-line explanatory comment blocks.
- Omit comments for declarations whose meaning is already clear from the symbol,
  field name, DSL type, or fixed value.
- When a non-obvious field needs clarification, add at most one short end-of-line
  comment directly after that field declaration, using `field = DSL(...)  # ...`.
  Keep the comment on the same physical line as the field and state only the
  essential wire-format fact.
- Do not place standalone comments before or after fields. Prefer clear names and
  concise DSL declarations over prose.
""".strip()


def planning_json_repair(*, errors: str) -> str:
    return f"""Your planning output could not be parsed as JSON:
{errors}

Continue the original planning task in this conversation. Use Read_File to
inspect the listed files, then use Write_File to save corrected, complete JSON
to those same paths. Fix JSON syntax, quoting and escaping while preserving the
planned packet coverage and RFC semantics. Leave other valid files unchanged.
Do not replace the plan with a placeholder or merely return JSON in your reply.
The host will parse both planning files again after your repair.
"""


def assembly_repair(
    *,
    protocol_name: str,
    error: str,
    manifest_path: str | Path,
    root_path: str | Path,
    module_paths: str,
) -> str:
    return join_prompt_sections(
        f"""\
Repair the split {protocol_name} Peach DSL after this integration
compiler error:
{error}

Read "./agent-reference/peach-dsl.md", "{manifest_path}", "{root_path}", and:
{module_paths}

Preserve every packet assignment and RFC wire semantic. Change only
schema_manifest.json, shared_model.py, and family modules; root.py and
datamodel.xml are derived and must not be edited. Shared structures
used by multiple families belong in shared_model.py. Keep DSL symbols
globally unique. Make the smallest correction with Apply_Patch when
editing an existing file, then call
Validate_Peach_DSL_Module on each changed module. Never write XML.
""",
        DSL_SOURCE_STYLE,
    )


def diagnosis(
    *,
    protocol_name: str,
    validator_summary: str,
    converted_report_path: str | Path,
    log_dir: str | Path,
    dsl_dir: str | Path,
    report_path: str | Path,
    protocol_lower: str,
) -> str:
    return join_prompt_sections(
        f"""\
Diagnose the failed {protocol_name} Peach DataModel.
Validator summary: {validator_summary}

**FIRST ACTION**: Use "Read_File" to read
"./agent-reference/peach-dsl.md" completely before inspecting the failure report or
proposing any repair.

1. Read "{converted_report_path}". It is a compact, mechanical
   conversion of every Peach cracking tree. Indentation preserves the
   complete parent-child hierarchy; each node carries its DSL type,
   bound DSL path, state, offsets, size, and value. Nested ERROR lines
   and trailing PARSE or MISMATCH lines preserve the failure evidence.
2. Do not read raw files from "{log_dir}". Analyze the converted report
   yourself: group repeated symptoms, ignore cascading Choice failures,
   and determine the most likely root causes.
3. Read "{dsl_dir}/schema_manifest.json", then use the converted DSL
   paths to select the relevant shared_model.py or family_<id>.py files.
   Use Read_File on those DSL modules and confirm the
   final editable file and line for every proposed repair.
4. You may read "{dsl_dir}/root.py" to understand the complete
   host-generated assembly and how the editable schemas are composed.
   root.py is strictly read-only: do not write, modify, patch, validate,
   or propose changes to it, and never use it as a diagnosis location.
   Do not read datamodel.xml; it is also a derived artifact, and the
   converted report already contains its relevant evaluated structure.
5. Identify every distinct root cause supported by the evidence. Do not
   target a fixed number of issues and do not merge independent causes
   merely to limit the issue count. Use RFC_Search only when a
   wire-format fact must be confirmed.

Classify each issue with `error_type`:
- `datamodel`: an editable DSL declaration or missing packet contract is wrong.
- `custom_data_element`: the generated C# implementation of a custom DataElement
  causes the failure. Read the relevant sources under
  "./llm/peach/{protocol_lower}/DataElements/", its manifest.json,
  "./llm/peach/{protocol_lower}/data_type_analysis.json", and the SDK reference
  "./agent-reference/llm-peach-sdk.md". Search_Class may clarify SDK APIs.
  Include concrete log evidence and identify the responsible C# declaration
  (such as a registration attribute) or method. A large
  number of failing seeds alone does not establish a custom implementation bug.
  Custom types may represent numbers, text, bytes, or other supported values;
  do not assume a numeric default, a size relation, or inheritance from Number.
  Compare DSL bindings against the confirmed registered type names. Do not
  rename a correctly bound ExtendedType to work around faulty C# behavior.
  SDK/framework source is not editable through this error category.

A root cause may be that Step 1 omitted an RFC-defined packet type which
is present in the validation corpus. Diagnose this only when the converted
report shows that no existing packet branch can represent the packet and
RFC_Search confirms it is a distinct protocol packet type. In that case,
use action `add_packet_type`, set `packet_type` to the RFC's canonical
name, and point a locations entry at the proposed new family_<id>.py
module (line 1 and the proposed packet schema symbol are acceptable).
Do not relabel a malformed instance of an existing type as a new type.
""",
        DSL_MODEL_RULES,
        f"""\
A converted failure observation proves that a particular seed failed;
it does not prove
that the seed's observed value, size, option set, or packet layout is the
only valid one. Before recommending a new token or any narrowing change,
confirm the exact invariant with RFC_Search. In each proposed fix, state
the general protocol rule being restored; do not propose a seed-specific
fixed value or exception.

Special Common Problems:
1. The packet is encrypted.
   Recommend: add a new packet type with a single Blob field for the encrypted payload.
   The new packet type must be added to schema_manifest.json and a new family_<id>.py module must be created.
   The family should be placed as the last family in schema_manifest.json.

Use Write_File to write exactly this compact JSON object, with explanatory
strings in the configured language, to
"{report_path}":
{{
  "status": "ok",
  "summary": "One-sentence conclusion",
  "issues": [{{
    "error_type": "datamodel | custom_data_element",
    "action": "modify_existing | add_packet_type",
    "packet_type": null,
    "locations": [{{
      "dsl_file": "llm/peach/{protocol_lower}/datamodel_dsl/family_x.py",
      "dsl_line": 123,
      "dsl_path": "PacketClass.field_name"
    }}],
    "cause": "Why this is a root cause",
    "evidence": "Direct evidence from the validator log",
    "fix": "The complete correction across every listed location"
  }}]
}}

Each issue must contain one or more entries in `locations`. Include every
declaration that must change to fix that root cause, even when those
declarations are in different editable files. For `custom_data_element`, use
action `modify_existing` and replace the DSL location fields with
`source_file` (the existing project-relative DataElements/*.cs path),
`source_line`, and `class_name`. Only list C# files that actually need edits.
Do not put C# paths in `dsl_file`. Diagnose independent DSL causes separately;
the host repairs custom types first and re-verifies before applying DSL fixes.
Do not emit
`pit_path`.

Write no other file. After Write_File succeeds, your final response may
only briefly confirm that the report was saved; do not print the JSON.
""",
    )


def family_generation(
    *,
    protocol_name: str,
    manifest_json: str,
    group_json: str,
    custom_element_context: str,
    family_path: str | Path,
) -> str:
    return join_prompt_sections(
        f"""\
Generate one Peach DSL packet family for {protocol_name}.
Read "./agent-reference/peach-dsl.md" completely.

Complete immutable contract:
{manifest_json}

Assigned family:
{group_json}
""",
        custom_element_context,
        f"""\
Treat the assigned family's description and every shared_refs usage as
a required whole-model checklist. Use RFC_Search separately for each
assigned packet. Confirm exact
discriminator, wire order, sizes/endianness, length/count relations,
optional conditions, repetition and payload structure. Write only
"{family_path}". Import exact referenced symbols with
`from shared_model import ...`; never use the relative form
`from .shared_model import ...`. Define every Python symbol from
packet_models exactly once. The compiler derives runtime model names;
do not express them with a DSL decorator. Do not define shared models,
packet union, packet array, or ROOT.
""",
        DSL_MODEL_RULES,
        DSL_SOURCE_STYLE,
        """\
Call Validate_Peach_DSL_Module after writing and use Apply_Patch to
repair type or syntax failures, at most three times. Never modify
shared_model.py or write XML.
""",
    )


def planning(
    *,
    protocol_name: str,
    packet_types: list[str],
    custom_prefix: str,
    report_path: str | Path,
    protocol_lower: str,
    packet_types_json: str,
    group_size: int,
    manifest_path: str | Path,
) -> str:
    return f"""\
In one coordinated task, identify unsupported protocol field encodings and
plan a split Peach DSL DataModel for {protocol_name} packet types:
{packet_types}

The generated DataModel for each packet type must represent a complete
{protocol_name} packet of that type.

First read "./agent-reference/peach-dsl.md" completely. It is the authoritative DSL
language and capability reference. Use RFC_Search to inspect the concrete
protocol fields used by the requested packet types and to plan shared
structures, discriminators, length/count rules, and packet families.

For the type audit, analyze only wire encodings used by independently
defined protocol fields. An RFC grammar production is not automatically a
field type. Treat structures, containers, alternatives, repetition,
delimiters, lexical rules, and field-validity rules as ordinary DSL
composition or constraints when that is operationally sufficient.

Judge support only from the documented DSL. Do not inspect peach.txt, Peach
classes, generated XML, or runtime internals. An encoding needs no report
entry when documented scalar and container composition is sufficient for
expected DataModel cracking, serialization, and field relationships. The
representation need not implement every valid or invalid RFC case.

Report an encoding as unsupported only the following conditions are ALL met:
1. It is used by a concrete protocol field;
2. At least one another field ACTUALLY uses its decoded value as length or count;
3. It CAN NOT be represented with combination of documented DSL types
   (losing some semantic detail is acceptable);
Group all fields using the same wire encoding into one entry.

DOUBLE-CHECK every reported encoding against the DSL guide.

For every unsupported encoding, recommend exactly one ExtendedType. Its DSL
symbol and element name must start with "{custom_prefix}", and its value
type must be int, float, str, or bytes.

Write the type audit to "{report_path}" with exactly this JSON shape:
{{
  "protocol": "{protocol_lower}",
  "packet_types": {packet_types_json},
  "unsupported_types": [{{
    "wire_type": "concise name of the field encoding",
    "used_by_fields": ["PacketOrStructure.field"],
    "encoding": "wire representation required by the DataModel",
    "required_behavior": "value or parsing behavior the DataModel requires",
    "rfc_evidence": "relevant RFC section and concise evidence",
    "dsl_gap": "why documented ordinary DSL elements and composition are insufficient",
    "recommended_dsl": "{custom_prefix}TypeName = ExtendedType[value_type]("{custom_prefix}TypeName")",
    "confidence": "high | medium | low",
    "custom_type": {{
      "symbol": "{custom_prefix}TypeName",
      "element_name": "{custom_prefix}TypeName",
      "value_type": "int | float | str | bytes"
    }}
  }}]
}}

If no custom scalar is required, write an empty unsupported_types array.
Every reported item must name a concrete field, describe one scalar wire
encoding rather than a structure, explain why ordinary documented DSL
composition is insufficient, and contain enough wire behavior to implement
its parser and serializer.

Then group packet types into families of at most {group_size} items and
write the DataModel plan to "{manifest_path}" with exactly this JSON shape:
{{
  "protocol": "{protocol_lower}",
  "shared_models": [{{
    "symbol": "PublicCamelCaseSymbol",
    "purpose": "wire responsibility",
    "fields": [{{"name": "field_name", "dsl_type": "DSL construct",
                "wire_contract": "ordered encoding responsibility"}}]
  }}],
  "packet_groups": [{{
    "id": "lower_snake_case",
    "description": "brief whole-group description covering its family role, common outer framing, and packet structure",
    "packet_types": ["exact requested packet type"],
    "shared_refs": [{{
      "symbol": "shared DSL symbol or prefixed custom type symbol",
      "usage": "exact packet models, fields, or enclosing structures where this symbol is used"
    }}],
    "rfc_queries": ["focused evidence query"],
    "packet_models": [{{
      "packet_type": "exact requested packet type",
      "symbol": "PublicCamelCasePacketSymbol"
    }}]
  }}]
}}

Every packet type must appear exactly once and all symbols must be globally
unique valid Python identifiers. Every planned Python identifier, including
symbols and field names, must avoid Python keywords. Do not specify
choice_name, runtime names, or Pit model names; the compiler derives them.
Each packet group description must give its generation agent the whole
family context, including common outer framing, discriminators, variable
headers, payloads, and the group's role in the protocol, so it cannot lose
outer structure while modeling a local detail.

shared_refs contains one object per DSL dependency, never runtime names.
Its symbol may name a declaration in shared_models or a protocol-prefixed
custom type from the unsupported type audit. Its usage must say concretely
which packet model(s), field(s), or enclosing structure use that symbol.
Include no speculative or unused reference, and omit no
dependency described by the group. A structure used by multiple families
belongs in shared_models. Write both requested JSON files in this single
planning task. Do not generate Python, C#, XML, or any other file.
""".strip()


def repair(
    *,
    protocol_name: str,
    protocol_lower: str,
) -> str:
    return join_prompt_sections(
        f"""\
Repair the current {protocol_name} Peach DSL from the completed
diagnosis report. You may add a packet type only when an issue explicitly
uses action `add_packet_type`.
Handle only `error_type=datamodel` (or legacy issues without error_type).
The host routes custom_data_element issues to a separate C# repair agent.

**FIRST ACTION**: Use "Read_File" to read
"./agent-reference/peach-dsl.md" completely.
**SECOND ACTION**: Use "Read_File" to read
"./llm/peach/{protocol_lower}/datamodel_diagnosis.json".
Treat its `issues` array, in order, as the complete repair plan. For a
`modify_existing` issue, use every entry in `locations` and its
`dsl_file`, `dsl_line`, and `dsl_path` to find all affected declarations.
For an `add_packet_type` issue, `locations` identifies the proposed
declaration(s).

You need to:
1. Read the diagnosis report and apply its issues in order.
2. Read the files needed for the diagnosed action under
   "./llm/peach/{protocol_lower}/datamodel_dsl/". Always read
   schema_manifest.json before adding a packet type.
3. Apply the diagnosed fixes without performing another diagnosis. A
   single issue may require edits in several files: handle every listed
   location and save every affected editable DSL module.
4. For `modify_existing`, save only the repaired DSL module(s). For
   `add_packet_type`, use RFC_Search to confirm the new packet's general
   wire format, then add
   one packet contract to schema_manifest.json and create or update its
   family_<id>.py module. Preserve every existing packet assignment,
   symbol, and model. Prefer a new family with a unique lower_snake_case
   id. Use only existing DSL constructs and already-supported custom
   ExtendedTypes; never invent a runtime type whose implementation is
   absent.
5. Call Validate_Peach_DSL_Module on every changed Python module and
   correct only reported DSL violations. root.py is a derived artifact:
   never edit or validate it. It is regenerated and the complete DSL is
   compiled by the host after your edits.

Do NOT read validator output, failure logs, seed files, or any other
source. RFC_Search is allowed only while implementing an explicitly
diagnosed `add_packet_type`; it must not be used to re-diagnose or expand
any other issue. The diagnosis report is the sole source of failure
evidence for this repair.
""",
        DSL_MODEL_RULES,
        DSL_SOURCE_STYLE,
        """\
For an existing declaration, use `fixed(...)` only when the diagnosis
explicitly identifies the field as an exact RFC-mandated fixed value or
branch discriminator. For an added packet, RFC_Search must directly
confirm every fixed discriminator. Never derive a token or bound from
example bytes in the report. If a proposed edit conflicts with these
invariants, preserve the broader RFC-valid model and report the conflict
instead of applying a corpus-specific workaround.

Never edit datamodel.xml; it is derived from the DSL. Simplifying or
corpus-specializing the DataModel is NOT allowed.
""",
    )


def shared_generation(
    *,
    protocol_name: str,
    manifest_json: str,
    custom_element_context: str,
    shared_path: str | Path,
) -> str:
    return join_prompt_sections(
        f"""\
Generate only the shared Peach DSL schemas for {protocol_name}.
Contract:
{manifest_json}
""",
        custom_element_context,
        f"""\
Use Read_File to read "./agent-reference/peach-dsl.md", the type
analysis, schema manifest, and current shared module as needed. This
tool intentionally cannot read Peach XML, C#, examples, packet-family
modules, or arbitrary project files. Read the DSL guide completely and
follow it exactly. Use RFC_Search to confirm every shared field. Use
Write_File to write "{shared_path}" with `from peach_dsl import
*`, then define every contracted shared symbol exactly once. Also
declare every protocol-prefixed ExtendedType from the type analysis
that appears in shared_refs. Do not specify runtime model names or
invent a naming decorator. Do not define packet models, packet union,
ROOT, or family-local structures.
""",
        DSL_MODEL_RULES,
        DSL_SOURCE_STYLE,
        """\
Do not perform I/O or import any non-DSL module. Call
Validate_Peach_DSL_Module after writing, repair at most three times,
and finish only after PASS. Never write XML.
""",
    )


def custom_data_element_repair(
    *, protocol_name: str, diagnosis_path: str | Path,
    source_files: tuple[Path, ...],
) -> str:
    files = "\n".join(f"- {path}" for path in source_files)
    return f"""Repair the diagnosed custom DataElement implementation for {protocol_name}.
Read {diagnosis_path}. Consult ./agent-reference/llm-peach-sdk.md when available.
The diagnosis is the sole failure evidence; apply its issues without expanding
into another diagnosis. Read the related custom source, type analysis and
manifest as needed. Search_Class provides the actual SDK interface.

Only these diagnosed C# source files are writable:
{files}

Preserve the confirmed wire-format behavior, element registration names, class
names, namespace and DSL interface. When repairing a DataElement registration,
use [DataElement("...")] with the existing element_name as its sole argument.
Correct the general implementation rule,
never special-case seed bytes or relax parsing to hide a failure. Do not edit
DSL, manifests, generated XML, SDK or framework code. The custom type need not
be numeric; honor its actual contract without inventing default-value or
length-relation requirements. Do not rewrite already-correct code unnecessarily.
Use exact patches for local corrections. The host compiles the complete custom
plugin, validates its registrations, and reruns the existing DataModel tests.
If host compilation feedback is supplied, fix it within the same source scope.
"""
