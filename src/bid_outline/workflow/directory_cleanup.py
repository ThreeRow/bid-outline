"""Program decisions for cleaning technical directories before C generation."""
from collections import Counter, defaultdict
from dataclasses import replace
import json
import re

from bid_outline.model.directory_labels import (
    MATERIAL_SUFFIX, fields, label_key, material_name, normalized, semantic_key,
    without_attachment_reference,
)
from bid_outline.model.text_directory import Heading, paths
from .stage4_evidence import proof_requirements, score_objects


SHELL = re.compile(r'(?:(?:投标文件|响应文件|技术标|技术部分|技术文件)?目录|附件)')
DOCUMENT_ROOT = re.compile(r'(?:[\u4e00-\u9fff]{2,20}(?:政府)?采购)?(?:投标文件|(?:竞争性磋商|竞争性谈判|询价)?响应文件)(?:\((?:技术商务|商务技术|技术)部分\))?|投标文件的?组成')
ANNEX_LABEL = re.compile(r'^附件[一二三四五六七八九十百]+[、.:：]\s*')
ANNEX_TITLE = re.compile(r'^附件\s*(?:\d+(?:\s*[-－—–.]\s*\d+)*|[一二三四五六七八九十百]+)\s*[、.．:：]?\s*(?=\D)')
CONTAINER = re.compile(r'技术(?:标部分|标文件|部分|标|文件|响应文件|响应部分)')
DIVISION = re.compile(r'(?:(?:投标|响应)文件(?:的)?)?技术(?:标部分|标文件|部分|标|文件|响应文件|响应部分)|(?:技术商务|商务技术)(?:标|部分|文件)')
NONTECH = re.compile(r'投标函|响应函|开标(?:\(报价\))?一览表|(?:投标|响应)?(?:分项|明细)?报价(?:明细|一览)?表|'
    r'投标货物[/／]服务数量[、,]价格表|'
    r'工程量清单报价表|投标保证金|(?:普通|一般)?资格证明(?:文件)?|营业执照|'
    r'(?:法人|法定代表人)(?:\(或单位负责人\))?授权书|商务(?:要求|条款|条件)?(?:响应及偏离|响应|偏离)表|'
    r'信用中国(?:网站截图)?|(?:[\u4e00-\u9fff]{0,20})政府采购事前信用承诺书|合同文本|投标人须知(?:前附表)?|投标申请及声明|磋商申请及声明|'
    r'资格(?:性)?审查(?:内容|资料|文件)|特定资格要求的证明文件|价格扣除证明文件|无重大违法记录声明|'
    r'中小企业声明函|残疾人福利性单位声明函|'
    r'法定代表人授权委托书|(?:评审|评分)索引表|(?:投标|响应)文件主要目录')
FORM = re.compile(r'(?:(?:投标货物)?技术[^、，；]{0,20}(?:偏离|响应|对照)表|采购需求条款偏离表|服务需求响应表|'
                  r'(?:设备|产品)配置清单|供货一览表|(?:投标项目)?主要产品一览表|'
                  r'(?:投标人拟投入本项目的)?项目组成员员?情况一览表|'
                  r'(?:主要投标)?标的[^、，；]{0,10}(?:一览|情况)表)(?:\((?:不含报价|含[★☆▲△■、,及和一般项]{1,20})\))?')
TECH = re.compile(r'技术|实施|施工|验收|培训|设备|售后|运维|配置|测试|交付|部署|项目(?:经理|团队|人员|配备)|'
                  r'检测|履约|联调|优于采购需求|(?:项目)?(?:人员|团队)(?:组织|安排|分工)|岗位职责|职责分工|组织架构')
MIXED = re.compile(r'基本文件|商务|资格|资信|信用|合同|报价|开标|保证金|须知')
NUMBERED = re.compile(r'^\s*(?:[一二三四五六七八九十百]+\s*[、．.]|[（(][一二三四五六七八九十百\d]+[）)]|'
    r'\d+(?:[.．]\d+)*\s*[、．.)]|[a-zA-Z]\d+[、．.])\s*')
A_NONTECH = re.compile(r'(?:(?:投标|响应|分项)?报价(?:部分|文件|说明|明细|清单)?|'
                       r'商务(?:标|部分|文件|报价)?|资格(?:及资信)?(?:证明)?(?:部分|材料|文件)?|'
                       r'磋商响应函|'
                       r'法人(?:或者|或)其他组织的营业执照等证明文件[，,]自然人的身份证明)')
A_PROOF = re.compile(r'(?:[\w/·-]{0,45}?(?:证明材料|证明文件|人员证明|资历证明|资格证明|资质证明|'
                     r'经验证明|业绩证明|社保证明|缴费凭据|社保凭据|身份证明|身份证)|'
                     r'《?[^》]{2,30}》要求提供(?:的)?(?:相关)?证明材料|'
                     r'(?:项目|拟派|投入)?(?:人员|团队成员)(?:名单|名册)|'
                     r'(?:(?:项目|拟派|投入)?(?:人员|团队成员)|项目经理|技术负责人)?(?:个人)?简历|'
                     r'社保(?:缴纳|参保)?(?:记录|凭证|凭据|材料)|'
                     r'证明[^。；]{1,55}符合[^。；]{1,32}(?:文件|材料))(?:原件|复印件|扫描件)?')
