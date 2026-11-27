"""Eligible subjective dimensions and the terminal choice protocol."""
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re

from pydantic import Field, ValidationError, model_validator

from bid_outline.domain import Record
from bid_outline.model.directory_labels import label_key, normalized
from bid_outline.model.text_directory import Heading, paths
from .directory_cleanup import NUMBERED, material_only, role
from .stage4_evidence import score_objects, supplement


PROMPT = Path(__file__).parents[1] / 'model/prompts/text/G08.txt'
CATALOG = PROMPT.with_name('G08_dimensions.json')
APPROVAL = PROMPT.with_name('G08_approved.json')
DIMENSION_CODE = r'[a-z][a-z0-9_]*'
JUDGMENT = re.compile(r'综合(?:评|比较)|进行(?:评审|评价)|评审依据|评为|[优良中差]评审标准|'
                      r'优[、良]|优秀|良好|较好|酌情|分档|程度|是否|评价|评定|优于.{0,18}得\d')
SCORED = re.compile(r'(?:得|计)\d+(?:[.-]\d+)?分|,\d+(?:\.\d+)?分(?:$|,)|'
                    r'[一二三四五六七八九十]档(?:\(|:)')
OBJECTIVE = re.compile(r'未(?:提供|提交|附|配备)|不(?:提供|提交)|(?:须|应|需|必须)(?:提供|提交|符合|遵循|达到|满足)|'
                       r'每(?:缺|少|有)一?项|缺项|(?:达到|满足).{0,16}(?:阈值|指标)|不满足.{0,12}扣|'
                       r'符合(?!性).{0,25}(?:标准|规范|规定)|(?:准确率|响应(?:时间|时长|期限))[^,、]{0,10}\d|'
                       r'(?:不少于|不低于|不超过|至少|至多|[≥≤<>])\d|否则[不扣]|达标')
PACKAGE = re.compile(r'(?:第)?(?:包|标段)[一二三四五六七八九十\d]+|第[一二三四五六七八九十\d]+(?:包|标段)')
INTRO = re.compile(r'(?:需|须|应)(?:根据|满足|覆盖|涵盖|包括)|包括但不限于|(?:具体|内容)如下|'
                   r'^为(?:了)?(?:保障|保证|确保|提高|提升)')
GRADE_PREFIX = re.compile(r'^(?:\d+[.、])?(?:[优良中差]评审标准|评审依据|优秀|良好|一般|较差|差)[:.。]?')
PROOF_TITLE = re.compile(r'报告|证书|凭证|证明|复印件|验收|测试')


class TitleRule(Record):
    pattern: re.Pattern[str]
    title: str = Field(min_length=1)


class DimensionRule(Record):
    title: str = Field(min_length=1)
    pattern: re.Pattern[str]
    aliases: list[str] = Field(default_factory=list)
    subjects: list[str] = Field(default_factory=list)
    requires_subject: bool = False
    subject_context_pattern: re.Pattern[str] | None = None
    subject_lookahead: int = Field(default=0, ge=0)
    previous_subject_when: re.Pattern[str] | None = None
    exclude_pattern: re.Pattern[str] | None = None
    subject_suffix: str | None = None
    subject_titles: dict[str, str] = Field(default_factory=dict)
    subject_chapter_patterns: dict[str, re.Pattern[str]] = Field(default_factory=dict)
    compact_title: TitleRule | None = None
    combined_title: TitleRule | None = None


class DimensionCatalog(Record):
    subjects: dict[str, re.Pattern[str]] = Field(default_factory=dict)
    dimensions: dict[str, DimensionRule]

    @model_validator(mode='after')
    def check_rules(self):
        for code, rule in self.dimensions.items():
            if not re.fullmatch(DIMENSION_CODE, code):
                raise ValueError(f'无效的维度代码 {code!r}，须以小写字母开头，其余可用小写字母、数字和下划线')
            if rule.pattern.search('') is not None:
                raise ValueError(f'维度 {code} 的 pattern 不能匹配空字符串')
            if missing := set(rule.subjects) - self.subjects.keys():
                raise ValueError(f'维度 {code} 引用了未定义的评审对象 {sorted(missing)}')
            if unused := (rule.subject_titles.keys() | rule.subject_chapter_patterns.keys()) - set(rule.subjects):
                raise ValueError(f'维度 {code} 的对象标题或去重规则引用了未启用的评审对象 {sorted(unused)}')
            if rule.requires_subject and not rule.subjects:
                raise ValueError(f'维度 {code} 要求定位评审对象，须配置 subjects')
        return self


def load_catalog(path):
    try:
        return DimensionCatalog.model_validate_json(path.read_bytes())
    except ValidationError as exc:
        raise ValueError(f'主观维度配置 {path} 有误\n{exc}') from exc


RULES = load_catalog(CATALOG)


def approved():
    if not APPROVAL.is_file():
        return False
    try:
        expected = json.loads(APPROVAL.read_text(encoding='utf-8'))
        return expected == {p.name: sha256(p.read_bytes()).hexdigest() for p in (PROMPT, CATALOG)}
    except (ValueError, OSError):
        return False


