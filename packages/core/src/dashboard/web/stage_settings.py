"""The stage settings a run recorded, and the AA progress bar's step segments.

One module owns both answers so the runs row and the Run view's Analysis tab cannot disagree about them:
the grouping of recorded values, the labels they are shown under, and the step arithmetic behind the bar.
Every answer is read-only. A key the run did not record is not shown, and no value is invented for it --
an older run simply has fewer values in its groups.

The shapes are the plan's (docs/plans/2026-11-16-stage-settings-and-progress.md, extended by
docs/plans/2026-11-17-stage-progress-all-run-types.md):

    groups   -> [{stage, label, fields: [{key, label, value, unit}]}]
    segments -> [{stage, label, kind, steps, fraction, skipped?}] or None
    payload  -> {groups, segments, total_steps}

Every run type with a segment table is divided into its *work* stages, in plan order: AA by step counts (its four
dynamics stages), CG, pdc and osmotic into equal-width stages because their stages have no comparable step count.
Setup, input and publication stages are not segments -- the run's timeline already shows them -- and a stage the
run type says will not run is flagged `skipped` so the bar can hatch it. A run type with no table keeps the single
fill.
"""
from __future__ import annotations

from .. import features
from ..execution import nonbonded, protocol
from ..execution.adapters import aa, cg

#: The reviewed aa-em-v1 step cap, for a run prepared before the minimization numbers were settings. The run's
#: recorded value wins; this only keeps an older run's bar whole instead of dropping its first segment.
MINIMIZATION_STEPS_FALLBACK = 20000

#: The AA stages the bar is divided into, in plan order: (plan stage name, short label, segment kind, setting
#: prefix). The stage name is what `views.progress` reports as `stage`, which is how the bar knows which segment
#: the run is in; the kind is the colour key the stylesheet draws.
AA_SEGMENTS = (
    ('AA minimization', 'Minimization', 'min', 'aa_minimization_'),
    ('AA NVT equilibration', 'NVT equilibration', 'nvt', 'aa_nvt_'),
    ('AA NPT equilibration', 'NPT equilibration', 'npt', 'aa_npt_'),
    ('AA NPT production', 'NPT production', 'production', 'aa_production_'),
)

#: The work stages a run type without step arithmetic is divided into, in plan order: (plan stage name, short label,
#: segment kind). The kinds are the colour keys `stage-settings.js` draws. Setup, input and publication stages are
#: deliberately absent: a CG run's `AA reference` is its pinned input, and pdc's preparation stages build one.
CG_SEGMENTS = (
    ('trajectory mapping', 'Mapping', 'mapping'),
    ('CG parameterization', 'Parameterization', 'fit'),
    ('CG simulation', 'Simulation', 'production'),
    ('CG assessment (ff_assess)', 'Assessment', 'assessment'),
    ('SASA analysis', 'SASA', 'analysis'),
)
PDC_SEGMENTS = (
    ('Energy minimisation', 'Minimisation', 'min'),
    ('NVT equilibration', 'NVT equilibration', 'nvt'),
    ('NPT equilibration', 'NPT equilibration', 'npt'),
    ('CG assessment MD', 'CG assessment MD', 'equilibration'),
    ('Micelle assessment', 'Micelle assessment', 'assessment'),
    ('CG extension MD', 'CG extension MD', 'production'),
    ('Final assessment', 'Final assessment', 'assessment'),
    ('Back-mapping (CG2AT2)', 'Back-mapping', 'backmap'),
)
OSMOTIC_SEGMENTS = (('Osmotic series', 'Osmotic series', 'production'),)

