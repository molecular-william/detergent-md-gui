"""The system view: what the panel renders, written from the coordinates so the picture cannot disagree with it.

Water and ions are excluded by default. They dominate the atom count, and the point of this view is the protein and
the detergent belt around it; a viewer handed every bead shows a box of water with no visible aggregate.

The element is a stand-in rather than a chemistry claim, because a coarse-grained bead has no element: the size class
lives in a mapping or a topology, and this writer reads it from the moleculetype it is handed and writes the element
that class is drawn with (`SIZE_ELEMENTS`). A viewer handed only a stand-in draws a ranking of sizes -- carbon and
nitrogen are nearly equal -- while Martini 3's classes are R 0.264 / S 0.230 / T 0.191 nm, so the column carries the
class and the radii come out in the model's proportion (`models/compositions/topology.py`'s `render_pdb` and
`ngl-beads.js` are the other two ends of that one convention). A bead whose class the model does not state -- a
protein bead, a bead the moleculetype does not name, or any bead when there is no topology at all -- keeps the neutral
`C` stand-in, which is the model's R: an unstated class is not a smaller one.

Two things the file has to say truthfully, both measured against what a reader saw:

* **one residue per molecule.** Writing six detergents as residue 1 of one chain tells a viewer the system holds one
  molecule, which is both a false picture and the thing that stops it drawing the micelle as molecules.
* **the model's own bonds.** A viewer that is handed no bond information guesses bonds from interatomic distances --
  NGL's `inferBonds` defaults to `'all'` -- and a coarse-grained bead written with a stand-in element puts head beads
  within its guess of tail beads: a placement frame's 60 bonds were drawn as 90, head-to-tail contacts among them.
  The moleculetype's `[ bonds ]` and `[ constraints ]` are now written as CONECT records, replicated per molecule.
  A ring held by constraints is Martini practice and a viewer draws a constraint as a bond, so both sections are the
  model as far as a picture is concerned.

Two columns carry what a bead's chemistry cannot, and each is a code the file's own REMARKs explain. The element
column is the size class (`SIZE_ELEMENTS`), which a viewer turns into the model's radius. The b-factor column is the
Martini 3 *polarity family* (`BEAD_FAMILIES`), which a viewer turns into the bead's colour: a representation colours
from one column, not from a per-atom colour, and the family is the one thing a bead's size cannot say -- two beads of
one class can be a polar sugar head and an apolar tail. Both are read from the same place, the moleculetype's type
column, and `ngl-beads.js` holds the viewer's end of the same two tables.
"""
import json
import math
import re
from pathlib import Path

from ... import itp

PROTEIN_RESIDUE = 'PRO'
DETERGENT_RESIDUE = 'DET'
#: The chain letter a bead gets when the run's own mapping does not place it in a fragment. The chain is unreserved
#: in a file of ours -- the residue number already tells two molecules apart -- so a file that states no fragments
#: keeps the letter every earlier file carried.
CHAIN_UNSTATED = 'A'
#: Where a bead's fragment letter is read from, named in the file so the claim can be checked against the run.
SUBUNIT_SOURCE = 'stages/2_mapping/model.json'
WATER_RESIDUES = ('W', 'SW', 'PW', 'NA', 'CL', 'ION')
#: The stand-in element each size class' beads are written with. `models/compositions/topology.py` chooses the same
#: three, whose van der Waals radii divide by one factor into 0.264 / 0.230 / 0.191 nm, so one radius scale serves
#: every class and a viewer's per-element radii are the model's proportion.
SIZE_ELEMENTS = {'R': 'C', 'S': 'N', 'T': 'H'}
#: What a bead whose class is not resolved is written with: the R stand-in, because an unstated class is not a
#: smaller one and this is the shell the pictures were drawn with before any class was stated.
BEAD_ELEMENT = SIZE_ELEMENTS['R']
#: The sections of a moleculetype that make up what a viewer draws as bonds. `[ angles ]`, `[ dihedrals ]`,
#: `[ virtual_sitesn ]` and `[ exclusions ]` are not bonds and must not become any.
BONDED_SECTIONS = ('bonds', 'constraints')


def read_gro(path):
    """The atoms of a GROMACS .gro: one `{'residue_id', 'residue', 'name', 'position'}` per bead, in nanometres.

    The residue *number* comes back as well as the name, because a system with eight detergents has eight residues
    all called `DDM` and the criterion has to tell them apart.

    A parser rather than a dependency: the viewer route should not import a trajectory library to draw a system, and
    the format is fixed-width and trivial to read.
    """
    return read_gro_text(Path(path).read_text(), source=str(path))


def read_gro_text(text, *, source='<text>', check_numbering=False, finite_box=False):
    """`read_gro` over text already read, with the two optional checks its other callers need.

    `check_numbering` refuses a position that is nonfinite or an atom serial that does not match its row.
    `finite_box` requires the single-frame atom count and a three- or nine-value finite box, and skips the
    truncated-line and residue-number checks -- the historical `molecules/aa._gro` reading, which never made them.
    `source` names the file in a message; with these flags the message is the one that reading produced.
    """
    lines = text.splitlines()
    if len(lines) < 2:
        raise ValueError(f'{source} is not a .gro file')
    try:
        count = int(lines[1].strip())
    except ValueError as exc:
        if finite_box:
            raise
        raise ValueError(f'{source} does not state an atom count on its second line') from exc
    if finite_box:
        if count < 1 or len(lines) != count + 3:
            raise ValueError(f'{source}: invalid atom count or missing box')
        box = [float(value) for value in lines[-1].split()]
        if len(box) not in (3, 9) or not all(math.isfinite(value) for value in box):
            raise ValueError(f'{source}: invalid box')
    atoms = []
    body = lines[2:2 + count]
    if len(body) != count:
        raise ValueError(f'{source} declares {count} atoms and holds {len(body)}')
    for index, line in enumerate(body, 1):
        if len(line) < 44 and not finite_box:
            raise ValueError(f'{source} has a truncated atom line: {line!r}')
        try:
            residue_id = int(line[0:5])
        except ValueError as exc:
            if not finite_box:
                raise ValueError(f'{source} has an unreadable residue number: {line!r}') from exc
            residue_id = None
        position = [float(line[20:28]), float(line[28:36]), float(line[36:44])]
        if check_numbering and (not all(math.isfinite(value) for value in position)
                                or int(line[15:20]) != index):
            raise ValueError(f'{source}: invalid coordinates or atom numbering')
        atoms.append({'residue_id': residue_id, 'residue': line[5:10].strip(), 'name': line[10:15].strip(),
                      'position': position})
    return atoms


