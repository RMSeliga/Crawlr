/* Crawlr frontend: plain JS + Leaflet, no build step. */
"use strict";

const KINDS = {
  bar: { label: "Bar", color: "#6c3fd1" },
  pub: { label: "Pub", color: "#b5651d" },
  cocktail_bar: { label: "Cocktail bar", color: "#d6336c" },
  wine_bar: { label: "Wine bar", color: "#8e1b3f" },
  sports_bar: { label: "Sports bar", color: "#1c7ed6" },
  beer_bar: { label: "Beer bar", color: "#e8a317" },
  brewery: { label: "Brewery", color: "#c08b0f" },
  nightclub: { label: "Nightclub", color: "#212529" },
  lounge: { label: "Lounge", color: "#5f3dc4" },
  dive_bar: { label: "Dive bar", color: "#495057" },
  lgbtq_bar: { label: "LGBTQ+ bar", color: "#e64980" },
};
const kindLabel = (k) => (KINDS[k] || { label: k || "Bar" }).label;
const kindColor = (k) => (KINDS[k] || { color: "#6c3fd1" }).color;

const LS_CRAWL = "crawlr.crawl";
const LS_CITY = "crawlr.city";
const LS_SHARE = "crawlr.share"; // {crawl_id, slug, edit_token} of the shared crawl being edited

const state = {
  city: null,
  bars: [],
  barsById: new Map(),
  crawl: { id: null, title: "", start_time: "20:00", stops: [] }, // stops: [{bar_id, bar, stay_min}]
  route: null, // {legs, geometry, total_walk_min, source}
  suggestions: [],
  previewIndex: null,
  serverStops: null, // bar ids of the shared crawl as last loaded or saved, to spot friends' changes
  share: null, // set once this crawl has a link for friends; saves then update it in place
};

// ------------------------------------------------------------------ utils
const $ = (sel) => document.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const toMin = (hhmm) => { const [h, m] = hhmm.split(":").map(Number); return h * 60 + m; };
const toHHMM = (min) => { const t = ((Math.round(min) % 1440) + 1440) % 1440; return `${String(Math.floor(t / 60)).padStart(2, "0")}:${String(t % 60).padStart(2, "0")}`; };
const fmtDist = (m) => (m >= 1000 ? `${(m / 1000).toFixed(1)} km` : `${Math.round(m / 10) * 10} m`);

function haversine(aLat, aLon, bLat, bLon) {
  const R = 6371000, r = Math.PI / 180;
  const dLat = (bLat - aLat) * r, dLon = (bLon - aLon) * r;
  const a = Math.sin(dLat / 2) ** 2 + Math.cos(aLat * r) * Math.cos(bLat * r) * Math.sin(dLon / 2) ** 2;
  return 2 * R * Math.asin(Math.sqrt(a));
}

async function api(path, opts = {}) {
  const res = await fetch(path, {
    ...opts,
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  if (!res.ok) {
    let msg = res.statusText;
    try { msg = (await res.json()).detail || msg; } catch (_) {}
    throw new Error(msg);
  }
  return res.json();
}

function setStatus(msg, kind = "info") {
  const el = $("#status");
  if (!msg) { el.hidden = true; return; }
  el.hidden = false;
  el.textContent = msg;
  el.className = "status" + (kind === "error" ? " error" : "");
}

// ------------------------------------------------------------------ map
const map = L.map("map", { zoomControl: true, preferCanvas: true }).setView([43.6535, -79.3839], 13);
L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
  maxZoom: 19,
  attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors · bars: <a href="https://overturemaps.org">Overture Maps</a>',
}).addTo(map);
const barLayer = L.layerGroup().addTo(map);
const crawlLayer = L.layerGroup().addTo(map);
const previewLayer = L.layerGroup().addTo(map);
const canvas = L.canvas({ padding: 0.5 });

