"""Labelled AA starting guesses for a new bond or dihedral.

These are suggestions, not fits: the panel shows them with their frame count and temperature and applies them only
when the person presses the button. A bond uses the AA distance mean and width, `K = R T / sigma^2`; a dihedral uses
the existing one-term dihedral-fit arithmetic. Both read the revision's own stored mapped AA trajectory
(`work/<parameterization>--<AA run>/2_mapping/mapped.{xtc,gro}`) and write nothing.
"""
from __future__ import annotations

import math
from pathlib import Path

import MDAnalysis as mda
from dashboard import itp
from dashboard.analysis.runs import bonded_estimate, bonded_terms, dihedral_fit
from dashboard.models.bonded import parameterization, validate_term

#: A starting guess does not need every frame of a long mapped reference. Evenly spaced frames keep the read bounded
#: and the response says how many were used.
MAX_FRAMES = 4000


def _temperature(revision):
    reference = revision.get('aa_reference') or {}
    for value in (reference.get('temperature_k'), (revision.get('options') or {}).get('temperature_k')):
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(number) and number > 0:
            return number
    return 300.0


def _bead_indices(revision, beads, count):
    if (not isinstance(beads, (list, tuple)) or len(beads) != count
            or any(not isinstance(name, str) or not name for name in beads)
            or len(set(beads)) != count):
        raise ValueError(f'A {("bond" if count == 2 else "dihedral")} needs {count} distinct bead names')
    names = {}
    for section, rows in itp.sections(revision.get('topology') or '', defines=()):
        if section != 'atoms':
            continue
        for _number, body in rows:
            fields = body.split()
            if len(fields) >= 5:
                try:
                    names.setdefault(fields[4], int(fields[0]))
                except ValueError:
                    continue
    missing = [name for name in beads if name not in names]
    if missing:
        raise ValueError(f'No bead named {missing[0]} in this revision')
    return tuple(names[name] for name in beads)


def _mapped_trajectory(identifier, revision):
    run_id = (revision.get('aa_reference') or {}).get('run_id')
    if not run_id:
        return None, 'This revision records no AA reference, so there is no AA width to use'
    mapping = Path(parameterization.work_root()) / f'{identifier}--{run_id}' / '2_mapping'
    structure, trajectory = mapping / 'mapped.gro', mapping / 'mapped.xtc'
    if not structure.is_file() or not trajectory.is_file():
        return None, 'The mapped AA trajectory for this revision is not stored under its fit directory'
    return (structure, trajectory), None


def _measure(structure, trajectory, indices, kind):
    universe = mda.Universe(str(structure), str(trajectory))
    total = int(len(universe.trajectory))
    universe.trajectory.close()
    stride = max(1, total // MAX_FRAMES)
    limit = MAX_FRAMES if total > MAX_FRAMES else None
    section = 'bonds' if kind == 'bond' else 'dihedrals'
    terms = {section: [{'atoms': tuple(index - 1 for index in indices)}]}
    measured = bonded_terms.measure(trajectory, structure, terms, stride=stride, limit=limit)
    values = measured['values'][section][tuple(index - 1 for index in indices)]
    return values, total, int(measured['frames'])


def _base(beads, temperature, frames_total, frames, source='mapped AA trajectory'):
    return {'available': True, 'beads': list(beads), 'temperature_k': temperature,
            'frames': int(frames), 'frames_total': int(frames_total), 'source': source}


def guess_for_revision(identifier, revision, kind, beads):
    """A labelled starting guess for one bond or dihedral, or `available: false` with the reason."""
    if kind not in ('bond', 'dihedral'):
        raise ValueError('kind must be "bond" or "dihedral"')
    count = 2 if kind == 'bond' else 4
    indices = _bead_indices(revision, beads, count)
    found, reason = _mapped_trajectory(identifier, revision)
    if found is None:
        return {'available': False, 'kind': kind, 'beads': list(beads), 'reason': reason}
    structure, trajectory = found
    temperature = _temperature(revision)
    try:
        values, total, frames = _measure(structure, trajectory, indices, kind)
    except (OSError, ValueError) as error:
        return {'available': False, 'kind': kind, 'beads': list(beads),
                'reason': f'The mapped AA trajectory could not be read: {error}'}
    base = _base(beads, temperature, total, frames)
    if kind == 'bond':
        if len(values) < 2:
            return {'available': False, 'kind': kind, 'beads': list(beads),
                    'reason': 'The mapped AA trajectory has fewer than two frames for a width'}
        try:
            estimate = bonded_estimate.estimate_bond(values, temperature)
            validate_term('bonds', 1, [estimate['value'], estimate['force_constant']])
        except ValueError as error:
            return {'available': False, 'kind': kind, 'beads': list(beads), 'reason': str(error)}
        base.update({'kind': 'bond', 'length_nm': estimate['value'], 'sigma_nm': estimate['sigma'],
                     'force_constant_kj_mol_nm2': estimate['force_constant']})
        return base
    try:
        fit = dihedral_fit.fit_dihedral(values, temperature, max_terms=1)
        term = fit['dihedrals'][0]
        validate_term('dihedrals', 1, [term['phase_deg'], term['force_constant_kj_mol'],
                                       term['multiplicity']])
    except (IndexError, ValueError) as error:
        return {'available': False, 'kind': kind, 'beads': list(beads),
                'reason': f'A one-term AA dihedral guess is not available: {error}'}
    base.update({'kind': 'dihedral', 'phase_deg': float(term['phase_deg']),
                 'force_constant_kj_mol': float(term['force_constant_kj_mol']),
                 'multiplicity': int(term['multiplicity'])})
    return base
