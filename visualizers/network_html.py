"""Self-contained interactive network page (vis-network) shared by the graph visualizers.

Features: zoom/pan, node search, neighbourhood highlight, detail panel,
legend-based group filtering, optional isolated nodes and PNG export.
When `selectors` is given, a filter bar adds kind checkboxes, one element
dropdown per kind, and union/intersection combination of the chosen elements.
"""

import importlib.util
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

_VIS_CDN = "https://unpkg.com/vis-network@9.1.2/standalone/umd/vis-network.min.js"

_BASE_OPTIONS: Dict[str, Any] = {
    "autoResize": True,
    "nodes": {
        "shape": "dot",
        "borderWidth": 1.5,
        "font": {"face": "Segoe UI, Inter, Arial, sans-serif", "size": 14, "color": "#1f2937",
                 "strokeWidth": 3, "strokeColor": "#ffffff"},
        "scaling": {"min": 8, "max": 42,
                    "label": {"enabled": True, "min": 11, "max": 26, "drawThreshold": 7, "maxVisible": 30}},
    },
    "edges": {
        "smooth": {"type": "continuous"},
        "selectionWidth": 2,
        "font": {"size": 10, "align": "middle", "color": "#6b7280", "strokeWidth": 3, "strokeColor": "#ffffff"},
        "scaling": {"min": 1, "max": 8, "label": {"enabled": False}},
    },
    "interaction": {"hover": True, "tooltipDelay": 120, "hideEdgesOnDrag": True,
                    "keyboard": {"enabled": True, "bindToWindow": False}},
    "physics": {
        "solver": "forceAtlas2Based",
        "forceAtlas2Based": {"gravitationalConstant": -70, "centralGravity": 0.01, "springLength": 130,
                             "springConstant": 0.06, "avoidOverlap": 0.6},
        "stabilization": {"iterations": 400, "updateInterval": 25},
        "maxVelocity": 60,
        "minVelocity": 0.75,
    },
}


def _merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(base)
    for key, value in override.items():
        out[key] = _merge(out[key], value) if isinstance(value, dict) and isinstance(out.get(key), dict) else value
    return out


def _vis_script_tag() -> str:
    """Inline vis-network from the installed pyvis package (works offline); CDN otherwise."""
    spec = importlib.util.find_spec("pyvis")
    if spec and spec.submodule_search_locations:
        js_path = Path(list(spec.submodule_search_locations)[0]) / "lib" / "vis-9.1.2" / "vis-network.min.js"
        if js_path.exists():
            return "<script>" + js_path.read_text(encoding="utf-8").replace("</script", "<\\/script") + "</script>"
    return f'<script src="{_VIS_CDN}"></script>'