def read_gro_box(path) -> list[float]:
    """A .gro's box vector, so a structure written from another one can keep its own box."""
    lines = Path(path).read_text().splitlines()
    if not lines:
        raise ValueError(f'{path} is not a .gro file')
    try:
        return [float(value) for value in lines[-1].split()]
    except ValueError as exc:
        raise ValueError(f'{path} has an unreadable box line: {lines[-1]!r}') from exc


def size_class(bead_type) -> str:
    """The Martini 3 size class a bead type names: an `S` or `T` first letter, else R.

    Martini 3 spells the class in the type: `SP1r`, `SN6`, `ST2` are small, `TC4`, `TN2` tiny, and a regular bead's
    type carries no prefix at all (`C1`, `P1`). `models/molecules/draft.py` reconciles a mapping's stated size with
    its bead type by that same letter, so this is the repository's own reading of the column rather than a second
    convention; the saved DDM mapping's types (`SP1r`, `SN6`, `SP4r`, `TC4`, `C1`) come back as the R/S/T it states
    for them. A type that is empty or names neither letter states no class and is read as R -- the class whose
    stand-in element an unstated class is written with anyway -- rather than guessed at from a chemical letter.
    """
    letter = str(bead_type or '').strip()[:1].upper()
    return letter if letter in ('S', 'T') else 'R'


def bead_element(bead_type) -> str:
    """The stand-in element a bead of this type is written with, chosen from the class its type names."""
    return SIZE_ELEMENTS[size_class(bead_type)]


def atom_element(name) -> str:
    """The element an all-atom record states for an atom, read from the atom's own name.

    An all-atom topology names its atoms by element and position (`C`, `C1`, `O2`, `CL`), so the name is the one
    column a PDB's element field can be filled from without a chemistry guess. Two-letter symbols are the halogens
    this repository's ligands carry; everything else is its first letter, which is how the mapping context reads the
    same names.
    """
    token = ''.join(character for character in str(name or '') if character.isalpha()).upper()
    if token[:2] in ('CL', 'BR'):
        return token[:2].title()
    return token[:1] or BEAD_ELEMENT


#: Martini 3's polarity families, in the order the code written into the file's b-factor column numbers them. A
#: bead's *type* states its family the way it states its size class: `SP1r` is small *and* polar, `TC4` tiny *and*
#: apolar, `Q5` charged, `N...` nonpolar. Code 0 is not a family -- it is a bead whose type states none of the four,
#: such as a Martini 2 protein type (`BB`) or every bead when there is no topology at all. Putting it at zero means
#: a file that carries no family column reads as unstated rather than as whichever family came first.
BEAD_FAMILIES = ('unstated', 'C', 'N', 'P', 'Q')
FAMILY_UNSTATED = BEAD_FAMILIES[0]


def bead_family(bead_type) -> str:
    """The Martini 3 polarity family a bead type names, or `unstated` when it names none.

    It is read the way `size_class` reads the class and from the same column: the first letter after a one-letter
    `S`/`T` class prefix, if that letter is one of `Q`/`P`/`N`/`C`. A type that is empty, or that leads with
    anything else (`W` water, `I` an ion, a Martini 2 protein type such as `BB`), states no family and is reported
    as such rather than being guessed into an apolar bead.
    """
    code = str(bead_type or '').strip().upper()
    rest = code[1:] if code[:1] in ('S', 'T') else code
    family = rest[:1]
    return family if family in BEAD_FAMILIES[1:] else FAMILY_UNSTATED


def bead_families(topology: dict | None) -> dict[str, str]:
    """The family each bead a moleculetype names belongs to, by bead name -- the same identity bonds are matched by."""
    if not topology:
        return {}
    types = list(topology.get('types') or [''] * len(topology['atoms']))
    return {str(name).strip().upper(): bead_family(bead_type)
            for name, bead_type in zip(topology['atoms'], types)}


def bead_elements(topology: dict | None) -> dict[str, str]:
    """The element each bead a moleculetype names is written with, by bead name.

    The class belongs to the bead the model declares, so it is looked up by name -- the same identity the bonds are
    matched by -- and a moleculetype that states no type column yields the R stand-in for every bead rather than a
    class nothing stated.
    """
    if not topology:
        return {}
    types = list(topology.get('types') or [''] * len(topology['atoms']))
    return {str(name).strip().upper(): bead_element(bead_type)
            for name, bead_type in zip(topology['atoms'], types)}


def read_moleculetype(path) -> dict:
    """The beads and the bonded terms a GROMACS moleculetype declares, as the model a picture is drawn from.

    The picture is only as honest as the model it was handed, so the model is read rather than inferred: `[ atoms ]`
    gives the bead order a structure of this molecule follows, and `[ bonds ]` + `[ constraints ]` give the bonds a
    viewer should draw. Fields after an atom's name are not read -- the name is the one column a structure and a
    topology can be checked against each other by. The file's directory is what a quoted include resolves against,
    because the file itself may be the run's one-line shim over the molecule it simulated.
    """
    path = Path(path)
    return read_moleculetype_text(path.read_text(), source=str(path), base=path.parent)


#: A topology line that includes another file, as GROMACS spells it: one quoted path and nothing else.
INCLUDE = re.compile(r'#include\s+"([^"\\]+)"\s*')
#: The section header that says a text states its own beads, which a followed include would merge a second set into.
ATOMS_SECTION = re.compile(r'\[\s*atoms\s*\]', re.IGNORECASE)


