"""The additive Parameterization builder: tail rule, export names, initial payload and initial-source store rules."""
from __future__ import annotations

import copy

import pytest
from dashboard.models import mappings
from dashboard.models.bonded import generation, parameterization
from dashboard.models.mappings import context as mapping_context
from dashboard.models.sugars import candidate as sugar_candidate
from detergent_validation.models import parameterization_builder as builder

from tests.harness.support import PROJECT_ROOT, parameterization_mapping, parameterization_revision


def context_of(molecule_id):
    family = 'CGenFF' if molecule_id in ('CHAPS', 'FC12', 'FC16') else 'Swiss-Param'
    return mapping_context.build_context(PROJECT_ROOT / 'molecules', molecule_id, family)


@pytest.mark.parametrize('length, groups', [
    (3, (3,)),
    (4, (4,)),
    (5, (5,)),
    (7, (3, 4)),
    (8, (4, 4)),
    (9, (5, 4)),
    (10, (5, 5)),
    (11, (3, 4, 4)),
    (12, (4, 4, 4)),
    (14, (5, 5, 4)),
    (16, (4, 4, 4, 4)),
])
def test_the_v01_tail_rule_table(length, groups):
    assert builder.chunk_tail(length) == groups


def test_c6_is_refused_because_it_needs_adjacent_small_beads():
    with pytest.raises(ValueError, match='C6'):
        builder.chunk_tail(6)


@pytest.mark.parametrize('length', [1, 2])
def test_a_tail_shorter_than_the_smallest_bead_is_refused(length):
    with pytest.raises(ValueError, match='too short'):
        builder.chunk_tail(length)


@pytest.mark.parametrize('length', [n for n in range(3, 31) if n != 6])
def test_no_tail_partition_puts_two_small_beads_side_by_side(length):
    groups = builder.chunk_tail(length)
    assert sum(groups) == length
    assert all(size in (3, 4, 5) for size in groups)
    assert not any(first == 3 and second == 3 for first, second in zip(groups, groups[1:]))


def test_the_automatic_mapping_keeps_ring_beads_and_rechunks_a_c8_tail():
    context = context_of('OM')
    structure = mapping_context.as_structure(context)
    original = sugar_candidate(structure, 'OM')
    mapping = builder.automatic_mapping(context, root=PROJECT_ROOT)
    assert [bead for bead in mapping['beads'] if not bead['name'].startswith('TAIL')] == \
        [bead for bead in original['beads'] if not bead['name'].startswith('TAIL')]
    tails = [bead for bead in mapping['beads'] if bead['name'].startswith('TAIL')]
    assert [tail['atoms'] for tail in tails] == [[1, 2, 3, 4], [5, 6, 7, 8]]
    assert all(tail['size'] == 'R' and tail['type'] == 'C1' for tail in tails)
    # Connections are recomputed from the structure: head S1A bonds the head-side tail bead (TAIL2 here).
    assert ['S1A', 'TAIL2'] in mapping['connections']
    assert ['TAIL1', 'TAIL2'] in mapping['connections']
    assert builder.recipe_summary(mapping, structure) == {
        'family': 'Maltoside', 'rings': 2, 'tail_length': 8, 'tail_groups': [4, 4],
        'tail_rule': '4n -> 4s', 'chains': 1}


def test_c10_is_five_plus_five_regular_beads():
    context = context_of('DM')
    structure = mapping_context.as_structure(context)
    mapping = builder.automatic_mapping(context, root=PROJECT_ROOT)
    tails = [bead for bead in mapping['beads'] if bead['name'].startswith('TAIL')]
    assert [tail['atoms'] for tail in tails] == [[1, 2, 3, 4, 5], [6, 7, 8, 9, 10]]
    assert all(tail['size'] == 'R' and tail['type'] == 'C1' for tail in tails)
    recipe = builder.recipe_summary(mapping, structure)
    assert recipe['tail_length'] == 10
    assert recipe['tail_groups'] == [5, 5]
    assert recipe['tail_rule'] == '4n+2 -> 5+5'


