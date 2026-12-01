// Standorte (IServ-Server)

import { ApiError, del, get, post, put } from "../api.js";
import { $, fmt, html, icon, mount, on, raw } from "../dom.js";
import {
  clearErrors, confirm, copyText, deployBadge, emptyState, errorBox, field, formData, loading, modal, setBusy,
  showErrors, toast, toastError, withBusy,
} from "../ui.js";
import { watchJob } from "../jobs-view.js";

export async function render(ctx) {
  if (ctx.view === "list") return renderList(ctx);
  if (ctx.view === "create") return renderForm(ctx, null);
  if (ctx.view === "edit") return renderForm(ctx, Number(ctx.params.id));
  return renderDetail(ctx, Number(ctx.params.id));
}

// ------------------------------------------------------------------ Liste
async function renderList({ el, app, isCurrent, onCleanup }) {
  app.setCrumbs([{ label: "Standorte" }]);
  const { sites } = await get("/sites");
  if (!isCurrent()) return;
  mount(el, html`
    <div class="page-head"><div><h1>Standorte</h1><div class="sub">IServ-Server, auf die die Druckbrücke Pakete verteilt.</div></div>
      ${app.isAdmin ? html`<div class="page-actions"><a class="btn primary" href="#/standorte/neu">${icon.plus} Standort hinzufügen</a></div>` : ""}</div>
    <div class="card">${sites.length ? html`
      <div class="table-wrap"><table class="table"><thead><tr><th>Name</th><th>Adresse</th><th>Verbindung</th><th>IServ</th><th class="num">Drucker</th></tr></thead><tbody>
      ${sites.map((s) => html`<tr class="link" data-href="#/standorte/${s.id}">
        <td><a href="#/standorte/${s.id}">${s.name}</a></td>
        <td class="mono">${s.sshUser}@${s.host}${s.port !== 22 ? `:${s.port}` : ""}</td>
        <td>${checkBadge(s)}<span class="sub">${s.lastCheckAt ? fmt.relative(s.lastCheckAt) : ""}</span></td>
        <td>${s.lastCheckInfo?.iservDeploy ? html`<span class="small">iserv-deploy ${s.lastCheckInfo.iservDeploy}</span>` : html`<span class="muted">–</span>`}</td>
        <td class="num">${s.printerCount}</td></tr>`)}
      </tbody></table></div>` : emptyState({ title: "Noch keine Standorte", text: "Ein Standort ist ein IServ-Server, z. B. einer Schule.", iconSvg: icon.server,
        action: app.isAdmin ? html`<a class="btn primary" href="#/standorte/neu">${icon.plus} Standort hinzufügen</a>` : "" })}
    </div>`);
  onCleanup(on(el, "click", "tr[data-href]", (ev, tr) => { if (!ev.target.closest("a")) location.hash = tr.dataset.href; }));
}

function checkBadge(s) {
  if (!s.hostKey) return html`<span class="badge warn">Hostschlüssel offen</span>`;
  if (s.lastCheckOk === null || s.lastCheckOk === undefined) return html`<span class="badge plain">Nicht geprüft</span>`;
  return s.lastCheckOk ? html`<span class="badge ok">Verbunden</span>` : html`<span class="badge danger">Fehler</span>`;
}

