"""The preview route answers with the empty micelle's stated radius, and refuses one the adapter would.

The radius is the sphere the head sites are placed on, so `basis.shell_radius_nm` is the reader's number when the
build has no protein. A value outside the adapter's bounds is a malformed request, refused here in the same terms a
queued run would refuse it -- the preview must not draw a run that cannot exist.
"""
from __future__ import annotations

from tests.harness.pdc_fixtures import mapping_candidate

TEMPLATE = 'molecules/Swiss-Param/DDM/micelle_template.json'


def get(dashboard, **query):
    return dashboard.client.get('/api/pdc/preview/placement?' +
                                '&'.join(f'{key}={value}' for key, value in query.items()))


def preview(dashboard, **overrides):
    mapping_candidate(dashboard)
    query = {'template': TEMPLATE, 'molecule_id': 'DDM',
             'mapping_candidate': 'mapping_candidate_fixture.json', 'aggregation_number': 40,
             'placement_mode': 'lattice', 'pdc_seed': 20261013}
    query.update(overrides)
    return get(dashboard, **query)


def test_the_preview_places_the_empty_micelle_on_the_stated_radius(dashboard):
    body = preview(dashboard, radius_nm=5.0).get_json()

    assert body['valid'] is True, body['reasons']
    assert body['basis']['shell_radius_nm'] == 5.0
    assert body['basis']['radius_source'] == 'floor'
    assert body['valid'] is True and body['basis']['box_nm'], 'the cell is measured from the placed sites'
    for axis in range(3):
        assert body['basis']['box_nm'][axis] >= 2.0 * 5.0


def test_a_radius_the_adapter_refuses_is_a_400_naming_the_value_and_the_range(dashboard):
    for refused in ('0.2', '21', 'lots'):
        response = preview(dashboard, radius_nm=refused)

        assert response.status_code == 400, (refused, response.get_data(as_text=True))
        assert 'radius_nm' in response.get_json()['error']
