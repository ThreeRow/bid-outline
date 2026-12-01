"""Compare a revision candidate with the explicit evidence in its draft."""
from collections import defaultdict
import re
import unicodedata

from .structure import ATX, BULLET, ORDINAL, PROSE, _unwrap
from .titles import CONTROL, strip_display_sequence


FINAL = re.compile(r'(?:(?:以下|下面)(?:是|为))?(?:修订|修改|调整|校正|修正)后(?:的)?'
                   r'(?:完整)?[^「」【】。；：:]{0,16}目录(?:结构|草稿|草案|如下)?(?:如下)?')
DIRECTORY = re.compile(r'(?:本次要修订的|完整)?(?:投标文件|响应文件|技术标|技术方案|技术部分)*'
                       r'目录(?:结构|草稿|草案|初稿)?')
EMPHASIS = r'(?:\*{1,2}|_{1,2})?'
NOTE = re.compile(rf'^{EMPHASIS}(编写依据|待核(?:事项)?|待确认){EMPHASIS}\s*[:：]{EMPHASIS}\s*(.*)$')
OUTSIDE = re.compile(r'^(?:修订说明|调整说明|主要调整说明|编写依据及说明|结论|说明|注|备注)\s*[:：]?$')
COMMENT = re.compile(r'^[（(]?\s*(?:注(?:释)?|备注|说明|自我修正|内容建议)\s*[:：]')
NOTE_SUBJECT = re.compile(r'^(.*?)(?:[（(]\s*\d+(?:\.\d+)?\s*分\s*[）)])?\s*[:：]')
LIST_ITEM = re.compile(r'^(?:[-*+]\s+|\d+[.、)）]\s+)')
FENCE = re.compile(r'```(?:markdown|md|text)?', re.I)


def layout_key(text):
    return ' '.join(unicodedata.normalize('NFKC', text).split())


def title_key(text):
    return layout_key(_unwrap(strip_display_sequence(_unwrap(text))))


def displayed_line(raw):
    content = raw.strip()
    heading = ATX.fullmatch(content)
    if heading:
        content = heading[2]
    if bullet := BULLET.match(content):
        content = content[bullet.end():]
    return len(raw) - len(raw.lstrip()), heading, _unwrap(content)


def marker(text):
    return text.replace('**', '').replace('__', '').strip().strip('【】').rstrip('：:').strip()


def directory_span(lines):
    final, generic = [], []
    fenced = False
    for offset, raw in enumerate(lines):
        if FENCE.fullmatch(raw.strip()):
            fenced = not fenced
        elif not fenced:
            text = marker(displayed_line(raw)[2])
            if FINAL.fullmatch(text):
                final.append(offset)
            elif DIRECTORY.fullmatch(text):
                generic.append(offset)
    complete = [offset for offset in final if '完整' in lines[offset]]
    starts = complete or final or generic
    start = starts[-1] + 1 if starts else 0
    while start < len(lines) and not lines[start]:
        start += 1
    fenced = start < len(lines) and FENCE.fullmatch(lines[start].strip())
    if fenced:
        start += 1
    end = len(lines)
    for offset in range(start, end):
        raw = lines[offset]
        if ((fenced and FENCE.fullmatch(raw.strip())) or
                (starts and (raw.strip() in {'---', '***', '___'} or OUTSIDE.fullmatch(
                    marker(displayed_line(raw)[2]))))):
            end = offset
            break
    bounded = len(starts) == 1 or bool(fenced and start <= end < len(lines) and not starts)
    return start, end, bounded, bool(starts)


def note_owner(rows, notes, indent, content):
    previous = rows[-1] if rows else None
    owner = next((row for row in reversed(rows) if row['indent'] <= indent), None)
    if previous and previous['level'] and indent == 0:
        return previous
    if owner is None or owner is not previous or owner['indent'] != indent:
        return owner

    # At the last child's level, an explicitly named parent can own a wrap-up note.
    ancestor = next((row for row in reversed(rows[:-1]) if row['indent'] < indent), None)
    if ancestor:
        if subject := NOTE_SUBJECT.match(content):
            if title_key(subject[1]) == ancestor['key']:
                return ancestor
        if notes and notes[-1]['heading'] == previous['line']:
            prior = notes[-1]
            if prior['owner'] is not previous or prior['indent'] > indent:
                return None
    return owner