function barPopup(bar) {
  const inCrawl = state.crawl.stops.some((s) => s.bar_id === bar.id);
  const div = document.createElement("div");
  div.innerHTML = `
    <div class="popup-name">${esc(bar.name)}</div>
    <div class="popup-meta">${esc(kindLabel(bar.kind))}${bar.address ? " · " + esc(bar.address) : ""}</div>
    ${bar.website ? `<div><a href="${esc(bar.website)}" target="_blank" rel="noopener">Website</a></div>` : ""}
    <button class="primary" ${inCrawl ? "disabled" : ""}>${inCrawl ? "In your crawl" : "Add to crawl"}</button>`;
  div.querySelector("button").addEventListener("click", () => { addStop(bar); map.closePopup(); });
  return div;
}

function drawBars() {
  barLayer.clearLayers();
  for (const bar of state.bars) {
    L.circleMarker([bar.lat, bar.lon], {
      renderer: canvas, radius: 5, weight: 1, color: "#fff", fillColor: kindColor(bar.kind), fillOpacity: 0.85,
    }).bindPopup(() => barPopup(bar)).addTo(barLayer);
  }
}

function numberedIcon(n, extra = "") {
  return L.divIcon({ className: "", html: `<div class="stop-marker ${extra}" style="width:26px;height:26px">${n}</div>`, iconSize: [26, 26], iconAnchor: [13, 13] });
}

function drawCrawl() {
  crawlLayer.clearLayers();
  const stops = state.crawl.stops;
  stops.forEach((s, i) => {
    L.marker([s.bar.lat, s.bar.lon], { icon: numberedIcon(i + 1), zIndexOffset: 1000 })
      .bindPopup(() => `<div class="popup-name">${i + 1}. ${esc(s.bar.name)}</div><div class="popup-meta">${esc(kindLabel(s.bar.kind))}</div>`)
      .addTo(crawlLayer);
  });
  const line = state.route?.geometry?.length > 1 ? state.route.geometry : stops.map((s) => [s.bar.lat, s.bar.lon]);
  if (line.length > 1) {
    L.polyline(line, { color: "#6c3fd1", weight: 5, opacity: 0.8, dashArray: state.route?.source === "osrm" ? null : "6 8" }).addTo(crawlLayer);
  }
}

function fitTo(points) {
  if (points.length === 1) map.setView(points[0], Math.max(map.getZoom(), 16));
  else if (points.length > 1) map.fitBounds(L.latLngBounds(points), { padding: [40, 40], maxZoom: 17 });
}

// ------------------------------------------------------------------ city
async function loadCity(query) {
  setStatus(`Finding bars in ${query}… the first load of a city pulls open map data and can take up to a minute.`);
  $("#city-form button").disabled = true;
  try {
    const city = await api("/api/cities/load", { method: "POST", body: { query } });
    await useCity(city);
    setStatus(`${city.name}: ${city.bar_count.toLocaleString()} bars loaded.`);
    setTimeout(() => setStatus(null), 4000);
  } catch (e) {
    setStatus(`Could not load ${query}: ${e.message}`, "error");
  } finally {
    $("#city-form button").disabled = false;
  }
}

async function useCity(city) {
  state.city = city;
  localStorage.setItem(LS_CITY, city.id);
  $("#city-input").value = city.name;
  state.bars = await api(`/api/cities/${encodeURIComponent(city.id)}/bars`);
  state.barsById = new Map(state.bars.map((b) => [b.id, b]));
  drawBars();
  if (!state.crawl.stops.length) map.setView([city.center_lat, city.center_lon], 14);
  renderResults();
  renderKindChips();
}

// ------------------------------------------------------------------ crawl editing
function addStop(bar) {
  if (state.crawl.stops.some((s) => s.bar_id === bar.id)) return;
  state.crawl.stops.push({ bar_id: bar.id, bar, stay_min: 45 });
  state.crawl.id = null; // edited: a new save gets a new link
  crawlChanged();
}

function moveStop(i, delta) {
  const stops = state.crawl.stops, j = i + delta;
  if (j < 0 || j >= stops.length) return;
  [stops[i], stops[j]] = [stops[j], stops[i]];
  state.crawl.id = null;
  crawlChanged();
}

