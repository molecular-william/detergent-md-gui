"""Build one solvent's box and its windows for a transfer run, and nothing that samples.

The stage calls this once per solvent, with the stage directory as its working directory, before any mdrun. It
places the solvent around the solute, writes the topology and the window directories the driver then grompps, copies
each window's prepared MDPs beside them, and copies the run's plan into the stage (`windows.json`) so the analysis
can order the dhdl files without reading a manifest.

Water is placed by Insane -- the repository's one water placer -- and octanol by `gmx insert-molecules`, because
Insane places water only. Both read the solute from the plan; neither re-derives a number the plan states.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

from dashboard import martini3
from dashboard.execution import tools
from dashboard.execution.scripts import insane_solvate

from ..adapters import transfer_box

VERSION = 'transfer-windows-v2'


def _gmx():
    """The configured GROMACS, refusing by name rather than falling back to an unrelated one."""
    resolved = tools.tool_path('gmx')
    if not resolved:
        raise SystemExit('GROMACS is unavailable: no executable resolves through workspace/config/tools.json')
    return str(resolved)


def _include(directory, name):
    return f'#include "{martini3.include(name, directory)}"'


def solute_topology(directory, plan, solvent, solvent_count):
    """The topology for one box: the published Martini set, the solute, and the one solvent row."""
    lines = [_include(directory, martini3.REQUIRED[0]), _include(directory, martini3.REQUIRED[1]),
             '#include "solute.itp"', '', '[ system ]',
             f'{plan["molecule"]["residue"]} in {solvent}', '', '[ molecules ]',
             f'{plan["molecule"]["residue"]:<10} {1:7d}',
             f'{transfer_box.WATER if solvent == "water" else transfer_box.OCTANOL:<10} {int(solvent_count):7d}']
    return '\n'.join(lines) + '\n'


def _solvate_water(directory):
    placed = insane_solvate.solvate(directory / 'solute.gro', directory / 'system.top',
                                    directory / 'system.gro', executable=tools.tool_path('insane') or 'insane',
                                    center=True)
    return int((placed['molecules'] or {}).get(transfer_box.WATER, 0))


def _pack_octanol(directory, plan):
    count = int(plan['octanol_molecules'])
    command = [_gmx(), 'insert-molecules', '-f', 'solute.gro', '-ci', 'octanol.gro', '-nmol', str(count),
               '-o', 'system.gro', '-radius', f"{plan['packing_radius_nm']}", '-scale', '1.0',
               '-try', '5000', '-seed', '1']
    subprocess.run(command, cwd=directory, check=True, text=True)
    return count


def build(directory, plan, solvent, inputs='../../inputs'):
    """Write `directory/<solvent>/` and its window directories; return what was written.

    A directory that already holds a built box is left alone: the driver re-enters the stage on a resume, and
    rebuilding a box would silently change the system a run's finished windows were sampled in. The plan is copied
    into the stage under `windows.json` before that early return, so the analysis can order the windows from the
    stage tree even on a resumed entry.
    """
    directory, inputs = Path(directory), Path(inputs)
    (directory / 'windows.json').write_text(json.dumps(plan, indent=2, sort_keys=True) + '\n')
    box = directory / solvent
    if (box / 'window-plan.json').is_file():
        return json.loads((box / 'window-plan.json').read_text())
    box.mkdir(parents=True, exist_ok=True)
    for name in ('solute.itp', 'solute.gro', 'octanol.gro'):
        source = inputs / name
        if not source.is_file():
            raise SystemExit(f'{source} is missing: the run was prepared without {name}')
        shutil.copy(source, box / name)
    count = None
    if solvent == 'water':
        (box / 'system.top').write_text(solute_topology(box, plan, 'water', 0))
        count = _solvate_water(box)
        (box / 'system.top').write_text(solute_topology(box, plan, 'water', count))
    elif solvent == 'octanol':
        count = _pack_octanol(box, plan)
        (box / 'system.top').write_text(solute_topology(box, plan, 'octanol', count))
    else:
        raise SystemExit(f'unknown solvent {solvent!r}; the plan states water and octanol')
    windows = []
    for index, window in enumerate(plan['lambdas']):
        window_dir = box / f'w{index:02d}'
        window_dir.mkdir(exist_ok=True)
        for leg in ('eq.mdp', 'prod.mdp'):
            prepared = inputs / 'windows' / solvent / f'w{index:02d}' / leg
            if not prepared.is_file():
                raise SystemExit(f'{prepared} is missing: the run was prepared without this window MDP')
            shutil.copy(prepared, window_dir / leg)
        # The window's topology is written for the window's own directory, not copied from the box: GROMACS resolves
        # `#include` from the working directory, so a copy one level down would name the Martini set one level short.
        # The solute's own include is one level up, where the box keeps it.
        (window_dir / 'system.top').write_text(
            solute_topology(window_dir, plan, solvent, count).replace('"solute.itp"', '"../solute.itp"'))
        windows.append({'index': index, 'lambda': window, 'directory': f'w{index:02d}'})
    record = {'solvent': solvent, 'molecules': count, 'box_nm': plan['box_nm'],
              'density_g_cm3': (transfer_box.achieved_density(plan['box_nm'], count)
                                if count else None),
              'windows': windows}
    (box / 'window-plan.json').write_text(json.dumps(record, indent=2, sort_keys=True) + '\n')
    return record


def main(argv=None):
    parser = argparse.ArgumentParser(description='Build one transfer solvent box.')
    parser.add_argument('--plan', default='../../inputs/plan.json')
    parser.add_argument('--directory', default='.')
    parser.add_argument('--solvent', required=True)
    parser.add_argument('--inputs', default='../../inputs')
    args = parser.parse_args(argv)
    plan = json.loads(Path(args.plan).read_text())
    record = build(Path(args.directory), plan, args.solvent, inputs=args.inputs)
    print(f'{args.solvent}: {record["molecules"]} solvent molecules, {len(record["windows"])} windows')
    return 0


if __name__ == '__main__':
    sys.exit(main())
