"""The compare-runs assembly: one row per run, and the one place comparability is decided.

The row is the page's contract, and a flagged row is a number the page must still show -- hatched, never dropped.
These tests own the accounting: which keys survive, why a row is refused, and the colour book the page and a future
producer share.
"""
from __future__ import annotations

from detergent_pdc import palettes
from detergent_pdc.web import compare

MANIFEST = {
    'protein': 'workspace/dashboard/proteins/2ydo.pdb',
    'settings': {'detergent_model': {'residue': 'DDM'}, 'aggregation_number': 192,
                 'contact_nm': 0.6, 'tail_beads': ['TAIL1', 'TAIL2']},
}


def record(contact_nm=0.6, leg='CG assessment MD', unit='molecules', frames=393):
    """One published `pdc-structure` record, in the shape the producer writes."""
    return {
        'leg': {'name': leg, 'stage_directory': '06_assessment'},
        'sampling': {'frames_sampled': frames},
        'thresholds': {'contact_nm': contact_nm, 'water_cutoff_nm': 0.6, 'rdf_bin_nm': 0.05,
                       'rdf_rmax_nm': 6.3186},
        'contacts': {'groups': [
            {'first': 'protein', 'second': 'head', 'unit': unit, 'mean': 27.6, 'sem': 2.2,
             'series': {'time_ns': [0.0, 1.0], 'values': [26.0, 29.0]}},
            {'first': 'water', 'second': 'head', 'unit': 'bead pairs', 'mean': 2160.6, 'sem': 30.6,
             'series': {'time_ns': [0.0, 1.0], 'values': [2100.0, 2200.0]}},
        ]},
    }


def row(name='run-1', **kwargs):
    published = kwargs.pop('published', True)
    return compare.row(name, f'{name} label', MANIFEST, None, record(**kwargs) if published else None,
                       '0007-20261030' if published else None)


# ---------------------------------------------------------------------------------------------------------- the row


def test_a_row_keeps_the_contract_keys_and_drops_the_contact_series():
    entry = row()

    assert set(entry) == {'run', 'label', 'detergent', 'aggregation_number', 'protein', 'leg', 'attempt', 'frames',
                          'thresholds', 'contacts'}
    assert entry['run'] == 'run-1' and entry['label'] == 'run-1 label'
    assert entry['detergent'] == 'DDM' and entry['aggregation_number'] == 192
    assert entry['protein'] == '2ydo', 'the manifest names a path; the row states the protein name'
    assert entry['leg'] == {'name': 'CG assessment MD', 'stage': '06_assessment'}
    assert entry['attempt'] == '0007-20261030'
    assert entry['frames'] == 393
    assert entry['thresholds'] == {'contact_nm': 0.6, 'water_cutoff_nm': 0.6, 'rdf_bin_nm': 0.05,
                                   'rdf_rmax_nm': 6.3186}
    assert 'series' not in entry['contacts']['groups'][0], 'the page draws the mean and the SEM, not the series'
    assert entry['contacts']['groups'][1]['unit'] == 'bead pairs'


def test_a_run_without_a_record_carries_nulls_rather_than_invented_numbers():
    entry = row(published=False)

    assert entry['attempt'] is None
    assert entry['thresholds'] is None
    assert entry['contacts'] == {'groups': []}
    assert entry['frames'] is None


def test_a_run_whose_manifest_records_no_detergent_still_lists_with_honest_nulls():
    entry = compare.row('run-9', 'run-9', {'protein': '', 'settings': {}}, None, record(), '0001-20261030')

    assert entry['detergent'] is None and entry['aggregation_number'] is None
    assert entry['protein'] == ''


# ---------------------------------------------------------------------------------------------------- comparability


def test_a_matching_selection_is_comparable():
    rows = compare.comparability([row('run-1'), row('run-2')])

    assert [entry['comparability'] for entry in rows] == [{'ok': True, 'reasons': []}] * 2


def test_a_single_run_is_comparable_to_itself():
    rows = compare.comparability([row('run-1')])

    assert rows[0]['comparability'] == {'ok': True, 'reasons': []}


def test_a_different_contact_cutoff_is_flagged_with_both_values():
    rows = compare.comparability([row('run-1'), row('run-2', contact_nm=0.7)])

    assert rows[0]['comparability']['ok'] is True
    assert rows[1]['comparability'] == {'ok': False,
                                        'reasons': ['contact cutoff 0.7 nm differs from 0.6 nm']}


