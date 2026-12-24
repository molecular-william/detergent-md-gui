"""The preview route: one GET, its basis, and which refusals are answers rather than bad requests.

The route's job is to be honest about three things at once. The `basis` block travels with the picture, so a reader
never has to guess which question the thing on screen answered. A **refusal is an answer**: the template's own
validator and the placement's clearance gate come back as `200` with `valid: false` and the builder's own sentences,
because the panel renders those instead of inventing a message. And a *malformed* request -- an unknown protein, a
chain the file does not name, a seed that is not a whole number -- is a 400 with `{error}`, the spelling
`pdc_encapsulation` already uses.

The protein and the mapping are built here through the real import path and the real mapping store, so nothing reads
the developer's workspace. The one test that runs the real tools is skipped where martinize2 cannot be resolved, which
is this suite's own rule for a checkout without a vendor tree.
"""
from __future__ import annotations

import json
import math

import pytest
from dashboard import files
from dashboard.analysis.runs import structures as pdc_view
from dashboard.execution import tools
from detergent_pdc import conformations

from tests.harness import conformation_fixtures
from tests.harness.pdc_fixtures import library_mapping, mapping_candidate


def peptide(residues=6, *, chain='A', shift_nm=0.0) -> str:
    """A compact six-residue peptide, in the columns martinize2 reads: N, CA, C, O and CB per residue.

    Compact on purpose. The file states no membrane, so the placement is a **sphere whose radius is measured from the
    protein** -- the extent about the centroid plus the clearance plus the detergent's own length -- and a protein
    reaching past that shell puts its own atoms where the sites land, which is the clearance *refusal* rather than a
    picture. Every atom here is within 1.3 nm of the centre, so the shell clears the protein by more than a
    nanometre and the cold/warm test measures the cache instead of the gate.

    `chain` and `shift_nm` place a second copy in its own chain, for the tests about a chain selection: a structure
    whose two halves are far apart measures a different shell for each.
    """
    records, serial = [], 0
    for residue in range(1, residues + 1):
        angle = 2.0 * math.pi * residue / residues
        centre = (0.8 * math.cos(angle) + shift_nm, 0.8 * math.sin(angle), 0.0)
        for name, offset, element in (('N', (0.0, 0.0, 0.25), 'N'), ('CA', (0.15, 0.0, 0.0), 'C'),
                                      ('C', (0.3, 0.1, -0.15), 'C'), ('O', (0.35, 0.2, -0.25), 'O'),
                                      ('CB', (0.2, -0.2, 0.1), 'C')):
            serial += 1
            xyz = [centre[axis] + offset[axis] for axis in range(3)]
            records.append(f'ATOM  {serial:5d} {name:^4s} ALA {chain}{residue:4d}    '
                           f'{xyz[0]:8.3f}{xyz[1]:8.3f}{xyz[2]:8.3f}  1.00  0.00          {element:>2s}')
    return '\n'.join(records) + '\nEND\n'


PEPTIDE = peptide()
#: Two copies of the peptide, the second in its own chain 8 nm away: selecting one chain halves the extent, which is
#: what the sphere's radius is measured from.
TWO_CHAINS = peptide() + peptide(chain='B', shift_nm=8.0)


def membrane_ring(radius_nm=3.2, count=4, half_thickness_nm=1.18):
    """Four atoms on a ring inside a stated membrane: a measured cylinder of `radius_nm`, not a sphere."""
    records = []
    for index in range(count):
        angle = 2.0 * math.pi * index / count
        records.append(f'ATOM  {index + 1:5d}  CA  ALA A{index + 1:4d}    '
                       f'{radius_nm * 10.0 * math.cos(angle):8.3f}'
                       f'{radius_nm * 10.0 * math.sin(angle):8.3f}{0.0:8.3f}  1.00  0.00           C')
    return (f'REMARK      1/2 of bilayer thickness:   {half_thickness_nm * 10.0:5.1f}\n'
            + '\n'.join(records) + '\nEND\n')


MEMBRANE_RING = [[3.2 * math.cos(2.0 * math.pi * index / 4), 3.2 * math.sin(2.0 * math.pi * index / 4), 0.0]
                 for index in range(4)]


def import_protein(dashboard, monkeypatch, text=PEPTIDE, pdbid='1qj8'):
    """Put a structure in the workspace through the real import path, and answer with its catalogue entry."""
    monkeypatch.setitem(dashboard.app.config, 'PDC_FETCHER', lambda url, body=text: body.encode())
    response = dashboard.client.post('/api/pdc/proteins/import', json={'pdbid': pdbid})
    assert response.status_code == 201, response.get_json()
    return next(entry for entry in dashboard.client.get('/api/pdc/catalog').get_json()['proteins']
                if entry['name'] == pdbid)


TEMPLATE = 'molecules/Swiss-Param/DDM/micelle_template.json'


def get(dashboard, **query):
    """The route, with the panel's own spellings as the query."""
    return dashboard.client.get('/api/pdc/preview/placement?' +
                                '&'.join(f'{key}={value}' for key, value in query.items()))


