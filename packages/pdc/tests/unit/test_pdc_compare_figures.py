"""The ensemble grouping and the matplotlib producer behind the Compare runs figures.

The row contract is pinned by `test_pdc_compare.py`; this file owns the two things the figures add: a seed family is
one entry (mean ± sample SD, never one line per replica) and every chart kind comes back as a real PNG. The numbers
are hand-built published records, because the producer reads the compare rows and nothing else: no trajectory, no
GROMACS, no workspace.
"""
from __future__ import annotations

import copy
import math

import numpy as np
import pytest
from detergent_pdc import palettes
from detergent_pdc.web import compare, compare_dynamics, compare_figures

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


# -------------------------------------------------------------------------------------- protein motion and convergence
#
# The two new charts read the full records the route passes beside its rows. These fixtures build records, never
# trajectories: every number is a published value the producer could have written.


def pca_block(atoms=6, components=8, seed=0, rotate=None):
    """One `pca` block as `dynamics.run` writes it, optionally rigidly rotated (row convention: `v @ rotate`)."""
    rng = np.random.default_rng(seed)
    fraction = np.asarray([0.4, 0.2, 0.12, 0.08, 0.06, 0.05, 0.04, 0.03])[:components]
    fraction = fraction / fraction.sum()
    reference = rng.normal(size=(atoms, 3))
    loadings = rng.normal(size=(components, 3 * atoms))
    if rotate is not None:
        reference = reference @ rotate
        loadings = (loadings.reshape(components, atoms, 3) @ rotate).reshape(components, 3 * atoms)
    return {'components': components, 'fraction': fraction.tolist(),
            'cumulative': np.cumsum(fraction).tolist(),
            'loadings': loadings.tolist(), 'reference_nm': reference.tolist()}


def mobility_block(reference, frames, seed=0):
    """One published `mobility` block as `dynamics.run` writes it: two molecules, one point per frame."""
    rng = np.random.default_rng(seed)
    base = np.asarray(reference, dtype=float).mean(axis=0)
    molecules = []
    for index in range(2):
        positions = base + rng.normal(scale=0.4, size=(frames, 3)) + np.asarray([index * 1.5, 0.0, 0.0])
        molecules.append({'name': f'M{index + 1}', 'index': index + 1, 'residue': 'DDM', 'bead': 'S2B',
                          'bead_type': 'SP4r',
                          'positions_nm': [[float(value) for value in row] for row in positions],
                          'mean_distance_nm': 0.5 + index, 'max_distance_nm': 0.8 + index,
                          'contact_share': 0.6 - index * 0.2})
    return {'seed': 11, 'available': 192, 'molecules': molecules,
            'definition': "the terminal head-group bead: the head bead farthest from the tail beads' centre",
            'alignment': 'positions relative to the reference backbone centroid'}


def dynamics_record(*, atoms=6, pca=None, times=None, values=None, rmsf=None, names_sha256=None,
                    protein_present=True):
    """One published `pdc-dynamics` record in the shape `dynamics.run` writes."""
    times = [0.0, 50.0, 100.0, 150.0] if times is None else list(times)
    values = [0.10, 0.20, 0.30, 0.40] if values is None else list(values)
    record = {'schema_version': 1, 'kind': 'pdc-dynamics',
              'leg': {'name': '06_replica', 'stage_directory': '06_replica'},
              'sampling': {'frames_sampled': len(times)},
              'subject': {'selection': 'protein backbone beads', 'backbone': 'name BB',
                          'atoms': atoms, 'residues': atoms,
                          'names_sha256': names_sha256 or f'digest-{atoms}'},
              'protein_present': protein_present}
    if protein_present:
        profile = list(rmsf) if rmsf is not None else [0.15] * atoms
        record['rmsd_nm'] = {'times_ns': list(times), 'values': list(values),
                             'mean': float(np.mean(values)), 'max': float(np.max(values))}
        record['rmsf_nm'] = {'values': profile, 'mean': float(np.mean(profile)),
                             'max': float(np.max(profile))}
        record['pca'] = pca_block(atoms) if pca is None else pca
        record['mobility'] = mobility_block(record['pca']['reference_nm'], len(times))
    return record


