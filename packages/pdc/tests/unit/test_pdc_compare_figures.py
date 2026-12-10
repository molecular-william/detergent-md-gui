"""The ensemble grouping and the matplotlib producer behind the Compare runs figures.

The row contract is pinned by `test_pdc_compare.py`; this file owns the two things the figures add: a seed family is
one entry (mean ± sample SD, never one line per replica) and every chart kind comes back as a real PNG. The numbers
are hand-built published records, because the producer reads the compare rows and nothing else: no trajectory, no
GROMACS, no workspace.
"""
from __future__ import annotations

import pytest
from detergent_pdc import palettes
from detergent_pdc.web import compare, compare_figures

SEED_LABELS = {'seed-1': '20261201', 'seed-2': '20261203'}


def manifest(detergent='DDM'):
    return {'protein': 'workspace/dashboard/proteins/2ydo.pdb',
            'settings': {'detergent_model': {'residue': detergent}, 'aggregation_number': 192,
                         'contact_nm': 0.6, 'tail_beads': ['TAIL1', 'TAIL2']}}


def structure(offset=0.0, rmax=2.0):
    """One published `pdc-structure` record in the shape the producer writes."""
    return {
        'leg': {'name': 'CG assessment MD', 'stage_directory': '06_assessment'},
        'sampling': {'frames_sampled': 393},
        'thresholds': {'contact_nm': 0.6, 'water_cutoff_nm': 0.6, 'rdf_bin_nm': 0.05, 'rdf_rmax_nm': rmax},
        'contacts': {'groups': [
            {'first': 'protein', 'second': 'head', 'unit': 'molecules', 'mean': 27.6 + offset, 'sem': 1.0},
            {'first': 'protein', 'second': 'tail', 'unit': 'molecules', 'mean': 30.9 + offset, 'sem': 1.1},
            {'first': 'water', 'second': 'head', 'unit': 'bead pairs', 'mean': 2160.6 + offset, 'sem': 20.0},
            {'first': 'water', 'second': 'tail', 'unit': 'bead pairs', 'mean': 458.0 + offset, 'sem': 10.0},
        ]},
        'rdf': [
            {'first': 'protein', 'second': 'head', 'first_label': 'receptor COM', 'second_label': 'head COM',
             'r_nm': [0.0, 0.5, 1.0, 1.5, 2.0], 'g': [0.0, 1.0 + offset, 2.0, 2.2, 2.1]},
            {'first': 'protein', 'second': 'tail', 'first_label': 'receptor COM', 'second_label': 'tail',
             'r_nm': [0.0, 0.5, 1.0, 1.5, 2.0], 'g': [0.0, 0.4, 0.9, 1.2, 1.1]},
        ],
        'sasa': {'hydrophilic': {'mean': 75.7 + offset, 'sem': 0.5},
                 'hydrophobic': {'mean': 41.4, 'sem': 1.0}},
        'shape_nm': {'rg': {'mean': 4.73 + offset / 10, 'sem': 0.15},
                     'asphericity_nm2': {'mean': 16.7, 'sem': 1.3},
                     'relative_shape_anisotropy': {'mean': 0.27 + offset / 100, 'sem': 0.03}},
        'aggregation': {'largest_mean': 43.0, 'cluster_count_mean': 13.8, 'free_mean': 80.0},
    }


def energy(total=-300.0):
    """The three measured pairs: the protein–detergent total, its LJ/Coulomb split and the other two totals."""
    return {'pairs': [
        {'first': 'protein', 'second': 'detergent', 'label': 'Receptor – detergent',
         'lj_sr_mean_kj_mol': total - 100.0, 'lj_sr_sem_kj_mol': 2.0,
         'coul_sr_mean_kj_mol': 100.0, 'coul_sr_sem_kj_mol': 1.0,
         'total_mean_kj_mol': total, 'total_sem_kj_mol': 2.0},
        {'first': 'protein', 'second': 'water', 'label': 'Receptor – water',
         'lj_sr_mean_kj_mol': 10.0, 'coul_sr_mean_kj_mol': 5.0, 'total_mean_kj_mol': 15.0},
        {'first': 'protein', 'second': 'protein', 'label': 'Receptor only',
         'lj_sr_mean_kj_mol': -50.0, 'coul_sr_mean_kj_mol': -25.0, 'total_mean_kj_mol': -75.0},
    ]}


def run(run_id, offset=0.0, detergent='DDM', total=-300.0, seed=None, label=None):
    return compare.row(run_id, label or f'{run_id} label', manifest(detergent), None, structure(offset),
                       '0001-20260101', energy(total), '0002-20260101', seed_run_id=seed)


def selected_runs():
    """Two DDM seed families and one OG run: the selection the figures are rendered from."""
    return [run('r1', 0.0, seed='seed-1', label='DDM seed 10ns r1'),
            run('r2', 2.0, total=-320.0, seed='seed-1', label='DDM seed 10ns r2'),
            run('r3', 1.0, seed='seed-2', label='DDM seed 20ns r1'),
            run('og', 1.0, detergent='OG', total=-200.0, label='OG run')]


