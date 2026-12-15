from copy import deepcopy

from dashboard.models.mappings.context import build_context
from dashboard.models.mappings.references import load_index
from dashboard.models.mappings.suggestions import generate_baseline

from tests.harness.support import PROJECT_ROOT


def test_ddm_baseline_is_deterministic_and_keeps_inputs():
    context = build_context(PROJECT_ROOT / "molecules", "DDM")
    original = deepcopy(context)
    index = load_index(PROJECT_ROOT)
    first = generate_baseline(context, index)
    assert first["available"]
    assert first == generate_baseline(context, index)
    assert context == original
    assert "file" not in first["candidate"]
    assert first["candidate"]["provenance"]["algorithm"]