def strict_loads(text):
    """`json.loads` at a browser's strictness: `NaN` and `Infinity` are not JSON, whatever Python's default accepts.

    Python's `json.loads` reads the bare token `NaN` without complaint, which is why a `nan` number can travel this
    whole path unnoticed by a Python test; a browser's `JSON.parse` throws on it, which is how the panel lost a
    refusal's own sentence. Every body this route answers with is put through this instead.
    """
    def reject(value):
        raise ValueError(f'{value} is not JSON: a browser refuses it')
    return json.loads(text, parse_constant=reject)


def test_a_coarse_grained_bead_with_no_position_refuses_with_a_reason_the_panel_can_read(dashboard, monkeypatch):
    """The user's 4iar through the real route: the answer must carry the gate's sentence *and* be JSON a browser reads.

    martinize2 leaves a CG bead at `nan` where the structure holds no coordinates for the residue it averages (4iar:
    20 of 928). The clearance the placement reported against such a bead was itself a `nan`, and Python's
    `json.dumps` writes that as the bare token `NaN` -- which a browser's `JSON.parse` refuses. The panel's
    `response.json().catch(() => ({}))` then carried on with an empty object, whose absent `valid` read as "the
    builder refuses these inputs" and whose absent `reasons` read as "the build gave no reason": a refusal the
    server never sent, for a picture the server had actually drawn. Both halves are pinned here -- the gate refuses
    with its own count, and what comes back is parseable.
    """
    from detergent_pdc.execution import pdc_preview as preview_module

    beads = [{'residue_id': 1, 'residue': 'PRO', 'name': f'B{index:03d}', 'position': [float(index), 0.0, 0.0]}
             for index in range(1, 5)]
    beads[1]['position'] = [float('nan'), float('nan'), float('nan')]
    monkeypatch.setattr(preview_module, 'coarse_grained',
                        lambda *args, **kwargs: (beads, {'cached': False, 'seconds': 0.5, 'key': 'stub',
                                                         'path': '', 'beads_bytes': 0, 'dropped_residues': [],
                                                         'protein_input': 'protein.pdb', 'command': None}))
    entry = import_protein(dashboard, monkeypatch)

    response = get(dashboard, template=TEMPLATE, protein=entry['name'], pdc_seed=20261013, aggregation_number=12)

    assert response.status_code == 200, 'a refusal is an answer, not a bad request'
    body = strict_loads(response.get_data(as_text=True))
    assert body['valid'] is False and body['pdb'] is None
    assert body['step'] == 'placement', body
    assert [reason for reason in body['reasons'] if 'without a position' in reason], body['reasons']
    assert body['basis']['clearance_nm'] is None, 'an unmeasurable clearance is not reported as a number'
    assert 'NaN' not in response.get_data(as_text=True), 'a body a browser refuses to parse is a body it cannot read'


def test_a_gate_refusal_with_geometry_answers_a_drawable_frame(dashboard, monkeypatch, tmp_path):
    """A placement the gates refuse but which still has centres is a 200 with a frame, marks and no `NaN`.

    The sentence stays the builder's, and the run still refuses (`valid: false`); what changes is that the answer
    carries the frame the placement produced and the marks it recorded, so the panel can draw both. The body is read
    at a browser's strictness because a mark translated into the written frame is still a number a browser must
    parse.

    The template states no molecule length, so the sphere keeps the `radius_nm` floor (3.0 nm) and a 3.2 nm protein
    shell puts every head inside the clearance gate -- the refusal the unit fixture measures, asked here through
    the route.
    """
    from detergent_pdc.execution import pdc_preview as preview_module

    directory = tmp_path / 'template'
    directory.mkdir()
    (directory / 'beads.pdb').write_text('HETATM    1  C1  DDM A   1       0.000   0.000   0.000\n')
    (directory / 'beads.itp').write_text('[ moleculetype ]\nDDM 1\n')
    skeleton = directory / 'micelle_template.json'
    skeleton.write_text(json.dumps({'name': 'DDM', 'residue': 'DDM', 'coordinates': 'beads.pdb',
                                    'topology': 'beads.itp',
                                    'beads': [{'name': 'TAIL1', 'type': 'C1', 'role': 'tail'},
                                              {'name': 'TAIL2', 'type': 'C1', 'role': 'tail'},
                                              {'name': 'HEAD', 'type': 'SN6', 'role': 'head'}]}))
    count = 60
    shell = []
    for index in range(400):
        z = 1.0 - 2.0 * (index + 0.5) / 400
        angle = math.pi * (3.0 - math.sqrt(5.0)) * (index + 0.5)
        shell.append([3.2 * math.sqrt(1.0 - z * z) * math.cos(angle),
                      3.2 * math.sqrt(1.0 - z * z) * math.sin(angle), 3.2 * z])
    beads = [{'residue_id': 1, 'residue': 'PRO', 'name': f'B{index:04d}', 'position': position}
             for index, position in enumerate(shell, start=1)]
    monkeypatch.setattr(preview_module, 'coarse_grained',
                        lambda *args, **kwargs: (beads, {'cached': False, 'seconds': 0.5, 'key': 'stub',
                                                         'path': str(tmp_path), 'beads_bytes': 0,
                                                         'dropped_residues': [], 'protein_input': 'protein.pdb',
                                                         'command': None}))
    entry = import_protein(dashboard, monkeypatch)

    response = get(dashboard, template=str(skeleton), protein=entry['name'], pdc_seed=20261013,
                   aggregation_number=count)

    assert response.status_code == 200, 'a gate refusal with geometry is an answer, not a bad request'
    text = response.get_data(as_text=True)
    body = strict_loads(text)
    assert body['valid'] is False and body['step'] == 'placement'
    assert body['pdb'], 'the refused placement with centres carries the frame it produced'
    assert 'REFUSED PLACEMENT PREVIEW' in body['pdb']
    assert body['reasons'] and 'detergent too close to the protein' in body['reasons'][0]
    basis = body['basis']
    assert basis['problems'], 'the gate recorded the heads it refused'
    assert basis['detergents_placed'] == count and basis['detergents_requested'] == count
    assert basis['box_nm'] and basis['solvent'] is None
    assert basis['solvent_reason'] == 'not drawn: the picture is the dry system the build writes'
    for mark in basis['problems']:
        for axis, value in enumerate(mark['position_nm']):
            assert -1e-6 <= value <= basis['box_nm'][axis] + 1e-6, (mark, basis['box_nm'])
    assert 'NaN' not in text, 'a browser must be able to parse the frame and its marks'


