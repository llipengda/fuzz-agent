"""Model instructions for language tasks."""

def default(
    *,
    language: str,
) -> str:
    return f"""\
Language requirements: Think and reason in {language}. Any returned reasoning content must also be in {language}. Use {language} for all natural-language output, including explanations, code comments, and descriptive strings written to files or passed to tools. Preserve required code syntax, identifiers, API names, file paths, protocol literals, JSON keys, and schema-defined enum values. Follow the required output format; do not add reasoning to structured output.
""".strip()


def zh_cn() -> str:
    return """\
语言要求：从第一个推理词元开始，整个思考过程（reasoning_content）、工具调用前后的分析，以及最终回答都必须使用简体中文。即使任务说明、RFC、代码或工具结果是英文，也必须继续用简体中文思考和输出，不要先用英文分析再仅翻译最终答案。解释、代码注释，以及写入文件或传给工具的描述性文本同样使用简体中文。代码语法、标识符、API 名称、文件路径、协议字面量、JSON keys 和 schema 枚举值保留所需原文。严格遵守任务要求的输出格式，不要把思考过程加入结构化结果。
""".strip()
