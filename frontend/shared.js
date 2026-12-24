/* Shared crawl page: view the route, RSVP, vote and suggest bars. Plain JS; the map is
   crawlmap.js (the same SVG map as the organiser's page) and the walking steps come from directions.js. */
"use strict";

const slug = decodeURIComponent(location.pathname.split("/")[2] || "");
const POLL_MS = 20000;

// The organiser's edit token can arrive as ?edit=…; keep it in this browser and
// take it out of the address bar so it isn't shared by accident.
const params = new URLSearchParams(location.search);
if (params.get("edit")) {
  localStorage.setItem(`crawlr.edit.${slug}`, params.get("edit"));
  params.delete("edit");
  history.replaceState(null, "", location.pathname + (params.toString() ? `?${params}` : ""));
}
// A guest link from the demo script (or a friend moving phones) can carry ?guest=…; same idea.
if (params.get("guest")) {
  localStorage.setItem(`crawlr.guest.${slug}`, params.get("guest"));
  params.delete("guest");
  history.replaceState(null, "", location.pathname + (params.toString() ? `?${params}` : ""));
}
const editToken = () => localStorage.getItem(`crawlr.edit.${slug}`);
const guestToken = () => localStorage.getItem(`crawlr.guest.${slug}`);

const $ = (sel) => document.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

let view = null;

async function api(path, opts = {}) {
  const headers = { "Content-Type": "application/json" };
  if (guestToken()) headers["X-Guest-Token"] = guestToken();
  if (editToken()) headers["X-Edit-Token"] = editToken();
  const res = await fetch(path, { ...opts, headers, body: opts.body ? JSON.stringify(opts.body) : undefined });
  if (!res.ok) {
    let msg = res.statusText;
    try { msg = (await res.json()).detail || msg; } catch (_) {}
    const err = new Error(msg);
    err.status = res.status;
    throw err;
  }
  return res.json();
}

function setStatus(msg, kind = "info") {
  const el = $("#status");
  if (!msg) { el.hidden = true; return; }
  el.hidden = false;
  el.textContent = msg;
  el.className = "status" + (kind === "error" ? " error" : "");
  if (kind !== "error") setTimeout(() => { if (el.textContent === msg) el.hidden = true; }, 5000);
}

// ------------------------------------------------------------------ map
// What the map shows besides the crawl itself. live.js sets current (the stop the group is at)
// and people (friends sharing their location).
const mapState = {
  route: null, routeKey: "", // {legs, geometry, source} for the current stops
  roads: [], roadsKey: null,
  me: null, // {lat, lon} while "Show me" is on: this phone only, nothing is sent
  people: [],
  current: null,
  activeStep: null, // "leg:step" highlighted on the map
};
let fitted = false;

const crawlMap = CrawlMap.create($("#map"), {
  label: "Map of the crawl route",
  onStop: (i) => {
    const li = document.querySelector(`#stops [data-stop="${i}"]`);
    if (li && li.offsetParent) { li.scrollIntoView({ behavior: "smooth", block: "center" }); flash(li); }
    focusPoint(mapStops()[i]);
  },
  onExtra: (i) => {
    const card = $("#suggestions").children[i];
    if (card) { card.scrollIntoView({ behavior: "smooth", block: "center" }); flash(card); }
  },
  onPerson: (i) => focusPoint(mapState.people[i]),
});

const mapStops = () => (view?.crawl.stops || []).filter((s) => s.bar).map((s) => s.bar);
const focusPoint = (p, size = 300) => p && crawlMap.focus([[p.lat, p.lon]], size);

function flash(el) {
  el.classList.remove("flash");
  void el.offsetWidth;
  el.classList.add("flash");
}

/** Redraw the map from the crawl, its walking route and whatever live.js added. */
function drawMap({ refit = false } = {}) {
  if (!view) return;
  const bars = mapStops();
  const [leg, step] = (mapState.activeStep || "").split(":").map(Number);
  crawlMap.update({
    stops: bars.map((b, i) => ({ lat: b.lat, lon: b.lon, name: b.name, active: mapState.current === i })),
    route: mapState.route?.geometry || [],
    legs: mapState.route?.legs || [],
    estimated: mapState.route?.source === "estimate",
    roads: mapState.roads,
    extras: view.suggestions.map((s) => ({ lat: s.bar.lat, lon: s.bar.lon, name: `Suggested: ${s.bar.name}`, label: "?" })),
    people: mapState.people,
    me: mapState.me,
    highlight: mapState.activeStep ? mapState.route?.legs?.[leg]?.steps?.[step]?.path : null,
  }, { refit });
}

