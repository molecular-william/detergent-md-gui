"""The Optimisation panel's read-only join: revisions, verification runs and published distributions.

A round is one revision plus a CG run that consumed it. This module does not run anything and does not
measure a trajectory: it reads the terms of the revision's topology (constraints included, so the panel can
edit their lengths), finds the run's already-published `mapping-consistency` and `ff-interactions` records,
and puts their per-term numbers beside each sampled term. A missing record is a state, not an error.

Two readings are kept apart on purpose. For bonds and angles the centre and width come from the
mapping comparison's measured mean and standard deviation. For a dihedral the arithmetic mean is not a
centre at all -- +179 and -179 are two degrees apart -- so its centre is a circular mean of the published
histogram, its width is the mean peak width at half height, and its peak pattern is read from the same
histogram. The scores (overlap, Wasserstein, Hellinger) rank terms and track rounds; the reading hints
describe a shape and never choose a parameter, a tick or a stopping point.
"""
from __future__ import annotations

import math

import numpy as np
from dashboard.models.bonded import parse_interactions

#: The kinds the panel lists. Constraints are fixed geometry: they are editable rows but not part of this
#: comparison, so the mapping and Fast-Forward indexes read only the sampled kinds beside them.
LISTED_KINDS = ('constraints', 'bonds', 'angles', 'dihedrals')
SAMPLED_KINDS = ('bonds', 'angles', 'dihedrals')

#: Descriptive bands for the reading chips. These are presentation labels, not a pass mark or a stop rule.
WIDTH_BAND = (0.85, 1.15)
SHIFT_SIGMA = 2.0
PEAK_SHIFT_DEG = 5.0
PEAK_FRACTION = 0.25


def _section(kind):
    """The analysis section name as the panel's kind name (`proper-dihedrals` is still a dihedral)."""
    return 'dihedrals' if kind == 'proper-dihedrals' else kind


def _atom_key(kind, atoms):
    values = tuple(int(value) for value in atoms)
    return (kind, tuple(sorted(values)) if kind == 'bonds' else values)


def _bead_key(kind, beads):
    values = tuple(str(value) for value in beads)
    return (kind, tuple(sorted(values)) if kind == 'bonds' else values)


def revision_terms(revision):
    """The listed terms of a revision, in topology order, with their zero-based atom indices.

    `parse_interactions` names every term by its topology atom names and also keeps the raw (one-based)
    indices. Those indices are the join to the mapping comparison; the names are the join to
    `ff-interactions`. Constraints are listed so the panel can edit their lengths; virtual sites and
    impropers are excluded by the kind filter above.

    Fast-Forward writes a fitted bond above the constraints threshold in both branches of the topology:
    a spring under `#ifdef FLEXIBLE` and a rigid constraint under `#ifndef FLEXIBLE`. The CG runs define
    neither, so the constraint is what acts. A bond carrying that twin still reports it as `constraint`
    with the active row's id and parameters; the constraint row is the one that edits that length.
    """
    parsed = parse_interactions((revision or {}).get('topology') or '')
    constraints = {}
    for row in parsed:
        beads = row.get('beads') or []
        if row.get('kind') == 'constraints' and len(beads) == 2:
            constraints[frozenset(beads)] = row
    rows = []
    for row in parsed:
        kind = row.get('kind')
        if kind not in LISTED_KINDS:
            continue
        try:
            atoms = tuple(int(index) - 1 for index in (row.get('indices') or []))
        except (TypeError, ValueError):
            continue
        item = {
            'id': row.get('id'),
            'kind': kind,
            'beads': list(row.get('beads') or []),
            'atoms': list(atoms),
            'function': str(row.get('function') or ''),
            'parameters': list(row.get('parameters') or []),
        }
        if kind == 'bonds':
            constraint = constraints.get(frozenset(item['beads']))
            if constraint is not None:
                item['constraint'] = {
                    'id': constraint.get('id'),
                    'kind': 'constraints',
                    'parameters': list(constraint.get('parameters') or []),
                }
        rows.append(item)
    return rows


def _mapping_index(record):
    index = {}
    for row in (record or {}).get('terms') or []:
        if not isinstance(row, dict):
            continue
        kind = _section(str(row.get('section') or ''))
        atoms = row.get('atoms')
        if kind not in SAMPLED_KINDS or not isinstance(atoms, list):
            continue
        index[_atom_key(kind, atoms)] = row
    return index


def _ff_index(record):
    index = {}
    for row in (record or {}).get('terms') or []:
        if not isinstance(row, dict):
            continue
        kind = _section(str(row.get('section') or ''))
        beads = row.get('beads')
        if kind not in SAMPLED_KINDS or not isinstance(beads, list):
            continue
        index[_bead_key(kind, beads)] = row
    return index