def attached(rows, dynamics, replica_indices=None):
    """Give the rows the trimmed `dynamics` block and `replica_index` the compare route's answer would carry.

    The figures read the full `dynamics` mapping; the trim is attached so the fixture mirrors the row contract the
    page receives, and a test that goes through `render` passes the same selection the route would.
    """
    for row in rows:
        record = dynamics.get(row['run'])
        row['replica_index'] = (replica_indices or {}).get(row['run'])
        if record is None:
            row['dynamics'] = None
            continue
        row['dynamics'] = {
            'attempt': '0003-20261210', 'published': True,
            'leg': {'name': '06_replica', 'stage': '06_replica'},
            'frames': len(record['rmsd_nm']['times_ns']), 'atoms': record['subject']['atoms'],
            'protein_present': record['protein_present'],
            'rmsd_nm': {'mean': record['rmsd_nm']['mean'], 'max': record['rmsd_nm']['max']},
            'rmsf_nm': {'mean': record['rmsf_nm']['mean'], 'max': record['rmsf_nm']['max']},
            'pca': ({'components': record['pca']['components'], 'fraction': record['pca']['fraction'],
                     'cumulative': record['pca']['cumulative']} if 'pca' in record else None),
            'mobility': ({'seed': record['mobility']['seed'], 'available': record['mobility']['available'],
                          'molecules': [{key: molecule[key] for key in
                                         ('name', 'bead', 'mean_distance_nm', 'max_distance_nm', 'contact_share')}
                                        for molecule in record['mobility']['molecules']]}
                         if 'mobility' in record else None)}
    return dynamics


def seeded(run_id, seed, *, label=None, replica_index=None, detergent='DDM'):
    """One selected run row in a seed family (or an entry of one when `seed` is None)."""
    row = compare.row(run_id, label or f'{run_id} label', manifest(detergent), None, structure(),
                      '0001-20260101', seed_run_id=seed)
    row['replica_index'] = replica_index
    return row


def motion_fixture():
    """Two ensembles of three members: A's members rise by 0.1, B's are flat."""
    rows = [seeded(f'a{index}', 'A') for index in range(1, 4)]
    rows += [seeded(f'b{index}', 'B') for index in range(1, 4)]
    dynamics = {
        'a1': dynamics_record(times=[0, 100, 200, 300], values=[0.10, 0.20, 0.30, 0.40]),
        'a2': dynamics_record(times=[0, 100, 200, 300], values=[0.20, 0.30, 0.40, 0.50]),
        'a3': dynamics_record(times=[0, 100, 200, 300], values=[0.30, 0.40, 0.50, 0.60]),
        'b1': dynamics_record(times=[0, 100, 200, 300], values=[0.10, 0.10, 0.10, 0.10]),
        'b2': dynamics_record(times=[0, 100, 200, 300], values=[0.20, 0.20, 0.20, 0.20]),
        'b3': dynamics_record(times=[0, 100, 200, 300], values=[0.30, 0.30, 0.30, 0.30]),
    }
    return rows, attached(rows, dynamics)


def convergence_rows(members=('c1', 'c2'), *, seed='S', detergent='DDM'):
    return [seeded(run_id, seed, label=f'{run_id} label', replica_index=index + 1, detergent=detergent)
            for index, run_id in enumerate(members)]


def figure_text(figure):
    """Every text the figure itself states: its footnotes (`figure.text`) and any axis caption."""
    return ' '.join(item.get_text() for item in figure.texts)


