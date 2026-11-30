"use strict";

// ---------------------------------------------------------------- Grundlagen
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const TOKEN = (() => {
  const m = location.hash.match(/t=([A-Za-z0-9_-]+)/);
  try {
    if (m) { sessionStorage.setItem("pd-token", m[1]); history.replaceState(null, "", location.pathname); }
    return m ? m[1] : sessionStorage.getItem("pd-token") || "";
  } catch (e) { return m ? m[1] : ""; }
})();

async function api(method, path, body, extraHeaders = {}) {
  const headers = { "X-Token": TOKEN, ...extraHeaders };
  let payload = body;
  if (body !== undefined && !(body instanceof Blob) && !(body instanceof File)) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }
  const res = await fetch("/api/" + path, { method, headers, body: payload });
  let data = {};
  try { data = await res.json(); } catch (e) { /* leer */ }
  if (!res.ok) throw new Error(data.error || `Fehler ${res.status}`);
  return data;
}

function busy(text) {
  $("#busy-text").textContent = text || "Bitte warten …";
  $("#busy").hidden = !text;
}

let toastTimer;
function toast(msg, isError = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast" + (isError ? " err" : "");
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.hidden = true), isError ? 9000 : 4000);
}

async function run(text, fn) {
  busy(text);
  try { return await fn(); }
  catch (e) { toast(e.message, true); throw e; }
  finally { busy(null); }
}

// ---------------------------------------------------------------- Zustand
const S = {
  data: null,          // /api/state
  driverMeta: {},      // libId -> meta inkl. Modelle
  printerId: null,     // gespeicherter Drucker in Bearbeitung
  draft: null,         // { driver:{libId,inf,model}, ...Felder }
  step: 1,
  mfg: null,
  hosts: null,
  idTouched: false,
};

function newDraft() {
  const d = S.data.config.defaults;
  return {
    driver: { libId: "", inf: "", model: "" },
    name: "", address: "", location: "", comment: "", id: "",
    protocol: d.protocol, portNumber: d.portNumber, lprQueue: "", lprByteCounting: false,
    snmp: d.snmp, snmpCommunity: d.snmpCommunity, paperSize: d.paperSize, duplex: d.duplex, color: d.color,
  };
}

async function loadState() {
  S.data = await api("GET", "state");
  renderPrinterList();
  renderDrivers();
  renderServerBadge();
  $("#seven-zip-hint").textContent = S.data.app.sevenZip ? "(ZIP, EXE und CAB möglich)" : "(ZIP; EXE nur entpackt oder mit 7-Zip)";
}

// ---------------------------------------------------------------- Navigation
function goStep(step) {
  S.step = step;
  $$(".step").forEach((s) => (s.hidden = String(s.dataset.step) !== String(step)));
  const stepper = $("#stepper");
  stepper.hidden = step === "status";
  const d = S.draft;
  const enabled = {
    1: true,
    2: !!(d && d.driver.libId),
    3: !!(d && d.driver.model),
    4: !!S.printerId,
  };
  $$("#stepper button").forEach((b) => {
    const n = Number(b.dataset.step);
    b.disabled = !enabled[n];
    b.classList.toggle("active", n === step);
    b.classList.toggle("done", typeof step === "number" && n < step && enabled[n]);
  });
  if (step === 2) renderModels();
  if (step === 3) fillForm();
  if (step === 4) renderSummary();
  if (step === "status") loadStatus();
  window.scrollTo({ top: 0 });
}

$("#stepper").addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (b && !b.disabled) goStep(Number(b.dataset.step));
});
document.addEventListener("click", (e) => {
  const g = e.target.closest("[data-goto]");
  if (g) goStep(Number(g.dataset.goto));
});

$("#btn-new").addEventListener("click", () => {
  S.printerId = null;
  S.draft = newDraft();
  S.idTouched = false;
  $("#output").hidden = true;
  renderPrinterList();
  renderDrivers();
  goStep(1);
});

// ---------------------------------------------------------------- Druckerliste
function renderPrinterList() {
  const list = $("#printer-list");
  const printers = S.data.printers;
  $("#printer-empty").hidden = printers.length > 0;
  list.innerHTML = printers.map((p) => `
    <li data-id="${esc(p.id)}" class="${p.id === S.printerId ? "active" : ""}">
      <div class="p-name">${esc(p.name)}</div>
      <div class="p-sub">${esc(p.address)} · ${esc(p.driver.model)}</div>
    </li>`).join("");
}