/** Load the walking route and the streets when the stops change (the server caches both). */
async function loadRoute() {
  const bars = mapStops();
  const key = JSON.stringify(bars.map((b) => [b.lat, b.lon]));
  if (key === mapState.routeKey) return;
  mapState.routeKey = key;
  mapState.route = null;
  mapState.activeStep = null;
  const refit = !fitted && bars.length > 0;
  if (refit) fitted = true;
  drawMap({ refit });
  loadRoads(bars);
  if (bars.length < 2) return;
  try {
    const route = await api("/api/route", { method: "POST", body: { points: bars.map((b) => [b.lat, b.lon]) } });
    if (key !== mapState.routeKey) return; // the stops changed meanwhile
    mapState.route = route;
    drawMap();
    renderDirections();
  } catch (e) {
    console.warn("route failed", e);
    mapState.routeKey = ""; // try again on the next refresh
  }
}

async function loadRoads(bars) {
  if (!bars.length) return;
  const [[s, w], [n, e]] = CrawlMap.bounds(bars.map((b) => [b.lat, b.lon]), 600);
  const key = [s, w, n, e].map((v) => v.toFixed(3)).join(",");
  if (key === mapState.roadsKey) return;
  mapState.roadsKey = key;
  $("#map").classList.add("loading");
  try {
    const roads = await api(`/api/map/roads?south=${s}&west=${w}&north=${n}&east=${e}`);
    if (mapState.roadsKey !== key) return;
    mapState.roads = roads;
    drawMap();
  } catch (e) {
    console.warn("streets failed", e);
    mapState.roadsKey = null;
  } finally {
    $("#map").classList.remove("loading");
  }
}

// "Show me": your position on the map, from this phone only. Nothing is sent anywhere
// (sharing your spot with the group is the separate switch in the live view).
let showMeWatch = null;
function toggleShowMe() {
  const btn = $("#locate-btn");
  const off = () => { btn.setAttribute("aria-pressed", "false"); btn.textContent = "Show me"; };
  if (showMeWatch != null) {
    navigator.geolocation.clearWatch(showMeWatch);
    showMeWatch = null; mapState.me = null;
    off(); drawMap();
    return;
  }
  if (!navigator.geolocation) { setStatus("This browser can't share your location.", "error"); return; }
  let first = true;
  btn.setAttribute("aria-pressed", "true"); btn.textContent = "Locating…";
  showMeWatch = navigator.geolocation.watchPosition((pos) => {
    mapState.me = { lat: pos.coords.latitude, lon: pos.coords.longitude };
    btn.textContent = "Hide me";
    drawMap();
    if (first) { first = false; crawlMap.focus([[mapState.me.lat, mapState.me.lon]], 400); }
  }, (err) => {
    setStatus(err.code === 1 ? "Location is blocked for this site. Allow it in your browser settings to see yourself on the map." : "Couldn't find your location.", "error");
    if (showMeWatch != null) navigator.geolocation.clearWatch(showMeWatch);
    showMeWatch = null; mapState.me = null;
    off(); drawMap();
  }, { enableHighAccuracy: true, maximumAge: 10000, timeout: 20000 });
}
$("#locate-btn").addEventListener("click", toggleShowMe);

// ------------------------------------------------------------------ directions
const openLegs = new Set(); // walks opened in the route list, kept open across refreshes

/** Whole minutes to walk to stop i from the one before: the walking route's time once it is
 *  loaded, the time saved with the crawl until then. Null when neither is known. */
function walkMins(i) {
  const mins = mapState.route?.legs?.[i - 1]?.walk_min ?? view.crawl.stops[i]?.walk_min_from_prev;
  return mins == null ? null : Math.max(1, Math.round(mins));
}

/** The walk between stop i-1 and stop i as a collapsible list of steps. */
function legItem(i) {
  const stops = view.crawl.stops;
  const leg = mapState.route?.legs?.[i - 1];
  const li = document.createElement("li");
  li.className = "leg walk";
  li.dataset.to = i;
  const head = `🚶 Walk ${walkMins(i) ?? 1} min${leg ? ` · ${fmtDist(leg.distance_m)}` : ""}`;
  if (!leg?.steps?.length) { li.textContent = head; return li; }
  li.innerHTML = `<details ${openLegs.has(i) ? "open" : ""}><summary>${head}</summary><ol class="steps">${stepsHtml(leg, i - 1, stops[i].bar?.name || "", mapState.activeStep)}</ol></details>`;
  li.querySelector("details").addEventListener("toggle", (e) => { if (e.target.open) openLegs.add(i); else openLegs.delete(i); });
  return li;
}

