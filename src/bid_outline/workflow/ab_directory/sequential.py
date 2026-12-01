"""Run the independent A, B and polish revision rounds."""
import re

from bid_outline.export.markdown import write_atomic
from bid_outline.model.text_directory import render
from bid_outline.storage import VersionConflict

from .reference_revision import associate_revision, specified_paths
from .reference_route import FORMAT as REFERENCE_FORMAT
from .sequential_draft import draft_evidence
from .sequential_tree import explicit_names, parse_tree, render_version, validate_stage


TASKS = {stage: f'AB-SEQUENTIAL-{stage}' for stage in ('A', 'B', 'POLISH', 'FORMAT')}
SCOPE_CONTEXT = re.compile(r'分|证书|证明|复印件|盖章|附件|示例|条款|格式|填报|逐项|投标文件')


def polish_material(basis, *, from_c):
    blocks = []
    groups = dict(basis['materials'])
    if from_c:
        groups.update(basis['c_materials'])
    for category in 'abc':
        text = groups.get(f'{category}_organized', '')
        if category != 'a':
            text = '\n\n'.join(block for block in re.split(r'\n\s*\n', text) if SCOPE_CONTEXT.search(block))
        if text:
            blocks.append(f'【{category.upper()} 整理稿】\n{text}')
    return '\n\n'.join(blocks)


def scope_requirements(runner):
    rounds = runner.trace.get('sequential', {})
    scopes = [rounds.get('pre_scope'), runner.trace.get('scope')]
    retained = {}
    for scope in scopes:
        if scope:
            for row in runner.artifacts.get(scope['artifact_id']).get('retained_material_requirements', []):
                retained[(row['node_id'], row.get('evidence_id'), row['text'])] = row
    return list(retained.values())


def candidate_nodes(nodes, basis, prefix=()):
    result = []
    for index, node in enumerate(nodes, 1):
        position = (*prefix, index)
        row = {'title': node.title, 'children': candidate_nodes(node.children, basis, position)}
        if position in basis:
            row['writing_basis'] = basis[position]
        result.append(row)
    return result


async def run_sequential(runner, basis):
    reference = runner.reference_tree_enabled
    trace = runner.trace['sequential'] = {'status': 'started',
                                         'route': 'reference_tree' if reference else 'sequential'}
    runner.clean_scope(initial=True)
    trace['pre_scope'] = runner.trace['scope']
    a_names = explicit_names(basis['materials'].get('a_organized', ''))
    materials = basis['model_materials'] if reference else basis['materials']
    for stage in ('B',) if reference else ('A', 'B'):
        key = stage.lower() + '_organized'
        material = materials.get(key)
        if not material:
            version = runner.trace['version_artifact_id']
            trace[stage] = {'status': 'not_applicable', 'input_version': version, 'output_version': version}
            continue
        inputs = {key if reference else 'organized_material': material}
        if not await revise_round(runner, stage, inputs, a_names, reference=reference):
            trace['status'] = f'{stage.lower()}_failed'
            break
    if reference or trace['status'] == 'started':
        runner.complete_dimensions()
    if trace['status'] == 'started':
        if reference:
            trace['status'] = 'completed'
        else:
            judgment = {'judgment_material': polish_material(basis, from_c=runner.trace['selected_source'] == 'C')}
            polished = await revise_round(runner, 'POLISH', judgment, a_names)
            trace['status'] = 'completed' if polished else 'polish_failed'
    runner.clean_scope()
    trace['post_scope'] = runner.trace['scope']
    runner.restore_fixed_forms()


