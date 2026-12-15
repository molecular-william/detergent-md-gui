"""The compare-runs assembly: one row per run, and the one place comparability is decided.

The page draws a comparison from records the analysis already published; this module turns a run's manifest, its
newest `assessment.json` and that published record into the row the page reads, and marks the rows that cannot be
compared on equal terms. It is pure over dicts and paths, so the rules can be tested without a Flask app or a run.

Two kinds of mismatch matter, and both are stated in words rather than dropped:

* the run was measured differently (a different contact cutoff, water cutoff or RDF bin, an older record whose
  contact rows counted bead pairs instead of molecules, or a different production leg), so its number cannot sit in
  the same ranking as the others;
* the run has no published record at all, which is not zero and not missing data to be filled in.
"""
from __future__ import annotations

import math
from pathlib import Path

from dashboard import files
from detergent_pdc.analysis.runs import structure

#: The most runs one pinned comparison accepts: it stages each selected run's own record, so its bound is runs. The
#: Compare page draws per **ensemble**, and its bounds are the two below.
MAX_RUNS = 12

#: The most ensembles the Compare page draws: one summary row, one bar group, one RDF panel and one point per
#: ensemble, so a larger selection is unreadable before it is slow. The page and the route pair this with the run
#: bound below, so neither a tick nor a request can name a selection the other would refuse.
MAX_ENSEMBLES = 12

#: The most member runs one Compare page selection accepts: every member's record travels in the answer (each carries
#: its curves), so twelve seed families of five -- the default replica count -- fit, and a family of twenty at the
#: ensemble bound does not.
MAX_SELECTION_RUNS = 60

#: The threshold fields compared across runs, in the order a reason sentence names them: `(key, label)`.
THRESHOLDS = (
    ('contact_nm', 'contact cutoff'),
    ('water_cutoff_nm', 'water cutoff'),
    ('rdf_bin_nm', 'RDF bin'),
    ('rdf_rmax_nm', 'RDF r_max'),
)

#: The fields whose disagreement makes two runs incomparable. `rdf_rmax_nm` is deliberately absent: it is derived from
#: the run's own box (half the shortest edge), so two runs in different boxes differ there even when every measurement
#: choice agrees -- measured on DDM 6.3186 nm against OG 6.3927 nm, which would flag a real comparison on the box
#: alone. The row still states the run's own limit, and a drawn curve is clipped to the selection's common r_max.
AGREEMENT = tuple(entry for entry in THRESHOLDS if entry[0] != 'rdf_rmax_nm')

#: The value a contact group without a `unit` states: the record predates the molecule-count rows, so its number is
#: a bead-pair count and cannot sit beside a molecule count.
LEGACY_UNIT = 'bead pairs'

#: The rows each agreement threshold applies to: `contact_nm` sizes the protein rows, `water_cutoff_nm` the water rows,
#: and the RDF bin every record's curves. A run that measures no protein rows cannot be made incomparable on the protein
#: cutoff -- the comparison draws nothing there -- so the scope is checked before a difference is reported.
THRESHOLD_SCOPE = {'contact_nm': 'protein', 'water_cutoff_nm': 'water', 'rdf_bin_nm': None}


def newest_assessment(run_dir):
    """The run's own newest `stages/*/assessment.json`, or `None` for a run that wrote none."""
    found = sorted(Path(run_dir).glob('stages/*/assessment.json'), key=lambda path: path.stat().st_mtime)
    return files.read_json(found[-1]) if found else None


# ------------------------------------------------------------------------------------------------------------------
# One row


