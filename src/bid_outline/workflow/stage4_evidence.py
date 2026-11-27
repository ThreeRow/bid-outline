"""Program-side links to original A/B/C material; no model selection pass."""
from collections import defaultdict
import re

from bid_outline.model.directory_labels import label_key, normalized
from bid_outline.model.text_directory import paths


LEAD = re.compile(r'以下|如下|均适用|适用于|共同条件|统一要求|仅适用')
PROOF = re.compile(r'(?:原厂(?:技术)?支持承诺函|售后服务承诺函|[\u4e00-\u9fffA-Za-z0-9]{0,18}?(?:承诺函|证明材料|授权书|检测报告|检验报告|验收记录|资质证书))')
PROOF_PREFIX = re.compile(r'^.*?(?:须提供|应提供|需提供|需提交|应提交|须提交|附上|提供|提交|须附|需有|必须有)')
LIMIT = re.compile(r'\d+(?:\.\d+)?\s*(?:个工作日|工作日|小时|分钟|秒|个月|年|天|日)')
CONDITION = re.compile(r'(?:^|[。；\n])\s*((?:仅|只|限于)[^。；，：:\n]{2,28})[：:]')


def score_continuation(previous, header, ref):
    """Recover a split scoring row when the next table starts with its tail."""
    first = [cell.strip() for cell in header['text'].split('|')]
    last = [cell.strip() for cell in previous['text'].split('|')]
    if (len(first) < 3 or len(last) < 2 or any(first[:-2]) or
            last[-1].endswith(('。', '；', '！', '？', '.')) or re.search(r'\d\s*分$', last[-1]) or
            not re.search(r'优秀|良好|优评审标准|[得计]\s*\d+(?:-\d+)?\s*分', first[-1])):
        return
    if first[-2] and (not re.fullmatch(r'[^。\n]{1,24}[（(]\s*\d+\s*分[）)]', first[-2]) or
                      last[-2].endswith(('）', ')'))):
        return
    # Preserve the original row for other B consumers and record both references.
    last[-2] += first[-2]
    last[-1] += first[-1]
    previous['_score_continuation'] = {
        'text': ' | '.join(last),
        'source': {**ref, 'row': header.get('row'), 'cell_ids': header.get('cell_ids', [])},
    }


def source_units(document, selected, document_id, category, *, whole_tables=False):
    ranges = {eid: r['range_id'] for r in selected if r['category'] == category for eid in r.get('element_ids', [])}
    records = []
    lead = None
    last_table = None
    for e in sorted(document.elements, key=lambda element: element.order):
        if e.element_id not in ranges:
            lead = None
            continue
        scope = tuple(e.section_path)
        ref = {**e.source_ref.model_dump(mode='json'), 'document_artifact_id': document_id,
               'element_ids': [e.element_id], 'section_path': list(scope), 'range_id': ranges[e.element_id]}
        if lead and scope != lead['scope']:
            lead = None
        shared = [lead['text']] if lead else []
        shared_sources = [lead['source']] if lead else []
        rows = e.metadata.get('table_rows') if category != 'A' and not whole_tables else None
        if rows and all(isinstance(row.get('text'), str) for row in rows):
            if (category == 'B' and last_table and last_table[0] + 1 == e.order and last_table[1] == scope
                    and rows[0].get('header')):
                score_continuation(last_table[2], rows[0], ref)
            header_rows = [row for row in rows if row.get('header')]
            headers = list(dict.fromkeys(row['text'] for row in header_rows if row['text'].strip()))
            header_sources = [row.get('cell_ids', []) for row in header_rows]
            last_table = None
            for row in rows:
                if row.get('header') or not row['text'].strip():
                    continue
                inherited = row.get('inherited_text', '').strip()
                records.append({'text': row['text'], 'context': list(dict.fromkeys([*shared, *headers, *([inherited] if inherited else [])])),
                    'source': {**ref, 'row': row.get('row'), 'cell_ids': row.get('cell_ids', []),
                               'inherited_cell_ids': row.get('inherited_cell_ids', []), 'header_cell_ids': header_sources},
                    'context_sources': shared_sources})
                if category == 'B':
                    last_table = (e.order, scope, records[-1])
        elif e.text.strip():
            records.append({'text': e.text, 'context': shared, 'source': ref, 'context_sources': shared_sources})
            # Preserve an explicitly linked following exception as context of
            # the preceding prose clause; never guess which row of a table it qualifies.
            if category == 'C' and len(records) >= 2 and re.match(r'^\s*(?:例外[：:]|上述要求不适用|前款不适用|但(?:上述|前款))', e.text):
                previous = records[-2]
                if previous['source']['section_path'] == list(scope) and 'row' not in previous['source']:
                    previous['context'] = [*previous['context'], e.text]
                    previous['context_sources'] = [*previous['context_sources'], ref]
        # Carry only an explicit lead-in, within this selected section. Do not
        # copy arbitrary neighboring paragraphs onto each table record.
        if category != 'A' and e.kind != 'table' and LEAD.search(e.text) and e.text.rstrip().endswith(('：', ':')):
            lead = {'scope': scope, 'text': e.text, 'source': ref}
        elif e.kind != 'table':
            lead = None
    return [{**record, '_search': normalized(record['text'])} for record in records]


