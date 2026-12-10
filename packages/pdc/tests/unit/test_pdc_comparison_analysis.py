"""The pinned comparison: the payload contract, the records it stages, and the numbers it publishes.

Every record here is a fixture written by hand: the producer only reads published JSON, so a test can state the exact
numbers a paper would quote. The page is tested where it is drawn (the compare browser test); these tests own the
contract -- what a pin is allowed to name, which files it resolves, and what the record states.
"""
from __future__ import annotations

import json

import pytest
from detergent_pdc import palettes
from detergent_pdc.analysis.runs import comparison

MANIFEST = {'protein': 'workspace/dashboard/proteins/2ydo.pdb',
            'settings': {'detergent_model': {'residue': 'DDM'}, 'aggregation_number': 192,
                         'contact_nm': 0.6, 'tail_beads': ['TAIL1', 'TAIL2']}}


def structure_record(*, head=27.6, tail=30.9, head_peak=2.6, tail_peak=1.65, unit='molecules'):
    """A published `pdc-structure` record in the shape the producer writes."""
    return {
        'kind': 'pdc-structure',
        'leg': {'name': 'CG assessment MD', 'stage_directory': '06_assessment'},
        'sampling': {'frames_in_file': 20001, 'frames_sampled': 393},
        'thresholds': {'contact_nm': 0.6, 'water_cutoff_nm': 0.6, 'rdf_bin_nm': 0.05, 'rdf_rmax_nm': 6.3186},
        'contacts': {'groups': [
            {'first': 'protein', 'second': 'head', 'unit': unit, 'mean': head, 'sem': 2.2,
             'series': {'time_ns': [0.0, 1.0], 'contacts': [26.0, 29.0]}},
            {'first': 'protein', 'second': 'tail', 'unit': unit, 'mean': tail, 'sem': 2.5},
            {'first': 'water', 'second': 'head', 'unit': 'bead pairs', 'mean': 5219.7, 'sem': 63.0},
            {'first': 'water', 'second': 'tail', 'unit': 'bead pairs', 'mean': 458.0, 'sem': 30.0},
        ]},
        'rdf': [
            {'first': 'protein', 'second': 'head', 'first_label': 'receptor COM', 'second_label': 'head COM',
             'first_peak_nm': head_peak, 'first_peak_g': 24.8, 'r_nm': [0.05, 0.10], 'g': [0.0, 0.2]},
            {'first': 'protein', 'second': 'tail', 'first_label': 'receptor COM', 'second_label': 'tail (TAIL1)',
             'first_peak_nm': tail_peak, 'first_peak_g': 52.1, 'r_nm': [0.05, 0.10], 'g': [0.0, 0.3]},
        ],
        'shape_nm': {'rg': {'mean': 4.73, 'sem': 0.15}, 'asphericity_nm2': {'mean': 16.7, 'sem': 1.3},
                     'relative_shape_anisotropy': {'mean': 0.27, 'sem': 0.03},
                     'subject': 'every detergent bead in the sample'},
        'sasa': {'hydrophilic': {'mean': 75.7, 'sem': 0.5, 'series': {'time_ns': [], 'values_nm2': []}},
                 'hydrophobic': {'mean': 41.4, 'sem': 1.0}},
        'aggregation': {'largest_mean': 43.0, 'cluster_count_mean': 13.8, 'free_mean': 80.0},
        'protein_present': True,
        'scientifically_validated': False,
    }


def energy_record(total=-1930.09):
    return {'pairs': [
        {'label': 'Receptor – detergent', 'first': 'protein', 'second': 'detergent',
         'lj_sr_mean_kj_mol': total, 'lj_sr_sem_kj_mol': 11.8, 'coul_sr_mean_kj_mol': 0.0,
         'coul_sr_sem_kj_mol': 0.0, 'total_mean_kj_mol': total, 'total_sem_kj_mol': 11.8},
        {'label': 'Receptor only', 'first': 'protein', 'second': 'protein',
         'lj_sr_mean_kj_mol': -5395.0, 'lj_sr_sem_kj_mol': 4.8, 'coul_sr_mean_kj_mol': -314.7,
         'coul_sr_sem_kj_mol': 0.5, 'total_mean_kj_mol': -5709.7, 'total_sem_kj_mol': 4.7},
    ]}


