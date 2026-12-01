// Einstieg: Sitzung laden, Rahmen aufbauen, Routen auflösen

import { get, onAuthProblem, post, setCsrf } from "./api.js";
import { $, brandMark, html, icon, initials, mount, on } from "./dom.js";
import { loading, toastError } from "./ui.js";

const root = document.getElementById("app");

const ROUTES = [
  ["/", () => import("./pages/dashboard.js"), "dashboard"],
  ["/drucker", () => import("./pages/printers.js"), "list"],
  ["/drucker/neu", () => import("./pages/printer-wizard.js"), "create"],
  ["/drucker/:id", () => import("./pages/printer-detail.js"), "detail"],
  ["/drucker/:id/bearbeiten", () => import("./pages/printer-wizard.js"), "edit"],
  ["/standorte", () => import("./pages/sites.js"), "list"],
  ["/standorte/neu", () => import("./pages/sites.js"), "create"],
  ["/standorte/:id", () => import("./pages/sites.js"), "detail"],
  ["/standorte/:id/bearbeiten", () => import("./pages/sites.js"), "edit"],
  ["/treiber", () => import("./pages/drivers.js"), "list"],
  ["/treiber/:id", () => import("./pages/drivers.js"), "detail"],
  ["/auftraege", () => import("./pages/jobs.js"), "list"],
  ["/auftraege/:id", () => import("./pages/jobs.js"), "detail"],
  ["/protokoll", () => import("./pages/audit.js"), "list"],
  ["/verwaltung/benutzer", () => import("./pages/admin.js"), "users", true],
  ["/verwaltung/schluessel", () => import("./pages/admin.js"), "keys", true],
  ["/verwaltung/einstellungen", () => import("./pages/admin.js"), "settings", true],
  ["/verwaltung/zertifikat", () => import("./pages/admin.js"), "certificate", true],
  ["/konto", () => import("./pages/account.js"), "account"],
];

const NAV = [
  { href: "#/", label: "Übersicht", icon: icon.home, match: /^\/$/ },
  { href: "#/drucker", label: "Drucker", icon: icon.printer, match: /^\/drucker/ },
  { href: "#/standorte", label: "Standorte", icon: icon.server, match: /^\/standorte/ },
  { href: "#/treiber", label: "Treiber", icon: icon.package, match: /^\/treiber/ },
  { href: "#/auftraege", label: "Aufträge", icon: icon.activity, match: /^\/auftraege/, badge: "jobs" },
  { href: "#/protokoll", label: "Protokoll", icon: icon.list, match: /^\/protokoll/ },
];
const ADMIN_NAV = [
  { href: "#/verwaltung/benutzer", label: "Benutzer", icon: icon.users, match: /^\/verwaltung\/benutzer/ },
  { href: "#/verwaltung/schluessel", label: "SSH-Schlüssel", icon: icon.key, match: /^\/verwaltung\/schluessel/ },
  { href: "#/verwaltung/zertifikat", label: "HTTPS-Zertifikat", icon: icon.shield, match: /^\/verwaltung\/zertifikat/ },
  { href: "#/verwaltung/einstellungen", label: "Einstellungen", icon: icon.settings, match: /^\/verwaltung\/einstellungen/ },
];

export const app = {
  session: null,
  get user() { return this.session?.user; },
  get isAdmin() { return this.session?.user?.role === "admin"; },
  navigate(hash) { if (location.hash === hash) render(); else location.hash = hash; },
  setCrumbs,
  refreshBadges,
};

let cleanups = [];
let renderSeq = 0;

function parseHash() {
  const raw = decodeURIComponent((location.hash || "#/").slice(1)) || "/";
  const [path, qs = ""] = raw.split("?");
  return { path: path.replace(/\/+$/, "") || "/", query: Object.fromEntries(new URLSearchParams(qs)) };
}

