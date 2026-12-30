"use strict";

// Astryx DropdownMenu and Selector as plain elements: one floating list, used
// by the menu bar, right-click menus and every drop-down field on the page.
const Popup = (() => {
  const CHECK = '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3.5 8.500 6.500 11.500 12.500 4.500"/></svg>';
  let current = null;

  const make = (tag, className, text) => {
    const item = document.createElement(tag);
    if (className) item.className = className;
    if (text !== undefined) item.textContent = text;
    return item;
  };

  function row(entry, choice, listbox) {
    const button = make("button", "menu-item");
    button.type = "button";
    button.disabled = !!entry.disabled;
    button.tabIndex = -1;
    const marked = typeof entry.checked === "boolean";
    button.setAttribute("role", listbox ? "option" : marked ? (entry.radio ? "menuitemradio" : "menuitemcheckbox") : "menuitem");
    if (marked) button.setAttribute(listbox ? "aria-selected" : "aria-checked", String(entry.checked));
    if (choice) {
      const mark = make("span", "menu-check");
      if (entry.checked) mark.innerHTML = CHECK;
      button.append(mark);
    }
    button.append(make("span", "menu-label", entry.label));
    if (entry.keys) button.append(make("kbd", "", entry.keys));
    button.onclick = () => { close(true); entry.run?.(); };
    button.onpointermove = () => { if (!button.disabled) button.focus({preventScroll: true}); };
    return button;
  }

  // entries: {label, run, checked, radio, disabled, keys}, {heading}, or null for a divider.
  function open(anchor, entries, {label, point, wide = false, listbox = false, onClose, onSide} = {}) {
    const swapped = !!current;
    close(false, true);
    const box = make("div", "menu");
    // Going along the menu bar, the next list takes the place of the last.
    box.classList.toggle("is-swapped", swapped);
    box.popover = "auto";
    box.setAttribute("role", listbox ? "listbox" : "menu");
    if (label) box.setAttribute("aria-label", label);
    const choice = entries.some(entry => typeof entry?.checked === "boolean");
    for (const entry of entries) {
      if (!entry) { box.append(make("hr")); continue; }
      box.append(entry.heading ? make("p", "menu-heading", entry.heading) : row(entry, choice, listbox));
    }
    // A modal dialog makes everything outside it inert, so the list goes inside.
    (anchor.closest("dialog") ?? document.body).append(box);
    const mine = current = {anchor, box, onClose, refocus: false};
    box.addEventListener("toggle", event => { if (event.newState === "closed") finish(mine); });
    box.addEventListener("contextmenu", event => event.preventDefault());
    box.addEventListener("keydown", event => {
      event.stopPropagation();
      const items = [...box.querySelectorAll("button:enabled")], at = items.indexOf(document.activeElement);
      const go = index => items[(index + items.length) % items.length]?.focus();
      if (event.key === "ArrowDown") go(at + 1);
      else if (event.key === "ArrowUp") go(at < 0 ? -1 : at - 1);
      else if (event.key === "Home") go(0);
      else if (event.key === "End") go(-1);
      else if (event.key === "Escape" || event.key === "Tab") close(true);
      else if (onSide && (event.key === "ArrowLeft" || event.key === "ArrowRight")) onSide(event.key === "ArrowRight" ? 1 : -1);
      else return;
      event.preventDefault();
    });
    if (wide) box.style.minWidth = anchor.offsetWidth + "px";
    box.showPopover();
    place(box, point ? {left: point.x, right: point.x, top: point.y, bottom: point.y} : anchor.getBoundingClientRect(), point ? 0 : 4);
    anchor.setAttribute("aria-expanded", "true");
    (box.querySelector("button[aria-selected=true]:enabled") ?? box.querySelector("button:enabled"))?.focus({preventScroll: true});
    return mine;
  }

  function place(box, near, gap) {
    const w = box.offsetWidth, h = box.offsetHeight, edge = 8;
    const below = near.bottom + gap + h <= innerHeight - edge || near.top < innerHeight / 2;
    const left = Math.max(edge, Math.min(innerWidth - edge - w, near.left));
    box.style.left = left + "px";
    box.style.top = (below ? near.bottom + gap : Math.max(edge, near.top - gap - h)) + "px";
    box.style.maxHeight = (below ? innerHeight - edge - near.bottom - gap : near.top - gap - edge) + "px";
    // It grows out of the button, or the point, it belongs to.
    box.style.transformOrigin = `${near.left - left}px ${below ? "0" : "100%"}`;
  }
  function finish(menu, atOnce = false) {
    if (menu.done) return;
    menu.done = true;
    if (current === menu) current = null;
    menu.anchor.setAttribute("aria-expanded", "false");
    if (atOnce) menu.box.remove();
    else {
      if (menu.box.matches(":popover-open")) menu.box.hidePopover();
      Motion.after(menu.box, () => menu.box.remove());
    }
    if (menu.refocus && menu.anchor.isConnected) menu.anchor.focus({preventScroll: true});
    menu.onClose?.();
  }
  function close(refocus = false, atOnce = false) {
    if (!current) return;
    const menu = current;
    menu.refocus = refocus;
    finish(menu, atOnce);
  }

  // The native field stays the source of truth, so its owner needs no change.
  function selector(select) {
    const button = make("button", "selector"), text = make("span");
    button.type = "button";
    button.id = select.id + "Button";
    button.setAttribute("aria-haspopup", "listbox");
    button.setAttribute("aria-expanded", "false");
    button.append(text);
    button.insertAdjacentHTML("beforeend", '<svg class="glyph" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg>');
    const label = document.querySelector(`label[for="${select.id}"]`) ?? document.getElementById(select.getAttribute("aria-labelledby"));
    if (label) {
      label.id ||= select.id + "Label";
      if (label.htmlFor) label.htmlFor = button.id;
      text.id = select.id + "Value";
      button.setAttribute("aria-labelledby", label.id + " " + text.id);
    }
    const sync = () => {
      text.textContent = select.selectedOptions[0]?.textContent ?? "";
      button.disabled = select.disabled;
    };
    const native = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value");
    Object.defineProperty(select, "value", {
      configurable: true,
      get() { return native.get.call(this); },
      set(value) { native.set.call(this, value); sync(); }
    });
    new MutationObserver(sync).observe(select, {attributes: true, attributeFilter: ["disabled"], childList: true, characterData: true, subtree: true});
    button.onclick = () => open(button, [...select.options].map(option => ({
      label: option.textContent, disabled: option.disabled, checked: option.selected,
      run() {
        if (option.selected) return;
        select.value = option.value;
        select.dispatchEvent(new Event("change", {bubbles: true}));
      }
    })), {wide: true, listbox: true, label: label?.textContent});
    button.onkeydown = event => {
      if (event.key === "ArrowDown" || event.key === "ArrowUp") { event.preventDefault(); button.click(); }
    };
    select.hidden = true;
    select.after(button);
    sync();
  }

  return {open, close, selector, get anchor() { return current?.anchor ?? null; }};
})();
