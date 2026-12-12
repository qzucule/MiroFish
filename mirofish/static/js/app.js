// MiroFish Standalone — interface (SPA sem dependências).
import { t, setLang, getLang } from './i18n.js';
import { api, get, post, put, del, pollJob } from './api.js';
import { md, esc } from './md.js';
import { lineChart, barChart } from './charts.js';
import { GraphView } from './graph.js';
import { startShoal } from './shoal.js';

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const app = $('#app');
const state = { meta: null, cleanups: [] };

const STANCE_COLOR = { supportive: '#2E9E6B', opposing: '#D64545', neutral: '#6B7C8F', observer: '#7A5BB5' };
const PLATFORM_COLOR = { twitter: '#1F5E9E', reddit: '#B5651D' };
const STEPS = ['graph', 'env', 'sim', 'report', 'talk'];

// ------------------------------------------------------------------ utilitários
function onCleanup(fn) { state.cleanups.push(fn); }
function cleanup() { state.cleanups.splice(0).forEach((f) => { try { f(); } catch (e) { /* */ } }); }
function every(ms, fn) { const id = setInterval(fn, ms); onCleanup(() => clearInterval(id)); return id; }
function watch(jobId, onUpdate) { const w = pollJob(jobId, onUpdate); onCleanup(w.stop); return w.promise; }

function toast(msg, err = false) {
  const el = document.createElement('div');
  el.className = 'toast' + (err ? ' err' : '');
  el.setAttribute('role', err ? 'alert' : 'status');
  el.textContent = msg;
  document.body.appendChild(el);
  setTimeout(() => el.remove(), err ? 6000 : 3000);
}

async function guard(fn, btn) {
  if (btn) btn.disabled = true;
  try { return await fn(); } catch (e) { toast(e.message || String(e), true); } finally { if (btn) btn.disabled = false; }
}

function modal(html, onMount) {
  const back = document.createElement('div');
  back.className = 'modal-back';
  back.innerHTML = `<div class="modal" role="dialog" aria-modal="true"><button class="btn ghost small close" data-close>${t('close')}</button>${html}</div>`;
  const close = () => { back.remove(); document.removeEventListener('keydown', onKey); };
  const onKey = (e) => { if (e.key === 'Escape') close(); };
  back.addEventListener('click', (e) => { if (e.target === back || e.target.closest('[data-close]')) close(); });
  document.addEventListener('keydown', onKey);
  document.body.appendChild(back);
  $('.close', back).focus();
  onMount && onMount(back.firstElementChild, close);
  return close;
}

function initials(name) {
  return String(name || '?').split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]).join('').toUpperCase();
}
function avatar(name, stance, sm = false) {
  return `<span class="avatar${sm ? ' sm' : ''}" style="background:${STANCE_COLOR[stance] || '#1F5E9E'}" aria-hidden="true">${esc(initials(name))}</span>`;
}
const stanceBadge = (s) => `<span class="stance ${esc(s)}">${esc(t('stance.' + s))}</span>`;
const fmtDate = (ts) => new Date(ts * 1000).toLocaleString(getLang() === 'pt' ? 'pt-PT' : 'en-GB', { dateStyle: 'medium', timeStyle: 'short' });
const num = (n) => Number(n || 0).toLocaleString(getLang() === 'pt' ? 'pt-PT' : 'en-GB');
const platformName = (p) => t('platform.' + p);
function sentDot(v) {
  const c = v > 0.15 ? STANCE_COLOR.supportive : v < -0.15 ? STANCE_COLOR.opposing : STANCE_COLOR.neutral;
  return `<span class="sent" style="background:${c}" title="${t('sentiment')} ${Number(v || 0).toFixed(2)}"></span>`;
}

function jobLine(job, id = 'job') {
  if (!job) return `<div id="${id}"></div>`;
  const running = job.status === 'running';
  const err = job.status === 'error' ? `<div class="notice err">${esc(job.error || t('job.error'))}</div>` : '';
  const intr = job.status === 'interrupted' ? `<div class="notice">${t('job.interrupted')}</div>` : '';
  return `<div id="${id}">${err}${intr}${running ? `<div class="jobline"><span class="spin"></span><div class="progress"><div style="width:${job.progress}%"></div></div><span>${Math.round(job.progress)}%</span></div><div class="small muted" style="margin-top:4px">${esc(job.message || '')}</div>` : ''}</div>`;
}
function updateJobLine(job, id = 'job') {
  const el = document.getElementById(id);
  if (el) el.outerHTML = jobLine(job, id);
}

// ------------------------------------------------------------------ cabeçalho
async function loadMeta() {
  state.meta = await get('/meta');
  setLang(state.meta.settings.ui_language || 'pt');
  renderTop();
}

function renderTop() {
  const s = state.meta?.settings || {};
  const demo = s.provider === 'demo';
  const label = demo ? t('llm.demo') : `${s.model || '?'}`;
  $('#top-nav').innerHTML = `
    <a href="#/" class="${location.hash.length < 3 ? 'active' : ''}">${t('nav.projects')}</a>
    <a href="#/settings" class="${location.hash.startsWith('#/settings') ? 'active' : ''}">${t('nav.settings')}</a>
    <button class="llm-chip${demo ? ' demo' : ''}" id="llm-chip" title="${t('llm.chip_title')}">${esc(label)}</button>
    <button id="lang-toggle" aria-label="${t('nav.language')}">${getLang() === 'pt' ? 'EN' : 'PT'}</button>`;
  $('#llm-chip').onclick = () => { location.hash = '#/settings'; };
  $('#lang-toggle').onclick = async () => {
    const lang = getLang() === 'pt' ? 'en' : 'pt';
    setLang(lang);
    try { await put('/settings', { ui_language: lang }); state.meta.settings.ui_language = lang; } catch (e) { /* */ }
    route();
  };
  document.documentElement.lang = getLang() === 'pt' ? 'pt-PT' : 'en';
}

// ------------------------------------------------------------------ router
async function route() {
  cleanup();
  renderTop();
  const parts = (location.hash.replace(/^#\/?/, '') || '').split('/').filter(Boolean);
  window.scrollTo(0, 0);
  try {
    if (!parts.length) return await viewHome();
    if (parts[0] === 'settings') return await viewSettings();
    if (parts[0] === 'p' && parts[1]) return await viewProject(parts[1], parts[2] || 'graph', parts[3], parts[4]);
    location.hash = '#/';
  } catch (e) {
    app.innerHTML = `<div class="settings"><div class="notice err">${esc(e.message)}</div><a class="btn ghost" href="#/">${t('nav.projects')}</a></div>`;
  }
}
window.addEventListener('hashchange', route);

// ------------------------------------------------------------------ página inicial
async function viewHome() {
  const projects = await get('/projects');
  const langs = state.meta.content_languages;
  const defLang = state.meta.settings.content_language;
  app.innerHTML = `
  <section class="hero">
    <canvas id="shoal" aria-hidden="true"></canvas>
    <div class="hero-text">
      <h1>${t('home.title')}</h1>
      <p>${t('home.lead')}</p>
    </div>
  </section>
  <div class="home">
    <section class="panel" aria-labelledby="newp">
      <h2 id="newp">${t('home.new')}</h2>
      <ol class="steps-inline"><li>${t('step.graph')}</li><li>${t('step.env')}</li><li>${t('step.sim')}</li><li>${t('step.report')}</li><li>${t('step.talk')}</li></ol>
      <form id="newform">
        <div class="field"><label for="f-name">${t('home.name')}</label><input id="f-name" type="text" required maxlength="200" placeholder="${t('home.name_ph')}"></div>
        <div class="field"><label for="f-req">${t('home.requirement')}</label>
          <textarea id="f-req" required rows="4" placeholder="${t('home.requirement_ph')}"></textarea>
          <div class="hint">${t('home.requirement_hint')}</div></div>
        <div class="field"><label>${t('home.files')}</label>
          <div class="drop" id="drop" tabindex="0" role="button">${t('home.drop')}<br><small class="muted">${state.meta.extensions.join(' ')}</small></div>
          <input type="file" id="f-files" multiple hidden accept="${state.meta.extensions.join(',')}">
          <ul class="filelist" id="filelist"></ul></div>
        <details class="field"><summary class="small">${t('home.paste')}</summary><textarea id="f-text" rows="5" style="margin-top:6px"></textarea></details>
        <div class="field"><label for="f-lang">${t('home.language')}</label>
          <select id="f-lang">${Object.entries(langs).map(([k, v]) => `<option value="${k}" ${k === defLang ? 'selected' : ''}>${esc(v)}</option>`).join('')}</select></div>
        <div class="row"><button class="btn" type="submit" id="create">${t('home.create')}</button>
          <button class="btn ghost" type="button" id="example">${t('home.example')}</button></div>
      </form>
    </section>
    <section aria-labelledby="plist">
      <h2 id="plist">${t('home.projects')}</h2>
      ${projects.length ? `<ul class="projects">${projects.map((p) => `
        <li><a class="pname" href="#/p/${p.id}/graph">${esc(p.name)}</a>
          <button class="btn link small" data-del="${p.id}" aria-label="${t('delete')} ${esc(p.name)}">${t('delete')}</button>
          <div class="q">${esc(p.requirement)}</div>
          <div class="meta"><span>${t('status.' + p.status)}</span><span>${p.documents} ${t('home.docs')}</span><span>${p.entities} ${t('home.entities')}</span><span>${p.simulations} ${t('home.sims')}</span><span>${fmtDate(p.updated_at)}</span></div></li>`).join('')}</ul>`
        : `<div class="empty"><p>${t('home.empty')}</p></div>`}
    </section>
  </div>`;
  onCleanup(startShoal($('#shoal')));

  const files = [];
  const renderFiles = () => {
    $('#filelist').innerHTML = files.map((f, i) => `<li><span class="grow">${esc(f.name)}</span><small class="muted">${Math.ceil(f.size / 1024)} KB</small><button type="button" class="btn link small" data-rm="${i}">${t('remove')}</button></li>`).join('');
  };
  const addFiles = (list) => { for (const f of list) files.push(f); renderFiles(); };
  const drop = $('#drop');
  drop.onclick = () => $('#f-files').click();
  drop.onkeydown = (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); $('#f-files').click(); } };
  $('#f-files').onchange = (e) => addFiles(e.target.files);
  drop.ondragover = (e) => { e.preventDefault(); drop.classList.add('over'); };
  drop.ondragleave = () => drop.classList.remove('over');
  drop.ondrop = (e) => { e.preventDefault(); drop.classList.remove('over'); addFiles(e.dataTransfer.files); };
  $('#filelist').onclick = (e) => { const b = e.target.closest('[data-rm]'); if (b) { files.splice(+b.dataset.rm, 1); renderFiles(); } };

  $('#example').onclick = () => guard(async () => {
    const res = await fetch('/static/examples/cenario-exemplo.md');
    const blob = await res.blob();
    files.length = 0;
    files.push(new File([blob], 'cenario-exemplo.md', { type: 'text/markdown' }));
    renderFiles();
    $('#f-name').value = t('home.example_name');
    $('#f-req').value = t('home.example_req');
    $('#f-name').focus();
  });

  $('#newform').onsubmit = (e) => {
    e.preventDefault();
    guard(async () => {
      if (!files.length && !$('#f-text').value.trim()) throw new Error(t('home.need_files'));
      const fd = new FormData();
      fd.append('name', $('#f-name').value);
      fd.append('requirement', $('#f-req').value);
      fd.append('language', $('#f-lang').value);
      fd.append('text', $('#f-text').value);
      files.forEach((f) => fd.append('files', f, f.name));
      const p = await api('POST', '/projects', fd, true);
      const bad = (p.documents || []).length === 0;
      if (bad) throw new Error(t('home.no_text'));
      await post(`/projects/${p.id}/graph/build`, {});
      location.hash = `#/p/${p.id}/graph`;
    }, $('#create'));
  };

  $$('[data-del]').forEach((b) => b.onclick = () => {
    if (!confirm(t('home.confirm_delete'))) return;
    guard(async () => { await del('/projects/' + b.dataset.del); route(); }, b);
  });
}

