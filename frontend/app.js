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
const LS_STAY = "crawlr.stayDefault";
const DEFAULT_STAY = 30;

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
  endPick: null, // {kind, label, lat, lon} chosen under "Plan end destination"
  wherePick: null, // {label, lat, lon} typed under "Where should the crawl be?"
  swap: null, // {index, options, kinds:Set}
};

/** Minutes at a new stop: the "default minutes at each bar" advanced setting. */
const defaultStay = () => Number($("#suggest-form")?.minutes_per_stop.value) || DEFAULT_STAY;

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
const swapLayer = L.layerGroup().addTo(map);
const canvas = L.canvas({ padding: 0.5 });

/** A crawl exists once one was planned (or opened); bars can then be added to it by hand. */
const hasCrawl = () => state.crawl.stops.length > 0 || !!state.share;

function barPopup(bar) {
  const inCrawl = state.crawl.stops.some((s) => s.bar_id === bar.id);
  const div = document.createElement("div");
  div.innerHTML = `
    <div class="popup-name">${esc(bar.name)}</div>
    <div class="popup-meta">${esc(kindLabel(bar.kind))}${bar.address ? " · " + esc(bar.address) : ""}</div>
    ${bar.website ? `<div><a href="${esc(bar.website)}" target="_blank" rel="noopener">Website</a></div>` : ""}
    ${hasCrawl() ? `<button class="primary" ${inCrawl ? "disabled" : ""}>${inCrawl ? "In your crawl" : "Add to your crawl"}</button>` : ""}`;
  div.querySelector("button")?.addEventListener("click", () => { addStop(bar); map.closePopup(); });
  return div;
}

function drawBars() {
  barLayer.clearLayers();
  for (const bar of state.bars) {
    L.circleMarker([bar.lat, bar.lon], {
      renderer: canvas, radius: 5, weight: 1, color: "#111", fillColor: kindColor(bar.kind), fillOpacity: 0.85,
    }).bindPopup(() => barPopup(bar)).addTo(barLayer);
  }
}

function numberedIcon(n, extra = "") {
  return L.divIcon({ className: "", html: `<div class="stop-marker ${extra}" style="width:26px;height:26px">${n}</div>`, iconSize: [26, 26], iconAnchor: [13, 13] });
}

function endIcon() {
  return L.divIcon({ className: "", html: '<div class="end-marker">🏁</div>', iconSize: [22, 22], iconAnchor: [4, 20] });
}