#: The recorded values of a pdc run, grouped by the part of the workflow that consumes them. The keys are the
#: adapter's canonical spelling (the run records `nvt_ps`, not the panel's `pdc_nvt_ps`), and every group is a full
#: column of the Runs panel's Stage settings grid; a recorded key no group names still lands in Run settings.
PDC_GROUPS = (
    ('System and inputs', 'System and inputs',
     ('template', 'protein', 'protein_chains', 'protein_vsite', 'force_field', 'prepare_protein', 'backmap',
      'protein_elastic_force_constant', 'protein_elastic_cutoff_nm', 'protein_elastic_residue_separation',
      'detergent_model', 'conformation_library', 'salt_molar', 'box_margin_nm', 'initial_z_nm',
      'initial_x_nm', 'initial_y_nm', 'project_root')),
    ('Placement and belt', 'Placement and belt',
     ('placement_mode', 'aggregation_number', 'seed', 'radius_nm', 'belt_gap_nm', 'min_body_gap_nm',
      'belt_axial_window_nm', 'belt_vertical_spread', 'belt_offset_nm', 'contact_nm')),
    ('Energy minimisation', 'Energy minimisation',
     ('minimisation_steps', 'pdc_minimisation_emtol', 'pdc_minimisation_emstep', 'pdc_posres_min')),
    ('NVT equilibration', 'NVT equilibration',
     ('nvt_ps', 'pdc_nvt_dt_fs', 'pdc_nvt_nstlist', 'pdc_nvt_ref_t', 'pdc_nvt_tau_t', 'pdc_posres_nvt')),
    ('NPT equilibration', 'NPT equilibration',
     ('npt_ps', 'pdc_npt_dt_fs', 'pdc_npt_nstlist', 'pdc_npt_ref_t', 'pdc_npt_tau_t', 'pdc_posres_npt',
      'pdc_npt_pcoupl', 'pdc_npt_pcoupltype', 'pdc_npt_ref_p', 'pdc_npt_tau_p', 'pdc_npt_compressibility')),
    ('CG production', 'CG production',
     ('assessment_ns', 'extension_ns', 'attempts_max', 'pdc_assessment_dt_fs', 'pdc_extension_dt_fs',
      'pdc_production_nstlist', 'pdc_production_ref_t', 'pdc_production_tau_t', 'pdc_production_tau_p',
      'pdc_production_ref_p', 'pdc_production_compressibility', 'nstlog', 'nstenergy', 'nstxtcout',
      'xtc_precision', 'nstcomm', 'verlet_buffer_tolerance', 'rlist', 'rcoulomb', 'rvdw')),
    ('Removal and assessment', 'Removal and assessment',
     ('remove_out_of_micelle', 'selection_threshold_fraction', 'tail_beads', 'tail_beads_source')),
    ('Execution', 'Execution',
     ('mdrun_gpu', 'mdrun_ntomp', 'mdrun_ranks', 'mdrun_cpt', 'mdrun_stepout', 'mdrun_nb', 'mdrun_update',
      'gpu_sharing')),
)

#: The shared Nonbonded and constraints section's keys, in the form's order. They are read back as one group because
#: the run applied one set to every dynamics leg: repeating them under each stage would invent a per-leg value.
SHARED_KEYS = tuple(dict.fromkeys(nonbonded.AA_FIELDS + nonbonded.CG_FIELDS))

