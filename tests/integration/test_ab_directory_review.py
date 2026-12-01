"""Exercise review-only replay, confirmed revisions, and native JSON transport."""

import asyncio
import json

import pytest

from bid_outline.cli import main
from bid_outline.config import AppConfig
from bid_outline.model.train_client import TrainClientError, TrainModelClient
from bid_outline.workflow.ab_directory.prompts import REVIEW_TASKS
from test_ab_directory import organized


def read(run, name):
    return json.loads((run / 'stages' / 'ab_directory' / (name + '.json')).read_text())


def fixture(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
    return str(path)


def node(title, *children):
    return {'title': title, 'children': list(children)}


def review_args(source, target, replies):
    return ['ab-directory-review', '--source-run', str(source), '--run', str(target),
            '--fake-responses', fixture(target.parent / f'{target.name}-replies.json', replies)]


@pytest.fixture
def candidate(tmp_path):
    checkpoint = organized(tmp_path / 'organized', a=['A 整理后：技术部分应包括概述、专项建设方案和交付验收方案。'],
        b=['B 整理后：专项建设方案应包括供水专项和燃气专项。'],
        original_a=['仅 A 原文：技术部分应包括概述、专项建设方案和交付验收方案。'],
        original_b=['仅 B 原文：专项建设方案应包括供水专项和燃气专项。'],
        c=['应遵循专属技术需求'], original_c=['专属技术需求原文。'])
    draft = ('专项建设方案\n  编写依据：针对不同对象详细描述实现方案。\n  供水专项\n  燃气专项\n'
             '交付验收方案')
    markdown = '\n'.join(('## ' if line.startswith('  ') else '# ') + line.strip()
                         for line in draft.splitlines())
    target = tmp_path / 'generated'
    replies = fixture(tmp_path / 'generation.json', [markdown, draft])
    assert main(['ab-directory', '--stage-input', checkpoint, '--run', str(target),
                 '--fake-responses', replies]) in {0, 2}
    assert len(read(target, 'tree')['nodes']) == 5
    return target


def test_review_replay_then_revision_keeps_source_and_node_identity(candidate, tmp_path):
    review = tmp_path / 'review'
    issues = {task: [json.dumps({'issues': []})] for task in REVIEW_TASKS.values()}
    issues[REVIEW_TASKS['scope']] = [json.dumps({'issues': [
        {'location': 'N002', 'finding': '此行是编写依据', 'evidence': '[D] 编写依据'}
    ]})]
    issues[REVIEW_TASKS['format']] = [json.dumps({'issues': [
        {'location': '一级目录', 'finding': '缺少概述', 'evidence': '[A] 技术部分应包括概述'}
    ]})]
    assert main(review_args(candidate, review, issues)) == 2
    records = read(review, 'review')
    assert {dimension['status'] for dimension in records['dimensions'].values()} == {'reviewed'}
    original_c, = read(review, 'evidence')['categories']['C']['records']
    assert original_c['evidence_id'] not in read(review, 'review_input')['evidence'].values()
    for request in (review / 'calls').glob('ab_review/*/input.md'):
        assert not any(marker in request.read_text() for marker in ('专属技术需求', '仅 A 原文', '仅 B 原文'))
    by_dim = {dimension: row['organized_refs'] for dimension, row in records['dimensions'].items()}
    assert by_dim == {'structure': [], 'scope': ['A', 'B'], 'format': ['A'],
                      'scoring': ['B'], 'meaning': ['A', 'B']}
    assert records['dimensions']['format']['issues'][0]['organized_refs'] == ['A']
    for attempt in read(review, 'result')['attempts']:
        request = (review / 'calls' / attempt['call_ids'][0] / 'input.md').read_text()
        for category in 'AB':
            assert (f'{category} 整理后' in request) == (category in by_dim[attempt['step']])
    assert records['dimensions']['scope']['issues'][0]['node_id'] == read(review, 'review_input')['nodes']['N002']
    version = records['version']
    quote = '针对不同对象详细描述实现方案。'
    edits = [
        {'action': 'retain', 'node': 'N001', 'basis': [{'ref': 'D', 'quote': quote}]},
        {'action': 'remove', 'node': 'N002', 'issues': ['scope:1'],
         'basis': [{'ref': 'D', 'quote': '编写依据：' + quote}]},
        {'action': 'add', 'title': '概述', 'parent': None, 'after': None, 'issues': ['format:1'],
         'basis': [{'ref': 'A', 'quote': '技术部分应包括概述'}]},
        {'action': 'move', 'node': 'N005', 'parent': 'N001', 'after': 'N004',
         'basis': [{'ref': 'E00001', 'quote': '交付验收方案'}]},
    ]
    confirmation = fixture(tmp_path / 'confirmed.json', {'version': version, 'edits': edits})
    answer = {'nodes': [node('概述'), node('专项建设方案', node('供水专项'), node('燃气专项'), node('交付验收方案'))]}
    revised = tmp_path / 'revised'
    assert main(review_args(review, revised, {'AB-REVISE': [json.dumps(answer)]})
                + ['--confirmed', confirmation]) in {0, 2}
    result = read(revised, 'result')
    assert result['revise']['status'] == 'adopted'
    assert result['revise']['resolved_review_issues'] == ['format:1', 'scope:1']
    assert result['review']['artifact_id'] == records['artifact_id']
    assert [x['step'] for x in result['attempts']] == ['revise']
    before, after = read(candidate, 'tree'), read(revised, 'tree')
    assert after['parent_version_id'] == version and read(review, 'tree') == before
    previous = {row['title']: row for row in before['nodes']}
    assert {row['title']: row['node_id'] for row in after['nodes'] if row['title'] in previous} == {
        title: previous[title]['node_id'] for title in ('专项建设方案', '供水专项', '燃气专项', '交付验收方案')}
    assert result['retained_writing_requirements'][0]['text'] == quote
    request = (revised / 'calls' / result['attempts'][0]['call_ids'][0] / 'input.md').read_text()
    assert '| 一级栏目修订：' in request and '  | 修订：移出此目录节点。' in request
    assert 'N002' not in request and 'N005' not in request


def test_c_draft_review_can_use_c_evidence(tmp_path):
    quote = '整理后的专属技术需求。'
    original = '仅 C 原文。'
    checkpoint = organized(tmp_path / 'organized', c=[quote], original_c=[original])
    replies = {task: ['{"issues": []}'] for task in REVIEW_TASKS.values()}
    replies['C-DRAFT'] = ['# 设备安装方案']
    target = tmp_path / 'reviewed-c'
    assert main(['ab-directory', '--stage-input', checkpoint, '--run', str(target), '--review',
                 '--fake-responses', fixture(tmp_path / 'c-replies.json', replies)]) == 0
    result = read(target, 'result')
    assert result['selected_source'] == 'C'
    for dimension in ('scope', 'meaning'):
        attempt = next(item for item in result['attempts'] if item['step'] == dimension)
        request = (target / 'calls' / attempt['call_ids'][0] / 'input.md').read_text()
        assert quote in request and original not in request



@pytest.mark.parametrize('variant', ['unrequested_rename', 'stale', 'retain_only', 'fenced'])
def test_revision_failure_preserves_candidate_and_retain_only_skips_model(candidate, tmp_path, variant):
    original = read(candidate, 'result')
    expected_version = original['version_artifact_id']
    edit = {'action': 'retain' if variant == 'retain_only' else 'remove',
            'node': 'N001' if variant == 'retain_only' else 'N002',
            'basis': [{'ref': 'D', 'quote': '针对不同对象详细描述实现方案。'}]}
    confirmation = fixture(tmp_path / 'confirmed.json', {
        'version': 'stale_id' if variant == 'stale' else expected_version, 'edits': [edit]})
    target = tmp_path / 'revision'
    reply = json.dumps({'nodes': [node('专项建设方案', node('供水'), node('燃气专项')), node('交付验收方案')]})
    if variant == 'fenced':
        reply = f'```json\n{reply}\n```'
    assert main(review_args(candidate, target, {'AB-REVISE': [reply]}) + ['--confirmed', confirmation]) in {0, 2}
    result = read(target, 'result')
    assert result['version_artifact_id'] == expected_version
    expected = {'stale': 'invalid_confirmation', 'retain_only': 'retained_only'}.get(variant, 'rejected')
    assert result['revise']['status'] == expected
    assert bool(result['attempts']) == (variant in {'unrequested_rename', 'fenced'})


def test_train_native_json_is_selected_per_task_and_preserves_raw_answer():
    client = TrainModelClient(AppConfig(provider='train'))
    try:
        query = {'messages': [{'role': 'user', 'content': '审阅'}], 'temperature': 0, 'max_tokens': 400}
        assert client.wire_request(query)['query_list'][0]['res_type'] == 'str'
        query['_output_protocol'] = 'json-object-v1'
        assert client.wire_request(query)['query_list'][0]['res_type'] == 'json'
        body = {'data': [{'id': 'q', 'is_success': True, 'answer': {'issues': []}}]}
        ticket = {'query_id': 'q', 'response_id': 'r'}
        response = client._response(body, ticket, json_output=True)
        assert json.loads(response.content) == response.raw['result']['data'][0]['answer'] == {'issues': []}
        with pytest.raises(TrainClientError):
            client._response(body, ticket)
    finally:
        asyncio.run(client.aclose())
