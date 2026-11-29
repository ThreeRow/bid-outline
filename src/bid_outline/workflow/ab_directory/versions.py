"""Use immutable evidence and node IDs to version edits on the A/B/C tree."""

import json

from bid_outline.export.markdown import write_atomic
from bid_outline.model.text_directory import Directory, Heading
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
    def __init__(self, history, evidence_artifact_id):
        self.history = history
        self.artifacts = history.artifacts
        self.evidence_artifact_id = evidence_artifact_id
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

    def adopt(self, source, candidate_id, tree):
        annotations = title_annotations(tree.roots, self.a_records)
        return self.history.submit_validated(STREAM, source, candidate_id, tree, annotations=annotations)

    def restore_fixed_forms(self, version_id, registry_id, forms):
        children, node_ids, previous = {None: []}, {}, {}
        for row in self.read(version_id)['nodes']:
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

        bindings = []

        def collect(nodes, prefix=()):
            for ordinal, node in enumerate(nodes, 1):
                position = [*prefix, ordinal]
                if id(node) in node_ids:
                    bindings.append({'position': position, 'node_id': node_ids[id(node)]})
                collect(node.children, position)

        collect(roots)
        fields = title_annotations(roots, self.a_records, previous=previous, fixed=annotations)
        plan_id = self.artifacts.put('ab_fixed_form_plan', result, parents=[version_id, registry_id])
        decision = self.history.submit_validated(STREAM, 'fixed_forms', plan_id, Directory(roots, []),
                                                 expected_parent=version_id, bindings=bindings, annotations=fields)
        return {**result, 'output_version': decision['version_artifact_id'],
                'plan_artifact_id': plan_id, 'decision_artifact_id': decision['decision_artifact_id']}

    def render(self, version_id, *, numbered=False, headings=False):
        return self.history.render_version(version_id, numbered=numbered, display=True, headings=headings)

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
        annotations = title_annotations([Heading(row['title']) for row in edit['nodes']], self.a_records)
        return {**edit, 'nodes': [{**row, **meta['fields']} for row, meta in zip(edit['nodes'], annotations)]}
