"""Index original source units separately from the inputs of adopted results."""
from collections import defaultdict

from bid_outline.domain import Document
from bid_outline.storage.directory_history import identity
from bid_outline.workflow.stage4_evidence import source_units


def _chunk_inputs(envelopes, artifact_id):
    pending, visited = [artifact_id], set()
    while pending:
        current = pending.pop()
        if current in visited:
            continue
        visited.add(current)
        envelope = envelopes[current]
        if envelope['kind'] == 'located_chunk':
            yield current, envelope['data']
        elif envelope['kind'] not in {'selected_ranges', 'document', 'runtime_source'}:
            pending.extend(reversed(envelope['parents']))


def _overlaps(source, ref):
    cells = source.get('cell_ids') or []
    owned_cells = ref.get('cell_ids') or []
    if cells and owned_cells and not set(cells).intersection(owned_cells):
        return False
    start, end = source.get('start'), source.get('end')
    owned_start, owned_end = ref.get('start'), ref.get('end')
    if 'row' not in source and None not in (start, end, owned_start, owned_end):
        return start < owned_end and owned_start < end
    return True


def build_evidence(loaded, material_ids):
    data, envelopes = loaded['data'], loaded['envelopes']
    document_id, selection_id = data['document_artifact_id'], data['selection_artifact_id']
    document = Document.model_validate(envelopes[document_id]['data'])
    ranges = data['payload'].get('located_ranges')
    if ranges is None:
        ranges = envelopes[selection_id]['data'].get('ranges', [])

    categories = {}
    for category, artifact_ids in material_ids.items():
        selected = [entry for entry in ranges if entry['category'] == category]
        records = []
        by_element = defaultdict(list)
        for record in source_units(document, selected, document_id, category):
            evidence_id = identity('ev_', [category, record['source']])
            record = {k: v for k, v in record.items() if k != '_search'}
            records.append({'evidence_id': evidence_id, **record})
            for element_id in record['source']['element_ids']:
                by_element[element_id].append((evidence_id, record['source']))
        materials = []
        for artifact_id in dict.fromkeys(artifact_ids):
            chunks, overlaps = [], {}
            if artifact_id in envelopes:
                for chunk_id, chunk in _chunk_inputs(envelopes, artifact_id):
                    owned = chunk.get('owned_refs', [])
                    chunks.append({'artifact_id': chunk_id, 'owned_refs': owned,
                                   'context_refs': chunk.get('context_refs', [])})
                    for ref in owned:
                        for element_id in ref['element_ids']:
                            for evidence_id, source in by_element[element_id]:
                                if _overlaps(source, ref):
                                    overlaps[evidence_id] = None
            materials.append({
                'artifact_id': artifact_id,
                'status': ('missing_artifact' if artifact_id not in envelopes else
                           'traced' if any(chunk['owned_refs'] for chunk in chunks) else 'no_owned_refs'),
                'chunks': chunks,
                'overlapping_evidence_ids': list(overlaps),
            })
        categories[category] = {
            'located_ranges': [{key: entry[key] for key in ('range_id', 'section_path', 'element_ids')
                                if key in entry} for entry in selected],
            'records': records,
            'materials': materials,
        }

    return {'contract': 'ab-source-evidence-1', 'checkpoint_artifact_id': loaded['artifact_id'],
            'document_artifact_id': document_id, 'selection_artifact_id': selection_id,
            'categories': categories}
