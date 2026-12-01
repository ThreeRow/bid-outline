#!/usr/bin/env python3
"""Archive selected review files from a finished A/B-to-C batch by case."""

import argparse
import json
from pathlib import Path
import shutil


GROUPS = ('temp_0', 'temp_0_2')
PHASES = ('ab', 'c')
BATCH_FILES = ('inputs.json', 'batch.json', 'progress.md', 'stage_timing.csv',
               'request_timing_tokens.csv', 'launcher.log')
CALL_FILES = ('input.md', 'output.txt', 'meta.json', 'validation.json')
AB_STAGE = 'ab/stages/ab_directory'
AB_REVIEW_FILES = ('result.json', 'tree.json', 'writing_basis.json', 'dimensions.json',
                   'fixed_forms.json', 'scope.json', 'scope_review.txt')
TOP_LEVEL_FILES = {
    'ab_directory.txt': f'{AB_STAGE}/directory_numbered.txt',
    'ab_directory_for_c.md': f'{AB_STAGE}/directory_for_c.md',
    'c_writeup.md': 'c/exports/directory_writeup.md',
    'c_writeup.json': 'c/exports/directory_writeup.json',
}


def copy_file(source, destination):
    if source.is_file():
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)


def copy_files(source, destination, files):
    for relative in files:
        copy_file(source / relative, destination / relative)


def archive_case(source, destination):
    for name, relative in TOP_LEVEL_FILES.items():
        copy_file(source / relative, destination / name)

    copy_files(source, destination, ('ab.log', 'c.log'))
    copy_files(source / AB_STAGE, destination / AB_STAGE, AB_REVIEW_FILES)
    for file in ('result.json', 'validation.json'):
        for path in sorted((source / AB_STAGE).glob(f'sequential/*/{file}')):
            copy_file(path, destination / path.relative_to(source))
    if not (source / TOP_LEVEL_FILES['c_writeup.json']).is_file():
        copy_files(source, destination, ('c/stages/c_writeup/result.json',))

    for phase in PHASES:
        origin = source / phase
        target = destination / phase
        copy_files(origin, target, ('manifest.json', 'calls.md'))
        for call in sorted((origin / 'calls').glob('*/*')):
            if call.is_dir():
                copy_files(call, target / call.relative_to(origin), CALL_FILES)


def main():
    parser = argparse.ArgumentParser(description='按案例归档 A/B → C 的审阅产物')
    parser.add_argument('--source', required=True, type=Path, help='包含 batch.json 的临时运行目录')
    parser.add_argument('--destination', required=True, type=Path, help='主工作区中的新归档目录')
    parser.add_argument('--case', action='append', help='仅导出指定案例，可重复使用')
    args = parser.parse_args()
    source, destination = args.source.resolve(), args.destination.resolve()
    if destination.is_relative_to(source) or source.is_relative_to(destination):
        parser.error('源目录与归档目录不能重叠')
    try:
        batch = json.loads((source / 'batch.json').read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        parser.error(f'无法读取批次清单：{error}')
    if batch.get('status') != 'finished':
        parser.error('批次尚未结束，请在状态为 finished 后执行')
    if not all(group in batch.get('groups', {}) for group in GROUPS):
        parser.error('批次清单缺少温度组')
    groups = {group: batch['groups'][group]['cases'] for group in GROUPS}
    cases = sorted(set(args.case or ()).intersection(set().union(*groups.values()))
                   if args.case else set().union(*groups.values()))
    if not cases or set(args.case or ()) - set(cases):
        parser.error('没有可归档的案例，或 --case 包含未知案例')
    if any(len(case) != 3 or not case.startswith('S') or not case[1:].isascii() or not case[1:].isdigit()
           for case in cases):
        parser.error('批次清单包含无效的案例编号')
    if destination.exists():
        parser.error('归档目录已存在，请指定新目录')
    destination.mkdir(parents=True)
    copy_files(source, destination / '_batch', BATCH_FILES)
    for group in GROUPS:
        copy_files(source / group, destination / '_batch' / group, ('ab.config.json', 'c.config.json'))
    lines = ['# A/B → C 审阅归档', '', f'源批次 `{source}`', '',
             '| 案例 | 温度 | A/B 状态 | C 状态 | A/B 目录 | 主观维度 | C 补写 |',
             '|---|---:|---|---|---|---|---|']
    for case in cases:
        for group in GROUPS:
            row = groups[group].get(case)
            if row is None:
                continue
            folder = destination / case / group
            folder.mkdir(parents=True, exist_ok=True)
            archive_case(source / group / case, folder)
            (folder / 'status.json').write_text(json.dumps(row, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            links = []
            for name in ('ab_directory.txt', f'{AB_STAGE}/dimensions.json', 'c_writeup.md'):
                path = folder / name
                links.append(f'[{path.name}]({path.relative_to(destination).as_posix()})' if path.is_file() else '—')
            temperature = batch['groups'][group]['temperature']
            lines.append(f"| {case} | {temperature} | {row['ab']['status']} | {row['c']['status']} | "
                         + ' | '.join(links) + ' |')
    (destination / 'index.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(destination / 'index.md')


if __name__ == '__main__':
    main()
