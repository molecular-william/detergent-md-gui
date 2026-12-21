"""Storage of a mapping's parameterization: record files, recorded files, deletion and rename.

`parameterization.py` owns the revisions, their identities and what a run reads; this module owns
where they live. A record is addressed by the mapping's name: `records/<slug>.json` holds every
revision and which of them is current. Beside it, `<slug>.revisions/<n>/` holds the files a
revision recorded, and `jobs/` and `work/` hold what fit jobs wrote. The module is imported by
`parameterization.py`, which re-exports its public names so existing callers keep the same door.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path

from ... import files, paths, run_names

#: The mapped starting coordinates, stored with the revision so a CG run can start without re-reading the AA
#: trajectory. `mapped.gro` is the starting frame; `mapped.xtc` is the bead trajectory the fit built, kept because a
#: stored run's mapping-based analyses read it. Both travel with the terms and are hashed into the record.
COORDINATE_FILES = ('mapped.gro', 'mapped.xtc')

#: The AA reference's own histograms: what `ff_assess` scores a CG run *against*. It reads them from its `-d` directory
#: and never computes them, so a run that consumes a parameterization needs them copied into the run.
#:
#: The pattern is the tool's own file map, which is `glob(f'{reference}/*distr.dat')` -- every histogram in the
#: directory, and not only the bonded ones. The assessment scores two families: one histogram per bond/angle/dihedral,
#: and one per bead pair over its whole distance range (`<resid>_<a>_<resid>_<b>_distances_distr.dat`). A copy that took
#: only the first family leaves the second half of the score with no baseline, and that half does not fail: `ff_assess`
#: `continue`s past a pair whose reference file is missing, so an unbaselined distance matrix reads 0.00 -- "identical" --
#: which is the most flattering possible wrong answer.
DISTRIBUTION = re.compile(r'.+_distr\.dat$')


class NameConflict(ValueError):
    """A record already answers this mapping's name, and it belongs to a different model.

    Not a validation failure: the mapping is well formed and its name is already claimed by another
    model's revisions. The name travels on the exception so the route can answer 409 with the record to
    open instead, and the caller chooses whether to rename the mapping or overwrite the record.
    """

    def __init__(self, existing):
        self.existing = existing
        super().__init__(f'Another model\'s parameterization is already stored as {existing}')


def storage_root() -> Path:
    """Where parameterization records live: one directory beside the mapping drafts.

    `paths.Paths` gains no property for this: the store is this module's, it is derived from the
    workspace the application was built with, and a second path property is a second thing to keep
    in step with the workspace selector.
    """
    return paths.current().workspace / 'parameterizations'


def records_root() -> Path:
    return storage_root() / 'records'


def work_root() -> Path:
    """Where a fit job's working directory lives: the frames it built, the engine's output, the checks."""
    return storage_root() / 'work'


def display_name(mapping) -> str:
    """The name a person gave this mapping, which is what its record is called."""
    if not isinstance(mapping, dict):
        raise ValueError('A mapping is required to address its parameterization')
    return str(mapping.get('name') or mapping.get('file') or 'mapping')


def address(mapping) -> str:
    """The record name this mapping is stored under: its display name's slug."""
    return run_names.slug(display_name(mapping))


def address_from(label) -> str:
    """The record name a label suggests, for a caller that holds a name and not a mapping."""
    return run_names.slug(label)


def _validate_id(value):
    """A record address: a name, and never a path out of the records root.

    The name rule is `run_names`', the one every other path component in this repository uses, and the
    containment check is explicit because this value becomes a file name: the two together are the door a
    `DELETE` or an edit arrives through.
    """
    if not isinstance(value, str):
        raise ValueError('Invalid parameterization name')
    try:
        run_names.validate(value, what='A parameterization name')
    except ValueError as exc:
        raise ValueError(str(exc)) from exc
    root = records_root().resolve()
    if (root / f'{value}.json').resolve().parent != root:
        raise ValueError('Parameterization name escapes the records directory')
    return value


