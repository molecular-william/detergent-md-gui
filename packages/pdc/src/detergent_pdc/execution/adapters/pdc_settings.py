"""The pdc settings vocabulary: defaults, specs, MDP profiles, normalisers and payload validation.

Relocated from `pdc.py` without changing behaviour; `pdc.py` re-exports every name here, so callers keep importing
from the adapter. This module owns the numbers a run records and the rules that bound them, not the stages that use
them: the catalogue, preparation, the MDP writers and the replica protocol stay in `pdc.py`.
"""
from dashboard.execution.mdp import PROFILES
from dashboard.execution.settings import normalize
from detergent_pdc.execution.adapters import pdc_box, pdc_placement, pdc_protein

DEFAULTS = {'salt_molar': 0.15, 'aggregation_number': 150, 'assessment_ns': 100, 'extension_ns': 900,
            'selection_threshold_fraction': 0.10, 'attempts_max': 3, 'box_margin_nm': 2.0,
            # How much smaller than the cell the region the detergents are drawn in is, in total in each
            # dimension: half of it comes off each wall. 0 is the cell's own box. A run prepared before this
            # setting has no key, and the build reads a missing one as 0.0 so it rebuilds its own region.
            'placement_margin_nm': pdc_placement.DEFAULT_PLACEMENT_MARGIN_NM,
            # The radius of the sphere an empty pre-assembled micelle's head sites are placed on. The placement's own
            # constant, so the default is stated once: with a protein the measurement decides and this is only a floor.
            'radius_nm': pdc_placement.DEFAULT_RADIUS_NM,
            # The historical rectangular cell, or one of the validation panel's four single-edge shapes.
            'box_shape': pdc_box.DEFAULT_SHAPE,
            # No `initial_z_nm` entry: a blank starting-box z is "nothing stated" -- the build's insertion box keeps
            # its reviewed 6.0 nm, and the box the stage writes derives its own z. A stated z is a floor.
            'contact_nm': 0.6,
            # The strength of every protein-water Lennard-Jones well, as a factor on the published Martini 3 epsilon:
            # 1.0 is the force field as installed (the build writes no override block at all), and a value below 1
            # weakens the pair without touching protein-protein, protein-detergent or water-water terms. The
            # literature's 0.9 was used to stop a detergent leaving its micelle for the protein surface instead.
            'protein_water_scale': 1.0,
            # The protein elastic network is always on; these three numbers are its martinize2 tunables, with the
            # protocol's original values as defaults (Fc 1000 kJ/mol/nm^2, upper cutoff 1.0 nm, residue separation 3
            # -- Martini 3's force-field default). An older run with no keys builds exactly as it did before.
            'protein_elastic_force_constant': pdc_protein.FORCE_CONSTANT,
            'protein_elastic_cutoff_nm': pdc_protein.UPPER_BOUND_NM,
            'protein_elastic_residue_separation': pdc_protein.RESIDUE_SEPARATION,
            # The belt's extra stand-off from the protein's measured transmembrane-cylinder surface, in nm. 0 is
            # exactly the geometry every belt had before this setting existed, and the sphere never reads it.
            'belt_gap_nm': 0.0,
            # The belt's own packing: the minimum distance between any bead of one detergent's body and any bead of
            # another's (0 disables it), and the axial half-window over which a site's local protein surface is
            # measured. Both are belt-only; the sphere and self-assembly never read them, and they mirror
            # `pdc_placement`'s constants.
            'min_body_gap_nm': 0.3, 'belt_axial_window_nm': 0.75,
            # The belt's vertical spread in nm: the band's **total** height, so 4.0 spans +/-2 nm about the
            # cylinder's mid-plane (the user's 2026-11-25 clarification). The two retired spellings below are still
            # read for a payload written before this change -- the half-height and the oldest multiple of the
            # detergent's length -- and `_numbers` keeps either when a payload states it without this key, so an
            # older run, clone or preset keeps the band it was placed with.
            'belt_vertical_spread_nm': 4.0,
            # The retired multiple of the detergent's own length. 1.1 was the old reviewed value; 2.0 widened the
            # band so the belt covered more of the membrane.
            'belt_vertical_spread': 2.0,
            # A uniform translation of the belt along the membrane normal; 0 is the reviewed placement.
            'belt_offset_nm': 0.0,
            # How far beyond the belt's own median sideways distance a placed head has to be before the far-head
            # repair re-tries it, in nm. 0.75 nm is the default; 0 disables the repair. The retry heights themselves
            # are the module's fixed 0.5/1.0/1.5 nm steps, not a setting.
            'belt_outlier_distance_nm': 0.75,
            'minimisation_steps': 200000, 'nvt_ps': 500, 'npt_ps': 4500,
            # The CG production legs' own numbers. They are written from `pdc-assessment-v1`/`pdc-extension-v1`,
            # whose reviewed profile leaves exactly these to the run; the equilibration and restart profiles keep
            # their own reviewed values, so an untouched run is the physics the templates stated.
            'nstlog': 100, 'nstenergy': 100, 'nstxtcout': 100, 'xtc_precision': 1000, 'nstcomm': 100,
            'verlet_buffer_tolerance': 0.005, 'rlist': 1.35, 'rcoulomb': 1.1, 'rvdw': 1.1,
            # The production legs' physics, shared by assessment and extension. The reviewed production profile
            # leaves exactly these to the run (40 steps, 300 K, 1.0 ps, 1 bar, 12 ps, 4.5e-5), so naming the
            # defaults renders the reviewed file byte for byte.
            'pdc_production_nstlist': 40, 'pdc_production_ref_t': 300, 'pdc_production_tau_t': 1.0,
            'pdc_production_ref_p': 1.0, 'pdc_production_tau_p': 12.0, 'pdc_production_compressibility': 4.5e-5,
            # The two equilibration legs' own physics: each reviewed profile states these same values, so an
            # untouched run still renders its reviewed file. The minimisation has no entry because it is not
            # integrated and keeps the reviewed neighbour-list floor of its own file.
            'pdc_nvt_nstlist': 40, 'pdc_nvt_ref_t': 300, 'pdc_nvt_tau_t': 1.0,
            'pdc_npt_nstlist': 40, 'pdc_npt_ref_t': 300, 'pdc_npt_tau_t': 1.0,
            'mdrun_ntomp': 8, 'mdrun_ranks': 1, 'mdrun_nb': 'auto', 'mdrun_update': 'auto',
            # Which generator places the detergents. A string, not a number, so it has no SETTING_SPECS bound and is
            # validated in `validate_payload` instead; its presence here is what lets a caller's choice survive the
            # settings filter and reach the build. `lattice` is the default so no existing run's placement moves.
            'placement_mode': 'lattice',
            # The CHARMM-GUI paper's water thickness, in nm: the only margin its cell formula adds. Read by the
            # `charmm-gui` placement alone; a belt or self-assembly run records it and never uses it.
            'water_thickness_nm': 1.5,
            # Which subunits go into the simulation, and whether the back-map runs. `protein_chains` is `None` for
            # every chain -- so an existing caller, which never sends it, keeps the whole file -- and a list of ids
            # when a caller chooses; `backmap` is `False` because converting to all-atom is the expensive half of CG2AT2
            # and the CG system is the run's own product. Both are choices rather than numbers and are validated in
            # `validate_payload` (shape) and `prepare` (against the file).
            #
            # `prepare_protein` is the plan's step 1 and it is **on** by default: a deposited file whose side chains are
            # incomplete coarse-grains into beads with no position, and the placement then refuses the whole build, so
            # the run that skips the step is the exception rather than the rule. A caller that has never heard of the
            # setting gets its protein rebuilt and protonated by PDB2PQR before martinize2 reads it.
            #
            # "On" cannot mean "refuses when the tool is absent", though: a default that no machine is obliged to
            # satisfy would block every run on a box without `pdb2pqr`. The stage therefore skips by name when the
            # tool is not resolvable, and refuses only when a tool it did resolve could not prepare the structure.
            'protein_chains': None, 'backmap': False, 'prepare_protein': True,
            # How the detergents' bodies are drawn: `None` stamps the template's one molecule, which is every build
            # before this setting existed; otherwise a spec naming source runs (build) or a stored library's key and
            # digest (reference). A choice rather than a number, so `validate_payload` normalises it where the
            # library package can say what is wrong.
            'conformation_library': None,
            # The removal/assessment pipeline is a choice: off by default, which is one plain CG MD leg after NPT with
            # no assessment/removal/extension/final assessment. On turns that chain on for a run that asks for it; a
            # caller that sends nothing gets the short chain.
            'remove_out_of_micelle': False,
            # The device this run's mdrun uses. Here rather than in the AA half's vocabulary because a pdc run has
            # no AA half and this is the only table its own normalizer reads; the value is one index.
            'mdrun_gpu': 0,
            # A checkpoint every ten minutes of wall time, the project's cadence: a failed leg loses at most that
            # much sampling to Restart, and every pdc run records the number its mdrun was given.
            'mdrun_cpt': 10,
            # mdrun's progress line ("step N, remaining wall clock time") every 100 steps, GROMACS' own default:
            # recorded so the log's cadence is the run's number, and shown in the Execution section of the form.
            'mdrun_stepout': 100,
            # ``gmx pdb2gmx -vsite``, passed by the back-map wrapper to every pdb2gmx CG2AT2 runs. A string choice
            # rather than a number, advertised in ``CHOICE_SPECS`` so ``runs.py:queue`` keeps it. ``none`` is the
            # default: a run or clone written before this setting existed back-maps exactly as it did before.
            'protein_vsite': 'none',
            # Whether each dynamics leg holds the protein's backbone with the POSRES block martinize2 wrote. One
            # choice per leg, because the define is per mdp: the minimisation and the NPT leg hold the backbone by
            # default (the reference bilayer protocol's window), the NVT leg does not, and the assessment and
            # extension legs are always released -- they are the sampling that is judged and back-mapped, and a
            # restraint there would be measured as a property of the model. A run prepared before the split states
            # the window once (`pdc_restrain_protein`), and `prepare` translates it: yes is the minimisation and
            # NPT legs, no is neither.
            'pdc_posres_min': 'yes', 'pdc_posres_nvt': 'no', 'pdc_posres_npt': 'yes',
            # The minimisation's own steepest-descent knobs. The profile states the same reviewed values, so an
            # untouched run renders the reviewed file; a run that states one replaces it.
            'pdc_minimisation_emtol': 100.0, 'pdc_minimisation_emstep': 0.001,
            # The NPT leg's barostat. The reviewed profile states exactly these values (c-rescale, isotropic,
            # 1 bar, 4 ps, 4.5e-5), so naming the defaults renders the reviewed file byte for byte; each is an
            # override of its own leg only. The production leg's own barostat is the separate `pdc_production_*`
            # trio above and is untouched by any of these.
            'pdc_npt_pcoupl': 'c-rescale', 'pdc_npt_pcoupltype': 'isotropic',
            'pdc_npt_ref_p': 1.0, 'pdc_npt_tau_p': 4.0, 'pdc_npt_compressibility': 4.5e-5}


