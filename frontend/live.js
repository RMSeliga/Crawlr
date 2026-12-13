/* Live crawl view: drinks, rounds and host controls once the organiser starts the crawl.
   Loaded after shared.js and uses its helpers (api, $, esc, setStatus, slug, map, view). */
"use strict";

const KIND_LABELS = {
  beer: "🍺 Beer", cider: "🍏 Cider", wine: "🍷 Wine", cocktail: "🍸 Cocktail",
  shot: "🥃 Shot", soft: "🥤 Soft", water: "💧 Water",
};
let live = null;
let drinkKind = "beer";
const liveUrl = (path = "") => `/api/shared/${encodeURIComponent(slug)}/live${path}`;

// Refresh the live part together with the rest of the page (shared.js polls refresh()).
const planRefresh = refresh;
refresh = async function () {
  await planRefresh();
  await refreshLive();
};

async function refreshLive() {
  try { live = await api(liveUrl()); } catch (_) { return; }
  renderLive();
}

async function liveAction(path, method = "POST", body = undefined, okMsg = "") {
  try {
    await api(liveUrl(path), { method, body });
    if (okMsg) setStatus(okMsg);
  } catch (e) { setStatus(e.message, "error"); }
  await refreshLive();
}

function stopName(crawl, barId) {
  const i = crawl.stops.findIndex((s) => s.bar_id === barId);
  return i < 0 ? "" : `${i + 1}. ${crawl.stops[i].bar?.name || barId}`;
}

