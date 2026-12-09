"""Mapping workspace endpoints: candidates, drafts, review."""
from flask import Blueprint, abort, jsonify, request

from ... import features, paths
from ...models import mappings
from ...models.bonded import lipid_references, parameterization
from ...models.mappings import (
    context as molecule_context,
)
from ...models.mappings import (
    depiction,
    overlay3d,
)
from ...models.mappings import (
    references as mapping_references,
)
from ...models.mappings import (
    suggestions as mapping_suggestions,
)
from ...models.sugars import (
    reference as sugar_reference,
)
from .common import coordinator, json_object, payload_context, query_context

blueprint = Blueprint('mappings', __name__)


@blueprint.get('/api/mappings')
def mapping_list():
    context = query_context(request.args.get('molecule_id'))
    if request.args.get('view') == 'summary':
        return jsonify(candidates=mappings.list_candidates(summary=True, context=context))
    if context:
        return jsonify(candidates=mappings.list_candidates(context=context), context=context,
                       molecule=context, bead_types=mappings.bead_types())
    return jsonify(candidates=mappings.list_candidates(), molecule=mappings.molecule(), bead_types=mappings.bead_types())


@blueprint.get('/api/mappings/context')
def mapping_context():
    context = query_context(request.args.get('molecule_id'))
    if context is not None:
        scene = depiction.build_scene(context)
        return jsonify(context=context, scene=scene, molecule=context, bead_types=mappings.bead_types())
    return jsonify(molecule=mappings.molecule(), bead_types=mappings.bead_types())


@blueprint.get('/api/mappings/references')
def mapping_lipid_references():
    """Every published Martini 3 lipid entry the Bond interactions pane may show, grouped by source file.

    The set is hundreds of entries, so the catalogue names each one's ITP file stem as its `category` and the
    browser groups the dropdown by it. This is a catalogue of published models, not of the user's saved mappings:
    the two lists are read by different controls.
    """
    return jsonify(references=lipid_references.catalogue())


@blueprint.get('/api/mappings/reference/<molecule_id>')
def mapping_reference(molecule_id):
    """The published Martini 3 sugar entry that is this molecule's own model, as a read-only transcription.

    The model is the reference file's own terms (`reference.run_topology`), never a fit, so the panel shows published
    parameters and offers no revision. Two gates decide whether an entry is offered, and neither is enough alone:

    * the molecule must be one the entry is published *for* (`reference.PUBLISHED_FOR`). Identification is
      stereochemistry-blind -- an epimer with the same ring sizes and linkage letters identifies the same entry
      (maltose and `LAC` both match), so "its layout reproduces LAC" is not "it is lactose" and the route refuses;
    * the candidate's bead layout must still conform to that entry's mapping facts.

    The second gate has one exception, `reference.accepts_identity`: when the layout identifies a *different* entry
    whose mapping is the same, the molecule's own entry is used. Glucose is the case -- every aldohexose has the same
    four-bead pattern, so its layout says `GAL`, while the published `GLC` terms are glucose's. ``layout_note`` states
    that the layout alone could not choose; it is ``None`` when the layout named the molecule's own entry.

    A molecule with no published entry, or a layout that departs from the entry, answers 404 with the reason.
    A published lipid entry answers first: it is identified by its own moleculetype name, not by an all-atom
    molecule context, and its read-only transcription carries no bead coordinates. An id that is not a lipid keeps
    the sugar and saved-molecule behaviour unchanged.
    """
    try:
        lipid = lipid_references.model(molecule_id)
    except (OSError, ValueError) as exc:
        abort(400, str(exc))
    if lipid is not None:
        return jsonify(model=lipid)
    context = query_context(molecule_id)
    try:
        model = sugar_reference.published_model(molecule_id, molecule_context.as_structure(context))
    except sugar_reference.ReferenceRefused as exc:
        abort(404, str(exc))
    except (OSError, ValueError, KeyError) as exc:
        abort(400, str(exc))
    return jsonify(model=model)


