"""Execution-settings vocabulary for the CG adapter.

Relocated from `cg.py` so the CG settings can be imported without the CG adapter;
`cg` imports and re-exports these names for existing callers. The AA half comes
from `aa_settings`, not the AA adapter, to keep the two settings modules acyclic.
"""
from .. import nonbonded
from ..environment import AA_TEMPLATE, TUTORIAL_TEMPLATE
from ..mdp import PROFILES
from ..settings import normalize
from . import aa_settings

SETTING_SPECS = {
    'cg_seed': ('CG random seed', 1, 2147483646),
    'aa_equil_ps': ('AA equilibration duration', 1, 1000000),
    'aa_production_ps': ('AA production duration', 1, 1000000),
    'cg_equil_ps': ('CG equilibration duration', 1, 1000000),
    'cg_production_ps': ('CG production duration', 1, 1000000),
    'temperature_k': ('Temperature', 200, 500),
    'sasa_probe_nm': ('SASA probe radius', 0.05, 0.5),
    'output_interval_ps': ('Trajectory output interval', 0.001, 100000),
    # The three CG stages' own numbers. Their defaults are the reviewed profiles' (`_reviewed_stage_defaults`), so an
    # untouched run renders each reviewed MDP byte for byte; a run that names one replaces only that option. A
    # femtosecond is the unit the form states and the MDP writes ps, so `mdp_values` divides by 1000.
    'cg_minimization_steps': ('CG minimisation step cap', 1, 1000000),
    'cg_minimization_nstlist': ('CG minimisation neighbour list rebuild (steps)', 1, 10000),
    'cg_minimization_verlet_buffer_tolerance': ('CG minimisation Verlet buffer tolerance', 0.001, 0.1),
    'cg_equil_dt_fs': ('CG equilibration timestep (fs)', 0.5, 20),
    'cg_equil_nstlist': ('CG equilibration neighbour list rebuild (steps)', 1, 10000),
    'cg_equil_verlet_buffer_tolerance': ('CG equilibration Verlet buffer tolerance', 0.001, 0.1),
    'cg_equil_tau_t': ('CG equilibration thermostat coupling (ps)', 0.01, 100.0),
    'cg_equil_tau_p': ('CG equilibration barostat coupling (ps)', 0.1, 100.0),
    'cg_equil_compressibility': ('CG equilibration compressibility (bar^-1)', 0.0, 1.0),
    # The barostat's target pressure. `pcoupl` and `pcoupltype` are choices, below; the reviewed profile's own
    # numbers start them, so an untouched run renders the reviewed file.
    'cg_equil_ref_p': ('CG equilibration target pressure (bar)', 0.1, 100.0),
    # Production's ceiling is wider than the equilibration leg's by decision, not by oversight: the step is the
    # run's own stability question and the form states the interval it permits (0.5-50 fs).
    'cg_production_dt_fs': ('CG production timestep (fs)', 0.5, 50),
    # The CG production leg's MDP options the New run form may override. Their defaults are the reviewed profile's
    # own numbers (`_production_defaults`), so an untouched run writes the reviewed file; a value the run names
    # replaces only that option and the manifest records it. `rlist` and `nstxtcout` have no default on purpose:
    # GROMACS sizes the neighbour list from the Verlet tolerance, and the trajectory stride is `output_interval_ps`
    # unless the run pins a step count.
    'nstlog': ('CG production log interval (steps)', 1, 1000000),
    'nstenergy': ('CG production energy interval (steps)', 1, 1000000),
    'nstxtcout': ('CG production trajectory interval (steps)', 1, 1000000),
    'xtc_precision': ('CG trajectory precision', 1, 1000000),
    'nstcomm': ('CG centre-of-mass removal (steps)', 1, 1000000),
    'nstlist': ('CG neighbour list rebuild (steps)', 1, 10000),
    # GROMACS refuses a tolerance of exactly 0 ("Can not have Verlet buffer tolerance of exactly 0"), and this file
    # has no pinned `rlist` for -1 to fall back on, so the domain is positive only. The unit is the manual's: the
    # maximum pair-interaction error in kJ mol^-1 ps^-1 per atom pair.
    'verlet_buffer_tolerance': ('CG Verlet buffer tolerance (kJ mol^-1 ps^-1)', 0.001, 0.1),
    'tau_t': ('CG thermostat coupling (ps)', 0.01, 100.0),
    'tau_p': ('CG barostat coupling (ps)', 0.1, 100.0),
    'compressibility': ('CG compressibility (bar^-1)', 0.0, 1.0),
}

