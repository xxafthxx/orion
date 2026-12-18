/* ORION3D showpiece: one model on a lit stage, turning as the page scrolls past it.
   The ready-made scene for ORION's own (local, free) redesigns, and a second worked example for a 3D build.

   <canvas class="o3d-inflow" data-o3d-showpiece data-model="assets/models/x.glb" data-ground="#101826" data-accent="#00adee"></canvas>
   <div class="stage-steps"> <div class="stage-step">…</div> … </div>     one camera position per .stage-step

   The canvas stays in place (sticky) while the steps scroll over it; after the last step the page carries on. */
(function () {
  'use strict';
  const O = window.ORION3D, canvas = document.querySelector('canvas[data-o3d-showpiece]');
  if (!O || !canvas) return;
  const { THREE, create, reveal, lerp, smooth, rand } = O, d = canvas.dataset;
  reveal();
  const ground = d.ground || '#0e141d', accent = d.accent || '#4fb6ff';
  const stage = create({ canvas, background: ground, fov: 30, far: 80, exposure: 1.06, shadows: true, parallax: 0.3, drift: 0.02, grain: 0.035,
    vignette: 0.32, aberration: 0.0008, bloom: { strength: 0.4, radius: 0.7, threshold: 0.9 },
    fog: { color: ground, near: 7, far: 22 }, env: { top: '#9fb6dc', bottom: ground, key: '#ffffff', rim: accent, intensity: 1.0 } });
  window.stage = stage;
  if (!stage.ok) return;
  const scene = stage.scene, C = c => new THREE.Color(c);

  // Light: a white key from the upper right that casts the shadow, the brand colour from behind, a little from the sky.
  const L = stage.lights({ key: { color: '#fff6ea', intensity: 3.1, pos: [3.2, 5.5, 3.6], shadowSize: 2.4 },
                           rim: { color: accent, intensity: 3.4, pos: [-3.5, 2.2, -4.5] }, sky: { top: '#c9d6ee', ground, intensity: 0.5 } });
  L.key.shadow.radius = 6; L.key.shadow.camera.near = 1; L.key.shadow.camera.far = 20; L.key.shadow.camera.updateProjectionMatrix();

  // The floor: a pool of light under the object that fades into the dark, and the object's shadow on it.
  const floor = new THREE.Mesh(new THREE.CircleGeometry(14, 64), new THREE.ShaderMaterial({ uniforms: { a: { value: C(ground).lerp(C('#ffffff'), 0.16) }, b: { value: C(ground) } },
    vertexShader: 'varying vec2 p; void main(){ p = position.xy; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }',
    fragmentShader: 'uniform vec3 a, b; varying vec2 p; void main(){ gl_FragColor = vec4(mix(a, b, smoothstep(0.2, 4.2, length(p))), 1.0); }' }));
  floor.rotation.x = -Math.PI / 2; floor.position.y = -0.02; scene.add(floor);
  const catcher = new THREE.Mesh(new THREE.CircleGeometry(6, 48), new THREE.ShadowMaterial({ opacity: 0.42 }));
  catcher.rotation.x = -Math.PI / 2; catcher.receiveShadow = true; catcher.position.y = 0; scene.add(catcher);
  stage.contact({ pos: [0, 0, 0], size: 1.5, opacity: 0.5 });

  // A thin ring of the brand colour round the object, and dust in the light.
  const ring = new THREE.Mesh(new THREE.TorusGeometry(0.66, 0.004, 8, 160), new THREE.MeshBasicMaterial({ color: C(accent).multiplyScalar(1.7) }));
  ring.position.y = 0.52; ring.rotation.x = 1.25; scene.add(ring);
  const ring2 = new THREE.Mesh(new THREE.TorusGeometry(0.78, 0.003, 8, 160), new THREE.MeshBasicMaterial({ color: C(accent).multiplyScalar(0.9), transparent: true, opacity: 0.6 }));
  ring2.position.y = 0.52; ring2.rotation.x = 1.5; ring2.rotation.y = 0.5; scene.add(ring2);
  const dust = stage.particles({ count: 500, box: [7, 3.4, 7], size: 0.012, color: '#ffffff', opacity: 0.5, drift: [0.02, 0.012, 0.01], twinkle: 0.7 });
  dust.position.y = 1.5;

  // The model. Until it arrives (and if it never does) a plain polished sphere holds its place.
  const pivot = new THREE.Group(); scene.add(pivot);
  const stand = new THREE.Mesh(new THREE.SphereGeometry(0.42, 48, 32), new THREE.MeshStandardMaterial({ color: C('#d9dee6'), roughness: 0.25, metalness: 0.9 }));
  stand.position.y = 0.5; stand.castShadow = true; pivot.add(stand);
  if (d.model) O.loadModel(d.model).then(model => {
    model.traverse(o => { if (o.isMesh) { o.castShadow = true; if (o.material) o.material.envMapIntensity = 1.15; } });
    pivot.remove(stand); pivot.add(model);
    document.documentElement.classList.add('o3d-model');
  }, () => document.documentElement.classList.add('o3d-model'));
  else document.documentElement.classList.add('o3d-model');

  // One camera position per step, taken in turn from four: wide, close from the left, from above, low.
  const shots = [{ pos: [0.3, 0.85, 3.5], look: [0, 0.5, 0] }, { pos: [-1.7, 0.95, 2.1], look: [0, 0.55, 0] },
                 { pos: [1.6, 1.75, 2.0], look: [0, 0.45, 0] }, { pos: [0.4, 0.3, 2.7], look: [0, 0.6, 0] }];
  const steps = [...document.querySelectorAll('.stage-step')];
  stage.chapters(steps.map((el, i) => Object.assign({ el, shift: 0.2, liftPhone: 0.17 }, shots[i % shots.length])));

  stage.onFrame(({ t, u }) => {
    pivot.rotation.y = -0.5 + t * 0.22 + u * 1.25;
    pivot.position.y = 0.035 + Math.sin(t * 0.9) * 0.012;
    ring.rotation.z = t * 0.3; ring2.rotation.z = -t * 0.21; ring.rotation.x = 1.25 + Math.sin(t * 0.4) * 0.08;
  });
  stage.start();
})();