def test_every_answer_this_route_sends_is_json_a_browser_can_parse(dashboard, monkeypatch):
    """No answer may carry `NaN`: the panel can only render what a browser is able to read.

    The valid path and the refusal path are both put through a strict parser, because the token travels as silently
    through Python as it does loudly through `JSON.parse`, and the panel is the thing that pays for it.
    """
    mapping_candidate(dashboard)
    empty_micelle = get(dashboard, template=TEMPLATE, molecule_id='DDM',
                        mapping_candidate='mapping_candidate_fixture.json', aggregation_number=40,
                        placement_mode='lattice', pdc_seed=20261013)
    assert empty_micelle.status_code == 200
    assert strict_loads(empty_micelle.get_data(as_text=True))['valid'] is True

    malformed = get(dashboard, template=TEMPLATE, pdc_seed=20261013, aggregation_number=0)
    assert malformed.status_code == 400
    assert strict_loads(malformed.get_data(as_text=True)).get('error')


def test_a_stated_initial_xy_reaches_the_preview_box_and_is_bounded_like_the_adapter(dashboard):
    """The preview query carries the stated x/y to the same box rule the build uses, and refuses out-of-range values.

    A blank field is the derived footprint; a stated 20 x 21 is wider than the placed micelle's own derived box, so it
    is the cell the preview draws. The adapter's advertised bounds are applied here too (1..50 nm): a preview must
    refuse exactly what a queued run would, in the same terms, or the picture could describe a run that cannot exist.
    """
    mapping_candidate(dashboard)

    body = get(dashboard, template=TEMPLATE, molecule_id='DDM', mapping_candidate='mapping_candidate_fixture.json',
               aggregation_number=40, placement_mode='lattice', pdc_seed=20261013,
               initial_x_nm=20.0, initial_y_nm=21.0, initial_z_nm=40.0).get_json()

    assert body['valid'] is True, body['reasons']
    assert body['basis']['box_nm'][:2] == [20.0, 21.0]
    assert body['basis']['box_nm'][2] == 40.0, 'the preview draws exactly the stated cell, z included'

    for name, bad in (('initial_x_nm', '0.5'), ('initial_y_nm', '50.5'), ('initial_x_nm', 'lots')):
        response = get(dashboard, template=TEMPLATE, molecule_id='DDM',
                       mapping_candidate='mapping_candidate_fixture.json', aggregation_number=40,
                       pdc_seed=20261013, **{name: bad})
        assert response.status_code == 400, (name, bad)
        assert name in response.get_json()['error'], (name, bad)


def test_the_basis_is_the_question_that_was_asked_and_the_cost_says_what_was_paid(dashboard):
    """An empty micelle: no protein, so no coarse-graining at all -- and the cheapest preview the panel has."""
    mapping_candidate(dashboard)

    body = get(dashboard, template=TEMPLATE, molecule_id='DDM', mapping_candidate='mapping_candidate_fixture.json',
               aggregation_number=40, placement_mode='lattice', pdc_seed=20261013,
               box_margin_nm=2.0).get_json()

    assert body['valid'] is True, body['reasons']
    basis = body['basis']
    assert basis['protein'] is None and basis['chains'] == []
    assert basis['aggregation_number'] == 40 and basis['placement_mode'] == 'lattice' and basis['seed'] == 20261013
    assert basis['mapping'] == 'mapping_candidate_fixture.json'
    assert basis['detergent'] == 'DDM' and basis['residue'] == 'DDM' and basis['template'] == 'micelle_template.json'
    assert basis['beads'] == 160 and basis['protein_beads'] == 0
    assert basis['box_nm'] and len(basis['box_nm']) == 3 and basis['clearance_nm'] is None
    assert basis['detergent_representation'] == 'the mapping\u2019s beads'
    assert basis['conformations'] is None, 'no library named is still the template\u2019s one rigid conformation'
    # The placement was gated on the mapping's own bodies, not on the template's all-atom file.
    assert basis['body_profile']['source'] == 'model' and basis['body_profile']['bead_count'] == 4

    assert body['cost']['cg_cached'] is False and body['cost']['coarse_graining_seconds'] == 0
    assert body['cost']['cg_bytes'] == 0 and body['cost']['cg_key'] is None
    assert 'CONECT' in body['pdb'], 'the mapping bonds the beads, and the file carries those records'

    # And the same moleculetype is what colours them: every bead carries its own family's code in the file's
    # b-factor column, and the frame spans more than one family because the mapping's heads are polar (`SP1r`) and
    # its tails apolar (`C1`, `TC4`). A frame the writer was handed no moleculetype for writes the unstated zero for
    # every bead, which is the empty micelle's `family not stated` defect: this is that frame's acceptance, read off
    # the route's own answer.
    families = [int(round(float(line[60:66]))) for line in body['pdb'].splitlines()
                if line.startswith('HETATM') and line[17:20].strip() == 'DET']
    assert families and 0 not in families, f'a bead states no family: {sorted(set(families))}'
    assert len(set(families)) >= 2, sorted(set(families))
    assert {pdc_view.BEAD_FAMILIES.index(pdc_view.bead_family('SP1r')),
            pdc_view.BEAD_FAMILIES.index(pdc_view.bead_family('C1'))} <= set(families), sorted(set(families))

    # Nothing a run reads, and no run: a preview is not a job.
    assert list(dashboard.paths.runs.glob('*')) == [] if dashboard.paths.runs.exists() else True
    assert dashboard.client.get('/api/jobs').get_json()['total'] == 0
    cg = dashboard.paths.workspace / 'preview' / 'cg'
    assert list(cg.glob('*')) == [] if cg.exists() else True, \
        'an empty micelle coarse-grains nothing and the preview draws no solvent'


