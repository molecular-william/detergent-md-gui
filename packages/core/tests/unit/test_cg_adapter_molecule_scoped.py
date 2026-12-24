"""Molecule-scoped CG runs must consume a shared AA reference."""
import copy
import json

import pytest
from dashboard.execution.adapters import cg
from dashboard.execution.adapters.cg_names import CGNames
from dashboard.execution.environment import TUTORIAL_TEMPLATE
from dashboard.execution.mdp import PROFILES
from dashboard.models import mappings
from dashboard.models.mappings.context import as_structure, build_context
from dashboard.models.molecules import draft as draft_model

from tests.harness.support import PACKAGE, PROJECT_ROOT, automatic_mapping


def test_long_molecule_id_uses_short_source_residue_name_for_gro():
    names = CGNames.for_snapshot({'id': 'Maltose', 'metadata': {'molecule_type': 'LIG1'}})
    assert names.residue_name == 'LIG1'
    assert names.initial_itp == 'LIG1_initial.itp'


def test_molecule_scoped_cg_requires_shared_reference(tmp_path):
    snapshot = {'id': 'Maltose', 'metadata': {'molecule_type': 'MAL', 'cg_molecule_type': 'MAL'}}
    run = tmp_path / 'run'; run.mkdir()
    with pytest.raises(ValueError, match='shared AA reference'):
        cg.prepare(run, molecule_snapshot=snapshot, profile='draft-smoke')


def test_molecule_scoped_cg_rejects_invalid_reference_id(tmp_path):
    snapshot = {'id': 'Maltose', 'metadata': {'molecule_type': 'MAL', 'cg_molecule_type': 'MAL'}}
    run = tmp_path / 'run'; run.mkdir()
    with pytest.raises(ValueError, match='Invalid AA source run ID'):
        cg.prepare(
            run, molecule_snapshot=snapshot, profile='draft-smoke',
            shared_reference={'source_run_id': '../not-a-run', 'edition': 1},
        )


CG_MDPS = PROJECT_ROOT / 'resources/templates/small_mols_fast_forward/4_CG_sim/inputs'
AA_MDPS = PROJECT_ROOT / 'resources/templates/small_mols_fast_forward/1_AA_reference/mdps'


def mdp_value(path, key):
    for line in path.read_text().splitlines():
        body = line.split(';', 1)[0].strip()
        if body.startswith(key + ' '):
            return float(body.split('=', 1)[1])
    raise AssertionError(f'{key} is not in {path.name}')


def test_the_coarse_grained_half_integrates_at_martini_timesteps():
    """20 fs in production, as agreed: a 10 ns coarse-grained production is 500,000 steps and not 5,000,000.

    The equilibration is the exception the Martini 3 Methods name -- "Except for equilibration runs, a time step
    of 20 fs was used for all systems" -- so it integrates at 10 fs and the profile's 10 ps equilibration is
    1,000 steps. This assertion used to require 20 fs on both files; the production half of it is what the
    agreement was about and it is unchanged.
    """
    assert mdp_value(CG_MDPS / 'md.mdp', 'dt') == pytest.approx(0.02)
    assert round(10000.0 / mdp_value(CG_MDPS / 'md.mdp', 'dt')) == 500000
    assert mdp_value(CG_MDPS / 'eq.mdp', 'dt') == pytest.approx(0.005)
    assert round(10.0 / mdp_value(CG_MDPS / 'eq.mdp', 'dt')) == 2000


def test_the_atomistic_half_still_integrates_at_two_femtoseconds():
    assert mdp_value(AA_MDPS / 'eq.mdp', 'dt') == pytest.approx(0.002)
    assert mdp_value(AA_MDPS / 'md.mdp', 'dt') == pytest.approx(0.002)


def test_each_halves_timestep_is_the_reviewed_profile():
    """Stamping `dt` on both halves is what put 2 fs on the coarse-grained MDPs of run `abd5bf461c49`."""
    assert PROFILES['aa-nvt-v1'].settings['dt'] == 0.002
    assert PROFILES['cg-equilibration-v1'].settings['dt'] == 0.005
    assert PROFILES['cg-production-v1'].settings['dt'] == 0.02


