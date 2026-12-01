"""Exercise sequential directory adoption through the CLI."""
import json

import pytest

from bid_outline.cli import main
from test_ab_directory import organized
from test_ab_directory_review import fixture, node, read


def test_sequential_revision_runs_a_b_and_polish_with_writing_basis(tmp_path):
    checkpoint = organized(
        tmp_path / 'organized',
        a=['技术部分包括概述和专项建设方案。'],
        b=['专项建设方案包括供水专项。'],
        original_a=['技术部分包括概述和专项建设方案。'],
        original_b=['专项建设方案包括供水专项。'],
    )
    initial_draft = '# 专项建设方案\n  供水专项'
    initial_tree = '专项建设方案\n  供水专项'
    a_draft = '概述\n二、专项建设方案\n  供水专项'
    a_json = {'status': 'ok', 'nodes': [
        {'title': '概述', 'children': []},
        {'title': '二、专项建设方案', 'children': [{'title': '供水专项', 'children': []}]},
    ]}
    b_draft = ('概述\n专项建设方案\n  供水专项\n  数据对接方案\n'
               '    编写依据：需提交数据对接说明。\n  编写依据：两小时内提交。')
    b_json = {'status': 'ok', 'nodes': [
        {'title': '概述', 'children': []},
        {'title': '专项建设方案', 'writing_basis': ['两小时内提交。'], 'children': [
            {'title': '供水专项', 'children': []},
            {'title': '数据对接方案', 'children': [],
             'writing_basis': ['需提交数据对接说明。']},
        ]},
    ]}
    polish_draft = b_draft
    polish_json = b_json
    replies = [
        initial_draft, initial_tree,
        a_draft, json.dumps(a_json, ensure_ascii=False),
        b_draft, json.dumps(b_json, ensure_ascii=False),
        polish_draft, json.dumps(polish_json, ensure_ascii=False),
    ]
    responses = fixture(tmp_path / 'responses.json', replies)
    target = tmp_path / 'sequential'
    assert main(['ab-directory', '--stage-input', checkpoint, '--run', str(target),
                 '--sequential-revision', '--fake-responses', responses]) in {0, 2}
    result = read(target, 'result')
    assert result['sequential']['status'] == 'completed'
    assert result['sequential']['B']['pending'] == [
        {'code': 'draft_writing_basis_owner_unconfirmed', 'line': 6},
    ]
    assert [attempt['step'] for attempt in result['attempts']] == [
        'generate_free', 'format_indent',
        'sequential_a_draft', 'sequential_a_format',
        'sequential_b_draft', 'sequential_b_format',
        'sequential_polish_draft', 'sequential_polish_format',
    ]
    tree = read(target, 'tree')
    titles = [row['title'] for row in tree['nodes']]
    assert titles == ['概述', '专项建设方案', '供水专项', '数据对接方案']
    basis = [row for row in tree['nodes'] if row.get('writing_basis')]
    assert len(basis) == 1
    assert basis[0]['title'] == '数据对接方案'
    assert basis[0]['writing_basis'] == ['需提交数据对接说明。']
    folder = target / 'stages' / 'ab_directory' / 'sequential' / 'b'
    assert '两小时内提交。' in (folder / 'format_output.json').read_text()
    assert '两小时内提交。' not in (folder / 'candidate.json').read_text()
    assert 'writing_basis.json' in {path.name for path in
                                    (target / 'stages' / 'ab_directory').iterdir()}
    calls = target / 'calls'
    attempt_by_step = {attempt['step']: attempt for attempt in result['attempts']}
    a_input = (calls / attempt_by_step['sequential_a_draft']['call_ids'][0] / 'input.md').read_text()
    assert '【当前技术标目录】' in a_input
    assert '专项建设方案' in a_input
    assert a_input.count('---') == 1
    format_input = (calls / attempt_by_step['sequential_a_format']['call_ids'][0] / 'input.md').read_text()
    assert '【修订草稿全文】' in format_input
    polish_input = (calls / attempt_by_step['sequential_polish_draft']['call_ids'][0] / 'input.md').read_text()
    assert '  数据对接方案\n  编写依据：需提交数据对接说明。' in polish_input


