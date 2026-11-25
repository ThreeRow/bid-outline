import asyncio

import pytest

from bid_outline.config import AppConfig
from bid_outline.domain import Document, DocumentElement, SourceRef
from bid_outline.model.client import FakeModelClient
from bid_outline.storage import ArtifactStore
from bid_outline.workflow.overall_runner import OverallRunner, scope_actions
from bid_outline.workflow.adaptive_text import AdaptiveText
from bid_outline.storage.directory_history import DirectoryHistory
from bid_outline.model.client import ModelResponse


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
    'G03': ['1：改名：技术部分'],
    'G04-B': ['实施方案：部署、联调分别展开；完整性评价实施方案。'],
    'G04-C': ['培训安排必须提供；响应时间不超过2小时，适用于本项目。'],
    'G06-B': ['技术部分\n  总体方案\n  实施方案\n    部署\n    联调'],
    'G07-C': ['技术部分\n  总体方案\n  实施方案\n    部署\n    联调\n  培训安排'],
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


def test_c_only_starts_directory_then_next_analysis_supplements_it(tmp_path, monkeypatch):
    original = document()
    original.elements = original.elements[2:]
    monkeypatch.setitem(execute.__globals__, 'document', lambda: original)
    original_analyze = OverallRunner.analyze

    async def analyze_twice(self):
        await original_analyze(self)
        item = self.state['analyses']['C'][0]
        self.state['analyses']['C'].append(self.adaptive.save('另须提供巡检安排。', [item['artifact_id']]))

    monkeypatch.setattr(OverallRunner, 'analyze', analyze_twice)
    replies = {**RESPONSES, 'G07-C-INIT': ['培训方案'], 'G07-C': ['培训方案\n  培训安排\n巡检安排']}
    result, fake = asyncio.run(execute(tmp_path, 'draft', replies=replies))
    calls = [r for r in fake.requests if r['_task_type'].startswith('G07-C')]
    assert [r['_task_type'] for r in calls] == ['G07-C-INIT', 'G07-C']
    assert '完整当前目录：' not in calls[0]['messages'][-1]['content']
    assert '完整当前目录：\n# 培训方案' in calls[1]['messages'][-1]['content']
    assert result['stage4_completed'] and '巡检安排' in result['draft_text']
    assert result['state']['c_generation_route']['route'] == 'c_only'


@pytest.mark.parametrize('second', ['条款可用', '无'])
def test_scored_b_none_is_checked_once_and_raw_marker_is_audited(tmp_path, monkeypatch, second):
    original = document()
    original.elements[1].text = '| 评分项 | 评分内容 | 分值 |\n| 项目团队 | 证书每本得3分，最高得9分。 | 9 |'
    monkeypatch.setitem(execute.__globals__, 'document', lambda: original)
    body = '项目团队证书每本得3分，最高得9分。' if second == '条款可用' else '无'
    raw = f'检查技术评审依据。\n【回复】\n{body}'
    result, client = asyncio.run(execute(tmp_path, 'organized', replies={**RESPONSES, 'N01-B': ['无', raw]}))
    requests = [request for request in client.requests if request['_task_type'] == 'N01-B']
    assert len(requests) == 2 and '请逐项复核' in requests[-1]['messages'][-1]['content']
    output = sorted((tmp_path / 'calls/01_organization').glob('*N01-B*/output.txt'))[-1]
    assert output.read_text().strip() == raw
    items = result['state']['organized']['B']
    if body == '无':
        assert not items and any(row['task_type'] == 'N01-B' for row in result['unprocessed_ranges'])
    else:
        assert [item['text'] for item in items] == [body]


