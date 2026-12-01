"""Exercise the draft-and-JSON route through the CLI."""
import json

import pytest

from bid_outline.cli import main
from bid_outline.storage import ArtifactStore
from test_ab_directory import organized, request_text
from test_ab_directory_review import fixture, node, read


def tree(*nodes):
    return json.dumps({'status': 'ok', 'nodes': list(nodes)}, ensure_ascii=False)


def run(tmp_path, replies, *, config=None, **input_materials):
    checkpoint = organized(tmp_path / 'organized', **input_materials)
    target = tmp_path / 'output'
    responses = fixture(tmp_path / 'replies.json', replies)
    args = ['ab-directory', '--stage-input', checkpoint, '--run', str(target),
            '--fake-responses', responses]
    if config is None:
        args.append('--reference-tree-revision')
    else:
        args.extend(['--config', fixture(tmp_path / 'config.json', config)])
    assert main(args) in {0, 2}
    return target, read(target, 'result')


def by_step(result):
    return {item['step']: item for item in result['attempts']}


def test_organized_materials_feed_draft_and_b_revision(tmp_path):
    overview = {**node('概述'), 'writing_basis': ['交付前核对服务范围。']}
    implementation = {**node('实施方案'), 'writing_basis': ['验收时一并提交记录。']}
    requires_a = '一、概述\n二、实施方案'
    upstream_b = '原评审表：实施方案须包含安装、测试。'
    replies = [
        '概述\n实施方案\n编写依据：验收时一并提交记录。',
        tree(overview, implementation),
        '概述\n实施方案\n  安装计划\n  联调测试',
        tree(node('概述'), node('实施方案', node('安装计划'), node('联调测试'))),
    ]
    target, result = run(tmp_path, replies, a=[requires_a], b=[upstream_b],
                         c=['仅 C 补写时提供的约束'], original_a=['概述', '实施方案', '分项报价表'])
    out = target / 'stages' / 'ab_directory'
    steps = by_step(result)
    assert list(steps) == ['reference_initial_draft', 'reference_initial_format',
                           'sequential_b_draft', 'sequential_b_format']
    assert steps['reference_initial_draft']['task_type'] == 'AB-REFERENCE-INITIAL-AB'
    assert not (out / 'references').exists()
    assert read(target, 'tree')['stream'] == 'ab_directory'
    initial_input = request_text(target, steps['reference_initial_draft'])
    b_input = request_text(target, steps['sequential_b_draft'])
    assert f'【技术标编制格式整理稿】\n{requires_a}' in initial_input
    assert '验收时一并提交记录。' in b_input
    assert all(f'【技术与服务评审依据】\n{upstream_b}' in text for text in (initial_input, b_input))
    assert '仅 C 补写时' not in initial_input + b_input
    assert '【当前目录中的指定栏目与表单】\n概述\n实施方案' in b_input
    assert result['sequential']['status'] == 'completed'
    accepted = result['sequential']['B']
    assert accepted['status'] == 'adopted'
    assert accepted['audit']['specified_path_differences'] == []
    version_before = ArtifactStore(target).get(accepted['input_version'])
    assert version_before['nodes'][1]['node_id'] == read(target, 'tree')['nodes'][1]['node_id']
    final_basis = read(target, 'writing_basis')
    assert [row['writing_basis'] for row in final_basis['nodes']] == [
        ['交付前核对服务范围。'], ['验收时一并提交记录。']]
    assert final_basis['version_artifact_id'] == result['version_artifact_id']
    assert (out / 'directory_for_c.md').read_text() == '# 概述\n# 实施方案\n## 安装计划\n## 联调测试\n'


@pytest.mark.parametrize('qualifier', ['a_only', 'b_only', 'mixed_a'])
def test_initial_variant_and_b_applicability(tmp_path, qualifier):
    a_only = qualifier == 'a_only'
    mixed_a = qualifier == 'mixed_a'
    original = '提供项目安装方案，并说明进度安排。'
    a = ['实施方案'] if a_only else ['实施方案\n分项报价表'] if mixed_a else []
    outline = ['实施方案', tree(node('实施方案'))]
    target, result = run(tmp_path, outline if a_only else outline * 2, a=a, b=[] if a_only else [original])
    steps = by_step(result)
    assert result['reference_generation']['variant'] == {'a_only': 'A', 'b_only': 'B', 'mixed_a': 'AB'}[qualifier]
    initial = request_text(target, steps['reference_initial_draft'])
    assert ('【技术标编制格式整理稿】' in initial) is bool(a)
    assert ('【技术与服务评审依据】' in initial) is not a_only
    assert 'A' not in result['sequential'] and 'POLISH' not in result['sequential']
    if mixed_a:
        assert '【技术标编制格式整理稿】\n实施方案\n分项报价表' in initial
        assert '分项报价表' not in request_text(target, steps['sequential_b_draft'])
    if a_only:
        assert list(steps) == ['reference_initial_draft', 'reference_initial_format']
        assert result['sequential']['B']['status'] == 'not_applicable'
    else:
        assert result['sequential']['B']['status'] == 'adopted'
        assert original in initial and original in request_text(target, steps['sequential_b_draft'])


