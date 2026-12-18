---
name: immersive-3d
description: Build a scroll-driven 3D home page for a client site with the ORION3D stage (three.js in one local script). Use when the brief asks for a 3D, immersive or cinematic site. Covers the page skeleton, the stage's functions, how to direct the scene, the budgets, and how to write a scene you cannot see.
---

# A 3D home page that scrolls like a film

The home page is one continuous 3D world behind ordinary HTML. As the visitor scrolls, the camera travels from
one "shot" to the next, and each section of the page is the caption for its shot. Everything that makes the page
a website (headings, text, links, the form) stays real HTML on top, so it is readable, searchable and usable
without the picture.

`example/` in this skill is a complete, working page built this way (a construction company): `index.html`,
`site.css`, `scene.js`. Read all three before you write anything. Copy its structure, never its scene: the next
client is a different business and must get its own world.

## The files you are given

- `assets/3d/orion3d.min.js`: the engine. ONE classic script, global `ORION3D`. It contains three.js r170
  (`ORION3D.THREE`). Do not add another copy of three.js, a CDN link, `import` statements or `type="module"`:
  the site has to open straight from disk, where modules and `fetch` do not work.
- `assets/3d/orion3d.css`: the canvas, the loading veil and the text-reveal rules. Link it before the site's CSS.
- `assets/3d/photos.js` (sometimes): the client's photographs for use inside the scene. The engine fetches it by
  itself when it is needed. Do not link it.

- `assets/3d/showpiece.js`: a ready scene for ONE model on a lit stage (a sticky canvas with class `o3d-inflow`
  and one camera position per `.stage-step`). It is what ORION's own local redesigns use. Read it as a second,
  short example; use it as it is only if the brief asks for a model showcase and nothing more.

You write: `index.html`, the site's stylesheet, and `assets/scene.js` (a classic script, wrapped in a function).

## Page skeleton

```html
<link rel="stylesheet" href="assets/3d/orion3d.css">
<link rel="stylesheet" href="assets/site.css">
...
<body>
<canvas id="stage"></canvas>
<div class="o3d-veil"></div>
<div class="o3d-page">            <!-- everything of the page itself -->
  <header>…</header>
  <main>
    <section class="ch" id="hero"> <div class="copy"> <h1 data-reveal="words">…</h1> <p data-reveal>…</p> </div> </section>
    <section class="ch right" id="work"> … </section>
  </main>
  <footer>…</footer>
</div>
<script src="assets/3d/orion3d.min.js"></script>
<script src="assets/scene.js"></script>
</body>
```

- One `<section>` per shot, each about 130 to 160 viewport heights tall (`min-height: 150vh`), the hero 100.
  The camera is exactly at a shot when its section's middle is at the middle of the screen, so put the words in
  the vertical middle of the section (or pinned low for a wide establishing shot).
- Words on one side, subject on the other. Keep the text column narrow (about 30rem) and put a shade behind it
  on its side of the section (see `.ch::before` in the example), because the picture behind it changes.
- `data-reveal` brings text in as it enters: plain (fades up), `="words"` (a heading, word by word),
  `="stagger"` (children one after another). Nothing is hidden when the script did not run.
- `html.no-3d` is set when WebGL is missing: give the body a still background there (a gradient in the scene's
  colours). `html.o3d-still` is set for a visitor who asked for less motion: the scene still draws and follows
  the scroll, but nothing moves by itself.

## The stage

```js
(function () {
  const { THREE, create, reveal, smooth, lerp, clamp, rand, path, range, ease, fbm, noise2, glsl } = ORION3D;
  reveal();
  const stage = create({ canvas: '#stage', background: '#05080f', fog: { color: '#0b1a33', density: 0.002 },
    fov: 40, far: 4000, exposure: 1, bloom: { strength: 0.6, radius: 0.78, threshold: 0.86 }, grain: 0.045,
    vignette: 0.34, env: { top: '#5d86c9', bottom: '#04060b', key: '#ffd0a0', rim: '#39b8ff', intensity: 0.85 } });
  if (!stage.ok) return;                       // no WebGL: the page carries on as plain HTML
  // … build objects into stage.scene …
  stage.chapters([ { el: '#hero', pos: [-44, 5, 74], look: [2, 27, 0], shift: 0.2 }, … ]);
  stage.onFrame(({ t, dt, u }) => { /* move things; u is the scroll in chapters: 0 at the first, 1 at the second */ });
  stage.start();
})();
```