function renderLive() {
  if (!view || !live) return;
  const crawl = view.crawl;
  const status = live.status;
  const inside = status !== "planned" && (live.attending || live.organiser);
  document.body.dataset.live = status;
  document.body.classList.toggle("live-inside", inside);

  // Organiser's "Start the crawl" button, only before it starts.
  $("#start-box").hidden = !(live.organiser && status === "planned");

  // Someone not on a live crawl can still say "I'm in" to join; attendees don't need the RSVP box.
  $("#rsvp-box").hidden = inside && !live.organiser ? true : status === "ended";
  if (status === "live" && !inside) $("#rsvp-heading").textContent = "The crawl is on! Say you're in to join.";

  renderBonusAdmin(status);
  $("#live").hidden = status === "planned";
  if (status === "planned") return;

  $("#live-banner").innerHTML = status === "live"
    ? '<span class="dot"></span> Live now'
    : `Crawl over${live.ended_at ? ` · ended ${new Date(live.ended_at).toLocaleTimeString([], { timeStyle: "short" })}` : ""} · here's the recap`;
  $("#live-banner").className = `live-banner ${status}`;
  for (const id of ["#live-now", "#live-drinks", "#live-rounds"]) $(id).hidden = !inside;
  if (!inside) {
    $("#people").innerHTML = "";
    $("#group-total").textContent = "";
    $("#kinds-total").textContent = status === "live" ? "Only people on the crawl can see what's happening." : "";
    $("#live-host").hidden = true;
    $("#live-where").hidden = true;
    $("#live-bonuses").hidden = true;
    stopSharing(false);
    peopleLayer.clearLayers();
    return;
  }
  const isLive = status === "live";

  // ---- Now / next
  const i = live.current_stop;
  const now = crawl.stops[i];
  const next = crawl.stops[i + 1];
  $("#live-now").innerHTML = `
    <div class="now-label">${isLive ? "Now" : "Last stop"}</div>
    <div class="now-name">${esc(stopName(crawl, now?.bar_id))}</div>
    <div class="muted small">${esc(now?.arrive_at || "")}${now?.leave_at ? "–" + esc(now.leave_at) : ""}${now?.bar?.address ? " · " + esc(now.bar.address) : ""}</div>
    ${next && isLive ? `<div class="next">Next: <b>${esc(next.bar?.name || next.bar_id)}</b>${next.walk_min_from_prev != null ? ` · 🚶 ${Math.max(1, Math.round(next.walk_min_from_prev))} min` : ""}${next.arrive_at ? ` · ${esc(next.arrive_at)}` : ""}</div>` : ""}
    ${live.organiser && isLive ? `<div class="row stop-nav">
      <button class="ghost" id="prev-stop" ${i <= 0 ? "disabled" : ""}>◀ Back</button>
      <button class="primary" id="next-stop" ${next ? "" : "disabled"}>We're moving on ▶</button></div>` : ""}`;
  if (live.organiser && isLive) {
    $("#prev-stop").onclick = () => liveAction("/stop", "POST", { index: i - 1 });
    $("#next-stop").onclick = () => liveAction("/stop", "POST", { index: i + 1 });
  }
  if (now?.bar && !renderLive.centred) { renderLive.centred = true; map.setView([now.bar.lat, now.bar.lon], 16); }

  // ---- My drinks
  const me = live.me;
  $("#live-drinks").hidden = !me;
  if (me) {
    $("#my-count").textContent = me.drinks.length;
    $("#drink-kinds").innerHTML = live.drink_kinds
      .map((k) => `<button type="button" class="chip ${k === drinkKind ? "on" : ""}" data-kind="${k}" ${isLive ? "" : "disabled"}>${KIND_LABELS[k] || k}</button>`).join("");
    $("#drink-kinds").querySelectorAll(".chip").forEach((b) => { b.onclick = () => { drinkKind = b.dataset.kind; renderLive(); }; });
    $("#drink-form").hidden = !isLive;
    $("#hide-drinks").checked = me.hide_drinks;
    $("#my-drinks").innerHTML = "";
    for (const d of [...me.drinks].reverse()) {
      const li = document.createElement("li");
      const untappd = d.name && ["beer", "cider"].includes(d.kind)
        ? ` <a href="https://untappd.com/search?q=${encodeURIComponent(d.name)}" target="_blank" rel="noopener" class="small">Open in Untappd</a>` : "";
      li.innerHTML = `<span>${KIND_LABELS[d.kind] || d.kind}${d.name ? ` · ${esc(d.name)}` : ""}${untappd}</span>
        <span class="muted small">${esc(stopName(crawl, d.stop_bar_id))}</span>
        ${isLive ? '<button class="ghost small undo" title="Remove">✕</button>' : ""}`;
      if (isLive) li.querySelector(".undo").onclick = () => liveAction(`/drinks/${d.id}`, "DELETE");
      $("#my-drinks").appendChild(li);
    }
  }

  // ---- Rounds
  $("#live-rounds").hidden = !live.rounds_on;
  if (live.rounds_on) {
    const myOpen = live.rounds.filter((r) => r.mine && !r.bought);
    const upNext = live.rounds.find((r) => !r.bought);
    $("#rounds-next").textContent = upNext
      ? `Next round: ${upNext.buyer ? (upNext.mine ? "you!" : upNext.buyer) : "nobody yet, anyone can take it"}`
      : "Every round has been bought. Cheers!";
    const ol = $("#rounds");
    ol.innerHTML = "";
    for (const r of live.rounds) {
      const li = document.createElement("li");
      li.className = `round ${r.bought ? "bought" : ""} ${r.mine ? "mine" : ""} ${r.stop_bar_id === now?.bar_id ? "here" : ""}`;
      let btn = "";
      if (isLive && !r.bought) {
        if (r.mine || live.organiser) btn += '<button class="primary small bought-btn">Bought</button>';
        if (r.buyer_id == null && me) btn += '<button class="ghost small take-btn">I\'ll take it</button>';
        else if (!r.mine && myOpen.length && r.buyer_id != null) btn += '<button class="ghost small swap-btn" title="Swap with your next round">Swap</button>';
      } else if (isLive && r.bought && (r.mine || live.organiser)) {
        btn = '<button class="ghost small unbought-btn" title="Not bought after all">Undo</button>';
      }
      li.innerHTML = `<div><b>${esc(r.buyer || "Up for grabs")}</b>${r.bought ? " ✓" : ""}
        <div class="muted small">${esc(stopName(crawl, r.stop_bar_id))}</div></div><div class="row">${btn}</div>`;
      li.querySelector(".bought-btn")?.addEventListener("click", () => liveAction(`/rounds/${r.id}/bought`, "PUT", { bought: true }));
      li.querySelector(".unbought-btn")?.addEventListener("click", () => liveAction(`/rounds/${r.id}/bought`, "PUT", { bought: false }));
      li.querySelector(".take-btn")?.addEventListener("click", () => liveAction(`/rounds/${r.id}/take`));
      li.querySelector(".swap-btn")?.addEventListener("click", () =>
        liveAction(`/rounds/${myOpen[0].id}/swap`, "POST", { with_round_id: r.id }, `Swapped with ${r.buyer}.`));
      ol.appendChild(li);
    }
  }

  // ---- The group
  $("#group-total").textContent = `${live.totals.drinks} drink${live.totals.drinks === 1 ? "" : "s"}`;
  $("#people").innerHTML = live.people.map((p) => `
    <li class="${p.me ? "me" : ""}"><span>${esc(p.name)}${p.me ? " (you)" : ""}</span>
      <span class="count-pill">${p.drinks == null ? "hidden" : p.drinks}</span>
      ${live.organiser && isLive ? `<button class="ghost small drop" data-id="${p.id}" title="Not on the crawl any more">Remove</button>` : ""}</li>`).join("");
  $("#people").querySelectorAll(".drop").forEach((b) => {
    b.onclick = () => liveAction(`/attendees/${b.dataset.id}`, "PUT", { attending: false });
  });
  $("#kinds-total").textContent = Object.entries(live.totals.by_kind)
    .map(([k, n]) => `${KIND_LABELS[k] || k} ${n}`).join(" · ");

  // ---- Bonuses (only revealed ones reach guests)
  renderBonuses(isLive);

  // ---- Where's everyone
  renderWhere(isLive);

  // ---- Host
  $("#live-host").hidden = !(live.organiser && isLive);
  if (live.organiser && isLive) {
    $("#rounds-on").checked = live.rounds_on;
    $("#reshuffle").hidden = !live.rounds_on;
    $("#host-others").innerHTML = live.others.length
      ? `<p class="muted small">Not on the crawl: ${live.others.map((o) => `${esc(o.name)} <button class="ghost small add" data-id="${o.id}">Add</button>`).join(" ")}</p>`
      : "";
    $("#host-others").querySelectorAll(".add").forEach((b) => {
      b.onclick = () => liveAction(`/attendees/${b.dataset.id}`, "PUT", { attending: true });
    });
  }
}

