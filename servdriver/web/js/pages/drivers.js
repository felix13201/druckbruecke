// Treiberbibliothek

import { del, get, patch, upload } from "../api.js";
import { $, debounce, fmt, html, icon, mount, on } from "../dom.js";
import { confirm, emptyState, field, modal, signerBadge, toast, toastError } from "../ui.js";

export async function render(ctx) {
  if (ctx.view === "detail") return renderDetail(ctx, ctx.params.id);
  return renderList(ctx);
}

async function renderList({ el, app, isCurrent, onCleanup }) {
  app.setCrumbs([{ label: "Treiber" }]);
  const { drivers, sevenZip } = await get("/drivers");
  if (!isCurrent()) return;
  mount(el, html`
    <div class="page-head"><div><h1>Treiber</h1><div class="sub">Gemeinsame Bibliothek der Herstellertreiber für alle Standorte.</div></div></div>
    <label class="dropzone" id="drop">
      ${icon.upload}
      <div><strong>Treiberpaket hierher ziehen</strong> oder <span class="link">Datei auswählen</span></div>
      <div class="small">ZIP${sevenZip ? ", EXE, CAB oder 7z" : " (EXE-Pakete vorher entpacken)"} – z. B. „Universal Print Driver“ von der Hersteller-Website. Mehrere Dateien möglich.</div>
      <input type="file" id="file" class="sr-only" multiple accept=".zip,.exe,.cab,.7z,.msi">
    </label>
    <div id="uploads" class="stack-sm"></div>
    <br>
    <div class="card">
      ${drivers.length ? html`
        <div class="toolbar"><div class="search">${icon.search}<input type="search" id="filter" placeholder="Hersteller, Treiber oder Modell suchen …" aria-label="Treiber filtern"></div></div>
        <div class="table-wrap"><table class="table"><thead><tr><th>Treiber</th><th>Hersteller</th><th>INF / Version</th><th>Signatur</th><th class="num">Modelle</th><th class="num">Drucker</th><th>Importiert</th></tr></thead>
        <tbody id="rows">${drivers.map(row)}</tbody></table></div>` :
        emptyState({ title: "Noch keine Treiber", text: "Lade das Treiberpaket eines Herstellers hoch – Modelle und Signatur werden automatisch erkannt." })}
    </div>`);

  const filter = $("#filter", el);
  if (filter) {
    filter.addEventListener("input", debounce(() => {
      const q = filter.value.trim().toLowerCase();
      $("#rows", el).querySelectorAll("tr").forEach((tr) => tr.classList.toggle("hidden", q && !tr.dataset.search.includes(q)));
    }, 120));
  }
  onCleanup(on(el, "click", "tr[data-href]", (ev, tr) => { if (!ev.target.closest("a")) location.hash = tr.dataset.href; }));

  const drop = $("#drop", el);
  const input = $("#file", el);
  ["dragenter", "dragover"].forEach((t) => drop.addEventListener(t, (ev) => { ev.preventDefault(); drop.classList.add("drag"); }));
  ["dragleave", "drop"].forEach((t) => drop.addEventListener(t, (ev) => { ev.preventDefault(); drop.classList.remove("drag"); }));
  drop.addEventListener("drop", (ev) => startUploads([...ev.dataTransfer.files]));
  input.addEventListener("change", () => { startUploads([...input.files]); input.value = ""; });

  async function startUploads(files) {
    if (!files.length) return;
    let imported = 0;
    for (const file of files) {
      const box = document.createElement("div");
      box.className = "card";
      mount(box, html`<div class="card-body stack-sm"><div class="row between"><strong class="break">${file.name}</strong><span class="small muted">${fmt.bytes(file.size)}</span></div>
        <div class="progress"><span></span></div><div class="small muted" data-state>Wird hochgeladen …</div></div>`);
      $("#uploads", el).appendChild(box);
      const bar = $(".progress > span", box);
      const state = $("[data-state]", box);
      try {
        const res = await upload("/drivers/upload", file, (p) => {
          bar.style.width = `${Math.round(p * 100)}%`;
          if (p >= 1) state.textContent = "Wird entpackt und ausgewertet …";
        });
        imported++;
        const d = res.driver;
        mount(box, html`<div class="card-body"><div class="alert ok">${icon.check}<div><strong>${d.label}</strong> importiert:
          ${fmt.plural(d.infs.length, "Treiber-INF", "Treiber-INFs")}, ${fmt.plural(d.modelCount, "Modell", "Modelle")}.
          <a href="#/treiber/${d.id}">Ansehen</a></div></div></div>`);
      } catch (err) {
        mount(box, html`<div class="card-body"><div class="alert danger">${icon.alert}<div><strong>${file.name}:</strong> ${err.message}</div></div></div>`);
      }
    }
    if (imported) {
      toast(`${fmt.plural(imported, "Treiber", "Treiber")} importiert.`, "ok");
      const { drivers: fresh } = await get("/drivers");
      const tbody = $("#rows", el);
      if (tbody) mount(tbody, fresh.map(row)); else app.navigate("#/treiber");
    }
  }
}

function row(d) {
  const signers = d.infs.map((i) => i.signer);
  const search = [d.label, d.provider, ...d.infs.map((i) => `${i.infName} ${(i.manufacturers || []).join(" ")}`)].join(" ").toLowerCase();
  return html`<tr class="link" data-href="#/treiber/${d.id}" data-search="${search}">
    <td><a href="#/treiber/${d.id}">${d.label}</a><span class="sub">${d.sourceName}</span></td>
    <td>${d.provider || "–"}</td>
    <td>${d.infs.map((i) => html`<div class="mono small">${i.infName} <span class="muted">${i.driverVersion}</span></div>`)}</td>
    <td>${signerBadge(signers[0])}</td>
    <td class="num">${d.modelCount}</td>
    <td class="num">${d.printerCount}</td>
    <td class="nowrap">${fmt.date(d.importedAt)}<span class="sub">${d.importedBy}</span></td></tr>`;
}