function match(path) {
  for (const [pattern, loader, view, adminOnly] of ROUTES) {
    const keys = [];
    const re = new RegExp("^" + pattern.replace(/:(\w+)/g, (_, k) => { keys.push(k); return "([^/]+)"; }) + "$");
    const m = path.match(re);
    if (m) return { loader, view, adminOnly, params: Object.fromEntries(keys.map((k, i) => [k, m[i + 1]])) };
  }
  return null;
}

// ------------------------------------------------------------------ Rahmen
function navItem(item, path) {
  const active = item.match.test(path);
  return html`<li><a class="nav-link ${active ? "active" : ""}" href="${item.href}" ${active ? html`aria-current="page"` : ""}>
    ${item.icon}<span>${item.label}</span>${item.badge ? html`<span class="count hidden" data-badge="${item.badge}"></span>` : ""}</a></li>`;
}

function renderShell(path) {
  const u = app.user;
  mount(root, html`
    <div class="shell">
      <nav class="nav" id="nav" aria-label="Hauptnavigation">
        <a class="brand" href="#/">${brandMark}<div><div class="brand-name">Druckbrücke</div>
          <div class="brand-sub">Drucker für die IServ-Softwareverteilung</div></div></a>
        <ul class="nav-list">${NAV.map((n) => navItem(n, path))}</ul>
        ${app.isAdmin ? html`<div class="nav-section">Verwaltung</div><ul class="nav-list">${ADMIN_NAV.map((n) => navItem(n, path))}</ul>` : ""}
        <div class="nav-foot">Version ${app.session.app.version}</div>
      </nav>
      <div class="main">
        <header class="topbar">
          <button class="btn ghost icon menu-btn" id="menu-btn" aria-label="Menü">${icon.menu}</button>
          <div class="crumbs" id="crumbs"></div>
          <div class="user-menu">
            <button class="user-btn" id="user-btn" aria-haspopup="true" aria-expanded="false">
              <span class="avatar">${initials(u.displayName)}</span><span class="small">${u.displayName}</span></button>
            <div class="dropdown hidden" id="user-dd" role="menu">
              <div class="head"><strong>${u.displayName}</strong><div class="small muted">${u.username} · ${u.role === "admin" ? "Administrator" : "Techniker"}</div></div>
              <a href="#/konto" role="menuitem">${icon.lock} Passwort ändern</a>
              <button type="button" id="logout" role="menuitem">${icon.logout} Abmelden</button>
            </div>
          </div>
        </header>
        <main class="content" id="content" tabindex="-1"></main>
      </div>
    </div>`);
  const dd = $("#user-dd");
  const btn = $("#user-btn");
  btn.addEventListener("click", (ev) => {
    ev.stopPropagation();
    dd.classList.toggle("hidden");
    btn.setAttribute("aria-expanded", String(!dd.classList.contains("hidden")));
  });
  $("#logout").addEventListener("click", async () => {
    try { await post("/logout"); } catch (e) { /* ohnehin abgemeldet */ }
    app.session.user = null;
    location.hash = "#/";
    boot();
  });
  $("#menu-btn").addEventListener("click", (ev) => { ev.stopPropagation(); $("#nav").classList.toggle("open"); });
  on($("#nav"), "click", "a", () => $("#nav").classList.remove("open"));
}

function setCrumbs(items) {
  const el = $("#crumbs");
  if (!el) return;
  const parts = items.map((c, i) => {
    const last = i === items.length - 1;
    return html`${i ? html`<span class="sep">/</span>` : ""}${last || !c.href ? html`<span class="${last ? "current" : ""}">${c.label}</span>` : html`<a href="${c.href}">${c.label}</a>`}`;
  });
  mount(el, parts);
  document.title = `${items[items.length - 1]?.label || "Übersicht"} – Druckbrücke`;
}

async function refreshBadges() {
  try {
    const { jobs } = await get("/jobs?limit=20");
    const running = jobs.filter((j) => j.status === "queued" || j.status === "running").length;
    const el = document.querySelector('[data-badge="jobs"]');
    if (el) { el.textContent = String(running); el.classList.toggle("hidden", !running); }
  } catch (e) { /* Anzeige optional */ }
}