def test_c9_puts_the_five_long_bead_at_the_head_side():
    context = context_of('NG')
    structure = mapping_context.as_structure(context)
    mapping = builder.automatic_mapping(context, root=PROJECT_ROOT)
    tails = {bead['name']: bead for bead in mapping['beads'] if bead['name'].startswith('TAIL')}
    assert len(tails['TAIL2']['atoms']) == 5 and len(tails['TAIL1']['atoms']) == 4
    assert ['S1A', 'TAIL2'] in mapping['connections']
    recipe = builder.recipe_summary(mapping, structure)
    assert recipe['tail_groups'] == [5, 4]
    assert recipe['tail_rule'] == '4n+1 -> 5 then 4s'


def test_c11_puts_the_small_bead_at_the_head_side():
    context = context_of('UDM')
    structure = mapping_context.as_structure(context)
    mapping = builder.automatic_mapping(context, root=PROJECT_ROOT)
    tails = {bead['name']: bead for bead in mapping['beads'] if bead['name'].startswith('TAIL')}
    assert tails['TAIL3']['size'] == 'S' and tails['TAIL3']['type'] == 'SC1'
    assert tails['TAIL3']['atoms'] == [9, 10, 11]
    assert ['S1A', 'TAIL3'] in mapping['connections']
    recipe = builder.recipe_summary(mapping, structure)
    assert recipe['tail_groups'] == [3, 4, 4]
    assert recipe['tail_rule'] == '4n+3 -> 3 then 4s'


@pytest.mark.parametrize('molecule_id, tail', [
    ('FC12', [4, 4, 4]),
    ('FC16', [4, 4, 4, 4]),
])
def test_the_automatic_builder_recognises_a_fos_choline_head(molecule_id, tail):
    context = context_of(molecule_id)
    structure = mapping_context.as_structure(context)
    mapping = builder.automatic_mapping(context, root=PROJECT_ROOT)
    by_type = {}
    for bead in mapping['beads']:
        by_type.setdefault(bead['type'], []).append(bead)
    assert by_type['Q5'][0]['size'] == 'R'
    assert by_type['Q1'][0]['size'] == 'R'
    assert by_type['SP1'][0]['size'] == 'S'
    phosphate = by_type['Q5'][0]['atoms']
    choline = by_type['Q1'][0]['atoms']
    linker = by_type['SP1'][0]['atoms']
    heavy = {atom['id'] for atom in structure['atoms'] if atom['heavy']}
    assert set(phosphate) | set(linker) | set(choline) < heavy
    assert not (set(phosphate) | set(linker) | set(choline)) & {
        atom for bead in mapping['beads'] if bead['name'].startswith('TAIL')
        for atom in bead['atoms']}
    recipe = builder.recipe_summary(mapping, structure)
    assert recipe == {'family': 'Fos-choline', 'rings': 0, 'tail_length': sum(tail),
                      'tail_groups': tail, 'tail_rule': '4n -> 4s', 'chains': 1}
    # Existing saved FC mappings keep the candidate's B/BEAD names; the recipe still reads the tail from
    # chemistry rather than the name prefix.
    legacy = copy.deepcopy(mapping)
    for number, bead in enumerate(legacy['beads'], 1):
        bead['name'] = f'BEAD{number:02d}'
    legacy['connections'] = [[f'BEAD{int(a[1:]):02d}', f'BEAD{int(b[1:]):02d}']
                             for a, b in legacy['connections']]
    assert builder.recipe_summary(legacy, structure)['tail_groups'] == tail


def test_the_automatic_builder_refuses_a_molecule_with_no_sugar_or_fos_choline_head():
    context = {
        'molecule_id': 'XTEST', 'name': 'XTEST', 'path': 'molecules/Swiss-Param/XTEST',
        'atoms': [{'id': 1, 'element': 'C', 'heavy': True, 'xyz': [0.0, 0.0, 0.0]},
                  {'id': 2, 'element': 'O', 'heavy': True, 'xyz': [0.1, 0.0, 0.0]}],
        'bonds': [{'a': 1, 'b': 2}],
        'snapshot': {'molecule_id': 'XTEST', 'family': 'Swiss-Param'},
        'capabilities': {'manual': {'available': True, 'reasons': []},
                         'automatic': {'available': True, 'reasons': []}},
    }
    with pytest.raises(ValueError, match='fos-choline-head'):
        builder.automatic_mapping(context)


