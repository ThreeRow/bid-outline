"""Whole-directory stages with program-owned trees and explicit checkpoints."""
import asyncio
from collections import deque
import json
import re

from bid_outline import __version__
from bid_outline.document.location_rules import VERSION as RULES_VERSION
from bid_outline.domain import Document
from bid_outline.export.markdown import write_atomic
from bid_outline.model.budget import TaskExecutionError
from bid_outline.model.markdown_outline import format_input_tree
from bid_outline.model.markdown_writeup import headings
from bid_outline.model.text_directory import parse, paths, render
from bid_outline.model.directory_labels import fields, label_key, normalized, without_attachment_reference
from bid_outline.model.packing import pack_items
from bid_outline.model.text_tasks import TASKS, TextMaterial, WRITEUP_TASK
from bid_outline.storage.directory_history import DirectoryHistory
from bid_outline.storage.runtime_source import capture_source
from bid_outline.storage.stages import OVERALL_STAGES, StageArchive
from .adaptive_text import AdaptiveText
from .collaborative_runner import CollaborativeRunner
from .common import identity, now
from .extraction import Extraction
from .framework_support import bound_formats, format_basis, repair_format, restore_annex_positions
from .stage4_evidence import (
    anchored_records, conditional_limits, missing_proofs, omitted_score_rows, proof_requirements, score_objects,
    source_units, supplement,
)
from . import deviation_forms, directory_cleanup, directory_writeup, final_scope, framework_fusion, stage4_dimensions
from .directory_cleanup import DIVISION, NUMBERED, clean_scope, excluded_scope_paths, role
from .whole_adoption import merge_whole


FLOW_VERSION = 'overall-directory-2'


def scope_actions(text, count):
    """A local ordinal is valid only for this complete input version."""
    result = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(r'\s*(\d+)\s*[:：]\s*(保留|剔除|改名)(?:\s*[:：]\s*(.+?))?\s*', line)
        if not match:
            raise ValueError('技术范围判断行无法识别：' + line[:100])
        index, action, title = int(match[1]), match[2], match[3]
        if index not in range(1, count + 1) or index in result:
            raise ValueError('技术范围判断序号未知或重复')
        if (action == '改名') != bool(title):
            raise ValueError('改名必须提供新标题；保留/剔除只返回动作')
        result[index] = {'index': index, 'action': action, 'new_title': title}
    if set(result) != set(range(1, count + 1)):
        raise ValueError('技术范围判断未覆盖全部一级栏目')
    return [result[n] for n in range(1, count + 1)]


