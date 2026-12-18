"""The protein-detergent complex pipeline. `micelle/` owns the science; this adapter owns the stages.

The catalogue, the stage contract and every stage's script belong here rather than to the route layer. Every stage
runs a repository script under `execution/scripts/` -- recorded in the manifest by path and digest, never copied into
the run -- and the run itself holds only what `prepare` synthesized, in `inputs/`, beside `stages/`.
"""
import json
import os
import re
import shutil
from pathlib import Path

from dashboard import files, martini3, paths
from dashboard.execution import devices, protocol, run_inputs, tools
from dashboard.execution.mdp import PROFILES, write_mdp
from dashboard.execution.settings import normalize
from dashboard.execution.stages import Stage
from detergent_pdc import setting_help
from detergent_pdc.execution.adapters import pdc_box, pdc_import, pdc_placement, pdc_preparation, pdc_protein

# The coarse-grained parameters a pdc topology has to carry, from the published Martini 3 lipid set: the bead types
# (which the detergent's own beads need defined), the solvents file that defines water as `W`, and the ions file that
# defines `NA` and `CL`. Without them `grompp` refuses a solvated system with an undefined molecule type -- which is
# exactly how the first run that reached solvation failed. Every run reads them from the published set under references/
# (`dashboard.martini3`), never from a copy in its own stage directories, and the set's commit and DOI are recorded in
# every manifest.
FORCEFIELD_FILES = martini3.REQUIRED
FORCEFIELD_SOURCE = martini3.SOURCE
#: The water bead type Martini 3 states its own way. Every protein-water cross term is an explicit row in the force
#: field's `[ nonbond_params ]`, so a scale on those rows touches no other interaction.
WATER_TYPE = 'W'

# The two files the system-preparation stage reads and writes. The adapter owns their names because the stage
# script, the entry point and the tests all have to agree on them.
SETTINGS_NAME = 'pdc-settings.json'
REPORT_NAME = 'prepare_report.json'
# The detergent's derived coarse-grained model: the topology the system includes, and the bead geometry together
# with the provenance of its bonded terms.
DETERGENT_TOPOLOGY = 'detergent_CG.itp'
DETERGENT_GEOMETRY = 'detergent_CG.json'
# Where the protein's own `.itp`s live: martinize2's output directory, which is where its `protein.top` includes them
# from by bare name. `system.top` includes them as `../02_system/cg/<name>.itp` (`pdc_build.write_topologies`) -- the
# build stage is the one directory that carries the tree, and a sibling stage names it from there, so this whole
# directory is a declared input of every leg rather than a copy in each one: martinize2 emits one molecule per chain
# (one for 1AT9's chain A, two for 4IAR's) and no static list can be right for both.
PROTEIN_TOPOLOGY_DIRECTORY = 'cg'

# The run's two trees: `stages/` holds one directory per stage that will run, and `inputs/` holds the data `prepare`
# synthesized plus the record of what the run reads. A directory spelled from a stage is therefore `../NN_*` for the
# phase before it and `../../inputs` for generated data.
STAGES_DIRECTORY = 'stages'
INPUTS_DIRECTORY = run_inputs.INPUTS_DIRECTORY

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
_PROTEIN_LIMIT = 50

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

# The replica's one stage, its directory, the MDP `prepare` writes for it and the reviewed profile behind that file.
REPLICA_STAGE_NAME = 'Replica production'
REPLICA_STAGE_DIRECTORY = '06_replica'
REPLICA_MDP = 'replica.mdp'
REPLICA_PROFILE = 'pdc-replica-v1'
#: The record of what a replica copied out of its seed: one entry per file, with the source and the copied bytes'
#: sha256. It is written into `inputs/`, so the run's input record names it like every other generated file.
REPLICA_START_NAME = 'replica_start.json'
#: The seed-state files a replica copies, relative to the seed run. The production leg's final state is the start; the
#: topology and the protein tree are small enough to copy, and the detergent model lives in the seed's `inputs/`.
SEED_START_STRUCTURE = 'stages/06_assessment/prod/run.gro'
SEED_TOPOLOGY = 'stages/06_assessment/system.top'
SEED_DETERGENT_TOPOLOGY = 'inputs/' + DETERGENT_TOPOLOGY
SEED_PROTEIN_TREE = f'stages/02_system/{PROTEIN_TOPOLOGY_DIRECTORY}'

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

# The protocol's own steps, numbered in execution order, each in its own directory under `stages/` and each running
# one repository script of this workflow's own. The directory names are the layout (`01_prepare` ... `10_backmap`);
# the human names are the panel's and the manifest's and do not move.
STAGES = (
    # The plan's step 1, and the one step in front of everything else: a structure whose deposited file is missing
    # side-chain atoms coarse-grains into beads with no position, and the placement refuses the whole build for it.
    # PDB2PQR rebuilds them and protonates the protein, and the structure it writes is what `pdc_build` hands to
    # martinize2. Optional: a run that does not ask for it gets no directory at all and the manifest records the skip.
    Stage('Protein preparation', '01_prepare/pdc_prepare.sh',
          ('../../inputs/' + SETTINGS_NAME,),
          (pdc_preparation.PREPARED_NAME, pdc_preparation.RECORD_NAME),
          script='dashboard/execution/scripts/pdc_prepare.sh'),
    # The build reads its own generated inputs from `inputs/` and writes the system the legs run; the protein and the
    # force field are referenced in place and verified through the run's input record.
    Stage('System preparation', '02_system/pdc_system.sh',
          ('../../inputs/' + SETTINGS_NAME, '../../inputs/system_EMPTY.top'),
          ('system.gro', 'system.top', REPORT_NAME, DETERGENT_TOPOLOGY, f'{PROTEIN_TOPOLOGY_DIRECTORY}/'),
          script='dashboard/execution/scripts/pdc_system.sh'),
    # Change 2 of the new-run panel plan: the built system used to go straight into 100 ns of CG MD, and now the
    # standard sequence for a CG system built from a mapping goes in front of it -- minimisation, then NVT, then NPT.
    # A leg the run asks none of gets no directory, and the manifest records it skipped with its reason.
    Stage('Energy minimisation', '03_minimisation/pdc_leg.sh',
          ('../../inputs/03_minimisation.json', '../../inputs/minimisation.mdp', '../../inputs/ions.mdp',
           '../02_system/system.gro', '../02_system/system.top',
           f'../02_system/{PROTEIN_TOPOLOGY_DIRECTORY}/'),
          ('system.tpr', 'system.gro', 'system.top', 'system.edr', 'system.log', 'solvation.json'),
          script='dashboard/execution/scripts/pdc_leg.sh'),
    Stage('NVT equilibration', '04_nvt/pdc_leg.sh',
          ('../../inputs/04_nvt.json', '../../inputs/nvt.mdp', '../03_minimisation/system.gro',
           '../03_minimisation/system.top', f'../02_system/{PROTEIN_TOPOLOGY_DIRECTORY}/'),
          ('system.tpr', 'system.gro', 'system.top', 'system.edr', 'system.log', 'system.cpt', 'system.xtc'),
          script='dashboard/execution/scripts/pdc_leg.sh', checkpoint='system.cpt'),
    Stage('NPT equilibration', '05_npt/pdc_leg.sh',
          ('../../inputs/05_npt.json', '../../inputs/npt.mdp', '../04_nvt/system.gro', '../04_nvt/system.top',
           f'../02_system/{PROTEIN_TOPOLOGY_DIRECTORY}/'),
          ('system.tpr', 'system.gro', 'system.top', 'system.edr', 'system.log', 'system.cpt', 'system.xtc'),
          script='dashboard/execution/scripts/pdc_leg.sh', checkpoint='system.cpt'),
    # The counterpart of change 2: this leg is production only, and it samples the system the NPT leg left.
    Stage('CG assessment MD', '06_assessment/pdc_assessment.sh',
          ('../../inputs/assessment.mdp', '../05_npt/system.gro', '../05_npt/system.top',
           f'../02_system/{PROTEIN_TOPOLOGY_DIRECTORY}/'),
          ('prod/run.gro', 'prod/run.tpr', 'prod/run.xtc', 'prod/run.cpt', 'system.top'),
          script='dashboard/execution/scripts/pdc_assessment.sh', checkpoint='prod/run.cpt'),
    # Judges the production phase that just ran: its script copies `prod/run.gro` from `06_assessment`, because a
    # stage reads the phase before it immutably. A run with out-of-micelle removal off has no decision to make and
    # gets no directory here.
    Stage('Micelle assessment', '07_micelle_assessment/pdc_assess.sh',
          ('../../inputs/' + SETTINGS_NAME, '../06_assessment/prod/run.gro'),
          ('assessment.json', 'kept.gro', 'removed.json'),
          script='dashboard/execution/scripts/pdc_assess.sh'),
    # The extension's `system.top` is the production phase's, so the protein tree it includes is the build stage's --
    # the one directory in the run that carries it; its removal decision is the micelle assessment's.
    Stage('CG extension MD', '08_extension/pdc_extension.sh',
          ('../../inputs/' + SETTINGS_NAME, '../../inputs/extension.mdp', '../../inputs/extension.ps',
           '../../inputs/minimization.mdp', '../../inputs/equilibration.mdp', '../../inputs/ions.mdp',
           '../06_assessment/prod/run.tpr', '../06_assessment/prod/run.cpt',
           '../07_micelle_assessment/removed.json', '../07_micelle_assessment/kept.gro',
           '../06_assessment/system.top', f'../02_system/{PROTEIN_TOPOLOGY_DIRECTORY}/'),
          ('prod/run.gro', 'prod/run.xtc'),
          # The extension's last leg is `prod/run` when the removal path rebuilds the system, and a bare `run` when it
          # does not; the first that exists is the one a continue names.
          script='dashboard/execution/scripts/pdc_extension.sh',
          checkpoint=('prod/run.cpt', 'run.cpt')),
    Stage('Final assessment', '09_final_assessment/pdc_assess.sh',
          ('../../inputs/' + SETTINGS_NAME, '../08_extension/prod/run.gro'),
          ('assessment.json',),
          script='dashboard/execution/scripts/pdc_assess.sh'),
    # The converted complex carries the protein's own net charge -- pdb2gmx's protonation states against the ions the CG
    # system carried -- so the stage's last act is to neutralise it, and `neutralisation.json` is what says it did: the
    # charges before and after, and the ions it took. The 4iar/DDM complex came out at -5, which CG2AT2's own steering
    # leg refused to simulate ("Ewald electrostatics in a system with net charge").
    Stage('Back-mapping (CG2AT2)', '10_backmap/pdc_backmap.sh',
          # The assessment leg's structure is always there; `pdc_backmap.py` reads the extension's final state
          # instead whenever removal ran, so the pair is not declared as an input no skip path could satisfy.
          ('../../inputs/' + SETTINGS_NAME, '../06_assessment/prod/run.gro'),
          ('cg2at_input.gro', 'FINAL/FINAL/final_cg2at_de_novo.pdb', 'FINAL/FINAL/final_cg2at_neutral.pdb',
           'backmap_inputs.json', 'backmap.log', 'neutralisation.json'),
          script='dashboard/execution/scripts/pdc_backmap.sh'),
)

