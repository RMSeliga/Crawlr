/* Crawlr organiser app: plain JS, no build step. Four screens, picked by the URL hash:
   home (plan, build or join), #plan (preferences -> suggestions), #build (search bars by
   name and add them one by one) and #crawl (map, directions, edit).
   The crawl map is Crawlr's own SVG (crawlmap.js), not map tiles. */
"use strict";

const KINDS = {
  bar: { label: "Local bar", color: "#7b61ff", desc: "Everyday bars with no set style." },
  pub: { label: "Pub", color: "#b5651d", desc: "Pubs and taverns: pints on tap, often pub food." },
  cocktail_bar: { label: "Cocktail bar", color: "#ff5fb8", desc: "Mixed drinks, usually dimmer and dressier." },
  wine_bar: { label: "Wine bar", color: "#8e1b3f", desc: "Wine by the glass, often small plates." },
  craft_beer: { label: "Craft beer", color: "#f2a900", desc: "Breweries, taprooms and beer bars." },
  bar_grill: { label: "Bar & grill", color: "#2ec27e", desc: "Bars that double as restaurants." },
  sports_bar: { label: "Sports bar", color: "#1c7ed6", desc: "Big screens with the game on." },
  nightclub: { label: "Nightclub", color: "#111111", desc: "Late, loud, with a dance floor." },
  lounge: { label: "Lounge", color: "#12b5b0", desc: "Lounges, karaoke and hookah bars." },
  dive_bar: { label: "Dive bar", color: "#8a8f98", desc: "Cheap and no-frills." },
  lgbtq_bar: { label: "LGBTQ+ bar", color: "#e63946", desc: "LGBTQ+ bars and clubs." },
};
KINDS.beer_bar = KINDS.brewery = KINDS.craft_beer; // older saved crawls
const kindLabel = (k) => (KINDS[k] || { label: k || "Bar" }).label;
const kindColor = (k) => (KINDS[k] || { color: "#7b61ff" }).color;

const LS_CRAWL = "crawlr.crawl";
const LS_CITY = "crawlr.city";
const LS_SHARE = "crawlr.share"; // {crawl_id, slug, edit_token} of the shared crawl being edited
const LS_STAY = "crawlr.stayDefault";
const LS_DRAFT = "crawlr.buildDraft"; // bars picked on the Build screen, before "Show the crawl"
const LS_NEARBY_HIDE = "crawlr.nearbyHidden"; // bar kinds hidden among the nearby dots on the crawl map
const DEFAULT_STAY = 30;

const state = {
  city: null,
  bars: [],
  barsById: new Map(),
  // stops: [{bar_id, bar, stay_min}]; origin is the screen it came from ("plan" or "build"),
  // which also says which form holds its sharing and payment settings.
  crawl: { id: null, title: "", date: null, start_time: "20:00", stops: [], end_leg: null, origin: "plan" },
  draft: [], // bars picked on the Build screen, in order
  route: null, // {legs, geometry, total_walk_min, source}; with an end destination it has one extra leg
  roads: [], // streets drawn on the crawl map
  roadsKey: null,
  suggestions: [],
  serverStops: null, // bar ids of the shared crawl as last loaded or saved, to spot friends' changes
  share: null, // set once this crawl has a link for friends; saves then update it in place
  endPick: null, // {kind, label, lat, lon} chosen under "Plan end destination"
  wherePick: null, // {label, lat, lon} typed under "Where?"
  drawnArea: null, // {type: "polygon", points} or {type: "circle", lat, lon, radius} drawn on the area map
  swap: null, // {index, options, kinds:Set, shown:[]}
  me: null, // {lat, lon} while "Show me" is on
  nearby: [], // other bars near the crawl, as drawn on the map (index = dot)
  nearbyHidden: new Set(), // kinds left off the map by the nearby filter (map view only, not the planner)
  previewHidden: new Set(), // kinds left off the plan previews: at first every type the plan's bar types leave out
  activeStep: null, // "leg:step" highlighted on the map
};

// ------------------------------------------------------------------ utils
const $ = (sel) => document.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const toMin = (hhmm) => { const [h, m] = hhmm.split(":").map(Number); return h * 60 + m; };
const toHHMM = (min) => { const t = ((Math.round(min) % 1440) + 1440) % 1440; return `${String(Math.floor(t / 60)).padStart(2, "0")}:${String(t % 60).padStart(2, "0")}`; };
const defaultStay = () => Number($("#suggest-form")?.minutes_per_stop.value) || DEFAULT_STAY;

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

let statusTimer = null;
function setStatus(msg, kind = "info", ms = 0) {
  const el = $("#status");
  clearTimeout(statusTimer);
  if (!msg) { el.hidden = true; return; }
  el.hidden = false;
  el.textContent = msg;
  el.className = "status" + (kind === "error" ? " error" : "");
  if (ms) statusTimer = setTimeout(() => setStatus(null), ms);
}

// ------------------------------------------------------------------ screens
const SCREENS = ["home", "plan", "build", "crawl"];
const hasCrawl = () => state.crawl.stops.length > 0 || !!state.share;

function showScreen() {
  const name = SCREENS.includes(location.hash.slice(1)) ? location.hash.slice(1) : "home";
  for (const s of SCREENS) $(`#screen-${s}`).hidden = s !== name;
  document.querySelectorAll(".topnav a").forEach((a) => a.classList.toggle("active", a.dataset.screen === name));
  document.body.dataset.screen = name;
  if (name !== "crawl") closeSwap();
  if (name === "home") renderResume();
  if (name === "build") renderBuild();
  window.scrollTo(0, 0);
}

function go(name) {
  const hash = name === "home" ? "" : `#${name}`;
  if (location.hash === hash || (!hash && !location.hash)) showScreen();
  else location.hash = hash;
}

function renderResume() {
  const a = $("#resume");
  const n = state.crawl.stops.length;
  a.hidden = !n;
  if (n) a.innerHTML = `<span>Continue <b>${esc(state.crawl.title || "your crawl")}</b> · ${n} stop${n > 1 ? "s" : ""}</span><span aria-hidden="true">→</span>`;
  $("#nav-crawl").hidden = !hasCrawl();
}

// ------------------------------------------------------------------ join with a code
async function joinCrawl(ev) {
  ev.preventDefault();
  const text = $("#join-code").value.trim();
  const msg = $("#join-msg");
  if (!text) return;
  const link = text.match(/\/c\/([A-Za-z0-9_-]{8,})/); // they pasted the whole link
  if (link) { location.href = `/c/${link[1]}`; return; }
  msg.hidden = false;
  msg.textContent = "Looking for that crawl…";
  try {
    const found = await api(`/api/join/${encodeURIComponent(text)}`);
    location.href = found.path;
  } catch (e) {
    msg.textContent = e.message;
  }
}

// ------------------------------------------------------------------ city
async function loadCity(query) {
  setStatus(`Finding bars in ${query}… the first time a city is used this can take up to a minute.`);
  try {
    const city = await api("/api/cities/load", { method: "POST", body: { query } });
    await useCity(city);
    setStatus(`${city.name}: ${city.bar_count.toLocaleString()} bars.`, "info", 3000);
    return city;
  } catch (e) {
    setStatus(`Could not load ${query}: ${e.message}`, "error");
    return null;
  }
}

async function useCity(city) {
  const changed = state.city?.id !== city.id;
  if (changed) { state.wherePick = null; state.endPick = null; state.drawnArea = null; areaRoads.clear(); areaOverview = null; }
  state.city = city;
  localStorage.setItem(LS_CITY, city.id);
  $("#suggest-form").city.value = city.name;
  $("#build-form").city.value = city.name;
  state.bars = await api(`/api/cities/${encodeURIComponent(city.id)}/bars`);
  state.barsById = new Map(state.bars.map((b) => [b.id, b]));
  renderResults();
  renderKindChips();
  loadOverview(city); // warms the city map (and the "where is this" names on suggestions)
  if (changed && whereChoice() === "draw") openAreaPicker();
}

/** Major roads, water and neighbourhood names for the whole city (one request per city). */
const overviews = new Map(); // city id -> Promise
function loadOverview(city) {
  if (!overviews.has(city.id)) {
    overviews.set(city.id, api(`/api/cities/${encodeURIComponent(city.id)}/overview`).catch((err) => {
      console.warn("city overview failed", err);
      overviews.delete(city.id); // try again next time
      return null;
    }));
  }
  return overviews.get(city.id);
}

/** The city typed in the plan form, loading it first if it changed. */
async function ensureCity() {
  const typed = $("#suggest-form").city.value.trim();
  if (state.city && (!typed || typed.toLowerCase() === state.city.name.toLowerCase())) return state.city;
  if (!typed) { setStatus("Type a city first, e.g. Toronto.", "error"); return null; }
  return loadCity(typed);
}

// ------------------------------------------------------------------ crawl map
const crawlMap = CrawlMap.create($("#crawl-map"), {
  onStop: (i) => {
    const el = document.querySelector(`#directions [data-stop="${i}"]`);
    if (el && !$("#tab-route").hidden) { el.scrollIntoView({ behavior: "smooth", block: "center" }); flash(el); }
    focusStop(i);
  },
  onNearby: (i) => barInfo(crawlBars(), state.nearby[i], insertStop),
  onStopRemove: (i) => removeStop(i),
  onNearbyCluster: (members) => clusterMenu(crawlBars(), members.map((i) => state.nearby[i]), insertStop),
  onEdgeDrop: (leg, i) => insertStop(state.nearby[i], leg + 1),
  onEdgeMenu: (leg) => edgeMenu(crawlBars(), state.nearby, leg, insertStop, nearbyBars().length > 0),
  onExtra: (i) => {
    const li = $("#swap-list").children[i];
    if (li) { li.scrollIntoView({ behavior: "smooth", block: "center" }); flash(li); }
  },
});
const crawlFilter = makeNearbyFilter($("#nearby-filter"));

function flash(el) {
  el.classList.remove("flash");
  void el.offsetWidth;
  el.classList.add("flash");
}

function focusStop(i) {
  const b = state.crawl.stops[i]?.bar;
  if (b) crawlMap.focus([[b.lat, b.lon]], 300);
}

/** The route's legs between stops (an end destination adds one more leg at the end). */
const stopLegs = () => (state.route?.legs || []).slice(0, Math.max(0, state.crawl.stops.length - 1));
const endLegRoute = () => (state.crawl.end_leg && state.route?.legs?.length === state.crawl.stops.length ? state.route.legs[state.crawl.stops.length - 1] : null);

function drawCrawl({ refit = false } = {}) {
  const stops = state.crawl.stops;
  const legs = (state.route?.legs || []).map((l, i) => ({ ...l, toEnd: i === stops.length - 1 }));
  const [leg, step] = (state.activeStep || "").split(":").map(Number);
  const highlight = state.activeStep ? state.route?.legs?.[leg]?.steps?.[step]?.path : null;
  crawlMap.update({
    stops: stops.map((s, i) => ({ lat: s.bar.lat, lon: s.bar.lon, name: s.bar.name, active: state.swap?.index === i })),
    route: state.route?.geometry || [],
    legs,
    estimated: state.route?.source === "estimate",
    end: state.crawl.end_leg ? { lat: state.crawl.end_leg.lat, lon: state.crawl.end_leg.lon, name: state.crawl.end_leg.name } : null,
    roads: state.roads,
    nearby: (state.nearby = shownNearby()).map((b) => ({ ...b, color: kindColor(b.kind) })),
    extras: state.swap?.shown?.map((o, n) => ({ lat: o.bar.lat, lon: o.bar.lon, name: o.bar.name, top: n < state.swap.topCount })) || [],
    me: state.me,
    highlight,
  }, { refit });
}

