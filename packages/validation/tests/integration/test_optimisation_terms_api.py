"""The Optimisation terminal route saves form, pin and added-term changes in one revision."""
from dashboard.models import mappings
from dashboard.models.bonded import parameterization, topology_edit

from tests.harness.support import ddm_moleculetype, parameterization_revision, saved_mapping


def test_the_route_saves_a_conversion_a_pin_and_added_terms_together(dashboard):
    candidate = mappings.save_draft(saved_mapping())
    name = parameterization.address(candidate)
    first = parameterization.save(candidate, parameterization_revision(
        topology=ddm_moleculetype(), terms={'bonds': 4, 'constraints': 6, 'angles': 2, 'dihedrals': 1}))
    response = dashboard.client.post(f'/api/bonded-parameterizations/{name}/terms', json={
        'mode': 'new', 'revision': 1, 'expected_revision': 1,
        'expected_sha256': parameterization.revision_sha256(first), 'terms': [],
        'conversions': [{'beads': ['TAIL2', 'TAIL3'], 'from': 'spring', 'to': 'rigid',
                         'parameters': [0.429374836245]}],
        'pins': [{'beads': ['TAIL2', 'TAIL3'], 'form': 'rigid', 'keep': True}],
        'additions': [
            {'kind': 'bond', 'beads': ['TAIL1', 'S1A'], 'form': 'spring', 'parameters': [0.34, 4000],
             'keep_form': True},
            {'kind': 'dihedral', 'beads': ['TAIL1', 'TAIL2', 'TAIL3', 'S1A'], 'function': 1,
             'parameters': [5, 10, 1]},
        ],
    })
    assert response.status_code == 200, response.get_json()
    current = response.get_json()['current']
    assert current['revision'] == 2
    assert topology_edit.active_pair_form(current['topology'], ['TAIL2', 'TAIL3']) == 'rigid'
    assert topology_edit.active_pair_form(current['topology'], ['TAIL1', 'S1A']) == 'spring'
    assert len(topology_edit.dihedral_rows(current['topology'], ['TAIL1', 'TAIL2', 'TAIL3', 'S1A'])) == 1
    assert {tuple(pin['beads']): pin['form'] for pin in current['form_pins']} == {
        ('TAIL2', 'TAIL3'): 'rigid', ('S1A', 'TAIL1'): 'spring'}
