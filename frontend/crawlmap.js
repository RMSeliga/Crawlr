/* Crawlr's own crawl map: an SVG of the stops, the walking route and the streets
   around it. No map tiles, no library. Pan by dragging, zoom with the wheel,
   a pinch or a double tap. Styling lives in styles.css (classes starting cm-). */
"use strict";

const CrawlMap = (() => {
  const SVG = "http://www.w3.org/2000/svg";
  const M_PER_DEG = 111320;
  const ROAD_ORDER = ["residential", "living_street", "unclassified", "pedestrian", "tertiary", "secondary", "primary", "trunk", "motorway"];
  const MAJOR = new Set(["tertiary", "secondary", "primary", "trunk", "motorway"]);

  const el = (tag, attrs = {}, parent = null) => {
    const node = document.createElementNS(SVG, tag);
    for (const [k, v] of Object.entries(attrs)) if (v != null) node.setAttribute(k, v);
    if (parent) parent.appendChild(node);
    return node;
  };

  /** Join line pieces that share end points into longer lines. */
  function chainLines(pieces) {
    const k = (p) => `${p[0].toFixed(5)},${p[1].toFixed(5)}`;
    const left = pieces.map((p) => [...p]);
    const chains = [];
    while (left.length) {
      let chain = left.pop();
      let grew = true;
      while (grew) {
        grew = false;
        for (let i = 0; i < left.length; i++) {
          const p = left[i];
          const a = k(chain[0]), z = k(chain[chain.length - 1]), pa = k(p[0]), pz = k(p[p.length - 1]);
          if (z === pa) chain = chain.concat(p.slice(1));
          else if (z === pz) chain = chain.concat([...p].reverse().slice(1));
          else if (a === pz) chain = p.concat(chain.slice(1));
          else if (a === pa) chain = [...p].reverse().concat(chain.slice(1));
          else continue;
          left.splice(i, 1); grew = true; break;
        }
      }
      chains.push(chain);
    }
    return chains;
  }

  /** Bounds [[south, west], [north, east]] of [lat, lon] points, padded by pad metres. */
  function bounds(points, pad = 0) {
    let s = 90, w = 180, n = -90, e = -180;
    for (const [lat, lon] of points) { s = Math.min(s, lat); n = Math.max(n, lat); w = Math.min(w, lon); e = Math.max(e, lon); }
    const dLat = pad / M_PER_DEG, dLon = pad / (M_PER_DEG * Math.cos(((s + n) / 2) * Math.PI / 180));
    return [[s - dLat, w - dLon], [n + dLat, e + dLon]];
  }

  function create(container, { onStop = null, onExtra = null, onStep = null } = {}) {
    container.classList.add("cm");
    container.innerHTML = "";
    const svg = el("svg", { class: "cm-svg", role: "img", "aria-label": "Map of the crawl route" }, container);
    const defs = el("defs", {}, svg);
    const marker = el("marker", { id: `cm-arrow-${Math.random().toString(36).slice(2, 8)}`, viewBox: "0 0 10 10", refX: 5, refY: 5, markerWidth: 3, markerHeight: 3, orient: "auto-start-reverse" }, defs);
    el("path", { d: "M 0 0 L 10 5 L 0 10 z", class: "cm-arrowhead" }, marker);
    const gRoads = el("g", { class: "cm-roads" }, svg);
    const gRoute = el("g", { class: "cm-route-layer" }, svg);
    const gLabels = el("g", { class: "cm-labels" }, svg);
    const gMarks = el("g", { class: "cm-marks" }, svg);
    const controls = document.createElement("div");
    controls.className = "cm-controls";
    controls.innerHTML = `<button type="button" data-z="in" aria-label="Zoom in">+</button><button type="button" data-z="out" aria-label="Zoom out">−</button><button type="button" data-z="fit" aria-label="Show the whole crawl">⤢</button>`;
    container.appendChild(controls);
    const note = document.createElement("div");
    note.className = "cm-note";
    container.appendChild(note);

    let data = { stops: [], route: [], end: null, roads: [], legs: [], extras: [], me: null, highlight: null };
    let origin = null; // {lat, lon, kx}
    let fitBox = null; // [x, y, w, h] in map metres
    let view = null;

    const project = (lat, lon) => [(lon - origin.lon) * origin.kx, (origin.lat - lat) * M_PER_DEG];
    const pathD = (pts) => pts.map(([lat, lon], i) => { const [x, y] = project(lat, lon); return `${i ? "L" : "M"}${x.toFixed(1)} ${y.toFixed(1)}`; }).join("");
    const pxPerM = () => (view ? container.clientWidth / view[2] : 1);

    function setView(v) {
      if (!container.clientWidth || !container.clientHeight || !v.every(Number.isFinite)) { pendingFit = true; return; }
      view = v;
      svg.setAttribute("viewBox", v.map((n) => n.toFixed(1)).join(" "));
      // Keep text and pins the same size on screen at any zoom.
      const s = 1 / pxPerM();
      svg.style.setProperty("--cm-s", s);
      gMarks.querySelectorAll("[data-at]").forEach((g) => g.setAttribute("transform", `translate(${g.dataset.at}) scale(${s})`));
      // Stop names: hide a name that would overlap another pin or name at this zoom.
      const boxes = [];
      gMarks.querySelectorAll("[data-at]").forEach((g) => {
        const [x, y] = g.dataset.at.split(" ").map(Number);
        boxes.push([x / s - 14, y / s - 14, x / s + 14, y / s + 14]);
      });
      gMarks.querySelectorAll(".cm-stop, .cm-end").forEach((g) => {
        const name = g.querySelector(".cm-pin-name");
        if (!name) return;
        const [x, y] = g.dataset.at.split(" ").map(Number);
        const box = [x / s + 16, y / s - 9, x / s + 18 + name.textContent.length * 7, y / s + 9];
        const hit = boxes.some((b) => b !== box && box[0] < b[2] && box[2] > b[0] && box[1] < b[3] && box[3] > b[1] && !(Math.abs(b[0] + 14 - x / s) < 1 && Math.abs(b[1] + 14 - y / s) < 1));
        name.style.display = hit ? "none" : "";
        if (!hit) boxes.push(box);
      });
      gLabels.querySelectorAll("text").forEach((t) => {
        t.setAttribute("font-size", (12 * s).toFixed(2));
        t.setAttribute("stroke-width", (3 * s).toFixed(2));
        const need = Number(t.dataset.len || 0) * 6.3 * s;
        t.style.display = need && Number(t.dataset.pathLen) < need ? "none" : "";
      });
    }

    let pendingFit = false;
    function fit() {
      if (!fitBox) return;
      if (!container.clientWidth || !container.clientHeight) { pendingFit = true; return; } // hidden: fit once shown
      pendingFit = false;
      const aspect = container.clientHeight / Math.max(1, container.clientWidth);
      let [x, y, w, h] = fitBox;
      if (h / w > aspect) { const nw = h / aspect; x -= (nw - w) / 2; w = nw; }
      else { const nh = w * aspect; y -= (nh - h) / 2; h = nh; }
      setView([x, y, w, h]);
    }

    function zoomAt(factor, cx = 0.5, cy = 0.5) {
      if (!view) return;
      let [x, y, w, h] = view;
      const nw = Math.min(Math.max(w / factor, 60), (fitBox ? Math.max(fitBox[2], fitBox[3]) : w) * 4);
      const f = nw / w;
      x += (w - nw) * cx; y += (h - h * f) * cy;
      setView([x, y, nw, h * f]);
    }

    function focus(points, minSize = 250) {
      if (!points.length || !origin) return;
      const xy = points.map(([lat, lon]) => project(lat, lon));
      const xs = xy.map((p) => p[0]), ys = xy.map((p) => p[1]);
      const cx = (Math.min(...xs) + Math.max(...xs)) / 2, cy = (Math.min(...ys) + Math.max(...ys)) / 2;
      const aspect = container.clientHeight / Math.max(1, container.clientWidth);
      let w = Math.max(Math.max(...xs) - Math.min(...xs), (Math.max(...ys) - Math.min(...ys)) / aspect, minSize) * 1.4;
      setView([cx - w / 2, cy - (w * aspect) / 2, w, w * aspect]);
    }

    // ---- drawing -------------------------------------------------------------
    function draw() {
      const pts = [...data.stops.map((s) => [s.lat, s.lon]), ...(data.route || []), ...(data.end ? [[data.end.lat, data.end.lon]] : [])];
      [gRoads, gRoute, gLabels, gMarks].forEach((g) => (g.innerHTML = ""));
      note.textContent = "";
      if (!pts.length) { fitBox = null; return; }
      let [[s, w], [n, e]] = bounds(pts, 120);
      e += (e - w) * 0.25; // room for the stop names, which sit right of the pins
      const lat0 = (s + n) / 2;
      origin = { lat: n, lon: w, kx: M_PER_DEG * Math.cos(lat0 * Math.PI / 180) };
      const [x1, y1] = project(n, e), [x0, y0] = project(s, w);
      fitBox = [0, 0, Math.max(x1 - 0, 200), Math.max(y0 - 0, 200)];
      void x0; void y1;

      // Streets: one path per road class keeps the page light.
      const routeStreets = new Set((data.legs || []).flatMap((l) => (l.steps || []).map((st) => st.street)).filter(Boolean));
      const [[bs, bw], [bn, be]] = bounds(pts, 700);
      const near = (data.roads || []).filter((r) => r.coords.some(([la, lo]) => la >= bs && la <= bn && lo >= bw && lo <= be));
      const byClass = {};
      for (const r of near) (byClass[r.cls] ||= []).push(r);
      for (const cls of ROAD_ORDER) {
        if (!byClass[cls]) continue;
        el("path", { d: byClass[cls].map((r) => pathD(r.coords)).join(""), class: `cm-road cm-${cls.replace(/_/g, "-")}` }, gRoads);
      }
      const onRoute = near.filter((r) => r.name && routeStreets.has(r.name)); // drawn a little bolder
      if (onRoute.length) el("path", { d: onRoute.map((r) => pathD(r.coords)).join(""), class: "cm-road cm-route-street" }, gRoads);

      // The walking route, with a lighter line for the walk to the end destination.
      const line = data.route?.length > 1 ? data.route : data.stops.map((s) => [s.lat, s.lon]);
      if (line.length > 1) {
        el("path", { d: pathD(line), class: "cm-route-casing" }, gRoute);
        el("path", { d: pathD(line), class: "cm-route" + (data.estimated ? " cm-estimated" : "") }, gRoute);
        // Small arrows along each leg show the walking direction.
        (data.legs || []).forEach((leg) => {
          const p = (leg.steps || []).flatMap((st) => st.path || []);
          if (p.length < 2) return;
          const mid = Math.floor(p.length / 2);
          const a = p[Math.max(0, mid - 1)], b = p[Math.min(p.length - 1, mid)];
          if (a[0] === b[0] && a[1] === b[1]) return;
          el("path", { d: pathD([a, b]), class: "cm-dir", "marker-end": `url(#${marker.id})` }, gRoute);
        });
      }
      if (data.end && data.stops.length && !(data.legs || []).some((l) => l.toEnd)) {
        const last = data.stops[data.stops.length - 1];
        el("path", { d: pathD([[last.lat, last.lon], [data.end.lat, data.end.lon]]), class: "cm-route cm-to-end" }, gRoute);
      }
      if (data.highlight?.length) el("path", { d: pathD(data.highlight), class: "cm-highlight" }, gRoute);

      // Street names: the streets you walk (along the route itself), plus big roads for orientation.
      // Overture splits streets at every crossing, so same-named pieces are chained first.
      const lengthOf = (c) => { let sum = 0; for (let i = 1; i < c.length; i++) { const [ax, ay] = project(...c[i - 1]), [bx, by] = project(...c[i]); sum += Math.hypot(bx - ax, by - ay); } return sum; };
      const candidates = [];
      const walked = new Map();
      for (const leg of data.legs || []) for (const st of leg.steps || []) {
        if (!st.street || (st.path || []).length < 2) continue;
        const len = lengthOf(st.path);
        if (!walked.has(st.street) || walked.get(st.street).len < len) walked.set(st.street, { coords: st.path, len });
      }
      for (const [name, w] of walked) candidates.push({ name, coords: w.coords, len: w.len, main: true });
      const majors = {};
      for (const r of near) if (r.name && MAJOR.has(r.cls) && !walked.has(r.name)) (majors[r.name] ||= []).push(r.coords);
      for (const [name, pieces] of Object.entries(majors)) {
        let best = null;
        for (const chain of chainLines(pieces)) { const len = lengthOf(chain); if (!best || len > best.len) best = { name, coords: chain, len, main: false }; }
        if (best) candidates.push(best);
      }
      candidates.sort((a, b) => (b.main - a.main) || (b.len - a.len)).slice(0, 14).forEach(({ name, coords, len, main }, i) => {
        let c = coords;
        const [ax] = project(...c[0]), [bx] = project(...c[c.length - 1]);
        if (bx < ax) c = [...c].reverse(); // keep text upright
        const id = `${marker.id}-l${i}`;
        el("path", { id, d: pathD(c), fill: "none", stroke: "none" }, gLabels);
        const t = el("text", { class: "cm-label" + (main ? " cm-label-main" : ""), dy: main ? "-0.75em" : "0.35em", "data-len": name.length, "data-path-len": len.toFixed(0) }, gLabels);
        const tp = el("textPath", { href: `#${id}`, startOffset: "50%", "text-anchor": "middle" }, t);
        tp.textContent = name;
      });

      // Extras (swap candidates), stops, end flag, you-are-here.
      const mark = (lat, lon, cls, html, onClick, title) => {
        const [x, y] = project(lat, lon);
        const g = el("g", { class: cls, "data-at": `${x.toFixed(1)} ${y.toFixed(1)}`, tabindex: onClick ? 0 : null, role: onClick ? "button" : null }, gMarks);
        g.innerHTML = html;
        if (title) el("title", {}, g).textContent = title;
        if (onClick) {
          g.addEventListener("click", (ev) => { ev.stopPropagation(); onClick(); });
          g.addEventListener("keydown", (ev) => { if (ev.key === "Enter") onClick(); });
        }
        return g;
      };
      (data.extras || []).forEach((x, i) => mark(x.lat, x.lon, "cm-extra" + (x.top ? " cm-top" : ""),
        `<circle r="10"/><text dy="0.35em" text-anchor="middle">${i + 1}</text>`, onExtra && (() => onExtra(i)), x.name));
      if (data.end) mark(data.end.lat, data.end.lon, "cm-end", `<circle r="9"/><text dy="0.35em" text-anchor="middle">🏁</text><text class="cm-pin-name" x="14" dy="0.35em"></text>`, null, data.end.name)
        .querySelector(".cm-pin-name").textContent = data.end.name || "";
      data.stops.forEach((s, i) => {
        const g = mark(s.lat, s.lon, "cm-stop" + (s.active ? " cm-active" : ""), `<circle r="13"/><text class="cm-num" dy="0.35em" text-anchor="middle">${i + 1}</text><text class="cm-pin-name" x="18" dy="0.35em"></text>`,
          onStop && (() => onStop(i)), s.name);
        g.querySelector(".cm-pin-name").textContent = s.name || "";
      });
      if (data.me) mark(data.me.lat, data.me.lon, "cm-me", `<circle class="cm-me-halo" r="16"/><circle r="7"/>`, null, "You are here");
      if (data.estimated) note.textContent = "Street routing unavailable: straight lines between stops";
    }

    // ---- pan & zoom ------------------------------------------------------------
    const pointers = new Map();
    let pinch = null, drag = null, lastTap = 0;
    svg.addEventListener("pointerdown", (ev) => {
      if (ev.target.closest("[role=button]")) return;
      svg.setPointerCapture(ev.pointerId);
      pointers.set(ev.pointerId, [ev.clientX, ev.clientY]);
      if (pointers.size === 1) {
        drag = { x: ev.clientX, y: ev.clientY, view: [...(view || [0, 0, 1, 1])] };
        const now = Date.now();
        if (now - lastTap < 300) { const r = svg.getBoundingClientRect(); zoomAt(2, (ev.clientX - r.left) / r.width, (ev.clientY - r.top) / r.height); }
        lastTap = now;
      } else if (pointers.size === 2) {
        const [a, b] = [...pointers.values()];
        pinch = { d: Math.hypot(a[0] - b[0], a[1] - b[1]), view: [...view] };
        drag = null;
      }
    });
    svg.addEventListener("pointermove", (ev) => {
      if (!pointers.has(ev.pointerId) || !view) return;
      pointers.set(ev.pointerId, [ev.clientX, ev.clientY]);
      const r = svg.getBoundingClientRect();
      if (pinch && pointers.size === 2) {
        const [a, b] = [...pointers.values()];
        const f = Math.hypot(a[0] - b[0], a[1] - b[1]) / Math.max(1, pinch.d);
        view = [...pinch.view];
        zoomAt(f, ((a[0] + b[0]) / 2 - r.left) / r.width, ((a[1] + b[1]) / 2 - r.top) / r.height);
      } else if (drag) {
        const k = drag.view[2] / r.width;
        setView([drag.view[0] - (ev.clientX - drag.x) * k, drag.view[1] - (ev.clientY - drag.y) * k, drag.view[2], drag.view[3]]);
      }
    });
    const up = (ev) => { pointers.delete(ev.pointerId); if (pointers.size < 2) pinch = null; if (!pointers.size) drag = null; };
    svg.addEventListener("pointerup", up);
    svg.addEventListener("pointercancel", up);
    svg.addEventListener("wheel", (ev) => {
      ev.preventDefault();
      const r = svg.getBoundingClientRect();
      zoomAt(ev.deltaY < 0 ? 1.25 : 0.8, (ev.clientX - r.left) / r.width, (ev.clientY - r.top) / r.height);
    }, { passive: false });
    controls.addEventListener("click", (ev) => {
      const z = ev.target.closest("button")?.dataset.z;
      if (z === "in") zoomAt(1.5); else if (z === "out") zoomAt(1 / 1.5); else if (z === "fit") fit();
    });
    new ResizeObserver(() => {
      if (!container.clientWidth || !container.clientHeight) return;
      if (pendingFit || !view) { fit(); return; }
      const aspect = container.clientHeight / container.clientWidth;
      setView([view[0], view[1], view[2], view[2] * aspect]); // same zoom, new shape
    }).observe(container);

    return {
      /** Replace what is drawn. Keeps the current view unless refit is true. */
      update(next, { refit = false } = {}) {
        data = { ...data, ...next };
        draw();
        if (refit || !view) fit(); else setView(view);
      },
      fit,
      focus,
      get data() { return data; },
    };
  }

  /** A small static map (no streets, no controls) for a suggestion card. */
  function mini(container, stops, end = null) {
    container.classList.add("cm-mini");
    container.innerHTML = "";
    const pts = [...stops.map((s) => [s.lat, s.lon]), ...(end ? [[end.lat, end.lon]] : [])];
    if (!pts.length) return;
    const [[s, w], [n, e]] = bounds(pts, 60);
    const kx = M_PER_DEG * Math.cos(((s + n) / 2) * Math.PI / 180);
    const W = Math.max((e - w) * kx, 150), H = Math.max((n - s) * M_PER_DEG, 150);
    const P = (lat, lon) => [((lon - w) * kx).toFixed(1), ((n - lat) * M_PER_DEG).toFixed(1)];
    const svg = el("svg", { class: "cm-svg", viewBox: `0 0 ${W.toFixed(0)} ${H.toFixed(0)}`, preserveAspectRatio: "xMidYMid meet", "aria-hidden": "true" }, container);
    const k = Math.max(W, H) / 160; // marker size relative to the drawing
    if (pts.length > 1) el("polyline", { points: pts.map((p) => P(...p).join(",")).join(" "), class: "cm-mini-line", "stroke-width": (3 * k).toFixed(1) }, svg);
    stops.forEach((st, i) => {
      const [x, y] = P(st.lat, st.lon);
      const g = el("g", { class: "cm-stop", transform: `translate(${x} ${y}) scale(${k.toFixed(2)})` }, svg);
      g.innerHTML = `<circle r="9"/><text class="cm-num" dy="0.35em" text-anchor="middle" font-size="10">${i + 1}</text>`;
    });
    if (end) { const [x, y] = P(end.lat, end.lon); el("g", { class: "cm-end", transform: `translate(${x} ${y}) scale(${k.toFixed(2)})` }, svg).innerHTML = `<circle r="7"/><text dy="0.35em" text-anchor="middle" font-size="8">🏁</text>`; }
  }

  return { create, mini, bounds };
})();
