// Verwaltung: Benutzer, SSH-Schlüssel, Einstellungen

import { del, get, patch, post, put } from "../api.js";
import { $, fmt, html, icon, mount, on } from "../dom.js";
import { checkbox, clearErrors, confirm, copyText, field, formData, modal, setBusy, showErrors, toast, toastError } from "../ui.js";

export async function render(ctx) {
  if (ctx.view === "users") return renderUsers(ctx);
  if (ctx.view === "keys") return renderKeys(ctx);
  if (ctx.view === "certificate") return renderCertificate(ctx);
  return renderSettings(ctx);
}

// ------------------------------------------------------------------ Benutzer
async function renderUsers({ el, app, isCurrent, onCleanup }) {
  app.setCrumbs([{ label: "Verwaltung" }, { label: "Benutzer" }]);
  const { users } = await get("/users");
  if (!isCurrent()) return;
  mount(el, html`
    <div class="page-head"><div><h1>Benutzer</h1><div class="sub">Administratoren verwalten Standorte, Schlüssel und Benutzer. Techniker legen Drucker an und verteilen sie.</div></div>
      <div class="page-actions"><button class="btn primary" id="add">${icon.plus} Benutzer anlegen</button></div></div>
    <div class="card"><div class="table-wrap"><table class="table"><thead><tr><th>Benutzer</th><th>Rolle</th><th>Status</th><th>Letzte Anmeldung</th><th></th></tr></thead><tbody>
      ${users.map((u) => html`<tr><td><strong>${u.displayName}</strong><span class="sub mono">${u.username}</span></td>
        <td>${u.role === "admin" ? html`<span class="badge accent plain">Administrator</span>` : html`<span class="badge plain">Techniker</span>`}</td>
        <td>${u.active ? (u.mustChangePassword ? html`<span class="badge warn">Passwort ändern</span>` : html`<span class="badge ok">Aktiv</span>`) : html`<span class="badge danger">Deaktiviert</span>`}</td>
        <td class="nowrap">${u.lastLoginAt ? fmt.dateTime(u.lastLoginAt) : html`<span class="muted">nie</span>`}</td>
        <td class="actions"><button class="btn sm" data-edit="${u.id}">${icon.edit} Bearbeiten</button>
          <button class="btn sm" data-reset="${u.id}">${icon.lock} Passwort</button></td></tr>`)}
    </tbody></table></div></div>`);
  const byId = new Map(users.map((u) => [String(u.id), u]));

  $("#add", el).addEventListener("click", async () => {
    const m = modal({
      title: "Benutzer anlegen",
      body: html`<div class="form-grid">
        ${field({ label: "Benutzername", name: "username", required: true, attrs: 'autocomplete="off" autocapitalize="off"' })}
        ${field({ label: "Anzeigename", name: "displayName", placeholder: "z. B. Erika Musterfrau" })}
        ${field({ label: "Rolle", name: "role", value: "technician", options: [{ value: "technician", label: "Techniker" }, { value: "admin", label: "Administrator" }] })}
        ${field({ label: "Startpasswort", name: "password", type: "password", required: true, help: "Muss bei der ersten Anmeldung geändert werden.", attrs: 'autocomplete="new-password"' })}</div>`,
      actions: [{ label: "Abbrechen", value: false }, { label: "Anlegen", kind: "primary", submit: true }],
      onSubmit: async (form) => { await post("/users", formData(form)); return true; },
    });
    if (await m.result) { toast("Benutzer angelegt.", "ok"); app.navigate("#/verwaltung/benutzer"); }
  });
  onCleanup(on(el, "click", "[data-edit]", async (ev, b) => {
    const u = byId.get(b.dataset.edit);
    const self = u.id === app.user.id;
    const m = modal({
      title: `${u.username} bearbeiten`,
      body: html`<div class="form">${field({ label: "Anzeigename", name: "displayName", value: u.displayName })}
        ${field({ label: "Rolle", name: "role", value: u.role, options: [{ value: "technician", label: "Techniker" }, { value: "admin", label: "Administrator" }] })}
        ${self ? html`<p class="small muted">Das eigene Konto kann nicht deaktiviert werden.</p>` : checkbox({ label: "Konto aktiv", name: "active", checked: u.active, help: "Deaktivierte Benutzer werden sofort abgemeldet." })}</div>`,
      actions: [{ label: "Abbrechen", value: false }, { label: "Speichern", kind: "primary", submit: true }],
      onSubmit: async (form) => {
        const d = formData(form);
        await patch(`/users/${u.id}`, { displayName: d.displayName, role: d.role, ...(self ? {} : { active: d.active }) });
        return true;
      },
    });
    if (await m.result) { toast("Gespeichert.", "ok"); app.navigate("#/verwaltung/benutzer"); }
  }));
  onCleanup(on(el, "click", "[data-reset]", async (ev, b) => {
    const u = byId.get(b.dataset.reset);
    const m = modal({
      title: `Passwort für ${u.username} setzen`,
      body: html`<p class="muted">Der Benutzer muss das Passwort bei der nächsten Anmeldung ändern. Eine Sperre nach Fehlversuchen wird aufgehoben, offene Sitzungen werden beendet.</p>
        ${field({ label: "Neues Passwort", name: "password", type: "password", required: true, attrs: 'autocomplete="new-password"' })}`,
      actions: [{ label: "Abbrechen", value: false }, { label: "Passwort setzen", kind: "primary", submit: true }],
      onSubmit: async (form) => { await post(`/users/${u.id}/password`, { password: form.password.value }); return true; },
    });
    if (await m.result) toast("Passwort gesetzt.", "ok");
  }));
}

