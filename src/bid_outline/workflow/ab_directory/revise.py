"""Build localized revision prompts and check the returned full tree."""

from collections import defaultdict
from itertools import count

from bid_outline.model.text_directory import Directory, Heading

from .review import ORGANIZED_LABELS, json_object, title


def check_title(value):
    if (not isinstance(value, str) or not value or value != value.strip()
            or value.splitlines() != [value] or value.startswith(('| ', '```'))):
        raise ValueError('expected a single nonempty directory title')
    return value


class RevisionPlan:
    def __init__(self, context, version, confirmed, dimensions):
        if (not isinstance(confirmed, dict) or set(confirmed) != {'version', 'edits'}
                or confirmed['version'] != version or not isinstance(confirmed['edits'], list)):
            raise ValueError('confirmations must name the exact candidate version and provide edits')
        self.context = context
        self.original = {row['node_id']: row for row in context.rows}
        self.parents = {node: row['parent_id'] for node, row in self.original.items()}
        self.labels = {node: title(row) for node, row in self.original.items()}
        self.children = defaultdict(list)
        for node, parent in self.parents.items():
            self.children[parent].append(node)
        self.notes = defaultdict(list)
        self.supplement = {}
        self.retained = []
        self.changes = []
        self.issue_refs = set()
        self.available_issues = {f'{dimension}:{index}'
                                 for dimension, report in dimensions.items()
                                 for index, _ in enumerate(report['issues'], 1)}
        self.add_ids = count(1)
        evidence = {record['evidence_id']: alias for alias, record in context.evidence.items()}
        for item in confirmed['edits']:
            self.prepare(item, evidence)
        if not self.children[None]:
            raise ValueError('confirmed edits would remove the entire directory')
        for item in [*context.retained, *self.retained]:
            if node := item.get('node_id'):
                if node not in self.parents:
                    raise ValueError('a retained writing requirement would lose its owner')
        for node, row in self.original.items():
            if row.get('fixed_form_id') and (node not in self.parents or self.children[node]):
                raise ValueError('a restored fixed form must remain a leaf')

    def prepare(self, item, evidence):
        if not isinstance(item, dict):
            raise ValueError('each confirmed edit must be an object')
        action = item.get('action')
        fields = {'add': {'parent', 'after', 'title'}, 'move': {'node', 'parent', 'after'},
                  'rename': {'node', 'title'}, 'remove': {'node'}, 'lift': {'node'}, 'retain': {'node'}}
        if (not isinstance(action, str) or action not in fields
                or set(item) - {'issues'} != {'action', 'basis', *fields[action]}):
            raise ValueError('invalid confirmed edit fields')
        refs = item.get('issues', [])
        if not isinstance(refs, list) or not all(isinstance(ref, str) and ref in self.available_issues for ref in refs):
            raise ValueError('confirmed edit references an unknown Review issue')
        self.issue_refs.update(refs)
        citations = self.citations(item['basis'], evidence)
        if action == 'retain':
            node = self.node(item['node'])
            self.retained.extend({'node_id': node, **citation} for citation in citations)
            return
        node = self.node(item['node']) if 'node' in item else None
        attachment = node
        if action in {'add', 'move'}:
            parent, after = self.node(item['parent'], root=True), self.node(item['after'], root=True)
            if after == node and after is not None:
                raise ValueError('a node cannot follow itself')
            for target in (parent, after):
                if target and len(self.context.path_ids[self.context.paths[target]]) != 1:
                    raise ValueError('destination title path is ambiguous')
            if after is not None and self.parents[after] != parent:
                raise ValueError('the preceding item must be a child of the destination parent')
            siblings = self.children[parent]
            if parent is None:
                place = '作为一级栏目，直接放入顶层 nodes 数组'
            else:
                place = f'作为「{self.context.path_text(parent)}」的直接子栏目'
            if after:
                place += f'，与「{self.context.path_text(after)}」同级并紧跟其后'
            else:
                first = next((sibling for sibling in siblings if sibling != node), None)
                place += '，置于该层的首位'
                if first is not None:
                    place += f'，与「{self.labels[first]}」同级并排在它之前'
            if action == 'move':
                ancestor = parent
                while ancestor is not None:
                    if ancestor == node:
                        raise ValueError('cannot move a node under itself or a descendant')
                    ancestor = self.parents[ancestor]
                self.children[self.parents[node]].remove(node)
                instruction = f'移动此栏目及其子树，{place}。'
            else:
                attachment = parent
                node = f'new:{next(self.add_ids)}'
                self.labels[node] = check_title(item['title'])
                instruction = f'补入栏目「{self.labels[node]}」，{place}。'
            siblings.insert(siblings.index(after) + 1 if after else 0, node)
            self.parents[node] = parent
        elif action == 'rename':
            self.labels[node] = check_title(item['title'])
            instruction = f'将此栏目改名为「{self.labels[node]}」。'
        else:
            parent = self.parents.pop(node)
            siblings = self.children[parent]
            index = siblings.index(node)
            children = self.children.pop(node, [])
            if action == 'remove' and children:
                raise ValueError('remove requires a leaf; explicitly lift or move its children first')
            for child in children:
                self.parents[child] = parent
            siblings[index:index + 1] = children
            instruction = ('移出此标题，将其下直接子栏目按原顺序提升到此处。' if action == 'lift'
                           else '移出此目录节点。')
        self.notes[attachment].append((instruction, citations))
        self.changes.append({**item, 'node_id': node, 'resolved_basis': citations})

    def node(self, location, *, root=False):
        if root and location is None:
            return None
        if not isinstance(location, str):
            raise ValueError('expected a candidate node reference')
        node = self.context.resolve(location)
        if node not in self.parents:
            raise ValueError('edit target is absent from the current revision plan')
        return node

    def citations(self, basis, evidence):
        if not isinstance(basis, list) or not basis:
            raise ValueError('each confirmed edit requires at least one source excerpt')
        result = []
        for citation in basis:
            if not isinstance(citation, dict) or set(citation) != {'ref', 'quote'}:
                raise ValueError('basis entries require ref and quote')
            ref, quote = citation['ref'], citation['quote']
            if not isinstance(ref, str) or not isinstance(quote, str) or not quote.strip():
                raise ValueError('basis requires a nonempty reference and quote')
            if ref == 'D':
                documents, source = [self.context.draft], {'draft': True}
            elif ref in self.context.organized:
                documents, source = [self.context.organized[ref]], {'organized': ref}
            else:
                alias = evidence.get(ref, ref)
                if alias not in self.context.evidence:
                    raise ValueError('unknown original source reference')
                record = self.context.evidence[alias]
                documents = [record['text'], *record.get('context', ())]
                source = {'evidence_id': record['evidence_id'], 'source': record['source']}
                ref = alias
            if not any(quote in text for text in documents):
                raise ValueError('confirmed quote is absent from its source')
            result.append({'ref': ref, 'text': quote, **source})
        return result

    def material(self):
        lines = ['【带批注的候选目录】']

        def notes(node, indent):
            for instruction, citations in self.notes[node]:
                tag = '修订' if node else '一级栏目修订'
                lines.append(f'{indent}| {tag}：{instruction}')
                for citation in citations:
                    quote = '\n'.join(citation['text'].splitlines())
                    if citation.get('draft'):
                        source = '转换前的目录草稿'
                    elif category := citation.get('organized'):
                        source = ORGANIZED_LABELS[category]
                    else:
                        origin = citation['source']
                        source = ' / '.join(origin.get('section_path', ())) or '招标原文'
                        if origin.get('row') is not None:
                            source += f' 行 {origin["row"]}'
                        if len(quote) > 120 or '\n' in quote:
                            lines.append(f'{indent}| 依据：见【原文补充】中的{source}。')
                            record = self.context.evidence[citation['ref']]
                            self.supplement[citation['ref']] = '\n'.join(
                                dict.fromkeys([source, *record.get('context', ()), record['text']]))
                            continue
                    lines.extend(f'{indent}| 依据：{source}「{line}」' for line in quote.splitlines())

        notes(None, '')
        for node, row in self.original.items():
            indent = '  ' * (len(self.context.paths[node]) - 1)
            lines.append(indent + title(row))
            notes(node, indent)
        excerpts = self.supplement.values()
        return '\n'.join(lines) + ('\n\n【原文补充】\n' + '\n\n'.join(excerpts) if excerpts else '')

    def verify(self, text):
        bindings = []

        def compare(rows, parent=None, prefix=()):
            expected = self.children[parent]
            if len(rows) != len(expected):
                raise ValueError(f'wrong number of child nodes at {prefix or "root"}')
            roots = []
            for order, (output, node) in enumerate(zip(rows, expected), 1):
                position = (*prefix, order)
                if not isinstance(output, dict) or set(output) != {'title', 'children'}:
                    raise ValueError(f'invalid node object at {position}')
                if check_title(output['title']) != self.labels[node]:
                    raise ValueError(f'missing or unexpected title at {position}: expected {self.labels[node]}')
                if not isinstance(output['children'], list):
                    raise ValueError(f'children must be an array at {position}')
                old = self.original.get(node)
                label = output['title']
                if old:
                    if label == title(old):
                        label = old['title']
                    bindings.append({'position': list(position), 'node_id': node})
                roots.append(Heading(label, compare(output['children'], node, position)))
            return roots

        return Directory(compare(json_object(text, 'nodes')), []), bindings
