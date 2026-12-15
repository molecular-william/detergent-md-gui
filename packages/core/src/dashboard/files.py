"""Atomic metadata and bounded, symlink-free filesystem operations."""
import hashlib
import json
import os
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path


def _atomic(path, write, *, exclusive=False):
    """Write one file through a temporary dot-file in its own directory, then publish it in one step.

    `write` is called with a binary file object opened on the temporary file and writes its whole contents. The file
    is fsynced before publishing, and the temporary name is always unlinked: a reader sees the old bytes or the new
    ones, and a failure leaves no dot-file behind. `exclusive` publishes with `os.link`, so an existing target makes
    the write a `FileExistsError(path)` instead of a replacement.
    """
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.' + path.name, suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as fp:
            write(fp)
            fp.flush(); os.fsync(fp.fileno())
        if exclusive:
            try:
                os.link(name, path)
            except FileExistsError:
                raise FileExistsError(path) from None
        else:
            os.replace(name, path)
    finally:
        if os.path.exists(name): os.unlink(name)


def _write_json(fp, value):
    fp.write(json.dumps(value, indent=2, allow_nan=False).encode())


def atomic_json(path, value):
    _atomic(path, lambda fp: _write_json(fp, value))


def atomic_text(path, text):
    """Replace a file with exactly this UTF-8 text, through a temporary file in its own directory."""
    _atomic(path, lambda fp: fp.write(text.encode()))


def atomic_copy(source, target):
    """Copy one file into place atomically: a reader sees the old bytes or the new ones, never a half-written file.

    The temporary name is a dot-file in the target's own directory, so `os.replace` is a rename on one filesystem.
    Used where a published artifact is replaced in place rather than created once under a content hash.
    """
    source = Path(source)
    with source.open('rb') as stream:
        _atomic(target, lambda fp: shutil.copyfileobj(stream, fp))


def write_json_exclusive(path, value):
    """Create a JSON file atomically; raise FileExistsError if it already exists.

    Uses os.link so that the create-or-fail test and the publish are the same
    operation. Used by model stores that must never overwrite a prior record.
    """
    _atomic(path, lambda fp: _write_json(fp, value), exclusive=True)


def now_iso():
    """UTC timestamp string used across manifests, jobs and model stores."""
    return datetime.now(timezone.utc).isoformat()


def canonical_json(value):
    """The one serialization every digest in this tree is computed from: sorted keys, compact, no NaN.

    It lives in the lowest module that touches JSON because two serializers hashing the same document gave one value two
    digests -- a composition's `snapshot_hash` and a mapping's content identity -- and only the second was ever compared.
    `models/mappings/identity.canonical_sha256` hashes through here rather than restating the separators.
    """
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def json_sha256(value):
    """Deterministic SHA256 of a JSON-serializable value, from `canonical_json`.

    Records written before 2026-10-21 were hashed with default separators; `dashboard/cli/migrate_digests.py` rewrites
    them, proving each rewrite against the old serializer before it writes.
    """
    return hashlib.sha256(canonical_json(value).encode()).hexdigest()


def stamp(paths):
    """A key that changes when any of these files does: (path, mtime, size) per file.

    The key is what makes a memo content-keyed rather than time-keyed: an unchanged corpus
    is not re-parsed, and a changed one cannot be answered from the old value.
    """
    entries = []
    for path in paths:
        try:
            stat = Path(path).stat()
        except OSError:
            continue
        entries.append((str(path), stat.st_mtime_ns, stat.st_size))
    return tuple(entries)


def memo(store, key, build):
    """One-entry memo keyed on a stamp: rebuild only when the key changes.

    ``store`` is a plain dict the caller owns, so each collaborator keeps its own entry and
    the cache dies with it.
    """
    cached = store.get('entry')
    if cached is not None and cached[0] == key:
        return cached[1]
    value = build()
    store['entry'] = (key, value)
    return value


def safe_files(root):
    root = Path(root)
    if not root.is_dir() or root.is_symlink(): return
    for directory, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if not (Path(directory)/d).is_symlink() and not d.startswith('.'))
        for name in sorted(names):
            path = Path(directory)/name
            if not path.is_symlink() and path.is_file() and not name.startswith('.') and not name.endswith(('.tmp', '.lock')):
                yield path


def stat_snapshot(root):
    """`{relative: (st_size, st_mtime_ns, st_mode)}` for every non-hidden file under `root`, links followed.

    The cheap half of the analysis worker's input guard: an attempt records this before it runs a producer and
    re-stats afterwards, so the producer that publishes only new files costs one walk instead of two full SHA-256
    passes over its staged sources (measured 1.06 s per hash pass on 465 MB). A symbolic link is stated by its
    target's stat, because a staged source is a link and a write through it moves the target; `safe_files` still
    skips links for what an attempt may publish, so the two walks agree on which files are *outputs*. A file that
    cannot be stated is left out, exactly as `safe_files` leaves it out; this reads no bytes at all.
    """
    root = Path(root)
    snapshot = {}
    if not root.is_dir() or root.is_symlink():
        return snapshot
    for directory, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if not d.startswith('.') and not (Path(directory) / d).is_symlink())
        for name in sorted(names):
            if name.startswith('.'):
                continue
            path = Path(directory) / name
            try:
                stat = path.stat()
            except OSError:
                continue
            snapshot[str(path.relative_to(root))] = (stat.st_size, stat.st_mtime_ns, stat.st_mode)
    return snapshot


def sha256(path):
    """The hex digest of a file's bytes."""
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def read_json(path):
    """A JSON file's value, or `None` when it is absent or unreadable.

    A missing or malformed record is a state a reader has to answer with "not recorded", so this reader returns
    `None` rather than raising; a caller that needs to tell absence from damage reads the file itself.
    """
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None


def contained(root, path):
    """The resolved `path` under `root`, or `None` when it is outside or crosses a symlink.

    A relative `path` is taken under `root`. A symlink anywhere on the way inside the root -- the path itself or a
    parent -- is refused rather than followed, because a run-relative name must not be a way out of the run. The
    caller decides whether the answer must be a file, a directory or a suffix; an absent target still resolves and
    answers its path.
    """
    root = Path(root).resolve()
    candidate = Path(path)
    if not candidate.is_absolute():
        candidate = root / candidate
    if any(part.is_symlink() for part in (candidate, *candidate.parents)
           if part == root or part.is_relative_to(root)):
        return None
    try:
        resolved = candidate.resolve()
    except (OSError, RuntimeError):
        return None
    if resolved != root and root not in resolved.parents:
        return None
    return resolved


def hashes(root):
    return {str(p.relative_to(root)): sha256(p) for p in safe_files(root)}


def verify(root, expected):
    if Path(root).is_symlink(): raise ValueError('Checksum roots must not be symbolic links')
    root = Path(root).resolve()
    if not expected: raise ValueError('No checksums recorded; clone this legacy run instead')
    for relative, digest in expected.items():
        path = root/relative
        if not path.resolve().is_relative_to(root) or path.is_symlink() or not path.is_file() or sha256(path) != digest:
            raise ValueError(f'Cannot reuse changed or missing artifact: {relative}')