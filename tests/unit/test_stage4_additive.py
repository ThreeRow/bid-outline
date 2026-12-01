import json

import pytest

from bid_outline.domain import Document, DocumentElement, SourceRef
from bid_outline.model.directory_labels import fields
from bid_outline.model.text_directory import parse, paths, render
from bid_outline.workflow import deviation_forms, framework_fusion, stage4_dimensions
from bid_outline.workflow.framework_support import (
    bound_formats, clean_scope, excluded_scope_paths, format_basis, repair_format,
    restore_annex_positions, restore_numbered_peers,
)
from bid_outline.workflow.stage4_dimensions import add_source_dimensions, apply_choices, material, offered, targets
from bid_outline.workflow.stage4_evidence import (
    anchored_records, conditional_limits, missing_proofs, proof_requirements, source_units, supplement,
)
from bid_outline.workflow.whole_adoption import merge_whole


def nodes(text):
    assert parse(text, allow_flat=True).status == 'parse'
    return parse(text, allow_flat=True).roots


def source(text, section=(), ident='source', context=()):
    return {'text': text, 'context': list(context), 'source': {'element_ids': [ident], 'section_path': list(section)}}


def test_g02_assembles_independent_relations_and_keeps_failed_branches():
    a = nodes('# 技术方案\n# 项目实施\n# 服务需求响应表')
    b = nodes('# 解决方案\n## 架构\n# 部署计划\n## 环境\n# 售后服务\n## 响应流程\n# 项目培训')
    branches = [(f'B{i:02d}', node, f'source-{i}', '') for i, node in enumerate(b, 1)]
    targets = framework_fusion.recipients(a, [])
    assert set(targets) == {'A01', 'A02'}
    decisions, invalid = framework_fusion.relation_rows(
        'B01：合并：A01\nB02：挂接：A02\nB04：挂接：A03\nB99：并列', branches, targets)
    records = framework_fusion.assemble(a, targets, branches, decisions)
    assert invalid == ['B99：并列']
    assert [record['action'] for record in records] == ['合并', '挂接', '并列', '并列']
    assert all(record.get('reason') for record in records[2:])
    assert render(a) == ('技术方案\n  架构\n项目实施\n  部署计划\n    环境\n服务需求响应表\n'
                         '售后服务\n  响应流程\n项目培训')


def test_g02_does_not_erase_distinct_scoring_topics_by_merging_them_into_one_title():
    a = nodes('# 服务承诺\n# 技术方案')
    b = nodes('# 需求理解\n# 项目培训\n# 售后服务')
    branches = [(f'B{i:02d}', node, 'source', '') for i, node in enumerate(b, 1)]
    targets = framework_fusion.recipients(a, [])
    decisions, _ = framework_fusion.relation_rows(
        'B01：合并：A02\nB02：合并：A02\nB03：合并：A01', branches, targets)
    records = framework_fusion.assemble(a, targets, branches, decisions)
    assert [record['action'] for record in records] == ['并列'] * 3
    assert render(a) == '服务承诺\n技术方案\n需求理解\n项目培训\n售后服务'


def test_a_numbered_source_keeps_siblings_even_if_markdown_is_valid():
    section = ['第六章 投标文件格式']
    formats = [source(title, section, str(i)) for i, title in enumerate((
        '十三、技术要求响应及偏离表（格式附后）', '十四、商务要求响应及偏离表（格式附后）',
        '十五、开标一览表（格式附后）', '十六、技术方案、服务承诺、培训承诺等'))]
    candidate = nodes('# 十三、技术要求响应及偏离表\n## 十四、商务要求响应及偏离表\n'
                      '### 十五、开标一览表\n#### 十六、技术方案、服务承诺、培训承诺等')
    assert restore_numbered_peers(candidate, formats)
    assert len(candidate) == 4 and all(not node.children for node in candidate)


def test_source_annex_templates_remain_peers_and_proof_only_annex_is_not_restored():
    section = ['第六章 附件']
    raw = [source(text, section, str(i)) for i, text in enumerate((
        '附件10：《技术需求书》要求提供的证明材料', '附件11：技术方案', '附件12：项目团队人员',
        '注：须随表提供证件。附件13：售后服务与培训方案', '附件14：增值服务'))]
    candidate = nodes('# 附件11：技术方案\n## 售后服务与培训方案\n## 附件14：增值服务')
    assert restore_annex_positions(candidate, raw)
    assert render(candidate) == '附件11：技术方案\n附件12：项目团队人员\n附件13：售后服务与培训方案\n附件14：增值服务'