def dynamics_record(*, mean=0.30, max_rmsd=0.42, rmsf=0.15, pc1=0.38):
    """A published `pdc-dynamics` record in the shape the producer writes, series and vectors included."""
    return {
        'kind': 'pdc-dynamics',
        'leg': {'name': 'CG extension MD', 'stage_directory': '08_extension'},
        'sampling': {'frames_sampled': 301, 'time_ns': 300.0},
        'subject': {'selection': 'protein backbone beads', 'atoms': 180, 'residues': 180},
        'protein_present': True,
        'rmsd_nm': {'times_ns': [0.0, 1.0], 'values': [mean, max_rmsd], 'mean': mean, 'max': max_rmsd},
        'rmsf_nm': {'values': [rmsf, rmsf], 'mean': rmsf, 'max': rmsf},
        'pca': {'components': 8, 'fraction': [pc1] + [0.05] * 7,
                'cumulative': [pc1, 0.53, 0.58, 0.63, 0.68, 0.73, 0.78, 0.83],
                'loadings': [[0.01] * 6], 'reference_nm': [[1.2, 0.3, -0.44]]},
        'scientifically_validated': False,
    }



def payload(**overrides):
    base = {'runs': [{'run': 'run-a', 'attempt': '0001-20260101', 'energy_attempt': '0002-20260101'},
                     {'run': 'run-b', 'attempt': '0001-20260102'}],
            'palette': 'detergent', 'chart': 'rdf',
            'colours': {'run-a': '#2455b0'}, 'annotations': {'run-a': 42.0, 'run-b': 60.0}}
    return {**base, **overrides}


# ------------------------------------------------------------------------------------------------------------------
# The payload


def test_a_full_payload_is_kept_verbatim_and_normalised():
    pinned = comparison.validate_payload(payload())

    assert pinned['runs'] == payload()['runs']
    assert pinned['palette'] == 'detergent' and pinned['chart'] == 'rdf'
    assert pinned['colours'] == {'run-a': '#2455b0'}
    assert pinned['annotations'] == {'run-a': 42.0, 'run-b': 60.0}
    assert set(palettes.book()) >= {pinned['palette']}


@pytest.mark.parametrize('bad, fragment', [
    ({'runs': []}, 'runs must be a list of 1–12'),
    ({'runs': [{'run': 'run-a', 'attempt': '0001-20260101'}] * 13}, '1–12'),
    ({'runs': [{'run': '', 'attempt': '0001-20260101'}]}, 'non-empty run id'),
    ({'runs': [{'run': 'run-a', 'attempt': 'latest'}]}, 'must look like 0001-20260101'),
    ({'runs': [{'run': 'run-a', 'attempt': '0001-20260101', 'energy_attempt': 'nope'}]},
     'energy_attempt for'),
    ({'runs': [{'run': 'run-a', 'attempt': '0001-20260101', 'dynamics_attempt': 'newest'}]},
     'dynamics_attempt for'),
    ({'runs': [{'run': 'run-a', 'attempt': '0001-20260101'}, {'run': 'run-a', 'attempt': '0002-20260101'}]},
     'pinned twice'),
    ({'palette': 'viridis'}, 'palette must be one of'),
    ({'chart': 'bars'}, 'chart must be one of'),
    ({'colours': {'run-z': '#2455b0'}}, 'not a pinned run'),
    ({'colours': {'run-a': 'blue'}}, 'colour for'),
    ({'annotations': {'run-a': 'high'}}, 'annotation for'),
])
def test_a_malformed_payload_is_refused_naming_the_field(bad, fragment):
    with pytest.raises(ValueError, match=fragment):
        comparison.validate_payload({**payload(), **bad})


@pytest.mark.parametrize('chart', ['motion', 'convergence', 'mobility'])
def test_the_protein_chart_kinds_are_pinned(chart):
    assert comparison.validate_payload({**payload(), 'chart': chart})['chart'] == chart


# ------------------------------------------------------------------------------------------------------------------
# The sources


def write(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(body) if not isinstance(body, str) else body)


def published(root, run, kind, attempt, record):
    directory = root / 'runs' / run / 'analyses' / kind / attempt
    write(directory / 'result.json', {'output_directory': 'output'})
    write(directory / 'output' / f'{kind}.json', record)
    return directory / 'output' / f'{kind}.json'