function removeStop(i) {
  state.crawl.stops.splice(i, 1);
  state.crawl.id = null;
  crawlChanged();
}

let routeSeq = 0;
async function crawlChanged({ fit = false } = {}) {
  persistCrawl();
  const stops = state.crawl.stops;
  state.route = null;
  renderStops();
  drawCrawl();
  renderResults();
  if (fit) fitTo(stops.map((s) => [s.bar.lat, s.bar.lon]));
  if (stops.length < 2) return;
  const seq = ++routeSeq;
  try {
    const route = await api("/api/route", { method: "POST", body: { points: stops.map((s) => [s.bar.lat, s.bar.lon]) } });
    if (seq !== routeSeq) return; // a newer edit superseded this one
    state.route = route;
    renderStops();
    drawCrawl();
  } catch (e) {
    console.warn("route failed", e);
  }
}

/** Arrive/leave times from the start time, stays and walking legs. */
function schedule() {
  let t = toMin(state.crawl.start_time || "20:00");
  return state.crawl.stops.map((s, i) => {
    const leg = i > 0 ? state.route?.legs?.[i - 1] : null;
    if (i > 0) t += Math.ceil(leg ? leg.walk_min : estimateWalk(state.crawl.stops[i - 1].bar, s.bar));
    const arrive = t;
    t += s.stay_min;
    return { arrive: toHHMM(arrive), leave: toHHMM(t), leg };
  });
}
const estimateWalk = (a, b) => (haversine(a.lat, a.lon, b.lat, b.lon) * 1.3) / 80;

function renderStops() {
  const ol = $("#stops");
  const stops = state.crawl.stops;
  const times = schedule();
  const maxWalk = Number($("#suggest-form").max_walk_min.value) || Infinity;
  ol.innerHTML = "";
  stops.forEach((s, i) => {
    if (i > 0) {
      const leg = times[i].leg;
      const est = leg ? leg.walk_min : estimateWalk(stops[i - 1].bar, s.bar);
      const dist = leg ? leg.distance_m : haversine(stops[i - 1].bar.lat, stops[i - 1].bar.lon, s.bar.lat, s.bar.lon) * 1.3;
      const li = document.createElement("li");
      li.className = "leg" + (est > maxWalk ? " too-long" : "");
      li.textContent = `🚶 ${Math.max(1, Math.round(est))} min · ${fmtDist(dist)}${leg ? "" : " (estimate)"}`;
      ol.appendChild(li);
    }
    const li = document.createElement("li");
    li.className = "stop";
    li.innerHTML = `
      <div class="num">${i + 1}</div>
      <div>
        <div class="name">${esc(s.bar.name)}</div>
        <div class="meta">${esc(kindLabel(s.bar.kind))} · ${times[i].arrive}–${times[i].leave}</div>
        <div class="meta stay">Stay <input type="number" min="5" max="300" step="5" value="${s.stay_min}" aria-label="Minutes at ${esc(s.bar.name)}"> min</div>
      </div>
      <div class="btns">
        <button title="Move up" aria-label="Move up" ${i === 0 ? "disabled" : ""}>↑</button>
        <button title="Move down" aria-label="Move down" ${i === stops.length - 1 ? "disabled" : ""}>↓</button>
        <button class="rm" title="Remove" aria-label="Remove">✕</button>
      </div>`;
    const [up, down, rm] = li.querySelectorAll("button");
    up.onclick = () => moveStop(i, -1);
    down.onclick = () => moveStop(i, 1);
    rm.onclick = () => removeStop(i);
    li.querySelector(".name").onclick = () => map.setView([s.bar.lat, s.bar.lon], 17);
    li.querySelector("input").onchange = (ev) => {
      s.stay_min = Math.max(5, Number(ev.target.value) || 45);
      state.crawl.id = null;
      persistCrawl();
      renderStops();
    };
    ol.appendChild(li);
  });

  $("#stops-empty").hidden = stops.length > 0;
  const totals = $("#totals");
  if (stops.length) {
    const walk = stops.slice(1).reduce((sum, s, i) => sum + (state.route?.legs?.[i]?.walk_min ?? estimateWalk(stops[i].bar, s.bar)), 0);
    totals.hidden = false;
    totals.innerHTML = `<b>${stops.length}</b> stop${stops.length > 1 ? "s" : ""} · about <b>${Math.round(walk)} min</b> walking · ${esc(state.crawl.start_time)} to <b>${times[times.length - 1].leave}</b>`
      + (stops.length > 1 && !state.route ? ' <span class="muted">(routing…)</span>' : "")
      + (state.route?.source === "estimate" ? ' <span class="muted">(walking times estimated; routing service unreachable)</span>' : "");
  } else {
    totals.hidden = true;
  }
  $("#save-btn").disabled = stops.length === 0;
}

