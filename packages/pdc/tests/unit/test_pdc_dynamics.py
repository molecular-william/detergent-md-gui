"""`pdc-dynamics`: the periodic join, the fit, the PCA, and what the producer refuses.

The GROMACS call and the MDAnalysis pass run on a production sample, so they are proved by the analysis's one timed
live attempt rather than here: a fixture trajectory would hide both its cost and its filesystem side effects. What
these tests own is the arithmetic a reader checks -- joining a chain written in two periodic images, the least-squares
fit, RMSF, the principal components -- and the record's contract, including the run that has no protein at all.
"""
from __future__ import annotations

import json
import math

import numpy as np
import pytest
from dashboard.analysis.runs import layout
from detergent_pdc.analysis.runs import dynamics

BOX = np.asarray([10.0, 10.0, 10.0, 90.0, 90.0, 90.0])
NO_PROTEIN_MANIFEST = {'id': 'micelle-1', 'run_type': 'pdc', 'status': 'completed',
                       'settings': {'detergent_model': {'residue': 'DDM'}, 'aggregation_number': 192,
                                    'contact_nm': 0.6, 'tail_beads': ['TAIL1']}}


def write(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body if isinstance(body, str) else json.dumps(body))


def structure_record(*, frames=376, attempt_leg='Replica production'):
    return {'kind': 'pdc-structure', 'schema_version': 3,
            'leg': {'name': attempt_leg, 'stage_directory': '06_replica'},
            'sampling': {'frames_in_file': 6001, 'frames_sampled': frames, 'stride': 16,
                         'first_ns': 0.0, 'time_ns': 300.0, 'frame_dt_ps': 50.0}}


def gro(path, atoms=4):
    """A minimal readable GRO: the segmenter reads its second line for the atom count."""
    lines = ['minimal', str(atoms)]
    for index in range(atoms):
        lines.append(f'{index + 1:5d}PRO      BB{index + 1:4d}{(index + 1) * 3.5:8.3f}{3.5:8.3f}{3.5:8.3f}')
    lines.append(f'{10.0:10.5f}{10.0:10.5f}{10.0:10.5f}')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('\n'.join(lines) + '\n')


def run_tree(root, *, atoms=4, run_id='replica-1'):
    """A completed run's tree as `pdc-structure` leaves it: one playable leg and one published sample."""
    directory = root / 'runs' / run_id
    write(directory / 'manifest.json', {'id': run_id, 'run_type': 'pdc', 'status': 'completed',
                                        'protein': 'workspace/dashboard/proteins/2ydo.pdb',
                                        'settings': {'detergent_model': {'residue': 'DDM'},
                                                     'aggregation_number': 192, 'contact_nm': 0.6,
                                                     'tail_beads': ['TAIL1']}})
    gro(directory / 'stages' / '06_replica' / 'prod' / 'run.gro', atoms=atoms)
    write(directory / 'stages' / '06_replica' / 'prod' / 'run.xtc', 'a trajectory, never opened by this analysis')
    write(directory / 'stages' / '06_replica' / 'prod' / 'run.tpr', 'a run input')
    publish(directory, structure_record())
    return directory


def publish(directory, record, attempt='0001-20261210'):
    output = directory / 'analyses' / 'pdc-structure' / attempt / 'output'
    write(directory / 'analyses' / 'pdc-structure' / attempt / 'result.json', {'output_directory': 'output'})
    write(output / 'pdc-structure.json', record)
    write(output / 'sample.xtc', 'the published sample')
    return output


# ------------------------------------------------------------------------------------------------------------------
# The payload and the registration


def test_the_payload_takes_nothing():
    assert dynamics.validate_payload(None) == {}
    assert dynamics.validate_payload({}) == {}
    with pytest.raises(ValueError, match='takes no payload'):
        dynamics.validate_payload({'components': 20})


def test_the_kind_is_a_pdc_default_queued_right_after_the_structure():
    from dashboard import features
    from dashboard.analysis import kinds as engine_kinds
    from detergent_pdc import kinds

    row = next(row for row in kinds.KINDS if row.name == 'pdc-dynamics')
    assert row.run is dynamics.run and row.source_hook is dynamics.sources
    assert row.records_gmx_version is True, 'it runs `gmx cluster`'
    assert row.default_for_run_types == ('pdc',), 'every completed pdc run owes it'
    assert 'protein' in row.ideal_result.lower() and 'component' in row.ideal_result.lower()
    assert [entry.name for entry in kinds.KINDS].index('pdc-dynamics') == \
        [entry.name for entry in kinds.KINDS].index('pdc-structure') + 1

    features.ensure()
    assert engine_kinds.known('pdc-dynamics')
    defaults = engine_kinds.default_for('pdc')
    assert 'pdc-dynamics' in defaults
    assert defaults.index('pdc-dynamics') == defaults.index('pdc-structure') + 1


