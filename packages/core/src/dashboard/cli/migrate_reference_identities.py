"""Replace a pre-version AA reference's molecule snapshot and identity with the named selection.

A reference published before molecules moved into version folders records an unversioned legacy selection and the
file-digest identity of that time. `references.verify` now compares the record's `molecule_identity` with the
identity of the current `<id>/<version>` selection, so those old references are listed as unavailable even though
the run and its artifacts are intact. This migration rewrites only the reference record's `molecule_snapshot` and
`molecule_identity`; the artifacts, their digests and the edition stay exactly as published.

The old snapshot is replaced only when it proves to describe the current version folder: the same molecule id,
metadata (apart from the version field added by the version migration), inputs and atom count, and every
non-metadata file digest it recorded still matches the folder. A mismatch refuses the whole run of the tool rather
than letting one reference be relabelled as another. Dry run by default; `--apply` writes. Every original record is
kept in `<workspace>/.named-migration/reference-identities.json`, and `--rollback` restores it. Idempotent.
"""
from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path

from dashboard import files, paths
from dashboard.analysis.runs import references
from dashboard.cli._workspace import _busy, _ledger_path, _save_ledger, summary_line
from dashboard.models.molecules import aa as aa_molecules

TOOL = 'dashboard.cli.migrate_reference_identities'
VERSION = 1
BACKUP = Path('.named-migration') / 'reference-identities.json'
RUNS = Path('runs')
REFERENCE = Path('stages/07_reference/reference.json')


class Refusal(ValueError):
    """One reference record cannot be rewritten without losing what it says; the whole run writes nothing."""


def _read(path):
    try:
        record = json.loads(Path(path).read_text())
    except (OSError, ValueError) as exc:
        raise Refusal(f'{Path(path).name}: {exc}') from exc
    if not isinstance(record, dict):
        raise Refusal(f'{Path(path).name} is not an object')
    return record


def _relative(path):
    """A recorded molecule-relative file path, refusing escapes and absolute names."""
    value = Path(str(path))
    if value.is_absolute() or '..' in value.parts:
        raise Refusal(f'the legacy snapshot names a path outside the molecule folder: {path}')
    return value


def _same_molecule(old, selected, folder):
    """Why the legacy snapshot is not the current selection, or None when it proves to be the same molecule."""
    if old.get('id') != selected.get('id'):
        return f'id {old.get("id")!r} != {selected.get("id")!r}'
    if 'atom_count' in old and old.get('atom_count') != selected.get('atom_count'):
        return 'atom_count differs'
    for key in ('adapter', 'kind', 'cg_residue_name'):
        if key in old and key in selected and old.get(key) != selected.get(key):
            return f'{key} differs'
    old_inputs, new_inputs = old.get('inputs') or {}, selected.get('inputs') or {}
    for key in ('topology', 'coordinates'):
        if key in old_inputs and old_inputs.get(key) != new_inputs.get(key):
            return f'inputs.{key} differs'
    old_metadata, new_metadata = old.get('metadata'), selected.get('metadata')
    if not isinstance(old_metadata, dict) or not isinstance(new_metadata, dict):
        return 'metadata is not an object'
    # The version migration added `version` to every metadata file; every other field must match.
    old_version = old.get('version', old_metadata.get('version'))
    if old_version is not None and old_version != selected.get('version'):
        return f'version {old_version!r} != {selected.get("version")!r}'
    old_chemistry = {key: value for key, value in old_metadata.items() if key != 'version'}
    new_chemistry = {key: value for key, value in new_metadata.items() if key != 'version'}
    if old_chemistry != new_chemistry:
        return 'metadata differs'
    digests = old.get('sha256')
    if isinstance(digests, dict):
        for relative, wanted in digests.items():
            if relative == 'metadata.json':
                continue
            target = folder / _relative(relative)
            if target.is_symlink() or not target.is_file():
                return f'the recorded molecule file is missing: {relative}'
            if files.sha256(target) != wanted:
                return f'the recorded molecule file changed: {relative}'
    return None