def test_a1_fallback_and_failed_revision_exports_last_tree(tmp_path):
    material = '评分对象为技术实施方案，须安排系统安装。'
    outline = ['实施方案\n  系统安装', tree(node('实施方案', node('系统安装')))]
    ambiguous = '{"status":"ambiguous","nodes":[]}'
    target, result = run(tmp_path, ['初次草稿', ambiguous, '先安排实施方案和系统安装。',
                                    *outline, '修改草稿', ambiguous],
                         config={'directory_revision_route': 'reference_tree'}, b=[material])
    steps = by_step(result)
    assert result['selected_source'] == 'reference_a1_json'
    assert result['reference_generation']['initial']['status'] == 'ambiguous'
    assert '【编排前核对意见】' in request_text(target, steps['reference_a1_draft'])
    assert material in request_text(target, steps['reference_a1_analyze'])
    assert material in request_text(target, steps['reference_a1_draft'])
    record = result['sequential']['B']
    assert record['status'] == 'ambiguous'
    assert record['output_version'] == record['input_version'] == result['version_artifact_id']
    assert result['sequential']['post_scope']['input_version'] == record['output_version']
    assert 'sequential_polish_draft' not in steps
    assert (target / 'stages' / 'ab_directory' / 'directory_for_c.md').read_text() == '# 实施方案\n## 系统安装\n'


def test_c_fallback_keeps_its_own_input(tmp_path):
    c = '技术条款要求完成硬件安装和系统调试。'
    title = '设备安装与调试方案'
    target, result = run(tmp_path, ['# ' + title], c=[c])
    steps = by_step(result)
    assert result['selected_source'] == 'C'
    assert list(steps) == ['c_draft']
    actual = request_text(target, steps['c_draft'])
    assert c in actual and '参考目录' not in actual and '技术与服务评审依据' not in actual
    assert read(target, 'tree')['nodes'][0]['title'] == title


def test_reference_only_upstream_b_does_not_switch_initial_source(tmp_path):
    upstream = '| 技术要求响应情况 | 30 | 根据采购文件技术要求逐项响应 |'
    title = '设备安装与调试方案'
    outline = [title, tree(node(title))]
    target, result = run(tmp_path, ['# ' + title, *outline],
                         b=[upstream], c=['须开展设备安装与调试。'])
    assert result['selected_source'] == 'C'
    steps = by_step(result)
    assert list(steps) == ['c_draft', 'sequential_b_draft', 'sequential_b_format']
    assert upstream not in request_text(target, steps['c_draft'])
    assert upstream in request_text(target, steps['sequential_b_draft'])


def test_fixed_table_is_projected_out_and_restored_after_b_revision(tmp_path):
    form = '技术需求偏离表'
    plan = '设备安装方案'
    citation = '第四章评标标准要求提供的技术方案'
    prepared = [f'{plan}\n{citation}', tree(node(plan), node(citation))]
    moved = [f'{plan}\n  {form}\n    现场联调工作\n{citation}',
             tree(node(plan, node(form, node('现场联调工作'))), node(citation))]
    target, result = run(tmp_path, [*prepared, *moved],
                         a=[f'{form}\n{plan}\n{citation}'], b=['设备安装方案需说明现场联调工作。'],
                         original_a=['C1、' + form, '| 技术要求 | 投标响应 | 偏离 |',
                                     '投标人必须提供本表。', 'C2、' + plan, citation])
    steps = by_step(result)
    assert form not in request_text(target, steps['reference_initial_draft'])
    b_input = request_text(target, steps['sequential_b_draft'])
    assert citation in b_input and f'固定技术表仅作位置参照，表单保留为空叶：{form}' in b_input
    assert result['sequential']['B']['status'] == 'adopted'
    assert any(row['fixed_form'] for row in result['sequential']['B']['audit']['moved'])
    final = read(target, 'tree')['nodes']
    fixed, = [row for row in final if row.get('fixed_form_id')]
    assert fixed['parent_id'] is None
    assert all(row['parent_id'] != fixed['node_id'] for row in final)
    assert any(row['title'] == '现场联调工作' for row in final)
    assert citation in (target / 'stages' / 'ab_directory' / 'directory_numbered.txt').read_text()


