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
        'rdf': [
            {'first': 'protein', 'second': 'head', 'first_label': 'receptor COM', 'second_label': 'head COM',
             'r_nm': [0.05, 0.1, 0.15], 'g': [0.0, 0.0, 1.0]},
            {'first': 'protein', 'second': 'tail', 'r_nm': [0.05, 0.1], 'g': [0.0, 2.0]},
        ],
        'sasa': {'hydrophilic': {'mean': 7.7, 'sem': 0.1, 'series': {'time_ns': [], 'values_nm2': []}},
                 'hydrophobic': {'mean': 238.2, 'sem': 12.0, 'series': {'time_ns': [], 'values_nm2': []}}},
        'shape_nm': {
            'rg': {'mean': 2.26, 'sem': 0.04, 'series': {'time_ns': [], 'rg_nm': []}},
            'asphericity_nm2': {'mean': 0.5, 'sem': 0.01, 'series': {'time_ns': [], 'values': []}},
            'relative_shape_anisotropy': {'mean': 0.2, 'sem': 0.01, 'series': {'time_ns': [], 'values': []}},
        },
        'aggregation': {'largest_mean': 120.0, 'cluster_count_mean': 1.0, 'free_mean': 3.0,
                        'size_distribution': {'bins': [], 'counts': []}},
    }


def energy(attempt='0003-20261029'):
    """One published interaction-energy record: its first pair complete, its second carrying only the names."""
    return {'pairs': [
        {'first': 'protein', 'second': 'detergent', 'label': 'Receptor – detergent',
         'lj_sr_mean_kj_mol': -1930.09, 'lj_sr_sem_kj_mol': 11.86,
         'coul_sr_mean_kj_mol': 0.0, 'coul_sr_sem_kj_mol': 0.0,
         'total_mean_kj_mol': -1930.09, 'total_sem_kj_mol': 11.86, 'frames': 39,
         'series': {'time_ns': [0.0, 1.0], 'total_kj_mol': [-1900.0, -1960.0]}},
        {'first': 'protein', 'second': 'water', 'label': 'Receptor – water'},
    ]}


def row(name='run-1', **kwargs):
    published = kwargs.pop('published', True)
    energy_record = kwargs.pop('energy', energy())
    energy_attempt = kwargs.pop('energy_attempt', '0003-20261029' if energy_record else None)
    return compare.row(name, f'{name} label', MANIFEST, None, record(**kwargs) if published else None,
                       '0007-20261030' if published else None, energy_record, energy_attempt)


# ---------------------------------------------------------------------------------------------------------- the row


def test_a_row_keeps_the_contract_keys_and_drops_the_contact_series():
    entry = row()

    assert set(entry) == {'run', 'label', 'seed_run_id', 'family_key', 'detergent', 'aggregation_number', 'protein',
                          'leg', 'attempt', 'frames', 'thresholds', 'contacts', 'rdf', 'energy', 'sasa', 'shape',
                          'aggregation'}
    assert entry['run'] == 'run-1' and entry['label'] == 'run-1 label'
    assert entry['seed_run_id'] is None and entry['family_key'] == 'run:run-1', 'a run with no seed is an entry of one'
    assert entry['detergent'] == 'DDM' and entry['aggregation_number'] == 192
    assert entry['protein'] == '2ydo', 'the manifest names a path; the row states the protein name'
    assert entry['leg'] == {'name': 'CG assessment MD', 'stage': '06_assessment'}
    assert entry['attempt'] == '0007-20261030'
    assert entry['frames'] == 393
    assert entry['thresholds'] == {'contact_nm': 0.6, 'water_cutoff_nm': 0.6, 'rdf_bin_nm': 0.05,
                                   'rdf_rmax_nm': 6.3186}
    assert 'series' not in entry['contacts']['groups'][0], 'the page draws the mean and the SEM, not the series'
    assert entry['contacts']['groups'][1]['unit'] == 'bead pairs'


def test_the_shape_subject_travels_when_the_record_states_it():
    """The record says what its radius of gyration is measured over; the row states it so the page does not call it
    the micelle's or the protein's. A silent record carries no key rather than a null."""
    fixture = record()
    fixture['shape_nm'] = {**fixture['shape_nm'], 'subject': 'every detergent bead in the sample'}

    entry = compare.row('run-1', 'run-1 label', MANIFEST, None, fixture, '0007-20261030')

    assert entry['shape']['subject'] == 'every detergent bead in the sample'
    assert 'subject' not in compare.row('run-1', 'run-1 label', MANIFEST, None, record(), '0007-20261030')['shape']


