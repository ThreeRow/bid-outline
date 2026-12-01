"""Position evidence admits a complete structural block, never selected lines."""
import asyncio
import json
from pathlib import Path

from bid_outline.document.section_blocks import SectionBlocks
from bid_outline.document.source_index import SourceIndex
from test_collaborative_extraction import document, execute


def test_procurement_fields_survive_without_a_chapter_and_keep_flattened_values(tmp_path):
    front = ['第二章 投标人须知']
    doc = document([
        ([], '7.采购需求：提供动力推进设备及配套控制系统，详见第三章。'),
        ([], '8.合同履行期限：自合同签订起至完成国家验收为止。'),
        ([], '9.公告期限：自本公告发布之日起五日。'),
        (front, '730 日历天'), (front, '1.3.2'), (front, '服务期限'),
        (front, '质量标准'), (front, '合格'), (front, '安全目标'), (front, '零事故'),
        (front, '政府采购政策'),
    ])
    result, _ = asyncio.run(execute(tmp_path, doc, [], directory_assistance=False, stop_after='candidates'))
    c = [row['element_ids'] for row in result['located_ranges'] if row['category'] == 'C']
    assert c == [['e0'], ['e1'], ['e3', 'e5'], ['e6', 'e7'], ['e8', 'e9']]


def test_technical_scoring_references_keep_numbered_clauses_and_marked_table(tmp_path):
    demand = ['第四章 采购需求', '技术要求']
    scoring = ['第五章 评标标准']
    doc = document([
        (demand, '8.1人员技术培训方案'),
        (demand, '培训前摸底，结课按实际操作考核。'),
        (demand, '8.2售后服务方案'),
        (demand, '此处未被明确引用。'),
        (demand, '标注“▲”的内容为重要参数，在评标标准处扣分。'),
        (demand, '1、检测设备（一期实施）'),
        (demand, '| 参数 | 说明 |\n| 检测 | ▲精度不得低于规定值 |'),
        (scoring, '根据第四章第8条第8.1款中的“人员技术培训方案”评估。'),
        (scoring, '打▲的指标有一项不符合扣1分。'),
    ])
    doc.elements[6].kind = 'table'
    result, _ = asyncio.run(execute(tmp_path, doc, [], directory_assistance=False, stop_after='candidates'))
    selected = {eid for row in result['located_ranges'] if row['category'] == 'B'
                for eid in row['element_ids']}
    assert selected == {'e0', 'e1', 'e5', 'e6', 'e7', 'e8'}
    references = json.loads((tmp_path / 'stages/scoring_references.json').read_text())
    assert [(row['reference_element_id'], row['target_element_ids']) for row in references] == [
        ('e7', ['e0', 'e1']), ('e8', ['e5', 'e6']),
    ]


def test_directory_positions_do_not_duplicate_reader_sections(tmp_path):
    doc = document([
        ([], '第三章 投标资料表'),
        (['第三章 投标资料表'], '第三章 投标资料表'),
        (['第三章 投标资料表'], '按技术参数响应程度评审。'),
    ])
    doc.metadata['reader_sections'] = [{'id': 'S00001', 'parent_id': None, 'title': '第三章 投标资料表'}]
    for element in doc.elements[1:]:
        element.source_ref.reader_ref['fragment'] = {'section_id': 'S00001'}
    result, client = asyncio.run(execute(
        tmp_path, doc, {'E01': ['B：reader:S00001']}, stop_after='candidates'))
    assert len(client.requests) == 1
    assert [r['element_ids'] for r in result['located_ranges'] if r['category'] == 'B'] == [['e1', 'e2']]


def test_preface_technical_scoring_table_has_its_own_b_range(tmp_path):
    async def run():
        path = ['投标供应商须知前附表']
        doc = document([(path, '附表3 商务评审标准表'), (path, '| 业绩 | 得3分 |'),
                        (path, '附表4 技术评审标准表（综合评分法）'),
                        (path, '技术评审标准表（综合评分法）'),
                        (path, '| 评分项 | 评分指标 | 分值 |\n| 技术方案 | 按完整性进行评审，得标准分值 | 10 |'),
                        (path, '技术评审标准表'), (path, '| 技术方案 | 请填 |  |')])
        for index in (1, 4, 6):
            doc.elements[index].kind = 'table'
        result, _ = await execute(tmp_path, doc, [], directory_assistance=False, stop_after='candidates')
        assert [row['element_ids'] for row in result['located_ranges'] if row['category'] == 'B'] == [['e2', 'e3', 'e4']]

    asyncio.run(run())