#: Concise labels for the read-only Stage settings table only. The New run form keeps its adapter labels; the stage
#: heading already names the stage, so these drop the repeated prefix and keep only the distinguishing words and any
#: unit. Repeated names across run types are deliberately the same short spelling. Keys not listed here still fall
#: back to `_labels()` (the adapter table) and then to the key with underscores replaced by spaces.
CONCISE_LABELS = {
    # Execution
    'mdrun_ntomp': 'OpenMP threads/rank',
    'mdrun_ranks': 'MPI ranks',
    'mdrun_gpu': 'GPU',
    'mdrun_gpus': 'GPU pool',
    'mdrun_nb': 'Nonbonded scheme',
    'mdrun_pme': 'PME scheme',
    'mdrun_pmefft': 'PME FFT scheme',
    'mdrun_update': 'Update/constraints',
    'mdrun_tunepme': 'PME tuning',
    'mdrun_cpt': 'Checkpoint (min)',
    'mdrun_stepout': 'Progress output (steps)',
    'gpu_sharing': 'GPU sharing',
    # Temperature, pressure, box and shared physics
    'temperature_k': 'Temperature',
    'transfer_temperature_k': 'Temperature',
    'pressure_bar': 'Pressure',
    'box_nm': 'Box edge (nm)',
    'box_shape': 'Box shape',
    'salt_molar': 'Salt (M)',
    'force_field': 'Force field',
    'constraints': 'Constraints',
    'vsite': 'Virtual sites',
    'rlist': 'Neighbour cut-off (nm)',
    'rcoulomb': 'Coulomb cut-off (nm)',
    'rvdw': 'vdW cut-off (nm)',
    'rvdw_switch': 'LJ switch start (nm)',
    'vdwtype': 'vdW type',
    'vdw_modifier': 'vdW modifier',
    'coulombtype': 'Coulomb type',
    'coulomb_modifier': 'Coulomb modifier',
    'epsilon_r': 'Relative permittivity',
    'epsilon_rf': 'Reaction-field permittivity',
    'nsttcouple': 'Thermostat interval (steps)',
    'nstpcouple': 'Barostat interval (steps)',
    'lincs_order': 'LINCS order',
    'lincs_warnangle': 'LINCS warn angle (deg)',
    'lincs_iter': 'LINCS iterations',
    # AA stages
    'aa_minimization_steps': 'Max steps',
    'aa_minimization_emtol': 'Force tolerance (kJ/mol/nm)',
    'aa_minimization_emstep': 'Initial step (nm)',
    'aa_nvt_ps': 'Duration (ps)',
    'aa_npt_ps': 'Duration (ps)',
    'aa_production_ps': 'Duration (ps)',
    'aa_equil_ps': 'Duration (ps)',
    'aa_nvt_dt_fs': 'Timestep (fs)',
    'aa_npt_dt_fs': 'Timestep (fs)',
    'aa_production_dt_fs': 'Timestep (fs)',
    'aa_nvt_nstlist': 'Neighbour list (steps)',
    'aa_npt_nstlist': 'Neighbour list (steps)',
    'aa_production_nstlist': 'Neighbour list (steps)',
    'aa_nvt_verlet_buffer_tolerance': 'Verlet buffer tolerance',
    'aa_npt_verlet_buffer_tolerance': 'Verlet buffer tolerance',
    'aa_production_verlet_buffer_tolerance': 'Verlet buffer tolerance',
    'aa_nvt_tcoupl': 'Thermostat',
    'aa_npt_tcoupl': 'Thermostat',
    'aa_production_tcoupl': 'Thermostat',
    'aa_nvt_tau_t': 'Thermostat coupling (ps)',
    'aa_npt_tau_t': 'Thermostat coupling (ps)',
    'aa_production_tau_t': 'Thermostat coupling (ps)',
    'aa_npt_pcoupl': 'Barostat',
    'aa_production_pcoupl': 'Barostat',
    'aa_npt_pcoupltype': 'Pressure coupling type',
    'aa_production_pcoupltype': 'Pressure coupling type',
    'aa_npt_tau_p': 'Barostat coupling (ps)',
    'aa_production_tau_p': 'Barostat coupling (ps)',
    'aa_npt_compressibility': 'Compressibility (bar^-1)',
    'aa_production_compressibility': 'Compressibility (bar^-1)',
    'aa_production_nstlog': 'Log interval (steps)',
    'aa_production_nstenergy': 'Energy interval (steps)',
    'aa_production_nstxtcout': 'Trajectory interval (steps)',
    'aa_production_xtc_precision': 'Trajectory precision',
    'aa_production_nstcomm': 'COM removal (steps)',
    'aa_seed': 'Random seed',
    'mass_repartition_factor': 'H mass repartition factor',
    # CG stages
    'cg_seed': 'Random seed',
    'cg_minimization_steps': 'Max steps',
    'cg_minimization_nstlist': 'Neighbour list (steps)',
    'cg_minimization_verlet_buffer_tolerance': 'Verlet buffer tolerance',
    'cg_equil_ps': 'Duration (ps)',
    'cg_production_ps': 'Duration (ps)',
    'cg_equil_dt_fs': 'Timestep (fs)',
    'cg_production_dt_fs': 'Timestep (fs)',
    'cg_equil_nstlist': 'Neighbour list (steps)',
    'cg_production_nstlist': 'Neighbour list (steps)',
    'cg_equil_verlet_buffer_tolerance': 'Verlet buffer tolerance',
    'cg_equil_tau_t': 'Thermostat coupling (ps)',
    'cg_equil_tau_p': 'Barostat coupling (ps)',
    'cg_equil_compressibility': 'Compressibility (bar^-1)',
    'cg_equil_ref_p': 'Target pressure (bar)',
    'cg_equil_pcoupl': 'Barostat',
    'cg_equil_pcoupltype': 'Pressure coupling type',
    'nstlog': 'Log interval (steps)',
    'nstenergy': 'Energy interval (steps)',
    'nstxtcout': 'Trajectory interval (steps)',
    'xtc_precision': 'Trajectory precision',
    'nstcomm': 'COM removal (steps)',
    'nstlist': 'Neighbour list (steps)',
    'verlet_buffer_tolerance': 'Verlet buffer tolerance',
    'tau_t': 'Thermostat coupling (ps)',
    'tau_p': 'Barostat coupling (ps)',
    'compressibility': 'Compressibility (bar^-1)',
    'sasa_probe_nm': 'SASA probe radius (nm)',
    'output_interval_ps': 'Trajectory interval (ps)',
    # PDC system and placement
    'template': 'Template',
    'protein': 'Protein',
    'protein_chains': 'Protein chains',
    'protein_vsite': 'Protein virtual sites',
    'prepare_protein': 'Protein preparation',
    'protein_elastic_force_constant': 'Elastic force constant (kJ/mol/nm^2)',
    'protein_elastic_cutoff_nm': 'Elastic cutoff (nm)',
    'protein_elastic_residue_separation': 'Elastic residue separation',
    'backmap': 'Back-mapping',
    'detergent_model': 'Detergent model',
    'conformation_library': 'Conformation library',
    'box_margin_nm': 'Box margin (nm)',
    'initial_x_nm': 'Initial x box (nm)',
    'initial_y_nm': 'Initial y box (nm)',
    'initial_z_nm': 'Initial z box (nm)',
    'project_root': 'Project root',
    'placement_mode': 'Placement',
    'pdc_placement_mode': 'Placement',
    'aggregation_number': 'Aggregation number',
    'seed': 'Random seed',
    'radius_nm': 'Micelle radius (nm)',
    'belt_gap_nm': 'Belt-protein gap (nm)',
    'min_body_gap_nm': 'Min body gap (nm)',
    'belt_axial_window_nm': 'Axial window (nm)',
    'belt_vertical_spread': 'Vertical spread (x length)',
    'belt_vertical_spread_nm': 'Vertical spread (nm)',
    'belt_vertical_half_nm': 'Vertical spread (half-height)',
    'belt_offset_nm': 'Vertical offset (nm)',
    'belt_outlier_distance_nm': 'Outlier distance (nm)',
    'contact_nm': 'Contact distance (nm)',
    'placement_margin_nm': 'Placement margin (nm)',
    'water_thickness_nm': 'Water thickness (nm)',
    'protein_water_scale': 'Protein-water scale',
    # PDC stages
    'minimisation_steps': 'Max steps',
    'pdc_minimisation_steps': 'Max steps',
    'pdc_minimisation_emtol': 'Force tolerance (kJ/mol/nm)',
    'pdc_minimisation_emstep': 'Initial step (nm)',
    'pdc_posres_min': 'Protein restraints',
    'pdc_posres_nvt': 'Protein restraints',
    'pdc_posres_npt': 'Protein restraints',
    'pdc_restrain_protein': 'Protein restraints',
    'nvt_ps': 'Duration (ps)',
    'pdc_nvt_ps': 'Duration (ps)',
    'pdc_nvt_dt_fs': 'Timestep (fs)',
    'pdc_nvt_nstlist': 'Neighbour list (steps)',
    'pdc_nvt_ref_t': 'Temperature (K)',
    'pdc_nvt_tau_t': 'Thermostat coupling (ps)',
    'npt_ps': 'Duration (ps)',
    'pdc_npt_ps': 'Duration (ps)',
    'pdc_npt_dt_fs': 'Timestep (fs)',
    'pdc_npt_nstlist': 'Neighbour list (steps)',
    'pdc_npt_ref_t': 'Temperature (K)',
    'pdc_npt_tau_t': 'Thermostat coupling (ps)',
    'pdc_npt_pcoupl': 'Barostat',
    'pdc_npt_pcoupltype': 'Pressure coupling type',
    'pdc_npt_ref_p': 'Target pressure (bar)',
    'pdc_npt_tau_p': 'Barostat coupling (ps)',
    'pdc_npt_compressibility': 'Compressibility (bar^-1)',
    'assessment_ns': 'Assessment (ns)',
    'pdc_assessment_ns': 'Assessment (ns)',
    'extension_ns': 'Extension (ns)',
    'pdc_extension_ns': 'Extension (ns)',
    'attempts_max': 'Max attempts',
    'pdc_assessment_dt_fs': 'Assessment timestep (fs)',
    'pdc_extension_dt_fs': 'Extension timestep (fs)',
    'pdc_production_nstlist': 'Neighbour list (steps)',
    'pdc_production_ref_t': 'Temperature (K)',
    'pdc_production_tau_t': 'Thermostat coupling (ps)',
    'pdc_production_tau_p': 'Barostat coupling (ps)',
    'pdc_production_ref_p': 'Pressure (bar)',
    'pdc_production_compressibility': 'Compressibility (bar^-1)',
    'pdc_equil_dt_fs': 'Equilibration timestep (fs)',
    'pdc_production_dt_fs': 'Production timestep (fs)',
    'ref_t': 'Temperature (K)',
    'ref_p': 'Pressure (bar)',
    'remove_out_of_micelle': 'Remove out-of-micelle',
    'selection_threshold_fraction': 'Removal threshold (fraction)',
    'tail_beads': 'Tail beads',
    'tail_beads_source': 'Tail bead source',
    # Replica protocol and recorded conformation-library evidence
    'protocol_role': 'Protocol role',
    'pdc_protocol': 'Protocol role',
    'seed_run_id': 'Seed run',
    'seed_ns': 'Seed length (ns)',
    'pdc_seed_ns': 'Seed length (ns)',
    'replica_ns': 'Replica length (ns)',
    'pdc_replica_ns': 'Replica length (ns)',
    'replica_count': 'Replica count',
    'pdc_replica_count': 'Replica count',
    'replica_index': 'Replica index',
    'replica_seed': 'Velocity seed',
    'pdc_seed': 'Random seed',
    'conformations_library': 'Conformation path',
    'conformations_key': 'Conformation key',
    'conformations_sha256': 'Conformation SHA-256',
    'conformations_mapping_sha256': 'Mapping SHA-256',
    'conformations_size': 'Conformation count',
    'conformations_runs': 'Conformation source runs',
    'conformations_mode': 'Conformation mode',
    'conformations_producer': 'Conformation producer',
    # Osmotic series and transfer
    'molalities': 'Molalities',
    'series_id': 'Series',
    'solute_root': 'Solute directory',
    'imported_id': 'Imported CG model',
    'osmotic_production_ps': 'Production (ps)',
    'osmotic_equilibration_ps': 'Equilibration (ps)',
    'osmotic_output_interval_ps': 'Trajectory interval (ps)',
    'osmotic_attempts_max': 'Max attempts',
    'transfer_box_nm': 'Box edge (nm)',
    'transfer_equilibration_ps': 'Equilibration (ps)',
    'transfer_production_ps': 'Production (ps)',
    'transfer_lambdas': 'Lambda values',
}