// ------------------------------------------------------------------ SSH-Schlüssel
async function renderKeys({ el, app, isCurrent, onCleanup }) {
  app.setCrumbs([{ label: "Verwaltung" }, { label: "SSH-Schlüssel" }]);
  const { keys } = await get("/ssh-keys");
  if (!isCurrent()) return;
  mount(el, html`
    <div class="page-head"><div><h1>SSH-Schlüssel</h1><div class="sub">Mit diesen Schlüsseln meldet sich die Druckbrücke als root an den IServ-Servern an. Private Schlüssel werden verschlüsselt gespeichert und nie angezeigt.</div></div>
      <div class="page-actions"><button class="btn" id="import">${icon.upload} Vorhandenen importieren</button><button class="btn primary" id="gen">${icon.plus} Schlüssel erzeugen</button></div></div>
    ${keys.length ? keys.map((k) => html`<div class="card"><div class="card-head"><div><h2>${k.name}</h2><div class="sub">${k.type} · ${k.fingerprint} · angelegt ${fmt.date(k.createdAt)} · ${fmt.plural(k.siteCount, "Standort", "Standorte")}</div></div>
        <div class="row"><button class="btn sm" data-copy="${k.publicKey}">${icon.copy} Öffentlichen Schlüssel kopieren</button>
          <button class="btn sm ghost link-danger" data-del="${k.id}" ${k.siteCount ? html`disabled title="Wird noch verwendet"` : ""}>${icon.trash}</button></div></div>
      <div class="card-body stack-sm"><div class="keybox">${k.publicKey}</div>
        <div class="small muted">Auf jedem IServ als root eintragen: <code>echo '…' &gt;&gt; /root/.ssh/authorized_keys</code> (Befehl mit Schlüssel steht beim Anlegen eines Standorts).</div></div></div><br>`)
      : html`<div class="card"><div class="empty">${icon.key}<h3>Noch kein Schlüssel</h3><p>Erzeuge einen Schlüssel – das ist der übliche Weg. Der öffentliche Teil wird auf den IServ-Servern eingetragen.</p></div></div>`}`);
  onCleanup(on(el, "click", "[data-copy]", (ev, b) => copyText(b.dataset.copy, "Öffentlicher Schlüssel kopiert")));
  onCleanup(on(el, "click", "[data-del]", async (ev, b) => {
    if (!await confirm({ title: "Schlüssel löschen?", message: "Der Schlüssel wird endgültig gelöscht.", confirmLabel: "Löschen", danger: true })) return;
    try { await del(`/ssh-keys/${b.dataset.del}`); toast("Schlüssel gelöscht."); app.navigate("#/verwaltung/schluessel"); } catch (err) { toastError(err); }
  }));
  $("#gen", el).addEventListener("click", async () => {
    const m = modal({
      title: "SSH-Schlüssel erzeugen",
      body: html`<p class="muted">Erzeugt einen neuen Ed25519-Schlüssel.</p>${field({ label: "Name", name: "name", value: keys.length ? "" : "Standard", required: true, placeholder: "z. B. Standard" })}`,
      actions: [{ label: "Abbrechen", value: false }, { label: "Erzeugen", kind: "primary", submit: true }],
      onSubmit: async (form) => { await post("/ssh-keys", { name: form.name.value, mode: "generate" }); return true; },
    });
    if (await m.result) { toast("Schlüssel erzeugt.", "ok"); app.navigate("#/verwaltung/schluessel"); }
  });
  $("#import", el).addEventListener("click", async () => {
    const m = modal({
      title: "Vorhandenen Schlüssel importieren", size: "lg",
      body: html`<div class="form"><div class="alert warn">${icon.alert}<div>Nur verwenden, wenn auf den IServ-Servern bereits ein Schlüssel eingetragen ist. Der private Schlüssel wird verschlüsselt gespeichert.</div></div>
        ${field({ label: "Name", name: "name", required: true })}
        ${field({ label: "Privater Schlüssel (OpenSSH oder PEM)", name: "privateKey", type: "textarea", attrs: 'class="mono" rows="8" spellcheck="false" placeholder="-----BEGIN OPENSSH PRIVATE KEY-----"' })}
        ${field({ label: "Passphrase", name: "passphrase", type: "password", help: "Nur falls der Schlüssel geschützt ist.", attrs: 'autocomplete="off"' })}</div>`,
      actions: [{ label: "Abbrechen", value: false }, { label: "Importieren", kind: "primary", submit: true }],
      onSubmit: async (form) => { await post("/ssh-keys", { ...formData(form), mode: "import" }); return true; },
    });
    if (await m.result) { toast("Schlüssel importiert.", "ok"); app.navigate("#/verwaltung/schluessel"); }
  });
}

