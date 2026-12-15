/* Drag to change a number: press on any number box and drag. Right or up adds,
   left or down takes away, one step per ~12 px, within the box's min and max.
   Typing and the arrows still work: a press without a drag just focuses the box.
   On touch screens only sideways drags change the number, so swiping up and down
   over a box still scrolls the page. */
"use strict";

(() => {
  const PX_PER_STEP = 12;
  const START_PX = 6; // movement before a press counts as a drag
  let drag = null;

  const isNumber = (el) => el instanceof HTMLInputElement && el.type === "number" && !el.disabled && !el.readOnly;
  const num = (v, fallback) => (v === "" || v == null || Number.isNaN(Number(v)) ? fallback : Number(v));

  document.addEventListener("pointerdown", (ev) => {
    const input = ev.target;
    if (!isNumber(input) || ev.button !== 0) return;
    // Leave the browser's own up/down arrows (right edge, mouse only) alone.
    if (ev.pointerType === "mouse" && ev.offsetX > input.clientWidth - 22) return;
    const min = num(input.min, -Infinity), max = num(input.max, Infinity);
    drag = {
      input, id: ev.pointerId, x: ev.clientX, y: ev.clientY, touch: ev.pointerType !== "mouse",
      start: num(input.value, Number.isFinite(min) ? min : 0), step: num(input.step, 1) || 1, min, max, moved: false,
    };
    if (!drag.touch) ev.preventDefault(); // no text selection while dragging; focus happens on release
  });

  document.addEventListener("pointermove", (ev) => {
    if (!drag || ev.pointerId !== drag.id) return;
    const dx = ev.clientX - drag.x, dy = drag.y - ev.clientY; // up is positive
    if (!drag.moved) {
      if (Math.hypot(dx, dy) < START_PX) return;
      if (drag.touch && Math.abs(dy) > Math.abs(dx)) { drag = null; return; } // a scroll, not a drag
      drag.moved = true;
      drag.input.classList.add("dragging");
      document.body.classList.add("dragging-number");
    }
    const delta = drag.touch ? dx : (Math.abs(dx) >= Math.abs(dy) ? dx : dy);
    let value = drag.start + Math.round(delta / PX_PER_STEP) * drag.step;
    value = Math.min(drag.max, Math.max(drag.min, value));
    if (String(value) !== drag.input.value) {
      drag.input.value = String(value);
      drag.input.dispatchEvent(new Event("input", { bubbles: true }));
    }
  });

  const finish = (ev) => {
    if (!drag || ev.pointerId !== drag.id) return;
    const { input, moved, touch } = drag;
    drag = null;
    input.classList.remove("dragging");
    document.body.classList.remove("dragging-number");
    if (moved) {
      input.dispatchEvent(new Event("change", { bubbles: true }));
      if (touch) input.blur(); // don't pop the keyboard up after a drag
      const stopClick = (e) => { e.preventDefault(); e.stopPropagation(); };
      input.addEventListener("click", stopClick, { capture: true, once: true });
      setTimeout(() => input.removeEventListener("click", stopClick, { capture: true }), 0);
    } else if (!touch && ev.type === "pointerup") {
      input.focus();
      input.select();
    }
  };
  document.addEventListener("pointerup", finish);
  document.addEventListener("pointercancel", finish);
})();