function drawCrawl() {
  crawlLayer.clearLayers();
  const stops = state.crawl.stops;
  stops.forEach((s, i) => {
    L.marker([s.bar.lat, s.bar.lon], { icon: numberedIcon(i + 1), zIndexOffset: 1000 })
      .bindPopup(() => `<div class="popup-name">${i + 1}. ${esc(s.bar.name)}</div><div class="popup-meta">${esc(kindLabel(s.bar.kind))}</div>`)
      .addTo(crawlLayer);
  });
  const end = state.crawl.end_leg;
  if (end && stops.length) {
    const last = stops[stops.length - 1].bar;
    L.marker([end.lat, end.lon], { icon: endIcon() }).bindPopup(esc(end.name)).addTo(crawlLayer);
    L.polyline([[last.lat, last.lon], [end.lat, end.lon]], { color: "#111111", weight: 3, opacity: 0.6, dashArray: "2 8" }).addTo(crawlLayer);
  }
  const line = state.route?.geometry?.length > 1 ? state.route.geometry : stops.map((s) => [s.bar.lat, s.bar.lon]);
  if (line.length > 1) {
    L.polyline(line, { color: "#111111", weight: 4, opacity: 0.9, dashArray: state.route?.source === "osrm" ? null : "6 8" }).addTo(crawlLayer);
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
  state.crawl.stops.push({ bar_id: bar.id, bar, stay_min: defaultStay() });
  state.crawl.id = null; // edited: a new save gets a new link
  crawlChanged();
}

function moveStop(i, delta) {
  const stops = state.crawl.stops, j = i + delta;
  if (j < 0 || j >= stops.length) return;
  [stops[i], stops[j]] = [stops[j], stops[i]];
  closeSwap();
  state.crawl.id = null;
  crawlChanged();
}

function removeStop(i) {
  closeSwap();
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
        <button class="swap" title="Find a bar to swap in" aria-label="Find a swap">Swap</button>
        <button title="Move up" aria-label="Move up" ${i === 0 ? "disabled" : ""}>↑</button>
        <button title="Move down" aria-label="Move down" ${i === stops.length - 1 ? "disabled" : ""}>↓</button>
        <button class="rm" title="Remove" aria-label="Remove">✕</button>
      </div>`;
    const [swapBtn, up, down, rm] = li.querySelectorAll("button");
    swapBtn.onclick = () => openSwap(i);
    if (state.swap?.index === i) li.classList.add("swapping");
    up.onclick = () => moveStop(i, -1);
    down.onclick = () => moveStop(i, 1);
    rm.onclick = () => removeStop(i);
    li.querySelector(".name").onclick = () => map.setView([s.bar.lat, s.bar.lon], 17);
    li.querySelector("input").onchange = (ev) => {
      s.stay_min = Math.max(5, Number(ev.target.value) || defaultStay());
      state.crawl.id = null;
      persistCrawl();
      renderStops();
    };
    ol.appendChild(li);
  });

  $("#no-crawl").hidden = hasCrawl();
  $("#crawl-editor").hidden = !hasCrawl();
  $("#crawl-tab").textContent = stops.length ? `Your crawl (${stops.length})` : "Your crawl";
  $("#stops-empty").hidden = stops.length > 0;
  const totals = $("#totals");
  if (stops.length) {
    const walk = stops.slice(1).reduce((sum, s, i) => sum + (state.route?.legs?.[i]?.walk_min ?? estimateWalk(stops[i].bar, s.bar)), 0);
    totals.hidden = false;
    totals.innerHTML = `<b>${stops.length}</b> stop${stops.length > 1 ? "s" : ""} · about <b>${Math.round(walk)} min</b> walking · ${esc(state.crawl.start_time)} to <b>${times[times.length - 1].leave}</b>`
      + (stops.length > 1 && !state.route ? ' <span class="muted">(routing…)</span>' : "")
      + (state.route?.source === "estimate" ? ' <span class="muted">(walking times estimated; routing service unreachable)</span>' : "")
      + (state.crawl.end_leg ? `<div class="end-leg">Then about ${Math.max(1, Math.round(state.crawl.end_leg.walk_min))} min walk to ${esc(state.crawl.end_leg.name)}</div>` : "");
  } else {
    totals.hidden = true;
  }
  $("#save-btn").disabled = stops.length === 0;
}

function persistCrawl() {
  const { id, title, start_time, stops, end_leg } = state.crawl;
  localStorage.setItem(LS_CRAWL, JSON.stringify({ id, title, start_time, stops, end_leg, city: state.city?.id }));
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
    stay_min: s.arrive_at && s.leave_at ? ((toMin(s.leave_at) - toMin(s.arrive_at) + 1440) % 1440) || defaultStay() : defaultStay(),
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

const VOTING_LABELS = {
  suggestion: "you decide; friends' votes are advice",
  democratic: "the group decides by majority vote",
};
const chosenVotingMode = () => $("#suggest-form").querySelector("input[name=voting_mode]:checked")?.value || "suggestion";

function renderShareControls() {
  $("#save-btn").textContent = state.share ? "Save changes" : "Save & share";
  $("#decides-note").textContent = state.share
    ? "Who decides changes can be switched on the shared page."
    : `When friends want changes, ${VOTING_LABELS[chosenVotingMode()]} (set under Plan a crawl).`;
}

/** Save the crawl. The first save creates a link for friends; later saves update that same link. */
async function saveCrawl() {
  try {
    const body = crawlForApi();
    let share = state.share;
    if (share) {
      const latest = await api(`/api/crawls/${encodeURIComponent(share.crawl_id)}`, { headers: { "X-Edit-Token": share.edit_token } });
      const ids = (stops) => stops.map((s) => s.bar_id).join(",");
      if (state.serverStops != null && ids(latest.stops) !== state.serverStops
          && !confirm("Friends' votes changed this crawl's stops since you opened it. Save your version over theirs?")) return;
      await api(`/api/crawls/${encodeURIComponent(share.crawl_id)}`, {
        method: "PUT", body: { ...body, id: share.crawl_id }, headers: { "X-Edit-Token": share.edit_token },
      });
    } else {
      const saved = await api("/api/crawls", { method: "POST", body });
      const info = await api(`/api/crawls/${encodeURIComponent(saved.id)}/share`, {
        method: "POST", body: { voting_mode: chosenVotingMode() },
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

// Share links use the app's public address (e.g. a Cloudflare tunnel) when it has one,
// even while the organiser works on http://localhost.
let publicOrigin = location.origin;
fetch("/api/config").then((r) => (r.ok ? r.json() : {}))
  .then((c) => { if (c.public_base_url) publicOrigin = c.public_base_url; }).catch(() => {});
const isLocalOrigin = (origin) => /^https?:\/\/(localhost|127\.0\.0\.1)(:|\/|$)/.test(origin);

function showShareBox(share) {
  const url = `${publicOrigin}/c/${encodeURIComponent(share.slug)}`;
  const organiserUrl = `${url}?edit=${encodeURIComponent(share.edit_token)}`;
  const box = $("#share");
  box.hidden = false;
  box.innerHTML = `
    <div><b>Saved.</b> Link for friends (no account needed):</div>
    <div class="share-link"><a href="${esc(url)}" target="_blank" rel="noopener">${esc(url)}</a></div>
    <div class="row"><button class="primary" id="share-send">Send to friends</button><a class="ghost-link" href="${esc(url)}" target="_blank" rel="noopener">Open RSVP page</a></div>
    <details class="muted"><summary>Organiser link for your other devices (keep it private)</summary><div class="share-link">${esc(organiserUrl)}</div></details>
    ${isLocalOrigin(publicOrigin) ? '<div class="muted">This app is running on this computer only, so friends can\'t open the link. Start it with run-crawlr-public.bat to share it.</div>' : ""}`;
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

/** Preferences shared by suggestions and swaps, read from the Suggest form. */
function planningPrefs() {
  const f = $("#suggest-form");
  const ticked = [...f.querySelectorAll("#kind-chips input:checked")].map((i) => i.value);
  const prefs = {
    max_walk_min: Number(f.max_walk_min.value) || 10,
    max_total_walk_min: f.max_total_walk_min.value ? Number(f.max_total_walk_min.value) : null,
    start_time: f.start_time.value || "20:00",
    minutes_per_stop: defaultStay(),
    variety: Number(f.variety.value),
    vibes: ticked.length ? ticked : null,
    kinds: ticked.length && f.strict_kinds.checked ? ticked : null,
  };
  if (f.date.value) prefs.date = f.date.value;
  return prefs;
}

async function runSuggest(ev) {
  ev.preventDefault();
  if (!state.city) { setStatus("Load a city first.", "error"); return; }
  const f = ev.target;
  const c = map.getCenter();
  const prefs = planningPrefs();
  prefs.stops = Number(f.stops.value);
  const where = f.querySelector("input[name=where]:checked").value;
  if (where === "map") {
    Object.assign(prefs, { area_lat: c.lat, area_lon: c.lng, area_radius_m: Number(f.area_radius_m.value) });
  } else {
    if (!state.wherePick) { setStatus("Find the neighbourhood or address first (Where should the crawl be?).", "error"); return; }
    const w = state.wherePick;
    if (where === "place") Object.assign(prefs, { area_lat: w.lat, area_lon: w.lon, area_radius_m: Number(f.area_radius_m.value) });
    else Object.assign(prefs, { start_lat: w.lat, start_lon: w.lon });
  }
  const endKind = f.querySelector("input[name=end_kind]:checked").value;
  if (endKind === "subway") prefs.end = { kind: "subway" };
  else if (endKind === "address") {
    if (!state.endPick) { setStatus("Find your end address first (Plan end destination).", "error"); return; }
    prefs.end = state.endPick;
  }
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
    out.innerHTML = '<p class="muted">No crawl fits those limits here. Try a longer max walk, fewer bars, a bigger area, more kinds, or a different end destination.</p>';
    return;
  }
  out.innerHTML = "";
  state.suggestions.forEach((sug, i) => {
    const card = document.createElement("div");
    card.className = "card" + (state.previewIndex === i ? " previewing" : "");
    card.innerHTML = `
      <h4>Option ${i + 1}</h4>
      <ol>${sug.stops.map((s) => `<li><b>${esc(s.bar.name)}</b> <span class="muted">${esc(kindLabel(s.bar.kind))} · ${s.arrive_at}${s.walk_min_from_prev != null ? ` · 🚶 ~${Math.max(1, Math.round(s.walk_min_from_prev))} min` : ""}</span></li>`).join("")}</ol>
      ${sug.end_leg ? `<p class="end-leg">🏁 Then about ${Math.max(1, Math.round(sug.end_leg.walk_min))} min walk to ${esc(sug.end_leg.name)}</p>` : ""}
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
  L.polyline(pts, { color: "#ff5fb8", weight: 4, dashArray: "6 8" }).addTo(previewLayer);
  const end = state.suggestions[i].end_leg;
  if (end) {
    L.marker([end.lat, end.lon], { icon: endIcon() }).bindPopup(esc(end.name)).addTo(previewLayer);
    L.polyline([pts[pts.length - 1], [end.lat, end.lon]], { color: "#ff5fb8", weight: 3, dashArray: "2 8" }).addTo(previewLayer);
    pts.push([end.lat, end.lon]);
  }
  fitTo(pts);
  renderSuggestions();
}

function useSuggestion(i) {
  const sug = state.suggestions[i];
  if (state.crawl.stops.length && !confirm("Replace the stops in your current crawl with this suggestion?")) return;
  closeSwap();
  state.crawl = { id: null, title: state.crawl.title, start_time: sug.stops[0]?.arrive_at || "20:00", stops: stopsFromApi(sug.stops), end_leg: sug.end_leg || null };
  $("#start-time").value = state.crawl.start_time;
  previewLayer.clearLayers();
  state.previewIndex = null;
  switchTab("build");
  crawlChanged({ fit: true });
}

// ------------------------------------------------------------------ end destination
/** Look up a typed address/neighbourhood in the loaded city; calls done(pick or null). */
async function lookUp(q, outEl, prefix, done) {
  if (!q || !state.city) return;
  outEl.hidden = false;
  outEl.textContent = "Looking it up…";
  try {
    const hits = await api(`/api/cities/${encodeURIComponent(state.city.id)}/geocode?q=${encodeURIComponent(q)}`);
    if (!hits.length) { done(null); outEl.textContent = `Nothing found for "${q}" in ${state.city.name}.`; return; }
    const h = hits[0];
    done({ label: h.name, lat: h.lat, lon: h.lon });
    outEl.textContent = `${prefix}: ${h.display_name}`;
    map.setView([h.lat, h.lon], Math.max(map.getZoom(), 15));
  } catch (e) {
    done(null);
    outEl.textContent = `Lookup failed: ${e.message}`;
  }
}

function findEndAddress() {
  lookUp($("#suggest-form").end_address.value.trim(), $("#end-address-found"), "End near",
    (p) => { state.endPick = p && { kind: "address", ...p }; });
}

function findWhere() {
  const start = $("#suggest-form").querySelector("input[name=where]:checked").value === "start";
  lookUp($("#suggest-form").where_query.value.trim(), $("#where-found"), start ? "Start at" : "Crawl around",
    (p) => { state.wherePick = p; });
}

// ------------------------------------------------------------------ swap a stop
async function openSwap(i) {
  if (!state.city) return;
  const stop = state.crawl.stops[i];
  state.swap = { index: i, options: null, kinds: new Set() };
  $("#swap-panel").hidden = false;
  $("#swap-title").textContent = `Swap stop ${i + 1}: ${stop.bar.name}`;
  $("#swap-list").innerHTML = '<li class="muted">Finding bars that fit…</li>';
  $("#swap-kinds").innerHTML = "";
  renderStops();
  const prefs = planningPrefs();
  prefs.stops = Math.min(10, Math.max(2, state.crawl.stops.length));
  prefs.kinds = null; // the filter chips below narrow by kind instead
  if (i === state.crawl.stops.length - 1 && state.crawl.end_leg) {
    const e = state.crawl.end_leg;
    prefs.end = { kind: "point", label: e.name, lat: e.lat, lon: e.lon };
  }
  try {
    const options = await api("/api/swaps", {
      method: "POST",
      body: { city_id: state.city.id, stops: crawlForApi().stops, index: i, prefs },
    });
    if (state.swap?.index !== i) return;
    state.swap.options = options;
    renderSwapKinds();
    renderSwap();
  } catch (e) {
    $("#swap-list").innerHTML = `<li class="status error">${esc(e.message)}</li>`;
  }
}

function closeSwap() {
  if (!state.swap) return;
  state.swap = null;
  $("#swap-panel").hidden = true;
  swapLayer.clearLayers();
  renderStops();
}

function renderSwapKinds() {
  const box = $("#swap-kinds");
  const kinds = [...new Set(state.swap.options.map((o) => o.bar.kind))];
  box.innerHTML = "";
  for (const k of kinds) {
    const label = document.createElement("label");
    label.className = "chip";
    label.innerHTML = `<input type="checkbox" value="${esc(k)}"><span class="dot" style="background:${kindColor(k)}"></span>${esc(kindLabel(k))}`;
    label.querySelector("input").onchange = (e) => {
      label.classList.toggle("on", e.target.checked);
      if (e.target.checked) state.swap.kinds.add(k); else state.swap.kinds.delete(k);
      renderSwap();
    };
    box.appendChild(label);
  }
}

/** Options after the kind filter and "near misses" toggle, in the chosen order. Best 3 matches first. */
function swapView() {
  const sw = state.swap;
  let list = sw.options.filter((o) => (!sw.kinds.size || sw.kinds.has(o.bar.kind)) && (o.fits || $("#swap-show-all").checked));
  const byMatch = [...list].sort((a, b) => (b.fits - a.fits) || (b.match - a.match));
  const top = byMatch.filter((o) => o.fits).slice(0, 3);
  const sort = $("#swap-sort").value;
  const rest = list.filter((o) => !top.includes(o));
  if (sort === "closest") rest.sort((a, b) => a.walk_from_current_min - b.walk_from_current_min);
  else if (sort === "walk") rest.sort((a, b) => a.added_walk_min - b.added_walk_min);
  else rest.sort((a, b) => (b.fits - a.fits) || (b.match - a.match));
  return { top, rest };
}

function renderSwap() {
  const sw = state.swap;
  if (!sw?.options) return;
  const ul = $("#swap-list");
  const { top, rest } = swapView();
  ul.innerHTML = "";
  swapLayer.clearLayers();
  if (!top.length && !rest.length) {
    ul.innerHTML = '<li class="muted">No bar fits this spot. Tick "Show near misses", allow a longer walk, or try moving the stop.</li>';
  }
  const all = [...top, ...rest];
  all.forEach((o, n) => {
    const isTop = n < top.length;
    const b = o.bar;
    const walks = [o.walk_from_prev_min != null ? `${Math.round(o.walk_from_prev_min)} min from previous` : null,
      o.walk_to_next_min != null ? `${Math.round(o.walk_to_next_min)} min to next` : null].filter(Boolean).join(", ");
    const extra = o.added_walk_min > 0.5 ? ` · +${Math.round(o.added_walk_min)} min walking` : o.added_walk_min < -0.5 ? ` · ${Math.round(o.added_walk_min)} min walking` : "";
    const li = document.createElement("li");
    if (!o.fits) li.className = "miss";
    li.innerHTML = `
      <span class="dot" style="background:${kindColor(b.kind)}"></span>
      <div class="info">
        <div class="name">${isTop ? '<span class="badge">Best match</span>' : ""}${esc(b.name)}</div>
        <div class="meta">${esc(kindLabel(b.kind))} · ${Math.round(o.match)}% match · ${walks}${extra}${o.fits ? "" : " · over your walk limit"}${o.open_status === false ? " · closed then" : ""}</div>
      </div>
      <button>Swap in</button>`;
    li.querySelector("button").onclick = () => applySwap(b);
    li.querySelector(".info").onclick = () => map.setView([b.lat, b.lon], 17);
    ul.appendChild(li);
    if (n < 40) {
      const icon = L.divIcon({ className: "", html: `<div class="swap-marker ${isTop ? "top" : ""}" style="width:22px;height:22px">${n + 1}</div>`, iconSize: [22, 22], iconAnchor: [11, 11] });
      const pop = document.createElement("div");
      pop.innerHTML = `<div class="popup-name">${esc(b.name)}</div><div class="popup-meta">${esc(kindLabel(b.kind))} · ${Math.round(o.match)}% match</div><button class="primary">Swap in</button>`;
      pop.querySelector("button").onclick = () => { map.closePopup(); applySwap(b); };
      L.marker([b.lat, b.lon], { icon, zIndexOffset: 1500 }).bindPopup(pop).addTo(swapLayer);
    }
  });
  const cur = state.crawl.stops[sw.index].bar;
  fitTo([[cur.lat, cur.lon], ...all.slice(0, 10).map((o) => [o.bar.lat, o.bar.lon])]);
}

function applySwap(bar) {
  const i = state.swap.index;
  const old = state.crawl.stops[i];
  state.crawl.stops[i] = { bar_id: bar.id, bar, stay_min: old.stay_min };
  state.crawl.id = null;
  closeSwap();
  crawlChanged();
}

// ------------------------------------------------------------------ tabs + wiring
function switchTab(name) {
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === name));
  $("#tab-build").hidden = name !== "build";
  $("#tab-suggest").hidden = name !== "suggest";
  if (name === "build") previewLayer.clearLayers();
  else {
    closeSwap();
    if (state.previewIndex != null) previewSuggestion(state.previewIndex);
  }
}