def test_flat_candidate_recovers_only_source_bound_proof_when_repair_changes_titles(tmp_path, monkeypatch):
    original = document()
    original.elements[1].text = '实施方案：须提供原厂支持承诺函。'
    monkeypatch.setitem(execute.__globals__, 'document', lambda: original)
    replies = {**RESPONSES, 'N01-B': [original.elements[1].text],
               'G06-B': ['总体方案\n实施方案\n原厂支持承诺函\n归属不明材料'],
               'R02-B-MD': ['# 总体方案\n# 实施方案\n## 原厂支持承诺函']}
    result, client = asyncio.run(execute(tmp_path, 'expanded', replies=replies))
    assert '实施方案\n    原厂支持承诺函' in result['draft_text']
    assert '归属不明材料' not in result['draft_text']
    assert any(entry.get('titles') == ['归属不明材料'] for entry in result['issues'])
    assert result['state']['material_consumption'][-1]['status'] == 'partial'
    repair = next(r for r in client.requests if r['_task_type'] == 'R02-B-MD')
    query = repair['messages'][-1]['content']
    assert '生成前的原目录：\n# 技术部分\n## 总体方案\n## 实施方案' in query
    assert '需要修复的展开目录：\n总体方案\n实施方案\n原厂支持承诺函\n归属不明材料' in query
    assert not {'R01', 'R02'} & {r['_task_type'] for r in client.requests}


@pytest.mark.parametrize('a_answer', ['无', '报价表'])
def test_missing_or_scoped_out_ab_directory_uses_labeled_c_fallback(tmp_path, monkeypatch, a_answer):
    from bid_outline.export.markdown import export_result

    original = document()
    original.elements = [original.elements[0], original.elements[2]]
    monkeypatch.setitem(execute.__globals__, 'document', lambda: original)
    result, fake = asyncio.run(execute(tmp_path, 'directory', replies={**RESPONSES, 'N01-A': [a_answer],
        'G07-C-INIT': ['培训方案']}))
    calls = [r for r in fake.requests if r['_task_type'].startswith('G07-C')]
    assert [r['_task_type'] for r in calls] == ['G07-C-INIT']
    assert '完整当前目录：' not in calls[0]['messages'][-1]['content']
    assert '培训方案' in result['draft_text']
    assert not result['stage4_completed']
    assert result['state']['c_generation_route'] == {'route': 'c_fallback', 'reasons': ['已有 A/B 依据但未形成可用目录']}
    export_result(result, tmp_path / 'output')
    exported = (tmp_path / 'output/backbone.md').read_text()
    assert '已有 A/B 依据但未形成可用目录' in exported and '培训方案' in exported


@pytest.mark.parametrize('kind', ['invalid_section_path', 'missing_reader_validation', 'reader_status_mismatch', None])
def test_reader_uncertainty_uses_labeled_c_fallback(tmp_path, monkeypatch, kind):
    original = document()
    original.elements = original.elements[2:]
    if kind:
        original.diagnostics = [{'kind': kind}]
    else:
        original.metadata['reader_status'] = 'incomplete'
    monkeypatch.setitem(execute.__globals__, 'document', lambda: original)
    result, fake = asyncio.run(execute(tmp_path, 'draft', replies={**RESPONSES, 'G07-C-INIT': ['培训方案']}))
    assert [r['_task_type'] for r in fake.requests if r['_task_type'].startswith('G07-C')] == ['G07-C-INIT']
    assert '培训安排' in result['state']['analyses']['C'][0]['text']
    assert '培训方案' in result['draft_text']
    assert not result['stage4_completed']
    assert result['state']['c_generation_route'] == {'route': 'c_fallback', 'reasons': ['上游读取或定位尚未确认完整']}


def test_reader_uncertainty_does_not_block_c_supplement_with_usable_directory(tmp_path, monkeypatch):
    original = document()
    original.diagnostics = [{'kind': 'missing_reader_validation'}]
    monkeypatch.setitem(execute.__globals__, 'document', lambda: original)
    result, fake = asyncio.run(execute(tmp_path, 'draft'))
    calls = [r['_task_type'] for r in fake.requests if r['_task_type'].startswith('G07-C')]
    assert calls == ['G07-C'] and '培训安排' in result['draft_text']
    assert result['state']['c_generation_route']['route'] == 'supplement'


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
    assert all(x in material for x in ('总体方案', '原有格式编制依据'))
    requested = material.split('原有格式编制依据', 1)[0]
    assert '营业执照' not in requested and '分项报价' not in requested
    assert not {'N02-B', 'N03', 'N04', 'F01'} & {q['_task_type'] for q in client.requests}
    assert [x['stage'] for x in result['checkpoints']] == ['candidates', 'organized', 'framework', 'technical']