def test_deviation_forms_take_the_literal_template_and_preserve_misplaced_branches():
    original = [source('3.技术要求响应及偏离表（格式见附件3）', ['投标文件格式', '基本目录']),
                source('技术要求响应及偏离表、商务要求响应及偏离表', ['投标文件的编制']),
                source('附件3 技术要求响应及偏离表', ['投标文件格式']),
                source('5.可选技术偏离表（如有）', ['投标文件格式'])]
    forms = deviation_forms.registered_forms(original)
    candidate = nodes('# 技术要求响应及偏离表\n## 备注\n## 部署方案\n# 可选技术偏离表（如有）\n'
                      '# 非★号条款偏离表\n# 技术培训')
    repaired, removed = deviation_forms.reconcile(candidate, forms, restore_missing=True)
    assert len(removed) == 3
    assert render(repaired) == '附件3 技术要求响应及偏离表\n部署方案\n技术培训'
    assert render(deviation_forms.visible_roots(repaired)) == '部署方案\n技术培训'


def test_title_metadata_retains_optionality_and_scoring_notes():
    meta = fields('附件 １２-２：巡检工作（施工类、检查类、监管类等）（如有）（5分）')
    assert meta == {'original_title': '附件 １２-２：巡检工作（施工类、检查类、监管类等）（如有）（5分）',
                    'display_title': '巡检工作', 'attachment_number': '12-2', 'coverage_note': '施工类、检查类、监管类等',
                    'condition': '如有', 'score': '5分'}
    assert fields('传感器（5 V）')['display_title'] == '传感器（5 V）'


def test_a_raw_list_restores_same_parent_order_and_omission_even_if_n01_missed_it():
    root = '技术标部分'
    raw = [source('三、' + root, ['三、' + root]), source('Q1、附件4-1 技术响应表', ['三、' + root]),
           source('Q2、附件4-2 项目团队安排', ['三、' + root]), source('Q3、其他', ['三、' + root])]
    organized = [{'text': '技术标部分\n  附件4-1 技术响应表', 'artifact_id': 'organized'}]
    basis = format_basis(organized, raw)
    candidate = nodes('目录\n  技术标部分\n    附件4-2 项目团队安排\n    附件4-1 技术响应表')
    changes, pending = repair_format(candidate, basis)
    assert not pending and {c['action'] for c in changes} == {'restore_order', 'restore_missing'}
    fixed, actions = clean_scope(candidate, bound_formats(candidate, basis))
    assert render(fixed) == '技术标部分\n  附件4-1 技术响应表\n  附件4-2 项目团队安排\n  其他'
    assert actions[0]['path'] == ['目录']
    assert repair_format(candidate, basis) == ([], [])


def test_scope_preserves_technical_descendants_and_does_not_guess_wrong_parent():
    roots = nodes('资格证明\n  原厂技术支持承诺函\n开标一览表\n技术标部分\n  配置清单（不含报价）')
    fixed, _ = clean_scope(roots, [])
    assert render(fixed) == '资格证明\n  原厂技术支持承诺函\n配置清单（不含报价）'
    wanted = [[{'path': ('交付技术方案', '技术响应表'), 'title': '技术响应表'}]]
    different = nodes('交付技术方案\n  验收\n部署技术方案\n  技术响应表')
    changes, pending = repair_format(different, wanted)
    assert not changes and pending


def test_explicit_format_list_moves_existing_subtree_without_copying_it():
    section = ['二、技术文件']
    raw = [source(section[0], section, 'p'), source('T1、总体实施方案', section, 'a'),
           source('T2、服务承诺', section, 'b')]
    basis = format_basis([{'text': '技术文件\n总体实施方案\n服务承诺', 'artifact_id': 'a'}], raw)
    roots = nodes('技术文件\n服务承诺\n总体实施方案\n  原有联调义务')
    changes, pending = repair_format(roots, basis)
    assert not pending and sum(c['action'] == 'restore_parent' for c in changes) == 2
    assert render(roots) == '技术文件\n  总体实施方案\n    原有联调义务\n  服务承诺'
    assert repair_format(roots, basis) == ([], [])
    ambiguous = nodes('技术文件\n总体实施方案\n包二\n  总体实施方案')
    changes, pending = repair_format(ambiguous, basis)
    assert pending and all(c['action'] != 'restore_parent' for c in changes)


