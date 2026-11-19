"""Directory syntax and diagnostics. A candidate tree is not adoption evidence."""
from dataclasses import dataclass, field
import re
import unicodedata


@dataclass
class Heading:
    title: str
    children: list = field(default_factory=list)
    raw_line: str = ''


@dataclass
class Directory:
    roots: list[Heading]
    issues: list[str]
    diagnostics: list[dict] = field(default_factory=list)
    status: str = 'parse'
    wrapper: str | None = None

    @property
    def depth(self):
        def depth(node):
            return 1 + max((depth(child) for child in node.children), default=0)
        return max((depth(node) for node in self.roots), default=0)


def render(nodes, level=0):
    return '\n'.join('  ' * level + node.title +
        ('\n' + render(node.children, level + 1) if node.children else '') for node in nodes)


def _line(raw, number):
    expanded = raw.replace('\u3000', '  ').expandtabs(4)
    title = expanded.strip()
    indent = len(expanded) - len(expanded.lstrip())
    # Normalize only a recognizable list marker; keep the actual title and
    # its measurements/attachment labels as supplied.
    if marker := re.match(r'^([０-９0-9]+(?:[．.][０-９0-9]+)*[、．.)）])(?=\s*[^０-９0-9])', title):
        title = unicodedata.normalize('NFKC', marker[1]) + title[marker.end():]
    # Only remove a complete bold wrapper, never embedded title punctuation.
    if title.startswith('**') and title.endswith('**') and title.count('**') == 2:
        title = title[2:-2].strip()
    patterns = [
        ('markdown', r'^(#{1,6})\s+(.+)$'),
        ('chinese', r'^([一二三四五六七八九十百]+)[、．.]\s*(.+)$'),
        ('bracket', r'^[（(](\d+|[一二三四五六七八九十百]+)[）)]\s*(.+)$'),
        ('decimal', r'^(\d+(?:\.\d+)*)(?:[.、．)]\s*|\s+)(.+)$'),
        ('letter', r'^([A-Za-z]\d*)[)、．.]\s*(.+)$'),
        ('bullet', r'^([-*+])\s+(.+)$'),
    ]
    for kind, pattern in patterns:
        match = re.match(pattern, title)
        if match:
            return {'raw': raw, 'line': number, 'indent': indent, 'title': match[2].strip(),
                    'kind': kind, 'marker': match[1]}
    return {'raw': raw, 'line': number, 'indent': indent, 'title': title, 'kind': 'plain', 'marker': ''}