$("#printer-list").addEventListener("click", (e) => {
  const li = e.target.closest("li[data-id]");
  if (!li) return;
  const p = S.data.printers.find((x) => x.id === li.dataset.id);
  if (!p) return;
  S.printerId = p.id;
  S.draft = JSON.parse(JSON.stringify(p));
  S.idTouched = true;
  $("#output").hidden = true;
  renderPrinterList();
  renderDrivers();
  goStep(4);
});

// ---------------------------------------------------------------- Schritt 1: Treiber
function driverRows() {
  const rows = [];
  for (const lib of S.data.drivers) {
    for (const inf of lib.infs) rows.push({ lib, inf });
  }
  return rows;
}

function renderDrivers() {
  const filter = $("#driver-filter").value.trim().toLowerCase();
  const rows = driverRows().filter(({ lib, inf }) =>
    !filter || [inf.provider, inf.infName, lib.label, (inf.manufacturers || []).join(" ")].join(" ").toLowerCase().includes(filter));
  $("#driver-empty").hidden = S.data.drivers.length > 0;
  const sel = S.draft ? S.draft.driver : {};
  $("#driver-table tbody").innerHTML = rows.map(({ lib, inf }) => {
    const warn = [...(inf.warnings || [])];
    if (inf.isV4) warn.unshift("v4-Treiber");
    const selected = sel.libId === lib.id && sel.inf === inf.relPath;
    return `<tr data-lib="${esc(lib.id)}" data-inf="${esc(inf.relPath)}" class="${selected ? "selected" : ""}">
      <td>${esc(inf.provider || "–")}<div class="sub">${esc((inf.manufacturers || []).join(", "))}</div></td>
      <td>${esc(inf.infName)}<div class="sub">${esc(inf.relPath)}</div>${warn.length ? `<div class="warn">${esc(warn.join(" · "))}</div>` : ""}</td>
      <td>${esc(inf.driverVersion)}<div class="sub">${esc(inf.driverDate)}</div></td>
      <td class="num">${inf.modelCount}</td>
      <td>${esc(lib.label)}<div class="sub">${esc((lib.importedAt || "").replace("T", " "))}</div></td>
      <td><button class="btn danger-ghost" data-del-lib="${esc(lib.id)}" title="Treiberimport löschen">Löschen</button></td>
    </tr>`;
  }).join("");
}

$("#driver-filter").addEventListener("input", renderDrivers);

$("#driver-table").addEventListener("click", async (e) => {
  const del = e.target.closest("[data-del-lib]");
  if (del) {
    e.stopPropagation();
    if (!confirm("Diesen Treiberimport aus der lokalen Bibliothek löschen?")) return;
    await run("Lösche …", () => api("DELETE", "drivers/" + encodeURIComponent(del.dataset.delLib)));
    await loadState();
    return;
  }
  const tr = e.target.closest("tr[data-lib]");
  if (!tr) return;
  if (!S.draft) S.draft = newDraft();
  const changed = S.draft.driver.libId !== tr.dataset.lib || S.draft.driver.inf !== tr.dataset.inf;
  S.draft.driver.libId = tr.dataset.lib;
  S.draft.driver.inf = tr.dataset.inf;
  if (changed) { S.draft.driver.model = ""; S.mfg = null; }
  await ensureDriverMeta(tr.dataset.lib);
  renderDrivers();
  goStep(2);
});

async function ensureDriverMeta(libId) {
  if (!S.driverMeta[libId]) {
    S.driverMeta[libId] = (await run("Lade Modelle …", () => api("GET", "drivers/" + encodeURIComponent(libId)))).driver;
  }
  return S.driverMeta[libId];
}

async function afterImport(driver) {
  await loadState();
  const inf = driver.infs[0];
  toast(`Importiert: ${driver.label} – ${driver.infs.length} Treiber-INF, ${driver.modelCount} Modelle.`);
  if (driver.infs.length === 1) {
    if (!S.draft) S.draft = newDraft();
    S.draft.driver = { libId: driver.id, inf: inf.relPath, model: "" };
    S.mfg = null;
    await ensureDriverMeta(driver.id);
    renderDrivers();
    goStep(2);
  }
}

$("#btn-import-path").addEventListener("click", async () => {
  const path = $("#import-path").value.trim();
  if (!path) return toast("Bitte einen Pfad eingeben.", true);
  const res = await run("Importiere Treiber …", () => api("POST", "drivers/import", { path }));
  $("#import-path").value = "";
  await afterImport(res.driver);
});
$("#import-path").addEventListener("keydown", (e) => { if (e.key === "Enter") $("#btn-import-path").click(); });

