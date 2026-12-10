"""The Compare runs figures, drawn on the server with matplotlib from the compare rows.

The page used to draw these five charts as hand-built SVG. This producer answers the same questions from the same
published numbers -- `compare.row`'s summaries, never a trajectory and never GROMACS -- and returns a PNG in memory.
Nothing is written to disk and nothing is stored in a run: a figure is a view of a selection, so it is rendered per
request and forgotten.

Every figure is one value per **ensemble**: the mean of the selected seed family's runs, with the sample standard
deviation (`ddof=1`) across them; a run without a seed is an entry of one, and its band is absent rather than zero. The
colour is the detergent's (`palettes.DETERGENT_COLOURS`, unknown -> `OTHER`, the PI's one-colour rule); two families of
one detergent share the colour and differ by line style, marker or hatch. A legend entry, an x tick and a radial
panel's title name the detergent only: the run's own name is long enough to overlap the neighbour and is not what
these figures compare.

The energy record's caveat travels with the energy figure: the pair terms are a view of the force field's short-range
terms, not a decomposition of the total potential.

Two charts read the full `pdc-dynamics` records instead of the rows' summaries: **motion** draws each ensemble's
mean RMSD over time and RMSF per residue with its SD band, and **convergence** draws each seeded family's PCA
variance shares and the PC1/PC2 Pearson matrices between its replicas. The per-run references are superposed into one
frame in the producer; the records themselves stay in each run's own frame. A run with no record is named, never drawn
as zero, and a micelle-only record names itself because it publishes no motion.

Importable with no Flask: the route and a pinned comparison both call `render`.
"""
from __future__ import annotations

import io
import math
import textwrap

import numpy as np
from detergent_pdc import palettes
from detergent_pdc.analysis.runs import protein_surface
from detergent_pdc.web import compare

#: The chart kinds, one function each. The pinned comparison's `CHART_KINDS` is the same list; both have to name what
#: the page offers, and a chart added here is a chart the page can ask for.
CHART_KINDS = ('contacts', 'rdf', 'energy', 'shape', 'distributions', 'motion', 'convergence', 'mobility')

#: One style family per detergent: the colour is the detergent's, the rest distinguishes two families of one detergent.
LINE_STYLES = ('-', '--', ':', '-.')
MARKERS = ('o', 's', '^', 'v', 'D', 'P', 'X', '*')
HATCHES = ('', '//', '\\\\', 'xx', '..', '++', 'oo', '**')

#: The energy panels' order: the three measured pair totals, then the protein-detergent split.
PAIR_ORDER = (('protein', 'water', 'protein–water'),
              ('protein', 'detergent', 'protein–detergent'),
              ('protein', 'protein', 'protein–protein'))
SPLIT_TERMS = (('lj_sr_mean_kj_mol', 'LJ-SR'), ('coul_sr_mean_kj_mol', 'Coulomb (reaction field)'))
ENERGY_CAVEAT = ('Pair terms are the force field\'s short-range view, not a decomposition of the total potential.')

#: The PNG is drawn above screen density so the labels stay sharp where the panel stretches it to the column width.
DPI = 160

#: The motion figure's common time grid: every drawn series is interpolated onto this many points over the window the
#: series share.
MOTION_GRID_POINTS = 200

#: The convergence figure's caps: the most seed families drawn at once, and the most replicas one matrix holds.
CONVERGENCE_MAX_FAMILIES = 3
CONVERGENCE_MAX_REPLICAS = 8
#: The first components the record keeps and the figure draws.
CONVERGENCE_COMPONENTS = 8
#: The per-replica palette `pdc-convergence`'s own figure uses: here the units are replicas, not detergents, and the
#: panel title names the family.
REPLICA_COLOURS = ('#2455b0', '#c98a1f', '#2f8f6b', '#a34f9b', '#7a869a', '#b0573a')
CONVERGENCE_CMAP = 'RdYlGn_r'

MUTED = '#5a697d'
GRID = '#e8edf3'
INK = '#20303f'
BAR_EDGE = '#ffffff'


# ------------------------------------------------------------------------------------------------------------------
# The book and the style of one ensemble


def colour_for(detergent):
    """The detergent's own colour (the PI's rule), or the neutral fallback for a detergent the book does not name."""
    return palettes.DETERGENT_COLOURS.get(detergent, palettes.OTHER)


def legend_label(group):
    """A legend entry that names the detergent alone.

    A run's or seed's own name is long enough to overlap its neighbours and is not what a figure of several
    detergents is for; which ensemble a mark belongs to is read from the selection and the summary table.
    """
    return str(group.get('detergent') or 'unknown detergent')


def _prepared(rows, groups):
    """The groups with their member rows and their style, in selection order.

    A group whose member rows are absent from `rows` draws nothing: the figure is of the selection, and a group the
    selection does not hold would be a picture of a run the reader never picked.
    """
    by_run = {str(row.get('run')): row for row in rows or [] if isinstance(row, dict)}
    prepared = []
    for group in groups or []:
        if not isinstance(group, dict):
            continue
        members = [by_run[str(run)] for run in group.get('member_ids') or [] if str(run) in by_run]
        if members:
            prepared.append({**group, 'members': members})
    seen = {}
    for group in prepared:
        detergent = group.get('detergent')
        index = seen.get(detergent, 0)
        seen[detergent] = index + 1
        group['style'] = {'color': colour_for(detergent),
                          'linestyle': LINE_STYLES[index % len(LINE_STYLES)],
                          'marker': MARKERS[index % len(MARKERS)],
                          'hatch': HATCHES[index % len(HATCHES)],
                          'legend': legend_label(group)}
    return prepared


def _tick(group):
    """A short x-axis name: the detergent, which is short enough to read under a bar and is what differs."""
    return str(group.get('detergent') or 'unknown detergent')


# ------------------------------------------------------------------------------------------------------------------
# Small shared pieces


def _figure(width=10.0, height=5.4, *, bottom=0.0):
    """One Agg figure and its canvas: no pyplot, because a producer's figure is saved, never shown."""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    figure = Figure(figsize=(width, height), dpi=DPI, layout='constrained')
    FigureCanvasAgg(figure)
    if bottom:
        engine = figure.get_layout_engine()
        if engine is not None:
            engine.set(rect=(0.0, bottom, 1.0, 1.0 - bottom))
    return figure


def _save(figure):
    buffer = io.BytesIO()
    figure.savefig(buffer, format='png', dpi=figure.dpi)
    return buffer.getvalue()


def _empty(text, width=10.0, height=4.0):
    figure = _figure(width, height)
    axis = figure.subplots()
    axis.axis('off')
    axis.text(0.5, 0.5, text, ha='center', va='center', fontsize=11, color=MUTED, wrap=True)
    return figure


def _axis(axis, *, title, ylabel='', xlabel=''):
    """The one chart frame: a light y grid behind the marks and no boxed top/right spines.

    The axis labels and their tick labels are black: grey sat a shade too light against the white canvas.
    """
    axis.set_title(title, fontsize=10, color=INK, loc='left')
    axis.set_ylabel(ylabel, fontsize=8.5, color='black')
    if xlabel:
        axis.set_xlabel(xlabel, fontsize=8.5, color='black')
    axis.grid(axis='y', color=GRID, linewidth=0.8)
    axis.set_axisbelow(True)
    axis.tick_params(axis='both', labelsize=8, colors='black')
    axis.spines['top'].set_visible(False)
    axis.spines['right'].set_visible(False)