#: The CG equilibration leg's choice settings, with GROMACS' own spellings as values: the form offers them and
#: `normalize` refuses anything else by name. The reviewed profile's values are the defaults (`_reviewed_stage_defaults`),
#: so an untouched run writes `pcoupl = c-rescale` and `pcoupltype = isotropic`, as that profile states.
CHOICE_SPECS = {
    'cg_equil_pcoupl': ('CG equilibration barostat', ('no', 'berendsen', 'parrinello-rahman', 'c-rescale')),
    'cg_equil_pcoupltype': ('CG equilibration pressure coupling type',
                            ('isotropic', 'semiisotropic', 'anisotropic', 'surface-tension', 'volumetric')),
    # How a run behaves when its device already holds a run. Absent keeps the historical refusal
    # (`admit_device`); the queue and share choices are the coordinator's admission policy, not MD.
    'gpu_sharing': ('GPU sharing', ('queue', 'share')),
}
# The shared Nonbonded and constraints section (`execution/nonbonded.py`): one vocabulary for AA and CG. Its values
# apply to the equilibration and production legs, not to minimisation.
SETTING_SPECS.update(nonbonded.numeric_specs(nonbonded.CG_FIELDS))
CHOICE_SPECS.update(nonbonded.choice_specs(nonbonded.CG_FIELDS))

#: The MDP option each CG production override writes, keyed by the setting the form posts. The reviewed profile keeps
#: its own value for each; `mdp_values` adds one only when the run named it, which is what makes the default file
#: byte-identical to the reviewed one. The cut-offs and the van der Waals treatment are not here: they are the shared
#: Nonbonded and constraints section's, and reach both dynamics legs (`nonbonded.CG_MDP`).
PRODUCTION_OVERRIDES = {'nstlog': 'nstlog', 'nstenergy': 'nstenergy', 'xtc_precision': 'xtc-precision',
                        'nstcomm': 'nstcomm', 'nstlist': 'nstlist',
                        'verlet_buffer_tolerance': 'verlet-buffer-tolerance', 'tau_t': 'tau-t', 'tau_p': 'tau-p',
                        'compressibility': 'compressibility'}

#: The CG equilibration leg's barostat overrides, keyed by the setting the form posts. Like the production table, the
#: profile's own value is the default; `mdp_values` writes this leg's values on every run, so the default file is
#: byte-identical to the reviewed one.
EQUILIBRATION_OVERRIDES = {'cg_equil_pcoupl': 'pcoupl', 'cg_equil_pcoupltype': 'pcoupltype',
                           'cg_equil_ref_p': 'ref-p'}

# What counts as a step count rather than a size: a fractional one is refused by name.
_INTEGRALS = {**nonbonded.INTEGRALS,
              'cg_seed': 'CG random seed must be an integer', 'nstlog': 'nstlog must be an integer',
              'nstenergy': 'nstenergy must be an integer', 'nstxtcout': 'nstxtcout must be an integer',
              'nstcomm': 'nstcomm must be an integer', 'nstlist': 'nstlist must be an integer',
              'cg_minimization_steps': 'CG minimisation step cap must be an integer',
              'cg_minimization_nstlist': 'CG minimisation nstlist must be an integer',
              'cg_equil_nstlist': 'CG equilibration nstlist must be an integer'}


def _shared_defaults():
    """The shared Nonbonded and constraints section's reviewed values, in the form's spelling.

    Read from the production profile, whose cut-offs, dielectric and LINCS values are the equilibration leg's too;
    an option the profile does not state (a coupling interval, a pinned `rlist`) is omitted and starts blank.
    """
    return nonbonded.defaults(PROFILES['cg-production-v1'].settings, nonbonded.CG_MDP, nonbonded.CG_FIELDS)


def _production_defaults():
    """The CG production profile's own numbers for the options a run may override.

    Read from the reviewed profile rather than restated, so the form starts on the physics the profile states and a
    review that moves a value moves the form with it. `None` entries (the run's own numbers) and options the profile
    does not state are omitted: those fields start empty.
    """
    settings = PROFILES['cg-production-v1'].settings
    return {setting: settings[mdp] for setting, mdp in PRODUCTION_OVERRIDES.items()
            if isinstance(settings.get(mdp), (int, float)) and not isinstance(settings.get(mdp), bool)}


