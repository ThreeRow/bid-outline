"""Assemble the prompts for A/B calls and C initial directory generation."""
from functools import lru_cache
from pathlib import Path
import json

from bid_outline.model.executor import TextTask
from bid_outline.model.text_tasks import render_prompt


PROMPTS = Path(__file__).resolve().parents[2] / 'model' / 'prompts' / 'ab_directory'
TEMPLATES = {'AB-GENERATE': 'generate', 'AB-ANALYZE': 'analyze', 'AB-FORMAT': 'format'}


@lru_cache(maxsize=None)
def resource(name):
    return (PROMPTS / name).read_text(encoding='utf-8')


def messages(task, inputs, *, provider):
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
