"""The convergence record: what it stages, how the ensemble is averaged, and what it refuses.

Every structure record here is a small hand-written fixture in the shape `pdc-structure` publishes. The producer reads
published JSON only -- it reads no trajectory and runs no GROMACS -- so the tests can state the exact numbers a reader
would compare, and the fixture manifests are the family store the source hook scans.
"""
from __future__ import annotations

import json

import pytest
from detergent_pdc.analysis.runs import convergence

SEED = 'seed-1'


def write(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(body) if not isinstance(body, str) else body)


def manifest(run_id, *, index=None, status='completed', seed_id=SEED, **overrides):
    body = {'id': run_id, 'label': f'family {run_id}', 'run_type': 'pdc', 'status': status,
            'protocol_role': 'replica' if index is not None else 'seed'}
    if index is not None:
        body.update({'seed_run_id': seed_id, 'replica_index': index, 'replica_count': 3,
                     'replica_seed': 100 + index, 'replica_ns': 300.0})
    body.update(overrides)
    return body


def structure_record(rg_values, *, times=(0.0, 100.0), head=27.6, tail=30.9, largest=43,
                     head_peak=2.6):
    """A `pdc-structure` record carrying the series and scalars the convergence producer reads."""
    return {
        'kind': 'pdc-structure', 'schema_version': 3,
        'sampling': {'frames_in_file': 400, 'frames_sampled': 2},
        'leg': {'name': 'Replica production', 'stage_directory': '06_replica'},
        'shape_nm': {
            'rg': {'mean': sum(rg_values) / len(rg_values), 'sem': 0.1,
                   'series': {'time_ns': list(times), 'rg_nm': list(rg_values)}},
            'asphericity_nm2': {'mean': 16.0, 'sem': 0.5,
                                'series': {'time_ns': list(times), 'values': [16.0] * len(times)}},
            'relative_shape_anisotropy': {'mean': 0.27, 'sem': 0.01,
                                          'series': {'time_ns': list(times), 'values': [0.27] * len(times)}},
            'subject': 'every detergent bead in the sample'},
        'aggregation': {'largest_mean': float(largest), 'cluster_count_mean': 13.0, 'free_mean': 80.0,
                        'series': {'time_ns': list(times), 'largest': [largest] * len(times),
                                   'clusters': [13] * len(times), 'free': [80] * len(times)}},
        'contacts': {'groups': [
            {'first': 'protein', 'second': 'head', 'unit': 'molecules', 'mean': head, 'sem': 2.0,
             'series': {'time_ns': list(times), 'contacts': [head] * len(times)}},
            {'first': 'protein', 'second': 'tail', 'unit': 'molecules', 'mean': tail, 'sem': 2.0,
             'series': {'time_ns': list(times), 'contacts': [tail] * len(times)}},
            {'first': 'water', 'second': 'head', 'unit': 'bead pairs', 'mean': 5200.0, 'sem': 63.0,
             'series': {'time_ns': list(times), 'contacts': [5200.0] * len(times)}},
            {'first': 'water', 'second': 'tail', 'unit': 'bead pairs', 'mean': 458.0, 'sem': 30.0,
             'series': {'time_ns': list(times), 'contacts': [458.0] * len(times)}},
        ]},
        'rdf': [
            {'first': 'protein', 'second': 'head', 'first_label': 'receptor COM', 'second_label': 'head COM',
             'first_peak_nm': head_peak, 'first_peak_g': 24.8},
            {'first': 'protein', 'second': 'tail', 'first_label': 'receptor COM',
             'second_label': 'tail (TAIL1)', 'first_peak_nm': 1.65, 'first_peak_g': 52.1},
        ],
        'protein_present': True, 'scientifically_validated': False,
    }


def publish(root, run_id, record, attempt='0001-20260101'):
    directory = root / 'runs' / run_id / 'analyses' / 'pdc-structure' / attempt
    write(directory / 'result.json', {'output_directory': 'output'})
    write(directory / 'output' / 'pdc-structure.json', record)
    return directory / 'output' / 'pdc-structure.json'


def family(root, records=(('r1', 1, (1.0, 10.0)), ('r2', 2, (2.0, 20.0)), ('r3', 3, (3.0, 30.0)))):
    """A seed and its replicas on disk: manifest, published structure record, and the newest attempt only."""
    write(root / 'runs' / SEED / 'manifest.json', manifest(SEED))
    for run_id, index, rg in records:
        write(root / 'runs' / run_id / 'manifest.json', manifest(run_id, index=index))
        publish(root, run_id, structure_record(rg))
    return root / 'runs' / SEED


def staged(work, records=(('r1', 1, (1.0, 10.0)), ('r2', 2, (2.0, 20.0)), ('r3', 3, (3.0, 30.0)))):
    """The work directory `sources` would have staged: one manifest and one attempt's record per replica."""
    write(work / 'manifest.json', {**manifest(SEED), 'settings': {'seed_ns': 10.0}})
    for run_id, index, rg in records:
        base = work / 'replicas' / run_id
        write(base / 'manifest.json', manifest(run_id, index=index))
        write(base / '0001-20260101' / 'structure.json', structure_record(rg))
    return work


