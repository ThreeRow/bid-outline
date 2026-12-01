"""Run A/B directory generation from one immutable organized checkpoint."""
import asyncio
from pathlib import Path
import json
import time

from bid_outline.export.markdown import write_atomic
from bid_outline.model.budget import BudgetExceeded, TaskExecutionError
from bid_outline.model.executor import CallLimitExceeded, ModelExecutor, OutputTruncated, utcnow
from bid_outline.model.markdown_writeup import headings
from bid_outline.model.text_directory import paths
from bid_outline.model.train_client import TrainClientError
from bid_outline.storage import ArtifactStore, VersionConflict
from bid_outline.storage.directory_history import DirectoryHistory, identity
from bid_outline.storage.runtime_source import capture_source
from bid_outline.storage.stages import StageArchive

from .dimensions import plan_dimensions
from .evidence import build_evidence
from .fixed_forms import project, register
from .inputs import has_writable_title
from .prompts import TASKS
from .reference_route import generate_reference_directory
from .review import ReviewInput, group_issues, run_reviews
from .revise import RevisionPlan
from .scope import administrative_submission, check_scope, notes_mention_technical_use, plan_scope, retain_proofs
from .sequential import run_sequential, scope_requirements
from .structure import candidate_details, check_fidelity, observe_draft, parse_reply
from .versions import DirectoryVersions, STREAM


FLOW = 'ab-directory-10'


class PendingModelResult(TaskExecutionError):
    """The provider may still hold a submitted job."""


