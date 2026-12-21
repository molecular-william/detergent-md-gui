"""Figure setup and the seven per-metric writers for `pdc-structure`.

Split out of `structure.py`; `structure` re-exports every name here so existing callers keep importing them there.
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
from detergent_pdc.analysis.runs import protein_surface

#: One PNG per plotted metric, published beside the report and named there (`figures`).
FIGURES = ('pdc-structure-rdf.png', 'pdc-structure-contacts-protein.png', 'pdc-structure-contacts-water.png',
           'pdc-structure-shape.png', 'pdc-structure-aggregation.png', 'pdc-structure-sasa.png',
           'pdc-structure-spatial.png')


#: One colour per RDF row, in report order: protein→head, protein→tail.
RDF_COLOURS = ('#2455b0', '#c98a1f')
#: The RDF figure's smoothing window, in nm. The record's bins are 0.05 nm, so 0.25 nm is five bins: enough that the
#: main shell is one distinct hump rather than a run of noise, small enough that the marked peak stays within a bin or
#: two of the raw maximum. Display only -- the record's reported peaks remain the producer's own raw strongest shell.
RDF_SMOOTH_NM = 0.25
#: One colour per contact group within a figure: the head group then the tail group.
CONTACT_COLOURS = ('#2455b0', '#c98a1f')


def _figure(figsize=(10, 6)):
    """One Agg figure and its canvas. No pyplot: a producer's figure is never shown, only saved."""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    figure = Figure(figsize=figsize, layout='constrained')
    FigureCanvasAgg(figure)
    return figure


def _note(figure, text):
    """A figure's own method footnote: the sample size and the cutoff belong on the picture, not only in the JSON.

    The band below the axes is reserved centrally rather than per figure, so the note never sits on a bottom
    x-axis label. The engine's rect is [left, bottom, width, height] in figure coordinates, so the height stops at
    the figure's top (1.0 - 0.055); a figure with no layout engine keeps the plain note.
    """
    engine = figure.get_layout_engine()
    if engine is not None:
        engine.set(rect=(0.0, 0.055, 1.0, 0.945))
    figure.text(0.01, 0.005, text, fontsize=7.5, color='#5a697d')


def _rdf_label(entry):
    first = entry.get('first_label', entry['first'])
    second = entry.get('second_label', entry['second'])
    return f'{first}→{second}' if entry.get('first') in ('protein', 'receptor') else f'{first}–{second}'


def smooth_curve(r_nm, g, window_nm=RDF_SMOOTH_NM):
    """The g(r) curve smoothed for display, on the same r grid.

    A Savitzky-Golay filter of polynomial order 2 over the odd number of bins nearest `window_nm`. A curve shorter
    than that window is returned unchanged: there is nothing to average over, and a handful of bins is not a shape.
    Display only -- the producer's recorded peaks are computed from the raw g, not from this.
    """
    r = np.asarray(r_nm, dtype=float)
    values = np.asarray(g, dtype=float)
    if values.size < 3 or r.size != values.size:
        return values
    spacing = float(np.median(np.diff(r)))
    if not math.isfinite(spacing) or spacing <= 0:
        return values
    window = max(3, int(round(window_nm / spacing)))
    if window % 2 == 0:
        window += 1
    if window > values.size:
        return values
    from scipy.signal import savgol_filter
    return savgol_filter(values, window, 2)


def smoothed_peak(r_nm, g):
    """The (r, g) of the smoothed curve's maximum, first bin on a tie; None for an empty curve."""
    r = np.asarray(r_nm, dtype=float)
    smoothed = smooth_curve(r, g)
    if r.size == 0 or smoothed.size == 0:
        return None
    index = int(np.argmax(smoothed))
    return float(r[index]), float(smoothed[index])


def rdf_peak_distance(rdf):
    """The signed distance from the first row's smoothed peak to the second's, or None without exactly two peaks."""
    peaks = [smoothed_peak(entry.get('r_nm') or [], entry.get('g') or []) for entry in rdf]
    if len(peaks) != 2 or any(peak is None for peak in peaks):
        return None
    return peaks[1][0] - peaks[0][0]