def _record_path(name) -> Path:
    """The file this address names, preferring the exact spelling and then the casefolded one.

    A workspace copied from a case-sensitive filesystem can hold both spellings of one name. The record
    already on disk is the record, so a reader finds it and a writer is told which name to keep.
    """
    root = records_root()
    path = root / f'{name}.json'
    if path.is_file() or not root.is_dir():
        return path
    folded = name.casefold()
    for candidate in sorted(root.glob('*.json')):
        if candidate.stem.casefold() == folded:
            return candidate
    return path


def exists(identifier) -> bool:
    """Whether a record file answers this address."""
    return _record_path(_validate_id(identifier)).is_file()


def revisions_root(identifier) -> Path:
    """Where a mapping's recorded reference distributions live: one directory per revision, beside its record."""
    return records_root() / f'{_validate_id(identifier)}.revisions'


def _record_distributions(name, revision, work):
    """Copy this fit's reference histograms beside the revision, hashed, and say which files they are.

    A working directory is scratch -- `delete` removes it with the mapping -- and a re-fit overwrites it, so leaving the
    baseline there would make a run's score depend on a folder that can change underneath it. Copying them with the
    revision makes "the baseline this model was fitted to" a fact the record states, and a run that consumes the
    revision carries its own copy.
    """
    if work is None:
        return None
    source = Path(work) / '3_initial_CG'
    if not source.is_dir():
        return None
    found = sorted(path for path in source.iterdir() if path.is_file() and DISTRIBUTION.match(path.name))
    if not found:
        return None
    target = revisions_root(name) / str(revision)
    target.mkdir(parents=True, exist_ok=True)
    listing = []
    for path in found:
        data = path.read_bytes()
        (target / path.name).write_bytes(data)
        listing.append({'name': path.name, 'sha256': hashlib.sha256(data).hexdigest()})
    return {'directory': str(target.relative_to(storage_root())), 'files': listing}


def _record_coordinates(name, revision, work):
    """Copy this fit's mapped starting coordinates beside the revision, hashed, and say which files they are.

    The fit already builds `2_mapping/mapped.gro` and `mapped.xtc`; a run that consumes this revision should not have
    to read the AA trajectory again to start. The files are copied (not referenced) for the same reason the
    histograms are: a work directory is scratch, and a re-fit overwrites it. They are streamed to disk rather than
    read whole because an XTC of a long reference is large.
    """
    if work is None:
        return None
    source = Path(work) / '2_mapping'
    found = [source / name for name in COORDINATE_FILES if (source / name).is_file()]
    if not found:
        return None
    target = revisions_root(name) / str(revision)
    target.mkdir(parents=True, exist_ok=True)
    listing = []
    for path in found:
        digest = hashlib.sha256()
        destination = target / path.name
        with path.open('rb') as reader, destination.open('wb') as writer:
            while chunk := reader.read(1024 * 1024):
                digest.update(chunk)
                writer.write(chunk)
        listing.append({'name': path.name, 'sha256': digest.hexdigest(), 'bytes': destination.stat().st_size})
    return {'directory': str(target.relative_to(storage_root())), 'files': listing,
            'source': 'the mapped AA frames this fit built (stage 2 of a run)'}


def _record_initial_coordinates(name, revision, files):
    """Write an initial builder's starting frame beside its revision, hashed, and name it.

    Unlike a fit, an initial revision has no work directory: it reads the molecule's mapped coordinates and writes
    its one starting frame directly. Only the regular coordinate files may be stored here, never a path.
    """
    if not isinstance(files, dict) or not files:
        raise ValueError('Initial coordinates must be a map of coordinate file name to content')
    unknown = set(files) - set(COORDINATE_FILES)
    if unknown:
        raise ValueError(f'Initial coordinates may only store {", ".join(COORDINATE_FILES)}')
    target = revisions_root(name) / str(revision)
    target.mkdir(parents=True, exist_ok=True)
    listing = []
    for filename in COORDINATE_FILES:
        if filename not in files:
            continue
        content = files[filename]
        data = content.encode('utf-8') if isinstance(content, str) else bytes(content)
        destination = target / filename
        destination.write_bytes(data)
        listing.append({'name': filename, 'sha256': hashlib.sha256(data).hexdigest(),
                        'bytes': destination.stat().st_size})
    return {'directory': str(target.relative_to(storage_root())), 'files': listing,
            'source': 'the mapped molecule coordinates the automatic initial builder read'}