@pytest.mark.parametrize('text', ['1：保留\n1：剔除', '1：改名', '4：保留', '1：剔除'])
def test_scope_uncertainty_keeps_local_branch_and_automatic_repairs(tmp_path, text):
    result, _ = asyncio.run(execute(tmp_path, replies={**RESPONSES, 'G03': [text]}))
    assert result['status'] == 'completed_with_issues'
    assert result['state']['technical']['text'] == '商务技术部分\n  总体方案\n  实施方案'
    assert any(x['kind'] == 'scope_pending' for x in result['issues'])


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


def test_stage4_updates_complete_directory_b_then_c_and_exports_an_initial_draft(tmp_path):
    result, client = asyncio.run(execute(tmp_path, 'directory'))
    assert result['status'] == 'completed' and result['stage4_completed']
    assert result['directory_text'] == '' and result['directory_state'] == 'initial_draft'
    assert '培训安排' in result['draft_text'] and '部署' in result['draft_text']
    tasks = [r['_task_type'] for r in client.requests]
    assert tasks.index('G06-B') < tasks.index('G07-C')
    for task in ('G06-B', 'G07-C'):
        query = next(q for q in client.requests if q['_task_type'] == task)['messages'][-1]['content']
        assert '技术部分' in query and '总体方案' in query and '实施方案' in query
        assert '营业执照' not in query and '分项报价' not in query
    c_query = next(q for q in client.requests if q['_task_type'] == 'G07-C')['messages'][-1]['content']
    assert '部署' in c_query and '联调' in c_query
    assert not set(tasks) & {'E04', 'N02-B', 'N03', 'N04', 'F01', 'F02', 'F03', 'F04'}
    assert (tmp_path / 'stages/initial_directory_numbered.txt').read_text().startswith('1 技术部分')


def test_failed_c_keeps_b_tree_and_does_not_claim_stage4_success(tmp_path):
    result, _ = asyncio.run(execute(tmp_path, 'directory', replies={**RESPONSES,
        'G07-C': ['根据您提供的资料，无需补充。\n无']}))
    assert result['status'] == 'incomplete' and not result['stage4_completed']
    assert result['state']['draft']['text'] == result['state']['expanded']['text']
    assert '联调' in result['draft_text']


def test_ambiguous_scope_does_not_block_remaining_generation(tmp_path):
    result, client = asyncio.run(execute(tmp_path, 'directory', replies={**RESPONSES,
        'G03': ['1：改名'], 'G06-B': ['商务技术部分\n  实施方案\n    联调'],
        'G07-C': ['商务技术部分\n  培训安排']}))
    assert result['status'] == 'completed_with_issues'
    assert 'G06-B' in [q['_task_type'] for q in client.requests]
    assert all(t in result['draft_text'] for t in ('总体方案', '联调', '培训安排'))


def test_resume_from_b_directory_runs_only_c_and_preserves_tree_identity(tmp_path):
    async def run():
        first, _ = await execute(tmp_path, 'expanded')
        second, client = await execute(tmp_path, 'directory', resume=True)
        assert [q['_task_type'] for q in client.requests] == ['G07-C']
        assert second['stage4_completed']
        store = ArtifactStore(tmp_path)
        old = store.get(first['directory_version_artifact_id'])
        new = store.get(second['directory_version_artifact_id'])
        assert new['nodes'][:len(old['nodes'])] == old['nodes']
    asyncio.run(run())


