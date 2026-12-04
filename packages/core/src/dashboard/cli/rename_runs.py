"""Rename each legacy hex-id run to the slug of its own label, with a reversible ledger.

A run's name is its identity: the directory runs/<name>, the job row primary key and its JSON id, and every
cross-reference a prepared record keeps (run_id, source_run_id, reference_run_id, and an inputs entry whose root is
runs). The ten runs on disk still carry a random hex id; this migration is the one-time act that moves them to the
name a reader can recognise, and retires the old id so a later run can never inherit it.

Dry run by default: it prints one line per rename and writes nothing. --apply renames one run at a time -- the run
directory first, then its row and the records that name it -- and stops on the first failure. Every original file
text and job row is kept in <workspace>/.named-migration/run-rename.json; --rollback restores the names, the row
texts/revisions, the file texts and the retired entries from it. A second --apply reports nothing to do.

The move itself is `dashboard.execution.rename`: this module is the batch driver -- it decides which runs should be
renamed and keeps the CLI's rollback. What a rename rewrites, and the refusal rules, are stated there.

A name is run_names.slug(label), suffixed by run_names.unique when it collides casefolded with any other live job id
or another new name. A run whose id is already that slug (or its -N suffix) is left alone. The migration refuses to
run while any job or analysis is queued, running or cancelling.
"""
from __future__ import annotations

import argparse
import os
import re
from pathlib import Path

from dashboard import files, paths, run_names
from dashboard.execution import rename as _rename
from dashboard.execution.rename import (
    LEDGER,
    RUNS,
    _apply_one,
    _atomic_text,
    _busy,
    _database,
    _ledger_path,
    _load_ledger,
    _read_retired,
    _read_rows,
    _save_ledger,
    _target_path,
    _workspace,
    verify,
)
from dashboard.store import Store

#: Read by this migration's own tests, which ask what a previous apply left behind.
leftovers = _rename.leftovers


def _unique_name(base, number):
    """The nth candidate run_names.unique would try, so an id it already gave a run is recognised."""
    tail = '' if number == 1 else f'-{number}'
    stem = base[:run_names.MAX - len(tail)].rstrip('-_') or 'run'
    return f'{stem}{tail}'


def _named(name, base):
    """Whether a run already carries its label's slug, including the -N suffix run_names.unique adds."""
    if name == base:
        return True
    match = re.fullmatch(r'.*-([0-9]+)', name)
    return bool(match and int(match.group(1)) >= 2 and _unique_name(base, int(match.group(1))) == name)


def plan(root=None):
    """The renames this migration would make, in created order, and why it will not run.

    Reads only: the store is opened read-only and no path is created. A run already carrying its slug (or the suffix
    run_names.unique gave it) is not a rename; a missing or symbolic-link run directory and an existing target are
    refused before anything is written.
    """
    workspace = _workspace(root)
    rows = _read_rows(_database(workspace), immutable=True)
    ids = [row['id'] for row in rows]
    retired = {name.casefold() for name in _read_retired(_database(workspace), immutable=True)}
    assigned = {}
    entries = []
    for row in rows:
        job, old = row['data'], row['id']
        base = run_names.slug(job.get('label'))
        try:
            run_names.validate(old, what='Run name')
        except ValueError as exc:
            entries.append({'old': old, 'new': None, 'status': 'refused', 'why': str(exc)})
            continue
        if _named(old, base):
            continue
        others = {other.casefold() for other in ids if other != old}
        others |= {name.casefold() for name in assigned.values()}
        others |= retired
        try:
            new = run_names.unique(base, lambda candidate: candidate.casefold() in others)
            run_names.validate(new)
        except ValueError as exc:
            entries.append({'old': old, 'new': None, 'status': 'refused', 'why': str(exc)})
            continue
        source, target = workspace / RUNS / old, workspace / RUNS / new
        entry = {'old': old, 'new': new, 'status': 'rename', 'analyses': len(job.get('analyses') or []),
                 'run_type': job.get('run_type')}
        if source.is_symlink():
            entry.update(status='refused', why='the run directory is a symbolic link')
        elif not source.is_dir():
            entry.update(status='refused', why='the run directory is missing')
        elif target.exists() or target.is_symlink():
            entry.update(status='refused', why=f'runs/{new} already exists')
        else:
            assigned[old] = new
        entries.append(entry)
    return {'workspace': str(workspace), 'busy': _busy(rows), 'runs': entries}


def apply(result, root=None):
    """Rename every planned run, keeping each original in the ledger first; stop on the first failure."""
    workspace = Path(result.get('workspace') or _workspace(root))
    if result.get('busy'):
        raise RuntimeError('a run or analysis is working: ' + ', '.join(result['busy']))
    refused = [entry for entry in result['runs'] if entry['status'] == 'refused']
    if refused:
        raise RuntimeError('refusing to rename while a target is in the way: ' +
                           '; '.join(f'{entry["old"]} -> {entry["new"]}: {entry["why"]}' for entry in refused))
    renames = [entry for entry in result['runs'] if entry['status'] == 'rename']
    if not renames:
        return {'applied': [], 'verification': []}
    working = _busy(_read_rows(_database(workspace)))
    if working:
        raise RuntimeError('a run or analysis is working: ' + ', '.join(working))
    ledger = _load_ledger(workspace)
    if not ledger['rows']:
        ledger['rows'] = [{'id': row['id'], 'text': row['text'], 'revision': row['revision']}
                          for row in _read_rows(_database(workspace))]
        _save_ledger(workspace, ledger)
    for entry in renames:
        _apply_one(workspace, entry, ledger)
    olds = [entry['old'] for entry in ledger['runs']]
    return {'applied': renames, 'verification': verify(workspace, renames, olds)}