def test_mandatory_peer_list_does_not_make_one_peer_the_parent():
    raw = [source('投标文件的技术部分中必须包括的内容\n说明与要求：\n1. 概述\n2. 实施方案\n3. 产品介绍', ident='row')]
    organized = [{'text': '实施方案\n  概述\n  产品介绍', 'artifact_id': 'a'}]
    roots = nodes('实施方案\n  概述\n  产品介绍\n    设备清单\n  运维规划')
    changes, pending = repair_format(roots, format_basis(organized, raw))
    assert not pending and sum(c['action'] == 'restore_parent' for c in changes) == 2
    assert render(roots) == '概述\n实施方案\n  运维规划\n产品介绍\n  设备清单'


def test_a_format_recovery_excludes_supplied_proofs_and_numbered_instructions():
    raw = [source('投标文件的技术部分中必须包括的内容\n1. 技术要求响应及偏离表（格式见附件2）\n'
                  '2. 人员证明材料（加盖公章）\n3. 项目实施方案\n4. 资格证明文件', ident='format'),
           source('1. 售后服务安排\n2. 技术服务能力', ['三、响应文件的编制'], ident='instructions')]
    roots = nodes('项目实施方案')
    changes, pending = repair_format(roots, format_basis([], raw))
    assert not pending and [entry['action'] for entry in changes] == ['restore_missing']
    assert render(roots) == '技术要求响应及偏离表（格式见附件2）\n项目实施方案'


def test_document_shell_lift_keeps_technical_branch_and_rebases_removals():
    roots = nodes('竞争性谈判响应文件\n  附件三、开标一览表\n  服务方案\n    验收计划\n  技术响应表')
    scoped, actions = clean_scope(roots, [])
    assert render(scoped) == '服务方案\n  验收计划\n技术响应表'
    assert ('附件三、开标一览表',) in excluded_scope_paths(actions)
    duplicate = nodes('投标文件\n  服务方案\n服务方案')
    kept, _ = clean_scope(duplicate, [])
    assert render(kept) == render(duplicate)


def test_whole_candidate_retains_old_and_local_additions_while_form_stays_independent():
    previous = nodes('项目实施方案\n  培训安排\n技术条款总体响应表\n  偏离说明\n服务计划\n  交接义务')
    answer = nodes('实施方案\n  验收记录\n技术条款总体响应表\n  新实施方案\n服务计划\n  巡检安排')
    alias = {'a_path': ['项目实施方案'], 'b_title': '实施方案'}
    roots, audit = merge_whole(previous, answer, correspondences=[alias])
    actual = {path for path, _ in paths(roots)}
    assert {path for path, _ in paths(previous)} <= actual
    assert ('项目实施方案', '验收记录') in actual and ('服务计划', '巡检安排') in actual
    assert ('技术条款总体响应表', '新实施方案') not in actual and audit['pending']
    replayed, decision = merge_whole(roots, answer, correspondences=[alias])
    assert render(roots) == render(replayed) and not decision['additions']


def test_proof_inventory_precedes_candidate_and_preserves_object_binding():
    row = source('7.工业级以太网交换机：\n①参数满足得分；\n注：须提供售后服务承诺函。 | 6')
    current = nodes('设备方案\n  工业级以太网交换机\n售后服务方案')
    obligations = proof_requirements(current, [row])
    assert [r['proof'] for r in missing_proofs(current, obligations)] == ['售后服务承诺函']
    bad = nodes('设备方案\n  工业级以太网交换机\n售后服务方案\n  售后服务承诺函')
    corrected, audit = merge_whole(current, bad, proofs=obligations)
    assert render(corrected) == render(current) and audit['pending']
    good = nodes('设备方案\n  工业级以太网交换机\n    售后服务承诺函')
    accepted, _ = merge_whole(current, good, proofs=obligations)
    assert missing_proofs(accepted, obligations) == []