def _plan_record(workspace, project_root, path):
    """What the migration would do to one reference record; `status` is `write`, `unchanged` or `refused`."""
    run = path.parent.parent.parent.name
    base = {'run': run, 'path': (RUNS / run / REFERENCE).as_posix()}
    try:
        original = _read(path)
    except Refusal as exc:
        return {**base, 'status': 'refused', 'reason': str(exc)}
    snapshot = original.get('molecule_snapshot')
    if not isinstance(snapshot, dict):
        return {**base, 'status': 'refused', 'reason': 'the reference record has no molecule_snapshot object'}
    molecule_id = snapshot.get('id')
    if not isinstance(molecule_id, str) or not molecule_id:
        return {**base, 'status': 'refused', 'reason': 'the reference record names no molecule_id'}
    version = snapshot.get('version') if isinstance(snapshot.get('version'), str) else None
    try:
        selected = aa_molecules.selection(Path(project_root) / 'molecules', molecule_id, 'aa_only',
                                          version=version)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return {**base, 'status': 'refused', 'reason': f'the molecule cannot be selected: {exc}'}
    try:
        folder = aa_molecules.selected_folder(Path(project_root) / 'molecules', selected)
        difference = None if snapshot == selected else _same_molecule(snapshot, selected, folder)
    except (OSError, ValueError, Refusal) as exc:
        return {**base, 'status': 'refused', 'reason': str(exc)}
    if difference:
        return {**base, 'status': 'refused', 'reason': f'the legacy snapshot does not match the molecule: {difference}'}
    document = copy.deepcopy(original)
    document['molecule_snapshot'] = selected
    document['molecule_identity'] = references.identity(selected)
    if document == original:
        return {**base, 'status': 'unchanged'}
    return {**base, 'status': 'write', 'original': original, 'document': document,
            'old_identity': original.get('molecule_identity'),
            'identity': document['molecule_identity'], 'version': selected.get('version')}


def plan(workspace=None, *, project_root=None):
    """What the migration would rewrite in one workspace. Reads only."""
    root = Path(workspace) if workspace is not None else Path(paths.current().workspace)
    project = Path(project_root) if project_root is not None else Path(paths.current().project_root)
    runs = root / RUNS
    found = sorted(runs.glob(f'*/{REFERENCE.as_posix()}')) if runs.is_dir() else []
    return [_plan_record(root, project, path) for path in found
            if path.is_file() and not path.is_symlink() and not path.parent.is_symlink()]


def _ledger(workspace):
    path = _ledger_path(Path(workspace), BACKUP.name)
    document = json.loads(path.read_text()) if path.is_file() else {}
    if not isinstance(document.get('references'), dict):
        document['references'] = {}
    document.update(tool=TOOL, version=VERSION, workspace=str(workspace),
                    created_at=document.get('created_at') or files.now_iso())
    return document


def _verify(entries, workspace, project_root):
    """Read every rewritten record back through the reference verifier; raise when one still refuses."""
    for entry in entries:
        if entry['status'] not in ('write', 'unchanged'):
            continue
        run_dir = Path(workspace) / RUNS / entry['run']
        record = _read(run_dir / REFERENCE)
        snapshot = record.get('molecule_snapshot') or {}
        try:
            selected = aa_molecules.selection(Path(project_root) / 'molecules', snapshot.get('id'), 'aa_only',
                                              version=snapshot.get('version'))
            references.verify(run_dir, molecule_snapshot=selected)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise Refusal(f'{entry["run"]}: the migrated reference does not verify: {exc}') from exc