def test_generic_score_table_recovers_multiline_items_but_not_guide(tmp_path):
    async def run():
        annex = ['其他要求及附件']
        guide = ['投标文件格式', '技术商务部分评分导读表（格式）']
        doc = document([(annex, '１、评分细则'),
                        (annex, '项目：施工组织设计\n内容完整的得11分。'),
                        (annex, '本表适用于第一标包。'),
                        (annex, '2、采购需求'),
                        (guide, '评审项目 | 响应页码 | 自评分')])
        doc.elements[1].kind = doc.elements[4].kind = 'table'
        result, _ = await execute(tmp_path, doc, {'E01': ['B：' + guide[-1]]}, stop_after='candidates')
        assert [r['element_ids'] for r in result['located_ranges'] if r['category'] == 'B'] == [['e0', 'e1', 'e2']]
        assert any('e4' in r['element_ids'] for r in result['located_ranges'] if r['category'] == 'A')

    asyncio.run(run())


def test_numbered_acceptance_sections_keep_their_own_complete_scope(tmp_path):
    async def run():
        contract = ['合同条款']
        doc = document([(contract + [title], text) for title in ('18.3 竣工验收', '第10条 验收和工程接收', '六、履约验收')
                        for text in (title, '发包人应在申请后15天内完成验收。', '一次性验收。')]
                       + [(contract + ['18.4 竣工验收申请报告'], '发包人应在申请后15天内完成验收。'),
                          (contract + ['18.4 竣工验收申请报告'], '普通邻段。'),
                          (contract + ['质量标准和保证'], '经甲方验收合格后，乙方提供5年质量保证期。'),
                          (contract + ['七、付款方式'], '提交年度研究报告，收到发票后10个工作日内付款。'),
                          (contract + ['七、付款方式'], '收到发票后10个工作日内付款。')])
        result, _ = await execute(tmp_path, doc, [], directory_assistance=False, stop_after='candidates')
        assert [r['element_ids'] for r in result['located_ranges'] if r['category'] == 'C'] == [
            ['e0', 'e1', 'e2'], ['e3', 'e4', 'e5'], ['e6', 'e7', 'e8'], ['e9'], ['e11'], ['e12']]

    asyncio.run(run())


def test_administrative_c_candidate_saves_boolean_screening_flag(tmp_path):
    path = ['履约保证金']
    doc = document([(path, '供应商须提交项目实施方案。')])
    result, _ = asyncio.run(execute(tmp_path, doc, {'E01': ['C：履约保证金'], 'E00': ['保留']},
                                    stop_after='candidates'))
    data = json.loads((tmp_path / 'stages/rule_candidates.json').read_text())
    matches = [row for row in data['candidates'] if row['scope'] == 'local_screened_source']
    assert matches and all(row['weak'] is True for row in matches)
    assert any(row['category'] == 'C' and 'e0' in row['element_ids'] for row in result['located_ranges'])


def test_e00_includes_complete_list_and_exception_as_context(tmp_path):
    async def run():
        path = ['合同条款', '八、资料']
        doc = document([(path, '若试运行未能通过，适用下列约定。'),
                        (path, '交付内容至少包括：'), (path, '（一）完整测试记录。'),
                        (path, '（二）整改复验说明。'), (path, '例外：已确认合格的记录可复用。'),
                        (['合同条款', '九、其他'], '相邻小节不能混入。')])
        _, client = await execute(tmp_path, doc, {'E00': ['保留']}, directory_assistance=False, stop_after='candidates')
        [request] = client.requests
        prompt = request['messages'][-1]['content']
        for element in doc.elements[:-1]:
            assert element.text in prompt
        assert doc.elements[-1].text not in prompt
        assert '八、资料' in prompt and '整改复验' in prompt

    asyncio.run(run())


