import importlib
import os
import sys
from pathlib import Path
from typing import Any, TypedDict
from collections.abc import Sequence

from prompts import tools as tools_prompts
from core.peach_sdk import compile_csharp, peach_sdk_dir

# Load the .NET runtime before importing the CLR reflection surface.
os.environ["PYTHONNET_RUNTIME"] = "coreclr"

# pythonnet exposes the CLR reflection surface dynamically and does not ship
# Pyright stubs. Keep that untyped boundary here rather than leaking Unknown
# through the rest of the tool implementation.
clr: Any = importlib.import_module("clr")
_reflection: Any = importlib.import_module("System.Reflection")
from core.tool_result import (
    ClassSearchData,
    DotNetBuildData,
    ToolResult,
    tool_error,
    tool_success,
)

BindingFlags: Any = _reflection.BindingFlags
MemberTypes: Any = _reflection.MemberTypes


class ElementRegistration(TypedDict):
    data_element_names: list[str]
    pit_parsable_names: list[str]


class PluginMetadata(TypedDict):
    assembly_markers: int
    elements: dict[str, ElementRegistration]


def compiled_plugin_metadata(path: Path) -> PluginMetadata:
    """Read actual attribute metadata without instantiating attribute classes.

    Loading bytes, not a filename, avoids stale assembly metadata after rebuilds.
    Keep the untyped pythonnet reflection boundary inside this module.
    """
    assembly = _reflection.Assembly.Load(path.read_bytes())
    markers = sum(str(item.AttributeType.FullName) == "Peach.Core.PluginAssemblyAttribute"
                  for item in assembly.GetCustomAttributesData())
    elements: dict[str, ElementRegistration] = {}
    for element in assembly.GetExportedTypes():
        registration: ElementRegistration = {"data_element_names": [], "pit_parsable_names": []}
        for attribute in element.GetCustomAttributesData():
            name = str(attribute.AttributeType.FullName)
            if name not in {"Peach.Core.Dom.DataElementAttribute", "Peach.Core.PitParsableAttribute"}:
                continue
            arguments = list(attribute.ConstructorArguments)
            if arguments:
                key = "data_element_names" if name.endswith("DataElementAttribute") else "pit_parsable_names"
                registration[key].append(str(arguments[0].Value))
        elements[str(element.FullName).replace("+", ".")] = registration
    return {"assembly_markers": markers, "elements": elements}


def validate_custom_plugin(path: Path, expected: Sequence[dict[str, str]]) -> None:
    metadata = compiled_plugin_metadata(path)
    if metadata["assembly_markers"] != 1:
        raise RuntimeError("custom DataElement assembly must contain exactly one PluginAssembly marker")
    for item in expected:
        registration = metadata["elements"].get(item["class_name"])
        if registration is None or item["element_name"] not in registration["data_element_names"] or item["element_name"] not in registration["pit_parsable_names"]:
            raise RuntimeError(f"custom DataElement {item['element_name']} is missing matching plugin attributes on {item['class_name']}")