function persistCrawl() {
  const { id, title, start_time, stops } = state.crawl;
  localStorage.setItem(LS_CRAWL, JSON.stringify({ id, title, start_time, stops, city: state.city?.id }));
}

/** Convert to the API's Crawl shape (with arrive/leave times). */
function crawlForApi() {
  const times = schedule();
  const stops = state.crawl.stops;
  return {
    id: state.crawl.id,
    title: state.crawl.title || "My bar crawl",
    city: state.city?.id ?? null,
    start_time: state.crawl.start_time,
    total_walk_min: state.route?.total_walk_min ?? null,
    stops: stops.map((s, i) => ({
      bar_id: s.bar_id,
      bar: s.bar,
      arrive_at: times[i].arrive,
      leave_at: times[i].leave,
      walk_min_from_prev: i ? (times[i].leg?.walk_min ?? Math.round(estimateWalk(stops[i - 1].bar, s.bar) * 10) / 10) : null,
    })),
  };
}

/** From the API's Crawl/Suggestion stop shape back to builder stops. */
function stopsFromApi(apiStops) {
  return apiStops.map((s) => ({
    bar_id: s.bar_id,
    bar: s.bar || state.barsById.get(s.bar_id),
    stay_min: s.arrive_at && s.leave_at ? ((toMin(s.leave_at) - toMin(s.arrive_at) + 1440) % 1440) || 45 : 45,
  })).filter((s) => s.bar);
}

function setShare(share) {
  state.share = share;
  if (share) {
    localStorage.setItem(LS_SHARE, JSON.stringify(share));
    localStorage.setItem(`crawlr.edit.${share.slug}`, share.edit_token); // lets the shared page show organiser tools
  } else {
    localStorage.removeItem(LS_SHARE);
    state.serverStops = null;
  }
  renderShareControls();
}

function renderShareControls() {
  $("#save-btn").textContent = state.share ? "Save changes" : "Save & share";
  $("#voting-wrap").hidden = !!state.share;
}

/** Save the crawl. The first save creates a link for friends; later saves update that same link. */
async function saveCrawl() {
  try {
    const body = crawlForApi();
    let share = state.share;
    if (share) {
      const latest = await api(`/api/crawls/${encodeURIComponent(share.crawl_id)}`);
      const ids = (stops) => stops.map((s) => s.bar_id).join(",");
      if (state.serverStops != null && ids(latest.stops) !== state.serverStops
          && !confirm("Friends' votes changed this crawl's stops since you opened it. Save your version over theirs?")) return;
      await api(`/api/crawls/${encodeURIComponent(share.crawl_id)}`, {
        method: "PUT", body: { ...body, id: share.crawl_id }, headers: { "X-Edit-Token": share.edit_token },
      });
    } else {
      const saved = await api("/api/crawls", { method: "POST", body });
      const info = await api(`/api/crawls/${encodeURIComponent(saved.id)}/share`, {
        method: "POST", body: { voting_mode: $("#voting-mode").value },
      });
      share = { crawl_id: saved.id, slug: info.slug, edit_token: info.edit_token };
      setShare(share);
    }
    state.crawl.id = share.crawl_id;
    state.serverStops = body.stops.map((s) => s.bar_id).join(",");
    persistCrawl();
    showShareBox(share);
  } catch (e) {
    if (state.share && /organiser|exist/i.test(e.message)) {
      setShare(null); // the link was turned off or isn't ours: the next save makes a new one
      setStatus("That crawl's link was turned off, so it couldn't be updated. Press Save again for a new link.", "error");
    } else {
      setStatus(`Could not save: ${e.message}`, "error");
    }
  }
}

