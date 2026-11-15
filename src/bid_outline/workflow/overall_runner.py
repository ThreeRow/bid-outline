"""Whole-directory stages with program-owned trees and explicit checkpoints."""
import asyncio
import json
import re

from bid_outline import __version__
from bid_outline.document.location_rules import VERSION as RULES_VERSION
from bid_outline.domain import Document
from bid_outline.export.markdown import write_atomic
from bid_outline.model.budget import TaskExecutionError
from bid_outline.model.text_directory import Heading, parse, render
from bid_outline.model.text_tasks import TASKS, TextMaterial
from bid_outline.storage.directory_history import DirectoryHistory
from bid_outline.storage.runtime_source import capture_source
from bid_outline.storage.stages import OVERALL_STAGES, StageArchive
from .adaptive_text import AdaptiveText
from .collaborative_runner import CollaborativeRunner
from .common import identity, now
from .extraction import Extraction


FLOW_VERSION = 'overall-directory-1'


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
    last_implemented = 'analyzed'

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
        decision = self.history.submit('main', key, item['artifact_id'], expected_parent=parent,
            allow_flat=allow_flat, allow_empty=allow_empty, renames=renames)
        self.tree_decisions.append(decision)
        if decision['status'] != 'adopted':
            raise TaskExecutionError('整体目录结构无法采用：' + decision['status'])
        aid = decision['version_artifact_id']
        return self.adaptive.save(self.history.render_version(aid), [item['artifact_id'], aid],
            directory_version_artifact_id=aid, directory_decision_artifact_id=decision['decision_artifact_id'])

    async def framework(self):
        organized = self.state['organized']
        async def expand(item):
            return await self.adaptive.transform('G01', [item], '评审框架依据')
        bases = [('A格式编制目录', x) for x in organized['A']]
        for group in await self.extraction.parallel(expand, organized['B']):
            bases.extend(('B评审框架', x) for x in group
                         if not x.get('no_content') and not x.get('processing_failed'))
        current = None
        for kind, item in bases:
            if current is None:
                current = self.adopt(item, 'framework', allow_flat=True)
                continue
            material = TextMaterial('当前累计框架：\n' + current['text'] + '\n\n' + kind + '：\n' + item['text'] +
                '\n\n原有A格式编制依据：\n' + '\n\n'.join(x['text'] for x in organized['A']))
            result = await self.attempt('G02', material, self.refs([current, item, organized['A']]), '融合完整框架')
            if result and not result.get('no_content'):
                current = self.adopt(result, 'framework', allow_flat=True)
            else:
                self.unprocessed.append({'task_type': 'G02', 'scope': '框架融合',
                    'parents': self.refs([current, item]), 'error': '框架融合失败，保留旧框架和未合入依据'})
        self.state['framework'] = current

    async def technical(self):
        current = self.state['framework']
        if not current:
            self.issues.append({'kind': 'no_framework', 'detail': '无可用框架；后续保留缺口'})
            return
        tree = parse(current['text'], allow_flat=True)
        body = '\n\n'.join(f'本次序号{i}：\n{render([node])}' for i, node in enumerate(tree.roots, 1))
        a_basis = self.state['organized']['A']
        if a_basis:
            body += '\n\n原有格式编制依据：\n' + '\n\n'.join(x['text'] for x in a_basis)
        result = await self.attempt('G03', body, self.refs([current, a_basis]), '判断一级技术范围')
        if result is None:
            return
        try:
            actions = scope_actions(result['text'], len(tree.roots))
        except ValueError as exc:
            self.unprocessed.append({'task_type': 'G03', 'scope': '一级技术范围',
                'parents': [result['artifact_id']], 'error': str(exc)})
            return
        version = self.artifacts.get(current['directory_version_artifact_id'])
        roots = sorted((n for n in version['nodes'] if n['parent_id'] is None), key=lambda n: n['order'])
        output, renames, removed = [], {}, []
        for node, source, action in zip(tree.roots, roots, actions):
            action['node_id'] = source['node_id']
            action['original_title'] = node.title
            if action['action'] == '剔除':
                removed.append(node.title)
            else:
                title = action['new_title'] if action['action'] == '改名' else node.title
                if title != node.title:
                    renames[source['node_id']] = title
                output.append(Heading(title, node.children))
        item = self.adaptive.save(render(output), self.refs([current, result]), scope_actions=actions)
        self.state['technical'] = self.adopt(item, 'technical', allow_flat=True, allow_empty=True, renames=renames)
        self.state['scope_actions'] = actions
        self.state['removed_root_titles'] = removed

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
            if target <= OVERALL_STAGES.index(imported['data']['stage']):
                raise ValueError('终点必须在导入阶段之后')
            import_id = archive.import_input(imported)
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
            'source_identity': signature, 'source_snapshot_artifact_id': snapshot, 'prompt_identity': prompts,
            'config_snapshot': self.config.model_dump(mode='json'), 'document_artifact_id': document_id,
            'stage_import_id': import_id, 'status': 'running', 'stage': 'location',
            'started_at': previous['started_at'] if previous else now(), 'semantic_quality': 'not_evaluated',
            'prompt_status': 'subagent_reviewed_user_authorized'}
        self.save_manifest()
        self.history = DirectoryHistory(self.repository, self.artifacts)
        self.adaptive = AdaptiveText(self)
        self.extraction = Extraction(self, document, document_id)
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
                if data['payload'].get('head_version') and not self.history.head('main'):
                    self.history.seed('main', data['payload']['head_version'])
                ranges = []
            else:
                for diagnostic in document.diagnostics:
                    self.issues.append({'kind': 'reader_diagnostic', 'detail': diagnostic})
                    if isinstance(diagnostic, dict) and diagnostic.get('kind', diagnostic.get('code')) in {
                            'unrepresented_reader_block', 'reader_fragment_coverage_gap_or_overlap',
                            'missing_table_content', 'image_not_read'}:
                        self.unprocessed.append({'scope': 'upstream_reader', 'diagnostic': diagnostic})
                ranges, selection = await self.extraction.locate()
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
                       'analyzed': self.analyze}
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
            current = next((self.state.get(k) for k in ('draft', 'expanded', 'technical', 'framework') if self.state.get(k)), None)
            status = 'incomplete' if self.unprocessed else 'completed_with_issues' if self.issues else 'completed'
            result = {'flow_version': FLOW_VERSION, 'status': status, 'stop_after': self.config.stop_after,
                'semantic_quality': 'not_evaluated', 'directory_text': '', 'draft_text': current['text'] if current else '',
                'directory_state': 'stage_draft', 'directory_version_artifact_id': self.history.head('main'),
                'organized': {c: '\n\n'.join(x['text'] for x in xs) for c, xs in self.state['organized'].items()},
                'state': self.state, 'issues': self.issues, 'unprocessed_ranges': self.unprocessed,
                'stages': self.stages, 'checkpoints': checkpoints, 'tree_decisions': self.tree_decisions,
                'located_ranges': self.extraction.selected, 'stage_import_id': import_id,
                'completion_scope': '整体目录分阶段实现；尚未review/修订及末端维度添加'}
            result_id = self.artifacts.put('run_result', result, parents=self.refs(result) + [document_id, selection, snapshot])
            self.manifest.update(status=status, stage='finished', finished_at=now(), result_artifact_id=result_id,
                                 unprocessed_ranges=self.unprocessed, issue_count=len(self.issues), model_stats=self.executor.stats)
            self.save_manifest()
            return result
        except BaseException as exc:
            self.manifest.update(status='cancelled' if isinstance(exc, asyncio.CancelledError) else 'failed',
                                 error=str(exc), finished_at=now())
            self.save_manifest()
            raise
