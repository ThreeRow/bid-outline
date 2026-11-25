"""Position → local screening → complete blocks → category text → directory."""
import asyncio
import json


from bid_outline import __version__
from bid_outline.document.location_rules import VERSION as RULES_VERSION, technical_score_evidence
from bid_outline.domain import Document
from bid_outline.export.markdown import write_atomic
from bid_outline.model.text_tasks import TASKS, TextMaterial, with_feedback
from .common import identity, now
from .extraction import Extraction
from .text_runner import TextWorkflowRunner
from .directory_flow import DirectoryFlow
from bid_outline.storage.stages import StageArchive, LEGACY_STAGES as STAGES
from bid_outline.storage.runtime_source import capture_source
from bid_outline.storage.directory_history import DirectoryHistory
from bid_outline.model.budget import TaskExecutionError
from bid_outline.model.directory_labels import semantic_key
from bid_outline.model.markdown_outline import format_input_tree, validate_repair
from bid_outline.model.text_directory import Heading, parse, paths, render

FLOW_VERSION = 'collaborative-directory-7'


class CollaborativeRunner(TextWorkflowRunner):
    async def call(self, task, material, parents, name, *, current_tree=None, known_proofs=()):
        item = await super().call(task, material, parents, name)
        if task in {'G01', 'G02', 'G06-B', 'G07-C', 'G07-C-INIT', 'N01-A', 'N02-A', 'N02-B', 'N03', 'N04', 'N05',
                    'E03-A', 'E03-D', 'F01', 'F02', 'F03', 'F04'}:
            history = DirectoryHistory(self.repository, self.artifacts)
            decision = history.submit('reply:' + item['task_id'], item['task_id'], item['artifact_id'],
                                      allow_flat=task in {'G01', 'G02', 'G07-C-INIT'})
            item['directory_decision_artifact_id'] = decision['decision_artifact_id']
            item['directory_version_artifact_id'] = decision.get('version_artifact_id')
            reference = ('本次已有目录（保持其已有标题与层级）：\n' + format_input_tree(current_tree['text'])) if current_tree else ''
            reference_parents = [current_tree['artifact_id']] if current_tree else []
            if decision.get('repair_attempts'):
                if decision['status'] == 'adopted':
                    aid = decision['repair_artifact_id']
                    return {**item, 'text': self.artifacts.get(aid)['text'], 'artifact_id': aid,
                            'original_artifact_id': item['artifact_id']}
            elif decision['status'] == 'repair_required' and task == 'G06-B' and current_tree:
                repaired = await self.repair_markdown_b(item, current_tree, decision, history, material, parents)
                if repaired:
                    return repaired
            elif decision['status'] == 'repair_required':
                diagnostic = '\n'.join(d['message'] for d in decision['parse']['diagnostics'])
                analysis = await self.attempt('R01', TextMaterial(item['text'],
                    '待分析的原始目录；本次处理范围与原任务一致。\n程序发现的结构疑点：\n' + diagnostic,
                    supplement=reference), [item['artifact_id'], *reference_parents], '目录结构分析：' + name)
                if analysis and analysis['text'].strip() not in {'无', '无法判断'}:
                    restored = await self.attempt('R02', TextMaterial(
                        '原始目录结果：\n' + item['text'] + '\n\n章节结构分析：\n' + analysis['text'], supplement=reference),
                        [item['artifact_id'], analysis['artifact_id'], *reference_parents], '根据分析恢复目录：' + name)
                    if restored:
                        decision = history.apply_repair(decision['update_id'], restored['artifact_id'])
                        item['directory_decision_artifact_id'] = decision['decision_artifact_id']
                        item['directory_version_artifact_id'] = decision.get('version_artifact_id')
                        if decision['status'] == 'adopted':
                            return {**restored, 'directory_decision_artifact_id': decision['decision_artifact_id'],
                                'directory_version_artifact_id': decision['version_artifact_id'],
                                'original_artifact_id': item['artifact_id'],
                                'structure_analysis_artifact_id': analysis['artifact_id']}
            if not item.get('no_content') and decision['status'] != 'adopted':
                if current_tree and any(d['code'] == 'missing_hierarchy' for d in
                                        decision.get('original_parse', decision['parse'])['diagnostics']):
                    partial = self.recover_flat_proofs(item, current_tree, known_proofs)
                    if partial:
                        return partial
                raise TaskExecutionError('目录未采用：' + decision['status'] + '；原答与结构修复记录已留档')
        return item

    async def repair_markdown_b(self, item, current, decision, history, material, parents):
        task = 'R02-B-MD'
        diagnostic = '\n'.join(d['message'] for d in decision['parse']['diagnostics'])
        body = ('生成前的原目录：\n' + format_input_tree(current['text']) +
                '\n\n需要修复的展开目录：\n' + item['text'])
        context = '程序发现的结构问题：\n' + diagnostic
        extra = material.supplement if isinstance(material, TextMaterial) else ''
        if extra:
            extra = '本次评审原文补充依据：\n' + extra
        request = TextMaterial(body, context, extra)
        if extra and not self.fits(task, request):
            request = TextMaterial(body, context)
        if not self.fits(task, request):
            self.issues.append({'kind': 'b_outline_repair_pending', 'candidate': item['artifact_id'],
                                'reason': '原目录和展开目录超出单次修复窗口'})
            return None
        sources = list(dict.fromkeys([item['artifact_id'], current['artifact_id'], *parents]))
        repair = await self.attempt(task, request, sources, '对照原目录直接修复B展开层级')
        if not repair:
            return None
        try:
            validate_repair(current['text'], item['text'], repair['text'])
        except TaskExecutionError as exc:
            self.issues.append({'kind': 'b_outline_repair_pending', 'candidate': item['artifact_id'],
                                'repair': repair['artifact_id'], 'reason': str(exc)})
            return None
        outcome = history.apply_repair(decision['update_id'], repair['artifact_id'])
        if outcome['status'] == 'adopted':
            return {**repair, 'directory_decision_artifact_id': outcome['decision_artifact_id'],
                    'directory_version_artifact_id': outcome['version_artifact_id'],
                    'original_artifact_id': item['artifact_id']}
        return None

    def recover_flat_proofs(self, item, current, proofs):
        """Recover only original titles with a unique source-bound existing owner."""
        proposal = parse(item['text'], allow_flat=True)
        if proposal.status != 'parse' or any(n.children for n in proposal.roots):
            return None
        tree = parse(current['text'], allow_flat=True)
        positions = list(paths(tree.roots))
        old_keys = {semantic_key(n.title) for _, n in positions}
        unplaced, recovered = [], []
        for n in proposal.roots:
            key = semantic_key(n.title)
            owners = {tuple(p['path']) for p in proofs if p['path'] and semantic_key(p['proof']) == key}
            if key in old_keys:
                continue
            targets = [(p, node) for p, node in positions if p in owners]
            if len(owners) == len(targets) == 1 and sum(semantic_key(x.title) == key for x in proposal.roots) == 1:
                path, target = targets[0]
                target.children.append(Heading(n.title))
                recovered.append({'path': [*path, n.title], 'sources': [p['source'] for p in proofs
                                  if p['path'] and tuple(p['path']) == path and semantic_key(p['proof']) == key]})
            else:
                unplaced.append(n.title)
        if not recovered:
            return None
        data = {'text': render(tree.roots), 'unplaced_titles': unplaced, 'recovered_titles': recovered}
        aid = self.artifacts.put('text_fragment', data, parents=[item['artifact_id'], current['artifact_id'],
                                 item['directory_decision_artifact_id']])
        return {**item, **data, 'artifact_id': aid, 'original_artifact_id': item['artifact_id']}

    async def organize(self, located, parent):
        # The locator already owns one complete, non-overlapping section block.
        return await super().organize(located, parent, adaptive=True)

    def organization_task(self, task):
        return 'E02' if self.config.extraction_mode == 'anchors' else task

    async def organize_call(self, task, material, source, parents, name):
        if self.config.extraction_mode == 'anchors':
            result = await self.extraction.anchors(material, source, parents, name)
            if result:
                if task == 'N01-A' and not result.get('no_content'):
                    # An anchor response produces literal source, not an A directory.
                    return await self.call('N02-A', TextMaterial(result['text'],
                        material.context if isinstance(material, TextMaterial) else '',
                        material.supplement if isinstance(material, TextMaterial) else ''),
                        parents + [result['artifact_id']], name + ':根据回取原文生成格式目录')
                return {**result, 'requires_consolidation': task != 'N01-A' and not result.get('no_content')}
        result = await self.call(task, material, parents, name)
        if task != 'N01-B' or not result.get('no_content') or not technical_score_evidence(source):
            return result
        retry = with_feedback(material, '原文中检测到具体技术评审对象及评分规则。请逐项复核同一份原文。')
        trace = [*parents, result['artifact_id']]
        if self.fits(task, retry):
            confirmed = await self.attempt(task, retry, trace, name + ':复核技术评分')
            if confirmed and not confirmed.get('no_content'):
                return confirmed
            if confirmed:
                trace.append(confirmed['artifact_id'])
        self.unprocessed.append({'task_type': task, 'scope': name, 'parents': trace,
                                 'error': '原文有明确技术评分依据，仍未得到可采用的整理结果'})
        return result

    async def run(self, document=None, *, resume=False, stage_input=None):
        previous = self.repository.get_run()
        prompts = identity('prompts_', {task: self.messages(task, '') for task in TASKS})
        source_files = capture_source()
        source_identity = identity('source_', {name: item['sha256'] for name, item in source_files.items()})
        archive = StageArchive(self.run_dir, self.artifacts)
        imported = None
        import_id = None
        if stage_input is not None:
            if resume or previous:
                raise ValueError('stage input requires a new run, not resume')
            imported = archive.read_input(stage_input)
            if imported['data']['stage'] not in {'organized', 'evaluation', 'merged', 'supplemented'}:
                raise ValueError('stage import supports organized/evaluation/merged/supplemented inputs')
            if STAGES.index(self.config.stop_after) <= STAGES.index(imported['data']['stage']):
                raise ValueError('stage endpoint must follow the imported input')
            payload = imported['data']['payload']
            required = {'organized', 'located_ranges', 'issues', 'unprocessed', 'drafts', 'directory_items'}
            if not required <= payload.keys() or set(payload['organized']) != set('ABC'):
                raise ValueError('incompatible stage payload')
            # Validate document and referenced item identities before mutating the target.
            document = Document.model_validate(imported['envelopes'][imported['data']['document_artifact_id']]['data'])
            for item in [x for values in payload['organized'].values() for x in values] + [
                    x[1] for x in payload['drafts']] + payload['directory_items']:
                if item['artifact_id'] not in imported['envelopes']:
                    raise ValueError('stage item missing from dependency graph')
                if imported['envelopes'][item['artifact_id']]['data'].get('text') != item['text']:
                    raise ValueError('stage item text does not match its artifact')
            import_id = archive.import_input(imported)
        if resume:
            prior_config = dict(previous.get('config_snapshot', {})) if previous else {}
            prior_stop = prior_config.pop('stop_after', 'directory')
            new_config = self.config.model_dump(mode='json', exclude={'stop_after'})
            if not previous or any((previous.get('flow_version') != FLOW_VERSION,
                    previous.get('code_version') != __version__, previous.get('rules_version') != RULES_VERSION,
                    previous.get('source_identity') != source_identity,
                    prior_config != new_config,
                    previous.get('prompt_identity') != prompts)):
                raise ValueError('resume flow/config/code/rules/prompts differ; create a new run')
            ranks = {name: index for index, name in enumerate(STAGES)}
            if ranks[self.config.stop_after] < ranks[prior_stop]:
                raise ValueError('resume stage endpoint cannot move backwards')
            document = Document.model_validate(self.artifacts.get(previous['document_artifact_id']))
            if previous.get('stage_import_id'):
                import_id = previous['stage_import_id']
                record = self.artifacts.get(import_id)
                imported = {'data': self.artifacts.get(record['checkpoint_artifact_id'])}
        elif previous:
            raise ValueError('run already exists; resume or create a new run')
        if document is None:
            raise ValueError('a document is required')
        source_id = (previous['document_artifact_id'] if previous else imported['data']['document_artifact_id']
                     if imported else self.artifacts.put('document', document.model_dump(mode='json')))
        source_snapshot_id = self.artifacts.put('runtime_source', {'files': source_files})
        self.manifest = {'run_id': previous['run_id'] if previous else identity('run_', [str(self.run_dir.resolve()), now()]),
            'flow_version': FLOW_VERSION, 'code_version': __version__, 'rules_version': RULES_VERSION,
            'config_snapshot': self.config.model_dump(mode='json'), 'prompt_identity': prompts,
            'source_identity': source_identity, 'source_snapshot_artifact_id': source_snapshot_id,
            'stage_import_id': import_id,
            'document_artifact_id': source_id, 'stage': 'location', 'status': 'running',
            'started_at': previous['started_at'] if previous else now(), 'prompt_status': 'provisional_awaiting_user_design',
            'reader_name': document.reader_name, 'reader_version': document.reader_version,
            'input_hashes': [document.source_hash], 'semantic_quality': 'not_evaluated'}
        self.save_manifest()
        self.extraction = Extraction(self, document, source_id)
        organized = {c: [] for c in 'ABC'}
        current = final = None
        directory_flow = DirectoryFlow(self)
        directory_items = []
        drafts = []
        checkpoints = []
        start = STAGES.index(imported['data']['stage']) if imported else -1
        endpoint = STAGES.index(self.config.stop_after)
        def needs(stage):
            return start < STAGES.index(stage) <= endpoint
        def checkpoint(stage):
            payload = {'organized': organized, 'located_ranges': self.extraction.selected,
                'drafts': drafts, 'directory_items': directory_items,
                'issues': self.issues, 'unprocessed': self.unprocessed,
                'directory_version_artifact_id': directory_flow.history.head('main'),
                'consumption': directory_flow.consumption, 'refinements': directory_flow.refinements}
            parents = [source_snapshot_id] + ([import_id] if import_id else []) + [
                x['artifact_id'] for x in self.stages] + [
                x['directory_decision_artifact_id'] for x in self.stages if x.get('directory_decision_artifact_id')] + [x['artifact_id'] for xs in organized.values() for x in xs] + [
                x[1]['artifact_id'] for x in drafts] + [x['artifact_id'] for x in directory_items]
            parents.extend(x['decision_artifact_id'] for x in directory_flow.versions)
            if payload['directory_version_artifact_id']:
                parents.append(payload['directory_version_artifact_id'])
            checkpoints.append(archive.save(stage, payload, document_id=source_id, selection_id=selection_id,
                provenance={k: self.manifest[k] for k in ('run_id', 'flow_version', 'code_version',
                    'rules_version', 'config_snapshot', 'prompt_identity', 'source_identity',
                    'source_snapshot_artifact_id')}, parents=parents))
        try:
            for diagnostic in ([] if imported else document.diagnostics):
                self.issues.append({'kind': 'reader_diagnostic', 'detail': diagnostic})
                if isinstance(diagnostic, dict) and diagnostic.get('code', diagnostic.get('kind')) in {
                    'unrepresented_reader_block', 'reader_fragment_coverage_gap_or_overlap', 'missing_table_content'}:
                    self.unprocessed.append({'scope': 'upstream_reader', 'diagnostic': diagnostic})
            if imported:
                data = imported['data']
                payload = data['payload']
                selection_id = data['selection_artifact_id']
                self.extraction.selected = ranges = payload['located_ranges']
                organized = payload['organized']
                drafts, directory_items = payload['drafts'], payload['directory_items']
                self.issues.extend(payload['issues'])
                self.unprocessed.extend(payload['unprocessed'])
                directory_flow.consumption = payload.get('consumption', [])
                directory_flow.refinements = payload.get('refinements', [])
                if payload.get('directory_version_artifact_id') and not directory_flow.history.head('main'):
                    directory_flow.history.seed('main', payload['directory_version_artifact_id'])
            else:
                ranges, selection_id = await self.extraction.locate()
                checkpoint('candidates')
            if needs('organized'):
                async def organize(located):
                    category, items = await self.organize(located, selection_id)
                    return located, category, items
                for located, category, items in await self.extraction.parallel(organize, ranges):
                    for item in items:
                        if item.get('no_content'):
                            continue
                        organized[category].append(item)
                async def summarize(category):
                    return category, await self.extraction.summarize(category, organized[category])
                for category, items in await self.extraction.parallel(summarize, 'ABC'):
                    organized[category] = items
                    text = '\n\n'.join(x['text'] for x in items)
                    write_atomic(self.run_dir / f'stages/organized/{category}.md', text)
                checkpoint('organized')
            if endpoint >= STAGES.index('evaluation'):
                generation_errors_start = len(self.unprocessed)
                # A already is a directory; only B needs expansion after organization.
                if needs('evaluation'):
                    drafts.extend(('A', item) for item in organized['A'])
                async def expand_evaluation(item):
                    expanded = await directory_flow.adaptive.transform('N02-B', [item], '根据评审要求展开目录')
                    # Generated pieces belong to one evaluation volume; use the
                    # directory-specific integration task, never ABC extraction.
                    return await directory_flow.adaptive.consolidate('D', expanded, force=True) if len(expanded) > 1 else expanded
                for results in await self.extraction.parallel(expand_evaluation, organized['B'] if needs('evaluation') else []):
                    drafts.extend(('B', result) for result in results if not result.get('no_content')
                                  and not result.get('processing_failed'))
                if needs('evaluation'):
                    checkpoint('evaluation')
                if needs('merged'):
                    for category, draft in drafts:
                        directory_items = await directory_flow.update('N03', directory_items, draft)
                    checkpoint('merged')
                if needs('supplemented'):
                    for item in organized['C']:
                        directory_items = await directory_flow.update('N04', directory_items, item)
                    checkpoint('supplemented')
                if directory_items and needs('directory'):
                    directory_items, final = await directory_flow.refine(directory_items)
                if directory_items:
                    current = directory_flow.adaptive.save(directory_flow.joined(directory_items),
                        [x['artifact_id'] for x in directory_items]) if directory_items else None
                    if final:
                        if len(self.unprocessed) > generation_errors_start:
                            final = None
                    if final:
                        write_atomic(self.run_dir/'stages/final.md', final['text'])
                elif endpoint >= STAGES.index('merged'):
                    self.issues.append({'kind': 'no_directory_draft', 'detail': '无可用草稿，不编造目录'})
                write_atomic(self.run_dir/'stages/c_consumption.json', json.dumps(directory_flow.consumption,
                    ensure_ascii=False, indent=2))
                if needs('directory'):
                    checkpoint('directory')
            if not ranges:
                self.issues.append({'kind': 'no_selected_ranges', 'detail': '无已选完整范围，不代表全文没有要求'})
            status = 'incomplete' if self.unprocessed else 'completed_with_issues' if self.issues else 'completed'
            result = {'flow_version': FLOW_VERSION, 'stop_after': self.config.stop_after, 'status': status,
                'semantic_quality': 'not_evaluated', 'prompt_status': self.manifest['prompt_status'],
                'directory_text': final['text'] if final else '', 'draft_text': current['text'] if current else '',
                'directory_state': 'final_text' if final else 'draft',
                'final_artifact_id': final['artifact_id'] if final else None,
                'draft_artifact_id': current['artifact_id'] if current else None,
                'refinements': directory_flow.refinements, 'c_consumption': directory_flow.consumption,
                'directory_versions': directory_flow.versions,
                'directory_version_artifact_id': directory_flow.history.head('main'),
                'checkpoints': checkpoints, 'stage_import_id': import_id,
                'organized': {c: '\n\n'.join(x['text'] for x in items) for c, items in organized.items()},
                'organized_artifacts': {c: [x['artifact_id'] for x in items] for c, items in organized.items()},
                'located_ranges': self.extraction.selected, 'stages': self.stages, 'issues': self.issues,
                'unprocessed_ranges': self.unprocessed,
                'completion_scope': '位置限定候选及文本整理；未作全文漏提或目录语义验收'}
            result_id = self.artifacts.put('run_result', result, parents=[source_id, selection_id] +
                [x['artifact_id'] for x in checkpoints] + ([import_id] if import_id else []) +
                [x['artifact_id'] for x in self.stages] + [a for items in organized.values() for a in [x['artifact_id'] for x in items]] +
                ([current['artifact_id']] if current else []) + ([final['artifact_id']] if final else []))
            self.manifest.update(status=status, stage='finished', finished_at=now(), result_artifact_id=result_id,
                unprocessed_ranges=self.unprocessed, issue_count=len(self.issues), model_stats=self.executor.stats)
            self.save_manifest()
            return result
        except BaseException as exc:
            self.manifest.update(status='cancelled' if isinstance(exc, asyncio.CancelledError) else 'failed',
                                 error=str(exc), finished_at=now())
            self.save_manifest()
            raise
