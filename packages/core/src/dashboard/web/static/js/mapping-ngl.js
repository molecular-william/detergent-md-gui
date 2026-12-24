// A 3D view of a mapped molecule: the atoms where they are, and every bead as a translucent sphere at the centre
// of the atoms it maps. Mounted like the 2D diagram, so the editor can keep both and they cannot disagree -- the
// spheres come from the same server-side function that the panel's 2D circles do.
//
// Everything here rests on primitives measured in this vendored build rather than on what the API is called:
//
//   selection  a bare word is parsed as a residue name, which is why the bead file puts each bead's size class in
//              its residue column; atoms are addressed by position (`@0` is the first).
//   spheres    a representation's opacity is one of its parameters, which is why beads arrive as a file of one
//              atom each instead of as shapes -- the shape primitive in this build builds nothing renderable.
import { applyBeadRadii } from './ngl-beads.js';
import { ensureNgl } from './ngl-loader.js';

const BEAD_COLOURS = {R: 0x4a5568, S: 0x2b6cb0, T: 0xb7791f};
const BEAD_OPACITY = 0.35;                      // translucent enough to read the atoms through a sphere
// Every atom carries its mapping id. The PDB's serials ARE those ids, so a label of `serial` prints the same number
// a table row's `atoms` field lists, which is the whole point of drawing them. `atomindex` would print the
// structure's own 0-based order and send a reader to the wrong atom.
// The parameters live here rather than inline because the panel can add this representation again after removing
// it: two spellings of it would drift, and the drift would be in what the numbers mean.
const LABEL_PARAMETERS = {sele: 'all', labelType: 'serial', labelSize: 2, labelColor: 'black',
                          labelZOffset: 1.5, fixedSize: true, showBackground: true,
                          backgroundColor: 'white', backgroundOpacity: 0.75};