// ------------------------------------------------------------------ Formular
async function renderForm({ el, app, isCurrent }, siteId) {
  const [{ keys }, site] = await Promise.all([get("/ssh-keys"), siteId ? get(`/sites/${siteId}`).then((r) => r.site) : null]);
  if (!isCurrent()) return;
  app.setCrumbs([{ label: "Standorte", href: "#/standorte" }, ...(site ? [{ label: site.name, href: `#/standorte/${site.id}` }] : []),
    { label: site ? "Bearbeiten" : "Neuer Standort" }]);
  if (!app.isAdmin) { mount(el, errorBox({ message: "Nur Administratoren können Standorte bearbeiten." })); return; }
  const s = site || { name: "", host: "", port: 22, sshUser: "root", sshKeyId: keys[0]?.id ?? "", webUrl: "", notes: "" };
  mount(el, html`
    <div class="page-head"><div><h1>${site ? `${site.name} bearbeiten` : "Standort hinzufügen"}</h1>
      <div class="sub">Die Druckbrücke verbindet sich per SSH mit dem IServ und spielt dort die Pakete ein.</div></div></div>
    ${keys.length ? "" : html`<div class="alert warn">${icon.key}<div>Es gibt noch keinen SSH-Schlüssel. <a href="#/verwaltung/schluessel">Zuerst einen Schlüssel erzeugen.</a></div></div><br>`}
    <form class="card" id="site-form" novalidate><div class="card-body form">
      <div class="form-grid">
        ${field({ label: "Name", name: "name", value: s.name, required: true, placeholder: "z. B. Gymnasium Musterstadt", wide: true })}
        ${field({ label: "IServ (Hostname oder IP)", name: "host", value: s.host, required: true, placeholder: "z. B. 10.0.0.1 oder iserv.schule.de", help: "Die interne Adresse, unter der die Druckbrücke den IServ per SSH erreicht.", attrs: 'spellcheck="false" autocapitalize="off"' })}
        ${field({ label: "SSH-Port", name: "port", type: "number", value: s.port, attrs: 'min="1" max="65535"' })}
        ${field({ label: "SSH-Benutzer", name: "sshUser", value: s.sshUser, help: "In der Regel root.", attrs: 'spellcheck="false" autocapitalize="off"' })}
        ${field({ label: "SSH-Schlüssel", name: "sshKeyId", value: s.sshKeyId ?? "", options: keys.length ? keys.map((k) => ({ value: k.id, label: `${k.name} (${k.type.replace("ssh-", "")})` })) : [{ value: "", label: "– kein Schlüssel –" }] })}
        ${field({ label: "Adresse der IServ-Weboberfläche", name: "webUrl", value: s.webUrl, placeholder: "https://iserv.schule.de", help: "Optional – für Direktlinks in die IServ-Verwaltung (Zusammenstellungen).", wide: true, attrs: 'spellcheck="false"' })}
        ${field({ label: "Notizen", name: "notes", value: s.notes, type: "textarea", wide: true, placeholder: "z. B. Ansprechpartner, Besonderheiten" })}
      </div>
      <div id="key-hint"></div>
    </div>
    <div class="card-foot row end"><a class="btn" href="${site ? `#/standorte/${site.id}` : "#/standorte"}">Abbrechen</a>
      <button class="btn primary" type="submit">${site ? "Speichern" : "Standort anlegen"}</button></div></form>`);
  const form = $("#site-form", el);
  const showKey = () => {
    const key = keys.find((k) => String(k.id) === form.sshKeyId.value);
    mount($("#key-hint", form), key ? keyInstructions(key) : "");
  };
  form.sshKeyId.addEventListener("change", showKey);
  showKey();
  on(form, "click", "[data-copy]", (ev, b) => copyText(b.dataset.copy, "Befehl kopiert"));
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    clearErrors(form);
    const data = formData(form);
    data.sshKeyId = data.sshKeyId ? Number(data.sshKeyId) : null;
    const btn = $("button[type=submit]", form);
    setBusy(btn, true);
    try {
      const res = site ? await put(`/sites/${site.id}`, data) : await post("/sites", data);
      toast(site ? "Standort gespeichert." : "Standort angelegt. Jetzt die Verbindung prüfen.", "ok");
      location.hash = `#/standorte/${res.site.id}`;
    } catch (err) {
      showErrors(form, err);
    } finally {
      setBusy(btn, false);
    }
  });
}

function keyInstructions(key) {
  const cmd = `mkdir -p /root/.ssh && chmod 700 /root/.ssh && echo '${key.publicKey}' >> /root/.ssh/authorized_keys && chmod 600 /root/.ssh/authorized_keys`;
  return html`<div class="alert info">${icon.key}<div class="grow"><strong>Öffentlichen Schlüssel auf dem IServ eintragen</strong> (einmalig, als root auf dem IServ):
    <div class="keybox">${cmd}</div>
    <div class="row"><button type="button" class="btn sm" data-copy="${cmd}">${icon.copy} Befehl kopieren</button>
      <span class="small muted">Fingerabdruck ${key.fingerprint}</span></div></div></div>`;
}