# The replica protocol's fixed numbers. A seed is 10 ns of unrestrained production, a replica 300 ns, and a family is
# five of them unless the panel or the engine states otherwise. They are constants rather than `DEFAULTS` entries
# because a single production run has neither a seed duration nor a family, and its settings must not record numbers it
# never used.
SEED_NS_DEFAULT = 10
REPLICA_NS_DEFAULT = 300
REPLICA_COUNT_DEFAULT = 5

# A run's protocol role: the single production run every earlier pdc run was (the default), a short seed whose final
# state a family starts from, or one replica of that family. `protocol_role` is the stored spelling, `pdc_protocol` the
# panel's, translated by `_ALIASES`.
PROTOCOL_ROLE = 'protocol_role'
SEED_ROLE = 'seed'
REPLICA_ROLE = 'replica'
ROLES = ('single', SEED_ROLE, REPLICA_ROLE)
#: The protocol's own settings: a replica inherits the seed's physics but never its role or its family fields.
PROTOCOL_SETTINGS = (PROTOCOL_ROLE, 'seed_ns', 'seed_run_id', 'replica_index', 'replica_count', 'replica_seed',
                      'replica_ns')


# The replica's MDP and the reviewed profile behind that file; the stage's own names stay in `pdc.py`.
REPLICA_MDP = 'replica.mdp'
REPLICA_PROFILE = 'pdc-replica-v1'


# Values a spec allows as a fraction but that the builders use as counts or seeds.
# Canonical settings that are counts, not sizes: a supplied value is stored as an `int`, so the run's record says `120`
# rather than `120.0`. `aggregation_number` was missing here while `validate_payload` refused anything that was not an
# `int`, so the normalizer turned every supplied aggregation number into a float and the validator then rejected the
# record the normalizer had just written -- no pdc build with an aggregation number could get past `prepare`.
_INTEGRAL = ('seed', 'minimisation_steps', 'mdrun_gpu', 'mdrun_cpt', 'mdrun_stepout', 'aggregation_number',
             'attempts_max', 'protein_elastic_residue_separation',
             'nstlog', 'nstenergy', 'nstxtcout', 'xtc_precision', 'nstcomm', 'nstlist',
             'pdc_nvt_nstlist', 'pdc_npt_nstlist', 'pdc_production_nstlist',
             'mdrun_ntomp', 'mdrun_ranks',
             # The replica family's fields the engine sets: a count, a 1-based position and the velocity seed.
             'replica_count', 'replica_index', 'replica_seed')
