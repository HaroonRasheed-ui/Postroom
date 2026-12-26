/**
 * Apex / Postroom global neural motion engine (Canvas 2D, no dependencies).
 *
 * Modelled on the portfolio's NeuralCanvas (drifting nodes + distance-based synapses,
 * signal packets, pointer magnetism, click/scroll ripples, section shockwaves) and
 * extended with: depth layers + pointer parallax, floating dust, golden energy waves,
 * rotating geometric structures, pointer links + cursor glow, per-route intensity,
 * adaptive quality tiers and a Full / Reduced / Off motion mode.
 *
 * One instance lives for the whole app session (see MotionBackground.jsx). Route changes
 * call pulse() + setIntensity() instead of re-creating anything, so motion never resets.
 * Theme is observed directly on <html data-theme>, so React never re-renders for motion.
 */
import { getMotionMode, onMotionChange } from "./motionPrefs";

const TAU = Math.PI * 2;

const PALETTE = {
  dark: {
    line: "232, 200, 120",
    node: ["#F3DFA9", "#E8C878", "#C9A04A", "#D9A066"],
    packet: "255, 236, 180",
    dust: "243, 223, 169",
    waves: ["224, 178, 92", "184, 115, 69", "243, 223, 169"],
    geo: "232, 200, 120",
    ripple: "232, 200, 120",
    glow: "232, 200, 120",
    lineAlpha: 0.36,
    nodeAlpha: 0.9,
    dustAlpha: 0.55,
    waveAlpha: 0.30,
    geoAlpha: 0.20,
    glowAlpha: 0.13,
  },
  light: {
    // Darker bronze strokes at higher alpha: thin gold lines on cream need more weight
    // than on chocolate to read as clearly.
    line: "122, 90, 32",
    node: ["#7A5A20", "#9A7428", "#B0683A", "#B8902F"],
    packet: "150, 108, 30",
    dust: "122, 90, 32",
    waves: ["160, 118, 36", "176, 104, 58", "190, 148, 60"],
    geo: "122, 90, 32",
    ripple: "150, 108, 30",
    glow: "201, 160, 74",
    lineAlpha: 0.46,
    nodeAlpha: 0.92,
    dustAlpha: 0.55,
    waveAlpha: 0.38,
    geoAlpha: 0.26,
    glowAlpha: 0.22,
  },
};

// Quality tiers. The engine starts at the best tier the device is likely to handle and
// steps down automatically if frames take too long (never resets the scene).
const TIERS = [
  { name: "low", dpr: 1, density: 30000, maxNodes: 46, dust: 36, fps: 30 },
  { name: "mid", dpr: 1.25, density: 21000, maxNodes: 78, dust: 64, fps: 60 },
  { name: "high", dpr: 1.75, density: 15500, maxNodes: 110, dust: 96, fps: 60 },
];

const rand = (a, b) => a + Math.random() * (b - a);

let pendingIntensity = 0.8;
let engine = null;

export function getMotionEngine() {
  return engine;
}

export function setRouteIntensity(value, { pulse = true } = {}) {
  pendingIntensity = value;
  if (engine) {
    engine.setIntensity(value);
    if (pulse) engine.pulse();
  }
}

export function mountMotionEngine(canvas, parallaxEl) {
  if (engine) engine.destroy();
  engine = new NeuralEngine(canvas, parallaxEl);
  return engine;
}

export function unmountMotionEngine(instance) {
  if (engine === instance) {
    engine.destroy();
    engine = null;
  }
}

