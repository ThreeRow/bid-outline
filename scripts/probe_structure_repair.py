"""Isolated real prompt experiment using the audited train provider, never the workflow."""
import argparse
import asyncio
from collections import Counter
from dataclasses import asdict
from datetime import datetime
import hashlib
import json
from pathlib import Path
import shutil
import sys
import time
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from bid_outline.config import AppConfig, load_config
from bid_outline.export.markdown import write_atomic
from bid_outline.model.budget import TokenBudget
from bid_outline.model.text_directory import parse, paths, render
from bid_outline.model.text_tasks import TextMaterial, input_data, render_prompt
from bid_outline.model.train_client import TrainModelClient
from bid_outline.storage import ArtifactStore, RunRepository
from bid_outline.storage.directory_history import DirectoryHistory


def stamp():
    return datetime.now(ZoneInfo('America/New_York')).isoformat(timespec='seconds')


def save(path, data):
    write_atomic(path, json.dumps(data, ensure_ascii=False, indent=2) + '\n')


def prepare(fixtures, prompt, config):
    cases = {x['id']: x for x in json.loads(Path(fixtures).read_text())['cases']}
    budget = TokenBudget(config)
    result = []
    for name in ('flat66', 'wrapper_ambiguous', 'flat118'):
        case = cases[name]
        if hashlib.sha256(case['text'].encode()).hexdigest() != case['source_sha256']:
            raise ValueError('source fixture hash mismatch')
        original = parse(case['text'], **case['options'])
        if original.status != 'repair':
            raise ValueError('source case no longer needs structure repair: ' + name)
        diagnostic = '\n'.join(dict.fromkeys(d['message'] for d in original.diagnostics))
        material = TextMaterial('待修复结果：\n' + case['text'],
            '本次处理范围：' + ('章内完整目录' if name == 'flat118' else '完整目录') +
            '\n\n程序诊断：\n' + diagnostic)
        messages = render_prompt(prompt, input_data(material), provider='train')
        result.append({'case': case, 'messages': messages,
                       'budget': budget.check(messages, config.max_tokens)})
    return result


