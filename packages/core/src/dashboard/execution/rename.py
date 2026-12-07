"""Rename one run: its directory, its row and every record that names it.

A run's name is its identity: the directory `runs/<name>`, the job row primary key and its JSON id, and every
cross-reference a prepared record keeps (`run_id`, `source_run_id`, `reference_run_id`, and an inputs entry whose
root is `runs`). This module is the one implementation of the move; `cli/rename_runs.py` is its batch driver and
`Coordinator.rename_job` is the web's.

What a rename rewrites:

* `runs/<old>` to `runs/<new>`, refusing an existing or symbolic-link target;
* the job row primary key, its JSON id and its cross-references, every other job row's cross-references to the
  old id (all stored rows, not only the renamed one), and the renamed row's own path strings (console log, command);
* every run's `manifest.json`, `inputs/inputs.json` and `provenance.json` cross-references, the renamed run's
  manifest id, each inputs path under root `runs` that begins with `<old>/`, and every string value in the renamed
  run's own manifest/inputs/provenance and analyses records that names `runs/<old>`;
* every `analyses/<kind>/<seq>/{request,manifest,result,progress}.json` and every
  `stages/07_reference/reference.json`, by exact text replacement;
* every parameterization record's and job's run cross-references;
* a pre-2.0 console log at `<workspace>/<old>.log`, which moves to `<new>.log`; a `layout_version: 2` run keeps its
  log inside `runs/<name>/logs/`;
* the run is retired (`retired_runs`) once its files and row are written.

Every original file text and job row is kept in `<workspace>/.named-migration/run-rename.json`, which is the
migration's own ledger: a web rename adds a record with `origin: 'web'`, and the ledger is what makes a crash
recoverable. `check` refuses before anything is written; `rename_one` is the one rename the web route calls.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import tempfile
from pathlib import Path

from dashboard import files, paths, run_names
from dashboard.analysis.runs import references
from dashboard.execution import run_inputs
from dashboard.store import Store

TOOL = 'dashboard.cli.rename_runs'
VERSION = 1
LEDGER = Path('.named-migration') / 'run-rename.json'
RUNS = 'runs'
MANIFEST = 'manifest.json'
INPUTS = 'inputs/inputs.json'
PROVENANCE = 'provenance.json'
REFERENCE = 'stages/07_reference/reference.json'
ANALYSIS_FILES = ('request.json', 'manifest.json', 'result.json', 'progress.json')
PARAMETERIZATION_DIRECTORIES = ('parameterizations/records', 'parameterizations/jobs')
KEYS = ('run_id', 'source_run_id', 'reference_run_id')
BUSY = ('queued', 'running', 'cancelling')
LAYOUT_VERSION = 2


class RenameRefused(ValueError):
    """The requested name is invalid or is the run's own current name (HTTP 400)."""


class RenameBlocked(RuntimeError):
    """The workspace will not allow this rename now: a taken or retired name, a busy run, or a path in the way."""


def _workspace(root=None):
    return Path(root) if root is not None else Path(paths.current().workspace)


def _database(workspace):
    return Path(workspace) / 'jobs.sqlite3'


def _ledger_path(workspace):
    return Path(workspace) / LEDGER


def _read_rows(database, *, immutable=False):
    """Every job row as stored (id, text, data, revision), oldest first, without opening the store for writing.

    A dry run reads with SQLite's immutable flag: a WAL database answered by an ordinary read-only connection creates
    the -shm/-wal side files, which is exactly the write a dry run must not make. Apply and rollback read the live
    journal after their own busy check.
    """
    database = Path(database)
    if not database.is_file():
        return []
    query = '?mode=ro&immutable=1' if immutable else '?mode=ro'
    try:
        connection = sqlite3.connect(f'{database.resolve().as_uri()}{query}', uri=True)
        try:
            return [{'id': row[0], 'text': row[1], 'data': json.loads(row[1]), 'revision': row[2]}
                    for row in connection.execute(
                        "SELECT id, data, revision FROM jobs ORDER BY json_extract(data,'$.created'), rowid")]
        finally:
            connection.close()
    except (sqlite3.Error, ValueError) as exc:
        raise ValueError(f'{database} cannot be read: {exc}') from exc


def _read_retired(database, *, immutable=False):
    database = Path(database)
    if not database.is_file():
        return []
    query = '?mode=ro&immutable=1' if immutable else '?mode=ro'
    try:
        connection = sqlite3.connect(f'{database.resolve().as_uri()}{query}', uri=True)
        try:
            return [row[0] for row in connection.execute('SELECT name FROM retired_runs')]
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise ValueError(f'{database} has no readable retired names: {exc}') from exc


