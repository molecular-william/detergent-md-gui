"""The small-multiples figure: one subplot per selected series, shared axes, distinct colours."""
import pytest
from detergent_validation.web import osmotic_figures


def _series(run_id, label, molecule, conditions, *, expected):
    return {
        'run_id': run_id, 'label': label, 'molecule_id': molecule,
        'solute_model': {'kind': 'm3_reference', 'label': label},
        'status': 'completed', 'temperature_k': 308.15, 'production_ps': 500000.0,
        'equilibration_ps': 10000.0, 'output_interval_ps': 10.0,
        'conditions': conditions, 'expected_molalities': expected,
        'n_conditions': len(conditions), 'n_measured': sum(1 for c in conditions if c.get('measured')),
        'warnings': [],
    }


def _measured(molality, pressure, error=0.5):
    return {'molality': molality, 'molality_requested': molality,
            'measured': {'pressure_bar': pressure, 'pressure_error_bar': error},
            'reference': None, 'ratio': None}


def test_one_axis_per_selected_series(monkeypatch):
    figures = []
    monkeypatch.setattr(osmotic_figures, '_save', lambda figure: figures.append(figure) or b'png')
    rows = [
        _series('A', 'Lactose · M3 reference', 'Lactose', [_measured(0.5, 13.5)], expected=[0.5]),
        _series('B', 'Lactose · imported fit', 'Lactose', [_measured(0.5, 15.0)], expected=[0.5]),
        _series('C', 'Glucose · M3 reference', 'Glucose', [_measured(0.5, 12.8)], expected=[0.5]),
    ]
    png = osmotic_figures.render(rows, measured_series={})
    assert png == b'png'
    assert len(figures) == 1
    figure = figures[0]
    assert len(figure.axes) == 3
    assert [axis.get_title(loc='left').replace('\n', ' ') for axis in figure.axes] == [
        'Lactose · M3 reference', 'Lactose · imported fit', 'Glucose · M3 reference']


def test_each_series_has_its_own_colour(monkeypatch):
    figures = []
    monkeypatch.setattr(osmotic_figures, '_save', lambda figure: figures.append(figure) or b'png')
    rows = [
        _series('A', 'A', 'Lactose', [_measured(0.5, 13.5)], expected=[0.5]),
        _series('B', 'B', 'Lactose', [_measured(0.5, 15.5)], expected=[0.5]),
    ]
    osmotic_figures.render(rows, measured_series={})
    colours = []
    for axis in figures[0].axes:
        simulated = [line for line in axis.get_lines()
                     if line.get_marker() == 'o' and line.get_color() != osmotic_figures.MEASURED_COLOUR]
        assert simulated, 'a simulated marker line must exist'
        colours.append(simulated[0].get_color())
    assert colours[0] != colours[1]


def test_the_extrapolated_measured_segment_is_dotted(monkeypatch):
    figures = []
    monkeypatch.setattr(osmotic_figures, '_save', lambda figure: figures.append(figure) or b'png')
    row = _series('A', 'Lactose · M3 reference', 'Lactose', [_measured(1.0, 27.3)], expected=[1.0])
    osmotic_figures.render([row], measured_series={
        'lactose': [(0.1, 2.7), (0.5, 13.5), (0.6433, 17.4)]})
    axis = figures[0].axes[0]
    dotted = [line for line in axis.get_lines() if line.get_linestyle() == ':']
    assert dotted, 'the measured curve above the highest measured row must be dotted'


def test_missing_conditions_are_not_joined_across_a_gap(monkeypatch):
    figures = []
    monkeypatch.setattr(osmotic_figures, '_save', lambda figure: figures.append(figure) or b'png')
    conditions = [
        _measured(0.5, 13.5),
        {'molality': 1.0, 'molality_requested': 1.0, 'measured': None, 'reference': None, 'ratio': None},
        _measured(1.5, 40.0),
    ]
    row = _series('A', 'Lactose · M3 reference', 'Lactose', conditions, expected=[0.5, 1.0, 1.5])
    osmotic_figures.render([row], measured_series={})
    axis = figures[0].axes[0]
    simulated_lines = [line for line in axis.get_lines()
                       if line.get_linestyle() not in ('None', 'none', '')
                       and line.get_color() != osmotic_figures.MEASURED_COLOUR]
    assert all(len(line.get_xdata()) < 2 or 0.5 not in list(line.get_xdata())
               or 1.5 not in list(line.get_xdata()) for line in simulated_lines)


def test_no_measured_dataset_is_still_a_panel(monkeypatch):
    figures = []
    monkeypatch.setattr(osmotic_figures, '_save', lambda figure: figures.append(figure) or b'png')
    row = _series('A', 'Maltose · prepared', 'Maltose', [_measured(0.5, 13.5)], expected=[0.5])
    osmotic_figures.render([row], measured_series={})
    axis = figures[0].axes[0]
    assert len(axis.get_lines()) >= 1, 'the simulated point is still drawn'


def test_more_than_the_cap_is_refused(monkeypatch):
    rows = [_series(str(index), f'S{index}', 'Lactose', [], expected=[]) for index in range(13)]
    with pytest.raises(ValueError, match='at most'):
        osmotic_figures.render(rows, measured_series={})
