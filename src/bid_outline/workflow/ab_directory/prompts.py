"""Assemble the prompts for A/B calls and C initial directory generation."""
from functools import lru_cache, partial
from pathlib import Path
import json
import re

from bid_outline.model.executor import TextTask
from bid_outline.model.text_tasks import render_prompt

from .sequential_tree import parse_json_response

PROMPTS = Path(__file__).resolve().parents[2] / 'model' / 'prompts' / 'ab_directory'
TEMPLATES = {'AB-GENERATE': 'generate', 'AB-ANALYZE': 'analyze', 'AB-FORMAT': 'format'}
SEQUENTIAL_TASKS = {
    'AB-SEQUENTIAL-A': 'sequential_a.txt',
    'AB-SEQUENTIAL-B': 'sequential_b.txt',
    'AB-SEQUENTIAL-POLISH': 'sequential_polish.txt',
    'AB-SEQUENTIAL-FORMAT': 'sequential_format.txt',
}
REFERENCE_TASKS = {
    'AB-REFERENCE-INITIAL-AB': 'reference_initial_ab',
    'AB-REFERENCE-INITIAL-A': 'reference_initial_a',
    'AB-REFERENCE-INITIAL-B': 'reference_initial_b',
    'AB-REFERENCE-ANALYZE': 'reference_analysis',
    'AB-REFERENCE-REVISE-B': 'reference_revise_b',
    'AB-REFERENCE-FORMAT': 'reference_format',
}
REFERENCE_SECTIONS = {
    'a': ('技术标编制格式整理稿', 'a_organized',
          '辨认明确指定的技术栏目和表单，核对能确认的名称、父级、次序和层级限制。'),
    'b': ('技术与服务评审依据', 'b_organized',
          '核对哪些工作、功能、专项和演示需要单独作答，以及共同条件和证明义务分别适用哪些对象。'),
}
PLACEHOLDER = re.compile(r'\{([a-z_]+)\}')
REVIEW_TASKS = {
    'structure': 'AB-REVIEW-STRUCTURE',
    'scope': 'AB-REVIEW-SCOPE',
    'format': 'AB-REVIEW-FORMAT',
    'scoring': 'AB-REVIEW-SCORING',
    'meaning': 'AB-REVIEW-MEANING',
}
JSON_TEMPLATES = {task: f'review_{name}.txt' for name, task in REVIEW_TASKS.items()}
JSON_TEMPLATES['AB-REVISE'] = 'revise.txt'


@lru_cache(maxsize=None)
def resource(name):
    return (PROMPTS / name).read_text(encoding='utf-8')


def reference_messages(task, materials, provider):
    values = {
        'analysis_instruction': '', 'analysis_section': '',
        'specified_instruction': '', 'specified_section': '',
        'relation_check': '',
        **materials,
    }
    if analysis := materials.get('prior_analysis'):
        values.update(analysis_instruction='已有的核对意见供参考。请依据本次材料确认其建议。',
                      analysis_section=f'【编排前核对意见】\n{analysis}')
    if materials.get('specified_section'):
        values['specified_instruction'] = '保留所列指定栏目和表单在当前目录中的名称、父级及相对次序。'
    if task == 'AB-REFERENCE-ANALYZE':
        for side, (heading, key, check) in REFERENCE_SECTIONS.items():
            text = materials.get(key)
            values[f'{side}_section'] = f'【{heading}】\n{text}' if text else ''
            values[f'{side}_context_and_check'] = f'根据【{heading}】，{check}' if text else ''
        if values['a_section'] and values['b_section']:
            values['relation_check'] = ('核对哪些评分主题可写在指定栏目里，哪些只涉及指定栏目的某一部分，'
                                        '哪些需要在允许的层级并列。写明能确认归属的理由。')
    instructions, data = resource(REFERENCE_TASKS[task] + '.txt').split('\n---\n', 1)
    instructions = PLACEHOLDER.sub(lambda match: values[match[1]], instructions)
    # Substitute once so braces and dividers in the source materials remain literal.
    instructions = re.sub(r'\n{3,}', '\n\n', instructions).strip()
    data = re.sub(r'\n{3,}', '\n\n', data).strip()
    return render_prompt(instructions, {'material': PLACEHOLDER.sub(lambda match: values[match[1]], data).strip()},
                         provider=provider)