@pytest.mark.parametrize('possible_technical_use', [False, True])
def test_rejected_b_finalizes_scope_from_adopted_a_and_archives_admin_notes(tmp_path, possible_technical_use):
    admin = ['供应商基本信息', '中小（微）企业声明函（服务）或残疾人福利性单位声明函',
             '分项报价表（分包号：A-01）（服务类）']
    technical = ['实施方案', '技术和商务要求偏离表']
    requirements = [*admin, *technical]
    a_material = '\n'.join(f'{i}、{title}' for i, title in enumerate(requirements, 1))
    checkpoint = organized(tmp_path / 'organized', a=[a_material], b=['对实施方案进行评价。'],
                           original_a=requirements, original_b=['对实施方案进行评价。'])
    initial = '\n'.join(technical)
    note = '表格按招标文件模板填写。'
    notes = dict.fromkeys(admin, note)
    if possible_technical_use:
        notes[admin[0]] = '本表同时用于技术评分，需提交盖章材料。'
    a_draft = '\n'.join([*(f'{title}\n编写依据：{text}' for title, text in notes.items()), *technical])
    a_json = {'status': 'ok', 'nodes': [
        *({**node(title), 'writing_basis': [text]} for title, text in notes.items()),
        *(node(title) for title in technical),
    ]}
    b_nodes = a_json['nodes'][:-1]
    b_candidate = {'status': 'ok', 'nodes': b_nodes}
    b_draft = a_draft.rsplit('\n', 1)[0]
    responses = fixture(tmp_path / 'replies.json', [
        '\n'.join(f'# {title}' for title in technical), initial, a_draft, json.dumps(a_json),
        b_draft, json.dumps(b_candidate),
    ])
    target = tmp_path / 'output'
    assert main(['ab-directory', '--stage-input', checkpoint, '--run', str(target),
                 '--sequential-revision', '--fake-responses', responses]) == 2
    result = read(target, 'result')
    rounds = result['sequential']
    assert rounds['A']['status'] == 'adopted'
    assert rounds['B']['failure_kind'] == 'revision_constraints'
    assert rounds['B']['input_version'] == rounds['B']['output_version'] == rounds['post_scope']['input_version']
    assert rounds['post_scope']['output_version'] == result['version_artifact_id']
    assert 'POLISH' not in rounds
    adopted_a = target / 'artifacts' / f"{rounds['A']['output_version']}.json"
    a_rows = {row['title']: row for row in json.loads(adopted_a.read_text())['data']['nodes']}
    assert all(not a_rows[title].get('sequential_a_specified') for title in admin)
    assert a_rows[technical[0]]['sequential_a_specified']
    scope = read(target, 'scope')
    kept = [admin[0]] if possible_technical_use else []
    assert [row['title'] for row in read(target, 'tree')['nodes']] == [*kept, *technical]
    assert {row['title']: row['writing_basis'] for row in scope['archived_administrative_requirements']} == {
        title: [note] for title in admin if title not in kept}
    assert [row['title'] for row in read(target, 'writing_basis')['nodes']] == kept
    if kept:
        assert any(row.get('node_id') == a_rows[kept[0]]['node_id'] for row in scope['pending'])


def test_call_limit_during_revision_still_runs_final_scope(tmp_path):
    title = '实施方案'
    checkpoint = organized(tmp_path / 'organized', a=[title], original_a=[title])
    target = tmp_path / 'output'
    responses = fixture(tmp_path / 'replies.json', [f'# {title}', title])
    config = tmp_path / 'config.json'
    config.write_text('{"max_run_calls": 2}', encoding='utf-8')
    assert main(['ab-directory', '--stage-input', checkpoint, '--run', str(target), '--config', str(config),
                 '--sequential-revision', '--fake-responses', responses]) == 2
    result = read(target, 'result')['sequential']
    assert result['A']['reason'] == 'call_limit'
    assert result['post_scope']['input_version'] == result['A']['input_version']
    assert [row['title'] for row in read(target, 'tree')['nodes']] == [title]


@pytest.mark.parametrize('change', ['adopt', 'drop_parent', 'drop_fixed_child', 'drop_draft_note', 'ambiguous'])
def test_polish_protects_fixed_and_specified_nodes_after_a(tmp_path, change):
    table = '技术需求偏离表'
    parent = '其他技术资料'
    placeholder = '[此处列出相关说明]'
    source = organized(tmp_path / 'organized', a=[f'C1、{table}\nC2、实施方案\nC3、{parent}'],
                       original_a=[f'C1、{table}', '| 技术要求 | 投标响应 | 偏离 |',
                                   '投标人必须提供本表。', 'C2、实施方案', f'C3、{parent}'])
    initial = f'实施方案\n{parent}\n  {placeholder}'
    initial_draft = f'# 实施方案\n# {parent}\n## {placeholder}'
    a_draft = f'{table}\n实施方案\n{parent}\n  {placeholder}'
    a_output = {'status': 'ok', 'nodes': [node(table), node('实施方案'), node(parent, node(placeholder))]}
    polished = f'{table}\n实施方案\n编写依据：验收时提交实施记录。\n{parent}'
    final_nodes = [node(table), {**node('实施方案'), 'writing_basis': ['验收时提交实施记录。']}, node(parent)]
    if change == 'drop_parent':
        polished = polished.rsplit('\n', 1)[0]
        final_nodes.pop()
    elif change == 'drop_fixed_child':
        polished = polished.replace(f'{table}\n', f'{table}\n  技术指标\n')
        final_nodes[0]['children'].append(node('技术指标'))
    elif change == 'drop_draft_note':
        final_nodes[1].pop('writing_basis')
    final = {'status': 'ambiguous', 'nodes': []} if change == 'ambiguous' else {'status': 'ok', 'nodes': final_nodes}
    target = tmp_path / 'output'
    responses = fixture(tmp_path / 'replies.json', [initial_draft, initial, a_draft, json.dumps(a_output),
                                                  polished, json.dumps(final)])
    assert main(['ab-directory', '--stage-input', source, '--run', str(target),
                 '--sequential-revision', '--fake-responses', responses]) in {0, 2}
    result = read(target, 'result')['sequential']
    assert result['A']['status'] == 'adopted'
    assert result['B']['status'] == 'not_applicable'
    assert result['POLISH']['status'] == {'adopt': 'adopted', 'ambiguous': 'ambiguous'}.get(change, 'rejected')
    assert 'post_scope' in result
    tree = read(target, 'tree')['nodes']
    fixed, = [row for row in tree if row.get('fixed_form_id')]
    assert fixed['title'] == table and not any(row['parent_id'] == fixed['node_id'] for row in tree)
    assert parent in [row['title'] for row in tree]
    assert (placeholder not in [row['title'] for row in tree]) == (change == 'adopt')
