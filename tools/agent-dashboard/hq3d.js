// Agent HQ 3D floor: low-poly, isometric, flat-shaded. Three.js r160 is vendored in /vendor
// (MIT, see vendor/three.LICENSE), so the page needs no CDN and keeps script-src 'self'.
import * as THREE from "/vendor/three.module.min.js";

const SKIN = 0xffe2c6;

function mat(color, extra = {}) {
  return new THREE.MeshLambertMaterial({ color, flatShading: true, ...extra });
}

function makeAgent(a, deptColor) {
  const g = new THREE.Group();
  const body = new THREE.Mesh(new THREE.CylinderGeometry(0.22, 0.3, 0.6, 6), mat(deptColor));
  body.position.y = 0.3;
  g.add(body);
  const head = new THREE.Group();
  head.position.y = 0.92;
  head.add(new THREE.Mesh(new THREE.IcosahedronGeometry(0.3, 0), mat(SKIN)));
  const hairM = mat(a.look.hair);
  const cap = new THREE.Mesh(new THREE.SphereGeometry(0.32, 6, 3, 0, Math.PI * 2, 0, Math.PI / 2), hairM);
  cap.position.y = 0.04;
  head.add(cap);
  if (a.look.style === "spiky") {
    for (let i = 0; i < 5; i++) {
      const s = new THREE.Mesh(new THREE.ConeGeometry(0.09, 0.28, 4), hairM);
      const ang = (i / 5) * Math.PI * 2;
      s.position.set(Math.cos(ang) * 0.16, 0.3, Math.sin(ang) * 0.16);
      s.rotation.set(Math.sin(ang) * 0.5, 0, -Math.cos(ang) * 0.5);
      head.add(s);
    }
  } else if (a.look.style === "long") {
    const back = new THREE.Mesh(new THREE.BoxGeometry(0.56, 0.6, 0.18), hairM);
    back.position.set(0, -0.12, -0.2);
    head.add(back);
  } else if (a.look.style === "twin") {
    for (const s of [-1, 1]) {
      const tail = new THREE.Mesh(new THREE.IcosahedronGeometry(0.13, 0), hairM);
      tail.position.set(s * 0.36, -0.02, -0.05);
      head.add(tail);
    }
  } else {
    for (const s of [-1, 1]) {
      const side = new THREE.Mesh(new THREE.BoxGeometry(0.1, 0.34, 0.42), hairM);
      side.position.set(s * 0.28, -0.08, 0);
      head.add(side);
    }
  }
  const eyeM = new THREE.MeshBasicMaterial({ color: 0x1b1f24 });
  const eyes = [];
  for (const s of [-1, 1]) {
    const e = new THREE.Mesh(new THREE.BoxGeometry(0.07, 0.11, 0.02), eyeM);
    e.position.set(s * 0.11, 0.0, 0.29);
    head.add(e);
    eyes.push(e);
  }
  if (a.look.acc === "glasses") {
    const gl = new THREE.Mesh(new THREE.TorusGeometry(0.07, 0.012, 4, 8), eyeM);
    for (const s of [-1, 1]) { const c = gl.clone(); c.position.set(s * 0.11, 0, 0.31); head.add(c); }
  } else if (a.look.acc === "headset") {
    const band = new THREE.Mesh(new THREE.TorusGeometry(0.33, 0.025, 4, 10, Math.PI), mat(0x111827));
    band.rotation.y = Math.PI / 2;
    head.add(band);
  } else if (a.look.acc === "goggles") {
    for (const s of [-1, 1]) {
      const gg = new THREE.Mesh(new THREE.CylinderGeometry(0.07, 0.07, 0.04, 6), mat(0x67e8f9));
      gg.rotation.x = Math.PI / 2;
      gg.position.set(s * 0.11, 0.17, 0.27);
      head.add(gg);
    }
  }
  g.add(head);
  // status marker above the head: spins while working
  const marker = new THREE.Mesh(new THREE.OctahedronGeometry(0.1, 0), new THREE.MeshBasicMaterial({ color: 0x38bdf8 }));
  marker.position.y = 1.5;
  marker.visible = false;
  g.add(marker);
  // selection ring
  const ring = new THREE.Mesh(new THREE.RingGeometry(0.38, 0.46, 12), new THREE.MeshBasicMaterial({ color: 0xfde047, side: THREE.DoubleSide }));
  ring.rotation.x = -Math.PI / 2;
  ring.position.y = 0.02;
  ring.visible = false;
  g.add(ring);
  g.userData = { id: a.id, head, eyes, marker, ring, body };
  return g;
}

