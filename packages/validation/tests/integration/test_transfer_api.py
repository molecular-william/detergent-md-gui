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
    assert body['solvent_options'] == [
        {'id': 'water', 'label': 'Water', 'residue': 'W', 'placement': 'insane', 'requires_insane': True},
        {'id': 'octanol', 'label': 'Octanol', 'residue': 'OCO',
         'placement': 'gmx insert-molecules', 'requires_insane': False},
    ]
    assert len(body['lambdas']) == 19 and body['lambdas'][0] == 0 and body['lambdas'][-1] == 1
    assert body['defaults']['transfer_production_ps'] == 20000.0
    assert body['defaults']['transfer_solvent'] == 'water'
    assert body['defaults']['sc_alpha'] == 0.5
    assert body['defaults']['sc_power'] == 1
    assert body['defaults']['sc_r_power'] == 6
    assert 'transfer_temperature_k' in body['settings_specs']
    assert body['settings_specs']['sc_alpha'] == {'label': 'Soft-core alpha', 'min': 0.001, 'max': 2.0}
    assert body['settings_specs']['sc_power'] == {'label': 'Soft-core power', 'min': 1, 'max': 2}
    assert body['settings_specs']['sc_r_power'] == {'label': 'Soft-core r power', 'min': 6, 'max': 48}
    assert isinstance(body['gpus'], list) and isinstance(body['default_gpus'], list)


def _two_devices(monkeypatch):
    from dashboard.execution import devices
    monkeypatch.setattr(devices, 'detect', lambda *arguments, **keywords: [
        {'index': 0, 'name': 'GPU zero'}, {'index': 1, 'name': 'GPU one'}])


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


def _non_detergent_model(tmp_path, molecule='Maltose'):
    """A saved model whose generic residue is tied to a molecule by its AA reference's manifest.

    With `molecule=None` the reference run has no manifest, so the model resolves to no known molecule and the
    catalogue falls back to the parameterization's own name.
    """
    import hashlib
    import json

    name = 'Maltose-CG-20261216'
    workspace = tmp_path / 'workspace'
    revision = workspace / 'parameterizations' / 'records' / f'{name}.revisions' / '1'
    revision.mkdir(parents=True)
    topology = ("[ moleculetype ]\nLIG1 1\n\n[ atoms ]\n"
                " 1 C1 1 LIG1 B01 1 0.0 72.0\n 2 P4 1 LIG1 B02 2 0.0 72.0\n")
    gro = ("mapped solute\n    2\n"
           "    1LIG1   B01    1   1.000   1.000   1.000\n"
           "    1LIG1   B02    2   2.000   1.000   1.000\n"
           "    3.64428   3.64428   3.64428\n")
    (revision / 'mapped.gro').write_text(gro)
    record = {'name': name, 'current': 1, 'revisions': [{
        'revision': 1, 'topology': topology,
        'aa_reference': {'run_id': 'Maltose-AA-fixture', 'reference_edition': 1},
        'coordinates': {'directory': f'records/{name}.revisions/1',
                        'files': [{'name': 'mapped.gro',
                                   'sha256': hashlib.sha256(gro.encode()).hexdigest()}]}}]}
    records = workspace / 'parameterizations' / 'records'
    (records / f'{name}.json').write_text(json.dumps(record))
    if molecule:
        manifest = workspace / 'runs' / 'Maltose-AA-fixture' / 'manifest.json'
        manifest.parent.mkdir(parents=True)
        manifest.write_text(json.dumps({'molecule_id': molecule}))
    return name


def test_the_catalogue_offers_a_non_detergent_molecule(dashboard, tmp_path):
    name = _non_detergent_model(tmp_path)
    with dashboard.client as c:
        response = c.get('/api/transfer/catalogue')
    assert response.status_code == 200
    body = response.get_json()
    assert [model['record'] for model in body['models']] == [name]
    assert body['models'][0]['molecule'] == 'Maltose'
    assert name not in body['unavailable']


def test_a_non_detergent_molecule_can_launch_a_transfer_run(dashboard, tmp_path):
    name = _non_detergent_model(tmp_path)
    with dashboard.client as c:
        response = c.post('/api/transfer/runs', json={'parameterization': name})
    assert response.status_code == 201, response.get_json()
    body = response.get_json()
    assert body['molecule'] == 'Maltose'
    assert body['windows'] == 19
    assert body['label'] == 'Maltose thermodynamic integration in water'
    job = dashboard.coordinator.lookup(body['run_id'])
    assert job['parameterization']['record'] == name


def test_an_octanol_launch_stores_the_solvent_and_names_it_in_the_default_label(dashboard, tmp_path):
    name = _non_detergent_model(tmp_path)
    with dashboard.client as c:
        response = c.post('/api/transfer/runs', json={'parameterization': name,
                                                      'transfer_solvent': 'octanol'})
    assert response.status_code == 201, response.get_json()
    body = response.get_json()
    assert body['windows'] == 19
    assert body['label'] == 'Maltose thermodynamic integration in octanol'
    job = dashboard.coordinator.lookup(body['run_id'])
    assert job['settings']['transfer_solvent'] == 'octanol'


