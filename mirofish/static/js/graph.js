// Visualização do grafo de conhecimento: layout de forças em canvas, com zoom,
// arrastamento, selecção e realce de pesquisa.

export const TYPE_PALETTE = ['#1F5E9E', '#00A9E0', '#D08C00', '#2E9E6B', '#7A5BB5', '#B5651D', '#C2185B', '#0E7C86', '#5D6D7E', '#8D6E63'];

export class GraphView {
  constructor(canvas, { onSelect } = {}) {
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d');
    this.onSelect = onSelect || (() => {});
    this.nodes = [];
    this.edges = [];
    this.byId = new Map();
    this.colors = new Map();
    this.scale = 1; this.tx = 0; this.ty = 0;
    this.alpha = 0;
    this.selected = null;
    this.hover = null;
    this.matches = null;
    this.raf = null;
    this.dpr = window.devicePixelRatio || 1;
    this._bind();
    this.ro = new ResizeObserver(() => this.resize());
    this.ro.observe(canvas);
    this.resize();
  }

  colorFor(type) {
    if (!this.colors.has(type)) this.colors.set(type, TYPE_PALETTE[this.colors.size % TYPE_PALETTE.length]);
    return this.colors.get(type);
  }

  setData(nodes, edges) {
    const old = new Map(this.nodes.map((n) => [n.id, n]));
    const w = this.w || 800, h = this.h || 600;
    this.nodes = nodes.map((n, i) => {
      const prev = old.get(n.id);
      const a = (i / Math.max(1, nodes.length)) * Math.PI * 2;
      const r = 60 + Math.sqrt(i) * 22;
      return { ...n, x: prev ? prev.x : w / 2 + Math.cos(a) * r, y: prev ? prev.y : h / 2 + Math.sin(a) * r, vx: 0, vy: 0,
        rad: 5 + Math.min(14, Math.sqrt((n.degree || 0) + (n.mentions || 1)) * 2.2), color: this.colorFor(n.type) };
    });
    this.byId = new Map(this.nodes.map((n) => [n.id, n]));
    this.edges = edges.filter((e) => this.byId.has(e.source) && this.byId.has(e.target))
      .map((e) => ({ ...e, s: this.byId.get(e.source), t: this.byId.get(e.target) }));
    this.neigh = new Map();
    for (const e of this.edges) {
      (this.neigh.get(e.s.id) || this.neigh.set(e.s.id, new Set()).get(e.s.id)).add(e.t.id);
      (this.neigh.get(e.t.id) || this.neigh.set(e.t.id, new Set()).get(e.t.id)).add(e.s.id);
    }
    this.alpha = old.size ? 0.5 : 1;
    if (!old.size) { this.scale = 1; this.tx = 0; this.ty = 0; }
    this.start();
  }

  legend() {
    const seen = new Map();
    this.nodes.forEach((n) => seen.set(n.type, n.color));
    return [...seen.entries()];
  }

  highlight(query) {
    const q = (query || '').trim().toLowerCase();
    this.matches = q ? new Set(this.nodes.filter((n) => n.name.toLowerCase().includes(q)).map((n) => n.id)) : null;
    if (this.matches && this.matches.size === 1) this.focus([...this.matches][0]);
    this.draw();
  }

  select(id) {
    this.selected = id;
    this.draw();
  }

  focus(id) {
    const n = this.byId.get(id);
    if (!n) return;
    this.tx = this.w / 2 - n.x * this.scale;
    this.ty = this.h / 2 - n.y * this.scale;
    this.draw();
  }

  fit() {
    if (!this.nodes.length) return;
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (const n of this.nodes) { x0 = Math.min(x0, n.x); y0 = Math.min(y0, n.y); x1 = Math.max(x1, n.x); y1 = Math.max(y1, n.y); }
    const pad = 60;
    const s = Math.min(2, Math.max(0.15, Math.min((this.w - pad * 2) / Math.max(1, x1 - x0), (this.h - pad * 2) / Math.max(1, y1 - y0))));
    this.scale = s;
    this.tx = this.w / 2 - ((x0 + x1) / 2) * s;
    this.ty = this.h / 2 - ((y0 + y1) / 2) * s;
    this.draw();
  }

