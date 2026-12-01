"""Associate revisions with existing nodes and record their differences."""
from collections import Counter, defaultdict
import re

from bid_outline.model.directory_labels import normalized
from bid_outline.model.markdown_writeup import headings
from bid_outline.workflow.deviation_forms import PACKAGE

from .sequential_draft import layout_key
from .sequential_tree import basis_fields, clean, label
from .structure import _unwrap
from .titles import CHAPTER_REFERENCE, strip_display_sequence


CHAPTER_PREFIX = re.compile(r'^第[一二三四五六七八九十百\d]+章\s+')
PACKAGE_NUMBER = re.compile(r'\((?:分包号|采购包号|包号|标段号):([^()]+)\)')


def reference_key(title):
    title = layout_key(_unwrap(clean(title).strip())).casefold()
    if not CHAPTER_REFERENCE.match(title):
        title = CHAPTER_PREFIX.sub('', title)
    return _unwrap(strip_display_sequence(title))


def specified_paths(version, a_names):
    """Find identified A headings and forms already present in the current directory."""
    outline = headings([{**row, 'title': label(row)} for row in version['nodes']])
    counts = Counter(tuple(map(reference_key, path)) for path, _ in outline)
    specified = []
    for path, row in outline:
        if row.get('hide_in_directory'):
            continue
        identified = (normalized(path[-1]) in a_names or row.get('format_specified') or
                      row.get('ab_title', {}).get('attachment_evidence_id'))
        if row.get('fixed_form_id') or (identified and counts[tuple(map(reference_key, path))] == 1):
            specified.append(list(path))
    return specified


def package_scope(path):
    text = layout_key('/'.join(path)).casefold()
    return frozenset([*PACKAGE.findall(text), *PACKAGE_NUMBER.findall(text)])


def candidate_paths(nodes, titles=(), position=()):
    for order, node in enumerate(nodes, 1):
        path = (*titles, node.title)
        offset = (*position, order)
        yield offset, path, node
        yield from candidate_paths(node.children, path, offset)


def associate_revision(version, tree, basis, source, specified_paths):
    """Inherit metadata only where the parent and title or a unique scoped move identify a node."""
    old_paths, siblings, by_title = {}, defaultdict(list), defaultdict(list)
    for path, row in headings(version['nodes']):
        node_id = row['node_id']
        signature = reference_key(label(row)), package_scope(path)
        old_paths[node_id] = path
        siblings[row['parent_id'], signature].append(row)
        by_title[signature].append(row)

    candidates = list(candidate_paths(tree.roots))
    signatures = {offset: (reference_key(path[-1]), package_scope(path)) for offset, path, _ in candidates}
    counts = Counter(signatures.values())
    sibling_counts = Counter((offset[:-1], signatures[offset]) for offset, _, _ in candidates)
    bindings, used, accepted = [], set(), {(): None}
    new_fields = basis_fields(basis, source)
    audit = {'added': [], 'removed_or_unmatched': [], 'moved': [], 'same_parent_order_changed': [],
             'ambiguous_identity': [], 'unbound_writing_basis': []}
    old_order, candidate_names = defaultdict(list), defaultdict(list)
    for offset, path, node in candidates:
        parent_position = offset[:-1]
        parent = accepted.get(parent_position)
        signature = signatures[offset]
        candidate_names[signature[0]].append(path)
        local = siblings[parent, signature] if parent_position in accepted else []
        global_rows = by_title[signature]
        chosen = None
        if len(local) == 1 and sibling_counts[parent_position, signature] == 1:
            chosen = local[0]
        elif not local and len(global_rows) == 1 and counts[signature] == 1:
            chosen = global_rows[0]
        if chosen is None or chosen['node_id'] in used:
            audit['added'].append({'path': list(path)})
            if global_rows or sibling_counts[parent_position, signature] > 1:
                audit['ambiguous_identity'].append({'path': list(path),
                                                    'old_node_ids': [row['node_id'] for row in global_rows]})
            continue

        node_id = accepted[offset] = chosen['node_id']
        used.add(node_id)
        bindings.append({'position': list(offset), 'node_id': node_id})
        if parent_position not in accepted or chosen['parent_id'] != parent:
            audit['moved'].append({'node_id': node_id, 'before': list(old_paths[node_id]), 'after': list(path),
                                   'fixed_form': bool(chosen.get('fixed_form_id'))})
        else:
            old_order[parent].append((chosen['order'], node_id))
        # Preserve the established title when the only change was its display prefix.
        if reference_key(node.title) == reference_key(label(chosen)):
            node.title = chosen['title']
        fields = new_fields.setdefault(offset, {})
        notes = list(dict.fromkeys([*chosen.get('writing_basis', ()), *fields.get('writing_basis', ())]))
        if notes:
            fields['writing_basis'] = notes
            fields['writing_basis_sources'] = list(dict.fromkeys([
                *chosen.get('writing_basis_sources', ()), *fields.get('writing_basis_sources', ())]))
        for name in ('sequential_a_specified', 'dimension'):
            if name in chosen:
                fields[name] = chosen[name]

    for parent, order in old_order.items():
        if order != sorted(order):
            audit['same_parent_order_changed'].append({'parent_id': parent, 'node_ids': [node for _, node in order]})
    for row in version['nodes']:
        node_id = row['node_id']
        if node_id not in used:
            path = list(old_paths[node_id])
            audit['removed_or_unmatched'].append({'node_id': node_id, 'path': path,
                                                  'fixed_form': bool(row.get('fixed_form_id'))})
            if notes := row.get('writing_basis'):
                audit['unbound_writing_basis'].append({'node_id': node_id, 'path': path, 'writing_basis': notes,
                                                       'writing_basis_sources': row.get('writing_basis_sources', [])})
    audit['specified_path_differences'] = []
    for path in specified_paths:
        label_path = tuple(map(reference_key, path))
        matches = candidate_names[label_path[-1]]
        if not any(tuple(map(reference_key, other)) == label_path for other in matches):
            audit['specified_path_differences'].append({'reference_path': path,
                                                        'candidate_paths': [list(other) for other in matches]})
    return bindings, new_fields, audit
