"""The pure log P pairing module: solute/protocol gates, sign convention, cartesian rows and the latest mark."""
import math

import pytest
from detergent_validation.analysis.runs import transfer_partition as partition

R = 8.314462618e-3
CUTOFFS = {'rlist': 1.35, 'rcoulomb': 1.1, 'rvdw': 1.1}
PROFILES = {'minimization': 'transfer-minimization-v1',
            'equilibration': 'transfer-equilibration-v4',
            'production': 'transfer-production-v4'}
SOFTCORE = {'sc_alpha': 0.5, 'sc_power': 1, 'sc_r_power': 6, 'sc_sigma': 0.3}


def own_solute(record='Maltose-mapping', revision=3, residue='MALT', topology='abc123',
               molecule_class='own'):
    return {'kind': 'own', 'record': record, 'revision': revision, 'residue': residue,
            'topology_sha256': topology, 'molecule_class': molecule_class,
            'reference': None, 'imported_id': None}


def make_run(run_id, *, solvent='water', solvation=None, uncertainty=None, molecule='Maltose',
             temperature=300.0, solute=None, lambdas=(0.0, 0.5, 1.0), softcore=None, cutoffs=None,
             profiles=None, box_nm=6.0, production_ps=20000.0, equilibration_ps=500.0,
             status='completed', run_type='transfer', schema=2,
             created='2026-12-01T00:00:00+08:00', ended_at=None, with_result=True):
    if solvation is None:
        solvation = -75.32 if solvent == 'water' else -100.95
    if uncertainty is None:
        uncertainty = 4.83 if solvent == 'water' else 2.45
    soft = dict(SOFTCORE)
    soft.update(softcore or {})
    cut = dict(CUTOFFS)
    cut.update(cutoffs or {})
    prof = dict(PROFILES)
    prof.update(profiles or {})
    solute = solute if solute is not None else own_solute()
    result = {'schema_version': schema, 'solvent': solvent, 'temperature_k': temperature,
              'solvation_kj_mol': solvation, 'uncertainty_kj_mol': uncertainty,
              'lambdas': list(lambdas), 'softcore': soft, 'cutoffs': cut, 'mdp_profiles': prof,
              'molecule_id': molecule, 'solute': solute}
    plan = {'schema_version': 2, 'molecule_id': molecule, 'solvent': solvent,
            'temperature_k': temperature, 'lambdas': list(lambdas), 'softcore': soft,
            'cutoffs': cut, 'mdp_profiles': prof, 'box_nm': box_nm,
            'production_ps': production_ps, 'equilibration_ps': equilibration_ps,
            'molecule': {'record': solute.get('record'), 'revision': solute.get('revision'),
                         'residue': solute.get('residue'), 'topology_sha256': solute.get('topology_sha256')}}
    return {'id': run_id, 'label': f'{molecule} thermodynamic integration in {solvent}',
            'created': created, 'ended_at': ended_at, 'run_type': run_type, 'status': status,
            'manifest': {'transfer_plan': plan}, 'result': result if with_result else None}


def test_solute_key_reads_plan_molecule_and_result_solute_identically():
    result = make_run('w1')['result']
    plan = make_run('w1')['manifest']['transfer_plan']
    assert partition.solute_key(result) == partition.solute_key(plan)
    assert partition.solute_key(result) == ('own', 'Maltose-mapping', 3, 'own', 'MALT', 'abc123')

    reference_result = dict(result, solute={
        'kind': 'reference', 'record': 'SUCR', 'revision': None, 'residue': 'SUC',
        'topology_sha256': 'ref999', 'molecule_class': 'sugars', 'reference': 'SUCR', 'imported_id': None})
    reference_plan = {'molecule': {
        'record': 'SUCR', 'revision': None, 'moleculetype': 'SUC', 'topology_sha256': 'ref999',
        'reference': {'molecule_class': 'sugars', 'entry': 'SUCR'}}}
    assert partition.solute_key(reference_result) == partition.solute_key(reference_plan)
    assert partition.solute_key(reference_result) == ('reference', 'SUCR', None, 'sugars', 'SUC', 'ref999')

    imported_result = dict(result, solute={
        'kind': 'imported', 'record': 'imp-1', 'revision': None, 'residue': 'MALT',
        'topology_sha256': 'imp777', 'molecule_class': 'imported', 'reference': None, 'imported_id': 'imp-1'})
    assert partition.solute_key(imported_result) == ('imported', 'imp-1', None, 'imported', 'MALT', 'imp777')


