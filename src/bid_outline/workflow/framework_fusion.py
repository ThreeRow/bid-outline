"""G02 relates existing branches. The workflow assembles the tree."""
from collections import defaultdict
import re

from bid_outline.model.directory_labels import label_key, normalized, semantic_key
from bid_outline.model.text_directory import paths, render
from .deviation_forms import table_key
from .directory_cleanup import DIVISION, NUMBERED, display_wrapper, is_form, role
from .stage4_dimensions import PACKAGE


RELATION = re.compile(r'(B\d+)\s*[:：]\s*(合并|挂接|并列)(?:\s*[:：]\s*(A\d+))?')
OTHER = re.compile(r'(?:与评审相关的)?(?:供应商|投标人)?(?:认为|认为需要|认为有必要)?(?:需要|必要)?(?:提交的|提供的)?'
                   r'其他(?:与评审相关的|相关)?(?:技术)?(?:文件|资料|材料|附件|说明)?(?:或说明)?(?:等)?'
                   r'|.+(?:及|和|与|、)其他')


def recipients(roots, a_records):
    eligible = [(path, node) for path, node in paths(roots)
                if role(node.title) != 'nontechnical'
                and not any(table_key(title) or is_form(title, a_records) for title in path)
                and not display_wrapper(node.title, node.children, a_records)
                and not OTHER.fullmatch(semantic_key(node.title)[0])]
    return {f'A{i:02d}': row for i, row in enumerate(eligible, 1)}


def request_body(targets, branches):
    a = '\n'.join(f'{key}：{" / ".join(path)}' for key, (path, _) in targets.items())
    b = '\n\n'.join(f'{key}：\n{render([node])}' + (f'\n来源范围：{scope}' if scope else '')
                    for key, node, _, scope in branches)
    return f'A 指定栏目\n{a}\n\nB 评审分支\n{b}'


def relation_rows(text, branches, targets):
    """Accept independent valid rows even when another branch is missing."""
    rows, extra = defaultdict(list), []
    keys = {key for key, *_ in branches}
    for line in (line.strip() for line in text.splitlines() if line.strip() and line.strip() != '无'):
        key = re.match(r'B\d+', line)
        if not key or key[0] not in keys:
            extra.append(line)
            continue
        rows[key[0]].append(RELATION.fullmatch(line))
    results = {}
    for key in keys:
        replies = rows[key]
        if len(replies) != 1 or replies[0] is None:
            results[key] = ('并列', None, '关系漏答、重复或格式无效')
            continue
        _, action, target = replies[0].groups()
        if (action == '并列' and target) or (action != '并列' and target not in targets):
            results[key] = ('并列', None, '目标栏目的编号无效')
        else:
            results[key] = (action, target, None)
    return results, extra


def combine_siblings(siblings, incoming):
    """Combine only a unique sibling with the same label and qualifications."""
    for node in incoming:
        key = semantic_key(NUMBERED.sub('', node.title))
        matches = [other for other in siblings if semantic_key(NUMBERED.sub('', other.title)) == key]
        if len(matches) == 1:
            combine_siblings(matches[0].children, node.children)
        else:
            siblings.append(node)


def assemble(roots, targets, branches, relations):
    records = []
    parallel = []
    division = roots[0] if len(roots) == 1 and DIVISION.fullmatch(label_key(roots[0].title)) else None
    parallel_path = (division.title,) if division else ()
    merge_titles = defaultdict(set)
    for key, node, _, _ in branches:
        action, target, _ = relations.get(key, (None, None, None))
        if action == '合并':
            merge_titles[target].add(label_key(NUMBERED.sub('', node.title)))
    for key, node, basis, scope in branches:
        action, target, reason = relations.get(key, ('并列', None, '无须判断的独立分支'))
        if target:
            path, anchor = targets[target]
            a_scope = set(PACKAGE.findall(normalized('/'.join(path))))
            b_scope = set(PACKAGE.findall(normalized(node.title + '/' + scope)))
            a_condition = semantic_key(anchor.title)[2]
            b_condition = semantic_key(node.title)[2]
            a_label, b_label = (label_key(NUMBERED.sub('', item.title)) for item in (anchor, node))
            if action == '合并' and len(merge_titles[target]) > 1 and a_label != b_label:
                action, target, reason = '并列', None, '多个不同评审对象不能共同改用同一栏目名称'
            elif action == '合并' and a_label.endswith(('承诺', '承诺书', '承诺函')) and '承诺' not in b_label:
                action, target, reason = '并列', None, '承诺栏目和实质评审主题用途不同'
            elif ((b_scope and b_scope != a_scope) or
                    (action == '合并' and b_condition and b_condition != a_condition)):
                action, target, reason = '并列', None, '包别或适用条件无法确认一致'
        if not target:
            # Same wording can denote different objects. An explicit parallel
            # decision or a fallback is never an instruction to deduplicate.
            parallel.append(node)
            destination = (*parallel_path, node.title)
        elif action == '合并':
            combine_siblings(anchor.children, node.children)
            destination = path
        else:
            if any(semantic_key(child.title) == semantic_key(node.title) for child in anchor.children):
                action, target, reason = '并列', None, '挂接会与既有同级栏目冲突'
                parallel.append(node)
                destination = (*parallel_path, node.title)
            else:
                anchor.children.append(node)
                destination = (*path, node.title)
        records.append({'b_id': key, 'b_title': node.title, 'b_path': [node.title], 'b_basis': basis,
                        'a_path': list(destination), 'a_id': target, 'action': action,
                        **({'reason': reason} if reason else {})})
    (division.children if division else roots).extend(parallel)
    return records