class ABDirectoryRunner:
    def __init__(self, directory, config, client, repository, *, simulation=False, review=False,
                 sequential=False, reference_tree=False):
        self.directory, self.config = Path(directory), config
        self.repository = repository
        self.artifacts = ArtifactStore(directory)
        self.history = DirectoryHistory(repository, self.artifacts)
        self.executor = ModelExecutor(config, client, repository, self.artifacts, text_tasks=TASKS)
        self.output = self.directory / 'stages' / STREAM
        self.simulation = simulation
        self.review_enabled = review
        self.sequential_enabled = sequential or reference_tree
        self.reference_tree_enabled = reference_tree

    def save_manifest(self):
        self.repository.save_run(self.manifest)
        self.write_json(self.directory / 'manifest.json', self.manifest)

    @staticmethod
    def write_json(path, data):
        write_atomic(path, json.dumps(data, ensure_ascii=False, indent=2) + '\n')

    async def ask(self, step, task, materials, dependencies, *, output):
        started = time.monotonic()
        task_id = identity('ab_', [self.manifest['run_id'], step])
        attempt = {'step': step, 'task_type': task, 'output': output,
                   'materials': {key: len(text) for key, text in materials.items()},
                   'dependencies': dependencies, 'task_id': task_id}
        self.trace['attempts'].append(attempt)
        self.manifest['stage'] = step
        self.save_manifest()
        try:
            reply = await self.executor.execute(task, {
                'materials': materials, 'output': output, 'display_name': step,
            }, task_id=task_id, dependencies=dependencies)
        except TaskExecutionError as exc:
            calls = self.repository.list_attempts(task_id)
            pending = isinstance(exc, TrainClientError) and (
                exc.poll_resume_available or 'outcome uncertain' in str(exc)
                or (exc.status_code is None and exc.raw is None)
                or (exc.status_code is not None and exc.status_code >= 500))
            if isinstance(exc, BudgetExceeded):
                status = 'over_budget'
            elif isinstance(exc, OutputTruncated):
                status = 'truncated'
            elif isinstance(exc, CallLimitExceeded):
                status = 'call_limit'
            elif str(exc) == 'empty text response':
                status = 'empty_reply'
            else:
                status = 'provider_pending' if pending else 'call_failed'
            attempt.update(status=status, reason=str(exc),
                           call_ids=[call['call_id'] for call in calls])
            if pending:
                raise PendingModelResult(str(exc)) from exc
            if isinstance(exc, CallLimitExceeded):
                raise
            return None
        else:
            ref = self.repository.result_ref(task_id)
            attempt.update(status='no_content' if reply['no_content'] else 'received', **ref,
                           call_ids=[call['call_id'] for call in self.repository.list_attempts(task_id)])
            return {**reply, **ref}
        finally:
            attempt['seconds'] = round(time.monotonic() - started, 6)
            self.write_json(self.output / 'result.json', self.trace)

    def adopt(self, source, reply, style, *, raw=None, observation=None):
        tree = parse_reply(reply['text'], style, mixed_roots=source == 'A1')
        details = candidate_details(tree)
        if source == 'C' and tree.status == 'parse' and not has_writable_title(
                node.title for _, node in paths(tree.roots)):
            details.update(status='no_substantive_basis',
                           diagnostics=[*details['diagnostics'], {'code': 'c_draft_has_no_writable_title'}])
        if tree.status == 'parse' and observation is not None:
            fidelity = check_fidelity(observation, tree)
            details['draft_check'] = fidelity
            if fidelity['diagnostics']:
                details['status'] = 'structure_failed'
        candidate = {'source': source, 'reply_artifact_id': reply['artifact_id'], **details}
        dependencies = [reply['artifact_id'], self.versions.evidence_artifact_id]
        if raw is not None:
            dependencies.append(raw['artifact_id'])
        candidate_id = self.artifacts.put('ab_directory_candidate', candidate, parents=dependencies)
        candidate['artifact_id'] = candidate_id
        self.trace['candidates'].append(candidate)
        if details['status'] != 'parse':
            return False
        decision = self.versions.adopt(source, candidate_id, tree)
        self.trace.update(status='adopted', selected_source=source,
                          version_artifact_id=decision['version_artifact_id'],
                          decision_artifact_id=decision['decision_artifact_id'])
        self.trace['review_draft_artifact_id'] = (raw or reply)['artifact_id']
        self.trace['review_has_format_conversion'] = raw is not None
        self.restore_fixed_forms()
        if not self.sequential_enabled:
            self.clean_scope()
            self.complete_dimensions()
        return True

    def restore_fixed_forms(self):
        if not self.fixed_forms:
            return
        result = self.versions.restore_fixed_forms(self.trace['version_artifact_id'],
                                                   self.fixed_form_registry, self.fixed_forms)
        self.trace['fixed_forms']['restoration'] = result
        if 'decision_artifact_id' in result:
            self.trace.update(version_artifact_id=result['output_version'],
                              decision_artifact_id=result['decision_artifact_id'])

    def directory_sources(self):
        categories = ('A', 'B', 'C') if self.trace['selected_source'] == 'C' else ('A', 'B')
        return {category: self.source_records.get(category, []) for category in categories}

    def clean_scope(self, *, initial=False):
        version_id = self.trace['version_artifact_id']
        before = self.versions.read(version_id)['nodes']
        sources = self.directory_sources()
        details = {}
        if self.reference_tree_enabled:
            edits, pending, retained, proof_pending, transferred, archived = check_scope(
                before, sources, scope_requirements(self))
            details = {'writing_basis_transfers': transferred, 'archived_scope_nodes': archived}
        else:
            edits, pending = self.plan_legacy_scope(before, sources)
        output_id = version_id
        receipt = {}
        if edits:
            evidence_ids = list(dict.fromkeys(eid for edit in edits for eid in edit['evidence_ids']))
            receipt = self.versions.edit('technical_scope', expected_parent=version_id, edits=edits,
                                         evidence_ids=evidence_ids, reason='按技术标范围与材料用途清理')
            output_id = receipt['output_version']
            self.trace.update(version_artifact_id=output_id, decision_artifact_id=receipt['decision_artifact_id'])
        after = self.versions.read(output_id)['nodes'] if edits else before
        if not self.reference_tree_enabled:
            retained, proof_pending = retain_proofs(before, after, sources, edits)
        if self.reference_tree_enabled or receipt:
            removed_ids = {node['node_id'] for node in before} - {node['node_id'] for node in after}
            lifted_ids = {edit['node_id'] for edit in edits if edit['action'] == 'lift'}
            pending_ids = {item.get('node_id') for item in pending}
            pending_paths = {tuple(item['path']) for item in [*pending, *proof_pending] if 'path' in item}
            review = []
            for path, node in headings(before):
                node_id = node['node_id']
                marker = ('【提升子项】' if node_id in lifted_ids else
                          '【非范围】' if node_id in removed_ids else
                          '【待核】' if self.reference_tree_enabled and (
                              node_id in pending_ids or path in pending_paths) else '')
                review.append('  ' * (len(path) - 1) + path[-1] + marker)
            review_text = '\n'.join(review) + '\n'
            write_atomic(self.output / 'scope_review.txt', review_text)
            if self.reference_tree_enabled:
                review_file = 'sequential/pre_scope/scope_review.txt' if initial else 'scope_review.txt'
                if initial:
                    write_atomic(self.output / review_file, review_text)
                details['review_file'] = review_file
        result = {'input_version': version_id, 'output_version': output_id, 'actions': edits,
                  'pending': pending, 'retained_material_requirements': retained,
                  'material_requirement_pending': proof_pending, **details, **receipt}
        if self.sequential_enabled and edits:
            after_ids = {row['node_id'] for row in after}
            result['archived_administrative_requirements'] = [
                {'node_id': row['node_id'], 'title': row['title'],
                 'writing_basis': row['writing_basis'],
                 'writing_basis_sources': row.get('writing_basis_sources', [])}
                for row in before if row['node_id'] not in after_ids and row.get('writing_basis')
                and administrative_submission(row['title'])]
        parents = [version_id, self.versions.evidence_artifact_id]
        if receipt:
            parents.append(receipt['artifact_id'])
        artifact_id = self.artifacts.put('ab_directory_scope', result, parents=parents)
        self.write_json(self.output / 'scope.json', {**result, 'artifact_id': artifact_id})
        self.trace['scope'] = {'artifact_id': artifact_id, 'input_version': version_id,
                               'output_version': output_id, 'actions': len(edits),
                               'pending': len(pending) + len(proof_pending)}
        if self.reference_tree_enabled:
            self.trace['scope']['review_file'] = details['review_file']

    def plan_legacy_scope(self, before, sources):
        protected = set()
        if self.sequential_enabled:
            protected = {row['node_id'] for row in scope_requirements(self)}
            parents = {row['parent_id'] for row in before}
            for row in before:
                node_id = row['node_id']
                notes = row.get('writing_basis', ())
                if row.get('fixed_form_id') or row.get('independent_form'):
                    protected.add(node_id)
                elif notes or row.get('sequential_a_specified'):
                    if (node_id in parents or not administrative_submission(row['title']) or
                            notes_mention_technical_use(notes)):
                        protected.add(node_id)
        return plan_scope(before, sources, sequential=self.sequential_enabled, preserve_structure=protected)

    def complete_dimensions(self):
        version_id = self.trace['version_artifact_id']
        nodes = self.versions.read(version_id)['nodes']
        edits, covered, pending = plan_dimensions(nodes, self.source_records.get('B', []))
        output_id, receipt = version_id, {}
        if edits:
            evidence_ids = list(dict.fromkeys(eid for edit in edits for eid in edit['evidence_ids']))
            receipt = self.versions.edit('subjective_dimensions', expected_parent=version_id, edits=edits,
                                         evidence_ids=evidence_ids, reason='按原文评审对象补齐未覆盖的主观维度')
            output_id = receipt['output_version']
            self.trace.update(version_artifact_id=output_id, decision_artifact_id=receipt['decision_artifact_id'])
        result = {'input_version': version_id, 'output_version': output_id,
                  'actions': edits, 'covered': covered, 'pending': pending}
        if receipt:
            result['edit_result_artifact_id'] = receipt['artifact_id']
            result['changes'] = receipt['changes']
        parents = [version_id, self.versions.evidence_artifact_id, self.trace['scope']['artifact_id']]
        if receipt:
            parents.append(receipt['artifact_id'])
        artifact_id = self.artifacts.put('ab_directory_dimensions', result, parents=parents)
        self.write_json(self.output / 'dimensions.json', {**result, 'artifact_id': artifact_id})
        self.trace['dimensions'] = {'artifact_id': artifact_id, 'input_version': version_id,
                                    'output_version': output_id, 'added': sum(len(edit['nodes']) for edit in edits),
                                    'covered': len(covered), 'pending': len(pending)}

    async def generate(self, basis, basis_id):
        raw = await self.ask('generate_free', 'AB-GENERATE', basis, [basis_id], output='free')
        if raw and not raw['no_content']:
            observation = observe_draft(raw['text'])
            if observation[2]:
                for step, source, style in (('format_indent', 'indent', 'indent'),
                                             ('format_markdown', 'markdown_recovery', 'markdown')):
                    reply = await self.ask(step, 'AB-FORMAT', {'draft': raw['text']},
                                           [raw['artifact_id']], output=style)
                    if reply and self.adopt(source, reply, style, raw=raw, observation=observation):
                        return
                last = self.trace['attempts'][-1]
                reason = f'Markdown 补救未采用（{self.trace["candidates"][-1]["status"]}）' if (
                    last['status'] in {'received', 'no_content'}) else f'Markdown 补救失败（{last["status"]}）'
            else:
                reason = '自由原答中没有可辨认目录'
        else:
            reason = f'自由生成未形成目录（{self.trace["attempts"][-1]["status"]}）'
        self.trace['fallback_reason'] = reason
        analysis = await self.ask('a1_analyze', 'AB-ANALYZE', basis, [basis_id], output='markdown')
        if not analysis or analysis['no_content']:
            self.trace['reason'] = 'A1 分析未产生可用内容'
            return
        reply = await self.ask('a1_generate', 'AB-GENERATE', {**basis, 'prior_analysis': analysis['text']},
                               [basis_id, analysis['artifact_id']], output='markdown')
        if not reply or not self.adopt('A1', reply, 'markdown'):
            self.trace['reason'] = 'A1 生成未形成可采用的目录'

    async def draft_from_c(self, basis, basis_id):
        status = 'source_gap' if basis['source_gap'] else 'no_substantive_basis'
        self.trace['c_draft'] = draft = {
            'trigger': status,
            'reason': '当前已采用的 A/B 中未确认到可编排的实质主干',
            'retained_ab_materials': list(basis['materials']),
            'artifact_ids': basis['artifact_ids']['C'],
            'status': 'no_c_material',
        }
        if not basis['c_materials']:
            self.trace.update(status=status, reason='未确认到 A/B 实质主干，当前检查点无可用 C 整理结果')
            return

        draft['status'] = 'started'
        reply = await self.ask('c_draft', 'C-DRAFT', basis['c_materials'], [basis_id], output='markdown')
        if reply and self.adopt('C', reply, 'markdown'):
            draft['status'] = 'adopted'
            return
        draft['status'] = (self.trace['candidates'][-1]['status'] if reply and not reply['no_content']
                           else self.trace['attempts'][-1]['status'])
        self.trace.update(status='c_draft_unadopted', reason='C 起草未形成可采用的技术目录')

    def review_context(self, version, basis):
        draft_id = self.trace.get('review_draft_artifact_id')
        source = self.trace['selected_source']
        compare_draft = self.trace.get('review_has_format_conversion', source in {'indent', 'markdown_recovery'})
        if not draft_id:
            for candidate in self.trace.get('candidates', ()):
                if candidate['source'] == source and candidate['status'] == 'parse':
                    parents = self.artifacts.envelope(candidate['artifact_id'])['parents']
                    draft_id = parents[-1] if compare_draft and len(parents) >= 3 else candidate['reply_artifact_id']
                    break
        rows = self.versions.read(version)['nodes']
        retained = []
        if scope := self.trace.get('scope'):
            retained.extend(self.artifacts.get(scope['artifact_id']).get('retained_material_requirements', []))
        retained.extend(self.trace.get('retained_writing_requirements', []))
        sources = self.directory_sources()
        materials = {**basis['materials'], **basis['c_materials']}
        organized = {category: materials[key] for category in sources
                     if (key := f'{category.lower()}_organized') in materials}
        context = ReviewInput(rows, sources,
                              organized=organized,
                              draft=self.artifacts.get(draft_id)['text'] if draft_id else '',
                              compare_draft=compare_draft, retained=retained)
        initial = self.versions.read(version)
        while initial['parent_version_id'] is not None:
            initial = self.versions.read(initial['parent_version_id'])
        original = ReviewInput(initial['nodes'], {})
        old_rows = {row['node_id']: row for row in original.rows}
        current = {row['node_id']: row for row in rows}
        changes = [f'移出：{original.path_text(node)}' for node in old_rows if node not in current]
        for node, row in current.items():
            if node not in old_rows:
                changes.append(f'增加：{context.path_text(node)}')
            elif row['parent_id'] != old_rows[node]['parent_id'] or row['title'] != old_rows[node]['title']:
                changes.append(f'调整：{original.path_text(node)} → {context.path_text(node)}')
        context.program_changes = '\n'.join(changes)
        return context, draft_id

    async def ask_optional(self, step, task, materials, dependencies, *, output):
        try:
            return await self.ask(step, task, materials, dependencies, output=output)
        except (PendingModelResult, CallLimitExceeded):
            return None

    async def ask_review(self, step, task, material, dependencies):
        reply = await self.ask_optional(step, task, {'review_material': material}, dependencies, output='json')
        return reply, self.trace['attempts'][-1]['status']

    async def review_directory(self, *, confirmed=None, reused=None, review=True):
        version = self.trace['version_artifact_id']
        basis_id = self.trace['basis_artifact_id']
        basis = self.artifacts.get(basis_id)
        context, draft_id = self.review_context(version, basis)
        parents = [version, basis_id, self.versions.evidence_artifact_id]
        if draft_id:
            parents.append(draft_id)
        input_record = {'version': version, 'nodes': context.refs,
                        'basis_artifact_id': basis_id,
                        'organized': {category: {'artifact_ids': basis['artifact_ids'].get(category, [])}
                                      for category in context.organized},
                        'draft_artifact_id': draft_id,
                        'compare_draft': context.compare_draft, 'program_changes': context.program_changes,
                        'retained_writing_requirements': context.organized_retained,
                        'evidence': {ref: row['evidence_id'] for ref, row in context.evidence.items()}}
        input_id = self.artifacts.put('ab_review_input', input_record, parents=parents)
        self.write_json(self.output / 'review_input.json', {**input_record, 'artifact_id': input_id})
        if reused and reused['version'] == version and reused['input_artifact_id'] == input_id:
            artifact_id, dimensions = reused['artifact_id'], reused['dimensions']
            groups = reused['groups'] if 'groups' in reused else group_issues(dimensions)
        else:
            dimensions = await run_reviews(self.ask_review, context, [input_id]) if review else {}
            groups = group_issues(dimensions)
            parents = [input_id, *(x['reply_artifact_id'] for x in dimensions.values() if x.get('reply_artifact_id'))]
            record = {'version': version, 'input_artifact_id': input_id, 'dimensions': dimensions, 'groups': groups}
            artifact_id = self.artifacts.put('ab_directory_review', record, parents=parents)
        review_result = {'version': version, 'input_artifact_id': input_id, 'dimensions': dimensions,
                         'groups': groups, 'artifact_id': artifact_id}
        self.trace['review'] = review_result
        self.write_json(self.output / 'review.json', review_result)
        if confirmed is not None:
            await self.revise_directory(context, version, artifact_id, confirmed)

    async def revise_directory(self, context, version, review_id, confirmed):
        dependencies = [version, review_id, self.versions.evidence_artifact_id]
        result = {'input_version': version, 'output_version': version, 'status': 'invalid_confirmation'}
        try:
            plan = RevisionPlan(context, version, confirmed, self.trace['review']['dimensions'])
        except (ValueError, RecursionError) as exc:
            result['error'] = str(exc)
        else:
            plan_id = self.artifacts.put('ab_directory_revision_plan', {
                'input_version': version, 'changes': plan.changes, 'retained_requirements': plan.retained,
                'review_issues': sorted(plan.issue_refs),
            }, parents=dependencies)
            dependencies.append(plan_id)
            result['plan_artifact_id'] = plan_id
            if not plan.changes:
                result['status'] = 'retained_only' if plan.retained else 'no_edits'
            else:
                reply, result['status'] = await self.ask_review('revise', 'AB-REVISE', plan.material(), [plan_id])
                if reply:
                    dependencies.append(reply['artifact_id'])
                    try:
                        tree, bindings = plan.verify(reply['text'])
                    except (ValueError, RecursionError) as exc:
                        result.update(status='rejected', error=str(exc))
                    else:
                        checked = self.artifacts.put('ab_directory_revision_checked', {
                            'input_version': version, 'plan_artifact_id': plan_id, 'bindings': bindings,
                        }, parents=dependencies)
                        dependencies.append(checked)
                        try:
                            decision = self.versions.revise(version, checked, tree, bindings)
                        except VersionConflict as exc:
                            result.update(status='version_conflict', error=str(exc))
                        else:
                            output_version = decision['version_artifact_id']
                            result.update(status='adopted', output_version=output_version,
                                          decision_artifact_id=decision['decision_artifact_id'])
                            dependencies.append(decision['decision_artifact_id'])
                            self.trace.update(version_artifact_id=output_version,
                                              decision_artifact_id=decision['decision_artifact_id'])
            if result['status'] in {'adopted', 'retained_only'} and plan.retained:
                result['retained_writing_requirements'] = plan.retained
                bank = self.trace.setdefault('retained_writing_requirements', [])
                for item in plan.retained:
                    if item not in bank:
                        bank.append(item)
            if result['status'] in {'adopted', 'retained_only'}:
                result['resolved_review_issues'] = sorted(plan.issue_refs)
        result['artifact_id'] = self.artifacts.put('ab_directory_revision', result, parents=dependencies)
        self.trace['revise'] = result
        self.write_json(self.output / 'revise.json', result)

    async def review_from_run(self, source_dir, *, confirmed=None):
        started = time.monotonic()
        source = ArtifactStore(source_dir)
        manifest = json.loads((source_dir / 'manifest.json').read_text(encoding='utf-8'))
        if not manifest['flow_version'].startswith('ab-directory-') or manifest['status'] not in {
                'completed', 'completed_with_issues'}:
            raise ValueError('Review source must be a finished A/B directory run')
        result_id = manifest['ab_directory_result_artifact_id']
        envelope = source.envelope(result_id)
        archived = envelope['data']
        if envelope['kind'] != 'ab_directory_result' or not archived.get('version_artifact_id'):
            raise ValueError('Review source must have an adopted candidate tree')
        pending, copied = [result_id, archived['version_artifact_id']], set()
        while pending:
            artifact = pending.pop()
            if artifact in copied:
                continue
            record = self.artifacts.import_envelope(source, artifact)
            copied.add(artifact)
            pending.extend(record['parents'])
        evidence_id = archived['evidence_artifact_id']
        evidence = self.artifacts.get(evidence_id)
        reference_run = (archived.get('sequential', {}).get('route') == 'reference_tree'
                         or bool(archived.get('references')))
        self.versions = DirectoryVersions(self.history, evidence_id, preserve_chapter_references=reference_run)
        self.history.seed(STREAM, archived['version_artifact_id'])
        self.source_records = {category: group['records'] for category, group in evidence['categories'].items()}
        basis_id = archived['basis_artifact_id']
        basis = self.artifacts.get(basis_id)
        self.trace = {key: value for key, value in archived.items() if key not in {'attempts', 'review', 'revise'}}
        self.trace.update(attempts=[], source_directory_result=result_id, source_directory_run=str(source_dir))
        self.start_manifest(basis, manifest['stage_import_id'])
        self.write_json(self.output / 'evidence.json', {**evidence, 'artifact_id': evidence_id})
        try:
            reused = archived.get('review') if confirmed is not None else None
            await self.review_directory(confirmed=confirmed, reused=reused, review=confirmed is None)
        except asyncio.CancelledError:
            self.trace.update(status='cancelled', reason='运行已取消')
            raise
        except Exception as exc:
            self.trace.update(status='failed', reason=str(exc))
            raise
        finally:
            self.finish(started, basis, basis_id)
        return self.summary()

    def start_manifest(self, basis, stage_import_id):
        self.manifest = {
            'run_id': identity('run_', [str(self.directory), utcnow()]),
            'flow_version': FLOW, 'status': 'running', 'stage': STREAM, 'started_at': utcnow(),
            'config_snapshot': self.config.model_dump(mode='json'), 'simulation': self.simulation,
            'stage_import_id': stage_import_id,
            'source_snapshot_artifact_id': self.artifacts.put('runtime_source', {'files': capture_source()}),
            'semantic_quality': 'not_evaluated', 'unprocessed_ranges': basis['upstream_unprocessed'],
        }
        self.save_manifest()

    async def run(self, loaded, basis):
        started = time.monotonic()
        archive = StageArchive(self.directory, self.artifacts)
        evidence = build_evidence(loaded, basis['artifact_ids'])
        self.source_records = {category: group['records'] for category, group in evidence['categories'].items()}
        imported = archive.import_input(loaded)
        evidence_id = self.artifacts.put('ab_source_evidence', evidence, parents=[imported])
        self.versions = DirectoryVersions(self.history, evidence_id,
                                          preserve_chapter_references=self.reference_tree_enabled)
        forms, ambiguous = register(evidence['categories']['A']['records'])
        self.fixed_forms = [form for form in forms if form['form_id'] not in ambiguous]
        materials, omissions = project(basis['materials'], self.fixed_forms)
        c_materials, c_omissions = project(basis['c_materials'], self.fixed_forms)
        registry = {'forms': forms, 'ambiguous_form_ids': ambiguous, 'input_omissions': omissions + c_omissions}
        self.fixed_form_registry = self.artifacts.put('ab_fixed_form_registry', registry, parents=[evidence_id])
        model_inputs = {'model_materials': materials, 'c_draft_materials': c_materials}
        basis_id = self.artifacts.put('ab_directory_basis', {**basis, **model_inputs},
                                      parents=[imported, evidence_id, self.fixed_form_registry])
        self.trace = {
            'status': 'incomplete', 'source': loaded['source_run'],
            'checkpoint_artifact_id': loaded['artifact_id'], 'basis_artifact_id': basis_id,
            'evidence_artifact_id': evidence_id,
            'fixed_forms': {'registry_artifact_id': self.fixed_form_registry, 'registered': len(forms),
                            'ambiguous_form_ids': ambiguous},
            'source_gap': basis['source_gap'], 'has_substantive_basis': basis['has_substantive_basis'],
            'selected_source': None, 'version_artifact_id': None,
            'attempts': [], 'candidates': [], 'semantic_quality': 'not_evaluated',
        }
        self.start_manifest(basis, imported)
        self.write_json(self.output / 'input.json', {**basis, **model_inputs, 'artifact_id': basis_id})
        self.write_json(self.output / 'evidence.json', {**evidence, 'artifact_id': evidence_id})
        self.write_json(self.output / 'fixed_forms.json', {**registry, 'artifact_id': self.fixed_form_registry})
        try:
            if basis['has_substantive_basis'] and materials:
                if self.reference_tree_enabled:
                    await generate_reference_directory(self, materials, basis_id)
                else:
                    await self.generate(materials, basis_id)
            else:
                await self.draft_from_c({**basis, 'c_materials': c_materials}, basis_id)
            if self.sequential_enabled and self.trace['version_artifact_id']:
                await run_sequential(self, self.artifacts.get(basis_id))
            elif self.review_enabled and self.trace['version_artifact_id']:
                await self.review_directory()
        except PendingModelResult as exc:
            self.trace.update(status='provider_pending', reason=str(exc))
        except CallLimitExceeded as exc:
            self.trace.update(status='call_limit', reason=str(exc))
        except asyncio.CancelledError:
            self.trace.update(status='cancelled', reason='运行已取消')
            raise
        except Exception as exc:
            self.trace.update(status='failed', reason=str(exc))
            raise
        finally:
            if self.trace.get('c_draft', {}).get('status') == 'started':
                self.trace['c_draft']['status'] = self.trace['status']
            self.finish(started, basis, basis_id)
        return self.summary()

    def summary(self):
        return {'status': self.manifest['status'], 'run': str(self.directory),
                'result': str(self.output / 'result.json'), 'selected_source': self.trace['selected_source'],
                'version_artifact_id': self.trace['version_artifact_id'],
                'semantic_quality': 'not_evaluated', 'simulation': self.simulation}

    def finish(self, started, basis, basis_id):
        version_id = self.trace['version_artifact_id']
        if version_id:
            version = self.artifacts.get(version_id)
            self.write_json(self.output / 'tree.json', version)
            write_atomic(self.output / 'directory.txt', version['text'] + '\n')
            write_atomic(self.output / 'directory_numbered.txt', self.versions.render(version_id, numbered=True) + '\n')
            write_atomic(self.output / 'directory_for_c.md', self.versions.render(version_id, headings=True) + '\n')
            if self.trace.get('sequential'):
                material_by_node = {}
                for requirement in (() if self.reference_tree_enabled else scope_requirements(self)):
                    material_by_node.setdefault(requirement['node_id'], []).append(requirement)
                basis_nodes = []
                for row in version['nodes']:
                    requirements = material_by_node.get(row['node_id'], [])
                    notes = list(dict.fromkeys([*row.get('writing_basis', ()),
                                                *(item['text'] for item in requirements)]))
                    if notes:
                        sources = list(dict.fromkeys([*row.get('writing_basis_sources', ()),
                                                      *(item['evidence_id'] for item in requirements
                                                        if item.get('evidence_id'))]))
                        basis_nodes.append({'node_id': row['node_id'], 'title': row['title'],
                                            'writing_basis': notes, 'writing_basis_sources': sources})
                self.write_json(self.output / 'writing_basis.json', {
                    'version_artifact_id': version_id,
                    'nodes': basis_nodes,
                })
        if not self.repository.list_attempts():
            write_atomic(self.directory / 'calls.md', '# Model calls\n\n无模型调用。\n')
        self.trace['seconds'] = round(time.monotonic() - started, 6)
        refs = [basis_id, *(item['artifact_id'] for item in self.trace['candidates']),
                *(item['artifact_id'] for item in self.trace['attempts'] if item.get('artifact_id'))]
        if self.trace.get('decision_artifact_id'):
            refs.append(self.trace['decision_artifact_id'])
        refs.extend(self.trace[key]['artifact_id'] for key in ('scope', 'dimensions', 'review', 'revise')
                    if self.trace.get(key))
        if references_id := self.trace.get('references', {}).get('artifact_id'):
            refs.append(references_id)
        refs.extend(row['candidate_artifact_id'] for row in self.trace.get('sequential', {}).values()
                    if isinstance(row, dict) and row.get('candidate_artifact_id'))
        pre_scope = self.trace.get('sequential', {}).get('pre_scope')
        if pre_scope:
            refs.append(pre_scope['artifact_id'])
        if self.trace.get('source_directory_result'):
            refs.append(self.trace['source_directory_result'])
        result_id = self.artifacts.put('ab_directory_result', self.trace, parents=list(dict.fromkeys(refs)))
        self.write_json(self.output / 'result.json', {**self.trace, 'artifact_id': result_id})
        fixed = self.trace['fixed_forms']
        scope_pending = self.trace.get('scope', {}).get('pending', 0)
        dimensions_pending = self.trace.get('dimensions', {}).get('pending', 0)
        review_report = self.trace.get('review', {})
        revision = self.trace.get('revise', {})
        resolved = set(revision.get('resolved_review_issues', ()))
        review_pending = sum(row['status'] not in {'reviewed', 'not_applicable'}
                             for row in review_report.get('dimensions', {}).values())
        review_pending += sum(not resolved.intersection(group['issues']) for group in review_report.get('groups', ()))
        revise_status = revision.get('status')
        revise_pending = int(revise_status not in {None, 'adopted', 'retained_only', 'no_edits'})
        sequential_pending = int(self.trace.get('sequential', {}).get('status') not in {None, 'completed'})
        reference_pending = 0
        if references := self.trace.get('references'):
            a = references['A']
            b = references['B']
            reference_pending = int(a.get('status') not in {'adopted', 'not_applicable', 'out_of_scope', 'empty'})
            reference_pending += int(bool(b.get('fallback_reason')))
        for stage in self.trace.get('sequential', {}).values():
            if isinstance(stage, dict) and (audit := stage.get('audit')):
                reference_pending += sum(len(audit[key]) for key in (
                    'conversion', 'ambiguous_identity', 'unbound_writing_basis', 'specified_path_differences'))
        issues = (basis['upstream_unprocessed'] or basis['upstream_issues'] or basis['source_gap']
                  or fixed['ambiguous_form_ids'] or fixed.get('restoration', {}).get('pending')
                  or scope_pending or dimensions_pending or review_pending or revise_pending or sequential_pending
                  or reference_pending)
        status = ('completed_with_issues' if issues else 'completed') if version_id else 'incomplete'
        if self.trace['status'] in {'failed', 'cancelled'}:
            status = self.trace['status']
        self.manifest.update(status=status, stage=STREAM, finished_at=utcnow(),
                             ab_directory_result_artifact_id=result_id,
                             issue_count=len(basis['upstream_issues']) + scope_pending + dimensions_pending
                             + review_pending + revise_pending + sequential_pending + reference_pending,
                             model_stats=dict(self.executor.stats))
        self.save_manifest()

    async def aclose(self):
        await self.executor.aclose()