def test_sources_resolve_the_pinned_attempts_manifests_and_assessments(tmp_path):
    root = tmp_path / 'workspace'
    structure_a = published(root, 'run-a', 'pdc-structure', '0001-20260101', structure_record())
    energy_a = published(root, 'run-a', 'pdc-interaction-energy', '0002-20260101', energy_record())
    structure_b = published(root, 'run-b', 'pdc-structure', '0001-20260102', structure_record(head=20.0))
    write(root / 'runs' / 'run-a' / 'manifest.json', MANIFEST)
    write(root / 'runs' / 'run-a' / 'stages' / '06_assessment' / 'assessment.json',
          {'detergent_residue': 'DDM', 'aggregation_number': 192, 'contact_nm': 0.6})
    write(root / 'runs' / 'run-b' / 'manifest.json', MANIFEST)

    entries = comparison.sources(root / 'runs' / 'run-a', payload())

    assert entries['compare/run-a/structure.json'] == structure_a
    assert entries['compare/run-a/energy.json'] == energy_a
    assert entries['compare/run-a/manifest.json'] == root / 'runs' / 'run-a' / 'manifest.json'
    assert entries['compare/run-a/assessment.json'] == \
        root / 'runs' / 'run-a' / 'stages' / '06_assessment' / 'assessment.json'
    assert entries['compare/run-b/structure.json'] == structure_b
    assert 'compare/run-b/energy.json' not in entries, 'run-b published no energy attempt'


def test_a_pinned_attempt_that_is_not_published_is_refused_naming_run_and_attempt(tmp_path):
    root = tmp_path / 'workspace'
    published(root, 'run-a', 'pdc-structure', '0001-20260101', structure_record())
    write(root / 'runs' / 'run-a' / 'manifest.json', MANIFEST)

    with pytest.raises(ValueError, match='run-a has no pdc-structure attempt 0009-20260101'):
        comparison.sources(root / 'runs' / 'run-a',
                           payload(runs=[{'run': 'run-a', 'attempt': '0009-20260101'}],
                                   colours={}, annotations={}))


def test_a_pin_that_names_a_dynamics_attempt_stages_it_and_states_the_trimmed_block(tmp_path):
    """The pin states which dynamics record was on screen: it stages that attempt, and the row keeps the summaries."""
    root = tmp_path / 'workspace'
    published(root, 'run-a', 'pdc-structure', '0001-20260101', structure_record())
    dynamics = published(root, 'run-a', 'pdc-dynamics', '0004-20260103', dynamics_record())
    write(root / 'runs' / 'run-a' / 'manifest.json', MANIFEST)
    pin = payload(runs=[{'run': 'run-a', 'attempt': '0001-20260101',
                         'dynamics_attempt': '0004-20260103'}],
                  colours={}, annotations={})

    entries = comparison.sources(root / 'runs' / 'run-a', pin)
    assert entries['compare/run-a/dynamics.json'] == dynamics

    work = tmp_path / 'work'
    staged(work, 'run-a', record=structure_record(), dynamics=dynamics_record())
    record = comparison.run(work, pin)

    assert record['inputs']['runs'][0]['dynamics_attempt'] == '0004-20260103'
    block = record['runs'][0]['dynamics']
    assert block['attempt'] == '0004-20260103'
    assert block['protein_present'] is True
    assert block['rmsd_nm'] == {'mean': 0.30, 'max': 0.42}
    assert block['rmsf_nm'] == {'mean': 0.15, 'max': 0.15}
    assert block['pca']['components'] == 8
    assert block['pca']['fraction'][0] == 0.38 and len(block['pca']['fraction']) == 8
    assert block['pca']['cumulative'][-1] == 0.83
    assert 'loadings' not in json.dumps(record), 'the pinned row keeps the trimmed block, never the vectors'