def _patches(groups):
    from matplotlib.patches import Patch

    return [Patch(facecolor=group['style']['color'], edgecolor=BAR_EDGE, hatch=group['style']['hatch'],
                  label=group['style']['legend']) for group in groups]


def _legend(figure, groups, *, loc='outside lower center'):
    """One legend for the whole figure: the ensemble's colour, its seed style and its size."""
    if groups:
        figure.legend(handles=_patches(groups), loc=loc, ncol=min(3, len(groups)), fontsize=7.5, frameon=False)


# ------------------------------------------------------------------------------------------------------------------
# Values: one summary per ensemble


def _number(value):
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _finite_number(value):
    """A number that can be drawn: a boolean and an infinity are not measurements."""
    return (not isinstance(value, bool) and isinstance(value, (int, float))
            and math.isfinite(float(value)))


def _summary(block):
    return block if isinstance(block, dict) else {}


def _contact(row, first, second):
    for group in (row.get('contacts') or {}).get('groups') or []:
        if isinstance(group, dict) and group.get('first') == first and group.get('second') == second:
            return group.get('mean')
    return None


def _pair(row, first, second):
    for pair in _summary(row.get('energy')).get('pairs') or []:
        if isinstance(pair, dict) and pair.get('first') == first and pair.get('second') == second:
            return pair
    return {}


def _pair_total(row, first, second):
    return _number(_pair(row, first, second).get('total_mean_kj_mol'))


def _pair_term(row, first, second, key):
    return _number(_pair(row, first, second).get(key))


def _shape(row, key):
    return _number(_summary(_summary(row.get('shape')).get(key)).get('mean'))


def _sasa_total(row):
    """The protein surface: the two recorded means added, their own SEMs deliberately not combined (this is ensemble
    SD now, not a per-frame error bar)."""
    sasa = _summary(row.get('sasa'))
    hydrophilic = _number(_summary(sasa.get('hydrophilic')).get('mean'))
    hydrophobic = _number(_summary(sasa.get('hydrophobic')).get('mean'))
    if hydrophilic is None or hydrophobic is None:
        return None
    return hydrophilic + hydrophobic


def _group_value(group, getter):
    return compare.mean_sd([getter(row) for row in group['members']])


# ------------------------------------------------------------------------------------------------------------------
# Contacts


def _contacts(groups):
    values = [_group_value(group, lambda row: _contact(row, first, second))
              for group in groups for first, second in (('protein', 'head'), ('protein', 'tail'),
                                                        ('water', 'head'), ('water', 'tail'))]
    if all(summary['mean'] is None for summary in values):
        return _empty('No selected ensemble has a published contact count to draw.')
    figure = _figure(height=6.0)
    axes = figure.subplots(2, 1)
    for axis, first, title, unit in ((axes[0], 'protein', 'Protein contacts · molecules in contact', 'Molecules'),
                                     (axes[1], 'water', 'Water contacts · bead pairs', 'Bead pairs')):
        _axis(axis, title=title, ylabel=unit)
        _bar_rows(axis, groups, (('head', 0, 1.0), ('tail', 1, 0.5)),
                   lambda row, second: _contact(row, first, second))
        axis.set_xticks(range(len(groups)), [_tick(group) for group in groups], fontsize=7.5)
    _legend(figure, groups)
    return figure


def _bar_rows(axis, groups, rows, value):
    """Grouped bars: one bar per row name inside each ensemble, with the ensemble's SD as the error bar."""
    width = 0.8 / max(1, len(rows))
    for offset, (name, position, alpha) in enumerate(rows):
        for index, group in enumerate(groups):
            summary = _group_value(group, lambda row: value(row, name))
            if summary['mean'] is None:
                continue
            centre = index + (position - (len(rows) - 1) / 2) * width
            axis.bar(centre, summary['mean'], width, color=group['style']['color'], alpha=alpha,
                     hatch=group['style']['hatch'], edgecolor=BAR_EDGE, linewidth=0.4)
            if summary['sd']:
                axis.errorbar(centre, summary['mean'], yerr=summary['sd'], fmt='none', ecolor=INK,
                              elinewidth=1, capsize=3)
    axis.set_xlim(-0.6, len(groups) - 0.4)


# ------------------------------------------------------------------------------------------------------------------
# Radial distribution


def _rdf_curve(row, first, second):
    for curve in row.get('rdf') or []:
        if isinstance(curve, dict) and str(curve.get('first')) == first and str(curve.get('second')) == second:
            return curve
    return {}


def _curve_arrays(curve):
    """The curve's points as two float arrays: a pair is kept only when both its radius and its g(r) are numbers."""
    radii = curve.get('r_nm') or []
    values = curve.get('g') or []
    points = [(float(radius), float(value)) for radius, value in zip(radii, values)
              if _number(radius) is not None and _number(value) is not None]
    points = [(radius, value) for radius, value in points if math.isfinite(radius) and math.isfinite(value)]
    if not points:
        return np.asarray([]), np.asarray([])
    return np.asarray([radius for radius, _value in points]), np.asarray([value for _radius, value in points])


def _rdf_limit(row):
    value = _number(_summary(row.get('thresholds')).get('rdf_rmax_nm'))
    return value if value is not None and value > 0 else None


def _rdf_second_label(curve, second):
    """The record's own name for the second member: `head (S2B)`, `tail (TAIL1)`, or the bare pair id."""
    return str(curve.get('second_label') or second)