def contact_mean_gap(groups, first):
    """The absolute gap between the two means of a first selection, with the unit they state.

    None unless both rows of that selection report a mean: one row has no gap to draw. The unit comes from the rows
    and is None for a record that predates it; a caller with its own unit word (the figure's) uses that instead.
    """
    rows = [entry for entry in groups if entry.get('first') == first and entry.get('mean') is not None]
    if len(rows) != 2:
        return None
    unit = next((entry.get('unit') for entry in rows if entry.get('unit')), None)
    return abs(float(rows[1]['mean']) - float(rows[0]['mean'])), unit


def draw_rdf_figure(path, rdf, thresholds, frames, window=None):
    """The receptor's two g(r) curves, smoothed for reading: raw data light, smoothed line, peak marked and named.

    The two smoothed peaks are joined by one bar stating their distance, so the shell separation the eye is asked to
    compare is written on the picture rather than measured off the axis.
    """
    figure = _figure((10, 6))
    axis = figure.subplots()
    peaks = []
    for entry, colour in zip(rdf, RDF_COLOURS):
        axis.plot(entry['r_nm'], entry['g'], color=colour, linewidth=0.8, alpha=0.25)
        axis.plot(entry['r_nm'], smooth_curve(entry['r_nm'], entry['g']), color=colour, linewidth=1.6,
                  label=_rdf_label(entry))
        peak = smoothed_peak(entry['r_nm'], entry['g'])
        if peak is not None:
            peaks.append(peak)
            axis.plot([peak[0]], [peak[1]], 'o', color=colour, markersize=4)
            axis.annotate(f"{entry.get('second', '')} {peak[0]:.2f} nm", peak, textcoords='offset points',
                          xytext=(7, 6), fontsize=7.5, color=colour)
    axis.set(xlabel='r (nm)', ylabel='g(r)',
             title=f'Radial distribution · smoothed over {RDF_SMOOTH_NM:g} nm · peaks marked')
    if rdf:
        axis.legend(frameon=False)
    else:
        axis.text(.5, .5, 'not measured for this run', ha='center', va='center', transform=axis.transAxes)
    gap = rdf_peak_distance(rdf)
    if gap is not None:
        first, second = peaks
        low, high = axis.get_ylim()
        above = max(first[1], second[1]) + 0.10 * (high - low)
        axis.annotate('', xy=(second[0], above), xytext=(first[0], above),
                      arrowprops=dict(arrowstyle='<->', color='#20303f', lw=1.0))
        axis.text((first[0] + second[0]) / 2.0, above, f'Δr = {abs(gap):.2f} nm',
                  ha='center', va='bottom', fontsize=8, color='#20303f')
        axis.set_ylim(low, max(high, above + 0.10 * (high - low)))
    axis.grid(alpha=.18)
    where = (f' · final {window["window_ns"]:g} ns' if window else '')
    _note(figure, f'{frames} sampled frames{where} · bin {thresholds["rdf_bin_nm"]:g} nm · '
                  f'r_max {thresholds["rdf_rmax_nm"]:g} nm · gmx rdf -norm rdf · peaks on the smoothed curves')
    figure.savefig(path, dpi=150)


