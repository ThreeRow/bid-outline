"""Write C requirements onto one fixed directory version."""

from collections import Counter, defaultdict

from bid_outline.model import markdown_writeup
from bid_outline.model.budget import BudgetExceeded, TaskExecutionError
from bid_outline.model.directory_labels import display_label
from bid_outline.model.executor import OutputTruncated
from bid_outline.model.text_tasks import TextMaterial, WRITEUP_TASK
from .common import artifact_refs, bounded_map
from .directory_cleanup import role
from .deviation_forms import table_key
from . import writeup_source


def source_references(value):
    if isinstance(value, dict):
        if 'element_ids' in value and ('document_artifact_id' in value or 'document_id' in value):
            return [writeup_source.source_locator(value)]
        return [ref for item in value.values() for ref in source_references(item)]
    if isinstance(value, (list, tuple)):
        return [ref for item in value for ref in source_references(item)]
    return []


def prepared_nodes(nodes, *, adopted_labels=False, existing_basis=None):
    result = []
    for row in nodes:
        title = row['title'] if row.get('format_specified') else row.get('display_title', row['title'])
        if adopted_labels:
            title = display_label(row)
        node = {key: row[key] for key in ('node_id', 'parent_id', 'order', 'format_specified',
                                         'title_notes', 'material_requirement', 'hide_in_directory',
                                         'ab_title', 'fixed_form_id', 'format_evidence_ids',
                                         'writing_basis', 'writing_basis_sources') if key in row}
        node.update(title=title, independent_form=bool(row.get('independent_form') or row.get('fixed_form_id')
                                                      or role(row['title']) == 'form'))
        if existing_basis and (basis := existing_basis.get(row['node_id'])):
            for field in ('writing_basis', 'writing_basis_sources'):
                node[field] = list(dict.fromkeys([*row.get(field, ()), *basis.get(field, ())]))
        if title != row['title']:
            node['source_title'] = row['title']
        if row.get('format_evidence'):
            node['format_sources'] = writeup_source.unique_sources(source_references(row['format_evidence']))
        if requirement := node.get('material_requirement'):
            node['material_requirement'] = {**requirement,
                'evidence': writeup_source.unique_sources(source_references(requirement.get('evidence', [])))}
        result.append(node)
    return result


def protected_nodes(outline):
    ids, paths = set(), []
    duplicates = Counter(path for path, _ in outline)
    positions = {None: ()}
    for path, node in outline:
        node_id, parent = node['node_id'], node['parent_id']
        positions[node_id] = (*positions[parent], node['order'])
        if parent in ids or node.get('hide_in_directory') or node['independent_form'] or node.get('material_requirement'):
            ids.add(node_id)
            label = ' / '.join(path)
            if duplicates[path] > 1:
                label += '（各级同级位置 ' + '.'.join(map(str, positions[node_id])) + '）'
            paths.append(label)
    return ids, '\n'.join(paths)


def pending_refs(entry):
    keys = ('kind', 'task_type', 'node_id', 'path', 'paths', 'missing_paths', 'category',
            'scope', 'reason', 'error', 'batch_artifact_id', 'reply_artifact_id')
    records = [{**row, 'source': writeup_source.source_locator(row['source']),
        'context_sources': [writeup_source.source_locator(ref) for ref in row.get('context_sources', ())]}
        for row in entry.get('records', ())] if entry.get('kind') == 'material_requirement_pending' else []
    return {**{key: entry[key] for key in keys if key in entry},
            **({'records': records} if records else {}),
            'artifact_ids': list(dict.fromkeys(artifact_refs(entry))),
            'sources': writeup_source.unique_sources(source_references(entry))}


