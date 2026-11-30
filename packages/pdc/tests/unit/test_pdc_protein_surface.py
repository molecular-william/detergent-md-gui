"""The pure units behind the protein surface and the two representative detergent positions.

No trajectory and no GROMACS: the surface is a synthetic bead pair, the selection a distance matrix chosen by hand,
and the assembly two chains written across a periodic face. The numbers are checked against the formulas the record
states, and the assembly is pinned because a sign error there would put the protein in the wrong image while every
unit still ran.
"""
from __future__ import annotations

import numpy as np
import pytest
from detergent_pdc.analysis.runs import protein_surface, structure
from PIL import Image


def test_the_martini_type_grammar_gives_the_size_and_the_polarity():
    assert protein_surface.radius_nm('P2') == 0.264
    assert protein_surface.radius_nm('Q5n') == 0.264
    assert protein_surface.radius_nm('SP1r') == 0.230
    assert protein_surface.radius_nm('SC2') == 0.230
    assert protein_surface.radius_nm('TC4') == 0.191
    assert protein_surface.radius_nm('TP1dq') == 0.191
    assert protein_surface.is_hydrophilic('P2') and protein_surface.is_hydrophilic('Q5n')
    assert not protein_surface.is_hydrophilic('C1') and not protein_surface.is_hydrophilic('TN6d')
    with pytest.raises(ValueError, match='not a Martini 3'):
        protein_surface.radius_nm('W')


def test_the_surface_sums_only_the_protein_beads_and_a_detergent_occludes_them():
    radii = np.array([0.264, 0.264])
    isolated = protein_surface.sasa_split(np.array([[0.0, 0.0, 0.0], [5.0, 0.0, 0.0]]), radii,
                                          np.array([True]), 1)
    occluded = protein_surface.sasa_split(np.array([[0.0, 0.0, 0.0], [0.30, 0.0, 0.0]]), radii,
                                          np.array([True]), 1)

    assert isolated['hydrophobic'] == 0.0
    assert isolated['hydrophilic'] > 0.0
    assert occluded['hydrophilic'] < isolated['hydrophilic']
    # One protein bead of radius 0.264 plus the 0.191 nm probe: 4 pi (r + probe)^2.
    assert isolated['hydrophilic'] == pytest.approx(4.0 * np.pi * (0.264 + 0.191) ** 2, rel=0.02)


def test_the_split_partitions_the_protein_area():
    radii = np.array([0.264, 0.230, 0.191])
    split = protein_surface.sasa_split(np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [3.0, 0.0, 0.0]]),
                                       radii, np.array([True, False, True]), 3)

    assert split['hydrophilic'] > 0.0 and split['hydrophobic'] > 0.0


def test_selection_prefers_the_lowest_mean_distance_and_skips_a_free_molecule():
    distances = np.array([[1.0, 5.0, 2.0, 3.0]] * 10)
    contacts = np.zeros((10, 4), dtype=bool)
    contacts[:, 1] = True
    contacts[:, 2] = True
    contacts[:, 3] = True
    # Molecule 0 is nearest on average but is never in contact: a free molecule, and not selected.
    chosen, relaxed = protein_surface.select_bound(distances, contacts, count=2)

    assert chosen == [2, 3]
    assert relaxed is False


def test_selection_relaxes_the_contact_gate_and_says_so():
    distances = np.array([[3.0, 1.0, 2.0]] * 5)
    contacts = np.zeros((5, 3), dtype=bool)

    chosen, relaxed = protein_surface.select_bound(distances, contacts, count=2)

    assert chosen == [1, 2]
    assert relaxed is True


def test_kabsch_recovers_a_known_rotation():
    rng = np.random.default_rng(7)
    mobile = rng.normal(size=(20, 3))
    angle = 0.7
    rotation = np.array([[np.cos(angle), -np.sin(angle), 0.0],
                         [np.sin(angle), np.cos(angle), 0.0],
                         [0.0, 0.0, 1.0]])
    reference = mobile @ rotation
    recovered = protein_surface.kabsch(mobile - mobile.mean(axis=0), reference - reference.mean(axis=0))

    assert np.allclose((mobile - mobile.mean(axis=0)) @ recovered, reference - reference.mean(axis=0), atol=1e-10)
    assert np.isclose(np.linalg.det(recovered), 1.0)