def _busy(rows):
    """Every working run or analysis this store records; the migration refuses to touch a live workspace."""
    working = []
    for row in rows:
        job = row['data']
        if job.get('status') in BUSY:
            working.append(str(job.get('id')))
        for task in job.get('analyses') or []:
            if isinstance(task, dict) and task.get('status') in BUSY:
                working.append(f'{job.get("id")}/{task.get("id")}')
    return working


def _rewrite_references(node, old, new):
    """Replace every run cross-reference in this document; return how many values changed.

    The keys are the one spelling a run reference has, and an inputs entry under root runs names the run in its path.
    Everything else -- a stage command, a log path, a parameterization work directory -- is history and is left alone.
    """
    changed = 0
    if isinstance(node, dict):
        if node.get('root') == 'runs' and isinstance(node.get('path'), str) and node['path'].startswith(old + '/'):
            node['path'] = new + node['path'][len(old):]
            changed += 1
        for key, value in node.items():
            if key in KEYS and isinstance(value, str) and old in value:
                node[key] = value.replace(old, new)
                changed += 1
            elif isinstance(value, (dict, list)):
                changed += _rewrite_references(value, old, new)
    elif isinstance(node, list):
        for item in node:
            changed += _rewrite_references(item, old, new)
    return changed


def _reference_leaks(node, old, path=''):
    """The dotted paths where this document still holds the old run reference."""
    found = []
    if isinstance(node, dict):
        if node.get('root') == 'runs' and isinstance(node.get('path'), str) and node['path'].startswith(old + '/'):
            found.append(f'{path}.path')
        for key, value in node.items():
            if key in KEYS and isinstance(value, str) and old in value:
                found.append(f'{path}.{key}')
            elif isinstance(value, (dict, list)):
                found.extend(_reference_leaks(value, old, f'{path}.{key}'))
    elif isinstance(node, list):
        for index, item in enumerate(node):
            found.extend(_reference_leaks(item, old, f'{path}[{index}]'))
    return found


def _rewrite_own_strings(node, old, new):
    """Replace every string value naming this run's own old directory; a longer run name is not a match.

    A renamed run's manifest keeps absolute stage log/cwd/command paths, its analyses commands, resume_history and
    environment values; they name the run by its directory, so they follow the rename. Only the renamed run's own
    records are passed here, and another run's strings are never rewritten by it.
    """
    pattern = re.compile(rf'runs/{re.escape(old)}(?![A-Za-z0-9_.-])')
    replacement = f'runs/{new}'
    changed = 0
    if isinstance(node, dict):
        for key, value in node.items():
            if isinstance(value, str):
                rewritten, count = pattern.subn(replacement, value)
                if count:
                    node[key] = rewritten
                    changed += count
            elif isinstance(value, (dict, list)):
                changed += _rewrite_own_strings(value, old, new)
    elif isinstance(node, list):
        for index, value in enumerate(node):
            if isinstance(value, str):
                rewritten, count = pattern.subn(replacement, value)
                if count:
                    node[index] = rewritten
                    changed += count
            elif isinstance(value, (dict, list)):
                changed += _rewrite_own_strings(value, old, new)
    return changed


def _text_rewritten(text, *, kind, manifest, old, new, own=False):
    """The rewritten bytes of one record, or the same text when it holds nothing to change."""
    if kind == 'text':
        return text.replace(old, new)
    document = json.loads(text)
    changed = _rewrite_references(document, old, new)
    if own:
        changed += _rewrite_own_strings(document, old, new)
    if manifest and document.get('id') == old:
        document['id'] = new
        # The run's own manifest carries the title the Runs list draws; it moves with the identity.
        document['label'] = new
        changed += 2
    if not changed:
        return text
    return json.dumps(document, indent=2)