def _rdf(groups):
    """One panel per ensemble, each drawing the receptor→head and receptor→tail curves together.

    A panel is the ensemble's own mean ± sample SD across its members, so the two sides of the detergent are read
    side by side at the same radius grid. The grid is the radius range every selected curve shares, clipped to the
    selection's common r_max, so the panels can be compared directly. The panels share one frame, and that frame
    reaches the tallest curve and the furthest radius of any panel: a shared y left to the autoscaler took one
    panel's extent and cut a taller detergent's tail off at the top. Curves whose records name a different second
    member -- an older `head COM` record beside a newer `head (S2B)` one -- are separate lines with their own means,
    because averaging two definitions would draw a measurement neither record made.
    """
    series = []
    every = []
    for group in groups:
        by_name = {}
        for row in group['members']:
            for first, second in (('protein', 'head'), ('protein', 'tail')):
                curve = _rdf_curve(row, first, second)
                if not curve:
                    continue
                radii, values = _curve_arrays(curve)
                if len(radii) < 2:
                    continue
                name = _rdf_second_label(curve, second)
                by_name.setdefault((first, second, name), []).append((radii, values, _rdf_limit(row)))
                every.append((radii, values, _rdf_limit(row), name))
        if by_name:
            series.append((group, list(by_name.items())))
    if not every:
        raise ValueError('no selected run publishes a protein–head or protein–tail radial distribution')
    lower = max(float(curve[0][0]) for curve in every)
    upper = min(float(curve[0][-1]) for curve in every)
    limits = [curve[2] for curve in every if curve[2] is not None]
    if limits:
        upper = min(upper, min(limits))
    if not upper > lower:
        raise ValueError('the selected radial distributions share no radius range to average')
    grid = sorted({round(float(radius), 9) for curve in every for radius in curve[0]
                   if lower <= float(radius) <= upper})
    if len(grid) < 2:
        grid = list(np.linspace(lower, upper, 200))
    grid = np.asarray(grid)

    columns = min(3, len(series))
    rows = math.ceil(len(series) / columns)
    figure = _figure(height=max(3.0, 2.6 * rows))
    axes = figure.subplots(rows, columns, squeeze=False, sharex=True, sharey=True)
    flat = [axis for row in axes for axis in row]
    # The shared frame's extent, taken as the maximum over every panel: the tallest mean ± SD band and the furthest
    # radius drawn. Collect it while drawing, then apply it once below -- a per-axis limit would let the last panel
    # decide the frame for all of them.
    top = 0.0
    right = 0.0
    for axis, (group, entries) in zip(flat, series):
        _axis(axis, title=_tick(group), ylabel='g(r)', xlabel='r (nm)')
        style = group['style']
        for (first, second, name), curves in entries:
            sampled = [np.interp(grid, radii, values) for radii, values, _limit in curves]
            mean = np.mean(np.vstack(sampled), axis=0)
            dashed = second == 'tail'
            axis.plot(grid, mean, color=style['color'], linestyle=(0, (4, 2)) if dashed else '-',
                      linewidth=1.7, label=name)
            high = mean
            if len(sampled) > 1:
                sd = np.std(np.vstack(sampled), axis=0, ddof=1)
                axis.fill_between(grid, mean - sd, mean + sd, color=style['color'], alpha=0.15, linewidth=0)
                high = mean + sd
            top = max(top, float(np.nanmax(high)))
            right = max(right, float(grid[-1]))
        axis.legend(fontsize=7, frameon=False, loc='upper right')
    for axis in flat[:len(series)]:
        axis.set_xlim(left=0, right=right)
        # A little headroom above the tallest curve, so a peak does not sit on the frame.
        axis.set_ylim(bottom=0, top=top * 1.05 if top > 0 else 1.0)
    for axis in flat[len(series):]:
        axis.axis('off')
    return figure


# ------------------------------------------------------------------------------------------------------------------
# Energy


def _energy_points(prepared, measured):
    """One point per ensemble that has both a published protein-detergent total and a typed measured value."""
    points = []
    for group in prepared:
        summary = _group_value(group, lambda row: _pair_total(row, 'protein', 'detergent'))
        if summary['mean'] is None:
            continue
        value = measured.get(group.get('key'))
        if value is None:
            continue
        points.append({'key': group.get('key'), 'label': group.get('label'),
                       'x': summary['mean'], 'y': float(value), 'style': group['style']})
    return points


def energy_points(rows, groups, measured=None):
    """The scatter's points, exposed so the typed-value rule can be tested without a figure.

    Only a group key in `measured` places a point; a key naming no selected ensemble places nothing. A boolean or a
    non-number is not a typed measurement.
    """
    return _energy_points(_prepared(rows, groups), _measured(measured))


def _fit(points):
    if len(points) < 2:
        return None
    xs = [point['x'] for point in points]
    ys = [point['y'] for point in points]
    mean_x, mean_y = sum(xs) / len(xs), sum(ys) / len(ys)
    sxx = sum((x - mean_x) ** 2 for x in xs)
    sxy = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    syy = sum((y - mean_y) ** 2 for y in ys)
    if not sxx:
        return None
    slope = sxy / sxx
    return {'slope': slope, 'intercept': mean_y - slope * mean_x,
            'r2': (sxy * sxy) / (sxx * syy) if syy else None}


def _energy(prepared, measured):
    figure = _figure(height=7.4, bottom=0.05)
    grid = figure.add_gridspec(2, 2, height_ratios=(1.0, 1.0))
    totals = figure.add_subplot(grid[0, 0])
    split = figure.add_subplot(grid[0, 1])
    scatter = figure.add_subplot(grid[1, :])

    _axis(totals, title='Measured pair totals · mean ± SD', ylabel='kJ/mol')
    _energy_bars(totals, prepared, PAIR_ORDER,
                 lambda row, first, second: _pair_total(row, first, second))
    totals.set_xticks(range(len(PAIR_ORDER)), [label for _first, _second, label in PAIR_ORDER], fontsize=7.5)

    _axis(split, title='Protein–detergent split · mean ± SD', ylabel='kJ/mol')
    _energy_bars(split, prepared, [(key, '', label) for key, label in SPLIT_TERMS],
                 lambda row, key, _second: _pair_term(row, 'protein', 'detergent', key))
    split.set_xticks(range(len(SPLIT_TERMS)), [label for _key, label in SPLIT_TERMS], fontsize=7.5)

    _axis(scatter, title='Protein–detergent total against the measured value',
          xlabel='Protein–detergent interaction energy (kJ/mol)', ylabel='Measured value')
    points = _energy_points(prepared, measured)
    if points:
        scatter.scatter([point['x'] for point in points], [point['y'] for point in points],
                        c=[point['style']['color'] for point in points], s=52, edgecolors=BAR_EDGE, linewidth=0.8,
                        zorder=3)
        for point in points:
            scatter.annotate(str(point['label'])[:40], (point['x'], point['y']), textcoords='offset points',
                             xytext=(6, 5), fontsize=7, color=MUTED)
        fit = _fit(points)
        if fit:
            xs = [point['x'] for point in points]
            pad = max((max(xs) - min(xs)) * 0.08, 1.0)
            line_x = [min(xs) - pad, max(xs) + pad]
            scatter.plot(line_x, [fit['intercept'] + fit['slope'] * x for x in line_x], color=INK,
                         linestyle='--', linewidth=1.2, zorder=2)
            text = ('R² not defined (the measured values are equal)' if fit['r2'] is None
                    else f'R² = {fit["r2"]:.4f}')
            scatter.text(0.98, 0.96, text, transform=scatter.transAxes, ha='right', va='top', fontsize=8.5,
                         color=INK)
        else:
            scatter.text(0.98, 0.96, 'two typed values give the fit', transform=scatter.transAxes, ha='right',
                         va='top', fontsize=8.5, color=MUTED)
    else:
        scatter.text(0.5, 0.5, 'No selected ensemble has a protein–detergent total and a typed measured value.',
                     transform=scatter.transAxes, ha='center', va='center', fontsize=9, color=MUTED)
    scatter.margins(x=0.12, y=0.18)
    _legend(figure, prepared, loc="outside upper center")
    figure.text(0.01, 0.008, ENERGY_CAVEAT, fontsize=7.5, color=MUTED, ha='left', va='bottom')
    return figure


def _energy_bars(axis, groups, categories, getter):
    """One bar per ensemble inside each category; the error bar is the ensemble's SD across its replicas."""
    width = 0.8 / max(1, len(groups))
    for position, (first, second, _label) in enumerate(categories):
        for index, group in enumerate(groups):
            summary = _group_value(group, lambda row: getter(row, first, second))
            if summary['mean'] is None:
                continue
            centre = position + (index - (len(groups) - 1) / 2) * width
            axis.bar(centre, summary['mean'], width, color=group['style']['color'],
                     hatch=group['style']['hatch'], edgecolor=BAR_EDGE, linewidth=0.4)
            if summary['sd']:
                axis.errorbar(centre, summary['mean'], yerr=summary['sd'], fmt='none', ecolor=INK,
                              elinewidth=1, capsize=3)
    axis.axhline(0, color=INK, linewidth=0.8)
    axis.set_xlim(-0.6, len(categories) - 0.4)


