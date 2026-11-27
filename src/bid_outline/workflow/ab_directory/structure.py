"""Read the route's explicit directory formats and check observable draft structure."""
from collections import defaultdict
from dataclasses import dataclass
import re
import unicodedata

from bid_outline.model.text_directory import Directory, Heading, render


ATX = re.compile(r'(#{1,6})[ ]+(\S.*)')
INDENT = re.compile(r'( {0,10})(\S.*)')
ORDINAL = re.compile(r'(\d+(?:[.．]\d+)*)(?:[、.)）]\s*|\s+)(\S.*)')
CHAPTER = re.compile(r'第([一二三四五六七八九十百\d]+)(?:部分|[章节篇部])\s*(\S.*)')
CHINESE = re.compile(r'([一二三四五六七八九十百]+)[、．.]\s*(\S.*)')
LETTER = re.compile(r'[A-Za-z]\d+(?:[、．.]|\s)\s*(\S.*)')
BULLET = re.compile(r'[-*+]\s+')
BARE_ROOT = re.compile(r'附件\s*\d+\s*[:：]\s*\S')
DIRECTORY = re.compile(r'(?:完整)?(?:技术标|技术部分|投标文件|响应文件)?目录(?:草案|初稿)?[：:]?')
PROSE = re.compile(r'^(?:编排说明|编排理由|编排策略|材料理解|待核事项|目录说明|'
                   r'说明[：:]|注[：:]|备注[：:]|以下是|以下为|下面是|根据您|综上)')
PARENTHETICAL = re.compile(r'[（(].*[）)][。．.]?')


def _valid_title(title):
    return (bool(title) and not PROSE.match(title) and not PARENTHETICAL.fullmatch(title)
            and not DIRECTORY.fullmatch(title) and not title.startswith(('|', '```')))


def parse_reply(text, style, *, mixed_roots=False):
    """Use the requested format as the source of levels, even with title numbers."""
    if text.strip() in {'无', '无法确定层级'}:
        return Directory([], [], [{'code': 'reply_marker', 'value': text.strip()}], 'no_content')
    rows = [(line, raw.rstrip()) for line, raw in enumerate(text.splitlines(), 1) if raw.strip()]
    wrapper = None
    if len(rows) > 2 and rows[0][1].strip() in {'```', '```markdown', '```text', '```md'} and rows[-1][1].strip() == '```':
        wrapper = rows[0][1]
        rows = rows[1:-1]
    explicit_levels = [len(match[1]) for _, raw in rows if (match := ATX.fullmatch(raw))]
    mixed_roots = mixed_roots and bool(explicit_levels) and min(explicit_levels) == 2
    roots, stack, diagnostics, repairs = [], [], [], []
    for line, raw in rows:
        level, title = 0, raw.strip()
        if style == 'indent' and (match := INDENT.fullmatch(raw)):
            prefix, title = match.groups()
            if len(prefix) % 2 == 0 and not title.startswith(('#', '\t')) and not BULLET.match(title):
                level = len(prefix) // 2 + 1
        elif style == 'markdown' and (match := ATX.fullmatch(raw)):
            level, title = len(match[1]), match[2]
        elif (style == 'markdown' and mixed_roots and title == raw and
              (CHAPTER.fullmatch(title) or CHINESE.fullmatch(title) or BARE_ROOT.match(title))):
            level = 1
            repairs.append({'code': 'recognized_unmarked_root', 'line': line, 'title': title})
        if not level or not _valid_title(title):
            diagnostics.append({'code': 'invalid_directory_line', 'line': line})
        elif level > len(stack) + 1:
            diagnostics.append({'code': 'level_jump', 'line': line, 'level': level})
        else:
            stack = stack[:level - 1]
            node = Heading(title, raw_line=raw)
            (stack[-1].children if stack else roots).append(node)
            stack.append(node)
    if not roots:
        diagnostics.append({'code': 'empty_directory'})
    return Directory(roots, [], [*diagnostics, *repairs], 'invalid' if diagnostics else 'parse', wrapper)


def _unwrap(title):
    for marker in ('**', '__', '*', '_'):
        if len(title) > 2 * len(marker) and title.startswith(marker) and title.endswith(marker):
            return title[len(marker):-len(marker)].strip()
    return title


def _number(text):
    if text.isdigit():
        return int(text)
    digits = {char: n for n, char in enumerate('一二三四五六七八九', 1)}
    if '十' in text and text.count('十') == 1:
        left, right = text.split('十')
        if left in {'', *digits} and right in {'', *digits}:
            return 10 * digits.get(left, 1) + digits.get(right, 0)
    return digits.get(text)


def _title_parts(text):
    title = unicodedata.normalize('NFKC', _unwrap(text))
    if match := ORDINAL.fullmatch(title):
        return tuple(map(int, match[1].split('.'))), _unwrap(match[2])
    if match := CHINESE.fullmatch(title) or CHAPTER.fullmatch(title):
        number = _number(match[1])
        return (number,) if number is not None else (), _unwrap(match[2])
    if match := LETTER.fullmatch(title):
        return (), _unwrap(match[1])
    return (), title