/** Streets around the crawl. The server caches them, so only a new area takes a few seconds. */
async function loadRoads() {
  const pts = [...state.crawl.stops.map((s) => [s.bar.lat, s.bar.lon]), ...(state.crawl.end_leg ? [[state.crawl.end_leg.lat, state.crawl.end_leg.lon]] : [])];
  if (!pts.length) return;
  const [[s, w], [n, e]] = CrawlMap.bounds(pts, 600);
  const key = [s, w, n, e].map((v) => v.toFixed(3)).join(",");
  if (key === state.roadsKey) return;
  state.roadsKey = key;
  $("#crawl-map").classList.add("loading");
  try {
    const roads = await api(`/api/map/roads?south=${s}&west=${w}&north=${n}&east=${e}`);
    if (state.roadsKey !== key) return;
    state.roads = roads;
    drawCrawl();
  } catch (err) {
    console.warn("streets failed", err);
    state.roadsKey = null; // try again next time
  } finally {
    $("#crawl-map").classList.remove("loading");
  }
}

// ------------------------------------------------------------------ add bars from the map
// The crawl map and the "Pick a crawl" previews share these: each passes its own stops
// (as bars) and a function that adds a bar at a position.
const crawlBars = () => state.crawl.stops.map((s) => s.bar);

/** Other bars close to the crawl, shown as small dots you can add. */
function nearbyBars() {
  if (state.swap) return [];
  return barsNear(crawlBars());
}

// One key per kind, so older aliases (beer_bar, brewery) filter with craft beer.
const kindKey = (k) => Object.keys(KINDS).find((x) => KINDS[x] === KINDS[k]) || k || "bar";

/** The nearby bars whose kind is ticked in the map filter. Also redraws the filter. */
function shownNearby() {
  return crawlFilter.apply(nearbyBars());
}

/** A "Nearby bars" button and its kind chips, over a map (the crawl map and each plan
    preview have one). Only kinds that have a bar nearby get a chip; which kinds are hidden
    is shared by every map, and the planner's own bar type choice is untouched. */
function makeNearbyFilter(box, hidden = () => state.nearbyHidden) {
  box.classList.add("nearby-filter");
  box.hidden = true;
  box.innerHTML = `<button type="button" class="ghost small nearby-btn" aria-expanded="false">Nearby bars</button>
    <div class="nearby-panel" role="group" aria-label="Types of nearby bars to show" hidden>
      <div class="nearby-panel-head"><b>Show nearby</b>
        <span class="nearby-panel-actions"><button type="button" class="ghost small" data-all="on">All</button><button type="button" class="ghost small" data-all="off">None</button></span></div>
      <div class="chips"></div>
    </div>`;
  const btn = box.querySelector(".nearby-btn"), panel = box.querySelector(".nearby-panel"), chips = box.querySelector(".chips");
  let kinds = [];
  btn.onclick = () => toggleNearbyPanel(box, panel.hidden);
  panel.addEventListener("click", (e) => {
    const all = e.target.closest("[data-all]")?.dataset.all;
    if (all) setKindsHidden(kinds, all === "off", hidden());
  });
  return {
    /** Redraws the chips for these bars and returns the ones to show. */
    apply(all) {
      const counts = new Map();
      for (const b of all) { const k = kindKey(b.kind); counts.set(k, (counts.get(k) || 0) + 1); }
      kinds = [...Object.keys(KINDS).filter((k) => counts.has(k)), ...[...counts.keys()].filter((k) => !KINDS[k])];
      box.hidden = !kinds.length;
      if (!kinds.length) toggleNearbyPanel(box, false);
      const off = kinds.filter((k) => hidden().has(k)).length;
      btn.textContent = off ? `Nearby bars · ${kinds.length - off} of ${kinds.length} types` : "Nearby bars";
      btn.classList.toggle("filtered", off > 0);
      chips.innerHTML = "";
      for (const k of kinds) {
        const on = !hidden().has(k);
        const chip = document.createElement("button");
        chip.type = "button";
        chip.className = "chip" + (on ? " on" : "");
        chip.setAttribute("aria-pressed", on);
        chip.innerHTML = `<span class="dot" style="background:${kindColor(k)}"></span>${esc(kindLabel(k))}<span class="count">${counts.get(k)}</span>`;
        chip.onclick = () => setKindsHidden([k], on, hidden());
        chips.appendChild(chip);
      }
      return all.filter((b) => !hidden().has(kindKey(b.kind)));
    },
  };
}

/** hidden: the crawl map's kinds (kept between visits) or the plan previews' (state.previewHidden). */
function setKindsHidden(kinds, hide, hidden = state.nearbyHidden) {
  for (const k of kinds) if (hide) hidden.add(k); else hidden.delete(k);
  if (hidden === state.nearbyHidden) try { localStorage.setItem(LS_NEARBY_HIDE, JSON.stringify([...hidden])); } catch { /* private mode */ }
  closeMapMenu();
  drawCrawl();
  previews.forEach((_, i) => drawSuggestion(i));
}

function toggleNearbyPanel(box, open) {
  box.querySelector(".nearby-panel").hidden = !open;
  box.querySelector(".nearby-btn").setAttribute("aria-expanded", open);
}
const closeNearbyPanels = (except) => document.querySelectorAll(".nearby-filter").forEach((box) => { if (!box.contains(except)) toggleNearbyPanel(box, false); });

try { JSON.parse(localStorage.getItem(LS_NEARBY_HIDE) || "[]").forEach((k) => state.nearbyHidden.add(k)); } catch { /* ignore */ }
document.addEventListener("pointerdown", (e) => closeNearbyPanels(e.target));
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeNearbyPanels(null); });

/** Bars within radius metres of any of stopBars (and not one of them), closest first. */
function barsNear(stopBars, radius = 600, max = 120) {
  if (!stopBars.length || !state.bars.length) return [];
  const inCrawl = new Set(stopBars.map((b) => b.id));
  const near = (b) => Math.min(...stopBars.map((s) => haversine(s.lat, s.lon, b.lat, b.lon)));
  return state.bars.filter((b) => !inCrawl.has(b.id))
    .map((b) => ({ b, d: near(b) })).filter((x) => x.d < radius)
    .sort((x, y) => x.d - y.d).slice(0, max).map((x) => ({ ...x.b }));
}

/** Extra walking (metres, straight line) if bar goes in at position pos of stopBars. */
function detour(stopBars, bar, pos) {
  const a = stopBars[pos - 1], b = stopBars[pos];
  const d = (p, q) => haversine(p.lat, p.lon, q.lat, q.lon);
  if (a && b) return d(a, bar) + d(bar, b) - d(a, b);
  return d(a || b, bar);
}

function insertStop(bar, pos) {
  if (!bar || state.crawl.stops.some((s) => s.bar_id === bar.id)) return;
  closeMapMenu();
  state.crawl.stops.splice(pos, 0, { bar_id: bar.id, bar, stay_min: defaultStay() });
  state.crawl.id = null;
  setStatus(`Added ${bar.name} as stop ${pos + 1}.`, "info", 3000);
  crawlChanged();
}

const fmtExtra = (m) => (m < 40 ? "on the way" : `+${Math.max(1, Math.round((m * 1.3) / 80))} min walking`);

/** What we know about a nearby bar, with one button that adds it where it costs the least walking. */
function barInfo(stopBars, bar, add) {
  if (!bar) return;
  const n = stopBars.length, name = (i) => stopBars[i]?.name;
  const best = Array.from({ length: n + 1 }, (_, pos) => ({ pos, extra: detour(stopBars, bar, pos) })).sort((a, b) => a.extra - b.extra)[0];
  const where = best.pos === 0 ? `First, before ${name(0)}` : best.pos === n ? `Last, after ${name(n - 1)}` : `Between ${name(best.pos - 1)} and ${name(best.pos)}`;
  const web = /^https?:\/\//i.test(bar.website || "") ? bar.website : null;
  const tel = (bar.phone || "").replace(/[^\d+]/g, "");
  const google = `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent([bar.name, bar.address || state.city?.name].filter(Boolean).join(", "))}`;
  const rows = [
    bar.address && `<div>📍 ${esc(bar.address)}</div>`,
    bar.opening_hours && `<div>🕑 ${esc(bar.opening_hours)}</div>`,
    tel && `<div>📞 <a href="tel:${esc(tel)}">${esc(bar.phone)}</a></div>`,
    web && `<div>🔗 <a href="${esc(web)}" target="_blank" rel="noopener">${esc(web.replace(/^https?:\/\/(www\.)?/i, "").replace(/\/$/, ""))}</a></div>`,
    `<div><a href="${esc(google)}" target="_blank" rel="noopener">Open in Google Maps ↗</a></div>`,
  ].filter(Boolean).join("");
  showMapMenu(bar.name, kindLabel(bar.kind),
    [{ label: `Add as stop ${best.pos + 1}`, sub: `${where} · ${fmtExtra(best.extra)}`, onClick: () => add(bar, best.pos) }],
    { body: `<div class="bar-info">${rows}</div>`, dot: kindColor(bar.kind) });
}

/** Several nearby bars drawn as one dot: pick one to see it. */
function clusterMenu(stopBars, bars, add) {
  const kinds = [...new Set(bars.map((b) => kindLabel(b.kind)))];
  showMapMenu(`${bars.length} bars here`, kinds.join(" · "),
    bars.map((b) => ({ label: b.name, sub: `${kindLabel(b.kind)} · ${fmtExtra(Math.min(...Array.from({ length: stopBars.length + 1 }, (_, pos) => detour(stopBars, b, pos))))}`, onClick: () => barInfo(stopBars, b, add) })));
}

/** The nearby bars that add the least walking to one walk between two stops. */
function edgeMenu(stopBars, nearby, leg, add, filtered = false) {
  const options = nearby.map((b) => ({ b, extra: detour(stopBars, b, leg + 1) })).sort((a, b) => a.extra - b.extra).slice(0, 6);
  showMapMenu(`Add a stop between ${stopBars[leg]?.name} and ${stopBars[leg + 1]?.name}`, options.length ? "Closest to this walk:" : filtered ? "No bars of the types shown close by." : "No other bars close by.",
    options.map((o) => ({ label: o.b.name, sub: `${kindLabel(o.b.kind)} · ${fmtExtra(o.extra)}`, onClick: () => add(o.b, leg + 1) })));
}

function showMapMenu(title, sub, items, { body = "", dot = null } = {}) {
  closeMapMenu();
  const menu = document.createElement("div");
  menu.id = "map-menu";
  menu.className = "map-menu";
  menu.setAttribute("role", "dialog");
  const kindDot = dot ? `<span class="dot" style="background:${esc(dot)}"></span>` : "";
  menu.innerHTML = `<div class="map-menu-head"><div><b>${esc(title)}</b><div class="muted small">${kindDot}${esc(sub)}</div></div><button type="button" class="ghost small" aria-label="Close">✕</button></div>${body}<ul></ul>`;
  const ul = menu.querySelector("ul");
  for (const it of items) {
    const li = document.createElement("li");
    li.innerHTML = `<button type="button"><span>${esc(it.label)}</span><span class="muted small">${esc(it.sub || "")}</span></button>`;
    li.querySelector("button").onclick = it.onClick;
    ul.appendChild(li);
  }
  menu.querySelector(".map-menu-head button").onclick = closeMapMenu;
  document.body.appendChild(menu);
  if (window.matchMedia("(min-width: 900px)").matches && lastPointer) {
    const r = menu.getBoundingClientRect();
    menu.style.left = `${Math.min(window.innerWidth - r.width - 12, Math.max(12, lastPointer.x + 12))}px`;
    menu.style.top = `${Math.min(window.innerHeight - r.height - 12, Math.max(12, lastPointer.y + 12))}px`;
  }
  setTimeout(() => document.addEventListener("pointerdown", outsideMenu), 0);
}
let lastPointer = null;
document.addEventListener("pointerdown", (e) => { lastPointer = { x: e.clientX, y: e.clientY }; }, true);
document.addEventListener("contextmenu", (e) => { lastPointer = { x: e.clientX, y: e.clientY }; }, true);
function outsideMenu(e) { if (!e.target.closest("#map-menu")) closeMapMenu(); }
function closeMapMenu() {
  document.getElementById("map-menu")?.remove();
  document.removeEventListener("pointerdown", outsideMenu);
}
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeMapMenu(); });

