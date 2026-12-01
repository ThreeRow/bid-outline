"""Resolve explicit references from technical scoring rules to their source requirements."""
from collections import defaultdict
import re
from unicodedata import normalize

from .location_rules import compact, section_title


ORDINAL = r'[一二三四五六七八九十百\d]+'
CHAPTER = rf'第{ORDINAL}(?:部分|[章篇])'
CHAPTER_NUMBER = re.compile(rf'第({ORDINAL})(?:部分|[章篇])')
NUMBERED_REFERENCE = re.compile(
    rf'(?P<chapter>{CHAPTER})(?:第\d+条)?第(?P<number>\d+(?:\.\d+)+)[款条项](?:中的?)?'
    r'[“"《](?P<title>[^”"》]{2,45})[”"》]')
PATH_REFERENCE = re.compile(
    rf'[“"《](?P<chapter>{CHAPTER})[、:：]?[^“”"《》\n|—-]{{0,24}}'
    r'(?:——|—{1}|--)(?P<path>[^”"》\n|]{2,100})[”"》]')
DECIMAL_HEADING = re.compile(r'^(\d+(?:\.\d+)+)[、.)]?(?=[^\d.])(.+)$')
NUMBERED_TITLE = re.compile(r'^\s*\d+\s+[\u4e00-\u9fff]')
MARKER_SCORE = re.compile(r'(?:标注|标记|标有|带|打)["“]?▲["”]?')
MARKER_CHAPTER = re.compile(rf'[“"《](?P<chapter>{CHAPTER})(?:[、:：])?(?P<title>[^”"》\n|]*)[”"》]')
POINT_CHANGE = re.compile(r'扣\s*\d+(?:\.\d+)?\s*分')
SCORING_SOURCE = re.compile(r'评标|评分|评审|定标办法')
DEMAND = re.compile(r'采购需求|招标人要求|发包人要求|技术需求|项目需求')
MARKED_REQUIREMENT = re.compile(r'(?:^|\n|<br\s*/?>|\|)\s*▲\s*[^▲\s|<]')
TEMPLATE = re.compile(r'(?:示例|示范|样例|仅供参考|格式)[:：）)]?$')


def text_key(text):
    return compact(normalize('NFKC', text)).strip()


def path_parts(path):
    return [text_key(section_title(part.strip('、'))).removesuffix('要求')
            for part in re.split(r'—+|--+', path)]


def numbered_positions(node, start, number, elements, decimals):
    positions = []
    for pos in node.positions:
        if pos < start:
            continue
        if pos > start:
            sibling = decimals.get(pos)
            if sibling and not sibling.startswith(number + '.'):
                break
            if not sibling:
                element = elements[pos]
                text = element.text.strip()
                next_title = (NUMBERED_TITLE.match(text) and not re.search(r'[。；;：:]', text)
                              and re.match(r'\d+', text)[0] != number.split('.')[0])
                if element.metadata.get('role') == 'heading' or next_title:
                    break
        positions.append(pos)
    return positions


