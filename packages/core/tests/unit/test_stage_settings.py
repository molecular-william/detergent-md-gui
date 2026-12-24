"""The stage settings a run recorded, grouped by stage, and the bar's stage segments.

Two properties matter and are tested here rather than in the route tests: a group lists exactly the keys the run
recorded (no invented value, no dropped one), and the segments are arithmetic over the run's own plan -- the four AA
dynamics stages weighted by their step counts, the other run types' work stages in plan order with equal widths --
only the stages the run's plan contains, and sum to one.
"""
import pytest
from dashboard.web import stage_settings

AA_SETTINGS = {
    'aa_minimization_steps': 20000, 'aa_minimization_emtol': 1000, 'aa_minimization_emstep': 0.01,
    'aa_nvt_ps': 100, 'aa_nvt_dt_fs': 2, 'aa_nvt_tcpl': 'V-rescale',
    'aa_npt_ps': 1000, 'aa_npt_dt_fs': 2, 'aa_npt_tau_p': 5,
    'aa_production_ps': 10000, 'aa_production_dt_fs': 2,
    'temperature_k': 303.15, 'pressure_bar': 1, 'aa_seed': 20260917, 'output_interval_ps': 10,
    'force_field': 'charmm36-feb2026_cgenff-4.6', 'constraints': 'all-bonds', 'box_nm': 2.5,
    'box_shape': 'cubic', 'mdrun_gpu': 0, 'mdrun_ntomp': 8,
}
AA_JOB = {'run_type': 'aa_only', 'settings': AA_SETTINGS}


def keys(group):
    return [field['key'] for field in group['fields']]


def test_aa_groups_lists_the_recorded_keys_under_their_stage():
    groups = stage_settings.groups(AA_JOB, {})

    assert [group['label'] for group in groups] == \
           ['Energy minimization', 'NVT equilibration', 'NPT equilibration', 'NPT production', 'Run settings']
    assert keys(groups[0]) == ['aa_minimization_steps', 'aa_minimization_emtol', 'aa_minimization_emstep']
    assert keys(groups[1]) == ['aa_nvt_ps', 'aa_nvt_dt_fs', 'aa_nvt_tcpl']
    assert keys(groups[2]) == ['aa_npt_ps', 'aa_npt_dt_fs', 'aa_npt_tau_p']
    assert keys(groups[3]) == ['aa_production_ps', 'aa_production_dt_fs']
    assert keys(groups[4]) == ['temperature_k', 'pressure_bar', 'aa_seed', 'output_interval_ps', 'force_field',
                               'constraints', 'box_nm', 'box_shape', 'mdrun_gpu', 'mdrun_ntomp']


def test_aa_groups_show_no_key_the_run_did_not_record():
    recorded = {'aa_nvt_ps': 100, 'aa_nvt_dt_fs': 2, 'temperature_k': 303.15}
    groups = stage_settings.groups({'run_type': 'aa_only', 'settings': recorded}, {})

    assert [group['label'] for group in groups] == ['NVT equilibration', 'Run settings']
    flattened = [key for group in groups for key in keys(group)]
    assert sorted(flattened) == sorted(recorded), 'every recorded key appears once, and nothing else'


def test_a_concise_label_wins_and_an_unknown_key_is_still_spaced():
    groups = stage_settings.groups(
        {'run_type': 'aa_only', 'settings': {'aa_nvt_dt_fs': 2, 'my_own_number': 3}}, {})

    assert groups[0]['fields'][0]['label'] == 'Timestep (fs)'
    assert groups[1]['fields'][0]['label'] == 'my own number'


def test_concise_labels_cover_the_verbose_names_and_raw_fallback_keys():
    settings = {
        'temperature_k': 303.15, 'solute_root': '/solute', 'series_id': 'series-a',
        'osmotic_attempts_max': 3, 'mdrun_ntomp': 8, 'mdrun_ranks': 1, 'mdrun_gpu': 0,
        'mdrun_gpus': '0,1', 'mdrun_cpt': 10, 'mdrun_stepout': 100,
        'molalities': [0.5, 1.0], 'gpu_sharing': 'queue', 'conformations_key': 'k',
        'replica_index': 2, 'replica_ns': 300, 'an_unlisted_key': 1,
    }
    groups = stage_settings.groups({'run_type': 'osmotic', 'settings': settings}, {})
    labels = {field['key']: field['label'] for group in groups for field in group['fields']}

    assert labels['temperature_k'] == 'Temperature'
    assert labels['solute_root'] == 'Solute directory'
    assert labels['series_id'] == 'Series'
    assert labels['osmotic_attempts_max'] == 'Max attempts'
    assert labels['mdrun_ntomp'] == 'OpenMP threads/rank'
    assert labels['mdrun_ranks'] == 'MPI ranks'
    assert labels['mdrun_gpu'] == 'GPU'
    assert labels['mdrun_gpus'] == 'GPU pool'
    assert labels['mdrun_cpt'] == 'Checkpoint (min)'
    assert labels['mdrun_stepout'] == 'Progress output (steps)'
    assert labels['molalities'] == 'Molalities'
    assert labels['gpu_sharing'] == 'GPU sharing'
    assert labels['conformations_key'] == 'Conformation key'
    assert labels['replica_index'] == 'Replica index'
    assert labels['replica_ns'] == 'Replica length (ns)'
    assert labels['an_unlisted_key'] == 'an unlisted key', 'unknown keys keep the spaced spelling'