class NeuralEngine {
  constructor(canvas, parallaxEl) {
    this.canvas = canvas;
    this.parallaxEl = parallaxEl;
    this.ctx = canvas.getContext("2d", { alpha: true });
    this.nodes = [];
    this.dust = [];
    this.packets = [];
    this.ripples = [];
    this.time = 0;
    this.raf = 0;
    this.lastFrame = 0;
    this.intensity = pendingIntensity;
    this.targetIntensity = pendingIntensity;
    this.pointer = { x: -9999, y: -9999, active: false, sx: 0, sy: 0 };
    this.parallax = { x: 0, y: 0 };
    this.mode = getMotionMode();
    this.dark = document.documentElement.getAttribute("data-theme") === "dark";
    this.frameCount = 0;
    this.workAvg = 4;
    this.lastTierChange = 0;
    this.stats = { tier: "", fps: 0, nodes: 0, workMs: 0 };
    this._fpsFrames = 0;
    this._fpsT0 = performance.now();

    const cores = navigator.hardwareConcurrency || 4;
    const mobile = window.innerWidth < 768;
    this.maxTier = mobile ? 1 : cores >= 8 ? 2 : 1;
    this.tier = this.maxTier;

    this.resize(true);
    this.bind();
    this.start();
  }

  // ------------------------------------------------------------------ setup
  get T() {
    return TIERS[this.tier];
  }

  get P() {
    return this.dark ? PALETTE.dark : PALETTE.light;
  }

  targetNodeCount() {
    const area = this.w * this.h;
    const mobile = this.w < 768;
    const n = Math.round(area / this.T.density);
    return Math.max(mobile ? 22 : 30, Math.min(this.T.maxNodes, mobile ? Math.min(n, 40) : n));
  }

  makeNode() {
    const z = rand(0.45, 1); // depth: 1 = near
    return {
      x: rand(0, this.w),
      y: rand(0, this.h),
      vx: rand(-0.35, 0.35),
      vy: rand(-0.35, 0.35),
      z,
      r: rand(1.2, 2.6) * (0.6 + z * 0.6),
      color: this.P.node[Math.floor(Math.random() * this.P.node.length)],
      ci: Math.floor(Math.random() * 4),
      pulse: rand(0, TAU),
      pulseSpeed: rand(0.015, 0.045),
      accent: Math.random() < 0.18,
      sx: 0,
      sy: 0,
    };
  }

  makeDust() {
    return {
      x: rand(0, this.w),
      y: rand(0, this.h),
      vy: -rand(0.05, 0.22),
      vx: rand(-0.06, 0.06),
      z: rand(0.15, 0.55),
      r: rand(0.5, 1.5),
      tw: rand(0, TAU),
    };
  }

  syncCounts() {
    const nTarget = this.targetNodeCount();
    while (this.nodes.length < nTarget) this.nodes.push(this.makeNode());
    if (this.nodes.length > nTarget) this.nodes.length = nTarget;
    const dTarget = this.w < 768 ? Math.round(this.T.dust * 0.5) : this.T.dust;
    while (this.dust.length < dTarget) this.dust.push(this.makeDust());
    if (this.dust.length > dTarget) this.dust.length = dTarget;
    this.stats.nodes = this.nodes.length;
  }

  resize(first = false) {
    const prevW = this.w || window.innerWidth;
    const prevH = this.h || window.innerHeight;
    this.w = window.innerWidth;
    this.h = window.innerHeight;
    this.dpr = Math.min(window.devicePixelRatio || 1, this.T.dpr);
    this.canvas.width = Math.round(this.w * this.dpr);
    this.canvas.height = Math.round(this.h * this.dpr);
    this.ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    if (!first) {
      // keep the scene: rescale positions instead of regenerating
      const sx = this.w / prevW;
      const sy = this.h / prevH;
      for (const n of this.nodes) { n.x *= sx; n.y *= sy; }
      for (const d of this.dust) { d.x *= sx; d.y *= sy; }
    }
    this.maxDist = this.w < 768 ? 115 : 160;
    this.buildGradients();
    this.syncCounts();
    if (!this.raf) this.draw();
  }

  buildGradients() {
    const ctx = this.ctx;
    this.waveGrads = this.P.waves.map((rgb) => {
      const g = ctx.createLinearGradient(0, 0, this.w, 0);
      g.addColorStop(0, `rgba(${rgb}, 0)`);
      g.addColorStop(0.2, `rgba(${rgb}, 0.9)`);
      g.addColorStop(0.55, `rgba(${rgb}, 1)`);
      g.addColorStop(0.85, `rgba(${rgb}, 0.8)`);
      g.addColorStop(1, `rgba(${rgb}, 0)`);
      return g;
    });
  }

