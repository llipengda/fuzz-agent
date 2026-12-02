"""Chat-owned generation policy; terminal interaction remains independent."""
from __future__ import annotations

from core.interaction import JSON
from core.mutator_validation import MAX_MUTATOR_REPAIRS
from chat_backend.store import Record, array

STEP_NAMES = ('报文类型提取', 'DataModel 生成', 'DataModel 校验', '变异器生成', '变异器校验', '最终编译')
WORKING = ('正在阅读协议规范，提取报文类型…', '正在根据协议规范生成 DataModel…',
           '正在使用数据包校验并修复 DataModel…', '正在评估协议字段并生成变异器…',
           '正在校验并修复变异器…', '正在编译并整理生成结果…')
CHECKPOINTS = {0, 2}
MAX_REPAIRS = MAX_MUTATOR_REPAIRS


def automatic_answer(kind: str, payload: Record, attempt: int) -> JSON:
    """Resolve implementation questions without adding user confirmation points."""
    if kind == 'ask_before_step':
        return ['continue', None]
    if kind == 'ask_select_types':
        return array(payload['packet_types'])
    if kind == 'ask_mutator_failure_action':
        # The worker tracks attempts per class; fallback supports older workers.
        available = payload.get('repair_available')
        if isinstance(available, bool):
            return 'repair' if available else 'disable'
        return 'repair' if attempt <= MAX_REPAIRS else 'disable'
    if kind in {'ask_generate_custom_data_elements', 'ask_regenerate', 'ask_reuse_generated_component'}:
        return True
    if kind in {'ask_skip_verification', 'ask_reuse_diagnosis'}:
        return False
    if kind == 'ask_completed_pipeline':
        return None
    if kind in {'ask_after_fix_failure', 'ask_wait_for_fix', 'ask_for_hint'}:
        raise RuntimeError('自动修复后仍未通过校验，本次生成未完成。')
    raise RuntimeError('生成流程遇到无法自动处理的操作，本次生成未完成。')


def fallback_summary(stage: Record) -> str:
    """Factual fallback when the summary model is unavailable."""
    index = int(str(stage['step']))
    name = STEP_NAMES[index]
    if stage['status'] != 'completed':
        return f'{name}未完成，本次生成已停止。可以补充要求后重新尝试。'
    if index == 0:
        types = array(stage.get('packet_types', []))
        found = f'，共识别出 {len(types)} 类：' + '、'.join(str(t) for t in types) if types else ''
        return f'报文类型提取已完成{found}。请确认结果，点击“继续”后开始生成 DataModel。'
    if index == 4 and any(isinstance(item, dict) and item.get('type') == 'success'
                          and str(item.get('text', '')).startswith('Disabled mutators: ')
                          for item in array(stage.get('evidence', []))):
        return '变异器校验已完成，未通过的变异器已禁用。接下来进行最终编译。'
    return (
        '',
        'DataModel 已生成，接下来会使用上传的数据包进行校验。',
        'DataModel 生成与校验已完成。请确认结果，点击“继续”后开始生成变异器。',
        '变异器已生成，接下来会进行校验和必要的修复。',
        '变异器校验已完成，接下来进行最终编译。',
        '最终编译已完成，正在整理生成产物。',
    )[index]