def test_the_temperature_is_the_runs_setting_and_is_rounded_for_ff_inter():
    """`ff_inter` declares `-temperature` an int, so a fractional run temperature would make it exit before fitting
    anything. The script rounds for that one argument and reads the number from the run's environment: nothing is
    stamped into a per-run copy."""
    script = (PACKAGE / 'execution/scripts/fit_topology.sh').read_text()
    executable = [line for line in script.splitlines() if not line.lstrip().startswith('#')]

    assert 'FIT_TEMPERATURE=$(printf \'%.0f\' "${RUN_SETTING_TEMPERATURE_K:-300}")' in executable
    assert any(line.startswith('ff_inter ') and '-temperature "$FIT_TEMPERATURE"' in line for line in executable)
    assert '-temperature 300' not in '\n'.join(executable)


def test_the_topology_stage_lets_fast_forward_constrain_its_stiffest_bonds():
    """FF's own default for `-constraints` is 10000; the runs passed 1000000000, which disables it entirely.

    Measured on the ring arms (`860eb013a82c`, `e08dc53410f9`): the stage kept the `S1B-S2A` link at
    k = 12964.8 as a harmonic bond, and the run died at ~200 ps -- which is what a numerically extreme
    constant does at a 20 fs timestep. This pins the flag so a later edit cannot quietly switch it off again;
    the executable lines only, because the comment above the line names the old value to explain it.
    """
    script = (PACKAGE / 'execution/scripts/fit_topology.sh').read_text()
    executable = '\n'.join(line for line in script.splitlines() if not line.lstrip().startswith('#'))

    assert 'CONSTRAINTS_THRESHOLD="${RUN_SETTING_CONSTRAINTS_THRESHOLD:-10000}"' in executable, \
        "FF's own default: a bond above k=10000 becomes a constraint unless the panel sends another"
    assert '-constraints "$CONSTRAINTS_THRESHOLD"' in executable, \
        'the threshold the fit job forwards is the one ff_inter is given'
    assert '-constraints 10000' not in executable, 'a literal here would ignore the run setting'
    assert '1000000000' not in executable, 'that value disables the conversion for every bond'


def mdp_values(path):
    """An mdp's settings, keyed the way `update_mdp` normalizes them (lower-case, underscore-folded)."""
    values = {}
    for line in path.read_text().splitlines():
        key, separator, value = line.partition('=')
        if not separator:
            continue
        values[key.strip().lower().replace('_', '-')] = value.split(';')[0].strip().lower()
    return values


def test_the_cg_templates_prescribe_the_barostat_both_papers_use():
    """C-rescale to equilibrate, Parrinello-Rahman to produce, both at 1 bar.

    Martini 3's Methods ("General setup for CG molecular dynamics simulations and analysis") and the
    carbohydrate paper's own protocol both maintain pressure with Parrinello-Rahman at tau_p = 12 ps by
    velocity rescaling and a barostat; the carbohydrate paper gives beta = 4.5e-5 bar-1 for the same system
    this project runs -- a single sugar in water. The templates carried those numbers all along.
    """
    inputs = TUTORIAL_TEMPLATE / '4_CG_sim/inputs'
    equil, production = mdp_values(inputs / 'eq.mdp'), mdp_values(inputs / 'md.mdp')

    assert equil['pcoupl'] == 'c-rescale' and equil['tau-p'] == '4.0'
    assert production['pcoupl'] == 'parrinello-rahman' and production['tau-p'] == '12.0'
    for values in (equil, production):
        assert values['ref-p'] == '1.0'
        assert values['compressibility'] == '4.5e-5', "the papers' water compressibility, not GROMACS' default"


def test_the_cg_profiles_keep_the_barostat_their_templates_carry():
    """The coarse-grained half is not NVT: its profiles state the two barostats the protocol describes."""
    assert PROFILES['cg-equilibration-v1'].settings['pcoupl'] == 'c-rescale'
    assert PROFILES['cg-production-v1'].settings['pcoupl'] == 'parrinello-rahman'


