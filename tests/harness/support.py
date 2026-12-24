"""What the tests share: the repository root, mapping fixtures, a quiet handler, and the factory.

This was three modules with a helper or two each -- fixtures.py (PROJECT_ROOT, physical_mapping,
QuietHandler), mapping_fixtures.py (write_aa_fixture), and tool_paths.py, which imported its
PROJECT_ROOT back out of fixtures and carried fast_forward_source. One module now, so a test has
one import to reach for.
"""
import copy
from pathlib import Path

from dashboard import paths as dashboard_paths
from dashboard.models.mappings import context as mapping_context
from werkzeug.serving import WSGIRequestHandler

PROJECT_ROOT = Path(__file__).resolve().parents[2]

#: The packaged molecules the sugar fixtures read.
MOLECULES = PROJECT_ROOT / 'molecules'


def molecule_structure(name):
    """One packaged molecule as the mapping context's structure."""
    return mapping_context.as_structure(mapping_context.build_context(MOLECULES, name))

#: The dashboard package itself. It lives at `packages/core/src/dashboard` in this repository and in
#: site-packages once installed, so tests name it through the package rather than through the checkout.
PACKAGE = dashboard_paths.PACKAGE_ROOT

#: The vendored Fast_Forward tree; not part of every checkout, which is why lookups may return None.
FAST_FORWARD_ROOT = PROJECT_ROOT / 'tools/fast_forward/fast_forward'

#: One DDM molecule as a run's own `detergent_CG.itp` declares it: eleven beads, and the ten bonded terms that
#: hold them together -- four `[ bonds ]` and the six `[ constraints ]` the head's ring is pinned by. The numbers
#: are the run's (so a reader can check them against a stage's file), and the bead types are the ones the saved DDM
#: mapping carries (`SP1r`, `SN6`, `SP4r`, `TC4`, `C1`), because the type's first letter is where a moleculetype
#: states a bead's Martini 3 size class and three tests now read that column.
DDM_BEADS = ('S1A', 'S1B', 'S1C', 'S1VS', 'S2A', 'S2B', 'S2C', 'S2VS', 'TAIL1', 'TAIL2', 'TAIL3')
DDM_BONDS = ((1, 11), (2, 5), (9, 10), (10, 11))
DDM_CONSTRAINTS = ((1, 2), (1, 3), (2, 3), (5, 6), (5, 7), (6, 7))
#: Each bead's own size class, as the DDM mapping states it in its beads' `size` fields: the sugar ring's beads are
#: small, its two ring virtual sites are tiny, and the three tail beads are regular. Martini 3 spells the class in a
#: bead type's first letter (`S`mall, `T`iny) and leaves the regular class unmarked.
DDM_CLASSES = {'S1A': 'S', 'S1B': 'S', 'S1C': 'S', 'S1VS': 'T', 'S2A': 'S', 'S2B': 'S', 'S2C': 'S', 'S2VS': 'T',
               'TAIL1': 'R', 'TAIL2': 'R', 'TAIL3': 'R'}
#: The bead type each class is written with, and the mass that class' beads carry -- `bonded/generation.py` writes
#: both from a mapping bead's `size`, so a fixture that states a class states it the way a run's file does.
DDM_TYPES = {'R': 'C1', 'S': 'SP1r', 'T': 'TC4'}
DDM_MASSES = {'R': 72, 'S': 54, 'T': 36}


def sucrose_mapping():
    """The four-bead Sucrose mapping the run-consistency tests read: three physical beads, one virtual site and the
    ring scale the mapping states. The same construction feeds `consistency.cg_samples`, `consistency.displacement`
    and `mapping_consistency`'s composition; each file binds its own copy and keeps what it asserts."""
    return {
        'beads': [
            {'name': 'S1A', 'letter': 'A', 'residue': 1, 'size': 'S', 'type': 'SP1r', 'atoms': [1, 2]},
            {'name': 'S1B', 'letter': 'B', 'residue': 1, 'size': 'S', 'type': 'SP4r', 'atoms': [3, 4]},
            {'name': 'S1C', 'letter': 'C', 'residue': 1, 'size': 'S', 'type': 'SP1r', 'atoms': [5, 6]},
            {'name': 'S1VS', 'letter': 'VS', 'residue': 1, 'size': 'T', 'type': 'TC4', 'atoms': [],
             'virtual_site': {'parents': ['S1A', 'S1B', 'S1C'], 'function': 1}},
        ],
        'rings': [{'beads': ['S1A', 'S1B', 'S1C'], 'scale': 1.15}],
    }


