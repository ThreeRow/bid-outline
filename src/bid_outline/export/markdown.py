"""Read-only rendering of adopted results; no model invocations."""

from __future__ import annotations

import json
import os
from collections import Counter
from pathlib import Path
from uuid import uuid4

from bid_outline.model.markdown_writeup import headings


def write_atomic(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid4().hex + ".tmp")
    with temporary.open("x", encoding="utf-8") as handle:
        handle.write(content)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


def writeup_review(nodes, *, hierarchical=False):
    positions = {None: ()}
    children = Counter()
    directory, sections = [], []
    for path, node in headings(nodes):
        parent = node['parent_id']
        if node.get('hide_in_directory') or parent not in positions:
            continue
        children[parent] += 1
        position = (*positions[parent], children[parent])
        positions[node['node_id']] = position
        number = '.'.join(map(str, position))
        directory.append('  ' * (len(position) - 1) + f'{number} {node["title"]}')
        notes = node.get('writing_notes', ())
        if hierarchical:
            sections.extend(['#' * len(path) + ' ' + node['title'], *(note['text'] for note in notes)])
        elif notes:
            label = ' / '.join(path)
            sections.extend([f'## {number} {label}', *(note['text'] for note in notes)])
    if hierarchical:
        return '\n'.join(directory), '\n\n'.join(sections)
    body = sections or ['本次没有已采用的 C 补写正文。']
    return '\n'.join(directory), '\n\n'.join(['# C 节点补写正文', *body])


