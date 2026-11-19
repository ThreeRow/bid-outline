"""Small, auditable repairs to the stage-four framework."""
from collections import Counter, defaultdict
from dataclasses import replace
import re

from bid_outline.model.directory_labels import fields, label_key, semantic_key
from bid_outline.model.text_directory import Heading, parse, paths


SHELL = re.compile(r'(?:(?:投标文件|响应文件|技术标|技术部分)?目录|附件)')
CONTAINER = re.compile(r'技术(?:标部分|标文件|部分|标|文件|响应文件)')
NONTECH = re.compile(r'投标函|响应函|开标(?:\(报价\))?一览表|(?:投标|响应)?(?:分项|明细)?报价(?:明细|一览)?表|'
    r'工程量清单报价表|投标保证金|(?:普通|一般)?资格证明(?:文件)?|营业执照|'
    r'(?:法人|法定代表人)(?:\(或单位负责人\))?授权书|商务(?:要求|条款|条件)?(?:响应及偏离|响应|偏离)表|'
    r'信用中国(?:网站截图)?|合同文本|投标人须知(?:前附表)?')
FORM = re.compile(r'(?:技术[^、，；]{0,20}(?:偏离|响应|对照)表|设备配置清单|供货一览表|标的[^、，；]{0,10}一览表)(?:\(不含报价\))?')
TECH = re.compile(r'技术|实施|施工|验收|培训|设备|售后|运维|配置|测试|交付|部署|项目(?:经理|团队|人员|配备)|检测|履约|联调|优于采购需求')
MIXED = re.compile(r'基本文件|商务|资格|资信|信用|合同|报价|开标|保证金|须知')
NUMBERED = re.compile(r'^\s*(?:[一二三四五六七八九十百]+[、．.]|[（(][一二三四五六七八九十百\d]+[）)]|'
    r'\d+(?:[.．]\d+)*[、．.)]|[a-zA-Z]\d+[、．.])\s*')


def role(title):
    key = label_key(title)
    if SHELL.fullmatch(key) and not fields(title).get('attachment_number'):
        return 'shell'
    if CONTAINER.fullmatch(key):
        return 'technical_container'
    if NONTECH.fullmatch(key):
        return 'nontechnical'
    if FORM.fullmatch(key):
        return 'form'
    if TECH.search(key) and (not MIXED.search(key) or '不含报价' in key):
        return 'technical'
    return 'ambiguous'


def matches(candidate, specified):
    a, b = semantic_key(candidate), semantic_key(specified)
    return a[0] == b[0] and all(not x or not y or x == y for x, y in zip(a[1:], b[1:]))


def wrapped(nodes, path=()):
    for node in nodes:
        if role(node.title) == 'shell':
            yield from wrapped(node.children, path)
        else:
            here = (*path, node.title)
            yield here, node
            yield from wrapped(node.children, here)


