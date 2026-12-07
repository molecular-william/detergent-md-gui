"""Public mapping API. Implementation lives in focused sub-modules.

Re-exports the identity helpers (``identity``), graph validation
(``graph``), persistence and listing (``store``), format exports (``exports``),
reference lookup (``references``), suggestions (``suggestions``), the RDKit
depiction used by the mapping editor (``depiction``), and the packaged DDM
source graph (``packaged_ddm_source``) that historical callers use as their
default structure. The package boundary is the interface: callers that want a
single name import this package, and callers that need one concern import the
sub-module that owns it.
"""
from ..molecules.packaged import SOURCE, bead_types, molecule
from ..sugars.validation import validate_representation
from .exports import export_files
from .graph import require_usable, validate
from .identity import candidate_identity, canonical_sha256, content_identity
from .schema import check_schema
from .store import (
                       DuplicateMapping,
                       delete_draft,
                       get,
                       list_candidates,
                       save_draft,
                       storage_root,
)

__all__ = [
    'candidate_identity', 'content_identity', 'canonical_sha256',
    'validate_representation', 'check_schema',
    'validate', 'require_usable',
    'storage_root', 'get', 'list_candidates',
    'save_draft', 'DuplicateMapping', 'delete_draft',
    'export_files',
    'SOURCE', 'molecule', 'bead_types',
]
