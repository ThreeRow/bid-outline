from contextlib import closing

from bid_outline.model.directory_labels import display_label, title_notes
from bid_outline.model.text_directory import parse
from bid_outline.workflow.ab_directory.scope import check_scope
from bid_outline.workflow.directory_cleanup import inspect, material_only, material_requirements, versioned_actions
from bid_outline.workflow.final_scope import parse_judgments
from bid_outline.storage import ArtifactStore, RunRepository, VersionConflict
from bid_outline.storage.directory_history import DirectoryHistory
import pytest


def record(text, section=()):
    return {'text': text, 'context': [], 'source': {'section_path': list(section)}}


def test_scope_cuts_multiple_branches_but_preserves_mixed_and_technical_proofs(tmp_path):
    text = ('投标文件\n  分项报价表\n    合计\n  其他相关文件\n    法人代表授权书\n    项目实施方案\n'
            '      设备检测报告\n        报告编号\n        报告结论\n        电源检测报告\n'
            '  资格证明文件\n    营业执照\n    制造商授权书\n'
            '  投标资格与项目团队承诺\n  配置清单（不含报价）')
    artifacts = ArtifactStore(tmp_path)
    with closing(RunRepository(tmp_path)) as repo:
        ledger = DirectoryHistory(repo, artifacts)
        root = artifacts.put('model_result', {'text': text})
        base = ledger.submit('main', 'base', root, allow_flat=True)['version_artifact_id']
        nodes = artifacts.get(base)['nodes']
        ids = {node['title']: node['node_id'] for node in nodes}
        sources = {'C': [record('须提供设备检测报告，报告结论需标明合格。', ['技术要求'])]}
        changes, candidates, _ = inspect(nodes, parse(text).roots, sources, [])
        assert {e['node_id'] for e in changes if e['action'] == 'remove'} == {
            ids[x] for x in ('分项报价表', '法人代表授权书', '资格证明文件')}
        assert ids['投标资格与项目团队承诺'] in {c['node_id'] for c in candidates}
        first = ledger.edit('main', 'final_scope', root, expected_parent=base, edits=changes)
        assert ledger.edit('main', 'final_scope', root, expected_parent=base, edits=changes) == first
        version = first['version_artifact_id']
        saved = {node['title']: node for node in artifacts.get(version)['nodes']}
        assert saved['其他相关文件']['node_id'] == ids['其他相关文件']
        assert saved['其他相关文件']['parent_id'] is None
        assert 'material_requirement' not in saved['设备检测报告']
        assert '报告编号' in ledger.render_version(version)
        visible = ledger.render_version(version, numbered=True, display=True)
        assert '1.1.1.1 报告编号' in visible and '1.1.1.3 电源检测报告' in visible
        assert '配置清单（不含报价）' in visible
        with pytest.raises(VersionConflict):
            ledger.edit('main', 'stale', root, expected_parent=base, edits=changes)


def test_only_safe_bracket_groups_appear_as_node_notes():
    raw = '硬件配置（CPU、内存、硬盘）及升级服务（仅严重故障，2小时内响应）（格式见附件3）'
    fields = title_notes(raw)
    assert [r['text'] for r in fields['title_notes']] == ['CPU、内存、硬盘']
    assert display_label({'title': raw, **fields}) == '硬件配置及升级服务（仅严重故障，2小时内响应）（格式见附件3）'
    assert display_label({'title': raw, 'format_specified': True, **fields}) == raw
    for value in ('对接服务（IVMS-3000N-S16）', '配套证明（含★项，CMA/CNAS检测报告）',
                  '接入交换机（楼层/市级/县级）', '工作站（C86/ARM）', '数量说明（12台）'):
        assert title_notes(value) == {}


def test_model_cannot_delete_on_title_only_or_quote_an_unrelated_phrase():
    a = {'node_id': 'a', 'can_delete': True, 'records': [
        {'category': 'A', **record('仅用于资格审查。')}]}
    b = {'node_id': 'b', 'can_delete': False, 'records': a['records']}
    c = {'node_id': 'c', 'can_delete': True, 'records': [
        {'category': 'B', **record('用于证明拟派人员资质。')}]}
    d = {'node_id': 'd', 'can_delete': True, 'records': []}
    group = list(enumerate([a, b, c, d], 1))
    assert set(parse_judgments('1：删除：依据 1，仅用于资格审查。\n2：删除：依据 1，仅用于资格审查。\n'
                               '3：删除：依据 1，用于证明拟派人员资质。\n4：删除：依据 1，仅用于资格审查。', group)) == {'a'}
    assert parse_judgments('1：保留：保留原项\n1：删除：依据 1，仅用于资格审查。', group) == {}


def test_explicit_format_is_protected_and_source_linked_proof_is_retained_as_evidence(tmp_path):
    text = '项目实施方案\n  法人代表授权书\n  报价表\n其他相关文件\n  制造商授权书'
    artifacts = ArtifactStore(tmp_path)
    with closing(RunRepository(tmp_path)) as repo:
        ledger = DirectoryHistory(repo, artifacts)
        root = artifacts.put('model_result', {'text': text})
        base = ledger.submit('main', 'base', root, allow_flat=True)['version_artifact_id']
        nodes = artifacts.get(base)['nodes']
        refs = {'A': [record('1. 报价表', ['技术文件'])],
                'B': [record('项目实施方案：提供法人代表授权书。')]}
        actions, _, _ = inspect(nodes, parse(text).roots, refs, [])
        ids = {n['title']: n['node_id'] for n in nodes}
        assert {a['node_id'] for a in actions if a['action'] == 'remove'} == {
            ids['法人代表授权书'], ids['制造商授权书']}
        version = ledger.edit('main', 'clean', root, expected_parent=base, edits=actions)['version_artifact_id']
        removed = [{'path': list(path), 'kind': 'material'} for action in actions for path in action.get('material_paths', [])]
        retained, pending = material_requirements(parse(ledger.render_version(version)).roots, refs, [], removed)
        assert [(r['path'], r['text']) for r in retained] == [(['项目实施方案'], refs['B'][0]['text'])]
        assert [item['path'][-1] for item in pending] == ['制造商授权书']