def export_result(result: dict, output: Path) -> dict[str, str]:
    output = Path(output)
    if result.get('flow_version') == 'ab-directory-writeup-1':
        handoff = result['directory_writeup']['handoff']
        directory, notes = writeup_review(handoff['nodes'], hierarchical=True)
        files = {
            'directory.txt': directory + '\n',
            'directory_writeup.md': notes + '\n',
            'directory_writeup.json': json.dumps(handoff, ensure_ascii=False, indent=2) + '\n',
        }
        for name, text in files.items():
            write_atomic(output / name, text)
        return {name: str((output / name).resolve()) for name in files}
    if result.get('flow_version') in ('overall-directory-1', 'overall-directory-2', 'text-directory-1', 'collaborative-directory-1', 'collaborative-directory-2', 'collaborative-directory-3', 'collaborative-directory-4', 'collaborative-directory-5', 'collaborative-directory-6', 'collaborative-directory-7'):
        text = result.get('directory_text') or result.get('draft_text') or '尚无可用目录草稿。'
        label = '最终目录文本（未作语义验收）' if result.get('directory_text') else '未完成的目录草稿'
        if result.get('directory_state') == 'initial_draft':
            label = '阶段4初步目录（尚未review、修订及末端评价维度添加）'
        presentation = result.get('presentation')
        if presentation:
            text = presentation['markdown']
            label = '阶段4目录初稿（未作语义验收）'
        state = result.get('state') or {}
        writeup = state.get('directory_writeup')
        if writeup:
            directory, writing_notes = writeup_review(writeup['handoff']['nodes'])
            text = f'```text\n{directory}\n```'
            label = '补写路线的固定目录（未作语义验收）'
        route = state.get('c_generation_route', {})
        if route.get('route') == 'c_fallback':
            label = '生成路线：基于可用 C 分析起草（A/B 或上游仍有缺口）\n\n原因：' + '；'.join(route['reasons'])
        issues = result.get('issues', []) + result.get('unprocessed_ranges', [])
        files = {
            'backbone.md': f"# 技术标目录\n\n运行状态：{result['status']}\n\n{label}\n\n{text}\n",
            'unresolved.md': '# 未解决事项\n\n' + ('\n\n'.join(
                '```json\n' + json.dumps(item, ensure_ascii=False, indent=2) + '\n```' for item in issues)
                or '无执行问题记录；未进行全文漏提或目录语义检查。') + '\n',
            'provenance.json': json.dumps(result, ensure_ascii=False, indent=2) + '\n',
        }
        if writeup:
            files['directory.txt'] = directory + '\n'
            files['directory_writeup.md'] = writing_notes + '\n'
            files['directory_writeup.json'] = json.dumps(writeup['handoff'], ensure_ascii=False, indent=2) + '\n'
        elif presentation:
            files['directory.txt'] = presentation['plain'] + '\n'
        if result.get('stop_after') in ('candidates', 'organized', 'evaluation'):
            files.pop('backbone.md')
        if result.get('checkpoints'):
            files['checkpoints.json'] = json.dumps(result['checkpoints'], ensure_ascii=False, indent=2) + '\n'
        if result.get('state'):
            files['stage_state.json'] = json.dumps(result['state'], ensure_ascii=False, indent=2) + '\n'
            files['scope_actions.json'] = json.dumps(result['state'].get('scope_actions', []), ensure_ascii=False, indent=2) + '\n'
            if 'final_scope' in result['state']:
                files['final_scope.json'] = json.dumps(result['state']['final_scope'], ensure_ascii=False, indent=2) + '\n'
            for category, items in result['state'].get('analyses', {}).items():
                files[f'analysis/{category}.md'] = '\n\n'.join(x['text'] for x in items)
                files[f'analysis/{category}.json'] = json.dumps(items, ensure_ascii=False, indent=2) + '\n'
        if result.get('organized'):
            files.update({f'{category}.md': text for category, text in result['organized'].items()})
        for layer in result.get('refinements', []):
            files['refinement/' + layer['task_type'] + '.md'] = layer['text']
        if 'c_consumption' in result:
            files['c_consumption.json'] = json.dumps(result['c_consumption'], ensure_ascii=False, indent=2) + '\n'
        for name, content in files.items():
            write_atomic(output / name, content)
        return {name: str((output / name).resolve()) for name in files}
    outline = result.get("outline") or {}
    nodes = outline.get("nodes", [])
    lines = ["# 技术标骨干目录", "", f"运行状态：{result['status']}", "",
             result.get("completion_scope", ""), ""]
    def visit(parent, prefix):
        children = sorted((n for n in nodes if n["parent_id"] == parent), key=lambda n: n["order"])
        for index, node in enumerate(children, 1):
            numbering = prefix + [index]
            # Keep node titles as literal one-line labels rather than executable Markdown.
            title = node["title"].replace("\n", " ").replace("\r", " ")
            lines.append("  " * len(prefix) + "- " + ".".join(map(str, numbering)) + " " + title)
            visit(node["node_id"], numbering)
    visit(None, [])
    if not nodes:
        lines.append("尚无可采用骨干目录。")
    extensions = ["# 扩展建议（不属于骨干）", ""]
    for suggestion in result.get("extensions", []):
        if suggestion["review_status"] == "删除":
            continue
        extensions.extend([f"## {suggestion['topic']}", "", f"审核：{suggestion['review_status']}", "",
                           suggestion["content"], "", "适用条件：" + suggestion["conditions"], ""])
    if len(extensions) == 2:
        extensions.append("无已输出的扩展建议。")
    unresolved = ["# 未解决事项", "", f"运行状态：{result['status']}", ""]
    items = result.get("issues", []) + result.get("unprocessed_ranges", []) + [
        f for f in result.get("findings", []) if f["status"] == "open"]
    for item in items:
        unresolved.extend(["```json", json.dumps(item, ensure_ascii=False, indent=2), "```", ""])
    if not items:
        unresolved.append("无已记录的未解决事项；不代表全文语义已经验收。")
    files = {"backbone.md": "\n".join(lines) + "\n", "extensions.md": "\n".join(extensions) + "\n",
             "unresolved.md": "\n".join(unresolved) + "\n",
             "provenance.json": json.dumps(result, ensure_ascii=False, indent=2) + "\n"}
    for name, content in files.items():
        write_atomic(output / name, content)
    return {name: str((output / name).resolve()) for name in files}
