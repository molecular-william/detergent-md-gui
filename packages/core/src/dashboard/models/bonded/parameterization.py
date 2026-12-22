"""A mapping's parameterization: its revisions, what produced each, and what a run reads.

D1 of `docs/design/2026-10-16-parameterization-and-new-run.md`: the parameterization belongs to the
mapping and the bonded states become its revisions. A run consumes a *model* -- a mapping plus its
current revision -- and never re-fits a parameterized one, so there is no bonded-parameter control
on the run panel and its absence is the point.

One document per mapping holds every revision and which of them is current. The document is
addressed by the mapping's *name*: `records/<slug>.json`, where the slug is `run_names.slug` of the
display name, unique casefolded. The two content identities are still recorded on every revision, but
they are provenance now rather than addresses: a reader that holds a run's manifest (which names its
model by slug and keeps the identity hashes it was prepared with) compares them instead of selecting a
file. A record is read by the name it carries.

The engine is recorded with what it saw, because a force constant without its ensemble is not a
measurement: `-constraints 10000` decides whether a fitted pair becomes a constraint or a spring,
and BARTENDER takes forty seconds against one trajectory and four hundred against another.

`fitting.py` produces a revision; `parameterization_store.py` stores one, and this module is the whole
reader a run needs.
"""


from __future__ import annotations

import itertools
import math
import re
from pathlib import Path

from ... import files, run_names
from .. import mappings
from . import FLEXIBLE_WIDTHS, PARAMETER_RANGES, canonical_term, parse_interactions, rewrite_interactions, topology_edit, validate_term
from .parameterization_store import (
    COORDINATE_FILES,  # noqa: F401 - re-exported for existing callers
    DISTRIBUTION,  # noqa: F401 - re-exported for existing callers
    NameConflict,
    _copy_recorded_files,
    _read,
    _record_coordinates,
    _record_distributions,
    _record_initial_coordinates,
    _record_path,
    _recorded_directory,
    _revision_numbers,
    _validate_id,
    address,
    address_from,  # noqa: F401 - re-exported for existing callers
    delete,  # noqa: F401 - re-exported for existing callers
    delete_revision,  # noqa: F401 - re-exported for existing callers
    display_name,  # noqa: F401 - re-exported for existing callers
    exists,  # noqa: F401 - re-exported for existing callers
    records_root,
    rename,  # noqa: F401 - re-exported for existing callers
    revisions_root,  # noqa: F401 - re-exported for existing callers
    storage_root,  # noqa: F401 - re-exported for existing callers
    work_root,  # noqa: F401 - re-exported for existing callers
)

#: The engines a parameterization can be produced by (D3). Each names the ensemble it saw on its
#: result, and each has one label published for the panel; the labels live here rather than in the
#: web layer so a new engine is one edit and the route cannot invent a fourth.
ENGINES = ('fast-forward', 'bartender')

#: A revision's source when it is a transcription of the published Martini 3 reference rather than a fit. The seed
#: that produced one is gone (2026-11-12: the published reference is display-only, and a CG run consumes it directly),
#: but ``validate``/``describe`` still read the records that carry it, and ``edit_gate`` keeps such a revision read-only.
TRANSCRIPTION_SOURCE = 'martini-reference'

#: A revision's source when builder v0.1 wrote it from a mapping and the published defaults without fitting. It is
#: read-only in the edit gate and never a fitting engine, so ``published()`` keeps only the fit engines.
INITIAL_SOURCE = 'initial'

#: A revision's source from the retired Manual Param. panel. Old records still carry it, so it stays readable, but
#: nothing creates one now; changed rows still carry it as their term source. A hand edit appends through save_terms.
MANUAL_SOURCE = 'manual'

#: What ``validate`` accepts on a stored revision: the two fit engines, the reference transcription, the automatic
#: initial parameterization and a manual parameterization.
REVISION_SOURCES = ENGINES + (TRANSCRIPTION_SOURCE, INITIAL_SOURCE, MANUAL_SOURCE)

ENGINE_LABELS = {
    'fast-forward': 'Fast-Forward fit (ff_inter)',
    'bartender': 'BARTENDER fit (-refit -owntraj)',
    TRANSCRIPTION_SOURCE: 'Martini 3 reference transcription',
    INITIAL_SOURCE: 'Automatic initial parameterization (builder v0.1)',
    MANUAL_SOURCE: 'Manual parameterization',
}

#: What each engine's terms are called in the `source` column of the interactions table.
ENGINE_SOURCES = {'fast-forward': 'ff_inter', 'bartender': 'bartender',
                  TRANSCRIPTION_SOURCE: TRANSCRIPTION_SOURCE, INITIAL_SOURCE: INITIAL_SOURCE,
                  MANUAL_SOURCE: MANUAL_SOURCE}


class StaleRevision(ValueError):
    """The record or revision this writer read has moved on: the caller must reload before saving (409)."""


class Refused(ValueError):
    """A write that this revision's state cannot accept (an earlier revision in place, a read-only revision)."""


#: The provenance of a term that came from the mapping rather than from an engine, and of one the
#: automatic draft could not find a reference for. Both are named so a hand-edited row is visible.
MAPPING_SOURCE = 'mapping'
GEOMETRY_SOURCE = 'geometry'

CHECKS = ('dihedral-fit', 'bonded-cross-check')

TORSION_MODELS = ('legacy', 'circular-harmonic')

#: The default `-constraints` threshold, which is Fast_Forward's own default and the value every
#: run here passes. shaker defaults to 25000, and the difference is not cosmetic: DDM's inter-ring
#: link fitted near 12965, so the same fit is a rigid constraint under one and a spring under the
#: other. It is recorded with every revision because it decides what the model *is*.
DEFAULT_CONSTRAINTS = 10000

DEFAULT_TEMPERATURE = 300.0

_OPTION_KEYS = ('constraints_threshold', 'temperature_k', 'torsion_model', 'torsion_scale')


#: The one family of those histograms the pairwise score is built from, and the only one whose absence is silent.
#:
#: `score.py` asks for `<resid1>_<name1>_<resid2>_<name2>_distances_distr.dat` per bead pair and `continue`s when the
#: file is missing, leaving that cell of the matrix at its 0.00 default -- "identical". So a revision that recorded
#: bonds and angles but no pairwise family is not a scorable baseline, and whoever stages it has to say so.
PAIR_DISTRIBUTION = re.compile(r'^\d+_\w+_\d+_\w+_distances_distr\.dat$')