def row(run_id, label, manifest, assessment, record, attempt, energy=None, energy_attempt=None,
        seed_run_id=None, dynamics=None, dynamics_attempt=None):
    """The contract's row for one run: its own names, thresholds and recorded summaries, honest nulls if not.

    The attempts are separate because a run can hold a published structure analysis and an older, or no,
    interaction-energy or protein-dynamics one; the page states each rather than implying the same attempt answered
    all of them.

    `seed_run_id` is the seed a replica was started from (absent on an ordinary run or on the seed itself). The
    `family_key` it implies is the ensemble's identity: `seed:<id>` for a family, `run:<id>` for one run alone.
    `replica_index` is the run's own family index, for ordering a convergence matrix; `dynamics` is the run's newest
    `pdc-dynamics` record, trimmed here to the summaries the page reads.
    """
    criterion = _criterion(manifest, assessment)
    protein = str((manifest or {}).get('protein') or '').strip()
    record = record or {}
    seed = str(seed_run_id) if seed_run_id else None
    return {
        'run': str(run_id),
        'label': str(label or run_id),
        'seed_run_id': seed,
        'family_key': f'seed:{seed}' if seed else f'run:{run_id}',
        'replica_index': _integer(manifest_field(manifest, 'replica_index')),
        'detergent': criterion['detergent_residue'],
        'aggregation_number': criterion['aggregation_number'],
        'protein': Path(protein).stem if protein else '',
        'leg': _leg(record.get('leg')),
        'attempt': str(attempt) if attempt else None,
        'frames': _frames(record),
        'thresholds': _thresholds(record),
        'contacts': {'groups': _groups(record)},
        'rdf': _rdf(record),
        'energy': _energy(energy, energy_attempt),
        'sasa': _sasa(record),
        'shape': _shape(record),
        'aggregation': _aggregation(record),
        'dynamics': _dynamics(dynamics, dynamics_attempt),
    }


def _criterion(manifest, assessment):
    """The values the analysis used (`structure._criterion`), or the manifest's own settings when it refuses.

    `_criterion` refuses a run that records no detergent residue. That is a run this page must still list -- a
    comparison that hides it looks like missing data -- so the settings answer instead and the fields it cannot
    supply stay `None` rather than being guessed.
    """
    try:
        return structure._criterion(manifest or {}, assessment)
    except ValueError:
        settings = (manifest or {}).get('settings') or {}
        model = settings.get('detergent_model') or {}
        aggregation = settings.get('aggregation_number')
        return {'detergent_residue': model.get('residue') or None,
                'tail_beads': [str(name) for name in settings.get('tail_beads') or []],
                'contact_nm': settings.get('contact_nm'),
                'aggregation_number': int(aggregation) if aggregation else None,
                'protein_present': bool(str((manifest or {}).get('protein') or '').strip())}


def _leg(leg):
    """The record's leg as `{name, stage}`, or `None` when the record predates the field."""
    if not isinstance(leg, dict) or not leg:
        return None
    name = leg.get('name')
    stage = leg.get('stage_directory') or leg.get('stage')
    if not name and not stage:
        return None
    return {'name': name, 'stage': stage}


def manifest_field(manifest, key):
    """One family field: the manifest's top level first, then the run's `settings`.

    The run model states a replica's family fields beside its id and status; the engine may instead persist them as
    settings, and a reader that only looked in one place would find no family at all. `None` and `''` both mean
    absent, so a field that was never set is not mistaken for a value.
    """
    manifest = manifest if isinstance(manifest, dict) else {}
    value = manifest.get(key)
    if value in (None, ''):
        settings = manifest.get('settings')
        value = settings.get(key) if isinstance(settings, dict) else None
    return None if value == '' else value


def _integer(value):
    """A whole number as recorded, or `None` when it is absent, not a number, or not integral."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number != int(number):
        return None
    return int(number)


def _finite(value):
    """A recorded number, or `None` when it is absent or not finite: a NaN is not a measurement."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _frames(record):
    sampling = record.get('sampling') if isinstance(record.get('sampling'), dict) else {}
    return _integer(sampling.get('frames_sampled'))


def _thresholds(record):
    values = record.get('thresholds') or {}
    if not values:
        return None
    return {key: values.get(key) for key, _label in THRESHOLDS}


def _groups(record):
    """The contact rows the page draws: first/second/unit/mean/sem, never the per-frame series."""
    return [{'first': group.get('first'), 'second': group.get('second'), 'unit': group.get('unit'),
             'mean': group.get('mean'), 'sem': group.get('sem')}
            for group in (record.get('contacts') or {}).get('groups') or []]


