"""Partition located C material without detaching its scoped conditions."""

from itertools import groupby
import json
import re

from bid_outline.document.paragraph_context import list_groups, protected_list_ranges
from bid_outline.model.packing import pack_items
from .stage4_evidence import source_units, supplement


MAJOR = re.compile(r'(?m)^[ \t]*(?:[一二三四五六七八九十百]+[、．.]|第[一二三四五六七八九十百\d]+[章节条])')
NUMBERED = re.compile(r'(?m)^[ \t]*(?:[★☆▲△■]\s*)?\d+[.、．](?=[^\d])')
SCOPED = re.compile(r'(?=.*(?:以下|下列|前述|上述|共同条件|均适用))(?=.*(?:适用|选投|须|应|签章|盖章|例外))')
DEPENDENT = re.compile(r'\s*(?:[（(]\s*)?(?:例外|但|否则|上述|以上|前述|前款|仍须|其中)')
HEADER_FIELDS = re.compile(r'序号|项目名称|服务内容|招标文件要求|响应内容|偏离程度|证明材料|设备(?:/功能)?名称|规格型号|单位|数量|参数')
LOCATOR_FIELDS = ('document_id', 'document_artifact_id', 'element_ids', 'range_id', 'section_path', 'table_id',
                  'row', 'row_text_range', 'cell_ids', 'inherited_cell_ids', 'header_cell_ids',
                  'start', 'end', 'precision', 'line')
READER_LOCATOR_FIELDS = ('fragment_id', 'block_id', 'docling_ref', 'original_element_id',
                         'element_text_range', 'projection_source_range', 'text_slice_basis')


def source_locator(ref):
    """Reference source artifacts by location, without embedding reader text or tables."""
    locator = {key: ref[key] for key in LOCATOR_FIELDS if key in ref}
    reader = ref.get('reader_ref') or {}
    if known := {key: reader[key] for key in READER_LOCATOR_FIELDS if key in reader}:
        locator['reader_ref'] = known
    if ref.get('precision') == 'table' and 'row' not in ref:
        locator.pop('cell_ids', None)  # A whole table is identified by table_id.
    return locator


def unique_sources(refs):
    return list({json.dumps(ref, ensure_ascii=False, sort_keys=True): ref for ref in refs}.values())


def located_units(document, selected, document_id):
    records = source_units(document, selected, document_id, 'C', whole_tables=True)
    for unit in records:
        unit['source'] = source_locator(unit['source'])
        unit['context_sources'] = [source_locator(ref) for ref in unit['context_sources']]
    by_element = {unit['source']['element_ids'][0]: unit for unit in records}
    for leader, *items in list_groups(document):
        owner = by_element.get(leader.element_id)
        if owner:
            for element in items:
                if unit := by_element.get(element.element_id):
                    add_context(unit, [(owner['text'], owner['source'])])
    return records


def add_context(unit, additions):
    for text, ref in additions:
        if text not in unit['text'] and text not in unit['context']:
            unit['context'].append(text)
            unit['context_sources'].append(ref)
    return unit


def part(unit, text, source):
    return {**unit, 'text': text, 'source': source, 'context': list(unit['context']),
            'context_sources': list(unit['context_sources'])}


def table_units(unit, rows):
    headers, sections, output = [], {}, []
    for index, row in enumerate(rows):
        text = row['text']
        if not text.strip(' |\n\t'):
            continue
        source = {**unit['source'], 'row': row.get('row', index), 'cell_ids': row.get('cell_ids', []),
                  'inherited_cell_ids': row.get('inherited_cell_ids', []), 'precision': 'cells'}
        current = part(unit, text, source)
        cells = [cell.strip() for cell in text.split(' | ') if cell.strip()]
        column_labels = sum(bool(HEADER_FIELDS.search(cell)) for cell in cells)
        if column_labels >= 3 and len(text) < 600:
            headers = [(text, source)]
        elif row.get('header') and not headers:
            # Reader-designated merged title rows may contain the package scope.
            (headers if len(cells) > 1 else sections.setdefault(0, [])).append((text, source))
        elif len(cells) == 1 and len(text) < 180:
            if MAJOR.match(cells[0]):
                sections = {**({0: sections[0]} if 0 in sections else {}), 1: [(text, source)]}
            elif NUMBERED.match(cells[0]):
                sections[2] = [(text, source)]
        additions = [entry for group in sections.values() for entry in group] + headers
        if row.get('inherited_text'):
            additions.append((row['inherited_text'], {**source, 'cell_ids': source['inherited_cell_ids']}))
        output.append(add_context(current, additions))
    return output


def spans(unit, boundaries):
    text = unit['text']
    protected = protected_list_ranges(text)
    cuts = [0, *(pos for pos in sorted(set(boundaries)) if 0 < pos < len(text)
                 and not any(left < pos < right for left, right in protected)
                 and not DEPENDENT.match(text, pos)), len(text)]
    if len(cuts) <= 2:
        return []

    def reference(start, end):
        source = unit['source']
        if 'row' in source:
            offset = source.get('row_text_range', {}).get('start', 0)
            return {**source, 'row_text_range': {'start': offset + start, 'end': offset + end}}
        reader_ref = source.get('reader_ref', {})
        offset = reader_ref.get('element_text_range', {}).get('start', 0)
        slice_ref = {**reader_ref, 'element_text_range': {'start': offset + start, 'end': offset + end}}
        block_start = source.get('start') if source.get('precision') == 'parsed_text' else None
        return {**source, 'reader_ref': slice_ref,
                'start': block_start + start if block_start is not None else None,
                'end': block_start + end if block_start is not None else None}

    common, offset = [], 0
    for line in text.splitlines(keepends=True):
        if len(line) < 500 and SCOPED.match(line):
            common.append((line.strip(), reference(offset, offset + len(line))))
        offset += len(line)
    leading = text[:cuts[1]].splitlines()[0].strip()
    if leading.endswith(('：', ':')) or MAJOR.match(leading):
        position = text.index(leading)
        common.append((leading, reference(position, position + len(leading))))
    return [add_context(part(unit, text[start:end], reference(start, end)), common)
            for start, end in zip(cuts, cuts[1:]) if text[start:end].strip()]


def batches(units, elements, fits):
    """Keep units whole when possible. Return indivisible oversize units separately."""
    def divide(unit):
        # A retained proof row can have common conditions for several entries.
        if fits([unit]) or unit.get('scope_note'):
            return [unit]
        source = unit['source']
        element = elements[source['element_ids'][0]]
        if element.kind == 'table' and 'row' not in source:
            rows = element.metadata.get('table_rows') or []
            parts = table_units(unit, rows)
            return [child for row in parts for child in divide(row)] if parts else [unit]
        text = unit['text']
        major = spans(unit, [match.start() for match in MAJOR.finditer(text)])
        if major:
            return [child for segment in major for child in divide(segment)]
        boundaries = [match.start() for match in NUMBERED.finditer(text)]
        boundaries.extend(match.end() for match in re.finditer(r'\n[ \t]*\n+', text))
        smaller = spans(unit, boundaries)
        return [child for segment in smaller for child in divide(segment)] if smaller else [unit]

    groups = pack_items((unit for original in units for unit in divide(original)), fits)
    return [(group, fits(group)) for group in groups]


def render_units(units):
    """Render original units in source order, scoped by their source chapter."""
    groups = groupby(units, key=lambda unit: (tuple(unit['source']['section_path']), unit.get('scope_note', '')))
    return '\n\n'.join('\n'.join(filter(None, (note, '来源章节：' + ' / '.join(path) if path else '', supplement(group))))
                       for (path, note), group in groups)
