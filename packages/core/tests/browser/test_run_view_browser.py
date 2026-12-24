"""The Run view panel, driven in a browser: one run, its own structures and its CG chain segments.

Every run here is a fixture this test builds in its own workspace -- nothing reads the developer's `workspace/`,
which holds surviving runs as evidence rather than as a fixture. The structures are the *shape* a live run has
(the plans' own layout: `stages/07_reference/lig.gro` for an AA run, `stages/2_mapping/mapped.gro` plus a bead PDB
for a CG one), and every number asserted is read back off the component the viewer loaded rather than off the
parameters the panel asked for.

Two of the four traps the plan measured are proved here, on real NGL objects:

1. **A CG file that carries `CONECT` must be loaded with the bond inference OFF.** The vendored build parses
   `CONECT` into its `bondStore` and *then* still runs its distance guess (`inferBonds` defaults to `'all'`), so a
   file whose model bonds 7 ways is drawn 14 ways unless the guard is on. The assertion is the drawn bond count and
   the pairs, read from `structure.bondStore` -- not the flag that was sent.
2. **Coarse-grained beads must be drawn at the radii the model's size classes give them**, through the one helper
   `ngl-beads.js` holds, not at their stand-in element's. The radii are read back off the loaded structure, the way
   the Run view's own structure test reads them, and held to the model's own table times this panel's own display
   scale -- both numbers asserted, so neither the table nor the read can drift.
"""
import re
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import expect

from tests.harness import browser

AA_RUN = 'aa00aa000001'
CG_RUN = 'cc00cc000002'
PDC_RUN = 'dd00dd000004'
OSMOTIC_RUN = 'ee00ee000005'
#: A second protein-detergent run, for the tests that need the monitor to hold one run and then another.
PDC_OTHER = 'dd00dd000008'
#: A protein-detergent run whose stage files are planted, so `/api/jobs/<id>/trajectory` answers from them.
PDC_SEGMENTS_RUN = 'dd00dd000009'
#: A single-molecule run holding one trajectory, whose `single()` entry is named by its layout role.
ONE_TRAJECTORY_RUN = 'aa00aa00000a'
#: A coarse-grained run that holds no moleculetype: the state the structure route has to report rather than guess
#: bonds for. Planted by its own test, because the chooser's tests count the runs in the shared seed.
NO_TOPOLOGY_RUN = 'aa00aa000007'

BEADS = ('B01', 'B02', 'B03', 'B04', 'B05', 'B06', 'B07', 'B08')
#: The Martini 3 polarity family code the fixture's own moleculetype states: every bead is an `SP1r`, which is polar,
#: and a viewer colours from this column (`ngl-beads.js`'s `BEAD_FAMILY_ORDER`).
FAMILY_CODE = 3
#: The sizes the fixture's own `model.json` states: the maltose mapping's classes, six S and the two virtual sites T.
SIZES = {'B01': 'S', 'B02': 'S', 'B03': 'S', 'B04': 'T', 'B05': 'S', 'B06': 'S', 'B07': 'S', 'B08': 'T'}
#: The stand-in element each class is written with in a bead file's element column (`models/compositions/topology.py`).
ELEMENTS = {'R': 'C', 'S': 'N', 'T': 'H'}
#: Martini 3's molecular-volume classes in nanometres, the table `models/sugars/recognition.py` and `ngl-beads.js`
#: both hold. Written out here so this file fails if either drifts.
RADII_NM = {'R': 0.264, 'S': 0.230, 'T': 0.191}
NANOMETRE_TO_ANGSTROM = 10.0
#: The scale this panel draws beads at (`run-view.js`'s `BEAD_SCALE`): the model's own radius times this, for
#: reading only. Written out here so the display size has to be changed in two places, and so the assertion below
#: names both numbers -- the model's radius and the multiplier -- rather than folding them into one.
DRAWN_BEAD_SCALE = 0.3
#: The mapped model's own coordinates (`stages/2_mapping/mapped.gro`), in nanometres, one per bead.
MAPPED_NM = ((1.069, 1.486, 0.935), (1.226, 1.382, 1.177), (1.034, 1.180, 1.111), (1.109, 1.349, 1.074),
             (1.369, 1.334, 1.403), (1.436, 1.083, 1.494), (1.151, 1.058, 1.521), (1.318, 1.158, 1.473))
#: The seven edges the mapped model's own `LIG1.itp` declares: one `[ bonds ]` line and six `[ constraints ]`.
MODEL_BONDS = ((1, 2), (1, 3), (2, 3), (2, 5), (5, 6), (5, 7), (6, 7))
MODEL_JSON = {'name': 'fixture mapping', 'status': 'candidate-unvalidated',
              'beads': [{'name': f'S{index}', 'size': SIZES[name], 'export_name': name}
                        for index, name in enumerate(BEADS, 1)]}


def aa_gro():
    """The AA reference solute: five atoms, coordinates only -- a `.gro` carries no bond records."""
    rows = ['fixture AA reference', '    5']
    for index, xyz in enumerate(((0.0, 0.0, 0.0), (0.15, 0.0, 0.0), (0.30, 0.0, 0.0), (0.45, 0.0, 0.0),
                                 (0.0, 0.11, 0.0)), 1):
        name = 'C%d' % index if index < 5 else 'H1'
        rows.append(f'{1:5d}{"LIG":<5}{name:>5}{index:5d}' + ''.join(f'{value:8.3f}' for value in xyz))
    rows.append('   1.00000   1.00000   1.00000')
    return '\n'.join(rows) + '\n'


def aa_pdb():
    """The molecule input: all-atom, no `CONECT`, so the viewer's own distance guess is the one left on."""
    lines = ['TITLE     fixture molecule input']
    for index, xyz in enumerate(((0.000, 0.000, 0.000), (1.400, 0.000, 0.000), (2.800, 0.000, 0.000),
                                 (4.200, 0.000, 0.000), (0.000, 1.100, 0.000)), 1):
        element = 'H' if index == 5 else 'C'
        name = 'H1' if index == 5 else f'C{index}'
        lines.append(f'ATOM  {index:5d} {name:>4} LIG A   1    '
                     + ''.join(f'{value:8.3f}' for value in xyz) + f'  1.00  0.00          {element:>2}')
    return '\n'.join(lines + ['END']) + '\n'


def bead_pdb(coordinates=None, conect=True):
    """A bead file: the eight mapped beads, each written with the stand-in element of its own size class.

    With `conect` the model's seven edges are written as `CONECT` records -- the file `models/mappings/
    overlay3d.py` and the PDC writer both produce, and the one the guard exists for. Without them it is a file
    that carries coordinates only, which is what a viewer would otherwise guess bonds for.
    """
    coordinates = coordinates or [(x * NANOMETRE_TO_ANGSTROM, y * NANOMETRE_TO_ANGSTROM, z * NANOMETRE_TO_ANGSTROM)
                                  for x, y, z in MAPPED_NM]
    lines = ['REMARK 950 TEST BEAD FRAME, ELEMENTS ARE THE SIZE CLASS STAND-IN']
    for index, (name, xyz) in enumerate(zip(BEADS, coordinates), 1):
        element = ELEMENTS[SIZES[name]]
        lines.append(bead_record(index, name, xyz, element))
    if conect:
        lines += [f'CONECT{first:5d}{second:5d}' for first, second in MODEL_BONDS]
    return '\n'.join(lines + ['END']) + '\n'


def bead_record(serial, name, xyz, element, *, residue='DET', family=FAMILY_CODE):
    """One bead's `HETATM` line in the producer's own columns (`pdc_view.system_pdb`): the size-class element
    stand-in at 77-78 and the family code at 61-66.

    Written from one place because the columns are the point: a fixture whose records sit a column off the standard
    still *looks* like a PDB and carries a family code that no reader can find -- which is exactly what this
    fixture did until a test measured the colours it produced rather than the text it wrote.
    """
    x, y, z = xyz
    return (f'HETATM{serial:5d} {name:<4s} {residue:>3s} A{1:4d}    {x:8.3f}{y:8.3f}{z:8.3f}'
            f'{1.0:6.2f}{float(family):6.2f}          {element:>2s}')


def plant(dashboard, run_id, record, files):
    """Insert one run and write its files, the way `seed` does -- for a run only this test needs.

    `seed` is shared by the whole file and several tests count the runs it creates, so a run that belongs to one
    test is built by that test rather than added to the common workspace.
    """
    owner = dashboard.coordinator
    owner.database().insert(record)
    for path, text in files.items():
        target = owner.RUNS / run_id / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)


def protein_detergent_pdb():
    """A run structure as the writer serves one: four protein beads (`PRO`, two backbone and two side chain) and four
    detergent beads (`DET`).

    The two residue names are the writer's own (`structures.py`'s `PROTEIN_RESIDUE`/`DETERGENT_RESIDUE`), and they
    are the only thing that tells the picture which beads are the subject and which are the micelle; the backbone
    bead's name (`BB`) is what tells it which protein beads are the fold's outline.
    """
    rows = ['REMARK 950 TEST PROTEIN-DETERGENT STRUCTURE']
    serial = 1
    for name in ('BB', 'SC1', 'BB', 'SC1'):
        rows.append(bead_record(serial, name, (serial * 3.0, 0.0, 0.0), 'C', residue='PRO', family=FAMILY_CODE))
        serial += 1
    for _ in range(4):
        rows.append(bead_record(serial, 'S1A', (serial * 3.0, 0.0, 0.0), 'C', residue='DET', family=FAMILY_CODE))
        serial += 1
    # The bonds a protein chain states between its backbone and side-chain beads: the ones a two-selection picture
    # silently dropped, because a representation draws bonds only between its own selected atoms.
    rows += [f'CONECT{first:5d}{second:5d}' for first, second in ((1, 2), (2, 3), (3, 4))]
    return '\n'.join(rows + ['END']) + '\n'