# The refusal each count carries, so a fractional value is named rather than floored. `seed` has a spec and no
# default: a run that names none lets the builder choose, so an absent key stays absent.
_INTEGRAL_MESSAGES = {key: f'{key} must be an integer' for key in _INTEGRAL}


# One shape across every run type: (label, lo, hi). Numbers only; a choice would need the registry, so it is
# validated in validate_payload where the templates are actually known.
SETTING_SPECS = {
    'pdc_assessment_ns': ('CG assessment duration (ns)', 1, 100000),
    'pdc_extension_ns': ('CG extension duration (ns)', 1, 1000000),
    # The replica protocol. A seed's production leg is `pdc_seed_ns` long; each replica is `pdc_replica_ns` long and a
    # family is `pdc_replica_count` runs. The builder spellings (`seed_ns`, `replica_ns`) are reached through
    # `_ALIASES`/`_SPEC_BY_NUMBER`; the engine's own row fields are advertised under their builder names so
    # `normalize_settings` accepts them before a replica row is written.
    'pdc_seed_ns': ('Seed duration (ns)', 1, 100000),
    'pdc_replica_ns': ('Replica length (ns)', 1, 10000),
    'pdc_replica_count': ('Replica count', 2, 20),
    'replica_index': ('Replica index', 1, 1000),
    'replica_seed': ('Replica velocity seed', 1, 2147483646),
    'pdc_seed': ('Random seed', 1, 2147483646),
    'aggregation_number': ('Detergent aggregation number', 1, 1000),
    'salt_molar': ('Salt concentration (M)', 0.0, 5.0),
    # A factor on the well depth, not a term of its own: 1.0 leaves the force field untouched.
    'protein_water_scale': ('Protein-water interaction scale', 0.5, 1.5),
    # The always-on protein elastic network's martinize2 flags: the spring stiffness, the distance cutoff beyond
    # which no spring is added, and the minimum residue separation along the chain (a count, not a size).
    'protein_elastic_force_constant': ('Protein elastic-network force constant (kJ/mol/nm^2)', 1, 1000000),
    'protein_elastic_cutoff_nm': ('Protein elastic-network cutoff (nm)', 0.1, 5.0),
    'protein_elastic_residue_separation': ('Protein elastic-network residue separation', 0, 1000),
    # The CHARMM-GUI torus's own margin: the water between the complex and the cell face, in nm. Shown only for that
    # initialisation style; the other two keep their derived boxes.
    'water_thickness_nm': ('Water thickness (nm)', 0.5, 5.0),
    'box_margin_nm': ('Box margin (nm)', 0.5, 10.0),
    # The region the detergents are placed in is this much smaller than the cell, in total per dimension (half
    # off each wall). 0 states the cell's own box; a run prepared before the setting has no key and builds 0.0.
    'placement_margin_nm': ('Placement margin (nm)', 0.5, 10.0),
    'initial_z_nm': ('Initial z box (nm)', 1.0, 50.0),
    # The sphere the empty micelle's head sites sit on. A protein build measures its own shell, where this is a floor;
    # the count is independent, and the placement's gates refuse an arrangement that cannot fit.
    'radius_nm': ('Micelle radius (nm)', 1.0, 20.0),
    # A stated starting box in x/y, as a floor rather than a ceiling: a number below the protein's own footprint plus
    # the margin does not shrink the box (`pdc_box.initial_box`). Deliberately no `DEFAULTS` entry, like the per-leg
    # timesteps: a blank field is the derived footprint, never zero, and a missing key was every run before this one.
    'initial_x_nm': ('Initial x box (nm - dimension)', 1.0, 50.0),
    'initial_y_nm': ('Initial y box (nm - dimension)', 1.0, 50.0),
    'contact_nm': ('Micelle contact distance (nm)', 0.1, 2.0),
    # The belt's extra stand-off from the measured cylinder surface. Belt-only: a sphere placement never reads it,
    # so 0 keeps every previous geometry byte for byte.
    'belt_gap_nm': ('Belt-protein gap (nm)', 0.0, 5.0),
    # The belt's own packing gates. 0 is today's head-site-only packing for the body gap; the axial window is the
    # half-height over which one site's local protein surface is measured.
    'min_body_gap_nm': ('Minimum body-bead distance (nm)', 0.0, 2.0),
    'belt_axial_window_nm': ('Local surface axial window (nm)', 0.1, 5.0),
    # The belt's vertical spread in nm, the band's **total** height (4 nm = +/-2 nm about the mid-plane), which is
    # what the form states and what the 2026-11-25 default means. Two retired spellings stay advertised so an old
    # payload, clone or preset still validates: the half-height, and the oldest multiple of the detergent length.
    'belt_vertical_spread_nm': ('Vertical spread (nm)', 1.0, 20.0),
    'belt_vertical_half_nm': ('Vertical spread (nm - half-height, retired)', 0.5, 10.0),
    'belt_vertical_spread': ('Vertical spread (x detergent length - retired)', 0.5, 5.0),
    'belt_offset_nm': ('Belt vertical offset (nm)', -2.0, 2.0),
    # The far-head repair's trigger: a placed head this far beyond the belt's median sideways distance is re-tried.
    # 0 turns the repair off; the bounds keep it a meaningful distance rather than a fraction of the molecule.
    'belt_outlier_distance_nm': ('Outlier distance (nm)', 0.0, 5.0),
    'selection_threshold_fraction': ('Removal threshold (fraction)', 0.0, 1.0),
    # The CG production legs' output cadence and cut-offs. The reviewed profiles leave these to the run; the
    # equilibration and restart profiles keep their own values. The production neighbour list, temperature and
    # ensemble targets are the per-leg `pdc_production_*` names below.
    'nstlog': ('Log interval (steps)', 1, 1000000),
    'nstenergy': ('Energy interval (steps)', 1, 1000000),
    'nstxtcout': ('Trajectory interval (steps)', 1, 1000000),
    'xtc_precision': ('Trajectory precision', 1, 1000000),
    'nstcomm': ('Centre-of-mass removal (steps)', 1, 1000000),
    'verlet_buffer_tolerance': ('Verlet buffer tolerance', 0.0, 0.1),
    'rlist': ('Neighbour cut-off (nm)', 0.1, 5.0),
    'rcoulomb': ('Coulomb cut-off (nm)', 0.1, 5.0),
    'rvdw': ('van der Waals cut-off (nm)', 0.1, 5.0),
    # The run-wide names the per-leg split retired. Still advertised so an old payload, preset or clone validates;
    # `_numbers` translates each onto its production name, and a run never records them.
    'nstlist': ('Neighbour list rebuild (steps)', 1, 10000),
    'ref_t': ('Temperature (K)', 200.0, 500.0),
    'tau_t': ('Thermostat coupling (ps)', 0.01, 100.0),
    'ref_p': ('Pressure (bar)', 0.1, 100.0),
    'tau_p': ('Barostat coupling (ps)', 0.1, 100.0),
    'compressibility': ('Compressibility (bar^-1)', 0.0, 1.0),
    # Each leg's own neighbour-list rebuild, temperature and thermostat coupling. Every reviewed profile states these
    # same numbers (40, 300 K, 1.0 ps), so an untouched run renders its reviewed file byte for byte; the bounds are
    # the CG precedent's.
    'pdc_nvt_nstlist': ('CG NVT neighbour-list rebuild', 1, 10000),
    'pdc_nvt_ref_t': ('CG NVT temperature (K)', 200, 500),
    'pdc_nvt_tau_t': ('CG NVT thermostat coupling (ps)', 0.01, 100),
    'pdc_npt_nstlist': ('CG NPT neighbour-list rebuild', 1, 10000),
    'pdc_npt_ref_t': ('CG NPT temperature (K)', 200, 500),
    'pdc_npt_tau_t': ('CG NPT thermostat coupling (ps)', 0.01, 100),
    # The production legs share one physics set between the assessment and the extension files.
    'pdc_production_nstlist': ('CG production neighbour-list rebuild', 1, 10000),
    'pdc_production_ref_t': ('CG production temperature (K)', 200, 500),
    'pdc_production_tau_t': ('CG production thermostat coupling (ps)', 0.01, 100),
    'pdc_production_ref_p': ('CG production pressure (bar)', 0.1, 100),
    'pdc_production_tau_p': ('CG production barostat coupling (ps)', 0.1, 100),
    'pdc_production_compressibility': ('CG production compressibility (bar^-1)', 0, 1),
    # One timestep per dynamics leg, in fs, and deliberately no `DEFAULTS` entry: unset is the reviewed profile's
    # own number (5 fs equilibration, 20 fs production), so an untouched run renders the reviewed file. A run that
    # names one keeps its duration in ps and changes only the step count that duration becomes. The equilibration
    # legs have a physical floor but no upper bound: the user decides the timestep.
    'pdc_nvt_dt_fs': ('CG NVT timestep (fs)', 0.5, None),
    'pdc_npt_dt_fs': ('CG NPT timestep (fs)', 0.5, None),
    'pdc_assessment_dt_fs': ('CG assessment timestep (fs)', 0.5, 50),
    'pdc_extension_dt_fs': ('CG extension timestep (fs)', 0.5, 50),
    # The two settings the per-leg split retired. Still advertised so a payload, preset or clone written before the
    # split validates, and translated into the four above in `_numbers`; a run never renders them.
    'pdc_equil_dt_fs': ('Equilibration timestep (fs)', 0.5, 20),
    'pdc_production_dt_fs': ('Production timestep (fs)', 0.5, 50),
    'mdrun_ntomp': ('mdrun OpenMP threads per rank', 1, 72),
    'mdrun_ranks': ('mdrun MPI ranks', 1, 72),
    # The three equilibration legs, in steps of steepest descent and picoseconds of MD. `0` is a request for none of
    # that leg rather than a very short one: `prepare` writes no directory and no script for it, and the manifest
    # records it skipped with its reason.
    'pdc_minimisation_steps': ('CG minimisation steps', 0, 1000000),
    # The minimisation's convergence threshold and initial step, in GROMACS' own units. The reviewed profile states
    # the same numbers, so a run that names neither renders the reviewed file; the bounds are the range the form
    # offers and the adapter accepts.
    'pdc_minimisation_emtol': ('Minimisation tolerance (kJ mol^-1 nm^-1)', 0.1, 10000),
    'pdc_minimisation_emstep': ('Minimisation initial step (nm)', 0.0001, 0.01),
    'pdc_nvt_ps': ('CG NVT equilibration (ps)', 0, 1000000),
    'pdc_npt_ps': ('CG NPT equilibration (ps)', 0, 1000000),
    # The NPT leg's barostat numbers. The profile states the reviewed values (1 bar, 4 ps, 4.5e-5), so these are
    # overrides of the equilibration leg only; production's own trio is named above and is never reached from here.
    'pdc_npt_ref_p': ('NPT target pressure (bar)', 0.1, 100),
    'pdc_npt_tau_p': ('NPT barostat coupling (ps)', 0.1, 100),
    'pdc_npt_compressibility': ('NPT compressibility (bar^-1)', 0.0, 1.0),
    # An index into the devices the host reports, and the check that matters is against those, at prepare.
    'mdrun_gpu': ('mdrun GPU device', 0, 64),
    # The checkpoint cadence, in minutes. No entry in `DEFAULTS`, so a run that names none writes no flag and keeps
    # GROMACS' own 15 minutes; a supplied one is kept for `workflow`'s one flag builder.
    'mdrun_cpt': ('Checkpoint interval (minutes)', 1, 100000),
    # Steps between mdrun's progress lines. GROMACS' own default is 100, which every earlier pdc run already logged.
    'mdrun_stepout': ('Output log interval (steps)', 1, 1000000),
}