/** Fill the walk items in the route list with the walking steps once the route is in. */
function renderDirections() {
  document.querySelectorAll("#stops li.walk").forEach((old) => old.replaceWith(legItem(Number(old.dataset.to))));
  window.renderLiveDirections?.();
}

/** A tap on a walking step shows that bit of the walk on the map. */
function onStepClick(ev) {
  const step = ev.target.closest("[data-step]");
  if (!step) return;
  const key = step.dataset.step;
  mapState.activeStep = mapState.activeStep === key ? null : key;
  document.querySelectorAll(".step.active").forEach((e) => e.classList.remove("active"));
  if (mapState.activeStep) document.querySelectorAll(`.step[data-step="${key}"]`).forEach((e) => e.classList.add("active"));
  drawMap();
  const [li, si] = key.split(":").map(Number);
  const st = mapState.route?.legs?.[li]?.steps?.[si];
  if (st && mapState.activeStep) crawlMap.focus(st.path?.length ? st.path : [[st.lat, st.lon]], 250);
}
document.addEventListener("click", onStepClick);
document.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.closest?.("[data-step]")) onStepClick(e); });

// ------------------------------------------------------------------ render
/** "2026-12-19" -> "Sat 19 Dec" (read as a calendar day, not shifted by time zone). */
function niceDate(iso) {
  if (!iso) return null;
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" });
}

