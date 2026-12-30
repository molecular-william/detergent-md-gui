"""The transfer report: BAR parsing, the single-solvent sign convention, and what a missing window does.

A fixture of `gmx bar`'s own output, captured from the repository's GROMACS (2026.3) over a real 19-window run.
"""
import json

import pytest
from detergent_validation.analysis.runs import transfer_free_energy

BAR_OUTPUT = """
Final results in kJ/mol:

point      0 -      1,   DG  0.96 +/-  0.01
point      1 -      2,   DG  0.93 +/-  0.02

total      0 -      2,   DG  1.89 +/-  0.03
"""


def _bar(value=75.32, uncertainty=4.83, steps=2):
    return {'value_kj_mol': value, 'uncertainty_kj_mol': uncertainty,
            'windows': [{'from': index, 'to': index + 1, 'value_kj_mol': 0.9, 'uncertainty_kj_mol': 0.01}
                        for index in range(steps)]}


def _plan(solvent='water', *, lambdas=(0.0, 1.0), **overrides):
    plan = {'schema_version': 2, 'solvent': solvent, 'molecule_id': 'Maltose',
            'temperature_k': 300.0, 'lambdas': list(lambdas),
            'molecule': {'record': 'Maltose-mapping', 'revision': 3, 'residue': 'MALT',
                         'topology_sha256': 'abc123', 'coordinates_sha256': {'mapped.gro': 'def456'}},
            'softcore': {'sc_alpha': 0.5, 'sc_power': 1, 'sc_r_power': 6, 'sc_sigma': 0.3},
            'cutoffs': {'rlist': 1.35, 'rcoulomb': 1.1, 'rvdw': 1.1},
            'mdp_profiles': {'minimization': 'transfer-minimization-v1',
                             'equilibration': 'transfer-equilibration-v4',
                             'production': 'transfer-production-v4'}}
    plan.update(overrides)
    return plan


def _windows(stage, solvent='water', count=2):
    for index in range(count):
        directory = stage / solvent / f'w{index:02d}'
        directory.mkdir(parents=True, exist_ok=True)
        (directory / transfer_free_energy.DHDL).write_text('dhdl\n')


def test_bar_parses_the_total_and_its_steps():
    parsed = transfer_free_energy.parse_bar(BAR_OUTPUT)
    assert parsed['value_kj_mol'] == pytest.approx(1.89)
    assert parsed['uncertainty_kj_mol'] == pytest.approx(0.03)
    assert len(parsed['windows']) == 2


def test_bar_output_without_a_total_is_refused():
    with pytest.raises(ValueError, match='no total'):
        transfer_free_energy.parse_bar('nothing useful here')


def test_the_solvation_report_keeps_the_sign_convention_and_is_scalar():
    """W_decouple is positive and F_solv = -W; one solvent's report has no transfer number."""
    report = transfer_free_energy.solvation_report(
        {'value_kj_mol': 75.32, 'uncertainty_kj_mol': 4.83}, solvent='water', temperature_k=300.0)
    assert report['schema_version'] == 2
    assert report['solvent'] == 'water'
    assert report['decoupling_work_kj_mol'] == pytest.approx(75.32)
    assert report['solvation_kj_mol'] == pytest.approx(-75.32)
    assert report['uncertainty_kj_mol'] == pytest.approx(4.83)
    assert report['sign_convention'] == 'F_solv = -W_decouple'
    assert 'transfer_kj_mol' not in report and 'logp' not in report


def test_temperature_must_be_positive():
    with pytest.raises(ValueError, match='temperature must be positive'):
        transfer_free_energy.solvation_report(
            {'value_kj_mol': 1.0, 'uncertainty_kj_mol': 0.1}, solvent='water', temperature_k=0.0)


def test_a_stage_without_its_plan_is_refused(tmp_path):
    with pytest.raises(ValueError, match='no window plan'):
        transfer_free_energy.measure(tmp_path)


@pytest.mark.parametrize('plan', [
    {'solvents': ['water', 'octanol'], 'lambdas': [0.0, 1.0]},
    {'lambdas': [0.0, 1.0]},
])
def test_a_legacy_two_solvent_plan_is_refused_by_name(tmp_path, plan):
    (tmp_path / transfer_free_energy.PLAN).write_text(json.dumps(plan))
    with pytest.raises(ValueError, match='legacy two-solvent plan'):
        transfer_free_energy.measure(tmp_path)