def test_a_template_the_builder_refuses_is_an_answer_with_no_coordinates(dashboard, tmp_path):
    """`validate_template` stops the build before anything is placed; the panel gets that sentence and no picture."""
    refused = tmp_path / 'skeleton'
    refused.mkdir()
    (refused / 'beads.pdb').write_text('HETATM    1  C1  DDM A   1       0.000   0.000   0.000\n')
    (refused / 'beads.itp').write_text('[ moleculetype ]\nDDM 1\n')
    (refused / 'micelle_template.json').write_text(json.dumps(
        {'name': 'DDM', 'residue': 'DDM', 'coordinates': 'beads.pdb', 'topology': 'beads.itp', 'beads': []}))

    response = get(dashboard, template=str(refused / 'micelle_template.json'), pdc_seed=20261013, aggregation_number=12)

    assert response.status_code == 200, 'a refusal is an answer, not a bad request'
    body = response.get_json()
    assert body['valid'] is False and body['pdb'] is None
    assert body['reasons'] == ['template has no beads']
    assert body['basis']['beads'] is None and body['basis']['box_nm'] is None


def test_an_unknown_protein_is_a_404_and_a_chain_the_file_does_not_name_is_a_400(dashboard, monkeypatch):
    """Both are malformed questions rather than this build's refusals, and each says which."""
    entry = import_protein(dashboard, monkeypatch)

    missing = get(dashboard, template=TEMPLATE, protein='nosuchentry', pdc_seed=20261013, aggregation_number=12)
    assert missing.status_code == 404 and 'nosuchentry' in missing.get_json()['error']

    unknown_chain = get(dashboard, template=TEMPLATE, protein=entry['name'], chains='Z', pdc_seed=20261013,
                        aggregation_number=12)
    assert unknown_chain.status_code == 400
    error = unknown_chain.get_json()['error']
    assert 'names no chain' in error and 'A' in error, error


def test_the_malformed_questions_are_400s_before_anything_is_derived(dashboard, tmp_path):
    """A question that cannot be asked at all is refused with `{error}`, the spelling the estimate route uses."""
    cases = {
        'a missing seed': {'template': TEMPLATE, 'aggregation_number': 12},
        'a seed that is not a number': {'template': TEMPLATE, 'pdc_seed': 'yesterday', 'aggregation_number': 12},
        'a count below one': {'template': TEMPLATE, 'pdc_seed': 20261013, 'aggregation_number': 0},
        'an unknown style': {'template': TEMPLATE, 'pdc_seed': 20261013, 'aggregation_number': 12,
                             'placement_mode': 'shaken'},
        'no template at all': {'pdc_seed': 20261013, 'aggregation_number': 12},
        'a template that is not a file': {'template': 'molecules/Swiss-Param/DDM/nothing.json', 'pdc_seed': 20261013,
                                          'aggregation_number': 12},
        'a mapping that is not a file': {'template': TEMPLATE, 'pdc_seed': 20261013, 'aggregation_number': 12,
                                         'mapping_candidate': 'not_a_candidate.json'},
    }
    for name, query in cases.items():
        response = get(dashboard, **query)
        assert response.status_code == 400, f'{name} was not refused: {response.status_code} {response.get_json()}'
        assert response.get_json().get('error'), name

    assert not (dashboard.paths.workspace / 'preview').exists(), 'nothing is written for a question that cannot be asked'


def test_a_mapping_of_another_molecule_is_refused_rather_than_drawn(dashboard):
    """The picture is drawn from the mapping's own beads: pairing two molecules would draw the wrong one."""
    mapping_candidate(dashboard, molecule_id='Maltose', name='mapping_candidate_maltose.json')

    response = get(dashboard, template=TEMPLATE, molecule_id='DDM', mapping_candidate='mapping_candidate_maltose.json',
                   pdc_seed=20261013, aggregation_number=12)

    assert response.status_code == 400 and 'Maltose' in response.get_json()['error']


