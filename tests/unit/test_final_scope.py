from contextlib import closing

from bid_outline.model.directory_labels import display_label, title_notes
from bid_outline.model.text_directory import parse
from bid_outline.workflow.final_scope import inspect, parse_judgments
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
            ids[x] for x in ('分项报价表', '法人代表授权书', '营业执照')}
        assert {c['node_id'] for c in candidates} >= {ids['投标资格与项目团队承诺'], ids['制造商授权书']}
        first = ledger.edit('main', 'final_scope', root, expected_parent=base, edits=changes)
        assert ledger.edit('main', 'final_scope', root, expected_parent=base, edits=changes) == first
        version = first['version_artifact_id']
        saved = {node['title']: node for node in artifacts.get(version)['nodes']}
        assert saved['其他相关文件']['node_id'] == ids['其他相关文件']
        assert saved['其他相关文件']['parent_id'] is None
        assert saved['设备检测报告']['material_requirement']['kind'] == 'real_material_required'
        assert saved['电源检测报告']['material_requirement']['kind'] == 'real_material_required'
        assert saved['报告编号']['hide_in_directory']
        assert '报告编号' in ledger.render_version(version)
        visible = ledger.render_version(version, numbered=True, display=True)
        assert '报告编号' not in visible and '1.1.1.1 报告结论' in visible and '1.1.1.2 电源检测报告' in visible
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


def test_explicit_technical_format_and_source_linked_proof_override_administration(tmp_path):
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
        marked = {a['node_id'] for a in actions if a['action'] == 'annotate' and 'material_requirement' in a['fields']}
        ids = {n['title']: n['node_id'] for n in nodes}
        assert all(a['action'] != 'remove' for a in actions)
        assert ids['法人代表授权书'] in marked


def test_model_cannot_quote_only_the_administrative_half_of_shared_scope():
    refs = {'node_id': 'a', 'can_delete': True, 'records': [{'category': 'A', **record(
        '工作经历证明仅用于资格审查，但技术评分仍需提供该证明。')}]}
    assert parse_judgments('1：删除：依据 1，工作经历证明仅用于资格审查', [(1, refs)]) == {}
