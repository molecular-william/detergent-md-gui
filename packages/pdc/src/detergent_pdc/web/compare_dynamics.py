"""The Compare runs full-record calculations: motion series, PCA convergence and detergent mobility.

These read the route's full `pdc-dynamics` records rather than the rows' trimmed summaries. They return the drawable
families, their common grid, rotated vectors and labels, and the footnote that names what was left out, so the
arithmetic, superposition, ordering and caps can be asserted without a figure. `compare_chart` imports them locally.
"""
from __future__ import annotations

import math
import textwrap

import numpy as np
from detergent_pdc.analysis.runs import protein_surface
from detergent_pdc.web.compare_chart import _finite_number, _prepared

#: The motion figure's common time grid: every drawn series is interpolated onto this many points over the window the
#: series share.
MOTION_GRID_POINTS = 200


#: The convergence figure's caps: the most seed families drawn at once, and the most replicas one matrix holds.
CONVERGENCE_MAX_FAMILIES = 3
CONVERGENCE_MAX_REPLICAS = 8
#: The first components the record keeps and the figure draws.
CONVERGENCE_COMPONENTS = 8
#: The per-replica palette `pdc-convergence`'s own figure uses: here the units are replicas, not detergents, and the
#: panel title names the family.
REPLICA_COLOURS = ('#2455b0', '#c98a1f', '#2f8f6b', '#a34f9b', '#7a869a', '#b0573a')


#: The mobility figure's caps: the most seed families drawn at once, and the most replicas one row holds.
MOBILITY_MAX_FAMILIES = 3
MOBILITY_MAX_REPLICAS = 6


#: The sentence the page, the route and the producer use when no selected seeded family can draw this chart.
MOBILITY_REFUSAL = ('no selected seed family has two or more published protein-dynamics records that include '
                    'detergent mobility')


# ------------------------------------------------------------------------------------------------------------------
# Protein motion
#
# The motion chart reads the full `pdc-dynamics` records the route passes beside the rows, never the trimmed block:
# the block carries what the readout shows, and these panels need the series and the per-bead profile. One line per
# ensemble is the mean across its members that published a record, and the band is the sample SD across those members.


def _dynamics_records(dynamics):
    """`{run id: full record}` from the route's mapping, with the run ids as strings."""
    if not isinstance(dynamics, dict):
        return {}
    return {str(key): record for key, record in dynamics.items() if isinstance(record, dict)}


def _member_label(row):
    """The name a footnote uses for one selected run."""
    return str(row.get('label') or row.get('run') or 'unknown run')


def _group_name(group):
    """The name a footnote uses for one ensemble: its detergent and seed, or the run's own label."""
    return str(group.get('label') or group.get('key') or 'unknown ensemble')


def _rmsd_points(record):
    """The run's RMSD series as two float arrays sorted by time, or None when it cannot be drawn."""
    block = record.get('rmsd_nm') if isinstance(record, dict) else None
    if not isinstance(block, dict):
        return None
    points = [(float(time), float(value)) for time, value in zip(block.get('times_ns') or (),
                                                                 block.get('values') or ())
              if _finite_number(time) and _finite_number(value)]
    if len(points) < 2:
        return None
    points.sort(key=lambda point: point[0])
    return np.asarray([point[0] for point in points]), np.asarray([point[1] for point in points])


def _rmsf_profile(record):
    """The run's per-bead RMSF profile, or None when the record publishes none."""
    block = record.get('rmsf_nm') if isinstance(record, dict) else None
    if not isinstance(block, dict):
        return None
    values = [float(value) for value in block.get('values') or () if _finite_number(value)]
    return np.asarray(values) if values else None


def _atoms(record):
    """The backbone atom count a record measured, or None when it does not state one."""
    subject = record.get('subject') if isinstance(record, dict) else None
    atoms = subject.get('atoms') if isinstance(subject, dict) else None
    return int(atoms) if _finite_number(atoms) else None


def _line(stack):
    """One ensemble's mean across its members, with the sample SD across them (`ddof=1`) when there are two or more."""
    stack = np.asarray(stack, dtype=float)
    return {'mean': stack.mean(axis=0),
            'sd': stack.std(axis=0, ddof=1) if len(stack) > 1 else None,
            'n': len(stack)}