def _rdf(record):
    """Every published RDF row with its arrays: the page overlays curves across runs, so the arrays travel.

    The labels fall back to the pair's own ids, exactly as the run's analysis does for a record that predates them.
    """
    return [{'first': entry.get('first'), 'second': entry.get('second'),
             'first_label': entry.get('first_label') or entry.get('first'),
             'second_label': entry.get('second_label') or entry.get('second'),
             'r_nm': list(entry.get('r_nm') or []), 'g': list(entry.get('g') or [])}
            for entry in record.get('rdf') or []]


def _energy(record, attempt):
    """The interaction-energy record's pair rows, or None when the run has never published one.

    A run without one is not an error and not a comparability flag: the page plots the runs that have a value and
    names the rest. The pair fields are copied as the producer writes them, a missing one staying None.
    """
    if not record:
        return None
    return {'attempt': str(attempt) if attempt else None,
            'pairs': [{'label': pair.get('label'), 'first': pair.get('first'), 'second': pair.get('second'),
                       'lj_sr_mean_kj_mol': pair.get('lj_sr_mean_kj_mol'),
                       'lj_sr_sem_kj_mol': pair.get('lj_sr_sem_kj_mol'),
                       'coul_sr_mean_kj_mol': pair.get('coul_sr_mean_kj_mol'),
                       'coul_sr_sem_kj_mol': pair.get('coul_sr_sem_kj_mol'),
                       'total_mean_kj_mol': pair.get('total_mean_kj_mol'),
                       'total_sem_kj_mol': pair.get('total_sem_kj_mol')}
                      for pair in record.get('pairs') or []]}


def _summary(block):
    """A recorded `{mean, sem}` pair, or None when the record states no block."""
    if not isinstance(block, dict):
        return None
    return {'mean': block.get('mean'), 'sem': block.get('sem')}


def _sasa(record):
    """The protein surface's recorded summaries: the record already carries them (block SEM), so nothing is recomputed."""
    sasa = record.get('sasa')
    if not isinstance(sasa, dict):
        return None
    parts = {key: _summary(sasa.get(key)) for key in ('hydrophilic', 'hydrophobic')}
    return parts if any(parts.values()) else None


def _shape(record):
    """The shape summaries, with the record's own `asphericity_nm2` key read as the row's `asphericity`."""
    shape = record.get('shape_nm')
    if not isinstance(shape, dict):
        return None
    result = {'rg': _summary(shape.get('rg')),
              'asphericity': _summary(shape.get('asphericity_nm2')),
              'relative_shape_anisotropy': _summary(shape.get('relative_shape_anisotropy'))}
    # The record names what its radius of gyration is measured over ("every detergent bead in the sample"); the page
    # states that rather than calling it the micelle's or the protein's. Absent, not null, when the record is silent.
    if shape.get('subject'):
        result['subject'] = shape['subject']
    return result


def _aggregation(record):
    """The aggregated micelle numbers the run recorded, or None when the record has none."""
    aggregation = record.get('aggregation')
    if not isinstance(aggregation, dict):
        return None
    return {'largest_mean': aggregation.get('largest_mean'),
            'cluster_count_mean': aggregation.get('cluster_count_mean'),
            'free_mean': aggregation.get('free_mean')}


def _spread(block):
    """A protein-dynamics `{mean, max}` pair, or None when the record states no block.

    The per-frame series stays in the record: the page's readout needs the two summaries, and the figure producer
    reads the full record from the route, never this row.
    """
    if not isinstance(block, dict):
        return None
    return {'mean': _finite(block.get('mean')), 'max': _finite(block.get('max'))}


def _pca(block):
    """The published PCA shares and component count, or None; the loadings stay in the full record."""
    if not isinstance(block, dict):
        return None
    fraction, cumulative = block.get('fraction'), block.get('cumulative')
    return {'components': _integer(block.get('components')),
            'fraction': [_finite(value) for value in fraction] if isinstance(fraction, list) else [],
            'cumulative': [_finite(value) for value in cumulative] if isinstance(cumulative, list) else []}