# A replica's whole plan: it does not rebuild or re-equilibrate, so this one stage is the run. `prepare` places its
# start files in its own stage directory (the topology's `../02_system/cg/` and `../../inputs/` includes resolve from
# there exactly as they do from every other stage), writes `replica.mdp` beside them, and the script grompps and runs.
REPLICA_STAGE = Stage(
    REPLICA_STAGE_NAME, f'{REPLICA_STAGE_DIRECTORY}/pdc_replica.sh',
    (REPLICA_MDP, 'start.gro', 'system.top', f'../02_system/{PROTEIN_TOPOLOGY_DIRECTORY}/'),
    ('prod/run.gro', 'prod/run.tpr', 'prod/run.xtc', 'prod/run.cpt'),
    script='dashboard/execution/scripts/pdc_replica.sh', checkpoint='prod/run.cpt')


def _role(settings) -> str:
    """The protocol role a run states; absent is the single production run every earlier pdc run was."""
    if not isinstance(settings, dict):
        return 'single'
    return str(settings.get(PROTOCOL_ROLE) or 'single')


def _metadata_settings(metadata) -> dict:
    """The settings a caller's metadata carries, or an empty mapping: the role decides the stage list."""
    settings = metadata.get('settings') if isinstance(metadata, dict) else None
    return settings if isinstance(settings, dict) else {}


def _stages_for(settings) -> tuple:
    """The stages one run will run: the replica's single stage, or the protocol's ten."""
    return (REPLICA_STAGE,) if _role(settings) == REPLICA_ROLE else STAGES


def stage_by_name(name: str) -> Stage:
    """One stage of this protocol, by name.

    The plan's positions are data and they move: this module reached the assessment and extension stages as
    `STAGES[1]` and `STAGES[3]` until three equilibration legs landed in front of them and moved every index. A
    caller that knows *which* stage it means should say so rather than count. The replica's own stage is not in
    `STAGES` -- a single run never runs it -- so it is looked up beside them.
    """
    for stage in (*STAGES, REPLICA_STAGE):
        if stage.name == name:
            return stage
    raise KeyError(f'this protocol has no stage named {name!r}')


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


def protein_chains_of(path):
    """The chain ids a protein file names, read through the importer's own reader.

    One reader for the catalogue, the estimate and the build, so no two of them can disagree about what a file's
    chains are.
    """
    return pdc_import.structure_chains(Path(path).read_text(errors='replace'))


def validate_chains(protein_path, requested):
    """The validated selection, or a refusal naming every chain the file does not have.

    A chain the file does not name is refused rather than dropped: a run built from the rest of the structure would
    look like the selection the reader made, and a trimer runnable as a monomer is exactly the case where the two
    must not be confused.
    """
    if not requested:
        return None
    available = protein_chains_of(protein_path)
    missing = [str(chain) for chain in requested if str(chain) not in set(available)]
    if missing:
        named = ', '.join(available) or 'none'
        raise ValueError(f'the protein {Path(protein_path).name} names no chain(s) {", ".join(missing)}; it names '
                         f'{named}')
    return [str(chain) for chain in requested]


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


def catalog(project_root):
    """What this workflow can build, from the files on disk.

    A template is listed with the state of the files it names, because the shipped DDM template is a skeleton --
    its bead type is `registered-template` and its headgroup is zeroed -- and a panel that offered it without
    saying so would be promising a fitted detergent model that does not exist yet.
    """
    root = Path(project_root)
    return {'templates': _templates(root), 'proteins': _proteins(root), 'defaults': dict(DEFAULTS),
            'help': dict(setting_help.HELP), 'help_sources': dict(setting_help.SOURCES)}


def _templates(root):
    """The pdc templates on disk, one entry per molecule and version that holds one, and imported CG models.

    A molecule folder is `molecules/<id>/` or `molecules/<id>/<version>/`, and the version directories are
    `aa_molecules`' to state: discovery walks each molecule's stated versions through `resolve` rather than
    globbing `molecules/*/micelle_template.json`, which only ever saw the legacy shape. The legacy folder is still
    listed beside a molecule's versions, because an import never replaces one; a versioned entry's id carries the
    version so two folders of one molecule cannot collide in the panel.

    An imported CG model is a template too: its generated `micelle_template.json` lives in the workspace's
    `imported_cg/<id>/` store, which can be outside the project root, so its path is recorded absolutely. Its entry is
    marked `kind: 'imported'` so the form can tell it apart from a molecule folder and force the mapping choice to none;
    `files_present` follows the record's own files and the two the template names.
    """
    from dashboard.models import cg_imports
    from dashboard.models.molecules import aa as aa_molecules
    root = Path(root)
    molecule_root = root / 'molecules'
    template_name = 'micelle_template.json'
    templates = []
    if molecule_root.is_dir():
        for id_folder in sorted(molecule_root.iterdir()):
            if id_folder.is_symlink() or not id_folder.is_dir():
                continue
            try:
                versions = aa_molecules.versions(molecule_root, id_folder.name)
                folders = [(id_folder, None)] + [
                    (aa_molecules.resolve(molecule_root, id_folder.name, version)[0], version)
                    for version in versions]
            except ValueError:
                continue
            for folder, version in folders:
                path = folder / template_name
                if path.is_symlink() or not path.is_file():
                    continue
                try:
                    record = json.loads(path.read_text())
                except (OSError, json.JSONDecodeError):
                    continue
                molecule = id_folder.name
                residue = record.get('residue') or molecule
                missing = [name for name in ('coordinates', 'topology')
                           if not (folder / str(record.get(name, ''))).is_file()]
                beads = record.get('beads') or [{}]
                cg = _cg_molecule(folder)
                templates.append({'id': f'{molecule}:{residue}' if version is None else f'{molecule}:{residue}:{version}',
                                  'name': record.get('name') or molecule,
                                  'residue': residue,
                                  'molecule': molecule,
                                  'template': str(path.relative_to(root)),
                                  'registered_type': str(beads[0].get('type') or ''),
                                  'files_present': not missing,
                                  'missing_files': missing,
                                  'limitations': (['the template names files that are missing: ' + ', '.join(missing)]
                                                  if missing else
                                                  ['the build places the molecule\'s own beads: this CG-only molecule is '
                                                   'used without a mapping and without a conformation library']
                                                  if cg else
                                                  ['the template states one bead at its own origin and no bead shape: a '
                                                   'build with a mapping takes its beads from the mapping, and a build '
                                                   'without one places one centre per molecule'])})
    for record in cg_imports.records():
        identifier = record.get('id')
        if not isinstance(identifier, str):
            continue
        try:
            folder = cg_imports.folder(identifier)
        except (KeyError, ValueError):
            continue
        path = folder / cg_imports.TEMPLATE
        if path.is_symlink() or not path.is_file():
            continue
        try:
            template = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(template, dict):
            continue
        model = record.get('model') if isinstance(record.get('model'), dict) else {}
        molecule = str(record.get('molecule_id') or '')
        residue = str(model.get('residue') or template.get('residue') or molecule or record.get('name') or '')
        stated = record.get('files') if isinstance(record.get('files'), dict) else {}
        missing = []
        for key in ('topology', 'coordinates', 'water', 'metadata', 'template'):
            entry = stated.get(key)
            name = entry.get('name') if isinstance(entry, dict) else None
            if not name or not (folder / str(name)).is_file():
                missing.append(str(name or key))
        for key in ('coordinates', 'topology'):
            name = template.get(key)
            if name and str(name) not in missing and not (folder / str(name)).is_file():
                missing.append(str(name))
        missing = list(dict.fromkeys(missing))
        checks = record.get('checks') if isinstance(record.get('checks'), dict) else {}
        preprocess = checks.get('preprocess') if isinstance(checks.get('preprocess'), dict) else {}
        status = preprocess.get('status')
        if missing:
            limitations = ['the template names files that are missing: ' + ', '.join(missing)]
        elif status != 'passed':
            limitations = [f"the imported CG model {record.get('name') or identifier}'s preprocessing check did not "
                           f"pass ({status or 'missing'}): the build refuses it"]
        else:
            limitations = [f"the build places the imported CG model {record.get('name') or identifier}'s own beads: "
                           "no mapping and no conformation library are used"]
        templates.append({'id': f'{molecule}:{residue}:imported:{identifier}',
                          'name': str(record.get('name') or identifier),
                          'residue': residue,
                          'molecule': molecule,
                          'template': str(path),
                          'registered_type': 'imported CG model',
                          'files_present': not missing,
                          'missing_files': missing,
                          'kind': 'imported',
                          'imported_id': identifier,
                          'limitations': limitations})
    return templates


def _proteins(root):
    """Protein inputs a build can name, from the packaged molecules and from the workspace's own imports.

    Two roots now. The repository's own `molecules/*/` structures, and the local imports under the workspace -- which
    `.gitignore` ignores, so a downloaded structure can never be committed. Capped across both, because the
    references tree is large and nobody asked to see it in full, and every entry says which root answered: where a
    protein came from is a question the run's manifest has to be able to answer.
    """
    proteins = []
    for path in sorted(root.glob('molecules/*/*.pdb')):
        if len(proteins) >= _PROTEIN_LIMIT:
            break
        proteins.append(_protein_entry(path, root, 'packaged'))
    for path in sorted(paths.current().proteins.glob('*.pdb')):
        if len(proteins) >= _PROTEIN_LIMIT:
            break
        proteins.append(_protein_entry(path, root, 'imported'))
    return proteins


