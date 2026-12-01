"""Clean the adopted technical writing tree and retain the original proof obligations."""
from collections import Counter, defaultdict
import re

from bid_outline.model.directory_labels import display_label, label_key, normalized
from bid_outline.model.markdown_writeup import headings
from bid_outline.model.text_directory import Heading
from bid_outline.storage.directory_history import DirectoryHistory
from bid_outline.workflow import directory_cleanup as cleanup
from bid_outline.workflow.deviation_forms import FIELD, FORMAT_SECTION, PACKAGE
from bid_outline.workflow.stage4_evidence import score_objects

from .structure import _number, _title_parts, _unwrap
from .titles import CONTROL, split_sequence


COMMERCIAL = re.compile(
    r'(?:商务(?:响应|条款|要求|条件)(?:与合规性说明|说明|汇总)?|'
    r'(?:报价|限价)(?:唯一性与限价)?(?:符合性|说明|要求|承诺|响应)?|'
    r'(?:合同)?(?:支付|付款)(?:条件|方式|安排)?(?:响应|说明|配合)?|'
    r'验收合格后支付\d+(?:\.\d+)?%货款配合|'
    r'(?:履约|投标)保证金(?:与分包限制|缴纳|说明|声明)?|'
    r'不缴纳(?:履约|投标)?保证金声明|禁止非主体关键工作分包声明)')
ADMIN_SUBMISSION = re.compile(
    r'(?:供应商|投标人|响应供应商)基本信息(?:表)?|'
    r'中小(?:\(微\)|微)?企业声明函(?:或残疾人福利性单位声明函)?|'
    r'残疾人福利性单位声明函|'
    r'(?:投标|响应)?(?:分项|明细)?报价(?:明细|一览)?(?:表|清单)|'
    r'服务费用(?:明细表|清单)')
ADMIN_QUALIFIER = re.compile(r'\((?:(?:分包号|采购包号|包号|标段号):[^()]+|货物|服务|工程)(?:类)?\)')
TECHNICAL_USE = re.compile(r'技术(?:评分|评审|条款|指标|响应|要求)|作为.{0,20}(?:技术|评分)佐证')
SUMMARY = re.compile(r'交付与支付条件响应|实质性要求响应汇总')
PROOF_GROUP = re.compile(r'(?:关键)?(?:技术参数|技术指标|关键条款)证明材料(?:[（(][^（）()]{1,40}[）)])?')
PROOF_LEAF = re.compile(r'(?:[★▲]号条款.{0,8}证明材料|(?:第三方)?检测报告及技术白皮书|'
                        r'功能截图|.{1,35}(?:检测/证明资料|功能截图))')
PROOF_SPLIT = re.compile(r'[、,，/／]|以及|及')
NAMED_PROOF = re.compile(r'(.{3,36}?)(?:检测/证明资料|功能截图)$')
OBJECT_SUFFIX = re.compile(r'(?:技术参数|技术指标|参数)?响应$')
MARKED_PROOF = re.compile(r'([★▲])号条款.{0,8}证明材料')
PURE_COMMERCIAL = re.compile(
    r'(?:合同)?(?:支付|付款)(?:方式|条件|安排)(?:与|及|和)?'
    r'(?:(?:发票|开票)(?:开具|提供|提交|要求)?)?(?:承诺|说明|响应|配合)?|'
    r'(?:履约|投标)保证金(?:不缴纳|免缴|缴纳(?:情况|证明)?)?(?:确认|承诺|声明|说明)?|'
    r'(?:不缴纳|免缴)(?:履约|投标)保证金(?:确认|承诺|声明|说明)?|'
    r'营业执照(?:与|及|和)财务(?:资信|状况)证明|廉洁承诺(?:与|及|和)真实性声明')
PLACEHOLDER = re.compile(
    r'(?:此处(?:附|列出|填写|补充|插入|放置)|请在此处|在此处(?:列出|填写|补充)|'
    r'依此类推|以此类推|待补(?:充|写|填)?|(?:具体)?分部(?:分项)?工程名称[，,:：]?(?:如|例如)?|'
    r'分项[一二三四五六七八九十\d]+[：:]?(?:如|例如)|子系统[/／]模块[一二三四五六七八九十\d]+|'
    r'(?:子系统|系统|模块|核心功能模块)[一二三四五六七八九十A-Za-z\d]+(?:名称|占位)|'
    r'\[(?:[^]]{0,20}(?:名称|占位|示例|预留位置))]|[（(](?:示例\d*|预留位置)[）)]|'
    r'补充承诺或说明$|^[.…]+$)')
EXAMPLE_OBJECT = re.compile(r'具体分部(?:分项)?工程名称|分项[一二三四五六七八九十\d]+[：:]?(?:如|例如)|'
                            r'子系统[/／]模块[一二三四五六七八九十\d]+|\[[^]]*(?:示例|名称|占位)[^]]*]|'
                            r'[（(](?:示例\d*|预留位置)[）)]')