def _mobility(block):
    """The published mobility block trimmed to the names and the three numbers the page reads.

    The per-frame positions stay in the full record: the figure producer reads the record from the route, never this
    row. A block that is not an object is absent, and a molecule's missing number stays null.
    """
    if not isinstance(block, dict):
        return None
    molecules = block.get('molecules')
    if not isinstance(molecules, list):
        return None
    entries = []
    for molecule in molecules:
        if not isinstance(molecule, dict):
            continue
        entries.append({'name': str(molecule.get('name') or ''),
                        'bead': str(molecule.get('bead') or ''),
                        'mean_distance_nm': _finite(molecule.get('mean_distance_nm')),
                        'max_distance_nm': _finite(molecule.get('max_distance_nm')),
                        'contact_share': _finite(molecule.get('contact_share'))})
    return {'seed': _integer(block.get('seed')), 'available': _integer(block.get('available')),
            'molecules': entries}


def _dynamics(record, attempt):
    """The published `pdc-dynamics` record trimmed to the block the page reads, or None when there is none.

    The GET answer carries this block only: no RMSD series, no loadings, no reference coordinates and no mobility
    positions. The figure producer gets the full record from the route instead, because the convergence and mobility
    views need what the page deliberately drops. A record that is not an object is absent, not an error, and a key
    the record omits stays present with a null value.
    """
    if not isinstance(record, dict):
        return None
    leg = _leg(record.get('leg')) or {}
    subject = record.get('subject') if isinstance(record.get('subject'), dict) else {}
    return {
        'attempt': str(attempt) if attempt else None,
        'published': True,
        'leg': {'name': leg.get('name'), 'stage': leg.get('stage')},
        'frames': _frames(record),
        'atoms': _integer(subject.get('atoms')),
        'residues': _integer(subject.get('residues')),
        'protein_present': bool(record.get('protein_present')),
        'rmsd_nm': _spread(record.get('rmsd_nm')),
        'rmsf_nm': _spread(record.get('rmsf_nm')),
        'pca': _pca(record.get('pca')),
        'mobility': _mobility(record.get('mobility')),
    }


# ------------------------------------------------------------------------------------------------------------------
# Ensembles


def groups(rows, seed_labels=None):
    """The selected rows as seed families, in the order their first member was selected.

    A replica names its seed (`seed_run_id`), so every selected replica of that seed is one entry. A run with no
    seed is an entry of one. Only the selected runs are members: an unselected replica of a listed seed is not
    pulled into the comparison behind the reader's back.

    The label names the detergent and the seed. `seed_labels` is the route's own name for a seed id (the seed job's
    label); failing that, a selected member that is the seed names it, and failing that the seed id stands in.
    """
    order, members = [], {}
    for row in rows:
        key = row.get('family_key')
        if not key:
            seed = row.get('seed_run_id')
            key = f'seed:{seed}' if seed else f'run:{row.get("run")}'
        if key not in members:
            members[key] = []
            order.append(key)
        members[key].append(row)
    labels = seed_labels or {}
    result = []
    for key in order:
        family = members[key]
        seed_run_id = next((str(row['seed_run_id']) for row in family if row.get('seed_run_id')), None)
        detergent = next((row['detergent'] for row in family if row.get('detergent')), None)
        result.append({'key': key, 'seed_run_id': seed_run_id, 'detergent': detergent,
                       'label': _group_label(family, seed_run_id, detergent, labels),
                       'member_ids': [str(row.get('run')) for row in family], 'n': len(family)})
    return result


def _group_label(family, seed_run_id, detergent, labels):
    """`<detergent> · seed <seed label or id>` for a family; the run's own label for an entry of one."""
    if not seed_run_id:
        first = family[0]
        return str(first.get('label') or first.get('run'))
    seed_label = (str(labels.get(seed_run_id)) if labels.get(seed_run_id)
                  else next((str(row.get('label')) for row in family
                             if str(row.get('run')) == seed_run_id and row.get('label')), seed_run_id))
    return f'{detergent} · seed {seed_label}' if detergent else f'seed {seed_label}'