# ------------------------------------------------------------------------------------------------------------------
# The periodic join


def test_a_chain_written_in_two_images_is_one_chain_again():
    points = np.asarray([[0.0, 0.0, 0.0], [0.4, 0.0, 0.0], [0.8, 0.0, 0.0], [1.2, 0.0, 0.0]])
    torn = points.copy()
    torn[2:] += np.asarray([10.0, 0.0, 0.0])       # the last two beads in the next periodic image

    joined = dynamics.whole_chains(torn, [np.arange(4)], BOX, True)

    assert np.allclose(np.diff(joined, axis=0), np.diff(points, axis=0)), \
        'the joined chain has the original bond lengths'
    assert np.allclose(joined - joined[0], points - points[0]), 'and it sits where the chain began'


def test_two_chains_are_placed_in_one_image():
    first = np.asarray([[0.0, 0.0, 0.0], [0.4, 0.0, 0.0]])
    second = np.asarray([[9.0, 0.0, 0.0], [9.4, 0.0, 0.0]])
    moved = dynamics.whole_chains(np.vstack([first, second]), [np.arange(2), np.arange(2, 4)], BOX, True)

    separation = moved[2:].mean(axis=0) - moved[:2].mean(axis=0)
    assert np.linalg.norm(separation) < 5.0, 'chain 1 is moved to the image nearest chain 0'


def test_the_join_reads_a_triclinic_cell_without_a_rectangular_assumption():
    triclinic = np.asarray([10.0, 10.0, 10.0, 80.0, 90.0, 90.0])
    points = np.asarray([[0.0, 0.0, 0.0], [0.4, 0.0, 0.0], [0.8, 0.0, 0.0]])
    torn = points.copy()
    torn[2] += np.asarray([9.0, 0.0, 0.0])

    joined = dynamics.whole_chains(torn, [np.arange(3)], triclinic, False)

    assert np.isfinite(joined).all()
    assert np.linalg.norm(joined[2] - joined[1]) < np.linalg.norm(torn[2] - torn[1]), \
        'the shortest periodic image moves the bead closer, for a non-rectangular cell too'


# ------------------------------------------------------------------------------------------------------------------
# The fit, RMSF and PCA


def rotated(points, axis='z', degrees=30.0, shift=(1.0, -2.0, 0.5)):
    angle = math.radians(degrees)
    cos, sin = math.cos(angle), math.sin(angle)
    if axis == 'z':
        rotation = np.asarray([[cos, -sin, 0.0], [sin, cos, 0.0], [0.0, 0.0, 1.0]])
    else:
        rotation = np.asarray([[cos, 0.0, sin], [0.0, 1.0, 0.0], [-sin, 0.0, cos]])
    return np.asarray(points, dtype=float) @ rotation + np.asarray(shift)


def test_a_rigidly_moved_frame_fits_its_reference_exactly():
    reference = np.asarray([[0.0, 0.0, 0.0], [0.5, 0.1, 0.0], [1.0, 0.0, 0.2], [1.5, -0.1, 0.0]])

    fitted, rmsd = dynamics.fit_frames([rotated(reference, 'z', 40.0), rotated(reference, 'y', -75.0)], reference)

    assert np.allclose(fitted, np.broadcast_to(reference, fitted.shape), atol=1e-9)
    assert np.allclose(rmsd, 0.0, atol=1e-9)


def test_a_larger_shape_change_is_a_larger_rmsd():
    reference = np.asarray([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]])
    small, large = reference.copy(), reference.copy()
    small[3] += [0.1, 0.0, 0.0]
    large[3] += [0.4, 0.0, 0.0]

    _fitted_small, rmsd_small = dynamics.fit_frames([small], reference)
    _fitted_large, rmsd_large = dynamics.fit_frames([large], reference)

    assert 0.0 < rmsd_small[0] < rmsd_large[0] < 0.5


