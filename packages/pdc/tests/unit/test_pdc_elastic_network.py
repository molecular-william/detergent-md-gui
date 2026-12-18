"""The protein elastic network settings: three martinize2 tunables, always on, recorded with the run.

The project's original values are the defaults: force constant 1000 kJ/mol/nm^2, upper cutoff 1.0 nm, and
Martini 3's residue separation 3. An older payload or run with no keys therefore keeps the network it had; a run
that states a value records it in the manifest and the build hands that value to the tool's command.
"""
from __future__ import annotations

import json

import pytest
from detergent_pdc.execution.adapters import pdc, pdc_protein
from detergent_pdc.execution.scripts import pdc_build

from tests.harness.pdc_fixtures import prepared_run, settings_of, system_stage, write_cg_pdb


def test_the_original_protocol_values_are_the_defaults():
    assert pdc_protein.FORCE_CONSTANT == pdc.DEFAULTS['protein_elastic_force_constant'] == 1000
    assert pdc_protein.UPPER_BOUND_NM == pdc.DEFAULTS['protein_elastic_cutoff_nm'] == 1.0
    assert pdc_protein.RESIDUE_SEPARATION == pdc.DEFAULTS['protein_elastic_residue_separation'] == 3
    assert pdc.SETTING_SPECS['protein_elastic_force_constant'][1:] == (1, 1000000)
    assert pdc.SETTING_SPECS['protein_elastic_cutoff_nm'][1:] == (0.1, 5.0)
    assert pdc.SETTING_SPECS['protein_elastic_residue_separation'][1:] == (0, 1000)
    assert pdc.settings_from({})['protein_elastic_force_constant'] == 1000
    assert pdc.settings_from({})['protein_elastic_cutoff_nm'] == 1.0
    assert pdc.settings_from({})['protein_elastic_residue_separation'] == 3


@pytest.mark.parametrize(('key', 'value'), [
    ('protein_elastic_force_constant', 0),
    ('protein_elastic_force_constant', 1000001),
    ('protein_elastic_cutoff_nm', 0.05),
    ('protein_elastic_cutoff_nm', 6.0),
    ('protein_elastic_residue_separation', 2.5),
    ('protein_elastic_residue_separation', -1),
])
def test_invalid_elastic_network_settings_are_refused(key, value):
    with pytest.raises(ValueError, match=key):
        pdc.settings_from({key: value})


def test_a_prepared_run_records_the_elastic_network_settings(tmp_path):
    run = prepared_run(tmp_path, settings={
        'seed': 20261014, 'aggregation_number': 4,
        'protein_elastic_force_constant': 650,
        'protein_elastic_cutoff_nm': 1.2,
        'protein_elastic_residue_separation': 5})

    settings = settings_of(run)
    manifest = json.loads((run / 'manifest.json').read_text())
    assert (settings['protein_elastic_force_constant'], settings['protein_elastic_cutoff_nm'],
            settings['protein_elastic_residue_separation']) == (650, 1.2, 5)
    assert (manifest['settings']['protein_elastic_force_constant'],
            manifest['settings']['protein_elastic_cutoff_nm'],
            manifest['settings']['protein_elastic_residue_separation']) == (650, 1.2, 5)


def test_the_build_hands_the_recorded_settings_to_martinize(tmp_path, monkeypatch):
    run = prepared_run(tmp_path, settings={
        'seed': 20261014, 'aggregation_number': 4,
        'protein_elastic_force_constant': 650,
        'protein_elastic_cutoff_nm': 1.2,
        'protein_elastic_residue_separation': 5})
    stage = system_stage(run)
    write_cg_pdb(stage / pdc_build.CG_DIRECTORY / 'protein_cg.pdb',
                 [(1, 'PRO', 'B01', (0.0, 0.0, 0.0))])
    captured = {}
    original = pdc_protein.martinize_command

    def recording(protein, out, **kwargs):
        captured.update(kwargs)
        return original(protein, out, **kwargs)

    monkeypatch.setattr(pdc_build.pdc_protein, 'martinize_command', recording)

    pdc_build.build(stage)

    assert captured == {'force_constant': 650, 'upper_bound_nm': 1.2, 'residue_separation': 5}