def _included_path(argument, base):
    """The file one quoted `#include "…"` names, resolved the way GROMACS resolves it.

    A relative include belongs to the including file's directory, `base`. An absolute one is the ordinary case here
    rather than a fault: an all-atom run's own `common/molecule/molecule.itp` is written by `aa.prepare_run` to point
    at the molecule stored in its folder, which the run reads in place instead of carrying a copy.

    What is refused is the two ways such a line could name a file that is not the run's own: a path that climbs with
    `..`, and a symlink. Both are refused with a sentence rather than a guess, because a topology read from the wrong
    file draws bonds nothing declares.
    """
    relative = Path(argument)
    if '..' in relative.parts:
        raise ValueError(f'topology include {argument!r} climbs with "..": an include names a file, not a way out')
    target = relative if relative.is_absolute() else Path(base) / relative
    if target.is_symlink():
        raise ValueError(f'topology include {argument!r} is a symlink; a topology is read where it is written')
    if not target.is_file():
        raise ValueError(f'topology include {argument!r} is not a file: there is nothing to read')
    return target


def _with_include_followed(text, base, source):
    """`(text, source)` with one quoted `#include "…"` replaced by that file's own text, or unchanged.

    Only a text that declares no `[ atoms ]` of its own is followed: that is the shim `aa.prepare_run` writes for a
    run's `common/molecule/molecule.itp`, and following it is what turns those 71 bytes into the moleculetype the run
    simulated -- without it the reader finds no atoms, and a series of that run draws no bonds at all. A text that
    already states its atoms is the moleculetype itself, and an include inside it names a force field or a library,
    which splicing in would merge another molecule's beads.

    A followed include becomes the `source` of the model, so the file's own REMARK and any refusal name the topology
    the beads and bonds were read from rather than the shim that pointed at it.

    `base` is `None` for text a caller derived and has no file for; there is no directory to resolve against, so
    nothing is followed and the include stays what it always was -- a line the parser skips.
    """
    if base is None or ATOMS_SECTION.search(text):
        return text, source
    lines = str(text).splitlines()
    for index, line in enumerate(lines):
        found = INCLUDE.fullmatch(line.split(';', 1)[0].strip())
        if not found:
            continue
        target = _included_path(found.group(1), base)
        try:
            inner = target.read_text()
        except OSError as error:
            raise ValueError(f'{source} includes {found.group(1)!r}, which could not be read: {error}') from error
        return '\n'.join([*lines[:index], inner, *lines[index + 1:]]), str(target)
    return text, source


def read_moleculetype_text(text: str, *, source: str = '<text>', defines=(), base=None) -> dict:
    """One moleculetype read out of text, for a caller that derived it and has no file to point at.

    The system preview derives a detergent's topology from its mapping and can draw it in the same request:
    this module's own reader is the one place that knows what a moleculetype's bonds are, so the derivation's text is
    read through it rather than through a second parser (or a scratch file written only to be read back). `source`
    is what the caller's record calls the file this model came from -- the name the run writes it under -- and it
    travels into the returned record, and from there into the PDB's own REMARK, so the picture keeps saying where
    its bonds came from.

    `base` is the directory a quoted `#include "…"` resolves against, when the text came out of a file: one level is
    followed and no more (`_with_include_followed`), and a followed include replaces `source`, so the record names the
    file whose atoms and bonds were read rather than the shim that pointed at it. A caller that derived the text
    states none, because there is no directory it belongs in.

    Two columns of an `[ atoms ]` row are read: the bead's *name*, which is the one column a structure and a
    topology can be checked against each other by, and its *type*, which is where a Martini 3 bead's size class is
    spelled (`size_class`). The rest -- residue number, charge, mass -- say nothing this writer draws.
    """
    text, source = _with_include_followed(text, base, source)
    atoms, types, pairs = [], [], {section: [] for section in BONDED_SECTIONS}
    elastic = []
    section = None
    rubber_band = False
    raw_lines = str(text).splitlines()
    # A moleculetype is preprocessed by grompp: martinize2 writes one bond family under `#ifdef FLEXIBLE` and the
    # other under `#ifndef FLEXIBLE`, and a reader that strips the `#` lines draws both. This run defines no
    # `FLEXIBLE` (`mdout.mdp`: `define =`), so the active topology is the `#ifndef` branch alone -- the number of
    # bonds a simulation actually had, not the sum of two alternatives. Comment-only lines travel with the active
    # branch because martinize2 writes each interaction family under its own `; heading`, and the elastic network's
    # heading is now what identifies its bonds at whatever force constant the run chose.
    for number, content in itp.active_lines(text, defines, comments=True):
        if content.startswith(';'):
            if section == 'bonds':
                rubber_band = content[1:].strip().lower() == 'rubber band'
            continue
        if content.startswith('['):
            section = content.strip('[]').strip().lower()
            rubber_band = False
            continue
        fields = content.split()
        line = raw_lines[number - 1]
        if section == 'atoms':
            if len(fields) < 5:
                raise ValueError(f'{source} has an atom line without a bead name: {line!r}')
            atoms.append(fields[4])
            types.append(fields[1])
        elif section in pairs:
            if len(fields) < 2:
                raise ValueError(f'{source} has a {section} line without a pair: {line!r}')
            try:
                first, second = int(fields[0]), int(fields[1])
            except ValueError as exc:
                raise ValueError(f'{source} has an unreadable {section} pair: {line!r}') from exc
            # martinize2's `-elastic` network is a restraint that keeps the fold, not a chemical bond. The viewer's
            # job is the molecule's own connectivity, so those pairs are recorded separately and never drawn. The
            # `; Rubber band` group heading identifies them at any force constant; a topology with no heading is
            # still read the old way, where 1,000-force BB-BB pairs were the elastic ones.
            if section == 'bonds' and 0 < first <= len(atoms) and 0 < second <= len(atoms):
                is_elastic = rubber_band
                if (not is_elastic and len(fields) >= 5
                        and str(atoms[first - 1]).upper() == 'BB'
                        and str(atoms[second - 1]).upper() == 'BB'):
                    try:
                        force = float(fields[4])
                    except ValueError:
                        force = None
                    is_elastic = force is not None and abs(force - 1000.0) < 1e-6
                if is_elastic:
                    elastic.append((first, second))
                    continue
            pairs[section].append((first, second))
    if not atoms:
        raise ValueError(f'{source} declares no atoms: there is no molecule to draw bonds for')
    return {'atoms': atoms, 'types': types, 'bonds': pairs['bonds'], 'constraints': pairs['constraints'],
            'elastic': elastic, 'path': str(source)}