# ------------------------------------------------------------------------------------------------------------------
# Shape and surface


def _shape_chart(groups):
    metrics = (('Radius of gyration', 'nm', lambda row: _shape(row, 'rg')),
               ('Relative shape anisotropy', 'dimensionless',
                lambda row: _shape(row, 'relative_shape_anisotropy')),
               ('Protein surface area', 'nm²', _sasa_total))
    measured = [getter(row) for _title, _unit, getter in metrics for group in groups for row in group['members']]
    if all(value is None for value in measured):
        return _empty('No selected ensemble has a published shape or surface measurement to draw.')
    figure = _figure(height=3.6)
    axes = figure.subplots(1, 3)
    for axis, (title, unit, getter) in zip(axes, metrics):
        _axis(axis, title=title, ylabel=unit)
        _bar_rows(axis, groups, ((title, 0, 1.0),), lambda row, _name, getter=getter: getter(row))
        axis.set_xticks(range(len(groups)), [_tick(group) for group in groups], fontsize=7, rotation=20)
    _legend(figure, groups)
    return figure


# ------------------------------------------------------------------------------------------------------------------
# Distributions


def _distributions(groups):
    """Every ensemble's mean radius of gyration and shape anisotropy as one point, on one pair of axes.

    One plot rather than one panel each, so the ensembles sit in the same frame and their positions can be compared:
    the point is the mean, the cross-hair the sample SD across the ensemble's runs, and the colour/legend the same
    detergent book the other figures use.
    """
    points = []
    for group in groups:
        rg = _group_value(group, lambda row: _shape(row, 'rg'))
        anisotropy = _group_value(group, lambda row: _shape(row, 'relative_shape_anisotropy'))
        if rg['mean'] is None or anisotropy['mean'] is None:
            continue
        points.append((group, rg, anisotropy))
    if not points:
        return _empty('No selected ensemble records both a radius of gyration and a relative shape anisotropy.')

    def extent(values):
        values = [(mean, sd) for mean, sd in values if mean is not None]
        if not values:
            return 0.0, 1.0
        lows = [mean - (sd or 0) for mean, sd in values]
        highs = [mean + (sd or 0) for mean, sd in values]
        low, high = min(lows), max(highs)
        span = high - low
        pad = span * 0.15 if span else max(abs(low) * 0.1, 0.02)
        return low - pad, high + pad

    x_low, x_high = extent([(rg['mean'], rg['sd']) for _g, rg, _a in points])
    y_low, y_high = extent([(a['mean'], a['sd']) for _g, _r, a in points])
    figure = _figure(height=4.8)
    axis = figure.subplots()
    _axis(axis, title='Radius of gyration against relative shape anisotropy · mean ± SD',
          xlabel='Rg (nm)', ylabel='κ² (dimensionless)')
    axis.set_xlim(x_low, x_high)
    axis.set_ylim(y_low, y_high)
    for group, rg, anisotropy in points:
        style = group['style']
        axis.errorbar(rg['mean'], anisotropy['mean'],
                      xerr=rg['sd'] if rg['sd'] else None,
                      yerr=anisotropy['sd'] if anisotropy['sd'] else None,
                      fmt=style['marker'], color=style['color'], ecolor=style['color'], elinewidth=1.2,
                      capsize=3, markersize=7, label=style['legend'])
    axis.legend(fontsize=7.5, frameon=False, loc='best')
    return figure


# ------------------------------------------------------------------------------------------------------------------
# Protein motion
#
# The motion chart reads the full `pdc-dynamics` records the route passes beside the rows, never the trimmed block:
# the block carries what the readout shows, and these panels need the series and the per-bead profile. One line per
# ensemble is the mean across its members that published a record, and the band is the sample SD across those members.


def _dynamics_records(dynamics):
    """`{run id: full record}` from the route's mapping, with the run ids as strings."""
    if not isinstance(dynamics, dict):
        return {}
    return {str(key): record for key, record in dynamics.items() if isinstance(record, dict)}


def _member_label(row):
    """The name a footnote uses for one selected run."""
    return str(row.get('label') or row.get('run') or 'unknown run')


def _group_name(group):
    """The name a footnote uses for one ensemble: its detergent and seed, or the run's own label."""
    return str(group.get('label') or group.get('key') or 'unknown ensemble')


def _rmsd_points(record):
    """The run's RMSD series as two float arrays sorted by time, or None when it cannot be drawn."""
    block = record.get('rmsd_nm') if isinstance(record, dict) else None
    if not isinstance(block, dict):
        return None
    points = [(float(time), float(value)) for time, value in zip(block.get('times_ns') or (),
                                                                 block.get('values') or ())
              if _finite_number(time) and _finite_number(value)]
    if len(points) < 2:
        return None
    points.sort(key=lambda point: point[0])
    return np.asarray([point[0] for point in points]), np.asarray([point[1] for point in points])


def _rmsf_profile(record):
    """The run's per-bead RMSF profile, or None when the record publishes none."""
    block = record.get('rmsf_nm') if isinstance(record, dict) else None
    if not isinstance(block, dict):
        return None
    values = [float(value) for value in block.get('values') or () if _finite_number(value)]
    return np.asarray(values) if values else None


def _atoms(record):
    """The backbone atom count a record measured, or None when it does not state one."""
    subject = record.get('subject') if isinstance(record, dict) else None
    atoms = subject.get('atoms') if isinstance(subject, dict) else None
    return int(atoms) if _finite_number(atoms) else None


def _line(stack):
    """One ensemble's mean across its members, with the sample SD across them (`ddof=1`) when there are two or more."""
    stack = np.asarray(stack, dtype=float)
    return {'mean': stack.mean(axis=0),
            'sd': stack.std(axis=0, ddof=1) if len(stack) > 1 else None,
            'n': len(stack)}


