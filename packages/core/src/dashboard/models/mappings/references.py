"""Read-only Martini fragment reference index for mapping suggestions."""
from __future__ import annotations

import re
from pathlib import Path

from ... import files, itp
from .identity import canonical_sha256

TYPE_RE = re.compile(r"(?<![A-Za-z0-9])([STR]?[PQNCX][1-6][a-z]?)(?![A-Za-z0-9])")

#: One-entry memo for load_index, keyed on the source stamp. See files.memo.
_INDEX_CACHE = {}


def _size(bead_type: str) -> str:
    return bead_type[0] if bead_type[:1] in {"S", "T"} else "R"


def _record(fragment_id, bead_type, rank, path, locator, *, sha256, name=None, notes=None):
    return {
        "fragment_id": str(fragment_id), "type": bead_type, "size": _size(bead_type),
        "source_rank": rank, "name": name or str(fragment_id),
        "notes": notes or "", "references": [{"path": str(path), "sha256": sha256, "locator": locator}],
    }


def _parse_itp(path: Path, rank: int, source_name: str, sha256: str):
    records = []
    molecule = None
    seen = set()
    for section, lines in itp.sections(path.read_text(errors="replace")):
        for line_number, line in lines:
            if line.startswith("#"):
                continue
            fields = line.split()
            if section == "moleculetype":
                molecule = fields[0]
            elif section == "atoms" and len(fields) >= 2:
                bead_type = fields[1]
                if not TYPE_RE.fullmatch(bead_type) or (molecule, bead_type) in seen:
                    continue
                seen.add((molecule, bead_type))
                records.append(_record(f"{source_name}:{molecule}:{bead_type}", bead_type, rank, path,
                                       f"line:{line_number}", sha256=sha256, name=molecule,
                                       notes="Martini topology bead type; atom attachment requires a verified AA mapping."))
    return records


def _parse_bible(path: Path, sha256: str):
    records = []
    try:
        from openpyxl import load_workbook
        book = load_workbook(path, read_only=True, data_only=True)
    except (ImportError, OSError, ValueError) as exc:
        return records, [f"Bible workbook unavailable: {exc}"]
    try:
        sheet = book["All"]
        for row_number, row in enumerate(sheet.iter_rows(min_row=2, values_only=True), 2):
            name, tag, smiles, cgsmiles = row[:4]
            if not tag or not cgsmiles:
                continue
            for bead_type in sorted(set(TYPE_RE.findall(str(cgsmiles)))):
                records.append(_record(f"bible:{tag}:{bead_type}", bead_type, 3, path,
                                       f"All!row:{row_number}", sha256=sha256, name=str(name or tag),
                                       notes=f"M3-Bible CGSmiles fragment; SMILES={smiles or 'unrecorded'}"))
    finally:
        book.close()
    return records, []


def _source_specs(root):
    """The reference files the index reads, with the rank that orders their records.

    The published sugar set is the most specific authority (rank 1); the M3 lipid set and the small
    molecules are generic bead-type sources (rank 2); the Bible's CGSmiles workbook is the broadest
    (rank 3). A source that is not installed contributes nothing, which is not a defect in the index.
    """
    lipid_root = root / 'references' / 'M3-Lipid-Parameters' / 'ITPs'
    return (
        (1, sorted(path for path in (root / 'references').glob('martini_*_sugars_*.itp')
                   if path.is_file() and not path.is_symlink()),
         lambda path, digest: (_parse_itp(path, 1, 'sugars', digest), [])),
        (2, sorted(path for path in lipid_root.glob('*.itp')
                   if path.is_file() and not path.is_symlink()),
         lambda path, digest: (_parse_itp(path, 2, 'm3-lipid', digest), [])),
        (2, [root / 'references' / 'M3-Small-Molecules' / 'models' / 'martini_v3.0.0_small_molecules_v1.itp'],
         lambda path, digest: (_parse_itp(path, 2, 'small-molecules', digest), [])),
        (3, [root / 'references' / 'M3-Bible' / 'src' / 'MartiniCGSmilesDB_v6.xlsx'], _parse_bible),
    )


def _source_paths(root):
    """The reference files the index reads, in the rank order it reads them."""
    return [path for _rank, paths, _parse in _source_specs(root) for path in paths]


def load_index(project_root: Path) -> dict:
    """Index known reference files without copying or mutating them.

    Cached on the source stamp -- every source path with its mtime and size -- so a repeat
    request does not re-hash and re-parse the corpus, and a changed source cannot be
    answered from an older index. Treat the returned index as read-only: it is shared.
    """
    root = Path(project_root)
    return files.memo(_INDEX_CACHE, files.stamp(_source_paths(root)), lambda: _build_index(root))


def _build_index(root: Path) -> dict:
    """Hash and parse every reference source. Called through load_index's memo."""
    root = Path(root); records = []; sources = []; diagnostics = []
    for rank, paths, parse in _source_specs(root):
        for path in paths:
            if path.is_symlink() or not path.is_file():
                continue
            digest = files.sha256(path)
            sources.append({"path": str(path.relative_to(root)), "sha256": digest, "rank": rank})
            parsed, notes = parse(path, digest)
            records.extend(parsed); diagnostics.extend(notes)
    records.sort(key=lambda item: (item["source_rank"], item["fragment_id"]))
    index_payload = {"sources": sources, "records": records, "diagnostics": diagnostics}
    return index_payload | {"index_sha256": canonical_sha256(index_payload)}
