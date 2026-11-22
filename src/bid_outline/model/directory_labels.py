"""Directory labels supplied by a model and their recoverable annotations."""
import re
import unicodedata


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