def rollback(root=None):
    """Restore the directories, row texts/revisions, file texts and retired entries the ledger recorded."""
    workspace = _workspace(root)
    working = _busy(_read_rows(_database(workspace)))
    if working:
        raise RuntimeError('a run or analysis is working: ' + ', '.join(working))
    ledger = _load_ledger(workspace)
    if not ledger['runs']:
        raise RuntimeError(f'no renames recorded at {_ledger_path(workspace)}')
    restored = {'runs': 0, 'files': 0, 'rows': 0, 'retired': 0}
    for entry in reversed(ledger['runs']):
        source, target = workspace / RUNS / entry['old'], workspace / RUNS / entry['new']
        if target.exists() or target.is_symlink():
            if source.exists() or source.is_symlink():
                raise RuntimeError(f'both runs/{entry["old"]} and runs/{entry["new"]} exist; refusing to guess')
            os.replace(target, source)
            restored['runs'] += 1
        elif not (source.is_dir() and not source.is_symlink()):
            raise RuntimeError(f'neither runs/{entry["old"]} nor runs/{entry["new"]} exists')
    for entry in reversed(ledger['runs']):
        for snapshot in entry['files']:
            _atomic_text(_target_path(workspace, snapshot, {}), snapshot['text'])
            restored['files'] += 1
    store = Store(_database(workspace))
    with store.connection() as database:
        for snapshot in ledger['rows']:
            row = database.execute('SELECT id FROM jobs WHERE id=?', (snapshot['id'],)).fetchone()
            if row is None:
                renamed = next((entry for entry in ledger['runs'] if entry['old'] == snapshot['id']), None)
                if renamed is not None:
                    row = database.execute('SELECT id FROM jobs WHERE id=?', (renamed['new'],)).fetchone()
            if row is None:
                raise RuntimeError(f'the job row {snapshot["id"]} is gone; refusing to write a half restore')
            database.execute('UPDATE jobs SET id=?, data=?, revision=? WHERE id=?',
                             (snapshot['id'], snapshot['text'], snapshot['revision'], row[0]))
            restored['rows'] += 1
        for entry in ledger['runs']:
            database.execute('DELETE FROM retired_runs WHERE name=?', (entry['old'],))
            restored['retired'] += 1
    ledger['rolled_back_at'] = files.now_iso()
    _save_ledger(workspace, ledger)
    return restored


def _line(entry, applied=False):
    verb = 'renamed' if applied else 'rename'
    return f'{verb} {entry["old"]} -> {entry["new"]}'


def main(argv=None):
    parser = argparse.ArgumentParser(
        description='Rename legacy hex-id runs to their labels slug, with a reversible ledger (dry run by default)')
    parser.add_argument('--workspace', type=Path, default=None,
                        help='a workspace (the directory holding runs/ and jobs.sqlite3; default: the live one)')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--apply', action='store_true', help='rename the runs and rewrite their records')
    mode.add_argument('--rollback', action='store_true',
                      help=f'restore the names and texts recorded in {LEDGER.as_posix()}')
    args = parser.parse_args(argv)
    workspace = args.workspace if args.workspace is not None else Path(paths.current().workspace)
    if args.rollback:
        try:
            restored = rollback(workspace)
        except (OSError, ValueError, RuntimeError) as exc:
            print(f'refused: {exc}')
            return 1
        print(' '.join(f'{key}={value}' for key, value in restored.items()))
        return 0
    try:
        result = plan(workspace)
    except (OSError, ValueError) as exc:
        print(f'refused: {exc}')
        return 1
    if result['busy']:
        print('refused: a run or analysis is working: ' + ', '.join(result['busy']))
        return 1
    refused = [entry for entry in result['runs'] if entry['status'] == 'refused']
    if refused:
        for entry in refused:
            print(f'refused {entry["old"]} -> {entry["new"]}: {entry["why"]}')
        return 1
    if args.apply:
        try:
            outcome = apply(result, workspace)
        except (OSError, ValueError, RuntimeError, KeyError) as exc:
            print(f'refused: {exc}')
            return 1
        if not outcome['applied']:
            print('nothing to do')
            return 0
        for entry in outcome['applied']:
            print(_line(entry, applied=True))
        for failure in outcome['verification']:
            print(f'verify {failure}')
        return 1 if outcome['verification'] else 0
    for entry in result['runs']:
        if entry['status'] == 'rename':
            print(_line(entry))
    if not any(entry['status'] == 'rename' for entry in result['runs']):
        print('nothing to do')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
