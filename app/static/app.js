// CoolCity AI front end: heat map, drawing tools, predictions, explanations, best spots.
"use strict";

const TYPE_STYLE = {
  park: { color: "#2bb673", fillOpacity: 0.15, weight: 2 },
  lake: { color: "#1f78b4", fillOpacity: 0.15, weight: 2 },
  buildings: { color: "#6b6b6b", fillOpacity: 0.15, weight: 2 },
  road: { color: "#222222", fillOpacity: 0.1, weight: 2, dashArray: "6 4" },
};
// Temperature ramp (cool to hot) and change ramp (cooling blue, warming red).
const TEMP_STOPS = [[0, [44, 123, 182]], [0.25, [171, 217, 233]], [0.5, [255, 255, 191]], [0.75, [253, 174, 97]], [1, [215, 25, 28]]];
const CHANGE_MAX = 3; // °C at full colour

const state = {
  meta: null, H: 0, W: 0, obs: null, delta: null,
  shapes: [], nextId: 1, tool: null, mode: "Rectangle", view: "temp",
  overlay: null, spotLayer: null, busy: false,
};

const $ = (id) => document.getElementById(id);
const fmtT = (v) => (v == null ? "–" : `${v > 0 ? "+" : v < 0 ? "−" : "±"}${Math.abs(v).toFixed(1)} °C`);
const fmtInt = (v) => Math.round(v).toLocaleString("en-IN");
const fmtLitres = (l) => {
  const a = Math.abs(l);
  if (a >= 1e7) return `${(l / 1e7).toFixed(1)} crore litres`;
  if (a >= 1e5) return `${(l / 1e5).toFixed(1)} lakh litres`;
  return `${fmtInt(l)} litres`;
};

// ------------------------------------------------------------------ map
const map = L.map("map", { zoomControl: true, preferCanvas: true, zoomSnap: 0.25, zoomDelta: 0.5 }).setView([26.91, 75.8], 12);
const light = L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Base/MapServer/tile/{z}/{y}/{x}", {
  attribution: "Base map &copy; Esri, HERE, Garmin, &copy; OpenStreetMap contributors", maxZoom: 16,
}).addTo(map);
const labels = L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Reference/MapServer/tile/{z}/{y}/{x}", {
  maxZoom: 16, pane: "shadowPane",
}).addTo(map);
const satellite = L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}", {
  attribution: "Imagery &copy; Esri, Maxar, Earthstar Geographics", maxZoom: 19,
});
const osm = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
  attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors', maxZoom: 19,
});
const layerControl = L.control.layers({ "Light map": light, "Satellite": satellite, "Street map": osm }, { "Place names": labels }, { position: "topleft" }).addTo(map);
const shapeGroup = L.featureGroup().addTo(map);
state.spotLayer = L.layerGroup().addTo(map);

// Keep fitted views clear of the floating glass panels (brand and dock on top, panel on the right).
function popPad() {
  const p = viewPad();
  return { autoPanPaddingTopLeft: L.point(p.paddingTopLeft[0] + 10, p.paddingTopLeft[1] + 10),
           autoPanPaddingBottomRight: L.point(p.paddingBottomRight[0] + 10, p.paddingBottomRight[1] + 10) };
}
function viewPad() {
  const open = !document.body.classList.contains("panel-closed");
  if (innerWidth < 700) return { paddingTopLeft: [12, 150], paddingBottomRight: [12, open ? innerHeight * 0.42 + 24 : 24] };
  if (innerWidth < 1280) return { paddingTopLeft: [100, 24], paddingBottomRight: [open ? 340 : 60, 24] };
  return { paddingTopLeft: [24, 90], paddingBottomRight: [open ? 400 : 24, 24] };
}

function toast(msg, ms = 2500) {
  const t = $("toast");
  t.textContent = msg;
  t.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (t.hidden = true), ms);
}

// ------------------------------------------------------------------ heat layer
const canvas = document.createElement("canvas");

function ramp(stops, x) {
  x = Math.max(0, Math.min(1, x));
  for (let i = 1; i < stops.length; i++) {
    if (x <= stops[i][0]) {
      const [x0, c0] = stops[i - 1], [x1, c1] = stops[i];
      const f = (x - x0) / (x1 - x0);
      return [0, 1, 2].map((k) => Math.round(c0[k] + f * (c1[k] - c0[k])));
    }
  }
  return stops[stops.length - 1][1];
}

