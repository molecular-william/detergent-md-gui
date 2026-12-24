"""The molecule tree and prepared run the pdc tests share.

Thirteen files carried their own `molecule_tree`, thirteen their own `prepared`, and the bodies had already drifted:
`aggregation_number` was 4 in some files and 8 in others, the seed 20260930 in one and 20261014 in another. The
duplication was not only reader effort -- a change to the defaults was a nine-file edit, and the files disagreed.

What stays per file is what a file *means*: the settings it varies and the directory it wants back. A file writes

    def prepared(tmp_path, **settings):
        return prepared_run(tmp_path, settings={'assessment_ns': 100} | settings)

and the construction -- the tree, the template, the run directory, `pdc.prepare` -- lives here once.

`template` is an argument rather than a constant because five distinct template bodies are in use across the block;
a single default would silently change what four of them build. The files that share the common body use
`TEMPLATE`; a file with a different one passes it.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
from dashboard.execution import run_scripts
from detergent_pdc.execution.adapters import pdc

from tests.harness import conformation_fixtures
from tests.harness.support import DDM_BONDS, DDM_CLASSES, PROJECT_ROOT, publish_references

#: The repository's own scripts: a stage runs one of these from its directory, and the manifest records it by path.
SCRIPTS = Path(pdc.__file__).resolve().parents[1] / 'scripts'

#: The template eight of the pdc test files use. A file with a different one passes its own to `molecule_tree`.
TEMPLATE = {
    'name': 'DDM',
    'residue': 'DDM',
    'coordinates': 'results/MMFF/lig1.pdb',
    'topology': 'results/MMFF/lig1.itp',
    'beads': [{'name': 'DDM', 'type': 'registered-template'}],
}
PROTEIN = 'molecules/Swiss-Param/DDM/protein.pdb'
TEMPLATE_PATH = 'molecules/Swiss-Param/DDM/micelle_template.json'
#: What every pdc test prepared with, before the file says what it is varying. The chain settings are explicit here
#: rather than left to the adapter's defaults: most pdc files read the assessment, extension or back-map half, and a
#: fixture whose meaning is "a prepared run" must not silently lose half its questions when a default moves. A file
#: that tests the short chain states `remove_out_of_micelle: False` (or `backmap: False`) itself.
DEFAULT_SETTINGS = {'seed': 20260930, 'aggregation_number': 8,
                    'remove_out_of_micelle': True, 'backmap': True}

PDB_LINE = 'HETATM    1  C1  DDM A   1       0.000   0.000   0.000\n'
ITP_LINE = '[ moleculetype ]\nDDM             1\n'
PROTEIN_LINE = 'ATOM      1  CA  ALA A   1       0.000   0.000   0.000\n'


def molecule_tree(tmp_path: Path, template: dict | None = None, protein_text: str | None = None) -> Path:
    """A molecule directory shaped like the ones the catalogue lists, under the test's own root.

    `protein_text` because some files build a protein that states chains or remarks: the construction is shared, the
    structure a file is about is its own.
    """
    molecule = tmp_path / 'molecules' / 'Swiss-Param' / 'DDM'
    (molecule / 'results' / 'MMFF').mkdir(parents=True, exist_ok=True)
    (molecule / 'results' / 'MMFF' / 'lig1.pdb').write_text(PDB_LINE)
    (molecule / 'results' / 'MMFF' / 'lig1.itp').write_text(ITP_LINE)
    (molecule / 'micelle_template.json').write_text(json.dumps(TEMPLATE if template is None else template))
    (molecule / 'protein.pdb').write_text(PROTEIN_LINE if protein_text is None else protein_text)
    publish_references(tmp_path)
    return tmp_path


def prepared_run(tmp_path: Path, *, settings: dict | None = None,
                 protein: str = PROTEIN, template: str = TEMPLATE_PATH,
                 protein_text: str | None = None, project_root: Path | None = None,
                 directory: str = 'run') -> Path:
    """A prepared pdc run under `tmp_path`, returned as its run directory."""
    root = molecule_tree(tmp_path, protein_text=protein_text) if project_root is None else project_root
    numbers = {**DEFAULT_SETTINGS, **(settings or {})}
    run = tmp_path / directory
    run.mkdir(parents=True, exist_ok=True)
    pdc.prepare(run, protein=protein, template=template, settings=numbers, project_root=root)
    return run


def stage_dir(run: Path, stage_name: str) -> Path:
    """The directory a named stage runs in, resolved through the protocol rather than by counting positions."""
    return run / pdc.STAGES_DIRECTORY / Path(pdc.stage_by_name(stage_name).relative).parent


def script_of(stage_name: str) -> Path:
    """The repository script a stage runs."""
    return run_scripts.code_path(pdc.stage_by_name(stage_name).script, root=PROJECT_ROOT)


def mdp_numbers(path):
    """The `key = value` pairs of one MDP, keys lowercased and underscores folded to hyphens."""
    numbers = {}
    for raw in Path(path).read_text().splitlines():
        line = raw.split(';', 1)[0].strip()
        if '=' in line:
            name, value = (part.strip() for part in line.split('=', 1))
            numbers[name.lower().replace('_', '-')] = value
    return numbers


def distance_to_axis(sites, axis, origin=(0.0, 0.0, 0.0)):
    """Each site's radial distance from the cylinder's axis: the line through `origin` along `axis`."""
    sites = np.asarray(sites, dtype=float)
    axis = np.asarray(axis, dtype=float)
    relative = sites - np.asarray(origin, dtype=float)
    axial = relative @ axis
    return np.linalg.norm(relative - np.outer(axial, axis), axis=1)


def inputs_dir(run: Path) -> Path:
    """The run's generated data, `inputs/` beside `stages/`."""
    return run / pdc.INPUTS_DIRECTORY


