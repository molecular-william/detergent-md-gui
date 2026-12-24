"""The empty pre-assembled micelle's radius: one setting, end to end through the paths that read it.

`pdc_placement` already took `radius_nm` and `pdc.prepare` already wrote the key; what was missing was the adapter
advertising it, so `web/routes/runs.py` dropped it from a payload. These tests pin the four readers that decide what a
run and its preview do with the number: the adapter's defaults and bounds, the run's recorded settings, the placement's
sphere, and the route/admission pair that must refuse the same values in the same terms.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from dashboard.app import create_app
from dashboard.paths import Paths
from detergent_pdc.execution.adapters import pdc, pdc_box, pdc_placement
from detergent_pdc.web.routes import pdc as pdc_routes
from micelle.registry import load_template
from werkzeug.datastructures import MultiDict

from tests.harness.pdc_fixtures import prepared_run, settings_of
from tests.harness.support import PROJECT_ROOT

TEMPLATE = 'molecules/Swiss-Param/DDM/micelle_template.json'


def test_the_radius_has_one_default_and_one_advertised_range():
    assert pdc.DEFAULTS['radius_nm'] == pdc_placement.DEFAULT_RADIUS_NM == 3.0
    assert pdc.SETTING_SPECS['radius_nm'] == ('Micelle radius (nm)', 1.0, 20.0)


def test_settings_keep_a_stated_radius_and_refuse_one_outside_the_bounds():
    assert pdc.settings_from({'radius_nm': 5})['radius_nm'] == 5.0
    for refused in (0.2, 21):
        with pytest.raises(ValueError, match=r'radius_nm must be between 1\.0 and 20\.0'):
            pdc.settings_from({'radius_nm': refused})


def test_prepare_records_the_stated_radius_in_the_runs_settings(tmp_path):
    """The build reads `settings['radius_nm']`, so the number has to survive `prepare` as the caller stated it."""
    run = prepared_run(tmp_path, settings={'radius_nm': 5.0})

    assert settings_of(run)['radius_nm'] == 5.0


def test_an_empty_micelle_is_placed_on_the_stated_sphere_and_its_box_grows(tmp_path):
    """The sphere is exactly the setting for a protein-free build, and the cell is measured from the placed sites."""
    template = load_template(str(PROJECT_ROOT / TEMPLATE))

    small = pdc_placement.place_detergents(None, template, 24, seed=20261013, radius_nm=3.0)
    large = pdc_placement.place_detergents(None, template, 24, seed=20261013, radius_nm=5.0)

    assert large['valid'], large['issues']
    assert large['shell']['radius_nm'] == 5.0 and large['radius_nm'] == 5.0
    assert large['radius_floor_nm'] == 5.0 and large['radius_source'] == 'floor'
    assert large['centers'] != small['centers'], 'the radius is the geometry, not a label'
    # The cell is `pdc_box`'s own rule over the placed centres: one shared rule, measured twice.
    small_box = pdc_box.initial_box(small['centers'], margin_nm=2.0)
    large_box = pdc_box.initial_box(large['centers'], margin_nm=2.0)
    assert large_box[0] > small_box[0] and large_box[1] > small_box[1], (small_box, large_box)


def choices(**query):
    """The route's own reader, with the panel's spellings and no HTTP around it."""
    return pdc_routes.preview_choices(SimpleNamespace(args=MultiDict({'pdc_seed': '20261013', **query})))


def test_the_preview_reads_the_stated_radius_and_bounds_it_like_the_adapter():
    assert choices()['radius_nm'] == 3.0, 'a blank field is the adapter default, not a zero'
    assert choices(radius_nm='5')['radius_nm'] == 5.0
    for refused in ('0.2', '21', 'lots'):
        with pytest.raises(ValueError, match='radius_nm'):
            choices(radius_nm=refused)


def queue(tmp_path, *, name, **extra):
    app = create_app(Paths(workspace=tmp_path / name), {'TESTING': True, 'DISABLE_COORDINATOR': True})
    payload = {'molecule_id': 'DDM', 'run_type': 'pdc', 'template': TEMPLATE, 'pdc_seed': 20261013,
               'aggregation_number': 24, 'pdc_placement_mode': 'lattice'}
    payload.update(extra)
    return app.test_client().post('/', json=payload)


def test_admission_refuses_a_box_that_cannot_hold_the_stated_micelle(tmp_path):
    """Admission asks the preview's own box question with the payload's radius, not the module constant."""
    refused = queue(tmp_path, name='too-small', radius_nm=5, initial_x_nm=10, initial_y_nm=10, initial_z_nm=10)

    assert refused.status_code == 400, refused.get_data(as_text=True)
    assert 'the starting box cannot hold this system' in refused.json['error']
    assert 'stated x box (10 nm)' in refused.json['error']

    # The same cell fits the default 3.0 nm micelle: the refusal is about the stated radius, not the box alone.
    admitted = queue(tmp_path, name='fits', radius_nm=3, initial_x_nm=10, initial_y_nm=10, initial_z_nm=10)
    assert admitted.status_code == 201, admitted.get_data(as_text=True)