function render() {
  const { H, W, obs, delta } = state;
  const [lo, hi] = state.meta.lst_range;
  const img = canvas.getContext("2d").createImageData(W, H);
  const px = img.data;
  for (let i = 0; i < H * W; i++) {
    const o = obs[i];
    if (o === -32768) continue; // no data (cloud gap): transparent
    const d = delta[i];
    let rgb;
    if (state.view === "temp") {
      rgb = ramp(TEMP_STOPS, (o / 10 + d - lo) / (hi - lo));
    } else {
      if (Math.abs(d) < 0.05) continue;
      const f = Math.min(1, Math.abs(d) / CHANGE_MAX);
      rgb = d < 0 ? [255 - f * 211, 255 - f * 132, 255 - f * 73] : [255 - f * 40, 255 - f * 207, 255 - f * 224];
    }
    px[i * 4] = rgb[0]; px[i * 4 + 1] = rgb[1]; px[i * 4 + 2] = rgb[2]; px[i * 4 + 3] = 255;
  }
  canvas.getContext("2d").putImageData(img, 0, 0);
  const url = canvas.toDataURL();
  const b = state.meta.bounds;
  if (!state.overlay) {
    state.overlay = L.imageOverlay(url, [[b.south, b.west], [b.north, b.east]], {
      opacity: $("opacity").value / 100, interactive: false,
    }).addTo(map);
    layerControl.addOverlay(state.overlay, "Heat layer");
  } else {
    state.overlay.setUrl(url);
  }
  drawLegend();
}

function drawLegend() {
  const bar = $("legend-bar");
  if (state.view === "temp") {
    const [lo, hi] = state.meta.lst_range;
    bar.style.background = `linear-gradient(to right, ${TEMP_STOPS.map(([x, c]) => `rgb(${c}) ${x * 100}%`).join(",")})`;
    $("leg-min").textContent = `${lo.toFixed(0)} °C`;
    $("leg-mid").textContent = `${((lo + hi) / 2).toFixed(0)} °C`;
    $("leg-max").textContent = `${hi.toFixed(0)} °C`;
    $("legend-cap").textContent = "Land-surface temperature, pre-monsoon summer (°C), with your changes";
  } else {
    bar.style.background = "linear-gradient(to right, rgb(44,123,182), #fff, rgb(215,48,31))";
    $("leg-min").textContent = `−${CHANGE_MAX} °C`;
    $("leg-mid").textContent = "no change";
    $("leg-max").textContent = `+${CHANGE_MAX} °C`;
    $("legend-cap").textContent = "Predicted change in surface temperature from your changes";
  }
}

// ------------------------------------------------------------------ drawing
function setTool(type) {
  state.tool = type;
  document.body.classList.toggle("drawing", !!type);
  document.querySelectorAll("#tools button").forEach((b) => b.classList.toggle("on", b.dataset.type === type));
  map.pm.disableDraw();
  if (!type) {
    $("hint").textContent = "Pick a tool, then drag on the map. Click anywhere on the map to see why a spot is hot.";
    return;
  }
  map.pm.enableDraw(state.mode, { pathOptions: TYPE_STYLE[type], templineStyle: TYPE_STYLE[type], hintlineStyle: { ...TYPE_STYLE[type], dashArray: "4 4" }, snappable: false, finishOn: state.mode === "Polygon" ? "dblclick" : null });
  $("hint").textContent = state.mode === "Rectangle"
    ? `Drawing a ${type === "road" ? "road" : type}: click one corner, then the opposite corner. Esc cancels.`
    : `Drawing a ${type === "road" ? "road" : type}: click to add points, double-click to finish. Esc cancels.`;
}

document.querySelectorAll("#tools button").forEach((b) =>
  b.addEventListener("click", () => setTool(state.tool === b.dataset.type ? null : b.dataset.type)));
document.querySelectorAll("#shape-mode button").forEach((b) =>
  b.addEventListener("click", () => {
    state.mode = b.dataset.mode;
    document.querySelectorAll("#shape-mode button").forEach((x) => x.classList.toggle("on", x === b));
    if (state.tool) setTool(state.tool);
  }));
document.addEventListener("keydown", (e) => { if (e.key === "Escape") setTool(null); });

map.on("pm:create", (e) => {
  const type = state.tool;
  addShape(type, e.layer);
  setTool(null);
});

function addShape(type, layer) {
  const id = state.nextId++;
  layer.setStyle(TYPE_STYLE[type]);
  layer.pm && layer.pm.disable();
  shapeGroup.addLayer(layer);
  const coords = layer.getLatLngs()[0].map((p) => [p.lat, p.lng]);
  state.shapes.push({ id, type, layer, coords });
  runScenario();
}

function removeShape(id) {
  const s = state.shapes.find((x) => x.id === id);
  if (!s) return;
  shapeGroup.removeLayer(s.layer);
  state.shapes = state.shapes.filter((x) => x.id !== id);
  runScenario();
}

$("clear").addEventListener("click", () => {
  shapeGroup.clearLayers();
  state.shapes = [];
  runScenario();
});

// ------------------------------------------------------------------ prediction
async function fetchScenario(shapes) {
  const res = await fetch("api/scenario", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ shapes: shapes.map((s) => ({ type: s.type, coords: s.coords })) }),
  });
  const out = await res.json();
  if (!res.ok) throw new Error(out.detail || "Prediction failed");
  return out;
}

