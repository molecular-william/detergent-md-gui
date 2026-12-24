"""The osmotic comparison figure: one small subplot per selected series.

A series is one run. Each panel draws that sugar's measured curve (solid inside the measured rows, dotted where
the dataset is extrapolated above its highest row) and that series' own simulated points and line in one colour.
Every panel shares its axes, so the heights are directly comparable. The producer reads only the per-run series
rows and the measured dataset -- no trajectory, no GROMACS -- and returns PNG bytes; nothing is written to disk.
"""
from __future__ import annotations

import io
import math
import textwrap

from detergent_validation.analysis.validation import osmotic as measured

DPI = 150
MUTED = '#5a697d'
GRID = '#e8edf3'
INK = '#20303f'
MEASURED_COLOUR = '#2b3440'
MEASURED_TEMPERATURE_K = 308.15

#: Distinct categorical colours, one per selected series. The order is stable so the same selection draws the same
#: colours; a sugar or parameterization gets its own colour, never a line style on one plot.
SERIES_COLOURS = (
    '#2f6db3', '#d07a1f', '#2f8f6b', '#a34f9b', '#b0573a', '#6b7c93',
    '#8a6d3b', '#3f7f9f', '#c0392b', '#6a8f2f', '#7d5ba6', '#b8860b',
)
#: The default grid is 3x3: at most three columns and three rows, so at most nine series.
MAX_SERIES = 9
COLUMNS = 3
MIN_DIMENSION_IN = 2.0
MAX_DIMENSION_IN = 24.0
DEFAULT_COLUMN_IN = 2.9
DEFAULT_ROW_IN = 2.5
DEFAULT_PAD_IN = 1.3


def _dimension(name, value):
    """A caller-chosen overall figure width or height in inches, or None for the default."""
    if value in (None, ''):
        return None
    if isinstance(value, bool):
        raise ValueError(f'figure {name} must be a length in inches')
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f'figure {name} must be a length in inches') from None
    if not math.isfinite(number) or not MIN_DIMENSION_IN <= number <= MAX_DIMENSION_IN:
        raise ValueError(f'figure {name} must be between {MIN_DIMENSION_IN:g} and {MAX_DIMENSION_IN:g} inches')
    return number


def _figure(width, height, bottom=0.07):
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    figure = Figure(figsize=(width, height), dpi=DPI, layout='constrained')
    FigureCanvasAgg(figure)
    engine = figure.get_layout_engine()
    if engine is not None:
        engine.set(rect=(0.0, bottom, 1.0, 1.0 - bottom))
    return figure


def _save(figure):
    buffer = io.BytesIO()
    figure.savefig(buffer, format='png', dpi=figure.dpi)
    return buffer.getvalue()


def _empty(text):
    figure = _figure(5.6, 2.4)
    axis = figure.subplots()
    axis.axis('off')
    axis.text(0.5, 0.5, textwrap.fill(text, 60), ha='center', va='center', fontsize=9,
              color=MUTED, transform=axis.transAxes)
    return _save(figure)


def _points(series):
    """(x, pressure, error) for the conditions that actually measured, in x order."""
    points = []
    for condition in series.get('conditions') or []:
        report = condition.get('measured')
        if not isinstance(report, dict) or condition.get('molality') is None:
            continue
        try:
            y = float(report.get('pressure_bar'))
        except (TypeError, ValueError):
            continue
        if not math.isfinite(y):
            continue
        error = report.get('pressure_error_bar')
        try:
            error = float(error) if error is not None else 0.0
        except (TypeError, ValueError):
            error = 0.0
        points.append((float(condition['molality']), y, max(error, 0.0)))
    return sorted(points)


def _expected_positions(series):
    """The requested x positions in order, including those that produced no condition or no report."""
    expected = series.get('expected_molalities')
    if expected:
        return [float(value) for value in expected]
    return sorted({float(condition['molality_requested']) for condition in series.get('conditions') or []
                   if condition.get('molality_requested') is not None})


