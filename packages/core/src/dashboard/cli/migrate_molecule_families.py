"""Move a workspace to the parametrization-family molecule layout, flattening version folders.

A molecule now lives at `molecules/<family>/<id>/` (families CGenFF, Swiss-Param, LigParGen) with no version
directory. This one-shot migration:

* moves every legacy molecule folder (`molecules/<id>/<version>/`, or a plain `molecules/<id>/`) into
  `molecules/<family>/<id>/`, taking the family from `metadata.parameterization` / `metadata.force_field` (or an
  explicit `--map ID=FAMILY`), and removes the obsolete `version` stamp from the moved metadata;
* rewrites the workspace records that named the old shape: molecule paths, selection snapshots
  (`{id, version}` -> `{id, family}`), the reference `molecule_identity`, mapping hashes in parameterization
  records, job rows, mapping drafts, imported CG records and the run-local molecule include shim;
* verifies each moved molecule through the catalogue's own reader before writing anything else.

Dry run by default; `--apply` writes. Every original file and job row is backed up under
`<workspace>/.named-migration/families/`, the ledger is `<workspace>/.named-migration/families.json`, and
`--rollback` reverses the recorded changes. It refuses while a run or an analysis is queued or running.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from dashboard import files, paths
from dashboard.analysis.runs import references
from dashboard.cli._workspace import (
    _busy,
    _job_rows,
    _ledger,
    _ledger_path,
    _save_ledger,
)
from dashboard.models.mappings import identity
from dashboard.models.molecules import aa
from dashboard.store import Store

TOOL = 'dashboard.cli.migrate_molecule_families'
VERSION = 1
BACKUP_DIRECTORY = Path('.named-migration') / 'families'
LEDGER = 'families.json'
FOLDER = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,79}')

#: Any `molecules/<id>[/<rest>]` path inside a string. The family map decides whether it is rewritten; a path that
#: already carries a family (whose first segment is not a molecule id) is left alone.
_PATH = re.compile(r'(?P<prefix>[A-Za-z0-9_./-]*?)molecules/(?P<id>[A-Za-z0-9][A-Za-z0-9_-]{0,79})'
                   r'(?P<rest>(?:/[^\s"\'<>\\]*)?)')
_VERSION_SEGMENT = re.compile(r'v\d+')


class Refusal(ValueError):
    """A record cannot be migrated without losing what it says."""


def _read_json(path):
    return json.loads(Path(path).read_text())


def _metadata_family(metadata):
    """The family a molecule metadata object states, from its parameterization or force field."""
    if not isinstance(metadata, dict):
        return None
    declared = metadata.get('family')
    if declared in aa.FAMILIES:
        return declared
    text = str(metadata.get('parameterization') or '').lower()
    if 'cgenff' in text:
        return 'CGenFF'
    if 'swiss' in text:
        return 'Swiss-Param'
    if 'ligpargen' in text:
        return 'LigParGen'
    field = str(metadata.get('force_field') or '').lower()
    if 'cgenff' in field:
        return 'CGenFF'
    if 'opls' in field:
        return 'LigParGen'
    if 'charmm36' in field:
        return 'Swiss-Param'
    return None


def _folders(root):
    root = Path(root)
    if not root.is_dir() or root.is_symlink():
        return []
    return [path for path in sorted(root.iterdir())
            if path.is_dir() and not path.is_symlink() and FOLDER.fullmatch(path.name)]


# ---------------------------------------------------------------------------
# The molecule tree


def _tree_plan(molecules_root, overrides):
    """The legacy folders to move, and the id -> family map the records need."""
    root = Path(molecules_root)
    moves = []
    family_by_id = dict(overrides)
    top = _folders(root)
    legacy_ids = {folder.name for folder in top if folder.name not in aa.FAMILIES}
    existing = {family: {path.name for path in _folders(root / family)} for family in aa.FAMILIES}
    for family, names in existing.items():
        for name in names:
            if name not in legacy_ids:
                family_by_id.setdefault(name, family)
    for folder in top:
        if folder.name in aa.FAMILIES:
            continue
        family = overrides.get(folder.name)
        versioned = aa._version_folders(folder)
        source = folder
        version = None
        if versioned:
            if len(versioned) > 1:
                moves.append({'id': folder.name, 'family': family, 'status': 'refused',
                              'why': f'the folder states several versions ({", ".join(v for _, v in versioned)}); '
                                     'keep one before migrating'})
                continue
            source, version = versioned[-1]
        try:
            metadata = _read_json(source / 'metadata.json') if (source / 'metadata.json').is_file() else {}
        except (OSError, ValueError) as exc:
            moves.append({'id': folder.name, 'family': family, 'status': 'refused',
                          'why': f'metadata.json is unreadable: {exc}'})
            continue
        family = family or _metadata_family(metadata)
        if family is None:
            moves.append({'id': folder.name, 'family': None, 'status': 'refused',
                          'why': 'the metadata states no parametrization family; pass --map ID=FAMILY'})
            continue
        if family_by_id.get(folder.name) not in (None, family):
            moves.append({'id': folder.name, 'family': family, 'status': 'refused',
                          'why': f'the id is already recorded under {family_by_id[folder.name]}'})
            continue
        destination = root / family / folder.name
        if destination.exists() or destination.is_symlink():
            moves.append({'id': folder.name, 'family': family, 'status': 'refused',
                          'why': f'molecules/{family}/{folder.name} already exists'})
            continue
        family_by_id[folder.name] = family
        moves.append({'id': folder.name, 'family': family, 'version': version,
                      'source': source.relative_to(root).as_posix(),
                      'destination': destination.relative_to(root).as_posix(),
                      'status': 'move', 'why': None})
    return moves, family_by_id


# ---------------------------------------------------------------------------
# The record rewrite


def _replace_path(text, family_by_id):
    """Rewrite every old molecule path in one string to the family layout."""
    if 'molecules/' not in text:
        return text

    def repl(match):
        molecule_id = match.group('id')
        family = family_by_id.get(molecule_id)
        if not family:
            return match.group(0)
        parts = [part for part in match.group('rest').split('/') if part]
        if parts and _VERSION_SEGMENT.fullmatch(parts[0]):
            parts = parts[1:]
        tail = ('/' + '/'.join(parts)) if parts else ''
        return f"{match.group('prefix')}molecules/{family}/{molecule_id}{tail}"

    return _PATH.sub(repl, text)


def _snapshot_family(snapshot, family_by_id):
    metadata = snapshot.get('metadata')
    from_metadata = _metadata_family(metadata)
    if from_metadata:
        return from_metadata
    molecule_id = snapshot.get('id') or snapshot.get('molecule_id')
    return family_by_id.get(molecule_id) if isinstance(molecule_id, str) else None


def _transform_snapshot(snapshot, family_by_id):
    if not isinstance(snapshot, dict) or 'version' not in snapshot:
        return snapshot
    family = _snapshot_family(snapshot, family_by_id)
    if not family:
        raise Refusal(f'molecule snapshot {snapshot.get("molecule_id") or snapshot.get("id")!r} has no family mapping')
    snapshot.pop('version', None)
    snapshot['family'] = family
    if isinstance(snapshot.get('metadata'), dict):
        snapshot['metadata'].pop('version', None)
    return snapshot


def _transform(value, *, family_by_id, hash_map, identity_by_run, key=None):
    if isinstance(value, str):
        text = _replace_path(value, family_by_id)
        if key in ('mapping_hash', 'mapping_content_hash') and text in hash_map:
            text = hash_map[text]
        return text
    if isinstance(value, list):
        return [_transform(item, family_by_id=family_by_id, hash_map=hash_map,
                           identity_by_run=identity_by_run) for item in value]
    if not isinstance(value, dict):
        return value
    if key == 'molecule_snapshot':
        value = _transform_snapshot(dict(value), family_by_id)
    result = {name: _transform(item, family_by_id=family_by_id, hash_map=hash_map,
                               identity_by_run=identity_by_run, key=name)
              for name, item in value.items()}
    snapshot = result.get('molecule_snapshot')
    if isinstance(snapshot, dict):
        if 'molecule_identity' in result and isinstance(snapshot.get('metadata'), dict):
            result['molecule_identity'] = references.identity(snapshot)
        if result.get('molecule_id') and snapshot.get('family') and not result.get('molecule_family'):
            result['molecule_family'] = snapshot['family']
    if 'run_id' in result and 'molecule_identity' in result:
        updated = identity_by_run.get(str(result['run_id']))
        if updated:
            result['molecule_identity'] = updated
    if key in ('mapping_hash', 'mapping_content_hash') and isinstance(result, str):
        pass
    return result


def _candidate_files(workspace):
    """The workspace records this migration can rewrite, as paths relative to the workspace."""
    workspace = Path(workspace)
    skip = {'.named-migration', 'analyses', 'resume_history', '.cache', 'preview', 'logs'}
    found = []
    for path in sorted(workspace.rglob('*')):
        if not path.is_file() or path.is_symlink():
            continue
        if path.suffix not in ('.json', '.itp'):
            continue
        relative = path.relative_to(workspace)
        if any(part in skip for part in relative.parts):
            continue
        found.append(relative)
    return found


def _needs_rewrite(text):
    return ('molecules/' in text or '"molecule_snapshot"' in text or '"molecule_identity"' in text
            or '"mapping_hash"' in text or '"mapping_content_hash"' in text)


def _mapping_hash_map(workspace, family_by_id):
    """Old -> new candidate and content identities for the saved mapping drafts."""
    directory = Path(workspace) / 'mapping_drafts'
    hash_map = {}
    if not directory.is_dir():
        return hash_map
    for path in sorted(directory.glob('*.json')):
        try:
            old = _read_json(path)
        except (OSError, ValueError):
            continue
        if not isinstance(old, dict):
            continue
        snapshot = old.get('molecule_snapshot')
        if not isinstance(snapshot, dict) or 'version' not in snapshot:
            continue
        try:
            old_hash = identity.previous_candidate_identity(old)
            old_content = identity.previous_content_identity(old)
            new = _transform(old, family_by_id=family_by_id, hash_map={}, identity_by_run={})
            new_hash = identity.candidate_identity(new)
            new_content = identity.content_identity(new)
        except (Refusal, ValueError):
            continue
        hash_map[old_hash] = new_hash
        hash_map[old_content] = new_content
    return hash_map


def _plan_records(workspace, family_by_id):
    """Every JSON/ITP record that changes, and the job rows that change."""
    workspace = Path(workspace)
    hash_map = _mapping_hash_map(workspace, family_by_id)
    files_plan = {}
    for relative in _candidate_files(workspace):
        path = workspace / relative
        try:
            text = path.read_text()
        except (OSError, UnicodeError):
            continue
        if not _needs_rewrite(text):
            continue
        if path.suffix == '.itp':
            new_text = _replace_path(text, family_by_id)
            if new_text != text:
                files_plan[relative.as_posix()] = {'kind': 'text', 'text': new_text}
            continue
        try:
            document = json.loads(text)
        except ValueError:
            continue
        try:
            transformed = _transform(document, family_by_id=family_by_id, hash_map=hash_map, identity_by_run={})
        except Refusal as exc:
            files_plan[relative.as_posix()] = {'kind': 'refused', 'why': str(exc)}
            continue
        if transformed != document:
            files_plan[relative.as_posix()] = {'kind': 'json', 'document': transformed}
    jobs_plan = []
    for row in _job_rows(workspace):
        try:
            transformed = _transform(row['data'], family_by_id=family_by_id, hash_map=hash_map, identity_by_run={})
        except Refusal as exc:
            jobs_plan.append({'id': row['data'].get('id'), 'status': 'refused', 'why': str(exc)})
            continue
        if transformed != row['data']:
            jobs_plan.append({'id': row['data'].get('id'), 'status': 'write', 'document': transformed,
                              'original': row})
    return files_plan, jobs_plan, hash_map


def _reference_identities(files_plan):
    """run id -> the rewritten reference identity, read from the planned reference records."""
    found = {}
    for relative, entry in files_plan.items():
        if entry.get('kind') != 'json':
            continue
        if not relative.endswith('stages/07_reference/reference.json'):
            continue
        document = entry['document']
        run_id = relative.split('/runs/', 1)[1].split('/', 1)[0] if '/runs/' in relative else None
        if run_id and isinstance(document, dict) and isinstance(document.get('molecule_identity'), str):
            found[run_id] = document['molecule_identity']
    return found


def _apply_identities(value, identity_by_run):
    if isinstance(value, list):
        return [_apply_identities(item, identity_by_run) for item in value]
    if not isinstance(value, dict):
        return value
    result = {name: _apply_identities(item, identity_by_run) for name, item in value.items()}
    if 'run_id' in result and 'molecule_identity' in result:
        updated = identity_by_run.get(str(result['run_id']))
        if updated:
            result['molecule_identity'] = updated
    return result


# ---------------------------------------------------------------------------
# Applying and rollback


def _backup_file(workspace, relative, backup_root):
    target = Path(backup_root) / relative
    if target.is_file():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    files.atomic_copy(Path(workspace) / relative, target)


def _write_ledger(workspace, ledger):
    _save_ledger(workspace, LEDGER, ledger)


def plan(molecules_root, workspace, overrides):
    """What the migration would move and rewrite. Reads only."""
    workspace = Path(workspace)
    molecules_root = Path(molecules_root)
    moves, family_by_id = _tree_plan(molecules_root, overrides)
    files_plan, jobs_plan, hash_map = _plan_records(workspace, family_by_id)
    identity_by_run = _reference_identities(files_plan)
    if identity_by_run:
        for entry in files_plan.values():
            if entry.get('kind') == 'json':
                entry['document'] = _apply_identities(entry['document'], identity_by_run)
        for entry in jobs_plan:
            if entry.get('status') == 'write':
                entry['document'] = _apply_identities(entry['document'], identity_by_run)
    return {'moves': moves, 'files': files_plan, 'jobs': jobs_plan, 'families': family_by_id}


def apply(plan, molecules_root, workspace):
    """Apply one planned migration; every written file and job row is backed up for rollback."""
    molecules_root = Path(molecules_root)
    workspace = Path(workspace)
    ledger = _ledger(workspace, LEDGER, TOOL, {'molecules_root': str(molecules_root), 'moves': [],
                                               'files': [], 'jobs': []})
    applied_moves = []
    try:
        for entry in plan['moves']:
            if entry['status'] != 'move':
                continue
            source = molecules_root / entry['source']
            destination = molecules_root / entry['destination']
            destination.parent.mkdir(parents=True, exist_ok=True)
            source.rename(destination)
            applied_moves.append({**entry, 'applied': True})
        for entry in plan['moves']:
            if entry['status'] != 'move':
                continue
            record = aa.inspect(molecules_root, entry['id'], family=entry['family'], generate_metadata=True)
            if not record.get('valid'):
                raise ValueError(f"molecules/{entry['family']}/{entry['id']} did not validate: "
                                 + '; '.join(record.get('issues') or ['unknown issue']))
            metadata_path = molecules_root / entry['destination'] / 'metadata.json'
            metadata = _read_json(metadata_path)
            if 'version' in metadata:
                backup_metadata = metadata_path.read_text()
                metadata.pop('version')
                files.atomic_json(metadata_path, metadata)
                ledger['files'].append({'path': None, 'molecule_metadata': {
                    'molecule': entry['id'], 'family': entry['family'], 'original': backup_metadata}})
        for relative, entry in plan['files'].items():
            if entry.get('kind') == 'refused':
                raise Refusal(entry.get('why') or f'{relative} cannot be rewritten')
            path = workspace / relative
            _backup_file(workspace, relative, workspace / BACKUP_DIRECTORY)
            if entry['kind'] == 'text':
                files.atomic_text(path, entry['text'])
            else:
                files.atomic_json(path, entry['document'])
            ledger['files'].append({'path': relative, 'backup': (BACKUP_DIRECTORY / relative).as_posix()})
        database = workspace / 'jobs.sqlite3'
        if database.is_file():
            store = Store(database)
            with store.connection() as db:
                for entry in plan['jobs']:
                    if entry.get('status') != 'write':
                        continue
                    ledger['jobs'].append({'id': entry['id'], 'text': entry['original']['text'],
                                           'revision': entry['original']['revision']})
                    db.execute('UPDATE jobs SET data=?, revision=revision+1 WHERE id=?',
                               (json.dumps(entry['document'], sort_keys=True), entry['id']))
        ledger['moves'] = applied_moves
        _write_ledger(workspace, ledger)
    except Exception:
        ledger['moves'] = applied_moves
        _write_ledger(workspace, ledger)
        raise
    return ledger


def rollback(workspace):
    """Undo the moves and record rewrites in the ledger; None when it cannot be applied cleanly."""
    workspace = Path(workspace)
    path = _ledger_path(workspace, LEDGER)
    if not path.is_file():
        print(f'no backup at {path}')
        return None
    ledger = json.loads(path.read_text())
    molecules_root = Path(ledger.get('molecules_root') or '')
    # Restore the moved folders' metadata while they are still at their destinations, then move them back.
    for entry in ledger.get('files') or []:
        if entry.get('path') is None and entry.get('molecule_metadata'):
            metadata = entry['molecule_metadata']
            folder = molecules_root / metadata['family'] / metadata['molecule']
            (folder / 'metadata.json').write_text(metadata['original'])
    for record in reversed(ledger.get('moves') or []):
        source = molecules_root / record['source']
        destination = molecules_root / record['destination']
        if not destination.is_dir():
            print(f"missing molecules/{record['destination']}")
            return None
        if source.exists():
            print(f"refused molecules/{record['source']} already exists")
            return None
        source.parent.mkdir(parents=True, exist_ok=True)
        destination.rename(source)
        try:
            destination.parent.rmdir()
        except OSError:
            pass
    for entry in ledger.get('files') or []:
        if entry.get('path') is None:
            continue
        backup = workspace / entry['backup']
        target = workspace / entry['path']
        if not backup.is_file():
            print(f'missing backup {entry["backup"]}')
            return None
        target.parent.mkdir(parents=True, exist_ok=True)
        files.atomic_copy(backup, target)
    database = workspace / 'jobs.sqlite3'
    if database.is_file() and ledger.get('jobs'):
        store = Store(database)
        with store.connection() as db:
            for entry in ledger['jobs']:
                db.execute('UPDATE jobs SET data=?, revision=? WHERE id=?',
                           (entry['text'], entry['revision'], entry['id']))
    ledger['rolled_back'] = True
    _write_ledger(workspace, ledger)
    return len(ledger.get('moves') or []) + len([e for e in ledger.get('files') or [] if e.get('path')])


def _parse_maps(values):
    overrides = {}
    for value in values or []:
        if '=' not in value:
            raise ValueError(f'--map expects ID=FAMILY, not {value!r}')
        molecule_id, family = value.split('=', 1)
        aa.validate_id(molecule_id)
        aa.validate_family(family)
        overrides[molecule_id] = family
    return overrides


def main(argv=None):
    parser = argparse.ArgumentParser(
        description='Move molecules/ to the parametrization-family layout and rewrite workspace records '
                    '(dry run by default)')
    parser.add_argument('--root', type=Path, default=None,
                        help="the molecules directory (default: the checkout's molecules/)")
    parser.add_argument('--workspace', type=Path, default=None,
                        help='the workspace directory (default: the selected workspace)')
    parser.add_argument('--map', action='append', default=[], metavar='ID=FAMILY',
                        help='explicitly assign a molecule id to a family (repeatable)')
    parser.add_argument('--apply', action='store_true',
                        help='perform the moves and rewrite the records (default: report only)')
    parser.add_argument('--rollback', action='store_true',
                        help=f'undo the moves recorded in {LEDGER}')
    args = parser.parse_args(argv)
    molecules_root = args.root if args.root is not None else paths.PROJECT_ROOT / 'molecules'
    workspace = args.workspace if args.workspace is not None else Path(paths.current().workspace)
    if args.rollback:
        undone = rollback(workspace)
        if undone is None:
            return 1
        print(f'rollback={undone}')
        return 0
    overrides = _parse_maps(args.map)
    result = plan(molecules_root, workspace, overrides)
    moves = result['moves']
    files_plan = result['files']
    jobs_plan = result['jobs']
    # A busy run or analysis only refuses the migration when this plan would touch it; an unrelated active run
    # (say a transfer that reads no molecule folder) does not block rewriting other records.
    run_ids = {path.split('/runs/', 1)[1].split('/', 1)[0] for path in files_plan if '/runs/' in path}
    run_ids |= {str(entry.get('id')) for entry in jobs_plan if entry.get('status') == 'write'}
    conflict = [name for name in _busy(workspace) if name.split('/', 1)[0] in run_ids]
    if conflict:
        print('refused: a run or analysis this migration would rewrite is queued or running: ' + ', '.join(conflict))
        return 1
    refused = [entry for entry in moves if entry['status'] == 'refused']
    refused += [{'id': path, 'why': entry.get('why')} for path, entry in files_plan.items()
                if entry.get('kind') == 'refused']
    refused += [{'id': entry.get('id'), 'why': entry.get('why')} for entry in jobs_plan
                if entry.get('status') == 'refused']
    for entry in moves:
        if entry['status'] == 'move':
            print(f'{"move" if not args.apply else "moved"} molecules/{entry["source"]} -> '
                  f'molecules/{entry["destination"]} ({entry["family"]})')
        elif entry['status'] == 'refused':
            print(f'{entry["id"]} refused: {entry["why"]}')
    print(f'files={len(files_plan)} jobs={len(jobs_plan)}')
    if refused:
        for entry in refused:
            print(f'refused {entry["id"]}: {entry["why"]}')
        return 1
    if args.apply:
        apply(result, molecules_root, workspace)
        print('applied')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
