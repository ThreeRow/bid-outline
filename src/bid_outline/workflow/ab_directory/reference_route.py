"""Create the initial directory from the adopted A/B source materials."""

from bid_outline.export.markdown import write_atomic
from bid_outline.model.text_directory import render
from bid_outline.storage import VersionConflict

from .sequential_draft import draft_evidence
from .sequential_tree import basis_fields, parse_tree


FORMAT = 'AB-REFERENCE-FORMAT'


async def draft_tree(runner, step, task, materials, parents, folder, record):
    draft = await runner.ask_optional(step + '_draft', task, materials, parents, output='text')
    if not draft or draft['no_content']:
        record.update(status='draft_failed', reason=runner.trace['attempts'][-1]['status'])
        return None
    record['draft_artifact_id'] = draft['artifact_id']
    write_atomic(folder / 'draft.txt', draft['text'] + '\n')
    formatted = await runner.ask_optional(step + '_format', FORMAT, {'draft': draft['text']},
                                          [draft['artifact_id']], output='json')
    if not formatted:
        record.update(status='format_failed', reason=runner.trace['attempts'][-1]['status'])
        return None
    record['format_artifact_id'] = formatted['artifact_id']
    runner.write_json(folder / 'format_output.json', formatted['json'])
    status, tree, basis = parse_tree(formatted['json'], allow_note_titles=True)
    record['status'] = status
    if status != 'ok':
        return None
    diagnostics, pending, _ = draft_evidence(draft['text'], tree, basis)
    if diagnostics or pending:
        record['audit'] = {'conversion': diagnostics, 'pending': pending}
    return tree, basis_fields(basis, draft['artifact_id'])


async def generate_reference_directory(runner, materials, basis_id):
    suffix = 'AB' if len(materials) == 2 else 'A' if 'a_organized' in materials else 'B'
    task = f'AB-REFERENCE-INITIAL-{suffix}'
    record = runner.trace['reference_generation'] = {'variant': suffix, 'initial': {}}
    folder = runner.output / 'reference_generation'
    initial = record['initial']
    result = await draft_tree(runner, 'reference_initial', task, materials, [basis_id], folder / 'initial', initial)
    selected, source = initial, 'reference_json'
    if not result and runner.config.reference_tree_a1_fallback:
        selected = record['a1'] = {}
        analysis = await runner.ask_optional('reference_a1_analyze', 'AB-REFERENCE-ANALYZE', materials,
                                             [basis_id], output='text')
        if analysis and not analysis['no_content']:
            selected['analysis_artifact_id'] = analysis['artifact_id']
            write_atomic(folder / 'a1' / 'analysis.txt', analysis['text'] + '\n')
            result = await draft_tree(runner, 'reference_a1', task, {**materials, 'prior_analysis': analysis['text']},
                                      [basis_id, analysis['artifact_id']], folder / 'a1', selected)
            source = 'reference_a1_json'
        else:
            selected.update(status='analysis_failed', reason=runner.trace['attempts'][-1]['status'])
    if not result:
        runner.trace['reason'] = '已整理的 A/B 未形成可采用的综合目录'
        return
    tree, fields = result
    candidate = {'source': source, 'status': 'parse', 'candidate_text': render(tree.roots)}
    aid = runner.artifacts.put('ab_directory_candidate', candidate, parents=[
        basis_id, selected['draft_artifact_id'], selected['format_artifact_id']])
    runner.trace['candidates'].append({**candidate, 'artifact_id': aid})
    try:
        decision = runner.versions.adopt(source, aid, tree, node_fields=fields)
    except VersionConflict as exc:
        selected.update(status='version_conflict', reason=str(exc))
        runner.trace['reason'] = '综合目录版本发生冲突'
        return
    version = decision['version_artifact_id']
    selected.update(status='adopted', version_artifact_id=version)
    runner.trace.update(status='adopted', selected_source=source, version_artifact_id=version,
                        decision_artifact_id=decision['decision_artifact_id'],
                        review_draft_artifact_id=selected['draft_artifact_id'], review_has_format_conversion=True)
    runner.restore_fixed_forms()
