"""Transactional SQLite job records."""
import json
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

#: Database files already switched to WAL, and the lock that serializes the switch. A Store is built per
#: `coordinator.database()` call, so this cannot be instance state.
_WAL = set()
_WAL_LOCK = threading.Lock()

#: Database files whose schema this process has already seen created, and the lock that serializes creation. Same
#: reason as `_WAL`: a Store is built per `coordinator.database()` call, so this cannot be instance state.
_SCHEMA = set()
_SCHEMA_LOCK = threading.Lock()

JOB_TABLE = 'CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, data TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1)'
ARTIFACT_TABLE = 'CREATE TABLE IF NOT EXISTS artifacts (id TEXT PRIMARY KEY, data TEXT, updated REAL)'
#: A deleted run's name is retired, never offered again: copied manifests, consumer records and parameterization
#: revisions still name the run, so a new run taking the name would silently inherit those links (run_names.unique).
RETIRED_TABLE = 'CREATE TABLE IF NOT EXISTS retired_runs (name TEXT PRIMARY KEY, retired_at TEXT NOT NULL)'


def _enable_wal(db, path):
    """Switch a database file to WAL once, not once per connection.

    Changing journal mode needs exclusive access to the database. Doing it on every connection -- which is what this
    store used to do -- races the concurrent connections a threaded server opens, and the request that loses raises
    `sqlite3.OperationalError: database is locked` before it has read anything. The mode persists in the file, so the
    first connection that can set it is enough.
    """
    key = str(Path(path).resolve())
    if key in _WAL:
        return
    with _WAL_LOCK:
        if key in _WAL:
            return
        db.execute('PRAGMA journal_mode=WAL')
        _WAL.add(key)


def _create_schema(db, path):
    """Create the tables once per database file, committed before the caller's write transaction.

    A read-only connection no longer runs DDL (see `Store.read`); the write path is therefore the only creator of
    the schema. Committing the DDL before `BEGIN IMMEDIATE` publishes the tables to readers immediately -- including a
    concurrent read that reaches the cache between these two statements -- and leaves no user data committed. It is
    idempotent, so a file whose schema already exists costs one cached lookup.
    """
    key = str(Path(path).resolve())
    if key in _SCHEMA:
        return
    with _SCHEMA_LOCK:
        if key in _SCHEMA:
            return
        db.execute(JOB_TABLE)
        db.execute(ARTIFACT_TABLE)
        db.execute(RETIRED_TABLE)
        db.commit()
        _SCHEMA.add(key)


def _schema_present(db):
    """Whether this connection can see the whole schema; a partial one still falls back to the write path."""
    return db.execute("SELECT count(*) FROM sqlite_master WHERE type='table' "
                      "AND name IN ('jobs','artifacts','retired_runs')").fetchone()[0] == 3