def score_row(record):
    """Read the rating cell and recover short object labels from wrapped cells."""
    if continuation := record.get('_score_continuation'):
        record = {**record, 'text': continuation['text']}
    parts = [part.strip() for part in record['text'].split('|') if part.strip()]
    objects = score_objects(record)
    cell_labels, criteria = [], []
    for part in parts:
        key = label_key(normalized(part))
        if not key or re.fullmatch(r'[\d.()分%一二三四五六七八九十]+', key):
            continue
        if (len(parts) > 1 and len(key) <= 48 and not re.search(r'[。；，,:：]|评分标准|评审依据', key)
                and not JUDGMENT.search(key) and not SCORED.search(key)):
            cell_labels.append(key)
            continue
        first, _, rest = part.partition('\n')
        if rest and re.fullmatch(r'[^，。；:：]{2,35}(?:方案|计划|分析)', first.strip()):
            cell_labels.append(first.strip())
            part = rest
        for obj in objects:
            part = re.sub(r'^(?:\d+(?:\.\d+)*[.、\s]+)?' + re.escape(obj) + r'\s*[:：]', '', part)
        criteria.append(part)
    return record, list(dict.fromkeys([*cell_labels, *objects])), '\n'.join(criteria)


def named_subject(text, rule):
    hits = [(match.end(), subject) for subject in rule.subjects
            for match in RULES.subjects[subject].finditer(text)]
    return max(hits)[1] if hits else ''


def ratings(text, objects):
    text = re.sub(r'([0-9]+)\.(?=优秀|良好|一般|较差)', r'\1、', text)
    clauses = [normalized(p) for p in re.split(r'[。；;！\n]', text) if p.strip()]
    if not any(JUDGMENT.search(p) or SCORED.search(p) for p in clauses):
        return {}
    found = defaultdict(dict)
    object_text = ' / '.join(objects)
    object_subjects = {code for code, rule in RULES.dimensions.items()
                       if rule.requires_subject and named_subject(object_text, rule)}
    for clause in clauses:
        clause = GRADE_PREFIX.sub('', clause)
        # Keep the evaluated axes separate from the list of required inputs.
        clause = re.sub(r'\((?:含|包括|包含|至少包括)[^()]*\)', '', clause)
        previous = ''
        for segment in re.split(r',|(?=(?:并|且|另)(?:须|需|应|提供|提交))', clause):
            if INTRO.search(segment) or OBJECTIVE.search(segment) or len(segment) < 3:
                continue
            for code, rule in RULES.dimensions.items():
                if rule.exclude_pattern and rule.exclude_pattern.search(segment):
                    continue
                for match in rule.pattern.finditer(segment):
                    nearby = segment[max(0, match.start() - 34):match.end()]
                    subject = named_subject(nearby, rule)
                    if not subject and rule.subject_lookahead:
                        subject = named_subject(segment[match.start():match.end() + rule.subject_lookahead], rule)
                    if not subject and rule.previous_subject_when and rule.previous_subject_when.match(segment):
                        subject = named_subject(previous, rule)
                    if rule.requires_subject and not (subject or code in object_subjects or
                            (rule.subject_context_pattern and rule.subject_context_pattern.search(nearby))):
                        continue
                    combined = bool(rule.combined_title and rule.combined_title.pattern.search(match[0]))
                    found[code][subject] = found[code].get(subject, True) and combined
            previous = segment
    return found


def offered(record):
    _, objects, text = score_row(record)
    return {code: RULES.dimensions[code].title for code in ratings(text, objects)}


def object_key(text):
    key = NUMBERED.sub('', normalized(text))
    key = label_key(re.sub(r'\((?:满分)?\d+(?:\.\d+)?分\)$', '', key))
    key = re.sub(r'^(?:针对)?(?:本项目|对本项目服务项目的)(?:的)?', '', key)
    return re.sub(r'方案分?$', '', key)


def scored_branch(positions, objects, aliases, scope):
    keys = set(map(label_key, objects))
    matches = [(p, n) for p, n in positions if label_key(n.title) in keys or
               any(p in aliases[key] for key in keys)]
    if not matches:
        keys = {object_key(obj) for obj in objects if len(object_key(obj)) >= 4}
        matches = [(p, n) for p, n in positions if object_key(n.title) in keys]
    if not matches:
        keys = {object_key(obj) for obj in objects if label_key(obj).endswith('方案分') or
                re.search(r'方案分\((?:满分)?\d+分\)$', normalized(obj))}
        matches = [(p, n) for p, n in positions if object_key(n.title) in keys]
    if scope:
        in_scope = [(p, n) for p, n in matches if set(PACKAGE.findall(normalized(' / '.join(p)))) & scope]
        matches = in_scope or [(p, n) for p, n in matches if not PACKAGE.search(normalized(' / '.join(p)))]
    matches = [(p, n) for p, n in matches if eligible(n.title)]
    # Prefer a single explicit child over its summary row or group label.
    matches = [(p, n) for p, n in matches if not any(q[:len(p)] == p and len(q) > len(p) for q, _ in matches)]
    return matches[0] if len(matches) == 1 else (None, None)


