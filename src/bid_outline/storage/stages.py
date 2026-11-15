"""Explicit immutable stage inputs; importing data never resumes another run."""
from pathlib import Path
import json

from bid_outline.export.markdown import write_atomic
from .artifact_store import ArtifactStore


LEGACY_STAGES = ('candidates', 'organized', 'evaluation', 'merged', 'supplemented', 'directory')
OVERALL_STAGES = ('candidates', 'organized', 'framework', 'technical', 'analyzed', 'expanded', 'draft', 'directory')
STAGES = tuple(dict.fromkeys(OVERALL_STAGES + LEGACY_STAGES))
CONTRACT = 'directory-stage-input-1'


class StageArchive:
    def __init__(self, run_dir, artifacts):
        self.run_dir = Path(run_dir).resolve()
        self.artifacts = artifacts

    def save(self, stage, payload, *, document_id, selection_id, provenance, parents=()):
        if stage not in STAGES:
            raise ValueError('unknown stage')
        data = {'contract': CONTRACT, 'stage': stage, 'document_artifact_id': document_id,
                'selection_artifact_id': selection_id, 'payload': payload, 'provenance': provenance,
                'semantic_quality': 'not_evaluated'}
        dependencies = list(dict.fromkeys([document_id, selection_id, *parents]))
        aid = self.artifacts.put('stage_checkpoint', data, parents=dependencies)
        # A new content-addressed record for every distinct outcome. Never replace
        # an earlier readable checkpoint when the same stage is run again.
        projection = self.run_dir / 'stages' / 'checkpoints' / stage / (aid + '.json')
        if not projection.exists():
            write_atomic(projection, json.dumps({'source_run': str(self.run_dir),
                'checkpoint_artifact_id': aid}, ensure_ascii=False, indent=2) + '\n')
        return {'stage': stage, 'artifact_id': aid, 'path': str(projection)}

    @staticmethod
    def read_input(path):
        """Validate the complete source graph read-only before copying anything."""
        pointer = json.loads(Path(path).read_text(encoding='utf-8'))
        if set(pointer) != {'source_run', 'checkpoint_artifact_id'}:
            raise ValueError('invalid stage input pointer')
        root = Path(pointer['source_run']).resolve()
        if not (root / 'artifacts').is_dir():
            raise ValueError('stage source artifacts are missing')
        manifest = json.loads((root / 'manifest.json').read_text(encoding='utf-8'))
        if manifest.get('status') not in {'completed', 'completed_with_issues', 'incomplete'}:
            raise ValueError('stage source must be a finished run')
        source = ArtifactStore(root)
        envelopes = {}
        todo = [pointer['checkpoint_artifact_id']]
        while todo:
            aid = todo.pop()
            if aid in envelopes:
                continue
            envelope = source.envelope(aid)
            envelopes[aid] = envelope
            todo.extend(envelope['parents'])
        checkpoint = envelopes[pointer['checkpoint_artifact_id']]
        data = checkpoint['data']
        if checkpoint['kind'] != 'stage_checkpoint' or data.get('contract') != CONTRACT:
            raise ValueError('incompatible stage input contract')
        if data.get('stage') not in STAGES:
            raise ValueError('unknown imported stage')
        if not {data['document_artifact_id'], data['selection_artifact_id']} <= envelopes.keys():
            raise ValueError('stage input has incomplete dependencies')
        if not isinstance(data.get('payload'), dict) or not isinstance(data.get('provenance'), dict):
            raise ValueError('invalid stage payload')
        return {'source_run': str(root), 'artifact_id': pointer['checkpoint_artifact_id'],
                'data': data, 'envelopes': envelopes}

    def import_input(self, loaded):
        if Path(loaded['source_run']) == self.run_dir:
            raise ValueError('stage import requires a new run; use resume for this run')
        for aid, envelope in loaded['envelopes'].items():
            copied = self.artifacts.put(envelope['kind'], envelope['data'],
                parents=envelope['parents'], task_id=envelope['task_id'])
            if copied != aid:
                raise ValueError('stage dependency identity changed')
        record = {'source_run': loaded['source_run'], 'checkpoint_artifact_id': loaded['artifact_id'],
                  'contract': CONTRACT, 'stage': loaded['data']['stage'],
                  'source_provenance': loaded['data']['provenance'],
                  'semantic_quality': 'not_evaluated', 'reuse_kind': 'explicit_stage_data'}
        aid = self.artifacts.put('stage_import', record, parents=[loaded['artifact_id']])
        write_atomic(self.run_dir / 'stages' / 'import.json', json.dumps(
            {**record, 'artifact_id': aid}, ensure_ascii=False, indent=2) + '\n')
        return aid
