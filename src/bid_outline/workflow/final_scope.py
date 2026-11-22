"""Terminal tree inspection; no proposal can rewrite the adopted directory."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re

from bid_outline.model.directory_labels import label_key, normalized, semantic_key, title_notes
from .framework_support import DOCUMENT_ROOT, NUMBERED, role
from .stage4_evidence import proof_requirements, score_objects, supplement


TASK = 'G09-SCOPE'
PROMPT = Path(__file__).parents[1] / 'model/prompts/text' / f'{TASK}.txt'
APPROVAL = PROMPT.with_name(f'{TASK}_approved.json')
MAX_BATCHES = 2
ADMIN = re.compile(r'(?:附件[一二三四五六七八九十]+[、:：.]\s*)?(?:资格(?:性)?(?:和符合性)?(?:检查|审查)(?:响应)?(?:对照?表|对表)?|'
                   r'(?:企业|供应商|投标人)(?:营业执照|财务状况报告)|投标保证金(?:与签署盖章)?|'
                   r'投标保证金缴纳(?:凭证|情况|证明)|投标文件签署与盖章|签署盖章要求|(?:法定代表人|法人代表)授权(?:委托)?书|'
                   r'法人或其他组织的营业执照(?:等证明文件)?|投标承诺函|无重大违法记录声明|政府采购政策)')
CONTEXTUAL = re.compile(r'合计(?:金额)?|小计|备注|单价|总价|投标保证金缴纳证明|签字盖章|签署盖章要求')
SUSPECT = re.compile(r'资格|资质|证书|证明|授权|承诺|报价|商务|签署|盖章|信用|政府采购政策|业绩|附件|其他(?:相关)?(?:文件|资料|材料)')
MATERIAL = re.compile(r'(?:营业执照|[\w/·-]{0,70}?(?:证书|检测报告|检验报告|测试报告|审计报告|授权书|授权函|社保缴纳证明|验收记录))'
                      r'(?:复印件|扫描件|原件)?')
MATERIAL_PAIR = re.compile(r'(.{2,55}?(?:证书|报告|证明|授权书)(?:复印件|扫描件|原件)?)(?:及|和|与|、)(.+)')
DETAIL = re.compile(r'(?:证书|报告|文件|材料)(?:编号|签发日期|出具日期|签发机构|结论|有效期|页码|签章)'
                    r'|签发日期|出具日期|签发机构|报告结论|证书有效期')
MATERIAL_SUFFIX = re.compile(r'\((?:原件|复印件|扫描件|加盖公章|复印件加盖公章|扫描件加盖公章|如需|如适用|如有|[^()]{0,14}(?:级|星)及以上)\)$')
REFERENCE = re.compile(r'\((?:格式)?见附件[\d一二三四五六七八九十-]+\)$')
ONLY_ADMIN = re.compile(r'(?:仅|只)(?:为|用于|作为|作|供)(?:一般|通用)?(?:资格(?:性)?(?:审查|审核|检查|核验)|符合性(?:审查|检查)|开标手续|投标手续|商务(?:审查|评分)|报价核验)|不(?:计入|纳入|属于)技术(?:标|部分|评分)|无需在技术(?:标|部分)提交')
DUAL_USE_TEXT = re.compile(r'不(?:仅|只)|并非|并(?:用于|作为|计入)|同时(?:用于|作为|计入)|另(?:用于|计入)|还(?:用于|作为)|也(?:用于|作为)|但.{0,18}技术')
SUBMISSION = re.compile(r'提交|提供|附上|出具|响应|证明|证书|检测报告|授权书')
TECH_CONTEXT = re.compile(r'技术|设备|产品|履约|项目(?:经理|团队|人员)|检测|实施|验收|配置|服务')


def approved():
    try:
        return json.loads(APPROVAL.read_text(encoding='utf-8')) == {PROMPT.name: sha256(PROMPT.read_bytes()).hexdigest()}
    except (ValueError, OSError):
        return False


def _purpose(title):
    return REFERENCE.sub('', label_key(title))


def _material_name(title):
    key = MATERIAL_SUFFIX.sub('', _purpose(title))
    if pair := MATERIAL_PAIR.fullmatch(key):
        return bool(MATERIAL.fullmatch(pair[1]) and MATERIAL.fullmatch(pair[2]))
    return bool(MATERIAL.fullmatch(key))


def _only_admin(text):
    value = normalized(text)
    return bool(ONLY_ADMIN.search(value) and not DUAL_USE_TEXT.search(value))


def inspect(nodes, roots, sources, correspondences, judgments=None):
    """Return ID-based edits, focused candidates and unresolved decisions for one version."""
    judgments = judgments or {}
    children, info, by_key = defaultdict(list), {}, defaultdict(list)
    for node in nodes:
        children[node['parent_id']].append(node)
    for siblings in children.values():
        siblings.sort(key=lambda n: n['order'])

    def collect(parent=None, path=(), inside_form=False):
        for node in children[parent]:
            node_id, title = node['node_id'], node['title']
            path_now = (*path, title)
            kind = role(title)
            info[node_id] = {'node': node, 'path': path_now, 'kind': kind, 'form_child': inside_form,
                             'records': [], 'protected': [], 'positive': []}
            by_key[_purpose(title)].append(node_id)
            collect(node_id, path_now, inside_form or kind == 'form')
    collect()
    by_path = defaultdict(list)
    for node_id, entry in info.items():
        by_path[entry['path']].append(node_id)
    aliases = defaultdict(set)
    for entry in correspondences:
        aliases[label_key(entry['b_title'])].add(tuple(entry['a_path']))
    for record in sources.get('B', []):
        for subject in score_objects(record):
            ids = set(by_key.get(label_key(subject), ()))
            ids.update(n for path in aliases[label_key(subject)] for n in by_path[path])
            if len(ids) == 1:
                entry = info[next(iter(ids))]
                entry['records'].append(('B', record))
                if entry['kind'] != 'nontechnical' and not ADMIN.fullmatch(_purpose(entry['path'][-1])):
                    entry['positive'].append('B 有可唯一定位的评分对象')
    b_records = {(record['text'], json.dumps(record['source'], sort_keys=True)): record
                 for record in sources.get('B', [])}
    for proof in proof_requirements(roots, sources.get('B', []), correspondences):
        owner = proof['path']
        if not owner or len(by_path[tuple(owner)]) != 1:
            continue
        matches = [i for i in by_key.get(label_key(proof['proof']), ()) if len(info[i]['path']) > len(owner)
                   and info[i]['path'][:len(owner)] == tuple(owner)]
        if len(matches) == 1:
            entry = info[matches[0]]
            entry['positive'].append('B 评分证明具有明确归属')
            entry['records'].append(('B', b_records[proof['quote'], json.dumps(proof['source'], sort_keys=True)]))

    # Look up source records once per distinct title; keep complete records and shared conditions.
    for key, ids in by_key.items():
        if not key or not (SUSPECT.search(key) or _material_name(key) or DETAIL.fullmatch(key) or
                           any(info[i]['kind'] == 'nontechnical' for i in ids)):
            continue
        for category in ('A', 'C'):
            for record in sources.get(category, []):
                if key not in (record.get('_search') or normalized(record['text'])):
                    continue
                for node_id in ids:
                    entry = info[node_id]
                    entry['records'].append((category, record))
                    section = record['source'].get('section_path', [])
                    scope = any(role(NUMBERED.sub('', p)) in {'technical', 'technical_container'} for p in section)
                    if category == 'A' and len(ids) == 1 and scope and any(
                            _purpose(NUMBERED.sub('', line.strip())) == key for line in record['text'].splitlines()):
                        entry['protected'].append('A 技术章节原文明列此栏目')
                    if (category == 'C' and len(ids) == 1 and SUBMISSION.search(record['text']) and
                            not _only_admin(record['text']) and (scope or (not (entry['kind'] == 'nontechnical' or
                                ADMIN.fullmatch(key)) and any(TECH_CONTEXT.search(p) for p in entry['path'][:-1])))):
                        entry['positive'].append('C 技术响应原文明确提及')

    for entry in info.values():
        node = entry['node']
        strong = [r for r in node.get('format_evidence', []) if r.get('structure') in {'explicit_peers', 'section_list'} or
                  any(role(NUMBERED.sub('', p)) == 'technical_container' for p in r.get('path', [])[:-1]) or
                  any(role(NUMBERED.sub('', p)) == 'technical_container'
                      for hit in r.get('sources', []) for p in hit.get('section_path', []))]
        if strong:
            entry['protected'].append('A 明确指定在技术部分内的栏目')
        if entry['kind'] == 'form' or entry['form_child']:
            entry['protected'].append('独立技术表单或其原有细目')
        if node.get('format_specified') and not strong and entry['kind'] not in {'nontechnical', 'shell'} and not ADMIN.fullmatch(_purpose(node['title'])):
            # Weakly bound format is not proof of technical scope, but requires review before rewriting it.
            entry['protected'].append('存在格式绑定，未确认可改动')

    candidates, edits, pending = [], [], []

    def visit(parent=None, inherited_admin=False):
        outcomes = []
        for node in children[parent]:
            node_id, title = node['node_id'], node['title']
            entry = info[node_id]
            key = _purpose(title)
            protected = bool(entry['protected'] or entry['positive'])
            admin = entry['kind'] == 'nontechnical' or bool(ADMIN.fullmatch(key))
            technical = entry['kind'] in {'technical', 'form', 'technical_container'}
            contextual = inherited_admin and bool(CONTEXTUAL.fullmatch(key))
            document_shell = bool(DOCUMENT_ROOT.fullmatch(label_key(title))) and parent is None
            shell = not protected and (entry['kind'] == 'shell' or document_shell)
            child_outcomes = visit(node_id, (admin or contextual) and not protected and key != '政府采购政策')
            all_admin = all(child['delete'] for child in child_outcomes)
            lost = admin or contextual
            decision = judgments.get(node_id)
            if decision and decision['decision'] == 'delete' and not technical:
                lost = True
            if decision and decision['decision'] in {'keep', 'pending'}:
                lost = False
            remove = not protected and all_admin and (lost or (shell and bool(child_outcomes)))
            if remove:
                # Stage 1 discovers only unresolved nodes. Discard decisions below an accepted cut later.
                outcomes.append({'delete': True, 'node': node, 'reason': (decision or {}).get('reason') or
                                 ('仅包含已确认非技术项的外壳' if shell else '明确的通用投标手续')})
                continue
            if not protected and not shell and not contextual and (admin and not all_admin or
                    (SUSPECT.search(key) and (not technical or bool(re.search(r'资格|商务|报价|签署|盖章', key)))) or
                    (inherited_admin and not technical)):
                # Exact material matches without positive evidence still can be judged for scope.
                if not decision:
                    records = entry['records']
                    candidates.append({'node_id': node_id, 'path': list(entry['path']),
                                       'children': [n['title'] for n in children[node_id]],
                                       'can_delete': all_admin and not technical and len(by_key[key]) == 1,
                                       'records': [{'category': cat, **{k: v for k, v in rec.items() if k != '_search'}}
                                                   for cat, rec in records]})
                elif decision['decision'] != 'keep':
                    pending.append({'node_id': node_id, 'path': list(entry['path']), 'reason': decision['reason']})
            outcomes.append({'delete': False, 'node': node, 'children': child_outcomes,
                             'lift': shell and bool(child_outcomes) and not all_admin})
        return outcomes

    forest = visit()
    for candidate in candidates:
        pending.append({'node_id': candidate['node_id'], 'path': candidate['path'], 'reason': '非技术范围尚未确认，原位保留'})
    if forest and all(item['delete'] for item in forest):
        pending.append({'reason': '清理会留下空目录，保留清理前草稿'})
        return [], candidates, pending

    def compile_level(group):
        survivors = [item for item in group if not item['delete']]
        # Choose lifts conservatively: even notes/conditions must not make otherwise identical titles collapse.
        possible = Counter(semantic_key(item['node']['title']) for item in survivors)
        for item in survivors:
            if item['lift']:
                possible.update(semantic_key(x['node']['title']) for x in item['children'] if not x['delete'])
        for item in group:
            node = item['node']
            node_id = node['node_id']
            if item['delete']:
                edits.append({'node_id': node_id, 'action': 'remove', 'reason': item['reason']})
                continue
            inner = item['children']
            if item['lift']:
                if any(possible[semantic_key(x['node']['title'])] > 1 for x in inner if not x['delete']):
                    pending.append({'node_id': node_id, 'path': list(info[node_id]['path']), 'reason': '提升后同级标题冲突'})
                else:
                    edits.append({'node_id': node_id, 'action': 'lift', 'reason': '已识别的目录或投标文件外壳'})
                    # Nested lifts could collide with nodes outside the original shell.
                    for child in inner:
                        if child.get('lift'):
                            child['lift'] = False
                            pending.append({'node_id': child['node']['node_id'], 'reason': '嵌套外壳保留，避免跨层标题冲突'})
                    compile_level(inner)
                    continue
            entry = info[node_id]
            annotations = {}
            if _material_name(node['title']) and not re.search(
                    r'方案|机制|编制|撰写', _purpose(node['title'])):
                refs = [rec['source'] for _, rec in entry['records']]
                annotations['material_requirement'] = {'kind': 'real_material_required', 'original_title': node['title'],
                    'basis': '原文关联' if refs else '材料名称', 'evidence': refs}
                if not entry['form_child']:
                    for child in inner:
                        child_node = child['node']
                        child_info = info[child_node['node_id']]
                        if (not child['delete'] and not child['children'] and not child_info['protected'] and
                                not child_info['positive'] and not child_info['records'] and DETAIL.fullmatch(_purpose(child_node['title']))):
                            child['hide'] = True
            if item.get('hide'):
                annotations['hide_in_directory'] = True
            if annotations:
                edits.append({'node_id': node_id, 'action': 'annotate', 'fields': annotations})
            compile_level(inner)
    compile_level(forest)
    return edits, candidates, pending


def presentation_edits(nodes):
    return [{'node_id': node['node_id'], 'action': 'annotate', 'fields': meta}
            for node in nodes if (meta := title_notes(node['title']))]


def material(group):
    return '\n\n'.join(f"候选 {i}：{' / '.join(candidate['path'])}\n"
                       f"直接子项：{'；'.join(candidate['children']) or '无'}\n"
                       f"允许建议删除整支：{'是' if candidate['can_delete'] else '否'}\n依据：\n" +
                       ('\n\n'.join(f"依据 {j}（{record['category']}）：\n{supplement([record])}"
                                  for j, record in enumerate(candidate['records'], 1)) or '无关联原文')
                       for i, candidate in group)


def parse_judgments(text, group):
    decisions, invalid = {}, set()
    indexed = dict(group)
    for line in filter(str.strip, text.splitlines()):
        match = re.fullmatch(r'\s*(\d+)\s*[:：]\s*(保留|删除|待核)\s*[:：]\s*(.+?)\s*', line)
        index = re.match(r'\s*(\d+)\s*[:：]', line)
        i = int(index[1]) if index else None
        if not match or i not in indexed or i in decisions:
            invalid.add(i)
            continue
        candidate, choice, reason = indexed[i], match[2], match[3]
        if choice == '删除':
            quote = re.fullmatch(r'依据\s*(\d+)\s*[，,:：]\s*(.{2,})', reason)
            if not candidate['can_delete'] or not quote or not (0 < int(quote[1]) <= len(candidate['records'])):
                invalid.add(i)
                continue
            rec = candidate['records'][int(quote[1]) - 1]
            # Deletion requires an exact quote from this full record; shared context alone is insufficient.
            verbatim = quote[2].strip('「」“”')
            if (verbatim not in rec['text'] or rec['category'] == 'C' or not _only_admin(verbatim) or
                    not _only_admin('\n'.join([*rec['context'], rec['text']]))):
                invalid.add(i)
                continue
        decisions[i] = {'decision': {'保留': 'keep', '删除': 'delete', '待核': 'pending'}[choice], 'reason': reason}
    return {indexed[i]['node_id']: result for i, result in decisions.items() if i not in invalid}