class OverallRunner(CollaborativeRunner):
    last_implemented = 'directory'

    def refs(self, data):
        if isinstance(data, dict):
            return [x for v in data.values() for x in self.refs(v)]
        if isinstance(data, (list, tuple)):
            return [x for v in data for x in self.refs(v)]
        if isinstance(data, str) and re.fullmatch(r'a-[0-9a-f]{64}', data):
            return [data]
        return []

    def adopt(self, item, stage, *, allow_flat=False, allow_empty=False, renames=None):
        key = identity('overall_', [stage, item['artifact_id']])
        existing = self.history.find('main', key)
        parent = existing['expected_parent'] if existing else self.history.head('main')
        tree = parse(item['text'], allow_flat=allow_flat, allow_empty=allow_empty)
        bindings = bound_formats(tree.roots, self.formats()) if self.state.get('organized', {}).get('A') else []
        by_path = {tuple(row['path']): row['records'] for row in bindings}
        annotations = []
        def label(nodes, prefix=(), path=()):
            for order, node in enumerate(nodes, 1):
                position, node_path = (*prefix, order), (*path, node.title)
                data = fields(node.title)
                values = {'title_fields': data} if data['display_title'] != node.title else {}
                if node_path in by_path:
                    values.update(format_specified=True, format_evidence=by_path[node_path])
                if form := deviation_forms.corresponding_form(node.title, node_path, self.fixed_deviations()):
                    values.update(format_specified=True, independent_form=True, format_evidence=[form])
                elif directory_cleanup.is_form(node.title, self.sources('A')):
                    values['independent_form'] = True
                if values:
                    annotations.append({'position': position, 'fields': values})
                label(node.children, position, node_path)
        label(tree.roots)
        decision = self.history.submit('main', key, item['artifact_id'], expected_parent=parent,
            allow_flat=allow_flat, allow_empty=allow_empty, renames=renames, annotations=annotations or None)
        self.tree_decisions.append(decision)
        if decision['status'] != 'adopted':
            raise TaskExecutionError('整体目录结构无法采用：' + decision['status'])
        aid = decision['version_artifact_id']
        return self.adaptive.save(self.history.render_version(aid), [item['artifact_id'], aid],
            directory_version_artifact_id=aid, directory_decision_artifact_id=decision['decision_artifact_id'])

    def sources(self, category):
        if category not in self.source_cache:
            self.source_cache[category] = source_units(self.extraction.index.document, self.extraction.selected,
                                                        self.manifest['document_artifact_id'], category)
        return self.source_cache[category]

    def formats(self):
        if self.format_cache is None:
            self.format_cache = format_basis(self.state['organized']['A'], self.sources('A'))
        return self.format_cache

    def fixed_deviations(self):
        if getattr(self, 'deviation_cache', None) is None:
            self.deviation_cache = deviation_forms.registered_forms(self.sources('A'))
        return self.deviation_cache

    def model_tree(self, current):
        if not current:
            return None
        roots = parse(current['text'], allow_flat=True).roots
        text = render(deviation_forms.visible_roots(roots))
        return {**current, 'text': text} if text else None

    def normalize_deviations(self, current):
        if not current:
            return None
        roots = parse(current['text'], allow_flat=True).roots
        normalized_roots, removed = deviation_forms.reconcile(roots, self.fixed_deviations(), restore_missing=True)
        if render(roots) == render(normalized_roots):
            return current
        item = self.adaptive.save(render(normalized_roots), [current['artifact_id']], cleanup_removals=removed)
        self.record_cleanup('fixed_forms', item, removed)
        return self.adopt(item, 'fixed_forms', allow_flat=True, allow_empty=True)

    def record_cleanup(self, stage, item, removals):
        if removals:
            entry = {'stage': stage, 'artifact_id': item['artifact_id'], 'removals': removals}
            history = self.state.setdefault('directory_cleanup', [])
            if entry not in history:
                history.append(entry)

    def cleanup_paths(self):
        earlier = [{'path': entry['path'], 'action': '剔除'} for batch in self.state.get('directory_cleanup', ())
                   if batch['stage'] != 'A' for entry in batch['removals']]
        lifts = [{'path': change['original_path'], 'action': '提升子项'}
                 for change in self.state.get('final_scope', {}).get('paths', ()) if change['action'] == 'lift']
        return excluded_scope_paths([*earlier, *self.state.get('scope_actions', ()), *lifts])

    def collect_material_requirements(self, current, categories):
        roots = parse(current['text'], allow_flat=True).roots if current else []
        removed = [entry for batch in self.state.get('directory_cleanup', ()) for entry in batch['removals']]
        records, pending = directory_cleanup.material_requirements(
            roots, {cat: self.sources(cat) for cat in categories}, self.correspondences(roots), removed)
        if current:
            nodes = self.artifacts.get(current['directory_version_artifact_id'])['nodes']
            ids = {path: node['node_id'] for path, node in headings(nodes)}
            for record in records:
                record['node_id'] = ids[tuple(record['path'])]
        self.state['retained_material_requirements'] = records
        self.state['material_requirement_pending'] = pending
        return roots, records

    def update_scoring_proof_gaps(self, roots, retained):
        proofs = proof_requirements(roots, self.sources('B'), self.correspondences(roots))
        gaps = missing_proofs(roots, proofs, retained)
        self.state['scoring_proof_gaps'] = gaps
        self.issues[:] = [item for item in self.issues if item.get('kind') != 'scoring_proof_pending']
        self.issues.extend({'kind': 'scoring_proof_pending', **gap} for gap in gaps)

    def owned_source_refs(self, item):
        """Trace the actual organized piece through immutable artifact parents."""
        queue, visited, owned = [item['artifact_id']], set(), []
        while queue:
            aid = queue.pop()
            if aid in visited:
                continue
            visited.add(aid)
            envelope = self.artifacts.envelope(aid)
            if envelope['kind'] == 'located_chunk':
                owned.extend(envelope['data'].get('owned_refs', ()))
            elif envelope['kind'] not in {'selected_ranges', 'document', 'runtime_source'}:
                queue.extend(envelope['parents'])
        return owned

    def analysis_source_ids(self, item):
        return {eid for ref in self.owned_source_refs(item) for eid in ref.get('element_ids', ())}

    def owned_b_records(self, item):
        refs = self.owned_source_refs(item)
        return [record for record in self.sources('B') if any(
            set(ref['element_ids']).intersection(record['source']['element_ids']) and (
                set(record['source'].get('cell_ids') or ()).issubset(ref.get('cell_ids') or ()) and
                (ref.get('start') is None or ref.get('end') is None or
                 ref['end'] - ref['start'] >= len(record['text']))) for ref in refs)]

    def restore_b(self, item):
        if item.get('no_content'):
            return item
        missing = omitted_score_rows(item['text'], self.owned_b_records(item))
        if not missing:
            return item
        repaired = self.adaptive.save(item['text'] + '\n\n' + supplement(missing), [item['artifact_id']],
                                      recovered_score_rows=[record['source'] for record in missing])
        return {**item, **repaired}

    def framework_candidate(self, item):
        tree = parse(item['text'], allow_flat=True)
        if tree.status != 'parse':
            return item
        changes = restore_annex_positions(tree.roots, self.sources('A'))
        repairs, pending = repair_format(tree.roots, self.formats())
        changes.extend(repairs)
        self.state['framework_format_pending'] = pending
        if not changes and not pending:
            return item
        self.state.setdefault('framework_repairs', []).append({'candidate': item['artifact_id'],
            'changes': changes, 'pending': pending})
        return self.adaptive.save(render(tree.roots), self.refs([item, self.state['organized']['A']]),
                                  format_repairs=changes, format_pending=pending)

    def clean_framework_candidate(self, item, stage):
        tree = parse(item['text'], allow_flat=True)
        if tree.status != 'parse':
            return item
        original = render(tree.roots)
        a_records = self.sources('A')
        b_records = self.sources('B')
        repairs = directory_cleanup.clean_attachment_labels(tree.roots, a_records)
        roots, reserved = deviation_forms.reconcile(tree.roots, self.fixed_deviations() if stage != 'G01' else ())
        roots, removed = directory_cleanup.clean_draft(roots, bound_formats(roots, self.formats()),
            a_records=a_records, b_records=b_records, records=[*a_records, *b_records, *self.sources('C')])
        removed.extend(reserved)
        if not (removed or repairs or render(roots) != original):
            return item
        cleaned = self.adaptive.save(render(roots), [item['artifact_id']], cleanup_removals=removed, title_repairs=repairs)
        self.record_cleanup(stage, cleaned, removed)
        return cleaned

    def correspondences(self, roots):
        positions = [path for path, _ in paths(roots)]
        result = []
        for entry in self.state.get('ab_correspondences', []):
            original = tuple(entry['a_path'])
            if positions.count(original) == 1:
                result.append(entry)
                continue
            current = original
            for change in self.state.get('scope_actions', ()):
                before = tuple(change['path'])
                if current[:len(before)] != before:
                    continue
                if change['action'] == '改名':
                    current = (*before[:-1], change['new_title'], *current[len(before):])
                elif change['action'] == '提升子项':
                    current = (*before[:-1], *current[len(before):])
            if current != original and positions.count(current) == 1:
                result.append({**entry, 'a_path': list(current)})
                continue
            # Only rebase a recorded mapping through a known removed display
            # wrapper, and only when the resulting path is still unique.
            shortened = tuple(t for t in current if role(t) != 'shell')
            if shortened != current and positions.count(shortened) == 1:
                result.append({**entry, 'a_path': list(shortened)})
        return result

    async def framework(self):
        organized = self.state['organized']

        async def expand(item):
            return item, await self.adaptive.transform('G01', [item], '评审框架依据')

        roots = []
        for item in organized['A']:
            tree = parse(item['text'], allow_flat=True)
            if tree.status == 'parse':
                framework_fusion.combine_siblings(roots, tree.roots)
        a_basis = self.adaptive.save(render(roots), self.refs(organized['A']))
        a_basis = self.clean_framework_candidate(self.framework_candidate(a_basis), 'framework')
        roots, _ = deviation_forms.reconcile(parse(a_basis['text'], allow_flat=True).roots,
                                             self.fixed_deviations(), restore_missing=True)
        candidates = []
        for source, group in await self.extraction.parallel(expand, organized['B']):
            for item in group:
                if not any(item.get(key) for key in ('no_content', 'processing_failed', 'blocked')):
                    candidate = self.clean_framework_candidate(item, 'G01')
                    tree = parse(candidate['text'], allow_flat=True)
                    if tree.status != 'parse':
                        continue
                    evidence = self.owned_b_records(candidate)
                    dimensions = stage4_dimensions.add_source_dimensions(tree.roots, evidence)
                    if dimensions:
                        candidate = self.adaptive.save(render(tree.roots), [candidate['artifact_id']],
                                                       dimensions=dimensions)
                    candidates.extend((node, candidate['artifact_id'], source.get('source_heading', '')) for node in tree.roots)

        branches = [(f'B{i:02d}', *branch) for i, branch in enumerate(candidates, 1)]
        targets = framework_fusion.recipients(roots, self.sources('A'))
        relations, replies, extra = {}, [], []
        if targets and branches:
            def request(group):
                return TextMaterial(framework_fusion.request_body(targets, group))
            def fits(group):
                return self.fits('G02', request(group))
            for group in pack_items(branches, fits):
                if fits(group):
                    result = await self.attempt('G02', request(group), self.refs([a_basis, group]), '判断 A/B 栏目关系')
                    if result:
                        replies.append(result['artifact_id'])
                        decisions, invalid = framework_fusion.relation_rows(result['text'], group, targets)
                        relations.update(decisions)
                        extra.extend(invalid)
                        continue
                    reason = '关系判断调用未完成'
                else:
                    reason = '完整关系判断请求超出窗口'
                relations.update((key, ('并列', None, reason)) for key, *_ in group)

        records = framework_fusion.assemble(roots, targets, branches, relations)
        candidate = self.adaptive.save(render(roots), self.refs([a_basis, branches, replies]),
                                       fusion_relations=records, invalid_relation_rows=extra)
        cleaned = self.clean_framework_candidate(candidate, 'G02')
        self.state['framework_fusion'] = {'artifact_id': candidate['artifact_id'], 'relations': records,
                                          'invalid_relation_rows': extra, 'reply_artifact_ids': replies}
        self.state['ab_correspondences'] = [{**entry, 'fusion': candidate['artifact_id']} for entry in records]
        self.state['framework'] = self.adopt(cleaned, 'framework', allow_flat=True) if cleaned['text'].strip() else None
        self.issues.extend({'kind': 'framework_format_pending', **entry}
                           for entry in self.state.get('framework_format_pending', []))

    async def technical(self):
        current = self.state['framework']
        if not current:
            self.issues.append({'kind': 'no_framework', 'detail': '无可用框架；后续保留缺口'})
            return
        tree = parse(current['text'], allow_flat=True)
        bindings = bound_formats(tree.roots, self.formats())
        roots, removed = directory_cleanup.clean_draft(tree.roots, bindings, a_records=self.sources('A'), b_records=self.sources('B'),
            records=[record for category in 'ABC' for record in self.sources(category)])
        roots, automatic = clean_scope(roots, bindings, a_records=self.sources('A'))
        applied = [{'path': row['path'], 'action': '剔除', 'actor': 'program', 'reason': row['reason']}
                   for row in removed] + automatic
        pending = []
        if roots and applied:
            nodes = self.artifacts.get(current['directory_version_artifact_id'])['nodes']
            outline = headings(nodes)
            edits, pending = directory_cleanup.versioned_actions(outline, applied)
            current = self.edit_directory(current, 'technical_cleanup', edits, [])
            roots = parse(current['text'], allow_flat=True).roots
            changes = {edit['node_id'] for edit in edits}
            applied_paths = {path for path, node in outline if node['node_id'] in changes}
            applied = [row for row in applied if tuple(row['path']) in applied_paths]
            actually_removed = {tuple(row['path']) for row in applied if row['action'] == '剔除'}
            removed = [row for row in removed if any(tuple(row['path'][:len(path)]) == path for path in actually_removed)]
        bindings = bound_formats(roots, self.formats())
        b_subjects = {label_key(subject) for record in self.sources('B') for subject in score_objects(record)}
        b_paths = {tuple(row['a_path']) for row in self.correspondences(roots) if label_key(row['b_title']) in b_subjects}
        protected = {tuple(row['path']) for row in bindings} | b_paths
        targets = [(i, node) for i, node in enumerate(roots) if role(node.title) == 'ambiguous'
                   and not directory_cleanup.is_form(node.title, self.sources('A')) and not deviation_forms.table_key(node.title)
                   and (node.title,) not in protected]
        body = '\n\n'.join(f'本次序号{i}：\n{render(deviation_forms.visible_roots([node]))}'
                           for i, (_, node) in enumerate(targets, 1))
        a_basis = self.state['organized']['A']
        if a_visible := [view['text'] for item in a_basis if (view := self.model_tree(item))]:
            body += '\n\n原有格式编制依据：\n' + '\n\n'.join(a_visible)
        result = await self.attempt('G03', body, self.refs([current, a_basis]), '判断一级技术范围') if targets else None
        actions = {}
        if result:
            # Each line refers only to this request. An invalid/duplicate row
            # should not undo the deterministic work or another good row.
            groups = {}
            for line in filter(str.strip, result['text'].splitlines()):
                match = re.fullmatch(r'\s*(\d+)\s*[:：]\s*(保留|剔除|改名)(?:\s*[:：]\s*(.+?))?\s*', line)
                if not match or not 1 <= int(match[1]) <= len(targets) or ((match[2] == '改名') != bool(match[3])):
                    pending.append({'reply': line, 'reason': '无法识别本次范围判断'})
                    if (ordinal := re.match(r'\s*(\d+)\s*[:：]', line)) and 1 <= int(ordinal[1]) <= len(targets):
                        groups.setdefault(int(ordinal[1]), []).append(None)
                    continue
                groups.setdefault(int(match[1]), []).append((match[2], match[3]))
            for i, (pos, node) in enumerate(targets, 1):
                rows = groups.get(i, [])
                if len(rows) == 1 and rows[0]:
                    actions[pos] = rows[0]
                else:
                    pending.append({'path': [node.title], 'reason': '范围判断缺失或重复，原位保留'})
        elif targets:
            pending.extend({'path': [node.title], 'reason': '范围判断未完成，原位保留'} for _, node in targets)
        version = self.artifacts.get(current['directory_version_artifact_id'])
        old_roots = [n for n in version['nodes'] if n['parent_id'] is None]
        output, renames = [], {}
        for i, node in enumerate(roots):
            action, title = actions.get(i, ('保留', None))
            has_evidence = any(path[0] == node.title for path in protected) or any(
                role(n.title) in {'technical', 'form', 'technical_container'} for _, n in paths(node.children))
            if action == '剔除' and has_evidence:
                pending.append({'path': [node.title], 'reason': '有技术或指定格式依据，不能删除整支'})
                action = '保留'
            original_title = node.title
            if action == '剔除':
                applied.append({'path': [original_title], 'action': action, 'actor': 'model'})
                continue
            if action == '改名' and title != node.title:
                old = [n for n in old_roots if n['title'] == node.title]
                if any(n.title == title for n in roots) or sum(value == title for value in renames.values()):
                    pending.append({'path': [node.title], 'reason': '改名会与同级栏目冲突，原位保留'})
                    output.append(node)
                    continue
                if len(old) == 1:
                    renames[old[0]['node_id']] = title
                node.title = title
            if i in actions:
                applied.append({'path': [original_title], 'action': action, 'new_title': title, 'actor': 'model'})
            output.append(node)
        item = self.adaptive.save(render(output), self.refs([current, result]), scope_actions=applied, scope_pending=pending)
        self.record_cleanup('technical', item, removed)
        self.state['technical'] = self.adopt(item, 'technical', allow_flat=True, allow_empty=True, renames=renames)
        self.state['scope_actions'] = applied
        self.state['removed_root_titles'] = [a['path'][0] for a in applied if a['action'] == '剔除' and len(a['path']) == 1]
        self.issues.extend({'kind': 'scope_pending', **entry} for entry in pending)

    async def analyze(self):
        jobs = [(category, item) for category in 'BC' for item in self.state['organized'][category]]
        async def process(job):
            category, item = job
            context = '来源章节：\n' + item['source_heading'] if item.get('source_heading') else ''
            pieces = await self.adaptive.transform('G04-' + category, [item],
                '详细分析' + ('技术评审要求' if category == 'B' else '技术响应要求'), context=context)
            # Failed pieces remain in the analysis archive with their source
            # identities; downstream generation must not mislabel them as an
            # accepted analysis or silently omit the unprocessed range.
            return category, pieces
        for category, pieces in await self.extraction.parallel(process, jobs):
            self.state['analyses'][category].extend(pieces)
        for category in 'BC':
            items = self.state['analyses'][category]
            write_atomic(self.run_dir / f'stages/analyzed/{category}.md', '\n\n'.join(x['text'] for x in items))
            write_atomic(self.run_dir / f'stages/analyzed/{category}.json', json.dumps(items, ensure_ascii=False, indent=2) + '\n')

    async def generate(self, category, *, initialize_only=False):
        if 'generation_errors_start' not in self.state:
            self.state['generation_errors_start'] = len(self.unprocessed)
        task = 'G06-B' if category == 'B' else 'G07-C'
        current = self.normalize_deviations(self.state['technical'] if category == 'B' else self.state['expanded'])
        if category == 'B' and current is None and self.state['analyses']['B']:
            self.unprocessed.append({'task_type': task, 'scope': '缺少技术框架',
                'parents': self.refs(self.state['analyses']['B']),
                'error': 'B展开缺少已确定框架；保留分析材料，不假设框架存在'})
            self.state['expanded'] = None
            return
        if category == 'B' and current and not current['text'].strip():
            self.unprocessed.append({'task_type': task, 'scope': '技术框架为空',
                'parents': self.refs(current), 'error': '范围清理后无技术节点；保留材料，不重新生成被剔除内容'})
            self.state['expanded'] = current
            return
        if category == 'C' and current and current['text'].strip():
            current = await self.prepare_c_directory(current)
        analyses = [item for item in self.state['analyses'][category] if item['text'].strip()
                    and not (item.get('processing_failed') or item.get('blocked') or item.get('no_content'))]
        a_records = self.sources('A')
        has_main = current and deviation_forms.substantive(parse(current['text'], allow_flat=True).roots, a_records)
        if category == 'C' and analyses and has_main:
            self.state['c_generation_route'] = {'route': 'supplement', 'reasons': ['已有可用目录']}
        if category == 'C' and analyses and not has_main:
            organized = self.state['organized']
            has_ab_basis = (organized['B'] or
                            any(deviation_forms.substantive(parse(row['text'], allow_flat=True).roots, a_records)
                                for row in organized['A']) or
                            (not current or not current['text'].strip()) and
                            any(row['category'] in {'A', 'B'} for row in self.extraction.selected))
            # Upstream uncertainty changes how we label the draft, not whether we try.
            uncertain_reader_diagnostics = {'invalid_section_path', 'missing_reader_validation', 'reader_status_mismatch'}
            document = self.extraction.index.document
            upstream_gap = (
                any(x.get('scope') == 'upstream_reader' or x.get('task_type') == 'E01' for x in self.unprocessed)
                or any(issue.get('kind') == 'missing_section_index' for issue in self.issues)
                or any(isinstance(issue, dict) and issue.get('kind', issue.get('code')) in uncertain_reader_diagnostics
                       for issue in document.diagnostics)
                or document.metadata.get('reader_status') == 'incomplete'
            )
            reasons = [reason for applies, reason in ((has_ab_basis, '已有 A/B 依据但未形成可用目录'),
                       (upstream_gap, '上游读取或定位尚未确认完整')) if applies]
            route = {'route': 'c_fallback' if reasons else 'c_only',
                     'reasons': reasons or ['未发现 A/B 依据或已知上游缺口']}
            self.state['c_generation_route'] = route
            if reasons:
                self.issues.append({'kind': 'c_generation_fallback', **route, 'parents': self.refs(analyses)})
            task = 'G07-C-INIT'
        if initialize_only and has_main:
            self.save_generated_directory('draft', current)
            return
        for item in analyses:
            def material(text):
                visible = self.model_tree(current) if task != 'G07-C-INIT' else None
                heading = '完整当前目录：\n' + format_input_tree(visible['text']) + '\n\n' if visible else ''
                body = heading + '本次' + ('评审要求分析' if category == 'B' else '技术响应分析') + '：\n' + text
                source_context = '来源章节：\n' + item['source_heading'] if item.get('source_heading') else ''
                original = source_links(text)
                # The source is supplemental. Never reduce a record to the
                # substring that matched, or split its conditions from it.
                extra = supplement(original)
                if task == 'G07-C':
                    referenced = normalized('\n'.join([text, source_context, extra]))
                    selected = [row for row in self.state.get('retained_material_requirements', [])
                                if row['category'] != 'C' and len(key := label_key(row['path'][-1])) >= 3
                                and key in referenced]
                    if selected:
                        extra = '\n\n'.join(filter(None, (extra, '已归属现有栏目的证明要求（随所属栏目处理）：\n' +
                            directory_cleanup.render_material_requirements(selected))))
                return TextMaterial(body, source_context, extra)
            links = {}
            source_ids = self.analysis_source_ids(item)
            records = [r for r in self.sources(category) if source_ids.intersection(r['source']['element_ids'])]
            def source_links(text):
                if text not in links:
                    links[text] = anchored_records(text, records)
                return links[text]
            # Incoming analysis alone has a reading threshold. The accumulated
            # complete directory stays in every request and is checked against
            # the actual hard window, not split into independently generated chapters.
            pieces = self.adaptive.split(task, item, material, body_limit=self.config.long_input_threshold_tokens,
                context='完整目录与分析材料共同预算', request_only=True)
            pending = deque(pieces)
            while pending:
                part = pending.popleft()
                if part.get('blocked'):
                    continue
                # A preceding part may have created or grown the directory.
                request = material(part['text'])
                if not self.fits(task, request):
                    smaller = self.adaptive.split(task, part, material,
                        body_limit=self.config.split_target_tokens, request_only=True,
                        context='目录更新后的完整请求预算')
                    pending.extendleft(reversed(smaller))
                    continue
                label = {'G06-B': 'B完整目录展开', 'G07-C': 'C完整目录补充', 'G07-C-INIT': 'C初始目录起草'}[task]
                old = parse(current['text'], allow_flat=True).roots if current else []
                mappings = self.correspondences(old)
                b_proofs = proof_requirements(old, self.sources('B'), mappings)
                result = await self.attempt(task, request, self.refs([current, part]), label,
                    **({'current_tree': self.model_tree(current), 'known_proofs': b_proofs}
                       if task in {'G06-B', 'G07-C'} else {}))
                record = {'category': category, 'task_type': task, 'input_artifact_id': part['artifact_id'],
                    'before_version': current.get('directory_version_artifact_id') if current else None,
                    'output_artifact_id': result['artifact_id'] if result else None, 'status': 'failed'}
                if result and not result.get('no_content'):
                    try:
                        candidate = parse(result['text'], allow_flat=True)
                        if candidate.status != 'parse':
                            raise TaskExecutionError('完整候选结构仍不明确')
                        title_repairs = directory_cleanup.clean_attachment_labels(candidate.roots, self.sources('A')) if (
                            category == 'B' or task == 'G07-C-INIT') else []
                        candidate_roots, form_cuts = deviation_forms.reconcile(candidate.roots, ())
                        proofs = b_proofs
                        bound = {(p['object'], p['proof'], tuple(p['source']['element_ids']), p['source'].get('row'))
                                 for p in proofs if p['path']}
                        for proof in proof_requirements(candidate_roots, self.sources('B'), mappings):
                            ref = proof['source']
                            if proof['path'] and (proof['object'], proof['proof'], tuple(ref['element_ids']), ref.get('row')) not in bound:
                                proofs.append(proof)
                        linked = source_links(part['text'])
                        effective, actions = merge_whole(old, candidate_roots,
                            correspondences=mappings, proofs=proofs,
                            conditional=conditional_limits(linked) if category == 'C' else (),
                            removed_scope=[*self.cleanup_paths(),
                                           *self.state.get('final_scope', {}).get('removed_paths', []),
                                           *self.state.get('final_scope', {}).get('removed_original_paths', [])],
                            transparent_scope=self.state.get('final_scope', {}).get('lifted_paths', []) if category == 'C' else (),
                            protected_forms=[path for path, node in headings(
                                self.artifacts.get(current['directory_version_artifact_id'])['nodes'])
                                if node.get('independent_form')] if current else ())
                        removed = list(form_cuts)
                        if category == 'B':
                            removed.extend({'path': list(entry['path']), 'kind': 'material', 'reason': '评分证明归入所属栏目'}
                                           for entry in actions['pending'] if entry.get('proof_owner'))
                        if category == 'B' and actions['additions']:
                            a_records = self.sources('A')
                            b_records = self.sources('B')
                            effective, cuts = directory_cleanup.clean_draft(effective,
                                bound_formats(effective, self.formats()), a_records=a_records, b_records=b_records,
                                records=[*a_records, *b_records, *self.sources('C')],
                                additions=actions['additions'])
                            removed.extend(cuts)
                            if cuts:
                                removed_paths = [tuple(entry['path']) for entry in cuts]
                                actions['additions'] = [path for path in actions['additions'] if not any(
                                    path[:len(cut)] == cut for cut in removed_paths)]
                        before = render(old)
                        if result.get('unplaced_titles'):
                            actions['pending'].append({'titles': result['unplaced_titles'], 'reason': '平排候选中缺少可核实的归属'})
                        if actions['pending']:
                            self.issues.extend({'kind': 'whole_update_pending', 'task_type': task,
                                'candidate': result['artifact_id'], **entry} for entry in actions['pending'])
                        adjusted = self.adaptive.save(render(effective), self.refs([current, part, result, linked]),
                            original_candidate_artifact_id=result['artifact_id'], whole_update=actions, source_links=linked,
                            title_repairs=title_repairs, **({'cleanup_removals': removed} if removed else {}))
                        self.record_cleanup(task, adjusted, removed)
                        if not effective:
                            raise TaskExecutionError('没有可采用的目录条目；原答已留档')
                        if task == 'G07-C-INIT' and not deviation_forms.substantive(effective, a_records):
                            raise TaskExecutionError('C 起草未形成实质章节；保留原目录和分析材料')
                        if current is None or before != adjusted['text']:
                            current = self.adopt(adjusted, 'expanded' if category == 'B' else 'draft', allow_flat=True)
                        record['adoption_artifact_id'] = adjusted['artifact_id']
                        record.update(status='partial' if actions['pending'] else 'processed',
                                      after_version=current['directory_version_artifact_id'])
                    except TaskExecutionError as exc:
                        self.unprocessed.append({'task_type': task, 'scope': '完整目录更新',
                            'parents': self.refs([current, part, result]), 'error': str(exc)})
                elif result:
                    self.unprocessed.append({'task_type': task, 'scope': '完整目录更新',
                        'parents': self.refs([current, part, result]), 'error': '非空输入回复无；保留上版与未处理材料'})
                self.state.setdefault('material_consumption', []).append(record)
                if task == 'G07-C-INIT' and current and deviation_forms.substantive(
                        parse(current['text'], allow_flat=True).roots, a_records):
                    prepared = await self.prepare_c_directory(current)
                    if not prepared or not deviation_forms.substantive(parse(prepared['text'], allow_flat=True).roots, a_records):
                        current = prepared
                        continue
                    current = prepared
                    task = 'G07-C'
                    if self.state['c_generation_route']['route'] == 'c_only':
                        self.issues[:] = [issue for issue in self.issues if issue.get('kind') != 'no_framework']
                    if initialize_only:
                        self.save_generated_directory('draft', current)
                        return
        key = 'expanded' if category == 'B' else 'draft'
        if category == 'B':
            roots, retained = self.collect_material_requirements(current, 'B')
            self.update_scoring_proof_gaps(roots, retained)
        self.save_generated_directory(key, current)

    def save_generated_directory(self, key, current):
        self.state[key] = current
        if current:
            write_atomic(self.run_dir / f'stages/{key}/directory.txt', current['text'])

    async def expanded(self):
        await self.generate('B')

    async def draft(self):
        writeup = self.config.directory_route == 'writeup'
        await self.generate('C', initialize_only=writeup)
        if writeup:
            if baseline := self.state.get('c_baseline'):
                self.state['directory_writeup'] = await directory_writeup.write(self, baseline)
            else:
                self.unprocessed.append({'task_type': WRITEUP_TASK, 'scope': '固定目录',
                    'error': '未形成可用于补写的目录', 'parents': self.refs([self.state['expanded'], self.state['analyses']['C']])})

    async def prepare_c_directory(self, current):
        cleaned = await self.finalize_scope(current)
        if any(item.get('kind') == 'empty_after_scope' for item in self.state['final_scope']['pending']):
            self.issues.append({'kind': 'empty_after_scope', 'reason': '清理后无可用目录',
                                'parents': self.refs(current)})
            return None
        nodes = self.artifacts.get(cleaned['directory_version_artifact_id'])['nodes']
        cleaned = self.edit_directory(cleaned, 'directory_title_notes', final_scope.presentation_edits(nodes), [])
        roots, retained = self.collect_material_requirements(cleaned, 'ABC')
        self.update_scoring_proof_gaps(roots, retained)
        self.state['c_baseline'] = cleaned
        return cleaned

    def edit_directory(self, current, stage, edits, evidence):
        if not edits:
            return current
        version = current['directory_version_artifact_id']
        aid = self.artifacts.put('directory_program_plan', {'stage': stage, 'edits': edits},
                                 parents=list(dict.fromkeys(self.refs([current, evidence]))))
        decision = self.history.edit('main', identity('overall_', [stage, aid]), aid,
                                     expected_parent=version, edits=edits)
        self.tree_decisions.append(decision)
        version = decision['version_artifact_id']
        return self.adaptive.save(self.history.render_version(version), [aid, version],
                                  directory_version_artifact_id=version,
                                  directory_decision_artifact_id=decision['decision_artifact_id'])

    async def finalize_scope(self, current):
        version = current['directory_version_artifact_id']
        nodes = self.artifacts.get(version)['nodes']
        roots = parse(current['text'], allow_flat=True).roots
        sources = {cat: self.sources(cat) for cat in 'ABC'}
        correspondences = self.correspondences(roots)
        edits, candidates, pending = directory_cleanup.inspect(nodes, roots, sources, correspondences)
        enabled = final_scope.approved()
        replies, judgments = [], {}
        if enabled and candidates:
            entries = [(i, candidate) for i, candidate in enumerate(candidates, 1) if candidate['records']]
            def fits(group):
                return self.fits(final_scope.TASK, final_scope.material(group))
            used = 0
            for group in pack_items(entries, fits):
                if used >= final_scope.MAX_BATCHES:
                    break
                if not fits(group):
                    continue
                used += 1
                reply = await self.attempt(final_scope.TASK, final_scope.material(group),
                    list(dict.fromkeys(self.refs([current, group]))), '判断末端待定范围')
                if reply:
                    replies.append(reply['artifact_id'])
                    judgments.update(final_scope.parse_judgments(reply['text'], group))
            if judgments:
                edits, _, pending = directory_cleanup.inspect(nodes, roots, sources, correspondences, judgments)
        result = self.edit_directory(current, 'final_scope', edits, [sources, replies])
        changes = {edit['node_id']: edit['action'] for edit in edits if edit['action'] in {'remove', 'lift'}}
        original_paths, retained_paths, removed_paths, lifted_paths = {None: ()}, {None: ()}, [], []
        divisions = []
        for node in nodes:
            node_id = node['node_id']
            parent, title = node['parent_id'], node['title']
            original_paths[node_id] = (*original_paths[parent], title)
            path = retained_paths[parent]
            if changes.get(node_id) != 'lift':
                path = (*path, title)
            retained_paths[node_id] = path
            if changes.get(node_id) == 'remove':
                removed_paths.append(list(path))
            if changes.get(node_id) == 'lift':
                for lifted in (list(original_paths[node_id]), [*path, title]):
                    if lifted not in lifted_paths:
                        lifted_paths.append(lifted)
                if DIVISION.fullmatch(label_key(without_attachment_reference(NUMBERED.sub('', title)))):
                    divisions.append({'node_id': node_id, 'path': list(original_paths[node_id]),
                                      'sources': directory_cleanup.division_sources(node, sources['A'])})
        if 'lift' in changes.values() and correspondences:
            surviving = self.artifacts.get(result['directory_version_artifact_id'])['nodes']
            kept = [retained_paths[node['node_id']] for node in surviving]
            aliases = self.state.setdefault('ab_correspondences', [])
            for entry in correspondences:
                old = tuple(entry['a_path'])
                matches = [node['node_id'] for node in surviving if original_paths[node['node_id']] == old]
                if len(matches) == 1 and (path := retained_paths[matches[0]]) != old and kept.count(path) == 1:
                    rebased = {**entry, 'a_path': list(path)}
                    if rebased not in aliases:
                        aliases.append(rebased)
        applied_paths = [{'node_id': node_id, 'action': action, 'original_path': list(original_paths[node_id]),
                          'work_path': list(retained_paths[node_id])} for node_id, action in changes.items()]
        self.state['final_scope'] = {'input_version': version, 'output_version': result['directory_version_artifact_id'],
            'model_status': 'enabled' if enabled else 'pending_prompt_approval', 'replies': replies,
            'judgments': judgments, 'edits': edits, 'paths': applied_paths, 'pending': pending, 'candidates': candidates,
            'removed_paths': removed_paths, 'removed_original_paths': [list(original_paths[node_id])
                for node_id, action in changes.items() if action == 'remove'], 'lifted_paths': lifted_paths, 'divisions': divisions}
        self.record_cleanup('final_scope', result, [
            {'path': list(path), 'kind': 'material', 'reason': '真实证明材料栏目'}
            for edit in edits for path in edit.get('material_paths', ())])
        return result

    def annotate_new_materials(self, current):
        baseline = self.state['c_baseline']['directory_version_artifact_id']
        existing = {node['node_id'] for node in self.artifacts.get(baseline)['nodes']}
        nodes = self.artifacts.get(current['directory_version_artifact_id'])['nodes']
        sources = {category: self.sources(category) for category in 'ABC'}
        edits = list(final_scope.material_annotations(nodes, sources, existing))
        return self.edit_directory(current, 'directory_new_materials', edits, sources)

    async def directory(self):
        if self.config.directory_route == 'writeup':
            return
        current = self.state['draft']
        if not current or not current.get('directory_version_artifact_id'):
            return
        initial = current['directory_version_artifact_id']
        before_cleanup = self.state.get('final_scope', {}).get('input_version', initial)
        initial_roots = parse(self.history.render_version(before_cleanup), allow_flat=True).roots
        old_aliases = self.correspondences(initial_roots)
        old_paths = {None: ()}
        for node in self.artifacts.get(before_cleanup)['nodes']:
            old_paths[node['node_id']] = (*old_paths[node['parent_id']], node['title'])
        if self.state.get('c_baseline') and initial != self.state['c_baseline']['directory_version_artifact_id']:
            current = self.annotate_new_materials(current)
        roots = parse(current['text'], allow_flat=True).roots
        version_nodes = self.artifacts.get(current['directory_version_artifact_id'])['nodes']
        parent_paths = {None: ()}
        by_path = {}
        hidden = set()
        for node in version_nodes:
            node_id, parent = node['node_id'], node['parent_id']
            path = parent_paths[node_id] = (*parent_paths[parent], node['title'])
            by_path.setdefault(path, []).append(node_id)
            if node.get('hide_in_directory') or parent in hidden:
                hidden.add(node_id)
        material_nodes = hidden | {n['node_id'] for n in version_nodes if n.get('material_requirement')}
        aliases = self.correspondences(roots)
        ids_by_old_path = {}
        for node_id, path in old_paths.items():
            ids_by_old_path.setdefault(path, []).append(node_id)
        for entry in old_aliases:
            original_ids = ids_by_old_path.get(tuple(entry['a_path']), [])
            if len(original_ids) == 1 and (path := parent_paths.get(original_ids[0])) and len(by_path[path]) == 1:
                rebased = {**entry, 'a_path': list(path)}
                if rebased not in aliases:
                    aliases.append(rebased)
        targets = stage4_dimensions.targets(roots, self.sources('B'), aliases)
        entries = [(i, path, target) for i, (path, target) in enumerate(
            ((path, target) for path, target in targets.items()
             if len(by_path.get(path, [])) == 1 and by_path[path][0] not in material_nodes), 1)]
        enabled = stage4_dimensions.approved()
        self.state['dimension_status'] = 'no_eligible_objects' if not entries else 'pending_prompt_approval'
        decisions, additions = [], []
        for group in pack_items(entries, lambda group: self.fits('G08', stage4_dimensions.material(group))):
            material = stage4_dimensions.material(group)
            if not self.fits('G08', material):
                self.issues.append({'kind': 'dimension_pending', 'detail': '完整评分记录超窗', 'paths': [p for _, p, _ in group]})
                continue
            if not enabled:
                decisions.append({'preview': self.messages('G08', material)})
                continue
            result = await self.attempt('G08', material, self.refs([current, [target['records'] for _, _, target in group]]),
                                        '选择主观评价维度')
            if result:
                changes, rejected = stage4_dimensions.apply_choices(result['text'], group)
                additions.extend(changes)
                decisions.append({'reply': result['artifact_id'], 'additions': changes, 'pending': rejected})
                self.issues.extend({'kind': 'dimension_pending', **entry} for entry in rejected)
        if enabled and entries:
            self.state['dimension_status'] = 'processed' if decisions and not any(
                x.get('task_type') == 'G08' for x in self.unprocessed) and not any(
                x.get('kind') == 'dimension_pending' for x in self.issues) else 'incomplete'
        self.state['dimension_decisions'] = decisions
        if additions:
            grouped = {}
            for addition in additions:
                path = addition['path']
                node_id = by_path[path[:-1]][0]
                grouped.setdefault(node_id, []).append({'title': path[-1], 'dimension': addition})
            current = self.edit_directory(current, 'directory_dimensions',
                [{'node_id': node_id, 'action': 'append', 'nodes': items} for node_id, items in grouped.items()], decisions)
        notes = final_scope.presentation_edits(self.artifacts.get(current['directory_version_artifact_id'])['nodes'])
        current = self.edit_directory(current, 'directory_presentation', notes, [])
        self.state['presented'] = current
        version = current['directory_version_artifact_id']
        write_atomic(self.run_dir / 'stages/initial_directory.txt', self.history.render_version(initial))
        write_atomic(self.run_dir / 'stages/initial_directory_numbered.txt', self.history.render_version(initial, numbered=True))
        self.state['presentation'] = {
            'plain': self.history.render_version(version, display=True, numbered=True),
            'markdown': self.history.render_version(version, display=True, numbered=True, markdown=True),
        }

    async def run(self, document=None, *, resume=False, stage_input=None):
        if self.config.stop_after not in OVERALL_STAGES:
            raise ValueError('新整体流程不接受旧evaluation/merged/supplemented终点')
        target = OVERALL_STAGES.index(self.config.stop_after)
        if target > OVERALL_STAGES.index(self.last_implemented):
            raise ValueError('此阶段提交尚未实现所请求的终点')
        previous = self.repository.get_run()
        source_files = capture_source()
        signature = identity('source_', {k: v['sha256'] for k, v in source_files.items()})
        prompts = identity('prompts_', {task: self.messages(task, '') for task in TASKS})
        archive = StageArchive(self.run_dir, self.artifacts)
        imported, import_id = None, None
        if stage_input:
            if resume or previous:
                raise ValueError('阶段输入只允许用于新run')
            imported = archive.read_input(stage_input)
            if imported['data']['payload'].get('pipeline') != FLOW_VERSION:
                raise ValueError('不同业务流程的阶段产物不能静默复用')
            if imported['data']['stage'] == 'candidates':
                raise ValueError('候选阶段不导入；请使用organized或后续阶段')
            imported_state = imported['data']['payload']['state']
            if imported['data']['stage'] in {'draft', 'directory'} and (
                    self.config.directory_route == 'writeup' or imported_state.get('directory_route') == 'writeup'):
                raise ValueError('目录补写从 expanded 或更早阶段新建运行')
            if target <= OVERALL_STAGES.index(imported['data']['stage']):
                raise ValueError('终点必须在导入阶段之后')
            import_id = archive.import_input(imported)
            imported = {'data': imported['data']}
            document = Document.model_validate(self.artifacts.get(imported['data']['document_artifact_id']))
        if resume:
            old_config = dict(previous.get('config_snapshot', {}))
            old_stop = old_config.pop('stop_after', 'directory')
            if not previous or any((previous.get('flow_version') != FLOW_VERSION,
                    previous.get('source_identity') != signature, previous.get('prompt_identity') != prompts,
                    old_config != self.config.model_dump(mode='json', exclude={'stop_after'}))):
                raise ValueError('resume源码、配置或prompt不同；请新建run')
            if target < OVERALL_STAGES.index(old_stop):
                raise ValueError('阶段终点不能回退')
            document = Document.model_validate(self.artifacts.get(previous['document_artifact_id']))
            if previous.get('stage_import_id'):
                import_id = previous['stage_import_id']
                imported = {'data': self.artifacts.get(self.artifacts.get(import_id)['checkpoint_artifact_id'])}
        elif previous:
            raise ValueError('run已存在；请resume或新建run')
        if document is None:
            raise ValueError('需要阅读文档或显式阶段输入')
        document_id = (previous['document_artifact_id'] if previous else
            imported['data']['document_artifact_id'] if imported else
            self.artifacts.put('document', document.model_dump(mode='json')))
        snapshot = self.artifacts.put('runtime_source', {'files': source_files})
        self.manifest = {'run_id': previous['run_id'] if previous else identity('run_', [str(self.run_dir), now()]),
            'flow_version': FLOW_VERSION, 'code_version': __version__, 'rules_version': RULES_VERSION,
            'directory_route': self.config.directory_route,
            'source_identity': signature, 'source_snapshot_artifact_id': snapshot, 'prompt_identity': prompts,
            'config_snapshot': self.config.model_dump(mode='json'), 'document_artifact_id': document_id,
            'stage_import_id': import_id, 'status': 'running', 'stage': 'location',
            'started_at': previous['started_at'] if previous else now(), 'semantic_quality': 'not_evaluated',
                'prompt_status': 'stage4_base_authorized',
                'g08_prompt_status': 'approved' if stage4_dimensions.approved() else 'pending_user_approval',
                'final_scope_prompt_status': 'approved' if final_scope.approved() else 'pending_user_approval'}
        self.save_manifest()
        self.history = DirectoryHistory(self.repository, self.artifacts)
        self.adaptive = AdaptiveText(self)
        self.extraction = Extraction(self, document, document_id)
        self.source_cache, self.format_cache, self.deviation_cache = {}, None, None
        self.tree_decisions, checkpoints = [], []
        self.state = {'pipeline': FLOW_VERSION, 'organized': {c: [] for c in 'ABC'},
            'framework': None, 'technical': None, 'scope_actions': [], 'analyses': {'B': [], 'C': []},
            'expanded': None, 'draft': None}
        start = -1
        try:
            if imported:
                data = imported['data']
                self.state = data['payload']['state']
                self.issues = data['payload']['issues']
                self.unprocessed = data['payload']['unprocessed']
                self.extraction.selected = data['payload']['located_ranges']
                selection = data['selection_artifact_id']
                start = OVERALL_STAGES.index(data['stage'])
                if data['stage'] == 'organized':
                    scoped = map(self.adaptive.scope_a, self.state['organized']['A'])
                    self.state['organized']['A'] = [item for item in scoped if not item.get('no_content')]
                    self.state['organized']['B'] = [self.restore_b(item) for item in self.state['organized']['B']]
                if data['payload'].get('head_version') and not self.history.head('main'):
                    self.history.seed('main', data['payload']['head_version'])
                ranges = []
            else:
                for diagnostic in document.diagnostics:
                    self.issues.append({'kind': 'reader_diagnostic', 'detail': diagnostic})
                    if isinstance(diagnostic, dict) and diagnostic.get('kind', diagnostic.get('code')) in {
                            'unrepresented_reader_block', 'reader_fragment_coverage_gap_or_overlap',
                            'missing_table_content'}:
                        self.unprocessed.append({'scope': 'upstream_reader', 'diagnostic': diagnostic})
                ranges, selection = await self.extraction.locate()
            self.state['directory_route'] = self.config.directory_route
            async def organized_stage():
                async def one(located):
                    return await self.organize(located, selection)
                for category, items in await self.extraction.parallel(one, ranges):
                    self.state['organized'][category].extend(x for x in items if not x.get('no_content'))
                async def merge(category):
                    return category, await self.extraction.summarize(category, self.state['organized'][category])
                for category, items in await self.extraction.parallel(merge, 'ABC'):
                    self.state['organized'][category] = items
                    write_atomic(self.run_dir / f'stages/organized/{category}.md', '\n\n'.join(x['text'] for x in items))
            methods = {'organized': organized_stage, 'framework': self.framework, 'technical': self.technical,
                       'analyzed': self.analyze, 'expanded': self.expanded, 'draft': self.draft,
                       'directory': self.directory}
            for index, stage in enumerate(OVERALL_STAGES[:target + 1]):
                if index <= start:
                    continue
                self.manifest['stage'] = stage
                self.save_manifest()
                if stage in methods:
                    await methods[stage]()
                payload = {'pipeline': FLOW_VERSION, 'state': self.state, 'issues': self.issues,
                    'unprocessed': self.unprocessed, 'located_ranges': self.extraction.selected,
                    'head_version': self.history.head('main')}
                dependencies = self.refs([payload, self.stages, self.tree_decisions]) + [snapshot] + ([import_id] if import_id else [])
                checkpoints.append(archive.save(stage, payload, document_id=document_id, selection_id=selection,
                    provenance=self.manifest, parents=dependencies))
            current = next((self.state.get(k) for k in ('presented', 'draft', 'expanded', 'technical', 'framework') if self.state.get(k)), None)
            issues = [*self.issues, *self.state.get('material_requirement_pending', [])]
            status = 'incomplete' if self.unprocessed else 'completed_with_issues' if issues else 'completed'
            presentation_tasks = {'G08', final_scope.TASK}
            analysis_failed = any(x.get('processing_failed') or x.get('blocked')
                for values in self.state['analyses'].values() for x in values)
            stage4_completed = bool(target >= OVERALL_STAGES.index('draft') and self.state.get('draft')
                and self.state['draft']['text'].strip() and not analysis_failed
                and self.state.get('c_generation_route', {}).get('route') != 'c_fallback'
                and not any(str(x.get('task_type', '')).startswith(('G', 'R')) and x.get('task_type') not in presentation_tasks for x in self.unprocessed)
                and sum(x.get('task_type') not in presentation_tasks for x in self.unprocessed) ==
                self.state.get('generation_errors_start', len(self.unprocessed)))
            result = {'flow_version': FLOW_VERSION, 'status': status, 'stop_after': self.config.stop_after,
                'stage4_completed': stage4_completed,
                'semantic_quality': 'not_evaluated', 'directory_text': '', 'draft_text': current['text'] if current else '',
                'directory_state': 'initial_draft' if stage4_completed else 'stage_draft',
                'directory_version_artifact_id': current.get('directory_version_artifact_id') if current else None,
                'organized': {c: '\n\n'.join(x['text'] for x in xs) for c, xs in self.state['organized'].items()},
                'state': self.state, 'issues': issues, 'unprocessed_ranges': self.unprocessed,
                'stages': self.stages, 'checkpoints': checkpoints, 'tree_decisions': self.tree_decisions,
                'located_ranges': self.extraction.selected, 'stage_import_id': import_id,
                'completion_scope': ('固定目录及 C 原文补写；语义质量待逐项验收' if self.config.directory_route == 'writeup'
                                     else '整体目录初稿；未作整轮语义审阅或修订'),
                'presentation': self.state.get('presentation')}
            result_id = self.artifacts.put('run_result', result, parents=self.refs(result) + [document_id, selection, snapshot])
            self.manifest.update(status=status, stage='finished', finished_at=now(), result_artifact_id=result_id,
                                 unprocessed_ranges=self.unprocessed, issue_count=len(issues), model_stats=self.executor.stats)
            self.save_manifest()
            return result
        except BaseException as exc:
            self.manifest.update(status='cancelled' if isinstance(exc, asyncio.CancelledError) else 'failed',
                                 error=str(exc), finished_at=now())
            self.save_manifest()
            raise