def test_the_cg_equilibration_integrates_more_finely_than_its_production():
    """Martini 3's Methods: "Except for equilibration runs, a time step of 20 fs was used for all systems."

    That sentence is the only instruction either paper gives on the point -- it excludes equilibration from the
    20 fs step without naming its own. The user set the value: 5 fs, after 10 fs ran the DDM arms twice as far as
    20 fs did (446 ps against 125-200). The templates state it, because the adapter is not the place that decides
    a half's timestep: it reads each file's own dt back when it turns the requested duration into a step count, so
    the equilibration still runs for the 10 ps the profile asks for -- 2,000 steps rather than 500.
    """
    inputs = TUTORIAL_TEMPLATE / '4_CG_sim/inputs'
    equil, production = mdp_values(inputs / 'eq.mdp'), mdp_values(inputs / 'md.mdp')

    assert equil['dt'] == '0.005', 'the equilibration step'
    assert production['dt'] == '0.02', "the paper's production step, which the standing decision fixes at 20 fs"
    assert float(equil['dt']) < float(production['dt'])


def test_maltose_mapping_validation_uses_its_bound_molecule():
    context = build_context(PROJECT_ROOT / 'molecules', 'Maltose')
    mapping = automatic_mapping(as_structure(context), 'Maltose')
    mapping.update(schema_version=3, molecule_id='Maltose',
                  molecule_snapshot=copy.deepcopy(context['snapshot']))

    loaded = draft_model.load(mapping)
    metadata = json.loads((PROJECT_ROOT / 'molecules/Swiss-Param/Maltose/metadata.json').read_text())
    names = CGNames.for_snapshot({'id': 'Maltose', 'metadata': metadata})
    topology = draft_model.initial_topology(loaded, residue_name=names.residue_name)

    assert len(loaded['beads']) == 8
    assert '[ moleculetype ]' in topology
    assert topology.count('\n[ atoms ]') == 1
    assert '\nLIG1 1\n' in topology
    # The run's files identify a bead by position under a single residue. Both halves matter: `gmx grompp`
    # reconciles a topology with coordinates by atom name (and the reference's per-residue letters name two
    # beads `A` here), while MDAnalysis treats each residue as a molecule, so a two-residue molecule is two
    # molecules to Fast_Forward's assessment and its per-molecule index array comes out the wrong shape.
    atoms, section = [], None
    for line in topology.splitlines():
        body = line.split(';', 1)[0].strip()
        if body.startswith('['):
            section = body.strip('[] ').strip()
            continue
        if section == 'atoms' and body:
            atoms.append(body.split())
    assert [(int(row[2]), row[4]) for row in atoms] == [(1, f'B{index:02d}') for index in range(1, 9)]
    assert ' DDM ' not in topology


def test_maltose_mapping_without_virtual_sites_allows_advisory_size_warnings():
    context = build_context(PROJECT_ROOT / 'molecules', 'Maltose')
    mapping = automatic_mapping(as_structure(context), 'Maltose')
    mapping['beads'] = [bead for bead in mapping['beads'] if not bead.get('virtual_site')]
    mapping['rings'] = []
    physical = {bead['name'] for bead in mapping['beads']}
    mapping['connections'] = [pair for pair in mapping['connections'] if set(pair) <= physical]
    mapping.update(schema_version=3, molecule_id='Maltose', molecule_snapshot=copy.deepcopy(context['snapshot']), name='Maltose-0-noVS')

    loaded = draft_model.load(mapping, molecule_root=PROJECT_ROOT / 'molecules')
    exported = mappings.export_files(loaded, context=context)

    assert loaded['name'] == 'Maltose-0-noVS'
    assert {'mapping.map', 'mapping.ndx', 'mapped.gro', 'model.json'} <= exported.keys()
    validation = mappings.validate(loaded, context=context)
    assert validation['issues']
    assert validation['can_export'] and validation['can_reuse']
    assert not validation['can_approve']
