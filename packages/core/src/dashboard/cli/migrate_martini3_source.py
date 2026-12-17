"""Point every prepared run at the published Martini 3 set under `references/`.

The published set is now read in place from `references/` by `dashboard.martini3`; the per-workspace install at
`martini3/<version>/` is gone. A run prepared before that change still names the workspace install:

* topology files under `runs/` and `parameterizations/` carry `#include "...martini3/..."` paths, at three different
  relative depths;
* run records (`manifest.json`, `inputs/inputs.json`, `provenance.json` and the staged copies under
  `sources/shared/*/manifest.json`) carry input entries with `root: workspace` and a `martini3/...` path, and a
  Martini `settings.force_field.root` naming the workspace install;
* the stage digests in each run manifest cover the topology files whose bytes change, so they have to follow.

This migration rewrites those three things once, dry-run by default:

* every `#include` pointing at `martini3/...` becomes the relative path from that topology's own directory to the
  published file under `references/`;
* every such input entry becomes `root: repo` with the published path (`martini3.relative(name)`), and the
  Martini `settings.force_field.root` becomes `references` (its version stays the published set version);
* every digest map entry that names a rewritten topology is recomputed from the rewritten bytes.

Historical snapshots are left as they were: `resume_history/` copies, `.named-migration/` backups and GROMACS
`#...#` backups are not rewritten. Each original is kept in `<workspace>/.named-migration/martini3-source.json`
and `--rollback` restores it. The operation is idempotent: an already-migrated workspace reports unchanged and
writes nothing. It refuses to run while a run or analysis is working.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
from pathlib import Path

from dashboard import files, martini3, paths
from dashboard.cli._workspace import _busy, _ledger_path, _save_ledger, _selected

TOOL = 'dashboard.cli.migrate_martini3_source'
VERSION = 1
BACKUP = Path('.named-migration') / 'martini3-source.json'
RUNS = Path('runs')
PARAMETERIZATIONS = Path('parameterizations')
LEGACY = 'martini3/'
SUFFIXES = ('.top', '.itp', '.json')
#: One GROMACS `#include` line whose quoted path names a file in the legacy workspace install.
INCLUDE = re.compile(
    r'^(?P<lead>\s*#include\s+")(?P<path>[^"]*?martini3/(?:[^"/]+/)*(?P<name>[^"/]+))(?P<tail>")', re.M)


class Refusal(ValueError):
    """One file cannot be rewritten without guessing; the whole migration writes nothing."""


def _relative(workspace, path):
    return Path(path).relative_to(workspace).as_posix()


def _read_text(path):
    try:
        return Path(path).read_text()
    except (OSError, UnicodeDecodeError) as exc:
        raise Refusal(f'{path}: {exc}') from exc


def _candidates(workspace):
    """Every topology and JSON record under the two stores, minus historical snapshots and GROMACS backups."""
    workspace = Path(workspace)
    for base in (workspace / RUNS, workspace / PARAMETERIZATIONS):
        if not base.is_dir():
            continue
        for path in sorted(base.rglob('*')):
            if not path.is_file() or path.is_symlink() or path.suffix not in SUFFIXES:
                continue
            if 'resume_history' in path.relative_to(workspace).parts:
                continue
            if path.name.startswith('#') and path.name.endswith('#'):
                continue
            yield path


def _rewrite_topology(text, path, project_root):
    """The file's text with every legacy Martini include repointed, or a refusal for a name the set lacks."""
    def replace(match):
        name = match.group('name')
        try:
            target = martini3.include(name, path.parent, project_root=project_root)
        except (OSError, ValueError) as exc:
            raise Refusal(f'{path}: {name}: {exc}') from exc
        return match.group('lead') + target + match.group('tail')

    rewritten = INCLUDE.sub(replace, text)
    for line in rewritten.splitlines():
        if line.lstrip().startswith('#include') and 'martini3/' in line:
            raise Refusal(f'{path}: a Martini include was not recognised: {line.strip()}')
    return rewritten