def motion_series(rows, groups, dynamics):
    """The motion figure's drawable ensembles, their one common grid and their mean/SD lines.

    Exposed so the mean/SD arithmetic, the shared grid and the names left out can be asserted without a figure.
    `missing` names the selected runs with no full record that draws an RMSD series -- a micelle-only record names
    itself here too, because it publishes no motion. `mismatched` names the ensembles drawn in the RMSD panel whose
    backbone atom count differs from the first drawn ensemble's, so their RMSF is left off rather than put on another
    protein's residue axis.
    """
    prepared = _prepared(rows, groups)
    records = _dynamics_records(dynamics)
    ensembles, missing = [], []
    for group in prepared:
        entries = []
        for row in group['members']:
            record = records.get(str(row.get('run')))
            points = _rmsd_points(record) if record else None
            if points is None:
                missing.append(_member_label(row))
                continue
            entries.append({'points': points, 'rmsf': _rmsf_profile(record), 'atoms': _atoms(record)})
        if entries:
            ensembles.append({'group': group, 'entries': entries})
    if not ensembles:
        return {'grid': None, 'ensembles': [], 'missing': missing, 'mismatched': []}

    # One grid over the window every drawn series shares: the latest first sample to the earliest last sample. A
    # selection whose windows do not overlap falls back to the first series' own times rather than drawing a grid no
    # run covers.
    starts = [entry['points'][0][0] for ensemble in ensembles for entry in ensemble['entries']]
    ends = [entry['points'][0][-1] for ensemble in ensembles for entry in ensemble['entries']]
    lower, upper = max(starts), min(ends)
    grid = (np.linspace(lower, upper, MOTION_GRID_POINTS) if upper > lower
            else np.asarray(ensembles[0]['entries'][0]['points'][0], dtype=float))

    reference_atoms = None
    mismatched, drawn = [], []
    for ensemble in ensembles:
        sampled = np.vstack([np.interp(grid, *entry['points']) for entry in ensemble['entries']])
        profiles = [entry for entry in ensemble['entries'] if entry['rmsf'] is not None]
        profile = None
        if profiles:
            if reference_atoms is None:
                reference_atoms = next((entry['atoms'] for entry in profiles if entry['atoms'] is not None), None)
            if reference_atoms is None or all(entry['atoms'] == reference_atoms for entry in profiles):
                profile = _line(np.vstack([entry['rmsf'] for entry in profiles]))
            else:
                mismatched.append(_group_name(ensemble['group']))
        drawn.append({'group': ensemble['group'], 'rmsd': _line(sampled), 'rmsf': profile})
    return {'grid': grid, 'ensembles': drawn, 'missing': missing, 'mismatched': mismatched}


def motion_note(series):
    """The figure's own footnote: the method, then the runs and ensembles it could not draw."""
    lines = ["Fitted to each run's own most-populated shape (GROMOS, 0.20 nm) · line = ensemble mean · band = "
             "sample SD across the ensemble's runs."]
    if series['missing']:
        lines.append('Not drawn (no published protein-motion record): ' + ', '.join(series['missing']) + '.')
    if series['mismatched']:
        lines.append('Not drawn in the RMSF panel (a different protein backbone atom count): '
                     + ', '.join(series['mismatched']) + '.')
    return '\n'.join(textwrap.fill(line, width=175) for line in lines)


# ------------------------------------------------------------------------------------------------------------------
# Convergence
#
# Seeded families only: each replica's published PCA shares and the PC1/PC2 coefficient between every pair. The
# per-run references are different shapes, so each member's PC vectors are rotated into the first member's reference
# frame before the coefficient; the record itself stays in the run's own frame.


def _floats(values):
    """A list of finite floats, or None when nothing drawable is there."""
    if not isinstance(values, (list, tuple, np.ndarray)):
        return None
    numbers = [float(value) for value in values if _finite_number(value)]
    return numbers or None