def motion_series(rows, groups, dynamics):
    """The motion figure's drawable ensembles, their one common grid and their mean/SD lines.

    Exposed so the mean/SD arithmetic, the shared grid and the names left out can be asserted without a figure.
    `missing` names the selected runs with no full record that draws an RMSD series -- a micelle-only record names
    itself here too, because it publishes no motion. `mismatched` names the ensembles drawn in the RMSD panel whose
    backbone atom count differs from the first drawn ensemble's, so their RMSF is left off rather than put on another
    protein's residue axis.
    """
    prepared = _prepared(rows, groups)
    records = _dynamics_records(dynamics)
    ensembles, missing = [], []
    for group in prepared:
        entries = []
        for row in group['members']:
            record = records.get(str(row.get('run')))
            points = _rmsd_points(record) if record else None
            if points is None:
                missing.append(_member_label(row))
                continue
            entries.append({'points': points, 'rmsf': _rmsf_profile(record), 'atoms': _atoms(record)})
        if entries:
            ensembles.append({'group': group, 'entries': entries})
    if not ensembles:
        return {'grid': None, 'ensembles': [], 'missing': missing, 'mismatched': []}

    # One grid over the window every drawn series shares: the latest first sample to the earliest last sample. A
    # selection whose windows do not overlap falls back to the first series' own times rather than drawing a grid no
    # run covers.
    starts = [entry['points'][0][0] for ensemble in ensembles for entry in ensemble['entries']]
    ends = [entry['points'][0][-1] for ensemble in ensembles for entry in ensemble['entries']]
    lower, upper = max(starts), min(ends)
    grid = (np.linspace(lower, upper, MOTION_GRID_POINTS) if upper > lower
            else np.asarray(ensembles[0]['entries'][0]['points'][0], dtype=float))

    reference_atoms = None
    mismatched, drawn = [], []
    for ensemble in ensembles:
        sampled = np.vstack([np.interp(grid, *entry['points']) for entry in ensemble['entries']])
        profiles = [entry for entry in ensemble['entries'] if entry['rmsf'] is not None]
        profile = None
        if profiles:
            if reference_atoms is None:
                reference_atoms = next((entry['atoms'] for entry in profiles if entry['atoms'] is not None), None)
            if reference_atoms is None or all(entry['atoms'] == reference_atoms for entry in profiles):
                profile = _line(np.vstack([entry['rmsf'] for entry in profiles]))
            else:
                mismatched.append(_group_name(ensemble['group']))
        drawn.append({'group': ensemble['group'], 'rmsd': _line(sampled), 'rmsf': profile})
    return {'grid': grid, 'ensembles': drawn, 'missing': missing, 'mismatched': mismatched}


def motion_note(series):
    """The figure's own footnote: the method, then the runs and ensembles it could not draw."""
    lines = ["Fitted to each run's own most-populated shape (GROMOS, 0.20 nm) · line = ensemble mean · band = "
             "sample SD across the ensemble's runs."]
    if series['missing']:
        lines.append('Not drawn (no published protein-motion record): ' + ', '.join(series['missing']) + '.')
    if series['mismatched']:
        lines.append('Not drawn in the RMSF panel (a different protein backbone atom count): '
                     + ', '.join(series['mismatched']) + '.')
    return '\n'.join(textwrap.fill(line, width=175) for line in lines)


def _footnote(figure, text):
    if text:
        figure.text(0.01, 0.008, text, fontsize=7.5, color=MUTED, ha='left', va='bottom')


def _motion(rows, groups, dynamics):
    from matplotlib.lines import Line2D

    series = motion_series(rows, groups, dynamics)
    if not series['ensembles']:
        return _empty('No selected ensemble has a published protein-motion record to draw.')
    figure = _figure(height=4.8, bottom=0.15)
    rmsd_axis, rmsf_axis = figure.subplots(1, 2)
    _axis(rmsd_axis, title="RMSD from each run's most-populated conformation", ylabel='RMSD (nm)',
          xlabel='time (ns)')
    _axis(rmsf_axis, title='RMSF per protein residue', ylabel='RMSF (nm)', xlabel='protein residue')
    grid = series['grid']
    residues = 0
    handles = []
    for ensemble in series['ensembles']:
        style = ensemble['group']['style']
        line = ensemble['rmsd']
        rmsd_axis.plot(grid, line['mean'], color=style['color'], linestyle=style['linestyle'], linewidth=1.8)
        if line['sd'] is not None:
            rmsd_axis.fill_between(grid, line['mean'] - line['sd'], line['mean'] + line['sd'],
                                   color=style['color'], alpha=0.16, linewidth=0)
        handles.append(Line2D([], [], color=style['color'], linestyle=style['linestyle'], linewidth=1.8,
                              label=style['legend']))
        profile = ensemble['rmsf']
        if profile is None:
            continue
        x = np.arange(1, len(profile['mean']) + 1)
        residues = max(residues, len(x))
        rmsf_axis.plot(x, profile['mean'], color=style['color'], linestyle=style['linestyle'], linewidth=1.4)
        if profile['sd'] is not None:
            rmsf_axis.fill_between(x, profile['mean'] - profile['sd'], profile['mean'] + profile['sd'],
                                   color=style['color'], alpha=0.16, linewidth=0)
    rmsd_axis.legend(handles=handles, fontsize=7.5, frameon=False, loc='lower right')
    rmsd_axis.set_ylim(bottom=0)
    rmsf_axis.set_ylim(bottom=0)
    if residues:
        rmsf_axis.set_xlim(1, residues)
    _footnote(figure, motion_note(series))
    return figure


# ------------------------------------------------------------------------------------------------------------------
# Convergence
#
# Seeded families only: each replica's published PCA shares and the PC1/PC2 coefficient between every pair. The
# per-run references are different shapes, so each member's PC vectors are rotated into the first member's reference
# frame before the coefficient; the record itself stays in the run's own frame.


def _floats(values):
    """A list of finite floats, or None when nothing drawable is there."""
    if not isinstance(values, (list, tuple, np.ndarray)):
        return None
    numbers = [float(value) for value in values if _finite_number(value)]
    return numbers or None


def _pca(record):
    """The record's `pca` block as arrays, or None when it cannot carry a comparison."""
    block = record.get('pca') if isinstance(record, dict) else None
    if not isinstance(block, dict):
        return None
    fraction = _floats(block.get('fraction'))
    reference = np.asarray(block.get('reference_nm') or [], dtype=float)
    loadings = np.asarray(block.get('loadings') or [], dtype=float)
    if fraction is None or reference.ndim != 2 or reference.shape[1] != 3 or not len(reference):
        return None
    if loadings.ndim != 2 or loadings.shape[1] != 3 * len(reference) or len(loadings) < 2:
        return None
    cumulative = _floats(block.get('cumulative')) or [float(value) for value in np.cumsum(fraction)]
    return {'fraction': fraction[:CONVERGENCE_COMPONENTS],
            'cumulative': cumulative[:CONVERGENCE_COMPONENTS],
            'loadings': loadings, 'reference_nm': reference}


def _subject(record):
    subject = record.get('subject') if isinstance(record, dict) else None
    if not isinstance(subject, dict):
        return {'atoms': None, 'names_sha256': None}
    return {'atoms': subject.get('atoms'), 'names_sha256': subject.get('names_sha256')}


def _replica_index(row):
    value = row.get('replica_index')
    return int(value) if _finite_number(value) else None


def _pearson(left, right):
    """The absolute Pearson coefficient of two vectors: the cosine after each is centred on its own mean."""
    left = np.asarray(left, dtype=float)
    right = np.asarray(right, dtype=float)
    left = left - left.mean()
    right = right - right.mean()
    scale = math.sqrt(float(left @ left) * float(right @ right))
    if not scale:
        return 0.0
    return min(1.0, abs(float(left @ right) / scale))


def _pearson_matrix(replicas, component):
    """The pairwise coefficient matrix for one PC, symmetric and with its diagonal at 1."""
    count = len(replicas)
    matrix = np.eye(count)
    for first in range(count):
        for second in range(first + 1, count):
            value = _pearson(replicas[first]['loadings'][component], replicas[second]['loadings'][component])
            matrix[first, second] = matrix[second, first] = value
    return matrix


