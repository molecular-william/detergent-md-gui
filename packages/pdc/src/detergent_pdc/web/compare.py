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

import json
from pathlib import Path

from detergent_pdc.analysis.runs import structure

#: The most runs one comparison accepts: the page draws grouped bars, so a larger selection is unreadable before it
#: is slow. The route and the page read it from here so the two cannot disagree.
MAX_RUNS = 12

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


def read_json(path):
    """A JSON file beside the run, or `None` when it is absent or unreadable: a missing record is a state, not an error."""
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None


def newest_assessment(run_dir):
    """The run's own newest `stages/*/assessment.json`, or `None` for a run that wrote none."""
    found = sorted(Path(run_dir).glob('stages/*/assessment.json'), key=lambda path: path.stat().st_mtime)
    return read_json(found[-1]) if found else None


# ------------------------------------------------------------------------------------------------------------------
# One row


def row(run_id, label, manifest, assessment, record, attempt, energy=None, energy_attempt=None):
    """The contract's row for one run: its own names, thresholds and recorded summaries, honest nulls if not.

    The two attempts are separate because a run can hold a published structure analysis and an older, or no,
    interaction-energy one; the page states each rather than implying the same attempt answered both.
    """
    criterion = _criterion(manifest, assessment)
    protein = str((manifest or {}).get('protein') or '').strip()
    record = record or {}
    return {
        'run': str(run_id),
        'label': str(label or run_id),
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


def _frames(record):
    sampling = record.get('sampling') or {}
    frames = sampling.get('frames_sampled')
    return int(frames) if isinstance(frames, (int, float)) else None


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