def _protein_entry(path, root, source):
    """One entry, with the same keys whatever the source.

    `half_thickness_nm` is present on every entry and `None` when the structure states nothing, because a key that
    sometimes exists is a key every reader has to guess about -- and "states nothing" is a real answer that has to be
    distinguishable from "nobody looked". `chains` is read the same way and at the same time -- the list the import
    recorded from the file's own coordinate records -- with one fallback: an imported sidecar written before chains
    were recorded, or a hand-made one, has the file read for them rather than the entry reporting none, because a
    picker that is dead for every existing import is worse than reading the file the estimate and the build read
    anyway. A packaged protein has no sidecar and stays unread, exactly as its thickness does; an empty list is a
    file that names no chain, which is stated rather than invented.
    """
    sidecar = pdc_import.read_sidecar(path) if source == 'imported' else None
    location = _portable(path, root)
    chains = (sidecar or {}).get('chains')
    if source == 'imported' and chains is None:
        try:
            chains = pdc_import.structure_chains(path.read_text(errors='replace'))
        except OSError:
            chains = None
    return {'id': location, 'name': path.stem, 'path': location, 'source': source,
            'half_thickness_nm': (sidecar or {}).get('half_thickness_nm'),
            'chains': chains}


def _portable(path, root):
    """The path as `prepare` wants it: project-relative when it sits under the repository, absolute when it does not.

    `prepare` resolves `root / protein`, and pathlib lets an absolute right-hand side win, so both spellings reach the
    same file. A configured workspace can live outside the repository, and a path with no relative spelling has to be
    listed rather than dropped for being unspellable.
    """
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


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


def _write_leg_record(inputs: Path, stage: Stage, leg: dict) -> None:
    """The numbers one equilibration leg's shared script reads: its mdp, the phase it copies from, and its checkpoint.

    Written per leg into `inputs/` and named for the leg's directory, because one script body serves all three and
    the stage directory it is run in is the only thing that says which leg it is.
    """
    record = {'label': stage.name, 'purpose': leg['purpose'], 'mdp': leg['mdp'],
              'from': '../' + leg['from'], 'solvate': bool(leg.get('solvate')),
              'checkpoint': leg.get('checkpoint')}
    name = Path(stage.relative).parent.name + '.json'
    (inputs / name).write_text(json.dumps(record, indent=2, sort_keys=True) + '\n')


def _assessment_mdp(inputs: Path, settings: dict) -> int:
    """The assessment phase's mdp, for the requested duration: production only.

    The three legs in front of this stage are what solvates, minimises and equilibrates, so this phase reads the
    system the NPT leg left. Without removal there is no second leg to extend, so the requested sampling is one
    plain CG MD leg and both durations are folded into this one -- except for a seed, whose whole production leg is
    `seed_ns` and which never runs an extension to fold in.

    The duration is converted into steps with the assessment leg's own `dt` setting, or with the reviewed profile's
    own when the run names none, and the profile states the integration settings the reviewed profile states, so the
    coarse-grained half of a solved CG run and this stage cannot disagree about the timestep.
    """
    profile = 'pdc-assessment-v1'
    duration_ns = float(settings['assessment_ns'])
    if _role(settings) != SEED_ROLE and not settings.get('remove_out_of_micelle', False):
        duration_ns += float(settings['extension_ns'])
    dt = _dt_ps(profile, settings, ASSESSMENT_TIMESTEP)
    steps = round(duration_ns * 1000 / dt)
    values = _mdp_run_values(profile, settings, {'nsteps': steps})
    if ASSESSMENT_TIMESTEP in settings:
        values['dt'] = dt
    write_mdp(profile, inputs / 'assessment.mdp', values)
    return steps


def _extension_inputs(inputs: Path, settings: dict, skipped: dict) -> int:
    """The extension phase's data: the assessment profile continuing instead of starting, and the restart's own pieces.

    Velocities are not regenerated -- this phase continues the trajectory it was given, which is the profile's
    `gen-vel = no` -- and the duration travels as picoseconds, which is what `convert-tpr -extend` takes. A run with
    removal off has no extension stage and gets none of this data.

    The file's own `dt` and `nsteps` are the restart path's numbers: `pdc_extension.restart_mdp` reads `dt` from it
    and recomputes the step count for the requested duration, so writing both here from the same extension duration
    keeps the two consistent. The continue path does not read them at all -- it extends the assessment tpr, which
    keeps the assessment's `dt` -- so the extension's own timestep reaches only the restarted system.
    """
    extension_ps = round(float(settings['extension_ns']) * 1000)
    if 'CG extension MD' in skipped:
        return extension_ps
    dt = _dt_ps('pdc-extension-v1', settings, EXTENSION_TIMESTEP)
    values = {'nsteps': round(extension_ps / dt)}
    if EXTENSION_TIMESTEP in settings:
        values['dt'] = dt
    write_mdp('pdc-extension-v1', inputs / 'extension.mdp',
              _mdp_run_values('pdc-extension-v1', settings, values))
    # The removal path rebuilds the system from the kept coordinates, so this stage needs the same mdps and water the
    # solvation step uses. They are the unpatched CG templates: nothing in this run's numbers reaches them.
    write_mdp('pdc-restart-minimization-v1', inputs / 'minimization.mdp')
    write_mdp('pdc-restart-equilibration-v1', inputs / 'equilibration.mdp')
    (inputs / 'extension.ps').write_text(f'{extension_ps}\n')
    return extension_ps


def _equilibration_mdps(inputs: Path, settings: dict, skipped: dict, *, has_protein: bool = True) -> dict:
    """The three legs' mdps, written from their profiles at the run's own numbers, and the record each leg reads.

    Each profile is the reviewed physics of `resources/templates/protein_detergent/`: the timestep, the couplings,
    the cut-offs and the thermostat are not restated here. The adapter supplies only the run's own numbers -- the
    duration, and for the velocity-drawing leg the seed those velocities come from. A leg the run asks none of gets
    no mdp, no record and no directory; its step count is recorded as zero.

    Each leg is also the run's own where the profile marks an option `variable`: the minimisation's convergence
    knobs, each integrated leg's neighbour list, temperature and thermostat coupling, the NPT leg's barostat, and
    each leg's own POSRES window. The window is the one conditional value here -- `define = -DPOSRES` and, on the
    pressure leg, `refcoord-scaling = com` are written only where the run asks for it, so a leg that says no renders
    a file with no define at all.

    Returns each leg's step count, so the run's record carries what the chain costs before it costs it.
    """
    steps = {}
    for name, leg in LEGS.items():
        stage = stage_by_name(name)
        if name in skipped:
            steps[leg['key']] = 0
            continue
        # A protein-free build has no restraint block to activate, so no leg gets the define even when its setting
        # says yes: the define would be inert, and the file would claim a restraint the system does not carry.
        restrained = has_protein and leg['key'] in POSRES_SETTINGS and _posres(settings, leg['key'])
        wanted = float(settings[leg['setting']])
        # The profile decides the unit: a duration becomes steps at this leg's own timestep when the run names one,
        # else at the profile's own, so lowering a timestep cannot silently shorten the leg the run asked for. The
        # minimisation's setting is already a step count.
        if leg['setting'] == 'minimisation_steps':
            count = int(wanted)
            values = {'nsteps': count,
                      'emtol': settings['pdc_minimisation_emtol'],
                      'emstep': settings['pdc_minimisation_emstep']}
        else:
            dt_setting = leg['timestep']
            dt = _dt_ps(leg['profile'], settings, dt_setting)
            count = round(wanted / dt)
            values = {'nsteps': count}
            # This leg's own neighbour list, temperature and thermostat coupling. The reviewed profile states the same
            # numbers, so a run that names none renders the reviewed file; the minimisation keeps its own file.
            for mdp_key, setting in LEG_PHYSICS.get(leg['key'], {}).items():
                values[mdp_key] = settings[setting]
            if leg['key'] == 'npt':
                # The equilibration barostat is this leg's alone; the production files keep their own reviewed
                # `parrinello-rahman` and the run's shared `pdc_production_*` tau-p/ref-p/compressibility trio.
                # GROMACS wants one value per coupled direction: two for semiisotropic/surface-tension and six
                # for anisotropic. The run states one number, so a larger kind repeats it -- the same rule the AA
                # legs follow -- and the file stays executable instead of grompp refusing a short list.
                coupling = settings['pdc_npt_pcoupltype']
                directions = {'semiisotropic': 2, 'surface-tension': 2, 'anisotropic': 6}.get(coupling, 1)
                pressure = settings['pdc_npt_ref_p']
                compressibility = settings['pdc_npt_compressibility']
                values.update({'pcoupl': settings['pdc_npt_pcoupl'],
                               'pcoupltype': coupling,
                               'ref-p': (pressure,) * directions if directions > 1 else pressure,
                               'tau-p': settings['pdc_npt_tau_p'],
                               'compressibility': (compressibility,) * directions if directions > 1 else compressibility})
                if restrained:
                    # The reference coordinates follow the box the barostat changes; without this the restraints
                    # pull against the pressure coupling instead of holding the protein in a scaling box.
                    values['refcoord-scaling'] = 'com'
            if dt_setting in settings:
                values['dt'] = dt
        if leg.get('seed_velocities'):
            values['gen-seed'] = int(settings['seed'])
        if restrained:
            values['define'] = POSRES_DEFINE
        write_mdp(leg['profile'], inputs / leg['mdp'], values)
        _write_leg_record(inputs, stage, leg)
        steps[leg['key']] = count
    return steps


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


def _empty_topology() -> str:
    """The pre-detergent topology the stage starts from.

    The includes and the `[ molecules ]` names belong to the two `.itp` files, and the protein's own only exists
    after martinize2 has run and named it, so they are written by the stage rather than guessed here.
    """
    return ('; the system before the detergent arrives, written by the pdc adapter\n'
            '; the includes and the [ molecules ] names are written by the system-preparation stage, which is the\n'
            '; first thing that can read them (see pdc_build.py)\n\n'
            '[ system ]\n'
            'protein-detergent complex, CG protein\n\n'
            '[ molecules ]\n')


def _contains(root, path) -> bool:
    """Whether `path` sits under `root`, so the input record can spell it relative to that root."""
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
        return True
    except ValueError:
        return False


