"""The MDPs for one water-to-octanol transfer window.

The CG templates' physics (`resources/templates/small_mols_fast_forward/4_CG_sim/inputs`) with one method added:
GROMACS' free-energy block switches the solute's *intermolecular* interactions off along the run's lambda list
(`couple-lambda0 = vdw-q`, `couple-lambda1 = none`), keeps its own bonded terms (`couple-intramol = no`), and asks
for the energy differences to the neighbouring states (`calc-lambda-neighbors = 1`) so that `gmx bar` can average
them. The solvent is not named here: the box decides which itp is included, and the physics of a water box and an
octanol box differ only in that file.

This module computes the numbers a window's MDPs take and writes them from the reviewed profiles
(`transfer-equilibration-v1`, `transfer-production-v1`). It does not write a second MDP text: the profile is the one
implementation, which is why there is no parity map here to keep in step.
"""
from __future__ import annotations

from pathlib import Path

from dashboard.execution.mdp import render, write_mdp

#: The repository's existing transfer protocol: 19 nonequally spaced windows, 0 to 1. It is the default the panel
#: fills in, not a law -- a run records the list it used and the analysis validates that list.
LAMBDA_WINDOWS = (0.0, 0.005, 0.01, 0.02, 0.04, 0.08, 0.16, 0.24, 0.32,
                  0.40, 0.50, 0.60, 0.68, 0.76, 0.84, 0.92, 0.96, 0.98, 1.0)

#: The CG split this repository uses everywhere: 5 fs equilibrating, 20 fs producing.
EQUILIBRATION_DT = 0.005
PRODUCTION_DT = 0.02
DEFAULT_TEMPERATURE_K = 300.0
DEFAULT_PRODUCTION_PS = 20000.0     # 20 ns per window
DEFAULT_EQUILIBRATION_PS = 500.0    # 0.5 ns per window
MINIMIZATION_STEPS = 20000
#: The energy and dhdl sampling cadence, in steps. `gmx bar` needs samples; a 20 ns window at 20 fs gives 10 000.
DHDL_STEPS = 100
MINIMIZATION_PROFILE = 'transfer-minimization-v1'
EQUILIBRATION_PROFILE = 'transfer-equilibration-v1'
PRODUCTION_PROFILE = 'transfer-production-v1'


def validate_lambdas(values=LAMBDA_WINDOWS):
    """A lambda list, refused unless it runs 0 to 1 and strictly increases between.

    The list is the run's own (the panel edits it), so this is the gate every window plan goes through: a window
    that could not be read as a fraction of the switch-off would produce a dhdl file `gmx bar` cannot order.
    """
    try:
        windows = tuple(float(value) for value in values)
    except (TypeError, ValueError) as exc:
        raise ValueError('the lambda list must be numbers') from exc
    if len(windows) < 2:
        raise ValueError('the lambda list needs at least two windows')
    if windows[0] != 0.0 or windows[-1] != 1.0:
        raise ValueError(f'the lambda list must start at 0 and end at 1; it starts at {windows[0]:g} and ends at '
                         f'{windows[-1]:g}')
    for earlier, later in zip(windows, windows[1:]):
        if not (0.0 <= earlier < later <= 1.0):
            raise ValueError(f'the lambda list must strictly increase between 0 and 1; {earlier:g} is not below '
                             f'{later:g}')
    return windows


def _steps(duration_ps, dt, what):
    duration_ps = float(duration_ps)
    if duration_ps <= 0:
        raise ValueError(f'{what} duration must be positive')
    steps = duration_ps / dt
    if abs(steps - round(steps)) > 1e-9:
        raise ValueError(f'{what} duration {duration_ps:g} ps is not a whole number of {dt * 1000:g} fs steps')
    return int(round(steps))


def window_values(*, moleculetype, lambdas, window, temperature=DEFAULT_TEMPERATURE_K,
                  production_ps=DEFAULT_PRODUCTION_PS, equilibration_ps=DEFAULT_EQUILIBRATION_PS):
    """The numbers one window's two dynamic MDPs take, keyed by the leg they belong to.

    `window` is one of the list's values, and its index is `init-lambda-state`: the MDP names the state, not a
    separate lambda, because the list has to be the same in every window's file for `gmx bar` to order them.
    """
    windows = validate_lambdas(lambdas)
    try:
        index = windows.index(float(window))
    except ValueError:
        raise ValueError(f'the window {window!r} is not in the lambda list') from None
    moleculetype = str(moleculetype or '').strip()
    if not moleculetype:
        raise ValueError('a transfer window needs the solute moleculetype name it decouples')
    temperature = float(temperature)
    shared = {'fep-lambdas': windows, 'init-lambda-state': index, 'couple-moltype': moleculetype,
              'ref-t': temperature, 'gen-temp': temperature}
    equilibration_steps = _steps(equilibration_ps, EQUILIBRATION_DT, 'equilibration')
    production_steps = _steps(production_ps, PRODUCTION_DT, 'production')
    return {
        'equilibration': dict(shared, nsteps=equilibration_steps,
                              nstenergy=min(equilibration_steps, 1000), nstlog=min(equilibration_steps, 1000)),
        'production': dict(shared, nsteps=production_steps,
                           nstenergy=min(production_steps, 1000), nstlog=min(production_steps, 1000)),
    }


def window_mdps(*, moleculetype, lambdas, window, temperature=DEFAULT_TEMPERATURE_K,
                production_ps=DEFAULT_PRODUCTION_PS, equilibration_ps=DEFAULT_EQUILIBRATION_PS):
    """The two dynamic MDP texts for one window, as `{'equilibration': text, 'production': text}`."""
    values = window_values(moleculetype=moleculetype, lambdas=lambdas, window=window, temperature=temperature,
                           production_ps=production_ps, equilibration_ps=equilibration_ps)
    return {'equilibration': render(EQUILIBRATION_PROFILE, values['equilibration']),
            'production': render(PRODUCTION_PROFILE, values['production'])}


def write_window(directory, *, moleculetype, lambdas, window, temperature=DEFAULT_TEMPERATURE_K,
                 production_ps=DEFAULT_PRODUCTION_PS, equilibration_ps=DEFAULT_EQUILIBRATION_PS):
    """Write one window's `eq.mdp` and `prod.mdp`; return the paths written, keyed by leg."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    values = window_values(moleculetype=moleculetype, lambdas=lambdas, window=window, temperature=temperature,
                           production_ps=production_ps, equilibration_ps=equilibration_ps)
    return {'equilibration': write_mdp(EQUILIBRATION_PROFILE, directory / 'eq.mdp', values['equilibration']),
            'production': write_mdp(PRODUCTION_PROFILE, directory / 'prod.mdp', values['production'])}


def write_minimization(path):
    """The one minimization every solvent box shares, at lambda 0 -- the fully coupled state.

    A minimization is not a sampled state: it relaxes the packed solvent and the solute's placement, so it runs
    before the windows and without the free-energy block. Each window's equilibration starts from its output.
    """
    return write_mdp(MINIMIZATION_PROFILE, path, {'nsteps': MINIMIZATION_STEPS})