@pytest.mark.slow
def test_a_real_cold_and_warm_preview_pay_the_coarse_graining_once(dashboard, monkeypatch):
    """The plan's decision 4, measured through the route: the expensive half is paid per selection, not per question.

    The real martinize2 runs here rather than a stub, because what is being asserted is the *cost the panel reports*
    -- and a report of a cost nobody paid is the kind of number this panel exists not to print. Skipped where the
    tool cannot be resolved, which is this suite's rule for a checkout without the vendored tools.
    """
    if tools.tool_path('martinize2') is None:
        pytest.skip('martinize2 is not resolvable in this workspace')
    entry = import_protein(dashboard, monkeypatch)
    mapping_candidate(dashboard)
    query = {'template': TEMPLATE, 'protein': entry['name'], 'molecule_id': 'DDM',
             'mapping_candidate': 'mapping_candidate_fixture.json', 'aggregation_number': 40, 'pdc_seed': 20261013}

    cold = get(dashboard, **query).get_json()
    warm = get(dashboard, **query).get_json()

    assert cold['valid'] and warm['valid'], cold['reasons']
    assert cold['cost']['cg_cached'] is False and cold['cost']['coarse_graining_seconds'] > 0
    assert warm['cost']['cg_cached'] is True
    assert warm['cost']['coarse_graining_seconds'] < cold['cost']['coarse_graining_seconds']
    assert cold['cost']['cg_key'] == warm['cost']['cg_key']
    assert cold['cost']['cg_bytes'] > 0, 'the cached coarse-grained protein has a size, so the panel can report it'
    assert cold['pdb'] == warm['pdb'], 'the cached beads must give the same frame as the ones the tool wrote'
    assert cold['basis']['protein_beads'] > 0 and cold['basis']['beads'] > cold['basis']['protein_beads']
    assert cold['basis']['clearance_nm'] is not None, 'the sphere placement reports how close it got'
    # The protein's residue numbering survives the cache: the warm derive re-reads the entry's beads, so the number
    # the browser uses to draw only the detergent is the same on the second ask.
    assert cold['basis']['protein_residues'] > 0
    assert warm['basis']['protein_residues'] == cold['basis']['protein_residues']

    # The cache is the workspace's own scratch area, and it is not a run: nothing appears in the runs list.
    assert (dashboard.paths.workspace / 'preview/cg').is_dir()
    assert dashboard.client.get('/api/jobs').get_json()['total'] == 0

def test_a_chain_selection_measures_its_own_shell(dashboard, monkeypatch):
    """Task 3 through the route: selecting one subunit gets the shell that subunit needs, not the complex's.

    The coarse-graining is stubbed with beads that follow the selection, because what is under test is the radius the
    route reports -- `basis.shell_radius_nm` and `basis.radius_source`, the two fields the panel's sentence reads.
    The structure states no membrane, so the placement is the sphere, and its radius is measured from the beads the
    selection coarse-grains to.
    """
    from detergent_pdc.execution import pdc_preview as preview_module

    def stub(cache_root, protein_path, chains, **kwargs):
        selected = [chain for chain in ('A', 'B') if chain in (chains or [])] or ['A']
        beads = []
        for chain in selected:
            shift = 8.0 if chain == 'B' else 0.0
            beads += [{'residue_id': index + 1, 'residue': 'PRO', 'name': f'B{index:03d}',
                       'position': [0.8 * index + shift, 0.0, 0.0]} for index in range(1, 5)]
        return beads, {'cached': True, 'seconds': 0.0, 'key': 'stub', 'path': str(cache_root),
                       'beads_bytes': 0, 'dropped_residues': [], 'protein_input': 'protein.pdb',
                       'command': None}

    monkeypatch.setattr(preview_module, 'coarse_grained', stub)
    entry = import_protein(dashboard, monkeypatch, text=TWO_CHAINS, pdbid='1abc')
    query = {'template': TEMPLATE, 'protein': entry['name'], 'pdc_seed': 20261013, 'aggregation_number': 20}

    whole = get(dashboard, **{**query, 'chains': 'A,B'})
    part = get(dashboard, **{**query, 'chains': 'A'})

    assert whole.status_code == 200 and part.status_code == 200
    both, one = whole.get_json(), part.get_json()
    assert both['valid'] and one['valid'], (both.get('reasons'), one.get('reasons'))
    assert one['basis']['chains'] == ['A'] and both['basis']['chains'] == ['A', 'B']
    part_basis = one['basis']
    assert part_basis['shell_radius_nm'] < both['basis']['shell_radius_nm'], \
        'one subunit of a two-chain complex is a smaller shell'
    assert part_basis['radius_source'] == 'measured' and both['basis']['radius_source'] == 'measured'
    assert part_basis['measured_extent_nm'] < both['basis']['measured_extent_nm']
    assert part_basis['radius_floor_nm'] == both['basis']['radius_floor_nm'], 'the setting is the same floor'
    # The density the panel prints comes from the same volume, and the count is still the user's 20.
    assert part_basis['aggregation_number'] == 20 and part_basis['estimated_density_per_nm3'] > 0