def _rewrite_records(node, project_root):
    """Repoint legacy input entries and the Martini force-field root, in place, at any depth."""
    if isinstance(node, dict):
        if node.get('root') == 'workspace' and isinstance(node.get('path'), str) \
                and node['path'].startswith(LEGACY):
            name = node['path'].rsplit('/', 1)[-1]
            try:
                node['path'] = martini3.relative(name, project_root=project_root)
            except (OSError, ValueError) as exc:
                raise Refusal(f'the Martini input {name!r} is not a published file: {exc}') from exc
            node['root'] = 'repo'
        if 'root' in node and 'files' in node and node.get('version') == martini3.VERSION:
            root = node.get('root')
            if isinstance(root, str) and root.rstrip('/').endswith('/martini3'):
                node['root'] = 'references'
        for value in node.values():
            _rewrite_records(value, project_root)
    elif isinstance(node, list):
        for value in node:
            _rewrite_records(value, project_root)


def _stages_root(cwd):
    """The `stages/` directory a stage's `cwd` sits under, or None when it is not one."""
    for path in (Path(cwd), *Path(cwd).parents):
        if path.name == 'stages':
            return path
    return None


def _update_map(mapping, base, new_hashes):
    """Replace a digest entry's value when its key names a rewritten file."""
    if not isinstance(mapping, dict):
        return
    for relative in list(mapping):
        if not isinstance(relative, str):
            continue
        try:
            resolved = (Path(base) / relative).resolve()
        except OSError:
            continue
        if resolved in new_hashes:
            mapping[relative] = new_hashes[resolved]


def _update_manifest_digests(document, path, new_hashes):
    """Recompute the digest entries a manifest records for the rewritten topology files."""
    stages = document.get('stages') if isinstance(document.get('stages'), list) else []
    bases = [stage.get('cwd') for stage in stages if isinstance(stage, dict) and isinstance(stage.get('cwd'), str)]
    stages_root = path.parent / 'stages'
    if not stages_root.is_dir() and bases:
        stages_root = _stages_root(bases[0]) or stages_root
    _update_map(document.get('inputs_sha256'), stages_root, new_hashes)
    for stage in stages:
        if not isinstance(stage, dict):
            continue
        cwd = stage.get('cwd')
        if not isinstance(cwd, str) or not cwd:
            continue
        for key in ('inputs_sha256', 'outputs_sha256'):
            _update_map(stage.get(key), cwd, new_hashes)
        _update_map(stage.get('dependency_sha256'), _stages_root(cwd) or stages_root, new_hashes)


def _json_text(document):
    return json.dumps(document, indent=2, allow_nan=False)


def plan(workspace, *, project_root=None):
    """What the migration would rewrite. Reads and calculates only; `entries` carry the before/after text."""
    workspace = Path(workspace)
    project_root = Path(project_root) if project_root is not None else paths.current().project_root
    candidates = list(_candidates(workspace))
    topology_updates = {}
    for path in candidates:
        if path.suffix not in ('.top', '.itp'):
            continue
        text = _read_text(path)
        if 'martini3/' not in text:
            continue
        rewritten = _rewrite_topology(text, path, project_root)
        if rewritten != text:
            topology_updates[path] = rewritten
    new_hashes = {path.resolve(): hashlib.sha256(text.encode()).hexdigest()
                  for path, text in topology_updates.items()}
    entries = []
    for path in candidates:
        if path not in topology_updates and path.suffix not in ('.json',):
            continue
        relative = _relative(workspace, path)
        if path in topology_updates:
            before = _read_text(path)
            entries.append({'path': relative, 'kind': 'topology', 'status': 'write',
                            'before': before, 'after': topology_updates[path]})
            continue
        text = _read_text(path)
        if 'martini3' not in text:
            continue
        try:
            document = json.loads(text)
        except ValueError as exc:
            raise Refusal(f'{path}: {exc}') from exc
        original = copy.deepcopy(document)
        try:
            _rewrite_records(document, project_root)
        except Refusal as exc:
            raise Refusal(f'{path}: {exc}') from exc
        if path.name == 'manifest.json':
            _update_manifest_digests(document, path, new_hashes)
        if document == original:
            entries.append({'path': relative, 'kind': 'record', 'status': 'unchanged'})
            continue
        entries.append({'path': relative, 'kind': 'record', 'status': 'write',
                        'before': text, 'after': _json_text(document)})
    return {'workspace': str(workspace), 'project_root': str(project_root),
            'busy': _busy(workspace), 'entries': entries}