#: The four per-leg timestep settings, one per dynamics leg. The form states femtoseconds and the MDP writes ps, so
#: one division by 1000 sits between them, in `_dt_ps`.
NVT_TIMESTEP = 'pdc_nvt_dt_fs'
NPT_TIMESTEP = 'pdc_npt_dt_fs'
ASSESSMENT_TIMESTEP = 'pdc_assessment_dt_fs'
EXTENSION_TIMESTEP = 'pdc_extension_dt_fs'
#: The two settings the per-leg split retired. Read in `_numbers` and translated to the four above, never rendered.
RETIRED_EQUIL_TIMESTEP = 'pdc_equil_dt_fs'
RETIRED_PRODUCTION_TIMESTEP = 'pdc_production_dt_fs'
#: The run-wide physics the same split retired, each translated onto the production name it now belongs to. The
#: equilibration legs do not read them: their own defaults are the reviewed profiles' values.
RETIRED_PHYSICS = {'nstlist': 'pdc_production_nstlist', 'ref_t': 'pdc_production_ref_t',
                   'tau_t': 'pdc_production_tau_t', 'ref_p': 'pdc_production_ref_p',
                   'tau_p': 'pdc_production_tau_p', 'compressibility': 'pdc_production_compressibility'}
#: Each integrated equilibration leg's own physics, mapped to the MDP option it writes. The minimisation is absent:
#: it is not integrated, so it keeps the reviewed neighbour-list floor of its own file.
LEG_PHYSICS = {'nvt': {'nstlist': 'pdc_nvt_nstlist', 'ref-t': 'pdc_nvt_ref_t', 'tau-t': 'pdc_nvt_tau_t'},
               'npt': {'nstlist': 'pdc_npt_nstlist', 'ref-t': 'pdc_npt_ref_t', 'tau-t': 'pdc_npt_tau_t'}}