def skipped_stages(settings: dict, *, has_protein: bool) -> dict:
    """The stages the run's own settings say will not run, with the reason each records.

    A stage here gets no directory, no script and no `skip.json`: `workflow.run` records it `skipped` from the
    manifest's `skipped_stages` and carries on. Only the settings decide this -- a stage script never decides a
    settings-driven skip at run time, because deciding it there would leave a stage directory nothing runs.

    A seed run's rule is the protocol's rather than a setting's: it stops after its production leg, so the extension
    and the final assessment are always skipped. Removal and back-mapping keep their own switches, so a seed with
    removal on still runs the micelle assessment and records the decision.
    """
    skipped = {}
    if not has_protein:
        skipped['Protein preparation'] = 'the run has no protein, so there is nothing to prepare'
    elif not settings.get('prepare_protein', True):
        skipped['Protein preparation'] = 'the run does not ask for protein preparation, so this stage has nothing to do'
    for name in ('Energy minimisation', 'NVT equilibration', 'NPT equilibration'):
        if float(settings.get(LEGS[name]['setting'], 1)) == 0:
            skipped[name] = LEGS[name]['reason']
    if not settings.get('remove_out_of_micelle', False):
        for name in ('Micelle assessment', 'CG extension MD', 'Final assessment'):
            skipped[name] = ('the run switched out-of-micelle removal off, so there is no assessment to make'
                             if name == 'Micelle assessment' else
                             'the run switched out-of-micelle removal off, so there is nothing to extend or assess')
    if not has_protein:
        skipped['Back-mapping (CG2AT2)'] = 'the run has no protein, so there is nothing to align'
    elif not settings.get('backmap', False):
        skipped['Back-mapping (CG2AT2)'] = 'the run switched back-mapping off, so this stage has nothing to do'
    if _role(settings) == SEED_ROLE:
        # A seed is one unrestrained production leg and then the state a family starts from: it never extends the
        # trajectory and never judges it a second time, whatever the form's removal switch says. The micelle
        # assessment keeps its own rule above, because a seed with removal on still records that decision.
        for name in ('CG extension MD', 'Final assessment'):
            skipped[name] = ('this is a seed run: it stops after its production leg, so there is nothing to extend '
                             'or assess')
    return skipped


def _cg_molecule(folder):
    """Whether a template's molecule folder states itself as a coarse-grained-only molecule.

    `metadata.kind == 'cg'` is the statement, and nothing else is read as one: a folder whose bead types look
    coarse-grained but whose metadata does not say so keeps every earlier behaviour, because a build that guessed
    would be simulating a molecule nobody classified.
    """
    path = Path(folder)/'metadata.json'
    if path.is_symlink() or not path.is_file():
        return False
    try:
        metadata = json.loads(path.read_text())
    except (OSError, ValueError):
        return False
    return isinstance(metadata, dict) and metadata.get('kind') == 'cg'


def _molecule_id(folder, root):
    """The molecule a template's folder belongs to: `molecules/<id>/`, not a version directory's own name.

    Which directories under `molecules/<id>/` are versions is `aa_molecules`' to say, so the id is found by
    resolving each molecule's stated versions and comparing the answer, rather than by counting path parts. A folder
    outside `molecules/` keeps its own name: it is not a catalogue molecule, and nothing else names it.
    """
    from dashboard.models.molecules import aa as aa_molecules
    folder = Path(folder)
    molecule_root = Path(root) / 'molecules'
    if molecule_root.is_dir() and not molecule_root.is_symlink():
        for id_folder in sorted(molecule_root.iterdir()):
            if id_folder.is_symlink() or not id_folder.is_dir():
                continue
            try:
                versions = aa_molecules.versions(molecule_root, id_folder.name)
            except ValueError:
                continue
            versioned = (aa_molecules.resolve(molecule_root, id_folder.name, version)[0] for version in versions)
            if folder == id_folder or folder in versioned:
                return id_folder.name
    return folder.name


def _imported_record(folder):
    """The imported CG record a template folder names, or `None` for a molecule folder.

    An imported model's folder carries `record.json` beside its `metadata.json`; the template's folder is the model,
    and the record is the only place its attached molecule, name and file digests are stated. A molecule folder has no
    record and keeps its own id. The record is read through the store, so a folder copied outside it is not mistaken
    for one.
    """
    from dashboard.models import cg_imports
    folder = Path(folder)
    if not _cg_molecule(folder) or not (folder / cg_imports.RECORD).is_file():
        return None
    try:
        record = cg_imports.get(folder.name)
        stored = cg_imports.folder(record['id'])
    except KeyError as exc:
        raise ValueError(f'the imported CG record in {folder} is missing') from exc
    except ValueError as exc:
        raise ValueError(f'the imported CG record in {folder} cannot be read: {exc}') from exc
    if stored.resolve() != folder.resolve():
        raise ValueError(f'{folder} is not the imported CG model its record {record["id"]} names')
    return record


def _cg_draft(folder, root):
    """The detergent draft a CG molecule folder supplies: its beads, positions and topology, with no mapping.

    The folder is validated through the catalogue's own `inspect`, so a pdc build accepts exactly the folders the
    catalogue lists; `cg_model` is the one reader of its `[ atoms ]` and `.gro`, and its positions are already
    relative to the molecule's centroid, which is the frame `pdc_build.stamp` re-centres against anyway. The
    folder may be a version directory, so it is inspected through the molecule id it belongs to rather than read as
    a molecule of its own.

    An imported CG model is a `kind: "cg"` folder too, but its molecule id is the record's attached molecule rather
    than the folder's own id. Its record is verified against its digests and its preprocessing check must have passed,
    because a failed or unavailable check is a model the import stored for inspection, never one to build from.
    """
    from dashboard.models import cg_imports
    from dashboard.models.molecules import aa as aa_molecules
    folder = Path(folder)
    imported = _imported_record(folder)
    if imported is not None:
        checks = imported.get('checks') if isinstance(imported.get('checks'), dict) else {}
        preprocess = checks.get('preprocess') if isinstance(checks.get('preprocess'), dict) else {}
        status = preprocess.get('status')
        if status != 'passed':
            detail = str(preprocess.get('detail') or 'no detail recorded')
            raise ValueError(f"the imported CG model {imported.get('name')} ({imported['id']}) cannot be built: its "
                             f"preprocessing check is {status or 'missing'}: {detail}")
        try:
            cg_imports.verify(imported)
            model = cg_imports.model(imported['id'])
        except (KeyError, ValueError) as exc:
            raise ValueError(f"the imported CG model {imported.get('name')} ({imported['id']}) cannot be read: "
                             f'{exc}') from exc
        return {'molecule_id': str(imported.get('molecule_id') or ''), 'residue': model['residue'],
                'beads': model['beads'], 'topology': model['topology'], 'terms': 0, 'reference_terms': 0,
                'fallback_terms': 0, 'net_charge': model['charge'], 'inputs': model['inputs']}
    molecule_id = _molecule_id(folder, root)
    molecule_root = Path(root) / 'molecules'
    if (molecule_root / molecule_id).is_dir():
        record = aa_molecules.inspect(molecule_root, molecule_id, generate_metadata=False)
    else:
        record = aa_molecules.inspect(folder.parent, folder.name, generate_metadata=False)
    capability = record['capabilities']['cg']
    if not record['valid'] or not capability['executable']:
        raise ValueError('; '.join(record['issues'] or capability['blockers']))
    model = aa_molecules.cg_model(folder)
    return {'molecule_id': molecule_id, 'residue': model['residue'], 'beads': model['beads'],
            'topology': model['topology'], 'terms': 0, 'reference_terms': 0, 'fallback_terms': 0,
            'net_charge': model['charge'], 'inputs': model['inputs']}


def _limitations(model):
    """What a build does not claim, said by what it actually did.

    Two sentences used to be written into every run -- that the detergent is one centre per molecule, and that the
    assessment, removal, extension and back-mapping stage scripts are unimplemented. Both read as "this pipeline is not
    there yet": the first is false for a build given a mapping (its beads, topology and bonds come from the mapping),
    and the second is false outright, because those scripts are copied into every run. A record that misstates what a
    run did is worse than one that says nothing.

    And a detergent simulated with its *fitted* bonded terms and one whose terms were looked up in the Martini 3
    references are different systems, so the sentence names which was built and, for a fit, the revision it came from:
    a reader must never have to open `detergent_CG.itp` to find out whether it holds fitted or reference terms.

    A CG-only molecule is a third case: its beads and terms are its own folder's, with no mapping to name and no
    conformation library to match, and saying "one centre per molecule" of it would be false in the other direction.
    An imported CG model is the same kind of build with a record behind it, so its sentence names the model, its id
    and the molecule it is attached to.
    """
    recorded = model.get('parameterization') or {}
    if recorded.get('kind') == 'imported':
        return [f"the detergent is the imported CG model {recorded.get('name')} ({recorded.get('imported_id')}) "
                f"attached to {recorded.get('molecule_id')} ({model.get('residue')}), read from its own topology and "
                "coordinates: no mapping was given and no conformation library was used, so its bonded terms are the "
                "model's own and no fitted parameterization was consumed"]
    if model.get('kind') == 'cg':
        return [f"the detergent is the CG-only molecule {model.get('molecule')} ({model.get('residue')}), read from "
                "its own topology and coordinates: no mapping was given and no conformation library was used, so its "
                "bonded terms are the folder's own and no fitted parameterization was consumed"]
    if not model.get('mapping'):
        return ['the detergent is one centre per molecule: no mapping was given, and the shipped templates carry no bead '
                'shape']
    mapping = Path(str(model['mapping'])).name
    recorded = model.get('parameterization') or {}
    if recorded:
        reference = (recorded.get('aa_reference') or {}).get('run_id') or 'no AA reference'
        validated = ('its record marks it scientifically validated' if recorded.get('scientifically_validated')
                     else 'its record marks it not scientifically validated')
        return [f"the detergent's bonded terms are the mapping's own parameterization, revision "
                f"{recorded.get('revision')} of content hash {recorded.get('content_hash')}, fitted "
                f"{_day(recorded.get('created_at'))} by {recorded.get('engine')} from AA run {reference}; {validated}",
                f"its beads and their positions are {mapping}, the mapping this run was given; the template supplied "
                'no bead shape']
    counts = ''
    if 'reference_terms' in model and 'fallback_terms' in model:
        counts = f", with {model['reference_terms']} reference terms and {model['fallback_terms']} fallbacks"
    return [f"the detergent's beads, topology and bonds are derived from {mapping}, the mapping this run was given"
            f'{counts}; the template supplied no bead shape']


def _day(value):
    """The date part of a recorded timestamp, for a sentence that says when something was made."""
    return str(value or '')[:10] or 'an unrecorded date'


