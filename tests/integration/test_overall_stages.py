import asyncio

import pytest

from bid_outline.config import AppConfig
from bid_outline.domain import Document, DocumentElement, SourceRef
from bid_outline.model.client import FakeModelClient
from bid_outline.storage import ArtifactStore
from bid_outline.workflow.overall_runner import OverallRunner, scope_actions


def document():
    return Document(document_id='doc', source_hash='hash', reader_name='fixture', elements=[
        DocumentElement(element_id=str(i), kind='paragraph', order=i, text=text, section_path=[section],
            source_ref=SourceRef(document_id='doc', element_ids=[str(i)]))
        for i, (section, text) in enumerate([
            ('投标文件格式', '商务技术部分、资格证明、报价表'),
            ('技术评审', '实施方案包括部署和联调，按完整性评价。'),
            ('采购需求', '必须提供培训安排，响应时间不超过2小时。')])])


RESPONSES = {
    'N01-A': ['商务技术部分\n  总体方案\n资格证明\n  营业执照\n报价表\n  分项报价'],
    'N01-B': ['实施方案包括部署和联调，按完整性评价。'],
    'N01-C': ['必须提供培训安排，响应时间不超过2小时。'],
    'G01': ['实施方案'],
    'G02': ['商务技术部分\n  总体方案\n  实施方案\n资格证明\n  营业执照\n报价表\n  分项报价'],
    'G03': ['1：改名：技术部分\n2：剔除\n3：剔除'],
    'G04-B': ['实施方案：部署、联调分别展开；完整性评价实施方案。'],
    'G04-C': ['培训安排必须提供；响应时间不超过2小时，适用于本项目。'],
}


async def execute(path, stop='technical', *, replies=None, resume=False, stage_input=None):
    config = AppConfig(model='fake', directory_assistance=False, stop_after=stop,
        context_tokens=40000, service_context_tokens=40000, max_tokens=1000)
    client = FakeModelClient(RESPONSES if replies is None else replies)
    runner = OverallRunner(path, config, client)
    try:
        result = await runner.run(None if resume or stage_input else document(), resume=resume, stage_input=stage_input)
        return result, client
    finally:
        await runner.aclose()


def test_scope_is_applied_atomically_and_rename_preserves_node_identity(tmp_path):
    result, client = asyncio.run(execute(tmp_path))
    assert result['status'] == 'completed'
    assert result['draft_text'] == '技术部分\n  总体方案\n  实施方案'
    source = ArtifactStore(tmp_path)
    state = result['state']
    old = source.get(state['framework']['directory_version_artifact_id'])
    new = source.get(state['technical']['directory_version_artifact_id'])
    assert old['nodes'][0]['node_id'] == new['nodes'][0]['node_id']
    assert len(state['scope_actions']) == 3
    material = next(q for q in client.requests if q['_task_type'] == 'G03')['messages'][-1]['content']
    assert all(x in material for x in ('总体方案', '营业执照', '分项报价', '原有格式编制依据'))
    assert not {'N02-B', 'N03', 'N04', 'F01'} & {q['_task_type'] for q in client.requests}
    assert [x['stage'] for x in result['checkpoints']] == ['candidates', 'organized', 'framework', 'technical']


@pytest.mark.parametrize('text', ['1：保留\n2：剔除', '1：保留\n1：剔除\n3：保留', '1：改名\n2：保留\n3：保留',
                                 '1：保留\n2：剔除\n4：保留'])
def test_invalid_scope_cannot_partially_mutate_framework(tmp_path, text):
    result, _ = asyncio.run(execute(tmp_path, replies={**RESPONSES, 'G03': [text]}))
    assert result['status'] == 'incomplete'
    assert result['state']['technical'] is None
    assert result['directory_version_artifact_id'] == result['state']['framework']['directory_version_artifact_id']


def test_framework_resume_and_import_do_not_repeat_models_or_reassign_existing_identity(tmp_path):
    async def run():
        first, _ = await execute(tmp_path / 'source', 'framework')
        second, client = await execute(tmp_path / 'source', 'technical', resume=True)
        assert [q['_task_type'] for q in client.requests] == ['G03']
        imported, new_client = await execute(tmp_path / 'target', 'technical', stage_input=first['checkpoints'][-1]['path'])
        assert [q['_task_type'] for q in new_client.requests] == ['G03']
        old_nodes = ArtifactStore(tmp_path / 'source').get(second['directory_version_artifact_id'])['nodes']
        new_nodes = ArtifactStore(tmp_path / 'target').get(imported['directory_version_artifact_id'])['nodes']
        assert old_nodes == new_nodes
    asyncio.run(run())


def test_action_parser_cannot_accept_unprovided_ids():
    with pytest.raises(ValueError):
        scope_actions('NODE01：保留', 1)


def test_detailed_analyses_remain_separate_and_keep_actual_source_material(tmp_path):
    result, client = asyncio.run(execute(tmp_path, 'analyzed'))
    assert result['status'] == 'completed'
    analyses = result['state']['analyses']
    assert '完整性评价实施方案' in analyses['B'][0]['text']
    assert '不超过2小时' in analyses['C'][0]['text']
    calls = {r['_task_type']: r['messages'][-1]['content'] for r in client.requests}
    assert '部署和联调' in calls['G04-B'] and '完整性评价' in calls['G04-B']
    assert '必须提供培训安排，响应时间不超过2小时' in calls['G04-C']
    assert '营业执照' not in calls['G04-B'] and '分项报价' not in calls['G04-C']
    assert (tmp_path / 'stages/analyzed/B.md').is_file()
    assert (tmp_path / 'stages/analyzed/C.json').is_file()
    assert result['directory_version_artifact_id'] == result['state']['technical']['directory_version_artifact_id']


def test_analysis_failure_retains_source_and_import_continues_without_redoing_framework(tmp_path):
    async def run():
        first, _ = await execute(tmp_path / 'source', 'technical')
        result, client = await execute(tmp_path / 'target', 'analyzed',
            stage_input=first['checkpoints'][-1]['path'], replies={**RESPONSES, 'G04-C': ['无']})
        assert {q['_task_type'] for q in client.requests} == {'G04-B', 'G04-C'}
        assert result['status'] == 'incomplete'
        failed = result['state']['analyses']['C'][0]
        assert failed['processing_failed'] and '不超过2小时' in failed['text']
        assert not result['state']['analyses']['B'][0].get('processing_failed')
    asyncio.run(run())