def convergence_families(rows, groups, dynamics):
    """The drawable seeded families, their rotated PC vectors and Pearson matrices, and the names left out.

    Only a seeded family with two or more selected members and at least two members carrying a full record with a
    `pca` block is drawable. Members are ordered by replica index then run id; the first member's reference is the
    common frame and every loading is rotated into it before the coefficient. Exposed so the superposition, the
    ordering and the caps can be asserted without a figure.
    """
    prepared = _prepared(rows, groups)
    records = _dynamics_records(dynamics)
    families, missing, mismatched = [], [], []
    skipped_families, skipped_replicas = [], []
    for group in prepared:
        if not group.get('seed_run_id') or len(group['members']) < 2:
            continue
        members = []
        for row in group['members']:
            record = records.get(str(row.get('run')))
            pca = _pca(record) if record else None
            if pca is None:
                missing.append(_member_label(row))
                continue
            members.append({'row': row, 'record': record, 'pca': pca})
        if len(members) < 2:
            continue
        members.sort(key=lambda member: (_replica_index(member['row']) is None,
                                        _replica_index(member['row']) or 0,
                                        str(member['row'].get('run'))))
        first_subject = _subject(members[0]['record'])
        kept = []
        for member in members:
            subject = _subject(member['record'])
            if subject['atoms'] != first_subject['atoms'] or subject['names_sha256'] != first_subject['names_sha256']:
                mismatched.append(_member_label(member['row']))
                continue
            kept.append(member)
        if len(kept) < 2:
            continue
        if len(families) >= CONVERGENCE_MAX_FAMILIES:
            skipped_families.append(_group_name(group))
            continue
        if len(kept) > CONVERGENCE_MAX_REPLICAS:
            skipped_replicas.extend(_member_label(member['row']) for member in kept[CONVERGENCE_MAX_REPLICAS:])
            kept = kept[:CONVERGENCE_MAX_REPLICAS]
        common = np.asarray(kept[0]['pca']['reference_nm'], dtype=float)
        common_centred = common - common.mean(axis=0)
        replicas = []
        for index, member in enumerate(kept):
            pca = member['pca']
            reference = pca['reference_nm']
            rotation = protein_surface.kabsch(reference - reference.mean(axis=0), common_centred)
            rotated = pca['loadings'].reshape(len(pca['loadings']), len(reference), 3) @ rotation
            replicas.append({'run': str(member['row'].get('run')),
                             'label': _member_label(member['row']),
                             'colour': REPLICA_COLOURS[index % len(REPLICA_COLOURS)],
                             'fraction': pca['fraction'], 'cumulative': pca['cumulative'],
                             'loadings': rotated.reshape(len(rotated), -1)})
        families.append({'group': group, 'label': _group_name(group),
                         'detergent': group.get('detergent'), 'replicas': replicas,
                         'labels': [f'Run {index + 1}' for index in range(len(replicas))],
                         'matrices': [_pearson_matrix(replicas, component) for component in (0, 1)]})
    return {'families': families, 'missing': missing, 'mismatched': mismatched,
            'skipped_families': skipped_families, 'skipped_replicas': skipped_replicas}


def convergence_note(convergence):
    """The figure's own footnote: the superposition, then the caps and the runs it could not draw."""
    lines = ["PC vectors are rotated into the first run's reference frame; the coefficient is the absolute Pearson "
             'correlation of the mean-centred vectors and the record keeps each run in its own frame.']
    families = len(convergence['skipped_families'])
    if families:
        lines.append(f'{families} seed famil{"y" if families == 1 else "ies"} skipped by the '
                     f'{CONVERGENCE_MAX_FAMILIES}-family cap: '
                     + ', '.join(convergence['skipped_families']) + '.')
    replicas = len(convergence['skipped_replicas'])
    if replicas:
        lines.append(f'{replicas} replica{"s" if replicas != 1 else ""} skipped by the '
                     f'{CONVERGENCE_MAX_REPLICAS}-replica cap: '
                     + ', '.join(convergence['skipped_replicas']) + '.')
    if convergence['mismatched']:
        lines.append('Not drawn (a different protein backbone or atom count): '
                     + ', '.join(convergence['mismatched']) + '.')
    if convergence['missing']:
        lines.append('Not drawn (no published protein-dynamics record): '
                     + ', '.join(convergence['missing']) + '.')
    return '\n'.join(textwrap.fill(line, width=175) for line in lines)


def _matrix_panel(axis, matrix, labels, title):
    """One Pearson matrix: the coefficient as colour and number, the replicas named on both axes.

    The image fills its panel (`aspect='auto'`) past five replicas rather than staying square: at the eight-replica
    cap a square matrix inside a half-width panel leaves the cells too small to read their numbers.
    """
    from matplotlib import colormaps

    axis.imshow(matrix, cmap=colormaps[CONVERGENCE_CMAP], vmin=0.0, vmax=1.0, origin='upper',
                **({'aspect': 'auto'} if len(labels) > 5 else {}))
    for row in range(matrix.shape[0]):
        for column in range(matrix.shape[1]):
            value = float(matrix[row, column])
            axis.text(column, row, f'{value:.2f}', ha='center', va='center', fontsize=7.2,
                      color='white' if value > 0.88 else INK)
    axis.set_xticks(range(len(labels)), labels, fontsize=7.5)
    axis.set_yticks(range(len(labels)), labels, fontsize=7.5)
    axis.set_title(title, fontsize=8.5, color=INK, loc='left')
    axis.tick_params(length=0, labelsize=7.5)
    for spine in axis.spines.values():
        spine.set_visible(False)


def _convergence(rows, groups, dynamics):
    convergence = convergence_families(rows, groups, dynamics)
    families = convergence['families']
    if not families:
        raise ValueError('no selected seed family has two or more published protein-dynamics records')
    count = len(families)
    # Three variance panels share what the mock gave two, so that row needs a wider canvas for the long x label.
    figure = _figure(width=11.5 if count > 2 else 10.0, height=2.4 + 2.3 * count, bottom=0.075)

    # Six columns, so a two- or three-family row of variance panels and the two matrix columns each divide evenly.
    # The last row is the footer: the replica legend and a footnote that names what the caps left out.
    grid = figure.add_gridspec(count + 2, 6, height_ratios=(1.15,) + (1.2,) * count + (0.4,))
    for index, family in enumerate(families):
        width = 6 // count
        axis = figure.add_subplot(grid[0, index * width:(index + 1) * width])
        _axis(axis, title=f"{family['detergent'] or family['label']} seed · variance explained",
              ylabel='fraction of variance',
              xlabel='principal component (filled: one PC · hollow: cumulative)')
        if count > 2:
            # Three panels share the width the mock gave two, so the long x label needs a size smaller to fit.
            axis.xaxis.label.set_fontsize(6.5)
        pcs = np.arange(1, CONVERGENCE_COMPONENTS + 1)
        for replica in family['replicas']:
            fraction = np.asarray(replica['fraction'], dtype=float)
            cumulative = np.asarray(replica['cumulative'], dtype=float)
            axis.plot(pcs[:len(fraction)], fraction, color=replica['colour'], linewidth=1.1, marker='o',
                      markersize=3.6)
            axis.plot(pcs[:len(cumulative)], cumulative, color=replica['colour'], linewidth=1.0, marker='o',
                      markersize=3.6, markerfacecolor='white', markeredgewidth=1.0, alpha=0.85)
        axis.set_xlim(0.6, CONVERGENCE_COMPONENTS + 0.4)
        axis.set_ylim(0, 1)
        axis.set_xticks(pcs)

    for row, family in enumerate(families):
        for column, component in enumerate((0, 1)):
            axis = figure.add_subplot(grid[row + 1, column * 3:(column + 1) * 3])
            # The panel title names the family; a job label long enough to overrun the panel is shortened here,
            # because the page's caption and readout table still state it in full.
            label = family['label'] if len(family['label']) <= 48 else family['label'][:45] + '…'
            _matrix_panel(axis, family['matrices'][component], family['labels'],
                          f"Pearson's coefficient (PC{component + 1})\n{label}")

    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch

    replicas = max(len(family['replicas']) for family in families)
    handles = [Patch(facecolor=REPLICA_COLOURS[index % len(REPLICA_COLOURS)], edgecolor='none',
                     label=f'Run {index + 1}') for index in range(replicas)]
    handles += [Line2D([], [], color=INK, marker='o', linestyle='-', markersize=4, label='one PC'),
                Line2D([], [], color=INK, marker='o', markerfacecolor='white', linestyle='-', markersize=4,
                       label='cumulative')]
    footer = figure.add_subplot(grid[-1, :])
    footer.axis('off')
    footer.legend(handles=handles, loc='upper center', ncol=min(len(handles), 10), fontsize=7.5, frameon=False)
    _footnote(figure, convergence_note(convergence))
    return figure


