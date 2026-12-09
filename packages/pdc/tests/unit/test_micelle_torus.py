"""The CHARMM-GUI torus's arithmetic: the band, the surface, the Monte Carlo and the cell.

The paper's method is geometry and randomness, so it is tested as geometry and randomness: a sphere for the pure
micelle, a torus about the protein band, sites that never enter the protein, a deterministic draw from the seed, and
`L = max(2(rm+rp), 2 max(rm, max|Z|)) + 2 tw`.
"""
import numpy as np
import pytest
from micelle import torus


def test_a_pure_micelle_is_the_papers_sphere():
    """`rp = 0` turns the torus into the sphere the paper uses for a detergent-only micelle."""
    centres, normals = torus.surface(60, 2.5, 0.0, seed=11)
    assert np.allclose(np.linalg.norm(centres, axis=1), 2.5, atol=1e-9)
    assert np.allclose(np.linalg.norm(normals, axis=1), 1.0, atol=1e-12)
    # Uniform by area: the sample's own centroid is the sphere's centre, within a loose sampling error.
    assert np.linalg.norm(centres.mean(axis=0)) < 0.35


def test_a_torus_has_the_papers_outer_radius_and_height():
    """Heads sit at `rp + rm` from the axis, and the surface never rises above `rm` from the plane."""
    rm, rp = 2.1, 1.4
    centres, normals = torus.surface(400, rm, rp, seed=5)
    radial = np.linalg.norm(centres[:, :2], axis=1)
    assert np.allclose(centres[:, 2].max(), rm, atol=1e-9)
    assert np.allclose(radial.max(), rp + rm, atol=1e-9)
    assert radial.min() >= rp - 1e-9, 'the outer half of the tube, which is the half the paper draws heads on'
    assert np.allclose(np.linalg.norm(normals, axis=1), 1.0, atol=1e-12)


def test_the_band_radius_is_the_larger_of_the_two_measurements():
    """`rp` is the band's mean XY radius or its middle slice's, whichever is larger -- the paper's guard against one
    flared helix inflating the whole micelle."""
    points = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 0.5], [0.5, 0.0, 1.8]])
    measured = torus.band(points, rm=2.0)
    # Band radii 1, 1, 0, 0.5 -> 0.625; the middle slice (|Z| < 0.25) holds only the first bead, radius 1 -> 1,
    # and the paper takes the larger of the two measurements.
    assert measured['rp_nm'] == 1.0
    assert measured['max_abs_axial_nm'] == 1.8
    assert measured['band_beads'] == 4


def test_the_band_is_measured_about_the_frames_axis_and_plane():
    """A non-Z membrane is the same construction in its own frame."""
    points = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 5.0]])
    measured = torus.band(points, rm=1.0, axis=(1.0, 0.0, 0.0), centre_nm=0.0)
    # About +X: the axial coordinate is x, so the radial distances are the YZ radii 0, 1 and 5. All three are in
    # the band (|X| <= 1); the middle slice (|X| < 0.25) holds the last two, mean 3, which is the larger measurement.
    assert measured['rp_nm'] == pytest.approx(3.0)
    assert measured['max_abs_axial_nm'] == 1.0


def test_the_cell_is_the_papers_formula():
    """`L = max(2(rm + rp), 2 max(rm, max|Z|)) + 2 tw`, one cubic edge."""
    assert torus.box(2.0, 3.0, 1.0, 1.5) == 13.0        # 2(2+3) = 10 dominates
    assert torus.box(2.0, 1.0, 5.0, 1.5) == 13.0        # 2 max(2,5) = 10 dominates
    assert torus.box(2.0, 1.0, 1.0, 0.5) == 7.0         # 2 max(2,1) = 4 dominates, +1
    with pytest.raises(ValueError, match='positive'):
        torus.box(0.0, 1.0, 1.0, 1.0)
    with pytest.raises(ValueError, match='water thickness'):
        torus.box(2.0, 1.0, 1.0, 0.0)


def test_the_monte_carlo_is_deterministic_in_the_seed():
    first = torus.sites(None, 2.5, 40, seed=3)
    second = torus.sites(None, 2.5, 40, seed=3)
    other = torus.sites(None, 2.5, 40, seed=4)
    assert np.array_equal(first['centers'], second['centers'])
    assert not np.array_equal(first['centers'], other['centers'])
    assert first['minimum_distance_nm'] > 0.3, 'the soft core spreads the heads rather than leaving a random pile'


def test_a_site_is_never_placed_inside_the_protein():
    """The hard wall is the paper's "not inside the protein"; the rest of the separation is the Monte Carlo."""
    protein = np.array([[0.0, 0.0, 0.0], [0.5, 0.0, 0.0], [0.0, 0.5, 0.0], [0.0, 0.0, 0.5]])
    placement = torus.sites(protein, 2.0, 30, seed=9)
    distance = np.sqrt(((placement['centers'][:, None, :] - protein[None, :, :]) ** 2).sum(axis=2)).min()
    assert distance >= torus.HEAD_CLEARANCE_NM - 1e-9
    assert placement['protein_free'] is False


def test_the_surface_sampling_hits_every_side_of_the_torus():
    """A seed cannot leave a quarter of the torus empty, which a sine/cosine mix-up would."""
    centres, _normals = torus.surface(800, 2.0, 1.0, seed=2)
    assert (centres[:, 0] > 0).any() and (centres[:, 0] < 0).any()
    assert (centres[:, 1] > 0).any() and (centres[:, 1] < 0).any()
    assert (centres[:, 2] > 0).any() and (centres[:, 2] < 0).any()