function showShareBox(share) {
  const url = `${location.origin}/c/${encodeURIComponent(share.slug)}`;
  const organiserUrl = `${url}?edit=${encodeURIComponent(share.edit_token)}`;
  const box = $("#share");
  box.hidden = false;
  box.innerHTML = `
    <div><b>Saved.</b> Link for friends (no account needed):</div>
    <div class="share-link"><a href="${esc(url)}" target="_blank" rel="noopener">${esc(url)}</a></div>
    <div class="row"><button class="primary" id="share-send">Send to friends</button><a class="ghost-link" href="${esc(url)}" target="_blank" rel="noopener">Open RSVP page</a></div>
    <details class="muted"><summary>Organiser link for your other devices (keep it private)</summary><div class="share-link">${esc(organiserUrl)}</div></details>
    ${location.hostname === "localhost" || location.hostname === "127.0.0.1" ? '<div class="muted">This app is running on this computer, so friends can only open the link once Crawlr is hosted online.</div>' : ""}`;
  box.querySelector("#share-send").onclick = async () => {
    if (navigator.share) { try { await navigator.share({ title: state.crawl.title || "Bar crawl", url }); return; } catch (_) {} }
    try { await navigator.clipboard.writeText(url); setStatus("Link copied."); setTimeout(() => setStatus(null), 3000); }
    catch (_) { prompt("Copy this link:", url); }
  };
}

// ------------------------------------------------------------------ bar search
function renderResults() {
  const ul = $("#bar-results");
  const q = $("#bar-search").value.trim().toLowerCase();
  if (!state.bars.length) { ul.innerHTML = '<li class="muted">Load a city first.</li>'; return; }
  const c = map.getCenter();
  let list = state.bars;
  if (q) list = list.filter((b) => b.name.toLowerCase().includes(q) || (b.address || "").toLowerCase().includes(q));
  const ranked = list
    .map((b) => ({ b, d: haversine(c.lat, c.lng, b.lat, b.lon) }))
    .sort((x, y) => x.d - y.d)
    .slice(0, 30);
  const inCrawl = new Set(state.crawl.stops.map((s) => s.bar_id));
  ul.innerHTML = "";
  if (!ranked.length) { ul.innerHTML = '<li class="muted">No bars match.</li>'; return; }
  for (const { b, d } of ranked) {
    const li = document.createElement("li");
    li.innerHTML = `
      <span class="dot" style="background:${kindColor(b.kind)}"></span>
      <div class="info">
        <div class="name">${esc(b.name)}</div>
        <div class="meta">${esc(kindLabel(b.kind))} · ${fmtDist(d)} from map centre${b.address ? " · " + esc(b.address) : ""}</div>
      </div>
      <button ${inCrawl.has(b.id) ? "disabled" : ""}>${inCrawl.has(b.id) ? "Added" : "+ Add"}</button>`;
    li.querySelector("button").onclick = () => addStop(b);
    li.querySelector(".info").onclick = () => { map.setView([b.lat, b.lon], 17); };
    ul.appendChild(li);
  }
}

// ------------------------------------------------------------------ suggestions
function renderKindChips() {
  const present = new Set(state.bars.map((b) => b.kind));
  const box = $("#kind-chips");
  const ticked = new Set([...box.querySelectorAll("input:checked")].map((i) => i.value));
  box.innerHTML = "";
  for (const k of Object.keys(KINDS).filter((k) => present.has(k))) {
    const label = document.createElement("label");
    label.className = "chip" + (ticked.has(k) ? " on" : "");
    label.innerHTML = `<input type="checkbox" value="${k}" ${ticked.has(k) ? "checked" : ""}><span class="dot" style="background:${kindColor(k)}"></span>${esc(kindLabel(k))}`;
    label.querySelector("input").onchange = (e) => label.classList.toggle("on", e.target.checked);
    box.appendChild(label);
  }
}