def mean_sd(values):
    """A group's mean and **sample** standard deviation (`ddof=1`): one value has no SD, so it is `None`, not 0.

    Non-finite numbers and non-numbers are not measurements and are skipped; an empty list has no mean at all.
    """
    numbers = []
    for value in values or []:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        value = float(value)
        if math.isfinite(value):
            numbers.append(value)
    if not numbers:
        return {'mean': None, 'sd': None, 'n': 0}
    mean = sum(numbers) / len(numbers)
    sd = math.sqrt(sum((value - mean) ** 2 for value in numbers) / (len(numbers) - 1)) if len(numbers) > 1 else None
    return {'mean': mean, 'sd': sd, 'n': len(numbers)}


# ------------------------------------------------------------------------------------------------------------------
# Comparability


def comparability(rows):
    """Mark every row that cannot be compared with the selection, and say why in the row itself.

    The first row with a published record is the reference: a row whose cutoffs, contact unit or production leg
    differs from it is flagged with the field and both values. A row with no record is flagged with that sentence.
    One selected run is comparable to itself.
    """
    published = [row for row in rows if row.get('attempt')]
    reference = published[0] if published else None
    for entry in rows:
        reasons = []
        if not entry.get('attempt'):
            reasons.append('no published pdc-structure analysis')
        elif reference is not None and entry is not reference:
            reasons.extend(_threshold_reasons(entry, reference))
            reasons.extend(_unit_reasons(entry, reference))
            reasons.extend(_leg_reasons(entry, reference))
        entry['comparability'] = {'ok': not reasons, 'reasons': reasons}
    return rows


def _threshold_reasons(entry, reference):
    mine, theirs = entry.get('thresholds') or {}, reference.get('thresholds') or {}
    reasons = []
    for key, label in AGREEMENT:
        if mine.get(key) == theirs.get(key):
            continue
        scope = THRESHOLD_SCOPE.get(key)
        if scope and not (_measures(entry, scope) and _measures(reference, scope)):
            continue
        reasons.append(f'{label} {_number(mine.get(key))} nm differs from {_number(theirs.get(key))} nm')
    return reasons


def _measures(entry, first):
    """Whether the row reports a contact mean for that side: a micelle-only run has protein rows with null means."""
    return any(group.get('first') == first and group.get('mean') is not None
               for group in (entry.get('contacts') or {}).get('groups') or [])


def _unit_reasons(entry, reference):
    mine, theirs = _units(entry), _units(reference)
    if not mine or not theirs or mine == theirs:
        return []
    if LEGACY_UNIT in mine and 'molecules' in theirs:
        return ['contact unit is bead pairs (older analysis) while the others count molecules']
    return [f"contact unit {'/'.join(sorted(mine))} differs from {'/'.join(sorted(theirs))}"]


def _units(entry):
    """The unit the row's measured protein contact rows state, a missing one read as the legacy bead-pair count.

    Water rows are bead pairs in every record, so including them made the reason say "bead pairs/molecules" for a
    record that was merely missing the molecule-count change. A row with no measured protein contact has no unit to
    compare: a micelle-only run draws no protein bar, so it cannot be incomparable by unit.
    """
    groups = (entry.get('contacts') or {}).get('groups') or []
    return {str(group.get('unit') or LEGACY_UNIT) for group in groups
            if group.get('first') == 'protein' and group.get('mean') is not None}


def _leg_reasons(entry, reference):
    mine = (entry.get('leg') or {}).get('name')
    theirs = (reference.get('leg') or {}).get('name')
    if mine == theirs:
        return []
    return [f'production leg {mine or "not recorded"} differs from {theirs or "not recorded"}']


def _number(value):
    """A cutoff as a person reads it: `0.6`, not `0.6000000000000001`."""
    if isinstance(value, (int, float)):
        return f'{value:g}'
    return 'not recorded'
