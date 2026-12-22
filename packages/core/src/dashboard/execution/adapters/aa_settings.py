"""Execution-settings vocabulary for the AA adapter.

Relocated from `aa.py` so the settings can be imported without the AA adapter;
`aa` imports and re-exports these names for existing callers.
"""
from .. import forcefields, nonbonded
from ..settings import normalize
from . import aa_box

# The ruleset, not the force field: which force field a run used is recorded beside it, because two runs at one
# ruleset with different force fields are exactly the comparison this version keeps straight.
VERSION='aa-single-solute-v2'
# One vocabulary of execution profiles, owned here because it decides AA durations.
# 'draft-smoke-reference' is the exception: it keeps a full-length AA reference and
# shortens only the CG half, for a run whose reference is meant to be reused.
PROFILES=('standard','draft-smoke','draft-smoke-reference','aa-200ns')
DRAFT_DURATIONS={'draft-smoke':{'aa_nvt_ps':5.0,'aa_npt_ps':5.0,'aa_production_ps':50.0}}
# A full-length reference for ensemble work. The paper sampled at least 200 ns of atomistic data for the
# geometry and volume comparisons behind its ring scaling, so an AA run that is to feed ring-target
# averaging has to reach that scale. This is a sampling scale, not a validation claim.
LONG_DURATIONS={'aa-200ns':{'aa_nvt_ps':100.0,'aa_npt_ps':1000.0,'aa_production_ps':200000.0}}


def validate_profile(profile):
    if profile not in PROFILES:raise ValueError('Unsupported execution profile')
    return profile
#: The execution settings that only mean something when the MDPs compute PME. A CG-family run's legs are
#: reaction-field (`coulombtype = reaction-field`), so these are not settings of such a run: the CG adapters retire
#: them, the builder never emits them for a non-PME stage, and the New run form hides them.
PME_SETTINGS = ('mdrun_pme', 'mdrun_pmefft', 'mdrun_tunepme')


DEFAULTS=dict(aa_nvt_ps=100,aa_npt_ps=1000,aa_production_ps=10000,
              # Each dynamics stage has its own timestep, neighbour-list rebuild cadence and Verlet buffer tolerance.
              # The defaults are the protocol's reviewed numbers, so an untouched run renders byte-identical MDPs;
              # a run that names one replaces only that stage's number.
              aa_nvt_dt_fs=2,aa_npt_dt_fs=2,aa_production_dt_fs=2,
              aa_nvt_nstlist=20,aa_npt_nstlist=20,aa_production_nstlist=20,
              aa_nvt_verlet_buffer_tolerance=-1,aa_npt_verlet_buffer_tolerance=-1,
              aa_production_verlet_buffer_tolerance=-1,
              temperature_k=forcefields.entry().temperature_k,
              pressure_bar=1,output_interval_ps=10,box_nm=aa_box.DEFAULT_EDGE_NM,salt_molar=0.0,aa_seed=20260917,
              mdrun_ntomp=8,mdrun_ranks=1,mdrun_nb='auto',mdrun_pme='auto',mdrun_gpu=0,
              # The execution additions: 'auto' emits no flag for each, so every run prepared before these settings
              # existed keeps its exact command. `tunepme` is GROMACS' own default on; 'auto' leaves it there.
              mdrun_pmefft='auto',mdrun_update='auto',mdrun_tunepme='auto',
              # A checkpoint every ten minutes of wall time: the user's cadence for this project, recorded by every
              # run so a failed leg loses at most that much sampling to Restart.
              mdrun_cpt=10,
              # How often mdrun writes its "remaining wall clock time" progress line to the log, in steps. GROMACS'
              # own default is 100, the number every earlier run logged without saying so; this makes it the run's
              # recorded choice. The dashboard's ETA is read from that line.
              mdrun_stepout=100,
              # The reviewed aa-em-v1 minimization numbers: a run that names none renders the reviewed file byte
              # for byte, and one that names a value replaces only that option.
              aa_minimization_steps=20000,aa_minimization_emtol=1000,aa_minimization_emstep=0.01,
              box_shape=aa_box.DEFAULT_SHAPE,
              force_field=forcefields.DEFAULT,
              # The force-field entry's own value: the paper's `all-bonds`, not the manual's `h-bonds`.
              constraints=forcefields.entry().constraints,
              vsite='none')