def test_ordered_pair_sign_convention_and_uncertainty():
    water = make_run('w1', solvent='water', solvation=-75.32, uncertainty=4.83)
    octanol = make_run('o1', solvent='octanol', solvation=-100.95, uncertainty=2.45)

    row = partition.pair_row(water, octanol)
    assert row['dG_kj_mol'] == pytest.approx(-25.63)
    assert row['uncertainty_kj_mol'] == pytest.approx(math.hypot(4.83, 2.45))
    expected_logp = 25.63 / (2.303 * R * 300.0)
    assert row['logp'] == pytest.approx(expected_logp)
    assert row['logp'] > 0, 'water -> octanol with octanol preferred gives a positive log P'
    assert row['solvents'] == {'from': 'water', 'to': 'octanol'}
    assert row['temperature_k'] == 300.0
    assert row['sign_convention'] == partition.SIGN_CONVENTION
    assert row['runs']['from'] == {
        'id': 'w1', 'label': 'Maltose thermodynamic integration in water', 'solvent': 'water',
        'solvation_kj_mol': -75.32, 'uncertainty_kj_mol': 4.83, 'box_nm': 6.0,
        'production_ps': 20000.0, 'equilibration_ps': 500.0}
    assert row['runs']['to']['id'] == 'o1' and row['runs']['to']['solvent'] == 'octanol'
    assert row['solute']['kind'] == 'own' and row['solute']['revision'] == 3
    assert row['protocol']['lambdas'] == [0.0, 0.5, 1.0]
    assert row['protocol']['sc_sigma'] == 0.3
    assert row['protocol']['mdp_profiles'] == PROFILES

    reverse = partition.pair_row(octanol, water)
    assert reverse['dG_kj_mol'] == pytest.approx(25.63)
    assert reverse['logp'] == pytest.approx(-expected_logp)
    assert reverse['solvents'] == {'from': 'octanol', 'to': 'water'}


def test_a_pair_requires_the_same_molecule_solute_temperature_and_protocol():
    water = make_run('w1', solvent='water')
    octanol = make_run('o1', solvent='octanol')
    assert partition.compatible(water, octanol)

    mutations = {
        'molecule': lambda run: run['result'].update(molecule_id='Other'),
        'solute revision': lambda run: run['result']['solute'].update(revision=4),
        'solute topology': lambda run: run['result']['solute'].update(topology_sha256='different'),
        'solute residue': lambda run: run['result']['solute'].update(residue='OTHER'),
        'solute record': lambda run: run['result']['solute'].update(record='Other-mapping'),
        'temperature': lambda run: run['result'].update(temperature_k=310.0),
        'lambda list': lambda run: run['result'].update(lambdas=[0.0, 0.25, 1.0]),
        'sc_alpha': lambda run: run['result']['softcore'].update(sc_alpha=1.0),
        'sc_power': lambda run: run['result']['softcore'].update(sc_power=2),
        'sc_r_power': lambda run: run['result']['softcore'].update(sc_r_power=48),
        'sc_sigma': lambda run: run['result']['softcore'].update(sc_sigma=0.4),
        'cutoff': lambda run: run['result']['cutoffs'].update(rvdw=1.2),
        'profile version': lambda run: run['result']['mdp_profiles'].update(
            production='transfer-production-v3'),
        'missing profiles': lambda run: run['result'].pop('mdp_profiles'),
    }
    for label, mutate in mutations.items():
        other = make_run('o-mutated', solvent='octanol')
        mutate(other)
        assert not partition.compatible(water, other), label


def test_recorded_coupling_differs_only_when_both_sides_record_it():
    water = make_run('w1', solvent='water')
    water['result']['coupling'] = {'couple_intramol': 'yes'}
    same = make_run('o-same', solvent='octanol')
    same['result']['coupling'] = {'couple_intramol': 'yes'}
    assert partition.compatible(water, same)
    different = make_run('o-different', solvent='octanol')
    different['result']['coupling'] = {'couple_intramol': 'no'}
    assert not partition.compatible(water, different)
    silent = make_run('o-silent', solvent='octanol')
    assert partition.compatible(water, silent), 'one side recording it is not a mismatch'


def test_sc_sigma_gates_only_when_both_reports_carry_it():
    water = make_run('w1', solvent='water')
    other = make_run('o1', solvent='octanol')
    del other['result']['softcore']['sc_sigma']
    assert partition.compatible(water, other)