def schematic_pdb():
    """A protein-detergent frame with the two bead roles the schematic view has to tell apart: a head group, a
    virtual site typed C, and an aliphatic tail."""
    rows = ['REMARK 950 TEST SCHEMATIC STRUCTURE']
    serial = 1
    for name in ('BB', 'SC1', 'BB', 'SC1'):
        rows.append(bead_record(serial, name, (serial * 3.0, 0.0, 0.0), 'C', residue='PRO', family=0))
        serial += 1
    # One detergent molecule: two head beads, a TC4 virtual site (C family, not a tail) and two tail beads.
    for name, family in (('S1A', 3), ('S1B', 3), ('S1VS', 1), ('TL1', 1), ('TL2', 1)):
        element = 'H' if name == 'S1VS' else 'C'
        rows.append(bead_record(serial, name, (serial * 3.0, 0.0, 0.0), element, residue='DET', family=family))
        serial += 1
    # A backbone-backbone bond and the protein's backbone-to-side-chain bonds, then the detergent's head-head,
    # head-site, head-tail and tail-tail bonds. The head-tail edge is the one a tail-only licorice selection would
    # leave disconnected.
    rows += [f'CONECT{first:5d}{second:5d}' for first, second in
             ((1, 2), (1, 3), (2, 3), (3, 4), (5, 6), (6, 7), (6, 8), (8, 9))]
    return '\n'.join(rows + ['END']) + '\n'


def job(run_id, run_type, label, created, **extra):
    return {'id': run_id, 'run_type': run_type, 'label': label, 'created': created, 'status': 'completed',
            'molecule_name': label.split()[0], 'detergent': 'Sucrose', 'method': 'fast_forward'} | extra


def seed(dashboard):
    """Every run this file reads, built in the test's own workspace with the files each one holds."""
    owner = dashboard.coordinator
    rows = {
        AA_RUN: (job(AA_RUN, 'aa_only', 'Sucrose AA reference', '2026-10-01T10:00:00+00:00'),
                 {'stages/07_reference/lig.gro': aa_gro(),
                  'stages/common/molecule/MMFF/lig1.pdb': aa_pdb()}),
        CG_RUN: (job(CG_RUN, 'cg', 'Maltose CG consistency', '2026-10-02T10:00:00+00:00'),
                 {'stages/2_mapping/mapped.gro': mapped_gro(),
                  'stages/2_mapping/model.json': json_text(MODEL_JSON),
                  'stages/3_initial_CG/LIG1.itp': moleculetype(),
                  'stages/3_initial_CG/LIG1.pdb': bead_pdb(),
                  'stages/4_CG_sim/CG_prod.gro': mapped_gro(),
                  'stages/5_assessment/score_matrix_LIG1.png': 'not really a png, but the figures route lists it'}),
        PDC_RUN: (job(PDC_RUN, 'pdc', 'Complex build 1', '2026-10-04T10:00:00+00:00'),
                  {'stages/1_system/system.gro': mapped_gro()}),
        OSMOTIC_RUN: (job(OSMOTIC_RUN, 'osmotic', 'Osmotic series', '2026-10-05T10:00:00+00:00'), {}),
    }
    for run_id, (record, files) in rows.items():
        owner.database().insert(record)
        for path, text in files.items():
            target = owner.RUNS / run_id / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)


def json_text(payload):
    import json
    return json.dumps(payload, indent=2)


def mapped_gro():
    rows = ['Written by MDAnalysis', '    8']
    for index, (name, xyz) in enumerate(zip(BEADS, MAPPED_NM), 1):
        rows.append(f'{1:5d}{"LIG1":<5}{name:>5}{index:5d}' + ''.join(f'{value:8.3f}' for value in xyz))
    rows.append('   2.48092   2.48092   2.48092')
    return '\n'.join(rows) + '\n'


def six_bead_gro():
    """The extension's system after the removal path: fewer atoms than the legs before it, which is the boundary."""
    rows = ['Written by MDAnalysis', '    6']
    for index, (name, xyz) in enumerate(zip(BEADS[:6], MAPPED_NM[:6]), 1):
        rows.append(f'{1:5d}{"LIG1":<5}{name:>5}{index:5d}' + ''.join(f'{value:8.3f}' for value in xyz))
    rows.append('   2.48092   2.48092   2.48092')
    return '\n'.join(rows) + '\n'


def moleculetype():
    """The run's own `stages/3_initial_CG/LIG1.itp`: the eight mapped beads' names in the mapped file's own order,
    and the seven bonded terms that hold them -- three the head ring is pinned by, four the run bonds.

    A run's moleculetype is what states a coarse-grained model's connectivity, which is why the structure route
    reads it: the panel's picture is drawn from that answer rather than from a distance guess.
    """
    atoms = '\n'.join(f'{index} SP1r 1 LIG1 {name} {index} 0 54' for index, name in enumerate(BEADS, 1))
    ring, chains = MODEL_BONDS[:3], MODEL_BONDS[3:]
    constraints = '\n'.join(f'{first} {second} 1 0.361013007037' for first, second in ring)
    bonds = '\n'.join(f'{first} {second} 1 0.429374836245 5000' for first, second in chains)
    return ("; the run's own bonded draft\n[ moleculetype ]\nLIG1 1\n\n"
            f'[ atoms ]\n{atoms}\n\n[ constraints ]\n{constraints}\n\n[ bonds ]\n{bonds}\n')


#: What the readout under the canvas reports, read off the component the viewer loaded -- never off the parameters
#: the panel sent. `atom.radius` is the value `applyBeadRadii` put on the structure, in angstroms.
MEASURE = """
() => {
  const host = document.querySelector('#run-view-viewer-A');
  const component = host.runViewStage.compList[0];
  const structure = component.structure;
  const radii = [];
  for (let index = 0; index < structure.atomCount; index += 1) {
    radii.push(structure.getAtomProxy(index).radius);
  }
  const store = structure.bondStore;
  const pairs = [];
  for (let index = 0; index < store.count; index += 1) {
    const first = store.atomIndex1[index] + 1;
    const second = store.atomIndex2[index] + 1;
    pairs.push(first < second ? [first, second] : [second, first]);
  }
  return {
    atoms: structure.atomCount, radii: radii, bonds: store.count, pairs: pairs,
    readout: document.querySelector('#run-view-readout-A').textContent,
    // The caption is the panel's own statement of which file this component is (`<run> · <path> · <kind>`), so an
    // assertion on it says the structure just read belongs to that path rather than to whatever was drawn before.
    caption: document.querySelector('#run-view-what-A').textContent,
  };
}
"""


def open_panel(page, live_page, workspace='detergent-validation', run=None):
    query = f'?run={run}' if run else ''

    def ready(page):
        expect(page.locator('#runview')).to_be_visible()
        # The two sub-panels below each canvas sit collapsed -- that is the layout's own claim, and a reader opens the
        # one they want. A test that reads or clicks inside one opens it first, through the same `<details>` element.
        for panel in ('holds-details', 'segments-details'):
            page.locator(f'#run-view-{panel}-A').evaluate('el => { el.open = true; }')

    return browser.open_panel(page, live_page.base_url, f'/{workspace}/run-view{query}', ready=ready)


def mark_stage(page):
    """Mark the component on the stage, so the *next* render can be told from the one already drawn.

    Call it after `open_panel` has settled and *before* the row is clicked. `draw()`
    (`dashboard/web/static/js/run-view-monitor.js`) clears the stage with `removeAllComponents()` and then builds
    the next component with `loadFile`, so a mark put on the current component cannot survive a real redraw, and the
    window between the clear and the load has no `compList[0]` at all. That is the per-*draw* discriminator.

    A per-*file* one cannot do this job: a row naming the file already on the stage (`stages/07_reference/lig.gro`
    under an AA run, drawn by `loadRun` on open) leaves the caption unchanged, so a wait on that path, or on an atom
    count those two files share, is satisfied before the click and never pins anything.
    """
    marked = page.locator('#run-view-viewer-A').evaluate("""el => {
      const stage = el.runViewStage;
      const first = stage && stage.compList && stage.compList[0];
      if (!stage || !first) return false;
      first.__stale = true;
      stage.__freshOwed = true;
      return true;
    }""")
    assert marked, 'mark_stage needs a component on the stage to mark, or the wait after it cannot tell a redraw'