# Choices are a separate shape rather than a third element of the numeric tuple, which unpacks as (label, lo,
# hi). 'auto' means the execution profile decides, which is what every run did before these settings existed.
# The force field is a choice as well, and its options are the registry's entries: a name the registry does not
# offer cannot reach a run.
CHOICE_SPECS={'mdrun_nb':('Nonbonded scheme',('auto','cpu','gpu')),
              'mdrun_pme':('PME scheme',('auto','cpu','gpu')),
              # The PME FFT scheme and the update/constraints scheme: 'auto' keeps the profile's bracket, and a named
              # one replaces that bracket's flag. `tunepme` is a three-way choice rather than a boolean so the form
              # can post a string and 'auto' can mean GROMACS' own default, which is on.
              'mdrun_pmefft':('PME FFT scheme',('auto','cpu','gpu')),
              'mdrun_update':('Update and constraints',('auto','cpu','gpu')),
              'mdrun_tunepme':('PME load tuning',('auto','on','off')),
              # Every shape is sized by the same minimum image distance d, so the choice is only how much solvent the
              # cell encloses: the cube d^3 is the protocol's own, and the manual's dodecahedra (0.707 d^3) and
              # truncated octahedron (0.770 d^3) hold the same cut-off in less water (aa_box.SHAPES).
              'box_shape':('Box shape',aa_box.SHAPES),
              'force_field':('Force field',forcefields.names()),
              # Which bonds GROMACS converts to constraints. The force fields here pin `all-bonds`, but the
              # manual's `h-bonds` is a legitimate deviation to be able to run, so a run may name either -- or
              # none for a diagnostic. This selects bond conversion only: a topology's own `[ constraints ]`
              # block is enforced by LINCS whatever this says.
              'constraints':('Constraints',('none','h-bonds','all-bonds')),
              'vsite':('Virtual sites',('none','hydrogens','aromatics')),
              # How a run behaves when its device already holds a run. Absent keeps the historical refusal
              # (`admit_device`); the queue and share choices are the coordinator's admission policy, not MD.
              'gpu_sharing':('GPU sharing',('queue','share'))}
# One shape across every run type: (label, lo, hi). The label is what a caller renders.
SETTING_SPECS={'aa_nvt_ps':('AA NVT duration',1,1000000),'aa_npt_ps':('AA NPT duration',1,1000000),
               'aa_production_ps':('AA production duration',1,1000000),
               # The minimization stage's three numbers, whose defaults are the reviewed aa-em-v1 profile's. A
               # minimisation has no duration to convert, so the step cap is stated directly rather than derived.
               'aa_minimization_steps':('Maximum steps',1,1000000),
               'aa_minimization_emtol':('Force tolerance (kJ/mol/nm)',.001,100000),
               'aa_minimization_emstep':('Initial step (nm)',.0001,1),
               # The three dynamics stages' own timesteps. A femtosecond is the unit the form states and the MDP
               # writes ps, so `mdp_values` divides by 1000. 2 fs is the protocol's step (standing decision); the
               # floor stays at 0.5 fs, and there is no ceiling: a topology with repartitioned hydrogen masses is
               # exactly what lets a run raise it, and GROMACS' own stability is the real limit.
               'aa_nvt_dt_fs':('NVT timestep (fs)',.5,None),'aa_npt_dt_fs':('NPT timestep (fs)',.5,None),
               'aa_production_dt_fs':('Production timestep (fs)',.5,None),
               # With the Verlet scheme `nstlist` is a performance knob and a floor: mdrun may raise it.
               'aa_nvt_nstlist':('NVT neighbour list rebuild (steps)',1,10000),
               'aa_npt_nstlist':('NPT neighbour list rebuild (steps)',1,10000),
               'aa_production_nstlist':('Production neighbour list rebuild (steps)',1,10000),
               # -1 disables the automatic buffer and keeps the profile's pinned rlist; a positive value lets
               # GROMACS size rlist. Exactly 0 is inside the bounds and is refused by `normalize_settings`.
               'aa_nvt_verlet_buffer_tolerance':('NVT Verlet buffer tolerance',-1,.1),
               'aa_npt_verlet_buffer_tolerance':('NPT Verlet buffer tolerance',-1,.1),
               'aa_production_verlet_buffer_tolerance':('Production Verlet buffer tolerance',-1,.1),
               'mdrun_ntomp':('mdrun OpenMP threads per rank',1,72),
               'mdrun_ranks':('mdrun MPI ranks',1,72),
               # An index, not a list: one device per run, chosen from the ones the host reports. The upper bound
               # is a form bound rather than a statement about any machine -- the check that matters is against
               # the devices that exist, at prepare.
               'mdrun_gpu':('mdrun GPU device',0,64),
               # Minutes between checkpoint saves, a count rather than a duration; there is deliberately no default,
               # so a run that names none leaves GROMACS' own cadence in force and writes no flag.
               'mdrun_cpt':('Checkpoint interval (minutes)',1,100000),
               # Steps between mdrun's progress lines. GROMACS' own default is 100; the form prefills the project's.
               'mdrun_stepout':('Output log interval (steps)',1,1000000),
               'temperature_k':('Temperature',200,500),'pressure_bar':('Pressure',.1,100),
               'output_interval_ps':('Trajectory output interval',.002,100000),
               'box_nm':('Box edge',1.0,20),'salt_molar':('Salt concentration (M)',0.0,5.0),
               'aa_seed':('AA random seed',1,2147483646)}