def sucrose_positions():
    """A at the origin, B 0.4 nm along x, C 0.4 nm along y; the virtual site sits on A. Two pairs are exactly 0.4 nm
    and the third is sqrt(0.32) = 0.56569 nm, the arithmetic the tests assert against. Nanometres, as GROMACS writes
    them."""
    return [[0.0, 0.0, 0.0], [0.4, 0.0, 0.0], [0.0, 0.4, 0.0], [0.0, 0.0, 0.0]]


#: A stored bonded revision's three-bead topology: one of each flexible section, in the shape a fit writes.
PARAMETERIZATION_TOPOLOGY = ('[ moleculetype ]\nMOL 1\n\n[ atoms ]\n'
                             '1 C1 1 MOL B01 1 0 72\n2 C1 1 MOL B02 2 0 72\n3 C1 1 MOL B03 3 0 72\n\n'
                             '[ bonds ]\n1 2 1 0.30 5000\n2 3 1 0.31 5000\n\n'
                             '[ angles ]\n1 2 3 1 120 25\n\n'
                             '[ dihedrals ]\n1 2 3 1 -102.273 36.636 2\n')


def parameterization_mapping(**overrides):
    """The mapping shape a parameterization record is addressed by."""
    candidate = {'name': 'DDM', 'beads': [{'name': 'B01'}, {'name': 'B02'}, {'name': 'B03'}],
                 'rings': [], 'connections': []}
    candidate.update(overrides)
    return candidate


def parameterization_revision(**overrides):
    """A revision payload shaped the way `parameterization.save` validates one."""
    payload = {'engine': 'fast-forward', 'topology': PARAMETERIZATION_TOPOLOGY,
               'options': {'constraints_threshold': 10000.0, 'temperature_k': 300.0,
                           'torsion_model': 'legacy', 'torsion_scale': 1.0},
               'ensemble': {'frames': 20001, 'trajectory': '2_mapping/mapped.xtc',
                            'source': 'the mapped AA frames'},
               'aa_reference': {'run_id': 'a54ac8f64710', 'reference_edition': 1,
                                'molecule_identity': 'cd' * 32, 'temperature_k': 300.0,
                                'production_ns': 10.0},
               'terms': {'bonds': 2, 'angles': 1, 'dihedrals': 1},
               'engine_default_source': 'ff_inter',
               'checks': {'dihedral-fit': {'rows': []}, 'bonded-cross-check': {'rows': []}}}
    payload.update(overrides)
    return payload


#: One DDM molecule's eleven beads, in nanometres, in the order the moleculetype lists them. These are the
#: coordinates a run's placement frame held -- the distances a viewer's distance-based bond guess was measured on.
DDM_PLACEMENT = ((-1.302, -1.022, 2.508), (-1.286, -1.023, 2.481), (-1.276, -1.046, 2.496),
                 (-1.288, -1.030, 2.495), (-1.277, -1.022, 2.456), (-1.264, -1.040, 2.439),
                 (-1.246, -1.043, 2.461), (-1.262, -1.035, 2.452), (-1.331, -1.099, 2.601),
                 (-1.330, -1.077, 2.567), (-1.313, -1.043, 2.544))


def gro_atom_line(residue_id, residue, name, serial, xyz) -> str:
    """One .gro atom line, in the format's fixed-width fields: 5, 5, 5, 5, then three 8.3f values."""
    return (f'{residue_id:5d}{str(residue)[:5]:<5}{str(name)[:5]:>5}{serial:5d}'
            + ''.join(f'{value:8.3f}' for value in xyz))



def ddm_moleculetype() -> str:
    """The detergent moleculetype, in the shape a run's file has -- including the sections a viewer ignores.

    One place for it, because three tests need the same model: the reader that parses it, the writer that puts its
    bonds into a PDB, and the panel that draws them all have to agree about what the molecule is. Each bead carries
    its own class, in the type's first letter and in the mass `bonded/generation.py` derives from that class, so the
    file states the three sizes a picture is drawn at.
    """
    atoms = '\n'.join(f'{index} {DDM_TYPES[DDM_CLASSES[name]]} 1 DDM {name} {index} 0 '
                      f'{DDM_MASSES[DDM_CLASSES[name]]}'
                      for index, name in enumerate(DDM_BEADS, 1))
    constraints = '\n'.join(f'{first} {second} 1 0.361013007037' for first, second in DDM_CONSTRAINTS)
    bonds = '\n'.join(f'{first} {second} 1 0.429374836245 5000' for first, second in DDM_BONDS)
    return ('; Automatic bonded draft\n[ moleculetype ]\nDDM 1\n\n'
            f'[ atoms ]\n{atoms}\n\n'
            f'[ constraints ]\n{constraints}\n\n'
            f'[ bonds ]\n{bonds}\n\n'
            '[ angles ]\n2 1 3 1 49.887304076 25\n2 1 11 1 146.614164146 25\n\n'
            '[ dihedrals ]\n2 5 7 6 1 5 10 1\n\n'
            '[ virtual_sitesn ]\n4 1 1 2 3\n\n'
            '[ exclusions ]\n4 1 2 3\n')