def _verify(workspace, project_root, entries):
    """Every rewritten include, published input and recorded digest now agrees with the bytes on disk."""
    workspace, project_root = Path(workspace), Path(project_root)
    changed = {workspace / entry['path']: hashlib.sha256((workspace / entry['path']).read_bytes())
               .hexdigest() for entry in entries if entry['status'] == 'write'}
    changed = {path.resolve(): digest for path, digest in changed.items()}
    for entry in entries:
        if entry['status'] != 'write':
            continue
        path = workspace / entry['path']
        if entry['kind'] == 'topology':
            text = path.read_text()
            for line in text.splitlines():
                if not line.lstrip().startswith('#include'):
                    continue
                match = re.search(r'#include\s+"([^"]+)"', line)
                if not match:
                    continue
                include = match.group(1)
                if 'martini3/' in include:
                    raise ValueError(f'{entry["path"]}: still names the workspace install: {include}')
                target = (path.parent / include)
                if 'references' in include and not target.is_file():
                    raise ValueError(f'{entry["path"]}: include does not resolve: {include}')
        else:
            document = json.loads(path.read_text())
            for node in _dicts(document):
                root, recorded = node.get('root'), node.get('path')
                if root == 'workspace' and isinstance(recorded, str) and recorded.startswith(LEGACY):
                    raise ValueError(f'{entry["path"]}: a legacy Martini input remains: {recorded}')
                if root == 'repo' and isinstance(recorded, str) and recorded.startswith('references/'):
                    if not (project_root / recorded).is_file():
                        raise ValueError(f'{entry["path"]}: recorded input does not resolve: {recorded}')
            if path.name == 'manifest.json':
                _verify_digests(document, path, changed)
    # A second plan must find nothing left to rewrite.
    again = plan(workspace, project_root=project_root)
    remaining = [entry['path'] for entry in again['entries'] if entry['status'] == 'write']
    if remaining:
        raise ValueError('files still name the workspace install: ' + ', '.join(remaining))


def _dicts(node):
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _dicts(value)
    elif isinstance(node, list):
        for value in node:
            yield from _dicts(value)


def _verify_digests(document, path, changed):
    """Every stage digest entry that names a rewritten file matches the rewritten bytes."""
    stages = document.get('stages')
    if not isinstance(stages, list):
        return
    for stage in stages:
        if not isinstance(stage, dict):
            continue
        cwd = stage.get('cwd')
        if not isinstance(cwd, str) or not cwd:
            continue
        bases = {'inputs_sha256': Path(cwd), 'outputs_sha256': Path(cwd),
                 'dependency_sha256': _stages_root(cwd) or (path.parent / 'stages')}
        for key, base in bases.items():
            recorded = stage.get(key)
            if not isinstance(recorded, dict):
                continue
            for relative, digest in recorded.items():
                try:
                    resolved = (base / relative).resolve()
                except OSError:
                    continue
                if resolved in changed and changed[resolved] != digest:
                    raise ValueError(f'{path}: {stage.get("name")} records a stale digest for {relative}')


def _ledger(workspace):
    path = _ledger_path(workspace, BACKUP.name)
    document = {}
    if path.is_file():
        try:
            loaded = json.loads(path.read_text())
        except ValueError as exc:
            raise Refusal(f'{path}: {exc}') from exc
        if not isinstance(loaded, dict):
            raise Refusal(f'{path}: the ledger is not an object')
        document = loaded
    document.update(tool=TOOL, version=VERSION, workspace=str(workspace),
                    created_at=document.get('created_at') or files.now_iso())
    document.setdefault('files', {})
    return document


