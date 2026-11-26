"""The fake `gmx energy` used by the energy-reading unit tests: discovery, then one XVG."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from dashboard.analysis.runs import trajectory_overview


def fake_gmx_energy(monkeypatch, series=None, *, menu=True, times_ps=None, legends=None, edrs=None):
    """Replace `gmx energy` with its two calls: discovery, then one XVG holding the requested terms.

    `series` maps a term name to its values, one per row, and its insertion order is the menu's order; it answers
    every EDR. `edrs` maps an EDR's full path (or bare file name) to its own `{'terms': ..., 'times_ps': ...,
    'legends': ...}`, so the production file and each equilibration file can carry a different menu, data and x
    column -- which is what several staged `.edr`s need. The XVG's columns are written in the file's own (reversed)
    order, so a reader that trusted its request order fails. No `-o` prints the numbered menu on stderr, as the real
    tool does; `menu=False` emulates a version whose output cannot be parsed. `legends` overrides an XVG legend, for
    GROMACS' spelling (`Proper-Dih.` becomes `Proper Dih.`).
    """
    edrs = edrs or {}

    def resolve(edr):
        key = str(edr) if str(edr) in edrs else Path(edr).name
        spec = edrs.get(key) or ({} if series is None else {'terms': series})
        table = spec.get('terms') or {}
        order = list(table)
        rows = len(next(iter(table.values()))) if table else 0
        times = spec.get('times_ps', times_ps)
        times = list(times) if times is not None else [1000.0 * index for index in range(rows)]
        return table, order, rows, times, spec.get('legends', legends)

    def run(command, **kwargs):
        edr = command[command.index('-f') + 1]
        table, order, rows, times, overrides = resolve(edr)
        if '-o' not in command:
            if not menu:
                return SimpleNamespace(returncode=1, stdout='', stderr='no term menu here')
            assert kwargs.get('input') == '0\n', 'discovery runs with the one input the menu needs'
            listed = ''.join(f'{index + 1}  {name}\n' for index, name in enumerate(order))
            stderr = ('Select the terms you want from the following list by\n'
                      'selecting either (comma) separated numbers or using ranges.\n\n'
                      f'{listed}---  ---\n')
            return SimpleNamespace(returncode=1, stdout='', stderr=stderr)
        selected = [line for line in kwargs.get('input', '').splitlines() if line.strip()]
        assert selected and selected[-1] == '0', 'a zero ends the selection'
        if menu:
            chosen = []
            for line in selected[:-1]:
                assert line.isdigit() and 1 <= int(line) <= len(order), line
                chosen.append(int(line))
            assert len(set(chosen)) == len(chosen), 'a term is selected once'
            names = [order[index - 1] for index in chosen]
        else:
            names = [name for name in selected[:-1] if name in order]
        columns = list(reversed(names))
        legends_for = {name: (overrides or {}).get(name, name) for name in names}
        output = Path(command[command.index('-o') + 1])
        lines = ['# a fake gmx energy XVG']
        lines += [f'@ s{index} legend "{legends_for[name]}"' for index, name in enumerate(columns)]
        for row in range(rows):
            values = ' '.join(str(table[name][row]) for name in columns)
            lines.append(f'{times[row]} {values}')
        output.write_text('\n'.join(lines) + '\n')
        return SimpleNamespace(returncode=0, stdout='', stderr='')

    monkeypatch.setattr(trajectory_overview.subprocess, 'run', run)
    monkeypatch.setattr(trajectory_overview.tools, 'tool_path', lambda *args, **kwargs: 'gmx')