def _atomic_text(path, text):
    """Replace a file with exactly these bytes, through a temporary file in its own directory."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix='.' + path.name, suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'w') as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def _snapshot(owner, relative, kind, manifest, text):
    return {'owner': owner, 'path': Path(relative).as_posix(), 'kind': kind, 'manifest': manifest, 'text': text}


def _collect_files(workspace, old, new):
    """Every record this rename would change, with its original text."""
    workspace = Path(workspace)
    found = []

    def add(owner, base, relative, kind, manifest=False):
        path = Path(base) / relative
        if path.is_symlink() or not path.is_file():
            return
        try:
            text = path.read_text()
        except OSError:
            return
        if old not in text:
            return
        if _text_rewritten(text, kind=kind, manifest=manifest, old=old, new=new, own=owner == old) == text:
            return
        found.append(_snapshot(owner, relative, kind, manifest, text))

    runs = workspace / RUNS
    if runs.is_dir():
        for run_dir in sorted(runs.iterdir()):
            if run_dir.is_symlink() or not run_dir.is_dir():
                continue
            owner = run_dir.name
            add(owner, run_dir, MANIFEST, 'reference', True)
            add(owner, run_dir, PROVENANCE, 'reference')
            add(owner, run_dir, INPUTS, 'reference')
            add(owner, run_dir, REFERENCE, 'text')
            analyses = run_dir / 'analyses'
            if analyses.is_dir() and not analyses.is_symlink():
                for path in sorted(analyses.rglob('*')):
                    if path.name not in ANALYSIS_FILES or path.is_symlink() or not path.is_file():
                        continue
                    relative = path.relative_to(run_dir)
                    if 'output' in relative.parts:
                        continue
                    add(owner, run_dir, relative, 'text')
    for name in PARAMETERIZATION_DIRECTORIES:
        directory = workspace / name
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob('*.json')):
            if path.is_symlink() or not path.is_file():
                continue
            add(None, workspace, path.relative_to(workspace), 'reference')
    return found


def _target_path(workspace, snapshot, current):
    """Where one ledger file lives now: the owning run's current name, or its own workspace path."""
    if snapshot['owner'] is None:
        return Path(workspace) / snapshot['path']
    owner = current.get(snapshot['owner'], snapshot['owner'])
    return Path(workspace) / RUNS / owner / snapshot['path']


def _load_ledger(workspace):
    path = _ledger_path(workspace)
    if not path.is_file():
        return {'tool': TOOL, 'version': VERSION, 'workspace': str(Path(workspace)),
                'created_at': files.now_iso(), 'runs': [], 'rows': []}
    document = json.loads(path.read_text())
    if not isinstance(document, dict) or document.get('tool') != TOOL:
        raise ValueError(f'{path} is not a {TOOL} ledger')
    document.setdefault('runs', [])
    document.setdefault('rows', [])
    return document


def _save_ledger(workspace, document):
    files.atomic_json(_ledger_path(workspace), document)


def _rewrite_rows(workspace, old, new):
    """Rename the row and rewrite every row's cross-references, each changed row bumping its revision.

    The renamed row also has its own path strings (console log, command) rewritten; another row's history is left
    alone and only the cross-reference keys are updated.
    """
    store = Store(_database(workspace))

    def own(job):
        _rewrite_references(job, old, new)
        _rewrite_own_strings(job, old, new)
        # The run's title follows its name: the reader renamed the run, and a card still titled with the old
        # description would be a second identity for one run.
        job['label'] = new
        # A renamed run has no queued rename: this move satisfies the marker, or a direct request supersedes it.
        job.pop('pending_rename', None)

    store.rename(old, new, own)
    with store.connection() as database:
        for jid, text in database.execute('SELECT id, data FROM jobs ORDER BY rowid').fetchall():
            if jid == new:
                continue
            job = json.loads(text)
            if _rewrite_references(job, old, new):
                database.execute('UPDATE jobs SET data=?, revision=revision+1 WHERE id=?', (json.dumps(job), jid))


def _move_legacy_log(workspace, old, new):
    """Move a pre-2.0 console log (`<workspace>/<name>.log`) with its run; current runs keep it in the run tree."""
    workspace = Path(workspace)
    job = Store(_database(workspace)).get(old)
    if not isinstance(job, dict) or job.get('layout_version') == LAYOUT_VERSION:
        return
    source, target = workspace / f'{old}.log', workspace / f'{new}.log'
    if source.is_symlink() or not source.is_file():
        return
    if target.exists() or target.is_symlink():
        raise RenameBlocked(f'refusing to rename {old}: {target.name} already exists')
    os.replace(source, target)