def test_export_mapping_renames_every_reference_to_a_bead():
    mapping = {
        'name': 'synthetic', 'molecule_id': 'X', 'molecule_snapshot': {'molecule_id': 'X', 'family': 'Swiss-Param'},
        'beads': [
            {'name': 'A1', 'size': 'S', 'type': 'SP1r', 'atoms': [1, 2]},
            {'name': 'A2', 'size': 'S', 'type': 'SP1r', 'atoms': [3, 4]},
            {'name': 'A3', 'size': 'S', 'type': 'SP1r', 'atoms': [5, 6]},
            {'name': 'VS', 'size': 'T', 'type': 'TC4', 'atoms': [],
             'virtual_site': {'function': 1, 'parents': ['A1', 'A2', 'A3']}},
            {'name': 'A4', 'size': 'R', 'type': 'C1', 'atoms': [7, 8, 9, 10]},
        ],
        'rings': [{'beads': ['A1', 'A2', 'A3'], 'virtual_site': 'VS', 'scale': 1.15}],
        'connections': [['A1', 'A4']],
        'bonded_overrides': [{'section': 'bonds', 'beads': ['A1', 'A4'], 'function': 1,
                              'parameters': [0.3, 5000]}],
    }
    exported = builder.export_mapping(mapping)
    assert [bead['name'] for bead in exported['beads']] == ['B01', 'B02', 'B03', 'B04', 'B05']
    assert exported['beads'][3]['virtual_site']['parents'] == ['B01', 'B02', 'B03']
    assert exported['rings'] == [{'beads': ['B01', 'B02', 'B03'], 'virtual_site': 'B04', 'scale': 1.15}]
    assert exported['connections'] == [['B01', 'B05']]
    assert exported['bonded_overrides'][0]['beads'] == ['B01', 'B05']
    assert mapping['beads'][0]['name'] == 'A1', 'the source mapping is not mutated'


def test_generation_accepts_a_residue_name_and_keeps_mol_as_the_default():
    mapping = {
        'beads': [{'name': 'B01', 'size': 'R', 'type': 'C1', 'atoms': [1]},
                  {'name': 'B02', 'size': 'R', 'type': 'C1', 'atoms': [2]}],
        'connections': [['B01', 'B02']],
    }
    structure = {'molecule_id': 'X',
                 'atoms': [{'id': 1, 'element': 'C', 'heavy': True, 'xyz': [0.0, 0.0, 0.0]},
                           {'id': 2, 'element': 'C', 'heavy': True, 'xyz': [0.3, 0.0, 0.0]}],
                 'bonds': [[1, 2]]}
    terms = [{'kind': 'bonds', 'beads': ['B01', 'B02'], 'function': 1, 'parameters': [0.3, 5000]}]
    default = generation.topology_from_terms(mapping, structure, copy.deepcopy(terms))
    assert '[ moleculetype ]\nMOL 1' in default
    assert '1 C1 1 MOL B01 1 0 72' in default
    custom = generation.topology_from_terms(mapping, structure, copy.deepcopy(terms), residue_name='DDM')
    assert '[ moleculetype ]\nDDM 1' in custom
    assert '1 C1 1 DDM B01 1 0 72' in custom


