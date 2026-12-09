"""The transfer run's preparation: the revision it consumes, the refusals, and the boxes it writes.

No tool is started here: `prepare` writes the run's inputs and the stage executes them, so these tests are the place
the run's own numbers are checked. The parameterization store is a fixture workspace's, never the developer's.
"""
import hashlib
import json

import pytest
from detergent_validation.execution.adapters import transfer, transfer_mdp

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


def test_a_prepared_run_holds_both_boxes_windows_and_the_plan(tmp_path):
    name = store(tmp_path)
    run_dir = tmp_path / 'run'
    metadata = {'run_type': 'transfer', 'parameterization': name,
                'settings': {'transfer_box_nm': 6.0, 'transfer_production_ps': 100.0,
                             'transfer_equilibration_ps': 5.0}}
    document = transfer.prepare(run_dir, metadata)
    inputs = run_dir / 'inputs'
    plan = json.loads((inputs / 'plan.json').read_text())
    assert plan['molecule']['residue'] == 'TRC'
    assert plan['molecule']['beads'] == 2
    assert plan['solvents'] == ['water', 'octanol']
    assert plan['lambdas'] == list(transfer_mdp.LAMBDA_WINDOWS)
    assert plan['mdp_profiles'] == {'minimization': 'transfer-minimization-v1',
                                    'equilibration': 'transfer-equilibration-v1',
                                    'production': 'transfer-production-v1'}
    assert (inputs / 'solute.itp').read_text() == TOPOLOGY
    assert (inputs / 'solute.gro').is_file()
    assert (inputs / 'octanol.gro').is_file()
    assert (inputs / 'min.mdp').is_file()
    for solvent in ('water', 'octanol'):
        for index in range(len(plan['lambdas'])):
            assert (inputs / f'windows/{solvent}/w{index:02d}/eq.mdp').is_file()
            assert (inputs / f'windows/{solvent}/w{index:02d}/prod.mdp').is_file()
    assert document['parameterization']['revision'] == 1
    assert document['stage_scripts']['Transfer windows']['name'] == 'transfer_simulation'
    assert document['transfer_plan'] == plan


def test_the_stage_contract_is_one_driver_over_both_solvents():
    plan, inputs, outputs = transfer.PROTOCOL.stage_contract({'run_type': 'transfer'})
    assert plan == (('Transfer windows', '01_simulate/run.sh'),)
    assert inputs['Transfer windows'][0] == '../../inputs/plan.json'
    assert 'water/w*/prod.gro' in outputs['Transfer windows']
    assert 'octanol/w*/prod.xvg' in outputs['Transfer windows']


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


def test_the_readiness_answer_names_every_check(tmp_path):
    name = store(tmp_path)
    answer = transfer.readiness({'run_type': 'transfer', 'parameterization': name})
    labels = [check['label'] for check in answer['checks']]
    assert 'Parameterization revision' in labels and 'Octanol model' in labels and 'Box' in labels
    assert answer['ready'] is (answer['blockers'] == [])


def test_the_octanol_count_travels_in_the_plan(tmp_path):
    name = store(tmp_path)
    plan = transfer.describe(name)['octanol_molecules']
    assert plan == 823


@pytest.mark.parametrize('settings', (
    {'transfer_lambdas': [0.0, 0.5]},            # does not end at 1
    {'transfer_lambdas': [0.1, 1.0]},            # does not start at 0
    {'transfer_production_ps': 0.0301},          # not a whole number of 20 fs steps
    {'transfer_box_nm': 2.0},                    # outside the advertised range
    {'mdrun_gpu': 1.5},                          # not a device index
    {'not_a_transfer_setting': 1},               # not in the vocabulary
))
def test_a_setting_the_run_cannot_use_is_refused(settings):
    with pytest.raises(ValueError):
        transfer.normalize_settings(settings)
