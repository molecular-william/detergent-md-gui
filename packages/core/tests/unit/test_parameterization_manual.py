"""The manual parameterization source: append-only saves, edit gate, provenance and term edits."""
from __future__ import annotations

import copy

import pytest
from dashboard.models.bonded import parameterization

TOPOLOGY = """[ moleculetype ]
MOL 1

[ atoms ]
1 C1 1 MOL B01 1 0 72
2 C1 1 MOL B02 2 0 72
3 C1 1 MOL B03 3 0 72
4 C1 1 MOL B04 4 0 72
5 TC4 1 MOL B05 5 0 0

[ constraints ]
1 2 1 0.310

[ bonds ]
2 3 1 0.320 5000
3 4 1 0.330 5000

[ angles ]
1 2 3 1 120 25

[ dihedrals ]
1 2 3 4 1 -100 10 2

[ virtual_sitesn ]
5 1 1 2 3
"""

OPTIONS = {'constraints_threshold': 10000.0, 'temperature_k': 300.0,
           'torsion_model': 'legacy', 'torsion_scale': 1.0}


def mapping(name='manual-model', **overrides):
    candidate = {
        'name': name,
        'beads': [{'name': f'B0{i}'} for i in range(1, 6)],
        'rings': [{'beads': ['B01', 'B02', 'B03'], 'scale': 1.15}],
        'connections': [['B02', 'B03'], ['B03', 'B04']],
    }
    candidate.update(overrides)
    return candidate


def payload(**overrides):
    body = {
        'engine': parameterization.MANUAL_SOURCE,
        'topology': TOPOLOGY,
        'options': OPTIONS,
        'ensemble': {'frames': None, 'source': ['the saved mapping']},
        'aa_reference': None,
        'engine_terms': [
            {'kind': 'bonds', 'beads': ['B02', 'B03'], 'provenance': {'fallback': False}},
            {'kind': 'bonds', 'beads': ['B03', 'B04'], 'provenance': {'fallback': False}},
            {'kind': 'angles', 'beads': ['B01', 'B02', 'B03'], 'provenance': {'fallback': True}},
        ],
        'engine_default_source': 'published',
        'checks': {},
        'edited_terms': [],
    }
    body.update(overrides)
    return body


def test_manual_is_a_revision_source_and_save_manual_is_append_only():
    assert parameterization.MANUAL_SOURCE == 'manual'
    assert 'manual' in parameterization.REVISION_SOURCES
    assert parameterization.ENGINE_LABELS['manual'] == 'Manual parameterization'
    assert parameterization.ENGINE_SOURCES['manual'] == 'manual'
    assert [item['value'] for item in parameterization.published()] == ['fast-forward', 'bartender']
    assert 'manual' not in parameterization.ENGINES

    candidate = mapping()
    first = parameterization.save_manual(candidate, payload())
    second = parameterization.save_manual(candidate, payload())

    assert first['engine'] == 'manual' and first['revision'] == 1
    assert second['revision'] == 2
    assert [item['revision'] for item in parameterization.document(candidate)['revisions']] == [1, 2]
    assert parameterization.current(candidate)['engine'] == 'manual'


@pytest.mark.parametrize('engine', ['fast-forward', 'bartender', 'initial', 'martini-reference', 'unknown'])
def test_save_manual_accepts_only_the_manual_source(engine):
    with pytest.raises(ValueError, match='save_manual'):
        parameterization.save_manual(mapping(), payload(engine=engine))


def test_the_fit_door_still_refuses_the_manual_source():
    with pytest.raises(ValueError, match='fitted'):
        parameterization.save(mapping('other-model'), payload())


def test_save_manual_refuses_a_name_another_model_holds_unless_overwrite_is_asked():
    first = mapping()
    parameterization.save_manual(first, payload())
    second = copy.deepcopy(mapping())
    second['beads'][0]['label'] = 'v'
    with pytest.raises(parameterization.NameConflict) as conflict:
        parameterization.save_manual(second, payload())
    assert conflict.value.existing == 'manual-model'
    replaced = parameterization.save_manual(second, payload(), overwrite=True)
    assert replaced['revision'] == 1
    assert parameterization.one('manual-model')['revision'] == 1


def test_a_manual_revision_is_editable_but_never_saved_in_place():
    edited = [{'id': 'bonds:1', 'kind': 'bonds', 'beads': ['B02', 'B03'], 'function': '1',
               'before': [0.32, 5000], 'after': [0.33, 6000], 'at': '2026-12-15T00:00:00+00:00'}]
    stored = parameterization.save_manual(mapping(), payload(edited_terms=edited))

    assert parameterization.edit_gate(stored) == {
        'editable': True, 'save_in_place': False,
        'reason': 'a manual parameterization is saved as a new revision'}
    with pytest.raises(parameterization.Refused, match='manual parameterization is saved as a new revision'):
        parameterization.save_terms(
            mapping(), mode='in_place', edits=[{'id': 'bonds:1', 'parameters': [0.33, 6000]}],
            revision=1, expected_revision=1,
            expected_sha256=parameterization.revision_sha256(stored))


def test_manual_describe_names_the_source_and_edit_count():
    stored = parameterization.save_manual(mapping(), payload(edited_terms=[
        {'id': 'bonds:1', 'kind': 'bonds', 'beads': ['B02', 'B03'], 'function': '1',
         'before': [0.32, 5000], 'after': [0.33, 6000], 'at': '2026-12-15T00:00:00+00:00'}],
        base_revision=1))
    sentence = parameterization.describe(stored)

    assert 'manual parameterization' in sentence
    assert 'from revision 1' in sentence
    assert '1 edited term' in sentence