# ------------------------------------------------------------------------------------------------------------------
# The payload and the registration


def test_the_payload_takes_nothing():
    assert convergence.validate_payload(None) == {}
    assert convergence.validate_payload({}) == {}
    with pytest.raises(ValueError, match='takes no payload'):
        convergence.validate_payload({'window_ns': 30})


def test_the_kind_is_registered_with_a_sources_hook_and_no_default_run_type():
    from detergent_pdc import kinds

    row = next(row for row in kinds.KINDS if row.name == 'pdc-convergence')
    assert row.run is convergence.run and row.source_hook is convergence.sources
    assert row.records_gmx_version is False, 'it reads published records, not trajectories'
    assert row.default_for_run_types == (), 'the family-completion trigger queues it, not a run type'
    assert 'replica' in row.ideal_result.lower() and 'convergence' in row.ideal_result.lower()

    from dashboard import features
    from dashboard.analysis import kinds as engine_kinds

    features.ensure()
    assert engine_kinds.known('pdc-convergence')
    assert 'pdc-convergence' not in engine_kinds.default_for('pdc')


# ------------------------------------------------------------------------------------------------------------------
# The sources


def test_sources_stage_each_completed_replicas_newest_record_and_manifest(tmp_path):
    root = tmp_path / 'workspace'
    seed = family(root)
    # A second, later attempt on r2: the newest published record is the one staged.
    newest = publish(root, 'r2', structure_record((9.0, 90.0)), attempt='0002-20260102')

    entries = convergence.sources(seed)

    assert entries['replicas/r1/0001-20260101/structure.json'] == \
        root / 'runs' / 'r1' / 'analyses' / 'pdc-structure' / '0001-20260101' / 'output' / 'pdc-structure.json'
    assert entries['replicas/r2/0002-20260102/structure.json'] == newest
    assert entries['replicas/r3/manifest.json'] == root / 'runs' / 'r3' / 'manifest.json'
    assert 'replicas/seed-1' not in str(entries), 'the seed is not a replica of itself'


def test_a_family_with_fewer_than_two_completed_replicas_is_refused(tmp_path):
    root = tmp_path / 'workspace'
    seed = family(root, records=(('r1', 1, (1.0, 10.0)), ('r2', 2, (2.0, 20.0))))
    write(root / 'runs' / 'r2' / 'manifest.json', manifest('r2', index=2, status='running'))

    with pytest.raises(ValueError, match='has 1 completed replica'):
        convergence.sources(seed)


def test_a_completed_replica_without_a_structure_record_is_refused_by_name(tmp_path):
    root = tmp_path / 'workspace'
    seed = family(root)
    (root / 'runs' / 'r3' / 'analyses').rename(root / 'runs' / 'r3' / 'no-analyses')

    with pytest.raises(ValueError, match='replica r3 has published no pdc-structure record'):
        convergence.sources(seed)


def test_the_family_fields_are_read_from_settings_when_the_top_level_omits_them(tmp_path):
    """The engine may persist the family fields as settings; a reader that only looked at one place finds none."""
    root = tmp_path / 'workspace'
    write(root / 'runs' / SEED / 'manifest.json', manifest(SEED))
    for run_id, index in (('r1', 1), ('r2', 2)):
        body = manifest(run_id)
        body.pop('seed_run_id', None)
        body['settings'] = {'seed_run_id': SEED, 'replica_index': index, 'replica_count': 2,
                            'replica_seed': 100 + index, 'replica_ns': 300.0}
        write(root / 'runs' / run_id / 'manifest.json', body)
        publish(root, run_id, structure_record((1.0, 2.0)))

    entries = convergence.sources(root / 'runs' / SEED)

    assert {'replicas/r1/manifest.json', 'replicas/r2/manifest.json'} <= set(entries)


# ------------------------------------------------------------------------------------------------------------------
# The arithmetic


def test_the_ensemble_is_the_mean_and_sample_sem_across_replicas():
    assert convergence.ensemble([1, 3]) == {'mean': 2.0, 'sem': 1.0, 'count': 2}
    assert convergence.ensemble([1, 2, 3])['mean'] == 2.0
    assert convergence.ensemble([1, 2, 3])['sem'] == pytest.approx(0.5773502691896258)
    assert convergence.ensemble([4]) == {'mean': 4.0, 'sem': None, 'count': 1}
    assert convergence.ensemble([None, None]) == {'mean': None, 'sem': None, 'count': 0}
    assert convergence.ensemble([None, 2, 4])['mean'] == 3.0 and convergence.ensemble([None, 2, 4])['count'] == 2


