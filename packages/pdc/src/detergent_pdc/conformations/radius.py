"""The CHARMM-GUI torus's `rm`: the mean distance of a detergent's head anchor from the micelle's centre of mass.

The paper measured this radius from its own pure-micelle simulations and then used it as a fixed constant. Ours are
the same runs a conformation library is built from, so the measurement reuses that reader: one pass over the final
half of a completed, protein-free `pdc` run's production trajectory, each molecule made whole, the micelle's centre
of mass taken over every detergent bead, and the molecule's head anchor measured with the placement's own profile --
the same head the library stores at the origin. Nothing is written: the operator records the number in the molecule's
`micelle_template.json`, with this run's id as its provenance, because `rm` is a per-molecule constant and not a
per-run setting.
"""
from __future__ import annotations

import tempfile
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from detergent_pdc.execution.adapters import pdc_placement

from . import extract
from .sources import sources

#: The same window and frame cap the library reads (`extract.SOURCE_FRACTION`/`MAX_FRAMES`): `rm` is a property of
#: the settled micelle, not of its first nanoseconds, and one build of the number must be one answer.
SOURCE_FRACTION = extract.SOURCE_FRACTION
MAX_FRAMES = extract.MAX_FRAMES


def measure(workspace, run_id):
    """`rm` for the run's detergent, with the counts a reader needs to trust it.

    `workspace` is the directory holding `runs/` (what `pdc` calls the workspace). Raises like `sources` when the run
    is not a completed, protein-free pdc run.
    """
    source = sources(workspace, [run_id])[0]
    mda, make_whole = extract._mdanalysis()
    with tempfile.TemporaryDirectory(prefix='micelle-radius-') as directory:
        universe, residues, fragments = extract._universe(mda, source, Path(directory))
        total = len(universe.trajectory)
        first = int(total * (1.0 - SOURCE_FRACTION))
        stride = max(1, (total - first) // MAX_FRAMES)
        distances = []
        frames = 0
        detergent_atoms = np.concatenate([atoms for _resid, atoms in residues])
        for timestep in universe.trajectory[first::stride]:
            for fragment in fragments:
                make_whole(fragment)
            positions = universe.atoms.positions[detergent_atoms].astype(float)
            box = np.asarray(universe.dimensions[:3], dtype=float)
            anchored = _minimum_image(positions, box)
            centre = anchored.mean(axis=0) / extract.ANGSTROM_PER_NM
            frames += 1
            offset = 0
            for _resid, atoms in residues:
                points = anchored[offset:offset + len(atoms)] / extract.ANGSTROM_PER_NM
                offset += len(atoms)
                profile = pdc_placement.detergent_profile(
                    SimpleNamespace(beads=[{'name': bead['name'], 'type': bead['type'],
                                            'position': point.tolist()}
                                           for bead, point in zip(source['beads'], points)]))
                if profile is None:
                    continue
                distances.append(float(np.linalg.norm(profile['head_point'] - centre)))
    if not distances:
        raise ValueError(f'run {run_id}: no frame yielded a readable micelle')
    rm = round(float(np.mean(distances)), 4)
    standard_error = round(float(np.std(distances) / max(np.sqrt(len(distances)), 1.0)), 4)
    return {'run_id': source['run_id'], 'detergent': source['detergent'], 'rm_nm': rm,
            'standard_error_nm': standard_error, 'frames': frames, 'molecules': len(distances),
            'method': ('mean |head anchor - detergent centre of mass| over the final '
                       f'{SOURCE_FRACTION:.0%} of the production trajectory'),
            'source': f'run {source["run_id"]}: mean head-anchor distance from the micelle COM, '
                      f'{len(distances)} molecule samples in {frames} frames'}


def _minimum_image(positions, box):
    """Every bead placed relative to the first, through the box: a micelle is one cluster, not a split image."""
    if not len(positions):
        return positions
    reference = positions[0].copy()
    offsets = positions - reference
    offsets -= box * np.round(offsets / box)
    return reference + offsets
