"""The CHARMM-GUI torus radii: a per-detergent constant, measured from a pure-micelle run.

The paper fixes one radius `rm` per detergent from its own micelle simulations and uses it as the surface the head
sites sit on. Ours is the same idea, one table at `resources/micelle_radii.json`, keyed by the residue the run builds.
It is a *constant*, not a setting: a run cannot state another number, and a detergent with no entry cannot use the
torus at all -- a radius invented from a molecule's length would be a different model wearing the paper's name.

Each entry states the number, the run it was measured from and the method, so a reader can audit it:

    "DDM": {"radius_nm": 3.4329, "run_id": "DDM_micelle_192_1conf_500ns-4", "measured": "2026-12-07",
            "method": "mean head-anchor distance from the micelle COM, `conformations radius`"}

`python -m detergent_pdc.conformations radius <run> --workspace <ws>` produces the number; recording it here is the
operator's deliberate act, because the table is data every future build reads.
"""
import json
from pathlib import Path

FILE = 'resources/micelle_radii.json'


def load(project_root):
    """The table at `<project_root>/resources/micelle_radii.json`, or an empty one when the file is absent.

    A missing file is not an error: a fixture tree, a packaged copy without the data, or a project that has not
    recorded any radius yet simply cannot offer the torus, and `radius` says so by name.
    """
    path = Path(project_root) / FILE
    try:
        document = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(document, dict):
        return {}
    table = {}
    for residue, entry in document.items():
        if not isinstance(entry, dict):
            continue
        value = entry.get('radius_nm')
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
            continue
        table[str(residue)] = {'radius_nm': float(value), 'source': str(entry.get('source') or ''),
                               'run_id': entry.get('run_id'), 'measured': entry.get('measured')}
    return table


def radius(table, residue):
    """`(rm, None)` for the residue, or `(None, reason)` when the table does not state one."""
    entry = table.get(str(residue or ''))
    if entry is None:
        return None, (f'the CHARMM-GUI torus needs a measured micelle radius for {residue or "this molecule"}, '
                      f'and {FILE} states none')
    return entry['radius_nm'], None