// ------------------------------------------------------------------ Einstellungen
async function renderSettings({ el, app, isCurrent }) {
  app.setCrumbs([{ label: "Verwaltung" }, { label: "Einstellungen" }]);
  const s = await get("/settings");
  if (!isCurrent()) return;
  mount(el, html`
    <div class="page-head"><div><h1>Einstellungen</h1><div class="sub">Gelten für alle Standorte.</div></div></div>
    <form class="card" id="sf" novalidate><div class="card-body form">
      <h2>Paket-IDs</h2>
      <div class="alert warn">${icon.alert}<div>Präfixe möglichst nur vor dem ersten Hochladen ändern: Bereits verteilte Treiberpakete behalten ihre alte ID, neue erhalten die neue.</div></div>
      <div class="form-grid">
        ${field({ label: "Präfix Druckerpakete", name: "printerPrefix", value: s.printerPrefix, help: "z. B. drucker- → drucker-r101-farbe", attrs: 'spellcheck="false"' })}
        ${field({ label: "Präfix Treiberpakete", name: "driverPrefix", value: s.driverPrefix, help: "z. B. druckertreiber- → druckertreiber-hp-hpcu360u", attrs: 'spellcheck="false"' })}
      </div>
      <hr><h2>Voreinstellungen für neue Drucker</h2>
      <div class="form-grid">
        ${field({ label: "Protokoll", name: "protocol", value: s.protocol, options: [{ value: "RAW", label: "RAW" }, { value: "LPR", label: "LPR" }] })}
        ${field({ label: "Portnummer", name: "portNumber", type: "number", value: s.portNumber, attrs: 'min="1" max="65535"' })}
        ${checkbox({ label: "SNMP-Status aktivieren", name: "snmp", checked: s.snmp })}
        ${field({ label: "SNMP-Community", name: "snmpCommunity", value: s.snmpCommunity })}
        ${field({ label: "Papierformat", name: "paperSize", value: s.paperSize, options: s.paperSizes.map((v) => ({ value: v, label: v || "Treiberstandard" })) })}
        ${field({ label: "Duplex", name: "duplex", value: s.duplex, options: [{ value: "", label: "Treiberstandard" }, { value: "OneSided", label: "Einseitig" }, { value: "TwoSidedLongEdge", label: "Beidseitig, lange Kante" }, { value: "TwoSidedShortEdge", label: "Beidseitig, kurze Kante" }] })}
        ${field({ label: "Farbe", name: "color", value: s.color === null ? "" : String(s.color), options: [{ value: "", label: "Treiberstandard" }, { value: "true", label: "Farbe" }, { value: "false", label: "Graustufen" }] })}
      </div>
    </div><div class="card-foot row end"><button class="btn primary" type="submit">Speichern</button></div></form>`);
  const form = $("#sf", el);
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    clearErrors(form);
    const d = formData(form);
    d.color = d.color === "" ? null : d.color === "true";
    const btn = $("button[type=submit]", form);
    setBusy(btn, true);
    try { await put("/settings", d); toast("Einstellungen gespeichert.", "ok"); app.navigate("#/verwaltung/einstellungen"); } catch (err) { showErrors(form, err); } finally { setBusy(btn, false); }
  });
}

