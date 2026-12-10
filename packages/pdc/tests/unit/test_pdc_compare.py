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


def dynamics_record(pca=True, protein_present=True):
    """One published `pdc-dynamics` record, in the shape the producer writes."""
    record = {
        'schema_version': 1, 'kind': 'pdc-dynamics', 'created_at': '2026-12-10T00:00:00+00:00',
        'leg': {'name': 'CG production MD', 'stage_directory': '06_replica'},
        'sampling': {'frames_sampled': 301, 'stride': 20},
        'subject': {'selection': 'protein backbone beads', 'backbone': 'name BB', 'atoms': 180,
                    'residues': 180, 'names_sha256': 'abc', 'chains': 1},
        'protein_present': protein_present,
        'reference': {'method': 'gromos', 'cutoff_nm': 0.2},
        'rmsd_nm': {'times_ns': [0.0, 1.0, 2.0], 'values': [0.11, 0.14, 0.16], 'mean': 0.30, 'max': 0.42},
        'rmsf_nm': {'values': [0.10, 0.22, 0.18], 'mean': 0.15, 'max': 0.41},
        'method': 'one MDAnalysis pass', 'caveats': ['scientifically_validated is false'],
        'scientifically_validated': False,
    }
    if pca:
        record['pca'] = {'components': 8, 'fraction': [0.38, 0.15], 'cumulative': [0.38, 0.53],
                         'loadings': [[0.01, -0.02]], 'reference_nm': [[1.2, 0.3, -0.44]]}
    return record


def row(name='run-1', **kwargs):
    published = kwargs.pop('published', True)
    energy_record = kwargs.pop('energy', energy())
    energy_attempt = kwargs.pop('energy_attempt', '0003-20261029' if energy_record else None)
    dynamics = kwargs.pop('dynamics', None)
    dynamics_attempt = kwargs.pop('dynamics_attempt', '0002-20261210' if dynamics else None)
    return compare.row(name, f'{name} label', MANIFEST, None, record(**kwargs) if published else None,
                       '0007-20261030' if published else None, energy_record, energy_attempt,
                       dynamics=dynamics, dynamics_attempt=dynamics_attempt)


