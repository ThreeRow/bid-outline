"""Markdown views of directory trees and validation for direct repair."""
from collections import Counter
import re

from .budget import TaskExecutionError
from .text_directory import parse, paths

HEADING = re.compile(r'^(#{1,6})[ \t]+(\S.*?)\s*$')


def format_input_tree(text):
    tree = parse(text, allow_flat=True)
    if tree.status != 'parse' or tree.depth > 6:
        return text  # Preserve the complete existing tree if it cannot be represented.
    return render_headings(tree.roots)


def render_headings(nodes, level=1):
    return '\n'.join('#' * level + ' ' + node.title +
                     ('\n' + render_headings(node.children, level + 1) if node.children else '') for node in nodes)


def validate_repair(previous, candidate, response):
    # A repair is a structure-only change. The normal B merge remains the
    # authority for proof ownership, nontechnical scope and adoption.
    lines = [line for line in response.splitlines() if line.strip()]
    if not lines or any(not HEADING.fullmatch(line) for line in lines):
        raise TaskExecutionError('修复回复没有使用纯 Markdown 目录格式')
    repaired = parse(response)
    if repaired.status != 'parse':
        raise TaskExecutionError('修复后的目录层级仍不明确')
    before = [p for p, _ in paths(parse(previous, allow_flat=True).roots)]
    old = set(before)
    after = [p for p, _ in paths(repaired.roots)]
    if [p for p in after if p in old] != before:
        raise TaskExecutionError('修复改变了已有目录的标题、父子关系或同级顺序')
    titles = lambda tree: Counter(n.title for _, n in paths(tree.roots))
    if titles(parse(candidate)) != titles(repaired):
        raise TaskExecutionError('修复改变了展开候选的标题或出现次数')
    return response
