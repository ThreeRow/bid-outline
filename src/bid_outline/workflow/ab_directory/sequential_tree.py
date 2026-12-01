"""Parse sequential format replies and validate their scope against the parent tree."""
from collections import Counter, defaultdict
import json
import re

from bid_outline.model.directory_labels import ATTACHMENT_REFERENCE, normalized
from bid_outline.model.markdown_writeup import headings
from bid_outline.model.text_directory import Directory, Heading
from bid_outline.workflow.directory_cleanup import material_only, role

from .scope import COMMERCIAL, administrative_submission
from .sequential_draft import layout_key
from .titles import CONTROL, split_sequence, strip_display_sequence

NOTE = re.compile(r'^(?:[-*+]\s+)?编写依据\s*[:：]\s*(.*)$')
SCORE = re.compile(r'[（(]\s*(?:满分|共|最高)?\s*\d+(?:\.\d+)?\s*分\s*[）)]\s*$')
PLACEHOLDER = re.compile(r'此处(?:列出|填写|补充)|^\[?待补|^\[?分项.{0,8}例如|'
                         r'^子系统[/／]模块[一二三四五六七八九十\d]+$|[（(]示例\d*[）)]|^[.…]+$')


def clean(title):
    return CONTROL.sub('', title.rstrip())


def label(row):
    return clean(row.get('ab_title', {}).get('display_title') or row['title'])


def key(title):
    return normalized(SCORE.sub('', ATTACHMENT_REFERENCE.sub('', split_sequence(clean(title))[1])))


def parse_json_response(text, *, allow_note_titles=False):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError('duplicate JSON keys')
        return result

    result = json.loads(text, object_pairs_hook=unique)
    parse_tree(result, allow_note_titles=allow_note_titles)
    return result


def parse_tree(data, *, allow_note_titles=False):
    if not isinstance(data, dict) or set(data) != {'status', 'nodes'}:
        raise ValueError('expected status and nodes')
    status, roots = data['status'], data['nodes']
    if status in ('empty', 'ambiguous') and roots == []:
        return status, None, {}
    if status != 'ok' or not isinstance(roots, list) or not roots:
        raise ValueError('expected a nonempty ok tree or an empty status result')
    basis = {}

    def visit(items, prefix=()):
        result = []
        for order, item in enumerate(items, 1):
            if (not isinstance(item, dict) or not {'title', 'children'} <= item.keys()
                    or item.keys() - {'title', 'children', 'writing_basis'}):
                raise ValueError('invalid directory node fields')
            title, children = item['title'], item['children']
            if not isinstance(title, str) or not isinstance(children, list):
                raise ValueError('invalid title or children type')
            title = clean(title.strip()).strip()
            note_title = NOTE.match(title) or title.startswith('| ')
            if title.splitlines() != [title] or title.startswith('```') or (note_title and not allow_note_titles):
                raise ValueError('expected a single directory title')
            notes = item.get('writing_basis', [])
            if not isinstance(notes, list) or any(not isinstance(note, str) or not note.strip() for note in notes):
                raise ValueError('writing_basis must contain nonempty strings')
            position = (*prefix, order)
            if notes:
                basis[position] = list(dict.fromkeys(note.strip() for note in notes))
            result.append(Heading(title, visit(children, position)))
        return result

    return status, Directory(visit(roots), []), basis


def render_version(version, *, fixed_forms=()):
    lines = []
    if fixed_forms:
        lines.append('下列固定技术表仅作位置参照，表单保留为空叶：' + '、'.join(fixed_forms))
    for path, row in headings(version['nodes']):
        indent = '  ' * (len(path) - 1)
        lines.append(indent + label(row))
        for note in row.get('writing_basis', ()):
            lines.append(indent + '编写依据：' + ' '.join(note.splitlines()))
    return '\n'.join(lines)


def basis_fields(basis, source):
    return {path: {'writing_basis': notes, 'writing_basis_sources': [source]}
            for path, notes in basis.items()}


def may_be_technical_column(title, records=()):
    return (not administrative_submission(title) and role(title) != 'nontechnical'
            and not material_only(title, records))


def explicit_names(text):
    names = set()
    for line in text.splitlines():
        line = re.sub(r'^\s*(?:(?:#{1,6}|[-*+])\s+)?', '', line).strip()
        marker, title, _ = split_sequence(line)
        title = title.rstrip('；;')
        if (2 <= len(title) <= 65 and not re.search(r'[。！？|；;]', title)
                and (marker or role(title) in {'technical', 'form'})
                and may_be_technical_column(title)):
            names.add(normalized(title))
    return names


