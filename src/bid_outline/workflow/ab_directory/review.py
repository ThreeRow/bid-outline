"""Review one frozen candidate with independently scoped source material."""

from collections import defaultdict
import json
import re

from .prompts import REVIEW_TASKS


ORGANIZED_LABELS = {'A': 'A 指定格式整理稿', 'B': 'B 评分评审整理稿', 'C': 'C 技术需求整理稿'}


def json_object(text, key):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError('JSON object contains duplicate keys')
        return result

    value = json.loads(text, object_pairs_hook=unique)
    if not isinstance(value, dict) or set(value) != {key} or not isinstance(value[key], list):
        raise ValueError(f'expected a JSON object with one {key} array')
    return value[key]


def title(row):
    return row.get('ab_title', {}).get('display_title') or row['title']


class ReviewInput:
    def __init__(self, rows, sources, *, organized=None, draft='', compare_draft=True,
                 program_changes='', retained=()):
        self.rows = rows
        self.refs = {f'N{i:03}': row['node_id'] for i, row in enumerate(rows, 1)}
        self.paths = {None: ()}
        self.path_ids = defaultdict(list)
        self.organized = organized or {}
        self.evidence = {}
        self.draft = draft
        self.compare_draft = compare_draft
        self.program_changes = program_changes
        self.retained = retained
        for _, records in sorted(sources.items()):
            for record in records:
                alias = f'E{len(self.evidence) + 1:05}'
                self.evidence[alias] = record
        for row in rows:
            path = self.paths[row['parent_id']] + (title(row),)
            self.paths[row['node_id']] = path
            self.path_ids[path].append(row['node_id'])
        self.organized_retained = [item for item in retained
                                   if item.get('node_id') in self.paths and item.get('text') and
                                   any(item['text'] in text for text in self.organized.values())]

    def resolve(self, location):
        if location in self.paths and location is not None:
            return location
        if location in {'一级栏目', '一级目录', '根目录', '根节点'}:
            return None
        refs = set(re.findall(r'\bN\d{3,}\b', location))
        if refs:
            if len(refs) == 1 and (ref := next(iter(refs))) in self.refs:
                return self.refs[ref]
            raise ValueError('unresolved or ambiguous node reference')
        path = tuple(part.strip() for part in re.split(r'\s*(?:/|>|／|→)\s*', location.strip()))
        matches = self.path_ids.get((location.strip(),), ()) or self.path_ids.get(path, ())
        if len(matches) == 1:
            return matches[0]
        raise ValueError('unresolved or ambiguous title path')

    def tree_text(self):
        return '\n'.join('  ' * (len(self.paths[row['node_id']]) - 1) + f'[{ref}] ' + title(row)
                         for ref, row in zip(self.refs, self.rows))

    def material(self, dimension):
        catalog = {
            'scope': ('A', 'B', 'C'), 'format': ('A',), 'scoring': ('B',), 'meaning': ('A', 'B', 'C'),
        }
        aliases = [category for category in catalog.get(dimension, ()) if category in self.organized]
        if (dimension == 'structure' and not (self.draft and self.compare_draft)) or (
                dimension != 'structure' and not aliases and not (dimension == 'scope' and self.draft)):
            return None, []
        blocks = ['【候选目录树】\n' + self.tree_text()]
        if dimension in {'structure', 'scope'} and self.draft:
            blocks.append('【转换前的目录草稿全文】\n[D]\n' + self.draft)
        if dimension == 'structure' and self.program_changes:
            blocks.append('【已确认的程序变更】\n下列变更发生在成树之后。核对格式转换时以此为已知变更。\n'
                          + self.program_changes)
        if dimension in {'scope', 'meaning'} and self.organized_retained:
            retained = [f'{self.path_text(item["node_id"])}\n{item["text"]}' for item in self.organized_retained]
            blocks.append('【已随节点保留的编写依据】\n' + '\n\n'.join(retained))
        blocks.extend(f'【{ORGANIZED_LABELS[ref]}】\n[{ref}]\n{self.organized[ref]}' for ref in aliases)
        return '\n\n'.join(blocks), aliases

    def path_text(self, node):
        return ' / '.join(self.paths[node]) if node else '一级目录'

    def parse_issues(self, text, aliases, *, draft_visible):
        issues = json_object(text, 'issues')
        for issue in issues:
            if not isinstance(issue, dict) or set(issue) != {'location', 'finding', 'evidence'} or not all(
                    isinstance(value, str) and value.strip() for value in issue.values()):
                raise ValueError('each issue requires location, finding and evidence strings')
        result = []
        available = set(aliases)
        for issue in issues:
            try:
                node = self.resolve(issue['location'])
            except ValueError:
                status, node = 'unresolved_location', None
            else:
                status = ('pending' if issue['finding'].lstrip().startswith(('待核：', '待核:'))
                          else 'unconfirmed')
            refs = re.findall(r'\[([ABC])\]', issue['evidence'])
            organized_refs = [ref for ref in dict.fromkeys(refs) if ref in available]
            result.append({**issue, 'node_id': node, 'status': status, 'organized_refs': organized_refs,
                           'cites_draft': draft_visible and '[D]' in issue['evidence']})
        return result


def group_issues(dimensions):
    """Collapse identical resolved findings while retaining each original report."""
    groups = {}
    for dimension, report in dimensions.items():
        for index, issue in enumerate(report['issues'], 1):
            ref = f'{dimension}:{index}'
            status = issue['status']
            key = (issue['node_id'], ' '.join(issue['finding'].split()), status)
            if status == 'unresolved_location':
                key = (ref,)
            group = groups.setdefault(key, {'node_id': issue['node_id'], 'finding': issue['finding'],
                                            'status': status, 'issues': [], 'organized_refs': []})
            group['issues'].append(ref)
            group['organized_refs'] = list(dict.fromkeys([*group['organized_refs'], *issue['organized_refs']]))
    return list(groups.values())


async def run_reviews(ask, context, dependencies):
    results = {}
    for dimension, task in REVIEW_TASKS.items():
        material, aliases = context.material(dimension)
        if not material:
            results[dimension] = {'status': 'not_applicable', 'issues': []}
            continue
        reply, status = await ask(dimension, task, material, dependencies)
        entry = {'status': status, 'issues': [], 'organized_refs': aliases}
        results[dimension] = entry
        if reply:
            entry['reply_artifact_id'] = reply['artifact_id']
            try:
                entry['issues'] = context.parse_issues(reply['text'], aliases,
                                                       draft_visible=dimension in {'scope', 'structure'})
            except (ValueError, RecursionError) as exc:
                entry.update(status='invalid_json', error=str(exc))
            else:
                entry['status'] = 'reviewed'
    return results