def test_a_run_without_a_record_carries_nulls_rather_than_invented_numbers():
    entry = row(published=False)

    assert entry['attempt'] is None
    assert entry['thresholds'] is None
    assert entry['contacts'] == {'groups': []}
    assert entry['frames'] is None
    assert entry['rdf'] == [] and entry['sasa'] is None and entry['shape'] is None
    assert entry['aggregation'] is None, 'no record means every recorded block is null, not an empty object'


def test_a_run_whose_manifest_records_no_detergent_still_lists_with_honest_nulls():
    entry = compare.row('run-9', 'run-9', {'protein': '', 'settings': {}}, None, record(), '0001-20261030')

    assert entry['detergent'] is None and entry['aggregation_number'] is None
    assert entry['protein'] == ''


def test_the_row_carries_the_recorded_curves_summaries_and_energy():
    entry = row()

    assert entry['rdf'][0] == {'first': 'protein', 'second': 'head', 'first_label': 'receptor COM',
                               'second_label': 'head COM', 'r_nm': [0.05, 0.1, 0.15], 'g': [0.0, 0.0, 1.0]}
    assert entry['rdf'][1]['first_label'] == 'protein', 'a record without labels falls back to the pair ids'
    assert entry['sasa'] == {'hydrophilic': {'mean': 7.7, 'sem': 0.1},
                             'hydrophobic': {'mean': 238.2, 'sem': 12.0}}
    assert entry['shape'] == {'rg': {'mean': 2.26, 'sem': 0.04},
                              'asphericity': {'mean': 0.5, 'sem': 0.01},
                              'relative_shape_anisotropy': {'mean': 0.2, 'sem': 0.01}}
    assert entry['aggregation'] == {'largest_mean': 120.0, 'cluster_count_mean': 1.0, 'free_mean': 3.0}
    assert entry['energy']['attempt'] == '0003-20261029'
    complete, names_only = entry['energy']['pairs']
    assert complete['lj_sr_mean_kj_mol'] == -1930.09 and complete['total_sem_kj_mol'] == 11.86
    assert names_only['label'] == 'Receptor – water' and names_only['lj_sr_mean_kj_mol'] is None


def test_a_record_that_states_no_new_blocks_keeps_honest_nulls():
    """An older attempt carries no rdf, sasa, shape or aggregation: the row states null, not an empty object."""
    entry = compare.row('run-3', 'run-3', MANIFEST, None, {'leg': {'name': 'CG assessment MD'}}, '0001-20261030',
                        None, None)

    assert entry['rdf'] == [] and entry['energy'] is None
    assert entry['sasa'] is None and entry['shape'] is None and entry['aggregation'] is None


def test_a_run_with_no_structure_record_keeps_a_published_energy():
    """The two attempts are independent: an energy rerun can be published for a run whose structure analysis is
    missing, and the scatter is the only place such a run contributes."""
    entry = row('run-9', published=False)

    assert entry['attempt'] is None and entry['energy']['attempt'] == '0003-20261029'


def test_no_per_frame_series_reaches_the_row():
    """The series stays in the published record: the row is a summary contract, and a second copy would drift."""
    def keys(value):
        if isinstance(value, dict):
            for key, item in value.items():
                yield key
                yield from keys(item)
        elif isinstance(value, list):
            for item in value:
                yield from keys(item)

    assert 'series' not in set(keys(row()))


def test_a_run_without_an_energy_record_is_still_comparable():
    rows = compare.comparability([row('run-1'), row('run-2', energy=None)])

    assert rows[1]['energy'] is None
    assert rows[1]['comparability'] == {'ok': True, 'reasons': []}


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


def test_a_damaged_record_is_absent_rather_than_an_error(tmp_path):
    """The one shared reader: a record that is not JSON is "not recorded", not a failed comparison."""
    stage = tmp_path / 'stages' / '06_assessment'
    stage.mkdir(parents=True)
    (stage / 'assessment.json').write_text('{not json')

    assert compare.newest_assessment(tmp_path) is None