def _path(mapping) -> Path:
    """This mapping's record, or where a new one goes: `records/<slug>.json`."""
    return _record_path(address(mapping))


def conflict(mapping):
    """The name of a record this mapping's name already answers and which belongs to another model, or None.

    This is the uniqueness rule. The store refuses two models under one name up front rather than
    mixing their revisions; the route answers 409 naming the record so the caller can rename the mapping
    or ask to overwrite.
    """
    path = _record_path(address(mapping))
    if not path.is_file():
        return None
    try:
        record = _read(path)
    except ValueError:
        return path.stem
    return None if record.get('mapping_content_hash') == content_identity(mapping) else path.stem


def coordinates(mapping, revision=None) -> dict | None:
    """The revision's stored starting coordinates as an absolute directory and a hashed file list, or None.

    None is an honest answer: a revision fitted before coordinates were stored has none, and a run that wanted them
    has to say so rather than silently fall back to re-mapping.
    """
    try:
        item = get(mapping, revision)
    except KeyError:
        return None
    recorded = item.get('coordinates')
    if not isinstance(recorded, dict) or not recorded.get('files'):
        return None
    directory = _recorded_directory(recorded)
    return {'directory': directory, 'files': recorded['files'], 'revision': item['revision']}


def identities(mapping) -> dict:
    """The two identities a revision records: how it is found, and which candidate produced it."""
    if not isinstance(mapping, dict):
        raise ValueError('A mapping is required to address its parameterization')
    return {'mapping_hash': mappings.candidate_identity(mapping),
            'mapping_content_hash': mappings.content_identity(mapping)}


def content_identity(mapping) -> str:
    return _validate_id(mappings.content_identity(mapping))


def default_options(mapping=None) -> dict:
    """The options a job starts from: the mapping's own torsion model, and this repository's threshold.

    D4a: the refinement is driven by the mapping and never by a run setting, because it changes the
    topology's terms and the mapping is what gets hashed into a run. So the torsion model's default
    is read off the mapping; a request may still choose another one, and the revision records the
    one it used.
    """
    declared = mapping.get('bonded_options') if isinstance(mapping, dict) else None
    declared = declared if isinstance(declared, dict) else {}
    return {'constraints_threshold': DEFAULT_CONSTRAINTS, 'temperature_k': DEFAULT_TEMPERATURE,
            'torsion_model': declared.get('torsion_model', 'legacy'),
            'torsion_scale': float(declared.get('torsion_scale', 1.0))}


def normalise_options(mapping, options=None) -> dict:
    """The four options a revision records, checked here rather than trusted from a caller.

    The rules are `bonded.validate`'s, which already guards the same two `bonded_options` keys at the
    point a mapping saves them; repeating them is deliberate, because this is the door a job comes
    through and a scale outside 0.1-3 or a torsion model that is not one of the two must not reach a
    stored revision.
    """
    values = default_options(mapping)
    for key, value in (options or {}).items():
        if key not in _OPTION_KEYS:
            raise ValueError(f'Unknown parameterization option: {key}')
        if key == 'torsion_model':
            if value not in TORSION_MODELS:
                raise ValueError('Unknown torsion model')
            values[key] = value
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(f'{key} must be a finite number')
        # `ff_inter` declares `-constraints` an int, so this option is a whole number: a decimal in it
        # made the fit die in the tool's parser (`invalid int value: '10000.0'`). Rounding here keeps the
        # recorded option, the revision's note and the argument the engine was given one number.
        values[key] = round(float(value)) if key == 'constraints_threshold' else float(value)
    if values['constraints_threshold'] <= 0:
        raise ValueError('The constraint threshold must be positive')
    if not 0 < values['temperature_k'] <= 1000:
        raise ValueError('The fit temperature must be between 0 and 1000 K')
    if not 0.1 <= values['torsion_scale'] <= 3:
        raise ValueError('Torsion stiffness scale must be between 0.1 and 3')
    if values['torsion_model'] != 'circular-harmonic' and values['torsion_scale'] != 1.0:
        raise ValueError('Torsion scale requires circular-harmonic fitting')
    return {key: values[key] for key in _OPTION_KEYS}


def _empty(identities_) -> dict:
    return {**identities_, 'revision': 0, 'current': None, 'revisions': []}


def owners(record) -> list:
    """The saved mappings this record's content belongs to, oldest claim first."""
    listed = record.get('owners') if isinstance(record, dict) else None
    return [item for item in listed or [] if isinstance(item, dict) and item.get('mapping_hash')]


def empty_document(mapping) -> dict:
    """The document a mapping with no record answers with: no revisions, and nothing current."""
    return {**_empty(identities(mapping)), 'name': address(mapping)}


def document(mapping) -> dict:
    """Every revision of this mapping, or an empty document when it has none.

    A record at this mapping's name whose identity is a different model's is refused rather than reported as a
    mapping with no parameterization, because the two mean different things to a run -- one re-fits, the
    other is a fit that was made and lost (or another model's, sitting under a name this mapping wants).
    """
    path = _path(mapping)
    if not path.is_file():
        return empty_document(mapping)
    record = _read(path)
    if record.get('mapping_content_hash') != content_identity(mapping):
        raise ValueError('Parameterization record belongs to another mapping')
    # `owners` is a legacy claim list: the panel still shows which saved mappings a pre-name record's content belonged
    # to, and the deletion fallback reads it. A record written now carries no claims, because its name is the answer.
    return {**record, 'owners': owners(record), 'name': path.stem}


def one(identifier) -> dict:
    """The record a name addresses, for a reader that holds no mapping.

    The display selector works from a saved candidate's name; a run's manifest names its model by slug.
    An unknown address answers with an empty document rather than an error, because "this model has no
    parameterization" is the state a caller is asking about.
    """
    value = _validate_id(identifier)
    path = _record_path(value)
    if not path.is_file():
        return {**_empty({'mapping_hash': None, 'mapping_content_hash': None}), 'name': value}
    record = _read(path)
    return {**record, 'owners': owners(record), 'name': path.stem}


def records() -> list:
    """Every stored record, newest first, for a listing that has no mapping in hand."""
    root = records_root()
    if not root.is_dir():
        return []
    found = []
    for path in sorted(root.glob('*.json')):
        try:
            found.append({**_read(path), 'name': path.stem})
        except ValueError:
            continue
    found.sort(key=lambda record: record.get('updated_at') or '', reverse=True)
    return found