def test_rmsf_is_each_beads_spread_about_its_own_mean_position():
    fitted = np.asarray([[[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]],
                         [[0.2, 0.0, 0.0], [1.0, 0.4, 0.0]]])

    values = dynamics.rmsf(fitted)

    assert values == pytest.approx([0.1, 0.2])


def test_pca_of_motion_along_one_coordinate_puts_its_share_there():
    times = np.linspace(0.0, 1.0, 40, endpoint=False)
    frames = np.zeros((len(times), 3, 3))
    frames[:, 0, 0] = np.sin(2.0 * np.pi * times)   # bead 0's motion, along x
    frames[:, 1, 1] = np.cos(2.0 * np.pi * times)   # bead 1's independent motion, along y
    frames[:, 2] = [1.0, 2.0, 3.0]                   # bead 2 never moves

    result = dynamics.pca(frames)

    assert result['fraction'][0] == pytest.approx(result['fraction'][1], abs=1e-9)
    assert sum(result['fraction'][:2]) == pytest.approx(1.0, abs=1e-9)
    assert np.all(np.diff(result['cumulative']) >= 0)
    assert np.allclose(np.linalg.norm(np.asarray(result['loadings'])[:2], axis=1), 1.0)
    assert np.allclose(np.asarray(result['loadings'])[:2, 6:], 0.0, atol=1e-9), 'the still bead has no loading'


def test_a_short_sample_yields_the_components_it_has():
    frames = np.asarray([[[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]],
                         [[1.0, 0.0, 0.0], [1.0, 1.0, 0.0]],
                         [[2.0, 0.0, 0.0], [1.0, 2.0, 0.0]]])

    result = dynamics.pca(frames)

    assert len(result['fraction']) == 2, 'T - 1 = 2 directions are all a three-frame sample states'
    assert result['cumulative'][-1] == pytest.approx(1.0)


def test_a_single_frame_has_no_principal_component():
    with pytest.raises(ValueError, match='states no variance'):
        dynamics.pca(np.zeros((1, 2, 3)))


# ------------------------------------------------------------------------------------------------------------------
# The cluster files


SIZES_XVG = """# This file was created by gmx cluster
@    title "Cluster Sizes"
@    xaxis  label "Cluster #"
@    yaxis  label "# Structures"
@TYPE xy
       1      254
       2       80
       3       11
       4        5
"""

CLUSTER_LOG = """Using gromos method for clustering
Using RMSD cutoff 0.2 nm

Found 3 clusters

cl. | #st  rmsd | middle rmsd | cluster members
  1 | 254  0.178 | 204800 .141 |  52000  71200
  2 |  80  0.181 |  59200 .147 |      0    800
  3 |  11  0.200 |      0 .000 |   1600
"""


def test_cluster_sizes_are_read_from_the_xvg(tmp_path):
    write(tmp_path / 'sizes.xvg', SIZES_XVG)
    assert dynamics.cluster_sizes(tmp_path / 'sizes.xvg') == [(1, 254), (2, 80), (3, 11), (4, 5)]


def test_an_xvg_without_rows_is_refused(tmp_path):
    write(tmp_path / 'sizes.xvg', '# only a header\n@ xaxis label "Cluster #"\n')
    with pytest.raises(ValueError, match='no cluster sizes'):
        dynamics.cluster_sizes(tmp_path / 'sizes.xvg')


def test_middle_structure_times_are_read_from_the_log_table(tmp_path):
    write(tmp_path / 'cluster.log', CLUSTER_LOG)
    assert dynamics.middle_structures(tmp_path / 'cluster.log') == {1: 204800.0, 2: 59200.0, 3: 0.0}


def test_the_largest_cluster_is_the_most_populated_one():
    number, count, total, fraction = dynamics.largest_cluster([(1, 80), (2, 254), (3, 42)])
    assert (number, count, total) == (2, 254, 376)
    assert fraction == pytest.approx(254 / 376)


def test_a_tie_names_the_lower_cluster_number():
    assert dynamics.largest_cluster([(2, 50), (1, 50)])[0] == 1


def test_the_representative_is_the_sampled_frame_the_log_names():
    times = [0.0, 800.0, 1600.0, 2400.0]
    assert dynamics.representative_index(times, 1600.0) == 2


def test_a_middle_structure_between_samples_is_refused():
    with pytest.raises(RuntimeError, match='not one of the sampled frames'):
        dynamics.representative_index([0.0, 800.0, 1600.0], 1200.0)