// "Show me": your position on the map, from this phone only. Nothing is sent anywhere.
let watchId = null;
function toggleLocate() {
  const btn = $("#locate-btn");
  if (watchId != null) {
    navigator.geolocation.clearWatch(watchId);
    watchId = null; state.me = null;
    btn.setAttribute("aria-pressed", "false"); btn.textContent = "Show me";
    drawCrawl();
    return;
  }
  if (!navigator.geolocation) { setStatus("This browser can't share your location.", "error", 4000); return; }
  let first = true;
  btn.setAttribute("aria-pressed", "true"); btn.textContent = "Locating…";
  watchId = navigator.geolocation.watchPosition((pos) => {
    state.me = { lat: pos.coords.latitude, lon: pos.coords.longitude };
    btn.textContent = "Hide me";
    drawCrawl();
    if (first) { first = false; crawlMap.focus([[state.me.lat, state.me.lon]], 400); }
  }, (err) => {
    setStatus(err.code === 1 ? "Location is blocked for this site. Allow it in your browser settings to see yourself on the map." : `Couldn't find your location: ${err.message}`, "error", 6000);
    if (watchId != null) navigator.geolocation.clearWatch(watchId);
    watchId = null; state.me = null;
    btn.setAttribute("aria-pressed", "false"); btn.textContent = "Show me";
  }, { enableHighAccuracy: true, maximumAge: 10000, timeout: 20000 });
}

// ------------------------------------------------------------------ crawl editing
function addStop(bar) {
  if (state.crawl.stops.some((s) => s.bar_id === bar.id)) return;
  state.crawl.stops.push({ bar_id: bar.id, bar, stay_min: defaultStay() });
  state.crawl.id = null; // edited: a new save gets a new link
  crawlChanged({ fit: true });
}

function moveStopTo(from, to) {
  if (from === to) return;
  const [s] = state.crawl.stops.splice(from, 1);
  state.crawl.stops.splice(to, 0, s);
  closeSwap();
  state.crawl.id = null;
  crawlChanged();
}

// ------------------------------------------------------------------ stop lists
// The crawl, Build-your-own and each plan option list their stops the same way: a card per
// stop with a drag handle and its number, the walk to the next stop between cards, and a ✕
// (with a mouse) or a swipe left (on a phone) to remove it.

/** One stop card. metaHtml is already escaped; extra goes under it; buttons sit before the ✕. */
function stopRow(n, name, metaHtml, { extra = "", buttons = "", compact = false } = {}) {
  const li = document.createElement("li");
  li.className = "stop swipe-row" + (compact ? " compact" : "");
  li.innerHTML = `
    <button type="button" class="drag-handle" aria-label="Move ${esc(name)}: drag, or use the up and down arrow keys" title="Drag to reorder">⠿</button>
    <div class="num">${n}</div>
    <div class="stop-main"><div class="name">${esc(name)}</div><div class="meta">${metaHtml}</div>${extra}</div>
    <div class="btns">${buttons}<button class="rm" type="button" title="Remove" aria-label="Remove ${esc(name)}">✕</button></div>`;
  return li;
}

/** The walk between two stop cards. */
function legRow(text, tooLong = false) {
  const li = document.createElement("li");
  li.className = "leg" + (tooLong ? " too-long" : "");
  li.textContent = text;
  return li;
}

/** Drag a list's stop cards by their handle to reorder them, with touch or a mouse; the
    handle doesn't scroll the page, so the rest of the card still does. Arrow keys on a
    focused handle move it one place. onMove(from, to) gets indexes among the cards; it is
    called with from === to after a drag that ended where it started, to redraw the list. */