def test_model_cannot_quote_only_the_administrative_half_of_shared_scope():
    refs = {'node_id': 'a', 'can_delete': True, 'records': [{'category': 'A', **record(
        '工作经历证明仅用于资格审查，但技术评分仍需提供该证明。')}]}
    assert parse_judgments('1：删除：依据 1，工作经历证明仅用于资格审查', [(1, refs)]) == {}


def test_material_classification_keeps_technical_topics_and_authored_reports():
    for title in ('资格证书', '拟派人员名单', '项目经理简历', '类似软件开发项目工作经验证明', '系统规划与管理师证书',
                  '资格证书（网络工程师、系统集成项目管理工程师、系统分析师）'):
        assert material_only(title)
    for title in ('项目团队', '人员组织', '职责分工', '项目团队与资格证书', '履约方案及资质证明'):
        assert not material_only(title)
    assert material_only('设备检测报告', [record('提交第三方出具的设备检测报告复印件。')])
    assert not material_only('设备检测报告', [record('项目验收时出具设备检测报告。')])


def test_draft_lifts_with_same_visible_title_leave_both_shells():
    outline = [(('附件',), {'node_id': 'a', 'parent_id': None, 'title': '附件'}),
               (('附件', '服务方案'), {'node_id': 'b', 'parent_id': 'a', 'title': '服务方案'}),
               (('目录',), {'node_id': 'c', 'parent_id': None, 'title': '目录'}),
               (('目录', '服务方案'), {'node_id': 'd', 'parent_id': 'c', 'title': '服务方案'})]
    edits, pending = versioned_actions(outline, [{'path': [shell], 'action': '提升子项'} for shell in ('附件', '目录')])
    assert edits == [] and len(pending) == 2


def test_navigation_removal_cannot_hide_a_protected_descendant():
    text = '评分索引表\n  实施方案\n实施方案'
    nodes = [
        {'node_id': 'index', 'parent_id': None, 'order': 1, 'title': '评分索引表'},
        {'node_id': 'protected', 'parent_id': 'index', 'order': 1, 'title': '实施方案'},
        {'node_id': 'duplicate', 'parent_id': None, 'order': 2, 'title': '实施方案'},
    ]
    roots = parse(text, allow_flat=True).roots
    edits, _, _ = inspect(nodes, roots, {}, [])
    assert [(item['node_id'], item['action']) for item in edits] == [('index', 'remove')]
    edits, _, _ = inspect(nodes, roots, {}, [], preserve_structure={'protected'})
    assert edits == []


def test_scope_matches_proof_to_its_product_row_and_package():
    nodes = [
        {'node_id': 'device', 'parent_id': None, 'order': 1, 'title': '室内交换设备（采购包1）'},
        {'node_id': 'feature', 'parent_id': 'device', 'order': 1, 'title': '抗干扰能力响应'},
        {'node_id': 'report', 'parent_id': 'feature', 'order': 1, 'title': '第三方检验报告'},
    ]

    def requirement(product, row, package):
        text = f'{row} | {product}\n（1台） | 抗干扰能力须附第三方检验报告复印件，否则不得分。'
        return {**record(text), 'context': ['序号 | 产品名称 | 技术需求', f'包号：{package}'],
                'source': {'section_path': ['技术要求'], 'row': row}, 'evidence_id': f'ev_row{row}'}

    matching = requirement('室内交换设备', 1, 1)
    foreign = [requirement('室外交换设备', 2, 1), requirement('室内交换设备', 3, 2)]
    edits, pending, *_ = check_scope(nodes, {'A': [], 'B': [], 'C': foreign})
    assert not edits
    assert {item['node_id'] for item in pending} == {'report'}

    edits, _, retained, _, transfers, _ = check_scope(nodes, {'A': [], 'B': [], 'C': [matching, *foreign]})
    remaining, _, _ = DirectoryHistory.preview_edits(nodes, edits)
    assert [row['node_id'] for row in remaining] == ['device', 'feature']
    assert [row['evidence_id'] for row in retained] == ['ev_row1']
    assert transfers[0]['target_node_id'] == 'feature'
    assert remaining[-1]['writing_basis_sources'] == ['ev_row1']


def test_scope_preserves_technical_numbers_while_cleaning_title_annotations():
    title = '1.1 1.1 现场测试（分值：5分）'
    label = '1.1 现场测试（分值：5分）'
    nodes = [
        {'node_id': 'plan', 'parent_id': None, 'order': 1, 'title': '安装方案'},
        {'node_id': 'test', 'parent_id': 'plan', 'order': 1, 'title': title,
         'ab_title': {'original_title': title, 'display_title': label, 'match_title': label,
                      'source_sequence': '1.1'}},
        {'node_id': 'band', 'parent_id': 'plan', 'order': 2, 'title': '1.2 GHz频段响应'},
    ]
    sources = {'A': [], 'B': []}
    edits, *_ = check_scope(nodes, sources)
    remaining, _, _ = DirectoryHistory.preview_edits(nodes, edits)
    assert [display_label(row) for row in remaining] == ['安装方案', '现场测试', '1.2 GHz频段响应']
    assert remaining[1]['writing_basis'] == ['分值：5分']
    assert not check_scope(remaining, sources)[0]