def wait_for_component(page, atoms=None, drawn=None, fresh=False):
    """Wait for the component the viewer loaded -- and, when named, for *that file's* render and a *new* component.

    `atoms` alone is not a wait for a click on a second row. The panel's `draw()` clears the stage with
    `removeAllComponents()` and only then awaits `loadFile`, so between those two a predicate over
    `compList[0].structure` sees nothing at all, and before the clear it sees the structure that was already
    drawn -- which is the same eight beads here (`stages/2_mapping/mapped.gro` and
    `stages/3_initial_CG/LIG1.pdb` are both eight-bead files with seven bonds), so an atom count is satisfied
    by the previous file and the click is never waited for.

    `drawn` names the file the finished render has to be, read off the panel's own caption. `draw()` writes
    `Loading <path>…` *before* it touches the stage and `<run> · <path> · <kind>` after `loadFile` resolves, so the
    caption is compared as its own segments: a substring test over the whole line would also match a run id or a
    kind that happens to contain the text. This is file-level proof, and by construction it cannot discriminate a
    redraw of the file already drawn -- that is `fresh`'s job.

    `fresh` requires the component `mark_stage` marked to be *gone*: a new component, built by `loadFile`, carries
    no mark. It is what pins a click whose row names the file already on the stage, and it fails in the clear window
    (`compList[0]` undefined) rather than reading the previous render. `fresh` without a mark is a test bug and is
    reported as one instead of waiting thirty seconds for a predicate that can only pass early.
    """
    if fresh:
        owed = page.locator('#run-view-viewer-A').evaluate("el => !!el.runViewStage?.__freshOwed")
        assert owed, 'fresh=True must follow mark_stage(page); nothing was marked for it to displace'
    if drawn is not None:
        page.wait_for_function(
            """path => {
                 const caption = document.querySelector('#run-view-what-A');
                 const segments = (caption ? caption.textContent : '').split(' · ');
                 return segments.length >= 3 && segments[1] === path;
               }""",
            arg=drawn, timeout=30000)
    if fresh:
        page.wait_for_function(
            """() => {
                 const stage = document.querySelector('#run-view-viewer-A')?.runViewStage;
                 const first = stage?.compList?.[0];
                 if (!stage || !stage.__freshOwed || !first || first.__stale) return false;
                 stage.__freshOwed = false;
                 return true;
               }""",
            timeout=30000)
    page.wait_for_function(
        "() => document.querySelector('#run-view-viewer-A')?.runViewStage?.compList?.[0]?.structure",
        timeout=30000)
    if atoms is not None:
        # Optional chaining all the way: between `removeAllComponents()` and the load resolving, `compList[0]` is
        # undefined, and a predicate that throws is not a wait -- Playwright reports it instead of retrying.
        page.wait_for_function(
            "() => document.querySelector('#run-view-viewer-A')?.runViewStage?.compList?.[0]?.structure?.atomCount"
            f" === {atoms}",
            timeout=30000)


def select_row(page, text):
    row = page.locator('#run-view-holds-A tr').filter(has_text=text)
    expect(row).to_have_count(1)
    row.click()


# ---------------------------------------------------------------------------------------------------- the registrations


def test_the_panel_renders_in_both_workspaces_and_no_other_label_moved(dashboard, live_page):
    """Validation gains a tab and simulations gains one; every other panel's label is untouched."""
    seed(dashboard)
    page, errors = live_page
    open_panel(page, live_page)

    expect(page.locator('#subtabs .subtab')).to_have_count(8)
    expect(page.locator('#subtabs .subtab[aria-selected=true]')).to_contain_text('Run view')
    for label in ('Runs', 'New run', 'Auto Param.', 'Optimisation', 'Database',
                  'Osmotic series', 'Water-octanol transfer', 'Run view'):
        expect(page.locator(f'#subtabs .subtab:has-text("{label}")')).to_have_count(1)
    for retired in ('Bead assignment', 'Bond interactions', 'Combinations'):
        expect(page.locator(f'#subtabs .subtab:has-text("{retired}")')).to_have_count(0)
    expect(page.locator('#subtabs .subtab:has-text("Mapping Validation")')).to_have_count(0)

    open_panel(page, live_page, workspace='protein-detergent')
    # Five since the Compare runs tab joined the workspace (2026-12-03): runs, run view, new run, analysis, compare.
    expect(page.locator('#subtabs .subtab')).to_have_count(5)
    expect(page.locator('#subtabs .subtab[aria-selected=true]')).to_contain_text('Run view')
    assert errors == []


# ------------------------------------------------------------------------------------------------- the run chooser


def test_the_chooser_asks_for_this_workspaces_run_types_and_lists_none_of_the_others(dashboard, live_page):
    """One request naming every run type in scope, and a `pdc` run is not this workspace's to show."""
    seed(dashboard)
    page, errors = live_page
    asked = []
    page.on('request', lambda request: asked.append(request.url))
    open_panel(page, live_page)
    # The list belongs to each monitor's own combo and is drawn when a reader reaches for it, so the count is taken
    # after focusing the input -- which is what a reader does before reading the list.
    page.locator('#run-view-choose-A').click()
    expect(page.locator('#run-view-list-A button')).to_have_count(3)

    queries = [parse_qs(urlparse(url).query) for url in asked if '/api/jobs?' in url]
    assert queries, 'the panel never asked the route for its runs'
    assert not any('run_type' not in query for query in queries), \
        'the panel must ask the route for a run type, not page every run and narrow it here'
    # Repeated `run_type` values are an *or* on the route, so one request carries the whole scope. Asking once per
    # type was three round trips for one list; the set below is what proves the values were appended, not replaced.
    assert sorted(set(queries[-1]['run_type'])) == ['aa_only', 'cg', 'osmotic', 'transfer'], queries[-1]

    offered = ' '.join(page.locator('#run-view-list-A button').all_inner_texts())
    assert PDC_RUN not in offered, f'a complex run is offered by the wrong workspace: {offered}'
    assert AA_RUN in offered and CG_RUN in offered
    # The count is the host's, and the requests above are what say the scope is this workspace's own.
    expect(page.locator('#run-view-note')).to_contain_text('completed run')
    assert errors == []


def test_picking_a_run_opens_it_once(dashboard, live_page):
    """One choice, one load. `pick()` called its callback twice, so every pick walked the artifacts, read `/figures`
    and built an NGL scene twice -- visible as duplicate requests, invisible as anything else."""
    seed(dashboard)
    page, errors = live_page
    asked = []
    page.on('request', lambda request: asked.append(request.url))
    open_panel(page, live_page)

    page.locator('#run-view-choose-A').click()
    expect(page.locator('#run-view-list-A button')).to_have_count(3)
    # AA_RUN is the one run no monitor holds on mount (A opens the newest CG run, B its pair), so a request for it
    # can only come from this pick -- two monitors deliberately holding one run would look like a double load.
    page.locator(f'#run-view-list-A button[data-id="{AA_RUN}"]').click()
    # The input carries the chosen run's id, which is also the wait: the loads below follow the pick.
    # The input is what says the pick landed: it is empty until a run is chosen.
    expect(page.locator('#run-view-choose-A')).not_to_have_value('')
    assert AA_RUN in page.locator('#run-view-choose-A').input_value()

    mine = [url for url in asked if f'/api/jobs/{AA_RUN}' in url and '/analyses' not in url]
    duplicated = sorted({url for url in mine if mine.count(url) > 1})
    assert duplicated == [], f'the pick loaded the same thing twice: {duplicated}'
    assert mine, 'the pick loaded nothing at all'
    assert errors == [], errors


def test_returning_to_the_panel_does_not_redraw_a_pair_already_drawn(dashboard, live_page):
    """A tab returned to keeps what it drew: the run list is re-read, the NGL scene and analyses are not.

    Repainting on every visit rebuilt both scenes and repeated every run-scoped read for a pair nothing had changed.
    The regression is asserted as request identity -- nothing under `/api/jobs/<held>/` is asked for again -- rather
    than as a time, so a slower machine cannot make it pass or fail.
    """
    seed(dashboard)
    page, errors = live_page
    open_panel(page, live_page)
    held = page.locator('#run-view-choose-A').input_value()
    assert held
    asked = []
    page.on('request', lambda request: asked.append(request.url))
    page.locator('#tab-runs').click()
    expect(page.locator('#runs')).to_be_visible()
    page.locator('#tab-runview').click()
    expect(page.locator('#runview')).to_be_visible()
    expect(page.locator('#run-view-choose-A')).to_have_value(held)
    page.wait_for_timeout(500)
    redrawn = [url for url in asked if f'/api/jobs/{held}/' in url]
    assert redrawn == [], f'returning to the panel re-read the run it already held: {redrawn}'
    assert errors == [], errors


def test_the_chooser_narrows_as_the_reader_types(dashboard, live_page):
    """The combo's own promise: every keystroke filters, over the run's label, molecule, type, id and date.

    This replaces the run-type select that used to narrow the list to one type at a time. That control is gone by the
    reader's own request -- a text input that filters as they type is what they asked for -- so the narrowing is
    asserted through the input instead, including the case where nothing matches and the panel says so.
    """
    seed(dashboard)
    page, errors = live_page
    open_panel(page, live_page)
    field = page.locator('#run-view-choose-A')
    field.click()
    expect(page.locator('#run-view-list-A button')).to_have_count(3)

    field.fill(AA_RUN)
    field.dispatch_event('input')
    expect(page.locator('#run-view-list-A button')).to_have_count(1)
    expect(page.locator('#run-view-list-A button')).to_contain_text(AA_RUN)

    field.fill('nothing-matches-this-at-all')
    field.dispatch_event('input')
    expect(page.locator('#run-view-list-A button')).to_have_count(0)
    expect(page.locator('#run-view-list-A .none')).to_contain_text('No completed run matches')
    assert errors == []


def test_the_protein_detergent_workspace_offers_only_complex_runs(dashboard, live_page):
    """The other half of D2, from the other side: an AA-only run is not that workspace's to show."""
    seed(dashboard)
    page, errors = live_page
    open_panel(page, live_page, workspace='protein-detergent')
    page.locator('#run-view-choose-A').click()
    expect(page.locator('#run-view-list-A button')).to_have_count(1)
    expect(page.locator('#run-view-list-A button')).to_contain_text(PDC_RUN)
    assert errors == []


# ----------------------------------------------------------------------------------------------- an AA run, drawn


def test_an_aa_runs_gro_is_drawn_with_the_guess_that_is_right_about_chemistry(dashboard, live_page):
    """An all-atom `.gro` is bondless by *format*, not by intent: the guess draws the molecule it names.

    This test used to assert the opposite -- zero bonds on a `.gro` -- because the rule sent every `.gro` down the
    coarse-grained branch and emptied the store. That is right for a bead, where the guess is wrong by construction,
    and wrong for chemistry, which is the one case it is right about: the atomistic half of a comparison was left
    with no bonds at all. The readout counts the bonds the file states and the bonds the viewer resolved, and the
    coarse-grained branch is held to its own answer by the tests below.
    """
    seed(dashboard)
    page, errors = live_page
    open_panel(page, live_page, run=AA_RUN)
    wait_for_component(page, atoms=5)

    measured = page.locator('#run-view-viewer-A').evaluate(MEASURE)
    assert measured['atoms'] == 5
    assert measured['bonds'] > 0, 'an all-atom .gro keeps the guess its chemistry is drawn by'
    expect(page.locator('#run-view-readout-A')).to_contain_text('bonds the file states')
    expect(page.locator('#run-view-readout-A')).to_contain_text('bonds the viewer resolved')
    expect(page.locator('#run-view-what-A')).to_contain_text('stages/07_reference/lig.gro')
    assert errors == []