A_GENERAL_GROUPS = {'基本目录', '基本目录文件', '索引', '符合性审查内容'}
EXISTING_REPORT = re.compile(r'原件|复印件|扫描件|第三方|检验机构|检测机构|已(?:有|取得|出具)|CMA|CNAS', re.I)
WRITE_DELIVERABLE = re.compile(r'(?:方案|计划|设计|措施)(?:以及|和|与|及|、|,|$)|'
                               r'编(?:制|写)|撰写|待(?:编|出具)|(?:实施|验收|交付|测试)(?:阶段|后|时)')
REPORT = re.compile(r'(?:检测|检验|测试)报告')
TECHNICAL_TOPIC = re.compile(r'(?:项目)?(?:团队|人员)(?:组织|配置|安排|分工)?|(?:岗位)?职责(?:分工)?|组织架构')
CERTIFICATE_WITH_NOTES = re.compile(r'([^()]*证书)\(([^()]+)\)')
PROOF_WITH_NOTES = re.compile(r'([^()]+(?:复印件|扫描件|证明材料|证明文件|社保(?:缴纳)?证明|认证|报告|证明))\(([^()]+)\)')
SUPPLIED_DOCUMENT = re.compile(r'.*(?:合同|凭据|凭证|许可证|通知书|任命书)(?:复印件|扫描件|原件)|'
                               r'.*(?:社保|社会保险)(?:缴纳|参保)?(?:证明|凭据|凭证|记录)|'
                               r'.*社保(?:缴纳|参保)?(?:证明|凭据)?或劳动合同(?:证明|复印件|扫描件)?|'
                               r'(?:[\w/·-]{0,35})(?:体系认证|cmmi认证|证书证明|等级证明)')
PROOF_SUBMISSION = re.compile(r'提供|提交|附上|附后|随附|出具|须附|需附|复印件|扫描件|原件|作为证明|否则不得分')
GENERIC_PROOFS = {
    '人员名单': ('人员名单', '人员名册', '成员名单'),
    '资格证书': ('证书',),
}


def role(title):
    key = _purpose(title)
    if SHELL.fullmatch(key) and not fields(title).get('attachment_number'):
        return 'shell'
    if CONTAINER.fullmatch(key):
        return 'technical_container'
    if NONTECH.fullmatch(key):
        return 'nontechnical'
    if FORM.fullmatch(key):
        return 'form'
    if TECH.search(key) and (not MIXED.search(key) or '不含报价' in key):
        return 'technical'
    return 'ambiguous'


def material_only(title, records=(), *, a_format=False):
    key = _purpose(title)
    bare = material_key(title)
    if WRITE_DELIVERABLE.search(bare) or role(title) == 'form':
        return False
    parts = re.split(r'[、,]|以及|及|与|和', bare)
    if any(TECHNICAL_TOPIC.fullmatch(part) for part in parts) or not (
            material_name(bare) or A_PROOF.fullmatch(bare) or SUPPLIED_DOCUMENT.fullmatch(bare) or
            all(material_name(part) or A_PROOF.fullmatch(part) for part in parts)):
        return False
    if not REPORT.search(bare):
        return True
    # A test report can also be a deliverable written during implementation.
    texts = [record.get('_search') or normalized(record['text']) for record in records]
    return not authored_report(title, texts) and (
        a_format or bool(EXISTING_REPORT.search(key)) or any(supplied_report_matches(bare, text) for text in texts))


def supplied_report_matches(title, text):
    report = re.fullmatch(r'(.*)((?:检测|检验|测试)报告)', title)
    if not report:
        return False
    if re.search(re.escape(title) + r'.{0,12}(?:原件|复印件|扫描件)|'
                 r'(?:第三方|检测机构|检验机构|已取得|CMA|CNAS).{0,16}' + re.escape(title) +
                 r'|(?:提供|证明|佐证).{0,30}' + re.escape(title), text, re.I):
        return True
    subject = report[1]
    return (len(subject) >= 3 and subject in text and bool(
        re.search(r'(?:第三方|检测机构|检验机构|CMA|CNAS).{0,22}' + report[2], text, re.I)))


def material_key(title):
    key = MATERIAL_SUFFIX.sub('', _purpose(title))
    if match := CERTIFICATE_WITH_NOTES.fullmatch(key) or PROOF_WITH_NOTES.fullmatch(key):
        detail = match[2]
        if not WRITE_DELIVERABLE.search(detail) and not any(
                TECHNICAL_TOPIC.fullmatch(part) for part in re.split(r'[、,；;]', detail)):
            return match[1]
    return key


def authored_report(title, texts):
    key = MATERIAL_SUFFIX.sub('', _purpose(title))
    return bool(REPORT.search(key)) and any(
        re.search(r'(?:编制|编写|撰写|(?:实施|验收|交付|测试)(?:阶段|后|时))[^，,。；;：:\n]{0,16}' + re.escape(key), text)
        for text in texts)


