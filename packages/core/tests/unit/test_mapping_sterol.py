"""The derived sterol frame: a tetracyclic core drafted as four massive beads and 3out sites.

The M3 sterol's atom-to-bead partition is not installed, so the candidate derives one geometrically and
says so. These tests pin the two properties that make it a frame model rather than a four-to-one draft:
the sites are function 4 with three coefficients, and they carry the atoms they represent.
"""
import pytest
from dashboard.models.mappings import algorithms, sterol
from dashboard.models.mappings.context import as_structure, build_context

from tests.harness.support import PROJECT_ROOT

MOLECULES = PROJECT_ROOT / 'molecules'


@pytest.mark.parametrize('molecule', ('CHAPS', 'GDN'))
def test_a_steroid_gets_a_derived_frame_candidate(molecule):
    if not (MOLECULES / molecule).is_dir():
        pytest.skip(f'molecules/{molecule} is not installed in this checkout')
    context = build_context(MOLECULES, molecule)
    answer = algorithms.generate(context, {})
    assert answer['available'], answer['reasons']
    # GDN also carries its sugar ring sites (function 1); the frame adds function 4 sites beside them.
    sites = [bead for bead in answer['candidate']['beads']
             if bead.get('virtual_site', {}).get('function') == 4]
    assert sites, 'a derived sterol frame needs at least one frame virtual site'
    for site in sites:
        assert len(site['virtual_site']['coefficients']) == 3
        assert site['atoms'], 'a frame site represents an atom group'
    assert any('derived geometrically' in limitation for limitation in answer['candidate']['limitations'])


def test_a_molecule_without_a_steroid_core_gets_no_frame():
    context = build_context(MOLECULES, 'DDM')
    assert sterol.candidate(as_structure(context), 'DDM') is None


def test_a_collinear_frame_is_refused():
    """Three collinear parents cannot define an out-of-plane coefficient; the derivation refuses them."""
    atoms = {1: {'id': 1, 'xyz': [0.0, 0.0, 0.0]}, 2: {'id': 2, 'xyz': [0.2, 0.0, 0.0]},
             3: {'id': 3, 'xyz': [0.4, 0.0, 0.0]}, 4: {'id': 4, 'xyz': [0.2, 0.1, 0.0]},
             5: {'id': 5, 'xyz': [0.1, 0.2, 0.0]}}
    groups = [[1], [2], [3], [4, 5]]
    assert sterol._frame(groups, atoms, {1: set(), 2: set(), 3: set(), 4: {5}, 5: {4}}) == []
