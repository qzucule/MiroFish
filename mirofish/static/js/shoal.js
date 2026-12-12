// Cardume da página inicial: agentes (pontos) que se alinham, aproximam e
// ligam aos vizinhos — o enxame a formar um grafo. Respeita "reduzir movimento".

const COLORS = ['#00A9E0', '#00A9E0', '#00A9E0', '#5FC8EE', '#2E9E6B', '#D64545', '#D08C00'];

export function startShoal(canvas) {
  const ctx = canvas.getContext('2d');
  const dpr = window.devicePixelRatio || 1;
  let w = 0, h = 0, raf = null, alive = true;
  const N = 150;
  const fish = [];
  const rnd = (a, b) => a + Math.random() * (b - a);

  function resize() {
    const r = canvas.getBoundingClientRect();
    w = r.width; h = r.height;
    canvas.width = w * dpr; canvas.height = h * dpr;
  }
  resize();
  for (let i = 0; i < N; i++) {
    const a = rnd(0, Math.PI * 2);
    fish.push({ x: rnd(w * 0.35, w), y: rnd(0, h), vx: Math.cos(a), vy: Math.sin(a) * 0.4, c: COLORS[i % COLORS.length] });
  }

  function step() {
    const target = { x: w * 0.68 + Math.cos(Date.now() / 6000) * w * 0.18, y: h * 0.45 + Math.sin(Date.now() / 4000) * h * 0.2 };
    for (const f of fish) {
      let ax = 0, ay = 0, cx = 0, cy = 0, sx = 0, sy = 0, n = 0;
      for (const g of fish) {
        if (g === f) continue;
        const dx = g.x - f.x, dy = g.y - f.y;
        const d2 = dx * dx + dy * dy;
        if (d2 < 2500) {
          ax += g.vx; ay += g.vy; cx += g.x; cy += g.y; n++;
          if (d2 < 220) { sx -= dx; sy -= dy; }
        }
      }
      if (n) {
        f.vx += (ax / n - f.vx) * 0.05 + ((cx / n - f.x) * 0.0012);
        f.vy += (ay / n - f.vy) * 0.05 + ((cy / n - f.y) * 0.0012);
      }
      f.vx += sx * 0.004 + (target.x - f.x) * 0.00012;
      f.vy += sy * 0.004 + (target.y - f.y) * 0.00012;
      const sp = Math.hypot(f.vx, f.vy) || 1;
      const lim = 1.6;
      if (sp > lim) { f.vx = (f.vx / sp) * lim; f.vy = (f.vy / sp) * lim; }
      if (sp < 0.5) { f.vx *= 1.2; f.vy *= 1.2; }
      f.x += f.vx; f.y += f.vy;
      if (f.x < -20) f.x = w + 20; if (f.x > w + 20) f.x = -20;
      if (f.y < -20) f.y = h + 20; if (f.y > h + 20) f.y = -20;
    }
  }

  function draw() {
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    ctx.lineWidth = 0.6;
    for (let i = 0; i < fish.length; i++) {
      const a = fish[i];
      for (let j = i + 1; j < fish.length; j++) {
        const b = fish[j];
        const d2 = (a.x - b.x) ** 2 + (a.y - b.y) ** 2;
        if (d2 < 900) {
          ctx.strokeStyle = `rgba(160,210,235,${0.35 * (1 - d2 / 900)})`;
          ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
        }
      }
    }
    for (const f of fish) {
      const ang = Math.atan2(f.vy, f.vx);
      ctx.save();
      ctx.translate(f.x, f.y);
      ctx.rotate(ang);
      ctx.fillStyle = f.c;
      ctx.beginPath();
      ctx.moveTo(5, 0); ctx.lineTo(-4, -2.4); ctx.lineTo(-4, 2.4); ctx.closePath();
      ctx.fill();
      ctx.restore();
    }
  }

  const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (reduce) {
    for (let i = 0; i < 400; i++) step();
    draw();
  } else {
    const loop = () => {
      if (!alive) return;
      if (!document.hidden) { step(); draw(); }
      raf = requestAnimationFrame(loop);
    };
    loop();
  }
  const onResize = () => { resize(); draw(); };
  window.addEventListener('resize', onResize);
  return () => { alive = false; cancelAnimationFrame(raf); window.removeEventListener('resize', onResize); };
}