def a_directory_scope(roots, records=()):
    """Drop definite nontechnical and supplied-material titles from A only."""
    removed = []

    def keep(nodes, parent=(), form=None):
        for node in nodes:
            path = (*parent, node.title)
            title = NUMBERED.sub('', node.title)
            key = _purpose(title)
            kind = role(title)
            form_field = form and any(
                (form in map(_purpose, record['source'].get('section_path', ())) or
                 form in normalized(record['text'])) and
                any(_purpose(label) == key for label in re.split(r'[|\n]', record['text'])) for record in records)
            if not form_field and (kind == 'nontechnical' or A_NONTECH.fullmatch(key) or COVER.fullmatch(key)) and not any(
                    role(child.title) in {'form', 'technical', 'technical_container'}
                    and not material_only(child.title, records, a_format=True) for _, child in paths(node.children)):
                removed.append({'path': list(path), 'reason': '非技术格式栏目'})
            elif not form_field and material_only(title, records, a_format=True) and (
                    members := material_branch(node, records, a_format=True)):
                removed.extend({'path': [*parent, *member], 'reason': '真实证明材料栏目', 'kind': 'material'}
                               for member in members)
            else:
                children = list(keep(node.children, path, key if kind == 'form' else form))
                empty_wrapper = node.children and (kind in {'shell', 'technical_container'} or
                                                  DIVISION.fullmatch(key) or DOCUMENT_ROOT.fullmatch(key))
                if not children and (empty_wrapper or key in A_GENERAL_GROUPS):
                    removed.append({'path': list(path), 'reason': '栏目下已无可用的技术标题'})
                else:
                    yield replace(node, children=children)

    return list(keep(roots)), removed


def clean_scope(roots, bindings, *, a_records=()):
    protected = {tuple(r['path']) for r in bindings}
    actions, original_paths = [], {}
    def guarded(node, path):
        return (path in protected or role(node.title) in {'technical', 'technical_container', 'form'} or
                any(guarded(n, (*path, n.title)) for n in node.children))
    def walk(nodes, parent=()):
        for node in nodes:
            path = (*parent, node.title)
            kind = role(node.title)
            within_document = any(DOCUMENT_ROOT.fullmatch(label_key(part)) for part in parent)
            purpose = re.sub(r'\((?:格式)?见附件[\d一二三四五六七八九十-]+\)$', '', ANNEX_LABEL.sub('', label_key(node.title)))
            # Exact administrative labels only; a mention of '资格' or '报价'
            # inside a technical deliverable is not enough to prune it.
            administrative = within_document and bool(re.fullmatch(
                r'资格性和符合性检查响应对照?表|投标承诺函|具备履行合同所必需的设备和专业技术能力的声明(?:格式及证明材料)?', purpose))
            if within_document and (administrative or NONTECH.fullmatch(purpose)) and path not in protected and not any(
                    guarded(n, (*path, n.title)) for n in node.children):
                actions.append({'path': list(path), 'action': '剔除', 'actor': 'program', 'reason': '全文格式中的通用手续'})
                continue
            if kind == 'nontechnical' and not guarded(node, path):
                actions.append({'path': list(path), 'action': '剔除', 'actor': 'program'})
                continue
            children = node.children if is_form(node.title, a_records) else list(walk(node.children, path))
            document_shell = not parent and bool(children) and DOCUMENT_ROOT.fullmatch(label_key(node.title))
            list_shell = within_document and purpose in {'基本目录', '主要目录'}
            if (kind == 'shell' or document_shell or list_shell) and path not in protected:
                outside = {semantic_key(other.title) for other in nodes if other is not node}
                keys = [semantic_key(child.title) for child in children]
                if not outside.intersection(keys) and len(keys) == len(set(keys)):
                    actions.append({'path': list(path), 'action': '提升子项', 'actor': 'program'})
                    yield from children
                    continue
            updated = replace(node, children=children)
            original_paths[id(updated)] = path
            yield updated
    def visible(nodes):
        siblings = Counter(semantic_key(child.title) for node in nodes for child in (
            node.children if role(node.title) == 'technical_container' and node.children and not any(
                node.title in binding for binding in protected) else [node]))
        for node in nodes:
            if role(node.title) == 'technical_container' and node.children and not any(
                    node.title in binding for binding in protected) and all(
                    siblings[semantic_key(child.title)] == 1 for child in node.children):
                actions.append({'path': list(original_paths.get(id(node), (node.title,))), 'action': '提升子项',
                                'actor': 'program', 'reason': '未指定的技术展示容器'})
                yield from node.children
            else:
                yield node
    return list(visible(list(walk(roots)))), actions


def excluded_scope_paths(actions):
    """Project removals through later wrapper lifts and root renames."""
    removed = []
    for action in actions:
        path = tuple(action['path'])
        if action['action'] == '剔除':
            removed.append(path)
        elif action['action'] in {'提升子项', '改名'}:
            replacement = path[:-1] if action['action'] == '提升子项' else (*path[:-1], action['new_title'])
            removed.extend(p for old in tuple(removed) if old[:len(path)] == path
                           and (p := (*replacement, *old[len(path):])) != old)
    return removed


