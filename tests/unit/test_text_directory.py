import pytest
import json
import hashlib
from pathlib import Path

from bid_outline.model.text_directory import parse, render, paths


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


CASES = json.loads((Path(__file__).parents[1] / 'fixtures/directory_outputs_20261115.json').read_text())['cases']


@pytest.mark.parametrize('case', CASES, ids=lambda c: c['id'])
def test_frozen_historical_answers_are_classified_without_model_calls(case):
    assert hashlib.sha256(case['text'].encode()).hexdigest() == case['source_sha256']
    tree = parse(case['text'], **case['options'])
    assert tree.status == case['expected']
    if tree.status == 'parse':
        assert not tree.issues
        # Explicit original wrapper removal is the only non-heading line
        # removal in these fixtures. Content is not silently discarded.
        count = len([line for line in case['text'].splitlines() if line.strip()])
        assert len(list(paths(tree.roots))) == count - bool(tree.wrapper)


def test_one_numbered_line_does_not_validate_other_flat_lines():
    tree = parse('技术部分\n施工组织设计\n1. 施工部署\n施工准备\n培训安排')
    assert tree.status == 'repair'
    assert 'partial_structure' in {d['code'] for d in tree.diagnostics}


def test_flat_framework_is_an_explicit_contract_not_a_global_heuristic():
    text = '技术方案\n实施方案\n服务方案'
    assert parse(text).status == 'repair'
    assert parse(text, allow_flat=True).status == 'parse'


def test_exact_wrapper_only_and_repairable_is_distinct_from_invalid():
    text = '技术部分\n一、方案\n  1.1 部署'
    assert parse(text).status == 'repair'
    assert parse(text, target_title='技术部分').status == 'parse'
    assert parse(text, target_title='技术').status == 'repair'
    assert parse('根据您提供的材料，不适合细分。\n无').status == 'invalid'
    assert parse('无').status == 'no_content'
    assert parse('').status == 'invalid'


def test_code_fence_preserves_inner_structure_but_broken_fence_is_diagnosed():
    assert parse('```text\n方案\n  部署\n```').status == 'parse'
    assert parse('```text\n方案\n  部署').status == 'invalid'


def test_number_prefix_conflict_cannot_silently_choose_one_hierarchy():
    tree = parse('1 方案\n2.1 部署')
    assert tree.status == 'repair'
    assert 'number_parent_conflict' in {d['code'] for d in tree.diagnostics}