# What each equilibration leg's shared script has to know: the mdp it runs, the phase it copies its system from, the
# reviewed profile that mdp is written from, and the setting that turns into steps. Keyed by the stage's own name, so
# the declaration in `STAGES`, the generated `inputs/<stage>.json` record and the script cannot name two different legs.
LEGS = {
    'Energy minimisation': {
        'key': 'minimisation', 'mdp': 'minimisation.mdp', 'profile': 'pdc-minimisation-v1',
        'setting': 'minimisation_steps', 'solvate': True,
        'from': '02_system',
        'purpose': 'solvate the built system, add its ions, and relax it before any dynamics',
        'reason': 'the run asks for 0 minimisation steps, so this stage has nothing to do'},
    'NVT equilibration': {
        'key': 'nvt', 'mdp': 'nvt.mdp', 'profile': 'pdc-nvt-v1', 'setting': 'nvt_ps', 'seed_velocities': True,
        'timestep': NVT_TIMESTEP,
        'from': '03_minimisation',
        'purpose': 'hold the system at fixed volume while the thermostat brings it to 300 K',
        'reason': 'the run asks for a 0 ps NVT equilibration, so this stage has nothing to do'},
    'NPT equilibration': {
        'key': 'npt', 'mdp': 'npt.mdp', 'profile': 'pdc-npt-v1', 'setting': 'npt_ps',
        'timestep': NPT_TIMESTEP,
        'checkpoint': '../04_nvt/system.cpt',
        'from': '04_nvt',
        'purpose': 'hold the system at 1 bar so the box reaches its density before production',
        'reason': 'the run asks for a 0 ps NPT equilibration, so this stage has nothing to do'},
}
# The legs' reviewed physics is `dashboard/execution/mdp/profiles.py:PDC_LEG_PROFILES`, one profile per leg, keyed in
# `LEGS` by the mdp file name the stage reads.


def _role(settings) -> str:
    """The protocol role a run states; absent is the single production run every earlier pdc run was."""
    if not isinstance(settings, dict):
        return 'single'
    return str(settings.get(PROTOCOL_ROLE) or 'single')


def normalize_chains(value):
    """A chain selection as a list of ids, or `None` for every chain.

    Two spellings reach here: the panel sends a list, and a query or a form may send `"A,B"`. An empty selection, or
    none at all, is `None` -- every chain -- which is what keeps an existing caller's build unchanged. Anything else
    is refused rather than coerced: a number or a dict is not a chain, and a dropped one would build a system the
    caller did not ask for.
    """
    if value is None:
        return None
    if isinstance(value, str):
        value = [part.strip() for part in value.split(',')]
    if not isinstance(value, (list, tuple)):
        raise ValueError(f'a protein chain selection must be a list of chain ids, not {value!r}')
    chains = [str(chain).strip() for chain in value]
    if not all(chains):
        raise ValueError('a protein chain selection cannot name an empty chain id')
    return chains or None


def _count(value):
    """A whole number from a payload that may carry it as a float, or `None` if it is not one.

    A JSON number arrives as `int` when the panel sends `Number('120')`, but a record written before the normalizer kept
    counts integral carries `120.0`, and a value that came through a float is still the integer the builders want. A
    string is not: the payload states numbers, and `'120'` would reach an MDP as text.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def validate_payload(payload):
    """The choices a build must carry, checked where the protocol can see them.

    Numbers that also appear in SETTING_SPECS are range-checked there; this validates what they mean: a seed that
    is a positive integer rather than a float, an aggregation number that is a count rather than a size, and the
    choices that are not numbers -- which generator places the detergents, which subunits go into the system,
    whether the back-map runs, and how the detergents' bodies are drawn. The chain list's ids are checked against
    the file in `prepare`, which is the first place the file is resolved; a conformation library's spec is
    normalised here, in the library package's own words, and its sources are validated against the runs when
    `prepare` resolves it.
    """
    if not isinstance(payload, dict):
        raise ValueError('pdc payload must be an object')
    # The builder's own policy: every build requires an integer seed, so a missing one is an error rather than a
    # default that would make two builds look comparable when they are not.
    seed = _count(payload.get('seed'))
    if seed is None or seed < 1:
        raise ValueError('pdc seed must be a positive integer')
    aggregation = _count(payload.get('aggregation_number', DEFAULTS['aggregation_number']))
    if aggregation is None or aggregation < 1:
        raise ValueError('pdc aggregation number must be a positive integer')
    try:
        salt = float(payload.get('salt_molar', DEFAULTS['salt_molar']))
    except (TypeError, ValueError) as exc:
        raise ValueError('pdc salt concentration must be a number') from exc
    if salt < 0:
        raise ValueError('pdc salt concentration cannot be negative')
    # Which generator places the detergents: a choice, so it is checked where the builder's own vocabulary is known
    # rather than in a numeric SETTING_SPECS bound. The import is lazy because `pdc_placement` pulls `micelle/__init__`
    # (the builder CLI, ~115 ms) and the route layer imports this module at startup; the placement module is otherwise
    # only reached through `prepare`.
    from detergent_pdc.execution.adapters.pdc_placement import DEFAULT_PLACEMENT_MODE, canonical_mode
    placement_mode = canonical_mode(payload.get('placement_mode', DEFAULT_PLACEMENT_MODE))
    backmap = payload.get('backmap', DEFAULTS['backmap'])
    if not isinstance(backmap, bool):
        raise ValueError(f'the pdc back-map setting must be true or false, not {backmap!r}')
    remove_out = payload.get('remove_out_of_micelle', DEFAULTS['remove_out_of_micelle'])
    if not isinstance(remove_out, bool):
        raise ValueError(f'the pdc removal setting must be true or false, not {remove_out!r}')
    # The back-map's pdb2gmx choice. Also a string choice in `CHOICE_SPECS` (where `normalize_settings` checks it),
    # but `prepare` and the preview read this function's return value, so it is validated here too: a value the
    # wrapper cannot pass would otherwise reach the stage and fail there.
    shape = payload.get('box_shape', DEFAULTS['box_shape'])
    if shape not in CHOICE_SPECS['box_shape'][1]:
        raise ValueError('the pdc box shape must be one of ' + ', '.join(CHOICE_SPECS['box_shape'][1])
                         + f', not {shape!r}')
    vsite = payload.get('protein_vsite', DEFAULTS['protein_vsite'])
    if vsite not in CHOICE_SPECS['protein_vsite'][1]:
        raise ValueError('the pdc protein virtual-site choice must be one of '
                         + ', '.join(CHOICE_SPECS['protein_vsite'][1]) + f', not {vsite!r}')
    # The transient position-restraint window is a choice per leg: one each, because the mdp define that opens it
    # is per file. Checked here as well as in `normalize_settings` because `prepare` and the preview read this
    # function's answer. A payload written before the split carries the single `pdc_restrain_protein`, which still
    # means what it meant -- the minimisation and NPT legs -- and `prepare` translates it before normalisation.
    for leg, setting in POSRES_SETTINGS.items():
        value = payload.get(setting, DEFAULTS[setting])
        if value not in CHOICE_SPECS[setting][1]:
            raise ValueError(f'the pdc {leg} position-restraint choice must be one of '
                             + ', '.join(CHOICE_SPECS[setting][1]) + f', not {value!r}')
    restrain = payload.get(LEGACY_RESTRAINT_SETTING)
    if restrain is not None and restrain not in CHOICE_SPECS[LEGACY_RESTRAINT_SETTING][1]:
        raise ValueError('the pdc protein-restraint choice must be one of '
                         + ', '.join(CHOICE_SPECS[LEGACY_RESTRAINT_SETTING][1]) + f', not {restrain!r}')
    # The plan's step 1 is a choice too, and it is checked here for the same reason: a string that means "yes" to a
    # caller would silently mean "no" to the builder.
    # The default is the adapter's -- on -- but a step *about a protein* cannot be on for a build that has none: an empty
    # micelle asked for protein preparation would be recorded as having prepared a structure that does not exist. So the
    # default is applied only where there is something to prepare, and an explicit request is still refused below.
    if 'prepare_protein' in payload:
        prepare_protein = payload['prepare_protein']
    else:
        prepare_protein = bool(DEFAULTS['prepare_protein'] and payload.get('protein'))
    if not isinstance(prepare_protein, bool):
        raise ValueError(f'the pdc protein-preparation setting must be true or false, not {prepare_protein!r}')
    chains = normalize_chains(payload.get('protein_chains'))
    # The library's own spec, normalised by the package that owns its two shapes so the panel's spelling and the
    # resolver's spelling are the same object. An absent setting is `None`; a malformed one is this refusal.
    from detergent_pdc import conformations
    library = conformations.normalise_spec(payload.get('conformation_library'))
    return {'seed': seed, 'aggregation_number': aggregation, 'salt_molar': salt,
            'placement_mode': placement_mode, 'protein_chains': chains, 'backmap': backmap,
            'prepare_protein': prepare_protein, 'remove_out_of_micelle': remove_out,
            'protein_vsite': vsite,
            'restrain_protein': restrain if restrain is not None else 'yes',
            'conformation_library': library,
            'template': payload.get('template'), 'protein': payload.get('protein') or None}


# The panel sends its own field names (`pdc_seed`), the adapter's settings use the builders' (`seed`); one small
# map keeps that translation out of the dispatch. The placement mode is a choice, so the panel's spelling of it
# translates here too and `validate_payload` is where it is checked.
_ALIASES = {'pdc_seed': 'seed', 'pdc_assessment_ns': 'assessment_ns', 'pdc_extension_ns': 'extension_ns',
            'pdc_placement_mode': 'placement_mode',
            'pdc_minimisation_steps': 'minimisation_steps',
            'pdc_nvt_ps': 'nvt_ps', 'pdc_npt_ps': 'npt_ps',
            # The replica protocol's panel spellings. `pdc_protocol` is a choice, so the stored form is the builder's
            # `protocol_role`; the durations and the count land on the names the builders read.
            'pdc_seed_ns': 'seed_ns', 'pdc_protocol': PROTOCOL_ROLE,
            'pdc_replica_ns': 'replica_ns', 'pdc_replica_count': 'replica_count'}


# The reviewed physics profile behind each MDP this adapter writes, keyed by the file name in `inputs/` that a stage
# reads. `prepare` records it in the manifest as `mdp_profiles`, so a reader can name the physics without opening the
# file, and a file is recorded only when `prepare` wrote it -- a skipped leg leaves no file to explain.
MDP_PROFILES = {
    'assessment.mdp': 'pdc-assessment-v1',
    'extension.mdp': 'pdc-extension-v1',
    # A replica's file is written into its own stage directory rather than `inputs/` (the stage reads it in place), so
    # `prepare` records it explicitly; every other entry here is found by the file `inputs/` holds.
    REPLICA_MDP: REPLICA_PROFILE,
    'minimization.mdp': 'pdc-restart-minimization-v1',
    'equilibration.mdp': 'pdc-restart-equilibration-v1',
    'ions.mdp': 'pdc-ions-v1',
    **{leg['mdp']: leg['profile'] for leg in LEGS.values()},
}


def _profile_dt(profile: str) -> float:
    """The timestep a reviewed profile states, so a duration becomes steps in that file's own units."""
    return float(PROFILES[profile].settings['dt'])


