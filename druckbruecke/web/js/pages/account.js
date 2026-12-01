// Eigenes Konto: Passwort ändern (auch erzwungen nach Zurücksetzen)

import { post, setCsrf } from "../api.js";
import { $, html, icon, mount } from "../dom.js";
import { clearErrors, field, formData, setBusy, showErrors, toast } from "../ui.js";

export function render({ el, app }) {
  app.setCrumbs([{ label: "Konto" }, { label: "Passwort ändern" }]);
  const forced = app.user.mustChangePassword;
  mount(el, html`
    <div class="page-head"><div><h1>Passwort ändern</h1><div class="sub">${app.user.displayName} (${app.user.username})</div></div></div>
    <div class="card"><div class="card-body">
      ${forced ? html`<div class="alert warn">${icon.lock}<div>Dein Passwort wurde von einem Administrator gesetzt. Bitte lege jetzt ein eigenes fest.</div></div><br>` : ""}
      <form class="form" id="pw-form" novalidate>
        <div class="form-grid">
          ${field({ label: "Aktuelles Passwort", name: "currentPassword", type: "password", required: true, attrs: 'autocomplete="current-password"', wide: true })}
          ${field({ label: "Neues Passwort", name: "newPassword", type: "password", required: true, help: "Mindestens 10 Zeichen, nicht der Benutzername.", attrs: 'autocomplete="new-password"' })}
          ${field({ label: "Neues Passwort wiederholen", name: "repeat", type: "password", required: true, attrs: 'autocomplete="new-password"' })}
        </div>
        <div class="row"><button class="btn primary" type="submit">Passwort speichern</button>
          <span class="muted small">Andere Sitzungen werden dabei abgemeldet.</span></div>
      </form>
    </div></div>`);
  const form = $("#pw-form", el);
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    clearErrors(form);
    const data = formData(form);
    if (data.newPassword !== data.repeat) {
      showErrors(form, { message: "Die neuen Passwörter stimmen nicht überein.", fields: { repeat: "Stimmt nicht überein." } });
      return;
    }
    const btn = $("button[type=submit]", form);
    setBusy(btn, true);
    try {
      const res = await post("/me/password", { currentPassword: data.currentPassword, newPassword: data.newPassword });
      setCsrf(res.csrf);
      app.session.user = res.user;
      app.session.csrf = res.csrf;
      toast("Passwort geändert.", "ok");
      app.navigate("#/");
    } catch (err) {
      showErrors(form, err);
    } finally {
      setBusy(btn, false);
    }
  });
}