def rotation_matrix(angle):
    cosine, sine = math.cos(angle), math.sin(angle)
    return np.asarray([[cosine, -sine, 0.0], [sine, cosine, 0.0], [0.0, 0.0, 1.0]])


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
    rows = selected_runs()
    dynamics = attached(rows, {row['run']: dynamics_record(pca=pca_block(seed=index))
                               for index, row in enumerate(rows)})
    png = compare_figures.render(chart, rows, compare.groups(rows, SEED_LABELS),
                                 measured={'seed:seed-1': 40.0, 'run:og': 55.0}, dynamics=dynamics)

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
    prepared = compare_figures._prepared(selected_runs(), selected_groups())
    points = compare_figures._energy_points(prepared, compare_figures._measured(
        {'seed:seed-1': 40.0, 'run:og': 55.0}))

    assert [point['key'] for point in points] == ['seed:seed-1', 'run:og']
    assert points[0]['x'] == pytest.approx(-310.0), 'the group mean of the two replicas'
    assert points[0]['y'] == 40.0
    assert compare_figures._energy_points(prepared, compare_figures._measured(
        {'seed:seed-1': True, 'run:og': '55', 'nope': 2.0})) == []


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


# ----------------------------------------------------------------------------------------------------- protein motion


def test_the_motion_ensemble_is_the_mean_and_sample_sd_across_its_members():
    rows, dynamics = motion_fixture()

    series = compare_figures.motion_series(rows, compare.groups(rows), dynamics)

    assert series['grid'].size == compare_figures.MOTION_GRID_POINTS
    first = series['ensembles'][0]['rmsd']
    assert first['n'] == 3
    assert first['mean'][0] == pytest.approx(0.2), 'the mean of 0.10, 0.20 and 0.30 at t=0'
    assert first['sd'][0] == pytest.approx(0.1), 'the sample SD (ddof=1) across the three members'
    assert first['mean'][-1] == pytest.approx(0.5)
    assert first['sd'][-1] == pytest.approx(0.1)
    assert series['mismatched'] == [] and series['missing'] == []


def test_the_motion_lines_share_one_grid_over_the_window_every_series_covers():
    rows = [seeded('a1', 'A'), seeded('a2', 'A')]
    dynamics = {'a1': dynamics_record(times=[0, 50, 100], values=[0.1, 0.2, 0.3]),
                'a2': dynamics_record(times=[20, 60, 80], values=[0.4, 0.4, 0.4])}

    series = compare_figures.motion_series(rows, compare.groups(rows), dynamics)

    assert series['grid'][0] == pytest.approx(20.0), 'the later first sample of the two'
    assert series['grid'][-1] == pytest.approx(80.0), 'the earlier last sample of the two'
    expected = (float(np.interp(20.0, [0, 50, 100], [0.1, 0.2, 0.3])) + 0.4) / 2
    assert series['ensembles'][0]['rmsd']['mean'][0] == pytest.approx(expected)


def test_disjoint_windows_fall_back_to_the_first_series_own_times():
    rows = [seeded('a1', 'A'), seeded('a2', 'A')]
    dynamics = {'a1': dynamics_record(times=[0, 100], values=[0.1, 0.2]),
                'a2': dynamics_record(times=[200, 300], values=[0.3, 0.4])}

    series = compare_figures.motion_series(rows, compare.groups(rows), dynamics)

    assert series['grid'].tolist() == [0.0, 100.0]


def test_a_single_run_ensemble_is_one_line_without_a_band():
    rows = [seeded('solo', None, label='solo run')]
    dynamics = {'solo': dynamics_record()}

    series = compare_figures.motion_series(rows, compare.groups(rows), dynamics)

    assert len(series['ensembles']) == 1
    assert series['ensembles'][0]['rmsd']['n'] == 1
    assert series['ensembles'][0]['rmsd']['sd'] is None, 'one member has no SD, not a fabricated zero'
    assert compare_figures.render('motion', rows, compare.groups(rows),
                                  dynamics=dynamics).startswith(b'\x89PNG\r\n\x1a\n')


