import pytest

from bid_outline.model.text_directory import parse, render


@pytest.mark.parametrize('source', [
    '方案\n\t部署\n\t\t参数\n售后',
    '# 方案\n## 部署\n### 参数\n# 售后',
    '1 方案\n1.1 部署\n1.1.1 参数\n2 售后',
    '一、方案\n（一）部署\n  1. 参数\n二、售后',
])
def test_explicit_hierarchy_variants(source):
    tree = parse(source)
    assert not tree.issues
    assert [x.title for x in tree.roots] == ['方案', '售后']
    assert tree.depth == 3
    assert render(tree.roots) == '方案\n  部署\n    参数\n售后'


def test_flat_text_is_retained_without_invented_relationships():
    tree = parse('总体方案\n部署方案\n培训方案')
    assert tree.issues
    assert [x.title for x in tree.roots] == ['总体方案', '部署方案', '培训方案']


def test_same_title_different_parents_remains_distinct():
    tree = parse('技术方案\n  完整性\n服务方案\n  完整性')
    assert not tree.issues
    assert len(tree.roots) == 2
    assert all(x.children[0].title == '完整性' for x in tree.roots)


def test_jump_is_diagnostic_not_silent_drop():
    tree = parse('1 方案\n1.1.1 深层内容')
    assert tree.issues
    assert '深层内容' in render(tree.roots)
