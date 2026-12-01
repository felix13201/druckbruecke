// Protokoll: Wer hat wann was gemacht?

import { get } from "../api.js";
import { $, debounce, fmt, html, icon, mount } from "../dom.js";

const PAGE = 100;

export async function render({ el, app, isCurrent }) {
  app.setCrumbs([{ label: "Protokoll" }]);
  mount(el, html`
    <div class="page-head"><div><h1>Protokoll</h1><div class="sub">Alle Änderungen und Verteilungen – nachvollziehbar, wer wann was getan hat.</div></div></div>
    <div class="card">
      <div class="toolbar"><div class="search">${icon.search}<input type="search" id="q" placeholder="Suche in Beschreibung, Benutzer oder Aktion …" aria-label="Protokoll durchsuchen"></div></div>
      <div class="table-wrap"><table class="table"><thead><tr><th>Zeitpunkt</th><th>Benutzer</th><th>Vorgang</th><th>IP</th></tr></thead><tbody id="rows"></tbody></table></div>
      <div class="card-foot row end"><button class="btn sm" id="more">Ältere laden</button></div>
    </div>`);
  let entries = [];
  let q = "";
  const load = async (append) => {
    const before = append && entries.length ? `&before=${entries[entries.length - 1].id}` : "";
    const { entries: page } = await get(`/audit?limit=${PAGE}&q=${encodeURIComponent(q)}${before}`);
    if (!isCurrent()) return;
    entries = append ? entries.concat(page) : page;
    mount($("#rows", el), entries.length ? entries.map((e) => html`<tr>
      <td class="nowrap">${fmt.dateTime(e.at)}</td><td>${e.username || html`<span class="muted">System</span>`}</td>
      <td class="break">${e.summary}<span class="sub mono">${e.action}</span></td><td class="small muted mono">${e.ip}</td></tr>`)
      : html`<tr><td colspan="4" class="muted">Keine Einträge.</td></tr>`);
    $("#more", el).classList.toggle("hidden", page.length < PAGE);
  };
  $("#q", el).addEventListener("input", debounce((ev) => { q = ev.target.value.trim(); load(false); }, 250));
  $("#more", el).addEventListener("click", () => load(true));
  await load(false);
}
