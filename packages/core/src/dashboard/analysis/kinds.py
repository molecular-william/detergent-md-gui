"""One row per analysis kind: its name, the sources it is handed, how it runs, and how it reads.

Four lists described the same kinds and nothing compared them -- the names in `worker.KINDS`, the source
patterns in `worker.PATTERNS`, the dispatch chain in `worker.execute`, and `metadata.DESCRIPTIONS`. They agreed about
the names and the sources. The descriptions did not: seventeen entries for the kinds, because three of them name
the evidence sections of the carbohydrate-validation report rather than analyses, and a kind missing from any one list
failed silently -- unreachable, or handed no inputs, or described under a title the code invented by replacing hyphens
with spaces, which reads exactly like a registered one.

This table is the single source. `worker` takes the names, the sources and the dispatch from it, and
`metadata.describe` takes the description, so a new kind is one row and the readers agree because they derive from one
place rather than because someone remembered four.
"""
from dataclasses import dataclass
from typing import Callable

from .runs import bartender_fit, bonded_estimate, dihedral_fit, energy_conservation, equilibration_traces, frame_series, trajectory_overview


def sources_only(function: Callable) -> Callable:
    """Adapt an analysis that reads only the sources it was handed to the `(work, payload)` shape of every row."""
    return lambda work, payload=None: function(work)


@dataclass(frozen=True)
class Kind:
    """Everything one kind is. `run` is called as `run(work, payload)` for every kind, without exception."""

    name: str
    sources: tuple[str, ...]
    run: Callable[..., object]
    title: str
    ideal_result: str
    units_or_direction: str
    #: The kind stages the shared AA reference's own trajectory as its atomistic source.
    reads_aa_reference: bool = False
    #: The kind records the resolved GROMACS build in its versions, because it runs or reads gmx.
    records_gmx_version: bool = False
    #: The kind's request may name dependencies: already-published reports it is scored against.
    takes_dependencies: bool = False
    #: The run types that get this kind without anyone asking, because the run type itself owes it rather than a
    #: person. `aa_cg` fits its own bonded parameters before it simulates anything, so the two analyses that
    #: re-derive what the fit wrote -- `dihedral-fit` and `bonded-cross-check` -- are available the moment stage 3
    #: ends and belong to every AA-CG run: both declare inputs in stages 2 and 3 only (the mapped trajectory and
    #: the topology the fit wrote), so there is no coarse-grained trajectory to wait for.
    #:
    #: A `reference` or `composition` CG run owes the same kinds but has no mapped trajectory; their producers
    #: record `skipped` with that reason rather than failing.
    #:
    #: `carbohydrate-validation` is the counter-example, named so that it stays one: it declares
    #: `4_CG_sim/prod/lig_CG.{gro,xtc}` and cannot run until the coarse-grained simulation has produced a
    #: trajectory, which is why no run type defaults to it. A type that consumes a pre-parameterized molecule
    #: (`composition`, `pdc`) fits nothing, so it defaults to no kind at all.
    default_for_run_types: tuple[str, ...] = ()
    #: Payload-driven sources the pattern list cannot name, validated and resolved against the run root.
    source_hook: Callable | None = None
    #: A kind that keeps one published series per run instead of one per attempt: the run-relative directory its
    #: producer's files are published into, replaced in place by every build. `None` means the ordinary immutable
    #: attempt tree under `analyses/<kind>/<signature>/<attempt>/`.
    stable_directory: str | None = None