def test_long_analysis_is_split_while_every_request_retains_whole_directory(tmp_path):
    class EchoWhole(FakeModelClient):
        async def generate(self, request):
            self.requests.append(request)
            body = request['messages'][-1]['content'].split('本次资料：\n', 1)[1]
            current = body.split('完整当前目录：\n', 1)[1].split('\n\n本次评审要求分析：', 1)[0]
            return ModelResponse(current)
    async def run():
        config = AppConfig(model='fake', context_tokens=30000, service_context_tokens=30000,
            max_tokens=1000, long_input_threshold_tokens=300, split_target_tokens=150)
        client = EchoWhole([])
        runner = OverallRunner(tmp_path, config, client)
        runner.manifest = {}
        runner.adaptive = AdaptiveText(runner)
        runner.history = DirectoryHistory(runner.repository, runner.artifacts)
        runner.tree_decisions = []
        runner.state = {'organized': {'A': []}}
        runner.source_cache = {'B': []}
        directory = '技术部分\n' + '\n'.join('  既有主题' + str(i) for i in range(40))
        analysis = '\n'.join('应分析对象条件' + str(i) for i in range(20))
        initial = runner.adopt(runner.adaptive.save(directory, []), 'technical', allow_flat=True)
        item = runner.adaptive.save(analysis, [])
        runner.state = {'technical': initial, 'analyses': {'B': [item], 'C': []}}
        try:
            await runner.generate('B')
            assert len(client.requests) > 1 and not runner.unprocessed
            for req in client.requests:
                body = req['messages'][-1]['content']
                assert '# 技术部分\n' + '\n'.join('## 既有主题' + str(i) for i in range(40)) in body
            consumed = runner.state['material_consumption']
            texts = [runner.artifacts.get(row['input_artifact_id'])['text'] for row in consumed]
            assert ''.join(texts) == analysis
            assert runner.state['expanded']['text'] == directory
        finally:
            await runner.aclose()
    asyncio.run(run())


def test_directory_keeps_preview_until_g08_approval_then_attaches_to_scored_object(tmp_path, monkeypatch):
    from bid_outline.export.markdown import export_result
    from bid_outline.workflow import stage4_dimensions

    # Keep G04-B as a detailed output; only the read source is used to bind G08.
    original = document()
    original.elements[1].text = '实施方案：按方案内容是否完整综合评为优、良、一般。'
    monkeypatch.setitem(execute.__globals__, 'document', lambda: original)
    replies = {**RESPONSES, 'N01-B': ['实施方案：按方案内容是否完整综合评为优、良、一般。'],
               'G08': ['1：completeness']}
    preview, fake = asyncio.run(execute(tmp_path / 'preview', 'directory', replies=replies))
    assert preview['state']['dimension_status'] == 'pending_prompt_approval'
    assert 'G08' not in [r['_task_type'] for r in fake.requests]
    assert '本次资料：\n位置 1：技术部分 / 实施方案' in preview['state']['dimension_decisions'][0]['preview'][-1]['content']
    monkeypatch.setattr(stage4_dimensions, 'approved', lambda: True)
    enabled, fake = asyncio.run(execute(tmp_path / 'enabled', 'directory', replies=replies))
    assert enabled['state']['dimension_status'] == 'processed' and enabled['stage4_completed']
    assert enabled['state']['draft']['text'].count('方案完整性') == 0
    assert enabled['draft_text'].count('方案完整性') == 1
    written = export_result(enabled, tmp_path / 'output')
    assert '方案完整性' in (tmp_path / 'output/directory.txt').read_text()
    assert '方案完整性' in (tmp_path / 'output/backbone.md').read_text()
    assert 'directory.txt' in written
    assert [r['_task_type'] for r in fake.requests].count('G08') == 1


