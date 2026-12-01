import pytest

from bid_outline.workflow.ab_directory.sequential_draft import draft_evidence
from bid_outline.workflow.ab_directory.sequential_tree import parse_tree
from bid_outline.workflow.ab_directory.titles import strip_display_sequence


def node(title, *children, notes=None):
    row = {'title': title, 'children': list(children)}
    if notes:
        row['writing_basis'] = notes
    return row


def check(draft, *nodes):
    _, tree, basis = parse_tree({'status': 'ok', 'nodes': list(nodes)})
    return draft_evidence(draft, tree, basis)


def test_final_directory_excludes_analysis_and_keeps_multiline_basis():
    draft = """建议组织如下：
```text
实施方案
  测试方案
```

### 修订后的完整目录草稿
```text
实施方案
  安装方案
  测试方案
  **编写依据：**

  1. 时间不超过5分钟，否则不得分。
  2. ★条款有负偏离按无效投标处理。
```
说明：以上安排仅供本轮核对。"""
    notes = ['时间不超过5分钟，否则不得分。', '★条款有负偏离按无效投标处理。']
    issues, pending, usable = check(draft, node('实施方案', node('安装方案'), node('测试方案', notes=notes)))
    assert (issues, pending) == ([], [])
    assert usable == {(1, 2): notes}


@pytest.mark.parametrize('variant, code', [
    ('drop_child', 'draft_heading_omitted'),
    ('move_child', 'draft_parent_changed'),
    ('reorder', 'draft_order_changed'),
    ('move_note', 'draft_writing_basis_changed'),
    ('change_deadline', 'draft_writing_basis_changed'),
])
def test_confirmed_conversion_losses_are_still_blocking(variant, code):
    draft = """### 修订后的完整目录
实施方案
  安装方案
  测试方案
编写依据：5分钟内完成，否则不得分。
售后方案"""
    notes = ['5分钟内完成，否则不得分。']
    setup, testing = node('安装方案'), node('测试方案')
    support = node('售后方案')
    nodes = {
        'drop_child': [node('实施方案', setup, notes=notes), support],
        'move_child': [node('实施方案', setup, notes=notes), node('售后方案', testing)],
        'reorder': [node('实施方案', testing, setup, notes=notes), support],
        'move_note': [node('实施方案', setup, node('测试方案', notes=notes)), support],
        'change_deadline': [node('实施方案', setup, testing, notes=['15分钟内完成，否则不得分。']), support],
    }[variant]
    issues, _, _ = check(draft, *nodes)
    assert code in {issue['code'] for issue in issues}


def test_inline_basis_followed_by_indented_bullets_keeps_the_children():
    draft = """### 修订后的完整目录
**实施方案**
*编写依据：需提交实施方案。*
  * 安装方案
  * 测试方案"""
    issues, pending, usable = check(draft, node('实施方案', node('安装方案'), node('测试方案'),
                                               notes=['需提交实施方案。']))
    assert not issues and not pending
    assert usable == {(1,): ['需提交实施方案。']}


def test_plain_numbered_siblings_under_a_wrapper_do_not_prove_root_membership():
    draft = """### 修订后的完整目录
**技术文件**
1. **实施方案**
   1.1 安装方案
2. **售后方案**
   *(注：沿用原有章节)*
   *编写依据：* 每月回访一次。"""
    issues, pending, usable = check(draft, node('技术文件', node('实施方案', node('安装方案')),
                                               node('售后方案', notes=['每月回访一次。'])))
    assert not issues
    assert [item['line'] for item in pending if item['code'] == 'draft_parent_unconfirmed'] == [3, 5]
    assert usable == {(1, 2): ['每月回访一次。']}


def test_named_wrap_up_note_belongs_to_the_parent_and_unclear_followup_is_pending():
    draft = """施工方案
  工程重点及对策
    工程难点
    冬雨季措施
    编写依据：工程重点及对策（3分）：评审针对性。
    编写依据：优档得3分。"""
    parent_note = '工程重点及对策（3分）：评审针对性。'
    issues, pending, usable = check(draft, node('施工方案', node('工程重点及对策', node('工程难点'),
        node('冬雨季措施'), notes=[parent_note, '优档得3分。'])))
    assert not issues
    assert pending == [{'code': 'draft_writing_basis_owner_unconfirmed', 'line': 6}]
    assert usable == {(1, 1): [parent_note]}


def test_ambiguous_note_is_pending_and_unrelated_basis_is_usable():
    draft = """实施方案
  测试方案
    编写依据：逐项记录测试结果。
  编写依据：两小时内提交。
售后方案"""
    issues, pending, usable = check(
        draft, node('实施方案', node('测试方案', notes=['逐项记录测试结果。']), notes=['两小时内提交。']),
        node('售后方案'))
    assert not issues
    assert pending == [{'code': 'draft_writing_basis_owner_unconfirmed', 'line': 4}]
    assert usable == {(1, 1): ['逐项记录测试结果。']}


def test_competing_draft_sections_are_pending_instead_of_a_rejection():
    draft = """修订后的完整目录：
实施方案
  安装方案

修订后的完整目录：
实施方案
  测试方案"""
    issues, pending, _ = check(draft, node('实施方案', node('安装方案'), node('测试方案')))
    assert not issues
    assert 'draft_boundary_unconfirmed' in {item['code'] for item in pending}


@pytest.mark.parametrize('title, expected', [
    ('十六、实施方案', '实施方案'),
    ('2.1 测试方案', '测试方案'),
    ('第四章评标标准要求提供的资料', '第四章评标标准要求提供的资料'),
    ('附件2-6：技术需求偏离表', '附件2-6：技术需求偏离表'),
    ('47 项通用审查规则', '47 项通用审查规则'),
    ('C7、通用接口模块', 'C7、通用接口模块'),
])
def test_display_sequence_does_not_consume_business_identifiers(title, expected):
    assert strip_display_sequence(title) == expected
