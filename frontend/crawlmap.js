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

  function create(container, { onStop = null, onExtra = null, onDraw = null, onView = null, label = "Map of the crawl route", interactive = true,
    cooperative = false, onNearby = null, onEdgeDrop = null, onEdgeMenu = null, onPerson = null, onStopRemove = null, onNearbyCluster = null } = {}) {
    container.classList.add("cm");
    container.innerHTML = "";
    const svg = el("svg", { class: "cm-svg", role: "img", "aria-label": label }, container);
    const defs = el("defs", {}, svg);
    const marker = el("marker", { id: `cm-arrow-${Math.random().toString(36).slice(2, 8)}`, viewBox: "0 0 10 10", refX: 5, refY: 5, markerWidth: 3, markerHeight: 3, orient: "auto-start-reverse" }, defs);
    el("path", { d: "M 0 0 L 10 5 L 0 10 z", class: "cm-arrowhead" }, marker);
    const gWater = el("g", { class: "cm-water-layer" }, svg);
    const gRoads = el("g", { class: "cm-roads" }, svg);
    const gBars = el("g", { class: "cm-bars" }, svg);
    const gArea = el("g", { class: "cm-area-layer" }, svg);
    const gRoute = el("g", { class: "cm-route-layer" }, svg);
    const gPlaces = el("g", { class: "cm-places" }, svg);
    const gLabels = el("g", { class: "cm-labels" }, svg);
    const gMarks = el("g", { class: "cm-marks" }, svg);
    const controls = document.createElement("div");
    controls.className = "cm-controls";
    controls.innerHTML = `<button type="button" data-z="in" aria-label="Zoom in">+</button><button type="button" data-z="out" aria-label="Zoom out">−</button><button type="button" data-z="fit" aria-label="Show the whole crawl">⤢</button>`;
    // cooperative (with interactive: false): a map inside a scrolling page, like the plan
    // previews. One finger scrolls the page; two fingers pan and zoom; a mouse drags to pan
    // and pinches (ctrl + wheel) to zoom; the buttons zoom too.
    if (interactive || cooperative) container.appendChild(controls);
    if (!interactive) container.classList.add("cm-static");
    if (cooperative) container.classList.add("cm-coop");
    const note = document.createElement("div");
    note.className = "cm-note";
    container.appendChild(note);

    // frame: {lat, lon, radius} to show when there are no stops (the area picker).
    // area: {type: "polygon", points} or {type: "circle", lat, lon, radius} drawn by the user.
    // water: polygon rings [[lat, lon], ...]; places: [{name, lat, lon}] (neighbourhood names);
    // maxView: how far out (metres across) the map may zoom, e.g. the whole city.
    // extras: [{lat, lon, name, top, label}] (label defaults to the number);
    // people: [{lat, lon, name, me, stale}] friends sharing their location on a live crawl.
    let data = { stops: [], route: [], end: null, roads: [], legs: [], extras: [], me: null, highlight: null, bars: [], area: null, frame: null,
      water: [], places: [], maxView: 0, people: [] };
    let mode = null; // null = pan; "shape" or "circle" = drawing
    let origin = null; // {lat, lon, kx}
    let fitBox = null; // [x, y, w, h] in map metres
    let view = null;

    const project = (lat, lon) => [(lon - origin.lon) * origin.kx, (origin.lat - lat) * M_PER_DEG];
    const pathD = (pts) => pts.map(([lat, lon], i) => { const [x, y] = project(lat, lon); return `${i ? "L" : "M"}${x.toFixed(1)} ${y.toFixed(1)}`; }).join("");
    const pxPerM = () => (view ? container.clientWidth / view[2] : 1);
    const unproject = (x, y) => [origin.lat - y / M_PER_DEG, origin.lon + x / origin.kx];
    /** Screen position of a pointer event -> map metres. */
    const toMap = (ev) => {
      const r = svg.getBoundingClientRect();
      return [view[0] + ((ev.clientX - r.left) / r.width) * view[2], view[1] + ((ev.clientY - r.top) / r.height) * view[3]];
    };
    let viewTimer = null;
    function viewChanged() {
      if ((!onView && !data.frame) || !view || !origin) return;
      clearTimeout(viewTimer);
      viewTimer = setTimeout(() => {
        const [n, w] = unproject(view[0], view[1]), [s, e] = unproject(view[0] + view[2], view[1] + view[3]);
        if (data.frame) { drawLabels(); sizeLabels(); } // picker: name the streets now in view
        onView?.({ south: s, west: w, north: n, east: e });
      }, 350);
    }

    function setView(v) {
      if (!container.clientWidth || !container.clientHeight || !v.every(Number.isFinite)) { pendingFit = true; return; }
      view = v;
      svg.setAttribute("viewBox", v.map((n) => n.toFixed(1)).join(" "));
      // Keep text and pins the same size on screen at any zoom.
      const s = 1 / pxPerM();
      svg.style.setProperty("--cm-s", s);
      svg.classList.toggle("cm-far", s > 7); // zoomed out past street level: lighter streets and dots
      viewChanged();
      if (data.nearby?.length && Math.abs(s - nearScale) > nearScale * 0.01) { if (!edge) fanned = null; renderNearby(); }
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
      sizeLabels();
    }

    /** Keep label text the same size on screen, hiding names that don't fit or overlap. */
    function sizeLabels() {
      const s = 1 / pxPerM();
      gLabels.querySelectorAll("text").forEach((t) => {
        t.setAttribute("font-size", (12 * s).toFixed(2));
        t.setAttribute("stroke-width", (3 * s).toFixed(2));
        const need = Number(t.dataset.len || 0) * 6.3 * s;
        t.style.display = need && Number(t.dataset.pathLen) < need ? "none" : "";
      });
      const placed = [];
      gPlaces.querySelectorAll("text").forEach((t) => {
        t.setAttribute("font-size", (10 * s).toFixed(2));
        t.setAttribute("stroke-width", (3 * s).toFixed(2));
        const x = Number(t.getAttribute("x")) / s, y = Number(t.getAttribute("y")) / s;
        const half = Number(t.dataset.len) * 4.4 + 14; // wide margins: a few names read better than many
        const box = [x - half, y - 22, x + half, y + 16];
        const hit = placed.some((b) => box[0] < b[2] && box[2] > b[0] && box[1] < b[3] && box[3] > b[1]);
        t.style.display = hit ? "none" : "";
        if (!hit) placed.push(box);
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
      const nw = Math.min(Math.max(w / factor, 60), Math.max((fitBox ? Math.max(fitBox[2], fitBox[3]) : w) * 4, data.maxView || 0));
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

    let lastNear = [];
    /** Street names (and neighbourhood names when zoomed out) for what is in view. */
    function drawLabels() {
      gLabels.innerHTML = "";
      gPlaces.innerHTML = "";
      const near = lastNear;
      // In the picker only roads crossing the current view compete for a label.
      let inView = () => true;
      if (data.frame && view) {
        const [n, w] = unproject(view[0], view[1]), [s, e] = unproject(view[0] + view[2], view[1] + view[3]);
        inView = (c) => c.some(([la, lo]) => la >= s && la <= n && lo >= w && lo <= e);
        const far = 1 / pxPerM() > 7;
        if (far) {
          for (const p of data.places || []) {
            if (!inView([[p.lat, p.lon]])) continue;
            const [x, y] = project(p.lat, p.lon);
            const t = el("text", { class: "cm-place", x: x.toFixed(1), y: y.toFixed(1), "text-anchor": "middle", "data-len": p.name.length }, gPlaces);
            t.textContent = p.name;
          }
        }
      }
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
      for (const r of near) if (r.name && MAJOR.has(r.cls) && !walked.has(r.name) && inView(r.coords)) (majors[r.name] ||= []).push(r.coords);
      for (const [name, pieces] of Object.entries(majors)) {
        let best = null;
        for (const chain of chainLines(pieces)) { const len = lengthOf(chain); if (!best || len > best.len) best = { name, coords: chain, len, main: false }; }
        if (best) candidates.push(best);
      }
      candidates.sort((a, b) => (b.main - a.main) || (b.len - a.len)).slice(0, data.frame && 1 / pxPerM() > 7 ? 5 : 14).forEach(({ name, coords, len, main }, i) => {
        let c = coords;
        const [ax] = project(...c[0]), [bx] = project(...c[c.length - 1]);
        if (bx < ax) c = [...c].reverse(); // keep text upright
        const id = `${marker.id}-l${i}`;
        el("path", { id, d: pathD(c), fill: "none", stroke: "none" }, gLabels);
        const t = el("text", { class: "cm-label" + (main ? " cm-label-main" : ""), dy: main ? "-0.75em" : "0.35em", "data-len": name.length, "data-path-len": len.toFixed(0) }, gLabels);
        const tp = el("textPath", { href: `#${id}`, startOffset: "50%", "text-anchor": "middle" }, t);
        tp.textContent = name;
      });

    }

    // ---- drawing -------------------------------------------------------------
    function draw() {
      const pts = [...data.stops.map((s) => [s.lat, s.lon]), ...(data.route || []), ...(data.end ? [[data.end.lat, data.end.lon]] : [])];
      [gWater, gRoads, gBars, gArea, gRoute, gLabels, gPlaces, gMarks].forEach((g) => (g.innerHTML = ""));
      note.textContent = "";
      const framed = !pts.length && data.frame;
      if (framed) pts.push(...bounds([[data.frame.lat, data.frame.lon]], data.frame.radius));
      if (!pts.length) { fitBox = null; return; }
      let [[s, w], [n, e]] = bounds(pts, framed ? 0 : 120);
      if (!framed) e += (e - w) * 0.25; // room for the stop names, which sit right of the pins
      const lat0 = (s + n) / 2;
      origin = { lat: n, lon: w, kx: M_PER_DEG * Math.cos(lat0 * Math.PI / 180) };
      const [x1, y1] = project(n, e), [x0, y0] = project(s, w);
      fitBox = [0, 0, Math.max(x1 - 0, 200), Math.max(y0 - 0, 200)];
      void x0; void y1;

      // Streets: one path per road class keeps the page light.
      const routeStreets = new Set((data.legs || []).flatMap((l) => (l.steps || []).map((st) => st.street)).filter(Boolean));
      const [[bs, bw], [bn, be]] = bounds(pts, 700);
      // The area picker can zoom out over the whole city, so it keeps every road.
      const near = data.frame ? (data.roads || []) : (data.roads || []).filter((r) => r.coords.some(([la, lo]) => la >= bs && la <= bn && lo >= bw && lo <= be));
      if (data.water?.length) el("path", { d: data.water.map((ring) => pathD(ring) + "Z").join(""), class: "cm-water", "fill-rule": "evenodd" }, gWater);
      const byClass = {};
      for (const r of near) (byClass[r.cls] ||= []).push(r);
      for (const cls of ROAD_ORDER) {
        if (!byClass[cls]) continue;
        el("path", { d: byClass[cls].map((r) => pathD(r.coords)).join(""), class: `cm-road cm-${cls.replace(/_/g, "-")}` }, gRoads);
      }
      const onRoute = near.filter((r) => r.name && routeStreets.has(r.name)); // drawn a little bolder
      if (onRoute.length) el("path", { d: onRoute.map((r) => pathD(r.coords)).join(""), class: "cm-road cm-route-street" }, gRoads);

      // Bars as small dots (one path: a zero-length segment per bar, drawn with round caps).
      if (data.bars?.length) {
        el("path", { class: "cm-bar-dots", d: data.bars.map((b) => { const [x, y] = project(b.lat, b.lon); return `M${x.toFixed(1)} ${y.toFixed(1)}h0`; }).join("") }, gBars);
      }
      drawArea(data.area);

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
      // Wide invisible lines over each walk between two stops: drag one onto a bar to add
      // it there (press and hold first on a touch screen), or right-click / hold for a list.
      if ((onEdgeDrop || onEdgeMenu) && data.stops.length > 1) {
        for (let i = 0; i < data.stops.length - 1; i++) {
          const a = data.stops[i], b = data.stops[i + 1];
          const walked = (data.legs?.[i]?.steps || []).flatMap((st) => st.path || []);
          const line = walked.length > 1 ? walked : [[a.lat, a.lon], [b.lat, b.lon]];
          el("path", { d: pathD(line), class: "cm-edge-hit", "data-leg": i }, gRoute);
        }
      }

      lastNear = near;
      drawLabels();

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
        `<circle r="10"/><text dy="0.35em" text-anchor="middle">${x.label ?? i + 1}</text>`, onExtra && (() => onExtra(i)), x.name));
      if (data.end) mark(data.end.lat, data.end.lon, "cm-end", `<circle r="9"/><text dy="0.35em" text-anchor="middle">🏁</text><text class="cm-pin-name" x="14" dy="0.35em"></text>`, null, data.end.name)
        .querySelector(".cm-pin-name").textContent = data.end.name || "";
      // People under the stop pins, so a friend standing in a bar never hides its number.
      (data.people || []).forEach((p, i) => {
        const g = mark(p.lat, p.lon, "cm-person" + (p.me ? " cm-person-me" : "") + (p.stale ? " cm-stale" : ""),
          `<circle r="12"/><text dy="0.35em" text-anchor="middle"></text>`, onPerson && (() => onPerson(i)), p.title || p.name);
        g.querySelector("text").textContent = (p.name || "?").trim().charAt(0).toUpperCase() || "?";
      });
      data.stops.forEach((s, i) => {
        const g = mark(s.lat, s.lon, "cm-stop" + (s.active ? " cm-active" : ""), `<circle r="13"/><text class="cm-num" dy="0.35em" text-anchor="middle">${i + 1}</text><text class="cm-pin-name" x="18" dy="0.35em"></text>`,
          onStop && (() => { if (Date.now() > noClickUntil) onStop(i); }), s.name);
        g.querySelector(".cm-pin-name").textContent = s.name || "";
        if (onStopRemove) armStopRemove(g, i);
      });
      if (data.me) mark(data.me.lat, data.me.lon, "cm-me", `<circle class="cm-me-halo" r="16"/><circle r="7"/>`, null, "You are here");
      fanned = null;
      renderNearby();
      if (data.estimated && !data.preview) note.textContent = "Street routing unavailable: straight lines between stops";
    }

    // ---- removing a stop: press and hold a pin (right-click with a mouse), then tap its × ----
    let noClickUntil = 0; // the tap that ends a hold isn't also a tap on the pin
    function showStopX(g, i) {
      gMarks.querySelector(".cm-stop-x")?.remove();
      const x = el("g", { class: "cm-stop-x", role: "button", tabindex: 0, transform: "translate(13 -13)" }, g);
      x.innerHTML = `<circle r="10"/><path d="M-3.5 -3.5L3.5 3.5M3.5 -3.5L-3.5 3.5"/>`;
      el("title", {}, x).textContent = `Remove ${data.stops[i]?.name || "this stop"}`;
      const remove = (ev) => { ev.stopPropagation(); gMarks.querySelector(".cm-stop-x")?.remove(); onStopRemove(i); };
      x.addEventListener("pointerdown", (ev) => ev.stopPropagation());
      x.addEventListener("click", remove);
      x.addEventListener("keydown", (ev) => { if (ev.key === "Enter") remove(ev); });
      noClickUntil = Date.now() + 700;
      navigator.vibrate?.(15);
    }
    function armStopRemove(g, i) {
      let hold = null, x0 = 0, y0 = 0;
      const stop = () => { clearTimeout(hold); hold = null; };
      g.addEventListener("contextmenu", (ev) => { ev.preventDefault(); ev.stopPropagation(); stop(); showStopX(g, i); });
      g.addEventListener("pointerdown", (ev) => {
        if (ev.pointerType === "mouse") return;
        x0 = ev.clientX; y0 = ev.clientY;
        stop();
        hold = setTimeout(() => { hold = null; showStopX(g, i); }, 500);
      });
      g.addEventListener("pointermove", (ev) => { if (hold && Math.hypot(ev.clientX - x0, ev.clientY - y0) > 10) stop(); });
      g.addEventListener("pointerup", stop);
      g.addEventListener("pointercancel", stop);
    }
    svg.addEventListener("pointerdown", (ev) => {
      if (!ev.target.closest(".cm-stop-x") && Date.now() > noClickUntil) gMarks.querySelector(".cm-stop-x")?.remove();
    }, true);

    function drawArea(area, preview = false) {
      gArea.innerHTML = "";
      if (!area || !origin) return;
      const cls = "cm-area" + (preview ? " cm-area-preview" : "");
      if (area.type === "circle") {
        const [x, y] = project(area.lat, area.lon);
        el("circle", { cx: x.toFixed(1), cy: y.toFixed(1), r: area.radius.toFixed(1), class: cls }, gArea);
      } else if (area.points?.length > 1) {
        el("path", { d: pathD(area.points) + (preview ? "" : "Z"), class: cls }, gArea);
      }
    }

    // ---- drawing an area -------------------------------------------------------
    let sketch = null; // {type, pts (map metres) | centre}
    function sketchArea(sk = sketch) {
      if (sk.type === "circle") {
        const [cx, cy] = sk.centre, [x, y] = sk.to || sk.centre;
        const [lat, lon] = unproject(cx, cy);
        return { type: "circle", lat, lon, radius: Math.max(Math.hypot(x - cx, y - cy), 1) };
      }
      return { type: "polygon", points: sk.pts.map(([x, y]) => unproject(x, y)) };
    }
    function startSketch(ev) {
      const p = toMap(ev);
      sketch = mode === "circle" ? { type: "circle", centre: p } : { type: "polygon", pts: [p] };
    }
    function moveSketch(ev) {
      const p = toMap(ev);
      if (sketch.type === "circle") sketch.to = p;
      else {
        const last = sketch.pts[sketch.pts.length - 1];
        if (Math.hypot(p[0] - last[0], p[1] - last[1]) * pxPerM() < 4) return; // every few pixels is plenty
        sketch.pts.push(p);
      }
      drawArea(sketchArea(), true);
    }
    function endSketch() {
      const done = sketch;
      sketch = null;
      if (!done) return;
      let area = null;
      if (done.type === "circle") {
        area = sketchArea(done);
        if (area.radius * pxPerM() < 12) area = null; // a tap, not a circle
      } else {
        // Keep points at least ~8 px apart, at most 200 of them.
        const k = 8 / pxPerM();
        let pts = done.pts.filter((p, i, all) => i === 0 || Math.hypot(p[0] - all[i - 1][0], p[1] - all[i - 1][1]) >= k);
        if (pts.length > 200) { const step = pts.length / 200; pts = Array.from({ length: 200 }, (_, i) => pts[Math.floor(i * step)]); }
        if (pts.length >= 3) area = { type: "polygon", points: pts.map(([x, y]) => unproject(x, y)) };
      }
      data.area = area || data.area;
      drawArea(data.area);
      if (area && onDraw) onDraw(area);
    }

    // ---- nearby bars ---------------------------------------------------------------
    // Dots that would touch on screen merge into one dot that grows a step per extra bar and
    // is split like a pie by the bars' kind colours. Tapping it lists its bars; dragging a
    // walk over it spreads its bars out in a ring so one can be picked.
    const NEAR_R = 7, NEAR_STEP = 2.5, NEAR_MAX = 19; // screen px
    const NEAR_FAR = 2.5; // metres per pixel: zoomed out further than this, nearby bars hide
    const nearHint = document.createElement("div");
    nearHint.className = "cm-near-hint";
    nearHint.hidden = true;
    nearHint.textContent = "Zoom in to see other bars nearby";
    container.appendChild(nearHint);
    const clusterR = (n) => Math.min(NEAR_MAX, NEAR_R + NEAR_STEP * (n - 1));
    let clusters = []; // {x, y (map metres), members: [nearby index]}
    let nearPos = []; // where each bar drawn on its own sits (map metres)
    let nearScale = 0; // metres per pixel when last laid out
    let fanned = null; // index of the cluster spread out under a dragged walk
    function layoutNearby(s) {
      clusters = [];
      (data.nearby || []).forEach((b, i) => {
        const [x, y] = project(b.lat, b.lon);
        const c = clusters.find((c) => Math.hypot(c.x - x, c.y - y) / s < clusterR(c.members.length) + NEAR_R);
        if (!c) { clusters.push({ x, y, members: [i] }); return; }
        c.members.push(i);
        c.x += (x - c.x) / c.members.length;
        c.y += (y - c.y) / c.members.length;
      });
      // A grown dot can reach its neighbours: merge until none touch.
      for (let pass = 0; pass < 4; pass++) {
        let merged = false;
        for (let a = 0; a < clusters.length; a++) {
          for (let b = a + 1; b < clusters.length; b++) {
            const A = clusters[a], B = clusters[b];
            if (Math.hypot(A.x - B.x, A.y - B.y) / s >= clusterR(A.members.length) + clusterR(B.members.length)) continue;
            const n = A.members.length + B.members.length;
            A.x = (A.x * A.members.length + B.x * B.members.length) / n;
            A.y = (A.y * A.members.length + B.y * B.members.length) / n;
            A.members.push(...B.members);
            clusters.splice(b--, 1);
            merged = true;
          }
        }
        if (!merged) break;
      }
    }
    function pieHtml(members, r) {
      const counts = new Map();
      for (const i of members) { const c = data.nearby[i].color || "#fff"; counts.set(c, (counts.get(c) || 0) + 1); }
      const parts = [...counts].sort((a, b) => b[1] - a[1]);
      if (parts.length === 1) return `<circle r="${r}" style="fill:${parts[0][0]}"/>`;
      // Past 3 kinds a pie is too busy: show how many bars instead.
      if (parts.length > 3) return `<circle class="cm-count" r="${r}"/><text dy="0.35em" text-anchor="middle">${members.length}</text>`;
      let a0 = -Math.PI / 2, html = "";
      for (const [color, n] of parts) {
        const a1 = a0 + (n / members.length) * 2 * Math.PI;
        const [x0, y0, x1, y1] = [r * Math.cos(a0), r * Math.sin(a0), r * Math.cos(a1), r * Math.sin(a1)].map((v) => v.toFixed(2));
        html += `<path d="M0 0L${x0} ${y0}A${r} ${r} 0 ${a1 - a0 > Math.PI ? 1 : 0} 1 ${x1} ${y1}Z" style="fill:${color}"/>`;
        a0 = a1;
      }
      return html + `<circle class="cm-cluster-rim" r="${r}"/>`;
    }
    function renderNearby() {
      gMarks.querySelectorAll(".cm-nearby, .cm-cluster, .cm-fan").forEach((g) => g.remove());
      const nb = data.nearby || [];
      nearPos = [];
      clusters = [];
      const s = view ? 1 / pxPerM() : 1;
      nearScale = s;
      nearHint.hidden = !nb.length || s <= NEAR_FAR;
      if (!nb.length || !origin || s > NEAR_FAR) return;
      layoutNearby(s);
      const first = gMarks.firstChild;
      const put = (tag, attrs, html, onClick, title) => {
        const g = el(tag, attrs, gMarks);
        gMarks.insertBefore(g, first); // under the stops
        if (html) g.innerHTML = html;
        if (title) el("title", {}, g).textContent = title;
        if (onClick) {
          g.setAttribute("role", "button");
          g.setAttribute("tabindex", 0);
          g.addEventListener("click", (ev) => { ev.stopPropagation(); onClick(); });
          g.addEventListener("keydown", (ev) => { if (ev.key === "Enter") onClick(); });
        }
        if (attrs["data-at"]) g.setAttribute("transform", `translate(${attrs["data-at"]}) scale(${s})`);
        return g;
      };
      clusters.forEach((c, ci) => {
        const n = c.members.length;
        if (n > 1 && ci !== fanned) {
          const names = c.members.map((i) => nb[i].name);
          put("g", { class: "cm-cluster", "data-at": `${c.x.toFixed(1)} ${c.y.toFixed(1)}`, "data-cluster": ci }, pieHtml(c.members, clusterR(n)),
            () => { if (onNearbyCluster) onNearbyCluster(c.members); else { fanned = ci; renderNearby(); } },
            `${n} bars: ${names.slice(0, 4).join(", ")}${n > 4 ? "…" : ""}`);
          return;
        }
        const ring = n > 1 ? Math.max(24, n * 7) * s : 0;
        c.members.forEach((i, k) => {
          const a = -Math.PI / 2 + (k * 2 * Math.PI) / n;
          const [x, y] = ring ? [c.x + ring * Math.cos(a), c.y + ring * Math.sin(a)] : project(nb[i].lat, nb[i].lon);
          if (ring) put("path", { class: "cm-fan", d: `M${c.x.toFixed(1)} ${c.y.toFixed(1)}L${x.toFixed(1)} ${y.toFixed(1)}` });
          nearPos[i] = [x, y];
          const g = put("g", { class: "cm-nearby", "data-at": `${x.toFixed(1)} ${y.toFixed(1)}`, "data-nearby": i }, `<circle r="${NEAR_R}"/>`,
            onNearby && (() => onNearby(i)), nb[i].name);
          if (nb[i].color) g.style.setProperty("--k", nb[i].color);
          if (edge?.target === i) g.classList.add("cm-target");
        });
      });
    }

    // ---- dragging a walk onto a bar ---------------------------------------------
    let edge = null; // {leg, id, x, y, armed, moved, touch, target, timer}
    function nearbyAt(ev) {
      const [x, y] = toMap(ev);
      const s = 1 / pxPerM();
      // Over a merged dot: spread its bars out so one can be picked.
      const ci = clusters.findIndex((c, k) => k !== fanned && c.members.length > 1 && Math.hypot(c.x - x, c.y - y) / s < clusterR(c.members.length) + 10);
      if (ci >= 0) { fanned = ci; renderNearby(); }
      let best = null, bestD = 28 * s; // within 28 px on screen
      nearPos.forEach((p, i) => {
        const d = p ? Math.hypot(p[0] - x, p[1] - y) : Infinity;
        if (d < bestD) { best = i; bestD = d; }
      });
      return best;
    }
    function rubber(ev) {
      gRoute.querySelector(".cm-rubber")?.remove();
      if (!ev) return;
      const a = data.stops[edge.leg], b = data.stops[edge.leg + 1];
      const [x, y] = toMap(ev);
      const [pa, pb] = [project(a.lat, a.lon), project(b.lat, b.lon)];
      el("path", { d: `M${pa[0]} ${pa[1]}L${x} ${y}L${pb[0]} ${pb[1]}`, class: "cm-rubber" }, gRoute);
    }
    function setTarget(i) {
      if (edge.target === i) return;
      gMarks.querySelector(".cm-target")?.classList.remove("cm-target");
      edge.target = i;
      if (i != null) gMarks.querySelector(`[data-nearby="${i}"]`)?.classList.add("cm-target");
      container.classList.toggle("cm-has-target", i != null);
    }
    function endEdge(ev, cancelled = false) {
      const e = edge;
      clearTimeout(e.timer);
      edge = null;
      rubber(null);
      gMarks.querySelector(".cm-target")?.classList.remove("cm-target");
      container.classList.remove("cm-edge-dragging", "cm-has-target");
      if (fanned != null) { fanned = null; renderNearby(); }
      if (cancelled || !e.armed) return;
      if (e.target != null && onEdgeDrop) onEdgeDrop(e.leg, e.target);
      else if (!e.moved && onEdgeMenu) onEdgeMenu(e.leg, ev.clientX, ev.clientY); // a tap or hold without dragging: the list
    }

    // ---- pan & zoom ------------------------------------------------------------
    // A static preview (interactive: false) never pans or zooms with one finger, so the page
    // scrolls over it, but its walks still take a click, a tap or a mouse drag.
    const pointers = new Map();
    const pans = (ev) => interactive || (cooperative && ev.pointerType === "mouse");
    if (interactive || cooperative || onEdgeDrop || onEdgeMenu) {
    let pinch = null, drag = null, lastTap = 0;
    svg.addEventListener("contextmenu", (ev) => {
      const hit = ev.target.closest("[data-leg]");
      if (!hit && !edge) return;
      ev.preventDefault(); // our own menu instead of the browser's
      if (hit && !edge && onEdgeMenu) onEdgeMenu(Number(hit.dataset.leg), ev.clientX, ev.clientY);
    });
    svg.addEventListener("pointerdown", (ev) => {
      if (ev.target.closest("[role=button]") || (ev.pointerType === "mouse" && ev.button !== 0)) return;
      const hit = !mode && ev.target.closest("[data-leg]");
      if (hit && !edge && !pointers.size && ev.button === 0) {
        const touch = ev.pointerType !== "mouse";
        // On a static preview a touch can't drag (that scrolls the page): a tap opens the list.
        edge = { leg: Number(hit.dataset.leg), id: ev.pointerId, x: ev.clientX, y: ev.clientY, armed: !touch || !interactive, moved: false, touch, target: null };
        if (!touch) { svg.setPointerCapture(ev.pointerId); ev.preventDefault(); return; }
        if (!interactive) return;
        // Touch: a press and hold grabs the walk; moving sooner pans the map as usual.
        edge.timer = setTimeout(() => {
          if (!edge) return;
          edge.armed = true;
          drag = null;
          container.classList.add("cm-edge-dragging");
          navigator.vibrate?.(15);
          rubber({ clientX: edge.x, clientY: edge.y });
        }, 450);
      }
      if (!pans(ev)) return;
      svg.setPointerCapture(ev.pointerId);
      if (mode && view) {
        if (!sketch && !pointers.size) startSketch(ev);
        pointers.set(ev.pointerId, [ev.clientX, ev.clientY]);
        return;
      }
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
      if (edge && ev.pointerId === edge.id) {
        const far = Math.hypot(ev.clientX - edge.x, ev.clientY - edge.y) > 6;
        if (far && edge.touch && !interactive) { endEdge(ev, true); return; } // scrolling the page, not a tap
        if (!edge.armed) {
          if (edge.touch && Math.hypot(ev.clientX - edge.x, ev.clientY - edge.y) > 10) { clearTimeout(edge.timer); edge = null; }
          // (falls through to panning below)
        } else {
          if (far) edge.moved = true;
          if (edge.moved) { container.classList.add("cm-edge-dragging"); rubber(ev); setTarget(nearbyAt(ev)); }
          return;
        }
      }
      if (!pans(ev)) return;
      if (!pointers.has(ev.pointerId) || !view) return;
      if (sketch) { moveSketch(ev); return; }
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
    const up = (ev) => { if (edge && ev.pointerId === edge.id) endEdge(ev, ev.type === "pointercancel"); if (sketch && pointers.size === 1) endSketch(); pointers.delete(ev.pointerId); if (pointers.size < 2) pinch = null; if (!pointers.size) drag = null; };
    svg.addEventListener("pointerup", up);
    svg.addEventListener("pointercancel", up);
    if (interactive || cooperative) svg.addEventListener("wheel", (ev) => {
      if (!interactive && !ev.ctrlKey) return; // a plain wheel scrolls the page; a trackpad pinch zooms
      ev.preventDefault();
      const r = svg.getBoundingClientRect();
      zoomAt(ev.deltaY < 0 ? 1.25 : 0.8, (ev.clientX - r.left) / r.width, (ev.clientY - r.top) / r.height);
    }, { passive: false });
    if (cooperative && !interactive) {
      // Two fingers: pan and pinch. Touch events, because only they can stop the page from
      // scrolling once a gesture has started (pointer events can't with touch-action allowing pans).
      let two = null;
      const mid = (t) => { const r = svg.getBoundingClientRect(); return [((t[0].clientX + t[1].clientX) / 2 - r.left) / r.width, ((t[0].clientY + t[1].clientY) / 2 - r.top) / r.height]; };
      const dist = (t) => Math.hypot(t[0].clientX - t[1].clientX, t[0].clientY - t[1].clientY);
      svg.addEventListener("touchstart", (ev) => {
        if (ev.touches.length !== 2 || !view) { two = null; return; }
        ev.preventDefault();
        if (edge) endEdge(ev, true);
        two = { d: dist(ev.touches), m: mid(ev.touches), view: [...view] };
      }, { passive: false });
      svg.addEventListener("touchmove", (ev) => {
        if (!two || ev.touches.length !== 2) return;
        ev.preventDefault();
        const [v0, m0] = [two.view, two.m], m1 = mid(ev.touches);
        const f = dist(ev.touches) / Math.max(1, two.d);
        const maxW = Math.max((fitBox ? Math.max(fitBox[2], fitBox[3]) : v0[2]) * 4, data.maxView || 0);
        const w = Math.min(Math.max(v0[2] / f, 60), maxW), h = v0[3] * (w / v0[2]);
        // The map point under the fingers' first midpoint stays under their midpoint now.
        const px = v0[0] + m0[0] * v0[2], py = v0[1] + m0[1] * v0[3];
        setView([px - m1[0] * w, py - m1[1] * h, w, h]);
      }, { passive: false });
      const end = (ev) => { if (ev.touches.length < 2) two = null; };
      svg.addEventListener("touchend", end);
      svg.addEventListener("touchcancel", end);
    }
    controls.addEventListener("click", (ev) => {
      const z = ev.target.closest("button")?.dataset.z;
      if (z === "in") zoomAt(1.5); else if (z === "out") zoomAt(1 / 1.5); else if (z === "fit") fit();
    });
    }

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
      /** null = drag to pan; "shape" = trace an area; "circle" = drag out a circle. */
      setMode(m) { mode = m; container.classList.toggle("cm-drawing", !!m); },
      focus,
      get data() { return data; },
    };
  }

  return { create, bounds };
})();