def read_draft(text):
    """Collect headings and labelled notes, retaining their original line numbers."""
    lines = [CONTROL.sub('', raw.replace('\u3000', '  ').expandtabs(4).rstrip()) for raw in text.splitlines()]
    start, end, bounded, marked_start = directory_span(lines)
    rows, notes, continuation = [], [], None
    prose = False
    for offset in range(start, end):
        raw = lines[offset]
        if not raw:
            if continuation and continuation['parts']:
                continuation = None
            continue
        indent, heading, title = displayed_line(raw)
        line = offset + 1
        if match := NOTE.fullmatch(title):
            kind, content = match.groups()
            parts = [content] if content else []
            continuation = {'line': line, 'indent': indent, 'owner': note_owner(rows, notes, indent, content),
                            'heading': rows[-1]['line'] if rows else None,
                            'parts': parts, 'list': not content or content.endswith(('：', ':')), 'kind': kind}
            notes.append(continuation)
        elif (continuation and not heading and indent >= continuation['indent'] and (
                LIST_ITEM.match(raw.lstrip()) and continuation['list']
                or indent > continuation['indent'] and title.endswith(('。', '；', ';', '！', '？')))):
            continuation['parts'].append(raw.strip())
        else:
            continuation = None
            if DIRECTORY.fullmatch(marker(title)) or OUTSIDE.fullmatch(marker(title)):
                continue
            if (FENCE.fullmatch(raw.strip()) or PROSE.match(title) or COMMENT.match(title) or
                    len(title) > 100 and not heading or
                    raw.strip().startswith(('>', '|', '(', '（')) or
                    not heading and title.endswith(('。', '！', '？', '；', '：', ':'))):
                prose = True
                continue
            number = ORDINAL.fullmatch(layout_key(title)) if title != strip_display_sequence(title) else None
            rows.append({'line': line, 'title': title, 'key': title_key(title),
                         'indent': indent, 'level': len(heading[1]) if heading else 0,
                         'number': tuple(number[1].split('.')) if number else ()})
    return rows, notes, bool(rows) and (bounded or not marked_start and not prose)


def plain_note_line(line):
    return _unwrap(LIST_ITEM.sub('', line.strip(), count=1))


def note_key(text):
    """Ignore wrapping and list markup while keeping the content and business symbols."""
    plain = ''.join(plain_note_line(line) for line in text.splitlines())
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', plain.replace('**', '').replace('__', '')))


def includes_parts(pieces, texts):
    content = ''.join(note_key(text) for text in texts)
    offset = 0
    for piece in pieces:
        key = note_key(piece)
        if not key or key.endswith(':'):
            continue
        pattern = (r'(?<!\d)' if key[0].isdigit() else '') + re.escape(key)
        if key[-1].isdigit():
            pattern += r'(?!\d)'
        match = re.compile(pattern).search(content, offset)
        if match is None:
            return False
        offset = match.end()
    return bool(offset)


