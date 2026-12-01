"""Program-owned directory versions, separate from model text task adoption."""
from collections import Counter, defaultdict
import json
from hashlib import sha256

from bid_outline.model.text_directory import parse, render
from bid_outline.model.directory_labels import display_label, semantic_key
from bid_outline.export.markdown import write_atomic
from .artifact_store import canonical
from .repository import VersionConflict


def identity(prefix, data):
    return prefix + sha256(canonical(data)).hexdigest()


class DirectoryHistory:
    def __init__(self, repository, artifacts):
        self.repository, self.artifacts = repository, artifacts
        self.connection = repository.connection
        self.connection.executescript('''
            CREATE TABLE IF NOT EXISTS directory_heads (stream TEXT PRIMARY KEY, artifact_id TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS directory_updates (id TEXT PRIMARY KEY, data TEXT NOT NULL);
        ''')

    def head(self, stream):
        row = self.connection.execute('SELECT artifact_id FROM directory_heads WHERE stream=?', (stream,)).fetchone()
        return row[0] if row else None

    def update(self, update_id):
        row = self.connection.execute('SELECT data FROM directory_updates WHERE id=?', (update_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def find(self, stream, update_key):
        return self.update(identity('du_', [stream, update_key]))

    def seed(self, stream, artifact_id):
        """Adopt an explicitly imported version without reminting node IDs."""
        version = self.artifacts.get(artifact_id)
        if version.get('contract') != 'directory-tree-1' or version.get('stream') != stream:
            raise ValueError('incompatible imported directory version')
        ids = {node['node_id'] for node in version['nodes']}
        if len(ids) != len(version['nodes']):
            raise ValueError('duplicate imported node identity')
        by_id = {node['node_id']: node for node in version['nodes']}
        orders = set()
        for node in version['nodes']:
            position = (node['parent_id'], node['order'])
            if node['order'] < 1 or position in orders:
                raise ValueError('invalid imported sibling order')
            orders.add(position)
            seen = set()
            current = node
            while current is not None:
                if current['node_id'] in seen:
                    raise ValueError('imported directory cycle')
                seen.add(current['node_id'])
                parent = current['parent_id']
                if parent is not None and parent not in by_id:
                    raise ValueError('imported directory parent missing')
                current = by_id.get(parent)
        if self.render_version(artifact_id) != version['text']:
            raise ValueError('imported directory text disagrees with nodes')
        with self.connection:
            self.connection.execute('BEGIN IMMEDIATE')
            if self.head(stream) is not None:
                raise VersionConflict('import requires an empty directory stream')
            self.connection.execute('INSERT INTO directory_heads VALUES (?, ?)', (stream, artifact_id))

    def _publish(self, record):
        aid = self.artifacts.put('directory_decision', record,
            parents=list(dict.fromkeys(x for x in [record['source_artifact_id'],
                record.get('repair_artifact_id'), record.get('version_artifact_id'), record.get('expected_parent')]
                if x)))
        folder = self.repository.run_dir / 'stages' / 'directory_updates' / record['update_id'] / aid
        write_atomic(folder / 'decision.json', json.dumps(record, ensure_ascii=False, indent=2) + '\n')
        write_atomic(folder / 'parse.json', json.dumps(record['parse'], ensure_ascii=False, indent=2) + '\n')
        if record.get('version_artifact_id'):
            version = self.artifacts.get(record['version_artifact_id'])
            write_atomic(folder / 'tree.json', json.dumps(version, ensure_ascii=False, indent=2) + '\n')
            write_atomic(folder / 'directory.txt', version['text'])
            if any('ab_title' in node for node in version['nodes']):
                write_atomic(folder / 'directory_view.txt',
                             self.render_version(record['version_artifact_id'], display=True) + '\n')
        return {**record, 'decision_artifact_id': aid}

    def _save(self, record):
        self.connection.execute('INSERT OR REPLACE INTO directory_updates VALUES (?, ?)',
                                (record['update_id'], canonical(record).decode()))

    def submit(self, stream, update_key, source_artifact_id, *, expected_parent=None,
               allow_flat=False, target_title=None, max_depth=None, allow_empty=False, renames=None,
               annotations=None):
        """Idempotently evaluate a complete directory reply and move one stream.

        Rejected candidates are recorded but never move the head. Callers must
        supply the prior version explicitly; a stale review cannot overwrite a
        newer tree. Different A candidates use different streams until fusion.
        """
        source = self.artifacts.get(source_artifact_id)
        text = source['text']
        options = {'allow_flat': allow_flat, 'target_title': target_title, 'max_depth': max_depth,
                   'allow_empty': allow_empty}
        key = identity('du_', [stream, update_key])
        signature_parts = [source_artifact_id, expected_parent, options, renames or {}]
        if annotations is not None:
            signature_parts.append(annotations)
        signature = identity('input_', signature_parts)
        previous = self.update(key)
        if previous:
            if previous['signature'] != signature:
                raise ValueError('directory update identity reused with different inputs')
            return self._publish(previous)
        record = {'update_id': key, 'stream': stream, 'update_key': update_key,
            'source_artifact_id': source_artifact_id, 'expected_parent': expected_parent,
            'signature': signature, 'options': options, 'renames': renames or {},
            'repair_attempts': 0, 'semantic_quality': 'not_evaluated'}
        if annotations is not None:
            record['annotations'] = annotations
        tree = parse(text, **options)
        return self._commit(record, tree)

    def submit_validated(self, stream, update_key, source_artifact_id, tree, *, expected_parent=None,
                         bindings=None, annotations=None):
        """Publish a tree validated under the calling workflow's own contract."""
        if tree.status != 'parse' or not tree.roots:
            raise ValueError('validated directory submission requires a non-empty accepted tree')
        self.artifacts.envelope(source_artifact_id)
        key = identity('du_', [stream, update_key])
        signature_parts = ['validated-tree', source_artifact_id, expected_parent, render(tree.roots), tree.diagnostics]
        if bindings is not None or annotations is not None:
            signature_parts.extend([bindings, annotations])
        signature = identity('input_', signature_parts)
        if previous := self.update(key):
            if previous['signature'] != signature:
                raise ValueError('directory update identity reused with different inputs')
            return self._publish(previous)
        record = {'update_id': key, 'stream': stream, 'update_key': update_key,
                  'source_artifact_id': source_artifact_id, 'expected_parent': expected_parent,
                  'signature': signature, 'options': {}, 'renames': {},
                  'repair_attempts': 0, 'semantic_quality': 'not_evaluated'}
        if bindings is not None:
            record['bindings'] = bindings
        if annotations is not None:
            record['annotations'] = annotations
        return self._commit(record, tree)

    def _commit(self, record, tree):
        record['parse'] = {'status': tree.status, 'diagnostics': tree.diagnostics,
            'candidate_text': render(tree.roots), 'depth': tree.depth, 'wrapper': tree.wrapper}
        record['status'] = ('adopted' if tree.status == 'parse' else
                            'repair_required' if tree.status == 'repair' else 'rejected')
        record['version_artifact_id'] = None
        with self.connection:
            self.connection.execute('BEGIN IMMEDIATE')
            if self.head(record['stream']) != record['expected_parent']:
                raise VersionConflict('directory head changed; refresh the input version')
            if tree.status == 'parse':
                version = self._version(record, tree)
                parents = [record['source_artifact_id']] + [x for x in
                    [record.get('repair_artifact_id'), record['expected_parent']] if x]
                aid = self.artifacts.put('directory_version', version, parents=parents)
                record['version_artifact_id'] = aid
                self.connection.execute('INSERT OR REPLACE INTO directory_heads VALUES (?, ?)',
                                        (record['stream'], aid))
            self._save(record)
        return self._publish(record)

    def apply_repair(self, update_id, repaired_artifact_id):
        """Consume one externally produced repair result. No model calls here.

        Runtime repair task/prompt are intentionally not registered until the
        user's prompt review. A duplicate result is idempotent; a second repair
        answer cannot be substituted after the first has failed or succeeded.
        """
        record = self.update(update_id)
        if record is None or record['parse']['status'] != 'repair' and not record['repair_attempts']:
            raise ValueError('update is not eligible for structure repair')
        if record['repair_attempts']:
            if record.get('repair_artifact_id') != repaired_artifact_id:
                raise ValueError('one structure repair result is already recorded')
            return self._publish(record)
        repaired = self.artifacts.get(repaired_artifact_id)
        tree = parse(repaired['text'], **record['options'])
        record['original_parse'] = record['parse']
        record['repair_attempts'] = 1
        record['repair_artifact_id'] = repaired_artifact_id
        # Formatting repair may change hierarchy/numbering, never silently drop
        # or invent titles. Matching normalized title multisets is a necessary
        # preservation check, not a semantic completeness claim.
        original = parse(self.artifacts.get(record['source_artifact_id'])['text'], **record['options'])
        def titles(nodes):
            return [n.title for n in nodes] + [x for n in nodes for x in titles(n.children)]
        if Counter(titles(original.roots)) != Counter(titles(tree.roots)):
            tree.diagnostics.append({'code': 'repair_content_changed',
                'message': '结构修复改变标题内容或数量；保留上一有效树', 'line': None})
            tree.issues.append(tree.diagnostics[-1]['message'])
            tree.status = 'invalid'
        return self._commit(record, tree)

    def _version(self, record, tree):
        old = self.artifacts.get(record['expected_parent']) if record['expected_parent'] else {'nodes': []}
        by_id = {n['node_id']: n for n in old['nodes']}
        renames = record['renames']
        if set(renames) - by_id.keys() or any(not isinstance(t, str) or not t.strip() for t in renames.values()):
            raise ValueError('invalid explicit rename')
        siblings = {}
        for node in old['nodes']:
            siblings.setdefault((node['parent_id'], renames.get(node['node_id'], node['title'])), []).append(node)
        output, reused, added, ambiguous = [], [], [], []
        annotations = {tuple(row['position']): row['fields'] for row in record.get('annotations', [])}
        bindings = {tuple(row['position']): row['node_id'] for row in record.get('bindings', [])}
        if (len(bindings) != len(record.get('bindings', [])) or len(set(bindings.values())) != len(bindings)
                or set(bindings.values()) - by_id.keys()):
            raise ValueError('invalid directory node bindings')
        def visit(nodes, parent_id, prefix=()):
            counts = Counter(node.title for node in nodes)
            for order, node in enumerate(nodes, 1):
                position = (*prefix, order)
                if 'bindings' in record:
                    matches = [by_id[bindings[position]]] if position in bindings else []
                else:
                    matches = siblings.get((parent_id, node.title), [])
                inherited = {}
                if position in bindings or counts[node.title] == 1 and len(matches) == 1:
                    node_id = matches[0]['node_id']
                    reused.append(node_id)
                    if node.title == matches[0]['title']:
                        inherited = {key: matches[0][key] for key in ('title_notes', 'display_title',
                                     'material_requirement', 'hide_in_directory', 'independent_form',
                                     'format_specified', 'format_evidence', 'format_evidence_ids',
                                     'fixed_form_id', 'ab_title', 'writing_basis',
                                     'writing_basis_sources')
                                     if key in matches[0]}
                else:
                    node_id = identity('dn_', [record['update_id'], parent_id, order, node.title])
                    added.append(node_id)
                    if matches or counts[node.title] > 1:
                        ambiguous.append({'title': node.title, 'parent_id': parent_id,
                                          'old_candidates': [x['node_id'] for x in matches]})
                output.append({'node_id': node_id, 'parent_id': parent_id, 'order': order, 'title': node.title,
                               **inherited, **annotations.get(position, {})})
                visit(node.children, node_id, position)
        visit(tree.roots, None)
        if len(reused) < len(bindings):
            raise ValueError('directory node binding targets a missing position')
        return {'contract': 'directory-tree-1', 'stream': record['stream'],
            'parent_version_id': record['expected_parent'], 'nodes': output,
            'update_id': record['update_id'], 'source_artifact_id': record['source_artifact_id'],
            'repair_artifact_id': record.get('repair_artifact_id'), 'text': render(tree.roots),
            'semantic_quality': 'not_evaluated', 'changes': {'reused': reused, 'added': added,
                'removed_or_unmatched': sorted(set(by_id) - set(reused)),
                'ambiguous_correspondence': ambiguous,
                'renamed': {node_id: title for node_id, title in renames.items() if node_id in reused}}}

    @staticmethod
    def preview_edits(nodes, edits, *, key=None):
        """Check and project program edits without publishing a directory version."""
        by_id = {n['node_id']: n for n in nodes}
        children = defaultdict(list)
        for node in nodes:
            children[node['parent_id']].append(node)
        actions = {}
        for edit in edits:
            node_id, action = edit['node_id'], edit['action']
            if node_id not in by_id or action in actions.setdefault(node_id, {}):
                raise ValueError('unknown node or duplicate directory action')
            if (action not in {'remove', 'lift', 'annotate', 'append'} or
                    (action == 'annotate' and set(edit['fields']) - {'title_notes', 'display_title', 'material_requirement',
                                                                    'hide_in_directory', 'independent_form', 'ab_title',
                                                                    'writing_basis', 'writing_basis_sources'}) or
                    (action == 'append' and (not edit['nodes'] or any(not n['title'].strip() or '\n' in n['title'] for n in edit['nodes'])))):
                raise ValueError('invalid directory edit')
            if action == 'annotate':
                fields = edit['fields']
                if 'ab_title' in fields:
                    title = fields['ab_title']
                    if (not isinstance(title, dict) or title.get('original_title') != by_id[node_id]['title'] or
                            any(not isinstance(title.get(name), str) or not title[name].strip() or
                                title[name].splitlines() != [title[name]]
                                for name in ('display_title', 'match_title'))):
                        raise ValueError('invalid directory title metadata')
                for field in ('writing_basis', 'writing_basis_sources'):
                    if field in fields and (not isinstance(fields[field], list) or any(
                            not isinstance(value, str) or not value.strip() for value in fields[field])):
                        raise ValueError('invalid directory writing basis')
            actions[node_id][action] = edit
        output, used, added, lifted = [], set(), [], []

        def visible(parent):
            for node in sorted(children[parent], key=lambda n: n['order']):
                node_id = node['node_id']
                ops = actions.get(node_id, {})
                if 'remove' in ops or 'lift' in ops:
                    if len(ops) != 1:
                        raise ValueError('conflicting directory edits')
                    used.add(node_id)
                    if 'lift' in ops:
                        lifted.append(node_id)
                        yield from visible(node_id)
                else:
                    yield node

        def visit(parent=None):
            siblings = list(visible(parent))
            keys = Counter(semantic_key(n['title']) for n in siblings)
            if any(n['parent_id'] != parent and keys[semantic_key(n['title'])] > 1 for n in siblings):
                raise ValueError('lifting would create a sibling collision')
            for order, node in enumerate(siblings, 1):
                node_id = node['node_id']
                ops = actions.get(node_id, {})
                used.add(node_id)
                output.append({**node, 'parent_id': parent, 'order': order,
                               **ops.get('annotate', {}).get('fields', {})})
                child_keys = visit(node_id)
                size, names = len(child_keys), set(child_keys)
                for offset, item in enumerate(ops.get('append', {}).get('nodes', []), 1):
                    sig = semantic_key(item['title'])
                    if sig in names:
                        raise ValueError('appended directory child already exists')
                    names.add(sig)
                    child_id = identity('dn_', [key, node_id, offset, item['title']])
                    added.append(child_id)
                    output.append({'node_id': child_id, 'parent_id': node_id, 'order': size + offset,
                                   'title': item['title'], 'dimension': item['dimension'],
                                   **({'ab_title': item['ab_title']} if 'ab_title' in item else {})})
            return [semantic_key(node['title']) for node in siblings]

        visit()
        if set(actions) - used or not output:
            raise ValueError('directory edits target removed nodes or leave an empty directory')
        return output, added, lifted

    def edit(self, stream, update_key, source_artifact_id, *, expected_parent, edits):
        """Commit program decisions against an immutable tree, retaining surviving IDs."""
        key = identity('du_', [stream, update_key])
        signature = identity('input_', [source_artifact_id, expected_parent, edits])
        previous = self.update(key)
        if previous:
            if previous['signature'] != signature:
                raise ValueError('directory update identity reused with different inputs')
            return self._publish(previous)
        old = self.artifacts.get(expected_parent)
        if old['stream'] != stream:
            raise ValueError('directory edit belongs to another stream')
        output, added, lifted = self.preview_edits(old['nodes'], edits, key=key)
        by_id = {node['node_id']: node for node in old['nodes']}
        depth, lines = {}, []
        for node in output:
            level = depth.get(node['parent_id'], 0)
            depth[node['node_id']] = level + 1
            lines.append('  ' * level + node['title'])
        text = '\n'.join(lines)
        surviving = {n['node_id'] for n in output} & by_id.keys()
        version = {'contract': old['contract'], 'stream': stream, 'parent_version_id': expected_parent,
                   'nodes': output, 'update_id': key, 'source_artifact_id': source_artifact_id,
                   'repair_artifact_id': None, 'text': text, 'semantic_quality': 'not_evaluated',
                   'changes': {'reused': sorted(surviving), 'added': added, 'lifted': lifted,
                               'removed_or_unmatched': sorted(by_id.keys() - surviving)}}
        record = {'update_id': key, 'update_key': update_key, 'stream': stream, 'signature': signature,
                  'source_artifact_id': source_artifact_id, 'expected_parent': expected_parent,
                  'program_edits': edits, 'repair_attempts': 0, 'status': 'adopted', 'semantic_quality': 'not_evaluated',
                  'parse': {'status': 'parse', 'candidate_text': text, 'diagnostics': [],
                            'depth': max(depth.values()), 'wrapper': None}}
        with self.connection:
            self.connection.execute('BEGIN IMMEDIATE')
            if self.head(stream) != expected_parent:
                raise VersionConflict('directory head changed; refresh the input version')
            aid = self.artifacts.put('directory_version', version, parents=[source_artifact_id, expected_parent])
            record['version_artifact_id'] = aid
            self.connection.execute('INSERT OR REPLACE INTO directory_heads VALUES (?, ?)', (stream, aid))
            self._save(record)
        return self._publish(record)

    def render_version(self, artifact_id, *, numbered=False, display=False, markdown=False, headings=False):
        version = self.artifacts.get(artifact_id)
        children = {}
        for node in version['nodes']:
            children.setdefault(node['parent_id'], []).append(node)
        lines = []
        def visit(parent, prefix):
            visible = [n for n in sorted(children.get(parent, []), key=lambda n: n['order'])
                       if not (display and n.get('hide_in_directory'))]
            for index, node in enumerate(visible, 1):
                current = prefix + [index if display else node['order']]
                number = '.'.join(map(str, current)) + ' ' if numbered else ''
                title = display_label(node) if display else node['title']
                if markdown:
                    title = title.replace('\\', '\\\\').replace('*', r'\*').replace('_', r'\_').replace('`', r'\`').replace('[', r'\[').replace('<', '&lt;')
                marker = ('#' * len(current) + ' ' if headings else
                          ('    ' if markdown else '  ') * len(prefix) + ('- ' if markdown else ''))
                lines.append(marker + number + title)
                visit(node['node_id'], current)
        visit(None, [])
        return '\n'.join(lines)
