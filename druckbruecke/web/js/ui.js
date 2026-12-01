// Dialoge, Meldungen, Formularfehler, Statusanzeigen

import { $, $$, esc, html, icon, mount, raw } from "./dom.js";

// ------------------------------------------------------------------ Meldungen
let toastBox;
export function toast(message, kind = "") {
  if (!toastBox) {
    toastBox = document.createElement("div");
    toastBox.className = "toasts";
    toastBox.setAttribute("role", "status");
    toastBox.setAttribute("aria-live", "polite");
    document.body.appendChild(toastBox);
  }
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = message;
  toastBox.appendChild(el);
  setTimeout(() => el.remove(), kind === "error" ? 9000 : 4500);
}

export function toastError(err) { toast(err?.message || String(err), "error"); }

// ------------------------------------------------------------------ Dialoge
/**
 * Öffnet einen Dialog. body: html`` oder Element. actions: [{label, kind, value, submit}]
 * Gibt {el, close, result: Promise} zurück. Bei onSubmit wird der Dialog erst geschlossen, wenn die Funktion
 * ohne Fehler zurückkehrt (Rückgabewert = Ergebnis).
 */
export function modal({ title, body, actions = [{ label: "Schließen", value: null }], size = "", onSubmit, onOpen }) {
  const backdrop = document.createElement("div");
  backdrop.className = "modal-backdrop";
  const titleId = `m${Math.random().toString(36).slice(2)}`;
  mount(backdrop, html`
    <form class="modal ${size}" role="dialog" aria-modal="true" aria-labelledby="${titleId}" novalidate>
      <div class="modal-head"><h2 id="${titleId}">${title}</h2>
        <button type="button" class="btn ghost icon" data-close aria-label="Schließen">${icon.x}</button></div>
      <div class="modal-body"></div>
      <div class="modal-foot">${actions.map((a, i) => html`<button type="${a.submit ? "submit" : "button"}"
        class="btn ${a.kind || ""}" data-index="${i}">${a.label}</button>`)}</div>
    </form>`);
  const form = $("form", backdrop);
  const bodyEl = $(".modal-body", backdrop);
  if (body instanceof Node) bodyEl.appendChild(body); else mount(bodyEl, body ?? "");
  const previous = document.activeElement;
  let resolve;
  const result = new Promise((r) => { resolve = r; });
  const close = (value) => {
    backdrop.remove();
    document.removeEventListener("keydown", onKey);
    if (previous && previous.focus) previous.focus();
    resolve(value);
  };
  const onKey = (ev) => { if (ev.key === "Escape") close(null); };
  document.addEventListener("keydown", onKey);
  backdrop.addEventListener("mousedown", (ev) => { if (ev.target === backdrop) close(null); });
  $("[data-close]", backdrop).addEventListener("click", () => close(null));
  $$("[data-index]", backdrop).forEach((btn) => {
    const a = actions[Number(btn.dataset.index)];
    if (!a.submit) btn.addEventListener("click", () => close(a.value));
  });
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const submitBtn = $("button[type=submit]", form);
    if (!onSubmit) { close(true); return; }
    clearErrors(form);
    setBusy(submitBtn, true);
    try {
      const value = await onSubmit(form);
      if (value !== false) close(value ?? true);
    } catch (err) {
      showErrors(form, err);
    } finally {
      setBusy(submitBtn, false);
    }
  });
  document.body.appendChild(backdrop);
  const first = $("input:not([type=hidden]):not([readonly]), select, textarea", bodyEl) || $("button[type=submit]", form) || $("[data-close]", form);
  if (first) setTimeout(() => first.focus(), 20);
  if (onOpen) onOpen(form, close);
  return { el: form, close, result };
}

export async function confirm({ title, message, confirmLabel = "OK", danger = false, details }) {
  const m = modal({
    title,
    body: html`<p>${message}</p>${details ? (danger ? html`<div class="alert warn">${icon.alert}<div>${details}</div></div>` : html`<div class="keybox">${details}</div>`) : ""}`,
    actions: [{ label: "Abbrechen", value: false }, { label: confirmLabel, kind: danger ? "danger" : "primary", value: true }],
  });
  return (await m.result) === true;
}

// ------------------------------------------------------------------ Formulare
export function formData(form) {
  const data = {};
  $$("input[name], select[name], textarea[name]", form).forEach((el) => {
    if (el.type === "checkbox") data[el.name] = el.checked;
    else if (el.type === "number") data[el.name] = el.value === "" ? null : Number(el.value);
    else data[el.name] = el.value;
  });
  return data;
}

export function clearErrors(form) {
  $$(".field.invalid", form).forEach((f) => f.classList.remove("invalid"));
  $$(".field .error", form).forEach((e) => e.remove());
  $$(".form-error", form).forEach((e) => e.remove());
}