function render() {
  const { crawl, settings, counts, me, organiser } = view;
  $("#loading").hidden = true;
  $("#content").hidden = false;
  $("#title").textContent = crawl.title || "Bar crawl";
  document.title = `${crawl.title || "Bar crawl"} · Crawlr`;
  const n = crawl.stops.length;
  const end = crawl.stops[n - 1]?.leave_at;
  const day = niceDate(crawl.date);
  $("#summary").textContent = `${day ? `${day}, starts` : "Starts"} ${crawl.start_time}${end ? ` · ends about ${end}` : ""} · ${n} bar${n === 1 ? "" : "s"}`
    + (crawl.total_walk_min ? ` · about ${Math.round(crawl.total_walk_min)} min walking` : "");
  $("#calendar").hidden = !crawl.date;
  $("#calendar-link").href = `/c/${encodeURIComponent(slug)}/crawl.ics?v=${encodeURIComponent(view.updated_at)}`;

  // Organiser
  $("#organiser").hidden = !organiser;
  if (organiser) {
    $("#voting-mode").value = settings.voting_mode;
    $("#allow-suggestions").checked = settings.allow_suggestions;
    $("#show-attendees").checked = settings.show_attendees;
    $("#pay-rounds").checked = settings.rounds_on;
    $("#pay-expenses").checked = settings.expenses_on;
    const cur = $("#pay-currency");
    if (![...cur.options].some((o) => o.value === settings.currency)) cur.add(new Option(settings.currency));
    cur.value = settings.currency;
    $("#pay-currency-label").hidden = !settings.expenses_on;
    $("#edit-in-builder").href = `/?crawl=${encodeURIComponent(crawl.id)}&share=${encodeURIComponent(slug)}`;
  }

  // RSVP
  if (me && document.activeElement !== $("#rsvp-name")) $("#rsvp-name").value = me.name;
  $("#rsvp-heading").textContent = me ? `You said: ${{ in: "I'm in", maybe: "Maybe", out: "Can't make it" }[me.rsvp]}` : "Are you in?";
  document.querySelectorAll(".rsvp").forEach((b) => b.classList.toggle("selected", me?.rsvp === b.dataset.rsvp));
  $("#counts").textContent = `${counts.in} in · ${counts.maybe} maybe · ${counts.out} can't make it`;
  $("#attendees").innerHTML = (view.attendees || [])
    .map((a) => `<li class="${a.rsvp}">${esc(a.name)}${a.rsvp === "maybe" ? " (maybe)" : ""}</li>`).join("");

  // How voting works here
  const canVote = me?.rsvp === "in";
  $("#vote-help").textContent = settings.voting_mode === "democratic"
    ? `Democratic: a change happens when more than half of the people who are in agree${view.majority_needed ? ` (${view.majority_needed} votes right now)` : ""}.${canVote ? "" : " Say you're in to vote."}`
    : `Votes help the organiser decide; they make the final call.${canVote ? "" : " Say you're in to vote."}`;

  // Stops
  const ol = $("#stops");
  ol.innerHTML = "";
  crawl.stops.forEach((s, i) => {
    if (i > 0 && (s.walk_min_from_prev != null || mapState.route?.legs?.[i - 1])) {
      ol.appendChild(legItem(i));
    }
    const v = view.stop_votes[s.bar_id] || { up: 0, skip: 0, mine: 0 };
    const li = document.createElement("li");
    li.className = "stop";
    li.dataset.stop = i;
    li.innerHTML = `
      <div class="num">${i + 1}</div>
      <div>
        <div class="name">${esc(s.bar?.name || s.bar_id)}</div>
        <div class="meta">${esc(s.arrive_at || "")}${s.leave_at ? "–" + esc(s.leave_at) : ""}${s.bar?.address ? " · " + esc(s.bar.address) : ""}</div>
      </div>
      <div class="votes">
        <button class="vote up ${v.mine > 0 ? "on" : ""}" ${canVote ? "" : "disabled"} title="Keep this stop">👍 ${v.up}</button>
        <button class="vote skip ${v.mine < 0 ? "on" : ""}" ${canVote ? "" : "disabled"} title="Skip this stop">👎 ${v.skip}</button>
      </div>`;
    const [up, skip] = li.querySelectorAll(".vote");
    up.onclick = () => castVote("stop", s.bar_id, v.mine > 0 ? 0 : 1);
    skip.onclick = () => castVote("stop", s.bar_id, v.mine < 0 ? 0 : -1);
    li.querySelector(".name").onclick = () => focusPoint(s.bar);
    ol.appendChild(li);
  });

  // Suggestions
  const showSuggest = settings.allow_suggestions || view.suggestions.length > 0;
  $("#suggest-section").hidden = !showSuggest;
  $("#suggest-box").hidden = !settings.allow_suggestions;
  const box = $("#suggestions");
  box.innerHTML = view.suggestions.length ? "" : '<p class="muted small">No suggestions yet.</p>';
  for (const sug of view.suggestions) {
    const after = crawl.stops.findIndex((s) => s.bar_id === sug.after_bar_id);
    const card = document.createElement("div");
    card.className = "card";
    card.innerHTML = `
      <div class="name"><b>${esc(sug.bar.name)}</b></div>
      <div class="muted small">${after >= 0 ? `after stop ${after + 1}` : "at the end"}${sug.by ? ` · suggested by ${esc(sug.by)}` : ""}</div>
      <div class="row">
        <div class="votes"><button class="vote up ${sug.mine > 0 ? "on" : ""}" ${canVote ? "" : "disabled"}>👍 ${sug.up}</button></div>
        ${organiser ? '<div class="votes"><button class="ghost dismiss">Dismiss</button><button class="primary accept">Add to route</button></div>' : ""}
      </div>`;
    card.querySelector(".vote").onclick = () => castVote("suggestion", String(sug.id), sug.mine > 0 ? 0 : 1);
    if (organiser) {
      card.querySelector(".accept").onclick = () => decide(sug.id, "accept");
      card.querySelector(".dismiss").onclick = () => decide(sug.id, "dismiss");
    }
    card.querySelector(".name").onclick = () => focusPoint(sug.bar);
    box.appendChild(card);
  }
  const sel = $("#suggest-after");
  const prev = sel.value;
  sel.innerHTML = crawl.stops.map((s, i) => `<option value="${esc(s.bar_id)}">${i + 1}. ${esc(s.bar?.name || s.bar_id)}</option>`).join("");
  sel.value = crawl.stops.some((s) => s.bar_id === prev) ? prev : crawl.stops[crawl.stops.length - 1]?.bar_id || "";

  $("#updated").textContent = `Last change ${new Date(view.updated_at).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}. This page refreshes by itself.`;
  drawMap();
  loadRoute();
}

function reportChanges(res) {
  if (res?.changes?.length) setStatus(`The group decided: ${res.changes.join(", ")}.`);
}

// ------------------------------------------------------------------ actions
async function refresh() {
  try {
    view = await api(`/api/shared/${encodeURIComponent(slug)}`);
    render();
  } catch (e) {
    $("#loading").textContent = e.status === 404 ? "This crawl link doesn't exist or was turned off." : `Could not load the crawl: ${e.message}`;
  }
}

async function castVote(type, id, value) {
  try {
    reportChanges(await api(`/api/shared/${encodeURIComponent(slug)}/votes`, { method: "PUT", body: { target_type: type, target_id: id, value } }));
  } catch (e) { setStatus(e.message, "error"); }
  refresh();
}

async function decide(sid, action) {
  try {
    await api(`/api/crawls/${encodeURIComponent(view.crawl.id)}/suggestions/${sid}/${action}`, { method: "POST" });
  } catch (e) { setStatus(e.message, "error"); }
  refresh();
}