#: One table per run type that draws a segmented bar. A type absent here keeps the single fill.
WORK_SEGMENTS = {'cg': CG_SEGMENTS, 'pdc': PDC_SEGMENTS, 'osmotic': OSMOTIC_SEGMENTS}


def groups(job, manifest):
    """The recorded settings, grouped by the stage that consumes them, in plan order.

    An AA run's three minimization numbers are their own group because the form edits them on their own; each
    dynamics leg groups its own prefix; everything else the run recorded is the run's own settings. A CG run
    groups the two CG legs and production's options, and puts the rest -- the atomistic half it consumes and its
    own execution settings -- under Run settings. Any other run type has one group, from its adapter's own
    vocabulary.
    """
    run_type = _run_type(job, manifest)
    settings = _settings(job, manifest)
    labels = _labels(run_type)
    if run_type == 'aa_only':
        claimed = _aa_groups(settings)
    elif run_type == 'cg':
        claimed = _cg_groups(settings)
    elif run_type == 'pdc':
        claimed = [(stage, label, [key for key in keys if key in settings])
                   for stage, label, keys in PDC_GROUPS]
    else:
        claimed = [('Run settings', 'Run settings', list(settings))]
    groups = [{'stage': stage, 'label': label, 'fields': _fields(keys, settings, labels)}
              for stage, label, keys in claimed]
    # Any recorded key no group claimed is still the run's, so it belongs where it is listed rather than dropped:
    # a value the run recorded must not disappear from the panel because a group table did not know it.
    claimed_keys = {key for _, _, keys in claimed for key in keys}
    remaining = [key for key in settings if key not in claimed_keys]
    if remaining and run_type in ('aa_only', 'cg', 'pdc'):
        groups.append({'stage': 'Run settings', 'label': 'Run settings',
                       'fields': _fields(remaining, settings, labels)})
    return [group for group in groups if group['fields']]


