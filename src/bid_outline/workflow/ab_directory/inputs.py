"""Read adopted A/B material and identify clear cases with no writable branch."""
import re


MARKDOWN = re.compile(r'^[ \t]*(#{1,6})\s+(.+)$')
LIST_PREFIX = re.compile(
    r'^(?:(?:第[一二三四五六七八九十百\d]+(?:部分|[章节篇部])|[一二三四五六七八九十百]+[、.]'
    r'|\d+(?:\.\d+)*(?:[、.)]|\s)|[A-Za-z]\d+[、.])\s*|附件\s*\d+\s*[:：]?\s*)+')
FORM_OR_SHELL = re.compile(
    r'(?:技术(?:标|部分|标部分|响应部分)|'
    r'标的说明一览表|(?:技术与服务|技术和服务|技术|服务)(?:需求|要求)?'
    r'(?:响应及偏离|偏离及响应|偏离|偏差|响应|应答)表|'
    r'(?:投标人提交的)?其他(?:技术)?资料)(?:[（(]若有[）)])?')
RESPONSE_ROW = re.compile(r'(?:技术(?:和服务)?(?:要求|指标|参数)|参数)响应情况\d*')
SUBSTANTIVE = re.compile(r'方案|演示|流程|培训|组织|调试|安装|交付|验收|实施安排')
RESPONSE_CONTEXT = re.compile(
    r'(?:[一二三四五六七八九十\d.、 （）()②①③]+)?'
    r'(?:评标|符合性审查|技术符合性|评标方法和标准|评标标准|'
    r'有下列情形之一的，符合性审查不合格|本项目规定的其他情形|'
    r'采购包\d+|采购包\d+[：:]综合评分法|技术项.*满分为\d+(?:\.\d+)?分)[：:]?')


def indent_a(text):
    lines = []
    for line in text.splitlines():
        heading = MARKDOWN.fullmatch(line)
        lines.append('  ' * (len(heading[1]) - 1) + heading[2] if heading else line)
    return '\n'.join(lines)


def response_references_only(text):
    """Recognize a scored table that points to parameters without giving a topic."""
    rows = []
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith('|'):
            cells = [cell.strip() for cell in line.strip('|').split('|')]
            if len(cells) >= 3 and re.fullmatch(r'\d+(?:\.\d+)?\s*分?', cells[1]):
                rows.append(cells)
        elif line and not RESPONSE_CONTEXT.fullmatch(LIST_PREFIX.sub('', line)):
            return False
    return bool(rows) and not SUBSTANTIVE.search(text) and all(
        RESPONSE_ROW.fullmatch(re.sub(r'\s+', '', row[0]))
        and re.search(r'招标文件|采购文件|磋商文件', row[-1])
        and re.search(r'逐条|逐项|每负偏离', row[-1])
        for row in rows)


def has_writable_title(titles):
    return any(not FORM_OR_SHELL.fullmatch(label)
               for title in titles if (label := LIST_PREFIX.sub('', title.strip())))


def read_basis(loaded):
    data = loaded['data']
    if data['stage'] != 'organized':
        raise ValueError('ab-directory requires an organized checkpoint')
    payload = data['payload']
    organized = (payload.get('state') or {}).get('organized')
    if not isinstance(organized, dict):
        raise ValueError('organized checkpoint is missing adopted A/B data')

    materials, records, excluded = {}, {}, []
    for category, key in (('A', 'a_organized'), ('B', 'b_organized'), ('C', 'c_organized')):
        items = organized.get(category, [])
        if not isinstance(items, list) or any(
                not isinstance(item, dict) or not isinstance(item.get('text'), str) for item in items):
            raise ValueError(f'invalid organized {category} records')
        active = []
        for item in items:
            if (item['text'].strip() not in {'', '无'} and not
                    any(item.get(flag) for flag in ('no_content', 'blocked', 'processing_failed'))):
                active.append(item)
            else:
                excluded.append({'category': category, 'artifact_id': item.get('artifact_id'),
                                 'no_content': item['text'].strip() == '无' or bool(item.get('no_content')),
                                 'blocked': bool(item.get('blocked') or item.get('processing_failed'))})
        records[category] = [item.get('artifact_id') for item in active if item.get('artifact_id')]
        if active:
            parts = [indent_a(item['text']) if category == 'A' else item['text'] for item in active]
            materials[key] = '\n\n'.join(parts)

    c_materials = {'c_organized': materials.pop('c_organized')} if 'c_organized' in materials else {}
    b = materials.get('b_organized', '')
    a_main = has_writable_title(materials.get('a_organized', '').splitlines())
    b_main = bool(b) and not response_references_only(b)
    gaps = payload.get('unprocessed', [])
    issues = payload.get('issues', [])
    source_gap = any(not str(row.get('task_type', '')).endswith('-C')
                     for row in gaps if isinstance(row, dict)) or any(
                         row['blocked'] and row['category'] in {'A', 'B'} for row in excluded)
    return {
        'materials': materials,
        'c_materials': c_materials,
        'artifact_ids': records,
        'excluded': excluded,
        'a_substantive_basis': a_main,
        'b_substantive_basis': b_main,
        'has_substantive_basis': a_main or b_main,
        'source_gap': source_gap,
        'upstream_unprocessed': gaps,
        'upstream_issues': issues,
    }
