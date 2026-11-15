"""Position → local screening → complete blocks → category text → directory."""
import asyncio
import json


from bid_outline import __version__
from bid_outline.document.location_rules import VERSION as RULES_VERSION
from bid_outline.domain import Document
from bid_outline.export.markdown import write_atomic
from bid_outline.model.text_tasks import TASKS, TextMaterial
from .common import identity, now
from .extraction import Extraction
from .text_runner import TextWorkflowRunner
from .directory_flow import DirectoryFlow

FLOW_VERSION = 'collaborative-directory-6'


class CollaborativeRunner(TextWorkflowRunner):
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
        return await self.call(task, material, parents, name)

    async def run(self, document=None, *, resume=False):
        previous = self.repository.get_run()
        prompts = identity('prompts_', {task: self.messages(task, '') for task in TASKS})
        if resume:
            prior_config = dict(previous.get('config_snapshot', {})) if previous else {}
            prior_stop = prior_config.pop('stop_after', 'directory')
            new_config = self.config.model_dump(mode='json', exclude={'stop_after'})
            if not previous or any((previous.get('flow_version') != FLOW_VERSION,
                    previous.get('code_version') != __version__, previous.get('rules_version') != RULES_VERSION,
                    prior_config != new_config,
                    previous.get('prompt_identity') != prompts)):
                raise ValueError('resume flow/config/code/rules/prompts differ; create a new run')
            ranks = {'candidates': 0, 'organized': 1, 'directory': 2}
            if ranks[self.config.stop_after] < ranks[prior_stop]:
                raise ValueError('resume stage endpoint cannot move backwards')
            document = Document.model_validate(self.artifacts.get(previous['document_artifact_id']))
        elif previous:
            raise ValueError('run already exists; resume or create a new run')
        if document is None:
            raise ValueError('a document is required')
        source_id = previous['document_artifact_id'] if previous else self.artifacts.put('document', document.model_dump(mode='json'))
        self.manifest = {'run_id': previous['run_id'] if previous else identity('run_', [str(self.run_dir.resolve()), now()]),
            'flow_version': FLOW_VERSION, 'code_version': __version__, 'rules_version': RULES_VERSION,
            'config_snapshot': self.config.model_dump(mode='json'), 'prompt_identity': prompts,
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
        try:
            for diagnostic in document.diagnostics:
                self.issues.append({'kind': 'reader_diagnostic', 'detail': diagnostic})
                if isinstance(diagnostic, dict) and diagnostic.get('code', diagnostic.get('kind')) in {
                    'unrepresented_reader_block', 'reader_fragment_coverage_gap_or_overlap', 'missing_table_content', 'image_not_read'}:
                    self.unprocessed.append({'scope': 'upstream_reader', 'diagnostic': diagnostic})
            ranges, selection_id = await self.extraction.locate()
            if self.config.stop_after != 'candidates':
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
            if self.config.stop_after == 'directory':
                generation_errors_start = len(self.unprocessed)
                drafts = []
                # A already is a directory; only B needs expansion after organization.
                drafts.extend(('A', item) for item in organized['A'])
                async def expand_evaluation(item):
                    expanded = await directory_flow.adaptive.transform('N02-B', [item], '根据评审要求展开目录')
                    # Generated pieces belong to one evaluation volume; use the
                    # directory-specific integration task, never ABC extraction.
                    return await directory_flow.adaptive.consolidate('D', expanded, force=True) if len(expanded) > 1 else expanded
                for results in await self.extraction.parallel(expand_evaluation, organized['B']):
                    drafts.extend(('B', result) for result in results if not result.get('no_content')
                                  and not result.get('processing_failed'))
                for category, draft in drafts:
                    directory_items = await directory_flow.update('N03', directory_items, draft)
                for item in organized['C']:
                    directory_items = await directory_flow.update('N04', directory_items, item)
                if directory_items:
                    directory_items, final = await directory_flow.refine(directory_items)
                    current = directory_flow.adaptive.save(directory_flow.joined(directory_items),
                        [x['artifact_id'] for x in directory_items]) if directory_items else None
                    if final:
                        if len(self.unprocessed) > generation_errors_start:
                            final = None
                    if final:
                        write_atomic(self.run_dir/'stages/final.md', final['text'])
                else:
                    self.issues.append({'kind': 'no_directory_draft', 'detail': '无可用草稿，不编造目录'})
                write_atomic(self.run_dir/'stages/c_consumption.json', json.dumps(directory_flow.consumption,
                    ensure_ascii=False, indent=2))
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
                'organized': {c: '\n\n'.join(x['text'] for x in items) for c, items in organized.items()},
                'organized_artifacts': {c: [x['artifact_id'] for x in items] for c, items in organized.items()},
                'located_ranges': self.extraction.selected, 'stages': self.stages, 'issues': self.issues,
                'unprocessed_ranges': self.unprocessed,
                'completion_scope': '位置限定候选及文本整理；未作全文漏提或目录语义验收'}
            result_id = self.artifacts.put('run_result', result, parents=[source_id, selection_id] +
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