// ------------------------------------------------------------------ bonuses
const REVEAL_LABELS = { start: "at the start", stop: "at its stop", manual: "when you reveal it" };

function bonusMeta(b) {
  const where = b.stop_bar_id ? ` · at ${esc(stopName(view.crawl, b.stop_bar_id))}` : "";
  return `${b.points} pt${b.points === 1 ? "" : "s"}${b.kind === "counter" ? " each time" : ""}${where}`;
}

function renderBonuses(isLive) {
  const list = (live.bonuses || []).filter((b) => b.revealed);
  const box = $("#live-bonuses");
  box.hidden = !list.length;
  if (!list.length) return;
  $("#bonus-count").textContent = list.length;
  const canPlay = isLive && !!live.me;
  $("#bonus-list").innerHTML = "";
  for (const b of list) {
    const li = document.createElement("li");
    const done = b.kind === "challenge" && b.mine > 0;
    const who = b.by.map((x) => `${esc(x.name)}${b.kind === "counter" ? ` ×${x.count}` : ""}`).join(", ");
    li.innerHTML = `<div><b>${esc(b.title)}</b><div class="muted small">${bonusMeta(b)}${who ? ` · ${who}` : ""}</div></div>
      <div class="row">${canPlay ? `
        ${b.mine ? '<button class="ghost small undo">Undo</button>' : ""}
        ${done ? '<span class="done">Done ✓</span>' : `<button class="primary small hit">${b.kind === "counter" ? `+1${b.mine ? ` (${b.mine})` : ""}` : "Done it"}</button>`}` : ""}</div>`;
    li.querySelector(".hit")?.addEventListener("click", () => liveAction(`/bonuses/${b.id}/entries`, "POST", undefined, b.kind === "challenge" ? `Nice! +${b.points}` : ""));
    li.querySelector(".undo")?.addEventListener("click", () => liveAction(`/bonuses/${b.id}/entries/last`, "DELETE"));
    $("#bonus-list").appendChild(li);
  }
  const board = live.bonus_board || [];
  $("#bonus-board").innerHTML = board.length
    ? `<h4>Leaderboard</h4><ol class="board">${board.map((x) => `<li><span>${esc(x.name)}</span><b>${x.points}</b></li>`).join("")}</ol>` : "";
}