async function runSuggest(ev) {
  ev.preventDefault();
  if (!state.city) { setStatus("Load a city first.", "error"); return; }
  const f = ev.target;
  const c = map.getCenter();
  const prefs = {
    stops: Number(f.stops.value),
    max_walk_min: Number(f.max_walk_min.value),
    max_total_walk_min: f.max_total_walk_min.value ? Number(f.max_total_walk_min.value) : null,
    start_time: f.start_time.value || "20:00",
    minutes_per_stop: Number(f.minutes_per_stop.value),
    kinds: [...f.querySelectorAll("#kind-chips input:checked")].map((i) => i.value),
  };
  if (!prefs.kinds.length) prefs.kinds = null;
  if (f.near_center.checked) { prefs.start_lat = c.lat; prefs.start_lon = c.lng; }
  const out = $("#suggestions");
  out.innerHTML = '<p class="muted">Finding crawls…</p>';
  try {
    state.suggestions = await api("/api/suggest", { method: "POST", body: { city_id: state.city.id, prefs } });
  } catch (e) {
    out.innerHTML = `<p class="status error">${esc(e.message)}</p>`;
    return;
  }
  state.previewIndex = null;
  previewLayer.clearLayers();
  renderSuggestions();
  if (state.suggestions.length) previewSuggestion(0);
}

function renderSuggestions() {
  const out = $("#suggestions");
  if (!state.suggestions.length) {
    out.innerHTML = '<p class="muted">No crawl fits those limits here. Try a longer max walk, fewer bars, more kinds, or move the map.</p>';
    return;
  }
  out.innerHTML = "";
  state.suggestions.forEach((sug, i) => {
    const card = document.createElement("div");
    card.className = "card" + (state.previewIndex === i ? " previewing" : "");
    card.innerHTML = `
      <h4>Option ${i + 1}</h4>
      <ol>${sug.stops.map((s) => `<li><b>${esc(s.bar.name)}</b> <span class="muted">${esc(kindLabel(s.bar.kind))} · ${s.arrive_at}${s.walk_min_from_prev != null ? ` · 🚶 ~${Math.max(1, Math.round(s.walk_min_from_prev))} min` : ""}</span></li>`).join("")}</ol>
      <ul class="reasons">${sug.reasons.map((r) => `<li>${esc(r)}</li>`).join("")}</ul>
      <div class="row"><button class="ghost">Show on map</button><button class="primary">Use this crawl</button></div>`;
    const [show, use] = card.querySelectorAll("button");
    show.onclick = () => previewSuggestion(i);
    use.onclick = () => useSuggestion(i);
    out.appendChild(card);
  });
}

function previewSuggestion(i) {
  state.previewIndex = i;
  previewLayer.clearLayers();
  const pts = state.suggestions[i].stops.map((s) => [s.bar.lat, s.bar.lon]);
  pts.forEach((p, n) => L.marker(p, { icon: numberedIcon(n + 1, "preview"), zIndexOffset: 2000 }).addTo(previewLayer));
  L.polyline(pts, { color: "#f2a93b", weight: 4, dashArray: "6 8" }).addTo(previewLayer);
  fitTo(pts);
  renderSuggestions();
}

function useSuggestion(i) {
  const sug = state.suggestions[i];
  if (state.crawl.stops.length && !confirm("Replace the stops in your current crawl with this suggestion?")) return;
  state.crawl = { id: null, title: state.crawl.title, start_time: sug.stops[0]?.arrive_at || "20:00", stops: stopsFromApi(sug.stops) };
  $("#start-time").value = state.crawl.start_time;
  previewLayer.clearLayers();
  state.previewIndex = null;
  switchTab("build");
  crawlChanged({ fit: true });
}