def topology_residue(atoms, topology: dict | None, fallback: str) -> str:
    """The residue name a moleculetype describes, as this structure spells it.

    The molecule a run's topology belongs to is the one whose beads are the moleculetype's `[ atoms ]`, in order --
    not whichever residue the file happens to write first. Measured on a run's own `4_CG_sim/md.gro` (now `CG_prod.gro`): the first
    bead is solvent, and naming the molecule after it would leave the solute drawn with no bonds in the one picture
    a reader most wants. `fallback` is the answer when the topology describes nothing here, which is the case the
    caller reports rather than bonds for.
    """
    if topology is None:
        return fallback
    names = list(topology['atoms'])
    for key in dict.fromkeys((atom['residue'], atom['residue_id']) for atom in atoms):
        beads = [atom for atom in atoms if (atom['residue'], atom['residue_id']) == key]
        if [str(bead['name']) for bead in beads] == names:
            return str(key[0])
    return fallback


def read_subunits(run_dir) -> dict[str, str]:
    """The fragments the run's own mapping states, as `{bead name: letter}` -- `{}` when it states none.

    Read from `2_mapping/model.json`, the document the panel takes its bead sizes from and the one that says which
    beads make up which ring, so a fragment means the same thing in a file, in the record and on screen.
    `export_name` is what the moleculetype and the trajectory call the bead, so the join needs no guessing. A run
    whose mapping is missing or unreadable has no fragments to offer, which is a state and not an error: a picture
    of it is written the way every picture was written before fragments existed.
    """
    for relative in ('2_mapping/model.json', 'stages/2_mapping/model.json'):
        path = Path(run_dir) / relative
        if not path.is_file():
            continue
        try:
            document = json.loads(path.read_text())
        except (OSError, ValueError):
            return {}
        beads = {}
        for bead in document.get('beads') or []:
            name = str(bead.get('export_name') or bead.get('name') or '').strip().upper()
            letter = str(bead.get('letter') or '').strip().upper()
            if name and letter:
                beads[name] = letter
        return beads
    return {}


def _detergent_residue(atoms, topology, protein_topologies):
    """The residue the detergent beads carry: the first bead after the protein chains' leading atoms.

    A protein-detergent trajectory puts the protein first and the detergent next, so when the protein's moleculetypes
    say how many leading atoms it owns, the next atom's residue is the detergent. That is also the answer for a
    detergent whose bead count does not match its moleculetype -- it is still the detergent, and must not be read
    as protein merely because no topology describes it. Without protein topologies it is the moleculetype's own
    residue, found in the coordinates as before.
    """
    protein_atoms = sum(len(protein['atoms']) for protein in protein_topologies or ())
    if protein_topologies and protein_atoms < len(atoms):
        return str(atoms[protein_atoms]['residue'])
    return topology_residue(atoms, topology, str(atoms[0]['residue']))


def structure_pdb(path, *, topology: dict | None = None, title: str | None = None, subunits=None,
                  protein_topologies=None, atomistic=False) -> str:
    """A run's own structure file as a PDB, with the model's own bonds where a topology is given.

    `subunits` is `read_subunits(run_dir)` when the caller has it: it puts each bead's fragment in the chain
    column, so the single structure and a frame series of the same run name their rings the same way.

    A `.gro` carries coordinates and no bond records, and this repository's vendored viewer infers none from a
    `.gro` whatever `inferBonds` says -- so a coarse-grained run's mapped model, drawn straight from its stage
    file, comes out as beads with no connectivity at all, while the run's own moleculetype states exactly which
    beads are bonded. That moleculetype's `[ bonds ]` and `[ constraints ]` are written here through `system_pdb`,
    the same writer the complex system view uses, with the molecule it describes -- found by its beads, not by
    whichever residue the file lists first -- treated as the one it bonds.

    A `.pdb` is refused rather than rewritten: it already carries, or declines, its own records and the artifact
    route serves it, so a second writer for the same bytes would be a second source of truth. And a structure whose
    beads are not the moleculetype's is left unbonded with the reason in a REMARK -- never with a bond the model
    does not state.
    """
    path = Path(path)
    if path.suffix.lower() != '.gro':
        raise ValueError(f'{path} is not a .gro: this writer adds the bonds a .gro cannot carry, and a .pdb '
                         'already states its own records')
    atoms = read_gro(path)
    if not atoms:
        raise ValueError(f'{path} holds no atoms')
    return system_pdb(atoms, subunits=subunits, protein_topologies=protein_topologies,
                      detergent_residue=_detergent_residue(atoms, topology, protein_topologies),
                      topology=topology, title=title or f'{path.name} - a run structure', atomistic=atomistic)


def is_solvent(atom) -> bool:
    """Whether a bead is water or an ion, rather than protein or detergent."""
    return str(atom.get('residue', '')).upper() in WATER_RESIDUES


def is_detergent(atom, detergent_residue) -> bool:
    """Whether a bead belongs to the detergent the caller named, rather than to the protein."""
    return str(atom['residue']).upper() == str(detergent_residue).upper()


def molecule_bonds(topology: dict | None, beads, serials) -> list[tuple[int, int]] | None:
    """One molecule's bonds, by bead serial, or `None` when this structure is not that molecule.

    The beads are checked against the moleculetype's `[ atoms ]` order rather than assumed to match it: a bond
    drawn between two beads that are not that pair is the thing this writer exists to stop, so a structure that
    does not match the topology is left unbonded and the file says so.
    """
    if topology is None:
        return None
    if [str(bead['name']) for bead in beads] != list(topology['atoms']):
        return None
    return [(serials[first - 1], serials[second - 1])
            for first, second in (*topology['bonds'], *topology['constraints'])]