def test_the_cluster_call_states_the_method_the_cutoff_and_the_files_it_reads():
    arguments = dynamics.cluster_arguments()
    assert arguments[0] == 'cluster'
    assert arguments[arguments.index('-method') + 1] == 'gromos'
    assert arguments[arguments.index('-cutoff') + 1] == f'{dynamics.CLUSTER_CUTOFF_NM:.2f}'
    assert dynamics.CLUSTER_CUTOFF_NM == 0.20
    for name in (dynamics.BACKBONE_STRUCTURE, dynamics.BACKBONE_TRAJECTORY, dynamics.BACKBONE_INDEX,
                 dynamics.CLUSTER_REPRESENTATIVES, dynamics.CLUSTER_SIZES):
        assert name in arguments


# ------------------------------------------------------------------------------------------------------------------
# The sources


def staged_entries(entries, work):
    """The worker's own staging: each source as a symlink under the key the hook chose."""
    import os

    for key, path in entries.items():
        target = work / key
        target.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(str(path), target)
    return work


def test_sources_stage_the_published_sample_beside_the_leg_structure(tmp_path, monkeypatch):
    from dashboard import features
    features.ensure()
    directory = run_tree(tmp_path)

    entries = dynamics.sources(directory)

    assert entries['stages/06_replica/prod/sample.xtc'] == \
        directory / 'analyses' / 'pdc-structure' / '0001-20261210' / 'output' / 'sample.xtc'
    assert entries['stages/06_replica/prod/run.gro'] == directory / 'stages' / '06_replica' / 'prod' / 'run.gro'
    assert entries['published/0001-20261210/pdc-structure.json'] == \
        directory / 'analyses' / 'pdc-structure' / '0001-20261210' / 'output' / 'pdc-structure.json'
    assert not [key for key in entries if key.endswith('.xtc') and 'sample' not in key], \
        "the leg's own trajectory is not staged: the sample is the input"
    assert 'stages/06_replica/prod/run.tpr' in entries and 'stages/06_replica/prod/run.gro' in entries


def test_sources_refuse_a_run_with_no_published_structure_attempt(tmp_path):
    from dashboard import features
    features.ensure()
    directory = run_tree(tmp_path)
    for path in (directory / 'analyses').rglob('*'):
        if path.is_file():
            path.unlink()

    with pytest.raises(layout.NoTrajectory, match='no pdc-structure sample'):
        dynamics.sources(directory)


def test_sources_refuse_an_attempt_without_a_sample(tmp_path):
    from dashboard import features
    features.ensure()
    directory = run_tree(tmp_path)
    (directory / 'analyses' / 'pdc-structure' / '0001-20261210' / 'output' / 'sample.xtc').unlink()

    with pytest.raises(layout.NoTrajectory, match='no sample.xtc'):
        dynamics.sources(directory)


# ------------------------------------------------------------------------------------------------------------------
# The record


def no_protein_work(root, attempt='0001-20261210'):
    write(root / 'manifest.json', NO_PROTEIN_MANIFEST)
    write(root / 'published' / attempt / 'pdc-structure.json', structure_record(frames=376))
    return root


def test_a_run_with_no_protein_publishes_a_record_that_says_so(tmp_path):
    work = no_protein_work(tmp_path)

    answer = dynamics.run(work)

    record = json.loads((work / 'pdc-dynamics.json').read_text())
    assert answer['protein_present'] is False
    assert record['schema_version'] == 1 and record['kind'] == 'pdc-dynamics'
    assert record['protein_present'] is False
    assert record['reference'] is None
    assert 'rmsd_nm' not in record and 'rmsf_nm' not in record and 'pca' not in record
    assert 'mobility' not in record, 'no protein, so no detergent mobility to place'
    assert record['scientifically_validated'] is False
    assert record['sampling']['frames_sampled'] == 376, 'the structure record still states the sampled frames'
    assert record['sampling']['extracted_trajectory'] == 'sample.xtc'
    assert any('no protein' in caveat for caveat in record['caveats'])
    assert record['subject'] == {'selection': 'protein backbone beads', 'backbone': 'name BB', 'atoms': 0,
                                 'residues': 0, 'names_sha256': None}
    assert record['created_at']


