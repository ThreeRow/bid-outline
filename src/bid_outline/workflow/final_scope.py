"""Terminal tree inspection; no proposal can rewrite the adopted directory."""
from hashlib import sha256
import json
from pathlib import Path
import re

from bid_outline.model.directory_labels import normalized, title_notes
from .directory_cleanup import is_form, material_key, material_only, only_admin, role
from .directory_cleanup import division_sources as division_sources, inspect as inspect
from .stage4_evidence import supplement


TASK = 'G09-SCOPE'
PROMPT = Path(__file__).parents[1] / 'model/prompts/text' / f'{TASK}.txt'
APPROVAL = PROMPT.with_name(f'{TASK}_approved.json')
MAX_BATCHES = 2


def approved():
    try:
        return json.loads(APPROVAL.read_text(encoding='utf-8')) == {PROMPT.name: sha256(PROMPT.read_bytes()).hexdigest()}
    except (ValueError, OSError):
        return False


def material_annotations(nodes, sources, existing):
    """Annotate newer C nodes without a scope pass or visibility changes."""
    records = [record for group in sources.values() for record in group]
    form_nodes = set()
    for node in nodes:
        title = node['title']
        form = is_form(title, sources.get('A', ())) or node.get('independent_form')
        if form or node['parent_id'] in form_nodes:
            form_nodes.add(node['node_id'])
            if form and node['node_id'] not in existing and role(title) != 'form':
                yield {'node_id': node['node_id'], 'action': 'annotate', 'fields': {'independent_form': True}}
            continue
        if node['node_id'] in existing or not material_only(title, records):
            continue
        refs = [record['source'] for record in records if material_key(title) in (
            record.get('_search') or normalized(record['text']))]
        yield {'node_id': node['node_id'], 'action': 'annotate', 'fields': {'material_requirement': {
            'kind': 'real_material_required', 'original_title': title,
            'basis': '原文关联' if refs else '材料名称', 'evidence': refs}}}


def presentation_edits(nodes):
    return [{'node_id': node['node_id'], 'action': 'annotate', 'fields': meta}
            for node in nodes if (meta := title_notes(node['title']))
            and any(node.get(key) != item for key, item in meta.items())]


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
            if (verbatim not in rec['text'] or rec['category'] == 'C' or not only_admin(verbatim) or
                    not only_admin('\n'.join([*rec['context'], rec['text']]))):
                invalid.add(i)
                continue
        decisions[i] = {'decision': {'保留': 'keep', '删除': 'delete', '待核': 'pending'}[choice], 'reason': reason}
    return {indexed[i]['node_id']: result for i, result in decisions.items() if i not in invalid}