def system_pdb(atoms, *, detergent_residue='DDM', include_water=False, title='PDC system', topology=None,
               subunits=None, protein_topologies=None, conect_kind='chemical', atomistic=False):
    """A PDB for the viewer: one HETATM per bead, protein as PRO, detergent as DET, water and ions dropped.

    The detergent is identified by the residue the template declares, so the caller names it rather than this module
    guessing; everything that is not the detergent and not solvent is protein, which is what the box holds.

    Every molecule gets its own residue number, in the order the coordinates first show it, and `topology` -- the
    detergent's moleculetype, when the caller has it -- adds that moleculetype's own bonds as CONECT records, once
    per detergent molecule. `protein_topologies` does the same for the protein's own chains, whose beads are the
    leading atoms; without either topology the file carries no bonds for that molecule and says so, which is the one
    answer a viewer cannot turn into invented chemistry.

    The element column is the stand-in for each bead's own size class (`bead_elements`), because that is the one
    column a viewer resolves a radius from: written uniformly, every bead is drawn at the model's R however the model
    sizes it. The detergent's classes come from its moleculetype; the protein's come from each chain's moleculetype,
    position by position over its leading beads, so a protein body's backbone and side-chain beads are drawn at the
    sizes the model states. A bead no moleculetype names -- or a protein block whose beads are not that chain's --
    is written the `C` stand-in the file's REMARK states.

    The b-factor column carries each bead's Martini 3 *polarity family* (`bead_families`), because the family is the
    one thing a bead's size cannot say and a viewer colours from a column rather than from a per-atom colour. It is
    a code, not a temperature factor, and the file's own REMARK says so; the protein's families are read from its
    chains' types too, and a bead whose type states no family -- a Martini 2 protein type, or any bead when there is
    no topology -- is written the code for `unstated`.
    """
    records, conect, counts = structure_records(atoms, detergent_residue=detergent_residue,
                                               include_water=include_water, topology=topology, subunits=subunits,
                                               protein_topologies=protein_topologies, conect_kind=conect_kind,
                                               atomistic=atomistic)
    clause = ('COARSE-GRAINED SYSTEM AS SET UP, WATER AND IONS INCLUDED' if include_water
              else None)
    lines = structure_remarks(title, topology, counts, subunits=subunits, atomistic=atomistic, clause=clause)
    lines += records + conect + ['END']
    return '\n'.join(lines) + '\n'


class _SeriesLayout:
    """The record columns a series writes identically in every model, resolved once.

    A frame series samples one system, so every model's records share their serial, name, residue, molecule number,
    chain, family and element; only the coordinate characters change. `prefixes` hold a record up to its x column,
    `suffixes` from after its z column, and `sources` name the input atom each line is written from -- so a model is
    written in one pass over its coordinates instead of formatting every atom twice.
    """
    __slots__ = ('prefixes', 'suffixes', 'sources', 'kept', 'conect', 'counts')

    def __init__(self, prefixes, suffixes, sources, kept, conect, counts):
        self.prefixes = prefixes
        self.suffixes = suffixes
        self.sources = sources
        self.kept = kept
        self.conect = conect
        self.counts = counts

    def rows(self, positions):
        """One model's written position rows, in file order, from its input atoms or its position array."""
        try:
            return positions[self.sources]
        except TypeError:  # a plain list of rows: no fancy indexing
            return [positions[source] for source in self.sources]


def _records_from(layout, rows):
    """One model's `HETATM` lines, each from its fixed prefix and suffix and its own coordinates in ångström."""
    return [prefix + f'{round(float(x) * 10.0, 3):8.3f}{round(float(y) * 10.0, 3):8.3f}'
            f'{round(float(z) * 10.0, 3):8.3f}' + suffix
            for prefix, suffix, (x, y, z) in zip(layout.prefixes, layout.suffixes, rows)]


def structure_records(atoms, *, detergent_residue, include_water=False, topology=None, subunits=None,
                      protein_topologies=None, conect_kind='chemical', atomistic=False):
    """One structure's `HETATM` records, its `CONECT` records, and the counts a REMARK needs to report.

    Split out of `system_pdb` because a sampled frame series writes the same three conventions once per model --
    the element stand-in by size class, the Martini 3 family code in the b-factor column, and the moleculetype's
    own bonds as `CONECT` -- and a second writer for them would be a second set of conventions. The counts come
    back so the caller's REMARKs can say what it could and could not bond.

    `protein_topologies` are the protein chains' own moleculetypes, in trajectory order (`read_protein_topologies`).
    Their beads are the *leading* atoms, so each molecule's bonds are written with the serial offset of its own
    block; a block whose names are not that moleculetype's `[ atoms ]` is left unbonded and counted, never bonded to
    a neighbour or to the detergent.

    `subunits` maps a bead's name to the fragment the run's own mapping puts it in (`{'B01': 'A', ...}`), and is
    written into the chain column: the chain is unreserved in a file of ours -- the residue number already tells
    two detergent molecules apart -- and a reader who wants to hold one ring still has to be able to name it.
    """
    layout = _series_layout(atoms, detergent_residue=detergent_residue, include_water=include_water,
                            topology=topology, subunits=subunits, protein_topologies=protein_topologies,
                            conect_kind=conect_kind, atomistic=atomistic)
    records = _records_from(layout, layout.rows([atom['position'] for atom in atoms]))
    return records, layout.conect, layout.counts


