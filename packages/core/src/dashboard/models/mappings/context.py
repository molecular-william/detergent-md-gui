"""Read-only molecule context for CG mapping editors.

This module reads canonical AA inputs without generating metadata or changing
the selected molecule directory.  Mapping identity and rendering consume this
normalized context instead of the historical DDM singleton.
"""
from __future__ import annotations

import math
import re
from pathlib import Path

from ... import itp
from ..molecules import aa as aa_molecules


def _element(name: str) -> str | None:
    token = re.sub(r"[^A-Za-z]", "", name or "")
    if not token:
        return None
    token = token.upper()
    if token[:2] in {"CL", "BR"}:
        return token[:2].title()
    return token[0].upper()


def _parse_topology(expanded: str):
    atoms = {}
    bonds = []
    seen_bond_keys = set()
    for section, lines in itp.sections(expanded):
        for _number, line in lines:
            if line.startswith("#"):
                continue
            fields = line.split()
            if section == "atoms":
                if len(fields) < 7:
                    raise ValueError("molecule.itp: incomplete atom definition")
                index = int(fields[0])
                if index != len(atoms) + 1:
                    raise ValueError("molecule.itp: atom IDs must be contiguous")
                charge = float(fields[6])
                mass = float(fields[7]) if len(fields) > 7 else None
                if not math.isfinite(charge) or (mass is not None and not math.isfinite(mass)):
                    raise ValueError("molecule.itp: atom charge or mass is nonfinite")
                atoms[index] = {
                    "name": fields[4],
                    "residue": fields[3],
                    "charge": charge,
                    "mass": mass,
                    "element": _element(fields[4]),
                }
            elif section in {"bonds", "constraints"} and len(fields) >= 2:
                a, b = int(fields[0]), int(fields[1])
                if a == b:
                    continue
                key = tuple(sorted((a, b)))
                if key not in seen_bond_keys:
                    seen_bond_keys.add(key)
                    bonds.append({"a": key[0], "b": key[1], "order": 1,
                                  "order_source": "itp"})
    if not atoms:
        raise ValueError("molecule.itp: expected a nonempty atoms section")
    return atoms, bonds


def _coordinate_records(folder: Path, inputs: dict):
    path = folder / inputs["coordinates"]
    text = aa_molecules._read(path).decode()
    if inputs["coordinate_format"] == "pdb":
        text = aa_molecules.pdb_gro(text)
    return aa_molecules._gro(text)


def _chemical_sources(folder: Path, inputs: dict):
    result = {}
    suffixes = {".mol2", ".sdf", ".smiles", ".smi"}
    raw = inputs.get("source") == "cgenff"
    coordinate_path = folder / inputs["coordinates"] if "coordinates" in inputs else None
    topology_path = folder / inputs["topology"] if "topology" in inputs else None
    roots = {folder}
    if coordinate_path is not None:
        roots.add(coordinate_path.parent)
    if topology_path is not None:
        roots.add(topology_path.parent)
    # A version directory beside a legacy folder's files is that version's source set, not the folder's; the
    # folder's own discovery reads its own pair and its own chemical sources.
    for path in sorted(aa_molecules.local_files(folder)):
        # A standard run's coordinates are GRO/PDB, which are not chemical sources. For raw CGenFF the
        # coordinate source is the CGenFF mol2 itself and is exactly the chemical graph the projection wants.
        if (not raw and path == coordinate_path) or path.suffix.lower() not in suffixes:
            continue
        if not any(path.is_relative_to(root) for root in roots):
            continue
        relative = path.relative_to(folder).as_posix()
        result[relative] = aa_molecules._read(path)
    return result


def _chemical_projection(chemical: dict, atoms: list[dict]):
    """Return verified bond orders and 2D positions when a source maps cleanly."""
    if not chemical:
        return None
    try:
        from rdkit import Chem
        from rdkit.Chem import rdDepictor
        for path, raw in sorted(chemical.items()):
            if path.lower().endswith(".mol2"):
                mol = Chem.MolFromMol2Block(raw.decode(), removeHs=False, sanitize=True)
            elif path.lower().endswith(".sdf"):
                mol = Chem.MolFromMolBlock(raw.decode(), removeHs=False, sanitize=True)
            else:
                continue
            if mol is None or mol.GetNumAtoms() != len(atoms):
                continue
            names = [atom.GetProp("_TriposAtomName") if atom.HasProp("_TriposAtomName") else atom.GetSymbol() for atom in mol.GetAtoms()]
            if names != [record["name"] for record in atoms]:
                continue
            rdDepictor.Compute2DCoords(mol, canonOrient=True, clearConfs=True)
            conformer = mol.GetConformer()
            positions = {index + 1: [float(conformer.GetAtomPosition(index).x),
                                      float(conformer.GetAtomPosition(index).y)]
                         for index in range(mol.GetNumAtoms())}
            orders = {tuple(sorted((bond.GetBeginAtomIdx() + 1, bond.GetEndAtomIdx() + 1))):
                      float(bond.GetBondTypeAsDouble()) for bond in mol.GetBonds()}
            return positions, orders, path
        return None
    except (ImportError, OSError, ValueError, RuntimeError, UnicodeError):
        return None