def axially_local_ring(radius_nm=1.0, protrusion_nm=3.0, half_thickness_nm=1.48):
    """A 1.0 nm ring at the mid-plane and a two-atom protrusion at +1.2 nm, inside a stated membrane.

    The protrusion is localized in angle *and* height, which is what makes the belt's axial window observable: a
    narrow window lets the sites above and below it see the ring, a wide one lets the protrusion stand its whole
    sector off.
    """
    records = []
    for index in range(24):
        angle = 2.0 * math.pi * index / 24
        records.append(f'ATOM  {index + 1:5d}  CA  ALA A{index + 1:4d}    '
                       f'{radius_nm * 10.0 * math.cos(angle):8.3f}'
                       f'{radius_nm * 10.0 * math.sin(angle):8.3f}{0.0:8.3f}  1.00  0.00           C')
    for index, degrees in enumerate((-10.0, 10.0), start=25):
        angle = math.radians(degrees)
        records.append(f'ATOM  {index:5d}  CA  ALA A{index:4d}    '
                       f'{protrusion_nm * 10.0 * math.cos(angle):8.3f}'
                       f'{protrusion_nm * 10.0 * math.sin(angle):8.3f}{12.0:8.3f}  1.00  0.00           C')
    return (f'REMARK      1/2 of bilayer thickness:   {half_thickness_nm * 10.0:5.1f}\n'
            + '\n'.join(records) + '\nEND\n')


#: The ring's own atoms, in nanometres, as the stubbed coarse-graining answers with them.
AXIALLY_LOCAL_RING = ([[1.0 * math.cos(2.0 * math.pi * index / 24), 1.0 * math.sin(2.0 * math.pi * index / 24), 0.0]
                       for index in range(24)]
                      + [[3.0 * math.cos(math.radians(degrees)), 3.0 * math.sin(math.radians(degrees)), 1.2]
                         for degrees in (-10.0, 10.0)])


def test_the_belt_packing_settings_travel_through_the_preview(dashboard, monkeypatch):
    """`min_body_gap_nm` and `belt_axial_window_nm` reach the placement the route answers with.

    The protein is the axially-local ring: the window is observable in the mean surface the belt reports, and both
    settings are recorded in the basis. Each pair of requests differs only in the settings under test, and both are
    accepted -- the route's answer is the builder's own, not a re-derivation.
    """
    from detergent_pdc.execution import pdc_preview as preview_module

    def stub(cache_root, protein_path, chains, **kwargs):
        beads = [{'residue_id': index + 1, 'residue': 'PRO', 'name': f'B{index + 1:03d}',
                  'position': list(position)} for index, position in enumerate(AXIALLY_LOCAL_RING)]
        return beads, {'cached': True, 'seconds': 0.0, 'key': 'stub', 'path': str(cache_root),
                       'beads_bytes': 0, 'dropped_residues': [], 'protein_input': 'protein.pdb',
                       'structure': str(protein_path), 'command': None}

    monkeypatch.setattr(preview_module, 'coarse_grained', stub)
    entry = import_protein(dashboard, monkeypatch, text=axially_local_ring(), pdbid='1axl')
    # The parking pass is off for this comparison: it would move the protruding sites and hide the window's effect
    # on the mean surface, which is what this test measures.
    query = {'template': TEMPLATE, 'protein': entry['name'], 'pdc_seed': 20261013, 'aggregation_number': 40,
             'belt_outlier_distance_nm': 0}

    narrow = get(dashboard, **query)
    wide = get(dashboard, **{**query, 'belt_axial_window_nm': 5.0})
    ungated = get(dashboard, **{**query, 'min_body_gap_nm': 0.0})

    assert narrow.status_code == wide.status_code == ungated.status_code == 200
    plain, inflated, no_gate = narrow.get_json(), wide.get_json(), ungated.get_json()
    assert plain['valid'] and inflated['valid'] and no_gate['valid'], \
        (plain.get('reasons'), inflated.get('reasons'), no_gate.get('reasons'))
    assert plain['basis']['placement_shape'] == inflated['basis']['placement_shape'] == 'belt-cylinder'
    assert plain['basis']['axial_window_nm'] == 0.75 and plain['basis']['min_body_gap_nm'] == 0.3
    assert inflated['basis']['axial_window_nm'] == 5.0, 'the wide window is the one the belt was drawn under'
    assert inflated['basis']['band_radius_nm'] > plain['basis']['band_radius_nm'], \
        'a wider axial window lets the protrusion stand more of its sector off'
    assert no_gate['basis']['min_body_gap_nm'] == 0.0, '0 is the body gate switched off'
    assert no_gate['basis']['axial_window_nm'] == 0.75, 'and the other setting is unchanged'
    # No mapping on this form: the build stamps one centre per molecule, so the gate is the head site and says so.
    assert plain['basis']['body_profile'] is None
    assert 'centre per molecule' in plain['basis']['body_profile_reason']