# --- the replica protocol ------------------------------------------------------------------------------------------

def _seed_run(seed_run_id, runs_root=None):
    """The completed seed run a replica starts from, and its manifest.

    The seed is addressed by id in this workspace's run directory, so its name is one path segment and nothing else: a
    value carrying a separator or a `..` would let a posted setting read the filesystem. The role check is the one
    that also refuses a replica of a replica, and the status check the one that refuses a seed that has not finished
    writing the state a family reads. `runs_root` is the caller's own, because a worker thread must not guess the
    workspace from a context only the request thread set.
    """
    text = str(seed_run_id or '').strip()
    if not text or text in ('.', '..') or Path(text).name != text:
        raise ValueError(f'a replica needs the id of a seed run, not {seed_run_id!r}')
    seed_dir = (Path(runs_root) if runs_root else paths.current().runs) / text
    if seed_dir.is_symlink() or not seed_dir.is_dir():
        raise ValueError(f'the seed run {text} is not a run in this workspace')
    manifest_path = seed_dir / 'manifest.json'
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise ValueError(f'the seed run {text} has no manifest')
    try:
        manifest = json.loads(manifest_path.read_text())
    except ValueError as exc:
        raise ValueError(f'the seed run {text} has an unreadable manifest: {exc}') from exc
    if not isinstance(manifest, dict) or manifest.get(PROTOCOL_ROLE) != SEED_ROLE:
        raise ValueError(f'run {text} is not a seed run; a replica starts from a seed, not from another role')
    if manifest.get('status') != 'completed':
        raise ValueError(f'the seed run {text} has not completed (status {manifest.get("status")!r}); a replica '
                         'starts from a finished seed')
    return seed_dir, manifest


def _seed_file(seed_dir, relative, description):
    """One file a replica copies, refused unless it is the regular file the seed wrote, not a link."""
    path = Path(seed_dir) / relative
    if path.is_symlink() or not path.is_file():
        raise ValueError(f'the seed run has no {description} at {relative}')
    return path


def _seed_tree(seed_dir):
    """The protein topology tree a replica copies: its directory and every regular file under it.

    The seed's own `system.top` includes `../02_system/cg/<name>.itp`, so the tree moves with the start files or the
    copied topology does not resolve. A link anywhere in it is refused rather than followed: the replica records the
    bytes it copies, and a link's bytes are whatever its target happens to be.
    """
    root = Path(seed_dir) / SEED_PROTEIN_TREE
    if root.is_symlink() or not root.is_dir():
        raise ValueError(f'the seed run has no protein topology tree at {SEED_PROTEIN_TREE}')
    found = []
    for directory, dirs, names in os.walk(root, followlinks=False):
        for name in dirs:
            if (Path(directory) / name).is_symlink():
                raise ValueError(f'the seed run\'s protein topology tree holds a symbolic link: {name}')
        for name in names:
            path = Path(directory) / name
            if path.is_symlink() or not path.is_file():
                raise ValueError(f'the seed run\'s protein topology tree is not all regular files: {name}')
            found.append(path)
    if not found:
        raise ValueError(f'the seed run\'s protein topology tree at {SEED_PROTEIN_TREE} is empty')
    return root, sorted(found)


def _seed_sources(seed_dir):
    """Every file a replica copies, as `(role, source, target relative to the replica run)`.

    One list for the readiness answer, the copy and the record, so a seed the check calls ready is exactly the set of
    files the prepare copies.
    """
    sources = [
        ('start_coordinates', _seed_file(seed_dir, SEED_START_STRUCTURE, 'production start coordinates'),
         f'{STAGES_DIRECTORY}/{REPLICA_STAGE_DIRECTORY}/start.gro'),
        ('system_topology', _seed_file(seed_dir, SEED_TOPOLOGY, 'production system topology'),
         f'{STAGES_DIRECTORY}/{REPLICA_STAGE_DIRECTORY}/system.top'),
        ('detergent_topology', _seed_file(seed_dir, SEED_DETERGENT_TOPOLOGY, 'detergent topology'),
         f'{INPUTS_DIRECTORY}/{DETERGENT_TOPOLOGY}'),
    ]
    # The run's own detergent model: the analyses read its beads and tails beside the topology. Not every old seed
    # has the JSON, so its absence is not a refusal; the manifest's settings state the same model.
    geometry = seed_dir / INPUTS_DIRECTORY / DETERGENT_GEOMETRY
    if geometry.is_file() and not geometry.is_symlink():
        sources.append(('detergent_model', geometry, f'{INPUTS_DIRECTORY}/{DETERGENT_GEOMETRY}'))
    root, files = _seed_tree(seed_dir)
    for path in files:
        sources.append(('protein_topology', path,
                        (Path(SEED_PROTEIN_TREE) / path.relative_to(root)).as_posix()))
    return sources


def _recorded_tools(names):
    """The tools one run resolves, by path and digest, with an unresolved one recorded rather than raising.

    Readiness is the layer that blocks a run for a missing tool (see `readiness`); `prepare` records what the host
    has so a report written later can still say which executable a run would have used.
    """
    recorded = {}
    for name in names:
        found = tools.tool_path(name)
        recorded[name] = ({'path': found, 'sha256': files.sha256(found)} if found
                          else {'path': name, 'ready': False,
                                'detail': ('not declared or not executable: the optional protein-preparation step '
                                           'refuses by name when a run asks for it'
                                           if name == pdc_preparation.TOOL
                                           else 'not declared or not executable')})
    return recorded


def _prepare_replica(run_dir, supplied: dict) -> None:
    """Write a replica: the seed's copied start files, its own `replica.mdp`, and the one stage it runs.

    A replica is production only. It does not rebuild or equilibrate, so it copies the seed's final coordinates, the
    seed's production topology and the small topology tree they include, draws fresh velocities at 300 K with its own
    recorded seed, and runs the production physics for its own duration. Every copy's source and sha256 is recorded in
    `inputs/replica_start.json`, and the run reads its own bytes from then on: the seed may be renamed or moved.
    """
    run_dir = Path(run_dir)
    seed_id = supplied.get('seed_run_id')
    # The replica's own run directory sits directly under the runs root, so its parent is the root the seed is in --
    # the same directory the coordinator looked the seed up in, without asking a worker thread's context.
    seed_dir, seed_manifest = _seed_run(seed_id, run_dir.parent)
    seed_id = seed_dir.name

    inputs = run_dir / INPUTS_DIRECTORY
    stage = run_dir / STAGES_DIRECTORY / REPLICA_STAGE_DIRECTORY
    inputs.mkdir(parents=True, exist_ok=True)
    stage.mkdir(parents=True, exist_ok=True)

    copies = []
    for role, source, relative in _seed_sources(seed_dir):
        target = run_dir / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        copies.append({'role': role, 'source': str(Path(source).resolve()), 'path': relative,
                       'sha256': files.sha256(target)})
    files.atomic_json(
        inputs / REPLICA_START_NAME,
        {'seed_run_id': seed_id, 'seed_status': seed_manifest.get('status'), 'files': copies})

    # The replica inherits the seed's physics -- the timestep, the output cadence, the cut-offs and the production
    # couplings -- and states only its own family fields. A seed's own protocol settings are not inherited: the
    # replica's duration and velocity seed are its own, and the role is what makes this run a replica.
    inherited = {key: value for key, value in (seed_manifest.get('settings') or {}).items()
                 if key not in PROTOCOL_SETTINGS}
    # The engine builds a replica's row from the seed's settings, so the seed's own duration can arrive here too; it
    # is not this run's number, and the record must not state two roles' durations.
    own = {key: value for key, value in supplied.items() if key != 'seed_ns'}
    numbers = _numbers({**inherited, **own}, ignore_unknown=True)
    index = _count(numbers.get('replica_index'))
    count = _count(numbers.get('replica_count', REPLICA_COUNT_DEFAULT))
    velocity_seed = _count(numbers.get('replica_seed'))
    replica_ns = float(numbers.get('replica_ns', REPLICA_NS_DEFAULT))
    if index is None or index < 1:
        raise ValueError('a replica needs its 1-based position in the family: replica_index is missing or invalid')
    if count is None or count < 1:
        raise ValueError('a replica needs the size of its family: replica_count is missing or invalid')
    if index > count:
        raise ValueError(f'replica {index} cannot belong to a family of {count}')
    if velocity_seed is None or velocity_seed < 1:
        raise ValueError('a replica needs its velocity seed: replica_seed is missing or invalid')
    numbers.update({PROTOCOL_ROLE: REPLICA_ROLE, 'seed_run_id': seed_id, 'replica_index': index,
                    'replica_count': count, 'replica_seed': velocity_seed, 'replica_ns': replica_ns})
    # The analyses tell a protein run from an empty micelle by the run's own record: the detergent model and the tail
    # beads are not numbers, so `_numbers` dropped them above. The seed states them; the replica must too, or its
    # structure analysis would read the protein-free branch.
    for key in ('detergent_model', 'tail_beads'):
        if key in (seed_manifest.get('settings') or {}):
            numbers[key] = (seed_manifest.get('settings') or {})[key]
    devices.require(numbers['mdrun_gpu'])

    # The production physics, at the replica's own duration and with its own recorded velocity seed. `dt` follows the
    # seed's production timestep when the seed named one, so a replica cannot run different physics from its seed.
    dt = _dt_ps(REPLICA_PROFILE, numbers, ASSESSMENT_TIMESTEP)
    steps = round(replica_ns * 1000 / dt)
    values = _mdp_run_values(REPLICA_PROFILE, numbers,
                             {'nsteps': steps, 'gen-seed': velocity_seed, 'ld-seed': velocity_seed})
    if ASSESSMENT_TIMESTEP in numbers:
        values['dt'] = dt
    write_mdp(REPLICA_PROFILE, stage / REPLICA_MDP, values)

    # The Martini 3 set is read in place from `references/`, exactly as the seed reads it: the copied topology names
    # the published files from its own stage directory, and the manifest records the version and every file read.
    references = []
    for name in FORCEFIELD_FILES:
        references.append(run_inputs.published('force_field', martini3.relative(name), label=name))
    numbers['force_field'] = {**FORCEFIELD_SOURCE, 'version': martini3.VERSION, 'files': list(FORCEFIELD_FILES),
                              'root': 'references'}

    manifest = {}
    if (run_dir / 'manifest.json').is_file():
        try:
            manifest = json.loads((run_dir / 'manifest.json').read_text())
        except ValueError:
            manifest = {}
    metadata = {**manifest, 'run_type': 'pdc', 'settings': numbers,
                'protein': seed_manifest.get('protein') or '', 'template': seed_manifest.get('template') or '',
                'protocol_role': REPLICA_ROLE, 'seed_run_id': seed_id, 'replica_index': index,
                'replica_count': count, 'replica_seed': velocity_seed, 'replica_ns': replica_ns,
                # One file, written into the stage directory rather than `inputs/`, so it is recorded by name here
                # rather than found by the loop that scans `inputs/`.
                'mdp_profiles': {REPLICA_MDP: REPLICA_PROFILE},
                'limitations': [f'this is replica {index} of {count} started from the seed run {seed_id}: it copies '
                                "that seed's coordinates and topology and draws its own starting velocities "
                                f'(gen-seed {velocity_seed}); it does not rebuild, equilibrate or back-map']}
    protocol.write_prepared_manifest(
        run_dir, metadata, tools=_recorded_tools(('gmx',)), plan=_plan({'settings': numbers}),
        skipped={}, environment=devices.environment_record(manifest.get('environment')),
        references=references, scripts={REPLICA_STAGE.name: REPLICA_STAGE.script})