  setTheme(dark) {
    if (dark === this.dark) return;
    this.dark = dark;
    for (const n of this.nodes) n.color = this.P.node[n.ci];
    this.buildGradients();
    if (!this.raf) this.draw();
  }

  setIntensity(v) {
    this.targetIntensity = Math.max(0.2, Math.min(1, v));
    if (!this.raf) {
      this.intensity = this.targetIntensity;
      this.draw();
    }
  }

  setMode(mode) {
    this.mode = mode;
    this.start();
  }

  // ------------------------------------------------------------------ events
  bind() {
    this._onResize = () => {
      if (this._resizeQueued) return;
      this._resizeQueued = true;
      requestAnimationFrame(() => {
        this._resizeQueued = false;
        this.resize();
      });
    };
    this._onMove = (e) => {
      if (e.pointerType === "touch") return;
      const p = this.pointer;
      if (p.active && this.mode === "full") {
        const speed = Math.hypot(e.clientX - p.x, e.clientY - p.y);
        if (speed > 34 && Math.random() < 0.18 && this.ripples.length < 8) {
          this.addRipple(e.clientX, e.clientY, 110, 0.32, 3.2);
        }
      }
      p.x = e.clientX;
      p.y = e.clientY;
      p.active = true;
    };
    this._onLeave = () => {
      this.pointer.active = false;
    };
    this._onDown = (e) => {
      if (this.mode !== "full") return;
      this.addRipple(e.clientX, e.clientY, 230, 0.55, 4.6);
      for (let k = 0; k < 3; k++) this.spawnPacket();
    };
    let lastY = window.scrollY;
    this._onScroll = () => {
      const y = window.scrollY;
      const d = y - lastY;
      lastY = y;
      if (this.mode !== "full" || Math.abs(d) < 2) return;
      const dir = d > 0 ? 1 : -1;
      const imp = Math.min(Math.abs(d) * 0.05, 2.2);
      for (const n of this.nodes) n.vy -= dir * imp * 0.3 * n.z;
      if (Math.random() < 0.3 && this.packets.length < 24) this.spawnPacket();
    };
    this._onVisibility = () => (document.hidden ? this.stop() : this.start());
    this._themeObserver = new MutationObserver(() => {
      this.setTheme(document.documentElement.getAttribute("data-theme") === "dark");
    });
    this._themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    this._offMotion = onMotionChange((m) => this.setMode(m));

    window.addEventListener("resize", this._onResize);
    window.addEventListener("pointermove", this._onMove, { passive: true });
    document.documentElement.addEventListener("pointerleave", this._onLeave);
    window.addEventListener("pointerdown", this._onDown, { passive: true });
    window.addEventListener("scroll", this._onScroll, { passive: true });
    document.addEventListener("visibilitychange", this._onVisibility);
  }

  destroy() {
    this.stop();
    window.removeEventListener("resize", this._onResize);
    window.removeEventListener("pointermove", this._onMove);
    document.documentElement.removeEventListener("pointerleave", this._onLeave);
    window.removeEventListener("pointerdown", this._onDown);
    window.removeEventListener("scroll", this._onScroll);
    document.removeEventListener("visibilitychange", this._onVisibility);
    this._themeObserver.disconnect();
    this._offMotion();
  }

  // ------------------------------------------------------------------ loop
  start() {
    this.stop();
    if (this.mode === "off" || document.hidden) {
      this.intensity = this.targetIntensity;
      this.draw(); // single still frame
      return;
    }
    this.lastFrame = performance.now();
    const loop = (now) => {
      this.raf = requestAnimationFrame(loop);
      const fps = this.mode === "reduced" ? 30 : this.T.fps;
      const minGap = 1000 / fps - 2;
      const gap = now - this.lastFrame;
      if (gap < minGap) return;
      this.lastFrame = now;
      const dt = Math.min(gap / 16.67, 3); // normalise to 60 fps steps, clamp after stalls
      const t0 = performance.now();
      this.update(dt);
      this.draw();
      this.adapt(performance.now() - t0, now);
    };
    this.raf = requestAnimationFrame(loop);
  }

