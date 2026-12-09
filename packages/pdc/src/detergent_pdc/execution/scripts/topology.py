"""The GROMACS topology and run-settings readers every pdc stage script shares.

Five stage scripts used to carry their own [ section ] splitter, three their own settings loader, and each had
drifted a little -- one kept inline comments, one accepted a row the others skipped. A stage runs as
'python -m detergent_pdc.execution.scripts.<stage>', so the helper is importable exactly as the adapters are.
"""
from __future__ import annotations

import json
from pathlib import Path


def sections(text: str) -> dict[str, list[str]]:
    """Every [ section ] of an itp/top as its data lines, comments and blanks stripped.

    A line is stripped of its ';' comment before the section rule is applied, so a commented-out directive is
    data nowhere. Header lines are not returned: '[ molecules ]' is the key 'molecules'.
    """
    found: dict[str, list[str]] = {}
    name = ''
    for raw in str(text).splitlines():
        line = raw.split(';', 1)[0].strip()
        if not line:
            continue
        if line.startswith('[') and line.endswith(']'):
            name = line[1:-1].strip().lower()
            found.setdefault(name, [])
            continue
        found.setdefault(name, []).append(line)
    return found


def molecule_rows(text: str, *, source: str = 'the topology', strict: bool = False) -> list[tuple[str, int]]:
    """Every readable [ molecules ] row as (name, count), in the order the file writes them.

    'strict' is the build's rule: a row it cannot read is refused rather than skipped, because a half-understood
    topology produces a system grompp refuses after a stage has already run. A row is data only when its count
    column is a signed integer.
    """
    rows = []
    for line in sections(text).get('molecules', []):
        fields = line.split()
        if len(fields) < 2 or not fields[1].lstrip('-').isdigit():
            if strict:
                raise SystemExit(f'{source} lists a [ molecules ] row this stage cannot read: {line!r}')
            continue
        rows.append((fields[0], int(fields[1])))
    return rows


def molecule_name(text: str) -> str:
    """The molecule a topology declares, because [ molecules ] has to spell it exactly."""
    lines = str(text).splitlines()
    for index, line in enumerate(lines):
        stripped = line.split(';', 1)[0].strip()
        if stripped.startswith('[') and stripped.lower().startswith('[ moleculetype'):
            for following in lines[index + 1:]:
                content = following.split(';', 1)[0].strip()
                if content:
                    return content.split()[0]
    raise SystemExit('a topology without a [ moleculetype ] name cannot be listed in [ molecules ]')


def molecule_types(text: str) -> list[str]:
    """Every bead type a moleculetype declares in its `[ atoms ]` type column, in file order.

    The type column is the second field of an `[ atoms ]` row; the name in the fifth is what a structure is matched
    against, and the type is what the force field's cross terms are keyed by.
    """
    return [line.split()[1] for line in sections(text).get('atoms', []) if len(line.split()) > 1]


def water_pairs(text: str, types, *, water: str = 'W') -> dict[str, tuple[str, float]]:
    """The force field's own `(sigma, epsilon)` for each of `types` against water, by bead type.

    Martini 3 states every cross interaction as one explicit `[ nonbond_params ]` row (`i j func sigma epsilon`), so
    the water pairs are read out of the installed set rather than re-derived from a mixing rule it does not use. A
    pair is listed once, in either order, and the first row for a bead type wins.
    """
    wanted = {str(name) for name in types}
    pairs: dict[str, tuple[str, float]] = {}
    for line in sections(text).get('nonbond_params', []):
        fields = line.split()
        if len(fields) < 5:
            continue
        try:
            function = float(fields[2])
            epsilon = float(fields[4])
        except ValueError:
            continue
        if function != 1.0:
            continue
        first, second = fields[0], fields[1]
        other = second if first == water else first if second == water else None
        if other is None or other not in wanted or other in pairs:
            continue
        pairs[other] = (fields[3], epsilon)
    return pairs


def override_rows(text: str) -> int:
    """How many `[ nonbond_params ]` rows a topology restates over the force field it includes.

    A run that scales protein-water interaction writes such a block; `grompp` accepts the override but reports one
    warning per row, so every command that runs `grompp` on that topology has to allow them on top of its own budget.
    The force field's own rows are not in this file -- they are in the include -- so every real row here is an
    override. `#include` lines are preprocessor directives, not rows, and `sections` keeps them beside the data, so
    a row is counted only when it has the five columns a nonbonded pair states.
    """
    rows = 0
    for line in sections(text).get('nonbond_params', []):
        fields = line.split()
        if len(fields) >= 5 and fields[2].replace('.', '', 1).isdigit():
            rows += 1
    return rows


def grompp_maxwarn(topology, base: int = 1) -> int:
    """`base` plus one warning per overridden row, for a `grompp` a stage runs on `topology`.

    A topology that cannot be read adds nothing: the command then fails with its own message, rather than the stage
    failing earlier with a budget it could not compute.
    """
    try:
        rows = override_rows(Path(topology).read_text())
    except OSError:
        rows = 0
    return int(base) + rows


def read_settings(path, *, description: str = 'its decisions') -> dict:
    """A stage's pdc-settings.json, refused rather than defaulted when the run left none."""
    path = Path(path)
    if not path.is_file():
        raise SystemExit(f'{path} is missing: this stage reads {description} from it')
    return read_json(path)


def read_json(path) -> dict:
    """One JSON record, read as written."""
    return json.loads(Path(path).read_text())