def test_a_pdc_run_shortens_stage_prefixes_and_keeps_units():
    settings = {
        'minimisation_steps': 200000, 'pdc_minimisation_emtol': 100.0,
        'nvt_ps': 500, 'pdc_nvt_dt_fs': 5, 'pdc_nvt_nstlist': 20,
        'pdc_nvt_ref_t': 300, 'pdc_npt_tau_p': 4.0,
        'pdc_production_nstlist': 20, 'pdc_production_ref_t': 300,
        'nstlog': 2000, 'verlet_buffer_tolerance': 0.005, 'rlist': 1.35,
        'protein_elastic_force_constant': 1000, 'protein_elastic_cutoff_nm': 1.0,
        'protein_elastic_residue_separation': 3,
    }
    groups = stage_settings.groups({'run_type': 'pdc', 'settings': settings}, {})
    labels = {field['key']: field['label'] for group in groups for field in group['fields']}

    assert labels['minimisation_steps'] == 'Max steps'
    assert labels['nvt_ps'] == 'Duration (ps)'
    assert labels['pdc_nvt_dt_fs'] == 'Timestep (fs)'
    assert labels['pdc_nvt_nstlist'] == 'Neighbour list (steps)'
    assert labels['pdc_nvt_ref_t'] == 'Temperature (K)'
    assert labels['pdc_npt_tau_p'] == 'Barostat coupling (ps)'
    assert labels['pdc_production_nstlist'] == 'Neighbour list (steps)'
    assert labels['nstlog'] == 'Log interval (steps)'
    assert labels['verlet_buffer_tolerance'] == 'Verlet buffer tolerance'
    assert labels['rlist'] == 'Neighbour cut-off (nm)'
    assert labels['protein_elastic_force_constant'] == 'Elastic force constant (kJ/mol/nm^2)'
    assert labels['protein_elastic_cutoff_nm'] == 'Elastic cutoff (nm)'
    assert labels['protein_elastic_residue_separation'] == 'Elastic residue separation'


def test_values_keep_their_recorded_type_and_arrays_stay_arrays():
    settings = {'aa_npt_ps': 1000, 'mdrun_flags': ['-nb', 'gpu'], 'mdrun_cpt': 10}
    groups = stage_settings.groups({'run_type': 'aa_only', 'settings': settings}, {})

    values = {field['key']: field['value'] for group in groups for field in group['fields']}
    assert values == {'aa_npt_ps': 1000, 'mdrun_flags': ['-nb', 'gpu'], 'mdrun_cpt': 10}


def test_cg_groups_split_the_two_legs_and_productions_own_options():
    settings = {'cg_minimization_steps': 500, 'cg_equil_ps': 10, 'cg_production_ps': 200,
                'nstlist': 20, 'verlet_buffer_tolerance': 0.005, 'nstxtcout': 100,
                'aa_production_ps': 100, 'mdrun_gpu': 0}
    groups = stage_settings.groups({'run_type': 'cg', 'settings': settings}, {})

    assert [group['label'] for group in groups] == \
           ['CG minimization', 'CG equilibration', 'CG production', 'Run settings']
    assert keys(groups[2]) == ['cg_production_ps', 'nstlist', 'verlet_buffer_tolerance', 'nstxtcout']
    assert keys(groups[3]) == ['aa_production_ps', 'mdrun_gpu']


def test_another_run_type_has_one_group_from_its_adapters_vocabulary(monkeypatch):
    class Stub:
        @staticmethod
        def settings_specs():
            return {'protein': ('Protein structure', None, None), 'ions': ('Ions', 0, 100)}

        @staticmethod
        def choice_specs():
            return {}

    monkeypatch.setattr(stage_settings.protocol, 'adapter_for', lambda run_type: Stub())
    groups = stage_settings.groups({'run_type': 'osmotic', 'settings': {'protein': '/p.pdb', 'ions': 150}}, {})

    assert len(groups) == 1 and groups[0]['label'] == 'Run settings'
    assert [(field['key'], field['label']) for field in groups[0]['fields']] == \
           [('protein', 'Protein'), ('ions', 'Ions')], \
           'a concise label wins; an unoverridden adapter label is still the fallback'


