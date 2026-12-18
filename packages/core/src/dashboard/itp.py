"""Reading a GROMACS topology by section, once, for every in-package parser.

The stage scripts under `execution/scripts` are standalone and must not import this: they stay self-contained.

The differences that used to live in hand-rolled parsers -- whether the header is lowercased, which token of it
is the name, whether `#` lines count as content -- are settled here instead: a section name is the lowercased
first token inside the brackets, and every non-empty line with its inline `;` comment stripped is a content
line. Whether a `#` line is content or a directive stays the caller's decision, because callers differ.

`dashboard/models/bonded/__init__.py` deliberately does not import this: the file is copied alone into a run
directory as `bonded.py`, so it keeps its own self-contained parser.
"""
from pathlib import Path


def _content_lines(text, *, comments=False):
    """Every non-empty line with its inline `;` comment stripped, with its 1-based number.

    A comment-only line is yielded as `;<comment>` when `comments=True` and the line is live; callers that group
    terms by a comment heading use it, and every other caller keeps the content-only view.
    """
    for number, raw in enumerate(text.splitlines(), start=1):
        body, separator, comment = raw.partition(';')
        body = body.strip()
        if body:
            yield number, body
        elif comments and separator and comment.strip():
            yield number, ';' + comment.strip()


def active_lines(text, defines=(), *, comments=False):
    """Yield `(line_number, line)` for the lines in the live preprocessor branch.

    A topology is preprocessed by `grompp` before it is a table of terms: `#ifdef FLEXIBLE` / `#ifndef FLEXIBLE` /
    `#else` / `#endif` choose between alternative term sets. Fast_Forward writes one bond family under `#ifdef` and
    the same pair as a constraint under `#ifndef`, so a reader that treats a `#` line as content either trips over
    it or reads both alternatives and measures one term twice.

    The branch stack is `(parent_active, branch_taken)`, so nested blocks and `#else` work. `#define`/`#undef`
    inside a live branch update the set, because a topology may declare its own switches. A line is yielded only
    while the current branch is active, and its original number travels with it for the caller's error messages.
    With `comments=True`, live comment-only lines are yielded too, as `;` followed by their text; no other caller
    reads them.
    """
    defined = set(defines)
    stack = []
    active = True
    for number, body in _content_lines(text, comments=comments):
        if body.startswith(';'):
            if active:
                yield number, body
            continue
        if body.startswith('#'):
            fields = body[1:].split()
            directive = fields[0].lower() if fields else ''
            argument = fields[1] if len(fields) > 1 else ''
            if directive in ('ifdef', 'ifndef'):
                branch = (argument in defined) == (directive == 'ifdef')
                stack.append((active, branch))
                active = active and branch
            elif directive == 'else' and stack:
                parent, branch = stack[-1]
                stack[-1] = (parent, not branch)
                active = parent and not branch
            elif directive == 'endif' and stack:
                active = stack.pop()[0]
            elif directive == 'define' and active and argument:
                defined.add(argument)
            elif directive == 'undef' and active and argument:
                defined.discard(argument)
            continue
        if active:
            yield number, body


def _sections(lines):
    """Group `(line_number, line)` pairs into `(name, rows)`, once per `[ ... ]` header."""
    name, rows = None, []
    for number, body in lines:
        if body.startswith('['):
            if name is not None:
                yield name, rows
            inside = body[1:body.index(']')] if ']' in body else body[1:]
            tokens = inside.split()
            name, rows = (tokens[0].lower() if tokens else ''), []
            continue
        if name is not None:
            rows.append((number, body))
    if name is not None:
        yield name, rows


def sections(text, defines=None):
    """Yield `(name, [(line_number, line), ...])`, once per `[ ... ]` header.

    `name` is the lowercased first token inside the brackets. Lines before the first header belong to no
    section and are not returned. A comment-only or blank line is not a content line; a header with no content
    is still yielded, with an empty list, so a caller rewriting the document keeps every section it had.
    Line numbers are 1-based over `text.splitlines()`, which is what the callers' error messages quote.

    `defines` is the caller's preprocessor decision. `None` keeps the historical reading, where a `#` line is
    content like any other; a tuple (including the empty tuple) evaluates the directives and returns only the live
    branch, with `active_lines`.
    """
    yield from _sections(active_lines(text, defines) if defines is not None else _content_lines(text))


def rows(text, section, defines=None):
    """The content rows of one section as `(line_number, fields)`, in file order; empty when absent.

    A repeated section contributes every occurrence, in order. The fields are the line split on whitespace,
    so a caller reads the row's columns without restating the comment and header rules.
    """
    wanted = str(section).strip().lower()
    found = []
    for name, lines in sections(text, defines):
        if name == wanted:
            found.extend((number, line.split()) for number, line in lines)
    return found


def override_rows(text: str) -> int:
    """How many `[ nonbond_params ]` rows a topology restates over the force field it includes.

    A run that scales an interaction writes such a block; `grompp` accepts the override but reports one warning per
    row, so every command that runs `grompp` on that topology has to allow them on top of its own budget. The force
    field's own rows are in its include, so every row in this text is an override. A row is counted only when it has
    the five columns a nonbonded pair states.
    """
    rows_count = 0
    for name, entries in sections(text):
        if name != 'nonbond_params':
            continue
        for _number, line in entries:
            fields = line.split()
            if len(fields) >= 5 and fields[2].replace('.', '', 1).isdigit():
                rows_count += 1
    return rows_count


def grompp_maxwarn(topology, base: int = 1) -> int:
    """`base` plus one warning per overridden row, for a `grompp` a caller runs on `topology`.

    A topology that cannot be read adds nothing: the command then fails with its own message, rather than the
    caller failing earlier with a budget it could not compute.
    """
    try:
        rows_count = override_rows(Path(topology).read_text())
    except OSError:
        rows_count = 0
    return int(base) + rows_count