def _series_layout(atoms, *, detergent_residue, include_water=False, topology=None, subunits=None,
                   protein_topologies=None, conect_kind='chemical', atomistic=False):
    """Resolve one series' per-atom record columns and its one `CONECT` block, from the first frame's atoms.

    Everything here is a property of the system rather than of a moment -- which atoms are written, each atom's serial
    and molecule number, its name/residue/chain/element/family columns, and the moleculetype's bonds -- so a series
    does it once. `sources` indexes back into the input atoms, which is what lets a model's positions be formatted
    without rebuilding the atom dicts it shares with every other model.
    """
    elements = bead_elements(topology)
    families = bead_families(topology)
    # The protein chains' own moleculetypes state each bead's type too, and their beads are the leading atoms in
    # chain order -- the same block the bonds are matched against. Their types are read position by position so a
    # structure whose beads are not that chain's cannot take another chain's class.
    protein_names, protein_types = [], []
    for protein in protein_topologies or ():
        names = [str(name) for name in protein['atoms']]
        protein_names.extend(names)
        protein_types.extend(protein.get('types') or [''] * len(names))
    prefixes, suffixes, sources, kept = [], [], [], []
    molecules, molecule_of, serials = [], {}, []
    for source, atom in enumerate(atoms):
        if not include_water and atom['residue'].upper() in WATER_RESIDUES:
            continue
        name = str(atom['name'])
        key = (str(atom['residue']).upper(), atom['residue_id'])
        if key not in molecule_of:
            molecule_of[key] = len(molecules)
            molecules.append([])
            serials.append([])
        index = molecule_of[key]
        molecules[index].append(atom)
        serial = len(kept) + 1
        serials[index].append(serial)
        kept.append(atom)
        sources.append(source)
        detergent = is_detergent(atom, detergent_residue)
        solvent = is_solvent(atom)
        residue = (DETERGENT_RESIDUE if detergent
                   else str(atom['residue']).upper()[:3] if solvent else PROTEIN_RESIDUE)
        position = len(kept) - 1
        protein_type = (protein_types[position] if not atomistic and position < len(protein_names)
                        and protein_names[position] == name else None)
        # An all-atom file states its atoms' own elements and no Martini family: the size-class stand-in and the
        # family code are a coarse-grained file's readings of a bead, and applying them to atoms painted a whole
        # all-atom trajectory as carbon. The caller says which kind of system it is writing. Water is oxygen and an
        # ion states its own element, so a viewer's element colours do not paint the solvent as protein carbon.
        element = ('O' if residue == 'W' else residue if solvent
                   else atom_element(name) if atomistic
                   else elements.get(name.strip().upper()) if detergent
                   else bead_element(protein_type) if protein_type else None)
        family = None if atomistic or solvent else (
            families.get(name.strip().upper()) if detergent
            else bead_family(protein_type) if protein_type else None)
        # One character, because that is the column: the model's own letter where it fits, its first character
        # otherwise, and the file's REMARK says so rather than leaving a truncated label to be discovered.
        chain = str((subunits or {}).get(name.strip().upper(), CHAIN_UNSTATED))[:1]
        prefixes.append(f'HETATM{serial:5d} {name[:4]:<4s} {residue:>3s} {chain}{index + 1:4d}    ')
        suffixes.append(f'{1.0:6.2f}'
                        f'{float(BEAD_FAMILIES.index(family or FAMILY_UNSTATED)):6.2f}'
                        f'          {element or BEAD_ELEMENT:>2s}')

    detergents = [index for index, beads in enumerate(molecules)
                  if beads and is_detergent(beads[0], detergent_residue)]
    conect, unbonded = [], []
    for index in detergents:
        bonds = molecule_bonds(topology, molecules[index], serials[index])
        if bonds is None:
            unbonded.append(index)
            continue
        conect += [f'CONECT{first:5d}{second:5d}' for first, second in bonds]
    protein_molecules, unbonded_protein, elastic_bonds = 0, 0, 0
    elastic_conect = []
    if protein_topologies:
        # The protein is the leading atoms of every trajectory this writer draws, and each chain's moleculetype
        # states its own bead names; a block that does not match is not the molecule the topology describes.
        offset = 0
        for protein in protein_topologies:
            size = len(protein['atoms'])
            block = kept[offset:offset + size]
            block_serials = list(range(offset + 1, offset + 1 + size))
            bonds = molecule_bonds(protein, block, block_serials)
            if bonds is None:
                unbonded_protein += 1
            else:
                conect += [f'CONECT{first:5d}{second:5d}' for first, second in bonds]
            for first, second in protein.get('elastic') or []:
                elastic_conect.append(f'CONECT{block_serials[first - 1]:5d}{block_serials[second - 1]:5d}')
            elastic_bonds += len(protein.get('elastic') or [])
            offset += size
        protein_molecules = len(protein_topologies)
    drawn = elastic_conect if conect_kind == 'elastic' else conect
    counts = {'detergent_molecules': len(detergents), 'unbonded': len(unbonded),
              'protein_molecules': protein_molecules, 'unbonded_protein': unbonded_protein,
              'protein_elastic': elastic_bonds, 'conect_kind': conect_kind}
    return _SeriesLayout(prefixes, suffixes, sources, kept, drawn, counts)