def segments(job, manifest):
    """(segments, total_steps) for the run's bar, or (None, None) when it cannot be drawn.

    Only the stages the run's own workflow plan contains are listed, so a plan without a stage does not claim part of
    the bar; the fractions are over the stages that are listed, and sum to one. An AA-only run's segment is
    weighted by its step count (the minimization's own cap, or a dynamics leg's duration over its timestep); a run
    type with no comparable step count gets equal-width segments and a null `steps`. A stage the run type says will
    not run carries `skipped`, and `total_steps` is null when the widths are not steps.
    """
    run_type = _run_type(job, manifest)
    plan = set(_plan_names(job, manifest))
    rows = []
    total = None
    if run_type == 'aa_only':
        settings = _settings(job, manifest)
        for stage, label, kind, prefix in AA_SEGMENTS:
            if stage not in plan:
                continue
            steps = _steps(settings, prefix)
            if steps is None:
                return None, None
            rows.append({'stage': stage, 'label': label, 'kind': kind, 'steps': steps})
        total = sum(row['steps'] for row in rows)
        if not rows or total <= 0:
            return None, None
        for row in rows:
            row['fraction'] = row['steps'] / total
    else:
        table = WORK_SEGMENTS.get(run_type)
        if table is None:
            return None, None
        rows = [{'stage': stage, 'label': label, 'kind': kind, 'steps': None}
                for stage, label, kind in table if stage in plan]
        if not rows:
            return None, None
        for row in rows:
            row['fraction'] = 1 / len(rows)
    skipped = _skipped(job, manifest)
    for row in rows:
        if row['stage'] in skipped:
            row['skipped'] = True
    return rows, total


