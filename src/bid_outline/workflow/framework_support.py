"""Small, auditable repairs to the stage-four framework."""
from collections import Counter, defaultdict
import re

from bid_outline.model.directory_labels import fields, label_key, semantic_key, without_attachment_reference
from bid_outline.model.text_directory import Heading, parse, paths
from .directory_cleanup import (
    DIVISION, NUMBERED, a_directory_scope, attachment_lines, display_wrapper, is_form, material_only, role,
)
from .directory_cleanup import clean_scope as clean_scope, excluded_scope_paths as excluded_scope_paths


A_FORMAT_SECTION = re.compile(r'(?:(?:投标|响应)文件(?:的)?(?:技术部分|内容及)?(?:格式|模板)|'
                              r'技术(?:标部分|标|部分|文件)(?:格式|模板)?|基本目录|(?:第[一二三四五六七八九十\d]+章)?附件)$')
PERSONNEL_LIST = re.compile(r'(?:投标人(?:拟投入本项目的)?)?项目组成员员?情况一览表')
PEER = re.compile(r'^\s*([一二三四五六七八九十百]+|\d+)\s*[、．.]\s*(.+?)\s*$')


def peer_label(title):
    return label_key(re.sub(r'[（(]格式(?:附后|另附)[）)]$', '', NUMBERED.sub('', title)).strip('。；;'))


def numbered_peers(originals):
    groups = defaultdict(dict)
    for record in originals:
        source = record['source']
        section = tuple(source.get('section_path', ()))
        if not section or not A_FORMAT_SECTION.search(label_key(section[-1])):
            continue
        for line in record['text'].splitlines():
            if (row := PEER.fullmatch(line)) and not re.search(r'[。；;]|[.．]\d', row[2]):
                groups[section].setdefault(row[1], {}).setdefault(peer_label(row[2]), (row[2], source))
    return [items for group in groups.values() if len(group) >= 2 and all(len(v) == 1 for v in group.values())
            if (items := {number: next(iter(by_title.values())) for number, by_title in group.items()})]


def annex_peers(originals):
    groups = defaultdict(dict)
    for record in originals:
        source = record['source']
        scope = next((part for part in source['section_path'] if A_FORMAT_SECTION.search(label_key(part))), None)
        if not scope:
            continue
        for line in attachment_lines(record['text']):
            title = re.sub(r'^[★▲※*]\s*', '', line.strip())
            if not re.fullmatch(r'附件\s*\d+(?:[-－]\d+)*[：:、.\s]+\s*[^。；;！？\n]{2,60}', title):
                continue
            number = fields(title)['attachment_number']
            key = tuple(number.split('-')[:-1])
            group = groups[scope, key]
            identity = label_key(title)
            ref = {**source, 'quote': line.strip(), 'title': title}
            group.setdefault(number, {}).setdefault(identity, ref)
    return [peers for group in groups.values()
            if len(peers := [next(iter(row.values())) for row in group.values() if len(row) == 1]) >= 2]


def restore_annex_positions(roots, originals):
    """Keep standalone source templates as siblings on the A side."""
    changes = []
    for group in annex_peers(originals):
        current = list(paths(roots))
        declared = {fields(ref['title'])['attachment_number'] for ref in group}
        anchors = [node for _, node in current if fields(node.title).get('attachment_number') in declared]
        if not anchors:
            continue
        siblings = roots[0].children if len(roots) == 1 and display_wrapper(roots[0].title, roots[0].children, originals) else roots
        owners = {id(child): parent.children for _, parent in current for child in parent.children}
        ordered = []
        for ref in group:
            title = ref['title']
            if role(title) == 'nontechnical' or material_only(title, originals, a_format=True):
                continue
            candidates = [(path, node) for path, node in current if matches(node.title, title)]
            if len(candidates) == 1:
                path, node = candidates[0]
                holder = owners.get(id(node), roots)
                if holder is not siblings and not any(
                        matches(part, peer['title']) for part in path[:-1] for peer in group):
                    continue
                if holder is not siblings or node.title != title:
                    changes.append({'action': 'restore_annex_position', 'before': path, 'record': ref})
                if holder is not siblings:
                    holder[:] = [child for child in holder if child is not node]
                node.title = title
                ordered.append(node)
            elif not candidates and not fields(title).get('condition') and (
                    role(title) in {'technical', 'form'} or is_form(title, originals)):
                ordered.append(Heading(title))
                changes.append({'action': 'restore_missing_annex', 'record': ref})
        present = {id(node) for node in ordered}
        slots = [i for i, node in enumerate(siblings) if id(node) in present]
        if slots:
            if any(siblings[i] is not node for i, node in zip(slots, ordered)):
                changes.append({'action': 'restore_annex_order', 'records': group})
            for i, node in zip(slots, ordered):
                siblings[i] = node
            siblings[slots[-1] + 1:slots[-1] + 1] = ordered[len(slots):]
    return changes


