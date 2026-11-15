import json

import pytest

from bid_outline.storage import ArtifactStore, RunRepository, VersionConflict
from bid_outline.storage.directory_history import DirectoryHistory


@pytest.fixture
def history(tmp_path):
    repo = RunRepository(tmp_path)
    artifacts = ArtifactStore(tmp_path)
    yield DirectoryHistory(repo, artifacts), artifacts, repo
    repo.close()


def reply(artifacts, text):
    return artifacts.put('model_result', {'text': text})


def test_versions_preserve_order_identity_rename_and_source(history):
    ledger, artifacts, _ = history
    first = ledger.submit('main', 'B', reply(artifacts, '方案\n  部署\n服务\n  部署'))
    aid = first['version_artifact_id']
    nodes = artifacts.get(aid)['nodes']
    root, child, service, child2 = nodes
    assert child['node_id'] != child2['node_id']
    second = ledger.submit('main', 'C', reply(artifacts, '技术方案\n  部署\n  联调\n服务\n  部署'),
        expected_parent=aid, renames={root['node_id']: '技术方案'})
    next_version = artifacts.get(second['version_artifact_id'])
    assert next_version['parent_version_id'] == aid
    assert next_version['nodes'][0]['node_id'] == root['node_id']
    assert next_version['nodes'][1]['node_id'] == child['node_id']
    assert next_version['changes']['renamed'] == {root['node_id']: '技术方案'}
    assert ledger.render_version(second['version_artifact_id'], numbered=True).splitlines()[:3] == [
        '1 技术方案', '  1.1 部署', '  1.2 联调']
    assert ledger.render_version(second['version_artifact_id']) == next_version['text']


def test_flat_reply_never_moves_head_and_one_repair_is_durable(history, tmp_path):
    ledger, artifacts, repo = history
    first = ledger.submit('main', 'initial', reply(artifacts, '方案\n  部署'))
    version = first['version_artifact_id']
    flat = reply(artifacts, '方案\n部署\n联调')
    rejected = ledger.submit('main', 'C', flat, expected_parent=version)
    assert rejected['status'] == 'repair_required'
    assert ledger.head('main') == version
    repaired = reply(artifacts, '方案\n  部署\n  联调')
    decision = ledger.apply_repair(rejected['update_id'], repaired)
    assert decision['status'] == 'adopted' and decision['repair_attempts'] == 1
    other = DirectoryHistory(repo, artifacts)
    assert other.apply_repair(rejected['update_id'], repaired) == decision
    with pytest.raises(ValueError, match='already recorded'):
        other.apply_repair(rejected['update_id'], reply(artifacts, '方案\n  联调\n  部署'))
    assert ledger.head('main') == decision['version_artifact_id']
    assert list((tmp_path / 'stages/directory_updates' / rejected['update_id']).glob('*/tree.json'))


def test_failed_repair_cannot_drop_or_add_titles(history):
    ledger, artifacts, _ = history
    decision = ledger.submit('main', 'B', reply(artifacts, '方案\n部署\n联调'))
    failed = ledger.apply_repair(decision['update_id'], reply(artifacts, '方案\n  部署'))
    assert failed['status'] == 'rejected'
    assert any(d['code'] == 'repair_content_changed' for d in failed['parse']['diagnostics'])
    assert ledger.head('main') is None
    with pytest.raises(ValueError, match='already recorded'):
        ledger.apply_repair(decision['update_id'], reply(artifacts, '方案\n  部署\n  联调'))


def test_stale_update_and_stale_repair_cannot_overwrite_newer_version(history):
    ledger, artifacts, _ = history
    first = ledger.submit('main', 'first', reply(artifacts, '方案'))
    version = first['version_artifact_id']
    pending = ledger.submit('main', 'pending', reply(artifacts, '方案\n部署'), expected_parent=version)
    second = ledger.submit('main', 'second', reply(artifacts, '方案\n  实施'), expected_parent=version)
    with pytest.raises(VersionConflict):
        ledger.submit('main', 'stale', reply(artifacts, '方案\n  培训'), expected_parent=version)
    with pytest.raises(VersionConflict):
        ledger.apply_repair(pending['update_id'], reply(artifacts, '方案\n  部署'))
    assert ledger.head('main') == second['version_artifact_id']


def test_prose_is_not_eligible_for_repair_and_idempotence_requires_same_input(history):
    ledger, artifacts, _ = history
    source = reply(artifacts, '根据您提供的资料，本次不需要展开。\n无')
    decision = ledger.submit('main', 'B', source)
    assert decision['status'] == 'rejected'
    assert ledger.submit('main', 'B', source) == decision
    with pytest.raises(ValueError, match='not eligible'):
        ledger.apply_repair(decision['update_id'], reply(artifacts, '方案'))
    with pytest.raises(ValueError, match='different inputs'):
        ledger.submit('main', 'B', reply(artifacts, '新方案'))


def test_duplicate_siblings_are_not_falsely_matched_by_title(history):
    ledger, artifacts, _ = history
    source = reply(artifacts, '方案\n  专项\n  专项')
    first = ledger.submit('main', 'B', source)
    aid = first['version_artifact_id']
    second = ledger.submit('main', 'C', source, expected_parent=aid)
    version = artifacts.get(second['version_artifact_id'])
    assert len(version['changes']['reused']) == 1
    assert len(version['changes']['ambiguous_correspondence']) == 2
    assert len({n['node_id'] for n in version['nodes']}) == 3


def test_explicit_framework_flat_contract_and_depth_limit(history):
    ledger, artifacts, _ = history
    flat = reply(artifacts, '技术方案\n服务方案')
    assert ledger.submit('framework', 'B', flat, allow_flat=True)['status'] == 'adopted'
    deep = reply(artifacts, '方案\n  部署\n    参数\n      证明\n        明细')
    assert ledger.submit('final', 'final', deep, max_depth=4)['status'] == 'repair_required'


def test_empty_directory_requires_explicit_scope_contract(history):
    ledger, artifacts, _ = history
    first = ledger.submit('main', 'A', reply(artifacts, '报价表'))
    clear = ledger.submit('main', 'scope', reply(artifacts, '无'),
                          expected_parent=first['version_artifact_id'], allow_empty=True)
    assert clear['status'] == 'adopted'
    assert artifacts.get(clear['version_artifact_id'])['nodes'] == []
    assert ledger.render_version(clear['version_artifact_id']) == ''


def test_cannot_repair_marker_is_a_failure_not_a_title(history):
    ledger, artifacts, _ = history
    decision = ledger.submit('main', 'B', reply(artifacts, '方案\n部署'))
    failed = ledger.apply_repair(decision['update_id'], reply(artifacts, '无法修复'))
    assert failed['status'] == 'rejected'
    assert ledger.head('main') is None
    assert 'repair_failed' in {d['code'] for d in failed['parse']['diagnostics']}
