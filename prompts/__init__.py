"""Task-specific prompt functions and shared paragraph composition."""


def join_prompt_sections(*sections: str) -> str:
    """Join nonempty sections with one blank line, preserving internal formatting."""
    return "\n\n".join(section.strip() for section in sections if section.strip())
