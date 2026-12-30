"""The transfer run's preparation: the revision it consumes, the refusals, and the boxes it writes.

No tool is started here: `prepare` writes the run's inputs and the stage executes them, so these tests are the place
the run's own numbers are checked. The parameterization store is a fixture workspace's, never the developer's.
"""
import hashlib
import json

import pytest
from dashboard.execution import devices
from detergent_validation.execution.adapters import transfer, transfer_box, transfer_mdp

TOPOLOGY = """[ moleculetype ]
TRC 1

[ atoms ]
 1 C1 1 TRC B01 1 0.0 72.0
 2 P4 1 TRC B02 2 0.0 72.0
"""

GRO = """mapped solute
    2
    1TRC    B01    1   1.000   1.000   1.000
    1TRC    B02    2   2.000   1.000   1.000
    3.64428   3.64428   3.64428
"""


def store(tmp_path, topology=TOPOLOGY, charge=None, coordinates=True):
    """Write a one-revision record the way the store lays one out, and return its name."""
    name = 'TRC-CG-20261207'
    record_dir = tmp_path / 'workspace/parameterizations' / f'records/{name}.revisions/1'
    record_dir.mkdir(parents=True)
    text = topology if charge is None else topology.replace('1 0.0 72.0', f'1 {charge} 72.0')
    record = {'name': name, 'current': 1,
              'revisions': [{'revision': 1, 'topology': text,
                             'aa_reference': {'run_id': 'TRC-AA-1', 'reference_edition': 1}}]}
    if coordinates:
        (record_dir / 'mapped.gro').write_text(GRO)
        record['revisions'][0]['coordinates'] = {
            'directory': 'records/TRC-CG-20261207.revisions/1',
            'files': [{'name': 'mapped.gro', 'sha256': hashlib.sha256(GRO.encode()).hexdigest()}]}
    (tmp_path / 'workspace/parameterizations/records' / f'{name}.json').write_text(json.dumps(record))
    return name


def test_a_prepared_water_run_holds_only_its_box_windows_and_the_plan(tmp_path):
    name = store(tmp_path)
    run_dir = tmp_path / 'run'
    metadata = {'run_type': 'transfer', 'parameterization': name, 'molecule_id': 'TRC',
                'settings': {'transfer_box_nm': 6.0, 'transfer_production_ps': 100.0,
                             'transfer_equilibration_ps': 5.0}}
    document = transfer.prepare(run_dir, metadata)
    inputs = run_dir / 'inputs'
    plan = json.loads((inputs / 'plan.json').read_text())
    assert plan['schema_version'] == 2
    assert plan['molecule_id'] == 'TRC'
    assert plan['solvent'] == 'water'
    assert plan['solvent_model'] is None
    assert plan['solvent_molecules'] is None
    assert plan['solvent_density_g_cm3'] is None
    assert plan['packing_radius_nm'] is None
    assert 'solvents' not in plan
    assert plan['molecule']['residue'] == 'TRC'
    assert plan['molecule']['beads'] == 2
    assert plan['lambdas'] == list(transfer_mdp.LAMBDA_WINDOWS)
    assert plan['softcore'] == {'sc_alpha': transfer_mdp.DEFAULT_SC_ALPHA,
                                'sc_power': transfer_mdp.DEFAULT_SC_POWER,
                                'sc_r_power': transfer_mdp.DEFAULT_SC_R_POWER,
                                'sc_sigma': transfer_mdp.DEFAULT_SC_SIGMA}
    assert plan['cutoffs'] == {'rlist': 1.35, 'rcoulomb': 1.1, 'rvdw': 1.1}
    assert plan['mdp_profiles'] == {'minimization': 'transfer-minimization-v1',
                                    'equilibration': 'transfer-equilibration-v4',
                                    'production': 'transfer-production-v4'}
    anchored = (inputs / 'solute.itp').read_text()
    assert anchored == transfer_box.anchor_topology(TOPOLOGY, plan['solute_anchor']['atom'])
    assert plan['solute_itp_sha256'] == hashlib.sha256(anchored.encode()).hexdigest()
    assert '[ position_restraints ]' in anchored
    assert plan['solute_anchor']['atom'] == 1
    assert plan['solute_anchor']['geometry'] == 'flat-bottom-sphere'
    assert (inputs / 'solute.gro').is_file()
    assert not (inputs / 'octanol.gro').exists()
    assert (inputs / 'min.mdp').is_file()
    from dashboard.execution import workflow
    stage_dir = run_dir / 'stages' / '01_simulate'
    assert stage_dir.is_dir()
    _, required_inputs, _ = transfer.PROTOCOL.stage_contract({'run_type': 'transfer'})
    assert workflow.missing_files(stage_dir, required_inputs['Transfer windows']) == []
    assert not (inputs / 'windows' / 'octanol').exists()
    for index in range(len(plan['lambdas'])):
        assert (inputs / f'windows/water/w{index:02d}/eq.mdp').is_file()
        assert (inputs / f'windows/water/w{index:02d}/prod.mdp').is_file()
    assert document['parameterization']['revision'] == 1
    assert document['stage_scripts']['Transfer windows']['name'] == 'transfer_simulation'
    assert document['transfer_plan'] == plan