async function runScenario() {
  state.delta.fill(0);
  resetSaveButtons();
  if (!state.shapes.length) {
    state.current = null;
    $("results").hidden = true;
    render();
    updateExport();
    return;
  }
  $("hint").textContent = "Predicting…";
  let out;
  try {
    out = await fetchScenario(state.shapes);
  } catch (e) {
    setTool(state.tool);
    toast(e.message);
    return;
  }
  setTool(state.tool);
  const { idx, dT } = out.cells;
  for (let i = 0; i < idx.length; i++) state.delta[idx[i]] = dT[i];
  state.current = {
    shapes: state.shapes.map((s) => ({ type: s.type, coords: s.coords })),
    summary: out.summary, parts: out.shapes,
  };
  render();
  showResults(out);
  updateExport();
}

function showResults(out) {
  const s = out.summary;
  $("results").hidden = false;
  document.body.classList.remove("panel-closed");
  const setNum = (el, v) => {
    el.textContent = fmtT(v);
    el.className = "num " + (v < -0.05 ? "cool" : v > 0.05 ? "warm" : "");
  };
  setNum($("r-inside"), s.dT_inside);
  setNum($("r-around"), s.dT_around);
  $("r-res").textContent = `${fmtInt(s.residents_zone)}`;
  $("r-storm-lbl").textContent = `Storm runoff (${s.storm_mm} mm rain)`;
  const pct = s.runoff_change_pct;
  const dl = s.runoff_after_l - s.runoff_before_l;
  $("r-runoff").textContent = pct == null ? "–" : `${pct > 0 ? "+" : pct < 0 ? "−" : ""}${Math.abs(pct).toFixed(0)}% (${dl > 0 ? "+" : "−"}${fmtLitres(Math.abs(dl))})`;
  $("r-area").textContent = `${s.area_ha.toFixed(1)} ha`;
  const notes = [];
  if (s.residents_affected) notes.push(`${fmtInt(s.residents_affected)} residents live where the change is 0.1 °C or more.`);
  if (s.lake_storage_l) notes.push(`The lake can hold about ${fmtLitres(s.lake_storage_l)} of rain at ${1.5} m depth.`);
  if (s.max_cooling < 0) notes.push(`Strongest cooling: ${fmtT(s.max_cooling)}.`);
  if (s.max_warming > 0.05) notes.push(`Strongest warming: ${fmtT(s.max_warming)}.`);
  $("r-note").textContent = notes.join(" ");

  const ul = $("shape-list");
  ul.innerHTML = "";
  out.shapes.forEach((sh, i) => {
    const li = document.createElement("li");
    const id = state.shapes[i].id;
    li.innerHTML = `<span class="sw ${sh.type}"></span><span class="grow">${sh.label}, ${sh.area_ha.toFixed(1)} ha</span><span>${fmtT(sh.dT_inside)}</span><button title="Remove">×</button>`;
    li.querySelector("button").addEventListener("click", () => removeShape(id));
    li.addEventListener("mouseenter", () => state.shapes[i].layer.setStyle({ weight: 4 }));
    li.addEventListener("mouseleave", () => state.shapes[i].layer.setStyle({ weight: 2 }));
    ul.appendChild(li);
  });
}

// ------------------------------------------------------------------ explain
map.on("click", async (e) => {
  if (state.tool) return;
  const { lat, lng } = e.latlng;
  const res = await fetch(`api/explain?lat=${lat}&lon=${lng}`);
  const out = await res.json();
  if (!res.ok) return toast(out.detail || "No data here");
  const warm = out.reasons.filter((r) => r.effect > 0.05).slice(0, 3);
  const cool = out.reasons.filter((r) => r.effect < -0.05).slice(0, 2);
  const li = (r, cls) => `<li><span class="${cls}">${r.effect > 0 ? "+" : "−"}${Math.abs(r.effect).toFixed(1)} °C</span> ${r.factor}: ${r.detail}</li>`;
  const temp = out.observed != null ? `${out.observed.toFixed(1)} °C measured` : "no clear satellite reading";
  L.popup({ maxWidth: 300, ...popPad() }).setLatLng(e.latlng).setContent(`
    <div class="explain">
      <h3>${temp}</h3>
      <p>Model: ${out.predicted.toFixed(1)} °C, against a city average of ${out.city_average.toFixed(1)} °C.</p>
      ${warm.length ? `<p><b>Why it is hotter</b></p><ul>${warm.map((r) => li(r, "up")).join("")}</ul>` : ""}
      ${cool.length ? `<p style="margin-top:6px"><b>What keeps it cooler</b></p><ul>${cool.map((r) => li(r, "down")).join("")}</ul>` : ""}
    </div>`).openOn(map);
});