  resize() {
    const r = this.canvas.getBoundingClientRect();
    this.w = r.width; this.h = r.height;
    this.canvas.width = Math.max(1, r.width * this.dpr);
    this.canvas.height = Math.max(1, r.height * this.dpr);
    this.draw();
  }

  start() {
    const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (reduce) {
      for (let i = 0; i < 300 && this.alpha > 0.01; i++) this.tick();
      this.fit();
      return;
    }
    if (this.raf) return;
    let fitted = false;
    const loop = () => {
      for (let i = 0; i < 2; i++) this.tick();
      if (!fitted && this.alpha < 0.3) { this.fit(); fitted = true; } else this.draw();
      if (this.alpha > 0.01) this.raf = requestAnimationFrame(loop);
      else { this.raf = null; if (!fitted) this.fit(); }
    };
    this.raf = requestAnimationFrame(loop);
  }

  tick() {
    const N = this.nodes.length;
    const k = this.alpha;
    const cx = (this.w || 800) / 2, cy = (this.h || 600) / 2;
    for (let i = 0; i < N; i++) {
      const a = this.nodes[i];
      for (let j = i + 1; j < N; j++) {
        const b = this.nodes[j];
        let dx = b.x - a.x, dy = b.y - a.y;
        let d2 = dx * dx + dy * dy;
        if (d2 > 90000) continue;
        if (d2 < 1) { dx = Math.random() - 0.5; dy = Math.random() - 0.5; d2 = 1; }
        const f = (900 * k) / d2;
        const d = Math.sqrt(d2);
        const fx = (dx / d) * f, fy = (dy / d) * f;
        a.vx -= fx; a.vy -= fy; b.vx += fx; b.vy += fy;
      }
    }
    for (const e of this.edges) {
      const dx = e.t.x - e.s.x, dy = e.t.y - e.s.y;
      const d = Math.sqrt(dx * dx + dy * dy) || 1;
      const f = (d - 90) * 0.02 * k;
      const fx = (dx / d) * f, fy = (dy / d) * f;
      if (e.s !== this.drag) { e.s.vx += fx; e.s.vy += fy; }
      if (e.t !== this.drag) { e.t.vx -= fx; e.t.vy -= fy; }
    }
    for (const n of this.nodes) {
      if (n === this.drag) continue;
      n.vx += (cx - n.x) * 0.004 * k;
      n.vy += (cy - n.y) * 0.004 * k;
      n.vx *= 0.6; n.vy *= 0.6;
      n.x += Math.max(-30, Math.min(30, n.vx));
      n.y += Math.max(-30, Math.min(30, n.vy));
    }
    this.alpha *= 0.985;
  }

  draw() {
    const c = this.ctx;
    if (!c || !this.w) return;
    c.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    c.clearRect(0, 0, this.w, this.h);
    c.save();
    c.translate(this.tx, this.ty);
    c.scale(this.scale, this.scale);
    const focusId = this.hover ?? this.selected;
    const focusSet = focusId != null ? this.neigh.get(focusId) || new Set() : null;
    for (const e of this.edges) {
      const on = focusId != null && (e.s.id === focusId || e.t.id === focusId);
      c.beginPath();
      c.moveTo(e.s.x, e.s.y);
      c.lineTo(e.t.x, e.t.y);
      c.strokeStyle = on ? (e.origin === 'simulation' ? '#D08C00' : '#0D2B45') : e.origin === 'simulation' ? 'rgba(208,140,0,.28)' : 'rgba(52,81,108,.22)';
      c.lineWidth = (on ? 1.8 : 1) / Math.sqrt(this.scale);
      if (e.origin === 'simulation') c.setLineDash([4, 3]); else c.setLineDash([]);
      c.stroke();
    }
    c.setLineDash([]);
    for (const n of this.nodes) {
      const dim = (focusSet && n.id !== focusId && !focusSet.has(n.id)) || (this.matches && !this.matches.has(n.id));
      c.globalAlpha = dim ? 0.18 : 1;
      c.beginPath();
      c.arc(n.x, n.y, n.rad, 0, Math.PI * 2);
      c.fillStyle = n.color;
      c.fill();
      if (n.origin === 'simulation') { c.lineWidth = 2 / this.scale; c.strokeStyle = '#fff'; c.stroke(); }
      if (n.id === this.selected || (this.matches && this.matches.has(n.id))) {
        c.lineWidth = 3 / this.scale; c.strokeStyle = '#0D2B45'; c.stroke();
      }
    }
    c.globalAlpha = 1;
    const showAll = this.scale > 1.1;
    c.font = `${12 / Math.sqrt(this.scale)}px Atkinson, sans-serif`;
    c.textAlign = 'center';
    for (const n of this.nodes) {
      const important = n.rad > 10 || n.id === focusId || (focusSet && focusSet.has(n.id)) || (this.matches && this.matches.has(n.id));
      if (!showAll && !important) continue;
      if (focusSet && n.id !== focusId && !focusSet.has(n.id)) continue;
      const label = n.name.length > 28 ? n.name.slice(0, 27) + '…' : n.name;
      c.lineWidth = 3 / this.scale;
      c.strokeStyle = 'rgba(251,253,254,.9)';
      c.strokeText(label, n.x, n.y + n.rad + 12 / Math.sqrt(this.scale));
      c.fillStyle = '#0D2B45';
      c.fillText(label, n.x, n.y + n.rad + 12 / Math.sqrt(this.scale));
    }
    c.restore();
  }