// ------------------------------------------------------------------ projecto
async function viewProject(pid, step, sid, extra) {
  if (!STEPS.includes(step)) step = 'graph';
  const project = await get('/projects/' + pid);
  let sim = null;
  if (!sid && project.simulations.length && step !== 'graph') sid = project.simulations[0].id;
  if (sid) {
    try { sim = await get('/simulations/' + sid); } catch (e) { sim = null; }
  }
  let report = null;
  if (sim && sim.current_round > 0) { try { report = await get(`/simulations/${sim.id}/report`); } catch (e) { /* */ } }
  const ctx = { project, sim, report, step, pid, sid: sim?.id, extra };
  renderShell(ctx);
  const main = $('#main');
  if (step === 'graph') return viewGraph(main, ctx);
  if (step === 'env') return viewEnv(main, ctx);
  if (step === 'sim') return viewSim(main, ctx);
  if (step === 'report') return viewReport(main, ctx);
  if (step === 'talk') return viewTalk(main, ctx);
}

function stepState(ctx, s) {
  const { project, sim, report } = ctx;
  const hasGraph = project.stats.entities > 0;
  const ready = !!(sim && sim.config);
  const ran = !!(sim && sim.current_round > 0);
  const done = {
    graph: hasGraph, env: ready, sim: !!(sim && sim.status === 'finished'),
    report: !!(report && report.status === 'done'), talk: false,
  }[s];
  const locked = { graph: false, env: !hasGraph, sim: !ready, report: !ran, talk: !(sim && sim.counts.agents) }[s];
  return { done, locked };
}

function href(ctx, step, sid = ctx.sid) {
  return `#/p/${ctx.pid}/${step}${sid && step !== 'graph' ? '/' + sid : ''}`;
}

function renderShell(ctx) {
  const { project, sim } = ctx;
  const items = STEPS.map((s, i) => {
    const st = stepState(ctx, s);
    const cls = [s === ctx.step ? 'current' : '', st.done && s !== ctx.step ? 'done' : '', st.locked ? 'locked' : ''].join(' ');
    return `<li><a class="${cls}" href="${st.locked ? '#' : href(ctx, s)}" ${st.locked ? 'aria-disabled="true" tabindex="-1"' : ''} ${s === ctx.step ? 'aria-current="step"' : ''}>
      <span class="n">${i + 1}</span><span class="t">${t('step.' + s)}<small>${t('step.' + s + '_sub')}</small></span></a></li>`;
  }).join('');
  const sims = project.simulations;
  app.innerHTML = `
  <div class="shell">
    <aside class="rail">
      <a class="back" href="#/">${t('rail.back')}</a>
      <div class="pname">${esc(project.name)}</div>
      <div class="small muted">${project.documents.length} ${t('home.docs')}</div>
      <ol class="sounding">${items}</ol>
      ${sims.length ? `<div class="simpick"><label for="simsel">${t('rail.simulation')}</label>
        <select id="simsel">${sims.map((s) => `<option value="${s.id}" ${sim && s.id === sim.id ? 'selected' : ''}>${esc(s.name)} — ${t('status.' + s.status)}</option>`).join('')}
        <option value="__new">${t('rail.new_sim')}</option></select></div>` : ''}
    </aside>
    <main class="main" id="main"></main>
  </div>`;
  $$('.sounding a[aria-disabled]').forEach((a) => a.onclick = (e) => e.preventDefault());
  const sel = $('#simsel');
  if (sel) sel.onchange = () => {
    if (sel.value === '__new') location.hash = `#/p/${ctx.pid}/env/new`;
    else location.hash = href(ctx, ctx.step === 'graph' ? 'env' : ctx.step, sel.value);
  };
}

function pageTitle(ctx, title, right = '') {
  return `<div class="page-title"><div class="grow"><h2>${title}</h2><div class="req">${esc(ctx.project.requirement)}</div></div>${right}</div>`;
}

