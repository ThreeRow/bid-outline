"""Match Markdown heading blocks to an immutable, program-owned directory."""

from collections import Counter, defaultdict
import re

from .markdown_outline import HEADING


FENCE = re.compile(r'^\s*(`{3,}|~{3,})(.*)$')
EMPTY = re.compile(r'(?:[-*+]\s+)?[（(]?(?:无|略|无需(?:编写|撰写|补写|补充)|不适用)[）)]?[。.]?')
UNFINISHED = re.compile(r'[,，、：:]$|(?:以及|并且|以及下列|还应|并按|应当)$')
BODY_LABEL = re.compile(r'(原文要求|组织说明|写作说明|建议)\s*[：:]?')


def headings(nodes):
    children = defaultdict(list)
    for node in nodes:
        children[node['parent_id']].append(node)

    def visit(parent, path):
        for node in sorted(children[parent], key=lambda item: item['order']):
            current = (*path, node['title'])
            yield current, node
            yield from visit(node['node_id'], current)

    return list(visit(None, ()))


def render(outline):
    return '\n'.join('#' * len(path) + ' ' + path[-1] for path, _ in outline)


def fold_body_labels(blocks, by_path):
    """Keep recognized prose labels inside an unambiguous fixed parent block."""
    counts = Counter(path for path, _ in blocks)
    result = []
    for path, lines in blocks:
        parent = path[:-1]
        label = BODY_LABEL.fullmatch(path[-1])
        if (label and path not in by_path and result and result[-1][0] == parent
                and len(by_path.get(parent, ())) == counts[parent] == 1):
            body = '\n'.join(lines).strip()
            if body and not EMPTY.fullmatch(body):
                result[-1][1].extend(['', f'**{label[1]}**', '', *lines])
        else:
            result.append((path, lines))
    return result


def parse(text, outline, protected):
    lines = text.strip().splitlines()
    diagnostics = []
    if lines and (wrapper := re.fullmatch(r'(`{3,})(?:markdown|md)?', lines[0].strip(), re.I)):
        lines = lines[1:]
        if lines and re.fullmatch(r'`{' + str(len(wrapper[1])) + r',}', lines[-1].strip()):
            lines.pop()
        else:
            diagnostics.append({'reason': '回复外层 Markdown 围栏未闭合', 'kind': 'truncated'})

    blocks, stack, preamble = [], [], []
    fence = None
    for line in lines:
        marker = FENCE.match(line)
        if fence:
            if marker and marker[1][0] == fence[0] and len(marker[1]) >= len(fence) and not marker[2].strip():
                fence = None
        elif marker:
            fence = marker[1]
        elif match := HEADING.fullmatch(line):
            level, title = len(match[1]), match[2]
            # Holes stay invalid until a following heading re-establishes its ancestors.
            stack[level - 1:] = []
            stack.extend([None] * (level - len(stack) - 1))
            stack.append(title)
            blocks.append((tuple(stack), []))
            continue
        (blocks[-1][1] if blocks else preamble).append(line)

    if any(line.strip() for line in preamble):
        diagnostics.append({'kind': 'structure', 'reason': '回复含未归属标题的正文'})
    by_path = defaultdict(list)
    for path, node in outline:
        by_path[path].append(node)
    blocks = fold_body_labels(blocks, by_path)
    expected = [path for path, _ in outline]
    actual = [path for path, _ in blocks]
    exact = expected == actual
    occurrences = Counter(actual)
    if not exact:
        missing = Counter(expected) - occurrences
        diagnostics.append({'kind': 'structure', 'reason': '回复未完整照录固定目录',
                            'missing_paths': [list(path) for path in missing.elements()]})

    notes = {}
    for index, (path, lines) in enumerate(blocks):
        body = '\n'.join(lines).strip()
        candidates = by_path[path]
        node = outline[index][1] if exact else (candidates[0] if len(candidates) == occurrences[path] == 1 else None)
        if node is None:
            diagnostics.append({'kind': 'structure', 'path': list(path), 'reason': '标题未知或位置有歧义'})
        elif not body or EMPTY.fullmatch(body):
            continue
        elif node['node_id'] in protected:
            diagnostics.append({'kind': 'structure', 'path': list(path), 'reason': '表单或真实材料栏目仅保留标题'})
        elif (fence and index == len(blocks) - 1) or UNFINISHED.search(body):
            diagnostics.append({'kind': 'truncated', 'path': list(path), 'reason': '节点正文有明显未完成的段落'})
        else:
            notes[node['node_id']] = body
    return notes, diagnostics