function renderBonusAdmin(status) {
  const show = live.organiser && status !== "ended";
  $("#bonus-admin").hidden = !show;
  if (!show) return;
  const stops = view.crawl.stops;
  const sel = $("#bonus-stop");
  const prev = sel.value;
  sel.innerHTML = `<option value="">Any stop</option>` + stops.map((s, i) => `<option value="${esc(s.bar_id)}">${i + 1}. ${esc(s.bar?.name || s.bar_id)}</option>`).join("");
  sel.value = stops.some((s) => s.bar_id === prev) ? prev : "";
  const ul = $("#bonus-admin-list");
  const bs = live.bonuses || [];
  ul.innerHTML = bs.length ? "" : '<li class="muted small">No bonuses yet.</li>';
  for (const b of bs) {
    const li = document.createElement("li");
    li.innerHTML = `<div><b>${esc(b.title)}</b> <span class="tag ${b.revealed ? "on" : ""}">${b.revealed ? "Showing" : "Hidden"}</span>
        <div class="muted small">${bonusMeta(b)}${b.revealed ? "" : ` · appears ${REVEAL_LABELS[b.reveal]}`}${b.by?.length ? ` · ${b.by.map((x) => esc(x.name)).join(", ")}` : ""}</div></div>
      <div class="row">${b.revealed ? "" : '<button class="ghost small reveal">Reveal now</button>'}<button class="ghost small danger del" title="Delete">✕</button></div>`;
    li.querySelector(".reveal")?.addEventListener("click", () => liveAction(`/bonuses/${b.id}`, "PATCH", { revealed: true }, `"${b.title}" is now showing.`));
    li.querySelector(".del").addEventListener("click", () => { if (confirm(`Delete "${b.title}"?`)) liveAction(`/bonuses/${b.id}`, "DELETE"); });
    ul.appendChild(li);
  }
}

$("#bonus-reveal").addEventListener("change", (e) => { if (e.target.value === "stop" && !$("#bonus-stop").value) $("#bonus-stop").focus(); });
$("#bonus-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const body = {
    title: $("#bonus-title").value.trim(),
    kind: $("#bonus-kind").value,
    points: Math.max(0, Math.min(100, parseInt($("#bonus-points").value, 10) || 0)),
    reveal: $("#bonus-reveal").value,
    stop_bar_id: $("#bonus-stop").value || null,
  };
  if (!body.title) return;
  await liveAction("/bonuses", "POST", body, "Bonus added.");
  $("#bonus-title").value = "";
});

// ------------------------------------------------------------------ live location
// Opt-in. The browser's location is read only while this page is open; we send at most one
// update every 30 s, and only after moving about 25 m, plus a heartbeat every 2 min.
const SEND_EVERY_MS = 30000, HEARTBEAT_MS = 120000, MIN_MOVE_M = 25, STALE_MS = 10 * 60000;
const peopleLayer = L.layerGroup().addTo(map);
const locKey = `crawlr.location.${slug}`;
let watchId = null;
let lastSent = null; // {lat, lon, t}

function metres(a, b) {
  const r = Math.PI / 180, dLat = (b.lat - a.lat) * r, dLon = (b.lon - a.lon) * r;
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(a.lat * r) * Math.cos(b.lat * r) * Math.sin(dLon / 2) ** 2;
  return 12742000 * Math.asin(Math.sqrt(h));
}

function ago(iso) {
  const min = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
  return min < 1 ? "just now" : `${min} min ago`;
}

async function onPosition(pos) {
  const here = { lat: pos.coords.latitude, lon: pos.coords.longitude, t: Date.now() };
  if (lastSent) {
    const since = here.t - lastSent.t;
    if (since < SEND_EVERY_MS) return;
    if (since < HEARTBEAT_MS && metres(lastSent, here) < MIN_MOVE_M) return;
  }
  lastSent = here;
  try {
    await api(liveUrl("/location"), { method: "PUT", body: { lat: here.lat, lon: here.lon, accuracy_m: pos.coords.accuracy } });
  } catch (e) { if (e.status === 409 || e.status === 403) stopSharing(false); }
}

