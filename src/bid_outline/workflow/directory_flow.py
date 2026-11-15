"""Directory generation and staged refinement over bounded, owned subtrees."""
from bid_outline.export.markdown import write_atomic
from bid_outline.model.text_directory import Heading, parse, render
from bid_outline.model.text_tasks import TextMaterial
from .adaptive_text import AdaptiveText
from bid_outline.storage.directory_history import DirectoryHistory
from .common import identity


class DirectoryFlow:
    def __init__(self, runner):
        self.runner = runner
        self.adaptive = AdaptiveText(runner)
        self.consumption = []
        self.refinements = []
        self.history = DirectoryHistory(runner.repository, runner.artifacts)
        self.versions = []

    def adopt(self, items, stage):
        """Keep the accumulated program tree separate from individual replies."""
        expected = self.history.head('main')
        if not items and (stage != 'F01' or expected is None):
            return True
        parents = [x['artifact_id'] for x in items]
        if not items:
            parents = [expected] + [x['artifact_id'] for x in self.runner.stages if x['task_type'] == 'F01']
        source = self.adaptive.save(self.joined(items), parents)
        key = identity('snapshot_', [stage, source['artifact_id']])
        existing = self.history.find('main', key)
        # Replaying adopted logical tasks must not append another set of tree
        # versions or move a later head backwards during resume.
        if existing:
            expected = existing['expected_parent']
        decision = self.history.submit('main', key, source['artifact_id'], expected_parent=expected,
                                       max_depth=4 if stage == 'final' else None,
                                       allow_empty=stage == 'F01')
        self.versions.append(decision)
        if decision['status'] != 'adopted':
            self.runner.unprocessed.append({'task_type': stage, 'scope': '累计目录树采用',
                'parents': [source['artifact_id'], decision['decision_artifact_id']],
                'error': '目录结构不能可靠采用；保留上一有效树，修复prompt待审阅'})
            return False
        return True

    def joined(self, items):
        return '\n\n'.join(x['text'] for x in items)

    def material(self, task, current, incoming, context=''):
        label = '新增目录草稿' if task == 'N03' else '技术要求和响应事项'
        return TextMaterial(('当前目录：\n' + current if current else '当前尚无目录草稿') +
                            '\n\n' + label + '：\n' + incoming, context)

    async def update(self, task, current, item):
        previous = current
        before = len(self.runner.unprocessed)
        updated = await self._update(task, current, item)
        if len(self.runner.unprocessed) > before:
            return previous
        return updated if self.adopt(updated, task) else previous

    async def _update(self, task, current, item):
        """Check accumulated draft AND incoming material, not incoming alone."""
        before = len(self.runner.unprocessed)
        stage_start = len(self.runner.stages)
        if not current:
            if task == 'N03':
                return [item]
            outputs = await self.adaptive.transform('N04', [item], 'C独立形成目录')
            self._consumed(item, before, stage_start)
            return outputs
        body = self.material(task, self.joined(current), item['text'])
        if self.runner.perception_fits(task, body):
            result = await self.runner.attempt(task, body,
                [x['artifact_id'] for x in current] + [item['artifact_id']], '融合目录' if task == 'N03' else 'C补充')
            if result and not result.get('no_content'):
                if task == 'N04':
                    self._consumed(item, before, stage_start)
                return [result]
            if result:
                self.runner.unprocessed.append({'task_type': task, 'parents': result['parents'],
                    'scope': '目录更新', 'error': '已有目录但更新回复无；保留上版及新增材料'})
            if task == 'N04':
                self._consumed(item, before, stage_start)
                return current
            return current + [item]

        # Reserve space for existing headings/context. Full pair feasibility is
        # rechecked inside _patch; oversized incoming records are not discarded.
        limit = max(1, self.runner.config.long_input_threshold_tokens // 2)
        parts = self.adaptive.split(task, item,
            lambda text: self.material(task, '', text), context='目录更新材料', body_limit=limit)
        for part in parts:
            if part.get('blocked'):
                continue
            tree = parse(self.joined(current))
            if tree.issues:
                fixed = await self.adaptive.transform('F03', current, '更新前整理目录结构', directory=True)
                tree = parse(self.joined(fixed))
                if tree.issues:
                    self.runner.unprocessed.append({'task_type': task, 'scope': '超长目录更新',
                        'parents': [x['artifact_id'] for x in fixed] + [part['artifact_id']],
                        'error': '目录结构不明确，无法安全确定子树范围；保留草稿和新增材料'})
                    continue
                current = fixed
            nodes = await self._patch(task, tree.roots, part, [x['artifact_id'] for x in current], ())
            current = [self.adaptive.save(render(nodes), [x['artifact_id'] for x in current] + [part['artifact_id']])]
        if task == 'N04':
            self._consumed(item, before, stage_start)
        return current

    async def _patch(self, task, nodes, item, parents, ancestors):
        context = '祖先目录：' + ' / '.join(ancestors) if ancestors else ''
        body = self.material(task, render(nodes), item['text'], context)
        if self.runner.perception_fits(task, body):
            result = await self.runner.attempt(task, body, parents + [item['artifact_id']], '局部融合' if task == 'N03' else '局部C补充')
            if result and not result.get('no_content'):
                tree = parse(result['text'])
                if not tree.issues:
                    return tree.roots
            self.runner.unprocessed.append({'task_type': task, 'scope': list(ancestors),
                'parents': parents + [item['artifact_id']], 'error': '局部更新未形成明确目录；保留原子树及待处理材料'})
            return nodes
        if len(ancestors) >= 16:
            self.runner.unprocessed.append({'task_type': task, 'scope': list(ancestors),
                'parents': parents + [item['artifact_id']], 'error': '目录递归层数保护；保留未处理材料'})
            return nodes
        if len(nodes) == 1 and not nodes[0].children:
            # Incoming material may still be too large for a small existing leaf.
            parts = self.adaptive.split(task, item, lambda text: self.material(task, render(nodes), text, context))
            if len(parts) <= 1:
                self.runner.unprocessed.append({'task_type': task, 'scope': list(ancestors),
                    'parents': parents + [item['artifact_id']], 'error': '单标题更新仍超预算；保留未处理材料'})
                return nodes
            for part in parts:
                if not part.get('blocked'):
                    nodes = await self._patch(task, nodes, part, parents, ancestors)
            return nodes
        selected, add = await self._route(nodes, item, parents, ancestors)
        if selected is None:
            return nodes
        output = []
        # One incoming item can intentionally belong under several headings;
        # update each explicit scope, never choose the first ambiguous match.
        for index, node in enumerate(nodes):
            if index not in selected:
                output.append(node)
            elif self.runner.perception_fits(task, self.material(task, render([node]), item['text'], context)):
                output.extend(await self._patch(task, [node], item, parents, ancestors))
            elif node.children:
                children = await self._patch(task, node.children, item, parents, ancestors + (node.title,))
                output.append(Heading(node.title, children))
            else:
                output.extend(await self._patch(task, [node], item, parents, ancestors))
        if add:
            if task == 'N03':
                tree = parse(item['text'])
                if not tree.issues:
                    output.extend(tree.roots)
                else:
                    self.runner.unprocessed.append({'task_type': task, 'scope': list(ancestors),
                        'parents': [item['artifact_id']], 'error': '新增目录层级不明确；保留新增材料'})
            else:
                generated = await self.adaptive.transform('N04', [item], 'C新增主题', context=context)
                for result in generated:
                    tree = parse(result['text'])
                    if not tree.issues:
                        output.extend(tree.roots)
                    else:
                        self.runner.unprocessed.append({'task_type': task, 'scope': list(ancestors),
                            'parents': [result['artifact_id']], 'error': '新增主题结构不明确；保留待处理材料'})
        return output

    async def _route(self, nodes, item, parents, ancestors):
        entries = [(' / '.join(ancestors + (node.title,)), i) for i, node in enumerate(nodes)]
        if len({path for path, _ in entries}) != len(entries):
            self.runner.unprocessed.append({'task_type': 'E04', 'parents': parents,
                'scope': list(ancestors), 'error': '同级同名路径歧义；保留未更新目录'})
            return None, False
        pages, page = [], []
        def material(values):
            return TextMaterial('可选目录位置：\n' + '\n'.join(path for path, _ in values) +
                '\n\n待归属内容：\n' + item['text'])
        for entry in entries:
            if page and not self.runner.perception_fits('E04', material(page + [entry])):
                pages.append(page)
                page = []
            page.append(entry)
        if page:
            pages.append(page)
        selected, add = set(), False
        for page in pages:
            if not self.runner.perception_fits('E04', material(page)):
                self.runner.unprocessed.append({'task_type': 'E04', 'parents': parents + [item['artifact_id']],
                    'scope': list(ancestors), 'error': '位置与归属材料共同超预算；保留未处理材料'})
                return None, False
            result = await self.runner.attempt('E04', material(page), parents + [item['artifact_id']], '目录子树归属')
            if not result:
                return None, False
            answers = [line.strip() for line in result['text'].splitlines() if line.strip()]
            lookup = dict(page)
            if not answers or any(line not in lookup and line not in {'新增', '无'} for line in answers):
                self.runner.unprocessed.append({'task_type': 'E04', 'scope': list(ancestors),
                    'parents': [result['artifact_id']], 'error': '目录归属返回未知路径；保留未处理材料'})
                return None, False
            selected.update(lookup[line] for line in answers if line in lookup)
            # Only explicit 新增 creates a new topic. 无 on one page means no
            # match on that page, not permission to silently drop the material.
            add |= '新增' in answers
        if not selected and not add:
            self.runner.unprocessed.append({'task_type': 'E04', 'parents': parents + [item['artifact_id']],
                'scope': list(ancestors), 'error': '未定位到承接位置或新增主题；保留待处理材料'})
            return None, False
        return selected, add

    def _consumed(self, item, before, stage_start):
        self.consumption.append({'artifact_id': item['artifact_id'],
            'status': 'processed' if len(self.runner.unprocessed) == before else 'partial_or_failed',
            'processing_artifacts': [x['artifact_id'] for x in self.runner.stages[stage_start:]
                if x['task_type'] in {'N04', 'E04'}],
            'issues': self.runner.unprocessed[before:]})

    async def refine(self, current):
        start_errors = len(self.runner.unprocessed)
        for task in ('F01', 'F02', 'F03', 'F04'):
            before = len(self.runner.unprocessed)
            previous = current
            current = await self.adaptive.transform(task, current, {
                'F01': '目录范围清理', 'F02': '响应表达整理', 'F03': '目录结构整理', 'F04': '标题与格式整理'}[task],
                directory=True, allow_empty=task == 'F01')
            if len(self.runner.unprocessed) > before or not self.adopt(current, task):
                current = previous
            text = self.joined(current)
            record = {'task_type': task, 'artifact_ids': [x['artifact_id'] for x in current],
                      'text': text, 'status': 'processed' if len(self.runner.unprocessed) == before else 'partial_or_failed'}
            self.refinements.append(record)
            write_atomic(self.runner.run_dir / f'stages/refinement/{task}.md', text)
            if not current:
                self.runner.issues.append({'kind': 'no_technical_directory_after_scope_cleanup',
                    'detail': '范围清理后无可用技术目录；不生成替代内容'})
                break
        trees = [parse(item['text']) for item in current]
        roots = [node for tree in trees for node in tree.roots]
        problems = [problem for tree in trees for problem in tree.issues]
        too_deep = any(tree.depth > 4 for tree in trees)
        if current and (problems or too_deep):
            self.runner.unprocessed.append({'task_type': 'F04', 'scope': '最终目录结构',
                'parents': [x['artifact_id'] for x in current],
                'error': '；'.join(problems + (['目录超过四级'] if too_deep else []))})
        final = None
        if current and len(self.runner.unprocessed) == start_errors:
            if self.adopt(current, 'final'):
                version = self.history.head('main')
                final = self.adaptive.save(self.history.render_version(version),
                    [version] + [x['artifact_id'] for x in current], normalized=True,
                    directory_version_artifact_id=version)
        return current, final