// ------------------------------------------------------------------ passo 1: grafo
async function viewGraph(main, ctx) {
  const { project } = ctx;
  const job = project.graph_job;
  const hasGraph = project.stats.entities > 0;
  const sims = project.simulations;
  main.innerHTML = pageTitle(ctx, t('graph.title')) + `
  <div class="graph-layout">
    <div>
      <section class="panel">
        <div class="panel-head"><h3>${t('graph.docs')}</h3><span class="spacer"></span>
          <button class="btn ghost small" id="addfiles">${t('graph.add')}</button><input type="file" id="morefiles" multiple hidden accept="${state.meta.extensions.join(',')}">
          <button class="btn small" id="addweb">${t('web.collect')}</button></div>
        <ul class="filelist">${project.documents.map((d) => `<li><span class="grow"><a href="#" data-doc="${d.id}">${esc(d.filename)}</a>${d.source ? ` <span class="chip" title="${esc((d.source.errors || []).join('; '))}">${esc(t('web.kind.' + d.source.kind))}</span>` : ''}</span><small class="muted">${num(d.chars)} ${t('chars')}</small><button class="btn link small" data-deldoc="${d.id}">${t('remove')}</button></li>`).join('')}</ul>
        ${jobLine(project.collect_job && project.collect_job.status === 'running' ? project.collect_job : (project.collect_job && project.collect_job.status === 'error' ? project.collect_job : null), 'cjob')}
      </section>
      <section class="panel">
        <div class="panel-head"><h3>${t('graph.build')}</h3></div>
        <p class="small ink2">${t('graph.build_help')}</p>
        ${hasGraph && project.stats.pending_documents ? `<div class="notice info">${t('graph.pending', { n: project.stats.pending_documents })}</div>` : ''}
        <div class="row">${hasGraph && project.stats.pending_documents ? `<button class="btn" id="update">${t('graph.update')}</button>` : ''}
          <button class="btn${hasGraph && project.stats.pending_documents ? ' ghost' : ''}" id="build">${hasGraph ? t('graph.rebuild') : t('graph.build_btn')}</button>
          ${hasGraph ? `<a class="btn ghost" href="${href(ctx, 'env', sims[0]?.id)}">${t('graph.next')}</a>` : ''}</div>
        ${jobLine(job)}
      </section>
      <section class="panel" id="onto"></section>
    </div>
    <div class="graph-wrap" id="gwrap">
      <canvas id="gcanvas" aria-label="${t('graph.canvas')}"></canvas>
      <div class="graph-tools">
        <input type="text" id="gsearch" placeholder="${t('graph.search')}" aria-label="${t('graph.search')}">
        ${sims.length ? `<label class="check" style="background:#fff;padding:4px 8px;border-radius:4px;border:1px solid var(--line)"><input type="checkbox" id="gsim"> ${t('graph.with_sim')}</label>` : ''}
        <span class="grow"></span><button class="btn ghost small" id="gfit" style="background:#fff">${t('graph.fit')}</button>
      </div>
      <div class="legend" id="glegend"></div>
      <div class="drawer hidden" id="drawer"></div>
    </div>
  </div>`;

  const gv = new GraphView($('#gcanvas'), { onSelect: (n) => showEntity(n) });
  onCleanup(() => gv.destroy());
  let simFilter = null;

  async function loadGraph() {
    const data = await get(`/projects/${ctx.pid}/graph${simFilter ? '?simulation_id=' + simFilter : ''}`);
    gv.setData(data.nodes, data.edges);
    $('#glegend').innerHTML = gv.legend().map(([tp, c]) => `<span><i style="background:${c}"></i>${esc(tp)}</span>`).join('') +
      (simFilter ? `<span><i style="background:#fff;border:2px dashed #D08C00"></i>${t('graph.sim_edges')}</span>` : '');
    const o = data.ontology;
    $('#onto').innerHTML = o ? `
      <div class="panel-head"><h3>${t('graph.ontology')}</h3></div>
      <div class="stat-row"><div class="stat"><b>${num(data.stats.entities)}</b><span>${t('graph.entities')}</span></div>
        <div class="stat"><b>${num(data.stats.relations)}</b><span>${t('graph.facts')}</span></div>
        <div class="stat"><b>${o.entity_types.length}</b><span>${t('graph.types')}</span></div></div>
      ${data.summary ? `<p class="small ink2" style="margin-top:8px">${esc(data.summary)}</p>` : ''}
      <h4>${t('graph.entity_types')}</h4>
      <div class="chips">${o.entity_types.map((et) => { const n = data.stats.entity_types.find((x) => x.type === et.name); return `<span class="chip" title="${esc(et.description)}"><b>${esc(et.name)}</b> ${n ? n.n : 0}</span>`; }).join('')}</div>
      <h4 style="margin-top:12px">${t('graph.edge_types')}</h4>
      <div class="chips">${o.edge_types.map((et) => { const n = data.stats.relation_types.find((x) => x.type === et.name); return `<span class="chip" title="${esc(et.description)}">${esc(et.name)} ${n ? n.n : 0}</span>`; }).join('')}</div>`
      : `<p class="small muted">${t('graph.no_ontology')}</p>`;
    if (!data.nodes.length) {
      $('#glegend').innerHTML = `<span>${hasGraph ? '' : t('graph.empty')}</span>`;
    }
  }

  async function showEntity(n) {
    const dr = $('#drawer');
    if (!n) { dr.classList.add('hidden'); return; }
    const e = await get('/entities/' + n.id);
    dr.classList.remove('hidden');
    dr.innerHTML = `<button class="btn ghost small close" id="dclose">${t('close')}</button>
      <h3 style="padding-right:70px">${esc(e.name)}</h3>
      <div class="chips" style="margin-bottom:10px"><span class="chip"><b>${esc(e.type)}</b></span><span class="chip">${e.mentions} ${t('graph.mentions')}</span>${e.origin === 'simulation' ? `<span class="chip">${t('graph.crowd')}</span>` : ''}</div>
      <p class="ink2">${esc(e.summary || '')}</p>
      <h4>${t('graph.facts')} (${e.relations.length})</h4>
      <ul class="facts">${e.relations.map((r) => `<li class="${r.origin === 'simulation' ? 'sim' : ''}"><div class="rt">${esc(r.source)} · ${esc(r.type)} · ${esc(r.target)}</div>${esc(r.fact)}</li>`).join('')}</ul>`;
    $('#dclose').onclick = () => { dr.classList.add('hidden'); gv.select(null); };
  }

  $('#gsearch').oninput = (e) => gv.highlight(e.target.value);
  $('#gfit').onclick = () => gv.fit();
  if ($('#gsim')) $('#gsim').onchange = (e) => { simFilter = e.target.checked ? sims[0].id : null; loadGraph(); };
  $('#addfiles').onclick = () => $('#morefiles').click();
  $('#morefiles').onchange = (e) => guard(async () => {
    const fd = new FormData();
    [...e.target.files].forEach((f) => fd.append('files', f, f.name));
    const res = await api('POST', `/projects/${ctx.pid}/files`, fd, true);
    const errs = res.filter((r) => r.error);
    if (errs.length) toast(errs.map((r) => r.error).join('; '), true);
    toast(t('graph.added'));
    route();
  });
  $$('[data-deldoc]').forEach((b) => b.onclick = () => {
    if (!confirm(t('graph.confirm_deldoc'))) return;
    guard(async () => { await del(`/projects/${ctx.pid}/documents/${b.dataset.deldoc}`); route(); }, b);
  });
  $$('[data-doc]').forEach((a) => a.onclick = (e) => {
    e.preventDefault();
    guard(async () => {
      const d = await get(`/projects/${ctx.pid}/documents/${a.dataset.doc}`);
      modal(`<h3>${esc(d.filename)}</h3><pre style="white-space:pre-wrap;font-family:var(--sans);font-size:14px">${esc(d.text.slice(0, 60000))}</pre>`);
    });
  });

  const follow = (jobId) => watch(jobId, (j) => updateJobLine(j)).then((j) => {
    if (j.status === 'done') { toast(t('graph.done')); route(); } else updateJobLine(j);
  });
  $('#build').onclick = () => {
    if (hasGraph && !confirm(t('graph.confirm_rebuild'))) return;
    guard(async () => {
      const r = await post(`/projects/${ctx.pid}/graph/build`, { rebuild: hasGraph });
      $('#build').disabled = true;
      follow(r.job_id);
    }, $('#build'));
  };
  if ($('#update')) $('#update').onclick = () => guard(async () => {
    const r = await post(`/projects/${ctx.pid}/graph/build`, { rebuild: false });
    $('#update').disabled = true;
    $('#build').disabled = true;
    follow(r.job_id);
  }, $('#update'));
  $('#addweb').onclick = () => sourcesModal(ctx, (jobId) => followCollect(jobId));
  const followCollect = (jobId) => {
    updateJobLine({ status: 'running', progress: 0, message: t('web.started') }, 'cjob');
    watch(jobId, (j) => updateJobLine(j, 'cjob')).then((j) => {
      if (j.status === 'done') {
        const r = j.result || {};
        toast(t('web.done', { n: r.count || 0, title: r.title || '' }) + ((r.errors || []).length ? ' ' + t('web.with_errors', { n: r.errors.length }) : ''));
        route();
      } else updateJobLine(j, 'cjob');
    });
  };
  const cj = project.collect_job;
  if (cj && cj.status === 'running') followCollect(cj.id);
  if (job && job.status === 'running') {
    $('#build').disabled = true;
    follow(job.id);
    every(4000, () => loadGraph().catch(() => {}));
  }
  await loadGraph();
}

// ------------------------------------------------------------------ fontes web
const SOURCE_FORMS = {
  rss: [['presets'], ['feeds', 'textarea'], ['keyword', 'text'], ['days', 'number', 7], ['max_items', 'number', 15], ['full_text', 'check', true]],
  urls: [['urls', 'textarea'], ['follow_feeds', 'check', true]],
  google_news: [['query', 'text'], ['edition', 'edition'], ['days', 'number', 7], ['max_items', 'number', 40]],
  youtube: [['query', 'text'], ['videos', 'textarea'], ['days', 'number', 30], ['region', 'text', 'MZ'], ['language', 'text', 'pt'], ['max_videos', 'number', 5], ['max_comments', 'number', 100]],
  facebook: [['page', 'text'], ['days', 'number', 30], ['max_posts', 'number', 20], ['max_comments', 'number', 50]],
  instagram: [['account', 'text'], ['days', 'number', 30], ['max_posts', 'number', 20], ['max_comments', 'number', 50]],
  x: [['query', 'text'], ['max_posts', 'number', 100]],
  reddit: [['query', 'text'], ['subreddit', 'text'], ['days', 'number', 30], ['max_posts', 'number', 15], ['max_comments', 'number', 20]],
  telegram: [['channels', 'textarea'], ['days', 'number', 7]],
};
const SOURCE_KEY = { youtube: 'youtube', facebook: 'facebook', instagram: 'facebook', x: 'x' };