#: The mdp define that opens the transient position-restraint window: with it, `grompp` reads the
#: `#ifdef POSRES` block martinize2 wrote into the protein's own itp. The martinize2 elastic network is a bonded
#: term in every leg regardless; this is the extra, optional window, and one choice per leg opens it.
POSRES_DEFINE = '-DPOSRES'
#: Each dynamics leg's own restraint choice. The assessment and extension legs are not here: they are the released
#: sampling the run judges and back-maps, so a restraint there would be part of the measurement.
POSRES_SETTINGS = {'minimisation': 'pdc_posres_min', 'nvt': 'pdc_posres_nvt', 'npt': 'pdc_posres_npt'}
#: The single choice a run prepared before the split carries. Read, never written: `prepare` turns it into the three.
LEGACY_RESTRAINT_SETTING = 'pdc_restrain_protein'


def _posres(settings: dict, leg: str) -> bool:
    """Whether one leg holds the protein's backbone; a record written before the split states the window once."""
    setting = POSRES_SETTINGS[leg]
    if setting in settings:
        return settings[setting] == 'yes'
    return leg != 'nvt' and settings.get(LEGACY_RESTRAINT_SETTING, 'yes') == 'yes'


def _with_posres_legs(supplied: dict) -> dict:
    """One run's restraint window, in the per-leg spelling the writer reads.

    A caller that states any leg states them all; a caller that still sends only the retired single choice is
    translated to what it meant -- the minimisation and NPT legs -- and the single key is dropped, so the record
    cannot carry two answers to one question.
    """
    if any(setting in supplied for setting in POSRES_SETTINGS.values()):
        return {key: value for key, value in supplied.items() if key != LEGACY_RESTRAINT_SETTING}
    legacy = supplied.get(LEGACY_RESTRAINT_SETTING)
    if legacy is None:
        return supplied
    on = 'yes' if legacy == 'yes' else 'no'
    return {key: value for key, value in supplied.items() if key != LEGACY_RESTRAINT_SETTING} | {
        'pdc_posres_min': on, 'pdc_posres_nvt': 'no', 'pdc_posres_npt': on}


def _dt_ps(profile: str, settings: dict, setting: str) -> float:
    """The timestep one mdp is written at, in ps: the run's own override, else the reviewed profile's own number."""
    override = settings.get(setting)
    return float(override) / 1000 if override is not None else _profile_dt(profile)


