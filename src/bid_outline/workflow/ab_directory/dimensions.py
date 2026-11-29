"""Plan evidence-backed subjective dimensions on the cleaned A/B directory."""
from collections import defaultdict
import re

from bid_outline.model.directory_labels import label_key, normalized, semantic_key
from bid_outline.model.markdown_writeup import headings
from bid_outline.model.text_directory import Heading
from bid_outline.workflow.directory_cleanup import role
from bid_outline.workflow.stage4_dimensions import (
    INTRO, JUDGMENT, OBJECTIVE, PACKAGE, PROOF_TITLE, RULES, SCORED, already_covered,
    dimension_title, eligible, object_key, ratings, score_row,
)

from .scope import classifications
from .structure import _number


BASIS = re.compile(r'(?:评审依据|评价维度|评分维度)\s*[:：]\s*')
GRADE = re.compile(r'[优良中差]评审标准\s*[:：]|(?:优秀|良好|一般|较差)\s*[:：]')
OBJECT_WRAPPER = re.compile(r'^对本项目的|和总体思路$')
CLAUSE = re.compile(r'[^。；;！\n]+')
LIST_ITEM = re.compile(r'[（(][一二三四五六七八九十\d]+[）)]\s*([^。\n；;（(]+)')
PACKAGE_PREFIX = re.compile(r'^(?:采购)?(?:第)?(?:包|标段)[一二三四五六七八九十\d]+[:：、-]|'
                            r'^(?:采购)?(?:第)?[一二三四五六七八九十\d]+(?:包|标段)[:：、-]')
SCOPE_NOTE = re.compile(r'\((?:仅|只|限于)?适用[^()]+\)$')
NONTECH_SCORE = re.compile(r'^(?:投标报价|价格标|报价|付款|保证金|资信|信用|财务|资格评审|符合性审查|形式评审|业绩)|(?:证书|证明材料)$')
LOCAL_SUBJECT = re.compile(r'(?:^|[、,:])(?:从|围绕)?((?!(?:根据|依据|结合|针对|按照))[^、,:的]{2,24})的')
AXES = re.compile(r'[^,、]+')
WHOLE_OBJECT = {'方案', '总体方案', '整体方案', '整份方案', '本方案', '内容', '思路', '技术方案'}


def package_keys(text):
    keys = set()
    for marker in PACKAGE.findall(normalized(text)):
        kind = '标段' if '标段' in marker else '包'
        number = _number(marker.replace('第', '').replace(kind, ''))
        if number is not None:
            keys.add((kind, number))
    return keys


def name_key(title):
    return PACKAGE_PREFIX.sub('', SCOPE_NOTE.sub('', label_key(title)))


def score_object_key(title):
    key = OBJECT_WRAPPER.sub('', name_key(title))
    if key == '理解':
        return '项目理解'
    return object_key(key)


def rating_clauses(text, objects):
    basis = BASIS.search(text)
    if basis:
        text = GRADE.split(text[basis.end():], maxsplit=1)[0]
    elif not (JUDGMENT.search(text) or SCORED.search(text)):
        return
    object_names = WHOLE_OBJECT | set(map(name_key, objects))
    for match in CLAUSE.finditer(text):
        clause = match[0].strip()
        if not clause or (not basis and LIST_ITEM.match(clause)):
            continue
        # A labeled axis may have no evaluation verb or point value.
        found = ratings('评审依据：' + clause, objects)
        if not found:
            continue
        normal = normalized(clause)
        subjects = list(LOCAL_SUBJECT.finditer(normal)) if basis else []
        hits = []
        for axis in AXES.finditer(normal):
            if INTRO.search(axis[0]) or OBJECTIVE.search(axis[0]):
                continue
            for code, variants in found.items():
                rule = RULES.dimensions[code]
                for hit in rule.pattern.finditer(axis[0]):
                    start = axis.start() + hit.start()
                    lead = next((item for item in reversed(subjects) if item.end() <= start), None)
                    subject = ''
                    if lead:
                        key = name_key(lead[1])
                        if key not in object_names:
                            subject = next((name for name, pattern in RULES.subjects.items()
                                            if pattern.fullmatch(key.removesuffix('方案'))), key)
                    else:
                        nearby = normal[max(axis.start(), start - 34):axis.start() + hit.end()]
                        subject = next((name for name in variants if name and RULES.subjects[name].search(nearby)), '')
                        if subject not in variants:
                            if len(variants) != 1:
                                continue
                            subject = next(iter(variants))
                    combined = bool(rule.combined_title and rule.combined_title.pattern.search(hit[0]))
                    hits.append((start, code, subject, combined))
        for _, code, subject, combined in sorted(hits):
            yield code, subject, combined, clause