def test_an_aa_runs_molecule_is_the_one_case_the_viewers_own_guess_is_left_on(dashboard, live_page):
    """An all-atom `.pdb` with no `CONECT` is the third branch: the viewer's own distance guess is left on."""
    seed(dashboard)
    page, errors = live_page
    open_panel(page, live_page, run=AA_RUN)
    wait_for_component(page, atoms=5)

    mark_stage(page)
    select_row(page, 'lig1.pdb')
    wait_for_component(page, atoms=5, drawn='stages/common/molecule/MMFF/lig1.pdb', fresh=True)
    measured = page.locator('#run-view-viewer-A').evaluate(MEASURE)
    assert measured['atoms'] == 5
    assert measured['bonds'] > 0, 'the viewer\'s own distance guess reproduces a real molecule'
    expect(page.locator('#run-view-readout-A')).to_contain_text('bonds the file states')
    assert errors == []


# -------------------------------------------------------------------------------- a CG run: the CONECT guard, the radii


def test_a_cg_runs_mapped_model_is_drawn_with_the_models_own_bonds(dashboard, live_page):
    """T3's acceptance: the run's own moleculetype, read off `structure.bondStore` rather than off the request.

    Measured before this: `stages/2_mapping/mapped.gro` drawn straight off the artifact route came back with **0**
    bonds -- a `.gro` carries no bond records, and this build's GRO parser's own distance guess is cleared by the
    panel's guard -- so a CG run's picture showed beads with no connectivity at all while its own
    `stages/3_initial_CG/LIG1.itp` stated seven. The panel now asks the run structure route, which writes those
    `[ bonds ]` + `[ constraints ]` as CONECT, and the count and the pairs are asserted on the component the viewer
    loaded.
    """
    seed(dashboard)
    page, errors = live_page
    open_panel(page, live_page, run=CG_RUN)
    wait_for_component(page, atoms=8)

    measured = page.locator('#run-view-viewer-A').evaluate(MEASURE)
    drawn = {tuple(pair) for pair in measured['pairs']}
    assert measured['atoms'] == 8
    assert measured['bonds'] == len(MODEL_BONDS), (
        f"the run's moleculetype states {len(MODEL_BONDS)} bonds and the viewer drew {measured['bonds']}")
    assert drawn == set(MODEL_BONDS), f"the drawn bonds are not the model's: {sorted(drawn ^ set(MODEL_BONDS))}"
    expect(page.locator('#run-view-what-A')).to_contain_text('stages/2_mapping/mapped.gro')
    expect(page.locator('#run-view-readout-A')).to_contain_text("bonds the run's own topology states")
    # The bonds-reason cell was removed at the reader's request. Pinned here, on a served coarse file, so neither
    # the row nor a rephrased copy of it can come back silently.
    readout = page.locator('#run-view-readout-A').inner_text()
    assert 'how the bonds' not in readout, f'the removed bonds-reason cell came back: {readout}'
    assert 'distance guess' not in readout, f'the bonds reason was rephrased into the readout: {readout}'
    assert errors == []


def test_a_cg_run_that_states_no_moleculetype_is_drawn_bondless_and_says_so(dashboard, live_page):
    """The other half of the route: no topology is a state to report, not a licence to guess bonds.

    Planted by this test rather than added to `seed`, because the chooser's own tests count the runs in that
    workspace.
    """
    stage = dashboard.coordinator.RUNS / NO_TOPOLOGY_RUN / 'stages/2_mapping'
    stage.mkdir(parents=True)
    (stage / 'mapped.gro').write_text(mapped_gro())
    dashboard.coordinator.database().insert(
        job(NO_TOPOLOGY_RUN, 'cg', 'Sorbitol CG, no topology', '2026-10-02T11:00:00+00:00'))

    page, errors = live_page
    open_panel(page, live_page, run=NO_TOPOLOGY_RUN)
    wait_for_component(page, atoms=8)

    measured = page.locator('#run-view-viewer-A').evaluate(MEASURE)
    assert measured['bonds'] == 0, 'a bond nothing declares must not be drawn'
    # The readout keeps its count cells and carries no bonds-reason cell. The count cell is asserted first, so the
    # absence below cannot pass on a readout that simply has not been written yet. The route still serves this file's
    # coordinates (with no CONECT), so the count is the run's own topology's: zero.
    expect(page.locator('#run-view-readout-A')).to_contain_text("bonds the run's own topology states")
    readout = page.locator('#run-view-readout-A').inner_text()
    assert 'how the bonds' not in readout, f'the removed bonds-reason cell came back: {readout}'
    assert 'claims no bonds' not in readout, f'the bonds reason was rephrased into the readout: {readout}'
    assert errors == []


def test_a_cg_file_that_carries_conect_is_drawn_from_it_and_never_guessed_at(dashboard, live_page):
    """Trap 1, measured on the component: seven records in, seven bonds drawn -- not fourteen.

    The wait is per-draw: the component drawn before the click is marked (`mark_stage`) and the wait requires a
    component that is not, because an atom count cannot tell this row from the one before it -- both files are eight
    beads with seven bonds. The path is named as well, so the caption has to have settled on
    `stages/3_initial_CG/LIG1.pdb` before the component is read at all.
    """
    seed(dashboard)
    page, errors = live_page
    open_panel(page, live_page, run=CG_RUN)
    wait_for_component(page, atoms=8)

    mark_stage(page)
    select_row(page, 'LIG1.pdb')
    wait_for_component(page, atoms=8, drawn='stages/3_initial_CG/LIG1.pdb', fresh=True)
    measured = page.locator('#run-view-viewer-A').evaluate(MEASURE)
    # The same instant as the structure read, and named on the panel's own caption: the caption carries the file this
    # component was built from, so an assertion on it says the measurement belongs to the CONECT file rather than to
    # the mapped `.gro` that was drawn before the click.
    assert measured['caption'].split(' · ')[1:2] == ['stages/3_initial_CG/LIG1.pdb'], (
        f'the measurement was not taken on the file the click named: {measured["caption"]}')
    drawn = {tuple(pair) for pair in measured['pairs']}
    assert measured['bonds'] == len(MODEL_BONDS), (
        f'the file states {len(MODEL_BONDS)} bonds and the viewer drew {measured["bonds"]}: the CONECT records '
        f'were double-drawn with a distance guess ({sorted(drawn)})')
    assert drawn == set(MODEL_BONDS), f'the drawn bonds are not the file\'s own: {sorted(drawn ^ set(MODEL_BONDS))}'
    assert errors == []


def test_the_guard_is_what_keeps_the_guess_out_of_a_conect_file(dashboard, live_page):
    """The counterfactual: without the guard, the file's seven records are drawn with the guess's own added on.

    Read through NGL directly rather than through the panel, because the panel must not offer a way to switch the
    guard off -- what this proves is that the parameter the guard sets is what stands between the two numbers.

    No row is clicked here: the counterfactual below is loaded in a host of its own with `inferBonds: 'all'` stated
    at the call, so nothing it measures comes from the panel's component. The click and the `atoms=8` wait that used
    to sit here pinned nothing -- the panel's file is eight beads before and after -- and read as if they did; the
    panel's own guard is proved by the test above.
    """
    seed(dashboard)
    page, errors = live_page
    open_panel(page, live_page, run=CG_RUN)
    wait_for_component(page, atoms=8)

    # The guess bites where beads sit closer than their stand-in elements' covalent radii sum, and the stand-ins are
    # now written where a reader finds them (`N` for the S class, `H` for T). Measured: at the file's own spacings
    # that sum is under every bonded pair, so the guess adds nothing and the counterfactual needs beads packed
    # closer. The subject is the *parameter*, so the fixture is a compressed copy of the same bead file rather than
    # the file a run writes -- what must hold either way is that the guard is the difference between the file's
    # seven records and more.
    packed = [tuple(value * NANOMETRE_TO_ANGSTROM * 0.5 for value in xyz) for xyz in MAPPED_NM]
    measured = page.locator('#run-view-viewer-A').evaluate("""async (element, text) => {
      const host = document.createElement('div');
      host.style.width = '200px'; host.style.height = '200px';
      document.body.append(host);
      const stage = new NGL.Stage(host, {backgroundColor: 'white'});
      const component = await stage.loadFile(new Blob([text], {type: 'text/plain'}),
                                             {ext: 'pdb', inferBonds: 'all'});
      const store = component.structure.bondStore, pairs = [];
      for (let index = 0; index < store.count; index += 1) {
        pairs.push([store.atomIndex1[index] + 1, store.atomIndex2[index] + 1]);
      }
      return {bonds: component.structure.bondCount, pairs: pairs};
    }""", bead_pdb(coordinates=packed))
    assert measured['bonds'] > len(MODEL_BONDS), (
        f'the distance guess should have inflated the 7 records; it drew {measured["bonds"]}')
    # The defect's signature: the file's own edges are drawn again on top of themselves, plus edges the model has
    # none of -- the pair every one of these beads is a stand-in for.
    assert [7, 8] in measured['pairs'] or [8, 7] in measured['pairs'] or \
        len(measured['pairs']) != len({tuple(pair) for pair in measured['pairs']}), \
        'the guess must add a bond the model does not have'
    assert errors == []