def payload(job, manifest):
    """The detail payload: the groups, and the segments a bar is drawn from."""
    rows, total = segments(job, manifest)
    return {'groups': groups(job, manifest), 'segments': rows, 'total_steps': total}


def _aa_groups(settings):
    """(stage, label, keys) for an AA-only run, in the order the run's plan runs them."""
    return [('AA minimization', 'Energy minimization',
             ('aa_minimization_steps', 'aa_minimization_emtol', 'aa_minimization_emstep')),
            ('AA NVT equilibration', 'NVT equilibration', _prefixed(settings, 'aa_nvt_')),
            ('AA NPT equilibration', 'NPT equilibration', _prefixed(settings, 'aa_npt_')),
            ('AA NPT production', 'NPT production', _prefixed(settings, 'aa_production_')),
            ('Nonbonded and constraints', 'Nonbonded and constraints', _shared(settings))]


def _cg_groups(settings):
    """(stage, label, keys) for a CG run: the two CG legs, production's options, then everything else."""
    production = [key for key in settings
                  if key.startswith('cg_production_') or key in cg.PRODUCTION_OVERRIDES or key == 'nstxtcout']
    return [('CG minimization', 'CG minimization', _prefixed(settings, 'cg_minimization_')),
            ('CG equilibration', 'CG equilibration', _prefixed(settings, 'cg_equil_')),
            ('CG production', 'CG production', production),
            ('Nonbonded and constraints', 'Nonbonded and constraints', _shared(settings))]


