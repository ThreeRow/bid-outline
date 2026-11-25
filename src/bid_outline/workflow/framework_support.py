"""Small, auditable repairs to the stage-four framework."""
from collections import Counter, defaultdict
import re

from bid_outline.model.directory_labels import fields, label_key, semantic_key
from bid_outline.model.text_directory import Heading, parse, paths
from .directory_cleanup import NUMBERED, a_directory_scope, role
from .directory_cleanup import clean_scope as clean_scope, excluded_scope_paths as excluded_scope_paths


A_FORMAT_SECTION = re.compile(r'(?:(?:投标|响应)文件(?:的)?(?:技术部分)?(?:格式|模板)|'
                              r'技术(?:标部分|标|部分|文件)(?:格式|模板)?|基本目录)$')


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
        raw_lines = text.splitlines()
        nonempty = [line for line in raw_lines if line.strip()]
        if (any(A_FORMAT_SECTION.search(label_key(part)) for part in source['source']['section_path'])
                and len(nonempty) >= 2 and all(NUMBERED.match(line) and not re.search(r'[。；;]', line)
                                               for line in nonempty)):
            inventories.append((text, source['source']['element_ids'], None))
        # A mandatory list embedded in a form can enumerate peer headings.
        # A fresh 1..N run ends at the first non-list line; ordinary numbered
        # prose elsewhere in the same form does not establish directory edges.
        for i, raw in enumerate(raw_lines):
            if not re.search(r'(?:投标|响应)文件的技术部分中?(?:必须|应当|应)包括的内容|技术(?:标|文件|部分)(?:中)?(?:必须|应当|应)包括(?:的内容)?', raw):
                continue
            start = i + 1
            while start < len(raw_lines) and (not raw_lines[start].strip() or raw_lines[start].strip() in {'说明与要求：', '编列内容：'}):
                start += 1
            titles = []
            for line in raw_lines[start:]:
                row = re.fullmatch(r'\s*(\d+)[.、．)）]\s*([^。；;：:\n]{2,80})', line)
                if not row or int(row[1]) != len(titles) + 1:
                    break
                titles.append(row[2].strip())
            if len(titles) >= 2:
                inventories.append(('\n'.join(titles), source['source']['element_ids'], 'explicit_peers'))
    for section, listed in by_section.items():
        container = NUMBERED.sub('', section[-1]) if section else ''
        if role(container) == 'technical_container' and len(listed) >= 2 and len({letter for letter, _, _, _ in listed}) == 1:
            # Repeated representations of the same list can be deduplicated;
            # conflicting letters, numbers or labels are left unresolved.
            rows = list(dict.fromkeys((i, t) for _, i, t, _ in listed))
            if [i for i, _ in rows] == list(range(1, len(rows) + 1)):
                inventories.insert(0, ('\n'.join([container, *(f'  {t}' for _, t in rows)]),
                                       list(dict.fromkeys(e for _, _, _, ids in listed for e in ids)), 'section_list'))
    if len(toc) >= 2:
        inventories.append(('\n'.join(title for title, _ in toc), list(dict.fromkeys(e for _, ids in toc for e in ids)), None))
    inventories.extend((item['text'], [item['artifact_id']], None) for item in organized)
    result = []
    for text, basis, structure in inventories:
        tree = parse(text, allow_flat=True)
        if tree.status != 'parse':
            continue
        local = []
        scoped_roots, _ = a_directory_scope(tree.roots, originals)
        for path, _ in wrapped(scoped_roots):
            title = path[-1]
            kind = role(title)
            if not structure and kind not in {'technical', 'form', 'technical_container'} and not any(
                    role(part) == 'technical_container' for part in path[:-1]):
                continue
            if kind == 'nontechnical':
                continue
            hits = [line for line in lines[label_key(title)] if matches(line['title'], title)]
            if structure == 'explicit_peers' or (structure and len(path) > 1):
                hits = [line for line in hits if set(line['element_ids']).intersection(basis)]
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
            local.append({'path': path, 'title': hits[0]['title'], 'sources': hits, 'basis': basis,
                          'structure': structure})
        result.append(local)
    strong = [r for group in result for r in group if r['structure']]
    return [[r for r in group if r['structure'] or not any(
        semantic_key(r['title']) == semantic_key(s['title']) and r['path'] != s['path'] and
        any(set(hit['element_ids']).intersection(s['basis']) for hit in r['sources']) for s in strong)] for group in result]


def restore_source_positions(roots, inventories):
    """Only invert a flattened child or a peer misread as its sibling's child."""
    changes = []
    strong = [r for group in inventories for r in group if r.get('structure')]
    for record in sorted(strong, key=lambda r: len(r['path'])):
        wanted = tuple(record['path'])
        conflicting = {tuple(map(semantic_key, r['path'])) for group in inventories for r in group
                       if matches(r['title'], record['title'])}
        if len(conflicting) != 1:
            continue
        positions = list(wrapped(roots))
        same = [(path, node) for path, node in positions if semantic_key(node.title) == semantic_key(record['title'])]
        parents = [node for path, node in positions if tuple(map(semantic_key, path)) == tuple(map(semantic_key, wanted[:-1]))]
        if len(same) != 1 or (wanted[:-1] and len(parents) != 1):
            continue
        old, node = same[0]
        if tuple(map(semantic_key, old)) == tuple(map(semantic_key, wanted)):
            continue
        if record['structure'] == 'section_list':
            if len(wanted) < 2 or tuple(map(semantic_key, old[:-1])) != tuple(map(semantic_key, wanted[:-2])):
                continue
        elif len(old) != 2 or not any(r['structure'] == 'explicit_peers' and r['basis'] == record['basis']
                                    and matches(old[0], r['title']) for r in strong):
            continue
        def owner(group, target_node):
            for child in group:
                if child is target_node:
                    return group
                found = owner(child.children, target_node)
                if found is not None:
                    return found
            return None
        peer = [n for path, n in positions if len(path) == 1 and semantic_key(path[0]) == semantic_key(old[0])]
        if not parents and len(peer) != 1:
            continue
        # Keep any physical display wrapper until scope cleanup.
        target = parents[0].children if parents else owner(roots, peer[0])
        if any(matches(child.title, node.title) for child in target):
            continue
        group = owner(roots, node)
        group[:] = [child for child in group if child is not node]
        target.append(node)
        changes.append({'action': 'restore_parent', 'before': old, 'after': wanted, 'record': record})
    return changes


def repair_format(roots, inventories):
    changes, pending = restore_source_positions(roots, inventories), []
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
            logical = [p for p, n in wrapped(roots) if matches(n.title, title)]
            if len(logical) == 1 and tuple(map(label_key, logical[0][:-1])) == parent:
                continue  # The path is correct once its display-only wrapper is removed.
            if logical:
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
