// Live-Ansicht eines Auftrags (Dialog), wird nach dem Start von Hochladen/Zuweisen geöffnet

import { get } from "./api.js";
import { $, fmt, html, icon, mount } from "./dom.js";
import { jobBadge, modal } from "./ui.js";

/** Öffnet einen Dialog mit Live-Protokoll. Löst auf mit dem Auftrag, sobald er beendet ist (oder null). */
export function watchJob(jobId, { title = "Auftrag" } = {}) {
  const body = document.createElement("div");
  mount(body, html`<div class="stack-sm"><div class="row between"><div id="job-status"></div><span class="small muted" id="job-time"></span></div>
    <pre class="log" id="job-log" aria-live="polite">Wird gestartet …</pre><div id="job-result"></div></div>`);
  const m = modal({ title, body, size: "lg", actions: [{ label: "Im Hintergrund weiterlaufen lassen", value: "bg" }] });
  let finished = null;
  let stopped = false;
  const done = new Promise((resolve) => {
    const tick = async () => {
      if (stopped) return;
      try {
        const { job } = await get(`/jobs/${jobId}`);
        mount($("#job-status", body), html`${jobBadge(job.status)} <span class="muted small">#${job.id} · ${job.title}</span>`);
        $("#job-time", body).textContent = job.startedAt ? `Dauer ${fmt.duration(job.startedAt, job.finishedAt)}` : "";
        const logEl = $("#job-log", body);
        const atBottom = logEl.scrollHeight - logEl.scrollTop - logEl.clientHeight < 40;
        logEl.textContent = job.log || "Wartet …";
        if (atBottom) logEl.scrollTop = logEl.scrollHeight;
        if (job.status === "succeeded" || job.status === "failed") {
          finished = job;
          const btn = $(".modal-foot .btn", m.el);
          if (btn) btn.textContent = "Schließen";
          mount($("#job-result", body), job.status === "failed"
            ? html`<div class="alert danger">${icon.alert}<div><strong>Fehlgeschlagen:</strong> ${job.error}</div></div>`
            : html`<div class="alert ok">${icon.check}<div>Erfolgreich abgeschlossen.</div></div>`);
          resolve(job);
          return;
        }
      } catch (e) { /* kurz warten und erneut versuchen */ }
      setTimeout(tick, 1000);
    };
    tick();
  });
  m.result.then(() => { stopped = true; });
  return { done, closed: m.result.then(() => finished) };
}