async function uploadFile(file) {
  const res = await run(`Lade ${file.name} hoch und werte aus …`, () =>
    api("POST", "drivers/upload", file, { "X-Filename": encodeURIComponent(file.name), "Content-Type": "application/octet-stream" }));
  await afterImport(res.driver);
}
$("#import-file").addEventListener("change", (e) => { if (e.target.files[0]) uploadFile(e.target.files[0]); e.target.value = ""; });
const dz = $("#drop-zone");
["dragenter", "dragover"].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.add("drag"); }));
["dragleave", "drop"].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.remove("drag"); }));
dz.addEventListener("drop", (e) => {
  const f = e.dataTransfer.files[0];
  if (!f) return;
  if (!f.size && !f.type) return toast("Ordner bitte über das Pfadfeld importieren.", true);
  uploadFile(f);
});

// ---------------------------------------------------------------- Schritt 2: Modell
function currentInf() {
  const d = S.draft && S.draft.driver;
  const meta = d && S.driverMeta[d.libId];
  return meta ? meta.infs.find((i) => i.relPath === d.inf) : null;
}

function renderModels() {
  const inf = currentInf();
  if (!inf) return;
  const q = $("#model-filter").value.trim().toLowerCase();
  const mfgs = [...new Set(inf.models.map((m) => m.manufacturer))].sort((a, b) => a.localeCompare(b));
  const selModel = inf.models.find((m) => m.name === S.draft.driver.model);
  if (!S.mfg || !mfgs.includes(S.mfg)) S.mfg = selModel ? selModel.manufacturer : mfgs[0];
  $("#model-lead").textContent = `Treiber ${inf.infName} von ${inf.provider || "unbekannt"} (Version ${inf.driverVersion || "?"}) – ${inf.models.length} Modelle für Windows x64.`;
  $("#mfg-list").innerHTML = mfgs.map((m) => `<li data-mfg="${esc(m)}" class="${!q && m === S.mfg ? "selected" : ""}">${esc(m)}</li>`).join("");
  const models = inf.models.filter((m) => (q ? m.name.toLowerCase().includes(q) : m.manufacturer === S.mfg));
  $("#model-list").innerHTML = models.map((m) => `
    <li data-model="${esc(m.name)}" class="${m.name === S.draft.driver.model ? "selected" : ""}" title="${esc((m.hardwareIds || []).join("\n"))}">
      ${esc(m.name)}${q && mfgs.length > 1 ? `<span class="sub">${esc(m.manufacturer)}</span>` : ""}
    </li>`).join("") || `<li class="hint">Keine Treffer.</li>`;
  $("#btn-model-next").disabled = !S.draft.driver.model;
  $("#model-info").textContent = selModel
    ? `Ausgewählt: ${selModel.name}` + (selModel.nameDe ? ` (deutscher Name: ${selModel.nameDe})` : "")
    : "Tipp: Doppelklick auf ein Modell geht direkt weiter.";
}

$("#model-filter").addEventListener("input", renderModels);
$("#mfg-list").addEventListener("click", (e) => {
  const li = e.target.closest("li[data-mfg]");
  if (!li) return;
  S.mfg = li.dataset.mfg;
  $("#model-filter").value = "";
  renderModels();
});
$("#model-list").addEventListener("click", (e) => {
  const li = e.target.closest("li[data-model]");
  if (!li) return;
  S.draft.driver.model = li.dataset.model;
  // Nur Markierung wechseln (kein Neuaufbau), damit ein Doppelklick dasselbe Element trifft
  $$("#model-list li.selected").forEach((x) => x.classList.remove("selected"));
  li.classList.add("selected");
  const m = currentInf().models.find((x) => x.name === li.dataset.model);
  $("#btn-model-next").disabled = false;
  $("#model-info").textContent = `Ausgewählt: ${m.name}` + (m.nameDe ? ` (deutscher Name: ${m.nameDe})` : "");
});
$("#model-list").addEventListener("dblclick", (e) => {
  const li = e.target.closest("li[data-model]");
  if (!li) return;
  S.draft.driver.model = li.dataset.model;
  goStep(3);
});
$("#btn-model-next").addEventListener("click", () => goStep(3));

// ---------------------------------------------------------------- Schritt 3: Drucker
const form = $("#printer-form");