def test_direct_scoring_chapter_keeps_unmatched_numbered_children(tmp_path):
    async def run():
        text = ('序号：1\n评审项目：总体技术方案\n评审标准：具体如下：\n'
                '（1）范本适配及规则训练；\n（2）AI审查工具提供；\n'
                '（3）运维更新服务；\n（4）主要技术指标；\n评审依据：完整性。')
        doc = document([(['评标办法'],text)])
        doc.elements[0].kind='table'
        doc.elements[0].metadata['table_rows']=[{'text':'1 | 总体技术方案 | 不同形式的原始表格行',
            'cell_ids':['c1'],'row':0,'header':False}]
        result,client = await execute(tmp_path,doc,{'N01-B':['整理完成']},
            directory_assistance=False,stop_after='organized')
        query = client.requests[0]['messages'][-1]['content']
        assert text in query
        assert result['located_ranges'][0]['element_ids']==['e0']
        assert [r['_task_type'] for r in client.requests]==['N01-B']
    asyncio.run(run())


def test_clear_chapters_and_directory_model_need_no_body_keywords(tmp_path):
    async def run():
        doc=document([(['技术需求书'],'（1）甲；\n（2）乙。'),(['特别栏目'],'丙\n丁')])
        result,client=await execute(tmp_path,doc,{'E01':['B：特别栏目']},stop_after='candidates')
        assert len(result['located_ranges'])==2
        assert [(x['category'],x['element_ids']) for x in result['located_ranges']]==[('C',['e0']),('B',['e1'])]
        assert [r['_task_type'] for r in client.requests]==['E01']
    asyncio.run(run())


def test_broad_hint_recovers_whole_subsection_not_unrelated_sibling(tmp_path):
    async def run():
        doc=document([(['合同条款','履约条件'],'投标人承诺提供维护方案。'),
                      (['合同条款','履约条件'],'（1）甲；\n（2）乙；'),
                      (['合同条款','其他约定'],'完全无关的普通文字。')])
        result,_=await execute(tmp_path,doc,[],directory_assistance=False,stop_after='candidates')
        assert result['located_ranges'][0]['element_ids']==['e0','e1']
        assert len(result['located_ranges'])==1
    asyncio.run(run())


def test_reject_only_weak_broad_location_does_not_create_candidate(tmp_path):
    async def run():
        doc=document([(['合同条款'],'至少包括：报价材料。'),(['合同条款'],'无关键词的文字。')])
        result,_=await execute(tmp_path,doc,{'E00':['排除']},directory_assistance=False,stop_after='candidates')
        assert not result['located_ranges']
    asyncio.run(run())


def test_parent_and_child_overlap_collapse_per_category(tmp_path):
    async def run():
        doc=document([(['投标文件格式'],'格式概述'),(['投标文件格式','技术文件'],'甲'),
                      (['投标文件格式','技术文件'],'乙')])
        result,_=await execute(tmp_path,doc,{'E01':['A：投标文件格式\nA：投标文件格式 / 技术文件\nC：投标文件格式 / 技术文件']},
                               stop_after='candidates')
        a=[r for r in result['located_ranges'] if r['category']=='A']
        c=[r for r in result['located_ranges'] if r['category']=='C']
        assert len(a)==len(c)==1
        assert a[0]['element_ids']==['e0','e1','e2']
        assert c[0]['element_ids']==['e1','e2']
    asyncio.run(run())


def test_reader_identity_keeps_duplicate_titles_distinct_and_e01_ambiguous(tmp_path):
    async def run():
        doc=document([(['技术需求书'],'甲'),(['技术需求书'],'乙')])
        for n,e in enumerate(doc.elements):
            e.source_ref.reader_ref['fragment']={'section_id':f'S{n}','chapter_id':f'S{n}'}
        result,_=await execute(tmp_path,doc,{'E01':['C：技术需求书','C：技术需求书']},stop_after='candidates')
        assert result['status']=='incomplete'
        assert [(r['range_id'],r['element_ids']) for r in result['located_ranges']]==[
            ('reader:S0:C',['e0']),('reader:S1:C',['e1'])]
    asyncio.run(run())


