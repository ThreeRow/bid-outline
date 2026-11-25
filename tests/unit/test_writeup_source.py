from bid_outline.domain import DocumentElement, SourceRef
from bid_outline.workflow import writeup_source


def test_oversize_table_splits_at_clauses_with_headers_and_conditions():
    scope = '以下各项仅在选投设备时适用，并须提供盖章证明。'
    header = '招标文件要求 | 响应内容 | 证明材料'
    first = '一、安装要求\n设备须在5个工作日内安装。' + '安装明细。' * 19
    second = '二、验收要求\n须提交检测报告并加盖公章。' + '验收明细。' * 19
    joined = scope + '\n' + first + '\n' + second
    rows = [{'row': 0, 'text': header, 'cell_ids': ['h'], 'header': False},
            {'row': 1, 'text': joined, 'cell_ids': ['c'], 'header': False}]
    source = SourceRef(document_id='doc', element_ids=['table'], table_id='t', cell_ids=['h', 'c'], precision='table')
    original = DocumentElement(element_id='table', order=0, kind='table', text=header + '\n' + joined,
                               source_ref=source, metadata={'table_rows': rows})
    unit = {'text': original.text, 'source': {**source.model_dump(), 'section_path': ['采购需求']},
            'context': [], 'context_sources': []}
    plan = writeup_source.batches([unit], {'table': original},
                                 lambda group: len(writeup_source.render_units(group)) < 230)
    assert all(admitted for _, admitted in plan)
    parts = [part for group, _ in plan for part in group if part['source']['row'] == 1]
    assert len(parts) > 1
    assert ''.join(part['text'] for part in parts) == joined
    for part in parts:
        bounds = part['source']['row_text_range']
        assert part['text'] == joined[bounds['start']:bounds['end']]
        assert header in part['context']
        assert scope in part['text'] or scope in part['context']
        assert part['source']['cell_ids'] == ['c']


def test_oversize_indivisible_requirement_is_retained_for_review():
    source = SourceRef(document_id='doc', element_ids=['long'])
    original = DocumentElement(element_id='long', order=0, kind='paragraph', text='不可安全拆分的同一条款' * 80,
                               source_ref=source)
    unit = {'text': original.text, 'source': {**source.model_dump(), 'section_path': ['采购需求']},
            'context': [], 'context_sources': []}
    assert writeup_source.batches([unit], {'long': original}, lambda group: False) == [([unit], False)]


def test_source_locator_keeps_table_positions_without_embedded_reader_content():
    ref = {'element_ids': ['table'], 'document_id': 'doc', 'precision': 'table', 'table_id': 't',
           'cell_ids': ['header', 'body'], 'reader_ref': {'block_id': 'block', 'word_elements': [{'text': '原文数据'}]}}
    whole = writeup_source.source_locator(ref)
    row = writeup_source.source_locator({**ref, 'row': 3, 'cell_ids': ['body'], 'row_text_range': {'start': 0, 'end': 10}})
    assert whole == {'document_id': 'doc', 'element_ids': ['table'], 'table_id': 't', 'precision': 'table',
                     'reader_ref': {'block_id': 'block'}}
    assert row == {**whole, 'row': 3, 'cell_ids': ['body'], 'row_text_range': {'start': 0, 'end': 10}}