def draft_evidence(draft, tree, basis):
    """Return blocking mismatches, pending observations and the usable candidate notes."""
    rows, notes, bounded = read_draft(draft)
    pending = [] if bounded else [{'code': 'draft_boundary_unconfirmed'}]
    diagnostics, matches = [], {}
    observed, positions = defaultdict(list), defaultdict(list)
    for row in rows:
        observed[row['key']].append(row)

    def visit(nodes, prefix=()):
        for index, node in enumerate(nodes, 1):
            position = (*prefix, index)
            positions[title_key(node.title)].append(position)
            visit(node.children, position)

    visit(tree.roots)
    for key, occurrences in observed.items():
        locations = positions.get(key, ())
        if len(locations) == len(occurrences) and (bounded or len(locations) == 1):
            matches.update((row['line'], position) for row, position in zip(occurrences, locations))
        elif bounded and not locations:
            diagnostics.append({'code': 'draft_heading_omitted', 'line': occurrences[0]['line'],
                                'title': occurrences[0]['title']})
        else:
            pending.append({'code': 'draft_heading_match_unconfirmed', 'line': occurrences[0]['line'],
                            'title': occurrences[0]['title']})
    for key in positions:
        if key not in observed:
            (diagnostics if bounded else pending).append({'code': 'draft_heading_added', 'title': key})

    if bounded:
        check_relations(rows, matches, diagnostics, pending)

    verified, unassigned = defaultdict(list), []
    for note in notes:
        if note['kind'] != '编写依据' or not note['parts']:
            continue
        owner = note['owner']
        position = matches.get(owner['line']) if owner else None
        if position and includes_parts(note['parts'], basis.get(position, ())):
            verified[position].append(note['parts'])
        elif bounded and position:
            diagnostics.append({'code': 'draft_writing_basis_changed', 'line': note['line'],
                                'title': owner['title']})
        else:
            pending.append({'code': 'draft_writing_basis_owner_unconfirmed', 'line': note['line']})
            unassigned.append(note['parts'])
    usable = {}
    for path, texts in basis.items():
        uncertain_parts = [piece for pieces in unassigned if includes_parts(pieces, texts) for piece in pieces]
        if not uncertain_parts:
            usable[path] = texts
            continue
        proven = [piece for pieces in verified[path] for piece in pieces]
        kept = []
        for text in texts:
            if not any(includes_parts([piece], [text]) for piece in uncertain_parts):
                kept.append(text)
            else:
                kept.extend(plain_note_line(piece) for piece in proven if includes_parts([piece], [text]))
        usable[path] = list(dict.fromkeys(kept))
    return diagnostics, pending, {position: texts for position, texts in usable.items() if texts}


def check_relations(rows, matches, diagnostics, pending):
    indent_stack, markdown_stack = [], []
    numbering = {}
    minimum_level = min((row['level'] for row in rows if row['level']), default=0)
    uniform_markdown = bool(minimum_level) and all(row['level'] for row in rows)
    sibling_positions = defaultdict(list)
    for row in rows:
        line, number = row['line'], row['number']
        while indent_stack and indent_stack[-1]['indent'] >= row['indent']:
            indent_stack.pop()
        while markdown_stack and markdown_stack[-1]['level'] >= row['level']:
            markdown_stack.pop()
        parents = {stack[-1]['line'] for stack in (indent_stack, markdown_stack) if stack}
        if not row['level'] and len(number) > 1 and number[:-1] in numbering:
            parents.add(numbering[number[:-1]])
        if len(number) == 1:
            numbering.clear()
        if number:
            numbering[number] = line
        if row['level']:
            markdown_stack.append(row)
        indent_stack.append(row)
        position = matches.get(line)
        if not position:
            continue
        if len(parents) > 1 or any(parent not in matches for parent in parents):
            pending.append({'code': 'draft_parent_unconfirmed', 'line': line, 'title': row['title']})
            continue
        explicit_root = uniform_markdown and row['level'] == minimum_level
        expected_parent = matches[next(iter(parents))] if parents else ()
        if (parents or explicit_root) and position[:-1] != expected_parent:
            diagnostics.append({'code': 'draft_parent_changed', 'line': line, 'title': row['title']})
        elif not parents and not explicit_root and position[:-1]:
            pending.append({'code': 'draft_parent_unconfirmed', 'line': line, 'title': row['title']})
        sibling_positions[(tuple(parents), position[:-1])].append(position)
    for positions in sibling_positions.values():
        if positions != sorted(positions):
            diagnostics.append({'code': 'draft_order_changed'})
