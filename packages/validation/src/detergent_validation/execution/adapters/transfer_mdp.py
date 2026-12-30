"""The MDPs for one transfer window.

The CG templates' physics (`resources/templates/small_mols_fast_forward/4_CG_sim/inputs`) with one method added:
GROMACS' free-energy block switches the solute's *intermolecular* interactions and its internal non-bonded terms off
along the run's lambda list (`couple-lambda0 = vdw-q`, `couple-lambda1 = none`, `couple-intramol = yes`), keeps its
bonded terms and 1-4 pairs, and asks for the energy differences to the neighbouring states
(`calc-lambda-neighbors = 1`) so that `gmx bar` can average them. The solvent is not named here: the box decides which itp is included, and the physics of a water box and an
octanol box differ only in that file.

This module computes the numbers a window's MDPs take and writes them from the reviewed profiles
(`transfer-equilibration-v4`, `transfer-production-v4`). The soft-core options are the run's (`sc-alpha`,
`sc-power`, `sc-r-power`); the other numbers are the run's or the profile's. It does not write a second MDP text:
the profile is the one implementation, which is why there is no parity map here to keep in step.
"""
from __future__ import annotations

import math
from pathlib import Path

from dashboard.execution.mdp import write_mdp

#: The repository's existing transfer protocol: 19 nonequally spaced windows, 0 to 1. It is the default the panel
#: fills in, not a law -- a run records the list it used and the analysis validates that list.
LAMBDA_WINDOWS = (0.0, 0.005, 0.01, 0.02, 0.04, 0.08, 0.16, 0.24, 0.32,
                  0.40, 0.50, 0.60, 0.68, 0.76, 0.84, 0.92, 0.96, 0.98, 1.0)

#: The transfer split: 10 fs equilibrating, 20 fs producing. The equilibration step is twice the CG template's 5 fs;
#: the window's own equilibrated, anchored state is then continued at 20 fs for production.
EQUILIBRATION_DT = 0.01
PRODUCTION_DT = 0.02
DEFAULT_TEMPERATURE_K = 300.0
DEFAULT_PRODUCTION_PS = 20000.0     # 20 ns per window
DEFAULT_EQUILIBRATION_PS = 500.0    # 0.5 ns per window
MINIMIZATION_STEPS = 20000
#: The energy and dhdl sampling cadence, in steps. `gmx bar` needs samples; a 20 ns window at 20 fs gives 10 000.
DHDL_STEPS = 100
DEFAULT_RLIST_NM = 1.35
DEFAULT_RCOULOMB_NM = 1.1
DEFAULT_RVDW_NM = 1.1
#: The reviewed soft-core protocol: alpha 0.5, lambda power 1 and r power 6 (GROMACS' values); sigma 0.3 nm. The
#: three run settings move alpha and the two whole-number powers; sigma stays reviewed, not a run setting.
DEFAULT_SC_ALPHA = 0.5
DEFAULT_SC_POWER = 1
DEFAULT_SC_R_POWER = 6
DEFAULT_SC_SIGMA = 0.3
MINIMIZATION_PROFILE = 'transfer-minimization-v1'
EQUILIBRATION_PROFILE = 'transfer-equilibration-v4'
PRODUCTION_PROFILE = 'transfer-production-v4'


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


def _cadence(value, steps, what):
    """A leg's log/energy interval: the run's choice, capped at the leg's own step count; 1000 when unnamed."""
    if value is None:
        return min(steps, 1000)
    interval = int(value)
    if interval < 1:
        raise ValueError(f'{what} must be a positive integer')
    return min(steps, interval)


def _count(value, what):
    if value is None:
        return None
    number = int(value)
    if number < 1:
        raise ValueError(f'{what} must be a positive integer')
    return number


def _cutoff(value, what):
    if value is None:
        return None
    number = float(value)
    if number <= 0:
        raise ValueError(f'{what} must be positive')
    return number


def _softcore(sc_alpha, sc_power, sc_r_power):
    """The soft-core options GROMACS accepts: positive alpha, power 1 or 2, r power 6 or 48 (whole numbers).

    Defended here as well as in the adapter's settings reader, because a window MDP that carries an option GROMACS
    refuses would fail long after a job was queued. The values may arrive as floats from JSON; a fractional power is
    refused rather than truncated.
    """
    try:
        alpha = float(sc_alpha)
    except (TypeError, ValueError) as exc:
        raise ValueError('sc-alpha must be a number') from exc
    if not math.isfinite(alpha) or alpha <= 0:
        raise ValueError('sc-alpha must be positive')
    powers = {}
    for name, value, allowed in (('sc-power', sc_power, (1, 2)), ('sc-r-power', sc_r_power, (6, 48))):
        if isinstance(value, bool):
            raise ValueError(f'{name} must be {allowed[0]} or {allowed[1]}')
        try:
            number = float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f'{name} must be {allowed[0]} or {allowed[1]}') from exc
        if not math.isfinite(number) or number != int(number) or int(number) not in allowed:
            raise ValueError(f'{name} must be {allowed[0]} or {allowed[1]}')
        powers[name] = int(number)
    return alpha, powers['sc-power'], powers['sc-r-power']


