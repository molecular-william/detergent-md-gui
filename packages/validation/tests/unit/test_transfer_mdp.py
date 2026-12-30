"""The transfer window MDPs: the lambda list, the window indices and the free-energy block.

The physics itself is `profiles.py`'s (`transfer-*`); these tests pin the run's numbers and the one thing a
free-energy window cannot get wrong -- that every file names the same lambda list, the state the window is, and the
moleculetype that is decoupled.
"""
import pytest
from dashboard.execution.mdp import PROFILES
from detergent_validation.execution.adapters import transfer_mdp


def parsed(text):
    settings = {}
    for raw in text.splitlines():
        line = raw.split(';', 1)[0].strip()
        if not line or '=' not in line:
            continue
        key, value = (part.strip() for part in line.split('=', 1))
        settings[key.lower().replace('_', '-')] = ' '.join(value.split())
    return settings


def test_the_profiles_are_registered():
    assert {'transfer-minimization-v1', 'transfer-equilibration-v4',
            'transfer-production-v4'} <= set(PROFILES)


def test_the_canonical_list_runs_from_zero_to_one():
    windows = transfer_mdp.validate_lambdas()
    assert windows[0] == 0.0 and windows[-1] == 1.0
    assert all(earlier < later for earlier, later in zip(windows, windows[1:]))
    assert len(windows) == 19


@pytest.mark.parametrize('values', (
    (0.1, 1.0),                    # does not start at 0
    (0.0, 0.9),                    # does not end at 1
    (0.0, 0.5, 0.5, 1.0),          # not strictly increasing
    (0.0,),                        # one window is no window
    (0.0, 'x', 1.0),               # not numbers
))
def test_a_list_that_cannot_be_a_path_is_refused(values):
    with pytest.raises(ValueError):
        transfer_mdp.validate_lambdas(values)


def test_a_window_names_its_own_state_and_the_shared_list():
    values = transfer_mdp.window_values(moleculetype='DDM', lambdas=transfer_mdp.LAMBDA_WINDOWS, window=0.5)
    assert values['production']['init-lambda-state'] == 10
    assert values['production']['fep-lambdas'] == transfer_mdp.LAMBDA_WINDOWS
    assert values['equilibration']['init-lambda-state'] == 10
    assert values['production']['couple-moltype'] == 'DDM'


def test_a_window_not_in_the_list_is_refused():
    with pytest.raises(ValueError):
        transfer_mdp.window_values(moleculetype='DDM', lambdas=transfer_mdp.LAMBDA_WINDOWS, window=0.33)


def test_the_durations_become_step_counts_at_each_legs_own_dt():
    values = transfer_mdp.window_values(moleculetype='DDM', lambdas=transfer_mdp.LAMBDA_WINDOWS, window=0.0,
                                        production_ps=1000.0, equilibration_ps=50.0)
    assert values['production']['nsteps'] == 50000        # 1000 ps / 20 fs
    assert values['equilibration']['nsteps'] == 5000      # 50 ps / 10 fs


def test_a_duration_that_is_not_a_whole_number_of_steps_is_refused():
    with pytest.raises(ValueError):
        transfer_mdp.window_values(moleculetype='DDM', lambdas=transfer_mdp.LAMBDA_WINDOWS, window=0.0,
                                   production_ps=0.0301)