def apply(entries, workspace=None, *, project_root=None):
    """Rewrite each planned reference, backing its original up first, then verify it."""
    root = Path(workspace) if workspace is not None else Path(paths.current().workspace)
    project = Path(project_root) if project_root is not None else Path(paths.current().project_root)
    if any(entry['status'] == 'refused' for entry in entries):
        raise ValueError('a refused migration writes nothing')
    busy = _busy(root)
    if busy:
        raise RuntimeError('a run or analysis is working: ' + ', '.join(busy))
    writes = [entry for entry in entries if entry['status'] == 'write']
    if not writes:
        return []
    ledger = _ledger(root)
    for entry in writes:
        previous = ledger['references'].get(entry['run'])
        original = previous.get('original') if isinstance(previous, dict) else None
        ledger['references'][entry['run']] = {
            'path': entry['path'],
            # A re-apply must not replace the pre-migration bytes with already-migrated ones.
            'original': original if isinstance(original, dict) else entry['original'],
            'migrated': entry['document'],
            'applied_at': files.now_iso(),
        }
    _save_ledger(root, BACKUP.name, ledger)
    written = []
    try:
        for entry in writes:
            files.atomic_json(root / entry['path'], entry['document'])
            written.append(entry)
        _verify(entries, root, project)
    except (OSError, ValueError, Refusal) as exc:
        for entry in written:
            files.atomic_json(root / entry['path'], entry['original'])
        raise ValueError(f'the migrated references do not verify; the originals are back: {exc}') from exc
    return written


def rollback(workspace=None):
    """Restore every reference the ledger backed up; None when there is no ledger to roll back from."""
    root = Path(workspace) if workspace is not None else Path(paths.current().workspace)
    path = _ledger_path(root, BACKUP.name)
    if not path.is_file():
        print(f'no ledger at {path}')
        return None
    busy = _busy(root)
    if busy:
        raise RuntimeError('a run or analysis is working: ' + ', '.join(busy))
    document = json.loads(path.read_text())
    restored = []
    for run, entry in (document.get('references') or {}).items():
        if not isinstance(entry, dict) or not isinstance(entry.get('original'), dict):
            continue
        relative = entry.get('path') or (RUNS / run / REFERENCE).as_posix()
        files.atomic_json(root / relative, entry['original'])
        restored.append(run)
    return len(restored)


def summary(entries):
    return summary_line(entries, 'write')


def _line(entries, applied):
    for entry in entries:
        if entry['status'] == 'write':
            print(f'{"migrated" if applied else "migrate"} {entry["run"]}: '
                  f'molecule {entry.get("version") or "?"}, identity {str(entry.get("identity"))[:12]}')
        elif entry['status'] == 'unchanged':
            print(f'unchanged {entry["run"]}')
        else:
            print(f'{entry["run"]} refused: {entry["reason"]}')


def main(argv=None):
    parser = argparse.ArgumentParser(
        description='Rewrite legacy AA reference molecule snapshots and identities (dry run by default)')
    parser.add_argument('--workspace', type=Path, default=None,
                        help='a workspace (the directory holding runs/; default: the live one)')
    parser.add_argument('--apply', action='store_true', help='write the migration (default: report only)')
    parser.add_argument('--rollback', action='store_true',
                        help=f'restore the reference records backed up in {BACKUP.as_posix()}')
    args = parser.parse_args(argv)
    workspace = args.workspace if args.workspace is not None else Path(paths.current().workspace)
    if args.rollback:
        try:
            undone = rollback(workspace)
        except (OSError, ValueError, RuntimeError) as exc:
            print(f'refused: {exc}')
            return 1
        if undone is None:
            return 1
        print(f'rollback={undone}')
        return 0
    entries = plan(workspace)
    if args.apply:
        if any(entry['status'] == 'refused' for entry in entries):
            print(summary(entries))
            _line(entries, False)
            return 1
        try:
            apply(entries, workspace)
        except (OSError, ValueError, RuntimeError) as exc:
            print(f'refused: {exc}')
            return 1
    print(summary(entries))
    _line(entries, args.apply)
    return 1 if any(entry['status'] == 'refused' for entry in entries) else 0


if __name__ == '__main__':
    raise SystemExit(main())