def _pca(record):
    """The record's `pca` block as arrays, or None when it cannot carry a comparison."""
    block = record.get('pca') if isinstance(record, dict) else None
    if not isinstance(block, dict):
        return None
    fraction = _floats(block.get('fraction'))
    reference = np.asarray(block.get('reference_nm') or [], dtype=float)
    loadings = np.asarray(block.get('loadings') or [], dtype=float)
    if fraction is None or reference.ndim != 2 or reference.shape[1] != 3 or not len(reference):
        return None
    if loadings.ndim != 2 or loadings.shape[1] != 3 * len(reference) or len(loadings) < 2:
        return None
    cumulative = _floats(block.get('cumulative')) or [float(value) for value in np.cumsum(fraction)]
    return {'fraction': fraction[:CONVERGENCE_COMPONENTS],
            'cumulative': cumulative[:CONVERGENCE_COMPONENTS],
            'loadings': loadings, 'reference_nm': reference}


def _subject(record):
    subject = record.get('subject') if isinstance(record, dict) else None
    if not isinstance(subject, dict):
        return {'atoms': None, 'names_sha256': None}
    return {'atoms': subject.get('atoms'), 'names_sha256': subject.get('names_sha256')}


def _replica_index(row):
    value = row.get('replica_index')
    return int(value) if _finite_number(value) else None


def _pearson(left, right):
    """The absolute Pearson coefficient of two vectors: the cosine after each is centred on its own mean."""
    left = np.asarray(left, dtype=float)
    right = np.asarray(right, dtype=float)
    left = left - left.mean()
    right = right - right.mean()
    scale = math.sqrt(float(left @ left) * float(right @ right))
    if not scale:
        return 0.0
    return min(1.0, abs(float(left @ right) / scale))


def _pearson_matrix(replicas, component):
    """The pairwise coefficient matrix for one PC, symmetric and with its diagonal at 1."""
    count = len(replicas)
    matrix = np.eye(count)
    for first in range(count):
        for second in range(first + 1, count):
            value = _pearson(replicas[first]['loadings'][component], replicas[second]['loadings'][component])
            matrix[first, second] = matrix[second, first] = value
    return matrix


def _selected_families(rows, groups, dynamics, member, *, max_families, max_replicas):
    """The drawable seeded families after each member's acceptance, ordering, subject match and the caps.

    `member(record)` returns the extra fields a member contributes, or `None` when its record cannot be drawn.
    Every member must share the first member's subject atom count and backbone-name digest; families past the caps
    are reported in `skipped_families`/`skipped_replicas` instead of drawn.
    """
    prepared = _prepared(rows, groups)
    records = _dynamics_records(dynamics)
    families, missing, mismatched = [], [], []
    skipped_families, skipped_replicas = [], []
    for group in prepared:
        if not group.get('seed_run_id') or len(group['members']) < 2:
            continue
        members = []
        for row in group['members']:
            record = records.get(str(row.get('run')))
            extra = member(record) if record else None
            if extra is None:
                missing.append(_member_label(row))
                continue
            members.append({'row': row, 'record': record, **extra})
        if len(members) < 2:
            continue
        members.sort(key=lambda member: (_replica_index(member['row']) is None,
                                        _replica_index(member['row']) or 0,
                                        str(member['row'].get('run'))))
        first_subject = _subject(members[0]['record'])
        kept = []
        for entry in members:
            subject = _subject(entry['record'])
            if subject['atoms'] != first_subject['atoms'] or subject['names_sha256'] != first_subject['names_sha256']:
                mismatched.append(_member_label(entry['row']))
                continue
            kept.append(entry)
        if len(kept) < 2:
            continue
        if len(families) >= max_families:
            skipped_families.append(_group_name(group))
            continue
        if len(kept) > max_replicas:
            skipped_replicas.extend(_member_label(entry['row']) for entry in kept[max_replicas:])
            kept = kept[:max_replicas]
        families.append((group, kept, first_subject))
    return {'families': families, 'missing': missing, 'mismatched': mismatched,
            'skipped_families': skipped_families, 'skipped_replicas': skipped_replicas}


def _pca_member(record):
    pca = _pca(record)
    return None if pca is None else {'pca': pca}