// ------------------------------------------------------------------ best spots
$("spots-btn").addEventListener("click", async () => {
  const btn = $("spots-btn");
  btn.disabled = true;
  btn.textContent = "Searching…";
  const b = map.getBounds();
  try {
    const res = await fetch(`api/best-spots?bbox=${b.getSouth()},${b.getWest()},${b.getNorth()},${b.getEast()}`);
    const out = await res.json();
    showSpots(out);
  } finally {
    btn.disabled = false;
    btn.textContent = "Suggest best spots in this view";
  }
});

function showSpots(out) {
  state.spotLayer.clearLayers();
  const ol = $("spot-list");
  ol.innerHTML = "";
  if (!out.spots.length) {
    ol.innerHTML = `<li class="muted">No open land here where a park would cool many residents. Zoom out or move the map.</li>`;
    return;
  }
  out.spots.forEach((s, i) => {
    const icon = L.divIcon({ className: "", html: `<div class="spot-icon">${i + 1}</div>`, iconSize: [22, 22] });
    const m = L.marker([s.lat, s.lon], { icon }).addTo(state.spotLayer);
    const text = `A ${out.park_area_ha} ha pocket park here: ${fmtT(s.dT_inside)} on site, ${fmtT(s.dT_zone)} on average across the park and 300 m around it, about ${fmtInt(s.residents)} residents cooled.`;
    m.bindPopup(`<div class="explain"><h3>Spot ${i + 1}</h3><p>${text}</p><button class="link" data-try="${i}">Add this park to my plan</button></div>`, popPad());
    m.on("popupopen", (e) => {
      e.popup.getElement().querySelector("[data-try]").addEventListener("click", () => {
        map.closePopup();
        tryPark(s, out.park_area_ha);
      });
    });
    const li = document.createElement("li");
    li.innerHTML = `<span class="badge">${i + 1}</span><span>${fmtT(s.dT_inside)} on site, ${fmtInt(s.residents)} residents cooled</span>`;
    li.addEventListener("click", () => { map.setView([s.lat, s.lon], 16); m.openPopup(); });
    ol.appendChild(li);
  });
}

function tryPark(s, areaHa) {
  const half = Math.sqrt(areaHa * 1e4) / 2;
  const dLat = half / 110850, dLon = half / (111320 * Math.cos((s.lat * Math.PI) / 180));
  const rect = L.rectangle([[s.lat - dLat, s.lon - dLon], [s.lat + dLat, s.lon + dLon]]);
  addShape("park", L.polygon(rect.getLatLngs()));
}

// ------------------------------------------------------------------ view controls
document.querySelectorAll("#view-mode button").forEach((b) =>
  b.addEventListener("click", () => {
    state.view = b.dataset.view;
    document.querySelectorAll("#view-mode button").forEach((x) => x.classList.toggle("on", x === b));
    render();
  }));
$("opacity").addEventListener("input", (e) => state.overlay && state.overlay.setOpacity(e.target.value / 100));

// ------------------------------------------------------------------ start
(async function init() {
  const meta = await (await fetch("api/meta")).json();
  state.meta = meta;
  [state.H, state.W] = meta.shape;
  canvas.width = state.W;
  canvas.height = state.H;
  const buf = await (await fetch("api/grid")).arrayBuffer();
  state.obs = new Int16Array(buf);
  state.delta = new Float32Array(state.H * state.W);
  const m = meta.metrics;
  $("model-badge").textContent = `Heat model: R² ${m.r2.toFixed(2)}, typical error ±${m.mae_c.toFixed(1)} °C on unseen ${m.block_km} km blocks, from ${fmtInt(m.n_cells)} Jaipur cells.`;
  $("sources").textContent = `Data: ${meta.scenes.length} Landsat 8/9 scenes (Apr to Jun ${[...new Set(meta.scenes.map((s) => s.date.slice(0, 4)))].sort().join(", ")}), ESA WorldCover 2021, Copernicus DEM. Residents: ${meta.population_source}. Base map © OpenStreetMap.`;
  const b = meta.bounds;
  map.fitBounds([[b.south, b.west], [b.north, b.east]], viewPad());
  render();
  loadSaved();
})();

// ------------------------------------------------------------------ compare scenarios A and B
state.saved = { A: null, B: null };
state.current = null;
const SAVE_KEY = "coolcity.saved.v1";

function loadSaved() {
  try {
    const s = JSON.parse(localStorage.getItem(SAVE_KEY) || "{}");
    state.saved.A = s.A || null;
    state.saved.B = s.B || null;
  } catch { /* ignore a broken save */ }
  renderCompare();
  updateExport();
}

function storeSaved() {
  try { localStorage.setItem(SAVE_KEY, JSON.stringify(state.saved)); } catch { /* storage full or off */ }
}

function resetSaveButtons() {
  ["A", "B"].forEach((k) => {
    const b = $(`save-${k}`);
    b.classList.remove("saved");
    b.textContent = `Save as Scenario ${k}`;
  });
}

