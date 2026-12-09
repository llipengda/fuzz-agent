"""Model instructions for tools tasks."""

def apply_patch() -> str:
    return """\
Replace exactly one old_text occurrence in an existing Peach output file.

Copy old_text exactly from Read_File without the displayed line-number
prefixes. Include enough surrounding context to make the match unique. If
expected_sha256 is supplied, the patch is rejected when the file has changed
since that hash was calculated.
""".strip()


def build_dotnet_dll() -> str:
    return """\
Compiles C# source file into a DLL.

Args:
    source_file_or_dir (str): Path to a C# file or a directory containing C# source files.
    output_dll (str): Desired path and name for the output DLL.

Returns:
    A structured compilation result with output path or diagnostics.
""".strip()


def build_mutator_dll() -> str:
    return """\
Compile only the current packet's generated and semantic sources.

Source paths, SDK references and the output DLL are fixed by the
host's mutation plan. No paths or compiler options are accepted.
""".strip()


def rfc_search() -> str:
    return """\
Search RFC documents using RAG for protocol definitions, fields, and constraints.
""".strip()


def read_file() -> str:
    return """\
Read an allowed file with stable 1-based line numbers.
""".strip()


def search_class() -> str:
    return """\
Search for a class and its members in the loaded assemblies.

Args:
    query (str): A partial or full class name to search for.
        Full names take precedence over partial matches. If multiple classes
        match, query a returned full name. Use class names only, not member
        names or natural-language keywords. If no class matches, shorten the
        class name instead of adding descriptive words.

Returns:
    A structured result containing class details and member signatures.
""".strip()


def search_files() -> str:
    return """\
Search allowed files and directories, returning line-numbered matches.
""".strip()


def validate_peach_dsl() -> str:
    return """\
Compile the complete generated DSL and validate its derived Pit XML.
""".strip()


def validate_peach_dsl_module() -> str:
    return """\
Type-check a Peach DSL module and evaluate every Schema it defines.
""".strip()


def validate_peach_xml() -> str:
    return """\
Validate a generated Peach XML document against peach/peach.xsd.
""".strip()


def write_file() -> str:
    return """\
Write a file to a path allowed for the current pipeline step.
""".strip()