def matches(record, *, candidate_hash=None, content_hash=None) -> bool:
    """Whether a record belongs to the mapping a caller can name only by its hashes.

    The same two questions `bonded.states.matches` asks, in the same order and for the same reason: the
    candidate identity answers *provenance* -- which saved candidate this fit was made for -- and the
    content identity answers *compatibility*, so a renamed candidate keeps its revisions. A record
    answers for any of its revisions, not only the current one, because the strip shows the history.
    """
    if not isinstance(record, dict):
        return False
    revisions = [record.get('current') or {}] + list(record.get('revisions') or [])
    for revision in revisions:
        if candidate_hash and revision.get('mapping_hash') == candidate_hash:
            return True
        if content_hash and revision.get('mapping_content_hash') == content_hash:
            return True
    if candidate_hash and record.get('mapping_hash') == candidate_hash:
        return True
    return bool(content_hash) and record.get('mapping_content_hash') == content_hash


def current(mapping):
    """The current revision of a mapping's parameterization, or None when it has none.

    `None` is the answer the run side branches on: a model with no parameterization is fitted by the
    run, which records that it did (D5's second honest state).
    """
    return document(mapping).get('current')



def get(mapping, revision=None) -> dict:
    record = document(mapping)
    if not record['revisions']:
        raise KeyError('This mapping carries no parameterization')
    if revision is None:
        return record['current']
    return _find_revision(record, int(revision))


def validate(payload) -> dict:
    """Everything a stored revision must carry, checked once at the door.

    A revision is what a run stages and simulates from, so the shape it must have is the shape the
    run reads: a complete ITP, the provenance of the terms, the ensemble the engine saw, the AA
    reference it was fitted against, the options, and the checks. `scientifically_validated` is not
    a field a caller may set: a fit produced here has never been validated, and the record says so.
    """
    if not isinstance(payload, dict):
        raise ValueError('A parameterization revision must be an object')
    engine = payload.get('engine')
    if engine not in REVISION_SOURCES:
        raise ValueError(f'Unknown fitting engine: {engine!r}')
    topology = payload.get('topology')
    if (not isinstance(topology, str) or '[ moleculetype ]' not in topology
            or '[ atoms ]' not in topology):
        raise ValueError('A revision needs a complete ITP topology')
    options = payload.get('options')
    if not isinstance(options, dict) or set(options) - set(_OPTION_KEYS):
        raise ValueError('Unknown parameterization option')
    normalise_options({}, options)
    reference = payload.get('aa_reference')
    if reference is not None:
        if not isinstance(reference, dict):
            raise ValueError('The AA reference must be an object')
        if set(reference) - {'run_id', 'reference_edition', 'reference_sha256', 'edition', 'molecule_identity',
                             'temperature_k', 'production_ns'}:
            raise ValueError('Unknown AA reference field')
        run_id = reference.get('run_id')
        try: run_names.validate(run_id, what='AA source run ID')
        except ValueError as exc: raise ValueError(f'Invalid AA source run ID: {exc}') from exc
        edition = reference.get('edition')
        if edition is not None and (isinstance(edition, bool) or not isinstance(edition, int) or edition < 1):
            raise ValueError('The AA reference edition must be a positive integer')
    ensemble = payload.get('ensemble')
    if not isinstance(ensemble, dict) or 'frames' not in ensemble:
        raise ValueError('A revision records the ensemble its engine saw')
    # `None` and `0` are different claims and both are legal: a revision whose engine read no AA frames
    # never looked at a trajectory, where `0 frames` would say it looked at an empty one. No engine reads
    # none now -- the reference-free one was removed -- but records written by it are still read, and a
    # stored revision is not rewritten to suit the vocabulary that followed it.
    frames = ensemble.get('frames')
    if frames is not None and (isinstance(frames, bool) or not isinstance(frames, int) or frames < 0):
        raise ValueError('The frame count must be a non-negative integer, or null for an engine that read none')
    checks = payload.get('checks')
    if checks is None:
        checks = {}
    if not isinstance(checks, dict) or set(checks) - set(CHECKS):
        raise ValueError('Unknown check name')
    for name, report in checks.items():
        if report is not None and not isinstance(report, dict):
            raise ValueError(f'The {name} check must be an object or null')
    sources = payload.get('sources')
    if sources is not None and not isinstance(sources, list):
        raise ValueError('The term sources must be a list')
    form_pins = payload.get('form_pins')
    if form_pins is not None:
        if not isinstance(form_pins, list) or len(form_pins) > 300:
            raise ValueError('form_pins must be a list of at most 300 pins')
        seen = set()
        for entry in form_pins:
            pin = _validated_pin(entry)
            key = _pair_key(pin['beads'])
            if key in seen:
                raise ValueError('Duplicate form pin')
            seen.add(key)
    # `sources` is computed by `save` from the topology and the mapping, so whatever a caller sent is
    # dropped rather than trusted: the column is a reading of the terms, and a stored copy that could
    # disagree with them would be a second answer to the same question.
    return dict(payload, checks=checks, sources=None, scientifically_validated=False)


def _next_revision_number(record):
    return max(_revision_numbers(record) or [0]) + 1


def _append_revision(record, mapping, checked, *, work=None, source=None, coordinates=None) -> dict:
    """Append one revision and make it current, in one atomic write under the mapping's name.

    The one writer for a fit (``save``) and for both term saves: it stamps the identities and the computed
    ``sources``, numbers the revision, and attaches the coordinate/distribution records either by copying
    them from ``source`` into the new revision's own directory, from the fit's ``work`` directory, or from the
    initial builder's own starting frame (``coordinates``).
    The file it writes is `records/<slug>.json`. The number is the next never-used one, not `revision + 1`:
    a deleted revision or a `make_current` that points at an earlier one must not recycle a number.
    """
    name = address(mapping)
    record['name'] = name
    # A record belongs to the one mapping whose name it carries, so a new write stamps no claim list.
    # The identities a revision records, stamped here and not taken from the caller: they are provenance a run
    # compares, and `matches` answers from them without holding the mapping.
    checked.update(identities(mapping))
    checked['sources'] = term_sources(checked, mapping)
    revision = _next_revision_number(record)
    item = {'revision': revision, 'created_at': files.now_iso(), **checked}
    if source is not None:
        for key in ('coordinates', 'distributions'):
            block = source.get(key)
            if isinstance(block, dict):
                copied = _copy_recorded_files(name, revision, block)
                if copied:
                    item[key] = copied
    if work is not None:
        distributions = _record_distributions(name, revision, work)
        if distributions:
            item['distributions'] = distributions
        stored_coordinates = _record_coordinates(name, revision, work)
        if stored_coordinates:
            item['coordinates'] = stored_coordinates
    if coordinates is not None:
        item['coordinates'] = _record_initial_coordinates(name, revision, coordinates)
    record['revisions'].append(item)
    record['revision'] = revision
    record['revision_high_water'] = revision
    record['current'] = item
    record['updated_at'] = files.now_iso()
    files.atomic_json(_record_path(name), record)
    return item