| Call | What it gives |
| --- | --- |
| `create(opts)` | The stage: `stage.scene`, `stage.camera`, `stage.renderer`, `stage.ok`, `stage.tier` (`high`, `mid`, `low`). Options: `background`, `fog {color, density}` or `{color, near, far}`, `fov`, `near`, `far`, `exposure`, `bloom {strength, radius, threshold}` or `false`, `grain`, `vignette`, `aberration`, `env {top, bottom, key, rim, intensity}` or `false`, `shadows`, `damping`, `settle`, `parallax`, `drift`. |
| `stage.chapters([...])` | The camera's road. Each: `el` (a section or any marker element), `pos`, `look`, optional `fov`, `roll`, `shift`, `lift`, `liftPhone`. The path between shots is smooth and never overshoots. |
| `stage.onFrame(fn)` | `fn({ t, dt, u, scroll, pointer })` before every frame. `t` stands still under reduced motion. |
| `stage.between(a, b)` / `stage.chapter(i)` / `stage.through(el)` | Scroll progress: 0→1 between chapters a and b; 1 at chapter i falling to 0 at its neighbours; an element's own trip through the screen. `smooth(u, a, b)` is the eased form of the first. |
| `stage.pick(high, mid, low)` | A value for the device's tier. Use it for every count: particles, instances, mesh resolution. |
| `stage.lights({ key, rim, sky })` | Key, rim and hemisphere light in one call; returns them. |
| `stage.sky({ top, horizon, bottom, spread, stars, sun: { dir, color, intensity, size, hug } })` | A sky dome. `hug: 5` keeps the sun's glow low along the horizon (dawn, dusk). Its uniforms can be animated. |
| `stage.terrain({ at, size, res, height, scale, seed, ridge, flat, terrace, island, color, flatShading, wire })` | Land from layered noise, with `.heightAt(x, z)`. |
| `stage.grid({ size, step, major, color, opacity, fade, y })` | A drawn ground grid that fades with distance. |
| `stage.particles({ count, box, size, color, opacity, drift, twinkle })` | Dust, snow, sparks; set `.position`. |
| `stage.glow({ color, size, intensity, pos })` | A soft ball of light facing the camera: a lamp's halo, a signal. |
| `stage.contact({ pos, size, opacity, stretch })` | The soft dark patch on the floor under a standing object, so it does not float. |
| `stage.instances(geometry, material, count, (i, o) => {...})` | Many copies in one draw call; `.each(fn)` moves them again. |
| `stage.photo('assets/photo-3.jpg', { width, radius })` | One of the client's photographs as a card in the scene. |
| `path([v0, v1, …])` | A smooth, non-overshooting curve through per-chapter values: `const sunY = path([...]); sunY(u)`. |
| `rand(seed)`, `fbm`, `noise2`, `glsl.noise` | Repeatable randomness and noise, in JS and for shaders (`o3dNoise`, `o3dFbm`). |
| `ORION3D.loadModel('assets/models/x.glb')` | A promise of a `.glb` model's root object, only for the model files the brief lists (the owner supplied them). Add it in `.then(...)`, scale and place it, and let the scene work before it arrives. No Draco or KTX2 compression. |

`shift` is how the subject stays clear of the words: aim the camera straight AT the subject, then `shift: 0.2`
slides the whole picture a fifth of the screen to the right (words on the left), `-0.2` the other way. On an
upright phone `shift` is ignored and the picture is lifted instead, because there the words sit under the subject.

## Directing it

1. **One world, from this business's real work.** List what the brief says the business actually does and makes,
   and build the world out of those things: a builder gets a structure going up, a railway, a quarry; a dentist
   might get light through glass and enamel-white forms; a restaurant its kitchen's fire and its table. Never a
   stock "tech" scene (floating orbs, neon grids for their own sake) and never an object the business has
   nothing to do with.