def test_cg_beads_are_drawn_at_the_radius_their_own_size_class_has(dashboard, live_page):
    """Trap 2: the model's own radii through `ngl-beads.js`, times this panel's display scale.

    The two classes are the model's own -- a stand-in element would draw them all one size -- and the scale is the
    0.3 the reader asked for, which is also what the New Run preview draws at, so the same bead is the same size in
    both browser. At 1 a mapped sugar reads as one lump: a Martini 3 bonded pair sits 1.4-2.2 A apart while an S
    bead's own radius is 2.30 A.
    """
    seed(dashboard)
    page, errors = live_page
    open_panel(page, live_page, run=CG_RUN)
    wait_for_component(page, atoms=8)
    mark_stage(page)
    select_row(page, 'LIG1.pdb')
    wait_for_component(page, atoms=8, drawn='stages/3_initial_CG/LIG1.pdb', fresh=True)

    measured = page.locator('#run-view-viewer-A').evaluate(MEASURE)
    drawn = [None if value is None else round(value / NANOMETRE_TO_ANGSTROM, 4) for value in measured['radii']]
    expected = [round(RADII_NM[SIZES[name]] * DRAWN_BEAD_SCALE, 4) for name in BEADS]
    assert drawn == expected, f'the beads are not drawn at their own size classes: {drawn} against {expected}'
    # The stand-in elements are nearly the same size as each other; the model's classes are not.
    assert len(set(drawn)) == 2, 'a size ranking from the element column, not the model'
    expect(page.locator('#run-view-readout-A')).to_contain_text('model.json size classes')
    expect(page.locator('#run-view-readout-A')).to_contain_text(f'drawn at {DRAWN_BEAD_SCALE}x')
    assert errors == []


# ---------------------------------------------------------------------------------------------------- bead families


#: Martini 3's polarity families as `ngl-beads.js` colours them. This fixture's moleculetype types every bead
#: `SP1r`, which is polar, so the whole mapped model is one colour and the legend is what names it.
FAMILY_COLOURS = {'unstated': '#cccccc', 'C': '#7048e8', 'N': '#e8590c', 'P': '#2f9e44', 'Q': '#2b6cb0'}
#: The darker family palette the Run view's schematic picture uses, in `BEAD_FAMILY_ORDER`: half opacity washes the
#: standard colours out, so the detergent is drawn from these and the legend is handed the same table.
SCHEMATIC_COLOURS = ['#9e9e9e', '#4527a0', '#b23a00', '#1b6b2b', '#174e80']

#: The colours the canvas resolved, and the legend under it read back from the page.
MEASURE_FAMILY = """
async () => {
  const component = document.querySelector('#run-view-viewer-A').runViewStage.compList[0];
  const structure = component.structure;
  const parameters = component.reprList[0].repr.getColorParams();
  const scheme = NGL.ColormakerRegistry.getScheme(parameters);
  const colours = [];
  for (let index = 0; index < structure.atomCount; index += 1) {
    colours.push('#' + scheme.atomColor(structure.getAtomProxy(index)).toString(16).padStart(6, '0'));
  }
  const legend = document.querySelector('.run-view-stage .bead-legend');
  return {scheme: parameters.scheme, colours: colours, hidden: legend.hidden,
          entries: [...legend.querySelectorAll('.bead-legend-item')].map(item => ({
            family: item.dataset.family,
            label: item.querySelector('.bead-legend-label').textContent,
            declared: item.querySelector('.bead-legend-swatch').dataset.colour,
          }))};
}
"""


def test_a_cg_run_colours_its_beads_by_family_and_only_then_shows_the_legend(dashboard, live_page):
    """A coarse model's beads are coloured by their type family, and the legend appears with the picture it decodes.

    The file this panel serves for a coarse `.gro` is written by `pdc_view.structure_pdb`, so it carries the family
    code in its b-factor column and the run view colours the same beads the Complexes panel does -- the same module,
    the same five colours. An all-atom structure is drawn in its elements' colours and gets no bead legend at all,
    because a key over a picture it does not describe is a lie.
    """
    seed(dashboard)
    page, errors = live_page
    open_panel(page, live_page, run=CG_RUN)
    wait_for_component(page, atoms=8)
    mark_stage(page)
    select_row(page, 'md.gro')
    wait_for_component(page, atoms=8, drawn='stages/4_CG_sim/CG_prod.gro', fresh=True)

    measured = page.locator('#run-view-viewer-A').evaluate(MEASURE_FAMILY)
    assert measured['scheme'] == 'bfactor', measured['scheme']
    assert measured['colours'] == [FAMILY_COLOURS['P']] * 8, measured['colours']
    assert measured['hidden'] is False, 'a coarse picture with no legend under it'
    assert [entry['family'] for entry in measured['entries']] == ['unstated', 'C', 'N', 'P', 'Q']
    assert {entry['declared'] for entry in measured['entries']} == set(FAMILY_COLOURS.values())
    expect(page.locator('#run-view-stage-controls-A')).to_be_hidden()

    # The all-atom sibling: no legend, because there is no family to decode.
    open_panel(page, live_page, run=AA_RUN)
    wait_for_component(page)
    # `stages/07_reference/lig.gro` is the file `loadRun` already drew on open, so a caption or atom-count wait
    # cannot tell this click from the render it replaces -- the per-draw mark is the only discriminator here, and
    # the path is kept because the file the legend must *not* appear for is part of the claim.
    mark_stage(page)
    select_row(page, 'lig.gro')
    wait_for_component(page, atoms=5, drawn='stages/07_reference/lig.gro', fresh=True)
    atomistic = page.locator('#run-view-viewer-A').evaluate(MEASURE_FAMILY)
    assert atomistic['hidden'] is True, 'an all-atom structure got a bead legend'
    assert errors == []


def test_a_protein_detergent_structure_is_a_solid_protein_over_a_faded_micelle(dashboard, live_page):
    """The protein is the subject, the detergent is context, and the backbone is a thinner, slightly transparent yellow.

    Measured on the DDM family: the protein's beads and the detergent's were drawn at the same intensity, so a
    folded protein inside a micelle was hard to pick out, and a protein coloured only by polarity family read as a
    pile of beads. NGL's opacity is one value per representation, not a field on a bead, so the backbone is its own
    sphere layer at `BACKBONE_OPACITY` and the side chains are another; a third, cylinder-only layer over the whole
    protein draws every bond -- a selection split into backbone/not-backbone would silently drop each bond that
    crosses it. The detergent is a fourth layer at `DETERGENT_OPACITY`.
    """
    seed(dashboard)
    page, errors = live_page
    entries = {'id': PDC_RUN, 'artifacts': [{'path': 'stages/06_replica/prod/run.gro', 'size': 1}], 'total': 1}
    page.route(re.compile(r'/api/jobs/[^/]+/artifacts'), lambda route: route.fulfill(json=entries))
    page.route(re.compile(r'/api/jobs/[^/]+/structure'),
               lambda route: route.fulfill(body=protein_detergent_pdb(), content_type='text/plain'))

    open_panel(page, live_page, workspace='protein-detergent', run=PDC_RUN)
    wait_for_component(page, atoms=8)
    measured = page.locator('#run-view-viewer-A').evaluate("""el => {
      const component = el.runViewStage.compList[0];
      const structure = component.structure;
      const layers = component.reprList.map(repr => {
        const parameters = repr.repr.getParameters();
        return {reprType: repr.repr.type, sele: parameters.sele, opacity: parameters.opacity,
                scheme: repr.repr.getColorParams().scheme,
                bonds: repr.repr.structureView.getBondData(repr.repr).position1.length / 3};
      });
      const protein = component.reprList[0].repr;
      const scheme = NGL.ColormakerRegistry.getScheme(protein.getColorParams());
      const store = structure.bondStore;
      let proteinBonds = 0;
      for (let index = 0; index < store.count; index += 1) {
        const first = structure.getAtomProxy(store.atomIndex1[index]);
        const second = structure.getAtomProxy(store.atomIndex2[index]);
        if (first.resname === 'PRO' && second.resname === 'PRO') proteinBonds += 1;
      }
      const legend = document.querySelector('.run-view-stage .bead-legend');
      return {layers: layers, proteinBonds: proteinBonds,
              drawnBonds: layers.reduce((total, layer) => total + layer.bonds, 0),
              backboneColour: scheme.atomColor(structure.getAtomProxy(0)),
              sideColour: scheme.atomColor(structure.getAtomProxy(1)),
              radii: {backbone: structure.getAtomProxy(0).radius, side: structure.getAtomProxy(1).radius},
              legend: [...legend.querySelectorAll('.bead-legend-item')].map(item => ({
                family: item.dataset.family,
                label: item.querySelector('.bead-legend-label').textContent,
                declared: item.querySelector('.bead-legend-swatch').dataset.colour,
              }))};
    }""")

    layers = measured['layers']
    assert [(layer['reprType'], layer['sele'], layer['opacity']) for layer in layers] == [
        ('spacefill', 'PRO and .BB', 1),
        ('spacefill', 'PRO and not .BB', 1),
        ('ball+stick', 'PRO', 1),
        ('ball+stick', 'DET', 0.35),
    ], layers
    assert layers[0]['scheme'] != 'bfactor' and layers[2]['scheme'] != 'bfactor', \
        'the protein did not get its backbone scheme'
    assert layers[3]['scheme'] == 'bfactor'
    # The whole claim: the backbone is yellow, the side chain keeps the family colour, and every bond between them is
    # drawn by the bond layer that covers both -- the backbone spheres and the side-chain spheres draw none.
    assert measured['backboneColour'] == 0xe6b800, measured['backboneColour']
    assert measured['sideColour'] == 0x2f9e44, measured['sideColour']
    assert (layers[0]['bonds'], layers[1]['bonds'], layers[2]['bonds']) == (0, 0, 3), layers
    assert measured['proteinBonds'] == 3 and measured['drawnBonds'] == 3, measured
    # The backbone is drawn smaller than a bead of its own class: 0.3x the model, then the backbone's own 0.7x.
    side_radius = round(RADII_NM['R'] * 10 * DRAWN_BEAD_SCALE, 4)
    assert round(measured['radii']['side'], 4) == side_radius, measured['radii']
    assert round(measured['radii']['backbone'], 4) == round(side_radius * 0.7, 4), measured['radii']
    assert measured['legend'][-1] == {'family': 'backbone', 'label': 'protein backbone (BB)', 'declared': '#e6b800'}, \
        measured['legend']
    assert len(measured['legend']) == 6, 'the family key lost a family when the backbone key was added'
    expect(page.locator('#run-view-stage-controls-A')).to_be_visible()
    assert errors == []