def convergence_families(rows, groups, dynamics):
    """The drawable seeded families, their rotated PC vectors and Pearson matrices, and the names left out.

    Only a seeded family with two or more selected members and at least two members carrying a full record with a
    `pca` block is drawable. Members are ordered by replica index then run id; the first member's reference is the
    common frame and every loading is rotated into it before the coefficient. Exposed so the superposition, the
    ordering and the caps can be asserted without a figure.
    """
    selected = _selected_families(rows, groups, dynamics, _pca_member,
                                  max_families=CONVERGENCE_MAX_FAMILIES,
                                  max_replicas=CONVERGENCE_MAX_REPLICAS)
    families = []
    for group, kept, _first_subject in selected['families']:
        common = np.asarray(kept[0]['pca']['reference_nm'], dtype=float)
        common_centred = common - common.mean(axis=0)
        replicas = []
        for index, entry in enumerate(kept):
            pca = entry['pca']
            reference = pca['reference_nm']
            rotation = protein_surface.kabsch(reference - reference.mean(axis=0), common_centred)
            rotated = pca['loadings'].reshape(len(pca['loadings']), len(reference), 3) @ rotation
            replicas.append({'run': str(entry['row'].get('run')),
                             'label': _member_label(entry['row']),
                             'colour': REPLICA_COLOURS[index % len(REPLICA_COLOURS)],
                             'fraction': pca['fraction'], 'cumulative': pca['cumulative'],
                             'loadings': rotated.reshape(len(rotated), -1)})
        families.append({'group': group, 'label': _group_name(group),
                         'detergent': group.get('detergent'), 'replicas': replicas,
                         'labels': [f'Run {index + 1}' for index in range(len(replicas))],
                         'matrices': [_pearson_matrix(replicas, component) for component in (0, 1)]})
    return {**selected, 'families': families}


def convergence_note(convergence):
    """The figure's own footnote: the superposition, then the caps and the runs it could not draw."""
    lines = ["PC vectors are rotated into the first run's reference frame; the coefficient is the absolute Pearson "
             'correlation of the mean-centred vectors and the record keeps each run in its own frame.']
    families = len(convergence['skipped_families'])
    if families:
        lines.append(f'{families} seed famil{"y" if families == 1 else "ies"} skipped by the '
                     f'{CONVERGENCE_MAX_FAMILIES}-family cap: '
                     + ', '.join(convergence['skipped_families']) + '.')
    replicas = len(convergence['skipped_replicas'])
    if replicas:
        lines.append(f'{replicas} replica{"s" if replicas != 1 else ""} skipped by the '
                     f'{CONVERGENCE_MAX_REPLICAS}-replica cap: '
                     + ', '.join(convergence['skipped_replicas']) + '.')
    if convergence['mismatched']:
        lines.append('Not drawn (a different protein backbone or atom count): '
                     + ', '.join(convergence['mismatched']) + '.')
    if convergence['missing']:
        lines.append('Not drawn (no published protein-dynamics record): '
                     + ', '.join(convergence['missing']) + '.')
    return '\n'.join(textwrap.fill(line, width=175) for line in lines)


# ------------------------------------------------------------------------------------------------------------------
# Detergent mobility
#
# Seeded families only: two detergents drawn at random per replica, their terminal head bead carried through the
# same fit the motion record made. The records stay in each run's own frame; the figure rotates every replica onto
# its row's first, and every row onto the first row when the protein backbone matches.


def _mobility_molecules(record):
    """The record's two drawn molecules as arrays, or None when it cannot carry the figure."""
    block = record.get('mobility') if isinstance(record, dict) else None
    if not isinstance(block, dict):
        return None
    molecules = block.get('molecules')
    if not isinstance(molecules, list):
        return None
    entries = []
    for molecule in molecules:
        if not isinstance(molecule, dict):
            continue
        positions = np.asarray(molecule.get('positions_nm') or [], dtype=float)
        if positions.ndim != 2 or positions.shape[1] != 3 or not len(positions):
            continue
        entries.append({'name': str(molecule.get('name') or 'molecule'),
                        'bead': str(molecule.get('bead') or ''),
                        'positions': positions,
                        'mean_distance_nm': molecule.get('mean_distance_nm'),
                        'max_distance_nm': molecule.get('max_distance_nm'),
                        'contact_share': molecule.get('contact_share')})
    return entries if len(entries) == 2 else None


def _reference(record):
    """The record's reference backbone as `N x 3`, or None when it publishes none."""
    block = record.get('pca') if isinstance(record, dict) else None
    if not isinstance(block, dict):
        return None
    reference = np.asarray(block.get('reference_nm') or [], dtype=float)
    if reference.ndim != 2 or reference.shape[1] != 3 or not len(reference):
        return None
    return reference