def _recorded_directory(block) -> Path:
    """The absolute directory a revision's recorded files name, whether it was stored relative or absolute."""
    directory = Path(block.get('directory') or '')
    if not directory.is_absolute():
        directory = storage_root() / directory
    return directory


def _copy_recorded_files(name, revision, block):
    """Copy one revision's recorded files into that revision's own directory, hashed.

    A clone used to point at the source revision's directory, so deleting the source also took the
    clone's histograms and coordinates. Each revision now owns its copy; deleting a revision also calls
    this for any remaining revision that still shares the directory being removed.
    """
    files = block.get('files')
    if not isinstance(files, list) or not files:
        return None
    directory = _recorded_directory(block)
    target = revisions_root(name) / str(revision)
    target.mkdir(parents=True, exist_ok=True)
    listing = []
    for entry in files:
        if not isinstance(entry, dict):
            raise ValueError('A recorded revision file must be an object')
        filename = entry.get('name')
        if (not isinstance(filename, str) or not filename or filename in ('.', '..')
                or Path(filename).name != filename):
            raise ValueError('A recorded revision file must be a plain file name')
        source = directory / filename
        if not source.is_file():
            raise ValueError(f'The revision file to copy is missing: {filename}')
        digest = hashlib.sha256()
        destination = target / filename
        with source.open('rb') as reader, destination.open('wb') as writer:
            while chunk := reader.read(1024 * 1024):
                digest.update(chunk)
                writer.write(chunk)
        if isinstance(entry.get('sha256'), str) and digest.hexdigest() != entry['sha256']:
            raise ValueError(f'The revision file changed before it could be copied: {filename}')
        listing.append({**entry, 'sha256': digest.hexdigest()})
    return {**block, 'directory': str(target.relative_to(storage_root())), 'files': listing}


def _read(path) -> dict:
    try:
        record = json.loads(Path(path).read_text())
    except (OSError, ValueError) as exc:
        raise ValueError(f'Unreadable parameterization record: {path.name}') from exc
    if not isinstance(record, dict):
        raise ValueError('Parameterization record must be an object')
    return record


# --- deletion: a mapping's parameterization goes when the mapping does ---------------------------------


def delete(identifier) -> dict:
    """Remove a mapping's parameterization: its record, every revision in it, and what was built for it.

    A revision is a field of the record rather than a file of its own, so removing the record removes
    the whole history at once. What sits beside it under the same storage root is removed with it:
    the fit jobs that produced it (`fitting.jobs_root`, which is this root's `jobs/`), the
    (mapping, AA reference) working directories those jobs built (`work_root`), and the revision
    directory.

    Idempotent by design: an address with no record removed nothing, and that is an answer rather than
    an error. The caller (`mappings.store.delete_draft`) asks after every save, and most mappings were
    never fitted. What was removed is returned rather than assumed, because a caller that reported a
    guess would be reporting a guess.
    """
    value = _validate_id(identifier)
    path = _record_path(value)
    removed = {'name': path.stem if path.is_file() else value, 'content_hash': None,
               'deleted': False, 'revisions': [], 'jobs': [], 'work': [], 'distributions': None}
    content = None
    if path.is_file():
        try:
            record = _read(path)
            revisions = [item.get('revision') for item in (record.get('revisions') or [])
                         if isinstance(item, dict)]
            content = record.get('mapping_content_hash')
        except ValueError:
            # A record nothing can read is still this mapping's record: remove it, and report no
            # revision numbers rather than refusing to delete what the caller already decided on.
            revisions = []
        path.unlink()
        removed.update(deleted=True, revisions=revisions)
    removed['content_hash'] = content
    # The revision directory is the record's name.
    revisions = revisions_root(removed['name'])
    if revisions.is_dir():
        shutil.rmtree(revisions)
        removed['distributions'] = revisions.name
    removed['jobs'] = _delete_jobs(removed['content_hash'], removed['name'])
    removed['work'] = _delete_work(removed['name'])
    removed['deleted'] = removed['deleted'] or bool(removed['jobs'] or removed['work'])
    return removed


