// Druckerdetails: Verteilung, Einstellungen, Aufträge

import { del, get, post } from "../api.js";
import { $, $$, debounce, fmt, html, icon, mount, on } from "../dom.js";
import { confirm, deployBadge, errorBox, field, jobBadge, loading, modal, signerBadge, toast, toastError, withBusy } from "../ui.js";
import { watchJob } from "../jobs-view.js";

const DUPLEX = { "": "Treiberstandard", OneSided: "Einseitig", TwoSidedLongEdge: "Beidseitig, lange Kante", TwoSidedShortEdge: "Beidseitig, kurze Kante" };

export async function render(ctx) {
  const { el, app, params, query, isCurrent, onCleanup } = ctx;
  const id = Number(params.id);
  const [{ printer: p }, { site }] = await get(`/printers/${id}`).then(async (r) => [r, await get(`/sites/${r.printer.siteId}`)]);
  if (!isCurrent()) return;
  app.setCrumbs([{ label: "Drucker", href: "#/drucker" }, { label: site.name, href: `#/standorte/${site.id}` }, { label: p.name }]);
  const pkg = p.packages[p.productId];
  const drvPkg = p.driverPackage ? p.packages[p.driverPackage] : null;
  const uploaded = pkg?.uploadedAt;
  const current = pkg?.uploadedCurrent && drvPkg?.uploadedCurrent;
  const tab = ["verteilung", "einstellungen", "auftraege"].includes(query.tab) ? query.tab : "verteilung";

  mount(el, html`
    <div class="page-head">
      <div><h1>${p.name}</h1><div class="sub">${site.name} · <span class="mono">${p.address}</span> · ${p.model}</div></div>
      <div class="page-actions">
        <button class="btn ${current ? "" : "primary"}" id="deploy">${icon.upload} ${uploaded ? "Erneut hochladen" : "Auf IServ hochladen"}</button>
        <a class="btn" href="#/drucker/${p.id}/bearbeiten">${icon.edit} Bearbeiten</a>
        <button class="btn" id="duplicate">${icon.copy} Kopieren</button>
        <a class="btn ghost" href="/api/printers/${p.id}/packages.zip" download title="Pakete als ZIP für das Einspielen von Hand">${icon.download} ZIP</a>
        <button class="btn ghost link-danger" id="delete">${icon.trash} Löschen</button>
      </div>
    </div>
    ${!uploaded ? html`<div class="alert warn">${icon.upload}<div><strong>Noch nicht auf dem IServ.</strong> Mit „Auf IServ hochladen“ werden Treiber- und Druckerpaket in die Softwareverteilung von ${site.name} eingespielt.</div></div><br>`
      : !current ? html`<div class="alert warn">${icon.alert}<div><strong>Änderungen noch nicht hochgeladen.</strong> Nach dem Hochladen installiert IServ den Drucker auf allen Rechnern neu, auf denen er schon installiert ist.</div></div><br>` : ""}
    <div class="tabs" role="tablist">
      ${[["verteilung", "Verteilung"], ["einstellungen", "Einstellungen"], ["auftraege", "Aufträge"]].map(([k, label]) =>
        html`<a class="tab ${k === tab ? "active" : ""}" role="tab" aria-selected="${k === tab}" href="#/drucker/${p.id}?tab=${k}">${label}</a>`)}
    </div>
    <div id="tab"></div>`);

  const tabEl = $("#tab", el);
  if (tab === "verteilung") renderDistribution(ctx, tabEl, p, site, Boolean(uploaded));
  else if (tab === "einstellungen") renderSettings(tabEl, p, site);
  else renderJobs(ctx, tabEl, p);

  $("#deploy", el).addEventListener("click", (ev) => withBusy(ev.currentTarget, async () => {
    try {
      const { jobId } = await post(`/printers/${p.id}/deploy`);
      const job = await watchJob(jobId, { title: `Hochladen: ${p.name}` }).closed;
      if (isCurrent()) app.navigate(`#/drucker/${p.id}${job?.status === "succeeded" ? "" : "?tab=auftraege"}`);
    } catch (err) { toastError(err); }
  }));
  $("#duplicate", el).addEventListener("click", () => duplicate(app, p));
  $("#delete", el).addEventListener("click", () => remove(app, p, Boolean(uploaded)));
}

