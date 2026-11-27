"""Exercise the standalone CLI, model audit, and directory adoption together."""
import asyncio
import json
from pathlib import Path

import httpx
import pytest

from bid_outline.cli import main
from bid_outline.config import AppConfig
from bid_outline.model.executor import ModelExecutor
from bid_outline.model.text_tasks import TASKS as EXISTING_TASKS
from bid_outline.model.train_client import TrainModelClient
from bid_outline.storage import ArtifactStore, RunRepository
from bid_outline.storage.stages import StageArchive
from bid_outline.workflow.ab_directory.prompts import TASKS, messages
from bid_outline.workflow.ab_directory.structure import check_fidelity, observe_draft, parse_reply


def organized(directory, *, a=(), b=(), c=(), issues=(), stage='organized'):
    store = ArtifactStore(directory)
    document = store.put('document', {})
    selection = store.put('selection', {}, parents=[document])
    (directory / 'manifest.json').write_text('{"status":"completed"}', encoding='utf-8')
    payload = {'state': {'organized': {
        'A': [{'text': text} for text in a],
        'B': [{'text': text} for text in b],
        'C': [{'text': text} for text in c],
    }}, 'issues': [], 'unprocessed': list(issues)}
    return StageArchive(directory, store).save(stage, payload, document_id=document,
                                             selection_id=selection, provenance={})['path']


def run_cli(tmp_path, replies, *, a=(), b=(), c=(), issues=(), config=None):
    source = organized(tmp_path / 'source', a=a, b=b, c=c, issues=issues)
    responses = tmp_path / 'responses.json'
    responses.write_text(json.dumps(replies, ensure_ascii=False), encoding='utf-8')
    target = tmp_path / 'ab'
    args = ['ab-directory', '--stage-input', source, '--run', str(target),
            '--fake-responses', str(responses)]
    if config:
        settings = tmp_path / 'config.json'
        settings.write_text(json.dumps(config), encoding='utf-8')
        args += ['--config', str(settings)]
    assert main(args) in {0, 2}
    out = target / 'stages' / 'ab_directory'
    return json.loads((out / 'result.json').read_text()), out, target


def request_text(directory, attempt):
    return (directory / 'calls' / attempt['call_ids'][-1] / 'input.md').read_text()


def test_shallow_outline_and_source_annotations(tmp_path):
    draft = '### 技术标目录草案\n\n**第一章 实施方案**\n*（用于交付核对）*\n\n**第二章 售后服务**'
    result, out, target = run_cli(tmp_path, [draft, '第一章 实施方案\n第二章 售后服务'],
                                  a=['# 实施方案\n# 售后服务'], c=['C 资料单独保留'])
    assert result['selected_source'] == 'indent'
    assert [x['step'] for x in result['attempts']] == ['generate_free', 'format_indent']
    nodes = json.loads((out / 'tree.json').read_text())['nodes']
    assert [(node['parent_id'], node['order']) for node in nodes] == [(None, 1), (None, 2)]
    initial = request_text(target, result['attempts'][0])
    assert '【A 整理结果】\n实施方案\n售后服务' in initial
    assert 'B 评审内容整理结果' not in initial and 'C 资料单独保留' not in initial
    assert '固定表单在目录中只占一个叶节点' in initial
    assert request_text(target, result['attempts'][1]).endswith('【待处理初稿全文】\n' + draft)
    assert (target / 'calls.md').exists()