// ------------------------------------------------------------------ tabs + wiring
function switchTab(name) {
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === name));
  $("#tab-build").hidden = name !== "build";
  $("#tab-suggest").hidden = name !== "suggest";
  if (name === "build") previewLayer.clearLayers();
  else if (state.previewIndex != null) previewSuggestion(state.previewIndex);
}

document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => switchTab(t.dataset.tab)));
$("#city-form").addEventListener("submit", (e) => { e.preventDefault(); const q = $("#city-input").value.trim(); if (q) loadCity(q); });
$("#bar-search").addEventListener("input", renderResults);
map.on("moveend", () => { if (!$("#tab-build").hidden) renderResults(); });
$("#crawl-title").addEventListener("input", (e) => { state.crawl.title = e.target.value; state.crawl.id = null; persistCrawl(); });
$("#start-time").addEventListener("change", (e) => { state.crawl.start_time = e.target.value || "20:00"; state.crawl.id = null; persistCrawl(); renderStops(); });
$("#save-btn").addEventListener("click", saveCrawl);
$("#clear-btn").addEventListener("click", () => {
  if (state.crawl.stops.length && !confirm("Remove all stops?")) return;
  state.crawl = { id: null, title: "", start_time: state.crawl.start_time, stops: [] };
  $("#crawl-title").value = "";
  $("#share").hidden = true;
  setShare(null); // a cleared crawl is a new crawl with its own link
  crawlChanged();
});
$("#suggest-form").addEventListener("submit", runSuggest);
$("#suggest-form").max_walk_min.addEventListener("change", renderStops);

// ------------------------------------------------------------------ startup
async function init() {
  // 1) A shared/saved crawl in the URL wins.
  const crawlId = new URLSearchParams(location.search).get("crawl");
  let saved = null;
  if (crawlId) {
    try { saved = await api(`/api/crawls/${encodeURIComponent(crawlId)}`); }
    catch (e) { setStatus(`Could not open that crawl: ${e.message}`, "error"); }
  }
  let share = null;
  try { share = JSON.parse(localStorage.getItem(LS_SHARE) || "null"); } catch (_) {}
  if (crawlId) {
    // Opened from a shared page's "Edit in builder": edit that crawl in place if we organise it.
    const slug = new URLSearchParams(location.search).get("share");
    const token = slug && localStorage.getItem(`crawlr.edit.${slug}`);
    if (token) share = { crawl_id: crawlId, slug, edit_token: token };
    else if (share?.crawl_id !== crawlId) share = null; // someone else's crawl: saving makes your own copy
  }
  state.share = share;
  if (share && !saved) {
    // A shared crawl can change through friends' votes: start from the server's copy.
    try { saved = await api(`/api/crawls/${encodeURIComponent(share.crawl_id)}`); } catch (_) {}
  }
  if (share && saved?.id === share.crawl_id) state.serverStops = (saved.stops || []).map((s) => s.bar_id).join(",");
  if (!saved) {
    try { saved = JSON.parse(localStorage.getItem(LS_CRAWL) || "null"); } catch (_) {}
  }

  // 2) Pick the city: the crawl's, else the last used, else Toronto.
  let cities = [];
  try { cities = await api("/api/cities"); } catch (_) {}
  const wanted = saved?.city || localStorage.getItem(LS_CITY);
  const city = cities.find((c) => c.id === wanted) || cities[0];
  if (city) await useCity(city);
  else $("#city-input").value = "Toronto";

  if (saved) {
    state.crawl = {
      id: saved.id || null,
      title: saved.title || "",
      start_time: saved.start_time || "20:00",
      stops: saved.stops?.[0]?.stay_min != null ? saved.stops.filter((s) => s.bar) : stopsFromApi(saved.stops || []),
    };
    $("#crawl-title").value = state.crawl.title;
    $("#start-time").value = state.crawl.start_time;
  }
  renderResults();
  renderShareControls();
  if (state.share) setShare(state.share);
  crawlChanged({ fit: state.crawl.stops.length > 0 });
  if (!city) setStatus('Type a city and press Load to get started (try "Toronto").');
}

init();
