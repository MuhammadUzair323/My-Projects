// 2D canvas renderer for the HUD. DPR-aware sizing, an rAF loop, and a
// simple "activity field" visualization: a grid whose cells light up when a
// WS frame arrives plus a traveling sine trace. Purely decorative but it
// exercises the real canvas pipeline (clear, transform, rAF, deviceRatio).

import { clamp } from "../core/util.js";

const CELLS = 28;   // grid columns
const ROWS = 12;    // grid rows

export class HudCanvas {
  constructor(canvas) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.dpr = 1;
    this.running = false;
    this._raf = 0;
    this._t0 = performance.now();
    this.field = new Array(CELLS * ROWS).fill(0);
    this.energy = 0;
    this.lastLabel = "";
  }

  /** Match the backing store to the element size at the device ratio. */
  resize() {
    const rect = this.canvas.getBoundingClientRect();
    this.dpr = globalThis.devicePixelRatio || 1;
    const w = Math.max(1, Math.round(rect.width));
    const h = Math.max(1, Math.round(rect.height));
    this.canvas.width = w * this.dpr;
    this.canvas.height = h * this.dpr;
    this.ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
  }

  /** Inject activity (a WS frame or a local event). */
  pulse(label = "") {
    this.energy = 1;
    if (label) {
      this.lastLabel = label;
    }
    for (let i = 0; i < 12; i += 1) {
      const idx = Math.floor(Math.random() * this.field.length);
      this.field[idx] = 1;
    }
  }

  start() {
    if (this.running) {
      return;
    }
    this.running = true;
    const loop = () => {
      this.draw();
      if (this.running) {
        this._raf = requestAnimationFrame(loop);
      }
    };
    this._raf = requestAnimationFrame(loop);
  }

  stop() {
    this.running = false;
    cancelAnimationFrame(this._raf);
  }

  draw() {
    const ctx = this.ctx;
    const w = this.canvas.width / this.dpr;
    const h = this.canvas.height / this.dpr;
    const t = (performance.now() - this._t0) / 1000;

    ctx.clearRect(0, 0, w, h);

    // -- background activity field -------------------------------------------
    const cell = w / CELLS;
    const rowH = h / ROWS;
    for (let r = 0; r < ROWS; r += 1) {
      for (let c = 0; c < CELLS; c += 1) {
        const idx = r * CELLS + c;
        const v = this.field[idx];
        if (v < 0.02) {
          continue;
        }
        const x = c * cell;
        const y = r * rowH;
        ctx.fillStyle = `rgba(70,224,176,${(v * 0.6).toFixed(3)})`;
        ctx.fillRect(x + 1, y + 1, cell - 2, rowH - 2);
        this.field[idx] = v * 0.94; // decay
      }
    }

    // -- traveling sine trace -------------------------------------------------
    this.energy *= 0.95;
    const amp = 18 + this.energy * 40;
    ctx.beginPath();
    for (let px = 0; px <= w; px += 4) {
      const phase = (px / w) * Math.PI * 4 - t * 2;
      const y = h / 2 + Math.sin(phase) * amp * Math.sin(t * 0.5);
      if (px === 0) {
        ctx.moveTo(px, y);
      } else {
        ctx.lineTo(px, y);
      }
    }
    ctx.strokeStyle = "rgba(110,168,254,0.9)";
    ctx.lineWidth = 1.5;
    ctx.stroke();

    // -- label ----------------------------------------------------------------
    if (this.lastLabel) {
      ctx.font = "12px ui-monospace, monospace";
      ctx.fillStyle = "rgba(230,237,243,0.85)";
      ctx.fillText(this.lastLabel, 12, h - 12);
    }
    return clamp(this.energy, 0, 1);
  }
}
