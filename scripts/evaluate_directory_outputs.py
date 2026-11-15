"""Offline replay of frozen model replies; never calls a model service."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from bid_outline.storage import ArtifactStore, RunRepository
from bid_outline.storage.directory_history import DirectoryHistory
from bid_outline.storage.runtime_source import capture_source
from bid_outline.export.markdown import write_atomic


def evaluate(fixtures, output):
    cases = json.loads(Path(fixtures).read_text(encoding='utf-8'))['cases']
    for case in cases:
        if hashlib.sha256(case['text'].encode()).hexdigest() != case['source_sha256']:
            raise ValueError('fixture raw answer hash mismatch: ' + case['id'])
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    repo, artifacts = RunRepository(output), ArtifactStore(output)
    source = artifacts.put('runtime_source', {'files': capture_source()})
    rows = []
    try:
        ledger = DirectoryHistory(repo, artifacts)
        for case in cases:
            aid = artifacts.put('historical_reply', case, parents=[source])
            decision = ledger.submit(case['id'], 'replay', aid, **case['options'])
            rows.append({'id': case['id'], 'split': case['split'], 'source_path': case['source_path'],
                'source_sha256': case['source_sha256'], 'expected': case['expected'],
                'actual': decision['parse']['status'], 'matched': decision['parse']['status'] == case['expected'],
                'depth': decision['parse']['depth'], 'diagnostics': decision['parse']['diagnostics'],
                'decision_artifact_id': decision['decision_artifact_id'],
                'version_artifact_id': decision['version_artifact_id']})
        report = {'kind': 'offline_directory_reply_replay', 'model_calls': 0,
            'source_snapshot_artifact_id': source, 'semantic_quality': 'not_evaluated',
            'count': len(rows), 'matched': sum(x['matched'] for x in rows), 'cases': rows,
            'limitations': '格式分类预期检查；非语义覆盖验收，validation组并非严格盲测；未运行结构硬修复'}
        write_atomic(output / 'summary.json', json.dumps(report, ensure_ascii=False, indent=2) + '\n')
        lines = ['# 目录原答离线回放', '', report['limitations'], '',
            '| 样例 | 组别 | 预期 | 实际 | 深度 |', '|---|---|---|---|---:|']
        lines.extend(f"| {r['id']} | {r['split']} | {r['expected']} | {r['actual']} | {r['depth']} |" for r in rows)
        lines += ['', '模型调用0次。原答、解析、采用决定和树存储在本目录artifacts及stages。']
        write_atomic(output / '报告.md', '\n'.join(lines) + '\n')
        return report
    finally:
        repo.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fixtures', type=Path, default=ROOT / 'tests/fixtures/directory_outputs_20261115.json')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    report = evaluate(args.fixtures, args.output)
    print(json.dumps({'count': report['count'], 'matched': report['matched'], 'model_calls': 0}))
    return int(report['matched'] != report['count'])


if __name__ == '__main__':
    raise SystemExit(main())