def test_an_invalid_solvent_is_refused_before_a_job_exists(dashboard, tmp_path):
    name = _non_detergent_model(tmp_path)
    with dashboard.client as c:
        response = c.post('/api/transfer/runs', json={'parameterization': name,
                                                      'transfer_solvent': 'benzene'})
    assert response.status_code == 400
    assert 'transfer_solvent must be one of water, octanol' in response.get_json()['error']


def test_an_unresolved_parameterization_is_still_offered_and_launched(dashboard, tmp_path):
    name = _non_detergent_model(tmp_path, molecule=None)
    with dashboard.client as c:
        catalogue = c.get('/api/transfer/catalogue').get_json()
        response = c.post('/api/transfer/runs', json={'parameterization': name})
    assert [model['record'] for model in catalogue['models']] == [name]
    assert catalogue['models'][0]['molecule'] == name
    assert name not in catalogue['unavailable']
    assert response.status_code == 201, response.get_json()
    assert response.get_json()['molecule'] == name


def test_a_model_whose_current_revision_has_no_frame_offers_its_usable_revision(dashboard, tmp_path):
    import json

    name = _non_detergent_model(tmp_path)
    path = tmp_path / 'workspace' / 'parameterizations' / 'records' / f'{name}.json'
    record = json.loads(path.read_text())
    first = record['revisions'][0]
    record['revisions'].append({'revision': 2, 'topology': first['topology'],
                                'aa_reference': first['aa_reference']})
    record['current'] = record['revisions'][-1]
    path.write_text(json.dumps(record))
    with dashboard.client as c:
        catalogue = c.get('/api/transfer/catalogue').get_json()
        response = c.post('/api/transfer/runs', json={'parameterization': name, 'revision': 1})
    model = catalogue['models'][0]
    assert model['revision'] == 1
    assert model['revisions'] == [{'revision': 1, 'created_at': None, 'current': False}]
    assert response.status_code == 201, response.get_json()
    assert response.get_json()['revision'] == 1


def test_the_water_octanol_panel_offers_the_advanced_mdp_and_mdrun_boxes(dashboard):
    with dashboard.client as c:
        page = c.get('/detergent-validation/water-octanol')
        catalogue = c.get('/api/transfer/catalogue').get_json()
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert 'name="transfer_molecule_class"' in html
    for name in ('transfer_nstlog', 'transfer_nstenergy', 'transfer_nstlist', 'transfer_nstcomm',
                 'transfer_rlist', 'transfer_rcoulomb', 'transfer_rvdw', 'transfer_mdrun_ranks',
                 'transfer_mdrun_stepout', 'transfer_mdrun_nb', 'transfer_mdrun_update',
                 'transfer_solvent', 'transfer_sc_alpha', 'transfer_sc_power', 'transfer_sc_r_power'):
        assert f'name="{name}"' in html, name
    assert catalogue['defaults']['nstlog'] == 1000
    assert catalogue['defaults']['mdrun_nb'] == 'auto'
    assert catalogue['defaults']['mdrun_update'] == 'auto'


def test_the_catalogue_lists_the_published_reference_classes(dashboard):
    with dashboard.client as c:
        body = c.get('/api/transfer/catalogue').get_json()
    classes = {item['id']: item for item in body['classes']}
    assert list(classes) == ['own', 'sugars', 'lipids', 'small-molecules', 'imported']
    assert classes['own'] == {'id': 'own', 'label': 'Own Parameterizations', 'reference': False}
    assert classes['imported']['label'] == 'Imported CG models'
    assert classes['sugars']['label'] == 'M3 Sugars' and classes['sugars']['available'] is True
    assert {'SUCR', 'TREH', 'LAC', 'GLC'} <= {entry['id'] for entry in classes['sugars']['entries']}
    assert classes['lipids']['label'] == 'M3 Lipids' and classes['lipids']['available'] is True
    dopc = next(entry for entry in classes['lipids']['entries'] if entry['id'] == 'DOPC')
    assert dopc['eligible'] is False and 'nonzero bead charge' in dopc['reason']
    assert classes['small-molecules']['label'] == 'M3 Small Molecules'
    assert classes['small-molecules']['available'] is True
    assert 'BENZ' in {entry['id'] for entry in classes['small-molecules']['entries']}


def test_the_catalogue_publishes_the_devices_a_window_pool_can_use(dashboard, monkeypatch):
    _two_devices(monkeypatch)
    with dashboard.client as c:
        body = c.get('/api/transfer/catalogue').get_json()
    assert body['gpus'] == [{'index': 0, 'name': 'GPU zero'}, {'index': 1, 'name': 'GPU one'}]
    assert body['default_gpus'] == [0, 1]