# ------------------------------------------------------------------------------------------------------------------
# Detergent mobility
#
# Seeded families only: two detergents drawn at random per replica, their terminal head bead carried through the
# same fit the motion record made. The records stay in each run's own frame; the figure rotates every replica onto
# its row's first, and every row onto the first row when the protein backbone matches.

#: The mobility figure's caps: the most seed families drawn at once, and the most replicas one row holds.
MOBILITY_MAX_FAMILIES = 3
MOBILITY_MAX_REPLICAS = 6
#: The two molecules' colours, the same in every panel: the colour is the draw order, and the panel titles name them.
MOBILITY_COLOURS = ('#2455b0', '#c98a1f')
#: A backbone segment longer than this is a chain break, not a bond, and is not drawn as one.
MOBILITY_JUMP_NM = 1.2
#: A 3D panel's framing: the shared half-width as a fraction of the scene's widest span, and the camera zoom.
MOBILITY_SPAN = 0.58
MOBILITY_ZOOM = 1.8
#: The sentence the page, the route and the producer use when no selected seeded family can draw this chart.
MOBILITY_REFUSAL = ('no selected seed family has two or more published protein-dynamics records that include '
                    'detergent mobility')
MOBILITY_PROTEIN = '#8e99a5'
MOBILITY_BEAD = '#c7ced6'


def _mobility_molecules(record):
    """The record's two drawn molecules as arrays, or None when it cannot carry the figure."""
    block = record.get('mobility') if isinstance(record, dict) else None
    if not isinstance(block, dict):
        return None
    molecules = block.get('molecules')
    if not isinstance(molecules, list):
        return None
    entries = []
    for molecule in molecules:
        if not isinstance(molecule, dict):
            continue
        positions = np.asarray(molecule.get('positions_nm') or [], dtype=float)
        if positions.ndim != 2 or positions.shape[1] != 3 or not len(positions):
            continue
        entries.append({'name': str(molecule.get('name') or 'molecule'),
                        'bead': str(molecule.get('bead') or ''),
                        'positions': positions,
                        'mean_distance_nm': molecule.get('mean_distance_nm'),
                        'max_distance_nm': molecule.get('max_distance_nm'),
                        'contact_share': molecule.get('contact_share')})
    return entries if len(entries) == 2 else None


def _reference(record):
    """The record's reference backbone as `N x 3`, or None when it publishes none."""
    block = record.get('pca') if isinstance(record, dict) else None
    if not isinstance(block, dict):
        return None
    reference = np.asarray(block.get('reference_nm') or [], dtype=float)
    if reference.ndim != 2 or reference.shape[1] != 3 or not len(reference):
        return None
    return reference


def _backbone(axis, points):
    """One chain's backbone as its own segments, broken where a jump is a chain gap rather than a bond."""
    block = np.asarray(points, dtype=float)
    if len(block) < 2:
        if len(block):
            axis.scatter(block[:, 0], block[:, 1], block[:, 2], s=6, color=MOBILITY_PROTEIN, depthshade=False)
        return
    steps = np.linalg.norm(np.diff(block, axis=0), axis=1)
    start = 0
    for index, step in enumerate(steps):
        if step <= MOBILITY_JUMP_NM:
            continue
        if index > start:
            segment = block[start:index + 1]
            axis.plot(segment[:, 0], segment[:, 1], segment[:, 2], color=MOBILITY_PROTEIN, linewidth=2.3, alpha=0.95)
        start = index + 1
    segment = block[start:]
    if len(segment) >= 2:
        axis.plot(segment[:, 0], segment[:, 1], segment[:, 2], color=MOBILITY_PROTEIN, linewidth=2.3, alpha=0.95)


def mobility_families(rows, groups, dynamics):
    """The drawable seeded families, their panels' rotated protein and clouds, and the names left out.

    Only a seeded family with two or more selected members and at least two members carrying a full record with a
    mobility block and a reference is drawable. Members are ordered by replica index then run id; every replica is
    rigidly rotated onto the first kept member's reference, and a later family is rotated onto the first family when
    the protein backbone names digest and atom count agree. Exposed so the ordering, the superposition and the caps
    can be asserted without a figure.
    """
    prepared = _prepared(rows, groups)
    records = _dynamics_records(dynamics)
    families, missing, mismatched = [], [], []
    skipped_families, skipped_replicas = [], []
    shared = None
    for group in prepared:
        if not group.get('seed_run_id') or len(group['members']) < 2:
            continue
        members = []
        for row in group['members']:
            record = records.get(str(row.get('run')))
            molecules = _mobility_molecules(record) if record else None
            reference = _reference(record) if record else None
            if molecules is None or reference is None:
                missing.append(_member_label(row))
                continue
            members.append({'row': row, 'record': record, 'molecules': molecules, 'reference': reference})
        if len(members) < 2:
            continue
        members.sort(key=lambda member: (_replica_index(member['row']) is None,
                                        _replica_index(member['row']) or 0,
                                        str(member['row'].get('run'))))
        first_subject = _subject(members[0]['record'])
        kept = []
        for member in members:
            subject = _subject(member['record'])
            if subject['atoms'] != first_subject['atoms'] or subject['names_sha256'] != first_subject['names_sha256']:
                mismatched.append(_member_label(member['row']))
                continue
            kept.append(member)
        if len(kept) < 2:
            continue
        if len(families) >= MOBILITY_MAX_FAMILIES:
            skipped_families.append(_group_name(group))
            continue
        if len(kept) > MOBILITY_MAX_REPLICAS:
            skipped_replicas.extend(_member_label(member['row']) for member in kept[MOBILITY_MAX_REPLICAS:])
            kept = kept[:MOBILITY_MAX_REPLICAS]
        common = np.asarray(kept[0]['reference'], dtype=float)
        common_centred = common - common.mean(axis=0)
        cross = None
        if shared is not None and len(common) == len(shared['reference']):
            cross = protein_surface.kabsch(common_centred, shared['centred'])
        panels = []
        for member in kept:
            reference = np.asarray(member['reference'], dtype=float)
            rotation = protein_surface.kabsch(reference - reference.mean(axis=0), common_centred)
            protein = (reference - reference.mean(axis=0)) @ rotation
            clouds = [molecule['positions'] @ rotation for molecule in member['molecules']]
            if cross is not None:
                protein = protein @ cross
                clouds = [cloud @ cross for cloud in clouds]
            # `subject.chain_backbone` states each chain's backbone count; the figure needs the index groups.
            counts = (member['record'].get('subject') or {}).get('chain_backbone')
            chains = None
            if isinstance(counts, list) and counts and sum(int(value) for value in counts) == len(protein):
                chains, start = [], 0
                for count in counts:
                    chains.append(np.arange(start, start + int(count)))
                    start += int(count)
            panels.append({'run': str(member['row'].get('run')), 'label': _member_label(member['row']),
                           'replica_index': _replica_index(member['row']), 'molecules': member['molecules'],
                           'protein': protein, 'clouds': clouds, 'chains': chains})
        if shared is None:
            shared = {'reference': common, 'centred': common_centred, 'atoms': first_subject['atoms'],
                      'names_sha256': first_subject['names_sha256']}
        families.append({'group': group, 'label': _group_name(group), 'detergent': group.get('detergent'),
                         'panels': panels})
    return {'families': families, 'missing': missing, 'mismatched': mismatched,
            'skipped_families': skipped_families, 'skipped_replicas': skipped_replicas}