@pytest.mark.parametrize('recovered', [True, False])
def test_flattening_triggers_recovery_and_a1(tmp_path, recovered):
    draft = '1 实施方案\n1.1 部署\n1.1.1 联调'
    repair = '# 实施方案\n## 部署\n### 联调' if recovered else '无法确定层级'
    replies = {'AB-GENERATE': [draft, '一、实施方案\n## 部署\n### 联调'],
               'AB-FORMAT': ['实施方案\n部署\n联调', repair],
               'AB-ANALYZE': ['评分对象为交付部署，须安排联调。']}
    result, out, target = run_cli(tmp_path, replies, b=['实施方案评审部署和联调'])
    assert result['selected_source'] == ('markdown_recovery' if recovered else 'A1')
    assert result['candidates'][0]['draft_check']['diagnostics'][0]['code'] == 'draft_parent_changed'
    assert request_text(target, result['attempts'][1]).endswith(draft)
    assert request_text(target, result['attempts'][2]).endswith(draft)
    assert (out / 'directory.txt').read_text().splitlines()[2] == '    联调'
    if not recovered:
        analysis = request_text(target, result['attempts'][3])
        request = request_text(target, result['attempts'][4])
        assert '- 评审对象。' in analysis and '- 对应关系。' not in analysis
        assert '【A 整理结果】' not in request
        assert request.endswith('【编排前分析】\n评分对象为交付部署，须安排联调。')
        assert '固定表单在目录中只占一个叶节点' in request
        assert result['candidates'][-1]['diagnostics'][0]['code'] == 'recognized_unmarked_root'


@pytest.mark.parametrize(('free', 'expected'), [('', 'empty_reply'), ('无', 'no_content'),
    ({'content': '实施', 'finish_reason': 'length'}, 'truncated'),
    ('以下是材料理解。\n\n无', 'received')])
def test_failed_free_reply_is_preserved_before_a1(tmp_path, free, expected):
    result, _, target = run_cli(tmp_path, [free, '无'], b=['评估交付方案'], c=['需要交付部署记录'])
    first, second = result['attempts']
    assert first['status'] == expected and second['step'] == 'a1_analyze'
    assert result['selected_source'] is None
    assert 'c_draft' not in result
    raw = free['content'] if isinstance(free, dict) else free
    assert (target / 'calls' / first['call_ids'][0] / 'output.txt').read_text() == raw


def test_empty_basis_and_unprocessed_source_are_reported_without_calls(tmp_path):
    result, out, target = run_cli(tmp_path, [], a=['# 附件6：技术需求偏离表'],
        b=['| 技术要求响应情况1 | 18.00 | 是 | 对招标文件中的要求逐项响应 |'],
        issues=[{'task_type': 'N01-A', 'error': '上游未完成'}])
    assert result['status'] == 'source_gap'
    assert result['c_draft']['status'] == 'no_c_material'
    assert not result['has_substantive_basis'] and result['source_gap']
    assert not result['attempts'] and not (out / 'tree.json').exists()
    assert '无模型调用' in (target / 'calls.md').read_text()


@pytest.mark.parametrize('has_ab_gap', [False, True])
def test_missing_ab_backbone_drafts_from_c_only(tmp_path, has_ab_gap):
    a = ['# 附件6：技术需求偏离表'] if has_ab_gap else []
    b = ['| 技术要求响应情况1 | 18.00 | 是 | 对招标文件中的要求逐项响应 |'] if has_ab_gap else []
    issues = [{'task_type': 'N01-A', 'error': '上游未完成'}] if has_ab_gap else []
    c = ['来源：技术需求。应完成设备部署和验收。', '来源：交付要求。提交验收报告。']
    result, out, target = run_cli(tmp_path, {'C-DRAFT': ['# 设备实施与验收\n## 设备部署\n## 验收报告']},
                                  a=a, b=b, c=c, issues=issues)
    assert not result['has_substantive_basis'] and result['source_gap'] is has_ab_gap
    assert result['selected_source'] == 'C'
    assert result['c_draft']['status'] == 'adopted'
    assert result['c_draft']['trigger'] == ('source_gap' if has_ab_gap else 'no_substantive_basis')
    assert [x['task_type'] for x in result['attempts']] == ['C-DRAFT']
    request = request_text(target, result['attempts'][0])
    assert request.endswith('【C 技术需求整理结果】\n' + '\n\n'.join(c))
    assert '附件6' not in request and '技术要求响应情况1' not in request
    assert (out / 'directory.txt').read_text() == '设备实施与验收\n  设备部署\n  验收报告\n'
    assert json.loads((out / 'input.json').read_text())['upstream_unprocessed'] == issues