// ------------------------------------------------------------------ Verteilung
async function renderDistribution(ctx, box, p, site, uploaded) {
  const webBase = site.webUrl;
  mount(box, html`
    <div class="card">
      <div class="toolbar">
        <div class="search">${icon.search}<input type="search" id="hq" placeholder="Rechner suchen …" aria-label="Rechner suchen"></div>
        <select id="room" aria-label="Raum"><option value="">Alle Räume</option></select>
        <select id="state" aria-label="Status"><option value="">Alle Rechner</option><option value="installed">Installiert</option><option value="pending">Vorgemerkt</option><option value="failed">Fehlgeschlagen</option><option value="none">Ohne diesen Drucker</option></select>
        <button class="btn sm" id="reload">${icon.refresh} Aktualisieren</button>
      </div>
      <div id="hosts">${loading("Frage Rechner und Installationsstand beim IServ ab …")}</div>
      <div class="card-foot row between">
        <div class="row"><span class="small muted" id="sel-info">Keine Rechner ausgewählt</span>
          <label class="check-row small"><input type="checkbox" id="apply"> sofort anwenden <span class="muted">(eingeschaltete Rechner)</span></label></div>
        <div class="row"><button class="btn" id="unassign" disabled>${icon.minus} Entfernen</button>
          <button class="btn primary" id="assign" disabled>${icon.send} Zuweisen</button></div>
      </div>
    </div>
    <br>
    <div class="alert info">${icon.info}<div><strong>Ganze Räume dauerhaft versorgen:</strong> In IServ eine Zusammenstellung anlegen, das Paket
      <code>${p.productId}</code> aufnehmen und die Zusammenstellung dem Raum zuweisen – dann bekommen auch später hinzukommende Rechner den Drucker.
      ${webBase ? html`<a href="${webBase}/iserv/admin/software/compilations" target="_blank" rel="noopener noreferrer">Zusammenstellungen öffnen</a>` : html`(Verwaltung › Netzwerk › Softwarepakete)`}</div></div>`);

  let hosts = [];
  let rooms = [];
  let states = new Map();
  const selected = new Set();

  const load = async () => {
    mount($("#hosts", box), loading("Frage Rechner und Installationsstand beim IServ ab …"));
    try {
      const [h, st] = await Promise.all([get(`/sites/${site.id}/hosts`), get(`/printers/${p.id}/status`)]);
      if (!ctx.isCurrent()) return;
      hosts = h.hosts;
      rooms = h.rooms;
      states = new Map();
      st.states.forEach((s) => states.set(`${s.host}|${s.product === st.printerPackage ? "p" : "d"}`, s));
      const roomSel = $("#room", box);
      const cur = roomSel.value;
      mount(roomSel, html`<option value="">Alle Räume</option>${rooms.map((r) => html`<option ${r === cur ? html`selected` : ""}>${r}</option>`)}<option value="__none">Ohne Raum</option>`);
      draw();
    } catch (err) {
      mount($("#hosts", box), html`<div class="card-body">${errorBox(err)}</div>`);
    }
  };

  const classify = (h) => {
    const s = states.get(`${h.name}|p`);
    if (!s) return "none";
    if (s.action) return "pending";
    return s.status || "none";
  };

  const draw = () => {
    const q = $("#hq", box).value.trim().toLowerCase();
    const room = $("#room", box).value;
    const want = $("#state", box).value;
    const list = hosts.filter((h) => (!q || `${h.name} ${h.ip} ${h.room}`.toLowerCase().includes(q))
      && (!room || (room === "__none" ? !h.room : h.room === room))
      && (!want || classify(h) === want || (want === "pending" && classify(h) === "installing")));
    if (!hosts.length) { mount($("#hosts", box), html`<div class="empty"><p>Am IServ sind keine Rechner angelegt.</p></div>`); return; }
    const selectable = list.filter((h) => h.deploy);
    mount($("#hosts", box), html`<div class="table-wrap"><table class="table"><thead><tr>
      <th class="check"><input type="checkbox" id="all" aria-label="Alle angezeigten auswählen" ${selectable.length && selectable.every((h) => selected.has(h.name)) ? html`checked` : ""}></th>
      <th>Rechner</th><th>Raum</th><th>Drucker</th><th>Treiber</th><th>Zuletzt gesehen</th></tr></thead><tbody>
      ${list.map((h) => html`<tr class="${selected.has(h.name) ? "selected" : ""}">
        <td class="check"><input type="checkbox" data-host="${h.name}" aria-label="${h.name} auswählen" ${selected.has(h.name) ? html`checked` : ""} ${h.deploy ? "" : html`disabled`}></td>
        <td class="mono">${h.name}${h.deploy ? "" : html`<span class="sub">nicht in der Softwareverteilung</span>`}</td>
        <td>${h.room || html`<span class="muted">–</span>`}</td>
        <td>${deployBadge(states.get(`${h.name}|p`))}</td><td>${deployBadge(states.get(`${h.name}|d`))}</td>
        <td class="small muted">${h.lastSeen ? fmt.relative(h.lastSeen) : "–"}</td></tr>`)}
      ${list.length ? "" : html`<tr><td colspan="6" class="muted">Keine Rechner passen zum Filter.</td></tr>`}
    </tbody></table></div>`);
    updateSelection();
  };

  const updateSelection = () => {
    const n = selected.size;
    $("#sel-info", box).textContent = n ? `${fmt.plural(n, "Rechner", "Rechner")} ausgewählt` : "Keine Rechner ausgewählt";
    $("#assign", box).disabled = !n || !uploaded;
    $("#unassign", box).disabled = !n;
    $("#assign", box).title = uploaded ? "" : "Zuerst auf den IServ hochladen";
  };

  on(box, "change", "[data-host]", (ev, cb) => {
    if (cb.checked) selected.add(cb.dataset.host); else selected.delete(cb.dataset.host);
    cb.closest("tr").classList.toggle("selected", cb.checked);
    updateSelection();
  });
  on(box, "change", "#all", (ev, cb) => {
    $$("[data-host]:not([disabled])", box).forEach((x) => { x.checked = cb.checked; if (cb.checked) selected.add(x.dataset.host); else selected.delete(x.dataset.host); x.closest("tr").classList.toggle("selected", cb.checked); });
    updateSelection();
  });
  $("#hq", box).addEventListener("input", debounce(draw, 120));
  $("#room", box).addEventListener("change", draw);
  $("#state", box).addEventListener("change", draw);
  $("#reload", box).addEventListener("click", (ev) => withBusy(ev.currentTarget, load));

  const act = async (remove) => {
    const list = [...selected].sort();
    const applyNow = $("#apply", box).checked;
    const ok = await confirm({
      title: remove ? "Drucker von Rechnern entfernen?" : "Drucker zuweisen?",
      message: `„${p.name}“ wird auf ${fmt.plural(list.length, "Rechner", "Rechnern")} ${remove ? "entfernt" : "installiert"}${applyNow ? " – eingeschaltete Rechner sofort" : " – beim nächsten Start der Rechner"}.`,
      details: list.length <= 12 ? list.join(", ") : `${list.slice(0, 12).join(", ")} … und ${list.length - 12} weitere`,
      confirmLabel: remove ? "Entfernen" : "Zuweisen", danger: remove,
    });
    if (!ok) return;
    try {
      const { jobId } = await post(`/printers/${p.id}/${remove ? "unassign" : "assign"}`, { hosts: list, apply: applyNow });
      await watchJob(jobId, { title: `${remove ? "Entfernen" : "Zuweisen"}: ${p.name}` }).closed;
      selected.clear();
      if (ctx.isCurrent()) load();
    } catch (err) { toastError(err); }
  };
  $("#assign", box).addEventListener("click", () => act(false));
  $("#unassign", box).addEventListener("click", () => act(true));
  load();
}