#: Where each per-stage CG field starts: the reviewed profile that owns the option, the option's MDP name, and the
#: factor between the unit the form states and the one the MDP writes (a timestep is asked in fs and written in ps).
#: Reading the numbers from `PROFILES` keeps the form and the profile from drifting apart.
_STAGE_SETTING_SOURCES = {
    'cg_minimization_steps': ('cg-minimization-v1', 'nsteps', 1),
    'cg_minimization_nstlist': ('cg-minimization-v1', 'nstlist', 1),
    'cg_minimization_verlet_buffer_tolerance': ('cg-minimization-v1', 'verlet-buffer-tolerance', 1),
    'cg_equil_dt_fs': ('cg-equilibration-v1', 'dt', 1000),
    'cg_equil_nstlist': ('cg-equilibration-v1', 'nstlist', 1),
    'cg_equil_verlet_buffer_tolerance': ('cg-equilibration-v1', 'verlet-buffer-tolerance', 1),
    'cg_equil_tau_t': ('cg-equilibration-v1', 'tau-t', 1),
    'cg_equil_tau_p': ('cg-equilibration-v1', 'tau-p', 1),
    'cg_equil_compressibility': ('cg-equilibration-v1', 'compressibility', 1),
    'cg_equil_ref_p': ('cg-equilibration-v1', 'ref-p', 1),
    'cg_production_dt_fs': ('cg-production-v1', 'dt', 1000),
}

#: The CG equilibration leg's choice settings and where each starts: the reviewed profile that owns the option and its
#: MDP name. A choice is stated verbatim, so there is no unit factor to convert.
_STAGE_CHOICE_SOURCES = {
    'cg_equil_pcoupl': ('cg-equilibration-v1', 'pcoupl'),
    'cg_equil_pcoupltype': ('cg-equilibration-v1', 'pcoupltype'),
}


def _reviewed_stage_defaults():
    """The CG stages' reviewed numbers and choices, in the units the form states."""
    values = {setting: PROFILES[profile].settings[mdp] * factor
              for setting, (profile, mdp, factor) in _STAGE_SETTING_SOURCES.items()}
    values.update({setting: PROFILES[profile].settings[mdp]
                   for setting, (profile, mdp) in _STAGE_CHOICE_SOURCES.items()})
    return values


#: Settings from the AA half that describe *this run's* execution rather than the AA reference it consumes: the device,
#: the CPU budget, the checkpoint cadence and mdrun's log interval. A reference is prepared under its own settings; these
#: are the run's own, on both halves.
RUN_EXECUTION_SETTINGS = ('mdrun_gpu', 'mdrun_ntomp', 'mdrun_ranks', 'mdrun_cpt', 'mdrun_stepout')


def _mdp_value(path, key):
    for line in path.read_text().splitlines():
        raw = line.split(';', 1)[0].strip()
        if '=' in raw and raw.split('=', 1)[0].strip().lower().replace('-', '_') == key.lower().replace('-', '_'):
            return float(raw.split('=', 1)[1].strip())
    raise ValueError(f'{path}: missing {key}')


