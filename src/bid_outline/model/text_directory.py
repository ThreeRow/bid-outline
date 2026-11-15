"""Tolerant plain-text directories; source replies remain separate from rendering."""
from dataclasses import dataclass, field
import re


@dataclass
class Heading:
    title: str
    children: list = field(default_factory=list)
    raw_line: str = ''


@dataclass
class Directory:
    roots: list[Heading]
    issues: list[str]

    @property
    def depth(self):
        def depth(node):
            return 1 + max((depth(child) for child in node.children), default=0)
        return max((depth(node) for node in self.roots), default=0)


def render(nodes, level=0):
    return '\n'.join('  ' * level + node.title +
        ('\n' + render(node.children, level + 1) if node.children else '') for node in nodes)


def parse(text):
    """Use explicit indentation/numbering only, never title semantics to infer edges."""
    roots, stack, issues = [], [], []
    lines = [line for line in text.splitlines() if line.strip()]
    chinese_seen = any(re.match(r'^[一二三四五六七八九十百]+[、．.]', x.strip()) for x in lines)
    structured = False
    for raw in lines:
        expanded = raw.replace('\u3000', ' ').expandtabs(4)
        indent = len(expanded) - len(expanded.lstrip())
        title = expanded.strip()
        if title.startswith('```'):
            continue
        md = re.match(r'^(#{1,6})\s+(.+)$', title)
        chinese = re.match(r'^([一二三四五六七八九十百]+)[、．.]\s*(.+)$', title)
        bracket = re.match(r'^[（(](?:\d+|[一二三四五六七八九十百]+)[）)]\s*(.+)$', title)
        number = re.match(r'^(\d+(?:\.\d+)*)(?:[.、．、)]\s*|\s+)(.+)$', title)
        bullet = re.match(r'^[-*+]\s+(.+)$', title)
        level = None
        if md:
            level, title = len(md[1]), md[2].strip()
        elif number:
            level = number[1].count('.') + 1 + (1 if chinese_seen else 0)
            title = number[2].strip()
        elif chinese:
            level, title = 1, chinese[2].strip()
        elif bracket:
            level, title = (2 if chinese_seen else 1), bracket[1].strip()
        elif bullet:
            title = bullet[1].strip()
        structured |= bool(indent or level is not None or bullet)
        # Explicit indentation takes precedence for mixed numbered lists.
        if indent or level is None:
            while stack and stack[-1][0] >= indent:
                stack.pop()
            target = stack[-1][1].children if stack else roots
            node = Heading(title, raw_line=raw)
            target.append(node)
            stack.append((indent, node))
        else:
            if level > len(stack) + 1:
                issues.append('目录编号或标题层级跳级：' + raw)
                level = len(stack) + 1
            stack = stack[:level - 1]
            node = Heading(title, raw_line=raw)
            (stack[-1][1].children if stack else roots).append(node)
            stack.append((level - 1, node))
    if len(lines) > 1 and not structured:
        issues.append('多行平排目录缺少可确认的层级信号')
    if not roots:
        issues.append('无可解析目录')
    return Directory(roots, list(dict.fromkeys(issues)))


def paths(nodes, prefix=()):
    for node in nodes:
        path = prefix + (node.title,)
        yield path, node
        yield from paths(node.children, path)
