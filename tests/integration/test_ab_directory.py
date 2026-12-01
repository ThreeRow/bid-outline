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
from bid_outline.storage import ArtifactStore, RunRepository, VersionConflict
from bid_outline.storage.directory_history import DirectoryHistory
from bid_outline.storage.stages import StageArchive
from bid_outline.workflow.ab_directory.prompts import TASKS, messages
from bid_outline.workflow.ab_directory.structure import check_fidelity, observe_draft, parse_reply
from bid_outline.workflow.ab_directory.versions import DirectoryVersions


def organized(directory, *, a=(), b=(), c=(), issues=(), stage='organized', original_a=(), original_b=(),
              original_c=()):
    store = ArtifactStore(directory)
    elements = [
        {'element_id': f'e{i}', 'kind': 'table' if text.startswith('|') else 'paragraph',
         'order': i, 'text': text, 'section_path': ['投标文件格式', '技术标部分'],
         'source_ref': {'document_id': 'doc', 'element_ids': [f'e{i}']}}
        for i, text in enumerate([*original_a, *original_b, *original_c])
    ]
    document = store.put('document', {'document_id': 'doc', 'source_hash': 'fixture',
                                     'reader_name': 'fixture', 'elements': elements})
    ranges = [{'category': 'A', 'range_id': 'a1', 'element_ids': [e['element_id'] for e in elements[:len(original_a)]]}]
    if original_b:
        ranges.append({'category': 'B', 'range_id': 'b1',
                       'element_ids': [e['element_id'] for e in elements[len(original_a):len(original_a) + len(original_b)]]})
    if original_c:
        ranges.append({'category': 'C', 'range_id': 'c1',
                       'element_ids': [e['element_id'] for e in elements[len(original_a) + len(original_b):]]})
    selection = store.put('selection', {'ranges': ranges}, parents=[document])
    (directory / 'manifest.json').write_text('{"status":"completed"}', encoding='utf-8')
    payload = {'state': {'organized': {
        'A': [{'text': text} for text in a],
        'B': [{'text': text} for text in b],
        'C': [{'text': text} for text in c],
    }}, 'issues': [], 'unprocessed': list(issues)}
    return StageArchive(directory, store).save(stage, payload, document_id=document,
                                             selection_id=selection, provenance={})['path']


def run_cli(tmp_path, replies, *, a=(), b=(), c=(), issues=(), config=None, original_a=()):
    source = organized(tmp_path / 'source', a=a, b=b, c=c, issues=issues, original_a=original_a)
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


@pytest.mark.parametrize('draft_from_c', [False, True])
def test_fixed_form_restoration_uses_original_position_and_keeps_technical_nodes(tmp_path, draft_from_c):
    title = '技术条款总体响应表'
    original_a = ['C1、' + title, title, '| 技术要求 | 投标响应 | 偏离 |',
                  '投标人必须提供本表。', 'C2、设备部署方案']
    raw = f'# {title}\n## 技术偏离说明（如有）\n## 现场联调工作\n# 设备部署方案'
    result, out, target = run_cli(
        tmp_path, [raw] if draft_from_c else [raw, title + '\n  技术偏离说明（如有）\n  现场联调工作\n设备部署方案'],
        a=[] if draft_from_c else ['编制时按本项目要求响应。\n\n**' + title + '**\n\n设备部署方案'],
        c=['须开展设备部署与联调'] if draft_from_c else [], original_a=original_a,
    )
    assert result['selected_source'] == ('C' if draft_from_c else 'indent')
    bank = json.loads((out / 'fixed_forms.json').read_text())
    fixed, = bank['forms']
    assert fixed['title'] == title and fixed['original_heading'] == 'C1、' + title
    if not draft_from_c:
        omitted, = bank['input_omissions']
        assert omitted['text'] == '**' + title + '**'
        actual = request_text(target, result['attempts'][0])
        assert title not in actual and '编制时按本项目要求响应。' in actual
        assert title in request_text(target, result['attempts'][1])
    version = json.loads((out / 'tree.json').read_text())
    before = ArtifactStore(target).get(version['parent_version_id'])
    before_by_title = {node['title']: node for node in before['nodes']}
    restored, = [node for node in version['nodes'] if node.get('fixed_form_id')]
    assert restored['title'] == title and restored['independent_form'] is True
    installed, = [node for node in version['nodes'] if node['title'] == '现场联调工作']
    assert installed['node_id'] == before_by_title['现场联调工作']['node_id']
    assert installed['parent_id'] is None
    assert all(node['parent_id'] != restored['node_id'] for node in version['nodes'])
    assert not any('技术偏离说明' in node['title'] for node in version['nodes'])
    assert (out / 'directory.txt').read_text().index(title) < (out / 'directory.txt').read_text().index('设备部署方案')