["A", "B"].forEach((k) =>
  $(`save-${k}`).addEventListener("click", () => {
    if (!state.current) return;
    state.saved[k] = { ...JSON.parse(JSON.stringify(state.current)), savedAt: new Date().toISOString() };
    storeSaved();
    const b = $(`save-${k}`);
    b.classList.add("saved");
    b.textContent = `Saved as ${k}`;
    renderCompare();
    updateExport();
    toast(state.saved.A && state.saved.B ? "Both scenarios saved: see the comparison below" : `Saved as Scenario ${k}. Now try another design and save it as ${k === "A" ? "B" : "A"}.`, 3500);
  }));

const CMP_ROWS = [
  { label: "On the site", get: (s) => s.dT_inside, fmt: fmtT, better: "low" },
  { label: "Up to 300 m around", get: (s) => s.dT_around, fmt: fmtT, better: "low" },
  { label: "Area changed", get: (s) => s.area_ha, fmt: (v) => `${v.toFixed(1)} ha` },
  { label: "Residents in zone", get: (s) => s.residents_zone, fmt: fmtInt },
  { label: "Residents with 0.1 °C+ change", get: (s) => s.residents_affected, fmt: fmtInt, better: "high" },
  { label: "Storm runoff", get: (s) => s.runoff_change_pct, fmt: (v) => (v == null ? "–" : `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v).toFixed(0)}%`), better: "low" },
  { label: "Lake storage", get: (s) => s.lake_storage_l, fmt: (v) => (v ? fmtLitres(v) : "–"), better: "high", optional: true },
];

function bestOf(row, a, b) {
  if (!row.better || a == null || b == null || a === b) return null;
  return (row.better === "low" ? a < b : a > b) ? "A" : "B";
}

function renderCompare() {
  const { A, B } = state.saved;
  $("compare").hidden = !A && !B;
  const body = $("cmp-body");
  body.innerHTML = "";
  CMP_ROWS.forEach((row) => {
    const a = A ? row.get(A.summary) : null, b = B ? row.get(B.summary) : null;
    if (row.optional && !a && !b) return;
    const best = A && B ? bestOf(row, a, b) : null;
    const tr = document.createElement("tr");
    tr.innerHTML = `<td>${row.label}</td><td class="${best === "A" ? "best" : ""}">${A ? row.fmt(a) : "not saved"}</td><td class="${best === "B" ? "best" : ""}">${B ? row.fmt(b) : "not saved"}</td>`;
    body.appendChild(tr);
  });
  document.querySelectorAll("[data-open]").forEach((btn) => (btn.hidden = !state.saved[btn.dataset.open]));
  $("cmp-verdict").textContent = verdict();
}

function describe(sc) {
  return sc.parts.map((p) => `${p.label} ${p.area_ha.toFixed(1)} ha`).join(" + ");
}

function verdict() {
  const { A, B } = state.saved;
  if (!A || !B) return A || B ? "Save a second design to compare the two." : "";
  const a = A.summary, b = B.summary;
  const zoneA = a.dT_zone, zoneB = b.dT_zone;
  if (Math.abs(zoneA - zoneB) < 0.05) return "Both designs cool the area about the same.";
  const win = zoneA < zoneB ? "A" : "B", w = win === "A" ? a : b, l = win === "A" ? b : a;
  return `Scenario ${win} cools more: ${fmtT(w.dT_zone)} on average across the site and 300 m around it, against ${fmtT(l.dT_zone)}.`;
}

document.querySelectorAll("[data-open]").forEach((btn) =>
  btn.addEventListener("click", () => openSaved(btn.dataset.open)));

function openSaved(k) {
  const sc = state.saved[k];
  if (!sc) return;
  shapeGroup.clearLayers();
  state.shapes = sc.shapes.map((s) => {
    const layer = L.polygon(s.coords, TYPE_STYLE[s.type]);
    shapeGroup.addLayer(layer);
    return { id: state.nextId++, type: s.type, coords: s.coords, layer };
  });
  map.fitBounds(shapeGroup.getBounds().pad(1.5), viewPad());
  runScenario().then(() => {
    const b = $(`save-${k}`);
    b.classList.add("saved");
    b.textContent = `Showing ${k}`;
  });
}

$("cmp-clear").addEventListener("click", () => {
  state.saved = { A: null, B: null };
  storeSaved();
  resetSaveButtons();
  renderCompare();
  updateExport();
});

// ------------------------------------------------------------------ one-page PDF report
function updateExport() {
  $("export").hidden = !(state.current || state.saved.A || state.saved.B);
  const both = state.saved.A && state.saved.B;
  $("pdf-note").textContent = both
    ? "The report compares Scenario A and Scenario B: maps, numbers and the method."
    : "The report shows your current plan: maps, numbers and the method. Save two scenarios to compare them.";
}