def automatic_mapping(structure, molecule_name):
    """Build a graph-local starting mapping for any supported molecule.

    Test-construction parser, not the production algorithm: the live automatic path is
    `mappings.suggestions.generate_baseline` -> `algorithms.generate`, which gates the document its
    own validator rejects. This helper keeps `schema.automatic_candidate`'s body verbatim
    (sugar-first, then the graph fallback) because fixtures need its ungated fallback output.

    The sugar-first fragment path runs when the structure matches a recognized
    hexopyranose; otherwise a connected-graph fallback groups heavy atoms into
    R/S/T beads sized by atomic count. Bead chemistry requires calibration
    regardless of which path runs.
    """
    if not isinstance(structure, dict) or not structure.get('atoms'):
        raise ValueError('automatic_candidate requires an explicit molecule structure')
    if not isinstance(molecule_name, str) or not molecule_name.strip():
        raise ValueError('automatic_candidate requires a molecule name')
    # Deferred imports keep this helper's callers free of a load-time cycle, and keep the sugar
    # layer and the one grouping patchable from a test.
    from dashboard.models import sugars as carbohydrates
    from dashboard.models.mappings import schema
    sugar = carbohydrates.candidate(structure, molecule_name)
    if sugar is not None:
        return sugar
    atoms_by_id = {a['id']: a for a in structure['atoms']}
    beads = []
    for i, atoms in enumerate(schema.fragment_groups(structure), 1):
        size = 'R' if len(atoms) >= 4 else ('S' if len(atoms) >= 3 else 'T')
        oxy = sum(atoms_by_id[a]['name'].upper().startswith('O') for a in atoms)
        bead_type = 'P1' if oxy >= 2 else ('P2' if oxy == 1 else 'C1')
        beads.append({'name': f'BEAD{i:02d}', 'size': size, 'type': ('' if size == 'R' else size) + bead_type,
                      'atoms': atoms})
    return {'name': f'{molecule_name} generic graph draft', 'beads': beads,
            'status': 'candidate-unvalidated', 'martini_version': '3',
            'source_structure': structure.get('source', ''),
            'algorithm': 'Generic connected graph fallback; no verified sugar template matched; bead chemistry '
                         'requires calibration'}


def saved_mapping(name='DDM'):
    """The saved-candidate shape the panel posts: the molecule's snapshot, exported by one mapper."""
    from dashboard.models.mappings.context import as_structure, build_context
    context = build_context(PROJECT_ROOT / 'molecules', 'DDM')
    candidate = automatic_mapping(as_structure(context), name)
    candidate.update(schema_version=3, molecule_id='DDM',
                     molecule_snapshot=copy.deepcopy(context['snapshot']))
    return candidate


def physical_mapping():
    """COG format fixture without virtual sites, for the basic FF mapper tests."""
    from dashboard.models import mappings
    generated = automatic_mapping(mappings.molecule(), 'DDM')
    return {'name': 'Physical COG format fixture',
            'beads': [b for b in generated['beads'] if not b.get('virtual_site')]}


def write_aa_fixture(root, molecule_id='Fixture', family='Swiss-Param'):
    """A minimal atomistic molecule: molecule.itp, molecule.gro and metadata.json under `<family>/<id>/`."""
    import json
    folder = root / family / molecule_id; folder.mkdir(parents=True)
    rows = ['[ moleculetype ]', 'LIG 1', '[ atoms ]',
            '1 CT 1 LIG C1 1 0 12.011', '2 CT 1 LIG C2 2 0 12.011',
            '3 CT 1 LIG C3 3 0 12.011', '4 CT 1 LIG C4 4 0 12.011',
            '5 HC 1 LIG H1 5 0 1.008', '[ bonds ]',
            '1 2 1 0.15 1000', '2 3 1 0.15 1000', '3 4 1 0.15 1000', '1 5 1 0.10 1000']
    (folder / 'molecule.itp').write_text('\n'.join(rows) + '\n')
    gro = ['Fixture', '5']
    for i, name in enumerate(('C1', 'C2', 'C3', 'C4', 'H1'), 1):
        gro.append(f'{1:5d}{"LIG":<5}{name:>5}{i:5d}{i * .1:8.3f}{0.:8.3f}{0.:8.3f}')
    (folder / 'molecule.gro').write_text('\n'.join(gro + ['1 1 1', '']))
    (folder / 'metadata.json').write_text(json.dumps({'name': molecule_id, 'molecule_type': 'LIG',
                                                      'net_charge': 0,
                                                      'force_field': 'charmm36-jul2022.ff',
                                                      'water_model': 'tip3p'}))
    return folder


