"""The Compare runs figures, drawn on the server with matplotlib from the compare rows.

The page used to draw these five charts as hand-built SVG. This producer answers the same questions from the same
published numbers -- `compare.row`'s summaries, never a trajectory and never GROMACS -- and returns a PNG in memory.
Nothing is written to disk and nothing is stored in a run: a figure is a view of a selection, so it is rendered per
request and forgotten.

Every figure is one value per **ensemble**: the mean of the selected seed family's runs, with the sample standard
deviation (`ddof=1`) across them; a run without a seed is an entry of one, and its band is absent rather than zero. The
colour is the detergent's (`palettes.DETERGENT_COLOURS`, unknown -> `OTHER`, the PI's one-colour rule); two families of
one detergent share the colour and differ by line style, marker or hatch, and the legend names detergent, seed and n.

The energy record's caveat travels with the energy figure: the pair terms are a view of the force field's short-range
terms, not a decomposition of the total potential.

Importable with no Flask: the route and a pinned comparison both call `render`.
"""
from __future__ import annotations

import io
import math

import numpy as np
from detergent_pdc import palettes
from detergent_pdc.web import compare

#: The five chart kinds, one function each. The pinned comparison's `CHART_KINDS` is the same list; both have to name
#: what the page offers, and a chart added here is a chart the page can ask for.
CHART_KINDS = ('contacts', 'rdf', 'energy', 'shape', 'distributions')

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
    """A legend entry that names the detergent, the group (seed or run) and the ensemble's size."""
    detergent = group.get('detergent') or 'unknown detergent'
    label = str(group.get('label') or group.get('key') or '')
    if not label.startswith(str(detergent)):
        label = f'{detergent} · {label}'
    return f'{label} (n={group.get("n") or len(group.get("member_ids") or [])})'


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
    """A short x-axis name: the detergent on one line, the seed (or the run) on the next."""
    detergent = str(group.get('detergent') or '')
    label = str(group.get('label') or group.get('key') or '')
    if group.get('seed_run_id'):
        if detergent and label.startswith(f'{detergent} · seed '):
            label = label[len(detergent) + len(' · seed '):]
        return f'{detergent}\nseed {label}' if detergent else f'seed {label}'
    if detergent and label.startswith(f'{detergent} · '):
        label = label[len(detergent) + len(' · '):]
    return f'{detergent}\n{label}' if detergent else label


# ------------------------------------------------------------------------------------------------------------------
# Small shared pieces


def _figure(width=10.0, height=5.4, *, bottom=0.0):
    """One Agg figure and its canvas: no pyplot, because a producer's figure is saved, never shown."""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    figure = Figure(figsize=(width, height), dpi=120, layout='constrained')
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
    """The one chart frame: a light y grid behind the marks and no boxed top/right spines."""
    axis.set_title(title, fontsize=10, color=INK, loc='left')
    axis.set_ylabel(ylabel, fontsize=8.5, color=MUTED)
    if xlabel:
        axis.set_xlabel(xlabel, fontsize=8.5, color=MUTED)
    axis.grid(axis='y', color=GRID, linewidth=0.8)
    axis.set_axisbelow(True)
    axis.tick_params(axis='both', labelsize=8, colors=MUTED)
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


def _rdf_pairs(groups):
    found = {}
    for group in groups:
        for row in group['members']:
            for curve in row.get('rdf') or []:
                if not isinstance(curve, dict) or curve.get('first') is None or curve.get('second') is None:
                    continue
                found.setdefault(f'{curve["first"]}|{curve["second"]}', (str(curve['first']), str(curve['second'])))
    return found


def _rdf_pair(groups, requested):
    pairs = _rdf_pairs(groups)
    if requested:
        return pairs.get(requested)
    for key in ('protein|head', *pairs):
        if key in pairs:
            return pairs[key]
    return None


def _rdf_label(groups, pair):
    for group in groups:
        for row in group['members']:
            curve = _rdf_curve(row, *pair)
            if curve:
                return f'{curve.get("first_label") or pair[0]} → {curve.get("second_label") or pair[1]}'
    return f'{pair[0]} → {pair[1]}'


