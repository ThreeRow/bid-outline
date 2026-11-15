"""The isolated experiment submits each sample once and retains raw evidence."""
import asyncio
import importlib.util
import json
from pathlib import Path

import httpx

from bid_outline.config import AppConfig
from bid_outline.model.train_client import TrainModelClient

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('repair_probe', ROOT / 'scripts/probe_structure_repair.py')
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


def test_each_case_submitted_once_with_audited_window_and_failure_isolation(tmp_path):
    async def execute():
        config = AppConfig(provider='train', base_url='http://fake', model='audit-label',
            context_tokens=30000, service_context_tokens=40000, max_tokens=1000,
            thinking_default=False, train_poll_interval_seconds=0.01)
        submitted = []
        def server(request):
            body = json.loads(request.content)
            if request.url.path.endswith('/chat_train'):
                query = body['query_list'][0]
                submitted.append(query)
                assert query['max_tokens'] == 40000 and query['enable_thinking'] == 0
                return httpx.Response(200, json={'status': 1, 'responseId': query['id']})
            ident = body['response_id']
            failed = ident.endswith('wrapper_ambiguous')
            return httpx.Response(200, json={'status': 1, 'msg': '完成', 'data': [
                {'id': ident, 'is_success': not failed, 'answer': '无法修复', 'message': '模拟任务失败' if failed else '成功'}]})
        client = TrainModelClient(config)
        await client.http.aclose()
        client.http = httpx.AsyncClient(transport=httpx.MockTransport(server))
        prompt = tmp_path / 'prompt.txt'
        prompt.write_text('你是招投标领域的专家。\n\n请恢复目录结构。')
        result = await probe.run(tmp_path / 'experiment', ROOT / 'tests/fixtures/directory_outputs_20261115.json',
                                 prompt, config, client=client)
        assert len(submitted) == 3 and len({q['id'] for q in submitted}) == 3
        assert result['status'] == 'finished_with_issues'
        for item in result['items']:
            folder = tmp_path / 'experiment/cases' / item['case_id']
            assert (folder / 'train.ticket.json').exists()
            assert (folder / 'input.md').read_text() == next(q['query'] for q in submitted if q['id'].endswith(item['case_id']))
            if item['case_id'] == 'wrapper_ambiguous':
                assert item['status'] == 'failed' and (folder / 'error.json').exists()
            else:
                assert item['adoption'] == 'rejected'
                assert (folder / 'output.txt').read_text() == '无法修复'
    asyncio.run(execute())