function sortable(list, onMove, current = () => list) {
  if (list.dataset.sortable) return;
  list.dataset.sortable = "1";
  const cards = () => [...list.querySelectorAll(":scope > li.stop")];
  // current(): the list after onMove redrew it (a plan option draws a new one).
  const refocus = (to) => requestAnimationFrame(() => current()?.querySelectorAll(":scope > li.stop")[to]?.querySelector(".drag-handle")?.focus());
  list.addEventListener("keydown", (e) => {
    const handle = e.target.closest(".drag-handle");
    if (!handle || (e.key !== "ArrowUp" && e.key !== "ArrowDown")) return;
    e.preventDefault();
    const from = cards().indexOf(handle.closest("li")), to = from + (e.key === "ArrowUp" ? -1 : 1);
    if (to < 0 || to >= cards().length) return;
    onMove(from, to);
    refocus(to);
  });
  list.addEventListener("pointerdown", (e) => {
    const handle = e.target.closest(".drag-handle");
    const li = handle?.closest("li.stop");
    if (!li || li.parentElement !== list || (e.pointerType === "mouse" && e.button !== 0)) return;
    e.preventDefault();
    const from = cards().indexOf(li);
    list.classList.add("sorting"); // hides the walks between cards while dragging
    li.classList.add("dragging");
    const grab = e.clientY - li.getBoundingClientRect().top;
    // Moving the card in the page drops pointer capture, so follow the pointer on the window.
    const place = (y) => {
      li.style.transform = "";
      const others = cards().filter((x) => x !== li);
      const before = others.find((x) => { const r = x.getBoundingClientRect(); return y < r.top + r.height / 2; });
      if (before) { if (li.nextElementSibling !== before) list.insertBefore(li, before); }
      else if (others.length) others[others.length - 1].after(li);
      li.style.transform = `translateY(${y - grab - li.getBoundingClientRect().top}px)`;
    };
    const move = (ev) => { if (ev.pointerId === e.pointerId) place(ev.clientY); };
    const up = (ev) => {
      if (ev.pointerId !== e.pointerId) return;
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      window.removeEventListener("pointercancel", up);
      li.style.transform = "";
      li.classList.remove("dragging");
      list.classList.remove("sorting");
      onMove(from, ev.type === "pointercancel" ? from : cards().indexOf(li));
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    window.addEventListener("pointercancel", up);
  });
}

function removeStop(i) {
  const bar = state.crawl.stops[i]?.bar;
  if (!bar) return;
  closeSwap();
  closeMapMenu();
  const before = { stops: state.crawl.stops.slice(), id: state.crawl.id };
  state.crawl.stops.splice(i, 1);
  state.crawl.id = null;
  crawlChanged({ fit: true });
  toast(`Removed ${bar.name}`, () => {
    Object.assign(state.crawl, before);
    crawlChanged({ fit: true });
  });
}

/** A short note at the bottom of the screen, with an Undo button when undo is given. */
let toastTimer = null;
function toast(msg, undo = null, ms = 6000) {
  document.getElementById("toast")?.remove();
  clearTimeout(toastTimer);
  const el = document.createElement("div");
  el.id = "toast";
  el.className = "toast";
  el.setAttribute("role", "status");
  el.innerHTML = `<span>${esc(msg)}</span>${undo ? '<button type="button">Undo</button>' : ""}`;
  if (undo) el.querySelector("button").onclick = () => { el.remove(); clearTimeout(toastTimer); undo(); };
  document.body.appendChild(el);
  toastTimer = setTimeout(() => el.remove(), ms);
}

/** Phones: swipe a stop left to remove it, past a third of its width (a red "Remove" shows behind). */
function swipeToRemove(li, onRemove) {
  let sw = null;
  const reset = () => { li.classList.remove("swiping", "swipe-armed"); li.style.removeProperty("--dx"); };
  li.addEventListener("pointerdown", (e) => {
    if (e.pointerType === "mouse" || e.target.closest("input, .drag-handle")) return;
    sw = { id: e.pointerId, x: e.clientX, y: e.clientY, dx: 0, on: false };
  });
  li.addEventListener("pointermove", (e) => {
    if (!sw || e.pointerId !== sw.id) return;
    const dx = e.clientX - sw.x, dy = e.clientY - sw.y;
    if (!sw.on) {
      if (Math.abs(dy) > 10 && Math.abs(dy) > Math.abs(dx)) { sw = null; return; } // scrolling
      if (dx > -12) return;
      sw.on = true;
      li.setPointerCapture(e.pointerId);
      li.classList.add("swiping");
    }
    sw.dx = Math.min(0, dx);
    li.style.setProperty("--dx", `${sw.dx}px`);
    li.classList.toggle("swipe-armed", -sw.dx > li.offsetWidth / 3);
  });
  const end = (e) => {
    if (!sw || e.pointerId !== sw.id) return;
    const go = sw.on && e.type === "pointerup" && -sw.dx > li.offsetWidth / 3;
    sw = null;
    if (!go) { reset(); return; }
    li.classList.add("gone");
    li.style.setProperty("--dx", `${-li.offsetWidth}px`);
    setTimeout(onRemove, 170);
  };
  li.addEventListener("pointerup", end);
  li.addEventListener("pointercancel", end);
}

let routeSeq = 0;
async function crawlChanged({ fit = false } = {}) {
  persistCrawl();
  const stops = state.crawl.stops;
  if (state.crawl.origin === "build") { // keep the Build screen's list in step with edits made here
    state.draft = stops.map((s) => s.bar);
    localStorage.setItem(LS_DRAFT, JSON.stringify(state.draft));
  }
  state.route = null;
  state.activeStep = null;
  renderAll();
  drawCrawl({ refit: fit });
  loadRoads();
  const points = stops.map((s) => [s.bar.lat, s.bar.lon]);
  if (state.crawl.end_leg && stops.length) points.push([state.crawl.end_leg.lat, state.crawl.end_leg.lon]);
  if (points.length < 2) return;
  const seq = ++routeSeq;
  try {
    const route = await api("/api/route", { method: "POST", body: { points } });
    if (seq !== routeSeq) return; // a newer edit superseded this one
    state.route = route;
    renderAll();
    drawCrawl();
  } catch (e) {
    console.warn("route failed", e);
  }
}

function renderAll() {
  renderStops();
  renderDirections();
  renderTotals();
  renderResume();
  const has = hasCrawl();
  $("#no-crawl").hidden = has;
  $("#crawl-view").hidden = !has;
}

/** Arrive/leave times from the start time, stays and walking legs. */
function schedule() {
  let t = toMin(state.crawl.start_time || "20:00");
  const legs = stopLegs();
  return state.crawl.stops.map((s, i) => {
    const leg = i > 0 ? legs[i - 1] : null;
    if (i > 0) t += Math.ceil(leg ? leg.walk_min : estimateWalk(state.crawl.stops[i - 1].bar, s.bar));
    const arrive = t;
    t += s.stay_min;
    return { arrive: toHHMM(arrive), leave: toHHMM(t), leg };
  });
}
const estimateWalk = (a, b) => (haversine(a.lat, a.lon, b.lat, b.lon) * 1.3) / 80;

function renderTotals() {
  const stops = state.crawl.stops;
  const totals = $("#totals");
  if (!stops.length) { totals.hidden = true; return; }
  const times = schedule();
  const walk = stops.slice(1).reduce((sum, s, i) => sum + (stopLegs()[i]?.walk_min ?? estimateWalk(stops[i].bar, s.bar)), 0);
  totals.hidden = false;
  totals.innerHTML = `<b>${stops.length}</b> stop${stops.length > 1 ? "s" : ""} · <b>${Math.round(walk)} min</b> walking · ${esc(state.crawl.start_time)}–<b>${times[times.length - 1].leave}</b>`
    + (stops.length > 1 && !state.route ? ' <span class="muted-inv">(routing…)</span>' : "");
}

// ------------------------------------------------------------------ directions
function renderDirections() {
  const ol = $("#directions");
  const stops = state.crawl.stops;
  const times = schedule();
  const legs = state.route?.legs || [];
  const parts = [];
  const legBlock = (leg, i, fallbackMin, toName) => {
    const mins = Math.max(1, Math.round(leg ? leg.walk_min : fallbackMin));
    const steps = leg ? stepsHtml(leg, i, toName, state.activeStep) : '<li class="step muted">Finding the walking route…</li>';
    return `<li class="dir-leg"><details ${leg ? "open" : ""}><summary>Walk ${mins} min${leg ? ` · ${fmtDist(leg.distance_m)}` : ""}</summary><ol class="steps">${steps}</ol></details></li>`;
  };
  stops.forEach((s, i) => {
    if (i > 0) parts.push(legBlock(legs[i - 1], i - 1, estimateWalk(stops[i - 1].bar, s.bar), s.bar.name));
    parts.push(`<li class="dir-stop" data-stop="${i}" tabindex="0"><span class="num">${i + 1}</span><span class="info"><b>${esc(s.bar.name)}</b><span class="meta">${times[i].arrive}–${times[i].leave} · ${esc(kindLabel(s.bar.kind))}${s.bar.address ? ` · ${esc(s.bar.address)}` : ""}</span></span></li>`);
  });
  const end = state.crawl.end_leg;
  if (end && stops.length) {
    parts.push(legBlock(endLegRoute(), stops.length - 1, end.walk_min, end.name));
    parts.push(`<li class="dir-stop dir-end"><span class="num">🏁</span><span class="info"><b>${esc(end.name)}</b><span class="meta">End of the crawl</span></span></li>`);
  }
  if (state.route?.source === "estimate" && stops.length > 1) {
    parts.push('<li class="muted small">Street-by-street directions are unavailable right now (the free routing service didn\'t answer), so these are compass headings.</li>');
  }
  ol.innerHTML = parts.join("");
}

function onDirectionsClick(ev) {
  const step = ev.target.closest("[data-step]");
  const stop = ev.target.closest("[data-stop]");
  if (step) {
    const key = step.dataset.step;
    state.activeStep = state.activeStep === key ? null : key;
    const [li, si] = key.split(":").map(Number);
    const st = state.route?.legs?.[li]?.steps?.[si];
    document.querySelectorAll("#directions .step.active").forEach((e) => e.classList.remove("active"));
    if (state.activeStep) step.classList.add("active");
    drawCrawl();
    if (st && state.activeStep) crawlMap.focus(st.path?.length ? st.path : [[st.lat, st.lon]], 250);
    if (window.matchMedia("(max-width: 899px)").matches) $("#crawl-map").scrollIntoView({ behavior: "smooth", block: "nearest" });
  } else if (stop?.dataset.stop) {
    focusStop(Number(stop.dataset.stop));
  }
}

// ------------------------------------------------------------------ edit stops
function renderStops() {
  const ol = $("#stops");
  const stops = state.crawl.stops;
  const times = schedule();
  // A built crawl has no walk limit: the bars were picked on purpose.
  const maxWalk = state.crawl.origin === "build" ? Infinity : Number($("#suggest-form").max_walk_min.value) || Infinity;
  ol.innerHTML = "";
  stops.forEach((s, i) => {
    if (i > 0) {
      const leg = times[i].leg;
      const est = leg ? leg.walk_min : estimateWalk(stops[i - 1].bar, s.bar);
      const dist = leg ? leg.distance_m : haversine(stops[i - 1].bar.lat, stops[i - 1].bar.lon, s.bar.lat, s.bar.lon) * 1.3;
      ol.appendChild(legRow(`🚶 ${Math.max(1, Math.round(est))} min · ${fmtDist(dist)}${leg ? "" : " (estimate)"}`, est > maxWalk));
    }
    const li = stopRow(i + 1, s.bar.name, `${esc(kindLabel(s.bar.kind))} · ${times[i].arrive}–${times[i].leave}`, {
      extra: `<div class="meta stay">Stay <input type="number" min="5" max="300" step="5" value="${s.stay_min}" inputmode="numeric" aria-label="Minutes at ${esc(s.bar.name)}"> min</div>`,
      buttons: `<button class="swap" type="button" title="Find a bar to swap in" aria-label="Find a swap for ${esc(s.bar.name)}">Swap</button>`,
    });
    li.querySelector(".swap").onclick = () => openSwap(i);
    if (state.swap?.index === i) li.classList.add("swapping");
    li.querySelector(".rm").onclick = () => removeStop(i);
    swipeToRemove(li, () => removeStop(i));
    li.querySelector(".name").onclick = () => focusStop(i);
    li.querySelector("input").onchange = (ev) => {
      s.stay_min = Math.max(5, Number(ev.target.value) || defaultStay());
      state.crawl.id = null;
      persistCrawl();
      renderAll();
    };
    ol.appendChild(li);
  });
  sortable(ol, (from, to) => (from === to ? renderStops() : moveStopTo(from, to)));
  $("#stops-empty").hidden = stops.length > 0;
  $("#save-btn").disabled = stops.length === 0;
}

function switchTab(name) {
  document.querySelectorAll("#screen-crawl .tab").forEach((t) => {
    t.classList.toggle("active", t.dataset.tab === name);
    t.setAttribute("aria-selected", String(t.dataset.tab === name));
  });
  $("#tab-route").hidden = name !== "route";
  $("#tab-edit").hidden = name !== "edit";
  if (name === "route") closeSwap();
}

function persistCrawl() {
  const { id, title, date, start_time, stops, end_leg, origin } = state.crawl;
  localStorage.setItem(LS_CRAWL, JSON.stringify({ id, title, date, start_time, stops, end_leg, origin, city: state.city?.id }));
}

/** Convert to the API's Crawl shape (with arrive/leave times). */
function crawlForApi() {
  const times = schedule();
  const stops = state.crawl.stops;
  const legs = stopLegs();
  return {
    id: state.crawl.id,
    title: state.crawl.title || "My bar crawl",
    city: state.city?.id ?? null,
    date: state.crawl.date || null,
    start_time: state.crawl.start_time,
    total_walk_min: legs.length ? Math.round(legs.reduce((sum, l) => sum + l.walk_min, 0) * 10) / 10 : null,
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

// ------------------------------------------------------------------ save + share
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
/** The form whose "Who decides changes?" and Payments settings this crawl uses. */
const settingsForm = () => (state.crawl.origin === "build" ? $("#build-form") : $("#suggest-form"));
const chosenVotingMode = (f = settingsForm()) => f.querySelector("input[name=voting_mode]:checked")?.value || "suggestion";

/** A form's Payments section, as share settings. */
function chosenPayments(f = settingsForm()) {
  return { rounds_on: f.rounds_on.checked, expenses_on: f.expenses_on.checked, currency: f.currency.value || "$" };
}

function renderPaymentsForm(f) {
  const p = chosenPayments(f);
  f.querySelector(".currency-label").hidden = !p.expenses_on;
  f.querySelector(".both-note").hidden = !(p.rounds_on && p.expenses_on);
}

function renderShareControls() {
  $("#save-btn").textContent = state.share ? "Save changes" : "Save & share";
  $("#decides-note").textContent = state.share
    ? "Who decides changes and the payment options can be switched on the shared page."
    : `When friends want changes, ${VOTING_LABELS[chosenVotingMode()]} (set when ${state.crawl.origin === "build" ? "building" : "planning"}).`;
}

/** Save the crawl. The first save creates a link for friends; later saves update that same link. */
async function saveCrawl() {
  try {
    const body = crawlForApi();
    let share = state.share;
    let info = null;
    if (share) {
      const latest = await api(`/api/crawls/${encodeURIComponent(share.crawl_id)}`, { headers: { "X-Edit-Token": share.edit_token } });
      const ids = (stops) => stops.map((s) => s.bar_id).join(",");
      if (state.serverStops != null && ids(latest.stops) !== state.serverStops
          && !confirm("Friends' votes changed this crawl's stops since you opened it. Save your version over theirs?")) return;
      await api(`/api/crawls/${encodeURIComponent(share.crawl_id)}`, {
        method: "PUT", body: { ...body, id: share.crawl_id }, headers: { "X-Edit-Token": share.edit_token },
      });
      try { info = await api(`/api/shared/${encodeURIComponent(share.slug)}`, { headers: { "X-Edit-Token": share.edit_token } }); } catch (_) {}
    } else {
      const saved = await api("/api/crawls", { method: "POST", body });
      info = await api(`/api/crawls/${encodeURIComponent(saved.id)}/share`, {
        method: "POST", body: { voting_mode: chosenVotingMode(), ...chosenPayments() },
      });
      share = { crawl_id: saved.id, slug: info.slug, edit_token: info.edit_token };
      setShare(share);
    }
    state.crawl.id = share.crawl_id;
    state.serverStops = body.stops.map((s) => s.bar_id).join(",");
    persistCrawl();
    showShareBox(share, info?.join_code);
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

function showShareBox(share, joinCode) {
  const url = `${publicOrigin}/c/${encodeURIComponent(share.slug)}`;
  const organiserUrl = `${url}?edit=${encodeURIComponent(share.edit_token)}`;
  const box = $("#share");
  box.hidden = false;
  box.innerHTML = `
    <div><b>Saved.</b> Send friends the link (no account needed):</div>
    <div class="share-link"><a href="${esc(url)}" target="_blank" rel="noopener">${esc(url)}</a></div>
    ${joinCode ? `<div>Or they can type this code under <b>Join a crawl</b>: <span class="join-code">${esc(joinCode)}</span></div>` : ""}
    <div class="row wrap"><button class="primary" id="share-send" type="button">Send to friends</button><a class="ghost-link" href="${esc(url)}" target="_blank" rel="noopener">Open RSVP page</a>${state.crawl.date ? `<a class="ghost-link" href="/c/${encodeURIComponent(share.slug)}/crawl.ics">Add to calendar</a>` : ""}</div>
    <details class="muted"><summary>Organiser link for your other devices (keep it private)</summary><div class="share-link">${esc(organiserUrl)}</div></details>
    ${isLocalOrigin(publicOrigin) ? '<div class="muted">This app is running on this computer only, so friends can\'t open the link. Start it with run-crawlr-public.bat to share it.</div>' : ""}`;
  box.querySelector("#share-send").onclick = async () => {
    const text = joinCode ? `Join my bar crawl: ${url} (code ${joinCode})` : `Join my bar crawl: ${url}`;
    if (navigator.share) { try { await navigator.share({ title: state.crawl.title || "Bar crawl", text, url }); return; } catch (_) {} }
    try { await navigator.clipboard.writeText(url); setStatus("Link copied.", "info", 3000); }
    catch (_) { prompt("Copy this link:", url); }
  };
}

// ------------------------------------------------------------------ add a bar by hand
function crawlCentre() {
  const stops = state.crawl.stops;
  if (stops.length) return [stops.reduce((a, s) => a + s.bar.lat, 0) / stops.length, stops.reduce((a, s) => a + s.bar.lon, 0) / stops.length];
  return state.city ? [state.city.center_lat, state.city.center_lon] : [0, 0];
}

let resultsSeq = 0;
async function renderResults() {
  const ul = $("#bar-results");
  const q = $("#bar-search").value.trim();
  if (!state.bars.length) { ul.innerHTML = '<li class="muted">Bars appear once a city is loaded.</li>'; return; }
  const [cLat, cLon] = crawlCentre();
  let ranked;
  const seq = ++resultsSeq;
  if (q) { // by name (forgiving accents and small typos), nearest first among equal matches
    try {
      const hits = await api(`/api/cities/${encodeURIComponent(state.city.id)}/bars/search?${new URLSearchParams({ q, lat: cLat, lon: cLon, limit: "30" })}`);
      ranked = hits.map((h) => ({ b: h.bar, d: h.distance_m ?? haversine(cLat, cLon, h.bar.lat, h.bar.lon) }));
    } catch (_) { ranked = []; }
    if (seq !== resultsSeq) return;
  } else {
    ranked = state.bars.map((b) => ({ b, d: haversine(cLat, cLon, b.lat, b.lon) })).sort((x, y) => x.d - y.d).slice(0, 30);
  }
  const inCrawl = new Set(state.crawl.stops.map((s) => s.bar_id));
  ul.innerHTML = "";
  if (!ranked.length) { ul.innerHTML = '<li class="muted">No bars match.</li>'; return; }
  for (const { b, d } of ranked) {
    const li = document.createElement("li");
    li.innerHTML = `
      <span class="dot" style="background:${kindColor(b.kind)}"></span>
      <div class="info">
        <div class="name">${esc(b.name)}</div>
        <div class="meta">${esc(kindLabel(b.kind))} · ${fmtDist(d)} from your crawl${b.address ? " · " + esc(b.address) : ""}</div>
      </div>
      <button type="button" ${inCrawl.has(b.id) ? "disabled" : ""}>${inCrawl.has(b.id) ? "Added" : "+ Add"}</button>`;
    li.querySelector("button").onclick = () => { addStop(b); renderResults(); };
    ul.appendChild(li);
  }
}

// ------------------------------------------------------------------ plan: suggestions
function renderKindChips() {
  const present = new Set(state.bars.map((b) => b.kind));
  const box = $("#kind-chips");
  const ticked = new Set([...box.querySelectorAll("input:checked")].map((i) => i.value));
  box.innerHTML = "";
  const shown = Object.keys(KINDS).filter((k) => present.has(k)); // old aliases never reach here: the server folds them
  for (const k of shown) {
    const label = document.createElement("label");
    label.className = "chip" + (ticked.has(k) ? " on" : "");
    label.title = KINDS[k].desc; // hover help on desktop; phones use the "?" list
    label.innerHTML = `<input type="checkbox" value="${k}" ${ticked.has(k) ? "checked" : ""}><span class="dot" style="background:${kindColor(k)}"></span>${esc(kindLabel(k))}`;
    label.querySelector("input").onchange = (e) => { label.classList.toggle("on", e.target.checked); renderSplit(); syncPreviewTypes(); };
    box.appendChild(label);
  }
  // The "?" next to Bar type lists what each shown kind means (works on tap, so phones get it too).
  $("#vibe-tip").innerHTML = '<dl class="kind-help">' + shown.map((k) =>
    `<dt><span class="dot" style="background:${kindColor(k)}"></span>${esc(kindLabel(k))}</dt><dd>${esc(KINDS[k].desc)}</dd>`).join("") + "</dl>";
  renderSplit();
}

// ------------------------------------------------------------------ plan: vibe split
// With 2 to SPLIT_MAX vibes ticked, a bar split between them sets how much of each kind to
// aim for. Shares are whole percents. With more kinds than stops the shares still decide
// which kinds get the stops.
const split = { kinds: [], shares: {} };
const PLURAL = (k, n) => {
  const label = kindLabel(k);
  const l = /^[A-Z][a-z]/.test(label) ? label[0].toLowerCase() + label.slice(1) : label; // keep "LGBTQ+"
  if (n === 1) return l;
  return { craft_beer: "craft beer spots", bar_grill: "bars & grills" }[k] || l + "s";
};

/** True for colours light enough to need ink text on top. */
function isLight(hex) {
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.18;
}

function splitStops() { return Math.max(2, Math.min(10, Number($("#suggest-form").stops.value) || 4)); }
const SPLIT_MAX = 6; // past this the bar gets too crowded on a phone
const SPLIT_MIN = 10; // smallest share a kind can be dragged down to

/** Whole stops per kind for the current split (largest remainder, as the planner does). */
function splitCounts() {
  const n = splitStops();
  const raw = split.kinds.map((k) => ({ k, v: split.shares[k] / 100 * n }));
  raw.forEach((r) => { r.c = Math.floor(r.v); });
  let left = n - raw.reduce((a, r) => a + r.c, 0);
  [...raw].sort((a, b) => (b.v - b.c) - (a.v - a.c)).forEach((r) => { if (left > 0) { r.c++; left--; } });
  return raw;
}

function evenSplit(kinds) {
  split.kinds = kinds;
  split.shares = {};
  const each = Math.floor(100 / kinds.length);
  const extra = 100 - each * kinds.length; // spread any leftover percent, one each from the first kind
  kinds.forEach((k, i) => { split.shares[k] = each + (i < extra ? 1 : 0); });
}

function renderSplit() {
  const ticked = [...document.querySelectorAll("#kind-chips input:checked")].map((i) => i.value);
  const wrap = $("#vibe-split"), note = $("#split-note");
  const usable = ticked.length >= 2 && ticked.length <= SPLIT_MAX;
  wrap.hidden = !usable;
  note.hidden = ticked.length <= SPLIT_MAX;
  note.textContent = `Tick up to ${SPLIT_MAX} types to set how much of each. With ${ticked.length}, the stops come from these in any mix.`;
  if (!usable) { split.kinds = []; return; }
  const same = ticked.length === split.kinds.length && ticked.every((k) => split.kinds.includes(k));
  if (!same) evenSplit(ticked);
  drawSplit();
}

function drawSplit() {
  const bar = $("#split-bar");
  bar.innerHTML = "";
  const px = (pct) => pct / 100 * (bar.clientWidth || 320); // room for a segment's text, beside the handles
  let acc = 0;
  split.kinds.forEach((k, i) => {
    const seg = document.createElement("div");
    const pct = split.shares[k];
    seg.className = "split-seg" + (isLight(kindColor(k)) ? " light" : "");
    seg.style.width = pct + "%";
    seg.style.background = kindColor(k);
    seg.innerHTML = (px(pct) >= 66 ? `<b>${pct}%</b>` : "") + (px(pct) >= 96 ? `<span>${esc(kindLabel(k))}</span>` : "");
    seg.title = `${kindLabel(k)} ${pct}%`;
    bar.appendChild(seg);
    acc += pct;
    if (i < split.kinds.length - 1) {
      const h = document.createElement("button");
      h.type = "button";
      h.className = "split-handle";
      h.style.left = acc + "%";
      h.setAttribute("aria-label", `Split between ${kindLabel(k)} and ${kindLabel(split.kinds[i + 1])}. Use arrow keys.`);
      h.innerHTML = "<span aria-hidden=true>⋮</span>";
      h.addEventListener("pointerdown", (e) => startSplitDrag(e, i));
      h.addEventListener("keydown", (e) => {
        const d = { ArrowLeft: -5, ArrowDown: -5, ArrowRight: 5, ArrowUp: 5 }[e.key];
        if (!d) return;
        e.preventDefault();
        moveDivider(i, split.shares[split.kinds[i]] + d);
        bar.querySelectorAll(".split-handle")[i].focus();
      });
      bar.appendChild(h);
    }
  });
  $("#split-legend").innerHTML = split.kinds.map((k) =>
    `<li><span class="dot" style="background:${kindColor(k)}"></span>${esc(kindLabel(k))} <b>${split.shares[k]}%</b></li>`).join("");
  $("#split-sum").innerHTML = `On a ${splitStops()}-bar crawl that's about <b>` +
    splitCounts().filter((r) => r.c).map((r) => `${r.c} ${esc(PLURAL(r.k, r.c))}`).join(", ") + "</b>.";
}

/** Set the left kind of divider i to `left` percent, taking the difference from its right neighbour. */
function moveDivider(i, left) {
  const a = split.kinds[i], b = split.kinds[i + 1];
  const pair = split.shares[a] + split.shares[b], min = SPLIT_MIN;
  if (pair < 2 * min) return;
  left = Math.max(min, Math.min(pair - min, Math.round(left)));
  if (left === split.shares[a]) return;
  split.shares[a] = left;
  split.shares[b] = pair - left;
  drawSplit();
}

function startSplitDrag(e, i) {
  if (e.pointerType === "mouse" && e.button !== 0) return;
  e.preventDefault();
  const bar = $("#split-bar");
  const rect = bar.getBoundingClientRect();
  const before = split.kinds.slice(0, i).reduce((a, k) => a + split.shares[k], 0);
  bar.classList.add("dragging");
  const move = (ev) => {
    const x = (ev.clientX - rect.left) / rect.width * 100 - before;
    moveDivider(i, Math.round(x / 5) * 5);
  };
  const up = () => {
    bar.classList.remove("dragging");
    window.removeEventListener("pointermove", move);
    window.removeEventListener("pointerup", up);
    window.removeEventListener("pointercancel", up);
  };
  window.addEventListener("pointermove", move);
  window.addEventListener("pointerup", up);
  window.addEventListener("pointercancel", up);
}

/** Preferences shared by suggestions and swaps, read from the plan form. */
function planningPrefs() {
  const f = $("#suggest-form");
  const ticked = [...f.querySelectorAll("#kind-chips input:checked")].map((i) => i.value);
  const prefs = {
    max_walk_min: Number(f.max_walk_min.value) || 10,
    max_total_walk_min: f.max_total_walk_min.value ? Number(f.max_total_walk_min.value) : null,
    start_time: f.start_time.value || "20:00",
    minutes_per_stop: defaultStay(),
    vibes: ticked.length ? ticked : null,
    kinds: ticked.length ? ticked : null, // ticked kinds are the only ones suggested
    vibe_shares: split.kinds.length && !$("#vibe-split").hidden
      ? Object.fromEntries(split.kinds.map((k) => [k, split.shares[k] / 100])) : null,
  };
  if (f.date.value) prefs.date = f.date.value;
  return prefs;
}

const whereChoice = () => $("#suggest-form").querySelector("input[name=where]:checked").value;

function currentPosition() {
  return new Promise((resolve, reject) => {
    if (!navigator.geolocation) { reject(new Error("This browser can't share your location")); return; }
    navigator.geolocation.getCurrentPosition(
      (p) => resolve({ lat: p.coords.latitude, lon: p.coords.longitude }),
      (e) => reject(new Error(e.code === 1 ? "Location is blocked for this site" : e.message)),
      { enableHighAccuracy: false, timeout: 15000, maximumAge: 60000 });
  });
}

async function runSuggest(ev) {
  ev.preventDefault();
  const f = ev.target;
  const submit = f.querySelector("button[type=submit]");
  submit.disabled = true;
  const out = $("#suggestions");
  try {
    if (!(await ensureCity())) return;
    const prefs = planningPrefs();
    prefs.stops = Number(f.stops.value);
    const where = whereChoice();
    const radius = Number(f.area_radius_m.value);
    if (where === "draw") {
      const a = state.drawnArea;
      if (!a) { setStatus("Draw your area on the map first (Draw a shape or Circle).", "error", 6000); return; }
      if (a.type === "circle") Object.assign(prefs, { area_lat: a.lat, area_lon: a.lon, area_radius_m: Math.min(20000, Math.max(100, Math.round(a.radius))) });
      else prefs.area_polygon = a.points.map(([lat, lon]) => [Math.round(lat * 1e6) / 1e6, Math.round(lon * 1e6) / 1e6]);
    } else if (where === "city") {
      Object.assign(prefs, { area_lat: state.city.center_lat, area_lon: state.city.center_lon, area_radius_m: radius });
    } else if (where === "me") {
      let me;
      try { me = await currentPosition(); } catch (e) { setStatus(`${e.message}. Pick a neighbourhood instead.`, "error", 6000); return; }
      Object.assign(prefs, { area_lat: me.lat, area_lon: me.lon, area_radius_m: radius });
    } else {
      if (!state.wherePick && f.where_query.value.trim()) await findWhere();
      if (!state.wherePick) { setStatus("Type a neighbourhood or address under Where?, or pick Anywhere central.", "error", 6000); return; }
      const w = state.wherePick;
      if (where === "place") Object.assign(prefs, { area_lat: w.lat, area_lon: w.lon, area_radius_m: radius });
      else Object.assign(prefs, { start_lat: w.lat, start_lon: w.lon });
    }
    const endKind = f.querySelector("input[name=end_kind]:checked").value;
    if (endKind === "subway") prefs.end = { kind: "subway" };
    else if (endKind === "address") {
      if (!state.endPick && f.end_address.value.trim()) await findEndAddress();
      if (!state.endPick) { setStatus("Type your end address first (Plan end destination).", "error", 6000); return; }
      prefs.end = state.endPick;
    }
    out.innerHTML = '<p class="muted">Finding crawls…</p>';
    out.scrollIntoView({ behavior: "smooth", block: "start" });
    try {
      state.suggestions = await api("/api/suggest", { method: "POST", body: { city_id: state.city.id, prefs } });
    } catch (e) {
      out.innerHTML = `<p class="status error">${esc(e.message)}</p>`;
      return;
    }
    syncPreviewTypes({ redraw: false });
    renderSuggestions();
  } finally {
    submit.disabled = false;
  }
}

/** The plan previews show the bar types ticked in the plan form, following the ticks as they
    change; each preview's Nearby bars chips can still widen that until the next tick. Picking a
    crawl copies this onto the crawl map's own filter. */
function syncPreviewTypes({ redraw = true } = {}) {
  const ticked = new Set([...document.querySelectorAll("#kind-chips input:checked")].map((i) => kindKey(i.value)));
  state.previewHidden = new Set(ticked.size ? state.bars.map((b) => kindKey(b.kind)).filter((k) => !ticked.has(k)) : []);
  if (redraw) previews.forEach((_, i) => drawSuggestion(i));
}

function renderSuggestions() {
  const out = $("#suggestions");
  previews.length = 0;
  if (!state.suggestions.length) {
    out.innerHTML = '<p class="muted">No crawl fits those limits here. Try a longer max walk, fewer bars, a bigger area, more bar types, or a different end destination.</p>';
    return;
  }
  out.innerHTML = '<h2 class="section-title">Pick a crawl</h2>';
  state.suggestions.forEach((sug, i) => {
    const card = document.createElement("div");
    card.className = "card suggestion";
    card.innerHTML = `
      <div class="sug-head"><h4>Option ${i + 1}</h4><span class="muted sug-sum"></span></div>
      ${sug.where ? `<p class="sug-where">${esc(sug.where)}</p>` : ""}
      <div class="sug-map-wrap"><div class="sug-map"></div><div class="sug-filter"></div></div>
      <p class="muted small sug-tip" hidden>Tap a dot to see the bar, or a walk to add one. Two fingers move the map.</p>
      <div class="sug-body"></div>
      <button type="button" class="primary use">Use this crawl</button>`;
    card.querySelector(".use").onclick = () => useSuggestion(i);
    out.appendChild(card);
    // The preview is a small map in a scrolling list, so it doesn't pan or zoom, but its
    // white dots and walks add bars to this option just like on the crawl map.
    const p = { card, map: null, nearby: [], filter: makeNearbyFilter(card.querySelector(".sug-filter"), () => state.previewHidden) };
    const stopBars = () => state.suggestions[i].stops.map((s) => s.bar);
    const add = (bar, pos) => addToSuggestion(i, bar, pos);
    p.map = CrawlMap.create(card.querySelector(".sug-map"), {
      interactive: false,
      cooperative: true,
      label: `Map of option ${i + 1}`,
      onStop: (n) => { const li = card.querySelectorAll(".sug-stops > li.stop")[n]; if (li) flash(li); },
      onNearby: (n) => barInfo(stopBars(), p.nearby[n], add),
      onEdgeDrop: (leg, n) => add(p.nearby[n], leg + 1),
      onEdgeMenu: (leg) => edgeMenu(stopBars(), p.nearby, leg, add),
      onStopRemove: (n) => removeFromSuggestion(i, n),
      onNearbyCluster: (members) => clusterMenu(stopBars(), members.map((n) => p.nearby[n]), add),
    });
    previews.push(p);
    drawSuggestion(i, { refit: true });
  });
  loadPreviewRoads();
}

/** Fill one "Pick a crawl" card and its map from state.suggestions[i]. */
function drawSuggestion(i, { refit = false } = {}) {
  const sug = state.suggestions[i], p = previews[i];
  const walk = sug.stops.reduce((sum, s) => sum + (s.walk_min_from_prev || 0), 0);
  p.card.querySelector(".sug-sum").textContent = `${sug.stops.length} bars · ~${Math.round(walk)} min walking`;
  p.card.querySelector(".sug-body").innerHTML = `
    <ol class="stops sug-stops"></ol>
    ${sug.end_leg ? `<p class="end-leg">🏁 Then about ${Math.max(1, Math.round(sug.end_leg.walk_min))} min walk to ${esc(sug.end_leg.name)}</p>` : ""}
    ${sug.added?.length || sug.removed?.length || sug.reordered
    // The planner's reasons describe the option as suggested, so an edited one shows what changed instead.
    ? `<p class="sug-added">${[sug.added?.length && `You added ${esc(sug.added.join(", "))}.`, sug.removed?.length && `You removed ${esc(sug.removed.join(", "))}.`, sug.reordered && "You changed the order."].filter(Boolean).join(" ")} Times and walks are estimates until you use this crawl.</p>`
    : `<ul class="reasons">${sug.reasons.map((r) => `<li>${esc(r)}</li>`).join("")}</ul>`}`;
  const ol = p.card.querySelector(".sug-stops");
  sug.stops.forEach((s, n) => {
    if (n > 0) ol.appendChild(legRow(`🚶 ~${Math.max(1, Math.round(s.walk_min_from_prev || 0))} min`));
    const li = stopRow(n + 1, s.bar.name, `${esc(kindLabel(s.bar.kind))} · ${s.arrive_at}`, { compact: true });
    li.querySelector(".rm").onclick = () => removeFromSuggestion(i, n);
    swipeToRemove(li, () => removeFromSuggestion(i, n));
    ol.appendChild(li);
  });
  sortable(ol, (from, to) => (from === to ? drawSuggestion(i) : moveInSuggestion(i, from, to)), () => previews[i]?.card.querySelector(".sug-stops"));
  const stops = sug.stops.map((s) => ({ lat: s.bar.lat, lon: s.bar.lon, name: s.bar.name }));
  const all = barsNear(sug.stops.map((s) => s.bar), PREVIEW_NEARBY_M, 60);
  p.nearby = p.filter.apply(all);
  p.card.querySelector(".sug-tip").hidden = !all.length;
  // Straight lines here are expected, so they're drawn solid rather than dashed like an unrouted crawl.
  p.map.update({ stops, route: stops.map((s) => [s.lat, s.lon]), estimated: false, preview: true,
    nearby: p.nearby.map((b) => ({ ...b, color: kindColor(b.kind) })),
    end: sug.end_leg ? { lat: sug.end_leg.lat, lon: sug.end_leg.lon, name: sug.end_leg.name } : null }, { refit });
}

// Previews show nearby bars a little closer in than the crawl map: they are small.
const PREVIEW_NEARBY_M = 400;

/** Add a bar to one option before it is picked, with rough times (the crawl map routes it properly). */
function addToSuggestion(i, bar, pos) {
  const sug = state.suggestions[i];
  if (!bar || sug.stops.some((s) => s.bar_id === bar.id)) return;
  closeMapMenu();
  const start = sug.stops[0]?.arrive_at || $("#start-time")?.value || "20:00";
  sug.stops.splice(pos, 0, { bar_id: bar.id, bar });
  (sug.added ||= []).push(bar.name);
  retimeSuggestion(sug, pos, start);
  drawSuggestion(i, { refit: true });
  setStatus(`Added ${bar.name} to option ${i + 1} as stop ${pos + 1}.`, "info", 3000);
}

/** Move one option's stop from one position to another, with undo. */
function moveInSuggestion(i, from, to) {
  const sug = state.suggestions[i];
  const before = structuredClone(sug);
  const start = sug.stops[0].arrive_at || $("#start-time")?.value || "20:00";
  const [stop] = sug.stops.splice(from, 1);
  sug.stops.splice(to, 0, stop);
  sug.reordered = true;
  retimeSuggestion(sug, 0, start, { all: true });
  drawSuggestion(i, { refit: true });
  toast(`Moved ${stop.bar.name} to stop ${to + 1}`, () => {
    state.suggestions[i] = before;
    drawSuggestion(i, { refit: true });
  });
}

/** Take stop n out of one option (an option keeps at least 2 bars), with undo. */
function removeFromSuggestion(i, n) {
  const sug = state.suggestions[i], stop = sug.stops[n];
  if (!stop) return;
  if (sug.stops.length <= 2) { toast("A crawl needs at least 2 bars."); drawSuggestion(i); return; }
  const before = structuredClone(sug);
  const start = sug.stops[0].arrive_at || $("#start-time")?.value || "20:00";
  sug.stops.splice(n, 1);
  const name = stop.bar.name;
  if (sug.added?.includes(name)) sug.added = sug.added.filter((x) => x !== name);
  else (sug.removed ||= []).push(name);
  retimeSuggestion(sug, n, start, { removed: true });
  drawSuggestion(i, { refit: true });
  toast(`Removed ${name} from option ${i + 1}`, () => {
    state.suggestions[i] = before;
    drawSuggestion(i, { refit: true });
  });
}

/** After stop pos went in: estimate the walks next to it (straight line x1.3 at 80 m/min,
    as the planner estimates) and shift every arrival and leaving time. */
function retimeSuggestion(sug, pos, start, { removed = false, all = false } = {}) {
  const st = sug.stops;
  const walkMin = (a, b) => (haversine(a.lat, a.lon, b.lat, b.lon) * 1.3) / 80;
  // Inserting at pos changes the walks into pos and pos + 1; removing changes the one into pos.
  // A reorder (all) re-estimates every walk.
  for (const k of all ? st.keys() : removed ? [pos] : [pos, pos + 1]) {
    if (st[k]) st[k].walk_min_from_prev = k ? walkMin(st[k - 1].bar, st[k].bar) : null;
  }
  if (sug.end_leg && (all || pos >= st.length - (removed ? 0 : 1))) sug.end_leg.walk_min = walkMin(st[st.length - 1].bar, sug.end_leg);
  let t = toMin(start);
  st.forEach((s, k) => {
    const stay = s.arrive_at && s.leave_at ? ((toMin(s.leave_at) - toMin(s.arrive_at) + 1440) % 1440) || defaultStay() : defaultStay();
    if (k) t += s.walk_min_from_prev || 0;
    s.arrive_at = toHHMM(t);
    s.leave_at = toHHMM(t + stay);
    t += stay;
  });
}

// Suggestion previews share one streets request for all options.
const previews = [];
async function loadPreviewRoads() {
  const pts = state.suggestions.flatMap((sug) => [...sug.stops.map((s) => [s.bar.lat, s.bar.lon]), ...(sug.end_leg ? [[sug.end_leg.lat, sug.end_leg.lon]] : [])]);
  if (!pts.length) return;
  const [[s, w], [n, e]] = CrawlMap.bounds(pts, 400);
  const mine = previews.slice();
  try {
    const roads = await api(`/api/map/roads?south=${s}&west=${w}&north=${n}&east=${e}`);
    mine.forEach((p) => p.map.update({ roads }));
  } catch (err) {
    console.warn("preview streets failed", err); // e.g. options spread over a very big area: no streets
  }
}

function useSuggestion(i) {
  const sug = state.suggestions[i];
  if (state.crawl.stops.length && !confirm("Replace your current crawl with this one?")) return;
  closeSwap();
  // The crawl map starts with the same bar types the previews were showing.
  state.nearbyHidden.clear();
  setKindsHidden([...state.previewHidden], true);
  state.crawl = { id: null, title: state.crawl.title, date: $("#suggest-form").date.value || state.crawl.date || null,
    start_time: sug.stops[0]?.arrive_at || "20:00", stops: stopsFromApi(sug.stops), end_leg: sug.end_leg || null, origin: "plan" };
  $("#start-time").value = state.crawl.start_time;
  $("#crawl-date").value = state.crawl.date || "";
  switchTab("route");
  go("crawl");
  crawlChanged({ fit: true });
}

// ------------------------------------------------------------------ address lookups
/** Look up a typed address/neighbourhood in the loaded city; calls done(pick or null). */
async function lookUp(q, outEl, prefix, done) {
  if (!q) return;
  if (!(await ensureCity())) return;
  outEl.hidden = false;
  outEl.textContent = "Looking it up…";
  try {
    const hits = await api(`/api/cities/${encodeURIComponent(state.city.id)}/geocode?q=${encodeURIComponent(q)}`);
    if (!hits.length) { done(null); outEl.textContent = `Nothing found for "${q}" in ${state.city.name}.`; return; }
    const h = hits[0];
    done({ label: h.name, lat: h.lat, lon: h.lon });
    outEl.textContent = `${prefix}: ${h.display_name}`;
  } catch (e) {
    done(null);
    outEl.textContent = `Lookup failed: ${e.message}`;
  }
}

function findEndAddress() {
  return lookUp($("#suggest-form").end_address.value.trim(), $("#end-address-found"), "End near",
    (p) => { state.endPick = p && { kind: "address", ...p }; });
}

function findWhere() {
  return lookUp($("#suggest-form").where_query.value.trim(), $("#where-found"), whereChoice() === "start" ? "Start at" : "Crawl around",
    (p) => { state.wherePick = p; if (p && whereChoice() === "draw") openAreaPicker(); });
}

// ------------------------------------------------------------------ draw the area on a map
let areaMap = null;
const areaRoads = new Map(); // road id -> road, gathered as the map is moved around

function areaFrame() {
  const centre = state.wherePick || (state.city && { lat: state.city.center_lat, lon: state.city.center_lon });
  return centre ? { lat: centre.lat, lon: centre.lon, radius: 1200 } : null;
}

function openAreaPicker() {
  const frame = areaFrame();
  if (!frame) return;
  if (!areaMap) {
    areaMap = CrawlMap.create($("#area-map"), {
      label: "Map to draw the crawl area on",
      onDraw: (area) => { state.drawnArea = area; setDrawMode(null); renderAreaHint(); },
      onView: loadAreaRoads,
    });
  }
  const b = state.city.bbox;
  const cityWidth = (b.east - b.west) * 111320 * Math.cos(((b.north + b.south) / 2) * Math.PI / 180);
  areaMap.update({ frame, bars: state.bars, area: state.drawnArea, roads: areaRoadList(), maxView: cityWidth * 1.2 }, { refit: true });
  const city = state.city;
  $("#area-map").classList.add("cm-loading-city");
  loadOverview(city).then((ov) => {
    $("#area-map").classList.remove("cm-loading-city");
    if (!ov || state.city !== city) return;
    areaOverview = ov;
    areaMap.update({ roads: areaRoadList(), water: ov.water, places: ov.places });
  });
}

let areaOverview = null;
/** The city's major roads plus any detailed streets loaded for the current view. */
function areaRoadList() {
  const all = new Map((areaOverview?.roads || []).map((r) => [r.id, r]));
  for (const [id, r] of areaRoads) all.set(id, r);
  return [...all.values()];
}

async function loadAreaRoads(box) {
  const km2 = ((box.north - box.south) * 111.32) * ((box.east - box.west) * 111.32 * Math.cos(((box.north + box.south) / 2) * Math.PI / 180));
  if (km2 > 30) return; // zoomed far out: just the bars, no streets
  try {
    const roads = await api(`/api/map/roads?south=${box.south}&west=${box.west}&north=${box.north}&east=${box.east}`);
    const before = areaRoads.size;
    for (const r of roads) areaRoads.set(r.id, r);
    if (areaRoads.size > 12000) { const keep = roads.map((r) => [r.id, r]); areaRoads.clear(); keep.forEach(([k, v]) => areaRoads.set(k, v)); }
    if (areaRoads.size !== before) areaMap.update({ roads: areaRoadList() });
  } catch (err) {
    console.warn("area streets failed", err);
  }
}

function setDrawMode(m) {
  areaMap?.setMode(m);
  document.querySelectorAll("[data-draw]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.draw === m)));
  renderAreaHint(m);
}

function renderAreaHint(m = null) {
  const hint = $("#area-hint");
  if (m === "shape") hint.innerHTML = "Trace around the area with your finger or mouse. Let go to finish.";
  else if (m === "circle") hint.innerHTML = "Press in the middle of the area and drag outwards. Let go to finish.";
  else if (state.drawnArea) hint.innerHTML = "<b>Area set.</b> Only bars inside it are used. Draw again to change it.";
  else hint.innerHTML = "Drag to move the map; pinch or scroll to zoom. Then tap <b>Draw a shape</b> and trace your area, or <b>Circle</b> and drag out from the middle.";
}

// ------------------------------------------------------------------ swap a stop
async function openSwap(i) {
  if (!state.city) { setStatus("Load the crawl's city first (Plan, then type the city).", "error", 5000); return; }
  const stop = state.crawl.stops[i];
  state.swap = { index: i, options: null, kinds: new Set(), shown: [], topCount: 0 };
  $("#swap-panel").hidden = false;
  $("#swap-title").textContent = `Swap stop ${i + 1}: ${stop.bar.name}`;
  $("#swap-list").innerHTML = '<li class="muted">Finding bars that fit…</li>';
  $("#swap-kinds").innerHTML = "";
  renderStops();
  drawCrawl();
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
  renderStops();
  drawCrawl();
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
  const list = sw.options.filter((o) => (!sw.kinds.size || sw.kinds.has(o.bar.kind)) && (o.fits || $("#swap-show-all").checked));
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
  if (!top.length && !rest.length) {
    ul.innerHTML = '<li class="muted">No bar fits this spot. Tick "Near misses", allow a longer walk, or try moving the stop.</li>';
  }
  const all = [...top, ...rest];
  sw.shown = all.slice(0, 40);
  sw.topCount = top.length;
  all.forEach((o, n) => {
    const isTop = n < top.length;
    const b = o.bar;
    const walks = [o.walk_from_prev_min != null ? `${Math.round(o.walk_from_prev_min)} min from previous` : null,
      o.walk_to_next_min != null ? `${Math.round(o.walk_to_next_min)} min to next` : null].filter(Boolean).join(", ");
    const extra = o.added_walk_min > 0.5 ? ` · +${Math.round(o.added_walk_min)} min walking` : o.added_walk_min < -0.5 ? ` · ${Math.round(o.added_walk_min)} min walking` : "";
    const li = document.createElement("li");
    if (!o.fits) li.className = "miss";
    li.innerHTML = `
      <span class="swap-num ${isTop ? "top" : ""}">${n + 1}</span>
      <div class="info">
        <div class="name">${isTop ? '<span class="badge">Best match</span>' : ""}${esc(b.name)}</div>
        <div class="meta">${esc(kindLabel(b.kind))} · ${Math.round(o.match)}% match · ${walks}${extra}${o.fits ? "" : " · over your walk limit"}${o.open_status === false ? " · closed then" : ""}</div>
      </div>
      <button type="button">Swap in</button>`;
    li.querySelector("button").onclick = () => applySwap(b);
    li.querySelector(".info").onclick = () => crawlMap.focus([[b.lat, b.lon]], 300);
    ul.appendChild(li);
  });
  drawCrawl();
  const cur = state.crawl.stops[sw.index].bar;
  crawlMap.focus([[cur.lat, cur.lon], ...all.slice(0, 8).map((o) => [o.bar.lat, o.bar.lon])], 300);
}

function applySwap(bar) {
  const i = state.swap.index;
  const old = state.crawl.stops[i];
  state.crawl.stops[i] = { bar_id: bar.id, bar, stay_min: old.stay_min };
  state.crawl.id = null;
  closeSwap();
  crawlChanged();
}


// ------------------------------------------------------------------ build your own
/* For people who already know their bars: search by name, add one at a time (no stop
   count up front), reorder, then "Show the crawl" hands the list to the crawl screen,
   which gives it the same map, directions, sharing and payments as a planned crawl. */

function setDraft(bars) {
  state.draft = bars;
  localStorage.setItem(LS_DRAFT, JSON.stringify(bars));
  renderBuild();
}

/** Clone the plan form's "Who decides changes?" and Payments sections into the Build form. */
function setUpBuildForm() {
  const box = $("#build-settings");
  for (const fs of $("#suggest-form").querySelectorAll(".share-settings")) box.appendChild(fs.cloneNode(true));
  const f = $("#build-form");
  f.addEventListener("submit", (e) => { e.preventDefault(); showBuiltCrawl(); });
  f.city.addEventListener("change", buildCity);
  f.city.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); buildCity(); } });
  const q = $("#build-search");
  let timer = null;
  q.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(runBuildSearch, 150); });
  q.addEventListener("keydown", (e) => {
    if (e.key !== "Enter") return;
    e.preventDefault(); // Enter adds the top match, ready for the next name
    clearTimeout(timer);
    runBuildSearch().then(() => { const first = buildHits.find((h) => !draftHas(h.bar)); if (q.value.trim() && first) addToDraft(first.bar); });
  });
  $("#build-order").addEventListener("click", shortestOrder);
}