def _mobility_member(record):
    molecules = _mobility_molecules(record)
    reference = _reference(record)
    if molecules is None or reference is None:
        return None
    return {'molecules': molecules, 'reference': reference}


def mobility_families(rows, groups, dynamics):
    """The drawable seeded families, their panels' rotated protein and clouds, and the names left out.

    Only a seeded family with two or more selected members and at least two members carrying a full record with a
    mobility block and a reference is drawable. Members are ordered by replica index then run id; every replica is
    rigidly rotated onto the first kept member's reference, and a later family is rotated onto the first family when
    the protein backbone names digest and atom count agree. Exposed so the ordering, the superposition and the caps
    can be asserted without a figure.
    """
    selected = _selected_families(rows, groups, dynamics, _mobility_member,
                                  max_families=MOBILITY_MAX_FAMILIES,
                                  max_replicas=MOBILITY_MAX_REPLICAS)
    families = []
    shared = None
    for group, kept, first_subject in selected['families']:
        common = np.asarray(kept[0]['reference'], dtype=float)
        common_centred = common - common.mean(axis=0)
        cross = None
        if shared is not None and len(common) == len(shared['reference']):
            cross = protein_surface.kabsch(common_centred, shared['centred'])
        panels = []
        for entry in kept:
            reference = np.asarray(entry['reference'], dtype=float)
            rotation = protein_surface.kabsch(reference - reference.mean(axis=0), common_centred)
            protein = (reference - reference.mean(axis=0)) @ rotation
            clouds = [molecule['positions'] @ rotation for molecule in entry['molecules']]
            if cross is not None:
                protein = protein @ cross
                clouds = [cloud @ cross for cloud in clouds]
            # `subject.chain_backbone` states each chain's backbone count; the figure needs the index groups.
            counts = (entry['record'].get('subject') or {}).get('chain_backbone')
            chains = None
            if isinstance(counts, list) and counts and sum(int(value) for value in counts) == len(protein):
                chains, start = [], 0
                for count in counts:
                    chains.append(np.arange(start, start + int(count)))
                    start += int(count)
            panels.append({'run': str(entry['row'].get('run')), 'label': _member_label(entry['row']),
                           'replica_index': _replica_index(entry['row']), 'molecules': entry['molecules'],
                           'protein': protein, 'clouds': clouds, 'chains': chains})
        if shared is None:
            shared = {'reference': common, 'centred': common_centred, 'atoms': first_subject['atoms'],
                      'names_sha256': first_subject['names_sha256']}
        families.append({'group': group, 'label': _group_name(group), 'detergent': group.get('detergent'),
                         'panels': panels})
    return {**selected, 'families': families}


def mobility_note(mobility):
    """The figure's own footnote: the superposition and the colours, then the caps and the runs left out."""
    lines = ["Every frame's protein is fitted to that replica's most-populated conformation by a rigid superposition; "
             "one point per sampled frame is a drawn detergent's terminal head bead (the head bead farthest from the "
             "tail centre). Blue = first drawn, amber = second; grey = the protein backbone. Each panel is framed to "
             "its own points."]
    families = len(mobility['skipped_families'])
    if families:
        lines.append(f'{families} seed famil{"y" if families == 1 else "ies"} skipped by the '
                     f'{MOBILITY_MAX_FAMILIES}-family cap: ' + ', '.join(mobility['skipped_families']) + '.')
    replicas = len(mobility['skipped_replicas'])
    if replicas:
        lines.append(f'{replicas} replica{"s" if replicas != 1 else ""} skipped by the '
                     f'{MOBILITY_MAX_REPLICAS}-replica cap: ' + ', '.join(mobility['skipped_replicas']) + '.')
    if mobility['mismatched']:
        lines.append('Not drawn (a different protein backbone or atom count): '
                     + ', '.join(mobility['mismatched']) + '.')
    if mobility['missing']:
        lines.append('Not drawn (no published protein-dynamics record with detergent mobility): '
                     + ', '.join(mobility['missing']) + '.')
    return '\n'.join(textwrap.fill(line, width=175) for line in lines)
