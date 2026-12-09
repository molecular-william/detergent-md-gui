"""The protein-water interaction scale: a surgical nonbonded override, written where grompp accepts it.

Martini 3 states every cross interaction as one explicit `[ nonbond_params ]` row, and water has its own bead type
(`W`), so weakening only the protein-water wells is a row override: the run's topologies state the scaled rows after
the force field's parameter sections and before its molecule types, and every other pair keeps the set's value. A
scale of 1 changes nothing: no block is written, so an untouched build is the file it always wrote.
"""
from __future__ import annotations

import pytest
from detergent_pdc.execution.adapters import pdc
from detergent_pdc.execution.scripts import pdc_build

#: A force field's shape in miniature: atom types, the explicit pair rows, and two molecule types that are none of
#: the scaler's business. The values are the installed set's own for `W-W`; the protein rows are placeholders with
#: distinct sigmas and epsilons so a mixed-up pair is visible in the answer.
FORCE_FIELD = """[ atomtypes ]
Q5 1 1 0 0 C
P2 1 1 0 0 C
W 1 1 0 0 C

[ nonbond_params ]
W  Q5  1  4.650000e-01  6.340000e+00
W  P2  1  4.650000e-01  4.330000e+00
W  W   1  4.700000e-01  4.650000e+00
Q5 Q5  1  4.000000e-01  3.000000e+00
W  C1  1  4.650000e-01  5.000000e+00

[ moleculetype ]
W 1

[ atoms ]
1 W 1 W W 1 0
"""

PROTEIN_TOP = """#include "PROT.itp"
#include "LIG.itp"

[ system ]
Title

[ molecules ]
PROT 1
LIG 1
"""

PROT_ITP = """[ moleculetype ]
PROT 1

[ atoms ]
1 Q5 1 SER BB 1 1
2 P2 2 SER BB 2 0
3 Q5 3 SER BB 3 1
"""

#: A second chain whose type the force field gives no water row: it must not appear in the block, and its absence is
#: what proves the scaler reads the set rather than inventing a pair for every bead the run holds.
LIG_ITP = """[ moleculetype ]
LIG 1

[ atoms ]
1 TP1 1 LIG BB 1 0
"""


def protein(tmp_path):
    """The build stage's `cg/` tree: the tool's own `protein.top` beside the molecule itps it lists."""
    cg = tmp_path / 'cg'
    cg.mkdir()
    (cg / 'protein.top').write_text(PROTEIN_TOP)
    (cg / 'PROT.itp').write_text(PROT_ITP)
    (cg / 'LIG.itp').write_text(LIG_ITP)
    force_field = tmp_path / 'martini_v3.0.0.itp'
    force_field.write_text(FORCE_FIELD)
    return cg / 'protein.top', force_field


def test_only_the_proteins_own_types_against_water_are_written(tmp_path):
    """The block states the protein's types against `W` and nothing else -- not W-W, not the protein's own pairs."""
    topology_path, force_field = protein(tmp_path)

    block, pairs = pdc_build.protein_water_block(topology_path, force_field, 0.9)

    assert pairs == 2, block
    rows = [line.split() for line in block.splitlines() if line and not line.startswith('[')]
    assert [row[:2] for row in rows] == [['W', 'P2'], ['W', 'Q5']], rows
    # 10% shallower, each on its own sigma: the scale multiplies epsilon and touches nothing else.
    assert rows[0][3] == '4.650000e-01' and float(rows[0][4]) == pytest.approx(4.33 * 0.9)
    assert rows[1][3] == '4.650000e-01' and float(rows[1][4]) == pytest.approx(6.34 * 0.9)
    assert 'W W' not in block and 'Q5 Q5' not in block and 'TP1' not in block


def test_a_scale_of_one_writes_no_block_at_all(tmp_path):
    """1.0 is the force field as installed: the build must not add a section that restates it."""
    topology_path, force_field = protein(tmp_path)

    assert pdc_build.protein_water_block(topology_path, force_field, 1.0) == ('', 0)


def test_a_run_with_no_protein_has_no_pairs_to_scale(tmp_path):
    _topology_path, force_field = protein(tmp_path)

    assert pdc_build.protein_water_block(None, force_field, 0.9) == ('', 0)