def eligible(title):
    return role(title) not in {'form', 'nontechnical', 'technical_container', 'shell'} and not material_only(title)


def dimension_branch(path, node, subject, positions):
    if not subject:
        return path, node
    children = []
    for child_path, child in positions:
        if len(child_path) <= len(path) or child_path[:len(path)] != path or not eligible(child.title):
            continue
        title = label_key(child.title)
        if RULES.subjects[subject].search(title) and not any(rule.pattern.search(title) for rule in RULES.dimensions.values()):
            children.append((child_path, child))
    closest = [(p, n) for p, n in children if not any(len(q) < len(p) and p[:len(q)] == q for q, _ in children)]
    return closest[0] if len(closest) == 1 else (path, node)


def dimension_title(rule, subject, combined, node):
    if combined:
        return rule.combined_title.title
    if not subject:
        return rule.title
    if rule.compact_title and rule.compact_title.pattern.fullmatch(label_key(node.title)):
        return rule.compact_title.title
    suffix = rule.subject_suffix or rule.title.removeprefix('方案')
    return rule.subject_titles.get(subject, subject + suffix)


def targets(roots, records, correspondences=()):
    positions = list(paths(roots))
    aliases = defaultdict(set)
    for entry in correspondences:
        aliases[label_key(entry['b_title'])].add(tuple(entry['a_path']))
    result = {}
    for record in records:
        record, objects, text = score_row(record)
        codes = ratings(text, objects)
        if not codes:
            continue
        scope = set(PACKAGE.findall(normalized('\n'.join(record['context'] + record['source']['section_path'] + [record['text']]))))
        path, node = scored_branch(positions, objects, aliases, scope)
        if not path:
            continue
        for code, subjects in codes.items():
            for subject, combined in subjects.items():
                if not subject and len(subjects) > 1:
                    continue
                dest, owner = dimension_branch(path, node, subject, positions)
                if len(dest) >= 6:
                    continue
                name = dimension_title(RULES.dimensions[code], subject, combined, owner)
                target = result.setdefault(dest, {'node': owner, 'records': [], 'codes': defaultdict(dict)})
                if record not in target['records']:
                    target['records'].append(record)
                variant = target['codes'][code].setdefault(subject, {'name': name, 'records': []})
                if not combined:
                    variant['name'] = name
                variant['records'].append(record)
    return result


def material(entries):
    return '\n\n'.join(f'位置 {i}：' + ' / '.join(path) + '\n评审原文：\n' + supplement(target['records']) +
                       '\n可选维度：' + '、'.join(f'{c}=' + ' / '.join(v['name'] for v in variants.values())
                                              for c, variants in target['codes'].items())
                       for i, path, target in entries)


def already_covered(node, code, qualifier, name):
    rule = RULES.dimensions[code]
    aliases = {label_key(title) for title in [name, rule.title, *rule.aliases]}
    parent = label_key(node.title)
    bound = qualifier and RULES.subjects[qualifier].search(parent)
    chapter_pattern = rule.subject_chapter_patterns.get(qualifier)
    for chapter in (node, *node.children):
        title = label_key(chapter.title)
        if PROOF_TITLE.search(title) or OBJECTIVE.search(title):
            continue
        subject = named_subject(title, rule)
        if (qualifier and subject != qualifier and (subject or not bound) or
                not qualifier and subject and not RULES.subjects[subject].search(parent)):
            continue
        if title in aliases or rule.pattern.search(title) or (chapter_pattern and chapter_pattern.search(title)):
            return True
    return False


def add_dimensions(path, target, code):
    changes = []
    for qualifier, variant in target['codes'][code].items():
        node = target['node']
        name = variant['name']
        if already_covered(node, code, qualifier, name):
            continue
        node.children.append(Heading(name))
        evidence = []
        for record in variant['records']:
            for source in (record['source'], record.get('_score_continuation', {}).get('source')):
                if source and source not in evidence:
                    evidence.append(source)
        changes.append({'path': (*path, name), 'code': code, 'evidence': evidence})
    return changes


def add_source_dimensions(roots, records):
    """Add explicitly scored dimensions to uniquely matched G01 branches."""
    changes = []
    for path, target in targets(roots, records).items():
        for code in target['codes']:
            changes.extend(add_dimensions(path, target, code))
    return changes


def apply_choices(text, entries):
    if text.strip() == '无':
        return [], []
    if any(line.strip() == '无' for line in text.splitlines()):
        return [], [{'reply': text, 'reason': '无须作为整条回复'}]
    permitted = {i: (path, target) for i, path, target in entries}
    changes, rejected = [], []
    for line in filter(str.strip, text.splitlines()):
        match = re.fullmatch(rf'\s*(\d+)\s*[：:]\s*({DIMENSION_CODE})\s*', line)
        if not match or int(match[1]) not in permitted or match[2] not in permitted[int(match[1])][1]['codes']:
            rejected.append({'reply': line, 'reason': '维度或对象不在本次允许范围'})
            continue
        path, target = permitted[int(match[1])]
        changes.extend(add_dimensions(path, target, match[2]))
    return changes, rejected
