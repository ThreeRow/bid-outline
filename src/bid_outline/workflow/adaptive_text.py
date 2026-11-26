"""Bounded processing of intermediate text, with full-request admission checks."""
from bid_outline.model.packing import pack_items
from bid_outline.model.markdown_outline import format_input_tree, render_headings
from bid_outline.model.text_tasks import TextMaterial
from bid_outline.model.text_directory import parse, paths, render
from bid_outline.model.directory_labels import ATTACHMENT_REFERENCE, label_key, without_attachment_reference
from .common import bounded_map, identity
from .directory_cleanup import a_directory_scope, clean_attachment_labels
from .deviation_forms import reconcile, restore_positions, visible_roots
from .framework_support import restore_numbered_peers


def retain_format_references(previous, merged):
    tree = parse(merged, allow_flat=True)
    if tree.status != 'parse':
        return merged

    def key(title):
        return label_key(without_attachment_reference(title))
    refs, targets = {}, {}
    for text in previous:
        for path, node in paths(parse(text, allow_flat=True).roots):
            if ATTACHMENT_REFERENCE.search(node.title):
                refs.setdefault(tuple(map(key, path)), set()).add(node.title)
    for path, node in paths(tree.roots):
        targets.setdefault(tuple(map(key, path)), []).append(node)
    changed = False
    for path, cited in refs.items():
        candidates = targets.get(path, [])
        if len(cited) != 1 or len(candidates) != 1 or ATTACHMENT_REFERENCE.search(candidates[0].title):
            continue
        original, = cited
        candidates[0].title += ATTACHMENT_REFERENCE.search(original)[0]
        changed = True
    return render(tree.roots) if changed else merged