def chemical_bond_orders(context: dict):
    """The validated chemical projection's bond orders by atom-id pair, or None when there is none.

    `_chemical_projection` accepts a source only when its atom names equal the topology's name for
    every atom, in order, so a context it accepted is one where RDKit index i is AA atom id i + 1.
    That binding is what an algorithm starting from a SMILES needs, and this is its record: the bond
    orders it wrote. Nothing is re-parsed and no index is guessed -- a context without the projection
    says so by returning None.
    """
    if context.get('source_quality', {}).get('bond_order') != 'chemical':
        return None
    orders = {(bond['a'], bond['b']): bond.get('order', 1.0) for bond in context.get('bonds', [])
              if bond.get('order_source') == 'chemical'}
    return orders or None


def as_structure(context: dict) -> dict:
    """Return the legacy {'atoms','bonds','source','bond_source'} adapter shape.

    Consumers that predate this module (mappings.validate, mapping_suggestions,
    carbohydrates.candidate) expect simple integer tuples for bonds rather than
    the richer {'a','b','order',...} records produced by build_context.

    `molecule_id` and `snapshot` are carried through on purpose: they are how this project tells a
    context structure, whose coordinates are nanometres, from a packaged SwissParam reference, whose
    coordinates are angstroms. Dropping them made every downstream coordinate consumer guess, and the
    sugar topology writer and the mapping export guessed angstroms.
    """
    return {
        'atoms': context.get('atoms', []),
        'bonds': [[edge['a'], edge['b']] for edge in context.get('bonds', [])],
        'source': context.get('path', ''),
        'bond_source': context.get('path', ''),
        'molecule_id': context.get('molecule_id', ''),
        'snapshot': context.get('snapshot'),
    }


def snapshot_matches(stored, context: dict) -> bool:
    """Whether a mapping's recorded snapshot names this molecule context.

    A current snapshot is `{molecule_id, family}` and nothing else: the family folder is the change detector, so
    there is no digest map to compare and no second spelling to accept. A legacy version snapshot
    (`{molecule_id, version}`) is accepted only while the historical migrations still read the version layout.
    """
    snapshot = (context or {}).get('snapshot')
    return isinstance(stored, dict) and isinstance(snapshot, dict) and stored == snapshot


def build_context(root: Path, molecule_id: str, family=None, version=None) -> dict:
    """Build a validated, read-only mapping context for one molecule folder in one family (or legacy version)."""
    aa_molecules.validate_id(molecule_id)
    root = Path(root)
    folder, resolved = aa_molecules.resolve(root, molecule_id, family, version)
    legacy = version is not None or (family is None and resolved not in aa_molecules.FAMILIES)
    inputs = aa_molecules.discover(folder)
    if inputs.get("source") == "cgenff":
        converted = aa_molecules.materialize_cgenff(folder, inputs)
        expanded = converted.itp
        coordinates = aa_molecules._gro(aa_molecules.pdb_gro(converted.pdb))
    else:
        expanded, _dependencies = aa_molecules.topology_tree(folder, inputs["topology"])
        coordinates = _coordinate_records(folder, inputs)
    topology_atoms, bonds = _parse_topology(expanded)
    if len(coordinates) != len(topology_atoms):
        raise ValueError("Coordinates and topology atom counts differ")
    atoms = []
    for index, (residue, name, xyz) in enumerate(coordinates, 1):
        topology = topology_atoms[index]
        if (residue, name) != (topology["residue"], topology["name"]):
            raise ValueError("Coordinates and topology atom order differ")
        element = topology["element"]
        mass = topology["mass"]
        heavy = mass is not None and mass > 2.0 if mass is not None else element not in {None, "H"}
        atoms.append({"id": index, "name": name, "residue": residue, "element": element,
                      "heavy": bool(heavy), "charge": topology["charge"],
                      "xyz": [float(v) for v in xyz],
                      "display_xy": [float(xyz[0]), float(xyz[1])]})
    known = {atom["id"] for atom in atoms}
    if any(edge["a"] not in known or edge["b"] not in known for edge in bonds):
        raise ValueError("Topology bond references an unknown atom")

    chemical = _chemical_sources(folder, inputs)
    # A snapshot names the molecule and the parametrization family it was read from. Nothing hashes the files: the
    # family folder is the change detector, so an edit inside it is refuted by the folder, not by a digest map.
    snapshot = {"molecule_id": molecule_id,
                **({"version": resolved} if legacy else {"family": resolved})}
    projection = _chemical_projection(chemical, atoms)
    if projection:
        positions, orders, source = projection
        for atom in atoms:
            atom["display_xy"] = positions[atom["id"]]
        for bond in bonds:
            key = (bond["a"], bond["b"])
            if key in orders:
                bond["order"] = orders[key]
                bond["order_source"] = "chemical"
    source_quality = {
        "bond_order": "chemical" if projection else "fallback",
        "chemical_sources": [projection[2]] if projection else sorted(chemical),
        "warnings": [] if projection else ["No verified chemical graph source found; bonds use ITP single-bond fallback."],
    }
    return {
        "molecule_id": molecule_id,
        **({"version": resolved} if legacy else {"family": resolved}),
        "name": molecule_id,
        "path": f"molecules/{molecule_id}/{resolved}" if legacy else f"molecules/{resolved}/{molecule_id}",
        "inputs": inputs,
        "atoms": atoms,
        "bonds": bonds,
        "source_quality": source_quality,
        "capabilities": {
            "manual": {"available": True, "reasons": []},
            "automatic": {"available": bool(projection), "reasons": [] if projection else ["A verified chemical graph source is required for automatic suggestions."]},
        },
        "snapshot": snapshot,
    }