def _shared(settings):
    """The recorded keys of the one Nonbonded and constraints section, in the form's order."""
    return [key for key in SHARED_KEYS if key in settings]


def _prefixed(settings, prefix):
    """The recorded keys under one stage's prefix, in the order the run recorded them."""
    return [key for key in settings if key.startswith(prefix)]


def _fields(keys, settings, labels):
    """One group's fields: only the keys this run recorded, labelled concisely, else from its adapter's table."""
    return [{'key': key, 'label': CONCISE_LABELS.get(key) or labels.get(key) or key.replace('_', ' '),
             'value': settings[key], 'unit': None}
            for key in keys if key in settings]


def _skipped(job, manifest):
    """The stages the run type says will not run, by name (the feature's own `planned_skips`)."""
    return features.planned_skips(job, manifest) or {}


def _settings(job, manifest):
    """The settings the run recorded: the manifest's, else the job row's, as one mapping."""
    recorded = manifest.get('settings') if isinstance(manifest, dict) else None
    if not isinstance(recorded, dict):
        recorded = job.get('settings') if isinstance(job, dict) else None
    return recorded if isinstance(recorded, dict) else {}


def _run_type(job, manifest):
    """The run type the record names; the manifest wins because it is the prepared run's own statement."""
    for source in (manifest, job):
        if isinstance(source, dict) and source.get('run_type'):
            return source['run_type']
    return None


def _plan_names(job, manifest):
    """The stage names the run's own workflow plan contains, oldest spelling (names only) included."""
    for source in (manifest, job):
        plan = source.get('stage_plan') if isinstance(source, dict) else None
        if isinstance(plan, (list, tuple)) and plan:
            return [entry[0] if isinstance(entry, (list, tuple)) and entry else getattr(entry, 'name', entry)
                    for entry in plan]
    return [name for name, _ in aa.STAGES]


def _labels(run_type):
    """The label each setting is shown under, from the adapter tables that advertise it."""
    if run_type == 'aa_only':
        tables = (aa.SETTING_SPECS, aa.CHOICE_SPECS)
    elif run_type == 'cg':
        tables = (aa.SETTING_SPECS, aa.CHOICE_SPECS, cg.SETTING_SPECS)
    else:
        try:
            adapter = protocol.adapter_for(run_type)
        except ValueError:
            return {}
        tables = (adapter.settings_specs(), adapter.choice_specs())
    labels = {}
    for table in tables:
        for key, spec in table.items():
            if isinstance(spec, (list, tuple)) and spec:
                labels[key] = spec[0]
    return labels


def _steps(settings, prefix):
    """The step count one stage runs, or None when the run recorded no number to compute it from."""
    if prefix == 'aa_minimization_':
        try:
            steps = int(settings.get('aa_minimization_steps', MINIMIZATION_STEPS_FALLBACK))
        except (TypeError, ValueError):
            return None
        return steps if steps > 0 else None
    scope = prefix[len('aa_'):-len('_')]
    try:
        duration = float(settings[f'aa_{scope}_ps'])
        timestep = float(settings[f'aa_{scope}_dt_fs'])
    except (KeyError, TypeError, ValueError):
        return None
    if duration <= 0 or timestep <= 0:
        return None
    return max(1, round(duration * 1000 / timestep))