def selected_groups():
    return compare.groups(selected_runs(), SEED_LABELS)


# ---------------------------------------------------------------------------------------------------- ensemble grouping


def test_replicas_of_one_seed_are_one_ensemble_labelled_by_its_detergent_and_seed():
    groups = selected_groups()

    assert [group['key'] for group in groups] == ['seed:seed-1', 'seed:seed-2', 'run:og']
    first = groups[0]
    assert first['seed_run_id'] == 'seed-1' and first['detergent'] == 'DDM'
    assert first['member_ids'] == ['r1', 'r2'] and first['n'] == 2
    assert first['label'] == 'DDM · seed 20261201'
    assert groups[2]['seed_run_id'] is None and groups[2]['label'] == 'OG run', 'a run without a seed is an entry of one'


def test_a_seed_without_a_label_in_the_route_falls_back_to_its_id():
    groups = compare.groups(selected_runs())

    assert groups[0]['label'] == 'DDM · seed seed-1'


def test_groups_follow_the_first_member_selection_order_and_only_list_selected_runs():
    rows = [run('og', 1.0, detergent='OG', total=-200.0), run('r1', 0.0, seed='seed-1'),
            run('r2', 2.0, seed='seed-1'), run('r3', 1.0, seed='seed-2')]

    groups = compare.groups(rows, SEED_LABELS)

    assert [group['key'] for group in groups] == ['run:og', 'seed:seed-1', 'seed:seed-2']
    assert groups[1]['member_ids'] == ['r1', 'r2']
    single = compare.groups([run('r1', seed='seed-1')], SEED_LABELS)
    assert single[0]['n'] == 1 and single[0]['member_ids'] == ['r1'], 'an unselected replica is not pulled in'


# -------------------------------------------------------------------------------------------------------- the aggregation


def test_the_average_is_the_mean_and_the_spread_is_the_sample_standard_deviation():
    assert compare.mean_sd([1.0, 2.0, 3.0]) == {'mean': 2.0, 'sd': 1.0, 'n': 3}
    assert compare.mean_sd([2.0, 4.0]) == {'mean': 3.0, 'sd': pytest.approx(1.4142135623730951), 'n': 2}


def test_one_value_has_no_sd_rather_than_a_fabricated_zero():
    summary = compare.mean_sd([4.5])

    assert summary == {'mean': 4.5, 'sd': None, 'n': 1}
    assert compare.mean_sd([]) == {'mean': None, 'sd': None, 'n': 0}
    assert compare.mean_sd([None, float('nan'), True]) == {'mean': None, 'sd': None, 'n': 0}, (
        'a boolean and a non-finite number are not measurements')


# ----------------------------------------------------------------------------------------------------- the producer


@pytest.mark.parametrize('chart', compare_figures.CHART_KINDS)
def test_each_chart_kind_returns_a_non_trivial_png(chart):
    png = compare_figures.render(chart, selected_runs(), selected_groups(),
                                 measured={'seed:seed-1': 40.0, 'run:og': 55.0})

    assert isinstance(png, bytes)
    assert png.startswith(b'\x89PNG\r\n\x1a\n'), 'the route answers image/png, so the magic has to be PNG'
    assert len(png) > 4000, 'a figure with axes and a legend is not a blank canvas'


def test_the_same_selection_renders_the_same_bytes():
    """A figure is derived, not sampled: no clock, no random state and no file written between two requests."""
    first = compare_figures.render('contacts', selected_runs(), selected_groups())
    second = compare_figures.render('contacts', selected_runs(), selected_groups())

    assert first == second


def test_the_colour_book_is_keyed_by_detergent_and_the_labels_name_the_detergent_only():
    assert compare_figures.colour_for('DDM') == palettes.DETERGENT_COLOURS['DDM']
    assert compare_figures.colour_for('OG') == palettes.DETERGENT_COLOURS['OG']
    assert compare_figures.colour_for('unlisted') == palettes.OTHER

    groups = selected_groups()
    assert [compare_figures.colour_for(group['detergent']) for group in groups] == [
        palettes.DETERGENT_COLOURS['DDM'], palettes.DETERGENT_COLOURS['DDM'], palettes.DETERGENT_COLOURS['OG']]
    # The run's and the seed's own names are long enough to overlap a neighbour: a legend entry and a tick name the
    # detergent, which is the quantity these figures compare.
    assert [compare_figures.legend_label(group) for group in groups] == ['DDM', 'DDM', 'OG']
    assert [compare_figures._tick(group) for group in groups] == ['DDM', 'DDM', 'OG']


