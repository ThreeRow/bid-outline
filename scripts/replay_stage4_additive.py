"""Read frozen stage-four calls and replay program rules without executing models."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from bid_outline.domain import Document
from bid_outline.model.text_directory import parse, paths, render
from bid_outline.storage.artifact_store import ArtifactStore
from bid_outline.workflow.framework_support import bound_formats, clean_scope, format_basis, repair_format
from bid_outline.workflow.stage4_dimensions import targets
from bid_outline.workflow.stage4_evidence import anchored_records, conditional_limits, proof_requirements, source_units
from bid_outline.workflow.whole_adoption import merge_whole


def checkpoint(run, stage):
    pointers = sorted((run / 'stages/checkpoints' / stage).glob('*.json'))
    if len(pointers) != 1:
        raise ValueError(f'Expected one frozen {stage} checkpoint in {run}')
    store = ArtifactStore(run)
    data = store.get(json.loads(pointers[0].read_text())['checkpoint_artifact_id'])
    return data, Document.model_validate(store.get(data['document_artifact_id']))


def tree(text):
    result = parse(text, allow_flat=True)
    if result.status != 'parse':
        raise ValueError(result.diagnostics)
    return result.roots


def replay(run, mode, call=None):
    data, document = checkpoint(run, 'framework' if mode == 'framework' else 'directory')
    state = data['payload']['state']
    def records(category):
        return source_units(document, data['payload']['located_ranges'], data['document_artifact_id'], category)
    if mode == 'framework':
        candidate = (call / 'output.txt').read_text() if call else state['framework']['text']
        roots = tree(candidate)
        basis = format_basis(state['organized']['A'], records('A'))
        changes, pending = repair_format(roots, basis)
        scoped, actions = clean_scope(roots, bound_formats(roots, basis))
        return {'before': candidate, 'after': render(roots), 'technical': render(scoped),
                'format_repairs': changes, 'pending': pending, 'scope_actions': actions}
    if mode == 'dimensions':
        draft = tree(state['draft']['text'])
        return [{'path': path, 'codes': value['codes'], 'records': value['records']}
                for path, value in targets(draft, records('B')).items()]
    if not call:
        raise ValueError('whole replay needs a frozen stage-four G07-C call directory')
    request, reply = [call / name for name in ('input.md', 'output.txt')]
    previous, analysis = request.read_text().split('完整当前目录：\n', 1)[1].split('\n\n本次技术响应分析：\n', 1)
    original, candidate = tree(previous), tree(reply.read_text())
    sources = anchored_records(analysis, records('C'))
    effective, outcome = merge_whole(original, candidate, proofs=proof_requirements(original, records('B')),
                                     conditional=conditional_limits(sources))
    return {'before': previous, 'candidate': reply.read_text(), 'after': render(effective), 'outcome': outcome,
            'old_paths_preserved': {p for p, _ in paths(original)} <= {p for p, _ in paths(effective)},
            'sha256': {file.name: sha256(file.read_bytes()).hexdigest() for file in (request, reply)}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path, help='frozen Sxx/generation directory from ca43691')
    parser.add_argument('mode', choices=('framework', 'whole', 'dimensions'))
    parser.add_argument('--call', type=Path, help='optional frozen candidate folder; required for whole')
    args = parser.parse_args()
    print(json.dumps(replay(args.run, args.mode, args.call), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
