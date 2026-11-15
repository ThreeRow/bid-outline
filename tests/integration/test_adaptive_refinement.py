import asyncio

from bid_outline.config import AppConfig
from bid_outline.model.client import FakeModelClient, ModelClientError, ModelResponse
from bid_outline.model.text_directory import parse
from bid_outline.workflow.collaborative_runner import CollaborativeRunner as WorkflowRunner
from bid_outline.workflow.adaptive_text import AdaptiveText
from bid_outline.workflow.directory_flow import DirectoryFlow


class Echo(FakeModelClient):
    async def generate(self, request):
        self.requests.append(request)
        return ModelResponse(request['messages'][-1]['content'].split('本次资料：\n', 1)[1])


def setup(tmp_path, client, **settings):
    runner = WorkflowRunner(tmp_path, AppConfig(model='fake', context_tokens=30000,
        service_context_tokens=30000, max_tokens=1000, transport_retries=0, **settings), client)
    runner.manifest = {}
    return runner, DirectoryFlow(runner)


def test_lossless_midline_splits_respect_wrapped_capacity(tmp_path):
    async def run():
        runner, flow = setup(tmp_path, Echo([]), long_input_threshold_tokens=1200, split_target_tokens=300)
        try:
            source = '长句中的数据对象、例外与否定。' * 200
            item = flow.adaptive.save(source, [])
            parts = flow.adaptive.split('E03-C', item, lambda text: '必要条件\n' + text)
            assert len(parts) > 2
            assert ''.join(x['text'] for x in parts) == source
            assert all(runner.perception_fits('E03-C', '必要条件\n' + x['text']) for x in parts)
        finally:
            await runner.aclose()
    asyncio.run(run())


def test_long_subtree_reattachment_and_four_layers_preserve_all_headings(tmp_path):
    async def run():
        client = Echo([])
        runner, flow = setup(tmp_path, client, long_input_threshold_tokens=400, split_target_tokens=180)
        text = '技术方案\n' + '\n'.join('  子方案' + str(n) + '\n    完整性' for n in range(15))
        try:
            items, final = await flow.refine([flow.adaptive.save(text, [])])
            assert final and not runner.unprocessed
            tree = parse(final['text'])
            assert len(tree.roots) == 1 and len(tree.roots[0].children) == 15
            assert all(child.children[0].title == '完整性' for child in tree.roots[0].children)
            assert {r['_task_type'] for r in client.requests} == {'F01', 'F02', 'F03', 'F04'}
            assert all(runner.perception_fits(r['_task_type'], r['messages'][-1]['content'].split('本次资料：\n', 1)[1]) for r in client.requests)
            assert len(flow.refinements) == 4
        finally:
            await runner.aclose()
    asyncio.run(run())


def test_scope_none_can_delete_but_other_layers_keep_previous_on_none(tmp_path):
    async def run():
        runner, flow = setup(tmp_path/'delete', FakeModelClient({'F01':['无']}))
        try:
            items, final = await flow.refine([flow.adaptive.save('开标报价表', [])])
            assert not items and final is None and not runner.unprocessed
        finally:
            await runner.aclose()
        runner, flow = setup(tmp_path/'keep', FakeModelClient({
            'F01':['技术方案'], 'F02':['无'], 'F03':['技术方案'], 'F04':['技术方案']}))
        try:
            items, final = await flow.refine([flow.adaptive.save('技术方案', [])])
            assert items[0]['text'] == '技术方案' and final is None
            assert any(x['task_type'] == 'F02' for x in runner.unprocessed)
        finally:
            await runner.aclose()
    asyncio.run(run())


