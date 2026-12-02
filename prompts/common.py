"""Small prompt helpers shared across pipeline tasks."""

from prompts import join_prompt_sections


def scoped_task(*, task: str, run_requirements: str = '', step_requirements: str = '') -> str:
    """Keep run context distinct from the current task's execution authority."""
    background = (
        'Explicit requirements for the overall run (background context only):\n'
        + run_requirements.strip()
        + '\nApply only constraints relevant to the current task. This background does not '
        'authorize executing other stages or writing outside the task scope.'
    ) if run_requirements.strip() else ''
    scoped = ('Additional requirements scoped to the current task:\n' + step_requirements.strip()) if step_requirements.strip() else ''
    if not background and not scoped:
        return task
    return join_prompt_sections(background, 'Current task:\n' + task, scoped,
                               'Execute only the current task with its allowed tools and files. '
                               'Preserve its required output format; do not perform later pipeline stages.')


def user_guidance(*, hint: str) -> str:
    return f"Additional guidance from the user:\n{hint}".strip()