// ------------------------------------------------------------------ Detail
async function renderDetail(ctx, siteId) {
  const { el, app, isCurrent, onCleanup } = ctx;
  const [{ site }, { printers }, { keys }] = await Promise.all([get(`/sites/${siteId}`), get(`/printers?siteId=${siteId}`), get("/ssh-keys")]);
  if (!isCurrent()) return;
  app.setCrumbs([{ label: "Standorte", href: "#/standorte" }, { label: site.name }]);
  const key = keys.find((k) => k.id === site.sshKeyId);
  const info = site.lastCheckInfo || {};
  const webBase = site.webUrl || "";

  mount(el, html`
    <div class="page-head">
      <div><h1>${site.name}</h1><div class="sub mono">${site.sshUser}@${site.host}${site.port !== 22 ? `:${site.port}` : ""}</div></div>
      <div class="page-actions">
        <button class="btn primary" id="check">${icon.refresh} Verbindung prüfen</button>
        ${webBase ? html`<a class="btn" href="${webBase}/iserv/admin/software/compilations" target="_blank" rel="noopener noreferrer">${icon.external} IServ-Zusammenstellungen</a>` : ""}
        ${app.isAdmin ? html`<a class="btn" href="#/standorte/${site.id}/bearbeiten">${icon.edit} Bearbeiten</a>
          <button class="btn ghost link-danger" id="delete">${icon.trash} Löschen</button>` : ""}
      </div>
    </div>
    <div id="check-result">${checkSummary(site, info)}</div>
    <br>
    <div class="grid-2">
      <div class="card"><div class="card-head"><h2>Verbindung</h2></div><div class="card-body">
        <dl class="props">
          <dt>Adresse</dt><dd class="mono">${site.host}:${site.port}</dd>
          <dt>Benutzer</dt><dd class="mono">${site.sshUser}</dd>
          <dt>SSH-Schlüssel</dt><dd>${key ? html`${key.name} <span class="small muted mono">${key.fingerprint}</span>` : html`<span class="badge warn">Kein Schlüssel</span>`}</dd>
          <dt>Hostschlüssel</dt><dd>${site.hostKey ? html`<span class="mono small">${site.hostKeyFingerprint}</span>
            ${app.isAdmin ? html` <button class="btn sm ghost" id="reset-hostkey">Zurücksetzen</button>` : ""}` : html`<span class="badge warn">Noch nicht bestätigt</span>`}</dd>
          <dt>Zuletzt geprüft</dt><dd>${site.lastCheckAt ? fmt.dateTime(site.lastCheckAt) : "–"}</dd>
          ${site.notes ? html`<dt>Notizen</dt><dd>${site.notes}</dd>` : ""}
        </dl></div></div>
      <div class="card"><div class="card-head"><h2>Softwareverteilung</h2></div><div class="card-body">
        ${info.hostname ? html`<dl class="props">
          <dt>Server</dt><dd class="mono">${info.hostname}</dd>
          <dt>iserv-deploy</dt><dd>${info.iservDeploy || html`<span class="badge danger">nicht installiert</span>`}</dd>
          <dt>opsi-client-agent</dt><dd>${info.opsiClientAgent || "–"}</dd>
          <dt>Automatische Updates</dt><dd>${info.autoUpdate ? html`<span class="badge ok">Aktiv</span>` : html`<span class="badge warn">Aus</span> <span class="small muted">geänderte Pakete werden nicht automatisch neu installiert</span>`}</dd>
          <dt>Freier Platz</dt><dd>${fmt.bytes(info.freeBytes)} <span class="small muted">in /srv/deploy</span></dd>
        </dl>` : html`<p class="muted">Noch keine Angaben – „Verbindung prüfen“ ausführen.</p>`}
      </div></div>
    </div>
    <br>
    <div class="card">
      <div class="card-head"><div><h2>Drucker an diesem Standort</h2><div class="sub">${fmt.plural(printers.length, "Drucker", "Drucker")}</div></div>
        <div class="row">${printers.length ? html`<button class="btn sm" id="deploy-all" title="Geänderte Pakete aller Drucker in einem Durchgang hochladen">${icon.upload} Alle hochladen</button>` : ""}
          <a class="btn primary sm" href="#/drucker/neu?standort=${site.id}">${icon.plus} Neuer Drucker</a></div></div>
      ${printers.length ? html`<div class="table-wrap"><table class="table"><thead><tr><th>Name</th><th>Modell</th><th>Adresse</th><th>Paket</th></tr></thead><tbody>
        ${printers.map((p) => html`<tr class="link" data-href="#/drucker/${p.id}"><td><a href="#/drucker/${p.id}">${p.name}</a><span class="sub">${p.location}</span></td>
          <td class="break">${p.model}</td><td class="mono">${p.address}</td>
          <td>${p.uploadedCurrent ? html`<span class="badge ok">Aktuell (v${p.packageVersion})</span>` : html`<span class="badge warn">Nicht hochgeladen</span>`}</td></tr>`)}
      </tbody></table></div>` : html`<div class="empty"><p>Noch keine Drucker.</p></div>`}
    </div>
    <br>
    <div class="card">
      <div class="card-head"><div><h2>Installationsstand</h2><div class="sub">Live aus der IServ-Softwareverteilung</div></div>
        <button class="btn sm" id="load-status">${icon.refresh} Laden</button></div>
      <div class="card-body flush" id="status-box"><div class="empty"><p>Lädt den Stand aller Druckbrücke-Pakete dieses Standorts.</p></div></div>
    </div>
    <br>
    <div class="card">
      <div class="card-head"><div><h2>Erreichbarkeit eines Druckers prüfen</h2><div class="sub">Der Test läuft auf dem IServ – also im Schulnetz, wie später die Rechner.</div></div></div>
      <form class="card-body" id="probe-form" novalidate><div class="row">
        <div class="grow">${field({ label: "IP-Adresse oder Hostname", name: "address", placeholder: "z. B. 10.0.1.50", attrs: 'spellcheck="false"' })}</div>
        <div>${field({ label: "Port", name: "port", type: "number", value: 9100, attrs: 'min="1" max="65535"' })}</div>
        <button class="btn" type="submit">${icon.plug} Prüfen</button></div><div id="probe-result"></div></form>
    </div>`);

  onCleanup(on(el, "click", "tr[data-href]", (ev, tr) => { if (!ev.target.closest("a")) location.hash = tr.dataset.href; }));
  $("#check", el).addEventListener("click", (ev) => withBusy(ev.currentTarget, () => runCheck(ctx, site)));
  $("#deploy-all", el)?.addEventListener("click", (ev) => withBusy(ev.currentTarget, async () => {
    try {
      const { jobId } = await post(`/sites/${site.id}/deploy`);
      await watchJob(jobId, { title: `Hochladen: alle Drucker von ${site.name}` }).closed;
      if (ctx.isCurrent()) app.navigate(`#/standorte/${site.id}`);
    } catch (err) { toastError(err); }
  }));
  $("#load-status", el).addEventListener("click", (ev) => withBusy(ev.currentTarget, () => loadStatus(el, site, printers)));
  $("#reset-hostkey", el)?.addEventListener("click", async () => {
    if (!await confirm({ title: "Hostschlüssel zurücksetzen?", message: "Nur nötig, wenn der IServ neu installiert wurde. Danach muss der neue Schlüssel bestätigt werden.", confirmLabel: "Zurücksetzen", danger: true })) return;
    try { await del(`/sites/${site.id}/host-key`); toast("Hostschlüssel zurückgesetzt."); app.navigate(`#/standorte/${site.id}`); } catch (err) { toastError(err); }
  });
  $("#delete", el)?.addEventListener("click", async () => {
    if (printers.length) { toastError({ message: "Der Standort hat noch Drucker. Bitte diese zuerst löschen." }); return; }
    if (!await confirm({ title: "Standort löschen?", message: `„${site.name}“ wird aus der Druckbrücke entfernt. Auf dem IServ ändert sich nichts.`, confirmLabel: "Löschen", danger: true })) return;
    try { await del(`/sites/${site.id}`); toast("Standort gelöscht."); location.hash = "#/standorte"; } catch (err) { toastError(err); }
  });
  const probeForm = $("#probe-form", el);
  probeForm.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const data = formData(probeForm);
    const btn = $("button[type=submit]", probeForm);
    mount($("#probe-result", probeForm), "");
    await withBusy(btn, async () => {
      try {
        const r = await post(`/sites/${site.id}/probe`, { address: data.address, port: data.port || 9100 });
        mount($("#probe-result", probeForm), r.reachable
          ? html`<div class="alert ok">${icon.check}<div>${r.address}:${r.port} ist vom IServ aus erreichbar.</div></div>`
          : html`<div class="alert warn">${icon.alert}<div>${r.address}:${r.port} ist vom IServ aus <strong>nicht</strong> erreichbar. Adresse, Port und Firewall prüfen.</div></div>`);
      } catch (err) { mount($("#probe-result", probeForm), errorBox(err)); }
    });
  });
  if (site.hostKey && !site.lastCheckAt) runCheck(ctx, site);
}