def test_a_transfer_launch_carries_its_gpu_pool_into_the_run_settings(dashboard, monkeypatch):
    _two_devices(monkeypatch)
    with dashboard.client as c:
        response = c.post('/api/transfer/runs', json={
            'molecule_class': 'sugars', 'parameterization': 'SUCR', 'mdrun_gpus': [1, 0]})
    assert response.status_code == 201, response.get_json()
    job = dashboard.coordinator.lookup(response.get_json()['run_id'])
    assert job['settings']['mdrun_gpu'] == 1
    assert job['settings']['mdrun_gpus'] == '1,0'


def test_a_reference_entry_can_launch_a_transfer_run(dashboard):
    with dashboard.client as c:
        response = c.post('/api/transfer/runs', json={'molecule_class': 'sugars', 'parameterization': 'SUCR'})
    assert response.status_code == 201, response.get_json()
    body = response.get_json()
    assert body['molecule'] == 'SUCR' and body['revision'] is None
    assert body['molecule_class'] == 'sugars'
    job = dashboard.coordinator.lookup(body['run_id'])
    block = job['parameterization']
    assert block['molecule_class'] == 'sugars' and block['reference'] == 'SUCR'
    assert block['record'] == 'SUCR' and block['revision'] is None
    assert block['reference_source'] == 'references/martini_v3.0.0_sugars_v2.itp'


def test_a_reference_launch_refuses_a_revision(dashboard):
    with dashboard.client as c:
        response = c.post('/api/transfer/runs', json={'molecule_class': 'sugars', 'parameterization': 'SUCR',
                                                      'revision': 2})
    assert response.status_code == 400
    assert 'read-only form' in response.get_json()['error']


def test_a_charged_reference_entry_is_refused_with_its_reason(dashboard):
    with dashboard.client as c:
        response = c.post('/api/transfer/runs', json={'molecule_class': 'lipids', 'parameterization': 'DOPC'})
    assert response.status_code == 400
    assert 'nonzero bead charge' in response.get_json()['error']


def test_an_unknown_reference_entry_is_refused(dashboard):
    with dashboard.client as c:
        response = c.post('/api/transfer/runs', json={'molecule_class': 'sugars', 'parameterization': 'NOPE'})
    assert response.status_code == 400
    assert 'has no published parameterization named NOPE' in response.get_json()['error']


def test_a_transfer_preset_carries_its_gpu_pool(dashboard, monkeypatch):
    _two_devices(monkeypatch)
    with dashboard.client as c:
        response = c.post('/api/setting-presets', json={
            'name': 'Pooled transfer', 'run_type': 'transfer', 'settings': {'mdrun_gpus': [1, 0]}})
    assert response.status_code == 201, response.get_json()
    settings = response.get_json()['preset']['settings']
    assert settings['mdrun_gpu'] == 1 and settings['mdrun_gpus'] == '1,0'


def test_a_transfer_preset_round_trips_every_setting_including_lambdas(dashboard):
    with dashboard.client as c:
        assert c.get('/api/setting-presets?run_type=transfer').get_json() == {'presets': [], 'default': None}
        response = c.post('/api/setting-presets', json={
            'name': 'Warm transfer', 'run_type': 'transfer',
            'settings': {'transfer_temperature_k': 310, 'transfer_production_ps': 25000,
                         'transfer_equilibration_ps': 1000, 'transfer_box_nm': 8,
                         'transfer_solvent': 'octanol', 'sc_alpha': 0.7, 'sc_power': 2,
                         'sc_r_power': 48,
                         'transfer_lambdas': [0, 0.5, 1], 'nstlog': 50, 'mdrun_nb': 'cpu',
                         'mdrun_update': 'cpu'}})
        assert response.status_code == 201, response.get_json()
        preset = response.get_json()['preset']
        assert preset['run_type'] == 'transfer' and preset['name'] == 'Warm transfer'
        settings = preset['settings']
        assert settings['transfer_temperature_k'] == 310.0
        assert settings['transfer_production_ps'] == 25000.0
        assert settings['transfer_equilibration_ps'] == 1000.0
        assert settings['transfer_box_nm'] == 8.0
        assert settings['transfer_solvent'] == 'octanol'
        assert settings['sc_alpha'] == 0.7
        assert settings['sc_power'] == 2 and settings['sc_r_power'] == 48
        assert settings['transfer_lambdas'] == [0.0, 0.5, 1.0]
        assert settings['nstlog'] == 50 and settings['mdrun_nb'] == 'cpu'
        listed = c.get('/api/setting-presets?run_type=transfer').get_json()
        assert [item['id'] for item in listed['presets']] == [preset['id']]
        patched = c.patch(f"/api/setting-presets/{preset['id']}", json={'is_default': True})
        assert patched.status_code == 200
        assert c.get('/api/setting-presets?run_type=transfer').get_json()['default'] == preset['id']
        deleted = c.delete(f"/api/setting-presets/{preset['id']}")
        assert deleted.status_code == 200
        assert c.get('/api/setting-presets?run_type=transfer').get_json() == {'presets': [], 'default': None}