def _shared_counts(nstlist=None, nstcomm=None, rlist=None, rcoulomb=None, rvdw=None):
    """The shared profile counts and cut-offs the run may override; absent keys keep the profile's own."""
    values = {}
    for key, value in (('nstlist', nstlist), ('nstcomm', nstcomm)):
        checked = _count(value, key)
        if checked is not None:
            values[key] = checked
    for key, value in (('rlist', rlist), ('rcoulomb', rcoulomb), ('rvdw', rvdw)):
        checked = _cutoff(value, key)
        if checked is not None:
            values[key] = checked
    return values


def window_values(*, moleculetype, lambdas, window, temperature=DEFAULT_TEMPERATURE_K,
                  production_ps=DEFAULT_PRODUCTION_PS, equilibration_ps=DEFAULT_EQUILIBRATION_PS,
                  nstlog=None, nstenergy=None, nstlist=None, nstcomm=None,
                  rlist=None, rcoulomb=None, rvdw=None,
                  sc_alpha=DEFAULT_SC_ALPHA, sc_power=DEFAULT_SC_POWER, sc_r_power=DEFAULT_SC_R_POWER):
    """The numbers one window's two dynamic MDPs take, keyed by the leg they belong to.

    `window` is one of the list's values, and its index is `init-lambda-state`: the MDP names the state, not a
    separate lambda, because the list has to be the same in every window's file for `gmx bar` to order them.
    `nstlog` and `nstenergy` are the run's cadences, capped at the leg's step count; the other counts and
    cut-offs are the profile's own unless the run names one.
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
    sc_alpha, sc_power, sc_r_power = _softcore(sc_alpha, sc_power, sc_r_power)
    shared = {'fep-lambdas': windows, 'init-lambda-state': index, 'couple-moltype': moleculetype,
              'ref-t': temperature, 'gen-temp': temperature,
              'sc-alpha': sc_alpha, 'sc-power': sc_power, 'sc-r-power': sc_r_power}
    shared.update(_shared_counts(nstlist=nstlist, nstcomm=nstcomm, rlist=rlist, rcoulomb=rcoulomb, rvdw=rvdw))
    equilibration_steps = _steps(equilibration_ps, EQUILIBRATION_DT, 'equilibration')
    production_steps = _steps(production_ps, PRODUCTION_DT, 'production')
    return {
        'equilibration': dict(shared, nsteps=equilibration_steps,
                              nstenergy=_cadence(nstenergy, equilibration_steps, 'nstenergy'),
                              nstlog=_cadence(nstlog, equilibration_steps, 'nstlog')),
        'production': dict(shared, nsteps=production_steps,
                           nstenergy=_cadence(nstenergy, production_steps, 'nstenergy'),
                           nstlog=_cadence(nstlog, production_steps, 'nstlog')),
    }


def write_window(directory, *, moleculetype, lambdas, window, temperature=DEFAULT_TEMPERATURE_K,
                 production_ps=DEFAULT_PRODUCTION_PS, equilibration_ps=DEFAULT_EQUILIBRATION_PS,
                 nstlog=None, nstenergy=None, nstlist=None, nstcomm=None,
                 rlist=None, rcoulomb=None, rvdw=None,
                 sc_alpha=DEFAULT_SC_ALPHA, sc_power=DEFAULT_SC_POWER, sc_r_power=DEFAULT_SC_R_POWER):
    """Write one window's `eq.mdp` and `prod.mdp`; return the paths written, keyed by leg."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    values = window_values(moleculetype=moleculetype, lambdas=lambdas, window=window, temperature=temperature,
                           production_ps=production_ps, equilibration_ps=equilibration_ps,
                           nstlog=nstlog, nstenergy=nstenergy, nstlist=nstlist, nstcomm=nstcomm,
                           rlist=rlist, rcoulomb=rcoulomb, rvdw=rvdw,
                           sc_alpha=sc_alpha, sc_power=sc_power, sc_r_power=sc_r_power)
    return {'equilibration': write_mdp(EQUILIBRATION_PROFILE, directory / 'eq.mdp', values['equilibration']),
            'production': write_mdp(PRODUCTION_PROFILE, directory / 'prod.mdp', values['production'])}


def write_minimization(path, *, nstlist=None, rlist=None, rcoulomb=None, rvdw=None):
    """The one minimization every solvent box shares, at lambda 0 -- the fully coupled state.

    A minimization is not a sampled state: it relaxes the packed solvent and the solute's placement, so it runs
    before the windows and without the free-energy block. Each window's equilibration starts from its output.
    The shared neighbour-list and cut-off settings reach it too, so the system is built on one set of cut-offs.
    """
    values = {'nsteps': MINIMIZATION_STEPS,
              **_shared_counts(nstlist=nstlist, rlist=rlist, rcoulomb=rcoulomb, rvdw=rvdw)}
    return write_mdp(MINIMIZATION_PROFILE, path, values)
