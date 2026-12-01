"""Use immutable evidence and node IDs to version edits on the A/B/C tree."""

import json

from bid_outline.export.markdown import write_atomic
from bid_outline.model.text_directory import Directory, Heading, render
from bid_outline.storage.directory_history import identity

from .fixed_forms import restore
from .titles import title_annotations

STREAM = 'ab_directory'


def _positions(version):
    nodes, paths, orders = {}, {None: []}, {None: []}
    for node in version['nodes']:
        node_id, parent = node['node_id'], node['parent_id']
        paths[node_id] = [*paths[parent], node['title']]
        orders[node_id] = [*orders[parent], node['order']]
        nodes[node_id] = {'path': paths[node_id], 'position': orders[node_id], 'parent_id': parent}
    return nodes


class DirectoryVersions:
    def __init__(self, history, evidence_artifact_id, *, preserve_chapter_references=False):
        self.history = history
        self.artifacts = history.artifacts
        self.evidence_artifact_id = evidence_artifact_id
        self.preserve_chapter_references = preserve_chapter_references
        catalog = self.artifacts.envelope(evidence_artifact_id)
        if catalog['kind'] != 'ab_source_evidence':
            raise ValueError('expected an A/B/C source evidence artifact')
        self.evidence = {row['evidence_id']: row for section in catalog['data']['categories'].values()
                         for row in section['records']}
        self.a_records = catalog['data']['categories'].get('A', {}).get('records', [])

    def head(self):
        return self.history.head(STREAM)

    def read(self, version_id):
        version = self.artifacts.envelope(version_id)
        if version['kind'] != 'directory_version' or version['data'].get('stream') != STREAM:
            raise ValueError('expected an A/B/C directory version')
        return version['data']

    def adopt(self, source, candidate_id, tree, *, node_fields=None):
        annotations = self._title_annotations(tree.roots)
        for row in annotations:
            row['fields'].update((node_fields or {}).get(tuple(row['position']), {}))
        return self.history.submit_validated(STREAM, source, candidate_id, tree, annotations=annotations)

    def restore_fixed_forms(self, version_id, registry_id, forms):
        children, node_ids, previous = {None: []}, {}, {}
        version = self.read(version_id)
        before = {row['node_id']: row for row in version['nodes']}
        for row in before.values():
            node = Heading(row['title'])
            node_id = row['node_id']
            node_ids[id(node)] = node_id
            if 'ab_title' in row:
                previous[id(node)] = row['ab_title']
            children[row['parent_id']].append(node)
            children[node_id] = node.children
        roots = children[None]
        actions, pending, annotations = restore(roots, forms)
        result = {'input_version': version_id, 'output_version': version_id,
                  'actions': actions, 'pending': pending}
        if not actions:
            return result
        if (render(roots) == version['text'] and annotations and
                all(node in node_ids and all(before[node_ids[node]].get(key) == value
                                              for key, value in values.items())
                    for node, values in annotations.items())):
            return {**result, 'actions': []}

        bindings = []

        def collect(nodes, prefix=()):
            for ordinal, node in enumerate(nodes, 1):
                position = [*prefix, ordinal]
                if id(node) in node_ids:
                    bindings.append({'position': position, 'node_id': node_ids[id(node)]})
                collect(node.children, position)

        collect(roots)
        fields = self._title_annotations(roots, previous=previous, fixed=annotations)
        plan_id = self.artifacts.put('ab_fixed_form_plan', result, parents=[version_id, registry_id])
        decision = self.history.submit_validated(STREAM, identity('fixed_forms_', [version_id, registry_id]),
                                                 plan_id, Directory(roots, []),
                                                 expected_parent=version_id, bindings=bindings, annotations=fields)
        return {**result, 'output_version': decision['version_artifact_id'],
                'plan_artifact_id': plan_id, 'decision_artifact_id': decision['decision_artifact_id']}

    def render(self, version_id, *, numbered=False, headings=False):
        return self.history.render_version(version_id, numbered=numbered, display=True, headings=headings)

    def revise(self, expected_parent, revision_id, tree, bindings, node_fields=None):
        old = {node['node_id']: node for node in self.read(expected_parent)['nodes']}
        annotations = self._title_annotations(tree.roots)
        fields = {tuple(row['position']): row['fields'] for row in annotations}
        for position, extra in (node_fields or {}).items():
            fields[tuple(position)] = {**fields.get(tuple(position), {}), **extra}
        for binding in bindings:
            node = old[binding['node_id']]
            position = tuple(binding['position'])
            current = fields[position]
            if current['ab_title']['original_title'] == node['title']:
                if 'ab_title' in node:
                    current['ab_title'] = node['ab_title']
                continue
            # DirectoryHistory only handles inheritance when raw titles match.
            for key in ('material_requirement', 'hide_in_directory', 'independent_form',
                        'format_specified', 'format_evidence', 'format_evidence_ids', 'fixed_form_id'):
                if key in node:
                    current[key] = node[key]
        annotations = [{'position': list(position), 'fields': value} for position, value in fields.items()]
        return self.history.submit_validated(STREAM, identity('ab_revise_', [expected_parent, revision_id]),
            revision_id, tree, expected_parent=expected_parent, bindings=bindings, annotations=annotations)

    def edit(self, step, *, expected_parent, edits, evidence_ids, reason):
        """Apply a reasoned plan to one version and publish its node-level changes."""
        if not step.strip() or not edits or not reason.strip():
            raise ValueError('directory edit requires a step, actions and reason')
        if unknown := set(evidence_ids) - self.evidence.keys():
            raise ValueError(f'unknown source evidence: {sorted(unknown)}')
        before = _positions(self.read(expected_parent))
        targeted = {edit['node_id'] for edit in edits}
        if targeted - before.keys():
            raise ValueError('directory edit targets an unknown node')
        edits = [self._prepare_edit(edit) for edit in edits]
        plan = {'step': step, 'reason': reason, 'evidence_ids': list(dict.fromkeys(evidence_ids)),
                'evidence_artifact_id': self.evidence_artifact_id, 'input_version': expected_parent,
                'actions': [{**edit, 'before': before[edit['node_id']]} for edit in edits]}
        plan_id = self.artifacts.put('ab_directory_edit_plan', plan,
                                     parents=[expected_parent, self.evidence_artifact_id])
        decision = self.history.edit(STREAM, identity('ab_edit_', [step, plan_id]), plan_id,
                                     expected_parent=expected_parent, edits=edits)
        output_id = decision['version_artifact_id']
        after = _positions(self.read(output_id))
        changes = [{'node_id': key, 'before': before.get(key), 'after': after.get(key)}
                   for key in dict.fromkeys([*before, *after])
                   if before.get(key) != after.get(key) or key in targeted]
        receipt = {'plan_artifact_id': plan_id, 'decision_artifact_id': decision['decision_artifact_id'],
                   'input_version': expected_parent, 'output_version': output_id, 'changes': changes}
        receipt_id = self.artifacts.put('ab_directory_edit_result', receipt,
                                        parents=[plan_id, decision['decision_artifact_id'], output_id])
        receipt = {**receipt, 'artifact_id': receipt_id}
        folder = (self.history.repository.run_dir / 'stages' / 'directory_updates' /
                  decision['update_id'] / decision['decision_artifact_id'])
        write_atomic(folder / 'edit_result.json', json.dumps(receipt, ensure_ascii=False, indent=2) + '\n')
        return receipt

    def _prepare_edit(self, edit):
        if edit['action'] != 'append':
            return edit
        annotations = self._title_annotations([Heading(row['title']) for row in edit['nodes']])
        return {**edit, 'nodes': [{**row, **meta['fields']} for row, meta in zip(edit['nodes'], annotations)]}

    def _title_annotations(self, nodes, **options):
        return title_annotations(nodes, self.a_records, preserve_chapter_references=self.preserve_chapter_references,
                                 **options)