def cg_fixture_run(root, positions, names=('B01', 'B02', 'B03', 'B04'), frames=3, residue='SUCR',
                   topology=None, run_dir=None, frame_ps=0.0):
    """A minimal CG consumer: its topology, its structure, and a trajectory at the given coordinates.

    `positions` are nanometres, the way a GROMACS trajectory carries them. MDAnalysis holds ångström, so the
    trajectory is written at ten times that: a reader that forgets the conversion is caught by the tests
    instead of passing on a round-tripped number that never changed unit. The structure is written by hand
    because a GRO line's fixed columns are part of what a reader has to parse.

    `frame_ps` is the time between frames the file states, in ps. It defaults to 0.0 -- every frame at t = 0, which is
    what a reader that only loads positions needs; a header read asks for the span, so it writes a real cadence.

    Returns `(run directory, trajectory path, structure path, topology path)`.
    """
    import MDAnalysis as mda
    import numpy as np
    run_dir = run_dir or root
    topology_dir = run_dir / 'stages/3_initial_CG'
    topology_dir.mkdir(parents=True, exist_ok=True)
    topology_path = topology_dir / f'{residue}_initial.itp'
    rows = [f'{index} {"TC4" if name == "VS" else "SP1r"} 1 {residue} {name} {index} 0 '
            f'{"0" if name == "VS" else "54"}' for index, name in enumerate(names, 1)]
    topology_path.write_text(topology or '[ moleculetype ]\n' + residue + ' 1\n\n[ atoms ]\n'
                             + '\n'.join(rows) + '\n')
    production = run_dir / 'stages/4_CG_sim/prod'
    production.mkdir(parents=True, exist_ok=True)
    structure = production / 'lig_CG.gro'
    lines = ['coarse-grained fixture', f'{len(names):5d}']
    for index, (name, xyz) in enumerate(zip(names, positions), 1):
        lines.append(f"{1:5d}{residue:<5}{name:>5}{index:5d}"
                     + ''.join(f'{value:8.3f}' for value in xyz))
    lines.append('   1.00000   1.00000   1.00000')
    structure.write_text('\n'.join(lines) + '\n')
    trajectory = production / 'lig_CG.xtc'
    universe = mda.Universe.empty(len(names), trajectory=True)
    universe.atoms.positions = np.asarray(positions, dtype=float) * 10.0
    with mda.Writer(str(trajectory), n_atoms=len(names)) as writer:
        for frame in range(frames):
            universe.trajectory.ts.time = frame * frame_ps
            writer.write(universe)
    return run_dir, trajectory, structure, topology_path


class QuietHandler(WSGIRequestHandler):
    """Suppress routine loopback HTTP request logging in browser tests."""
    def log_request(self, *args):
        pass


def publish_references(root):
    """A minimal `references/` tree under a scratch project root, shaped like the checkout's published set.

    Tests that build their own data root still verify Martini 3 inputs against it; this writes the same file names
    with small placeholder bodies (the real liquid/sugar files when a test reads their contents). It never copies the
    16 MB bead-type file: a test that needs its content can read it from `PROJECT_ROOT`.
    """
    root = Path(root)
    itps = root / 'references' / 'M3-Lipid-Parameters' / 'ITPs'
    itps.mkdir(parents=True, exist_ok=True)
    real = PROJECT_ROOT / 'references' / 'M3-Lipid-Parameters' / 'ITPs'
    names = sorted(path.name for path in real.glob('*.itp')) if real.is_dir() else [
        'martini_v3.0.0.itp', 'martini_v3.0.0_solvents_v1.itp', 'martini_v3.0.0_ions_v1.itp']
    for name in names:
        target = itps / name
        if target.exists():
            continue
        if name in ('martini_v3.0.0_solvents_v1.itp', 'martini_v3.0.0_ions_v1.itp',
                    'martini_v3.0.0_ffbonded_v2.itp') and (real / name).is_file():
            target.write_text((real / name).read_text())
        else:
            target.write_text(f'; placeholder {name}\n')
    (itps / 'README.md').write_text('readme\n')
    (root / 'references' / 'M3-Lipid-Parameters' / 'LICENSE.txt').write_text('Apache-2.0\n')
    for name in ('martini_v3.0.0_sugars_v2.itp', 'martini_v3.0.0_sugars_v2.source.json'):
        target = root / 'references' / name
        source = PROJECT_ROOT / 'references' / name
        if not target.exists():
            target.write_text(source.read_text() if source.is_file() else ('; sugars\n' if name.endswith('.itp') else '{}'))


def fast_forward_source(*parts):
    """Return a Fast_Forward Python source file, or None when the vendor tree is unprovisioned."""
    candidate = FAST_FORWARD_ROOT.joinpath(*parts)
    return candidate if candidate.is_file() else None
