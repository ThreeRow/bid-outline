"""Position-first collaborative extraction, with plain-text business results."""
import json
import re

from bid_outline.document.anchors import fields, match_anchors
from bid_outline.document.annexes import resolve_technical_annexes, technical_form_annexes
from bid_outline.document.locate import position_hits
from bid_outline.document.location_rules import (LOCAL, DIRECT, VERSION, TECHNICAL_SCORE_TITLE,
    GENERAL_SCORE_TITLE, SCORE_GUIDE_TITLE, PERFORMANCE_SECTION_BODY, compact, performance_section,
    position_categories, scoring_table_evidence, section_title)
from bid_outline.document.paragraph_context import list_groups
from bid_outline.document.procurement_fields import FRONT, procurement_fields
from bid_outline.document.scoring_references import scoring_references
from bid_outline.document.service_plans import resolve_service_plans
from bid_outline.document.source_index import SourceIndex
from bid_outline.document.section_blocks import SectionBlocks
from bid_outline.export.markdown import write_atomic
from bid_outline.model.text_tasks import TextMaterial, with_feedback, CATEGORY_CONTENT
from .common import identity, bounded_map


class Extraction:
    def __init__(self, runner, document, source_id):
        self.runner, self.index, self.source_id = runner, SourceIndex(document), source_id
        self.config = runner.config
        self.blocks = SectionBlocks(self.index)
        self.model_positions = []
        self.positions = {tuple(path): set(position_categories(path)) for path in self.index.sections}
        self.candidates, self.selected, self.controls = [], [], []

    def save(self, kind, data, parents=None):
        aid = self.runner.artifacts.put(kind, data, parents=parents or [self.source_id])
        write_atomic(self.runner.run_dir / 'stages' / (kind + '.json'),
                     json.dumps(data, ensure_ascii=False, indent=2))
        return aid

    async def parallel(self, fn, items):
        return await bounded_map(fn, list(items), workers=self.config.workers, capacity=self.config.queue_capacity)

    def note(self, task, scope, error):
        self.runner.unprocessed.append({'task_type': task, 'scope': scope, 'error': error})

    def parse_hints(self, text):
        matches, errors = [], []
        if text.strip() == '无':
            return matches, errors
        for line in text.splitlines():
            m = re.fullmatch(r'\s*([ABC])\s*[:：]\s*(.+)', line)
            if not m:
                if line.strip():
                    errors.append('无法识别目录定位行:' + line[:100])
                continue
            category, title = m.groups()
            found = self.blocks.matching(title, compact)
            if len(found) != 1:
                errors.append(f'{title}匹配{len(found)}个位置')
            else:
                matches.append((found[0].key, category))
        return matches, errors

    async def directory(self):
        overview = '\n'.join(f'{node.key}\t' + ' / '.join(node.path) for node in self.blocks.nodes.values())
        # Missing directory is explicit; source-derived structural paths are still useful.
        if not overview:
            self.runner.issues.append({'kind': 'missing_section_index', 'detail': '无可定位章节；仍检查明确的正文采购字段'})
            return
        if not self.config.directory_assistance:
            return
        for page in self.runner.generation_batches('E01', overview):
            result = await self.runner.attempt('E01', page, [self.source_id], '目录定位')
            if not result:
                continue
            found, errors = self.parse_hints(result['text'])
            if errors:
                retry = await self.runner.attempt('E01', TextMaterial(page, feedback='上次定位问题：\n' + '\n'.join(errors)),
                    [self.source_id, result['artifact_id']], '目录定位澄清')
                if retry:
                    more, errors = self.parse_hints(retry['text'])
                    found.extend(more)
                    result = retry
            if errors:
                self.note('E01', '目录定位', '；'.join(errors))
            self.controls.append(result['artifact_id'])
            for key, category in found:
                self.model_positions.append((key, category))
                path = self.blocks.nodes[key].path
                for original in self.positions:
                    if original[:len(path)] == tuple(path):
                        self.positions[original].add(category)

    def scoring_tables(self, covered):
        elements = self.index.ordered_elements
        ranges = []
        for position, table in enumerate(elements):
            key = self.blocks.element_section.get(table.element_id)
            if table.kind != 'table' or not key or covered(table.element_id, 'B'):
                continue
            titles = []
            for index in range(position - 1, max(-1, position - 3), -1):
                before = elements[index]
                title = compact(before.text.strip())
                if self.blocks.element_section.get(before.element_id) != key or not (
                    TECHNICAL_SCORE_TITLE.fullmatch(title) or GENERAL_SCORE_TITLE.fullmatch(section_title(title))
                ):
                    break
                titles.append(index)
            if titles and scoring_table_evidence(table):
                positions = [*reversed(titles), position]
                for neighbor in (positions[0] - 1, position + 1):
                    if not 0 <= neighbor < len(elements):
                        continue
                    context = elements[neighbor]
                    if (context.kind == 'paragraph' and self.blocks.element_section.get(context.element_id) == key
                            and re.fullmatch(r'(?:本表|本评分表|本评分细则)适用于.{1,55}(?:标包|分包|采购包|包件).{0,20}',
                                             compact(context.text.strip()).rstrip('。'))):
                        positions.append(neighbor)
                ranges.append(self.blocks.located_scoring_table(key, sorted(positions), table))
        return ranges

    def add_scoped_ranges(self, located, scoped):
        entries = {item.range_id: item for item in located}
        owners = {(item.category, e.element_id): item.range_id for item in located for e in item.document.elements}
        elements = self.index.ordered_elements
        for (category, scope, positions), reasons in scoped.items():
            ids = {elements[position].element_id for position in positions}
            overlaps = list(dict.fromkeys(owners[(category, elements[position].element_id)]
                for position in positions if (category, elements[position].element_id) in owners))
            if len(overlaps) == 1:
                existing = entries[overlaps[0]]
                if ids.issubset(e.element_id for e in existing.document.elements):
                    existing.reasons = list(dict.fromkeys([*existing.reasons, *reasons]))
                    continue
            first = elements[positions[0]]
            key = self.blocks.element_section.get(first.element_id)
            for range_id in overlaps:
                existing = entries.pop(range_id)
                ids.update(e.element_id for e in existing.document.elements)
                reasons = [*existing.reasons, *reasons]
            full_positions = sorted(self.index.element_positions[eid] for eid in ids)
            # Retain the original heading identity and all overlapping source elements.
            item = self.blocks.located_positions(key, category, full_positions, list(dict.fromkeys(reasons)), scope)
            entries[item.range_id] = item
            owners.update({(category, eid): item.range_id for eid in ids})
        return list(entries.values())

    async def locate(self):
        self.save('section_index', {'sections': self.blocks.overview(), 'rules_version': VERSION})
        await self.directory()
        self.candidates = position_hits(self.index, self.positions)
        elements = self.index.ordered_elements
        annexes = list(resolve_technical_annexes(self.index, self.blocks, self.positions))
        forms = list(technical_form_annexes(self.index, self.blocks))
        procurement = list(procurement_fields(self.index, self.blocks))
        performance_sections = {}
        for node in self.blocks.nodes.values():
            title = section_title(node.path[-1])
            if not performance_section(title) and not (
                    re.search(r'招标范围|采购范围', title) and FRONT.search(' / '.join(node.path))):
                continue
            body = [elements[pos] for pos in node.positions if elements[pos].metadata.get('role') != 'heading']
            supporting = [element.element_id for element in body if (
                PERFORMANCE_SECTION_BODY.search(element.text)
                or (element.kind == 'table' and re.search(r'详细工作内容|技术需求|技术参数|验收标准|考核要求', element.text)))]
            if supporting:
                performance_sections[node.key] = supporting
        groups_by_element = {}
        for group in list_groups(self.index.document):
            leader_key = self.blocks.element_section.get(group[0].element_id)
            positions = []
            for element in group:
                if self.blocks.element_section.get(element.element_id) != leader_key:
                    break
                positions.append(self.index.element_positions[element.element_id])
            groups_by_element.update({elements[position].element_id: positions for position in positions})
        service_plans = list(resolve_service_plans(self.index, self.blocks, groups_by_element))
        candidate_id = self.save('rule_candidates', {'positions': [
            {'path': list(path), 'categories': sorted(categories)} for path, categories in self.positions.items()],
            'candidates': self.candidates, 'technical_annexes': [a.record(elements) for a in annexes],
            'technical_form_annexes': [{'title': title, 'element_ids': [elements[pos].element_id for pos in scope]}
                                       for scope, title in forms],
            'procurement_fields': [{'label': name, 'element_ids': [elements[pos].element_id for pos in scope]}
                                   for scope, name in procurement],
            'performance_sections': performance_sections,
            'referenced_service_plans': [
                {**{key: value for key, value in plan.items() if key != 'positions'},
                 'element_ids': [elements[position].element_id for position in plan['positions']]}
                for plan in service_plans]},
            [self.source_id] + self.controls)
        selected = {}
        scoped = {}
        scoped_ids = set()
        empty_guides = {node.key for node in self.blocks.nodes.values()
                        if SCORE_GUIDE_TITLE.search(node.path[-1]) and not any(
                            elements[pos].kind == 'table' and scoring_table_evidence(elements[pos])
                            for pos in node.positions)}

        def select(key, category, reason):
            if category == 'B' and key in empty_guides:
                return
            selected.setdefault((key, category), []).append(reason)

        def select_scope(category, scope, positions, reason):
            scoped.setdefault((category, scope, tuple(positions)), []).append(reason)
            scoped_ids.update((category, elements[position].element_id) for position in positions)

        for annex in annexes:
            if annex.issue:
                self.note('技术附件定位', annex.reference_ids, annex.title + '：' + annex.issue)
            elif annex.positions:
                select_scope('C', 'referenced_technical_annex', annex.positions, '明确引用的技术附件：' + annex.title)
        for plan in service_plans:
            if plan['issue']:
                source = plan['reference_element_ids'] + ([plan['lot_element_id']] if plan['lot_element_id'] else [])
                self.note('投标服务方案引用定位', source, ' '.join(filter(None, [plan['lot'], plan['issue']])))
            else:
                select_scope('A', 'referenced_service_plan', plan['positions'], '招标文件引用的标段方案要求：' + plan['lot'])
        for positions, label in procurement:
            select_scope('C', 'procurement_field', positions, '明确的采购字段：' + label)
        for positions, title in forms:
            select_scope('A', 'technical_form_annex', positions, '明确技术附件表单：' + title)
        for key in performance_sections:
            select(key, 'C', '明确履约小节与正文或表格依据')

        contract_versions = {compact(element.text): element.element_id for element in elements if re.match(
            r'^\s*(?:备注\s*[：:]\s*)?本章合同条款及格式采用.{0,120}(?:示范文本|标准.{0,25}招标文件)', element.text)}
        if len(contract_versions) > 1:
            self.note('合同版本适用', list(contract_versions.values()), '同一文件列有不同合同范本采用说明，相关条款的适用关系待核')

        for node in self.blocks.nodes.values():
            for category, pattern in DIRECT.items():
                if pattern.search(compact(node.path[-1])):
                    select(node.key, category, '明确章节名称规则')
        for key, category in self.model_positions:
            select(key, category, 'E01目录辅助定位')
        for candidate in self.candidates:
            if not candidate['combined_evidence']:
                continue
            eid = candidate['unit']['element_id']
            category, scope = candidate['category'], candidate['scope']
            reason = {'A': '明确技术编制要求：', 'B': '明确技术评审规则：',
                      'C': '具体技术履约要求：'}[category] + '、'.join(candidate['hits'])
            if scope == 'complete_section' and eid in self.blocks.element_section:
                select(self.blocks.element_section[eid], category, reason)
            else:
                positions = groups_by_element.get(eid, [self.index.element_positions[eid]])
                select_scope(category, scope, positions, reason)

        def covered(eid, category):
            return ((category, eid) in scoped_ids or
                    any((key, category) in selected for key in self.blocks.ancestry.get(eid, [])))
        # Only generic chapter locations need local signal decisions. A direct
        # chapter remains complete even if one of its lines looks irrelevant.
        broad = [c for c in self.candidates if not covered(c['unit']['element_id'], c['category'])
                 and not (c['category'] == 'B' and self.blocks.element_section[c['unit']['element_id']] in empty_guides)]
        # Keep complete clauses and explicitly linked conditions within the same section.
        groups = {}
        for candidate in broad:
            if not candidate['weak']:
                continue
            unit = self.index.units[candidate['index']]
            eid = unit.element.element_id
            section_key = self.blocks.element_section[eid]
            position = self.index.element_positions[eid]
            positions = list(groups_by_element.get(eid, [position]))
            if unit.element.kind == 'table':
                item = self.index.full_range(candidate['index'])
                context = '\n'.join(dict.fromkeys(filter(None, [item.context, item.text])))
                partial = (item.start, item.end) != (0, len(unit.element.text)) and item.row is None
            else:
                previous = positions[0] - 1
                if previous >= 0 and self.blocks.element_section.get(elements[previous].element_id) == section_key:
                    if re.match(r'^\s*(?:仅在|若|如果|除非|除.{1,35}另有约定)', elements[previous].text):
                        positions.insert(0, previous)
                following = positions[-1] + 1
                if following < len(elements) and self.blocks.element_section.get(elements[following].element_id) == section_key:
                    if re.match(r'^\s*(?:但(?:是|上述|前款)|例外[：:]|上述要求不适用|前款不适用)', elements[following].text):
                        positions.append(following)
                context = '\n'.join(elements[pos].text for pos in positions)
                partial = False
            key = (candidate['category'], section_key, context, partial)
            groups.setdefault(key, []).append(candidate)
        async def screen(item):
            (category, section_key, context, excerpted), candidates = item
            path = self.blocks.nodes[section_key].path
            description = ('本次寻找的内容：\n' + CATEGORY_CONTENT[category] +
                '\n截取内容所属章节：\n' + ' / '.join(path) + '\n本次发现的线索：\n' +
                '、'.join(dict.fromkeys(hit for c in candidates for hit in c['hits'])))
            limit = self.config.local_context_chars
            if len(context) > limit or not self.runner.fits('E00', TextMaterial(context, description)):
                candidate = candidates[0]
                unit = self.index.units[candidate['index']]
                focus = unit.element.text if unit.element.kind != 'table' else context
                if len(focus) <= limit and self.runner.fits('E00', TextMaterial(focus, description)):
                    context = focus
                else:
                    signal = LOCAL[category].search(unit.text)
                    center = max(0, context.find(unit.text)) + (signal.start() if signal else 0)
                    start = max(0, center - limit // 3)
                    context = context[start:start+limit]
                excerpted = True
            if excerpted:
                context = '【局部节选，边界可能省略条件；不足以排除时请待核】\n' + context
            material = TextMaterial(context, description)
            if not self.runner.fits('E00', material):
                return candidates, '待核', None, '局部材料超出输入预算；未排除'
            result = await self.runner.attempt('E00', material, [candidate_id], '局部判断')
            state = result['text'].strip().splitlines()[0].strip() if result else '待核'
            if state not in {'保留', '排除', '待核'}:
                state = '待核'
            if excerpted and state == '排除':
                # The selected unit may contain other distant signals. A local
                # excerpt cannot authorize discarding the entire unsent unit.
                state = '待核'
            return candidates, state, result, None
        decisions = {}
        records = []
        for candidates, state, result, error in await self.parallel(screen, groups.items()):
            for c in candidates:
                decisions[(c['category'], c['index'])] = state
            record = {'category': candidates[0]['category'], 'unit_ids': [c['unit']['unit_id'] for c in candidates],
                'decision': state, 'artifact_id': result['artifact_id'] if result else None, 'error': error}
            records.append(record)
            if state == '待核':
                self.note('E00', record['unit_ids'], error or '局部判断待核或失败；未排除')
            if result:
                self.controls.append(result['artifact_id'])
        self.save('local_screening', records, [candidate_id] + self.controls)
        for c in broad:
            if decisions.get((c['category'], c['index'])) == '排除':
                continue
            eid = c['unit']['element_id']
            reason = '位置内线索：' + '、'.join(c['hits'])
            if c['scope'] == 'local_screened_source':
                positions = groups_by_element.get(eid, [self.index.element_positions[eid]])
                select_scope(c['category'], c['scope'], positions, reason)
            else:
                select(self.blocks.element_section[eid], c['category'], reason)
        # Same-category descendants are already owned by a selected ancestor.
        # Keep their evidence but never process overlapping body twice.
        collapsed = {}
        for (key, category), reasons in selected.items():
            node = self.blocks.nodes[key]
            ancestors = []
            parent = node.parent
            while parent:
                ancestors.append(parent)
                parent = self.blocks.nodes[parent].parent
            owner = next((p for p in reversed(ancestors) if (p, category) in selected), key)
            collapsed.setdefault((owner, category), []).extend(reasons)
        located = [self.blocks.located(key, category, list(dict.fromkeys(reasons)))
                   for (key, category), reasons in sorted(collapsed.items(),
                       key=lambda item:(self.blocks.nodes[item[0][0]].positions[0], item[0][1]))]
        located.extend(self.scoring_tables(covered))
        located = self.add_scoped_ranges(located, scoped)
        scoring_scopes, scoring_links = {}, []
        for source, label, positions, issue in scoring_references(self.index, self.blocks, located):
            scoring_links.append({'reference_element_id': source, 'label': label, 'issue': issue,
                                  'target_element_ids': [elements[pos].element_id for pos in positions]})
            if issue:
                self.note('技术评分引用定位', [source], label + '：' + issue)
            else:
                scope = ('B', 'referenced_scoring_requirements', tuple(positions))
                scoring_scopes.setdefault(scope, []).append('技术评分条款引用：' + label)
        if scoring_links:
            self.controls.append(self.save('scoring_references', scoring_links, [candidate_id] + self.controls))
            located = self.add_scoped_ranges(located, scoring_scopes)
            for item in located:
                if item.category != 'B':
                    continue
                ids = {element.element_id for element in item.document.elements}
                applicable = [link for link in scoring_links if ids.intersection(link['target_element_ids'])]
                if applicable:
                    item.document.metadata['scoring_reference_context'] = applicable
        located.sort(key=lambda item: (item.document.elements[0].order, item.category))
        self.selected = [r.record() for r in located]
        aid = self.save('selected_ranges', {'ranges': self.selected}, [candidate_id] + self.controls)
        return located, aid

    async def anchors(self, task_material, source, parents, name):
        result = await self.runner.attempt('E02', task_material, parents, name)
        if not result:
            return None
        for round_no in range(2):
            try:
                if result.get('no_content'):
                    return result
                records = fields(result['text'])
                matches = [match_anchors(source, r) for r in records]
                aid = self.save('anchor_matches_' + identity('', [name, result['artifact_id']]),
                    {'records': records, 'matches': matches}, parents + [result['artifact_id']])
                if all(m['status'] == 'unique' for m in matches):
                    # Keep only exact source substrings; provenance is block-level.
                    excerpts = sorted({(m['matches'][0]['start'], m['matches'][0]['end']) for m in matches})
                    text = '\n\n'.join(source[a:b] for a, b in excerpts)
                    return {**result, 'text': text, 'artifact_id': aid}
                error = '锚点未唯一匹配：' + ','.join(m['status'] for m in matches)
            except ValueError as exc:
                error = str(exc)
            if round_no == 0:
                revised = await self.runner.attempt('E02', with_feedback(task_material, '上次匹配问题：' + error),
                    parents + [result['artifact_id']], name + ':修正锚点')
                if revised:
                    result = revised
                    continue
            self.note('E02', name, error + '；回退对应类别的完整块整理')
            return None

    async def summarize(self, category, items, *, force=False):
        from .adaptive_text import AdaptiveText
        return await AdaptiveText(self.runner).consolidate(category, items, force=force)