def test_full_original_clause_and_shared_exception_are_not_replaced_by_excerpt():
    shared = '计划停机属于例外。'
    raw = [source('仅严重故障：2 小时内响应，4 小时内修复。', context=[shared]),
           source('提供设备交接说明及签收凭证。', context=[shared])]
    records = anchored_records('4 小时内修复。\n提供设备交接说明及签收凭证。', raw)
    text = supplement(records)
    assert text.count(shared) == 1 and '仅严重故障：2 小时内响应，4 小时内修复' in text
    old = nodes('运维方案\n  交接义务')
    wrong = nodes('运维方案\n  4小时内修复\n  巡检安排')
    adopted, pending = merge_whole(old, wrong, conditional=conditional_limits(records))
    assert render(adopted) == '运维方案\n  交接义务\n  巡检安排' and pending['pending']
    valid = nodes('运维方案\n  严重故障\n    4小时内修复')
    adopted, _ = merge_whole(old, valid, conditional=conditional_limits(records))
    assert '严重故障\n    4小时内修复' in render(adopted)


def test_dimensions_use_scored_child_and_suppress_bare_label_and_objective_deductions():
    roots = nodes('包一\n  服务\n    培训方案\n      培训方案针对性\n  安全性、兼容性方案\n  验收方案\n包二\n  培训方案')
    raw = [source('服务 | 2.1 培训方案：根据培训方案贴合本项目实际需求程度和内容是否完整，综合评为优、良、一般；未提交培训安排另扣1分。 | 5',
                  context=['以下方案评分仅适用于包一：']),
           source('安全性、兼容性方案：内容优于需求得5分，符合得3分，否则0分。'),
           source('验收方案：未提交验收记录扣1分。')]
    found = targets(roots, raw)
    assert list(found) == [('包一', '服务', '培训方案')]
    group = [(1, path, target) for path, target in found.items()]
    assert '以下方案评分仅适用于包一' in material(group)
    assert not apply_choices('无\n1：completeness', group)[0]
    changes, rejected = apply_choices('1：targetedness\n1：completeness\n2：completeness', group)
    assert [r['code'] for r in changes] == ['completeness'] and len(rejected) == 1


def test_b_dimensions_keep_axes_with_their_objects_and_reuse_existing_subchapters():
    roots = nodes('# 总体技术方案\n## 需求分析\n### 需求理解准确性\n## 工具功能方案\n'
                  '### 界面美观度\n### 系统对接与权限管理\n#### 接口设计标准')
    rows = [
        source('总体技术方案：根据需求分析的准确性和阐述深度进行评审，从方案的合规性进行评审。'),
        source('3 | 工具功能方案 | 从界面的美观性、易用性，接口的标准规范性进行评审。'
               '\n优评审标准：知识库、规则库配置灵活。操作流程简洁直观。 | 5'),
    ]
    added = add_source_dimensions(roots, rows)
    assert {(change['code'], change['path']) for change in added} == {
        ('depth', ('总体技术方案', '需求分析', '分析深度')),
        ('compliance', ('总体技术方案', '方案合规性')),
        ('usability', ('总体技术方案', '工具功能方案', '界面易用性')),
        ('flexibility', ('总体技术方案', '工具功能方案', '知识库与规则库配置灵活性')),
    }
    groups = [(i, path, target) for i, (path, target) in enumerate(targets(roots, rows).items(), 1)]
    reply = '\n'.join(f'{i}：{code}' for i, _, target in groups for code in target['codes'])
    assert apply_choices(reply, groups) == ([], [])


def test_scored_quality_keeps_separate_axes_and_excludes_thresholds_and_material():
    roots = nodes('# 质量及进度保障措施\n# 应急处置方案\n## 响应时间\n# 服务方案\n## 方案实操性')
    rows = [
        source('质量及进度保障措施：对措施的科学性、合理性、可度量性进行评价。'),
        source('应急处置方案：综合评分：应急措施科学合理，服务响应较及时，并须提供应急保障证明材料，'
               '响应时间≤2小时；服务响应时间滞后得2分。'),
        source('服务方案：服务与需求的契合度、可执行性、可落地性进行评审。'),
    ]
    added = add_source_dimensions(roots, rows)
    titles = {change['path'] for change in added}
    assert titles == {
        ('质量及进度保障措施', '方案科学性'), ('质量及进度保障措施', '方案合理性'),
        ('质量及进度保障措施', '措施可度量性'), ('应急处置方案', '科学合理性'),
        ('应急处置方案', '响应及时性'), ('服务方案', '方案针对性'),
    }
    assert not offered(source('技术指标评审：审查点覆盖率达到100%，审查点准确率达到95%及以上，'
                              '系统界面操作平均响应时间≤2秒，接口须符合国家标准，并提供压力测试报告。'))
    assert not offered(source('数据安全保障方案：包含但不限于数据运营、数据准确性、安全性保障措施，'
                              '进行综合评分。'))
    assert not offered(source('需求分析：产品计量检定准确性达到一级得5分。'))