function checkSummary(site, info) {
  if (!site.hostKey) return html`<div class="alert warn">${icon.shield}<div><strong>Hostschlüssel noch nicht bestätigt.</strong> Mit „Verbindung prüfen“ wird der Schlüssel des IServ abgerufen und kann bestätigt werden.</div></div>`;
  if (site.lastCheckOk === false) return html`<div class="alert danger">${icon.alert}<div><strong>Letzte Prüfung fehlgeschlagen</strong> (${fmt.relative(site.lastCheckAt)}): ${info.error || "Die Softwareverteilung ist auf diesem IServ nicht vollständig eingerichtet."}</div></div>`;
  if (site.lastCheckOk) return html`<div class="alert ok">${icon.check}<div>Verbindung in Ordnung – die Softwareverteilung ist bereit.</div></div>`;
  return "";
}

async function runCheck(ctx, site) {
  const { el, app } = ctx;
  try {
    await post(`/sites/${site.id}/check`);
    if (ctx.isCurrent()) { toast("Verbindung in Ordnung.", "ok"); app.navigate(`#/standorte/${site.id}`); }
  } catch (err) {
    if (err instanceof ApiError && err.code === "host_key_unknown") {
      if (!app.isAdmin) { toastError({ message: "Der Hostschlüssel muss von einem Administrator bestätigt werden." }); return; }
      const ok = await confirmHostKey(site, err.fields);
      if (ok && ctx.isCurrent()) return runCheck(ctx, site);
      return;
    }
    if (ctx.isCurrent()) {
      // Seite mit dem gespeicherten Prüfergebnis neu aufbauen (Hostschlüssel, Zeitpunkt, Fehlertext)
      toastError(err);
      app.navigate(`#/standorte/${site.id}`);
    }
  }
}

