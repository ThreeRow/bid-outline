from pathlib import Path
from types import SimpleNamespace


def test_native_annotated_heading_splits_title_from_instruction(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / 'document-reading'))
    from outline_gen.document_reading import layered_headings as headings
    from outline_gen.document_reading.config import ReadingConfig
    from outline_gen.document_reading.models import Block, WordElement
    from outline_gen.document_reading.sections import build_sections
    from outline_gen.document_reading.structure import organize_document

    inline = '二、商务技术文件（按原表响应；不完全响应的须填偏离表。）'
    blocks = [Block('B1', 'paragraph', '第六章 投标文件'),
              Block('B2', 'paragraph', inline), Block('B3', 'paragraph', '技术偏离表')]
    word_map = {'B2': [WordElement('W2', 'paragraph', inline, '/w:p[2]', outline_level=1)]}
    candidates, _ = headings.secondary_candidates(blocks, 0, 3, None, [], word_map, ReadingConfig(), 0)
    child = next(c for c in candidates if c.block_id == 'B2')
    primary = headings.Candidate('P1', 'B1', blocks[0].text)
    sections = build_sections(blocks, [primary, *candidates],
                              [{'id': primary.id, 'level': 1}, {'id': child.id, 'level': 2}])
    corrected = organize_document(blocks, sections, candidates=candidates)
    fragments = [part for part in corrected.fragments if part.block_id == 'B2']
    assert [(part.role, part.text) for part in fragments] == [
        ('heading', '二、商务技术文件'), ('paragraph', '（按原表响应；不完全响应的须填偏离表。）'),
    ]
    assert corrected.fragments[-1].section_id == sections[-1].id


def test_primary_boundaries_require_structure_and_keep_real_part_numbering(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / 'document-reading'))
    from outline_gen.document_reading import layered_headings as headings
    from outline_gen.document_reading.config import ReadingConfig
    from outline_gen.document_reading.models import Block
    from outline_gen.document_reading.sections import build_sections

    lines = [
        '第一部分 采购需求',
        'GB/T 6075.1-2012 机械振动',
        '第1部分：总则',
        'GB-T_6075.3-2001 机械振动',
        '第3部分：工业机器',
        'GB50231-98 机械设备安装工程',
        '第九章 章内无独立依据的候选',
        '第一节 除臭系统',
        '本节列出设备配置及验收要求。',
        '签订日期：   年   月   日第二部分 评审办法',
        '具体评分按评审表执行。',
        '第三部分 投标文件格式',
    ]
    blocks = [Block(f'B{i}', 'paragraph', text) for i, text in enumerate(lines)]
    config = ReadingConfig(heading_workers=1)
    monkeypatch.setattr(headings, 'primary_input', lambda title, items, *_: items[0].id)
    monkeypatch.setattr(headings, 'secondary_input', lambda title, directory, items, *_: items[0].id)

    def ask(key, prompt_name, prompt, validate, **kwargs):
        if key == 'primary_P0004_context1':
            return validate('无')
        return validate(prompt)

    groups = headings.make_primary_groups(blocks, [], [], config)
    assert all(g.title not in {lines[2], lines[4]} for g in groups)
    assert [g.title for g in groups] == [lines[0], lines[6], '第二部分 评审办法', lines[11]]
    result = headings.recognize_layered(blocks, [], [], {}, SimpleNamespace(config=config, ask=ask))
    sections = build_sections(blocks, result.candidates, result.decisions)
    assert [s.title for s in sections if s.level == 1] == [lines[0], '第二部分 评审办法']
    assert next(s for s in sections if s.title == lines[7]).parent_id == sections[0].id
    assert next(x for x in result.audit['primary_calls'] if x['group_id'] == 'P0004')['attempts'][-1] == {
        'action': 'skip_identical_primary_context',
    }