// ------------------------------------------------------------------ Einstellungen
function renderSettings(box, p, site) {
  const d = p.driver;
  const pk = (id) => p.packages[id];
  const pkgLine = (id) => id ? html`<span class="mono">${id}</span> ${pk(id) ? html`<span class="muted">· Paketversion ${pk(id).packageVersion}${pk(id).uploadedAt ? ` · hochgeladen ${fmt.dateTime(pk(id).uploadedAt)}` : " · nicht hochgeladen"}</span>` : html`<span class="muted">· noch nicht erzeugt</span>`}` : "–";
  mount(box, html`<div class="grid-2">
    <div class="card"><div class="card-head"><h2>Drucker</h2><a class="btn sm" href="#/drucker/${p.id}/bearbeiten">${icon.edit} Bearbeiten</a></div><div class="card-body"><dl class="props">
      <dt>Name</dt><dd>${p.name}</dd>
      <dt>Standort im Gebäude</dt><dd>${p.location || "–"}</dd>
      <dt>Kommentar</dt><dd>${p.comment || "–"}</dd>
      <dt>Adresse</dt><dd class="mono">${p.address}</dd>
      <dt>Anschluss</dt><dd><span class="mono">${p.portName}</span> <span class="muted">· ${p.protocol === "RAW" ? `RAW, Port ${p.portNumber}` : `LPR, ${p.lprQueue}${p.lprByteCounting ? ", Bytezählung" : ""}`}</span></dd>
      <dt>SNMP</dt><dd>${p.snmp ? `aktiv (Community „${p.snmpCommunity}“)` : "aus"}</dd>
      <dt>Papierformat</dt><dd>${p.paperSize || "Treiberstandard"}</dd>
      <dt>Duplex</dt><dd>${DUPLEX[p.duplex] || p.duplex}</dd>
      <dt>Farbe</dt><dd>${p.color === null ? "Treiberstandard" : p.color ? "Farbe" : "Graustufen"}</dd>
    </dl></div></div>
    <div class="card"><div class="card-head"><h2>Treiber und Pakete</h2></div><div class="card-body"><dl class="props">
      <dt>Modell</dt><dd>${p.model}</dd>
      <dt>Treiber</dt><dd>${d ? html`<a href="#/treiber/${p.driverId}">${d.provider} · <span class="mono">${d.infName}</span></a> ${d.driverVersion}` : html`<span class="badge danger">fehlt in der Bibliothek</span>`}</dd>
      <dt>Signatur</dt><dd>${d ? signerBadge(d.signer) : "–"}</dd>
      <dt>Standort (IServ)</dt><dd><a href="#/standorte/${site.id}">${site.name}</a></dd>
      <dt>Druckerpaket</dt><dd>${pkgLine(p.productId)}</dd>
      <dt>Treiberpaket</dt><dd>${pkgLine(p.driverPackage)}</dd>
      <dt>Angelegt</dt><dd>${fmt.dateTime(p.createdAt)}</dd>
      <dt>Geändert</dt><dd>${fmt.dateTime(p.updatedAt)}</dd>
    </dl></div></div></div>`);
}

