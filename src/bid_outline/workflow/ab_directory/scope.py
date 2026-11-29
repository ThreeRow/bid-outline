"""Clean the adopted technical writing tree and retain the original proof obligations."""
from collections import defaultdict
import re

from bid_outline.model.directory_labels import label_key, normalized
from bid_outline.model.markdown_writeup import headings
from bid_outline.model.text_directory import Heading
from bid_outline.workflow import directory_cleanup as cleanup
from bid_outline.workflow.stage4_evidence import score_objects

from .structure import _title_parts


COMMERCIAL = re.compile(
    r'(?:商务(?:响应|条款|要求|条件)(?:与合规性说明|说明|汇总)?|'
    r'(?:报价|限价)(?:唯一性与限价)?(?:符合性|说明|要求|承诺|响应)?|'
    r'(?:合同)?(?:支付|付款)(?:条件|方式|安排)?(?:响应|说明|配合)?|'
    r'验收合格后支付\d+(?:\.\d+)?%货款配合|'
    r'(?:履约|投标)保证金(?:与分包限制|缴纳|说明|声明)?|'
    r'不缴纳(?:履约|投标)?保证金声明|禁止非主体关键工作分包声明)')
SUMMARY = re.compile(r'交付与支付条件响应|实质性要求响应汇总')
PROOF_GROUP = re.compile(r'(?:关键)?(?:技术参数|技术指标|关键条款)证明材料(?:[（(][^（）()]{1,40}[）)])?')
PROOF_LEAF = re.compile(r'(?:[★▲]号条款.{0,8}证明材料|(?:第三方)?检测报告及技术白皮书|'
                        r'功能截图|.{1,35}(?:检测/证明资料|功能截图))')
PROOF_SPLIT = re.compile(r'[、,，/／]|以及|及')
NAMED_PROOF = re.compile(r'(.{3,36}?)(?:检测/证明资料|功能截图)$')
OBJECT_SUFFIX = re.compile(r'(?:技术参数|技术指标|参数)?响应$')
MARKED_PROOF = re.compile(r'([★▲])号条款.{0,8}证明材料')


def key(title):
    return normalized(_title_parts(title)[1])


def classifications(outline):
    result, proof_branches = {}, set()
    for path, node in outline:
        title = normalized(node['ab_title']['match_title']) if 'ab_title' in node else key(path[-1])
        parent = node['parent_id']
        if COMMERCIAL.fullmatch(title):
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


def plan_scope(nodes, sources):
    outline = headings(nodes)
    classes = classifications(outline)
    edits, _, pending = cleanup.inspect(nodes, tree_roots(nodes), sources, _proof_aliases(nodes, sources),
                                        classifications=classes)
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
