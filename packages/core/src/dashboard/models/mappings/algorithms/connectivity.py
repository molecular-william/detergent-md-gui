"""The sugar-first connectivity algorithm: the ring layer's beads, then the remainder chunked.

This is the automatic candidate the repository has always built. A recognised pyranose or furanose
is mapped by the paper's fragments, a ring no template covers by the general fragment rules, and
whatever no ring claimed is a TAIL or LINK chunked four heavy atoms at a time, never across a
branch. A molecule with no ring at all falls back to connected fragments typed from the reference
index.
"""
from copy import deepcopy

from ...sugars import candidate as carbohydrate_candidate
from .. import schema

PARAMETERS = {'max_group_heavy_atoms': 4, 'tie_break': 'ascending-aa-id', 'rings': 'sugar-layer'}


def build(context, structure, index):
    """The candidate this molecule gets: a derived sterol frame, the sugar layer, or the fragment fallback."""
    # A steroid's fused carbocyclic core cannot be a four-to-one bead set, so it is drafted as a frame model
    # before the sugar layer sees it. Other molecules are unaffected.
    from .. import sterol
    frame = sterol.candidate(structure, context['molecule_id'])
    if frame is not None:
        return frame
    candidate = carbohydrate_candidate(structure, context['molecule_id'])
    if candidate is not None:
        return candidate
    return _fragments(context, structure, index)


def _fragments(context, structure, index):
    """A molecule with no recognised ring: connected fragments, typed from the reference index."""
    # Deferred so the sugar layer stays out of this module's load-time graph.
    from ...sugars import coords
    from .. import fragments

    atoms, adjacency = coords.graph(structure)
    groups = schema.fragment_groups(structure)
    if any(len(group) < 2 for group in groups):
        # The greedy fill can consume a branch atom before its arms and leave a one-atom group, which this
        # project's validator refuses and no bead size can describe. Re-partition from the leaves instead;
        # only a draft that was already invalid changes, and a component the greedy grouped correctly is
        # left alone.
        groups = [group for component in coords.components(adjacency, set(atoms))
                  for group in coords.connected_chunks(adjacency, component)]
    beads = []
    for number, group in enumerate(groups, 1):
        suggestion = fragments.classify(context, group, adjacency, index)
        beads.append({'name': f'B{number:02d}', 'size': suggestion['size'],
                      'type': suggestion['type'], 'atoms': group, 'suggestion': suggestion})
    return {'name': f"{context['molecule_id']} generic graph draft", 'beads': beads,
            'rings': [], 'connections': coords.connections_for(beads, structure), 'schema_version': 3,
            'molecule_id': context['molecule_id'],
            'molecule_snapshot': deepcopy(context['snapshot']),
            'status': 'candidate-unvalidated', 'martini_version': '3',
            'source_structure': context.get('path', ''),
            'limitations': ['No verified molecule-specific sugar or fragment template matched.']}