@dataclass(frozen=True)
class DraftLine:
    line: int
    key: str
    number: tuple
    level: int
    indent: int
    marked: bool


def observe_draft(text):
    """Locate directory evidence in the original reply without using it as a tree."""
    lines = text.splitlines()
    start = next((i + 1 for i, line in enumerate(lines)
                  if DIRECTORY.fullmatch(_unwrap(line.strip().lstrip('# ').strip()))), 0)
    rows, prose = [], False
    for i, raw in enumerate(lines[start:], start + 1):
        raw = raw.replace('\u3000', '  ').expandtabs(4)
        title = raw.strip()
        if not title or title.startswith('```'):
            continue
        if title in {'---', '***', '___'}:
            if start and rows:
                break
            continue
        markdown = ATX.fullmatch(title)
        if markdown:
            title = markdown[2]
        bullet = BULLET.match(title)
        if bullet:
            title = title[bullet.end():]
        literal = _unwrap(title)
        if start and markdown and rows and PROSE.match(literal):
            break
        number, key = _title_parts(literal)
        marked = bool(markdown or bullet or number or LETTER.fullmatch(literal)
                      or BARE_ROOT.match(literal) or title != literal)
        if (not _valid_title(literal) or not _valid_title(key) or
                (not markdown and key.endswith(('。', '！', '？', '；', '：', ':')))):
            prose = True
            continue
        rows.append(DraftLine(i, key, number, len(markdown[1]) if markdown else 0,
                              len(raw) - len(raw.lstrip()), marked))
    has_directory = bool(rows) and (bool(start) or any(row.marked for row in rows) or not prose)
    return rows, bool(start) or not prose, has_directory


def check_fidelity(observation, tree):
    """A missing comparison signal is distinct from a confirmed format change."""
    rows, bounded, _ = observation
    positions = defaultdict(list)

    def visit(nodes, parent=()):
        for i, node in enumerate(nodes, 1):
            position = (*parent, i)
            positions[_title_parts(node.title)[1]].append(position)
            visit(node.children, position)

    visit(tree.roots)
    raw_locations = defaultdict(list)
    for row in rows:
        raw_locations[row.key].append(row)
    matches, diagnostics = {}, []
    for title, locations in positions.items():
        candidates = raw_locations[title]
        if len(candidates) == len(locations):
            matches.update((row.line, loc) for row, loc in zip(candidates, locations))
        elif not candidates:
            diagnostics.append({'code': 'draft_heading_added', 'title': title})
        elif bounded and all(row.marked for row in candidates):
            diagnostics.append({'code': 'draft_occurrences_changed', 'title': title})
    anchored = [row for row in rows if row.line in matches]
    span = (anchored[0].line, anchored[-1].line) if anchored else (0, 0)
    plain_outline = bounded and bool(rows) and not any(row.marked for row in rows)
    for row in rows:
        clearly_a_title = plain_outline or row.marked and (bounded or span[0] < row.line < span[1])
        if row.key not in positions and clearly_a_title:
            diagnostics.append({'code': 'draft_heading_omitted', 'line': row.line, 'title': row.key})
    order = [matches[row.line] for row in anchored]
    if order != sorted(order):
        diagnostics.append({'code': 'draft_order_changed'})
    indent_stack, markdown_stack, numbered = [], [], {}
    edges = 0
    for row in anchored:
        while indent_stack and indent_stack[-1].indent >= row.indent:
            indent_stack.pop()
        parents = {indent_stack[-1].line} if indent_stack else set()
        if row.level:
            while markdown_stack and markdown_stack[-1].level >= row.level:
                markdown_stack.pop()
            if markdown_stack and markdown_stack[-1].level + 1 == row.level:
                parents.add(markdown_stack[-1].line)
            markdown_stack.append(row)
        elif not row.indent:
            markdown_stack.clear()
        if len(row.number) == 1:
            numbered.clear()
        elif len(row.number) > 1 and row.number[:-1] in numbered:
            parents.add(numbered[row.number[:-1]])
        if row.number:
            numbered[row.number] = row.line
        indent_stack.append(row)
        if len(parents) == 1:
            edges += 1
            if matches[parents.pop()] != matches[row.line][:-1]:
                diagnostics.append({'code': 'draft_parent_changed', 'line': row.line, 'title': row.key})
        elif len(parents) > 1:
            diagnostics.append({'code': 'draft_parent_ambiguous', 'line': row.line, 'title': row.key})
        elif row.level == 1 and len(matches[row.line]) > 1:
            diagnostics.append({'code': 'draft_parent_changed', 'line': row.line, 'title': row.key})
    return {'matched_titles': len(anchored), 'confirmed_edges': edges, 'diagnostics': diagnostics,
            'fidelity': 'changed_or_ambiguous' if diagnostics else 'checked' if anchored else 'unconfirmed'}


def candidate_details(tree):
    return {'status': tree.status, 'depth': tree.depth, 'diagnostics': tree.diagnostics,
            'candidate_text': render(tree.roots), 'wrapper': tree.wrapper}
