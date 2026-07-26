/**
 * canvas/ultron-visualizer.js
 * ---------------------------------------------------------------------
 * Cairo's orb, rebuilt as a WebGL (Three.js) particle system instead of
 * the old 2D canvas drawing. Same visual language (gold energy core,
 * orbiting rings) but rendered as a real 3D particle cloud with shader
 * -driven motion so the CPU cost stays flat no matter how many
 * particles are on screen — all per-particle animation happens on the
 * GPU inside the vertex shader, and the JS side only updates a handful
 * of uniforms per frame.
 *
 * Tuned for an Intel UHD 620 (12th-gen i5 integrated graphics): capped
 * particle count, no post-processing/bloom passes (a soft glow sprite
 * fakes the bloom look for near-zero cost), pixel ratio capped at 1.5.
 * Drop PARTICLE_COUNT below if you ever see frame drops.
 *
 * Loaded as a plain classic <script> (not an ES module) so it works
 * straight off Cairo's SimpleHTTPRequestHandler without worrying about
 * module MIME types. It exposes itself as `window.CairoUltronOrb`.
 *
 * Public API (matches the old Orb module exactly):
 *   CairoUltronOrb.init(canvasEl)
 *   CairoUltronOrb.setState(stateName)
 *   CairoUltronOrb.setAmplitude(0..1)
 *   CairoUltronOrb.pause()
 *   CairoUltronOrb.resume()
 *   CairoUltronOrb.destroy()
 * ---------------------------------------------------------------------
 */