def render(series, measured_series=None, width=None, height=None):
    """Draw the selected series as PNG bytes. `series` is the list of per-run rows from `osmotic_series`.

    The default grid is 3x3 (at most three columns; fewer when fewer series are selected). `width` and `height`
    optionally set the overall figure dimensions in inches; a blank one keeps the default for the grid.
    """
    width = _dimension('width', width)
    height = _dimension('height', height)
    rows = [row for row in series or [] if isinstance(row, dict)]
    if not rows:
        return _empty('No series selected. Run a series above; the chart appears once a condition has a pressure report.')
    if len(rows) > MAX_SERIES:
        raise ValueError(f'at most {MAX_SERIES} series can be drawn at once')
    if measured_series is None:
        measured_series = measured.load_measured()
    rows = rows[:MAX_SERIES]

    # Shared limits: the measured curve can extend to the highest selected achieved/requested molality.
    x_max = 0.0
    y_max = 0.0
    for row in rows:
        for x, y, error in _points(row):
            x_max = max(x_max, x)
            y_max = max(y_max, y + error)
        for value in _expected_positions(row):
            if math.isfinite(value):
                x_max = max(x_max, value)
        sugar_points = measured_series.get(measured.solute_key(row.get('molecule_id'))) or []
        for molality, pressure in sugar_points:
            x_max = max(x_max, molality)
            y_max = max(y_max, pressure)
        if x_max > 0 and sugar_points:
            reference = measured.measured_pressure(measured_series, row.get('molecule_id'), x_max)
            if reference:
                y_max = max(y_max, reference['pressure_bar'])
    x_max = max(x_max, 0.5)
    y_max = max(y_max * 1.12, 1.0)

    count = len(rows)
    columns = min(COLUMNS, count)
    grid_rows = math.ceil(count / columns)
    width = width if width is not None else DEFAULT_COLUMN_IN * columns + 0.6
    height = height if height is not None else DEFAULT_ROW_IN * grid_rows + DEFAULT_PAD_IN
    figure = _figure(width, height, bottom=0.26 if grid_rows == 1 else 0.15)
    axes = figure.subplots(grid_rows, columns, sharex=True, sharey=True, squeeze=False)
    flat = [axis for row in axes for axis in row]

    for index, (axis, row) in enumerate(zip(flat, rows)):
        colour = SERIES_COLOURS[index % len(SERIES_COLOURS)]
        sugar_points = measured_series.get(measured.solute_key(row.get('molecule_id'))) or []
        if sugar_points:
            inside = [(m, p) for m, p in sugar_points if m <= x_max + 1e-9]
            if inside:
                axis.plot([m for m, _ in inside], [p for _, p in inside], color=MEASURED_COLOUR,
                          linewidth=1.0, marker='o', markersize=2.4, markerfacecolor='white',
                          markeredgewidth=0.7, label='measured', zorder=2)
            if inside and x_max > inside[-1][0] + 1e-9:
                last_m, last_p = inside[-1]
                reference = measured.measured_pressure(measured_series, row.get('molecule_id'), x_max)
                if reference:
                    axis.plot([last_m, x_max], [last_p, reference['pressure_bar']], color=MEASURED_COLOUR,
                              linewidth=1.0, linestyle=':', label='measured (extrapolated)', zorder=2)
        points = _points(row)
        if points:
            # A failed/missing condition is a gap: plot each run of consecutive measured conditions separately, and
            # never join across one that is absent.
            expected = _expected_positions(row)
            by_requested = {}
            for condition in row.get('conditions') or []:
                if condition.get('measured') and condition.get('molality') is not None:
                    by_requested[condition.get('molality_requested')] = (float(condition['molality']),
                                                                         condition['measured'])
            segments, current = [], []
            for value in expected:
                found = by_requested.get(value)
                if found is None:
                    if current:
                        segments.append(current)
                        current = []
                    continue
                current.append((found[0], float(found[1].get('pressure_bar'))))
            if current:
                segments.append(current)
            if not expected:
                segments = [[(x, y) for x, y, _ in points]]
            for segment in segments:
                if len(segment) >= 2:
                    axis.plot([x for x, _ in segment], [y for _, y in segment],
                              color=colour, linewidth=1.1, zorder=3)
            axis.errorbar([x for x, _, _ in points], [y for _, y, _ in points],
                          yerr=[error for _, _, error in points], fmt='o', color=colour,
                          markersize=3.2, capsize=2.0, linewidth=0.9, label='simulated', zorder=4)
        if not points:
            axis.text(0.04, 0.93, 'no simulated condition yet', transform=axis.transAxes,
                      fontsize=7, color=MUTED)
        axis.set_title(textwrap.fill(str(row.get('label') or 'series'), 38), fontsize=8.5, color=INK, loc='left')
        axis.set_xlim(0.0, x_max)
        axis.set_ylim(0.0, y_max)
        axis.grid(True, axis='y', color=GRID, linewidth=0.7)
        axis.set_axisbelow(True)
        for spine in ('top', 'right'):
            axis.spines[spine].set_visible(False)
        axis.tick_params(labelsize=7)
        handles, labels = axis.get_legend_handles_labels()
        if handles:
            axis.legend(loc='upper left', fontsize=6.5, frameon=False)

    for axis in flat[count:]:
        axis.set_visible(False)
    for axis in flat[(grid_rows - 1) * columns: count]:
        axis.set_xlabel('Molality, achieved (mol/kg)', fontsize=8, color=INK)

    temperatures = sorted({float(row['temperature_k']) for row in rows if row.get('temperature_k') is not None})
    temperature_note = ('All selected series are at 308.15 K, the measured dataset\'s temperature.'
                        if temperatures and all(abs(value - MEASURED_TEMPERATURE_K) <= 0.05 for value in temperatures)
                        else ('Series temperatures: ' + ', '.join(f'{value:g}' for value in temperatures)
                              + f' K; the measured dataset is at {MEASURED_TEMPERATURE_K:g} K.'
                              if temperatures else 'Series temperature is not recorded.'))
    caption = ('x is the molality achieved when recorded, else requested. Error bars are each condition\'s block '
               'standard error. The measured curve is solid inside the measured rows and dotted where extrapolated '
               'above the highest measured row. Measured data: ' + measured.MEASURED_DATASET.as_posix()
               + '. ' + temperature_note)
    figure.suptitle('Osmotic pressure: simulated series against measured values', fontsize=10, color=INK)
    figure.supylabel('Osmotic pressure (bar)', fontsize=8, color=INK)
    figure.text(0.008, 0.006, textwrap.fill(caption, max(50, int(width * 14))), fontsize=6.2, color=MUTED,
                ha='left', va='bottom')
    return _save(figure)
