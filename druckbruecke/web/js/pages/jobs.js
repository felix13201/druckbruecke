// Aufträge (Hochladen, Zuweisen, Entfernen, Löschen) mit Protokoll

import { get } from "../api.js";
import { $, fmt, html, icon, mount, on } from "../dom.js";
import { emptyState, jobBadge } from "../ui.js";

export async function render(ctx) {
  if (ctx.view === "detail") return renderDetail(ctx, Number(ctx.params.id));
  return renderList(ctx);
}

async function renderList({ el, app, isCurrent, onCleanup }) {
  app.setCrumbs([{ label: "Aufträge" }]);
  const draw = async () => {
    const { jobs } = await get("/jobs?limit=200");
    if (!isCurrent()) return false;
    mount(el, html`
      <div class="page-head"><div><h1>Aufträge</h1><div class="sub">Alle Vorgänge, bei denen die Druckbrücke mit einem IServ gesprochen hat.</div></div></div>
      <div class="card">${jobs.length ? html`<div class="table-wrap"><table class="table"><thead><tr><th>Status</th><th>Auftrag</th><th>Von</th><th>Gestartet</th><th>Dauer</th></tr></thead><tbody>
        ${jobs.map((j) => html`<tr class="link" data-href="#/auftraege/${j.id}"><td>${jobBadge(j.status)}</td>
          <td class="break"><a href="#/auftraege/${j.id}">${j.title}</a>${j.error ? html`<span class="sub">${j.error}</span>` : ""}</td>
          <td>${j.createdBy}</td><td class="nowrap">${fmt.dateTime(j.createdAt)}</td><td class="nowrap">${fmt.duration(j.startedAt, j.finishedAt)}</td></tr>`)}
      </tbody></table></div>` : emptyState({ title: "Noch keine Aufträge", text: "Aufträge entstehen beim Hochladen, Zuweisen und Löschen von Druckern.", iconSvg: icon.activity })}</div>`);
    return jobs.some((j) => j.status === "queued" || j.status === "running");
  };
  const loop = async () => { if (await draw()) timer = setTimeout(loop, 2000); };
  let timer;
  onCleanup(() => clearTimeout(timer));
  onCleanup(on(el, "click", "tr[data-href]", (ev, tr) => { if (!ev.target.closest("a")) location.hash = tr.dataset.href; }));
  await loop();
}

async function renderDetail({ el, app, isCurrent, onCleanup }, id) {
  let timer;
  onCleanup(() => clearTimeout(timer));
  const draw = async (first) => {
    const { job } = await get(`/jobs/${id}`);
    if (!isCurrent()) return;
    if (first) {
      app.setCrumbs([{ label: "Aufträge", href: "#/auftraege" }, { label: `#${job.id}` }]);
      mount(el, html`<div class="page-head"><div><h1>${job.title}</h1><div class="sub" id="job-sub"></div></div>
        <div class="page-actions">${job.printerId ? html`<a class="btn" href="#/drucker/${job.printerId}">${icon.printer} Zum Drucker</a>` : ""}</div></div>
        <div id="job-err"></div>
        <div class="card"><div class="card-head"><h2>Protokoll</h2><span id="job-status"></span></div><div class="card-body"><pre class="log" id="job-log"></pre></div></div>`);
    }
    mount($("#job-status", el), jobBadge(job.status));
    mount($("#job-sub", el), html`#${job.id} · gestartet von ${job.createdBy || "–"} · ${fmt.dateTime(job.createdAt)} · Dauer ${fmt.duration(job.startedAt, job.finishedAt)}`);
    mount($("#job-err", el), job.status === "failed" ? html`<div class="alert danger">${icon.alert}<div><strong>Fehlgeschlagen:</strong> ${job.error}</div></div><br>` : "");
    const log = $("#job-log", el);
    const atBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
    log.textContent = job.log || "Noch keine Ausgabe.";
    if (atBottom || first) log.scrollTop = log.scrollHeight;
    if (job.status === "queued" || job.status === "running") timer = setTimeout(() => draw(false), 1000);
  };
  await draw(true);
}