async function sourcesModal(ctx, onStarted) {
  const meta = await get('/sources/meta');
  let kind = 'rss';
  const tabs = Object.keys(SOURCE_FORMS);
  const field = (k, [name, type, def]) => {
    const id = `sf-${k}-${name}`;
    const label = `<label for="${id}">${t('web.f.' + name)}</label>`;
    const hint = t('web.h.' + k + '.' + name) !== 'web.h.' + k + '.' + name ? `<div class="hint">${t('web.h.' + k + '.' + name)}</div>` : '';
    if (type === 'textarea') return `<div class="field">${label}<textarea id="${id}" rows="3" placeholder="${esc(t('web.ph.' + name))}"></textarea>${hint}</div>`;
    if (type === 'check') return `<div class="field"><label class="check"><input type="checkbox" id="${id}" ${def ? 'checked' : ''}> ${t('web.f.' + name)}</label>${hint}</div>`;
    if (type === 'number') return `<div class="field">${label}<input type="number" id="${id}" min="0" value="${def}">${hint}</div>`;
    if (type === 'edition') return `<div class="field">${label}<select id="${id}">${Object.entries(meta.editions).map(([v, l]) => `<option value="${v}">${esc(l)}</option>`).join('')}</select></div>`;
    if (name === 'presets') {
      const groups = {};
      meta.presets.forEach((p) => (groups[p.region] = groups[p.region] || []).push(p));
      return `<div class="field"><label>${t('web.f.presets')}</label>${Object.entries(groups).map(([g, ps]) => `<div class="small muted" style="margin-top:6px">${esc(g)}</div><div>${ps.map((p) => `<label class="check"><input type="checkbox" class="sf-preset" value="${p.id}"> ${esc(p.name)}</label>`).join('')}</div>`).join('')}</div>`;
    }
    return `<div class="field">${label}<input type="text" id="${id}" value="${esc(def || '')}" placeholder="${esc(t('web.ph.' + name) !== 'web.ph.' + name ? t('web.ph.' + name) : '')}">${hint}</div>`;
  };
  const render = (el) => {
    const keyName = SOURCE_KEY[kind];
    const missing = keyName && !meta.keys[keyName];
    el.innerHTML = `
      <h3 style="padding-right:80px">${t('web.title')}</h3>
      <p class="small ink2">${t('web.lead')}</p>
      <div class="tabs" role="tablist" style="flex-wrap:wrap">${tabs.map((k) => `<button role="tab" data-kind="${k}" class="${k === kind ? 'active' : ''}">${t('web.kind.' + k)}</button>`).join('')}</div>
      <p class="small ink2">${t('web.about.' + kind)}</p>
      ${missing ? `<div class="notice">${t('web.missing_key')} <a href="#/settings" data-close>${t('nav.settings')}</a></div>` : ''}
      <div id="sform">${SOURCE_FORMS[kind].map((f) => field(kind, f)).join('')}</div>
      <div class="row"><button class="btn" id="sgo" ${missing ? 'disabled' : ''}>${t('web.collect_btn')}</button>
        <button class="btn ghost" id="stest" ${missing ? 'disabled' : ''}>${t('web.test')}</button><span id="sstat" class="small"></span></div>
      <pre id="sprev" class="hidden" style="white-space:pre-wrap;font-family:var(--sans);font-size:13px;background:var(--chart);padding:10px;border-radius:4px;max-height:280px;overflow:auto;margin-top:12px"></pre>
      <p class="small muted" style="margin-top:12px">${t('web.legal')}</p>`;
    $$('[data-kind]', el).forEach((b) => b.onclick = () => { kind = b.dataset.kind; render(el); });
    const read = () => {
      const spec = { kind };
      SOURCE_FORMS[kind].forEach(([name, type]) => {
        if (name === 'presets') { spec.presets = $$('.sf-preset:checked', el).map((c) => c.value); return; }
        const inp = $(`#sf-${kind}-${name}`, el);
        if (!inp) return;
        spec[name] = type === 'check' ? inp.checked : type === 'number' ? Number(inp.value) : inp.value;
      });
      return spec;
    };
    $('#stest', el).onclick = () => guard(async () => {
      $('#sstat', el).innerHTML = '<span class="spin"></span>';
      try {
        const r = await post('/sources/preview', read());
        $('#sstat', el).innerHTML = `<span style="color:var(--support)">${t('web.test_ok', { n: r.count })}</span>` + ((r.errors || []).length ? ` <span style="color:var(--alert)">${esc(r.errors.join('; '))}</span>` : '');
        const pre = $('#sprev', el);
        pre.textContent = r.sample || '';
        pre.classList.toggle('hidden', !r.sample);
      } catch (e) {
        $('#sstat', el).innerHTML = `<span style="color:var(--alert)">${esc(e.message)}</span>`;
      }
    }, $('#stest', el));
    $('#sgo', el).onclick = () => guard(async () => {
      const r = await post(`/projects/${ctx.pid}/sources/collect`, read());
      closeIt();
      onStarted(r.job_id);
    }, $('#sgo', el));
  };
  let closeIt = () => {};
  modal('<div id="srcbox"></div>', (el, close) => { closeIt = close; render($('#srcbox', el)); });
}

// ------------------------------------------------------------------ passo 2: ambiente
async function viewEnv(main, ctx) {
  const { sim } = ctx;
  const s = state.meta.settings;
  if (!sim || ctx.extra === 'new' || location.hash.endsWith('/new')) {
    main.innerHTML = pageTitle(ctx, t('env.title')) + `
    <section class="panel" style="max-width:760px">
      <h3>${t('env.new')}</h3>
      <p class="ink2">${t('env.new_help')}</p>
      ${paramsForm(s)}
      <button class="btn" id="prep">${t('env.generate')}</button>
    </section>`;
    $('#prep').onclick = () => guard(async () => {
      const r = await post(`/projects/${ctx.pid}/simulations`, readParams());
      location.hash = `#/p/${ctx.pid}/env/${r.simulation_id}`;
    }, $('#prep'));
    return;
  }
  const job = sim.prepare_job;
  if (job && job.status === 'running') {
    main.innerHTML = pageTitle(ctx, t('env.title')) + `<section class="panel" style="max-width:760px"><h3>${t('env.preparing')}</h3><p class="ink2">${t('env.preparing_help')}</p>${jobLine(job)}</section>`;
    watch(job.id, (j) => updateJobLine(j)).then((j) => { if (j.status === 'done') toast(t('env.ready')); route(); });
    return;
  }
  if (!sim.config) {
    main.innerHTML = pageTitle(ctx, t('env.title')) + `<section class="panel" style="max-width:760px">
      ${jobLine(job)}${sim.error ? `<div class="notice err">${esc(sim.error)}</div>` : ''}
      <h3>${t('env.retry')}</h3>${paramsForm({ ...s, ...sim.params })}<button class="btn" id="prep">${t('env.generate')}</button></section>`;
    $('#prep').onclick = () => guard(async () => {
      const r = await post(`/simulations/${sim.id}/prepare`, readParams());
      watch(r.job_id, (j) => updateJobLine(j)).then(() => route());
      route();
    }, $('#prep'));
    return;
  }
  const agents = await get(`/simulations/${sim.id}/agents`);
  const c = sim.config;
  const running = sim.status === 'running' || sim.status === 'paused';
  main.innerHTML = pageTitle(ctx, t('env.title'), `<a class="btn" href="${href(ctx, 'sim')}">${t('env.next')}</a>`) + `
  <div class="grid2" style="align-items:start">
    <section class="panel">
      <div class="panel-head"><h3>${t('env.config')}</h3></div>
      <div class="stat-row">
        <div class="stat"><b>${agents.length}</b><span>${t('env.agents')}</span></div>
        <div class="stat"><b>${c.total_rounds}</b><span>${t('env.rounds')}</span></div>
        <div class="stat"><b>${c.minutes_per_round} min</b><span>${t('env.per_round')}</span></div>
        <div class="stat"><b>${Math.round(c.total_rounds * c.minutes_per_round / 60)} h</b><span>${t('env.sim_time')}</span></div>
      </div>
      ${c.narrative_direction ? `<p class="ink2" style="margin-top:10px">${esc(c.narrative_direction)}</p>` : ''}
      <h4>${t('env.hot_topics')}</h4><div class="chips">${(c.hot_topics || []).map((h) => `<span class="chip">${esc(h)}</span>`).join('')}</div>
      <details style="margin-top:14px" ${running ? '' : ''}><summary><b>${t('env.edit')}</b></summary>
        <div class="grid2" style="margin-top:10px">
          <div class="field"><label for="c-rounds">${t('env.rounds')}</label><input type="number" id="c-rounds" min="1" max="200" value="${c.total_rounds}"></div>
          <div class="field"><label for="c-mpr">${t('env.per_round')} (min)</label><input type="number" id="c-mpr" min="10" max="1440" value="${c.minutes_per_round}"></div>
          <div class="field"><label for="c-amin">${t('env.amin')}</label><input type="number" id="c-amin" min="1" value="${c.agents_per_round_min}"></div>
          <div class="field"><label for="c-amax">${t('env.amax')}</label><input type="number" id="c-amax" min="1" value="${c.agents_per_round_max}"></div>
        </div>
        <div class="field"><label for="c-topics">${t('env.hot_topics')}</label><input type="text" id="c-topics" value="${esc((c.hot_topics || []).join(', '))}"></div>
        <div class="field">${['twitter', 'reddit'].map((p) => `<label class="check"><input type="checkbox" class="c-pf" value="${p}" ${(c.enabled_platforms || []).includes(p) ? 'checked' : ''}> ${platformName(p)}</label>`).join('')}</div>
        <div class="row"><button class="btn small" id="savecfg" ${running ? 'disabled' : ''}>${t('save')}</button>
          <button class="btn danger small" id="reprep" ${running ? 'disabled' : ''}>${t('env.reprepare')}</button></div>
      </details>
    </section>
    <section class="panel">
      <div class="panel-head"><h3>${t('env.initial_posts')}</h3></div>
      <ul class="facts">${(c.initial_posts || []).map((p) => `<li><div class="rt">${esc(p.author)} — ${p.platform === 'both' ? t('env.both') : platformName(p.platform)}</div>${esc(p.content)}</li>`).join('') || `<li class="muted">—</li>`}</ul>
      <h4 style="margin-top:14px">${t('env.scheduled')}</h4>
      <ul class="facts">${(c.scheduled_events || []).map((e) => `<li><div class="rt">${t('round')} ${e.round + 1}</div>${esc(e.content)}</li>`).join('') || `<li class="muted">—</li>`}</ul>
      ${c.reasoning ? `<p class="small muted" style="margin-top:10px">${esc(c.reasoning)}</p>` : ''}
    </section>
  </div>
  <section class="panel">
    <div class="panel-head"><h3>${t('env.agents')}</h3><span class="small muted">${t('env.agents_help')}</span><span class="spacer"></span>
      <div class="chips">${['supportive', 'opposing', 'neutral', 'observer'].map((st) => `<span class="chip">${stanceBadge(st)} ${agents.filter((a) => a.stance === st).length}</span>`).join('')}</div></div>
    <div class="agents">${agents.map((a) => `
      <button class="agent" data-agent="${a.id}">${avatar(a.name, a.stance)}
        <span><span class="nm">${esc(a.name)}</span> ${stanceBadge(a.stance)}<br><span class="un">@${esc(a.username)} — ${esc(a.entity_type)}${a.kind === 'crowd' ? ' (' + t('env.crowd') + ')' : ''}</span>
        <span class="bio">${esc(a.bio)}</span></span></button>`).join('')}</div>
  </section>`;
  $$('[data-agent]').forEach((b) => b.onclick = () => agentModal(ctx, +b.dataset.agent));
  $('#savecfg').onclick = () => guard(async () => {
    await put(`/simulations/${sim.id}/config`, {
      total_rounds: +$('#c-rounds').value, minutes_per_round: +$('#c-mpr').value,
      agents_per_round_min: +$('#c-amin').value, agents_per_round_max: +$('#c-amax').value,
      hot_topics: $('#c-topics').value, enabled_platforms: $$('.c-pf:checked').map((x) => x.value),
    });
    toast(t('saved'));
    route();
  }, $('#savecfg'));
  $('#reprep').onclick = () => {
    if (!confirm(t('env.confirm_reprepare'))) return;
    guard(async () => { await post(`/simulations/${sim.id}/prepare`, {}); route(); }, $('#reprep'));
  };
}

