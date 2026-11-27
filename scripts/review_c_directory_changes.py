"""Build read-only per-sample reports for C-stage directory changes."""

import argparse
from collections import Counter
import json
from pathlib import Path


def read_json(path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def node_paths(nodes):
    by_parent = {}
    for node in nodes:
        by_parent.setdefault(node.get('parent_id'), []).append(node)
    for siblings in by_parent.values():
        siblings.sort(key=lambda node: node.get('order', 0))
    result = {}

    def walk(parent, prefix=()):
        for node in by_parent.get(parent, ()):
            path = (*prefix, node['title'])
            result[node['node_id']] = (path, node)
            walk(node['node_id'], path)

    walk(None)
    return result


def c_activity(state):
    rows = [row for row in state.get('material_consumption', ()) if row.get('category') == 'C']
    if state.get('directory_writeup'):
        rows.extend(
            {'task_type': 'G07-C-WRITEUP', **batch}
            for batch in state['directory_writeup'].get('handoff', {}).get('batches', ())
        )
    return rows


def version_nodes(artifact_dir, version_id):
    if not version_id:
        return []
    artifact = read_json(artifact_dir / f'{version_id}.json')
    return artifact.get('data', {}).get('nodes', [])


def structural_changes(before, after):
    old, new = node_paths(before), node_paths(after)
    changes = []
    for node_id in old.keys() - new.keys():
        path, node = old[node_id]
        changes.append({'change': '删除', 'before': path, 'after': None, 'title': node['title']})
    for node_id in new.keys() - old.keys():
        path, node = new[node_id]
        changes.append({'change': '新增', 'before': None, 'after': path, 'title': node['title']})
    for node_id in old.keys() & new.keys():
        old_path, old_node = old[node_id]
        new_path, new_node = new[node_id]
        if old_path == new_path and old_node.get('order') == new_node.get('order'):
            continue
        changes.append({'change': '移位或改名', 'before': old_path, 'after': new_path,
                        'title': old_node['title'], 'new_title': new_node['title'],
                        'before_order': old_node.get('order'), 'after_order': new_node.get('order')})
    return sorted(changes, key=lambda row: (row.get('before') or row.get('after') or (), row['change']))


def tree_text(nodes):
    by_parent = {}
    for node in nodes:
        by_parent.setdefault(node.get('parent_id'), []).append(node)
    for siblings in by_parent.values():
        siblings.sort(key=lambda node: node.get('order', 0))
    lines = []

    def walk(parent, prefix=()):
        for index, node in enumerate(by_parent.get(parent, ()), 1):
            position = (*prefix, index)
            number = '.'.join(map(str, position))
            lines.append('  ' * len(prefix) + f'{number} {node["title"]}')
            walk(node['node_id'], position)

    walk(None)
    return '\n'.join(lines) if lines else '(空目录)'


def code_fence(text):
    return '```text\n' + text + '\n```'


def sample_report(sample_dir, sample=None):
    sample = sample or sample_dir.name
    result = read_json(sample_dir / 'exports/provenance.json')
    manifest = read_json(sample_dir / 'manifest.json')
    state = result.get('state', {})
    before_ref = state.get('c_baseline')
    after_ref = state.get('draft')
    before = before_ref.get('directory_version_artifact_id') if before_ref else None
    after = after_ref.get('directory_version_artifact_id') if after_ref else None
    source = sample_dir / 'artifacts'
    versions = {}
    for ref in (before, after):
        if not ref or ref in versions:
            continue
        versions[ref] = version_nodes(source, ref)
    old_nodes = versions.get(before, [])
    new_nodes = versions.get(after, [])
    activity = c_activity(state)
    expanded = state.get('expanded') or {}
    b_nodes = version_nodes(source, expanded.get('directory_version_artifact_id'))
    lines = [f'# {sample} C 阶段目录对照', '',
             f"运行状态：{result.get('status', manifest.get('status', '未知'))}",
             f"完成阶段：{manifest.get('stage', '未知')}",
             f"C 路线：{state.get('c_generation_route', {}).get('route', '尚未进入 C')}", '']
    if not before_ref or not after_ref:
        lines.extend(['## 状态', '',
                      '本次没有同时形成正式 C 处理前基线和最终 C 后目录，因此不能生成完整结构对照。'])
        if b_nodes:
            lines.extend(['', '## 已有 B 展开目录', '', code_fence(tree_text(b_nodes))])
        elif expanded.get('text'):
            lines.extend(['', '## 已有 B 展开目录', '', code_fence(expanded['text'])])
        lines.extend(['', '## C 阶段调用', ''])
        if activity:
            lines.extend(f"- {row.get('task_type', 'C')}：{row.get('status', '未知')}" for row in activity)
        else:
            lines.append('本次运行未记录 C 阶段目录生成调用。')
        return '\n'.join(lines) + '\n'

    changes = structural_changes(old_nodes, new_nodes)
    c_generations = [row for row in state.get('material_consumption', ()) if row.get('category') == 'C']
    handoff = state.get('directory_writeup', {}).get('handoff', {})
    notes = [(node, note) for node in handoff.get('nodes', ()) for note in node.get('writing_notes', ())]
    if b_nodes:
        lines.extend(['## B 展开后目录', '', code_fence(tree_text(b_nodes)), ''])
    lines.extend(['## 正式 C 处理前目录', '', code_fence(tree_text(old_nodes)), '',
                  '## 最终 C 后目录', '', code_fence(tree_text(new_nodes)), '',
                  '## 结构变化', ''])
    if changes:
        for row in changes:
            if row['change'] == '新增':
                lines.append('- 新增 `' + ' / '.join(row['after']) + '`')
            elif row['change'] == '删除':
                lines.append('- 删除 `' + ' / '.join(row['before']) + '`')
            else:
                lines.append('- 移位或改名 `' + ' / '.join(row['before']) + '` → `' +
                             ' / '.join(row['after']) + '`')
    else:
        lines.append('节点 ID、标题、父级和同级顺序均未发生变化。')
    if c_generations:
        lines.extend(['', '## 每次 C 目录生成', ''])
        for index, row in enumerate(c_generations, 1):
            before_nodes = version_nodes(source, row.get('before_version'))
            after_nodes = version_nodes(source, row.get('after_version'))
            lines.extend([f"### 第 {index} 次，{row.get('task_type')}，{row.get('status')}", '',
                          '生成前目录', '', code_fence(tree_text(before_nodes)), '',
                          '生成后目录', '', code_fence(tree_text(after_nodes)), '',
                          '相对生成前的结构变化'])
            delta = structural_changes(before_nodes, after_nodes)
            if delta:
                for entry in delta:
                    if entry['change'] == '新增':
                        lines.append('- 新增 `' + ' / '.join(entry['after']) + '`')
                    elif entry['change'] == '删除':
                        lines.append('- 删除 `' + ' / '.join(entry['before']) + '`')
                    else:
                        lines.append('- 移位或改名 `' + ' / '.join(entry['before']) + '` → `' +
                                     ' / '.join(entry['after']) + '`')
            else:
                lines.append('节点 ID、标题、父级和同级顺序均未发生变化。')
            lines.append('')
    if handoff:
        lines.extend(['', '## C 补写正文及目录核对', '',
                      f"固定树节点身份、标题、父级和同级顺序相对 C 基线保持不变：{'是' if not structural_changes(old_nodes, new_nodes) else '否'}。", ''])
        if notes:
            for node, note in notes:
                lines.append(f"### {' / '.join(node_paths(handoff['nodes'])[node['node_id']][0])}")
                lines.extend(['', note.get('text', ''), ''])
        else:
            lines.append('没有已采用的 C 补写正文。')
        lines.extend(['', 'C 批次状态：'])
        lines.extend(f"- 第 {row.get('index')} 批：{row.get('status')}，输入 {row.get('input_tokens')} tokens"
                     for row in handoff.get('batches', ()))
    else:
        lines.extend(['', '## C 生成调用', ''])
        lines.extend(f"- {row.get('task_type')}：{row.get('status')}" for row in activity)
    lines.extend(['', f"目录节点数：C 前 {len(old_nodes)}，C 后 {len(new_nodes)}，结构变化 {len(changes)}。"])
    return '\n'.join(lines) + '\n'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path, help='包含 Sxx 子目录的批次运行目录')
    parser.add_argument('--output', type=Path, help='汇总目录，默认写入 RUN/c_directory_review')
    args = parser.parse_args()
    run_dir = args.run.resolve()
    output = (args.output or run_dir / 'c_directory_review').resolve()
    samples = sorted(path for path in run_dir.glob('S[0-9][0-9]') if path.is_dir())
    if not samples:
        parser.error(f'没有找到 Sxx 样本目录：{run_dir}')
    output.mkdir(parents=True, exist_ok=True)
    summary = ['# C 阶段目录变化检查', '',
               '每个样本报告分别展示正式 C 处理前基线、C 后目录、逐次 C 目录生成及节点结构变化。未进入 C 的样本明确标记。', '',
               '| 样本 | 运行状态 | C 路线 | C 前节点 | C 后节点 | 结构变化 | 报告 |',
               '|---|---|---|---:|---:|---:|---|']
    for folder in samples:
        nested = folder / 'generation'
        sample_dir = nested if nested.is_dir() else folder
        result = read_json(sample_dir / 'exports/provenance.json')
        state = result.get('state', {})
        before = state.get('c_baseline')
        after = state.get('draft')
        report = sample_report(sample_dir, folder.name)
        target = output / f'{folder.name}.md'
        target.write_text(report, encoding='utf-8')
        if before and after:
            before_nodes = version_nodes(sample_dir / 'artifacts', before['directory_version_artifact_id'])
            after_nodes = version_nodes(sample_dir / 'artifacts', after['directory_version_artifact_id'])
            changes = len(structural_changes(before_nodes, after_nodes))
            counts = (len(before_nodes), len(after_nodes), str(changes))
        else:
            counts = ('-', '-', '-')
        route = state.get('c_generation_route', {}).get('route', '未运行')
        summary.append(f"| {folder.name} | {result.get('status', read_json(sample_dir / 'manifest.json').get('status', '未知'))} | "
                       f"{route} | {counts[0]} | {counts[1]} | {counts[2]} | [{target.name}]({target.name}) |")
    (output / 'README.md').write_text('\n'.join(summary) + '\n', encoding='utf-8')
    print(output)


if __name__ == '__main__':
    main()
