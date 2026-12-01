// Druckerliste

import { get } from "../api.js";
import { $, debounce, html, icon, mount, on } from "../dom.js";
import { emptyState } from "../ui.js";

export async function render({ el, app, query, isCurrent, onCleanup }) {
  app.setCrumbs([{ label: "Drucker" }]);
  const [{ printers }, { sites }] = await Promise.all([get("/printers"), get("/sites")]);
  if (!isCurrent()) return;
  const state = { q: query.q || "", site: query.standort || "", filter: query.filter || "" };

  mount(el, html`
    <div class="page-head"><div><h1>Drucker</h1><div class="sub">Alle Drucker aller Standorte.</div></div>
      <div class="page-actions"><a class="btn primary" href="#/drucker/neu">${icon.plus} Neuer Drucker</a></div></div>
    <div class="card">
      ${printers.length ? html`
        <div class="toolbar">
          <div class="search">${icon.search}<input type="search" id="q" placeholder="Name, Modell, Adresse oder Standort …" value="${state.q}" aria-label="Drucker suchen"></div>
          <select id="site" aria-label="Standort"><option value="">Alle Standorte</option>${sites.map((s) => html`<option value="${s.id}" ${String(s.id) === state.site ? html`selected` : ""}>${s.name}</option>`)}</select>
          <select id="filter" aria-label="Paketstatus"><option value="">Alle</option><option value="offen" ${state.filter === "offen" ? html`selected` : ""}>Nicht hochgeladen</option></select>
        </div>
        <div class="table-wrap"><table class="table"><thead><tr><th>Name</th><th>Standort</th><th>Modell</th><th>Adresse</th><th>Paket</th></tr></thead>
          <tbody id="rows"></tbody></table></div>
        <div id="none" class="empty hidden"><p>Keine Drucker passen zum Filter.</p></div>` :
        emptyState({ title: "Noch keine Drucker", text: "Lege einen Drucker an: Treiber wählen, Modell wählen, IP-Adresse eintragen.", iconSvg: icon.printer,
          action: html`<a class="btn primary" href="#/drucker/neu">${icon.plus} Neuer Drucker</a>` })}
    </div>`);
  if (!printers.length) return;

  const draw = () => {
    const q = state.q.toLowerCase();
    const rows = printers.filter((p) => (!state.site || String(p.siteId) === state.site)
      && (!state.filter || !p.uploadedCurrent)
      && (!q || [p.name, p.model, p.address, p.siteName, p.location, p.productId].join(" ").toLowerCase().includes(q)));
    mount($("#rows", el), rows.map((p) => html`<tr class="link" data-href="#/drucker/${p.id}">
      <td><a href="#/drucker/${p.id}">${p.name}</a><span class="sub">${p.location}</span></td>
      <td>${p.siteName}</td><td class="break">${p.model}</td><td class="mono">${p.address}</td>
      <td>${p.uploadedCurrent ? html`<span class="badge ok">Aktuell · v${p.packageVersion}</span>` : p.packageVersion ? html`<span class="badge warn">Änderungen offen</span>` : html`<span class="badge plain">Nicht hochgeladen</span>`}</td></tr>`));
    $("#none", el).classList.toggle("hidden", rows.length > 0);
    const params = new URLSearchParams(Object.entries({ q: state.q, standort: state.site, filter: state.filter }).filter(([, v]) => v));
    history.replaceState(null, "", `#/drucker${params.toString() ? `?${params}` : ""}`);
  };
  $("#q", el).addEventListener("input", debounce((ev) => { state.q = ev.target.value.trim(); draw(); }, 120));
  $("#site", el).addEventListener("change", (ev) => { state.site = ev.target.value; draw(); });
  $("#filter", el).addEventListener("change", (ev) => { state.filter = ev.target.value; draw(); });
  onCleanup(on(el, "click", "tr[data-href]", (ev, tr) => { if (!ev.target.closest("a")) location.hash = tr.dataset.href; }));
  draw();
}