def test_a_lattice_shift_is_a_whole_cell_and_the_minimum_image_is_the_residual():
    box = np.array([10.0, 10.0, 10.0, 90.0, 90.0, 90.0])

    assert np.allclose(structure.lattice_shifts([[8.0, 0.0, 0.0]], box, True), [[-10.0, 0.0, 0.0]])
    assert np.allclose(structure.min_image_vectors([[8.0, 0.0, 0.0]], box, True), [[-2.0, 0.0, 0.0]])


def test_the_protein_assembly_keeps_a_chain_whole_and_brings_it_beside_the_micelle():
    box = np.array([10.0, 10.0, 10.0, 90.0, 90.0, 90.0])
    # Chain 1 is the same two beads as chain 0, written across the face: x = 9.0 is the image of x = -1.0.
    positions = np.array([[1.0, 0.0, 0.0], [1.2, 0.0, 0.0], [9.0, 0.0, 0.0], [9.2, 0.0, 0.0]])
    chains = [np.array([0, 1]), np.array([2, 3])]

    assembled = structure.assemble_protein(chains, positions, np.array([1.1, 0.0, 0.0]), box, True)

    assert np.allclose(np.diff(assembled[2:], axis=0), np.diff(positions[2:], axis=0))
    # The neighbour image (x = -1.0) is the true position, so the chains are 2 nm apart rather than 8 nm apart.
    assert abs(assembled[2:].mean(axis=0)[0] - assembled[:2].mean(axis=0)[0]) <= 5.0
    assert abs(assembled[2:].mean(axis=0)[0] - assembled[:2].mean(axis=0)[0]) == pytest.approx(2.0, abs=1e-6)
    assert abs(assembled.mean(axis=0)[0] - 1.1) <= 5.0


def test_the_seven_figures_are_published_with_the_surface_data(tmp_path):
    times = [0.0, 1.0, 2.0]
    sasa = {
        'hydrophilic': {'mean': 30.0, 'series': {'time_ns': times, 'values_nm2': [29.0, 30.0, 31.0]}},
        'hydrophobic': {'mean': 20.0, 'series': {'time_ns': times, 'values_nm2': [19.0, 20.0, 21.0]}},
        'total': {'mean': 50.0, 'series': {'time_ns': times, 'values_nm2': [48.0, 50.0, 52.0]}},
    }
    spatial = {'molecules': [{'name': 'OG1', 'mean_distance_nm': 1.2, 'contact_share': 0.9,
                              'positions_nm': [[0.0, 0.0, 0.0], [0.1, 0.0, 0.0]]},
                             {'name': 'OG2', 'mean_distance_nm': 1.4, 'contact_share': 0.8,
                              'positions_nm': [[0.5, 0.0, 0.0], [0.6, 0.0, 0.0]]}]}
    protein = np.array([[0.0, 0.0, 0.0], [0.5, 0.0, 0.0], [1.0, 0.0, 0.0]])
    thresholds = {'rdf_bin_nm': 0.05, 'rdf_rmax_nm': 2.0, 'contact_nm': 0.6, 'water_cutoff_nm': 0.6}

    names = structure.write_figures(tmp_path, rdf=[], contact_groups=[], shape={}, aggregation=None,
                                    thresholds=thresholds, frames=3, sasa=sasa, spatial=spatial,
                                    protein_reference=protein, protein_chains=[np.array([0, 1, 2])])

    assert names == list(structure.FIGURES)
    for name in names:
        path = tmp_path / name
        assert path.is_file(), name
        assert path.stat().st_size > 0, name
        assert path.read_bytes()[:8] == b'\x89PNG\r\n\x1a\n', name
        # One canvas for every per-metric figure: 10x6 in at 150 dpi, so the analysis rows share one aspect.
        with Image.open(path) as image:
            assert image.size == (1500, 900), name


def test_the_report_carries_the_surface_and_the_positions():
    report = structure.build_report(
        leg={'name': 'CG extension MD'}, sampling={}, thresholds={}, micelle={}, shape={}, aggregation=None,
        rdf=[], contacts={}, figures=list(structure.FIGURES), commands=[], caveats=[], protein_present=True,
        sasa={'hydrophilic': {'mean': 30.0}}, spatial={'molecules': [{'name': 'OG1'}]})

    assert report['schema_version'] == 3
    assert report['sasa'] == {'hydrophilic': {'mean': 30.0}}
    assert report['spatial'] == {'molecules': [{'name': 'OG1'}]}