def test_a_run_that_records_a_protein_but_stages_no_sample_is_skipped(tmp_path, monkeypatch):
    from dashboard import features
    features.ensure()
    write(tmp_path / 'manifest.json', {**NO_PROTEIN_MANIFEST, 'protein': 'workspace/proteins/2ydo.pdb'})
    write(tmp_path / 'published' / '0001-20261210' / 'pdc-structure.json', structure_record())

    with pytest.raises(layout.NoTrajectory, match='no pdc-structure sample'):
        dynamics.run(tmp_path)


def test_the_backbone_name_digest_is_stable_and_names_the_beads():
    assert dynamics._names_digest(['BB', 'BB', 'BB']) == dynamics._names_digest(['BB', 'BB', 'BB'])
    assert dynamics._names_digest(['BB', 'SC1']) != dynamics._names_digest(['BB', 'SC2'])
    assert len(dynamics._names_digest(['BB'])) == 64


def test_the_record_names_its_reference_and_method():
    cluster = {'index': 4, 'clusters': 20, 'frames': 254, 'total': 376, 'fraction': 254 / 376}
    reference = dynamics._reference(cluster)

    assert reference['method'] == 'gromos'
    assert reference['cutoff_nm'] == 0.20
    assert reference['representative'] == 'middle structure of the largest cluster'
    assert reference['representative_frame'] == 4
    assert reference['largest_cluster_frames'] == 254 and reference['total_frames'] == 376
    assert reference['largest_cluster_fraction'] == pytest.approx(0.6755, abs=1e-4)


# ------------------------------------------------------------------------------------------------------------------
# Detergent mobility: the bead rule, the draw, and the placement in the reference frame

TWO_RING_MODEL = {'beads': [
    {'name': 'S1A', 'type': 'SP1r', 'position': [0.0, 0.0, 0.0], 'virtual_site': False},
    {'name': 'S1B', 'type': 'SP1r', 'position': [0.1, 0.2, 0.0], 'virtual_site': False},
    {'name': 'S1VS', 'type': 'TC4', 'position': [0.05, 0.1, 0.0], 'virtual_site': True},
    {'name': 'S2A', 'type': 'SN6', 'position': [0.1, 0.8, 0.0], 'virtual_site': False},
    {'name': 'S2B', 'type': 'SP4r', 'position': [0.0, 0.9, 0.0], 'virtual_site': False},
    {'name': 'S2C', 'type': 'SP1r', 'position': [0.3, 0.7, 0.0], 'virtual_site': False},
    {'name': 'TAIL1', 'type': 'C1', 'position': [1.0, 0.0, 0.0], 'virtual_site': False},
    {'name': 'TAIL2', 'type': 'C1', 'position': [1.5, 0.0, 0.0], 'virtual_site': False},
]}
ONE_RING_MODEL = {'beads': [
    {'name': 'S1A', 'type': 'SP1r', 'position': [0.0, 0.0, 0.0], 'virtual_site': False},
    {'name': 'S1B', 'type': 'SP4r', 'position': [0.0, 0.3, 0.0], 'virtual_site': False},
    {'name': 'S1C', 'type': 'SP1r', 'position': [0.0, 0.5, 0.0], 'virtual_site': False},
    {'name': 'S1VS', 'type': 'TC4', 'position': [0.0, 0.0, 2.0], 'virtual_site': True},
    {'name': 'TAIL1', 'type': 'C1', 'position': [1.0, 0.0, 0.0], 'virtual_site': False},
    {'name': 'TAIL2', 'type': 'C1', 'position': [1.4, 0.0, 0.0], 'virtual_site': False},
]}


def mobility_molecules():
    return [{'name': 'DDM1', 'index': 1, 'residue': 'DDM', 'bead': 'S2B', 'bead_type': 'SP4r', 'atom': 0},
            {'name': 'DDM2', 'index': 2, 'residue': 'DDM', 'bead': 'S2B', 'bead_type': 'SP4r', 'atom': 1}]


def test_the_terminal_bead_is_the_head_bead_farthest_from_the_tail_centre():
    bead = dynamics.terminal_bead(TWO_RING_MODEL)

    assert bead == {'name': 'S2B', 'run_name': 'S2B', 'type': 'SP4r'}


def test_the_terminal_bead_ignores_the_virtual_site_and_the_tails():
    bead = dynamics.terminal_bead(ONE_RING_MODEL)

    assert bead == {'name': 'S1C', 'run_name': 'S1C', 'type': 'SP1r'}, \
        'the virtual site is farther but is not a bead a reader can follow'


