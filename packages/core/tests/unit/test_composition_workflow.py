"""A composition CG run: one real CG simulation, one stage that states there is nothing to score.

The composition workflow used to be three screening stubs that copied the artifact and wrote `executed: false`. It is
now the same CG build the sugar and AA-to-CG runs execute, over the composition's own topology and coordinates: the
`CG simulation` stage runs the repository's `cg_simulation.sh`, and the `CG assessment` stage records `skipped` with
its reason because a composition has no AA reference distribution to score against. Nothing here runs mdrun: the
command construction is proved with a fake `gmx` on `PATH`.
"""
import json
import os
import subprocess
import sys
import time

import pytest
from dashboard.execution import protocol, run_scripts
from dashboard.execution.adapters import cg, cg_run, composition
from dashboard.execution.environment import ROOT
from dashboard.models import compositions
from dashboard.models.compositions import parameterizations

from tests.harness.pdc_fixtures import write_gro

PAYLOAD = {'head_fragment_id': 'builtin:martini-sugars-v2:GLC', 'tail_recipe_id': 'linear-c1',
           'carbon_count': 12, 'head_endpoint': {'bead': 'C'}, 'tail_endpoint': {'bead': 'C01'},
           'linkage_profile_id': 'sugar-alkyl-ether-ddm-transfer', 'display_name': 'Glucose C12',
           'molecule_name': 'GLC-C12'}


@pytest.fixture(autouse=True)
def no_tool_probe(monkeypatch):
    """`prepare` records the resolved gmx; these tests are about the files, not the host's GROMACS."""
    monkeypatch.setattr(composition, 'tool_metadata', lambda: {})


@pytest.fixture
def saved():
    """One immutable composition in the test workspace's own store."""
    return compositions.create_composition(dict(PAYLOAD))


def _prepare(run, record, *, settings=None, profile='draft-smoke-reference', molecule_id=None):
    metadata = {'composition_id': record['id'], 'profile': profile, 'settings': settings or {},
                'parameterization': {'kind': 'composition', 'composition_id': record['id']}}
    if molecule_id is not None:
        metadata['molecule_id'] = molecule_id
    return cg_run.PROTOCOL.prepare(run, metadata)


def _mdp_value(path, key):
    for line in path.read_text().splitlines():
        raw = line.split(';', 1)[0]
        if '=' in raw and raw.split('=', 1)[0].strip() == key:
            return raw.split('=', 1)[1].strip()
    raise AssertionError(f'{path}: no {key}')


def test_the_two_stages_are_a_real_cg_simulation_and_a_skipping_assessment():
    assert [name for name, _ in composition.STAGES] == ['CG simulation', 'CG assessment']
    assert composition.SIMULATION_SCRIPT == 'dashboard/execution/scripts/cg_simulation.sh'
    assert [stage.script for stage in composition.STAGE_DEFS] == [
        composition.SIMULATION_SCRIPT, composition.ASSESSMENT_SCRIPT]
    for stage in composition.STAGE_DEFS:
        assert run_scripts.code_path(stage.script, root=ROOT).is_file(), stage.script
    # The assessment must skip by the contract (exit 4 plus skip.json), never print a score.
    assert composition.NO_REFERENCE in \
        run_scripts.code_path(composition.ASSESSMENT_SCRIPT, root=ROOT).read_text()
    assert composition.REQUIRED_INPUTS['CG simulation']