async function patchShare(body) {
  try {
    const info = await api(`/api/crawls/${encodeURIComponent(view.crawl.id)}/share`, { method: "PATCH", body });
    return info;
  } catch (e) { setStatus(e.message, "error"); }
  finally { refresh(); }
}

$("#rsvp-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const name = $("#rsvp-name").value.trim();
  if (!name) { $("#rsvp-name").focus(); return; }
  const rsvp = ev.submitter?.dataset.rsvp || "in";
  try {
    const res = await api(`/api/shared/${encodeURIComponent(slug)}/rsvp`, { method: "POST", body: { name, rsvp } });
    if (res.guest_token) localStorage.setItem(`crawlr.guest.${slug}`, res.guest_token);
    reportChanges(res);
  } catch (e) { setStatus(e.message, "error"); }
  refresh();
});

let searchSeq = 0;
async function searchBars() {
  const seq = ++searchSeq;
  const q = $("#suggest-search").value.trim();
  let bars = [];
  try { bars = await api(`/api/shared/${encodeURIComponent(slug)}/bars?q=${encodeURIComponent(q)}`); } catch (_) {}
  if (seq !== searchSeq) return;
  const ul = $("#suggest-results");
  const taken = new Set(view.suggestions.map((s) => s.bar.id));
  ul.innerHTML = bars.length ? "" : '<li class="muted">No bars match near the route.</li>';
  for (const b of bars) {
    const li = document.createElement("li");
    li.innerHTML = `<div class="info"><div class="name">${esc(b.name)}</div><div class="meta">${esc(b.address || b.kind || "")}</div></div>
      <button ${taken.has(b.id) ? "disabled" : ""}>${taken.has(b.id) ? "Suggested" : "Suggest"}</button>`;
    li.querySelector(".info").onclick = () => focusPoint(b);
    li.querySelector("button").onclick = async () => {
      if (!view.me) { setStatus("Add your name and say whether you're in first.", "error"); $("#rsvp-name").focus(); return; }
      try {
        const res = await api(`/api/shared/${encodeURIComponent(slug)}/suggestions`, { method: "POST", body: { bar_id: b.id, after_bar_id: $("#suggest-after").value || null } });
        if (res.changes?.length) reportChanges(res); else setStatus(`Suggested ${b.name}.`);
      } catch (e) { setStatus(e.message, "error"); }
      await refresh();
      searchBars();
    };
    ul.appendChild(li);
  }
}
let searchTimer;
$("#suggest-search").addEventListener("input", () => { clearTimeout(searchTimer); searchTimer = setTimeout(searchBars, 250); });
$("#suggest-box").addEventListener("toggle", (e) => { if (e.target.open) searchBars(); });

$("#voting-mode").addEventListener("change", (e) => patchShare({ voting_mode: e.target.value }));
$("#allow-suggestions").addEventListener("change", (e) => patchShare({ allow_suggestions: e.target.checked }));
$("#show-attendees").addEventListener("change", (e) => patchShare({ show_attendees: e.target.checked }));
$("#pay-rounds").addEventListener("change", (e) => patchShare({ rounds_on: e.target.checked }));
$("#pay-expenses").addEventListener("change", (e) => patchShare({ expenses_on: e.target.checked }));
$("#pay-currency").addEventListener("change", (e) => patchShare({ currency: e.target.value }));
// Use the app's public address (e.g. a Cloudflare tunnel) for copied links, even on localhost.
let publicOrigin = location.origin;
fetch("/api/config").then((r) => (r.ok ? r.json() : {}))
  .then((c) => { if (c.public_base_url) publicOrigin = c.public_base_url; }).catch(() => {});
$("#copy-link").addEventListener("click", async () => {
  const url = `${publicOrigin}/c/${slug}`;
  if (navigator.share) { try { await navigator.share({ title: view.crawl.title, url }); return; } catch (_) {} }
  try { await navigator.clipboard.writeText(url); setStatus("Link copied."); } catch (_) { prompt("Copy this link:", url); }
});
$("#rotate-link").addEventListener("click", async () => {
  if (!confirm("Turn off this link? Friends with the old link lose access. You'll get a new link to share.")) return;
  const info = await patchShare({ rotate_link: true });
  if (info) {
    localStorage.setItem(`crawlr.edit.${info.slug}`, editToken());
    location.href = `/c/${info.slug}`;
  }
});

refresh();
setInterval(() => { if (!document.hidden) refresh(); }, POLL_MS);
document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