  stop() {
    if (this.raf) cancelAnimationFrame(this.raf);
    this.raf = 0;
  }

  adapt(workMs, now) {
    this.workAvg = this.workAvg * 0.95 + workMs * 0.05;
    this._fpsFrames++;
    if (now - this._fpsT0 >= 1000) {
      this.stats.fps = this._fpsFrames;
      this._fpsFrames = 0;
      this._fpsT0 = now;
      this.checkGlassBudget();
    }
    this.stats.workMs = +this.workAvg.toFixed(2);
    this.stats.tier = this.T.name;
    if (++this.frameCount % 90 !== 0 || now - this.lastTierChange < 4000) return;
    if (this.workAvg > 9 && this.tier > 0) {
      this.tier--;
      this.lastTierChange = now;
      this.resize();
    } else if (this.workAvg < 3 && this.tier < this.maxTier) {
      this.tier++;
      this.lastTierChange = now;
      this.resize();
    }
  }

  /**
   * Glass budget. On machines without GPU compositing (e.g. remote desktop on a server),
   * re-blurring every glass panel over a moving background is what limits frame rate, not
   * this engine. If the browser stays well below the target while our own work is tiny,
   * switch to "lite glass" (<html data-glass="lite">: no backdrop blur, slightly more opaque
   * surfaces) so the motion stays smooth. Sticky for the session to avoid flip-flopping.
   */
  checkGlassBudget() {
    const root = document.documentElement;
    if (root.dataset.glass === "lite" || document.hidden) return;
    const target = this.mode === "reduced" ? 30 : this.T.fps;
    const slow = this.stats.fps < target * 0.6 && this.workAvg < 4;
    this._slowSeconds = slow ? (this._slowSeconds || 0) + 1 : 0;
    if (this._slowSeconds >= 4) {
      root.dataset.glass = "lite";
      try { sessionStorage.setItem("postroom_glass", "lite"); } catch { /* storage blocked */ }
    }
  }

  // ------------------------------------------------------------------ simulation
  addRipple(x, y, maxR, alpha, speed) {
    this.ripples.push({ x, y, r: 6, maxR, alpha, speed });
  }

  spawnPacket() {
    if (this.nodes.length < 2 || this.packets.length >= 28) return;
    const a = this.nodes[Math.floor(Math.random() * this.nodes.length)];
    const md2 = this.maxDist * this.maxDist;
    for (let tries = 0; tries < 12; tries++) {
      const b = this.nodes[Math.floor(Math.random() * this.nodes.length)];
      if (b === a) continue;
      const dx = a.x - b.x;
      const dy = a.y - b.y;
      if (dx * dx + dy * dy < md2) {
        this.packets.push({ a, b, t: 0, speed: rand(0.012, 0.03) });
        return;
      }
    }
  }

  /** Navigation pulse: shockwave + outward impulse + packet burst (never a reset). */
  pulse() {
    if (this.mode === "off") return;
    const cx = this.w * 0.55;
    const cy = this.h * 0.4;
    const big = Math.max(this.w, this.h);
    this.addRipple(cx, cy, big * 0.75, this.mode === "full" ? 0.5 : 0.28, this.mode === "full" ? 7 : 4);
    if (this.mode !== "full") return;
    setTimeout(() => this.addRipple(cx, cy, big * 0.55, 0.32, 5.5), 110);
    for (const n of this.nodes) {
      const dx = n.x - cx;
      const dy = n.y - cy;
      const d = Math.hypot(dx, dy) || 1;
      const f = Math.min(2.4, 260 / d);
      n.vx += (dx / d) * f * 0.6;
      n.vy += (dy / d) * f * 0.6;
      n.pulse += Math.PI / 2;
    }
    for (let k = 0; k < 8; k++) this.spawnPacket();
  }

