// Assistent: Drucker anlegen bzw. bearbeiten (wie „Drucker hinzufügen“ unter Windows)

import { get, post, put } from "../api.js";
import { $, $$, debounce, fmt, html, icon, mount, on } from "../dom.js";
import { checkbox, clearErrors, emptyState, errorBox, field, formData, setBusy, showErrors, signerBadge, toast, withBusy } from "../ui.js";
import { watchJob } from "../jobs-view.js";

const STEPS = ["Standort & Treiber", "Modell", "Drucker", "Prüfen"];
const DUPLEX = [["", "Treiberstandard"], ["OneSided", "Einseitig"], ["TwoSidedLongEdge", "Beidseitig, lange Kante"], ["TwoSidedShortEdge", "Beidseitig, kurze Kante"]];

export async function render({ el, app, params, query, view, isCurrent }) {
  const editing = view === "edit";
  const [{ sites }, { drivers }, settings, existing] = await Promise.all([
    get("/sites"), get("/drivers"), get("/settings"),
    editing ? get(`/printers/${params.id}`).then((r) => r.printer) : null,
  ]);
  if (!isCurrent()) return;
  app.setCrumbs([{ label: "Drucker", href: "#/drucker" }, ...(existing ? [{ label: existing.name, href: `#/drucker/${existing.id}` }] : []),
    { label: existing ? "Bearbeiten" : "Neuer Drucker" }]);

  if (!sites.length || !drivers.length) {
    mount(el, html`<div class="page-head"><h1>Neuer Drucker</h1></div><div class="card">${emptyState({
      title: !sites.length ? "Zuerst einen Standort anlegen" : "Zuerst einen Treiber hochladen",
      text: !sites.length ? "Ein Standort ist der IServ, auf den der Drucker verteilt wird." : "Der Herstellertreiber wird einmal in die Bibliothek geladen und kann dann für beliebig viele Drucker genutzt werden.",
      action: !sites.length ? (app.isAdmin ? html`<a class="btn primary" href="#/standorte/neu">Standort anlegen</a>` : html`<p class="small">Bitte einen Administrator bitten.</p>`) : html`<a class="btn primary" href="#/treiber">Treiber hochladen</a>`,
    })}</div>`);
    return;
  }

  const defaults = {
    protocol: settings.protocol, portNumber: settings.portNumber, snmp: settings.snmp, snmpCommunity: settings.snmpCommunity,
    paperSize: settings.paperSize, duplex: settings.duplex, color: settings.color,
  };
  const s = existing ? { ...existing } : {
    siteId: Number(query.standort) || (sites.length === 1 ? sites[0].id : null), driverId: "", infPath: "", model: "",
    name: "", address: "", location: "", comment: "", productId: "", lprQueue: "", lprByteCounting: false, ...defaults,
  };
  if (!existing && query.treiber) {
    const d = drivers.find((x) => x.id === query.treiber);
    if (d && d.infs.length === 1) { s.driverId = d.id; s.infPath = d.infs[0].relPath; }
  }
  const infOptions = drivers.flatMap((d) => d.infs.map((inf) => ({ driver: d, inf, key: `${d.id}|${inf.relPath}` })));
  const driverCache = new Map();
  let step = existing ? 2 : (s.siteId && s.driverId ? 1 : 0);
  let mfg = null;
  let idTouched = Boolean(existing);

  const loadInf = async () => {
    if (!s.driverId) return null;
    if (!driverCache.has(s.driverId)) driverCache.set(s.driverId, (await get(`/drivers/${encodeURIComponent(s.driverId)}`)).driver);
    return driverCache.get(s.driverId).infs.find((i) => i.relPath === s.infPath) || null;
  };
  const enabled = (i) => i === 0 || (i === 1 && s.siteId && s.driverId) || (i === 2 && s.model) || (i === 3 && s.model && s.name && s.address);

  mount(el, html`<div class="page-head"><div><h1>${existing ? `${existing.name} bearbeiten` : "Neuer Drucker"}</h1>
    <div class="sub">${existing ? `Standort: ${existing.siteName}` : "Treiber wählen, Modell wählen, IP eintragen – fertig ist das Paket für die IServ-Softwareverteilung."}</div></div></div>
    <nav class="steps" id="steps" aria-label="Schritte"></nav><div id="step"></div>`);

  const drawSteps = () => mount($("#steps", el), STEPS.map((label, i) => html`<button type="button" class="step ${i === step ? "active" : ""} ${i < step && enabled(i) ? "done" : ""}"
      data-step="${i}" ${enabled(i) ? "" : html`disabled`} ${i === step ? html`aria-current="step"` : ""}><span class="num">${i < step && enabled(i) ? icon.check : i + 1}</span>${label}</button>`));
  on($("#steps", el), "click", "[data-step]", (ev, b) => { saveForm(); go(Number(b.dataset.step)); });

  const go = async (i) => {
    step = i;
    drawSteps();
    // Für jeden Schritt ein frisches Element: delegierte Ereignisse des vorigen Schritts verfallen damit.
    const box = document.createElement("div");
    $("#step", el).replaceChildren(box);
    if (i === 0) drawSource(box);
    else if (i === 1) await drawModel(box);
    else if (i === 2) drawForm(box);
    else await drawReview(box);
    window.scrollTo({ top: 0 });
  };

  // ------------------------------------------------------------ Schritt 1
  function drawSource(box) {
    mount(box, html`
      <div class="card"><div class="card-head"><div><h2>Standort</h2><div class="sub">Auf welchen IServ soll der Drucker verteilt werden?</div></div></div>
        <div class="card-body"><div class="choice-grid" id="site-choices">${sites.map((x) => html`<button type="button" class="choice ${x.id === s.siteId ? "selected" : ""}"
          data-site="${x.id}" ${existing ? html`disabled` : ""}><span class="title">${x.name}</span><span class="meta mono">${x.host}</span></button>`)}</div></div></div>
      <br>
      <div class="card"><div class="card-head"><div><h2>Treiber</h2><div class="sub">Herstellertreiber aus der Bibliothek</div></div>
        <a class="btn sm" href="#/treiber">${icon.upload} Treiber hochladen</a></div>
        <div class="toolbar"><div class="search">${icon.search}<input type="search" id="drv-q" placeholder="Hersteller oder Treiber suchen …" aria-label="Treiber suchen"></div></div>
        <div class="card-body"><div class="choice-grid" id="drv-choices">${infOptions.map((o) => html`<button type="button" class="choice ${o.driver.id === s.driverId && o.inf.relPath === s.infPath ? "selected" : ""}"
          data-key="${o.key}" data-search="${[o.driver.label, o.inf.provider, o.inf.infName, ...(o.inf.manufacturers || [])].join(" ").toLowerCase()}">
          <span class="title">${o.inf.provider} · ${o.driver.label}</span>
          <span class="meta mono">${o.inf.infName} · ${o.inf.driverVersion}</span>
          <span class="meta">${fmt.plural(o.inf.modelCount, "Modell", "Modelle")}</span>${signerBadge(o.inf.signer)}</button>`)}</div></div></div>
      <br>
      <div class="row end"><a class="btn" href="${existing ? `#/drucker/${existing.id}` : "#/drucker"}">Abbrechen</a>
        <button class="btn primary" id="next" ${s.siteId && s.driverId ? "" : html`disabled`}>Weiter</button></div>`);
    on(box, "click", "[data-site]", (ev, b) => {
      s.siteId = Number(b.dataset.site);
      $$("[data-site]", box).forEach((x) => x.classList.toggle("selected", x === b));
      refresh();
    });
    on(box, "click", "[data-key]", (ev, b) => {
      const [driverId, ...rest] = b.dataset.key.split("|");
      const infPath = rest.join("|");
      if (driverId !== s.driverId || infPath !== s.infPath) { s.model = ""; mfg = null; }
      s.driverId = driverId;
      s.infPath = infPath;
      $$("[data-key]", box).forEach((x) => x.classList.toggle("selected", x === b));
      refresh();
    });
    on(box, "dblclick", "[data-key]", () => { if (s.siteId) go(1); });
    $("#drv-q", box).addEventListener("input", debounce((ev) => {
      const q = ev.target.value.trim().toLowerCase();
      $$("[data-key]", box).forEach((b) => b.classList.toggle("hidden", q && !b.dataset.search.includes(q)));
    }, 100));
    const refresh = () => { $("#next", box).disabled = !(s.siteId && s.driverId); drawSteps(); };
    $("#next", box).addEventListener("click", () => go(1));
  }

  // ------------------------------------------------------------ Schritt 2
  async function drawModel(box) {
    mount(box, html`<div class="loading"><span class="spinner"></span></div>`);
    const inf = await loadInf();
    if (!inf) { mount(box, errorBox({ message: "Der Treiber ist nicht mehr in der Bibliothek." })); return; }
    const mfgs = [...new Set(inf.models.map((m) => m.manufacturer))].sort((a, b) => a.localeCompare(b));
    const selected = inf.models.find((m) => m.name === s.model);
    mfg = mfg || selected?.manufacturer || mfgs[0];
    mount(box, html`
      <div class="card"><div class="card-head"><div><h2>Modell auswählen</h2>
        <div class="sub">${inf.provider} · ${inf.infName} · Version ${inf.driverVersion} – ${fmt.plural(inf.models.length, "Modell", "Modelle")} für Windows x64</div></div></div>
        <div class="toolbar"><div class="search">${icon.search}<input type="search" id="model-q" placeholder="Modell suchen …" aria-label="Modell suchen"></div></div>
        <div class="card-body"><div class="picker">
          <div class="pane"><div class="pane-head">Hersteller</div><ul class="pick-list" id="mfgs" role="listbox" aria-label="Hersteller"></ul></div>
          <div class="pane"><div class="pane-head">Drucker</div><ul class="pick-list" id="models" role="listbox" aria-label="Modelle"></ul></div>
        </div>
        <p class="small muted" id="model-info"></p></div></div>
      <br><div class="row between"><button class="btn" id="back">Zurück</button><button class="btn primary" id="next" ${s.model ? "" : html`disabled`}>Weiter</button></div>`);
    const q = $("#model-q", box);
    const draw = () => {
      const term = q.value.trim().toLowerCase();
      mount($("#mfgs", box), mfgs.map((m) => html`<li role="option" tabindex="0" data-mfg="${m}" class="${!term && m === mfg ? "selected" : ""}" aria-selected="${!term && m === mfg}">${m}</li>`));
      const list = inf.models.filter((m) => (term ? m.name.toLowerCase().includes(term) : m.manufacturer === mfg));
      mount($("#models", box), list.length ? list.map((m) => html`<li role="option" tabindex="0" data-model="${m.name}" class="${m.name === s.model ? "selected" : ""}" aria-selected="${m.name === s.model}">
        ${m.name}${term && mfgs.length > 1 ? html`<span class="sub">${m.manufacturer}</span>` : ""}</li>`) : html`<li class="muted">Keine Treffer.</li>`);
      info();
    };
    const info = () => {
      const m = inf.models.find((x) => x.name === s.model);
      $("#model-info", box).textContent = m ? `Ausgewählt: ${m.name}${m.nameDe ? ` (deutscher Name: ${m.nameDe})` : ""}` : "Tipp: Doppelklick auf ein Modell geht direkt weiter.";
      $("#next", box).disabled = !s.model;
    };
    const pick = (li) => {
      s.model = li.dataset.model;
      $$("#models li", box).forEach((x) => { x.classList.toggle("selected", x === li); x.setAttribute("aria-selected", String(x === li)); });
      if (!existing && !s.name) s.name = s.model;
      info();
      drawSteps();
    };
    q.addEventListener("input", debounce(draw, 100));
    on(box, "click", "[data-mfg]", (ev, li) => { mfg = li.dataset.mfg; q.value = ""; draw(); });
    on(box, "click", "[data-model]", (ev, li) => pick(li));
    on(box, "dblclick", "[data-model]", (ev, li) => { pick(li); go(2); });
    on(box, "keydown", "[data-model], [data-mfg]", (ev, li) => {
      if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); li.click(); if (li.dataset.model && ev.key === "Enter") go(2); }
      if (ev.key === "ArrowDown" || ev.key === "ArrowUp") { ev.preventDefault(); (ev.key === "ArrowDown" ? li.nextElementSibling : li.previousElementSibling)?.focus(); }
    });
    $("#back", box).addEventListener("click", () => go(0));
    $("#next", box).addEventListener("click", () => go(2));
    draw();
    $("#models li.selected", box)?.scrollIntoView({ block: "nearest" });
  }

  // ------------------------------------------------------------ Schritt 3
  function drawForm(box) {
    const site = sites.find((x) => x.id === s.siteId);
    mount(box, html`
      <form class="card" id="pf" novalidate><div class="card-head"><div><h2>Drucker</h2><div class="sub">Modell: ${s.model}</div></div></div>
        <div class="card-body form">
          <div class="form-grid">
            ${field({ label: "Druckername", name: "name", value: s.name, required: true, help: "So heißt der Drucker auf den Windows-Rechnern.", placeholder: "z. B. R101 Farbdrucker" })}
            <div class="field"><label for="addr">IP-Adresse oder Hostname <span class="req">*</span></label>
              <div class="input-group"><input id="addr" name="address" type="text" value="${s.address}" placeholder="z. B. 10.0.1.50" spellcheck="false" autocapitalize="off">
                <button type="button" class="btn" id="probe" title="Erreichbarkeit vom IServ ${site?.name || ""} aus prüfen">${icon.plug} Prüfen</button></div>
              <div class="help" id="probe-info">Prüft die Erreichbarkeit vom IServ aus – also aus dem Schulnetz.</div></div>
            ${field({ label: "Standort im Gebäude", name: "location", value: s.location, placeholder: "z. B. Raum 101, 1. OG" })}
            ${field({ label: "Kommentar", name: "comment", value: s.comment, placeholder: "optional, erscheint in den Druckereigenschaften" })}
          </div>
          <details ${s.protocol !== "RAW" || s.portNumber !== 9100 ? html`open` : ""}><summary><strong>Anschluss</strong> <span class="muted small">– Standard: RAW 9100 mit SNMP</span></summary><br>
            <div class="form-grid">
              ${field({ label: "Protokoll", name: "protocol", value: s.protocol, options: [{ value: "RAW", label: "RAW (Standard)" }, { value: "LPR", label: "LPR" }] })}
              <div data-proto="RAW">${field({ label: "Portnummer", name: "portNumber", type: "number", value: s.portNumber, attrs: 'min="1" max="65535"' })}</div>
              <div data-proto="LPR">${field({ label: "LPR-Warteschlange", name: "lprQueue", value: s.lprQueue, placeholder: "z. B. lp" })}</div>
              <div data-proto="LPR">${checkbox({ label: "LPR-Bytezählung", name: "lprByteCounting", checked: s.lprByteCounting })}</div>
              ${checkbox({ label: "SNMP-Status aktivieren", name: "snmp", checked: s.snmp, help: "Der Herstellertreiber erkennt damit Duplexeinheit, Fächer, Finisher usw. automatisch." })}
              ${field({ label: "SNMP-Community", name: "snmpCommunity", value: s.snmpCommunity })}
            </div></details>
          <details><summary><strong>Voreinstellungen</strong> <span class="muted small">– Papier, Duplex, Farbe</span></summary><br>
            <div class="form-grid">
              ${field({ label: "Papierformat", name: "paperSize", value: s.paperSize, options: [{ value: "", label: "Treiberstandard" }, ...["A4", "A3", "A5", "Letter", "Legal"].map((v) => ({ value: v, label: v }))] })}
              ${field({ label: "Duplex", name: "duplex", value: s.duplex, options: DUPLEX.map(([value, label]) => ({ value, label })) })}
              ${field({ label: "Farbe", name: "color", value: s.color === null || s.color === undefined ? "" : String(s.color), options: [{ value: "", label: "Treiberstandard" }, { value: "true", label: "Farbe" }, { value: "false", label: "Graustufen" }] })}
            </div></details>
          <details><summary><strong>Paket-ID</strong> <span class="muted small">– Name des Pakets in der IServ-Softwareverteilung</span></summary><br>
            ${field({ label: "Paket-ID", name: "productId", value: s.productId, help: existing ? "Kann nach dem ersten Hochladen nicht mehr geändert werden." : "Wird aus dem Namen gebildet. Erlaubt: a–z, 0–9, Punkt, Bindestrich.", attrs: `spellcheck="false" autocapitalize="off" ${existing?.packages?.[existing.productId] ? "readonly" : ""}` })}
          </details>
        </div>
        <div class="card-foot row between"><button type="button" class="btn" id="back">Zurück</button><button class="btn primary" type="submit">Weiter</button></div>
      </form>`);
    const form = $("#pf", box);
    const toggleProto = () => $$("[data-proto]", form).forEach((d) => d.classList.toggle("hidden", d.dataset.proto !== form.protocol.value));
    form.protocol.addEventListener("change", toggleProto);
    toggleProto();
    const suggest = debounce(async () => {
      if (idTouched || !form.name.value.trim()) return;
      try { const r = await post("/printers/suggest-id", { siteId: s.siteId, name: form.name.value }); if (!idTouched) form.productId.value = r.productId; } catch (e) { /* optional */ }
    }, 250);
    form.name.addEventListener("input", suggest);
    form.productId.addEventListener("input", () => { idTouched = true; });
    if (!form.productId.value) suggest();
    $("#probe", form).addEventListener("click", (ev) => withBusy(ev.currentTarget, async () => {
      const infoEl = $("#probe-info", form);
      const address = form.address.value.trim();
      if (!address) { infoEl.textContent = "Bitte zuerst eine Adresse eintragen."; return; }
      const port = form.protocol.value === "LPR" ? 515 : Number(form.portNumber.value || 9100);
      try {
        const r = await post(`/sites/${s.siteId}/probe`, { address, port });
        mount(infoEl, r.reachable ? html`<span class="badge ok">Erreichbar</span> ${address}:${port} antwortet im Schulnetz.`
          : html`<span class="badge warn">Nicht erreichbar</span> ${address}:${port} antwortet nicht – Adresse oder Firewall prüfen.`);
      } catch (err) { mount(infoEl, html`<span class="badge danger">Test nicht möglich</span> ${err.message}`); }
    }));
    $("#back", form).addEventListener("click", () => { saveForm(); go(1); });
    form.addEventListener("submit", (ev) => {
      ev.preventDefault();
      clearErrors(form);
      saveForm();
      const missing = {};
      if (!s.name) missing.name = "Bitte einen Namen angeben.";
      if (!s.address) missing.address = "Bitte eine Adresse angeben.";
      if (Object.keys(missing).length) { showErrors(form, { message: "Bitte die markierten Felder ausfüllen.", fields: missing }); return; }
      go(3);
    });
  }

  function saveForm() {
    const form = $("#pf", el);
    if (!form) return;
    const d = formData(form);
    Object.assign(s, {
      name: d.name.trim(), address: d.address.trim(), location: d.location.trim(), comment: d.comment.trim(),
      protocol: d.protocol, portNumber: d.portNumber ?? 9100, lprQueue: d.lprQueue.trim(), lprByteCounting: d.lprByteCounting,
      snmp: d.snmp, snmpCommunity: d.snmpCommunity.trim(), paperSize: d.paperSize, duplex: d.duplex,
      color: d.color === "" ? null : d.color === "true", productId: d.productId.trim(),
    });
  }

  // ------------------------------------------------------------ Schritt 4
  async function drawReview(box) {
    const inf = await loadInf();
    const site = sites.find((x) => x.id === s.siteId);
    const port = s.protocol === "RAW" ? `RAW, Port ${s.portNumber}` : `LPR, Warteschlange ${s.lprQueue}`;
    mount(box, html`
      <div class="card"><div class="card-head"><h2>Zusammenfassung</h2></div><div class="card-body stack">
        <dl class="props">
          <dt>Drucker</dt><dd><strong>${s.name}</strong>${s.location ? html` <span class="muted">· ${s.location}</span>` : ""}</dd>
          <dt>Standort (IServ)</dt><dd>${site?.name}</dd>
          <dt>Modell</dt><dd>${s.model}</dd>
          <dt>Treiber</dt><dd>${inf?.provider} · <span class="mono">${inf?.infName}</span> ${inf?.driverVersion} ${signerBadge(inf?.signer)}</dd>
          <dt>Anschluss</dt><dd class="mono">${s.address} <span class="muted">(${port}${s.snmp ? ", SNMP" : ""})</span></dd>
          <dt>Voreinstellungen</dt><dd>Papier: ${s.paperSize || "Treiberstandard"} · Duplex: ${DUPLEX.find(([v]) => v === s.duplex)?.[1] || "Treiberstandard"} · Farbe: ${s.color === null ? "Treiberstandard" : s.color ? "Farbe" : "Graustufen"}</dd>
          <dt>Paket-ID</dt><dd class="mono">${s.productId || "(wird vergeben)"}</dd>
        </dl>
        <div class="alert info">${icon.info}<div>Beim Hochladen entstehen zwei Pakete: ein Treiberpaket (wird von allen Druckern mit diesem Treiber gemeinsam genutzt) und das Druckerpaket. IServ installiert das Treiberpaket automatisch vorher mit.</div></div>
        <div id="save-error"></div>
      </div>
      <div class="card-foot row between"><button class="btn" id="back">Zurück</button>
        <div class="row"><button class="btn" id="save">Speichern</button><button class="btn primary" id="save-upload">${icon.upload} Speichern und hochladen</button></div></div></div>`);
    $("#back", box).addEventListener("click", () => go(2));
    const save = async (btn, uploadAfter) => {
      mount($("#save-error", box), "");
      setBusy(btn, true);
      try {
        const body = { siteId: s.siteId, productId: s.productId, name: s.name, location: s.location, comment: s.comment, driverId: s.driverId,
          infPath: s.infPath, model: s.model, address: s.address, protocol: s.protocol, portNumber: s.portNumber, lprQueue: s.lprQueue,
          lprByteCounting: s.lprByteCounting, snmp: s.snmp, snmpCommunity: s.snmpCommunity, paperSize: s.paperSize, duplex: s.duplex, color: s.color };
        const { printer } = existing ? await put(`/printers/${existing.id}`, body) : await post("/printers", body);
        toast(existing ? "Drucker gespeichert." : "Drucker angelegt.", "ok");
        if (uploadAfter) {
          const { jobId } = await post(`/printers/${printer.id}/deploy`);
          location.hash = `#/drucker/${printer.id}`;
          watchJob(jobId, { title: `Hochladen: ${printer.name}` }).done.then(() => { if (location.hash === `#/drucker/${printer.id}`) app.navigate(`#/drucker/${printer.id}`); });
        } else {
          location.hash = `#/drucker/${printer.id}`;
        }
      } catch (err) {
        const fields = err.fields || {};
        const back = ["name", "address", "productId", "portNumber", "lprQueue", "snmpCommunity"].some((f) => fields[f]);
        mount($("#save-error", box), html`<div class="alert danger">${icon.alert}<div>${err.message}${Object.values(fields).length ? html`<ul>${Object.values(fields).map((m) => html`<li>${m}</li>`)}</ul>` : ""}
          ${back ? html`<button class="btn sm" id="fix">Angaben korrigieren</button>` : ""}</div></div>`);
        $("#fix", box)?.addEventListener("click", () => go(2));
      } finally {
        setBusy(btn, false);
      }
    };
    $("#save", box).addEventListener("click", (ev) => save(ev.currentTarget, false));
    $("#save-upload", box).addEventListener("click", (ev) => save(ev.currentTarget, true));
  }

  go(step);
}