class AdaptiveText:
    def __init__(self, runner):
        self.runner = runner
        self.config = runner.config

    def save(self, text, parents, **metadata):
        aid = self.runner.artifacts.put('text_fragment', {'text': text, **metadata}, parents=parents)
        return {'text': text, 'artifact_id': aid, **metadata}

    def scope_a(self, item):
        if item.get('no_content'):
            return item
        tree = parse(item['text'], allow_flat=True)
        if tree.status != 'parse':
            return item
        original = render(tree.roots)
        sources = getattr(self.runner, 'sources', None)
        records = sources('A') if sources else ()
        repairs = restore_numbered_peers(tree.roots, records)
        roots, removed = a_directory_scope(tree.roots, records)
        repairs.extend(clean_attachment_labels(roots, records))
        if fixed_forms := getattr(self.runner, 'fixed_deviations', None):
            roots, cuts = reconcile(roots, fixed_forms())
            removed.extend(cuts)
        text = render_headings(roots) if tree.depth <= 6 else render(roots)
        if not (removed or repairs or render(roots) != original):
            return item
        scoped = {key: value for key, value in item.items() if key != 'directory_version_artifact_id'}
        scoped.update(self.save(text, [item['artifact_id']], a_scope_removals=removed, a_source_repairs=repairs))
        if record_cleanup := getattr(self.runner, 'record_cleanup', None):
            record_cleanup('A', scoped, removed)
        return {**scoped, 'no_content': not roots}

    def split(self, task, item, wrap=lambda text: text, *, directory=False, context='', body_limit=None, request_only=False):
        """Lossless source slicing. Context never becomes owned output text."""
        text = item['text']
        def fits(body):
            value = wrap(body)
            return ((body_limit is None or self.runner.executor.budget.text_tokens(body) <= body_limit)
                    and (self.runner.fits(task, value) if request_only else self.runner.perception_fits(task, value)))
        if fits(text):
            return [item]
        # Prefer subtree boundaries without re-rendering or dropping source lines.
        offsets = [0]
        cursor = 0
        for line in text.splitlines(keepends=True):
            cursor += len(line)
            if line.endswith('\n'):
                offsets.append(cursor)
        offsets.append(len(text))
        spans, start = [], 0
        target = min(self.config.split_target_tokens, self.config.long_input_threshold_tokens,
                     body_limit if body_limit is not None else self.config.split_target_tokens)
        while start < len(text):
            end = start
            for pos in offsets:
                if pos <= start:
                    continue
                body = text[start:pos]
                if self.runner.executor.budget.text_tokens(body) > target or not fits(body):
                    break
                end = pos
            if end == start:
                # Long lines/paragraphs are sliced by character offsets, then
                # every complete wrapped request is checked again.
                lo, hi = start + 1, len(text)
                while lo <= hi:
                    mid = (lo + hi) // 2
                    body = text[start:mid]
                    if self.runner.executor.budget.text_tokens(body) <= target and fits(body):
                        end, lo = mid, mid + 1
                    else:
                        hi = mid - 1
            if end == start:
                self.runner.unprocessed.append({'task_type': task, 'parents': [item['artifact_id']],
                    'scope': context, 'error': '必要上下文或不可拆单元超过完整请求预算；保留原片段'})
                return [dict(item, blocked=True)]
            spans.append((start, end))
            start = end
        return [self.save(text[a:b], [item['artifact_id']], source_heading=item.get('source_heading', ''),
                          source_span={'start': a, 'end': b}, context=context, directory=directory)
                for a, b in spans]

    async def transform(self, task, items, name, *, directory=False, allow_empty=False, context=''):
        planned = []
        for item in items:
            # A directory is first separated by complete root subtrees. A large
            # root is sliced with its ancestor context, rather than flattening it.
            tree = parse(item['text']) if directory else None
            if tree and not tree.issues and not self.runner.perception_fits(task, TextMaterial(item['text'], context)):
                async def visit(node, ancestors=()):
                    local_context = context + ('\n祖先目录：' + ' / '.join(ancestors) if ancestors else '')
                    text = render([node])
                    fragment = self.save(text, [item['artifact_id']], source_heading=local_context)
                    if self.runner.perception_fits(task, TextMaterial(text, local_context)):
                        return await self.transform(task, [fragment], name, allow_empty=allow_empty, context=local_context)
                    if not node.children:
                        self.runner.unprocessed.append({'task_type': task, 'scope': local_context,
                            'parents': [fragment['artifact_id']], 'error': '单个目录标题超长；保留原子树'})
                        return [dict(fragment, processing_failed=True)]
                    # Process the parent's own title too (including scope removal),
                    # then preserve child identities outside model-owned patches.
                    head = self.save(node.title, [item['artifact_id']])
                    # Scope decisions must see owned contents, not infer an
                    # entire subtree's relevance from its wrapper title alone.
                    headers = ([head] if allow_empty else await self.transform(task, [head], name + ':父标题',
                        context=local_context))
                    if not headers:
                        return []
                    header_tree = parse('\n'.join(x['text'] for x in headers))
                    if len(header_tree.roots) != 1 or header_tree.issues:
                        self.runner.unprocessed.append({'task_type': task, 'scope': local_context,
                            'parents': [x['artifact_id'] for x in headers], 'error': '父标题处理后结构不明确；保留原子树'})
                        return [dict(fragment, processing_failed=True)]
                    child_groups = await bounded_map(lambda child: visit(child, ancestors + (node.title,)), node.children,
                        workers=self.config.workers, capacity=self.config.queue_capacity)
                    child_items = [x for group in child_groups for x in group]
                    if allow_empty and not child_items:
                        return []
                    children = []
                    for child in child_items:
                        children.extend(parse(child['text']).roots)
                    root = header_tree.roots[0]
                    root.children.extend(children)
                    return [self.save(render([root]), [x['artifact_id'] for x in headers + child_items],
                        processing_failed=any(x.get('processing_failed') for x in headers + child_items))]
                groups = await bounded_map(visit, tree.roots, workers=self.config.workers, capacity=self.config.queue_capacity)
                # These are disjoint complete subtrees; deterministic joining
                # preserves ownership without another free-form model rewrite.
                planned.extend((dict(x, already_processed=True), context) for group in groups for x in group)
            else:
                wrap = lambda text: TextMaterial(text, context)
                planned.extend((part, context) for part in self.split(task, item, wrap, context=context))

        async def process(pair):
            item, local_context = pair
            if item.get('blocked') or item.get('already_processed'):
                return [item]
            result = await self.runner.attempt(task, TextMaterial(item['text'], local_context),
                [item['artifact_id']], name)
            if result is None or (result.get('no_content') and not allow_empty):
                if result:
                    self.runner.unprocessed.append({'task_type': task, 'scope': name,
                        'parents': [item['artifact_id'], result['artifact_id']],
                        'error': '已有非空内容但处理回复无；保留原片段'})
                return [dict(item, processing_failed=True)]
            if result.get('no_content'):
                return []
            # A long reply remains complete. Split for the NEXT consumer, never
            # ask repeatedly for compression merely because it became long.
            return [dict(result, output_over_threshold=not self.runner.perception_fits(task, result['text']))]

        groups = await bounded_map(process, planned, workers=self.config.workers, capacity=self.config.queue_capacity)
        return [{k: v for k, v in item.items() if k != 'already_processed'} for group in groups for item in group]

    async def consolidate(self, category, items, *, force=False):
        task = 'E03-' + category
        if category == 'A':
            items = map(self.scope_a, items)
        elif category == 'B' and (restore_b := getattr(self.runner, 'restore_b', None)):
            items = map(restore_b, items)
        current = [x for x in items if not x.get('no_content')]
        if not current:
            return []
        if len(current) == 1 and not force and not current[0].get('requires_consolidation'):
            return current
        def material(group):
            pieces = []
            for item in group:
                text = item['text']
                if category == 'A':
                    if getattr(self.runner, 'fixed_deviations', None):
                        tree = parse(text, allow_flat=True)
                        if tree.status == 'parse':
                            text = render_headings(visible_roots(tree.roots))
                    text = format_input_tree(text)
                if text:
                    pieces.append(('来源区域：' + item['source_heading'] + '\n' if item.get('source_heading') else '') + text)
            return '\n\n'.join(pieces)
        seen = set()
        for level in range(self.config.summary_levels):
            signature = identity('', [x['text'] for x in current])
            if signature in seen:
                break
            seen.add(signature)
            pieces = []
            for item in current:
                pieces.extend(self.split(task, item, lambda text: material([dict(item, text=text)])))
            groups = pack_items(pieces, lambda group: self.runner.perception_fits(task, material(group)))
            async def merge(pair):
                n, group = pair
                if any(x.get('blocked') for x in group):
                    return group, False
                if len(group) == 1 and not force and not group[0].get('requires_consolidation'):
                    return group, True
                request = material(group)
                if not request:
                    return group, True
                result = await self.runner.attempt(task, request,
                    [x['artifact_id'] for x in group], f'{category}整合:{level}:{n}')
                if category == 'A' and result and not result.get('no_content'):
                    result = self.scope_a(result)
                elif category == 'B' and result and restore_b:
                    result = restore_b(result)
                if result is None or result.get('no_content'):
                    if result:
                        self.runner.unprocessed.append({'task_type': task, 'scope': category,
                            'parents': [x['artifact_id'] for x in group] + [result['artifact_id']],
                            'error': '非空资料整合回复无；保留完整分册'})
                    return group, False
                if category == 'A':
                    restored = retain_format_references([x['text'] for x in group], result['text'])
                    if getattr(self.runner, 'fixed_deviations', None):
                        tree = parse(restored, allow_flat=True)
                        if tree.status == 'parse':
                            roots = visible_roots(tree.roots)
                            if not roots:
                                return group, False
                            restore_positions(roots, [parse(x['text'], allow_flat=True).roots for x in group])
                            restored = render(roots)
                    if restored != result['text']:
                        dependencies = [result['artifact_id']] + [x['artifact_id'] for x in group]
                        result = {**result, **self.save(restored, dependencies, format_references_restored=True)}
                return [dict(result, consolidated=True,
                    output_over_threshold=not self.runner.perception_fits(task, result['text']))], True
            processed = await bounded_map(merge, list(enumerate(groups)),
                workers=self.config.workers, capacity=self.config.queue_capacity)
            outputs = [x for group, _ in processed for x in group]
            if not all(ok for _, ok in processed):
                return outputs
            if len(outputs) == 1:
                # Large outputs will be split when the next task consumes them.
                return outputs
            if len(outputs) >= len(current) and sum(len(x['text']) for x in outputs) >= sum(len(x['text']) for x in current):
                current = outputs
                break
            current, force = outputs, False
        self.runner.issues.append({'kind': 'preserved_text_volumes', 'category': category,
            'artifact_ids': [x['artifact_id'] for x in current],
            'detail': '整合达到有限轮数或无继续归并空间；保留分册供后续处理'})
        return current