def test_box_and_durations_are_not_gates_but_are_shown_on_each_side():
    water = make_run('w1', solvent='water', box_nm=6.0, production_ps=20000.0, equilibration_ps=500.0,
                     created='2026-01-01T00:00:00+08:00')
    octanol = make_run('o1', solvent='octanol', box_nm=8.0, production_ps=25000.0, equilibration_ps=1000.0,
                       created='2026-12-01T00:00:00+08:00')
    assert partition.compatible(water, octanol)
    row = partition.pair_row(water, octanol)
    assert row['runs']['from']['box_nm'] == 6.0
    assert row['runs']['to']['box_nm'] == 8.0
    assert row['runs']['from']['production_ps'] == 20000.0
    assert row['runs']['to']['production_ps'] == 25000.0
    assert row['runs']['from']['equilibration_ps'] == 500.0
    assert row['runs']['to']['equilibration_ps'] == 1000.0


def test_all_compatible_pairings_are_rows_with_one_latest():
    runs = [
        make_run('w-old', solvent='water', created='2026-11-01T00:00:00+08:00'),
        make_run('w-new', solvent='water', created='2026-11-03T00:00:00+08:00'),
        make_run('o-old', solvent='octanol', created='2026-11-02T00:00:00+08:00'),
        make_run('o-new', solvent='octanol', created='2026-11-04T00:00:00+08:00'),
        # Incompatible: another revision and another molecule never pair.
        make_run('o-other-revision', solvent='octanol', created='2026-11-05T00:00:00+08:00',
                 solute=own_solute(revision=9)),
        make_run('o-other-molecule', solvent='octanol', molecule='SUCR', created='2026-11-05T00:00:00+08:00'),
        # Excluded: not completed, wrong kind, legacy schema, or no report.
        make_run('w-running', solvent='water', status='running', created='2026-12-01T00:00:00+08:00'),
        make_run('w-failed', solvent='water', status='failed'),
        make_run('w-cg', solvent='water', run_type='cg'),
        make_run('w-legacy', solvent='water', schema=1),
        make_run('w-no-result', solvent='water', with_result=False),
    ]
    table = partition.partition_table(runs, solvent_from='water', solvent_to='octanol')
    pairs = {(row['runs']['from']['id'], row['runs']['to']['id']) for row in table['rows']}
    assert pairs == {('w-old', 'o-old'), ('w-old', 'o-new'), ('w-new', 'o-old'), ('w-new', 'o-new')}
    assert table['total'] == 4
    assert table['sign_convention'] == partition.SIGN_CONVENTION
    assert table['molecule_options'] == ['Maltose', 'SUCR']
    latest = [row for row in table['rows'] if row['latest']]
    assert len(latest) == 1
    assert (latest[0]['runs']['from']['id'], latest[0]['runs']['to']['id']) == ('w-new', 'o-new')
    assert table['rows'][0] is latest[0], 'rows are newest-first within the group'

    newest = partition.partition_table(runs, solvent_from='water', solvent_to='octanol', latest_only=True)
    assert newest['total'] == 1
    assert newest['rows'][0]['latest'] is True
    assert newest['rows'][0]['runs']['from']['id'] == 'w-new'
    assert newest['rows'][0]['runs']['to']['id'] == 'o-new'


def test_molecule_filter_narrows_rows_but_not_the_options():
    runs = [
        make_run('maltose-water', solvent='water', molecule='Maltose'),
        make_run('maltose-octanol', solvent='octanol', molecule='Maltose'),
        make_run('sucr-water', solvent='water', molecule='SUCR'),
        make_run('sucr-octanol', solvent='octanol', molecule='SUCR'),
        make_run('other-water', solvent='water', molecule='DDM'),
    ]
    everything = partition.partition_table(runs, solvent_from='water', solvent_to='octanol')
    assert everything['total'] == 2
    assert everything['molecule_options'] == ['DDM', 'Maltose', 'SUCR']

    filtered = partition.partition_table(runs, solvent_from='water', solvent_to='octanol', molecule='Maltose')
    assert filtered['total'] == 1
    assert filtered['rows'][0]['molecule'] == 'Maltose'
    assert filtered['molecule_options'] == ['DDM', 'Maltose', 'SUCR'], 'the filter does not hide other options'

    empty = partition.partition_table(runs, solvent_from='water', solvent_to='octanol', molecule='Unknown')
    assert empty['rows'] == [] and empty['total'] == 0
    assert empty['molecule_options'] == ['DDM', 'Maltose', 'SUCR']


def test_an_incompatible_pair_produces_no_row():
    water = make_run('w1', solvent='water')
    octanol = make_run('o1', solvent='octanol')
    octanol['result']['softcore']['sc_alpha'] = 1.0
    table = partition.partition_table([water, octanol], solvent_from='water', solvent_to='octanol')
    assert table['rows'] == [] and table['total'] == 0
