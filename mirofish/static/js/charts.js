// Gráficos SVG simples (sem dependências): linhas e barras empilhadas.

const W = 360;
const PAD = { l: 34, r: 8, t: 10, b: 22 };
const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

function axis(h, yMin, yMax, ticks, fmt) {
  let s = '';
  for (let i = 0; i <= ticks; i++) {
    const v = yMin + (yMax - yMin) * (i / ticks);
    const y = PAD.t + (h - PAD.t - PAD.b) * (1 - i / ticks);
    s += `<line x1="${PAD.l}" x2="${W - PAD.r}" y1="${y}" y2="${y}" stroke="#E3EBF0" stroke-width="1"/>`;
    s += `<text x="${PAD.l - 5}" y="${y + 3.5}" font-size="10" text-anchor="end" fill="#6B7C8F">${fmt(v)}</text>`;
  }
  return s;
}

function xLabels(labels, h, xAt) {
  const n = labels.length;
  const step = Math.max(1, Math.ceil(n / 8));
  let s = '';
  labels.forEach((l, i) => {
    if (i % step && i !== n - 1) return;
    s += `<text x="${xAt(i)}" y="${h - 6}" font-size="10" text-anchor="middle" fill="#6B7C8F">${esc(l)}</text>`;
  });
  return s;
}

function legend(series) {
  return '<div class="small" style="display:flex;gap:12px;flex-wrap:wrap;margin-top:6px">' +
    series.map((s) => `<span><i style="display:inline-block;width:10px;height:10px;border-radius:2px;background:${s.color};margin-right:5px;vertical-align:-1px"></i>${esc(s.name)}</span>`).join('') +
    '</div>';
}

export function lineChart({ labels, series, height = 170, yMin, yMax, fmt = (v) => v.toFixed(1), zero = false }) {
  const all = series.flatMap((s) => s.values.filter((v) => v !== null && v !== undefined));
  if (!labels.length || !all.length) return '<p class="small muted">Sem dados ainda.</p>';
  let lo = yMin ?? Math.min(...all);
  let hi = yMax ?? Math.max(...all);
  if (hi - lo < 1e-6) { hi += 1; lo -= 1; }
  const h = height;
  const xAt = (i) => PAD.l + (labels.length === 1 ? (W - PAD.l - PAD.r) / 2 : (W - PAD.l - PAD.r) * (i / (labels.length - 1)));
  const yAt = (v) => PAD.t + (h - PAD.t - PAD.b) * (1 - (v - lo) / (hi - lo));
  let svg = `<svg viewBox="0 0 ${W} ${h}" role="img">` + axis(h, lo, hi, 4, fmt);
  if (zero && lo < 0 && hi > 0) svg += `<line x1="${PAD.l}" x2="${W - PAD.r}" y1="${yAt(0)}" y2="${yAt(0)}" stroke="#9FB2C0" stroke-dasharray="3 3"/>`;
  series.forEach((s) => {
    let d = '';
    let pen = false;
    s.values.forEach((v, i) => {
      if (v === null || v === undefined) { pen = false; return; }
      d += `${pen ? 'L' : 'M'}${xAt(i).toFixed(1)},${yAt(v).toFixed(1)} `;
      pen = true;
    });
    svg += `<path d="${d}" fill="none" stroke="${s.color}" stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round"/>`;
    s.values.forEach((v, i) => {
      if (v === null || v === undefined) return;
      svg += `<circle cx="${xAt(i)}" cy="${yAt(v)}" r="2.6" fill="${s.color}"><title>${esc(s.name)} ${esc(labels[i])}: ${fmt(v)}</title></circle>`;
    });
  });
  svg += xLabels(labels, h, xAt) + '</svg>';
  return svg + legend(series);
}

export function barChart({ labels, series, height = 170, stacked = false, fmt = (v) => Math.round(v), normalise = false }) {
  if (!labels.length) return '<p class="small muted">Sem dados ainda.</p>';
  const totals = labels.map((_, i) => series.reduce((a, s) => a + (s.values[i] || 0), 0));
  const maxV = normalise ? 1 : stacked ? Math.max(1, ...totals) : Math.max(1, ...series.flatMap((s) => s.values));
  const h = height;
  const plotW = W - PAD.l - PAD.r;
  const slot = plotW / labels.length;
  const gap = Math.min(6, slot * 0.2);
  const barW = stacked ? slot - gap : (slot - gap) / series.length;
  const yAt = (v) => PAD.t + (h - PAD.t - PAD.b) * (1 - v / maxV);
  let svg = `<svg viewBox="0 0 ${W} ${h}" role="img">` + axis(h, 0, maxV, 4, normalise ? (v) => Math.round(v * 100) + '%' : fmt);
  labels.forEach((l, i) => {
    let acc = 0;
    series.forEach((s, j) => {
      let v = s.values[i] || 0;
      if (normalise) v = totals[i] ? v / totals[i] : 0;
      const x = PAD.l + slot * i + gap / 2 + (stacked ? 0 : barW * j);
      const y0 = yAt(stacked ? acc + v : v);
      const y1 = yAt(stacked ? acc : 0);
      if (v > 0) svg += `<rect x="${x.toFixed(1)}" y="${y0.toFixed(1)}" width="${Math.max(1, barW - (stacked ? 0 : 1)).toFixed(1)}" height="${Math.max(0, y1 - y0).toFixed(1)}" fill="${s.color}"><title>${esc(s.name)} ${esc(l)}: ${normalise ? Math.round(v * 100) + '%' : fmt(s.values[i] || 0)}</title></rect>`;
      acc += v;
    });
  });
  svg += xLabels(labels, h, (i) => PAD.l + slot * i + slot / 2) + '</svg>';
  return svg + legend(series);
}