PDC_SETTINGS = {
    'template': 'molecules/Swiss-Param/DM/micelle_template.json', 'protein': 'molecules/2ydo/v1/2ydo.pdb',
    'prepare_protein': True, 'force_field': 'martini3', 'salt_molar': 0.15,
    'protein_elastic_force_constant': 1000, 'protein_elastic_cutoff_nm': 1.0,
    'protein_elastic_residue_separation': 3,
    'box_margin_nm': 2.0, 'initial_z_nm': 6.0, 'initial_x_nm': 11.0, 'initial_y_nm': 12.0,
    'placement_mode': 'lattice', 'aggregation_number': 144, 'seed': 20261119,
    'belt_gap_nm': 0.0, 'min_body_gap_nm': 0.3,
    'minimisation_steps': 200000, 'pdc_minimisation_emtol': 100.0,
    'nvt_ps': 500, 'pdc_nvt_dt_fs': 5, 'pdc_nvt_nstlist': 20,
    'npt_ps': 4500, 'pdc_npt_tau_p': 4.0,
    'assessment_ns': 100, 'extension_ns': 900, 'nstlog': 2000, 'rlist': 1.35,
    'remove_out_of_micelle': True, 'tail_beads': ['TAIL1', 'TAIL2'],
    'mdrun_gpu': 0, 'mdrun_ntomp': 16, 'an_unlisted_key': 1,
}


def test_pdc_groups_fill_the_four_column_grid_and_keep_every_recorded_value():
    groups = stage_settings.groups({'run_type': 'pdc', 'settings': PDC_SETTINGS}, {})

    assert [group['label'] for group in groups] == \
           ['System and inputs', 'Placement and belt', 'Energy minimisation', 'NVT equilibration',
            'NPT equilibration', 'CG production', 'Removal and assessment', 'Execution', 'Run settings']
    assert keys(groups[0]) == ['template', 'protein', 'force_field', 'prepare_protein',
                               'protein_elastic_force_constant', 'protein_elastic_cutoff_nm',
                               'protein_elastic_residue_separation', 'salt_molar',
                               'box_margin_nm', 'initial_z_nm', 'initial_x_nm', 'initial_y_nm']
    assert keys(groups[1]) == ['placement_mode', 'aggregation_number', 'seed', 'belt_gap_nm', 'min_body_gap_nm']
    assert keys(groups[2]) == ['minimisation_steps', 'pdc_minimisation_emtol']
    assert keys(groups[5]) == ['assessment_ns', 'extension_ns', 'nstlog', 'rlist']
    assert keys(groups[8]) == ['an_unlisted_key']
    flattened = [key for group in groups for key in keys(group)]
    assert sorted(flattened) == sorted(PDC_SETTINGS), 'every recorded key appears once, and nothing else'


def test_a_run_type_with_no_adapter_still_answers(monkeypatch):
    def missing(run_type):
        raise ValueError('unknown run type')

    monkeypatch.setattr(stage_settings.protocol, 'adapter_for', missing)
    groups = stage_settings.groups({'run_type': 'gone', 'settings': {'some_key': 1}}, {})

    assert keys(groups[0]) == ['some_key']


def test_the_manifests_settings_win_over_the_job_rows():
    manifest = {'run_type': 'aa_only', 'settings': {'aa_nvt_ps': 50, 'aa_nvt_dt_fs': 2}}
    job = {'run_type': 'aa_only', 'settings': {'aa_nvt_ps': 999, 'aa_nvt_dt_fs': 2}}

    values = {field['key']: field['value']
              for group in stage_settings.groups(job, manifest) for field in group['fields']}
    assert values['aa_nvt_ps'] == 50


def test_segments_are_the_four_aa_stages_in_plan_order():
    rows, total = stage_settings.segments(AA_JOB, {})

    assert [row['stage'] for row in rows] == ['AA minimization', 'AA NVT equilibration',
                                              'AA NPT equilibration', 'AA NPT production']
    assert [row['kind'] for row in rows] == ['min', 'nvt', 'npt', 'production']
    assert [row['steps'] for row in rows] == [20000, 50000, 500000, 5000000]
    assert total == sum(row['steps'] for row in rows) == 5570000
    assert sum(row['fraction'] for row in rows) == pytest.approx(1)
    assert rows[0]['fraction'] == pytest.approx(20000 / 5570000)


def test_segments_honour_the_runs_own_plan():
    manifest = {'run_type': 'aa_only', 'settings': AA_SETTINGS,
                'stage_plan': [['AA NVT equilibration', '04_nvt/run.sh'],
                               ['AA NPT production', '06_production/run.sh']]}

    rows, total = stage_settings.segments(AA_JOB, manifest)

    assert [row['stage'] for row in rows] == ['AA NVT equilibration', 'AA NPT production']
    assert total == 5050000
    assert sum(row['fraction'] for row in rows) == pytest.approx(1)


