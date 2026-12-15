/* Shared crawl page: view the route, RSVP, vote and suggest bars. Plain JS + Leaflet. */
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
const map = L.map("map", { zoomControl: true }).setView([43.6535, -79.3839], 13);
L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
  maxZoom: 19,
  attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors · bars: <a href="https://overturemaps.org">Overture Maps</a>',
}).addTo(map);
const crawlLayer = L.layerGroup().addTo(map);
let lastRouteKey = "";
let fitted = false;

function numberedIcon(n, extra = "") {
  return L.divIcon({ className: "", html: `<div class="stop-marker ${extra}" style="width:26px;height:26px">${n}</div>`, iconSize: [26, 26], iconAnchor: [13, 13] });
}

async function drawMap() {
  const stops = view.crawl.stops.filter((s) => s.bar);
  const sugs = view.suggestions;
  const key = JSON.stringify([stops.map((s) => s.bar_id), sugs.map((s) => s.id)]);
  if (key === lastRouteKey) return;
  lastRouteKey = key;
  crawlLayer.clearLayers();
  const pts = stops.map((s) => [s.bar.lat, s.bar.lon]);
  stops.forEach((s, i) => {
    L.marker(pts[i], { icon: numberedIcon(i + 1), zIndexOffset: 1000 })
      .bindPopup(`<div class="popup-name">${i + 1}. ${esc(s.bar.name)}</div><div class="popup-meta">${esc(s.arrive_at || "")}${s.bar.address ? " · " + esc(s.bar.address) : ""}</div>`)
      .addTo(crawlLayer);
  });
  sugs.forEach((s) => {
    L.marker([s.bar.lat, s.bar.lon], { icon: numberedIcon("?", "preview"), zIndexOffset: 500 })
      .bindPopup(`<div class="popup-name">Suggested: ${esc(s.bar.name)}</div>`).addTo(crawlLayer);
  });
  if (!fitted && pts.length) {
    fitted = true;
    if (pts.length === 1) map.setView(pts[0], 16);
    else map.fitBounds(L.latLngBounds(pts), { padding: [40, 40], maxZoom: 17 });
  }
  if (pts.length < 2) return;
  let line = pts, dashed = true;
  try {
    const route = await api("/api/route", { method: "POST", body: { points: pts } });
    if (route.geometry?.length > 1) { line = route.geometry; dashed = route.source !== "osrm"; }
  } catch (_) {}
  if (key !== lastRouteKey) return;
  L.polyline(line, { color: "#111111", weight: 4, opacity: 0.9, dashArray: dashed ? "6 8" : null }).addTo(crawlLayer);
}

// ------------------------------------------------------------------ render
function render() {
  const { crawl, settings, counts, me, organiser } = view;
  $("#loading").hidden = true;
  $("#content").hidden = false;
  $("#title").textContent = crawl.title || "Bar crawl";
  document.title = `${crawl.title || "Bar crawl"} · Crawlr`;
  const n = crawl.stops.length;
  const end = crawl.stops[n - 1]?.leave_at;
  $("#summary").textContent = `Starts ${crawl.start_time}${end ? ` · ends about ${end}` : ""} · ${n} bar${n === 1 ? "" : "s"}`
    + (crawl.total_walk_min ? ` · about ${Math.round(crawl.total_walk_min)} min walking` : "");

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
    if (i > 0 && s.walk_min_from_prev != null) {
      const leg = document.createElement("li");
      leg.className = "leg";
      leg.textContent = `🚶 ${Math.max(1, Math.round(s.walk_min_from_prev))} min`;
      ol.appendChild(leg);
    }
    const v = view.stop_votes[s.bar_id] || { up: 0, skip: 0, mine: 0 };
    const li = document.createElement("li");
    li.className = "stop";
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
    li.querySelector(".name").onclick = () => s.bar && map.setView([s.bar.lat, s.bar.lon], 17);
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
    card.querySelector(".name").onclick = () => map.setView([sug.bar.lat, sug.bar.lon], 17);
    box.appendChild(card);
  }
  const sel = $("#suggest-after");
  const prev = sel.value;
  sel.innerHTML = crawl.stops.map((s, i) => `<option value="${esc(s.bar_id)}">${i + 1}. ${esc(s.bar?.name || s.bar_id)}</option>`).join("");
  sel.value = crawl.stops.some((s) => s.bar_id === prev) ? prev : crawl.stops[crawl.stops.length - 1]?.bar_id || "";

  $("#updated").textContent = `Last change ${new Date(view.updated_at).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}. This page refreshes by itself.`;
  drawMap();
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
    li.querySelector(".info").onclick = () => map.setView([b.lat, b.lon], 17);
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
