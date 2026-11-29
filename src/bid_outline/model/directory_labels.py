"""Directory labels supplied by a model and their recoverable annotations."""
import re
import unicodedata

ATTACHMENT_REFERENCE = re.compile(r'\s*[（(]\s*(?:格式\s*)?见\s*附件\s*([\d一二三四五六七八九十百]+(?:[-－—–.][\d一二三四五六七八九十百]+)*)\s*[）)]\s*$')
MATERIAL = re.compile(r'(?:营业执照|[\w/·-]{0,70}?(?:证书|检测报告|检验报告|测试报告|审计报告|授权书|授权函|社保缴纳证明|验收记录))'
                      r'(?:复印件|扫描件|原件)?')
MATERIAL_PAIR = re.compile(r'(.{2,55}?(?:证书|报告|证明|授权书)(?:复印件|扫描件|原件)?)(?:及|和|与|、)(.+)')
MATERIAL_SUFFIX = re.compile(r'\((?:原件|复印件|扫描件|加盖公章|复印件加盖公章|扫描件加盖公章|如需|如适用|如有|[^()]{0,14}(?:级|星)及以上)\)$')


def normalized(text):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', text)).casefold()


def fields(title):
    result = {'original_title': title, 'display_title': title}
    if match := re.fullmatch(r'附件\s*([0-9０-９]+(?:\s*[-－—–.]\s*[0-9０-９]+)*)\s*[：:、.]?\s*([^\d\s：:、.－—–-].*)', title):
        result['attachment_number'] = re.sub('[－—–]', '-', normalized(match[1]))
        result['display_title'] = match[2].strip()
    while match := re.fullmatch(r'(.+?)\s*[（(]([^（）()]+)[）)]', result['display_title']):
        value = match[2].strip()
        normal = normalized(value)
        if re.fullmatch(r'(?:满分|共|最高)?\d+(?:\.\d+)?分', normal):
            key = 'score'
        elif re.fullmatch(r'如有(?:要求)?|若有|适用时|如适用|若适用', value):
            key = 'condition'
        elif re.fullmatch(r'(?:[^，、；。]{1,18}类、){1,8}[^，、；。]{1,18}类(?:等|…+|\.{3})?|(?:下设|包含|包括)[^。；]{2,65}', value):
            key = 'coverage_note'
        else:
            break
        if key in result:
            break
        result[key] = value
        result['display_title'] = match[1].rstrip()
    return result


def label_key(title):
    return normalized(fields(title)['display_title']).strip('《》〈〉“”')


def semantic_key(title):
    data = fields(title)
    return (label_key(title), data.get('attachment_number'), data.get('condition'), data.get('coverage_note'))


def without_attachment_reference(title):
    return ATTACHMENT_REFERENCE.sub('', title)


def material_name(key):
    """Recognize a supplied certification, report or other document by its normalized title."""
    key = MATERIAL_SUFFIX.sub('', key)
    if pair := MATERIAL_PAIR.fullmatch(key):
        return bool(MATERIAL.fullmatch(pair[1]) and MATERIAL.fullmatch(pair[2]))
    return bool(MATERIAL.fullmatch(key))


# Presentation only. Keep these notes out of matching/merging keys.
_NOTE = re.compile(r'^(?:例如|如[:：]|例如[:：]|下设|包含|包括|编写要点[:：]?|说明[:：])')
_ESSENTIAL = re.compile(r'不含|不接受|不得|至少|不低于|不超过|以上|以下|以内|须|必须|仅|限于|例外|适用|如有|如需|'
                        r'附件|格式|型号|品目|标段|★|报告|证书|证明|盖章|签字|承诺|授权|CMA|CNAS|'
                        r'禁止|除外|不少于|不少|兼用|[≥≤<>%％]|\b(?:GB|MB|GHz|MHz|kW|W)\b|\d\s*(?:天|小时|年|个月|台|套|项|分|人|次)', re.I)


def title_notes(title):
    """Split independently readable examples or coverage notes; keep other groups literal."""
    stack, groups = [], []
    for index, char in enumerate(title):
        if char in '(（':
            stack.append((index, ')' if char == '(' else '）'))
        elif char in ')）':
            if not stack or stack[-1][1] != char:
                return {}
            start, _ = stack.pop()
            if not stack:
                groups.append((start, index + 1))
    if stack:
        return {}
    notes, fragments, cursor = [], [], 0
    for start, end in groups:
        value = title[start + 1:end - 1].strip()
        parts = re.split(r'[、，,/／]', value)
        listed = len(parts) > 1 and all(0 < len(part.strip()) <= 22 for part in parts)
        tail = title[end:].lstrip()
        if (not value or not title[:start].strip() or _ESSENTIAL.search(value) or
                (tail and not tail.startswith(('(', '（', '及', '与', '和'))) or
                re.search(r'[。；;（）()]|[A-Za-z]{2,}[-_ ]?\d|\d[+./-]\d|^\d|(?:[A-Z]\d|\d[A-Z])|(?:市|县|区|省|镇)级|楼层', value) or
                not (_NOTE.match(value) or (listed and re.search(r'[\u4e00-\u9fff]', value)))):
            continue
        fragments.append(title[cursor:start].rstrip())
        notes.append({'text': value, 'span': [start, end]})
        cursor = end
    if not notes:
        return {}
    fragments.append(title[cursor:])
    visible = ''.join(fragments).strip()
    if not visible:
        return {}
    return {'title_notes': notes, 'display_title': visible}


def display_label(node):
    if 'ab_title' in node:
        return node['ab_title']['display_title']
    if node.get('format_specified'):
        return node['title']
    if 'display_title' in node:
        raw = node['display_title']
        data = fields(raw)
    else:
        data = node.get('title_fields')
    if not data:
        return node['title']
    title = data['display_title']
    if data.get('condition'):
        title += f"（{data['condition']}）"
    return title
