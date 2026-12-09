"""The protein's own Martini moleculetypes, from the build stage a pdc run writes.

martinize2 emits one `molecule_N.itp` per chain under the build stage's `cg/` directory; the protein's beads are the
leading atoms of every trajectory that follows. A protein-free build has no directory and no protein molecules, which
is a state (`[]`), not an error.
"""
from __future__ import annotations

from pathlib import Path

from dashboard.analysis.runs import layout, structures

BUILD_STAGE = 'system'


def molecule_order(path):
    """The natural sort key for `molecule_*.itp`: `molecule_10` after `molecule_9`.

    Chain order is the trajectory's leading-atom order, so a name sort -- which would put `molecule_10` before
    `molecule_2` and bond the wrong block -- is not it. One comparator, used by every reader that has to put the
    moleculetypes back into the order the build wrote them.
    """
    suffix = Path(path).stem.rsplit('_', 1)[-1]
    return (0, int(suffix), Path(path).name) if suffix.isdigit() else (1, 0, Path(path).name)


def protein_topology_paths(run_dir) -> list[Path]:
    """The protein's martinize `molecule_*.itp` files, in trajectory (chain) order."""
    root = Path(run_dir)
    directory = layout.stage_dir(root, BUILD_STAGE)
    if directory is None or not (directory / 'cg').is_dir():
        return []
    return sorted((directory / 'cg').glob('molecule_*.itp'), key=molecule_order)


def read_protein_topologies(run_dir) -> list[dict]:
    """The protein's moleculetypes, in trajectory (chain) order."""
    return [structures.read_moleculetype(path) for path in protein_topology_paths(run_dir)]
