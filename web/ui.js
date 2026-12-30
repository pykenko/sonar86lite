// Building blocks shared by the pages: safe HTML, icons, covers, windows, menus.
import { artURL } from "./api.js";

export const $ = (selector, root = document) => root.querySelector(selector);

const escapes = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };

class Safe {
  constructor(text) { this.text = text; }
  toString() { return this.text; }
}

/** html`<b>${title}</b>` escapes every value, except HTML made by this same function. */
export function html(parts, ...values) {
  const show = (value) => {
    if (value === null || value === undefined || value === false) return "";
    if (Array.isArray(value)) return value.map(show).join("");
    return value instanceof Safe ? value.text : String(value).replace(/[&<>"']/g, (c) => escapes[c]);
  };
  return new Safe(parts.reduce((all, part, i) => all + show(values[i - 1]) + part));
}

export const icon = (name, className = "") => html`<svg class="${className}" aria-hidden="true"><use href="#i-${name}"/></svg>`;

export const iconButton = (action, name, label, className = "") =>
  html`<button class="icon ${className}" data-do="${action}" title="${label}" aria-label="${label}">${icon(name)}</button>`;

export const artwork = (track, size) => html`
  <span class="art" style="--size:${size}px">${icon("note")}${
    track?.art && html`<img src="${artURL(track, size * 2)}" alt="" loading="lazy" draggable="false">`}</span>`;

export function formatTime(seconds) {
  if (!Number.isFinite(seconds) || seconds < 0) return "0:00";
  const s = Math.floor(seconds);
  const two = (n) => String(n).padStart(2, "0");
  return s >= 3600 ? `${Math.floor(s / 3600)}:${two(Math.floor(s / 60) % 60)}:${two(s % 60)}` : `${Math.floor(s / 60)}:${two(s % 60)}`;
}

export const count = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

let toastTimer;
export function toast(message) {
  const element = $("#toast");
  element.textContent = message;
  element.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { element.hidden = true; }, 4000);
}

/** Opens a window. Closes (and disappears) with Esc or any [data-close] button. */
export function openDialog(content, { width = 460, onClose } = {}) {
  const dialog = document.createElement("dialog");
  dialog.style.setProperty("--width", `${width}px`);
  dialog.innerHTML = content;
  dialog.addEventListener("click", (event) => { if (event.target.closest("[data-close]")) dialog.close(); });
  dialog.addEventListener("close", () => { dialog.remove(); onClose?.(); });
  document.body.append(dialog);
  dialog.showModal();
  return dialog;
}

export function message(title, text) {
  openDialog(html`<h2>${title}</h2><p class="selectable">${text}</p>
    <div class="actions"><button class="button main" data-close autofocus>OK</button></div>`);
}

export function confirmDialog(title, text, button, action) {
  const dialog = openDialog(html`<h2>${title}</h2><p>${text}</p>
    <div class="actions"><button class="button" data-close>Cancel</button>
    <button class="button danger" data-close id="confirm">${button}</button></div>`, { width: 400 });
  $("#confirm", dialog).onclick = action;
}

// MARK: - Menu

/** Items: {label, run, danger, disabled}, {label, items} for a submenu, or null for a line. */
export function openMenu(x, y, items) {
  const menu = $("#menu");
  menu.replaceChildren(...items.flatMap(menuItem));
  menu.hidden = false;
  place(menu, x, y);
  $("button:enabled", menu)?.focus({ preventScroll: true });
}

function place(menu, x, y) {
  menu.style.left = `${Math.max(8, Math.min(x, innerWidth - menu.offsetWidth - 8))}px`;
  menu.style.top = `${Math.max(8, Math.min(y, innerHeight - menu.offsetHeight - 8))}px`;
}

function menuItem(item) {
  if (!item) return [document.createElement("hr")];
  const button = document.createElement("button");
  button.setAttribute("role", "menuitem");
  button.textContent = item.label;
  button.disabled = Boolean(item.disabled);
  button.classList.toggle("red", Boolean(item.danger));
  if (!item.items) {
    button.onclick = () => { closeMenu(); item.run(); };
    return [button];
  }
  button.textContent += " ▸";
  const sub = document.createElement("div");
  sub.className = "sub";
  sub.hidden = true;
  sub.replaceChildren(...item.items.flatMap(menuItem));
  button.onclick = () => {
    sub.hidden = !sub.hidden;
    button.textContent = item.label + (sub.hidden ? " ▸" : " ▾");
    const menu = $("#menu");
    place(menu, menu.offsetLeft, menu.offsetTop);
  };
  return [button, sub];
}

export function closeMenu() { $("#menu").hidden = true; }

addEventListener("pointerdown", (event) => { if (!event.target.closest("#menu")) closeMenu(); }, true);
addEventListener("blur", closeMenu);
addEventListener("resize", closeMenu);
addEventListener("keydown", (event) => {
  const menu = $("#menu");
  if (menu.hidden) return;
  if (event.key === "Escape" || event.key === "Tab") {
    closeMenu();
  } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
    const buttons = [...menu.querySelectorAll("button:enabled")].filter((b) => b.offsetParent);
    const step = event.key === "ArrowDown" ? 1 : -1;
    buttons[(buttons.indexOf(document.activeElement) + step + buttons.length) % buttons.length]?.focus();
  } else {
    if (event.key === "Enter" || event.key === " ") event.stopImmediatePropagation();   // presses the item
    return;
  }
  event.preventDefault();
  event.stopImmediatePropagation();
}, true);