def test_the_motion_figure_is_one_png_of_two_ensembles():
    rows, dynamics = motion_fixture()

    png = compare_figures.render('motion', rows, compare.groups(rows), dynamics=dynamics)

    assert png.startswith(b'\x89PNG\r\n\x1a\n')
    assert len(png) > 4000
    figure = compare_figures._motion(rows, compare.groups(rows), dynamics)
    assert len(figure.axes) == 2, 'the RMSD panel and the RMSF panel'
    assert [len(axis.lines) for axis in figure.axes] == [2, 2], 'one line per ensemble in each panel'
    assert [len(axis.collections) for axis in figure.axes] == [2, 2], 'one SD band per ensemble with two members'


def test_an_ensemble_with_another_backbone_count_is_named_and_left_off_the_rmsf_panel():
    rows, dynamics = motion_fixture()
    for run_id in ('b1', 'b2', 'b3'):
        dynamics[run_id] = dynamics_record(atoms=7, times=[0, 100, 200, 300], values=[0.1, 0.1, 0.1, 0.1])

    series = compare_figures.motion_series(rows, compare.groups(rows), dynamics)

    assert series['mismatched'] == ['DDM · seed B']
    assert series['ensembles'][1]['rmsf'] is None, 'no mixed residue axis'
    assert series['ensembles'][1]['rmsd'] is not None, 'the RMSD series does not share a residue axis'
    figure = compare_figures._motion(rows, compare.groups(rows), dynamics)
    assert 'DDM · seed B' in figure_text(figure) and 'atom count' in figure_text(figure)


def test_a_run_without_a_record_is_named_not_drawn_as_zero():
    rows, dynamics = motion_fixture()
    rows.append(seeded('c1', None, label='C run without dynamics'))

    series = compare_figures.motion_series(rows, compare.groups(rows), dynamics)

    assert series['missing'] == ['C run without dynamics']
    figure = compare_figures._motion(rows, compare.groups(rows), dynamics)
    assert 'C run without dynamics' in figure_text(figure)


def test_a_micelle_only_record_is_named_rather_than_drawn_as_zero():
    rows = [seeded('og', None, label='micelle only', detergent='OG')]
    dynamics = {'og': dynamics_record(protein_present=False)}

    series = compare_figures.motion_series(rows, compare.groups(rows), dynamics)

    assert series['ensembles'] == [] and series['missing'] == ['micelle only']
    assert compare_figures.render('motion', rows, compare.groups(rows),
                                  dynamics=dynamics).startswith(b'\x89PNG\r\n\x1a\n')


def test_a_selection_with_no_motion_record_gets_the_standard_empty_figure():
    rows, _dynamics = motion_fixture()

    series = compare_figures.motion_series(rows, compare.groups(rows), None)
    png = compare_figures.render('motion', rows, compare.groups(rows))

    assert series['ensembles'] == [] and len(series['missing']) == 6
    assert png.startswith(b'\x89PNG\r\n\x1a\n')
    assert len(png) > 4000, 'the empty state is a drawn figure with its sentence, not a blank canvas'


# ---------------------------------------------------------------------------------------------------- convergence


def test_identical_pc_vectors_give_one_everywhere():
    rows = convergence_rows()
    pca = pca_block(atoms=6, seed=1)
    dynamics = {row['run']: dynamics_record(atoms=6, pca=pca) for row in rows}

    families = compare_figures.convergence_families(rows, compare.groups(rows), dynamics)['families']

    assert len(families) == 1
    for matrix in families[0]['matrices']:
        assert matrix == pytest.approx(np.ones((2, 2)))