def test_the_terminal_bead_matches_the_run_layout_name_not_the_mapping_label():
    model = {'beads': [{'name': 'S1A', 'export_name': 'B01', 'type': 'SP1r',
                        'position': [0.0, 0.0, 0.0], 'virtual_site': False},
                       {'name': 'TAIL1', 'export_name': 'B05', 'type': 'C1',
                        'position': [1.0, 0.0, 0.0], 'virtual_site': False}]}

    bead = dynamics.terminal_bead(model)

    assert bead == {'name': 'S1A', 'run_name': 'B01', 'type': 'SP1r'}


def test_a_model_with_no_head_bead_has_no_terminal_bead():
    assert dynamics.terminal_bead({'beads': [{'name': 'TAIL1', 'type': 'C1', 'position': [0, 0, 0]}]}) is None
    assert dynamics.terminal_bead(None) is None
    assert dynamics.terminal_bead({'beads': []}) is None


def test_the_draw_is_two_sorted_molecules_with_a_recorded_seed():
    import hashlib

    picks, seed = dynamics.draw_molecules(192, 'replica-1')

    assert len(picks) == 2 and picks == sorted(picks) and all(0 <= pick < 192 for pick in picks)
    assert seed == int(hashlib.sha256(b'replica-1').hexdigest()[:8], 16)
    assert dynamics.draw_molecules(192, 'replica-1') == (picks, seed), 'the same run draws the same pair'
    assert dynamics.draw_molecules(192, 'replica-2')[0] != picks
    assert dynamics.draw_molecules(1, 'replica-1') == ([0], dynamics.draw_molecules(1, 'replica-1')[1])


def test_mobility_places_the_bead_in_the_reference_frame():
    reference = np.asarray([[0.0, 0.0, 0.0], [0.4, 0.0, 0.0], [0.0, 0.8, 0.0]])
    turn = np.asarray([[0.0, -1.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]])
    centre = reference.mean(axis=0)
    shift = np.asarray([5.0, -2.0, 1.0])
    frames = np.asarray([reference, (reference - centre) @ turn + shift])
    local = np.asarray([[1.0, 0.5, 0.0], [0.2, -1.0, 0.0]])
    measured = {'frames': frames, 'cell_nm': BOX, 'orthorhombic': True,
                'molecules': mobility_molecules(),
                'beads': np.asarray([centre + local, shift + local @ turn]),
                'distances': np.asarray([[0.4, 0.9], [0.4, 0.9]]),
                'seed': 7, 'available': 192}

    block = dynamics._mobility(measured, reference, 0.6)

    placed = np.asarray(block['molecules'][0]['positions_nm'])
    assert placed == pytest.approx(np.vstack([local[0], local[0]]), abs=1e-3), \
        'the fitted frame put the bead where it was in the reference'
    assert block['molecules'][0]['mean_distance_nm'] == pytest.approx(0.4)
    assert block['molecules'][0]['contact_share'] == 1.0
    assert block['molecules'][1]['contact_share'] == 0.0, '0.9 nm is outside the 0.6 nm contact distance'
    assert block['seed'] == 7 and block['available'] == 192
    assert 'terminal head-group bead' in block['definition']
    assert 'reference backbone centroid' in block['alignment']


def test_mobility_is_absent_when_no_detergent_was_drawn():
    measured = {'frames': np.zeros((1, 2, 3)), 'cell_nm': BOX, 'orthorhombic': True,
                'molecules': [], 'beads': None, 'distances': None}

    assert dynamics._mobility(measured, np.zeros((2, 3)), 0.6) is None


def test_the_subject_states_the_backbone_count_per_chain():
    selection = {'backbone': np.arange(5), 'residues': 5, 'names': ['BB'] * 5, 'fallback': False}

    subject = dynamics._subject(selection, [np.arange(3), np.arange(3, 5)])

    assert subject['chains'] == 2 and subject['chain_backbone'] == [3, 2]
    walked = dynamics._subject(selection, [])
    assert walked['chains'].startswith('not stated') and 'chain_backbone' not in walked


def test_sources_stage_the_detergent_model_the_draw_reads(tmp_path):
    from dashboard import features
    features.ensure()
    directory = run_tree(tmp_path)
    model = directory / 'inputs' / 'detergent_CG.json'
    model.parent.mkdir(parents=True, exist_ok=True)
    model.write_text(json.dumps(TWO_RING_MODEL))

    assert dynamics.sources(directory)['inputs/detergent_CG.json'] == model