def test_the_stage_contract_for_water_names_only_the_water_box():
    plan, inputs, outputs = transfer.PROTOCOL.stage_contract({'run_type': 'transfer'})
    assert plan == (('Transfer windows', '01_simulate/run.sh'),)
    assert inputs['Transfer windows'][0] == '../../inputs/plan.json'
    assert '../../inputs/octanol.gro' not in inputs['Transfer windows']
    assert all('windows/water/' in entry for entry in inputs['Transfer windows'] if 'windows/' in entry)
    assert outputs['Transfer windows'] == ('water/min.gro', 'water/w*/prod.gro', 'water/w*/prod.xvg')


def test_the_stage_contract_for_octanol_lists_its_conformer_and_outputs():
    metadata = {'run_type': 'transfer', 'settings': {'transfer_solvent': 'octanol'}}
    plan, inputs, outputs = transfer.PROTOCOL.stage_contract(metadata)
    assert plan == (('Transfer windows', '01_simulate/run.sh'),)
    assert '../../inputs/octanol.gro' in inputs['Transfer windows']
    assert all('windows/octanol/' in entry for entry in inputs['Transfer windows'] if 'windows/' in entry)
    assert outputs['Transfer windows'] == ('octanol/min.gro', 'octanol/w*/prod.gro', 'octanol/w*/prod.xvg')


def test_solvent_of_reads_the_plan_then_settings_and_defaults_to_water():
    assert transfer.solvent_of({'transfer_plan': {'solvent': 'octanol'}}) == 'octanol'
    assert transfer.solvent_of({'transfer_plan': {'solvents': ['octanol']}}) == 'octanol'
    assert transfer.solvent_of({'settings': {'transfer_solvent': 'octanol'}}) == 'octanol'
    assert transfer.solvent_of({'run_type': 'transfer'}) == 'water'


def test_a_charged_model_is_refused_with_the_reason(tmp_path):
    name = store(tmp_path, charge=0.5)
    with pytest.raises(ValueError, match='nonzero bead charge'):
        transfer.describe(name)


def test_a_revision_without_a_stored_frame_is_refused(tmp_path):
    name = store(tmp_path, coordinates=False)
    with pytest.raises(ValueError, match='no stored starting frame'):
        transfer.describe(name)


def test_a_named_revision_that_does_not_exist_is_refused(tmp_path):
    name = store(tmp_path)
    with pytest.raises(ValueError, match='has no revision 3'):
        transfer.describe(name, revision=3)


def test_the_readiness_answer_names_every_water_check(tmp_path):
    name = store(tmp_path)
    answer = transfer.readiness({'run_type': 'transfer', 'parameterization': name})
    labels = [check['label'] for check in answer['checks']]
    assert 'Parameterization revision' in labels and 'Water placement' in labels and 'Box' in labels
    assert 'Octanol model' not in labels
    assert answer['ready'] is (answer['blockers'] == [])


def test_the_octanol_description_and_its_run_read_the_octanol_model(tmp_path):
    name = store(tmp_path)
    settings = {'transfer_box_nm': 6.0, 'transfer_solvent': 'octanol'}
    description = transfer.describe(name, settings=settings)
    assert description['solvent'] == 'octanol'
    assert description['solvent_model']['residue'] == 'OCO'
    assert description['solvent_molecules'] == 823
    assert description['solvent_density'] == pytest.approx(0.824, abs=0.001)
    assert description['packing_radius_nm'] == transfer_box.PACKING_RADIUS_NM
    run_dir = tmp_path / 'run'
    transfer.prepare(run_dir, {'run_type': 'transfer', 'parameterization': name,
                               'settings': {**settings, 'transfer_production_ps': 10.0,
                                            'transfer_equilibration_ps': 10.0}})
    inputs = run_dir / 'inputs'
    plan = json.loads((inputs / 'plan.json').read_text())
    assert plan['solvent'] == 'octanol'
    assert plan['solvent_molecules'] == 823
    assert plan['solvent_density_g_cm3'] == pytest.approx(0.824, abs=0.001)
    assert plan['packing_radius_nm'] == transfer_box.PACKING_RADIUS_NM
    assert plan['solvent_model']['residue'] == 'OCO'
    assert (inputs / 'octanol.gro').is_file()
    assert (inputs / 'windows/octanol/w00/eq.mdp').is_file()
    assert not (inputs / 'windows/water').exists()