def _with_leg_timesteps(supplied: dict) -> dict:
    """One run's timesteps, in the per-leg spelling the writer reads.

    A caller that states any per-leg setting states its own; a caller that still sends only the two retired settings
    is translated to what they meant -- the equilibration pair and the production pair -- and the retired keys are
    dropped, so the record cannot carry two answers to one question. A caller that mixes the two spellings is read
    as stating its own legs, and the retired keys are dropped without inventing values for the legs it left out.
    """
    retired = (RETIRED_EQUIL_TIMESTEP, RETIRED_PRODUCTION_TIMESTEP)
    legs = (NVT_TIMESTEP, NPT_TIMESTEP, ASSESSMENT_TIMESTEP, EXTENSION_TIMESTEP)
    if not isinstance(supplied, dict):
        return supplied
    if any(setting in supplied for setting in legs):
        return {key: value for key, value in supplied.items() if key not in retired}
    translated = {}
    if RETIRED_EQUIL_TIMESTEP in supplied:
        translated[NVT_TIMESTEP] = translated[NPT_TIMESTEP] = supplied[RETIRED_EQUIL_TIMESTEP]
    if RETIRED_PRODUCTION_TIMESTEP in supplied:
        translated[ASSESSMENT_TIMESTEP] = translated[EXTENSION_TIMESTEP] = supplied[RETIRED_PRODUCTION_TIMESTEP]
    if not translated:
        return supplied
    return {key: value for key, value in supplied.items() if key not in retired} | translated


def _with_leg_physics(supplied: dict) -> dict:
    """One run's physics, in the per-leg spelling the writer reads.

    The physics used to be run-wide, so an old payload, preset or clone still names `nstlist`, `ref_t`, `tau_t`,
    `ref_p`, `tau_p` and `compressibility`; each now fills the production name it belongs to. A supplied production
    number wins over the old spelling, and every old key is dropped, so the record cannot carry two answers to one
    question. The equilibration legs are not reached from here: their own defaults are the reviewed profile values.
    """
    if not isinstance(supplied, dict):
        return supplied
    retired = {key for key in RETIRED_PHYSICS if key in supplied}
    if not retired:
        return supplied
    translated = {key: value for key, value in supplied.items() if key not in retired}
    for old, specific in RETIRED_PHYSICS.items():
        if old in supplied and specific not in translated:
            translated[specific] = supplied[old]
    return translated


#: The reviewed MDP names the run supplies, mapped to the settings key the panel sends. The production profiles
#: leave exactly these `None`; every other profile keeps its own values, so this table is the one place a run number
#: becomes an MDP option.
_MDP_RUN_SETTINGS = {
    'nstlog': 'nstlog', 'nstenergy': 'nstenergy', 'nstxtcout': 'nstxtcout', 'xtc-precision': 'xtc_precision',
    'nstcomm': 'nstcomm', 'nstlist': 'pdc_production_nstlist',
    'verlet-buffer-tolerance': 'verlet_buffer_tolerance', 'rlist': 'rlist', 'rcoulomb': 'rcoulomb', 'rvdw': 'rvdw',
    'ref-t': 'pdc_production_ref_t', 'tau-t': 'pdc_production_tau_t', 'ref-p': 'pdc_production_ref_p',
    'tau-p': 'pdc_production_tau_p', 'compressibility': 'pdc_production_compressibility',
}


def _mdp_run_values(profile: str, settings: dict, extra: dict | None = None) -> dict:
    """The run's numbers for one profile, plus whatever the adapter computes (a step count, a seed).

    A profile's `None` entries are the numbers it leaves to the run. Every one is supplied here from the panel's
    settings, so the writer never renders a file with a missing value -- and a profile that owns a number keeps it.
    """
    values = dict(extra or {})
    for key, default in PROFILES[profile].settings.items():
        if default is None and key not in values:
            setting = _MDP_RUN_SETTINGS.get(key)
            if setting is not None and setting in settings:
                values[key] = settings[setting]
    return values


# The specs are keyed by the panel's spelling; the builders work in short names. One map from the name a value is
# *stored* under to the spec that governs it, so a bound is stated once and checked whether the caller used either.
_SPEC_BY_NUMBER = {(_ALIASES.get(key) or key): spec for key, spec in SETTING_SPECS.items()}


def band_half_height(total, half, legacy_multiple=None):
    """The belt's half-height, from the three spellings a payload may carry.

    `belt_vertical_spread_nm` is the band's total height (4 nm is +/-2 nm about the mid-plane), `belt_vertical_half_nm`
    is the retired half-height and `belt_vertical_spread` the oldest multiple of the detergent length. A stated total
    wins, then a stated half-height; a stated multiple is `None`, which the placement reads as that multiple. A payload
    that states none of them gets the default total, halved. The one rule for `_numbers`, the preview, admission and
    the build, so a run, its picture and its cell cannot measure different bands.
    """
    if total is not None:
        return float(total) / 2.0
    if half is not None:
        return float(half)
    if legacy_multiple is not None:
        return None
    return float(DEFAULTS['belt_vertical_spread_nm']) / 2.0


def settings_from(payload: dict) -> dict:
    """A build's numbers: the adapter's defaults, then whatever the caller supplied under either spelling.

    `ignore_unknown` because a payload is not only settings: a build is handed the whole record, and `label` or
    `protein` are not values this function has an opinion about.
    """
    return _numbers(payload or {}, ignore_unknown=True)


def _numbers(supplied: dict, *, ignore_unknown: bool) -> dict:
    """One reader for both spellings, enforcing the bounds `SETTING_SPECS` publishes.

    The bounds used to be decoration: `normalize_settings` copied any advertised key and dropped any other, so a
    negative duration became `nsteps = -...` three stages into a build and a typo became a default with no word. The
    other four adapters raise for both; this is the same rule, in one place, for the two entry points here.
    """
    numbers = normalize(
        _with_leg_physics(_with_leg_timesteps(supplied)), DEFAULTS, specs=_SPEC_BY_NUMBER, choices=CHOICE_SPECS,
        aliases=_ALIASES, ignore_unknown=ignore_unknown, object_message='PDC settings must be an object',
        unknown_prefix='Unknown PDC setting: ', bool_message='PDC settings must be numeric',
        integrals=_INTEGRAL_MESSAGES, integral_in_loop=True)
    # A payload written before the total-height band states a retired spelling and no total. The 4.0 default must not
    # overwrite it: an old run, clone or preset keeps the band it was placed with, and only a payload that states the
    # new key (every new form does) gets 4.0 total. A payload that states both is a new one, and the total wins.
    if 'belt_vertical_spread_nm' not in supplied and (
            'belt_vertical_half_nm' in supplied or 'belt_vertical_spread' in supplied):
        numbers.pop('belt_vertical_spread_nm', None)
    _refuse_a_zero_step_leg(numbers)
    return numbers