def test_reader_catalog_parents_and_original_document_stay_intact():
    doc=document([(['采购需求'],'前言'),(['采购需求','实施方案'],'内容'),(['采购需求','其他'],'尾部')])
    doc.metadata['reader_sections']=[{'id':'s0','parent_id':None},{'id':'s1','parent_id':'s0'},
                                    {'id':'s2','parent_id':'s0'}]
    for e,sid in zip(doc.elements,['s0','s1','s2']):
        e.source_ref.reader_ref['fragment']={'section_id':sid,'chapter_id':'s0'}
    doc.elements[1].kind='table'
    doc.elements[1].metadata['table_rows']=[{'text':'different pipe text'}]
    before=doc.model_dump(mode='json')
    blocks=SectionBlocks(SourceIndex(doc))
    candidate=blocks.document_for('reader:s0')
    assert [e.text for e in candidate.elements]==['前言','内容','尾部']
    assert candidate.elements[1].kind=='expanded_table_text'
    assert candidate.elements[1].metadata['table_rows']==[]
    assert doc.model_dump(mode='json')==before


def test_real_s24_scoring_requirements_survive_candidate_and_model_input(tmp_path):
    root=Path(__file__).resolve().parents[2]
    path=root/'reviews/document_reading_location_24_20261109/S24/extraction/document.json'
    if not path.exists():
        import pytest
        pytest.skip('local reading artifact unavailable')
    from bid_outline.domain import Document
    from bid_outline.document.token_chunks import token_chunks
    doc=Document.model_validate(json.loads(path.read_text()))
    table=next(e for e in doc.elements if e.element_id=='F000426')
    blocks=SectionBlocks(SourceIndex(doc))
    key=blocks.element_section[table.element_id]
    candidate=blocks.document_for(key)
    assert next(e.text for e in candidate.elements if e.element_id==table.element_id)==table.text
    chunks=token_chunks(candidate,allowance=lambda c:1000,text_tokens=len,fits=lambda c:len(c.text)<=1000)
    owned=[]
    for c in chunks:
        for ref in c.owned_refs:
            if table.element_id in ref.element_ids:
                span=ref.reader_ref['element_text_range']
                owned.append((span['start'],span['end']))
    assert ''.join(table.text[a:b] for a,b in sorted(owned))==table.text
    for phrase in ['（1） 招标文件范本适配及审查规则训练；','（2） AI合规审查工具提供；',
                   '（3） 运维更新服务；','（4） 主要技术指标；']:
        assert phrase in table.text


def test_explicit_chapter_survives_weak_irrelevant_line_without_e00(tmp_path):
    async def run():
        doc=document([(['采购需求'],'至少包括：商务材料。'),(['采购需求'],'（1）甲；\n（2）乙。')])
        result,client=await execute(tmp_path,doc,[],directory_assistance=False,stop_after='candidates')
        assert not client.requests
        assert len(result['located_ranges'])==1
        assert result['located_ranges'][0]['element_ids']==['e0','e1']
    asyncio.run(run())


def test_fallback_repeated_heading_title_keeps_separate_blocks():
    doc=document([(['技术需求书'],'技术需求书'),(['技术需求书'],'甲'),
                  (['技术需求书'],'技术需求书'),(['技术需求书'],'乙')])
    doc.elements[0].metadata['role']='heading'
    doc.elements[2].metadata['role']='heading'
    blocks=SectionBlocks(SourceIndex(doc))
    assert len(blocks.nodes)==2
    assert [node.positions for node in blocks.nodes.values()]==[[0,1],[2,3]]


def test_same_top_level_independent_subsections_are_not_recombined(tmp_path):
    async def run():
        doc=document([(['合同条款','甲'],'投标人承诺提供甲方案。'),(['合同条款','甲'],'甲的无关键词子项'),
                      (['合同条款','乙'],'投标人承诺提供乙方案。'),(['合同条款','乙'],'乙的无关键词子项')])
        result,client=await execute(tmp_path,doc,{'N01-C':['甲整理','乙整理'],'E03-C':['统一要求']},
                                    directory_assistance=False,stop_after='organized')
        inputs=[r['messages'][-1]['content'] for r in client.requests if r['_task_type']=='N01-C']
        assert len(inputs)==2
        assert '甲的无关键词子项' in inputs[0] and '乙的无关键词子项' not in inputs[0]
        assert '乙的无关键词子项' in inputs[1] and '甲的无关键词子项' not in inputs[1]
        assert result['organized']['C']=='统一要求'
    asyncio.run(run())


