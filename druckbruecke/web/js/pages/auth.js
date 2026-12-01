// Anmeldung und Ersteinrichtung

import { post } from "../api.js";
import { $, brandMark, html, icon, mount } from "../dom.js";
import { clearErrors, field, formData, setBusy, showErrors } from "../ui.js";

export function render({ el, app, done }) {
  const setup = app.session.setupRequired;
  document.title = setup ? "Einrichtung – Druckbrücke" : "Anmelden – Druckbrücke";
  mount(el, html`
    <div class="auth-wrap">
      <div class="card auth-card">
        <div class="card-body">
          <div class="auth-brand">${brandMark}<h1>Druckbrücke</h1>
            <div class="muted small">Windows-Drucker mit Herstellertreiber über die IServ-Softwareverteilung</div></div>
          ${setup ? html`
            <div class="alert info">${icon.info}<div><strong>Ersteinrichtung.</strong> Lege den ersten Administrator an.
              Den Einrichtungscode hat der Installer am Ende angezeigt. Später zeigt ihn der Befehl
              <code>druckbruecke info</code> auf dem Server (Docker: <code>docker compose logs druckbruecke</code>).</div></div>
            <form class="form" id="auth-form" novalidate>
              ${field({ label: "Einrichtungscode", name: "token", required: true, placeholder: "XXXX-XXXX-XXXX-XXXX", attrs: 'autocomplete="off" spellcheck="false" autocapitalize="characters" class="mono"' })}
              ${field({ label: "Benutzername", name: "username", required: true, attrs: 'autocomplete="username"' })}
              ${field({ label: "Anzeigename", name: "displayName", placeholder: "z. B. Max Mustermann" })}
              ${field({ label: "Passwort", name: "password", type: "password", required: true, help: "Mindestens 10 Zeichen.", attrs: 'autocomplete="new-password"' })}
              <button class="btn primary" type="submit">Administrator anlegen</button>
            </form>` : html`
            <form class="form" id="auth-form" novalidate>
              ${field({ label: "Benutzername", name: "username", required: true, attrs: 'autocomplete="username" autocapitalize="off"' })}
              ${field({ label: "Passwort", name: "password", type: "password", required: true, attrs: 'autocomplete="current-password"' })}
              <button class="btn primary" type="submit">Anmelden</button>
            </form>`}
        </div>
      </div>
    </div>`);
  const form = $("#auth-form", el);
  $("input", form).focus();
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    clearErrors(form);
    const btn = $("button[type=submit]", form);
    setBusy(btn, true);
    try {
      const data = await post(setup ? "/setup" : "/login", formData(form));
      app.session.setupRequired = false;
      await done(data);
    } catch (err) {
      showErrors(form, err);
      const pw = $("input[name=password]", form);
      if (pw && !setup) { pw.value = ""; pw.focus(); }
    } finally {
      setBusy(btn, false);
    }
  });
}