function startSharing() {
  if (!navigator.geolocation) { setStatus("This browser can't share its location.", "error"); return false; }
  if (watchId != null) return true;
  lastSent = null;
  watchId = navigator.geolocation.watchPosition(onPosition, (err) => {
    setStatus(err.code === 1 ? "Location is blocked for this site. Allow it in your browser settings to share." : "Couldn't get your location.", "error");
    stopSharing(true);
  }, { enableHighAccuracy: true, maximumAge: 15000, timeout: 30000 });
  localStorage.setItem(locKey, "on");
  return true;
}

async function stopSharing(tellServer = true) {
  if (watchId != null) navigator.geolocation.clearWatch(watchId);
  watchId = null;
  lastSent = null;
  localStorage.removeItem(locKey);
  if (tellServer) {
    try { await api(liveUrl("/location"), { method: "DELETE" }); } catch (_) {}
    refreshLive();
  }
}

function renderWhere(isLive) {
  $("#live-where").hidden = !isLive;
  if (!isLive) { stopSharing(false); peopleLayer.clearLayers(); return; }
  const canShare = !!live.me;
  $("#share-location").disabled = !canShare;
  // Keep sharing across reloads while it's on in this browser.
  if (canShare && localStorage.getItem(locKey) === "on" && watchId == null) startSharing();
  $("#share-location").checked = watchId != null;
  const list = [...live.locations].sort((a, b) => (b.me - a.me) || a.name.localeCompare(b.name));
  $("#where-list").innerHTML = list.length
    ? list.map((l) => {
      const stale = Date.now() - new Date(l.at).getTime() > STALE_MS;
      return `<li class="${stale ? "stale" : ""}"><span>${esc(l.name)}${l.me ? " (you)" : ""}</span>
        <span class="muted small">${ago(l.at)}</span><button class="ghost small find" data-id="${l.id}">Show</button></li>`;
    }).join("")
    : '<li class="muted small">Nobody is sharing right now.</li>';
  $("#where-list").querySelectorAll(".find").forEach((b) => {
    const l = list.find((x) => String(x.id) === b.dataset.id);
    b.onclick = () => map.setView([l.lat, l.lon], 17);
  });
  peopleLayer.clearLayers();
  for (const l of list) {
    const stale = Date.now() - new Date(l.at).getTime() > STALE_MS;
    const icon = L.divIcon({ className: "", html: `<div class="person-marker ${l.me ? "me" : ""} ${stale ? "stale" : ""}">${esc((l.name || "?")[0].toUpperCase())}</div>`, iconSize: [28, 28], iconAnchor: [14, 14] });
    L.marker([l.lat, l.lon], { icon, zIndexOffset: 2000 }).bindPopup(`<b>${esc(l.name)}</b><br><span class="small">${ago(l.at)}</span>`).addTo(peopleLayer);
  }
}

$("#share-location").addEventListener("change", (e) => {
  if (e.target.checked) { if (!startSharing()) e.target.checked = false; }
  else stopSharing(true);
});

// ------------------------------------------------------------------ actions
$("#start-crawl").addEventListener("click", async () => {
  if (!confirm("Start the crawl now? Everyone who said \"I'm in\" joins, and the live view opens for them.")) return;
  await liveAction("/start", "POST", { rounds: $("#start-rounds").checked }, "The crawl is live. Have fun!");
  refresh();
});
$("#end-crawl").addEventListener("click", () => {
  if (confirm("End the crawl for everyone? Drinks and rounds become a read-only recap.")) liveAction("/end");
});
$("#reshuffle").addEventListener("click", () => {
  if (confirm("Deal the rounds nobody has bought yet again, in a new random order?")) liveAction("/rounds/reshuffle", "POST", undefined, "Rounds reshuffled.");
});
$("#rounds-on").addEventListener("change", (e) => liveAction("/rounds-on", "PUT", { rounds: e.target.checked }));
$("#hide-drinks").addEventListener("change", (e) => liveAction("/me", "PATCH", { hide_drinks: e.target.checked }));
$("#drink-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const name = $("#drink-name").value.trim();
  await liveAction("/drinks", "POST", { kind: drinkKind, name: name || null }, `${KIND_LABELS[drinkKind] || "Drink"} logged.`);
  $("#drink-name").value = "";
});

refreshLive();
