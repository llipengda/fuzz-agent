"""Model instructions for discovery tasks."""

from pathlib import Path


def custom_scalar_generation(
    *,
    report_path: str | Path,
    names: list[str],
    custom_contracts_json: str,
    custom_prefix: str,
    protocol_upper: str,
    source_dir: str | Path,
    dll_path: str | Path,
) -> str:
    return f"""\
Generate runtime implementations for the DSL ExtendedType declarations
required by the confirmed unsupported types in "{report_path}": {names}.
Exact custom type contracts:
{custom_contracts_json}

Every generated custom type name must start with the protocol prefix
"{custom_prefix}". This applies to the DSL ExtendedType element_name,
the [DataElement]/[PitParsable] name, and the C# class name. Register each
type using its exact element_name as the sole argument to both attributes,
for example [DataElement("{custom_prefix}VarInt")] and [PitParsable("{custom_prefix}VarInt")].
The single-argument DataElement constructor uses the SDK default DataElementTypes.All.

Before writing code, read
"./examples/ExampleEscapedUInt.cs" completely. It is the only
custom DataElement source-code reference you may use. It is a verified,
demonstration-only encoding: reuse its Peach plugin API patterns, strict
validation, Pit parsing, and serialization structure, but do NOT copy
its invented wire encoding into a real protocol type. Do not read or rely
on source files from the sibling llm-peach project.

Use C# 12.0 features supported by the .NET SDK compiler. Use only APIs available in .NET 8 and the referenced Peach SDK assemblies.
Use the namespace Peach.LLM.Generated.Dom.{protocol_upper}.
Implement complete, strict, symmetric cracking and serialization for every
valid encoding in the report, including malformed/truncated input handling,
bounds, Sanitize, framework clone compatibility, PitParser, WritePit,
common attributes/children/value,
and Relation behavior when applicable. Use unique [DataElement] and
[PitParsable] names. Do not use placeholders, TODOs, seed-specific logic,
silent clamping, or a Blob fallback.

Exception handling must distinguish cracking from fuzzing. During Crack,
throw Peach.Core.PeachException for malformed/truncated input, invalid
encodings, and other cracking errors. During fuzzing, throw
Peach.Core.SoftException for invalid mutated values or failures in value
conversion, Sanitize, and serialization (including
InternalValueToBitStream), so Peach can skip the current fuzzing iteration.
Shared validation/encoding helpers must surface the exception appropriate
to the calling phase. These exception rules override the example's error
handling; do not copy its CrackingFailure wrapping or its use of
PeachException for fuzzing-time errors.

Put the classes in "{source_dir}". Put `[assembly: PluginAssembly]` exactly
once in "{source_dir}/AssemblyInfo.cs" (and never in each class).
Write "{source_dir}/manifest.json" as a JSON array with exactly one
object per generated type: {{"wire_type": "...", "element_name":
"exact type name to pass to DSL ExtendedType", "class_name":
"fully qualified C# class"}}.
Use Apply_Patch for localized corrections to an existing source file.
Use the "Build_DotNet_DLL" tool to compile all generated sources in
"{source_dir}" to "{dll_path}". If it reports errors or warnings, read the
diagnostics, fix the sources, and invoke the tool again. Continue until it
reports success. Avoid ambiguous Peach/System type names: fully qualify
framework types such as System.Text.Encoding when both namespaces expose
the same short name. Write no files outside "{source_dir}".
""".strip()


def packet_types(
    *,
    protocol_name: str,
) -> str:
    return f"""\
For {protocol_name} protocol, list ALL the packet types according to the RFC document.

This task is read-only packet-type discovery. Overall generation requirements
are background context, not instructions to implement them in this stage.
Do not generate, modify, validate or compile DataModels, source files or mutators.

Use the "RFC_Search" tool to look up the relevant sections in the RFC.
Return the list as a comma-separated string.
ONLY output the types without any additional explanation or formatting. For example: "CONNECT, PUBLISH, SUBSCRIBE, UNSUBSCRIBE, AUTH, PUBACK, PUBREC, PUBREL, PUBCOMP, PINGREQ, DISCONNECT".

When using the "RFC_Search" tool, **ASK questions instead of assuming knowledge**.
For example:
- "MQTT packet types"
""".strip()


def custom_scalar_contract(
    *,
    report_path: str | Path,
    dll_path: str | Path,
) -> str:
    return f"""\
Custom DSL scalar contract:
- Read "{report_path}" before generating any DSL module.
- Declare each confirmed custom scalar with ExtendedType exactly as described
  by that analysis. Its runtime behavior is supplied by "{dll_path}".
- "agent-reference/peach-dsl.md" is authoritative for every other declaration. Never
  invent another custom type.
""".strip()


def custom_scalar_skipped(
    *,
    report_path: str | Path,
    contracts_json: str,
) -> str:
    return f"""\
Custom DSL scalar generation was skipped by the user.
- Read "{report_path}" for the exact ExtendedType contracts.
- Declare the protocol-prefixed ExtendedType symbols required by shared_refs
  exactly as planned: {contracts_json}.
- Do not invent a built-in replacement or change the wire encoding to hide
  the missing runtime implementation.
- Continue generating the DSL. Later compilation or runtime validation may
  report that the skipped custom implementation is required.
""".strip()