def test_a_pin_that_names_no_dynamics_attempt_stages_none(tmp_path):
    """No fallback to the newest record: a pin states the attempt the page drew, or nothing."""
    root = tmp_path / 'workspace'
    published(root, 'run-a', 'pdc-structure', '0001-20260101', structure_record())
    published(root, 'run-a', 'pdc-dynamics', '0004-20260103', dynamics_record())
    write(root / 'runs' / 'run-a' / 'manifest.json', MANIFEST)
    pin = payload(runs=[{'run': 'run-a', 'attempt': '0001-20260101'}], colours={}, annotations={})

    entries = comparison.sources(root / 'runs' / 'run-a', pin)
    assert 'compare/run-a/dynamics.json' not in entries, 'a pin that names no dynamics record stages none'

    work = tmp_path / 'work'
    staged(work, 'run-a', record=structure_record())
    record = comparison.run(work, pin)
    assert record['runs'][0]['dynamics'] is None
    assert record['inputs']['runs'] == pin['runs']



# ------------------------------------------------------------------------------------------------------------------
# The record


def staged(work, run, *, record, energy=None, dynamics=None):
    base = work / 'compare' / run
    write(base / 'manifest.json', MANIFEST)
    write(base / 'structure.json', record)
    if energy is not None:
        write(base / 'energy.json', energy)
    if dynamics is not None:
        write(base / 'dynamics.json', dynamics)
    return base


def test_the_record_states_the_per_run_numbers_and_the_energy_fit(tmp_path):
    staged(tmp_path, 'run-a', record=structure_record(), energy=energy_record())
    staged(tmp_path, 'run-b', record=structure_record(head=20.0, tail=25.0, head_peak=2.0, tail_peak=1.0),
           energy=energy_record(total=-1970.0))

    record = comparison.run(tmp_path, payload())

    assert (tmp_path / comparison.RECORD).is_file()
    assert json.loads((tmp_path / comparison.RECORD).read_text()) == record
    by_run = {row['run']: row for row in record['runs']}
    first = by_run['run-a']
    assert first['detergent'] == 'DDM' and first['aggregation_number'] == 192 and first['protein'] == '2ydo'
    assert first['leg'] == {'name': 'CG assessment MD', 'stage': '06_assessment'}
    assert first['attempt'] == '0001-20260101' and first['frames'] == 393
    assert first['contact_gap']['protein'] == {'unit': 'molecules', 'head_mean': 27.6, 'tail_mean': 30.9,
                                               'gap': -3.3}
    assert first['contact_gap']['water']['gap'] == 4761.7
    assert first['rdf_peaks']['head'] == {'peak_nm': 2.6, 'peak_g': 24.8}
    assert first['rdf_peaks']['tail']['peak_nm'] == 1.65
    assert first['rdf_peaks']['tail_minus_head_nm'] == -0.95
    assert first['energy']['attempt'] == '0002-20260101'
    assert first['measured'] == 42.0
    assert record['energy_fit']['points'] == 2
    assert record['energy_fit']['slope'] == pytest.approx(-0.451015, abs=5e-7)  # rounded to six decimals
    assert record['energy_fit']['r2'] == 1.0
    assert record['inputs'] == payload()
    assert record['scientifically_validated'] is False
    assert 'series' not in json.dumps(record)
    assert all(row['comparability']['ok'] for row in record['runs'])


def test_a_run_without_an_energy_record_keeps_a_null_energy_and_stays_comparable(tmp_path):
    staged(tmp_path, 'run-a', record=structure_record(), energy=energy_record())
    staged(tmp_path, 'run-b', record=structure_record())

    record = comparison.run(tmp_path, payload())

    by_run = {row['run']: row for row in record['runs']}
    assert by_run['run-b']['energy'] is None
    assert by_run['run-b']['comparability']['ok'] is True
    assert record['energy_fit']['points'] == 1
    assert record['energy_fit']['slope'] is None


def test_a_mismatched_measurement_is_flagged_in_the_pinned_record(tmp_path):
    staged(tmp_path, 'run-a', record=structure_record(), energy=energy_record())
    staged(tmp_path, 'run-b', record=structure_record(unit=None), energy=energy_record(total=-1970.0))

    record = comparison.run(tmp_path, payload())

    by_run = {row['run']: row for row in record['runs']}
    assert by_run['run-a']['comparability'] == {'ok': True, 'reasons': []}
    assert by_run['run-b']['comparability']['ok'] is False
    assert 'bead pairs' in by_run['run-b']['comparability']['reasons'][0]