ADMIN = re.compile(r'(?:附件[一二三四五六七八九十]+[、:：.]\s*)?(?:资格(?:性)?(?:和符合性)?(?:检查|审查)(?:响应)?(?:对照?表|对表)?|'
                   r'(?:企业|供应商|投标人)(?:营业执照|财务状况报告)|投标保证金(?:与签署盖章)?|'
                   r'投标保证金缴纳(?:凭证|情况|证明)|投标文件签署与盖章|签署盖章要求|(?:法定代表人|法人代表)授权(?:委托)?书|'
                   r'法人或其他组织的营业执照(?:等证明文件)?|投标承诺函|无重大违法记录声明|政府采购政策)')
CONTEXTUAL = re.compile(r'合计(?:金额)?|小计|备注|单价|总价|投标保证金缴纳证明|签字盖章|签署盖章要求')
SUSPECT = re.compile(r'资格|资质|证书|证明|授权|承诺|报价|商务|签署|盖章|信用|政府采购政策|业绩|附件|其他(?:相关)?(?:文件|资料|材料)')
DETAIL = re.compile(r'(?:证书|报告|文件|材料)(?:编号|签发日期|出具日期|签发机构|结论|有效期|页码|签章)'
                    r'|签发日期|出具日期|签发机构|报告结论|证书有效期')
PACKAGE_WRAPPER = re.compile(r'(?:第[\d一二三四五六七八九十]+部分)?附件|响应文件的组成|基本目录(?:文件)?|符合性审查文件')
COVER = re.compile(r'(?:投标文件|响应文件)?封(?:面|皮)(?:格式|模板)?(?:\((?:技术商务|商务技术|技术|投标|响应)[^()]*\))?')
NAVIGATION = re.compile(r'索引|(?:符合性审查|商务评审|技术评审|评分|投标文件|响应文件)索引表')
SUBMISSION_FORM = re.compile(r'投标货物[/／]服务数量[、,]价格表')
NONTECH_SUBMITTAL = re.compile(r'公开分项报价(?:表)?|投标单位情况表|远程参与开标会议诚信承诺书|'
    r'法人授权委托书(?:[、,]双方身份证)?|有效的企业法人营业执照|投标人资格证明文件|分项报价表|'
    r'(?:合格投标人的基本资质要求相关证明材料|其他资格证明文件)|'
    r'(?:商务条款(?:响应)?偏离表|商务要求响应及偏离表)|财务社保数据统计表|'
    r'(?:(?:评分细则中)?商务部分需提供的相关证明材料)|监狱企业证明文件|残疾人福利性单位声明函|'
    r'(?:出现|接到|收到)?(?:异常低价问题通知|启动异常低价审查).{0,55}(?:说明|材料).*|'
    r'《?关于推动解决政府采购异常低价问题的通知》.{0,65}(?:说明|材料).*|'
    r'中小企业规模类型告知函|投标人控股及关联关系情况表|'
    r'采购信息公开渠道社会披露承诺书')
ONLY_ADMIN = re.compile(r'(?:仅|只)(?:为|用于|作为|作|供)(?:一般|通用)?(?:资格(?:性)?(?:审查|审核|检查|核验)|符合性(?:审查|检查)|开标手续|投标手续|商务(?:审查|评分)|报价核验)|不(?:计入|纳入|属于)技术(?:标|部分|评分)|无需在技术(?:标|部分)提交')
DUAL_USE_TEXT = re.compile(r'不(?:仅|只)|并非|并(?:用于|作为|计入)|同时(?:用于|作为|计入)|另(?:用于|计入)|还(?:用于|作为)|也(?:用于|作为)|但.{0,18}技术')
SUBMISSION = re.compile(r'提交|提供|附上|出具|响应|证明|证书|检测报告|授权书')
TECH_CONTEXT = re.compile(r'技术|设备|产品|履约|项目(?:经理|团队|人员)|检测|实施|验收|配置|服务')


def _purpose(title):
    title = NUMBERED.sub('', title)
    return ANNEX_LABEL.sub('', label_key(without_attachment_reference(title)))


def display_wrapper(title, children, a_records=()):
    key = _purpose(title)
    if DIVISION.fullmatch(key) or DOCUMENT_ROOT.fullmatch(key) or PACKAGE_WRAPPER.fullmatch(key) or role(title) == 'shell':
        return True
    if key != '服务方案' or len(children) < 2:
        return False
    # A named service plan can itself be a deliverable. Lift it when the
    # source template enumerates its actual writing sections.
    outline = {normalized(NUMBERED.sub('', line.strip())) for record in a_records
               for line in record['text'].splitlines() if NUMBERED.match(line.strip())}
    return sum(_purpose(child.title) in outline for child in children) >= 2


