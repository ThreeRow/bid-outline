"""Resolve named technical annexes without changing the reader's section paths."""
import re
from dataclasses import dataclass
from unicodedata import normalize

from .location_rules import compact


ANNEX_LABEL = r'附件([\d一二三四五六七八九十]+)'
LABEL = re.compile(ANNEX_LABEL + r'[:、.]?')
REFERENCE = re.compile(
    r'(?:见|参阅)(?:本(?:招标|采购|响应)文件)?[:]?'
    rf'(?:《(?P<quoted>附件[^》\n]{{1,120}})》|(?P<plain>{ANNEX_LABEL}:[^。；;\n|]{{1,120}}))')
TECHNICAL_TITLE = re.compile(r'技术(?:规范书?|规格书?|要求|需求书?|参数表)|(?:项目|采购|服务)?需求书')
NUMBERED_HEADING = re.compile(r'^(?:第[\d一二三四五六七八九十]+[章节部分]|[\d一二三四五六七八九十]+[、.]|\([\d一二三四五六七八九十]+\))')
SENTENCE_END = re.compile(r'[。；;!?]')


@dataclass
class AnnexResolution:
    reference_ids: list[str]
    title: str
    matches: list[str]
    positions: range | None = None
    issue: str | None = None

    def record(self, elements):
        return {'reference_element_ids': self.reference_ids, 'title': self.title,
                'matched_heading_element_ids': self.matches, 'issue': self.issue,
                'first_element_id': elements[self.positions.start].element_id if self.positions else None,
                'last_element_id': elements[self.positions.stop - 1].element_id if self.positions else None}


def title_text(element):
    if element.kind != 'paragraph':
        return ''
    text = compact(normalize('NFKC', element.text.strip())).rstrip(':')
    return text if len(text) <= 120 and '\n' not in text and not SENTENCE_END.search(text) else ''


def top_outline(element):
    return any(word.get('outline_level') == 0 for word in element.source_ref.reader_ref.get('word_elements', []))


def annex_heading_matches(elements, titles, number, name):
    matches = {}
    for start, title in enumerate(titles):
        if not title:
            continue
        label = LABEL.match(title)
        if label and label[1] != number:
            continue
        # A cover can have a stand-alone label and up to three title lines.
        parts = title[label.end():] if label else title
        if not name.startswith(parts):
            continue
        if start and LABEL.fullmatch(titles[start - 1]) and not label:
            continue  # The preceding label is part of this candidate heading.
        for end in range(start, min(len(titles), start + (4 if label and not parts else 3))):
            if end > start:
                if not titles[end] or LABEL.match(titles[end]):
                    break
                parts += titles[end]
            if parts == name:
                heading = any(e.metadata.get('role') in {'heading', 'title'} or top_outline(e)
                              for e in elements[start:end + 1])
                if heading or label:
                    matches[start] = end + 1
                break
            if not name.startswith(parts):
                break
    return matches


def annex_boundary(elements, titles, blocks, start, body, number):
    first = elements[start]
    section = blocks.element_section.get(first.element_id)
    ancestry = blocks.ancestry.get(first.element_id, [])
    for position in range(body, len(elements)):
        element = elements[position]
        title = titles[position]
        heading = element.metadata.get('role') in {'heading', 'title'}
        outline = top_outline(element)
        label = LABEL.match(title)
        if label and label[1] != number and (label[0].endswith((':', '、', '.')) or heading or outline
                                              or label.end() == len(title)):
            return position, None
        if heading and title:
            next_ancestry = blocks.ancestry.get(element.element_id, [])
            if outline:
                return position, None
            if ancestry and next_ancestry and ancestry[0] != next_ancestry[0]:
                return position, None
            if first.metadata.get('role') in {'heading', 'title'} and section and section not in next_ancestry:
                return position, None
        if title and not label and outline and not heading and not NUMBERED_HEADING.match(title):
            return None, f'另有未归章的一级标题，无法确认附件边界（{element.element_id}）'
    return len(elements), None


def resolve_technical_annexes(index, blocks, positions):
    elements = index.ordered_elements
    references = {}
    for element in elements:
        if 'C' not in positions.get(tuple(element.section_path), ()):
            continue
        for match in REFERENCE.finditer(compact(normalize('NFKC', element.text))):
            title = match['quoted'] or match['plain']
            label = LABEL.match(title)
            if label and TECHNICAL_TITLE.search(title[label.end():]):
                references.setdefault((label[1], title[label.end():]), []).append(element.element_id)
    titles = [title_text(element) for element in elements] if references else []
    for (number, name), refs in references.items():
        matches = annex_heading_matches(elements, titles, number, name)
        result = AnnexResolution(list(dict.fromkeys(refs)), name, [elements[start].element_id for start in matches])
        if len(matches) != 1:
            result.issue = f'技术附件标题匹配到 {len(matches)} 处'
        else:
            start, body = next(iter(matches.items()))
            end, result.issue = annex_boundary(elements, titles, blocks, start, body, number)
            if end is not None:
                if end <= body:
                    result.issue = '技术附件标题之后无正文'
                else:
                    result.positions = range(start, end)
        yield result
