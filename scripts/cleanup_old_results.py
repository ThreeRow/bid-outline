#!/usr/bin/env python3
"""List approved old-run intermediates and delete one reviewed file per invocation."""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import stat


ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / 'runs'
FAILED = 'reading24_chapter_content_40k_20261122'
REPLAY = 'stage4_final_scope_replay_r8z8ubqr'
VERIFIED = 'stage4_final_scope_verified_fp_bx5wi'
ADDITIVE = 'reading24_stage4_additive_20261119_030727'
ROUTES = {
    'reading24_stage4_dual_seams_20261119': ('analyzed', 'common', 'direct'),
    'reading24_stage4_original_vs_markdown_20261120_052450': ('original',),
    'reading24_preserved_ctx20k40k_20261116_01': ('ctx20000', 'ctx40000'),
}
SAMPLE = re.compile(r'S(?:0[1-9]|1[0-9]|2[0-4])\Z')
INTERMEDIATE = {'artifacts', 'calls', 'stages', 'train_batches'}


def same_file(first, second):
    return first.is_file() and second.is_file() and first.read_bytes() == second.read_bytes()


def removable(path):
    try:
        batch, *parts = path.relative_to(RUNS).parts
    except ValueError:
        return False
    if not parts:
        return False
    if batch in ROUTES:
        if parts[0] not in ROUTES[batch]:
            return False
        parts = parts[1:]
    if not parts or not SAMPLE.fullmatch(parts[0]):
        return False
    if batch == FAILED:
        return len(parts) == 2 and parts[1] in {'config.json', 'generation.log', 'launch.json'}
    if batch == REPLAY:
        return len(parts) >= 3 and parts[1] in INTERMEDIATE
    if batch == ADDITIVE:
        return len(parts) >= 4 and parts[1] == 'generation' and parts[2] in INTERMEDIATE - {'calls'}
    return batch in ROUTES and len(parts) >= 4 and parts[1] == 'generation' and parts[2] in INTERMEDIATE


def check_sample(parent, sample, batch):
    if batch == FAILED:
        log = sample / 'generation.log'
        if (sample / 'generation').exists() or (log.exists() and
                'ValidationError' not in log.read_text(encoding='utf-8')):
            raise ValueError(f'未确认仅有配置校验失败记录：{sample}')
        return
    if batch == REPLAY:
        if same_file(sample / 'directory.txt', RUNS / VERIFIED / sample.name / 'directory.txt'):
            return
    elif batch == ADDITIVE or parent.name == 'original':
        if same_file(sample / 'generation/exports/directory.txt', parent / 'numbered' / (sample.name + '.txt')):
            return
    elif all(p.is_file() and p.stat().st_size for p in
             (sample / 'generation/exports/backbone.md', parent / 'drafts' / (sample.name + '.md'))):
        return
    raise ValueError(f'保留的目录或对应汇总缺失：{sample}')


def file_record(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or path.resolve(strict=True) != path:
        raise ValueError(f'路径不是原位置的普通文件：{path}')
    return {'path': str(path), 'size': info.st_size, 'mtime_ns': info.st_mtime_ns,
            'ctime_ns': info.st_ctime_ns, 'device': info.st_dev, 'inode': info.st_ino}


def collect(output):
    counts, sizes = Counter(), Counter()
    parents = [(batch, RUNS / batch) for batch in (FAILED, REPLAY, ADDITIVE)] + [
        (batch, RUNS / batch / route) for batch, routes in ROUTES.items() for route in routes]
    with output.open('x', encoding='utf-8') as handle:
        for batch, parent in parents:
            for sample in sorted(parent.iterdir()):
                if not SAMPLE.fullmatch(sample.name) or not sample.is_dir():
                    continue
                check_sample(parent, sample, batch)
                for directory, subdirs, files in os.walk(sample, followlinks=False):
                    subdirs.sort()
                    for name in sorted(files):
                        path = Path(directory) / name
                        if removable(path):
                            record = file_record(path)
                            handle.write(json.dumps(record, ensure_ascii=False) + '\n')
                            counts[batch] += 1
                            sizes[batch] += record['size']
    for batch, count in counts.items():
        print(f'{batch}\t{count} 文件\t{sizes[batch] / 2**20:.1f} MiB')
    print(f'合计 {sum(counts.values())} 文件 · {sum(sizes.values()) / 2**30:.2f} GiB · {output}')


def delete_one(manifest, path):
    if not path.is_absolute() or not removable(path):
        raise ValueError('请指定清理范围内的一个完整文件路径')
    with manifest.open(encoding='utf-8') as handle:
        records = [record for line in handle if (record := json.loads(line))['path'] == str(path)]
    if len(records) != 1 or records[0] != file_record(path):
        raise ValueError(f'文件未在清单中，清单记录重复，或文件自收集后有变化：{path}')
    batch, *parts = path.relative_to(RUNS).parts
    parent = RUNS / batch / parts[0] if batch in ROUTES else RUNS / batch
    sample = parent / (parts[1] if batch in ROUTES else parts[0])
    check_sample(parent, sample, batch)
    path.unlink()
    print(f'已删除 {path}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    listing = commands.add_parser('collect', help='写入一份新的 JSONL 清单，不删除文件')
    listing.add_argument('output', type=Path)
    deletion = commands.add_parser('delete-one', help='按已审阅清单删除一个完整路径的文件')
    deletion.add_argument('manifest', type=Path)
    deletion.add_argument('path', type=Path)
    args = parser.parse_args()
    try:
        if args.command == 'collect':
            collect(args.output)
        else:
            delete_one(args.manifest, args.path)
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, f'{error}\n')


if __name__ == '__main__':
    main()