async function buildCity() {
  const typed = $("#build-form").city.value.trim();
  if (!typed || typed.toLowerCase() === state.city?.name.toLowerCase()) return;
  if (state.draft.length && !confirm(`Change city to ${typed}? The bars you picked will be cleared.`)) {
    $("#build-form").city.value = state.city?.name || "";
    return;
  }
  if (await loadCity(typed)) setDraft([]);
}

const draftHas = (bar) => state.draft.some((b) => b.id === bar.id);
let buildHits = []; // [{bar, distance_m}] last shown
let buildSeq = 0;

/** Where "nearest" is measured from: the last bar picked, else the city centre. */
function buildAnchor() {
  const last = state.draft[state.draft.length - 1];
  if (last) return [last.lat, last.lon];
  return state.city ? [state.city.center_lat, state.city.center_lon] : null;
}

async function runBuildSearch() {
  const q = $("#build-search").value.trim();
  const seq = ++buildSeq;
  if (!q || !state.city) { buildHits = []; renderBuildResults(); return; }
  const near = buildAnchor();
  const params = new URLSearchParams({ q, limit: "12" });
  if (near) { params.set("lat", near[0]); params.set("lon", near[1]); }
  try {
    const hits = await api(`/api/cities/${encodeURIComponent(state.city.id)}/bars/search?${params}`);
    if (seq !== buildSeq) return; // typed more since
    buildHits = hits;
  } catch (e) {
    if (seq !== buildSeq) return;
    buildHits = [];
    setStatus(`Search failed: ${e.message}`, "error", 4000);
  }
  renderBuildResults();
}