// ------------------------------------------------------------------ Aufträge
async function renderJobs(ctx, box, p) {
  mount(box, loading());
  const { jobs } = await get(`/jobs?printerId=${p.id}&limit=100`);
  if (!ctx.isCurrent()) return;
  mount(box, html`<div class="card">${jobs.length ? html`<div class="table-wrap"><table class="table"><thead><tr><th>Status</th><th>Auftrag</th><th>Von</th><th>Gestartet</th><th>Dauer</th></tr></thead><tbody>
    ${jobs.map((j) => html`<tr class="link" data-href="#/auftraege/${j.id}"><td>${jobBadge(j.status)}</td><td class="break"><a href="#/auftraege/${j.id}">${j.title}</a>${j.error ? html`<span class="sub">${j.error}</span>` : ""}</td>
      <td>${j.createdBy}</td><td class="nowrap">${fmt.dateTime(j.createdAt)}</td><td>${fmt.duration(j.startedAt, j.finishedAt)}</td></tr>`)}
  </tbody></table></div>` : html`<div class="empty"><p>Für diesen Drucker gab es noch keine Aufträge.</p></div>`}</div>`);
  ctx.onCleanup(on(box, "click", "tr[data-href]", (ev, tr) => { if (!ev.target.closest("a")) location.hash = tr.dataset.href; }));
}

// ------------------------------------------------------------------ Aktionen
async function duplicate(app, p) {
  const { sites } = await get("/sites");
  const m = modal({
    title: "Drucker kopieren",
    body: html`<p class="muted">Legt einen neuen Drucker mit denselben Einstellungen an – z. B. dasselbe Modell in einem anderen Raum oder an einer anderen Schule.</p>
      <div class="form">${field({ label: "Standort", name: "siteId", value: p.siteId, options: sites.map((s) => ({ value: s.id, label: s.name })) })}
      ${field({ label: "Name", name: "name", value: `${p.name} (Kopie)`, required: true })}
      <p class="small muted">IP-Adresse und Standort im Gebäude danach anpassen.</p></div>`,
    actions: [{ label: "Abbrechen", value: null }, { label: "Kopieren", kind: "primary", submit: true }],
    onSubmit: async (form) => (await post(`/printers/${p.id}/duplicate`, { siteId: Number(form.siteId.value), name: form.name.value })).printer,
  });
  const copy = await m.result;
  if (copy?.id) { toast("Kopie angelegt – bitte Adresse prüfen.", "ok"); location.hash = `#/drucker/${copy.id}/bearbeiten`; }
}

async function remove(app, p, uploaded) {
  const ok = await confirm({
    title: "Drucker löschen?",
    message: uploaded
      ? `„${p.name}“ und sein Paket werden aus der Softwareverteilung gelöscht. Das geht nur, wenn der Drucker auf keinem Rechner mehr installiert ist.`
      : `„${p.name}“ wird gelöscht.`,
    details: uploaded ? "Vorher unter „Verteilung“ den Drucker von allen Rechnern entfernen." : "",
    confirmLabel: "Löschen", danger: true,
  });
  if (!ok) return;
  try {
    const res = await del(`/printers/${p.id}`);
    if (res.jobId) {
      const job = await watchJob(res.jobId, { title: `Löschen: ${p.name}` }).closed;
      if (job?.status !== "succeeded") return;
    }
    toast("Drucker gelöscht.", "ok");
    location.hash = "#/drucker";
  } catch (err) { toastError(err); }
}