#: The thermostat and barostat choices each dynamics stage may override. The reviewed profile's own values are the
#: defaults below, so an untouched run renders the reviewed file; only the option a run names changes. NVT has no
#: barostat (its `pcoupl = no` is the nature of the stage), so it carries the two thermostat settings only.
AA_THERMOSTATS = ('V-rescale', 'Nose-Hoover', 'Berendsen', 'no')
AA_BAROSTATS = ('C-rescale', 'Parrinello-Rahman', 'Berendsen', 'no')
#: The forms this protocol's box can take. Surface tension is for a slab, not a solvated molecule, so it is
#: not offered; a non-isotropic kind takes per-direction values, and the form's single number is repeated for
#: each direction (equal values, so the coupling is still isotropic in effect but its spelling is the one chosen).
AA_PRESSURE_TYPES = ('isotropic', 'semiisotropic', 'anisotropic')
_AA_COUPLING_DEFAULTS = {
    'nvt': {'tcoupl': 'V-rescale', 'tau_t': 1},
    'npt': {'tcoupl': 'V-rescale', 'tau_t': 1, 'pcoupl': 'C-rescale', 'pcoupltype': 'isotropic',
            'tau_p': 5, 'compressibility': 4.5e-5},
    'production': {'tcoupl': 'V-rescale', 'tau_t': 1, 'pcoupl': 'Parrinello-Rahman', 'pcoupltype': 'isotropic',
                   'tau_p': 5, 'compressibility': 4.5e-5},
}
for _stage, _coupling in _AA_COUPLING_DEFAULTS.items():
    for _suffix, _value in _coupling.items():
        _key = f'aa_{_stage}_{_suffix}'
        DEFAULTS[_key] = _value
        if _suffix == 'tcoupl':
            CHOICE_SPECS[_key] = (f'{_stage.upper()} thermostat', AA_THERMOSTATS)
        elif _suffix == 'pcoupl':
            CHOICE_SPECS[_key] = (f'{_stage.upper()} barostat', AA_BAROSTATS)
        elif _suffix == 'pcoupltype':
            CHOICE_SPECS[_key] = (f'{_stage.upper()} pressure coupling type', AA_PRESSURE_TYPES)
        elif _suffix == 'tau_t':
            SETTING_SPECS[_key] = (f'{_stage.upper()} temperature coupling time (ps)', .01, 100)
        elif _suffix == 'tau_p':
            SETTING_SPECS[_key] = (f'{_stage.upper()} pressure coupling time (ps)', .01, 100)
        else:
            SETTING_SPECS[_key] = (f'{_stage.upper()} compressibility (bar^-1)', 0, 1)