async function confirmHostKey(site, { keyLine, fingerprint }) {
  const m = modal({
    title: "Hostschlüssel bestätigen",
    body: html`<p>Die Druckbrücke verbindet sich zum ersten Mal mit <strong>${site.host}</strong>. Bitte prüfe, dass der Fingerabdruck zu diesem IServ gehört:</p>
      <div class="keybox">${fingerprint}</div>
      <p class="small muted">Auf dem IServ anzeigen mit: <code>ssh-keygen -lf /etc/ssh/ssh_host_${keyLine.split(" ")[0].replace("ssh-", "").replace("ecdsa-sha2-nistp256", "ecdsa")}_key.pub</code></p>
      <div class="alert info">${icon.shield}<div>Nach der Bestätigung lehnt die Druckbrücke Verbindungen ab, wenn sich der Schlüssel ändert – Schutz gegen untergeschobene Server.</div></div>`,
    actions: [{ label: "Abbrechen", value: false }, { label: "Fingerabdruck stimmt – bestätigen", kind: "primary", submit: true }],
    onSubmit: async () => { await put(`/sites/${site.id}/host-key`, { keyLine }); return true; },
  });
  return (await m.result) === true;
}

async function loadStatus(el, site, printers) {
  const box = $("#status-box", el);
  mount(box, loading("Frage den IServ ab …"));
  try {
    const { states } = await get(`/sites/${site.id}/status`);
    if (!states.length) { mount(box, html`<div class="empty"><p>Noch keinem Rechner zugewiesen.</p></div>`); return; }
    const products = [...new Set(states.map((s) => s.product))].sort();
    const hosts = [...new Set(states.map((s) => s.host))].sort((a, b) => a.localeCompare(b));
    const byKey = new Map(states.map((s) => [`${s.host}|${s.product}`, s]));
    const names = new Map(printers.map((p) => [p.productId, p.name]));
    mount(box, html`<div class="table-wrap"><table class="table"><thead><tr><th>Rechner</th>${products.map((p) => html`<th>${names.get(p) || p}<span class="sub mono">${p}</span></th>`)}</tr></thead><tbody>
      ${hosts.map((h) => html`<tr><td class="mono">${h}</td>${products.map((p) => html`<td>${byKey.has(`${h}|${p}`) ? deployBadge(byKey.get(`${h}|${p}`)) : html`<span class="muted">–</span>`}</td>`)}</tr>`)}
    </tbody></table></div>`);
  } catch (err) {
    mount(box, html`<div class="card-body">${errorBox(err)}</div>`);
  }
}