def _delete_jobs(content, name) -> list:
    """The fit jobs of this mapping, removed with it; each job's id is returned.

    A job is stamped with the record name it was queued for, and with the two content identities a
    revision carries. Either is enough to recognise it -- the name catches a job queued for a model
    whose content has since changed, the content catches a job queued before names were stamped.
    """
    root = storage_root() / 'jobs'
    if not root.is_dir():
        return []
    folded = name.casefold() if isinstance(name, str) else None
    removed = []
    for path in sorted(root.glob('*.json')):
        try:
            record = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(record, dict):
            continue
        stamped = record.get('parameterization_name')
        if not (content and record.get('mapping_content_hash') == content) and not (
                folded and isinstance(stamped, str) and stamped.casefold() == folded):
            continue
        if isinstance(record.get('id'), str):
            removed.append(record['id'])
        path.unlink(missing_ok=True)
        path.with_suffix('.log').unlink(missing_ok=True)
    return removed


def _delete_work(name) -> list:
    """The pair directories this mapping's fits worked in, removed with it; their names are returned.

    `fitting.work_dir` names a directory `<slug>--<AA run id or no-reference>`, and a slug cannot contain `--`,
    so the prefix is unambiguous.
    """
    root = work_root()
    if not root.is_dir():
        return []
    removed = []
    for path in sorted(root.glob(f'{name}--*')):
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
            removed.append(path.name)
    return removed


def _delete_jobs_for_revision(name, revision) -> list:
    """The completed fit job that produced this one revision, removed with it; its id is returned.

    A job carries the record name it was queued for and, once completed, the revision number it saved. Both
    together name one output: two overwritten records can share a number, so the name separates them. Work
    directories are scratch shared by a mapping's fits and stay for a single-revision delete; removing the last
    revision removes the whole parameterization and its work through `delete`.
    """
    root = storage_root() / 'jobs'
    if not root.is_dir():
        return []
    folded = name.casefold() if isinstance(name, str) else None
    removed = []
    for path in sorted(root.glob('*.json')):
        try:
            record = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(record, dict) or record.get('revision') != revision:
            continue
        stamped = record.get('parameterization_name')
        if not (folded and isinstance(stamped, str) and stamped.casefold() == folded):
            continue
        if isinstance(record.get('id'), str):
            removed.append(record['id'])
        path.unlink(missing_ok=True)
        path.with_suffix('.log').unlink(missing_ok=True)
    return removed


def delete_revision(identifier, revision) -> dict:
    """Remove one revision, keeping the rest of the parameterization.

    The revision's stored files (`records/<name>.revisions/<n>`) and the completed fit that produced it go with
    it. If the deleted revision was current, the highest remaining revision becomes current; revision numbers
    are never reused, so a later append takes the next number after the high-water mark. A remaining revision
    that still records files in the directory being deleted (a clone made before revisions owned their files)
    gets its own copy first. Deleting the last revision has nothing left to keep and removes the whole
    parameterization through `delete`, which also removes its fit jobs and work directories. The saved mapping
    is never this function's to remove.
    """
    value = _validate_id(identifier)
    path = _record_path(value)
    if not path.is_file():
        raise KeyError(f'No parameterization is stored as {value}')
    record = _read(path)
    revisions = [item for item in record.get('revisions') or [] if isinstance(item, dict)]
    target = next((item for item in revisions if item.get('revision') == revision), None)
    if target is None:
        raise KeyError(f'Unknown parameterization revision: {revision}')
    name = path.stem
    if len(revisions) == 1:
        report = delete(value)
        report.update(revision=revision, current=None, parameterization_removed=True)
        return report
    current = record.get('current') or {}
    was_current = current.get('revision') == revision
    remaining = [item for item in revisions if item.get('revision') != revision]
    directory = revisions_root(name) / str(revision)
    if directory.is_dir():
        for item in remaining:
            for key in ('coordinates', 'distributions'):
                block = item.get(key)
                if isinstance(block, dict) and _recorded_directory(block).resolve() == directory.resolve():
                    copied = _copy_recorded_files(name, item.get('revision'), block)
                    if copied:
                        item[key] = copied
    record['revisions'] = remaining
    record['revision_high_water'] = max([*_revision_numbers(record), revision])
    if was_current:
        chosen = max(remaining, key=lambda item: item.get('revision') or 0)
        record['current'] = chosen
        record['revision'] = chosen.get('revision')
    record['updated_at'] = files.now_iso()
    files.atomic_json(path, record)
    jobs = _delete_jobs_for_revision(name, revision)
    removed_directory = None
    if directory.is_dir():
        shutil.rmtree(directory)
        removed_directory = str(directory.relative_to(storage_root()))
    return {'name': name, 'revision': revision, 'deleted': True,
            'current': (record.get('current') or {}).get('revision'),
            'parameterization_removed': False, 'revisions': [revision], 'jobs': jobs,
            'revision_directory': removed_directory,
            'content_hash': record.get('mapping_content_hash')}