def test_the_belt_gap_moves_the_preview_belt_out_by_the_gap(dashboard, monkeypatch):
    """The run's belt-protein gap travels through the preview too: the picture is the build's own geometry.

    The protein states a membrane, so the placement is the belt about its measured cylinder; the coarse-graining is
    stubbed with the ring's own atoms because what is under test is the radius the route reports. `belt_gap_nm`
    changes nothing else in the request, and a positive gap moves `basis.band_radius_nm` out by exactly that gap.
    """
    from detergent_pdc.execution import pdc_preview as preview_module

    def stub(cache_root, protein_path, chains, **kwargs):
        beads = [{'residue_id': index + 1, 'residue': 'PRO', 'name': f'B{index + 1:03d}',
                  'position': list(position)} for index, position in enumerate(MEMBRANE_RING)]
        return beads, {'cached': True, 'seconds': 0.0, 'key': 'stub', 'path': str(cache_root),
                       'beads_bytes': 0, 'dropped_residues': [], 'protein_input': 'protein.pdb',
                       'structure': str(protein_path), 'command': None}

    monkeypatch.setattr(preview_module, 'coarse_grained', stub)
    entry = import_protein(dashboard, monkeypatch, text=membrane_ring(), pdbid='1mem')
    query = {'template': TEMPLATE, 'protein': entry['name'], 'pdc_seed': 20261013, 'aggregation_number': 12}

    base = get(dashboard, **query)
    gapped = get(dashboard, **{**query, 'belt_gap_nm': 1.0})

    assert base.status_code == 200 and gapped.status_code == 200
    plain, offset = base.get_json(), gapped.get_json()
    assert plain['valid'] and offset['valid'], (plain.get('reasons'), offset.get('reasons'))
    assert plain['basis']['placement_shape'] == offset['basis']['placement_shape'] == 'belt-cylinder'
    assert plain['basis']['band_radius_nm'] == pytest.approx(3.2), 'the measured cylinder decides over the floor'
    assert offset['basis']['band_radius_nm'] == pytest.approx(plain['basis']['band_radius_nm'] + 1.0), \
        'the preview places its belt on the surface the run asked for'


@pytest.mark.xfail(strict=True, reason='route passes explicit false for absent prepare_protein, overriding adapter default true; reproduced at HEAD 837be7c')
def test_the_route_reads_the_preparation_choice_and_refuses_a_value_that_is_not_one(dashboard, monkeypatch):
    """The plan's step 1 is a choice the panel states, so the route reads it -- and a non-answer is not one.

    Three answers, and each is a different claim: absent is the adapter's own default (off, so an existing caller's
    preview is unchanged), `true` reaches the service as the choice it is, and a value that is neither is a *malformed
    request* rather than a yes -- a route that read `maybe` as one of them would put a control on screen that means
    the opposite of what it says.
    """
    from detergent_pdc.execution import pdc_preview as preview_module

    beads = [{'residue_id': 1, 'residue': 'PRO', 'name': f'B{index:03d}',
              'position': [0.3 * index, 0.0, 0.0]} for index in range(1, 5)]
    monkeypatch.setattr(preview_module, 'coarse_grained',
                        lambda *args, **kwargs: (beads, {'cached': False, 'seconds': 0.5, 'key': 'stub',
                                                         'path': '', 'beads_bytes': 0, 'dropped_residues': [],
                                                         'protein_input': 'protein.pdb',
                                                         'structure': str(kwargs.get('protein_path') or ''),
                                                         'command': None,
                                                         'prepare': None, 'prepare_seconds': 0.0}))
    entry = import_protein(dashboard, monkeypatch)
    query = {'template': TEMPLATE, 'protein': entry['name'], 'pdc_seed': 20261013, 'aggregation_number': 12}

    default = get(dashboard, **query)
    assert default.status_code == 200 and default.get_json()['valid'] is True, default.get_data(as_text=True)
    # On by default: a deposited file with incomplete side chains coarse-grains into beads with no position, and the
    # placement refuses that build -- so the run that skips the step is the exception.
    assert default.get_json()['basis']['prepare_protein'] is True

    asked = get(dashboard, **{**query, 'prepare_protein': 'true'})
    assert asked.status_code == 200 and asked.get_json()['valid'] is True, asked.get_data(as_text=True)
    assert asked.get_json()['basis']['prepare_protein'] is True

    malformed = get(dashboard, **{**query, 'prepare_protein': 'maybe'})
    assert malformed.status_code == 400
    assert 'prepare_protein' in malformed.get_json()['error']

    none = get(dashboard, template=TEMPLATE, pdc_seed=20261013, aggregation_number=12, prepare_protein='true')
    assert none.status_code == 400
    assert 'structure' in none.get_json()['error'], 'a step about a protein cannot be asked for with none'


# --- the template's one body, or the library's drawn ones ----------------------------------------------

LIBRARY_MAPPING = 'mapping_candidate_library.json'


def write_library_mapping(dashboard):
    directory = dashboard.paths.mapping_drafts
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / LIBRARY_MAPPING
    path.write_text(json.dumps(library_mapping()))
    return path


def stored_library(dashboard, *, mapping_sha256=None):
    """A library in the workspace's store, built from the shared fixture run's real tiny trajectory."""
    mapping = write_library_mapping(dashboard)
    source = conformation_fixtures.run_tree(dashboard.paths.workspace,
                                            mapping_sha256=mapping_sha256 or files.sha256(mapping))
    library = conformations.resolve(dashboard.paths.workspace,
                                    {'runs': [source['run_id']], 'size': 2, 'seed': 0}, build=True)
    return source, library


def preview_with_library(dashboard, spec, **overrides):
    """The route the panel calls, with the spec URL-encoded the way the panel sends it."""
    query = {'template': TEMPLATE, 'molecule_id': 'DDM', 'mapping_candidate': LIBRARY_MAPPING,
             'aggregation_number': 12, 'pdc_seed': 20261013, 'placement_mode': 'lattice',
             'conformation_library': json.dumps(spec) if not isinstance(spec, str) else spec}
    query.update(overrides)
    return dashboard.client.get('/api/pdc/preview/placement',
                                query_string={key: value for key, value in query.items() if value is not None})