def draw_contact_figure(path, groups, first, title, frames, unit='bead pairs'):
    """One contact figure: the per-frame counts of the two groups whose first selection is `first`.

    Each group's mean is drawn as a dashed line in its colour, and where both groups have a series and a mean their
    distance is written as one bar between them -- the same two numbers the legend states, read as a gap.
    """
    figure = _figure((10, 6))
    axis = figure.subplots()
    drawn = []
    for entry, colour in zip([entry for entry in groups if entry['first'] == first], CONTACT_COLOURS):
        series = entry.get('series')
        if not series:
            continue
        mean, sem = entry.get('mean'), entry.get('sem')
        label = f'{entry["first"]}–{entry["second"]}'
        if mean is not None:
            label += f' · mean {mean:.1f}' + (f' ± {sem:.1f}' if sem is not None else '')
            axis.axhline(mean, color=colour, linestyle='--', linewidth=1.0)
        axis.plot(series['time_ns'], series['contacts'], color=colour, linewidth=1.0, label=label)
        drawn.append(entry)
    cutoff = next((entry['cutoff_nm'] for entry in groups if entry['first'] == first), None)
    ylabel = 'detergents in contact' if unit == 'molecules' else f'contacts ({unit})'
    if drawn:
        axis.set(xlabel='time (ns)', ylabel=ylabel, title=f'{title} · cutoff {cutoff:g} nm')
        axis.legend(frameon=False)
        gap = contact_mean_gap(groups, first)
        if gap is not None and len(drawn) == 2:
            distance, stated = gap
            low, high = axis.get_ylim()
            x0, x1 = axis.get_xlim()
            bar_x = x0 + 0.94 * (x1 - x0)
            means = [entry['mean'] for entry in drawn]
            axis.annotate('', xy=(bar_x, means[1]), xytext=(bar_x, means[0]),
                          arrowprops=dict(arrowstyle='<->', color='#20303f', lw=1.0))
            axis.text(bar_x, max(means) + 0.02 * (high - low), f'Δ = {distance:.1f} {stated or unit}',
                      ha='right', va='bottom', fontsize=8, color='#20303f')
            axis.set_ylim(low, max(high, max(means) + 0.08 * (high - low)))
    else:
        axis.text(.5, .5, 'not measured for this run', ha='center', va='center', transform=axis.transAxes)
        axis.set(title=title)
    axis.grid(alpha=.18)
    per = 'one contact per molecule' if unit == 'molecules' else 'one contact per bead pair'
    _note(figure, f'{frames} sampled frames · minimum image, {per} · not hydrogen bonds')
    figure.savefig(path, dpi=150)


def draw_shape_figure(path, shape, frames):
    """Rg, asphericity and relative shape anisotropy over the sampled frames."""
    figure = _figure((10, 6))
    axes = figure.subplots(3, 1)
    panels = (('rg', 'series', 'rg_nm', 'Radius of gyration', 'Rg (nm)'),
              ('asphericity_nm2', 'series', 'values', 'Asphericity', 'nm²'),
              ('relative_shape_anisotropy', 'series', 'values', 'Relative shape anisotropy', 'κ²'))
    for axis, (key, series_key, values_key, title, ylabel) in zip(axes, panels):
        block = shape.get(key) or {}
        series = block.get(series_key) or {}
        times, values = series.get('time_ns'), series.get(values_key)
        if times and values:
            axis.plot(times, values, color='#2455b0', linewidth=1.0)
            axis.set(title=f'{title} · mean {block.get("mean", 0.0):g}', xlabel='time (ns)', ylabel=ylabel)
        else:
            axis.text(.5, .5, 'not measured for this run', ha='center', va='center', transform=axis.transAxes)
            axis.set(title=title, ylabel=ylabel)
        axis.grid(alpha=.18)
    _note(figure, f'{frames} sampled frames · Rg from gmx gyrate (mass-weighted); the shape numbers are the '
                  "producer's own unweighted gyration tensor")
    figure.savefig(path, dpi=150)


def draw_aggregation_figure(path, aggregation, frames):
    """Largest cluster and free detergents per sampled frame."""
    figure = _figure((10, 6))
    axis = figure.subplots()
    series = (aggregation or {}).get('series') or {}
    if series.get('time_ns') and series.get('largest'):
        axis.plot(series['time_ns'], series['largest'], color='#2455b0', linewidth=1.0, label='largest cluster')
        axis.plot(series['time_ns'], series['free'], color='#c98a1f', linewidth=1.0, label='free detergents')
        axis.set(xlabel='time (ns)', ylabel='molecules',
                 title='Aggregation · ' + (f'largest mean {aggregation["largest_mean"]:g}, '
                                           f'free mean {aggregation["free_mean"]:g}'))
        axis.legend(frameon=False)
    else:
        axis.text(.5, .5, 'not measured: the run records no tail beads', ha='center', va='center',
                  transform=axis.transAxes)
        axis.set(title='Aggregation')
    axis.grid(alpha=.18)
    _note(figure, f'{frames} sampled frames · the run\'s own micelle criterion (tail beads within the run\'s '
                  'contact distance, largest connected cluster)')
    figure.savefig(path, dpi=150)


