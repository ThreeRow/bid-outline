"""Source-backed, program-owned deviation tables."""
from collections import defaultdict
from dataclasses import replace
import re

from bid_outline.model.directory_labels import ATTACHMENT_REFERENCE, fields, normalized, without_attachment_reference
from bid_outline.model.text_directory import Heading, paths
from .directory_cleanup import DIVISION, NUMBERED, display_wrapper, is_form, material_only, role


TABLE = re.compile(r'[\w/、★☆▲△■]{0,44}(?:偏离|偏差)表')
ANNEX = re.compile(r'^附件\s*([0-9一二三四五六七八九十百]+(?:[-－]\d+)*)\s*[、.．:：]?\s*')
FORMAT_NOTE = re.compile(r'[（(]格式(?:附后|另附)[）)]$')
FORMAT_SECTION = re.compile(r'(?:投标|响应)文件(?:的)?(?:编制|(?:内容及)?格式|模板)|技术(?:标|部分|文件)(?:格式|模板)|附件|基本目录')
REQUIRED_LIST = re.compile(r'(?:必须|应当|应|须)包括|(?:必须|应当|应|须)(?:提交|提供|填写)')
OPTIONAL = re.compile(r'如有|若有|如适用|若适用|如需|如.*有偏离')
GENERIC = re.compile(r'(?:技术(?:要求|条款|需求|响应)?|采购需求条款|服务)(?:响应及|响应)?(?:偏离|偏差)表')
PACKAGE = re.compile(r'(?:第)?(?:采购包|包件|标段)[一二三四五六七八九十\d]+|第[一二三四五六七八九十\d]+(?:包|标段)')
OTHER = re.compile(r'(?:(?:投标人|供应商)(?:认为需要)?(?:提交的|提供的)?)?'
                   r'(?:其他|附加)(?:技术)?(?:资料|文件|附件|材料)?(?:[（(].*[）)])?')
FIELD = re.compile(r'序号|条款(?:号|编号|内容)|(?:招标|采购)(?:文件)?(?:技术)?要求|'
                   r'(?:投标|响应)(?:文件)?(?:技术)?响应(?:内容|情况)?|响应情况|'
                   r'(?:是否|有无)?偏离(?:情况|说明)?|正负偏离|证明材料(?:及页码)?|页码|备注')


def table_name(title):
    title = re.sub(r'^\s*\d+(?:[.．]\d+)+\s+', '', title)
    title = NUMBERED.sub('', title).strip().strip('；;。')
    title = re.sub(r'^(?:格式|目录)\s*(?:\d+|[一二三四五六七八九十百]+)\s*[、.．:：]\s*', '', title)
    title = FORMAT_NOTE.sub('', without_attachment_reference(title))
    title = re.sub(r'^[★▲※*]\s*', '', title).strip()
    return title.removesuffix('格式').strip('《》〈〉“”')


def table_key(title):
    key = ANNEX.sub('', normalized(fields(table_name(title))['display_title'])).strip('《》〈〉“”')
    return key if TABLE.fullmatch(key) and key.count('偏离表') + key.count('偏差表') == 1 else None