def test_manual_sources_keep_base_provenance_and_mark_only_edited_rows_manual():
    stored = parameterization.save_manual(mapping(), payload(edited_terms=[
        {'id': 'bonds:1', 'kind': 'bonds', 'beads': ['B02', 'B03'], 'function': '1',
         'before': [0.32, 5000], 'after': [0.33, 6000], 'at': '2026-12-15T00:00:00+00:00'}]))
    sources = {row['id']: row['source'] for row in stored['sources']}

    assert sources['constraints:1'] == 'mapping'
    assert sources['bonds:1'] == 'manual'
    assert sources['bonds:2'] == 'published'
    assert sources['angles:1'] == 'geometry'
    assert sources['dihedrals:1'] == 'published'
    assert sources['virtual_sitesn:1'] == 'mapping'


def test_apply_term_edits_rewrites_all_four_editable_kinds_and_refuses_unknown_rows():
    edits = [
        {'id': 'constraints:1', 'parameters': [0.42]},
        {'id': 'bonds:1', 'parameters': [0.32, 6000]},
        {'id': 'angles:1', 'parameters': [130.5, 30]},
        {'id': 'dihedrals:1', 'parameters': [-90.5, 20, 3]},
    ]

    rewritten, validated = parameterization.apply_term_edits(TOPOLOGY, edits)

    assert '1 2 1 0.42' in rewritten
    assert '2 3 1 0.32 6000' in rewritten
    assert '1 2 3 1 130.5 30' in rewritten
    assert '1 2 3 4 1 -90.5 20 3' in rewritten
    assert '3 4 1 0.330 5000' in rewritten, 'an unedited row is unchanged'
    assert validated['constraints:1']['before'] == [0.31]
    assert validated['bonds:1']['before'] == [0.32, 5000]
    assert validated['dihedrals:1']['parameters'] == [-90.5, 20.0, 3]
    assert parameterization.apply_term_edits(TOPOLOGY, []) == (TOPOLOGY, {})

    with pytest.raises(ValueError, match='No editable term'):
        parameterization.apply_term_edits(TOPOLOGY, [{'id': 'bonds:9', 'parameters': [0.3, 5000]}])
    with pytest.raises(ValueError, match="virtual site's"):
        parameterization.apply_term_edits(TOPOLOGY, [{'id': 'virtual_sitesn:1', 'parameters': []}])
    with pytest.raises(ValueError, match='length'):
        parameterization.apply_term_edits(TOPOLOGY, [{'id': 'constraints:1', 'parameters': [3.0]}])
    with pytest.raises(ValueError, match='Duplicate'):
        parameterization.apply_term_edits(TOPOLOGY, [
            {'id': 'bonds:1', 'parameters': [0.3, 5000]},
            {'id': 'bonds:1', 'parameters': [0.31, 5000]},
        ])


def test_apply_term_edits_applies_a_rounding_callback_before_rewriting():
    rewritten, validated = parameterization.apply_term_edits(
        TOPOLOGY,
        [{'id': 'angles:1', 'parameters': [147.234, 25.555]},
         {'id': 'bonds:1', 'parameters': [0.512345, 1234.5678]}],
        round_parameters=lambda kind, function, values: (
            [round(values[0], 1), *values[1:]] if kind in ('angles', 'dihedrals')
            else [round(values[0], 3), *values[1:]]))

    assert '1 2 3 1 147.2 25.555' in rewritten
    assert '2 3 1 0.512 1234.5678' in rewritten
    assert validated['angles:1']['parameters'] == [147.2, 25.555]


def test_merge_edited_terms_keeps_the_earlier_history_and_records_the_new_after():
    existing = [{'id': 'bonds:2', 'kind': 'bonds', 'beads': ['B03', 'B04'], 'function': '1',
                 'before': [0.33, 5000], 'after': [0.34, 5100], 'at': '2026-12-14T00:00:00+00:00'}]
    _rewritten, validated = parameterization.apply_term_edits(
        TOPOLOGY, [{'id': 'bonds:1', 'parameters': [0.32, 6000]}])
    merged = parameterization.merge_edited_terms(existing, validated)

    assert {row['id'] for row in merged} == {'bonds:1', 'bonds:2'}
    assert next(row for row in merged if row['id'] == 'bonds:1')['after'] == [0.32, 6000]
    assert next(row for row in merged if row['id'] == 'bonds:2')['before'] == [0.33, 5000]


def test_a_manual_clone_keeps_its_source_coordinates_and_histograms():
    """An edited initial revision still carries the stored frame and reference histograms a run reads."""
    coordinates = {'directory': 'records/manual-model.revisions/1', 'files': [
        {'name': 'mapped.gro', 'sha256': 'aa' * 32}]}
    distributions = {'directory': 'records/manual-model.revisions/1', 'files': [
        {'name': 'B02_B05_bonds_distr.dat', 'sha256': 'bb' * 32}]}
    first = parameterization.save_manual(
        mapping(), payload(coordinates=coordinates, distributions=distributions))

    second = parameterization.save_manual(mapping(), payload(), source=first)

    assert second['revision'] == 2
    assert second['coordinates'] == coordinates
    assert second['distributions'] == distributions