def apply(entries, workspace, *, project_root=None):
    """Write each planned change, backing up every original first, then verify the whole migration."""
    workspace = Path(workspace)
    project_root = Path(project_root or entries.get('project_root') or paths.current().project_root)
    busy = _busy(workspace)
    if busy:
        raise RuntimeError('a run or analysis is working: ' + ', '.join(busy))
    writes = [entry for entry in entries.get('entries') or [] if entry['status'] == 'write']
    if not writes:
        return []
    ledger = _ledger(workspace)
    for entry in writes:
        previous = ledger['files'].get(entry['path'])
        original = previous.get('original') if isinstance(previous, dict) else None
        ledger['files'][entry['path']] = {
            'original': original if isinstance(original, str) else entry['before'],
            'applied_at': files.now_iso(),
        }
    _save_ledger(workspace, BACKUP.name, ledger)
    written = []
    try:
        for entry in writes:
            files.atomic_text(workspace / entry['path'], entry['after'])
            written.append(entry)
        _verify(workspace, project_root, entries.get('entries') or [])
    except (OSError, ValueError) as exc:
        for entry in written:
            files.atomic_text(workspace / entry['path'], entry['before'])
        raise ValueError(f'the migrated files do not verify; the originals are back: {exc}') from exc
    return written


def rollback(workspace):
    """Restore every file the ledger backed up; None when there is no ledger to roll back from."""
    workspace = Path(workspace)
    busy = _busy(workspace)
    if busy:
        raise RuntimeError('a run or analysis is working: ' + ', '.join(busy))
    path = _ledger_path(workspace, BACKUP.name)
    if not path.is_file():
        print(f'no ledger at {path}')
        return None
    document = json.loads(path.read_text())
    restored = []
    for relative, entry in (document.get('files') or {}).items():
        if not isinstance(entry, dict) or not isinstance(entry.get('original'), str):
            continue
        files.atomic_text(workspace / relative, entry['original'])
        restored.append(relative)
    document['rolled_back_at'] = files.now_iso()
    _save_ledger(workspace, BACKUP.name, document)
    return len(restored)


def summary(entries):
    counts = {'write': 0, 'unchanged': 0, 'refused': 0}
    for entry in entries:
        counts[entry['status']] = counts.get(entry['status'], 0) + 1
    return counts


def _line(entries):
    for entry in entries:
        if entry['status'] == 'write':
            print(f'migrate {entry["kind"]} {entry["path"]}')


def main(argv=None):
    parser = argparse.ArgumentParser(
        description='Point prepared runs at the published Martini 3 files under references/ (dry run by default)')
    parser.add_argument('--workspace', type=Path, default=None,
                        help='a workspace (the directory holding runs/; default: the live one)')
    parser.add_argument('--project-root', type=Path, default=None,
                        help='the repository holding references/ (default: the checkout)')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--apply', action='store_true', help='write the migration (default: report only)')
    mode.add_argument('--rollback', action='store_true', help='restore from the ledger backup')
    args = parser.parse_args(argv)
    with _selected(args.workspace, args.project_root) as workspace:
        project_root = paths.current().project_root
        if args.rollback:
            undone = rollback(workspace)
            if undone is None:
                return 1
            print(f'rollback={undone}')
            return 0
        try:
            entries = plan(workspace, project_root=project_root)
        except Refusal as exc:
            print(f'refused: {exc}')
            return 1
        if entries['busy']:
            print('refused: a run or analysis is working: ' + ', '.join(entries['busy']))
            return 1
        counts = summary(entries['entries'])
        print(f'write={counts["write"]} unchanged={counts["unchanged"]}')
        _line(entries['entries'])
        if args.apply:
            try:
                apply(entries, workspace, project_root=project_root)
            except (OSError, ValueError, RuntimeError) as exc:
                print(f'refused: {exc}')
                return 1
        return 0


if __name__ == '__main__':
    raise SystemExit(main())
