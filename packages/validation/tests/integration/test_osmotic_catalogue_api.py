"""The catalogue the Osmotic series panel builds its sugar list from.

The panel recomputes nothing: readiness is the server's answer, and the facts that decide it are the molecule's
published Martini 3 sugar reference, saved CG mapping and prepared solute files. They are built here through the
routes the editor and the runner use, so the test says what the route does with them rather than what this machine
happens to hold -- `paths.current()` redirects the mapping store, the runs directory and the solute directory into
the fixture.
"""

from detergent_validation.execution.adapters import osmotic

from tests.harness.validation_fixtures import save_mapping, solute_files

CATALOGUE = '/api/osmotic/catalogue'
# The solute bundle's own files: the Martini solvents file is the workspace install's now, not a bundle file.
SOLUTE_FILES = osmotic.SOLUTE_FILES


def _catalogue(dashboard):
    with dashboard.client as c:
        response = c.get(CATALOGUE)
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()


def _sugar(body, molecule_id):
    return next(item for item in body['sugars'] if item['molecule_id'] == molecule_id)


def test_the_catalogue_names_every_sugar_folder_and_registry_name(dashboard):
    """The registry names four sugars and the repository carries five folders; Lactose is not in the target
    registry (it has no measured target) but the run type's recogniser accounts for it entirely with sugar rings,
    so it is offered too. Every sugar with a published-for Martini 3 entry is ready from that entry; Maltose has
    no published entry and is not. The folder order comes first, and nothing in the registry is dropped."""
    body = _catalogue(dashboard)
    assert [item['molecule_id'] for item in body['sugars']] == [
        'Glucose', 'Lactose', 'Maltose', 'Sucrose', 'Trehalose']
    assert [item['molecule_folder'] for item in body['sugars']] == [True, True, True, True, True]
    assert [item['molecule_family'] for item in body['sugars']] == ['Swiss-Param'] * 5
    assert body['families'] == ['Swiss-Param']
    assert [item['ready'] for item in body['sugars']] == [True, True, False, True, True]
    assert 'DDM' not in [item['molecule_id'] for item in body['sugars']]
    assert body['solute_files'] == list(SOLUTE_FILES)
    assert body['molality_range'] == [0.0, 2.5]
    assert 'failure_policy' not in body, 'the series always carries on; there is no stop choice to advertise'


def test_the_published_reference_is_selectable_without_prepared_files(dashboard):
    """The user should not have to save a mapping or prepare a solute directory for a reference sugar."""
    lactose = _sugar(_catalogue(dashboard), 'Lactose')
    reference = next(item for item in lactose['solute_models']
                     if item['kind'] == 'm3_reference' and item['solute_model_kind'] == 'm3_reference')
    assert reference['id'] == 'reference'
    assert reference['label'] == 'M3 reference — LAC'
    assert reference['entry'] == 'LAC'
    assert reference['ready'] is True and reference['state'] == 'ready'
    assert reference['source'] == 'references/martini_v3.0.0_sugars_v2.itp'
    assert reference['verified'] is True
    assert 'solute_root' not in reference
    assert lactose['molecule_folder'] is True

    glucose = _sugar(_catalogue(dashboard), 'Glucose')
    reference = next(item for item in glucose['solute_models']
                     if item['kind'] == 'm3_reference' and item['solute_model_kind'] == 'm3_reference')
    assert reference['entry'] == 'GLC' and reference['ready'] is True
    assert reference['layout_note'] and 'GAL' in reference['layout_note']

    assert not [item for item in _sugar(_catalogue(dashboard), 'Maltose')['solute_models']
                if item['kind'] == 'm3_reference' and item['solute_model_kind'] == 'm3_reference']


