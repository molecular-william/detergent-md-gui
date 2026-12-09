"""The transfer panel's endpoints: the catalogue answers, and a launch without a model is refused.

No simulation is started here. The catalogue's filtering is `transfer.describe`'s (already tested against a fixture
store); these tests pin the HTTP contract the panel posts to.
"""


def test_the_catalogue_answers_with_the_run_types_own_vocabulary(dashboard):
    with dashboard.client as c:
        response = c.get('/api/transfer/catalogue')
    assert response.status_code == 200
    body = response.get_json()
    assert body['solvents'] == ['water', 'octanol']
    assert len(body['lambdas']) == 19 and body['lambdas'][0] == 0 and body['lambdas'][-1] == 1
    assert body['defaults']['transfer_production_ps'] == 20000.0
    assert 'transfer_temperature_k' in body['settings_specs']


def test_a_launch_without_a_parameterization_is_refused(dashboard):
    with dashboard.client as c:
        response = c.post('/api/transfer/runs', json={})
    assert response.status_code == 400
    assert 'parameterization is required' in response.get_json()['error']


def test_a_launch_naming_an_unknown_model_is_refused(dashboard):
    with dashboard.client as c:
        response = c.post('/api/transfer/runs', json={'parameterization': 'no-such-model'})
    assert response.status_code == 400
    assert 'no parameterization revision' in response.get_json()['error']