function paramsForm(s) {
  const pfs = s.platforms || ['twitter', 'reddit'];
  return `<div class="grid3">
    <div class="field"><label for="p-agents">${t('env.max_agents')}</label><input type="number" id="p-agents" min="2" max="200" value="${s.max_agents}"><div class="hint">${t('env.max_agents_hint')}</div></div>
    <div class="field"><label for="p-crowd">${t('env.crowd_agents')}</label><input type="number" id="p-crowd" min="0" max="200" value="${s.crowd_agents}"><div class="hint">${t('env.crowd_hint')}</div></div>
    <div class="field"><label for="p-rounds">${t('env.max_rounds')}</label><input type="number" id="p-rounds" min="1" max="200" value="${s.max_rounds}"><div class="hint">${t('env.rounds_hint')}</div></div>
  </div>
  <div class="field"><label>${t('env.platforms')}</label>${['twitter', 'reddit'].map((p) => `<label class="check"><input type="checkbox" class="p-pf" value="${p}" ${pfs.includes(p) ? 'checked' : ''}> ${platformName(p)}</label>`).join('')}</div>`;
}
function readParams() {
  return { max_agents: +$('#p-agents').value, crowd_agents: +$('#p-crowd').value, max_rounds: +$('#p-rounds').value,
    platforms: $$('.p-pf:checked').map((x) => x.value) };
}

async function agentModal(ctx, aid) {
  const a = await get('/agents/' + aid);
  const p = a.profile || {}, ac = a.activity || {};
  modal(`
    <div class="row" style="margin-bottom:12px;padding-right:70px">${avatar(a.name, a.stance)}<div><h3 style="margin:0">${esc(a.name)}</h3>
      <span class="muted">@${esc(a.username)} — ${esc(a.entity_type)}</span> ${stanceBadge(a.stance)}</div></div>
    <p class="ink2">${esc(a.bio)}</p>
    <h4>${t('agent.persona')}</h4><p>${esc(a.persona)}</p>
    <div class="grid2"><div><h4>${t('agent.profile')}</h4><dl class="kv">
      <dt>${t('agent.age')}</dt><dd>${esc(p.age ?? '—')}</dd><dt>${t('agent.gender')}</dt><dd>${esc(p.gender || '—')}</dd>
      <dt>MBTI</dt><dd>${esc(p.mbti || '—')}</dd><dt>${t('agent.profession')}</dt><dd>${esc(p.profession || '—')}</dd>
      <dt>${t('agent.country')}</dt><dd>${esc(p.country || '—')}</dd><dt>${t('agent.topics')}</dt><dd>${esc((p.interested_topics || []).join(', ') || '—')}</dd></dl></div>
    <div><h4>${t('agent.behaviour')}</h4><dl class="kv">
      <dt>${t('agent.activity')}</dt><dd>${Math.round((ac.activity_level || 0) * 100)}%</dd>
      <dt>${t('agent.posts_h')}</dt><dd>${ac.posts_per_hour}</dd><dt>${t('agent.comments_h')}</dt><dd>${ac.comments_per_hour}</dd>
      <dt>${t('agent.influence')}</dt><dd>${ac.influence_weight}</dd><dt>${t('agent.bias')}</dt><dd>${Number(ac.sentiment_bias || 0).toFixed(2)}</dd>
      <dt>${t('agent.initial')}</dt><dd>${ac.initial_stance ? stanceBadge(ac.initial_stance) : '—'}</dd>
      <dt>${t('agent.hours')}</dt><dd>${esc((ac.active_hours || []).join(', '))}</dd><dt>${t('agent.followers')}</dt><dd>${num(a.followers)}</dd></dl></div></div>
    ${a.memory.length ? `<h4 style="margin-top:14px">${t('agent.memory')}</h4><ul class="facts">${a.memory.map((m) => `<li>${esc(m)}</li>`).join('')}</ul>` : ''}
    ${ctx.sim && ctx.sim.current_round > 0 ? `<div class="row" style="margin-top:14px"><a class="btn" href="#/p/${ctx.pid}/talk/${ctx.sid}/${a.id}">${t('agent.talk')}</a></div>` : ''}`,
  (el, close) => { $$('a', el).forEach((x) => x.addEventListener('click', close)); });
}

