/* Live crawl view: drinks, rounds and host controls once the organiser starts the crawl.
   Loaded after shared.js and uses its helpers (api, $, esc, setStatus, slug, view) and its map
   (crawlMap, mapState, drawMap, focusPoint). */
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
    setLiveMap(null, []);
    $("#live-directions").hidden = true;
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
    ${next && isLive ? `<div class="next">Next: <b>${esc(next.bar?.name || next.bar_id)}</b><span id="next-walk"></span>${next.arrive_at ? ` · ${esc(next.arrive_at)}` : ""}</div>` : ""}
    ${live.organiser && isLive ? `<div class="row stop-nav">
      <button class="ghost" id="prev-stop" ${i <= 0 ? "disabled" : ""}>◀ Back</button>
      <button class="primary" id="next-stop" ${next ? "" : "disabled"}>We're moving on ▶</button></div>` : ""}`;
  if (live.organiser && isLive) {
    $("#prev-stop").onclick = () => liveAction("/stop", "POST", { index: i - 1 });
    $("#next-stop").onclick = () => liveAction("/stop", "POST", { index: i + 1 });
  }
  if (now?.bar && !renderLive.centred) { renderLive.centred = true; focusPoint(now.bar, 300); }
  mapState.current = isLive ? i : null;
  drawLiveMap();
  renderLiveDirections();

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
  const pay = live.payments || {};
  const priced = new Map((pay.expenses || []).filter((e) => e.round_id != null).map((e) => [e.round_id, e.amount_cents]));
  if (live.rounds_on) {
    const myOpen = live.rounds.filter((r) => r.mine && !r.bought);
    const upNext = live.rounds.find((r) => !r.bought);
    const owing = [...new Set(live.rounds.filter((r) => !r.bought && r.buyer).map((r) => r.mine ? "you" : r.buyer))];
    $("#rounds-next").textContent = !upNext
      ? "Every round has been bought. Cheers!"
      : !isLive
        ? `Rounds not bought: ${owing.length ? `${owing.join(", ")} still owe${owing.length === 1 && owing[0] !== "you" ? "s" : ""} one` : "nobody was down for them"}.`
        : `Next round: ${upNext.buyer ? (upNext.mine ? "you!" : upNext.buyer) : "nobody yet, anyone can take it"}`;
    const ol = $("#rounds");
    ol.innerHTML = "";
    for (const r of live.rounds) {
      const li = document.createElement("li");
      li.className = `round ${r.bought ? "bought" : ""} ${r.mine ? "mine" : ""} ${r.stop_bar_id === now?.bar_id ? "here" : ""}`;
      let btn = "";
      const canPrice = pay.expenses_on && (r.mine || live.organiser) && r.buyer_id != null;
      if (isLive && !r.bought) {
        if (canPrice) btn += `<input class="round-cost" inputmode="decimal" placeholder="Cost" aria-label="What the round cost (optional)">`;
        if (r.mine || live.organiser) btn += '<button class="primary small bought-btn">Bought</button>';
        if (r.buyer_id == null && me) btn += '<button class="ghost small take-btn">I\'ll take it</button>';
        else if (!r.mine && myOpen.length && r.buyer_id != null) btn += '<button class="ghost small swap-btn" title="Swap with your next round">Swap</button>';
      } else if (r.bought && canPrice && !priced.has(r.id)) {
        btn = `<input class="round-cost" inputmode="decimal" placeholder="Cost" aria-label="What the round cost"><button class="ghost small price-btn">Add price</button>`;
      }
      if (isLive && r.bought && (r.mine || live.organiser)) btn += '<button class="ghost small unbought-btn" title="Not bought after all">Undo</button>';
      const price = priced.has(r.id) ? ` · ${money(priced.get(r.id))}` : "";
      li.innerHTML = `<div><b>${esc(r.buyer || "Up for grabs")}</b>${r.bought ? " ✓" : ""}
        <div class="muted small">${esc(stopName(crawl, r.stop_bar_id))}${price}</div></div><div class="row">${btn}</div>`;
      const costOf = () => parseAmount(li.querySelector(".round-cost")?.value);
      li.querySelector(".bought-btn")?.addEventListener("click", () => {
        const cost = costOf();
        if (Number.isNaN(cost)) { setStatus("That cost doesn't look like an amount.", "error"); return; }
        liveAction(`/rounds/${r.id}/bought`, "PUT", { bought: true, ...(cost ? { cost } : {}) });
      });
      li.querySelector(".price-btn")?.addEventListener("click", () => {
        const amount = costOf();
        if (!amount) { setStatus("Type what the round cost first.", "error"); return; }
        liveAction(`/rounds/${r.id}/cost`, "PUT", { amount });
      });
      li.querySelector(".unbought-btn")?.addEventListener("click", () => liveAction(`/rounds/${r.id}/bought`, "PUT", { bought: false }));
      li.querySelector(".take-btn")?.addEventListener("click", () => liveAction(`/rounds/${r.id}/take`));
      li.querySelector(".swap-btn")?.addEventListener("click", () =>
        liveAction(`/rounds/${myOpen[0].id}/swap`, "POST", { with_round_id: r.id }, `Swapped with ${r.buyer}.`));
      ol.appendChild(li);
    }
  }

  // ---- Payments: expenses and settle-up
  renderPayments(isLive);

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

// ------------------------------------------------------------------ payments
let splitOff = new Set(); // people un-ticked in "Split between" (everyone else shares the next expense)
let payerPick = null;

function money(cents) {
  const cur = live?.payments?.currency || "$";
  const n = (cents / 100).toFixed(2);
  return /^[$€£¥]$/.test(cur) ? `${cur}${n}` : `${n} ${cur}`;
}

/** "12,50" or "12.5" -> 12.5; "" -> null; junk -> NaN. */
function parseAmount(text) {
  const t = (text || "").trim().replace(/[^\d.,]/g, "").replace(",", ".");
  if (!t) return (text || "").trim() ? NaN : null;
  const n = Number(t);
  return Number.isFinite(n) && n > 0 ? Math.round(n * 100) / 100 : NaN;
}

function renderPayments(isLive) {
  const pay = live.payments || {};
  const on = !!pay.expenses_on;
  $("#live-expenses").hidden = !on;
  $("#live-settle").hidden = !on;
  if (!on) return;
  // At the end, settling up is the main thing: put it right under the banner.
  if (!isLive) $("#live-banner").after($("#live-settle"));
  else $("#live-expenses").after($("#live-settle")); // while live, logging comes first

  const meId = live.me?.id ?? null;
  const people = live.people;
  $("#expense-cur").textContent = pay.currency;
  $("#spent-total").textContent = pay.total_cents ? money(pay.total_cents) : "";

  // Form: who paid (me by default) and who shares it (everyone by default).
  const payer = $("#expense-payer");
  if (payerPick == null || !people.some((p) => p.id === payerPick)) payerPick = meId ?? people[0]?.id ?? null;
  payer.innerHTML = people.map((p) => `<option value="${p.id}">${esc(p.name)}${p.id === meId ? " (you)" : ""}</option>`).join("");
  if (payerPick != null) payer.value = String(payerPick);
  $("#expense-split").innerHTML = people.map((p) =>
    `<button type="button" class="chip ${splitOff.has(p.id) ? "" : "on"}" data-id="${p.id}" aria-pressed="${!splitOff.has(p.id)}">${esc(p.name)}</button>`).join("");
  $("#expense-split").querySelectorAll(".chip").forEach((b) => {
    b.onclick = () => {
      const id = Number(b.dataset.id);
      splitOff.has(id) ? splitOff.delete(id) : splitOff.add(id);
      renderPayments(isLive);
    };
  });

  // Expenses, newest first.
  const ul = $("#expenses");
  const list = [...pay.expenses].reverse();
  ul.innerHTML = list.length ? "" : '<li class="muted small">Nothing logged yet.</li>';
  for (const e of list) {
    const li = document.createElement("li");
    li.className = e.kind;
    const who = e.split.map((x) => esc(x.name)).join(", ");
    let main, sub;
    if (e.kind === "payment") {
      main = `<b>${esc(e.payer)}</b> paid <b>${esc(e.split[0]?.name || "")}</b> back`;
      sub = "Settled up";
    } else {
      main = `<b>${esc(e.payer)}</b> paid${e.kind === "round" ? " for a round" : ""}${e.note && e.kind !== "round" ? ` · ${esc(e.note)}` : ""}`;
      sub = `${e.split.length === people.length && e.split.length > 1 ? "Split by everyone" : `For ${who}`}${e.stop_bar_id ? ` · ${esc(stopName(view.crawl, e.stop_bar_id))}` : ""}`;
    }
    li.innerHTML = `<div class="grow"><div>${main}</div><div class="muted small">${sub}</div></div>
      <span class="amount">${money(e.amount_cents)}</span>
      ${e.can_delete ? '<button class="ghost small undo" title="Delete">✕</button>' : ""}`;
    li.querySelector(".undo")?.addEventListener("click", () => {
      if (confirm(`Delete ${e.kind === "payment" ? "this payment" : `"${e.note || "this expense"}"`} (${money(e.amount_cents)})?`)) liveAction(`/expenses/${e.id}`, "DELETE");
    });
    ul.appendChild(li);
  }

  // Settle-up.
  const mine = pay.balances.find((b) => b.me);
  $("#settle-me").textContent = !mine || !mine.net_cents
    ? (meId != null ? "You're all square." : "")
    : mine.net_cents > 0 ? `You're owed ${money(mine.net_cents)}.` : `You owe ${money(-mine.net_cents)}.`;
  $("#settle-me").className = `settle-me ${mine?.net_cents > 0 ? "plus" : mine?.net_cents < 0 ? "minus" : ""}`;
  $("#settle-me").hidden = meId == null;
  const tl = $("#transfers");
  tl.innerHTML = "";
  for (const t of pay.transfers) {
    const li = document.createElement("li");
    li.className = t.mine ? "mine" : "";
    const from = t.from_id === meId ? "You" : esc(t.from);
    const to = t.to_id === meId ? "you" : esc(t.to);
    li.innerHTML = `<span class="grow">${from} → ${to}</span><b class="amount">${money(t.cents)}</b>
      ${t.mine || live.organiser ? '<button class="ghost small paid-btn">Mark paid</button>' : ""}`;
    li.querySelector(".paid-btn")?.addEventListener("click", () => {
      if (confirm(`Record that ${t.from} paid ${t.to} ${money(t.cents)}? No money moves through Crawlr.`)) {
        liveAction("/payments", "POST", { from_id: t.from_id, to_id: t.to_id, amount: t.cents / 100 }, "Payment recorded.");
      }
    });
    tl.appendChild(li);
  }
  const notes = [];
  if (!pay.transfers.length) notes.push(pay.expenses.length ? "Everyone's square. 🎉" : "Log what people pay and this shows who owes whom.");
  else notes.push(`${pay.transfers.length} payment${pay.transfers.length === 1 ? "" : "s"} settle${pay.transfers.length === 1 ? "s" : ""} everything. Pay each other however you like, then tap Mark paid.`);
  if (pay.unpriced_rounds) notes.push(`${pay.unpriced_rounds} bought round${pay.unpriced_rounds === 1 ? " has" : "s have"} no price yet, so ${pay.unpriced_rounds === 1 ? "it isn't" : "they aren't"} counted. Add prices under Rounds.`);
  $("#settle-note").textContent = notes.join(" ");
  $("#balances").innerHTML = pay.balances.map((b) => `
    <li class="${b.me ? "me" : ""}"><span>${esc(b.name)}${b.me ? " (you)" : ""}</span>
      <span class="muted small">paid ${money(b.paid_cents)} · share ${money(b.share_cents)}</span>
      <b class="amount ${b.net_cents > 0 ? "plus" : b.net_cents < 0 ? "minus" : ""}">${b.net_cents > 0 ? "+" : b.net_cents < 0 ? "−" : ""}${money(Math.abs(b.net_cents))}</b></li>`).join("")
    || '<li class="muted small">Nothing yet.</li>';
}