def mobility_note(mobility):
    """The figure's own footnote: the superposition and the colours, then the caps and the runs left out."""
    lines = ["Every frame's protein is fitted to that replica's most-populated conformation by a rigid superposition; "
             "one point per sampled frame is a drawn detergent's terminal head bead (the head bead farthest from the "
             "tail centre). Blue = first drawn, amber = second; grey = the protein backbone. Each panel is framed to "
             "its own points."]
    families = len(mobility['skipped_families'])
    if families:
        lines.append(f'{families} seed famil{"y" if families == 1 else "ies"} skipped by the '
                     f'{MOBILITY_MAX_FAMILIES}-family cap: ' + ', '.join(mobility['skipped_families']) + '.')
    replicas = len(mobility['skipped_replicas'])
    if replicas:
        lines.append(f'{replicas} replica{"s" if replicas != 1 else ""} skipped by the '
                     f'{MOBILITY_MAX_REPLICAS}-replica cap: ' + ', '.join(mobility['skipped_replicas']) + '.')
    if mobility['mismatched']:
        lines.append('Not drawn (a different protein backbone or atom count): '
                     + ', '.join(mobility['mismatched']) + '.')
    if mobility['missing']:
        lines.append('Not drawn (no published protein-dynamics record with detergent mobility): '
                     + ', '.join(mobility['missing']) + '.')
    return '\n'.join(textwrap.fill(line, width=175) for line in lines)


def _mobility(rows, groups, dynamics):
    mobility = mobility_families(rows, groups, dynamics)
    families = mobility['families']
    if not families:
        raise ValueError(MOBILITY_REFUSAL)
    columns = max(len(family['panels']) for family in families)
    figure = _figure(width=3.05 * columns + 1.2, height=3.55 * len(families) + 1.35)
    figure.set_layout_engine(None)
    for row, family in enumerate(families):
        for column, panel in enumerate(family['panels']):
            axis = figure.add_subplot(len(families), columns, row * columns + column + 1, projection='3d')
            for colour, cloud in zip(MOBILITY_COLOURS, panel['clouds']):
                axis.scatter(cloud[:, 0], cloud[:, 1], cloud[:, 2], s=7, color=colour, alpha=0.5,
                             depthshade=False)
            protein = panel['protein']
            for chain in (panel['chains'] or [np.arange(len(protein))]):
                _backbone(axis, protein[np.asarray(chain, dtype=int)])
            axis.scatter(protein[:, 0], protein[:, 1], protein[:, 2], s=4, color=MOBILITY_BEAD, alpha=0.5,
                         depthshade=False)
            limits = np.vstack([protein, *panel['clouds']])
            centre = limits.mean(axis=0)
            span = float(np.ptp(limits, axis=0).max()) * MOBILITY_SPAN or 1.0
            axis.set_xlim(centre[0] - span, centre[0] + span)
            axis.set_ylim(centre[1] - span, centre[1] + span)
            axis.set_zlim(centre[2] - span, centre[2] + span)
            axis.set_box_aspect((1, 1, 1), zoom=MOBILITY_ZOOM)
            axis.view_init(elev=18, azim=-60)
            axis.set_axis_off()
            names = ' + '.join(molecule['name'] for molecule in panel['molecules'])
            maxima = ' / '.join(f'{float(molecule["max_distance_nm"]):.1f}'
                                if _finite_number(molecule.get('max_distance_nm')) else '—'
                                for molecule in panel['molecules'])
            title = f'r{panel["replica_index"]} · {names}' if panel['replica_index'] else names
            axis.set_title(f'{title}\nout to {maxima} nm', fontsize=8.0, pad=0.0, linespacing=1.25)
        figure.text(0.012, 0.93 - (row + 0.5) * (0.845 / len(families)), str(family['detergent'] or family['label']),
                    rotation=90, va='center', ha='left', fontsize=11, weight='bold', color=INK)
    figure.suptitle('Two detergents per replica · terminal head bead in the protein frame', fontsize=12.5, y=0.985,
                    color=INK)
    figure.subplots_adjust(left=0.055, right=0.99, top=0.925, bottom=0.075, wspace=0.02, hspace=0.1)
    _footnote(figure, mobility_note(mobility))
    return figure


# ------------------------------------------------------------------------------------------------------------------
# The entry point


def _measured(measured):
    """The typed values that are numbers, keyed by group. A boolean is not a measurement."""
    if not isinstance(measured, dict):
        return {}
    result = {}
    for key, value in measured.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        if math.isfinite(float(value)):
            result[str(key)] = float(value)
    return result


def render(chart, rows, groups, *, measured=None, dynamics=None):
    """One PNG of `chart` for the ensemble grouping of `rows`, as bytes.

    `rows` is the compare route's row contract, `groups` its ensemble grouping. `measured` is `{group key: number}`
    and matters only to the energy scatter; `dynamics` is `{run id: full pdc-dynamics record}` and matters only to the
    motion and convergence charts. A chart that no selected record can draw raises `ValueError` with the sentence the
    route returns as a 400.
    """
    if chart not in CHART_KINDS:
        raise ValueError(f'chart must be one of {", ".join(CHART_KINDS)}, not {chart!r}')
    prepared = _prepared(rows, groups)
    values = _measured(measured)
    if chart == 'rdf':
        figure = _rdf(prepared)
    elif chart == 'motion':
        figure = _motion(rows, groups, dynamics)
    elif chart == 'convergence':
        figure = _convergence(rows, groups, dynamics)
    elif chart == 'mobility':
        figure = _mobility(rows, groups, dynamics)
    elif not prepared:
        figure = _empty('No selected run is in the comparison, so there is nothing to draw.')
    elif chart == 'contacts':
        figure = _contacts(prepared)
    elif chart == 'energy':
        figure = _energy(prepared, values)
    elif chart == 'shape':
        figure = _shape_chart(prepared)
    else:
        figure = _distributions(prepared)
    return _save(figure)
