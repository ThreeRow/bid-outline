"""Successful model text must separately qualify as a usable directory."""
import asyncio

from bid_outline.config import AppConfig
from bid_outline.domain import Document, DocumentElement, SourceRef
from bid_outline.model.client import FakeModelClient
from bid_outline.storage.directory_history import DirectoryHistory
from bid_outline.workflow.collaborative_runner import CollaborativeRunner as WorkflowRunner


def document():
    return Document(document_id='doc', source_hash='hash', reader_name='fixture', elements=[
        DocumentElement(element_id='a', order=0, kind='paragraph', text='总体方案',
            section_path=['投标文件格式'], source_ref=SourceRef(document_id='doc', element_ids=['a'])),
        DocumentElement(element_id='c', order=1, kind='paragraph', text='需要培训安排',
            section_path=['采购需求'], source_ref=SourceRef(document_id='doc', element_ids=['c']))])


def test_flat_a_cannot_be_used_as_a_directory_even_when_text_task_succeeded(tmp_path):
    async def run():
        client = FakeModelClient({'N01-A': ['总体方案\n实施部署\n培训安排'], 'N01-C': ['需要培训安排'],
            'R01': ['总体方案下面包含实施部署和培训安排。'], 'R02': ['无法修复']})
        runner = WorkflowRunner(tmp_path, AppConfig(model='fake', directory_assistance=False,
                                                   stop_after='organized'), client)
        try:
            result = await runner.run(document())
            assert result['organized']['A'] == ''
            assert result['status'] == 'incomplete'
            task = next(t for t in runner.repository.list_tasks() if t['task_type'] == 'N01-A')
            assert task['status'] == 'succeeded'  # Text call succeeded, directory did not.
            stage = next(t for t in result['stages'] if t['task_type'] == 'N01-A')
            decision = runner.artifacts.get(stage['directory_decision_artifact_id'])
            assert decision['status'] == 'rejected'
            assert decision['repair_attempts'] == 1
            assert not stage['directory_version_artifact_id']
            assert {r['_task_type'] for r in client.requests} == {'N01-A', 'N01-C', 'R01', 'R02'}
        finally:
            await runner.aclose()
    asyncio.run(run())


def test_two_stage_repair_uses_analysis_then_preserves_adopted_result_on_resume(tmp_path):
    async def run():
        cfg = AppConfig(model='fake', directory_assistance=False, stop_after='organized')
        client = FakeModelClient({'N01-A': ['总体方案\n实施部署\n培训安排'], 'N01-C': ['需要培训安排'],
            'R01': ['总体方案为总标题，实施部署与培训安排是其并列下级。'],
            'R02': ['总体方案\n  实施部署\n  培训安排']})
        runner = WorkflowRunner(tmp_path, cfg, client)
        try:
            result = await runner.run(document())
            assert result['organized']['A'] == '总体方案\n  实施部署\n  培训安排'
            restore = next(r for r in client.requests if r['_task_type'] == 'R02')
            assert '总体方案为总标题' in restore['messages'][-1]['content']
        finally:
            await runner.aclose()
        second = WorkflowRunner(tmp_path, cfg, FakeModelClient([]))
        try:
            repeated = await second.run(resume=True)
            assert repeated['organized'] == result['organized']
            assert not second.executor.client.requests
        finally:
            await second.aclose()
    asyncio.run(run())


def test_invalid_c_reply_keeps_existing_program_tree_and_resume_is_idempotent(tmp_path):
    async def run():
        cfg = AppConfig(model='fake', directory_assistance=False, stop_after='supplemented')
        client = FakeModelClient({'N01-A': ['总体方案\n  实施部署'], 'N01-C': ['需要培训安排'],
            'N04': ['根据您提供的资料，本章无需补充。\n无']})
        runner = WorkflowRunner(tmp_path, cfg, client)
        try:
            result = await runner.run(document())
            version = result['directory_version_artifact_id']
            assert result['draft_text'] == '总体方案\n  实施部署'
            assert version and result['status'] == 'incomplete'
            assert runner.artifacts.get(version)['text'] == result['draft_text']
            assert len(result['directory_versions']) == 1  # Failed C does not mint a replacement tree.
            before = runner.repository.connection.execute('SELECT count(*) FROM directory_updates').fetchone()[0]
        finally:
            await runner.aclose()
        second = WorkflowRunner(tmp_path, cfg, FakeModelClient([]))
        try:
            repeated = await second.run(resume=True)
            assert not second.executor.client.requests
            assert repeated['directory_version_artifact_id'] == version
            assert before == second.repository.connection.execute('SELECT count(*) FROM directory_updates').fetchone()[0]
            assert DirectoryHistory(second.repository, second.artifacts).head('main') == version
        finally:
            await second.aclose()
    asyncio.run(run())