def structure_remarks(title, topology, counts, *, extra=(), subunits=None, atomistic=False, clause=None):
    """The block that says what the element column, the b-factor column and the bonds in a file of ours mean.

    One function for every structure this module writes, so a series and a single frame cannot describe their own
    columns two ways. `extra` is where a caller adds what only it knows -- a series states how many models it holds
    and at what cadence.
    """
    if clause is None:
        clause = ('ALL-ATOM SYSTEM AS SET UP, WATER AND IONS OMITTED' if atomistic
                  else 'COARSE-GRAINED SYSTEM AS SET UP, WATER AND IONS OMITTED')
    element_remark = ('REMARK 950 ELEMENTS ARE THE ATOMS OWN CHEMICAL ELEMENTS, READ FROM EACH ATOM NAME: A VIEWER '
                      'WHOSE COLOURS OR RADII FOLLOW THE ELEMENT COLUMN SEES THE CHEMISTRY, NOT A SIZE CLASS'
                      if atomistic else
                      'REMARK 950 ELEMENTS ARE RADIUS STAND-INS, NOT CHEMISTRY: EACH BEAD IS WRITTEN WITH ITS OWN SIZE '
                      'CLASS (' + ', '.join(f'{size} {element}' for size, element in sorted(SIZE_ELEMENTS.items()))
                      + f'), AND A BEAD WHOSE CLASS THE MODEL DOES NOT STATE IS WRITTEN {BEAD_ELEMENT}')
    family_remark = ('REMARK 950 THE B-FACTOR COLUMN CARRIES NO FAMILY IN AN ALL-ATOM FILE: IT IS 0, SO A VIEWER '
                     'COLOURING FROM IT SEES NO POLARITY AT ALL'
                     if atomistic else
                     'REMARK 950 THE B-FACTOR COLUMN CARRIES A MARTINI 3 POLARITY FAMILY, NOT A TEMPERATURE FACTOR: '
                     + ', '.join(f'{code} {family.upper()}' for code, family in enumerate(BEAD_FAMILIES))
                     + ", READ FROM EACH BEAD'S OWN TYPE; A VIEWER COLOURS FROM IT")
    lines = [f'REMARK 950 {title.upper()}: {clause}', element_remark, family_remark]
    if subunits:
        # Grouped by fragment, in the model's own words: a reader fitting on a ring has to know which letter that
        # ring is, and the bead names are what the moleculetype and the trajectory both call them.
        groups = {}
        for name, letter in subunits.items():
            groups.setdefault(str(letter), []).append(name)
        stated = ', '.join(f'{letter} {len(names)} ' + ('bead' if len(names) == 1 else 'beads')
                           + f' ({", ".join(sorted(names))})' for letter, names in sorted(groups.items()))
        truncated = ', '.join(sorted(letter for letter in groups if len(letter) > 1))
        lines.append(f"REMARK 950 CHAIN LETTERS CARRY THE MODEL'S OWN FRAGMENTS, NOT CHAINS: {stated}, READ FROM "
                     f'EACH BEAD\'S NAME IN {SUBUNIT_SOURCE}. A BEAD THE MODEL DOES NOT PLACE IS {CHAIN_UNSTATED}'
                     + (f'; A FRAGMENT THE MODEL NAMES IN MORE THAN ONE CHARACTER IS WRITTEN ITS FIRST'
                        f' ({truncated})' if truncated else ''))
    if counts['detergent_molecules'] and topology is None:
        lines.append('REMARK 950 NO BONDS RECORDED: this stage carries no detergent moleculetype, so the picture '
                     'claims no bonds rather than leaving a viewer to invent them')
    if counts['detergent_molecules'] and topology is not None:
        lines.append(f"REMARK 950 BONDS ARE THE MODEL'S OWN, NOT GUESSED: {len(topology['bonds'])} [ bonds ] + "
                     f"{len(topology['constraints'])} [ constraints ] of {Path(topology['path']).name}, replicated "
                     f'per detergent molecule')
    if counts.get('unbonded'):
        lines.append(f"REMARK 950 NO BONDS RECORDED FOR {counts['unbonded']} OF {counts['detergent_molecules']} "
                     "DETERGENT MOLECULES: their beads are not the moleculetype's beads, as it declares them in "
                     '[ atoms ]')
    if counts.get('protein_molecules'):
        lines.append(f"REMARK 950 PROTEIN BONDS ARE THE MODEL'S OWN, NOT GUESSED: the protein's "
                     f"{counts['protein_molecules']} moleculetype(s) under the build stage's cg/, replicated per "
                     'protein molecule from its leading beads')
    if counts.get('unbonded_protein'):
        lines.append(f"REMARK 950 NO BONDS RECORDED FOR {counts['unbonded_protein']} OF "
                     f"{counts['protein_molecules']} PROTEIN MOLECULES: their leading beads are not the "
                     "moleculetype's beads, as it declares them in [ atoms ]")
    if counts.get('protein_elastic') and counts.get('conect_kind') == 'elastic':
        lines.append(f"REMARK 950 ELASTIC-NETWORK BONDS: {counts['protein_elastic']} backbone pairs from martinize2's "
                     '-elastic network are a fold restraint, not chemical connectivity; this file draws only those '
                     'restraints, for the optional overlay')
    elif counts.get('protein_elastic'):
        lines.append(f"REMARK 950 ELASTIC-NETWORK BONDS NOT DRAWN: {counts['protein_elastic']} backbone pairs "
                     'from martinize2\'s -elastic network are a fold restraint, not the molecule\'s chemical '
                     'connectivity; the picture draws the remaining [ bonds ] and [ constraints ]')
    return lines + list(extra)


def _group_phrase(group):
    """The view's group in the file's own words: `fragment A`, or `the protein group`."""
    group = str(group or 'solute')
    if group.startswith('fragment:'):
        return f'fragment {group.split(":", 1)[1]}'
    return f'the {group} group'


def _view_modifications(view):
    """The PBC/centre/fit sentence a series with a moved view has to carry, or `''` when nothing moved."""
    parts = []
    pbc = view.get('pbc', 'none')
    if pbc != 'none':
        parts.append(f'pbc {pbc} (atoms moved between periodic images, never a rewritten trajectory)')
    if view.get('center'):
        boxcenter = view.get('boxcenter', 'tric')
        where = 'the origin' if boxcenter == 'zero' else 'the box centre'
        parts.append(f'centred {_group_phrase(view.get("group"))} at {where} (boxcenter {boxcenter})')
    fit = view.get('fit', 'none')
    if fit != 'none':
        parts.append(f'fit {fit} against {_group_phrase(view.get("group"))} of the first sampled frame')
    return ', '.join(parts)


def _cryst1(box):
    """One PDB `CRYST1` record from GROMACS dimensions, or `None` when no usable box was stated."""
    if box is None:
        return None
    values = [float(value) for value in list(box)[:6]]
    if len(values) < 3 or not all(math.isfinite(value) for value in values[:3]) or not all(value > 0 for value in values[:3]):
        return None
    angles = values[3:6] if len(values) >= 6 else [90.0, 90.0, 90.0]
    a, b, c = values[:3]
    alpha, beta, gamma = angles
    return f'CRYST1{a:9.3f}{b:9.3f}{c:9.3f}{alpha:7.2f}{beta:7.2f}{gamma:7.2f} P 1           1'


