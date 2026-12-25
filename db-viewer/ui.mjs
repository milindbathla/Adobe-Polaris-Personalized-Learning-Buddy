// Small pieces of the app's look. Values are escaped here; `href` arguments come from href(), already escaped.
import { esc } from "./html.mjs";

// The same word always gets the same one of five colours (theme.mjs .h0-.h4).
export const hue = (word) => `h${[...String(word)].reduce((n, c) => n + c.charCodeAt(0), 0) % 5}`;
export const chip = (words) => `<span class="chip-hue ${hue(words)}">${esc(words)}</span>`;
export const ring = (value, max, middle, name, under = "") => `<svg class="ring" viewBox="0 0 36 36" role="img" aria-label="${esc(name)}"><circle cx="18" cy="18" r="15.9"/>${
  value > 0 ? `<circle class="fill" cx="18" cy="18" r="15.9" pathLength="100" stroke-dasharray="${Math.min(100, (100 * value) / max)} 100" transform="rotate(-90 18 18)"/>` : ""}<text x="18" y="${under ? 19 : 21}">${esc(middle)}</text>${
  under ? `<text class="under" x="18" y="26">${esc(under)}</text>` : ""}</svg>`;

const shown = (value) => (value === null || value === undefined || value === "" ? "—" : esc(value));

export const card = (label, value, note = "", action) => `<div class="card stat"><span>${esc(label)}</span><b>${shown(value)}</b>${
  note ? `<small>${esc(note)}</small>` : ""}${action ? `<a class="btn small" href="${action.href}">${esc(action.text)}</a>` : ""}</div>`;

export const pills = (items, name) => `<div class="pills" role="group" aria-label="${esc(name)}">${items.map((i) =>
  `<a href="${i.href}"${i.on ? ' class="on" aria-current="true"' : ""}>${esc(i.text)}</a>`).join("")}</div>`;

export const drawer = (title, forName, body, closeHref) => `<a class="shade" href="${closeHref}" aria-hidden="true" tabindex="-1"></a>
  <aside class="drawer" role="dialog" aria-label="${esc(title)}"><div class="drawer-head"><div><small>${esc(forName)}</small><h2>${esc(title)}</h2></div>
  <a class="close" href="${closeHref}" aria-label="Close" autofocus>×</a></div>${body.replaceAll("<button>Check</button>", `<button>Check</button> <a class="btn cancel" href="${closeHref}">Cancel</a>`)}</aside>`;

export const banner = (tone, html) => `<div class="banner ${tone}" role="${tone === "good" ? "status" : "alert"}">${html}</div>`;