document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => switchTab(t.dataset.tab)));
$("#city-form").addEventListener("submit", (e) => { e.preventDefault(); const q = $("#city-input").value.trim(); if (q) loadCity(q); });
$("#bar-search").addEventListener("input", renderResults);
map.on("moveend", () => { if (!$("#tab-build").hidden) renderResults(); });
$("#crawl-title").addEventListener("input", (e) => { state.crawl.title = e.target.value; state.crawl.id = null; persistCrawl(); });
$("#start-time").addEventListener("change", (e) => { state.crawl.start_time = e.target.value || "20:00"; state.crawl.id = null; persistCrawl(); renderStops(); });
$("#save-btn").addEventListener("click", saveCrawl);
$("#clear-btn").addEventListener("click", () => {
  if (state.crawl.stops.length && !confirm("Drop this crawl and plan a new one? A link you already shared keeps working.")) return;
  closeSwap();
  state.crawl = { id: null, title: "", start_time: state.crawl.start_time, stops: [], end_leg: null };
  $("#crawl-title").value = "";
  $("#share").hidden = true;
  setShare(null); // a new crawl gets its own link
  crawlChanged();
  switchTab("suggest");
});
$("#go-plan").addEventListener("click", () => switchTab("suggest"));
$("#suggest-form").addEventListener("submit", runSuggest);
$("#suggest-form").querySelectorAll("input[name=voting_mode]").forEach((r) => r.addEventListener("change", renderShareControls));
$("#suggest-form").max_walk_min.addEventListener("change", renderStops);