def scoring_references(index, blocks, located):
    elements = index.ordered_elements
    chapter_of = {pos: blocks.ancestry.get(e.element_id, [None])[0] for pos, e in enumerate(elements)}
    chapters = defaultdict(list)
    for node in blocks.nodes.values():
        match = re.match(CHAPTER, text_key(node.path[0]))
        if node.parent is None and match:
            chapters[match[0]].append(node)

    targets = defaultdict(list)
    decimals = {}
    for pos, element in enumerate(elements):
        if element.kind != 'paragraph' or element.metadata.get('is_toc') or len(element.text) > 100:
            continue
        text = text_key(element.text)
        decimal = DECIMAL_HEADING.fullmatch(text)
        if decimal and not re.search(r'[。；;：:]', decimal[2]):
            decimals[pos] = decimal[1]
            targets[chapter_of[pos], decimal[1], text_key(section_title(decimal[2]))].append(pos)

    demand_nodes = [node for node in blocks.nodes.values() if node.parent is None
                    and DEMAND.search(node.path[-1]) and not TEMPLATE.search(node.path[-1])]
    sources = {e.element_id: e for block in located if block.category == 'B' for e in block.document.elements
               if (SCORING_SOURCE.search(' / '.join(e.section_path))
                   or block.document.metadata.get('source_scope') == 'titled_scoring_table')}
    for source in sources.values():
        source_text = text_key(re.sub(r'<br\s*/?>', '\n', source.text))
        for match in NUMBERED_REFERENCE.finditer(source_text):
            name = match['title']
            possible = chapters.get(match['chapter'], [])
            found = [(node, pos) for node in possible
                     for pos in targets[node.key, match['number'], text_key(section_title(name))]]
            if len(found) != 1:
                yield source.element_id, name, [], '引用的评分细则条款无法唯一定位'
                continue
            node, start = found[0]
            positions = numbered_positions(node, start, match['number'], elements, decimals)
            if len(positions) <= 1:
                yield source.element_id, name, [], '引用的评分细则条款没有可回取正文'
            else:
                yield source.element_id, name, positions, None
        for match in PATH_REFERENCE.finditer(source_text):
            parts = path_parts(match['path'])
            ordinal = CHAPTER_NUMBER.match(match['chapter'])[1]
            chapter = [node for node in demand_nodes if (number := CHAPTER_NUMBER.match(text_key(node.path[0])))
                       and number[1] == ordinal]
            parents = [node for node in blocks.nodes.values() if node.parent is not None
                       and chapter_of[node.positions[0]] in {top.key for top in chapter}
                       and path_parts(node.path[-1]) == parts[:1]]
            ranges = []
            for parent in parents:
                if len(parts) == 1:
                    ranges.append(parent.positions)
                elif len(parts) == 2:
                    for start, pos in enumerate(parent.positions):
                        text = normalize('NFKC', elements[pos].text).partition(':')[0]
                        marker = re.match(r'^\s*\([一二三四五六七八九十\d]+\)', text)
                        if marker and path_parts(text) == parts[1:]:
                            stop = next((i for i in range(start + 1, len(parent.positions))
                                         if re.match(r'^\s*[（(][一二三四五六七八九十]+[）)]',
                                                     elements[parent.positions[i]].text)), len(parent.positions))
                            ranges.append(parent.positions[start:stop])
            if len(ranges) == 1 and (len(ranges[0]) > 1 or ':' in text_key(elements[ranges[0][0]].text)):
                yield source.element_id, match['path'], ranges[0], None
            else:
                yield source.element_id, match['path'], [], '引用的评分细则路径无法唯一定位'

        marker_lines = [line for line in source_text.splitlines()
                        if MARKER_SCORE.search(line) and POINT_CHANGE.search(line)]
        if not marker_lines:
            continue
        explicit = dict.fromkeys(name for line in marker_lines for name in re.findall(CHAPTER, line))
        possible = [node for name in explicit for node in chapters.get(name, [])]
        if not possible and explicit:
            quoted = [m for line in marker_lines for m in MARKER_CHAPTER.finditer(line)
                      if DEMAND.search(m['title'])]
            possible = [node for node in demand_nodes if (number := CHAPTER_NUMBER.match(text_key(node.path[0])))
                        and any(number[1] == CHAPTER_NUMBER.match(match['chapter'])[1] for match in quoted)]
        if not explicit:
            possible = [node for node in demand_nodes if any(
                MARKER_SCORE.search(elements[pos].text) and re.search(r'扣分|计分|评分', elements[pos].text)
                for pos in node.positions if elements[pos].kind == 'paragraph')]
        if len(possible) != 1:
            if explicit or possible:
                yield source.element_id, '▲计分条款', [], '评分标记的适用章节无法唯一定位'
            continue
        found = []
        for pos in possible[0].positions:
            element = elements[pos]
            if not MARKED_REQUIREMENT.search(element.text):
                continue
            if element.kind == 'table' and pos > 0 and chapter_of[pos - 1] == chapter_of[pos]:
                caption = elements[pos - 1]
                if (caption.kind == 'paragraph' and len(caption.text) < 90
                        and re.match(r'^\s*\d+[、.．]', caption.text)
                        and not re.search(r'[。；;]', caption.text)):
                    found.append(pos - 1)
            found.append(pos)
        yield source.element_id, '▲计分条款', found, None if found else '适用章节内未发现带▲的技术条款'