// ------------------------------------------------------------------ Seiten
async function render() {
  const seq = ++renderSeq;
  cleanups.forEach((fn) => { try { fn(); } catch (e) { /* ignorieren */ } });
  cleanups = [];
  const { path, query } = parseHash();
  if (!app.user) return renderAuth();
  if (app.user.mustChangePassword && path !== "/konto") { location.hash = "#/konto"; return; }
  renderShell(path);
  const content = $("#content");
  const route = match(path);
  if (!route || (route.adminOnly && !app.isAdmin)) {
    setCrumbs([{ label: "Nicht gefunden" }]);
    mount(content, html`<div class="empty"><h3>Seite nicht gefunden</h3><p>Diese Adresse gibt es nicht.</p><a class="btn" href="#/">Zur Übersicht</a></div>`);
    return;
  }
  mount(content, loading());
  try {
    const mod = await route.loader();
    if (seq !== renderSeq) return;
    await mod.render({
      el: content, params: route.params, query, view: route.view, app,
      onCleanup: (fn) => cleanups.push(fn),
      isCurrent: () => seq === renderSeq,
    });
  } catch (err) {
    if (seq !== renderSeq) return;
    if (err?.status === 401) return;
    mount(content, html`<div class="alert danger">${icon.alert}<div><strong>Die Seite konnte nicht geladen werden.</strong><br>${err?.message || err}</div></div>`);
  }
  refreshBadges();
}

async function renderAuth() {
  const mod = await import("./pages/auth.js");
  mod.render({ el: root, app, done: async (data) => { setCsrf(data.csrf); app.session.user = data.user; render(); } });
}

async function boot() {
  try {
    app.session = await get("/session");
    setCsrf(app.session.csrf);
  } catch (err) {
    mount(root, html`<div class="auth-wrap"><div class="alert danger">${icon.alert}<div>${err.message}</div></div></div>`);
    return;
  }
  render();
}

onAuthProblem((err) => {
  if (err.status === 401) {
    if (app.session) app.session.user = null;
    toastError({ message: "Die Sitzung ist abgelaufen. Bitte erneut anmelden." });
    boot();
  } else if (err.code === "password_change_required") {
    location.hash = "#/konto";
  } else if (err.code === "csrf") {
    boot();
  }
});

window.addEventListener("hashchange", render);
document.addEventListener("click", () => {
  const dd = document.getElementById("user-dd");
  if (dd && !dd.classList.contains("hidden")) {
    dd.classList.add("hidden");
    document.getElementById("user-btn")?.setAttribute("aria-expanded", "false");
  }
});
document.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape") document.getElementById("user-dd")?.classList.add("hidden");
});
// Nach einem Update der Druckbrücke: Hinweis zum Neuladen (laufende Seiten haben sonst alte Module im Speicher)
let updateShown = false;
async function checkVersion() {
  if (updateShown || !app.session) return;
  try {
    const res = await fetch("/healthz", { cache: "no-store" });
    const { version } = await res.json();
    if (version && version !== app.session.app.version) {
      updateShown = true;
      const bar = document.createElement("div");
      bar.className = "update-bar";
      bar.setAttribute("role", "status");
      mount(bar, html`${icon.refresh}<span>Die Druckbrücke wurde auf Version ${version} aktualisiert.</span>
        <button type="button" class="btn sm">Jetzt neu laden</button>`);
      bar.querySelector("button").addEventListener("click", () => location.reload());
      document.body.appendChild(bar);
    }
  } catch (e) { /* später erneut */ }
}
const refreshTimer = setInterval(() => {
  if (app.user && !document.hidden) { refreshBadges(); checkVersion(); }
}, 15000);
window.addEventListener("beforeunload", () => clearInterval(refreshTimer));
boot();