def test_the_two_legs_carry_the_free_energy_block_and_the_cg_physics(tmp_path):
    written = transfer_mdp.write_window(tmp_path / 'w06', moleculetype='DDM',
                                        lambdas=transfer_mdp.LAMBDA_WINDOWS, window=0.16)
    equilibration, production = parsed(written['equilibration'].read_text()), parsed(
        written['production'].read_text())
    for values in (equilibration, production):
        assert values['free-energy'] == 'yes'
        assert values['couple-moltype'] == 'DDM'
        assert values['couple-lambda0'] == 'vdw-q'
        assert values['couple-lambda1'] == 'none'
        assert values['couple-intramol'] == 'yes'
        assert values['integrator'] == 'sd'
        assert values['tcoupl'] == 'no'
        assert values['init-lambda-state'] == '6'
        assert values['calc-lambda-neighbors'] == '1'
        assert values['dhdl-print-energy'] == 'total'
        assert values['nstdhdl'] == '100'
        assert values['nstcalcenergy'] == '100'
        assert values['coulombtype'] == 'reaction-field'
        assert values['ref-t'] == '300'
        assert values['gen-temp'] == '300'
        assert values['nstxtcout'] == '0'
        assert values['sc-alpha'] == '0.5'
        assert values['sc-power'] == '1'
        assert values['sc-r-power'] == '6'
        assert values['sc-sigma'] == '0.3'
    # The legs differ where they should: the timestep, the barostat and whether velocities are drawn.
    assert equilibration['dt'] == '0.01' and equilibration['pcoupl'] == 'berendsen'
    assert equilibration['gen-vel'] == 'yes' and equilibration['continuation'] == 'no'
    assert production['dt'] == '0.02' and production['pcoupl'] == 'parrinello-rahman'
    assert production['gen-vel'] == 'no' and production['continuation'] == 'yes'
    assert equilibration['refcoord-scaling'] == 'all' and production['refcoord-scaling'] == 'all'


def test_a_window_writes_both_legs_and_the_minimization_is_the_coupled_one(tmp_path):
    written = transfer_mdp.write_window(tmp_path / 'w00', moleculetype='DDM',
                                        lambdas=transfer_mdp.LAMBDA_WINDOWS, window=0.0)
    assert set(written) == {'equilibration', 'production'}
    assert (tmp_path / 'w00' / 'eq.mdp').is_file() and (tmp_path / 'w00' / 'prod.mdp').is_file()
    path = transfer_mdp.write_minimization(tmp_path / 'min.mdp')
    minimization = parsed(path.read_text())
    assert minimization['integrator'] == 'steep'
    assert minimization['nsteps'] == str(transfer_mdp.MINIMIZATION_STEPS)
    assert 'free-energy' not in minimization
    assert all(key not in minimization for key in ('sc-alpha', 'sc-power', 'sc-r-power'))


def test_the_soft_core_run_values_reach_both_dynamic_legs(tmp_path):
    values = transfer_mdp.window_values(moleculetype='DDM', lambdas=transfer_mdp.LAMBDA_WINDOWS, window=0.0,
                                        sc_alpha=0.75, sc_power=2, sc_r_power=48)
    for leg in ('equilibration', 'production'):
        assert (values[leg]['sc-alpha'], values[leg]['sc-power'], values[leg]['sc-r-power']) == (0.75, 2, 48)
    written = transfer_mdp.write_window(tmp_path / 'w00', moleculetype='DDM',
                                        lambdas=transfer_mdp.LAMBDA_WINDOWS, window=0.0,
                                        sc_alpha=0.75, sc_power=2, sc_r_power=48)
    for path in written.values():
        parsed_values = parsed(path.read_text())
        assert (parsed_values['sc-alpha'], parsed_values['sc-power'], parsed_values['sc-r-power']) == (
            '0.75', '2', '48')
    defaults = transfer_mdp.window_values(moleculetype='DDM', lambdas=transfer_mdp.LAMBDA_WINDOWS, window=0.0)
    for leg in ('equilibration', 'production'):
        assert (defaults[leg]['sc-alpha'], defaults[leg]['sc-power'],
                defaults[leg]['sc-r-power']) == (transfer_mdp.DEFAULT_SC_ALPHA,
                                                 transfer_mdp.DEFAULT_SC_POWER,
                                                 transfer_mdp.DEFAULT_SC_R_POWER)