def restore_numbered_peers(roots, originals):
    """Undo chains of source-confirmed peers before removing their false parents."""
    evidence = numbered_peers(originals)
    changes = []

    def index(node, siblings):
        marker = PEER.fullmatch(node.title)
        label = peer_label(marker[2] if marker else node.title)
        matches = [i for i, (number, (title, _)) in enumerate(siblings.items())
                   if (not marker or number == marker[1]) and peer_label(title) == label]
        return matches[0] if len(matches) == 1 else None

    def repair(nodes, parent=()):
        updated = []
        for node in nodes:
            path = (*parent, node.title)
            repair(node.children, path)
            updated.append(node)
            following = []
            for child in node.children:
                matches = [(group, j) for group in evidence if (i := index(node, group)) is not None and
                           (j := index(child, group)) is not None and i < j]
                if len(matches) != 1:
                    following.append(child)
                    continue
                group, position = matches[0]
                row = list(group.values())[position]
                changes.append({'path': [*path, child.title], 'new_path': [*parent, child.title],
                                'source': row[1], 'reason': '恢复原文编号清单中的同级栏目'})
                updated.append(child)
            node.children = following
        nodes[:] = updated

    repair(roots)
    return changes


def matches(candidate, specified):
    a, b = (semantic_key(without_attachment_reference(NUMBERED.sub('', title))) for title in (candidate, specified))
    same_title = a[0] == b[0] or bool(PERSONNEL_LIST.fullmatch(a[0]) and PERSONNEL_LIST.fullmatch(b[0]))
    return same_title and all(not x or not y or x == y for x, y in zip(a[1:], b[1:]))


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
                if PERSONNEL_LIST.fullmatch(label_key(title.rstrip('；;。'))):
                    lines['项目组成员员情况一览表'].append({**source['source'], 'line': index, 'quote': raw,
                                                         'title': title.rstrip('；;。')})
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
            if not structure and kind not in {'technical', 'form', 'technical_container'} and not is_form(title, originals) and not any(
                    role(part) == 'technical_container' for part in path[:-1]):
                continue
            if kind == 'nontechnical':
                continue
            key = '项目组成员员情况一览表' if PERSONNEL_LIST.fullmatch(label_key(title)) else label_key(title)
            hits = [line for line in lines[key] if matches(line['title'], title)]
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
    # A listed personnel form is defined by the named submission and its
    # fields, even if an A draft has omitted the heading.
    for group in numbered_peers(originals):
        if any(title == '项目组人员' and is_form(title, originals) for title, _ in group.values()):
            result.append([{'path': [title], 'title': title, 'sources': [{**source, 'quote': title, 'title': title}],
                            'basis': source['element_ids'], 'structure': 'explicit_peers'}
                           for title, source in group.values() if role(title) == 'technical' or is_form(title, originals)])
    named_personnel = lines['项目组成员员情况一览表']
    if len({label_key(hit['title']) for hit in named_personnel}) == 1:
        hit = named_personnel[0]
        if NUMBERED.match(hit['quote']):
            result.append([{'path': [hit['title']], 'title': hit['title'], 'sources': named_personnel,
                            'basis': hit['element_ids'], 'structure': 'explicit_peers'}])
    organized_titles = [node.title for item in organized for _, node in paths(parse(item['text'], allow_flat=True).roots)]
    for group in annex_peers(originals):
        if any(fields(title).get('attachment_number') and matches(title, ref['title'])
               for title in organized_titles for ref in group):
            result.append([{'path': [ref['title']], 'title': ref['title'], 'sources': [ref],
                            'basis': ref['element_ids'], 'structure': 'annex_peers'}
                           for ref in group if role(ref['title']) != 'nontechnical' and
                           not material_only(ref['title'], originals, a_format=True) and (
                               role(ref['title']) in {'technical', 'form'} or is_form(ref['title'], originals)
                               or any(matches(title, ref['title']) for title in organized_titles))])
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
    def matches_path(path, record):
        wanted = record['path']
        if len(wanted) == len(path) and all(matches(a, b) for a, b in zip(path, wanted)):
            return True
        if path and record.get('structure') == 'section_list' and len(wanted) == len(path) + 1:
            return role(wanted[0]) == 'technical_container' and all(matches(a, b) for a, b in zip(path, wanted[1:]))
        return (len(path) == 2 and len(wanted) == 1 and record.get('structure') in {'explicit_peers', 'annex_peers'} and
                DIVISION.fullmatch(label_key(NUMBERED.sub('', path[0]))) is not None and matches(path[1], wanted[0]))
    for path, _ in paths(roots):
        meaningful = tuple(t for t in path if role(t) != 'shell')
        matching = [r for group in inventories for r in group if matches_path(meaningful, r) and
                    sum(matches_path(p, r) for p in all_paths) == 1]
        if matching:
            result.append({'path': path, 'records': matching})
    return result