def clean_attachment_labels(roots, a_records):
    """Keep literal annex headings and move citation-only numbering out of titles."""
    candidates = defaultdict(set)
    literal = set()
    for record in a_records:
        for line in [*attachment_lines(record['text']), *record['source'].get('section_path', ())]:
            title = NUMBERED.sub('', line.strip()).rstrip('。；;')
            title = re.sub(r'^[★▲※*]\s*', '', title)
            if not title or len(title) > 120:
                continue
            literal.add(normalized(title))
            bare = without_attachment_reference(title)
            if bare != title:
                candidates[_purpose(bare)].add(bare)
    changes = []
    for path, node in paths(roots):
        title = node.title
        if normalized(NUMBERED.sub('', title)) in literal and title == without_attachment_reference(title):
            continue
        bare = without_attachment_reference(title)
        display = ANNEX_TITLE.sub('', bare)
        expected = candidates[_purpose(display)]
        if bare != title or display != bare:
            node.title = next(iter(expected)) if len(expected) == 1 else display
            if node.title != title:
                changes.append({'path': list(path), 'new_title': node.title, 'reason': '附件引用保留在原文来源'})
    return changes


def attachment_lines(text):
    return re.split(r'\n|(?<=[。；;])(?=\s*附件\s*\d+)', text)


def only_admin(text):
    value = normalized(text)
    return bool(ONLY_ADMIN.search(value) and not DUAL_USE_TEXT.search(value))


def is_form(title, a_records):
    key = _purpose(title)
    if role(title) == 'form':
        return True
    if not re.fullmatch(r'项目(?:组人员|团队(?:人员)?|配备人员)', key):
        return False
    for i, record in enumerate(a_records):
        section = record['source'].get('section_path', ())
        if key in map(_purpose, section):
            candidates = [record]
        elif any(_purpose(line.strip()) == key for line in record['text'].splitlines()):
            candidates = [following for following in a_records[i + 1:i + 3]
                          if following['source'].get('section_path', ()) == section]
        else:
            continue
        if any(re.search(r'姓名.*(?:岗位|职务|职责)|(?:岗位|职务|职责).*姓名',
                         row.get('_search') or normalized(row['text'])) for row in candidates):
            return True
    return False


def original_form_field(form, title, records):
    form_key, key = _purpose(form), _purpose(title)
    return any((form_key in map(_purpose, record['source'].get('section_path', ())) or
                form_key in (record.get('_search') or normalized(record['text']))) and
               any(_purpose(cell) == key for cell in re.split(r'[|\n]', record['text']))
               for record in records)


def material_branch(node, records, *, a_format=False):
    """Return all material paths in a pure proof branch, excluding metadata labels."""
    members = [(node.title,)]
    for path, child in paths(node.children, (node.title,)):
        if material_only(child.title, records, a_format=a_format):
            members.append(path)
        elif not DETAIL.fullmatch(_purpose(child.title)):
            return []
    return members


def clean_draft(roots, bindings=(), *, a_records=(), b_records=(), records=(), additions=None):
    """Prune definite cuts before the next call. Leave lifts to a complete tree."""
    protected = {tuple(row['path']) for row in bindings}
    eligible = None if additions is None else set(map(tuple, additions))
    removed = []

    def nontechnical(title):
        key = _purpose(title)
        return (role(title) == 'nontechnical' or ADMIN.fullmatch(key) or A_NONTECH.fullmatch(key)
                or COVER.fullmatch(key) or NONTECH_SUBMITTAL.fullmatch(key))

    def visit(group, parent=(), form=None):
        for node in group:
            path = (*parent, node.title)
            if is_form(node.title, a_records) or form and original_form_field(form, node.title, a_records):
                yield replace(node, children=list(visit(node.children, path, form or node.title)))
                continue
            if eligible is not None and path not in eligible:
                yield replace(node, children=list(visit(node.children, path)))
                continue
            key = _purpose(node.title)
            descendants = list(paths(node.children))
            guarded = any(bound[:len(path)] == path for bound in protected)
            admin = nontechnical(node.title)
            has_score_source = admin and any(key in (record.get('_search') or normalized(record['text'])) and
                any(_purpose(name) in map(_purpose, parent) for name in score_objects(record)) for record in b_records)
            if (not admin or has_score_source) and material_only(node.title, records) and (
                    members := material_branch(node, records)):
                removed.extend({'path': [*parent, *member], 'kind': 'material', 'reason': '真实证明材料栏目'}
                               for member in members)
                continue
            if not guarded and admin and all(
                    CONTEXTUAL.fullmatch(_purpose(child.title)) or nontechnical(child.title)
                    for _, child in descendants):
                removed.append({'path': list(path), 'reason': '明确非技术栏目'})
                continue
            children = list(visit(node.children, path))
            if not children and not guarded and (admin or PACKAGE_WRAPPER.fullmatch(key)):
                removed.append({'path': list(path), 'reason': '栏目下已无可用的技术标题'})
            else:
                yield replace(node, children=children)

    return list(visit(roots)), removed


