"""The pdc analyses: the kinds this feature owns, registered through `Feature(kinds=...)`.

A kind is one row of `dashboard.analysis.kinds.Kind`; registration is the table, so the worker, the descriptions and
the analysis control read them through the engine's one vocabulary. `pdc-structure` is the first: it resolves the
run's own production leg through its `source_hook`, so the chosen trajectory is part of the analysis identity.

The four kinds every pdc run owes its reader -- structure, protein dynamics, interaction energy and the core
trajectory overview -- declare `default_for_run_types=('pdc',)`, so a completed run queues them without anyone
pressing a button. The panel's Recompute exists only to re-run the structure with changed thresholds, which is a
different payload and so a different attempt; its drain is also the door for a run that predates a kind.
"""
from dashboard.analysis.kinds import Kind

from .analysis.runs import comparison, convergence, dynamics, interaction_energy, structure

KINDS = (
    Kind(
        'pdc-structure',
        (),
        structure.run,
        "Structure \u00b7 shape, size, radial distribution, contacts and surface",
        "Radius of gyration, the run's own micelle size, radial distributions, bead contacts, the protein's "
        "hydrophilic/hydrophobic surface with detergent occlusion, and the two most persistently bound detergents' "
        "head-group positions from one bounded sample of the production leg. It measures the sampled frames and "
        "establishes no convergence.",
        "nm, molecules, nm², and bead counts",
        records_gmx_version=True,
        default_for_run_types=('pdc',),
        source_hook=structure.sources),
    Kind(
        'pdc-dynamics',
        (),
        dynamics.run,
        "Dynamics \u00b7 protein RMSD, RMSF, principal components and detergent mobility",
        "The protein backbone's root-mean-square deviation from the shape the run spent most of its time in, its "
        "per-residue root-mean-square fluctuation, the first eight principal components' share of the motion, and two "
        "randomly drawn detergents' terminal head bead positions in that reference frame, from the sample "
        "pdc-structure already published. It measures one run and establishes no convergence.",
        "nm and fraction of variance",
        records_gmx_version=True,
        default_for_run_types=('pdc',),
        source_hook=dynamics.sources),
    Kind(
        'pdc-interaction-energy',
        (),
        interaction_energy.run,
        "Interaction energy \u00b7 receptor—detergent, receptor—receptor, receptor—water",
        "Short-range Lennard-Jones and reaction-field Coulomb energies between the receptor and the detergent, the "
        "receptor itself, and water, from a bounded rerun of the sampled production frames. It is not a decomposition "
        "of the total potential and not a binding free energy.",
        "kJ/mol",
        records_gmx_version=True,
        default_for_run_types=('pdc',),
        source_hook=interaction_energy.sources),
    Kind(
        'pdc-comparison',
        (),
        comparison.run,
        "Comparison \u00b7 pinned runs side by side",
        "The pinned runs' published records read at the attempts the comparison names: the four contact rows, the "
        "protein–head and protein–tail radial-distribution peaks and the distance between them, the receptor "
        "energies, and the least-squares fit against the measured values the reader typed. It records a comparison; "
        "it establishes no validation.",
        "molecules, bead pairs, nm, kJ/mol",
        source_hook=comparison.sources),
    Kind(
        'pdc-convergence',
        (),
        convergence.run,
        "Convergence \u00b7 a seed's replicas and their ensemble spread",
        "Each completed replica's published structure series and last-window means, with the ensemble mean and "
        "standard error of the mean across replicas at every time bin. It compares a seed's replicas from the "
        "records they published and reports the numbers; it applies no tolerance and does not declare convergence, "
        "so scientifically_validated is false.",
        "nm, nm\u00b2, molecules, bead pairs, and g(r); a spread across replicas, never a pass mark",
        source_hook=convergence.sources),
)