def test_prepare_writes_the_cg_build_the_script_reads(tmp_path, saved):
    run = tmp_path / 'run'
    settings = composition.normalize_settings({'temperature_k': 310, 'cg_seed': 7}, 'draft-smoke-reference')
    _prepare(run, saved, settings={'temperature_k': 310, 'cg_seed': 7})

    artifacts = compositions.artifacts(compositions.get(saved['id']))
    stages = run / 'stages'
    assert (stages / '2_mapping/mapped.gro').read_bytes() == artifacts['composition.gro'].read_bytes()
    assert (stages / '3_initial_CG/GLC.itp').read_bytes() == artifacts['composition.itp'].read_bytes()
    system = (stages / '4_CG_sim/system_EMPTY.top').read_text()
    assert 'martini_v3.0.0.itp' in system and 'martini_v3.0.0_solvents_v1.itp' in system
    assert '#include "GLC.itp"' in system
    assert '[ molecules ]\nGLC 1' in system
    for name in ('CG_min', 'CG_equil', 'CG_prod'):
        assert (stages / f'4_CG_sim/inputs/{name}.mdp').is_file(), name

    # The run's numbers are real: the reviewed CG profiles at the run's own durations, temperature and seed.
    eq = stages / '4_CG_sim/inputs/CG_equil.mdp'
    md = stages / '4_CG_sim/inputs/CG_prod.mdp'
    assert _mdp_value(eq, 'nsteps') == str(round(settings['cg_equil_ps'] / 0.005))
    assert _mdp_value(md, 'nsteps') == str(round(settings['cg_production_ps'] / 0.02))
    assert float(_mdp_value(md, 'ref-t')) == settings['temperature_k']
    assert int(_mdp_value(md, 'gen-seed')) == settings['cg_seed']

    manifest = json.loads((run / 'manifest.json').read_text())
    assert manifest['run_type'] == 'cg' and manifest['execution_kind'] == 'cg-simulation'
    assert manifest['composition_id'] == saved['id'] and manifest['composition_identity'] == saved['identity']
    derived_digest = saved['snapshot']['artifacts']['composition.itp']
    assert manifest['parameterization'] == {
        'kind': 'composition', 'composition_id': saved['id'], 'composition_revision': 0,
        'base': 'derived', 'base_sha256': derived_digest, 'topology_sha256': derived_digest,
        'molecule_id': saved['id'], 'head_molecule_id': None}
    assert manifest['cg_names'] == {'residue_name': 'GLC', 'initial_itp': 'GLC.itp', 'final_itp': 'GLC.itp'}
    assert manifest['stage_plan'] == [name for name, _ in composition.STAGES]
    assert manifest['scientifically_validated'] is False
    assert any('not fitted' in limitation for limitation in manifest['limitations'])
    assert manifest['settings'] == settings
    assert manifest['mdp_profiles'] == composition.MDP_PROFILES
    # The build's inputs are named, by reference where they are immutable store files and by value where prepare
    # generated them; the input snapshot is what the executor re-verifies before each stage.
    record = json.loads((run / 'inputs/inputs.json').read_text())
    kinds = {entry['label']: entry['kind'] for entry in record['inputs']}
    assert kinds['composition.gro'] == 'store' and kinds['composition.itp'] == 'store'
    assert kinds['2_mapping/mapped.gro'] == 'generated'
    assert kinds['3_initial_CG/GLC.itp'] == 'generated'
    assert kinds['4_CG_sim/system_EMPTY.top'] == 'generated'
    assert manifest['layout_version'] == 4 and 'input_snapshot_sha256' not in manifest
    assert all(set(entry) == {'role', 'label', 'kind', 'root', 'path'} for entry in record['inputs'])
    assert not list(run.rglob('*.sh')) and not list(run.rglob('*.py')), 'a run holds no code of its own'
    assert set(json.loads((run / 'provenance.json').read_text())) == {'code', 'inputs', 'reference'}


def test_prepare_writes_the_cg_stage_settings_into_its_mdps(tmp_path, saved):
    """A composition run shares cg's three stage editors: a named stage number reaches that leg's own MDP."""
    run = tmp_path / 'run'
    _prepare(run, saved, settings={'cg_minimization_steps': 5000, 'cg_minimization_nstlist': 10,
                                   'cg_equil_dt_fs': 10, 'cg_equil_tau_t': 2, 'cg_production_dt_fs': 10})
    inputs = run / 'stages/4_CG_sim/inputs'

    assert _mdp_value(inputs / 'CG_min.mdp', 'nsteps') == '5000'
    assert _mdp_value(inputs / 'CG_min.mdp', 'nstlist') == '10'
    eq = inputs / 'CG_equil.mdp'
    assert float(_mdp_value(eq, 'dt')) == pytest.approx(0.01)
    assert _mdp_value(eq, 'tau-t') == '2'
    assert float(_mdp_value(inputs / 'CG_prod.mdp', 'dt')) == pytest.approx(0.01)
    # The counts stay counts by name, whichever kind prepares the run.
    with pytest.raises(ValueError, match='CG equilibration nstlist must be an integer'):
        composition.normalize_settings({'cg_equil_nstlist': 10.5})