def test_the_block_sits_after_the_parameter_file_and_before_the_molecule_files(tmp_path):
    """`grompp` refuses a parameter section after a molecule type, so the one legal position is between them."""
    topology_path, force_field = protein(tmp_path)
    block, _ = pdc_build.protein_water_block(topology_path, force_field, 0.9)
    detergent = tmp_path / 'detergent_CG.itp'
    detergent.write_text('[ moleculetype ]\nDDM 1\n\n[ atoms ]\n1 C1 1 DDM TAIL1 1 0 72\n')

    pdc_build.write_topologies(tmp_path, topology_path, detergent, 3, nonbonded=block)

    whole = (tmp_path / 'system.top').read_text()
    assert whole.index('[ nonbond_params ]') < whole.index('martini_v3.0.0_solvents_v1.itp')
    assert whole.index('martini_v3.0.0.itp') < whole.index('[ nonbond_params ]')
    assert whole.index('[ nonbond_params ]') < whole.index('detergent_CG.itp')
    assert '[ nonbond_params ]' in (tmp_path / 'system_EMPTY.top').read_text(), \
        'the stage input and the simulated system must state the same pairs'


def test_the_setting_is_advertised_and_defaults_to_the_force_field_as_installed():
    assert pdc.SETTING_SPECS['protein_water_scale'] == ('Protein-water interaction scale', 0.5, 1.5)
    assert pdc.DEFAULTS['protein_water_scale'] == 1.0
    assert pdc.settings_from({})['protein_water_scale'] == 1.0
    assert pdc.settings_from({'protein_water_scale': 0.9})['protein_water_scale'] == 0.9
    assert pdc.WATER_TYPE == 'W'


def test_a_scale_outside_the_advertised_range_is_refused():
    with pytest.raises(ValueError, match='protein_water_scale'):
        pdc.settings_from({'protein_water_scale': 0.1})
    with pytest.raises(ValueError, match='protein_water_scale'):
        pdc.settings_from({'protein_water_scale': 3.0})


def test_every_grompp_on_the_topology_is_allowed_one_warning_per_overridden_row(tmp_path):
    """grompp reports each restated pair as a warning and -maxwarn is the only switch; the budget follows the block.

    The measured failure: a 28-row block made grompp print 28 warnings and the min-leg's `-maxwarn 1` refused the
    run. The count is read off the topology itself, so every command that runs grompp on it can add it.
    """
    from detergent_pdc.execution.adapters import pdc_solvation
    from detergent_pdc.execution.scripts import topology
    topology_path, force_field = protein(tmp_path)
    block, pairs = pdc_build.protein_water_block(topology_path, force_field, 0.9)
    detergent = tmp_path / 'detergent_CG.itp'
    detergent.write_text('[ moleculetype ]\nDDM 1\n\n[ atoms ]\n1 C1 1 DDM TAIL1 1 0 72\n')
    pdc_build.write_topologies(tmp_path, topology_path, detergent, 3, nonbonded=block)

    whole = tmp_path / 'system.top'
    assert topology.override_rows(whole.read_text()) == pairs
    assert topology.grompp_maxwarn(whole, 1) == pairs + 1, 'the leg\'s own budget plus one warning per row'
    assert topology.grompp_maxwarn(whole, 2) == pairs + 2, 'the replica\'s two-warning budget plus the rows'

    grompp, _genion = pdc_solvation.solvation_commands('system.top', 'system.gro', 'system.tpr',
                                                       maxwarn=topology.grompp_maxwarn(whole, 1))
    assert grompp[grompp.index('-maxwarn') + 1] == str(pairs + 1)


def test_a_topology_with_no_override_keeps_the_commands_own_budget(tmp_path):
    _topology_path, _force_field = protein(tmp_path)
    whole = tmp_path / 'system.top'
    whole.write_text('[ system ]\nTitle\n\n[ molecules ]\nPROT 1\n')
    from detergent_pdc.execution.scripts import topology
    assert topology.grompp_maxwarn(whole, 1) == 1
