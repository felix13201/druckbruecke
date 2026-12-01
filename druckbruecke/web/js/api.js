// Zugriff auf die REST-API (Cookie-Sitzung + CSRF-Token im Header)

let csrfToken = null;
const listeners = new Set();

export function setCsrf(token) { csrfToken = token; }
export function onAuthProblem(fn) { listeners.add(fn); }

export class ApiError extends Error {
  constructor(status, data) {
    super(data?.error || `Fehler ${status}`);
    this.status = status;
    this.code = data?.code || "";
    this.fields = data?.fields || {};
    this.data = data || {};
  }
}

async function parse(res) {
  const type = res.headers.get("content-type") || "";
  if (type.includes("application/json")) return res.json();
  return null;
}

export async function api(method, path, body) {
  const headers = { Accept: "application/json" };
  const init = { method, headers, credentials: "same-origin" };
  if (method !== "GET" && csrfToken) headers["X-CSRF-Token"] = csrfToken;
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  let res;
  try {
    res = await fetch(`/api${path}`, init);
  } catch (e) {
    throw new ApiError(0, { error: "Der Server ist nicht erreichbar. Bitte Verbindung prüfen." });
  }
  const data = await parse(res);
  if (!res.ok) {
    const err = new ApiError(res.status, data);
    if (res.status === 401 || err.code === "password_change_required" || err.code === "csrf") {
      listeners.forEach((fn) => fn(err));
    }
    throw err;
  }
  return data;
}

export const get = (path) => api("GET", path);
export const post = (path, body = {}) => api("POST", path, body);
export const put = (path, body = {}) => api("PUT", path, body);
export const patch = (path, body = {}) => api("PATCH", path, body);
export const del = (path) => api("DELETE", path);

/** Datei-Upload mit Fortschritt (Rohdaten im Körper, Dateiname im Header). */
export function upload(path, file, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `/api${path}`);
    xhr.withCredentials = true;
    if (csrfToken) xhr.setRequestHeader("X-CSRF-Token", csrfToken);
    xhr.setRequestHeader("X-Filename", encodeURIComponent(file.name));
    xhr.setRequestHeader("Content-Type", "application/octet-stream");
    xhr.upload.onprogress = (ev) => { if (ev.lengthComputable && onProgress) onProgress(ev.loaded / ev.total); };
    xhr.onload = () => {
      let data = null;
      try { data = JSON.parse(xhr.responseText); } catch (e) { /* kein JSON */ }
      if (xhr.status >= 200 && xhr.status < 300) resolve(data);
      else reject(new ApiError(xhr.status, data || { error: `Fehler ${xhr.status}` }));
    };
    xhr.onerror = () => reject(new ApiError(0, { error: "Upload abgebrochen – Verbindung unterbrochen." }));
    xhr.send(file);
  });
}