def versioned_actions(outline, actions):
    """Translate draft paths to safe edit operations on the current version."""
    by_path, children = defaultdict(list), defaultdict(list)
    for path, node in outline:
        by_path[path].append(node['node_id'])
        children[node['parent_id']].append((path, node))
    edits, pending = {}, []
    mapping = {'剔除': 'remove', '提升子项': 'lift'}
    cuts = {tuple(row['path']) for row in actions if row['action'] == '剔除' and len(by_path[tuple(row['path'])]) == 1}
    for row in actions:
        path = tuple(row['path'])
        ids = by_path[path]
        if any(path[:size] in cuts for size in range(1, len(path))):
            continue
        if len(ids) == 1:
            edits[ids[0]] = {'node_id': ids[0], 'action': mapping[row['action']], 'reason': row.get('reason', row['action'])}
        else:
            pending.append({'path': list(path), 'reason': '目录路径无法唯一定位，原位保留'})

    def check(parent):
        group = []
        for path, node in children[parent]:
            node_id = node['node_id']
            action = edits.get(node_id, {}).get('action')
            if action != 'remove':
                retained = check(node_id)
                group.append((path, node, retained if action == 'lift' else None))
        while True:
            siblings = Counter(semantic_key(node['title']) for _, item, lifted in group for node in (
                [item] if lifted is None else lifted))
            collisions = {node['node_id'] for _, node, lifted in group if lifted is not None and any(
                siblings[semantic_key(child['title'])] > 1 for child in lifted)}
            if not collisions:
                return [node for _, item, lifted in group for node in ([item] if lifted is None else lifted)]
            for path, node, _ in group:
                if node['node_id'] in collisions:
                    del edits[node['node_id']]
                    pending.append({'path': list(path), 'reason': '提升后同级标题冲突'})
            group = [(path, node, None if node['node_id'] in collisions else lifted) for path, node, lifted in group]

    check(None)
    return list(edits.values()), pending