@pytest.mark.parametrize(('reply', 'status'), [
    ('无', 'no_content'), ('## 没有一级标题', 'invalid'),
    ('# 技术部分\n## 技术需求响应表', 'no_substantive_basis'),
])
def test_unusable_c_reply_is_audited_without_publishing_a_tree(tmp_path, reply, status):
    result, out, target = run_cli(tmp_path, [reply], c=['应完成设备部署和验收'])
    assert result['status'] == 'c_draft_unadopted' and result['c_draft']['status'] == status
    assert result['selected_source'] is None and not (out / 'tree.json').exists()
    call = result['attempts'][0]['call_ids'][0]
    assert (target / 'calls' / call / 'output.txt').read_text() == reply


def test_full_request_budget_and_provider_failure_have_distinct_reasons(tmp_path):
    result, _, _ = run_cli(tmp_path / 'small', [], b=['实施方案' * 500],
                           config={'context_tokens': 2000, 'max_tokens': 800, 'safety_tokens': 200})
    assert result['attempts'][0]['status'] == 'over_budget'
    assert result['attempts'][0]['call_ids'] == []
    result, _, _ = run_cli(tmp_path / 'large', [], a=['# 服务方案'])
    assert result['attempts'][0]['status'] == 'call_failed'
    assert result['attempts'][0]['call_ids']


def test_marked_roots_and_plain_omissions_are_not_silently_changed():
    as_nested = parse_reply('甲\n  乙', 'indent')
    detail = check_fidelity(observe_draft('# 甲\n# 乙'), as_nested)
    assert detail['diagnostics'][0]['code'] == 'draft_parent_changed'
    omitted = check_fidelity(observe_draft('甲\n  实施\n乙'), parse_reply('甲\n乙', 'indent'))
    assert omitted['diagnostics'][0]['code'] == 'draft_heading_omitted'
    assert parse_reply('方案概述\n## 子项', 'markdown', mixed_roots=True).status == 'invalid'


def test_local_task_uses_train_batch_and_archives_actual_query(tmp_path):
    async def exercise():
        cfg = AppConfig(provider='train', base_url='http://fake', model='fake', train_batch_size=2)
        client = TrainModelClient(cfg)
        await client.http.aclose()
        queries = []

        def server(request):
            if request.url.path.endswith('chat_train'):
                queries.extend(json.loads(request.content)['query_list'])
                return httpx.Response(200, json={'status': 1, 'responseId': 'job'})
            return httpx.Response(200, json={'status': 1, 'msg': '完成', 'data': [
                {'id': query['id'], 'is_success': True, 'answer': '部署方案'} for query in queries]})

        client.http = httpx.AsyncClient(transport=httpx.MockTransport(server))
        repository = RunRepository(tmp_path)
        executor = ModelExecutor(cfg, client, repository, ArtifactStore(tmp_path), text_tasks=TASKS)
        request = {'materials': {'b_organized': '评估部署方案'}, 'output': 'free'}
        try:
            assert 'AB-GENERATE' not in EXISTING_TASKS
            await asyncio.gather(*(executor.execute('AB-GENERATE', request, task_id=str(i)) for i in range(2)))
            assert len(queries) == 2
            expected = messages('AB-GENERATE', request, provider='train')[0]['content']
            for row in repository.list_attempts():
                call = Path(tmp_path, 'calls', row['call_id'])
                assert row['output_protocol'] == 'text-v1'
                assert (call / 'train.batch.json').exists()
                assert (call / 'input.md').read_text() == expected
            assert all(query['query'] == expected for query in queries)
        finally:
            await executor.aclose()
            repository.close()

    asyncio.run(exercise())
