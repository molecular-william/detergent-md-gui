# CG mapping comparer

A standalone, local-only web app for comparing coarse-grained mappings side by side. Open `index.html` in Chrome,
Edge or another modern browser. No server is needed, and nothing is uploaded.

## What it reads

**Each model is one folder containing exactly one `.itp` and exactly one coordinate file (`.gro` or `.pdb`).**
Add folders one at a time with **Add folder…**. A folder with two or more `.itp` files is **not loaded**: the app
lists the files and asks you to remove the extras. Two or more coordinate files are refused for the same reason.
The reason stays visible in the Models column until dismissed.

A model may also carry a `mapping.map` in its folder. The app reads it automatically. If the mapping file lives
elsewhere, load it with **Add mapping files…**; mapping files are matched to models by their physical bead names and,
when they name one, their molecule.

The `.gro`/`.pdb` must contain the coordinates of the CG beads in topology order. The `.pdb` reader takes the first
model; trajectories are not read.

## How alignment works

Head-group beads are the beads whose Martini type has a polar, nonpolar or charged family (P, N, Q); C-family beads are
treated as tails. With mapping files on both sides, head beads are paired by **shared head-group AA atom names** from
the mapping files: a sugar's `O1`, `O2` or a phosphocholine's `O`, `P`, `N`. Carbon atom names are not used for the
head pairing unless fewer than three pairs share a heteroatom, because carbon numbers can repeat in different places
(it reports when that fallback happens). Tail beads are paired through all shared atom names, and a head bead is never
paired with a tail bead.

The fit is a least-squares rigid rotation and shift of the paired head-bead positions onto the reference. It does not
scale, and bonds and angles are not changed. Without mapping files on both sides, the app falls back to pairing beads
by identical bead name; that only works when both mappings use the same names.

## Comparison tables

The tables are matched through the bead pairs, so a renamed bead can still be compared. There is one table for each
term kind: constraints, bonds, angles and dihedrals. Bond and angle cells show their primary value and force constant;
dihedral cells list each harmonic. A row appears only when at least two shown models have it. Spread is shown only
when every model has exactly one value for that row.

## Limits and behaviour

- Files are read, never written. The app keeps no server-side state; reloading clears everything except the built-in
  demo data.
- Mapping map input is the GROMACS-style `.map` with `[ molecule ]` and `[ atoms ]` (`index atom-name bead-name`).
  A mapping file that does not cover a model's physical bead names is kept but not attached to that model.
- Head/tail classification comes from the Martini type. A chemistry with an apolar bead in its head group would need
  that rule revisited.
- Hiding a model removes it from the 3D scene, alignment and tables. The reference cannot be hidden.
- The internal demo data are real initial parameterizations from this checkout (DDM, OM, UDM, FC12, FC16) with their
  `mapped.gro` coordinates and `mapping.map` files.

## Checks

```bash
node --test apps/cg-mapping-comparer/tests/core.test.cjs
```

The tests cover the topology/coordinate/mapping readers, heteroatom-based head pairing (including the carbon-name
clash between a head bead and another model's tail), term matching through bead pairs and the rigid fit.

`vendor/plotly.min.js` is Plotly.js 7.1.0 from the Python `plotly` package's `package_data`; Plotly.js is MIT licensed.