def keys(value):
    """Every dictionary key in a nested answer, the shape `test_no_per_frame_series_reaches_the_row` reads."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from keys(item)


# ---------------------------------------------------------------------------------------------------------- the row


def test_a_row_keeps_the_contract_keys_and_drops_the_contact_series():
    entry = row()

    assert set(entry) == {'run', 'label', 'seed_run_id', 'family_key', 'replica_index', 'detergent',
                          'aggregation_number', 'protein', 'leg', 'attempt', 'frames', 'thresholds', 'contacts',
                          'rdf', 'energy', 'sasa', 'shape', 'aggregation', 'dynamics'}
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
    assert 'series' not in set(keys(row()))


def test_a_run_without_an_energy_record_is_still_comparable():
    rows = compare.comparability([row('run-1'), row('run-2', energy=None)])

    assert rows[1]['energy'] is None
    assert rows[1]['comparability'] == {'ok': True, 'reasons': []}


# ------------------------------------------------------------------------------------------------------ dynamics


def test_the_dynamics_block_is_trimmed_to_the_summaries_the_page_reads():
    entry = row(dynamics=dynamics_record())

    assert entry['dynamics'] == {
        'attempt': '0002-20261210', 'published': True,
        'leg': {'name': 'CG production MD', 'stage': '06_replica'},
        'frames': 301, 'atoms': 180, 'residues': 180, 'protein_present': True,
        'rmsd_nm': {'mean': 0.30, 'max': 0.42},
        'rmsf_nm': {'mean': 0.15, 'max': 0.41},
        'pca': {'components': 8, 'fraction': [0.38, 0.15], 'cumulative': [0.38, 0.53]},
        'mobility': None,
    }


def test_no_dynamics_series_vectors_or_reference_reach_the_row():
    """The GET answer carries summaries: the frame series and the PC vectors stay in the full published record."""
    all_keys = set(keys(row(dynamics=dynamics_record())))

    assert not all_keys & {'times_ns', 'values', 'loadings', 'reference_nm', 'positions_nm'}


def test_the_mobility_block_is_trimmed_to_the_names_and_numbers():
    published = dynamics_record()
    published['mobility'] = {
        'seed': 11, 'available': 192, 'definition': 'terminal head bead', 'alignment': 'reference frame',
        'molecules': [
            {'name': 'DDM1', 'index': 1, 'residue': 'DDM', 'bead': 'S2B', 'bead_type': 'SP4r',
             'positions_nm': [[1.0, 2.0, 3.0]] * 3,
             'mean_distance_nm': 0.5, 'max_distance_nm': 0.9, 'contact_share': 0.25},
            {'name': 'DDM2', 'index': 2, 'residue': 'DDM', 'bead': 'S2B', 'bead_type': 'SP4r',
             'positions_nm': [[0.0, 0.0, 0.0]] * 3,
             'mean_distance_nm': 0.7, 'max_distance_nm': 1.1, 'contact_share': 0.1}]}

    entry = row(dynamics=published)['dynamics']['mobility']

    assert entry == {'seed': 11, 'available': 192, 'molecules': [
        {'name': 'DDM1', 'bead': 'S2B', 'mean_distance_nm': 0.5, 'max_distance_nm': 0.9, 'contact_share': 0.25},
        {'name': 'DDM2', 'bead': 'S2B', 'mean_distance_nm': 0.7, 'max_distance_nm': 1.1, 'contact_share': 0.1}]}
    assert 'positions_nm' not in set(keys(entry)), 'the positions stay in the full record the figure reads'


def test_a_mobility_block_that_is_not_an_object_or_has_no_molecules_is_absent():
    for block in ('not a block', {}, {'molecules': 'two'}):
        published = dynamics_record()
        published['mobility'] = block
        assert row(dynamics=published)['dynamics']['mobility'] is None


def test_a_record_without_pca_keeps_the_key_with_a_null():
    """Fewer than three sampled frames: RMSD and RMSF are published where they can be and PCA is absent."""
    entry = row(dynamics=dynamics_record(pca=False))

    assert entry['dynamics']['pca'] is None
    assert entry['dynamics']['rmsd_nm'] == {'mean': 0.30, 'max': 0.42}


def test_a_micelle_only_record_has_no_series_and_says_no_protein():
    micelle = {'schema_version': 1, 'kind': 'pdc-dynamics', 'leg': {},
               'sampling': {'frames_sampled': 0},
               'subject': {'selection': 'protein backbone beads', 'backbone': 'name BB', 'atoms': 0,
                           'residues': 0, 'names_sha256': None},
               'protein_present': False, 'reference': None, 'scientifically_validated': False}

    block = compare.row('run-1', 'run-1', MANIFEST, None, record(), '0007-20261030',
                        dynamics=micelle, dynamics_attempt='0002-20261210')['dynamics']

    assert block['protein_present'] is False
    assert block['rmsd_nm'] is None and block['rmsf_nm'] is None and block['pca'] is None
    assert block['leg'] == {'name': None, 'stage': None}, 'an empty leg is stated as absent fields, not dropped'


def test_a_non_object_or_absent_dynamics_record_is_absent():
    assert row()['dynamics'] is None
    assert row(dynamics='not a record')['dynamics'] is None


def test_a_non_finite_number_is_not_a_measurement():
    published = dynamics_record()
    published['rmsd_nm'].update({'mean': float('inf'), 'max': float('nan')})
    published['pca']['fraction'] = [float('nan'), 0.15]

    block = compare.row('run-1', 'run-1', MANIFEST, None, record(), '0007-20261030',
                        dynamics=published, dynamics_attempt='0002-20261210')['dynamics']

    assert block['rmsd_nm'] == {'mean': None, 'max': None}
    assert block['pca']['fraction'] == [None, 0.15]


def test_replica_index_is_read_from_the_manifest_like_the_family_route_reads_it():
    """The index orders a convergence matrix; `convergence._replica_row` reads it top level first, then settings."""
    def index(manifest):
        return compare.row('run-1', 'run-1', manifest, None, record(), '0007-20261030')['replica_index']

    assert index({**MANIFEST, 'replica_index': 2}) == 2
    assert index({**MANIFEST, 'settings': {**MANIFEST['settings'], 'replica_index': 3}}) == 3
    assert index(MANIFEST) is None
    assert index({**MANIFEST, 'replica_index': 2.5}) is None, 'a value that is not a whole number is not an index'
    assert index({**MANIFEST, 'replica_index': 'r2'}) is None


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