EXAMPLE_DETAIL = re.compile(r'施工工艺流程|质量(?:控制|保障)(?:要点|措施)?|安全(?:管理|防护|保证)(?:要点|措施)?|'
                            r'(?:施工|实施)重点[、,，]难点(?:及(?:对策|措施))?|'
                            r'技术措施|技术要求|通用参数响应|功能描述|主要施工方法|施工方法及技术措施')
NOTE_LABEL = re.compile(
    r'^(编写依据|编写要求|填报说明|表格填写说明|评分规则|评分说明|评分条件|评分档次|分值|证明要求|提交要求|'
    r'合同要求|格式建议|格式说明|盖章要求|签章要求|填写要求|内容指引|备注|说明|注)[：:]\s*(.+)$')
NOTE_CONTAINER = re.compile(r'编写依据|编写说明|填报说明|响应表格说明|表内字段|评分说明|评分规则')
PLACEHOLDER_OBLIGATION = re.compile(r'逐项|逐条|按.*(?:要求|模板)|必须|否则|不得分')
ARCHIVED_NOTE = re.compile(r'(?:编排(?:说明|理由|建议|策略)|目录说明|目录导航|材料理解|草稿说明)(?:[：:].+)?')
DECLARATION = re.compile(r'^(?:声明|承诺)[：:]\s*(?:本方案|本公司|本投标人|我方|所投).+')
DIMENSION = re.compile(r'(?:(?:方案|(?:需求)?分析|措施|服务|方案设计)'
                       r'(?:完整性|准确性|及时性|可行性|可操作性|针对性)|思路清晰度|响应及时性)')
PROOF_NAMES = {
    '社保证明': re.compile(r'(?:社会保险|社保)(?:缴纳|交纳|缴交|缴费|参保)?(?:的)?(?:证明|凭据|凭证|记录)'),
    '证书': re.compile(r'证书|(?:资质|等级)认证'),
    '历史合同': re.compile(r'合同(?:关键页|复印件|扫描件)|有效合同|(?:类似|案例)(?:项目)?合同'),
    '设备清单': re.compile(r'设备清单'),
    '检测报告': re.compile(r'(?:检测|检验|测试)报告'),
    '工作经验证明': re.compile(r'(?:工作|任职|从业)经验证明|用户(?:出具的)?(?:书面)?证明'),
}
PROOF_TITLE = re.compile(r'(?:资格证书|资质证明|业绩证明|工作经验证明|证书清单|证明材料索引|'
                         r'合同关键页|案例合同|社保.{0,8}(?:证明|凭证)|(?:检测|检验|测试)报告)')
PROOF_GROUP_NAME = re.compile(r'(?:项目经理)?(?:资质|资格|业绩)证明|证书清单')
GENERIC_PROOF_GROUP = re.compile(r'(?:资质|资格|业绩)证明|(?:其他|相关|各类)?证明材料|证书清单|检测报告汇总')
PROOF_SUBMISSION_SCOPE = re.compile(r'复印件|扫描件|盖章|投标(?:时|截止|前)|已(?:有|取得)|提供既有|(?:得|扣)\d+(?:\.\d+)?分')
REPORT = re.compile(r'(?:检测|检验|测试)报告')
SCORED_PROOF = re.compile(r'(?:提供|提交|出具)[^。；\n]{0,40}(?:检测|检验|测试)报告')
DELIVERABLE_REPORT = re.compile(r'建成后|施工完成后|故障维修完成后|维修完成后|验收前|交付时|实施后|'
                                r'(?:编制|编写|撰写)(?:.{0,12})(?:检测|检验|测试|验收)?报告')
SUBMIT_OWN_DOCUMENT = re.compile(r'(?:须|应|需|必须|要求)(?:单独|另行)?(?:编制|编写|提交|提供)')
MIXED_MATERIAL = re.compile(r'(?:技术参数|技术指标|重要条款|核心条款|实质性要求|功能|性能|偏离).{0,12}'
                            r'(?:响应|说明|演示|[及与和](?:检测|检验|测试)报告)|响应及证明')
RATING_TAIL = re.compile(r'\s*[（(]\s*(?:(?:满分|共|最高|分值)\s*[：:]?\s*)?\d+(?:\.\d+)?\s*分\s*[）)]$')
INSTRUCTION_TAIL = re.compile(r'\s*[（(]\s*(?:(?:需|须|应)?(?:加盖|附)?公章|'
                              r'专项评分章节|评分项|填报栏目)\s*[）)]$')
PACKAGE_NUMBER = re.compile(r'(分包号|采购包号|包号|标段号):([^()\s、,;/]+)')
OBJECT_COLUMN = re.compile(r'(?:(?:采购)?标的|货物|产品|设备|系统|服务|模块|品目)名称')
FORM_TAIL = re.compile(r'(?:专项评分章节|评分项|填报栏目)')
SCORED_CLAUSES = {
    '人员兼职禁止声明': re.compile(r'不能(?:同时)?兼任|不得(?:同时)?兼任'),
    '人员兼任禁止声明': re.compile(r'不能(?:同时)?兼任|不得(?:同时)?兼任'),
    '证书唯一性声明': re.compile(r'同一.{0,30}证书.{0,18}不重复|证书.{0,18}不重复'),
    '证书不重复计分声明': re.compile(r'同一.{0,30}证书.{0,18}不重复|证书.{0,18}不重复'),
    '得分测算表': re.compile(r'每提前.{0,16}(?:得|加)\d+(?:\.\d+)?分'),
    '提前天数承诺及得分测算表': re.compile(r'每提前.{0,16}(?:得|加)\d+(?:\.\d+)?分'),
}