@pytest.mark.parametrize('settings', (
    {'sc_alpha': 0.0},
    {'sc_alpha': -0.5},
    {'sc_power': 1.5},
    {'sc_power': 3},
    {'sc_r_power': 12},
    {'sc_r_power': 48.5},
))
def test_a_soft_core_value_gromacs_cannot_use_is_refused(settings):
    with pytest.raises(ValueError):
        transfer_mdp.window_values(moleculetype='DDM', lambdas=transfer_mdp.LAMBDA_WINDOWS, window=0.0,
                                   **settings)


def test_a_window_without_a_moleculetype_is_refused():
    with pytest.raises(ValueError):
        transfer_mdp.window_values(moleculetype='', lambdas=transfer_mdp.LAMBDA_WINDOWS, window=0.0)



def test_a_run_can_override_the_log_energy_and_neighbour_intervals(tmp_path):
    values = transfer_mdp.window_values(moleculetype='DDM', lambdas=transfer_mdp.LAMBDA_WINDOWS, window=0.0,
                                        production_ps=10.0, equilibration_ps=10.0,
                                        nstlog=900, nstenergy=600, nstlist=40, nstcomm=50,
                                        rlist=1.5, rcoulomb=1.2, rvdw=1.2)
    # eq is 1000 steps and prod is 500 at these durations; each interval is capped at its own leg's steps.
    assert values['equilibration']['nstlog'] == 900
    assert values['equilibration']['nstenergy'] == 600
    assert values['production']['nstlog'] == 500
    assert values['production']['nstenergy'] == 500
    for leg in ('equilibration', 'production'):
        assert values[leg]['nstlist'] == 40
        assert values[leg]['nstcomm'] == 50
        assert (values[leg]['rlist'], values[leg]['rcoulomb'], values[leg]['rvdw']) == (1.5, 1.2, 1.2)
    written = transfer_mdp.write_window(tmp_path / 'w00', moleculetype='DDM', lambdas=transfer_mdp.LAMBDA_WINDOWS,
                                        window=0.0, production_ps=10.0, equilibration_ps=10.0,
                                        nstlog=900, nstenergy=600, nstlist=40, nstcomm=50,
                                        rlist=1.5, rcoulomb=1.2, rvdw=1.2)
    production = parsed(written['production'].read_text())
    assert production['nstlog'] == '500' and production['nstenergy'] == '500'
    assert production['nstlist'] == '40' and production['nstcomm'] == '50'
    assert (production['rlist'], production['rcoulomb'], production['rvdw']) == ('1.5', '1.2', '1.2')
    minimization = parsed(transfer_mdp.write_minimization(tmp_path / 'min.mdp', nstlist=40,
                                                          rlist=1.5, rcoulomb=1.2, rvdw=1.2).read_text())
    assert minimization['nstlist'] == '40'
    assert (minimization['rlist'], minimization['rcoulomb'], minimization['rvdw']) == ('1.5', '1.2', '1.2')


def test_an_unnamed_interval_keeps_the_reviewed_cap(tmp_path):
    values = transfer_mdp.window_values(moleculetype='DDM', lambdas=transfer_mdp.LAMBDA_WINDOWS, window=0.0,
                                        production_ps=10.0, equilibration_ps=10.0)
    assert values['equilibration']['nstlog'] == 1000
    assert values['production']['nstlog'] == 500


def test_a_transfer_setting_reaches_the_mdrun_flags():
    from dashboard.execution.adapters import aa
    from detergent_validation.execution.adapters import transfer

    settings = transfer.normalize_settings({'mdrun_ntomp': 1, 'mdrun_nb': 'cpu', 'mdrun_update': 'cpu',
                                            'mdrun_stepout': 25})
    _, flags = aa.mdrun_command_flags(settings, 'equilibration', 'unknown', pme=False)
    assert '-nb cpu' in flags and '-update cpu' in flags
    assert '-stepout 25' in flags and '-cpt 10' in flags