function cellColor(o, d, view) {
  if (o === -32768) return [225, 225, 225];
  if (view === "temp") {
    const [lo, hi] = state.meta.lst_range;
    return ramp(TEMP_STOPS, (o / 10 + d - lo) / (hi - lo));
  }
  if (Math.abs(d) < 0.05) {
    // Unchanged: faint grey shading by temperature, so streets and open land stay readable.
    const [lo, hi] = state.meta.lst_range;
    const t = Math.max(0, Math.min(1, (o / 10 - lo) / (hi - lo)));
    const g = Math.round(248 - t * 75);
    return [g, g, g];
  }
  const f = Math.min(1, Math.abs(d) / CHANGE_MAX);
  return d < 0 ? [255 - f * 211, 255 - f * 132, 255 - f * 73] : [255 - f * 40, 255 - f * 207, 255 - f * 224];
}

function cellXY(lat, lon) {
  const b = state.meta.bounds;
  return [(lon - b.west) / state.meta.dx, (b.north - lat) / state.meta.dy];
}

// A square map of the area around the shapes, drawn from the grid itself (no web tiles needed).
function snapshot(shapes, delta, view, frame, sizePx = 720) {
  const { x0, y0, n } = frame;
  const small = document.createElement("canvas");
  small.width = n; small.height = n;
  const sctx = small.getContext("2d");
  const img = sctx.createImageData(n, n);
  for (let r = 0; r < n; r++) {
    for (let c = 0; c < n; c++) {
      const i = (y0 + r) * state.W + (x0 + c), j = (r * n + c) * 4;
      const rgb = cellColor(state.obs[i], delta[i], view);
      img.data[j] = rgb[0]; img.data[j + 1] = rgb[1]; img.data[j + 2] = rgb[2]; img.data[j + 3] = 255;
    }
  }
  sctx.putImageData(img, 0, 0);
  const big = document.createElement("canvas");
  big.width = sizePx; big.height = sizePx;
  const ctx = big.getContext("2d");
  ctx.imageSmoothingEnabled = false;
  ctx.drawImage(small, 0, 0, sizePx, sizePx);
  const k = sizePx / n;
  shapes.forEach((s) => {
    const path = () => {
      ctx.beginPath();
      s.coords.forEach(([la, lo], m) => {
        const [c, r] = cellXY(la, lo);
        m ? ctx.lineTo((c - x0) * k, (r - y0) * k) : ctx.moveTo((c - x0) * k, (r - y0) * k);
      });
      ctx.closePath();
    };
    path(); ctx.strokeStyle = "#ffffff"; ctx.lineWidth = 6; ctx.stroke();
    path(); ctx.strokeStyle = TYPE_STYLE[s.type].color; ctx.lineWidth = 3; ctx.setLineDash(s.type === "road" ? [10, 6] : []); ctx.stroke();
    ctx.setLineDash([]);
  });
  // Scale bar (500 m) and north arrow.
  const latMid = state.meta.bounds.north - (y0 + n / 2) * state.meta.dy;
  const cellM = state.meta.dx * 111320 * Math.cos((latMid * Math.PI) / 180);
  const barPx = (500 / cellM) * k;
  ctx.fillStyle = "rgba(255,255,255,0.85)";
  ctx.fillRect(12, sizePx - 46, barPx + 24, 34);
  ctx.fillStyle = "#1b2b2e";
  ctx.fillRect(24, sizePx - 22, barPx, 5);
  ctx.font = "bold 16px Arial";
  ctx.fillText("500 m", 24, sizePx - 28);
  ctx.fillStyle = "rgba(255,255,255,0.85)";
  ctx.fillRect(sizePx - 44, 12, 32, 44);
  ctx.fillStyle = "#1b2b2e";
  ctx.beginPath(); ctx.moveTo(sizePx - 28, 18); ctx.lineTo(sizePx - 37, 36); ctx.lineTo(sizePx - 19, 36); ctx.closePath(); ctx.fill();
  ctx.fillText("N", sizePx - 34, 52);
  return big.toDataURL("image/png");
}

// One frame (same square) for every map in the report, so A and B line up.
function frameFor(shapeSets) {
  let c0 = Infinity, c1 = -Infinity, r0 = Infinity, r1 = -Infinity;
  shapeSets.flat().forEach((s) => s.coords.forEach(([la, lo]) => {
    const [c, r] = cellXY(la, lo);
    c0 = Math.min(c0, c); c1 = Math.max(c1, c); r0 = Math.min(r0, r); r1 = Math.max(r1, r);
  }));
  const n = Math.min(state.W, state.H, Math.max(70, Math.round(Math.max(c1 - c0, r1 - r0) + 40)));
  const x0 = Math.max(0, Math.min(state.W - n, Math.round((c0 + c1) / 2 - n / 2)));
  const y0 = Math.max(0, Math.min(state.H - n, Math.round((r0 + r1) / 2 - n / 2)));
  return { x0, y0, n };
}