def key(title):
    return normalized(_title_parts(title)[1])


def administrative_submission(title):
    name = cleanup.ANNEX_TITLE.sub('', key(title))
    return bool(ADMIN_SUBMISSION.fullmatch(ADMIN_QUALIFIER.sub('', name)))


def notes_mention_technical_use(notes):
    return any(TECHNICAL_USE.search(note) for note in notes)


def classifications(outline, *, sequential=False):
    result, proof_branches = {}, set()
    for path, node in outline:
        title = normalized(node['ab_title']['match_title']) if 'ab_title' in node else key(path[-1])
        parent = node['parent_id']
        if sequential and administrative_submission(path[-1]):
            result[node['node_id']] = 'pure_admin'
        elif COMMERCIAL.fullmatch(title):
            result[node['node_id']] = 'admin'
        elif SUMMARY.fullmatch(title) and result.get(parent) == 'admin':
            result[node['node_id']] = 'shell'
        elif PROOF_GROUP.fullmatch(title) or parent in proof_branches and PROOF_LEAF.fullmatch(title):
            result[node['node_id']] = 'material'
            proof_branches.add(node['node_id'])
    return result


def tree_roots(nodes):
    children = {None: []}
    for row in nodes:
        node = Heading(row['title'])
        children[row['parent_id']].append(node)
        children[row['node_id']] = node.children
    return children[None]


def _proof_aliases(nodes, sources):
    """Allow a uniquely identified scoring object to use its qualified node title."""
    index = defaultdict(list)
    for path, _ in headings(nodes):
        name = re.split(r'[（(]', _title_parts(path[-1])[1], maxsplit=1)[0]
        index[label_key(name)].append(path)
    aliases = []
    for record in sources['B']:
        for subject in score_objects(record):
            paths = index.get(label_key(subject), [])
            if len(paths) == 1:
                aliases.append({'a_path': list(paths[0]), 'b_title': subject})
    return aliases


def plan_scope(nodes, sources, *, sequential=False, preserve_structure=(), deferred=()):
    outline = headings(nodes)
    classes = classifications(outline, sequential=sequential)
    edits, _, pending = cleanup.inspect(nodes, tree_roots(nodes), sources, _proof_aliases(nodes, sources),
                                        classifications=classes, preserve_structure=preserve_structure, deferred=deferred)
    paths = {node['node_id']: list(path) for path, node in outline}
    # Generic scope rules can act from the generated title alone. Where a
    # literal name occurs, include the original source IDs in the audit.
    for edit in edits:
        path = paths[edit['node_id']]
        title = key(path[-1])
        edit['evidence_ids'] = list(dict.fromkeys(
            row['evidence_id'] for records in sources.values() for row in records
            if len(title) >= 4 and title in normalized(row['text'])))
        if classification := classes.get(edit['node_id']):
            edit['classification'] = classification
    edited_structure = {edit['node_id'] for edit in edits if edit['action'] in {'remove', 'lift'}}
    return edits, [item for item in pending if item.get('node_id') not in edited_structure]


