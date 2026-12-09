"""The protein-detergent run layout: its stage directories, roles, review order and topology.

The engine owns the mechanism -- one stage directory per stage, its older spelling still readable, one role per path --
and a run type's own spelling of those is data it supplies. This module is that data, registered when the feature is
loaded, so `analysis/runs/layout.py` never names a pdc stage.
"""
STAGE_DIRECTORIES = {
    'prepare': ('01_prepare', '0_prepare'),
    'system': ('02_system', '1_system'),
    'minimisation': ('03_minimisation', '2_minimisation'),
    'nvt': ('04_nvt', '3_nvt'),
    'npt': ('05_npt', '4_npt'),
    'assessment': ('06_assessment', '2_assessment'),
    # A replica's only simulation stage: its own production leg, started from the seed's state.
    'replica': ('06_replica',),
    'micelle_assessment': ('07_micelle_assessment', '3_assessment'),
    'extension': ('08_extension', '4_extension'),
    'final_assessment': ('09_final_assessment', '5_assessment'),
    'backmap': ('10_backmap', '6_backmap'),
}

#: The detergent topology the build stage writes, and the directory it writes it in.
DETERGENT_TOPOLOGY = 'detergent_CG.itp'

ROLES = {
    # The production trajectories as two roles per leg, because `resolve` refuses a role two spellings satisfy: a run
    # written before 2026-12-02 holds the stage's converted `whole.xtc` and its own `run.xtc` side by side. The raw
    # role is what a run holds after the stage stopped converting (and after the migration deleted the copies).
    'pdc_trajectory': ('08_extension/prod/whole.xtc', '4_extension/prod/whole.xtc'),
    'pdc_raw_trajectory': ('08_extension/prod/run.xtc', '4_extension/prod/run.xtc'),
    'pdc_structure': ('08_extension/prod/run.gro', '4_extension/prod/run.gro'),
    # A run whose removal path is off (or that never reached the extension) still has production MD to review, and it
    # needs its own raw role: without it an assessment-only run whose converted copy was deleted had no frame source.
    'pdc_assessment_trajectory': ('06_assessment/prod/whole.xtc', '2_assessment/prod/whole.xtc'),
    'pdc_assessment_raw_trajectory': ('06_assessment/prod/run.xtc', '2_assessment/prod/run.xtc'),
    'pdc_assessment_structure': ('06_assessment/prod/run.gro', '2_assessment/prod/run.gro'),
    # A replica writes one production leg of its own; it has no equilibration or extension legs.
    'pdc_replica_trajectory': ('06_replica/prod/whole.xtc',),
    'pdc_replica_raw_trajectory': ('06_replica/prod/run.xtc',),
    'pdc_replica_structure': ('06_replica/prod/run.gro',),
}

ASSESSMENT_DIRECTORIES = ('09_final_assessment', '5_assessment')

REVIEW_SOURCES = (
    ('pdc_trajectory', 'pdc_structure'),
    ('pdc_raw_trajectory', 'pdc_structure'),
    ('pdc_assessment_trajectory', 'pdc_assessment_structure'),
    ('pdc_assessment_raw_trajectory', 'pdc_assessment_structure'),
    ('pdc_replica_raw_trajectory', 'pdc_replica_structure'),
)


def topology(root, name=None):
    """The detergent moleculetype a run simulated, from the directory its build stage wrote.

    The directory also holds the template's atomistic copy and the Martini libraries the stage copies in, so "the
    only `.itp` here" does not select on a real run; the build's own filename does.

    A replica never runs the build stage: it copies the seed's detergent topology into its own `inputs/`, the file
    its `system.top` includes, so with no `02_system/` copy that staged file answers. Without this, a replica's
    structure was drawn with its detergent left unbonded -- measured on `DDM_2ydo_160_libconf_seed-r1-3`.
    """
    from dashboard.analysis.runs import layout

    def staged(root, name):
        # The recorded name first, then the build's own filename: a replica's staged copy keeps the build's name
        # (`inputs/detergent_CG.itp`) even though its manifest records the molecule's (`FINAL_ITP: DDM.itp`).
        for wanted in (name, DETERGENT_TOPOLOGY):
            path = layout.staged_topology(root, wanted) if wanted else None
            if path is not None:
                return path
        return None

    return layout.molecule_topology(root, STAGE_DIRECTORIES['system'], DETERGENT_TOPOLOGY,
                                    'detergent topology', 'candidate detergent topology', name,
                                    when_empty=staged)


def register():
    """Add this run type's layout to the engine's registry."""
    from dashboard.analysis.runs import layout

    layout.register(roles=ROLES, stage_directories=STAGE_DIRECTORIES,
                    review_sources=REVIEW_SOURCES, topology={'pdc': topology}, assessment=ASSESSMENT_DIRECTORIES)