def save_initial(mapping, payload, *, coordinates=None, overwrite=False) -> dict:
    """Append an automatic initial parameterization revision and make it current.

    The initial builder writes terms without fitting anything: it maps the saved model, resolves the published
    Martini 3 defaults where the bead types match and uses mapped geometry where no published term exists. The
    revision is therefore not a fit, so this door accepts only `INITIAL_SOURCE`; a fit still goes through `save`.
    `coordinates` is the builder's starting frame, a map of coordinate file name to its content, stored beside the
    revision and hashed into it like a fit's. `overwrite` answers a name another model holds the same way `save`
    does.
    """
    if not isinstance(payload, dict) or payload.get('engine') != INITIAL_SOURCE:
        raise ValueError('save_initial accepts only the automatic initial parameterization engine')
    existing = conflict(mapping)
    if existing and not overwrite:
        raise NameConflict(existing)
    record = empty_document(mapping) if existing else document(mapping)
    checked = validate(payload)
    if checked['engine'] != INITIAL_SOURCE:
        raise ValueError('save_initial accepts only the automatic initial parameterization engine')
    return _append_revision(record, mapping, checked, coordinates=coordinates)


def save_reference(mapping, payload, *, work=None) -> dict:
    """Append a revision that measures an AA reference against terms that were never fitted.

    The automatic initial builder (and a manual draft seeded from it) has terms but no AA reference. This door
    keeps those terms exactly as they are and attaches the mapped frames, AA reference record and reference
    histograms a CG run's assessment needs. It refuses a fitted engine: changing the reference under fitted terms
    would claim a fit against a different ensemble. `work` is the measurement job's directory, where the mapper's
    `2_mapping/` and the engine's `3_initial_CG/*_distr.dat` are copied from and hashed beside the revision.
    """
    if not isinstance(payload, dict):
        raise ValueError('A parameterization revision must be an object')
    existing = conflict(mapping)
    if existing:
        raise NameConflict(existing)
    record = document(mapping)
    checked = validate(payload)
    if checked['engine'] in ENGINES:
        raise ValueError('A measured reference keeps the existing terms; it is not a fit')
    if not (checked.get('aa_reference') or {}).get('run_id'):
        raise ValueError('A reference-measured revision must record its AA reference')
    if not checked.get('reference_measurement'):
        raise ValueError('A reference-measured revision must record how the reference was measured')
    return _append_revision(record, mapping, checked, work=work)


def save(mapping, payload, *, expected_revision=None, work=None, overwrite=False) -> dict:
    """Append a revision and make it current, refusing a stale writer or a name another model holds.

    `expected_revision` is the optimistic check the panel needs and the reason revisions are numbered
    rather than replaced: two fits started from the same strip must not silently make the later one
    the only one.

    `work` is the directory the fit ran in. When it holds the AA reference's interaction histograms
    (`refine_bonded` writes them while fitting), they are copied beside the revision and hashed into it,
    so the baseline a later run's assessment scores against belongs to the model rather than to scratch.

    `overwrite` is the caller's explicit answer to a name another model holds: the record is replaced
    with this fit's revision 1 rather than the two models' revisions being mixed. It is never inferred,
    because it discards history that is recoverable only by fitting again.
    """
    existing = conflict(mapping)
    if existing and not overwrite:
        raise NameConflict(existing)
    record = empty_document(mapping) if existing else document(mapping)
    if expected_revision is not None and int(expected_revision) != record['revision']:
        raise ValueError('Parameterization changed; reload it before saving')
    checked = validate(payload)
    # `validate` still reads a stored transcription, because old records carry one; producing a new one here is the
    # seed path that is gone -- a CG run consumes the published reference directly.
    if checked['engine'] not in ENGINES:
        raise ValueError('A stored revision is fitted; a Martini 3 reference transcription is read-only')
    return _append_revision(record, mapping, checked, work=work)


def _find_revision(record, revision):
    for item in record.get('revisions') or []:
        if item.get('revision') == revision:
            return item
    raise KeyError(f'Unknown parameterization revision: {revision}')


def _number(text):
    value = float(text)
    return int(value) if value.is_integer() else value


def _validated_edits(topology, edits):
    """Check one request's term edits against the stored topology, with the value it is replacing.

    The function is read from the row, never taken from the caller: a parameter edit changes values, not the
    potential form. Constraints have their own range row and are editable; virtual sites have none and are refused
    by their own reading sentinel.
    """
    if not isinstance(edits, list) or len(edits) > 300:
        raise ValueError('terms must be a list of at most 300 edits')
    rows = {row['id']: row for row in parse_interactions(topology)}
    validated = {}
    for edit in edits:
        if not isinstance(edit, dict) or set(edit) != {'id', 'parameters'}:
            raise ValueError('Each edit needs id and parameters')
        term_id = edit['id']
        if not isinstance(term_id, str) or term_id in validated:
            raise ValueError(f'Duplicate or invalid term id: {term_id!r}')
        row = rows.get(term_id)
        if row is None:
            raise ValueError(f'No editable term {term_id} in this revision')
        kind = row['kind']
        if kind not in PARAMETER_RANGES:
            if kind.startswith('virtual_sites'):
                raise ValueError("A virtual site's parents are the mapping's; they are not editable")
            raise ValueError(f'{kind} terms are not editable')
        validated[term_id] = {'kind': kind, 'beads': list(row['beads']), 'indices': list(row['indices']),
                              'function': str(row['function']),
                              'before': [_number(value) for value in row['parameters']],
                              'parameters': validate_term(kind, row['function'], edit['parameters'])}
    return validated


_PIN_FORMS = ('spring', 'rigid')


def _pair_key(beads):
    return tuple(sorted(str(name) for name in beads))