def test_c_uses_detailed_analysis_plus_whole_source_and_preserves_previous_tree(tmp_path, monkeypatch):
    original = document()
    original.elements[2].text = '仅严重故障：2 小时内响应，4 小时内修复。计划停机除外。'
    monkeypatch.setitem(execute.__globals__, 'document', lambda: original)
    replies = {**RESPONSES, 'N01-C': ['仅严重故障：2 小时内响应，4 小时内修复。计划停机除外。'],
               'G04-C': ['修复要求：4 小时内修复。'],
               'G07-C': ['技术部分\n  4小时内修复\n  巡检安排']}
    result, fake = asyncio.run(execute(tmp_path, 'draft', replies=replies))
    request = next(r for r in fake.requests if r['_task_type'] == 'G07-C')['messages'][-1]['content']
    assert '本次技术响应分析：\n修复要求：4 小时内修复。' in request
    assert '补充上下文：\n仅严重故障：2 小时内响应，4 小时内修复。计划停机除外。' in request
    assert '4小时内修复' not in result['draft_text']
    assert all(t in result['draft_text'] for t in ('联调', '巡检安排'))


def test_final_cleanup_only_runs_at_directory_and_keeps_material_metadata_through_g08(tmp_path, monkeypatch):
    from bid_outline.workflow import final_scope, stage4_dimensions

    original = document()
    original.elements[1].text = '实施方案：按方案内容是否完整综合评为优、良、一般。'
    monkeypatch.setitem(execute.__globals__, 'document', lambda: original)
    monkeypatch.setattr(stage4_dimensions, 'approved', lambda: True)
    extra = ('技术部分\n  总体方案\n  实施方案\n    部署\n    联调\n'
             '    设备检测报告\n      报告编号\n      电源检测报告\n'
             '    硬件配置（CPU、内存、硬盘）\n  制造商授权书')
    replies = {**RESPONSES, 'N01-B': [original.elements[1].text], 'G07-C': [extra], 'G08': ['1：completeness']}
    result, fake = asyncio.run(execute(tmp_path, 'directory', replies=replies))
    assert final_scope.TASK not in [r['_task_type'] for r in fake.requests]
    state = result['state']
    assert state['final_scope']['model_status'] == 'pending_prompt_approval'
    assert state['final_scope']['input_version'] == state['draft']['directory_version_artifact_id']
    assert state['final_scope']['pending']
    assert '方案完整性' in result['presentation']['plain']
    assert '报告编号' not in result['presentation']['plain']
    assert '电源检测报告' in result['presentation']['plain']
    assert '硬件配置（CPU、内存、硬盘）' not in result['presentation']['plain']
    assert '硬件配置（CPU、内存、硬盘）' in state['draft']['text']
    art = ArtifactStore(tmp_path)
    base = art.get(state['draft']['directory_version_artifact_id'])['nodes']
    final = art.get(result['directory_version_artifact_id'])['nodes']
    for title, field in [('设备检测报告', 'material_requirement'), ('报告编号', 'hide_in_directory'),
                         ('硬件配置（CPU、内存、硬盘）', 'title_notes')]:
        former = next(n for n in base if n['title'] == title)
        updated = next(n for n in final if n['title'] == title)
        assert former['node_id'] == updated['node_id'] and field in updated


def test_main_markdown_b_repair_only_changes_candidate_hierarchy(tmp_path):
    candidate = '# 技术部分\n## 总体方案\n## 实施方案\n#### 部署'
    fixed = '# 技术部分\n## 总体方案\n## 实施方案\n### 部署'
    replies = {**RESPONSES, 'G06-B': [candidate], 'R02-B-MD': [fixed]}
    result, fake = asyncio.run(execute(tmp_path, 'draft', replies=replies))
    calls = {r['_task_type']: r['messages'][-1]['content'] for r in fake.requests}
    assert '用 # 表示一级、## 表示二级、### 表示三级' in calls['G06-B']
    assert '需要修复的展开目录：\n' + candidate in calls['R02-B-MD']
    assert '完整当前目录：\n' + fixed in calls['G07-C']
    assert result['state']['expanded']['text'] == '技术部分\n  总体方案\n  实施方案\n    部署'