def test_the_schematic_view_draws_tails_and_side_chains_as_bonds(dashboard, live_page):
    """The paper's alternate picture: the head beads stay, the tail is a thick bond, and the protein is its backbone.

    The fixture states the three roles the drawing has to distinguish -- a head bead (P family), a virtual site
    typed TC4 (also C family, but it belongs to the head) and two tail beads (C family) -- so the assertion on
    the drawn atom sets is the rule itself, not a count of representations. The head-tail bond is in the file too:
    a tail-only licorice selection would leave the tail disconnected from the head, which is the trap this view
    exists to avoid.
    """
    seed(dashboard)
    page, errors = live_page
    entries = {'id': PDC_RUN, 'artifacts': [{'path': 'stages/06_replica/prod/run.gro', 'size': 1}], 'total': 1}
    page.route(re.compile(r'/api/jobs/[^/]+/artifacts'), lambda route: route.fulfill(json=entries))
    page.route(re.compile(r'/api/jobs/[^/]+/structure'),
               lambda route: route.fulfill(body=schematic_pdb(), content_type='text/plain'))

    open_panel(page, live_page, workspace='protein-detergent', run=PDC_RUN)
    wait_for_component(page, atoms=9)
    expect(page.locator('#run-view-stage-controls-A')).to_be_visible()

    page.locator('#run-view-schematic-A').check()
    page.wait_for_function("""() => {
      const component = document.querySelector('#run-view-viewer-A').runViewStage.compList[0];
      return component && component.reprList.length === 3;
    }""")
    measured = page.locator('#run-view-viewer-A').evaluate("""el => {
      const component = el.runViewStage.compList[0];
      const structure = component.structure;
      return {layers: component.reprList.map(repr => {
        const parameters = repr.repr.getParameters();
        return {type: repr.repr.type, sele: parameters.sele, radiusScale: parameters.radiusScale,
                opacity: parameters.opacity, scale: repr.repr.getColorParams().scale,
                atoms: [...repr.repr.structureView.getAtomIndices()].map(index => structure.getAtomProxy(index).atomname),
                bonds: repr.repr.structureView.getBondData(repr.repr).position1.length / 3};
      }), legend: [...document.querySelector('.run-view-stage .bead-legend')
        .querySelectorAll('.bead-legend-item')].map(item => ({
          family: item.dataset.family, declared: item.querySelector('.bead-legend-swatch').dataset.colour}))};
    }""")
    layers = measured['layers']
    assert [(layer['type'], layer['radiusScale'], layer['opacity']) for layer in layers] == [
        ('licorice', 0.9, 1), ('licorice', 0.6, 0.5), ('spacefill', 2.4, 0.5)], layers
    # The detergent is drawn from the darker palette, and the legend under it names those same swatches.
    assert layers[1]['scale'] == SCHEMATIC_COLOURS and layers[2]['scale'] == SCHEMATIC_COLOURS, layers
    legend = {entry['family']: entry['declared'] for entry in measured['legend']}
    assert legend['C'] == SCHEMATIC_COLOURS[1] and legend['P'] == SCHEMATIC_COLOURS[3], legend
    assert layers[0]['sele'] == 'PRO and .BB' and layers[0]['atoms'] == ['BB', 'BB'], layers[0]
    assert layers[1]['sele'] == 'DET' and layers[1]['atoms'] == [
        'S1A', 'S1B', 'S1VS', 'TL1', 'TL2'], layers[1]
    # The head beads keep their own size, the virtual site stays with the head, and the two tails are not spheres.
    assert layers[2]['sele'] == 'DET and not .TL1 and not .TL2', layers[2]
    assert layers[2]['atoms'] == ['S1A', 'S1B', 'S1VS'], layers[2]
    # The backbone tube is bonded, and the detergent tube carries all four detergent bonds, including the
    # head-tail edge that keeps the two tails attached to the head group.
    assert layers[0]['bonds'] == 1 and layers[1]['bonds'] == 4, layers

    # Unticking restores the layered ball-and-stick picture, side chains and tail beads included.
    page.locator('#run-view-schematic-A').uncheck()
    page.wait_for_function("""() => {
      const component = document.querySelector('#run-view-viewer-A').runViewStage.compList[0];
      return component && component.reprList.length === 4;
    }""")
    assert errors == []


def test_a_complex_run_is_drawn_here_and_its_segments_say_where_it_is_rebuilt(dashboard, live_page):
    """A protein-detergent run is drawn in this panel, with the CG chain's segments in their own sub-panel.

    What used to make this panel unable to draw one was that the run's CG trajectory matched no role in the run
    layout. The layout resolves it and `/api/jobs/<id>/trajectory` states which legs are one system and where the
    system is rebuilt (its own integration test pins that answer, and it is measured on the real run); this test is
    the panel's half, with the endpoint stubbed so the rendering is what is under test. A run drawn here must also
    stop saying it is drawn elsewhere, which the caption assertion below holds.
    """
    seed(dashboard)
    page, errors = live_page
    segments = {'id': PDC_RUN, 'run_type': 'pdc', 'why': None, 'boundaries': [
        {'at': 'CG extension MD', 'after': 'CG assessment MD', 'atoms_from': 8, 'atoms_to': 6}],
        'segments': [
            {'name': 'System preparation', 'atoms': 4, 'trajectory': None, 'group': None,
             'note': 'the built system, before solvation'},
            {'name': 'NVT equilibration', 'atoms': 8, 'trajectory': 'stages/1_system/system.gro', 'group': 1},
            {'name': 'CG extension MD', 'atoms': 6, 'trajectory': 'stages/1_system/system.gro', 'group': 2},
        ]}
    hits = []

    def serve_trajectory(route):
        hits.append(route.request.url)
        route.fulfill(json=segments)

    page.route(re.compile(r'/api/jobs/[^/]+/trajectory'), serve_trajectory)
    open_panel(page, live_page, workspace='protein-detergent', run=PDC_RUN)
    assert PDC_RUN in page.locator('#run-view-choose-A').input_value()

    # `#run-view-segments-A` *is* the tbody, so the rows are its own children, not a `tbody` inside it.
    rows = page.locator('#run-view-segments-A tr')
    expect(rows).to_have_count(3, timeout=30000)
    expect(rows.nth(0)).to_contain_text('System preparation')
    # A stage with no trajectory is idle, and the row says *why* it is: a bare `true` cannot tell "nothing to play"
    # from "the same file as another row".
    expect(rows.nth(0)).to_have_attribute('data-idle', 'no-trajectory')
    # `group` is a system: group 1 on the measured run holds four distinct `.xtc` files, so calling it a trajectory
    # contradicted the table above the sentence.
    expect(page.locator('#run-view-segments-note-A')).to_contain_text('3 stages in 2 systems')
    boundary = page.locator("#run-view-segments-A tr[data-boundary='true']")
    expect(boundary).to_have_count(1)
    expect(boundary).to_contain_text('CG extension MD')
    expect(boundary).to_contain_text('system rebuilt here: 6 atoms, from 8')
    assert 'drawn in Complexes' not in page.locator('#run-view-what-A').inner_text()
    assert hits, 'the panel asked for the run\'s trajectory'
    assert errors == []


def test_the_segments_are_asked_for_even_when_the_artifact_index_fails(dashboard, live_page):
    """`/trajectory` answers from the stage files alone, so a broken index must not silence it.

    It used to be asked after `await draw(...)`, behind two `return`s -- an artifact index that failed and a
    structure list that matched nothing -- so a run in either state never asked, never printed the endpoint's own
    `why`, and left the reader with an empty panel and no reason for it. The call is fired, not awaited: this test
    also holds that a slow answer cannot be what draws the canvas, because the index here fails before any canvas.
    """
    seed(dashboard)
    page, errors = live_page
    segments = {'id': PDC_RUN, 'run_type': 'pdc', 'why': None, 'segments': [
        {'name': 'System preparation', 'atoms': 4, 'trajectory': None, 'group': None},
        {'name': 'CG assessment MD', 'atoms': 4, 'trajectory': 'stages/1_system/system.gro', 'group': 1}]}
    page.route(re.compile(r'/api/jobs/[^/]+/trajectory'), lambda route: route.fulfill(json=segments))
    page.route(re.compile(r'/api/jobs/[^/]+/artifacts'),
               lambda route: route.fulfill(status=500, json={'error': 'the index is unavailable'}))

    open_panel(page, live_page, workspace='protein-detergent', run=PDC_RUN)

    expect(page.locator('#run-view-segments-A tr')).to_have_count(2, timeout=30000)
    expect(page.locator('#run-view-segments-note-A')).to_contain_text('2 stages in 1 system')
    expect(page.locator('#run-view-holds-A')).to_contain_text('the index is unavailable')
    assert errors == []