def test_the_axis_text_is_black():
    """The PI asked for black axis text: grey sat a shade too light against the white canvas."""
    from matplotlib.colors import to_rgba

    figure = compare_figures._figure()
    axis = figure.subplots()
    compare_figures._axis(axis, title='Contacts', ylabel='kJ/mol', xlabel='r (nm)')

    ticks = axis.get_xticklabels() + axis.get_yticklabels()
    assert ticks, 'a frame with no tick label would pass every colour assertion below'
    assert {to_rgba(label.get_color()) for label in ticks} == {(0.0, 0.0, 0.0, 1.0)}
    assert to_rgba(axis.yaxis.label.get_color()) == (0.0, 0.0, 0.0, 1.0)
    assert to_rgba(axis.xaxis.label.get_color()) == (0.0, 0.0, 0.0, 1.0)


def test_the_energy_scatter_places_only_ensembles_with_a_typed_measured_value():
    points = compare_figures.energy_points(selected_runs(), selected_groups(),
                                           {'seed:seed-1': 40.0, 'run:og': 55.0})

    assert [point['key'] for point in points] == ['seed:seed-1', 'run:og']
    assert points[0]['x'] == pytest.approx(-310.0), 'the group mean of the two replicas'
    assert points[0]['y'] == 40.0
    assert compare_figures.energy_points(selected_runs(), selected_groups(),
                                         {'seed:seed-1': True, 'run:og': '55', 'nope': 2.0}) == []


def test_the_radial_figure_is_one_panel_per_ensemble_with_both_the_head_and_tail_curves():
    """The reader asked for subplots: each ensemble's panel draws its head and tail curves together."""
    figure = compare_figures._rdf(compare_figures._prepared(selected_runs(), selected_groups()))

    assert len(figure.axes) == 3, [group['key'] for group in selected_groups()]
    # `_axis` sets the left title, so the assertion reads the title it set.
    assert [axis.get_title(loc='left') for axis in figure.axes] == ['DDM', 'DDM', 'OG'], (
        'a panel names its detergent, not its run')
    for axis in figure.axes:
        labels = [line.get_label() for line in axis.lines]
        assert any(label.startswith('head') for label in labels), labels
        assert any(label.startswith('tail') for label in labels), labels


def test_the_shared_frame_reaches_the_tallest_curve_of_any_panel():
    """The panels share one frame, and the frame is the maximum over them, not one panel's extent.

    Live, OG's tail peaked at ~78 while the shared y stopped at the DDM panel's ~48, cutting every taller panel's
    curve off at the top.
    """
    tall = structure()
    tall['rdf'] = [{**curve, 'g': [value * 4 for value in curve['g']]} for curve in tall['rdf']]
    rows = [compare.row('ddm', 'DDM run', manifest('DDM'), None, structure(), '0001-20260101'),
            compare.row('og', 'OG run', manifest('OG'), None, tall, '0001-20260101')]

    figure = compare_figures._rdf(compare_figures._prepared(rows, compare.groups(rows)))

    limits = {axis.get_ylim() for axis in figure.axes}
    assert len(limits) == 1, f'one shared frame: {limits}'
    top = limits.pop()[1]
    assert top >= 4 * 2.2, f'the tallest curve (8.8) does not fit under {top}'
    assert top <= 4 * 2.2 * 1.10, f'the frame leaves more room than the 5% headroom: {top}'


def test_two_head_definitions_in_one_ensemble_are_separate_lines():
    """An older `head COM` record beside a newer `head (S2B)` one: each is drawn with its own members and label,
    because averaging the two would draw a measurement neither record made."""
    newer = structure()
    newer['rdf'][0]['second_label'] = 'head (S2B)'
    rows = [compare.row('r1', 'r1 label', manifest(), None, newer, '0001-20260101', seed_run_id='seed-1'),
            compare.row('r2', 'r2 label', manifest(), None, structure(), '0001-20260101', seed_run_id='seed-1')]

    figure = compare_figures._rdf(compare_figures._prepared(rows, compare.groups(rows)))

    labels = [line.get_label() for line in figure.axes[0].lines]
    assert labels.count('head (S2B)') == 1 and labels.count('head COM') == 1, labels


def test_the_distributions_are_one_plot_of_every_ensemble():
    """Every ensemble's Rg/anisotropy point sits on the same axes, not one subplot each."""
    figure = compare_figures._distributions(compare_figures._prepared(selected_runs(), selected_groups()))

    assert len(figure.axes) == 1
    # Three ensembles and no fourth panel: one errorbar container per ensemble, on the one axis.
    assert len(figure.axes[0].containers) == 3


def test_a_radial_selection_no_run_publishes_is_refused_in_words():
    record = {**structure(), 'rdf': []}
    rows = [compare.row('bare', 'bare run', manifest(), None, record, '0001-20260101')]

    with pytest.raises(ValueError, match='protein–head'):
        compare_figures.render('rdf', rows, compare.groups(rows))


def test_an_unknown_chart_is_refused():
    with pytest.raises(ValueError, match='chart must be one of'):
        compare_figures.render('bar-chart', selected_runs(), selected_groups())


def test_a_selection_with_no_published_record_still_gets_a_figure():
    rows = [compare.row('bare', 'bare run', {}, None, None, None)]
    groups = compare.groups(rows)

    png = compare_figures.render('contacts', rows, groups)

    assert png.startswith(b'\x89PNG\r\n\x1a\n')