def _replica_readiness(settings, runs_root=None):
    """What a replica needs: the completed seed it names, its start files, and the one tool its stage runs."""
    from dashboard.execution.environment import probe_tool

    checks, blockers = [], []
    label = 'Seed run'
    try:
        seed_dir, _ = _seed_run((settings or {}).get('seed_run_id'), runs_root)
        _seed_sources(seed_dir)
    except ValueError as exc:
        blockers.append(str(exc))
        checks.append({'label': label, 'path': str((settings or {}).get('seed_run_id') or 'none'), 'ready': False,
                       'detail': str(exc)})
    else:
        checks.append({'label': label, 'path': str(seed_dir), 'ready': True,
                       'detail': 'a completed seed run with its production state, topology and detergent model'})
    executable = tools.tool_path('gmx')
    ok, detail = probe_tool(executable) if executable else (False, 'Executable not found')
    checks.append({'label': 'gmx', 'path': executable or 'gmx', 'ready': ok, 'detail': detail})
    if not ok:
        blockers.append(f'gmx: {detail}')
    return {'ready': not blockers, 'checks': checks, 'blockers': blockers}


def prepare(run_dir, *, protein=None, template=None, settings=None, project_root=None, mapping=None, **kwargs):
    """Write the run: one directory per stage that will run, the data they read, and the manifest naming both.

    `stages/` holds only stages the settings say will run; `inputs/` holds what this function synthesized, recorded
    in `inputs.json`. Everything the run reads that already existed -- the published Martini libraries, the template,
    the protein, the mapping -- is named by path and digest in the manifest rather than copied, and every stage's
    script is a repository file recorded in `stage_scripts`.

    A run that states `protocol_role = replica` is a different shape: it builds nothing and writes one stage from the
    seed it names (`_prepare_replica`). A seed is the ordinary chain with its production leg set to `seed_ns`.

    `protein` and `template` are paths relative to `project_root` -- the spelling `catalog` reports, so the panel's
    own choice can be handed straight in. `mapping` is a saved CG mapping for the detergent: with it, the run's
    detergent is a real coarse-grained molecule (its beads' centres computed from the atomistic structure, and its
    topology either the mapping's own current parameterization -- when it was fitted -- or the terms derived from the
    Martini 3 references and the geometry); without it, the build records that it is centres-only and the stage stops
    where it always did, rather than pretending a dot is a molecule. The exception is a template whose molecule
    folder states `kind: "cg"`: that molecule's own `[ atoms ]` and `.gro` are the model, so it builds real beads
    without a mapping, and the record states that it consumed neither a mapping nor a conformation library.

    A build with a template and no protein is the design spec's empty micelle: the protein stages are skipped, so an
    absence that is a choice is told apart from one that is an oversight -- an oversight has no template at all.
    """
    # The panel's spelling is translated before validation, because `validate_payload` reads the builders' names
    # and would otherwise see a missing seed where the caller sent one.
    supplied = _with_posres_legs({_ALIASES.get(key) or key: value
                                  for key, value in {**(settings or {}), **kwargs}.items()})
    # A replica is not a build: it reads the seed it names, copies that seed's state and writes one stage, so the
    # template/protein the other roles require play no part. The role decision is made before anything is resolved.
    if _role(supplied) == REPLICA_ROLE:
        _prepare_replica(run_dir, supplied)
        return
    if not template:
        raise ValueError('a pdc build needs a detergent template')
    choices = validate_payload({'protein': protein, 'template': template, **supplied})
    numbers = settings_from(supplied)
    # The device must be one this host reports, refused here rather than by mdrun three stages in. A host with no
    # devices is not a refusal (`devices.require`), and the index travels to the stage scripts as MDRUN_FLAGS.
    devices.require(numbers['mdrun_gpu'])
    numbers.update({'seed': choices['seed'], 'aggregation_number': choices['aggregation_number'],
                    'salt_molar': choices['salt_molar'], 'backmap': choices['backmap'],
                    'protein_vsite': choices['protein_vsite']})
    role = _role(numbers)
    if role in (SEED_ROLE, REPLICA_ROLE):
        numbers[PROTOCOL_ROLE] = role
    if role == SEED_ROLE:
        # A seed's whole production leg is `seed_ns`: it is the sampling the family starts from, and the extension
        # duration is not folded into it (the seed never runs an extension -- `skipped_stages` says so).
        numbers['seed_ns'] = float(numbers.get('seed_ns', SEED_NS_DEFAULT))
        numbers['assessment_ns'] = numbers['seed_ns']

    run_dir = Path(run_dir)
    root = Path(project_root or Path.cwd()).resolve()
    protein_path = (root / str(protein)) if protein else None
    template_path = root / str(template)
    if protein_path is not None and not protein_path.is_file():
        raise ValueError(f'the pdc protein is not a file: {protein_path}')
    if not template_path.is_file():
        raise ValueError(f'the pdc template is not a file: {template_path}')
    # The chain selection is checked against the file it selects from, which is the first place the file is resolved:
    # a chain the structure does not name is refused here, with the file's own list, rather than reaching the build
    # and quietly simulating something else. A protein-free build has nothing to select and records no selection.
    selected_chains = validate_chains(protein_path, choices['protein_chains']) if protein_path is not None else None
    numbers['protein_chains'] = selected_chains
    numbers['prepare_protein'] = choices['prepare_protein']
    numbers['remove_out_of_micelle'] = choices['remove_out_of_micelle']
    # The plan's step 1 is a step *about a protein*: a run with none has nothing for it to rebuild, and a run that
    # asked for it anyway would be recorded as having prepared a structure that does not exist. Refused here, where
    # the protein is resolved, rather than as a stage that skips what the caller asked for.
    if numbers['prepare_protein'] and protein_path is None:
        raise ValueError('a protein-free build has no protein to prepare: protein preparation (PDB2PQR) needs a '
                         'structure, and this run is an empty micelle')

    from micelle import registry
    record = registry.load_template(template_path)
    template_issues = list(registry.validate_template(record))
    # Which beads form the hydrophobic core is the template's to say (a bead role of "tail"), because only the
    # assignment knows it. A template that does not say is not refused here -- the criterion refuses when it has
    # nothing to judge, which is the stage that actually needs the answer.
    numbers['tail_beads'] = [str(bead.get('name')) for bead in record.beads
                             if str(bead.get('role') or '').lower() == 'tail']
    numbers['tail_beads_source'] = 'the template, from its bead roles'

    # The stages the run's own settings say will not run. They get no directory, no script and no `skip.json`: the
    # executor records each one `skipped` from this mapping, with its reason, and the run carries on.
    skipped = skipped_stages(numbers, has_protein=protein_path is not None)
    inputs = run_dir / INPUTS_DIRECTORY
    inputs.mkdir(parents=True, exist_ok=True)
    stage_root = run_dir / STAGES_DIRECTORY
    for stage in _stages_for(numbers):
        if stage.name in skipped:
            continue
        (stage_root / Path(stage.relative).parent).mkdir(parents=True, exist_ok=True)

    # What the run reads that already existed is named by path rather than copied: the published Martini 3
    # libraries under `references/`, the detergent template's own topology, the protein and the mapping. The force
    # field is recorded by its published set version; the inputs name the repository paths the stages read.
    workspace = paths.current().workspace
    # An imported CG model's template lives in the workspace store, which may lie outside the project root; the record
    # is read before any input is recorded so a malformed record refuses rather than being named.
    imported_record = _imported_record(template_path.parent)
    references = []
    for name in FORCEFIELD_FILES:
        references.append(run_inputs.published('force_field', martini3.relative(name), label=name))
    numbers['force_field'] = {**FORCEFIELD_SOURCE, 'version': martini3.VERSION, 'files': list(FORCEFIELD_FILES),
                              'root': 'references'}
    template_topology = template_path.parent / record.topology
    if imported_record is not None:
        if _contains(workspace, template_topology):
            references.append(run_inputs.store('detergent_template', template_topology, label=str(record.topology),
                                               workspace_root=workspace))
        else:
            references.append(run_inputs.absolute('detergent_template', template_topology,
                                                  label=str(record.topology)))
    else:
        references.append(run_inputs.published('detergent_template', template_topology,
                                               label=str(record.topology), repo_root=root))
    if protein_path is not None:
        resolved_protein = protein_path.resolve()
        if _contains(root, resolved_protein):
            references.append(run_inputs.published('protein', resolved_protein, label=str(protein), repo_root=root))
        else:
            # An imported structure outside the repository: recorded absolutely, because it has no relative spelling.
            references.append(run_inputs.absolute('protein', resolved_protein, label=str(protein)))
    else:
        (inputs / 'protein.pdb').write_text('; no protein: this is an empty-micelle build\n')
    (inputs / 'system_EMPTY.top').write_text(_empty_topology())
    # The detergent's coarse-grained model: derived from the run's own mapping, or -- for a CG-only molecule -- read
    # from the folder the template names. Either way this is the topology the system will include and the bead
    # geometry the placement stamps. A build with neither is recorded as centres-only. The workspace is resolved here
    # because two records below are read from it: the mapping's own store entry and, when the run names one, the
    # conformation library.
    model = {'mapping': None, 'terms': 0, 'reference_terms': 0, 'fallback_terms': 0,
             'source': 'no mapping: the detergent is one centre per molecule'}
    model_tail_beads = []
    tail_beads_source = ("the run's own mapping: beads of the aliphatic carbon family (C, SC, TC), because the "
                         'template names no tail roles')
    if mapping is not None:
        from detergent_pdc.execution import pdc_preview
        from detergent_pdc.models.molecules import detergent_cg
        # A saved candidate arrives by name, not by path, and the preview resolves the same names for the picture it
        # draws: one resolver, so the run and the frame it previews cannot mean two different files.
        source = pdc_preview.resolve_mapping(mapping, root)
        if not source.is_file():
            raise ValueError(f'the detergent mapping is not a file: {mapping}')
        source = source.resolve()
        if _contains(workspace, source):
            references.append(run_inputs.store('mapping', source, label=source.name, workspace_root=workspace))
        else:
            references.append(run_inputs.absolute('mapping', source, label=source.name))
        draft = detergent_cg.derive(source, root / 'molecules', root)
        # The mapping's own fit, when it has one: the run simulates the terms that were fitted against an AA
        # reference, and only falls back to the references-and-geometry derivation when the mapping carries no
        # current revision. The geometry stays the mapping's in both cases -- the fit decides the terms, the
        # mapping decides where the beads are -- so the placement is unchanged by which one this is. The resolver
        # is `detergent_cg`'s own, because the New run preview makes the same claim about the same build.
        adopted = detergent_cg.adopt_stored(draft, detergent_cg.candidate(source))
        (inputs / DETERGENT_TOPOLOGY).write_text(adopted['topology'] if adopted else draft['topology'])
        (inputs / DETERGENT_GEOMETRY).write_text(json.dumps(draft, indent=2, sort_keys=True))
        model = {'mapping': str(source), 'residue': draft['residue'], 'beads': len(draft['beads'])}
        if adopted:
            model.update({'terms': adopted['total'], 'term_kinds': adopted['terms'],
                          'parameterization': adopted['parameterization'],
                          'source': detergent_cg.terms_source(adopted, draft)})
        else:
            model.update({'terms': draft['terms'], 'reference_terms': draft['reference_terms'],
                          'fallback_terms': draft['fallback_terms'],
                          'source': detergent_cg.terms_source(None, draft)})
        # The mapping answers for itself when the template cannot: a bead of the aliphatic carbon family is a tail
        # bead, and the sugar and polar families are not. This is what lets the criterion judge a run whose template is
        # still the skeleton -- one bead, no roles -- instead of refusing it. A ring interaction site is a virtual
        # site (TC4), not a tail bead, so the family reader excludes it.
        model_tail_beads = [str(bead['name']) for bead in draft.get('beads', [])
                            if pdc_placement.tail_bead(bead)]
    elif _cg_molecule(template_path.parent):
        # The mapping-free branch: the chosen detergent is a first-class `cg` molecule, and its own folder is the
        # model. The same draft shape a mapping derives is synthesized from `[ atoms ]` and the `.gro`, so the build
        # stage reads one geometry file either way; what a mapping would add -- a fitted parameterization and a
        # conformation library matched bead for bead -- is stated as a limitation rather than invented. An imported CG
        # model is the same kind of folder with a record behind it: the folder is the model, the record supplies its
        # attached molecule id and its own preprocessing check must have passed.
        folder = template_path.parent
        if imported_record is not None:
            molecule = str(imported_record.get('molecule_id') or '')
            draft = _cg_draft(folder, root)
            (inputs / DETERGENT_TOPOLOGY).write_text(draft['topology'])
            (inputs / DETERGENT_GEOMETRY).write_text(json.dumps(draft, indent=2, sort_keys=True))
            recorded_files = imported_record.get('files') if isinstance(imported_record.get('files'), dict) else {}
            checks = imported_record.get('checks') if isinstance(imported_record.get('checks'), dict) else {}
            preprocess = checks.get('preprocess') if isinstance(checks.get('preprocess'), dict) else {}
            topology_entry = (recorded_files.get('topology')
                              if isinstance(recorded_files.get('topology'), dict) else {})
            coordinates_entry = (recorded_files.get('coordinates')
                                 if isinstance(recorded_files.get('coordinates'), dict) else {})
            parameterization = {'kind': 'imported', 'imported_id': imported_record['id'],
                                'name': imported_record.get('name'), 'molecule_id': molecule,
                                'residue': draft['residue'],
                                'topology_sha256': topology_entry.get('sha256'),
                                'coordinates_sha256': coordinates_entry.get('sha256'),
                                'preprocess_check': {'status': preprocess.get('status'),
                                                     'checked_at': preprocess.get('checked_at'),
                                                     'force_field': preprocess.get('force_field')}}
            model = {'mapping': None, 'kind': 'cg', 'molecule': molecule, 'residue': draft['residue'],
                     'beads': len(draft['beads']), 'terms': 0, 'reference_terms': 0, 'fallback_terms': 0,
                     'imported_id': imported_record['id'], 'imported_name': imported_record.get('name'),
                     'parameterization': parameterization,
                     'source': f"the imported CG model {imported_record.get('name')} "
                               f"({imported_record['id']}), read from its own topology and coordinates"}
            topology_file = folder / draft['inputs']['topology']
            label = f'imported_cg/{imported_record["id"]}'
            if _contains(workspace, folder):
                references.append(run_inputs.store('detergent_model', topology_file, label=label,
                                                   workspace_root=workspace))
            elif _contains(root, folder):
                references.append(run_inputs.published_tree('detergent_model', folder, label=label, repo_root=root))
            else:
                references.append(run_inputs.absolute('detergent_model', topology_file, label=label))
            model_tail_beads = [str(bead['name']) for bead in draft['beads']
                                if pdc_placement.tail_bead(bead)]
            tail_beads_source = ("the imported CG model's own topology: beads of the aliphatic carbon family "
                                 "(C, SC, TC), because the template names no tail roles")
        else:
            molecule = _molecule_id(folder, root)
            draft = _cg_draft(folder, root)
            (inputs / DETERGENT_TOPOLOGY).write_text(draft['topology'])
            (inputs / DETERGENT_GEOMETRY).write_text(json.dumps(draft, indent=2, sort_keys=True))
            model = {'mapping': None, 'kind': 'cg', 'molecule': molecule, 'residue': draft['residue'],
                     'beads': len(draft['beads']), 'terms': 0, 'reference_terms': 0, 'fallback_terms': 0,
                     'source': f'the CG molecule {molecule}, read from its own topology and coordinates'}
            topology_file = folder / draft['inputs']['topology']
            if _contains(root, topology_file):
                references.append(run_inputs.published_tree('detergent_model', folder,
                                                            label=f'molecules/{molecule}', repo_root=root))
            else:
                references.append(run_inputs.absolute('detergent_model', topology_file, label=f'molecules/{molecule}'))
            model_tail_beads = [str(bead['name']) for bead in draft['beads']
                                if pdc_placement.tail_bead(bead)]
            tail_beads_source = ("the CG molecule's own topology: beads of the aliphatic carbon family (C, SC, TC), "
                                 'because the template names no tail roles')
    numbers['detergent_model'] = model
    if not numbers['tail_beads'] and model_tail_beads:
        # The template is the long-term home for this, but the skeleton names no roles: the run's own model answers
        # instead, and the settings record which source was used so a reader knows what the criterion was told.
        numbers['tail_beads'] = model_tail_beads
        numbers['tail_beads_source'] = tail_beads_source
    # The shapes this build stamps, when it names a library. Resolved after the model it is matched against and before
    # the settings file every stage reads, so the file the build stage re-verifies names exactly the library this
    # preparation validated. The store is read in place and recorded by path and digest like every other input; the
    # `conformations_*` keys are what `pdc_build` reads, so they are written once, here, and travel to the settings
    # file, the manifest's settings and `inputs.json` through the writes below.
    spec = choices['conformation_library']
    if spec:
        if model['mapping'] is None:
            raise ValueError('a conformation library needs the run\'s own detergent model: this build names no '
                             'mapping, so there are no beads to shape or to match the library against')
        from detergent_pdc import conformations
        library = conformations.resolve(workspace, spec, build=True)
        library.assert_matches(residue=draft['residue'], beads=[bead['name'] for bead in draft['beads']],
                               mapping_sha256=files.sha256(Path(model['mapping'])))
        references.append(run_inputs.store('detergent_conformations', library.path,
                                           label=f'{library.residue}-{library.key}', workspace_root=workspace))
        numbers['conformation_library'] = spec
        numbers.update({'conformations_library': str(library.path.resolve()),
                        'conformations_key': library.key,
                        'conformations_sha256': library.sha256,
                        'conformations_size': library.size,
                        'conformations_runs': [source['run_id'] for source in library.sources],
                        'conformations_mode': spec['mode'],
                        'conformations_mapping_sha256': library.mapping_sha256,
                        'conformations_producer': conformations.producer()})
    # The run's own decisions, in the file every stage reads them from. Written after the mapping resolved, because
    # the model and the tail beads are part of what the criterion is told.
    (inputs / SETTINGS_NAME).write_text(json.dumps(
        {'project_root': str(root), 'protein': str(protein) if protein else '', 'template': str(template),
         **numbers},
        indent=2, sort_keys=True))
    assessment_steps = _assessment_mdp(inputs, numbers)
    extension_ps = _extension_inputs(inputs, numbers, skipped)
    equilibration_steps = _equilibration_mdps(inputs, numbers, skipped, has_protein=protein_path is not None)
    if 'Energy minimisation' not in skipped or 'CG extension MD' not in skipped:
        # Solvation's fix-up mdp, for the first leg and for the extension's restart alike; Insane packs the water.
        write_mdp('pdc-ions-v1', inputs / 'ions.mdp')
    # A tool that is not resolvable is recorded as unresolved rather than raising here, because readiness is the layer
    # that blocks a run for it.
    recorded_tools = _recorded_tools(('gmx', 'martinize2', pdc_preparation.TOOL))
    # The record is merged into whatever the coordinator already wrote rather than replacing it: a run's manifest
    # carries the executor's own keys, and replacing the file left the worker reading a manifest with no `stages`.
    manifest = {}
    if (run_dir / 'manifest.json').is_file():
        try:
            manifest = json.loads((run_dir / 'manifest.json').read_text())
        except ValueError:
            manifest = {}
    metadata = {**manifest,
                'run_type': 'pdc', 'settings': numbers,
                'protein': str(protein) if protein else '', 'template': str(template),
                'template_issues': template_issues, 'assessment_steps': assessment_steps,
                'extension_ps': extension_ps, 'equilibration_steps': equilibration_steps,
                # The run's role, at the top level so a reader (and the engine's family lookup) does not have to
                # interpret the settings block. A single run states `single`, which is what an absent key always meant.
                'protocol_role': role,
                # The reviewed physics behind each MDP `prepare` wrote, so the run can be read without opening them.
                'mdp_profiles': {name: profile for name, profile in MDP_PROFILES.items()
                                 if (inputs / name).is_file()},
                'limitations': _limitations(model)}
    protocol.write_prepared_manifest(
        run_dir, metadata, tools=recorded_tools, plan=_plan({'settings': numbers}), skipped=skipped,
        environment=devices.environment_record(manifest.get('environment')), references=references,
        scripts={stage.name: stage.script for stage in _stages_for(numbers)})