def _revision_numbers(record):
    """Every revision number a record has used, plus its current and high-water fields.

    `revision` is the current revision's number and can be lowered by `make_current`; the stored
    `revision_high_water` keeps the largest number ever issued, so a deleted or earlier revision's number is
    never handed to a different set of terms. Old records carry no mark and answer from their own history.
    """
    numbers = []
    for item in record.get('revisions') or []:
        if isinstance(item, dict):
            value = item.get('revision')
            if isinstance(value, int) and not isinstance(value, bool):
                numbers.append(value)
    for key in ('revision', 'revision_high_water'):
        value = record.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            numbers.append(value)
    return numbers


def _rebase_recorded_directories(record, old_name, new_name):
    """Rewrite a revision's recorded directory from the old revision directory to the new one.

    A revision records where its histograms and starting coordinates live as a path relative to the
    store (`records/<name>.revisions/<n>`). Moving the record without those is a record whose baseline
    cannot be read, so a rename of the record renames them with it.
    """
    prefix, target = f'records/{old_name}.revisions', f'records/{new_name}.revisions'
    changed = False
    for item in record.get('revisions') or []:
        if not isinstance(item, dict):
            continue
        for key in ('coordinates', 'distributions'):
            block = item.get(key)
            if isinstance(block, dict) and isinstance(block.get('directory'), str) \
                    and block['directory'].startswith(prefix):
                block['directory'] = target + block['directory'][len(prefix):]
                changed = True
    return changed


def rename(old_label, new_label) -> str | None:
    """Move a mapping's whole record to the name its new display label suggests.

    A rename is an in-place save of the same mapping, and the revisions belong to the mapping, so the
    record follows the name: the file, its revision directory and the directories the revisions record.
    A target that already holds another model's record raises `NameConflict`; the caller answers 409
    with the name and the mapping is not written.
    """
    old_name, new_name = address_from(old_label), address_from(new_label)
    if old_name == new_name:
        return None
    source = _record_path(old_name)
    if not source.is_file():
        return None
    target = records_root() / f'{new_name}.json'
    if target.exists() and not target.samefile(source):
        raise NameConflict(target.stem)
    record = _read(source)
    record['name'] = new_name
    _rebase_recorded_directories(record, source.stem, new_name)
    if target.exists() and target.samefile(source):
        # A case-only rename on a case-insensitive filesystem is one file: rename its spelling, never unlink it.
        source.rename(target)
        files.atomic_json(target, record)
    else:
        files.atomic_json(target, record)
        if source != target:
            source.unlink(missing_ok=True)
    previous, moved = revisions_root(old_name), revisions_root(new_name)
    if previous.is_dir() and not (moved.exists() and moved.samefile(previous)):
        if moved.is_dir():
            for child in sorted(previous.iterdir()):
                shutil.move(str(child), str(moved / child.name))
            previous.rmdir()
        else:
            shutil.move(str(previous), str(moved))
    return new_name
