"""Eligible subjective dimensions and the terminal choice protocol."""
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re

from bid_outline.model.directory_labels import label_key, normalized
from bid_outline.model.text_directory import Heading, paths
from .directory_cleanup import role
from .stage4_evidence import score_objects, supplement


PROMPT = Path(__file__).parents[1] / 'model/prompts/text/G08.txt'
CATALOG = PROMPT.with_name('G08_dimensions.json')
APPROVAL = PROMPT.with_name('G08_approved.json')
CATALOG_DATA = json.loads(CATALOG.read_text(encoding='utf-8'))
DIMENSIONS = {
    'completeness': r'完整性|(?:方案|内容|措施|安排)(?:是否|的|较为|较)?完整|完整程度|内容全面',
    'clarity': r'清晰度|清晰性|思路清[晰楚]|条理清[晰楚]',
    'feasibility': r'可行性|方案可行|切实可行|操作可行|措施可行',
    'operability': r'可操作性|可实施性|易于实施|操作性强',
    'advancement': r'先进性|技术先进|方法先进',
    'rationality': r'合理性|科学合理|方案合理|安排合理',
    'targetedness': r'针对性|贴合.{0,10}(?:项目|实际|需求)|结合本项目实际|针对本项目(?:实际|的)',
    'reliability': r'可靠性|运行可靠|系统可靠',
    'compatibility': r'兼容性|兼容程度|兼容效果',
    'scalability': r'可扩展性|扩展性|扩展能力',
    'maintainability': r'可维护性|维护便捷性|维护便利性|便于维护',
    'stability': r'稳定性|运行稳定|系统稳定',
    'usability': r'易用性|易操作性|操作便捷性|便于使用',
}
JUDGMENT = re.compile(r'综合(?:评|比较)|评为|优[、良]|优秀|良好|较好|酌情|分档|程度|是否|评价|评定|优于.{0,18}得\d')
OBJECTIVE = re.compile(r'未(?:提供|提交|附|配备)|不(?:提供|提交)|每(?:缺|少|有)一?项|缺项|(?:达到|满足).{0,16}(?:阈值|指标)|不满足.{0,12}扣')
PACKAGE = re.compile(r'(?:第)?(?:包|标段)[一二三四五六七八九十\d]+|第[一二三四五六七八九十\d]+(?:包|标段)')


def approved():
    if not APPROVAL.is_file():
        return False
    try:
        expected = json.loads(APPROVAL.read_text(encoding='utf-8'))
        return expected == {p.name: sha256(p.read_bytes()).hexdigest() for p in (PROMPT, CATALOG)}
    except (ValueError, OSError):
        return False


def offered(record):
    # Omit subject cells/labels from grading criteria. A bare topic can be a
    # scoring object without being a separate subjective dimension.
    text = record['text']
    if '|' in text:
        parts = text.split('|')
        subjects = set(score_objects(record))
        text = '；'.join(part.strip() for i, part in enumerate(parts)
                        if i == len(parts) - 1 or part.strip() not in subjects)
    text = re.sub(r'(^|；)\s*(?:\d+(?:\.\d+)*[.、\s]+)?[^。；，：:\n]{2,35}[：:]', r'\1', text)
    clauses = [normalized(p) for p in re.split(r'[。；;！\n]', text) if p.strip()]
    if not any(JUDGMENT.search(p) and not OBJECTIVE.search(p) for p in clauses):
        return {}
    text = '；'.join(p for p in clauses if not OBJECTIVE.search(p) or JUDGMENT.search(p))
    return {code: CATALOG_DATA[code]['title'] for code, pattern in DIMENSIONS.items() if re.search(pattern, text)}


def targets(roots, records, correspondences=()):
    positions = list(paths(roots))
    aliases = defaultdict(set)
    for entry in correspondences:
        aliases[label_key(entry['b_title'])].add(tuple(entry['a_path']))
    result = {}
    for record in records:
        codes = offered(record)
        if not codes:
            continue
        objects = score_objects(record)
        matches = [(path, node) for path, node in positions if any(
            label_key(node.title) == label_key(obj) or path in aliases[label_key(obj)] for obj in objects)]
        scope = set(PACKAGE.findall(normalized('\n'.join(record['context'] + record['source']['section_path'] + [record['text']]))))
        if scope:
            in_scope = [(p, n) for p, n in matches if set(PACKAGE.findall(normalized(' / '.join(p)))) & scope]
            matches = in_scope or [(p, n) for p, n in matches if not PACKAGE.search(normalized(' / '.join(p)))]
        # Prefer a single explicit child over its summary row or group label.
        matches = [(p, n) for p, n in matches if not any(q[:len(p)] == p and len(q) > len(p) for q, _ in matches)]
        if len(matches) != 1:
            continue
        path, node = matches[0]
        if len(path) >= 4 or role(node.title) in {'form', 'nontechnical', 'technical_container', 'shell'}:
            continue
        target = result.setdefault(path, {'node': node, 'records': [], 'codes': {}})
        target['records'].append(record)
        target['codes'].update(codes)
    return result


def material(entries):
    return '\n\n'.join(f'位置 {i}：' + ' / '.join(path) + '\n评审原文：\n' + supplement(target['records']) +
                       '\n可选维度：' + '、'.join(f'{c}={name}' for c, name in target['codes'].items())
                       for i, path, target in entries)


def add_dimension(path, target, code):
    name = target['codes'][code]
    aliases = {label_key(x) for x in [name, *CATALOG_DATA[code]['aliases']]}
    subject = label_key(path[-1])
    existing = {label_key(node.title) for node in target['node'].children}
    if existing & (aliases | {subject + alias for alias in aliases} | {subject + '的' + alias for alias in aliases}):
        return None
    if any(not re.search(r'报告|证书|凭证|验收|测试', title) and re.search(DIMENSIONS[code], title)
           for title in existing):
        return None
    target['node'].children.append(Heading(name))
    return {'path': (*path, name), 'code': code, 'evidence': [r['source'] for r in target['records']]}


def add_source_dimensions(roots, records):
    """Add explicitly scored dimensions to uniquely matched G01 branches."""
    changes = []
    for path, target in targets(roots, records).items():
        for code in target['codes']:
            if change := add_dimension(path, target, code):
                changes.append(change)
    return changes


def apply_choices(text, entries):
    if text.strip() == '无':
        return [], []
    if any(line.strip() == '无' for line in text.splitlines()):
        return [], [{'reply': text, 'reason': '无须作为整条回复'}]
    permitted = {i: (path, target) for i, path, target in entries}
    changes, rejected = [], []
    for line in filter(str.strip, text.splitlines()):
        match = re.fullmatch(r'\s*(\d+)\s*[：:]\s*([a-z]+)\s*', line)
        if not match or int(match[1]) not in permitted or match[2] not in permitted[int(match[1])][1]['codes']:
            rejected.append({'reply': line, 'reason': '维度或对象不在本次允许范围'})
            continue
        path, target = permitted[int(match[1])]
        if change := add_dimension(path, target, match[2]):
            changes.append(change)
    return changes, rejected