// ------------------------------------------------------------------ HTTPS-Zertifikat
function readFile(input, asBase64) {
  const file = input.files?.[0];
  if (!file) return Promise.resolve("");
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error(`Die Datei ${file.name} konnte nicht gelesen werden.`));
    reader.onload = () => resolve(asBase64 ? String(reader.result).split(",", 2)[1] || "" : String(reader.result));
    if (asBase64) reader.readAsDataURL(file); else reader.readAsText(file);
  });
}

async function renderCertificate({ el, app, isCurrent }) {
  app.setCrumbs([{ label: "Verwaltung" }, { label: "HTTPS-Zertifikat" }]);
  const { mode, certificate: c } = await get("/tls");
  if (!isCurrent()) return;
  const head = html`<div class="page-head"><div><h1>HTTPS-Zertifikat</h1>
    <div class="sub">Damit ist die Verbindung zwischen Browser und Druckbrücke verschlüsselt und der Server eindeutig erkennbar.</div></div></div>`;
  if (mode !== "builtin") {
    mount(el, html`${head}<div class="card"><div class="card-body"><div class="alert info">${icon.info}<div>
      HTTPS stellt in dieser Installation ein vorgeschalteter Reverse Proxy bereit (z. B. bei Betrieb mit Docker).
      Das Zertifikat wird dort verwaltet.</div></div></div></div>`);
    return;
  }
  const expiring = !c.generated && c.daysLeft < 30;
  mount(el, html`${head}
    <div class="card"><div class="card-head"><div><h2>Aktuelles Zertifikat</h2></div>
      ${c.generated ? html`<span class="badge warn">Selbst erzeugt</span>` : html`<span class="badge ok">Eigenes Zertifikat</span>`}</div>
      <div class="card-body stack-sm">
        ${c.generated ? html`<div class="alert warn">${icon.alert}<div><strong>Browser zeigen eine Sicherheitswarnung</strong>, weil das Zertifikat
          von der Druckbrücke selbst erzeugt wurde. Abhilfe: ein Zertifikat eurer Firmen-CA hochladen – oder dieses Zertifikat
          herunterladen und auf den Rechnern als vertrauenswürdig verteilen (z. B. per Gruppenrichtlinie).
          Bis dahin den Fingerabdruck unten mit dem im Browser angezeigten vergleichen.</div></div>` : ""}
        ${expiring ? html`<div class="alert danger">${icon.alert}<div>${c.daysLeft < 0 ? "Das Zertifikat ist abgelaufen." : `Das Zertifikat läuft in ${fmt.plural(c.daysLeft, "Tag", "Tagen")} ab.`} Bitte ein neues hochladen.</div></div>` : ""}
        <dl class="props">
          <dt>Ausgestellt für</dt><dd>${c.subject}</dd>
          <dt>Gültige Adressen</dt><dd class="mono small">${c.names.length ? c.names.join(", ") : "–"}</dd>
          <dt>Ausgestellt von</dt><dd>${c.generated ? "Druckbrücke (selbst signiert)" : c.issuer}${c.chainLength > 1 ? html` <span class="small muted">· mit ${fmt.plural(c.chainLength - 1, "Zwischenzertifikat", "Zwischenzertifikaten")}</span>` : ""}</dd>
          <dt>Gültig bis</dt><dd>${fmt.date(c.notAfter)} <span class="small muted">(${c.daysLeft < 0 ? "abgelaufen" : `noch ${fmt.plural(c.daysLeft, "Tag", "Tage")}`})</span></dd>
          <dt>SHA-256-Fingerabdruck</dt><dd><span class="mono small">${c.fingerprint}</span>
            <button class="btn sm ghost" id="copy-fp" title="Kopieren">${icon.copy}</button></dd>
        </dl></div>
      <div class="card-foot row end">
        <a class="btn" href="/api/tls/certificate.pem" download="druckbruecke.pem">${icon.download} Zertifikat herunterladen</a>
        <button class="btn" id="regen">${icon.refresh} ${c.generated ? "Neu erzeugen" : "Selbst erzeugtes verwenden"}</button>
        <button class="btn primary" id="upload">${icon.upload} Eigenes Zertifikat hochladen</button>
      </div></div>`);

  $("#copy-fp", el).addEventListener("click", () => copyText(c.fingerprint, "Fingerabdruck kopiert"));
  $("#regen", el).addEventListener("click", async () => {
    const ok = await confirm({
      title: c.generated ? "Zertifikat neu erzeugen?" : "Zum selbst erzeugten Zertifikat wechseln?",
      message: "Die Druckbrücke erzeugt ein neues Zertifikat für ihre aktuellen Namen und Adressen. Browser zeigen danach erneut eine Sicherheitswarnung.",
      confirmLabel: c.generated ? "Neu erzeugen" : "Wechseln", danger: !c.generated,
    });
    if (!ok) return;
    try { await post("/tls/self-signed"); toast("Neues Zertifikat erzeugt. Bitte die Seite neu laden.", "ok"); app.navigate("#/verwaltung/zertifikat"); } catch (err) { toastError(err); }
  });
  $("#upload", el).addEventListener("click", async () => {
    const m = modal({
      title: "Eigenes Zertifikat hochladen", size: "lg",
      body: html`<div class="form">
        <p class="muted">Das Zertifikat muss auf den Namen ausgestellt sein, unter dem die Druckbrücke im Browser aufgerufen wird
          (z. B. <span class="mono">druckbruecke.firma.local</span>). Es gilt sofort, ohne Neustart.</p>
        ${field({ label: "Format", name: "format", value: "pfx", options: [
          { value: "pfx", label: "PFX / PKCS#12 (.pfx, .p12) – z. B. aus der Windows-Zertifizierungsstelle" },
          { value: "pem", label: "PEM (.crt/.pem und .key) – z. B. von Linux oder OpenSSL" }] })}
        <div data-format="pfx" class="stack-sm">
          <div class="field"><label for="f-pfx">PFX-Datei <span class="req">*</span></label><input id="f-pfx" name="pfx" type="file" accept=".pfx,.p12"></div>
        </div>
        <div data-format="pem" class="stack-sm hidden">
          <div class="field"><label for="f-cert">Zertifikat mit Zwischenzertifikaten <span class="req">*</span></label><input id="f-cert" name="certificate" type="file" accept=".crt,.cer,.pem"></div>
          <div class="field"><label for="f-key">Privater Schlüssel <span class="req">*</span></label><input id="f-key" name="privateKey" type="file" accept=".key,.pem"></div>
        </div>
        ${field({ label: "Kennwort", name: "password", type: "password", help: "Für die PFX-Datei bzw. einen geschützten Schlüssel.", attrs: 'autocomplete="off"' })}
      </div>`,
      actions: [{ label: "Abbrechen", value: false }, { label: "Hochladen", kind: "primary", submit: true }],
      onOpen: (form) => {
        const sel = form.querySelector("select[name=format]");
        sel.addEventListener("change", () => form.querySelectorAll("[data-format]").forEach((d) => d.classList.toggle("hidden", d.dataset.format !== sel.value)));
      },
      onSubmit: async (form) => {
        const f = form.elements;
        const format = f.format.value;
        const body = { format, password: f.password.value };
        if (format === "pfx") {
          body.pfx = await readFile(f.pfx, true);
          if (!body.pfx) throw Object.assign(new Error("Bitte eine PFX-Datei auswählen."), { fields: { pfx: "Fehlt." } });
        } else {
          body.certificate = await readFile(f.certificate, false);
          body.privateKey = await readFile(f.privateKey, false);
          const missing = {};
          if (!body.certificate) missing.certificate = "Fehlt.";
          if (!body.privateKey) missing.privateKey = "Fehlt.";
          if (Object.keys(missing).length) throw Object.assign(new Error("Bitte Zertifikat und Schlüssel auswählen."), { fields: missing });
        }
        await post("/tls", body);
        return true;
      },
    });
    if (await m.result) { toast("Zertifikat hinterlegt. Bitte die Seite neu laden, damit der Browser es übernimmt.", "ok"); app.navigate("#/verwaltung/zertifikat"); }
  });
}