$("#expense-payer").addEventListener("change", (e) => { payerPick = Number(e.target.value); });
$("#split-all").addEventListener("click", () => { splitOff = new Set(); renderLive(); });
$("#expense-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const amount = parseAmount($("#expense-amount").value);
  if (!amount) { setStatus("Type an amount, e.g. 23 or 23.50.", "error"); $("#expense-amount").focus(); return; }
  const split = live.people.filter((p) => !splitOff.has(p.id)).map((p) => p.id);
  if (!split.length) { setStatus("Pick at least one person to split it between.", "error"); return; }
  const note = $("#expense-note").value.trim();
  await liveAction("/expenses", "POST", { amount, note: note || null, payer_id: payerPick, split_ids: split }, `${money(Math.round(amount * 100))} logged.`);
  $("#expense-amount").value = "";
  $("#expense-note").value = "";
});

// ------------------------------------------------------------------ live location
// Opt-in. The browser's location is read only while this page is open; we send at most one
// update every 30 s, and only after moving about 25 m, plus a heartbeat every 2 min.
const SEND_EVERY_MS = 30000, HEARTBEAT_MS = 120000, MIN_MOVE_M = 25, STALE_MS = 10 * 60000;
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
  if (!isLive) { stopSharing(false); setLiveMap(mapState.current, []); return; }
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
    b.onclick = () => focusPoint(l, 200);
  });
  setLiveMap(mapState.current, list.map((l) => ({
    lat: l.lat, lon: l.lon, name: l.name, me: l.me,
    stale: Date.now() - new Date(l.at).getTime() > STALE_MS,
    title: `${l.name}${l.me ? " (you)" : ""} · ${ago(l.at)}`,
  })));
}