def retain_proofs(before, after, sources, edits):
    removed = [{'kind': 'material', 'path': path} for edit in edits
               for path in edit.get('material_paths', [])]
    if not removed:
        return [], []
    roots = tree_roots(after)
    records, pending = cleanup.material_requirements(roots, sources, _proof_aliases(after, sources), removed)
    paths = defaultdict(list)
    for path, node in headings(after):
        paths[tuple(path)].append(node['node_id'])
    retained = [{**row, 'node_id': paths[tuple(row['path'])][0]} for row in records]
    retained_paths = defaultdict(set)
    for row in retained:
        retained_paths[tuple(row['path'])].update(row['proofs'])
    # A generated composite label is not usually a literal source phrase.
    # Recover source clauses for its individually named proof types only when
    # both the original parent and the source subject identify one owner.
    old_paths = defaultdict(list)
    for path, node in headings(before):
        old_paths[path].append(node['node_id'])
    after_paths = {node['node_id']: path for path, node in headings(after)}
    owners_by_subject = defaultdict(list)
    for path in paths:
        owners_by_subject[OBJECT_SUFFIX.sub('', key(path[-1]))].append(path)
    unresolved = []
    for item in pending:
        path = tuple(item['path'])
        owner = next((after_paths[ids[0]] for i in range(len(path) - 1, 0, -1)
                      if len(ids := old_paths[path[:i]]) == 1 and ids[0] in after_paths), None)
        proof = key(path[-1]).removeprefix('附:')
        terms = {part for part in PROOF_SPLIT.split(proof) if len(part) >= 3}
        if named := NAMED_PROOF.fullmatch(proof):
            compatible = owners_by_subject[named[1]]
            if len(compatible) == 1:
                owner = compatible[0]
                terms = ({'检测报告', '技术白皮书'} if proof.endswith('检测/证明资料') else {'功能截图'})
        if not owner or len(paths[owner]) != 1:
            unresolved.append(item)
            continue
        subject = re.split(r'[（(]', _title_parts(owner[-1])[1], maxsplit=1)[0]
        subject_key = OBJECT_SUFFIX.sub('', normalized(subject))
        covered = set()
        hits = []
        if len(subject_key) >= 3:
            for category, pool in sources.items():
                for row in pool:
                    text = normalized(row['text'])
                    in_scope = (subject_key in text or any(
                        subject_key == normalized(part) for part in row['source']['section_path']))
                    if in_scope and cleanup.PROOF_SUBMISSION.search(text) and not cleanup.only_admin(
                            ' '.join([*row['context'], row['text']])):
                        match = {term for term in terms if term in text}
                        if match:
                            covered.update(match)
                            hits.append({**row, 'category': category, 'path': list(owner),
                                         'proofs': sorted(match), 'node_id': paths[owner][0]})
        retained.extend(hits)
        if path[-1] not in retained_paths[owner] and (not terms or terms - covered):
            unresolved.append({**item, 'unmatched_proof_terms': sorted(terms - covered)})
    unique = {(row['node_id'], row['category'], row['evidence_id'], tuple(row['proofs'])): row for row in retained}
    # Keep a scoring clause discoverable even when it cannot be attached to a
    # specific technical node on the current version.
    for item in unresolved:
        if marker := MARKED_PROOF.fullmatch(key(item['path'][-1])):
            candidates = [row['evidence_id'] for row in sources['B']
                          if marker[1] in row['text'] and re.search(r'检测报告|证明文件|证明材料', row['text'])]
            if candidates:
                item['candidate_evidence_ids'] = candidates
    return list(unique.values()), unresolved


def package_scope(*parts):
    text = normalized('/'.join(parts))
    result = set()
    for field, label in PACKAGE_NUMBER.findall(text):
        if not PACKAGE.fullmatch(label):
            kind = '标段' if field == '标段号' else '采购包'
            number = _number(label)
            result.add(f'{kind}{number if number is not None else label}')
    for match in PACKAGE.findall(text):
        kind = '标段' if '标段' in match else '采购包'
        if (number := _number(re.sub(r'第|采购包|包件|标段|包', '', match))) is not None:
            result.add(f'{kind}{number}')
    return result


def proof_terms(text):
    names = {name for name, pattern in PROOF_NAMES.items() if pattern.search(text)}
    if '合同' in text and re.search(r'类似项目业绩|采购类案例|合同签订', text):
        names.add('历史合同')
    if PROOF_GROUP_NAME.fullmatch(text):
        names.update({'历史合同', '工作经验证明'} if '业绩' in text else {'社保证明', '证书'})
    return names


def object_name(title):
    name = key(title).split('(')[0]
    if '项目经理' in name and PROOF_GROUP_NAME.fullmatch(name):
        return '项目经理'
    if name == '类似项目业绩':
        return '类似业绩'
    return re.sub(r'(?:技术响应|参数响应|响应|拟派|配置|计划|方案)$', '', name).removeprefix('拟派')


def table_objects(record):
    """Read explicit object names from a source row with aligned header cells."""
    if record['source'].get('row') is None:
        return set()
    cells = record['text'].split('|')
    return {object_name(cell.strip().splitlines()[0]) for header in record.get('context', ())
            if len(columns := header.split('|')) == len(cells)
            for column, cell in zip(columns, cells)
            if OBJECT_COLUMN.fullmatch(normalized(column)) and cell.strip()}


def related_requirement(node_key, path, records, *, proof=False, pattern=None):
    """Match a complete original record to this branch and its package."""
    owners = list(map(object_name, reversed(path[:-1])))
    scope = package_scope(*path)
    terms = proof_terms(node_key) if proof else set()
    parent_is_group = len(path) > 1 and GENERIC_PROOF_GROUP.fullmatch(key(path[-2]))
    hits = []
    for category, record in records:
        raw = '\n'.join(dict.fromkeys([record['text'], record.get('_score_continuation', {}).get('text', record['text'])]))
        text = normalized(raw)
        section = record['source'].get('section_path', [])
        source_scope = next((packages for part in [text, *reversed(section), *record.get('context', ())]
                             if (packages := package_scope(part))), set())
        if source_scope and not source_scope <= scope:
            continue
        exact = len(node_key) >= 4 and node_key in text
        record_terms = proof_terms(text) if proof else set()
        if proof:
            if cleanup.only_admin(' '.join([*record.get('context', ()), record['text']])):
                continue
            generic = bool(PROOF_GROUP_NAME.fullmatch(node_key))
            if not (exact or terms and (bool(terms & record_terms) if generic else terms <= record_terms)):
                continue
            if not cleanup.PROOF_SUBMISSION.search(text) and not (
                    '历史合同' in record_terms and '提供' in text):
                continue
            # Another product's row may mention the same feature and report.
            if (objects := table_objects(record)) and objects.isdisjoint(owners):
                continue
        elif not (pattern.search(text) if pattern else exact):
            continue
        section_names = {key(part) for part in section}
        subjects = {*score_objects(record), *record.get('context', ())} if category == 'B' else set()
        context = normalized(' '.join(subjects))
        rank = next((index for index, owner in enumerate(owners)
                     if len(owner) >= 3 and (owner in text or owner in section_names or owner in context)), len(owners))
        # A generic team row must not be reassigned to one particular member
        # merely because a higher ancestor has the same scoring label.
        if (rank < len(owners) and (rank == 0 or not proof or parent_is_group) or
                exact and not proof and not pattern):
            hits.append((rank, not exact, category, record))
    if not hits:
        return []
    closest = min(row[:2] for row in hits)
    return [(category, record) for rank, match, category, record in hits if (rank, match) == closest]