def series_pdb(frames, *, topology=None, detergent_residue=None, title='frame series', note=None, fit=None,
               subunits=None, include_water=False, times_ns=None, protein_topologies=None, view=None,
               conect_kind='chemical', atomistic=False, positions=None, box=None):
    """A run's sampled frames as one multi-model PDB, written with the conventions the run's own structure uses.

    `frames` is one atom list per sampled moment, each `read_gro`-shaped: `name`, `residue`, `residue_id` and
    `position` in nanometres. A viewer plays a series out of `MODEL`/`ENDMDL` blocks in one file, and the two things
    a frame needs to be *readable* are the two a single structure needs -- the family code that colours a bead and
    the model's own bonds. The colours are written once per model, because they are records; the bonds are written
    once for the whole file, in one `CONECT` block after the last `ENDMDL`.

    That last part is measured rather than assumed. This viewer keeps one bond store for a structure, not one per
    frame: a 2-model, 5-atom file with 2 `CONECT` records after the models loads as 5 atoms, 2 frames and 2 bonds
    between the same two pairs as the same bonds written inside each model, and the bonds follow the frames (on
    frame 2 the first atom's x is the second model's). So a reader does not address `CONECT` within a model, and one
    block per file is both the conventional spelling and the smaller file.

    Reading a trajectory straight into a PDB writer gives neither. Measured: the first series this repository
    published came out of MDAnalysis's writer with b-factor `0.00` on every bead and no `CONECT` record at all, so
    the run view drew uncoloured, unbonded spheres beside the same run's own structure, which carries both. The
    residue is the moleculetype's, found in the coordinates rather than assumed, and a caller with no topology gets
    a file that says it carries no bonds rather than one a viewer will guess at.

    `times_ns` is one local simulation time per model, in nanoseconds, when the caller measured them: it is written
    inside each `MODEL` block as `REMARK 950 MODEL <n> TIME <t> NS` so a reader holding only the file can recover the
    timeline. A caller with no times writes the file as before; a list of the wrong length is refused rather than
    letting the times and the models drift apart.

    `protein_topologies` are the protein chains' own moleculetypes (`read_protein_topologies`), written as CONECT
    per protein molecule beside the detergent's. `view` is the PBC/centre/fit/group request the producer applied --
    ``{'pbc', 'center', 'fit', 'group'}`` -- and the file states each modification, because moving coordinates for
    display makes this a view of the trajectory rather than the trajectory's own frame. `fit` states how the fitted
    series was held; a file whose view changed nothing is the trajectory's own coordinates and claims no modification.

    `positions` is one nm position array per model, aligned with `frames[0]`'s atoms, for a caller that already holds
    the coordinates and would otherwise rebuild a full atom dict for every model just to move them. When it is given,
    the frames are the series' shared static columns: the layout is resolved from `frames[0]` once and each model's
    lines are its own coordinates formatted into that template, so one pass over each model's atoms writes its
    records. Without it the rows come from each frame's own `position` values, as before.
    """
    if times_ns is not None and len(times_ns) != len(frames):
        raise ValueError(f'{len(frames)} frames but {len(times_ns)} model times: a series states one time per model')
    if positions is not None and len(positions) != len(frames):
        raise ValueError(f'{len(frames)} frames but {len(positions)} model positions: '
                         'a series states one position set per model')
    if detergent_residue is None and frames:
        detergent_residue = _detergent_residue(frames[0], topology, protein_topologies)
    # The records are per model, because coordinates are; the bonds are the same set for every model, so they are
    # resolved once, with the first frame, and written once, after the last ENDMDL.
    layout = (_series_layout(frames[0], detergent_residue=detergent_residue, subunits=subunits,
                             include_water=include_water, protein_topologies=protein_topologies,
                             topology=topology, conect_kind=conect_kind, atomistic=atomistic)
              if frames else None)
    if layout is None:
        built = []
    elif positions is None:
        built = [(_records_from(layout, layout.rows([atom['position'] for atom in frame])),
                  layout.conect, layout.counts) for frame in frames]
    else:
        built = [(_records_from(layout, layout.rows(model)), layout.conect, layout.counts) for model in positions]
    extra = [f'REMARK 950 SAMPLED SERIES: {len(frames)} models' + (f', {note}' if note else '')]
    if view:
        modifications = _view_modifications(view)
        if modifications:
            extra.append(f'REMARK 950 VIEW MODIFICATIONS: {modifications} -- THESE ARE NOT THE RUN\'S RAW '
                         'COORDINATES; THE TRAJECTORY ITSELF IS UNCHANGED')
    if fit:
        # A fitted series is a *derived* view of the trajectory, so the file has to say so: every model superposed
        # on one of them means the molecule's own translation and rotation are gone, and a reader who took the
        # remaining motion for the whole motion would be reading a composite the run never wrote.
        fitted = (f'the {fit["atoms"]} beads of {_group_phrase(fit["group"])}' if fit.get('group')
                  else f'the reference model\'s own {fit["atoms"]} beads')
        mode = fit.get('fit', 'rot+trans')
        removed = 'translation and rotation' if mode == 'rot+trans' else 'translation'
        extra.append(f'REMARK 950 FITTED SERIES: every model is superposed on {fitted} (model {fit["reference"]})'
                     + (f' of {fit["of"]}' if fit.get('of') else '')
                     + f' with {mode}, so the {removed} those beads do are removed and what remains is the '
                       'motion of everything else relative to them -- RMSD across the fitted beads '
                       f'{fit["rmsd_nm"]["min"]:.3f}-{fit["rmsd_nm"]["max"]:.3f} nm')
    counts = built[0][2] if built else {'detergent_molecules': 0, 'unbonded': 0}
    lines = structure_remarks(title, topology, counts, extra=extra, subunits=subunits, atomistic=atomistic)
    crystallographic = _cryst1(box)
    if crystallographic:
        lines.append(crystallographic)
    for index, (records, _, _) in enumerate(built, start=1):
        block = [f'MODEL     {index:4d}']
        if times_ns is not None:
            block.append(f'REMARK 950 MODEL {index} TIME {float(times_ns[index - 1]):.6f} NS')
        lines += block + records + ['ENDMDL']
    lines += built[0][1] if built else []
    lines.append('END')
    return '\n'.join(lines) + '\n'
