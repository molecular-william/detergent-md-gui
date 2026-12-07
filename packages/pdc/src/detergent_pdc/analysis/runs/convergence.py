"""`pdc-convergence`: one seed's replicas, read from the records they published, and their ensemble spread.

A seed is a starting state; a replica is an independent production run started from it with fresh velocities. The
question this analysis answers is what the family measured, not whether the family passed: it stages each completed
replica's newest published `pdc-structure` record (the `pdc-comparison` pattern) and nothing else -- no trajectory, no
GROMACS -- and writes per-replica series, the ensemble mean and standard error per time bin, and the last-window
means for the observables the structure record states.

The family is found from the workspace's manifests, because the source hook is handed only the seed's run directory:
a replica is a sibling run whose manifest names this seed in `seed_run_id` and whose status is `completed`. At least
two completed replicas are required, and every one of them must have published a structure record; the analysis is
queued when the family finishes, so a missing record is an error worth naming rather than a family quietly measured
with one replica missing.

Nothing here declares convergence. The record carries the numbers, its method, its window and a caveat that no
tolerance was applied; `scientifically_validated` is false. A converged ensemble is a judgement a person makes from
these series, and a pass/fail field would be that judgement pretending to be a measurement.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
from dashboard import files

from . import comparison, structure

RECORD = 'pdc-convergence.json'
FIGURE = 'pdc-convergence.png'
SCHEMA_VERSION = 1
#: The last-window fraction: the final tenth of the common sampled span. A 300 ns replica's last window is therefore
#: its final 30 ns, long enough to hold several sampled frames and short enough to describe the end of the run.
WINDOW_FRACTION = 0.10
#: The bins every per-replica series is averaged into. A structure record samples at most `MAX_FRAMES` (400) frames,
#: so 100 bins keep roughly three samples per replica per bin, which is enough to average without smoothing the run's
#: own shape away. The bins are over the window every replica's series covers, so the ensemble is never computed over
#: a time one of the replicas never sampled.
BINS = 100

#: The observables that carry a time series, in the order the record states them. `path` walks the `pdc-structure`
#: record; `series_key` is the column inside that block's `series`; `scalar` is the record's own whole-leg mean, kept
#: so an older or partial record that publishes only the summary still contributes a number across replicas.
SERIES = (
    {'key': 'rg_nm', 'label': 'Radius of gyration', 'unit': 'nm',
     'path': ('shape_nm', 'rg'), 'series_key': 'rg_nm', 'scalar': 'mean'},
    {'key': 'asphericity_nm2', 'label': 'Asphericity', 'unit': 'nm²',
     'path': ('shape_nm', 'asphericity_nm2'), 'series_key': 'values', 'scalar': 'mean'},
    {'key': 'relative_shape_anisotropy', 'label': 'Relative shape anisotropy', 'unit': '',
     'path': ('shape_nm', 'relative_shape_anisotropy'), 'series_key': 'values', 'scalar': 'mean'},
    {'key': 'aggregation_largest', 'label': 'Largest micelle cluster', 'unit': 'molecules',
     'path': ('aggregation',), 'series_key': 'largest', 'scalar': 'largest_mean'},
    {'key': 'aggregation_clusters', 'label': 'Micelle cluster count', 'unit': 'clusters',
     'path': ('aggregation',), 'series_key': 'clusters', 'scalar': 'cluster_count_mean'},
    {'key': 'aggregation_free', 'label': 'Free detergent molecules', 'unit': 'molecules',
     'path': ('aggregation',), 'series_key': 'free', 'scalar': 'free_mean'},
)


# ------------------------------------------------------------------------------------------------------------------
# The payload


def validate_payload(payload):
    """The payload contract: this analysis takes no options.

    It reads whichever completed replicas the seed's family holds, so there is nothing a request could narrow that
    the family itself does not state. An unknown key is refused rather than dropped: a reader who typed one would
    believe it took effect while the record reported the whole family.
    """
    if payload is None:
        return {}
    if not isinstance(payload, dict):
        raise ValueError('the pdc-convergence payload must be an object')
    if payload:
        raise ValueError(f'pdc-convergence takes no payload, not the key(s) '
                         f'{", ".join(str(key) for key in sorted(payload, key=str))}')
    return {}


# ------------------------------------------------------------------------------------------------------------------
# Sources: the seed's family, resolved from the manifests


def _read(path):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None


def _field(manifest, key):
    """One family field: the manifest's top level first, then the run's `settings`.

    The run model states a replica's family fields beside its id and status; the engine may instead persist them as
    settings, and a reader that only looked in one place would find no family at all. `None` and `''` both mean
    absent, so a field that was never set is not mistaken for a value.
    """
    value = manifest.get(key)
    if value in (None, ''):
        value = (manifest.get('settings') or {}).get(key)
    return value


def _text(value):
    return None if value in (None, '') else str(value)


def _seed_id(run_dir):
    """The seed's own row id: its manifest's `id`, else the directory name the run is stored under."""
    manifest = _read(Path(run_dir) / 'manifest.json') or {}
    return str(manifest.get('id') or Path(run_dir).name)


def _family(run_dir, seed_id):
    """The sibling manifests that name this seed as their `seed_run_id`, completed or not."""
    family = []
    for path in sorted(Path(run_dir).parent.glob('*/manifest.json')):
        manifest = _read(path)
        if not isinstance(manifest, dict):
            continue
        if _text(_field(manifest, 'seed_run_id')) != seed_id:
            continue
        family.append((path.parent, manifest))
    return family


def sources(run_dir, payload=None):
    """Stage each completed replica's newest `pdc-structure` record and its manifest.

    The hook runs in the coordinator's process with the seed's `run_dir`; the replicas are sibling run directories,
    so the workspace's `runs/*/manifest.json` files are the family store. Two completed replicas are the floor: one
    replica is a run, not an ensemble, and a family smaller than planned is refused by name rather than reported as
    if it were the whole experiment. A replica with no published structure record is refused too, because the
    analysis is queued after the family has finished and a missing record there is a real absence, not a race.
    """
    validate_payload(payload)
    run_dir = Path(run_dir)
    seed_id = _seed_id(run_dir)
    completed = [(directory, manifest) for directory, manifest in _family(run_dir, seed_id)
                 if (manifest.get('status') or '') == 'completed']
    if len(completed) < 2:
        raise ValueError(f'the seed {seed_id} has {len(completed)} completed replica(s) under {run_dir.parent}; '
                         'convergence needs at least 2 completed replicas')
    entries = {}
    for directory, manifest in completed:
        replica_id = str(manifest.get('id') or directory.name)
        newest = comparison._newest_attempt(directory, replica_id, 'pdc-structure')
        if newest is None:
            raise ValueError(f'replica {replica_id} has published no pdc-structure record; convergence reads '
                             'published structure records and is queued when every replica has one')
        attempt, record = newest
        # The attempt is part of the staged name: the producer has no other way to state which attempt it read, and
        # the record names that attempt so a reader can find the numbers' origin.
        entries[f'replicas/{replica_id}/{attempt}/structure.json'] = record
        entries[f'replicas/{replica_id}/manifest.json'] = directory / 'manifest.json'
    return entries


# ------------------------------------------------------------------------------------------------------------------
# The ensemble arithmetic


def ensemble(values):
    """Mean, standard error of the mean and count across replicas for one bin or one window.

    The SEM is the sample standard deviation (ddof = 1) of the per-replica values divided by the square root of how
    many replicas contributed. It is *not* the within-replica frame-to-frame SEM a `pdc-structure` record reports;
    a null SEM with one contributor is the honest answer, and 0.0 would claim certainty from a single run.
    """
    present = [float(value) for value in values if value is not None]
    if not present:
        return {'mean': None, 'sem': None, 'count': 0}
    mean = float(np.mean(present))
    sem = float(np.std(present, ddof=1) / math.sqrt(len(present))) if len(present) > 1 else None
    return {'mean': mean, 'sem': sem, 'count': len(present)}


def ensemble_columns(columns):
    """The per-bin ensemble of several per-replica columns: mean, SEM and count lists, `None` where absent."""
    rows = [ensemble(column) for column in zip(*columns)] if columns else []
    return {'mean': [row['mean'] for row in rows], 'sem': [row['sem'] for row in rows],
            'count': [row['count'] for row in rows]}


def common_window(series_list, bins=BINS):
    """The time window every replica's series covers, and its bin width; `None` when they do not overlap.

    Replicas of one seed run the same length, but their samples need not share a grid: the stride is chosen per file,
    and a record may sample a different number of frames. Binning over the shared overlap is what makes a per-bin
    ensemble a comparison of the same time rather than of two different sampling plans.
    """
    starts = [times[0] for times, _values in series_list if times]
    ends = [times[-1] for times, _values in series_list if times]
    if not starts or max(starts) >= min(ends):
        return None
    start, end = max(starts), min(ends)
    return {'start_ns': start, 'end_ns': end, 'bins': int(bins), 'width_ns': (end - start) / int(bins)}


def binned_mean(times, values, window):
    """One replica's per-bin means on `window`: every sample in a bin averaged, `None` where the bin has none."""
    width = window['width_ns']
    buckets = [[] for _ in range(window['bins'])]
    for time, value in zip(times, values):
        index = int((time - window['start_ns']) // width)
        buckets[min(max(index, 0), window['bins'] - 1)].append(float(value))
    return [float(np.mean(bucket)) if bucket else None for bucket in buckets]


def window_mean(times, values, start_ns):
    """One replica's mean over the samples at or after `start_ns`, or `None` when it sampled none there."""
    kept = [float(value) for time, value in zip(times, values) if time >= start_ns]
    return float(np.mean(kept)) if kept else None


# ------------------------------------------------------------------------------------------------------------------
# One structure record's observables


def _node(record, path):
    node = record
    for name in path:
        if not isinstance(node, dict):
            return None
        node = node.get(name)
    return node if isinstance(node, dict) else None


def _number(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _integer(value):
    number = _number(value)
    return None if number is None or number != int(number) else int(number)


def _pairs(times, values):
    """`(sorted times, values)` from one block's `series`, or `None` when the pair is absent or unusable."""
    try:
        times = [float(value) for value in times or ()]
        values = [float(value) for value in values or ()]
    except (TypeError, ValueError):
        return None
    if not times or len(times) != len(values) or not all(math.isfinite(value) for value in times + values):
        return None
    ordered = sorted(zip(times, values))
    return [time for time, _value in ordered], [value for _time, value in ordered]


def _series_from(block, key):
    series = (block or {}).get('series') or {}
    return _pairs(series.get('time_ns'), series.get(key))


def _contact_label(first, second):
    return f'{str(first).title()}–{second} contacts'


def observables(record):
    """Every observable one published structure record states, keyed the same way for every replica.

    A series is read from `series` when there is one, and the record's own whole-leg mean is kept beside it; a
    structure record that publishes only the mean still contributes that number across replicas. The contact groups
    are read by their own `first`/`second` names, so a group a run could not measure is simply absent and the
    ensemble reports it with fewer contributors rather than with a fabricated zero.
    """
    found = {}
    for spec in SERIES:
        block = _node(record, spec['path'])
        if block is None:
            continue
        series = _series_from(block, spec['series_key'])
        scalar = _number(block.get(spec['scalar']))
        if series is None and scalar is None:
            continue
        found[spec['key']] = {'label': spec['label'], 'unit': spec['unit'],
                              'times': series[0] if series else None,
                              'values': series[1] if series else None,
                              'scalar': scalar}
    for group in (record.get('contacts') or {}).get('groups') or ():
        first, second = group.get('first'), group.get('second')
        if not first or not second:
            continue
        series = _series_from(group, 'contacts')
        scalar = _number(group.get('mean'))
        if series is None and scalar is None:
            continue
        found[f'contact_{first}_{second}'] = {
            'label': _contact_label(first, second),
            'unit': str(group.get('unit') or ('molecules' if first == 'protein' else 'bead pairs')),
            'times': series[0] if series else None,
            'values': series[1] if series else None,
            'scalar': scalar}
    return found


def peaks(record):
    """The RDF rows' strongest-shell peaks, keyed by pair: single values, so they are compared across replicas.

    A radial distribution's curve is not a time series and is not averaged here; the number a reader compares is the
    peak each record already reported. A row without a peak is left out rather than compared as zero.
    """
    found = {}
    for entry in record.get('rdf') or ():
        first, second = entry.get('first'), entry.get('second')
        if not first or not second:
            continue
        key = f'rdf_{first}_{second}'
        if key in found:
            continue
        peak_nm, peak_g = _number(entry.get('first_peak_nm')), _number(entry.get('first_peak_g'))
        if peak_nm is None and peak_g is None:
            continue
        found[key] = {'first': str(first), 'second': str(second),
                      'label': f"{entry.get('first_label') or first}→{entry.get('second_label') or second}",
                      'peak_nm': peak_nm, 'peak_g': peak_g}
    return found


# ------------------------------------------------------------------------------------------------------------------
# The staged replicas


def _staged_replicas(work):
    """The replicas the hook staged, ordered by their replica index then id, with the attempt each record came from."""
    rows = []
    root = Path(work) / 'replicas'
    for directory in sorted(root.iterdir()) if root.is_dir() else ():
        if not directory.is_dir():
            continue
        manifest = _read(directory / 'manifest.json') or {}
        records = sorted(directory.glob('*/structure.json'))
        if not records:
            raise ValueError(f'replica {directory.name} has no staged structure record; convergence cannot read it')
        record = _read(records[-1])
        if not isinstance(record, dict):
            raise ValueError(f'replica {directory.name} structure record is not readable; convergence cannot read it')
        rows.append({'id': str(manifest.get('id') or directory.name), 'manifest': manifest, 'record': record,
                     'attempt': records[-1].parent.name,
                     'seed_run_id': _text(_field(manifest, 'seed_run_id'))})
    rows.sort(key=lambda row: (_integer(_field(row['manifest'], 'replica_index')) is None,
                               _integer(_field(row['manifest'], 'replica_index')) or 0, row['id']))
    return rows


def _rounded(value, digits=6):
    number = _number(value)
    return None if number is None else round(number, digits)


def _digest(result):
    """One `ensemble` result with its numbers rounded, ready for JSON."""
    return {'mean': _rounded(result['mean']), 'sem': _rounded(result['sem']), 'count': int(result['count'])}


def _digest_columns(result):
    return {'mean': [_rounded(value) for value in result['mean']],
            'sem': [_rounded(value) for value in result['sem']],
            'count': [int(value) for value in result['count']]}


def _replica_row(row):
    manifest, record = row['manifest'], row['record']
    return {'id': row['id'], 'label': str(manifest.get('label') or row['id']),
            'index': _integer(_field(manifest, 'replica_index')),
            'count': _integer(_field(manifest, 'replica_count')),
            'velocity_seed': _integer(_field(manifest, 'replica_seed')),
            'ns': _rounded(_field(manifest, 'replica_ns')),
            'structure_attempt': row['attempt'],
            'frames_sampled': (record.get('sampling') or {}).get('frames_sampled'),
            'leg': (record.get('leg') or {}).get('name')}


# ------------------------------------------------------------------------------------------------------------------
# The figure


def draw_figure(path, replica_rows, observables_record):
    """One figure: every observables' per-replica traces, the ensemble mean, and the mean ± SEM band.

    A trace is one replica's binned series, left broken where a bin has no sample; the band is the spread across
    replicas and is drawn around the ensemble mean, never around a single run. A record with no series has no figure.
    """
    panels = [(key, item) for key, item in observables_record.items() if 'series' in item]
    if not panels:
        return
    columns = 2
    rows = math.ceil(len(panels) / columns)
    figure = structure._figure((12.5, 2.7 * rows + 0.9))
    colours = ('#2455b0', '#c98a1f', '#2f8f6b', '#a34f9b', '#7a869a', '#b0573a')
    names = {row['id']: (f"r{row['index']}" if row['index'] is not None else row['id'])
             for row in replica_rows}
    for index, (_key, item) in enumerate(panels):
        axis = figure.add_subplot(rows, columns, index + 1)
        series = item['series']
        times = series['time_ns']
        for number, (replica_id, values) in enumerate(series['replicas'].items()):
            axis.plot(times, [np.nan if value is None else value for value in values],
                      color=colours[number % len(colours)], linewidth=0.8, alpha=0.55,
                      label=names.get(replica_id, replica_id))
        mean = [np.nan if value is None else value for value in series['ensemble']['mean']]
        axis.plot(times, mean, color='#111111', linewidth=1.4, label='mean')
        low = [np.nan if None in (value, spread) else value - spread
               for value, spread in zip(series['ensemble']['mean'], series['ensemble']['sem'])]
        high = [np.nan if None in (value, spread) else value + spread
                for value, spread in zip(series['ensemble']['mean'], series['ensemble']['sem'])]
        if any(np.isfinite(value) for value in low):
            axis.fill_between(times, low, high, color='#2455b0', alpha=0.16, label='mean ± SEM')
        title = item['label'] + (f" ({item['unit']})" if item['unit'] else '')
        axis.set_title(title, fontsize=9.5)
        axis.set_xlabel('time (ns)', fontsize=8.5)
        axis.grid(alpha=.18)
        if index == 0:
            axis.legend(fontsize=6.5, framealpha=0.6)
    figure.suptitle('Replica convergence · per-replica traces and the ensemble mean ± SEM', fontsize=12)
    structure._note(figure, f'{len(replica_rows)} replicas · {BINS} bins over the common sampled window · '
                            'band = SEM across replicas · reports the numbers and does not declare convergence')
    figure.savefig(path, dpi=150)


# ------------------------------------------------------------------------------------------------------------------
# The record


def _method():
    return ('A seed\'s replicas are read from the records they published, never from a trajectory: for every '
            'completed replica whose manifest names this seed, the newest `pdc-structure` record and the manifest '
            'are staged, and no GROMACS run is made. An observable is kept when that record publishes a time series '
            '(Rg, asphericity, relative shape anisotropy, the aggregation numbers and each contact group) and the '
            'record\'s own whole-leg mean is kept beside it; a record that publishes only the mean still contributes '
            'that number across replicas. The RDF rows contribute their strongest-shell peaks as single values. '
            f'Each per-replica series is averaged into {BINS} equal bins over the time window every replica covers, '
            'so a bin holds the same interval for every run; the record states the ensemble mean and the standard '
            'error of the mean across replicas per bin (sample standard deviation / sqrt(n), null when fewer than '
            'two replicas report). The last window is the final '
            f'{WINDOW_FRACTION:.0%} of that common span: each replica\'s mean there and the ensemble mean of those '
            'means. The whole-leg ensembles use each structure record\'s own mean. The record reports these numbers '
            'and applies no convergence tolerance.')


def _caveats(*, has_series, has_peaks, no_window):
    caveats = [
        'It reports the numbers and does not declare convergence: no tolerance, threshold or pass/fail verdict is '
        'applied, and scientifically_validated is false. Whether these replicas have converged is a judgement a '
        'person makes from the series, not a field this record sets.',
        'The SEM is across replicas -- the sample standard deviation of the per-replica values divided by the square '
        'root of the number of replicas -- not the within-replica frame-to-frame SEM each pdc-structure record '
        'reports. With a handful of replicas it is a coarse estimate, and a null SEM means fewer than two replicas '
        'reported that bin.',
        'Each per-replica series is that replica\'s published structure series averaged into the bins of the common '
        'sampled window; the raw sampled series stays in the replica\'s own pdc-structure record.',
        'The replicas share the seed\'s coordinates and topology and differ only in their initial velocities, so '
        'their spread describes that source of variation, not a different seed state, force field or box.',
        'No trajectory was read and no GROMACS run was made: every number comes from the published pdc-structure '
        'records at the attempts this record names.',
        'The RDF rows are the single strongest-shell peak each replica\'s record reports, not a series: they are '
        'compared across replicas as one number per replica.',
    ]
    if not has_series:
        caveats.append('No replica published a usable time series, so no per-bin ensemble or figure was computed; '
                       'the whole-leg means across replicas are reported instead.')
    if not has_peaks:
        caveats.append('No replica published a protein radial-distribution peak, so no RDF peak is compared.')
    if no_window:
        caveats.append('The replicas\' sampled windows do not overlap for ' + ', '.join(no_window) +
                       ', so those observables are reported as whole-leg means only.')
    return caveats


def _observable_record(entries):
    """One observable's per-replica whole-leg means, per-bin series and last-window means."""
    first = entries[0][1]
    item = {'label': first['label'], 'unit': first['unit'],
            'whole_leg': {'replicas': {replica_id: _rounded(observable['scalar'])
                                       for replica_id, observable in entries},
                          'ensemble': _digest(ensemble([observable['scalar']
                                                        for _replica_id, observable in entries]))}}
    series_entries = [(replica_id, observable['times'], observable['values'])
                      for replica_id, observable in entries if observable['times'] is not None]
    window = common_window([(times, values) for _replica_id, times, values in series_entries]) \
        if series_entries else None
    if window is None:
        return item, 'no_window' if series_entries else None
    columns = {replica_id: binned_mean(times, values, window) for replica_id, times, values in series_entries}
    start_ns = window['end_ns'] - WINDOW_FRACTION * (window['end_ns'] - window['start_ns'])
    window_values = {replica_id: window_mean(times, values, start_ns)
                     for replica_id, times, values in series_entries}
    item['series'] = {
        'time_ns': [round(window['start_ns'] + (index + 0.5) * window['width_ns'], 4)
                    for index in range(window['bins'])],
        'window': {'start_ns': round(window['start_ns'], 6), 'end_ns': round(window['end_ns'], 6),
                   'bins': window['bins'], 'width_ns': round(window['width_ns'], 6)},
        'replicas': {replica_id: [_rounded(value) for value in values]
                     for replica_id, values in columns.items()},
        'ensemble': _digest_columns(ensemble_columns([columns[replica_id]
                                                      for replica_id, _times, _values in series_entries]))}
    item['last_window'] = {
        'start_ns': round(start_ns, 6), 'end_ns': round(window['end_ns'], 6),
        'fraction': WINDOW_FRACTION,
        'replicas': {replica_id: _rounded(value) for replica_id, value in window_values.items()},
        'ensemble': _digest(ensemble(list(window_values.values())))}
    return item, None


def _peak_record(entries):
    """One RDF peak pair's values across replicas (nm and g), each with its own ensemble."""
    first = entries[0][1]
    record = {'first': first['first'], 'second': first['second'], 'label': first['label']}
    for field, key in (('peak_nm', 'peak_nm'), ('peak_g', 'peak_g')):
        record[field] = {'replicas': {replica_id: _rounded(entry[key])
                                      for replica_id, entry in entries},
                         'ensemble': _digest(ensemble([entry[key] for _replica_id, entry in entries]))}
    return record


def run(work, payload=None):
    """Read the staged replica records, write `pdc-convergence.json` and its one figure, and answer the summary."""
    validate_payload(payload)
    work = Path(work)
    replicas = _staged_replicas(work)
    if len(replicas) < 2:
        raise ValueError(f'{len(replicas)} replica(s) are staged; convergence needs at least 2 completed replicas')
    seed_manifest = _read(work / 'manifest.json') or {}
    seed_id = str(seed_manifest.get('id') or next((row['seed_run_id'] for row in replicas
                                                   if row['seed_run_id']), ''))
    replica_rows = [_replica_row(row) for row in replicas]

    measured = {row['id']: observables(row['record']) for row in replicas}
    peak_values = {row['id']: peaks(row['record']) for row in replicas}
    keys = [spec['key'] for spec in SERIES if any(spec['key'] in found for found in measured.values())]
    keys.extend(sorted({key for found in measured.values() for key in found if key.startswith('contact_')}))

    observables_record, no_window = {}, []
    for key in keys:
        entries = [(row['id'], measured[row['id']][key]) for row in replicas if key in measured[row['id']]]
        item, absent = _observable_record(entries)
        if absent == 'no_window':
            no_window.append(key)
        observables_record[key] = item

    peak_record = {}
    for key in sorted({key for found in peak_values.values() for key in found}):
        peak_record[key] = _peak_record([(row['id'], peak_values[row['id']][key])
                                         for row in replicas if key in peak_values[row['id']]])

    has_series = any('series' in item for item in observables_record.values())
    figures = []
    if has_series:
        draw_figure(work / FIGURE, replica_rows, observables_record)
        figures.append(FIGURE)

    record = {
        'schema_version': SCHEMA_VERSION,
        'kind': 'pdc-convergence',
        'created_at': files.now_iso(),
        'seed': {'id': seed_id, 'label': str(seed_manifest.get('label') or seed_id),
                 'ns': _rounded((seed_manifest.get('settings') or {}).get('seed_ns'))},
        'replicas': replica_rows,
        'bins': BINS,
        'window_fraction': WINDOW_FRACTION,
        'observables': observables_record,
        'rdf_peaks': peak_record,
        'figures': figures,
        'method': _method(),
        'caveats': _caveats(has_series=has_series, has_peaks=bool(peak_record), no_window=no_window),
        'scientifically_validated': False,
    }
    files.atomic_json(work / RECORD, record)
    return {'seed': seed_id, 'replicas': [row['id'] for row in replica_rows],
            'observables': list(observables_record),
            'last_window': {key: item.get('last_window', {}).get('ensemble', {}).get('mean')
                            for key, item in observables_record.items()},
            'rdf_peaks': list(peak_record), 'figures': figures}