def _dihedral_fit_index(record):
    index = {}
    for row in (record or {}).get('rows') or []:
        if not isinstance(row, dict):
            continue
        beads = row.get('beads')
        if isinstance(beads, list):
            index[tuple(str(value) for value in beads)] = row
    return index


def _histogram_arrays(histogram):
    if not isinstance(histogram, dict):
        return None
    x = histogram.get('x')
    density = histogram.get('density')
    if not isinstance(x, list) or not isinstance(density, list) or len(x) != len(density) or not x:
        return None
    try:
        xs = np.asarray(x, dtype=float)
        ys = np.asarray(density, dtype=float)
    except (TypeError, ValueError):
        return None
    keep = np.isfinite(xs) & np.isfinite(ys) & (ys >= 0)
    xs, ys = xs[keep], ys[keep]
    if xs.size < 2 or float(ys.sum()) <= 0:
        return None
    return xs, ys


def _circular_mean(histogram):
    """Weighted circular mean (degrees) from a published dihedral histogram."""
    arrays = _histogram_arrays(histogram)
    if arrays is None:
        return None
    xs, weights = arrays
    radians = np.radians(xs)
    sine = float(np.vecdot(weights, np.sin(radians)))
    cosine = float(np.vecdot(weights, np.cos(radians)))
    return math.degrees(math.atan2(sine, cosine))


def _angle_difference(first, second):
    """Signed smallest difference `first - second` in (-180, 180]."""
    return (float(first) - float(second) + 180.0) % 360.0 - 180.0


def _smoothed(ys):
    return (np.roll(ys, 1) + 2.0 * ys + np.roll(ys, -1)) / 4.0


def _peak_positions(xs, ys):
    """`(index, height)` of the smoothed histogram's local maxima above the peak fraction."""
    if xs.size < 3:
        return []
    from scipy.signal import find_peaks

    smoothed = _smoothed(ys)
    top = float(smoothed.max())
    if top <= 0:
        return []
    threshold = top * PEAK_FRACTION
    count = xs.size
    # The circular wrap is three copies: a peak in the middle copy has its true neighbours on both sides.
    # The rank-plus-index tie-break keeps the historical plateau rule -- a value equal to its predecessor is a
    # peak when the next value drops -- which plain find_peaks would report at the plateau's midpoint instead.
    ranks = np.unique(smoothed, return_inverse=True)[1]
    transformed = np.tile(ranks, 3) * (count + 1) + np.arange(3 * count)
    found, _ = find_peaks(transformed)
    peaks = []
    for position in found:
        if not count <= position < 2 * count:
            continue
        index = int(position - count)
        value = float(smoothed[index])
        if value >= threshold:
            peaks.append((index, value))
    return peaks


def _peaks(histogram):
    """Peak positions (degrees) of a published dihedral histogram, with a small circular smoothing."""
    arrays = _histogram_arrays(histogram)
    if arrays is None:
        return []
    xs, ys = arrays
    return sorted((float(xs[index]), value) for index, value in _peak_positions(xs, ys))


def _peak_widths(histogram):
    """Each peak's full width at half height (degrees), for a dihedral's width reading."""
    arrays = _histogram_arrays(histogram)
    if arrays is None:
        return []
    xs, ys = arrays
    peaks = _peak_positions(xs, ys)
    if not peaks:
        return []
    count = xs.size
    step = float(sum(abs(_angle_difference(xs[(index + 1) % count], xs[index]))
                     for index in range(count)) / count)
    if step <= 0:
        return []
    from scipy.signal import peak_widths

    smoothed = _smoothed(ys)
    # Three copies let each middle-copy peak cross the wrap; the bases sit one full cycle from it, where the
    # original scan stopped. Prominence equal to the peak height puts half-height at the historical value/2.
    tiled = np.tile(smoothed, 3)
    positions = np.asarray([count + index for index, _value in peaks], dtype=int)
    values = np.asarray([value for _index, value in peaks], dtype=float)
    left_bases = positions - count + 1
    right_bases = positions + count - 1
    widths, _heights, left_ips, right_ips = peak_widths(
        tiled, positions, rel_height=0.5,
        prominence_data=(values.copy(), left_bases, right_bases))
    result = []
    for value, left_base, right_base, left_ip, right_ip, width in zip(
            values, left_bases, right_bases, left_ips, right_ips, widths):
        half = value / 2.0
        if half <= 0:
            continue
        # peak_widths pins an absent crossing to the base; the historical scan returned no width then.
        if ((left_ip == left_base and tiled[left_base] > half)
                or (right_ip == right_base and tiled[right_base] > half)):
            continue
        result.append(float(width) * step)
    return result


