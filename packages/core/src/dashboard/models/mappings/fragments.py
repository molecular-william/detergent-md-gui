"""Chemistry-first bead types for a molecule the ring templates do not cover.

The automatic candidate's fallback used to ask `suggest_bead`, which matches a published type by size
alone: a lone methyl was offered `TC4` (a carbohydrate ring site) and a four-carbon tail got no type.
Here the type comes from the fragment's own chemistry and is then looked up in the reference index, so
the candidate cites the published Martini 3 lipid (or sugar) it came from. The rules follow the M3
building blocks: a phosphate group is `PO4`/`Q5`, a quaternary ammonium with carbon neighbours is
`NC3`/`Q1`, an all-carbon fragment is `C1`/`SC1`/`TC1`, and a fragment carrying a heteroatom is
`P1`/`SP1`/`TP1`. The type is a suggestion: the candidate stays unvalidated until a person reviews it.
"""
from collections import Counter
from copy import deepcopy

#: The type each fragment chemistry uses, by the bead's size class. The keys are the M3 names.
_CARBON = {'R': 'C1', 'S': 'SC1', 'T': 'TC1'}
_POLAR = {'R': 'P1', 'S': 'SP1', 'T': 'TP1'}


def size_of(atom_ids):
    """The size class a group of this many heavy atoms is written as (the project's four-to-one)."""
    return 'R' if len(atom_ids) >= 4 else 'S' if len(atom_ids) == 3 else 'T'


def _record(bead_type, index):
    """The first published record of this type, in the index's own rank order, or None."""
    for record in index.get('records', []):
        if record.get('type') == bead_type:
            return record
    return None


def _is_quaternary_carbon_nitrogen(atom, atoms, adjacency):
    """A nitrogen bonded to four heavy atoms, all of them carbon: the choline/methylammonium fragment."""
    if (atoms[atom].get('element') or '').upper() != 'N' or len(adjacency[atom]) != 4:
        return False
    return all((atoms[other].get('element') or '').upper() == 'C' for other in adjacency[atom])


def classify(context, atom_ids, adjacency, index):
    """The size, Martini 3 type and evidence for one connected group of heavy atoms."""
    atoms = {atom['id']: atom for atom in context.get('atoms', [])}
    group = sorted(atom_ids)
    elements = Counter((atoms[atom].get('element') or '?').upper() for atom in group)
    size = size_of(group)
    quaternary = any(_is_quaternary_carbon_nitrogen(atom, atoms, adjacency) for atom in group)
    if 'P' in elements and elements.get('O', 0) >= 2 and len(group) >= 4:
        bead_type = 'Q5'
        chemistry = f'{len(group)} heavy atoms carrying phosphorus and oxygen; Martini 3 phosphate bead'
    elif quaternary and elements.get('C', 0) >= 3:
        bead_type = 'Q1'
        chemistry = f'{len(group)} heavy atoms; a quaternary ammonium with carbon neighbours, Martini 3 choline bead'
    elif set(elements) <= {'C'}:
        bead_type = _CARBON[size]
        chemistry = f'{len(group)} carbon heavy atoms; Martini 3 carbon bead'
    else:
        carriers = ', '.join(sorted(set(elements) - {'C'}))
        bead_type = _POLAR[size]
        chemistry = f'{len(group)} heavy atoms carrying {carriers}; Martini 3 polar bead'
    record = _record(bead_type, index)
    suggestion = {'size': size, 'type': bead_type, 'confidence': 'heuristic',
                  'references': [], 'fragment_id': None}
    if record is not None:
        suggestion.update(confidence='reference-match', references=deepcopy(record['references']),
                          fragment_id=record['fragment_id'],
                          reason=f'{chemistry} (type {bead_type} is published in the reference index).')
    else:
        suggestion['reason'] = f'{chemistry} (no published {bead_type} record in the reference index).'
    return suggestion