async function renderDetail({ el, app, isCurrent }, id) {
  const { driver } = await get(`/drivers/${encodeURIComponent(id)}`);
  if (!isCurrent()) return;
  app.setCrumbs([{ label: "Treiber", href: "#/treiber" }, { label: driver.label }]);
  mount(el, html`
    <div class="page-head">
      <div><h1>${driver.label}</h1><div class="sub">${driver.provider} · ${fmt.plural(driver.modelCount, "Modell", "Modelle")} · ${fmt.bytes(driver.sizeBytes)} · importiert ${fmt.dateTime(driver.importedAt)}</div></div>
      <div class="page-actions">
        <a class="btn primary" href="#/drucker/neu?treiber=${driver.id}">${icon.plus} Drucker mit diesem Treiber</a>
        <button class="btn" id="rename">${icon.edit} Umbenennen</button>
        <button class="btn ghost link-danger" id="delete">${icon.trash} Löschen</button>
      </div>
    </div>
    ${driver.errors.length ? html`<div class="alert warn">${icon.alert}<div>Einige INF-Dateien konnten nicht gelesen werden: ${driver.errors.join("; ")}</div></div><br>` : ""}
    ${driver.infs.map((inf) => html`
      <div class="card"><div class="card-head"><div><h2 class="mono">${inf.infName}</h2><div class="sub mono">${inf.relPath}</div></div>${signerBadge(inf.signer)}</div>
        <div class="card-body stack">
          <dl class="props">
            <dt>Hersteller (Provider)</dt><dd>${inf.provider}</dd>
            <dt>Version</dt><dd>${inf.driverVersion} <span class="muted">vom ${inf.driverDate}</span></dd>
            <dt>Architekturen</dt><dd>${inf.architectures.join(", ") || "–"}</dd>
            <dt>Treibertyp</dt><dd>${inf.isV4 ? "Typ 4 (v4)" : "Typ 3 (v3)"}</dd>
            <dt>Signatur</dt><dd>${inf.signer ? html`${inf.signer.kind === "whql" ? "Microsoft (WHQL)" : inf.signer.publisher}${inf.signer.validUntil ? html` <span class="muted">· Zertifikat gültig bis ${fmt.date(inf.signer.validUntil)}</span>` : ""}` : "keine Katalogdatei"}</dd>
          </dl>
          ${inf.warnings.length ? html`<div class="alert warn">${icon.alert}<div>${inf.warnings.join(" · ")}</div></div>` : ""}
          <div><div class="search">${icon.search}<input type="search" data-model-filter placeholder="${fmt.plural(inf.models.length, "Modell", "Modelle")} durchsuchen …" aria-label="Modelle durchsuchen"></div></div>
          <div class="table-wrap"><table class="table"><thead><tr><th>Modell</th><th>Hersteller</th><th>Hardware-IDs</th></tr></thead><tbody>
            ${inf.models.map((m) => html`<tr data-model="${m.name.toLowerCase()}"><td>${m.name}${m.nameDe ? html`<span class="sub">deutsch: ${m.nameDe}</span>` : ""}</td><td>${m.manufacturer}</td>
              <td class="small mono muted break">${m.hardwareIds.slice(0, 3).join(", ")}</td></tr>`)}
          </tbody></table></div>
        </div></div><br>`)}
    <div class="card"><div class="card-head"><h2>Verwendet von</h2></div>
      ${driver.printers.length ? html`<div class="table-wrap"><table class="table"><tbody>${driver.printers.map((p) => html`<tr><td><a href="#/drucker/${p.id}">${p.name}</a></td><td>${p.site}</td><td class="break">${p.model}</td></tr>`)}</tbody></table></div>`
        : html`<div class="empty"><p>Noch von keinem Drucker verwendet.</p></div>`}
    </div>`);

  el.querySelectorAll("[data-model-filter]").forEach((input) => {
    input.addEventListener("input", debounce(() => {
      const q = input.value.trim().toLowerCase();
      input.closest(".card-body").querySelectorAll("tr[data-model]").forEach((tr) => tr.classList.toggle("hidden", q && !tr.dataset.model.includes(q)));
    }, 120));
  });
  $("#rename", el).addEventListener("click", async () => {
    const m = modal({
      title: "Treiber umbenennen", body: field({ label: "Bezeichnung", name: "label", value: driver.label, required: true }),
      actions: [{ label: "Abbrechen", value: false }, { label: "Speichern", kind: "primary", submit: true }],
      onSubmit: async (form) => { await patch(`/drivers/${encodeURIComponent(driver.id)}`, { label: form.label.value }); return true; },
    });
    if (await m.result) { toast("Umbenannt.", "ok"); app.navigate(`#/treiber/${driver.id}`); }
  });
  $("#delete", el).addEventListener("click", async () => {
    if (driver.printers.length) { toastError({ message: "Der Treiber wird noch von Druckern verwendet." }); return; }
    if (!await confirm({ title: "Treiber löschen?", message: `„${driver.label}“ wird aus der Bibliothek entfernt.`, confirmLabel: "Löschen", danger: true })) return;
    try { await del(`/drivers/${encodeURIComponent(driver.id)}`); toast("Treiber gelöscht."); location.hash = "#/treiber"; } catch (err) { toastError(err); }
  });
}