def _peak_shift(peaks_aa, peaks_cg):
    """The largest nearest-peak shift (degrees), or None when the peak counts differ or one side has none."""
    if not peaks_aa or not peaks_cg or len(peaks_aa) != len(peaks_cg):
        return None
    return max(min(abs(_angle_difference(first, second)) for second, _ in peaks_cg)
               for first, _ in peaks_aa)


def _side_float(side, key):
    if not isinstance(side, dict):
        return None
    value = side.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        return None
    return float(value)


def _mapping_reading(row):
    """Mean/std features from one published comparison row, or the reason they are absent."""
    if row is None:
        return None, None, 'no mapping-consistency row for this term'
    if not row.get('compared'):
        return None, None, row.get('note') or 'the comparison did not compare this term'
    aa_mean, cg_mean = _side_float(row.get('aa'), 'mean'), _side_float(row.get('cg'), 'mean')
    aa_std, cg_std = _side_float(row.get('aa'), 'std'), _side_float(row.get('cg'), 'std')
    aa_error, cg_error = _side_float(row.get('aa'), 'stderr'), _side_float(row.get('cg'), 'stderr')
    if aa_mean is None or cg_mean is None:
        return None, None, row.get('note') or 'the comparison holds no mean for this term'
    delta = cg_mean - aa_mean
    width_ratio = (cg_std / aa_std) if (aa_std is not None and cg_std is not None and aa_std > 0) else None
    shift_sigma = None
    if aa_error is not None and cg_error is not None:
        error = math.hypot(aa_error, cg_error)
        if error > 0:
            shift_sigma = abs(delta) / error
    return {
        'centre_aa': aa_mean,
        'centre_cg': cg_mean,
        'centre_difference': delta,
        'width_ratio': width_ratio,
        'shift_sigma': shift_sigma,
    }, (aa_std, cg_std), None


def _reading_hints(kind, centre, width_ratio, peak_count_aa=None, peak_count_cg=None, peak_shift=None):
    """Descriptive chips for one term. No chip is a verdict, and none changes a selection."""
    hints = []
    if kind != 'dihedrals' and centre is not None:
        significance = centre.get('shift_sigma')
        if significance is not None and significance >= SHIFT_SIGMA:
            hints.append({'kind': 'shift', 'text': 'centre shifted'})
    if width_ratio is not None:
        if width_ratio > WIDTH_BAND[1]:
            hints.append({'kind': 'width', 'text': 'wider'})
        elif width_ratio < WIDTH_BAND[0]:
            hints.append({'kind': 'width', 'text': 'narrower'})
    if kind == 'dihedrals' and peak_count_aa is not None and peak_count_cg is not None:
        if peak_count_aa != peak_count_cg:
            hints.append({'kind': 'shape', 'text': 'peak count differs'})
        elif peak_shift is not None and peak_shift >= PEAK_SHIFT_DEG:
            hints.append({'kind': 'shift', 'text': 'peaks shifted'})
    return hints