#: Hydrogen mass repartitioning is one factor for the whole run -- masses belong to the topology, not to a stage --
#: and it has no default key: absent means off, so an untouched run writes no `mass-repartition-factor` line and a
#: clone or retry re-feeds no null into the normalizer. GROMACS itself refuses a factor its topology cannot take
#: (the bonded heavy atom would fall below the repartitioned hydrogen mass).
SETTING_SPECS['mass_repartition_factor'] = ('Hydrogen mass repartition factor', 1, 10)
# The AA production leg's output cadence: the numbers the CG production group already offers, on the atomistic
# trajectory. They have no prefill on purpose -- a blank box keeps the derived rule in `mdp_values` (the trajectory
# stride from `output_interval_ps`, energy/log capped at 500 steps), so an untouched run renders the reviewed file
# byte for byte. An explicit trajectory step count overrides the ps-derived stride for production only.
for _key, _label in (('nstlog', 'AA production log interval (steps)'),
                     ('nstenergy', 'AA production energy interval (steps)'),
                     ('nstxtcout', 'AA production trajectory interval (steps)'),
                     ('xtc_precision', 'AA production trajectory precision'),
                     ('nstcomm', 'AA production centre-of-mass removal (steps)')):
    SETTING_SPECS[f'aa_production_{_key}'] = (_label, 1, 1000000)
# The shared Nonbonded and constraints section: one vocabulary for AA and CG (`execution/nonbonded.py`), and the
# force-field block's own cut-offs and van der Waals treatment as this run's defaults.
SETTING_SPECS.update(nonbonded.numeric_specs(nonbonded.AA_FIELDS))
CHOICE_SPECS.update(nonbonded.choice_specs(nonbonded.AA_FIELDS))


def stage_defaults(profile='standard'):
    """The settings an AA run starts from, at one execution profile.

    A draft profile shortens the work: it is a diagnostic execution check, short enough
    to run interactively, and it says nothing about the physics. The CG composition
    derives its AA durations from these, so a profile that is not applied here reaches
    an AA-to-CG run as a full-length AA reference (see cg.mirror_aa_settings).
    """
    validate_profile(profile)
    values = dict(DEFAULTS)
    values.update(DRAFT_DURATIONS.get(profile, {}))
    values.update(LONG_DURATIONS.get(profile, {}))
    default = forcefields.entry(values['force_field'])
    # The shared Nonbonded and constraints section starts on the force-field block's own values: its cut-offs, its
    # van der Waals treatment and its switch distance. The options the block does not state (the coupling intervals
    # and the LINCS numbers) stay blank, which is GROMACS' own default at render time.
    values.update(nonbonded.defaults(default.mdp, nonbonded.AA_MDP, nonbonded.AA_FIELDS))
    return {'values': values, 'sources': {'AA': f'{VERSION} · {default.name} / {default.water_molecule}'},
            'profile': VERSION}


def _shared_cutoffs(settings):
    """The cut-offs this AA run will actually run with: the force-field block's, unless the run named its own."""
    reviewed = nonbonded.defaults(forcefields.entry(settings['force_field']).mdp,
                                  nonbonded.AA_MDP, nonbonded.AA_FIELDS)
    return {key: settings.get(key) if settings.get(key) is not None else reviewed[key]
            for key in ('rlist', 'rcoulomb', 'rvdw')}