  _toWorld(ev) {
    const r = this.canvas.getBoundingClientRect();
    return { x: (ev.clientX - r.left - this.tx) / this.scale, y: (ev.clientY - r.top - this.ty) / this.scale };
  }

  _hit(p) {
    for (let i = this.nodes.length - 1; i >= 0; i--) {
      const n = this.nodes[i];
      const dx = n.x - p.x, dy = n.y - p.y;
      if (dx * dx + dy * dy <= (n.rad + 3) ** 2) return n;
    }
    return null;
  }

  _bind() {
    const cv = this.canvas;
    let pan = null;
    let moved = false;
    this._down = (ev) => {
      const p = this._toWorld(ev);
      const n = this._hit(p);
      moved = false;
      if (n) { this.drag = n; } else { pan = { x: ev.clientX - this.tx, y: ev.clientY - this.ty }; }
      cv.classList.add('dragging');
    };
    this._move = (ev) => {
      if (this.drag) {
        const p = this._toWorld(ev);
        this.drag.x = p.x; this.drag.y = p.y; moved = true;
        if (this.alpha < 0.1) { this.alpha = 0.1; this.start(); }
        this.draw();
      } else if (pan) {
        this.tx = ev.clientX - pan.x; this.ty = ev.clientY - pan.y; moved = true; this.draw();
      } else if (ev.target === cv) {
        const n = this._hit(this._toWorld(ev));
        const id = n ? n.id : null;
        if (id !== this.hover) { this.hover = id; cv.style.cursor = n ? 'pointer' : 'grab'; this.draw(); }
      }
    };
    this._up = (ev) => {
      if (this.drag && !moved) { this.selected = this.drag.id; this.onSelect(this.drag); this.draw(); }
      else if (pan && !moved) { this.selected = null; this.onSelect(null); this.draw(); }
      this.drag = null; pan = null;
      cv.classList.remove('dragging');
    };
    this._wheel = (ev) => {
      ev.preventDefault();
      const r = cv.getBoundingClientRect();
      const mx = ev.clientX - r.left, my = ev.clientY - r.top;
      const f = Math.exp(-ev.deltaY * 0.0015);
      const ns = Math.max(0.1, Math.min(5, this.scale * f));
      this.tx = mx - ((mx - this.tx) * ns) / this.scale;
      this.ty = my - ((my - this.ty) * ns) / this.scale;
      this.scale = ns;
      this.draw();
    };
    this._leave = () => { if (this.hover !== null) { this.hover = null; this.draw(); } };
    cv.addEventListener('mousedown', this._down);
    window.addEventListener('mousemove', this._move);
    window.addEventListener('mouseup', this._up);
    cv.addEventListener('wheel', this._wheel, { passive: false });
    cv.addEventListener('mouseleave', this._leave);
  }

  destroy() {
    cancelAnimationFrame(this.raf);
    this.ro.disconnect();
    window.removeEventListener('mousemove', this._move);
    window.removeEventListener('mouseup', this._up);
  }
}
