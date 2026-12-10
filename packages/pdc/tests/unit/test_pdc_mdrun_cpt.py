"""`mdrun_cpt` is the pdc run's own checkpoint cadence: the project's ten minutes unless the caller names another.

`DEFAULTS` carries the ten, so a prepared run records the number its mdrun was given; a supplied value wins.
"""
import json

import pytest
from detergent_pdc.execution.adapters import pdc

from tests.harness.pdc_fixtures import prepared_run


def test_the_cadence_is_a_bounded_integer_defaulting_to_ten():
    assert pdc.SETTING_SPECS['mdrun_cpt'] == ('Checkpoint interval (minutes)', 1, 100000)
    assert pdc.DEFAULTS['mdrun_cpt'] == 10
    assert pdc.settings_from({'seed': 20261102})['mdrun_cpt'] == 10
    assert pdc.settings_from({'mdrun_cpt': '30'})['mdrun_cpt'] == 30
    with pytest.raises(ValueError, match='mdrun_cpt must be an integer'):
        pdc.normalize_settings({'mdrun_cpt': 1.5})
    with pytest.raises(ValueError, match='between 1 and 100000'):
        pdc.normalize_settings({'mdrun_cpt': 0})


def test_a_prepared_run_records_the_cadence_it_was_given(tmp_path):
    run = prepared_run(tmp_path, settings={'mdrun_cpt': 30})
    asserted = json.loads((run / 'manifest.json').read_text())['settings']
    assert asserted['mdrun_cpt'] == 30 and isinstance(asserted['mdrun_cpt'], int)
    without = prepared_run(tmp_path, directory='plain')
    assert json.loads((without / 'manifest.json').read_text())['settings']['mdrun_cpt'] == 10


def test_the_output_log_interval_defaults_to_one_hundred_steps_and_is_recorded():
    """`-stepout` is the run's own number, emitted by the one flag builder from the recorded settings."""
    assert pdc.SETTING_SPECS['mdrun_stepout'] == ('Output log interval (steps)', 1, 1000000)
    assert pdc.DEFAULTS['mdrun_stepout'] == 100
    assert pdc.settings_from({'seed': 20261102})['mdrun_stepout'] == 100
    assert pdc.settings_from({'mdrun_stepout': '250'})['mdrun_stepout'] == 250
    with pytest.raises(ValueError, match='mdrun_stepout must be an integer'):
        pdc.normalize_settings({'mdrun_stepout': 1.5})
    with pytest.raises(ValueError, match='between 1 and 1000000'):
        pdc.normalize_settings({'mdrun_stepout': 0})
