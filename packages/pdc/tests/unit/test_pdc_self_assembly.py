"""Self-assembly placement: detergents at random around the protein, and the seed that makes it reproducible.

T6 of the new-run panel plan (`2026-10-12-pdc-new-run-panel.md`). The properties worth pinning are the ones a
reader would otherwise have to trust: the count is exact, every placed detergent sits inside the box the protein is
inserted into and clear of the protein, the seed decides and a different seed does not, the build records which
mode built the system, and the lattice mode is untouched by the arrival of the second one.

The protein fixture is a hollow ellipsoid of beads -- a surface, which is what a real protein bead set is -- so a
random cloud has room to land in without being asked to thread between the atoms.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import numpy as np
import pytest
from detergent_pdc.execution.adapters import pdc, pdc_box, pdc_placement
from micelle.packing import pack_micelle
from micelle.registry import load_template

from tests.harness.pdc_fixtures import candidate_file, settings_of, system_stage, write_cg_pdb
from tests.harness.support import PROJECT_ROOT

MARGIN_NM = 2.0
INITIAL_Z_NM = 6.0
MOLECULE_ROOT = PROJECT_ROOT / 'molecules'


def _template(tmp_path):
    (tmp_path / 'x.pdb').write_text('')
    (tmp_path / 'x.itp').write_text('')
    path = tmp_path / 'x.json'
    path.write_text(json.dumps({'name': 'X', 'residue': 'X', 'beads': [{'name': 'B1'}, {'name': 'B2'}],
                                'coordinates': 'x.pdb', 'topology': 'x.itp', 'tail_direction': [0, 0, -1]}))
    return load_template(path)


def _protein(axes=(2.0, 2.0, 1.0), rings=6, spokes=12):
    """A hollow ellipsoid of beads: the surface a membrane protein presents, with free volume inside and out."""
    points = []
    for ring in range(1, rings):
        theta = np.pi * ring / rings
        for spoke in range(spokes):
            phi = 2 * np.pi * spoke / spokes
            points.append([axes[0] * np.sin(theta) * np.cos(phi),
                           axes[1] * np.sin(theta) * np.sin(phi),
                           axes[2] * np.cos(theta)])
    return [[round(float(value), 6) for value in point] for point in points]


# The existing lattice test's three-point protein, kept small on purpose: this module pins that the *lattice* still
# means exactly what it meant, so it is checked against the builder's own generator rather than against numbers here.
TINY = [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]]


def test_self_assembly_places_exactly_n_inside_the_box_and_clear_of_the_protein(tmp_path):
    protein = _protein()
    placed = pdc_placement.place_detergents(protein, _template(tmp_path), 20, seed=11, mode='self-assembly',
                                            margin_nm=MARGIN_NM, initial_z_nm=INITIAL_Z_NM)

    assert placed['valid'], placed['issues']
    assert placed['mode'] == 'self-assembly'
    assert len(placed['centers']) == 20, 'the requested count is the count that is placed'

    points = np.asarray(protein)
    centres = np.asarray(placed['centers'])
    half = np.asarray(pdc_box.initial_box(protein, margin_nm=MARGIN_NM, initial_z_nm=INITIAL_Z_NM)) / 2
    middle = points.mean(0)
    for centre in centres:
        assert np.linalg.norm(centre - points, axis=1).min() >= pdc_placement.MIN_CLEARANCE_NM, \
            'a detergent overlapping the protein is not a placement'
        assert (np.abs(centre - middle) <= half + 1e-9).all(), 'every detergent is inside the box it was placed in'
    assert placed['protein_clearance_nm'] >= pdc_placement.MIN_CLEARANCE_NM
    # The builder's own overlap gate has to pass too, or the placement is one it would have refused.
    assert not any('overlap' in issue for issue in placed['issues']), placed['issues']


def test_the_placement_region_is_the_stated_cell_inset_by_the_placement_margin(tmp_path):
    """The cloud is drawn inside a box `placement_margin_nm` smaller than the cell in total, so half of it comes off
    each wall. The cell itself is the stated one -- 20 x 20 x 6 nm -- and only the region the sampler draws in shrinks.
    """
    placed = pdc_placement.place_detergents(_protein(), _template(tmp_path), 20, seed=11, mode='self-assembly',
                                            margin_nm=MARGIN_NM, initial_z_nm=6.0,
                                            initial_x_nm=20.0, initial_y_nm=20.0, placement_margin_nm=2.0)

    assert placed['valid'], placed['issues']
    centres = np.asarray(placed['centers'])
    half = np.array([20.0, 20.0, 6.0]) / 2.0 - 2.0 / 2.0
    assert (np.abs(centres) <= half + 1e-9).all(), (centres.min(axis=0), centres.max(axis=0))


def test_without_the_placement_margin_the_region_reaches_the_full_cell(tmp_path):
    """0 is the cell's own extent, which is every run before the setting: the seed's draw reaches a z wall the inset
    region would have kept it away from."""
    placed = pdc_placement.place_detergents(_protein(), _template(tmp_path), 20, seed=11, mode='self-assembly',
                                            margin_nm=MARGIN_NM, initial_z_nm=6.0,
                                            initial_x_nm=20.0, initial_y_nm=20.0, placement_margin_nm=0.0)

    centres = np.asarray(placed['centers'])
    assert (np.abs(centres) <= np.array([10.0, 10.0, 3.0]) + 1e-9).all()
    assert (np.abs(centres[:, 2]) > 2.0 + 1e-9).any(), 'the full-cell region is not the inset one'


def test_a_placement_margin_that_leaves_no_room_names_the_margin_and_the_dimension(tmp_path):
    with pytest.raises(ValueError, match=r'10 nm.*6 nm z'):
        pdc_placement.place_detergents(_protein(), _template(tmp_path), 4, seed=1, mode='self-assembly',
                                       initial_z_nm=6.0, initial_x_nm=20.0, initial_y_nm=20.0,
                                       placement_margin_nm=10.0)


def test_a_micelle_that_states_its_box_is_inset_by_the_placement_margin(tmp_path):
    placed = pdc_placement.place_detergents(None, _template(tmp_path), 12, seed=3, mode='self-assembly',
                                            initial_x_nm=20.0, initial_y_nm=20.0, initial_z_nm=6.0,
                                            placement_margin_nm=2.0)

    centres = np.asarray(placed['centers'])
    assert (np.abs(centres) <= np.array([9.0, 9.0, 2.0]) + 1e-9).all(), (centres.min(axis=0), centres.max(axis=0))


def test_a_micelle_that_states_no_box_keeps_its_radius_cube(tmp_path):
    """No stated axis means the cell is derived from the cloud itself, so there is no cell to inset: the margin is
    ignored and the radius cube stands, byte for byte (the docstring of `_self_assemble` says so)."""
    template = _template(tmp_path)
    inset = pdc_placement.place_detergents(None, template, 12, seed=3, mode='self-assembly',
                                           placement_margin_nm=2.0)
    plain = pdc_placement.place_detergents(None, template, 12, seed=3, mode='self-assembly')

    assert inset['centers'] == plain['centers']


def test_the_seed_decides_a_self_assembled_placement(tmp_path):
    first = pdc_placement.place_detergents(_protein(), _template(tmp_path), 16, seed=5, mode='self-assembly')
    again = pdc_placement.place_detergents(_protein(), _template(tmp_path), 16, seed=5, mode='self-assembly')
    other = pdc_placement.place_detergents(_protein(), _template(tmp_path), 16, seed=6, mode='self-assembly')

    assert first['centers'] == again['centers'], 'the same seed rebuilds the same placement'
    assert first['centers'] != other['centers'], 'a different seed is a different build'


def test_an_empty_micelle_self_assembles_by_the_same_path(tmp_path):
    placed = pdc_placement.place_detergents(None, _template(tmp_path), 12, seed=3, mode='self-assembly')

    assert placed['valid'] and placed['protein_free']
    assert placed['mode'] == 'self-assembly'
    assert len(placed['centers']) == 12 and placed['protein_clearance_nm'] is None


def test_the_lattice_stays_the_default_and_still_means_the_lattice(tmp_path):
    default = pdc_placement.place_detergents(TINY, _template(tmp_path), 12, seed=7)
    named = pdc_placement.place_detergents(TINY, _template(tmp_path), 12, seed=7, mode='lattice')
    centres, _ = pack_micelle(np.asarray(TINY), None, 12, 7, radius=pdc_placement.DEFAULT_RADIUS_NM)

    assert default['mode'] == 'lattice', 'an unstated mode is the behaviour every existing run had'
    assert default['centers'] == named['centers'] == centres.tolist()


def test_an_unknown_mode_is_refused_rather_than_guessed(tmp_path):
    with pytest.raises(ValueError, match='mode'):
        pdc_placement.place_detergents(TINY, _template(tmp_path), 4, seed=1, mode='brownian')


# --- the build: which mode the system was built in, recorded where the run's readers look ---------------------------------

TEMPLATE = {
    'name': 'DDM', 'residue': 'DDM', 'coordinates': 'results/MMFF/lig1.pdb',
    'topology': 'results/MMFF/lig1.itp', 'beads': [{'name': 'TAIL1', 'type': 'C1', 'role': 'tail'},
                                                   {'name': 'HEAD', 'type': 'SN6', 'role': 'head'}],
}
PROTEIN_ITP = '[ moleculetype ]\nPROT 1\n\n[ atoms ]\n1 C1 1 PROT B01 1 0 72\n'


def _prepared_run(tmp_path: Path, *, placement_mode=None, aggregation_number=8):
    """A run prepared through the adapter, with the CG protein already in place so martinize2 never runs."""
    root = tmp_path / 'root'
    (root / 'molecules').mkdir(parents=True)
    shutil.copytree(MOLECULE_ROOT / 'Swiss-Param' / 'DDM', root / 'molecules' / 'Swiss-Param' / 'DDM')
    (root / 'molecules' / 'Swiss-Param' / 'DDM' / 'protein.pdb').write_text('ATOM      1  CA  ALA A   1       0.000   0.000   0.000\n')
    (root / 'molecules' / 'Swiss-Param' / 'DDM' / 'micelle_template.json').write_text(json.dumps(TEMPLATE))
    run = tmp_path / 'run'
    run.mkdir()
    settings = {'seed': 20260930, 'aggregation_number': aggregation_number}
    if placement_mode is not None:
        settings['placement_mode'] = placement_mode
    pdc.prepare(run, protein='molecules/Swiss-Param/DDM/protein.pdb', template='molecules/Swiss-Param/DDM/micelle_template.json',
                settings=settings, project_root=root, mapping=candidate_file(tmp_path))
    stage = system_stage(run)
    ellipsoid = _protein()
    write_cg_pdb(stage / 'cg' / 'protein_cg.pdb',
                 [(1, 'PRO', f'B{index:02d}', point) for index, point in enumerate(ellipsoid, 1)])
    # martinize2's own output: the itp is named after its molecule type, and its `protein.top` lists it.
    (stage / 'cg' / 'PROT.itp').write_text(PROTEIN_ITP)
    (stage / 'cg' / 'protein.top').write_text('#include "martini.itp"\n#include "PROT.itp"\n\n[ system ]\nTitle\n\n'
                                              '[ molecules ]\nPROT    1\n')
    return run, stage


def test_a_self_assembled_build_records_its_mode_in_the_report_and_the_manifest(tmp_path):
    """The mode is provenance: a reader has to be able to tell which build made the system, without re-deriving it."""
    from detergent_pdc.execution.scripts import pdc_build

    run, stage = _prepared_run(tmp_path, placement_mode='self-assembly')

    code = pdc_build.build(stage)

    assert code == 0, 'the placement path with a mapping is the one that finishes'
    report = json.loads((stage / pdc.REPORT_NAME).read_text())
    assert report['placement_mode'] == 'self-assembly'
    assert report['placed_detergents'] == 8 and report['placement_issues'] == []
    assert report['protein_clearance_nm'] >= pdc_placement.MIN_CLEARANCE_NM
    settings = json.loads((stage / pdc.SETTINGS_NAME).read_text())
    assert settings['placement_mode'] == 'self-assembly'
    manifest = json.loads((run / 'manifest.json').read_text())
    assert manifest['settings']['placement_mode'] == 'self-assembly', 'the run manifest carries the mode'


def test_the_lattice_is_what_a_build_does_when_no_mode_is_stated(tmp_path):
    from detergent_pdc.execution.scripts import pdc_build

    run, stage = _prepared_run(tmp_path)

    code = pdc_build.build(stage)

    assert code == 0
    report = json.loads((stage / pdc.REPORT_NAME).read_text())
    assert report['placement_mode'] == 'lattice'
    manifest = json.loads((run / 'manifest.json').read_text())
    assert manifest['settings']['placement_mode'] == 'lattice'


def test_a_missing_placement_margin_builds_the_old_region(tmp_path):
    """A settings file written before the key existed has none; the build reads it as 0.0, so the cloud is the region
    that run was placed with -- not the new 2 nm default. Stating 0.0 rebuilds exactly the same system."""
    from detergent_pdc.execution.scripts import pdc_build

    run, stage = _prepared_run(tmp_path, placement_mode='self-assembly')
    settings = json.loads((stage / pdc.SETTINGS_NAME).read_text())
    assert settings['placement_margin_nm'] == 2.0, 'a new run records the default'
    assert pdc_build.build(stage) == 0
    new_default = (stage / 'system.gro').read_bytes()

    old = {key: value for key, value in settings.items() if key != 'placement_margin_nm'}
    (stage / pdc.SETTINGS_NAME).write_text(json.dumps(old))
    assert pdc_build.build(stage) == 0
    missing = (stage / 'system.gro').read_bytes()
    assert json.loads((stage / pdc.REPORT_NAME).read_text())['placement_margin_nm'] == 0.0

    (stage / pdc.SETTINGS_NAME).write_text(json.dumps({**old, 'placement_margin_nm': 0.0}))
    assert pdc_build.build(stage) == 0

    assert (stage / 'system.gro').read_bytes() == missing, 'a missing key is 0.0, not the new default'
    assert missing != new_default, 'the new default does inset the region'


def _minimal_root(tmp_path: Path) -> Path:
    root = tmp_path / 'root'
    (root / 'molecules').mkdir(parents=True)
    shutil.copytree(MOLECULE_ROOT / 'Swiss-Param' / 'DDM', root / 'molecules' / 'Swiss-Param' / 'DDM')
    (root / 'molecules' / 'Swiss-Param' / 'DDM' / 'micelle_template.json').write_text(json.dumps(TEMPLATE))
    return root


def test_the_panels_spelling_of_the_mode_reaches_the_builders_own(tmp_path):
    """The panel sends `pdc_placement_mode`; the settings file is spelled for the builder, as every other field is."""
    root = _minimal_root(tmp_path)
    run = tmp_path / 'run'
    run.mkdir()

    pdc.prepare(run, template='molecules/Swiss-Param/DDM/micelle_template.json',
                settings={'seed': 20260930, 'aggregation_number': 4, 'pdc_placement_mode': 'self-assembly'},
                project_root=root)

    settings = settings_of(run)
    assert settings['placement_mode'] == 'self-assembly'
    manifest = json.loads((run / 'manifest.json').read_text())
    assert manifest['settings']['placement_mode'] == 'self-assembly'


def test_a_build_refuses_an_unknown_placement_mode_at_admission(tmp_path):
    root = _minimal_root(tmp_path)
    (tmp_path / 'run').mkdir()

    with pytest.raises(ValueError, match='mode'):
        pdc.prepare(tmp_path / 'run', template='molecules/Swiss-Param/DDM/micelle_template.json', project_root=root,
                    settings={'seed': 1, 'pdc_placement_mode': 'brownian'})