def parse(text, *, allow_flat=False, target_title=None, max_depth=None, allow_empty=False):
    """Recover explicit syntax only; preserve suspect lines in a rejected candidate.

    allow_flat is an explicit task contract for a framework-only sibling list.
    target_title permits removal of one exact, known local wrapper. Neither
    option is inferred from title semantics or from the length of the answer.
    """
    roots, stack, diagnostics = [], [], []
    def problem(code, message, line=None):
        diagnostics.append({'code': code, 'message': message, 'line': line})
    raw_lines = [(n, raw) for n, raw in enumerate(text.splitlines(), 1) if raw.strip()]
    if allow_empty and (not raw_lines or text.strip() == '无'):
        return Directory([], [], status='parse')
    if not raw_lines:
        problem('empty', '无可解析目录')
        return Directory([], ['无可解析目录'], diagnostics, 'invalid')
    if text.strip() == '无':
        problem('no_content', '整答无；由任务判断是否允许空结果')
        return Directory([], [diagnostics[0]['message']], diagnostics, 'no_content')
    if text.strip() == '无法修复':
        problem('repair_failed', '模型表示无法可靠恢复结构')
        return Directory([], [diagnostics[0]['message']], diagnostics, 'invalid')
    if raw_lines[0][1].strip().startswith('```'):
        if len(raw_lines) > 2 and raw_lines[-1][1].strip() == '```':
            raw_lines = raw_lines[1:-1]
        else:
            problem('broken_fence', '目录代码围栏未闭合或包含其他正文')
    lines = [_line(raw, n) for n, raw in raw_lines]
    for item in lines:
        title = item['title']
        if (re.match(r'^(根据您|根据你|以下是|以下为|下面是|下面为|说明[：:]|注[：:]|由于|综上|我将|我已)', title)
                or title.startswith('```') or title == '无'):
            problem('non_directory', '回复含解释正文或混入无内容标记', item['line'])
        if not title:
            problem('empty_title', '标题为空', item['line'])
    wrapper = None
    if len(lines) > 1 and any(x['indent'] == lines[0]['indent'] and x['kind'] in {'chinese', 'decimal', 'markdown'} for x in lines[1:]) and all(
            x['kind'] in {'chinese', 'decimal', 'markdown', 'letter', 'bracket'} or x['indent'] > lines[0]['indent']
            for x in lines[1:]) and re.fullmatch(r'(?:(?:技术标|投标文件|响应文件)?目录)[：:]?', lines[0]['title']):
        wrapper = lines.pop(0)['raw']
    if target_title and len(lines) > 1 and lines[0]['title'] == target_title:
        # Repeated target elsewhere makes wrapper removal ambiguous.
        if any(x['title'] == target_title for x in lines[1:]):
            problem('ambiguous_wrapper', '重复目标标题，无法唯一确定章名包装', lines[0]['line'])
        else:
            wrapper = lines.pop(0)['raw']
    min_indent = min((x['indent'] for x in lines), default=0)
    for item in lines:
        item['indent'] -= min_indent
    has_indent = any(x['indent'] > 0 for x in lines)
    has_chinese = any(x['kind'] == 'chinese' for x in lines)
    has_bracket = any(x['kind'] == 'bracket' for x in lines)
    for item in lines:
        kind, indent = item['kind'], item['indent']
        level = None
        if kind == 'markdown':
            level = len(item['marker'])
        elif kind == 'chinese':
            level = 1
        elif kind == 'bracket':
            level = 2 if has_chinese else 1
        elif kind == 'decimal':
            level = item['marker'].count('.') + 1 + (1 if has_chinese else 0)
            if has_bracket and has_chinese and '.' not in item['marker'] and not indent:
                level = 3
        elif kind == 'letter':
            level = 1
        # Real indentation has precedence. On zero-indent numbered lines the
        # numbering supplies hierarchy; stack coordinates also accept later
        # indentation in common Chinese/bracket/numeric combinations.
        if indent or level is None:
            while stack and stack[-1][0] >= indent:
                stack.pop()
            parent = stack[-1][1] if stack else None
            coordinate = indent
        else:
            if level > len(stack) + 1:
                problem('level_jump', '目录编号或标题层级跳级：' + item['raw'], item['line'])
                level = len(stack) + 1
            stack = stack[:level - 1]
            parent = stack[-1][1] if stack else None
            coordinate = level - 1
        node = Heading(item['title'], raw_line=item['raw'])
        if parent and kind == 'decimal' and '.' in item['marker']:
            parent_marker = _line(parent.raw_line, 0)
            if parent_marker['kind'] == 'decimal' and not item['marker'].startswith(parent_marker['marker'] + '.'):
                problem('number_parent_conflict', '子项编号与父项编号冲突', item['line'])
        (parent.children if parent else roots).append(node)
        stack.append((coordinate, node))
    if lines and lines[0]['kind'] == 'plain' and lines[0]['indent'] == 0:
        if any(x['indent'] == 0 and x['kind'] in {'chinese', 'decimal', 'markdown'} for x in lines[1:]):
            problem('ambiguous_wrapper', '无编号首行与后续编号同级，章名包装关系不明', lines[0]['line'])
    bare_roots = [x for x in lines if x['indent'] == 0 and x['kind'] in {'plain', 'bullet'}]
    if not allow_flat and len(lines) > 1:
        if not has_indent and all(x['kind'] in {'plain', 'bullet'} for x in lines):
            problem('missing_hierarchy', '多行平排目录缺少可确认的层级信号')
        elif len(bare_roots) > 1 and not any(node.children for node in roots):
            problem('partial_structure', '局部编号不能确认其余平排行的层级')
    tree = Directory(roots, [], diagnostics, wrapper=wrapper)
    if max_depth is not None and tree.depth > max_depth:
        problem('depth_exceeded', f'目录超过{max_depth}级')
    tree.issues = list(dict.fromkeys(x['message'] for x in diagnostics))
    invalid = {'non_directory', 'empty_title', 'empty'}
    tree.status = 'invalid' if any(x['code'] in invalid for x in diagnostics) else 'repair' if diagnostics else 'parse'
    return tree


def paths(nodes, prefix=()):
    for node in nodes:
        path = prefix + (node.title,)
        yield path, node
        yield from paths(node.children, path)