#: How each duration setting becomes steps: the leg it names, the profile whose timestep it falls back to, and that
#: leg's own timestep setting. The extension's own duration travels to `convert-tpr` in ps on the continue path, so
#: only its restarted system's step count is converted from it here; that conversion is the restart's own file, and
#: the guard below still refuses a timestep that would leave the requested extension at no step.
_DURATION_LEGS = (('nvt_ps', 'pdc-nvt-v1', NVT_TIMESTEP, 'NVT equilibration'),
                  ('npt_ps', 'pdc-npt-v1', NPT_TIMESTEP, 'NPT equilibration'),
                  ('assessment_ns', 'pdc-assessment-v1', ASSESSMENT_TIMESTEP, 'CG assessment MD'),
                  ('extension_ns', 'pdc-extension-v1', EXTENSION_TIMESTEP, 'CG extension MD'))


def _refuse_a_zero_step_leg(numbers: dict) -> None:
    """A timestep the run names cannot be one that leaves a requested leg at no step.

    Every duration becomes `round(duration / dt)`, so a timestep coarser than the leg is 0 steps: mdrun would be asked
    for nothing while the manifest claimed the leg runs. Only a run that names a timestep is judged, so an untouched
    run keeps the reviewed arithmetic exactly, and the refusal names that leg's own setting.
    """
    for setting, profile, dt_setting, label in _DURATION_LEGS:
        if dt_setting not in numbers:
            continue
        # The extension stage does not run when removal is off (nor for a seed): its duration is folded into the
        # assessment leg, which the assessment's own entry already guards.
        if setting == 'extension_ns' and (_role(numbers) == SEED_ROLE
                                          or not numbers.get('remove_out_of_micelle', False)):
            continue
        duration_ps = float(numbers.get(setting, 0))
        if setting.endswith('_ns'):
            duration_ps *= 1000
        if (setting == 'assessment_ns' and _role(numbers) != SEED_ROLE
                and not numbers.get('remove_out_of_micelle', False)):
            duration_ps += float(numbers.get('extension_ns', 0)) * 1000
        if duration_ps > 0 and round(duration_ps / _dt_ps(profile, numbers, dt_setting)) == 0:
            raise ValueError(f'{dt_setting} = {float(numbers[dt_setting]):g} fs leaves the {label} at 0 steps; '
                             'lower the timestep or lengthen the leg')


def normalize_settings(settings=None, profile='standard'):
    """The panel's payload in the builders' spelling, validated. The profile has no pdc meaning yet."""
    # `ignore_unknown=False`: a settings payload is settings. A typo reaching this point used to vanish into the
    # defaults, which is how a run came to be built with a number nobody chose.
    return _numbers(settings or {}, ignore_unknown=False)


# The choices a panel offers as a select rather than a number. `runs.py:queue` keeps only the keys an adapter
# advertises here or in `SETTING_SPECS`, so a choice the panel sends and the adapter does not advertise is dropped
# before the job is created -- silently, with no error, only a job built on the default. That is what happened to the
# placement mode: the panel sent `pdc_placement_mode: 'self-assembly'`, the route kept it out, and every run was built
# on the lattice whatever the reader chose. The values are the ones `pdc_placement.canonical_mode` accepts.
#
# `protein_chains` and `backmap` are choices with no enumerable domain here -- the first is the chains the chosen
# protein happens to name, the second is a boolean -- so their options are declared empty or as the two booleans, and
# their values are checked in `validate_payload` and `prepare` where the protein and the builder are known.
CHOICE_SPECS = {'pdc_placement_mode': ('Initialisation', ('lattice', 'self-assembly', 'charmm-gui')),
                'box_shape': ('Box shape', pdc_box.SHAPES),
                # How a run behaves when its device already holds a run. Advertised so `runs.py:queue` keeps it;
                # absent keeps the coordinator's historical refusal, and the two choices are its own admission
                # policy rather than MD. The values are `cg.CHOICE_SPECS`' own spelling, because one coordinator
                # reads both run types.
                'gpu_sharing': ('GPU sharing', ('queue', 'share')),
                # The optional transient POSRES window, one choice per leg that can hold it. Martinize2 always
                # writes the block; only each mdp's define decides whether it acts, which is why the question is
                # asked per file. The retired single choice stays advertised so an older form still validates.
                'pdc_posres_min': ('Protein restraints · minimisation', ('yes', 'no')),
                'pdc_posres_nvt': ('Protein restraints · NVT', ('yes', 'no')),
                'pdc_posres_npt': ('Protein restraints · NPT', ('yes', 'no')),
                'pdc_restrain_protein': ('Protein restraints (retired single choice)', ('yes', 'no')),
                # The NPT leg's barostat, advertised as the GROMACS choices they are; `c-rescale`/`isotropic` are
                # the reviewed profile's own, so an untouched run renders it.
                'pdc_npt_pcoupl': ('NPT barostat',
                                   ('no', 'berendsen', 'parrinello-rahman', 'c-rescale')),
                'pdc_npt_pcoupltype': ('NPT pressure coupling type',
                                       ('isotropic', 'semiisotropic', 'anisotropic', 'surface-tension', 'volumetric')),
                'mdrun_nb': ('Nonbonded scheme', ('auto', 'cpu', 'gpu')),
                # The update/constraints scheme, advertised so the queue keeps it: `workflow` builds every stage's
                # flags from the run's settings through `aa.mdrun_command_flags`, which reads this key. `auto` emits
                # no flag, so a run prepared before the setting existed keeps its exact command.
                'mdrun_update': ('Update and constraints', ('auto', 'cpu', 'gpu')),
                'protein_chains': ('Protein chains', ()),
                'backmap': ('Back-mapping (CG2AT2)', (True, False)),
                'prepare_protein': ('Protein preparation (PDB2PQR)', (True, False)),
                'remove_out_of_micelle': ('Remove out-of-micelle detergents', (True, False)),
                # The back-map's `gmx pdb2gmx -vsite` choice. Advertised so `runs.py:queue` keeps it, and enumerated
                # here rather than in `SETTING_SPECS` because it is a GROMACS choice, not a number. The back-map
                # stage's wrapper adds the flag to the `pdb2gmx` calls CG2AT2 makes, and to no other command.
                'protein_vsite': ('Protein virtual sites', ('none', 'hydrogens', 'aromatics')),
                # No enumerable domain here: the two shapes are build (`runs`, `size`, `seed`) and reference (`key`,
                # `sha256`), and the library package is the one place that says which a spec is and what is wrong
                # with it. Its empty options are what keep the key from being dropped before the job is created.
                'conformation_library': ('Detergent conformation library', ()),
                # The replica protocol's role. Advertised under both spellings on purpose: the panel sends
                # `pdc_protocol` (which `runs.py:queue`'s advertised-key filter keeps) and `normalize` validates the
                # builder name the alias lands on. Absent is the single production run every earlier pdc run was.
                'pdc_protocol': ('Protocol role', ROLES),
                PROTOCOL_ROLE: ('Protocol role', ROLES),
                # The engine's seed-run id on a replica row: a string with no enumerable domain here, validated in
                # `prepare` against this workspace's runs. Empty options are what keep the key through the filter.
                'seed_run_id': ('Seed run', ())}