def test_a_rigidly_rotated_reference_is_rotated_into_the_common_frame_before_the_coefficient():
    rows = convergence_rows()
    turn = rotation_matrix(0.7)
    dynamics = {'c1': dynamics_record(atoms=6, pca=pca_block(atoms=6, seed=2)),
                'c2': dynamics_record(atoms=6, pca=pca_block(atoms=6, seed=2, rotate=turn))}

    matrix = compare_figures.convergence_families(rows, compare.groups(rows),
                                                  dynamics)['families'][0]['matrices'][0]

    assert matrix[0, 1] == pytest.approx(1.0, abs=1e-9), (
        'the same PC vector expressed in a rotated frame is one after the superposition')
    assert matrix[1, 0] == pytest.approx(1.0, abs=1e-9)


def test_a_different_pc_vector_lowers_the_coefficient():
    base = pca_block(atoms=6, seed=3)
    altered = {**base, 'loadings': [list(row) for row in base['loadings']]}
    altered['loadings'][0] = (np.asarray(base['loadings'][0]) + 1.5 * np.asarray(base['loadings'][1])).tolist()
    rows = convergence_rows()
    dynamics = {'c1': dynamics_record(atoms=6, pca=base), 'c2': dynamics_record(atoms=6, pca=altered)}

    matrix = compare_figures.convergence_families(rows, compare.groups(rows),
                                                  dynamics)['families'][0]['matrices'][0]

    assert 0.0 < matrix[0, 1] < 0.99


def test_a_member_with_another_backbone_or_digest_is_skipped_and_named():
    rows = convergence_rows(members=('c1', 'c2', 'c3', 'c4'))
    pca = pca_block(atoms=6, seed=4)
    dynamics = {
        'c1': dynamics_record(atoms=6, pca=pca, names_sha256='same'),
        'c2': dynamics_record(atoms=6, pca=pca, names_sha256='same'),
        'c3': dynamics_record(atoms=7, pca=pca_block(atoms=7, seed=5), names_sha256='same'),
        'c4': dynamics_record(atoms=6, pca=pca, names_sha256='other'),
    }

    result = compare_figures.convergence_families(rows, compare.groups(rows), dynamics)

    family = result['families'][0]
    assert [replica['run'] for replica in family['replicas']] == ['c1', 'c2'], 'no mixed matrix'
    assert family['matrices'][0].shape == (2, 2)
    assert sorted(result['mismatched']) == ['c3 label', 'c4 label']
    figure = compare_figures._convergence(rows, compare.groups(rows), dynamics)
    assert 'c3 label' in figure_text(figure) and 'c4 label' in figure_text(figure)


def test_convergence_refuses_in_words_when_no_seeded_family_has_two_records():
    with pytest.raises(ValueError) as raised:
        compare_figures.render('convergence', selected_runs(), selected_groups())
    assert str(raised.value) == 'no selected seed family has two or more published protein-dynamics records'

    rows = convergence_rows()
    short = dynamics_record()
    del short['pca']
    dynamics = {'c1': dynamics_record(), 'c2': short}
    with pytest.raises(ValueError) as raised:
        compare_figures.render('convergence', rows, compare.groups(rows), dynamics=dynamics)
    assert str(raised.value) == 'no selected seed family has two or more published protein-dynamics records'


def test_the_family_cap_draws_three_panels_and_names_the_fourth():
    rows, dynamics = [], {}
    for family in range(4):
        family_rows = convergence_rows(members=(f'f{family}a', f'f{family}b'), seed=f'S{family}')
        rows.extend(family_rows)
        for row in family_rows:
            dynamics[row['run']] = dynamics_record(atoms=6, pca=pca_block(atoms=6, seed=family))

    result = compare_figures.convergence_families(rows, compare.groups(rows), dynamics)

    assert len(result['families']) == 3
    assert result['skipped_families'] == ['DDM · seed S3']
    figure = compare_figures._convergence(rows, compare.groups(rows), dynamics)
    assert 'DDM · seed S3' in figure_text(figure) and '3-family cap' in figure_text(figure)
    assert len(figure.axes) == 3 + 3 * 2 + 1, 'three variance panels, three rows of two matrices, one footer'