class MultiAssemblyInspector:
    def __init__(self, target_paths: list[str | Path]):
        self.all_types: list[Any] = []
        self.loaded_assemblies: list[Any] = []

        for path in target_paths:
            path_string = str(path)
            if os.path.isdir(path_string):
                for file in os.listdir(path_string):
                    if file in {
                        "Peach.Core.dll",
                        "Peach.LLM.dll",
                        "Peach.Pro.dll",
                        "Peach.LLM.Validations.Common.dll",
                    }:
                        self._load_assembly(os.path.join(path_string, file))
            elif os.path.isfile(path_string) and path_string.endswith(".dll"):
                self._load_assembly(path_string)

    def _load_assembly(self, dll_path: str) -> None:
        try:
            full_path = os.path.abspath(dll_path)
            dll_dir = os.path.dirname(full_path)
            if dll_dir not in sys.path:
                sys.path.append(dll_dir)

            assembly = clr.AddReference(Path(full_path).stem)  # type: ignore
            self.loaded_assemblies.append(assembly)

            exported_types = assembly.GetExportedTypes()
            self.all_types.extend(exported_types)
        except Exception as e:
            print(f"Skipped {os.path.basename(dll_path)}: {str(e)[:80]}...")

    def _format_type_name(self, t: Any) -> str:
        if t is None:
            return "void"
        if not hasattr(t, "IsGenericType") or not t.IsGenericType:
            return t.Name
        try:
            args = ", ".join([arg.Name for arg in t.GetGenericArguments()])
            base_name = t.Name.split("`")[0]
            return f"{base_name}<{args}>"
        except Exception:
            return t.Name

    def _get_inheritance_info(self, target_type: Any) -> list[str]:
        """Extracts the base class hierarchy and implemented interfaces."""
        info: list[str] = []

        # 1. Base Class Hierarchy
        hierarchy: list[str] = []
        current = target_type.BaseType
        while current:
            hierarchy.append(current.FullName or current.Name)
            current = current.BaseType

        if hierarchy:
            info.append(f"**Inheritance**: {' -> '.join(hierarchy)}")

        # 2. Interfaces
        interfaces = target_type.GetInterfaces()
        if interfaces:
            if len(interfaces) > 5:
                iface_names = [i.Name for i in list(interfaces)[:5]] + ["..."]
            else:
                iface_names = [i.Name for i in interfaces]
            info.append(f"**Implements**: {', '.join(iface_names)}")

        return info

    def _get_member_sig(self, m: Any) -> str:
        try:
            if m.MemberType == MemberTypes.Method:
                params = ", ".join(
                    [
                        f"{self._format_type_name(p.ParameterType)} {p.Name}"
                        for p in m.GetParameters()
                    ]
                )
                return f"{self._format_type_name(m.ReturnType)} {m.Name}({params})"
            elif m.MemberType == MemberTypes.Property:
                access: list[str] = []
                if m.CanRead:
                    access.append("get;")
                if m.CanWrite:
                    access.append("set;")
                return f"{self._format_type_name(m.PropertyType)} {m.Name} {{ {' '.join(access)} }}"
            elif m.MemberType == MemberTypes.Field:
                return f"{self._format_type_name(m.FieldType)} {m.Name}"
            elif m.MemberType == MemberTypes.Constructor:
                params = ", ".join(
                    [
                        f"{self._format_type_name(p.ParameterType)} {p.Name}"
                        for p in m.GetParameters()
                    ]
                )
                return f".ctor({params})"
        except Exception:
            return f"{m.Name} (Parsing failed)"
        return m.Name

    def fuzzy_search(self, query: str) -> str:
        query = query.strip().lower()
        if not query:
            return "Provide a partial or full class name, for example Peach.Core.Dom.String."
        # A fully qualified name must select that type even when it is also a
        # prefix of another type (String/StringType, DataElement/Container).
        matches = [t for t in self.all_types if query == t.FullName.lower()]
        if not matches:
            matches = [t for t in self.all_types if query in t.FullName.lower()]

        if not matches:
            return (
                f"No matches for '{query}'. Use only a partial or full class name, "
                "not member names or descriptive keywords. Try a shorter class name."
            )

        if len(matches) > 1:
            res = [f"Found {len(matches)} matches:"]
            for t in matches[:15]:
                res.append(f"- {t.FullName} ({t.Assembly.GetName().Name})")
            res.append("Query one full class name above to inspect its members.")
            return "\n".join(res)

        target = matches[0]
        flags = (
            BindingFlags.Public
            | BindingFlags.Instance
            | BindingFlags.Static
            | BindingFlags.DeclaredOnly
        )
        members = target.GetMembers(flags)

        # Build Output
        output = [
            f"## Class: {target.FullName}",
            f"**Assembly**: {target.Assembly.GetName().Name}",
        ]

        # Add Inheritance Info
        output.extend(self._get_inheritance_info(target))
        output.append("-" * 50)

        # Add Members
        for m in sorted(members, key=lambda x: str(x.MemberType)):
            sig = self._get_member_sig(m)
            output.append(f"[{str(m.MemberType):<12}] {sig}")

        return "\n".join(output)