def format_basis(organized, originals):
    """Use A structure and literal source. Independently recover explicit lists."""
    lines = defaultdict(list)
    inventories, by_section, toc = [], defaultdict(list), []
    for source in originals:
        text = source['text']
        for index, raw in enumerate(text.splitlines(), 1):
            is_toc = bool(re.search(r'(?:\t+|\.{2,}|…{2,})\s*\d+\s*$', raw))
            line = re.sub(r'(?:\t+|\.{2,}|…{2,})\s*\d+\s*$', '', raw)
            title = NUMBERED.sub('', line).strip()
            if title:
                lines[label_key(title)].append({**source['source'], 'line': index, 'quote': raw, 'title': title})
            if is_toc and not source['source']['section_path'] and fields(title).get('attachment_number'):
                toc.append((title, source['source']['element_ids']))
            if m := re.fullmatch(r'([A-Za-z])(\d+)[、．.]\s*(.+)', line.strip()):
                by_section[tuple(source['source']['section_path'])].append((m[1], int(m[2]), title, source['source']['element_ids']))
        if sum(bool(NUMBERED.match(line)) for line in text.splitlines()) >= 2:
            inventories.append((text, source['source']['element_ids']))
    for section, listed in by_section.items():
        container = NUMBERED.sub('', section[-1]) if section else ''
        if role(container) == 'technical_container' and len(listed) >= 2 and len({letter for letter, _, _, _ in listed}) == 1:
            # Repeated representations of the same list can be deduplicated;
            # conflicting letters, numbers or labels are left unresolved.
            rows = list(dict.fromkeys((i, t) for _, i, t, _ in listed))
            if [i for i, _ in rows] == list(range(1, len(rows) + 1)):
                inventories.insert(0, ('\n'.join([container, *(f'  {t}' for _, t in rows)]),
                                       list(dict.fromkeys(e for _, _, _, ids in listed for e in ids))))
    if len(toc) >= 2:
        inventories.append(('\n'.join(title for title, _ in toc), list(dict.fromkeys(e for _, ids in toc for e in ids))))
    inventories.extend((item['text'], [item['artifact_id']]) for item in organized)
    result = []
    for text, basis in inventories:
        tree = parse(text, allow_flat=True)
        if tree.status != 'parse':
            continue
        local = []
        for path, _ in wrapped(tree.roots):
            title = path[-1]
            kind = role(title)
            if kind not in {'technical', 'form', 'technical_container'} and not any(
                    role(part) == 'technical_container' for part in path[:-1]):
                continue
            if kind == 'nontechnical':
                continue
            hits = [line for line in lines[label_key(title)] if matches(line['title'], title)]
            attachment = fields(title).get('attachment_number')
            indexed = [t for t, _ in toc if fields(t).get('attachment_number') == attachment]
            if attachment and indexed and not any(matches(t, title) for t in indexed):
                continue  # Contradictory labels cannot be restored from an unrelated mention.
            if len(path) > 1:
                scoped = [hit for hit in hits if any(label_key(NUMBERED.sub('', part)) == label_key(path[0])
                          for part in hit['section_path'])]
                if scoped:
                    hits = scoped
                elif role(title) == 'ambiguous':
                    continue  # A generic title elsewhere does not establish this path.
            if len({semantic_key(hit['title']) for hit in hits}) != 1:
                continue
            # A generated parent by itself is not format evidence for its children.
            if path[:-1] and not any(tuple(map(label_key, r['path'])) == tuple(map(label_key, path[:-1])) for r in local):
                continue
            local.append({'path': path, 'title': hits[0]['title'], 'sources': hits, 'basis': basis})
        result.append(local)
    return result


