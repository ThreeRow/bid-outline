"""Import an adopted A/B directory and run C writeup on that immutable version."""
import asyncio
import json

from bid_outline.domain import Document
from bid_outline.export.markdown import write_atomic
from bid_outline.storage import ArtifactStore
from bid_outline.workflow.common import identity, now
from bid_outline.workflow.directory_writeup import write_fixed

from .versions import STREAM


FLOW = 'ab-directory-writeup-1'


async def run(runner, source_path, *, simulation):
    source_manifest = json.loads((source_path / 'manifest.json').read_text(encoding='utf-8'))
    if (source_manifest.get('status') not in {'completed', 'completed_with_issues'} or
            not source_manifest.get('ab_directory_result_artifact_id') or
            not (source_path / 'artifacts').is_dir()):
        raise ValueError('C 补写需要已定稿的 A/B 目录运行')
    source = ArtifactStore(source_path)
    result_id = source_manifest['ab_directory_result_artifact_id']
    record = source.envelope(result_id)
    adoption = record['data']
    sequential = adoption.get('sequential')
    if (record['kind'] != 'ab_directory_result' or adoption.get('status') != 'adopted' or
            not adoption.get('version_artifact_id') or (sequential and not sequential.get('post_scope'))):
        raise ValueError('来源运行没有完成收尾的目录版本')
    version_id = adoption['version_artifact_id']
    version = source.envelope(version_id)
    if (version['kind'] != 'directory_version' or version['data'].get('stream') != STREAM or
            not version['data'].get('nodes')):
        raise ValueError('来源目录版本不属于 A/B 固定树')
    evidence_id = adoption['evidence_artifact_id']
    evidence = source.envelope(evidence_id)
    if evidence['kind'] != 'ab_source_evidence':
        raise ValueError('来源运行缺少 A/B/C 原文证据')
    document_id = evidence['data']['document_artifact_id']
    document = Document.model_validate(source.get(document_id))
    selected = [{**row, 'category': 'C'}
                for row in evidence['data']['categories'].get('C', {}).get('located_ranges', ())]
    existing_basis = {}
    basis_path = source_path / 'stages' / STREAM / 'writing_basis.json'
    if basis_path.is_file():
        basis = json.loads(basis_path.read_text(encoding='utf-8'))
        if basis['version_artifact_id'] != version_id:
            raise ValueError('来源编写依据与固定目录版本不一致')
        existing_basis = {row['node_id']: row for row in basis['nodes']}

    todo, imported = [result_id, version_id, evidence_id, document_id], set()
    while todo:
        aid = todo.pop()
        if aid not in imported:
            envelope = runner.artifacts.import_envelope(source, aid)
            imported.add(aid)
            todo.extend(envelope['parents'])
    scope = runner.artifacts.get(adoption['scope']['artifact_id']) if adoption.get('scope') else {}
    provenance = {'source_run': str(source_path), 'source_directory_result_artifact_id': result_id,
                  'directory_version_artifact_id': version_id, 'evidence_artifact_id': evidence_id,
                  'document_artifact_id': document_id}
    runner.manifest = {
        **provenance, 'run_id': identity('run_', [str(runner.run_dir), now()]), 'flow_version': FLOW,
        'status': 'running', 'stage': 'c_writeup', 'started_at': now(),
        'config_snapshot': runner.config.model_dump(mode='json'), 'simulation': simulation,
        'semantic_quality': 'not_evaluated',
    }
    runner.save_manifest()
    try:
        writeup = await write_fixed(
            runner, version_id, document_id, document, selected, adopted_labels=True,
            existing_basis=existing_basis,
            pending=[*scope.get('pending', ()), *scope.get('material_requirement_pending', ())])
        handoff = writeup['handoff']
        if not any(node['writing_notes'] for node in handoff['nodes']) and runner.unprocessed:
            status = 'incomplete'
        else:
            status = 'completed_with_issues' if handoff['pending'] else 'completed'
        result = {**provenance, 'flow_version': FLOW, 'status': status, 'simulation': simulation,
                  'semantic_quality': 'not_evaluated', 'directory_writeup': writeup}
        artifact_id = runner.artifacts.put('ab_directory_writeup_result', result,
                                          parents=[result_id, evidence_id, writeup['artifact_id']])
        write_atomic(runner.run_dir / 'stages' / 'c_writeup' / 'result.json',
                     json.dumps({**result, 'artifact_id': artifact_id}, ensure_ascii=False, indent=2) + '\n')
        runner.manifest.update(status=status, result_artifact_id=artifact_id,
                               issue_count=len(handoff['pending']), unprocessed_ranges=runner.unprocessed)
        return result
    except BaseException as exc:
        runner.manifest.update(status='cancelled' if isinstance(exc, asyncio.CancelledError) else 'failed',
                               error=str(exc))
        raise
    finally:
        runner.manifest.update(finished_at=now(), model_stats=dict(runner.executor.stats))
        runner.save_manifest()
