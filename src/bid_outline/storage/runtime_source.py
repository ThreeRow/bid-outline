"""Capture executable package text for single-run audit and stage experiments."""
from functools import lru_cache
from hashlib import sha256
from pathlib import Path


@lru_cache(maxsize=4)
def _capture(entries):
    files = {}
    for relative, absolute, _size, _mtime in entries:
        raw = Path(absolute).read_bytes()
        files[relative] = {'sha256': sha256(raw).hexdigest(), 'text': raw.decode('utf-8')}
    return files


def capture_source():
    root = Path(__file__).resolve().parents[1]
    files = sorted(p for p in root.rglob('*') if p.is_file() and p.suffix in {'.py', '.txt', '.md', '.json'})
    entries = tuple((str(p.relative_to(root)), str(p), p.stat().st_size, p.stat().st_mtime_ns) for p in files)
    return _capture(entries)