def test_the_replica_cap_keeps_eight_labels_and_names_the_rest():
    rows = convergence_rows(members=tuple(f'r{index}' for index in range(9)))
    dynamics = {row['run']: dynamics_record(atoms=6, pca=pca_block(atoms=6, seed=index))
                for index, row in enumerate(rows)}

    result = compare_figures.convergence_families(rows, compare.groups(rows), dynamics)

    family = result['families'][0]
    assert family['labels'] == [f'Run {index}' for index in range(1, 9)]
    assert len(family['replicas']) == 8
    assert result['skipped_replicas'] == ['r8 label']
    figure = compare_figures._convergence(rows, compare.groups(rows), dynamics)
    assert '8-replica cap' in figure_text(figure)


def test_the_matrix_labels_follow_the_replica_index_not_the_selection_order():
    rows = [seeded('first', 'S', label='first label', replica_index=3),
            seeded('second', 'S', label='second label', replica_index=1),
            seeded('third', 'S', label='third label', replica_index=2)]
    dynamics = {row['run']: dynamics_record(atoms=6, pca=pca_block(atoms=6, seed=index))
                for index, row in enumerate(rows)}

    family = compare_figures.convergence_families(rows, compare.groups(rows), dynamics)['families'][0]

    assert [replica['run'] for replica in family['replicas']] == ['second', 'third', 'first']
    assert family['labels'] == ['Run 1', 'Run 2', 'Run 3']


def test_convergence_renders_a_png_for_two_families():
    rows = convergence_rows(members=('d1', 'd2'), seed='D')
    rows += convergence_rows(members=('o1', 'o2'), seed='O', detergent='OG')
    dynamics = {row['run']: dynamics_record(atoms=6, pca=pca_block(atoms=6, seed=index))
                for index, row in enumerate(rows)}

    png = compare_figures.render('convergence', rows, compare.groups(rows), dynamics=dynamics)

    assert png.startswith(b'\x89PNG\r\n\x1a\n')
    assert len(png) > 4000


# --------------------------------------------------------------------------------------------------- detergent mobility


def mobility_fixture(pairs=('c1', 'c2'), seed='S', detergent='DDM', angle=0.0):
    """Replicas whose records differ only by a rigid rotation of the whole world, so the fit can be checked."""
    rows = convergence_rows(pairs, seed=seed, detergent=detergent)
    base = pca_block(seed=0)
    positions = mobility_block(base['reference_nm'], 4)
    turn = rotation_matrix(angle)
    dynamics = {}
    for run_id in pairs:
        record = dynamics_record(pca=copy.deepcopy(base))
        record['mobility'] = positions
        if angle:
            record['pca']['reference_nm'] = (np.asarray(base['reference_nm']) @ turn).tolist()
            record['mobility'] = {**positions, 'molecules': [
                {**molecule, 'positions_nm': (np.asarray(molecule['positions_nm']) @ turn).tolist()}
                for molecule in positions['molecules']]}
        dynamics[run_id] = record
    return rows, attached(rows, dynamics)


def test_mobility_families_superpose_every_replica_onto_the_first():
    rows, dynamics = mobility_fixture(angle=0.7)

    families = compare_figures.mobility_families(rows, compare.groups(rows), dynamics)
    panels = families['families'][0]['panels']

    assert [panel['run'] for panel in panels] == ['c1', 'c2']
    assert np.allclose(panels[1]['protein'], panels[0]['protein'])
    for drawn, original in zip(panels[1]['clouds'], dynamics['c1']['mobility']['molecules']):
        assert np.allclose(drawn, np.asarray(original['positions_nm'])), 'a rigid rotation changed nothing'