def _validated_pin(entry):
    if not isinstance(entry, dict) or set(entry) != {'beads', 'form'}:
        raise ValueError('Each form pin needs beads and form')
    beads, form = entry.get('beads'), entry.get('form')
    if (not isinstance(beads, list) or len(beads) != 2
            or any(not isinstance(name, str) for name in beads) or len(set(beads)) != 2):
        raise ValueError('A form pin needs two distinct beads')
    if form not in _PIN_FORMS:
        raise ValueError('A pinned form must be "spring" or "rigid"')
    return {'beads': list(beads), 'form': form}


def _pin_operations(pins):
    if pins is None:
        return []
    if not isinstance(pins, list) or len(pins) > 300:
        raise ValueError('pins must be a list of at most 300 changes')
    operations = []
    for operation in pins:
        if not isinstance(operation, dict) or 'beads' not in operation or 'keep' not in operation:
            raise ValueError('Each pin change needs beads and keep')
        extra = set(operation) - {'beads', 'form', 'keep'}
        if extra:
            raise ValueError(f'Unknown pin change field: {sorted(extra)[0]}')
        beads, keep, form = operation['beads'], operation['keep'], operation.get('form')
        if (not isinstance(beads, list) or len(beads) != 2
                or any(not isinstance(name, str) for name in beads) or len(set(beads)) != 2):
            raise ValueError('A pin change needs two distinct beads')
        if not isinstance(keep, bool):
            raise ValueError('keep must be true or false')
        if keep and form not in _PIN_FORMS:
            raise ValueError('A pinned form must be "spring" or "rigid"')
        if not keep and form is not None and form not in _PIN_FORMS:
            raise ValueError('A pin form must be "spring" or "rigid"')
        operations.append((list(beads), keep, form))
    return operations


def _updated_pins(topology, existing, conversion_events, addition_events, operations, now):
    """Resolve the next pin state, its history events and every pin against the resulting active forms."""
    pins = {}
    for entry in existing or []:
        pin = _validated_pin(entry)
        key = _pair_key(pin['beads'])
        if key in pins:
            raise ValueError('This revision carries duplicate form pins')
        pins[key] = {'beads': sorted(pin['beads']), 'form': pin['form']}
    events = []
    for conversion in conversion_events:
        key = _pair_key(conversion['beads'])
        if key in pins and pins[key]['form'] != conversion['to']:
            pins[key] = {'beads': pins[key]['beads'], 'form': conversion['to']}
            events.append({'beads': pins[key]['beads'], 'form': conversion['to'], 'keep': True, 'at': now})
    for spec in addition_events:
        if spec.get('kind') != 'bond' or not spec.get('keep_form'):
            continue
        key = _pair_key(spec['beads'])
        pins[key] = {'beads': sorted(spec['beads']), 'form': spec['form']}
        events.append({'beads': pins[key]['beads'], 'form': spec['form'], 'keep': True, 'at': now})
    for beads, keep, form in _pin_operations(operations):
        key = _pair_key(beads)
        active = topology_edit.active_pair_form(topology, beads)
        if keep:
            if active != form:
                raise ValueError(f'{beads[0]} – {beads[1]} is currently {active}, not {form}; switch its form '
                                 'before pinning it')
            previous = pins.get(key)
            if previous is None or previous['form'] != form:
                pins[key] = {'beads': sorted(beads), 'form': form}
                events.append({'beads': pins[key]['beads'], 'form': form, 'keep': True, 'at': now})
        else:
            previous = pins.pop(key, None)
            if previous is not None:
                events.append({'beads': sorted(beads), 'form': previous['form'], 'keep': False, 'at': now})
    for percent in pins.values():
        active = topology_edit.active_pair_form(topology, percent['beads'])
        if active != percent['form']:
            raise ValueError(f'The pin for {percent["beads"][0]} – {percent["beads"][1]} says {percent["form"]}, '
                             f'but the pair is {active}')
    return [pins[key] for key in sorted(pins)], events


def _indices_match(kind, stored, wanted):
    if kind in topology_edit.PAIR_SECTIONS:
        return frozenset(stored) == frozenset(wanted)
    return tuple(stored) == tuple(wanted)


def _row_id_for(topology, kind, indices):
    found = [row['id'] for row in parse_interactions(topology)
             if row['kind'] == kind and _indices_match(kind, row['indices'], indices)]
    if len(found) != 1:
        raise ValueError('The rewritten topology did not identify the changed row uniquely')
    return found[0]


def _resolved_edit_id(topology, term_id, kind, indices):
    rows = parse_interactions(topology)
    by_id = {row['id']: row for row in rows}
    row = by_id.get(term_id)
    if row is not None and row['kind'] == kind and _indices_match(kind, row['indices'], indices):
        return term_id
    if kind == 'dihedrals':
        # Adding a dihedral appends at the end of its section, so an existing dihedral's id has not moved; a
        # duplicate row would make an id lookup ambiguous, which is why no other dihedral is ever renumbered here.
        found = [row['id'] for row in rows
                 if row['kind'] == kind and tuple(row['indices']) == tuple(indices)]
        if len(found) == 1:
            return found[0]
    return _row_id_for(topology, kind, indices)


def _merge_history(existing, entries):
    merged = {term['id']: term for term in existing or []
              if isinstance(term, dict) and isinstance(term.get('id'), str)}
    for entry in entries:
        merged[entry['id']] = entry
    return list(merged.values())


def _history_entries(topology, now, validated_edits, conversion_events, addition_events):
    entries = []
    for term_id, edit in validated_edits.items():
        target = _resolved_edit_id(topology, term_id, edit['kind'], edit['indices'])
        entries.append({'id': target, 'kind': edit['kind'], 'beads': list(edit['beads']),
                        'function': edit['function'], 'before': list(edit['before']),
                        'after': list(edit['parameters']), 'at': now})
    for event in conversion_events:
        target = _row_id_for(topology, event['section'], event['indices'])
        entries.append({'id': target, 'kind': event['section'], 'beads': list(event['beads']),
                        'function': '1', 'before': list(event['before']),
                        'after': list(event['parameters']), 'at': now})
    for spec in addition_events:
        target = _row_id_for(topology, spec['section'], spec['indices'])
        entries.append({'id': target, 'kind': spec['section'], 'beads': list(spec['beads']),
                        'function': str(spec.get('function', '1')), 'before': [],
                        'after': list(spec['parameters']), 'at': now})
    return entries


def _checked_pair_edit(validated_edits, conversion_events):
    converted = {frozenset(event['indices']) for event in conversion_events}
    for term_id, edit in validated_edits.items():
        if edit['kind'] in topology_edit.PAIR_SECTIONS and frozenset(edit['indices']) in converted:
            raise ValueError(f'Term {term_id} belongs to a pair being converted; put the final values in the '
                             'conversion instead')


