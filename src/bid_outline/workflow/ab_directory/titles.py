"""Title interpretation for adopted directory versions."""
from collections import Counter, defaultdict
import re
import unicodedata

from bid_outline.model.directory_labels import ATTACHMENT_REFERENCE, fields, normalized, title_notes
from bid_outline.workflow.deviation_forms import PACKAGE
from bid_outline.workflow.directory_cleanup import attachment_lines

from .structure import CHAPTER, CHINESE, ORDINAL, _unwrap


LETTER_PREFIX = re.compile(r'^([A-Za-z])(\d+)[、．.]\s*(\S.*)$')
UNIT = re.compile(r'^(?:(?:GHz|MHz|Mbps|Gbps|GB|kW|kg|mm|cm|dBm|kV)(?![a-z])|米|小时|秒|[%％])', re.I)
ANNEX_PREFIX = re.compile(r'^附件\s*[0-9０-９]+(?:\s*[-－—–.]\s*[0-9０-９]+)*\s*[：:、.]?\s*')
ANNEX_HEADING = re.compile(r'^附件\s*\d+(?:[-－]\d+)*\s*[：:、.\s]+\s*[^。；;！？\n]{2,60}$')
ANNEX_CITATION = re.compile(r'\s*[（(]\s*依据\s*附件\s*(\d+(?:[-－]\d+)*)\s*格式\s*[）)]$')
FORMAT_SCOPE = re.compile(r'格式|附件|模板|基本目录')
CONTROL = re.compile(r'\s*/no_think\s*$', re.I)
CHAPTER_REFERENCE = re.compile(
    r'^第[一二三四五六七八九十百\d]+章\s*(?:评标标准|评审标准|评标办法|招标条款|采购需求|技术要求)'
    r'\s*(?:要求|规定|所列|所述|中|的)')


def split_sequence(title):
    """Split an observable marker while preserving the literal remainder."""
    if match := LETTER_PREFIX.match(title):
        return f'{match[1]}{match[2]}', match[3], match[1].casefold()
    for pattern in (CHAPTER, CHINESE, ORDINAL):
        if match := pattern.fullmatch(title):
            remainder = match[2]
            marker = title[:match.start(2)].rstrip()
            if pattern is ORDINAL and (UNIT.match(remainder) or remainder.startswith(('.', '．'))
                                       or len(marker) == 4 and marker.isdigit() and remainder.startswith('年')):
                return None, title, None
            return marker, remainder, None
    return None, title, None


def strip_display_sequence(title, *, confirmed_marker=None):
    """Remove an explicit list counter without treating a reference or model as one."""
    marker, body, family = split_sequence(title)
    if not marker:
        return title
    if marker == confirmed_marker:
        return body
    if family or marker.startswith('第'):
        return title
    if re.search(r'[、．.）)]$', marker) or re.fullmatch(r'\d+(?:[.．]\d+)+', marker):
        return body
    return title


def _citation(title):
    reference = ATTACHMENT_REFERENCE.search(title) or ANNEX_CITATION.search(title)
    return (title[:reference.start()], normalized(reference[1]).replace('－', '-')) if reference else (title, None)


def _annex(title):
    data = fields(title)
    return data.get('attachment_number')


def source_titles(records):
    annexes, lists, standalone = defaultdict(dict), defaultdict(list), {}
    for row in records:
        section = tuple(row['source']['section_path'])
        if not any(FORMAT_SCOPE.search(part) for part in section):
            continue
        for line in attachment_lines(row['text']):
            title = line.strip()
            source = row['evidence_id']
            if ANNEX_HEADING.fullmatch(title) and (number := _annex(title)):
                key = normalized(ANNEX_PREFIX.sub('', title))
                packages = tuple(sorted(set(PACKAGE.findall('/'.join([*section, title])))))
                annexes[key].setdefault((number, packages), (title, source))
            marker, body, family = split_sequence(title)
            if family:
                lists[(section, family)].append((normalized(marker), normalized(body), source))
            elif not marker and title and not re.search(r'[。；;！？|]', title):
                standalone.setdefault(normalized(title), title)
    counters = {}
    for group in lists.values():
        if len({marker for marker, _, _ in group}) >= 2:
            for marker, body, source in group:
                counters[(marker, body)] = source
    markers_by_title = defaultdict(dict)
    for (marker, body), source in counters.items():
        markers_by_title[body][marker] = source
    return annexes, counters, standalone, markers_by_title


