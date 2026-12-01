// Übersicht

import { get } from "../api.js";
import { fmt, html, icon, mount } from "../dom.js";
import { jobBadge } from "../ui.js";

export async function render({ el, app, onCleanup, isCurrent }) {
  app.setCrumbs([{ label: "Übersicht" }]);
  const data = await get("/dashboard");
  if (!isCurrent()) return;
  const c = data.counts;
  const hints = data.setupHints;
  const showChecklist = hints.noKeys || hints.noSites || hints.noDrivers || c.printers === 0;
  const greeting = new Date().getHours() < 11 ? "Guten Morgen" : new Date().getHours() < 18 ? "Guten Tag" : "Guten Abend";

  mount(el, html`
    <div class="page-head">
      <div><h1>${greeting}, ${app.user.displayName.split(" ")[0]}</h1>
        <div class="sub">Herstellertreiber statt IPP Everywhere – zentral verteilt über die IServ-Softwareverteilung.</div></div>
      <div class="page-actions"><a class="btn primary" href="#/drucker/neu">${icon.plus} Neuer Drucker</a></div>
    </div>

    ${certNotice(data.certificate)}
    ${showChecklist ? html`
      <div class="card"><div class="card-head"><div><h2>Erste Schritte</h2><div class="sub">In vier Schritten zum ersten verteilten Drucker</div></div></div>
        <div class="card-body"><ol class="checklist">
          ${step(1, !hints.noKeys, "SSH-Schlüssel anlegen", html`Die Druckbrücke meldet sich damit als root am IServ an. Den öffentlichen Schlüssel auf jedem IServ in <code>/root/.ssh/authorized_keys</code> eintragen.`,
            app.isAdmin ? "#/verwaltung/schluessel" : null, "Schlüssel verwalten")}
          ${step(2, !hints.noSites, "IServ als Standort hinzufügen", "Adresse eintragen, Verbindung prüfen und den Hostschlüssel einmalig bestätigen.",
            app.isAdmin ? "#/standorte/neu" : null, "Standort anlegen")}
          ${step(3, !hints.noDrivers, "Herstellertreiber hochladen", "ZIP-Paket von der Hersteller-Website hochladen. Modelle und Signatur werden automatisch erkannt.",
            "#/treiber", "Treiber hochladen")}
          ${step(4, c.printers > 0, "Drucker anlegen und verteilen", "Treiber und Modell wählen, IP eintragen, auf den IServ hochladen und Rechnern zuweisen.",
            "#/drucker/neu", "Drucker anlegen")}
        </ol></div></div><br>` : ""}

    <div class="grid-4">
      ${kpi("Standorte", c.sites, "#/standorte", "IServ-Server")}
      ${kpi("Drucker", c.printers, "#/drucker", "an allen Standorten")}
      ${kpi("Treiber", c.drivers, "#/treiber", "in der Bibliothek")}
      ${kpi("Nicht hochgeladen", c.notUploaded, "#/drucker?filter=offen", "Änderungen noch nicht auf dem IServ", c.notUploaded > 0)}
    </div>
    <br>
    <div class="grid-2">
      <div class="card">
        <div class="card-head"><h2>Standorte</h2><a class="btn sm ghost" href="#/standorte">Alle</a></div>
        ${data.sites.length ? html`<div class="table-wrap"><table class="table"><thead><tr><th>Standort</th><th>Verbindung</th><th class="num">Drucker</th></tr></thead><tbody>
          ${data.sites.map((s) => html`<tr class="link" data-href="#/standorte/${s.id}"><td><a href="#/standorte/${s.id}">${s.name}</a><span class="sub">${s.host}</span></td>
            <td>${s.lastCheckOk === null ? html`<span class="badge plain">Nicht geprüft</span>` : s.lastCheckOk ? html`<span class="badge ok">OK</span>` : html`<span class="badge danger">Fehler</span>`}
              <span class="sub">${s.lastCheckAt ? fmt.relative(s.lastCheckAt) : ""}</span></td>
            <td class="num">${s.printerCount}</td></tr>`)}
        </tbody></table></div>` : html`<div class="empty"><p>Noch keine Standorte.</p></div>`}
      </div>
      <div class="card">
        <div class="card-head"><h2>Letzte Aufträge</h2><a class="btn sm ghost" href="#/auftraege">Alle</a></div>
        ${data.jobs.length ? html`<div class="table-wrap"><table class="table"><tbody>
          ${data.jobs.map((j) => html`<tr class="link" data-href="#/auftraege/${j.id}"><td>${jobBadge(j.status)}</td>
            <td class="break">${j.title}<span class="sub">${j.createdBy} · ${fmt.relative(j.createdAt)}</span></td></tr>`)}
        </tbody></table></div>` : html`<div class="empty"><p>Noch keine Aufträge.</p></div>`}
      </div>
    </div>
    <br>
    <div class="card">
      <div class="card-head"><h2>Letzte Aktivität</h2><a class="btn sm ghost" href="#/protokoll">Protokoll</a></div>
      ${data.audit.length ? html`<ul class="activity">${data.audit.map((a) => html`<li><span class="when">${fmt.relative(a.at)}</span>
        <span class="grow break">${a.summary}</span><span class="small muted">${a.username}</span></li>`)}</ul>` : html`<div class="empty"><p>Noch nichts passiert.</p></div>`}
    </div>`);

  const go = (ev) => {
    const tr = ev.target.closest("tr[data-href]");
    if (tr && !ev.target.closest("a")) location.hash = tr.dataset.href;
  };
  el.addEventListener("click", go);
  onCleanup(() => el.removeEventListener("click", go));
}

function certNotice(cert) {
  if (!cert) return "";
  if (cert.generated) {
    return html`<div class="alert info">${icon.shield}<div><strong>HTTPS mit selbst erzeugtem Zertifikat.</strong>
      Browser zeigen deshalb eine Warnung. Mit einem Zertifikat eurer Firmen-CA verschwindet sie.
      <a href="#/verwaltung/zertifikat">Zertifikat hinterlegen</a></div></div><br>`;
  }
  if (cert.daysLeft < 30) {
    return html`<div class="alert ${cert.daysLeft < 7 ? "danger" : "warn"}">${icon.alert}<div><strong>${cert.daysLeft < 0 ? "Das HTTPS-Zertifikat ist abgelaufen." : `Das HTTPS-Zertifikat läuft in ${fmt.plural(cert.daysLeft, "Tag", "Tagen")} ab.`}</strong>
      <a href="#/verwaltung/zertifikat">Neues Zertifikat hochladen</a></div></div><br>`;
  }
  return "";
}

function kpi(label, value, href, hint, warn = false) {
  return html`<a class="card kpi ${warn ? "warn" : ""}" href="${href}"><span class="label">${label}</span>
    <span class="value">${value.toLocaleString("de-DE")}</span><span class="hint">${hint}</span></a>`;
}

function step(no, done, title, text, href, linkLabel) {
  return html`<li class="${done ? "done" : ""}"><span class="dot">${done ? icon.check : no}</span>
    <div class="grow"><div class="title">${title}</div><div class="small muted">${text}</div></div>
    ${!done && href ? html`<a class="btn sm" href="${href}">${linkLabel}</a>` : ""}</li>`;
}