/** Put the group's current stop and the people sharing their location on the map. */
function setLiveMap(current, people) {
  mapState.current = current;
  mapState.people = people;
  drawLiveMap();
}
let liveMapDrawn = "";
/** Redraw the map only when the live part of it changed (the page polls every 20 s). */
function drawLiveMap() {
  const sig = JSON.stringify([mapState.current, mapState.people]);
  if (sig === liveMapDrawn) return;
  liveMapDrawn = sig;
  drawMap();
}

// ------------------------------------------------------------------ directions on the night
/** Steps from the stop the group is at to the next one, plus the whole route folded away. */
function renderLiveDirections() {
  const box = $("#live-directions");
  const stops = view?.crawl.stops || [];
  const i = live?.current_stop ?? -1;
  const next = stops[i + 1];
  const show = !!(live && live.status === "live" && document.body.classList.contains("live-inside") && next);
  box.hidden = !show;
  if (!show) return;
  const legs = mapState.route?.legs || [];
  const leg = legs[i];
  const nextMins = walkMins(i + 1);
  // The "Now" card is drawn before the walking route is in, so its walk time is filled in here.
  const nextWalk = $("#next-walk");
  if (nextWalk) nextWalk.textContent = nextMins != null ? ` · 🚶 ${nextMins} min` : "";
  $("#live-dir-title").textContent = `Walk to ${next.bar?.name || "the next bar"}${nextMins != null ? ` · ${nextMins} min` : ""}`;
  $("#live-dir-steps").innerHTML = leg?.steps?.length
    ? stepsHtml(leg, i, next.bar?.name || "", mapState.activeStep)
    : '<li class="step muted">Finding the walking route…</li>';
  // The page redraws this every poll: keep the walks someone opened open (until the group moves on).
  const all = $("#live-dir-route");
  const wasOpen = all.dataset.at === String(i)
    ? new Map([...all.querySelectorAll("details[data-leg]")].map((d) => [Number(d.dataset.leg), d.open])) : new Map();
  all.dataset.at = i;
  const parts = [];
  stops.forEach((s, n) => {
    if (n > 0) {
      const l = legs[n - 1];
      const open = wasOpen.has(n - 1) ? wasOpen.get(n - 1) : n - 1 === i;
      parts.push(`<li class="dir-leg"><details data-leg="${n - 1}" ${open ? "open" : ""}><summary>Walk ${walkMins(n) ?? 1} min${l ? ` · ${fmtDist(l.distance_m)}` : ""}</summary>`
        + `<ol class="steps">${l ? stepsHtml(l, n - 1, s.bar?.name || "", mapState.activeStep) : ""}</ol></details></li>`);
    }
    parts.push(`<li class="dir-stop${n === i ? " here" : ""}" data-live-stop="${n}" tabindex="0"><span class="num">${n + 1}</span>`
      + `<span class="info"><b>${esc(s.bar?.name || s.bar_id)}</b><span class="meta">${esc(s.arrive_at || "")}${s.leave_at ? "–" + esc(s.leave_at) : ""}${s.bar?.address ? " · " + esc(s.bar.address) : ""}</span></span></li>`);
  });
  all.innerHTML = parts.join("");
  all.querySelectorAll("[data-live-stop]").forEach((el) => (el.onclick = () => focusPoint(stops[Number(el.dataset.liveStop)].bar)));
}