function legendImage(view) {
  const cv = document.createElement("canvas");
  cv.width = 400; cv.height = 16;
  const ctx = cv.getContext("2d");
  for (let x = 0; x < 400; x++) {
    const f = x / 399;
    const rgb = view === "temp" ? ramp(TEMP_STOPS, f) : cellColor(0, (f * 2 - 1) * CHANGE_MAX, "change");
    ctx.fillStyle = `rgb(${rgb[0]},${rgb[1]},${rgb[2]})`;
    ctx.fillRect(x, 0, 1, 16);
  }
  return cv.toDataURL("image/png");
}

async function deltaFor(shapes) {
  const out = await fetchScenario(shapes);
  const d = new Float32Array(state.H * state.W);
  out.cells.idx.forEach((v, i) => (d[v] = out.cells.dT[i]));
  return d;
}

const pdfText = (s) => String(s).replace(/\u2212/g, "-").replace(/\u2013/g, "-").replace(/\u2265/g, ">=").replace(/\u2026/g, "...");

async function buildReport() {
  const { jsPDF } = window.jspdf;
  const { A, B } = state.saved;
  let cols;
  if (A && B) cols = [{ name: "Scenario A", ...A }, { name: "Scenario B", ...B }];
  else if (state.current) cols = [{ name: "Current plan", ...state.current }];
  else if (A || B) cols = [{ name: A ? "Scenario A" : "Scenario B", ...(A || B) }];
  else throw new Error("Draw a change first.");

  const frame = frameFor(cols.map((c) => c.shapes));
  const km = (frame.n * state.meta.dx * 111320 * Math.cos((26.9 * Math.PI) / 180)) / 1000;
  let maps;
  if (cols.length === 2) {
    const [dA, dB] = await Promise.all([deltaFor(A.shapes), deltaFor(B.shapes)]);
    maps = [
      { img: snapshot(A.shapes, dA, "change", frame), cap: `Scenario A: ${describe(A)}`, view: "change" },
      { img: snapshot(B.shapes, dB, "change", frame), cap: `Scenario B: ${describe(B)}`, view: "change" },
    ];
  } else {
    const c = cols[0];
    const d = c === state.current || cols[0].name === "Current plan" ? state.delta : await deltaFor(c.shapes);
    maps = [
      { img: snapshot(c.shapes, d, "temp", frame), cap: "Surface temperature after the change", view: "temp" },
      { img: snapshot(c.shapes, d, "change", frame), cap: "Predicted change in surface temperature", view: "change" },
    ];
  }

  const doc = new jsPDF({ unit: "mm", format: "a4", compress: true });
  const ink = [27, 43, 46], muted = [91, 107, 110], teal = [31, 163, 154];
  const L0 = 15, R0 = 195;
  doc.setTextColor(...ink);
  doc.setFont("helvetica", "bold"); doc.setFontSize(18);
  doc.text(pdfText(cols.length === 2 ? "CoolCity AI: scenario comparison" : "CoolCity AI: scenario report"), L0, 19);
  doc.setFont("helvetica", "normal"); doc.setFontSize(9.5); doc.setTextColor(...muted);
  const date = new Date().toLocaleDateString("en-IN", { day: "numeric", month: "long", year: "numeric" });
  doc.text(pdfText(`Jaipur climate digital twin  |  Team Bug Bashers  |  ENIGMA 2.0, EN2-07  |  ${date}`), L0, 25.5);
  doc.setDrawColor(223, 231, 229); doc.setLineWidth(0.3); doc.line(L0, 29, R0, 29);

  // Maps
  const mw = 88, my = 34;
  maps.forEach((m, i) => {
    const x = L0 + i * (mw + 4);
    doc.addImage(m.img, "PNG", x, my, mw, mw, undefined, "FAST");
    doc.setDrawColor(200, 210, 208); doc.rect(x, my, mw, mw);
    doc.addImage(legendImage(m.view), "PNG", x, my + mw + 3, mw, 2.6, undefined, "FAST");
    doc.setFontSize(7.5); doc.setTextColor(...muted);
    const [lo, hi] = state.meta.lst_range;
    const ticks = m.view === "temp" ? [`${lo.toFixed(0)} °C`, `${((lo + hi) / 2).toFixed(0)} °C`, `${hi.toFixed(0)} °C`] : [`-${CHANGE_MAX} °C (cooler)`, "no change", `+${CHANGE_MAX} °C (hotter)`];
    doc.text(ticks[0], x, my + mw + 9);
    doc.text(ticks[1], x + mw / 2, my + mw + 9, { align: "center" });
    doc.text(ticks[2], x + mw, my + mw + 9, { align: "right" });
    doc.setFontSize(9); doc.setTextColor(...ink);
    doc.text(doc.splitTextToSize(pdfText(m.cap), mw), x, my + mw + 15);
  });
  doc.setFontSize(7.5); doc.setTextColor(...muted);
  doc.text(pdfText(`Each map shows ${km.toFixed(1)} km x ${km.toFixed(1)} km around the change, 30 m cells.${maps[0].view === "change" ? " Grey: unchanged (darker = hotter today)." : ""}`), L0, 152);

  // Results table
  let y = 162;
  doc.setFont("helvetica", "bold"); doc.setFontSize(12); doc.setTextColor(...ink);
  doc.text("Predicted effect", L0, y);
  y += 7;
  const colX = cols.length === 2 ? [150, R0] : [R0];
  doc.setFontSize(9); doc.setTextColor(...muted);
  cols.forEach((c, i) => doc.text(c.name, colX[i], y, { align: "right" }));
  y += 2;
  const rows = CMP_ROWS.filter((row) => !row.optional || cols.some((c) => row.get(c.summary)));
  rows.forEach((row) => {
    doc.setDrawColor(223, 231, 229); doc.line(L0, y, R0, y);
    y += 5.2;
    doc.setFont("helvetica", "normal"); doc.setTextColor(...muted);
    const label = row.label === "Storm runoff" ? `Storm runoff (${cols[0].summary.storm_mm} mm rain)` : row.label;
    doc.text(pdfText(label), L0, y);
    const vals = cols.map((c) => row.get(c.summary));
    const best = cols.length === 2 ? bestOf(row, vals[0], vals[1]) : null;
    vals.forEach((v, i) => {
      const isBest = best === (i === 0 ? "A" : "B");
      doc.setFont("helvetica", isBest ? "bold" : "normal");
      doc.setTextColor(...(isBest ? teal : ink));
      doc.text(pdfText(row.fmt(v)), colX[i], y, { align: "right" });
    });
    y += 1.8;
  });
  doc.setDrawColor(223, 231, 229); doc.line(L0, y, R0, y);
  y += 6;
  doc.setFont("helvetica", "bold"); doc.setFontSize(9.5); doc.setTextColor(...ink);
  const summaryLine = cols.length === 2 ? verdict() : `Changes: ${describe(cols[0])}.`;
  doc.text(doc.splitTextToSize(pdfText(summaryLine), R0 - L0), L0, y);
  y += 10;

  // Method
  const m = state.meta.metrics;
  const years = [...new Set(state.meta.scenes.map((s) => s.date.slice(0, 4)))].sort();
  doc.setFontSize(11); doc.text("Method and assumptions", L0, y);
  y += 5.5;
  doc.setFont("helvetica", "normal"); doc.setFontSize(8.3); doc.setTextColor(...muted);
  const method = [
    `Surface temperature: median of ${state.meta.scenes.length} cloud-free Landsat 8/9 scenes (April to June, ${years[0]} to ${years[years.length - 1]}) on a grid of ${fmtInt(m.n_cells)} cells of 30 m covering Jaipur.`,
    `Heat model: XGBoost on 30 features (vegetation, built-up and water indices, ESA WorldCover land-cover shares, their 90 m and 300 m neighbourhood averages, elevation, slope, distance to water). Accuracy on 3 km blocks it never saw: R² ${m.r2.toFixed(2)}, mean error ${m.mae_c.toFixed(1)} °C.`,
    "A drawn land type takes the typical surface values of real Jaipur cells of that type (a park means a watered park with dense trees). The change is the new prediction minus the current prediction.",
    `Runoff: SCS curve-number method (USDA TR-55, soil group B) for a ${cols[0].summary.storm_mm} mm storm; a new lake stores its own rain up to 1.5 m deep. Residents: ${state.meta.population_source}.`,
    "All temperatures are land-surface temperatures measured by satellite. Air temperature changes much less, typically a fraction of this. Results are model estimates for comparing designs, not measurements.",
  ];
  method.forEach((p) => {
    const lines = doc.splitTextToSize(pdfText(p), R0 - L0);
    doc.text(lines, L0, y);
    y += lines.length * 3.6 + 1.4;
  });

  doc.setFontSize(7.5);
  doc.text(doc.splitTextToSize(pdfText("CoolCity AI prototype by Team Bug Bashers (Harsh Saini, Devesh Sharma, Naveen Sharma). Data: USGS Landsat, ESA WorldCover, Copernicus DEM, Meta HRSL."), R0 - L0), L0, 286);
  return doc;
}

$("pdf-btn").addEventListener("click", async () => {
  const btn = $("pdf-btn");
  btn.disabled = true;
  btn.textContent = "Preparing the report…";
  try {
    const doc = await buildReport();
    const stamp = new Date().toISOString().slice(0, 10);
    doc.save(`CoolCity-AI-report-${stamp}.pdf`);
  } catch (e) {
    toast(e.message);
  } finally {
    btn.disabled = false;
    btn.textContent = "Download one-page PDF report";
  }
});

// ------------------------------------------------------------------ panel show / hide
$("panel-toggle").addEventListener("click", () => document.body.classList.toggle("panel-closed"));