def settings_of(run: Path) -> dict:
    """The run's own decisions, from the file every stage reads them from."""
    return json.loads((inputs_dir(run) / pdc.SETTINGS_NAME).read_text())


#: The files `pdc_system.sh` copies out of `inputs/` before the build reads them.
SYSTEM_STAGE_FILES = (pdc.SETTINGS_NAME, pdc.DETERGENT_TOPOLOGY, pdc.DETERGENT_GEOMETRY, 'system_EMPTY.top',
                      'protein.pdb')


def system_stage(run: Path) -> Path:
    """The system stage's directory as its shared script leaves it, so the build can be called without the shell.

    `prepare` writes generated data into `inputs/`; the stage copies what it reads into its own directory when it
    starts, exactly as `pdc_system.sh` does. A test that calls `pdc_build.build` directly does the same here.
    """
    stage = stage_dir(run, 'System preparation')
    for name in SYSTEM_STAGE_FILES:
        source = inputs_dir(run) / name
        if source.is_file():
            shutil.copy2(source, stage / name)
    if not (stage / 'protein.pdb').is_file():
        settings = settings_of(run)
        value = str(settings.get('protein') or '')
        if value:
            path = Path(value) if Path(value).is_absolute() else Path(settings['project_root']) / value
            shutil.copy2(path, stage / 'protein.pdb')
    return stage



def run_script(script: Path, cwd: Path, *, environment: dict | None = None, timeout: int = 60):
    """Run a repository stage script under a stand-in `gmx` that records its argv and does nothing else.

    The scripts branch on `MDRUN_CONTINUE` before they call any tool, so a test of that branch needs no GROMACS: a
    `gmx` shim on PATH writes each call to `GMX_TRACE` and exits 0, and the script's own `set -x` trace is the
    record. `PROJECT_ROOT` is exported because the executor does: without it the script asks a Python import for it.
    """
    shims = cwd / 'shims'
    shims.mkdir(exist_ok=True)
    gmx = shims / 'gmx'
    gmx.write_text('#!/bin/bash\nprintf "%s\\n" "$*" >> "$GMX_TRACE"\n')
    gmx.chmod(0o755)
    trace = cwd / 'gmx.trace'
    env = {'PATH': f'{shims}:{Path(sys.executable).parent}:/usr/bin:/bin', 'PYTHON': sys.executable,
           'PROJECT_ROOT': str(PROJECT_ROOT), 'PYTHONPATH': str(PROJECT_ROOT), 'GMX_TRACE': str(trace),
           **(environment or {})}
    return subprocess.run(['bash', str(script)], cwd=cwd, capture_output=True, text=True, timeout=timeout, env=env)


def gro_line(residue_id, residue, name, serial, xyz) -> str:
    """One fixed-width `gro` atom line: nm, three decimals, the columns GROMACS actually reads."""
    return (f'{residue_id:5d}{residue:5s}{name:5s}{serial:5d}'
            f'{xyz[0]:8.3f}{xyz[1]:8.3f}{xyz[2]:8.3f}')