// ------------------------------------------------------------------ passo 3: simulação
async function viewSim(main, ctx) {
  const sid = ctx.sid;
  let sim = ctx.sim;
  const pfs = sim.config.enabled_platforms || ['twitter', 'reddit'];
  const sort = { twitter: 'new', reddit: 'new' };
  main.innerHTML = pageTitle(ctx, t('sim.title')) + `
  <div class="sim-top">
    <section class="panel" id="simstat"></section>
    <section class="inject">
      <h4>${t('sim.inject')}</h4>
      <p class="small ink2" style="margin-bottom:8px">${t('sim.inject_help')}</p>
      <textarea id="inj" rows="3" placeholder="${t('sim.inject_ph')}"></textarea>
      <div class="row" style="margin-top:8px"><button class="btn signal small" id="injbtn">${t('sim.inject_btn')}</button></div>
      <h4 style="margin-top:14px">${t('sim.events')}</h4>
      <ul class="events-list" id="evlist"></ul>
    </section>
  </div>
  <div class="charts">
    <div class="chart-box"><h4>${t('sim.chart_activity')}</h4><div id="ch-act"></div></div>
    <div class="chart-box"><h4>${t('sim.chart_sentiment')}</h4><div id="ch-sent"></div></div>
    <div class="chart-box"><h4>${t('sim.chart_stance')}</h4><div id="ch-stance"></div></div>
  </div>
  <div class="feeds" style="${pfs.length === 1 ? 'grid-template-columns:1fr' : ''}">
    ${pfs.map((p) => `<section class="feed ${p === 'reddit' ? 'forum' : ''}" aria-label="${platformName(p)}">
      <div class="feed-head"><h4>${platformName(p)}</h4><span class="small muted" id="cnt-${p}"></span><span class="grow"></span>
        <button class="btn ghost small" data-sort="${p}">${t('sim.sort_new')}</button></div>
      <div id="feed-${p}"><p class="empty small">${t('sim.feed_empty')}</p></div></section>`).join('')}
  </div>
  <section class="panel" style="margin-top:16px"><div class="panel-head"><h3>${t('sim.leaders')}</h3></div><ul class="leader" id="leaders"></ul></section>`;

  function renderStatus() {
    const pct = sim.total_rounds ? (100 * sim.current_round) / sim.total_rounds : 0;
    const c = sim.config;
    const start = c.start_iso ? new Date(c.start_iso) : null;
    const now = start ? new Date(start.getTime() + Math.min(sim.current_round, sim.total_rounds) * c.minutes_per_round * 60000) : null;
    const running = sim.status === 'running';
    const paused = sim.status === 'paused';
    const finished = sim.status === 'finished';
    const canStart = !running && !paused && sim.current_round < sim.total_rounds;
    $('#simstat').innerHTML = `
      <div class="row" style="justify-content:space-between">
        <div><div class="clock">${now ? now.toLocaleString(getLang() === 'pt' ? 'pt-PT' : 'en-GB', { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }) : t('sim.not_started')}<small>${t('sim.simulated_time')}</small></div>
          <div class="ink2">${t('round')} ${sim.current_round} / ${sim.total_rounds} — ${t('status.' + sim.status)}</div></div>
        <div class="controls">
          ${canStart ? `<button class="btn" id="b-start">${sim.current_round > 0 ? t('sim.resume') : t('sim.start')}</button>` : ''}
          ${running ? `<button class="btn ghost" id="b-pause">${t('sim.pause')}</button>` : ''}
          ${paused ? `<button class="btn" id="b-start">${t('sim.resume')}</button>` : ''}
          ${running || paused ? `<button class="btn danger" id="b-stop">${t('sim.stop')}</button>` : ''}
          ${finished ? `<a class="btn" href="${href(ctx, 'report')}">${t('sim.to_report')}</a><button class="btn ghost" id="b-extend">${t('sim.extend')}</button>` : ''}
          ${!running && !paused && sim.current_round > 0 ? `<button class="btn link" id="b-reset">${t('sim.reset')}</button>` : ''}
        </div></div>
      <div class="progress" style="margin-top:12px"><div style="width:${pct}%"></div></div>
      ${sim.error ? `<div class="notice err" style="margin-top:10px">${esc(sim.error)}</div>` : ''}
      ${sim.status === 'interrupted' ? `<div class="notice" style="margin-top:10px">${t('sim.interrupted')}</div>` : ''}
      <div class="stat-row" style="margin-top:14px">
        <div class="stat"><b>${num(sim.counts.agents)}</b><span>${t('env.agents')}</span></div>
        <div class="stat"><b>${num(sim.counts.posts)}</b><span>${t('sim.posts')}</span></div>
        <div class="stat"><b>${num(sim.counts.comments)}</b><span>${t('sim.comments')}</span></div>
        <div class="stat"><b>${num(sim.counts.actions)}</b><span>${t('sim.actions')}</span></div>
      </div>
      ${state.meta.settings.provider === 'demo' ? `<p class="small muted" style="margin-top:8px">${t('sim.demo_note')}</p>` : ''}`;
    const act = (fn) => () => guard(async () => { await fn(); await refresh(true); });
    if ($('#b-start')) $('#b-start').onclick = act(() => post(`/simulations/${sid}/start`));
    if ($('#b-pause')) $('#b-pause').onclick = act(() => post(`/simulations/${sid}/pause`));
    if ($('#b-stop')) $('#b-stop').onclick = act(() => post(`/simulations/${sid}/stop`));
    if ($('#b-extend')) $('#b-extend').onclick = act(async () => {
      await put(`/simulations/${sid}/config`, { total_rounds: sim.total_rounds + 4 });
      await post(`/simulations/${sid}/start`);
    });
    if ($('#b-reset')) $('#b-reset').onclick = () => { if (confirm(t('sim.confirm_reset'))) act(() => post(`/simulations/${sid}/reset`))(); };
  }

  function renderCharts(tl) {
    const rounds = [...new Set(tl.rounds.map((r) => r.round))].sort((a, b) => a - b);
    const labels = rounds.map((r) => 'R' + (r + 1));
    const series = (key) => pfs.map((p) => ({ name: platformName(p), color: PLATFORM_COLOR[p],
      values: rounds.map((r) => { const x = tl.rounds.find((y) => y.round === r && y.platform === p); return x ? x[key] : null; }) }));
    $('#ch-act').innerHTML = barChart({ labels, series: series('actions') });
    $('#ch-sent').innerHTML = lineChart({ labels, series: series('avg_sentiment'), yMin: -1, yMax: 1, fmt: (v) => v.toFixed(1), zero: true });
    const sr = [...new Set(tl.stance.map((r) => r.round))].sort((a, b) => a - b);
    $('#ch-stance').innerHTML = barChart({ labels: sr.map((r) => 'R' + (r + 1)), stacked: true, normalise: true,
      series: ['supportive', 'neutral', 'observer', 'opposing'].map((s) => ({ name: t('stance.' + s), color: STANCE_COLOR[s],
        values: sr.map((r) => (tl.stance.find((x) => x.round === r && x.stance === s) || {}).n || 0) })) });
    $('#evlist').innerHTML = tl.events.map((e) => `<li><b>${t('round')} ${e.round + 1}</b> — ${e.kind === 'injected' ? t('sim.ev_injected') : t('sim.ev_scheduled')}${e.applied ? '' : ` (${t('sim.pending')})`}<br>${esc(e.content)}</li>`).join('') || `<li class="muted">—</li>`;
    $('#leaders').innerHTML = tl.top_agents.map((a) => `<li>${avatar(a.name, a.stance, true)}<span><b>${esc(a.name)}</b> <span class="muted small">@${esc(a.username)}</span><br><span class="small ink2">${a.posts} ${t('sim.posts').toLowerCase()}, ${a.comments} ${t('sim.comments').toLowerCase()}</span></span><span class="small">${t('sim.engagement')} <b>${num(a.engagement)}</b></span></li>`).join('') || `<li class="muted">—</li>`;
  }

  function postHtml(p, platform) {
    const isEvent = p.kind === 'event';
    const name = isEvent ? t('sim.event') : p.author_name;
    let txt = esc(p.content);
    if (platform === 'reddit' && p.content.includes('\n')) {
      const [title, ...rest] = p.content.split('\n');
      txt = `<span class="title">${esc(title)}</span>${esc(rest.join('\n'))}`;
    }
    const ref = p.ref ? `<div class="quote"><b>@${esc(p.ref.username || t('sim.event'))}</b> ${esc(p.ref.content)}</div>` : '';
    const label = p.kind === 'repost' ? `<div class="small muted">${t('sim.reposted')}</div>` : '';
    const eng = isEvent ? '' : platform === 'reddit'
      ? `<div class="eng"><span>▲ ${p.likes - p.dislikes}</span><span>${p.comments} ${t('sim.comments').toLowerCase()}</span><span>${sentDot(p.sentiment)}</span></div>`
      : `<div class="eng"><span>${p.likes} ${t('sim.likes')}</span><span>${p.reposts} ${t('sim.shares')}</span><span>${p.comments} ${t('sim.replies')}</span><span>${sentDot(p.sentiment)}</span></div>`;
    const replies = (p.replies || []).length ? `<ul class="replies">${p.replies.map((c) => `<li><b>@${esc(c.username)}</b> ${esc(c.content)}</li>`).join('')}</ul>` : '';
    return `<article class="post${isEvent ? ' event' : ''}">${isEvent ? '<span class="avatar sm" aria-hidden="true">!</span>' : avatar(p.author_name, p.author_stance, true)}
      <div><div class="who"><b>${esc(name || '')}</b>${p.username ? `<span class="muted">@${esc(p.username)}</span> ` : ''}<span class="t">${t('round')} ${p.round + 1} — ${esc(p.sim_time.slice(11))}</span></div>
      ${label}<div class="txt">${p.kind === 'repost' ? '' : txt}</div>${ref}${eng}${replies}</div></article>`;
  }

  async function loadFeeds() {
    for (const p of pfs) {
      const posts = await get(`/simulations/${sid}/feed?platform=${p}&limit=50&sort=${sort[p]}`);
      $('#feed-' + p).innerHTML = posts.length ? posts.map((x) => postHtml(x, p)).join('') : `<p class="empty small">${t('sim.feed_empty')}</p>`;
    }
  }

  let busy = false;
  async function refresh(force = false) {
    if (busy && !force) return;
    busy = true;
    try {
      sim = await get('/simulations/' + sid);
      renderStatus();
      const tl = await get(`/simulations/${sid}/timeline`);
      renderCharts(tl);
      await loadFeeds();
    } catch (e) { /* tentar de novo */ } finally { busy = false; }
  }

  $$('[data-sort]').forEach((b) => b.onclick = () => {
    const p = b.dataset.sort;
    sort[p] = sort[p] === 'new' ? 'top' : 'new';
    b.textContent = sort[p] === 'new' ? t('sim.sort_new') : t('sim.sort_top');
    loadFeeds();
  });
  $('#injbtn').onclick = () => guard(async () => {
    const content = $('#inj').value.trim();
    if (!content) throw new Error(t('sim.inject_empty'));
    const r = await post(`/simulations/${sid}/inject`, { content });
    $('#inj').value = '';
    toast(r.round >= sim.total_rounds ? t('sim.injected_after') : t('sim.injected', { round: r.round + 1 }));
    refresh(true);
  }, $('#injbtn'));

  await refresh(true);
  every(2500, () => { if (['running', 'paused'].includes(sim.status)) refresh(); });
}

// ------------------------------------------------------------------ passo 4: relatório
async function viewReport(main, ctx) {
  const sid = ctx.sid;
  let rep = ctx.report;
  const render = () => {
    const running = rep && rep.status === 'running';
    const done = rep && rep.status === 'done';
    main.innerHTML = pageTitle(ctx, t('report.title'), done ? `<div class="row">
        <a class="btn ghost" href="/api/reports/${rep.id}/download?format=md">${t('report.dl_md')}</a>
        <a class="btn ghost" href="/api/reports/${rep.id}/download?format=html">${t('report.dl_html')}</a>
        <a class="btn ghost" href="/api/reports/${rep.id}/view" target="_blank" rel="noopener">${t('report.print')}</a></div>` : '') + `
    <div class="report-layout">
      <div>
        ${!rep ? `<section class="panel"><h3>${t('report.none')}</h3><p class="ink2">${t('report.help')}</p><button class="btn" id="gen">${t('report.generate')}</button></section>` : ''}
        ${rep && rep.status === 'error' ? `<div class="notice err">${esc(rep.error || '')}</div>` : ''}
        ${running ? `<section class="panel" style="margin-bottom:16px"><h3>${t('report.writing')}</h3>${jobLine(ctx.sim.report_job && ctx.sim.report_job.status === 'running' ? ctx.sim.report_job : { status: 'running', progress: 5, message: '' })}</section>` : ''}
        ${rep && rep.markdown ? `<article class="report-doc" id="doc">${md(rep.markdown)}</article>` : ''}
      </div>
      <aside class="panel">
        <div class="panel-head"><h3>${t('report.log')}</h3><span class="spacer"></span>${rep && !running ? `<button class="btn ghost small" id="regen">${t('report.regenerate')}</button>` : ''}</div>
        <p class="small muted">${t('report.log_help')}</p>
        <div class="agentlog" id="alog">${logHtml(rep ? rep.log : [])}</div>
      </aside>
    </div>`;
    const start = () => guard(async () => {
      const r = await post(`/simulations/${sid}/report`);
      rep = await get('/reports/' + r.report_id);
      ctx.sim = await get('/simulations/' + sid);
      render();
      follow(r.job_id);
    });
    if ($('#gen')) $('#gen').onclick = start;
    if ($('#regen')) $('#regen').onclick = () => { if (confirm(t('report.confirm_regen'))) start(); };
  };
  const follow = (jobId) => {
    const timer = every(2500, async () => {
      try {
        rep = await get('/reports/' + rep.id);
        const doc = $('#doc');
        if (rep.markdown) { if (doc) doc.innerHTML = md(rep.markdown); else render(); }
        $('#alog').innerHTML = logHtml(rep.log);
      } catch (e) { /* */ }
    });
    watch(jobId, (j) => updateJobLine(j)).then(async () => {
      clearInterval(timer);
      rep = await get('/reports/' + rep.id);
      ctx.report = rep;
      render();
      if (rep.status === 'done') toast(t('report.done'));
    });
  };
  render();
  if (rep && rep.status === 'running' && ctx.sim.report_job) follow(ctx.sim.report_job.id);
}

