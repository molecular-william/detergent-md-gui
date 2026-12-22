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

from detergent_pdc.web.compare_chart import (  # noqa: F401  (re-exported: existing callers import them from compare_figures)
    BAR_EDGE,
    CHART_KINDS,
    CONVERGENCE_CMAP,
    DPI,
    ENERGY_CAVEAT,
    GRID,
    HATCHES,
    INK,
    LINE_STYLES,
    MARKERS,
    MOBILITY_BEAD,
    MOBILITY_COLOURS,
    MOBILITY_JUMP_NM,
    MOBILITY_PROTEIN,
    MOBILITY_SPAN,
    MOBILITY_ZOOM,
    MUTED,
    PAIR_ORDER,
    SPLIT_TERMS,
    _axis,
    _backbone,
    _bar_rows,
    _contact,
    _contacts,
    _convergence,
    _curve_arrays,
    _distributions,
    _empty,
    _energy,
    _energy_bars,
    _energy_points,
    _figure,
    _finite_number,
    _fit,
    _footnote,
    _group_value,
    _legend,
    _matrix_panel,
    _measured,
    _mobility,
    _motion,
    _number,
    _pair,
    _pair_term,
    _pair_total,
    _patches,
    _prepared,
    _rdf,
    _rdf_curve,
    _rdf_limit,
    _rdf_second_label,
    _sasa_total,
    _save,
    _shape,
    _shape_chart,
    _summary,
    _tick,
    colour_for,
    legend_label,
    render,
)
from detergent_pdc.web.compare_dynamics import (  # noqa: F401  (re-exported: existing callers import them from compare_figures)
    CONVERGENCE_COMPONENTS,
    CONVERGENCE_MAX_FAMILIES,
    CONVERGENCE_MAX_REPLICAS,
    MOBILITY_MAX_FAMILIES,
    MOBILITY_MAX_REPLICAS,
    MOBILITY_REFUSAL,
    MOTION_GRID_POINTS,
    REPLICA_COLOURS,
    _atoms,
    _dynamics_records,
    _floats,
    _group_name,
    _line,
    _member_label,
    _mobility_member,
    _mobility_molecules,
    _pca,
    _pca_member,
    _pearson,
    _pearson_matrix,
    _reference,
    _replica_index,
    _rmsd_points,
    _rmsf_profile,
    _selected_families,
    _subject,
    convergence_families,
    convergence_note,
    mobility_families,
    mobility_note,
    motion_note,
    motion_series,
)
