"""What an AA run names and what it writes: shared inputs by reference, synthesized data by value.

A prepared run used to hold a copy of the force-field tree and of every molecule file. The input model names those
by path and digest instead, and only what `prepare` synthesizes -- the converted `molecule.gro`, the topology shim,
the context, the index, the system topology, the MDPs and the scripts -- is written into `stages/` and mirrored into
`inputs/`. These tests drive `prepare_run` against a throwaway checkout, so a "published" file can be changed after
prepare without touching the real repository.
"""
import json
import shutil
from pathlib import Path

import pytest
from dashboard import files, paths
from dashboard.analysis.runs import references
from dashboard.execution import environment, forcefields, run_inputs
from dashboard.execution.adapters import aa
from dashboard.models.molecules import aa as aa_molecules

from tests.harness import support


def _molecule_root(repo):
    return repo / 'molecules'


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A throwaway checkout: one force-field tree and one molecule, and no network of packages behind them."""
    root = tmp_path / 'repo'
    real_tree = forcefields.entry().tree()
    tree = root / 'resources/aa' / real_tree.name
    tree.parent.mkdir(parents=True)
    shutil.copytree(real_tree, tree)
    support.write_aa_fixture(root / 'molecules')
    monkeypatch.setattr(environment, 'AA_TEMPLATE', tree.parent)
    monkeypatch.setattr(aa, 'tool_metadata', lambda: {})
    monkeypatch.setattr(aa, 'gromacs_flavour', lambda *arguments, **keywords: 'mpi')
    with paths.use(paths.Paths(project_root=root, workspace=tmp_path / 'workspace')):
        yield root


@pytest.fixture
def prepared(repo, tmp_path):
    run = tmp_path / 'run'
    run.mkdir()
    selected = aa_molecules.selection(_molecule_root(repo), 'Fixture', run_type='aa_only')
    aa.prepare_run(run, _molecule_root(repo), selected,
                   {'aa_production_ps': 2, 'output_interval_ps': 1, 'box_nm': 4.0})
    return run


def manifest_of(run):
    return json.loads((run / 'manifest.json').read_text())


def test_a_prepared_run_names_shared_inputs_and_writes_only_generated_data(repo, prepared):
    manifest = manifest_of(prepared)
    assert manifest['layout_version'] == 4 and manifest['inputs']
    assert 'input_snapshot_sha256' not in manifest, 'a name record is not a change-detection digest'
    by_role = {}
    for entry in manifest['inputs']:
        by_role.setdefault(entry['role'], []).append(entry)
        assert set(entry) == {'role', 'label', 'kind', 'root', 'path'}, 'an entry is a name'
    assert (repo / by_role['force_field'][0]['path']).is_dir()
    assert {entry['path'] for entry in by_role['molecule']} == {
        f'molecules/Swiss-Param/Fixture/{relative}' for relative in ('molecule.itp', 'molecule.gro', 'metadata.json')}

    context = json.loads((prepared / 'stages/common/context.json').read_text())
    assert Path(context['force_field_path']) == (repo / by_role['force_field'][0]['path']).resolve()
    assert not (prepared / 'stages/common' / context['force_field_directory']).exists(), 'the tree is never copied'
    assert not (prepared / 'inputs/common' / context['force_field_directory']).exists()
    assert not (prepared / 'stages/common/molecule/results').exists(), 'stored molecule files are never copied'
    assert not (prepared / 'inputs/common/molecule/metadata.json').exists()
    assert sorted(path.name for path in (prepared / 'inputs/common/molecule').iterdir()) == \
        ['molecule.gro', 'molecule.itp']
    assert (prepared / 'stages/common/molecule/molecule.gro').read_text() == \
        (prepared / 'inputs/common/molecule/molecule.gro').read_text()

    assert run_inputs.verify_manifest(prepared, manifest) == manifest['inputs']


def test_a_missing_force_field_tree_refuses_the_run(repo, prepared):
    manifest = manifest_of(prepared)
    entry = next(item for item in manifest['inputs'] if item['role'] == 'force_field')
    tree = repo / entry['path']
    tree.rename(tree.with_name(tree.name + '.gone'))

    with pytest.raises(ValueError, match='force_field is missing'):
        run_inputs.verify_manifest(prepared, manifest)


def test_a_missing_molecule_file_refuses_the_run(repo, prepared):
    manifest = manifest_of(prepared)
    entry = next(item for item in manifest['inputs'] if item['role'] == 'molecule'
                 and item['path'].endswith('molecule.itp'))
    (repo / entry['path']).unlink()

    with pytest.raises(ValueError, match='molecule is missing'):
        run_inputs.verify_manifest(prepared, manifest)


def test_the_system_topology_includes_the_referenced_tree_by_absolute_path(repo, prepared):
    top = (prepared / 'stages/01_solvation/system.top').read_text()
    tree = (repo / 'resources/aa' / forcefields.entry().directory).resolve()
    for name in ('forcefield.itp', forcefields.entry().water_file, 'ions.itp'):
        assert f'#include "{tree / name}"' in top, f'{name} is not referenced by absolute path'
    assert '../common/charmm36' not in top


def test_the_molecule_topology_is_a_generated_shim_to_the_store(repo, prepared):
    stored = (repo / 'molecules/Swiss-Param/Fixture/molecule.itp').resolve()
    shim = (prepared / 'inputs/common/molecule/molecule.itp').read_text()
    assert shim == f'#include "{stored}"\n'
    context = json.loads((prepared / 'stages/common/context.json').read_text())
    assert context['input_preparation']['topology_include'] == str(stored)


def test_the_reference_publishes_an_edition_and_names_the_referenced_sources(repo, prepared):
    """The publication records an edition and the artifact map as evidence; `verify` compares the edition."""
    import MDAnalysis as mda

    manifest = manifest_of(prepared)
    manifest['status'] = 'completed'
    files.atomic_json(prepared / 'manifest.json', manifest)
    stages = prepared / 'stages'
    output = stages / '07_reference'
    # The publication checks the solute's atom order and two increasing frames; everything else is provenance.
    (output / 'lig.gro').write_text((stages / 'common/molecule/molecule.gro').read_text())
    universe = mda.Universe.empty(5, trajectory=True)
    universe.atoms.positions = [[0.1 * index, 0, 0] for index in range(5)]
    with mda.Writer(str(output / 'lig.xtc'), n_atoms=5) as writer:
        for step in range(2):
            universe.trajectory.ts.time = float(step)
            writer.write(universe)
    (output / 'lig.tpr').write_bytes(b'tpr')
    (output / 'diagnostics.xvg').write_text(
        '@ s0 legend "Temperature"\n@ s1 legend "Density"\n0 300 1000\n1 301 1001\n')
    (stages / '02_ions/composition.json').write_text(json.dumps({'molecule_counts': {'LIG': 1}}))
    for name in ('run.gro', 'run.tpr', 'run.xtc', 'run.cpt', 'run.edr', 'run.log', 'system.top', 'run.mdp'):
        (stages / '06_production' / name).write_text(name)

    data = references.publish(stages)

    assert data['edition'] == references.EDITION and data['molecule'] == 'Fixture'
    assert {entry['role'] for entry in data['referenced_sources']} == {'force_field', 'molecule'}
    assert not any('charmm36' in key for key in data['sha256']), 'the tree is not a run-relative artifact'
    assert references.verify(prepared)['sha256']
    assert references.verify(prepared, data['edition'])['reference_eligible'] is True
    with pytest.raises(ValueError, match='edition changed since attachment'):
        references.verify(prepared, data['edition'] + 1)
    # The artifact map is published evidence, not a gate re-read on every readiness check: an artifact edited after
    # publication is not re-hashed by `verify`, whose claim is the edition. The byte check is on demand.
    trajectory = output / 'lig.xtc'
    original = trajectory.read_bytes()
    trajectory.write_bytes(b'edited after publication')
    assert references.verify(prepared)['reference_eligible'] is True
    trajectory.write_bytes(original)
    # The force-field source travels as a locator, not as this machine's absolute path: another checkout resolves
    # the same relative path through its own project root.
    entry = next(entry for entry in data['referenced_sources'] if entry['role'] == 'force_field')
    assert entry['root'] == 'repo' and not Path(entry['path']).is_absolute()


def test_a_source_absent_on_this_host_is_a_provenance_warning(repo, prepared):
    """A reference record published elsewhere names sources this checkout may not hold.

    A schema-1 record carries an absolute path from the publishing machine, so on another checkout the source is not
    there. The run's own artifacts are still hashed run-relative and are what the trajectory is read through, so the
    record is offered with a warning instead of being dropped -- an empty reference list was the failure this exists
    to stop. A source that *is* here and no longer matches is still refused.
    """
    manifest = manifest_of(prepared)
    manifest['status'] = 'completed'
    files.atomic_json(prepared / 'manifest.json', manifest)
    output = prepared / 'stages/07_reference'
    output.mkdir(parents=True, exist_ok=True)
    record = {'schema_version': 1, 'reference_eligible': True, 'sha256': {},
              'referenced_sources': [{'role': 'molecule', 'kind': 'file', 'label': 'MMFF/lig1.itp',
                                      'path': '/nonexistent/other-checkout/molecules/Swiss-Param/Fixture/MMFF/lig1.itp',
                                      'sha256': '0' * 64}]}
    files.atomic_json(output / 'reference.json', record)

    data = references.verify(prepared)
    assert [warning['role'] for warning in data['warnings']] == ['molecule']
    assert 'not present on this host' in data['warnings'][0]['reason']

    record['referenced_sources'] = [{'role': 'molecule', 'kind': 'file', 'label': 'molecule.itp',
                                     'root': 'repo', 'path': 'molecules/Swiss-Param/Fixture/molecule.itp',
                                     'sha256': '0' * 64}]
    files.atomic_json(output / 'reference.json', record)
    with pytest.raises(ValueError, match='molecule source changed since publication'):
        references.verify(prepared)


def test_every_prepared_mdp_is_its_recorded_profile_at_the_run_numbers(repo, prepared):
    """Phase 3: `prepare_run` renders the reviewed profiles, and the manifest names each one it used.

    The value the run supplies is the profile's `None` entry, so the file must be exactly `render(profile, values)`
    for the settings the manifest records -- and the mirrored `inputs/` copy is the same text.
    """
    from dashboard.execution.mdp import render

    manifest = manifest_of(prepared)
    assert manifest['mdp_profiles'] == {
        '01_solvation/run.mdp': 'aa-ions-v1', '02_ions/run.mdp': 'aa-ions-v1',
        '03_minimization/run.mdp': 'aa-em-v1', '04_nvt/run.mdp': 'aa-nvt-v1',
        '05_npt/run.mdp': 'aa-npt-v1', '06_production/run.mdp': 'aa-production-v1'}
    for relative, profile in manifest['mdp_profiles'].items():
        expected = render(profile, aa.mdp_values(manifest['settings'], profile))
        assert (prepared / 'stages' / relative).read_text() == expected, relative
        assert (prepared / 'inputs' / relative).read_text() == expected, relative


def test_a_run_with_non_default_stage_settings_renders_them(repo, tmp_path):
    """A timestep, neighbour list, buffer tolerance and minimization numbers reach their own stage's MDP.

    The prepare path is the one the form posts through, so the assertion is what the stage will read: half the
    timestep doubles the step count for the same duration, the other two values are the stage's own, and stage 3's
    reviewed minimization profile carries the run's three numbers rather than the reviewed 20000 / 1000 / 0.01.
    """
    from dashboard.execution.mdp import render

    run = tmp_path / 'run'
    run.mkdir()
    selected = aa_molecules.selection(_molecule_root(repo), 'Fixture', run_type='aa_only')
    aa.prepare_run(run, _molecule_root(repo), selected,
                   {'aa_production_ps': 2, 'output_interval_ps': 1, 'box_nm': 4.0,
                    'aa_nvt_dt_fs': 1, 'aa_nvt_nstlist': 10,
                    'aa_production_verlet_buffer_tolerance': 0.01,
                    'aa_minimization_steps': 50, 'aa_minimization_emtol': 10,
                    'aa_minimization_emstep': 0.005})
    manifest = manifest_of(run)
    for relative, profile in manifest['mdp_profiles'].items():
        expected = render(profile, aa.mdp_values(manifest['settings'], profile))
        assert (run / 'stages' / relative).read_text() == expected, relative

    nvt = (run / 'stages/04_nvt/run.mdp').read_text()
    assert 'dt = 0.001' in nvt and 'nsteps = 100000' in nvt, "the duration converts at the run's own timestep"
    assert 'nstlist = 10' in nvt
    assert 'dt = 0.002' in (run / 'stages/05_npt/run.mdp').read_text(), 'a stage that named none keeps its default'
    assert 'verlet-buffer-tolerance = 0.01' in (run / 'stages/06_production/run.mdp').read_text()
    minimization = (run / 'stages/03_minimization/run.mdp').read_text()
    assert 'nsteps = 50' in minimization and 'emtol = 10' in minimization
    assert 'emstep = 0.005' in minimization, 'the Energy minimization editor reaches stage 3'


def test_only_a_berendsen_selection_grants_gromacs_own_warning(repo, prepared, tmp_path):
    """A supported Berendsen choice must not make its own warning fatal, and it must not excuse others."""
    dynamics = ('04_nvt/run.sh', '05_npt/run.sh', '06_production/run.sh')
    for relative in dynamics:
        script = (prepared / 'stages' / relative).read_text()
        assert '-maxwarn' not in script, f'the untouched V-rescale run gained a warning budget: {relative}'

    run = tmp_path / 'berendsen'
    run.mkdir()
    selected = aa_molecules.selection(_molecule_root(repo), 'Fixture', run_type='aa_only')
    aa.prepare_run(run, _molecule_root(repo), selected,
                   {'aa_production_ps': 2, 'output_interval_ps': 1, 'box_nm': 4.0,
                    'aa_nvt_tcoupl': 'Berendsen',
                    'aa_npt_tcoupl': 'Berendsen', 'aa_npt_pcoupl': 'Berendsen',
                    'aa_production_tcoupl': 'Berendsen', 'aa_production_pcoupl': 'Berendsen'})
    for relative, budget in zip(dynamics, ('1', '2', '2')):
        lines = [line for line in (run / 'stages' / relative).read_text().splitlines()
                 if 'gmx grompp' in line]
        assert len(lines) == 1 and lines[0].endswith(f' -maxwarn {budget}'), f'{relative}: {lines}'
    for relative in ('01_solvation/run.sh', '02_ions/run.sh', '03_minimization/run.sh'):
        assert '-maxwarn' not in (run / 'stages' / relative).read_text(), relative


def test_the_composition_record_states_the_added_salt(tmp_path):
    """The ion count check records the molarity the run actually asked genion for."""
    topology = tmp_path / 'system.top'
    topology.write_text('[ molecules ]\nLIG 1\nSOD 1\nCLA 1\n')
    context = tmp_path / 'context.json'
    context.write_text(json.dumps({'molecule_snapshot': {'metadata': {'molecule_type': 'LIG', 'net_charge': 0}},
                                   'settings': {'salt_molar': 0.15}}))
    assert references.counts(topology, context)['added_salt_molar'] == 0.15