#: The SASA curves: key, legend label, colour. Hydrophilic blue, hydrophobic amber, total near-black.
SASA_COLOURS = (('hydrophilic', 'Hydrophilic', '#2f6fd0'),
                ('hydrophobic', 'Hydrophobic', '#c98a1f'),
                ('total', 'Total', '#26313d'))
#: One colour per spatial panel, in the record's molecule order.
SPATIAL_COLOURS = ('#2455b0', '#c98a1f')
#: A backbone segment longer than this is a chain break, not a bond, and is not drawn as one.
BACKBONE_JUMP_NM = 1.2
#: The 3D camera: `zoom` enlarges the scene inside its axes without changing any marker, and `span` is half the
#: axis width as a fraction of the widest span in the scene (the protein plus both point clouds).
SPATIAL_ZOOM = 2.0
SPATIAL_SPAN = 0.55


def draw_sasa_figure(path, sasa, frames):
    """Population curves of the protein's hydrophilic, hydrophobic and total SASA over the sampled frames."""
    from scipy.stats import gaussian_kde

    figure = _figure((10, 6))
    axis = figure.subplots()
    plotted = False
    for key, label, colour in SASA_COLOURS:
        block = (sasa or {}).get(key) or {}
        values = np.asarray((block.get('series') or {}).get('values_nm2') or [], dtype=float)
        if len(values) == 0:
            continue
        plotted = True
        mean = float(values.mean())
        spread = float(np.ptp(values))
        if len(values) > 1 and spread > 0.0:
            density = gaussian_kde(values)
            grid = np.linspace(values.min() - 0.2 * spread, values.max() + 0.2 * spread, 240)
            curve = density(grid)
            axis.plot(grid, curve, color=colour, linewidth=2.0, label=f'{label} · mean {mean:.1f} nm²')
            axis.fill_between(grid, 0.0, curve, color=colour, alpha=0.12)
        else:
            # One frame, or a constant series: a curve would be invented, so the value is drawn as the line it is.
            axis.axvline(mean, color=colour, linewidth=2.0, label=f'{label} · mean {mean:.1f} nm²')
        axis.axvline(mean, color=colour, linewidth=1.0, linestyle=':')
    if plotted:
        axis.set(xlabel='SASA (nm²)', ylabel='Population',
                 title='Protein SASA · hydrophilic, hydrophobic and total')
        axis.legend(frameon=False)
    else:
        axis.text(.5, .5, 'not measured: the run records no bead types for a surface', ha='center', va='center',
                  transform=axis.transAxes)
        axis.set(title='Protein SASA')
    axis.grid(alpha=.18)
    _note(figure, f'{frames} sampled frames · CG beads, Shrake–Rupley, probe {protein_surface.PROBE_NM:g} nm · '
                  'detergent beads occlude the protein · water and ions do not')
    figure.savefig(path, dpi=150)


def _plot_backbone(axis, chain_positions):
    """One chain's backbone as its own segments, broken where a jump is a chain gap rather than a bond."""
    block = np.asarray(chain_positions, dtype=float)
    if len(block) < 2:
        if len(block):
            axis.scatter(block[:, 0], block[:, 1], block[:, 2], s=6, color='#8e99a5', depthshade=False)
        return
    steps = np.linalg.norm(np.diff(block, axis=0), axis=1)
    start = 0
    for index, step in enumerate(steps):
        if step <= BACKBONE_JUMP_NM:
            continue
        if index > start:
            segment = block[start:index + 1]
            axis.plot(segment[:, 0], segment[:, 1], segment[:, 2], color='#8e99a5', linewidth=2.3, alpha=0.95)
        start = index + 1
    segment = block[start:]
    if len(segment) >= 2:
        axis.plot(segment[:, 0], segment[:, 1], segment[:, 2], color='#8e99a5', linewidth=2.3, alpha=0.95)


