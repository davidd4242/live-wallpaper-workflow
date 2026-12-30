"use strict";

// What moves on this page and cannot be written as a CSS transition. The times
// and curves are Astryx's motion tokens; motion.css holds the same ones.
const Motion = (() => {
  const system = matchMedia("(prefers-reduced-motion: reduce)");
  const TIME = {fast: 175, fastMax: 230, mediumMin: 310, medium: 410, mediumMax: 550};
  const EASE = "cubic-bezier(.24,1,.4,1)", LEAVE = "cubic-bezier(.3,0,.6,.6)";

  // The same curve for things drawn by script: quick to start, soft to land.
  const bend = (a, b, t) => ((1 - 3 * b + 3 * a) * t + (3 * b - 6 * a)) * t * t + 3 * a * t;
  function ease(x) {
    if (x <= 0) return 0;
    if (x >= 1) return 1;
    let low = 0, high = 1, t = x;
    for (let i = 0; i < 18; i++) {
      const at = bend(.24, .4, t);
      if (Math.abs(at - x) < 1e-4) break;
      if (at < x) low = t; else high = t;
      t = (low + high) / 2;
    }
    return bend(1, 1, t);
  }

  // A number on its way to another. The clock starts at the first frame drawn,
  // so work done between the click and that frame does not eat the movement.
  class Tween {
    constructor(value) { this.snap(value); }
    snap(value) { this.from = this.to = value; this.length = this.past = 0; this.began = null; }
    aim(value, length) {
      if (!length || system.matches) return this.snap(value);
      if (value === this.to) return;
      this.from = this.value; this.to = value; this.length = length; this.past = 0; this.began = null;
    }
    tick(time) {
      if (!this.length) return false;
      this.began ??= time;
      this.past = Math.max(0, time - this.began);
      if (this.past >= this.length) this.snap(this.to);
      return this.length > 0;
    }
    get moving() { return this.length > 0; }
    // How far along, from 0 to 1. A part of the run gives followers their own start and end.
    part(start = 0, end = 1) { return this.length ? ease((this.past / this.length - start) / (end - start)) : 1; }
    get value() { return this.from + (this.to - this.from) * this.part(); }
  }

  const after = (item, run) => Promise.allSettled(item.getAnimations().map(animation => animation.finished)).then(run);

  function enter(item, {delay = 0, x = 0, y = 6} = {}) {
    if (system.matches) return;
    item.animate([{opacity: 0, transform: `translate(${x}px,${y}px)`}, {opacity: 1, transform: "none"}],
      {duration: TIME.fastMax, delay, easing: EASE, fill: "backwards"});
  }

  // Items already in sight arrive one after another; the rest are simply there.
  function cascade(scroller, items) {
    if (system.matches) return;
    const {top, bottom} = scroller.getBoundingClientRect();
    let count = 0;
    for (const item of items) {
      const box = item.getBoundingClientRect();
      if (!box.height || box.bottom < top) continue;
      if (box.top > bottom || count > 24) break;
      enter(item, {delay: count++ * 14});
    }
  }

  // Astryx's segmented control: the chosen button's surface slides over from
  // the button that was chosen before.
  function glide(group) {
    const on = value => value === "true", chosen = ["aria-pressed", "aria-selected"];
    group.classList.add("glide");
    new MutationObserver(records => {
      if (system.matches) return;
      let before = null, now = null;
      for (const {target, attributeName, oldValue} of records) {
        const is = on(target.getAttribute(attributeName));
        if (target.parentNode !== group || is === on(oldValue)) continue;
        if (is) now = target; else before = target;
      }
      if (!before || !now) return;
      const a = before.getBoundingClientRect(), b = now.getBoundingClientRect();
      if (!a.width || !b.width) return;
      now.animate([
        {left: a.left - b.left + "px", right: b.right - a.right + "px", top: a.top - b.top + "px", bottom: b.bottom - a.bottom + "px"},
        {left: 0, right: 0, top: 0, bottom: 0}
      ], {duration: TIME.medium, easing: EASE, pseudoElement: "::before"});
    }).observe(group, {subtree: true, attributes: true, attributeFilter: chosen, attributeOldValue: true});
  }

  // Panels stacked in a column: after `change` folds, shows or hides one of
  // them, each panel grows or shrinks to the height it has been given.
  const running = new Map();
  function reflow(column, change) {
    if (system.matches) return change();
    const items = [...column.children], before = items.map(item => item.offsetHeight);
    for (const item of items) { running.get(item)?.cancel(); item.classList.remove("is-moving"); }
    change();
    const now = items.map(item => item.offsetHeight);
    items.forEach((item, at) => {
      if (before[at] === now[at]) return;
      const state = height => ({height: height + "px", opacity: height ? 1 : 0, marginBottom: height ? "0px" : "-4px"});
      item.classList.add("is-moving");
      const animation = item.animate([state(before[at]), state(now[at])], {duration: TIME.medium, easing: EASE});
      running.set(item, animation);
      animation.onfinish = () => { running.delete(item); item.classList.remove("is-moving"); };
    });
  }

  // The whole page fades from one look to another.
  function swap(change) {
    if (system.matches || !document.startViewTransition || document.hidden) return change();
    const run = document.startViewTransition(change);
    for (const step of [run.ready, run.finished]) step.catch(() => {});
  }

  // A dialog comes from the side of the button that opened it.
  addEventListener("click", event => {
    const button = event.target.closest?.("button");
    if (!button) return;
    const box = button.getBoundingClientRect(), x = box.left + box.width / 2 - innerWidth / 2, y = box.top + box.height / 2 - innerHeight / 2, far = Math.hypot(x, y) || 1;
    for (const dialog of document.querySelectorAll("dialog:not([open])")) {
      dialog.style.setProperty("--from-x", Math.round(x / far * 16) + "px");
      dialog.style.setProperty("--from-y", Math.round(y / far * 16) + "px");
    }
  }, true);

  return {TIME, EASE, LEAVE, Tween, after, enter, cascade, glide, reflow, swap, get still() { return system.matches; }};
})();