(function (global) {
  "use strict";

  // Cap particle count for integrated-graphics performance. 1200 points
  // with this shader comfortably holds 60fps on UHD 620-class GPUs.
  const PARTICLE_COUNT = 1200;

  const COLORS = {
    gold: [0.784, 0.659, 0.306],       // #C8A84E
    goldTaun: [0.831, 0.659, 0.263],   // #D4A843
    amber: [0.851, 0.541, 0.169],      // #D98A2B
    lockdown: [0.565, 0.792, 0.976],   // #90CAF9
  };

  // Per-state target parameters. Everything here is lerped toward on the
  // JS side (cheap — a handful of floats), never per-particle.
  const PRESETS = {
    idle:      { spread: 0.55, tight: 0.30, brightness: 0.55, coreSize: 1.00, ringSpeed: 1.0,  opacity: 1.0,  color: COLORS.gold },
    listening: { spread: 0.90, tight: 0.15, brightness: 0.95, coreSize: 1.10, ringSpeed: 1.3,  opacity: 1.0,  color: COLORS.gold },
    processing:{ spread: 0.32, tight: 0.88, brightness: 0.80, coreSize: 0.90, ringSpeed: 3.6,  opacity: 1.0,  color: COLORS.gold },
    speaking:  { spread: 0.55, tight: 0.45, brightness: 0.85, coreSize: 1.00, ringSpeed: 1.1,  opacity: 1.0,  color: COLORS.amber },
    taun:      { spread: 0.65, tight: 0.28, brightness: 0.62, coreSize: 1.15, ringSpeed: 0.8,  opacity: 1.0,  color: COLORS.goldTaun },
    night:     { spread: 0.42, tight: 0.40, brightness: 0.32, coreSize: 0.88, ringSpeed: 0.45, opacity: 0.6,  color: COLORS.gold },
    lockdown:  { spread: 0.28, tight: 0.72, brightness: 0.55, coreSize: 0.85, ringSpeed: 0.55, opacity: 1.0,  color: COLORS.lockdown },
    eyes_off:  { spread: 0.38, tight: 0.50, brightness: 0.22, coreSize: 0.80, ringSpeed: 0.35, opacity: 0.4,  color: COLORS.gold },
    focus:     { spread: 0.40, tight: 0.55, brightness: 0.40, coreSize: 0.90, ringSpeed: 0.45, opacity: 1.0,  color: COLORS.gold },
    ghost:     { spread: 0.40, tight: 0.50, brightness: 0.0,  coreSize: 0.80, ringSpeed: 0.0,  opacity: 0.0,  color: COLORS.gold },
  };

  const VERT_SHADER = `
    uniform float uTime;
    uniform float uSpread;
    uniform float uTight;
    uniform float uPulse;
    uniform float uPixelRatio;
    uniform float uCoreSize;

    attribute vec3 aSeed;   // x: radius factor 0..1, y: theta, z: phi
    attribute float aPhase; // random 0..1, drift/orbit timing offset
    attribute float aSize;  // per-particle base point size variance

    varying float vCore;

    void main() {
      float r0 = aSeed.x;
      float theta = aSeed.y;
      float phi = aSeed.z;

      // Pull particles toward the center as uTight rises (processing state).
      float r = mix(r0, r0 * 0.15, uTight);

      // Gentle organic drift, damped when tightly contracted.
      float drift = sin(uTime * 0.4 + aPhase * 6.2831) * 0.08;
      r += drift * (1.0 - uTight * 0.6);

      float radius = (0.55 + r * 2.1) * uSpread;

      // Slow orbital rotation, slight per-particle speed variance.
      float orbit = uTime * (0.12 + aPhase * 0.10);
      float th = theta + orbit;

      vec3 pos;
      pos.x = radius * sin(phi) * cos(th);
      pos.y = radius * cos(phi) * 0.85;
      pos.z = radius * sin(phi) * sin(th);

      // Speaking-state vibration: amplitude-driven high-frequency jitter.
      float jitter = uPulse * sin(uTime * 18.0 + aPhase * 40.0) * 0.15 * (1.0 - uTight * 0.3);
      vec3 dir = length(pos) > 0.0001 ? normalize(pos) : vec3(0.0, 1.0, 0.0);
      pos += dir * jitter;

      vec4 mvPosition = modelViewMatrix * vec4(pos, 1.0);
      gl_Position = projectionMatrix * mvPosition;

      float dist = max(-mvPosition.z, 0.001);
      float sizeBoost = 1.0 + uPulse * 0.6;
      gl_PointSize = clamp(aSize * uCoreSize * sizeBoost * uPixelRatio * (140.0 / dist), 1.0, 40.0);

      vCore = 1.0 - smoothstep(0.0, 0.35, r0);
    }
  `;

  const FRAG_SHADER = `
    uniform vec3 uColor;
    uniform float uBrightness;
    varying float vCore;

    void main() {
      vec2 uv = gl_PointCoord - vec2(0.5);
      float d = length(uv);
      float alpha = smoothstep(0.5, 0.0, d);
      alpha *= alpha;
      vec3 col = uColor * (uBrightness * (0.8 + vCore * 1.2));
      gl_FragColor = vec4(col, alpha * uBrightness);
    }
  `;

  function lerp(a, b, t) { return a + (b - a) * t; }
  function clamp01(v) { return Math.max(0, Math.min(1, v)); }
  function lerpVec3(out, target, t) {
    out[0] = lerp(out[0], target[0], t);
    out[1] = lerp(out[1], target[1], t);
    out[2] = lerp(out[2], target[2], t);
    return out;
  }

  function makeGlowTexture() {
    const size = 128;
    const c = document.createElement("canvas");
    c.width = c.height = size;
    const ctx = c.getContext("2d");
    const g = ctx.createRadialGradient(size / 2, size / 2, 0, size / 2, size / 2, size / 2);
    g.addColorStop(0, "rgba(255,255,255,1)");
    g.addColorStop(0.35, "rgba(255,255,255,0.5)");
    g.addColorStop(1, "rgba(255,255,255,0)");
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, size, size);
    const tex = new THREE.CanvasTexture(c);
    tex.needsUpdate = true;
    return tex;
  }

  function buildOrb() {
    let canvas, renderer, scene, camera;
    let coreGroup, points, glowSprite;
    let rings = [];
    let raf = null;
    let paused = false;
    let destroyed = false;
    let ready = false;
    let resizeObserver = null;

    let stateName = "idle";
    let target = PRESETS.idle;
    let amplitudeTarget = 0;
    let smoothedAmp = 0;

    // Current (lerped) values.
    const cur = {
      spread: PRESETS.idle.spread,
      tight: PRESETS.idle.tight,
      brightness: PRESETS.idle.brightness,
      coreSize: PRESETS.idle.coreSize,
      ringSpeed: PRESETS.idle.ringSpeed,
      opacity: PRESETS.idle.opacity,
      color: PRESETS.idle.color.slice(),
    };

    let t0 = 0;
    let lastFrame = 0;

    function resize() {
      if (!renderer || !canvas) return;
      const w = canvas.clientWidth || canvas.width || 280;
      const h = canvas.clientHeight || canvas.height || 280;
      renderer.setSize(w, h, false);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
    }

    function buildParticles() {
      const geo = new THREE.BufferGeometry();
      const seeds = new Float32Array(PARTICLE_COUNT * 3);
      const phases = new Float32Array(PARTICLE_COUNT);
      const sizes = new Float32Array(PARTICLE_COUNT);
      // Position attribute is unused by the shader (we compute position
      // from aSeed) but Three.js requires one to know the draw range.
      const positions = new Float32Array(PARTICLE_COUNT * 3);

      for (let i = 0; i < PARTICLE_COUNT; i++) {
        const r0 = Math.pow(Math.random(), 0.55);
        const theta = Math.random() * Math.PI * 2;
        const phi = Math.acos(2 * Math.random() - 1);
        seeds[i * 3 + 0] = r0;
        seeds[i * 3 + 1] = theta;
        seeds[i * 3 + 2] = phi;
        phases[i] = Math.random();
        sizes[i] = 0.6 + Math.random() * 1.1;
      }

      geo.setAttribute("position", new THREE.BufferAttribute(positions, 3));
      geo.setAttribute("aSeed", new THREE.BufferAttribute(seeds, 3));
      geo.setAttribute("aPhase", new THREE.BufferAttribute(phases, 1));
      geo.setAttribute("aSize", new THREE.BufferAttribute(sizes, 1));

      const mat = new THREE.ShaderMaterial({
        uniforms: {
          uTime: { value: 0 },
          uSpread: { value: cur.spread },
          uTight: { value: cur.tight },
          uPulse: { value: 0 },
          uPixelRatio: { value: renderer.getPixelRatio() },
          uCoreSize: { value: cur.coreSize },
          uColor: { value: new THREE.Vector3(cur.color[0], cur.color[1], cur.color[2]) },
          uBrightness: { value: cur.brightness },
        },
        vertexShader: VERT_SHADER,
        fragmentShader: FRAG_SHADER,
        transparent: true,
        depthWrite: false,
        depthTest: false,
        blending: THREE.AdditiveBlending,
      });

      return new THREE.Points(geo, mat);
    }

    function buildRing(radius, tiltX, tiltY, segments) {
      segments = segments || 96;
      const pts = [];
      for (let i = 0; i <= segments; i++) {
        const a = (i / segments) * Math.PI * 2;
        pts.push(new THREE.Vector3(Math.cos(a) * radius, Math.sin(a) * radius, 0));
      }
      const geo = new THREE.BufferGeometry().setFromPoints(pts);
      const mat = new THREE.LineBasicMaterial({
        color: new THREE.Color(COLORS.gold[0], COLORS.gold[1], COLORS.gold[2]),
        transparent: true,
        opacity: 0.4,
        blending: THREE.AdditiveBlending,
        depthWrite: false,
      });
      const line = new THREE.LineLoop(geo, mat);
      line.rotation.x = tiltX;
      line.rotation.y = tiltY;
      return line;
    }

    function frame(now) {
      if (destroyed) return;
      raf = requestAnimationFrame(frame);
      if (!ready) return;

      const dt = Math.min(0.05, (now - (lastFrame || now)) / 1000);
      lastFrame = now;
      if (paused) return;

      const elapsed = (now - t0) / 1000;

      // Smooth toward the current state's target params — O(1) per frame.
      const LERP_T = 0.06;
      cur.spread = lerp(cur.spread, target.spread, LERP_T);
      cur.tight = lerp(cur.tight, target.tight, LERP_T);
      cur.brightness = lerp(cur.brightness, target.brightness, LERP_T);
      cur.coreSize = lerp(cur.coreSize, target.coreSize, LERP_T);
      cur.ringSpeed = lerp(cur.ringSpeed, target.ringSpeed, LERP_T);
      cur.opacity = lerp(cur.opacity, target.opacity, LERP_T);
      lerpVec3(cur.color, target.color, LERP_T);

      smoothedAmp = lerp(smoothedAmp, amplitudeTarget, 0.18);
      const pulse = stateName === "speaking" ? smoothedAmp : 0;

      const mat = points.material;
      mat.uniforms.uTime.value = elapsed;
      mat.uniforms.uSpread.value = cur.spread;
      mat.uniforms.uTight.value = cur.tight;
      mat.uniforms.uPulse.value = pulse;
      mat.uniforms.uCoreSize.value = cur.coreSize * (stateName === "speaking" ? 1 + pulse * 0.5 : 1);
      mat.uniforms.uColor.value.set(cur.color[0], cur.color[1], cur.color[2]);
      mat.uniforms.uBrightness.value = cur.brightness * cur.opacity;

      // Glow sprite tracks the core's brightness/size for a cheap bloom look.
      const glowScale = 1.1 * cur.coreSize * (1 + pulse * 0.4);
      glowSprite.scale.setScalar(glowScale * 1.6);
      glowSprite.material.opacity = clamp01(cur.brightness * 0.9 * cur.opacity);
      glowSprite.material.color.setRGB(cur.color[0], cur.color[1], cur.color[2]);

      // Rings spin independently of particle contraction — during
      // "processing" they visibly speed up while the core shrinks.
      rings.forEach((ring, i) => {
        const dir = i % 2 === 0 ? 1 : -1;
        const baseSpeed = 0.12 + i * 0.05;
        ring.rotation.z += dir * baseSpeed * cur.ringSpeed * dt;
        ring.material.opacity = 0.4 * cur.opacity;
        ring.material.color.setRGB(cur.color[0], cur.color[1], cur.color[2]);
      });

      coreGroup.visible = cur.opacity > 0.02 || stateName !== "ghost";
      renderer.render(scene, camera);
    }

    return {
      init(canvasEl) {
        canvas = canvasEl;
        if (typeof THREE === "undefined") {
          console.warn("[ultron-visualizer] Three.js not loaded; orb disabled.");
          return;
        }
        try {
          renderer = new THREE.WebGLRenderer({
            canvas,
            alpha: true,
            antialias: true,
            powerPreference: "low-power",
          });
        } catch (e) {
          console.warn("[ultron-visualizer] WebGL unavailable; orb disabled.", e);
          return;
        }
        renderer.setClearColor(0x000000, 0);
        renderer.setPixelRatio(Math.min(global.devicePixelRatio || 1, 1.5));

        scene = new THREE.Scene();
        camera = new THREE.PerspectiveCamera(45, 1, 0.1, 100);
        camera.position.set(0, 0, 4.2);
        camera.lookAt(0, 0, 0);

        coreGroup = new THREE.Group();
        scene.add(coreGroup);

        points = buildParticles();
        coreGroup.add(points);

        glowSprite = new THREE.Sprite(
          new THREE.SpriteMaterial({
            map: makeGlowTexture(),
            color: new THREE.Color(cur.color[0], cur.color[1], cur.color[2]),
            transparent: true,
            opacity: cur.brightness,
            blending: THREE.AdditiveBlending,
            depthWrite: false,
          })
        );
        glowSprite.scale.setScalar(1.6);
        coreGroup.add(glowSprite);

        rings = [
          buildRing(1.35, Math.PI / 2.3, 0.2, 96),
          buildRing(1.65, Math.PI / 3.1, Math.PI / 5, 96),
          buildRing(1.9, Math.PI / 6, Math.PI / 2.4, 72),
        ];
        rings.forEach((r) => scene.add(r));

        resize();
        if (typeof ResizeObserver !== "undefined") {
          resizeObserver = new ResizeObserver(resize);
          resizeObserver.observe(canvas);
        } else {
          global.addEventListener("resize", resize);
        }

        t0 = performance.now();
        lastFrame = t0;
        ready = true;
        raf = requestAnimationFrame(frame);
      },

      setState(name) {
        stateName = name;
        target = PRESETS[name] || PRESETS.idle;
      },

      setAmplitude(a) {
        amplitudeTarget = clamp01(a);
      },

      pause() {
        paused = true;
      },

      resume() {
        paused = false;
        lastFrame = performance.now();
      },

      destroy() {
        destroyed = true;
        if (raf) cancelAnimationFrame(raf);
        if (resizeObserver) resizeObserver.disconnect();
        else global.removeEventListener("resize", resize);
        if (!ready) return;
        points.geometry.dispose();
        points.material.dispose();
        glowSprite.material.map.dispose();
        glowSprite.material.dispose();
        rings.forEach((r) => { r.geometry.dispose(); r.material.dispose(); });
        renderer.dispose();
      },
    };
  }

  global.CairoUltronOrb = buildOrb();
})(window);
