"""Model instructions for mutators tasks."""

from pathlib import Path

from prompts import join_prompt_sections


SEMANTIC_VALUE_CRITERION = (
    "Assess each field-operation pair independently. For Add, Remove, and Repeat, "
    "retain meaningful structural changes and skip overly fine-grained implementation "
    "wrappers or redundant structural operations; ordinary random coverage is not a "
    "reason to skip them. For Mutate, retain important semantic values or cross-field "
    "relationships that ordinary random mutation does not effectively cover."
)


def _accepted_reasons(reasons: str) -> str:
    if not reasons.strip():
        return ""
    return join_prompt_sections(
        "Accepted operation-specific reasons (implement these operations; do not reintroduce skipped operations):",
        reasons,
    )


def assessment(
    *,
    plan_protocol: str,
    packet_packet_type: str,
    plan_dsl_dir: str | Path,
    packet_path_prefix: str,
    candidates: str,
) -> str:
    return f"""\
Assess semantic mutation value for {plan_protocol} {packet_packet_type}, before code generation.
Criterion:
{SEMANTIC_VALUE_CRITERION}

Ordinary Peach mutation already includes numeric random/variance/edge cases,
bit flips, string/encoding/length variants, Choice switches, Array count/order
changes and size-relation mutations. These apply according to runtime selectors;
random changes to several fields do not guarantee coordinated protocol values.
For Add, Remove, and Repeat, evaluate whether adding, deleting, or repeating the
structure produces a useful protocol-level variation. Judge each operation
separately. Skip implementation-only wrappers, excessively fine-grained structural
units, or operations duplicating the same effect at another level. Nesting depth
alone is not a reason to skip. Do not require a gap in ordinary random coverage
for structural operations, even when Choice switching or Array mutations exist.
For example, an optional command argument whose presence changes command behavior
merits Add and Remove; its internal wrapper may not merit a separate operation.
Add initializes complete valid content; child-value Mutate does not replace Add.
For Mutate, retain a concrete semantic-value gap or useful cross-field relationship
beyond ordinary random mutation. Avoid redundant parent/child Mutate scenarios.
Use the DSL in {plan_dsl_dir} and RFC_Search only as needed. No budget analysis,
coverage claims or long evidence/scenario lists are required. Give ONE brief
sentence per field-operation pair explaining its structural value or semantic gap,
or why that particular operation should be skipped.
You may skip all candidates. Decisions apply only to the listed field-operation
pair; skipping does not change the DSL or disable ordinary random mutation.
Do not write files.

Packet path prefix: {packet_path_prefix}
Candidates, format id|field path|operation:
{candidates}

Return ONLY compact JSON: {{"decisions": [[0, true, "brief reason"], [1, false, "brief reason"]]}}
Each row is [candidate id, generate boolean, one-sentence reason]. Include every
candidate id exactly once, including skipped operations. Do not invent ids or paths.
""".strip()


def assessment_retry(
    *,
    error: str,
) -> str:
    return f"""\
Your last report was invalid: {error}
Return the complete corrected JSON report.
""".strip()


def compile_repair(
    *,
    diagnostics: str,
) -> str:
    return f"""\
Host compiler diagnostics requiring repair:
{diagnostics}
""".strip()