async def revise_round(runner, stage, materials, a_names, *, reference=False):
    current_id = runner.trace['version_artifact_id']
    current = runner.versions.read(current_id)
    folder = runner.output / 'sequential' / stage.lower()
    record = runner.trace['sequential'][stage] = {
        'stage': stage, 'status': 'started', 'input_version': current_id, 'output_version': current_id,
    }
    scope = runner.trace['scope']['artifact_id']
    retained = () if reference else scope_requirements(runner)
    evidence = runner.directory_sources()
    fixed = [row.get('ab_title', {}).get('display_title', row['title'])
             for row in current['nodes'] if row.get('fixed_form_id')]
    inputs = {**materials, 'current_directory': render_version(current, fixed_forms=fixed)}
    specified = specified_paths(current, a_names) if reference else []
    if specified:
        inputs['specified_section'] = '【当前目录中的指定栏目与表单】\n' + '\n'.join(
            ' / '.join(path) for path in specified)
    task = 'AB-REFERENCE-REVISE-B' if reference else TASKS[stage]
    format_task = REFERENCE_FORMAT if reference else TASKS['FORMAT']
    step = f'sequential_{stage.lower()}'
    try:
        draft = await runner.ask_optional(step + '_draft', task, inputs,
                                          [current_id, runner.trace['basis_artifact_id'], scope],
                                          output='text')
        if not draft or draft['no_content']:
            record.update(status='draft_failed', reason=runner.trace['attempts'][-1]['status'])
            return False
        record['draft_artifact_id'] = draft['artifact_id']
        write_atomic(folder / 'draft.txt', draft['text'] + '\n')
        formatted = await runner.ask_optional(step + '_format', format_task, {'draft': draft['text']},
                                              [draft['artifact_id']], output='json')
        attempt = runner.trace['attempts'][-1]
        if attempt['call_ids']:
            call = runner.directory / 'calls' / attempt['call_ids'][-1]
            if (call / 'input.md').is_file():
                write_atomic(folder / 'format_input.md', (call / 'input.md').read_text(encoding='utf-8'))
        if not formatted:
            record.update(status='format_failed', reason=attempt['status'])
            return False
        record['format_artifact_id'] = formatted['artifact_id']
        runner.write_json(folder / 'format_output.json', formatted['json'])
        status, tree, writing_basis = parse_tree(formatted['json'], allow_note_titles=reference)
        if status != 'ok':
            record.update(status=status, reason='format did not produce an adoptable tree')
            return False
        candidate = {'stage': stage, 'tree': formatted['json'], 'input_version': current_id}
        runner.write_json(folder / 'candidate.json', candidate)
        diagnostics, pending, verified_basis = draft_evidence(draft['text'], tree, writing_basis)
        if pending:
            record['pending'] = pending
        if diagnostics and not reference:
            record.update(status='rejected', reason='draft_fidelity', failure_kind='conversion', diagnostics=diagnostics)
            return False
        if reference:
            bindings, fields, audit = associate_revision(current, tree, writing_basis, draft['artifact_id'],
                                                          specified)
            record['audit'] = {'conversion': diagnostics, **audit}
        else:
            writing_basis = verified_basis
            try:
                bindings, fields = validate_stage(
                    current, tree, writing_basis, stage, a_names, evidence, retained, draft['artifact_id'],
                    a_material=materials.get('organized_material', '') if stage == 'A' else '')
            except ValueError as exc:
                record.update(status='rejected', reason=str(exc), failure_kind='revision_constraints')
                return False
        parents = [current_id, draft['artifact_id'], formatted['artifact_id']]
        candidate.update(tree={'status': 'ok', 'nodes': candidate_nodes(tree.roots, writing_basis)},
                         bindings=bindings, candidate_text=render(tree.roots))
        candidate_id = runner.artifacts.put('ab_sequential_candidate', candidate, parents=parents)
        record['candidate_artifact_id'] = candidate_id
        runner.write_json(folder / 'candidate.json', {**candidate, 'artifact_id': candidate_id})
        try:
            decision = runner.versions.revise(current_id, candidate_id, tree, bindings, node_fields=fields)
        except VersionConflict as exc:
            record.update(status='version_conflict', reason=str(exc))
            return False
        output_id = decision['version_artifact_id']
        runner.trace.update(version_artifact_id=output_id, decision_artifact_id=decision['decision_artifact_id'])
        updated = runner.versions.read(output_id)
        previous_basis = {row['node_id']: row.get('writing_basis', []) for row in current['nodes']}
        current_basis = {row['node_id']: row.get('writing_basis', []) for row in updated['nodes']}
        record.update(status='adopted', output_version=output_id,
                      decision_artifact_id=decision['decision_artifact_id'],
                      changes=updated['changes'],
                      writing_basis_changes=[
                          {'node_id': node, 'before': previous_basis.get(node, []),
                           'after': current_basis.get(node, [])}
                          for node in dict.fromkeys([*previous_basis, *current_basis])
                          if previous_basis.get(node, []) != current_basis.get(node, [])])
        return True
    finally:
        runner.write_json(folder / 'validation.json', {key: record[key] for key in (
            'status', 'reason', 'failure_kind', 'diagnostics', 'pending', 'audit') if key in record})
        runner.write_json(folder / 'result.json', record)
