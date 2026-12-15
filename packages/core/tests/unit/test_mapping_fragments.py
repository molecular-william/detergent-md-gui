"""The generic fallback's bead types come from the fragment's chemistry, not from its size alone.

The old fallback asked `suggest_bead`, whose index matches by size: a lone methyl was offered `TC4` (a
carbohydrate ring site) and a four-carbon tail got no type. These tests pin the four building blocks the
fallback now follows -- phosphate, choline, carbon and polar -- and the reference it cites when the
published Martini 3 set carries the type.
"""
from dashboard.models.mappings.fragments import classify
from dashboard.models.mappings.references import load_index

from tests.harness.support import PROJECT_ROOT


def context_of(elements, charges=None):
    charges = charges or [0.0] * len(elements)
    return {'atoms': [{'id': index, 'element': element, 'charge': charge, 'heavy': True}
                      for index, (element, charge) in enumerate(zip(elements, charges), 1)]}


def adjacency_of(size, bonds):
    adjacency = {index: set() for index in range(1, size + 1)}
    for first, second in bonds:
        adjacency[first].add(second)
        adjacency[second].add(first)
    return adjacency


def test_a_phosphate_group_is_a_martini_lipid_po4_bead():
    # P with three of its oxygens: the four-heavy-atom PO4 group the M3 lipids publish as Q5.
    context = context_of(['P', 'O', 'O', 'O'])
    answer = classify(context, [1, 2, 3, 4], adjacency_of(4, [(1, 2), (1, 3), (1, 4)]),
                      load_index(PROJECT_ROOT))
    assert (answer['size'], answer['type']) == ('R', 'Q5')
    assert answer['confidence'] == 'reference-match' and answer['references'], answer


def test_a_quaternary_ammonium_with_carbon_neighbours_is_a_choline_bead():
    # N bonded to four carbons, three of them in the group: the choline fragment the M3 lipids publish as Q1.
    context = context_of(['C', 'C', 'C', 'C', 'N'])
    answer = classify(context, [1, 2, 3, 5], adjacency_of(5, [(5, 1), (5, 2), (5, 3), (5, 4)]),
                      load_index(PROJECT_ROOT))
    assert (answer['size'], answer['type']) == ('R', 'Q1')
    assert answer['confidence'] == 'reference-match' and answer['references'], answer


def test_a_quaternary_ammonium_holding_an_oxygen_is_not_a_choline_bead():
    # An amine oxide's nitrogen has an O neighbour: the choline rule must not swallow it.
    context = context_of(['C', 'C', 'C', 'O', 'N'])
    answer = classify(context, [1, 2, 3, 5], adjacency_of(5, [(5, 1), (5, 2), (5, 3), (5, 4)]),
                      load_index(PROJECT_ROOT))
    assert answer['type'] != 'Q1', answer


def test_a_carbon_chain_is_typed_by_its_size():
    index = load_index(PROJECT_ROOT)
    for atoms, size, bead_type in (([1, 2, 3, 4], 'R', 'C1'), ([1, 2, 3], 'S', 'SC1'), ([1, 2], 'T', 'TC1')):
        context = context_of(['C'] * 4)
        answer = classify(context, atoms, adjacency_of(4, [(1, 2), (2, 3), (3, 4)]), index)
        assert (answer['size'], answer['type']) == (size, bead_type), answer


def test_a_polar_fragment_keeps_a_polar_type():
    context = context_of(['C', 'C', 'O'])
    answer = classify(context, [1, 2, 3], adjacency_of(3, [(1, 2), (2, 3)]), load_index(PROJECT_ROOT))
    assert (answer['size'], answer['type']) == ('S', 'SP1'), answer


def test_without_a_published_record_the_type_is_chosen_and_reported_as_a_heuristic():
    # The chemistry choice is not a published-type claim: an index with nothing for Q5 says so.
    context = context_of(['P', 'O', 'O', 'O'])
    answer = classify(context, [1, 2, 3, 4], adjacency_of(4, [(1, 2), (1, 3), (1, 4)]), {})
    assert (answer['size'], answer['type']) == ('R', 'Q5')
    assert answer['confidence'] == 'heuristic'
    assert answer['references'] == [] and answer['fragment_id'] is None