def test_a_carbohydrate_with_no_molecule_folder_is_refused_and_the_blocker_names_it(dashboard, monkeypatch):
    """A registry name with no molecule folder is still listed, with the reason naming the missing folder."""
    from detergent_validation.web.routes import osmotic_catalogue as route

    monkeypatch.setattr(route, '_molecule_folders', lambda root: [])
    glucose = _sugar(_catalogue(dashboard), 'Glucose')
    assert glucose['molecule_folder'] is False
    assert glucose['mappings'] == []
    assert any('No molecule folder' in blocker for blocker in glucose['blockers']), glucose['blockers']
    assert any('molecules/' in blocker for blocker in glucose['blockers']), glucose['blockers']


def test_a_missing_prepared_file_is_named_but_the_reference_keeps_the_sugar_ready(dashboard):
    """The prepared model names its missing file; the published reference still makes the sugar runnable."""
    trehalose = _sugar(_catalogue(dashboard), 'Trehalose')
    assert trehalose['solute_files_missing'] == list(SOLUTE_FILES)
    prepared = next(item for item in trehalose['solute_models'] if item['id'] == 'prepared')
    assert any('missing solute.gro' in blocker for blocker in prepared['blockers']), prepared['blockers']
    assert trehalose['ready'] is True, 'the published reference needs no prepared files'
    # Only some of the files: the count says how many, and the missing list names the one that is not there.
    root = solute_files(dashboard, 'trehalose', files=SOLUTE_FILES)
    (root / 'water.gro').unlink()
    trehalose = _sugar(_catalogue(dashboard), 'Trehalose')
    assert trehalose['solute_files_present'] == len(SOLUTE_FILES) - 1
    assert trehalose['solute_files_missing'] == ['water.gro']
    assert trehalose['ready'] is True


def test_the_solute_root_sits_beside_the_runs_in_the_selected_workspace(dashboard):
    """Resolved by the server and never typed: the fixture's own workspace, not the developer's."""
    maltose = _sugar(_catalogue(dashboard), 'Maltose')
    assert maltose['solute_root'] == str(dashboard.coordinator.RUNS.parent / 'osmotic' / 'maltose')
    assert 'workspace/osmotic/maltose' in maltose['solute_root'].replace('\\', '/')


def test_sucroses_provisional_mapping_never_displaces_the_published_reference(dashboard):
    """The repository's own standing decision, said where it matters rather than in a footnote.

    The provisional mapping never displaces the published reference. With no saved candidate there is nothing to
    call provisional; once one is saved, the sugar stays ready through the reference and the note belongs to the
    mapping, not the series blocker.
    """
    assert _sugar(_catalogue(dashboard), 'Sucrose')['provisional'] is True
    assert not any('provisional' in blocker for blocker in _sugar(_catalogue(dashboard), 'Sucrose')['blockers'])
    save_mapping(dashboard, 'Sucrose')
    sucrose = _sugar(_catalogue(dashboard), 'Sucrose')
    assert sucrose['ready'] is True
    assert not any('provisional' in blocker for blocker in sucrose['blockers']), sucrose['blockers']
    assert [item['name'] for item in sucrose['raw_mappings']] == ['Sucrose carbohydrate paper draft']
    assert _sugar(_catalogue(dashboard), 'Maltose')['provisional'] is False


def test_a_complete_prepared_solute_is_ready_and_a_raw_mapping_is_not_a_solute_model(dashboard):
    """The prepared files are a complete model; a saved mapping without a parameterization is not.

    The box is sized from the topology's own atoms, so the prepared files alone make the sugar ready. A raw
    mapping is still listed (the panel says it was seen), but it is not offered as a selectable solute model.
    """
    assert _sugar(_catalogue(dashboard), 'Maltose')['ready'] is False, 'no solute files yet'
    solute_files(dashboard, 'maltose', files=SOLUTE_FILES)
    prepared = _sugar(_catalogue(dashboard), 'Maltose')
    assert prepared['ready'] is True
    assert any(item['kind'] == 'prepared' and item['ready'] for item in prepared['solute_models'])
    saved = save_mapping(dashboard, 'Maltose')
    maltose = _sugar(_catalogue(dashboard), 'Maltose')
    assert maltose['ready'] is True
    assert [item['file'] for item in maltose['mappings']] == [saved['file']]
    assert maltose['mappings'][0]['name'] == saved['name']
    assert [item['name'] for item in maltose['raw_mappings']] == [saved['name']]
    assert not [item for item in maltose['solute_models'] if item['kind'] == 'parameterized_mapping']