def draw_spatial_figure(path, spatial, protein_reference, protein_chains, frames):
    """Two representative detergents' head-group positions in the protein frame, one panel each."""
    figure = _figure((10, 6))
    molecules = list((spatial or {}).get('molecules') or [])
    if not molecules or protein_reference is None:
        axis = figure.subplots()
        axis.text(.5, .5, 'not measured: the run has no protein or no detergent head-group centre of mass',
                  ha='center', va='center', transform=axis.transAxes)
        axis.set_axis_off()
        _note(figure, f'{frames} sampled frames')
        figure.savefig(path, dpi=150)
        return
    protein = np.asarray(protein_reference, dtype=float)
    clouds = [np.asarray(molecule.get('positions_nm') or [], dtype=float) for molecule in molecules]
    limits = np.vstack([protein] + clouds)
    centre = limits.mean(axis=0)
    span = float(np.ptp(limits, axis=0).max()) * SPATIAL_SPAN or 1.0
    for index, (molecule, cloud, colour) in enumerate(zip(molecules, clouds, SPATIAL_COLOURS)):
        axis = figure.add_subplot(1, 2, index + 1, projection='3d')
        for chain in protein_chains or [np.arange(len(protein))]:
            _plot_backbone(axis, protein[np.asarray(chain, dtype=int)])
        axis.scatter(protein[:, 0], protein[:, 1], protein[:, 2], s=5, color='#c7ced6', alpha=0.35,
                     depthshade=False)
        if len(cloud):
            axis.scatter(cloud[:, 0], cloud[:, 1], cloud[:, 2], s=9, color=colour, alpha=0.5,
                         depthshade=False)
        axis.set_xlim(centre[0] - span, centre[0] + span)
        axis.set_ylim(centre[1] - span, centre[1] + span)
        axis.set_zlim(centre[2] - span, centre[2] + span)
        axis.set_box_aspect((1, 1, 1), zoom=SPATIAL_ZOOM)
        axis.view_init(elev=18, azim=-60)
        axis.set_axis_off()
        axis.set_title(f"{molecule.get('name', 'detergent')} head COM · mean "
                       f"{molecule.get('mean_distance_nm', 0.0):.2f} nm\nin contact "
                       f"{molecule.get('contact_share', 0.0):.0%} of frames", fontsize=9.5)
    figure.suptitle('Two representative detergents · head-group centre of mass in the protein frame', fontsize=12)
    _note(figure, f'{frames} sampled frames · one point per frame · protein-aligned on backbone beads to frame 0 · '
                  'grey: protein backbone and beads · selection: lowest mean distance to the protein COM')
    figure.savefig(path, dpi=150)


def write_figures(work, *, rdf, contact_groups, shape, aggregation, thresholds, frames,
                  rdf_frames=None, rdf_window=None, sasa=None, spatial=None,
                  protein_reference=None, protein_chains=None):
    """Write the seven per-metric PNGs and return their names, in the report's order."""
    work = Path(work)
    draw_rdf_figure(work / FIGURES[0], rdf, thresholds, rdf_frames if rdf_frames is not None else frames,
                    rdf_window)
    draw_contact_figure(work / FIGURES[1], contact_groups, 'protein', 'Protein–detergent contacts', frames,
                        unit='molecules')
    draw_contact_figure(work / FIGURES[2], contact_groups, 'water', 'Water-bead contacts', frames,
                        unit='bead pairs')
    draw_shape_figure(work / FIGURES[3], shape, frames)
    draw_aggregation_figure(work / FIGURES[4], aggregation, frames)
    draw_sasa_figure(work / FIGURES[5], sasa, frames)
    draw_spatial_figure(work / FIGURES[6], spatial, protein_reference, protein_chains, frames)
    return list(FIGURES)
