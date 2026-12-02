"""Stable question schemas shared by natural-language and button responses."""
from __future__ import annotations

from core.interaction import JSON
from chat_backend.store import Record, array, objects


def question(kind: str, args: Record) -> Record:
    options: list[JSON]
    titles = {
        'ask_resume_state': '恢复已保存的流水线，还是重新开始？',
        'ask_reuse_generated_component': '复用已验证的组件，还是重新生成？',
        'ask_after_fix_failure': '自动修复次数已用尽，请选择下一步。',
        'ask_skip_verification': '执行验证还是跳过？',
        'ask_mutator_failure_action': '请选择如何处理这些 [N] 变异器。',
        'ask_reuse_diagnosis': '复用已有诊断还是重新诊断？',
        'ask_wait_for_fix': '手动修复完成后，请确认重新验证。',
        'ask_select_types': '请选择生成变异器的报文类型。',
        'ask_generate_custom_data_elements': '是否生成并编译自定义 DataElement？',
        'ask_regenerate': '重新生成还是复用现有代码？',
        'ask_for_hint': '请输入修复提示。',
        'ask_completed_pipeline': '流水线已完成，选择重新执行的步骤或退出。',
        'ask_before_step': '是否执行下一步骤？可以补充本步骤要求。',
    }
    choices: dict[str, list[tuple[str, JSON]]] = {
        'ask_resume_state': [('恢复', True), ('重新开始', False)],
        'ask_reuse_generated_component': [('复用', True), ('重新生成', False)],
        'ask_after_fix_failure': [('手动修复后重验', 'wait'), ('提供提示重试', 'hint'), ('停止', 'exit')],
        'ask_skip_verification': [('执行验证', False), ('跳过验证', True)],
        'ask_mutator_failure_action': [('修复', 'repair'), ('禁用', 'disable'), ('停止', 'exit')],
        'ask_reuse_diagnosis': [('复用诊断', True), ('重新诊断', False)],
        'ask_wait_for_fix': [('已修复，重新验证', None)],
        'ask_generate_custom_data_elements': [('生成', True), ('停止', False)],
        'ask_regenerate': [('重新生成', True), ('复用', False)],
        'ask_before_step': [('继续', 'continue'), ('跳过', 'skip'), ('停止', 'exit')],
    }
    input_type = 'choice'
    if kind == 'ask_select_types':
        input_type = 'multiple'
        options = [{'label': str(t), 'value': t} for t in array(args['packet_types'])]
    elif kind == 'ask_for_hint':
        input_type, options = 'text', []
    elif kind == 'ask_completed_pipeline':
        options = [{'label': '退出', 'value': None}]
        options.extend({'label': str(t), 'value': i} for i, t in enumerate(array(args['step_names'])))
    else:
        options = [{'label': label, 'value': value} for label, value in choices[kind]]
        if kind == 'ask_before_step' and args.get('has_previous'):
            options.insert(1, {'label': '返回上一步', 'value': 'retry_prev'})
    return dict(kind=kind, title=titles[kind], input_type=input_type, options=options, context=args)


def validate_answer(request: Record, value: JSON, text: str) -> None:
    options = objects(request['options'])
    values = [o['value'] for o in options]
    if request['input_type'] == 'multiple':
        if not isinstance(value, list) or len(set(str(v) for v in value)) != len(value):
            raise ValueError('Expected unique selected values')
        if not all(isinstance(v, str) and v in values for v in value):
            raise ValueError('Unknown selection')
    elif request['input_type'] == 'text':
        if not text.strip():
            raise ValueError('A non-empty hint is required')
    elif not any(type(value) is type(v) and value == v for v in values):
        raise ValueError('Answer is not one of the available options')
