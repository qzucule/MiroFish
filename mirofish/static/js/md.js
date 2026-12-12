// Renderizador Markdown mínimo e seguro (escapa HTML antes de formatar).

const esc = (s) => String(s ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

function inline(s) {
  s = esc(s);
  s = s.replace(/`([^`]+)`/g, '<code>$1</code>');
  s = s.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
  s = s.replace(/(^|[^*\w])\*([^*\n]+)\*(?!\*)/g, '$1<em>$2</em>');
  s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
  return s;
}

export function md(src) {
  const lines = String(src || '').split(/\r?\n/);
  const out = [];
  const stack = [];
  const closeLists = (lvl = 0) => { while (stack.length > lvl) out.push(`</${stack.pop()}>`); };
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) { closeLists(); i++; continue; }
    let m = line.match(/^(#{1,6})\s+(.*)/);
    if (m) { closeLists(); const l = m[1].length; out.push(`<h${l}>${inline(m[2])}</h${l}>`); i++; continue; }
    if (line.startsWith('>')) {
      closeLists();
      const buf = [];
      while (i < lines.length && lines[i].startsWith('>')) { buf.push(lines[i].slice(1).trim()); i++; }
      out.push(`<blockquote>${inline(buf.join(' '))}</blockquote>`);
      continue;
    }
    if (line.includes('|') && i + 1 < lines.length && /^\s*\|?\s*:?-{3,}/.test(lines[i + 1])) {
      closeLists();
      const cells = (l) => l.trim().replace(/^\||\|$/g, '').split('|').map((c) => c.trim());
      const head = cells(line);
      i += 2;
      const rows = [];
      while (i < lines.length && lines[i].includes('|')) { rows.push(cells(lines[i])); i++; }
      out.push('<table><thead><tr>' + head.map((h) => `<th>${inline(h)}</th>`).join('') + '</tr></thead><tbody>' +
        rows.map((r) => '<tr>' + r.map((c) => `<td>${inline(c)}</td>`).join('') + '</tr>').join('') + '</tbody></table>');
      continue;
    }
    m = line.match(/^(\s*)([-*•]|\d+\.)\s+(.*)/);
    if (m) {
      const lvl = Math.floor(m[1].length / 2);
      const tag = /\d/.test(m[2][0]) ? 'ol' : 'ul';
      while (stack.length < lvl + 1) { out.push(`<${tag}>`); stack.push(tag); }
      closeLists(lvl + 1);
      out.push(`<li>${inline(m[3])}</li>`);
      i++;
      continue;
    }
    if (/^-{3,}$/.test(line.trim())) { closeLists(); out.push('<hr>'); i++; continue; }
    closeLists();
    const buf = [line.trim()];
    i++;
    while (i < lines.length && lines[i].trim() && !/^(#{1,6}\s|>|\s*([-*•]|\d+\.)\s|\|)/.test(lines[i])) { buf.push(lines[i].trim()); i++; }
    out.push(`<p>${inline(buf.join(' '))}</p>`);
  }
  closeLists();
  return out.join('\n');
}

export { esc };