def test_initial_payload_uses_published_terms_and_mapped_geometry(dashboard):
    root = dashboard.coordinator.ROOT
    context = mapping_context.build_context(root / 'molecules', 'OM')
    candidate = builder.automatic_mapping(context, root=root)
    saved = mappings.save_draft(candidate, context=context)
    mapping, _context = builder.load_saved_mapping(root, saved['file'])

    payload = builder.initial_payload(mapping, root)

    assert payload['engine'] == parameterization.INITIAL_SOURCE == 'initial'
    assert payload['engine_default_source'] == 'published'
    assert payload['aa_reference'] is None
    assert payload['ensemble']['frames'] is None
    assert isinstance(payload['ensemble']['source'], list) and payload['ensemble']['source']
    assert payload['checks'] == {}
    assert payload['builder_version'] == builder.BUILDER_VERSION == '0.1'
    assert payload['options'] == parameterization.normalise_options(mapping)
    assert '[ moleculetype ]\nOM 1' in payload['topology']
    assert ' B01 ' in payload['topology']

    stored = parameterization.save_initial(mapping, payload)
    rows = {(row['kind'], tuple(row['beads'])): row for row in builder.term_rows(stored, mapping)}
    sources = {row['source'] for row in rows.values()}
    assert {'mapping', 'published', 'geometry'} <= sources
    assert rows[('bonds', ('B01', 'B10'))]['source'] == 'geometry', 'the sugar-O joint is mapped geometry'
    assert rows[('angles', ('B02', 'B01', 'B10'))]['source'] == 'geometry'
    assert rows[('constraints', ('B01', 'B02'))]['source'] == 'mapping'
    assert rows[('bonds', ('B09', 'B10'))]['source'] == 'published', 'the tail bond is a published M3 default'
    assert rows[('virtual_sitesn', ('B04',))]['source'] == 'mapping'
    published = [row for row in rows.values() if row['source'] == 'published']
    assert published and all(row.get('references') for row in published)
    located = [ref for row in published for ref in row['references']]
    assert located and all(ref['path'] and isinstance(ref['line'], int) for ref in located)
    assert not rows[('angles', ('B02', 'B01', 'B10'))].get('references'), 'geometry start has no published source'
    ring_beads = [set(ring['beads']) for ring in mapping['rings']]
    assert not [row for row in rows.values()
                if row['kind'] == 'angles' and any(set(row['beads']) <= ring for ring in ring_beads)]

    terms = {(term['kind'], tuple(term['beads'])): term for term in stored['engine_terms']}
    joint = terms[('bonds', ('B01', 'B10'))]['provenance']
    assert joint['fallback'] is True and joint['references'] == []
    joint_angle = terms[('angles', ('B02', 'B01', 'B10'))]['provenance']
    assert joint_angle['fallback'] is True and joint_angle['references'] == []
    for term in stored['engine_terms']:
        for reference in (term.get('provenance') or {}).get('references') or []:
            assert 'references/bartender/' not in reference.get('path', '')
    assert all(not (set(ref['path'] for ref in (term.get('provenance') or {}).get('references') or []))
               or any(path == 'references/martini_v3.0.0_sugars_v2.itp'
                      or path.startswith('references/M3-Lipid-Parameters/')
                      for path in (ref['path'] for ref in (term.get('provenance') or {}).get('references') or []))
               for term in stored['engine_terms'])


def _decimal_places(text):
    return len(text.split('.', 1)[1]) if '.' in text else 0


def test_initial_bond_lengths_and_angles_are_rounded_to_their_precision(dashboard):
    root = dashboard.coordinator.ROOT
    context = mapping_context.build_context(root / 'molecules', 'OM')
    candidate = builder.automatic_mapping(context, root=root)
    saved = mappings.save_draft(candidate, context=context)
    mapping, _context = builder.load_saved_mapping(root, saved['file'])

    payload = builder.initial_payload(mapping, root)

    rows = {(row['kind'], tuple(row['beads'])): row for row in builder.term_rows(payload, mapping)}
    assert rows[('constraints', ('B01', 'B02'))]['parameters'] == ['0.361']
    assert rows[('bonds', ('B01', 'B10'))]['parameters'] == ['0.435', '5000']
    assert rows[('angles', ('B02', 'B01', 'B10'))]['parameters'] == ['125', '25']
    assert rows[('bonds', ('B02', 'B05'))]['parameters'] == ['0.369', '6200']
    assert rows[('angles', ('B01', 'B02', 'B05'))]['parameters'] == ['65', '40']

    for row in rows.values():
        if row['kind'] in ('constraints', 'bonds'):
            assert _decimal_places(row['parameters'][0]) <= 3
        elif row['kind'] == 'angles':
            assert _decimal_places(row['parameters'][0]) <= 1
    for term in payload['engine_terms']:
        if term['kind'] == 'bonds':
            assert _decimal_places(term['parameters'][0]) <= 3
        elif term['kind'] == 'angles':
            assert _decimal_places(term['parameters'][0]) <= 1
    # Force constants keep their stored precision; a published dihedral does too (see the generation test).
    assert rows[('bonds', ('B02', 'B05'))]['parameters'][1] == '6200'
    # OM's two-ring head has no published inter-ring torsion matching its bead types; the old type match across
    # a ring constraint was not a linkage torsion and is no longer emitted.
    assert not any(term['kind'] == 'dihedrals' for term in payload['engine_terms'])