def requirement_text(record):
    context = [text for text in record.get('context', ()) if '|' not in text or
               re.search(r'适用|包件|采购包|标段|仅|限于|应当|否则', text)]
    return '\n'.join(dict.fromkeys([*context, record['text'],
                                   record.get('_score_continuation', {}).get('text', record['text'])]))


def prior_basis(row, requirements):
    notes = list(dict.fromkeys([*row.get('writing_basis', ()), *(requirement_text(item) for item in requirements)]))
    sources = list(dict.fromkeys([*row.get('writing_basis_sources', ()),
                                 *(item['evidence_id'] for item in requirements if item.get('evidence_id'))]))
    return notes, sources


def source_format_names(records):
    names = defaultdict(list)
    for record in records:
        section = record['source'].get('section_path', [])
        if not (FORMAT_SECTION.search('/'.join(section)) or
                any(cleanup.role(part) in {'technical_container', 'form'} for part in section)):
            continue
        for text in cleanup.attachment_lines(record['text']):
            title = text.strip().rstrip('；;')
            if 0 < len(title) <= 140 and not re.search(r'[。！？|]', title):
                _, bare = _title_parts(re.sub(r'^[※★▲]\s*', '', title))
                names[normalized(bare)].append((title, section, record['evidence_id']))
    return names


def title_cleanup(row, position, original_names, protected):
    raw = row['title']
    current = display_label(row)
    title = CONTROL.sub('', current).strip()
    metadata = dict(row.get('ab_title', {}))
    marker, remainder, _ = split_sequence(title)
    if marker:
        prefix = normalized(marker).rstrip('、.)')
        previous = metadata.get('source_sequence')
        expected = normalized(previous).rstrip('、.)') if previous else '.'.join(map(str, position))
        if re.fullmatch(r'\d+(?:\.\d+)+', prefix) and prefix == expected:
            title = remainder
            metadata.setdefault('source_sequence', marker)
    notes = []
    evidence = []
    if key(raw) not in original_names and not row.get('fixed_form_id'):
        if tail := RATING_TAIL.search(title) or INSTRUCTION_TAIL.search(title):
            clean = title[:tail.start()].strip()
            if clean and (not protected or key(clean) in original_names):
                label = tail[0].strip()[1:-1].strip()
                if not FORM_TAIL.fullmatch(label):
                    notes.append(label)
                    evidence.extend(item[2] for item in original_names.get(key(clean), ()))
                title = clean
    if metadata.get('attachment_reference'):
        cite = re.search(r'[（(][^（）()]{0,30}见\s*附件[^（）()]{1,30}[）)]\s*$', raw)
        if cite and cite[0] not in row.get('writing_basis', []):
            notes.append(cite[0].strip())
            if metadata.get('reference_evidence_id'):
                evidence.append(metadata['reference_evidence_id'])
    fields = {}
    if title and title != current:
        metadata.setdefault('original_title', raw)
        match_title = metadata.get('match_title', current)
        metadata.update(display_title=title, match_title=title if match_title == current else
                        CONTROL.sub('', match_title))
        fields['ab_title'] = metadata
    return fields, notes, evidence


def has_source_format(path, original_names):
    title = key(path[-1])
    name = title if title in original_names else INSTRUCTION_TAIL.sub('', title)
    scope = package_scope(*path)
    return any(not package_scope(source, *section) or package_scope(source, *section) <= scope
               for source, section, _ in original_names.get(name, ()))


def note_owner_matches(path, target, hits):
    """An intermediate proof group may be removed only when the owner still matches."""
    if not hits or target == path[-2]:
        return True
    subject = object_name(target)
    if len(subject) < 3:
        return False
    return all(subject in normalized(' '.join([
        record['text'], *record.get('context', ()), *record['source'].get('section_path', ())
    ])) for _, record in hits)


