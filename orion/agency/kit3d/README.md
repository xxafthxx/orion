# kit3d: the engine for 3D client sites

- `src/index.js`: ORION3D, three.js r170 plus a stage for scroll-driven 3D pages.
- `dist/`: what a client project gets in `assets/3d/` (`orion3d.min.js`, `orion3d.css`, three.js's licence).
  Kept in the repository, so nothing has to be built to use it.
- `skill/`: the `immersive-3d` skill Claude Code reads for a 3D build, with a complete worked example.

To change the engine: edit `src/index.js`, then in this folder run `npm install` once and `npm run build`.
Then run `scripts\test_agency.py` (the `ThreeD` tests draw the example in a headless Chrome and check it), and copy
`skill/example` changes back if you edited the example in a project folder.

`builds.kit_into(project)` copies `dist` and `skill` into a project; `builds.review(project)` photographs a 3D page
shot by shot and reports script errors, empty frames, text that never appears, missing files and draw cost.
