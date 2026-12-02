"""Shared language requirements for model reasoning and generated prose."""

from prompts import language as language_prompts



def normalize_language(value: str) -> str:
    language = value.strip()
    if not language:
        raise ValueError("Language must not be empty.")
    return language


def language_instructions(language: str) -> str:
    language = normalize_language(language)
    if language.casefold().replace("_", "-") in {
        "zh", "zh-cn", "zh-hans", "chinese", "中文", "简体中文", "简体中文（中国）",
    }:
        return language_prompts.zh_cn()
    return language_prompts.default(language=language)