def _apply_one(workspace, entry, ledger):
    """Rename one run: keep the originals in the ledger, move the directory, then rewrite rows and files."""
    workspace = Path(workspace)
    old, new = entry['old'], entry['new']
    source, target = workspace / RUNS / old, workspace / RUNS / new
    record = next((item for item in ledger['runs'] if item['old'] == old), None)
    if record is None:
        record = {'old': old, 'new': new, 'files': _collect_files(workspace, old, new)}
        if entry.get('origin') is not None:
            record['origin'] = entry['origin']
        ledger['runs'].append(record)
    elif record.get('new') != new:
        raise RuntimeError(f'the ledger names {old} as {record.get("new")!r}, not {new!r}')
    # A case-only rename on a case-insensitive filesystem reaches the same directory by its new spelling.
    same_directory = (source.is_dir() and not source.is_symlink() and target.is_dir()
                      and not target.is_symlink() and source.samefile(target))
    if (target.exists() or target.is_symlink()) and not same_directory:
        raise RuntimeError(f'refusing to rename {old}: runs/{new} already exists')
    moving = source.is_dir() and not source.is_symlink()
    case_only = old.casefold() == new.casefold()
    if moving:
        inode = source.stat().st_ino
        _save_ledger(workspace, ledger)
        os.replace(source, target)
        if (not target.is_dir() or target.is_symlink() or target.stat().st_ino != inode
                or (source.exists() and not case_only)):
            raise RuntimeError(f'renaming {old} did not leave the same directory at runs/{new}')
    elif not (target.is_dir() and not target.is_symlink()):
        raise RuntimeError(f'refusing to rename {old}: no directory at runs/{old} or runs/{new}')
    else:
        _save_ledger(workspace, ledger)
    _move_legacy_log(workspace, old, new)
    _rewrite_rows(workspace, old, new)
    current = {item['old']: item['new'] for item in ledger['runs']}
    for snapshot in record['files']:
        text = _text_rewritten(snapshot['text'], kind=snapshot['kind'], manifest=snapshot['manifest'],
                               old=old, new=new, own=snapshot['owner'] == old)
        if text != snapshot['text']:
            _atomic_text(_target_path(workspace, snapshot, current), text)
    Store(_database(workspace)).retire(old)
    _save_ledger(workspace, ledger)


def _analyses_paths(workspace):
    """Every analysis record path under the workspace, run by run, skipping an output tree."""
    runs = Path(workspace) / RUNS
    if not runs.is_dir():
        return
    for run_dir in sorted(runs.iterdir()):
        if run_dir.is_symlink() or not run_dir.is_dir():
            continue
        analyses = run_dir / 'analyses'
        if not analyses.is_dir() or analyses.is_symlink():
            continue
        for path in sorted(analyses.rglob('*')):
            if path.name not in ANALYSIS_FILES or path.is_symlink() or not path.is_file():
                continue
            if 'output' in path.relative_to(run_dir).parts:
                continue
            yield path


def leftovers(workspace, names):
    """The records still naming one of these ids as a run cross-reference, after apply.

    The rewrite surface is the one this module owns: job rows, run manifests, inputs records, provenance, the
    analysis records and reference publications, and parameterization records and jobs. A stage command, a log path or
    a parameterization work directory is execution history, not a run reference, and is not reported here.
    """
    workspace = Path(workspace)
    messages = []
    for row in _read_rows(_database(workspace)):
        for old in names:
            for where in _reference_leaks(row['data'], old):
                messages.append(f'{row["id"]}: {where} still names {old}')
    runs = workspace / RUNS
    if runs.is_dir():
        for run_dir in sorted(runs.iterdir()):
            if run_dir.is_symlink() or not run_dir.is_dir():
                continue
            owner = run_dir.name
            for relative, manifest in ((MANIFEST, True), (PROVENANCE, False), (INPUTS, False)):
                path = run_dir / relative
                if path.is_symlink() or not path.is_file():
                    continue
                document = json.loads(path.read_text())
                if manifest and document.get('id') in names:
                    messages.append(f'runs/{owner}/{relative}: id is still {document["id"]}')
                for old in names:
                    for where in _reference_leaks(document, old):
                        messages.append(f'runs/{owner}/{relative}: {where} still names {old}')
            reference = run_dir / REFERENCE
            if reference.is_file() and not reference.is_symlink():
                text = reference.read_text()
                for old in names:
                    if old in text:
                        messages.append(f'runs/{owner}/{REFERENCE} still names {old}')
    for path in _analyses_paths(workspace):
        text = path.read_text()
        for old in names:
            if old in text:
                messages.append(f'{path.relative_to(workspace).as_posix()} still names {old}')
    for name in PARAMETERIZATION_DIRECTORIES:
        directory = workspace / name
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob('*.json')):
            if path.is_symlink() or not path.is_file():
                continue
            document = json.loads(path.read_text())
            for old in names:
                for where in _reference_leaks(document, old):
                    messages.append(f'{path.relative_to(workspace).as_posix()}: {where} still names {old}')
    return messages