def _changed_payload(topology, item, validated_edits, conversion_events, addition_events,
                     pins_operations, now):
    pins, pin_events = _updated_pins(topology, item.get('form_pins'), conversion_events, addition_events,
                                     pins_operations, now)
    entries = _history_entries(topology, now, validated_edits, conversion_events, addition_events)
    if not validated_edits and not conversion_events and not addition_events and not pin_events:
        raise ValueError('No parameter edits were given')
    histories = list(item.get('term_conversions') or [])
    for event in conversion_events:
        histories.append({'beads': list(event['beads']), 'from': event['from'], 'to': event['to'],
                          'before': list(event['before']), 'after': list(event['parameters']), 'at': now})
    return {
        'edited_terms': _merge_history(item.get('edited_terms'), entries),
        'form_pins': pins,
        'term_conversions': histories,
        'pin_edits': list(item.get('pin_edits') or []) + pin_events,
    }


def save_terms(mapping, *, mode, edits, conversions=None, pins=None, additions=None,
               revision=None, expected_revision=None, expected_sha256=None) -> dict:
    """Write edited terms, form switches, keep-form pins and added terms into a revision.

    ``mode='in_place'`` rewrites the *current* revision's topology and only that; the revision number and its fit
    provenance stay, its ``checks`` are cleared (they described the pre-edit terms), and ``edited_terms`` keeps the
    values it replaced. ``mode='new'`` clones the shown revision -- current or earlier -- with its engine, ensemble,
    AA reference, options and copies of its coordinate/distribution files, replaces the topology, clears the checks,
    appends it and makes it current; the source revision is untouched.

    Whether either write is allowed is ``edit_gate``'s answer: a fresh fit revision is editable but its first edit is
    Save as new, and a ``martini-reference`` transcription is read-only. Returns the stored record.
    """
    if mode not in ('in_place', 'new'):
        raise ValueError('mode must be "in_place" or "new"')
    if isinstance(expected_revision, bool) or not isinstance(expected_revision, int):
        raise ValueError('A revision number is required')
    record = document(mapping)
    if expected_revision != record['revision']:
        raise StaleRevision('This parameterization changed; reload it before saving')
    if not isinstance(expected_sha256, str) or not re.fullmatch(r'[a-f0-9]{64}', expected_sha256):
        raise ValueError('expected_sha256 is required to save a stored revision')
    if isinstance(revision, bool) or not isinstance(revision, int):
        raise ValueError('A revision number is required')
    item = _find_revision(record, revision)
    if revision_sha256(item) != expected_sha256:
        raise StaleRevision('This revision changed since it was read; reload it before saving')
    gate = edit_gate(item)
    if mode == 'in_place':
        current = (record.get('current') or {}).get('revision')
        if revision != current:
            raise Refused(f'Revision {revision} is not the current revision; Save in place writes the revision a '
                          'run consumes')
        if not gate['save_in_place']:
            raise Refused(gate['reason'])
    elif not gate['editable']:
        raise Refused(gate['reason'])
    edits = [] if edits is None else edits
    validated = _validated_edits(item['topology'], edits) if edits else {}
    rewritable = (rewrite_interactions(item['topology'], {term_id: edit['parameters']
                                                         for term_id, edit in validated.items()})
                  if validated else item['topology'])
    rewritten, conversion_events, addition_events = topology_edit.apply_changes(
        rewritable, conversions=conversions or [], additions=additions or [])
    _checked_pair_edit(validated, conversion_events)
    now = files.now_iso()
    changed = _changed_payload(rewritten, item, validated, conversion_events, addition_events, pins, now)
    if mode == 'in_place':
        updated = validate({**item, 'topology': rewritten, 'terms': term_counts({'topology': rewritten}),
                            'checks': {}, **changed})
        for key in ('form_pins', 'term_conversions', 'pin_edits'):
            if not updated.get(key):
                updated.pop(key, None)
        updated['sources'] = term_sources(updated, mapping)
        record['revisions'] = [updated if candidate.get('revision') == revision else candidate
                               for candidate in record['revisions']]
        record['current'] = next(candidate for candidate in record['revisions']
                                 if candidate.get('revision') == revision)
        record['updated_at'] = files.now_iso()
        files.atomic_json(_record_path(address(mapping)), record)
        return record
    payload = {key: item.get(key) for key in ('engine', 'engine_default_source', 'ensemble', 'aa_reference',
                                              'options', 'temperature_source', 'engine_terms', 'engine_command',
                                              'refinement', 'diagnostics', 'transcription',
                                              'reference_measurement') if key in item}
    payload.update(topology=rewritten, terms=term_counts({'topology': rewritten}), checks={},
                   base_revision=revision,
                   notes=list(item.get('notes') or []) + [f'cloned from revision {revision}; '
                                                          'its checks were not re-run'],
                   **changed)
    for key in ('form_pins', 'term_conversions', 'pin_edits'):
        if not payload.get(key):
            payload.pop(key, None)
    _append_revision(record, mapping, validate(payload), source=item)
    return record


def distributions(mapping, revision=None) -> dict | None:
    """The revision's recorded reference histograms as an absolute directory and a hashed file list, or None.

    None is an answer and not an error: a revision fitted before these were recorded, or by an engine that measured
    none, carries no baseline -- and a run that needs one has to say so rather than score against nothing.
    """
    item = get(mapping, revision)
    recorded = item.get('distributions')
    if not isinstance(recorded, dict) or not recorded.get('files'):
        return None
    directory = _recorded_directory(recorded)
    return {'directory': directory, 'files': recorded['files'], 'revision': item['revision']}


def make_current(mapping, revision) -> dict:
    """Point a mapping at an earlier revision without rewriting history."""
    record = document(mapping)
    item = get(mapping, revision)
    # Keep the high-water number before `revision` follows current: pointing back at revision 1 must not let the
    # next fit reuse revision 2 after that revision is deleted.
    record['revision_high_water'] = max([*_revision_numbers(record), item['revision']])
    record['current'] = item
    record['revision'] = item['revision']
    record['updated_at'] = files.now_iso()
    files.atomic_json(_record_path(address(mapping)), record)
    return item


# --- reading a revision: the terms, their sources, and what a run panel prints ----------------------


