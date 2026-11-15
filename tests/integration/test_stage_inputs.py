"""Stage boundaries and explicit reuse of immutable inputs across experiments."""
import asyncio
import json

import pytest

from bid_outline.config import AppConfig
from bid_outline.domain import Document, DocumentElement, SourceRef
from bid_outline.model.client import FakeModelClient
from bid_outline.storage.stages import StageArchive
from bid_outline.workflow.collaborative_runner import CollaborativeRunner as WorkflowRunner


def document():
    return Document(document_id='doc', source_hash='hash', reader_name='fixture', elements=[
        DocumentElement(element_id=str(i), kind='paragraph', order=i, text=text, section_path=[heading],
            source_ref=SourceRef(document_id='doc', element_ids=[str(i)]))
        for i, (heading, text) in enumerate([
            ('投标文件格式', '技术方案'), ('技术评审', '部署方案及完整性'), ('采购需求', '包括培训安排')])])


RESPONSES = {'N01-A': ['技术方案\n  原有内容'], 'N01-B': ['部署方案及完整性'],
             'N01-C': ['包括培训安排'], 'N02-B': ['部署方案\n  部署流程'],
             'N03': ['技术方案\n  原有内容\n  部署流程'],
             'N04': ['技术方案\n  原有内容\n  部署流程\n  培训安排'],
             **{task: ['技术方案\n  原有内容\n  部署流程\n  培训安排']
                for task in ('F01', 'F02', 'F03', 'F04')}}


async def run_at(path, stage, *, source=None, resume=False, responses=None):
    cfg = AppConfig(model='fake', directory_assistance=False, stop_after=stage,
                    context_tokens=30000, service_context_tokens=30000, max_tokens=1000)
    client = FakeModelClient(RESPONSES if responses is None else responses)
    runner = WorkflowRunner(path, cfg, client)
    try:
        result = await runner.run(None if source or resume else document(), resume=resume, stage_input=source)
    finally:
        await runner.aclose()
    return result, client


@pytest.mark.parametrize('endpoint,last_task', [('organized', 'N01-C'), ('evaluation', 'N02-B'),
    ('merged', 'N03'), ('supplemented', 'N04')])
def test_endpoint_freezes_inputs_without_running_later_tasks(tmp_path, endpoint, last_task):
    result, client = asyncio.run(run_at(tmp_path, endpoint))
    tasks = {r['_task_type'] for r in client.requests}
    assert last_task in tasks
    later = {'organized': {'N02-B', 'N03', 'N04', 'F01'}, 'evaluation': {'N03', 'N04', 'F01'},
             'merged': {'N04', 'F01'}, 'supplemented': {'F01'}}
    assert not tasks & later[endpoint]
    assert result['checkpoints'][-1]['stage'] == endpoint
    loaded = StageArchive.read_input(result['checkpoints'][-1]['path'])
    assert loaded['data']['provenance']['source_snapshot_artifact_id'] in loaded['envelopes']
    assert loaded['data']['payload']['organized']['C'][0]['text'] == '包括培训安排'


def test_new_run_imports_data_without_reading_or_replaying_extraction(tmp_path):
    async def execute():
        source = tmp_path / 'source'
        result, _ = await run_at(source, 'organized')
        checkpoint = result['checkpoints'][-1]['path']
        before = {str(p.relative_to(source)): p.read_bytes() for p in source.rglob('*') if p.is_file()}
        # The new experiment is allowed a different configuration, unlike resume.
        target = tmp_path / 'target'
        imported, client = await run_at(target, 'merged', source=checkpoint)
        assert {r['_task_type'] for r in client.requests} == {'N02-B', 'N03'}
        assert imported['stage_import_id'] and imported['organized'] == result['organized']
        assert '部署流程' in imported['draft_text']
        assert before == {str(p.relative_to(source)): p.read_bytes() for p in source.rglob('*') if p.is_file()}
        # Resume uses copied local input artifacts, not the continued existence of
        # the source run. It reuses only the target's own adopted model tasks.
        resumed, second = await run_at(target, 'supplemented', resume=True)
        assert [r['_task_type'] for r in second.requests] == ['N04']
        assert '培训安排' in resumed['draft_text']
    asyncio.run(execute())


def test_imported_issues_are_not_erased_or_promoted_to_semantic_acceptance(tmp_path):
    async def execute():
        result, _ = await run_at(tmp_path / 'source', 'organized', responses={
            **RESPONSES, 'N01-C': ['']})
        assert result['unprocessed_ranges']
        imported, _ = await run_at(tmp_path / 'target', 'evaluation', source=result['checkpoints'][-1]['path'])
        assert imported['status'] == 'incomplete'
        assert imported['unprocessed_ranges'] == result['unprocessed_ranges']
        assert imported['semantic_quality'] == 'not_evaluated'
    asyncio.run(execute())


def test_corrupt_dependency_fails_before_import_or_any_model_request(tmp_path):
    async def execute():
        result, _ = await run_at(tmp_path / 'source', 'organized')
        loaded = StageArchive.read_input(result['checkpoints'][-1]['path'])
        aid = loaded['data']['document_artifact_id']
        (tmp_path / 'source' / 'artifacts' / (aid + '.json')).write_text('{}')
        target = tmp_path / 'target'
        with pytest.raises(ValueError, match='artifact hash mismatch'):
            await run_at(target, 'merged', source=result['checkpoints'][-1]['path'])
        assert not list((target / 'artifacts').glob('*.json'))
        assert not (target / 'stages/import.json').exists()
    asyncio.run(execute())


def test_import_requires_new_run_and_forward_endpoint(tmp_path):
    async def execute():
        result, _ = await run_at(tmp_path / 'source', 'organized')
        checkpoint = result['checkpoints'][-1]['path']
        with pytest.raises(ValueError, match='endpoint must follow'):
            await run_at(tmp_path / 'target', 'organized', source=checkpoint)
        with pytest.raises(ValueError, match='new run'):
            await run_at(tmp_path / 'source', 'merged', source=checkpoint)
    asyncio.run(execute())


def test_checkpoint_is_not_overwritten_when_resuming(tmp_path):
    async def execute():
        first, _ = await run_at(tmp_path, 'organized')
        pointer = first['checkpoints'][-1]['path']
        from pathlib import Path
        before = Path(pointer).read_bytes()
        await run_at(tmp_path, 'supplemented', resume=True)
        assert Path(pointer).read_bytes() == before
    asyncio.run(execute())


def test_imported_merged_tree_keeps_node_ids_in_new_experiment(tmp_path):
    async def execute():
        first, _ = await run_at(tmp_path / 'source', 'merged')
        from bid_outline.storage import ArtifactStore
        old = ArtifactStore(tmp_path / 'source').get(first['directory_version_artifact_id'])
        second, client = await run_at(tmp_path / 'target', 'supplemented',
                                    source=first['checkpoints'][-1]['path'])
        new = ArtifactStore(tmp_path / 'target').get(second['directory_version_artifact_id'])
        assert [r['_task_type'] for r in client.requests] == ['N04']
        assert new['parent_version_id'] == first['directory_version_artifact_id']
        assert new['nodes'][:len(old['nodes'])] == old['nodes']
    asyncio.run(execute())