def test_a_later_family_is_superposed_onto_the_first_when_the_protein_matches():
    rows, dynamics = mobility_fixture(pairs=('c1', 'c2'))
    second_rows, second_dynamics = mobility_fixture(pairs=('d1', 'd2'), seed='T', detergent='OG', angle=0.6)
    rows += second_rows
    dynamics.update(second_dynamics)
    attached(second_rows, second_dynamics)

    families = compare_figures.mobility_families(rows, compare.groups(rows), dynamics)

    first, second = families['families'][0]['panels'][0], families['families'][1]['panels'][0]
    assert np.allclose(second['protein'], first['protein']), 'the same protein in one orientation'
    for drawn, original in zip(second['clouds'], first['clouds']):
        assert np.allclose(drawn, original)


def test_mobility_names_a_replica_without_the_block_and_needs_two():
    rows, dynamics = mobility_fixture()
    dynamics['c2'].pop('mobility')

    result = compare_figures.mobility_families(rows, compare.groups(rows), dynamics)

    assert result['families'] == [] and result['missing'] == ['c2 label']
    assert compare_figures.mobility_families(rows, compare.groups(rows), {'c1': dynamics['c1']})['families'] == []


def test_mobility_caps_families_and_replicas(monkeypatch):
    rows, dynamics = mobility_fixture(angle=0.7)
    other_rows, other_dynamics = mobility_fixture(pairs=('d1', 'd2'), seed='T', detergent='OG', angle=0.4)
    rows += other_rows
    dynamics.update(other_dynamics)
    attached(other_rows, other_dynamics)
    long_rows = [seeded(f'c{index}', 'S', replica_index=index) for index in range(1, 8)]
    long_dynamics = {row['run']: dynamics_record(pca=pca_block(seed=0)) for row in long_rows}
    long_rows, long_dynamics = long_rows, attached(long_rows, long_dynamics)

    monkeypatch.setattr(compare_dynamics, 'MOBILITY_MAX_FAMILIES', 1)
    capped = compare_figures.mobility_families(rows, compare.groups(rows), dynamics)
    assert len(capped['families']) == 1 and len(capped['skipped_families']) == 1

    capped = compare_figures.mobility_families(long_rows, compare.groups(long_rows), long_dynamics)
    assert len(capped['families'][0]['panels']) == compare_figures.MOBILITY_MAX_REPLICAS
    assert len(capped['skipped_replicas']) == 1


def test_the_mobility_figure_refuses_without_a_drawable_family():
    rows, dynamics = mobility_fixture()
    dynamics['c1'].pop('mobility')
    dynamics['c2'].pop('mobility')

    with pytest.raises(ValueError, match='include detergent mobility'):
        compare_figures.render('mobility', rows, compare.groups(rows), dynamics=dynamics)


def test_the_mobility_figure_names_its_molecules_and_its_method():
    rows, dynamics = mobility_fixture()

    figure = compare_figures._mobility(rows, compare.groups(rows), dynamics)

    titles = ' '.join(axis.get_title() for axis in figure.axes)
    assert 'M1 + M2' in titles and 'out to 0.8 / 1.8 nm' in titles
    assert 'terminal head bead' in figure_text(figure)
    assert 'Blue = first drawn, amber = second' in figure_text(figure)


def test_mobility_splits_the_reference_by_the_recorded_chain_counts():
    rows, dynamics = mobility_fixture()
    for record in dynamics.values():
        record['subject']['chain_backbone'] = [4, 2]

    families = compare_figures.mobility_families(rows, compare.groups(rows), dynamics)
    chains = families['families'][0]['panels'][0]['chains']

    assert [len(chain) for chain in chains] == [4, 2], 'one group per chain, not one per count'
    assert np.array_equal(chains[0], np.arange(4)) and np.array_equal(chains[1], np.arange(4, 6))
    for record in dynamics.values():
        record['subject']['chain_backbone'] = [4, 9]
    again = compare_figures.mobility_families(rows, compare.groups(rows), dynamics)
    assert again['families'][0]['panels'][0]['chains'] is None, 'counts that do not sum the reference are ignored'