$("#share-location").addEventListener("change", (e) => {
  if (e.target.checked) { if (!startSharing()) e.target.checked = false; }
  else stopSharing(true);
});

// ------------------------------------------------------------------ actions
$("#start-crawl").addEventListener("click", async () => {
  if (!confirm("Start the crawl now? Everyone who said \"I'm in\" joins, and the live view opens for them.")) return;
  await liveAction("/start", "POST", {}, "The crawl is live. Have fun!");
  refresh();
});
$("#end-crawl").addEventListener("click", () => {
  if (confirm("End the crawl for everyone? Drinks and rounds become a read-only recap.")) liveAction("/end");
});
$("#reshuffle").addEventListener("click", () => {
  if (confirm("Deal the rounds nobody has bought yet again, in a new random order?")) liveAction("/rounds/reshuffle", "POST", undefined, "Rounds reshuffled.");
});
$("#hide-drinks").addEventListener("change", (e) => liveAction("/me", "PATCH", { hide_drinks: e.target.checked }));
$("#drink-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const name = $("#drink-name").value.trim();
  await liveAction("/drinks", "POST", { kind: drinkKind, name: name || null }, `${KIND_LABELS[drinkKind] || "Drink"} logged.`);
  $("#drink-name").value = "";
});

refreshLive();