def _export_names(mapping):
    """Every mapping bead's export name, by bead order: the names a stored revision's topology uses.

    A revision names its beads `B01..` in bead order (virtual sites included) while a saved mapping keeps the
    editor's own names -- `S1A`, `TAIL1`. The source column is about the mapping's rings and overrides, so a
    mapping term is recognised under either spelling: old records written in the mapping's own names keep the
    reading they had, and a revision whose topology uses export names still finds the ring constraints and the
    overrides they came from.
    """
    return {bead.get('name'): f'B{index:02d}'
            for index, bead in enumerate(mapping.get('beads') or [], 1)
            if isinstance(bead, dict) and isinstance(bead.get('name'), str)}


def _override_keys(mapping):
    keys = set()
    exported = _export_names(mapping)
    for term in mapping.get('bonded_overrides') or []:
        if isinstance(term, dict) and isinstance(term.get('beads'), list):
            keys.add(canonical_term(term.get('section'), term['beads']))
            if all(name in exported for name in term['beads']):
                keys.add(canonical_term(term.get('section'), [exported[name] for name in term['beads']]))
    return keys


def _ring_pairs(mapping):
    exported = _export_names(mapping)
    pairs = set()
    for ring in mapping.get('rings') or []:
        names = ring.get('beads') or []
        for pair in itertools.combinations(names, 2):
            pairs.add(frozenset(pair))
            if all(name in exported for name in pair):
                pairs.add(frozenset(exported[name] for name in pair))
    return pairs


def annotated_topology(topology) -> str:
    """Return the topology with every uncommented bond, angle and dihedral labelled by its bead names.

    Fast-Forward groups interactions by the comment at the end of each row: a topology without them measures no
    bonded distributions (`ff_inter` finds no interaction to fit) and scores an empty interaction report
    (`ff_assess` finds no group). The automatic initial builder writes parameter rows without comments, so a
    measurement or an assessment of those terms needs this annotation. Rows that already carry a comment are left
    exactly as written; constraints, virtual sites and every other section are untouched. The label is the bead
    names from `[ atoms ]` joined with underscores, the convention the mapped draft topology already uses.
    """
    if not isinstance(topology, str):
        raise ValueError('A topology must be text')
    names = {}
    section = None
    lines = []
    for raw in topology.splitlines():
        body = raw.split(';', 1)[0].strip()
        if body.startswith('[') and ']' in body:
            section = body[1:body.index(']')].strip().lower()
            lines.append(raw)
            continue
        if section == 'atoms' and body:
            fields = body.split()
            if len(fields) >= 5:
                try:
                    names[int(fields[0])] = fields[4]
                except ValueError:
                    pass
            lines.append(raw)
            continue
        arity = FLEXIBLE_WIDTHS.get(section)
        if arity and body and not body.startswith(('#', '[')) and ';' not in raw:
            fields = body.split()
            if len(fields) >= arity + 1:
                try:
                    beads = [names.get(int(value)) for value in fields[:arity]]
                except ValueError:
                    beads = []
                if all(beads):
                    raw = f'{raw.rstrip()} ; ' + '_'.join(beads)
        lines.append(raw)
    return '\n'.join(lines) + ('\n' if topology.endswith('\n') else '')


def term_sources(revision, mapping) -> list:
    """One row per term of a stored topology, saying where that term came from.

    The panel's `source` column, and the reason it exists: a hand-edited row has to be visible as
    one. Three answers are computed rather than declared -- a ring constraint is the mapping's (its
    length is the AA reference's own mean, dilated), a pair the mapping overrides is a manual edit,
    and a term the automatic draft had no reference for is geometry, which its own provenance
    already says. Everything else is the engine's.
    """
    engine = revision.get('engine')
    fallback = revision.get('engine_default_source') or ENGINE_SOURCES.get(engine, engine)
    reported = {}
    for term in revision.get('engine_terms') or []:
        if isinstance(term, dict) and isinstance(term.get('beads'), list):
            provenance = term.get('provenance') or {}
            reported[canonical_term(term.get('kind'), term['beads'])] = bool(provenance.get('fallback'))
    # A hand-edited term is recorded by the revision itself, not by the mapping: the edit rewrote the stored
    # topology, so its ids are what the row is read from. This is checked before the mapping-override and geometry
    # fallbacks, because those describe where the *fitted* term came from, not the value now stored.
    edited_ids = {term.get('id') for term in revision.get('edited_terms') or []
                  if isinstance(term, dict) and isinstance(term.get('id'), str)}
    override_keys, ring_pairs = _override_keys(mapping), _ring_pairs(mapping)
    rows = []
    for row in parse_interactions(revision.get('topology')):
        kind, beads = row['kind'], row['beads']
        if kind.startswith('virtual_sites'):
            # A site's parents are the mapping's, both for a ring centre and for a frame's 3out site.
            source = MAPPING_SOURCE
        elif row['id'] in edited_ids:
            # Before the ring check: a constraint's length is the mapping's *until* a reader edits it, and from then
            # on the revision's hand edit is what the stored number came from.
            source = MANUAL_SOURCE
        elif kind == 'constraints' and frozenset(beads) in ring_pairs:
            source = MAPPING_SOURCE
        elif canonical_term(kind, beads) in override_keys:
            source = MANUAL_SOURCE
        elif reported.get(canonical_term(kind, beads)):
            source = GEOMETRY_SOURCE
        else:
            source = fallback
        rows.append({'id': row['id'], 'kind': kind, 'beads': beads, 'source': source})
    return rows


def term_counts(revision) -> dict:
    """How many terms of each kind a revision's topology carries, for a one-line result box."""
    counts = {}
    for row in parse_interactions(revision.get('topology')):
        counts[row['kind']] = counts.get(row['kind'], 0) + 1
    return counts


def total_terms(revision) -> int:
    """The count a panel prints as '34 terms': the fitted interactions, not the atom list."""
    counts = term_counts(revision)
    return sum(values for kind, values in counts.items() if not kind.startswith('virtual_sites'))