export function create3D(stage, onSelect, helpers, onFps) {
  const { layout, agentState, ZONES, reduceMotion, getSelected } = helpers;
  const renderer = new THREE.WebGLRenderer({ antialias: false, powerPreference: "low-power" });
  renderer.setPixelRatio(Math.min(devicePixelRatio || 1, 1.5));
  renderer.domElement.setAttribute("role", "img");
  renderer.domElement.setAttribute("aria-label", "Agent HQ floor (3D)");
  stage.replaceChildren(renderer.domElement);

  const scene = new THREE.Scene();
  scene.background = new THREE.Color(0x141b2b);
  scene.add(new THREE.HemisphereLight(0xdfe8ff, 0x2a2f3a, 1.6));
  const sun = new THREE.DirectionalLight(0xffffff, 1.4);
  sun.position.set(8, 14, 6);
  scene.add(sun);

  const camera = new THREE.OrthographicCamera(-1, 1, 1, -1, 0.1, 100);
  camera.position.set(6.5 + 14, 14, 6.5 + 14);
  camera.lookAt(6.5, 0, 6.5);

  const zones = {};
  const agents = new Map();
  const deskM = mat(0xcbd5e1);
  let data = null;
  let built = false;

  function build(s) {
    for (const [dept, d] of Object.entries(s.departments)) {
      const [zx, zy] = ZONES[dept];
      const floor = new THREE.Mesh(new THREE.BoxGeometry(6, 0.2, 6), mat(d.color, { transparent: true, opacity: 0.55 }));
      floor.position.set(zx + 3, -0.1, zy + 3);
      scene.add(floor);
      // gauges: two bars on the front edge (memory, queue)
      const mem = new THREE.Mesh(new THREE.BoxGeometry(0.4, 1, 0.4), mat(d.color));
      const queue = new THREE.Mesh(new THREE.BoxGeometry(0.4, 1, 0.4), mat(0xf43f5e));
      mem.position.set(zx + 5.3, 0, zy + 5.4);
      queue.position.set(zx + 5.8, 0, zy + 4.9);
      scene.add(mem, queue);
      zones[dept] = { floor, mem, queue, color: new THREE.Color(d.color) };
    }
    for (const a of layout(s.agents)) {
      const g = makeAgent(a, s.departments[a.dept].color);
      g.position.set(a.x, 0, a.y);
      g.rotation.y = 0;
      scene.add(g);
      const desk = new THREE.Mesh(new THREE.BoxGeometry(1, 0.45, 0.5), deskM);
      desk.position.set(a.x, 0.225, a.y + 0.7);
      const screen = new THREE.Mesh(new THREE.BoxGeometry(0.5, 0.32, 0.04), new THREE.MeshBasicMaterial({ color: 0x334155 }));
      screen.position.set(a.x, 0.65, a.y + 0.85);
      scene.add(desk, screen);
      agents.set(a.id, { a, g, screen });
    }
    built = true;
  }

  function resize() {
    const w = stage.clientWidth, h = stage.clientHeight;
    renderer.setSize(w, h, false);
    const view = 7, aspect = w / h;
    camera.left = -view * aspect; camera.right = view * aspect; camera.top = view; camera.bottom = -view;
    camera.updateProjectionMatrix();
  }
  const ro = new ResizeObserver(resize);
  ro.observe(stage);
  resize();

  const ray = new THREE.Raycaster();
  const ptr = new THREE.Vector2();
  renderer.domElement.addEventListener("click", (ev) => {
    const r = renderer.domElement.getBoundingClientRect();
    ptr.set(((ev.clientX - r.left) / r.width) * 2 - 1, -((ev.clientY - r.top) / r.height) * 2 + 1);
    ray.setFromCamera(ptr, camera);
    const hit = ray.intersectObjects([...agents.values()].map((x) => x.g), true)[0];
    let o = hit?.object;
    while (o && !o.userData.id) o = o.parent;
    onSelect(o ? o.userData.id : "");
  });

  let raf = 0, frames = 0, last = performance.now();
  function frame(ms) {
    const t = ms / 1000;
    if (data) {
      if (!built) build(data);
      const sel = getSelected();
      for (const { a, g, screen } of agents.values()) {
        const st = agentState(data, a);
        const u = g.userData;
        const working = st.state === "working";
        const bob = reduceMotion ? 0 : working ? Math.abs(Math.sin(t * 9 + a.x)) * 0.08 : Math.sin(t * 2 + a.x) * 0.02;
        g.position.y = bob;
        u.head.rotation.x = working ? 0.25 : st.state === "paused" ? 0.45 : 0;
        u.head.rotation.y = reduceMotion || working ? 0 : Math.sin(t * 0.7 + a.y) * 0.3;
        const blink = !reduceMotion && (t + a.x * 0.37) % 4 < 0.12;
        for (const e of u.eyes) e.scale.y = blink || st.state === "paused" ? 0.15 : 1;
        u.marker.visible = working;
        if (working && !reduceMotion) u.marker.rotation.y = t * 4;
        u.ring.visible = sel === a.id;
        screen.material.color.setHex(working ? 0x38bdf8 : 0x334155);
        const off = st.state === "off";
        u.body.material.opacity = off ? 0.35 : 1;
        u.body.material.transparent = off;
        g.visible = true;
      }
      for (const [dept, z] of Object.entries(zones)) {
        const d = data.departments[dept];
        const memH = Math.max(0.05, Math.min(1, (d.rss_kb || 0) / 102400)) * 2;
        const qH = Math.max(0.05, Math.min(1, (d.counts?.queued || 0) / 10)) * 2;
        z.mem.scale.y = memH; z.mem.position.y = memH / 2;
        z.queue.scale.y = qH; z.queue.position.y = qH / 2;
        z.floor.material.opacity = d.alive ? 0.6 : 0.2;
      }
    }
    renderer.render(scene, camera);
    frames++;
    if (ms - last >= 1000) { onFps((frames * 1000) / (ms - last)); frames = 0; last = ms; }
    raf = requestAnimationFrame(frame);
  }
  raf = requestAnimationFrame(frame);

  return {
    update(s) { data = s; },
    destroy() {
      cancelAnimationFrame(raf);
      ro.disconnect();
      renderer.dispose();
      renderer.domElement.remove();
    },
  };
}
