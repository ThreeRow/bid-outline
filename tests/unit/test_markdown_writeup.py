from bid_outline.model import markdown_writeup


def outline():
    nodes = [
        {'node_id': 'root', 'parent_id': None, 'order': 1, 'title': '项目实施'},
        {'node_id': 'first', 'parent_id': 'root', 'order': 1, 'title': '核验'},
        {'node_id': 'second', 'parent_id': 'root', 'order': 2, 'title': '核验'},
        {'node_id': 'form', 'parent_id': 'root', 'order': 3, 'title': '技术响应表'},
        {'node_id': 'proof', 'parent_id': 'root', 'order': 4, 'title': '证明'},
    ]
    return markdown_writeup.headings(nodes)


def test_exact_tree_uses_sibling_positions_and_preserves_paragraphs():
    reply = ('```markdown\n# 项目实施\n## 核验\n\n原文第一项。\n\n- 逐项核验\n\n'
             '## 核验\n\n原文第二项。\n\n## 技术响应表\n## 证明\n无需编写\n```')
    notes, pending = markdown_writeup.parse(reply, outline(), {'form'})
    assert notes == {'first': '原文第一项。\n\n- 逐项核验', 'second': '原文第二项。'}
    assert pending == []


def test_partial_tree_rejects_ambiguity_protected_text_and_truncation():
    reply = ('# 项目实施\n\n属于项目的原文。\n## 核验\n\n同名缺项。\n'
             '## 技术响应表\n\n模型拟写表单。\n## 证明\n原文要求提供：\n## 未知标题\n不可采用。')
    notes, pending = markdown_writeup.parse(reply, outline(), {'form'})
    assert notes == {'root': '属于项目的原文。'}
    assert ['项目实施', '核验'] in pending[0]['missing_paths']
    assert {(entry['path'][-1], entry['kind']) for entry in pending[1:]} == {
        ('核验', 'structure'), ('技术响应表', 'structure'), ('证明', 'truncated'), ('未知标题', 'structure'),
    }


def test_hierarchy_jump_cannot_place_text_in_the_previous_branch():
    reply = '# 项目实施\n### 证明\n\n层级错误。\n## 证明\n\n原句。'
    notes, pending = markdown_writeup.parse(reply, outline(), set())
    assert notes == {'proof': '原句。'}
    assert any(entry.get('path') == ['项目实施', None, '证明'] for entry in pending)


def test_body_labels_fold_into_unique_parent_without_losing_lists():
    reply = ('# 项目实施\n\n总要求。\n## 原文要求：\n1. 第一项\n2. 第二项\n'
             '## 组织说明\n分项作答。\n## 证明\n已有栏目正文。')
    notes, pending = markdown_writeup.parse(reply, outline(), set())
    assert notes == {
        'root': '总要求。\n\n**原文要求**\n\n1. 第一项\n2. 第二项\n\n**组织说明**\n\n分项作答。',
        'proof': '已有栏目正文。',
    }
    assert pending[0]['reason'] == '回复未完整照录固定目录'
    assert len(pending) == 1


def test_body_labels_do_not_bypass_ambiguity_or_protected_nodes():
    reply = ('# 项目实施\n## 核验\n### 原文要求\n归属不明的正文。\n'
             '## 技术响应表\n### 组织说明\n不可写入表单的正文。\n'
             '## 未知标题\n### 建议\n不可转挂到其他栏目。')
    notes, pending = markdown_writeup.parse(reply, outline(), {'form'})
    assert notes == {}
    assert {(entry['path'][-1], entry['reason']) for entry in pending if 'path' in entry} >= {
        ('原文要求', '标题未知或位置有歧义'),
        ('技术响应表', '表单或真实材料栏目仅保留标题'),
        ('建议', '标题未知或位置有歧义'),
    }


def test_body_label_that_is_a_fixed_title_keeps_its_own_node():
    root, *_ = outline()
    child = (('项目实施', '原文要求'), {'node_id': 'requirements'})
    notes, pending = markdown_writeup.parse(
        '# 项目实施\n## 原文要求\n固定栏目的正文。', [root, child], set())
    assert notes == {'requirements': '固定栏目的正文。'}
    assert not pending