def test_the_simulation_script_constructs_the_real_gromacs_commands(tmp_path, saved):
    """A fake `gmx` records argv: no mdrun runs, and every leg of the real CG build is constructed."""
    run = tmp_path / 'run'
    _prepare(run, saved)
    fake = tmp_path / 'bin'
    fake.mkdir()
    log = tmp_path / 'gmx.log'
    (fake / 'gmx').write_text('#!/bin/bash\nprintf "%s\\n" "$*" >> "$GMX_LOG"\n')
    (fake / 'gmx').chmod(0o755)
    env = {**os.environ, 'PATH': f'{fake}{os.pathsep}{os.environ["PATH"]}',
           'PYTHON': sys.executable, 'PROJECT_ROOT': str(ROOT), 'GMX_LOG': str(log),
           'MOLECULE_TYPE': 'GLC', 'FINAL_ITP': 'GLC.itp', 'MDRUN_FLAGS': '-ntomp 4',
           'MDRUN_FLAGS_AUTO': '-ntomp 4'}
    stage = run / 'stages/4_CG_sim'
    # The GROMACS stand-in writes nothing; Insane reads the boxed structure `editconf` would have written.
    write_gro(stage / 'boxed.gro', [(1, 'GLC', 'B01', (1.0, 1.0, 1.0))], box=(5.0, 5.0, 5.0))
    completed = subprocess.run(['bash', str(run_scripts.code_path(composition.SIMULATION_SCRIPT, root=ROOT))],
                               cwd=stage, env=env, capture_output=True, text=True, check=False)
    assert completed.returncode == 0, completed.stderr
    commands = log.read_text().splitlines()
    assert commands[0] == 'editconf -f ../2_mapping/mapped.gro -c -d 1.5 -bt dodecahedron -o boxed.gro'
    assert 'insane_solvate' in completed.stderr and not any(line.startswith('solvate ') for line in commands)
    assert 'grompp -f inputs/CG_min.mdp -p system.top -c solvated.gro -o CG_min.tpr' in commands
    assert 'mdrun -deffnm CG_min -ntomp 4 -v' in commands
    assert 'grompp -f inputs/CG_equil.mdp -p system.top -c CG_min.gro -o CG_equil.tpr -maxwarn 1' in commands
    assert 'grompp -f inputs/CG_prod.mdp -p system.top -c CG_equil.gro -t CG_equil.cpt -o CG_prod.tpr -maxwarn 1' in commands
    assert 'mdrun -deffnm CG_prod -ntomp 4 -v' in commands
    assert any(line.startswith('trjconv ') and 'prod/lig_CG.xtc' in line for line in commands)
    assert 'convert-tpr -s CG_prod.tpr -o prod/lig_CG.tpr' in commands


def test_the_assessment_stage_skips_with_its_reason(tmp_path, saved):
    run = tmp_path / 'run'
    _prepare(run, saved)
    stage = run / 'stages/5_assessment'
    completed = subprocess.run(['bash', str(run_scripts.code_path(composition.ASSESSMENT_SCRIPT, root=ROOT))],
                               cwd=stage, capture_output=True, text=True, check=False)
    assert completed.returncode == 4
    assert [path.name for path in stage.iterdir()] == ['skip.json'], 'the skip record is the only file written'
    skip = json.loads((stage / 'skip.json').read_text())
    assert skip['reason'] == composition.NO_REFERENCE
    assert skip['executed'] is False and skip['scientifically_validated'] is False