def repair_format(roots, inventories):
    changes, pending = [], []
    groups = defaultdict(list)
    for inventory in inventories:
        local = defaultdict(list)
        for record in inventory:
            local[tuple(map(label_key, record['path'][:-1]))].append(record)
        for parent, records in local.items():
            groups[parent].append(records)
    for parent, lists in groups.items():
        if not parent:
            nested_labels = {label_key(r['title']) for inventory in inventories for r in inventory
                             if len(r['path']) > 1 and not fields(r['title']).get('attachment_number')}
            lists = [[r for r in rs if label_key(r['title']) not in nested_labels or any(
                      matches(n.title, r['title']) for n in roots)] for rs in lists]
            if not any(lists):
                continue
        parent_matches = [n for p, n in wrapped(roots) if tuple(map(label_key, p)) == parent] if parent else []
        if parent and len(parent_matches) != 1:
            pending.append({'path': list(parent), 'reason': 'A 指定父级无法唯一定位'})
            continue
        group = parent_matches[0].children if parent else roots
        if not parent and len(roots) == 1 and role(roots[0].title) == 'shell':
            group = roots[0].children
        ordered = max(lists, key=len)
        keys = [semantic_key(r['title']) for r in ordered]
        if len(set(keys)) != len(keys) or any(
                any(a in keys and b in keys and keys.index(a) > keys.index(b)
                    for i, a in enumerate(other) for b in other[i+1:])
                for other in ([semantic_key(r['title']) for r in rs] for rs in lists)):
            pending.append({'path': list(parent), 'reason': 'A 同级顺序证据冲突'})
            continue
        extras = {semantic_key(r['title']): r for sequence in lists for r in sequence if semantic_key(r['title']) not in keys}
        pending.extend({'path': list(record['path']), 'reason': '不同 A 清单之间的同级位置未确定'}
                       for record in extras.values() if not any(matches(n.title, record['title']) for n in group))
        def find(record):
            found = [n for n in group if matches(n.title, record['title'])]
            return found[0] if len(found) == 1 and sum(matches(found[0].title, r['title']) for r in ordered) == 1 else None
        present = [n for r in ordered if (n := find(r)) is not None]
        slots = [i for i, n in enumerate(group) if any(n is x for x in present)]
        if any(group[i] is not node for i, node in zip(slots, present)):
            for i, node in zip(slots, present):
                group[i] = node
            changes.append({'action': 'restore_order', 'records': ordered})
        for i, record in enumerate(ordered):
            title = record['title']
            if node := find(record):
                if node.title != title and not any(v and not semantic_key(title)[j] for j, v in enumerate(semantic_key(node.title)[1:], 1)):
                    changes.append({'action': 'restore_title', 'before': node.title, 'record': record})
                    node.title = title
                continue
            if any(matches(n.title, title) for _, n in paths(roots)):
                pending.append({'path': list(record['path']), 'reason': 'A 栏目同名或位置不明'})
                continue
            left = next((find(r) for r in reversed(ordered[:i]) if find(r)), None)
            right = next((find(r) for r in ordered[i+1:] if find(r)), None)
            lo = group.index(left) + 1 if left else 0
            hi = group.index(right) if right else len(group)
            if lo == hi or (i == len(ordered) - 1 and left is not None and right is None):
                group.insert(lo, Heading(title))
                changes.append({'action': 'restore_missing', 'record': record})
            else:
                pending.append({'path': list(record['path']), 'reason': 'A 栏目插入位置不明确'})
    return changes, pending


def bound_formats(roots, inventories):
    result = []
    all_paths = [path for path, _ in wrapped(roots)]
    for path, _ in paths(roots):
        meaningful = tuple(t for t in path if role(t) != 'shell')
        matching = [r for group in inventories for r in group if len(r['path']) == len(meaningful) and
                    all(matches(a, b) for a, b in zip(meaningful, r['path']))]
        if matching and all(sum(len(p) == len(r['path']) and all(matches(a, b) for a, b in zip(p, r['path']))
                                for p in all_paths) == 1 for r in matching):
            result.append({'path': path, 'records': matching})
    return result


def clean_scope(roots, bindings):
    protected = {tuple(r['path']) for r in bindings}
    actions = []
    def guarded(node, path):
        return (path in protected or role(node.title) in {'technical', 'technical_container', 'form'} or
                any(guarded(n, (*path, n.title)) for n in node.children))
    def walk(nodes, parent=()):
        for node in nodes:
            path = (*parent, node.title)
            kind = role(node.title)
            if kind == 'nontechnical' and not guarded(node, path):
                actions.append({'path': list(path), 'action': '剔除', 'actor': 'program'})
                continue
            children = node.children if kind == 'form' else list(walk(node.children, path))
            if kind == 'shell' and path not in protected:
                actions.append({'path': list(path), 'action': '提升子项', 'actor': 'program'})
                yield from children
            else:
                yield replace(node, children=children)
    def visible(nodes):
        for node in nodes:
            if role(node.title) == 'technical_container' and node.children and not any(
                    node.title in binding for binding in protected):
                actions.append({'path': [node.title], 'action': '提升子项', 'actor': 'program', 'reason': '未指定的技术展示容器'})
                yield from node.children
            else:
                yield node
    return list(visible(walk(roots))), actions