def test_local_screening_keeps_duplicate_reader_sections_separate(tmp_path):
    async def run():
        doc=document([(['合同条款'],'至少包括：报价甲。'),(['合同条款'],'至少包括：响应乙。')])
        for n,e in enumerate(doc.elements):
            e.source_ref.reader_ref['fragment']={'section_id':f'S{n}','chapter_id':f'S{n}'}
        result,client=await execute(tmp_path,doc,{'E00':['排除','保留']},
                                    directory_assistance=False,stop_after='candidates')
        calls=[r['messages'][-1]['content'] for r in client.requests]
        assert len(calls)==2
        assert '报价甲' in calls[0] and '响应乙' not in calls[0]
        assert '响应乙' in calls[1] and '报价甲' not in calls[1]
        assert result['located_ranges'][0]['element_ids']==['e1']
    asyncio.run(run())


def test_cross_category_submission_evidence_selects_complete_table_for_a(tmp_path):
    async def run():
        text = ('| 实施方案 | 投标人编制的系统集成及实施方案至少包括下列内容，'
                '提供详细部署图、拓扑图，以及项目集成管理方案（进度计划、人员组织、质量管理等）。 | 是 |')
        doc = document([(['第五部分 采购需求', '四、实施方案'], text)])
        doc.elements[0].kind = 'table'
        result, _ = await execute(tmp_path, doc, [], directory_assistance=False, stop_after='candidates')
        record = next(row for row in result['located_ranges'] if row['category'] == 'A')
        assert record['element_ids'] == ['e0']
        assert record['source_scope'] == 'technical_compilation'
        assert '明确技术编制要求' in record['reasons'][0]

    asyncio.run(run())


def test_contract_performance_recovery_excludes_payment_deadlines(tmp_path):
    async def run():
        doc = document([(['合同条款', '技术服务和保修责任'], '乙方应提供24小时应急抢修保障服务。'),
                        (['合同条款', '竣工结算'], '发包人应在签发竣工付款证书后的14天内完成付款。'),
                        (['投标人须知', '询问、质疑与投诉'], '供应商应提供营业执照等证明。')])
        result, client = await execute(tmp_path, doc, {'E00': ['排除']}, directory_assistance=False,
                                       stop_after='candidates')
        c_ranges = [row for row in result['located_ranges'] if row['category'] == 'C']
        assert [row['element_ids'] for row in c_ranges] == [['e0']]
        assert [call['_task_type'] for call in client.requests] == ['E00']

    asyncio.run(run())


def test_referenced_split_title_technical_annex_is_recovered_with_auditable_range(tmp_path):
    async def run():
        fixture = Path(__file__).resolve().parents[2] / 'test_inputs' / 'reading_24_20261118_Markdown表格版_全部输出' / 'S14'
        if not fixture.exists():
            import pytest
            pytest.skip('local reading artifact unavailable')
        from bid_outline.document.readers import read_document
        result, _ = await execute(tmp_path, read_document(fixture), [], directory_assistance=False,
                                  stop_after='candidates')
        annex = next(row for row in result['located_ranges'] if row['source_scope'] == 'referenced_technical_annex')
        assert annex['element_ids'] == [f'F{i:06}' for i in range(406, 468)]
        candidates = json.loads((tmp_path / 'stages' / 'rule_candidates.json').read_text())
        assert candidates['technical_annexes'][0]['reference_element_ids'] == ['F000248']
        assert candidates['technical_annexes'][0]['matched_heading_element_ids'] == ['F000406']

    asyncio.run(run())