def stage_defaults(profile='standard'):
    aa_eqf, aa_mdf = AA_TEMPLATE / 'mdps/eq.mdp', AA_TEMPLATE / 'mdps/md.mdp'
    cg_eqf, cg_mdf = TUTORIAL_TEMPLATE / '4_CG_sim/inputs/eq.mdp', TUTORIAL_TEMPLATE / '4_CG_sim/inputs/md.mdp'
    values = {'aa_equil_ps': _mdp_value(aa_eqf, 'nsteps') * _mdp_value(aa_eqf, 'dt'),
              'aa_production_ps': _mdp_value(aa_mdf, 'nsteps') * _mdp_value(aa_mdf, 'dt'),
              'cg_equil_ps': _mdp_value(cg_eqf, 'nsteps') * _mdp_value(cg_eqf, 'dt'),
              'cg_production_ps': _mdp_value(cg_mdf, 'nsteps') * _mdp_value(cg_mdf, 'dt'),
              'temperature_k': _mdp_value(aa_eqf, 'ref_t'), 'sasa_probe_nm': 0.191, 'output_interval_ps': 10.0, 'cg_seed': 20260911}
    values.update(_production_defaults())
    values.update(_reviewed_stage_defaults())
    values.update(_shared_defaults())
    if profile == 'draft-smoke': values.update(aa_equil_ps=10.0, aa_production_ps=50.0, cg_equil_ps=10.0, cg_production_ps=50.0)
    if profile == 'draft-smoke-reference': values.update(cg_equil_ps=10.0, cg_production_ps=10000.0)
    return {'values': values, 'sources': {'AA': 'resources/templates/small_mols_fast_forward/1_AA_reference/mdps/{eq,md}.mdp', 'CG': 'resources/templates/small_mols_fast_forward/4_CG_sim/inputs/{eq,md}.mdp', 'SASA probe': 'Fast_Forward tutorial probe convention (0.191 nm)'}, 'profile': profile}


def _normalize_cg_settings(settings=None, profile='standard'):
    values = normalize(
        settings, stage_defaults(profile)['values'], specs=SETTING_SPECS, choices=CHOICE_SPECS,
        object_message='Run settings must be an object', unknown_prefix='Unknown run setting: ',
        label_messages=True, integrals=_INTEGRALS)
    nonbonded.check(values, _shared_defaults(), coulombtype=values.get('coulombtype'))
    if values['output_interval_ps'] > min(values['aa_production_ps'], values['cg_production_ps']):
        raise ValueError('Trajectory interval must not exceed either production duration')
    return values


def mirror_aa_settings(aa_settings):
    """The AA view a CG run needs, derived from the AA settings it was given."""
    return {'aa_equil_ps': aa_settings['aa_nvt_ps'] + aa_settings['aa_npt_ps'],
            'aa_production_ps': aa_settings['aa_production_ps'],
            'temperature_k': aa_settings['temperature_k'],
            'output_interval_ps': aa_settings['output_interval_ps']}




#: The reviewed profile each MDP this run writes uses, keyed by its path relative to `stages/` -- the path the stage
#: scripts already read.
MDP_PROFILES = {'3_initial_CG/initial.mdp': 'cg-initial-v1',
                '4_CG_sim/inputs/CG_min.mdp': 'cg-minimization-v1',
                '4_CG_sim/inputs/CG_equil.mdp': 'cg-equilibration-v1',
                '4_CG_sim/inputs/CG_prod.mdp': 'cg-production-v1'}


def mdp_values(settings, profile):
    """The numbers one CG MDP profile leaves to the run.

    The minimisation writes its step cap and neighbour list; the equilibration writes its own timestep, the step
    count and output stride that follow from it, its neighbour list, couplings and compressibility; production writes
    its timestep, the step count and stride that follow, and any option the run named from the form's Other run
    options. Every default comes from the reviewed profile (`stage_defaults`), so a run that names nothing renders the
    reviewed file byte for byte.
    """
    if profile == 'cg-minimization-v1':
        return {'nsteps': settings['cg_minimization_steps'],
                'nstlist': settings['cg_minimization_nstlist'],
                'verlet-buffer-tolerance': settings['cg_minimization_verlet_buffer_tolerance']}
    if profile == 'cg-equilibration-v1':
        dt = settings['cg_equil_dt_fs'] / 1000
        values = {'dt': dt, 'nsteps': round(settings['cg_equil_ps'] / dt),
                  'nstxtcout': max(1, round(settings['output_interval_ps'] / dt)),
                  'nstlist': settings['cg_equil_nstlist'],
                  'verlet-buffer-tolerance': settings['cg_equil_verlet_buffer_tolerance'],
                  'tau-t': settings['cg_equil_tau_t'], 'tau-p': settings['cg_equil_tau_p'],
                  'compressibility': settings['cg_equil_compressibility'],
                  'ref-t': settings['temperature_k'], 'gen-temp': settings['temperature_k'],
                  'gen-seed': settings['cg_seed'], 'ld-seed': settings['cg_seed']}
        for setting, mdp in EQUILIBRATION_OVERRIDES.items():
            if settings.get(setting) is not None:
                values[mdp] = settings[setting]
        values.update(nonbonded.overrides(settings, PROFILES[profile].settings,
                                          nonbonded.CG_MDP, nonbonded.CG_FIELDS))
        return values
    dt = settings['cg_production_dt_fs'] / 1000
    values = {'dt': dt, 'nsteps': round(settings['cg_production_ps'] / dt),
              'nstxtcout': max(1, round(settings['output_interval_ps'] / dt)),
              'ref-t': settings['temperature_k'], 'gen-temp': settings['temperature_k'],
              'gen-seed': settings['cg_seed'], 'ld-seed': settings['cg_seed']}
    for setting, mdp in PRODUCTION_OVERRIDES.items():
        if settings.get(setting) is not None:
            values[mdp] = settings[setting]
    values.update(nonbonded.overrides(settings, PROFILES[profile].settings,
                                      nonbonded.CG_MDP, nonbonded.CG_FIELDS))
    if settings.get('nstxtcout') is not None:
        values['nstxtcout'] = settings['nstxtcout']
    return values