@blueprint.post('/api/mappings/overlay3d')
def mapping_overlay3d():
    """The molecule and the beads that are on screen, in three dimensions, for the NGL view.

    The beads come from the request rather than from a saved candidate, because what the view must show is the
    assignment being edited: a local draft has beads too, and they are the thing the user is working on. The atom
    ids a bead names are filtered against the context by overlay3d, so an id no atom carries cannot place a sphere;
    the bead count is capped because it is the only part of this payload without a natural bound.
    """
    body = json_object()
    # query_context answers 400 for an unknown molecule and None for a missing one; a 3D overlay cannot be drawn
    # without knowing which molecule it is drawing, so the missing case is refused rather than defaulted.
    context = query_context(body.get('molecule_id'))
    if context is None:
        abort(400, 'A molecule is required')
    beads = body.get('beads')
    if beads is not None and not isinstance(beads, list):
        abort(400, 'beads must be a list')
    if len(beads or []) > 2000:
        abort(400, 'Too many beads for one overlay')
    return jsonify(pdb=overlay3d.pdb_text(context), bead_pdb=overlay3d.bead_pdb_text(context, beads or []),
                   spheres=overlay3d.bead_spheres(context, beads or []))


@blueprint.get('/api/mappings/<name>')
def mapping_api(name):
    context = query_context(request.args.get('molecule_id'))
    try:
        data = mappings.get(name, context=context)
    except FileNotFoundError:
        abort(404, 'Unknown mapping candidate')
    response = jsonify(data)
    response.headers['Content-Disposition'] = f'attachment; filename="{name}"'
    return response


@blueprint.post('/api/mappings/validate')
def mapping_validate():
    payload = json_object()
    context = payload_context(payload)
    result = mappings.validate(payload, context=context, allow_partial=bool(payload.get('schema_version') == 3))
    identity = mappings.content_identity(payload)
    duplicates = [item for item in mappings.list_candidates(summary=True, context=context)
                  if item.get('mapping_content_hash') == identity]
    result['mapping_content_hash'] = identity
    result['duplicate_file'] = duplicates[0]['file'] if duplicates else None
    return jsonify(result)


@blueprint.post('/api/mappings/automatic/preview')
def automatic_mapping_preview():
    """One automatic candidate: which algorithm, and why when it cannot be built.

    `algorithm` is a name from `mappings.algorithms` (the connectivity path when it is absent). An
    algorithm that is unknown or cannot map this molecule answers `{available: false, reasons}`, which
    is the shape the editor already reads, so an unavailable choice can be shown disabled with its
    reason rather than failing the request.
    """
    payload = json_object()
    context = payload_context(payload, require_molecule=True)
    algorithm = payload.get('algorithm')
    if algorithm is not None and not isinstance(algorithm, str):
        abort(400, 'An algorithm must be named by string')
    return jsonify(mapping_suggestions.generate_baseline(
        context, mapping_references.load_index(coordinator().ROOT), algorithm or mapping_suggestions.DEFAULT_ALGORITHM))


@blueprint.post('/api/mappings/drafts')
def mapping_save():
    """Save a candidate. A second save of the same assignment answers 409, naming the mapping that already holds it.

    The name travels beside the sentence because the editor shows the sentence and can offer the existing mapping as the
    thing to open: one content identity is one model, and two names for it would make every reader that addresses a
    parameterization by content disagree with every reader that addresses a mapping by name.
    """
    payload = json_object()
    context = payload_context(payload)
    try:
        return jsonify(mappings.save_draft(payload, context=context, in_place=bool(payload.get('in_place')))), 201
    except mappings.DuplicateMapping as exc:
        return jsonify(error=str(exc), existing=exc.existing), 409
    except parameterization.NameConflict as exc:
        # A rename to a name whose parameterization record belongs to another model: 409 with the name to keep, and
        # nothing was written. The editor can save under another name, or the fit panel can overwrite the record.
        return jsonify(error=str(exc), existing=exc.existing), 409


@blueprint.delete('/api/mappings/drafts/<name>')
def mapping_delete_draft(name):
    """Delete a saved mapping; its bond interactions go with it unless another mapping still holds them.

    Both halves of the answer come from the store, and `parameterization` is the store's report of what
    it removed -- or, for shared content, which saved mappings kept it and why. `deleted` is still the
    name alone, because that is what the panel's own delete reads. The file's digest goes to the feature
    registry after the delete, so a feature can remove what it built from this mapping, and `conformations`
    is its report of the keys that went.
    """
    try:
        report = mappings.delete_draft(name)
    except KeyError:
        abort(404, 'Unknown draft candidate')
    except ValueError:
        abort(400, 'Invalid draft candidate name')
    report['conformations'] = features.forget_mapping(paths.current().workspace, report.get('mapping_sha256'))
    return jsonify(**report)