def implementation(
    *,
    protocol_lower: str,
    packet_packet_type: str,
    packet_semantic_file: str | Path,
    packet_generated_file: str | Path,
    assessment_guidance: str,
    semantic_tasks_packet: str,
) -> str:
    return join_prompt_sections(
        f"""\
Implement the required protocol-aware mutation methods for the
{protocol_lower} {packet_packet_type} packet in {packet_semantic_file}.

The host has already planned every field, operation, class, exact rooted path,
constructor and static supportedDataElement method from the validated DSL.
Read {packet_generated_file} as the immutable interface contract. Write only
{packet_semantic_file}, using partial classes in the exact supplied namespaces.
Add, Remove and Repeat already inherit the SDK's structural mutator bases;
their PerformMutation implementations are sealed. Do not redeclare their
constructors, attributes, selectors, base classes or PerformMutation methods.
""",
        _accepted_reasons(assessment_guidance),
        semantic_tasks_packet,
        """\
For each MutateCore, cover all applicable semantic categories for the planned target:
A. Canonical form
B. Boundaries
C. Equivalence-class alternatives
D. Allowed bitfield/enum/range
E. Encoding-shape variant
F. Padding/alignment
G. prefix/suffix
H. Random valid mix
Use randomized shallow and deep perturbations for long-term diversity. Mutate
the planned target and, when necessary for the protocol semantics, update its
related fields in the same runtime packet (for example controlling flags,
discriminators, lengths or counts). Use Find for DSL-path access, preserve
unrelated fields and bits, and briefly comment on the dependency being maintained.
Respect relationships already managed by the DSL or SDK rather than overriding
them with conflicting values. Explain in a short code comment when a category
cannot apply to that field. Helpers belong in this semantic file.
Do not leave required methods empty, stubbed, or throwing NotImplementedException.
Use Next() from LLMMutator for randomness. Add classes must implement
InitializeAddedContent to initialize newly attached content according to the DSL
and protocol. Generate multiple distinct legal candidate values or complete
content configurations and randomly select one with Next() on each Add;
do not always initialize to a single fixed value. Keep each candidate internally
consistent, including dependent child fields. If the DSL and protocol permit
only one legal configuration, use it and explain that constraint in a short code
comment. Conditional Optional Add and Remove classes must implement the
required partial override UpdatePresenceSource to synchronize the controlling
field with the requested exists state. Read the DSL condition and source path;
preserve unrelated source bits.

Assign all mutation values through element.SetValue(rawValue), without wrapping
the value in Variant. SetValue automatically enables TypeTransform for byte[]
and BitwiseStream values and clears it for numeric or text values. Do not assign
MutatedValue directly or manually toggle TypeTransform: the same element may
be mutated repeatedly, switching between raw encoding and scalar branches.

Use C# 12.0 features supported by the .NET SDK compiler. Use only APIs available in .NET 8 and the referenced Peach SDK assemblies.
Read agent-reference/llm-peach-sdk.md and the relevant shared_model.py/family modules with
Read_File. Treat the DSL as the DataModel source of truth. Use Search_Class for
SDK APIs and RFC_Search for protocol semantics. Write_File creates the semantic
file; Apply_Patch makes localized repairs. Call Build_Mutator_DLL with no arguments
until both partial source files compile together successfully. You must implement
ALL required methods before finishing. The host independently checks compilation.
""",
    )


def required_methods(
    *,
    spec_class_name: str,
    spec_namespace: str,
    spec_operation: str,
    spec_path: str,
    spec_dsl_path: str | None,
    spec_runtime_type: str,
    spec_description: str,
    spec_source_path: str | None,
    hooks: str,
) -> str:
    return f"""\
Class: {spec_class_name}
Namespace: {spec_namespace}
Operation: {spec_operation}
Target path: {spec_path}
DSL path: {spec_dsl_path}
Runtime type: {spec_runtime_type}
Field description: {spec_description}
Presence source: {spec_source_path}
Required methods (implement exactly these signatures):
{hooks}
""".strip()


def validation_repair(
    *,
    packet_semantic_file: str | Path,
    evidence: str,
) -> str:
    return join_prompt_sections(
        f"""\
Repair every reported [N] mutator in this packet's semantic implementation.
These classes share {packet_semantic_file}; repair their issues together.
[P] is accepted, [N] is unacceptable, and [-] means skipped.
[N] means ERROR > 0 or PASS = 0. PASS requires changed output bytes and a
complete re-parse. Some FAIL or UNCHANGED iterations are acceptable in a [P] result.
Use the reported counts, issue logs and replay samples to identify the cause.
The generated file and SDK are read-only. Use Apply_Patch for localized repairs,
SetValue(rawValue) for assignments, and Find for DSL-path field access.
Do not weaken selectors, suppress exceptions, or change contracts to hide failures.
The host will compile and retest every mutator in this packet after your repair.
""",
        evidence,
    )
