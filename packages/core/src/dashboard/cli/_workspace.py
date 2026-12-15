"""Helpers the one-shot migrations share: the selected workspace, its rows, its busy runs and the summary count.

Only CLI drivers import this module; the engine never does.
"""
from __future__ import annotations

import json
from contextlib import contextmanager
from pathlib import Path

from dashboard import files, paths
from dashboard.store import Store

#: A status that means a run or an analysis is working. The database is the record of both.
BUSY = ('queued', 'running', 'cancelling')


@contextmanager
def _selected(root=None, project_root=None):
    """Read and write one workspace's store, named or the live one."""
    base = Path(project_root) if project_root is not None else paths.current().project_root
    workspace = Path(root) if root is not None else Path(paths.current().workspace)
    with paths.use(paths.Paths(project_root=base, workspace=workspace)):
        yield Path(workspace)


def _read(path):
    """The JSON object at `path`, or None when it does not parse as one."""
    record = files.read_json(path)
    return record if isinstance(record, dict) else None


def _job_rows(workspace):
    """Every job row's stored text, data and revision, or none when the workspace has no database."""
    database = Path(workspace) / 'jobs.sqlite3'
    if not database.is_file():
        return []
    store = Store(database)
    with store.connection() as db:
        return [{'text': row[0], 'data': json.loads(row[0]), 'revision': row[1]}
                for row in db.execute('SELECT data, revision FROM jobs ORDER BY rowid')]


def _busy(workspace):
    """Every working run or analysis, by name, in the order the rows list them."""
    busy = []
    for row in _job_rows(workspace):
        job = row['data']
        if job.get('status') in BUSY:
            busy.append(job.get('id'))
        for task in job.get('analyses') or []:
            if isinstance(task, dict) and task.get('status') in BUSY:
                busy.append(f'{job.get("id")}/{task.get("id")}')
    return [name for name in busy if name]


def _ledger_path(workspace, filename):
    """The `.named-migration` ledger file a migration names."""
    return Path(workspace) / '.named-migration' / filename


def _ledger(workspace, filename, tool, defaults):
    """Load a migration's ledger, or a fresh document when it has none yet."""
    path = _ledger_path(workspace, filename)
    if not path.is_file():
        return {'tool': tool, 'version': 1, 'workspace': str(workspace), **defaults}
    return json.loads(path.read_text())


def _save_ledger(workspace, filename, ledger):
    files.atomic_json(_ledger_path(workspace, filename), ledger)


def summary(entries):
    """The count of entries by status, so a dry run prints one line instead of every record."""
    counts = {}
    for entry in entries:
        counts[entry['status']] = counts.get(entry['status'], 0) + 1
    return counts


def summary_line(entries, verb):
    """`<verb>=N unchanged=M`, with `refused=R` when any entry was refused."""
    counts = summary(entries)
    text = f'{verb}={counts.get(verb, 0)} unchanged={counts.get("unchanged", 0)}'
    if counts.get('refused'):
        text += f' refused={counts["refused"]}'
    return text