def test_a_different_rdf_r_max_is_not_a_comparability_mismatch():
    """r_max is half the shortest box edge, so two runs in different boxes always differ there; it bounds a curve,
    it is not a measurement choice. Measured on the workspace: DDM 6.3186 nm, OG 6.3927 nm."""
    first, second = row('run-1'), row('run-2')
    second['thresholds'] = {**second['thresholds'], 'rdf_rmax_nm': 6.3927}

    rows = compare.comparability([first, second])

    assert rows[1]['comparability'] == {'ok': True, 'reasons': []}
    assert rows[1]['thresholds']['rdf_rmax_nm'] == 6.3927, 'the row still states the run\'s own limit'


def test_a_record_without_a_contact_unit_is_a_legacy_bead_pair_count():
    rows = compare.comparability([row('run-1'), row('run-2', unit=None)])

    assert rows[1]['comparability'] == {
        'ok': False, 'reasons': ['contact unit is bead pairs (older analysis) while the others count molecules']}


def micelle_record():
    """A micelle-only run's record: protein rows with null means, water rows the run did measure."""
    return {
        'leg': {'name': 'CG assessment MD', 'stage_directory': '06_assessment'},
        'sampling': {'frames_sampled': 199},
        'thresholds': {'contact_nm': 0.5, 'water_cutoff_nm': 0.6, 'rdf_bin_nm': 0.05, 'rdf_rmax_nm': 2.0},
        'contacts': {'groups': [
            {'first': 'protein', 'second': 'head', 'unit': None, 'mean': None, 'sem': None},
            {'first': 'water', 'second': 'head', 'unit': None, 'mean': 1996.085, 'sem': 4.645},
        ]},
    }


def test_a_micelle_only_run_is_not_flagged_for_a_protein_cutoff_it_never_measures():
    """Its protein rows are null, so the drawn water rows are all it contributes; the cutoff that sizes the absent
    protein rows cannot make it incomparable. The row still states its own threshold."""
    first = row('run-1')
    second = compare.row('run-2', 'run-2 label', MANIFEST, None, micelle_record(), '0001-20261030')

    rows = compare.comparability([first, second])

    assert rows[1]['comparability'] == {'ok': True, 'reasons': []}
    assert rows[1]['thresholds']['contact_nm'] == 0.5


def test_a_legacy_water_row_is_not_a_molecule_count_mismatch():
    """Water rows are bead pairs in every record; only the protein rows changed to a molecule count, so a missing
    unit on a water row is not the mismatch the reader must see."""
    first, second = row('run-1'), row('run-2')
    second['contacts']['groups'] = [{**second['contacts']['groups'][0], 'unit': 'molecules'},
                                    {**second['contacts']['groups'][1], 'unit': None}]

    rows = compare.comparability([first, second])

    assert rows[1]['comparability'] == {'ok': True, 'reasons': []}


def test_a_different_production_leg_is_flagged():
    rows = compare.comparability([row('run-1'), row('run-2', leg='CG extension MD')])

    assert rows[1]['comparability'] == {
        'ok': False, 'reasons': ['production leg CG extension MD differs from CG assessment MD']}


def test_a_run_with_no_published_record_is_flagged_not_dropped():
    rows = compare.comparability([row('run-1'), row('run-2', published=False)])

    assert rows[1]['comparability'] == {'ok': False, 'reasons': ['no published pdc-structure analysis']}
    assert rows[1]['contacts'] == {'groups': []}, 'the row stays visible so the reader sees why'


# ------------------------------------------------------------------------------------------------------- palettes


def test_the_book_has_every_palette_the_page_lists_and_long_enough_to_colour_a_full_selection():
    book = palettes.book()

    assert set(book) == {'detergent', 'tab10', 'tab20', 'deep', 'muted', 'bright', 'colorblind', 'pastel', 'dark'}
    assert book['detergent']['DDM'] == '#2455b0' and book['detergent']['other'] == palettes.OTHER
    for name, colours in book.items():
        if name == 'detergent':
            continue
        assert len(colours) >= 10, f'{name} must cover at least the ten-colour presets it claims'
        assert all(colour.startswith('#') and len(colour) == 7 for colour in colours), name


def test_colour_answers_the_detergent_book_and_falls_back_to_neutral():
    assert palettes.colour('DDM') == palettes.book()['detergent']['DDM']
    assert palettes.colour('not-a-detergent') == palettes.OTHER
    assert palettes.colour('') == palettes.OTHER