def test_new_dimension_is_loaded_from_config_for_g01_and_g08(tmp_path, monkeypatch):
    catalog = tmp_path / 'dimensions.json'
    catalog.write_text(json.dumps({
        'subjects': {'运维记录': '运维记录|操作日志'},
        'dimensions': {'traceability_2': {
            'title': '可追溯性',
            'pattern': '可追溯性|追踪能力',
            'aliases': ['记录溯源'],
            'subjects': ['运维记录'],
            'requires_subject': True,
        }},
    }, ensure_ascii=False), encoding='utf-8')
    monkeypatch.setattr(stage4_dimensions, 'RULES', stage4_dimensions.load_catalog(catalog))

    record = source('运维方案：从运维记录的追踪能力进行评审。')
    assert offered(record) == {'traceability_2': '可追溯性'}
    assert not offered(source('运维方案：从追踪能力进行评审。'))
    assert not offered(source('运维方案：从运维记录的记录溯源进行评审。'))

    roots = nodes('# 运维方案\n## 操作日志')
    added, = add_source_dimensions(roots, [record])
    assert added['path'] == ('运维方案', '操作日志', '运维记录可追溯性')
    assert added['code'] == 'traceability_2'

    roots = nodes('# 运维方案\n## 操作日志')
    entries = [(1, path, target) for path, target in targets(roots, [record]).items()]
    assert 'traceability_2=运维记录可追溯性' in material(entries)
    assert apply_choices('1：traceability_2', entries) == ([added], [])
    assert apply_choices('1：traceability_2', entries) == ([], [])

    roots = nodes('# 运维方案\n## 操作日志\n### 记录溯源')
    assert not add_source_dimensions(roots, [record])


def test_dimension_config_reports_undefined_subject(tmp_path):
    catalog = tmp_path / 'dimensions.json'
    catalog.write_text(json.dumps({
        'dimensions': {'traceability': {'title': '可追溯性', 'pattern': '可追溯性', 'subjects': ['运维记录']}},
    }), encoding='utf-8')
    with pytest.raises(ValueError, match=r'维度 traceability 引用了未定义的评审对象'):
        stage4_dimensions.load_catalog(catalog)


def test_b_dimension_reunites_scored_row_across_selected_tables():
    def table(element_id, order, rows):
        return DocumentElement(element_id=element_id, kind='table', order=order, text='',
                               section_path=['技术评审'], source_ref=SourceRef(document_id='doc'),
                               metadata={'table_rows': rows})

    first = '质量及进 | 根据投标人提供的项目实施方案（含计划、'
    document = Document(document_id='doc', source_hash='hash', reader_name='fixture', elements=[
        table('page1', 0, [{'row': 8, 'text': first, 'cell_ids': ['c8']}]),
        table('page2', 1, [
            {'row': 0, 'header': True, 'cell_ids': ['c1'],
             'text': ' |  | 度保障措施（5 分） | 管理），对其质量与进度保障措施的科学性、合理性、'
                     '可度量性进行评价：\n1.优秀。项目计划详尽，得5分。'},
            {'row': 1, 'text': '售后服务方案 | 按服务内容完整性进行评审。', 'cell_ids': ['c2']},
        ]),
    ])
    selected = [{'category': 'B', 'range_id': 'r1', 'element_ids': ['page1', 'page2']}]
    records = source_units(document, selected, 'artifact', 'B')
    assert records[0]['text'] == first
    roots = nodes('# 质量及进度保障措施\n# 售后服务方案')
    additions = add_source_dimensions(roots, records)
    assert {change['code'] for change in additions} == {'scientificity', 'rationality', 'measurability', 'completeness'}
    science = next(change for change in additions if change['code'] == 'scientificity')
    assert science['path'][0] == '质量及进度保障措施'
    assert [(ref['element_ids'], ref['row']) for ref in science['evidence']] == [(['page1'], 8), (['page2'], 0)]