async def write(runner, baseline):
    cleanup = runner.state['final_scope']
    analyses = {category: [{key: item[key] for key in ('artifact_id', 'source_heading', 'processing_failed',
                                                       'blocked', 'no_content') if key in item}
                           | ({'text': item['text']} if not (item.get('processing_failed') or item.get('blocked')) else {})
                           for item in items] for category, items in runner.state['analyses'].items()}
    return await write_fixed(
        runner, baseline['directory_version_artifact_id'], runner.manifest['document_artifact_id'],
        runner.extraction.index.document, runner.extraction.selected,
        requirements=runner.state.get('retained_material_requirements', ()), analyses=analyses,
        pending=[*cleanup['pending'], *runner.state.get('material_requirement_pending', ())],
        divisions=cleanup.get('divisions', ()))


async def write_fixed(runner, version, document_id, document, selected, *, requirements=(), analyses=None,
                      pending=(), divisions=(), adopted_labels=False, existing_basis=None):
    nodes = prepared_nodes(runner.artifacts.get(version)['nodes'], adopted_labels=adopted_labels,
                           existing_basis=existing_basis)
    outline = markdown_writeup.headings(nodes)
    hidden = set()
    visible = []
    for path, node in outline:
        if (node['parent_id'] in hidden or table_key(node['title']) or
                (adopted_labels and (node.get('hide_in_directory') or table_key(node.get('source_title', node['title']))))):
            hidden.add(node['node_id'])
        else:
            visible.append((path, node))
    fixed_markdown = markdown_writeup.render(visible)
    markdown_supported = max((len(path) for path, _ in visible), default=0) <= 6
    protected, _ = protected_nodes(outline)
    visible_protected, protected_paths = protected_nodes(visible)
    units = writeup_source.located_units(document, selected, document_id)
    if adopted_labels and not units:
        runner.unprocessed.append({'task_type': WRITEUP_TASK, 'category': 'C', 'kind': 'missing_c_source',
                                   'reason': '来源运行没有可用于补写的 C 定位原文', 'parents': [document_id]})
    paths_by_id = {node['node_id']: path for path, node in outline}
    for row in requirements:
        if row['category'] == 'C' or row['node_id'] in protected:
            continue
        # C already reads its full located source. Add only the separately
        # retained A/B records that this writable node needs.
        units.append({'text': row['text'], 'source': writeup_source.source_locator(row['source']),
                      'context': row['context'], 'scope_note': ('技术评审原文（评分条件按原文）' if row['category'] == 'B'
                          else '编制要求原文') + '，对应目录栏目：' + ' / '.join(paths_by_id[row['node_id']]),
                      'context_sources': [writeup_source.source_locator(ref) for ref in row['context_sources']]})
    budget = runner.executor.budget
    heading_tokens = budget.text_tokens(fixed_markdown)
    body_allowance = runner.config.max_tokens - heading_tokens

    def material(raw):
        return TextMaterial('完整技术标目录\n' + fixed_markdown + '\n\n本批招标文件原文\n' + raw,
                            protected_paths=protected_paths)

    def fits(group):
        raw = writeup_source.render_units(group)
        source_tokens = budget.text_tokens(raw)
        # The reply also has explanatory text beyond the source it may quote.
        estimated_body = source_tokens + max(1, source_tokens // 5)
        return estimated_body <= body_allowance and runner.fits(WRITEUP_TASK, material(raw))

    blocked, blocked_status = None, 'oversize'
    if not markdown_supported:
        blocked = '固定目录超过标准 Markdown 的六级标题范围'
    elif units and len(visible_protected) == len(visible):
        blocked, blocked_status = '固定目录中没有可补写的技术章节', 'unplaced'
    elif units and (body_allowance <= 0 or not runner.fits(WRITEUP_TASK, material(''))):
        blocked = '任务说明、完整目录和输出预留已用尽请求窗口'
    blocked_groups = [(units, False)] if units else []
    plan = blocked_groups if blocked else writeup_source.batches(
        units, {element.element_id: element for element in document.elements}, fits)
    if blocked and not units:
        runner.unprocessed.append({'task_type': WRITEUP_TASK, 'scope': '固定目录', 'error': blocked, 'parents': [version]})
    if any(admitted for _, admitted in plan):
        runner.manifest['stage'] = WRITEUP_TASK
        runner.save_manifest()

    async def one(job):
        index, (group, admitted) = job
        sources = [unit['source'] for unit in group]
        context_sources = writeup_source.unique_sources(ref for unit in group for ref in unit['context_sources'])
        raw = writeup_source.render_units(group)
        task_input = material(raw)
        request_tokens = budget.count(runner.messages(WRITEUP_TASK, task_input), task_type=WRITEUP_TASK)
        record = {'index': index, 'sources': sources, 'context_sources': context_sources,
                  'input_tokens': request_tokens, 'generation_reserve_tokens': runner.config.max_tokens,
                  'heading_tokens': heading_tokens, 'source_material_tokens': budget.text_tokens(raw)}
        batch_id = runner.artifacts.put('directory_writeup_input', {**record, 'text': raw}, parents=[version, document_id])
        record['batch_artifact_id'] = batch_id
        if not admitted:
            return {**record, 'status': blocked_status,
                    'reason': blocked or '原文单元及必要条件无法在窗口内安全拆分'}, {}, []
        try:
            reply = await runner.call(WRITEUP_TASK, task_input, [version, batch_id], f'C 原文补写第 {index} 批')
        except TaskExecutionError as error:
            status = 'truncated' if isinstance(error, OutputTruncated) else 'oversize' if isinstance(error, BudgetExceeded) else 'failed'
            return {**record, 'status': status, 'reason': str(error)}, {}, []
        notes, diagnostics = markdown_writeup.parse(reply['text'], visible, visible_protected)
        status = 'partial' if diagnostics and notes else 'unresolved' if diagnostics else 'written' if notes else 'blank'
        return {**record, 'status': status, 'reply_artifact_id': reply['artifact_id'],
                'task_id': reply['task_id'], 'node_ids': list(notes)}, notes, diagnostics

    writing_notes, batch_records = defaultdict(list), []
    completed = await bounded_map(one, list(enumerate(plan, 1)),
                                  workers=runner.config.workers, capacity=runner.config.queue_capacity)
    for batch, bodies, diagnostics in completed:
        batch_records.append(batch)
        links = {key: batch[key] for key in ('batch_artifact_id', 'reply_artifact_id') if key in batch}
        if 'reason' in batch:
            runner.unprocessed.append({'task_type': WRITEUP_TASK, 'scope': f"C 原文第 {batch['index']} 批",
                                       'kind': batch['status'], 'error': batch['reason'], 'sources': batch['sources'], **links})
        for entry in diagnostics:
            target = runner.unprocessed if entry['kind'] == 'truncated' else runner.issues
            target.append({'task_type': WRITEUP_TASK, **entry, **links})
        for node_id, text in bodies.items():
            writing_notes[node_id].append({'text': text, **links})

    by_node = defaultdict(list)
    for row in requirements:
        by_node[row['node_id']].append({**row, 'source': writeup_source.source_locator(row['source']),
            'context_sources': [writeup_source.source_locator(ref) for ref in row['context_sources']]})
    handoff = {'contract': 'directory-writeup-1', 'directory_version_artifact_id': version,
               'nodes': [{**node, 'writing_notes': writing_notes[node['node_id']],
                          **({'proof_requirements': by_node[node['node_id']]} if node['node_id'] in by_node else {})}
                         for node in nodes],
               'analyses': analyses if analyses is not None else {},
               'divisions': [{**item, 'sources': writeup_source.unique_sources(source_references(item['sources']))}
                             for item in divisions],
               'batches': batch_records,
               'pending': [pending_refs(entry) for entry in [*runner.issues, *runner.unprocessed, *pending]]}
    result = {'handoff': handoff}
    artifact_id = runner.artifacts.put('directory_writeup', result,
                                       parents=list(dict.fromkeys(artifact_refs(result))))
    return {'artifact_id': artifact_id, **result}