def test_referenced_annex_ends_at_next_attachment_and_duplicate_titles_are_pending(tmp_path):
    async def run():
        demand = ['项目需求']
        appendix = ['响应文件格式', '其他材料']
        doc = document([(demand, '技术条件见《附件二：机房改造技术规范书》。'),
                        (appendix, '附件二：机房改造技术规范书'),
                        (appendix, '工程保修期两年。'),
                        (appendix, '附件三：合同格式'),
                        (appendix, '合同外围材料。')])
        result, _ = await execute(tmp_path / 'unique', doc, [], directory_assistance=False, stop_after='candidates')
        assert [row['element_ids'] for row in result['located_ranges'] if row['category'] == 'C'] == [
            ['e0'], ['e1', 'e2']]
        doc.elements[3].text = doc.elements[1].text
        result, _ = await execute(tmp_path / 'ambiguous', doc, [], directory_assistance=False,
                                  stop_after='candidates')
        assert [row['element_ids'] for row in result['located_ranges'] if row['category'] == 'C'] == [['e0']]
        assert any('匹配到 2 处' in row.get('error', '') for row in result['unprocessed_ranges'])

    asyncio.run(run())


def test_scoped_compilation_keeps_list_items_and_deduplicates_direct_parent(tmp_path):
    async def run():
        demand = ['项目需求']
        doc = document([(demand, '投标文件中须提供实施方案，包括：'),
                        (demand, '（一）人员分工'), (demand, '（二）部署步骤'),
                        (demand, '按技术偏离表格式填写。'), (demand, '中标人应在验收时提交实施方案。')])
        result, _ = await execute(tmp_path / 'scoped', doc, [], directory_assistance=False, stop_after='candidates')
        assert [row['element_ids'] for row in result['located_ranges'] if row['category'] == 'A'] == [['e0', 'e1', 'e2']]
        result, _ = await execute(tmp_path / 'direct', doc, {'E01': ['A：项目需求']}, stop_after='candidates')
        a = [row for row in result['located_ranges'] if row['category'] == 'A']
        assert [row['element_ids'] for row in a] == [['e0', 'e1', 'e2', 'e3', 'e4']]
        assert any('明确技术编制要求' in reason for reason in a[0]['reasons'])

    asyncio.run(run())


def test_bid_stage_design_and_disclosure_are_scoped(tmp_path):
    demand = ['采购需求']
    doc = document([
        (demand, '投标人须根据图纸，在不改变主体结构的前提下进行二次设计，投标人在投标文件中提供的方案为招标评审的方案。'),
        (demand, '投标人应在投标文件中明确密封加盖系统负压的检测方法和数值。'),
        (demand, '中标人应在验收前明确密封加盖系统负压的检测方法和数值。'),
        (demand, '投标人应在投标文件中明确报价。'),
    ])
    result, _ = asyncio.run(execute(tmp_path, doc, [], directory_assistance=False, stop_after='candidates'))
    assert [row['element_ids'] for row in result['located_ranges'] if row['category'] == 'A'] == [
        ['e0'], ['e1'],
    ]


def test_service_plan_reference_recovers_each_lot_without_its_assessment(tmp_path):
    instructions, demand, scoring = ['投标人须知'], ['采购需求'], ['评标办法']
    doc = document([
        (instructions, '15.2.2.3 服务方案及其他要求；（根据各标段采购内容要求提供）'),
        (demand, '标段一：水质运维'),
        (demand, '3. 服务方案要求'),
        (demand, '3.1 运维实施方案：（1）组织方案；（2）备机保供。'),
        (demand, '4. 工作考核方式'),
        (demand, '响应不及时每次扣5分。'),
        (demand, '标段二：视频运维'),
        (demand, '（三）服务方案要求'),
        (demand, '1、运维实施方案：'),
        (demand, '（一）巡检频次'),
        (demand, '（二）设备异常处理'),
        (demand, '（四）商务要求'),
        (demand, '标段三：运行监测'),
        (demand, '履约时每月提交监测报告。'),
        (scoring, '标段一'),
        (scoring, '每个运维实施方案评分项1分。'),
    ])
    result, _ = asyncio.run(execute(tmp_path, doc, [], directory_assistance=False, stop_after='candidates'))
    plans = [row for row in result['located_ranges'] if row['source_scope'] == 'referenced_service_plan']
    assert [row['element_ids'] for row in plans] == [['e1', 'e2', 'e3'], ['e6', 'e7', 'e8', 'e9', 'e10']]
    assert all(row['category'] == 'A' for row in plans)
    assert any('匹配到 0 处' in row['error'] and 'e12' in row['scope'] for row in result['unprocessed_ranges'])