def test_the_solvent_and_soft_core_settings_have_their_documented_defaults():
    settings = transfer.normalize_settings({})
    assert settings['transfer_solvent'] == 'water'
    assert (settings['sc_alpha'], settings['sc_power'], settings['sc_r_power']) == (0.5, 1, 6)
    assert transfer.DEFAULTS['transfer_solvent'] == 'water'
    assert transfer.CHOICE_SPECS['transfer_solvent'][1] == ('water', 'octanol')
    assert transfer.SETTING_SPECS['sc_alpha'] == ('Soft-core alpha', 0.001, 2.0)
    assert transfer.SETTING_SPECS['sc_power'] == ('Soft-core power', 1, 2)
    assert transfer.SETTING_SPECS['sc_r_power'] == ('Soft-core r power', 6, 48)


@pytest.mark.parametrize('settings', (
    {'transfer_lambdas': [0.0, 0.5]},            # does not end at 1
    {'transfer_lambdas': [0.1, 1.0]},            # does not start at 0
    {'transfer_production_ps': 0.0301},          # not a whole number of 20 fs steps
    {'transfer_box_nm': 2.0},                    # outside the advertised range
    {'mdrun_gpu': 1.5},                          # not a device index
    {'nstlog': 1.5},                             # not a whole number of steps
    {'mdrun_stepout': 0},                        # below the advertised floor
    {'mdrun_nb': 'pme'},                         # not an advertised scheme
    {'rlist': 1.0},                              # inside the Coulomb/van der Waals cut-offs
    {'rcoulomb': 1.2},                           # no longer equal to rvdw
    {'transfer_solvent': 'methanol'},            # not a catalogue solvent
    {'sc_alpha': 0.0005},                        # below the advertised floor
    {'sc_alpha': 2.5},                           # above the advertised ceiling
    {'sc_power': 1.5},                           # not a whole number
    {'sc_power': 3},                             # outside the advertised range
    {'sc_r_power': 12},                          # between the two values GROMACS accepts
    {'sc_r_power': 12.5},                        # not a whole number
    {'sc_r_power': 5},                           # outside the advertised range
    {'not_a_transfer_setting': 1},               # not in the vocabulary
))
def test_a_setting_the_run_cannot_use_is_refused(settings):
    with pytest.raises(ValueError):
        transfer.normalize_settings(settings)


def test_gpu_update_is_refused_because_the_windows_use_stochastic_dynamics():
    assert transfer.CHOICE_SPECS['mdrun_update'][1] == ('auto', 'cpu')
    with pytest.raises(ValueError, match='Only the md integrator is supported') as refused:
        transfer.normalize_settings({'mdrun_update': 'gpu'})
    message = str(refused.value)
    assert 'stochastic dynamics' in message and 'Choose auto or cpu' in message


def test_a_gpu_pool_is_ordered_stored_and_refused_on_a_host_with_no_devices(monkeypatch):
    monkeypatch.setattr(devices, 'present', lambda: True)
    settings = transfer.normalize_settings({'mdrun_gpus': [1, 0, 1]})
    assert settings['mdrun_gpus'] == '1,0'
    assert settings['mdrun_gpu'] == 1
    assert transfer.normalize_settings({'mdrun_gpu': 1})['mdrun_gpus'] == '1'
    assert transfer.normalize_settings({'mdrun_gpus': []})['mdrun_gpus'] == '0'

    monkeypatch.setattr(devices, 'present', lambda: False)
    with pytest.raises(ValueError, match='more than one GPU'):
        transfer.normalize_settings({'mdrun_gpus': [0, 1]})


def _parsed_mdp(path):
    values = {}
    for raw in path.read_text().splitlines():
        line = raw.split(';', 1)[0].strip()
        if not line or '=' not in line:
            continue
        key, value = (part.strip() for part in line.split('=', 1))
        values[key.lower().replace('_', '-')] = ' '.join(value.split())
    return values


def test_prepare_writes_the_chosen_mdp_intervals(tmp_path):
    name = store(tmp_path)
    run_dir = tmp_path / 'run'
    metadata = {'run_type': 'transfer', 'parameterization': name,
                'settings': {'transfer_box_nm': 6.0, 'transfer_production_ps': 10.0,
                             'transfer_equilibration_ps': 10.0, 'nstlog': 900, 'nstenergy': 600,
                             'nstlist': 40, 'nstcomm': 50}}
    transfer.prepare(run_dir, metadata)

    equilibration = _parsed_mdp(run_dir / 'inputs/windows/water/w00/eq.mdp')
    production = _parsed_mdp(run_dir / 'inputs/windows/water/w07/prod.mdp')
    assert equilibration['nstlog'] == '900' and equilibration['nstenergy'] == '600'
    assert equilibration['nstlist'] == '40' and equilibration['nstcomm'] == '50'
    # Equilibration is 1000 steps at 10 ps and production is 500 steps at the same duration; production's
    # intervals cap at its own 500 while equilibration keeps the requested 900/600.
    assert equilibration['nstlog'] == '900' and equilibration['nstenergy'] == '600'
    assert production['nstlog'] == '500' and production['nstenergy'] == '500'
    assert production['nstlist'] == '40' and production['nstcomm'] == '50'