async def run(output, fixtures, prompt_path, config, *, client=None):
    prompt = Path(prompt_path).read_text().strip()
    prepared = prepare(fixtures, prompt, config)  # Check every input before any request.
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    snapshot = output / 'source_snapshot'
    shutil.copytree(ROOT / 'src', snapshot / 'src', ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    shutil.copyfile(Path(__file__), snapshot / Path(__file__).name)
    shutil.copyfile(fixtures, output / 'fixtures.json')
    write_atomic(output / 'prompt.txt', prompt + '\n')
    save(output / 'config.json', config.model_dump(mode='json'))
    save(output / 'source_sha256.json', {str(p.relative_to(snapshot)): hashlib.sha256(p.read_bytes()).hexdigest()
         for p in sorted(snapshot.rglob('*')) if p.is_file()})
    manifest = {'status': 'running', 'started_at': stamp(), 'scope': 'structure_repair_prompt_only',
        'prompt_sha256': hashlib.sha256(prompt.encode()).hexdigest(),
        'automatic_resubmission': False, 'max_submissions': len(prepared),
        'workflow_integrated': False, 'semantic_quality': 'pending_manual_review', 'items': []}
    for item in prepared:
        manifest['items'].append({'case_id': item['case']['id'], 'status': 'pending'})
    save(output / 'manifest.json', manifest)
    client = client or TrainModelClient(config)
    repo, artifacts = RunRepository(output), ArtifactStore(output)
    history = DirectoryHistory(repo, artifacts)
    slots = asyncio.Semaphore(config.max_in_flight)
    before = time.monotonic()

    def publish():
        manifest['elapsed_seconds'] = round(time.monotonic() - before, 3)
        manifest['updated_at'] = stamp()
        save(output / 'manifest.json', manifest)

    async def one(item, record):
        async with slots:
            case = item['case']
            folder = output / 'cases' / case['id']
            folder.mkdir(parents=True)
            source = artifacts.put('historical_reply', case)
            initial = history.submit(case['id'], 'probe-original', source, **case['options'])
            query_id = output.name + '-' + case['id']
            request = {'model': config.model, 'messages': item['messages'],
                'max_tokens': config.max_tokens, 'temperature': config.temperature, 'stream': False,
                '_task_type': 'EXPERIMENT-STRUCTURE-REPAIR', '_task_id': query_id}
            save(folder / 'request.json', request)
            save(folder / 'request.http.json', client.wire_request(request))
            save(folder / 'budget.json', item['budget'])
            write_atomic(folder / 'input.md', item['messages'][0]['content'])
            write_atomic(folder / 'original.txt', case['text'])
            record.update(status='running', started_at=stamp(), source_artifact_id=source,
                source_path=case['source_path'], source_sha256=case['source_sha256'])
            publish()
            print(case['id'], 'submitted once; polling original ticket', flush=True)
            started = time.monotonic()
            async def audit(name, value):
                # Provider records request, receipt, durable ticket and each poll.
                target = folder / name
                with target.open('x', encoding='utf-8') as handle:
                    json.dump(value, handle, ensure_ascii=False, indent=2)
                    handle.flush()
                    import os
                    os.fsync(handle.fileno())
            try:
                response = await client.generate_audited(request, audit)
                save(folder / 'response.model.json', asdict(response))
                write_atomic(folder / 'output.txt', response.content)
                repaired = artifacts.put('model_result', {'text': response.content,
                    'response': asdict(response)}, parents=[source])
                tree = parse(response.content, **case['options'])
                source_titles = Counter(n.title for _, n in paths(parse(case['text'], **case['options']).roots))
                result_titles = Counter(n.title for _, n in paths(tree.roots))
                comparison = {'parse_status': tree.status, 'depth': tree.depth,
                    'root_count': len(tree.roots), 'source_titles': sum(source_titles.values()),
                    'result_titles': sum(result_titles.values()),
                    'missing_or_changed': list((source_titles - result_titles).elements()),
                    'added_or_changed': list((result_titles - source_titles).elements()),
                    'titles_preserved': source_titles == result_titles,
                    'diagnostics': tree.diagnostics, 'finish_reason': response.finish_reason}
                save(folder / 'comparison.json', comparison)
                write_atomic(folder / 'parsed_directory.txt', render(tree.roots))
                if response.finish_reason == 'stop' and response.content.strip():
                    decision = history.apply_repair(initial['update_id'], repaired)
                    save(folder / 'decision.json', decision)
                    record.update(status='finished', adoption=decision['status'], comparison=comparison,
                                  decision_artifact_id=decision['decision_artifact_id'])
                else:
                    record.update(status='unusable_response', comparison=comparison)
            except Exception as exc:
                save(folder / 'error.json', {'type': type(exc).__name__, 'error': str(exc),
                    'raw': getattr(exc, 'raw', None), 'poll_resume_available': getattr(exc, 'poll_resume_available', False)})
                record.update(status='failed', error=f'{type(exc).__name__}: {exc}')
            finally:
                record.update(finished_at=stamp(), elapsed_seconds=round(time.monotonic() - started, 3))
                publish()
                print(case['id'], record['status'], record.get('adoption', ''), flush=True)

    async def heartbeat():
        while True:
            await asyncio.sleep(30)
            publish()
            print('progress', [(x['case_id'], x['status']) for x in manifest['items']], flush=True)
    timer = asyncio.create_task(heartbeat())
    try:
        await asyncio.gather(*(one(item, record) for item, record in zip(prepared, manifest['items'])))
        manifest['status'] = 'finished' if all(x['status'] == 'finished' for x in manifest['items']) else 'finished_with_issues'
    finally:
        timer.cancel()
        await asyncio.gather(timer, return_exceptions=True)
        await client.aclose()
        repo.close()
        manifest['finished_at'] = stamp()
        publish()
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--fixtures', type=Path, default=ROOT / 'tests/fixtures/directory_outputs_20261115.json')
    parser.add_argument('--prompt', type=Path, default=ROOT / 'reviews/whole_directory_20261115/stage1/prompt_review/structure_repair.prompt.txt')
    parser.add_argument('--config', type=Path, default=ROOT / 'configs/train.text.example.json')
    args = parser.parse_args()
    base = load_config(args.config).model_dump(mode='json')
    base.update(timeout_seconds=600.0, train_timeout_seconds=3600,
                train_poll_timeout_seconds=7200.0, train_poll_interval_seconds=5.0,
                max_in_flight=2, transport_retries=0, temperature=0.0,
                thinking_default=False, thinking_by_task={}, train_enable_thinking=False)
    config = AppConfig.model_validate(base)
    if config.provider != 'train' or not config.tokenizer or not Path(config.tokenizer).is_dir():
        raise ValueError('requires train configuration and existing local tokenizer')
    asyncio.run(run(args.output, args.fixtures, args.prompt, config))


if __name__ == '__main__':
    main()