function logHtml(log) {
  if (!log || !log.length) return `<p class="small muted">—</p>`;
  const label = { start: t('log.start'), outline: t('log.outline'), section_start: t('log.section'), tool_call: t('log.tool_call'),
    tool_result: t('log.tool_result'), section_done: t('log.section_done'), done: t('log.done') };
  return log.slice().reverse().map((e) => {
    let body = '';
    if (e.kind === 'outline') body = `<ol>${e.outline.sections.map((s) => `<li>${esc(s.title)}</li>`).join('')}</ol>`;
    else if (e.kind === 'section_start' || e.kind === 'section_done') body = esc(e.section);
    else if (e.kind === 'tool_call') body = `<b>${esc(e.tool)}</b> ${esc(JSON.stringify(e.args || {}))}${e.thought ? `<div class="muted">${esc(e.thought)}</div>` : ''}`;
    else if (e.kind === 'tool_result') body = `<details><summary>${esc(e.tool)}</summary><pre>${esc(e.result)}</pre></details>`;
    else if (e.kind === 'done') body = `${e.seconds}s`;
    return `<div class="entry ${e.kind}"><span class="k">${label[e.kind] || e.kind}</span> <span class="muted">${e.t}s</span><div>${body}</div></div>`;
  }).join('');
}

// ------------------------------------------------------------------ passo 5: interacção
async function viewTalk(main, ctx) {
  const sid = ctx.sid;
  const agents = await get(`/simulations/${sid}/agents`);
  let target = ctx.extra ? { kind: 'agent', id: +ctx.extra } : { kind: 'report' };
  let tab = 'chat';
  main.innerHTML = pageTitle(ctx, t('talk.title')) + `
    <div class="tabs" role="tablist"><button role="tab" data-tab="chat" class="active">${t('talk.chat')}</button><button role="tab" data-tab="interview">${t('talk.interview')}</button></div>
    <div id="tabbody"></div>`;

  function renderChat() {
    $('#tabbody').innerHTML = `<div class="talk">
      <div class="targets"><div class="search"><input type="text" id="tq" placeholder="${t('talk.search')}" aria-label="${t('talk.search')}"></div><div id="tlist"></div></div>
      <div class="chatbox"><div class="chat-head" id="chead"></div><div class="chat-msgs" id="msgs" aria-live="polite"></div>
        <form class="chat-input" id="cform"><textarea id="cmsg" placeholder="${t('talk.placeholder')}" aria-label="${t('talk.placeholder')}"></textarea><button class="btn" id="csend">${t('talk.send')}</button></form></div>
    </div>`;
    const list = (q = '') => {
      q = q.toLowerCase();
      $('#tlist').innerHTML = `<button class="target ${target.kind === 'report' ? 'active' : ''}" data-t="report"><span class="avatar sm" style="background:var(--signal);color:#1d1300">R</span><span><span class="nm">ReportAgent</span><br><span class="un">${t('talk.report_desc')}</span></span></button>` +
        agents.filter((a) => !q || a.name.toLowerCase().includes(q) || a.username.includes(q)).map((a) => `<button class="target ${target.kind === 'agent' && target.id === a.id ? 'active' : ''}" data-t="${a.id}">${avatar(a.name, a.stance, true)}<span><span class="nm">${esc(a.name)}</span><br><span class="un">@${esc(a.username)} — ${t('stance.' + a.stance)}</span></span></button>`).join('');
      $$('[data-t]').forEach((b) => b.onclick = () => { target = b.dataset.t === 'report' ? { kind: 'report' } : { kind: 'agent', id: +b.dataset.t }; list($('#tq').value); loadChat(); });
    };
    $('#tq').oninput = (e) => list(e.target.value);
    list();
    loadChat();
    $('#cform').onsubmit = (e) => {
      e.preventDefault();
      const msg = $('#cmsg').value.trim();
      if (!msg) return;
      const box = $('#msgs');
      box.insertAdjacentHTML('beforeend', `<div class="msg user">${esc(msg)}</div><div class="msg assistant" id="pending"><span class="spin"></span></div>`);
      box.scrollTop = box.scrollHeight;
      $('#cmsg').value = '';
      guard(async () => {
        try {
          const r = await post(`/simulations/${sid}/chat`, { target: target.kind, agent_id: target.id, message: msg });
          $('#pending').outerHTML = `<div class="msg assistant">${md(r.answer)}</div>`;
        } catch (err) { $('#pending')?.remove(); throw err; }
        box.scrollTop = box.scrollHeight;
      }, $('#csend'));
    };
    $('#cmsg').onkeydown = (e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); $('#cform').requestSubmit(); } };
  }

  async function loadChat() {
    const a = target.kind === 'agent' ? agents.find((x) => x.id === target.id) : null;
    $('#chead').innerHTML = a
      ? `${avatar(a.name, a.stance)}<div class="grow"><b>${esc(a.name)}</b> ${stanceBadge(a.stance)}<br><span class="small muted">@${esc(a.username)} — ${esc(a.entity_type)}</span></div><button class="btn ghost small" id="aprof">${t('talk.profile')}</button>`
      : `<span class="avatar" style="background:var(--signal);color:#1d1300">R</span><div><b>ReportAgent</b><br><span class="small muted">${t('talk.report_help')}</span></div>`;
    if ($('#aprof')) $('#aprof').onclick = () => agentModal(ctx, a.id);
    const hist = await get(`/simulations/${sid}/chat?target=${target.kind}${a ? '&agent_id=' + a.id : ''}`);
    $('#msgs').innerHTML = hist.length ? hist.map((m) => `<div class="msg ${m.role}">${m.role === 'user' ? esc(m.content) : md(m.content)}</div>`).join('')
      : `<p class="muted">${a ? t('talk.empty_agent') : t('talk.empty_report')}</p>`;
    $('#msgs').scrollTop = 1e9;
  }

  async function renderInterview() {
    $('#tabbody').innerHTML = `<div class="grid2" style="align-items:start">
      <section class="panel"><h3>${t('talk.interview')}</h3><p class="small ink2">${t('talk.interview_help')}</p>
        <div class="field"><label for="iq">${t('talk.question')}</label><textarea id="iq" rows="3" placeholder="${t('talk.question_ph')}"></textarea></div>
        <div class="field"><label>${t('talk.who')}</label>
          <div class="row" style="margin-bottom:6px"><button class="btn link small" id="selall">${t('talk.all')}</button>${['supportive', 'opposing', 'neutral', 'observer'].map((s) => `<button class="btn link small" data-sels="${s}">${t('stance.' + s)}</button>`).join('')}<button class="btn link small" id="selnone">${t('talk.none')}</button></div>
          <div style="max-height:260px;overflow:auto;border:1px solid var(--line);border-radius:4px;padding:6px 10px">${agents.map((a) => `<label class="check" style="display:flex;margin:3px 0"><input type="checkbox" class="iag" value="${a.id}" data-stance="${a.stance}" checked> ${esc(a.name)} <span class="muted small">— ${t('stance.' + a.stance)}</span></label>`).join('')}</div></div>
        <button class="btn" id="ask">${t('talk.ask')}</button>${jobLine(null, 'ijob')}
      </section>
      <section class="panel"><h3>${t('talk.answers')}</h3><div id="ans"></div></section></div>`;
    const setAll = (fn) => $$('.iag').forEach((c) => { c.checked = fn(c); });
    $('#selall').onclick = () => setAll(() => true);
    $('#selnone').onclick = () => setAll(() => false);
    $$('[data-sels]').forEach((b) => b.onclick = () => setAll((c) => c.dataset.stance === b.dataset.sels));
    const loadAnswers = async () => {
      const rows = await get(`/simulations/${sid}/interviews`);
      const batches = [];
      rows.forEach((r) => { let b = batches.find((x) => x.id === r.batch_id); if (!b) { b = { id: r.batch_id, q: r.question, source: r.source, rows: [] }; batches.push(b); } b.rows.push(r); });
      $('#ans').innerHTML = batches.length ? batches.map((b) => `<details ${b === batches[0] ? 'open' : ''} style="margin-bottom:10px"><summary><b>${esc(b.q)}</b> <span class="small muted">(${b.rows.length}${b.source === 'report' ? ', ReportAgent' : ''})</span></summary>
        <div class="chips" style="margin:8px 0">${['supportive', 'opposing', 'neutral', 'observer'].map((s) => `<span class="chip">${stanceBadge(s)} ${b.rows.filter((r) => r.stance === s).length}</span>`).join('')}</div>
        <ul class="answers">${b.rows.map((r) => `<li>${avatar(r.name, r.stance)}<div><b>${esc(r.name)}</b> ${stanceBadge(r.stance)}<div>${md(r.answer)}</div></div></li>`).join('')}</ul></details>`).join('')
        : `<p class="muted">${t('talk.no_answers')}</p>`;
    };
    $('#ask').onclick = () => guard(async () => {
      const q = $('#iq').value.trim();
      if (!q) throw new Error(t('talk.need_question'));
      const ids = $$('.iag:checked').map((c) => +c.value);
      if (!ids.length) throw new Error(t('talk.need_agents'));
      const r = await post(`/simulations/${sid}/interviews`, { question: q, agent_ids: ids });
      $('#ask').disabled = true;
      watch(r.job_id, (j) => updateJobLine(j, 'ijob')).then(async (j) => { updateJobLine(j, 'ijob'); $('#ask').disabled = false; await loadAnswers(); });
    }, $('#ask'));
    loadAnswers();
  }

  $$('[data-tab]').forEach((b) => b.onclick = () => {
    tab = b.dataset.tab;
    $$('[data-tab]').forEach((x) => x.classList.toggle('active', x === b));
    tab === 'chat' ? renderChat() : renderInterview();
  });
  renderChat();
}