def inspect(nodes, roots, sources, correspondences, judgments=None, *, classifications=None,
            preserve_structure=(), deferred=()):
    """Return ID-based edits, focused candidates and unresolved decisions for one version."""
    preserve_structure, deferred = set(preserve_structure), set(deferred)
    judgments = judgments or {}
    classifications = classifications or {}
    children, info, by_key = defaultdict(list), {}, defaultdict(list)
    guarded_branches = set(preserve_structure)
    for node in reversed(nodes):
        if node['node_id'] in guarded_branches:
            guarded_branches.add(node['parent_id'])
    for node in nodes:
        children[node['parent_id']].append(node)
    for siblings in children.values():
        siblings.sort(key=lambda n: n['order'])

    a_records = sources.get('A', [])
    all_records = [record for group in sources.values() for record in group]
    source_texts = [record.get('_search') or normalized(record['text']) for record in all_records]

    def collect(parent=None, path=(), inside_form=False):
        for node in children[parent]:
            node_id, title = node['node_id'], node['title']
            path_now = (*path, title)
            kind = 'form' if node.get('independent_form') or is_form(title, a_records) else role(title)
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
        if not key or not (SUSPECT.search(key) or COVER.fullmatch(key) or NAVIGATION.fullmatch(key)
                           or material_name(key) or REPORT.search(key) or DETAIL.fullmatch(key) or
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
                            not only_admin(record['text']) and (scope or (not (entry['kind'] == 'nontechnical' or
                                ADMIN.fullmatch(key)) and any(TECH_CONTEXT.search(p) for p in entry['path'][:-1])))):
                        entry['positive'].append('C 技术响应原文明确提及')

    for entry in info.values():
        node = entry['node']
        strong = [r for r in node.get('format_evidence', []) if r.get('structure') in {'explicit_peers', 'section_list', 'annex_peers'} or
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

    def visit(parent=None, inherited_admin=False, inside_material=False):
        outcomes = []
        for node in children[parent]:
            node_id, title = node['node_id'], node['title']
            entry = info[node_id]
            classification = classifications.get(node_id)
            key = _purpose(title)
            protected = bool(entry['protected'] or entry['positive'])
            inside_form = entry['kind'] == 'form' or entry['form_child']
            presentation = bool(COVER.fullmatch(key) or NAVIGATION.fullmatch(key)) and not inside_form
            pure_admin = classification == 'pure_admin' and not inside_form
            explicit_admin = bool(NONTECH_SUBMITTAL.fullmatch(key)) and not inside_form
            ordinary_admin = entry['kind'] == 'nontechnical' or bool(ADMIN.fullmatch(key) or A_NONTECH.fullmatch(key))
            if presentation:
                protected = False  # Required packaging remains in the source, outside the technical work tree.
            elif pure_admin:
                protected = bool(entry['positive'])
            elif explicit_admin:
                protected = any('B 评分证明' in evidence for evidence in entry['positive']) or any(
                    any(role(NUMBERED.sub('', part)) == 'technical_container' and '商务' not in part
                        for part in record['path'][:-1]) for record in node.get('format_evidence', []))
            admin = (ordinary_admin or explicit_admin or pure_admin or presentation or
                     classification == 'admin') and not inside_form
            technical = entry['kind'] in {'technical', 'form', 'technical_container'}
            contextual = inherited_admin and bool(CONTEXTUAL.fullmatch(key))
            document_shell = bool(DOCUMENT_ROOT.fullmatch(label_key(title))) and parent is None
            division = parent is None and not inside_form and display_wrapper(
                title, [Heading(child['title']) for child in children[node_id]], a_records)
            wrapper = bool(PACKAGE_WRAPPER.fullmatch(key)) and not inside_form
            shell = division or wrapper or (not protected and (
                entry['kind'] == 'shell' or document_shell or classification == 'shell'))
            field = entry['form_child'] and original_form_field(entry['path'][-2], title, a_records)
            real_material = entry['kind'] != 'form' and not field and (
                not admin or any('B 评分证明' in reason for reason in entry['positive'])) and (
                classification == 'material' or material_only(title, all_records))
            child_outcomes = visit(node_id, (admin or contextual) and not protected and key != '政府采购政策', real_material)
            if node_id in preserve_structure or node_id in deferred:
                if node_id in preserve_structure and (admin or real_material or shell):
                    pending.append({'node_id': node_id, 'path': list(entry['path']),
                                    'reason': '清理需要保留指定结构或迁移已有编写依据'})
                outcomes.append({'delete': False, 'node': node, 'children': child_outcomes})
                continue
            if all(child['delete'] or child.get('material_detail') for child in child_outcomes) and real_material:
                materials = [entry['path'], *(path for child in child_outcomes for path in child.get('materials', []))]
                outcomes.append({'delete': True, 'node': node, 'reason': '真实证明材料栏目', 'materials': materials})
                continue
            if inside_material and DETAIL.fullmatch(key) and not child_outcomes and not inside_form:
                outcomes.append({'delete': False, 'node': node, 'children': [], 'material_detail': True})
                continue
            if real_material:
                pending.append({'node_id': node_id, 'path': list(entry['path']),
                                'reason': '材料栏目含其他内容，未确认可删除整支'})
            elif not inside_form and REPORT.search(key) and key.endswith('报告') and not authored_report(title, source_texts):
                pending.append({'node_id': node_id, 'path': list(entry['path']),
                                'reason': '尚未确认报告是已有证明或需编写的交付件'})
            if (NAVIGATION.fullmatch(key) and node_id not in guarded_branches and not inside_form and child_outcomes
                    and not any(item['node']['node_id'] in deferred for item in child_outcomes)):
                def shape(item):
                    return (semantic_key(item['title']), tuple(shape(child) for child in children[item['node_id']]))
                siblings = {shape(sibling) for sibling in children[parent] if sibling is not node}
                # Drop navigation only when its entries lead to independently retained real siblings.
                if all(child['delete'] or shape(child['node']) in siblings for child in child_outcomes):
                    outcomes.append({'delete': True, 'node': node, 'reason': '导航条目已有同级实际栏目'})
                    continue
            all_admin = all(child['delete'] for child in child_outcomes)
            lost = admin or contextual
            decision = judgments.get(node_id)
            if decision and decision['decision'] == 'delete' and not technical:
                lost = True
            if decision and decision['decision'] in {'keep', 'pending'}:
                lost = False
            remove = not protected and all_admin and (lost or (shell and (wrapper or bool(child_outcomes))))
            if remove:
                # Stage 1 discovers only unresolved nodes. Discard decisions below an accepted cut later.
                outcomes.append({'delete': True, 'node': node, 'reason': (decision or {}).get('reason') or
                                 ('仅包含已确认非技术项的外壳' if shell else '明确的通用投标手续'),
                                 'materials': [path for child in child_outcomes for path in child.get('materials', [])]})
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
            lift = ((shell or (explicit_admin or pure_admin or presentation or classification == 'admin')
                     and not protected) and bool(child_outcomes) and not all_admin and not inside_form)
            if lift and any(item['node']['node_id'] in guarded_branches for item in child_outcomes):
                pending.append({'node_id': node_id, 'path': list(entry['path']),
                                'reason': '提升子项会移动需保留的栏目'})
                lift = False
            outcomes.append({'delete': False, 'node': node, 'children': child_outcomes, 'lift': lift,
                             'lift_reason': '技术分部穿透，保留原格式出处' if division else '已识别的目录或通用提交外壳'})
        return outcomes

    forest = visit()
    for candidate in candidates:
        pending.append({'node_id': candidate['node_id'], 'path': candidate['path'], 'reason': '非技术范围尚未确认，原位保留'})
    if forest and all(item['delete'] for item in forest):
        pending.append({'kind': 'empty_after_scope', 'reason': '清理会留下空目录，保留清理前草稿供回查'})
        return [], candidates, pending

    def visible(group):
        for item in group:
            if item['delete']:
                continue
            if item.get('lift'):
                yield from visible(item['children'])
            else:
                yield item

    def check_lifts(group):
        for item in group:
            if not item['delete']:
                check_lifts(item['children'])
        while True:
            possible = Counter(semantic_key(item['node']['title']) for item in visible(group))
            collisions = [item for item in group if item.get('lift') and any(
                possible[semantic_key(child['node']['title'])] > 1 for child in visible(item['children']))]
            if not collisions:
                return
            for item in collisions:
                item['lift'] = False
                node_id = item['node']['node_id']
                pending.append({'node_id': node_id, 'path': list(info[node_id]['path']), 'reason': '提升后同级标题冲突'})

    def compile_level(group):
        for item in group:
            node = item['node']
            node_id = node['node_id']
            if item['delete']:
                edits.append({'node_id': node_id, 'action': 'remove', 'reason': item['reason'],
                              **({'material_paths': [list(path) for path in item['materials']]} if item.get('materials') else {})})
                continue
            inner = item['children']
            if item.get('lift'):
                edits.append({'node_id': node_id, 'action': 'lift', 'reason': item['lift_reason']})
                compile_level(inner)
                continue
            entry = info[node_id]
            annotations = {}
            if entry['kind'] == 'form' and role(node['title']) != 'form':
                annotations['independent_form'] = True
            if (node.get('material_requirement') or node.get('hide_in_directory')) and not (
                    entry['kind'] == 'form' or entry['form_child']):
                annotations.update(material_requirement=None, hide_in_directory=False)
            if annotations:
                edits.append({'node_id': node_id, 'action': 'annotate', 'fields': annotations})
            compile_level(inner)
    check_lifts(forest)
    compile_level(forest)
    return edits, candidates, pending


def material_requirements(roots, sources, correspondences, removals):
    """Retain complete original records and bind only uniquely supported owners."""
    labels = defaultdict(set)
    directory_paths = Counter(path for path, _ in paths(roots))
    for path in directory_paths:
        if directory_paths[path] == 1 and role(path[-1]) not in {'shell', 'technical_container', 'nontechnical'}:
            labels[_purpose(path[-1])].add(path)
    for alias in correspondences:
        path = tuple(alias['a_path'])
        if directory_paths[path] == 1 and role(path[-1]) not in {'shell', 'technical_container', 'nontechnical'}:
            labels[_purpose(alias['b_title'])].add(path)

    retained, pending = {}, []
    source_groups = {category: [(record, score_objects(record) if category == 'B'
                                else record['source'].get('section_path', ())) for record in records]
                     for category, records in sources.items()}

    def save(category, path, record, proof):
        key = category, path, json.dumps(record['source'], sort_keys=True)
        row = retained.setdefault(key, {'category': category, 'path': list(path), 'proofs': [],
                    **{k: v for k, v in record.items() if k != '_search'}})
        if proof not in row['proofs']:
            row['proofs'].append(proof)

    for original in dict.fromkeys(tuple(row['path']) for row in removals if row.get('kind') == 'material'):
        title = original[-1]
        key = material_key(title)
        terms = GENERIC_PROOFS.get(key, (key,))
        generic = terms != (key,)
        names = CERTIFICATE_WITH_NOTES.fullmatch(_purpose(title))
        certificate_names = re.split(r'[、,；;]', names[2]) if names else []
        if key.endswith('工作经验证明'):
            terms = (key, '工作经验')
            generic = True
        owner_names = {_purpose(part) for part in original[:-1] if role(part) not in {'shell', 'technical_container'}}
        unmatched, matched = [], False
        for category, labeled in source_groups.items():
            for record, defined in labeled:
                text = record.get('_search') or normalized(record['text'])
                if not (any(term in text for term in terms) or supplied_report_matches(key, text)) or not (
                        PROOF_SUBMISSION.search(text) or category == 'B' and defined):
                    continue
                if only_admin(' '.join([*record['context'], record['text']])):
                    continue
                candidates = set().union(*(labels[_purpose(name)] for name in defined))
                compatible = {path for path in candidates if any(_purpose(part) in owner_names for part in path)}
                if owner_names and candidates:
                    if not compatible:
                        continue
                    candidates = compatible
                if not candidates and category != 'B':
                    candidates = set().union(*(labels[name] for name in owner_names if name and name in text))
                if category != 'B':
                    candidates = {path for path in candidates if not any(
                        len(other) > len(path) and other[:len(path)] == path for other in candidates)}
                if generic and key not in text and not (
                        candidates or any(name in text for name in certificate_names if name)):
                    continue
                if len(candidates) == 1:
                    save(category, next(iter(candidates)), record, title)
                    matched = True
                else:
                    unmatched.append({'category': category, **{k: v for k, v in record.items() if k != '_search'}})
        if unmatched or not matched:
            pending.append({'kind': 'material_requirement_pending', 'path': list(original),
                            'reason': '证明要求的原文或归属尚未确认', 'records': unmatched})
    return list(retained.values()), pending


def render_material_requirements(requirements):
    return '\n\n'.join('对应栏目：' + ' / '.join(row['path']) + '\n' +
                       '\n'.join([*row['context'], row['text']]) for row in requirements)


def division_sources(node, originals):
    key = _purpose(node['title'])
    return [record['source'] for record in originals if any(
        _purpose(line.strip().strip('（()）')) == key for line in record['text'].splitlines())]