def messages(task, inputs, *, provider):
    if task in REFERENCE_TASKS:
        return reference_messages(task, inputs['materials'], provider)
    if task in SEQUENTIAL_TASKS:
        instructions, material = resource(SEQUENTIAL_TASKS[task]).split('\n---\n\n', 1)
        values = {'reference': '', **inputs['materials']}
        return render_prompt(instructions.format_map({}), {'material': material.format_map(values).rstrip()},
                             provider=provider)
    if task in JSON_TEMPLATES:
        return render_prompt(resource(JSON_TEMPLATES[task]),
                             {'material': inputs['materials']['review_material']}, provider=provider)
    if task == 'C-DRAFT':
        return render_prompt(resource('c_draft.txt'),
                             {'material': '【C 技术需求整理结果】\n' + inputs['materials']['c_organized']},
                             provider=provider)
    sections = json.loads(resource('sections.json'))
    materials = inputs['materials']
    descriptions, blocks = [], []
    for key, spec in sections['materials'].items():
        if key in materials:
            title = spec['title']
            descriptions.append(f'- 「{title}」{spec["use"]}')
            blocks.append(f'【{title}】\n{materials[key]}')
    values = {'materials': '\n'.join(descriptions), 'output': sections['output'][inputs['output']]}
    if task == 'AB-FORMAT':
        values['recovery'] = sections['format_recovery'] if inputs['output'] == 'markdown' else ''
    else:
        has_a, has_b = 'a_organized' in materials, 'b_organized' in materials
        scoped = [key for key, include in (
            ('a', has_a), ('b', has_b), ('relations', has_a and has_b)) if include]
        rules = [*scoped, 'forms', 'proofs', 'fidelity']
        if has_a:
            rules.append('annexes')
        rules.append('analysis_titles' if task == 'AB-ANALYZE' else 'titles')
        if task == 'AB-GENERATE':
            rules.insert(rules.index('forms') + 1, 'fixed_leaf')
        values.update(
            rules='\n\n'.join(line for key in rules for line in sections['rules'][key]),
            dimensions=sections['dimensions'] if has_b else '',
            analysis_items='\n'.join('- ' + sections['analysis_items'][key] for key in scoped),
        )
    template = resource(TEMPLATES[task] + '.txt').format_map(values)
    prompt = '\n\n'.join(part.strip() for part in template.split('\n\n') if part.strip())
    return render_prompt(prompt, {'material': '\n\n'.join(blocks)}, provider=provider)


TASKS = {
    task: TextTask(stage, messages, version)
    for task, stage, version in (
        ('AB-GENERATE', 'ab_generation', 'ab-directory-2'),
        ('AB-ANALYZE', 'ab_analysis', 'ab-directory-1'),
        ('AB-FORMAT', 'ab_format', 'ab-directory-1'),
        ('C-DRAFT', 'c_drafting', 'c-draft-1'),
    )
}
TASKS.update({
    task: TextTask('ab_revise' if task == 'AB-REVISE' else 'ab_review', messages, 'ab-review-2',
                   json_output=True)
    for task in JSON_TEMPLATES
})
TASKS.update({
    task: TextTask('ab_sequential', messages, 'ab-sequential-1',
                   json_output=task == 'AB-SEQUENTIAL-FORMAT',
                   parse_json=parse_json_response if task == 'AB-SEQUENTIAL-FORMAT' else None)
    for task in SEQUENTIAL_TASKS
})
TASKS.update({
    task: TextTask('ab_reference', messages, 'ab-reference-2',
                   json_output=task == 'AB-REFERENCE-FORMAT',
                   parse_json=partial(parse_json_response, allow_note_titles=True)
                   if task == 'AB-REFERENCE-FORMAT' else None)
    for task in REFERENCE_TASKS
})