  update(dt) {
    const reduced = this.mode === "reduced";
    const speed = (reduced ? 0.35 : 1) * dt;
    this.time += 0.016 * speed;
    this.intensity += (this.targetIntensity - this.intensity) * 0.03 * dt;

    // pointer smoothing + parallax (CSS layers read --px/--py)
    const p = this.pointer;
    const tx = p.active && !reduced ? p.x / this.w - 0.5 : 0;
    const ty = p.active && !reduced ? p.y / this.h - 0.5 : 0;
    this.parallax.x += (tx - this.parallax.x) * 0.05 * dt;
    this.parallax.y += (ty - this.parallax.y) * 0.05 * dt;
    if (this.parallaxEl) {
      const px = this.parallax.x.toFixed(3);
      const py = this.parallax.y.toFixed(3);
      if (px !== this._lpx || py !== this._lpy) {
        this._lpx = px;
        this._lpy = py;
        this.parallaxEl.style.setProperty("--px", px);
        this.parallaxEl.style.setProperty("--py", py);
      }
    }

    const R = 180;
    const usePointer = p.active && this.mode === "full";
    for (const n of this.nodes) {
      n.x += n.vx * speed;
      n.y += n.vy * speed;
      n.pulse += n.pulseSpeed * speed;
      n.vx *= Math.pow(0.985, dt);
      n.vy *= Math.pow(0.985, dt);
      if (Math.abs(n.vx) < 0.1) n.vx += rand(-0.05, 0.05);
      if (Math.abs(n.vy) < 0.1) n.vy += rand(-0.05, 0.05);
      if (n.x < 0) { n.x = 0; n.vx = Math.abs(n.vx); }
      else if (n.x > this.w) { n.x = this.w; n.vx = -Math.abs(n.vx); }
      if (n.y < 0) { n.y = 0; n.vy = Math.abs(n.vy); }
      else if (n.y > this.h) { n.y = this.h; n.vy = -Math.abs(n.vy); }
      if (usePointer) {
        const dx = p.x - n.x;
        const dy = p.y - n.y;
        const d = Math.hypot(dx, dy);
        if (d < R && d > 1) {
          const f = (1 - d / R) * 0.035 * dt;
          n.vx += (dx / d) * f * 2;
          n.vy += (dy / d) * f * 2;
        }
      }
      // depth parallax offset (near nodes move more)
      n.sx = n.x - this.parallax.x * 40 * n.z;
      n.sy = n.y - this.parallax.y * 30 * n.z;
    }

    for (const d of this.dust) {
      d.x += d.vx * speed;
      d.y += d.vy * speed;
      d.tw += 0.03 * speed;
      if (d.y < -4) { d.y = this.h + 4; d.x = rand(0, this.w); }
      if (d.x < -4) d.x = this.w + 4;
      else if (d.x > this.w + 4) d.x = -4;
    }

    const spawnRate = (reduced ? 0.012 : 0.05) * this.intensity * dt;
    if (Math.random() < spawnRate) this.spawnPacket();
    for (let i = this.packets.length - 1; i >= 0; i--) {
      const k = this.packets[i];
      k.t += k.speed * speed;
      if (k.t >= 1) this.packets.splice(i, 1);
    }
    for (let i = this.ripples.length - 1; i >= 0; i--) {
      const r = this.ripples[i];
      r.r += r.speed * dt;
      r.alpha *= Math.pow(0.968, dt);
      if (r.alpha < 0.015 || r.r > r.maxR) this.ripples.splice(i, 1);
    }
  }

