"""The single-solute force fields a run may be prepared with.

One entry per force field, and one place that decides what choosing it implies: which tree is copied into a run,
which water and ion molecules the topology includes, the temperature its parameterisation assumes, the mdp
settings GROMACS prescribes for it, and where the tree came from. A run records the entry it resolved, so its
manifest cannot later be read against a different set of rules than the one it ran under.

The temperatures follow the reference protocol this project reproduces (Grünewald et al., JCTC 2022,
10.1021/acs.jctc.2c00757, whose constraints are pinned in references/martini_v3.0.0_sugars_v2.source.json).

`constraints` is deliberately **not** the value the GROMACS manual lists for CHARMM36: the manual says
`h-bonds`, the paper says all bonds restrained with LINCS. The manual's value is kept beside the effective one so
that the deviation is visible in the entry rather than buried in an mdp file. If a run is meant to follow the
manual instead, the entry is where that changes, not a caller.
"""
from dataclasses import dataclass
from pathlib import Path

from . import environment

#: The GROMACS manual's recommended settings for CHARMM36, verbatim, minus the constraints line (see the note
#: above): a Verlet neighbour list with a force-switched cut-off and PME.
MANUAL_CHARMM36 = {
    'cutoff-scheme': 'Verlet',
    'vdwtype': 'Cut-off',
    'vdw-modifier': 'Force-switch',
    'rlist': 1.2,
    'rvdw': 1.2,
    'rvdw-switch': 1.0,
    'coulombtype': 'PME',
    'rcoulomb': 1.2,
    'DispCorr': 'no',
}

#: The February 2026 CHARMM36 port with the LJ-PME lipid parameter set: dispersion goes through PME instead of the
#: force-switch cut-off, so the van der Waals block keeps the same 1.2 nm range without a switch and no analytic
#: dispersion correction is added.
MANUAL_CHARMM36_LJPME = {
    'cutoff-scheme': 'Verlet',
    'vdwtype': 'PME',
    'vdw-modifier': 'Potential-shift-verlet',
    'rlist': 1.2,
    'rvdw': 1.2,
    'coulombtype': 'PME',
    'rcoulomb': 1.2,
    'DispCorr': 'no',
}

#: OPLS-AA/L's reviewed settings: Verlet + PME at 1.0 nm, a potential-shifted cut-off for van der Waals and the
#: analytical dispersion correction for energy and pressure (the combination the OPLS-AA GROMACS setup uses).
MANUAL_OPLSAA = {
    'cutoff-scheme': 'Verlet',
    'vdwtype': 'Cut-off',
    'vdw-modifier': 'Potential-shift-verlet',
    'rlist': 1.0,
    'rvdw': 1.0,
    'coulombtype': 'PME',
    'rcoulomb': 1.0,
    'DispCorr': 'EnerPres',
}


@dataclass(frozen=True)
class ForceField:
    """What one force field implies. Data only; every accessor below reads it and nothing derives from a name."""

    name: str
    label: str
    directory: str
    water_file: str
    water_molecule: str
    cation: str
    anion: str
    temperature_k: float
    constraints: str
    manual_constraints: str
    mdp: dict
    source: str
    archive_sha256: str | None
    parameterizations: tuple
    families: tuple = ()

    def tree(self) -> Path:
        return environment.AA_TEMPLATE / self.directory


ENTRIES = {
    # The February 2026 port, CGenFF 4.6 variant: the one our solutes can be paired with, since the MacKerell Lab
    # warns the CGenFF file version must match the version that generated a solute's topology.
    'charmm36-feb2026_cgenff-4.6': ForceField(
        name='charmm36-feb2026_cgenff-4.6',
        label='CHARMM36m (Feb 2026, CGenFF 4.6)',
        directory='charmm36-feb2026_cgenff-4.6.ff',
        water_file='tip3p.itp', water_molecule='SOL', cation='SOD', anion='CLA',
        temperature_k=303.15, constraints='all-bonds', manual_constraints='h-bonds',
        mdp=dict(MANUAL_CHARMM36),
        source='http://mackerell.umaryland.edu/download.php?filename=CHARMM_ff_params_files/charmm36-feb2026_cgenff-4.6.ff.tgz',
        archive_sha256='7041529806f849b7f2f0b68b0be211a7d93103e38f0b4f2d2b6168e84c9cc6a9',
        parameterizations=('cgenff-4.6',),
        families=('CGenFF',),
    ),
    # Kept so the completed 200 ns run stays interpretable: it ran with this tree, and a manifest naming it should
    # still resolve to a real entry rather than to an error.
    'charmm36-jul2022': ForceField(
        name='charmm36-jul2022',
        label='CHARMM36 (Jul 2022)',
        directory='charmm36-jul2022.ff',
        water_file='tip3p.itp', water_molecule='SOL', cation='SOD', anion='CLA',
        temperature_k=303.15, constraints='all-bonds', manual_constraints='h-bonds',
        mdp=dict(MANUAL_CHARMM36),
        source='http://mackerell.umaryland.edu/charmm_ff.shtml',
        archive_sha256=None,
        parameterizations=('cgenff-4.6',),
        families=('Swiss-Param',),
    ),
    # The LJ-PME variant of the same February 2026 port, paired with CGenFF 5.0-generated topologies.
    'charmm36-feb2026_ljpme_cgenff-5.0': ForceField(
        name='charmm36-feb2026_ljpme_cgenff-5.0',
        label='CHARMM36m (Feb 2026, LJ-PME, CGenFF 5.0)',
        directory='charmm36-feb2026_ljpme_cgenff-5.0.ff',
        water_file='tip3p.itp', water_molecule='SOL', cation='SOD', anion='CLA',
        temperature_k=303.15, constraints='all-bonds', manual_constraints='h-bonds',
        mdp=dict(MANUAL_CHARMM36_LJPME),
        source='https://mackerell.umaryland.edu/download.php?filename=CHARMM_ff_params_files/charmm36-feb2026_ljpme_cgenff-5.0.ff.tgz',
        archive_sha256='b2221dcba73066b6b5c30a52b9894216d03ea6c3e68206d9ce43857dd8116c21',
        parameterizations=('cgenff-5.0',),
        families=('CGenFF',),
    ),
    # OPLS-AA/L as shipped with GROMACS 2026.3, paired with LigParGen topologies (Jorgensen's standard temperature).
    'oplsaa': ForceField(
        name='oplsaa',
        label='OPLS-AA/L (GROMACS 2026.3)',
        directory='oplsaa.ff',
        water_file='tip3p.itp', water_molecule='SOL', cation='NA', anion='CL',
        temperature_k=298.15, constraints='h-bonds', manual_constraints='h-bonds',
        mdp=dict(MANUAL_OPLSAA),
        source='GROMACS 2026.3 share/top/oplsaa.ff',
        archive_sha256=None,
        parameterizations=('opls-aa',),
        families=('LigParGen',),
    ),
}

#: The entry a run uses when the request does not name one.
DEFAULT = 'charmm36-feb2026_cgenff-4.6'


def names():
    """Every force field a run may ask for, in a stable order."""
    return tuple(ENTRIES)


def entry(name=None):
    """The entry for `name`, or the default.

    An unknown name is an error rather than a fallback: silently running one force field when another was asked
    for would make two incomparable runs look comparable.
    """
    resolved = DEFAULT if name in (None, '') else name
    try:
        return ENTRIES[resolved]
    except KeyError:
        raise ValueError(f'unknown force field {resolved!r}; known: {", ".join(names())}') from None