function fillForm() {
  const d = S.draft;
  if (!d.name && d.driver.model) d.name = d.driver.model;
  $("#printer-lead").textContent = `Modell: ${d.driver.model}`;
  const f = form.elements;
  for (const key of ["name", "address", "location", "comment", "id", "protocol", "portNumber", "lprQueue", "snmpCommunity", "paperSize", "duplex"]) {
    f[key].value = d[key] ?? "";
  }
  f.color.value = d.color === null || d.color === undefined ? "" : String(d.color);
  f.snmp.checked = !!d.snmp;
  f.lprByteCounting.checked = !!d.lprByteCounting;
  const built = !!(S.printerId && S.data.printers.find((p) => p.id === S.printerId)?.packageVersion);
  f.id.readOnly = built;
  $("#tcptest-result").textContent = "Prüft die Erreichbarkeit von diesem Rechner aus.";
  toggleProto();
  if (!f.id.value && f.name.value) suggestId();
}

function readForm() {
  const f = form.elements;
  const d = S.draft;
  for (const key of ["name", "address", "location", "comment", "id", "protocol", "lprQueue", "snmpCommunity", "paperSize", "duplex"]) d[key] = f[key].value.trim();
  d.portNumber = Number(f.portNumber.value || 9100);
  d.snmp = f.snmp.checked;
  d.lprByteCounting = f.lprByteCounting.checked;
  d.color = f.color.value === "" ? null : f.color.value === "true";
  return d;
}

function toggleProto() {
  const proto = form.elements.protocol.value;
  $$("[data-proto]", form).forEach((el) => (el.hidden = el.dataset.proto !== proto));
}
form.elements.protocol.addEventListener("change", toggleProto);

let suggestTimer;
async function suggestId() {
  if (S.idTouched || form.elements.id.readOnly) return;
  const name = form.elements.name.value;
  const res = await api("POST", "printers/suggest-id", { name });
  if (!S.idTouched) form.elements.id.value = res.id;
}
form.elements.name.addEventListener("input", () => { clearTimeout(suggestTimer); suggestTimer = setTimeout(suggestId, 250); });
form.elements.id.addEventListener("input", () => (S.idTouched = true));

$("#btn-tcptest").addEventListener("click", async () => {
  const address = form.elements.address.value.trim();
  if (!address) return;
  const port = form.elements.protocol.value === "LPR" ? 515 : Number(form.elements.portNumber.value || 9100);
  const out = $("#tcptest-result");
  out.textContent = "Teste …";
  try {
    const res = await api("POST", "tcptest", { address, port });
    out.textContent = (res.ok ? "✓ " : "✗ ") + res.message;
  } catch (e) { out.textContent = e.message; }
});

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  const d = readForm();
  const res = await run("Speichere …", () => api("POST", "printers", { ...d, originalId: S.printerId || "" }));
  S.printerId = res.printer.id;
  S.draft = JSON.parse(JSON.stringify(res.printer));
  S.idTouched = true;
  await loadState();
  goStep(4);
});

// ---------------------------------------------------------------- Schritt 4: Verteilen
function currentPrinter() { return S.data.printers.find((p) => p.id === S.printerId); }

function renderSummary() {
  const p = currentPrinter();
  if (!p) return goStep(1);
  const proto = p.protocol === "RAW" ? `RAW, Port ${p.portNumber}` : `LPR, Warteschlange ${p.lprQueue}`;
  const items = [
    ["Drucker", p.name],
    ["Modell / Treiber", p.driver.model],
    ["Anschluss", `${p.portName} (${proto}${p.snmp ? ", SNMP" : ""})`],
    ["Standort", p.location || "–"],
    ["Druckerpaket", `${p.id}${p.packageVersion ? " · Paketversion " + p.packageVersion : " · noch nicht erzeugt"}`],
    ["Treiberpaket", p.driverPackage || "–"],
  ];
  $("#summary").innerHTML = items.map(([k, v]) => `<div><b>${esc(k)}</b><span>${esc(v)}</span></div>`).join("");
  const cfg = S.data.config.server;
  const base = (cfg.webUrl || (cfg.host ? "https://" + cfg.host : "")).replace(/\/+$/, "");
  const link = $("#link-compilations");
  if (base) link.href = base + "/iserv/admin/software/compilations"; else link.removeAttribute("href");
  if (S.hosts) renderHosts();
}