def test_a_preview_with_a_stored_library_draws_whole_drawn_bodies_and_names_the_library(dashboard):
    """The card's picture is the library's bodies, and what it reports is the resolved copy -- never coordinates.

    Twelve sites and eleven beads each is the acceptance for "drawn bodies were placed": one template repeated would
    be eleven atoms too, but a run with no library draws *centres*; the residue count and the bead count together say
    the mapping's molecule stood at every site, and `basis.conformations` says which library it came from.
    """
    source, library = stored_library(dashboard)

    response = preview_with_library(dashboard, {'key': library.key, 'sha256': library.sha256})

    assert response.status_code == 200, response.get_data(as_text=True)
    body = response.get_json()
    assert body['valid'] is True, body.get('reasons')
    assert body['basis']['conformations'] == {'key': library.key, 'size': 2, 'mode': 'reference',
                                              'sources': [source['run_id']]}
    assert body['cost']['conformations_cached'] is True, 'a reference library is never rebuilt'
    assert body['cost']['conformations_seconds'] >= 0
    atoms = [line for line in body['pdb'].splitlines()
             if line.startswith('HETATM') and line[17:20].strip() == 'DET']
    assert len(atoms) == 12 * len(conformation_fixtures.BEADS), 'the whole drawn body stands at every site'
    assert len({line[22:26] for line in atoms}) == 12, 'each site is its own detergent residue'


def test_a_library_that_is_not_the_runs_detergent_is_an_answer_not_a_bad_request(dashboard):
    """A stored library built with another mapping is refused before a picture, with the package's own sentence."""
    mapping = write_library_mapping(dashboard)
    source = conformation_fixtures.run_tree(dashboard.paths.workspace, mapping_sha256='f' * 64)
    library = conformations.resolve(dashboard.paths.workspace,
                                    {'runs': [source['run_id']], 'size': 2, 'seed': 0}, build=True)
    assert files.sha256(mapping) != library.mapping_sha256

    response = preview_with_library(dashboard, {'key': library.key, 'sha256': library.sha256})

    assert response.status_code == 200, 'a refusal is an answer, not a bad request'
    body = response.get_json()
    assert body['valid'] is False and body['pdb'] is None
    assert body['step'] == 'conformation library'
    assert any('mapping' in reason for reason in body['reasons']), body['reasons']


def test_a_preview_that_names_a_library_without_a_mapping_says_what_is_missing(dashboard):
    """The library is matched against the mapping's model; a form with none has nothing to match or to shape."""
    response = preview_with_library(dashboard, {'runs': ['b920391735dd'], 'size': 2},
                                    mapping_candidate=None, molecule_id=None)

    assert response.status_code == 200
    body = response.get_json()
    assert body['valid'] is False and body['pdb'] is None
    assert body['step'] == 'conformation library'
    assert any('mapping' in reason for reason in body['reasons']), body['reasons']
    assert body['basis']['conformations'] is None


def test_a_malformed_library_specification_is_a_400_that_says_what_was_wrong(dashboard):
    """Text that is not JSON is a malformed request; JSON of the wrong shape is the package's ValueError, also 400.

    Neither is a builder refusal: the science is not in question, only the value the panel sent -- so the answer is
    the route's own `{error}` spelling, never a `valid: false` frame that says a build refused something.
    """
    for spec in ('this is not json',
                 json.dumps({'runs': []}),
                 json.dumps({'key': 'not-hex', 'sha256': 'f' * 64}),
                 json.dumps({'runs': ['b920391735dd'], 'size': 0})):
        response = preview_with_library(dashboard, spec)
        assert response.status_code == 400, (spec, response.status_code, response.get_json())
        assert response.get_json().get('error'), spec


def test_a_shaped_cell_reaches_the_preview_and_ignores_the_rectangular_lengths(dashboard):
    """The shape is the validation panel's four cells: one derived edge d, the vectors, and no rectangular lengths."""
    mapping_candidate(dashboard)
    body = get(dashboard, template=TEMPLATE, molecule_id='DDM',
               mapping_candidate='mapping_candidate_fixture.json', aggregation_number=40,
               placement_mode='lattice', pdc_seed=20261013, box_shape='octahedron',
               initial_x_nm=20.0, initial_y_nm=21.0, initial_z_nm=40.0).get_json()

    assert body['valid'] is True, body['reasons']
    basis = body['basis']
    assert basis['box_shape'] == 'octahedron'
    assert len(set(basis['box_nm'])) == 1, 'the shaped cell has one edge d, not three stated lengths'
    assert basis['box_minimum_image_nm'] == basis['box_nm'][0]
    assert len(basis['box_vectors_nm']) == 3
    assert any(abs(value) > 1e-9 for vector in basis['box_vectors_nm'] for value in vector[1:]), \
        'the shaped cell is not the diagonal rectangular one'

    refused = get(dashboard, template=TEMPLATE, molecule_id='DDM',
                  mapping_candidate='mapping_candidate_fixture.json', aggregation_number=40,
                  pdc_seed=20261013, box_shape='dodecahedron-square')
    assert refused.status_code == 400
    assert 'box shape' in refused.get_json()['error']