def test_the_prepared_m3_solute_is_labelled_as_the_reference(dashboard):
    """The panel must say M3 reference — LAC when the prepared files are the published topology, not 'prepared'."""
    from dashboard.models.sugars import reference

    root = solute_files(dashboard, 'lactose')
    (root / 'solute.itp').write_text(reference.run_topology('LAC', provenance={
        'path': 'references/martini_v3.0.0_sugars_v2.itp', 'sha256': reference.sha256()}))
    lactose = _sugar(_catalogue(dashboard), 'Lactose')
    prepared = next(item for item in lactose['solute_models'] if item['id'] == 'prepared')
    assert prepared['kind'] == 'm3_reference'
    assert prepared['label'] == 'M3 reference — LAC'
    assert prepared['solute_model_kind'] == 'prepared'


def test_the_standing_setup_is_the_pipelines_own_numbers(dashboard):
    """Shown, never offered: every value is read from the module that decides it."""
    from detergent_validation.execution.adapters import osmotic, osmotic_box, osmotic_mdp

    setup = _catalogue(dashboard)['setup']
    assert setup['box_nm'] == list(osmotic_box.BOX_NM)
    assert setup['dividing_area_nm2'] == osmotic_box.dividing_area_nm2()
    assert setup['confinement_nm'] == osmotic_box.CONFINEMENT_NM
    assert setup['confinement_kj_mol_nm2'] == osmotic_box.CONFINEMENT_KJ_MOL_NM2
    assert setup['restraint_target'] == osmotic_mdp.RESTRAINT_TARGETS[0] == 'com'
    assert [item['value'] for item in setup['restraint_targets']] == list(osmotic_mdp.RESTRAINT_TARGETS)
    assert setup['restraint_kj_mol_nm2'] == osmotic.REFERENCE_RESTRAINT
    assert setup['mdrun_ntomp'] == osmotic.DEFAULTS['mdrun_ntomp']
    assert setup['mdrun_ranks'] == osmotic.DEFAULTS['mdrun_ranks']


def test_the_setup_lists_the_gpu_pool_the_panel_offers(dashboard, monkeypatch):
    from dashboard.execution import devices

    devices.clear_cache()
    monkeypatch.setattr(devices, 'detect', lambda *arguments, **keywords: [
        {'index': 0, 'name': 'GPU zero'}, {'index': 1, 'name': 'GPU one'}])
    try:
        setup = _catalogue(dashboard)['setup']
    finally:
        devices.clear_cache()
    assert setup['gpus'] == [{'index': 0, 'name': 'GPU zero'}, {'index': 1, 'name': 'GPU one'}]
    assert setup['default_gpus'] == [0, 1]
    assert setup['placement'] == 'polyply'


def test_the_defaults_are_the_panels_own_and_the_production_bar_is_the_papers(dashboard):
    """500 ns is what every measured condition in the completed series ran; 500000 ps is the wire value."""
    defaults = _catalogue(dashboard)['defaults']
    assert defaults['duration_ns'] == 500
    assert defaults['production_ps'] == 500000.0
    assert defaults['temperature_k'] == 308.15
    assert defaults['equilibration_ps'] == 10000.0
    assert defaults['output_interval_ps'] == 10.0
    assert defaults['mdrun_ntomp'] == osmotic.DEFAULTS['mdrun_ntomp']
    assert defaults['mdrun_ranks'] == osmotic.DEFAULTS['mdrun_ranks']
    assert defaults['mdrun_cpt'] == osmotic.DEFAULTS['mdrun_cpt']
    assert defaults['attempts_max'] == osmotic.DEFAULTS['osmotic_attempts_max']