def test_prepare_refuses_a_tampered_or_symlinked_artifact(tmp_path, saved):
    artifacts = compositions.artifacts(compositions.get(saved['id']))
    topology = artifacts['composition.itp']
    topology.write_text(topology.read_text() + '\n; edited after the save\n')
    with pytest.raises(ValueError, match='changed since it was saved'):
        _prepare(tmp_path / 'run', saved)

    topology.unlink()
    topology.symlink_to(artifacts['composition.gro'])
    with pytest.raises(ValueError):
        _prepare(tmp_path / 'run-two', saved)


def test_prepare_refuses_a_composition_bound_to_another_molecule(tmp_path, saved):
    with pytest.raises(ValueError, match=f'belongs to {saved["id"]}'):
        _prepare(tmp_path / 'run', saved, molecule_id='GLC')
    # Naming the composition's own molecule is the accepted case.
    _prepare(tmp_path / 'run-two', saved, molecule_id=saved['molecule_id'])
    assert (tmp_path / 'run-two/manifest.json').is_file()


def test_the_settings_are_the_cg_dialect_and_are_advertised():
    values = composition.normalize_settings({'cg_production_ps': 100, 'temperature_k': 310, 'cg_seed': 7},
                                            'draft-smoke-reference')
    assert values['cg_production_ps'] == 100.0 and values['temperature_k'] == 310.0 and values['cg_seed'] == 7
    assert values['mdrun_ntomp'] == 8 and values['mdrun_ranks'] == 1
    # A composition has no AA half: the AA durations and the AA-only probe are not its vocabulary.
    for key in ('aa_equil_ps', 'aa_production_ps', 'sasa_probe_nm', 'box_nm', 'force_field'):
        assert key not in composition.SETTING_SPECS, key
    with pytest.raises(ValueError, match='Unknown composition CG setting: aa_production_ps'):
        composition.normalize_settings({'aa_production_ps': 10})
    with pytest.raises(ValueError, match='Trajectory interval must not exceed the CG production duration'):
        composition.normalize_settings({'cg_production_ps': 5, 'output_interval_ps': 10})
    # The run type's one form advertises the union, so the route keeps these keys.
    specs = cg_run.PROTOCOL.settings_specs()
    for key in ('cg_equil_ps', 'cg_production_ps', 'temperature_k', 'cg_seed', 'mdrun_ntomp'):
        assert key in specs, key
    assert {'mdrun_nb', 'mdrun_pme'} <= set(cg_run.PROTOCOL.choice_specs())
    profile = protocol.profile_for_run_type('cg')
    defaults = cg_run.defaults_for('composition')
    assert defaults['values']['cg_production_ps'] == cg.stage_defaults(profile)['values']['cg_production_ps']


# --- the revision a run consumes, and one real (short) CG run ---------------------------------------------------------

OVERRIDE = [{'section': 'bonds', 'beads': ['C', 'C01'], 'function': 1, 'parameters': [0.47, 3000]}]


def test_prepare_with_no_named_revision_consumes_the_current_one(tmp_path, saved):
    """The precedence rule: a payload that names no revision gets the record's current one, not revision 0."""
    item = parameterizations.save(saved['id'], {'overrides': OVERRIDE}, expected_revision=0)
    _prepare(tmp_path / 'run', saved)
    assert (tmp_path / 'run/stages/3_initial_CG/GLC.itp').read_text() == item['topology']
    manifest = json.loads((tmp_path / 'run/manifest.json').read_text())
    assert manifest['parameterization']['composition_revision'] == item['revision'] == 1


def test_readiness_answers_the_revision_the_payload_names(monkeypatch, saved):
    """A named revision that the record does not hold is a blocker, never a silent fall back to current."""
    import dashboard.execution.adapters.composition as composition_adapter
    monkeypatch.setattr(composition_adapter.tools, 'tool_path', lambda name, **kwargs: f'/injected/{name}')
    parameterizations.save(saved['id'], {'overrides': OVERRIDE}, expected_revision=0)
    metadata = {'composition_id': saved['id'], 'molecule_id': saved['id'], 'profile': 'draft-smoke-reference',
                'parameterization': {'kind': 'composition', 'composition_id': saved['id'],
                                     'composition_revision': 1}}
    ready = cg_run.PROTOCOL.readiness(metadata)
    assert ready['ready'] is True, ready['blockers']
    unknown = cg_run.PROTOCOL.readiness({**metadata, 'parameterization': {
        'kind': 'composition', 'composition_id': saved['id'], 'composition_revision': 9}})
    assert unknown['ready'] is False
    assert 'Unknown composition parameterization revision' in unknown['blockers'][0]