def normalize_settings(settings=None, profile='standard'):
    supplied=settings or {}
    # The shared values are not defaults of the normalizer: `cg.normalize_settings` runs both halves and then
    # `cg_settings | aa_settings`, so an AA default here would overwrite the CG half's reviewed cut-offs in a
    # revision run. A value the caller names is still read and checked; an unnamed one is left out of the result
    # and the force-field block supplies it at render time.
    defaults = {key: value for key, value in stage_defaults(profile)['values'].items()
                if key not in nonbonded.AA_FIELDS}
    result=normalize(
        settings, defaults, specs=SETTING_SPECS, choices=CHOICE_SPECS,
        object_message='AA settings must be an object', unknown_prefix='Unknown AA setting: ',
        bool_message='AA settings must be numeric',
        integrals={'mdrun_gpu':'mdrun_gpu must be an integer', 'mdrun_cpt':'mdrun_cpt must be an integer',
                   'mdrun_stepout':'mdrun_stepout must be an integer',
                   'aa_seed':'AA seed must be an integer',
                   'aa_nvt_nstlist':'aa_nvt_nstlist must be an integer',
                   'aa_npt_nstlist':'aa_npt_nstlist must be an integer',
                   'aa_production_nstlist':'aa_production_nstlist must be an integer',
                   'aa_minimization_steps':'aa_minimization_steps must be an integer',
                   'aa_production_nstlog':'aa_production_nstlog must be an integer',
                   'aa_production_nstenergy':'aa_production_nstenergy must be an integer',
                   'aa_production_nstxtcout':'aa_production_nstxtcout must be an integer',
                   'aa_production_xtc_precision':'aa_production_xtc_precision must be an integer',
                   'aa_production_nstcomm':'aa_production_nstcomm must be an integer',
                   **nonbonded.INTEGRALS})
    if result['output_interval_ps']>result['aa_production_ps']:raise ValueError('Output interval exceeds AA production duration')
    if result.get('vsite', 'none') != 'none' and result.get('mdrun_update') == 'gpu':
        raise ValueError('mdrun_update gpu cannot be used with a pdb2gmx virtual-site topology: GROMACS '
                         'refuses update groups for its virtual-site types. Choose auto or cpu for Update '
                         'and constraints, or set Virtual sites to none.')
    # GROMACS refuses a Verlet buffer tolerance of exactly 0 outright ("Can not have Verlet buffer tolerance of
    # exactly 0"), but 0 sits inside the published bounds, so it is refused here by name rather than at grompp.
    for stage in ('nvt','npt','production'):
        key=f'aa_{stage}_verlet_buffer_tolerance'
        if result[key]==0:
            raise ValueError(f'{key} must not be 0: GROMACS answers "Can not have Verlet buffer tolerance of exactly '
                             '0"; use -1 for the pinned rlist or a positive tolerance to let GROMACS size it')
    # The shared Nonbonded and constraints section: the combinations GROMACS refuses are refused here, with the
    # setting to change named, and every cut-off has to fit inside half the box this run builds.
    reviewed = nonbonded.defaults(forcefields.entry(result['force_field']).mdp,
                                  nonbonded.AA_MDP, nonbonded.AA_FIELDS)
    coulombtype = result.get('coulombtype') or reviewed.get('coulombtype') or 'pme'
    nonbonded.check(result, reviewed, coulombtype=coulombtype)
    # A non-PME run has no PME or FFT scheme to place on a device. Retire the flags the way the CG adapters do, so an
    # old preset, clone or retried job naming one cannot reach mdrun as a flag GROMACS refuses.
    if str(coulombtype).lower() != 'pme':
        for key in PME_SETTINGS:
            result.pop(key, None)
    aa_box.check_cutoffs(result['box_nm'], max(_shared_cutoffs(result).values()))
    # The temperature a run starts from belongs to the force field: each parameterisation assumes one, and the
    # reference protocol this project reproduces runs each force field at its own. A caller who names a
    # temperature still wins, because they may be testing the assumption.
    if 'temperature_k' not in supplied:
        result['temperature_k']=forcefields.entry(result['force_field']).temperature_k
    # The constraint set is the force-field entry's protocol choice, so a run that names none follows the entry it
    # resolves rather than the one that was the default when the form was built. A caller who names one wins.
    if 'constraints' not in supplied:
        result['constraints']=forcefields.entry(result['force_field']).constraints
    return result


#: The reviewed profile each of the first six stages writes, in `STAGES` order: solvation prepares a tpr for genion
#: with the ions file, the ions stage writes it again after neutralising, and the four dynamics stages follow.
MDP_PROFILES = ('aa-ions-v1', 'aa-ions-v1', 'aa-em-v1', 'aa-nvt-v1', 'aa-npt-v1', 'aa-production-v1')
_DURATION_SETTING = {'aa-nvt-v1': 'aa_nvt_ps', 'aa-npt-v1': 'aa_npt_ps', 'aa-production-v1': 'aa_production_ps'}
#: The stage name in each dynamics profile's own setting keys, so `mdp_values` reads that stage's dt, nstlist
#: and buffer tolerance rather than borrowing one leg's numbers for another.
_STAGE_SETTING = {'aa-nvt-v1': 'nvt', 'aa-npt-v1': 'npt', 'aa-production-v1': 'production'}