def write_gro(path: Path, atoms, box=(8.0, 8.0, 8.0)) -> Path:
    """A `gro` file a stage can read back: title, count, atoms, box."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ['a system written by a test', str(len(atoms))]
    lines += [gro_line(residue_id, residue, name, index, xyz)
              for index, (residue_id, residue, name, xyz) in enumerate(atoms, 1)]
    lines.append(''.join(f'{length:9.5f}' for length in box))
    path.write_text('\n'.join(lines) + '\n')
    return path


def write_cg_pdb(path: Path, atoms) -> Path:
    """The CG structure as martinize2 writes it (`-x`): `ATOM` records in Angstroms, the stage reads them back."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [f'ATOM  {index:5d} {name:^4s} {residue:>3s} A{residue_id:4d}    '
             f'{xyz[0] * 10.0:8.3f}{xyz[1] * 10.0:8.3f}{xyz[2] * 10.0:8.3f}  1.00  0.00'
             for index, (residue_id, residue, name, xyz) in enumerate(atoms, 1)]
    path.write_text('\n'.join(lines) + '\nEND\n')
    return path


def library_mapping() -> dict:
    """The fixture source run's own eleven beads, as the mapping editor exports a saved mapping.

    The library is matched bead for bead against the mapping's derived model, so a run that uses the fixture's
    library must derive the same bead names in the same order. The virtual sites and the connectivity are the
    fixture's own, which is what makes the derivation and the trajectory the same molecule.
    """
    parents = dict(conformation_fixtures.VIRTUAL_SITES)
    beads = []
    for index, (name, kind, _position) in enumerate(conformation_fixtures.BEADS, start=1):
        bead = {'name': name, 'type': kind, 'size': DDM_CLASSES[name],
                'atoms': [] if index in parents else [index]}
        if index in parents:
            bead['virtual_site'] = {'function': 1, 'parents': [conformation_fixtures.BEADS[parent - 1][0]
                                                               for parent in parents[index]]}
        beads.append(bead)
    names = [name for name, _kind, _position in conformation_fixtures.BEADS]
    return {'schema_version': 3, 'molecule_id': 'DDM', 'name': "the fixture run's own eleven beads",
            'martini_version': 3, 'beads': beads,
            'connections': [[names[first - 1], names[second - 1]] for first, second in DDM_BONDS]}


def mapping_candidate(dashboard, molecule_id: str = 'DDM', name: str = 'mapping_candidate_fixture.json',
                     beads=None, connections=None) -> str:
    """A saved candidate in the workspace's own mapping store, named the way the panel offers one.

    `connections` is the mapping's bond list over the physical bead names, or None for this default molecule's own;
    an explicit empty list is a mapping that states no connectivity at all, which a reader has to refuse rather than
    guess a free end from.
    """
    directory = dashboard.paths.mapping_drafts
    directory.mkdir(parents=True, exist_ok=True)
    (directory / name).write_text(json.dumps({
        'schema_version': 3, 'molecule_id': molecule_id, 'name': 'a test detergent mapping',
        'beads': beads if beads is not None else [
            {'name': 'TAIL1', 'type': 'C1', 'size': 'R', 'atoms': [1]},
            {'name': 'TAIL2', 'type': 'C1', 'size': 'R', 'atoms': [2]},
            {'name': 'S1A', 'type': 'SP1r', 'size': 'S', 'atoms': [3]},
            {'name': 'S1VS', 'type': 'TC4', 'size': 'T', 'atoms': [],
             'virtual_site': {'function': 1, 'parents': ['TAIL2', 'S1A']}},
        ],
        'connections': ([['TAIL1', 'TAIL2'], ['TAIL2', 'S1A']] if connections is None else connections),
        'provenance': {'origin': 'manual', 'algorithm': None, 'references': []},
        'status': 'candidate-unvalidated', 'martini_version': '3'}))
    return name


def atom_rows(text: str) -> list[list[str]]:
    """The `[ atoms ]` rows: the lines a reader of a topology means when it says "the atoms"."""
    section, rows = '', []
    for line in text.splitlines():
        content = line.split(';', 1)[0].strip()
        if content.startswith('[') and content.endswith(']'):
            section = content[1:-1].strip().lower()
        elif content and section == 'atoms':
            rows.append(content.split())
    return rows


def candidate_file(tmp_path: Path) -> Path:
    """A saved mapping candidate over the real DDM, two beads, shaped like the editor's export."""
    path = tmp_path / 'ddm_mapping.json'
    path.write_text(json.dumps({
        'schema_version': 3, 'molecule_id': 'DDM', 'name': 'two beads over the real DDM', 'martini_version': 3,
        'beads': [{'name': 'TAIL1', 'type': 'C1', 'atoms': [1, 2, 3, 4]},
                  {'name': 'HEAD', 'type': 'SN6', 'atoms': [5, 6, 7, 8]}],
        'connections': [['TAIL1', 'HEAD']]}))
    return path