@pytest.mark.slow
def test_a_composition_cg_run_of_an_edited_revision_completes(dashboard):
    """The proof the 2026-11-10 plan promised: a real, twenty-picosecond CG run through `POST /`.

    The broken geometry that made this test meaningful put the head endpoint and the tail's first bead on the same
    point; GROMACS' first minimisation step read `-nan`. The run is a timed fixture (measured ~15 s on this host), not
    a long simulation: 20 ps of equilibration and 20 ps of production.
    """
    from dashboard.execution import tools
    if not tools.tool_path('gmx'):
        pytest.skip('this host resolves no gmx, so no CG simulation can run here')
    created = dashboard.client.post('/api/compositions', json=dict(PAYLOAD))
    assert created.status_code == 201, created.data
    composition_id = created.json['id']
    edited = dashboard.client.post(f'/api/compositions/{composition_id}/parameterizations',
                                   json={'expected_revision': 0, 'overrides': OVERRIDE})
    assert edited.status_code == 201, edited.data
    response = dashboard.client.post('/', json={
        'run_type': 'cg', 'molecule_id': composition_id, 'detergent': composition_id,
        'label': 'composition-edited-run',
        'parameterization': {'kind': 'composition', 'composition_id': composition_id, 'composition_revision': 1},
        'cg_equil_ps': 20, 'cg_production_ps': 20, 'temperature_k': 300, 'output_interval_ps': 20,
        'cg_seed': 1, 'mdrun_ntomp': 2, 'mdrun_ranks': 1, 'mdrun_cpt': 5})
    assert response.status_code == 201, response.data
    started = time.monotonic()
    deadline = started + 60
    job = dashboard.coordinator.lookup(response.json['id'])
    while job['status'] not in ('completed', 'failed', 'cancelled', 'blocked') and time.monotonic() < deadline:
        time.sleep(1)
        job = dashboard.coordinator.lookup(response.json['id'])
    elapsed = time.monotonic() - started
    assert job['status'] == 'completed', (job.get('status'), job.get('stage'), job.get('error'))
    assert elapsed < 60, f'the 20 ps fixture run took {elapsed:.1f} s'
    manifest = json.loads((dashboard.coordinator.run_path(job) / 'manifest.json').read_text())
    assert [(stage['name'], stage['status']) for stage in manifest['stages']] == [
        ('CG simulation', 'completed'), ('CG assessment', 'skipped')]
    assert manifest['parameterization']['composition_revision'] == 1
    staged = (dashboard.coordinator.run_path(job) / 'stages/3_initial_CG/GLC.itp').read_text()
    assert ' 3000' in staged, 'the run staged the edited terms, not revision 0'


def test_every_cg_kind_carries_the_gpu_sharing_choice():
    """Queue/share is the coordinator's admission policy, so each kind's dialect keeps it without owning it.

    The union the form advertises (`cg_run.choice_specs`) includes `gpu_sharing` from the revision kind's table; a
    composition and a published reference must accept the same posting rather than refuse it as an unknown setting.
    """
    values = cg_run.normalize_settings({'cg_production_ps': 100, 'gpu_sharing': 'queue'},
                                       'draft-smoke-reference',
                                       parameterization={'kind': 'composition'})
    assert values['gpu_sharing'] == 'queue' and values['cg_production_ps'] == 100.0
    assert cg_run.normalize_settings({'gpu_sharing': 'share'},
                                     parameterization={'kind': 'revision'})['gpu_sharing'] == 'share'
    with pytest.raises(ValueError, match='gpu_sharing must be one of queue, share'):
        cg_run.normalize_settings({'gpu_sharing': 'later'}, parameterization={'kind': 'composition'})
