"""The published Martini 3 lipid set as read-only Bond interactions models.

The model is a transcription of one published moleculetype, never a fit, and the published ITP carries no bead
coordinates: the route lists the beads and terms but has nothing to place. [ atoms ] is rewritten to the run's
`B01..` convention so the browser's topology parser reads the same bead names a fitted revision uses; the bead
type stays the published one. A named b_/a_/d_ term macro is expanded from the set's published ffbonded table,
so a term row reads as a normal numeric GROMACS row; a macro that table does not define stays as published.
"""
from dashboard.models.bonded import lipid_references


def sections(topology):
    """The topology's named sections, each as its rows of fields."""
    current, table = None, {}
    for line in topology.splitlines():
        clean = line.split(';', 1)[0].strip()
        if clean.startswith('['):
            current = clean.strip('[] ').lower()
            table.setdefault(current, [])
        elif clean and current:
            table[current].append(clean.split())
    return table


def test_the_catalogue_lists_every_published_lipid_entry(dashboard):
    response = dashboard.client.get('/api/mappings/references')
    assert response.status_code == 200, response.get_json()
    references = response.get_json()['references']

    # The tracked set is hundreds of entries; an unmanageable subset would be a documented decision, not a silent
    # truncation, so the count and both named molecules are asserted here.
    assert len(references) > 500
    by_id = {row['id']: row for row in references}
    assert {'DOPC', 'POPC'} <= set(by_id)
    assert by_id['DOPC']['file'] == 'reference:DOPC'
    assert by_id['DOPC']['entry'] == 'DOPC'
    assert by_id['DOPC']['kind'] == 'lipid'
    assert by_id['DOPC']['category'] == 'martini_v3.0.0_phospholipids_PC_v2'

    # Sorted by (category, id), and the shared force-field files are not lipid models.
    assert references == sorted(references, key=lambda row: (row['category'], row['id']))
    categories = {row['category'] for row in references}
    assert 'martini_v3.0.0_ffbonded_v2' not in categories
    assert 'martini_v3.0.0_solvents_v1' not in categories
    assert 'martini_v3.0.0_ions_v1' not in categories
    assert 'martini_v3.0.0' not in categories


def test_dopc_answers_the_published_read_only_model(dashboard):
    response = dashboard.client.get('/api/mappings/reference/DOPC')
    assert response.status_code == 200, response.get_json()
    model = response.get_json()['model']

    assert model['read_only'] is True
    assert model['file'] == 'reference:DOPC'
    assert model['molecule_id'] == 'DOPC'
    assert model['reference_entry'] == 'DOPC'
    assert model['kind'] == 'lipid'
    assert model['status'] == 'published-reference'
    assert model['name'] == 'Martini 3 lipid reference · DOPC'
    assert 'no bead coordinates' in model['structure_note']
    assert model['limitations']

    assert [bead['name'] for bead in model['beads']] == [f'B{index:02d}' for index in range(1, 13)]
    assert [bead['type'] for bead in model['beads']] == [
        'Q1', 'Q5', 'SN4a', 'SN4a', 'C1', 'C4h', 'C1', 'C1', 'C1', 'C4h', 'C1', 'C1']
    assert model['connections'][0] == ['B01', 'B02']
    assert ['B02', 'B04'] in model['connections']

    assert model['reference']['path'].endswith(
        'references/M3-Lipid-Parameters/ITPs/martini_v3.0.0_phospholipids_PC_v2.itp')
    assert model['reference']['line'] == 1040
    assert model['reference']['paper_doi'] == '10.1021/acscentsci.5c00755'
    assert len(model['reference']['sha256']) == 64
    shared = model['reference']['ffbonded']
    assert shared['path'].endswith('references/M3-Lipid-Parameters/ITPs/martini_v3.0.0_ffbonded_v2.itp')
    assert len(shared['sha256']) == 64
    assert any('resolved from' in item and 'not refitted' in item for item in model['limitations'])


def test_the_topology_names_atoms_b01_and_keeps_published_types(dashboard):
    model = dashboard.client.get('/api/mappings/reference/DOPC').get_json()['model']
    table = sections(model['topology'])

    assert '[ bonds ]' in model['topology'] and '[ angles ]' in model['topology']
    assert [row[4] for row in table['atoms']] == [f'B{index:02d}' for index in range(1, 13)]
    assert [row[1] for row in table['atoms']] == [bead['type'] for bead in model['beads']]
    # A named macro is expanded to the numeric published row: b_NC3_PO4_def is 1 0.404 7000.0.
    assert table['bonds'][0] == ['1', '2', '1', '0.404', '7000.0']
    # a_NC3_PO4_GL_def is 1 125.0 15.0.
    assert table['angles'][0] == ['1', '2', '3', '1', '125.0', '15.0']


def test_popc_keeps_its_own_published_bead_types(dashboard):
    response = dashboard.client.get('/api/mappings/reference/POPC')
    assert response.status_code == 200, response.get_json()
    model = response.get_json()['model']

    assert model['reference_entry'] == 'POPC'
    assert model['reference']['line'] == 1989
    assert len(model['beads']) == 12
    # POPC's second tail starts with the small SC1 bead where DOPC has C1; that type must survive the rewrite.
    assert model['beads'][8] == {'name': 'B09', 'type': 'SC1'}
    atoms = sections(model['topology'])['atoms']
    assert atoms[8] == ['9', 'SC1', '1', 'POPC', 'B09', '9', '0']


def test_a_macro_the_published_table_does_not_define_is_left_as_published(tmp_path):
    """No number is invented: an unknown named type stays on the row and the limitation names it."""
    itps = tmp_path / 'references' / 'M3-Lipid-Parameters' / 'ITPs'
    itps.mkdir(parents=True)
    (itps / lipid_references.FFBONDED_NAME).write_text(
        '[ bondtypes ]\n#define b_known_def 1 0.5 1000.0\n')
    (itps / 'test_lipids.itp').write_text(
        '[ moleculetype ]\nFAKE 1\n\n[ atoms ]\n'
        '1 C1 1 FAKE A 1 0\n2 C1 1 FAKE B 2 0\n\n'
        '[ bonds ]\n1 2 b_known_def\n2 1 b_unknown_def\n')

    model = lipid_references.model('FAKE', tmp_path)
    table = sections(model['topology'])

    assert table['bonds'][0] == ['1', '2', '1', '0.5', '1000.0']
    assert table['bonds'][1] == ['2', '1', 'b_unknown_def']
    assert any('b_unknown_def' in item and 'could not be resolved' in item
               for item in model['limitations'])
    assert model['reference']['ffbonded']['path'].endswith(lipid_references.FFBONDED_NAME)


def test_an_unknown_non_lipid_id_keeps_the_existing_refusal(dashboard):
    response = dashboard.client.get('/api/mappings/reference/NoSuchMolecule')
    assert response.status_code == 400
    assert response.get_json()['error']
