"""The transfer report: BAR parsing, the sign convention, and what a missing window does.

A fixture of `gmx bar`'s own output, captured from the repository's GROMACS (2026.3) over a real 19-window run.
"""
import pytest
from detergent_validation.analysis.runs import transfer_free_energy

BAR_OUTPUT = """
Final results in kJ/mol:

point      0 -      1,   DG  0.96 +/-  0.01
point      1 -      2,   DG  0.93 +/-  0.02

total      0 -      2,   DG  1.89 +/-  0.03
"""


def test_bar_parses_the_total_and_its_steps():
    parsed = transfer_free_energy.parse_bar(BAR_OUTPUT)
    assert parsed['value_kj_mol'] == pytest.approx(1.89)
    assert parsed['uncertainty_kj_mol'] == pytest.approx(0.03)
    assert len(parsed['windows']) == 2


def test_bar_output_without_a_total_is_refused():
    with pytest.raises(ValueError, match='no total'):
        transfer_free_energy.parse_bar('nothing useful here')


def test_the_transfer_free_energy_subtracts_solvation_not_decoupling_work():
    """W_decouple is positive and F_solv = -W, so transfer = W(water) - W(octanol)."""
    report = transfer_free_energy.transfer_report(
        water={'value_kj_mol': 75.32, 'uncertainty_kj_mol': 4.83},
        octanol={'value_kj_mol': 100.95, 'uncertainty_kj_mol': 2.45}, temperature_k=300.0)
    assert report['solvation_kj_mol'] == pytest.approx({'water': -75.32, 'octanol': -100.95})
    assert report['transfer_kj_mol'] == pytest.approx(-25.63)
    assert report['uncertainty_kj_mol'] == pytest.approx((4.83 ** 2 + 2.45 ** 2) ** 0.5)
    assert report['logp'] > 0


def test_a_stage_without_its_plan_is_refused(tmp_path):
    with pytest.raises(ValueError, match='no window plan'):
        transfer_free_energy.measure(tmp_path)
