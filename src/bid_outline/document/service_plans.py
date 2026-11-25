"""Follow a bid's explicit referral to per-lot service plan requirements."""
import re
from unicodedata import normalize

from .location_rules import POSITIONS, compact


PLAN_REFERENCE = re.compile(
    r'(?:技术|实施|运维|服务)方案.{0,24}(?:根据|按照|按)'
    r'(?:各|所投)标段(?:的)?(?:采购内容|采购需求|项目需求)(?:要求)?(?:提供|编写|编制)')
DEMAND = re.compile(r'(?:采购|项目|服务)需求')
LOT = re.compile(r'^(?:标段|包件)\s*([一二三四五六七八九十百]+|\d+)(?:\s|[:：、]|$)')
ITEM_NUMBER = re.compile(r'^(?:\d+(?:\.\d+)*[.、]?|\([一二三四五六七八九十\d]+\)|[一二三四五六七八九十]+、)\s*')
PLAN_SECTION = re.compile(r'(?:技术|实施|运维|服务|技术服务)方案(?:的)?(?:编制)?要求:?')
PLAN_ITEM = re.compile(
    r'(?:[\u4e00-\u9fff]{2,22}(?:方案|预案)|管理制度(?:和|及|与)质控措施|'
    r'管理(?:和|及|与)质量保障措施)(?::|$)')
FOLLOWING_SECTION = re.compile(r'(?:商务要求|报价要求|付款要求|工作考核方式|考核评分表|履约验收)(?::|$)')


def resolve_service_plans(index, blocks, paragraph_groups):
    elements = index.ordered_elements
    references = [
        e.element_id for e in elements
        if e.kind == 'paragraph' and POSITIONS['A'].search(compact(' / '.join(e.section_path)))
        and PLAN_REFERENCE.search(compact(normalize('NFKC', e.text)))
    ]
    if not references:
        return

    def chapter_id(element):
        return next(iter(blocks.ancestry.get(element.element_id, ())), None)

    lots = {}
    for position, element in enumerate(elements):
        if element.kind != 'paragraph' or not DEMAND.search(compact(' / '.join(element.section_path))):
            continue
        label = normalize('NFKC', element.text.strip())
        heading = LOT.match(label)
        if heading and len(label) <= 100 and not re.search(r'[。；;\n]', label):
            lots.setdefault((chapter_id(element), heading[1]), []).append(position)
    starts = sorted((start, key) for key, positions in lots.items() for start in positions)
    if len({key[0] for key in lots}) > 1:
        yield {'reference_element_ids': references, 'lot_element_id': None, 'lot': '',
               'positions': [], 'issue': '存在多个带标段的采购需求章节，引用范围待核'}
        return
    for offset, (start, key) in enumerate(starts):
        lot = elements[start]
        record = {'reference_element_ids': references, 'lot_element_id': lot.element_id,
                  'lot': lot.text, 'positions': [], 'issue': None}
        if start != lots[key][0]:
            continue
        if len(lots[key]) > 1:
            record['issue'] = '同一采购需求下存在重复标段标题'
            yield record
            continue
        end = starts[offset + 1][0] if offset + 1 < len(starts) else len(elements)
        section_positions = []
        for position in range(start + 1, end):
            element = elements[position]
            if key[0] != chapter_id(element):
                break
            title = ITEM_NUMBER.sub('', normalize('NFKC', element.text.strip()), count=1)
            if element.kind == 'paragraph' and PLAN_SECTION.fullmatch(compact(title)):
                section_positions.append(position)
        if len(section_positions) != 1:
            record['issue'] = f'标段内方案编制栏目匹配到 {len(section_positions)} 处'
            yield record
            continue
        section = section_positions[0]
        stop = section + 1
        while stop < end:
            element = elements[stop]
            if element.kind != 'paragraph' or key[0] != chapter_id(element):
                break
            title = ITEM_NUMBER.sub('', normalize('NFKC', element.text.strip()), count=1)
            if not PLAN_ITEM.match(title):
                break
            group = paragraph_groups.get(element.element_id, [stop])
            group_end = min(group[-1] + 1, end) if group[0] == stop else stop + 1
            stop = next((pos for pos in range(stop + 1, group_end)
                         if FOLLOWING_SECTION.match(ITEM_NUMBER.sub(
                             '', normalize('NFKC', elements[pos].text.strip()), count=1))),
                        group_end)
        if stop > section + 1:
            record['positions'] = [start, *range(section, stop)]
        else:
            record['issue'] = '方案编制栏目缺少可确定的技术列项'
        yield record
    if not starts:
        yield {'reference_element_ids': references, 'lot_element_id': None, 'lot': '',
               'positions': [], 'issue': '采购需求中未匹配到可定位的标段标题'}
