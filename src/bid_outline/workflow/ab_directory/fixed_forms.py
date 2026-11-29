"""Register fixed technical tables from original A evidence and restore empty leaves."""
from collections import defaultdict
import re

from bid_outline.model.directory_labels import ATTACHMENT_REFERENCE, normalized
from bid_outline.model.text_directory import Heading
from bid_outline.storage.directory_history import identity
from bid_outline.workflow.deviation_forms import (
    ANNEX, FIELD, FORMAT_SECTION, GENERIC, OPTIONAL, PACKAGE, REQUIRED_LIST, table_name,
)


LIST_CODE = re.compile(r'^([A-Z])(\d+)[、.．]\s*', re.I)
DISPLAY_CHAPTER = re.compile(r'^第[一二三四五六七八九十百\d]+[章节部分篇]+\s*')
FORM_NAME = re.compile(r'(?:技术(?:和服务|与服务)?|服务|采购需求)[\w、/]{0,22}(?:响应表|偏离表|偏差表)')
REQUIRED_THIS = re.compile(r'(?:必须|须|应当|也需|均需).{0,30}(?:提交|递交|提供|填写)(?:本|该|此|上述)?表|(?:提交|递交|提供)此表')
OPTIONAL_SUBMISSION = re.compile(r'(?:有偏离|如有|若有|如适用|如需).{0,20}(?:才|方|时(?:须|提供|提交))')
FIELD_HEADING = re.compile(r'(?:技术(?:条款|要求|指标)?)?(?:逐条|逐项)?(?:响应|偏离)(?:表|情况|说明|填报说明)(?:\(如有\))?|(?:偏离表|表单|本表)填报说明')
FORMAT_CITATION = re.compile(r'\s*[（(]依据\s*附件\s*(\d+)\s*格式[）)]$')


def _label(text):
    title = DISPLAY_CHAPTER.sub('', text.strip().strip('*_'))
    return table_name(LIST_CODE.sub('', title))


def _name_key(title):
    return normalized(ANNEX.sub('', _label(title)))


def _locator(text):
    citation = FORMAT_CITATION.search(text)
    if citation:
        text = text[:citation.start()]
    title = _label(text)
    annex = ANNEX.match(title)
    reference = ATTACHMENT_REFERENCE.search(text) or citation
    key = _name_key(title)
    return key, normalized((annex or reference)[1]) if annex or reference else None


def register(records):
    """Only original clauses and nearby actual templates establish fixed forms."""
    candidates, headings = [], []
    for index, row in enumerate(records):
        raw = row['text'].strip()
        section = row['source']['section_path']
        if not raw or '\n' in raw or len(raw) > 90 or not FORMAT_SECTION.search('/'.join(section)):
            continue
        key, annex = _locator(raw)
        code = LIST_CODE.match(raw)
        if (annex and ANNEX.match(raw)) or code:
            headings.append((index, row, key, annex, code[1].casefold() if code else None))
        if not FORM_NAME.fullmatch(key) or OPTIONAL.search(raw):
            continue
        candidates.append((index, row, key, annex, code))

    registered = {}
    for index, heading, key, annex, code in candidates:
        section = heading['source']['section_path']
        later = next((i for i, _, other_key, other_annex, _ in headings
                      if i > index and (other_key, other_annex) != (key, annex)), len(records))
        nearby = records[index + 1:min(later, index + 13)]
        template = next((row for row in nearby[:6]
                         if row['source']['section_path'] == section and row['text'].lstrip().startswith('|') and
                         re.search(r'技术|服务', row['text']) and re.search(r'响应|偏离|指标', row['text'])), None)
        if not template:
            continue
        package = tuple(dict.fromkeys(PACKAGE.findall('/'.join([*section, heading['text']]))))
        required_here = next((row for row in nearby if row['source']['section_path'] == section and
                              REQUIRED_THIS.search(row['text']) and not OPTIONAL_SUBMISSION.search(row['text'])), None)
        required_named = next((row for row in records if key in normalized(row['text']) and
                               REQUIRED_LIST.search(row['text']) and not OPTIONAL.search(row['text']) and
                               set(PACKAGE.findall('/'.join(row['source']['section_path']))) == set(package)), None)
        required = required_here or required_named
        if not required:
            continue
        scope = ('annex', tuple(section[:1])) if annex else ('section', tuple(section))
        form_id = identity('form_', [key, annex, package, scope])
        if form_id in registered:
            continue
        peers = []
        for offset, row, peer_key, peer_annex, peer_code in headings:
            peer_section = row['source']['section_path']
            same_group = ((peer_annex and peer_section[:1] == section[:1]) if annex else
                          (code and peer_code == code[1].casefold() and peer_section == section))
            if same_group and peer_key != key:
                peers.append({'key': peer_key, 'annex': peer_annex, 'before': offset < index,
                              'evidence_id': row['evidence_id']})
        alias_keys = [key]
        if GENERIC.fullmatch(key) and annex:
            alias_keys.extend(other_key for _, _, other_key, other_annex, _ in candidates
                              if other_annex == annex and GENERIC.fullmatch(other_key))
        registered[form_id] = {
            'form_id': form_id, 'title': _label(heading['text']), 'original_heading': heading['text'],
            'keys': sorted(set(alias_keys)), 'annex': annex, 'package': list(package),
            'section_path': section, 'order': index, 'peers': peers,
            'evidence_ids': list(dict.fromkeys([heading['evidence_id'], template['evidence_id'], required['evidence_id']])),
        }
    by_name = defaultdict(list)
    for form in registered.values():
        by_name[(form['keys'][0], form['annex'], tuple(form['package']))].append(form)
    ambiguous = [form['form_id'] for forms in by_name.values() if len(forms) > 1 for form in forms]
    return list(registered.values()), ambiguous