def test_a_names_only_legacy_plan_is_understood():
    rows, _ = stage_settings.segments({'run_type': 'aa_only', 'settings': AA_SETTINGS,
                                       'stage_plan': ['AA NVT equilibration']}, {})

    assert [row['stage'] for row in rows] == ['AA NVT equilibration']


def test_minimization_falls_back_to_the_reviewed_cap_for_an_older_run():
    settings = {key: value for key, value in AA_SETTINGS.items() if key != 'aa_minimization_steps'}

    rows, _ = stage_settings.segments({'run_type': 'aa_only', 'settings': settings}, {})

    assert rows[0]['steps'] == stage_settings.MINIMIZATION_STEPS_FALLBACK == 20000


CG_PLAN = ['AA reference', 'trajectory mapping', 'CG parameterization', 'CG simulation',
           'CG assessment (ff_assess)', 'SASA analysis']
PDC_PLAN = ['Protein preparation', 'System preparation', 'Energy minimisation', 'NVT equilibration',
            'NPT equilibration', 'CG assessment MD', 'Micelle assessment', 'CG extension MD',
            'Final assessment', 'Back-mapping (CG2AT2)']


def test_cg_segments_are_its_work_stages_with_equal_widths():
    rows, total = stage_settings.segments({'run_type': 'cg', 'settings': {}}, {'stage_plan': CG_PLAN})

    assert [row['stage'] for row in rows] == ['trajectory mapping', 'CG parameterization', 'CG simulation',
                                              'CG assessment (ff_assess)', 'SASA analysis']
    assert [row['kind'] for row in rows] == ['mapping', 'fit', 'production', 'assessment', 'analysis']
    assert [row['label'] for row in rows][:2] == ['Mapping', 'Parameterization']
    assert all(row['steps'] is None for row in rows), 'no comparable step count across these stages'
    assert total is None
    assert [row['fraction'] for row in rows] == pytest.approx([0.2] * 5)


def test_pdc_segments_are_its_work_stages_and_flag_a_planned_skip(monkeypatch):
    monkeypatch.setattr(stage_settings.features, 'planned_skips',
                        lambda job, manifest=None: {'Micelle assessment': 'no membrane'})
    rows, total = stage_settings.segments({'run_type': 'pdc', 'settings': {}}, {'stage_plan': PDC_PLAN})

    assert [row['stage'] for row in rows] == ['Energy minimisation', 'NVT equilibration', 'NPT equilibration',
                                              'CG assessment MD', 'Micelle assessment', 'CG extension MD',
                                              'Final assessment', 'Back-mapping (CG2AT2)']
    assert [row.get('skipped', False) for row in rows] == [False] * 4 + [True] + [False] * 3
    assert [row['fraction'] for row in rows] == pytest.approx([0.125] * 8)
    assert total is None


def test_osmotic_segments_are_its_one_stage():
    rows, total = stage_settings.segments({'run_type': 'osmotic', 'settings': {}},
                                          {'stage_plan': ['Osmotic series']})

    assert [row['stage'] for row in rows] == ['Osmotic series']
    assert rows[0]['fraction'] == pytest.approx(1)
    assert total is None


def test_a_run_type_with_no_segment_table_keeps_the_single_fill():
    assert stage_settings.segments({'run_type': 'aa_cg', 'settings': {}},
                                   {'stage_plan': PDC_PLAN}) == (None, None)


def test_a_plan_with_none_of_its_work_stages_keeps_the_single_fill():
    assert stage_settings.segments({'run_type': 'cg', 'settings': {}},
                                   {'stage_plan': [['AA minimization', '03_minimization/run.sh']]}) == (None, None)


def test_segments_are_none_when_the_numbers_cannot_be_computed():
    settings = {key: value for key, value in AA_SETTINGS.items() if key != 'aa_npt_dt_fs'}

    assert stage_settings.segments({'run_type': 'aa_only', 'settings': settings}, {}) == (None, None)

    zero = {**AA_SETTINGS, 'aa_production_dt_fs': 0}
    assert stage_settings.segments({'run_type': 'aa_only', 'settings': zero}, {}) == (None, None)


def test_payload_carries_the_groups_and_the_segments_the_bar_is_drawn_from():
    body = stage_settings.payload(AA_JOB, {})

    assert set(body) == {'groups', 'segments', 'total_steps'}
    assert body['total_steps'] == 5570000
    assert body['segments'] == stage_settings.segments(AA_JOB, {})[0]
    assert [field['key'] for field in body['groups'][0]['fields']][0] == 'aa_minimization_steps'