def test_unconfirmed_fixed_form_position_is_pending_and_optional_template_stays_visible(tmp_path):
    title = '技术需求偏离表'
    optional = ['C1、' + title, '| 技术要求 | 投标响应 | 偏离 |', '如有偏离时须提供此表。', 'C2、实施方案']
    required = [*optional[:2], '投标人必须提供本表。', optional[-1]]
    for mode, original_a in [('optional', optional), ('required', required)]:
        result, out, _ = run_cli(tmp_path / mode, ['# 交付计划', '交付计划'],
                                 a=[title + '\n交付计划'], original_a=original_a)
        registry = json.loads((out / 'fixed_forms.json').read_text())
        assert bool(registry['forms']) == (mode == 'required')
        assert (out / 'directory.txt').read_text() == '交付计划\n'
        if mode == 'required':
            assert result['fixed_forms']['restoration']['pending']
        else:
            assert not registry['input_omissions']


def test_missing_fixed_form_is_inserted_before_original_peer(tmp_path):
    title = '技术需求偏离表'
    original = ['C1、' + title, '| 技术要求 | 投标响应 | 偏离 |',
                '投标人必须提供本表。', 'C2、实施方案']
    result, out, _ = run_cli(tmp_path, ['# 实施方案', '实施方案'],
                             a=[title + '\n实施方案'], original_a=original)
    assert result['fixed_forms']['restoration']['actions'][0]['action'] == 'restore_empty_leaf'
    assert (out / 'directory.txt').read_text() == title + '\n实施方案\n'


def test_scope_lifts_technical_children_and_audits_out_of_scope_nodes(tmp_path):
    draft = ('# 商务响应与合规性说明\n## 交付与支付条件响应\n### 7.3.1 交货与验收安排\n'
             '### 付款方式\n## 报价唯一性与限价符合性\n## 履约保证金\n'
             '# 设备实施方案\n## 验收报告编制')
    result, out, target = run_cli(tmp_path, [draft], c=['安装、调试后提交验收报告'])
    assert result['selected_source'] == 'C'
    assert (out / 'directory.txt').read_text() == '7.3.1 交货与验收安排\n设备实施方案\n  验收报告编制\n'
    assert (out / 'directory_numbered.txt').read_text() == '1 交货与验收安排\n2 设备实施方案\n  2.1 验收报告编制\n'
    assert (out / 'directory_for_c.md').read_text() == '# 交货与验收安排\n# 设备实施方案\n## 验收报告编制\n'
    scope = json.loads((out / 'scope.json').read_text())
    before = ArtifactStore(target).get(scope['input_version'])
    after = ArtifactStore(target).get(scope['output_version'])
    lifted = next(n for n in before['nodes'] if n['title'] == '7.3.1 交货与验收安排')
    assert lifted['node_id'] == after['nodes'][0]['node_id']
    assert lifted['ab_title'] == after['nodes'][0]['ab_title']
    review = (out / 'scope_review.txt').read_text()
    assert '付款方式【非范围】' in review and '交付与支付条件响应【提升子项】' in review


def test_title_views_keep_confirmed_annex_scope_and_title_conditions(tmp_path):
    title = '第四章 技术方案'
    raw = ('# ' + title + '\n## 1.1 3.5 GHz 设备配置\n'
           '# C7、增值服务承诺\n# C8、其他\n# X7、设备接口\n'
           '# 运维安排（格式见附件12）\n# 培训计划（仅适用采购包1）')
    original = ['附件11：技术方案', '附件12：运维安排', 'C7、增值服务承诺', 'C8、其他']
    reply = '\n'.join('  ' + line[3:] if line.startswith('## ') else line[2:] for line in raw.splitlines())
    _, out, _ = run_cli(tmp_path, [raw, reply], a=['技术方案'], original_a=original)
    tree = json.loads((out / 'tree.json').read_text())
    data = {node['title']: node['ab_title'] for node in tree['nodes']}
    assert data[title]['match_title'] == '技术方案'
    assert data[title]['formal_attachment'] == '11'
    assert data['C7、增值服务承诺']['original_list_marker']['marker'] == 'C7'
    assert data['X7、设备接口']['unresolved_sequence'] == 'X7'
    assert data['运维安排（格式见附件12）']['attachment_reference'] == '12'
    view = (out / 'directory_numbered.txt').read_text()
    assert view.startswith('1 附件11：技术方案\n  1.1 3.5 GHz 设备配置\n2 增值服务承诺\n')
    assert '第四章' not in view and '格式见附件12' not in view
    assert '仅适用采购包1' in view
    assert (out / 'directory_for_c.md').read_text().startswith('# 附件11：技术方案\n## 3.5 GHz 设备配置')



