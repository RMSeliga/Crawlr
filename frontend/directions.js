/* Walking directions shared by the organiser's crawl page (app.js) and the page friends
   open from a share link (shared.js): step arrows, distances and the step list of one walk. */
"use strict";

const fmtDist = (m) => (m >= 1000 ? `${(m / 1000).toFixed(1)} km` : `${Math.max(10, Math.round(m / 10) * 10)} m`);

function arrowFor(st) {
  if (st.maneuver === "depart") return "●";
  if (st.maneuver === "arrive") return "■";
  const m = st.modifier || "";
  if (m.includes("uturn")) return "↶";
  if (m.includes("sharp left")) return "↰";
  if (m.includes("sharp right")) return "↱";
  if (m.includes("slight left")) return "↖";
  if (m.includes("slight right")) return "↗";
  if (m.includes("left")) return "←";
  if (m.includes("right")) return "→";
  return "↑";
}

/** The <li> steps of walk number li (to the bar called toName). activeKey is the "leg:step" shown on the map. */
function stepsHtml(leg, li, toName, activeKey = null) {
  const escape = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  return (leg?.steps || []).map((st, si) => {
    const text = st.maneuver === "arrive"
      ? `Arrive at ${toName}${st.modifier === "left" ? " on your left" : st.modifier === "right" ? " on your right" : ""}`
      : st.text;
    const dist = st.maneuver !== "arrive" && st.distance_m ? `<span class="dist">${fmtDist(st.distance_m)}</span>` : "";
    const key = `${li}:${si}`;
    return `<li class="step${activeKey === key ? " active" : ""}" data-step="${key}" tabindex="0"><span class="arrow" aria-hidden="true">${arrowFor(st)}</span><span class="txt">${escape(text)}</span>${dist}</li>`;
  }).join("");
}