def _rdf(groups, requested):
    pair = _rdf_pair(groups, requested)
    if pair is None:
        raise ValueError(f'no selected run publishes the {requested!r} radial distribution'
                         if requested else 'no selected run publishes a radial distribution')
    series = []
    for group in groups:
        curves = []
        for row in group['members']:
            curve = _rdf_curve(row, *pair)
            if not curve:
                continue
            radii, values = _curve_arrays(curve)
            if len(radii) >= 2:
                curves.append((radii, values, _rdf_limit(row)))
        series.append((group, curves))
    every = [curve for _group, curves in series for curve in curves]
    if not every:
        raise ValueError(f'no selected run publishes {_rdf_label(groups, pair)}')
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

    figure = _figure(height=5.2)
    axis = figure.subplots()
    _axis(axis, title=f'Radial distribution · {_rdf_label(groups, pair)} · mean ± SD (clipped at {upper:g} nm)',
          ylabel='g(r)', xlabel='r (nm)')
    drawn = 0
    for group, curves in series:
        if not curves:
            continue
        sampled = [np.interp(grid, radii, values) for radii, values, _limit in curves]
        mean = np.mean(np.vstack(sampled), axis=0)
        style = group['style']
        axis.plot(grid, mean, color=style['color'], linestyle=style['linestyle'], linewidth=1.8,
                  marker=style['marker'], markevery=max(1, len(grid) // 12), markersize=3,
                  label=style['legend'])
        if len(sampled) > 1:
            sd = np.std(np.vstack(sampled), axis=0, ddof=1)
            axis.fill_between(grid, mean - sd, mean + sd, color=style['color'], alpha=0.18, linewidth=0)
        drawn += 1
    if not drawn:
        figure.clear()
        return _empty(f'No selected ensemble publishes {_rdf_label(groups, pair)}.', height=4.0)
    axis.set_xlim(left=0, right=upper)
    axis.set_ylim(bottom=0)
    axis.legend(fontsize=7.5, frameon=False, loc='upper right')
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
    points = []
    for group in groups:
        rg = _group_value(group, lambda row: _shape(row, 'rg'))
        anisotropy = _group_value(group, lambda row: _shape(row, 'relative_shape_anisotropy'))
        surface = _group_value(group, _sasa_total)
        if rg['mean'] is None and anisotropy['mean'] is None:
            continue
        points.append((group, rg, anisotropy, surface))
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

    x_low, x_high = extent([(rg['mean'], rg['sd']) for _g, rg, _a, _s in points])
    y_low, y_high = extent([(a['mean'], a['sd']) for _g, _r, a, _s in points])
    columns = min(2, len(points))
    rows = math.ceil(len(points) / columns)
    figure = _figure(height=max(2.6, 2.2 * rows), width=9.0)
    axes = figure.subplots(rows, columns, squeeze=False)
    flat = [axis for row in axes for axis in row]
    for axis, (group, rg, anisotropy, surface) in zip(flat, points):
        _axis(axis, title=group['style']['legend'], xlabel='Rg (nm)', ylabel='κ² (dimensionless)')
        axis.set_xlim(x_low, x_high)
        axis.set_ylim(y_low, y_high)
        if rg['mean'] is None or anisotropy['mean'] is None:
            axis.text(0.5, 0.5, 'Rg or anisotropy not recorded', transform=axis.transAxes, ha='center',
                      va='center', fontsize=8, color=MUTED)
            continue
        axis.errorbar(rg['mean'], anisotropy['mean'],
                      xerr=rg['sd'] if rg['sd'] else None, yerr=anisotropy['sd'] if anisotropy['sd'] else None,
                      fmt='o', color=group['style']['color'], ecolor=group['style']['color'], elinewidth=1.2,
                      capsize=3, markersize=6)
        text = (f'SASA {surface["mean"]:.1f} ± {surface["sd"]:.1f} nm²' if surface['mean'] is not None
                and surface['sd'] is not None else
                f'SASA {surface["mean"]:.1f} nm²' if surface['mean'] is not None else 'SASA not recorded')
        axis.text(0.02, 0.02, text, transform=axis.transAxes, ha='left', va='bottom', fontsize=7.5, color=MUTED)
    for axis in flat[len(points):]:
        axis.axis('off')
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


def render(chart, rows, groups, *, rdf_pair=None, measured=None):
    """One PNG of `chart` for the ensemble grouping of `rows`, as bytes.

    `rows` is the compare route's row contract, `groups` its ensemble grouping. `rdf_pair` is `first|second` (the
    protein→head pair when omitted); `measured` is `{group key: number}` and matters only to the energy scatter.
    A chart that no selected record can draw raises `ValueError` with the sentence the route returns as a 400.
    """
    if chart not in CHART_KINDS:
        raise ValueError(f'chart must be one of {", ".join(CHART_KINDS)}, not {chart!r}')
    prepared = _prepared(rows, groups)
    values = _measured(measured)
    if chart == 'rdf':
        figure = _rdf(prepared, rdf_pair)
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