def test_binning_averages_each_replicas_samples_in_the_bins_it_shares():
    window = convergence.common_window([([0.0, 0.5, 2.0], [1.0, 3.0, 5.0]), ([0.0, 2.0], [2.0, 6.0])], bins=2)

    assert window['start_ns'] == 0.0 and window['end_ns'] == 2.0 and window['width_ns'] == 1.0
    assert convergence.binned_mean([0.0, 0.5, 2.0], [1.0, 3.0, 5.0], window) == [2.0, 5.0]
    assert convergence.window_mean([0.0, 0.5, 2.0], [1.0, 3.0, 5.0], 1.0) == 5.0
    assert convergence.common_window([([0.0, 1.0], [1.0, 2.0]), ([5.0, 6.0], [3.0, 4.0])]) is None


# ------------------------------------------------------------------------------------------------------------------
# The record


def test_run_writes_the_per_bin_ensemble_the_last_window_and_the_no_verdict_caveat(tmp_path):
    staged(tmp_path)

    summary = convergence.run(tmp_path, {})

    record = json.loads((tmp_path / convergence.RECORD).read_text())
    assert summary['seed'] == SEED and summary['replicas'] == ['r1', 'r2', 'r3']
    assert summary['last_window']['rg_nm'] == 20.0
    assert record['seed'] == {'id': SEED, 'label': 'family seed-1', 'ns': 10.0}
    assert [row['id'] for row in record['replicas']] == ['r1', 'r2', 'r3']
    assert [row['index'] for row in record['replicas']] == [1, 2, 3]
    assert [row['velocity_seed'] for row in record['replicas']] == [101, 102, 103]
    assert all(row['structure_attempt'] == '0001-20260101' for row in record['replicas'])

    rg = record['observables']['rg_nm']
    assert rg['series']['window'] == {'start_ns': 0.0, 'end_ns': 100.0, 'bins': 100, 'width_ns': 1.0}
    assert rg['series']['time_ns'][0] == 0.5 and rg['series']['time_ns'][-1] == 99.5
    # Every replica's first sample is in bin 0 and its last in bin 99, so the ensemble is over three runs there.
    assert rg['series']['ensemble']['mean'][0] == 2.0
    assert rg['series']['ensemble']['sem'][0] == pytest.approx(0.57735, abs=1e-6)
    assert rg['series']['ensemble']['count'][0] == 3
    assert rg['series']['ensemble']['mean'][-1] == 20.0
    assert rg['series']['ensemble']['sem'][-1] == pytest.approx(5.773503, abs=1e-6)
    assert rg['series']['ensemble']['mean'][50] is None and rg['series']['ensemble']['count'][50] == 0
    assert rg['series']['replicas']['r1'][0] == 1.0 and rg['series']['replicas']['r1'][50] is None

    assert rg['last_window']['start_ns'] == 90.0 and rg['last_window']['fraction'] == 0.10
    assert rg['last_window']['replicas'] == {'r1': 10.0, 'r2': 20.0, 'r3': 30.0}
    assert rg['last_window']['ensemble']['mean'] == 20.0
    assert rg['last_window']['ensemble']['sem'] == pytest.approx(5.773503, abs=1e-6)
    # The whole-leg ensemble uses each record's own mean: 5.5, 11.0 and 16.5.
    assert rg['whole_leg']['ensemble']['mean'] == 11.0
    assert rg['whole_leg']['ensemble']['sem'] == pytest.approx(3.175426, abs=1e-6)

    head = record['observables']['contact_protein_head']
    assert head['unit'] == 'molecules' and head['whole_leg']['ensemble']['mean'] == 27.6
    assert record['observables']['contact_water_head']['unit'] == 'bead pairs'
    assert record['rdf_peaks']['rdf_protein_head']['peak_nm']['ensemble']['mean'] == 2.6
    assert record['rdf_peaks']['rdf_protein_tail']['peak_g']['ensemble']['mean'] == 52.1

    assert record['scientifically_validated'] is False
    assert any('does not declare convergence' in caveat for caveat in record['caveats'])
    assert not any(key in record for key in ('verdict', 'converged', 'passed', 'convergence'))

    assert record['figures'] == [convergence.FIGURE]
    assert (tmp_path / convergence.FIGURE).is_file()


def test_a_summary_only_record_is_reported_across_replicas_without_a_series_or_figure(tmp_path):
    write(tmp_path / 'manifest.json', {**manifest(SEED), 'settings': {'seed_ns': 10.0}})
    for run_id, index, mean in (('r1', 1, 4.0), ('r2', 2, 5.0), ('r3', 3, 6.0)):
        base = tmp_path / 'replicas' / run_id
        write(base / 'manifest.json', manifest(run_id, index=index))
        # An older record: the whole-leg mean exists, the per-frame series does not.
        write(base / '0001-20260101' / 'structure.json',
              {'shape_nm': {'rg': {'mean': mean, 'sem': 0.1}}, 'protein_present': True})

    convergence.run(tmp_path, {})

    record = json.loads((tmp_path / convergence.RECORD).read_text())
    rg = record['observables']['rg_nm']
    assert 'series' not in rg
    assert rg['whole_leg']['ensemble'] == {'mean': 5.0, 'sem': 0.57735, 'count': 3}
    assert record['rdf_peaks'] == {}
    assert record['figures'] == []
    assert any('No replica published a usable time series' in caveat for caveat in record['caveats'])