TABLE: dict[str, Kind] = {row.name: row for row in (
    # The atomistic solute and its trajectory (what the fit is checked against), the mapping that
    # defines the beads, and the generated topology whose terms the fit is compared with. Optional by
    # design: nothing queues it.
    #
    # The two `1_AA-reference/prod/` names are the role the atomistic pair is staged under in the analysis work
    # directory, not files a consumer run holds: a CG run's own `stages/1_AA-reference/` carries only its stage
    # script, and the trajectory it was fitted against sits in the paired AA run at `stages/07_reference/lig.gro`
    # and `.xtc`. `worker.source_entries` supplies them from the manifest's `shared_reference` for any kind with
    # `reads_aa_reference` -- measured on run `22075892b606`, whose reference is `a54ac8f64710` -- and that
    # substitution is the only source of these two, so the producer can read the name it is handed.
    Kind(
        'bartender-fit',
        (
            "1_AA-reference/prod/lig.gro",
            "1_AA-reference/prod/lig.xtc",
            "2_mapping/model.json",
            "2_mapping/mapping.ndx",
            "3_initial_CG/*.itp",
        ),
        bartender_fit.run,
        "BARTENDER bonded fit",
        "A fitted term inside the reference ensemble's own spread reproduces the geometry the molecule has; agreement is a check against our own reference, not experimental evidence.",
        "nm, degrees, and force constants",
        reads_aa_reference=True),
    # Our fitted topology against an independent estimate taken from the frames the fit saw. The
    # draft is staged too, because a job whose fit stage skipped still has a topology, and the
    # report says which of the two answered.
    Kind(
        'bonded-cross-check',
        (
            "2_mapping/mapped.gro",
            "2_mapping/mapped.xtc",
            "2_mapping/model.json",
            "3_initial_CG/*_ff_inter.itp",
            "3_initial_CG/*initial*.itp",
            "3_initial_CG/parameterization_used.json",
        ),
        bonded_estimate.cross_check,
        "Bonded terms \u00b7 our fit against the estimate",
        "The fitted force constants beside the ones an independent equipartition estimate reads from the same frames. The two are not expected to be equal -- one is a coupled distribution-matching fit, the other is per term -- but a term we write as a rigid constraint and the estimate reads as a spring is a different molecule.",
        "nm, kJ/mol/nm^2, and which side calls each term a constraint",
        default_for_run_types=('cg',)),
    # The same inputs as the cross-check, because it asks the same kind of question of the same frames:
    # what would a criterion-driven fit say, beside what the run's own tool-chosen terms say.
    Kind(
        'dihedral-fit',
        (
            "2_mapping/mapped.gro",
            "2_mapping/mapped.xtc",
            "2_mapping/model.json",
            "3_initial_CG/*_ff_inter.itp",
            "3_initial_CG/*initial*.itp",
        ),
        dihedral_fit.publish,
        "Dihedral terms \u00b7 a criterion against the tool default",
        "For every proper dihedral the topology declares, the multiplicity and force constant an AIC/BIC-chosen cosine fit reads from the same frames, beside the ones the tool wrote. Where they disagree, the tool default is what is being questioned -- agreement is not evidence the tool chose well.",
        "degrees, kJ/mol, and a multiplicity",
        default_for_run_types=('cg',)),
    # The paper's energy-conservation test (de Jong et al., Comput. Phys. Commun. 199 (2016) 1-7, section 2.4) on a
    # run's own production leg. Every CG run owes it: it reads one `.edr` and no trajectory, and it is the
    # measurement that says whether the timestep and the non-bonded scheme are safe. The producer states the leg's
    # ensemble -- the ratio is a conservation check in NVE/NVT only -- and reads the numbers the paper quotes as the
    # scale, not as a pass mark (de Jong's recommended straight-cutoff scheme: 0.3 K and 0.12).
    Kind(
        'energy-conservation',
        energy_conservation.PRODUCTION_ENERGY,
        energy_conservation.run,
        "Energy conservation \u00b7 the paper's drift test on the production leg",
        "The temperature holds its target and the potential energy is stationary over the last 600 ps, and where the "
        "leg is NVE/NVT the conserved-energy drift divided by the potential drift is at the straight-cutoff "
        "scheme's scale rather than the shifted potential's.",
        "K, kJ/mol, and a drift ratio; lower is better",
        default_for_run_types=('cg',), records_gmx_version=True),
    # On demand only: a series is a view a person asks for with arguments, not a cadence a run owes. Its sources are
    # the payload's own files -- a chosen segment and structure -- so the pattern list is empty and `source_hook`
    # resolves and validates them, which is what makes the chosen trajectory part of the analysis identity. It is
    # also the one kind that keeps a single series per run: the panel plays one file, and every build replaces it.
    Kind(
        'frame-series',
        (),
        frame_series.run,
        "Trajectory frame series",
        "A series plays the run's own trajectory as a sampled view for inspection; it measures nothing and does not "
        "establish convergence.",
        "nm and ns; frames sampled over the trajectory's own time",
        source_hook=frame_series.sources, stable_directory='analyses/frame-series'),
    # A protein-detergent run owes the first look at its own production leg: the PDC analysis tab shows it beside
    # `pdc-structure`, and the source hook picks the run's latest playable segment and stages exactly it. Every
    # other run type still queues it by hand; a type that names none owes nothing.
    Kind(
        'trajectory-overview',
        (),
        trajectory_overview.run,
        "Trajectory overview",
        "A first look at one segment: RMSD, radius of gyration, the largest aggregate, production energy, and the "
        "equilibration stage traces (minimisation potential, NVT temperature, NPT pressure).",
        "nm and ns; the sampled series and their block-averaged means",
        source_hook=trajectory_overview.sources, default_for_run_types=('pdc',)),
    # On demand: one stack of three traces per equilibration leg, read from that leg's own `.edr` through the same
    # reader the trajectory overview uses. It is a diagnostic view, not a validation: it draws what each leg recorded,
    # and a leg the run never wrote is absent rather than borrowed from another file.
    Kind(
        'equilibration-traces',
        equilibration_traces.SOURCES,
        equilibration_traces.run,
        "Equilibration traces",
        "Each equilibration leg's potential, temperature and pressure sit near the targets the run recorded. This is a "
        "diagnostic view of what each leg's own energy file held, not a validation.",
        "kJ/mol, K and bar against time (ps), or against step for minimisation",
        records_gmx_version=True),
)}


def register(rows) -> None:
    """Add the kinds one feature owns, refusing a second declaration of a name.

    The table is the registration: `worker` and `metadata` read it through this module, so a row added here is
    reachable everywhere a built-in one is.
    """
    for row in rows:
        if row.name in TABLE:
            raise ValueError(f'analysis kind {row.name!r} is already registered')
        TABLE[row.name] = row


def known(kind: str) -> bool:
    """Whether a kind is registered. The one answer, because the table is the one registration."""
    return kind in TABLE


def default_for(run_type: str) -> list[str]:
    """The kinds a run of `run_type` gets without anyone asking, in table order.

    `analysis_coordinator` queues these once a run's stages finish, so a run type's own checks arrive without a
    person knowing their names. A run type nobody defaulted a kind for gets an empty list rather than an error:
    "this run type asks for no analysis of its own" is a state, not a mistake.
    """
    return [row.name for row in TABLE.values() if run_type in row.default_for_run_types]