def _plan(metadata=None):
    """Every stage as `(name, relative)` pairs, in the order they run, the spelling a run's manifest records.

    A replica's plan is its one production stage; every other role keeps the protocol's ten.
    """
    return [[stage.name, stage.relative] for stage in _stages_for(_metadata_settings(metadata))]


def stage_contract(metadata=None):
    """The contract in the shape the other run types publish: `(plan, inputs, outputs)`.

    The pdc stages are the same for every payload -- nothing here is per molecule yet -- so only the metadata's role
    is read, and only a replica answers with a different list.
    """
    stages = _stages_for(_metadata_settings(metadata))
    return (_plan(metadata),
            {stage.name: list(stage.inputs) for stage in stages},
            {stage.name: list(stage.outputs) for stage in stages})


def stages(metadata=None):
    """The stage records themselves, for a caller that wants more than the plan."""
    return tuple(_stages_for(_metadata_settings(metadata)))


def stage_defaults():
    return dict(DEFAULTS)


def normalize_settings(settings=None, profile='standard'):
    """The panel's payload in the builders' spelling, validated. The profile has no pdc meaning yet."""
    # `ignore_unknown=False`: a settings payload is settings. A typo reaching this point used to vanish into the
    # defaults, which is how a run came to be built with a number nobody chose.
    return _numbers(settings or {}, ignore_unknown=False)


