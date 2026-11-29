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
from bid_outline.storage import ArtifactStore
from bid_outline.storage.directory_history import DirectoryHistory, identity
from bid_outline.storage.runtime_source import capture_source
from bid_outline.storage.stages import StageArchive

from .dimensions import plan_dimensions
from .evidence import build_evidence
from .fixed_forms import project, register
from .inputs import has_writable_title
from .prompts import TASKS
from .scope import plan_scope, retain_proofs
from .structure import candidate_details, check_fidelity, observe_draft, parse_reply
from .versions import DirectoryVersions, STREAM


FLOW = 'ab-directory-7'


class PendingModelResult(TaskExecutionError):
    """The provider may still hold a submitted job."""


class ABDirectoryRunner:
    def __init__(self, directory, config, client, repository, *, simulation=False):
        self.directory, self.config = Path(directory), config
        self.repository = repository
        self.artifacts = ArtifactStore(directory)
        self.history = DirectoryHistory(repository, self.artifacts)
        self.executor = ModelExecutor(config, client, repository, self.artifacts, text_tasks=TASKS)
        self.output = self.directory / 'stages' / STREAM
        self.simulation = simulation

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
        if self.fixed_forms:
            result = self.versions.restore_fixed_forms(decision['version_artifact_id'], self.fixed_form_registry,
                                                       self.fixed_forms)
            self.trace['fixed_forms']['restoration'] = result
            if 'decision_artifact_id' in result:
                self.trace.update(version_artifact_id=result['output_version'],
                                  decision_artifact_id=result['decision_artifact_id'])
        self.clean_scope()
        self.complete_dimensions()
        return True

    def clean_scope(self):
        version_id = self.trace['version_artifact_id']
        before = self.versions.read(version_id)['nodes']
        edits, pending = plan_scope(before, self.source_records)
        output_id = version_id
        receipt = {}
        if edits:
            evidence_ids = list(dict.fromkeys(eid for edit in edits for eid in edit['evidence_ids']))
            receipt = self.versions.edit('technical_scope', expected_parent=version_id, edits=edits,
                                         evidence_ids=evidence_ids, reason='按技术标范围与材料用途清理')
            output_id = receipt['output_version']
            self.trace.update(version_artifact_id=output_id, decision_artifact_id=receipt['decision_artifact_id'])
        after = self.versions.read(output_id)['nodes'] if edits else before
        retained, proof_pending = retain_proofs(before, after, self.source_records, edits)
        if receipt:
            removed_ids = {node['node_id'] for node in before} - {node['node_id'] for node in after}
            lifted_ids = {edit['node_id'] for edit in edits if edit['action'] == 'lift'}
            review = []
            for path, node in headings(before):
                node_id = node['node_id']
                marker = ('【提升子项】' if node_id in lifted_ids else
                          '【非范围】' if node_id in removed_ids else '')
                review.append('  ' * (len(path) - 1) + path[-1] + marker)
            write_atomic(self.output / 'scope_review.txt', '\n'.join(review) + '\n')
        result = {'input_version': version_id, 'output_version': output_id, 'actions': edits,
                  'pending': pending, 'retained_material_requirements': retained,
                  'material_requirement_pending': proof_pending, **receipt}
        parents = [version_id, self.versions.evidence_artifact_id]
        if receipt:
            parents.append(receipt['artifact_id'])
        artifact_id = self.artifacts.put('ab_directory_scope', result, parents=parents)
        self.write_json(self.output / 'scope.json', {**result, 'artifact_id': artifact_id})
        self.trace['scope'] = {'artifact_id': artifact_id, 'input_version': version_id,
                               'output_version': output_id, 'actions': len(edits),
                               'pending': len(pending) + len(proof_pending)}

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

    async def run(self, loaded, basis):
        started = time.monotonic()
        archive = StageArchive(self.directory, self.artifacts)
        evidence = build_evidence(loaded, basis['artifact_ids'])
        self.source_records = {category: group['records'] for category, group in evidence['categories'].items()}
        imported = archive.import_input(loaded)
        evidence_id = self.artifacts.put('ab_source_evidence', evidence, parents=[imported])
        self.versions = DirectoryVersions(self.history, evidence_id)
        forms, ambiguous = register(evidence['categories']['A']['records'])
        self.fixed_forms = [form for form in forms if form['form_id'] not in ambiguous]
        materials, omissions = project(basis['materials'], self.fixed_forms)
        c_materials, c_omissions = project(basis['c_materials'], self.fixed_forms)
        registry = {'forms': forms, 'ambiguous_form_ids': ambiguous, 'input_omissions': omissions + c_omissions}
        self.fixed_form_registry = self.artifacts.put('ab_fixed_form_registry', registry, parents=[evidence_id])
        model_inputs = {'model_materials': materials, 'c_draft_materials': c_materials}
        basis_id = self.artifacts.put('ab_directory_basis', {**basis, **model_inputs},
                                      parents=[imported, evidence_id, self.fixed_form_registry])
        snapshot = self.artifacts.put('runtime_source', {'files': capture_source()})
        self.manifest = {
            'run_id': identity('run_', [str(self.directory), utcnow()]),
            'flow_version': FLOW, 'status': 'running', 'stage': STREAM, 'started_at': utcnow(),
            'config_snapshot': self.config.model_dump(mode='json'), 'simulation': self.simulation,
            'stage_import_id': imported, 'source_snapshot_artifact_id': snapshot,
            'semantic_quality': 'not_evaluated', 'unprocessed_ranges': basis['upstream_unprocessed'],
        }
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
        self.save_manifest()
        self.write_json(self.output / 'input.json', {**basis, **model_inputs, 'artifact_id': basis_id})
        self.write_json(self.output / 'evidence.json', {**evidence, 'artifact_id': evidence_id})
        self.write_json(self.output / 'fixed_forms.json', {**registry, 'artifact_id': self.fixed_form_registry})
        try:
            if basis['has_substantive_basis'] and materials:
                await self.generate(materials, basis_id)
            else:
                await self.draft_from_c({**basis, 'c_materials': c_materials}, basis_id)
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
        if not self.repository.list_attempts():
            write_atomic(self.directory / 'calls.md', '# Model calls\n\n无模型调用。\n')
        self.trace['seconds'] = round(time.monotonic() - started, 6)
        refs = [basis_id, *(item['artifact_id'] for item in self.trace['candidates']),
                *(item['artifact_id'] for item in self.trace['attempts'] if item.get('artifact_id'))]
        if self.trace.get('decision_artifact_id'):
            refs.append(self.trace['decision_artifact_id'])
        if self.trace.get('scope'):
            refs.append(self.trace['scope']['artifact_id'])
        if self.trace.get('dimensions'):
            refs.append(self.trace['dimensions']['artifact_id'])
        result_id = self.artifacts.put('ab_directory_result', self.trace, parents=list(dict.fromkeys(refs)))
        self.write_json(self.output / 'result.json', {**self.trace, 'artifact_id': result_id})
        fixed = self.trace['fixed_forms']
        scope_pending = self.trace.get('scope', {}).get('pending', 0)
        dimensions_pending = self.trace.get('dimensions', {}).get('pending', 0)
        issues = (basis['upstream_unprocessed'] or basis['upstream_issues'] or basis['source_gap']
                  or fixed['ambiguous_form_ids'] or fixed.get('restoration', {}).get('pending')
                  or scope_pending or dimensions_pending)
        status = ('completed_with_issues' if issues else 'completed') if version_id else 'incomplete'
        if self.trace['status'] == 'failed':
            status = 'failed'
        self.manifest.update(status=status, stage=STREAM, finished_at=utcnow(),
                             ab_directory_result_artifact_id=result_id,
                             issue_count=len(basis['upstream_issues']) + scope_pending + dimensions_pending,
                             model_stats=dict(self.executor.stats))
        self.save_manifest()

    async def aclose(self):
        await self.executor.aclose()
