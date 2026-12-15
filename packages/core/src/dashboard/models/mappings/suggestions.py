"""Deterministic, explainable mapping suggestions."""
from __future__ import annotations

from .algorithms import DEFAULT as DEFAULT_ALGORITHM
from .algorithms import generate


def generate_baseline(context: dict, index: dict, algorithm: str = DEFAULT_ALGORITHM) -> dict:
    """Generate one deterministic preview; never writes a candidate file.

    The candidate itself is one of `algorithms`' builders, and `algorithms.generate` refuses to hand back
    a document this project's own validator rejects (`{available, reasons}` is what the route and the
    editor already read). `algorithm` defaults to the sugar-first connectivity path.
    """
    return generate(context, index, algorithm)