_sdk_dir = peach_sdk_dir()
if not _sdk_dir.exists():
    print(
        f"Error: {_sdk_dir} not found. Please run `./setup.sh` first to prepare the SDK."
    )
    sys.exit(1)

inspector = MultiAssemblyInspector([_sdk_dir])

import langchain_core.tools as _langchain_tools
from core.log import console


import threading

# LangChain's decorator preserves an unknown callable signature. It is an
# external decorator boundary; decorated functions retain their explicit
# return types below.
tool: Any = getattr(_langchain_tools, "tool")

_search_lock = threading.Lock()


@tool("Search_Class", description=tools_prompts.search_class())
def search_class(query: str) -> ToolResult[ClassSearchData]:
    with _search_lock:
        content = inspector.fuzzy_search(query)
    response = tool_success(
        "class_search_complete",
        f"Completed SDK class search for {query!r}.",
        ClassSearchData(query=query, content=content),
    )
    return response


@tool("Build_DotNet_DLL", description=tools_prompts.build_dotnet_dll())
def build_dotnet_dll(
    source_file_or_dir: str,
    output_dll: str,
) -> ToolResult[DotNetBuildData]:
    csharp_files = []
    if os.path.isfile(source_file_or_dir):
        csharp_files = (
            [source_file_or_dir] if source_file_or_dir.endswith(".cs") else []
        )
    elif os.path.isdir(source_file_or_dir):
        csharp_files = [
            os.path.join(source_file_or_dir, f)
            for f in os.listdir(source_file_or_dir)
            if f.endswith(".cs")
        ]

    output_dir = os.path.dirname(output_dll)
    if output_dir and not os.path.exists(output_dir):
        os.makedirs(output_dir, exist_ok=True)

    reference_dir = peach_sdk_dir()
    refs: list[Path] = []
    source_path = os.path.abspath(source_file_or_dir)
    output_path = os.path.abspath(output_dll)
    search_path = source_path if os.path.isdir(source_path) else os.path.dirname(source_path)
    for parent in [search_path, *list(Path(search_path).parents)]:
        custom_dir = Path(parent) / "DataElements" / "out"
        if not custom_dir.is_dir():
            continue
        for custom_dll in sorted(custom_dir.glob("*DataElements.dll")):
            if str(custom_dll.resolve()) != output_path:
                refs.append(custom_dll)
        break
    if not any(reference_dir.glob("*.dll")):
        console.log(f"[dim][red]Error: No reference DLLs found in '{reference_dir}'. Please run `./setup.sh` first to prepare the SDK. [/red][/dim]")
        return tool_error(
            "sdk_references_missing",
            f"No reference DLLs found in {reference_dir}.",
        )

    if not csharp_files:
        return tool_error(
            "csharp_sources_missing",
            f"No C# source files found in {source_file_or_dir}.",
        )

    res = compile_csharp(
        csharp_files,
        output_dll,
        additional_references=refs,
    )
    if res.returncode == 0:
        if not os.path.exists(output_dll):
            result = tool_error(
                "output_missing",
                f"Compilation succeeded but output DLL {output_path} was not found.",
            )
        else:
            result = tool_success(
                "dotnet_build_succeeded",
                f"Compiled DLL: {output_dll}",
                DotNetBuildData(
                    source=source_file_or_dir,
                    output=str(output_path),
                    source_count=len(csharp_files),
                ),
            )
    else:
        diagnostics = (res.stdout + res.stderr).strip()
        result = tool_error(
            "dotnet_build_failed",
            f"C# compilation failed with exit code {res.returncode} for "
            f"{source_file_or_dir} -> {output_path}.\n"
            f"{diagnostics or 'Unknown error'}",
        )
    return result
