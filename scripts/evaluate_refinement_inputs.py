"""Offline source-preserving planning of old real artifacts for new text tasks."""
import argparse
import asyncio
import hashlib
import json
from pathlib import Path

from bid_outline.config import load_config
from bid_outline.export.markdown import write_atomic
from bid_outline.model.client import FakeModelClient
from bid_outline.model.text_directory import parse
from bid_outline.model.text_tasks import TextMaterial
from bid_outline.workflow import WorkflowRunner
from bid_outline.workflow.adaptive_text import AdaptiveText


async def evaluate(args):
    config = load_config(args.config)
    records = []
    for sample in args.samples:
        source = args.source / sample / 'generation/exports/provenance.json'
        original = source.read_bytes()
        data = json.loads(original)
        runner = WorkflowRunner(args.output / sample / 'offline', config, FakeModelClient([]))
        planner = AdaptiveText(runner)
        try:
            seeds = [('directory', 'F03', data['directory_text']), ('B', 'N02-B', data['organized']['B'])]
            # Plan all original C volumes individually, not the concatenated view.
            for n, aid in enumerate(data['organized_artifacts']['C']):
                envelope = json.loads((args.source / sample / 'generation/artifacts' / (aid + '.json')).read_text())
                seeds.append((f'C{n+1}', 'E03-C', envelope['data']['text']))
            for kind, task, text in seeds:
                if not text:
                    continue
                item = planner.save(text, [])
                parts = planner.split(task, item)
                assert ''.join(x['text'] for x in parts) == text
                fits = []
                for n, part in enumerate(parts):
                    material = TextMaterial(part['text'])
                    ok = runner.perception_fits(task, material)
                    fits.append(ok)
                    if not part.get('blocked'):
                        assert ok
                    messages = runner.messages(task, material)
                    query = '\n\n'.join(m['content'] for m in messages)
                    write_atomic(args.output / sample / kind / f'input_{n+1:03}.md', query)
                records.append({'sample': sample, 'kind': kind, 'task': task,
                    'source_characters': len(text), 'source_tokens': runner.executor.budget.text_tokens(text),
                    'parts': len(parts), 'lossless': True, 'all_requests_fit': all(fits),
                    'directory_issues': parse(text).issues if kind == 'directory' else [],
                    'source_sha256': hashlib.sha256(text.encode()).hexdigest()})
            assert not runner.executor.client.requests
            assert source.read_bytes() == original
        finally:
            await runner.aclose()
    write_atomic(args.output / 'planning.json', json.dumps({'model_calls': 0, 'items': records,
        'scope': '旧产物输入规划，非新模型语义质量验证；目录子树编排另由离线集成测试覆盖'}, ensure_ascii=False, indent=2))
    print(json.dumps({'cases': len(records), 'parts': sum(x['parts'] for x in records),
        'all_lossless': all(x['lossless'] for x in records),
        'all_requests_fit': all(x['all_requests_fit'] for x in records), 'model_calls': 0}, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--config', type=Path, default=Path('configs/train.text.example.json'))
    parser.add_argument('--samples', nargs='+', default=['S06','S08','S12','S13','S14','S16','S18','S21','S24'])
    args = parser.parse_args()
    if args.output.exists():
        parser.error('output already exists; choose a new directory')
    asyncio.run(evaluate(args))


if __name__ == '__main__':
    main()