def validate_stage(version, tree, basis, stage, a_names, sources, retained=(), step_source=None, *, a_material=''):
    old = version['nodes']
    by_id = {row['node_id']: row for row in old}
    children, by_key = defaultdict(list), defaultdict(list)
    note_bank = defaultdict(list)
    for row in old:
        children[row['parent_id']].append(row)
        by_key[key(label(row))].append(row)
        note_bank[row['node_id']].extend(row.get('writing_basis', ()))
    material_notes = defaultdict(list)
    for row in retained:
        material_notes[row['node_id']].append(row['text'])
    used, bindings, annotations = set(), [], {}
    parents, order_by_parent = {}, defaultdict(list)
    new = []
    a_text = normalized(a_material)
    records = [row for items in sources.values() for row in items]

    def locked(row):
        return (row.get('format_specified') or row.get('independent_form') or row.get('fixed_form_id') or
                row.get('ab_title', {}).get('formal_attachment') or
                not administrative_submission(label(row)) and
                (row.get('sequential_a_specified') or normalized(label(row)) in a_names))

    def named_in_a(title):
        name = normalized(split_sequence(title)[1])
        return name in a_names or len(name) >= 2 and name in a_text

    def match(node, siblings):
        title_key = key(node.title)
        available = [row for row in siblings if row['node_id'] not in used]
        candidates = [row for row in available if label(row) == node.title]
        if not candidates:
            candidates = [row for row in available if key(label(row)) == title_key]
        if not candidates:
            candidates = [row for row in by_key[title_key] if row['node_id'] not in used]
        if not candidates and stage == 'A' and named_in_a(node.title):
            candidates = [row for row in available if len(title_key) >= 4 and key(label(row)).startswith(title_key)]
        if not candidates and stage == 'POLISH':
            candidates = [row for row in available if len(title_key) >= 4 and (
                key(label(row)).startswith(title_key) and re.search(r'[（(]|须|应|需|提交|提供|填写|附公章|[。；]', label(row)) or
                re.sub(r'(.)\1', r'\1', key(label(row))) == title_key)]
        if len(candidates) > 1:
            raise ValueError(f'栏目身份不能唯一匹配 {node.title}')
        return candidates[0] if candidates else None

    def visit(nodes, parent=None, prefix=()):
        siblings = children[parent]
        counts = Counter(key(label(row)) for row in siblings)
        if any(n > 1 and n > counts[k] for k, n in Counter(key(node.title) for node in nodes).items()):
            raise ValueError('修订产生重复同级栏目')
        for order, node in enumerate(nodes, 1):
            position = (*prefix, order)
            row = match(node, siblings)
            notes = basis.get(position, [])
            fields = {}
            if row is None:
                node_id = position
                new.append(node.title)
                a_changed = True
            else:
                node_id = row['node_id']
                used.add(node_id)
                parents[node_id] = parent
                bindings.append({'node_id': node_id, 'position': list(position)})
                display = label(row)
                metadata = row.get('ab_title', {})
                confirmed_marker = metadata.get('original_list_marker', {}).get('marker')
                if (layout_key(node.title) == layout_key(display) or
                        layout_key(strip_display_sequence(node.title, confirmed_marker=confirmed_marker)) ==
                        layout_key(display)):
                    node.title = display
                a_changed = label(row) != node.title or row['parent_id'] != parent
                if locked(row) and label(row) != node.title:
                    raise ValueError(f'指定栏目被改名 {label(row)}')
                if row.get('fixed_form_id') and (node.children or row['parent_id'] != parent):
                    raise ValueError(f'固定表须原位保留为空叶 {label(row)}')
                if stage == 'B' and locked(row) and row['parent_id'] != parent:
                    raise ValueError(f'B 轮移动了指定栏目 {label(row)}')
                if parent == row['parent_id'] and (stage == 'POLISH' or locked(row)):
                    order_by_parent[parent].append(row['order'])
                notes = list(dict.fromkeys([*note_bank[node_id], *notes]))
                fields.update({k: row[k] for k in ('writing_basis_sources', 'sequential_a_specified', 'dimension') if k in row})
                if node.title == label(row) and not CONTROL.search(row['title']):
                    node.title = row['title']
            if (stage == 'A' and (normalized(split_sequence(node.title)[1]) in a_names or
                                 a_changed and named_in_a(node.title)) and may_be_technical_column(node.title, records)):
                fields['sequential_a_specified'] = True
            if notes:
                fields['writing_basis'] = notes
                if basis.get(position) and step_source:
                    fields['writing_basis_sources'] = list(dict.fromkeys([*fields.get('writing_basis_sources', ()), step_source]))
            if fields:
                annotations[position] = fields
            visit(node.children, node_id, position)

    visit(tree.roots)
    removed, examples = set(), set()
    output_notes = {row['node_id']: {normalized(note) for note in
                                   annotations.get(tuple(row['position']), {}).get('writing_basis', ())}
                    for row in bindings}
    for _, row in headings(old):
        node_id = row['node_id']
        if node_id in used:
            continue
        title = label(row)
        if PLACEHOLDER.search(title) or row['parent_id'] in examples:
            examples.add(node_id)
        if (stage != 'POLISH' or locked(row) or not (node_id in examples or
                role(title) in {'shell', 'nontechnical'} or administrative_submission(title) or
                COMMERCIAL.fullmatch(key(title)) or
                material_only(title, records) or row.get('dimension'))):
            raise ValueError(f'修订遗漏或无法唯一识别原栏目 {title}')
        owner = row['parent_id']
        while owner is not None and owner not in used:
            owner = by_id[owner]['parent_id']
        if any(normalized(note) not in output_notes.get(owner, ())
               for note in [*note_bank[node_id], *material_notes[node_id]]):
            raise ValueError(f'移出栏目时丢失编写依据 {title}')
        removed.add(node_id)
    if stage == 'A':
        if any(not named_in_a(title) for title in new):
            raise ValueError('A 轮新增栏目缺少可核对的指定名称')
    if stage == 'POLISH':
        if new:
            raise ValueError(f'润色轮新增或无法匹配栏目 {new[0]}')
        for node_id, parent in parents.items():
            expected = by_id[node_id]['parent_id']
            while expected in removed:
                expected = by_id[expected]['parent_id']
            if parent != expected:
                raise ValueError(f'润色轮移动了无关栏目 {label(by_id[node_id])}')
    if stage in {'B', 'POLISH'} and any(order != sorted(order) for order in order_by_parent.values()):
        raise ValueError('修订改变了应保留的同级顺序')
    return bindings, annotations
