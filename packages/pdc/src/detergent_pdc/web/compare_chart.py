"""The Compare runs chart producers and their shared style helpers.

Every figure is one value per ensemble: the mean of the selected seed family's runs, with the sample standard
deviation (`ddof=1`) across them. The colour is the detergent's, two families of one detergent differ by line style,
marker or hatch, and a legend entry names the detergent alone. `render` returns one PNG in memory.

The full-record motion, convergence and mobility calculations live in `compare_dynamics`; the chart builders import
them locally so the two modules stay acyclic. `compare_figures` re-exports this module and `compare_dynamics` as
one compatibility facade.
"""
from __future__ import annotations

import io
import math

import numpy as np
from detergent_pdc import palettes
from detergent_pdc.analysis.runs import comparison
from detergent_pdc.web import compare

#: The chart kinds, one function each: defined once by the pinned comparison, which the page and this producer share.
CHART_KINDS = comparison.CHART_KINDS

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


CONVERGENCE_CMAP = 'RdYlGn_r'


MUTED = '#5a697d'
GRID = '#e8edf3'
INK = '#20303f'
BAR_EDGE = '#ffffff'


#: The two molecules' colours, the same in every panel: the colour is the draw order, and the panel titles name them.
MOBILITY_COLOURS = ('#2455b0', '#c98a1f')
#: A backbone segment longer than this is a chain break, not a bond, and is not drawn as one.
MOBILITY_JUMP_NM = 1.2
#: A 3D panel's framing: the shared half-width as a fraction of the scene's widest span, and the camera zoom.
MOBILITY_SPAN = 0.58
MOBILITY_ZOOM = 1.8


MOBILITY_PROTEIN = '#8e99a5'
MOBILITY_BEAD = '#c7ced6'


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


def _footnote(figure, text):
    if text:
        figure.text(0.01, 0.008, text, fontsize=7.5, color=MUTED, ha='left', va='bottom')


def _motion(rows, groups, dynamics):
    from detergent_pdc.web.compare_dynamics import motion_note, motion_series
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
    from detergent_pdc.web.compare_dynamics import (
        CONVERGENCE_COMPONENTS,
        REPLICA_COLOURS,
        convergence_families,
        convergence_note,
    )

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


def _mobility(rows, groups, dynamics):
    from detergent_pdc.web.compare_dynamics import MOBILITY_REFUSAL, mobility_families, mobility_note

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