def test_a_one_item_solvents_plan_is_read_for_the_old_writer(tmp_path, monkeypatch):
    # A plan naming both solvents is refused; the single-item legacy list is the cheap reader tolerance.
    (tmp_path / transfer_free_energy.PLAN).write_text(
        json.dumps({'solvents': ['octanol'], 'lambdas': [0.0, 1.0], 'temperature_k': 300.0}))
    _windows(tmp_path, 'octanol')
    monkeypatch.setattr(transfer_free_energy, '_bar', lambda paths, temperature, executable: _bar())
    report = transfer_free_energy.measure(tmp_path, executable='fixture-gmx')
    assert report['solvent'] == 'octanol'
    assert report['solvation_kj_mol'] == pytest.approx(-75.32)


def test_missing_window_dhdl_names_the_solvent_and_count(tmp_path):
    (tmp_path / transfer_free_energy.PLAN).write_text(json.dumps(_plan(lambdas=(0.0, 0.5, 1.0))))
    with pytest.raises(ValueError, match='water: 3 window dhdl files are missing'):
        transfer_free_energy.measure(tmp_path, executable='fixture-gmx')


def test_measure_publishes_one_solvent_schema_2_report(tmp_path, monkeypatch):
    (tmp_path / transfer_free_energy.PLAN).write_text(json.dumps(_plan()))
    _windows(tmp_path)
    calls = []

    def fake_bar(paths, temperature, executable):
        calls.append((list(paths), temperature, executable))
        return _bar()

    monkeypatch.setattr(transfer_free_energy, '_bar', fake_bar)
    report = transfer_free_energy.measure(tmp_path, executable='fixture-gmx')

    assert len(calls) == 1, 'BAR runs once for the one solvent, never per solvent'
    assert calls[0][1] == 300.0
    assert report['schema_version'] == 2
    assert report['solvent'] == 'water'
    assert report['solvation_kj_mol'] == pytest.approx(-75.32)
    assert report['uncertainty_kj_mol'] == pytest.approx(4.83)
    assert 'transfer_kj_mol' not in report and 'logp' not in report
    assert report['lambdas'] == [0.0, 1.0]
    assert report['softcore']['sc_alpha'] == 0.5
    assert report['cutoffs'] == {'rlist': 1.35, 'rcoulomb': 1.1, 'rvdw': 1.1}
    assert report['mdp_profiles']['production'] == 'transfer-production-v4'
    assert report['molecule_id'] == 'Maltose'
    assert report['solute'] == {'kind': 'own', 'record': 'Maltose-mapping', 'revision': 3,
                                'molecule_class': 'own', 'residue': 'MALT',
                                'topology_sha256': 'abc123', 'reference': None, 'imported_id': None}
    assert report['windows_measured'] == 2
    assert len(report['window_steps']) == 2
    assert report['plan'] == str(tmp_path / transfer_free_energy.PLAN)
    assert report['sign_convention'] == 'F_solv = -W_decouple'
    written = json.loads((tmp_path / transfer_free_energy.REPORT).read_text())
    assert written == report


def test_measure_records_a_reference_solute_identity(tmp_path, monkeypatch):
    plan = _plan(molecule={'record': 'SUCR', 'revision': None, 'moleculetype': 'SUC', 'topology_sha256': 'ref999',
                           'reference': {'molecule_class': 'sugars', 'entry': 'SUCR',
                                         'source': 'references/martini_v3.0.0_sugars_v2.itp'},
                           'coordinates_sha256': {}})
    (tmp_path / transfer_free_energy.PLAN).write_text(json.dumps(plan))
    _windows(tmp_path)
    monkeypatch.setattr(transfer_free_energy, '_bar', lambda paths, temperature, executable: _bar())
    report = transfer_free_energy.measure(tmp_path, executable='fixture-gmx')
    assert report['solute']['kind'] == 'reference'
    assert report['solute']['record'] == 'SUCR'
    assert report['solute']['revision'] is None
    assert report['solute']['molecule_class'] == 'sugars'
    assert report['solute']['residue'] == 'SUC'
    assert report['solute']['reference'] == 'SUCR'


def test_measure_records_an_imported_solute_identity(tmp_path, monkeypatch):
    plan = _plan(molecule={'record': 'imported-001', 'revision': None, 'residue': 'MALT',
                           'topology_sha256': 'imp777', 'imported_id': 'imported-001',
                           'imported_name': 'Imported Maltose', 'coordinates_sha256': {}})
    (tmp_path / transfer_free_energy.PLAN).write_text(json.dumps(plan))
    _windows(tmp_path)
    monkeypatch.setattr(transfer_free_energy, '_bar', lambda paths, temperature, executable: _bar())
    report = transfer_free_energy.measure(tmp_path, executable='fixture-gmx')
    assert report['solute']['kind'] == 'imported'
    assert report['solute']['molecule_class'] == 'imported'
    assert report['solute']['imported_id'] == 'imported-001'