2. **A shot per section, and something that changes in each.** A shot is a camera position, a subject, and one
   thing driven by the scroll (`u`): floors stack, windows light, a surface changes, the sun comes up. Scroll
   that only moves the camera past still objects feels like a slideshow.
3. **Facts become pictures.** A number in the brief (41 buildings, 1,600 apartments, founded 1991) is a scene:
   41 buildings. Use the real count. Do not illustrate a number the brief does not give.
4. **One light story.** Pick a time of day and keep it: a low warm key from one side, a cool rim from the other,
   fog in the horizon's colour, the brand colour only for small emissive accents. Dark scenes forgive simple
   geometry; flat noon light exposes it.
5. **Shapes from code.** You have boxes, cylinders, cones, extrusions, instancing, noise and shaders, and no
   3D artist. Choose subjects that are honestly made of those: architecture, structures, machines, terrain,
   pipes, vehicles in silhouette, light. Do not attempt people, animals, faces, food or anything organic: they
   come out wrong. Where the business is about such things, show its place, tools and light instead, and use
   its photographs (in the HTML, or `stage.photo`) for the rest.
6. **Detail where the camera is.** A shot's subject gets the triangles and the small parts (rails and sleepers,
   bracing, mullions). What is far away is a silhouette in fog.
7. **Their photographs stay.** Put the client's real photographs in the HTML beside the words of the shot they
   belong to. The 3D world is the stage; the photographs are the proof.

## Craft: what separates a made thing from a pile of boxes

A first attempt usually comes out as flat slabs under even light. These are what fix it, in order of effect:

- **No bare boxes near the camera.** A manufactured object has rounded edges and more than one part. Use
  `ORION3D.RoundedBoxGeometry(w, h, d, 4, radius)`, `THREE.LatheGeometry` (anything turned: lamps, bowls, stools,
  columns), `CapsuleGeometry`, `TubeGeometry` along a curve (arms, cables, rails), and `ExtrudeGeometry` with a
  bevel (signs, profiles, anything cut from a sheet). A chair is a padded seat, a back, a base, a stem and
  armrests, each with a radius, not three slabs.