def anchored_records(text, records):
    fragments = [normalized(x.strip(' -#：:；;。')) for x in re.split(r'[。；;\n：:]', text)]
    fragments = [f for f in fragments if len(f) >= 8 or (len(f) >= 5 and LIMIT.search(f))]
    whole = normalized(text)
    matched = []
    for record in records:
        source = record.get('_search') or normalized(record['text'])
        if (len(source) >= 8 and source in whole) or any(f in source for f in fragments):
            matched.append({key: value for key, value in record.items() if key != '_search'})
    return matched


def supplement(records):
    common, rendered = {}, []
    for record in records:
        aliases = []
        for context in record['context']:
            aliases.append(common.setdefault(context, len(common) + 1))
        rendered.append((('适用上下文 ' + '、'.join(map(str, aliases)) + '\n') if aliases else '') + record['text'])
    return '\n\n'.join([*(f'上下文 {i}：\n{ctx}' for ctx, i in common.items()), *rendered])


def conditional_limits(records):
    evidence = []
    for record in records:
        for section in [*record['context'], record['text']]:
            match = CONDITION.search(section)
            if not match:
                continue
            limits = LIMIT.findall(section[match.end():] if section == record['text'] else record['text'])
            scope = re.sub(r'^(?:仅|只)(?:在|针对|适用于)?|^限于', '', match[1]).removesuffix('时')
            if limits and scope:
                evidence.append((scope, {normalized(term) for term in limits}, record['source']))
    return evidence


def named_proofs(text):
    names = []
    for part in re.split(r'[。；;、，,：:\n|]|以及|(?<=报告)及|(?<=证书)及', text):
        for hit in PROOF.finditer(part):
            title = PROOF_PREFIX.sub('', hit[0]).strip('《》“” ')
            title = re.sub(r'^.*出具的', '', title)
            if title and title not in names:
                names.append(title)
    return names


def score_objects(record):
    """Accept explicit object cells or a labeled paragraph, not arbitrary mentions."""
    text = record['text']
    pieces = [p.strip() for p in text.split('|')]
    pattern = (r'(?:根据.{0,20}?(?:提供的|提交的)|(?:投标人|供应商)(?:应|须)?提供)\s*'
               r'([^，。；：:|（(\n]{2,35}?(?:方案|计划))(?=进行|[（(,，。；：:、]|\s|$)')
    explicit = []
    for part in pieces:
        label = re.match(r'^(?:\d+(?:\.\d+)*[.、\s]+)?([^。；，：:\n]{2,35})[：:]', part)
        if label and not re.search(r'评分标准|评分说明|评审内容|考核内容|注释?$|根据|提供|提交', label[1]):
            explicit.append(label[1].strip())
    if explicit:
        return list(dict.fromkeys(explicit))
    labels = [p for p in pieces[:-1] if 2 <= len(p) <= 48 and not re.fullmatch(r'[\d.（）() 分%]+', p)
              and not re.search(r'[。；，\n]|得分|得\d|评分标准|考核内容', p)]
    prose = list(dict.fromkeys(re.findall(pattern, text)))
    # One explicit object can be expressed as a short scoring label and a
    # slightly longer prose label; retain both for unique linkage.
    return list(dict.fromkeys([*labels, *prose]))


def omitted_score_rows(text, records):
    """Recover clear scored writing or organization topics from their full source rows."""
    present = normalized(text)
    result = []
    for record in records:
        raw = record['text']
        context = normalized(' '.join(record.get('context', ())))
        if re.search(r'商务(?:评分|部分|分)|价格(?:评分|部分|分)', context):
            continue
        if not (re.search(r'\|\s*[1-9]\d*(?:\.\d+)?\s*\|?\s*$', raw) or
                re.search(r'(?:得|计|最高)\s*[1-9]\d*(?:\.\d+)?\s*分', raw)):
            continue
        subjects = [name for name in score_objects(record) if re.fullmatch(
            r'[^|\n，。；（）()]{0,36}(?:方案|计划|现场演示|项目团队|团队配置|人员配置)', name)]
        if not subjects or any(label_key(subject) in present for subject in subjects):
            continue
        if any(re.fullmatch(r'(?:商务|报价|价格|资格).*', subject) for subject in subjects):
            continue
        normalized_row = normalized(raw)
        if normalized_row not in present:
            result.append(record)
            present += normalized_row
    return result


def proof_requirements(roots, records, correspondences=()):
    known = list(paths(roots))
    requirements = []
    for record in records:
        names = named_proofs(record['text'])
        if not names:
            continue
        objects = score_objects(record)
        # More specific explicit objects win over a literal larger column name.
        objects = [obj for obj in objects if not any(obj != other and obj in other for other in objects)]
        for obj in objects:
            aliases = {tuple(r['a_path']) for r in correspondences if label_key(r['b_title']) == label_key(obj)}
            found = [path for path, _ in known if label_key(path[-1]) == label_key(obj) or path in aliases]
            for name in names:
                if name not in obj:
                    requirements.append({'object': obj, 'path': found[0] if len(found) == 1 else None,
                                         'proof': name, 'source': record['source'], 'quote': record['text']})
    return requirements


def missing_proofs(roots, requirements, retained=()):
    positions = [path for path, _ in paths(roots)]
    return [r for r in requirements if not r['path'] or not (any(
        path[:len(r['path'])] == r['path'] and len(path) > len(r['path']) and label_key(r['proof']) == label_key(path[-1])
        for path in positions) or any(row['category'] == 'B' and tuple(row['path']) == tuple(r['path'])
            and row['source'] == r['source'] and row['text'] == r['quote'] for row in retained))]