def title_annotations(roots, records, *, previous=None, fixed=None, preserve_chapter_references=False):
    annexes, counters, standalone, markers_by_title = source_titles(records)
    previous, fixed = previous or {}, fixed or {}
    counts = Counter()

    def parts(raw):
        if preserve_chapter_references and CHAPTER_REFERENCE.match(raw):
            return None, raw, None
        return split_sequence(raw)

    def count(nodes):
        for node in nodes:
            _, text, _ = parts(_unwrap(node.title))
            text, _ = _citation(text)
            counts[normalized(fields(text)['display_title'])] += 1
            count(node.children)

    count(roots)
    result = []

    def visit(nodes, prefix=(), path=()):
        local = defaultdict(set)
        for node in nodes:
            marker, _, family = parts(_unwrap(node.title))
            if family:
                local[family].add(normalized(marker))
        for ordinal, node in enumerate(nodes, 1):
            position = [*prefix, ordinal]
            data = previous.get(id(node))
            extra = fixed.get(id(node), {})
            if data is None or data['original_title'] != node.title or extra:
                raw = _unwrap(node.title)
                marker, title, family = parts(raw)
                data = {'original_title': node.title}
                counter_evidence = counters.get((normalized(marker or ''), normalized(title)))
                if family and not counter_evidence and len(local[family]) < 2:
                    data['unresolved_sequence'] = marker
                    title, marker = raw, None
                if marker:
                    data['source_sequence'] = marker
                if counter_evidence:
                    data['sequence_evidence_id'] = counter_evidence
                title, reference = _citation(title)
                if reference:
                    data['attachment_reference'] = reference
                annex = _annex(title)
                base = ANNEX_PREFIX.sub('', title) if annex else title
                packages = set(PACKAGE.findall('/'.join([*path, title])))
                candidates = annexes.get(normalized(base), {})
                choices = {number: value for (number, scope), value in candidates.items()
                           if not scope or set(scope).intersection(packages)}
                if reference and reference in choices:
                    data['reference_evidence_id'] = choices[reference][1]
                if annex and annex in choices:
                    original, source = choices[annex]
                    data.update(formal_attachment=annex, attachment_evidence_id=source)
                    title = original
                elif not annex and not reference and not extra and len(choices) == 1 and (
                        counts[normalized(fields(base)['display_title'])] == 1
                        and normalized(base) not in standalone):
                    number, (title, source) = next(iter(choices.items()))
                    data.update(formal_attachment=number, attachment_evidence_id=source)
                elif annex:
                    data['unresolved_attachment'] = annex
                    # A title with an unverified formal-looking identifier
                    # must not silently borrow the meaning of a bare title.
                    base = title
                if candidates and not annex and 'formal_attachment' not in data and not reference and not extra:
                    data['candidate_attachment_evidence_ids'] = [source for _, source in candidates.values()]
                if extra:
                    title = node.title
                    if annex:
                        data.pop('unresolved_attachment', None)
                        data['formal_attachment'] = annex
                        if extra.get('format_evidence_ids'):
                            data['attachment_evidence_id'] = extra['format_evidence_ids'][0]
                original_markers = markers_by_title[normalized(base)]
                if len(original_markers) == 1 and counts[normalized(fields(base)['display_title'])] == 1:
                    marker, source = next(iter(original_markers.items()))
                    data['original_list_marker'] = {'marker': marker.upper(), 'evidence_id': source}
                notes = title_notes(title) if not extra and 'formal_attachment' not in data else {}
                data.update(match_title=base, display_title=notes.get('display_title', title))
                if notes:
                    data['title_notes'] = notes['title_notes']
            result.append({'position': position, 'fields': {'ab_title': data, **extra}})
            visit(node.children, position, (*path, node.title))

    visit(roots)
    return result