class Store:
    def __init__(self, database):
        self.path = Path(database)

    @contextmanager
    def connection(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=30)
        try:
            _enable_wal(db, self.path)
            _create_schema(db, self.path)
            db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @contextmanager
    def read(self):
        """A deferred read of an existing database: no mkdir, no DDL and no write lock.

        The write path creates the file and the schema. A read of a database this process has not seen is allowed to
        fall back to that write path once (it creates the directory tree and tables, then serves the read); after
        that the schema is cached per resolved path, so every later read is a plain deferred connection. Reads never
        create or migrate anything themselves, so a missing or unreadable database still surfaces the write path's own
        error rather than a `no such table` from a half-open file.
        """
        db = self._open_read()
        if db is None:
            with self.connection() as writable:
                yield writable
            return
        try:
            db.execute('BEGIN')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def _open_read(self):
        """A deferred connection to an existing schema, or None when the write path must open the database."""
        try:
            db = sqlite3.connect(self.path, timeout=30)
        except sqlite3.OperationalError:
            return None
        try:
            _enable_wal(db, self.path)
            key = str(self.path.resolve())
            if key in _SCHEMA or _schema_present(db):
                with _SCHEMA_LOCK:
                    _SCHEMA.add(key)
                return db
        except sqlite3.OperationalError:
            pass
        db.close()
        return None

    def all(self):
        with self.read() as db:
            return [json.loads(row[0]) for row in db.execute("SELECT data FROM jobs ORDER BY json_extract(data,'$.created') DESC, rowid DESC")]

    def get(self, jid):
        with self.read() as db:
            row = db.execute('SELECT data FROM jobs WHERE id=?', (jid,)).fetchone()
            return json.loads(row[0]) if row else None

    def replace(self, rows):
        """Replace all records for isolated setup and controlled resets.

        A full reset also forgets the retired names: it is the one operation that claims the workspace holds exactly these
        rows, and a test or a reset that reuses a fixture's name would otherwise be refused for a run that no longer exists.
        """
        with self.connection() as db:
            db.execute('DELETE FROM jobs')
            db.execute('DELETE FROM retired_runs')
            db.executemany('INSERT INTO jobs(id,data) VALUES (?,?)', [(r['id'], json.dumps(r)) for r in rows])

    def rename(self, old, new, rewrite=None):
        """Move one job row to a new primary key, keeping the rest of its text and bumping its revision.

        The row JSON is round-tripped through this store's own serializer, so only rewrite and the id change. A
        cross-reference rewrite (another run's id in this row) is the caller's, passed as rewrite.
        """
        with self.connection() as db:
            row = db.execute('SELECT data FROM jobs WHERE id=?', (old,)).fetchone()
            if row is None:
                raise KeyError(old)
            if db.execute('SELECT 1 FROM jobs WHERE id=?', (new,)).fetchone():
                raise ValueError(f'A run named {new!r} already exists')
            job = json.loads(row[0])
            if rewrite is not None:
                rewrite(job)
            job['id'] = new
            db.execute('UPDATE jobs SET id=?, data=?, revision=revision+1 WHERE id=?',
                       (new, json.dumps(job), old))
            return job

    def retire(self, name):
        """Retire a name: name_taken refuses it, so a new run is never handed a retired run name."""
        from datetime import datetime, timezone
        with self.connection() as db:
            db.execute('INSERT OR IGNORE INTO retired_runs(name, retired_at) VALUES (?,?)',
                       (name, datetime.now(timezone.utc).isoformat()))

    def insert(self, job):
        self.insert_many([job])

    def insert_many(self, jobs):
        """Attach an AA source and its consumers in the same transaction."""
        with self.connection() as db:
            for job in jobs:
                db.execute('INSERT INTO jobs(id,data) VALUES (?,?)', (job['id'], json.dumps(job)))
            for job in jobs:
                source = job.get('reference_run_id')
                if source and (source == job['id'] or not db.execute('SELECT 1 FROM jobs WHERE id=?', (source,)).fetchone()):
                    raise ValueError('AA reference source is unavailable')

    def update(self, jid, **fields):
        with self.connection() as db:
            row = db.execute('SELECT data FROM jobs WHERE id=?', (jid,)).fetchone()
            if not row: raise KeyError(jid)
            job = json.loads(row[0]); job.update(fields)
            db.execute('UPDATE jobs SET data=?, revision=revision+1 WHERE id=?', (json.dumps(job), jid))
            return job

    def delete(self, jid):
        self.delete_with_cleanup(jid, lambda: None)

    def names(self):
        """Every live run name, as stored (the casefolded comparison is the caller's)."""
        with self.read() as db:
            return [row[0] for row in db.execute('SELECT id FROM jobs')]

    def retired_names(self):
        """Names a deleted run used, which a new run may not take."""
        with self.read() as db:
            return [row[0] for row in db.execute('SELECT name FROM retired_runs')]

    def name_taken(self, name):
        """Whether a name is used or retired, compared casefolded."""
        folded = name.casefold()
        return any(existing.casefold() == folded for existing in self.names() + self.retired_names())

    def delete_with_cleanup(self, jid, cleanup):
        """Check retained dependencies before filesystem removal under the DB lock.

        A failed cleanup leaves the job record available for a retry. Attachments
        through insert_many cannot race the guard and acquire a deleted source.
        """
        with self.connection() as db:
            dependent = db.execute("SELECT id FROM jobs WHERE json_extract(data,'$.reference_run_id')=? LIMIT 1", (jid,)).fetchone()
            if dependent:
                raise ValueError(f'Run {dependent[0]} depends on this source; delete its consumers first')
            cleanup()
            from datetime import datetime, timezone
            db.execute('INSERT OR IGNORE INTO retired_runs(name, retired_at) VALUES (?,?)',
                       (jid, datetime.now(timezone.utc).isoformat()))
            db.execute('DELETE FROM jobs WHERE id=?', (jid,))
            db.execute('DELETE FROM artifacts WHERE id=?', (jid,))

    def page(self, page=1, limit=20, statuses=(), search='', run_types=(), methods=(), roles=()):
        """One page of run records, optionally narrowed by status, run type, fitting method and run role.

        This is the one place the run list's ordering, its search clause and its narrowing clauses are decided.

        Each parameter is a sequence because the Runs panel offers checkboxes: several values in one group are an *or*
        (an `IN` clause) and the groups are an *and*. The values are never interpolated -- one placeholder per value.
        A group with no values contributes no clause, which is why "no box ticked" is "everything".

        An absent `run_type` on a record is the historical combined AA-to-CG job, which the run-type migration
        rewrites to `cg` (`protocol.run_type_of` and `cli/migrate_run_types` agree on that default), so filtering for
        `cg` finds those too rather than reporting them as nothing.

        `roles` is the seeded-replica protocol, read from the records rather than a separate table: a **replica** names
        the run it was started from (`seed_run_id`), a **seed** is that named run -- or a run whose own role says seed
        and whose family has no replica yet -- and a **single** run is neither. The replica link is authoritative so an
        old seed that states no `protocol_role` is still one once its replicas exist, and a run that names no seed and
        is named by none is a single rather than a fourth case.
        """
        statuses, run_types, methods, roles = tuple(statuses), tuple(run_types), tuple(methods), tuple(roles)
        seed = "COALESCE(json_extract(data,'$.seed_run_id'),json_extract(data,'$.settings.seed_run_id'),'')"
        role = "COALESCE(json_extract(data,'$.protocol_role'),json_extract(data,'$.settings.protocol_role'),'')"
        seed_ids = ("SELECT COALESCE(json_extract(parent.data,'$.seed_run_id'),"
                    "json_extract(parent.data,'$.settings.seed_run_id')) FROM jobs AS parent "
                    "WHERE COALESCE(json_extract(parent.data,'$.seed_run_id'),"
                    "json_extract(parent.data,'$.settings.seed_run_id'),'')<>''")
        tests = ["(?='' OR instr(lower(data),lower(?))>0)"]
        args = [search, search]
        for column, values in (("json_extract(data,'$.status')", statuses),
                               ("COALESCE(json_extract(data,'$.run_type'),'cg')", run_types),
                               ("json_extract(data,'$.method')", methods)):
            if values:
                tests.append(f'{column} IN ({",".join("?" * len(values))})')
                args.extend(values)
        role_tests = []
        if 'replica' in roles:
            role_tests.append(f"({seed}<>'' OR {role}='replica')")
        if 'seed' in roles:
            role_tests.append(f"({role}='seed' OR id IN ({seed_ids}))")
        if 'single' in roles:
            role_tests.append(f"({seed}='' AND {role}<>'seed' AND {role}<>'replica' "
                              f'AND id NOT IN ({seed_ids}))')
        if role_tests:
            tests.append('(' + ' OR '.join(f'({test})' for test in role_tests) + ')')
        clause = 'WHERE ' + ' AND '.join(tests)
        with self.read() as db:
            count = db.execute('SELECT count(*) FROM jobs ' + clause, args).fetchone()[0]
            rows = db.execute("SELECT data,revision FROM jobs " + clause
                              + " ORDER BY json_extract(data,'$.created') DESC, rowid DESC LIMIT ? OFFSET ?",
                              (*args, limit, (page-1)*limit)).fetchall()
            return [(json.loads(row[0]), row[1]) for row in rows], count

    def artifacts(self, jid, entries=None):
        import time
        if entries is not None:
            with self.connection() as db:
                db.execute('INSERT OR REPLACE INTO artifacts VALUES (?,?,?)', (jid, json.dumps(entries), time.time()))
                row = db.execute('SELECT data,updated FROM artifacts WHERE id=?', (jid,)).fetchone()
                return (json.loads(row[0]), row[1]) if row else (None, 0)
        with self.read() as db:
            row = db.execute('SELECT data,updated FROM artifacts WHERE id=?', (jid,)).fetchone()
            return (json.loads(row[0]), row[1]) if row else (None, 0)