def test_the_initial_source_is_edited_only_as_a_new_revision_and_is_never_a_fit_engine(dashboard):
    candidate = parameterization_mapping()
    payload = parameterization_revision(engine='initial', builder_version='0.1', aa_reference=None,
                                        checks={}, ensemble={'frames': None})
    stored = parameterization.save_initial(candidate, payload)

    assert stored['engine'] == parameterization.INITIAL_SOURCE
    assert parameterization.edit_gate(stored) == {
        'editable': True, 'save_in_place': False,
        'reason': 'an automatic initial parameterization is saved as a new revision'}
    assert 'automatic initial parameterization' in parameterization.describe(stored)
    assert parameterization.ENGINE_LABELS[parameterization.INITIAL_SOURCE] == \
        'Automatic initial parameterization (builder v0.1)'
    assert parameterization.ENGINE_SOURCES[parameterization.INITIAL_SOURCE] == parameterization.INITIAL_SOURCE

    # The old panel's engine picker is the fit engines only; the initial source is not one of them.
    assert [item['value'] for item in parameterization.published()] == ['fast-forward', 'bartender']
    assert parameterization.INITIAL_SOURCE not in parameterization.ENGINES
    assert parameterization.INITIAL_SOURCE in parameterization.REVISION_SOURCES

    with pytest.raises(ValueError, match='save_initial'):
        parameterization.save_initial(candidate, parameterization_revision(engine='fast-forward'))
    with pytest.raises(ValueError, match='save_initial'):
        parameterization.save_initial(candidate, parameterization_revision(engine='bartender'))
    with pytest.raises(ValueError, match='save_initial'):
        parameterization.save_initial(candidate, parameterization_revision(engine='martini-reference'))
    # A fit write door still refuses the initial source.
    with pytest.raises(ValueError, match='fitted'):
        parameterization.save(parameterization_mapping(name='other'), payload)


def test_initial_revision_returns_and_stores_a_starting_frame(dashboard):
    import hashlib

    from dashboard.analysis.runs import structures

    root = dashboard.coordinator.ROOT
    context = mapping_context.build_context(root / 'molecules', 'OM')
    candidate = builder.automatic_mapping(context, root=root)
    saved = mappings.save_draft(candidate, context=context)
    mapping, _context = builder.load_saved_mapping(root, saved['file'])

    payload, coordinates = builder.initial_revision(mapping, root)

    assert set(coordinates) == {'mapped.gro'}
    atoms = structures.read_gro_text(coordinates['mapped.gro'], check_numbering=True, finite_box=True)
    topology = structures.read_moleculetype_text(payload['topology'], source='revision topology')
    assert [atom['name'] for atom in atoms] == list(topology['atoms'])
    box = [float(value) for value in coordinates['mapped.gro'].splitlines()[-1].split()]
    assert len(box) == 3 and all(value > 0 for value in box)

    stored = parameterization.save_initial(mapping, payload, coordinates=coordinates)
    recorded = stored['coordinates']
    assert [item['name'] for item in recorded['files']] == ['mapped.gro']
    stored_coordinates = parameterization.coordinates(mapping)
    path = stored_coordinates['directory'] / 'mapped.gro'
    assert path.read_text() == coordinates['mapped.gro']
    assert recorded['files'][0]['sha256'] == hashlib.sha256(path.read_bytes()).hexdigest()