def test_the_soft_core_settings_reach_the_window_mdps_and_not_the_minimisation(tmp_path):
    name = store(tmp_path)
    run_dir = tmp_path / 'run'
    transfer.prepare(run_dir, {'run_type': 'transfer', 'parameterization': name,
                               'settings': {'transfer_box_nm': 6.0, 'sc_alpha': 0.75,
                                            'sc_power': 2, 'sc_r_power': 48}})
    for leg in ('eq.mdp', 'prod.mdp'):
        values = _parsed_mdp(run_dir / f'inputs/windows/water/w00/{leg}')
        assert (values['sc-alpha'], values['sc-power'], values['sc-r-power']) == ('0.75', '2', '48')
    minimized = _parsed_mdp(run_dir / 'inputs/min.mdp')
    assert all(key not in minimized for key in ('sc-alpha', 'sc-power', 'sc-r-power'))


def test_tool_metadata_records_insane_only_for_water(monkeypatch):
    seen = []

    def fake_record_versions(name, **kwargs):
        seen.append(name)
        return {name: {'path': name}}

    monkeypatch.setattr(transfer.tools, 'record_versions', fake_record_versions)
    assert set(transfer.tool_metadata('water')) == {'gmx', 'insane'}
    seen.clear()
    assert set(transfer.tool_metadata('octanol')) == {'gmx'}
    assert seen == ['gmx']


def test_readiness_requires_insane_only_for_a_water_run(tmp_path, monkeypatch):
    name = store(tmp_path)
    monkeypatch.setattr(transfer.tools, 'tool_path', lambda tool: 'resolved' if tool == 'gmx' else None)
    water = transfer.readiness({'run_type': 'transfer', 'parameterization': name})
    labels = [check['label'] for check in water['checks']]
    assert 'Tool gmx' in labels and 'Tool insane' not in labels
    assert any('insane does not resolve' in blocker for blocker in water['blockers'])
    octanol = transfer.readiness({'run_type': 'transfer', 'parameterization': name,
                                  'settings': {'transfer_solvent': 'octanol'}})
    labels = [check['label'] for check in octanol['checks']]
    assert 'Octanol model' in labels and 'Water placement' not in labels
    assert octanol['ready'] is True


def test_the_stage_copies_the_prepared_window_mdps(tmp_path, monkeypatch):
    name = store(tmp_path)
    run_dir = tmp_path / 'run'
    transfer.prepare(run_dir, {'run_type': 'transfer', 'parameterization': name,
                              'settings': {'transfer_box_nm': 6.0, 'transfer_production_ps': 10.0,
                                           'transfer_equilibration_ps': 10.0, 'nstlog': 900,
                                           'nstenergy': 600, 'nstlist': 40, 'nstcomm': 50}})
    from detergent_validation.execution.scripts import transfer_windows

    monkeypatch.setattr(transfer_windows, '_include', lambda directory, include: include)
    monkeypatch.setattr(transfer_windows, '_solvate_water', lambda directory: 2)
    monkeypatch.setattr(transfer_windows, '_pack_octanol', lambda directory, plan: 2)
    plan = json.loads((run_dir / 'inputs/plan.json').read_text())
    stage = run_dir / 'stages/01_simulate'
    transfer_windows.build(stage, plan, 'water', inputs=run_dir / 'inputs')
    for leg in ('eq.mdp', 'prod.mdp'):
        prepared = run_dir / 'inputs' / 'windows' / 'water' / 'w00' / leg
        shipped = stage / 'water' / 'w00' / leg
        assert shipped.read_text() == prepared.read_text()
        assert _parsed_mdp(shipped)['nstlog'] == ('900' if leg == 'eq.mdp' else '500')
    with pytest.raises(ValueError, match='samples water'):
        transfer_windows.build(stage, plan, 'octanol', inputs=run_dir / 'inputs')


def test_the_water_builder_sets_the_insane_center_flag(tmp_path, monkeypatch):
    from detergent_validation.execution.scripts import transfer_windows

    calls = {}

    def fake_solvate(*args, **kwargs):
        calls.update(kwargs)
        return {'molecules': {'W': 1}}

    monkeypatch.setattr(transfer_windows.insane_solvate, 'solvate', fake_solvate)
    monkeypatch.setattr(transfer_windows.tools, 'tool_path', lambda name: 'insane')
    assert transfer_windows._solvate_water(tmp_path) == 1
    assert calls['center'] is True