def edit_gate(revision) -> dict:
    """Whether a revision's terms may be edited, and whether Save in place may write it.

    The one rule for bonded editability, derived from the stored revision at read time and never persisted, so a
    revision's digest names its terms and not this answer. A fit's own revision (``fast-forward`` or ``bartender``)
    is editable in the table, but its first edit is Save as new: Save in place rewrites the revision a run consumes,
    and only hand edits say a person has looked at the fit. An initial revision is also edited only as a new
    revision, so the automatic record stays as built. ``edited_terms`` is the one marker of hand edits -- a
    mapping's ``bonded_overrides`` are the mapping's property, not this revision's. A ``martini-reference``
    transcription is read-only whatever it carries, because nothing fitted it.
    """
    revision = revision or {}
    if revision.get('engine') == TRANSCRIPTION_SOURCE:
        return {'editable': False, 'save_in_place': False,
                'reason': 'a Martini 3 reference transcription is read-only'}
    if revision.get('engine') == INITIAL_SOURCE:
        return {'editable': True, 'save_in_place': False,
                'reason': 'an automatic initial parameterization is saved as a new revision'}
    if revision.get('engine') == MANUAL_SOURCE:
        return {'editable': True, 'save_in_place': False,
                'reason': 'a manual parameterization is saved as a new revision'}
    if revision.get('edited_terms') or revision.get('pin_edits'):
        return {'editable': True, 'save_in_place': True, 'reason': ''}
    return {'editable': True, 'save_in_place': False,
            'reason': f'fitted by {revision.get("engine")}; Save as new to edit it'}


def view(record) -> dict:
    """The shape a panel renders about a stored record: one for both honest states (D5).

    A record with no revisions answers `parameterized: False` and the sentence the run panel shows in
    place of the terms; the run then fits in stage 3 and records that it did. Nothing here raises for
    an absent record, because absence is a state and not a fault -- and a hash-addressed reader (the
    the display selector, a run's manifest) can produce this without holding the mapping.
    """
    revision = (record or {}).get('current')
    if not revision:
        # `terms: None` and not `0`: this model carries no parameterization, and a count of zero would
        # read as a parameterization of nothing rather than as the absence of one.
        return {'parameterized': False, 'revision': None, 'engine': None, 'engine_label': None,
                'terms': None, 'torsion_model': None, 'checks': [], 'aa_reference': None,
                'revision_sha256': None, 'name': (record or {}).get('name'),
                'mapping_hash': (record or {}).get('mapping_hash'),
                'mapping_content_hash': (record or {}).get('mapping_content_hash'),
                'parameters_editable': False, 'save_in_place': False,
                'save_in_place_reason': 'this model carries no parameterization', 'revisions': []}
    gate = edit_gate(revision)
    return {'parameterized': True, 'revision': revision['revision'], 'engine': revision['engine'],
            'engine_label': ENGINE_LABELS.get(revision['engine']), 'terms': total_terms(revision),
            'torsion_model': (revision.get('options') or {}).get('torsion_model'),
            'checks': sorted((revision.get('checks') or {}).keys()),
            'aa_reference': revision.get('aa_reference'), 'revision_sha256': revision_sha256(revision),
            'created_at': revision.get('created_at'), 'name': (record or {}).get('name'),
            'mapping_hash': revision.get('mapping_hash') or (record or {}).get('mapping_hash'),
            'mapping_content_hash': revision.get('mapping_content_hash') or (record or {}).get('mapping_content_hash'),
            'parameters_editable': gate['editable'], 'save_in_place': gate['save_in_place'],
            'save_in_place_reason': gate['reason'],
            'revisions': [item.get('revision') for item in record.get('revisions') or []]}


def summary(mapping) -> dict:
    """`view` for a caller that holds the mapping rather than a stored record."""
    return view(document(mapping))


def published() -> list:
    """The engines as JSON-safe dicts, for the panel's select.

    One home for the vocabulary, so a fourth engine is one edit here and the panel cannot invent one or
    render a name the job would refuse. `needs_reference` is what decides whether the panel's AA-reference
    picker is required.
    """
    # Every engine left fits to an ensemble, so `needs_reference` is true for each of them. The key stays because
    # it is the panel's contract (`/engines` is what makes the AA-reference picker required), and a caller that reads
    # it should not have to know how many engines there are.
    return [{'value': name, 'label': ENGINE_LABELS[name], 'needs_reference': True} for name in ENGINES]


def revision_sha256(revision) -> str:
    """The digest of a revision as stored, so a run can name the exact terms it consumed.

    Taken over the stored fields with `created_at` removed: the digest names the terms, not the moment
    they were written, so the same fit re-saved answers the same and a run's record of what it consumed
    cannot change under it.
    """
    return mappings.canonical_sha256({key: value for key, value in revision.items() if key != 'created_at'})


def describe(revision) -> str:
    """D5's first honest sentence: this model is parameterized, and by what."""
    options = revision.get('options') or {}
    reference = revision.get('aa_reference') or {}
    engine = revision['engine']
    if engine == TRANSCRIPTION_SOURCE:
        transcription = revision.get('transcription') or {}
        inherited = (f"; AA source {reference.get('run_id')} inherited for a run, not fitted against"
                     if reference.get('run_id') else '; no AA source recorded')
        return (f"transcribed from the published Martini 3 reference {transcription.get('entry') or 'unknown'}"
                f"{inherited}, revision {revision['revision']}, hash {revision_sha256(revision)[:12]},"
                f" torsion model {options.get('torsion_model')}")
    measured = revision.get('reference_measurement') or {}
    measured_sentence = (f"; AA reference {reference.get('run_id')} was measured for comparison and its"
                         f" histograms recorded, with these terms unchanged"
                         if measured and reference.get('run_id') else '')
    if engine == INITIAL_SOURCE:
        builder = revision.get('builder_version')
        label = f' (builder v{builder})' if builder else ''
        read = (measured_sentence if measured
                else '; nothing was fitted and no AA reference was read')
        return (f"an automatic initial parameterization{label} from the mapping's beads and the published Martini 3"
                f" defaults, with mapped geometry where no published term exists{read}, revision {revision['revision']},"
                f" hash {revision_sha256(revision)[:12]}, torsion model {options.get('torsion_model')}")
    if engine == MANUAL_SOURCE:
        base = revision.get('base_revision')
        origin = f' from revision {base}' if base is not None else ''
        edited = len(revision.get('edited_terms') or [])
        return (f"a manual parameterization{origin} saved as a new revision with {edited} edited term(s); nothing"
                f" was fitted{measured_sentence}, revision {revision['revision']},"
                f" hash {revision_sha256(revision)[:12]}, torsion model {options.get('torsion_model')}")
    return (f"fitted with {ENGINE_LABELS.get(engine, engine)}"
            f" against {reference.get('run_id') or 'no AA reference'}, revision {revision['revision']},"
            f" hash {revision_sha256(revision)[:12]}, torsion model {options.get('torsion_model')}")