function showOutput(text) {
  const out = $("#output");
  out.textContent = text;
  out.hidden = false;
  out.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

$("#btn-build").addEventListener("click", async () => {
  const res = await run("Erzeuge Pakete …", () => api("POST", `printers/${encodeURIComponent(S.printerId)}/build`));
  showOutput("Pakete erzeugt:\n" + res.packages.map((p) => `  ${p.productId} (Paketversion ${p.packageVersion})\n    ${p.path}`).join("\n"));
  await loadState();
  renderSummary();
});

$("#btn-upload").addEventListener("click", async () => {
  if (!S.data.config.server.host) { openSettings(); return toast("Bitte zuerst den IServ eintragen.", true); }
  const res = await run("Erzeuge Pakete und lade sie auf den IServ … (große Treiber dauern etwas)", () =>
    api("POST", `printers/${encodeURIComponent(S.printerId)}/upload`));
  const head = res.packages.map((p) => `${p.productId}: Paketversion ${p.packageVersion}${res.uploaded.includes(p.productId) ? " – hochgeladen" : " – bereits aktuell"}`).join("\n");
  showOutput(head + "\n\n" + res.output);
  toast("Pakete sind auf dem IServ.");
  await loadState();
  renderSummary();
});

async function loadHosts() {
  const res = await run("Lade Rechner vom IServ …", () => api("GET", "iserv/hosts"));
  S.hosts = res;
  const sel = $("#room-filter");
  const cur = sel.value;
  sel.innerHTML = `<option value="">Alle Räume</option>` + res.rooms.map((r) => `<option>${esc(r)}</option>`).join("");
  sel.value = res.rooms.includes(cur) ? cur : "";
  renderHosts();
}
$("#btn-load-hosts").addEventListener("click", loadHosts);
$("#room-filter").addEventListener("change", renderHosts);
$("#host-filter").addEventListener("input", renderHosts);

function renderHosts() {
  if (!S.hosts) return;
  const room = $("#room-filter").value;
  const q = $("#host-filter").value.trim().toLowerCase();
  const checked = new Set($$("#host-table tbody input:checked").map((i) => i.value));
  const hosts = S.hosts.hosts.filter((h) => (!room || h.room === room) && (!q || (h.name + " " + h.ip).toLowerCase().includes(q)));
  $("#host-table tbody").innerHTML = hosts.map((h) => `
    <tr>
      <td><input type="checkbox" value="${esc(h.name)}" ${h.deploy ? "" : "disabled"} ${checked.has(h.name) ? "checked" : ""}></td>
      <td>${esc(h.name)}${h.deploy ? "" : `<div class="sub">nicht in der Softwareverteilung</div>`}</td>
      <td>${esc(h.room || "–")}</td><td>${esc(h.ip)}</td><td>${esc(h.lastSeen || "–")}</td>
    </tr>`).join("") || `<tr><td colspan="5" class="hint">Keine Rechner.</td></tr>`;
  $("#host-all").checked = false;
}
$("#host-all").addEventListener("change", (e) => {
  $$("#host-table tbody input:not(:disabled)").forEach((i) => (i.checked = e.target.checked));
});

async function assign(remove) {
  const hosts = $$("#host-table tbody input:checked").map((i) => i.value);
  if (!hosts.length) return toast("Bitte Rechner auswählen (vorher „Rechner laden“).", true);
  const p = currentPrinter();
  const verb = remove ? "entfernen" : "zuweisen";
  if (!confirm(`Drucker „${p.name}“ auf ${hosts.length} Rechner(n) ${verb}?\n${hosts.join(", ")}`)) return;
  const res = await run(`Drucker ${verb} …`, () => api("POST", `printers/${encodeURIComponent(S.printerId)}/assign`,
    { hosts, apply: $("#apply-now").checked, remove }));
  showOutput(res.output || "Erledigt.");
  toast(remove ? "Entfernen ist vorgemerkt." : "Zuweisung ist vorgemerkt.");
}
$("#btn-assign").addEventListener("click", () => assign(false));
$("#btn-unassign").addEventListener("click", () => assign(true));

$("#btn-delete").addEventListener("click", async () => {
  const p = currentPrinter();
  if (!p) return;
  if (!confirm(`„${p.name}“ aus der lokalen Liste löschen?\n\nPakete auf dem IServ und installierte Drucker bleiben unverändert. Zum Entfernen von den Rechnern vorher „Vom Rechner entfernen“ nutzen.`)) return;
  await run("Lösche …", () => api("DELETE", "printers/" + encodeURIComponent(p.id)));
  S.printerId = null;
  S.draft = newDraft();
  await loadState();
  goStep(1);
});

// ---------------------------------------------------------------- Status
$("#btn-status").addEventListener("click", () => goStep("status"));
$("#btn-reload-status").addEventListener("click", loadStatus);

async function loadStatus() {
  if (!S.data.config.server.host) { $("#status-table tbody").innerHTML = ""; $("#status-empty").hidden = false; $("#status-empty").textContent = "Bitte zuerst den IServ in den Einstellungen eintragen."; return; }
  const res = await run("Lade Status …", () => api("GET", "iserv/status"));
  $("#status-empty").hidden = res.states.length > 0;
  $("#status-empty").textContent = "Keine Einträge – noch keinem Rechner zugewiesen.";
  $("#status-table tbody").innerHTML = res.states.map((s) => `
    <tr><td>${esc(s.host)}</td><td>${esc(s.product)}</td>
    <td class="status-${esc(s.status)}">${esc({ installed: "installiert", failed: "fehlgeschlagen", installing: "läuft" }[s.status] || s.status || "–")}</td>
    <td>${esc({ setup: "Installation vorgemerkt", uninstall: "Entfernen vorgemerkt" }[s.action] || "–")}</td>
    <td>${esc(s.version)}${s.release ? "-" + esc(s.release) : ""}</td><td>${esc(s.since)}</td><td>${esc(s.message)}</td></tr>`).join("");
}

// ---------------------------------------------------------------- Einstellungen
const dlg = $("#settings-dialog");
function openSettings() {
  const c = S.data.config;
  const f = $("#settings-form").elements;
  f.host.value = c.server.host; f.user.value = c.server.user; f.port.value = c.server.port;
  f.identityFile.value = c.server.identityFile; f.webUrl.value = c.server.webUrl;
  f.prefixPrinter.value = c.prefixes.printer; f.prefixDriver.value = c.prefixes.driver;
  $("#conn-result").textContent = "";
  $("#data-dir").textContent = "Daten der Anwendung: " + S.data.app.dataDir;
  dlg.showModal();
}
function settingsPayload() {
  const f = $("#settings-form").elements;
  return {
    server: { host: f.host.value, user: f.user.value, port: Number(f.port.value || 22), identityFile: f.identityFile.value, webUrl: f.webUrl.value },
    prefixes: { printer: f.prefixPrinter.value, driver: f.prefixDriver.value },
  };
}
$("#btn-settings").addEventListener("click", openSettings);
$("#btn-save-settings").addEventListener("click", async (e) => {
  e.preventDefault();
  await run("Speichere …", () => api("POST", "config", settingsPayload()));
  dlg.close();
  await loadState();
});
$("#btn-test-conn").addEventListener("click", async () => {
  const out = $("#conn-result");
  out.textContent = "Teste …";
  try {
    await api("POST", "config", settingsPayload());
    await loadState();
    const r = (await api("POST", "iserv/test")).result;
    const ok = r.installDir && r.chkdeploy && r.iservDeploy !== "fehlt";
    out.textContent = `${ok ? "✓" : "✗"} ${r.hostname} – iserv-deploy ${r.iservDeploy}, opsi-client-agent ${r.opsiClientAgent}` + (ok ? "" : " – Softwareverteilung unvollständig");
    setBadge(ok, r.hostname);
  } catch (e) { out.textContent = "✗ " + e.message; setBadge(false); }
});

function setBadge(ok, name) {
  const b = $("#server-badge");
  b.className = "badge " + (ok ? "ok" : "err");
  b.textContent = ok ? `IServ: ${name} ✓` : "IServ: nicht erreichbar";
}
function renderServerBadge() {
  const b = $("#server-badge");
  if (b.classList.contains("ok") || b.classList.contains("err")) return;
  const host = S.data.config.server.host;
  b.className = "badge muted";
  b.textContent = host ? `IServ: ${host}` : "IServ: nicht eingerichtet";
}

// ---------------------------------------------------------------- Start
(async () => {
  if (!TOKEN) {
    document.body.innerHTML = '<p style="padding:24px">Bitte die Anwendung über den Link öffnen, den <code>druckerverteilung.py</code> im Terminal anzeigt.</p>';
    return;
  }
  try {
    await loadState();
  } catch (e) {
    toast(e.message, true);
    return;
  }
  S.draft = newDraft();
  goStep(1);
  if (!S.data.config.server.host) setTimeout(openSettings, 300);
})();