def test_original_evidence_and_versioned_edits(tmp_path):
    source = tmp_path / 'source'
    artifacts = ArtifactStore(source)
    text = '仅采购包一适用，要求如下：'
    refs = {k: {'document_id': 'doc', 'element_ids': [k]} for k in ('lead', 'table')}
    elements = [
        {'element_id': 'lead', 'kind': 'paragraph', 'order': 1, 'text': text,
         'section_path': ['技术要求'], 'source_ref': refs['lead']},
        {'element_id': 'table', 'kind': 'table', 'order': 2, 'text': '安装与交付',
         'section_path': ['技术要求'], 'source_ref': {**refs['table'], 'table_id': 'T1'},
         'metadata': {'table_rows': [
             {'text': '项目 | 要求', 'row': 0, 'header': True, 'cell_ids': ['H1', 'H2']},
             {'text': '设备 | 须安装', 'row': 1, 'cell_ids': ['C1', 'C2']},
             {'text': '交付 | 提供记录', 'row': 2, 'cell_ids': ['C3', 'C4']},
         ]}},
    ]
    doc = artifacts.put('document', {'document_id': 'doc', 'source_hash': 'x',
                                    'reader_name': 'fixture', 'elements': elements})
    ranges = [{'category': 'C', 'range_id': 'r1', 'element_ids': ['lead', 'table']}]
    selection = artifacts.put('selected_ranges', {'ranges': ranges}, parents=[doc])
    chunk = artifacts.put('located_chunk', {
        'owned_refs': [{**refs['table'], 'table_id': 'T1', 'cell_ids': ['C1', 'C2']}],
        'context_refs': [refs['lead']],
    }, parents=[selection])
    c_text = '设备须安装'
    organized_c = artifacts.put('model_result', {'text': c_text}, parents=[chunk])
    payload = {'state': {'organized': {'C': [{'text': c_text, 'artifact_id': organized_c}]}},
               'located_ranges': ranges}
    checkpoint = StageArchive(source, artifacts).save(
        'organized', payload, document_id=doc, selection_id=selection, provenance={}, parents=[organized_c])
    (source / 'manifest.json').write_text('{"status":"completed"}', encoding='utf-8')
    fixture = tmp_path / 'responses.json'
    fixture.write_text(json.dumps(['# 项目实施总览\n## 设备安装\n# 售后服务']), encoding='utf-8')
    run = tmp_path / 'run'
    assert main(['ab-directory', '--stage-input', checkpoint['path'], '--run', str(run),
                 '--fake-responses', str(fixture)]) == 0
    stage = run / 'stages' / 'ab_directory'
    result = json.loads((stage / 'result.json').read_text())
    evidence = json.loads((stage / 'evidence.json').read_text())
    category = evidence['categories']['C']
    first = next(row for row in category['records'] if row['source'].get('row') == 1)
    assert first['text'] == '设备 | 须安装'
    assert first['context'] == [text, '项目 | 要求']
    assert first['context_sources'][0]['element_ids'] == ['lead']
    assert category['materials'][0]['overlapping_evidence_ids'] == [first['evidence_id']]
    assert category['materials'][0]['chunks'][0]['context_refs'] == [refs['lead']]

    repository = RunRepository(run)
    try:
        store = ArtifactStore(run)
        versions = DirectoryVersions(DirectoryHistory(repository, store), result['evidence_artifact_id'])
        original = versions.read(versions.head())
        wrapper, child, service = [node['node_id'] for node in original['nodes']]
        request = {'expected_parent': result['version_artifact_id'], 'reason': '外层仅作展示',
                   'evidence_ids': [first['evidence_id']], 'edits': [{'node_id': wrapper, 'action': 'lift'}]}
        receipt = versions.edit('scope', **request)
        assert versions.edit('scope', **request) == receipt
        assert versions.head() == receipt['output_version']
        assert [node['node_id'] for node in versions.read(versions.head())['nodes']] == [child, service]
        changes = {row['node_id']: row for row in receipt['changes']}
        assert changes[child]['before']['position'] == [1, 1]
        assert changes[child]['after']['position'] == [1]
        assert changes[wrapper]['after'] is None
        assert store.get(receipt['plan_artifact_id'])['evidence_ids'] == [first['evidence_id']]
        projection, = (run / 'stages' / 'directory_updates').glob('*/*/edit_result.json')
        assert json.loads(projection.read_text()) == receipt
        assert versions.read(request['expected_parent']) == original
        with pytest.raises(VersionConflict):
            versions.edit('another', **request)
        with pytest.raises(ValueError, match='unknown source evidence'):
            versions.edit('another', **{**request, 'evidence_ids': ['invalid']})
    finally:
        repository.close()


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