def descendants(index, node_id):
    return [item for item in index.values() if node_id in item['ancestors']]


def object_matches(index, objects, scope):
    exact = set(map(name_key, objects))
    aliases = {key for obj in objects if len(key := score_object_key(obj)) >= 4}
    possible = [item for item in index.values() if item['eligible'] and
                (not scope or not item['packages'] or scope <= item['packages'])]
    matched = [item for item in possible if name_key(item['match_title']) in exact]
    if not matched:
        matched = [item for item in possible if score_object_key(item['match_title']) in aliases]
    if scope:
        matched = [item for item in matched if item['packages']] or matched
    ancestors = {parent for item in matched for parent in item['ancestors']}
    return [item for item in matched if item['node_id'] not in ancestors]


def subject_matches(index, owner_id, subject, scope):
    pattern = RULES.subjects.get(subject)
    matches = []
    for item in descendants(index, owner_id):
        if not item['eligible'] or (scope and item['packages'] and not scope <= item['packages']):
            continue
        title = name_key(item['match_title'])
        if (title == name_key(subject) or (pattern and pattern.search(title))) and not any(
                rule.pattern.search(title) for rule in RULES.dimensions.values()):
            matches.append(item)
    matched_ids = {item['node_id'] for item in matches}
    return [item for item in matches if not matched_ids.intersection(item['ancestors'])]


def coverage(index, owner, code, subject, title, items, other_owners, scope):
    excluded = other_owners - {owner['node_id']}
    candidates = [owner, *descendants(index, owner['node_id'])]
    candidates = [item for item in candidates if item['eligible'] and not excluded.intersection(
        (*item['ancestors'][len(owner['ancestors']) + 1:], item['node_id']))
        and (not item['packages'] or item['packages'] <= (scope or owner['packages']))]
    qualifier = subject if subject in RULES.dimensions[code].subjects else ''
    for item in candidates:
        stated = item.get('dimension') or {}
        if stated.get('code') == code and stated.get('subject', '') == subject:
            return [item['node_id']]
        if already_covered(Heading(owner['match_title'], [Heading(item['match_title'])]), code, qualifier, title):
            return [item['node_id']]
    if code == 'completeness' and not subject and len(items) >= 2:
        names = defaultdict(list)
        for item in candidates[1:]:
            title = item['match_title']
            if not PROOF_TITLE.search(title) and not OBJECTIVE.search(title):
                names[name_key(title)].append(item['node_id'])
        covered = [names[name_key(label)] for label in items]
        if all(len(matches) == 1 for matches in covered) and len({m[0] for m in covered}) == len(items):
            return [m[0] for m in covered]
    return []


def directory_index(nodes):
    outline = headings(nodes)
    excluded = classifications(outline)
    index = {}
    for path, node in outline:
        parent = index.get(node['parent_id'])
        title = node.get('ab_title', {}).get('match_title', node['title'])
        is_excluded = (node['node_id'] in excluded or node.get('fixed_form_id')
                       or node.get('independent_form') or node.get('hide_in_directory')
                       or (parent and parent['excluded']))
        index[node['node_id']] = {**node, 'match_title': title, 'path': list(path),
                                 'excluded': bool(is_excluded),
                                 'eligible': not is_excluded and eligible(title),
                                 'ancestors': (*parent['ancestors'], parent['node_id']) if parent else (),
                                 'packages': package_keys(title) or (parent['packages'] if parent else set())}
    return index