def verify(workspace, entries, olds):
    """Open each renamed run through the project's readers; a failure is reported, not raised."""
    workspace = Path(workspace)
    failures = []
    store = Store(_database(workspace))
    run_root = workspace / RUNS
    with paths.use(paths.Paths(workspace=workspace)):
        for entry in entries:
            new = entry['new']
            job = store.get(new)
            if job is None or job.get('id') != new:
                failures.append(f'{new}: the job row does not carry the new id')
                continue
            if len(job.get('analyses') or []) != entry.get('analyses', len(job.get('analyses') or [])):
                failures.append(f'{new}: the analyses count changed')
            run_dir = run_root / new
            try:
                manifest = json.loads((run_dir / MANIFEST).read_text())
                if not isinstance(manifest, dict):
                    raise ValueError('the manifest is not an object')
                run_inputs.verify_manifest(run_dir, manifest)
            except (OSError, ValueError, KeyError) as exc:
                failures.append(f'{new}: inputs do not verify: {exc}')
            if job.get('run_type') == 'aa_only':
                try:
                    references.resolve(run_root, new)
                except (OSError, ValueError, KeyError) as exc:
                    failures.append(f'{new}: the AA reference does not resolve: {exc}')
    failures.extend(leftovers(workspace, olds))
    return failures


def busy(workspace):
    """Every working run or analysis the store records: the rename's quiet-workspace rule."""
    store = Store(_database(workspace))
    return _busy([{'id': job.get('id'), 'data': job} for job in store.all()])


def precheck(workspace, old, new):
    """Refuse this rename for every reason except a busy workspace, or return the one-entry plan.

    A name or target refusal is `RenameRefused` (the caller answered 400); a name taken or retired, a missing job
    row, a missing or symbolic-link run directory and an occupied target are `RenameBlocked` (409).

    The rows are read through the store, not with the migration's immutable dry-run connection: this runs in the
    live dashboard, where a recent write may still be in the WAL, and a stale read could miss a live name. The
    legacy console log's target is judged here too, before the directory moves, so an occupied `<new>.log` cannot
    abort a half-done rename. `check` adds the busy rule; the queued rename in the coordinator uses this precheck
    while busy and lets `rename_one` run the whole check when it drains.
    """
    workspace = Path(workspace)
    try:
        run_names.validate(new, what='Run name')
    except ValueError as exc:
        raise RenameRefused(str(exc)) from None
    if new == old:
        raise RenameRefused('The new name is the same as the current name')
    store = Store(_database(workspace))
    jobs = store.all()
    taken = {job['id'].casefold() for job in jobs} | {name.casefold() for name in store.retired_names()}
    taken.discard(old.casefold())
    if new.casefold() in taken:
        raise RenameBlocked(f'A run named {new!r} already exists or its name is retired')
    job = next((row for row in jobs if row.get('id') == old), None)
    if job is None:
        raise RenameBlocked('The run has no job row')
    if job.get('layout_version') != LAYOUT_VERSION:
        source_log, target_log = workspace / f'{old}.log', workspace / f'{new}.log'
        if source_log.is_file() and not source_log.is_symlink() and (target_log.exists() or target_log.is_symlink()):
            raise RenameBlocked(f'{target_log.name} already exists')
    source, target = workspace / RUNS / old, workspace / RUNS / new
    if source.is_symlink():
        raise RenameBlocked('The run directory is a symbolic link')
    if not source.is_dir():
        raise RenameBlocked('The run directory is missing')
    same_directory = (target.is_dir() and not target.is_symlink() and source.samefile(target))
    if (target.exists() or target.is_symlink()) and not same_directory:
        raise RenameBlocked(f'runs/{new} already exists')
    return {'old': old, 'new': new, 'status': 'rename'}


def check(workspace, old, new):
    """Refuse this rename before any write, or return the one-entry plan (the precheck plus the busy rule)."""
    entry = precheck(workspace, old, new)
    working = busy(workspace)
    if working:
        raise RenameBlocked('A run or analysis is working: ' + ', '.join(working))
    return entry


def rename_one(workspace, old, new):
    """Rename one run, recording `origin: 'web'`, and verify this rename only.

    The originals are snapshotted into the migration ledger first, so a crash between the move and the row update is
    recoverable by the same ledger `cli/rename_runs.py` keeps. Returns the new row and the verification failures (a
    non-empty list is a warning, not a failed rename).
    """
    workspace = Path(workspace)
    entry = check(workspace, old, new)
    entry['origin'] = 'web'
    ledger = _load_ledger(workspace)
    if not ledger['rows']:
        ledger['rows'] = [{'id': row['id'], 'text': row['text'], 'revision': row['revision']}
                          for row in _read_rows(_database(workspace))]
        _save_ledger(workspace, ledger)
    _apply_one(workspace, entry, ledger)
    return {'job': Store(_database(workspace)).get(new), 'verification': verify(workspace, [entry], [old])}