function renderBuildResults() {
  const ul = $("#build-results");
  const q = $("#build-search").value.trim();
  ul.innerHTML = "";
  if (!state.city) { ul.innerHTML = '<li class="muted">Type a city first, then search its bars.</li>'; return; }
  let hits = buildHits, title = "";
  if (!q) {
    // Nothing typed: once a bar is picked, offer the closest others to it.
    const last = state.draft[state.draft.length - 1];
    if (!last) return;
    title = `Close to ${last.name}`;
    hits = state.bars.filter((b) => !draftHas(b))
      .map((b) => ({ bar: b, distance_m: haversine(last.lat, last.lon, b.lat, b.lon) }))
      .sort((x, y) => x.distance_m - y.distance_m).slice(0, 3);
  } else if (!hits.length) {
    ul.innerHTML = `<li class="muted">No bar called “${esc(q)}” in ${esc(state.city.name)}. Check the spelling, or try part of the name.</li>`;
    return;
  }
  if (title) ul.insertAdjacentHTML("beforeend", `<li class="results-title muted small">${esc(title)}</li>`);
  const from = state.draft.length ? `from ${state.draft[state.draft.length - 1].name}` : "from the centre";
  for (const { bar: b, distance_m: d } of hits) {
    const added = draftHas(b);
    const li = document.createElement("li");
    li.innerHTML = `
      <span class="dot" style="background:${kindColor(b.kind)}"></span>
      <div class="info">
        <div class="name">${esc(b.name)}</div>
        <div class="meta">${esc(kindLabel(b.kind))}${b.address ? " · " + esc(b.address) : ""}${d != null ? ` · ${fmtDist(d)} ${esc(from)}` : ""}</div>
      </div>
      <button type="button" ${added ? "disabled" : ""}>${added ? "Added" : "+ Add"}</button>`;
    li.querySelector("button").onclick = () => addToDraft(b);
    ul.appendChild(li);
  }
}