def resolve_ratings(index, records):
    resolved, pending = {}, {}
    for raw in records:
        record, objects, text = score_row(raw)
        # The old cell parser can interpret a leading assessment label as a
        # short object label. Use the original criterion cell when it has one.
        if cell := next((part for part in record['text'].split('|') if BASIS.search(part)), ''):
            text = cell
        objects = [obj for obj in objects if role(obj) != 'nontechnical' and not NONTECH_SCORE.search(obj)
                   and not BASIS.fullmatch(obj.rstrip() + '：')]
        if not objects:
            continue
        source = [record['source']]
        if continuation := record.get('_score_continuation'):
            source.append(continuation['source'])
        scopes = [record['text'], *reversed(record['source']['section_path']), *record['context']]
        scope = next((keys for text_part in scopes if (keys := package_keys(text_part))), set())
        owners = object_matches(index, objects, scope)
        items = [item.strip(' 、，,。；;：:') for item in LIST_ITEM.findall(BASIS.split(text, maxsplit=1)[0])]
        for code, subject, combined, clause in rating_clauses(text, objects):
            evidence = {'evidence_id': record['evidence_id'], 'source': source, 'clause': clause}
            decision = {'code': code, 'subject': subject, 'objects': objects, 'evidence': [evidence],
                        'package_scope': sorted(scope)}
            matches, reason = owners, '评分对象无法唯一定位'
            if len(owners) == 1 and subject:
                owner = owners[0]
                pattern = RULES.subjects.get(subject)
                owner_title = name_key(owner['match_title'])
                if owner_title != name_key(subject) and not (pattern and pattern.fullmatch(owner_title)):
                    matches = subject_matches(index, owner['node_id'], subject, scope)
                    reason = '明确点名的子对象无法唯一定位'
                    decision['owner_node_id'] = owner['node_id']
            if len(matches) != 1:
                candidate_ids = [item['node_id'] for item in matches]
                key = (tuple(map(name_key, objects)), tuple(sorted(scope)), code, subject,
                       decision.get('owner_node_id'), tuple(candidate_ids))
                item = pending.setdefault(key, {**decision, 'reason': reason,
                                                 'candidate_node_ids': candidate_ids, 'evidence': []})
                if evidence not in item['evidence']:
                    item['evidence'].append(evidence)
                continue
            target = matches[0]
            qualifier = subject if subject in RULES.dimensions[code].subjects else ''
            rule = RULES.dimensions[code]
            name = dimension_title(rule, qualifier, combined, Heading(target['match_title']))
            if subject and not qualifier:
                name = subject + re.sub(r'^(?:方案|系统|技术)', '', name)
            entry = resolved.setdefault((target['node_id'], code, subject),
                                        {**decision, 'title': name, 'node_id': target['node_id'],
                                         'path': target['path'], 'evidence': [], 'listed_items': []})
            if evidence not in entry['evidence']:
                entry['evidence'].append(evidence)
            if items and items not in entry['listed_items']:
                entry['listed_items'].append(items)
    return resolved, list(pending.values())


def plan_dimensions(nodes, records):
    index = directory_index(nodes)
    resolved, pending = resolve_ratings(index, records)
    grouped, existing_keys, covered = defaultdict(list), defaultdict(set), []
    for row in nodes:
        existing_keys[row['parent_id']].add(semantic_key(row['title']))
    other_owners = {entry['node_id'] for entry in resolved.values()}
    for entry in resolved.values():
        owner = index[entry['node_id']]
        code, subject, name = entry['code'], entry['subject'], entry['title']
        scope = {tuple(key) for key in entry['package_scope']}
        item_lists = entry.pop('listed_items')
        covered_ids = coverage(index, owner, code, subject, name,
                               item_lists[0] if len(item_lists) == 1 else [], other_owners, scope)
        key = semantic_key(name)
        if covered_ids:
            covered.append({**entry, 'covered_node_ids': covered_ids})
        elif key in existing_keys[owner['node_id']]:
            pending.append({**entry, 'reason': '已有同名子项，覆盖范围无法确认'})
        elif len(owner['path']) >= 6:
            pending.append({**entry, 'reason': '目标节点已在目录最深层'})
        else:
            existing_keys[owner['node_id']].add(key)
            grouped[owner['node_id']].append({'title': name, 'dimension': entry})

    edits = [{'node_id': node_id, 'action': 'append', 'nodes': additions,
              'evidence_ids': list(dict.fromkeys(e['evidence_id'] for node in additions
                                                 for e in node['dimension']['evidence']))}
             for node_id, additions in grouped.items()]
    return edits, covered, pending
