"""Concentration-series osmotic-pressure evidence."""

import csv
import math
import re
from pathlib import Path

REQUIRED_MOLAL = (0.0, 0.5, 1.0, 1.5, 2.0, 2.5)

#: The measured 308 K carbohydrate dataset the panel compares simulated conditions against. It is a repository
#: reference, read in place, and it carries molality and pressure in bar but no uncertainty.
MEASURED_DATASET = Path('references/carbohydrate_osmotic_pressure_308K-v2.csv')
_SOLUTE = 'Solute'
_MOLALITY = 'Molality m (mol/kg)'
_PRESSURE = 'Osmotic Pressure Pi (bar)'
_HYDRATE = re.compile(r'\s+(?:mono|di|tri|tetra|penta|hexa|hepta|octa|nona|deca)hydrate\s*$', re.IGNORECASE)
_STEREO = re.compile(r'^[DL]\s*\([+-]\)\s*[-\u2013]?\s*', re.IGNORECASE)
_STEREO_PLAIN = re.compile(r'^[DL]\s*-\s*', re.IGNORECASE)


def solute_key(label):
    """The molecule name a dataset row's solute label names: hydration and stereo prefixes are not part of it."""
    name = _HYDRATE.sub('', str(label).strip())
    name = _STEREO.sub('', name)
    name = _STEREO_PLAIN.sub('', name)
    return name.strip().casefold()


def load_measured(path=None):
    """Map each solute's molecule key to its sorted ``(molality, pressure_bar)`` measurements.

    A missing dataset is not a crash: the panel simply has no measured values to compare against. A malformed row
    is refused rather than silently dropped, so a broken reference cannot hide as a partial curve.
    """
    source = Path(path) if path is not None else MEASURED_DATASET
    if not source.is_file():
        return {}
    series = {}
    with source.open(newline='', encoding='utf-8') as handle:
        for row in csv.DictReader(handle):
            try:
                molality = float(row[_MOLALITY])
                pressure = float(row[_PRESSURE])
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError(f'{source}: malformed measured row {row!r}') from exc
            if not math.isfinite(molality) or not math.isfinite(pressure):
                raise ValueError(f'{source}: non-finite measured row {row!r}')
            series.setdefault(solute_key(row[_SOLUTE]), []).append((molality, pressure))
    for points in series.values():
        points.sort()
    return series


def measured_pressure(series, molecule_id, molality):
    """The dataset's pressure at ``molality`` for ``molecule_id``, or None below its measured span.

    Exact rows are returned as measured and between neighbouring rows the pressure is linearly interpolated, as the
    panel says. Above the highest measured molality it is linearly extrapolated from the last measured interval, and
    flagged as extrapolated so the panel can mark it. Below the lowest measured row it is not extended -- the 0 molal
    control has no measured point by construction.
    """
    try:
        target = float(molality)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(target):
        return None
    points = series.get(solute_key(molecule_id)) or []
    if not points or target < points[0][0]:
        return None
    if target > points[-1][0]:
        if len(points) < 2 or points[-1][0] == points[-2][0]:
            return None
        (start_m, start_p), (end_m, end_p) = points[-2], points[-1]
        slope = (end_p - start_p) / (end_m - start_m)
        return {'pressure_bar': round(end_p + (target - end_m) * slope, 4),
                'interpolated': False, 'extrapolated': True}
    for index, (start_m, start_p) in enumerate(points):
        if abs(start_m - target) < 1e-9:
            return {'pressure_bar': start_p, 'interpolated': False}
        if index + 1 < len(points) and start_m < target < points[index + 1][0]:
            end_m, end_p = points[index + 1]
            fraction = (target - start_m) / (end_m - start_m)
            return {'pressure_bar': round(start_p + fraction * (end_p - start_p), 4), 'interpolated': True}
    return None


def pressure_from_force(force_kj_nm, area_nm2):
    force = float(force_kj_nm)
    area = float(area_nm2)
    if not math.isfinite(force):
        raise ValueError('Force must be finite')
    if not math.isfinite(area) or area <= 0:
        raise ValueError('area must be finite and greater than zero')
    return force / area


def validate_series(points, tier):
    if not isinstance(points, list):
        raise ValueError('Osmotic pressure points must be a list')
    by_molal = {}
    for point in points:
        try:
            molal = round(float(point['molal']), 6)
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError('Each osmotic point needs a molal concentration') from exc
        if not 0 <= molal <= 2.5:
            raise ValueError('Osmotic concentrations must span 0–2.5 molal')
        by_molal[molal] = point
    missing = [value for value in REQUIRED_MOLAL if value not in by_molal]
    if tier == 'evidence':
        short = [value for value, point in by_molal.items() if float(point.get('duration_ns', 0)) < 500]
        missing += [f'{value} molal requires 500 ns' for value in short]
        missing += [f'{value} molal target value and uncertainty' for value, point in by_molal.items()
                    if point.get('target_pressure') is None or point.get('target_uncertainty') is None]
    invalid = [value for value, point in by_molal.items()
               if point.get('flat_bottom_restraint') is not True or point.get('pressure_coupling') not in (None, 'z')]
    missing += [f'{value} molal restraint/coupling metadata' for value in invalid]
    return {'points': list(by_molal.values()), 'missing': missing,
            'complete': not missing, 'diagnostic_only': tier != 'evidence'}


def run(work_dir, payload):
    series = validate_series(payload.get('points', []), payload.get('tier', 'setup'))
    if not series['complete']:
        return {'status': 'insufficient_data', 'passed': False, **series}
    rows = []
    for point in series['points']:
        pressure = pressure_from_force(point['force_kj_nm'], point['area_nm2'])
        target = point.get('target_pressure')
        rows.append({'molal': point['molal'], 'pressure': pressure,
                     'uncertainty': float(point.get('uncertainty', 0)),
                     'target_pressure': target,
                     'target_residual': pressure - float(target) if target is not None else None})
    return {'status': 'complete', 'passed': True, **series, 'results': rows}