def test_output_growth_uses_bounded_volumes_not_infinite_compression(tmp_path):
    class Growing(Echo):
        async def generate(self, request):
            self.requests.append(request)
            return ModelResponse('完整保留内容\n' * 40)
    async def run():
        client = Growing([])
        runner, flow = setup(tmp_path, client, long_input_threshold_tokens=500, split_target_tokens=200, summary_levels=2)
        try:
            items = [flow.adaptive.save('原文' * 30, []) for _ in range(3)]
            result = await flow.adaptive.consolidate('C', items, force=True)
            assert result and len(client.requests) < 20
            # Long result stays intact; the next consumer re-slices it.
            parts = flow.adaptive.split('N02-B', result[0])
            assert ''.join(x['text'] for x in parts) == result[0]['text']
        finally:
            await runner.aclose()
    asyncio.run(run())


def test_unknown_route_keeps_original_tree_and_marks_c_unprocessed(tmp_path):
    async def run():
        runner, flow = setup(tmp_path, FakeModelClient({'E04':['虚构位置']}),
            long_input_threshold_tokens=500, split_target_tokens=180)
        text = '\n'.join('方案' + str(i) + '\n  具体条目' * 4 for i in range(12))
        try:
            original = flow.adaptive.save(text, [])
            result = await flow.update('N04', [original], flow.adaptive.save('必须提供培训方案', []))
            assert '方案0' in flow.joined(result) and '方案11' in flow.joined(result)
            assert flow.consumption[0]['status'] == 'partial_or_failed'
            assert any(x['task_type'] == 'E04' for x in runner.unprocessed)
        finally:
            await runner.aclose()
    asyncio.run(run())


def test_long_accumulated_directory_routes_multiple_positions_without_overwriting_others(tmp_path):
    class Routing(Echo):
        async def generate(self, request):
            self.requests.append(request)
            task = request['_task_type']
            body = request['messages'][-1]['content'].split('本次资料：\n', 1)[1]
            if task == 'E04':
                choices = body.split('可选目录位置：\n', 1)[1].split('\n\n待归属内容：', 1)[0].splitlines()
                selected = [x for x in choices if x in {'技术方案', '培训方案'}]
                return ModelResponse('\n'.join(selected) if selected else '无')
            if task == 'N04':
                current = body.split('当前目录：\n', 1)[1].split('\n\n技术要求和响应事项：', 1)[0]
                return ModelResponse(current + '\n  新增专项响应')
            return ModelResponse(body)
    async def run():
        client = Routing([])
        runner, flow = setup(tmp_path, client, long_input_threshold_tokens=400, split_target_tokens=150)
        text = '\n'.join([name + '\n' + '\n'.join('  原条目' + str(i) for i in range(8))
                          for name in ['技术方案', '培训方案', '其他方案']])
        try:
            source = flow.adaptive.save(text, [])
            requirement = flow.adaptive.save('需要专项响应', [])
            result = await flow.update('N04', [source], requirement)
            tree = parse(flow.joined(result))
            assert not runner.unprocessed and not tree.issues
            assert [x.title for x in tree.roots] == ['技术方案', '培训方案', '其他方案']
            assert [len(x.children) for x in tree.roots] == [9, 9, 8]
            assert flow.consumption[0]['status'] == 'processed'
            assert flow.consumption[0]['processing_artifacts']
            assert any(r['_task_type'] == 'E04' for r in client.requests)
        finally:
            await runner.aclose()
    asyncio.run(run())


def test_scope_parent_label_cannot_erase_unseen_technical_children(tmp_path):
    class Scope(Echo):
        async def generate(self, request):
            body = request['messages'][-1]['content'].split('本次资料：\n', 1)[1]
            if request['_task_type'] == 'F01' and body == '投标文件':
                raise AssertionError('Cannot scope-filter an unseen subtree using only wrapper title')
            return await super().generate(request)
    async def run():
        runner, flow = setup(tmp_path, Scope([]), long_input_threshold_tokens=180, split_target_tokens=80)
        text = '投标文件\n' + '\n'.join('  技术专题' + str(i) for i in range(16))
        try:
            result = await flow.adaptive.transform('F01', [flow.adaptive.save(text, [])], '范围', directory=True, allow_empty=True)
            tree = parse(flow.joined(result))
            assert len(tree.roots[0].children) == 16
        finally:
            await runner.aclose()
    asyncio.run(run())