function addToDraft(bar) {
  if (draftHas(bar)) return;
  if (state.draft.length >= 25) { setStatus("A crawl can have at most 25 bars.", "error", 4000); return; }
  setDraft([...state.draft, bar]);
  const q = $("#build-search");
  q.value = "";
  buildHits = [];
  renderBuildResults();
  setStatus(`Added ${bar.name}.`, "info", 2000);
  q.focus({ preventScroll: true });
}

const walkOf = (bars) => bars.slice(1).reduce((sum, b, i) => sum + estimateWalk(bars[i], b), 0);

/** Reorder to the least walking, keeping the first bar where the crawl starts. */
function shortestOrder() {
  const d = state.draft;
  if (d.length < 3) return;
  const before = walkOf(d);
  let best = bestOpenPath(d);
  if (walkOf(best) >= before - 0.5) { setStatus("This is already the shortest walk from your first bar.", "info", 3000); return; }
  setDraft(best);
  setStatus(`Reordered: about ${Math.round(before - walkOf(best))} min less walking.`, "info", 3000);
}

/** Shortest path through every bar starting at bars[0]: exact for up to 8 bars, else
    nearest-neighbour then 2-opt (good enough for a night out). */
function bestOpenPath(bars) {
  const [first, ...rest] = bars;
  if (rest.length <= 7) {
    let best = null, bestLen = Infinity;
    const permute = (path, left, len) => {
      if (len >= bestLen) return;
      if (!left.length) { best = path; bestLen = len; return; }
      for (let i = 0; i < left.length; i++) {
        const next = left[i];
        permute([...path, next], left.filter((_, j) => j !== i), len + estimateWalk(path[path.length - 1], next));
      }
    };
    permute([first], rest, 0);
    return best;
  }
  const path = [first], left = [...rest];
  while (left.length) {
    const at = path[path.length - 1];
    let k = 0;
    left.forEach((b, i) => { if (estimateWalk(at, b) < estimateWalk(at, left[k])) k = i; });
    path.push(left.splice(k, 1)[0]);
  }
  for (let improved = true; improved;) {
    improved = false;
    for (let i = 1; i < path.length - 1; i++) {
      for (let j = i + 1; j < path.length; j++) {
        const cand = [...path.slice(0, i), ...path.slice(i, j + 1).reverse(), ...path.slice(j + 1)];
        if (walkOf(cand) < walkOf(path) - 0.01) { path.splice(0, path.length, ...cand); improved = true; }
      }
    }
  }
  return path;
}