export function showErrors(form, err) {
  clearErrors(form);
  const fields = err?.fields || {};
  let placed = 0;
  Object.entries(fields).forEach(([name, message]) => {
    const input = form.querySelector(`[name="${CSS.escape(name)}"]`);
    const field = input?.closest(".field");
    if (field && typeof message === "string") {
      field.classList.add("invalid");
      const e = document.createElement("div");
      e.className = "error";
      e.textContent = message;
      field.appendChild(e);
      placed++;
    }
  });
  const box = document.createElement("div");
  box.className = "alert danger form-error";
  box.setAttribute("role", "alert");
  mount(box, html`${icon.alert}<div>${err?.message || "Unbekannter Fehler"}</div>`);
  const target = $(".modal-body", form) || form;
  target.prepend(box);
  const firstInvalid = $(".field.invalid input, .field.invalid select, .field.invalid textarea", form);
  if (firstInvalid) firstInvalid.focus();
  return placed;
}

export function setBusy(btn, busy) {
  if (!btn) return;
  btn.classList.toggle("busy", busy);
  btn.disabled = busy;
}

export async function withBusy(btn, fn) {
  setBusy(btn, true);
  try { return await fn(); } finally { setBusy(btn, false); }
}

export async function copyText(text, label = "Kopiert") {
  try {
    await navigator.clipboard.writeText(text);
    toast(`${label} – in der Zwischenablage.`, "ok");
  } catch (e) {
    const ta = document.createElement("textarea");
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    ta.remove();
    toast(`${label} – in der Zwischenablage.`, "ok");
  }
}

// ------------------------------------------------------------------ Bausteine
export function field({ label, name, value = "", type = "text", help = "", required = false, placeholder = "",
  attrs = "", wide = false, options = null, readonly = false }) {
  const id = `f-${name}-${Math.random().toString(36).slice(2, 7)}`;
  let control;
  if (options) {
    control = html`<select id="${id}" name="${name}" ${raw(attrs)}>${options.map((o) => html`<option value="${o.value}" ${String(o.value) === String(value ?? "") ? raw("selected") : ""}>${o.label}</option>`)}</select>`;
  } else if (type === "textarea") {
    control = html`<textarea id="${id}" name="${name}" placeholder="${placeholder}" ${raw(attrs)}>${value}</textarea>`;
  } else {
    control = html`<input id="${id}" name="${name}" type="${type}" value="${value ?? ""}" placeholder="${placeholder}"
      ${required ? raw("required") : ""} ${readonly ? raw("readonly") : ""} ${raw(attrs)}>`;
  }
  return html`<div class="field ${wide ? "wide" : ""}"><label for="${id}">${label}${required ? html` <span class="req">*</span>` : ""}</label>
    ${control}${help ? html`<div class="help">${help}</div>` : ""}</div>`;
}

export function checkbox({ label, name, checked = false, help = "" }) {
  return html`<div class="field"><label class="check-row"><input type="checkbox" name="${name}" ${checked ? raw("checked") : ""}>
    <span>${label}${help ? html`<span class="help"><br>${help}</span>` : ""}</span></label></div>`;
}

export const loading = (text = "Wird geladen …") => html`<div class="loading"><span class="spinner"></span> <span class="muted">${text}</span></div>`;

export function emptyState({ title, text, action = "", iconSvg = icon.package }) {
  return html`<div class="empty">${iconSvg}<h3>${title}</h3><p>${text}</p>${action}</div>`;
}

export function errorBox(err) {
  return html`<div class="alert danger" role="alert">${icon.alert}<div>${err?.message || String(err)}</div></div>`;
}

const JOB_STATUS = {
  queued: ["Wartet", "info"], running: ["Läuft", "info running"], succeeded: ["Erfolgreich", "ok"], failed: ["Fehlgeschlagen", "danger"],
};
export function jobBadge(status) {
  const [label, kind] = JOB_STATUS[status] || [status, ""];
  return html`<span class="badge ${kind}">${label}</span>`;
}

const DEPLOY_STATUS = {
  installed: ["Installiert", "ok"], failed: ["Fehlgeschlagen", "danger"], installing: ["Läuft", "info running"],
};
export function deployBadge(state) {
  if (!state) return html`<span class="badge plain">–</span>`;
  if (state.action === "setup") return html`<span class="badge info">Installation vorgemerkt</span>`;
  if (state.action === "uninstall") return html`<span class="badge warn">Entfernen vorgemerkt</span>`;
  const [label, kind] = DEPLOY_STATUS[state.status] || [state.status || "unbekannt", ""];
  const extra = state.status === "failed" && state.reason === "timeout" ? " (Zeitüberschreitung)" : "";
  return html`<span class="badge ${kind}" title="${state.message || ""}">${label}${extra}</span>`;
}

export function signerBadge(signer) {
  if (!signer) return html`<span class="badge warn" title="Keine Katalogdatei – Windows installiert den Treiber nur mit Rückfrage oder gar nicht.">Unsigniert</span>`;
  if (signer.kind === "whql") return html`<span class="badge ok" title="Von Microsoft (WHQL) signiert">WHQL</span>`;
  if (signer.kind === "vendor") return html`<span class="badge accent" title="Herstellersigniert – die Druckbrücke vertraut dem Herausgeber bei der Installation automatisch.">Herstellersigniert: ${signer.publisher}</span>`;
  return html`<span class="badge warn" title="${signer.error || ""}">Signatur unklar</span>`;
}

export { esc };