def mdp_values(settings, profile):
    """The numbers one profile leaves to the run, computed exactly as `mdp()` computes them.

    dt is the stage's own and is stored in femtoseconds, so the step count and the output stride convert it to ps
    first: the duration does not change when the timestep does, only how many steps reach it.
    """
    values = {'force_field': settings['force_field'], 'constraints': settings['constraints']}
    if profile == 'aa-ions-v1':
        return values
    if profile == 'aa-em-v1':
        # The three numbers the New run form's Energy minimization editor owns. Their defaults are the reviewed
        # profile's, so an untouched run writes 20000 / 1000 / 0.01 exactly as the reviewed file states them.
        values.update({'nsteps': settings['aa_minimization_steps'],
                       'emtol': settings['aa_minimization_emtol'],
                       'emstep': settings['aa_minimization_emstep']})
        return values
    stage = _STAGE_SETTING[profile]
    dt_ps = settings[f'aa_{stage}_dt_fs'] / 1000
    interval = max(1, round(settings['output_interval_ps'] / dt_ps))
    values.update({'dt': dt_ps, 'nstlist': settings[f'aa_{stage}_nstlist'],
                   'verlet-buffer-tolerance': settings[f'aa_{stage}_verlet_buffer_tolerance'],
                   'tcoupl': settings[f'aa_{stage}_tcoupl'], 'tau-t': settings[f'aa_{stage}_tau_t'],
                   'nsteps': round(settings[_DURATION_SETTING[profile]] / dt_ps),
                   'ref-t': settings['temperature_k'], 'gen-temp': settings['temperature_k'],
                   'gen-seed': settings['aa_seed'], 'ld-seed': settings['aa_seed'],
                   'nstxout-compressed': interval, 'nstenergy': min(interval, 500), 'nstlog': min(interval, 500)})
    if profile == 'aa-production-v1':
        # The production leg's own output cadence. A blank box keeps the derived number above; naming one replaces
        # only that option, and an explicit trajectory step count wins over the ps-derived stride for this stage.
        for setting, mdp in (('aa_production_nstlog', 'nstlog'),
                             ('aa_production_nstenergy', 'nstenergy'),
                             ('aa_production_nstxtcout', 'nstxout-compressed'),
                             ('aa_production_xtc_precision', 'xtc-precision'),
                             ('aa_production_nstcomm', 'nstcomm')):
            value = settings.get(setting)
            if value is not None:
                values[mdp] = value
    if profile != 'aa-nvt-v1':
        # Isotropic takes one value each; semiisotropic two (x/y and z) and anisotropic six. The form states one
        # compressibility and one pressure, so a larger kind repeats them -- the run stays executable and the file
        # states exactly the directions the chosen kind requires.
        directions = {'isotropic': 1, 'semiisotropic': 2, 'anisotropic': 6}[settings[f'aa_{stage}_pcoupltype']]
        compressibility = settings[f'aa_{stage}_compressibility']
        pressure = settings['pressure_bar']
        values.update({'ref-p': (pressure,) * directions if directions > 1 else pressure,
                       'pcoupl': settings[f'aa_{stage}_pcoupl'],
                       'pcoupltype': settings[f'aa_{stage}_pcoupltype'], 'tau-p': settings[f'aa_{stage}_tau_p'],
                       'compressibility': (compressibility,) * directions if directions > 1 else compressibility})
    # The shared Nonbonded and constraints section, on every dynamics leg. Only a value that differs from the
    # force-field block's own is written, so an untouched run renders the reviewed block byte for byte; an option
    # the block does not state (a coupling interval, a LINCS number) is written whenever the run names one.
    values.update(nonbonded.overrides(settings, forcefields.entry(settings['force_field']).mdp,
                                      nonbonded.AA_MDP, nonbonded.AA_FIELDS))
    # One factor for the whole run, so every dynamics leg states the same masses; absent writes no line at all.
    if settings.get('mass_repartition_factor') is not None:
        values['mass-repartition-factor'] = settings['mass_repartition_factor']
    return values
