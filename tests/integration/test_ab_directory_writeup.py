"""Exercise C writeup from the standalone A/B adoption through the CLI."""
import json

from bid_outline.cli import main
from bid_outline.model.text_tasks import WRITEUP_TASK
from bid_outline.storage import ArtifactStore
from bid_outline.workflow import writeup_source
from test_ab_directory_reference_tree import run, tree
from test_ab_directory_review import fixture, node, read


def test_writeup_reuses_adopted_tree_and_exports_successful_batches(tmp_path, monkeypatch):
    title = '技术条款总体响应表'
    plan = {**node('第二章 实施方案', node('现场联调')), 'writing_basis': ['实施按评审要求组织。']}
    requirement = '验收前提交联调记录。发生复验时需一并提交整改记录。'
    source, adoption = run(
        tmp_path, ['实施方案\n  现场联调', tree(plan)],
        a=[title + '\n实施方案'], c=['供模型整理过的版本'],
        original_a=[f'C1、{title}', '| 技术要求 | 投标响应 | 偏离 |',
                    '投标人必须提供本表。', 'C2、实施方案'],
        original_c=[requirement, '售后技术支持须覆盖交付后一年。'])
    version = adoption['version_artifact_id']
    original = read(source, 'tree')['nodes']
    fixed, = [row for row in original if row.get('fixed_form_id')]

    monkeypatch.setattr(writeup_source, 'batches',
                        lambda units, elements, fits: [([unit], fits([unit])) for unit in units])
    reply = (f'# {title}\n此表正文应被忽略。\n# 实施方案\n## 现场联调\n\n{requirement}\n\n'
             '本节依次交代记录提交和复验时的整改材料。')
    replies = fixture(tmp_path / 'writeup_replies.json', {WRITEUP_TASK: [reply]})
    config = fixture(tmp_path / 'writeup_config.json',
                     {'workers': 1, 'transport_retries': 0, 'format_retries': 0})
    target = tmp_path / 'writeup'
    assert main(['ab-directory-writeup', '--source-run', str(source), '--run', str(target),
                 '--config', config, '--fake-responses', replies]) == 2

    exports = target / 'exports'
    handoff = json.loads((exports / 'directory_writeup.json').read_text())
    assert handoff['directory_version_artifact_id'] == version
    assert ArtifactStore(target).get(version)['nodes'] == original
    identity = ('node_id', 'parent_id', 'order')
    assert [tuple(row[k] for k in identity) for row in handoff['nodes']] == [
        tuple(row[k] for k in identity) for row in original]
    nodes = {row['title']: row for row in handoff['nodes']}
    assert nodes['实施方案']['writing_basis'] == plan['writing_basis']
    assert nodes[title]['node_id'] == fixed['node_id'] and nodes[title]['writing_notes'] == []
    assert all(row['parent_id'] != fixed['node_id'] for row in handoff['nodes'])
    note, = nodes['现场联调']['writing_notes']
    assert requirement in note['text'] and '本节依次交代' in note['text']
    assert (exports / 'directory_writeup.md').read_text() == (
        f'# {title}\n\n# 实施方案\n\n## 现场联调\n\n{requirement}\n\n'
        '本节依次交代记录提交和复验时的整改材料。\n')
    assert [row['status'] for row in handoff['batches']] == ['partial', 'failed']
    assert handoff['batches'][0]['batch_artifact_id'] == note['batch_artifact_id']
    assert any(item['kind'] == 'failed' for item in handoff['pending'])
    batch = ArtifactStore(target).get(note['batch_artifact_id'])
    assert requirement in batch['text'] and '供模型整理过的版本' not in batch['text']
