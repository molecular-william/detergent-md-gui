"""The CHARMM-GUI torus as a third pdc initialisation: its settings, its radius constant, its placement and its cell.

The method's own geometry is `test_micelle_torus.py`; this file checks the wiring the paper does not describe: the
adapter advertises the mode and the water thickness, the radius is a per-detergent constant, the placement returns
the torus's own record, and the preview and the build agree about the cell.
"""
from pathlib import Path

import numpy as np
import pytest
from detergent_pdc.execution.adapters import pdc, pdc_box, pdc_placement
from micelle import radii, registry

ROOT = Path(__file__).resolve().parents[4]
TEMPLATE = ROOT / 'molecules' / 'Swiss-Param' / 'DDM' / 'micelle_template.json'


def _template():
    return registry.load_template(TEMPLATE)


def test_the_adapter_advertises_the_third_initialisation_and_its_margin():
    assert pdc.CHOICE_SPECS['pdc_placement_mode'][1] == ('lattice', 'self-assembly', 'charmm-gui')
    assert pdc.DEFAULTS['water_thickness_nm'] == 1.5
    assert pdc.SETTING_SPECS['water_thickness_nm'] == ('Water thickness (nm)', 0.5, 5.0)
    assert pdc_placement.canonical_mode('charmm-gui') == 'charmm-gui'


def test_an_unknown_initialisation_is_refused_rather_than_falling_back_to_the_belt():
    with pytest.raises(ValueError, match='charmm-gui'):
        pdc_placement.canonical_mode('torus')


def test_the_radius_is_a_per_detergent_constant_with_its_provenance():
    table = radii.load(ROOT)
    for detergent in ('DDM', 'DM', 'LMNG', 'NG', 'NM', 'OG'):
        entry = table[detergent]
        assert entry['radius_nm'] > 0 and entry['run_id']
        assert radii.radius(table, detergent)[0] == entry['radius_nm']
    assert radii.radius(table, 'NOT-A-DETERGENT')[1].startswith('the CHARMM-GUI torus needs a measured micelle radius')


def test_a_torus_placement_stands_on_the_torus_and_records_the_geometry():
    protein = np.array([[1.2, 0.0, 0.5], [0.0, 1.2, -0.5], [0.0, 0.0, 2.0]])
    placement = pdc_placement.place_detergents(protein, _template(), 24, 7, mode='charmm-gui',
                                               torus_radius_nm=3.0)
    assert placement['valid'], placement['issues']
    assert placement['mode'] == 'charmm-gui'
    assert placement['placement_shape'] == 'torus'
    assert placement['band'] is None and placement['shell'] is None
    record = placement['torus']
    assert record['rm_nm'] == 3.0 and record['rp_nm'] > 0
    centres = np.asarray(placement['centers'])
    radial = np.linalg.norm(centres[:, :2], axis=1)
    assert radial.max() <= record['rp_nm'] + 3.0 + 1e-6
    distance = np.sqrt(((centres[:, None, :] - protein[None, :, :]) ** 2).sum(axis=2)).min()
    assert distance >= 0.5 - 1e-9


def test_a_torus_without_a_measured_radius_is_refused_by_name():
    placement = pdc_placement.place_detergents([[1.0, 0.0, 0.0]], _template(), 10, 7, mode='charmm-gui')
    assert placement['valid'] is False
    assert any('measured micelle radius' in issue for issue in placement['issues'])


def test_the_torus_cell_is_the_papers_formula_and_a_stated_axis_is_a_floor():
    assert pdc_box.torus_box(2.0, 1.0, 5.0, 1.5) == [13.0, 13.0, 13.0]
    assert pdc_box.torus_box(2.0, 1.0, 5.0, 1.5, initial_x_nm=15.0) == [15.0, 13.0, 13.0]
    assert pdc_box.torus_box(2.0, 1.0, 5.0, 1.5, initial_z_nm=2.0) == [13.0, 13.0, 13.0], 'a small stated axis is widened'


def test_the_preview_and_the_build_share_the_torus_cell_rule():
    """The one `pdc_box.placement_cell` rule both the preview and the build call: the same record gives the same cell."""
    placement = {'torus': {'rm_nm': 2.0, 'rp_nm': 1.0, 'max_abs_axial_nm': 5.0}, 'band': None,
                 'centers': [[0.0, 0.0, 0.0]]}
    box, initial = pdc_box.placement_cell([[0.0, 0.0, 0.0]], placement, None, 2.0, None, shape='rectangular',
                                          water_thickness_nm=1.5)
    assert box['lengths'] == [13.0, 13.0, 13.0] and initial == [13.0, 13.0, 13.0]
    with pytest.raises(ValueError, match='water thickness'):
        pdc_box.placement_cell([[0.0, 0.0, 0.0]], placement, None, 2.0, None, shape='rectangular',
                               water_thickness_nm=None)