export async function mountOverlay3d(host, context) {
  // NGL appends its canvas to the host and dispose() does not take it away again, so the container is emptied
  // here and in destroy(). Without that, switching molecules leaves one canvas per mount behind.
  // NGL is fetched when this panel opens, not with the page: the editor is the only caller, so the bundle waits
  // for it. The container is emptied first, so a replaced overlay loses its canvas even while the bundle loads.
  host.replaceChildren();
  await ensureNgl();
  const stage = new NGL.Stage(host, {backgroundColor: 'white'});
  // The stage lives in this closure, so the container carries it for the test seam, as the composition panel's
  // workspace carries its own stages. A browser test can then ask the viewer what it actually holds rather than
  // what the code intended to hand it.
  host.overlayStage = stage;
  let signature = null;          // the bead assignment currently drawn, so an unchanged one costs no request
  let generation = 0;            // which update owns the stage; a superseded one stops before it paints
  let labelsWanted = true;       // whether every atom is numbered; the panel's default, and what a toggle sets
  let labelComponent = null;     // the component the numbers are drawn on, null until a structure is loaded
  let labelRepresentation = null; // the numbers themselves, held so they can be taken away without a refetch
  let highlightAtoms = [];        // the selected bead's mapping ids, so a redraw can carry the highlight over
  let highlightRepresentation = null; // the halo over those atoms, held so a selection change costs no request

  // Which atoms the table's selected bead maps, drawn over the molecule. The editor is the only caller and it
  // passes mapping ids (the PDB serials, which the label representation also prints), so the conversion to this
  // build's 0-based positions happens here, once, beside the seam it targets (`@0` is this build's first atom).
  function applyHighlight() {
    if (!labelComponent) return;     // nothing loaded yet: the ids are kept and applied when update() draws
    if (highlightRepresentation) {
      labelComponent.removeRepresentation(highlightRepresentation);
      highlightRepresentation = null;
    }
    if (highlightAtoms.length) {
      const positions = highlightAtoms.filter(id => Number.isInteger(id) && id > 0).map(id => `@${id - 1}`);
      if (positions.length) {
        highlightRepresentation = labelComponent.addRepresentation('spacefill', {
          sele: positions.join(' or '), colorValue: 0xff6b00, opacity: 0.3, radiusScale: 0.6});
      }
    }
    // This build renders on demand, so a change nothing asks it to redraw is a change nobody sees.
    stage.viewer.requestRender();
  }

  function applyLabels() {
    // Safe at any point in the panel's life, including before the first structure arrives: with no component here
    // the wanted state is simply kept, and update() applies it when it next builds the components. That is what
    // lets the panel restore the reader's choice at mount, ahead of the request that draws the molecule.
    if (!labelComponent) return;
    if (labelsWanted && !labelRepresentation) {
      labelRepresentation = labelComponent.addRepresentation('label', LABEL_PARAMETERS);
    } else if (!labelsWanted && labelRepresentation) {
      // The representation goes, not the component: the molecule and the beads stay where they are, so a toggle
      // costs no request and moves nothing.
      labelComponent.removeRepresentation(labelRepresentation);
      labelRepresentation = null;
    } else return;
    // This build renders on demand, so a change nothing asks it to redraw is a change nobody sees.
    stage.viewer.requestRender();
  }

  function note(message) {
    if (message) host.dataset.overlayStatus = message;
    else delete host.dataset.overlayStatus;
  }

  async function request(beadsToDraw) {
    const response = await fetch('/api/mappings/overlay3d', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({molecule_id: context.molecule_id,
                            molecule_family: context.snapshot?.family || '',
                            beads: beadsToDraw.map(bead => ({name: bead.name, size: bead.size,
                                                             type: bead.type, atoms: bead.atoms}))}),
    });
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      throw new Error(body.error || `Overlay unavailable (${response.status})`);
    }
    return response.json();
  }

  async function update(candidate) {
    const token = ++generation;
    const wanted = (candidate?.beads || []).map(bead => ({name: bead.name, size: bead.size, type: bead.type,
                                                          atoms: bead.atoms || []}));
    const key = JSON.stringify(wanted.map(bead => [bead.name, bead.size, bead.atoms]));
    if (key === signature) return;                     // same assignment: nothing to redraw
    signature = key;
    // The panel's load is busy until its own request answers, and the drawing is the second half of that work: a
    // reader that acts the moment the table fills would still catch a cleared stage. The host says when it is drawn.
    host.setAttribute('aria-busy', 'true');
    let payload;
    try {
      payload = await request(wanted);
    } catch (error) {
      note(error.message);
      if (token === generation) host.setAttribute('aria-busy', 'false');
      return;
    }
    // Two edits can overlap -- a re-render while an answer is in flight -- and both used to remove the components and
    // load their own. The loser now stops at every await, so the components on screen are the newest request's only.
    if (token !== generation) { return; }
    note('');
    stage.removeAllComponents();
    // Everything that pointed at the old components points at nothing now: removeAllComponents() disposed them.
    labelComponent = null; labelRepresentation = null; highlightRepresentation = null;
    try {
      // NGL invents bonds from interatomic distances unless the file tells it otherwise: `inferBonds` defaults to
      // `'all'`. The molecule's own bonds are written as CONECT records, and the guess runs *as well*, drawing the
      // model's bonds plus its own -- the same defect the Complexes panel was measured with (a placement frame the
      // model bonds 60 ways, drawn 90). Where the file states its own bonds the guess is switched off, so the
      // reader sees the mapping's molecule; a file that carries no records keeps NGL's bonds rather than being
      // drawn as unconnected dots.
      const moleculeParameters = {ext: 'pdb'};
      if (/^CONECT/m.test(payload.pdb)) moleculeParameters.inferBonds = 'none';
      const molecule = await stage.loadFile(new Blob([payload.pdb], {type: 'text/plain'}), moleculeParameters);
      if (token !== generation) return;
      const beadFile = await stage.loadFile(new Blob([payload.bead_pdb], {type: 'text/plain'}), {ext: 'pdb'});
      if (token !== generation) return;
      if (molecule && molecule.structure) {
        labelComponent = molecule;
        molecule.addRepresentation('ball+stick', {sele: 'all', colorScheme: 'element', radiusScale: 0.9});
        applyLabels();
        applyHighlight();
      }
      // One representation per size class, so a bead keeps its colour: the class is the residue name, which is the
      // form this build's selections resolve. The radius is no longer the representation's business -- the class
      // radius is written onto the structure by `ngl-beads.js`, the one table and the one call, and each
      // representation is told to read it (`radiusType: 'explicit'`). Measured on this vendored build: a `spacefill`
      // left to its own default sizes a bead by its stand-in element's van der Waals radius, which ranks the classes
      // and gets their proportions wrong (carbon and nitrogen are nearly the same size where R/S is 1.15).
      const beadStructure = beadFile && beadFile.structure;
      if (beadStructure && beadStructure.atomCount) {
        applyBeadRadii(beadStructure, {scale: 1});
        for (const [size, colour] of Object.entries(BEAD_COLOURS)) {
          if (!beadStructure.getAtomIndices(new NGL.Selection(size)).length) continue;
          beadFile.addRepresentation('spacefill', {sele: size, color: colour, opacity: BEAD_OPACITY,
                                                   radiusType: 'explicit', radiusScale: 1});
        }
      }
      stage.autoView();
    } catch (error) {
      note(`Could not draw the overlay: ${error.message}`);
    }
    if (token === generation) host.setAttribute('aria-busy', 'false');
    if (!/^HETATM/m.test(payload.pdb)) note('This molecule has no heavy atoms to draw.');
  }

  return {
    update,
    // The panel's toggle. `true` numbers every heavy atom by its mapping id, `false` takes the numbers away; both
    // act on the structure already loaded, so flipping it is instant and costs no request. Before anything is
    // drawn it only records the choice, which update() applies.
    setLabels(visible) { labelsWanted = !!visible; applyLabels(); },
    // The panel's selection. Ids are mapping ids; `[]` takes the halo away. Safe before the first draw and across a
    // redraw, which is why the ids live here rather than in the caller's render.
    highlight(atomIds) { highlightAtoms = (atomIds || []).map(Number); applyHighlight(); },
    destroy() {
      generation += 1;             // a load still in flight must not paint into a disposed stage
      labelComponent = null; labelRepresentation = null; highlightRepresentation = null;
      try { stage.dispose(); } catch (error) { /* a disposed stage is not an error worth showing */ }
      host.replaceChildren();
    },
  };
}