def test_id_matching_keeps_same_titles_under_their_owners(tmp_path):
    first = {**node('现场测试'), 'writing_basis': ['部署测试需记录数据。']}
    second = {**node('现场测试'), 'writing_basis': ['售后测试需通知客户。']}
    draft = '设备部署方案\n  现场测试\n售后服务方案\n  现场测试'
    initial = tree(node('设备部署方案', first), node('售后服务方案', second))
    # The same child title now gives the formatter two possible matches.
    duplicate = tree(node('设备部署方案', node('现场测试'), node('现场测试')),
                     node('售后服务方案', node('现场测试')))
    target, result = run(tmp_path, [draft, initial, draft, duplicate],
                         b=['分别评价设备部署与售后服务。'])
    revision = result['sequential']['B']
    assert revision['status'] == 'adopted'
    assert len(revision['audit']['ambiguous_identity']) == 2
    assert any(note['writing_basis'] == ['部署测试需记录数据。']
               for note in revision['audit']['unbound_writing_basis'])
    notes = read(target, 'writing_basis')['nodes']
    assert [row['writing_basis'] for row in notes] == [['售后测试需通知客户。']]


def test_scope_moves_notes_and_proofs_with_the_cut(tmp_path):
    scoring = '项目经理：须提供资质证书复印件和近六个月任一月社保证明，加盖公章，否则不得分。'
    note = '验收时提交联调记录。'
    original = [
        node('实施方案', node('编写依据：' + note), node('冬雨季施工专项措施'),
             node('具体分部工程名称，如：土建施工方案', node('施工工艺流程')),
             node('支付方式与发票提供承诺')),
        node('项目经理配置', {**node('资质证书复印件'), 'writing_basis': ['扫描件须清楚。']}),
        node('商务和技术偏差表', node('技术要求')),
    ]
    draft = '实施方案\n  冬雨季施工专项措施\n项目经理配置\n商务和技术偏差表\n  技术要求'
    target, result = run(tmp_path, [draft, tree(*original), draft, '{"status":"ambiguous","nodes":[]}'],
                         a=['实施方案\n商务和技术偏差表'], b=[scoring], original_b=[scoring],
                         original_a=['商务和技术偏差表', '| 技术要求 | 投标响应 | 偏离 |'])
    store = ArtifactStore(target)
    scope = store.get(result['sequential']['pre_scope']['artifact_id'])
    changed = store.get(scope['output_version'])
    assert changed['parent_version_id'] == scope['input_version']
    rows = {row['title']: row for row in changed['nodes']}
    assert set(rows) == {'实施方案', '冬雨季施工专项措施', '项目经理配置', '商务和技术偏差表', '技术要求'}
    assert note in rows['实施方案']['writing_basis']
    manager = rows['项目经理配置']
    evidence, = read(target, 'evidence')['categories']['B']['records']
    assert set(manager['writing_basis']) == {scoring, '扫描件须清楚。'}
    assert evidence['evidence_id'] in manager['writing_basis_sources']
    assert any(item['target_node_id'] == manager['node_id'] for item in scope['writing_basis_transfers'])
    assert any(item['title'] == '支付方式与发票提供承诺' for item in scope['archived_scope_nodes'])
    assert result['sequential']['B']['status'] == 'ambiguous'
    assert result['version_artifact_id'] == scope['output_version']
    assert result['sequential']['post_scope']['actions'] == 0
    output = target / 'stages' / 'ab_directory'
    initial_review = (output / result['sequential']['pre_scope']['review_file']).read_text()
    final_review = (output / result['sequential']['post_scope']['review_file']).read_text()
    assert '支付方式与发票提供承诺【非范围】' in initial_review
    assert '资质证书复印件【非范围】' in initial_review
    assert '支付方式与发票提供承诺' not in final_review


def test_scope_keeps_unresolved_report_and_shows_review_without_edits(tmp_path):
    report = '第三方检测报告'
    draft = '施工方案\n  ' + report
    target, result = run(tmp_path, [draft, tree(node('施工方案', node(report)))], a=['施工方案'])
    assert result['sequential']['pre_scope']['actions'] == result['sequential']['post_scope']['actions'] == 0
    review = target / 'stages' / 'ab_directory' / 'scope_review.txt'
    assert report + '【待核】' in review.read_text()
    assert [row['title'] for row in read(target, 'tree')['nodes']] == ['施工方案', report]