def registered_forms(records):
    """Use required lists or standalone A templates, keeping distinct numbered forms."""
    candidates = defaultdict(list)
    for position, record in enumerate(records):
        source = record['source']
        sections = source.get('section_path', [])
        scope = normalized('/'.join(sections))
        format_scope = FORMAT_SECTION.search(scope)
        technical_scope = any(DIVISION.fullmatch(normalized(NUMBERED.sub('', part))) for part in sections)
        for line in record['text'].splitlines():
            raw = line.strip()
            quoted = REQUIRED_LIST.search(raw)
            entries = re.split(r'[、，,；;。]', raw[quoted.end():]) if quoted else [raw]
            for entry in entries:
                name = table_name(entry)
                key = table_key(name)
                if not key or OPTIONAL.search(entry) or not (format_scope or quoted):
                    continue
                if not (re.search(r'技术|服务|采购需求', key) or technical_scope):
                    continue
                if key.startswith(('商务', '合同')) and '技术' not in key:
                    continue
                if not quoted and not NUMBERED.match(raw) and not ANNEX.match(name) and not re.search(r'格式|模板|附件', scope):
                    continue
                owner = table_key(sections[-1]) if sections else None
                template = bool(ANNEX.match(name) or owner == key and '格式' in scope)
                rank = 3 if template else 2 if not quoted and re.search(r'格式|模板|附件', scope) else 1
                package = tuple(sorted(set(PACKAGE.findall(scope))))
                candidates[package, key].append({'title': name, 'path': [name], 'structure': None,
                    'sources': [{**source, 'quote': raw, 'title': name}], 'rank': rank,
                    'order': position, 'package': package, 'key': key})

    forms = []
    for group in candidates.values():
        annexes = {match[1] for row in group if (match := ANNEX.match(row['title']))}
        if len(annexes) > 1:
            forms.extend(max((row for row in group if (match := ANNEX.match(row['title'])) and match[1] == annex),
                             key=lambda row: row['rank']) for annex in sorted(annexes))
        else:
            forms.append(max(group, key=lambda row: (row['rank'], bool(ANNEX.match(row['title'])))))
    # A single formal template can have a shortened listing name. Distinct
    # formal templates or differently scoped requirements stay separate.
    for package in {form['package'] for form in forms}:
        generic = [form for form in forms if form['package'] == package and GENERIC.fullmatch(form['key'])]
        primary = [form for form in generic if form['rank'] == 3]
        if len(primary) == 1:
            primary[0]['aliases'] = [row['key'] for row in generic if row['rank'] < 3]
            forms = [row for row in forms if row not in generic or row is primary[0]]
    return sorted(forms, key=lambda row: row['order'])


def corresponding_form(title, path, forms):
    key = table_key(title)
    if not key:
        return None
    annex = ANNEX.match(table_name(title))
    reference = ATTACHMENT_REFERENCE.search(title)
    number = annex[1] if annex else reference[1] if reference else None
    package = set(PACKAGE.findall(normalized('/'.join(path))))
    matches = [row for row in forms if (key == row['key'] or key in row.get('aliases', ())) and
               (not package or not row['package'] or package.intersection(row['package']))]
    if number and len(matches) > 1:
        matches = [row for row in matches if (match := ANNEX.match(row['title'])) and match[1] == number]
    return matches[0] if len(matches) == 1 else None


def reconcile(roots, forms, *, restore_missing=False):
    """Make registered tables empty leaves, lifting any misplaced descendants."""
    used, removed = set(), []

    def visit(group, parent=()):
        for node in group:
            path = (*parent, node.title)
            if table_key(node.title):
                form = corresponding_form(node.title, path, forms)
                if form and id(form) not in used:
                    used.add(id(form))
                    yield Heading(form['title'])
                else:
                    removed.append({'path': list(path), 'reason': '无独立 A 强制表单依据或同一表单重复'})
                if node.children:
                    removed.append({'path': list(path), 'reason': '偏离表为固定空叶，提升候选下级供范围检查'})
                    children = [child for child in node.children
                                if not FIELD.fullmatch(normalized(fields(child.title)['display_title']))]
                    yield from visit(children, parent)
            else:
                yield replace(node, children=list(visit(node.children, path)))

    updated = list(visit(roots))
    if restore_missing:
        updated.extend(Heading(form['title']) for form in forms if id(form) not in used)
    return updated, removed


def visible_roots(roots):
    return [replace(node, children=visible_roots(node.children)) for node in roots if not table_key(node.title)]


def restore_positions(roots, references):
    """Restore fixed leaves omitted from a model view, using surviving neighbors."""
    existing = {node.title for _, node in paths(roots) if table_key(node.title)}

    def visit(group, original):
        for index, node in enumerate(original):
            key = normalized(node.title)
            matches = [child for child in group if normalized(child.title) == key]
            if node.children and len(matches) == 1:
                visit(matches[0].children, node.children)
            elif node.children and not matches and display_wrapper(node.title, node.children):
                visit(group, node.children)
            if not table_key(node.title) or node.title in existing:
                continue
            after = {normalized(child.title) for child in original[index + 1:]}
            position = next((i for i, child in enumerate(group) if normalized(child.title) in after), len(group))
            group.insert(position, Heading(node.title))
            existing.add(node.title)

    for reference in references:
        visit(roots, reference)


def substantive(roots, a_records=()):
    for path, node in paths(roots):
        key = normalized(fields(node.title)['display_title'])
        if (role(node.title) != 'nontechnical' and not material_only(node.title, a_records)
                and not any(table_key(title) or is_form(title, a_records) for title in path)
                and not display_wrapper(node.title, node.children, a_records) and not OTHER.fullmatch(key)):
            return True
    return False
