"""The colour book the compare-runs page draws with, and a future figure producer will import.

One detergent keeps one colour across every figure (the PI's rule), so the default book is keyed by detergent name
rather than by run. The presets are the hex lists matplotlib and seaborn publish, kept here as plain data instead of
a plotting dependency: the page needs colours, not a library, and the producer that draws a pinned comparison figure
reads the same book so the screen and the paper cannot disagree.

Importable with no Flask or plotting import: the page gets this through the compare route, the producer imports it
directly.
"""
from __future__ import annotations

#: The detergent's own colour, the default for every chart. A run whose detergent is not here keeps `OTHER`, which
#: is deliberately neutral: an unlisted detergent must not borrow another's colour.
DETERGENT_COLOURS = {
    'DDM': '#2455b0',
    'DM': '#c98a1f',
    'OG': '#2f7d5b',
    'NG': '#7a4fa0',
    'NM': '#b4485f',
}
OTHER = '#8a94a6'

#: The named presets, in the order the page lists them. Every list is at least ten colours long, so a comparison of
#: the route's maximum (twelve runs) wraps rather than running out.
PALETTES = {
    'tab10': ['#1f77b4', '#ff7f0e', '#2ca02c', '#d62728', '#9467bd',
              '#8c564b', '#e377c2', '#7f7f7f', '#bcbd22', '#17becf'],
    'tab20': ['#1f77b4', '#aec7e8', '#ff7f0e', '#ffbb78', '#2ca02c', '#98df8a', '#d62728', '#ff9896', '#9467bd',
              '#c5b0d5', '#8c564b', '#c49c94', '#e377c2', '#f7b6d2', '#7f7f7f', '#c7c7c7', '#bcbd22', '#dbdb8d',
              '#17becf', '#9edae5'],
    'deep': ['#4c72b0', '#dd8452', '#55a868', '#c44e52', '#8172b3',
             '#937860', '#da8bc3', '#8c8c8c', '#ccb974', '#64b5cd'],
    'muted': ['#4878d0', '#ee854a', '#6acc64', '#d65f5f', '#956cb4',
              '#8c613c', '#dc7ec0', '#797979', '#d5bb67', '#82c6e2'],
    'bright': ['#023eff', '#ff7c00', '#1ac938', '#e8000b', '#8b2be2',
               '#9f4800', '#f14cc1', '#a3a3a3', '#ffc400', '#00d7ff'],
    'colorblind': ['#0173b2', '#de8f05', '#029e73', '#d55e00', '#cc78bc',
                   '#ca9161', '#fbafe4', '#949494', '#ece133', '#56b4e9'],
    'pastel': ['#a1c9f4', '#ffb482', '#8de5a1', '#ff9f9b', '#d0bbff',
               '#debb9b', '#fab0e4', '#cfcfcf', '#fffea3', '#b9f2f0'],
    'dark': ['#001c7f', '#b1400d', '#12711c', '#8c0800', '#591e71',
             '#592f0d', '#a23582', '#3c3c3c', '#b8850a', '#006374'],
}


def book():
    """The response's `palettes` object: the detergent book first, then every named preset."""
    return {'detergent': {**DETERGENT_COLOURS, 'other': OTHER}, **PALETTES}


def colour(name):
    """The detergent's colour, or the neutral one for a name the book does not hold."""
    return DETERGENT_COLOURS.get(str(name or '').strip(), OTHER)