def normalize_settings(settings=None, profile='standard'):
    """Normalize an AA-to-CG run's settings: both halves, composed in one place.

    This run type accepts the AA settings (its AA reference is prepared from them)
    and the CG settings, derives the one duration the CG half needs from the AA
    halves instead of asking for it, and rejects a key neither half owns. Where
    both tables bound the same key, the AA bound decides -- output_interval_ps is
    tighter there -- so a value cannot be acceptable to one half and invalid to
    the other.
    """
    if settings is not None and not isinstance(settings, dict):
        raise ValueError('Run settings must be an object')
    supplied = dict(settings or {})
    # A CG leg is reaction-field, so the PME settings are not settings of this run: retiring them here -- from the
    # payload and from the normalized result, because the AA half's own defaults would put them back -- is what
    # keeps a flag GROMACS refuses out of the command, and what lets a job that recorded `mdrun_pme: gpu` be
    # retried (run 6ed68979edf0) instead of failing again in mdrun.
    for key in aa_settings.PME_SETTINGS:
        supplied.pop(key, None)
    unknown = (set(supplied) - set(SETTING_SPECS) - set(CHOICE_SPECS)
               - set(aa_settings.SETTING_SPECS) - set(aa_settings.CHOICE_SPECS))
    if unknown:
        raise ValueError('Unknown run settings: ' + ', '.join(sorted(unknown)))
    # The shared Nonbonded and constraints keys are the CG half's here: a revision run consumes an AA source, it does
    # not run the AA stages, so the AA half must not validate or default them from its own force-field block (an AA
    # LJ switch start would otherwise refuse a legitimate CG cut-off pair).
    aa_supplied = {key: value for key, value in supplied.items()
                   if (key in aa_settings.SETTING_SPECS or key in aa_settings.CHOICE_SPECS)
                   and key not in nonbonded.CG_FIELDS}
    aa_values = aa_settings.normalize_settings(aa_supplied, profile)
    cg_settings = _normalize_cg_settings(
        {key: value for key, value in supplied.items() if key in SETTING_SPECS or key in CHOICE_SPECS}
        | mirror_aa_settings(aa_values), profile)
    values = cg_settings | aa_values
    for key in aa_settings.PME_SETTINGS:
        values.pop(key, None)
    return values


def run_settings(settings):
    """The settings an AA-to-CG run keeps for its own build: its CG dialect and its own execution keys.

    The CG dialect is its own vocabulary. A key from the AA half that this run type does not use is dropped rather
    than refused, because those settings describe the *reference* it consumes instead of the run it builds --
    `normalize_settings` would otherwise take them, since it accepts both dialects by design.

    `mdrun_gpu`, `mdrun_ntomp` and `mdrun_ranks` are the exceptions on purpose: they name how *this run's* mdrun
    executes -- the device and the CPU budget -- on the atomistic half and the coarse-grained half alike, so they are
    properties of the run rather than of the reference. Dropping them here left a run recording and executing the
    defaults while the panel showed the numbers that had been posted: an AA-to-CG form asking for 16 threads ran 8.
    The reference's own recorded budget stays provenance -- what it cost -- not an instruction to this run.
    """
    return {key: value for key, value in (settings or {}).items()
            if key in SETTING_SPECS or key in CHOICE_SPECS or key in RUN_EXECUTION_SETTINGS}