- **Three materials per object, not one.** Body, trim and one accent: for example matte body (roughness 0.7),
  metal trim (metalness 1, roughness 0.25, it will reflect the stage's `env`), and a small emissive or
  brand-coloured part. Glass is `MeshPhysicalMaterial` with `transmission` only on one or two small things.
- **Ground everything.** Indoors and in close shots create the stage with `shadows: true`, set `castShadow` on
  the subject and `receiveShadow` on the floor, and give the key light a `shadowSize` just bigger than the room.
  Everywhere else put a `stage.contact(...)` under each standing object.
- **Light a subject, not a room.** One warm key at an angle, a dimmer cool rim from behind, the rest falling
  into shade. A lamp in the scene should visibly light what is under it (a `SpotLight` or `PointLight` plus a
  `stage.glow` at the bulb). A wall evenly lit from edge to edge is a mistake.
- **Break up big flat surfaces.** A wall gets a skirting board, a door frame, a shelf or a window with a
  reveal; a floor gets boards, tiles or a rug (vertex colours or a short shader); a street gets kerbs, lamp posts
  and drain covers. Nothing larger than a third of the frame should be one flat colour.
- **Real sizes.** Work in metres and keep things their true size (a door 2.0 by 0.8, a chair seat 0.5 high, a
  storey 3). Wrong proportions are what make simple geometry look like a toy.
- **Frame like a photographer.** Subject on a third, something dark in the foreground or at the frame's edge,
  depth behind it. Use a longer lens (fov 28 to 36) for objects and a wider one (40 to 50) for places.

## Steady pictures: no flicker, no surfaces fighting

A scene that shimmers as the camera moves looks broken however good it is in a still. ORION measures this for
every shot (it turns the camera a quarter of a pixel and sees what changes). The causes, and what to do:

- **Two surfaces in the same place (z-fighting).** Never put one face exactly on, or within about 20 cm of,
  another face that is also visible: a floor lying on the ground, a sign on a wall, a skin around a frame, a
  decal. Move one clearly proud of the other (half a metre at building scale, a few centimetres in a room), hide
  the one that is covered (`visible = false` or scale it to nothing), or give the top one `polygonOffset: true,
  polygonOffsetFactor: -4, polygonOffsetUnits: -8`. Things that stand on the ground should sink a little INTO it,
  not sit on it. Land that overlaps other land should dip under it at its edges.
- **Depth range.** The stage sets `near` from `far` (far / 4000). Keep `far` as small as the scene allows and do
  not set `near` below a tenth of the closest thing the camera ever gets to. A `near` of 0.1 with a `far` of 4000
  makes walls 20 cm apart flicker through each other from across the site.
- **Patterns finer than a pixel.** Windows, bricks, grilles and tiles drawn in a shader sparkle once a cell is
  smaller than a few pixels. Size the pattern by how big it is on screen (`fwidth`): the example's `panes()`
  merges windows into larger blocks with distance and fades to an average far away. Do the same for any grid.
- **Hashes on values that are not exactly equal.** A random-per-cell value must be computed from whole numbers.
  A varying (even one that is "the same" for the whole object) arrives with tiny differences from pixel to
  pixel, and a hash turns those into salt-and-pepper noise. `floor(...)` or round everything that goes into a
  hash. This is the commonest cause of "buggy texture" in a first build.
- **Hairlines.** Wires, railings and bracing thinner than about a pixel crawl. Make them at least 6 to 8 cm at
  building scale, or drop them from shots where they are far away.

## Budgets (checked by ORION after the build)

- At most 150 draw calls and 600,000 triangles in any shot. Many similar things are ONE `stage.instances` call.
- No allocation inside `onFrame`: create vectors, colours and arrays once, outside it.
- No texture files except the client's photographs. Draw patterns (windows, strata, rust) in a shader or with
  vertex colours.
- At most 4 point lights. Lamps are `stage.glow` sprites; only the few that must light a surface get a light.
- Every count goes through `stage.pick(...)` so a phone draws less.
- Emissive colours above 1 bloom. Keep lit windows and lamps near 1.2; three or four times that washes the frame.

## Writing a scene you cannot see

You cannot open a browser. ORION photographs the page at every shot (desktop and phone), reads the script
errors, and gives you the pictures for a second pass. Until then, write so that the first render is close:

- Decide the world's layout on paper first, in metres, with the subject of each shot at a known place. Write the
  coordinates down as constants and compute camera positions from them.
- For each shot, check by arithmetic that the subject is inside the view: the camera sees about `2 × distance ×
  tan(fov / 2)` metres vertically, and nothing but ground and sky may sit between camera and subject.
- Keep the camera at least 2 m above the ground and outside every solid object at every chapter. The path
  between chapters is a smooth curve through the positions: make sure the straight line between two neighbouring
  shots does not pass through a building or a hill.
- A shader that does not compile draws nothing. Keep custom shaders short, declare every uniform and varying on
  both sides, end every statement, and prefer `MeshStandardMaterial` wherever it will do. With `fog: true` on a
  `ShaderMaterial`, merge `THREE.UniformsLib.fog` and include the four fog chunks as the example does.
- `MeshStandardMaterial` needs light: with no lights and no `env` a scene is black. Call `stage.lights()`.
- Fog is exponential in distance squared: with density 0.002, things 800 m away are mostly fog. Put far scenery
  where the fog leaves it as a silhouette, or lower the density.
- Call `stage.start()` last, once.

When the pictures come back, look at each as a film still: Is the subject clear of the words? Is anything
black, empty, clipped by the frame edge, or blown out to white? Does every shot read at a glance? Fix the
scene, not the caption.

## What stays true from the brief

Every rule of `brief/BRIEF.md` still holds: nothing invented, the real contacts, one `<h1>`, `noindex`, works at
390, 768 and 1440 pixels, usable by keyboard. The inner pages (about, services, contact and so on) are ordinary
fast pages in the same type and colours, without the 3D stage, and the home page links to them.