function renderBuild() {
  const f = $("#build-form");
  if (state.city && !f.city.value) f.city.value = state.city.name;
  const ol = $("#build-stops");
  const d = state.draft;
  ol.innerHTML = "";
  d.forEach((b, i) => {
    if (i > 0) ol.appendChild(legRow(`🚶 about ${Math.max(1, Math.round(estimateWalk(d[i - 1], b)))} min · ${fmtDist(haversine(d[i - 1].lat, d[i - 1].lon, b.lat, b.lon) * 1.3)}`));
    const li = stopRow(i + 1, b.name, `${esc(kindLabel(b.kind))}${b.address ? " · " + esc(b.address) : ""}`);
    const remove = () => {
      setDraft(d.filter((_, j) => j !== i));
      renderBuildResults();
      toast(`Removed ${b.name}`, () => { setDraft(d); renderBuildResults(); });
    };
    li.querySelector(".rm").onclick = remove;
    swipeToRemove(li, remove);
    ol.appendChild(li);
  });
  sortable(ol, (from, to) => {
    if (from === to) { renderBuild(); return; }
    const next = [...state.draft];
    next.splice(to, 0, ...next.splice(from, 1));
    setDraft(next);
  });
  $("#picked-title").textContent = d.length ? `Your bars (${d.length})` : "Your bars";
  $("#build-empty").hidden = d.length > 0;
  $("#build-order").hidden = d.length < 3;
  const total = $("#build-total");
  total.hidden = d.length < 2;
  if (d.length >= 2) total.textContent = `About ${Math.round(walkOf(d))} min walking in all (straight-line estimate; the real route comes next).`;
  const goBtn = $("#build-go");
  goBtn.disabled = d.length < 2;
  goBtn.textContent = d.length < 2 ? `Add ${2 - d.length} more bar${d.length ? "" : "s"}` : `Show the crawl (${d.length} bars)`;
  renderBuildResults();
}

/** Hand the picked bars to the crawl screen. */
function showBuiltCrawl() {
  const d = state.draft;
  if (d.length < 2) return;
  const current = state.crawl;
  const same = current.origin === "build" && current.stops.map((s) => s.bar_id).join(",") === d.map((b) => b.id).join(",");
  if (!same && current.stops.length && current.origin !== "build"
      && !confirm("Replace your current crawl with this one? A link you already shared keeps working.")) return;
  if (!same) {
    const keep = (id) => current.stops.find((s) => s.bar_id === id)?.stay_min; // stays already set on the crawl screen
    closeSwap();
    state.crawl = {
      id: null,
      title: current.origin === "build" ? current.title : "",
      date: $("#build-form").date.value || current.date || null,
      start_time: $("#build-form").start_time.value || "20:00",
      stops: d.map((b) => ({ bar_id: b.id, bar: b, stay_min: (current.origin === "build" && keep(b.id)) || defaultStay() })),
      end_leg: null,
      origin: "build",
    };
    if (state.share && current.origin !== "build") setShare(null);
    if (!state.share) $("#share").hidden = true;
    $("#crawl-title").value = state.crawl.title;
    $("#start-time").value = state.crawl.start_time;
    $("#crawl-date").value = state.crawl.date || "";
  }
  renderShareControls();
  switchTab("route");
  go("crawl");
  crawlChanged({ fit: true });
}

// ------------------------------------------------------------------ wiring
window.addEventListener("hashchange", showScreen);
$("#join-form").addEventListener("submit", joinCrawl);
document.querySelectorAll("#screen-crawl .tab").forEach((t) => t.addEventListener("click", () => switchTab(t.dataset.tab)));
$("#directions").addEventListener("click", onDirectionsClick);
$("#directions").addEventListener("keydown", (e) => { if (e.key === "Enter") onDirectionsClick(e); });
$("#locate-btn").addEventListener("click", toggleLocate);
$("#bar-search").addEventListener("input", renderResults);
$("#crawl-title").addEventListener("input", (e) => { state.crawl.title = e.target.value; state.crawl.id = null; persistCrawl(); });
$("#start-time").addEventListener("change", (e) => { state.crawl.start_time = e.target.value || "20:00"; state.crawl.id = null; persistCrawl(); renderAll(); });
$("#crawl-date").addEventListener("change", (e) => { state.crawl.date = e.target.value || null; state.crawl.id = null; persistCrawl(); });
$("#save-btn").addEventListener("click", saveCrawl);
$("#clear-btn").addEventListener("click", () => {
  if (state.crawl.stops.length && !confirm("Drop this crawl and plan a new one? A link you already shared keeps working.")) return;
  closeSwap();
  const back = state.crawl.origin === "build" ? "build" : "plan";
  if (back === "build") setDraft([]);
  state.crawl = { id: null, title: "", date: state.crawl.date, start_time: state.crawl.start_time, stops: [], end_leg: null, origin: "plan" };
  state.roads = []; state.roadsKey = null;
  $("#crawl-title").value = "";
  $("#share").hidden = true;
  setShare(null); // a new crawl gets its own link
  crawlChanged();
  go(back);
});
$("#suggest-form").addEventListener("submit", runSuggest);
$("#suggest-form").querySelectorAll("input[name=voting_mode]").forEach((r) => r.addEventListener("change", renderShareControls));
$("#suggest-form").max_walk_min.addEventListener("change", renderStops);
setUpBuildForm(); // copies the sharing and payment settings, so it runs before they are wired
for (const f of [$("#suggest-form"), $("#build-form")]) {
  for (const name of ["rounds_on", "expenses_on"]) f[name].addEventListener("change", () => renderPaymentsForm(f));
  renderPaymentsForm(f);
}
$("#build-form").querySelectorAll("input[name=voting_mode]").forEach((r) => r.addEventListener("change", renderShareControls));
{
  const f = $("#suggest-form");
  const savedStay = Number(localStorage.getItem(LS_STAY));
  if (savedStay) f.minutes_per_stop.value = savedStay;
  f.minutes_per_stop.addEventListener("change", () => localStorage.setItem(LS_STAY, String(defaultStay())));
  f.querySelectorAll("input[name=end_kind]").forEach((r) => r.addEventListener("change", () => {
    $("#end-address-row").hidden = r.value !== "address" || !r.checked;
  }));
  $("#end-address-btn").addEventListener("click", findEndAddress);
  const syncWhere = () => {
    const v = whereChoice();
    $("#where-row").hidden = v === "city" || v === "me";
    $("#radius-label").hidden = v === "start" || v === "draw";
    $("#area-picker").hidden = v !== "draw";
    f.where_query.placeholder = v === "draw" ? "Jump to a neighbourhood (optional)" : "e.g. Ossington or 100 Queen St W";
    if (v === "draw") { if (state.city) openAreaPicker(); else ensureCity().then((c) => c && openAreaPicker()); }
    if (v === "city" || v === "me") $("#where-found").hidden = true;
  };
  f.querySelectorAll("input[name=where]").forEach((r) => r.addEventListener("change", syncWhere));
  syncWhere();
  f.where_query.addEventListener("input", () => { state.wherePick = null; $("#where-found").hidden = true; });
  f.end_address.addEventListener("input", () => { state.endPick = null; $("#end-address-found").hidden = true; });
  $("#where-btn").addEventListener("click", findWhere);
  document.querySelectorAll("[data-draw]").forEach((b) => b.addEventListener("click", () => {
    setDrawMode(b.getAttribute("aria-pressed") === "true" ? null : b.dataset.draw);
  }));
  $("#area-clear").addEventListener("click", () => { state.drawnArea = null; setDrawMode(null); areaMap?.update({ area: null }); });
  // "?" tip buttons: tap or click to open, again or anywhere else to close.
  $("#suggest-form").stops.addEventListener("input", () => renderSplit());
  document.querySelectorAll(".tip").forEach((tip) => {
    const text = document.getElementById(tip.getAttribute("aria-controls"));
    tip.addEventListener("click", (e) => { e.stopPropagation(); const open = text.hidden; text.hidden = !open; tip.setAttribute("aria-expanded", String(open)); });
    document.addEventListener("click", (e) => { if (!text.hidden && e.target !== text && !text.contains(e.target)) { text.hidden = true; tip.setAttribute("aria-expanded", "false"); } });
  });
  f.where_query.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); findWhere(); } });
  f.end_address.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); findEndAddress(); } });
}
$("#swap-close").addEventListener("click", closeSwap);
$("#swap-sort").addEventListener("change", renderSwap);
$("#swap-show-all").addEventListener("change", renderSwap);

// ------------------------------------------------------------------ startup
async function init() {
  const params = new URLSearchParams(location.search);
  // 1) A crawl in the URL wins (from a shared page's "Edit in builder").
  const crawlId = params.get("crawl");
  let saved = null;
  let share = null;
  try { share = JSON.parse(localStorage.getItem(LS_SHARE) || "null"); } catch (_) {}
  if (crawlId) {
    // Edit that crawl in place if we organise it. A shared crawl can only be read here with its edit token.
    const slug = params.get("share");
    // ?edit= carries the organiser's token (e.g. from the demo script or another device).
    const token = slug && (params.get("edit") || localStorage.getItem(`crawlr.edit.${slug}`));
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

  // 2) The city: the crawl's, else the last used, else the first loaded one.
  let cities = [];
  try { cities = await api("/api/cities"); } catch (_) {}
  const wanted = saved?.city || localStorage.getItem(LS_CITY);
  const city = cities.find((c) => c.id === wanted) || cities[0];
  if (city) await useCity(city);
  else $("#suggest-form").city.value = "Toronto";

  if (saved) {
    state.crawl = {
      id: saved.id || null,
      title: saved.title || "",
      date: saved.date || null,
      start_time: saved.start_time || "20:00",
      stops: saved.stops?.[0]?.stay_min != null ? saved.stops.filter((s) => s.bar) : stopsFromApi(saved.stops || []),
      end_leg: saved.end_leg || null,
      origin: saved.origin === "build" ? "build" : "plan",
    };
    $("#crawl-title").value = state.crawl.title;
    $("#start-time").value = state.crawl.start_time;
    $("#crawl-date").value = state.crawl.date || "";
  }
  try { state.draft = JSON.parse(localStorage.getItem(LS_DRAFT) || "[]").filter((b) => b?.id); } catch (_) { state.draft = []; }
  if (state.city) state.draft = state.draft.map((b) => state.barsById.get(b.id) || b);
  if (saved?.start_time) $("#build-form").start_time.value = saved.start_time;
  renderShareControls();
  if (state.share) setShare(state.share);
  if (crawlId) history.replaceState(null, "", state.crawl.stops.length ? "/#crawl" : "/"); // also drops ?edit= from the address bar
  showScreen();
  crawlChanged({ fit: true });
}

init();
