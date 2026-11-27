"""Apply additions to the authoritative old tree, retaining its obligations."""
from collections import Counter, defaultdict
from copy import deepcopy

from bid_outline.model.directory_labels import label_key, normalized, semantic_key, without_attachment_reference
from bid_outline.model.text_directory import paths, render
from .directory_cleanup import DIVISION, NUMBERED, role
from .stage4_evidence import LIMIT


def merge_whole(previous, candidate, *, correspondences=(), proofs=(), conditional=(), removed_scope=(),
                transparent_scope=(), protected_forms=()):
    roots = deepcopy(previous)
    old = list(paths(roots))
    locations = defaultdict(list)
    for path, node in old:
        locations[label_key(node.title)].append(path)
    original = {id(node): path for path, node in old}
    echoed = {path for path, _ in paths(candidate)}
    proof_owners = defaultdict(set)
    def scope_key(path):
        return tuple(label_key(without_attachment_reference(NUMBERED.sub('', title))) for title in path)
    excluded = {scope_key(path) for path in removed_scope}
    transparent = {scope_key(path) for path in transparent_scope}
    forms = set(map(tuple, protected_forms))
    for evidence in proofs:
        if evidence['path']:
            proof_owners[label_key(evidence['proof'])].add(tuple(evidence['path']))
    touched, additions, pending = set(), [], []

    def walk(group, nodes, parent=(), candidate_parent=()):
        counts = Counter(semantic_key(node.title) for node in nodes)
        for incoming in nodes:
            sig = semantic_key(incoming.title)
            label = sig[0]
            path = (*parent, incoming.title)
            original_path = (*candidate_parent, incoming.title)
            if scope_key(original_path) in transparent:
                walk(group, incoming.children, parent, original_path)
                continue
            same = [node for node in group if semantic_key(node.title) == sig]
            if not same:
                aliases = [entry['a_path'] for entry in correspondences if label_key(entry['b_title']) == label]
                same = [node for node in group if [*parent, node.title] in aliases]
            if counts[sig] > 1 or len(same) > 1:
                pending.append({'path': path, 'reason': '同级栏目无法唯一对接'})
                continue
            if not same and not parent:
                divisions = [node for node in group if DIVISION.fullmatch(label_key(node.title)) and
                             sum(semantic_key(child.title) == sig for child in node.children) == 1]
                if len(divisions) == 1:
                    division, = divisions
                    walk(division.children, [incoming], (division.title,), candidate_parent)
                    continue
            if same:
                target = same[0]
                owners = proof_owners[label]
                if owners and (*parent, target.title) in echoed and not any(
                        parent[:len(p)] == p for p in owners):
                    pending.append({'path': path, 'reason': '已有证明归属待核，未扩大该分支'})
                    continue
                touched.add(id(target))
                if role(target.title) == 'form' or (*parent, target.title) in forms:
                    if incoming.children and render(incoming.children) != render(target.children):
                        pending.append({'path': (*parent, target.title), 'reason': '已有独立表单不扩写'})
                else:
                    walk(target.children, incoming.children, (*parent, target.title), original_path)
                continue
            kind = role(incoming.title)
            if kind == 'shell' or (kind == 'technical_container' and not parent and group and incoming.children):
                choices = [node for node in group if role(node.title) == 'technical_container']
                if choices:
                    options = [node for node in choices if {semantic_key(c.title) for c in node.children} &
                               {semantic_key(c.title) for c in incoming.children}]
                    if len(options) != 1:
                        pending.append({'path': path, 'reason': '技术容器无法唯一映射'})
                        continue
                    touched.add(id(options[0]))
                    walk(options[0].children, incoming.children, (options[0].title,), original_path)
                else:
                    walk(group, incoming.children, parent, original_path)
                continue
            owners = proof_owners[label]
            owner = next((p for p in owners if parent[:len(p)] == p), None)
            if owners and not owner:
                pending.append({'path': path, 'reason': '评分证明不属于此评分对象', 'owners': sorted(owners)})
                continue
            if kind == 'nontechnical':
                pending.append({'path': path, 'reason': '明确非技术栏目', **({'proof_owner': owner} if owner else {})})
                continue
            if scope_key(path) in excluded or scope_key(original_path) in excluded:
                pending.append({'path': path, 'reason': '技术范围阶段已明确剔除'})
                continue
            terms = {normalized(term) for term in LIMIT.findall(incoming.title)}
            scoped = [(scope, source) for scope, limits, source in conditional if terms & limits]
            if scoped and not any(normalized(scope) in normalized(' / '.join(path)) for scope, _ in scoped):
                pending.append({'path': path, 'reason': '定量时限需要保留原文适用范围',
                                'evidence': [source for _, source in scoped]})
                continue
            # Same titles under already identified parents can legitimately
            # occur in separate branches. If the candidate omits the old
            # location we cannot tell duplication from an attempted move.
            same_parent = [p for p in locations[label] if p[:-1] == parent]
            elsewhere = [p for p in locations[label] if p[:-1] != parent]
            if same_parent or (elsewhere and not owner and any(p not in echoed for p in elsewhere)) or (
                    owner and any(p[:len(owner)] == owner for p in elsewhere)):
                pending.append({'path': path, 'reason': '既有同名栏目位置或限定不同', 'previous_paths': locations[label]})
                continue
            shared = {semantic_key(c.title) for c in incoming.children}
            if shared and any(len(shared & {semantic_key(c.title) for c in n.children}) >= 2 for n in group):
                pending.append({'path': path, 'reason': '与既有栏目下级高度重合，改名关系未核实'})
                continue
            created = deepcopy(incoming)
            created.children = []
            group.append(created)
            locations[label].append(path)
            additions.append(path)
            if kind != 'form':
                walk(created.children, incoming.children, path, original_path)
            elif incoming.children:
                pending.append({'path': path, 'reason': '独立表单内容未自动扩写'})
    walk(roots, candidate)
    return roots, {'additions': additions, 'preserved': [p for ident, p in original.items() if ident not in touched],
                   'pending': pending}
