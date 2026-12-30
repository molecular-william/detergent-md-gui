"""The validation analyses: the comparison, fit, surface and osmotic kinds this workspace owns.

Each row is a `dashboard.analysis.kinds.Kind`; registration is the table, so the worker, the descriptions and the
analysis control all read them through the engine's one vocabulary.
"""
from dashboard.analysis.kinds import Kind, sources_only

from .analysis.runs import ff_interactions, mapping_consistency, osmotic_pressure, overlap, refinement, surfaces, transfer_free_energy
from .analysis.validation import report as carbohydrate_validation
from .analysis.validation import targets

KINDS = (
    Kind(
        'carbohydrate-validation',
        (
            "1_AA-reference/prod/lig.gro",
            "1_AA-reference/prod/lig.xtc",
            "2_mapping/model.json",
            "4_CG_sim/prod/lig_CG.gro",
            "4_CG_sim/prod/lig_CG.xtc",
            "3_initial_CG/*.itp",
        ),
        carbohydrate_validation.run,
        "Carbohydrate validation report",
        "Three independent evidence classes are required; setup checks remain diagnostic-only.",
        "status and native evidence units",
        reads_aa_reference=True, records_gmx_version=True),

    Kind(
        'mapping-consistency',
        (
            "1_AA-reference/prod/lig.gro",
            "1_AA-reference/prod/lig.xtc",
            "2_mapping/mapped.gro",
            "2_mapping/mapped.xtc",
            "4_CG_sim/prod/lig_CG.gro",
            "4_CG_sim/prod/lig_CG.xtc",
            "3_initial_CG/*.itp",
        ),
        mapping_consistency.publish,
        "Mapping consistency",
        "A model should reproduce the atomistic structure it was built from; agreement here is not experimental evidence.",
        "nm, degrees, and distribution metrics",
        reads_aa_reference=True),

    Kind(
        'osmotic-pressure',
        (
            "01_simulate/osmotic_condition.json",
            "01_simulate/plumed.dat",
            "01_simulate/index.ndx",
            "01_simulate/md.mdp",
            "01_simulate/solute_restraint.itp",
            "01_simulate/solvated.gro",
            "01_simulate/prod/md_whole.xtc",
        ),
        osmotic_pressure.publish,
        "Osmotic pressure \u00b7 one condition",
        "The wall force the confined solute exerts, recomputed from the run's own trajectory at the paper's 1000 kJ/mol/nm2 and divided by the dividing area. The mechanism is the one the condition record names: native pull on each molecule's COM, native flat-bottom position restraints on each physical solute bead, or the legacy PLUMED walls. Both walls are reported: their mean is the pressure, and their ratio says whether the average has converged -- a one-sided load halves the mean, which is the failure the ratio exists to catch.",
        "bar, and each wall's force in kJ/mol/nm"),

    Kind(
        'transfer-free-energy',
        (
            "01_simulate/windows.json",
            "01_simulate/*/w*/prod.xvg",
        ),
        transfer_free_energy.publish,
        "Thermodynamic integration \u00b7 solvation free energy",
        "The solvation free energy of the run's single solvent from BAR over its decoupling windows, with the "
        "sign convention stated in the report. A pair of compatible runs is combined into a partition coefficient "
        "in the log P table; a single run has no transfer number of its own.",
        "kJ/mol, with the BAR uncertainty of the solvent's windows",
        records_gmx_version=True, default_for_run_types=('transfer',)),

    Kind(
        'overlap',
        (
            "2_mapping/mapped.gro",
            "2_mapping/mapped.xtc",
            "2_mapping/model.json",
            "4_CG_sim/prod/lig_CG.gro",
            "4_CG_sim/prod/lig_CG.xtc",
        ),
        overlap.publish,
        "AA/CG bead overlap",
        "The coarse-grained model should reproduce the intra-bead distance distributions of the mapped atomistic reference it was built from; agreement is internal consistency, not experimental evidence.",
        "overlap coefficient 0-1; higher is closer"),

    Kind(
        'refinement-score',
        ("5_assessment/validation.json",),
        sources_only(refinement.score),
        "Refinement score",
        "Mismatch metrics are lower-is-better; 0 means identical distributions where the scorer defines that range.",
        "native metric units",
        takes_dependencies=True),

    Kind(
        'surfaces',
        (
            "1_AA-reference/prod/lig.gro",
            "1_AA-reference/prod/lig.xtc",
            "2_mapping/model.json",
            "4_CG_sim/prod/lig_CG.gro",
            "4_CG_sim/prod/lig_CG.xtc",
        ),
        sources_only(surfaces.generate),
        "AA/CG solvent-accessible surface overlay",
        "Aligned envelopes should occupy similar regions; a snapshot is not ensemble validation.",
        "nm; visual agreement",
        reads_aa_reference=True, records_gmx_version=True),

    Kind(
        'ff-interactions',
        (),
        ff_interactions.publish,
        "Fast-Forward terms \u00b7 reference vs simulated",
        "The reference distributions Fast-Forward fitted (or a consumed revision recorded) beside the coarse-grained "
        "assessment's own. Hellinger is Fast-Forward's distance, not the mapping comparison's overlap coefficient.",
        "probability density; Hellinger 0-1, lower is closer",
        source_hook=ff_interactions.sources, default_for_run_types=('cg',)),

    Kind(
        'targets',
        (),
        targets.build,
        "Analysis targets",
        "Targets describe the comparison protocol; they are not a quality score.",
        "protocol metadata"),
)