def _sampling_text(total_ns: float) -> str:
    """The run's total CG sampling as one token: `202ns`, `1us`, `1.5us` -- microseconds past a thousand, trimmed."""
    if total_ns >= 1000:
        return f'{total_ns / 1000:g}us'
    return f'{total_ns:g}ns'


def generated_label(molecule, settings=None, *, protein=None) -> str:
    """A run's name from the choices that describe it, so a panel field can be filled rather than guessed.

    `[detergent]_micelle_[count]_[conformation]_[time]` for an empty micelle and
    `[detergent]_[protein stem]_[count]_[conformation]_[time]` with a protein; a **seed** ends in `_seed` instead of a
    time, because its length is the seed duration and the extension never runs. The settings are read through the
    adapter's own normalizer, so the panel's spellings (`pdc_assessment_ns`) mean what they mean everywhere else;
    a payload the normalizer cannot accept falls back to the defaults merged with what was supplied, because a label
    is a convenience and must not refuse a build the real settings reader might still accept. The conformation is
    `libconf` whenever the run draws from a library and `1conf` otherwise, and the time is the total CG sampling
    (assessment plus extension) or a replica's `replica_ns`. The result is capped at 160 characters.
    """
    supplied = settings if isinstance(settings, dict) else {}
    try:
        numbers = normalize_settings(supplied)
    except ValueError:
        numbers = {**DEFAULTS, **supplied}
    detergent = re.sub(r'[\s/]+', '_', str(molecule)).strip('_') or 'detergent'
    count = int(float(numbers.get('aggregation_number', DEFAULTS['aggregation_number'])))
    conformation = 'libconf' if numbers.get('conformation_library') else '1conf'
    middle = re.sub(r'[\s/]+', '_', Path(str(protein)).stem).strip('_') if protein else 'micelle'
    if numbers.get(PROTOCOL_ROLE) == SEED_ROLE:
        # A seed is named by what it is, not by its length: the family's starting state is `_seed`.
        return '_'.join([detergent, middle, str(count), conformation, 'seed'])[:160]
    if numbers.get(PROTOCOL_ROLE) == REPLICA_ROLE:
        total_ns = float(numbers.get('replica_ns', REPLICA_NS_DEFAULT))
    else:
        total_ns = (float(numbers.get('assessment_ns', DEFAULTS['assessment_ns']))
                    + float(numbers.get('extension_ns', DEFAULTS['extension_ns'])))
    return '_'.join([detergent, middle, str(count), conformation, _sampling_text(total_ns)])[:160]


def readiness(protein=None, template=None, project_root=None, settings=None, runs_root=None, **kwargs):
    """What a protein-detergent build needs, in the shape every run type answers with.

    The template is checked by its own reader and validator, because those are the two things that decide whether
    it can build a system at all; the executables are resolved through the declared tools, so a build that names a
    tool the machine does not have is blocked here rather than in the middle of a stage. An empty micelle is a
    choice the caller states, so a missing protein is reported as an absence rather than a blocker when it is one.

    A replica builds nothing: it needs the completed seed its settings name and `gmx`, so that question is answered
    instead of the template/protein one (a replica row carries neither).
    """
    if _role(settings) == REPLICA_ROLE:
        return _replica_readiness(settings, runs_root)
    from dashboard.execution.environment import probe_tool
    from micelle import registry

    checks, blockers = [], []
    root = Path(project_root or Path.cwd())
    paths_named = {}
    for label, value in (('Protein', protein), ('Detergent template', template)):
        if not value:
            if label == 'Protein' and template:
                checks.append({'label': label, 'path': 'none (empty micelle)', 'ready': True,
                               'detail': 'no protein by choice: the protein stages are skipped'})
            else:
                blockers.append(f'{label}: none selected')
            continue
        path = Path(value) if Path(value).is_absolute() else root / str(value)
        paths_named[label] = path
        found = path.is_file()
        checks.append({'label': label, 'path': str(value), 'ready': found,
                       'detail': 'found' if found else f'not a file: {path}'})
        if not found:
            blockers.append(f'{label}: not a file: {path}')

    template_path = paths_named.get('Detergent template')
    if template_path is not None and template_path.is_file():
        try:
            record = registry.load_template(template_path)
            issues = list(registry.validate_template(record))
            detail = '; '.join(issues) or 'coordinates and topology present'
        except (ValueError, OSError) as exc:
            issues, detail = [str(exc)], str(exc)
        checks.append({'label': 'Template files',
                       'path': f'{template_path.name}', 'ready': not issues, 'detail': detail})
        blockers.extend(issues)
        # An imported CG model's template is only buildable when its record's preprocessing check passed and its files
        # still match the recorded digests; `_cg_draft` is the same reader `prepare` uses, so readiness and the build
        # cannot disagree about which imported model is usable.
        if _cg_molecule(template_path.parent):
            try:
                imported = _imported_record(template_path.parent)
            except ValueError as exc:
                imported, failed = None, str(exc)
            else:
                failed = None
            if imported is not None:
                try:
                    _cg_draft(template_path.parent, root)
                except (OSError, ValueError) as exc:
                    ok, detail = False, str(exc)
                    blockers.append(detail)
                else:
                    ok = True
                    detail = (f"imported CG model {imported.get('name')} ({imported['id']}): "
                              'preprocessing check passed')
                checks.append({'label': 'Imported CG model',
                               'path': str(imported.get('name') or imported['id']),
                               'ready': ok, 'detail': detail})
            elif failed is not None:
                checks.append({'label': 'Imported CG model', 'path': template_path.parent.name,
                               'ready': False, 'detail': failed})
                blockers.append(failed)

    for name in ('gmx', 'martinize2'):
        executable = tools.tool_path(name)
        ok, detail = probe_tool(executable) if executable else (False, 'Executable not found')
        checks.append({'label': name, 'path': executable or name, 'ready': ok, 'detail': detail})
        if not ok:
            blockers.append(f'{name}: {detail}')
    # The preparer the optional Prepare step runs. A **check**, not a blocker, and that is the rule for a tool a run
    # type may not invoke at all: a run that does not ask for protein preparation does not need `pdb2pqr`, and the
    # step itself refuses by name when one does ask and the tool is not there. The row is here so the reader can see
    # whether their machine has it before they switch the step on.
    executable = tools.tool_path(pdc_preparation.TOOL)
    ok, detail = probe_tool(executable) if executable else (False, 'Executable not found')
    checks.append({'label': pdc_preparation.TOOL, 'path': executable or pdc_preparation.TOOL, 'ready': ok,
                   'detail': (f'{detail} -- the optional Prepare step rebuilds and protonates with it' if ok else
                              'not resolvable: a run that asks for protein preparation -- which is the default where '
                              'there is a protein -- skips that step and coarse-grains the structure as deposited')})
    return {'ready': not blockers, 'checks': checks, 'blockers': blockers}


def tool_metadata():
    """The tools a pdc run resolves and records: the executables its stages call."""
    return tools.record_versions('gmx', 'martinize2', version=False)


def _protocol_readiness(metadata):
    return readiness(protein=metadata.get('protein'), template=metadata.get('template'),
                     settings=metadata.get('settings'), runs_root=metadata.get('runs_root'),
                     project_root=metadata.get('project_root'))


def _protocol_prepare(run_dir, metadata):
    """The run's own inputs, in the spellings the builders take: a saved mapping arrives as the job's candidate."""
    values = {'protein': metadata.get('protein'), 'template': metadata.get('template'),
              'settings': metadata.get('settings'), 'project_root': metadata.get('project_root'),
              'mapping': metadata.get('mapping_candidate') or metadata.get('mapping')}
    prepare(run_dir, **{key: value for key, value in values.items() if value})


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

PROTOCOL = protocol.Protocol(
    name='pdc',
    stage_contract=stage_contract,
    stages=stages,
    settings_specs=lambda: devices.published_settings(SETTING_SPECS),
    choice_specs=lambda: devices.published_choices(CHOICE_SPECS),
    stage_defaults=stage_defaults,
    normalize_settings=normalize_settings,
    readiness=_protocol_readiness,
    prepare=_protocol_prepare,
    label=generated_label,
)