def comparison_terms(revision, mapping_consistency=None, ff_interactions=None, dihedral_fit=None):
    """One row per listed term of `revision`, with the two analyses' published readings beside it.

    Constraints carry their length and no analysis note: the sampled comparisons do not measure them.
    Missing sides are reported in `mapping_consistency_note` / `ff_interactions_note`; a term is never
    dropped because one record did not mention it. The returned distribution objects are exactly the
    published arrays, so the panel draws what the Run view draws.
    """
    terms = revision_terms(revision)
    mapping_rows = _mapping_index(mapping_consistency)
    ff_rows = _ff_index(ff_interactions)
    dihedral_rows = _dihedral_fit_index(dihedral_fit)
    rows = []
    for term in terms:
        kind = term['kind']
        beads = term['beads']
        row = mapping_rows.get(_atom_key(kind, term['atoms']))
        ff = ff_rows.get(_bead_key(kind, beads))
        result = {
            'id': term.get('id'),
            'kind': kind,
            'beads': beads,
            'function': term['function'],
            'parameters': term['parameters'],
            'constraint': term.get('constraint'),
            'unit': 'nm' if kind in ('constraints', 'bonds') else 'degrees',
            'centre_aa': None,
            'centre_cg': None,
            'centre_difference': None,
            'width_ratio': None,
            'overlap': None,
            'wasserstein': None,
            'hellinger': None,
            'ff_score': None,
            'circular': kind == 'dihedrals',
            'peak_count_aa': None,
            'peak_count_cg': None,
            'peak_shift_deg': None,
            'hints': [],
            'mapping_consistency_note': None,
            'ff_interactions_note': None,
            'reference': None,
            'simulated': None,
            'dihedral_fit': None,
        }

        centre = None
        if kind == 'constraints':
            pass
        elif mapping_consistency is None:
            result['mapping_consistency_note'] = 'no mapping-consistency record has been published for this run'
        elif row is None:
            result['mapping_consistency_note'] = 'no mapping-consistency row for this term'
        else:
            centre, _widths, note = _mapping_reading(row)
            result['mapping_consistency_note'] = note
            if centre is not None:
                if kind != 'dihedrals':
                    result.update({key: centre[key] for key in
                                   ('centre_aa', 'centre_cg', 'centre_difference', 'width_ratio')})
                result['overlap'] = row.get('overlap') if row.get('compared') else None
                result['wasserstein'] = row.get('wasserstein') if row.get('compared') else None

        if kind == 'constraints':
            pass
        elif ff_interactions is None:
            result['ff_interactions_note'] = 'no ff-interactions record has been published for this run'
        elif ff is None:
            result['ff_interactions_note'] = 'no ff-interactions row for this term'
        else:
            reference, simulated = ff.get('reference'), ff.get('simulated')
            result['reference'], result['simulated'] = reference, simulated
            result['hellinger'] = ff.get('hellinger')
            result['ff_score'] = ff.get('ff_score')
            if not result['ff_interactions_note']:
                result['ff_interactions_note'] = ff.get('reference_missing') or ff.get('simulated_missing') or None
            if kind == 'dihedrals' and reference is not None and simulated is not None:
                mean_aa = _circular_mean(reference)
                mean_cg = _circular_mean(simulated)
                peaks_aa, peaks_cg = _peaks(reference), _peaks(simulated)
                widths_aa, widths_cg = _peak_widths(reference), _peak_widths(simulated)
                if mean_aa is not None:
                    result['centre_aa'] = mean_aa
                if mean_cg is not None:
                    result['centre_cg'] = mean_cg
                if mean_aa is not None and mean_cg is not None:
                    result['centre_difference'] = _angle_difference(mean_cg, mean_aa)
                if widths_aa and widths_cg and sum(widths_aa) > 0:
                    result['width_ratio'] = (sum(widths_cg) / len(widths_cg)) / (sum(widths_aa) / len(widths_aa))
                result['peak_count_aa'] = len(peaks_aa)
                result['peak_count_cg'] = len(peaks_cg)
                result['peak_shift_deg'] = _peak_shift(peaks_aa, peaks_cg)

        if kind == 'dihedrals':
            fit = dihedral_rows.get(tuple(beads))
            if fit is not None:
                result['dihedral_fit'] = {
                    'fit': fit.get('fit'),
                    'ours': fit.get('ours'),
                    'multiplicities_agree': fit.get('multiplicities_agree'),
                }

        result['hints'] = _reading_hints(
            kind,
            {'shift_sigma': centre.get('shift_sigma')} if centre is not None else None,
            result['width_ratio'],
            result['peak_count_aa'],
            result['peak_count_cg'],
            result['peak_shift_deg'])
        rows.append(result)
    return rows


def summary(terms):
    """The round's mean overlap and Hellinger over the terms that actually have each number."""
    overlaps = [row['overlap'] for row in terms
                if isinstance(row.get('overlap'), (int, float)) and not isinstance(row.get('overlap'), bool)]
    hellingers = [row['hellinger'] for row in terms
                  if isinstance(row.get('hellinger'), (int, float)) and not isinstance(row.get('hellinger'), bool)]
    return {
        'mean_overlap': round(float(np.mean(overlaps)), 4) if overlaps else None,
        'mean_hellinger': round(float(np.mean(hellingers)), 4) if hellingers else None,
    }


def run_revision(job, manifest):
    """The `(mapping address, revision)` a CG run consumed, or None for any other run.

    A run's manifest is the authority for what it simulated; a pre-split record states the same thing
    in `bonded` / `cg_model_kind`, and `job['parameterization']` is the record's own copy. A fit-path
    CG run has no consumed revision and is not a verification run.
    """
    if not isinstance(job, dict) or not isinstance(manifest, dict):
        return None
    run_type = job.get('run_type') or manifest.get('run_type')
    if run_type != 'cg':
        return None
    block = manifest.get('parameterization')
    if not isinstance(block, dict):
        block = job.get('parameterization')
    if not isinstance(block, dict):
        return None
    kind = block.get('kind') or job.get('cg_model_kind')
    if kind != 'revision':
        return None
    mapping = block.get('mapping')
    revision = block.get('revision')
    if revision is None:
        revision = (manifest.get('bonded') or {}).get('revision')
    if not isinstance(mapping, str) or not mapping or revision is None:
        return None
    try:
        revision = int(revision)
    except (TypeError, ValueError):
        return None
    return mapping, revision