def test_a_failed_segments_answer_for_the_previous_run_does_not_land_in_the_next(dashboard, live_page):
    """The token test is the catch block's first statement too, or run A's failure is printed in run B's panel.

    Run A's `/trajectory` is held open here until the monitor has already moved to run B, which is the ordering the
    panel cannot avoid: the answer is fired and the reader can pick another run before it lands. Its failure belongs
    to the row the reader left.
    """
    seed(dashboard)
    plant(dashboard, PDC_OTHER, job(PDC_OTHER, 'pdc', 'Complex build 2', '2026-10-04T11:00:00+00:00'),
          {'stages/1_system/system.gro': mapped_gro()})
    page, errors = live_page
    held = []
    second = {'id': PDC_OTHER, 'run_type': 'pdc', 'why': None, 'segments': [
        {'name': 'System preparation', 'atoms': 8, 'trajectory': 'stages/1_system/system.gro', 'group': 1}]}

    def serve(route):
        if PDC_RUN in route.request.url:
            held.append(route)      # answered by this test, after the monitor has moved on
            return
        route.fulfill(json=second)

    page.route(re.compile(r'/api/jobs/[^/]+/trajectory'), serve)
    open_panel(page, live_page, workspace='protein-detergent', run=PDC_RUN)
    page.locator('#run-view-choose-A').click()
    page.locator(f'#run-view-list-A button[data-id="{PDC_OTHER}"]').click()
    expect(page.locator('#run-view-segments-note-A')).to_contain_text('1 stage in 1 system', timeout=30000)

    assert held, 'the first run\'s answer was never held, so nothing stale was left to land'
    for route in held:
        route.fulfill(status=500, json={'error': 'the first run could not be read'})
    page.wait_for_timeout(500)

    expect(page.locator('#run-view-segments-note-A')).to_contain_text('1 stage in 1 system')
    assert 'the first run could not be read' not in page.locator('#run-view-segments-note-A').inner_text(), \
        'a failure that belongs to the run the monitor left was written into the run it holds'
    assert errors == []


def test_the_boundary_row_is_read_from_the_endpoints_own_fields(dashboard, live_page):
    """The table is drawn from a real `/api/jobs/<id>/trajectory` answer, not from a stub this file wrote.

    The stub above hard-codes `at`/`atoms_from` and `atoms`, so renaming any of them in `analysis/runs/segments.py`
    would leave it green while the panel printed "from undefined". This plants a protein-detergent run's own stage
    files -- two systems of different atom counts, six in the extension and eight in the assessment -- and lets the
    endpoint answer.
    """
    plant(dashboard, PDC_SEGMENTS_RUN, job(PDC_SEGMENTS_RUN, 'pdc', 'Complex build 3', '2026-10-04T12:00:00+00:00'),
          {'stages/1_system/system.gro': six_bead_gro(),
           'stages/2_assessment/prod/run.gro': mapped_gro(),
           'stages/2_assessment/prod/whole.xtc': 'the assessment leg\'s trajectory, never read by this endpoint\n',
           'stages/4_extension/prod/run.gro': six_bead_gro(),
           'stages/4_extension/prod/whole.xtc': 'the extension\'s own trajectory, a different file\n'})
    page, errors = live_page

    open_panel(page, live_page, workspace='protein-detergent', run=PDC_SEGMENTS_RUN)

    rows = page.locator('#run-view-segments-A tr')
    expect(rows).to_have_count(3, timeout=30000)
    expect(page.locator('#run-view-segments-note-A')).to_contain_text('3 stages in 2 systems')
    boundary = page.locator("#run-view-segments-A tr[data-boundary='true']")
    expect(boundary).to_contain_text('CG extension MD')
    expect(boundary).to_contain_text('system rebuilt here: 6 atoms, from 8')
    # The row with nothing to play is marked as such, and the duplicate the endpoint drops is marked differently.
    expect(page.locator("#run-view-segments-A tr[data-idle='no-trajectory']")).to_have_count(1)
    assert errors == []


def test_a_single_molecule_run_shows_no_stage_table(dashboard, live_page):
    """A single-molecule run has one trajectory, so a table whose Stage column holds a layout role is not a table.

    `segments.single()` names its one entry by the layout role (`cg_stage_trajectory` here) rather than by a stage,
    and the sr-only caption calls the table the CG chain's -- so the table is drawn for a `pdc` answer only. A run
    with nothing to play still says so, which is the sentence kept for both run types.
    """
    seed(dashboard)
    plant(dashboard, ONE_TRAJECTORY_RUN, job(ONE_TRAJECTORY_RUN, 'cg', 'Maltose CG, one trajectory',
                                             '2026-10-07T10:00:00+00:00'),
          {'stages/4_CG_sim/CG_prod.gro': mapped_gro(),
           'stages/4_CG_sim/CG_prod.xtc': 'the stage\'s own trajectory, never read by this endpoint\n'})
    page, errors = live_page
    open_panel(page, live_page, run=ONE_TRAJECTORY_RUN)
    wait_for_component(page, atoms=8)

    expect(page.locator('#run-view-segments-table-A')).to_be_hidden()
    expect(page.locator('#run-view-segments-wrap-A')).to_be_hidden()
    assert 'cg_stage_trajectory' not in page.locator('#run-view-segments-A').inner_text()

    # A run with nothing to play still gets the endpoint's own sentence rather than silence.
    open_panel(page, live_page, run=AA_RUN)
    expect(page.locator('#run-view-segments-table-A')).to_be_hidden()
    expect(page.locator('#run-view-segments-note-A')).to_contain_text('offers no trajectory to play')

    # And a protein-detergent run is the table: its rows are stages, in the order the run ran them.
    open_panel(page, live_page, workspace='protein-detergent', run=PDC_RUN)
    expect(page.locator('#run-view-segments-table-A')).to_be_visible()
    expect(page.locator('#run-view-segments-A tr')).to_have_count(1)
    assert errors == []


# ------------------------------------------------------------------------------------- the door from the Runs table


def test_a_runs_table_row_links_to_its_own_run_view(dashboard, live_page):
    """D10: the list is one door to a run; this link is the other, and it lands on the run already drawn."""
    seed(dashboard)
    page, errors = live_page
    page.goto(f'{live_page.base_url}/detergent-validation/runs')
    expect(page.locator('.job')).to_have_count(4)

    link = page.locator(f'.job[data-id="{AA_RUN}"] .job-view-run')
    expect(link).to_have_count(1)
    assert link.get_attribute('href') == f'/detergent-validation/run-view?run={AA_RUN}'

    link.click()
    expect(page.locator('#runview')).to_be_visible()
    # Waited for rather than read once: the link lands on the run view and the host chooses the run it names, which
    # takes the requests it takes. The claim is that the run is chosen by the time the page has settled.
    page.wait_for_function(
        f"() => (document.querySelector('#run-view-choose-A')?.value || '').includes('{AA_RUN}')", timeout=20000)
    expect(page.locator('#run-view-identity-A')).to_contain_text(AA_RUN)
    assert errors == []


def test_the_rule_hands_an_all_atom_gro_to_the_guess_and_a_coarse_one_to_nothing(dashboard, live_page):
    """The bond rule itself, asked rather than inferred from a picture: this is where "no bonds" lived.

    Both the panel and the draft read this module, so its answer is the answer both of them draw by. An all-atom
    `.gro` gets the viewer's distance guess -- the format carries no bond records, and the guess is right about
    chemistry -- while a coarse-grained `.gro` gets nothing, because on a bead it is wrong by construction.
    """
    page, errors = live_page
    page.goto(f'{live_page.base_url}/')
    answer = page.evaluate("""async () => {
      const m = await import('/static/js/run-view-structure.js');
      return {
        all_atom_gro: m.loadParameters('', {path: '07_reference/lig.gro', runType: 'aa_only'}).inferBonds,
        coarse_gro: m.loadParameters('', {path: 'stages/2_mapping/mapped.gro', runType: 'aa_cg'}).inferBonds,
        states_its_own: m.loadParameters('CONECT', {path: 'a.pdb', runType: 'aa_only'}).inferBonds,
        all_atom_pdb: m.loadParameters('', {path: '07_reference/lig.pdb', runType: 'aa_only'}).inferBonds,
      };
    }""")
    assert answer == {'all_atom_gro': 'all', 'coarse_gro': 'none', 'states_its_own': 'none',
                      'all_atom_pdb': 'all'}, answer
    assert errors == []


# ------------------------------------------------------------------------------------------- the layout itself


def test_the_canvas_is_taller_than_the_old_height_and_ngl_fills_its_host(dashboard, live_page):
    """The viewer grows with the window, and the NGL canvas is the host's own measured box.

    At the normal 1700x1050 viewport the host is above the old fixed 420 px; the exact pixel height is deliberately
    not asserted, because it is a clamp of the viewport and must not move with a font metric or a window manager.
    The canvas filling the host is proved on both a wide and a 390 px window, which also proves the existing
    `resize` listener reaches NGL's `handleResize()` -- a canvas left at the old width is what that failure looks
    like. The narrow window keeps the panel's no-horizontal-scroll rule.
    """
    seed(dashboard)
    page, errors = live_page
    open_panel(page, live_page, run=CG_RUN)
    wait_for_component(page, atoms=8)

    def fills_host():
        return page.wait_for_function(
            """() => {
                 const host = document.querySelector('#run-view-viewer-A');
                 const canvas = host && host.querySelector('canvas');
                 if (!canvas) return false;
                 const drawn = canvas.getBoundingClientRect(), box = host.getBoundingClientRect();
                 return Math.abs(drawn.height - box.height) <= 2 && Math.abs(drawn.width - box.width) <= 2;
               }""",
            timeout=30000)

    fills_host()
    measured = page.locator('#run-view-viewer-A').evaluate("""el => {
      const canvas = el.querySelector('canvas').getBoundingClientRect();
      const host = el.getBoundingClientRect();
      return {host: {width: host.width, height: host.height},
              canvas: {width: canvas.width, height: canvas.height}};
    }""")
    assert measured['host']['height'] > 420, (
        f'the viewer is no taller than the old fixed 420 px: {measured}')
    assert abs(measured['canvas']['height'] - measured['host']['height']) <= 2, (
        f'the NGL canvas does not fill the host height: {measured}')
    assert abs(measured['canvas']['width'] - measured['host']['width']) <= 2, (
        f'the NGL canvas does not fill the host width: {measured}')

    # The narrow window is the width the panel's own rule is measured at: one column, no scroll past the minimum.
    page.set_viewport_size({'width': 390, 'height': 900})
    fills_host()
    browser.assert_dashboard_minimum_width(page)
    assert errors == []