def scope_action(path, row, classification, notes, records):
    raw = CONTROL.sub('', _unwrap(row['title'])).strip()
    title = key(raw)
    plain = _title_parts(raw)[1].strip()
    body = plain.strip('[]【】')
    admin = (administrative_submission(raw) or PURE_COMMERCIAL.fullmatch(title)
             or COMMERCIAL.fullmatch(title) or cleanup.role(raw) == 'nontechnical')
    if admin:
        hits = related_requirement(title, path, records)
        if notes_mention_technical_use(notes) or any(cleanup.DUAL_USE_TEXT.search(normalized(record['text']))
                                                      for _, record in hits):
            return None, '商务手续可能同时承载技术要求', hits
        return ('admin', [], hits), None, []
    if PLACEHOLDER.search(title):
        if EXAMPLE_OBJECT.search(title):
            named = INSTRUCTION_TAIL.sub('', re.sub(r'\s*[（(](?:预留位置|示例\d*)[）)]$', '', raw))
            if named != raw and not PLACEHOLDER.search(key(named)):
                hits = related_requirement(key(named), path, records)
                if any(SUBMIT_OWN_DOCUMENT.search(record['text']) for _, record in hits):
                    return None, '占位标题可能对应原文指定提交件', hits
        requirements = [body] if PLACEHOLDER_OBLIGATION.search(body) else []
        return ('placeholder', requirements, []), None, []
    if DECLARATION.fullmatch(body):
        return ('draft_statement', [], []), None, []
    if ARCHIVED_NOTE.fullmatch(title):
        return ('draft_statement', [], []), None, []
    if note := NOTE_LABEL.fullmatch(body):
        if note[1] in {'备注', '说明', '注'} and re.search(r'(?:机制|方案|计划|工艺|设计)$', note[2]):
            return None, '说明标题可能包含独立技术主题', []
        text = body if note[1] in {'格式建议', '内容指引', '分值', '评分档次'} else note[2]
        return ('note', [text], []), None, []
    if NOTE_CONTAINER.fullmatch(title) or (plain.startswith('|') and plain.count('|') >= 3):
        return ('note', [plain] if plain.startswith('|') else [], []), None, []
    if cleanup.DETAIL.fullmatch(title) or FIELD.fullmatch(title):
        if len(path) > 1 and (cleanup.role(path[-2]) == 'form' or PROOF_TITLE.search(key(path[-2]))):
            return ('note', [plain], []), None, []
    if title in SCORED_CLAUSES or DIMENSION.fullmatch(title):
        hits = related_requirement(title, path, [(c, r) for c, r in records if c == 'B'],
                                   pattern=SCORED_CLAUSES.get(title))
        if not hits and '测算表' in title and len(path) > 1 and re.search(r'进度|实施周期', path[-2]):
            hits = related_requirement(title, (*path[:-2], '实施周期', path[-1]),
                                       [(c, r) for c, r in records if c == 'B'], pattern=SCORED_CLAUSES[title])
        if any(SUBMIT_OWN_DOCUMENT.search(record['text']) and title in normalized(record['text']) for _, record in hits):
            return None, None, []
        if hits and not row.get('dimension'):
            return ('note', [], hits), None, []
        return None, '评分条件的承接对象需要核对' if not row.get('dimension') else None, hits
    if (classification == 'material' or PROOF_TITLE.search(title) or cleanup.material_only(raw)):
        if MIXED_MATERIAL.search(title):
            return None, '技术主题与佐证材料混合，保留独立作答位置', []
        if cleanup.WRITE_DELIVERABLE.search(title) and not title.startswith(('附:', '社保证明:')):
            return None, None, []
        hits = related_requirement(title, path, records, proof=True)
        supplied = [(category, record) for category, record in hits if
                    PROOF_SUBMISSION_SCOPE.search(normalized(record['text'])) or
                    category == 'B' and (not REPORT.search(title) or SCORED_PROOF.search(record['text']))]
        deliverable = any(DELIVERABLE_REPORT.search(record['text']) for _, record in hits)
        if supplied and not deliverable:
            return ('material', [], supplied), None, []
        if not deliverable or supplied:
            return None, '证明用途或原文归属尚未确认', hits
    return None, None, []


