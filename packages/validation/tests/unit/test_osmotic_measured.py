"""The measured 308 K carbohydrate dataset: solute-name matching and interpolation without extrapolation."""

import pytest
from detergent_validation.analysis.validation import osmotic

HEADER = ('Solute,Molality m (mol/kg),Molarity c (mol/L),Osmotic Coeff (phi),Water Activity (aw),'
          'Vapor Pressure p (kPa),Osmotic Pressure Pi (MPa),Osmotic Pressure Pi (bar)\n')


def _dataset(tmp_path, rows):
    path = tmp_path / 'measured.csv'
    path.write_text(HEADER + ''.join(rows))
    return path


def test_solute_labels_drop_stereo_prefixes_and_hydration():
    assert osmotic.solute_key('D(+)-Glucose') == 'glucose'
    assert osmotic.solute_key('D(-)-Sorbitol') == 'sorbitol'
    assert osmotic.solute_key('L(+)-Arabinose') == 'arabinose'
    assert osmotic.solute_key('Maltose monohydrate') == 'maltose'
    assert osmotic.solute_key('Raffinose pentahydrate') == 'raffinose'
    assert osmotic.solute_key('Sucrose') == 'sucrose'


def test_load_reads_pressure_bar_and_interpolates_between_rows(tmp_path):
    path = _dataset(tmp_path, [
        'D(+)-Glucose,0.5,0.5,1.0,0.99,5.6,1.0,10.0\n',
        'D(+)-Glucose,1.0,0.9,1.0,0.98,5.5,2.0,20.0\n',
    ])
    series = osmotic.load_measured(path)

    assert osmotic.measured_pressure(series, 'Glucose', 0.5) == {'pressure_bar': 10.0, 'interpolated': False}
    assert osmotic.measured_pressure(series, 'Glucose', 0.75) == {'pressure_bar': 15.0, 'interpolated': True}
    assert osmotic.measured_pressure(series, 'Glucose', 1.0) == {'pressure_bar': 20.0, 'interpolated': False}


def test_above_the_measured_span_is_extrapolated_and_below_it_is_absent(tmp_path):
    path = _dataset(tmp_path, ['Sucrose,0.5,0.5,1.0,0.99,5.6,1.0,10.0\n',
                               'Sucrose,1.0,0.9,1.0,0.98,5.5,2.0,20.0\n'])
    series = osmotic.load_measured(path)

    assert osmotic.measured_pressure(series, 'Sucrose', 1.5) == {
        'pressure_bar': 30.0, 'interpolated': False, 'extrapolated': True}
    assert osmotic.measured_pressure(series, 'Sucrose', 0.4) is None
    assert osmotic.measured_pressure(series, 'Trehalose', 0.5) is None


def test_a_missing_dataset_is_empty_and_a_malformed_row_is_refused(tmp_path):
    assert osmotic.load_measured(tmp_path / 'absent.csv') == {}

    bad = _dataset(tmp_path, ['Sucrose,not-a-number,0.5,1.0,0.99,5.6,1.0,10.0\n'])
    with pytest.raises(ValueError, match='malformed measured row'):
        osmotic.load_measured(bad)