def test_the_run_view_is_two_monitors_each_with_a_combo_and_two_panels_below(dashboard, live_page):
    """The shape that was asked for, asserted as the page: two monitors, a combo and two panels on each.

    Adopted from the draft that was judged and re-pointed at the panel it became. Two canvases side by side, a
    "choose a run" combo above each, and "what this run holds" / "CG chain segments" below each one, collapsed --
    the collapse is the claim, and a reader opens the one they want. Only completed runs are ever offered, which
    the host's own requests say rather than its intentions. The Analysis card that draws a monitor's figures is not
    one of the two collapsible panels: it is always open, beside the trajectory it belongs to, and there is no door
    out to a Runs gallery any more.
    """
    seed(dashboard)
    page, errors = live_page
    asked = []
    page.on('request', lambda request: asked.append(request.url))
    # Navigated here rather than through `open_panel`, because that helper opens the three panels a reader may want
    # to read -- and "collapsed by default" is one of the things this test is about.
    page.goto(f'{live_page.base_url}/detergent-validation/run-view')
    expect(page.locator('#runview')).to_be_visible()
    # Two monitors and monitor A's canvas. Monitor B holds whatever the host paired it with, and a run whose
    # structures the fixture did not plant draws nothing -- which is a fact about the fixture, not about the layout.
    page.wait_for_function(
        "() => document.querySelectorAll('.monitor[data-side]').length === 2"
        " && document.querySelector('#run-view-viewer-A canvas')", timeout=30000)

    assert page.locator('#run-view-monitors .monitor').count() == 2
    canvas = {side: page.locator(f'#run-view-viewer-{side}').bounding_box() for side in ('A', 'B')}
    assert canvas['A']['x'] < canvas['B']['x'], 'the monitors are side by side, not stacked'
    for side in ('A', 'B'):
        assert page.locator(f'#run-view-choose-{side}').input_value(), f'monitor {side} holds no run'
        assert page.locator(f'.monitor[data-side="{side}"] .run-view-sub').count() == 2, \
            f'monitor {side} shows a third sub-panel'
        for panel in ('holds', 'segments'):
            details = page.locator(f'#run-view-{panel}-details-{side}')
            assert details.evaluate('el => el.open') is False, f'{panel}-{side} opened itself'
            assert details.bounding_box()['y'] >= canvas[side]['y'], f'{panel}-{side} is not below the canvas'
    assert asked and all('status=completed' in url for url in asked if '/api/jobs?' in url), \
        'only completed runs are offered'
    assert page.locator('#runview button[data-go="runs"]').count() == 0, \
        'the Runs gallery door is still drawn although the figures are here'
    assert errors == []


def test_the_second_monitor_minimizes_to_its_header_and_the_first_takes_the_width(dashboard, live_page):
    """The second run is one bar away: its canvas, trajectory, Analysis card and sub-panels are not laid out, the
    first monitor takes the freed width, and the bar stays below it. The choice is remembered across a reload."""
    seed(dashboard)
    page, errors = live_page
    page.goto(f'{live_page.base_url}/detergent-validation/run-view')
    expect(page.locator('#runview')).to_be_visible()
    page.wait_for_function(
        "() => document.querySelectorAll('.monitor[data-side]').length === 2"
        " && document.querySelector('#run-view-viewer-A canvas')", timeout=30000)

    button = page.locator('#run-view-minimize-B')
    toggle = page.locator('#run-view-second-toggle')
    expect(button).to_be_visible()
    expect(button).to_have_text('Minimize')
    expect(toggle).to_be_visible()
    expect(toggle).to_have_text('Hide second monitor')
    before = page.locator('#run-view-viewer-A').bounding_box()
    button.click()

    expect(button).to_have_text('Expand')
    expect(button).to_have_attribute('aria-expanded', 'false')
    expect(toggle).to_have_text('Show second monitor')
    expect(toggle).to_have_attribute('aria-expanded', 'false')
    assert page.locator('.monitor[data-side="B"]').get_attribute('data-minimized') == 'true'
    expect(page.locator('#run-view-viewer-B')).to_be_hidden()
    after = page.locator('#run-view-viewer-A').bounding_box()
    assert after['width'] > before['width'] * 1.5, 'monitor A did not take the freed width'
    # The first monitor's NGL canvas follows the new width; the size observer is what makes that happen without a
    # reload, and the canvas's own width is the rendered answer rather than the host's.
    canvas = page.locator('#run-view-viewer-A canvas').bounding_box()
    assert canvas and canvas['width'] >= after['width'] - 2, (canvas, after)
    first = page.locator('.monitor[data-side="A"]').bounding_box()
    header = page.locator('.monitor[data-side="B"] .monitor-head').bounding_box()
    assert header['y'] >= first['y'] + first['height'] - 1, 'the minimized bar is not below the first monitor'

    # The toolbar control is the one always in view; restoring from it must remeasure the NGL canvas without a reload.
    toggle.click()
    expect(toggle).to_have_text('Hide second monitor')
    expect(button).to_have_text('Minimize')
    expect(page.locator('#run-view-viewer-B')).to_be_visible()
    restored = page.locator('#run-view-viewer-B').bounding_box()
    assert restored and restored['width'] > 100 and restored['height'] > 100, restored

    # Minimize again through the toolbar, then reload: the remembered state is the minimized one.
    toggle.click()
    expect(toggle).to_have_text('Show second monitor')
    expect(page.locator('#run-view-viewer-B')).to_be_hidden()

    page.reload()
    page.wait_for_function(
        "() => document.querySelectorAll('.monitor[data-side]').length === 2"
        " && document.querySelector('#run-view-viewer-A canvas')", timeout=30000)
    expect(page.locator('#run-view-minimize-B')).to_have_text('Expand')
    expect(page.locator('#run-view-second-toggle')).to_have_text('Show second monitor')
    expect(page.locator('#run-view-viewer-B')).to_be_hidden()

    page.locator('#run-view-second-toggle').click()
    expect(page.locator('#run-view-minimize-B')).to_have_text('Minimize')
    expect(page.locator('#run-view-second-toggle')).to_have_text('Hide second monitor')
    expect(page.locator('#run-view-viewer-B')).to_be_visible()
    assert errors == []




def test_ngl_is_fetched_only_when_the_run_view_draws_a_stage(dashboard, live_page):
    """The 1.28 MB NGL bundle is the Run view's, not the page's.

    The Runs tab draws no 3D stage, so a load of it must issue no NGL request and define no `window.NGL`; opening the
    Run view must fetch the bundle exactly once and then draw into the stage. The URL is read off the template's own
    `meta[name="ngl-src"]`, the same way the Plotly lazy test reads its meta, so the route stays the one definition.
    """
    seed(dashboard)
    page, errors = live_page
    requests = []
    page.on('request', lambda request: requests.append(request.url))
    page.goto(f'{live_page.base_url}/detergent-validation/runs')
    expect(page.locator('#jobs')).to_be_visible(timeout=30000)
    src = page.evaluate("() => document.querySelector('meta[name=\"ngl-src\"]')?.content")
    assert src, 'the template states no NGL bundle URL, so no panel could ask for one'
    assert not [url for url in requests if src in url], requests
    assert page.evaluate('typeof window.NGL') == 'undefined', 'NGL was already on the page at load'
    assert page.evaluate("() => document.querySelectorAll('script[data-ngl]').length") == 0

    page.locator('#tab-runview').click()
    page.wait_for_function(
        "() => document.querySelector('#run-view-viewer-A')?.runViewStage?.compList?.[0]?.structure",
        timeout=30000)
    assert page.evaluate('!!window.NGL') is True, 'the stage drew without an NGL global'
    assert len([url for url in requests if src in url]) == 1, requests

    # Every monitor asks through the one loader, and a second ask is not a second 1.28 MB download.
    page.evaluate("""async () => {
        const loader = await import('/static/js/ngl-loader.js');
        await Promise.all([loader.ensureNgl(), loader.ensureNgl()]);
    }""")
    assert len([url for url in requests if src in url]) == 1, requests
    assert errors == []


def test_the_selected_runs_actions_live_in_the_run_view(dashboard, live_page):
    """The ledger row keeps one Open; the chosen run's Clone, Rename and state actions are here."""
    seed(dashboard)
    page, errors = live_page
    open_panel(page, live_page, run=CG_RUN)

    actions = page.locator('#run-view-actions')
    expect(actions).to_be_visible()
    expect(actions).to_contain_text('Maltose CG consistency')
    for label in ('Clone', 'Rename…'):
        expect(actions.locator('button', has_text=label)).to_be_visible(timeout=15000)
    actions.locator('button', has_text='Rename…').click()
    expect(page.locator('#rename-run-dialog')).to_be_visible()
    expect(page.locator('#rename-run-current')).to_have_text(CG_RUN)
    page.locator('#rename-run-cancel').click()
    expect(page.locator('#rename-run-dialog')).to_be_hidden()
    assert errors == [], errors