def check_scope(nodes, sources, existing_requirements=()):
    """Plan reference-route scope checks and preserve obligations in the same edit."""
    outline = headings(nodes)
    if not outline:
        return [], [], [], [], [], []
    by_id = {row['node_id']: row for _, row in outline}
    paths = {row['node_id']: path for path, row in outline}
    records = [(category, record) for category, group in sources.items() for record in group]
    a_records = sources.get('A', [])
    original_names = source_format_names(a_records)
    protected, historical, positions, forms = set(), defaultdict(list), {None: ()}, set()
    for item in existing_requirements:
        historical[item['node_id']].append(item)
    for path, row in outline:
        node_id, parent = row['node_id'], row['parent_id']
        positions[node_id] = (*positions[parent], row['order'])
        title = key(path[-1])
        if row.get('independent_form') or row.get('fixed_form_id') or cleanup.is_form(path[-1], a_records):
            forms.add(node_id)
        if row.get('format_specified') or row.get('ab_title', {}).get('formal_attachment') or node_id in forms:
            protected.add(node_id)
        elif has_source_format(path, original_names):
            business = administrative_submission(path[-1]) or PURE_COMMERCIAL.fullmatch(title)
            role = cleanup.role(path[-1])
            if not business and role not in {'shell', 'nontechnical'}:
                if role != 'technical_container' or any(
                        raw != _title_parts(raw)[1] for raw, _, _ in original_names[title]):
                    protected.add(node_id)
        if parent in forms and cleanup.original_form_field(by_id[parent]['title'], row['title'], a_records):
            protected.add(node_id)

    classification = classifications(outline, sequential=True)
    decisions, pending, title_changes, holds = {}, [], {}, {}
    # Identify the role and possible original clause before planning edits.
    for path, row in outline:
        node_id = row['node_id']
        notes, _ = prior_basis(row, historical[node_id])
        if node_id not in protected:
            decision, reason, hits = scope_action(path, row, classification.get(node_id), notes, records)
            if decision:
                decisions[node_id] = decision
            elif reason:
                holds[node_id] = {'node_id': node_id, 'path': list(path), 'reason': reason,
                                  'candidate_evidence_ids': [record['evidence_id'] for _, record in hits]}
        fields, title_notes, evidence = title_cleanup(row, positions[node_id], original_names, node_id in protected)
        if fields or title_notes:
            title_changes[node_id] = fields, title_notes, evidence

    example_branch = set()
    for path, row in outline:
        node_id = row['node_id']
        decision = decisions.get(node_id)
        if decision and decision[0] == 'placeholder' and EXAMPLE_OBJECT.search(key(path[-1])):
            example_branch.add(node_id)
        elif (row['parent_id'] in example_branch and node_id not in protected and node_id not in holds and
              EXAMPLE_DETAIL.fullmatch(key(path[-1])) and not prior_basis(row, historical[node_id])[0]):
            if not related_requirement(key(path[-1]), path, records):
                decisions.setdefault(node_id, ('placeholder', [], []))
                example_branch.add(node_id)

    # Keep pending nodes visible to the shared planner, including in mixed parents.
    preserve = protected | set(holds) | {
        row['node_id'] for _, row in outline if row['node_id'] not in decisions and (
            row.get('writing_basis') or historical[row['node_id']])}
    edits, shared_pending = plan_scope(nodes, sources, sequential=True, preserve_structure=preserve, deferred=decisions)
    pending.extend(holds.values())
    projected, _, _ = DirectoryHistory.preview_edits(nodes, edits)
    retained, missing = retain_proofs(nodes, projected, sources, edits)
    while missing:
        cut_by_path = {tuple(path): edit['node_id'] for edit in edits for path in edit.get('material_paths', ())}
        affected = {cut_by_path.get(tuple(item['path'])) for item in missing}
        edits = [edit for edit in edits if edit['action'] != 'remove' or edit['node_id'] not in affected]
        nodes_by_path = defaultdict(list)
        for node_id, path in paths.items():
            nodes_by_path[path].append(node_id)
        pending.extend({**item, 'node_id': node_id} for item in missing
                       for node_id in nodes_by_path[tuple(item['path'])])
        projected, _, _ = DirectoryHistory.preview_edits(nodes, edits)
        retained, missing = retain_proofs(nodes, projected, sources, edits)
    for item in retained:
        historical[item['node_id']].append(item)
    surviving = {row['node_id']: row for row in projected}
    projected_children = defaultdict(list)
    for row in projected:
        projected_children[row['parent_id']].append(row['node_id'])

    def pending_cut(node_id, reason, evidence=(), owners=()):
        pending.append({'node_id': node_id, 'path': list(paths[node_id]), 'reason': reason,
                        'candidate_evidence_ids': list(dict.fromkeys(evidence)),
                        'candidate_node_ids': list(owners)})

    # Only cut a complete branch once every descendant has a compatible decision.
    removable = set()
    for path, row in reversed(outline):
        node_id = row['node_id']
        if node_id not in surviving or node_id not in decisions:
            continue
        if any(child not in removable for child in projected_children[node_id]):
            pending_cut(node_id, '存在应保留或尚未确认的子项')
            continue
        removable.add(node_id)

    # The nearest surviving ancestor must be an actual owner. Re-resolve after
    # a blocked cut because it can stop a parent from being removable.
    assignments = {}
    while True:
        assignments.clear()
        blocked = []
        for node_id, (kind, notes, hits) in decisions.items():
            if node_id not in removable or (kind in {'admin', 'draft_statement'} and not historical[node_id]):
                continue
            if not (notes or hits or prior_basis(by_id[node_id], historical[node_id])[0]):
                continue
            parent = surviving[node_id]['parent_id']
            while parent in removable:
                parent = surviving[parent]['parent_id']
            owner = by_id.get(parent)
            if (owner and not owner.get('hide_in_directory') and parent not in decisions and parent not in holds and
                    (parent in protected or cleanup.role(owner['title']) not in {
                        'shell', 'nontechnical', 'technical_container'}) and
                    note_owner_matches(paths[node_id], owner['title'], hits) and
                    package_scope(*paths[node_id]) == package_scope(*paths[parent])):
                assignments[node_id] = parent
            else:
                pending_cut(node_id, '有用信息没有唯一且会保留的承接栏目',
                            [record['evidence_id'] for _, record in hits], [parent] if parent else [])
                blocked.append(node_id)
        if not blocked:
            break
        for node_id in blocked:
            while node_id in removable:
                removable.remove(node_id)
                node_id = surviving[node_id]['parent_id']

    if not (surviving.keys() - removable):
        for node_id in removable:
            pending_cut(node_id, '清理会留下空目录')
        removable.clear()
        assignments.clear()

    edits = [edit for edit in edits if edit['node_id'] not in removable]
    for node_id in decisions:
        if node_id in removable and surviving[node_id]['parent_id'] not in removable:
            kind = decisions[node_id][0]
            edits.append({'node_id': node_id, 'action': 'remove', 'classification': kind,
                          'reason': {'admin': '明确的商务或通用手续', 'placeholder': '可确认的示例或占位',
                                     'note': '说明或评分依据随所属栏目保存', 'material': '已有材料的提交义务随所属栏目保存',
                                     'draft_statement': '草稿中的正文式表态'}[kind],
                          'evidence_ids': list(dict.fromkeys(record['evidence_id']
                              for _, record in decisions[node_id][2]))})
    projected, _, _ = DirectoryHistory.preview_edits(nodes, edits)
    after = {row['node_id']: row for row in projected}
    after_paths = {row['node_id']: path for path, row in headings(projected)}
    by_parent_titles = Counter((row['parent_id'], normalized(display_label(row))) for row in projected)
    retained = [row for row in retained if row['node_id'] in after]
    transfers, archived = [], []
    annotations = {edit['node_id']: edit for edit in edits if edit['action'] == 'annotate'}

    def annotate(node_id, fields, evidence=()):
        edit = annotations.get(node_id)
        if edit is None:
            edit = {'node_id': node_id, 'action': 'annotate', 'fields': {}, 'evidence_ids': []}
            annotations[node_id] = edit
            edits.append(edit)
        edit['fields'].update(fields)
        edit['evidence_ids'] = list(dict.fromkeys([*edit['evidence_ids'], *evidence]))

    def add_notes(node_id, text, source_ids):
        row = after[node_id]
        active = annotations.get(node_id, {}).get('fields', {})
        notes = list(dict.fromkeys([*row.get('writing_basis', ()), *active.get('writing_basis', ()), *text]))
        evidence = list(dict.fromkeys([*row.get('writing_basis_sources', ()),
                                       *active.get('writing_basis_sources', ()), *source_ids]))
        if notes != row.get('writing_basis', []) or evidence != row.get('writing_basis_sources', []):
            annotate(node_id, {'writing_basis': notes, 'writing_basis_sources': evidence},
                     [item for item in source_ids if item.startswith('ev_')])

    for path, row in outline:
        node_id = row['node_id']
        if node_id in after and node_id in title_changes:
            fields, notes, evidence = title_changes[node_id]
            title = fields.get('ab_title', {}).get('display_title')
            parent = after[node_id]['parent_id']
            if title and (old := normalized(display_label(after[node_id]))) != (new := normalized(title)):
                if by_parent_titles[parent, new]:
                    pending_cut(node_id, '整理标题后会出现同级重名')
                    continue
                by_parent_titles[parent, old] -= 1
                by_parent_titles[parent, new] += 1
            if fields:
                annotate(node_id, fields, evidence)
            if notes:
                add_notes(node_id, notes, evidence)
        if node_id not in removable:
            continue
        kind, notes, hits = decisions[node_id]
        existing, source_ids = prior_basis(row, historical[node_id])
        own = list(dict.fromkeys([*notes, *existing]))
        target = assignments.get(node_id)
        if kind in {'admin', 'draft_statement'} and target is None:
            archived.append({'node_id': node_id, 'path': list(path), 'title': row['title'],
                             'classification': kind, 'writing_basis': own, 'writing_basis_sources': source_ids,
                             'evidence_ids': [record['evidence_id'] for _, record in hits]})
        elif target in after:
            if kind == 'material':
                retained.extend({**record, 'category': category, 'path': list(after_paths[target]),
                                 'proofs': [row['title']], 'node_id': target} for category, record in hits)
            source_ids.extend(record['evidence_id'] for _, record in hits)
            text = list(dict.fromkeys([*(requirement_text(record) for _, record in hits), *own]))
            add_notes(target, text, source_ids)
            transfers.append({'source_node_id': node_id, 'target_node_id': target, 'path': list(after_paths[target]),
                              'writing_basis': text, 'writing_basis_sources': list(dict.fromkeys(source_ids))})
    for row in retained:
        add_notes(row['node_id'], [requirement_text(row)], [row['evidence_id']])
    retained = list({(row['node_id'], row['evidence_id'], row['text']): row for row in retained}.values())
    pending.extend(item for item in shared_pending if item.get('node_id') not in holds)
    pending = [item for item in pending if not item.get('node_id') or item['node_id'] in after]
    pending = list({(item.get('node_id'), item['reason']): item for item in pending}.values())
    return edits, pending, retained, [], transfers, archived