// Advanced setting: default minutes at each bar (remembered on this device).
{
  const f = $("#suggest-form");
  const savedStay = Number(localStorage.getItem(LS_STAY));
  if (savedStay) f.minutes_per_stop.value = savedStay;
  f.minutes_per_stop.addEventListener("change", () => localStorage.setItem(LS_STAY, String(defaultStay())));
  f.querySelectorAll("input[name=end_kind]").forEach((r) => r.addEventListener("change", () => {
    $("#end-address-row").hidden = r.value !== "address" || !r.checked;
  }));
  $("#end-address-btn").addEventListener("click", findEndAddress);
  f.querySelectorAll("input[name=where]").forEach((r) => r.addEventListener("change", () => {
    const v = f.querySelector("input[name=where]:checked").value;
    $("#where-row").hidden = v === "map";
    $("#radius-label").hidden = v === "start";
    if (v === "map") $("#where-found").hidden = true;
  }));
  $("#where-btn").addEventListener("click", findWhere);
  f.where_query.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); findWhere(); } });
  f.end_address.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); findEndAddress(); } });
}
$("#swap-close").addEventListener("click", closeSwap);
$("#swap-sort").addEventListener("change", renderSwap);
$("#swap-show-all").addEventListener("change", renderSwap);

// ------------------------------------------------------------------ startup
async function init() {
  // 1) A shared/saved crawl in the URL wins.
  const crawlId = new URLSearchParams(location.search).get("crawl");
  let saved = null;
  let share = null;
  try { share = JSON.parse(localStorage.getItem(LS_SHARE) || "null"); } catch (_) {}
  if (crawlId) {
    // Opened from a shared page's "Edit in builder": edit that crawl in place if we organise it.
    // A shared crawl can only be read here with its edit token.
    const slug = new URLSearchParams(location.search).get("share");
    const token = slug && localStorage.getItem(`crawlr.edit.${slug}`);
    if (token) share = { crawl_id: crawlId, slug, edit_token: token };
    else if (share?.crawl_id !== crawlId) share = null; // someone else's crawl: saving makes your own copy
    const headers = share?.crawl_id === crawlId ? { "X-Edit-Token": share.edit_token } : {};
    try { saved = await api(`/api/crawls/${encodeURIComponent(crawlId)}`, { headers }); }
    catch (e) { setStatus(`Could not open that crawl: ${e.message}`, "error"); }
  }
  state.share = share;
  if (share && !saved) {
    // A shared crawl can change through friends' votes: start from the server's copy.
    try { saved = await api(`/api/crawls/${encodeURIComponent(share.crawl_id)}`, { headers: { "X-Edit-Token": share.edit_token } }); } catch (_) {}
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
      end_leg: saved.end_leg || null,
    };
    $("#crawl-title").value = state.crawl.title;
    $("#start-time").value = state.crawl.start_time;
  }
  renderResults();
  renderShareControls();
  if (state.share) setShare(state.share);
  // Planning is the way in; a crawl opened from a link goes straight to editing.
  switchTab(crawlId && state.crawl.stops.length ? "build" : "suggest");
  crawlChanged({ fit: state.crawl.stops.length > 0 });
  if (!city) setStatus('Type a city and press Load to get started (try "Toronto").');
}

init();
