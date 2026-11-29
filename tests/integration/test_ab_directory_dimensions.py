import json

from bid_outline.cli import main
from bid_outline.storage import ArtifactStore
from bid_outline.storage.stages import StageArchive
from bid_outline.workflow.ab_directory.dimensions import plan_dimensions


def test_subjective_dimensions_after_scope(tmp_path):
    source = tmp_path / 'source'
    store = ArtifactStore(source)
    rows = [
        '运维及售后服务方案 | 评审依据：从方案的完整性、思路清晰性、服务保障措施的实操性与可行性进行评价。',
        '运维及售后服务方案 | 评审依据：接口的标准规范性、可扩展性。',
        '运维及售后服务方案 | 评审依据：响应时间不超过30秒。',
        '运维及售后服务方案 | 评审依据：从方案的完整性进行评价。',
        '安装调试方案 | 方案包括：（1）现场安装；（2）系统调试。评审依据：方案完整性。',
    ]
    document = store.put('document', {'document_id': 'doc', 'source_hash': 'fixture', 'reader_name': 'fixture',
        'elements': [{'element_id': 'b', 'kind': 'table', 'order': 1, 'text': '\n'.join(rows),
                      'section_path': ['技术评分'], 'source_ref': {'document_id': 'doc', 'element_ids': ['b']},
                      'metadata': {'table_rows': [{'text': text, 'row': i, 'cell_ids': [f'c{i}']}
                                                  for i, text in enumerate(rows)]}}]})
    selection = store.put('selection', {'ranges': [{'category': 'B', 'range_id': 'r', 'element_ids': ['b']}]},
                          parents=[document])
    (source / 'manifest.json').write_text('{"status":"completed"}')
    payload = {'state': {'organized': {'A': [{'text': '运维及售后服务方案'}], 'B': [{'text': '\n'.join(rows)}], 'C': []}}}
    checkpoint = StageArchive(source, store).save('organized', payload, document_id=document,
                                                  selection_id=selection, provenance={})['path']
    outline = ('第二章 运维及售后服务方案\n  组织安排\n    方案说明\n      思路清晰度\n  付款方式\n'
               '安装调试方案\n  现场安装\n  系统调试')
    replies = tmp_path / 'responses.json'
    replies.write_text(json.dumps([outline, outline], ensure_ascii=False))
    target = tmp_path / 'new'
    assert main(['ab-directory', '--stage-input', checkpoint, '--run', str(target), '--fake-responses', str(replies)]) == 2
    stage = target / 'stages' / 'ab_directory'
    report = json.loads((stage / 'dimensions.json').read_text())
    version = json.loads((stage / 'tree.json').read_text())
    before = ArtifactStore(target).get(report['input_version'])
    ids = {n['node_id'] for n in before['nodes']}
    assert [n for n in version['nodes'] if n['node_id'] in ids] == before['nodes']
    assert [n['title'] for n in version['nodes'] if n['node_id'] not in ids] == ['方案完整性']
    assert len(report['actions'][0]['evidence_ids']) == 2
    assert {(a['code'], a['subject']) for a in report['pending']} == {
        ('operability', '服务保障措施'), ('feasibility', '服务保障措施'),
        ('normativity', '接口'), ('scalability', '接口'),
    }
    assert {a['code'] for a in report['covered']} == {'clarity', 'completeness'}
    assert '  1.2 方案完整性' in (stage / 'directory_numbered.txt').read_text()
    assert '## 方案完整性' in (stage / 'directory_for_c.md').read_text()
    evidence = json.loads((stage / 'evidence.json').read_text())['categories']['B']['records']
    rerun, covered, pending = plan_dimensions(version['nodes'], evidence)
    assert not rerun and len(covered) == 3 and pending == report['pending']


def test_subjective_dimensions_respect_scopes_and_protected_nodes():
    def node(key, title, parent=None, order=1, **annotations):
        return {'node_id': key, 'parent_id': parent, 'title': title, 'order': order, **annotations}

    nodes = [node('p1', '第一包'), node('p2', '采购包2', order=2),
             node('a', '运维方案', 'p1'), node('b', '运维方案', 'p2'),
             node('blocked', '运维方案', 'p2', order=2, independent_form=True)]
    refs = {'section_path': [], 'row': 1, 'cell_ids': ['cell']}
    record = {'text': '运维方案 | 评审依据：方案可操作性', 'context': [],
              'source': refs, 'evidence_id': 'e1'}
    edits, _, pending = plan_dimensions(nodes, [record])
    assert not edits and pending[0]['candidate_node_ids'] == ['a', 'b']
    scoped = {**record, 'context': ['仅采购包二适用']}
    edits, _, pending = plan_dimensions(nodes, [scoped])
    assert not pending and [edit['node_id'] for edit in edits] == ['b']