  // ------------------------------------------------------------------ render
  draw() {
    const ctx = this.ctx;
    const P = this.P;
    const I = this.intensity;
    const w = this.w;
    const h = this.h;
    ctx.clearRect(0, 0, w, h);
    if (!this.nodes.length) return;
    if (!this.raf) {
      // still frame: compute parallax-free screen positions once
      for (const n of this.nodes) { n.sx = n.x; n.sy = n.y; }
    }

    // 1. far dust (3 alpha buckets -> 3 fills)
    const px = this.parallax.x;
    const py = this.parallax.y;
    for (let b = 0; b < 3; b++) {
      ctx.beginPath();
      for (let i = b; i < this.dust.length; i += 3) {
        const d = this.dust[i];
        const x = d.x - px * 18 * d.z;
        const y = d.y - py * 14 * d.z;
        ctx.moveTo(x + d.r, y);
        ctx.arc(x, y, d.r, 0, TAU);
      }
      const tw = 0.45 + 0.55 * Math.abs(Math.sin(this.time * 1.3 + b * 2.1));
      ctx.fillStyle = `rgba(${P.dust}, ${(P.dustAlpha * tw * (0.6 + I * 0.4)).toFixed(3)})`;
      ctx.fill();
    }

    // 2. golden energy waves (glow stroke + core stroke)
    for (let wv = 0; wv < 3; wv++) {
      const baseY = h * (0.3 + wv * 0.22) - py * 20;
      const freq = 0.0021 + wv * 0.0007;
      const sp = this.time * (0.7 + wv * 0.35) * (wv % 2 ? -1 : 1);
      const amp = 34 + wv * 10;
      ctx.beginPath();
      for (let x = -20; x <= w + 20; x += 16) {
        const y = baseY + Math.sin(x * freq + sp) * amp + Math.cos(x * 0.0013 - sp * 0.6 + wv) * 20;
        if (x === -20) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.strokeStyle = this.waveGrads[wv];
      ctx.globalAlpha = P.waveAlpha * 0.28 * I;
      ctx.lineWidth = 7;
      ctx.stroke();
      ctx.globalAlpha = P.waveAlpha * I;
      ctx.lineWidth = 1.3;
      ctx.stroke();
    }
    ctx.globalAlpha = 1;

    // 3. rotating geometric structures (nested polygons with vertex nodes)
    this.drawGeo(w * 0.84 - px * 26, h * 0.24 - py * 20, 92, 6, this.time * 0.18, I);
    this.drawGeo(w * 0.15 - px * 22, h * 0.8 - py * 16, 70, 5, -this.time * 0.14, I);

    // 4. cursor glow
    const ptr = this.pointer;
    if (ptr.active && this.mode === "full") {
      const g = ctx.createRadialGradient(ptr.x, ptr.y, 0, ptr.x, ptr.y, 170);
      g.addColorStop(0, `rgba(${P.glow}, ${P.glowAlpha})`);
      g.addColorStop(1, `rgba(${P.glow}, 0)`);
      ctx.fillStyle = g;
      ctx.fillRect(ptr.x - 170, ptr.y - 170, 340, 340);
    }

    // 5. synapses: O(n^2) distance test, strokes batched into 4 alpha buckets
    const md = this.maxDist;
    const md2 = md * md;
    const buckets = [[], [], [], []];
    const nodes = this.nodes;
    for (let i = 0; i < nodes.length; i++) {
      const a = nodes[i];
      for (let j = i + 1; j < nodes.length; j++) {
        const b = nodes[j];
        const dx = a.sx - b.sx;
        const dy = a.sy - b.sy;
        const d2 = dx * dx + dy * dy;
        if (d2 < md2) {
          const k = Math.min(3, Math.floor((Math.sqrt(d2) / md) * 4));
          buckets[k].push(a.sx, a.sy, b.sx, b.sy);
        }
      }
    }
    ctx.lineWidth = 1;
    for (let k = 0; k < 4; k++) {
      const arr = buckets[k];
      if (!arr.length) continue;
      ctx.beginPath();
      for (let i = 0; i < arr.length; i += 4) {
        ctx.moveTo(arr[i], arr[i + 1]);
        ctx.lineTo(arr[i + 2], arr[i + 3]);
      }
      ctx.strokeStyle = `rgba(${P.line}, ${(P.lineAlpha * (1 - k / 4) * (0.55 + 0.45 * I)).toFixed(3)})`;
      ctx.stroke();
    }

    // 6. pointer links (interactive web around the cursor)
    if (ptr.active && this.mode === "full") {
      ctx.beginPath();
      const R = 190;
      for (const n of nodes) {
        const dx = n.sx - ptr.x;
        const dy = n.sy - ptr.y;
        if (dx * dx + dy * dy < R * R) {
          ctx.moveTo(ptr.x, ptr.y);
          ctx.lineTo(n.sx, n.sy);
        }
      }
      ctx.strokeStyle = `rgba(${P.line}, ${(P.lineAlpha * 0.7).toFixed(3)})`;
      ctx.lineWidth = 0.8;
      ctx.stroke();
    }

    // 7. signal packets (halo + core; no shadowBlur, which is expensive)
    for (const k of this.packets) {
      const x = k.a.sx + (k.b.sx - k.a.sx) * k.t;
      const y = k.a.sy + (k.b.sy - k.a.sy) * k.t;
      ctx.beginPath();
      ctx.arc(x, y, 6, 0, TAU);
      ctx.fillStyle = `rgba(${P.packet}, 0.16)`;
      ctx.fill();
      ctx.beginPath();
      ctx.arc(x, y, 2.2, 0, TAU);
      ctx.fillStyle = `rgba(${P.packet}, 0.95)`;
      ctx.fill();
    }

    // 8. nodes (pulse + halo on accent nodes)
    for (const n of nodes) {
      const a = Math.max(0.2, Math.min(1, (P.nodeAlpha + Math.sin(n.pulse) * 0.2) * n.z * (0.6 + 0.4 * I)));
      if (n.accent) {
        ctx.globalAlpha = a * 0.22;
        ctx.beginPath();
        ctx.arc(n.sx, n.sy, n.r * 3.2, 0, TAU);
        ctx.fillStyle = n.color;
        ctx.fill();
      }
      ctx.globalAlpha = a;
      ctx.beginPath();
      ctx.arc(n.sx, n.sy, n.r, 0, TAU);
      ctx.fillStyle = n.color;
      ctx.fill();
    }
    ctx.globalAlpha = 1;

    // 9. ripples / shockwaves
    for (const r of this.ripples) {
      ctx.beginPath();
      ctx.arc(r.x, r.y, r.r, 0, TAU);
      ctx.strokeStyle = `rgba(${P.ripple}, ${r.alpha.toFixed(3)})`;
      ctx.lineWidth = 1.5;
      ctx.stroke();
    }

    if (import.meta.env?.DEV) window.__postroomMotionStats = { ...this.stats, mode: this.mode, intensity: +this.intensity.toFixed(2) };
  }

  drawGeo(cx, cy, radius, sides, rot, I) {
    const ctx = this.ctx;
    const P = this.P;
    ctx.strokeStyle = `rgba(${P.geo}, ${(P.geoAlpha * (0.6 + 0.4 * I)).toFixed(3)})`;
    ctx.lineWidth = 1;
    for (let ring = 0; ring < 2; ring++) {
      const r = radius * (ring ? 0.62 : 1);
      const rr = rot * (ring ? -1.6 : 1);
      ctx.beginPath();
      for (let i = 0; i <= sides; i++) {
        const ang = rr + (i / sides) * TAU;
        const x = cx + Math.cos(ang) * r;
        const y = cy + Math.sin(ang) * r * 0.86;
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.stroke();
    }
    // spokes between rings + vertex dots
    ctx.beginPath();
    for (let i = 0; i < sides; i++) {
      const ang = rot + (i / sides) * TAU;
      const ang2 = rot * -1.6 + (i / sides) * TAU;
      ctx.moveTo(cx + Math.cos(ang) * radius, cy + Math.sin(ang) * radius * 0.86);
      ctx.lineTo(cx + Math.cos(ang2) * radius * 0.62, cy + Math.sin(ang2) * radius * 0.62 * 0.86);
    }
    ctx.stroke();
    ctx.fillStyle = `rgba(${P.packet}, ${(0.55 * (0.6 + 0.4 * I)).toFixed(3)})`;
    ctx.beginPath();
    for (let i = 0; i < sides; i++) {
      const ang = rot + (i / sides) * TAU;
      const x = cx + Math.cos(ang) * radius;
      const y = cy + Math.sin(ang) * radius * 0.86;
      ctx.moveTo(x + 2.2, y);
      ctx.arc(x, y, 2.2, 0, TAU);
    }
    ctx.fill();
  }
}
