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


def display_label(node):
    data = node.get('title_fields')
    if not data or node.get('format_specified'):
        return node['title']
    title = data['display_title']
    if data.get('condition'):
        title += f"（{data['condition']}）"
    return title