// ------------------------------------------------------------------ definições
async function viewSettings() {
  const meta = await get('/meta');
  state.meta = meta;
  const s = meta.settings;
  const presets = meta.providers;
  let provider = s.provider;
  app.innerHTML = `<div class="settings">
    <h1>${t('set.title')}</h1>
    <p class="ink2">${t('set.lead')}</p>
    <section class="panel">
      <h3>${t('set.provider')}</h3>
      <div class="preset-grid">${Object.entries(presets).map(([k, p]) => `<button class="preset ${k === provider ? 'active' : ''}" data-prov="${k}"><b>${esc(p.label)}</b><span>${p.needs_key ? t('set.needs_key') : t('set.no_key')}</span></button>`).join('')}</div>
      <p class="small ink2" id="pnotes" style="margin-top:10px"></p>
      <div id="llmfields">
        <div class="field"><label for="s-base">${t('set.base_url')}</label><input type="url" id="s-base" value="${esc(s.base_url)}" placeholder="https://…/v1"></div>
        <div class="grid2">
          <div class="field"><label for="s-key">${t('set.api_key')}</label><input type="password" id="s-key" autocomplete="off" placeholder="${s.has_api_key ? esc(s.api_key) : t('set.key_ph')}"><div class="hint">${t('set.key_hint')}</div></div>
          <div class="field"><label for="s-model">${t('set.model')}</label><input type="text" id="s-model" value="${esc(s.model)}"></div>
        </div>
      </div>
      <div class="row"><button class="btn" id="s-save">${t('save')}</button><button class="btn ghost" id="s-test">${t('set.test')}</button><span id="s-testres" class="small"></span></div>
    </section>
    <section class="panel">
      <h3>${t('set.languages')}</h3>
      <div class="grid2">
        <div class="field"><label for="s-clang">${t('set.content_lang')}</label><select id="s-clang">${Object.entries(meta.content_languages).map(([k, v]) => `<option value="${k}" ${k === s.content_language ? 'selected' : ''}>${esc(v)}</option>`).join('')}</select><div class="hint">${t('set.content_lang_hint')}</div></div>
        <div class="field"><label for="s-ulang">${t('set.ui_lang')}</label><select id="s-ulang"><option value="pt" ${s.ui_language === 'pt' ? 'selected' : ''}>Português</option><option value="en" ${s.ui_language === 'en' ? 'selected' : ''}>English</option></select></div>
      </div>
    </section>
    <section class="panel">
      <h3>${t('set.advanced')}</h3>
      <p class="small ink2">${t('set.advanced_help')}</p>
      <div class="grid3">${[
        ['temperature', 0, 2, 0.1], ['concurrency', 1, 32, 1], ['agents_batch', 1, 10, 1], ['feed_size', 2, 20, 1], ['timeout', 10, 900, 10], ['max_retries', 0, 10, 1],
        ['max_agents', 2, 200, 1], ['crowd_agents', 0, 200, 1], ['max_rounds', 1, 200, 1], ['chunk_size', 400, 8000, 100], ['max_chunks', 1, 400, 1], ['report_max_tool_calls', 1, 10, 1], ['report_max_sections', 2, 10, 1],
      ].map(([k, lo, hi, st]) => `<div class="field"><label for="s-${k}">${t('set.' + k)}</label><input type="number" id="s-${k}" min="${lo}" max="${hi}" step="${st}" value="${s[k]}"></div>`).join('')}
        <div class="field"><label for="s-json">${t('set.json_mode')}</label><select id="s-json">${['auto', 'on', 'off'].map((v) => `<option value="${v}" ${s.json_mode === v ? 'selected' : ''}>${t('set.json_' + v)}</option>`).join('')}</select></div>
      </div>
    </section>
    <section class="panel">
      <h3>${t('set.sources')}</h3>
      <p class="small ink2">${t('set.sources_help')}</p>
      <div class="grid2">
        ${[['youtube_api_key', 'password'], ['facebook_token', 'password'], ['x_bearer_token', 'password'], ['facebook_api_version', 'text'], ['instagram_user_id', 'text'], ['web_user_agent', 'text']].map(([k, tp]) => `
          <div class="field"><label for="s-${k}">${t('set.' + k)}</label>
            <input type="${tp}" id="s-${k}" autocomplete="off" ${tp === 'password' ? `placeholder="${s['has_' + k] ? esc(s[k]) : t('set.key_ph')}"` : `value="${esc(s[k] || '')}"`}>
            <div class="hint">${t('set.' + k + '_hint')}</div></div>`).join('')}
        <div class="field"><label for="s-web_max_items">${t('set.web_max_items')}</label><input type="number" id="s-web_max_items" min="1" max="500" value="${s.web_max_items}"></div>
        <div class="field"><label class="check"><input type="checkbox" id="s-respect_robots" ${s.respect_robots ? 'checked' : ''}> ${t('set.respect_robots')}</label>
          <label class="check"><input type="checkbox" id="s-anonymize_authors" ${s.anonymize_authors ? 'checked' : ''}> ${t('set.anonymize_authors')}</label>
          <div class="hint">${t('set.anonymize_hint')}</div></div>
      </div>
    </section>
    <section class="panel">
      <h3>${t('set.usage')}</h3>
      <div class="stat-row"><div class="stat"><b>${num(meta.usage.calls)}</b><span>${t('set.calls')}</span></div>
        <div class="stat"><b>${num(meta.usage.prompt_tokens)}</b><span>${t('set.ptok')}</span></div>
        <div class="stat"><b>${num(meta.usage.completion_tokens)}</b><span>${t('set.ctok')}</span></div>
        <div class="stat"><b>${num(meta.usage.errors)}</b><span>${t('set.errors')}</span></div></div>
      <p class="small muted" style="margin-top:10px">${t('set.data_folder')}: <code>${esc(meta.home)}</code> — ${meta.app} v${meta.version}</p>
    </section>
  </div>`;
  const notes = () => {
    const p = presets[provider];
    $('#pnotes').textContent = p.notes || '';
    $('#llmfields').classList.toggle('hidden', provider === 'demo');
  };
  notes();
  $$('[data-prov]').forEach((b) => b.onclick = () => {
    provider = b.dataset.prov;
    $$('[data-prov]').forEach((x) => x.classList.toggle('active', x === b));
    const p = presets[provider];
    if (provider !== s.provider || !$('#s-base').value) { $('#s-base').value = p.base_url; $('#s-model').value = p.model; }
    notes();
  });
  const collect = () => {
    const v = { provider, base_url: $('#s-base').value.trim(), model: $('#s-model').value.trim(), json_mode: $('#s-json').value,
      content_language: $('#s-clang').value, ui_language: $('#s-ulang').value };
    const key = $('#s-key').value.trim();
    if (key) v.api_key = key;
    ['temperature', 'concurrency', 'agents_batch', 'feed_size', 'timeout', 'max_retries', 'max_agents', 'crowd_agents', 'max_rounds', 'chunk_size', 'max_chunks', 'report_max_tool_calls', 'report_max_sections', 'web_max_items']
      .forEach((k) => { v[k] = Number($('#s-' + k).value); });
    ['youtube_api_key', 'facebook_token', 'x_bearer_token'].forEach((k) => { const x = $('#s-' + k).value.trim(); if (x) v[k] = x; });
    ['facebook_api_version', 'instagram_user_id', 'web_user_agent'].forEach((k) => { v[k] = $('#s-' + k).value.trim(); });
    v.respect_robots = $('#s-respect_robots').checked;
    v.anonymize_authors = $('#s-anonymize_authors').checked;
    return v;
  };
  $('#s-save').onclick = () => guard(async () => {
    await put('/settings', collect());
    await loadMeta();
    toast(t('saved'));
    viewSettings();
  }, $('#s-save'));
  $('#s-test').onclick = () => guard(async () => {
    $('#s-testres').innerHTML = `<span class="spin"></span>`;
    try {
      const r = await post('/settings/test', collect());
      $('#s-testres').innerHTML = `<span style="color:var(--support)">${t('set.test_ok', { ms: r.latency_ms, model: r.model })}</span>`;
    } catch (e) {
      $('#s-testres').innerHTML = `<span style="color:var(--alert)">${esc(e.message)}</span>`;
    }
  }, $('#s-test'));
}

// ------------------------------------------------------------------ arranque
(async () => {
  try { await loadMeta(); } catch (e) { app.innerHTML = `<div class="settings"><div class="notice err">${esc(e.message)}</div></div>`; return; }
  route();
})();