def render_network_html(
    output_file: str,
    *,
    title: str,
    subtitle: str,
    nodes: List[Dict[str, Any]],
    edges: List[Dict[str, Any]],
    legend: List[Dict[str, Any]],
    stats: List[List[Any]],
    labels: Dict[str, str],
    edge_legend: Optional[List[Dict[str, Any]]] = None,
    options: Optional[Dict[str, Any]] = None,
    selectors: Optional[Dict[str, List[Dict[str, str]]]] = None,
) -> str:
    """Write the interactive page.

    nodes: {id:int, label, fullName, group, kind?, groupLabel, value, color:{background,border}, title, meta:[[k,v]], isolated}
    edges: {id:int, from, to, value?, label?, title, color:{color}, dashes?, arrows?, detail}
    labels: {incoming, outgoing, isolated}
    selectors: {types: [{kind, label}], elements: [{id, kind, label}]}; node kind defaults to group.
    """
    opts = _merge(_BASE_OPTIONS, options or {})
    opts["layout"] = {"improvedLayout": len(nodes) <= 150, "randomSeed": 42}
    payload = {
        "nodes": nodes,
        "edges": edges,
        "legend": legend,
        "edgeLegend": edge_legend or [],
        "stats": stats,
        "labels": labels,
        "options": opts,
        "selectors": selectors,
    }
    # "</" escaped so user-controlled names cannot close the <script> block
    data = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    page = (
        _TEMPLATE
        .replace("__TITLE__", _escape(title))
        .replace("__SUBTITLE__", _escape(subtitle))
        .replace("__VIS__", _vis_script_tag())
        .replace("__DATA__", data)
    )
    path = Path(output_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(page, encoding="utf-8")
    return str(path)


def _escape(text: str) -> str:
    return (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;").replace("'", "&#39;"))


_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>__TITLE__</title>
<style>
  :root { --ink:#1f2937; --muted:#6b7280; --line:#e5e7eb; --bg:#f8fafc; --accent:#2563eb; }
  * { box-sizing:border-box; }
  body { margin:0; font:13px/1.45 "Segoe UI", Inter, Arial, sans-serif; color:var(--ink); background:#fff; }
  header { padding:12px 16px 8px; border-bottom:1px solid var(--line); }
  header h1 { margin:0; font-size:17px; }
  header p { margin:2px 0 0; color:var(--muted); font-size:12px; }
  .toolbar { display:flex; gap:8px; align-items:center; padding:8px 16px; border-bottom:1px solid var(--line); background:var(--bg); flex-wrap:wrap; }
  .toolbar input[type=search] { width:280px; padding:6px 10px; border:1px solid #cbd5e1; border-radius:6px; font:inherit; }
  .toolbar button { padding:6px 10px; border:1px solid #cbd5e1; background:#fff; border-radius:6px; cursor:pointer; font:inherit; }
  .toolbar button:hover { border-color:var(--accent); color:var(--accent); }
  .toolbar label { color:var(--muted); display:flex; gap:6px; align-items:center; cursor:pointer; }
  .toolbar select { padding:5px 8px; border:1px solid #cbd5e1; border-radius:6px; font:inherit; max-width:260px; background:#fff; }
  .toolbar .lbl { color:var(--muted); font-weight:600; font-size:12px; }
  [hidden] { display:none !important; }
  main { display:flex; height:calc(100vh - 104px); min-height:520px; }
  #graph { flex:1; position:relative; background:radial-gradient(circle at 1px 1px, #eef2f7 1px, transparent 0) 0 0/22px 22px; }
  aside { width:320px; border-left:1px solid var(--line); overflow:auto; padding:12px 14px; background:#fff; }
  aside h2 { font-size:11px; text-transform:uppercase; letter-spacing:.06em; color:var(--muted); margin:14px 0 6px; }
  aside h2:first-child { margin-top:0; }
  .kpis { display:grid; grid-template-columns:1fr 1fr; gap:6px; }
  .kpi { border:1px solid var(--line); border-radius:6px; padding:6px 8px; }
  .kpi b { display:block; font-size:16px; }
  .kpi span { color:var(--muted); font-size:11px; }
  .legend div { display:flex; align-items:center; gap:8px; padding:2px 4px; border-radius:4px; }
  .legend .grp { cursor:pointer; }
  .legend .grp:hover { background:var(--bg); }
  .legend .off { opacity:.35; text-decoration:line-through; }
  .legend i { width:11px; height:11px; border-radius:50%; flex:none; }
  .legend svg { flex:none; }
  .legend small { margin-left:auto; color:var(--muted); }
  #details h3 { margin:0 0 4px; font-size:15px; word-break:break-word; }
  .tag { display:inline-block; padding:1px 8px; border-radius:10px; color:#fff; font-size:11px; margin-bottom:8px; }
  #details table { width:100%; border-collapse:collapse; }
  #details th { text-align:left; font-weight:normal; color:var(--muted); padding:2px 8px 2px 0; width:45%; vertical-align:top; }
  #details td { padding:2px 0; word-break:break-word; }
  #details h4 { margin:12px 0 4px; font-size:12px; }
  #details ul { list-style:none; margin:0; padding:0; max-height:220px; overflow:auto; border:1px solid var(--line); border-radius:6px; }
  #details li { display:flex; justify-content:space-between; gap:8px; padding:4px 8px; border-bottom:1px solid var(--line); cursor:pointer; }
  #details li:last-child { border-bottom:0; }
  #details li:hover { background:var(--bg); color:var(--accent); }
  #details li span { color:var(--muted); white-space:nowrap; }
  .hint { color:var(--muted); }
  #loading { position:absolute; inset:0; display:flex; align-items:center; justify-content:center; color:var(--muted); background:rgba(255,255,255,.85); z-index:4; }
  div.vis-tooltip { position:absolute; visibility:hidden; padding:6px 9px; white-space:pre-line; font:12px/1.4 "Segoe UI", Arial, sans-serif; background:#111827; color:#f9fafb; border-radius:6px; pointer-events:none; z-index:5; max-width:380px; box-shadow:0 4px 14px rgba(0,0,0,.18); }
</style>
__VIS__
</head>
<body>
<header><h1>__TITLE__</h1><p>__SUBTITLE__</p></header>
<div class="toolbar">
  <input id="search" type="search" list="names" placeholder="Search node…" autocomplete="off">
  <datalist id="names"></datalist>
  <button id="fit" type="button">Fit view</button>
  <button id="physics" type="button">Resume layout</button>
  <button id="export" type="button">Export PNG</button>
  <label id="isoWrap" hidden><input id="iso" type="checkbox"> <span id="isoLabel"></span></label>
</div>
<div class="toolbar" id="filters" hidden>
  <span class="lbl">Tipos</span><span id="typeBoxes"></span>
  <span id="elements"></span>
  <span class="lbl">Combinar</span>
  <label><input type="radio" name="combine" value="union" checked> Unión</label>
  <label><input type="radio" name="combine" value="intersection"> Intersección</label>
  <button id="clear" type="button">Limpiar filtros</button>
  <span id="fstatus" class="lbl"></span>
</div>
<main>
  <div id="graph"><div id="loading">Computing layout…</div></div>
  <aside>
    <h2>Summary</h2><div class="kpis" id="kpis"></div>
    <h2>Legend</h2><div class="legend" id="legend"></div>
    <h2>Selection</h2><div id="details"><p class="hint">Click a node to inspect it and highlight its neighbourhood.</p></div>
  </aside>
</main>
<script type="application/json" id="payload">__DATA__</script>
<script>
(function () {
  const P = JSON.parse(document.getElementById('payload').textContent);
  const esc = s => String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const byId = new Map(P.nodes.map(n => [n.id, n]));
  const edgeColor = new Map(P.edges.map(e => [e.id, e.color]));
  const hiddenGroups = new Set();
  const nodes = new vis.DataSet(P.nodes.filter(n => !n.isolated));
  const edges = new vis.DataSet(P.edges);
  const graph = document.getElementById('graph');
  const network = new vis.Network(graph, { nodes, edges }, P.options);
  const adj = new Map();
  P.edges.forEach(e => {
    if (!adj.has(e.from)) adj.set(e.from, new Set());
    if (!adj.has(e.to)) adj.set(e.to, new Set());
    adj.get(e.from).add(e.to);
    adj.get(e.to).add(e.from);
  });
  let physicsOn = true, selected = null;
  if (!nodes.length) document.getElementById('loading').textContent = 'No connected nodes. Use the toggle above to show isolated nodes.';

  function setPhysics(on) {
    physicsOn = on;
    network.setOptions({ physics: { enabled: on } });
    document.getElementById('physics').textContent = on ? 'Freeze layout' : 'Resume layout';
  }
  network.on('stabilizationProgress', p => {
    const l = document.getElementById('loading');
    if (l) l.textContent = 'Computing layout… ' + Math.round(100 * p.iterations / p.total) + '%';
  });
  network.once('stabilizationIterationsDone', () => {
    const l = document.getElementById('loading');
    if (l) l.remove();
    setPhysics(false);
    network.fit({ animation: false });
  });

  // KPIs
  document.getElementById('kpis').innerHTML = P.stats.map(([k, v]) => `<div class="kpi"><b>${esc(v)}</b><span>${esc(k)}</span></div>`).join('');

  // Legend (node groups are clickable filters)
  const legendEl = document.getElementById('legend');
  legendEl.innerHTML =
    P.legend.map(g => `<div class="grp" data-group="${esc(g.group)}"><i style="background:${esc(g.color)}"></i>${esc(g.label)}<small>${esc(g.count)}</small></div>`).join('') +
    P.edgeLegend.map(e => `<div><svg width="22" height="10"><line x1="1" y1="5" x2="21" y2="5" stroke="${esc(e.color)}" stroke-width="2" ${e.dashes ? 'stroke-dasharray="4 3"' : ''}/></svg>${esc(e.label)}</div>`).join('');
  legendEl.querySelectorAll('.grp').forEach(el => el.addEventListener('click', () => {
    const g = el.dataset.group;
    hiddenGroups.has(g) ? hiddenGroups.delete(g) : hiddenGroups.add(g);
    el.classList.toggle('off', hiddenGroups.has(g));
    applyVisibility();
  }));

  // Selectors (reference graph only): type checkboxes, element pickers and union/intersection.
  // Element pickers work on the 1-hop neighbourhood, the same as the node highlight.
  const SEL = P.selectors;
  const kindOf = n => n.kind || n.group;
  const kindBoxes = () => [...document.querySelectorAll('#typeBoxes input')];
  function activeKinds() { return new Set(kindBoxes().filter(c => c.checked).map(c => c.value)); }
  function pickedIds() {
    return [...document.querySelectorAll('#elements select:not(:disabled)')]
      .flatMap(s => [...s.selectedOptions].map(o => Number(o.value)));
  }
  function visibleSet(picked) {
    if (!picked.length) return null;
    const combine = document.querySelector('input[name=combine]:checked').value;
    const around = picked.map(id => adj.get(id) || new Set());
    const shared = combine === 'intersection'
      ? around.reduce((a, b) => new Set([...a].filter(x => b.has(x))))
      : new Set(around.flatMap(s => [...s]));
    return new Set([...picked, ...shared]);
  }
  function applyVisibility() {
    const kinds = SEL ? activeKinds() : null;
    if (SEL) document.querySelectorAll('#elements select').forEach(s => { s.disabled = !kinds.has(s.dataset.kind); });
    const allowed = SEL ? visibleSet(pickedIds()) : null;
    const updates = P.nodes.filter(n => nodes.get(n.id)).map(n => ({
      id: n.id,
      hidden: Boolean(hiddenGroups.has(n.group) || (kinds && !kinds.has(kindOf(n))) || (allowed && !allowed.has(n.id))),
    }));
    nodes.update(updates);
    const hidden = new Map(updates.map(u => [u.id, u.hidden]));
    edges.update(P.edges.map(e => ({ id: e.id, hidden: !!(hidden.get(e.from) || hidden.get(e.to)) })));
    if (SEL) {
      const shown = updates.filter(u => !u.hidden).length;
      document.getElementById('fstatus').textContent = `${shown} / ${updates.length} nodos visibles`;
    }
  }
  if (SEL) {
    document.getElementById('filters').hidden = false;
    document.getElementById('typeBoxes').innerHTML = SEL.types.map(t =>
      `<label><input type="checkbox" value="${esc(t.kind)}" checked> ${esc(t.label)}</label>`).join('');
    document.getElementById('elements').innerHTML = SEL.types
      .filter(t => SEL.elements.some(e => e.kind === t.kind))
      .map(t => `<label>${esc(t.label)} <select multiple size="3" data-kind="${esc(t.kind)}" title="Ctrl/Cmd + clic para varios">` +
        SEL.elements.filter(e => e.kind === t.kind).map(e => `<option value="${e.id}">${esc(e.label)}</option>`).join('') +
        '</select></label>').join('');
    kindBoxes().forEach(c => c.addEventListener('change', applyVisibility));
    document.querySelectorAll('input[name=combine]').forEach(r => r.addEventListener('change', applyVisibility));
    document.querySelectorAll('#elements select').forEach(s => s.addEventListener('change', () => {
      // Picking an isolated element needs its node in the graph, so switch the toggle on first
      const iso = document.getElementById('iso');
      if (pickedIds().some(id => !nodes.get(id)) && iso && !iso.checked) {
        iso.checked = true;
        iso.dispatchEvent(new Event('change'));
      }
      applyVisibility();
    }));
    document.getElementById('clear').addEventListener('click', () => {
      kindBoxes().forEach(c => { c.checked = true; });
      document.querySelectorAll('#elements select option').forEach(o => { o.selected = false; });
      document.querySelector('input[name=combine][value=union]').checked = true;
      applyVisibility();
    });
    applyVisibility();
  }

  // Isolated nodes toggle
  const isolated = P.nodes.filter(n => n.isolated);
  if (isolated.length) {
    document.getElementById('isoWrap').hidden = false;
    document.getElementById('isoLabel').textContent = `${P.labels.isolated} (${isolated.length})`;
    document.getElementById('iso').addEventListener('change', ev => {
      if (ev.target.checked) {
        nodes.add(isolated.map(n => ({ ...n })));
        applyVisibility();
        setPhysics(true);
        network.stabilize(200);
        network.once('stabilized', () => { setPhysics(false); network.fit({ animation: true }); });
      } else {
        nodes.remove(isolated.map(n => n.id));
        applyVisibility();
      }
    });
  }

  // Search
  document.getElementById('names').innerHTML = P.nodes.map(n => `<option value="${esc(n.fullName)}">`).join('');
  document.getElementById('search').addEventListener('change', ev => {
    const q = ev.target.value.trim().toLowerCase();
    if (!q) return;
    const hit = P.nodes.find(n => n.fullName.toLowerCase() === q) || P.nodes.find(n => n.fullName.toLowerCase().includes(q));
    if (hit) focusNode(hit.id);
  });

  // Highlight + details
  function highlight(id) {
    const keep = new Set([id, ...network.getConnectedNodes(id)]);
    const keepEdges = new Set(network.getConnectedEdges(id));
    nodes.update(nodes.get().map(n => keep.has(n.id)
      ? { id: n.id, color: byId.get(n.id).color, font: { color: '#1f2937' } }
      : { id: n.id, color: { background: '#eef0f3', border: '#dde1e6' }, font: { color: '#c3c8cf' } }));
    edges.update(edges.get().map(e => ({ id: e.id, color: keepEdges.has(e.id) ? edgeColor.get(e.id) : { color: '#eef0f3' } })));
  }
  function reset() {
    selected = null;
    nodes.update(nodes.get().map(n => ({ id: n.id, color: byId.get(n.id).color, font: { color: '#1f2937' } })));
    edges.update(edges.get().map(e => ({ id: e.id, color: edgeColor.get(e.id) })));
    document.getElementById('details').innerHTML = '<p class="hint">Click a node to inspect it and highlight its neighbourhood.</p>';
  }
  function list(title, arr, key) {
    if (!arr.length) return '';
    arr.sort((a, b) => (b.value || 0) - (a.value || 0));
    return `<h4>${esc(title)} (${arr.length})</h4><ul>` + arr.map(e =>
      `<li data-id="${e[key]}">${esc(byId.get(e[key]).fullName)}<span>${esc(e.detail || '')}</span></li>`).join('') + '</ul>';
  }
  function showDetails(id) {
    const n = byId.get(id);
    const rows = n.meta.map(([k, v]) => `<tr><th>${esc(k)}</th><td>${esc(v)}</td></tr>`).join('');
    const el = document.getElementById('details');
    el.innerHTML = `<h3>${esc(n.fullName)}</h3><span class="tag" style="background:${esc(n.color.background)}">${esc(n.groupLabel)}</span><table>${rows}</table>` +
      list(P.labels.incoming, P.edges.filter(e => e.to === id), 'from') +
      list(P.labels.outgoing, P.edges.filter(e => e.from === id), 'to');
    el.querySelectorAll('li').forEach(li => li.addEventListener('click', () => focusNode(Number(li.dataset.id))));
  }
  function focusNode(id) {
    if (!nodes.get(id)) {
      const iso = document.getElementById('iso');
      iso.checked = true;
      iso.dispatchEvent(new Event('change'));
    }
    selected = id;
    network.selectNodes([id]);
    network.focus(id, { scale: 1.1, animation: { duration: 500 } });
    highlight(id);
    showDetails(id);
  }
  network.on('click', p => {
    if (p.nodes.length) { selected = p.nodes[0]; highlight(selected); showDetails(selected); }
    else if (selected !== null) reset();
  });

  // Toolbar
  document.getElementById('fit').addEventListener('click', () => network.fit({ animation: true }));
  document.getElementById('physics').addEventListener('click', () => setPhysics(!physicsOn));
  document.getElementById('export').addEventListener('click', () => {
    const src = graph.querySelector('canvas');
    const out = document.createElement('canvas');
    out.width = src.width; out.height = src.height;
    const ctx = out.getContext('2d');
    ctx.fillStyle = '#ffffff'; ctx.fillRect(0, 0, out.width, out.height);
    ctx.drawImage(src, 0, 0);
    const a = document.createElement('a');
    a.href = out.toDataURL('image/png');
    a.download = document.title.replace(/[^\w-]+/g, '_') + '.png';
    a.click();
  });
})();
</script>
</body>
</html>
"""
