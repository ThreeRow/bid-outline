"""Recover explicit scope and performance fields from announcements and front matter."""
import re

from .location_rules import PERFORMANCE_TIME, compact, section_title


FRONT = re.compile(r'公告|邀请|项目基本情况|项目概况|须知|前附表|投标资料表')
LABEL = re.compile(
    r'(采购需求(?:[（(]简介[）)])?|招标范围|采购范围|服务范围|采购内容|'
    r'合同履行期限|服务期(?:限)?|监理服务期|(?:计划|施工)?工期|交货期(?:限)?|'
    r'质量标准|安全目标)')
SCOPE = re.compile(r'(?:需求|范围|内容)')
TERM_VALUE = re.compile(rf'{PERFORMANCE_TIME}|(?:至|直到|截至)[^。]{{1,40}}(?:验收|交付|结束|完成|竣工)(?:为止)?')
SCOPE_VALUE = re.compile(r'采购|监理|服务|施工|改造|安装|建设|运维|设备|供货|交付|技术')
VALUE_PATTERNS = {
    '质量标准': re.compile(r'合格|符合|达到|满足|优良|执行'),
    '安全目标': re.compile(r'零事故|无事故|安全|伤亡|达标'),
}
NUMBER_ONLY = re.compile(r'\d+(?:\.\d+)+')
OTHER_LABEL = re.compile(r'(?:项目编号|项目名称|供应商资格|采购方式|最高限价|预算金额|政府采购政策)[：:]?')


def valid_value(label, value):
    value = value.strip(' :：。；;|')
    if not value or value in {'无', '/', '—', '…'}:
        return False
    if SCOPE.search(label):
        return bool(len(value) >= 6 and (SCOPE_VALUE.search(value) or re.match(r'详?见', value)))
    return bool(VALUE_PATTERNS.get(label, TERM_VALUE).search(value))


def procurement_fields(index, blocks):
    elements = index.ordered_elements
    for pos, element in enumerate(elements):
        path = compact(' / '.join(element.section_path))
        if element.metadata.get('is_toc') or (path and not FRONT.search(path)):
            continue
        if element.kind == 'table':
            rows = element.metadata.get('table_rows', [])
            matched_labels = set()
            for row in rows:
                if row.get('header'):
                    continue
                cells = row['cells'] if 'cells' in row else row['text'].split(' | ')
                for column, cell in enumerate(cells[:-1]):
                    label = LABEL.fullmatch(compact(cell).strip('：:'))
                    if label and valid_value(label[0], ' '.join(cells[column + 1:])):
                        if label[0] not in matched_labels:
                            matched_labels.add(label[0])
                            yield [pos], label[0]
                        break
            continue
        text = section_title(element.text)
        match = LABEL.match(text)
        if not match:
            continue
        label = match[0]
        rest = text[match.end():]
        if rest.startswith(':') and valid_value(label, rest[1:]):
            yield [pos], label
            continue
        if rest.rstrip(':').strip() or SCOPE.search(label):
            continue
        # Some original front-matter forms are Word paragraphs, with the
        # duration just before its label and adjacent numbered row identifiers.
        key = blocks.element_section.get(element.element_id)
        after = elements[pos + 1:pos + 2]
        if after and (blocks.element_section.get(after[0].element_id) == key
                      and not after[0].metadata.get('is_toc')
                      and after[0].kind == 'paragraph' and not LABEL.match(section_title(after[0].text))
                      and not OTHER_LABEL.fullmatch(compact(after[0].text))
                      and valid_value(label, after[0].text)):
            yield [pos, pos + 1], label
        elif (label not in VALUE_PATTERNS and re.search(r'须知|前附表|投标资料表', path) and pos > 0
              and NUMBER_ONLY.fullmatch(compact(elements[pos - 1].text))):
            for previous in range(pos - 1, max(-1, pos - 7), -1):
                candidate = elements[previous]
                if blocks.element_section.get(candidate.element_id) != key:
                    break
                value = compact(candidate.text)
                if NUMBER_ONLY.fullmatch(value):
                    continue
                if re.fullmatch(PERFORMANCE_TIME, value):
                    yield [previous, pos], label
                break