def match_forms(title, forms, path=()):
    key, annex = _locator(title)
    packages = set(PACKAGE.findall('/'.join([*path, title])))
    return [form for form in forms if key in form['keys'] and
            (not annex or annex == form['annex']) and
            (not form['package'] or packages.intersection(form['package']))]


def project(materials, forms):
    projected, omissions = {}, []
    for key, text in materials.items():
        lines, removed = [], False
        for number, line in enumerate(text.splitlines(keepends=True), 1):
            # Only discard a complete recognized title line; keep clause text.
            label = line.strip()
            label = re.sub(r'^(?:#{1,6}|[-+*])\s+', '', label)
            matches = match_forms(label, forms)
            if len(matches) == 1:
                removed = True
                omissions.append({'material': key, 'line': number, 'text': line.rstrip('\r\n'),
                                  'form_id': matches[0]['form_id']})
            else:
                lines.append(line)
        result = ''.join(lines) if removed else text
        if result.strip():
            projected[key] = result
    return projected, omissions


def restore(roots, forms):
    """Use original peers to place leaves; retain ambiguous positions for review."""
    actions, pending, annotations = [], [], {}
    for form in forms:
        groups, hits = [], []

        def visit(nodes, path=()):
            hits.extend((nodes, node, path) for node in nodes if match_forms(node.title, forms, path) == [form])
            before, after, evidence = [], [], []
            for i, node in enumerate(nodes):
                key, annex = _locator(node.title)
                matches = [p for p in form['peers'] if p['key'] == key and (not annex or p['annex'] == annex)]
                if len(matches) == 1 and sum(_locator(peer.title)[0] == key for peer in nodes) == 1:
                    peer = matches[0]
                    (before if peer['before'] else after).append(i)
                    evidence.append(peer['evidence_id'])
            in_scope = not form['package'] or set(PACKAGE.findall('/'.join(path))).intersection(form['package'])
            if evidence and in_scope and (not before or not after or max(before) < min(after)):
                groups.append((nodes, nodes[min(after)] if after else None,
                               nodes[max(before)] if before else None, path, evidence))
            for node in nodes:
                if not match_forms(node.title, forms, path):
                    visit(node.children, (*path, node.title))
                else:
                    collect_copies(node.children, (*path, node.title))

        def collect_copies(nodes, path):
            for node in nodes:
                if match_forms(node.title, forms, path) == [form]:
                    hits.append((nodes, node, path))
                collect_copies(node.children, (*path, node.title))

        visit(roots)
        if len(groups) == 1:
            target, following, preceding, parent, evidence = groups[0]
        else:
            pending.append({'form_id': form['form_id'], 'reason': '原文对应位置无法唯一确定'})
            continue
        anchor = following if following is not None else preceding
        position = next(i for i, node in enumerate(target) if node is anchor) + (following is None)
        leaf = next((node for group, node, _ in hits if group is target), None) or Heading(form['title'])
        # Walk deepest matches first, so a duplicate inside another copy does not
        # survive when the outer copy's technical children are lifted.
        for group, node, path in sorted(hits, key=lambda hit: len(hit[2]), reverse=True):
            index = next(i for i, member in enumerate(group) if member is node)
            children = [child for child in node.children if child.children or not (
                FIELD.fullmatch(_name_key(child.title)) or FIELD_HEADING.fullmatch(_name_key(child.title)))]
            group[index:index + 1] = children
            if group is target and index < position:
                position += len(children) - 1
            actions.append({'action': 'remove_generated_copy', 'path': [*path, node.title],
                            'retained_children': [child.title for child in children],
                            'removed_fields': [child.title for child in node.children
                                               if all(child is not kept for kept in children)],
                            'form_id': form['form_id']})
        leaf.title, leaf.children = form['title'], []
        target.insert(position, leaf)
        annotations[id(leaf)] = {'independent_form': True, 'format_specified': True,
                                 'fixed_form_id': form['form_id'], 'format_evidence_ids': form['evidence_ids']}
        actions.append({'action': 'restore_empty_leaf', 'path': [*parent, leaf.title],
                        'order': position + 1, 'evidence_ids': [*form['evidence_ids'], *evidence],
                        'form_id': form['form_id']})
    return actions, pending, annotations
